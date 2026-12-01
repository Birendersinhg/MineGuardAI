"""Smoke test: every parameter-less GET endpoint, as every role, must never crash.

A 5xx here means a feature that is broken for real users. 401/403/404/422 are
legitimate answers (permissions, missing demo data, required query params); only
server errors fail the test.
"""
import pytest

from app.main import app

ROLE_USERS = {
    "admin": "u-admin-0001",
    "mine_manager": "u-mgr-0001",
    "safety_officer": "u-safe-0001",
    "environmental_officer": "u-env-0001",
}

# Routes that legitimately need a body/long-running work/external service even on GET.
SKIP_PREFIXES = ("/api/auth/", "/docs", "/openapi", "/redoc")


def _get_routes():
    """Parameter-less GET paths, read from the OpenAPI schema (robust to router nesting)."""
    out = []
    for path, ops in app.openapi()["paths"].items():
        if "get" in ops and "{" not in path and path.startswith("/api/")                 and not path.startswith(SKIP_PREFIXES):
            out.append(path)
    return sorted(set(out))


ROUTES = _get_routes()


def test_there_are_endpoints_to_check():
    assert len(ROUTES) > 30


@pytest.mark.parametrize("role", list(ROLE_USERS))
def test_no_get_endpoint_returns_a_server_error(client, as_role, role):
    as_role(ROLE_USERS[role])
    failures = []
    for path in ROUTES:
        r = client.get(path)
        if r.status_code >= 500:
            failures.append(f"{r.status_code} {path}: {r.text[:200]}")
    assert not failures, "\n".join(failures)
