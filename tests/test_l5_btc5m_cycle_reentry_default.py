"""With L5_BTC5M_CYCLE_WINWIN_REENTRY absent the position cycle is exactly the
chronological limit of four: same sends, same rows, same refusal, same package.

BASELINE below: the sends of `simulate_admission(proposed())` captured at the
signed 2fe9d1f9bc123d52fe8fdc14bff730076d66cd06, before the rule existed
(t, side, price, qty, post_only; sorted, the two opening legs leave in either
order)."""
from decimal import Decimal as D

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_cycle_admission as CA
from tests.test_l5_btc5m_cycle_reentry_admission import marked, recording
from tests.test_l5_btc5m_inventory_first_owner_decisions import _package

BASELINE = {
    "oscillating": [(0.0, "DOWN", "0.33", "0.50", True), (0.0, "UP", "0.63", "0.50", True),
                    (5.0, "UP", "0.68", "0.50", False), (10.0, "UP", "0.65", "0.50", True)],
    "oscillating_fast": [(0.0, "DOWN", "0.48", "0.50", True), (0.0, "UP", "0.48", "0.50", True),
                         (10.0, "UP", "0.50", "0.50", True), (40.0, "UP", "0.47", "0.01", True),
                         (45.0, "DOWN", "0.48", "0.01", True)],
    "stranded": [(0.0, "DOWN", "0.48", "0.50", True), (0.0, "UP", "0.48", "0.50", True),
                 (10.0, "DOWN", "0.54", "0.50", False), (15.0, "DOWN", "0.50", "0.50", True)],
    "stranded_mild": [(0.0, "DOWN", "0.48", "0.50", True), (0.0, "UP", "0.48", "0.50", True),
                      (10.0, "DOWN", "0.53", "0.50", False), (15.0, "DOWN", "0.50", "0.50", True)],
    "falling": [(0.0, "DOWN", "0.28", "0.50", True), (0.0, "UP", "0.68", "0.50", True),
                (10.0, "DOWN", "0.33", "0.50", False), (15.0, "DOWN", "0.30", "0.50", True)],
    "reversals": [(0.0, "DOWN", "0.48", "0.50", True), (0.0, "UP", "0.48", "0.50", True),
                  (5.0, "DOWN", "0.53", "0.50", False), (10.0, "DOWN", "0.50", "0.50", True)],
}
BASELINE_PAYOFFS = {
    "oscillating": ("0.0100", "0.0100"), "oscillating_fast": ("0.0105", "0.0105"),
    "stranded": ("0.2600", "-0.2400"), "stranded_mild": ("0.2600", "-0.2400"),
    "falling": ("0.1600", "-0.3400"), "reversals": ("0.0100", "0.0100")}
COUNT_KEYS = {X.CYCLE_RISK, X.CYCLE_REDUCE, X.CYCLE_TAKER, "replaced", "aborted",
              "aborted_reducing", "sent"}


def _has_reentry_key(doc):
    if isinstance(doc, dict):
        return any("reentry" in str(k) or _has_reentry_key(v) for k, v in doc.items())
    if isinstance(doc, (list, tuple)):
        return any(_has_reentry_key(v) for v in doc)
    return False


def test_the_setting_absent_is_the_signed_behaviour(monkeypatch):
    env = CA.proposed()
    assert X.CYCLE_REENTRY_ENV not in env and X.cycle_reentry_limit(env) == (None, None)
    calls = []
    real = WW.position_cycle

    def spy(**kw):
        calls.append(sorted(kw))
        return real(**kw)
    monkeypatch.setattr(WW, "position_cycle", spy)
    with recording() as kept:
        out = A.simulate_admission(env, conservative_headroom="1.00")
    assert set(out["runs"]) == set(BASELINE)
    for name, run in out["runs"].items():
        sends = sorted((o["t"], o["side"], o["price"], o["qty"], o["post_only"])
                       for o in run["orders"])
        assert sends == BASELINE[name], name
        rc = run["reconcile"]
        assert (rc["payoff_if_up_usd"], rc["payoff_if_down_usd"]) == BASELINE_PAYOFFS[name]
        assert not run["refusals"]
        rows = kept[name]["rows"]
        assert not marked(rows)
        assert not any(k.startswith("cycle_reentry") for r in rows for k in r)
        assert set(kept[name]["counts"]) == COUNT_KEYS
        assert kept[name]["reentry"] == {"sent": 0, "stake_usd": D(0)}
        (rep,) = kept[name]["report"]
        assert "winwin_reentry" not in rep and "recovery_fee" in rep
        assert not _has_reentry_key(kept[name]["traces"])
    assert calls and not any("reentry" in kw for kw in calls)
    assert out["capabilities"] == {
        "a_open": "PASS", "b_stranded_recovery": "PASS", "c_falling_accumulation": "FAIL",
        "d_complement": "FAIL", "e_pivot_rebalance": "FAIL",
        "f_reaccumulate_after_rebalance": "FAIL"}


def test_the_refusal_past_four_sends_is_unchanged_without_the_setting(monkeypatch):
    """As tests/test_l5_btc5m_cycle_admission.py forces it: the planner alone
    is told it has sends left. `_place` refuses WINDOW_ORDER_CAP, with the
    same fields as before and no re-entry detail."""
    real_plan = WW.position_cycle

    def plan(**kw):
        assert "reentry" not in kw
        kw["slots"] = max(kw.get("slots") or 0, 2)
        return real_plan(**kw)
    monkeypatch.setattr(WW, "position_cycle", plan)
    refused = []
    real_step = X.Btc5mExecutor.step

    def step(self, **kw):
        out = real_step(self, **kw)
        refused.extend(w for w in out.get("refused") or ()
                       if isinstance(w, dict) and w.get("reason") == "WINDOW_ORDER_CAP")
        return out
    monkeypatch.setattr(X.Btc5mExecutor, "step", step)
    out = A.simulate_admission(CA.proposed(), {"reversals": A.SCENARIOS["reversals"]},
                               conservative_headroom="1.00")
    assert refused and len(out["runs"]["reversals"]["orders"]) == 4
    for w in refused:
        assert "reentry" not in w and not _has_reentry_key(w)
        assert (w["sent"], w["cap"]) == (4, 4)
        assert w["note"] == "orders that reduce unmatched inventory are not refused by this ceiling"
    first = refused[0]
    assert (first["order"]["side"], D(str(first["order"]["qty"])),
            D(str(first["order"]["price"]))) == ("DOWN", D(".01"), D(".47"))


def test_the_default_package_carries_nothing_of_the_rule():
    pkg = _package(CA.ARGS)
    assert pkg["validation"] == {"ok": True, "failures": []}
    import json
    for part in ("arm_set", "variables", "also", "closeout_set"):
        assert X.CYCLE_REENTRY_ENV not in pkg[part], part
    for key in X.FIRST_CHECK_DOCS:
        assert json.loads(pkg["arm_set"][key])[X.CYCLE_BOUNDS_FIELD] == X.CYCLE_BOUNDS
    text = json.dumps(pkg)
    assert X.CYCLE_REENTRY_ENV not in text and X.CYCLE_REENTRY_POLICY not in text
    assert X.CYCLE_REENTRY_BOUND_KEY not in text and X.CYCLE_REENTRY_RULE_KEY not in text
    assert "re-entr" not in text.lower()


def test_the_existing_constants_and_count_keys_are_untouched():
    assert X.CYCLE_BOUNDS == {"last_add_s": 210, "late_from_s": 210,
                              "complete_until_s": 295, "orders_per_window": 4}
    assert (X.CYCLE_REDUCING_SEND_BUDGET, X.CYCLE_UNFILLED_REPLACE_LIMIT,
            X.CYCLE_TAKER_SEND_LIMIT, X.WINDOW_ABORT_LIMIT) == (6, 2, 1, 6)
    assert set(X.cycle_window_counts({}, "M")) == COUNT_KEYS
    # the name is not one another selector's refusal list would catch
    assert not X.CYCLE_REENTRY_ENV.startswith(tuple(X.INVENTORY_FIRST_NOT_HONOURED))
    # the planner module's copies of the rule's figures equal the executor's
    assert (WW.REENTRY_QTY, WW.REENTRY_NEW_RISK_SENDS, WW.REENTRY_LAST_SENT,
            WW.REENTRY_WINDOW_USD, WW.REENTRY_ABORT_LIMIT) == (
        X.CYCLE_REENTRY_QTY, X.CYCLE_REENTRY_NEW_RISK_SENDS, X.CYCLE_REENTRY_LAST_SENT,
        X.CYCLE_REENTRY_WINDOW_USD, X.WINDOW_ABORT_LIMIT)
    assert (X.CYCLE_REENTRY_QTY, X.CYCLE_REENTRY_WINDOW_USD, X.CYCLE_REENTRY_ALLOWED) == (
        D("0.01"), D("0.02"), ("1", "2"))
    assert X.CYCLE_REENTRY_LAST_SENT + 3 == 4 + X.CYCLE_REDUCING_SEND_BUDGET
    assert WW.REENTRY_REPLACE_LIMIT == X.CYCLE_UNFILLED_REPLACE_LIMIT
