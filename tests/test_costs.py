"""Hand-calculated cost examples (rates from config/costs.yaml as of 2026-11-06).

Example A - equity intraday, BUY 100 @ 1000, SELL 100 @ 1010
  Buy  (turnover 1,00,000): brokerage min(20, 100)=20 | STT 0 | exch 0.00297%=2.97 | IPFT 0.0001%=0.10
        SEBI 10/cr=0.10 | stamp 0.003%=3.00 | GST 18% of (20+2.97+0.10+0.10)=4.1706        -> 30.3406
  Sell (turnover 1,01,000): brokerage 20 | STT 0.025%=25.25 | exch 2.9997 | IPFT 0.101 | SEBI 0.101
        stamp 0 | GST 18% of (20+2.9997+0.101+0.101)=4.176306                                -> 52.628006
  Round trip = 82.968606
"""
import pytest

from pt.config import load_yaml
from pt.costs.config_calculator import ConfigCostCalculator
from pt.costs.factory import get_cost_calculator


@pytest.fixture(scope="module")
def calc():
    return ConfigCostCalculator(load_yaml("costs.yaml"))


def test_example_a_intraday_round_trip(calc):
    buy = calc.order_costs("equity_intraday", "buy", 1000, 100)
    sell = calc.order_costs("equity_intraday", "sell", 1010, 100)
    assert buy.total == pytest.approx(30.3406, abs=1e-6)
    assert sell.total == pytest.approx(52.628006, abs=1e-6)
    rt = calc.round_trip("equity_intraday", "buy", 1000, 1010, 100)
    assert rt.total == pytest.approx(82.968606, abs=1e-6)
    assert rt.stt == pytest.approx(25.25) and rt.stamp_duty == pytest.approx(3.0)


def test_short_trade_stt_on_entry_sell_stamp_on_exit_buy(calc):
    # SELL 100 @ 1010 first, BUY back 100 @ 1000: same legs as example A, different order
    rt = calc.round_trip("equity_intraday", "sell", 1010, 1000, 100)
    assert rt.total == pytest.approx(82.968606, abs=1e-6)


def test_brokerage_percentage_and_minimum(calc):
    # turnover 10,000 -> 0.1% = 10 (< 20) ; turnover 1,000 -> 0.1% = 1 -> minimum 5
    assert calc.order_costs("equity_intraday", "buy", 100, 100).brokerage == pytest.approx(10.0)
    assert calc.order_costs("equity_intraday", "buy", 500, 2).brokerage == pytest.approx(5.0)


def test_example_b_delivery(calc):
    # BUY 10 @ 1500 delivery: turnover 15,000: brokerage min(20, 15)=15 ; STT 0.1%=15 ; exch 0.4455 ;
    # IPFT 0.015 ; SEBI 0.015 ; stamp 0.015%=2.25 ; GST 18% of (15+0.4455+0.015+0.015)=2.78559 -> 35.51109
    b = calc.order_costs("equity_delivery", "buy", 1500, 10)
    assert b.total == pytest.approx(35.51109, abs=1e-6)
    s = calc.order_costs("equity_delivery", "sell", 1500, 10)
    assert s.dp == pytest.approx(20.0) and s.stamp_duty == 0


def test_futures_flat_brokerage(calc):
    c = calc.order_costs("futures", "sell", 1000, 550)
    assert c.brokerage == 20.0
    assert c.stt == pytest.approx(550_000 * 0.05 / 100)


def test_invalid_inputs(calc):
    with pytest.raises(ValueError):
        calc.order_costs("equity_intraday", "short", 100, 1)
    with pytest.raises(ValueError):
        calc.order_costs("equity_intraday", "buy", 100, 0)


def test_factory_returns_config_calculator():
    assert get_cost_calculator().name == "config"
