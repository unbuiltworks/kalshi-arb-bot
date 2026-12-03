"""TRAJECTORY ACCUMULATION: a win-win lock is a starting point, not the end.

WHY (live 2026-12-03 2005z). The campaign bought UP 0.08 @0.36 and DOWN
0.08 @0.61, locking +0.0024 on both outcomes, then held for the rest of the
window: `win_win_quantity` and `_lock_protect` both refuse anything that
lowers the locked floor, and ANY one-sided buy lowers the other outcome,
so the lock was terminal. The 5c mid-edge fallback cannot pass at the bid.

`straddle_trajectory_dip_usd` (opt-in, default 0 = unchanged) lets a
maker leg dip the worst outcome by a bounded amount below max(lock, 0),
judged at EVERY fill state of every order that can still fill, with the
partner's completion priced at <= the trajectory pair cap (0.96). These
tests drive the production profile through repeated cycles, partial and
one-sided fills, adverse moves and incomplete pairs.
"""
from __future__ import annotations

import json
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
CAP = D("0.96")


@pytest.fixture
def production(monkeypatch, armed):
    for k in RATES + (P.DOC_ENV,):
        monkeypatch.delenv(k, raising=False)
    for k, v in PRODUCTION.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(P.LOSS_HALT_ENV, json.dumps(halt()))
    monkeypatch.setenv(P.CAMPAIGN_DOC_ENV, json.dumps(
        campaign(completion=P.COMPLETION_PAYOFF_AWARE)))


@pytest.fixture
def trajectory(production, monkeypatch):
    monkeypatch.setenv(X.STRADDLE_TRAJECTORY_DIP_ENV, str(DIP))


@pytest.fixture
def rig(tmp_path):
    return Rig6(tmp_path, max_live_orders=X.live_order_bound(),
                ev_waiver_fn=P.evaluate)


def payoffs(rig):
    inv = rig.ex.inventory(MARKET)
    q = {s: D(str(inv[s]["qty"])) for s in C.SIDES}
    c = sum(D(str(inv[s]["cost"])) for s in C.SIDES)
    return q[C.UP] - c, q[C.DOWN] - c


def side_of(rig, oid):
    return rig.venue.by_oid[oid]["side"]


def drive(rig, books, fill, t0=2.0, dt=5.0, t_end=260.0):
    """Step the window; after each step `fill(rig, book)` fills whatever
    it chooses. Returns the payoff trajectory, one point per step."""
    t, i, path = t0, 0, []
    while t <= t_end:
        bid, ask = books[i % len(books)]
        rig.go(t=t, bid=bid, ask=ask)
        assert len(rig.working()) <= X.live_order_bound()
        assert potential_worst(rig) <= WINDOW_CAP + D("0.0001")
        fill(rig, (bid, ask))
        assert realized_worst(rig) <= WINDOW_CAP + D("0.0001")
        path.append(payoffs(rig))
        rig.tick(int(dt))
        t += dt
        i += 1
    return path


def cycles(path):
    """How many times min(UP, DOWN) payoff rose to a new positive high."""
    best, n = None, 0
    for u, d in path:
        m = min(u, d)
        if m > 0 and (best is None or m > best):
            n += 1
            best = m
    return n, best


#: a book that swings: each side is cheap in turn
SWING = [("0.45", "0.46"), ("0.30", "0.31"), ("0.45", "0.46"),
         ("0.62", "0.63"), ("0.45", "0.46"), ("0.28", "0.29"),
         ("0.50", "0.51"), ("0.66", "0.67")]


def fill_resting(rig, _book):
    rig.fill_all()


def bounded(path):
    """The trajectory bound, step by step. The OPENING legs (from flat) are
    the existing base clip, unchanged by this patch and bounded only by the
    existing unmatched ($0.10) and window-loss ($0.20) caps. From the first
    lock on, the worst outcome never falls below lock - DIP, where
    lock is the worst outcome at the last step it was >= 0."""
    lock = None
    for u, d in path:
        m = min(u, d)
        assert m >= -D("0.10") - D("0.0001"), path      # unmatched cap
        if lock is not None:
            assert m >= lock - DIP, (lock, m, path)
        if m > 0:
            lock = m if lock is None or m >= 0 else lock
        if lock is not None and m >= 0:
            lock = m


def no_cross(rig):
    for s in rig.venue.sent:
        assert s["action"] == "BUY"
        assert s["post_only"], s        # maker only: nothing crosses


# ============ 1. THE LIVE DEFECT: OFF, THE LOCK IS TERMINAL (UNCHANGED)

def test_off_the_first_lock_is_terminal_as_before(rig, production):
    path = drive(rig, SWING, fill_resting)
    n, best = cycles(path)
    u, d = path[-1]
    #: the existing behaviour: no growth after the lock
    assert min(u, d) <= D("0.0100"), (n, best, path[-1])


def test_live_2005z_inventory_off_holds_on_sizes_a_bounded_leg():
    inv = {C.UP: (D("0.08"), D("0.0288")), C.DOWN: (D("0.08"), D("0.0488"))}
    off = C.Params(straddle_payoff_as=D("0.05"))
    r = C.payoff_quantity(C.UP, D("0.36"), inv, D("0.36"), D("0.37"), off,
                          D("0.5"))
    assert r["qty"] is None
    on = C.Params(straddle_trajectory_dip_usd=DIP)
    r = C.payoff_quantity(C.UP, D("0.36"), inv, D("0.36"), D("0.37"), on,
                          D("0.5"), partner_price=D("0.63"),
                          partner_room=D("0.25"), pair_room=D("0.50"))
    assert r["why"] == "TRAJECTORY_ADD" and r["qty"] > 0
    x = r["qty"]
    up, dn = C._ww_outcomes(inv, [(C.UP, D("0.36"), x)])
    assert min(up, dn) >= D("0.0024") - DIP            # the bounded dip
    #: completing at the planned price raises BOTH outcomes
    pu, pd = (D(v) for v in r["if_paired"])
    assert pu > D("0.0024") and pd > D("0.0024")
    assert D(r["pair_cost"]) <= CAP
    #: no room to complete -> no dip
    r = C.payoff_quantity(C.UP, D("0.36"), inv, D("0.36"), D("0.37"), on,
                          D("0.5"), partner_price=D("0.63"),
                          partner_room=D("0"), pair_room=D("0.50"))
    assert r["qty"] is None


def test_below_the_lock_only_completion_is_sized():
    """One dip per cycle: once below the lock, a leg that would lower the
    worst outcome further is refused; the completing leg is sized."""
    inv = {C.UP: (D("0.12"), D("0.0432")), C.DOWN: (D("0.08"), D("0.0488"))}
    on = C.Params(straddle_trajectory_dip_usd=DIP)
    kw = dict(partner_room=D("0.25"), pair_room=D("0.50"))
    up, dn = C._ww_outcomes(inv, [])
    assert dn < 0
    r = C.payoff_quantity(C.UP, D("0.36"), inv, D("0.36"), D("0.37"), on,
                          D("0.5"), partner_price=D("0.60"), **kw)
    assert r["qty"] is None
    r = C.payoff_quantity(C.DOWN, D("0.55"), inv, D("0.44"), D("0.45"), on,
                          D("0.5"), partner_price=D("0.36"), **kw)
    assert r["qty"] is not None
    u2, d2 = C._ww_outcomes(inv, [(C.DOWN, D("0.55"), r["qty"])])
    assert min(u2, d2) >= min(up, dn)


def test_every_fill_state_of_resting_orders_respects_the_floor():
    inv = {C.UP: (D("0.08"), D("0.0288")), C.DOWN: (D("0.08"), D("0.0488"))}
    on = C.Params(straddle_trajectory_dip_usd=DIP)
    resting = [{"side": C.UP, "price": D("0.30"), "qty": D("0.03")}]
    r = C.trajectory_quantity(inv, C.UP, D("0.30"), D("0"), D("0.66"),
                              resting, D("0.5"), D("0.01"), on,
                              partner_room=D("0.25"), pair_room=D("0.5"))
    floor = D("0.0024") - DIP
    if r["qty"] is not None:
        for extra in ([], [(C.UP, D("0.30"), D("0.03"))]):
            u, d = C._ww_outcomes(inv, extra + [(C.UP, D("0.30"), r["qty"])])
            assert min(u, d) >= floor


def test_env_is_bounded_and_needs_unified(monkeypatch):
    for v, want in (("", "0"), ("abc", "0"), ("-0.01", "0"), ("0.5", "0"),
                    ("0.02", "0.02"), ("0.10", "0.10")):
        monkeypatch.setenv(X.STRADDLE_TRAJECTORY_DIP_ENV, v)
        assert X.straddle_trajectory_dip_usd() == D(want)


# ============ 2. ON: MULTIPLE CYCLES IN ONE WINDOW

def test_multiple_accumulation_cycles_grow_both_payoffs(rig, trajectory):
    path = drive(rig, SWING, fill_resting)
    n, best = cycles(path)
    u, d = path[-1]
    assert n >= 4, (n, best)
    assert min(u, d) > D("0.0200"), path[-1]       # ~10x the single lock
    bounded(path)
    no_cross(rig)
    inv = rig.ex.inventory(MARKET)
    for s in C.SIDES:                               # existing caps hold
        assert D(str(inv[s]["cost"])) <= D("0.30") + D("0.0001")


def test_partial_fills(rig, trajectory):
    def half(rig_, _b):
        for oid in rig_.working():
            q = D(str(rig_.venue.by_oid[oid]["qty"]))
            h = (q / 2).quantize(D("0.01"))
            if h > 0:
                rig_.venue.fill(oid, qty=h)
    path = drive(rig, SWING, half)
    bounded(path)
    no_cross(rig)
    assert cycles(path)[0] >= 2


def test_one_sided_fills_never_breach_the_bound(rig, trajectory):
    def only_up(rig_, _b):
        for oid in rig_.working():
            if side_of(rig_, oid) == C.UP:
                rig_.venue.fill(oid)
    path = drive(rig, SWING, only_up)
    bounded(path)
    no_cross(rig)


def test_adverse_trend_fills_only_the_falling_side(rig, trajectory):
    down = [("%.2f" % (0.60 - 0.02 * i), "%.2f" % (0.61 - 0.02 * i))
            for i in range(26)]
    def falling(rig_, _b):                         # UP bids keep filling
        for oid in rig_.working():
            if side_of(rig_, oid) == C.UP:
                rig_.venue.fill(oid)
    path = drive(rig, down, falling, t_end=127.0)
    bounded(path)
    no_cross(rig)


def test_failure_to_complete_is_bounded(rig, trajectory):
    """Lock a pair, then the book freezes and NOTHING further fills on
    DOWN: whatever dip was taken stays inside the bound, nothing crosses."""
    seq = [("0.45", "0.46"), ("0.30", "0.31")] + [("0.80", "0.81")] * 40
    state = {"n": 0}
    def first_two_then_up(rig_, _b):
        state["n"] += 1
        for oid in rig_.working():
            if state["n"] <= 2 or side_of(rig_, oid) == C.UP:
                rig_.venue.fill(oid)
    path = drive(rig, seq, first_two_then_up, t_end=200.0)
    bounded(path)
    no_cross(rig)


def test_random_books_and_fills_never_breach_any_bound(rig, trajectory):
    import random
    rnd = random.Random(20261203)
    books = []
    for _ in range(60):
        b = rnd.randint(10, 88) / 100
        books.append(("%.2f" % b, "%.2f" % (b + 0.01)))
    def some(rig_, _b):
        for oid in rig_.working():
            r = rnd.random()
            q = D(str(rig_.venue.by_oid[oid]["qty"]))
            if r < 0.3:
                rig_.venue.fill(oid)
            elif r < 0.5 and q >= D("0.02"):
                rig_.venue.fill(oid, qty=(q / 2).quantize(D("0.01")))
    path = drive(rig, books, some)
    bounded(path)
    no_cross(rig)
