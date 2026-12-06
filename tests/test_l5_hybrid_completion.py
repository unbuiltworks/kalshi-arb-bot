from decimal import Decimal as D
import pytest
from src.l5_hybrid_completion import fee, payoff, action_payoff, max_completion_price

def test_fee_rounding():
    assert fee(100, ".35", ".0695") == D("1.58")
    assert fee(1, ".5", ".02") == D("0.00")
    assert fee(3, ".5", ".02") == D("0.02")

def test_completion():
    assert action_payoff(100,0,60,"NO","BUY",[(100,".35")],".0695") == (D("3.42"),D("3.42"))

def test_partial():
    assert action_payoff(100,0,60,"NO","BUY",[(20,".35")],".0695") == (D("32.68"),D("-47.32"))

def test_reduction():
    assert action_payoff(100,40,62,"YES","SELL",[(60,".45")],0) == (D("5"),D("5"))

def test_max_tick():
    assert max_completion_price(100,0,60,100,2,".01",".0695") == D(".36")

def test_infeasible():
    assert max_completion_price(100,0,99,100,2,".01",".0695") is None

def test_oversell():
    with pytest.raises(ValueError):
        action_payoff(1,0,1,"YES","SELL",[(2,".5")],0)
