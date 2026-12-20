"""Gap differential through the FULL session path (RUN.Session -> Btc5mExecutor.step -> seed -> cheap ladder ->
_wholepos_ladder -> causal_ladder -> executor gates -> simulated transport), L5_BTC5M_CAUSAL_LADDER ON vs OFF.

Reuses the harness of tests/test_l5_btc5m_integrated_accumulation.py (prod_run simulated venue, `through`
maker fill model, scripted partial fill) and its INTEGRATED switch set (L5_BTC5M_* strategy/limit flags of
the approved merged_1500 configuration). Identical scripted book and fill script in both arms.

Reached state (both arms, t=100 s): confirmed UP 0.50 / DOWN 0.52 -- the MIRROR of the owner's fixture in
commit da41c73f7 (heavy side DOWN, short side UP by 0.02), losing floor -0.0368, short-side bid 0.20.
The opening is a maker UP 0.50 @ 0.35 plus the opening-recovery taker DOWN 0.50 @ 0.71 (pair 1.06), then a
DOWN rung 0.06 @ 0.34 partially filled 0.02 (scripted).

SIMULATED, offline, deterministic: mechanism evidence only. Fills are the simulated venue's own fills; no
hypothetical fill, reward or rebate is credited.
"""
from __future__ import annotations

from decimal import Decimal as D

from tests import test_l5_btc5m_integrated_accumulation as A
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401  (autouse: silence RUN.emit)

UP, DOWN = "UP", "DOWN"
ROWS = [(0.0, "0.40", "0.41"), (8.0, "0.37", "0.38"), (15.9, "0.33", "0.34"), (22.6, "0.30", "0.31"),
        (30.0, "0.29", "0.30"), (40.0, "0.29", "0.30"), (55.0, "0.30", "0.31"), (65.0, "0.32", "0.33"),
        (80.0, "0.40", "0.41"), (90.0, "0.60", "0.61"), (100.0, "0.20", "0.21"), (130.0, "0.19", "0.20"),
        (160.0, "0.15", "0.16")]
PARTIAL = (97.0, DOWN, "0.02")
OFF = dict(A.INTEGRATED, L5_BTC5M_CAUSAL_LADDER="OFF")
ON = A.LADDER


def _run(tmp, mp, env):
    return IP.prod_run(tmp, mp, ROWS, env, setup=lambda s: A.recorder(s, partial=PARTIAL))


def _sent(sim):
    return [(r["t"], [(x["side"], D(str(x["price"])), D(str(x["qty"])), x["post_only"]) for x in r["sent"]])
            for r in sim.trace if r["sent"]]


def _row(sim, t):
    return next(r for r in sim.trace if r["t"] == t)


def test_gap_differential_reaches_transport(tmp_path, monkeypatch):
    off = _run(tmp_path / "off", monkeypatch, OFF)
    on = _run(tmp_path / "on", monkeypatch, ON)
    so, sn = _sent(off), _sent(on)
    print("\nOFF_SENT", so[:6], "\nON_SENT ", sn[:6])
    print("OFF_EV", A.fill_events(off), "\nON_EV ", A.fill_events(on))
    for r in (_row(off, 100.0), _row(on, 100.0), _row(off, 105.0), _row(on, 105.0)):
        print("PEND", r["t"], r["pend"], r["refused"], r["why"])
    for sim in (off, on):
        IP.invariants(sim, takers=1)        # live bound, reservation before POST, exact cancel, one taker
        for r in sim.trace:                 # never a hypothetical fill
            for s_ in (UP, DOWN):
                assert A._d(r["inv"][s_]["qty"]) <= r["vq"][s_]

    # identical opening, including the losing opening-recovery taker
    assert so[0] == sn[0] == (0.0, [(UP, D("0.35"), D("0.50"), True), (DOWN, D("0.54"), D("0.50"), True)])
    # FIRST divergence, t=55 (floor -0.03, flat 0.50/0.50): OFF also rests a speculative UP rung, ON does not
    assert so[1] == (55.0, [(DOWN, D("0.71"), D("0.50"), False), (UP, D("0.26"), D("0.12"), True)])
    assert sn[1] == (55.0, [(DOWN, D("0.71"), D("0.50"), False)])
    # that rung never fills; both arms then reach the SAME confirmed state at t=100
    ev_o, ev_n = A.fill_events(off), A.fill_events(on)
    assert ev_o[:4] == ev_n[:4] == [
        (0.0, "0", "0", "0", "0"), (20.0, "0.50", "0", "0.3250", "-0.1750"),
        (55.0, "0.50", "0.50", "-0.0300", "-0.0300"), (100.0, "0.50", "0.52", "-0.0368", "-0.0168")]
    # gap step, t=105: short side UP bid 0.20, gap 0.02. OFF 0.12, ON 0.02 -- both reach the transport
    assert (105.0, [(UP, D("0.20"), D("0.12"), True)]) in so
    assert (105.0, [(UP, D("0.20"), D("0.02"), True)]) in sn
    # the venue fills the resting bid when the ask reaches 0.20 (t=130): simulated fills only
    assert ev_o[4] == (130.0, "0.62", "0.52", "0.0592", "-0.0408")   # worst -0.0408
    assert ev_n[4] == (130.0, "0.52", "0.52", "-0.0208", "-0.0208")  # worst -0.0208
    assert len(ev_o) == len(ev_n) == 5      # nothing else fills in either arm
