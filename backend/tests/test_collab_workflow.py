"""End-to-end collaboration workflow tests (scenarios 1-6 + security).

Every assertion is made against real database rows (alerts, incidents, corrective
actions, notifications, audit events) written through the real API/pipelines in a
throwaway SQLite database. Nothing is mocked except the identity of the caller.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.database import models
from app.services import ppe_confirm, workflow
from app.services.camera_pipeline import record_yolo_events
from app.services.governance import audit_chain

NOW = datetime.now(timezone.utc)


@pytest.fixture()
def world(db_session):
    """Two mines with their own manager and officers + one oversight user."""
    def add(model, **kw):
        row = db_session.get(model, kw["id"])
        if row is None:
            row = model(**kw)
            db_session.add(row)
        return row

    users = {
        "mgrA": add(models.User, id="c-mgr-A", email="mgrA@c.ai", full_name="Manager A", role="mine_manager", hashed_password="x"),
        "mgrB": add(models.User, id="c-mgr-B", email="mgrB@c.ai", full_name="Manager B", role="mine_manager", hashed_password="x"),
        "safe1": add(models.User, id="c-safe-1", email="s1@c.ai", full_name="Safety One", role="safety_officer", hashed_password="x", permitted_mine_ids=["c-mine-A"]),
        "safe2": add(models.User, id="c-safe-2", email="s2@c.ai", full_name="Safety Two", role="safety_officer", hashed_password="x", permitted_mine_ids=["c-mine-A"]),
        "envA": add(models.User, id="c-env-A", email="eA@c.ai", full_name="Env A", role="environmental_officer", hashed_password="x", permitted_mine_ids=["c-mine-A"]),
        "safeB": add(models.User, id="c-safe-B", email="sB@c.ai", full_name="Safety B", role="safety_officer", hashed_password="x", permitted_mine_ids=["c-mine-B"]),
        "gov": add(models.User, id="c-gov-1", email="gov@c.ai", full_name="Gov", role="government_officer", hashed_password="x", permitted_mine_ids=["c-mine-A", "c-mine-B"]),
    }
    add(models.Mine, id="c-mine-A", name="Collab A", code="C-A", mine_type="open_cast", status="operational", location="A", manager_id="c-mgr-A")
    add(models.Mine, id="c-mine-B", name="Collab B", code="C-B", mine_type="open_cast", status="operational", location="B", manager_id="c-mgr-B")
    db_session.commit()
    ppe_confirm.reset()
    return {k: v.id for k, v in users.items()} | {"A": "c-mine-A", "B": "c-mine-B"}


def _notes(db, user_id, entity_type=None, entity_id=None):
    q = select(models.Notification).where(models.Notification.user_id == user_id)
    if entity_type:
        q = q.where(models.Notification.entity_type == entity_type)
    if entity_id:
        q = q.where(models.Notification.entity_id == entity_id)
    return db.execute(q).scalars().all()


def _ai_alert(db, mine, severity="high", camera="CAM-C1", event="person_without_helmet"):
    """What the live AI pipeline does for a confirmed PPE violation."""
    ev, alert = record_yolo_events(
        db, mine_id=mine, camera_id=camera, zone_id=None, zone_name=None, event_type=event,
        severity=severity, detected_object="NO-Hardhat", confidence=0.8, model_version="test-model",
        image_ref=None, source_media_ref=None, detail="NO-Hardhat detected", raise_alert=True)
    return ev, alert


def _action(client, **kw):
    body = {"description": "Fix it", "priority": "high", "due_date": (NOW + timedelta(days=3)).isoformat()} | kw
    return client.post("/api/corrective-actions", json=body)


# ===================================================================== #
# Scenario 1 - PPE violation, end to end
# ===================================================================== #
def test_s1_ppe_violation_full_lifecycle(client, as_role, db_session, world):
    ev, alert = _ai_alert(db_session, world["A"])
    assert alert is not None
    # routed to the Safety department, not dumped on the manager
    assert alert.department == "safety"
    assert {n.user_id for n in db_session.execute(select(models.Notification).where(
        models.Notification.entity_id == alert.id)).scalars()} == {world["safe1"], world["safe2"], world["mgrA"]}
    assert _notes(db_session, world["envA"], "alert", alert.id) == []          # env officer NOT spammed
    assert _notes(db_session, world["safeB"], "alert", alert.id) == []         # other mine NOT notified

    # Safety Officer acknowledges and investigates
    as_role(world["safe1"])
    aid = alert.id
    assert client.post(f"/api/alerts/{aid}/transition", json={"to": "acknowledged"}).status_code == 200
    r = client.post(f"/api/alerts/{aid}/transition", json={"to": "investigating", "note": "Worker at Gate 3 without helmet"})
    assert r.status_code == 200 and "Gate 3" in r.json()["investigation_notes"]

    # corrective action linked to the alert; mine derived; alert moves to action_required
    r = _action(client, alert_id=aid, assigned_to_id=world["safe1"], description="Retrain worker, reissue helmet")
    assert r.status_code == 201, r.text
    action = r.json()
    assert action["mine_id"] == world["A"] and action["department"] == "safety"
    assert client.get(f"/api/alerts/{aid}").json()["lifecycle"] == "action_required"

    # Mine Manager can SEE it and the action, but cannot resolve the officer's alert
    as_role(world["mgrA"])
    assert aid in {a["id"] for a in client.get("/api/alerts").json()["items"]}
    assert action["id"] in {a["id"] for a in client.get("/api/corrective-actions").json()["items"]}
    r = client.post(f"/api/alerts/{aid}/transition", json={"to": "resolved"})
    assert r.status_code in (400, 403)

    # assignee finishes the work -> cannot self-complete, cannot self-verify
    as_role(world["safe1"])
    assert client.patch(f"/api/corrective-actions/{action['id']}", json={"status": "completed"}).status_code == 400
    r = client.post(f"/api/corrective-actions/{action['id']}/submit", json={"notes": "Done, helmet issued"})
    assert r.status_code == 200 and r.json()["lifecycle"] == "submitted_for_verification"
    assert client.post(f"/api/corrective-actions/{action['id']}/verify", json={"approve": True}).status_code == 403

    # a different Safety Officer verifies
    as_role(world["safe2"])
    r = client.post(f"/api/corrective-actions/{action['id']}/verify", json={"approve": True, "notes": "Checked on site"})
    assert r.status_code == 200 and r.json()["lifecycle"] == "completed" and r.json()["verified_by_id"] == world["safe2"]

    # alert: pending verification -> resolved by the responsible officer
    assert client.post(f"/api/alerts/{aid}/transition", json={"to": "pending_verification"}).status_code == 200
    r = client.post(f"/api/alerts/{aid}/transition", json={"to": "resolved"})
    assert r.status_code == 200 and r.json()["lifecycle"] == "resolved"

    # shared timeline shows who did what, with names only (no e-mail)
    r = client.get(f"/api/timeline/alert/{aid}")
    assert r.status_code == 200
    actions = [e["action"] for e in r.json()["events"]]
    for expected in ("alert.create", "alert.acknowledged", "alert.investigating", "alert.resolved"):
        assert expected in actions
    assert "@" not in str(r.json())
    # tamper-evident chain is still valid after all those writes
    assert audit_chain.verify_chain(db_session)["valid"] is True


def test_s1_missed_frame_never_erases_a_confirmed_violation(client, as_role, db_session, world):
    ev, alert = _ai_alert(db_session, world["A"], camera="CAM-C2")
    # later frames with NO detection change nothing: alerts are closed only by people
    ppe_confirm.update("CAM-C2", set())
    ppe_confirm.update("CAM-C2", set())
    db_session.refresh(alert)
    assert alert.status == "new" and alert.resolved_at is None


# ===================================================================== #
# Scenario 2 - critical methane
# ===================================================================== #
def test_s2_critical_methane_routes_to_environmental(client, as_role, db_session, world):
    as_role(world["envA"])
    r = client.post("/api/alerts", json={
        "mine_id": world["A"], "alert_type": "environmental", "severity": "critical",
        "title": "Methane 2.1% at Panel 3", "source": "compliance_engine"})
    assert r.status_code == 201
    a = r.json()
    assert a["department"] == "environmental"
    got = {n.user_id for n in db_session.execute(select(models.Notification).where(
        models.Notification.entity_id == a["id"])).scalars()}
    assert world["mgrA"] in got                                   # manager informed (critical)
    assert world["safe1"] not in got and world["safe2"] not in got  # safety dept not spammed

    # Safety Officer cannot act on an environmental alert; the Environmental Officer owns it
    as_role(world["safe1"])
    assert client.post(f"/api/alerts/{a['id']}/transition", json={"to": "acknowledged"}).status_code == 403
    as_role(world["envA"])
    assert client.post(f"/api/alerts/{a['id']}/transition", json={"to": "acknowledged"}).status_code == 200


def test_escalation_of_unacknowledged_critical_is_idempotent(client, as_role, db_session, world):
    _, alert = _ai_alert(db_session, world["A"], severity="critical", camera="CAM-C3")
    alert.created_at = NOW - timedelta(minutes=45)       # older than the 15 min default
    db_session.commit()
    first = workflow.escalate(db_session, [world["A"]])
    assert first["alerts"] >= 1
    db_session.refresh(alert)
    assert alert.escalation_level == 1
    esc = [n for n in _notes(db_session, world["mgrA"], "alert", alert.id) if n.category == "escalation"]
    assert len(esc) == 1
    second = workflow.escalate(db_session, [world["A"]])
    assert second["alerts"] == 0                         # no duplicate escalation
    assert len([n for n in _notes(db_session, world["mgrA"], "alert", alert.id) if n.category == "escalation"]) == 1


# ===================================================================== #
# Scenario 3 - user reports a hazard
# ===================================================================== #
def test_s3_hazard_report_workflow(client, as_role, db_session, world):
    as_role(world["envA"])
    r = client.post("/api/incidents", json={
        "mine_id": world["A"], "title": "Gas smell near ventilation shaft", "category": "gas",
        "severity": "high", "location": "Shaft 2", "description": "Strong odour reported"})
    assert r.status_code == 201
    inc = r.json()
    assert inc["department"] == "environmental" and inc["reported_by_id"] == world["envA"]
    assert world["mgrA"] in {n.user_id for n in db_session.execute(select(models.Notification).where(
        models.Notification.entity_id == inc["id"])).scalars()}

    # the reporter can track their own report; an unrelated mine cannot see it
    assert client.get(f"/api/incidents/{inc['id']}").status_code == 200
    as_role(world["safeB"])
    assert client.get(f"/api/incidents/{inc['id']}").status_code == 403

    # a safety officer (other department) cannot work on it; neither can the manager close it
    as_role(world["safe1"])
    assert client.patch(f"/api/incidents/{inc['id']}", json={"status": "investigating"}).status_code == 403
    as_role(world["mgrA"])
    assert client.patch(f"/api/incidents/{inc['id']}", json={"status": "investigating"}).status_code == 200
    assert client.patch(f"/api/incidents/{inc['id']}", json={"status": "resolved"}).status_code == 403

    # the responsible officer investigates, resolves, then closes
    as_role(world["envA"])
    assert client.patch(f"/api/incidents/{inc['id']}", json={"status": "resolved"}).status_code == 200
    assert client.patch(f"/api/incidents/{inc['id']}", json={"status": "closed"}).status_code == 200
    got = client.get(f"/api/incidents/{inc['id']}").json()
    assert got["status"] == "closed" and got["closed_by_id"] == world["envA"]
    kinds = [e["action"] for e in client.get(f"/api/timeline/incident/{inc['id']}").json()["events"]]
    assert "incident.create" in kinds and "incident.closed" in kinds


# ===================================================================== #
# Scenario 4 - failed inspection
# ===================================================================== #
def test_s4_failed_inspection_creates_one_action(client, as_role, db_session, world):
    as_role(world["mgrA"])
    r = client.post("/api/inspections", json={
        "mine_id": world["A"], "inspection_type": "safety", "inspector_id": world["safe1"],
        "scheduled_at": (NOW + timedelta(days=1)).isoformat(), "status": "scheduled"})
    assert r.status_code == 201
    iid = r.json()["id"]
    assert any(n.category == "inspection" for n in _notes(db_session, world["safe1"], "inspection", iid))

    as_role(world["safe1"])
    r = client.patch(f"/api/inspections/{iid}", json={
        "status": "completed", "compliance_result": "non_compliant", "findings": "Guard missing on conveyor"})
    assert r.status_code == 200
    acts = [a for a in client.get("/api/corrective-actions").json()["items"] if a["inspection_id"] == iid]
    assert len(acts) == 1 and acts[0]["priority"] == "high" and acts[0]["mine_id"] == world["A"]
    assert acts[0]["department"] == "safety"
    # saving the same finding again does NOT create a duplicate action
    client.patch(f"/api/inspections/{iid}", json={"notes": "second save"})
    acts = [a for a in client.get("/api/corrective-actions").json()["items"] if a["inspection_id"] == iid]
    assert len(acts) == 1
    # results cannot be silently removed
    assert client.delete(f"/api/inspections/{iid}").status_code == 409


def test_environmental_officer_limited_to_environmental_inspections(client, as_role, world):
    as_role(world["envA"])
    ok = client.post("/api/inspections", json={
        "mine_id": world["A"], "inspection_type": "environmental", "scheduled_at": NOW.isoformat()})
    assert ok.status_code == 201
    bad = client.post("/api/inspections", json={
        "mine_id": world["A"], "inspection_type": "safety", "scheduled_at": NOW.isoformat()})
    assert bad.status_code == 403


# ===================================================================== #
# Scenario 5 - overdue corrective action
# ===================================================================== #
def test_s5_overdue_action_escalates_to_owner_and_manager(client, as_role, db_session, world):
    _, alert = _ai_alert(db_session, world["A"], camera="CAM-C5")
    as_role(world["safe1"])
    r = _action(client, alert_id=alert.id, assigned_to_id=world["safe1"],
                due_date=(NOW - timedelta(days=2)).isoformat(), description="Replace damaged guard rail")
    assert r.status_code == 201
    aid = r.json()["id"]
    first = workflow.escalate(db_session, [world["A"]])
    assert first["actions"] >= 1
    for uid in (world["safe1"], world["mgrA"]):
        assert any(n.category == "overdue_action" for n in _notes(db_session, uid, "corrective_action", aid))
    count = len([n for n in db_session.execute(select(models.Notification).where(
        models.Notification.entity_id == aid, models.Notification.category == "overdue_action")).scalars()])
    workflow.escalate(db_session, [world["A"]])                        # idempotent
    assert len([n for n in db_session.execute(select(models.Notification).where(
        models.Notification.entity_id == aid, models.Notification.category == "overdue_action")).scalars()]) == count
    assert client.get(f"/api/corrective-actions/{aid}").json()["status"] == "overdue"
    kinds = [e["action"] for e in client.get(f"/api/timeline/corrective_action/{aid}").json()["events"]]
    assert "action.overdue" in kinds


# ===================================================================== #
# Scenario 6 - government oversight
# ===================================================================== #
def test_s6_government_officer_oversees_both_mines_read_only(client, as_role, db_session, world):
    _, a1 = _ai_alert(db_session, world["A"], severity="critical", camera="CAM-C6A")
    _, a2 = _ai_alert(db_session, world["B"], severity="critical", camera="CAM-C6B")
    as_role(world["gov"])
    ids = {a["id"] for a in client.get("/api/alerts").json()["items"]}
    assert {a1.id, a2.id} <= ids                                        # sees BOTH mines

    panels = client.get("/api/dashboard/role-panels").json()
    assert panels["role"] == "government_officer"
    assert {m["mine"] for m in panels["mines"]} >= {"Collab A", "Collab B"}
    assert next(m for m in panels["mines"] if m["mine"] == "Collab A")["critical_alerts"] >= 1

    # strictly read-only: every write is refused
    assert client.post("/api/alerts", json={"mine_id": world["A"], "alert_type": "safety", "title": "x"}).status_code == 403
    assert client.post(f"/api/alerts/{a1.id}/transition", json={"to": "acknowledged"}).status_code == 403
    assert client.post("/api/incidents", json={"mine_id": world["A"], "title": "x"}).status_code == 403
    assert client.post(f"/api/alerts/{a1.id}/dismiss", json={"reason": "not my call"}).status_code == 403
    assert client.get(f"/api/timeline/alert/{a1.id}").status_code == 200   # but can read the history


# ===================================================================== #
# Security
# ===================================================================== #
def test_mine_isolation_for_managers_and_officers(client, as_role, db_session, world):
    _, alert_b = _ai_alert(db_session, world["B"], camera="CAM-C7B")
    for who in ("mgrA", "safe1", "envA"):
        as_role(world[who])
        assert client.get(f"/api/alerts/{alert_b.id}").status_code == 403
        assert alert_b.id not in {a["id"] for a in client.get("/api/alerts").json()["items"]}
        assert client.post(f"/api/alerts/{alert_b.id}/transition", json={"to": "acknowledged"}).status_code == 403
        assert client.get(f"/api/timeline/alert/{alert_b.id}").status_code == 403
        assert client.post("/api/alerts", json={"mine_id": world["B"], "alert_type": "safety", "title": "x"}).status_code == 403


def test_admin_has_no_operational_write_access(client, as_role, db_session, world):
    _, alert = _ai_alert(db_session, world["A"], camera="CAM-C8")
    as_role("u-admin-0001")
    assert client.post(f"/api/alerts/{alert.id}/transition", json={"to": "acknowledged"}).status_code == 403
    assert client.post(f"/api/alerts/{alert.id}/dismiss", json={"reason": "admin cleanup"}).status_code == 403


def test_dismissal_needs_reason_and_the_responsible_officer(client, as_role, db_session, world):
    _, alert = _ai_alert(db_session, world["A"], camera="CAM-C9")
    as_role(world["mgrA"])                                              # manager may not dismiss
    assert client.post(f"/api/alerts/{alert.id}/dismiss", json={"reason": "looks fine to me"}).status_code == 403
    as_role(world["envA"])                                              # wrong department
    assert client.post(f"/api/alerts/{alert.id}/dismiss", json={"reason": "looks fine to me"}).status_code == 403
    as_role(world["safe1"])
    assert client.post(f"/api/alerts/{alert.id}/dismiss", json={"reason": "no"}).status_code == 422
    r = client.post(f"/api/alerts/{alert.id}/dismiss", json={"reason": "Person was wearing a hardhat; model error"})
    assert r.status_code == 200 and r.json()["lifecycle"] == "dismissed"
    assert "dismissed_reason" in client.get(f"/api/alerts/{alert.id}").json()
    kinds = [e for e in client.get(f"/api/timeline/alert/{alert.id}").json()["events"] if e["action"] == "alert.dismissed"]
    assert kinds and "hardhat" in kinds[0]["detail"]["reason"]


def test_assignment_must_stay_inside_the_mine_and_role(client, as_role, db_session, world):
    _, alert = _ai_alert(db_session, world["A"], camera="CAM-C10")
    as_role(world["mgrA"])
    assert client.post(f"/api/alerts/{alert.id}/assign", json={"assigned_to_id": world["safeB"]}).status_code == 400
    assert client.post(f"/api/alerts/{alert.id}/assign", json={"assigned_to_id": world["gov"]}).status_code == 400
    assert client.post(f"/api/alerts/{alert.id}/assign", json={"assigned_to_id": "u-admin-0001"}).status_code == 400
    r = client.post(f"/api/alerts/{alert.id}/assign", json={"assigned_to_id": world["safe2"]})
    assert r.status_code == 200 and r.json()["assigned_to_id"] == world["safe2"]
    assert any(n.title.startswith("Alert assigned to you") for n in _notes(db_session, world["safe2"], "alert", alert.id))


def test_workflow_states_cannot_be_bypassed(client, as_role, db_session, world):
    _, alert = _ai_alert(db_session, world["A"], camera="CAM-C11")
    as_role(world["safe1"])
    # cannot jump straight to resolved, and cannot move backwards to new
    assert client.post(f"/api/alerts/{alert.id}/transition", json={"to": "resolved"}).status_code == 400
    client.post(f"/api/alerts/{alert.id}/transition", json={"to": "acknowledged"})
    assert client.patch(f"/api/alerts/{alert.id}", json={"status": "new"}).status_code == 400
    # actions: cannot verify before submission, cannot be deleted
    a = _action(client, alert_id=alert.id, assigned_to_id=world["safe1"]).json()
    as_role(world["safe2"])
    assert client.post(f"/api/corrective-actions/{a['id']}/verify", json={"approve": True}).status_code == 400
    assert client.delete(f"/api/corrective-actions/{a['id']}").status_code == 409


def test_action_for_other_mine_alert_is_blocked(client, as_role, db_session, world):
    _, alert_b = _ai_alert(db_session, world["B"], camera="CAM-C12")
    as_role(world["safe1"])
    assert _action(client, alert_id=alert_b.id).status_code == 403


# ===================================================================== #
# Notifications: scoping, unread, read, dedupe
# ===================================================================== #
def test_notifications_inbox_is_scoped_and_markable(client, as_role, db_session, world):
    _, alert = _ai_alert(db_session, world["A"], camera="CAM-C13")
    # a legacy mine-B broadcast (user_id NULL) must NOT leak to mine-A users
    db_session.add(models.Notification(user_id=None, mine_id=world["B"], category="emergency",
                                       title="B-only broadcast", severity="high", dedupe_key="t:b-broadcast"))
    db_session.commit()
    as_role(world["safe1"])
    inbox = client.get("/api/notifications").json()
    assert any(n["entity_id"] == alert.id for n in inbox)
    assert all(n["title"] != "B-only broadcast" for n in inbox)
    mine = next(n for n in inbox if n["entity_id"] == alert.id)
    assert mine["link"] == f"/alerts?focus={alert.id}"
    before = client.get("/api/notifications/unread-count").json()["unread"]
    assert before >= 1
    assert client.post("/api/notifications/read", json={"ids": [mine["id"]]}).status_code == 204
    assert client.get("/api/notifications/unread-count").json()["unread"] == before - 1
    assert client.post("/api/notifications/read", json={"all": True}).status_code == 204
    assert client.get("/api/notifications/unread-count").json()["unread"] == 0


def test_notifications_are_not_duplicated_per_frame(client, db_session, world):
    """The same event notifies each person once, however often it is evaluated."""
    _, alert = _ai_alert(db_session, world["A"], camera="CAM-C14")
    n1 = db_session.execute(select(models.Notification).where(models.Notification.entity_id == alert.id)).scalars().all()
    workflow.route_alert(db_session, alert)          # e.g. a retry of the same routing
    db_session.commit()
    n2 = db_session.execute(select(models.Notification).where(models.Notification.entity_id == alert.id)).scalars().all()
    assert len(n2) == len(n1)


def test_internal_escalate_endpoint_is_token_protected(anon_client, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "ESCALATION_TOKEN", "")
    assert anon_client.post("/api/internal/escalate").status_code == 404           # disabled by default
    monkeypatch.setattr(settings, "ESCALATION_TOKEN", "s3cret-token-value")
    assert anon_client.post("/api/internal/escalate").status_code == 403
    assert anon_client.post("/api/internal/escalate", headers={"X-Escalation-Token": "wrong"}).status_code == 403
    assert anon_client.post("/api/internal/escalate", headers={"X-Escalation-Token": "s3cret-token-value"}).status_code == 200


# ===================================================================== #
# Role dashboards use real data
# ===================================================================== #
def test_role_panels_reflect_real_records(client, as_role, db_session, world):
    as_role(world["safe1"])
    base = {m["key"]: m["value"] for m in client.get("/api/dashboard/role-panels").json()["metrics"]}
    _ai_alert(db_session, world["A"], severity="critical", camera="CAM-C15", event="person_without_safety_vest")
    after = {m["key"]: m["value"] for m in client.get("/api/dashboard/role-panels").json()["metrics"]}
    assert after["ppe_violations"] == base["ppe_violations"] + 1
    assert after["critical_alerts"] == base["critical_alerts"] + 1
    as_role(world["mgrA"])
    mgr = client.get("/api/dashboard/role-panels").json()
    assert mgr["by_department"]["safety"]["alerts"] >= 1
    as_role(world["envA"])
    assert "latest_readings" in client.get("/api/dashboard/role-panels").json()


# ===================================================================== #
# PPE temporal confirmation
# ===================================================================== #
def test_ppe_confirmation_needs_repeated_hits():
    ppe_confirm.reset()
    t = 1000.0
    assert ppe_confirm.update("cam-x", {"no-hardhat"}, now=t) == set()            # 1st hit: not yet
    assert ppe_confirm.update("cam-x", {"no-hardhat"}, now=t + 0.5) == {"no-hardhat"}  # 2nd within window
    ppe_confirm.reset()
    # a blip separated by empty frames beyond the window never confirms
    ppe_confirm.update("cam-y", {"no-hardhat"}, now=t)
    for i in range(1, 5):
        ppe_confirm.update("cam-y", set(), now=t + i * 0.4)
    assert ppe_confirm.update("cam-y", {"no-hardhat"}, now=t + 2.4) == set()
    # a stale session (silence > TTL) starts over
    ppe_confirm.update("cam-z", {"no-gloves"}, now=t)
    assert ppe_confirm.update("cam-z", {"no-gloves"}, now=t + 120) == set()


def test_ppe_confirmation_can_be_disabled(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "PPE_CONFIRM_HITS", 1)
    assert ppe_confirm.update("cam-off", {"no-hardhat"}) == {"no-hardhat"}


def test_government_role_exists_in_directory_and_constraints(client, db_session, world):
    row = db_session.get(models.User, world["gov"])
    assert row.role == "government_officer"
    from app.api.v1.admin import ROLE_LABELS
    assert ROLE_LABELS["government_officer"] == "Government Officer"
    assert ROLE_LABELS["environmental_officer"] == "Environmental Officer"
