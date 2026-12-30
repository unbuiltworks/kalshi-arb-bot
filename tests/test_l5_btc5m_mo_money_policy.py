"""BTC5m MO MONEY is research-only and PAPER FIRST (issue #260). No research-session fixture here:
readiness, the arm boundary, the runtime arm, package validation and the admission harness each meet
the name as a live start would, and refuse it. With the selector unset or OFF every code path of the
executor is the one it was before.
"""
import datetime as dt
import inspect
import json
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_mo_money as MM
from src import l5_btc5m_readiness as READY
from src import l5_btc5m_runner as RUN
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_0140_recovery_retry as T
from tests import test_l5_btc5m_runtime_arm as RT
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests.test_l5_btc5m_execution import armed, place, rig, scripted  # noqa: F401
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401

MMK = "L5_BTC5M_MO_MONEY"
PK = "L5_BTC5M_MO_MONEY_PARAMS"
SR = "L5_BTC5M_SIMPLE_RULES"
NOT_ON = ["", "OFF", "on", "On", "1", "YES", "TRUE", " ON", "ON ", "ON\n", "0", None]


def test_one_selector_exact_value_listed_as_research_only():
    assert X.MO_MONEY_ENV == MMK and X.MO_MONEY_PARAMS_ENV == PK
    assert X.OPEN_EXPERIMENTS.count(MMK) == 1 and X.OPEN_EXPERIMENTS[-1] == SR      # the simple-rules pin holds
    assert MMK in X.INVENTORY_FIRST_NOT_HONOURED and PK in X.INVENTORY_FIRST_NOT_HONOURED
    assert X.mo_money_on({MMK: "ON"}) is True
    for value in NOT_ON:
        assert X.mo_money_on({MMK: value}) is False, repr(value)
    assert X.mo_money_on({}) is False
    src = inspect.getsource(X)
    assert src.count('"L5_BTC5M_MO_MONEY"') == 1 and src.count('"L5_BTC5M_MO_MONEY_PARAMS"') == 1
    # the pure module and the paper adapter know no environment name
    from src import l5_btc5m_mo_money_paper as PA
    for mod in (MM, PA):
        assert "L5_" not in inspect.getsource(mod).replace(mod.__doc__, "")


def test_only_unset_or_off_is_not_refused():
    assert X.blocked_open_experiments({MMK: "ON"}) == (MMK,)
    for value in NOT_ON:
        blocked = X.blocked_open_experiments({MMK: value})
        assert blocked == (() if value in ("", "OFF") else (MMK,)), repr(value)
    assert X.blocked_open_experiments({}) == ()


@pytest.mark.parametrize("maker_only", [True, False])
def test_package_validation_and_arm_set_refuse(maker_only):
    t = dt.datetime(2030, 1, 2, 19, tzinfo=dt.timezone.utc)
    kw = dict(t0=t, issued=t - dt.timedelta(hours=1), deployment="offline", loss_usd="0.2566",
              maker_only=maker_only)
    pkg = P.build(campaign_id="offline", **kw)
    assert P.validate(pkg, **kw) == [] and MMK not in pkg and PK not in pkg
    bad = dict(pkg, **{MMK: "ON"})
    assert ("open_experiment", MMK, X.EXPERIMENT_REFUSAL) in P.validate(bad, **kw)
    for raw, extra in [(bad, {}), (bad, {MMK: "OFF"}), (pkg, {MMK: "ON"}), (pkg, {MMK: "on"})]:
        with pytest.raises(ValueError, match=MMK):
            P.arm_set(raw, extra)


def test_readiness_and_the_arm_boundary_refuse(tmp_path, monkeypatch):
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating)
    now = F.T0 + dt.timedelta(seconds=1)
    assert READY.evaluate(market=F.M0, now=now)["ready"]
    monkeypatch.setenv(MMK, "ON")
    assert not READY.evaluate(market=F.M0, now=now)["ready"]
    result = sim.session.start()
    assert result["preflight"] == "FAILED" and not result["transport_armed"]
    assert "open_experiment:" + X.EXPERIMENT_REFUSAL + ":" + MMK in result["readiness_blockers"]
    monkeypatch.setattr(RUN.AUTH, "authorize_arming", lambda **kw: pytest.fail("claimed"))
    with pytest.raises(RUN.AUTH.ArmingRefusal) as exc:
        RUN.arm_through_boundary(sim.session)
    assert exc.value.reason == X.EXPERIMENT_REFUSAL and MMK in exc.value.detail["keys"]
    assert not sim.venue.armed and not sim.venue.sent


def test_runtime_arm_refuses_before_the_overlay():
    env = RT.base_env(**{MMK: "ON"})
    original = dict(env)
    h = RT.Harness(env)
    res = h.run()
    assert not res["armed"] and res["reason"] == X.EXPERIMENT_REFUSAL
    assert res["keys"] == [MMK] and not h.calls and not h.writes and env == original
    assert RT.Harness(RT.base_env(**{MMK: "OFF"})).run()["armed"]


def test_admission_refuses_the_last_package_with_the_selector(tmp_path, settings):
    def book(t):
        return dict(bid=D(".37"), ask=D(".38"), age_s=.1)
    env = dict(T.live_settings(settings), **{MMK: "ON"})
    out = A.run_scenario(env, "mo-money-admission", book, conservative=D(".7604"), venue=D("20.7"),
                         workdir=str(tmp_path))
    assert out["preflight"] == "FAILED" and out["orders"] == []
    assert MMK in str(out["preflight_failed"])


def test_effective_configuration_reports_the_selector():
    doc = RUN.execution_resolution_doc({MMK: "ON"})["execution_resolved"]
    assert doc[MMK] is True
    assert RUN.execution_resolution_doc({MMK: "OFF"})["execution_resolved"][MMK] is False
    assert RUN.execution_resolution_doc({}) == {}


def test_fault_reasons(monkeypatch):
    ok = {"retention": "STRICT", "retain_frac": D("0.5")}
    env = {X.PRESEND_REFRESH_ENV: "ON"}
    assert X.mo_money_fault(ok, env) is None
    assert X.mo_money_fault(ok, {}) == "MO_MONEY_INVALID:NO_PRESEND_REREAD"
    assert X.mo_money_fault(None, env) == "MO_MONEY_INVALID:NO_RETENTION_CONFIG"
    assert X.mo_money_fault(ok, dict(env, **{SR: "ON"})) == "MO_MONEY_INVALID:SIMPLE_RULES_ON"
    assert X.mo_money_fault(ok, dict(env, **{X.INVENTORY_FIRST_ENV: "ON"})) == "MO_MONEY_INVALID:INVENTORY_FIRST_ON"
    assert X.mo_money_fault(ok, dict(env, **{X.POSITION_CYCLE_ENV: "ON"})) == "MO_MONEY_INVALID:POSITION_CYCLE_ON"
    assert X.mo_money_fault(ok, dict(env, **{X.OPEN_PAIR_OR_SKIP_ENV: "ON"})) == "MO_MONEY_INVALID:OPEN_PAIR_OR_SKIP_ON"
    assert X.mo_money_fault(ok, dict(env, **{X.OPEN_PAIR_OR_SKIP_ENV: ""})) is None
    assert X.mo_money_fault(ok, dict(env, **{PK: "{bad json"})) == "MO_MONEY_INVALID:PARAMS_INVALID"
    assert X.mo_money_fault(ok, dict(env, **{PK: '{"entry_max_px": 2}'})) == "MO_MONEY_INVALID:PARAMS_INVALID"
    assert X.mo_money_fault(ok, dict(env, **{PK: '{"pair_ceiling": "0.71"}'})) is None
    assert X.mo_money_config(dict(env, **{PK: '{"pair_ceiling": "0.71"}'}))["pair_ceiling"] == D("0.71")
    assert X.mo_money_config({}) == MM.DEFAULTS
    # the other selectors refuse this one by name too
    from tests import l5_btc5m_inventory_first_lane as LANE
    _pkg, arm = F.package()
    if_env = dict(arm, **LANE.env())
    assert X.inventory_first_fault(if_env) is None
    assert X.inventory_first_fault(dict(if_env, **{MMK: "ON"})) == X.INVENTORY_FIRST_INVALID + ":MO_MONEY"


def test_seam_inputs_are_read_only_and_work_without_an_executor():
    row = {"side": "UP", "qty": "0.50", "filled_qty": "0.10", "price": "0.36", "cancel_requested": True}
    live = {"side": "DOWN", "qty": "0.50", "filled_qty": "0", "price": "0.61"}
    got = X.mo_money_inputs([("a", row), ("b", live)], D("0"), None, "m")
    assert got == {"inflight": [("UP", D("0.40"), D("0.36"), D("0"))], "rested": [None]}
    assert set(got) == {"inflight", "rested"}


def test_guard_names_the_lane_limits_and_only_refuses_or_shrinks():
    from src import l5_btc5m_dynamic_inventory as DI
    Z = D(0)
    qty, cost = {"UP": Z, "DOWN": Z}, {"UP": Z, "DOWN": Z}
    lims = {"unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"), "side_usd": D("1.00"), "exposure_usd": D("1.00")}
    g = X.mo_money_guard(qty, cost, [], [], dict(DI.DEFAULTS), lims, D("0"), D("1.00"), Z, Z)
    assert g([{"side": "UP", "price": D(".40"), "qty": D("1.00"), "kind": "MM_ENTRY"}]) == []
    assert g([{"side": "UP", "price": D(".40"), "qty": D("3.00"), "kind": "MM_ENTRY"}]) == ["EXPOSURE_CAP"]
    breach = g([{"side": "UP", "price": D(".40"), "qty": D("2.00"), "kind": "MM_ENTRY"}])
    assert breach and "EXPOSURE_CAP" not in breach and all(isinstance(b, str) for b in breach)


def test_send_boundary_at_or_under_the_bid_and_never_crossing(monkeypatch):
    f = X.mo_money_send_fault
    book = {"bid": D(".46"), "ask": D(".49")}
    same = {"ok": True, "bid": D(".46"), "ask": D(".49")}                  # UP bid 0.46, DOWN bid 0.51
    assert f("UP", D(".46"), book, same) is None and f("UP", D(".40"), book, same) is None
    assert f("DOWN", D(".51"), book, same) is None and f("DOWN", D(".30"), book, same) is None
    assert f("UP", D(".47"), book, same)["why"] == X.MO_MONEY_SEND_WHY
    assert f("UP", D(".49"), book, same)["why"] == "PRESEND_WOULD_CROSS"
    assert f("DOWN", D(".52"), book, same)["why"] == X.MO_MONEY_SEND_WHY
    assert f("DOWN", D(".54"), book, same)["why"] == "PRESEND_WOULD_CROSS"
    assert f("UP", None, book, same)["why"] == "PRESEND_PRICE_UNREADABLE"
    assert f("UP", D(".40"), book, None)["why"] == "PRESEND_BOOK_UNREADABLE"
    assert f("UP", D(".40"), book, {"ok": False})["why"] == "PRESEND_BOOK_UNREADABLE"
    assert f("UP", D(".40"), book, {"ok": True, "bid": D(".46"), "ask": None})["why"] == "PRESEND_BOOK_UNREADABLE"
    order = {"post_only": True, "action": "BUY", "reason": "WINWIN_SEED"}
    monkeypatch.delenv(MMK, raising=False)
    assert X.mo_money_send_gate(order) is False
    for off in ("on", "OFF", "1", ""):
        monkeypatch.setenv(MMK, off)
        assert X.mo_money_send_gate(order) is False
    monkeypatch.setenv(MMK, "ON")
    assert X.mo_money_send_gate(order) is True
    assert X.mo_money_send_gate(dict(order, post_only=False)) is False
    assert X.mo_money_send_gate(dict(order, reason="OTHER")) is False


def test_core_placement_fails_closed_without_the_seed_mode(rig, armed, monkeypatch):
    """Selector on with the Win-Win seed mode off: an order the core decision wants to place is refused
    by name and nothing reaches the venue. The same step with the selector OFF places it."""
    scripted(monkeypatch, place("UP", "0.58", "0.17"))
    monkeypatch.delenv("L5_BTC5M_WINWIN_SEED", raising=False)
    monkeypatch.setenv(MMK, "ON")
    rep = rig.step(bid="0.60", ask="0.62", t=5.0)
    assert [x["reason"] for x in rep["refused"]] == [X.MO_MONEY_INVALID + ":WINWIN_SEED_OFF"]
    assert rig.sent() == [] and not rig.ex._ledger["orders"] and "winwin" not in rep
    monkeypatch.setenv(MMK, "OFF")
    rep = rig.step(bid="0.60", ask="0.62", t=5.0)
    assert rig.sent() == [("UP", D("0.58"), D("0.17"))] and not rep["refused"]


def test_off_is_byte_for_byte_the_old_path(rig, armed, monkeypatch):
    """Unset and OFF place the same order through the same path and record no trace of this mode."""
    scripted(monkeypatch, place("UP", "0.58", "0.17"))
    monkeypatch.delenv(MMK, raising=False)
    rep_unset = rig.step(bid="0.60", ask="0.62", t=5.0)
    assert rig.sent() == [("UP", D("0.58"), D("0.17"))]
    assert "mo_money" not in json.dumps(rep_unset, default=str)
