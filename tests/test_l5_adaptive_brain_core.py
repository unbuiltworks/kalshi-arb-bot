from decimal import Decimal as D
from src.pmus_rn1_adaptive_size import choose_plan

A = (("YES", ".40", 2),)
B = (("YES", ".39", 2), ("NO", ".55", 2))

def test_joint_risk_refuses_better_plan():
    assert choose_plan([A, B], lambda p: (len(p), 0, 0),
                       lambda p: len(p) == 1)["plan"][0][0] == "YES"
    assert len(choose_plan([A, B], lambda p: (len(p), 0, 0),
                           lambda p: len(p) == 1)["plan"]) == 1

def test_reward_cannot_rescue_negative_trade():
    assert not choose_plan([A], lambda p: (-1, 100, 0), lambda p: True)["plan"]

def test_unknown_reward_zero_and_cost_deducted():
    assert choose_plan([A], lambda p: (".3", None, ".1"),
                       lambda p: True)["net_lower"] == D(".2")

def test_invalid_duplicate_fractional_and_unknown():
    for p in [A + A, (("NO", ".4", ".5"),), (("YES", "NaN", 1),)]:
        assert not choose_plan([p], lambda p: (1, 0, 0), lambda p: True)["plan"]
    assert not choose_plan([A], lambda p: (None, 0, 0), lambda p: True)["plan"]

def test_bound_and_empty_baseline():
    assert not choose_plan([A], lambda p: (1, 0, 0), lambda p: True, 0)["plan"]
    assert not choose_plan([A], lambda p: (1, 0, 2), lambda p: True)["plan"]

def test_joint_economics_select_asymmetric_or_both():
    assert len(choose_plan([A, B], lambda p: (len(p), 0, 0),
                           lambda p: True)["plan"]) == 2
