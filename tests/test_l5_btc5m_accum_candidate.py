"""ACCUMULATION CANDIDATE (all default off; every switch unset = byte-identical behaviour).

  L5_BTC5M_WW_PAYOFF_SLOTS    one payoff evaluation admits and ranks the orders that take the two live places
  L5_BTC5M_WW_FILL_REASSESS   a fill booked by a confirmed cancel is acted on in the same step
  L5_BTC5M_ACCUM_SPLIT_LOG    settlement record: opening / accumulation, matched / residual, fees (log only)

Unit tests of the pure rules, then whole sessions on the SIMULATED venue of the cheap-ladder tests (recorded
openings; `through` fills are a what-if, never a result). Nothing here is evidence of profit.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_accum_split as AS
from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_cheap_ladder as L
from tests import test_l5_btc5m_lot_complement as LC
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_ww_open_taker as T

UP, DOWN = "UP", "DOWN"
PS = WW.payoff_slots_config({WW.PAYOFF_SLOTS_ENV: "ON"})
OPEN_PAIR = [{"qty": D("0.5"), "cost_per_pair": D("0.98")}]          # locked matched profit 0.01


def rung(px, qty="0.12", side=UP, cls="NEW_EXPOSURE"):
    return {"side": side, "price": D(px), "qty": D(qty), "post_only": True, "kind": "LADDER_RUNG",
            "class": cls}


def comp(px, qty, side=DOWN, kind="COMPLEMENT"):
    return {"side": side, "price": D(px), "qty": D(qty), "post_only": True, "kind": kind}


def slots(out, *, want=(), up_bid="0.20", lots=None, own=(), t=60, ps=PS, fits=None, n=2, fee="0",
          lot_ceiling=None, pairs=OPEN_PAIR, qty=None):
    lots = lots or {UP: [], DOWN: []}
    qty = qty or {s: D("0.5") + sum((q for q, _ in lots[s]), D("0")) for s in (UP, DOWN)}
    cost = {UP: D("0.24"), DOWN: D("0.25")}
    c = L.cfg()
    c["last_add_s"] = D("210")
    return WW.payoff_slots(want=list(want), out=list(out), qty=qty, cost=cost, pending=[], own=list(own),
                           book=L.book(up_bid), t_in_window_s=t, cfg=c, fee=D(fee), slots=n,
                           open_lots=lots, pairs=pairs, fits=fits or (lambda o: True), ps=ps,
                           lot_ceiling=None if lot_ceiling is None else D(lot_ceiling))


def sig(out):
    return [(o["side"], str(o["price"]), str(o["qty"])) for o in out]


# ------------------------------------------------------------------ switch
def test_switch_parses_fail_closed():
    f = lambda v: WW.payoff_slots_config({WW.PAYOFF_SLOTS_ENV: v})
    assert WW.payoff_slots_config({}) is None and f("") is None and f("  ") is None
    assert f("ON") == WW.PAYOFF_SLOTS_DEFAULT and f("ON")["base_usd"] is None
    got = f('{"complement_fill": "0.4", "base_usd": "0.03", "locked_frac": 0.5}')
    assert (got["complement_fill"], got["base_usd"], got["locked_frac"]) == (D("0.4"), D("0.03"), D("0.5"))
    for bad in ("on", "YES", "1", "{", "[]", '{"x": 1}', '{"complement_fill": 2}', '{"ceiling": "1.00"}',
                '{"max_gap_ticks": 0}', '{"base_usd": -1}', '{"complement_fill": true}',
                '{"time_ref_s": null}'):
        assert f(bad) == WW.INVALID, bad


# ---------------------------------------------- the evaluation, by loss shape
def test_healthy_ladder_is_left_exactly_as_it_is():
    """Flat ledger, early, complement one tick away: both rungs keep their places (asymmetric accumulation
    is allowed; a rung lowers the worst case and is still admitted)."""
    out = [rung("0.20"), rung("0.15")]
    got, tr = slots(out)
    assert got is not None and sig(got) == sig(out) and tr["why"] == "UNCHANGED"
    for ev in tr["selected"]:
        assert D(ev["value_no_complement_worst_usd"]) < 0 < D(ev["new_exposure_value_usd"])
        assert D(ev["complement_prob"]) < 1                 # a complement is never assumed certain
    #: the whole inventory under both outcomes, before and if everything fills
    assert set(tr["payoff_now"]) == set(tr["payoff_all_fill"]) == {UP, DOWN}
    assert D(tr["payoff_all_fill"][DOWN]) < D(tr["payoff_now"][DOWN])


def test_shape1_no_more_rungs_on_a_side_whose_held_lots_cannot_be_complemented():
    """0.75 UP bought at ~0.14 unmatched, UP now 0.05 bid / DOWN 0.94 bid: the complement for the held lots
    is capped at 0.84, ten ticks under the DOWN bid. More UP is not added; the DOWN complement keeps its place."""
    lots = {UP: [(D("0.75"), D("0.14"))], DOWN: []}
    c = comp("0.84", "0.75")
    got, tr = slots([c, rung("0.05")], up_bid="0.05", lots=lots)
    assert sig(got) == sig([c]) and tr["why"] == "OK"
    assert tr["unmatched"][UP]["backlog_gap_ticks"] == "10" and tr["dropped"][0]["why"] == "NEW_EXPOSURE_VALUE"
    #: the market comes back (DOWN bid 0.85, one tick over the cap): the rung is admitted again
    got, tr = slots([comp("0.84", "0.75"), rung("0.14")], up_bid="0.14", lots=lots)
    assert len(got) == 2 and tr["why"] == "UNCHANGED"


def test_shape3_reversal_restores_the_controllers_whole_complement_ahead_of_a_rung():
    """UP rungs (0.75 at 0.14) unmatched, then the market reverses: UP 0.60, DOWN 0.39 is the cheap side.
    The ladder had replaced the controller's DOWN complement (0.75) by two 0.12 rungs. The complement locks
    0.75 * (1 - 0.39 - 0.14) and takes the first place; a rung keeps the second as new exposure."""
    lots = {UP: [(D("0.75"), D("0.14"))], DOWN: []}
    ctrl = comp("0.30", "0.75")
    out = [rung("0.39", side=DOWN, cls="COMPLEMENT"), rung("0.34", side=DOWN, cls="COMPLEMENT")]
    got, tr = slots(out, want=[ctrl], up_bid="0.60", lots=lots, lot_ceiling="0.98")
    assert sig(got) == [(DOWN, "0.39", "0.75"), (DOWN, "0.34", "0.12")] and tr["why"] == "OK"
    assert got[0]["payoff_slot"] == "CONTROLLER_COMPLEMENT" and got[0]["kind"] == "COMPLEMENT"
    assert got[1]["class"] == "NEW_EXPOSURE"
    assert D(tr["selected"][0]["locked_usd"]) == D("0.75") * (1 - D("0.39") - D("0.14"))
    #: without the lot ceiling the controller's own price is used, never a higher one
    #: (the rungs nearer the touch pair first, so they keep both places)
    got, tr = slots(out, want=[ctrl], up_bid="0.60", lots=lots)
    assert sig(got) == sig(out) and tr["why"] == "UNCHANGED"
    assert (DOWN, "0.30", "0.75") in sig(slots(out, want=[ctrl], up_bid="0.60", lots=lots, n=3)[0])
    #: never restored as a pair above 1 all-in
    dear = {UP: [(D("0.75"), D("0.70"))], DOWN: []}
    got, tr = slots(out, want=[comp("0.39", "0.75")], up_bid="0.60", lots=dear)
    assert all(o.get("payoff_slot") is None for o in got)


def test_only_one_place_goes_to_the_better_candidate():
    lots = {UP: [(D("0.24"), D("0.14"))], DOWN: []}
    c = comp("0.80", "0.24")
    got, tr = slots([rung("0.14"), c], up_bid="0.14", lots=lots, n=1)
    assert sig(got) == sig([c])                               # locks 0.24 * 0.06; the rung's value is smaller


def test_late_in_the_accumulation_phase_new_exposure_stops_but_complements_stay():
    lots = {DOWN: [(D("0.12"), D("0.70"))], UP: []}
    out = [rung("0.20", cls="COMPLEMENT"), rung("0.15")]
    assert len(slots(out, lots=lots, t=60)[0]) == 2
    got, tr = slots(out, lots=lots, t=205)                    # 5 s before last_add: no time to complement
    assert sig(got) == [(UP, "0.20", "0.12")] and tr["dropped"][0]["why"] == "NEW_EXPOSURE_VALUE"


def test_an_order_is_cut_to_the_part_that_pairs():
    lots = {DOWN: [(D("0.05"), D("0.70"))], UP: []}
    got, tr = slots([rung("0.20")], lots=lots, t=205)
    assert sig(got) == [(UP, "0.20", "0.05")] and got[0]["payoff_cut"] == "NEW_EXPOSURE_VALUE"


def test_optional_profit_budget_bounds_unmatched_cost_by_locked_matched_profit():
    """base_usd / locked_frac (unset by default): at-risk cost of unmatched inventory per side stays within
    base + frac * locked matched profit. Here 0.03 + 0.5 * 0.01 = 0.035: one 0.12 rung at 0.20 (0.024) fits,
    the second (0.018 more) does not."""
    ps = WW.payoff_slots_config({WW.PAYOFF_SLOTS_ENV: '{"base_usd": "0.03", "locked_frac": "0.5"}'})
    got, tr = slots([rung("0.20"), rung("0.15")], ps=ps)
    assert sig(got) == [(UP, "0.20", "0.12")] and tr["budget_usd"] == "0.0350"
    assert tr["dropped"][0]["why"] == "PROFIT_BUDGET"
    #: held unmatched cost counts first: 0.21 * 0.14 = 0.0294 leaves no room for a rung
    lots = {UP: [(D("0.21"), D("0.14"))], DOWN: []}
    c = comp("0.80", "0.21")
    got, _ = slots([c, rung("0.14")], up_bid="0.14", lots=lots, ps=ps)
    assert sig(got) == sig([c])
    #: default: no such budget; only the caller's whole-set check bounds the worst case
    assert slots([rung("0.20"), rung("0.15")])[1]["budget_usd"] is None


def test_the_callers_whole_set_check_always_decides():
    out = [rung("0.20"), rung("0.15")]
    #: the ladder's own result does not pass: returned untouched (the rule never substitutes its own view)
    got, tr = slots(out, fits=lambda o: False)
    assert got == out and tr["why"] == "BASELINE_NOT_FIT_UNCHANGED"
    #: a restored complement that does not fit is not placed
    lots = {UP: [(D("0.75"), D("0.14"))], DOWN: []}
    base = [rung("0.39", side=DOWN, cls="COMPLEMENT")]
    fits = lambda o: all(x["qty"] <= D("0.12") for x in o)
    got, tr = slots(base, want=[comp("0.30", "0.75")], up_bid="0.60", lots=lots, fits=fits)
    assert sig(got) == sig(base) and any(d["why"] == "DOES_NOT_FIT" for d in tr["dropped"])
    #: every returned set passed the check, and never more orders than places
    seen = []
    got, _ = slots(out + [rung("0.10")], n=2, fits=lambda o: seen.append(list(o)) or True)
    assert len(got) == 2 and [sig(s) for s in seen if sig(s) == sig(got)]


def test_never_adds_notional_the_controller_did_not_propose():
    """Every order returned is one of the ladder's (same or smaller quantity) or the controller's own
    complement, at most the unmatched quantity."""
    lots = {UP: [(D("0.30"), D("0.14"))], DOWN: []}
    out = [rung("0.39", side=DOWN, cls="COMPLEMENT"), rung("0.34", side=DOWN, cls="COMPLEMENT")]
    got, _ = slots(out, want=[comp("0.30", "0.75")], up_bid="0.60", lots=lots, lot_ceiling="0.98")
    assert got[0]["qty"] == D("0.30") and all(o["qty"] <= D("0.30") for o in got)
    assert all(o["post_only"] is True and o["price"] <= D("0.39") for o in got)


def test_not_applied_before_the_opening_or_without_a_book():
    out = [rung("0.20")]
    assert slots(out, qty={UP: D("0.5"), DOWN: D("0.2")})[1]["why"] == "OPENING_NOT_ESTABLISHED"
    got, tr = WW.payoff_slots(want=[], out=out, qty={UP: D("1"), DOWN: D("1")}, cost={UP: D("0"), DOWN: D("0")},
                              pending=[], own=[], book=None, t_in_window_s=10, cfg=L.cfg(), fee=D("0"),
                              slots=2, open_lots={}, pairs=[], fits=lambda o: True, ps=PS)
    assert got is out and tr["why"] == "BOOK_OR_TIME_UNREADABLE"


# ------------------------------------------------------- accumulation split
def lot(i, side, qty, px, fee="0"):
    return {"id": "o%02d" % i, "side": side, "qty": D(qty), "cost": D(qty) * D(px), "fee": D(fee), "t": "%02d" % i}


def test_split_lines_add_up_once():
    lots = [lot(1, UP, "0.5", "0.48"), lot(2, DOWN, "0.5", "0.50", fee="0.01"),      # opening pair at 0.98
            lot(3, UP, "0.12", "0.20"), lot(4, DOWN, "0.12", "0.75"),               # one rung complemented
            lot(5, UP, "0.24", "0.14")]                                             # never complemented
    r = AS.split(lots, False, "0.5")
    assert r["ok"] and r["rule"] == AS.RULE and r["provisional"] is False
    assert (r["opening_matched"]["qty"], r["opening_matched"]["pnl_usd"]) == ("0.5", "0.0100")
    assert (r["accumulation_matched"]["qty"], r["accumulation_matched"]["pnl_usd"]) == ("0.12", "0.0060")
    assert r["opening_residual"]["qty"] == "0" and r["opening_residual"]["pnl_usd"] == "0.0000"
    assert r["accumulation_residual"]["by_side"][UP] == {"qty": "0.24", "cost_usd": "0.0336"}
    assert r["accumulation_residual"]["pnl_usd"] == "-0.0336" and r["fees_usd"] == "0.0100"
    assert r["matched_profit_usd"] == "0.0160" and r["matched_profit_lost_to_residual_usd"] == "0.0160"
    assert r["matched_profit_lost_share"] == "1.0000"
    assert r["accumulation_vs_opening"]["matched_qty_ratio"] == "0.2400"
    assert r["accumulation_vs_opening"]["accumulation_pair_cost"] == "0.9500"
    #: nothing twice: the four lines less fees are redemption - cost - fees
    qty = {s: sum(l["qty"] for l in lots if l["side"] == s) for s in (UP, DOWN)}
    cost = sum(l["cost"] for l in lots)
    assert D(r["net_usd"]) == qty[DOWN] - cost - D("0.01") == D("-0.0276")
    #: the other outcome: the same residual wins
    w = AS.split(lots, True, "0.5")
    assert w["accumulation_residual"]["pnl_usd"] == "0.2064" and w["matched_profit_lost_to_residual_usd"] == "0.0000"
    assert D(w["net_usd"]) == qty[UP] - cost - D("0.01")


def test_split_one_sided_opening_and_unsettled():
    r = AS.split([lot(1, UP, "0.5", "0.48"), lot(2, DOWN, "0.2", "0.50")], True, "0.5")
    assert r["opening_matched"]["qty"] == "0.2" and r["opening_residual"]["by_side"][UP]["qty"] == "0.3"
    assert r["accumulation_matched"]["qty"] == "0" and r["accumulation_vs_opening"]["accumulation_pair_cost"] is None
    p = AS.split([lot(1, UP, "0.5", "0.48")], None, "0.5")
    assert p["provisional"] and p["net_usd"] is None and p["opening_residual"]["pnl_usd"] is None
    assert p["matched_profit_lost_to_residual_usd"] is None
    assert AS.split([], "yes", "0.5") == {"ok": False, "reason": "OUTCOME_UNREADABLE"}
    assert AS.split([], True, None)["reason"] == "OPEN_QTY_UNREADABLE"
    assert AS.split([dict(lot(1, UP, "0.5", "0.4"), fee=None)], True, "0.5")["reason"] == "LOT_UNREADABLE"


# -------------------------------------------------------- the whole session
def on(**kw):
    return dict(LC.on("0.98"), **kw)


def traces(sim):
    out = []
    for st in sim.steps():
        t = ((st.get("winwin_dyn") or {}).get("cheap_ladder") or {}).get("payoff_slots")
        if t:
            out.append(t)
    return out


@pytest.mark.parametrize("name", sorted(L.TAKER))
@pytest.mark.parametrize("through", [False, True])
def test_switches_unset_are_the_previous_candidate_exactly(tmp_path, monkeypatch, name, through):
    a = L.run(tmp_path, monkeypatch, name, LC.on("0.98"), through)
    b = L.run(tmp_path, monkeypatch, name, on(**{WW.PAYOFF_SLOTS_ENV: "", X.FILL_REASSESS_ENV: "",
                                                X.ACCUM_SPLIT_ENV: ""}), through)
    assert a.ev == b.ev and traces(a) == traces(b) == []
    #: anything but the exact spelling is off too
    c = L.run(tmp_path, monkeypatch, name, on(**{X.FILL_REASSESS_ENV: "yes", X.ACCUM_SPLIT_ENV: "1"}), through)
    assert a.ev == c.ev
    assert "accum_split" not in a.ex.settlement_arithmetic(F.M0, True)


@pytest.mark.parametrize("name", sorted(L.TAKER))
def test_invalid_params_leave_the_ladder_result_and_say_so(tmp_path, monkeypatch, name):
    a = L.run(tmp_path, monkeypatch, name, LC.on("0.98"), True)
    b = L.run(tmp_path, monkeypatch, name, on(**{WW.PAYOFF_SLOTS_ENV: "yes"}), True)
    assert a.ev == b.ev and traces(b) and all(t == {"on": False, "why": "PARAMS_INVALID_OFF"} for t in traces(b))


@pytest.mark.parametrize("name", sorted(L.TAKER))
def test_without_the_ladder_the_switch_does_nothing(tmp_path, monkeypatch, name):
    a = L.run(tmp_path, monkeypatch, name, L.ENV, True)
    b = L.run(tmp_path, monkeypatch, name, dict(L.ENV, **{WW.PAYOFF_SLOTS_ENV: "ON"}), True)
    assert a.ev == b.ev


@pytest.mark.parametrize("name", sorted(L.TAKER))
@pytest.mark.parametrize("through", [False, True])
@pytest.mark.parametrize("ps", ["ON", '{"base_usd": "0.03", "locked_frac": "0.5"}'])
def test_session_stays_inside_every_limit_and_only_tightens(tmp_path, monkeypatch, name, through, ps):
    base = L.run(tmp_path, monkeypatch, name, LC.on("0.98"), through)
    sim = L.run(tmp_path, monkeypatch, name, on(**{WW.PAYOFF_SLOTS_ENV: ps, X.FILL_REASSESS_ENV: "ON",
                                                  X.ACCUM_SPLIT_ENV: "ON"}), through)
    assert traces(sim) and L.never_slot_bound(sim)
    assert sim.ex.max_live_orders == base.ex.max_live_orders == 2 and sim.limits == base.limits
    #: the opening and its one taker order are the baseline's, event for event; everything after is post-only
    i = sim.ev.index(L.TAKER[name])
    assert sim.ev[:i + 1] == base.ev[:i + 1] and len(T.takers(sim)) == 1
    assert all(e[5] is True for e in sim.ev[i + 1:] if e[0] == "SEND")
    #: never more than two orders proposed, every changed set priced by the trace
    for t in traces(sim):
        assert len(t.get("selected", [])) <= 2
        for ev in t.get("selected", []):
            if D(ev["new_qty"]) > 0:
                assert D(ev["complement_prob"]) < 1 and D(ev["value_no_complement_worst_usd"]) < 0
    #: the loss-opening budget (0.05) still bounds what the accumulation can give back
    open_floor = min(LC.payoff(L.run(tmp_path, monkeypatch, name, L.ENV)).values())
    assert min(LC.payoff(sim).values()) >= min(open_floor, min(LC.payoff(base).values())) - D("0.05")
    #: the split is in the settlement record, and its lines are redemption - cost, once
    assert "accum_split" not in sim.ex.settlement_arithmetic(F.M0, True)       # switch read at call time
    monkeypatch.setenv(X.ACCUM_SPLIT_ENV, "ON")
    for outcome in (True, False):
        r = sim.ex.settlement_arithmetic(F.M0, outcome)
        sp = r["accum_split"]
        assert sp["ok"] and sp["provisional"] is False
        cost = sum(sim.inv[s_]["cost"] for s_ in (UP, DOWN))
        assert abs(D(sp["net_usd"]) - (D(str(r["redemption_total"])) - cost)) <= D("0.0002")
        assert D(sp["opening_matched"]["qty"]) == D("0.5")
    #: what the switches did in this simulated session (a what-if on a simulated venue, never a result)
    print("ACCUM_CANDIDATE_SIM", name, through, ps, "changed_steps",
          sum(1 for t in traces(sim) if t.get("why") == "OK"), "of", len(traces(sim)),
          "payoff base", {k: str(v) for k, v in LC.payoff(base).items()},
          "cand", {k: str(v) for k, v in LC.payoff(sim).items()},
          "reassess", sum(1 for st in sim.steps() if "same_cycle_replace" in (st.get("winwin_dyn") or {})))


# ------------------------------------------------------------- fill reassess
def _ex(up="0.62", down="0.5", ledger_ok=True, halted=None, reentered=False):
    import types
    return types.SimpleNamespace(_c6_reentered=reentered, _ledger_ok=ledger_ok, halted_reason=halted,
                                 _ledger={"inventory": {F.M0: {UP: {"qty": up}, DOWN: {"qty": down}}}})


def _ok(ex, sc=None, fills=1):
    return X.Btc5mExecutor._fill_reassess_ok(ex, sc or {"ok": True, "fills0": 0}, {"fills": [object()] * fills},
                                             F.M0)


def test_fill_reassess_only_with_the_exact_switch_and_every_precondition(monkeypatch):
    monkeypatch.delenv(X.FILL_REASSESS_ENV, raising=False)
    assert _ok(_ex()) is False                                   # unset: off before anything is read
    for v in ("on", "1", "YES", " "):
        monkeypatch.setenv(X.FILL_REASSESS_ENV, v)
        assert _ok(_ex()) is False
    monkeypatch.setenv(X.FILL_REASSESS_ENV, "ON")
    assert _ok(_ex()) is True                                    # confirmed cancels + a fill booked by them
    assert _ok(_ex(), fills=0) is False                          # no fill: the same-cycle rule's own case
    assert _ok(_ex(), sc={"ok": False, "fills0": 0}) is False    # a cancel not confirmed terminal
    assert _ok(_ex(reentered=True)) is False                     # one re-entry per step
    assert _ok(_ex(ledger_ok=False)) is False and _ok(_ex(halted="X")) is False
    assert _ok(_ex(down="0")) is False                           # opening not established: its own timing


def test_fill_reassess_leaves_the_same_cycle_rule_as_it_is(monkeypatch):
    """The existing rule is not edited: with a fill booked it still refuses, whatever the new switch says."""
    from src import l5_btc5m_c6_timing as C6
    monkeypatch.setenv(C6.SAME_CYCLE_ENV, "ON")
    monkeypatch.setenv(X.FILL_REASSESS_ENV, "ON")
    ex = _ex()
    assert X.Btc5mExecutor._same_cycle_ok(ex, {"ok": True, "fills0": 0}, {"fills": [1]}) is False
    assert X.Btc5mExecutor._same_cycle_ok(ex, {"ok": True, "fills0": 0}, {"fills": []}) is True
