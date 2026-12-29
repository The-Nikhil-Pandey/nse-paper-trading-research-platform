"""Dashboard backend (FastAPI). Read-only over the paper_trading database; serves the built React app.

Auth: username/password from .env (DASHBOARD_USER / DASHBOARD_PASS) -> HMAC-signed, httpOnly, SameSite=Strict
session cookie (12 h). Repeated failed logins from one IP are locked out for 15 minutes.
No endpoint can place orders: this is a paper-trading-only system.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import time
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from pt.api import queries as q
from pt.calendar.trading import IST
from pt.config import ROOT, get_secrets, get_settings
from pt.data.live import read_snapshot, snapshot_path
from pt.safety import assert_paper_only

assert_paper_only()
COOKIE, TTL = "pt_session", 12 * 3600
_KEY = hashlib.sha256(("pt-dash:" + get_secrets().dashboard_pass.get_secret_value()).encode()).digest()
_fails: dict[str, list[float]] = defaultdict(list)
DIST = ROOT / "dashboard" / "dist"

app = FastAPI(title="NSE Paper Trading", docs_url=None, redoc_url=None, openapi_url=None)


def _sign(payload: dict) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    sig = hmac.new(_KEY, raw.encode(), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def _verify(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(sig, hmac.new(_KEY, raw.encode(), hashlib.sha256).hexdigest()):
        return None
    data = json.loads(base64.urlsafe_b64decode(raw))
    return data if data.get("exp", 0) > time.time() else None


def user(request: Request) -> str:
    data = _verify(request.cookies.get(COOKIE))
    if not data:
        raise HTTPException(401, "login required")
    return data["u"]


def mode(run_mode: str = Query("live", pattern="^(live|replay)$")) -> str:
    return run_mode


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                         "Referrer-Policy": "same-origin", "Cache-Control": resp.headers.get(
                             "Cache-Control", "no-store" if request.url.path.startswith("/api") else "public")})
    return resp


class Login(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def login(body: Login, request: Request, response: Response):
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
    now = time.time()
    _fails[ip] = [t for t in _fails[ip] if now - t < 900]
    if len(_fails[ip]) >= 5:
        raise HTTPException(429, "too many failed attempts; try again in 15 minutes")
    s = get_secrets()
    ok_u = hmac.compare_digest(body.username.encode(), s.dashboard_user.encode())
    ok_p = hmac.compare_digest(body.password.encode(), s.dashboard_pass.get_secret_value().encode())
    if not (ok_u and ok_p) or not s.dashboard_pass.get_secret_value():
        _fails[ip].append(now)
        time.sleep(0.5)
        raise HTTPException(401, "invalid username or password")
    _fails.pop(ip, None)
    secure = s.app_env == "live"
    response.set_cookie(COOKIE, _sign({"u": body.username, "exp": now + TTL, "n": secrets.token_hex(8)}),
                        max_age=TTL, httponly=True, samesite="strict", secure=secure, path="/")
    return {"user": body.username}


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
def me(u: str = Depends(user)):
    return {"user": u, "env": get_secrets().app_env, "paper_only": True,
            "symbols": [s.code for s in get_settings().symbols]}


def _json(data) -> JSONResponse:
    return JSONResponse(q.clean(data))


@app.get("/api/overview")
def overview(m: str = Depends(mode), _: str = Depends(user)):
    return _json(q.overview(m))


@app.get("/api/suggestions")
def suggestions(day: date | None = None, m: str = Depends(mode), _: str = Depends(user)):
    d = day or (q.latest_day(m) if m != "live" else None) or date.today()
    return _json({"day": d, "items": q.suggestions_for(m, d)})


@app.get("/api/trades")
def trades(start: date | None = None, end: date | None = None, symbol: str | None = None, side: str | None = None,
           outcome: str | None = None, m: str = Depends(mode), _: str = Depends(user)):
    return _json(q.trades(m, start, end, symbol, side, outcome))


@app.get("/api/trades.csv")
def trades_csv(start: date | None = None, end: date | None = None, symbol: str | None = None,
               side: str | None = None, outcome: str | None = None, m: str = Depends(mode), _: str = Depends(user)):
    csv = q.trades_csv(m, start=start, end=end, symbol=symbol, side=side, outcome=outcome)
    return PlainTextResponse(csv, media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="paper_trades_{m}.csv"'})


@app.get("/api/performance")
def performance(m: str = Depends(mode), _: str = Depends(user)):
    return _json(q.performance(m))


@app.get("/api/calibration")
def calibration(m: str = Depends(mode), _: str = Depends(user)):
    return _json(q.calibration(m))


@app.get("/api/mistakes")
def mistakes(m: str = Depends(mode), _: str = Depends(user)):
    return _json(q.mistakes(m))


@app.get("/api/models")
def models(_: str = Depends(user)):
    return _json(q.models())


@app.get("/api/health")
def health(_: str = Depends(user)):
    return _json(q.health())


@app.get("/api/readiness")
def readiness(m: str = Depends(mode), _: str = Depends(user)):
    return _json(q.readiness(m))


@app.get("/api/chart/{symbol}")
def chart(symbol: str, day: date | None = None, m: str = Depends(mode), _: str = Depends(user)):
    if symbol not in {s.code for s in get_settings().symbols}:
        raise HTTPException(404, "unknown symbol")
    return _json(q.chart(symbol, day, m))


@app.get("/api/ping")
def ping():
    return {"ok": True}


# ---- F&O subsystem (separate DB, paper-only) --------------------------------
@app.get("/api/fno/overview")
def fno_overview(_: str = Depends(user)):
    from pt.fno import queries as fq
    return _json(fq.overview(datetime.now(IST).date()))


@app.get("/api/fno/trades")
def fno_trades(start: date | None = None, end: date | None = None,
               limit: int = Query(200, ge=1, le=200), offset: int = Query(0, ge=0),
               _: str = Depends(user)):
    from pt.fno import queries as fq
    return _json(fq.trades(start, end, limit=limit, offset=offset))


@app.websocket("/ws/fno/live")
async def ws_fno_live(ws: WebSocket):
    """F&O stream: futures LTPs + tick candles + open positions (positions refresh on change)."""
    if not _verify(ws.cookies.get(COOKIE)):
        await ws.close(code=4401)
        return
    await ws.accept()
    from pt.fno import queries as fq
    from pt.fno.tickbars import SCHEMA
    qpath, bpath = snapshot_path("fno_quotes"), snapshot_path("fno_tick_bars")
    last_snap, last_pos, last_pos_at = None, None, 0.0
    try:
        while True:
            q, b = read_snapshot(qpath), read_snapshot(bpath)
            if b.get("schema") != SCHEMA:
                b = {}
            if asyncio.get_event_loop().time() - last_pos_at > 5:
                try:
                    last_pos = fq.live_mtm()["positions"]
                    last_pos_at = asyncio.get_event_loop().time()
                except Exception:
                    pass
            snap = {"connected": q.get("connected"), "quotes": q.get("quotes", {}),
                    "bars": b.get("bars", {}), "day": b.get("day"),
                    "partial_minutes": len(b.get("partial_minutes", [])),
                    "restored_buckets": b.get("restored_buckets", 0), "positions": last_pos or []}
            if snap != last_snap:
                last_snap = snap
                await ws.send_json(snap)
            await asyncio.sleep(1)
    except (WebSocketDisconnect, RuntimeError):
        pass


@app.websocket("/ws/quotes")
async def ws_quotes(ws: WebSocket):
    """Streams the live LTP snapshot (~1s) to dashboard clients. Read-only; cookie-authed."""
    if not _verify(ws.cookies.get(COOKIE)):
        await ws.close(code=4401)
        return
    await ws.accept()
    path, last = snapshot_path("quotes"), None
    try:
        while True:
            data = read_snapshot(path)
            if data != last:
                last = data
                await ws.send_json(data)
            await asyncio.sleep(1)
    except (WebSocketDisconnect, RuntimeError):
        pass


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    """Streams LTP quotes + 1-minute tick candles (including the forming bucket). Read-only."""
    if not _verify(ws.cookies.get(COOKIE)):
        await ws.close(code=4401)
        return
    await ws.accept()
    qpath, bpath, last = snapshot_path("quotes"), snapshot_path("tick_bars"), None
    try:
        while True:
            q, b = read_snapshot(qpath), read_snapshot(bpath)
            data = {"connected": q.get("connected"), "quotes": q.get("quotes", {}),
                    "bars": b.get("bars", {})}
            if data != last:
                last = data
                await ws.send_json(data)
            await asyncio.sleep(1)
    except (WebSocketDisconnect, RuntimeError):
        pass


# ---- built frontend (single-page app)
if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    f = (DIST / path).resolve()
    if path and f.is_file() and DIST.resolve() in f.parents:
        return FileResponse(f)
    index = DIST / "index.html"
    if index.exists():
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return PlainTextResponse("dashboard not built: cd dashboard && npm run build", status_code=503)


def run() -> None:
    import uvicorn
    port = int(get_settings().paper.get("dashboard_port", 8501))
    uvicorn.run("pt.api.app:app", host="127.0.0.1", port=port, workers=1, proxy_headers=True,
                forwarded_allow_ips="127.0.0.1", log_level="info")


_ = Path  # keep import for type hints in editors
