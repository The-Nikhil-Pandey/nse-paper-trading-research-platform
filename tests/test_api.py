"""Dashboard API: authentication, lockout, security headers, no order endpoints."""
import pytest
from fastapi.testclient import TestClient

from pt.api import app as appmod
from pt.config import get_secrets


@pytest.fixture
def client():
    appmod._fails.clear()
    return TestClient(appmod.app)


def test_requires_login(client):
    assert client.get("/api/overview").status_code == 401
    assert client.get("/api/trades.csv").status_code == 401


def test_bad_login_and_lockout(client):
    for _ in range(5):
        assert client.post("/api/auth/login", json={"username": "x", "password": "y"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "x", "password": "y"}).status_code == 429


def test_tampered_cookie_rejected(client):
    client.cookies.set(appmod.COOKIE, "eyJ1IjoiYWRtaW4iLCJleHAiOjk5OTk5OTk5OTl9.deadbeef")
    assert client.get("/api/auth/me").status_code == 401


def test_login_me_logout(client):
    s = get_secrets()
    r = client.post("/api/auth/login", json={"username": s.dashboard_user,
                                             "password": s.dashboard_pass.get_secret_value()})
    assert r.status_code == 200
    me = client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["paper_only"] is True
    assert me.headers["x-frame-options"] == "DENY" and me.headers["cache-control"] == "no-store"
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401


def test_no_mutating_trading_endpoints():
    paths = {(r.path, m) for r in appmod.app.routes for m in getattr(r, "methods", set())}
    writes = {p for p, m in paths if m in ("POST", "PUT", "PATCH", "DELETE")}
    assert writes == {"/api/auth/login", "/api/auth/logout"}


def test_run_mode_validated(client):
    s = get_secrets()
    client.post("/api/auth/login", json={"username": s.dashboard_user, "password": s.dashboard_pass.get_secret_value()})
    assert client.get("/api/performance?run_mode=hack").status_code == 422
