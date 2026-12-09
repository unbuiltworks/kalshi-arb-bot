from decimal import Decimal as D
import pytest
from src.l5_reward_marginal import payable_delta, expected_delta

def test_threshold_crossing():
    assert payable_delta(".95", "1.05") == D("1.05")
    assert payable_delta(".50", ".90") == 0
    assert payable_delta("1.10", "1.20") == D(".10")
    assert payable_delta("1.05", ".95") == D("-1.05")

def test_threshold_before_expectation():
    assert expected_delta([(".5", ".9", "1.1"), (".5", ".9", ".9")]) == D(".55")

def test_missing():
    assert payable_delta(None, "1.1") is None
    assert expected_delta([(1, ".9", None)]) is None

def test_invalid():
    with pytest.raises(ValueError):
        expected_delta([(".9", 0, 1)])
    with pytest.raises(ValueError):
        payable_delta("NaN", 1)


from src.l5_reward_marginal import projected_pool_share, daily_plan_delta

def test_pool_dilution():
    assert projected_pool_share(100, 1, 99) == D(1)
    assert projected_pool_share(100, 2, 98) == D(2)
    assert projected_pool_share(100, 0, 0) == 0
    assert projected_pool_share(100, 1, None) is None

def test_shared_pool_daily_threshold():
    rows = [("a", 100, 9, 11, 991, 989)]
    assert daily_plan_delta(rows) == D("1.1")
    with pytest.raises(ValueError):
        daily_plan_delta(rows + rows)
    assert daily_plan_delta([("a", 100, 1, 2, None, 98)]) is None
