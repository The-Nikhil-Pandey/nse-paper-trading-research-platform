"""Paper-only guarantees: the live flag cannot be enabled and no order-placement code exists."""
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from pt.config import LiveTradingForbidden, Secrets

SRC = Path(__file__).resolve().parents[1] / "src"


def test_live_flag_true_refuses_to_load(monkeypatch):
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    with pytest.raises((LiveTradingForbidden, ValidationError)):
        Secrets(_env_file=None)


def test_live_flag_default_false(monkeypatch):
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)
    assert Secrets(_env_file=None).live_trading_enabled is False


ORDER_PATTERNS = re.compile(r"placeOrder|place_order|modifyOrder|modify_order|cancelOrder|cancel_order|"
                            r"/rest/secure/angelbroking/order", re.IGNORECASE)


def test_no_order_execution_code_in_source():
    offenders = [str(p) for p in SRC.rglob("*.py") if ORDER_PATTERNS.search(p.read_text(encoding="utf-8"))]
    assert not offenders, f"order-execution code found: {offenders}"
