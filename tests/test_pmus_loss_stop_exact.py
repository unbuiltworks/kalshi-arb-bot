"""PMUS_RN1_LOSS_STOP_EXACT (default ON): the campaign loss stop "counting
resting bids" counts a resting bid for ALL it can lose.

Review 2026-11-29 (tests/test_pmus_integrated_sports_crypto_review.py,
test_the_sports_stop_values_a_resting_bid_at_blended_cost): the earlier
figure valued a resting bid by what it adds to the unpaired cost at the
heavier side's AVERAGE cost, so a bid dearer than the inventory held on its
side was counted for less than it can lose. These tests pin the exact
figure against an independent brute force (every fill subset x every
settlement, 50-50 included), prove it is never below the earlier figure
(tighten only), and that 0 restores the earlier arithmetic."""
import itertools
import random
import time
from decimal import Decimal as D

import pytest

from src import pmus_pilot_pnl as PP
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    eng)
from tests.test_pmus_four_market import (  # noqa: F401
    A, B, C, E4, MK, four)

ZERO = D(0)


def _brute(pos, cost, bids):
    """Worst settlement result of one market: held inventory plus ANY
    subset of the bids filling, over YES / NO / 50-50."""
    y, n = D(str(pos["YES"])), D(str(pos["NO"]))
    paid = D(str(cost["YES"])) + D(str(cost["NO"]))
    worst = None
    for k in range(len(bids) + 1):
        for sub in itertools.combinations(bids, k):
            fy = sum((q for s, _p, q in sub if s == "YES"), ZERO)
            fn = sum((q for s, _p, q in sub if s == "NO"), ZERO)
            spent = paid + sum((p * q for _s, p, q in sub), ZERO)
            for py in (D(1), D(0), D("0.5")):
                r = (y + fy) * py + (n + fn) * (1 - py) - spent
                worst = r if worst is None else min(worst, r)
    return worst


def _old_inc(pos, cost, bids):
    r4 = [(s, p, q, False) for s, p, q in bids]
    return max(ZERO, R.committed(pos, cost, r4)["unmatched"]
               - R.unmatched_usd(pos, cost))


def _rand_market(rng, max_bids=4):
    pos = {s: str(rng.choice([0, 0, 1, 2, 3, 4, 6, 9, 14])) for s in
           ("YES", "NO")}
    cost = {s: str(D(pos[s]) * D(rng.randint(20, 92)) / 100) for s in
            ("YES", "NO")}
    bids = [(rng.choice(["YES", "NO"]), D(rng.randint(1, 99)) / 100,
             D(rng.choice([1, 2, 2, 2, 3, 5])))
            for _ in range(rng.randint(0, max_bids))]
    return pos, cost, bids


def test_the_flag_is_on_by_default():
    assert M.RN1_LOSS_STOP_EXACT is True
    assert M.RN1_LOSS_STOP_COUNTS_RESTING is True


def test_exact_increment_equals_brute_force_and_old_figure_can_undercount():
    rng = random.Random(20261129)
    under = over = 0
    for _ in range(4000):
        pos, cost, bids = _rand_market(rng)
        held = min(D(pos["YES"]), D(pos["NO"])) - D(cost["YES"]) - \
            D(cost["NO"])
        assert held == _brute(pos, cost, [])
        exact = R.resting_loss_add(pos, [(s, p, q, False)
                                         for s, p, q in bids])
        assert exact >= 0
        assert held - exact == _brute(pos, cost, bids)      # EXACT
        old = _old_inc(pos, cost, bids)
        under += old < exact
        over += old > exact
    assert under > 100          # the defect is not a corner case
    assert over > 0             # ... and the old figure can also exceed it


def test_the_gap_formula_one_same_side_bid():
    """h held on the bid's side at average a (h >= the other side m, so m
    pairs), one bid q @ p >= a: old = q(a*m + p(h - m + q))/(h + q),
    true = p*q, gap = q*m*(p - a)/(h + q)."""
    rng = random.Random(7)
    for _ in range(500):
        h, m = sorted((rng.randint(1, 20), rng.randint(0, 20)), reverse=True)
        a = D(rng.randint(20, 80)) / 100
        p = a + D(rng.randint(0, 12)) / 100
        q = D(rng.choice([1, 2, 5]))
        pos = {"YES": str(h), "NO": str(m)}
        cost = {"YES": str(a * h), "NO": str(D(m) * D("0.3"))}
        bids = [("YES", p, q)]
        gap = R.resting_loss_add(pos, bids) - _old_inc(pos, cost, bids)
        assert abs(gap - q * m * (p - a) / (h + q)) < D("1e-20")


def _rest(e, slug, side, px, qty, oid, stage="rn1_open"):
    e.b.m(slug)["orders"][oid] = {
        "side": side, "px": str(px), "qty": str(qty), "filled": "0",
        "open": True, "stage": stage, "placed_at": time.time()}


def _pilot(e, slug):
    """A filled pilot order: the market is in the campaign's book figure."""
    e.b.m(slug)["orders"]["p0"] = {
        "side": "YES", "px": "0.40", "qty": "2", "filled": "2",
        "open": False, "stage": "rn1_open", "placed_at": time.time()}


def _figure(e):
    return PP.book_worst_case(e.b.d["markets"], e.since) - \
        e.own_resting_worst()


def _engine_true_worst(e):
    """Independent: sum over markets of the brute-force worst result, with
    every open order's unfilled part and every reservation as a bid."""
    tot = ZERO
    res = {}
    for r in e.reserved_orders():
        res.setdefault(r["slug"], []).append(
            (r["side"], D(r["px"]), D(r["qty"])))
    for s_, mk in e.b.d["markets"].items():
        bids = [(o["side"], D(str(o["px"])),
                 D(str(o["qty"])) - D(str(o.get("filled") or "0")))
                for o in mk["orders"].values() if o.get("open")]
        tot += _brute(mk["pos"], mk["cost"], bids + res.pop(s_, []))
    for legs in res.values():                     # no book entry
        tot += _brute({"YES": "0", "NO": "0"}, {"YES": "0", "NO": "0"},
                      legs)
    return tot


def test_the_reviewers_example(four, monkeypatch):
    e, _v = four
    mk = e.b.m(A)
    mk["pos"], mk["cost"] = {"YES": "6", "NO": "6"}, \
        {"YES": "2.80", "NO": "1.50"}                # 6 pairs for $4.30
    _pilot(e, A)
    _rest(e, A, "NO", "0.45", "5", "a")
    assert _engine_true_worst(e) == D("-0.55")       # 6 - 4.30 - 2.25
    assert _figure(e) == D("-0.55")                  # exact now
    assert e.own_resting_worst() == D("2.25")
    monkeypatch.setattr(M, "RN1_LOSS_STOP_EXACT", False)
    assert _figure(e).quantize(D("0.01")) == D("0.00")     # as before
    monkeypatch.setattr(M, "RN1_LOSS_STOP_EXACT", True)
    # after the fill the book figure is the same number
    mk["orders"]["a"].update(filled="5", open=False)
    mk["pos"]["NO"], mk["cost"]["NO"] = "11", "3.75"
    assert PP.book_worst_case(e.b.d["markets"], None) == D("-0.55")
    assert e.own_resting_worst() == 0


def test_final_gate_refuses_what_the_old_arithmetic_undercounted(
        four, monkeypatch):
    e, _v = four
    mk = e.b.m(A)
    mk["pos"], mk["cost"] = {"YES": "6", "NO": "6"}, \
        {"YES": "4.40", "NO": "1.50"}          # 6 pairs for $5.90: +0.10
    _pilot(e, A)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("0.60"))
    # NO 2 @ 0.45: true worst 0.10 - 0.90 = -0.80; old figure -0.50
    monkeypatch.setattr(M, "RN1_LOSS_STOP_EXACT", False)
    assert e.final_gate(A, "NO", D("0.45"), D("2"), "rn1_open") is None
    monkeypatch.setattr(M, "RN1_LOSS_STOP_EXACT", True)
    got = e.final_gate(A, "NO", D("0.45"), D("2"), "rn1_open")
    assert got == "campaign_loss_stop_with_resting:-0.80<=-0.60"
    # a completion is exempt exactly as before
    mk["pos"]["YES"], mk["cost"]["YES"] = "8", "5.20"
    assert e.final_gate(A, "NO", D("0.30"), D("2"),
                        "two_sided_complete") is None


@pytest.mark.parametrize("seed", range(6))
def test_random_books_new_is_never_below_old_nor_below_the_truth(
        four, monkeypatch, seed):
    e, _v = four
    rng = random.Random(1000 + seed)
    for _trial in range(60):
        e.b.d["markets"].clear()
        e._reservations().clear()
        for s_ in rng.sample(MK, rng.randint(1, 4)):
            pos, cost, bids = _rand_market(rng, max_bids=3)
            mk = e.b.m(s_)
            mk["pos"], mk["cost"] = pos, cost
            _pilot(e, s_)
            for i, (sd, p, q) in enumerate(bids):
                _rest(e, s_, sd, p, q, "o%d" % i)
                if rng.random() < 0.3:              # partly filled
                    mk["orders"]["o%d" % i]["filled"] = "1" if q > 1 else "0"
        for _ in range(rng.randint(0, 2)):          # in flight / uncertain
            e.reserve_order(rng.choice(MK), rng.choice(["YES", "NO"]),
                            D(rng.randint(20, 92)) / 100, D("2"), "rn1_open")
        extra = (rng.choice(MK), rng.choice(["YES", "NO"]),
                 D(rng.randint(20, 92)) / 100, D("2"))
        book = PP.book_worst_case(e.b.d["markets"], e.since)
        monkeypatch.setattr(M, "RN1_LOSS_STOP_EXACT", False)
        old, old_x = e.own_resting_worst(), e.own_resting_worst(extra)
        monkeypatch.setattr(M, "RN1_LOSS_STOP_EXACT", True)
        new, new_x = e.own_resting_worst(), e.own_resting_worst(extra)
        assert new >= old and new_x >= old_x        # tighten only
        truth = _engine_true_worst(e)
        assert book - new <= truth                  # never undercounts
        # with the candidate order as one more bid
        e.reserve_order(extra[0], extra[1], extra[2], extra[3], "rn1_open")
        assert book - new_x <= _engine_true_worst(e)
        assert e.own_resting_worst() == new_x


def test_unreadable_figures_still_refuse(four):
    e, _v = four
    mk = e.b.m(A)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, \
        {"YES": "0.90", "NO": "0"}
    _rest(e, A, "YES", "NaN", "2", "a")
    assert e.own_resting_worst() == D("Infinity")
