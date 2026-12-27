"""WINWIN_SURPLUS_REENTRY_V1: the setting, its finite values and its pin in
both grant documents. Setting and documents must agree exactly, at arming and
on every step; anything else refuses and withdraws the resting set."""
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from scripts import l5_btc5m_arming_package as P
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_cycle_admission as CA
from tests.test_l5_btc5m_cycle_budgets import MAKER, maker_env
from tests.test_l5_btc5m_cycle_reentry_admission import (FLAG, recording, reentry_env,
                                                        reentry_package)
from tests.test_l5_btc5m_inventory_first_owner_decisions import _package

ERR = X.POSITION_CYCLE_INVALID + ":"
PIN = {X.CYCLE_REENTRY_BOUND_KEY: 2, X.CYCLE_REENTRY_RULE_KEY: 1}


def _with_bounds(env, change, docs=X.FIRST_CHECK_DOCS):
    """A copy of `env` whose named grant documents had `change` applied to
    their bounds; the direct approval keeps mirroring the lane's."""
    out = dict(env)
    for key in docs:
        grant = json.loads(out[key])
        change(grant[X.CYCLE_BOUNDS_FIELD])
        out[key] = json.dumps(grant, separators=(",", ":"))
    out["L5_CAMPAIGN_APPROVAL"] = out["L5_CAMPAIGN_APPROVAL_BTC5M"]
    return out


def test_the_package_pins_the_setting_in_both_documents():
    for n in ("1", "2"):
        pkg = reentry_package(n)
        arm = pkg["arm_set"]
        assert pkg["validation"] == {"ok": True, "failures": []}
        assert arm[X.CYCLE_REENTRY_ENV] == n == pkg["variables"][X.CYCLE_REENTRY_ENV]
        for key in X.FIRST_CHECK_DOCS:
            bounds = json.loads(arm[key])[X.CYCLE_BOUNDS_FIELD]
            assert bounds == dict(X.CYCLE_BOUNDS, **{X.CYCLE_REENTRY_BOUND_KEY: int(n),
                                                     X.CYCLE_REENTRY_RULE_KEY: 1})
            assert all(type(v) is int for v in bounds.values())
        assert arm["L5_CAMPAIGN_APPROVAL"] == arm["L5_CAMPAIGN_APPROVAL_BTC5M"]
        assert pkg["closeout_set"][X.CYCLE_REENTRY_ENV] == ""
        assert arm[X.WINDOW_ORDER_CAP_ENV] == "4"
        text = "\n".join(pkg["approval_summary"])
        for needle in (X.CYCLE_REENTRY_POLICY, X.CYCLE_REENTRY_ENV + "=" + n,
                       "new-risk orders sent after the fourth send",
                       "at most %s per window" % n, "0.01 contract",
                       "half the confirmed fee-inclusive surplus", "$0.02 per window",
                       "at most 10 orders per window", "at most 4 new-risk maker orders",
                       "No re-entry after a filled crossing order",
                       "no evidence of profit"):
            assert needle in text, needle
    # every limit of the profile is the default package's
    base, two = _package(CA.ARGS)["arm_set"], reentry_package("2")["arm_set"]
    assert not A.limits_not_raised(base, two) and not A.limits_not_raised(two, base)
    changed = {k for k in set(base) | set(two) if base.get(k) != two.get(k)}
    again = _package(CA.ARGS)["arm_set"]
    noise = {k for k in set(base) | set(again) if base.get(k) != again.get(k)}   # nonces
    assert X.CYCLE_REENTRY_ENV in changed and X.CYCLE_REENTRY_ENV not in noise
    assert changed <= noise | {X.CYCLE_REENTRY_ENV, "L5_CAMPAIGN_APPROVAL",
                               *X.FIRST_CHECK_DOCS}, changed - noise
    # and inside the two documents only the pin differs
    for key in X.FIRST_CHECK_DOCS:
        a, b = json.loads(base[key]), json.loads(two[key])
        assert set(a) == set(b)
        assert {k for k in a if a[k] != b[k] and "nonce" not in k} <= {X.CYCLE_BOUNDS_FIELD}


@pytest.mark.parametrize("value", ["0", "3", "ON", "OFF", " 2", "02", "2 ", "1.0", "-1", "two"])
@pytest.mark.parametrize("arming", [True, False])
def test_a_value_outside_the_finite_set_is_refused(value, arming):
    assert X.cycle_reentry_limit({X.CYCLE_REENTRY_ENV: value}) == (None, "WINWIN_REENTRY")
    for env in (reentry_env("2"), CA.proposed()):
        env[X.CYCLE_REENTRY_ENV] = value
        assert X.position_cycle_fault(env, arming=arming) == ERR + "WINWIN_REENTRY"


def test_the_limit_reads_only_the_exact_values():
    assert X.cycle_reentry_limit({}) == (None, None)
    assert X.cycle_reentry_limit({X.CYCLE_REENTRY_ENV: ""}) == (None, None)
    assert X.cycle_reentry_limit({X.CYCLE_REENTRY_ENV: "1"}) == (1, None)
    assert X.cycle_reentry_limit({X.CYCLE_REENTRY_ENV: "2"}) == (2, None)
    assert X.cycle_reentry_limit({X.CYCLE_REENTRY_ENV: 2}) == (None, "WINWIN_REENTRY")


@pytest.mark.parametrize("arming", [True, False])
def test_setting_and_documents_must_agree(arming):
    def fault(env):
        return X.position_cycle_fault(env, arming=arming)
    on = reentry_env("2")
    assert fault(on) is None
    bad = ERR + "FIRST_CHECK_BOUNDS"
    # the setting on, the pin missing from either document or from both
    for docs in (X.FIRST_CHECK_DOCS[:1], X.FIRST_CHECK_DOCS[1:], X.FIRST_CHECK_DOCS):
        for key in PIN:
            assert fault(_with_bounds(on, lambda b, key=key: b.pop(key), docs)) == bad
        assert fault(_with_bounds(on, lambda b: [b.pop(k) for k in PIN], docs)) == bad
    # the documents pin it, the setting is absent or empty
    for value in (None, ""):
        off = dict(on)
        off.pop(X.CYCLE_REENTRY_ENV)
        if value is not None:
            off[X.CYCLE_REENTRY_ENV] = value
        assert fault(off) == bad
    # the default documents, the setting on
    plain = CA.proposed()
    assert fault(plain) is None
    assert fault(dict(plain, **{X.CYCLE_REENTRY_ENV: "2"})) == bad
    assert fault(dict(plain, **{X.CYCLE_REENTRY_ENV: "1"})) == bad
    # N differs between setting and documents, either way
    assert fault(dict(on, **{X.CYCLE_REENTRY_ENV: "1"})) == bad
    assert fault(_with_bounds(on, lambda b: b.update({X.CYCLE_REENTRY_BOUND_KEY: 1}))) == bad
    assert fault(_with_bounds(on, lambda b: b.update({X.CYCLE_REENTRY_BOUND_KEY: 3}))) == bad
    # another rule version, or a value that is not an integer
    for key, value in ((X.CYCLE_REENTRY_RULE_KEY, 2), (X.CYCLE_REENTRY_RULE_KEY, 0),
                       (X.CYCLE_REENTRY_RULE_KEY, True), (X.CYCLE_REENTRY_RULE_KEY, "1"),
                       (X.CYCLE_REENTRY_RULE_KEY, 1.0), (X.CYCLE_REENTRY_BOUND_KEY, "2"),
                       (X.CYCLE_REENTRY_BOUND_KEY, 2.0), (X.CYCLE_REENTRY_BOUND_KEY, True),
                       (X.CYCLE_REENTRY_BOUND_KEY, None)):
        assert fault(_with_bounds(on, lambda b, k=key, v=value: b.update({k: v}))) == bad, (
            key, value)
    # an unknown extra key beside the pin
    assert fault(_with_bounds(on, lambda b: b.update(winwin_reentry_extra=1))) == bad
    # the existing bounds stay pinned exactly with the rule on
    assert fault(_with_bounds(on, lambda b: b.update(orders_per_window=5))) == bad
    assert fault(dict(on, **{X.WINDOW_ORDER_CAP_ENV: "5"})) == ERR + "BOUND"
    assert fault(dict(on, **{X.WINDOW_ORDER_CAP_ENV: "6"})) == ERR + "BOUND"


def test_the_rule_exists_only_on_the_immediate_ioc_profile():
    maker = maker_env()
    assert X.position_cycle_fault(maker, arming=True) is None
    for n in ("1", "2"):
        for arming in (True, False):
            assert X.position_cycle_fault(dict(maker, **{X.CYCLE_REENTRY_ENV: n}),
                                          arming=arming) == ERR + "WINWIN_REENTRY_PROFILE"
    # off the position cycle the setting changes nothing and enables nothing
    off = dict(maker, **{X.CYCLE_REENTRY_ENV: "2"})
    off.pop(X.POSITION_CYCLE_ENV)
    assert X.position_cycle_fault(off) is None


@pytest.mark.parametrize("args,needle", [
    ([a for a in CA.ARGS if a != "--position-cycle"] + [FLAG, "2"], "NEEDS:--position-cycle"),
    (MAKER + [FLAG, "2"], "NEEDS:--ww-open-taker-wait-s 0"),
    (MAKER + [FLAG, "1"], "NEEDS:--ww-open-taker-pair-cap 1.15"),
])
def test_the_package_tool_refuses_the_flag_alone(args, needle):
    P.set_stage(None)
    try:
        with pytest.raises(SystemExit) as stop:
            P.main(list(args))
    finally:
        P.set_stage(None)
    assert "POSITION_CYCLE_PACKAGE_REFUSED" in str(stop.value) and needle in str(stop.value)


@pytest.mark.parametrize("value", ["0", "3", "ON"])
def test_the_package_tool_accepts_only_one_or_two(value, capsys):
    P.set_stage(None)
    try:
        with pytest.raises(SystemExit) as stop:
            P.main(CA.ARGS + [FLAG, value])
    finally:
        P.set_stage(None)
    assert stop.value.code == 2 and "invalid choice" in capsys.readouterr().err


@pytest.mark.parametrize("change", ["", "1", "3"])
def test_a_change_of_the_setting_mid_window_withdraws_and_sends_nothing(tmp_path, change):
    """`oscillating`: the first re-entry is sent at 80 s and rests. At the
    85 s step the service variable no longer equals the documents' pin."""
    seen = {"faults": [], "live": {}}

    def prepare(sim):
        step = sim.ex.step

        def traced(**kw):
            t = kw["t_in_window_s"]
            if t == 85:
                seen["live"]["before"] = len(sim.ex.live_orders())
                os.environ[X.CYCLE_REENTRY_ENV] = change
            rep = step(**kw)
            if t >= 85:
                seen["faults"].append((rep.get("winwin") or {}).get("fault"))
                seen["live"].setdefault("after", len(sim.ex.live_orders()))
            return rep
        sim.ex.step = traced

    try:
        with recording() as kept:
            run = A.run_scenario(reentry_env("2"), "oscillating", A.SCENARIOS["oscillating"],
                                 workdir=str(tmp_path), conservative=D(1), venue=D(10),
                                 prepare=prepare)
    finally:
        os.environ.pop(X.CYCLE_REENTRY_ENV, None)
    assert not run.get("error") and run["preflight"] == "PASSED"
    assert [o["t"] for o in run["orders"]] == [0, 0, 5, 10, 80]
    assert seen["live"] == {"before": 1, "after": 0}
    expected = ERR + ("WINWIN_REENTRY" if change == "3" else "FIRST_CHECK_BOUNDS")
    assert seen["faults"] and set(seen["faults"]) == {expected}
    rows = kept["oscillating"]["rows"]
    (re_row,) = [r for r in rows if r.get(X.CYCLE_REENTRY_KEY)]
    assert re_row["state"] == X.CANCELLED and D(re_row["filled_qty"]) == 0
    assert not kept["oscillating"]["live"] and run["reconcile"]["qty_match"]


def test_the_reports_carry_the_rule_only_when_its_setting_is_on(monkeypatch):
    from src import l5_btc5m_runner as R
    rows = {"a": {"market": "M", "side": "UP", "qty": "0.01", "price": "0.47",
                  "filled_qty": "0.01", "state": X.FILLED, "post_only": True,
                  "reason": "WINWIN_SEED", "venue_order_id": "v",
                  X.CYCLE_CLASS_KEY: X.CYCLE_RISK, X.CYCLE_REENTRY_KEY: True,
                  X.CYCLE_REENTRY_STAKE_KEY: "0.0047", X.CYCLE_REENTRY_FLOOR_KEY: "0.0100"}}
    for k in (X.POSITION_CYCLE_ENV, X.CYCLE_REENTRY_ENV):
        monkeypatch.delenv(k, raising=False)
    assert R._winwin_reentry_report(rows, "M") == {}
    monkeypatch.setenv(X.POSITION_CYCLE_ENV, "ON")
    assert R._winwin_reentry_report(rows, "M") == {}
    monkeypatch.setenv(X.CYCLE_REENTRY_ENV, "")
    assert R._winwin_reentry_report(rows, "M") == {}
    monkeypatch.setenv(X.CYCLE_REENTRY_ENV, "2")
    assert R._winwin_reentry_report(rows, "M") == {"winwin_reentry": {
        "policy": "WINWIN_SURPLUS_REENTRY_V1", "setting": "2", "sent": 1, "filled": 1,
        "stake_usd": "0.0047", "new_risk_sent": 1, "sends": 1,
        "rows": [{"client_order_id": "a", "side": "UP", "qty": "0.01", "price": "0.47",
                  "filled_qty": "0.01", "stake": "0.0047", "floor_before": "0.0100"}],
        "bounds": {"per_window": 2, "new_risk_sends": 4, "sends": 10, "window_usd": "0.02"}}}
    monkeypatch.delenv(X.POSITION_CYCLE_ENV)
    assert R._winwin_reentry_report(rows, "M") == {}
    # the effective-config record names the setting only when it is set
    import inspect
    src = inspect.getsource(R)
    block = src[src.index('emit("L5_BTC5M_EFFECTIVE_CONFIG"'):]
    block = block[:block.index('"labels"')]
    assert ('**({"cycle_winwin_reentry": os.environ[X.CYCLE_REENTRY_ENV]}' in block
            and 'if os.environ.get(X.CYCLE_REENTRY_ENV) not in (None, "") else {})' in block)
