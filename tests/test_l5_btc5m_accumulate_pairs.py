"""ACCUMULATE PAIRS: a bounded prospective-pair first leg from a held lock
(DEFAULT OFF).

WHY (one live window, cpc-btc-updown-5m-2026-12-08-1410z, release
5f547e46). The lane locked UP 0.09 @0.53 + DOWN 0.09 @0.42 (+0.0045 on
both outcomes) 21 s into the window and then held: every later step was
PAYOFF_NO_QUANTITY with trajectory TRAJECTORY_NO_ROOM_ABOVE_FLOOR. From a
balanced lock ANY single buy lowers the other outcome, so a second pair
can never start while the floor a leg must hold is the lock itself.

`straddle_accumulate_pairs_dip_usd` lets ONE maker leg take the worst
outcome at most that many dollars below the held lock, only when the
completing leg at <= the trajectory pair cap is within
`straddle_accumulate_pairs_reach_ticks` of the partner's live bid, never
sized above the base clip, with the allowance clamped to the existing
unmatched and window-loss caps. Nothing here is a proven accumulation
rule: the completing fill is NOT guaranteed, and the earlier trajectory
dip (the same idea without the reach / clip bounds) broke held locks in
live windows (see tests/test_l5_btc5m_trajectory_lock_preserve.py).

These tests pin: OFF is byte-identical to the parent commit (golden
digests computed AT 5f547e46 before the change); the owner's
10/10 -> 12/10 -> 12/12 example, scaled by 1/100; the interim bound; the
clamp to existing caps; the clip bound; reachability; env parsing.
"""
from __future__ import annotations

import hashlib
import json
import random
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as P
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X

from tests.test_l5_btc5m_execution import (          # noqa: E402
    MARKET, armed, clean_env,                        # noqa: F401
)
from tests.test_l5_btc5m_continuous_participation import Rig6  # noqa: E402
from tests.test_l5_btc5m_bonereaper_mode import (    # noqa: E402
    potential_worst, realized_worst,
)
from tests.test_l5_btc5m_probe_completion_e2e import (  # noqa: E402
    PRODUCTION, RATES, WINDOW_CAP, campaign, halt,
)

DIP = D("0.02")
KW = dict(partner_room=D("0.25"), pair_room=D("0.50"))
ACC_FIELDS = ("straddle_accumulate_pairs_dip_usd",
              "straddle_accumulate_pairs_reach_ticks")
#: the owner's example / 100: 0.10 UP + 0.10 DOWN for $0.095 -> +0.005
OWNER = {C.UP: (D("0.10"), D("0.0500")), C.DOWN: (D("0.10"), D("0.0450"))}
#: the live 1410z lock: +0.0045 on both outcomes
LIVE = {C.UP: (D("0.09"), D("0.0477")), C.DOWN: (D("0.09"), D("0.0378"))}
FLAT = {C.UP: (D("0"), D("0")), C.DOWN: (D("0"), D("0"))}

#: production-shaped limits (the campaign's own; nothing here raises one)
LIMITS = dict(clip_usd=D("0.05"), straddle_max_side_usd=D("0.30"),
              straddle_max_unmatched_usd=D("0.10"),
              straddle_max_window_loss_usd=D("0.20"))


def PRM(acc="0", preserve=True, dip=DIP, **over):
    kw = dict(LIMITS, straddle_trajectory_dip_usd=dip,
              straddle_trajectory_lock_preserve=preserve)
    if hasattr(C.Params(), ACC_FIELDS[0]):
        kw[ACC_FIELDS[0]] = D(acc)
    kw.update(over)
    return C.Params(**kw)


def _w(inv, extra=()):
    return min(C._ww_outcomes(inv, list(extra)))


# ============ 0. OFF IS BYTE-IDENTICAL TO THE PARENT COMMIT

def _h(rows):
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def _decide_profile(preserve, dip):
    return dict(entry_mode=C.STRADDLE, straddle_price=D("0.08"),
                hedge_enabled=False, reserve_mode="NONE",
                max_exposure_usd=D("0.60"), straddle_repeat_enabled=True,
                straddle_book_relative=True, straddle_pair_ceiling=D("0.99"),
                straddle_fill_model_measured=True,
                straddle_requote_ticks=2,
                straddle_max_completed_pair_cost=D("0.96"),
                straddle_completion_pair_cost=D("0.96"),
                straddle_payoff_sizing=True, straddle_unified_sizing=True,
                straddle_stop_adding_below_cost=True,
                straddle_ev_waiver=C.EV_WAIVER_TOKEN,
                straddle_trajectory_dip_usd=dip,
                straddle_trajectory_lock_preserve=preserve, **LIMITS)


def _decide_corpus(n=300, seed=11):
    rnd = random.Random(seed)
    out = []
    for _ in range(n):
        bid = D(rnd.randint(8, 90)) / 100
        ask = bid + D(rnd.choice([1, 1, 2, 3])) / 100
        uq = D(rnd.choice([0, 9, 9, 9, 10, 18])) / 100
        dq = D(rnd.choice([0, 9, 9, 9, 10, 18])) / 100
        up_px = D(rnd.randint(30, 60)) / 100
        inv = {C.UP: {"qty": str(uq), "cost": str(uq * up_px)},
               C.DOWN: {"qty": str(dq),
                        "cost": str(dq * (D("0.95") - up_px))}}
        rest = []
        if rnd.random() < 0.3:
            rest.append({"id": "r1", "side": rnd.choice([C.UP, C.DOWN]),
                         "price": str(D(rnd.randint(20, 60)) / 100),
                         "qty": "0.09", "age_s": 3.0,
                         "reason": "STRADDLE_LEG"})
        prm = C.Params(**_decide_profile(rnd.random() < 0.6,
                                         rnd.choice([D("0"), DIP, DIP])))
        out.append(dict(book={"bid": str(bid), "ask": str(ask), "age_s": 0.1},
                        t_in_window_s=float(rnd.randint(5, 290)),
                        inventory=inv, resting=rest, params=prm,
                        p_up=str(D(rnd.randint(20, 80)) / 100),
                        p_source="MODEL"))
    return out


def golden_digests():
    """sha256 of every sizing answer over deterministic grids, flag OFF."""
    invs = [OWNER, LIVE, FLAT,
            {C.UP: (D("0.12"), D("0.0590")), C.DOWN: (D("0.10"), D("0.0450"))},
            {C.UP: (D("0.08"), D("0.0288")), C.DOWN: (D("0.08"), D("0.0480"))}]
    rests = [[], [{"side": C.UP, "price": D("0.30"), "qty": D("0.03")}]]
    fl, tq, pq = [], [], []
    for preserve in (False, True):
        for dip in (D("0"), DIP, D("0.05")):
            p = PRM(preserve=preserve, dip=dip)
            for inv in invs:
                for rest in rests:
                    fl.append(repr(C.trajectory_floor(inv, rest, p)))
                    for side in (C.UP, C.DOWN):
                        for c in range(5, 95, 6):
                            px = D(c) / 100
                            partner = D("0.99") - px
                            tq.append(repr(sorted(C.trajectory_quantity(
                                inv, side, px, D("0"), partner, rest,
                                D("0.5"), D("0.01"), p, **KW).items())))
                            pq.append(repr(sorted(C.payoff_quantity(
                                side, px, inv, px, px + D("0.01"), p,
                                D("0.5"), resting=rest,
                                partner_price=partner, **KW).items())))
    dc = []
    for kw in _decide_corpus():
        r = C.decide(**kw)
        dc.append(json.dumps({k: r.get(k) for k in ("action", "why", "orders")},
                             sort_keys=True, default=str))
    return {"trajectory_floor": _h(fl), "trajectory_quantity": _h(tq),
            "payoff_quantity": _h(pq), "decide": _h(dc),
            "n": "%d/%d/%d/%d" % (len(fl), len(tq), len(pq), len(dc))}


#: computed at the parent commit 5f547e46 (before this change), by running
#: `golden_digests()` on that tree
PARENT_GOLDEN = {
    "trajectory_floor": "ec218c73c6a53e36b320b3d622e5e6e4a68e8fd81bd969789c1b46724681bcf5",
    "trajectory_quantity": "03cb782f8fbbbd79b021c3e91090a5fd9d5720344d79559b9e82dd3dd8a86400",
    "payoff_quantity": "74d5a4a1117d0fe63fda5ef73eec37a29a365071c40c28f3c2cb4ca53ae9b565",
    "decide": "922946c1abadf8024c5e1c426637dd2921a4d824e4ef6dab463e84744c78e327",
    "n": "60/1800/1800/300",
}


@pytest.fixture
def controller_on(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.delenv(C.WINWIN_ENV, raising=False)


def test_flag_off_is_byte_identical_to_the_parent_commit(controller_on):
    assert golden_digests() == PARENT_GOLDEN


def test_the_decide_corpus_actually_places_and_holds(controller_on):
    acts = [C.decide(**kw) for kw in _decide_corpus()]
    assert sum(1 for r in acts
               if any(o["op"] == "PLACE" for o in r["orders"])) > 20
    assert sum(1 for r in acts if not r["orders"]) > 20


def test_default_is_off_and_zero_is_the_parent_behaviour():
    assert C.Params().straddle_accumulate_pairs_dip_usd == D("0")
    assert C.accumulate_pairs_allowance(C.Params()) == D("0")
    assert C.accumulate_pairs_allowance(PRM()) == D("0")
    #: an object WITHOUT the fields (the parent's Params) reads as off
    class Old:
        straddle_trajectory_dip_usd = DIP
        straddle_trajectory_lock_preserve = True
        straddle_trajectory_lock_min_usd = D("0")
    assert C.accumulate_pairs_allowance(Old()) == D("0")
    assert C.trajectory_floor(LIVE, [], Old()) == _w(LIVE)


# ============ 1. THE LIVE 1410z STATE: OFF HOLDS, ON SIZES ONE BOUNDED LEG

def test_live_1410z_lock_is_terminal_off_and_reproduces_the_logged_reason():
    for side, px, partner in ((C.UP, D("0.59"), D("0.40")),
                              (C.DOWN, D("0.40"), D("0.59"))):
        r = C.payoff_quantity(side, px, LIVE, D("0.59"), D("0.60"), PRM(),
                              D("0.4"), partner_price=partner, **KW)
        assert r["qty"] is None
        assert r["why"] == "HOLD:negative_edge_not_a_hedge"
        assert r["trajectory_why"] == "TRAJECTORY_NO_ROOM_ABOVE_FLOOR"


def test_live_1410z_lock_on_sizes_a_clip_bounded_leg():
    p = PRM("0.06")
    r = C.payoff_quantity(C.UP, D("0.59"), LIVE, D("0.59"), D("0.60"), p,
                          D("0.4"), partner_price=D("0.40"), **KW)
    assert r["why"] == "TRAJECTORY_ADD"
    #: clip $0.05 on the dearer leg (0.59) -> 0.08, NOT the 0.10 the
    #: allowance alone would size (0.06 / 0.59)
    assert r["qty"] == D("0.08")
    assert r["accumulate_pairs"]["allowance_usd"] == "0.06"
    assert D(r["pair_cost"]) <= D("0.96")
    assert _w(LIVE, [(C.UP, D("0.59"), r["qty"])]) >= _w(LIVE) - D("0.06")
    pu, pd = (D(v) for v in r["if_paired"])
    assert pu > _w(LIVE) and pd > _w(LIVE)


# ============ 2. THE OWNER'S EXAMPLE, SCALED 1/100

def test_owner_example_10_10_then_12_10_then_12_12():
    assert _w(OWNER) == D("0.0050")                       # +0.50 / 100
    off, on = PRM(), PRM("0.01")
    kw = dict(partner_price=D("0.50"), **KW)
    #: OFF: the first leg of the second pair is refused
    r0 = C.payoff_quantity(C.UP, D("0.45"), OWNER, D("0.45"), D("0.50"),
                           off, D("0.02"), **kw)
    assert r0["qty"] is None
    #: ON: +0.02 UP @0.45
    r1 = C.payoff_quantity(C.UP, D("0.45"), OWNER, D("0.45"), D("0.50"),
                           on, D("0.02"), **kw)
    assert r1["why"] == "TRAJECTORY_ADD" and r1["qty"] == D("0.02")
    mid = {C.UP: (D("0.12"), D("0.0590")), C.DOWN: OWNER[C.DOWN]}
    assert _w(mid) == D("-0.0040")                        # -0.40 / 100
    #: THE THIRD FILL IS NOT GUARANTEED: while it is missing the position
    #: sits at the interim floor, and no further dip is sized on EITHER
    #: side that would lower it (one dip per cycle)
    r2 = C.payoff_quantity(C.UP, D("0.45"), mid, D("0.45"), D("0.50"), on,
                           D("0.02"), **kw)
    assert r2["qty"] is None
    #: the completing leg: +0.02 DOWN @0.50 (sized by the EXISTING WIN_WIN
    #: completion path, untouched by the flag)
    r3 = C.payoff_quantity(C.DOWN, D("0.50"), mid, D("0.45"), D("0.50"), on,
                           D("0.02"), partner_price=D("0.45"), **KW)
    assert r3["why"] == "WIN_WIN" and r3["qty"] == D("0.02")
    end = {C.UP: mid[C.UP], C.DOWN: (D("0.12"), D("0.0550"))}
    assert _w(end) == D("0.0060")                         # +0.60 / 100
    #: and the completion is sized the same with the flag OFF
    r3_off = C.payoff_quantity(C.DOWN, D("0.50"), mid, D("0.45"), D("0.50"),
                               off, D("0.02"), partner_price=D("0.45"), **KW)
    assert r3_off == r3


def test_owner_example_needs_the_allowance_to_cover_the_interim_drop():
    #: the drop is 0.02 x 0.45 = 0.009; an allowance of 0.008 sizes less
    r = C.payoff_quantity(C.UP, D("0.45"), OWNER, D("0.45"), D("0.50"),
                          PRM("0.008"), D("0.02"), partner_price=D("0.50"),
                          **KW)
    assert r["qty"] == D("0.01")


# ============ 3. THE BOUNDS

@pytest.mark.parametrize("acc", ["0.01", "0.03", "0.06", "0.10"])
def test_interim_worst_never_below_lock_minus_allowance(acc):
    p = PRM(acc)
    a = C.accumulate_pairs_allowance(p)
    for inv in (OWNER, LIVE):
        for side in (C.UP, C.DOWN):
            for c in range(10, 90, 3):
                px = D(c) / 100
                partner = D("0.99") - px
                r = C.trajectory_quantity(inv, side, px, D("0"), partner, [],
                                          D("0.5"), D("0.01"), p, **KW)
                if r["qty"] is None:
                    continue
                assert _w(inv, [(side, px, r["qty"])]) >= _w(inv) - a
                #: never above the base clip, on the dearer leg
                assert r["qty"] * max(px, partner) <= p.clip_usd
                assert r["qty"] * px <= p.straddle_max_unmatched_usd


def test_allowance_is_clamped_to_the_existing_caps_and_needs_both():
    assert C.accumulate_pairs_allowance(PRM("0.10")) == D("0.10")
    assert C.accumulate_pairs_allowance(
        PRM("0.10", straddle_max_unmatched_usd=D("0.04"))) == D("0.04")
    assert C.accumulate_pairs_allowance(
        PRM("0.10", straddle_max_window_loss_usd=D("0.03"))) == D("0.03")
    #: a missing cap is not "no cap": the mode is off
    assert C.accumulate_pairs_allowance(
        PRM("0.10", straddle_max_unmatched_usd=D("0"))) == D("0")
    assert C.accumulate_pairs_allowance(
        PRM("0.10", straddle_max_window_loss_usd=D("0"))) == D("0")
    #: above the hard ceiling, negative or unreadable: off
    for bad in ("0.11", "-0.01", "NaN"):
        assert C.accumulate_pairs_allowance(PRM(bad)) == D("0")


def test_completion_must_be_reachable_from_the_current_book():
    #: UP at 0.59, partner's live bid 0.40: the capped completion (0.37)
    #: is 3 ticks behind it -> reachable at the default of 3, not at 2
    kw = dict(partner_price=D("0.40"), **KW)
    ok = C.payoff_quantity(C.UP, D("0.59"), LIVE, D("0.59"), D("0.60"),
                           PRM("0.06"), D("0.4"), **kw)
    assert ok["why"] == "TRAJECTORY_ADD"
    no = C.payoff_quantity(
        C.UP, D("0.59"), LIVE, D("0.59"), D("0.60"),
        PRM("0.06", straddle_accumulate_pairs_reach_ticks=2), D("0.4"), **kw)
    assert no["qty"] is None
    assert no["trajectory_why"] == "ACCUMULATE_COMPLETION_NOT_REACHABLE"
    #: an unpriced partner is never assumed
    un = C.payoff_quantity(C.UP, D("0.59"), LIVE, D("0.59"), D("0.60"),
                           PRM("0.06"), D("0.4"), partner_price=None, **KW)
    assert un["qty"] is None
    assert un["trajectory_why"] == "ACCUMULATE_PARTNER_UNPRICED"


def test_flat_and_below_zero_states_are_untouched_by_the_flag():
    under = {C.UP: (D("0.12"), D("0.0590")), C.DOWN: (D("0.10"), D("0.0450"))}
    for inv in (FLAT, under):
        for preserve in (False, True):
            for dip in (D("0"), DIP):
                a = PRM(preserve=preserve, dip=dip)
                b = PRM("0.06", preserve=preserve, dip=dip)
                assert (C.trajectory_floor(inv, [], a)
                        == C.trajectory_floor(inv, [], b))
                for side, px, partner in ((C.UP, D("0.45"), D("0.50")),
                                          (C.DOWN, D("0.50"), D("0.45"))):
                    assert C.payoff_quantity(
                        side, px, inv, D("0.45"), D("0.50"), a, D("0.5"),
                        partner_price=partner, **KW) == C.payoff_quantity(
                        side, px, inv, D("0.45"), D("0.50"), b, D("0.5"),
                        partner_price=partner, **KW)


def test_a_resting_leg_already_spends_the_allowance():
    """Every fill state of what already rests is judged: a second
    same-side leg cannot spend the allowance twice."""
    p = PRM("0.06")
    rest = [{"side": C.UP, "price": D("0.59"), "qty": D("0.08")}]
    r = C.trajectory_quantity(LIVE, C.UP, D("0.59"), D("0"), D("0.40"), rest,
                              D("0.4"), D("0.01"), p, **KW)
    if r["qty"] is not None:
        assert _w(LIVE, [(C.UP, D("0.59"), D("0.08") + r["qty"])]) \
            >= _w(LIVE) - D("0.06")
        assert r["qty"] <= D("0.02")


#: a lock LARGER than one leg's cost: +0.06 on both outcomes
BIG = {C.UP: (D("0.30"), D("0.1200")), C.DOWN: (D("0.30"), D("0.1200"))}


def _add(inv, side, qty, px):
    out = dict(inv)
    out[side] = (inv[side][0] + qty, inv[side][1] + qty * px)
    return out


def test_one_leg_per_cycle_even_when_the_lock_exceeds_the_leg_cost():
    """DEFECT FIXED 2026-12-08. From a +0.06 lock one $0.05 leg leaves the
    worst outcome at +0.01, still >= 0, and the allowance used to be
    granted AGAIN from there: a second leg took it to -0.04, $0.10 below
    the lock held, with a $0.05 allowance. An unmatched leg now switches
    the allowance off until the pair is completed."""
    p = PRM("0.05")
    assert _w(BIG) == D("0.06")
    kw = dict(fee_per_ct=D("0"), partner_price=D("0.49"), resting=[],
              max_qty=D("0.5"), step=D("0.01"), params=p, **KW)
    r1 = C.trajectory_quantity(BIG, C.UP, D("0.50"), **kw)
    assert r1["why"] == "TRAJECTORY_ADD" and r1["qty"] == D("0.10")
    one = _add(BIG, C.UP, r1["qty"], D("0.50"))
    assert _w(one) == D("0.01")                 # still a lock, leg unmatched
    assert C._accumulate_pairs_active(one, p) == D("0")
    assert C.trajectory_floor(one, [], p) == _w(one)       # lock preserve
    for side, px, partner in ((C.UP, D("0.50"), D("0.49")),
                              (C.UP, D("0.30"), D("0.66")),
                              (C.DOWN, D("0.80"), D("0.16"))):
        r2 = C.trajectory_quantity(one, side, px, D("0"), partner, [],
                                   D("0.5"), D("0.01"), p, **KW)
        if r2["qty"] is not None:               # only a leg that holds it
            assert _w(_add(one, side, r2["qty"], px)) >= _w(one)
    #: so the worst outcome is never more than the allowance below the
    #: lock the cycle started from
    assert _w(BIG) - _w(one) <= C.accumulate_pairs_allowance(p)
    #: completing the pair re-opens the next cycle from the new lock
    done = _add(one, C.DOWN, D("0.10"), D("0.46"))
    assert _w(done) == D("0.064") and done[C.UP][0] == done[C.DOWN][0]
    assert C._accumulate_pairs_active(done, p) == D("0.05")
    r3 = C.trajectory_quantity(done, C.UP, D("0.50"), **kw)
    assert r3["why"] == "TRAJECTORY_ADD" and r3["qty"] > 0


def test_an_unmatched_leg_or_unreadable_min_qty_switches_the_allowance_off():
    p = PRM("0.05")
    assert C._accumulate_pairs_active(BIG, p) == D("0.05")
    assert C._accumulate_pairs_active(LIVE, p) == D("0.05")
    for d in ("0.01", "0.02", "0.10"):
        for side in (C.UP, C.DOWN):
            assert C._accumulate_pairs_active(
                _add(BIG, side, D(d), D("0.10")), p) == D("0")
    for bad in (D("0"), D("-0.01"), D("NaN"), None, "x"):
        assert C._accumulate_pairs_active(
            BIG, PRM("0.05", min_qty=bad)) == D("0")
    #: and with the flag off nothing here is consulted at all
    assert C._accumulate_pairs_active(BIG, PRM("0")) == D("0")


def test_taker_never_uses_the_allowance():
    r = C.payoff_quantity(C.UP, D("0.60"), LIVE, D("0.59"), D("0.60"),
                          PRM("0.06"), D("0.4"), taker=True,
                          partner_price=D("0.40"), **KW)
    assert r["qty"] is None


# ============ 4. ENV: EXACT SPELLING, BOUNDED, NEEDS UNIFIED SIZING

def test_env_is_exact_and_bounded(monkeypatch):
    monkeypatch.delenv(X.ACCUMULATE_PAIRS_ENV, raising=False)
    monkeypatch.setenv(X.ACCUMULATE_PAIRS_DIP_ENV, "0.05")
    assert X.accumulate_pairs_dip_usd() == D("0")
    for v in ("on", "1", "YES", "TRUE", "ON "):
        monkeypatch.setenv(X.ACCUMULATE_PAIRS_ENV, v)
        assert X.accumulate_pairs_dip_usd() == D("0"), v
    monkeypatch.setenv(X.ACCUMULATE_PAIRS_ENV, "ON")
    for v, want in (("", "0"), ("abc", "0"), ("-0.01", "0"), ("0.5", "0"),
                    ("NaN", "0"), ("0.05", "0.05"), ("0.10", "0.10")):
        monkeypatch.setenv(X.ACCUMULATE_PAIRS_DIP_ENV, v)
        assert X.accumulate_pairs_dip_usd() == D(want), v
    for v, want in ((None, 3), ("", 3), ("x", 3), ("-1", 3), ("9", 3),
                    ("0", 0), ("2", 2), ("5", 5)):
        if v is None:
            monkeypatch.delenv(X.ACCUMULATE_PAIRS_REACH_ENV, raising=False)
        else:
            monkeypatch.setenv(X.ACCUMULATE_PAIRS_REACH_ENV, v)
        assert X.accumulate_pairs_reach_ticks() == want, v


# ============ 5. END TO END ON THE PRODUCTION PROFILE (maker only)

@pytest.fixture
def production(monkeypatch, armed):
    for k in RATES + (P.DOC_ENV,):
        monkeypatch.delenv(k, raising=False)
    for k, v in PRODUCTION.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(P.LOSS_HALT_ENV, json.dumps(halt()))
    monkeypatch.setenv(P.CAMPAIGN_DOC_ENV, json.dumps(
        campaign(completion=P.COMPLETION_PAYOFF_AWARE)))
    monkeypatch.setenv(X.STRADDLE_TRAJECTORY_DIP_ENV, str(DIP))
    monkeypatch.setenv(X.STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV, "YES")
    monkeypatch.delenv(X.ACCUMULATE_PAIRS_ENV, raising=False)
    monkeypatch.delenv(X.ACCUMULATE_PAIRS_DIP_ENV, raising=False)
    monkeypatch.delenv(X.ACCUMULATE_PAIRS_REACH_ENV, raising=False)


@pytest.fixture
def rig(tmp_path):
    return Rig6(tmp_path, max_live_orders=X.live_order_bound(),
                ev_waiver_fn=P.evaluate)


def payoffs(rig):
    inv = rig.ex.inventory(MARKET)
    q = {s: D(str(inv[s]["qty"])) for s in C.SIDES}
    c = sum(D(str(inv[s]["cost"])) for s in C.SIDES)
    return q[C.UP] - c, q[C.DOWN] - c


SWING = [("0.45", "0.46"), ("0.30", "0.31"), ("0.45", "0.46"),
         ("0.62", "0.63"), ("0.45", "0.46"), ("0.28", "0.29"),
         ("0.50", "0.51"), ("0.66", "0.67")]


def drive(rig, fill, t_end=260.0):
    t, i, path = 2.0, 0, []
    while t <= t_end:
        bid, ask = SWING[i % len(SWING)]
        rig.go(t=t, bid=bid, ask=ask)
        assert len(rig.working()) <= X.live_order_bound()
        assert potential_worst(rig) <= WINDOW_CAP + D("0.0001")
        fill(rig)
        assert realized_worst(rig) <= WINDOW_CAP + D("0.0001")
        path.append(payoffs(rig))
        rig.tick(5)
        t += 5.0
        i += 1
    return path


def _locks(path):
    best, n = None, 0
    for u, d in path:
        m = min(u, d)
        if m > 0 and (best is None or m > best):
            n, best = n + 1, m
    return n, best


def _bounded(path, acc):
    """From the first lock on, the worst outcome never falls more than the
    allowance below the last lock it held."""
    lock = None
    for u, d in path:
        m = min(u, d)
        assert m >= -D("0.10") - D("0.0001"), path        # unmatched cap
        if lock is not None:
            assert m >= lock - acc - D("0.0001"), (lock, m)
        if m >= 0:
            lock = m


def test_e2e_off_the_lock_is_terminal(rig, production):
    path = drive(rig, lambda r: r.fill_all())
    n, best = _locks(path)
    assert n <= 2 and min(path[-1]) <= D("0.0100"), (n, best)


def test_e2e_on_pairs_accumulate_within_every_existing_bound(
        rig, production, monkeypatch):
    monkeypatch.setenv(X.ACCUMULATE_PAIRS_ENV, "ON")
    monkeypatch.setenv(X.ACCUMULATE_PAIRS_DIP_ENV, "0.06")
    path = drive(rig, lambda r: r.fill_all())
    n, best = _locks(path)
    #: OFF the first lock (+0.0009) is terminal; ON the lock grows pair by
    #: pair until an EXISTING cap (here the $0.30 side cap) stops it. Both
    #: legs quote at their own best bid, so each pair costs 1 - spread
    #: (0.99 here): +0.0009 a pair, not the 0.96 the completion plan prices.
    assert n >= 5, (n, best, path)
    assert min(path[-1]) >= D("0.0050"), path[-1]
    _bounded(path, D("0.06"))
    for s in rig.venue.sent:
        assert s["action"] == "BUY" and s["post_only"], s  # nothing crosses
        #: no order above the base clip ($0.05, plus one lot of rounding)
        assert D(str(s["price"])) * D(str(s["qty"])) <= D("0.05") + D("0.01")
    inv = rig.ex.inventory(MARKET)
    for s in C.SIDES:
        assert D(str(inv[s]["cost"])) <= D("0.30") + D("0.0001")


def test_e2e_on_a_leg_that_never_completes_is_bounded(
        rig, production, monkeypatch):
    """Only the UP side ever fills after the first lock: the completing
    fill never comes, and the loss stays inside the allowance."""
    monkeypatch.setenv(X.ACCUMULATE_PAIRS_ENV, "ON")
    monkeypatch.setenv(X.ACCUMULATE_PAIRS_DIP_ENV, "0.06")
    state = {"locked": False}

    def fill(r):
        for oid in r.working():
            if not state["locked"] or r.venue.by_oid[oid]["side"] == C.UP:
                r.venue.fill(oid)
        u, d = payoffs(r)
        if min(u, d) > 0:
            state["locked"] = True

    path = drive(rig, fill)
    assert state["locked"]
    _bounded(path, D("0.06"))
    assert min(path[-1]) < 0          # the stranded leg is a real exposure
    assert min(min(u, d) for u, d in path) >= -D("0.06")
