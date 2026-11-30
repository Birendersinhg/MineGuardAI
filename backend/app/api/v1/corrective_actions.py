"""Corrective actions router (linked to alerts, incidents and/or inspections).

Lifecycle: open/assigned -> in_progress -> submitted_for_verification -> completed.
Completion happens ONLY through /verify by an authorised officer who is not the
assignee; the assignee cannot mark their own work complete."""
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.mine_scope import ensure_mine_in_scope, scope_column, visible_mine_ids
from app.core.roles import write_access
from app.core.security import CurrentUser, get_current_user
from app.database.models import Alert, CorrectiveAction, Incident, Inspection, User
from app.database.session import get_db
from app.schemas import CorrectiveActionCreate, CorrectiveActionResponse, CorrectiveActionUpdate
from app.schemas.common import PaginatedResponse
from app.schemas.corrective_action import ActionSubmit, ActionVerify
from app.services import CrudService, workflow

router = APIRouter(prefix="/corrective-actions", tags=["Corrective Actions"],
                   dependencies=[Depends(get_current_user)])
service = CrudService(CorrectiveAction, default_order="due_date")

DbSession = Annotated[Session, Depends(get_db)]


def _validate_links(
    db: Session,
    *,
    incident_id: str | None,
    inspection_id: str | None,
    assigned_to_id: str | None,
    alert_id: str | None = None,
) -> None:
    if assigned_to_id is not None and db.get(User, assigned_to_id) is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown assigned_to_id '{assigned_to_id}'.")
    if alert_id is not None and db.get(Alert, alert_id) is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown alert_id '{alert_id}'.")
    if incident_id is not None and db.get(Incident, incident_id) is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown incident_id '{incident_id}'.")
    if inspection_id is not None and db.get(Inspection, inspection_id) is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown inspection_id '{inspection_id}'.")


def _action_mine_id(action: CorrectiveAction) -> str | None:
    """A corrective action's mine: stored, else from its alert/incident/inspection source."""
    if action.mine_id:
        return action.mine_id
    if action.alert_id:
        from sqlalchemy.orm import object_session
        sess = object_session(action)
        al = sess.get(Alert, action.alert_id) if sess else None
        if al is not None:
            return al.mine_id
    if action.incident_id and action.incident:
        return action.incident.mine_id
    if action.inspection_id and action.inspection:
        return action.inspection.mine_id
    return None


def _action_scope_filter(db: Session, user) :
    """Row-level scope expression: action's incident or inspection mine in scope."""
    ids = visible_mine_ids(db, user)
    if ids is None:
        return None
    return (
        CorrectiveAction.mine_id.in_(ids or ["__none__"])
        | CorrectiveAction.incident_id.in_(
            select(Incident.id).where(scope_column(Incident.mine_id, ids))
        )
        | CorrectiveAction.alert_id.in_(
            select(Alert.id).where(scope_column(Alert.mine_id, ids))
        )
        | CorrectiveAction.inspection_id.in_(
            select(Inspection.id).where(scope_column(Inspection.mine_id, ids))
        )
    )


@router.get("", response_model=PaginatedResponse[CorrectiveActionResponse])
def list_actions(
    db: DbSession,
    user: CurrentUser,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    incident_id: str | None = None,
    inspection_id: str | None = None,
    assigned_to_id: str | None = None,
    action_status: str | None = Query(default=None, alias="status"),
    priority: str | None = None,
    sort: str = Query(default="due_date"),
    order: Literal["asc", "desc"] = "desc",
):
    items, total = service.list(
        db,
        skip=skip,
        limit=limit,
        filters={
            "incident_id": incident_id,
            "inspection_id": inspection_id,
            "assigned_to_id": assigned_to_id,
            "status": action_status,
            "priority": priority,
        },
        sort=sort,
        order=order,
        additional_filter=_action_scope_filter(db, user),
    )
    return {"items": items, "total": total, "skip": skip, "limit": limit}


@router.post("", response_model=CorrectiveActionResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(write_access("corrective_actions"))])
def create_action(db: DbSession, payload: CorrectiveActionCreate, user: CurrentUser):
    """Create an action linked to an alert, incident and/or inspection (at least one)."""
    if payload.incident_id is None and payload.inspection_id is None and payload.alert_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="corrective_actions require an alert_id, incident_id or inspection_id.",
        )
    if payload.status == "completed":
        raise HTTPException(status_code=400,
                            detail="An action cannot be created as completed; it must be verified.")
    _validate_links(
        db,
        incident_id=payload.incident_id,
        inspection_id=payload.inspection_id,
        assigned_to_id=payload.assigned_to_id,
        alert_id=payload.alert_id,
    )
    # Mine isolation: the action's mine is derived from its source record.
    src_mine = None
    if payload.incident_id:
        src_mine = db.get(Incident, payload.incident_id).mine_id
    elif payload.inspection_id:
        src_mine = db.get(Inspection, payload.inspection_id).mine_id
    elif payload.alert_id:
        src_mine = db.get(Alert, payload.alert_id).mine_id
    ensure_mine_in_scope(db, user, src_mine)
    workflow.validate_assignee(db, payload.assigned_to_id, src_mine)
    data = payload.model_dump()
    data["completion_date"] = None
    action = CorrectiveAction(**data, mine_id=src_mine, created_by_id=user.id)
    db.add(action)
    db.flush()
    action.department = workflow.action_department(db, action)
    if action.alert_id:
        al = db.get(Alert, action.alert_id)
        if al is not None and al.status != "resolved" and al.stage is None:
            al.status, al.stage = "investigating", "action_required"
            if al.acknowledged_at is None:
                al.acknowledged_at = workflow.now()
    workflow.audit(db, user, "action.create", "corrective_action", action.id, src_mine,
                   {"assigned_to_id": action.assigned_to_id, "priority": action.priority,
                    "alert_id": action.alert_id, "incident_id": action.incident_id,
                    "inspection_id": action.inspection_id})
    workflow.notify(
        db, [action.assigned_to_id, workflow.mine_manager_id(db, src_mine)], mine_id=src_mine,
        category="corrective_action", title=f"Corrective action assigned: {action.description[:80]}",
        body=action.description, severity=action.priority, entity_type="corrective_action",
        entity_id=action.id, event="assigned", exclude_user_id=user.id,
    )
    db.commit()
    db.refresh(action)
    return action


@router.get("/{action_id}", response_model=CorrectiveActionResponse)
def get_action(db: DbSession, action_id: str, user: CurrentUser):
    action = service.get(db, action_id)
    ensure_mine_in_scope(db, user, _action_mine_id(action))
    return action


def _ensure_actor(db: Session, user, action: CorrectiveAction) -> None:
    """Only the assignee, the mine manager or the owning department's officer may act."""
    mine = workflow.action_mine_id(db, action)
    if user.role in ("admin", "government_officer") or not workflow.user_in_mine(db, user, mine):
        raise HTTPException(status_code=403, detail="Not permitted to act on this corrective action.")
    if action.assigned_to_id == user.id or user.role == "mine_manager":
        return
    if user.role == workflow.DEPT_ROLE.get(workflow.action_department(db, action)):
        return
    raise HTTPException(status_code=403, detail="Not permitted to act on this corrective action.")


@router.patch("/{action_id}", response_model=CorrectiveActionResponse,
               dependencies=[Depends(write_access("corrective_actions"))])
def update_action(db: DbSession, action_id: str, payload: CorrectiveActionUpdate, user: CurrentUser):
    action = service.get(db, action_id)
    ensure_mine_in_scope(db, user, _action_mine_id(action))
    _ensure_actor(db, user, action)
    if action.status == "completed":
        raise HTTPException(status_code=400, detail="Completed actions cannot be modified.")
    data = payload.model_dump(exclude_unset=True)
    if data.get("status") == "completed" or data.get("completion_date") is not None:
        raise HTTPException(
            status_code=400,
            detail="Actions are completed only by verification (submit for verification, then verify).",
        )
    if {"incident_id", "inspection_id", "alert_id"} & data.keys():
        _validate_links(
            db,
            incident_id=data.get("incident_id", action.incident_id),
            inspection_id=data.get("inspection_id", action.inspection_id),
            assigned_to_id=data.get("assigned_to_id", action.assigned_to_id),
            alert_id=data.get("alert_id", action.alert_id),
        )
    if "assigned_to_id" in data:
        workflow.validate_assignee(db, data["assigned_to_id"], workflow.action_mine_id(db, action))
    new_status = data.get("status")
    if new_status in {"pending", "in_progress", "overdue"}:
        data["completion_date"] = None
    changed = {k: v for k, v in data.items() if getattr(action, k, None) != v}
    for field, value in data.items():
        setattr(action, field, value)
    if changed:
        workflow.audit(db, user, "action.update", "corrective_action", action.id,
                       workflow.action_mine_id(db, action),
                       {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in changed.items()})
        if "assigned_to_id" in changed and action.assigned_to_id:
            workflow.notify(db, [action.assigned_to_id], mine_id=workflow.action_mine_id(db, action),
                            category="corrective_action",
                            title=f"Corrective action assigned: {action.description[:80]}",
                            body=action.description, severity=action.priority,
                            entity_type="corrective_action", entity_id=action.id,
                            event=f"assigned:{action.assigned_to_id}", exclude_user_id=user.id)
    db.commit()
    db.refresh(action)
    return action


@router.post("/{action_id}/submit", response_model=CorrectiveActionResponse,
             dependencies=[Depends(write_access("corrective_actions"))])
def submit_for_verification(db: DbSession, action_id: str, payload: ActionSubmit, user: CurrentUser):
    """The doer reports the work finished; a verifier must now confirm it."""
    action = service.get(db, action_id)
    mine = _action_mine_id(action)
    ensure_mine_in_scope(db, user, mine)
    _ensure_actor(db, user, action)
    if action.status == "completed":
        raise HTTPException(status_code=400, detail="Action is already completed.")
    action.submitted_at = workflow.now()
    action.status = "in_progress"
    action.completion_date = None
    if payload.notes:
        action.remarks = (action.remarks + "\n" if action.remarks else "") + "[submitted] " + payload.notes.strip()
    workflow.audit(db, user, "action.submitted", "corrective_action", action.id, mine,
                   {"notes": payload.notes})
    verifiers = [o.id for o in workflow.department_officers(db, mine, workflow.action_department(db, action))]
    workflow.notify(db, [v for v in verifiers if v != action.assigned_to_id], mine_id=mine,
                    category="verification", title=f"Verification requested: {action.description[:80]}",
                    body=payload.notes or action.description, severity=action.priority,
                    entity_type="corrective_action", entity_id=action.id,
                    event=f"submitted:{int(action.submitted_at.timestamp())}", exclude_user_id=user.id)
    db.commit()
    db.refresh(action)
    return action


@router.post("/{action_id}/verify", response_model=CorrectiveActionResponse,
             dependencies=[Depends(write_access("corrective_actions"))])
def verify_action(db: DbSession, action_id: str, payload: ActionVerify, user: CurrentUser):
    """Authorised officer (not the assignee) approves or rejects submitted work."""
    action = service.get(db, action_id)
    mine = _action_mine_id(action)
    ensure_mine_in_scope(db, user, mine)
    if action.status == "completed":
        raise HTTPException(status_code=400, detail="Action is already completed.")
    if action.submitted_at is None:
        raise HTTPException(status_code=400, detail="Action has not been submitted for verification.")
    if not workflow.can_verify_action(db, user, action):
        raise HTTPException(
            status_code=403,
            detail="Only an authorised officer of the owning department, other than the assignee, can verify this action.",
        )
    ts = workflow.now()
    if payload.approve:
        action.status, action.verified_by_id, action.verified_at = "completed", user.id, ts
        action.completion_date = ts
        action.verification_notes = payload.notes
    else:
        action.status, action.submitted_at = "in_progress", None
        action.verification_notes = payload.notes
    workflow.audit(db, user, "action.verified" if payload.approve else "action.rejected",
                   "corrective_action", action.id, mine, {"notes": payload.notes})
    tag = "verified" if payload.approve else "rejected"
    workflow.notify(db, [action.assigned_to_id, workflow.mine_manager_id(db, mine)], mine_id=mine,
                    category="verification",
                    title=("Verified: " if payload.approve else "Rework required: ") + action.description[:80],
                    body=payload.notes, severity=action.priority, entity_type="corrective_action",
                    entity_id=action.id, event=f"{tag}:{int(ts.timestamp())}",
                    exclude_user_id=user.id)
    db.commit()
    db.refresh(action)
    return action


@router.delete("/{action_id}", status_code=status.HTTP_409_CONFLICT,
                dependencies=[Depends(write_access("corrective_actions"))])
def delete_action(db: DbSession, action_id: str, user: CurrentUser):
    """Corrective actions are part of the compliance record and are never deleted."""
    raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                        detail="Corrective actions cannot be deleted; their history is preserved.")
