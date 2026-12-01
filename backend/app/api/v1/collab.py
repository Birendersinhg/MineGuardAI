"""Cross-role collaboration endpoints.

* /notifications          scoped inbox, unread count, mark read (deep links)
* /timeline/{type}/{id}   shared activity timeline (from the tamper-evident audit chain)
* /dashboard/role-panels  role-specific operational panels (real, mine-scoped queries)
* /internal/escalate      idempotent escalation sweep for an external scheduler
"""
from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.v1.corrective_actions import _action_scope_filter
from app.core.config import settings
from app.core.mine_scope import ensure_mine_in_scope, scope_column, visible_mine_ids
from app.core.security import CurrentUser
from app.database.models import (
    Alert, AuditEvent, CameraEvent, CorrectiveAction, EmergencyEvent, EnvironmentalReading,
    Incident, Inspection, Mine, Notification,
)
from app.database.session import get_db
from app.services import workflow

router = APIRouter(tags=["Collaboration"])
DbSession = Annotated[Session, Depends(get_db)]

_LINKS = {
    "alert": "/alerts?focus={id}",
    "incident": "/incidents?focus={id}",
    "corrective_action": "/corrective-actions?focus={id}",
    "inspection": "/inspections?focus={id}",
    "emergency_event": "/governance/emergency",
    "mine": "/governance/geofencing",
}


def _out(n: Notification) -> dict:
    tmpl = _LINKS.get(n.entity_type or "")
    return {
        "id": n.id, "mine_id": n.mine_id, "category": n.category, "title": n.title,
        "body": n.body, "severity": n.severity, "entity_type": n.entity_type,
        "entity_id": n.entity_id, "read_at": n.read_at, "created_at": n.created_at,
        "link": tmpl.format(id=n.entity_id) if tmpl and n.entity_id else None,
    }


def _inbox_filter(db: Session, user):
    """Own notifications + platform/mine broadcasts that are inside the user's scope."""
    ids = visible_mine_ids(db, user)
    broadcast = Notification.user_id.is_(None) & (
        Notification.mine_id.is_(None) | scope_column(Notification.mine_id, ids)
    )
    return (Notification.user_id == user.id) | broadcast


def _lazy_escalate(db: Session, user) -> None:
    """Opportunistic, idempotent escalation scoped to the caller's mines."""
    try:
        ids = visible_mine_ids(db, user)
        workflow.escalate(db, ids)
    except Exception:  # noqa: BLE001 - escalation must never break the inbox
        db.rollback()


# --------------------------------------------------------------------------- #
# Notifications
# --------------------------------------------------------------------------- #
@router.get("/notifications")
def list_notifications(db: DbSession, user: CurrentUser, unread_only: bool = False,
                       limit: int = Query(default=100, ge=1, le=200)):
    _lazy_escalate(db, user)
    stmt = select(Notification).where(_inbox_filter(db, user))
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    rows = db.execute(stmt.order_by(Notification.created_at.desc()).limit(limit)).scalars().all()
    return [_out(n) for n in rows]


@router.get("/notifications/unread-count")
def unread_count(db: DbSession, user: CurrentUser):
    n = db.scalar(select(func.count()).select_from(Notification).where(
        _inbox_filter(db, user), Notification.read_at.is_(None)))
    return {"unread": n or 0}


@router.post("/notifications/read", status_code=204)
def mark_read(payload: dict, db: DbSession, user: CurrentUser):
    stmt = select(Notification).where(_inbox_filter(db, user), Notification.read_at.is_(None))
    if not payload.get("all"):
        ids = payload.get("ids") or []
        stmt = stmt.where(Notification.id.in_(ids))
    ts = datetime.now(timezone.utc)
    for n in db.execute(stmt).scalars().all():
        n.read_at = ts
    db.commit()


# --------------------------------------------------------------------------- #
# Timeline (the audit chain, filtered to one record and to what the caller may see)
# --------------------------------------------------------------------------- #
_ENTITY_MODELS = {
    "alert": Alert, "incident": Incident, "inspection": Inspection,
    "emergency_event": EmergencyEvent, "corrective_action": CorrectiveAction,
}


@router.get("/timeline/{entity_type}/{entity_id}")
def timeline(entity_type: str, entity_id: str, db: DbSession, user: CurrentUser):
    model = _ENTITY_MODELS.get(entity_type)
    if model is None:
        raise HTTPException(status_code=404, detail="Unknown record type.")
    row = db.get(model, entity_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Record not found.")
    mine_id = (workflow.action_mine_id(db, row) if entity_type == "corrective_action"
               else row.mine_id)
    ensure_mine_in_scope(db, user, mine_id)

    events = db.execute(
        select(AuditEvent).where(AuditEvent.entity_type == entity_type,
                                 AuditEvent.entity_id == entity_id).order_by(AuditEvent.seq)
    ).scalars().all()
    items = []
    for e in events:
        payload = dict(e.payload_json or {})
        actor = payload.pop("_actor", None) or {}
        items.append({
            "seq": e.seq, "action": e.action, "actor_role": e.actor_role,
            # name only: no e-mail or other personal details are exposed
            "actor_name": actor.get("full_name"), "at": e.created_at,
            "detail": {k: v for k, v in payload.items() if v not in (None, "")},
        })
    if not any(i["action"].endswith(".create") for i in items):
        items.insert(0, {"seq": 0, "action": f"{entity_type}.recorded", "actor_role": None,
                         "actor_name": None, "at": row.created_at, "detail": {}})
    return {"entity_type": entity_type, "entity_id": entity_id, "events": items}


# --------------------------------------------------------------------------- #
# Role dashboards
# --------------------------------------------------------------------------- #
OPEN_ALERT = Alert.status != "resolved"
OPEN_INCIDENT = Incident.status.not_in(("resolved", "closed"))


def _m(key: str, label: str, value, tone: str = "neutral") -> dict:
    return {"key": key, "label": label, "value": value, "tone": tone}


@router.get("/dashboard/role-panels")
def role_panels(db: DbSession, user: CurrentUser, mine_id: str | None = None):
    ensure_mine_in_scope(db, user, mine_id)
    ids = visible_mine_ids(db, user)
    if mine_id:
        ids = [mine_id]
    now = datetime.now(timezone.utc)
    day = now - timedelta(hours=24)

    def count(model, *conds) -> int:
        mcol = model.mine_id
        return db.scalar(select(func.count()).select_from(model)
                         .where(scope_column(mcol, ids), *conds)) or 0

    def actions(*conds) -> int:
        stmt = select(func.count()).select_from(CorrectiveAction).where(*conds)
        flt = _action_scope_filter(db, user) if mine_id is None else (
            CorrectiveAction.mine_id == mine_id)
        if flt is not None:
            stmt = stmt.where(flt)
        return db.scalar(stmt) or 0

    overdue_c = or_(CorrectiveAction.status == "overdue",
                    (CorrectiveAction.status.in_(("pending", "in_progress"))
                     & (CorrectiveAction.due_date < now)))
    safety_alert = Alert.alert_type.in_(("safety", "equipment"))
    env_alert = Alert.alert_type.in_(("environmental", "compliance"))
    role = user.role
    out: dict = {"role": role, "generated_at": now, "metrics": []}

    if role == "safety_officer":
        out["metrics"] = [
            _m("ppe_violations", "Active PPE violations",
               count(Alert, OPEN_ALERT, Alert.source.in_(("yolo", "camera_pipeline")), safety_alert), "danger"),
            _m("critical_alerts", "Critical safety alerts",
               count(Alert, OPEN_ALERT, safety_alert, Alert.severity == "critical"), "danger"),
            _m("open_incidents", "Open incidents",
               count(Incident, OPEN_INCIDENT, Incident.category != "gas")),
            _m("pending_investigation", "Pending investigations",
               count(Alert, Alert.status.in_(("new", "acknowledged")), safety_alert), "warn"),
            _m("upcoming_inspections", "Safety inspections (next 7 days)",
               count(Inspection, Inspection.status == "scheduled", Inspection.inspection_type != "environmental",
                     Inspection.scheduled_at <= now + timedelta(days=7))),
            _m("high_risk_hazards", "High-risk open incidents",
               count(Incident, OPEN_INCIDENT, Incident.category != "gas", Incident.severity.in_(("high", "critical"))), "warn"),
            _m("overdue_actions", "Overdue safety actions",
               actions(overdue_c, or_(CorrectiveAction.department == "safety", CorrectiveAction.department.is_(None))), "danger"),
            _m("ppe_activity", "PPE detections (24h)", count(CameraEvent, CameraEvent.occurred_at >= day)),
        ]
    elif role == "environmental_officer":
        latest = []
        for param in db.scalars(select(EnvironmentalReading.parameter).where(
                scope_column(EnvironmentalReading.mine_id, ids)).distinct().limit(12)).all():
            r = db.scalars(select(EnvironmentalReading).where(
                scope_column(EnvironmentalReading.mine_id, ids), EnvironmentalReading.parameter == param
            ).order_by(EnvironmentalReading.recorded_at.desc()).limit(1)).first()
            if r:
                latest.append({"parameter": r.parameter, "value": r.value, "unit": r.unit,
                               "status": r.status, "threshold": r.threshold, "recorded_at": r.recorded_at})
        out["latest_readings"] = latest
        out["metrics"] = [
            _m("open_env_alerts", "Open environmental alerts", count(Alert, OPEN_ALERT, env_alert), "warn"),
            _m("critical_env", "Critical conditions",
               count(Alert, OPEN_ALERT, env_alert, Alert.severity == "critical"), "danger"),
            _m("violations_24h", "Threshold violations (24h)",
               count(EnvironmentalReading, EnvironmentalReading.status == "violation",
                     EnvironmentalReading.recorded_at >= day), "danger"),
            _m("env_incidents", "Open environmental incidents",
               count(Incident, OPEN_INCIDENT, Incident.category == "gas")),
            _m("pending_inspections", "Pending environmental inspections",
               count(Inspection, Inspection.status.in_(("scheduled", "in_progress")),
                     Inspection.inspection_type.in_(("environmental", "compliance")))),
            _m("overdue_actions", "Overdue environmental actions",
               actions(overdue_c, CorrectiveAction.department == "environmental"), "danger"),
            _m("readings_24h", "Readings recorded (24h)",
               count(EnvironmentalReading, EnvironmentalReading.recorded_at >= day)),
        ]
    elif role == "mine_manager":
        def dept(d_alert, d_cat, d_dept):
            return {
                "alerts": count(Alert, OPEN_ALERT, d_alert),
                "incidents": count(Incident, OPEN_INCIDENT, d_cat),
                "actions": actions(CorrectiveAction.status != "completed",
                                   (CorrectiveAction.department == d_dept) if d_dept == "environmental"
                                   else or_(CorrectiveAction.department == d_dept, CorrectiveAction.department.is_(None))),
            }
        out["by_department"] = {
            "safety": dept(safety_alert, Incident.category != "gas", "safety"),
            "environmental": dept(env_alert, Incident.category == "gas", "environmental"),
        }
        out["metrics"] = [
            _m("critical_alerts", "Open critical alerts", count(Alert, OPEN_ALERT, Alert.severity == "critical"), "danger"),
            _m("unacknowledged", "Unacknowledged alerts", count(Alert, Alert.status == "new"), "warn"),
            _m("unresolved_incidents", "Unresolved incidents", count(Incident, OPEN_INCIDENT), "warn"),
            _m("overdue_actions", "Overdue corrective actions", actions(overdue_c), "danger"),
            _m("inspections_pending", "Inspections pending",
               count(Inspection, Inspection.status.in_(("scheduled", "in_progress")))),
            _m("inspections_overdue", "Inspections overdue",
               count(Inspection, Inspection.status == "scheduled", Inspection.scheduled_at < now), "danger"),
            _m("env_warnings", "Environmental violations (24h)",
               count(EnvironmentalReading, EnvironmentalReading.status == "violation",
                     EnvironmentalReading.recorded_at >= day), "warn"),
            _m("escalated", "Escalated alerts", count(Alert, OPEN_ALERT, Alert.escalation_level > 0), "danger"),
        ]
    elif role == "government_officer":
        mines = db.execute(select(Mine).where(scope_column(Mine.id, ids)).order_by(Mine.name)).scalars().all()
        rows = []
        for mn in mines:
            def c(model, *conds):
                return db.scalar(select(func.count()).select_from(model).where(model.mine_id == mn.id, *conds)) or 0
            rows.append({
                "mine_id": mn.id, "mine": mn.name,
                "open_alerts": c(Alert, OPEN_ALERT),
                "critical_alerts": c(Alert, OPEN_ALERT, Alert.severity == "critical"),
                "unresolved_incidents": c(Incident, OPEN_INCIDENT),
                "overdue_actions": db.scalar(select(func.count()).select_from(CorrectiveAction).where(
                    CorrectiveAction.mine_id == mn.id, overdue_c)) or 0,
            })
        out["mines"] = rows
        out["metrics"] = [
            _m("mines", "Mines under oversight", len(rows)),
            _m("critical_alerts", "Open critical alerts", sum(r["critical_alerts"] for r in rows), "danger"),
            _m("unresolved_incidents", "Unresolved incidents", sum(r["unresolved_incidents"] for r in rows), "warn"),
            _m("overdue_actions", "Overdue corrective actions", sum(r["overdue_actions"] for r in rows), "danger"),
        ]
    return out


# --------------------------------------------------------------------------- #
# External scheduler hook
# --------------------------------------------------------------------------- #
@router.post("/internal/escalate")
def internal_escalate(db: DbSession, x_escalation_token: Annotated[str | None, Header()] = None):
    """Idempotent sweep. Disabled (404) unless ESCALATION_TOKEN is configured."""
    if not settings.ESCALATION_TOKEN:
        raise HTTPException(status_code=404, detail="Not found.")
    if not x_escalation_token or not hmac.compare_digest(x_escalation_token, settings.ESCALATION_TOKEN):
        raise HTTPException(status_code=403, detail="Invalid token.")
    return workflow.escalate(db, None)


# --------------------------------------------------------------------------- #
# People a piece of work can be assigned to (assignee pickers)
# --------------------------------------------------------------------------- #
@router.get("/mine-staff")
def mine_staff(mine_id: str, db: DbSession, user: CurrentUser):
    """Active operational people of one mine (manager + officers). Names and roles only."""
    from app.database.models import User

    ensure_mine_in_scope(db, user, mine_id)
    if user.role in ("government_officer",):
        raise HTTPException(status_code=403, detail="Oversight role cannot assign work.")
    people = []
    mgr = workflow.mine_manager_id(db, mine_id)
    if mgr and (m := db.get(User, mgr)) and m.is_active:
        people.append(m)
    for u in db.execute(select(User).where(
            User.role.in_(("safety_officer", "environmental_officer")), User.is_active.is_(True))).scalars():
        if mine_id in (u.permitted_mine_ids or []):
            people.append(u)
    return [{"id": u.id, "name": u.full_name, "role": u.role} for u in people]
