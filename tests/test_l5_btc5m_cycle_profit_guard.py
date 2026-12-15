"""LATE-CYCLE PROFIT GUARD (src/l5_btc5m_cycle_profit_guard.py): unit tests.

Offline; mechanism only. Payoffs are MODELED, not fills."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_cycle_profit_guard as CG

#: three completed pairs, floor +0.05 (the e2e harness scenario (a) state at t=190 s, release arm ON)
QTY = {"UP": D("1.50"), "DOWN": D("1.50")}
COST = {"UP": D("0.745"), "DOWN": D("0.705")}
INIT = [("UP", D("0.50"), D("0.52"), D("0")), ("DOWN", D("0.50"), D("0.42"), D("0"))]
CFG_BOTH = {"mode": "BOTH", "retain": D("0"), "late_s": D("90")}


def _v(**k):
    base = dict(qty=QTY, cost=COST, pending=[], legs=INIT, remaining_s=D("200"), cfg=CFG_BOTH)
    base.update(k)
    return CG.verdict(**base)


# ------------------------------------------------------------------ switches
@pytest.mark.parametrize("val,want", [(None, False), ("ON", True), ("on", False), (" ON", False), ("YES", False),
                                      ("1", False), ("", False)])
def test_main_switch_is_exact_on(val, want):
    env = {} if val is None else {CG.GUARD_ENV: val}
    assert CG.on(env) is want


def test_defaults_when_on():
    assert CG.settings({CG.GUARD_ENV: "ON"}) == {"mode": "BOTH", "retain": D("0"), "late_s": D("90")}


@pytest.mark.parametrize("val,want", [("SINGLE_LEG", "SINGLE_LEG"), ("LATE", "LATE"), ("BOTH", "BOTH"),
                                      ("both", None), ("", None), ("ALL", None)])
def test_mode_parsing(val, want):
    assert CG.mode({CG.MODE_ENV: val}) == want


@pytest.mark.parametrize("val,want", [("0", D("0")), ("0.5", D("0.5")), ("1", D("1")), ("1.01", None),
                                      ("-0.1", None), ("x", None), ("NaN", None), ("Infinity", None)])
def test_retain_parsing(val, want):
    assert CG.retain({CG.RETAIN_ENV: val}) == want


@pytest.mark.parametrize("val,want", [("0", D("0")), ("90", D("90")), ("300", D("300")), ("301", None),
                                      ("-1", None), ("abc", None), ("NaN", None)])
def test_late_parsing(val, want):
    assert CG.late_s({CG.LATE_ENV: val}) == want


# ------------------------------------------------------------------ verdicts
def test_harness_a_fourth_cycle_is_refused_by_single_leg_and_reported_separately():
    v = _v()
    assert v["detail"]["locked_worst"] == "0.050"
    assert v["detail"]["single_leg"]["would_refuse"] is True
    #: UP alone: 1.5+0.5 - (1.45+0.26) = +0.29 if UP; 1.5 - 1.71 = -0.21 if DOWN
    up = v["detail"]["single_leg"]["legs"][0]
    assert D(up["worst_if_alone"]) == D("-0.21")
    assert v["detail"]["late"]["would_refuse"] is False
    assert v["ok"] is False and v["reason"] == CG.REFUSE_SINGLE


def test_modes_select_which_part_refuses():
    early = D("200")
    late = D("60")
    assert _v(cfg=dict(CFG_BOTH, mode="LATE"), remaining_s=early)["ok"] is True
    assert _v(cfg=dict(CFG_BOTH, mode="LATE"), remaining_s=late)["reason"] == CG.REFUSE_LATE
    assert _v(cfg=dict(CFG_BOTH, mode="SINGLE_LEG"), remaining_s=early)["reason"] == CG.REFUSE_SINGLE
    assert _v(cfg=dict(CFG_BOTH, mode="BOTH"), remaining_s=early)["reason"] == CG.REFUSE_SINGLE
    #: both parts are evaluated and reported whatever the mode
    d = _v(cfg=dict(CFG_BOTH, mode="LATE"), remaining_s=late)["detail"]
    assert d["single_leg"]["would_refuse"] is True and d["late"]["would_refuse"] is True


def test_single_leg_passes_when_one_leg_alone_keeps_the_floor():
    #: large locked profit: 3 pairs at 0.80 total -> +0.60; a 0.10 x 0.50 leg cannot erase it
    qty = {"UP": D("3"), "DOWN": D("3")}
    cost = {"UP": D("1.20"), "DOWN": D("1.20")}
    legs = [("UP", D("0.10"), D("0.50"), D("0")), ("DOWN", D("0.10"), D("0.45"), D("0"))]
    v = _v(qty=qty, cost=cost, legs=legs, cfg=dict(CFG_BOTH, mode="SINGLE_LEG"))
    assert v["ok"] is True
    #: RETAIN 1: any leg that lowers the floor is refused
    v1 = _v(qty=qty, cost=cost, legs=legs, cfg=dict(CFG_BOTH, mode="SINGLE_LEG", retain=D("1")))
    assert v1["ok"] is False and v1["reason"] == CG.REFUSE_SINGLE


def test_no_locked_profit_never_refuses():
    qty = {"UP": D("0.5"), "DOWN": D("0.5")}
    cost = {"UP": D("0.26"), "DOWN": D("0.26")}             # pair cost 1.04: floor -0.02
    v = _v(qty=qty, cost=cost, remaining_s=D("5"))
    assert v["ok"] is True and v["detail"]["locked"] is False
    flat = {"UP": D("0"), "DOWN": D("0")}
    assert _v(qty=flat, cost=flat, remaining_s=D("5"))["ok"] is True


def test_outstanding_orders_count_in_the_locked_floor():
    #: a resting UP order that would take the floor below 0 if it filled: not locked
    pend = [("UP", D("0.50"), D("0.40"), D("0"))]
    v = _v(pending=pend, remaining_s=D("5"))
    assert D(v["detail"]["locked_worst"]) < 0 and v["ok"] is True


def test_late_threshold_is_strict_less_than():
    c = dict(CFG_BOTH, mode="LATE")
    assert _v(cfg=c, remaining_s=D("90"))["ok"] is True
    assert _v(cfg=c, remaining_s=D("89.99"))["ok"] is False
    assert _v(cfg=dict(c, late_s=D("0")), remaining_s=D("0"))["ok"] is True


@pytest.mark.parametrize("cfg", [dict(CFG_BOTH, mode=None), dict(CFG_BOTH, retain=None),
                                 dict(CFG_BOTH, late_s=None), {}])
def test_invalid_settings_fail_closed(cfg):
    v = _v(cfg=cfg)
    assert v["ok"] is False and v["reason"] == CG.REFUSE_CONFIG


@pytest.mark.parametrize("bad", [dict(qty={"UP": "x", "DOWN": "1"}), dict(cost={"UP": D("1")}),
                                 dict(legs=[("SIDEWAYS", D("1"), D("0.5"), D("0"))]),
                                 dict(pending=[("UP", None, D("0.5"), D("0"))]),
                                 dict(remaining_s="soon")])
def test_unreadable_state_fails_closed(bad):
    v = _v(**bad)
    assert v["ok"] is False and v["reason"] == CG.REFUSE_STATE


def test_unknown_remaining_time_refuses_in_late_mode_only():
    assert _v(cfg=dict(CFG_BOTH, mode="LATE"), remaining_s=None)["reason"] == CG.REFUSE_STATE
    qty = {"UP": D("3"), "DOWN": D("3")}
    cost = {"UP": D("1.20"), "DOWN": D("1.20")}
    legs = [("UP", D("0.10"), D("0.50"), D("0"))]
    assert _v(qty=qty, cost=cost, legs=legs, cfg=dict(CFG_BOTH, mode="SINGLE_LEG"), remaining_s=None)["ok"]


# ------------------------------------------------------------------ executor wiring
class _Ex:
    """Just enough of the executor for `_cycle_profit_guard`."""
    from src.l5_btc5m_execution import Btc5mExecutor as _X
    _cycle_profit_guard = _X._cycle_profit_guard


def _legs():
    from src import l5_btc5m_maker_hybrid as MH
    return [{"side": "UP", "price": D("0.52"), "qty": D("0.50"), "kind": MH.KIND_INIT},
            {"side": "DOWN", "price": D("0.42"), "qty": D("0.50"), "kind": MH.KIND_INIT}]


def test_executor_drops_both_init_legs_and_keeps_every_other_leg(monkeypatch):
    for k in CG.ALL_ENVS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(CG.GUARD_ENV, "ON")
    other = {"side": "DOWN", "price": D("0.40"), "qty": D("0.25"), "kind": "MH_RUNG"}
    st = {"qty": QTY, "cost": COST}
    ctr, tr = {"refused": []}, {}
    out = _Ex()._cycle_profit_guard(st, [], [], _legs() + [other], D("0"), D("200"), ctr, tr)
    assert out == [other]
    assert ctr["refused"] == [{"action": "INIT", "why": CG.REFUSE_SINGLE}]
    assert tr["why"] == "CYCLE_BLOCKED:" + CG.REFUSE_SINGLE
    assert tr["cycle_profit_guard"]["late"]["would_refuse"] is False


def test_executor_passes_when_not_late_in_late_mode(monkeypatch):
    monkeypatch.setenv(CG.GUARD_ENV, "ON")
    monkeypatch.setenv(CG.MODE_ENV, "LATE")
    monkeypatch.delenv(CG.LATE_ENV, raising=False)
    monkeypatch.delenv(CG.RETAIN_ENV, raising=False)
    legs = _legs()
    out = _Ex()._cycle_profit_guard({"qty": QTY, "cost": COST}, [], [], legs, D("0"), D("100"), {}, {})
    assert out == legs
    out = _Ex()._cycle_profit_guard({"qty": QTY, "cost": COST}, [], [], legs, D("0"), D("211"), {}, {})
    assert out == []


def test_executor_fails_closed_on_unreadable_state(monkeypatch):
    monkeypatch.setenv(CG.GUARD_ENV, "ON")
    for k in (CG.MODE_ENV, CG.LATE_ENV, CG.RETAIN_ENV):
        monkeypatch.delenv(k, raising=False)
    tr: dict = {}
    out = _Ex()._cycle_profit_guard({"qty": None, "cost": COST}, [], [], _legs(), D("0"), D("10"), {}, tr)
    assert out == [] and tr["cycle_profit_guard"]["reason"] == CG.REFUSE_STATE
    out = _Ex()._cycle_profit_guard({}, [], [], _legs(), D("0"), D("10"), {}, tr)
    assert out == [] and tr["cycle_profit_guard"]["reason"] == CG.REFUSE_STATE


def test_invalid_mode_fails_closed_in_the_executor(monkeypatch):
    monkeypatch.setenv(CG.GUARD_ENV, "ON")
    monkeypatch.setenv(CG.MODE_ENV, "SOMETIMES")
    out = _Ex()._cycle_profit_guard({"qty": QTY, "cost": COST}, [], [], _legs(), D("0"), D("10"), {}, {})
    assert out == []
