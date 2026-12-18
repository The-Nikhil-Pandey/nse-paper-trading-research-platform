from contextlib import contextmanager
from datetime import date, datetime
from unittest.mock import MagicMock

import pandas as pd
import pytest

from pt.calendar.trading import IST
from pt.config import load_yaml
from pt.costs.config_calculator import ConfigCostCalculator
from pt.strategy import scalp


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_scalp_signal_creates_records_with_real_cost_calculator(monkeypatch, side):
    session = MagicMock()
    session.execute.return_value.scalars.return_value.all.return_value = []
    session.execute.return_value.__iter__.return_value = iter([])
    session.execute.return_value.inserted_primary_key = [1]

    @contextmanager
    def scope():
        yield session

    direction = 1 if side == "buy" else -1
    signal = {"setup": "scalp_momentum", "side": side, "entry": 1000.0,
              "target": 1000 + direction * 10, "stop": 1000 - direction * 5, "reason": "test signal"}
    monkeypatch.setattr(scalp, "session_scope", scope)
    monkeypatch.setattr(scalp, "signals_for", lambda *args: [signal])
    day = date(2026, 12, 18)
    created = scalp.take_scalps(day, datetime(2026, 12, 18, 11, 0, tzinfo=IST),
                                {"INFY": pd.DataFrame()}, {"INFY": 20.0}, {"INFY": 1000.0},
                                ConfigCostCalculator(load_yaml("costs.yaml")), 100000, 4, "14:30")
    assert len(created) == 1
    inserts = [call.args[0] for call in session.execute.call_args_list if call.args[0].is_insert]
    assert [stmt.table.name for stmt in inserts] == [
        "daily_candidates", "suggestions", "paper_trades", "trade_events"]
    values = inserts[1].compile().params
    assert values["costs_expected"] > 0
    assert values["net_if_win"] > 0
    assert values["net_if_loss"] < 0
    assert values["net_expected"] == pytest.approx(values["gross_expected"] - values["costs_expected"])
