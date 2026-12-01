"""Collaboration workflow: routing, lifecycles, notifications, escalation, audit.

One place so every endpoint (alerts, incidents, corrective actions, inspections,
AI/sensor pipelines) routes work and tells people the same way.

Design rules
------------
* No new tables: notifications -> ``notifications`` (deduped), history ->
  the tamper-evident ``audit_events`` chain (also the per-record timeline).
* Functions here only ``add``/``flush``; the CALLER commits once, so creating a
  record + assigning + notifying + auditing is a single transaction.
* Idempotent: every notification carries a dedupe key, so repeated frames,
  retries and escalation sweeps never create duplicates.
* Responsibility is by department (safety / environmental), resolved from the
  mine's staff; the Mine Manager is always kept informed but cannot close
  another department's technical work.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import (
    Alert, CameraEvent, CorrectiveAction, Incident, Inspection, Mine, Notification, User,
)
from app.services.governance import audit_chain

# --------------------------------------------------------------------------- #
# Departments & routing
# --------------------------------------------------------------------------- #
DEPT_ROLE = {
    "safety": "safety_officer",
    "environmental": "environmental_officer",
}
ALERT_TYPE_DEPT = {
    "safety": "safety",
    "equipment": "safety",
    "environmental": "environmental",
    "compliance": "environmental",
}
INCIDENT_CATEGORY_DEPT = {"gas": "environmental"}  # everything else -> safety
INSPECTION_TYPE_DEPT = {"environmental": "environmental", "compliance": "environmental"}

SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}

# Trespassing (restricted-zone / geofence breaches) is a SAFETY-OFFICER matter:
# only the mine's safety officers are notified, never the manager or the
# environmental officer. (If a mine has no safety officer the manager is the
# fallback so the alert cannot go unseen.)
TRESPASS_EVENTS = frozenset({"restricted_zone_entry", "vehicle_in_restricted_area", "geofence_breach"})


def alert_is_trespass(db: Session, alert: Alert) -> bool:
    if not alert.source_event_id:
        return False
    ev = db.get(CameraEvent, alert.source_event_id)
    return ev is not None and ev.event_type in TRESPASS_EVENTS


def alert_department(alert: Alert) -> str:
    return alert.department or ALERT_TYPE_DEPT.get(alert.alert_type, "safety")


def incident_department(inc: Incident) -> str:
    return inc.department or INCIDENT_CATEGORY_DEPT.get(inc.category, "safety")


def inspection_department(insp: Inspection) -> str:
    return INSPECTION_TYPE_DEPT.get(insp.inspection_type, "safety")


def now() -> datetime:
    return datetime.now(timezone.utc)


def _tz(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# People
# --------------------------------------------------------------------------- #
def mine_manager_id(db: Session, mine_id: str | None) -> str | None:
    if not mine_id:
        return None
    return db.scalar(select(Mine.manager_id).where(Mine.id == mine_id))


def department_officers(db: Session, mine_id: str | None, department: str) -> list[User]:
    """Active officers of a department whose permitted mines include mine_id."""
    role = DEPT_ROLE.get(department)
    if role is None or not mine_id:
        return []
    users = db.execute(
        select(User).where(User.role == role, User.is_active.is_(True))
    ).scalars().all()
    return [u for u in users if mine_id in (u.permitted_mine_ids or [])]


def user_in_mine(db: Session, user: User, mine_id: str | None) -> bool:
    if mine_id is None:
        return True
    if user.role == "admin":
        return True
    if user.role == "mine_manager":
        return mine_manager_id(db, mine_id) == user.id
    return mine_id in (user.permitted_mine_ids or [])


def validate_assignee(db: Session, assignee_id: str | None, mine_id: str | None) -> User | None:
    """Assignee must be an active operational user who belongs to the mine."""
    if assignee_id is None:
        return None
    u = db.get(User, assignee_id)
    if u is None or not u.is_active:
        raise HTTPException(status_code=400, detail=f"Unknown assigned_to_id '{assignee_id}'.")
    if u.role in ("admin", "government_officer"):
        raise HTTPException(
            status_code=400,
            detail="Work cannot be assigned to this role; choose a mine officer or manager.",
        )
    if not user_in_mine(db, u, mine_id):
        raise HTTPException(status_code=400, detail="Assignee is not assigned to this mine.")
    return u


# --------------------------------------------------------------------------- #
# Audit + notifications (flush only; caller commits)
# --------------------------------------------------------------------------- #
def audit(db: Session, user: User | None, action: str, entity_type: str, entity_id: str,
          mine_id: str | None, payload: dict | None = None) -> None:
    audit_chain.append_event(
        db, actor_id=user.id if user else None, actor_role=user.role if user else "system",
        action=action, entity_type=entity_type, entity_id=entity_id, mine_id=mine_id,
        payload=payload, commit=False,
    )


def notify(db: Session, user_ids: Iterable[str | None], *, mine_id: str | None, category: str,
           title: str, body: str | None, severity: str, entity_type: str, entity_id: str,
           event: str, exclude_user_id: str | None = None) -> list[Notification]:
    """One notification per distinct recipient; deduped by (entity, event, user)."""
    created: list[Notification] = []
    for uid in dict.fromkeys(u for u in user_ids if u and u != exclude_user_id):
        key = f"{entity_type}:{entity_id}:{event}:{uid}"
        if db.scalar(select(Notification.id).where(Notification.dedupe_key == key)):
            continue
        n = Notification(
            user_id=uid, mine_id=mine_id, category=category, title=title[:255],
            body=(body or "")[:1000], severity=severity, entity_type=entity_type,
            entity_id=entity_id, dedupe_key=key,
        )
        db.add(n)
        created.append(n)
    if created:
        db.flush()
    return created


def route_alert(db: Session, alert: Alert, actor: User | None = None) -> None:
    """Assign department + owner, notify the right people, audit. No commit.

    primary : the department's officers for this mine (always notified)
    manager : notified for high/critical (and medium when no officer exists)
    fallback: no department officer registered -> the mine manager owns it
    """
    alert.department = alert.department or ALERT_TYPE_DEPT.get(alert.alert_type, "safety")
    officers = department_officers(db, alert.mine_id, alert.department)
    manager = mine_manager_id(db, alert.mine_id)
    if alert.assigned_to_id is None:
        if len(officers) == 1:
            alert.assigned_to_id = officers[0].id
        elif not officers and manager:
            alert.assigned_to_id = manager       # never leave it ownerless
    audit(db, actor, "alert.create", "alert", alert.id, alert.mine_id,
          {"department": alert.department, "severity": alert.severity, "source": alert.source,
           "assigned_to_id": alert.assigned_to_id})
    recipients = [o.id for o in officers]
    if alert_is_trespass(db, alert):
        safety = department_officers(db, alert.mine_id, "safety")
        recipients = [o.id for o in safety] or [manager]       # safety officers ONLY
        if alert.assigned_to_id and alert.assigned_to_id not in recipients:
            recipients.append(alert.assigned_to_id)
    else:
        if SEVERITY_RANK.get(alert.severity, 1) >= SEVERITY_RANK["high"]:
            recipients.append(manager)
        elif alert.severity == "medium" and not officers:
            recipients.append(manager)
        recipients.append(alert.assigned_to_id)
    notify(
        db, recipients, mine_id=alert.mine_id, category="alert",
        title=f"{alert.severity.upper()} alert: {alert.title}",
        body=alert.description, severity=alert.severity,
        entity_type="alert", entity_id=alert.id, event="created",
        exclude_user_id=actor.id if actor else None,
    )


# --------------------------------------------------------------------------- #
# Alert lifecycle
# --------------------------------------------------------------------------- #
ALERT_LIFECYCLE = ["new", "acknowledged", "investigating", "action_required",
                   "pending_verification", "resolved"]


def alert_lifecycle(alert: Alert) -> str:
    if alert.status == "resolved":
        return "dismissed" if alert.dismissed_reason else "resolved"
    if alert.status == "investigating" and alert.stage in ("action_required", "pending_verification"):
        return alert.stage
    return alert.status


def alert_actor_level(db: Session, user: User, alert: Alert) -> str | None:
    """'officer' (owning department), 'manager' (mine manager) or None."""
    if user.role in ("admin", "government_officer") or not user_in_mine(db, user, alert.mine_id):
        return None
    if user.role == DEPT_ROLE.get(alert_department(alert)):
        return "officer"
    if user.role == "mine_manager":
        return "manager"
    return None


def transition_alert(db: Session, alert: Alert, user: User, target: str, note: str | None = None) -> None:
    """Move an alert through its lifecycle with role/department/ordering checks."""
    current = alert_lifecycle(alert)
    level = alert_actor_level(db, user, alert)
    if level is None:
        raise HTTPException(
            status_code=403,
            detail="Only the responsible department or the mine manager may act on this alert.",
        )
    if current in ("resolved", "dismissed"):
        raise HTTPException(status_code=400, detail="Resolved alerts cannot be modified.")
    if target not in ALERT_LIFECYCLE:
        raise HTTPException(status_code=422, detail=f"Unknown alert state '{target}'.")
    if target == "resolved":
        if level != "officer":
            raise HTTPException(status_code=403,
                                detail="Only the responsible officer can verify and resolve this alert.")
        if current != "pending_verification":
            raise HTTPException(
                status_code=400,
                detail="Alert must be 'pending_verification' before it can be resolved.",
            )
    idx, cur_idx = ALERT_LIFECYCLE.index(target), ALERT_LIFECYCLE.index(current)
    if idx < cur_idx and not (target == "investigating"
                              and current in ("action_required", "pending_verification")):
        raise HTTPException(status_code=400,
                            detail=f"Cannot move an alert from {current} back to {target}.")
    if idx == cur_idx:
        return

    ts = now()
    if alert.acknowledged_at is None and target != "new":
        alert.acknowledged_at = ts
    if target in ("new", "acknowledged", "investigating"):
        alert.status, alert.stage = target, None
    elif target in ("action_required", "pending_verification"):
        alert.status, alert.stage = "investigating", target
    elif target == "resolved":
        alert.status, alert.stage = "resolved", None
        alert.resolved_at, alert.resolved_by_id = ts, user.id
    if note:
        stamp = f"[{ts:%Y-%m-%d %H:%M} {user.role}] {note.strip()}"
        alert.investigation_notes = (
            f"{alert.investigation_notes}\n{stamp}" if alert.investigation_notes else stamp
        )

    audit(db, user, f"alert.{target}", "alert", alert.id, alert.mine_id,
          {"from": current, "to": target, "note": note})
    watchers = [o.id for o in department_officers(db, alert.mine_id, alert_department(alert))]
    if not alert_is_trespass(db, alert):          # trespass stays with the safety officers
        watchers += [mine_manager_id(db, alert.mine_id)]
    watchers += [alert.assigned_to_id]
    notify(db, watchers, mine_id=alert.mine_id, category="alert",
           title=f"Alert {target.replace('_', ' ')}: {alert.title}", body=note,
           severity=alert.severity, entity_type="alert", entity_id=alert.id,
           event=f"{target}:{int(ts.timestamp())}", exclude_user_id=user.id)


def dismiss_alert(db: Session, alert: Alert, user: User, reason: str) -> None:
    if not reason or len(reason.strip()) < 5:
        raise HTTPException(status_code=422, detail="A dismissal reason (min 5 characters) is required.")
    if alert_actor_level(db, user, alert) != "officer":
        raise HTTPException(status_code=403, detail="Only the responsible officer can dismiss an alert.")
    if alert.status == "resolved":
        raise HTTPException(status_code=400, detail="Resolved alerts cannot be modified.")
    ts = now()
    alert.status, alert.stage = "resolved", None
    alert.dismissed_reason, alert.dismissed_by_id = reason.strip(), user.id
    alert.resolved_at, alert.resolved_by_id = ts, user.id
    if alert.acknowledged_at is None:
        alert.acknowledged_at = ts
    audit(db, user, "alert.dismissed", "alert", alert.id, alert.mine_id, {"reason": reason.strip()})


# --------------------------------------------------------------------------- #
# Corrective actions
# --------------------------------------------------------------------------- #
def action_mine_id(db: Session, a: CorrectiveAction) -> str | None:
    if a.mine_id:
        return a.mine_id
    for model, key in ((Incident, a.incident_id), (Inspection, a.inspection_id), (Alert, a.alert_id)):
        if key:
            row = db.get(model, key)
            if row is not None:
                return row.mine_id
    return None


def action_department(db: Session, a: CorrectiveAction) -> str:
    if a.department:
        return a.department
    if a.alert_id and (al := db.get(Alert, a.alert_id)):
        return alert_department(al)
    if a.incident_id and (inc := db.get(Incident, a.incident_id)):
        return incident_department(inc)
    if a.inspection_id and (insp := db.get(Inspection, a.inspection_id)):
        return inspection_department(insp)
    return "safety"


def action_lifecycle(a: CorrectiveAction) -> str:
    if a.verified_at is not None and a.status == "completed":
        return "completed"
    if a.status == "completed":
        return "completed"          # legacy rows completed before verification existed
    if a.status == "overdue":
        return "overdue"
    if a.submitted_at is not None:
        return "submitted_for_verification"
    if a.status == "in_progress":
        return "in_progress"
    return "assigned" if a.assigned_to_id else "open"


def can_verify_action(db: Session, user: User, a: CorrectiveAction) -> bool:
    return (
        user.role == DEPT_ROLE.get(action_department(db, a))
        and user_in_mine(db, user, action_mine_id(db, a))
        and a.assigned_to_id != user.id          # nobody verifies their own work
    )


def create_action_for_finding(db: Session, *, source_key: str, mine_id: str, description: str,
                              priority: str, department: str, actor: User | None,
                              inspection_id: str | None = None, incident_id: str | None = None,
                              alert_id: str | None = None, days: int = 14) -> CorrectiveAction | None:
    """Create ONE corrective action per source finding (deduped by source_key)."""
    existing = db.scalar(select(CorrectiveAction).where(
        CorrectiveAction.source_key == source_key,
        CorrectiveAction.status != "completed",
    ))
    if existing is not None:
        return None
    officers = department_officers(db, mine_id, department)
    owner = officers[0].id if len(officers) == 1 else mine_manager_id(db, mine_id)
    action = CorrectiveAction(
        description=description, priority=priority, status="pending",
        due_date=now() + timedelta(days=days), assigned_to_id=owner, mine_id=mine_id,
        department=department, inspection_id=inspection_id, incident_id=incident_id,
        alert_id=alert_id, source_key=source_key, created_by_id=actor.id if actor else None,
    )
    db.add(action)
    db.flush()
    audit(db, actor, "action.create", "corrective_action", action.id, mine_id,
          {"source_key": source_key, "assigned_to_id": owner, "priority": priority})
    notify(db, [owner, mine_manager_id(db, mine_id)], mine_id=mine_id, category="corrective_action",
           title=f"Corrective action assigned: {description[:80]}", body=description,
           severity=priority, entity_type="corrective_action", entity_id=action.id, event="assigned",
           exclude_user_id=actor.id if actor else None)
    return action


# --------------------------------------------------------------------------- #
# Escalation (idempotent; lazy + externally triggerable)
# --------------------------------------------------------------------------- #
def escalate(db: Session, mine_ids: list[str] | None = None) -> dict[str, int]:
    """Escalate stale alerts and overdue actions. Safe to call repeatedly."""
    t = now()
    stats = {"alerts": 0, "actions": 0}

    q = select(Alert).where(Alert.status == "new", Alert.escalation_level == 0,
                            Alert.severity.in_(("critical", "high")))
    if mine_ids is not None:
        q = q.where(Alert.mine_id.in_(mine_ids or ["__none__"]))
    for a in db.execute(q).scalars().all():
        limit = settings.ESCALATE_CRITICAL_MINUTES if a.severity == "critical" else settings.ESCALATE_HIGH_MINUTES
        if _tz(a.created_at) > t - timedelta(minutes=limit):
            continue
        a.escalation_level, a.escalated_at = 1, t
        manager = None if alert_is_trespass(db, a) else mine_manager_id(db, a.mine_id)
        officers = [o.id for o in department_officers(db, a.mine_id, alert_department(a))]
        audit(db, None, "alert.escalated", "alert", a.id, a.mine_id,
              {"unacknowledged_minutes": limit, "severity": a.severity})
        notify(db, [manager, *officers], mine_id=a.mine_id, category="escalation",
               title=f"ESCALATED (unacknowledged {limit} min): {a.title}", body=a.description,
               severity="critical", entity_type="alert", entity_id=a.id, event="escalated")
        stats["alerts"] += 1

    q2 = select(CorrectiveAction).where(CorrectiveAction.status.in_(("pending", "in_progress", "overdue")))
    for act in db.execute(q2).scalars().all():
        mine = action_mine_id(db, act)
        if mine_ids is not None and mine not in mine_ids:
            continue
        if _tz(act.due_date) >= t or act.verified_at is not None:
            continue
        if act.status != "overdue":
            act.status = "overdue"
        manager = mine_manager_id(db, mine)
        officers = [o.id for o in department_officers(db, mine, action_department(db, act))]
        made = notify(db, [act.assigned_to_id, manager, *officers], mine_id=mine,
                      category="overdue_action",
                      title=f"Overdue {act.priority} corrective action",
                      body=act.description,
                      severity="critical" if act.priority == "critical" else "high",
                      entity_type="corrective_action", entity_id=act.id, event="overdue")
        if made:
            audit(db, None, "action.overdue", "corrective_action", act.id, mine,
                  {"due_date": act.due_date.isoformat(), "notified": len(made)})
            stats["actions"] += 1
    db.commit()
    return stats


# --------------------------------------------------------------------------- #
# Inspections
# --------------------------------------------------------------------------- #
def ensure_inspection_type_allowed(user: User, inspection_type: str | None) -> None:
    """Environmental officers conduct environmental/compliance inspections only."""
    if user.role == "environmental_officer" and inspection_type not in ("environmental", "compliance"):
        raise HTTPException(
            status_code=403,
            detail="Environmental officers can only conduct environmental or compliance inspections.",
        )


def on_inspection_failed(db: Session, insp: Inspection, actor: User | None, failed_items=None) -> list[CorrectiveAction]:
    """A failed inspection creates (or links) corrective actions. No commit.

    One action per failed checklist item, or one for the inspection when there
    are no itemised failures. Deduplicated by source_key, so re-submitting or
    re-saving the same finding never creates a second action.
    """
    if insp.compliance_result not in ("non_compliant", "partial"):
        return []
    dept = inspection_department(insp)
    created: list[CorrectiveAction] = []
    findings = list(failed_items or [])
    if findings:
        for it in findings[:20]:
            a = create_action_for_finding(
                db, source_key=f"inspection:{insp.id}:item:{it.id}", mine_id=insp.mine_id,
                description=f"Inspection finding: {it.label}" + (f" - {it.comment}" if it.comment else ""),
                priority="high", department=dept, actor=actor, inspection_id=insp.id)
            if a:
                created.append(a)
    else:
        a = create_action_for_finding(
            db, source_key=f"inspection:{insp.id}", mine_id=insp.mine_id,
            description=f"Resolve non-compliance recorded in {insp.inspection_type} inspection"
                        + (f": {insp.findings[:200]}" if insp.findings else ""),
            priority="high", department=dept, actor=actor, inspection_id=insp.id)
        if a:
            created.append(a)
    notify(db, [mine_manager_id(db, insp.mine_id), *(o.id for o in department_officers(db, insp.mine_id, dept))],
           mine_id=insp.mine_id, category="inspection",
           title=f"Inspection failed ({insp.inspection_type}): {len(created) or 'existing'} corrective action(s)",
           body=insp.findings, severity="high", entity_type="inspection", entity_id=insp.id,
           event="failed", exclude_user_id=actor.id if actor else None)
    return created
