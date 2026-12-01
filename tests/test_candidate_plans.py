import sys
from decimal import Decimal as D
sys.path.insert(0, "/tmp")
from pmus_rn1_adaptive_size import candidate_plans, choose_plan

def test_includes_no_action_and_asymmetric():
    plans = candidate_plans(0.50, 0.50, 0.01, sizes=(1, 2), depths=(0, 1))
    assert any(p["plan"] == () for p in plans)
    sides = {s for p in plans for s, _, _ in p["plan"]}
    assert "YES" in sides and "NO" in sides

def test_retain_existing_marked():
    resting = [("YES", "0.49")]
    plans = candidate_plans(0.50, 0.50, 0.01, sizes=(1,), depths=(1,), resting=resting)
    retained = [p for p in plans if p["retain_existing"]]
    assert retained

def test_bounded():
    plans = candidate_plans(0.50, 0.50, 0.01, max_plans=8)
    assert len(plans) <= 8
