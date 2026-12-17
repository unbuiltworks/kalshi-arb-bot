"""SEED opening taker recovery across CONSECUTIVE windows.

Live 2026-12-16 04:10Z: the previous window (04:05Z) had ended with unequal
quantities and was only awaiting venue settlement; the opening recovery of
04:10Z was refused UNRELATED_RESIDUAL:UNMATCHED_ELSEWHERE for the 64 s in
which the light side was inside the cap. An EXPIRED market of this lane's
own ledger no longer blocks the seed opening recovery; everything else the
check protects against still refuses, and every dollar limit still counts
the unsettled inventory. Offline, SIMULATED venue (see the replay module).
"""
from __future__ import annotations

import functools
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_ww_open_taker as T

UP, DOWN = "UP", "DOWN"
PREV = "cpc-btc-updown-5m-2026-12-12-1815z"      # the window before F.M0
PREV2 = "cpc-btc-updown-5m-2026-12-12-1810z"
LATER = "cpc-btc-updown-5m-2026-12-12-1825z"     # not expired vs F.M0
TERMS = T.terms("1.15", "0.08")


def seed(ex, market, up, down, state="FILLED", coid=None):
    """A window of this lane's own ledger holding fills, not settled."""
    led = ex._ledger
    for side, q in ((UP, up), (DOWN, down)):
        if D(q) <= 0:
            continue
        led["orders"]["%s-%s" % (coid or market[-5:], side)] = {
            "market": market, "side": side, "price": "0.40", "qty": q,
            "filled_qty": q, "state": state}
    led["inventory"][market] = {
        UP: {"qty": up, "cost": str(D(up) * D("0.40"))},
        DOWN: {"qty": down, "cost": str(D(down) * D("0.40"))}}


def pend(ex, market, up, down):
    """Replay form: the previous window's inventory on the ledger and the
    market reported pending -- without order rows, which the simulated
    session would try to read back on a venue that never saw them."""
    ex._ledger["inventory"][market] = {
        UP: {"qty": up, "cost": str(D(up) * D("0.40"))},
        DOWN: {"qty": down, "cost": str(D(down) * D("0.40"))}}
    real = ex.pending_settlement
    ex.pending_settlement = lambda: sorted(set(real()) | {market})


def pend_sim(s, market, up, down):
    """`pend`, plus the runner's own venue verification of that earlier
    window taken as passed (live it is checked against the venue's position
    row; the simulated venue has no such row)."""
    pend(s.ex, market, up, down)
    seen = getattr(s.session, "_overlap_verified", None)
    if seen is None:
        seen = s.session._overlap_verified = set()
    seen.add(market)


def run(tmp_path, mp, name, env, pre=None):
    T._N[0] += 1
    with mp.context() as m:
        m.setattr(F.PKG, "build", functools.partial(
            T._BUILD, maker_hybrid=True, mh_fallback=True))
        #: two unsettled windows at once, as the live lane is configured
        e = {MH.ENV: "", MH.FALLBACK_ENV: "",
             "L5_BTC5M_MAX_UNSETTLED_WINDOWS": "2",
             "L5_BTC5M_CAMPAIGN_OVERLAP": "ONE_VERIFIED_UNSETTLED_WINDOW"}
        e.update(env)
        sim = P.IncidentSim(tmp_path / ("c%s_%d" % (name, T._N[0])), m,
                            name, e)
        sim.ex._ev_waiver_fn = lambda **k: {"ok": True}
        if pre:
            #: the previous window is already pending when this one starts
            pre(sim)
        sim.session.run()
        sim.inv = sim.ex.inventory(F.M0)
        return sim


# ---------------------------------------------------------- the check itself
def test_own_expired_window_awaiting_settlement_does_not_block(tmp_path,
                                                               monkeypatch):
    sim = T.run(tmp_path, monkeypatch, "0140z")
    ex = sim.ex
    seed(ex, PREV, "0.87", "0.75")                 # the live 04:05Z shape
    assert PREV in ex.pending_settlement()
    #: every other caller (default) is unchanged: still refuses
    assert ex._taker_open_residual(F.M0) == "UNMATCHED_ELSEWHERE"
    assert ex._taker_open_residual(F.M0, own_expired_ok=True) is None
    #: DELAYED SETTLEMENT: two expired windows still pending
    seed(ex, PREV2, "0.50", "0")
    assert ex._taker_open_residual(F.M0, own_expired_ok=True) is None
    #: once the venue settles them they are not pending at all
    ex._ledger["settled"][PREV] = {"settlement_pnl": "0"}
    ex._ledger["settled"][PREV2] = {"settlement_pnl": "0"}
    assert ex._taker_open_residual(F.M0) is None


@pytest.mark.parametrize("market", [
    LATER,                                         # an ACTIVE other market
    F.M0[:-17] + "-2026-12-12-1816z",              # overlaps the current one
    "cpc-eth-updown-5m-unknown",                   # window unreadable
])
def test_unexpired_or_unreadable_market_still_blocks(tmp_path, monkeypatch,
                                                     market):
    sim = T.run(tmp_path, monkeypatch, "0140z")
    seed(sim.ex, market, "0.50", "0")
    for flag in (False, True):
        assert sim.ex._taker_open_residual(
            F.M0, own_expired_ok=flag) == "UNMATCHED_ELSEWHERE"


def test_open_order_elsewhere_still_blocks(tmp_path, monkeypatch):
    sim = T.run(tmp_path, monkeypatch, "0140z")
    seed(sim.ex, PREV, "0.50", "0", state="RESTING")
    assert "RESTING" in X.OPEN or sim.ex._ledger["orders"].update(
        {"x": {"market": PREV, "side": UP, "state": sorted(X.OPEN)[0],
               "qty": "0.5", "filled_qty": "0", "price": "0.4"}}) is None
    for flag in (False, True):
        assert sim.ex._taker_open_residual(
            F.M0, own_expired_ok=flag) == "OPEN_ORDER_ELSEWHERE"


def test_balanced_previous_window_never_blocked(tmp_path, monkeypatch):
    sim = T.run(tmp_path, monkeypatch, "0140z")
    seed(sim.ex, PREV, "0.50", "0.50")
    assert sim.ex._taker_open_residual(F.M0) is None


def test_other_taker_paths_keep_the_strict_check():
    import inspect
    src = inspect.getsource(X)
    #: only the fallback step (seed recovery) passes the flag, and only
    #: from its own seed_open_recovery term: once before the cross and,
    #: with the reservation split (L5_BTC5M_RESV_GROSS_LOSS_SPLIT, 3a1ff5b4),
    #: once more in the same step's re-check after the withdraw
    n = src.count("own_expired_ok=")
    assert n == 2
    assert src.count(
        'own_expired_ok=bool(mcfg.get("seed_open_recovery"))') == n
    #: strict (no own_expired_ok) calls: 3 on d42b1a57 + 1 in the reservation
    #: split change (3a1ff5b4; it fails on that branch alone without this)
    assert src.count("self._taker_open_residual(market)") == 4


# ------------------------------------------------- consecutive-window replays
def outcomes(sim):
    return [f["outcome"] for f in T.fb(sim)]


def test_previous_residual_pending_recovery_fires_SIMULATED(tmp_path,
                                                            monkeypatch):
    """01:40Z book with the previous window unequal and unsettled: the
    recovery crosses exactly as it does with no previous window."""
    base = T.run(tmp_path, monkeypatch, "0140z", TERMS)
    sim = run(tmp_path, monkeypatch, "0140z", TERMS,
              pre=lambda s: pend_sim(s, PREV, "0.87", "0.75"))
    assert not [o for o in outcomes(sim) if "UNRELATED_RESIDUAL" in o]
    assert sim.ev == base.ev                       # identical decisions
    tk = T.takers(sim)
    assert len(tk) == 1 and tk[0]["side"] == DOWN
    assert sim.inv[UP]["qty"] == sim.inv[DOWN]["qty"] == D("0.5") \
        or min(sim.inv[UP]["qty"], sim.inv[DOWN]["qty"]) >= D("0.5")
    #: the previous window is still pending and still on the ledger
    assert PREV in sim.ex.pending_settlement()
    assert sim.ex.inventory(PREV)[UP]["qty"] == D("0.87")


def test_partial_fill_previous_window_SIMULATED(tmp_path, monkeypatch):
    """Previous window one-legged from a PARTIAL fill (0.12 of 0.50)."""
    sim = run(tmp_path, monkeypatch, "0140z", TERMS,
              pre=lambda s: pend_sim(s, PREV, "0.12", "0"))
    assert len(T.takers(sim)) == 1
    assert not [o for o in outcomes(sim) if "UNRELATED_RESIDUAL" in o]


def test_active_other_market_blocks_the_replay_SIMULATED(tmp_path,
                                                         monkeypatch):
    sim = run(tmp_path, monkeypatch, "0140z", TERMS,
              pre=lambda s: pend_sim(s, LATER, "0.50", "0"))
    assert T.takers(sim) == []
    assert "REFUSED:UNRELATED_RESIDUAL:UNMATCHED_ELSEWHERE" in outcomes(sim)


def test_exhausted_headroom_still_refuses_SIMULATED(tmp_path, monkeypatch):
    """The exemption removes one refusal only: with the shared reservation
    room used up (unsettled inventory included) nothing crosses."""
    def pre(s):
        pend_sim(s, PREV, "0.87", "0.75")
        real = s.ex._reservation_cap


        def cap(market, now, d):
            #: room runs out once this window holds its first leg
            legs = s.ex.inventory(F.M0)
            if legs[UP]["qty"] + legs[DOWN]["qty"] > 0:
                return (D("0"), real(market, now, d)[1])
            return real(market, now, d)
        s.ex._reservation_cap = cap
    sim = run(tmp_path, monkeypatch, "0140z", TERMS, pre=pre)
    assert T.takers(sim) == []
    oc = outcomes(sim)
    assert not [o for o in oc if "UNRELATED_RESIDUAL" in o]
    assert any("SHARED_RESERVATION" in o or "RISK" in o or "ROOM" in o
               for o in oc), sorted(set(oc))


def test_switch_off_previous_residual_changes_nothing(tmp_path, monkeypatch):
    a = T.run(tmp_path, monkeypatch, "0140z")
    b = run(tmp_path, monkeypatch, "0140z", {},
            pre=lambda s: pend_sim(s, PREV, "0.87", "0.75"))
    assert T.takers(b) == [] and a.ev == b.ev
