"""F&O subsystem: strategy gating, tick-bar rebuild, and the tick watcher."""
from datetime import date, datetime
from unittest.mock import MagicMock

import pandas as pd

import pt.fno.tickbars as tb
import pt.fno.watcher as fw
from pt.calendar.trading import IST, TradingCalendar
from pt.fno.config import get_fno_settings
from pt.fno.instruments import FuturesContract
from pt.fno.strategy import regime_bias, signal_for

CAL = TradingCalendar("XBOM", "09:15", "15:30", {})
DAY = date(2026, 12, 28)
OPEN_EPOCH = pd.Timestamp("2026-12-28 03:45:00", tz="UTC").timestamp()
NOW = datetime(2026, 12, 28, 11, 0, tzinfo=IST)
CFG = get_fno_settings()
CONTRACT = FuturesContract(underlying="RELIANCE", contract="RELIANCE28JAN26FUT",
                           token="999", expiry="2026-01-28", lot_size=250, is_index=False)


def frame(n=14, base=1000.0, rising=True):
    rows = []
    for i in range(n):
        o = base + (i * 2 if rising else -i * 2)
        rows.append({"ts": pd.Timestamp(OPEN_EPOCH + 300 * i, unit="s", tz="UTC"),
                     "open": o, "high": o + 3, "low": o - 3, "close": o + 2, "volume": 100})
    return pd.DataFrame(rows)


def test_regime_bias_majority():
    rising = frame()
    falling = frame(rising=False)
    assert regime_bias({"A": rising, "B": rising, "C": falling}, CFG) == "long"
    assert regime_bias({"A": falling, "B": falling, "C": rising}, CFG) == "short"
    assert regime_bias({"A": rising, "B": falling}, CFG) == "both"
    assert regime_bias({}, CFG) == "both"


def test_orb_break_signal_and_gates():
    f = frame(14)
    orb = f.iloc[:6]
    f.loc[f.index[-1], "close"] = orb["high"].max() + 50
    f.loc[f.index[-1], "volume"] = 5000                       # surge
    f.loc[f.index[-1], "high"] = orb["high"].max() + 60
    sig = signal_for(f, CONTRACT, CFG, "both")
    assert sig and sig.side == "buy" and sig.setup == "fno_orb_break"
    assert sig.qty_lots >= 1 and sig.target > sig.entry > sig.stop


def test_regime_blocks_wrong_side():
    f = frame(14)
    orb = f.iloc[:6]
    f.loc[f.index[-1], "close"] = orb["high"].max() + 50
    f.loc[f.index[-1], "volume"] = 5000
    f.loc[f.index[-1], "high"] = orb["high"].max() + 60
    assert signal_for(f, CONTRACT, CFG, "short") is None       # long blocked on short day
    assert signal_for(f, CONTRACT, CFG, "long") is not None


def test_no_signal_without_history_or_atr():
    assert signal_for(frame(5), CONTRACT, CFG, "both") is None


def test_throttle_needs_samples():
    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [-100, -50, -10]   # < min_n
    session.execute.return_value = result
    assert fw.throttled(session, "RELIANCE", "fno_orb_break", NOW) is False
    result.scalars.return_value.all.return_value = [-100] * 6
    assert fw.throttled(session, "RELIANCE", "fno_orb_break", NOW) is True
    result.scalars.return_value.all.return_value = [100] * 6
    assert fw.throttled(session, "RELIANCE", "fno_orb_break", NOW) is False


# ---- watcher tick behaviour -------------------------------------------------

def test_learning_excludes_dead_entries_without_rewriting_history():
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    from pt.fno.learn import current_cohort, eligible_outcome
    from pt.fno.ml import context_key
    from pt.fno.models import FnoBase, FnoOutcome, FnoSignal, FnoTrade

    engine = create_engine("sqlite://")
    FnoBase.metadata.create_all(engine)
    stamp = NOW.replace(tzinfo=None)
    with Session(engine) as s:
        for ident, entry in ((1, 1000.0), (2, 979.0), (3, 1016.0)):
            sig = FnoSignal(id=ident, trade_date=DAY, underlying="TEST", contract="FUT",
                            token="1", expiry=DAY, lot_size=1, side="sell", setup="test",
                            entry=1000, target=980, stop=1015, rr=2, qty_lots=1, qty_units=1,
                            probability=0.55, ev_net=1, features={}, frozen_at=stamp)
            trade = FnoTrade(id=ident, signal_id=ident, trade_date=DAY, underlying="TEST",
                             contract="FUT", token="1", side="sell", setup="test", qty_units=1,
                             qty_lots=1, status="target_hit", entry_ts=stamp, exit_ts=stamp,
                             entry_price=entry, exit_price=980, gross=entry - 980,
                             costs=1, net=entry - 981, created_at=stamp)
            outcome = FnoOutcome(signal_id=ident, trade_id=ident, trade_date=DAY,
                                 underlying="TEST", setup="test", side="sell", triggered=True,
                                 win=entry > 981, exit_reason="target_hit", gross=entry - 980,
                                 costs=1, net=entry - 981, resolved_at=stamp)
            s.add_all([sig, trade, outcome])
        s.commit()
        assert s.scalars(select(FnoOutcome.trade_id).where(eligible_outcome())).all() == [1]
        assert s.scalars(select(FnoOutcome.trade_id).where(eligible_outcome(), current_cohort())).all() == []
        s.get(FnoSignal, 1).features = {"learning": {"context_key": context_key(CFG)}}
        s.commit()
        assert s.scalars(select(FnoOutcome.trade_id).where(eligible_outcome(), current_cohort())).all() == [1]
        assert len(s.scalars(select(FnoTrade)).all()) == 3


def test_compute_stats():
    from pt.fno.learn import compute_stats
    rows = [("INFY", "fno_vwap_reject", -100.0, False), ("INFY", "fno_vwap_reject", 50.0, True),
            ("TCS", "fno_vwap_reject", 80.0, True), ("INFY", "fno_orb_break", 200.0, True)]
    st = compute_stats(rows)
    assert st[("INFY", "fno_vwap_reject")]["n"] == 2
    assert st[("INFY", "fno_vwap_reject")]["expectancy"] == -25.0
    assert st[("__ALL__", "fno_vwap_reject")]["n"] == 3
    assert st[("__ALL__", "fno_vwap_reject")]["wins"] == 2
    assert st[("INFY", "fno_orb_break")]["expectancy"] == 200.0


def _watcher():
    w = fw.FnoWatcher(day=DAY)
    w.positions, w.waiting = {}, {}
    return w


def quote(price, ts=None):
    t = ts or NOW.timestamp()
    return {"sequence": 1, "exchange_ts": t, "received_ts": t, "price": price}


def test_tick_entry_and_exit(monkeypatch, tmp_path):
    w = _watcher()
    w.waiting[1] = {"trade_id": 1, "contract": "FUT", "side": "buy", "entry": 1000.0,
                    "target": 1020.0, "stop": 985.0,
                    "valid_from": None, "valid_until": None, "setup": "fno_orb_break"}
    entered = {"n": 0}
    monkeypatch.setattr(w, "_enter", lambda tid, p, n: entered.__setitem__("n", 1) or True)
    monkeypatch.setattr(w, "refresh", lambda n: None)
    monkeypatch.setattr(w, "_contract_map", lambda: {})

    w.on_quotes({"FUT": quote(999.0)}, NOW)                    # not yet touched
    assert entered["n"] == 0
    w.on_quotes({"FUT": quote(1000.5)}, NOW)                   # touched -> fill
    assert entered["n"] == 1


def test_dead_setup_expires_instead_of_late_fill(monkeypatch):
    """Price already beyond target/stop when the entry would fill -> expire, no fill."""
    w = _watcher()
    w.waiting[1] = {"trade_id": 1, "contract": "FUT", "side": "sell", "entry": 1000.0,
                    "target": 980.0, "stop": 1015.0,
                    "valid_from": None, "valid_until": None, "setup": "fno_orb_break_dn"}
    w.waiting[2] = {"trade_id": 2, "contract": "FUT", "side": "sell", "entry": 1000.0,
                    "target": 980.0, "stop": 1015.0,
                    "valid_from": None, "valid_until": None, "setup": "fno_orb_break_dn"}
    w.waiting[3] = {"trade_id": 3, "contract": "FUT", "side": "buy", "entry": 1000.0,
                    "target": 1020.0, "stop": 985.0,
                    "valid_from": None, "valid_until": None, "setup": "fno_orb_break"}
    entered, expired = [], []
    monkeypatch.setattr(w, "_enter", lambda tid, p, n: entered.append(tid) or True)
    monkeypatch.setattr(w, "_expire", lambda tid: expired.append(tid))
    monkeypatch.setattr(w, "refresh", lambda n: None)
    monkeypatch.setattr(w, "_contract_map", lambda: {})

    w.on_quotes({"FUT": quote(979.0)}, NOW)                    # already past target -> expire
    assert 1 in expired and 2 in expired and not entered
    assert 3 in expired                                        # buy blown through stop too


def test_tick_target_and_stop(monkeypatch):
    w = _watcher()
    w.positions[7] = fw.OpenPos(7, "buy", 250, 1000.0, 1020.0, 985.0, 1)
    closed = {}
    monkeypatch.setattr(w, "_contract_map", lambda: {7: "FUT"})
    monkeypatch.setattr(w, "_close", lambda tid, pos, price, reason, now:
                        closed.update(id=tid, reason=reason, price=price) or True)

    w.on_quotes({"FUT": quote(1010.0)}, NOW)                   # inside band
    assert not closed
    w.on_quotes({"FUT": quote(1021.0)}, NOW)                   # target touch
    assert closed["reason"] == "target_hit"

    w2 = _watcher()
    w2.positions[8] = fw.OpenPos(8, "sell", 250, 1000.0, 980.0, 1015.0, 1)
    monkeypatch.setattr(w2, "_contract_map", lambda: {8: "FUT"})
    monkeypatch.setattr(w2, "_close", lambda tid, pos, price, reason, now:
                        closed.update(id=tid, reason=reason) or True)
    w2.on_quotes({"FUT": quote(1016.0)}, NOW)                  # short stop
    assert closed["id"] == 8 and closed["reason"] == "stop_hit"


def test_square_off_forces_exit(monkeypatch):
    late = NOW.replace(hour=15, minute=16)
    w = _watcher()
    w.positions[3] = fw.OpenPos(3, "buy", 250, 1000.0, 2000.0, 900.0, 1)
    closed = {}
    monkeypatch.setattr(w, "_contract_map", lambda: {3: "FUT"})
    monkeypatch.setattr(w, "_close", lambda tid, pos, price, reason, now:
                        closed.update(reason=reason) or True)
    w.on_quotes({"FUT": quote(1005.0, late.timestamp())}, late)
    assert closed["reason"] == "time_exit"


def test_expiry_parsing():
    from pt.fno.instruments import _parse_expiry
    assert _parse_expiry("28JAN2026") == date(2026, 1, 28)
    assert _parse_expiry("") is None
    assert _parse_expiry("junk") is None


def test_fno_bars_5m_needs_full_bucket(tmp_path, monkeypatch):
    bars = {"FUT": [{"ts": OPEN_EPOCH + 60 * i, "o": 100 + i, "h": 101 + i,
                     "l": 99 + i, "c": 100.5 + i, "n": 4, "partial": False} for i in range(4)]}   # only 4 of 5
    state = {"connected": True, "bars": bars, "schema": tb.SCHEMA, "day": str(DAY),
             "observed_until": NOW.timestamp(), "volume_kind": "tick_count"}
    (tmp_path / "live_fno_tick_bars.json").write_text(__import__("json").dumps(state))
    monkeypatch.setattr(tb, "snapshot_path", lambda name: tmp_path / f"live_{name}.json")
    frames = tb.fno_bars_5m(DAY, NOW, CAL)
    assert frames.get("FUT") is None or len(frames["FUT"]) == 0

    bars["FUT"].append({"ts": OPEN_EPOCH + 240, "o": 104, "h": 105, "l": 103, "c": 104.5,
                        "n": 4, "partial": False})
    (tmp_path / "live_fno_tick_bars.json").write_text(__import__("json").dumps(state))
    frames = tb.fno_bars_5m(DAY, NOW, CAL)
    assert len(frames["FUT"]) == 1 and frames["FUT"].iloc[0]["close"] == 104.5
