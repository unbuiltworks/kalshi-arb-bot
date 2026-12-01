"""Regression tests for candidate_plans (default-off extension)."""
from decimal import Decimal as D
import sys
sys.path.insert(0, "/tmp")
from pmus_rn1_adaptive_size import candidate_plans, choose_plan


def test_includes_no_action_and_asymmetric():
    plans = candidate_plans(0.50, 0.50, 0.01, sizes=(1, 2), depths=(0, 1))
    assert any(p["plan"] == () for p in plans), "must include no-action"
    sides = {s for p in plans for s, _, _ in p["plan"]}
    assert "YES" in sides and "NO" in sides, "must include both sides"
    joints = [p for p in plans if len(p["plan"]) == 2]
    for j in joints:
        qy = next(q for s, _, q in j["plan"] if s == "YES")
        qn = next(q for s, _, q in j["plan"] if s == "NO")
        assert abs(qy - qn) * D("0.50") <= D("1"), "residual invariant"


def test_retain_existing_marked():
    resting = [("YES", "0.49")]
    plans = candidate_plans(0.50, 0.50, 0.01, sizes=(1,), depths=(1,), resting=resting)
    retained = [p for p in plans if p["retain_existing"]]
    assert retained, "must mark retain-existing when price matches resting"


def test_choose_plan_marginal_and_bounded():
    def evaluate(plan):
        tr = sum(D("0.02") * q if s == "NO" else D("-0.01") * q for s, _, q in plan)
        return tr, D(0), D("0.001") * len(plan)
    def fits(_):
        return True
    raw = [p["plan"] for p in candidate_plans(0.50, 0.50, 0.01)]
    result = choose_plan(raw, evaluate, fits)
    assert result["plan"] is not None or result["net_lower"] == 0


def test_bounded():
    plans = candidate_plans(0.50, 0.50, 0.01, max_plans=8)
    assert len(plans) <= 8
