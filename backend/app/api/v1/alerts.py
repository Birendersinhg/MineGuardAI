"""Alerts router: department routing, role-checked lifecycle, dismissal with reason,
notifications and audit (see app.services.workflow). Alerts are never deleted."""
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.mine_scope import ensure_mine_in_scope, scope_column, visible_mine_ids
from app.core.roles import write_access
from app.core.security import get_current_user
from app.database.models import Alert, User
from app.database.session import get_db
from app.schemas import AlertCreate, AlertResponse, AlertUpdate
from app.schemas.alert import AlertAssign, AlertDismiss, AlertTransition
from app.services import workflow
from app.schemas.common import PaginatedResponse
from app.services import CrudService

router = APIRouter(prefix="/alerts", tags=["Alerts"], dependencies=[Depends(get_current_user)])
service = CrudService(Alert, default_order="created_at")

DbSession = Annotated[Session, Depends(get_db)]


_LEGACY_STATUS_TO_STATE = {"acknowledged": "acknowledged", "investigating": "investigating",
                           "resolved": "resolved"}


@router.get("", response_model=PaginatedResponse[AlertResponse])
def list_alerts(
    db: DbSession,
    user: Annotated[User, Depends(get_current_user)],
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    mine_id: str | None = None,
    alert_type: str | None = None,
    severity: str | None = None,
    alert_status: str | None = Query(default=None, alias="status"),
    assigned_to_id: str | None = None,
    sort: str = Query(default="created_at"),
    order: Literal["asc", "desc"] = "desc",
):
    items, total = service.list(
        db,
        skip=skip,
        limit=limit,
        filters={
            "mine_id": mine_id,
            "alert_type": alert_type,
            "severity": severity,
            "status": alert_status,
            "assigned_to_id": assigned_to_id,
        },
        sort=sort,
        order=order,
        additional_filter=scope_column(Alert.mine_id, visible_mine_ids(db, user)),
    )
    return {"items": items, "total": total, "skip": skip, "limit": limit}


@router.post("", response_model=AlertResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(write_access("alerts"))])
def create_alert(db: DbSession, payload: AlertCreate,
                 user: Annotated[User, Depends(get_current_user)]):
    """Create an alert and route it to the responsible department (one transaction)."""
    ensure_mine_in_scope(db, user, payload.mine_id)
    workflow.validate_assignee(db, payload.assigned_to_id, payload.mine_id)
    data = payload.model_dump()
    data["status"] = "new"  # lifecycle starts at NEW; progress goes through /transition
    alert = Alert(**data)
    db.add(alert)
    db.flush()
    workflow.route_alert(db, alert, actor=user)
    db.commit()
    db.refresh(alert)
    return alert


@router.get("/{alert_id}", response_model=AlertResponse)
def get_alert(db: DbSession, alert_id: str, user: Annotated[User, Depends(get_current_user)]):
    alert = service.get(db, alert_id)
    ensure_mine_in_scope(db, user, alert.mine_id)
    return alert


@router.post("/{alert_id}/transition", response_model=AlertResponse,
             dependencies=[Depends(write_access("alerts"))])
def transition_alert(db: DbSession, alert_id: str, payload: AlertTransition,
                     user: Annotated[User, Depends(get_current_user)]):
    """Acknowledge -> investigate -> action required -> pending verification -> resolved."""
    alert = service.get(db, alert_id)
    ensure_mine_in_scope(db, user, alert.mine_id)
    workflow.transition_alert(db, alert, user, payload.to, payload.note)
    db.commit()
    db.refresh(alert)
    return alert


@router.post("/{alert_id}/dismiss", response_model=AlertResponse,
             dependencies=[Depends(write_access("alerts"))])
def dismiss_alert(db: DbSession, alert_id: str, payload: AlertDismiss,
                  user: Annotated[User, Depends(get_current_user)]):
    """Dismiss a false positive. Reason is mandatory and audited."""
    alert = service.get(db, alert_id)
    ensure_mine_in_scope(db, user, alert.mine_id)
    workflow.dismiss_alert(db, alert, user, payload.reason)
    db.commit()
    db.refresh(alert)
    return alert


@router.post("/{alert_id}/assign", response_model=AlertResponse,
             dependencies=[Depends(write_access("alerts"))])
def assign_alert(db: DbSession, alert_id: str, payload: AlertAssign,
                 user: Annotated[User, Depends(get_current_user)]):
    """Assign/re-assign responsibility to a person of this mine (manager or owning officer)."""
    alert = service.get(db, alert_id)
    ensure_mine_in_scope(db, user, alert.mine_id)
    if workflow.alert_actor_level(db, user, alert) is None:
        raise HTTPException(status_code=403, detail="Only the responsible department or the mine manager may assign this alert.")
    if alert.status == "resolved":
        raise HTTPException(status_code=400, detail="Resolved alerts cannot be modified.")
    assignee = workflow.validate_assignee(db, payload.assigned_to_id, alert.mine_id)
    alert.assigned_to_id = assignee.id if assignee else None
    workflow.audit(db, user, "alert.assign", "alert", alert.id, alert.mine_id,
                   {"assigned_to_id": alert.assigned_to_id})
    if assignee:
        workflow.notify(db, [assignee.id], mine_id=alert.mine_id, category="alert",
                        title=f"Alert assigned to you: {alert.title}", body=alert.description,
                        severity=alert.severity, entity_type="alert", entity_id=alert.id,
                        event=f"assigned:{assignee.id}", exclude_user_id=user.id)
    db.commit()
    db.refresh(alert)
    return alert


@router.patch("/{alert_id}", response_model=AlertResponse,
               dependencies=[Depends(write_access("alerts"))])
def update_alert(db: DbSession, alert_id: str, payload: AlertUpdate,
                 user: Annotated[User, Depends(get_current_user)]):
    """Backward-compatible update. Status changes go through the same role-checked
    lifecycle as /transition; assignment through the same checks as /assign."""
    alert = service.get(db, alert_id)
    ensure_mine_in_scope(db, user, alert.mine_id)
    if alert.status == "resolved":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Resolved alerts cannot be modified.")
    if workflow.alert_actor_level(db, user, alert) is None:
        raise HTTPException(status_code=403, detail="Only the responsible department or the mine manager may act on this alert.")
    data = payload.model_dump(exclude_unset=True)

    if "assigned_to_id" in data:
        assignee = workflow.validate_assignee(db, data["assigned_to_id"], alert.mine_id)
        alert.assigned_to_id = assignee.id if assignee else None
        workflow.audit(db, user, "alert.assign", "alert", alert.id, alert.mine_id,
                       {"assigned_to_id": alert.assigned_to_id})
    for field in ("title", "description", "severity"):
        if field in data and data[field] is not None:
            setattr(alert, field, data[field])
    new_status = data.get("status")
    if new_status and new_status != alert.status:
        if new_status == "new":
            raise HTTPException(status_code=400, detail="An alert cannot be moved back to 'new'.")
        workflow.transition_alert(db, alert, user, _LEGACY_STATUS_TO_STATE[new_status])
    db.commit()
    db.refresh(alert)
    return alert


@router.delete("/{alert_id}", status_code=status.HTTP_409_CONFLICT,
                dependencies=[Depends(write_access("alerts"))])
def delete_alert(db: DbSession, alert_id: str, user: Annotated[User, Depends(get_current_user)]):
    """Safety alerts are part of the audit record and are never deleted."""
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Alerts cannot be deleted. Dismiss a false positive with a reason instead.",
    )
