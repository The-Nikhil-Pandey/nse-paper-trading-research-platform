"""Paper-trading safety guard.

This build contains NO order-execution code. This module exists so every entry point
(CLI, jobs, API) fails fast if someone flips LIVE_TRADING_ENABLED.
"""
from pt.config import LiveTradingForbidden, get_secrets

PAPER_ONLY = True


def assert_paper_only() -> None:
    s = get_secrets()  # raises LiveTradingForbidden on validation if the flag is true
    if s.live_trading_enabled or not PAPER_ONLY:
        raise LiveTradingForbidden("Live trading is not available in this build")
