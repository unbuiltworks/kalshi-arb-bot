from tests.btc5m_opening_trace import opening_trace


def test_only_opening_dispatch_order_is_interchangeable():
    up = ["SEND", 0.0, "UP", "0.44", "0.50", True]
    down = ["SEND", 0.0, "DOWN", "0.46", "0.50", True]
    rest = [["FILL", 7.4, "DOWN"], ["CANCEL", 15.0, "UP"]]
    expected = [up, down, *rest]
    assert opening_trace([down, up, *rest]) == expected
    for i, value in enumerate(["FILL", 0.1, "DOWN", "0.45", "0.49", False]):
        changed = up.copy()
        changed[i] = value
        assert opening_trace([down, changed, *rest]) != expected
    assert opening_trace([down, up, *rest[::-1]]) != expected
    assert opening_trace([down, up, up, *rest]) != expected
    assert opening_trace([down, *rest]) != expected
