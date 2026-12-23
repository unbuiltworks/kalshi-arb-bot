"""ACCUMULATION CANDIDATE, END TO END (L5_BTC5M_WW_PAYOFF_SLOTS / L5_BTC5M_WW_FILL_REASSESS; default off).

The production runner + executor + the real proposer over the simulated venue, under the deployed behavioural
configuration (tests/test_l5_btc5m_integrated_prod harness: cheap ladder, lot complement ceiling 0.98,
completion payoff ACCUMULATION, retain budget 0.05, the integrated latency switches). One scripted window:

    opening pair 0.50 / 0.50  ->  UP falls to 0.10: two UP rungs (0.12 each) fill, 0.24 UP unmatched
    ->  REVERSAL at 120 s: UP 0.60 bid, DOWN 0.38 bid is now the cheap side

Offline, SIMULATED, scripted fills: mechanism evidence only -- never fill, latency or profit evidence.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_integrated_prod as IP
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests.btc5m_opening_trace import opening_trace
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401  (autouse fixture)

UP, DOWN = "UP", "DOWN"
SLOTS = {WW.PAYOFF_SLOTS_ENV: "ON"}
BOTH = {WW.PAYOFF_SLOTS_ENV: "ON", X.FILL_REASSESS_ENV: "ON"}
MODES = {"BASE": {}, "SLOTS": SLOTS, "BOTH": BOTH}
REVERSAL = [(0.0, "0.4800", "0.5000"), (20.0, "0.1000", "0.1200"), (120.0, "0.6000", "0.6200")]
NO_REVERSAL = [(0.0, "0.4800", "0.5000"), (20.0, "0.1000", "0.1200"), (70.0, "0.0300", "0.0500")]
OPEN = [(7.4, DOWN), (7.41, UP)]
TWO_RUNGS = OPEN + [(40.0, UP), (60.0, UP)]


def run(tmp_path, mp, mode, fills, rows=REVERSAL, loop=False, setup=None):
    env = dict(IP.ALL, **MODES[mode])
    if not loop:
        env.pop(LAT.EVENT_LOOP_ENV)

    def _setup(sim):
        #: at every POST: the ledger's inventory + EVERY outstanding order (this one included: it is claimed
        #: and reserved before the POST) against the lane's unchanged limits, in any subset of fills -- so
        #: also with no complement ever filling
        v, rs = sim.venue, sim.venue.submit
        sim.risk, sim.posts = [], []

        def submit(intent):
            st = sim.ex._profit_lock_state(F.M0)
            if st.get("ok") and intent.get("post_only") is True:
                rk = WW.subset_risk(st["qty"], st["cost"], st["pending"], sim.ex._winwin_limits())
                sim.risk.append((round(sim._t(), 2), rk["ok"], rk["breach"], len(st["pending"])))
            sim.posts.append((round(sim._t(), 2), intent["side"], D(str(intent["price"])),
                              D(str(intent["qty"]))))
            return rs(intent)
        v.submit = submit
        if setup:
            setup(sim)
    with mp.context() as m:
        for k in (WW.PAYOFF_SLOTS_ENV, X.FILL_REASSESS_ENV):
            m.delenv(k, raising=False)
        return IP.prod_run(tmp_path, m, rows, env, fill_at=fills, setup=_setup)


def ps_traces(sim):
    out = []
    for s in IP.steps(sim):
        t = ((s.get("winwin_dyn") or {}).get("cheap_ladder") or {}).get("payoff_slots")
        if t:
            out.append((s["t_in_window_s"], t))
    return out


def sends(sim, lo=0.0, hi=1e9, side=None):
    return [e for e in sim.ev if e[0] == "SEND" and lo <= e[1] < hi and (side is None or e[2] == side)]


def cancels(sim, lo=0.0, hi=1e9):
    return [e for e in sim.ev if e[0] == "CANCEL" and lo <= e[1] < hi]


def safe(sim):
    """What must hold in every accumulation scenario, switches on or off."""
    IP.invariants(sim, takers=0)                       # <= 2 live, reservation before every POST, nothing left
    assert sim.risk and all(ok for _t, ok, _b, _n in sim.risk), [r for r in sim.risk if not r[1]]
    assert all(n <= 2 for _t, _ok, _b, n in sim.risk)
    assert all(e[5] is True for e in sim.ev if e[0] == "SEND")          # maker only
    for _t, tr in ps_traces(sim):
        assert len(tr.get("selected") or ()) <= 2
        for ev in tr.get("selected") or ():
            if D(ev["new_qty"]) > 0:
                #: new exposure is never valued as if its complement were certain
                assert D(ev["complement_prob"]) < 1 and D(ev["value_no_complement_worst_usd"]) < 0


def payoff(sim):
    c = sum((D(str(sim.inv[s]["cost"])) for s in (UP, DOWN)), D("0"))
    return {s: D(str(sim.inv[s]["qty"])) - c for s in (UP, DOWN)}


# ---------------------------------------------------------------- switches off = the base
@pytest.mark.parametrize("env", [{WW.PAYOFF_SLOTS_ENV: ""}, {X.FILL_REASSESS_ENV: "on"},
                                 {X.FILL_REASSESS_ENV: "1", WW.PAYOFF_SLOTS_ENV: " "}])
def test_unset_or_misspelt_switches_change_no_order(tmp_path, monkeypatch, env):
    base = run(tmp_path, monkeypatch, "BASE", TWO_RUNGS)
    with monkeypatch.context() as m:
        m.setitem(MODES, "X", env)
        sim = run(tmp_path, m, "X", TWO_RUNGS)
    assert len(base.ev) > 8 and opening_trace(sim.ev) == opening_trace(base.ev) and ps_traces(sim) == []


# ---------------------------------------------------------------- reversal: the whole complement
class TestReversalRestoresTheWholeComplement:

    @pytest.mark.parametrize("loop", [False, True])
    def test_the_base_quotes_two_small_rungs_the_candidate_the_whole_complement_first(self, tmp_path,
                                                                                      monkeypatch, loop):
        base = run(tmp_path, monkeypatch, "BASE", TWO_RUNGS, loop=loop)
        sim = run(tmp_path, monkeypatch, "BOTH", TWO_RUNGS, loop=loop)
        safe(base)
        safe(sim)
        #: identical up to the reversal: 0.24 UP unmatched (two rungs at 0.10)
        assert opening_trace([e for e in sim.ev if e[1] < 120]) == opening_trace(
            [e for e in base.ev if e[1] < 120])
        assert sim.inv == base.inv and sim.inv[UP]["qty"] - sim.inv[DOWN]["qty"] == D("0.24")
        #: base: the ladder replaces the controller's 0.24 complement by 0.12 rungs
        assert [(e[3], e[4]) for e in sends(base, 120, 135, DOWN)] == [("0.38", "0.12"), ("0.33", "0.12")]
        #: candidate: the first place is the WHOLE complement at the touch, the second a rung
        assert [(e[3], e[4]) for e in sends(sim, 120, 135, DOWN)] == [("0.38", "0.24"), ("0.33", "0.12")]
        t, tr = [x for x in ps_traces(sim) if x[0] >= 120][0]
        first, second = tr["selected"]
        assert tr["why"] == "OK" and (first["price"], first["qty"], first["pairs_qty"], first["new_qty"]) == (
            "0.3800", "0.24", "0.24", "0.00")
        #: it locks a pair under the ceiling on its own (0.38 + 0.10 lot cost), nothing assumed
        assert D(first["locked_usd"]) == D("0.24") * (1 - D("0.38") - D("0.10")) and "complement_prob" not in first
        assert D(second["new_qty"]) == D("0.12") and D(second["complement_prob"]) < 1

    def test_the_restored_complement_fills_whole_and_nothing_is_complemented_twice(self, tmp_path, monkeypatch):
        sim = run(tmp_path, monkeypatch, "BOTH", TWO_RUNGS + [(150.0, DOWN)])
        safe(sim)
        assert (150.0, DOWN, "0.3800") == sim.filled[-1][:3]
        assert sim.inv[UP]["qty"] == sim.inv[DOWN]["qty"] == D("0.74")
        #: after it: no order of the complement's size again, and DOWN never runs ahead by more than a rung
        assert all(D(e[4]) <= D("0.12") for e in sends(sim, 150.5))
        assert payoff(sim)[UP] == payoff(sim)[DOWN] > D("0.17")

    def test_a_second_reversal_restores_the_other_sides_complement(self, tmp_path, monkeypatch):
        """UP rungs unmatched -> reversal -> the DOWN complement fills, then a DOWN rung fills (0.12 DOWN
        unmatched) -> the market reverses again (UP cheap): the UP complement for those 0.12 takes a place."""
        rows = REVERSAL + [(180.0, "0.3000", "0.3200")]
        fills = TWO_RUNGS + [(150.0, DOWN), (165.0, DOWN)]
        sim = run(tmp_path, monkeypatch, "BOTH", fills, rows=rows)
        safe(sim)
        assert sim.inv[DOWN]["qty"] - sim.inv[UP]["qty"] == D("0.12")
        up = sends(sim, 180, 210, UP)
        assert up and D(up[0][4]) == D("0.12")
        sel = [tr["selected"] for t, tr in ps_traces(sim) if 185 <= t < 210 and tr.get("selected")]
        assert sel and all(any(e["side"] == UP and D(e["pairs_qty"]) == D("0.12") for e in s_) for s_ in sel)

    def test_a_smaller_controller_complement_never_displaces_a_resting_order_that_pairs_as_much(
            self, tmp_path, monkeypatch):
        """FIXED HERE. 0.02 UP left unmatched; a 0.12 DOWN order rests at the touch (0.38). The controller's
        own complement is 0.01: restoring it took the 0.38 place (one order per price), so the resting 0.12
        was cancelled for a 0.01 order that pairs less. It is no longer restored in that case."""
        fills = TWO_RUNGS + [(150.0, DOWN, "0.10"), (170.0, DOWN)]
        sim = run(tmp_path, monkeypatch, "BOTH", fills)
        safe(sim)
        assert sim.inv[UP]["qty"] - sim.inv[DOWN]["qty"] == D("0.02")
        assert cancels(sim, 160, 209) == []
        assert all(D(e[4]) >= D("0.05") for e in sends(sim, 160, 209))


def test_payoff_slots_rule_a_restored_complement_needs_to_pair_more_than_the_ladders_order():
    from tests import test_l5_btc5m_accum_candidate as AC
    lots = {UP: [(D("0.02"), D("0.10"))], DOWN: []}
    out = [AC.rung("0.38", side=DOWN), AC.rung("0.33", side=DOWN)]
    got, tr = AC.slots(out, want=[AC.comp("0.38", "0.01")], up_bid="0.61", lots=lots, lot_ceiling="0.98")
    assert all(o.get("payoff_slot") is None for o in got) and (DOWN, "0.38", "0.12") in AC.sig(got)
    #: a complement that pairs MORE than the ladder's order at that price is still restored whole
    lots = {UP: [(D("0.24"), D("0.10"))], DOWN: []}
    got, tr = AC.slots(out, want=[AC.comp("0.38", "0.24")], up_bid="0.61", lots=lots, lot_ceiling="0.98")
    assert AC.sig(got)[0] == (DOWN, "0.38", "0.24") and got[0]["payoff_slot"] == "CONTROLLER_COMPLEMENT"
    #: and one priced ABOVE the ladder's best order is not stood in for by it
    got, tr = AC.slots([AC.rung("0.33", side=DOWN)], want=[AC.comp("0.38", "0.02")], up_bid="0.61",
                       lots={UP: [(D("0.02"), D("0.10"))], DOWN: []})
    assert (DOWN, "0.38", "0.02") in AC.sig(got)


# ---------------------------------------------------------------- partial and repeated fills
class TestPartialAndRepeatedFills:

    def cover(self, sim, t):
        """DOWN quantity resting just after t (orders sent and not cancelled / filled by then)."""
        live = {}
        for e in sim.ev:
            if e[1] > t:
                break
            if e[2] == DOWN:
                k = (e[3], e[4])
                live[k] = live.get(k, 0) + (1 if e[0] == "SEND" else -1)
        return sum((D(q) * n for (_p, q), n in live.items()), D("0"))

    def test_after_a_partial_fill_the_unmatched_remainder_stays_covered(self, tmp_path, monkeypatch):
        sim = run(tmp_path, monkeypatch, "BOTH", TWO_RUNGS + [(150.0, DOWN, "0.10")])
        safe(sim)
        assert sim.inv[UP]["qty"] - sim.inv[DOWN]["qty"] == D("0.14")
        #: within one step of the partial fill at least 0.14 DOWN rests again, at or under the touch
        assert self.cover(sim, 152.0) >= D("0.14")
        assert all(D(e[3]) <= D("0.38") for e in sends(sim, 150, 210, DOWN))

    @pytest.mark.xfail(strict=True, reason="KNOWN, NOT BUILT (owner: the partial-fill keep-remainder change "
                       "stays unbuilt): the 0.14 remainder is withdrawn and re-placed as 0.12 at the same price")
    def test_the_partially_filled_complement_keeps_its_queue_place(self, tmp_path, monkeypatch):
        sim = run(tmp_path, monkeypatch, "BOTH", TWO_RUNGS + [(150.0, DOWN, "0.10")])
        assert cancels(sim, 150, 155) == []

    @pytest.mark.parametrize("loop", [False, True])
    def test_repeated_partial_fills_never_overfill_and_stay_inside_the_limits(self, tmp_path, monkeypatch,
                                                                              loop):
        fills = TWO_RUNGS + [(150.0, DOWN, "0.10"), (156.0, DOWN, "0.05"), (162.0, DOWN, "0.05"),
                             (168.0, DOWN, "0.02"), (175.0, DOWN), (190.0, DOWN)]
        base = run(tmp_path, monkeypatch, "BASE", fills, loop=loop)
        sim = run(tmp_path, monkeypatch, "BOTH", fills, loop=loop)
        safe(base)
        safe(sim)
        lim = sim.ex._winwin_limits()
        assert lim == base.ex._winwin_limits() and sim.ex.max_live_orders == 2
        #: every fill is of an order the controller sent; DOWN never ends more than the hard unmatched limit
        #: ahead, and the worst outcome keeps the opening's locked profit less the 0.05 retain budget
        assert len(sim.filled) >= 8
        assert min(payoff(sim).values()) >= D("0.05") - D("0.05")
        assert min(payoff(sim).values()) >= min(payoff(base).values()) - D("0.05")


# ---------------------------------------------------------------- immediate reassessment after a fill
def racing(px, part=None, times=1):
    """The UP order resting at `px` fills (whole, or `part` of it) as it is cancelled: the fill is first seen
    by the cancel's exact-id re-read."""
    def setup(sim):
        v, rc = sim.venue, sim.venue.cancel
        left = [times]

        def cancel(oid, market_slug=None):
            it = v.by_oid[oid]
            if it["side"] == UP and D(str(it["price"])) == D(px) and oid not in v.full and left[0] > 0:
                left[0] -= 1
                if part is None:
                    v.fill_on_cancel.add(oid)
                else:
                    v.fill(oid, D(part))
            return rc(oid, market_slug)
        v.cancel = cancel
    return setup


class TestFillReassess:
    """At 40 s the first UP rung (0.10) fills; the step withdraws the second (0.05) to re-plan -- and that one
    fills as it is cancelled."""
    FILLS = OPEN + [(40.0, UP)]

    def test_a_fill_booked_by_a_confirmed_cancel_is_acted_on_in_the_same_step(self, tmp_path, monkeypatch):
        off = run(tmp_path, monkeypatch, "SLOTS", self.FILLS, setup=racing("0.05"))
        on = run(tmp_path, monkeypatch, "BOTH", self.FILLS, setup=racing("0.05"))
        safe(off)
        safe(on)
        assert off.inv == on.inv and on.inv[UP]["qty"] - on.inv[DOWN]["qty"] == D("0.24")
        #: the same orders, five seconds earlier: the complement for BOTH lots (0.24), then the next rung
        want = [(DOWN, "0.88", "0.24"), (UP, "0.1", "0.07")]
        assert [tuple(e[2:5]) for e in sends(off, 40, 60)] == want and sends(off, 40, 60)[0][1] == 45.0
        assert [tuple(e[2:5]) for e in sends(on, 40, 60)] == want and sends(on, 40, 60)[0][1] == 40.0
        #: after the cancel, never before it
        i_c = on.ev.index(cancels(on, 40, 41)[0])
        assert all(on.ev.index(e) > i_c for e in sends(on, 40, 41))

    def test_a_partial_fill_booked_by_the_cancel_is_complemented_at_once_for_what_filled(self, tmp_path,
                                                                                        monkeypatch):
        on = run(tmp_path, monkeypatch, "BOTH", self.FILLS, setup=racing("0.05", "0.05"))
        safe(on)
        assert on.inv[UP]["qty"] - on.inv[DOWN]["qty"] == D("0.17")
        first = sends(on, 40, 41)[0]
        assert tuple(first[1:5]) == (40.0, DOWN, "0.88", "0.17")

    def test_one_re_entry_per_step_and_the_event_loop_changes_nothing_about_it(self, tmp_path, monkeypatch):
        on = run(tmp_path, monkeypatch, "BOTH", self.FILLS, setup=racing("0.05"), loop=True)
        safe(on)
        assert [tuple(e[2:5]) for e in sends(on, 40, 41)] == [(DOWN, "0.88", "0.24"), (UP, "0.1", "0.07")]
        assert len(cancels(on, 40, 41)) == 1

    def test_a_cancel_not_yet_confirmed_is_never_followed_by_a_placement(self, tmp_path, monkeypatch):
        """0.05 of the rung fills as it is cancelled and the venue shows the rest open for three more reads:
        the fill is booked, but nothing is placed until the cancel is confirmed terminal."""
        with monkeypatch.context() as m:
            real = IP.prod_run
            m.setattr(IP, "prod_run", lambda *a, **k: real(*a, **dict(k, cancel_lag=3)))
            on = run(tmp_path, m, "BOTH", self.FILLS, setup=racing("0.05", "0.05"))
        #: (not `safe`: with this lag the harness never confirms the window's LAST cancel, base included)
        assert all(ok for _t, ok, _b, _n in on.risk) and on.live_max[0] <= 2 and on.resv_short == 0
        assert sends(on, 40, 41) == [] and on.inv[UP]["qty"] - on.inv[DOWN]["qty"] == D("0.17")
        assert sends(on, 41, 70)[0][2:5] == [DOWN, "0.88", "0.17"]
        assert on.ev.index(sends(on, 41, 70)[0]) > on.ev.index(cancels(on, 40, 41)[0])

    def test_the_opening_keeps_its_own_timing(self, tmp_path, monkeypatch):
        """Before both opening lots are held the rule does not apply: the opening's missing leg and its
        fallback are the base's, event for event."""
        base = run(tmp_path, monkeypatch, "BASE", [(7.4, DOWN)], rows=IP.FLAT)
        on = run(tmp_path, monkeypatch, "BOTH", [(7.4, DOWN)], rows=IP.FLAT)
        assert opening_trace(on.ev) == opening_trace(base.ev) and len(base.ev) > 2


# ---------------------------------------------------------------- no complement is ever assumed
class TestNoComplementIsAssumed:

    @pytest.mark.parametrize("mode", ["BASE", "BOTH"])
    def test_when_the_complement_never_fills_the_loss_is_inside_the_existing_bounds(self, tmp_path,
                                                                                    monkeypatch, mode):
        """UP keeps falling after two UP rungs filled; the DOWN complement rests and never fills."""
        sim = run(tmp_path, monkeypatch, mode, TWO_RUNGS + [(90.0, UP), (110.0, UP), (130.0, UP)],
                  rows=NO_REVERSAL)
        safe(sim)
        assert sim.inv[UP]["qty"] - sim.inv[DOWN]["qty"] == D("0.24")       # no further UP was bought
        assert sends(sim, 61, 400, UP) == []
        #: DOWN wins = every unmatched UP contract is worth nothing: still inside the 0.05 retain budget
        assert payoff(sim)[DOWN] >= D("0.05") - D("0.05")
        lim = sim.ex._winwin_limits() or WW.TWO_SIDED_LIMITS
        un = D("0.24") * D(str(sim.inv[UP]["cost"])) / D(str(sim.inv[UP]["qty"]))
        assert un <= WW.bound_limits(sim.ex._winwin_limits())["unmatched_usd"] and lim is not None

    def test_the_candidate_buys_nothing_the_base_would_not_in_this_shape(self, tmp_path, monkeypatch):
        fills = TWO_RUNGS + [(90.0, UP), (110.0, UP), (130.0, UP)]
        base = run(tmp_path, monkeypatch, "BASE", fills, rows=NO_REVERSAL)
        sim = run(tmp_path, monkeypatch, "BOTH", fills, rows=NO_REVERSAL)
        assert sim.inv == base.inv and opening_trace(sim.ev) == opening_trace(base.ev)


@pytest.mark.parametrize("mode", ["SLOTS", "BOTH"])
@pytest.mark.parametrize("loop", [False, True])
def test_two_places_only_and_every_post_inside_the_limits_in_every_script(tmp_path, monkeypatch, mode, loop):
    for rows, fills in ((REVERSAL, TWO_RUNGS + [(150.0, DOWN, "0.10"), (170.0, DOWN)]),
                        (REVERSAL + [(180.0, "0.3000", "0.3200")], TWO_RUNGS + [(150.0, DOWN), (165.0, DOWN)]),
                        (NO_REVERSAL, TWO_RUNGS)):
        sim = run(tmp_path, monkeypatch, mode, fills, rows=rows, loop=loop)
        safe(sim)
        assert sim.live_max[0] <= 2 and sim.side_live_max[0] <= 2
