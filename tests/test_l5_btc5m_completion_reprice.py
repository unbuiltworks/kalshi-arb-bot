"""COMPLETION REPRICE (2026-12-13, Campaign 3 one-sided windows) on the REAL
executor (`_winwin_step` -> `_winwin_set_step`, real `WW.propose_set`,
`_place`, `_cancel`, durable ledger, shared reservation, restart). Only the
VENUE is a double. Offline; not venue evidence; a quoted price is not a fill."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_winwin_seed as WW
from src import l5_shared_reservation as RESV
from tests import test_l5_btc5m_execution as T5
from tests.test_l5_btc5m_execution import armed, clean_env, rig  # noqa: F401

M = T5.MARKET
UP, DN = WW.UP, WW.DOWN
TWO = json.dumps({"phased": 2, "two_sided_open": True})
CFG = dict(WW.DEFAULTS, phased=D("2"), two_sided_open=D("1"))


@pytest.fixture
def ww(monkeypatch, armed):                                  # noqa: F811
    monkeypatch.setenv(WW.ENV, "ON")
    monkeypatch.setenv(WW.PARAMS_ENV, TWO)


def step(rig, bid, ask, t):                                  # noqa: F811
    report = {"placed": [], "refused": [], "cancelled": [], "fills": [],
              "exposure": {}}
    ex = rig.ex
    report["fills"].extend(ex.poll()["fills"])
    ex._save_or_halt()
    ex.sync_reservation()
    ex._step_book = {"bid": bid, "ask": ask, "age_s": 0.1}
    ex._winwin_step(M, rig.now, t, report)
    ex._save_or_halt()
    ex.sync_reservation()
    rig.tick(2)
    return report, report["winwin"]


def held(lane=X.STRATEGY):
    agg = RESV.aggregate()
    assert agg["ok"], agg
    return D(agg["by_lane"].get(lane, "0"))


def opened_and_down_filled(rig, qty=None):                   # noqa: F811
    """t=30: the set UP 0.26 / DN 0.64 rests; DN (v2) then fills."""
    rep, tr = step(rig, "0.30", "0.32", 30.0)
    assert [(s["side"], D(s["price"])) for s in rig.venue.sent] == [
        (UP, D("0.26")), (DN, D("0.64"))], tr
    rig.venue.fill("v2", qty)
    return rep, tr


def test_stale_partner_cancel_confirm_then_reprice(rig, ww):  # noqa: F811
    opened_and_down_filled(rig)
    # t=60: T = 0.9229, lim UP = 0.28 <= bid 0.30. Old code KEPT 0.26.
    rep, tr = step(rig, "0.30", "0.32", 60.0)
    cr = tr["completion_reprice"]
    assert cr["old_px"] == "0.26" and cr["new_px"] == "0.28"
    assert cr["reason"] == "BETTER_ADMISSIBLE_MAKER"
    assert cr["cancel_state"] == "CONFIRMED_TERMINAL"
    assert rig.venue.cancelled_ids() == ["v1"] and len(rig.venue.sent) == 2
    rep, tr = step(rig, "0.30", "0.32", 62.0)
    s = rig.venue.sent[-1]
    assert (s["side"], D(s["price"]), D(s["qty"])) == (UP, D("0.28"), D("0.5"))
    assert s["post_only"] is True and len(rig.venue.sent) == 3
    # the completed pair stays inside the pair target
    assert D("0.28") + D("0.64") <= D("1") - WW.pair_margin(D("62"), CFG)


def test_uncertain_cancel_no_replacement_reservation_held(
        rig, ww):                                            # noqa: F811
    opened_and_down_filled(rig)
    rig.venue.lag["v1"] = 10                    # cancel not yet terminal
    rep, tr = step(rig, "0.30", "0.32", 60.0)
    assert tr["completion_reprice"]["cancel_state"] == "PENDING_HOLD_RESERVATION"
    h = held()
    assert h >= D("0.5") * D("0.26") + D("0.5") * D("0.64")
    rep, tr = step(rig, "0.30", "0.32", 62.0)
    assert len(rig.venue.sent) == 2 and rep["placed"] == []
    assert tr["completion_reprice"]["cancel_state"] == "PENDING_HOLD_RESERVATION"
    assert held() == h


def test_late_fill_of_old_partner_during_cancel_no_duplicate(
        rig, ww):                                            # noqa: F811
    opened_and_down_filled(rig)
    rig.venue.fill_on_cancel.add("v1")          # the fill beats the cancel
    step(rig, "0.30", "0.32", 60.0)
    for t in (62.0, 64.0, 66.0):
        rep, tr = step(rig, "0.30", "0.32", t)
        #: pair complete: no completion order is sent for the old gap (a
        #: post-pair ACCUM_2S set is the existing, separate policy)
        assert "COMPLEMENT" not in (tr.get("placed_kinds") or [])
        assert "completion_reprice" not in tr
        if t == 62.0:
            inv = rig.ex.inventory(M)
            assert inv[UP]["qty"] == D("0.5") and inv[DN]["qty"] == D("0.5")


def test_restart_between_cancel_and_replace(rig, ww):        # noqa: F811
    opened_and_down_filled(rig)
    rig.venue.lag["v1"] = 1
    step(rig, "0.30", "0.32", 60.0)
    rig.restart()
    for t in (62.0, 64.0, 66.0):
        step(rig, "0.30", "0.32", t)
    ups = [s for s in rig.venue.sent if s["side"] == UP]
    assert [D(s["price"]) for s in ups] == [D("0.26"), D("0.28")]
    live_up = [r for r in rig.ex.live_orders().values() if r["side"] == UP]
    assert len(live_up) == 1


def test_partial_first_leg_completes_filled_qty_only(rig, ww):  # noqa: F811
    opened_and_down_filled(rig, "0.2")
    for t in (60.0, 62.0, 64.0, 66.0):
        step(rig, "0.30", "0.32", t)
    ups = [s for s in rig.venue.sent if s["side"] == UP]
    assert D(ups[-1]["price"]) == D("0.28") and D(ups[-1]["qty"]) == D("0.2")
    live_up = [r for r in rig.ex.live_orders().values() if r["side"] == UP]
    assert len(live_up) <= 1


def test_cross_step_refusal_places_nothing_then_retries(
        rig, ww):                                            # noqa: F811
    opened_and_down_filled(rig)
    step(rig, "0.30", "0.32", 60.0)                 # v1 cancelled
    assert RESV.reserve(lane="OTHER", key="o", usd="9.60", now=rig.now)["ok"]
    rep, tr = step(rig, "0.30", "0.32", 62.0)
    assert len(rig.venue.sent) == 2 and rep["placed"] == [], (rep, tr)
    assert not any(r["side"] == UP for r in rig.ex.live_orders().values())


def test_never_crosses_and_never_exceeds_target():
    q = {UP: D("0"), DN: D("0.5")}
    c = {UP: D("0"), DN: D("0.32")}
    for bid, ask in (("0.20", "0.21"), ("0.27", "0.28"), ("0.50", "0.52"),
                     ("0.10", "0.90")):
        for t in (10, 60, 150, 200):
            out, tr = WW.propose_set(qty=q, cost=c, pending=[], fills=[],
                                     book={"bid": bid, "ask": ask}, cfg=CFG,
                                     t_in_window_s=t, own=[(UP, "0.5", "0.15")])
            T = D(1) - WW.pair_margin(D(t), CFG)
            for o in out:
                assert o["side"] == UP and o["price"] <= D(bid) < D(ask)
                assert o["price"] + D("0.64") <= T
            assert "completion_reprice" in tr


def test_profitable_standalone_completion_is_admissible():
    q = {UP: D("0"), DN: D("0.5")}
    c = {UP: D("0"), DN: D("0.30")}
    out, tr = WW.propose_set(qty=q, cost=c, pending=[], fills=[],
                             book={"bid": "0.25", "ask": "0.27"}, cfg=CFG,
                             t_in_window_s=60, own=[])
    assert [(o["side"], o["price"], o["qty"], o["kind"]) for o in out] == [
        (UP, D("0.25"), D("0.5"), "COMPLEMENT")]
    assert tr["completion_reprice"]["reason"] == "PARTNER_ABSENT"


def test_trace_reaches_emitted_step_record(tmp_path, monkeypatch, capsys):
    from tests.test_l5_btc5m_ac_steplog import printed, run_session
    ww_tr = {"set_legs": [{"side": UP, "kind": "OPEN_2S",
                           "outcome": "rollback_pending",
                           "client_order_id": "c1"}],
             "set_precheck": {"ok": False, "why": "SHARED_RESERVATION",
                              "cap_usd": D("0.40")},
             "rollback": ["c1"],
             "completion_reprice": {"side": UP, "old_px": "0.26",
                                    "new_px": "0.28",
                                    "reason": "BETTER_ADMISSIBLE_MAKER",
                                    "cancel_state": "CONFIRMED_TERMINAL"}}

    def inject(rep):
        return dict(rep, winwin=ww_tr) if isinstance(rep, dict) else rep
    run_session(tmp_path, monkeypatch, inject=inject)
    steps = printed(capsys, "L5_BTC5M_STEP")
    assert steps
    for s in steps:
        w = s["winwin_set"]
        assert w["set_legs"][0]["outcome"] == "rollback_pending"
        assert w["set_precheck"]["cap_usd"] == "0.40"
        assert w["rollback"] == ["c1"] and w["rollback_pending"] == ["c1"]
        assert w["completion_reprice"]["new_px"] == "0.28"
        assert w["completion_reprice"]["cancel_state"] == "CONFIRMED_TERMINAL"


def test_absent_without_set_trace():
    assert RUN.winwin_set_step_fields({}) == {}
    assert RUN.winwin_set_step_fields({"winwin": {"why": "X"}}) == {}
