"""F&O scan job — every minute during the session: rebuild 5m tick candles,
compute regime bias, generate scalp signals, persist waiting trades.
Runs via systemd pt-job@fno-scan.timer; idempotent per minute.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from sqlalchemy import func, select

from pt.calendar.trading import IST, get_calendar
from pt.data.live import read_snapshot, snapshot_path
from pt.fno.config import get_fno_settings
from pt.fno.instruments import cached_contracts
from pt.fno.ml import active_model, context, probability, signal_features
from pt.fno.models import FnoSignal, FnoStat, FnoTrade, fno_session
from pt.fno.strategy import PROB, regime_bias, signal_for
from pt.fno.tickbars import fno_bars_5m
from pt.fno.watcher import throttled

log = logging.getLogger(__name__)


def scan(now: datetime | None = None) -> dict:
    cfg = get_fno_settings()
    cal = get_calendar()
    now = now or datetime.now(IST)
    day = now.date()
    diag: dict = {"bias": None, "signals": {}, "skipped": {}, "open_positions": 0}
    if not cal.is_trading_day(day) or now < cal.session_open(day) or now.time() >= (
            datetime.strptime(cfg.paper.square_off, "%H:%M").time()):
        return {"status": "off_session", **diag}

    if cfg.paper.require_live_quotes:
        snap = read_snapshot(snapshot_path("fno_quotes"))
        if snap.get("connected") is not True:
            return {"status": "feed_down", **diag}

    contracts = cached_contracts(day)
    frames = fno_bars_5m(day, now, cal)
    bias = regime_bias(frames, cfg)
    diag["bias"] = bias

    with fno_session() as s:
        open_pos = s.execute(select(func.count(FnoTrade.id)).where(
            FnoTrade.trade_date == day, FnoTrade.status == "entered")).scalar() or 0
        waiting = s.execute(select(func.count(FnoTrade.id)).where(
            FnoTrade.trade_date == day, FnoTrade.status == "waiting")).scalar() or 0
        diag["open_positions"] = open_pos
        capacity = cfg.paper.max_open - open_pos - waiting
        busy = set(s.execute(select(FnoTrade.underlying).where(
            FnoTrade.trade_date == day, FnoTrade.status.in_(["waiting", "entered"]))).scalars().all())
        today_rows = s.execute(select(FnoTrade).where(FnoTrade.trade_date == day)).scalars().all()
        last_at: dict[tuple[str, str], datetime] = {}
        per_underlying: dict[str, int] = {}
        for t in today_rows:
            key = (t.underlying, t.setup)
            last_at[key] = max(last_at.get(key, t.created_at), t.created_at)
            per_underlying[t.underlying] = per_underlying.get(t.underlying, 0) + 1
        cooldown = timedelta(minutes=cfg.strategy.setup_cooldown_min)
        model = active_model(s, day, cfg)
        diag["model"] = {"status": "active" if model else "not_ready", "id": model.id if model else None}
        latest_asof = s.execute(select(func.max(FnoStat.asof)).where(FnoStat.asof < day)).scalar()
        learned = {}
        if latest_asof:
            for r in s.execute(select(FnoStat).where(FnoStat.asof == latest_asof)).scalars():
                learned[(r.underlying, r.setup)] = r

        created = []
        for code, contract in contracts.items():
            if capacity <= 0:
                break
            frame = frames.get(contract.contract)
            if frame is None:
                diag["skipped"][code] = "no tick candles"
                continue
            if code in busy:
                diag["skipped"][code] = "position busy"
                continue
            sig = signal_for(frame, contract, cfg, bias)
            diag["signals"][code] = int(sig is not None)
            if not sig:
                continue
            naive = now.replace(tzinfo=None)
            prev = last_at.get((code, sig.setup))
            if prev is not None and naive - prev < cooldown:
                diag["skipped"][code] = "setup cooldown"
                continue
            if per_underlying.get(code, 0) >= cfg.strategy.max_per_underlying_day:
                diag["skipped"][code] = "daily cap"
                continue
            stat = learned.get((code, sig.setup)) or learned.get(("__ALL__", sig.setup))
            if (stat and stat.n >= cfg.strategy.throttle_min_n
                    and stat.expectancy <= 0):
                diag["skipped"][code] = "learned skip"
                continue
            if throttled(s, code, sig.setup, now):
                diag["skipped"][code] = "learned throttle"
                continue
            features = signal_features(code, sig.setup, sig.side, bias, sig.entry, sig.target, sig.stop, now)
            predicted = probability(model.artifact, features) if model else PROB
            if model and predicted < model.artifact["threshold"]:
                diag["skipped"][code] = "model net-positive probability"
                continue
            row = FnoSignal(trade_date=day, underlying=code, contract=contract.contract,
                            token=contract.token, expiry=date.fromisoformat(str(contract.expiry)),
                            lot_size=contract.lot_size,
                            side=sig.side, setup=sig.setup, entry=sig.entry, target=sig.target,
                            stop=sig.stop, rr=float(sig.reason.split("=")[-1]),
                            qty_lots=sig.qty_lots, qty_units=sig.qty_units, probability=predicted,
                            ev_net=sig.ev_net, features={"reason": sig.reason, "bias": bias,
                                "expiry": str(contract.expiry), "model_id": model.id if model else None,
                                "probability_source": "net_positive_model" if model else "heuristic_assumed",
                                "learning": {"context": context(cfg), "features": features}},
                            valid_from=naive, valid_until=naive + timedelta(minutes=15),
                            frozen_at=naive)
            s.add(row)
            s.flush()
            s.add(FnoTrade(signal_id=row.id, trade_date=day, underlying=code,
                           contract=contract.contract, token=contract.token, side=sig.side,
                           setup=sig.setup, qty_units=sig.qty_units, qty_lots=sig.qty_lots,
                           status="waiting", created_at=naive))
            created.append({"underlying": code, "setup": sig.setup, "side": sig.side,
                            "entry": sig.entry, "lots": sig.qty_lots})
            busy.add(code)
            per_underlying[code] = per_underlying.get(code, 0) + 1
            last_at[(code, sig.setup)] = naive
            capacity -= 1
    diag["created"] = created
    return {"status": "ok", **diag}
