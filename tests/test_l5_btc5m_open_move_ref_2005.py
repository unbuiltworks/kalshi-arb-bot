"""THE 20:05Z STALE MOVE REFERENCE (opening taker recovery), reproduced and pinned.

Deployed base: the recovery's MOVE condition for the seed's opening is measured from `ww_ref_bid`, stamped from
`_ww_preopen_bids` -- which is written only on a NO_OPENING step, i.e. only while the window has no tagged
opening row. Once an earlier opening attempt has left tagged rows, the reference is frozen at that older
book: a later opening pair is stamped with it too. Live 20:05Z: reference 0.59, pair UP 0.17 / DOWN 0.74 with
the DOWN bid at 0.78; UP filled, DOWN bid 0.82 -> moved_ticks 23 (true move 4), by_move at elapsed ~0 s, the
resting DOWN leg cancelled and crossed at 0.84 instead of waiting 30 s.

Here (production runner + executor + real proposer, deployed behavioural keys, simulated venue; one tick off
the live leg prices): opening at 0 s on UP 0.39/0.41 (DOWN bid 0.59, the live reference), both legs ended unfilled at the venue
at 9 s (tagged rows stay), book UP 0.21/0.22 at 10 s (DOWN bid 0.78): new pair UP 0.16 / DOWN 0.73. UP fills
at 18 s; at 20 s the DOWN bid is 0.82.
Base: moved_ticks 23, by_move 2 s after the fill, DOWN 0.73 cancelled, crossed at 0.84 -- the live record.

ANSWER pinned below: with L5_BTC5M_OPEN_MOVE_FROM_FILL=ON the stale input is fully removed -- the only
reference handed to the trigger is the missing side's best bid in the step that first observed the first
fill (`patient_trigger_inputs` replaces the reference list; no such bid = no move trigger at all). The stale
`ww_ref_bid` is still STAMPED on the rows (unchanged code) but never read by the trigger.
Offline, SIMULATED: mechanism evidence only.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_maker_hybrid as MH
from tests import test_l5_btc5m_integrated_prod as IP
from tests import test_l5_btc5m_ww_open_taker as W
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401  (autouse fixture)

UP, DOWN = "UP", "DOWN"
ROWS = [(0.0, "0.3900", "0.4100"), (10.0, "0.2100", "0.2200"), (20.0, "0.1700", "0.1800")]
FILL_T = 18.0
BASE = dict(IP.LATS)
MOVE_ONLY = dict(IP.LATS, **{IP.MOVE: "ON"})
CANDIDATE = dict(IP.ALL)                              # patient wait 30 + move from fill + the rest


def run(tmp_path, mp, env, rows=ROWS, fills=((FILL_T, UP),)):
    def setup(sim):
        def venue_ends_the_first_attempt():
            v = sim.venue
            for oid in list(v.by_oid):
                if oid not in v.full and oid not in v.retired:
                    v.cancel(oid)
        sim.clock.at.append((9.0, venue_ends_the_first_attempt))
    return IP.prod_run(tmp_path, mp, rows, env, fill_at=list(fills), setup=setup)


def evals(sim):
    out = []
    for t, f in IP.fb(sim):
        ev = f.get("eval") or {}
        if "by_move" in ev:
            out.append((t, f.get("outcome"), ev.get("by_move"), ev.get("by_wait"), ev.get("moved_ticks"),
                        (f.get("patient") or {}).get("fill_ref_bid")))
    return out


def refs(sim):
    return {(r["side"], str(D(str(r["price"])).normalize())): r.get("ww_ref_bid")
            for r in sim.ex._ledger["orders"].values() if r.get("open_pair")}


def down_leg_events(sim):
    return [(e[0], e[1], e[3]) for e in sim.ev if e[2] == DOWN and e[1] >= 10]


def test_the_base_reproduces_the_incident(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, BASE)
    #: the second pair is stamped with the FIRST attempt's book (DOWN bid 0.59), not its own (0.78)
    assert refs(sim)[(DOWN, "0.73")] == refs(sim)[(DOWN, "0.55")] == "0.5900"
    t, outcome, by_move, by_wait, moved, _ref = evals(sim)[-1]
    assert (t, by_move, by_wait, moved) == (20.0, True, False, 23)  # 0.82 - 0.59, as live; the true move is 4
    assert evals(sim)[0][:5] == (18.0, "WAITING_MAKER", False, False, 19)
    #: at the step the DOWN bid reaches 0.82, 2 s after the fill: leg cancelled, crossed at 0.84
    (tk,) = W.takers(sim)
    assert D(str(tk["price"])) == D("0.84") and tk["side"] == DOWN
    assert down_leg_events(sim)[:3] == [("SEND", 10.0, "0.73"), ("CANCEL", 20.0, "0.73"), ("SEND", 20.0, "0.84")]


@pytest.mark.parametrize("env", [MOVE_ONLY, CANDIDATE], ids=["move_from_fill", "candidate_set"])
def test_with_move_from_fill_the_stale_reference_is_not_an_input_and_the_wait_governs(tmp_path, monkeypatch,
                                                                                       env):
    sim = run(tmp_path, monkeypatch, env)
    IP.invariants(sim)
    #: the stale stamp is still on the rows -- and is not what the trigger reads
    assert refs(sim)[(DOWN, "0.73")] == "0.5900"
    ev = evals(sim)
    assert ev and all(ref == "0.7800" for *_x, ref in ev)           # the DOWN bid when the fill was first seen
    assert {m for _t, _o, _bm, _bw, m, _r in ev} <= {0, 4}          # the true move: 0.78 -> 0.82
    assert all(bm is False for _t, _o, bm, _bw, _m, _r in ev)       # never a move trigger
    #: the minimum maker wait: no cancel of the resting DOWN leg, no taker, before first fill + 30 s
    (tk,) = W.takers(sim)
    t_taker = [e[1] for e in sim.ev if e[0] == "SEND" and e[5] is False][0]
    assert t_taker >= FILL_T + 30.0
    assert all(bw is False for t, _o, _bm, bw, _m, _r in ev if t < FILL_T + 30.0)
    assert [o for t, o, *_ in ev if t < FILL_T + 30.0] and all(
        o == "WAITING_MAKER" for t, o, *_ in ev if t < FILL_T + 30.0)
    legs = down_leg_events(sim)
    assert legs[0] == ("SEND", 10.0, "0.73")                         # original price, never re-priced
    assert legs[1][0] == "CANCEL" and legs[1][1] >= FILL_T + 30.0 and legs[1][2] == "0.73"
    #: and then by the wait, at the unchanged terms
    last = [x for x in ev if x[1] == "FILLED"][-1]
    assert (last[2], last[3]) == (False, True)
    IP.taker_terms(sim)


@pytest.mark.parametrize("env", [MOVE_ONLY, CANDIDATE], ids=["move_from_fill", "candidate_set"])
def test_a_genuine_twenty_tick_move_from_the_first_fill_book_still_releases_early(tmp_path, monkeypatch, env):
    """DOWN bid 0.78 at the fill -> 0.98 at 24 s: 20 ticks measured from the first-fill book. The move
    condition is met before the wait (whether the capped taker may then be sent is the unchanged cost check)."""
    rows = ROWS[:2] + [(24.0, "0.0100", "0.0200")]
    sim = run(tmp_path, monkeypatch, env, rows=rows)
    ev = [x for x in evals(sim) if x[0] >= 24.0]
    assert ev and ev[0][0] < FILL_T + 30.0
    assert (ev[0][2], ev[0][4], ev[0][5]) == (True, 20, "0.7800")
    #: nineteen ticks is not a move: the wait decides
    rows = ROWS[:2] + [(24.0, "0.0200", "0.0300")]
    sim = run(tmp_path, monkeypatch, env, rows=rows)
    assert all(bm is False and m <= 19 for t, _o, bm, _bw, m, _r in evals(sim) if t < FILL_T + 30.0)
    assert [e for e in sim.ev if e[0] == "SEND" and e[5] is False and e[1] < FILL_T + 30.0] == []


def test_the_trigger_inputs_never_carry_the_old_reference_with_the_switch_on():
    cfg = {"fb_wait_s": 30}
    stale = [D("0.59")]
    assert MH.patient_trigger_inputs(cfg, stale, wait_s=None, move_from_fill=True, fill_ref_bid=D("0.78"))[1] \
        == [D("0.78")]
    #: no first-fill reference: NO reference at all (no move trigger) -- never the stale one
    assert MH.patient_trigger_inputs(cfg, stale, wait_s=None, move_from_fill=True, fill_ref_bid=None)[1] == []
    #: switch off: untouched (the base's behaviour, byte for byte)
    out = MH.patient_trigger_inputs(cfg, stale, wait_s=None, move_from_fill=False, fill_ref_bid=D("0.78"))
    assert out[0] is cfg and out[1] is stale
    #: the wait can only be lengthened
    assert MH.patient_trigger_inputs(cfg, stale, wait_s=10, move_from_fill=True, fill_ref_bid=None)[0][
        "fb_wait_s"] == 30
