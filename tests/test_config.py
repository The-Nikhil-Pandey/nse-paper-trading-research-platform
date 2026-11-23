from pt.config import _deep_merge, get_settings


def test_deep_merge_overrides_nested_only():
    base = {"app": {"log_level": "INFO", "tz": "Asia/Kolkata"}, "x": 1}
    assert _deep_merge(base, {"app": {"log_level": "DEBUG"}}) == {
        "app": {"log_level": "DEBUG", "tz": "Asia/Kolkata"}, "x": 1}


def test_settings_load_and_constraints():
    s = get_settings()
    assert {"HDFCBANK", "INFY"} <= {x.code for x in s.symbols}
    assert len(s.symbols) >= 10
    assert s.data.history_years >= 5
    assert s.app.timezone == "Asia/Kolkata"
    assert s.strategy["min_probability"] == 0.50
    assert s.strategy["min_net_expected_profit"] == 0.0
