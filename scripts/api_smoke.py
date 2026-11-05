"""Smoke-test every dashboard endpoint with the real database (development helper)."""
import time

from fastapi.testclient import TestClient

from pt.api.app import app
from pt.config import get_secrets

s = get_secrets()
c = TestClient(app)
print("unauthenticated overview ->", c.get("/api/overview").status_code)
print("bad login ->", c.post("/api/auth/login", json={"username": "x", "password": "y"}).status_code)
r = c.post("/api/auth/login", json={"username": s.dashboard_user, "password": s.dashboard_pass.get_secret_value()})
print("login ->", r.status_code)
for p in ["/api/auth/me", "/api/overview", "/api/overview?run_mode=replay", "/api/suggestions?run_mode=replay",
          "/api/trades?run_mode=replay", "/api/trades.csv?run_mode=replay", "/api/performance?run_mode=replay",
          "/api/calibration?run_mode=replay", "/api/mistakes?run_mode=replay", "/api/models", "/api/health",
          "/api/readiness", "/api/readiness?run_mode=replay", "/api/chart/HDFCBANK?run_mode=replay",
          "/api/chart/INFY?day=2026-10-16"]:
    t = time.time()
    resp = c.get(p)
    print(f"{resp.status_code} {len(resp.content):>8}B {time.time() - t:5.2f}s {p}")
    if resp.status_code != 200:
        print("   ", resp.text[:400])
