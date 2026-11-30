"""dev/l5-best-bid (30 Nov): PMUS_BEST_BID_MODE (default off). One post-only
bid per side at the best bid, admitted by one inequality; queue kept unless
an economic or safety reason; replenish after fills; every hard limit
unchanged. Flag off: the RN1 path is untouched. No network, no orders."""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)

PROB = {"p": D("0.55"), "lo": D("0.54"), "hi": D("0.56"), "source": "intl"}


def test_default_off():
    import os
    if os.getenv("PMUS_BEST_BID_MODE") is None:
        assert M.BEST_BID_MODE is False
    assert 'getenv("PMUS_BEST_BID_MODE"' in open(M.__file__).read()


# ---------------------------------------------------- flag off: unchanged
@pytest.mark.rn1_edge_gate
def test_flag_off_never_enters_best_bid_path(eng, monkeypatch):
    """The existing continuous-controller fixture gives exactly its known
    orders with the flag off, and the best-bid path is never reached."""
    e, v = eng
    monkeypatch.setattr(M, "BEST_BID_MODE", False)

    def boom(*a, **k):
        raise AssertionError("best-bid path entered with flag off")
    monkeypatch.setattr(e, "_rn1_best_bid", boom)
    e.b.m(SLUG)
    e.step_market(SLUG)
    assert resting(v) == [("NO", "0.49", "4"), ("YES", "0.47", "4")]
    e.b.m(SLUG)["game_start"] = None
    e.step_market(SLUG)
    assert resting(v) == [("NO", "0.49", "4"), ("YES", "0.47", "4")]


# ------------------------------------------------------------- flag on
@pytest.fixture
def bb(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "BEST_BID_MODE", True)
    monkeypatch.setattr(M, "BEST_BID_AS_USD", D("0.01"))
    monkeypatch.setattr(M, "BEST_BID_MIN_EDGE_USD", D("0.01"))
    monkeypatch.setattr(R, "QTY", D("3"))
    e.guard = None
    box = {"prob": dict(PROB)}
    monkeypatch.setattr(e, "rn1_directional_prob",
                        lambda slug: box["prob"])
    return e, v, box


def test_admission_inequality_exact():
    a = M.Engine.best_bid_admit(PROB, "YES", D("0.48"))
    fee = R.fee(D("0.48"), R.MAKER_FEE_RATE)
    assert D(a["net"]) == D("0.54") - D("0.48") - fee - M.BEST_BID_AS_USD
    assert a["ok"] and a["reward_verified_incremental"] == "0"
    assert not M.Engine.best_bid_admit(PROB, "NO", D("0.50"))["ok"]
    assert M.Engine.best_bid_admit(None, "YES", D("0.1"))["why"] == \
        "bb_no_fair"


def test_joins_best_bid_one_side_whole_qty(bb):
    e, v, _ = bb
    e.step_market(SLUG)
    # YES: 0.54 - 0.48 - 0.01 >= 0.01 -> joins 0.48; NO 0.50 vs fair 0.44
    # refused. min(PMUS_RN1_QTY=3, BEST_BID_MAX_QTY=2), whole.
    assert resting(v) == [("YES", "0.48", "2")]


def test_queue_kept_across_steps(bb):
    e, v, box = bb
    e.step_market(SLUG)
    ids = {k for k, o in v.orders.items() if o["open"]}
    box["prob"] = dict(PROB, lo=D("0.535"))     # fair moves, still admits
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert {k for k, o in v.orders.items() if o["open"]} == ids


def test_cancel_when_admission_fails(bb, capsys):
    e, v, box = bb
    e.step_market(SLUG)
    box["prob"] = dict(PROB, lo=D("0.49"))
    e.step_market(SLUG)
    assert resting(v) == []
    rows = [json.loads(l.split(" ", 1)[1]) for l in
            capsys.readouterr().out.splitlines()
            if "BEST_BID_CANCEL" in l]
    assert rows and rows[-1]["reason"] == "economic:admission_fails"


def test_one_tick_move_away_keeps_admissible_order(bb, capsys):
    e, v, _ = bb
    e.step_market(SLUG)
    ids = {k for k, o in v.orders.items() if o["open"]}
    v.bid = D("0.49")              # someone bids above us: we are behind
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert {k for k, o in v.orders.items() if o["open"]} == ids
    assert resting(v) == [("YES", "0.48", "2")]
    assert "BEST_BID_CANCEL" not in capsys.readouterr().out


def test_two_tick_move_still_kept_while_admissible(bb):
    e, v, box = bb
    e.step_market(SLUG)
    box["prob"] = dict(PROB, lo=D("0.505"))
    v.bid, v.ask = D("0.50"), D("0.52")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]


def test_safety_cancels_no_fair(bb, capsys):
    e, v, box = bb
    e.step_market(SLUG)
    box["prob"] = None
    e.step_market(SLUG)
    assert resting(v) == []
    assert "safety:bb_no_fair" in capsys.readouterr().out


def test_safety_block_cancels(bb, monkeypatch, capsys):
    e, v, _ = bb
    e.step_market(SLUG)
    monkeypatch.setattr(e, "halt_new_exposure", lambda: True)
    e.step_market(SLUG)
    assert resting(v) == []
    assert "safety:halt_new_exposure" in capsys.readouterr().out


def _fill(v, side, part=None):
    for oid, o in v.orders.items():
        if o["open"] and o["side"] == side:
            if part is None:
                o["filled"], o["open"] = o["qty"], False
            else:
                o["filled"] = D(str(part))
            return oid
    raise AssertionError("no resting %s bid" % side)


def test_replenish_and_asymmetric_inside_caps(bb, monkeypatch):
    e, v, _ = bb
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("4"))
    for _ in range(6):
        e.step_market(SLUG)
        if any(o["open"] for o in v.orders.values()):
            _fill(v, "YES")
        e.step_market(SLUG)
    mk = e.b.m(SLUG)
    y = D(str(mk["pos"]["YES"]))
    assert y > 0 and D(str(mk["pos"]["NO"])) == 0     # asymmetric, no
    # forced completion; unpaired held inside the per-market cap
    assert R.unmatched_usd(mk["pos"], mk["cost"]) <= D("4")
    for o in v.orders.values():
        assert D(str(o["qty"])) == D(str(o["qty"])).to_integral_value()


def test_partial_fill_keeps_remaining_in_queue(bb):
    e, v, _ = bb
    e.step_market(SLUG)
    oid = _fill(v, "YES", "1")
    e.step_market(SLUG)
    assert v.orders[oid]["open"]
    assert D(str(e.b.m(SLUG)["pos"]["YES"])) == 1


def test_final_gate_and_lease_still_apply(bb, monkeypatch):
    e, v, _ = bb

    class L:
        why = "test"

        def held(self):
            return False
    e.lease = L()
    e.step_market(SLUG)
    assert resting(v) == []


def test_campaign_cap_still_applies(bb, monkeypatch):
    e, v, _ = bb
    monkeypatch.setattr(R, "TOTAL_SPEND_USD", D("0.50"))
    e.step_market(SLUG)
    assert resting(v) == []


def test_activity_select_implied_only_by_mode():
    import os
    if os.getenv("PMUS_BEST_BID_MODE") is None and \
            os.getenv("PMUS_RN1_ACTIVITY_SELECT") is None:
        assert M.RN1_ACTIVITY_SELECT is False


def test_pair_cap_recorded_not_spammed(bb, monkeypatch, capsys):
    e, v, _ = bb
    monkeypatch.setattr(R, "PAIR_CAP", D("0.97"))
    mk = e.b.m(SLUG)
    mk["pos"]["NO"], mk["cost"]["NO"] = "2", "1.00"    # held NO @0.50
    e.step_market(SLUG)
    assert resting(v) == []                            # 0.48+0.50 > 0.97
    out = capsys.readouterr().out
    assert "bb_pair_cap" in out and "place_refused_final_gate" not in out


@pytest.mark.parametrize("rq, cap, want", [("3", 2, "2"), ("1", 2, "1"),
                                           ("5", 4, "4"), ("2.7", 2, "2")])
def test_max_qty_clamp(bb, monkeypatch, rq, cap, want):
    e, v, _ = bb
    monkeypatch.setattr(R, "QTY", D(rq))
    monkeypatch.setattr(M, "BEST_BID_MAX_QTY", cap)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", want)]


def test_default_max_qty_is_two():
    import os
    if os.getenv("PMUS_BEST_BID_MAX_QTY") is None:
        assert M.BEST_BID_MAX_QTY == 2


@pytest.mark.parametrize("pd, ps", [(False, False), (True, False),
                                    (False, True), (True, True)])
@pytest.mark.parametrize("kind", ["vol", "jump"])
def test_any_pause_blocks_new_keeps_resting(bb, monkeypatch, pd, ps, kind):
    e, v, _ = bb
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", pd)
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", ps)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]
    _fill(v, "YES")                  # the side is now empty
    mk = e.b.m(SLUG)
    if kind == "vol":
        monkeypatch.setattr(M.PH, "pause_until",
                            lambda *a, **k: time.time() + 60)
    else:
        e.ws = object()
        mk["jump_pause_until"] = time.time() + 60
        mk["jump_dir"] = -1
    e.step_market(SLUG)
    assert D(str(mk["pos"]["YES"])) == 2     # fill reconciled
    assert resting(v) == []                  # no new bid while paused


def test_pause_does_not_cancel_resting(bb, monkeypatch, capsys):
    e, v, _ = bb
    e.step_market(SLUG)
    monkeypatch.setattr(M.PH, "pause_until",
                        lambda *a, **k: time.time() + 60)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]
    assert "BEST_BID_CANCEL" not in capsys.readouterr().out


def test_admission_cancel_still_works_while_paused(bb, monkeypatch):
    e, v, box = bb
    e.step_market(SLUG)
    monkeypatch.setattr(M.PH, "pause_until",
                        lambda *a, **k: time.time() + 60)
    box["prob"] = dict(PROB, lo=D("0.49"))
    e.step_market(SLUG)
    assert resting(v) == []


def test_paid_rewards_never_change_admission(bb, monkeypatch):
    e, v, _ = bb
    base = M.Engine.best_bid_admit(PROB, "YES", D("0.53"))
    assert not base["ok"]               # 0.54-0.53-0.01 < 0.01
    # large credited/paid reward history and paid fraction
    monkeypatch.setattr(M, "RN1_AE_REWARD_USD", D("5"))
    monkeypatch.setattr(M, "rn1_paid_fraction", lambda now=None: 1.0)
    e.b.d["rewards"] = {"credited_usd": "1000", "paid_usd": "1000"}
    e.b.d["reward_paid_usd"] = "1000"
    assert e.best_bid_reward_verified(SLUG, "YES", D("0.53")) == 0
    again = M.Engine.best_bid_admit(
        PROB, "YES", D("0.53"),
        e.best_bid_reward_verified(SLUG, "YES", D("0.53")))
    assert again == base


# ---------------------------------------------------- reservation stress
def test_stress_fills_cancels_uncertain_never_exceed_caps(bb, monkeypatch):
    """Best-bid on, joint exposure on: random full/partial fills, price
    moves, fair changes and an uncertain (crashed) submission. After every
    step: filled + resting + reserved never exceeds the per-market spend
    and unpaired caps, and the campaign loss capacity never goes negative.
    """
    import random
    from tests.test_pmus_durable_reservations import Died
    e, v, box = bb
    monkeypatch.setattr(M, "RN1_JOINT_EXPOSURE", True)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("6.50"))
    cap_s, cap_u = D("12"), D("4")
    monkeypatch.setattr(R, "PER_MARKET_USD", cap_s)
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", cap_u)
    e.since = 0
    # the account meter is fail-closed without a venue read; stand in a
    # fresh one at realized 0 so the stop is in force and openings happen
    monkeypatch.setattr(e, "pilot_block", lambda: None)
    rnd = random.Random(11)
    placed = 0
    crashed = False
    for i in range(120):
        r = rnd.random()
        if r < 0.25:
            for o in v.orders.values():
                if o["open"]:
                    if rnd.random() < 0.5:
                        o["filled"], o["open"] = o["qty"], False
                    else:
                        o["filled"] = D(1)
                    break
        elif r < 0.45:
            b = D(rnd.choice(["0.44", "0.46", "0.48", "0.50"]))
            v.bid, v.ask = b, b + D("0.02")
        elif r < 0.55:
            lo_ = D(rnd.choice(["0.38", "0.43", "0.47", "0.54", "0.58"]))
            box["prob"] = dict(PROB, lo=lo_, hi=lo_ + D("0.02"))
        if i == 60:
            real = v.place

            def die(*a, **k):
                v.place = real
                raise Died()
            v.place = die
        n0 = v.n
        try:
            e.step_market(SLUG)
        except Died:
            crashed = True
        placed += v.n - n0
        mk = e.b.m(SLUG)
        legs = [(o["side"], D(str(o["px"])),
                 D(str(o["qty"])) - D(str(o.get("filled") or 0)))
                for o in mk["orders"].values() if o.get("open")]
        legs += [(x["side"], D(str(x["px"])), D(str(x["qty"])))
                 for x in e.reserved_orders(SLUG)]
        c = R.committed(mk["pos"], mk["cost"], [l + (False,) for l in legs])
        assert c["spend"] <= cap_s + D("0.0001"), (i, c)
        assert R.unmatched_usd(mk["pos"], mk["cost"]) <= cap_u, i
        rr = e.risk_report()
        assert D(rr["campaign_loss_capacity_usd"]) >= 0, (i, rr)
    mk = e.b.m(SLUG)
    assert crashed, placed
    assert placed >= 5, placed
    assert D(str(mk["pos"]["YES"])) + D(str(mk["pos"]["NO"])) > 0


# ------------------------------------------------- ladder / progressive
def test_levels_parse():
    assert M._bb_levels(None) == (0,)
    assert M._bb_levels("0") == (0,)
    assert M._bb_levels("3,1,2") == (1, 2, 3)
    assert M._bb_levels("x") == (0,)
    import os
    if os.getenv("PMUS_BEST_BID_LEVELS") is None:
        assert M.BEST_BID_LEVELS == (0,) and not M.BEST_BID_PROGRESSIVE


def test_ladder_c_places_each_level(bb, monkeypatch):
    e, v, _ = bb
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (1, 2, 3))
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.45", "2"), ("YES", "0.46", "2"),
                          ("YES", "0.47", "2")]


def test_ladder_touch_change_keeps_levels(bb, monkeypatch, capsys):
    e, v, _ = bb
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1, 2, 3))
    e.step_market(SLUG)
    ids = {k for k, o in v.orders.items() if o["open"]}
    assert len(ids) == 4
    v.bid, v.ask = D("0.46"), D("0.48")        # touch drops 2 ticks
    e.step_market(SLUG)
    assert ids <= {k for k, o in v.orders.items() if o["open"]} or \
        all(v.orders[k]["open"] for k in ids)
    assert "BEST_BID_CANCEL" not in capsys.readouterr().out


def test_ladder_cancels_only_inadmissible_level(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1, 2, 3))
    e.step_market(SLUG)
    box["prob"] = dict(PROB, lo=D("0.49"))     # .47 and below still ok
    e.step_market(SLUG)
    px = sorted(p for s, p, _q in resting(v))
    assert "0.48" not in px and {"0.45", "0.46", "0.47"} <= set(px)


def test_ladder_replenishes_a_filled_level(bb, monkeypatch):
    e, v, _ = bb
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (1, 2))
    e.step_market(SLUG)
    for o in v.orders.values():
        if o["open"] and str(o["px"]) == "0.47":
            o["filled"], o["open"] = o["qty"], False
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert ("YES", "0.47", "2") in resting(v)


def test_progressive_steps_only_when_admissible(bb, monkeypatch, capsys):
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_PROGRESSIVE", True)
    box["prob"] = dict(PROB, lo=D("0.49"))     # .46 ok, .47 ok, .48 not
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.46", "2")]
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "2")]
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "2")]      # .48 not admissible
    assert "economic:progressive_step" in capsys.readouterr().out


def test_progressive_never_crosses(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_PROGRESSIVE", True)
    box["prob"] = dict(PROB, lo=D("0.70"), hi=D("0.72"))
    for _ in range(8):
        e.step_market(SLUG)
    for s, p, _q in resting(v):
        assert s != "YES" or D(p) <= v.bid


def test_ladder_forces_joint_check(bb, monkeypatch):
    e, v, _ = bb
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1))
    monkeypatch.setattr(M, "RN1_JOINT_EXPOSURE", False)
    called = []
    real = e.joint_exposure_why
    monkeypatch.setattr(e, "joint_exposure_why",
                        lambda *a, **k: called.append(1) or real(*a, **k))
    e.step_market(SLUG)
    assert called


def test_stress_ladder_d_never_exceeds_caps(bb, monkeypatch):
    """Config D (0,1,2,3): random fills/partials, touch and fair moves, a
    crash mid-send. Filled + every resting level + reserved stays inside
    the per-market spend and unpaired caps and the joint worst case inside
    the loss capacity after every step."""
    import random
    from tests.test_pmus_durable_reservations import Died
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1, 2, 3))
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("6.50"))
    cap_s, cap_u = D("12"), D("4")
    monkeypatch.setattr(R, "PER_MARKET_USD", cap_s)
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", cap_u)
    monkeypatch.setattr(e, "pilot_block", lambda: None)
    e.since = 0
    rnd = random.Random(5)
    placed, crashed = 0, False
    for i in range(150):
        r = rnd.random()
        if r < 0.3:
            op = [o for o in v.orders.values() if o["open"]]
            for o in rnd.sample(op, min(len(op), rnd.randint(1, 3))):
                if rnd.random() < 0.6:
                    o["filled"], o["open"] = o["qty"], False
                else:
                    o["filled"] = D(1)
        elif r < 0.5:
            b = D(rnd.choice(["0.42", "0.44", "0.46", "0.48", "0.50"]))
            v.bid, v.ask = b, b + D("0.02")
        elif r < 0.6:
            lo_ = D(rnd.choice(["0.38", "0.43", "0.47", "0.54", "0.58"]))
            box["prob"] = dict(PROB, lo=lo_, hi=lo_ + D("0.02"))
        if i == 90:
            real = v.place

            def die(*a, **k):
                v.place = real
                raise Died()
            v.place = die
        n0 = v.n
        try:
            e.step_market(SLUG)
        except Died:
            crashed = True
        placed += v.n - n0
        mk = e.b.m(SLUG)
        legs = [(o["side"], D(str(o["px"])),
                 D(str(o["qty"])) - D(str(o.get("filled") or 0)))
                for o in mk["orders"].values() if o.get("open")]
        legs += [(x["side"], D(str(x["px"])), D(str(x["qty"])))
                 for x in e.reserved_orders(SLUG)]
        jw = R.joint_worst(mk["pos"], mk["cost"], legs)
        assert jw["spend"] <= cap_s + D("0.0001"), (i, jw)
        assert R.unmatched_usd(mk["pos"], mk["cost"]) <= cap_u, i
        assert D(e.risk_report()["campaign_loss_capacity_usd"]) >= 0, i
        assert sum(1 for o in mk["orders"].values() if o.get("open")) <= 8
        for o in mk["orders"].values():
            assert D(str(o["qty"])) <= 2
    assert crashed and placed >= 10, (crashed, placed)


# --------------------------------------- unresolved submissions (no dup)
def _lose_answer(v, n_ok=0):
    real = v.place
    cnt = [0]

    def lost(*a, **k):
        oid = real(*a, **k)
        cnt[0] += 1
        if cnt[0] > n_ok:
            v.place = real
            raise TimeoutError("answer lost after the venue accepted")
        return oid
    v.place = lost


def test_single_no_duplicate_after_lost_answer(bb, monkeypatch):
    e, v, _ = bb
    _lose_answer(v)
    with pytest.raises(TimeoutError):
        e.step_market(SLUG)
    assert e.reserved_orders(SLUG)
    n = v.n
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert v.n == n                     # the YES level is not re-sent


def test_ladder_no_duplicate_after_lost_answer(bb, monkeypatch):
    e, v, _ = bb
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1, 2, 3))
    _lose_answer(v, n_ok=1)             # level 0 acked, level 1 lost
    with pytest.raises(TimeoutError):
        e.step_market(SLUG)
    e.step_market(SLUG)
    e.step_market(SLUG)
    px = [str(o["px"]) for o in v.orders.values() if o["open"]]
    assert len(px) == len(set(px)) == 4, px


# ------------------------------------------- watchdog compatibility (D)
def _ladder_d(e, v, monkeypatch):
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1, 2, 3))
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("15"))
    monkeypatch.setattr(e, "pilot_block", lambda: None)   # meter stand-in
    v.bid, v.ask = D("0.46"), D("0.52")
    e.step_market(SLUG)


def test_registry_lists_every_ladder_level_and_after_restart(
        bb, monkeypatch, tmp_path):
    e, v, box = bb
    box["prob"] = dict(PROB, lo=D("0.49"), hi=D("0.49"))
    _ladder_d(e, v, monkeypatch)
    live = {k for k, o in v.orders.items() if o["open"]}
    assert len(live) == 8               # 4 levels x 2 sides
    doc = M.registry_doc(e.b)
    assert {r["venue_order_id"] for r in doc["orders"]} >= live
    assert doc["manages_own_resting"] is True
    e2 = M.Engine(v, M.Book(e.b.path))  # restart on the durable book
    doc2 = M.registry_doc(e2.b)
    assert {r["venue_order_id"] for r in doc2["orders"]} >= live


def test_emergency_cancel_takes_every_level(bb, monkeypatch):
    e, v, box = bb
    box["prob"] = dict(PROB, lo=D("0.49"), hi=D("0.49"))
    _ladder_d(e, v, monkeypatch)
    assert sum(o["open"] for o in v.orders.values()) == 8
    e.cancel_all_own("test_emergency")
    assert not any(o["open"] for o in v.orders.values())


def test_halt_cancels_levels_and_blocks_new(bb, monkeypatch):
    e, v, box = bb
    box["prob"] = dict(PROB, lo=D("0.49"), hi=D("0.49"))
    _ladder_d(e, v, monkeypatch)
    monkeypatch.setattr(e, "halt_new_exposure", lambda: True)
    n = v.n
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert not any(o["open"] for o in v.orders.values())
    assert v.n == n
