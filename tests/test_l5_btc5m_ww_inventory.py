"""WIN-WIN INVENTORY PLANNER (src/l5_btc5m_ww_inventory.py; L5_BTC5M_WW_INVENTORY, default OFF): unit tests of the
payoff-vector admission and scenario tests on the e2e acceptance harness (SIMULATED; mechanism only; not venue
evidence; no economic edge asserted).

Live reference sequences (campaign C103, release c2c8bb95; prices only, no account data):
  18:30Z  opening pair 0.95 (+0.025 locked); an independent cycle UP 0.36 / DOWN 0.59 x 0.5; UP filled, DOWN never;
          settled -0.155.
  18:55Z  opening complete; a cycle UP 0.45 / DOWN 0.50 x 0.5; UP filled, DOWN 0.50 -> 0.53 never; settled -0.20.
  18:40Z  clean: three pairs, +0.045.
The harness reproduces the PRICES of these sequences on its 5 s wake grid, not the live timing; the opening prices
of 18:55Z are not in the task record and are taken as 0.47 / 0.48 (a 0.95 pair, as in 18:30Z)."""
from __future__ import annotations

import json
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_completion_priority as CP
from src import l5_btc5m_cycle_profit_guard as CG
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_winwin_seed as WWS
from src import l5_btc5m_ww_inventory as WWI
from tests import l5_btc5m_e2e_acceptance_harness as E

UP, DN = "UP", "DOWN"
Z = D("0")
#: as live at c2c8bb95 (C103): opening state machine ON, cycle guard LATE 150
LIVE = {MH.OPEN_STATES_ENV: "ON", CG.GUARD_ENV: "ON", CG.MODE_ENV: "LATE", CG.LATE_ENV: "150"}
STRICT = {}
STRICT_HOLD = {"hold_ticks": 3}
B05_HOLD = {"risk_budget_usd": "0.05", "clip_frac": "0.5", "hold_ticks": 3}
B15_HOLD = {"risk_budget_usd": "0.15", "clip_frac": "0.34", "hold_ticks": 3}
SETTINGS = {"STRICT": STRICT, "STRICT_HOLD": STRICT_HOLD, "B05_HOLD": B05_HOLD, "B15_HOLD": B15_HOLD}


def _env(params=None, **kw):
    e = dict(LIVE, **{WWI.ENV: "ON"})
    if params is not None:
        e[WWI.PARAMS_ENV] = json.dumps(params)
    e.update(kw)
    return e


def _cfg(params=None):
    c = WWI.config(_env(params))
    assert c not in (None, WWI.INVALID)
    return c


# ------------------------------------------------------------------ switch and params (fail closed)
@pytest.mark.parametrize("val", [None, "", "on", "YES", " ON", "ON ", "1", "true"])
def test_off_unless_exactly_on(val):
    env = {} if val is None else {WWI.ENV: val}
    assert not WWI.on(env) and WWI.config(env) is None


def test_defaults_never_give_back_locked_profit():
    c = WWI.config({WWI.ENV: "ON"})
    assert c["retain"] == 0 and c["risk_budget_usd"] == 0 and c["clip_max_qty"] == D("0.25")
    assert c == WWI.config({WWI.ENV: "ON", WWI.PARAMS_ENV: "{}"})


@pytest.mark.parametrize("raw", [
    "not json", "[]", '{"unknown": 1}', '{"retain": "1.5"}', '{"retain": "-0.1"}', '{"risk_budget_usd": "0.41"}',
    '{"risk_budget_usd": "0.005"}', '{"clip_frac": "0"}', '{"clip_frac": "1.01"}', '{"clip_max_qty": "0.51"}',
    '{"clip_max_qty": "0"}', '{"add_ticks": 6}', '{"add_ticks": "2"}', '{"ladder_step": 0}', '{"hold_ticks": 11}',
    '{"min_remaining_s": 301}', '{"max_adds": 0}', '{"max_adds": true}', '{"retain": "NaN"}', '{"retain": true}'])
def test_invalid_params_are_invalid(raw):
    assert WWI.config({WWI.ENV: "ON", WWI.PARAMS_ENV: raw}) == WWI.INVALID


def test_params_cannot_reach_past_the_fixed_cycle_size_or_the_unmatched_limit():
    assert WWI._DECS["clip_max_qty"][1] == MH.DEFAULTS["cycle_qty"] == D("0.50")
    assert WWI._DECS["risk_budget_usd"][1] == WWS.TWO_SIDED_LIMITS["unmatched_usd"] == D("0.40")


# ------------------------------------------------------------------ pure: the payoff-vector admission
#: the core: 0.5 pairs at UP 0.47 / DOWN 0.48 (0.95): +0.025 either way
CORE = dict(qty={UP: D("0.5"), DN: D("0.5")}, cost={UP: D("0.235"), DN: D("0.24")})
NO_LOTS = {UP: [], DN: []}


def _ok(_legs):
    return True, None, None


def _plan(cfg, book, qty=None, cost=None, stay=(), lots=None, rem="250", cutoff=True, slots=2, n=0, risk=_ok,
          **kw):
    return WWI.plan(cfg=cfg, book=book, qty=qty or CORE["qty"], cost=cost or CORE["cost"], stay=list(stay),
                    open_lots=lots or NO_LOTS, fee=Z, pair_ceiling=D("0.96"), remaining_s=D(rem),
                    before_cutoff=cutoff, slots=slots, n_adds=n, risk_fn=risk, **kw)


def _cand(tr, side, action="FALLING_SIDE_ADD"):
    return next(c for c in tr["candidates"] if c["side"] == side and c["action"] == action)


def test_vectors_match_the_existing_guards_convention():
    stay = [(UP, D("0.2"), D("0.30"), Z), (DN, D("0.1"), D("0.61"), Z)]
    assert WWI.worst_vector(CORE["qty"], CORE["cost"], stay) == CP.worst_vector(CORE["qty"], CORE["cost"], stay)
    assert WWI.worst_vector(CORE["qty"], CORE["cost"], stay) == CG.worst_vector(CORE["qty"], CORE["cost"], stay)
    assert WWI.matched_locked(CORE["qty"], CORE["cost"]) == CP.locked_matched_profit(CORE["qty"], CORE["cost"])
    assert WWI.payoff(CORE["qty"], CORE["cost"]) == {UP: D("0.025"), DN: D("0.025")}


def test_1830z_book_strict_one_small_falling_side_add_keeps_the_window_non_negative():
    """UP 0.38/0.39 after the 0.95 core: the live cycle bid UP 0.36 / DOWN 0.59 x 0.5 (-0.155 one-legged). The
    planner bids UP only (the fallen side), below the marginal pair ceiling, sized so its loss cannot exceed the
    locked 0.025; nothing on DOWN (it has risen: not at a ladder price)."""
    legs, tr = _plan(_cfg(STRICT), E.q("0.38", "0.39"))
    assert [(l_["side"], l_["price"], l_["qty"], l_["kind"]) for l_ in legs] == [(UP, D("0.35"), D("0.07"),
                                                                                  "MH_WW_ADD")]
    c = _cand(tr, UP)
    assert c["admitted"] and c["binding_price"] == "PAIR_CEILING"
    assert c["marginal_pair_cost_vs_expected_opposite"] == "0.96" and D(c["avg_cost_after"]) < D("0.47")
    assert D(c["blended_pair_cost_after"]) < D(tr["blended_pair_cost"]) == D("0.95")
    assert c["worst_if_filled_adversely"] == {UP: "0.025000", DN: "0.000500"}
    assert c["max_loss_if_no_reversal_usd"] == "0.024500"
    assert _cand(tr, DN)["why"] == "NOT_FALLEN" and not _cand(tr, DN)["admitted"]
    assert tr["win_win"] and tr["floor"] == "0.000000" and D(tr["worst_after"][DN]) >= 0


def test_no_add_while_neither_side_has_fallen_to_its_ladder_price():
    legs, tr = _plan(_cfg(STRICT), E.q("0.49", "0.50"))
    assert legs == [] and {c["why"] for c in tr["candidates"]} == {"NOT_FALLEN"}


def test_progressively_lower_prices_and_larger_clips_as_the_side_falls():
    """The clip is sized from the room at the bid's price: the cheaper the falling side, the more shares."""
    last_q = Z
    for bid in ("0.44", "0.38", "0.30", "0.20", "0.10"):
        legs, _tr = _plan(_cfg(STRICT), E.q(bid, str(D(bid) + D("0.01"))))
        assert len(legs) == 1 and legs[0]["side"] == UP and legs[0]["price"] == D(bid) - D("0.03")
        assert legs[0]["qty"] * legs[0]["price"] <= D("0.025") and legs[0]["qty"] >= last_q
        last_q = legs[0]["qty"]
    assert last_q == D("0.25")                       # clip_max_qty binds at the far end


def test_ladder_key_is_the_cheapest_open_lot_while_unmatched_and_the_light_side_is_left_to_the_rungs():
    """Imbalanced (an UP add at 0.35 unmatched): the next UP add only >= ladder_step below 0.35; the DOWN side is
    reversal capture by the existing completion rungs, never sized here."""
    qty, cost = {UP: D("0.53"), DN: D("0.5")}, {UP: D("0.2455"), DN: D("0.24")}
    rung = {"side": DN, "price": D("0.61"), "qty": D("0.03"), "kind": MH.KIND_RUNG, "pair_cost": "0.96"}
    stay = [(DN, D("0.03"), D("0.61"), Z)]
    cfg = _cfg(STRICT)
    legs, tr = _plan(cfg, E.q("0.36", "0.37"), qty, cost, stay, {UP: [(D("0.03"), D("0.35"))], DN: []},
                     stay_legs=[rung])
    assert tr["state"] == "IMBALANCED" and tr["heavy"] == UP
    rc = _cand(tr, DN, "REVERSAL_CAPTURE")
    assert rc["why"] == "LIGHT_SIDE:COMPLETION_RUNGS" and rc["rungs"] == [{"price": "0.61", "qty": "0.03",
                                                                           "pair_cost": "0.96"}]
    assert [c["side"] for c in tr["candidates"] if c["action"] == "FALLING_SIDE_ADD"] == [UP]
    assert legs and legs[0]["price"] == D("0.32") and _cand(tr, UP)["binding_price"] == "LADDER"
    assert D(tr["worst_after"][DN]) >= 0 and D(tr["worst_after"][UP]) >= 0


def test_floor_is_anchored_on_the_matched_pairs_the_budget_is_not_regranted_after_an_add_fills():
    cfg = _cfg({"risk_budget_usd": "0.10", "clip_frac": "1"})
    legs, tr = _plan(cfg, E.q("0.38", "0.39"))
    assert tr["floor"] == "-0.100000" and legs[0]["qty"] == D("0.25")           # clip_max binds (room 0.125)
    #: that add filled: the worst case is now -0.0625; the floor has NOT moved down with it
    qty, cost = {UP: D("0.75"), DN: D("0.5")}, {UP: D("0.3225"), DN: D("0.24")}
    legs2, tr2 = _plan(cfg, E.q("0.30", "0.31"), qty, cost, lots={UP: [(D("0.25"), D("0.35"))], DN: []})
    assert D("-0.11") < D(tr2["floor"]) <= D("-0.09") and tr2["locked"] == "-0.062500"
    for l_ in legs2:
        assert D(tr2["worst_after"][DN]) >= D(tr2["floor"])
    assert sum((l_["qty"] * l_["price"] for l_ in legs2), Z) <= D(tr2["worst_before"][DN]) - D(tr2["floor"])


def test_retain_keeps_that_share_of_the_matched_profit():
    legs, tr = _plan(_cfg({"retain": "0.5"}), E.q("0.38", "0.39"))
    assert tr["floor"] == "0.012500" and legs[0]["qty"] == D("0.03") and D(tr["worst_after"][DN]) >= D("0.0125")
    legs, tr = _plan(_cfg({"retain": "1"}), E.q("0.38", "0.39"))
    assert legs == [] and _cand(tr, UP)["why"] == "FLOOR"


def test_every_outstanding_order_is_counted_filled_adversely_in_the_room():
    """A resting order of another mode that could cost 0.02 if DOWN wins leaves room for 0.005 only."""
    stay = [(UP, D("0.05"), D("0.40"), Z)]
    legs, tr = _plan(_cfg(STRICT), E.q("0.38", "0.39"), stay=stay)
    assert tr["locked"] == "0.005000" and legs[0]["qty"] == D("0.01")
    legs, tr = _plan(_cfg(STRICT), E.q("0.38", "0.39"), stay=[(UP, D("0.07"), D("0.40"), Z)])
    assert legs == [] and _cand(tr, UP)["why"] == "FLOOR"


def test_time_cutoff_count_and_slot_gates():
    cfg = _cfg(STRICT)
    assert _cand(_plan(cfg, E.q("0.38", "0.39"), rem="149")[1], UP)["why"] == "CUTOFF_OR_REMAINING_TIME"
    assert _cand(_plan(cfg, E.q("0.38", "0.39"), cutoff=False)[1], UP)["why"] == "CUTOFF_OR_REMAINING_TIME"
    assert _cand(_plan(cfg, E.q("0.38", "0.39"), n=6)[1], UP)["why"] == "MAX_ADDS"
    assert _cand(_plan(cfg, E.q("0.38", "0.39"), slots=0)[1], UP)["why"] == "SLOTS"
    assert _plan(cfg, {"bid": None, "ask": None})[1]["why"] == "BOOK_UNREADABLE"


def test_existing_limits_bind_through_risk_fn_and_the_size_is_halved_never_the_limit():
    seen = []

    def risk(legs):
        seen.append(legs[-1]["qty"])
        return (legs[-1]["qty"] <= D("0.06")), None, (None if legs[-1]["qty"] <= D("0.06") else ["UNMATCHED"])
    cfg = _cfg({"risk_budget_usd": "0.10"})
    legs, tr = _plan(cfg, E.q("0.38", "0.39"), risk=risk)
    assert seen == [D("0.25"), D("0.12"), D("0.06")] and legs[0]["qty"] == D("0.06")
    assert _cand(tr, UP)["why_size"] == "LIMIT:UNMATCHED"
    legs, tr = _plan(cfg, E.q("0.38", "0.39"), risk=lambda legs_: (False, None, ["WINDOW_LOSS"]))
    assert legs == [] and _cand(tr, UP)["why"] == "LIMIT:WINDOW_LOSS"


def test_extend_profit_guard_refuses_a_heavy_side_add_that_takes_the_worst_case_below_zero():
    """The existing L5_BTC5M_EXTEND_PROFIT_GUARD (RETAIN 0) is the binding constraint on laddering with a risk
    budget: once one add has filled, a further same-side add may not lower the worst case below zero."""
    qty, cost = {UP: D("0.75"), DN: D("0.5")}, {UP: D("0.3225"), DN: D("0.24")}
    cfg = _cfg({"risk_budget_usd": "0.15", "clip_frac": "0.34"})

    def guard(leg):
        g = CP.guard_verdict(qty, cost, [], [(leg["side"], leg["qty"], leg["price"], Z)], Z)
        return g["ok"], g["detail"]
    legs, tr = _plan(cfg, E.q("0.30", "0.31"), qty, cost, lots={UP: [(D("0.25"), D("0.35"))], DN: []},
                     extend_guard=guard)
    assert legs == [] and _cand(tr, UP)["why"] == "EXTEND_PROFIT_GUARD"
    #: without that guard the planner's own floor would have admitted it
    legs, tr = _plan(cfg, E.q("0.30", "0.31"), qty, cost, lots={UP: [(D("0.25"), D("0.35"))], DN: []})
    assert legs and D(tr["worst_after"][DN]) >= D(tr["floor"])


def test_hold_keeps_a_resting_add_while_the_market_trades_down_into_it():
    cfg = _cfg(STRICT_HOLD)
    #: placed at 0.44 with UP 0.47/0.48; UP now 0.45/0.46: a fresh add would be 0.42
    legs, tr = _plan(cfg, E.q("0.45", "0.46"), resting={UP: D("0.44")})
    c = _cand(tr, UP)
    assert legs[0]["price"] == D("0.44") and c["held"] and c["price_if_new"] == "0.42"
    assert c["held_pair_cost_now"] == "0.98"                    # reported: above the 0.96 placement ceiling
    assert legs[0]["qty"] * D("0.44") <= D("0.025")
    #: never held above the ladder price, at/above the ask, or further than hold_ticks from the fresh price
    assert _plan(cfg, E.q("0.45", "0.46"), resting={UP: D("0.45")})[0][0]["price"] == D("0.42")
    assert _plan(cfg, E.q("0.40", "0.41"), resting={UP: D("0.44")})[0][0]["price"] == D("0.37")
    assert _plan(_cfg(STRICT), E.q("0.45", "0.46"), resting={UP: D("0.44")})[0][0]["price"] == D("0.42")


def test_property_no_admitted_set_ever_breaks_the_floor_or_buys_above_the_side_average():
    rng = random.Random(20261215)
    for _ in range(600):
        m = D(rng.randint(20, 150)) / 100
        pu, pd = D(rng.randint(25, 60)) / 100, D(rng.randint(25, 60)) / 100
        ex_s = rng.choice([None, UP, DN])
        qty, cost = {UP: m, DN: m}, {UP: m * pu, DN: m * pd}
        lots = {UP: [], DN: []}
        if ex_s:
            xq, xp = D(rng.randint(1, 30)) / 100, D(rng.randint(5, 55)) / 100
            qty[ex_s] += xq
            cost[ex_s] += xq * xp
            lots[ex_s] = [(xq, xp)]
        stay = [(rng.choice([UP, DN]), D(rng.randint(1, 20)) / 100, D(rng.randint(5, 90)) / 100, Z)
                for _i in range(rng.randint(0, 2))]
        bid = D(rng.randint(3, 95)) / 100
        cfg = _cfg({"retain": str(rng.choice([0, 0, "0.5"])), "risk_budget_usd": str(rng.choice([0, "0.05", "0.15"])),
                    "clip_frac": str(rng.choice(["1", "0.5", "0.34"])), "hold_ticks": rng.choice([0, 3])})
        legs, tr = _plan(cfg, E.q(bid, bid + D("0.01")), qty, cost, stay, lots)
        floor = WWI.floor_of(cfg, WWI.matched_locked(qty, cost))
        w = WWI.worst_vector(qty, cost, stay + [(l_["side"], l_["qty"], l_["price"], Z) for l_ in legs])
        w0 = WWI.worst_vector(qty, cost, stay)
        for l_ in legs:
            o = DN if l_["side"] == UP else UP
            assert l_["kind"] == "MH_WW_ADD" and l_["post_only"] is True
            assert D("0.01") <= l_["qty"] <= cfg["clip_max_qty"]
            assert l_["price"] < cost[l_["side"]] / qty[l_["side"]]                 # lowers the side's average
            assert l_["price"] + (D(1) - bid - D("0.01") if l_["side"] == UP else bid) <= D("0.96")
            assert w[o] >= floor, (qty, cost, stay, bid, cfg, legs)
            assert w0[o] - w[o] <= cfg["clip_frac"] * (w0[o] - floor) + D("0.000001")
        if ex_s:
            assert all(l_["side"] == ex_s for l_ in legs)
        if cfg["risk_budget_usd"] == 0 and min(w0.values()) > 0 and WWI.matched_locked(qty, cost) > 0:
            assert not legs or min(w.values()) >= 0


def test_core_vs_incremental_split_and_milestone():
    core = {"qty": {UP: "0.50", DN: "0.50"}, "cost": {UP: "0.235", DN: "0.24"}, "t_s": "25.0"}
    d = WWI.split({UP: D("0.68"), DN: D("0.67")}, {UP: D("0.3159"), DN: D("0.3263")}, core)
    assert d["core"]["matched_qty"] == "0.50" and d["incremental"]["qty"] == {UP: "0.18", DN: "0.17"}
    assert d["matched_qty"] == "0.67" and d["milestone_multiple"] == "1.34"
    assert WWI.split(CORE["qty"], CORE["cost"], None) == {"core": None}


# ------------------------------------------------------------------ e2e (harness; SIMULATED)
def _fill(side, kind, qty=None):
    def fn(sim):
        for oid, i in sim.venue.by_oid.items():
            row = E._row_for(sim, i["client_order_id"])
            if i["side"] == side and row and row.get("mh_kind") == kind \
                    and oid not in sim.venue.full and oid not in sim.venue.retired:
                sim.venue.fill(oid, qty)
    return fn


def _book(pts):
    """No valid book before t=20; then a one-tick-wide UP book whose bid follows `pts`."""
    f = E.lin(pts)

    def path(t):
        if t < 20:
            return E.q("0.01", "0.99")
        m = f(t)
        return E.q(m, m + D("0.01"))
    return path


OPEN_FILLS = [(20.4, E.fill_open(UP)), (20.4, E.fill_open(DN))]


def sc_1830():
    """18:30Z (as tests/test_l5_btc5m_cycle_leg_risk._sc_1830, without its scripted MH_INIT fill): opening UP 0.47
    / DOWN 0.48 fills; UP is 0.38/0.39 when the next step is priced, then falls to 0.12 with no reversal."""
    def path(t):
        if t < 20:
            return E.q("0.01", "0.99")
        if t < 24:
            return E.q("0.49", "0.50")
        if t < 27:
            return E.q("0.38", "0.39")
        return E.mid_book(E.lin([(27, 0.37), (60, 0.20), (300, 0.12)])(t))
    return dict(path=path, hooks=list(OPEN_FILLS))


def sc_1855():
    """18:55Z: opening 0.47 / 0.48 fills; UP 0.47/0.48 when the cycle is priced (live: UP 0.45 / DOWN 0.50), then
    UP falls with no reversal (the live DOWN leg 0.50 -> 0.53 never filled)."""
    return dict(path=_book([(20, 0.49), (24, 0.49), (24.01, 0.47), (30, 0.47), (60, 0.40), (300, 0.20)]),
                hooks=list(OPEN_FILLS))


def sc_1840():
    """18:40Z clean window: opening UP 0.44 / DOWN 0.51 on UP 0.46/0.47; then UP 0.50/0.51 (DOWN has fallen
    below its 0.51 cost). The add and its completion rungs fill a few seconds after they are placed."""
    return dict(path=_book([(20, 0.46), (24, 0.46), (24.01, 0.50), (300, 0.50)]),
                hooks=OPEN_FILLS + [(31, _fill(DN, "MH_WW_ADD")), (41, _fill(UP, MH.KIND_RUNG))])


def sc_reversals():
    """Repeated reversals: UP 0.49 -> 0.40 -> 0.60 -> 0.38 -> 0.50; fills by the book trading through."""
    return dict(path=_book([(20, 0.49), (24, 0.49), (40, 0.40), (70, 0.52), (100, 0.60), (130, 0.47), (160, 0.38),
                            (190, 0.50), (300, 0.50)]), hooks=list(OPEN_FILLS))


def sc_partial():
    """Partial fill: the UP add (0.07 at 0.35) fills 0.03; UP dips further, then recovers to 0.42."""
    return dict(path=_book([(20, 0.49), (24, 0.49), (24.01, 0.38), (60, 0.38), (90, 0.36), (120, 0.42),
                            (300, 0.42)]), hooks=OPEN_FILLS + [(31, _fill(UP, "MH_WW_ADD", D("0.03")))])


def _run(tmp_path, mp, spec, env, watch=None):
    """E.run with, on EVERY step, the whole-market state the executor itself holds (filled inventory + every
    outstanding order) recorded for the limit assertions."""
    keep = {}

    def pace(sim):
        keep["sim"] = sim
        real = sim.ex.step

        def step(**k):
            rep = real(**k)
            st = sim.ex._profit_lock_state(E.M0)
            if st.get("ok"):
                keep.setdefault("states", []).append({
                    "t": float(k.get("t_in_window_s") or 0), "qty": dict(st["qty"]), "cost": dict(st["cost"]),
                    "pending": list(st["pending"]), "live": len(sim.ex.live_orders()),
                    "lims": sim.ex._winwin_limits(), "max_live": sim.ex.max_live_orders})
            return rep
        sim.ex.step = step
    res = E.run(tmp_path, mp, arm="ON", extra_env=env, pace=pace, **spec)
    res["states"] = keep.get("states", [])
    res["ww"] = [(s.get("t_in_window_s"),
                  ((((s.get("maker_hybrid") or {}).get("plan") or {}).get("cycle") or {}).get("ww_inventory")))
                 for s in keep["sim"].steps()]
    return res


def _orders(res, kind=None, filled=None):
    out = [o for o in res["orders"] if o["sent"] and (kind is None or o["kind"] == kind)]
    if filled is not None:
        out = [o for o in out if (D(o["filled"] or 0) > 0) is filled]
    return out


def _assert_limits(res, params):
    """(7) On every step, with EVERY outstanding order: the unchanged window limits hold (the executor's own
    any-subset check), the order-slot bound holds, and once the core has balanced the worst case never falls
    below the planner's floor (-risk_budget_usd; >= 0 at the default). No initiating pair or ladder-down is sent;
    every add is post-only and no larger than clip_max_qty."""
    cfg = _cfg(params)
    assert res["states"], "no readable step state"
    core_seen = False
    for s in res["states"]:
        rk = WWS.subset_risk(s["qty"], s["cost"], s["pending"], s["lims"])
        assert rk["ok"], (s["t"], rk["breach"], rk["worst"])
        assert D(rk["worst"]["unmatched"]) <= D("0.40") and D(rk["worst"]["side"]) <= D("1.20")
        assert D(rk["worst"]["exposure"]) <= D("2.00") and D(rk["worst"]["loss"]) <= D("0.40")
        assert s["live"] <= s["max_live"]
        core_seen = core_seen or (s["qty"][UP] == s["qty"][DN] > 0)
        if core_seen:
            w = min(CP.worst_vector(s["qty"], s["cost"], s["pending"]).values())
            assert w >= -cfg["risk_budget_usd"] - D("0.000001"), (s["t"], w)
    assert not _orders(res, MH.KIND_INIT) and not _orders(res, MH.KIND_LADDER_DOWN)
    for o in _orders(res, "MH_WW_ADD"):
        assert o["post_only"] is True and D(o["qty"]) <= cfg["clip_max_qty"]
    assert not res["resv_violations"]


@pytest.mark.parametrize("name", list(SETTINGS))
def test_1_trending_no_reversal_1830z_loss_is_bounded_by_the_floor(tmp_path, monkeypatch, name):
    """(1)+(3) 18:30Z under the planner: no independent 0.5-share cycle; one small UP add into the fall; DOWN is
    worked by completion rungs that never fill; the window ends >= -risk_budget (live: -0.155)."""
    res = _run(tmp_path, monkeypatch, sc_1830(), _env(SETTINGS[name]))
    _assert_limits(res, SETTINGS[name])
    adds = _orders(res, "MH_WW_ADD", filled=True)
    assert [(o["side"], o["price"]) for o in adds] == [(UP, "0.35")]
    q = D(adds[0]["filled"])
    want = {"STRICT": D("0.07"), "STRICT_HOLD": D("0.07"), "B05_HOLD": D("0.10"), "B15_HOLD": D("0.17")}[name]
    assert q == want
    assert D(res["payoff"][DN]) == D("0.025") - q * D("0.35") and D(res["payoff"][UP]) == D("0.025") + q * D("0.65")
    assert D(res["payoff"][DN]) >= -_cfg(SETTINGS[name])["risk_budget_usd"]
    assert D(res["payoff"][DN]) > D("-0.155")                                   # the live settled result
    if name.startswith("STRICT"):
        assert D(res["payoff"][DN]) >= 0
    #: the light side kept being worked (exposure-reducing completion rungs), unfilled as live
    rungs = _orders(res, MH.KIND_RUNG)
    assert rungs and all(o["side"] == DN and D(o["filled"] or 0) == 0 for o in rungs)
    assert not [o for o in res["orders"] if o["post_only"] is False and o["sent"]]


def test_1_trending_budget_is_spent_once_then_the_existing_extend_guard_binds(tmp_path, monkeypatch):
    """With a risk budget the first add (from balance) may take the worst case below zero; every further add on
    the same falling side is then refused by the EXISTING extend-profit guard (reported, not weakened)."""
    res = _run(tmp_path, monkeypatch, sc_1830(), _env(B15_HOLD))
    whys = [c.get("why") for _t, w in res["ww"] if w for c in w.get("candidates") or ()
            if c["action"] == "FALLING_SIDE_ADD" and w.get("state") == "IMBALANCED"]
    assert whys and set(whys) <= {"EXTEND_PROFIT_GUARD", "CUTOFF_OR_REMAINING_TIME", "PRICE_INVALID", "FLOOR"}
    assert "EXTEND_PROFIT_GUARD" in whys
    assert len(_orders(res, "MH_WW_ADD", filled=True)) == 1


@pytest.mark.parametrize("name,dn", [("STRICT", "0.025"), ("STRICT_HOLD", "0.003"), ("B05_HOLD", "-0.0102"),
                                     ("B15_HOLD", "-0.0322")])
def test_3_1855z_sequence_outcome_and_bounded_worst_case(tmp_path, monkeypatch, name, dn):
    """(3) 18:55Z: live, a 0.5-share UP 0.45 leg filled alone and settled -0.20. Planner: re-priced every step
    (STRICT) the add stays three ticks under a slowly falling bid and never fills (+0.025 kept); held, it fills
    0.44 x a floor-sized clip and the no-reversal outcome is the bounded figure below."""
    res = _run(tmp_path, monkeypatch, sc_1855(), _env(SETTINGS[name]))
    _assert_limits(res, SETTINGS[name])
    assert D(res["payoff"][DN]) == D(dn) and D(res["payoff"][DN]) > D("-0.20")
    assert D(res["payoff"][DN]) >= -_cfg(SETTINGS[name])["risk_budget_usd"]
    adds = _orders(res, "MH_WW_ADD", filled=True)
    if name == "STRICT":
        assert adds == [] and len(_orders(res, "MH_WW_ADD")) >= 3            # progressively lower, never hit
        px = [D(o["price"]) for o in _orders(res, "MH_WW_ADD")]
        assert px == sorted(px, reverse=True)
    else:
        assert [(o["side"], o["price"]) for o in adds] == [(UP, "0.44")]


def test_2_partial_fill_completion_sized_to_the_filled_part_and_slot_reserved_for_the_next_rung_down(
        tmp_path, monkeypatch):
    """(2) The add fills 0.03 of 0.07: the rest is withdrawn, the completion rungs cover exactly 0.03, a further
    UP add lower down is admitted beside ONE rung (the slot reservation), the reversal completes the pair."""
    res = _run(tmp_path, monkeypatch, sc_partial(), _env(STRICT))
    _assert_limits(res, STRICT)
    add = _orders(res, "MH_WW_ADD", filled=True)
    assert [(o["side"], o["price"], o["filled"]) for o in add] == [(UP, "0.35", "0.03")]
    first_rungs = [o for o in _orders(res, MH.KIND_RUNG) if D(o["t"]) == min(D(x["t"]) for x in
                                                                              _orders(res, MH.KIND_RUNG))]
    assert sum((D(o["qty"]) for o in first_rungs), Z) == D("0.03")
    reserved = [w for _t, w in res["ww"] if w and w.get("slot_reserved_for_add")]
    assert reserved and all(w["state"] == "IMBALANCED" and w["admitted"][0]["side"] == UP for w in reserved)
    assert D(res["inventory"][UP]["qty"]) == D(res["inventory"][DN]["qty"]) == D("0.53")
    assert D(res["payoff"][UP]) == D(res["payoff"][DN]) > D("0.025")


def test_4_repeated_reversals_accumulate_on_both_sides_without_new_pair_initiations(tmp_path, monkeypatch):
    """(4) Falling-side adds on UP, then DOWN, then UP again, each completed by the rungs on the reversal: the
    matched quantity grows past the core milestone and the worst outcome never falls below the core's lock."""
    res = _run(tmp_path, monkeypatch, sc_reversals(), _env(STRICT_HOLD))
    _assert_limits(res, STRICT_HOLD)
    adds = _orders(res, "MH_WW_ADD", filled=True)
    assert [o["side"] for o in adds][:3] == [UP, DN, DN] and adds[-1]["side"] == UP and len(adds) >= 3
    assert any(D(o["filled"] or 0) > 0 for o in _orders(res, MH.KIND_RUNG) if o["side"] == DN)
    assert any(D(o["filled"] or 0) > 0 for o in _orders(res, MH.KIND_RUNG) if o["side"] == UP)
    assert min(D(res["inventory"][s]["qty"]) for s in (UP, DN)) > D("0.60")
    assert min(D(res["payoff"][UP]), D(res["payoff"][DN])) > D("0.025")
    last = [w for _t, w in res["ww"] if w and w.get("core")][-1]
    assert last["core"]["matched_qty"] == "0.50" and D(last["milestone_multiple"]) > 1
    assert all(D(w["incremental"]["qty"][s]) >= 0 for _t, w in res["ww"] if w and w.get("core") for s in (UP, DN))


def test_5_1840z_clean_window(tmp_path, monkeypatch):
    """(5) 18:40Z: the planner adds DOWN 0.46 x 0.05 (the side under its cost), completed by UP rungs at <= 0.50
    (pair <= 0.96): +0.0274 both ways. Live C103 made +0.045 here with full-size cycles: the price of the bound."""
    res = _run(tmp_path, monkeypatch, sc_1840(), _env(STRICT))
    _assert_limits(res, STRICT)
    assert [(o["side"], o["price"], o["filled"]) for o in _orders(res, "MH_WW_ADD", filled=True)] == [
        (DN, "0.46", "0.05")]
    assert sorted((o["price"], o["filled"]) for o in _orders(res, MH.KIND_RUNG, filled=True)) == [
        ("0.48", "0.02"), ("0.5", "0.03")]
    assert D(res["payoff"][UP]) == D(res["payoff"][DN]) == D("0.0274")


@pytest.mark.parametrize("params", [STRICT, B15_HOLD, "INVALID"])
@pytest.mark.parametrize("scn", ["1830_one_leg", "b_one_sided_open", "d_one_way", "c_partial_open"])
def test_6_completion_safety_one_legged_opening_is_handled_identically(tmp_path, monkeypatch, params, scn):
    """(6) While the opening is one-legged (OPENING / OPENING_RECOVERY) the planner adds nothing and removes
    nothing: orders, `_place` calls, cancels, per-step open sets and the payoff are identical to the switch OFF."""
    def spec():
        if scn == "1830_one_leg":
            return dict(sc_1830(), hooks=[(20.4, E.fill_open(UP))])
        return E.SCENARIOS[scn]()
    env = _env(None, **{WWI.PARAMS_ENV: "not json"}) if params == "INVALID" else _env(params)
    out = []
    for i, e in enumerate((dict(LIVE), env)):
        with monkeypatch.context() as mp:
            r = E.run(tmp_path / str(i), mp, arm="ON", extra_env=e, **spec())
        out.append(r)
    never_balanced = not any(D(s["inv"][UP]) == D(s["inv"][DN]) > 0 for s in out[0]["steps"])
    if never_balanced:
        for k in ("orders", "places", "cancels", "steps", "payoff", "inventory", "fallback"):
            assert out[0][k] == out[1][k], k
        assert [o for o in out[0]["orders"] if o["sent"]]
    else:
        #: up to the step the opening balances, identical; after it the planner (not MH_INIT) takes over
        tb = next(s["t"] for s in out[0]["steps"] if D(s["inv"][UP]) == D(s["inv"][DN]) > 0)
        for k in ("places", "cancels"):
            assert [x for x in out[0][k] if x["t"] < tb] == [x for x in out[1][k] if x["t"] < tb], k
        assert [s for s in out[0]["steps"] if s["t"] < tb] == [s for s in out[1]["steps"] if s["t"] < tb]
        assert [s["inv"] for s in out[0]["steps"] if s["t"] == tb] == [s["inv"] for s in out[1]["steps"]
                                                                       if s["t"] == tb]
    assert not [o for o in out[1]["orders"] if o["kind"] == MH.KIND_INIT and o["sent"]]


def test_6_completion_rungs_of_an_unmatched_add_are_the_cycle_planners_own(tmp_path, monkeypatch):
    """The light-side orders after an add are MH_RUNG legs priced by `MH.cycle_plan` under the unchanged pair /
    completion ceilings (<= 0.98 all-in with the add they pair)."""
    res = _run(tmp_path, monkeypatch, sc_1830(), _env(STRICT))
    for o in _orders(res, MH.KIND_RUNG):
        assert o["side"] == DN and D(o["price"]) + D("0.35") <= D("0.98") and o["post_only"] is True


def test_fail_closed_invalid_params_no_accumulation_at_all(tmp_path, monkeypatch):
    res = _run(tmp_path, monkeypatch, sc_1830(), _env(None, **{WWI.PARAMS_ENV: '{"clip_max_qty": "9"}'}))
    assert [o["kind"] for o in _orders(res)] == [MH.KIND_OPEN, MH.KIND_OPEN]
    assert D(res["payoff"][UP]) == D(res["payoff"][DN]) == D("0.025")
    assert {w.get("why") for _t, w in res["ww"] if w} == {"WW_PARAMS_INVALID"}


def test_fail_closed_without_the_opening_state_machine(tmp_path, monkeypatch):
    env = {k: v for k, v in _env(STRICT).items() if k != MH.OPEN_STATES_ENV}
    res = _run(tmp_path, monkeypatch, sc_1830(), env)
    assert [o["kind"] for o in _orders(res)] == [MH.KIND_OPEN, MH.KIND_OPEN]
    assert {w.get("why") for _t, w in res["ww"] if w} == {"WW_NEEDS_OPEN_STATES"}


def test_trace_carries_candidates_economics_and_core_split_on_the_step_line(tmp_path, monkeypatch):
    res = _run(tmp_path, monkeypatch, sc_1830(), _env(STRICT))
    w = next(w for _t, w in res["ww"] if w and w.get("admitted"))
    for k in ("payoff_before", "worst_before", "worst_after", "locked", "win_win", "matched_locked", "floor",
              "blended_pair_cost", "core", "incremental", "milestone_multiple", "candidates", "state"):
        assert k in w, k
    c = next(c for c in w["candidates"] if c["admitted"])
    for k in ("price", "qty", "ladder_key", "binding_price", "marginal_pair_cost_vs_expected_opposite", "room_usd",
              "avg_cost_after", "blended_pair_cost_after", "payoff_if_filled", "worst_if_filled_adversely",
              "max_loss_if_no_reversal_usd"):
        assert k in c, k
    assert next(c for c in w["candidates"] if not c["admitted"])["why"] == "NOT_FALLEN"
    assert w["replaced_init_pair"] is True and w["core"]["qty"] == {UP: "0.50", DN: "0.50"}


def test_live_setting_without_the_switch_still_reproduces_the_1830z_cycle(tmp_path, monkeypatch):
    """The comparison point: switch unset, the scripted UP initiating leg fills alone -> -0.155 (as live)."""
    spec = sc_1830()
    spec["hooks"] = spec["hooks"] + [(26, _fill(UP, MH.KIND_INIT))]
    res = E.run(tmp_path, monkeypatch, arm="ON", extra_env=dict(LIVE), **spec)
    assert D(res["payoff"][DN]) == D("-0.155")
