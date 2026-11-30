"""Incidents / problem reports router.

Lifecycle: open (submitted/reviewed) -> investigating -> action_required ->
resolved (pending verification) -> closed. The owning department's officer
investigates, resolves and closes; the mine manager sees everything, assigns
ownership and can drive work forward but cannot close another department's
technical investigation. Reports are never deleted. Every change is audited and
notifies the people responsible."""
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.mine_scope import ensure_mine_in_scope, scope_column, visible_mine_ids
from app.core.roles import write_access
from app.core.security import CurrentUser, get_current_user
from app.database.models import Incident, User
from app.database.session import get_db
from app.schemas import IncidentCreate, IncidentResponse, IncidentUpdate
from app.schemas.common import PaginatedResponse
from app.services import CrudService, workflow

router = APIRouter(prefix="/incidents", tags=["Incidents"], dependencies=[Depends(get_current_user)])
service = CrudService(Incident, default_order="occurred_at")

DbSession = Annotated[Session, Depends(get_db)]


def _validate_reporter(db: Session, reported_by_id: str | None) -> None:
    if reported_by_id is not None and db.get(User, reported_by_id) is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown reported_by_id '{reported_by_id}'.")


@router.get("", response_model=PaginatedResponse[IncidentResponse])
def list_incidents(
    db: DbSession,
    user: CurrentUser,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    mine_id: str | None = None,
    category: str | None = None,
    severity: str | None = None,
    incident_status: str | None = Query(default=None, alias="status"),
    sort: str = Query(default="occurred_at"),
    order: Literal["asc", "desc"] = "desc",
):
    items, total = service.list(
        db,
        skip=skip,
        limit=limit,
        filters={
            "mine_id": mine_id,
            "category": category,
            "severity": severity,
            "status": incident_status,
        },
        sort=sort,
        order=order,
        additional_filter=scope_column(Incident.mine_id, visible_mine_ids(db, user)),
    )
    return {"items": items, "total": total, "skip": skip, "limit": limit}


_ORDER = ["open", "investigating", "action_required", "resolved", "closed"]


def _level(db: Session, user: User, inc: Incident) -> str | None:
    """'officer' (owning department), 'manager' (mine manager) or None (view only)."""
    if user.role in ("admin", "government_officer") or not workflow.user_in_mine(db, user, inc.mine_id):
        return None
    if user.role == workflow.DEPT_ROLE.get(workflow.incident_department(inc)):
        return "officer"
    if user.role == "mine_manager":
        return "manager"
    return None


def _transition(db: Session, inc: Incident, user: User, target: str, level: str | None) -> None:
    current = inc.status
    if level is None:
        raise HTTPException(status_code=403,
                            detail="Only the responsible department or the mine manager may update this incident.")
    if target == current:
        return
    if current == "closed":
        raise HTTPException(status_code=400, detail="Closed incidents cannot be modified.")
    if target in ("resolved", "closed", "open") and level != "officer":
        raise HTTPException(status_code=403,
                            detail="Only the responsible officer can resolve, close or reopen this incident.")
    if target == "resolved" and current not in ("investigating", "action_required"):
        raise HTTPException(status_code=400, detail="Investigate the incident before resolving it.")
    if target == "closed" and current != "resolved":
        raise HTTPException(status_code=400, detail="An incident must be resolved (verified) before it is closed.")
    ts = workflow.now()
    if target in ("resolved", "closed") and inc.resolved_at is None:
        inc.resolved_at = ts
    if target == "closed":
        inc.closed_by_id, inc.closed_at = user.id, ts
    if target in ("open", "investigating", "action_required"):
        inc.resolved_at = None
        inc.closed_by_id = inc.closed_at = None
    inc.status = target
    workflow.audit(db, user, f"incident.{target}", "incident", inc.id, inc.mine_id,
                   {"from": current, "to": target})
    watchers = [o.id for o in workflow.department_officers(db, inc.mine_id, workflow.incident_department(inc))]
    watchers += [workflow.mine_manager_id(db, inc.mine_id), inc.assigned_to_id, inc.reported_by_id]
    workflow.notify(db, watchers, mine_id=inc.mine_id, category="incident",
                    title=f"Incident {target.replace('_', ' ')}: {inc.title}", body=inc.description,
                    severity=inc.severity, entity_type="incident", entity_id=inc.id,
                    event=f"{target}:{int(ts.timestamp())}", exclude_user_id=user.id)


@router.post("", response_model=IncidentResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(write_access("incidents"))])
def create_incident(db: DbSession, payload: IncidentCreate, user: CurrentUser):
    """Report an incident: routed to the responsible department in one transaction."""
    ensure_mine_in_scope(db, user, payload.mine_id)
    data = payload.model_dump()
    data["reported_by_id"] = user.id      # the reporter is always the authenticated user
    data["status"] = "open"
    if data.get("occurred_at") is None:
        data["occurred_at"] = datetime.now(timezone.utc)
    incident = Incident(**data)
    incident.department = workflow.INCIDENT_CATEGORY_DEPT.get(incident.category, "safety")
    db.add(incident)
    db.flush()
    officers = workflow.department_officers(db, incident.mine_id, incident.department)
    manager = workflow.mine_manager_id(db, incident.mine_id)
    if len(officers) == 1:
        incident.assigned_to_id = officers[0].id
    workflow.audit(db, user, "incident.create", "incident", incident.id, incident.mine_id,
                   {"category": incident.category, "severity": incident.severity,
                    "department": incident.department, "assigned_to_id": incident.assigned_to_id})
    workflow.notify(db, [*(o.id for o in officers), manager, incident.assigned_to_id],
                    mine_id=incident.mine_id, category="incident",
                    title=f"New incident report: {incident.title}", body=incident.description,
                    severity=incident.severity, entity_type="incident", entity_id=incident.id,
                    event="created", exclude_user_id=user.id)
    db.commit()
    db.refresh(incident)
    return incident


@router.get("/{incident_id}", response_model=IncidentResponse)
def get_incident(db: DbSession, incident_id: str, user: CurrentUser):
    incident = service.get(db, incident_id)
    ensure_mine_in_scope(db, user, incident.mine_id)
    return incident


@router.patch("/{incident_id}", response_model=IncidentResponse,
               dependencies=[Depends(write_access("incidents"))])
def update_incident(db: DbSession, incident_id: str, payload: IncidentUpdate, user: CurrentUser):
    incident = service.get(db, incident_id)
    ensure_mine_in_scope(db, user, incident.mine_id)
    level = _level(db, user, incident)
    if level is None:
        raise HTTPException(status_code=403,
                            detail="Only the responsible department or the mine manager may update this incident.")
    data = payload.model_dump(exclude_unset=True)
    data.pop("reported_by_id", None)           # reporter is immutable
    if "assigned_to_id" in data:
        assignee = workflow.validate_assignee(db, data.pop("assigned_to_id"), incident.mine_id)
        incident.assigned_to_id = assignee.id if assignee else None
        workflow.audit(db, user, "incident.assign", "incident", incident.id, incident.mine_id,
                       {"assigned_to_id": incident.assigned_to_id})
        if assignee:
            workflow.notify(db, [assignee.id], mine_id=incident.mine_id, category="incident",
                            title=f"Incident assigned to you: {incident.title}", body=incident.description,
                            severity=incident.severity, entity_type="incident", entity_id=incident.id,
                            event=f"assigned:{assignee.id}", exclude_user_id=user.id)
    new_status = data.pop("status", None)
    notes = data.pop("investigation_notes", None)
    if notes:
        stamp = f"[{workflow.now():%Y-%m-%d %H:%M} {user.role}] {notes.strip()}"
        incident.investigation_notes = (incident.investigation_notes + "\n" if incident.investigation_notes else "") + stamp
        workflow.audit(db, user, "incident.note", "incident", incident.id, incident.mine_id, {"note": notes})
    for field, value in data.items():
        setattr(incident, field, value)
    if new_status:
        _transition(db, incident, user, new_status, level)
    db.commit()
    db.refresh(incident)
    return incident


@router.delete("/{incident_id}", status_code=status.HTTP_409_CONFLICT,
                dependencies=[Depends(write_access("incidents"))])
def delete_incident(db: DbSession, incident_id: str, user: CurrentUser):
    """Incident reports are part of the safety record and are never deleted."""
    raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                        detail="Incidents cannot be deleted; close them instead.")
