"""BTC5m SIMPLE RULES is research-only. No research-session fixture here:
readiness, the arm boundary, the runtime arm, package validation and the
admission harness each meet the name as a live start would, and refuse it.
"""
import datetime as dt
import inspect
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_readiness as READY
from src import l5_btc5m_runner as RUN
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_0140_recovery_retry as T
from tests import test_l5_btc5m_runtime_arm as RT
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests.test_l5_btc5m_execution import armed, place, rig, scripted  # noqa: F401
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401

SR = "L5_BTC5M_SIMPLE_RULES"
NOT_ON = ["", "OFF", "on", "On", "1", "YES", "TRUE", " ON", "ON ", "ON\n", "0", None]


def test_one_selector_exact_value_listed_last_as_research_only():
    assert X.SIMPLE_RULES_ENV == SR and X.OPEN_EXPERIMENTS[-1] == SR
    assert X.OPEN_EXPERIMENTS.count(SR) == 1
    assert X.simple_rules_on({SR: "ON"}) is True
    for value in NOT_ON:
        assert X.simple_rules_on({SR: value}) is False, repr(value)
    assert X.simple_rules_on({}) is False
    # the only environment name the change adds
    src = inspect.getsource(X)
    assert src.count('"L5_BTC5M_SIMPLE_RULES"') == 1
    from src import l5_btc5m_simple_rules as SRM
    assert "L5_" not in inspect.getsource(SRM).replace("L5_BTC5M_SIMPLE_RULES", "")


def test_only_unset_or_off_is_not_refused():
    assert X.blocked_open_experiments({SR: "ON"}) == (SR,)
    for value in NOT_ON:
        blocked = X.blocked_open_experiments({SR: value})
        assert blocked == (() if value in ("", "OFF") else (SR,)), repr(value)
    assert X.blocked_open_experiments({}) == ()


@pytest.mark.parametrize("maker_only", [True, False])
def test_package_validation_and_arm_set_refuse(maker_only):
    t = dt.datetime(2030, 1, 2, 19, tzinfo=dt.timezone.utc)
    kw = dict(t0=t, issued=t - dt.timedelta(hours=1), deployment="offline", loss_usd="0.2566",
              maker_only=maker_only)
    pkg = P.build(campaign_id="offline", **kw)
    assert P.validate(pkg, **kw) == [] and SR not in pkg
    bad = dict(pkg, **{SR: "ON"})
    assert ("open_experiment", SR, X.EXPERIMENT_REFUSAL) in P.validate(bad, **kw)
    for raw, extra in [(bad, {}), (bad, {SR: "OFF"}), (pkg, {SR: "ON"}), (pkg, {SR: "on"})]:
        with pytest.raises(ValueError, match=SR):
            P.arm_set(raw, extra)


def test_readiness_and_the_arm_boundary_refuse(tmp_path, monkeypatch):
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating)
    now = F.T0 + dt.timedelta(seconds=1)
    assert READY.evaluate(market=F.M0, now=now)["ready"]
    monkeypatch.setenv(SR, "ON")
    assert not READY.evaluate(market=F.M0, now=now)["ready"]
    result = sim.session.start()
    assert result["preflight"] == "FAILED" and not result["transport_armed"]
    assert "open_experiment:" + X.EXPERIMENT_REFUSAL + ":" + SR in result["readiness_blockers"]
    monkeypatch.setattr(RUN.AUTH, "authorize_arming", lambda **kw: pytest.fail("claimed"))
    with pytest.raises(RUN.AUTH.ArmingRefusal) as exc:
        RUN.arm_through_boundary(sim.session)
    assert exc.value.reason == X.EXPERIMENT_REFUSAL and SR in exc.value.detail["keys"]
    assert not sim.venue.armed and not sim.venue.sent


def test_runtime_arm_refuses_before_the_overlay():
    env = RT.base_env(**{SR: "ON"})
    original = dict(env)
    h = RT.Harness(env)
    res = h.run()
    assert not res["armed"] and res["reason"] == X.EXPERIMENT_REFUSAL
    assert res["keys"] == [SR] and not h.calls and not h.writes and env == original
    assert RT.Harness(RT.base_env(**{SR: "OFF"})).run()["armed"]


def test_admission_refuses_the_last_package_with_the_selector(tmp_path, settings):
    """The admission harness on the last package's settings plus the selector: the start fails
    pre-flight on the name and no order is ever sent."""
    def book(t):
        return dict(bid=D(".37"), ask=D(".38"), age_s=.1)
    env = dict(T.live_settings(settings), **{SR: "ON"})
    out = A.run_scenario(env, "simple-admission", book, conservative=D(".7604"), venue=D("20.7"),
                         workdir=str(tmp_path))
    assert out["preflight"] == "FAILED" and out["orders"] == []
    assert SR in str(out["preflight_failed"])


def test_effective_configuration_reports_the_selector():
    doc = RUN.execution_resolution_doc({SR: "ON"})["execution_resolved"]
    assert doc[SR] is True
    assert RUN.execution_resolution_doc({SR: "OFF"})["execution_resolved"][SR] is False
    assert RUN.execution_resolution_doc({}) == {}


def test_fault_reasons():
    ok = {"retention": "STRICT", "retain_frac": D("0.5")}
    assert X.simple_rules_fault(ok) is None
    assert X.simple_rules_fault(None) == "SIMPLE_RULES_INVALID:NO_RETENTION_CONFIG"
    assert X.simple_rules_fault(dict(ok, retention="OFF")) == "SIMPLE_RULES_INVALID:RETENTION_NOT_STRICT_HALF"
    assert X.simple_rules_fault(dict(ok, retain_frac=D("0.6"))) == "SIMPLE_RULES_INVALID:RETENTION_NOT_STRICT_HALF"


def test_seam_inputs_are_read_only_and_work_without_an_executor():
    cfg = {"add_qty": D("0.25")}
    row = {"side": "UP", "qty": "0.50", "filled_qty": "0.10", "price": "0.36", "cancel_requested": True}
    live = {"side": "DOWN", "qty": "0.50", "filled_qty": "0", "price": "0.61"}
    got = X.simple_rules_inputs([("a", row), ("b", live)], D("0"), cfg, None, "m")
    assert got["inflight"] == [("UP", D("0.40"), D("0.36"), D("0"))] and got["recovery_open"] is False
    for outcome, is_open in (("WAITING_MAKER", True), ("NO_CROSS:LIGHT_ABOVE_CAP", True),
                             ("CANCEL_PENDING", True), ("REFUSED:NO_GRANT", True),
                             ("HANDED_OVER:RETRIES_EXHAUSTED", False), ("HANDED_OVER:PAST_DEADLINE", False),
                             ("HANDED_OVER:LADDER_ACTIVE", False), ("NO_OPENING", False), ("FLAT", False),
                             ("BALANCED", False), ("HANDED_OVER_STEP:X", True),
                             ("HANDED_OVER_AFTER_CANCEL:TRIGGER_LAPSED", True),
                             ("REFUSED:PROBE_NOT_OK", True), ("REFUSED:ORDER_UNCERTAIN", True),
                             ("REFUSED:BOOK_STALE", True), ("PENDING_REMAINDER", True),
                             # a refused recovery still counts as open: a grant can appear later in
                             # the window, and a rung must not stand between it and the opening
                             ("REFUSED:PARAMS_INVALID", True), ("REFUSED:WINWIN_TWO_SIDED_OFF", True),
                             ("REFUSED:ENVELOPE_NO_TAKER_GRANT", True)):
        got = X.simple_rules_inputs([], D("0"), cfg, ("m", {"outcome": outcome}), "m")
        assert got["recovery_open"] is is_open, outcome
    assert X.simple_rules_inputs([], D("0"), cfg, ("other", {"outcome": "WAITING_MAKER"}), "m")[
        "recovery_open"] is False


def test_core_placement_fails_closed_without_the_seed_mode(rig, armed, monkeypatch):
    """Selector on with the Win-Win seed mode off: an order the core decision wants to place is refused
    by name and nothing reaches the venue. The same step without the selector places it."""
    scripted(monkeypatch, place("UP", "0.58", "0.17"))
    monkeypatch.delenv("L5_BTC5M_WINWIN_SEED", raising=False)
    monkeypatch.setenv(SR, "ON")
    rep = rig.step(bid="0.60", ask="0.62", t=5.0)
    assert [x["reason"] for x in rep["refused"]] == [X.SIMPLE_RULES_INVALID + ":WINWIN_SEED_OFF"]
    assert rig.sent() == [] and not rig.ex._ledger["orders"] and "winwin" not in rep
    monkeypatch.setenv(SR, "OFF")
    rep = rig.step(bid="0.60", ask="0.62", t=5.0)
    assert rig.sent() == [("UP", D("0.58"), D("0.17"))] and not rep["refused"]
