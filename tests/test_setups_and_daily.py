from datetime import date

import pandas as pd

from pt.data.daily import build_daily
from pt.labeling.setups import SetupSpec, make_candidate, parse_specs
from pt.paper.pnl import expected_net, quantity_for, trade_pnl
from tests.conftest import make_daily, make_intraday

LV = {"S3": 94, "S2": 96, "S1": 98, "P": 100, "R1": 102, "R2": 104, "R3": 106}


def test_grid_expansion():
    specs = parse_specs({"s1_bounce": {"side": "buy", "kind": "limit", "entry": "S1", "targets": ["P", "R1"],
                                       "stop_atr": [0.35, 0.7]}})
    assert [s.name for s in specs] == ["s1_bounce|T=P|S=0.35", "s1_bounce|T=P|S=0.7",
                                       "s1_bounce|T=R1|S=0.35", "s1_bounce|T=R1|S=0.7"]


def test_limit_buy_requires_open_above_entry():
    spec = SetupSpec("b", "buy", "limit", "S1", "P", 0.5)
    assert make_candidate(spec, "X", date(2026, 1, 1), LV, 2.0, 99.0) is not None
    assert make_candidate(spec, "X", date(2026, 1, 1), LV, 2.0, 97.0) is None   # gapped below entry


def test_stop_buy_requires_open_below_entry_and_stop_geometry():
    spec = SetupSpec("bo", "buy", "stop", "R1", "R2", 0.5)
    c = make_candidate(spec, "X", date(2026, 1, 1), LV, 2.0, 101.0)
    assert c.stop == 101.0 and c.rr == 2.0
    assert make_candidate(spec, "X", date(2026, 1, 1), LV, 2.0, 103.0) is None


def test_sell_candidate_and_min_rr_filter():
    spec = SetupSpec("rj", "sell", "limit", "R1", "P", 2.0)          # stop 4 above, target 2 below -> rr 0.5
    c = make_candidate(spec, "X", date(2026, 1, 1), LV, 2.0, 101.0)
    assert c.stop == 106.0 and c.rr == 0.5
    assert make_candidate(spec, "X", date(2026, 1, 1), LV, 2.0, 101.0, min_rr=0.6) is None


def test_build_daily_drops_placeholder_and_holiday_and_fills_from_intraday(cal):
    d1 = make_daily(["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-07"])     # 11-07 is Saturday
    d1.loc[1, ["open", "high", "low", "close"]] = 100.0
    d1.loc[1, "volume"] = 0                                                      # placeholder bar
    intraday = pd.concat([make_intraday("2026-11-03"), make_intraday("2026-11-05")])
    out = build_daily(d1, {"5m": intraday}, cal)
    assert list(out.index) == [date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4), date(2026, 11, 5)]
    assert out.at[date(2026, 11, 3), "source"] == "agg_5m"
    assert out.at[date(2026, 11, 5), "high"] == 101.0


def test_pnl_and_expected_value():
    from pt.config import load_yaml
    from pt.costs.config_calculator import ConfigCostCalculator
    calc = ConfigCostCalculator(load_yaml("costs.yaml"))
    assert quantity_for(100000, 1000) == 100
    p = trade_pnl(calc, "equity_intraday", "buy", "limit", 1000, 1010, "target", 100, 3)
    assert p.gross == 1000 and p.net == 1000 - p.costs.total
    s = trade_pnl(calc, "equity_intraday", "buy", "limit", 1000, 995, "stop", 100, 3)
    assert s.exit_fill == 995 * (1 - 0.0003)                                   # slippage on stop exit
    ev = expected_net(calc, "equity_intraday", "buy", "limit", 1000, 1010, 995, 100, 0.6, 3)
    assert ev["net_expected"] == ev["gross_expected"] - ev["costs_expected"]
    assert 0 < ev["breakeven_p"] < 1
