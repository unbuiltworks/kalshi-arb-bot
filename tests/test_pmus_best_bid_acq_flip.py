"""Favourite reversals under PMUS_BEST_BID_ACQ_SIMPLE (owner 2 Dec: "pin the
GAME, not the SIDE"; on a flip account for inventory AND resting orders on
both sides, never blanket-cancel, never sell). The not-favoured side's
resting bids are kept only as justified hedges (price + the held other
side's average <= the pair cap, quantity within the unpaired), else
cancelled `acq_flip:not_justified`; the new favourite's ladder is built on
top inside the joint caps. A side pin with the profile fails closed
(BEST_BID_ACQ_CONFIG_CONFLICT). No network, no orders, no money."""
from decimal import Decimal as D

import pytest

from src import pmus_pilot_pnl as PP
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _fill_at, _ladder, _levels
from tests.test_pmus_best_bid_acq_simple import _committed
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged, resting)

FAV_YES = dict(PROB, p=D("0.60"), lo=D("0.59"), hi=D("0.61"))
FAV_NO = dict(PROB, p=D("0.40"), lo=D("0.39"), hi=D("0.41"))


def _spy(monkeypatch, v):
    sent = []
    real = v.place

    def spy(slug, side, px, qty, stage, post_only=True):
        sent.append((side, str(px), str(qty), stage, post_only))
        return real(slug, side, px, qty, stage, post_only)
    monkeypatch.setattr(v, "place", spy)
    return sent


def _check(e, v):
    """Every step: the $1 joint worst case holds; every resting YES + NO
    pair costs <= the pair cap."""
    assert _committed(e)["unmatched"] <= D("1.00") + D("0.0000001")
    y = [D(str(o["px"])) for o in v.orders.values()
         if o["open"] and o["side"] == "YES"]
    n = [D(str(o["px"])) for o in v.orders.values()
         if o["open"] and o["side"] == "NO"]
    if y and n:
        assert max(y) + max(n) <= R.PAIR_CAP + D("0.0000001"), (y, n)


def _pnl_check(e):
    mk = e.b.m(SLUG)
    y, n = D(str(mk["pos"]["YES"])), D(str(mk["pos"]["NO"]))
    cy, cn = D(str(mk["cost"]["YES"])), D(str(mk["cost"]["NO"]))
    filled = sum((D(str(o.get("filled") or 0))
                  for o in mk["orders"].values()), D(0))
    assert filled == y + n
    r = PP.market_result(mk, {"qty": filled, "trades": 1, "qty_unreadable": 0,
                              "charged": D(0), "credited": D(0),
                              "resolved": False})
    if min(y, n) > 0:
        assert D(r["realized_pair_cash"]) == min(y, n) * (1 - cy / y - cn / n)
    return y, n, cy, cn


def test_flag_off_never_reaches_the_flip_rule(bb, monkeypatch):
    e, v, box = bb

    def boom(*a, **k):
        raise AssertionError("flip rule reached with the profile off")
    monkeypatch.setattr(e, "_bb_flip_keep", boom)
    monkeypatch.setattr(M, "BEST_BID_ACQ", "favorite")
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    for p in (FAV_YES, FAV_NO, FAV_YES):
        box["prob"] = dict(p)
        e.step_market(SLUG)


def test_four_flips_with_inventory_both_sides_no_blanket_cancel(
        bb, monkeypatch, capsys):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    sent = _spy(monkeypatch, v)
    v.bid, v.ask = D("0.55"), D("0.56")           # NO touch 0.44
    # 1. favourite NO: NO ladder 0.44 / 0.43 / 0.42; two levels fill
    box["prob"] = dict(FAV_NO)
    e.step_market(SLUG)
    assert set(_levels(v, "NO")) == {D("0.44"), D("0.43"), D("0.42")}
    _fill_at(v, "0.44")
    _fill_at(v, "0.43")
    e.step_market(SLUG)
    _check(e, v)
    # 2. flip to YES: nothing is held on YES, so no NO bid hedges anything
    capsys.readouterr()
    box["prob"] = dict(FAV_YES)
    for _ in range(2):
        e.step_market(SLUG)
        _check(e, v)
    assert {r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")} == \
        {"acq_flip:not_justified"}
    assert _levels(v, "NO") == {}
    yes = _levels(v, "YES")
    assert yes and all(p + D("0.435") <= R.PAIR_CAP for p in yes)
    # 0.2 of the top YES level fills (0.2 held YES vs 0.4 held NO)
    top = max(yes)
    _fill_at(v, str(top), part="0.20")
    e.step_market(SLUG)
    _check(e, v)
    # 3. flip back to NO: held YES 0.2 / NO 0.4 -> YES side unpaired 0.2;
    # YES bids at <= 0.97 - avg NO (0.435) = 0.535 are justified hedges
    capsys.readouterr()
    yes_before = _levels(v, "YES")
    box["prob"] = dict(FAV_NO)
    for _ in range(2):
        e.step_market(SLUG)
        _check(e, v)
    kept = _levels(v, "YES")
    assert kept, "a justified hedge was blanket-cancelled"
    assert sum(kept.values()) <= D("0.20")
    assert all(p + D("0.435") <= R.PAIR_CAP for p in kept)
    cancelled = [r for r in logged(capsys, "BEST_BID_CANCEL")
                 if r["side"] == "YES"]
    assert all(r["reason"] == "acq_flip:not_justified" for r in cancelled)
    assert len(cancelled) == len(yes_before) - len(kept)
    assert _levels(v, "NO"), "the new favourite's ladder was not built"
    # partial fill on a kept hedge and on a NO level
    _fill_at(v, str(max(_levels(v, "NO"))), part="0.07")
    e.step_market(SLUG)
    _check(e, v)
    # 4. flip to YES again, then 5. back to NO, with partial fills
    for p in (FAV_YES, FAV_NO):
        box["prob"] = dict(p)
        for _ in range(2):
            e.step_market(SLUG)
            _check(e, v)
        side = "YES" if p is FAV_YES else "NO"
        lv = _levels(v, side)
        if lv:
            _fill_at(v, str(max(lv)), part="0.05")
        e.step_market(SLUG)
        _check(e, v)
    assert e.b.m(SLUG)["acq_fav"] == "NO"
    _pnl_check(e)
    # buy-only, maker-only: no sell, no taker, opening/extension stages only
    assert sent and all(s[4] is True for s in sent)
    assert {s[3] for s in sent} <= {"rn1_open", "rn1_extend"}
    assert getattr(v, "taker", []) == []


def test_outstanding_orders_on_both_sides_at_a_flip(bb, monkeypatch, capsys):
    """Held NO 0.4 @0.435 with a resting NO ladder AND a resting YES hedge;
    the flip to YES keeps the hedge only while justified and never touches
    held inventory."""
    e, v, box = bb
    _ladder(monkeypatch, v, n=2)
    v.bid, v.ask = D("0.52"), D("0.53")           # NO touch 0.47
    box["prob"] = dict(FAV_NO)
    e.step_market(SLUG)
    _fill_at(v, "0.47")
    _fill_at(v, "0.46")
    v.bid, v.ask = D("0.50"), D("0.51")           # YES touch 0.50
    for _ in range(2):
        e.step_market(SLUG)
        _check(e, v)
    assert _levels(v, "YES"), "no hedge rests against held NO"
    assert _levels(v, "NO")
    pos0 = dict(e.b.m(SLUG)["pos"])
    capsys.readouterr()
    box["prob"] = dict(FAV_YES)
    for _ in range(2):
        e.step_market(SLUG)
        _check(e, v)
    assert e.b.m(SLUG)["pos"] == pos0             # nothing sold or moved
    assert _levels(v, "NO") == {}                 # NO bids hedge nothing
    reasons = {r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")
               if r["side"] == "NO"}
    assert reasons == {"acq_flip:not_justified"}
    assert _levels(v, "YES")                      # YES is favourite now


def test_partial_fill_during_a_flip(bb, monkeypatch):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    v.bid, v.ask = D("0.55"), D("0.56")
    box["prob"] = dict(FAV_YES)
    e.step_market(SLUG)
    _fill_at(v, "0.55", part="0.12")             # fills as the flip lands
    box["prob"] = dict(FAV_NO)
    for _ in range(2):
        e.step_market(SLUG)
        _check(e, v)
    mk = e.b.m(SLUG)
    assert D(str(mk["pos"]["YES"])) == D("0.12")
    assert D(str(mk["cost"]["YES"])) == D("0.12") * D("0.55")
    assert _levels(v, "YES") == {}                # nothing held on NO yet
    assert _levels(v, "NO")
    _pnl_check(e)


def test_side_pin_with_the_profile_fails_closed(bb, monkeypatch, capsys):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    monkeypatch.setenv("PMUS_RN1_PIN", SLUG + ":NO")
    box["prob"] = dict(FAV_NO)
    v.bid, v.ask = D("0.55"), D("0.56")
    for _ in range(3):
        e.step_market(SLUG)
    assert v.n == 0
    rows = logged(capsys, "BEST_BID_ACQ_CONFIG_CONFLICT")
    assert len(rows) == 1 and rows[0]["pin"] == "NO"
    # without the profile a side pin keeps its old meaning
    monkeypatch.setattr(M, "BEST_BID_ACQ_SIMPLE", False)
    e.step_market(SLUG)
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["why"]["YES"] in ("pinned_other_side",
                               "acq_favorite:not_favored")


def test_game_only_pin_flips_in_process(bb, monkeypatch):
    """PMUS_RN1_PIN=<slug> (no side): the favourite is chosen every pass
    and a mid-run reversal just works -- same Engine, no restart."""
    e, v, box = bb
    _ladder(monkeypatch, v, n=2)
    monkeypatch.setenv("PMUS_RN1_PIN", SLUG)
    v.bid, v.ask = D("0.55"), D("0.56")
    seen = []
    for p in (FAV_YES, FAV_NO, FAV_YES, FAV_NO, FAV_YES):
        box["prob"] = dict(p)
        for _ in range(2):
            e.step_market(SLUG)
            _check(e, v)
        seen.append(e.b.m(SLUG)["acq_fav"])
        side = seen[-1]
        assert _levels(v, side), side
    assert seen == ["YES", "NO", "YES", "NO", "YES"]
    q = [o for o in v.orders.values()]
    assert q


def test_unverified_rewards_never_enter_admission(bb, monkeypatch, capsys):
    e, v, box = bb
    _ladder(monkeypatch, v, n=2)
    box["prob"] = dict(FAV_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["admission"]["YES"]["reward_verified_incremental"] == "0"


@pytest.mark.parametrize("block", ["lock", "loss_stop", "halt", "no_fair"])
def test_blocks_hold_across_a_flip(bb, monkeypatch, block):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    v.bid, v.ask = D("0.55"), D("0.56")
    box["prob"] = dict(FAV_YES)
    e.step_market(SLUG)
    _fill_at(v, "0.55")
    n0 = v.n
    if block == "lock":
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    elif block == "loss_stop":
        monkeypatch.setattr(e, "pilot_block", lambda: "loss")
    elif block == "halt":
        monkeypatch.setattr(e, "shared_halt", lambda: "HALT")
    for p in (FAV_NO, FAV_YES, FAV_NO):
        box["prob"] = None if block == "no_fair" else dict(p)
        e.step_market(SLUG)
    if block != "no_fair":
        assert v.n == n0                          # nothing new was sent
    else:
        # no fair: nothing NEW; only the existing pairing rule may bid the
        # lighter side (PMUS_BEST_BID_PAIR_ADMIT), which never raises the
        # unpaired quantity
        new = [o for k, o in v.orders.items() if int(k[1:]) > n0]
        assert all(o["side"] == "NO" for o in new)
        mk = e.b.m(SLUG)
        assert D(str(mk["pos"]["NO"])) <= D(str(mk["pos"]["YES"]))


# ---------------- owner 2 Dec follow-up: late-game hedges, wider retention
def _held_no(e, v, box, monkeypatch):
    """Favourite NO, two NO levels fill (NO 0.4 @ avg 0.435), a NO level
    still rests; YES touch then moves to 0.50 (0.50 + 0.435 <= 0.97)."""
    _ladder(monkeypatch, v, n=3)
    v.bid, v.ask = D("0.55"), D("0.56")           # NO touch 0.44
    box["prob"] = dict(FAV_NO)
    e.step_market(SLUG)
    _fill_at(v, "0.44")
    _fill_at(v, "0.43")
    v.bid, v.ask = D("0.50"), D("0.56")           # YES touch 0.50


def test_late_cutoff_allows_only_the_risk_reducing_hedge(bb, monkeypatch,
                                                        capsys):
    e, v, box = bb
    _held_no(e, v, box, monkeypatch)
    monkeypatch.setattr(M, "late_for", lambda s, st=None: "Q4")
    n0 = v.n
    sent = _spy(monkeypatch, v)
    for _ in range(3):
        e.step_market(SLUG)
        _check(e, v)
    mk = e.b.m(SLUG)
    unp = D(str(mk["pos"]["NO"])) - D(str(mk["pos"]["YES"]))
    avg = D(str(mk["cost"]["NO"])) / D(str(mk["pos"]["NO"]))
    assert _levels(v, "NO") == {}                 # no new/held favoured bids
    yes = _levels(v, "YES")
    assert yes, "the late cutoff blocked a risk-reducing hedge"
    assert sum(yes.values()) <= unp
    assert all(p + avg <= R.PAIR_CAP for p in yes)
    assert v.n > n0 and all(s[0] == "YES" and s[4] is True for s in sent)
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["admission"]["YES"]["why"] == "bb_pairing_late"
    assert str(q["why"]["NO"]).startswith("safety:late:") or \
        q["why"]["NO"] is None or "late" in str(q["why"]["NO"])


@pytest.mark.parametrize("case", ["profile_off", "excluded", "above_cap",
                                  "account_block", "side_pin"])
def test_late_cutoff_hedge_exception_is_narrow(bb, monkeypatch, case):
    e, v, box = bb
    _held_no(e, v, box, monkeypatch)
    monkeypatch.setattr(M, "late_for", lambda s, st=None: "Q4")
    if case == "profile_off":
        monkeypatch.setattr(M, "BEST_BID_ACQ_SIMPLE", False)
    elif case == "excluded":
        monkeypatch.setattr(M, "excluded", lambda s: True)
    elif case == "above_cap":
        v.bid, v.ask = D("0.60"), D("0.62")       # 0.60 + 0.435 > 0.97
    elif case == "account_block":
        monkeypatch.setattr(e, "shared_halt", lambda: "HALT")
    elif case == "side_pin":
        monkeypatch.setenv("PMUS_RN1_PIN", SLUG + ":YES")
    n0 = v.n
    for _ in range(3):
        e.step_market(SLUG)
    new = [o for k, o in v.orders.items() if int(k[1:]) > n0]
    if case == "profile_off":
        # unchanged behaviour: the late cutoff blocks everything new
        assert new == []
    else:
        assert new == [], case


def test_flip_keeps_an_admissible_bid_that_is_not_a_hedge(bb, monkeypatch,
                                                          capsys):
    """Flat book, favourite YES ladder rests at 0.45 / 0.44 / 0.43. The
    favourite flips to NO at fair YES 0.46: every YES bid still clears the
    same reward-adjusted admission (verified reward 0) inside the caps, so
    none is cancelled because the favourite changed. When the fair moves to
    0.40 they no longer clear it and are cancelled acq_flip:not_justified."""
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    v.bid, v.ask = D("0.45"), D("0.47")
    box["prob"] = dict(FAV_YES)
    e.step_market(SLUG)
    before = _levels(v, "YES")
    assert len(before) == 3
    capsys.readouterr()
    box["prob"] = dict(PROB, p=D("0.46"), lo=D("0.45"), hi=D("0.47"))
    for _ in range(2):
        e.step_market(SLUG)
        _check(e, v)
    assert e.b.m(SLUG)["acq_fav"] == "NO"
    assert _levels(v, "YES") == before
    assert not [r for r in logged(capsys, "BEST_BID_CANCEL")
                if r["side"] == "YES"]
    box["prob"] = dict(FAV_NO)
    for _ in range(2):
        e.step_market(SLUG)
        _check(e, v)
    assert _levels(v, "YES") == {}
    assert {r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")
            if r["side"] == "YES"} == {"acq_flip:not_justified"}


def test_flip_retention_respects_the_unpaired_cap(bb, monkeypatch):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    v.bid, v.ask = D("0.45"), D("0.47")
    box["prob"] = dict(FAV_YES)
    e.step_market(SLUG)
    assert len(_levels(v, "YES")) == 3
    cap = D("0.18")                               # < 3 x 0.2 x ~0.44
    monkeypatch.setattr(e, "per_market_unpaired_cap", lambda s, st: cap)
    box["prob"] = dict(PROB, p=D("0.46"), lo=D("0.45"), hi=D("0.47"))
    for _ in range(2):
        e.step_market(SLUG)
    kept = _levels(v, "YES")
    assert 0 < len(kept) < 3
    assert _committed(e)["unmatched"] <= cap + D("0.0000001")


# ---------- owner 2 Dec (#251): emergency shutdown, window expiry and a
# lost answer (outstanding reservation) while the favourite reverses
def _both_sides(e, v, box, monkeypatch):
    """Held NO with a NO level resting AND a YES hedge resting."""
    _held_no(e, v, box, monkeypatch)
    for _ in range(2):
        e.step_market(SLUG)
    assert _levels(v, "YES") and _levels(v, "NO")
    return dict(e.b.m(SLUG)["pos"])


def test_safety_latch_during_a_flip_cancels_everything_keeps_inventory(
        bb, monkeypatch):
    e, v, box = bb
    pos0 = _both_sides(e, v, box, monkeypatch)
    n0 = v.n
    e.latch("test_emergency")
    box["prob"] = dict(FAV_YES)                   # reversal lands with it
    for _ in range(3):
        e.enforce_lock()
        e.step_market(SLUG)
        box["prob"] = dict(FAV_NO if box["prob"] is FAV_YES else FAV_YES)
    assert resting(v) == []                       # both sides cancelled
    assert v.n == n0                              # nothing new sent
    assert e.b.m(SLUG)["pos"] == pos0             # nothing sold
    assert e.place(SLUG, "YES", D("0.30"), D("0.2"), "rn1_open") is None


def test_shared_halt_during_a_flip_cancels_resting(bb, monkeypatch):
    e, v, box = bb
    pos0 = _both_sides(e, v, box, monkeypatch)
    n0 = v.n
    monkeypatch.setattr(e, "shared_halt", lambda: "HALT")
    for p in (FAV_YES, FAV_NO, FAV_YES):
        box["prob"] = dict(p)
        e.step_market(SLUG)
    assert resting(v) == [] and v.n == n0
    assert e.b.m(SLUG)["pos"] == pos0


def test_window_expiry_during_a_flip_cancels_new_exposure(bb, monkeypatch):
    e, v, box = bb
    pos0 = _both_sides(e, v, box, monkeypatch)
    n0 = v.n
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    for p in (FAV_YES, FAV_NO):
        box["prob"] = dict(p)
        e.enforce_lock()
        e.step_market(SLUG)
    assert v.n == n0                              # nothing new
    # the plain lock cancels every opening/extension; only a completion
    # may remain and it never raises the unpaired quantity
    for o in v.orders.values():
        if o["open"]:
            assert o["side"] == "YES"
    assert e.b.m(SLUG)["pos"] == pos0


def test_lost_answer_reservation_across_reversals(bb, monkeypatch, capsys):
    """A send whose answer is lost stays RESERVED: it counts in the joint
    worst case and blocks that side until reconciled, through reversals."""
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    v.bid, v.ask = D("0.55"), D("0.56")
    box["prob"] = dict(FAV_NO)
    real = v.place
    lost = []

    def lose(*a, **k):
        oid = real(*a, **k)
        lost.append(oid)
        v.place = real
        raise TimeoutError("answer lost after the venue accepted")
    v.place = lose
    try:
        e.step_market(SLUG)
    except TimeoutError:
        pass
    v.place = real
    assert lost
    assert e.reserved_orders(SLUG), "a lost answer was not held reserved"
    for p in (FAV_YES, FAV_NO, FAV_YES, FAV_NO):
        box["prob"] = dict(p)
        e.step_market(SLUG)
        _check(e, v)
        # the reservation still counts: worst case over book + venue
        assert _committed(e)["unmatched"] <= D("1.00") + D("0.0000001")
    # no second order at the reserved price on the reserved side
    r = e.reserved_orders(SLUG)
    if r:
        sd, px = r[0]["side"], D(str(r[0]["px"]))
        same = [o for o in v.orders.values() if o["open"] and
                o["side"] == sd and D(str(o["px"])) == px]
        assert len(same) <= 1
