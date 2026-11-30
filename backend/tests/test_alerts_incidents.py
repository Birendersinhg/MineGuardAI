"""Alert workflow + incident API tests."""
from datetime import datetime, timedelta, timezone


def test_alert_lifecycle(ops_client):
    """new -> acknowledged -> investigating -> action_required -> pending_verification -> resolved."""
    r = ops_client.post("/api/alerts", json={
        "mine_id": "m-test-0001", "alert_type": "safety", "title": "Lifecycle alert",
        "severity": "high", "source": "manual",
    })
    assert r.status_code == 201
    alert_id = r.json()["id"]
    assert r.json()["acknowledged_at"] is None and r.json()["lifecycle"] == "new"
    assert r.json()["department"] == "safety"

    # resolving before verification is blocked
    r = ops_client.post(f"/api/alerts/{alert_id}/transition", json={"to": "resolved"})
    assert r.status_code == 400
    r = ops_client.patch(f"/api/alerts/{alert_id}", json={"status": "resolved"})
    assert r.status_code == 400

    r = ops_client.patch(f"/api/alerts/{alert_id}", json={"status": "acknowledged"})  # legacy path
    assert r.status_code == 200 and r.json()["acknowledged_at"] is not None

    for state in ("investigating", "action_required", "pending_verification"):
        r = ops_client.post(f"/api/alerts/{alert_id}/transition", json={"to": state, "note": f"to {state}"})
        assert r.status_code == 200 and r.json()["lifecycle"] == state

    r = ops_client.post(f"/api/alerts/{alert_id}/transition", json={"to": "resolved"})
    assert r.status_code == 200 and r.json()["resolved_at"] is not None
    assert r.json()["lifecycle"] == "resolved"

    # resolved is final
    assert ops_client.patch(f"/api/alerts/{alert_id}", json={"status": "new"}).status_code == 400


def test_alert_assignee_validation(ops_client):
    r = ops_client.post("/api/alerts", json={
        "mine_id": "m-test-0001", "alert_type": "safety", "title": "X",
        "assigned_to_id": "ghost-user",
    })
    assert r.status_code == 400


def test_alert_filters(ops_client):
    ops_client.post("/api/alerts", json={
        "mine_id": "m-test-0001", "alert_type": "environmental", "title": "Env alert", "severity": "low",
    })
    r = ops_client.get("/api/alerts", params={"alert_type": "environmental", "severity": "low"})
    assert r.status_code == 200
    assert all(a["alert_type"] == "environmental" and a["severity"] == "low" for a in r.json()["items"])


def test_incident_lifecycle(ops_client):
    """Safety-department incident: open -> investigating -> resolved -> closed."""
    r = ops_client.post("/api/incidents", json={
        "mine_id": "m-test-0001", "title": "Lifecycle incident", "category": "machinery",
        "severity": "critical",
    })
    assert r.status_code == 201
    incident_id = r.json()["id"]
    assert r.json()["resolved_at"] is None and r.json()["department"] == "safety"

    # cannot jump from open straight to resolved/closed
    assert ops_client.patch(f"/api/incidents/{incident_id}", json={"status": "resolved"}).status_code == 400
    assert ops_client.patch(f"/api/incidents/{incident_id}", json={"status": "closed"}).status_code == 400

    r = ops_client.patch(f"/api/incidents/{incident_id}", json={"status": "investigating"})
    assert r.status_code == 200
    r = ops_client.patch(f"/api/incidents/{incident_id}", json={"status": "resolved"})
    assert r.status_code == 200 and r.json()["resolved_at"] is not None

    # reopening clears resolved_at
    r = ops_client.patch(f"/api/incidents/{incident_id}", json={"status": "investigating"})
    assert r.status_code == 200 and r.json()["resolved_at"] is None


def test_incident_reporter_is_always_the_authenticated_user(ops_client):
    """A client can no longer claim someone else filed the report."""
    r = ops_client.post("/api/incidents", json={
        "mine_id": "m-test-0001", "title": "X", "reported_by_id": "ghost",
    })
    assert r.status_code == 201
    assert r.json()["reported_by_id"] == "u-safe-0001"


def test_incident_and_alert_delete_is_refused(ops_client):
    inc = ops_client.post("/api/incidents", json={"mine_id": "m-test-0001", "title": "Keep me"}).json()
    assert ops_client.delete(f"/api/incidents/{inc['id']}").status_code == 409
    al = ops_client.post("/api/alerts", json={
        "mine_id": "m-test-0001", "alert_type": "safety", "title": "Keep me too", "severity": "critical",
    }).json()
    assert ops_client.delete(f"/api/alerts/{al['id']}").status_code == 409
    assert ops_client.get(f"/api/alerts/{al['id']}").status_code == 200   # still there


import pytest


@pytest.fixture()
def ops_client(client, as_role):
    """Operational work runs as the safety officer, who owns these work areas."""
    as_role("u-safe-0001")
    return client
