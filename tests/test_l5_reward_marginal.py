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
