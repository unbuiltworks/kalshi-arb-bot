"""Arm B: adaptive completion repricing (default off)."""
import dataclasses
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_adaptive_completion as AC
from src import l5_btc5m_controller as C

FIX = os.path.join(os.path.dirname(__file__),
                   "fixtures_btc5m_adaptive_completion_steps.json")
STRADDLE_RES = {"action": C.HOLD_OR_SKIP, "why": "STRADDLE_RESTING",
                "orders": [], "evaluation": {"pair_completion": {}}}


def LIVE(**kw):
    base = dict(entry_mode=C.STRADDLE, straddle_price=D("0.08"),
                clip_usd=D("0.05"), hedge_enabled=False, reserve_mode="NONE",
                max_exposure_usd=D("2.00"), straddle_book_relative=True,
                straddle_fill_model_measured=True,
                straddle_pair_ceiling=D("0.99"),
                straddle_max_completed_pair_cost=D("0.96"),
                straddle_repeat_enabled=True,
                straddle_max_side_usd=D("0.30"),
                straddle_max_unmatched_usd=D("0.40"),
                straddle_requote_ticks=2,
                straddle_max_window_loss_usd=D("0.50"),
                straddle_leg_max_age_s=240.0,
                straddle_ev_waiver=C.EV_WAIVER_TOKEN)
    base.update(kw)
    return C.Params(**base)


def P(**kw):
    base = dict(adaptive_completion=True, straddle_max_window_loss_usd=D("0.50"),
                max_exposure_usd=D("2.00"))
    base.update(kw)
    return dataclasses.replace(C.Params(), **base)


def run(inv, rest, bid, ask, p, t=60, res=None, room="2.00", **kw):
    return AC.apply(dict(res or STRADDLE_RES), book={"bid": bid, "ask": ask,
                    "age_s": 0.1, "bid_shares": "20", "ask_shares": "20"},
                    t_in_window_s=t, inventory=inv, resting=rest, p_up=p,
                    loss_room_usd=room, params=P(**kw))


DOWN_HELD = {"UP": {"qty": "0", "cost": "0"},
             "DOWN": {"qty": "0.08", "cost": "0.0448"}}
CORE_LEG = {"id": "c1", "side": "UP", "price": "0.40", "qty": "0.08",
            "age_s": 30, "reason": "STRADDLE_LEG"}


def test_flag_off_returns_same_object():
    res = dict(STRADDLE_RES)
    out = AC.apply(res, book={}, t_in_window_s=1, inventory={}, resting=[],
                   p_up=0.5, loss_room_usd=1, params=C.Params())
    assert out is res


def test_flag_off_identical_decisions_on_recorded_steps(monkeypatch):
    monkeypatch.setenv("L5_BTC5M_CONTROLLER", "ON")
    steps = json.load(open(FIX))
    assert len(steps) >= 20
    seen = set()
    for s in steps:
        kw = dict(book=s["book"], t_in_window_s=s["t"],
                  inventory=s["inventory"], resting=s["resting"],
                  p_up=s["p_up"], loss_room_usd="2.00")
        a = C.decide(params=LIVE(), **kw)
        b = C.decide(params=LIVE(adaptive_completion=False), **kw)
        assert json.dumps(a, default=str, sort_keys=True) == \
            json.dumps(b, default=str, sort_keys=True)
        on = C.decide(params=LIVE(adaptive_completion=True), **kw)
        assert a["action"] != C.DISABLED
        tr = on.get("adaptive_completion")
        if tr is not None:
            assert not str(tr.get("why", "")).startswith("AC_ERROR"), tr
            seen.add(tr["action"])
    assert seen  # arm B evaluated at least once


def test_reprice_chosen_when_ev_better():
    # UP (light side) favoured at p_up .80, book UP .70/.72: joining beats
    # a 0.40 bid that will never fill. Core leg is cancelled first.
    out = run(DOWN_HELD, [CORE_LEG], "0.70", "0.72", 0.80,
              ac_loss_budget_usd=D("0.05"))
    tr = out["adaptive_completion"]
    assert tr["action"] == "CANCEL_TO_REPRICE", tr
    assert {"op": "CANCEL", "id": "c1"} in out["orders"]
    assert not [o for o in out["orders"] if o["op"] == "PLACE"]
    # next step, cancel reconciled: place post-only at the bid for U
    out = run(DOWN_HELD, [], "0.70", "0.72", 0.80)
    pl = [o for o in out["orders"] if o["op"] == "PLACE"]
    assert len(pl) == 1 and pl[0]["side"] == "UP" and pl[0]["post_only"]
    assert pl[0]["price"] == D("0.70") and pl[0]["qty"] == D("0.08")
    assert pl[0]["reason"] == AC.AC_REASON
    assert out["action"] == C.OPEN_FAVORITE


def test_hold_when_unmatched_side_favoured():
    out = run(DOWN_HELD, [CORE_LEG], "0.45", "0.47", 0.30)
    assert out["adaptive_completion"]["action"] == "HOLD"
    assert out["orders"] == []


def test_never_crosses():
    for bid, ask in (("0.50", "0.51"), ("0.10", "0.12"), ("0.70", "0.72")):
        out = run(DOWN_HELD, [], bid, ask, 0.95, ac_loss_budget_usd=D("0.50"))
        for o in out["orders"]:
            if o["op"] == "PLACE":
                assert o["price"] <= D(bid) < D(ask) and o["post_only"]
    # DOWN light side: its bid is 1 - UP ask
    up_held = {"UP": {"qty": "0.10", "cost": "0.03"}, "DOWN": {"qty": "0", "cost": "0"}}
    out = run(up_held, [], "0.30", "0.32", 0.05)
    pl = [o for o in out["orders"] if o["op"] == "PLACE"]
    assert pl and pl[0]["side"] == "DOWN" and pl[0]["price"] <= D("0.68")


def test_budget_refuses_large_completion_loss():
    # completing at .70 locks 0.08 - .0448 - .056 = -0.0208
    out = run(DOWN_HELD, [], "0.70", "0.72", 0.80, ac_loss_budget_usd=D("0.01"))
    assert out["adaptive_completion"]["action"] == "HOLD"
    assert all(c["refused"] == "COMPLETION_LOSS_BUDGET"
               for c in out["adaptive_completion"]["candidates"])


def test_respects_campaign_loss_room_and_exposure():
    out = run(DOWN_HELD, [], "0.70", "0.72", 0.80, room="0.00")
    assert out["adaptive_completion"]["action"] == "HOLD"
    out = run(DOWN_HELD, [], "0.70", "0.72", 0.80, max_exposure_usd=D("0.05"))
    assert out["adaptive_completion"]["action"] == "HOLD"


def test_dwell_and_queue_kept():
    young = dict(CORE_LEG, age_s=5)
    out = run(DOWN_HELD, [young], "0.70", "0.72", 0.80)
    assert out["adaptive_completion"]["why"] == "DWELL"
    ours = {"id": "a1", "side": "UP", "price": "0.69", "qty": "0.08",
            "age_s": 40, "reason": AC.AC_REASON}
    core_place = C._place("UP", D("0.40"), D("0.08"), "STRADDLE_LEG")
    res = dict(STRADDLE_RES, orders=[core_place])
    out = run(DOWN_HELD, [ours], "0.70", "0.72", 0.80, res=res)
    assert out["adaptive_completion"]["action"] == "KEEP"
    assert out["orders"] == []          # core's duplicate completion stripped


def test_restart_safe_and_overcompletion_guard():
    # after a restart only resting rows exist: ours bigger than unmatched
    ours = {"id": "a1", "side": "UP", "price": "0.69", "qty": "0.20",
            "age_s": 1, "reason": AC.AC_REASON}
    out = run(DOWN_HELD, [ours], "0.70", "0.72", 0.80)
    assert {"op": "CANCEL", "id": "a1"} in out["orders"]
    # balanced inventory: ours is withdrawn
    bal = {"UP": {"qty": "0.08", "cost": "0.03"}, "DOWN": {"qty": "0.08", "cost": "0.0448"}}
    out = run(bal, [dict(ours, qty="0.08")], "0.70", "0.72", 0.80)
    assert {"op": "CANCEL", "id": "a1"} in out["orders"]
    # a cancel-pending core leg can still fill: never place beside it
    pend = dict(CORE_LEG, cancel_pending=True)
    out = run(DOWN_HELD, [pend], "0.70", "0.72", 0.80)
    assert not [o for o in out["orders"] if o["op"] == "PLACE"]


def test_non_straddle_steps_untouched():
    res = {"action": C.HOLD_OR_SKIP, "why": "BOOK_STALE", "orders": [],
           "evaluation": {}}
    out = run(DOWN_HELD, [], "0.70", "0.72", 0.80, res=res)
    assert out["orders"] == [] and out["adaptive_completion"]["why"] == "NOT_STRADDLE_STEP"


def test_executor_arm_assignment(monkeypatch):
    from src import l5_btc5m_execution as X
    monkeypatch.delenv(X.ADAPTIVE_COMPLETION_ENV, raising=False)
    assert X.adaptive_completion_arm("cpc-btc-updown-5m-2026-12-10-2335z")["on"] is False
    monkeypatch.setenv(X.ADAPTIVE_COMPLETION_ENV, "ALTERNATE")
    a = X.adaptive_completion_arm("cpc-btc-updown-5m-2026-12-10-2335z")
    b = X.adaptive_completion_arm("cpc-btc-updown-5m-2026-12-10-2340z")
    assert {a["arm"], b["arm"]} == {"A", "B"}
    monkeypatch.setenv(X.AC_LOSS_BUDGET_ENV, "0.75")
    assert X.adaptive_completion_arm("cpc-btc-updown-5m-2026-12-10-2335z")["on"] is False
    assert X.STRATEGY_BY_REASON[AC.AC_REASON] == "STRADDLE"


def test_arming_package_carries_arm_b_and_requires_budget():
    import importlib.util
    import pathlib
    p = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "l5_btc5m_arming_package.py"
    spec = importlib.util.spec_from_file_location("pkg_ac", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    with pytest.raises(SystemExit):
        m.build(m._parse_t("2099-01-01T00:00Z"), "x", "<D>",
                m._parse_t("2098-12-31T23:40Z"), adaptive_completion="ON")
