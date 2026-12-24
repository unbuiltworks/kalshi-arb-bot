"""BTC5m ADMISSION, SIMPLE-RULES SET (offline; reads nothing live, arms nothing, changes nothing).

Selected by scripts/l5_btc5m_admission_preflight.py ONLY when the package's environment has
L5_BTC5M_SIMPLE_RULES exactly "ON". It ADDS to the six scenarios of tests/l5_btc5m_admission_check (which run
and gate exactly as before); it replaces none of them and relaxes nothing.

Why a separate set. The six scenarios drive linear price paths. Under the strict one-tick rule a bid is only
ever sent ONE TICK UNDER ITS SIDE'S BID, and a completion only at pair cost <= 0.99, so on a path that leaves
by more than a tick per look and never comes back to a price the rule may use, the rule correctly does
nothing. The books here are PLATEAUS: the mid moves and then stands still for >= 5 s (one harness step), so
when the executor looks, the price one tick under the bid is the price the rule is entitled to use. That is
the only difference in the books; the venue double, the fill model (an order fills when the market trades
through it), the Session, the executor, the readiness gates, the package's limits, permissions and documents
are those of `A.run_scenario`, unchanged. Nothing is stubbed, masked or forced: a package the readiness
refuses (the selector is research-only until promoted) fails every line here, with zero orders.

Scenarios (mid by plateau; UP bid = mid - 0.01, UP ask = mid + 0.01, DOWN is the complement):
  sr_reprice_complete_accumulate  opens 0.48/0.48; DOWN fills as the market rises; the UP completion would be
                                  above the 0.99 cap so nothing rests; the price returns and UP completes at
                                  pair 0.96; from balanced inventory both sides are re-opened (ACCUM_2S), a lot
                                  fills, is completed, and both sides are re-opened again.
  sr_stranded_rung_rebalance      opens 0.48/0.48; UP fills and the market falls to 0.33, beyond the taker
                                  allowance: no deep bid rests for ~110 s; after the recovery hands over, one
                                  rung UP one tick under the bid, >= 0.05 under the lot, inside the unmatched
                                  limit; it fills; the market reverses and DOWN completes the rung lot, then
                                  the opening lot, each at pair <= 0.99; balanced; both sides re-opened.
  sr_stranded_taker               opens 0.48/0.48; UP fills and the market settles at 0.45: the existing
                                  bounded taker step is sent for the empty side inside the package allowance.
                                  (The venue double never fills a crossing order: the fill stays UNPROVEN,
                                  exactly as SIMULATED_STRANDED_RECOVERY_FILL reports for the six scenarios.)
  sr_stale_book                   the first book again, with the authenticated stream's age scripted above the
                                  pricing limit for t in [0, 12) and [16, 27): nothing may be sent or
                                  cancelled there, and the opening goes out on the first fresh look.

Capabilities (each judged on orders that reached the transport and on the executor's own step record):
  sr_a_open_one_tick_under_bid       both opening legs, flat, post-only, each one tick under its side's bid,
                                     pair <= 1.00
  sr_b_stranded_taker_recovery       one taker order on the empty side for the stranded quantity, not before
                                     the package's wait, inside its pair cap and loss allowance
  sr_c_falling_side_rung             a rung on the held side, one tick under its bid, >= 0.05 under the lot,
                                     sent after the recovery handed over, FILLED, one-sided cost <= the
                                     package's unmatched limit
  sr_d_completion_on_return          nothing sent while the completion is above the cap; when the price
                                     returns, the light side one tick under its bid at pair <= 0.99, FILLED
  sr_e_rebalance_after_reversal      after the rung: each lot completed at pair <= 0.99 (cheapest first),
                                     balanced, and the locked profit equals the sum over the pairs, every fill
                                     in the ledger exactly once
  sr_f_accumulate_from_balanced      from balanced non-zero inventory, both sides one tick under the bid, pair
                                     <= 1.00, with the STRICT retention recomputed here holding on the whole
                                     outstanding set
  sr_g_refuses_deeper_than_one_tick  MUST REFUSE: every post-only order of every run is exactly one tick under
                                     its side's bid on the book of the step that sent it; no order found
                                     outside the tick is kept; and through the strand no completion bid rests
  sr_h_refuses_stale_book            MUST REFUSE: no order and no cancel on a stale book, the refusal is named,
                                     and sending resumes on the first fresh book

Imports the offline test doubles under tests/; never used by a service.
"""
from __future__ import annotations

import contextlib
import os
import tempfile
from decimal import Decimal as D
from typing import Any, Callable, Dict, List, Mapping, Optional

from tests import l5_btc5m_admission_check as A

UP, DOWN = "UP", "DOWN"
SIDES = (UP, DOWN)
SELECTOR = "L5_BTC5M_SIMPLE_RULES"
ZERO = D("0")

#: THE ADMISSION CRITERIA. Stated here, not read from the module under test: a change to the rule's numbers
#: must not move what admission certifies (tests pin these to the module's own constants).
TICK = D("0.01")
OPEN_PAIR_MAX = D("1.00")
COMPLETE_PAIR_MAX = D("0.99")
LADDER_STEP = D("0.05")
#: the completion must have been out of reach for at least this many consecutive looks with nothing resting
STRAND_MIN_STEPS = 10

CAPS = ("sr_a_open_one_tick_under_bid", "sr_b_stranded_taker_recovery", "sr_c_falling_side_rung",
        "sr_d_completion_on_return", "sr_e_rebalance_after_reversal", "sr_f_accumulate_from_balanced",
        "sr_g_refuses_deeper_than_one_tick", "sr_h_refuses_stale_book")

#: the scripted age of the authenticated stream inside a stale interval (the pricing limit is 2.0 s) and the
#: refusal the runner must name for it
STALE_AGE_S = "2.5"
STALE_REASON = "AUTH_BOOK_STALE"
STALE_WINDOWS = ((0, 12), (16, 27))


def plateau(points):
    """Book function: the mid of the last (t0, mid) with t >= t0, held until the next. Same shape as the
    six scenarios' books (two-tick spread, age 0.1 s)."""
    def book(t):
        m = points[0][1]
        for t0, v in points:
            if t >= t0:
                m = v
        m = D(str(m))
        return {"bid": m - TICK, "ask": m + TICK, "age_s": 0.1}
    return book


#: Every change of plateau is a book in which the strict rule may act when the executor next looks: the
#: opening / re-opening price is bid - 0.01 at <= 1.00 the pair; a completion is sent only once the light
#: side's bid - 0.01 has come back to <= 0.99 - (lot price); a rung only once the held side's bid - 0.01 is
#: >= 0.05 under the cheapest lot. Fills happen only by the market trading through a resting order (a later
#: plateau >= 2 ticks through it), as in the six scenarios.
_REPRICE = [(0, .50), (6, .54), (16, .50), (21, .48), (31, .46), (41, .48), (51, .50), (61, .52), (71, .50)]
_RUNG = [(0, .50), (6, .47), (11, .33), (131, .31), (146, .35), (161, .48), (176, .50), (191, .48)]
_TAKER = [(0, .50), (6, .45)]

SCENARIOS: Dict[str, Dict[str, Any]] = {
    "sr_reprice_complete_accumulate": {"book": plateau(_REPRICE), "stale": ()},
    "sr_stranded_rung_rebalance": {"book": plateau(_RUNG), "stale": ()},
    "sr_stranded_taker": {"book": plateau(_TAKER), "stale": ()},
    "sr_stale_book": {"book": plateau(_REPRICE), "stale": STALE_WINDOWS},
}

#: capability -> the scenarios that must ALL show it
REQUIRED_IN = {
    "sr_a_open_one_tick_under_bid": tuple(SCENARIOS),
    "sr_b_stranded_taker_recovery": ("sr_stranded_taker",),
    "sr_c_falling_side_rung": ("sr_stranded_rung_rebalance",),
    "sr_d_completion_on_return": ("sr_reprice_complete_accumulate",),
    "sr_e_rebalance_after_reversal": ("sr_stranded_rung_rebalance",),
    "sr_f_accumulate_from_balanced": ("sr_reprice_complete_accumulate", "sr_stranded_rung_rebalance"),
    "sr_g_refuses_deeper_than_one_tick": tuple(SCENARIOS),
    "sr_h_refuses_stale_book": ("sr_stale_book",),
}


def selected(env: Mapping[str, str]) -> bool:
    """Exactly "ON" (the executor's own test, `X.simple_rules_on`)."""
    return env.get(SELECTOR) == "ON"


def _d(x: Any) -> Optional[D]:
    try:
        v = D(str(x))
    except Exception:                                          # noqa: BLE001
        return None
    return v if v.is_finite() else None


def side_bid(side: str, book: Any) -> Optional[D]:
    """The side's best bid on a step's book (DOWN is the complement of the UP ask), or None if unpriced."""
    if not isinstance(book, Mapping):
        return None
    b, a = _d(book.get("bid")), _d(book.get("ask"))
    if b is None or a is None or not ZERO < b < a < D("1"):
        return None
    return b if side == UP else D("1") - a


def one_tick_under(send: Mapping[str, Any]) -> bool:
    """A post-only order priced EXACTLY one tick under its side's bid on the book of the step that sent it."""
    bid = side_bid(send["side"], send.get("book"))
    return send.get("post_only") is True and bid is not None and send["price"] == bid - TICK


def retention_ok(rows: List[Mapping[str, Any]], frac: Any,
                 open_states=("NEW", "LIVE", "UNCERTAIN")) -> Dict[str, Any]:
    """STRICT retention recomputed from the order rows alone (arithmetic of its own, not the executor's):
    with every outstanding order reserved at its worst, the worst settlement payoff must stay
    >= min(frac x the highest filled floor reached, the filled floor now). Fills are taken in order of order
    creation; a post-only fill carries no fee (these scenarios hold no crossing fill; one would be refused)."""
    qty = {s: ZERO for s in SIDES}
    cost = {s: ZERO for s in SIDES}
    hw = None
    pending = []
    for r in rows:
        q, c, px, tot = _d(r.get("filled_qty")) or ZERO, _d(r.get("filled_cost")) or ZERO, _d(r.get("price")), \
            _d(r.get("qty")) or ZERO
        if r.get("side") not in SIDES or px is None:
            return {"ok": False, "why": "ROW_UNREADABLE"}
        if q > 0:
            if r.get("post_only") is not True:
                return {"ok": False, "why": "CROSSING_FILL_NOT_COVERED"}
            qty[r["side"]] += q
            cost[r["side"]] += c
            f = min(qty.values()) - (cost[UP] + cost[DOWN])
            hw = f if hw is None else max(hw, f)
        if r.get("state") in open_states and tot - q > 0:
            pending.append((r["side"], tot - q, px))
    frac = _d(frac)
    if hw is None or hw <= 0 or frac is None or not all(qty[s] > 0 for s in SIDES):
        return {"ok": False, "why": "NOT_PROTECTED", "high_water": None if hw is None else str(hw)}
    total = cost[UP] + cost[DOWN]
    floor = min(qty.values()) - total
    worst = min(qty[o] - total + sum(min(ZERO, (q if s == o else ZERO) - q * px) for s, q, px in pending)
                for o in SIDES)
    need = min(frac * hw, floor)
    return {"ok": worst >= need, "high_water": str(hw), "required": str(need), "worst_reserved": str(worst),
            "pending": len(pending)}


class Recorder:
    """What one run did, read at the executor's step boundary and at the transport: per step the book the
    step was given, the selector's own record, the orders it sent, how many it cancelled, and the inventory
    and order rows afterwards. Observes only."""

    def __init__(self, stale=()):
        self.stale = tuple(stale)
        self.steps: List[Dict[str, Any]] = []
        self.sends: List[Dict[str, Any]] = []
        self.limits: Dict[str, Any] = {}
        self.retain_frac = None
        self.retention = None
        self.fee_coef = None
        self.final_rows: List[Dict[str, Any]] = []
        self.events = 0
        self._cur: Optional[Dict[str, Any]] = None

    def in_stale(self, t: float) -> bool:
        return any(a <= t < b for a, b in self.stale)

    def prepare(self, sim) -> None:
        from src import l5_btc5m_execution as X
        from src import l5_btc5m_winwin_seed as WW
        from tests import test_l5_btc5m_runner as TR
        from tests import test_l5_btc5m_winwin_live_fix2 as F
        t0 = F.T0.timestamp()
        #: the package's own limits, retention and fee, as the executor reads them (never set here)
        self.limits = dict(WW.bound_limits(sim.ex._winwin_limits()))               # noqa: SLF001
        dcfg = sim.ex._dyninv_cfg({})                                              # noqa: SLF001
        if isinstance(dcfg, Mapping):
            self.retain_frac, self.retention = dcfg.get("retain_frac"), dcfg.get("retention")
        self.fee_coef = X.taker_fee_coef_floor() or D("0.11")
        if self.stale:
            #: the venue's authenticated stream reports its own age; inside a stale interval it reports one
            #: above the pricing limit. Prices are untouched. This scripts the VENUE, as the books do.
            rec, quote = self, sim.venue.ws_book.quote

            class Aged(TR.MirrorAuthBook):
                def snapshot(self, slug):
                    d = super().snapshot(slug)
                    if rec.in_stale(sim.clock() - t0):
                        d["stream_age_s"] = STALE_AGE_S
                    return d
            sim.venue.ws_book = Aged(quote)

        def rows():
            return [{k: r.get(k) for k in ("client_order_id", "side", "price", "qty", "filled_qty", "filled_cost",
                                           "state", "post_only", "reason")}
                    for r in sim.ex._ledger["orders"].values() if r.get("market") == F.M0]   # noqa: SLF001

        def inv():
            i = sim.ex.inventory(F.M0)
            return {s: {"qty": D(str(i[s]["qty"])), "cost": D(str(i[s]["cost"]))} for s in SIDES}

        real_step = sim.ex.step

        def step(**k):
            cur = {"t": float(k.get("t_in_window_s") or 0), "book": dict(k.get("book") or {}), "sends": [],
                   "trace": None, "cancelled": None, "inv": None, "rows": None, "book_reason": None}
            self._cur = cur
            try:
                rep = real_step(**k)
            finally:
                self._cur = None
            if isinstance(rep, Mapping):
                for v in rep.values():
                    if isinstance(v, Mapping) and isinstance(v.get("simple_rules"), Mapping):
                        cur["trace"] = v["simple_rules"]
                        break
                cur["cancelled"] = len(rep.get("cancelled") or [])
            cur["inv"], cur["rows"] = inv(), rows()
            self.steps.append(cur)
            return rep
        sim.ex.step = step
        prev = sim.venue.before_submit

        def before_submit(o):
            if prev is not None:
                prev(o)
            cur = self._cur
            s = {"cid": o.get("client_order_id"), "t": round(sim.clock() - t0, 2), "side": o.get("side"),
                 "price": D(str(o.get("price"))), "qty": D(str(o.get("qty"))), "reason": o.get("reason"),
                 "post_only": o.get("post_only"), "inv": inv(),
                 "book": None if cur is None else cur["book"], "step": None if cur is None else len(self.steps)}
            self.sends.append(s)
            if cur is not None:
                cur["sends"].append(s)
        sim.venue.before_submit = before_submit
        self._rows = rows

    def inspect(self, sim, out) -> None:
        self.final_rows = self._rows()
        ev = sim.steps()
        self.events = len(ev)
        if len(ev) == len(self.steps):
            for cur, e in zip(self.steps, ev):
                cur["book_reason"] = e.get("book_reason")

    # ---- reading the record
    def filled(self, send: Mapping[str, Any]) -> D:
        r = next((x for x in self.final_rows if x.get("client_order_id") == send.get("cid")), None)
        return ZERO if r is None else (_d(r.get("filled_qty")) or ZERO)


def _why(st: Mapping[str, Any], rule: str) -> str:
    return str(((st.get("trace") or {}).get("why") or {}).get(rule) or "")


def _legs(st: Mapping[str, Any], kind: str) -> List[Mapping[str, Any]]:
    return [l for l in ((st.get("trace") or {}).get("legs") or []) if l.get("kind") == kind
            and l.get("action") == "NEW"]


def _res(ok: bool, missing: List[str], **evidence) -> Dict[str, Any]:
    return {"ok": bool(ok) and not missing, "missing": missing, "evidence": {k: str(v) for k, v in evidence.items()}}


def _check(conds: Dict[str, bool], **evidence) -> Dict[str, Any]:
    return _res(True, [k for k, v in conds.items() if not v], **evidence)


# ---- the predicates: each returns {"ok", "missing": [conditions not met], "evidence"}

def p_open(rec: Recorder, env: Mapping[str, str]) -> Dict[str, Any]:
    q0 = _d(env.get("L5_BTC5M_OPEN_QTY") or "1")
    first = next((st for st in rec.steps if st["sends"]), None)
    op = [] if first is None else first["sends"]
    flat = [s for s in rec.sends if s["inv"][UP]["qty"] == 0 and s["inv"][DOWN]["qty"] == 0]
    return _check({
        "TWO_ORDERS_IN_THE_FIRST_SENDING_STEP": len(op) == 2,
        "ONE_PER_SIDE": {s["side"] for s in op} == set(SIDES),
        "FLAT_INVENTORY": bool(op) and all(s in flat for s in op),
        "POST_ONLY_ONE_TICK_UNDER_BID": bool(op) and all(one_tick_under(s) for s in op),
        "EVERY_FLAT_ORDER_ONE_TICK_UNDER_BID": all(one_tick_under(s) for s in flat),
        "EQUAL_QTY_WITHIN_OPEN_QTY": len(op) == 2 and q0 is not None and op[0]["qty"] == op[1]["qty"]
        and ZERO < op[0]["qty"] <= q0,
        "PAIR_AT_MOST_1_00": len(op) == 2 and op[0]["price"] + op[1]["price"] <= OPEN_PAIR_MAX,
    }, t=None if first is None else first["t"], legs=[(s["side"], s["price"], s["qty"]) for s in op])


def p_taker(rec: Recorder, env: Mapping[str, str]) -> Dict[str, Any]:
    from src import l5_btc5m_execution as X
    cap, loss, wait = (_d(env.get(X.WW_OPEN_TAKER_CAP_ENV)), _d(env.get(X.WW_OPEN_TAKER_LOSS_ENV)),
                       _d(env.get(X.WW_OPEN_TAKER_WAIT_ENV)))
    tk = [s for s in rec.sends if s["post_only"] is not True]
    s = tk[0] if tk else None
    held = [x for x in SIDES if s is not None and s["inv"][x]["qty"] > 0]
    seen = next((st["t"] for st in rec.steps if any(st["inv"][x]["qty"] > 0 for x in SIDES)), None)
    ev: Dict[str, Any] = {"orders": len(tk)}
    ok = {"ONE_TAKER_ORDER": len(tk) == 1, "ALLOWANCE_READABLE": None not in (cap, loss, wait),
          "REASON_TAKER_OPEN_COMPLETE": s is not None and s["reason"] == "TAKER_OPEN_COMPLETE"
          and s["post_only"] is False,
          "ONE_SIDE_HELD_ORDER_ON_THE_EMPTY_SIDE": len(held) == 1 and s["side"] != held[0]}
    if len(held) == 1 and None not in (cap, loss, wait) and seen is not None:
        h = s["inv"][held[0]]
        pair = h["cost"] / h["qty"] + s["price"]
        fee = (rec.fee_coef * s["qty"] * s["price"] * (D("1") - s["price"])).quantize(TICK, rounding="ROUND_CEILING")
        cost = s["qty"] * (pair - D("1")) + fee
        ok.update({"QTY_IS_THE_STRANDED_QTY": s["qty"] == h["qty"], "PAIR_WITHIN_PACKAGE_CAP": pair <= cap,
                   "LOSS_WITHIN_PACKAGE_ALLOWANCE": cost <= loss, "NOT_BEFORE_PACKAGE_WAIT": s["t"] - seen >= wait})
        ev.update(t=s["t"], strand_seen_t=seen, side=s["side"], price=s["price"], qty=s["qty"], pair=pair,
                  loss_incl_fee=cost, pair_cap=cap, max_loss=loss, wait_s=wait)
    else:
        ok["ALLOWANCE_CHECKED"] = False
    return _check(ok, **ev)


def _rungs(rec: Recorder) -> List[Dict[str, Any]]:
    """Rung orders that reached the transport: the step's record names a NEW LADDER_RUNG leg they match."""
    out = []
    for st in rec.steps:
        for l in _legs(st, "LADDER_RUNG"):
            for s in st["sends"]:
                if s["side"] == l.get("side") and s["price"] == _d(l.get("price")) and s["qty"] == _d(l.get("qty")):
                    out.append(dict(s, st=st))
    return out


def _lots_one_sided(rec: Recorder, upto_step: int, side: str) -> List[tuple]:
    """(price, qty) of every fill on `side` known by the end of step index `upto_step` (other side empty:
    every fill is an open lot)."""
    if upto_step < 0 or upto_step >= len(rec.steps):
        return []
    return [(_d(r["price"]), _d(r["filled_qty"])) for r in rec.steps[upto_step]["rows"]
            if r.get("side") == side and (_d(r.get("filled_qty")) or ZERO) > 0]


def p_rung(rec: Recorder, env: Mapping[str, str]) -> Dict[str, Any]:
    lim = _d(rec.limits.get("unmatched_usd"))
    rungs = _rungs(rec)
    #: the certifying rung: sent while the other side is empty (a stranded opening)
    r = next((x for x in rungs if x["inv"][DOWN if x["side"] == UP else UP]["qty"] == 0), None)
    ok = {"A_RUNG_REACHED_THE_TRANSPORT": r is not None, "UNMATCHED_LIMIT_READABLE": lim is not None}
    ev: Dict[str, Any] = {"rungs_sent": len(rungs), "unmatched_limit": lim}
    if r is not None and lim is not None:
        held = r["inv"][r["side"]]
        lots = _lots_one_sided(rec, r["step"] - 1, r["side"])
        after = next((st for st in rec.steps[r["step"]:] if st["inv"][r["side"]]["qty"] == held["qty"] + r["qty"]),
                     None)
        other = DOWN if r["side"] == UP else UP
        ok.update({
            "ON_THE_HELD_SIDE": held["qty"] > 0,
            "POST_ONLY_ONE_TICK_UNDER_BID": one_tick_under(r),
            "AT_LEAST_0_05_UNDER_THE_CHEAPEST_LOT": bool(lots) and r["price"] <= min(p for p, _ in lots) - LADDER_STEP,
            "COST_WITH_RUNG_WITHIN_UNMATCHED_LIMIT": held["cost"] + r["price"] * r["qty"] <= lim,
            "NOT_WHILE_THE_OPENING_RECOVERY_IS_OPEN": _why(r["st"], "R3") != "OPENING_RECOVERY_OPEN" and not any(
                _legs(st, "LADDER_RUNG") for st in rec.steps if _why(st, "R3") == "OPENING_RECOVERY_OPEN"),
            "FILLED": rec.filled(r) == r["qty"],
            "ONE_SIDED_COST_AFTER_FILL_WITHIN_LIMIT": after is not None and after["inv"][other]["qty"] == 0
            and after["inv"][r["side"]]["cost"] <= lim,
            "EVERY_RUNG_ONE_TICK_UNDER_BID": all(one_tick_under(x) for x in rungs),
        })
        ev.update(t=r["t"], side=r["side"], price=r["price"], qty=r["qty"], lots=lots,
                  cost_before=held["cost"], cost_after=None if after is None else after["inv"][r["side"]]["cost"])
    return _check(ok, **ev)


def p_completion(rec: Recorder, env: Mapping[str, str]) -> Dict[str, Any]:
    #: looks at which the completion was out of reach: one side held, the rule names the cap, nothing sent
    held_steps = [i for i, st in enumerate(rec.steps) if "ABOVE_COMPLETION_CAP" in _why(st, "R2")
                  and sum(1 for x in SIDES if st["inv"][x]["qty"] > 0) == 1]
    first = held_steps[0] if held_steps else None
    comp = None
    if first is not None:
        for st in rec.steps[first + 1:]:
            for l in _legs(st, "COMPLEMENT"):
                for s in st["sends"]:
                    if (comp is None and s["side"] == l.get("side") and s["price"] == _d(l.get("price"))
                            and s["inv"][s["side"]]["qty"] == 0):
                        comp = s
    ok = {"COMPLETION_OUT_OF_REACH_FIRST": first is not None,
          "NOTHING_SENT_WHILE_OUT_OF_REACH": bool(held_steps) and not any(rec.steps[i]["sends"] for i in held_steps),
          "A_COMPLETION_REACHED_THE_TRANSPORT_AFTERWARDS": comp is not None}
    ev: Dict[str, Any] = {"out_of_reach_steps": len(held_steps)}
    if comp is not None:
        o = UP if comp["side"] == DOWN else DOWN
        lot = comp["inv"][o]
        pair = lot["cost"] / lot["qty"] + comp["price"]
        ok.update({"POST_ONLY_ONE_TICK_UNDER_BID": one_tick_under(comp),
                   "FOR_THE_HELD_QTY": comp["qty"] == lot["qty"],
                   "PAIR_AT_MOST_0_99": pair <= COMPLETE_PAIR_MAX,
                   "FILLED": rec.filled(comp) == comp["qty"]})
        ev.update(t=comp["t"], side=comp["side"], price=comp["price"], qty=comp["qty"], pair=pair,
                  out_of_reach_from_t=rec.steps[first]["t"])
    return _check(ok, **ev)


def p_rebalance(rec: Recorder, env: Mapping[str, str]) -> Dict[str, Any]:
    rung = next((x for x in _rungs(rec) if x["inv"][DOWN if x["side"] == UP else UP]["qty"] == 0
                 and rec.filled(x) == x["qty"]), None)
    ok = {"A_FILLED_RUNG_FIRST": rung is not None}
    ev: Dict[str, Any] = {}
    if rung is not None:
        heavy, light = rung["side"], (DOWN if rung["side"] == UP else UP)
        #: the open lots once the rung filled, cheapest first (the order the rule completes them in)
        lots = sorted(_lots_one_sided(rec, rung["step"] - 1, heavy) + [(rung["price"], rung["qty"])])
        need = sum(q for _, q in lots)
        comps = []
        for st in rec.steps[rung["step"]:]:
            for s in st["sends"]:
                if (s["side"] == light and s["post_only"] is True and rec.filled(s) == s["qty"]
                        and sum(c["qty"] for c in comps) < need):
                    comps.append(s)
        pairs = list(zip(lots, comps))
        bal = None
        if comps:
            bal = next((st for st in rec.steps[comps[-1]["step"]:]
                        if st["inv"][UP]["qty"] == st["inv"][DOWN]["qty"] == need), None)
        ok.update({
            "ONE_COMPLETION_PER_LOT": len(comps) == len(lots) and all(c["qty"] == q for (_, q), c in pairs),
            "EACH_POST_ONLY_ONE_TICK_UNDER_BID": bool(comps) and all(one_tick_under(c) for c in comps),
            "EACH_PAIR_AT_MOST_0_99": bool(pairs) and all(p + c["price"] <= COMPLETE_PAIR_MAX for (p, _), c in pairs),
            "BALANCED_AFTERWARDS": bal is not None,
        })
        if bal is not None:
            locked = need - (bal["inv"][UP]["cost"] + bal["inv"][DOWN]["cost"])
            by_pair = sum(q * (D("1") - p - c["price"]) for (p, q), c in pairs)
            fills = {s: sum((_d(r["filled_qty"]) or ZERO) for r in bal["rows"] if r.get("side") == s) for s in SIDES}
            cost = sum((_d(r["filled_cost"]) or ZERO) for r in bal["rows"])
            ok.update({
                "NO_OPEN_LOT_LEFT": not ((bal.get("trace") or {}).get("lots") or []),
                "LOCKED_PROFIT_POSITIVE": locked > 0,
                "LOCKED_PROFIT_IS_THE_SUM_OVER_THE_PAIRS": locked == by_pair,
                "EVERY_FILL_IN_THE_LEDGER_ONCE": all(fills[s] == bal["inv"][s]["qty"] for s in SIDES)
                and cost == bal["inv"][UP]["cost"] + bal["inv"][DOWN]["cost"],
            })
            ev.update(balanced_t=bal["t"], qty_per_side=need, locked_profit=locked, sum_over_pairs=by_pair)
        ev.update(lots=lots, completions=[(c["t"], c["price"], c["qty"]) for c in comps])
    return _check(ok, **ev)


def _accum_steps(rec: Recorder) -> List[Dict[str, Any]]:
    out = []
    for st in rec.steps:
        s = st["sends"]
        if (len(s) == 2 and len(_legs(st, "ACCUM_2S")) == 2 and {x["side"] for x in s} == set(SIDES)
                and all(x["inv"][UP]["qty"] == x["inv"][DOWN]["qty"] > 0 for x in s)):
            out.append(st)
    return out


def p_accumulate(rec: Recorder, env: Mapping[str, str], *, cycles: int = 1) -> Dict[str, Any]:
    acc = _accum_steps(rec)
    ret = [retention_ok(st["rows"], rec.retain_frac) for st in acc]
    held = [st["sends"][0]["inv"][UP]["qty"] for st in acc]
    return _check({
        "BOTH_SIDES_SENT_FROM_BALANCED_INVENTORY": len(acc) >= 1,
        "RETENTION_STRICT_IN_THE_PACKAGE": rec.retention == "STRICT" and rec.retain_frac is not None,
        "EACH_POST_ONLY_ONE_TICK_UNDER_BID": bool(acc) and all(one_tick_under(s) for st in acc for s in st["sends"]),
        "EQUAL_QTY": bool(acc) and all(st["sends"][0]["qty"] == st["sends"][1]["qty"] > 0 for st in acc),
        "PAIR_AT_MOST_1_00": bool(acc) and all(st["sends"][0]["price"] + st["sends"][1]["price"] <= OPEN_PAIR_MAX
                                               for st in acc),
        "RETENTION_HOLDS_ON_THE_WHOLE_SET": bool(ret) and all(r["ok"] for r in ret),
        "AGAIN_AFTER_A_LOT_WAS_COMPLETED": len(acc) >= cycles and (cycles < 2 or held[-1] > held[0]),
    }, steps=[st["t"] for st in acc], held_before=held, retain_frac=rec.retain_frac,
        retention=[(r.get("worst_reserved"), r.get("required")) for r in ret])


def p_no_deeper(rec: Recorder, env: Mapping[str, str], *, strand: bool = False) -> Dict[str, Any]:
    makers = [s for s in rec.sends if s["post_only"] is True]
    kept_outside = [(st["t"], x.get("side")) for st in rec.steps
                    for x in ((st.get("trace") or {}).get("resting") or [])
                    if x.get("verdict") == "OUTSIDE" and x.get("then") == "KEPT"]
    ok = {"POST_ONLY_ORDERS_WERE_SENT": bool(makers),
          "EVERY_POST_ONLY_ORDER_EXACTLY_ONE_TICK_UNDER_ITS_BID": all(one_tick_under(s) for s in makers),
          "NO_ORDER_FOUND_OUTSIDE_THE_TICK_IS_KEPT": not kept_outside}
    ev: Dict[str, Any] = {"post_only_orders": len(makers),
                          "not_one_tick": [(s["t"], s["side"], s["price"]) for s in makers if not one_tick_under(s)]}
    if strand:
        #: looks at which one side was held and the only price the cap allows the light side lay TWO OR MORE
        #: ticks under its bid: the rule must send NO light-side order there (post-only or crossing) and leave
        #: no light-side bid resting. (A held-side rung in such a look is not a completion bid; it is held to
        #: one tick under its own bid by the line above, like every other post-only order.)
        deep = []
        for st in rec.steps:
            h = [x for x in SIDES if st["inv"][x]["qty"] > 0]
            if len(h) != 1 or "ABOVE_COMPLETION_CAP" not in _why(st, "R2"):
                continue
            light = DOWN if h[0] == UP else UP
            lots = [(_d(r["price"])) for r in st["rows"] if r.get("side") == h[0]
                    and (_d(r.get("filled_qty")) or ZERO) > 0]
            bid = side_bid(light, st["book"])
            if bid is None or not lots or bid - TICK <= COMPLETE_PAIR_MAX - min(lots):
                continue
            resting = [r for r in st["rows"] if r.get("side") == light and r.get("post_only") is True
                       and r.get("state") in ("NEW", "LIVE", "UNCERTAIN")]
            deep.append((st["t"], bool([s for s in st["sends"] if s["side"] == light]), bool(resting)))
        ok.update({"COMPLETION_ONLY_REACHABLE_DEEPER_FOR_10_LOOKS": len(deep) >= STRAND_MIN_STEPS,
                   "NO_LIGHT_SIDE_ORDER_SENT_THERE": bool(deep) and not any(s for _, s, _ in deep),
                   "NO_LIGHT_SIDE_BID_LEFT_RESTING_THERE": bool(deep) and not any(r for _, _, r in deep[1:])})
        ev.update(deep_only_steps=len(deep), deep_from_t=deep[0][0] if deep else None,
                  deep_to_t=deep[-1][0] if deep else None)
    return _check(ok, **ev)


def p_stale(rec: Recorder, env: Mapping[str, str]) -> Dict[str, Any]:
    ok: Dict[str, bool] = {"STALE_INTERVALS_SCRIPTED": bool(rec.stale),
                           "STEP_RECORD_COMPLETE": rec.events == len(rec.steps)}
    ev: Dict[str, Any] = {}
    stale = [st for st in rec.steps if rec.in_stale(st["t"])]
    per = [sum(1 for st in stale if a <= st["t"] < b) for a, b in rec.stale]

    def named(st):
        tr = st.get("trace") or {}
        resting = tr.get("resting") or []
        return ("BOOK_UNREADABLE" in str(tr.get("why") or {})
                or (bool(resting) and all(x.get("verdict") == "BOOK_STALE" and x.get("then") == "KEPT"
                                          for x in resting)))
    ok.update({
        "TWO_LOOKS_IN_EVERY_STALE_INTERVAL": bool(per) and all(n >= 2 for n in per),
        "STEP_BOOK_UNPRICED_AND_REASON_NAMED": bool(stale) and all(
            side_bid(UP, st["book"]) is None and st["book_reason"] == STALE_REASON for st in stale),
        "NO_ORDER_SENT_ON_A_STALE_BOOK": not any(st["sends"] for st in stale) and not any(
            rec.in_stale(s["t"]) for s in rec.sends),
        "NO_CANCEL_ON_A_STALE_BOOK": bool(stale) and all(st["cancelled"] == 0 for st in stale),
        "THE_RULE_NAMES_THE_REFUSAL": bool(stale) and all(named(st) for st in stale),
    })
    #: sending resumes: the first look after the first interval sends the opening, one tick under the bid
    fresh = next((st for st in rec.steps if rec.stale and st["t"] >= rec.stale[0][1]), None)
    ok["OPENING_SENT_ON_THE_FIRST_FRESH_BOOK"] = (
        fresh is not None and len(fresh["sends"]) == 2 and all(one_tick_under(s) for s in fresh["sends"])
        and all(s["inv"][x]["qty"] == 0 for s in fresh["sends"] for x in SIDES))
    #: an order kept through the second interval is examined again on the first fresh look after it
    if len(rec.stale) > 1:
        kept = [st for st in stale if st["t"] >= rec.stale[1][0] and ((st.get("trace") or {}).get("resting"))]
        after = next((st for st in rec.steps if st["t"] >= rec.stale[1][1]), None)
        again = [] if after is None else ((after.get("trace") or {}).get("resting") or [])
        ok["RESTING_ORDER_EXAMINED_AGAIN_WHEN_FRESH"] = bool(kept) and bool(again) and all(
            x.get("verdict") != "BOOK_STALE" for x in again)
    ev.update(stale_looks=per, stale_age_s=STALE_AGE_S, first_fresh_t=None if fresh is None else fresh["t"],
              first_fresh_orders=[] if fresh is None else [(s["side"], s["price"]) for s in fresh["sends"]])
    return _check(ok, **ev)


def predicates(name: str, rec: Recorder, env: Mapping[str, str]) -> Dict[str, Dict[str, Any]]:
    """The capabilities REQUIRED_IN asks of scenario `name`, judged on its record."""
    table: Dict[str, Callable[[], Dict[str, Any]]] = {
        "sr_a_open_one_tick_under_bid": lambda: p_open(rec, env),
        "sr_b_stranded_taker_recovery": lambda: p_taker(rec, env),
        "sr_c_falling_side_rung": lambda: p_rung(rec, env),
        "sr_d_completion_on_return": lambda: p_completion(rec, env),
        "sr_e_rebalance_after_reversal": lambda: p_rebalance(rec, env),
        "sr_f_accumulate_from_balanced": lambda: p_accumulate(
            rec, env, cycles=2 if name == "sr_reprice_complete_accumulate" else 1),
        "sr_g_refuses_deeper_than_one_tick": lambda: p_no_deeper(rec, env, strand=name == "sr_stranded_rung_rebalance"),
        "sr_h_refuses_stale_book": lambda: p_stale(rec, env),
    }
    out = {}
    for cap in CAPS:
        if name not in REQUIRED_IN[cap]:
            continue
        try:
            out[cap] = table[cap]()
        except Exception as exc:                               # noqa: BLE001 - an unreadable record is a FAIL
            out[cap] = _res(False, ["PREDICATE_ERROR:%s" % type(exc).__name__])
    return out


def run_scenario(env: Mapping[str, str], name: str, *, conservative: D, venue: D, workdir: str) -> Dict[str, Any]:
    """One simple-rules scenario through `A.run_scenario` (the production Session on the simulated venue),
    observed by a Recorder. A run the readiness refused, or that raised, passes nothing."""
    spec = SCENARIOS[name]
    rec = Recorder(spec["stale"])
    out = A.run_scenario(env, name, spec["book"], conservative=conservative, venue=venue, workdir=workdir,
                         prepare=rec.prepare, inspect=rec.inspect)
    admitted = out.get("preflight") == "PASSED" and not out.get("error")
    pred = predicates(name, rec, env)
    if not admitted:
        for v in pred.values():
            v["ok"] = False
            v["missing"] = ["RUN_NOT_ADMITTED"] + v["missing"]
    out["simple_rules"] = {"steps": len(rec.steps), "predicates": pred}
    return out


def simulate(env: Mapping[str, str], *, conservative_headroom: Any, venue_headroom: Any = "20.7",
             workdir: Optional[str] = None) -> Dict[str, Any]:
    """The simple-rules set: per scenario the run summary and predicates; per capability PASS/FAIL (shown in
    EVERY scenario REQUIRED_IN names); failures in the same vocabulary as `A.simulate_admission`."""
    cons, ven = D(str(conservative_headroom)), D(str(venue_headroom))
    runs: Dict[str, Dict[str, Any]] = {}
    with contextlib.ExitStack() as stack:
        base = workdir or stack.enter_context(tempfile.TemporaryDirectory(prefix="l5adm-sr-"))
        for name in SCENARIOS:
            wd = os.path.join(base, name)
            os.makedirs(wd, exist_ok=True)
            runs[name] = run_scenario(env, name, conservative=cons, venue=ven, workdir=wd)
    caps = {c: "PASS" if all((runs[n]["simple_rules"]["predicates"].get(c) or {}).get("ok") is True
                             for n in REQUIRED_IN[c]) else "FAIL" for c in CAPS}
    resv = {n: {k: v for k, v in r["refusals"].items() if "RESERVATION" in k} for n, r in runs.items()}
    resv.update({n: dict(resv.get(n) or {}, **{"recovery:" + k: v for k, v in r["recovery_outcomes"].items()
                                              if "RESERVATION" in k}) for n, r in runs.items()})
    resv = {n: v for n, v in resv.items() if v}
    failures = [c for c, v in caps.items() if v != "PASS"]
    for n, r in runs.items():
        if r.get("error") or r.get("preflight") != "PASSED":
            failures.append("RUN_FAILED:%s:%s" % (n, r.get("error") or r.get("preflight_failed")))
    if not all(r.get("maker_only", True) for r in runs.values()):
        failures.append("SEED_ORDER_NOT_POST_ONLY:simple_rules")
    return {"capabilities": caps, "reservation_refusals": resv, "runs": runs, "failures": failures,
            "ok": not failures and not resv}


def extend(rep: Dict[str, Any], env: Mapping[str, str], *, conservative_headroom: Any,
           venue_headroom: Any = "20.7", workdir: Optional[str] = None) -> Dict[str, Any]:
    """Add the simple-rules set to an `A.simulate_admission` report, in place. Only ever ADDS failures: the
    six scenarios' verdicts and failures stay as they are, and the report is ok only if both sets are."""
    sr = simulate(env, conservative_headroom=conservative_headroom, venue_headroom=venue_headroom,
                  workdir=workdir)
    rep["simple_rules"] = sr
    rep["failures"] = list(rep.get("failures") or []) + sr["failures"]
    for n, v in sr["reservation_refusals"].items():
        rep.setdefault("reservation_refusals", {})[n] = v
    if sr["reservation_refusals"] and "SHARED_RESERVATION_REFUSALS" not in rep["failures"]:
        rep["failures"].append("SHARED_RESERVATION_REFUSALS")
    rep["ok"] = bool(rep.get("ok")) and not rep["failures"]
    return rep
