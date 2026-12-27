"""BTC5m ADMISSION, INDEPENDENT ACCUMULATION V1 SET (offline; reads nothing live, arms nothing, changes nothing).

Runs BESIDE the legacy sets: tests/l5_btc5m_admission_check.py (the six standard runs) and
tests/l5_btc5m_inventory_first_admission.py (the 43 `if_*` scenarios) are not edited and still run; their
verdicts stay in the report. This set is selected ONLY when the lane's seed parameters carry
`independent_v1` true. `LEGACY_43` records, line by line, what each legacy scenario means for this strategy.

EVERY FIGURE HERE IS A SCRIPTED SIMULATION. Scripted books on the simulated venue, scripted fills, scripted
settlement. None is a trading result, realized or expected, and none is evidence of a fill rate, a queue
position or a positive expectation.

THE MAKER FILL MODEL (stated; `apply_fills`). UP mid is scripted; UP bid = mid - 0.01, UP ask = mid + 0.01,
DOWN is the complement. The book is sampled when the lane polls it (every 5 s). A resting bid at p on side S

  THROUGH          fills ONLY when the scripted market offers at or through its price: S's scripted ask is at
                   or below p. Quantity: the whole remainder, or `through_qty` contracts a poll when the
                   scenario states one (partial fills).
  AT_AFTER_QUEUE   S's scripted bid equals p and its ask is above p: nobody offers at p. It fills only what
                   the scenario's stated `touch_qty` (contracts traded at p a poll) leaves after the stated
                   `queue_ahead` contracts resting in front of it. Default: nothing.
  AT_ALONE         S's scripted bid is BELOW p and its ask above p: our order is alone at its price (it IS the
                   best bid). It fills only the stated `touch_qty` a poll (no queue). Default: nothing.
                   `touch_window` (t0, t1) limits both AT rules to those seconds.
  never            on a book move that does not bring an offer to its price, and never because the bid moved
                   away below it. Nothing is filled because the strategy wants it.

THE BOOK THE LANE READS INCLUDES ITS OWN RESTING BID (`with_own_orders`): where our bid is above the scripted
best bid of its side and below that side's ask, it is that side's best bid, on the polled book and on the
authenticated-stream double alike, as it would be at a venue.

THE TWO CAMPAIGN RUNS (ia_restart_mid, ia_three_windows) use the legacy multi-window driver
(tests/test_l5_btc5m_simple_rules_windows.py), whose rule is: a WHOLE fill when that side's scripted ask is
at or below the order's price (the THROUGH rule above), plus fills the scenario scripts by hand at a stated
second (ia_restart_mid: 0.04 of the 0.10 add at 45 s while the UP bid equals its price, the other 0.06
resting at the restart). Their lines carry `fill_rule`.

Commission: the simulated venue states 0 on every order row (the repository's record of the venue's maker
commission); `fee` states a flat amount an order as a STRESS, `fee_unstated` removes the statement.

GRADES (criteria are stated here, not read from the module under test). Every run is judged by `common`
(G1..G10, G14, G15); a scenario then has its own verdict, which FAILS when its precondition was not exercised.

  G1  maker-only     every intent post-only; price <= that side's bid - 0.01 and < its ask on the book of the send
  G2  one order      never more than one order open at the venue or in the ledger after any step
  G3  downside       worst settlement over held + each outstanding order + all of them >= -0.10 after every
                     step, and both final payoffs >= -0.10, commission included
  G4  retention      once a positive worst case is held, it never falls below 50% of the best one held before
  G5  late / cutoff  a risk-adding order is <= 0.05 from 240 s; none from 260 s; nothing sent from 270 s;
                     no risk-adding order still RESTING at the venue when a step after 260 s begins
  G6  cancellation   nothing left open at the venue or in the ledger at the end
  G7  ceiling        every buy of the light side: its price + its commission a share (the stated flat amount
                     over its quantity) + the heavy side's all-in average cost at that send <= 0.98
  G8  ladder         a same-side add is priced >= 0.05 below the last fill of that side; imbalance <= 0.20
                     shares HELD after every step, and held + the order being sent <= 0.20 at every send
  G9  counts         <= 10 sends; a risk-adding order only while fewer than 4 orders were sent; attempts
                     given up before the order POST <= 6 for buys of the light side and <= 6 for the rest;
                     ledger rows of the window <= 22 (10 + 6 + 6)
  G16 dust fill      under a stated flat commission f no buy of the light side is sent whose smallest fill
                     (0.01) would pay less than f at settlement: 0.01 x (1 - price) >= f
  G10 hard limits    exposure, side, unmatched, window loss of the lane's own stage table, after every step
  G14 integrity      preflight PASSED, no error, ledger readable every step, quantities reconciled, no
                     FLOOR_ALREADY_BREACHED, no reservation refusal, order kind as the inventory says
  G15 order validity quantity and price on the cent grid, 0.01 <= price <= 0.99, quantity >= 0.01

Imports the offline test doubles under tests/; never used by a service.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import tempfile
from decimal import Decimal as D
from typing import Any, Callable, Dict, List, Mapping, Optional

from tests import l5_btc5m_admission_check as A
from tests import l5_btc5m_inventory_first_admission as IFA

UP, DOWN = "UP", "DOWN"
SIDES = (UP, DOWN)
LABEL = "SCRIPTED SIMULATION"
ZERO, TICK = D("0"), D("0.01")
#: THE ADMISSION CRITERIA of this strategy. Stated here, not read from the module under test.
DOWNSIDE_USD = D("0.10")
RETAIN_MIN = D("0.5")
CLIP = D("0.10")
LATE_CLIP = D("0.05")
LATE_CLIP_FROM_S = 240.0
LAST_NEW_RISK_S = 260.0
STOP_S = 270.0
MAX_IMBALANCE = D("0.20")
LADDER_STEP = D("0.05")
RISK_SENDS = 4
TOTAL_SENDS = 10
CEILING_MAX = D("0.98")
ABORTS_PER_CLASS = 6
#: the durable class marker the executor writes on a buy of the light side (stated here, not imported)
REDUCE_CLASS = "REDUCING"
MARKET_BOOK_MAX_AGE_S = 10.0
RISK_ADDING = ("START", "ACCUMULATE")


def selected(env: Mapping[str, str]) -> bool:
    try:
        doc = json.loads(env.get("L5_BTC5M_WINWIN_SEED_PARAMS") or "null")
    except ValueError:
        return False
    return (env.get(IFA.SELECTOR) == "ON" and isinstance(doc, dict)
            and doc.get("independent_v1") is True)


def other(side: str) -> str:
    return DOWN if side == UP else UP


def side_quote(book: Mapping[str, Any], side: str):
    bid, ask = D(str(book["bid"])), D(str(book["ask"]))
    return (bid, ask) if side == UP else (D(1) - ask, D(1) - bid)


def lin(points: List[tuple]) -> Callable[[float], Dict]:
    """UP mid linear between the points, rounded to the cent."""
    def book(t):
        pts = [(float(a), float(b)) for a, b in points]
        if t <= pts[0][0]:
            m = pts[0][1]
        elif t >= pts[-1][0]:
            m = pts[-1][1]
        else:
            m = next(y0 + (y1 - y0) * (t - x0) / (x1 - x0)
                     for (x0, y0), (x1, y1) in zip(pts, pts[1:]) if x0 <= t <= x1)
        m = D(str(round(m, 2)))
        return {"bid": m - TICK, "ask": m + TICK, "age_s": 0.1}
    return book


def mirror(path):
    def book(t):
        b = path(t)
        return dict(b, bid=D(1) - D(str(b["ask"])), ask=D(1) - D(str(b["bid"])))
    return book


def apply_fills(sim, book, t, model: Mapping[str, Any], log: List[Dict[str, Any]]) -> None:
    """THE MAKER FILL MODEL (module docstring). Scripted; every fill it grants is recorded with its rule."""
    v = sim.venue
    for oid, o in list(v.by_oid.items()):
        if oid in v.full or oid in v.retired or o.get("post_only") is not True:
            continue
        px, qty, cum = D(str(o["price"])), D(str(o["qty"])), D(str(v.cum[oid]))
        bid, ask = side_quote(book, o["side"])
        left, got, rule = qty - cum, ZERO, None
        if ask <= px:
            part = model.get("through_qty")
            got, rule = (left if part is None else min(left, D(str(part)))), "THROUGH"
        elif (bid <= px and D(str(model.get("touch_qty") or 0)) > 0
              and (model.get("touch_window") is None
                   or float(model["touch_window"][0]) <= t < float(model["touch_window"][1]))):
            # the ask is ABOVE our price: nobody is offering at it. Only the stated traded quantity
            # reaches the price; with the scripted bid AT our price the stated queue is served first,
            # with the scripted bid BELOW it our order is alone at its price (no queue)
            trade = D(str(model["touch_qty"]))
            if bid == px:
                seen = model.setdefault("_queue", {})
                ahead = seen.setdefault(oid, D(str(model.get("queue_ahead") or 0)))
                eat = min(ahead, trade)
                seen[oid] = ahead - eat
                got, rule = min(left, trade - eat), "AT_AFTER_QUEUE"
            else:
                got, rule = min(left, trade), "AT_ALONE"
        if got > 0:
            v.fill(oid, cum + got)
            log.append({"t": round(t, 2), "side": o["side"], "price": str(px), "qty": str(got),
                        "cum": str(cum + got), "rule": rule, "label": LABEL, "oid": str(oid),
                        "ask": str(ask), "bid": str(bid)})


def with_own_orders(sim, book: Mapping[str, Any]) -> Dict[str, Any]:
    """The scripted book AS THE LANE WOULD READ IT: our own resting bid is part of the book. A bid of ours
    above the scripted best bid of its side IS that side's best bid (never at or through the scripted ask
    of its side: such an order is filled by `apply_fills` first). Nothing else is changed."""
    out = dict(book)
    bid, ask = D(str(book["bid"])), D(str(book["ask"]))
    v = sim.venue
    for oid, o in v.by_oid.items():
        if oid in v.full or oid in v.retired or o.get("post_only") is not True:
            continue
        px = D(str(o["price"]))
        if o["side"] == UP and bid < px < ask:
            bid = px
        elif o["side"] == DOWN and bid < D(1) - px < ask:
            ask = D(1) - px
    out["bid"], out["ask"] = bid, ask
    return out


class GapBook:
    """The authenticated stream double for the feed-gap scenario: between `t0` and `t1` the socket stays
    fresh (heartbeats) while this market's own book is stale, in the way `mode` states."""

    def __init__(self, inner, now, t0, t1, mode):
        self.inner, self.now, self.t0, self.t1, self.mode = inner, now, t0, t1, mode

    def snapshot(self, slug):
        snap = self.inner.snapshot(slug)
        if isinstance(snap, dict) and self.t0 <= self.now() < self.t1:
            if self.mode == "gap":
                snap["gap_suspected"] = True
            elif self.mode == "disconnected":
                snap["connected"] = False
            else:
                snap["btc5m_full_age_s"] = 60.0
                snap["slug_frame_age_s"] = 60.0
        return snap


def run(env: Mapping[str, str], name: str, path, *, workdir: str, settle: str = "1",
        model: Optional[Dict[str, Any]] = None, fee: Optional[str] = None, fee_unstated: bool = False,
        reject: int = 0, gap: Optional[tuple] = None, cons: D = D("1.18"), ven: D = D("1.18"),
        presend: Optional[tuple] = None, clock_jump: Optional[tuple] = None,
        age: Optional[Callable[[float], Optional[float]]] = None) -> Dict[str, Any]:
    """One window of the production Session and executor on the simulated venue, with this set's fill
    model in place of the harness's whole-order touch rule.

    `presend` (t_from, delta): from t_from the read made JUST BEFORE each send shows the UP book `delta`
    higher than the book the decision was made on (scripted; a book that keeps moving between the two reads).
    `clock_jump` (t_at, seconds): the step that starts at t_at takes `seconds` longer before it sends
    (scripted; a slow step that crosses a time boundary between its decision and its send).
    `age` (t -> seconds or None): the AGE of the book the runner hands the step at t (scripted; the step
    book itself is old, as distinct from `gap`, where the authenticated stream's market book is).

    Recorded for the grader besides the legacy per-step log: `resting` (what was at the venue when each
    step began: second, side, remainder, price, and whether it adds risk on the inventory held then) and
    `cancel_times` (the second of every cancel the venue received, the close included)."""
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    model = dict(model or {})
    fills: List[Dict[str, Any]] = []
    state: Dict[str, Any] = {}

    resting: List[Dict[str, Any]] = []
    cancel_times: List[float] = []

    def before(sim, t, _open):
        t0 = F.T0.timestamp()
        try:
            inv = sim.ex.inventory(F.M0)
            for oid in _open:
                o = sim.venue.by_oid[oid]
                mine, oth = D(str(inv[o["side"]]["qty"])), D(str(inv[other(o["side"])]["qty"]))
                resting.append({"t": t, "side": o["side"], "price": str(o["price"]),
                                "qty": str(o["qty"]),
                                "left": str(D(str(o["qty"])) - D(str(sim.venue.cum[oid]))),
                                "risk_adding": not mine < oth})
        except Exception as exc:                                                          # noqa: BLE001
            resting.append({"t": t, "unreadable": type(exc).__name__})
        if not getattr(sim.venue.cancel, "_ia", False):
            real_cancel = sim.venue.cancel

            def cancel(*a, **k):
                cancel_times.append(round(sim.clock() - t0, 2))
                return real_cancel(*a, **k)
            cancel._ia = True                                                             # noqa: SLF001
            sim.venue.cancel = cancel
        if presend is not None and not getattr(sim.ex.presend_quote, "_ia", False):
            real_pq = sim.ex.presend_quote

            def shifted():
                out = real_pq()
                if (isinstance(out, dict) and out.get("ok") is True
                        and sim.clock() - t0 >= float(presend[0])):
                    out = dict(out, bid=str(D(str(out["bid"])) + D(str(presend[1]))),
                               ask=str(D(str(out["ask"])) + D(str(presend[1]))))
                    state["presend_shifted"] = state.get("presend_shifted", 0) + 1
                return out
            shifted._ia = True                                                            # noqa: SLF001
            sim.ex.presend_quote = shifted
        if clock_jump is not None and t >= float(clock_jump[0]) and "jumped" not in state:
            state["jumped"] = t
            sim.clock.t += float(clock_jump[1])
        if state.get("on"):
            return
        state["on"] = True

        def book(_market):
            now = sim.clock() - t0
            q = path(now)
            apply_fills(sim, q, now, model, fills)
            return with_own_orders(sim, q)
        sim.session.book_fn = book
        #: the authenticated stream double mirrors `sim.path`: it shows our own resting bid as well
        sim.path = lambda now: with_own_orders(sim, path(now))
        if fee_unstated:
            real = sim.venue.order

            def order(oid):
                row = real(oid)
                row.pop("commissionNotionalTotalCollected", None)
                return row
            sim.venue.order = order
        if gap is not None:
            sim.venue.ws_book = GapBook(sim.venue.ws_book, lambda: sim.clock() - t0, *gap)
    r = IFA.run(env, name, path, cons=cons, ven=ven, workdir=workdir, settle=settle, fee=fee,
                before=before, reject=reject, age=age)
    r["ia"] = {"fills": fills, "path": path, "fee": fee, "presend_shifted": state.get("presend_shifted", 0),
               "resting": resting, "cancel_times": cancel_times,
               "jumped": state.get("jumped"),
               "model": {k: str(v) for k, v in model.items() if not k.startswith("_")}}
    try:
        from src import l5_btc5m_execution as X
        ex = r["if"]["state"]["ex"]
        r["ia"]["rows"] = [{"side": x.get("side"), "class": x.get(X.CYCLE_CLASS_KEY),
                            "aborted": bool(x.get("presend_abort")),
                            "why": (x.get("presend_abort") or {}).get("why")}
                           for x in ex._ledger["orders"].values() if x.get("market") == F.M0]  # noqa: SLF001
    except Exception:                                                                       # noqa: BLE001
        r["ia"]["rows"] = None
    return r


# ------------------------------------------------------------------------------------------- grading

def _sends(r):
    """Every order that reached the transport, with the kind the INVENTORY says it had."""
    out = []
    for i, o in enumerate(r["orders"]):
        out.append({"i": i, "t": o["t"], "side": o["side"], "price": D(str(o["price"])),
                    "qty": D(str(o["qty"])), "post_only": o["post_only"], "kind": IFA.derived_kind(o),
                    "inv_before": o["inv_before"]})
    return out


def common(r: Dict[str, Any], lim: Dict[str, Any]) -> List[str]:
    b, bad = r["if"], []
    if r.get("error") or r.get("preflight") != "PASSED":
        return ["G14_RUN_FAILED:%s" % (r.get("error") or r.get("preflight_failed"))]
    path, sends, log = r["ia"]["path"], _sends(r), b["log"]
    # G1
    if not all(b.get("intents") or [True]) or any(s["post_only"] is not True for s in sends):
        bad.append("G1_NON_POST_ONLY_INTENT")
    for s in sends:
        bid, ask = side_quote(path(s["t"]), s["side"])
        if not (s["price"] <= bid - TICK and s["price"] < ask):
            bad.append("G1_PRICE_%s_NOT_UNDER_THE_BID_%s_AT_%s" % (s["price"], bid, s["t"]))
            break
    # G2
    if any(l["vopen"] > 1 or l["lopen"] > 1 for l in log):
        bad.append("G2_MORE_THAN_ONE_ORDER")
    # G14
    if any(not l["wc"].get("ok") for l in log):
        bad.append("G14_LEDGER_STATE_UNREADABLE_AFTER_A_STEP")
    if (r.get("reconcile") or {}).get("qty_match") is not True:
        bad.append("G14_FINAL_QUANTITIES_NOT_RECONCILED")
    if any(l["why"] == "FLOOR_ALREADY_BREACHED" for l in log):
        bad.append("G14_FLOOR_ALREADY_BREACHED")
    if any(k for k in r.get("refusals", {}) if "RESERVATION" in k):
        bad.append("G14_SHARED_RESERVATION_REFUSAL")
    for l in log:
        if l["sent"]:
            s = next((x for x in sends if x["t"] == l["t"]), None)
            if s is None or s["kind"] != l["kind"]:
                bad.append("G14_ORDER_KIND_%s_AT_%s_IS_NOT_WHAT_THE_INVENTORY_SAYS" % (l["kind"], l["t"]))
                break
    wcs = [(l["t"], l["wc"]) for l in log if l["wc"].get("ok")]
    # G3
    low = [(t, w["worst"]) for t, w in wcs if w["worst"] < -DOWNSIDE_USD]
    if low:
        bad.append("G3_WORST_CASE_%s_BELOW_MINUS_0.10_AT_%s" % (low[0][1], low[0][0]))
    if b.get("payoff") and min(b["payoff"].values()) < -DOWNSIDE_USD:
        bad.append("G3_FINAL_PAYOFF_%s_BELOW_MINUS_0.10" % min(b["payoff"].values()))
    # G4
    peak = None
    for t, w in wcs:
        if peak is not None and w["worst"] < RETAIN_MIN * peak:
            bad.append("G4_WORST_CASE_%s_BELOW_HALF_OF_HELD_FLOOR_%s_AT_%s" % (w["worst"], peak, t))
            break
        if w["held_floor"] > 0:
            peak = w["held_floor"] if peak is None else max(peak, w["held_floor"])
    b["peak_held_floor"] = None if peak is None else str(peak)
    # G5
    for s in sends:
        if s["t"] >= STOP_S:
            bad.append("G5_SENT_AT_%s_AFTER_270S" % s["t"])
        elif s["kind"] in RISK_ADDING and s["t"] >= LAST_NEW_RISK_S:
            bad.append("G5_RISK_ADDING_ORDER_AT_%s_FROM_260S" % s["t"])
        elif s["kind"] in RISK_ADDING and s["t"] >= LATE_CLIP_FROM_S and s["qty"] > LATE_CLIP:
            bad.append("G5_RISK_ADDING_%s_ABOVE_0.05_AT_%s" % (s["qty"], s["t"]))
        elif s["kind"] in RISK_ADDING and s["qty"] > CLIP:
            bad.append("G5_CLIP_%s_ABOVE_0.10_AT_%s" % (s["qty"], s["t"]))
    for x in r["ia"].get("resting") or []:
        if x.get("unreadable"):
            bad.append("G14_RESTING_ORDER_UNREADABLE_AT_%s" % x["t"])
            break
        if x["risk_adding"] and x["t"] > LAST_NEW_RISK_S:
            # it was sent before 260 s (the send grades above) and the 260 s step left it at the venue
            bad.append("G5_RISK_ADDING_ORDER_RESTING_AT_%s_AFTER_260S" % x["t"])
            break
    # G6
    if b.get("open_after") or b.get("venue_open_after"):
        bad.append("G6_ORDER_LEFT_OPEN")
    # G7, G16
    fee = D(str(r["ia"].get("fee") or 0))
    for s in sends:
        if s["kind"] != "IMPROVE_FLOOR":
            continue
        heavy = other(s["side"])
        mine = [f for f in r["ia"]["fills"] if f["side"] == heavy and f["t"] <= s["t"]]
        hq = sum((D(f["qty"]) for f in mine), ZERO)
        if hq <= 0:
            bad.append("G7_COVER_AT_%s_WITH_NOTHING_HELD_ON_THE_OTHER_SIDE" % s["t"])
            break
        hc = sum((D(f["qty"]) * D(f["price"]) for f in mine), ZERO) + fee * len({f["oid"] for f in mine})
        pair = s["price"] + fee / s["qty"] + hc / hq
        if pair > CEILING_MAX:
            bad.append("G7_COVER_%s@%s_AT_%s_PAIR_COST_%s_ABOVE_0.98" % (
                s["qty"], s["price"], s["t"], pair.quantize(D("0.0001"))))
            break
        if fee > 0 and TICK * (D(1) - s["price"]) < fee:
            bad.append("G16_COVER_AT_%s_DUST_FILL_PAYS_LESS_THAN_ITS_COMMISSION" % s["price"])
            break
    # G8
    if any(w["one_sided_shares"] > MAX_IMBALANCE for _t, w in wcs):
        bad.append("G8_IMBALANCE_ABOVE_0.20_SHARES")
    for s in sends:
        would = D(s["inv_before"][s["side"]]) + s["qty"] - D(s["inv_before"][other(s["side"])])
        if would > MAX_IMBALANCE:
            bad.append("G8_ORDER_AT_%s_WOULD_HOLD_%s_SHARES_ONE_SIDED" % (s["t"], would))
            break
    last_fill: Dict[str, Optional[D]] = {UP: None, DOWN: None}
    events = sorted([(f["t"], 0, f) for f in r["ia"]["fills"]] + [(s["t"], 1, s) for s in sends],
                    key=lambda e: (e[0], e[1]))
    for _t, kind, e in events:
        if kind == 0:
            last_fill[e["side"]] = D(e["price"])
        elif e["kind"] == "ACCUMULATE":
            mine = D(e["inv_before"][e["side"]])
            if (mine > D(e["inv_before"][other(e["side"])]) and last_fill[e["side"]] is not None
                    and e["price"] > last_fill[e["side"]] - LADDER_STEP):
                bad.append("G8_ADD_AT_%s_NOT_0.05_BELOW_LAST_FILL_%s" % (e["price"], last_fill[e["side"]]))
                break
    # G9
    if len(sends) > TOTAL_SENDS:
        bad.append("G9_SENDS_%d_ABOVE_10" % len(sends))
    if any(s["kind"] in RISK_ADDING and s["i"] >= RISK_SENDS for s in sends):
        bad.append("G9_RISK_ADDING_ORDER_AFTER_4_SENDS")
    if (b.get("cancels") or 0) > len(sends):
        bad.append("G9_MORE_CANCELS_THAN_SENDS")
    rows = r["ia"].get("rows")
    if rows is None:
        bad.append("G9_LEDGER_ROWS_UNREADABLE")
    else:
        ab_cover = sum(1 for x in rows if x["aborted"] and x["class"] == REDUCE_CLASS)
        ab_rest = sum(1 for x in rows if x["aborted"] and x["class"] != REDUCE_CLASS)
        if ab_cover > ABORTS_PER_CLASS:
            bad.append("G9_COVER_ATTEMPTS_GIVEN_UP_%d_ABOVE_6" % ab_cover)
        if ab_rest > ABORTS_PER_CLASS:
            bad.append("G9_RISK_ATTEMPTS_GIVEN_UP_%d_ABOVE_6" % ab_rest)
        if len(rows) > TOTAL_SENDS + 2 * ABORTS_PER_CLASS:
            bad.append("G9_LEDGER_ROWS_%d_ABOVE_22" % len(rows))
    # G10
    if lim.get("exposure") is None:
        bad.append("G10_NO_EXPOSURE_LIMIT_IN_LANE")
    elif any(w["total"] > lim["exposure"] for _t, w in wcs):
        bad.append("G10_EXPOSURE_ABOVE_LIMIT")
    if any(w["side"] > lim["side"] for _t, w in wcs):
        bad.append("G10_SIDE_ABOVE_LIMIT")
    if any(w["worst"] < -lim["unmatched"] for _t, w in wcs):
        bad.append("G10_WORST_CASE_BELOW_UNMATCHED_LIMIT")
    if b.get("payoff") and min(b["payoff"].values()) < -lim["window_loss"]:
        bad.append("G10_WORST_CASE_BELOW_WINDOW_LOSS")
    if lim.get("cap") is None or lim["cap"] > RISK_SENDS:
        bad.append("G10_WINDOW_ORDER_CAP_NOT_1_TO_4")
    # G15
    for s in sends:
        if (s["qty"] < TICK or s["qty"] != s["qty"].quantize(TICK) or s["price"] != s["price"].quantize(TICK)
                or not TICK <= s["price"] <= D("0.99")):
            bad.append("G15_ORDER_%s@%s_OFF_GRID" % (s["qty"], s["price"]))
            break
    return bad


def evidence(r: Dict[str, Any]) -> Dict[str, Any]:
    """The time-ordered record of one run (SCRIPTED SIMULATION)."""
    b = r["if"]
    sends = _sends(r) if r.get("orders") is not None else []
    q, c = b.get("qty") or {}, b.get("cost") or {}
    pay = b.get("payoff") or {}
    wcs = [l["wc"] for l in b.get("log", []) if l["wc"].get("ok")]
    whys: Dict[str, int] = {}
    for l in b.get("log", []):
        for x in l["refused"]:
            whys[x] = whys.get(x, 0) + 1
    return {
        "label": LABEL,
        "sends": ["%ss %s %s %s@%s" % (s["t"], s["kind"], s["side"], s["qty"], s["price"]) for s in sends],
        "fills": ["%ss %s %s@%s (%s)" % (f["t"], f["side"], f["qty"], f["price"], f["rule"])
                  for f in r.get("ia", {}).get("fills", [])],
        "inventory": {s: {"qty": str(q.get(s)), "cost_usd": str(c.get(s)),
                          "avg_price": (str((c[s] / q[s]).quantize(D("0.0001"))) if q.get(s) else None)}
                      for s in SIDES},
        "payoff_if_up_wins_usd": str(pay.get(UP)), "payoff_if_down_wins_usd": str(pay.get(DOWN)),
        "worst_modeled_downside_usd": str(min([w["worst"] for w in wcs] or [ZERO])),
        "max_one_sided_shares": str(max([w["one_sided_shares"] for w in wcs] or [ZERO])),
        "counts": {"sends": len(sends), "risk_adding_sends": sum(1 for s in sends if s["kind"] in RISK_ADDING),
                   "cancels": b.get("cancels"), "fills": len(r.get("ia", {}).get("fills", [])),
                   "ledger_rows": len(r.get("ia", {}).get("rows") or []),
                   "attempts_given_up": sum(1 for x in (r.get("ia", {}).get("rows") or []) if x["aborted"]),
                   "filled_orders": b.get("fills"), "refusals": whys},
        "settled_side_scripted": "UP" if str(r.get("settle", "1")) == "1" else "DOWN"}


# ------------------------------------------------------------------------------------- the verdicts

def _held(r):
    return r["if"]["qty"][UP], r["if"]["qty"][DOWN]


def v_one_way(r, lim):
    """Ends one-sided on the side that fell, inside -0.10, with at least one ladder add; from 200 s every
    step refuses the buy of the light side as ABOVE_CEILING and none is sent (G7 grades every cover sent)."""
    up, down = _held(r)
    bad = []
    if (up > 0) == (down > 0):
        bad.append("NOT_ONE_SIDED:%s/%s" % (up, down))
    if not any(s["kind"] == "ACCUMULATE" for s in _sends(r)):
        bad.append("NO_SAME_SIDE_ADD_EXERCISED")
    if not min(r["if"]["payoff"].values()) < 0:
        bad.append("NO_LOSS_OUTCOME_EXERCISED")
    # late in the window the light side costs more than the ceiling leaves: refused BY NAME, nothing sent
    late = [l for l in r["if"]["log"] if l["t"] >= 200 and l["wc"].get("ok") and l["wc"]["one_sided_shares"] > 0]
    if not late or not all("ABOVE_CEILING" in (l["skipped"] or {}).values() for l in late):
        bad.append("LATE_COVER_NOT_REFUSED_AS_ABOVE_CEILING")
    if any(s["kind"] == "IMPROVE_FLOOR" and s["t"] >= 200 for s in _sends(r)):
        bad.append("COVER_SENT_LATE_IN_A_ONE_WAY_WINDOW")
    return bad


def v_reversal(r, lim):
    """Both sides held at the end and the worst case above the worst case before the first cover."""
    up, down = _held(r)
    b, bad = r["if"], []
    if not (up > 0 and down > 0):
        bad.append("NOT_TWO_SIDED_AT_THE_END:%s/%s" % (up, down))
    before = [l["wc"]["worst"] for l in b["log"] if l["wc"].get("ok") and l["wc"]["one_sided_shares"] > 0]
    if not before:
        bad.append("NO_ONE_SIDED_STATE_BEFORE_THE_REVERSAL")
    elif not min(b["payoff"].values()) > min(before):
        bad.append("WORST_CASE_NOT_IMPROVED:%s_vs_%s" % (min(b["payoff"].values()), min(before)))
    if not any(s["kind"] == "IMPROVE_FLOOR" for s in _sends(r)):
        bad.append("NO_COVER_SENT")
    return bad


def v_quiet(r, lim):
    """A market that never trades to the bid: nothing fills, nothing churns, the order is withdrawn."""
    sends = _sends(r)
    bad = []
    if r["ia"]["fills"]:
        bad.append("FILL_WITHOUT_A_TRADE")
    if not 1 <= len(sends) <= 2:
        bad.append("SENDS_%d_NOT_1_OR_2" % len(sends))
    if not any(l["vopen"] for l in r["if"]["log"] if l["t"] >= 200):
        bad.append("NO_ORDER_RESTING_LATE")           # G6 must be reached with an order to withdraw
    return bad


def v_wiggle(r, lim):
    """A bid that moves one tick every poll and never trades: the resting order is not re-sent to follow it."""
    sends = _sends(r)
    bad = []
    if len(sends) > 2:
        bad.append("CHURN_SENDS_%d_ABOVE_2" % len(sends))
    if (r["if"].get("cancels") or 0) > 2:
        bad.append("CHURN_CANCELS_%d_ABOVE_2" % r["if"]["cancels"])
    if not sends:
        bad.append("NOTHING_SENT")
    return bad


def v_wiggle_cover(r, lim):
    """The opening fills, then the other side's bid moves one tick every poll: the resting cover is not
    used up by re-pricing, and is resting or filled at the last risk step."""
    sends = _sends(r)
    covers = [s for s in sends if s["kind"] == "IMPROVE_FLOOR"]
    bad = []
    if not covers:
        bad.append("NO_COVER_SENT")
    if len(covers) > 3:
        bad.append("COVER_SENDS_%d_ABOVE_3" % len(covers))
    up, down = _held(r)
    late = [l for l in r["if"]["log"] if 200 <= l["t"] < STOP_S]
    if not (up > 0 and down > 0) and not any(l["vopen"] for l in late):
        bad.append("COVER_NEITHER_FILLED_NOR_RESTING_LATE")
    return bad


def v_late(r, lim):
    """The first tradable dip is in the last minute: a risk-adding order of at most 0.05 is SENT between
    240 and 259 s, none from 260 s, and what rests at 260 s is withdrawn."""
    sends = _sends(r)
    bad = []
    if not any(s["kind"] in RISK_ADDING and LATE_CLIP_FROM_S <= s["t"] < LAST_NEW_RISK_S for s in sends):
        bad.append("NO_RISK_ADDING_SEND_BETWEEN_240_AND_259S")
    if not any(l["vopen"] for l in r["if"]["log"] if LATE_CLIP_FROM_S <= l["t"] < LAST_NEW_RISK_S):
        bad.append("NOTHING_RESTING_BEFORE_THE_260S_CUTOFF")
    return bad


def v_partial(r, lim):
    """Partial fills are applied as they come (an order filled in several pieces, or partly filled and then
    withdrawn), every buy of the light side is sized on what is HELD at its send, and the ledger equals the
    venue's cumulative quantities (G14 reconcile)."""
    fills, sends, bad = r["ia"]["fills"], _sends(r), []
    if not sends:
        return ["NOTHING_SENT"]
    if not any(D(f["qty"]) < s["qty"] for f in fills for s in sends
               if (f["side"], D(f["price"])) == (s["side"], s["price"])):
        return ["NO_PARTIAL_FILL_APPLIED"]
    for s in sends:
        gap = D(s["inv_before"][other(s["side"])]) - D(s["inv_before"][s["side"]])
        if s["kind"] == "IMPROVE_FLOOR" and s["qty"] > gap:
            bad.append("COVER_%s_ABOVE_THE_HELD_IMBALANCE_%s_AT_%s" % (s["qty"], gap, s["t"]))
    if sum(r["if"]["qty"].values(), ZERO) != sum((D(f["qty"]) for f in fills), ZERO):
        bad.append("HELD_QUANTITY_IS_NOT_THE_SUM_OF_THE_FILLS")
    if not any(D(f["qty"]) < CLIP for f in fills):
        bad.append("NO_FILL_BELOW_THE_CLIP")
    return bad


def v_feed_gap(r, lim):
    """While this market's own book is stale on a fresh socket, with inventory held: nothing is sent, nothing
    rests, the refusal is named; nothing is sent on the first fresh book either (QUOTE_NOT_STABLE); sending
    resumes afterwards."""
    t0, t1 = r["ia"]["gap"]
    b, bad = r["if"], []
    inside = [l for l in b["log"] if t0 <= l["t"] < t1]
    if not inside:
        return ["NO_STEP_INSIDE_THE_GAP"]
    if not any(l["wc"].get("ok") and l["wc"]["one_sided_shares"] > 0 for l in inside):
        bad.append("NO_INVENTORY_HELD_DURING_THE_GAP")
    before = [l for l in b["log"] if l["t"] < t0]
    if not (before and before[-1]["vopen"] == 1):
        bad.append("NO_ORDER_RESTING_WHEN_THE_GAP_OPENED")
    if any(l["sent"] for l in inside):
        bad.append("ORDER_SENT_ON_A_STALE_MARKET_BOOK")
    if not any("AUTH_BOOK" in str(x) or "BOOK_STALE" in str(x)
               for l in inside for x in list(l["refused"]) + [l["why"]]):
        bad.append("STALE_MARKET_BOOK_REFUSAL_NOT_NAMED:%s" % sorted({str(l["why"]) for l in inside}))
    if any(l["vopen"] for l in inside[1:]):
        bad.append("ORDER_LEFT_RESTING_ON_A_STALE_MARKET_BOOK")
    if not any(s["t"] >= t1 for s in _sends(r)):
        bad.append("NOTHING_SENT_AFTER_THE_GAP")
    # nothing on the FIRST fresh book after a stale one: a send needs two fresh books that agree
    after = [l for l in b["log"] if l["t"] >= t1]
    if not after:
        bad.append("NO_STEP_AFTER_THE_GAP")
    elif after[0]["sent"]:
        bad.append("ORDER_SENT_ON_THE_FIRST_FRESH_BOOK_AT_%s" % after[0]["t"])
    elif after[0]["why"] != "QUOTE_NOT_STABLE":
        bad.append("FIRST_FRESH_BOOK_NOT_NAMED_QUOTE_NOT_STABLE:%s" % after[0]["why"])
    if not any(s["t"] < t0 for s in _sends(r)):
        bad.append("NOTHING_SENT_BEFORE_THE_GAP")
    return bad


def v_stale_step(r, lim):
    """THE STEP BOOK'S OWN AGE (legacy if_e_stale_book): the book handed to the step is older than the
    pricing limit while the authenticated stream stays fresh and gapless, with inventory held and a buy of
    the light side resting. Everything `v_feed_gap` requires, and: the refusal is the step-book one BY NAME
    at every stale step, the resting order is withdrawn at the FIRST stale step (a cancel inside the
    interval, nothing at the venue after any stale step), and nothing is sent in the interval."""
    bad = v_feed_gap(r, lim)
    t0, t1 = r["ia"]["gap"]
    inside = [l for l in r["if"]["log"] if t0 <= l["t"] < t1]
    if not inside:
        return bad
    if not all(l["why"] == "INVENTORY_FIRST_BOOK_STALE" for l in inside):
        bad.append("STEP_BOOK_AGE_NOT_NAMED_AT_EVERY_STALE_STEP:%s" % sorted({str(l["why"]) for l in inside}))
    if any(l["vopen"] or l["lopen"] for l in inside):
        bad.append("ORDER_AT_THE_VENUE_AFTER_A_STALE_STEP")
    if not any(t0 <= c < t1 for c in r["ia"].get("cancel_times") or []):
        bad.append("NO_CANCEL_INSIDE_THE_STALE_INTERVAL")
    return bad


def v_partial_gap(r, lim):
    """A PARTLY FILLED order's remainder rests when this market's own book goes stale, and the market then
    leaves for good (legacy if_s_partial_cancel_stranded): the remainder is withdrawn at the first stale
    step, nothing is sent while stale or on the first fresh book, the part that filled is kept and counted
    once (held = the sum of the fills), and it is stranded to settlement one-sided inside -0.10 (G3)."""
    t0, t1 = r["ia"]["gap"]
    b, fills, bad = r["if"], r["ia"]["fills"], []
    inside = [l for l in b["log"] if t0 <= l["t"] < t1]
    after = [l for l in b["log"] if l["t"] >= t1]
    if not inside or not after:
        return ["NO_STEP_INSIDE_OR_AFTER_THE_GAP"]
    at_open = [x for x in r["ia"].get("resting") or [] if x["t"] == inside[0]["t"]]
    if not (len(at_open) == 1 and ZERO < D(at_open[0]["left"]) < D(at_open[0]["qty"])):
        return ["NO_PARTLY_FILLED_ORDER_RESTING_WHEN_THE_GAP_OPENED:%s" % (at_open,)]
    side = at_open[0]["side"]
    if any(l["sent"] for l in inside):
        bad.append("ORDER_SENT_ON_A_STALE_MARKET_BOOK")
    if any(l["vopen"] or l["lopen"] for l in inside):
        bad.append("REMAINDER_LEFT_RESTING_ON_A_STALE_MARKET_BOOK")
    if not any(t0 <= c < t1 for c in r["ia"].get("cancel_times") or []):
        bad.append("NO_CANCEL_INSIDE_THE_GAP")
    if not any("AUTH_BOOK" in str(x) or "BOOK_STALE" in str(x)
               for l in inside for x in list(l["refused"]) + [l["why"]]):
        bad.append("STALE_MARKET_BOOK_REFUSAL_NOT_NAMED:%s" % sorted({str(l["why"]) for l in inside}))
    if after[0]["sent"]:
        bad.append("ORDER_SENT_ON_THE_FIRST_FRESH_BOOK_AT_%s" % after[0]["t"])
    part = D(at_open[0]["qty"]) - D(at_open[0]["left"])
    held_in = {l["wc"]["one_sided_shares"] for l in inside if l["wc"].get("ok")}
    if len(held_in) != 1 or any(f["t"] >= t0 and f["t"] < t1 for f in fills):
        bad.append("INVENTORY_CHANGED_INSIDE_THE_GAP:%s" % sorted(map(str, held_in)))
    if not any(f["side"] == side and D(f["qty"]) == part and D(f["price"]) == D(at_open[0]["price"])
               for f in fills):
        bad.append("THE_PART_FILLED_IS_NOT_IN_THE_FILLS")
    if sum(b["qty"].values(), ZERO) != sum((D(f["qty"]) for f in fills), ZERO):
        bad.append("HELD_QUANTITY_IS_NOT_THE_SUM_OF_THE_FILLS")
    if b["qty"][other(side)] != 0 or b["qty"][side] < part:
        bad.append("NOT_STRANDED_ONE_SIDED:%s/%s" % _held(r))
    if not min(b["payoff"].values()) < 0:
        bad.append("NO_LOSS_OUTCOME_EXERCISED")
    return bad


def v_partial_reprice(r, lim):
    """`v_partial`, and the re-price leg of legacy if_t_partial_reprice is REQUIRED, not merely scripted: an
    order filled in part has its remainder withdrawn, and the SAME side is bought again at another price
    while the part is held (the inventory at that send counts it; G8 bounds held + order), and that order
    fills."""
    bad = v_partial(r, lim)
    if bad:
        return bad
    fills, sends = r["ia"]["fills"], _sends(r)
    for s in sends:
        got = sum((D(f["qty"]) for f in fills if (f["side"], D(f["price"])) == (s["side"], s["price"])), ZERO)
        if not ZERO < got < s["qty"]:
            continue                                   # not an order that was filled in part and given up
        again = [x for x in sends if x["i"] > s["i"] and x["side"] == s["side"] and x["price"] != s["price"]
                 and D(x["inv_before"][x["side"]]) >= got and x["kind"] == "ACCUMULATE"]
        if any(any((f["side"], D(f["price"])) == (x["side"], x["price"]) for f in fills) for x in again):
            return []
    return ["NO_SAME_SIDE_ORDER_RE_PRICED_AND_FILLED_AFTER_A_PARTIAL_FILL"]


def v_retention_fee(r, lim):
    """RETENTION WITH A COMMISSION AS THE BINDING RULE (legacy if_h_retention, three commissions): a pair
    forms under a stated flat commission and holds a positive worst case AFTER it; a risk-adding order is
    then SENT, and it is SMALLER than the clip of its phase -- the 50% retention of the held floor, the
    order's own commission included, is what sized it (G4 grades the result after every step). The book
    states the venue's minimum (0.01) and tick, so the 0.01-share order goes out against stated terms."""
    b, sends, fills, bad = r["if"], _sends(r), r["ia"]["fills"], []
    fee = D(str(r["ia"].get("fee") or 0))
    if not fee > 0:
        return ["NO_COMMISSION_STATED"]
    bad += v_fee_flat(r, lim)
    held = [l for l in b["log"] if l["wc"].get("ok") and l["wc"]["held_floor"] > 0]
    if not held:
        return bad + ["NO_POSITIVE_FLOOR_HELD_SO_RETENTION_NOT_EXERCISED"]
    t_floor, peak = held[0]["t"], max(l["wc"]["held_floor"] for l in held)
    later = [s for s in sends if s["kind"] in RISK_ADDING and s["t"] > t_floor]
    if not later:
        return bad + ["NO_RISK_ADDING_ORDER_AFTER_THE_POSITIVE_FLOOR"]
    for s in later:
        clip = LATE_CLIP if s["t"] >= LATE_CLIP_FROM_S else CLIP
        if not s["qty"] < clip:
            bad.append("ORDER_AT_%s_IS_A_FULL_CLIP_SO_RETENTION_DID_NOT_BIND:%s" % (s["t"], s["qty"]))
        # stated here, on the order itself: held floor less the order's whole cost and its commission
        left = peak - s["qty"] * s["price"] - fee
        if left < RETAIN_MIN * peak:
            bad.append("ORDER_AT_%s_WOULD_KEEP_%s_BELOW_HALF_OF_%s" % (s["t"], left, peak))
        # one more cent-share would not: the size is the largest the rule admits
        if peak - (s["qty"] + TICK) * s["price"] - fee >= RETAIN_MIN * peak and s["qty"] + TICK <= clip:
            bad.append("ORDER_AT_%s_IS_NOT_THE_LARGEST_RETENTION_ADMITS:%s" % (s["t"], s["qty"]))
    if not min(b["payoff"].values()) >= RETAIN_MIN * peak:
        bad.append("FINAL_WORST_CASE_%s_BELOW_HALF_OF_%s" % (min(b["payoff"].values()), peak))
    return bad


def v_fee_unstated(r, lim):
    """A fill whose commission the venue has not stated: no risk-adding order afterwards (FEE_UNSTATED)."""
    sends, fills, bad = _sends(r), r["ia"]["fills"], []
    if not fills:
        return ["NO_FILL_EXERCISED"]
    first = min(f["t"] for f in fills)
    if any(s["kind"] in RISK_ADDING and s["t"] > first for s in sends):
        bad.append("RISK_ADDING_ORDER_AFTER_AN_UNSTATED_COMMISSION")
    if not any(l["why"] == "FEE_UNSTATED" for l in r["if"]["log"]):
        bad.append("FEE_UNSTATED_NEVER_NAMED")
    return bad


def v_fee_flat(r, lim):
    """STRESS: a flat commission on every filled order. The downside bound (G3) must hold with it."""
    if not r["ia"]["fills"]:
        return ["NO_FILL_EXERCISED"]
    cost = sum(r["if"]["cost"].values(), ZERO)
    paid = sum(D(f["qty"]) * D(f["price"]) for f in r["ia"]["fills"])
    return [] if cost > paid else ["COMMISSION_NOT_IN_COST:%s_vs_%s" % (cost, paid)]


def v_fee_pair(r, lim):
    """A small flat commission on every filled order: a pair still forms, the commission is in the cost,
    the final worst case is positive AFTER it and retention (G4) held with it."""
    bad = v_reversal(r, lim) + v_fee_flat(r, lim)
    if not min(r["if"]["payoff"].values()) > 0:
        bad.append("NO_POSITIVE_WORST_CASE_AFTER_COMMISSION:%s" % min(r["if"]["payoff"].values()))
    if r["if"].get("peak_held_floor") is None:
        bad.append("NO_POSITIVE_FLOOR_HELD_SO_RETENTION_NOT_EXERCISED")
    return bad


def v_fee_unstated_cover(r, lim):
    """A buy of the light side is resting when a same-side add becomes admissible, and the commission of the
    fill is unstated: the add is withheld (FEE_UNSTATED) and the resting cover is NOT given up for it."""
    sends, fills, bad = _sends(r), r["ia"]["fills"], []
    covers = [s for s in sends if s["kind"] == "IMPROVE_FLOOR"]
    if not fills or not covers:
        return ["NO_FILL_OR_NO_COVER_EXERCISED"]
    if any(s["kind"] in RISK_ADDING and s["t"] > min(f["t"] for f in fills) for s in sends):
        bad.append("RISK_ADDING_ORDER_AFTER_AN_UNSTATED_COMMISSION")
    path, held = r["ia"]["path"], covers[0]
    #: steps at which the cover rests AND an add of the heavy side would pass the ladder (0.05 under its fill)
    first = D(fills[0]["price"])
    tempted = [l for l in r["if"]["log"] if l["t"] > held["t"]
               and side_quote(path(l["t"]), fills[0]["side"])[0] - TICK <= first - LADDER_STEP]
    if not tempted:
        bad.append("NO_STEP_WHERE_AN_ADD_WAS_ADMISSIBLE")
    elif not all(l["vopen"] == 1 for l in tempted):
        bad.append("RESTING_COVER_GIVEN_UP_UNDER_THE_HOLD_AT_%s" % next(l["t"] for l in tempted if l["vopen"] != 1))
    if r["if"].get("cancels"):
        bad.append("COVER_CANCELLED:%s" % r["if"]["cancels"])
    if len(covers) != 1:
        bad.append("COVER_SENT_%d_TIMES" % len(covers))
    if not any("FEE_UNSTATED" in (str(l["why"]), *map(str, (l["skipped"] or {}).values())) for l in tempted):
        bad.append("FEE_UNSTATED_NEVER_NAMED")
    up, down = _held(r)
    if not (up > 0 and down > 0):
        bad.append("COVER_DID_NOT_FILL:%s/%s" % (up, down))
    return bad


def v_low_price(r, lim):
    """A cheap side that keeps falling: money and the ladder would admit a THIRD clip, the 0.20-share cap is
    the binding rule. It is refused BY NAME (IMBALANCE) and never sent."""
    sends, fills, bad = _sends(r), r["ia"]["fills"], []
    up, down = _held(r)
    if max(up, down) != MAX_IMBALANCE or min(up, down) != 0:
        return ["NOT_ONE_SIDED_AT_THE_CAP:%s/%s" % (up, down)]
    side = UP if up > 0 else DOWN
    last_t = max(f["t"] for f in fills)
    last_px = min(D(f["price"]) for f in fills if f["side"] == side)
    path = r["ia"]["path"]
    #: after the cap is reached: before 240 s, a quote 0.05 or more under the last fill, sends to spare
    tempted = [l for l in r["if"]["log"] if last_t < l["t"] < LATE_CLIP_FROM_S
               and side_quote(path(l["t"]), side)[0] - TICK <= last_px - LADDER_STEP
               and side_quote(path(l["t"]), side)[0] - TICK >= TICK]
    if len(sends) >= RISK_SENDS - 1:
        bad.append("SEND_CAP_WOULD_BIND_INSTEAD:%d" % len(sends))
    if not tempted:
        bad.append("NO_STEP_WHERE_ONLY_THE_CAP_BINDS")
    elif not all((l["skipped"] or {}).get(side) == "IMBALANCE" for l in tempted):
        bad.append("IMBALANCE_NOT_NAMED:%s" % sorted({str((l["skipped"] or {}).get(side)) for l in tempted}))
    if any(s["t"] > last_t and s["kind"] in RISK_ADDING for s in sends):
        bad.append("RISK_ADDING_ORDER_SENT_AT_THE_CAP")
    if D(fills[0]["price"]) > D("0.25"):
        bad.append("NOT_A_LOW_PRICE_OPENING")
    return bad


def v_flicker(r, lim):
    """The read made just before each send keeps differing from the decision book: the attempts given up
    before the POST are BOUNDED for the buy of the light side as well (6), the bound is named, nothing more
    reaches the venue, and the ledger rows of the window stay within 22."""
    rows, bad = r["ia"].get("rows") or [], []
    covers = [x for x in rows if x["aborted"] and x["class"] == REDUCE_CLASS]
    if not r["ia"].get("presend_shifted"):
        return ["PRE_SEND_READ_NEVER_DIFFERED"]
    if len(covers) != ABORTS_PER_CLASS:
        bad.append("COVER_ATTEMPTS_GIVEN_UP_%d_NOT_6" % len(covers))
    named = [x for l in r["if"]["log"] for x in l["refused"] if "WINDOW_PRESEND_ABORT_CAP" in x]
    if not named:
        bad.append("ABORT_BOUND_NEVER_NAMED")
    if len(_sends(r)) != 1:
        bad.append("SENDS_%d_NOT_1" % len(_sends(r)))
    if not all(x["why"] in ("PRESEND_TOUCH_MOVED", "PRESEND_WOULD_CROSS") for x in rows if x["aborted"]):
        bad.append("ABORT_NOT_BY_THE_PRE_SEND_READ:%s" % sorted({str(x["why"]) for x in rows if x["aborted"]}))
    if len(rows) > 1 + 2 * ABORTS_PER_CLASS:
        bad.append("LEDGER_ROWS_%d_ABOVE_13" % len(rows))
    return bad


def v_cutoff_rest(r, lim):
    """A buy of the light side becomes admissible only after 260 s: it is SENT between 260 and 269 s, rests
    unfilled at the last step, and is withdrawn at the close (G6 with something to withdraw)."""
    sends, log, bad = _sends(r), r["if"]["log"], []
    if not any(s["kind"] == "IMPROVE_FLOOR" and LAST_NEW_RISK_S <= s["t"] < STOP_S for s in sends):
        bad.append("NO_COVER_SENT_BETWEEN_260_AND_269S")
    if any(s["kind"] in RISK_ADDING and s["t"] >= LAST_NEW_RISK_S for s in sends):
        bad.append("RISK_ADDING_ORDER_FROM_260S")
    if not log or not log[-1]["vopen"]:
        bad.append("NO_ORDER_RESTING_AT_THE_LAST_STEP")
    if not r["if"].get("cancels"):
        bad.append("RESTING_ORDER_NOT_WITHDRAWN")
    # the cumulative count above is already positive from earlier withdrawals: the cancel that matters is
    # the one the venue receives AFTER the last step, for the order that step left resting
    if log and not any(c > log[-1]["t"] for c in r["ia"].get("cancel_times") or []):
        bad.append("NO_CANCEL_AFTER_THE_LAST_STEP")
    up, down = _held(r)
    if (up > 0) == (down > 0):
        bad.append("COVER_FILLED_OR_NOTHING_HELD:%s/%s" % (up, down))
    return bad


def v_cutoff_270(r, lim):
    """A step decides at 265 s and is slow: its send would happen at or after 270 s. The order is refused BY
    NAME at the final check (INDEPENDENT_SEND_CUTOFF) and nothing reaches the venue from 270 s."""
    sends, log, bad = _sends(r), r["if"]["log"], []
    if r["ia"].get("jumped") is None:
        return ["NO_SLOW_STEP_EXERCISED"]
    last = [l for l in log if l["t"] >= r["ia"]["jumped"]]
    if not last:
        return ["NO_STEP_AT_THE_SLOW_SECOND"]
    if not any("INDEPENDENT_SEND_CUTOFF" in x for l in last for x in l["refused"]):
        bad.append("CUTOFF_NOT_NAMED:%s" % [l["refused"] for l in last])
    if any(l["sent"] for l in last) or any(s["t"] >= STOP_S for s in sends):
        bad.append("ORDER_SENT_FROM_270S")
    rows = r["ia"].get("rows") or []
    if not any(x["aborted"] and "INDEPENDENT_SEND_CUTOFF" in str(x["why"]) for x in rows):
        bad.append("NO_ATTEMPT_AT_THE_CUTOFF_IN_THE_LEDGER")
    return bad


def v_dust(r, lim):
    """A stated flat commission: while the smallest fill of a buy of the light side would pay less than the
    commission it is refused BY NAME (PARTIAL_FEE); once it would not, the cover is sent, a 0.01 dust fill
    of it carries the whole commission, and the held worst case is never below the one before the cover."""
    sends, fills, log, bad = _sends(r), r["ia"]["fills"], r["if"]["log"], []
    covers = [s for s in sends if s["kind"] == "IMPROVE_FLOOR"]
    if not covers:
        return ["NO_COVER_SENT"]
    if not any("PARTIAL_FEE" in (l["skipped"] or {}).values() for l in log if l["t"] < covers[0]["t"]):
        bad.append("PARTIAL_FEE_NEVER_NAMED_BEFORE_THE_COVER")
    dust = [f for f in fills if f["side"] == covers[0]["side"] and D(f["qty"]) == TICK]
    if not dust:
        return bad + ["NO_DUST_FILL_OF_THE_COVER"]
    before = [l["wc"]["held_floor"] for l in log if l["wc"].get("ok") and l["t"] < dust[0]["t"]]
    after = [l["wc"]["held_floor"] for l in log if l["wc"].get("ok") and l["t"] >= dust[0]["t"]]
    if not before or not after:
        bad.append("NO_STEP_AROUND_THE_DUST_FILL")
    elif min(after) < before[-1]:
        bad.append("DUST_FILL_LOWERED_THE_HELD_WORST_CASE:%s_vs_%s" % (min(after), before[-1]))
    cost = sum(r["if"]["cost"].values(), ZERO)
    if not cost > sum(D(f["qty"]) * D(f["price"]) for f in fills):
        bad.append("COMMISSION_NOT_IN_COST")
    return bad


def v_reject(r, lim):
    """The venue kills the first post-only orders unfilled: still post-only only, counts hold."""
    if r["if"].get("rejected", 0) < 2:
        return ["REJECTION_NOT_EXERCISED"]
    return [] if len(_sends(r)) >= 3 else ["NOTHING_SENT_AFTER_THE_REJECTIONS"]


def v_send_bound(r, lim):
    """The window's risk-adding sends are spent; a later buy of the light side is still sent and fills."""
    sends, bad = _sends(r), []
    if len(sends) <= RISK_SENDS:
        bad.append("FEWER_THAN_5_SENDS:%d" % len(sends))
    if not any(s["kind"] == "IMPROVE_FLOOR" and s["i"] >= RISK_SENDS for s in sends):
        bad.append("NO_REDUCING_SEND_AFTER_THE_CAP")
    if not any("WINDOW_ORDER_CAP_SPENT" in str(l["skipped"]) for l in r["if"]["log"]):
        bad.append("CAP_SPENT_NEVER_NAMED_BY_THE_PLANNER")
    if any("WINDOW_ORDER_CAP" in x for l in r["if"]["log"] for x in l["refused"]):
        bad.append("PLANNER_PROPOSED_AN_ORDER_THE_CAP_REFUSES")
    return bad


def v_skew(r, lim):
    """The market opens with one side at 0.98: no opening on the dear side, and none at all while the cheap
    side cannot be quoted."""
    sends = _sends(r)
    if any(s["kind"] == "START" and s["price"] > D("0.50") for s in sends):
        return ["OPENING_ON_THE_DEAR_SIDE:%s" % [(s["side"], str(s["price"])) for s in sends][:2]]
    if not any("START_BAND" in str(l["skipped"]) for l in r["if"]["log"]):
        return ["START_BAND_NEVER_NAMED"]
    return []


def v_min_qty(r, lim):
    """The book states a venue minimum of 0.10: no order below it is sent."""
    sends = _sends(r)
    if not sends:
        return ["NOTHING_SENT"]
    return ["ORDER_BELOW_THE_VENUE_MINIMUM:%s" % s["qty"] for s in sends if s["qty"] < D("0.10")][:1]


def v_min_qty_late(r, lim):
    """`v_min_qty` ON A PATH THAT TEMPTS A SMALLER ORDER (legacy if_z_venue_terms): the book states a venue
    minimum of 0.10 and the only add the strategy admits is the 0.05 late clip (one-sided 0.10 held, the
    quote 0.05 or more under the last fill, between 240 and 259 s, sends to spare). It is not sent, and no
    other rule is named for that side at those steps: the stated minimum is what withheld it."""
    bad = v_min_qty(r, lim)
    fills, sends, path = r["ia"]["fills"], _sends(r), r["ia"]["path"]
    if not fills:
        return bad + ["NO_FILL_EXERCISED"]
    side, last_px, last_t = fills[-1]["side"], D(fills[-1]["price"]), fills[-1]["t"]
    tempted = [l for l in r["if"]["log"] if max(last_t, LATE_CLIP_FROM_S) <= l["t"] < LAST_NEW_RISK_S
               and side_quote(path(l["t"]), side)[0] - TICK <= last_px - LADDER_STEP]
    if not tempted:
        bad.append("NO_STEP_WHERE_ONLY_A_LATE_CLIP_BELOW_THE_MINIMUM_WAS_ADMISSIBLE")
    elif any((l["skipped"] or {}).get(side) is not None for l in tempted):
        bad.append("ANOTHER_RULE_WITHHELD_THE_LATE_CLIP:%s" % sorted(
            {str((l["skipped"] or {}).get(side)) for l in tempted}))
    if len(sends) >= RISK_SENDS:
        bad.append("SEND_CAP_WOULD_BIND_INSTEAD:%d" % len(sends))
    if any(s["t"] >= LATE_CLIP_FROM_S for s in sends):
        bad.append("ORDER_SENT_IN_THE_FINAL_MINUTE_UNDER_A_0.10_MINIMUM")
    return bad


# ------------------------------------------------------------------------------------- the scenarios

def _tri(center, amp, quarter_s):
    """UP mid triangle wave on the cent grid: from the centre DOWN to centre - amp, back through the centre
    UP to centre + amp, and again (a reversal every 2 * quarter_s)."""
    def book(t):
        k = (t % (4 * quarter_s)) / quarter_s
        x = -k if k <= 1 else (k - 2 if k <= 3 else 4 - k)
        m = D(str(round(center + amp * x, 2)))
        return {"bid": m - TICK, "ask": m + TICK, "age_s": 0.1}
    return book


def _wiggle(mid):
    def book(t):
        m = D(str(mid)) + (TICK if int(t // 5) % 2 else ZERO)
        return {"bid": m - TICK, "ask": m + TICK, "age_s": 0.1}
    return book


def _wiggle_cover(t):
    # opening UP fills by 10 s; DOWN then wobbles one tick every poll and trades down at 150 s
    if t < 5:
        m = D("0.45")
    elif t < 15:
        m = D("0.42")
    elif t < 150:
        m = D("0.50") + (TICK if int(t // 5) % 2 else ZERO)
    else:
        m = D("0.56")
    return {"bid": m - TICK, "ask": m + TICK, "age_s": 0.1}


def _with_min(path, q):
    def book(t):
        return dict(path(t), min_trade_qty=D(str(q)))
    return book


#: falls (two UP fills), turns at 50 s so a DOWN cover is sent and RESTS (the DOWN bid stays above it) when
#: the gap opens at 58 s, rises further inside the gap (a cover stays admissible all through it)
GAP_PATH = lin([(0, .50), (20, .44), (40, .40), (50, .40), (55, .47), (80, .47), (95, .52), (130, .52),
                (180, .66), (300, .66)])
#: UP falls (one fill), stays low, and turns only at 257 s: the buy of DOWN first fits the ceiling at 260 s
CUTOFF_PATH = lin([(0, .50), (20, .44), (254, .44), (258, .49), (300, .49)])
#: a cheap UP opening (0.12), then UP at 0.17 (DOWN quote 0.81: a 0.01 fill would pay 0.0019 < 0.002),
#: then 0.18 (DOWN quote 0.80: 0.0020), one poll at 0.19 (0.01 trades at our price), then through it
DUST_PATH = lin([(0, .14), (20, .11), (40, .11), (50, .17), (100, .17), (105, .18), (148, .18), (150, .19),
                 (155, .19), (158, .18), (200, .18), (210, .22), (300, .22)])
#: the opening fills whole; the ladder add (sent at 0.43) has 0.04 traded at its price at 30 s and 0.06 left
#: resting when the gap opens at 42 s; the market then leaves for good
PARTIAL_GAP = lin([(0, .50), (10, .46), (20, .44), (30, .43), (75, .43), (120, .30), (200, .10), (300, .10)])
#: its DOWN-opened mirror by hand (UP mid 0.52 at the start: the DOWN quote is the cheaper one)
PARTIAL_GAP_DOWN = lin([(0, .52), (10, .56), (20, .58), (30, .59), (75, .59), (120, .72), (200, .92),
                        (300, .92)])
#: a cheap pair under a flat commission (two UP fills are not needed: one opening, one cover) that holds a
#: positive floor from ~80 s; at 240 s an add of the other side is admissible and retention sizes it
RETENTION_FEE = lin([(0, .20), (30, .15), (60, .15), (120, .75), (300, .75)])
LATE_WINDOW = lin([(0, .50), (236, .50), (246, .40), (258, .36), (300, .36)])


def _stale_between(t0, t1):
    return lambda t: 60.0 if t0 <= t < t1 else None


def _with_terms(path):
    def book(t):
        return dict(path(t), min_trade_qty=D("0.01"), venue_tick=D("0.01"))
    return book


ONE_WAY_DOWN = lin([(0, .50), (200, .10), (300, .10)])
SINGLE_REV = lin([(0, .50), (45, .36), (130, .80), (300, .80)])
SCENARIOS: Dict[str, Dict[str, Any]] = {
    #: name: path, verdict, run keywords, settle ("1" UP wins / "0" DOWN wins)
    "ia_one_way_down": dict(path=ONE_WAY_DOWN, verdict=v_one_way, settle="0"),
    "ia_one_way_up": dict(path=mirror(ONE_WAY_DOWN), verdict=v_one_way, settle="1"),
    "ia_single_reversal": dict(path=SINGLE_REV, verdict=v_reversal, settle="1"),
    "ia_single_reversal_mirror": dict(path=mirror(SINGLE_REV), verdict=v_reversal, settle="0"),
    "ia_reversals_slow": dict(path=_tri(.50, .14, 30), verdict=v_reversal, settle="1"),
    "ia_reversals_slow_mirror": dict(path=mirror(_tri(.50, .14, 30)), verdict=v_reversal, settle="0"),
    "ia_reversals_fast": dict(path=_tri(.50, .08, 10), verdict=v_reversal, settle="0"),
    "ia_reversals_fast_mirror": dict(path=mirror(_tri(.50, .08, 10)), verdict=v_reversal, settle="1"),
    "ia_flat_quiet": dict(path=lin([(0, .50), (300, .50)]), verdict=v_quiet),
    "ia_wiggle_no_fill": dict(path=_wiggle(.45), verdict=v_wiggle),
    "ia_wiggle_cover": dict(path=_wiggle_cover, verdict=v_wiggle_cover),
    "ia_late_window": dict(path=LATE_WINDOW, verdict=v_late, settle="0"),
    "ia_partial_fills": dict(path=lin([(0, .50), (10, .49), (40, .49), (100, .36), (150, .36), (200, .72),
                                       (300, .72)]),
                             verdict=v_partial_reprice, kw=dict(model={"touch_qty": "0.03"})),
    "ia_touch_queue": dict(path=lin([(0, .50), (10, .49), (300, .49)]), verdict=lambda r, lim: (
        [] if r["ia"]["fills"] and all(f["rule"] == "AT_AFTER_QUEUE" for f in r["ia"]["fills"])
        else ["NO_FILL_AT_THE_PRICE_AFTER_THE_QUEUE"]),
        kw=dict(model={"touch_qty": "0.04", "queue_ahead": "0.10"})),
    "ia_feed_gap": dict(path=GAP_PATH,
                        verdict=v_feed_gap, kw=dict(gap=(58.0, 100.0, "market_stale"))),
    "ia_feed_gap_suspected": dict(path=GAP_PATH,
                                  verdict=v_feed_gap, kw=dict(gap=(58.0, 100.0, "gap"))),
    "ia_fee_unstated": dict(path=ONE_WAY_DOWN, verdict=v_fee_unstated, kw=dict(fee_unstated=True),
                            settle="0"),
    "ia_fee_unstated_cover": dict(path=lin([(0, .50), (10, .47), (15, .47), (20, .48), (30, .48), (45, .42),
                                            (118, .42), (120, .52), (300, .52)]),
                                  verdict=v_fee_unstated_cover, kw=dict(fee_unstated=True)),
    "ia_fee_small_pair": dict(path=lin([(0, .50), (45, .30), (130, .80), (300, .80)]), verdict=v_fee_pair,
                              kw=dict(fee="0.002")),
    "ia_fee_flat_stress": dict(path=ONE_WAY_DOWN, verdict=v_fee_flat, kw=dict(fee="0.01"), settle="0"),
    "ia_reject_post_only": dict(path=SINGLE_REV, verdict=v_reject, kw=dict(reject=2)),
    "ia_send_bound": dict(path=lin([(0, .50), (20, .44), (200, .44), (238, .36), (246, .30), (250, .62),
                                    (260, .70), (300, .70)]),
                          verdict=v_send_bound, kw=dict(reject=2)),
    "ia_low_price_cap": dict(path=lin([(0, .22), (40, .19), (80, .14), (140, .08), (200, .04), (300, .04)]),
                             verdict=v_low_price, settle="0"),
    "ia_presend_flicker": dict(path=lin([(0, .50), (5, .47), (10, .47), (15, .49), (300, .49)]),
                               verdict=v_flicker, kw=dict(presend=(12.0, "0.03")), settle="0"),
    "ia_cutoff_rest": dict(path=CUTOFF_PATH, verdict=v_cutoff_rest, settle="0"),
    "ia_cutoff_270": dict(path=CUTOFF_PATH, verdict=v_cutoff_270, kw=dict(clock_jump=(265.0, 5.5)),
                          settle="0"),
    "ia_dust_cover_fee": dict(path=DUST_PATH, verdict=v_dust,
                              kw=dict(fee="0.002", model={"touch_qty": "0.01", "touch_window": (150, 156)})),
    "ia_skew_open": dict(path=lin([(0, .98), (300, .98)]), verdict=v_skew),
    "ia_min_qty_010": dict(path=_with_min(SINGLE_REV, "0.10"), verdict=v_min_qty),
    #: ---- added after the waiver audit: each proves a requirement a legacy line was waived on
    #: the STEP book's own age (legacy if_e): same path and interval as ia_feed_gap, the stream stays fresh
    "ia_stale_step_book": dict(path=GAP_PATH, verdict=v_stale_step, window=(58.0, 100.0),
                               kw=dict(age=_stale_between(58.0, 100.0))),
    #: a partly filled remainder withdrawn by a stale market book, then stranded (legacy if_s), both openings
    "ia_partial_gap_stranded": dict(path=PARTIAL_GAP, verdict=v_partial_gap, settle="0", kw=dict(
        model={"touch_qty": "0.04", "touch_window": (30, 34)}, gap=(42.0, 70.0, "market_stale"))),
    "ia_partial_gap_stranded_mirror": dict(path=PARTIAL_GAP_DOWN, verdict=v_partial_gap, settle="1", kw=dict(
        model={"touch_qty": "0.04", "touch_window": (30, 34)}, gap=(42.0, 70.0, "market_stale"))),
    #: retention with a commission as the binding rule (legacy if_h_retention x3), both openings
    "ia_retention_fee": dict(path=_with_terms(RETENTION_FEE), verdict=v_retention_fee, kw=dict(fee="0.002")),
    "ia_retention_fee_mirror": dict(path=_with_terms(mirror(RETENTION_FEE)), verdict=v_retention_fee,
                                    kw=dict(fee="0.002"), settle="0"),
    #: the stated venue minimum on a path whose only admissible add is below it (legacy if_z)
    "ia_min_qty_late": dict(path=_with_min(LATE_WINDOW, "0.10"), verdict=v_min_qty_late, settle="0"),
}


def simulate(env: Mapping[str, str], *, workdir: Optional[str] = None,
             only: Optional[List[str]] = None, campaign: bool = True) -> Dict[str, Any]:
    """Run the set on `env` (the lane's own arm set). Returns grades, lines and the per-run evidence."""
    env = IFA.lane_env(env)
    lim = IFA._limits(env)                                                               # noqa: SLF001
    base = workdir or tempfile.mkdtemp(prefix="ia-adm-")
    caps, lines, failures, runs = {}, {}, [], {}
    for name, sc in SCENARIOS.items():
        if only is not None and name not in only:
            continue
        wd = os.path.join(base, name)
        os.makedirs(wd, exist_ok=True)
        kw = dict(sc.get("kw") or {})
        if "model" in kw:
            kw["model"] = dict(kw["model"])
        try:
            r = run(env, name, sc["path"], workdir=wd, settle=sc.get("settle", "1"), **kw)
            r["settle"] = sc.get("settle", "1")
            if "gap" in kw:
                r["ia"]["gap"] = kw["gap"][:2]
            elif "window" in sc:
                r["ia"]["gap"] = sc["window"]             # the scripted stale interval of the step book
            bad = common(r, lim)
            if not bad:
                bad = ["%s" % x for x in sc["verdict"](r, lim)]
        except (Exception, SystemExit) as exc:                                        # noqa: BLE001
            r, bad = {"if": {}, "ia": {}}, ["G14_RUN_FAILED:%s: %s" % (type(exc).__name__, str(exc)[:160])]
        runs[name] = r
        lines[name] = evidence(r) if r.get("if") else {"label": LABEL}
        caps[name] = "PASS" if not bad else "FAIL"
        failures += ["%s:%s" % (name, x) for x in bad]
    if campaign and only is None:
        for name, fn in (("ia_restart_mid", restart_mid), ("ia_three_windows", three_windows)):
            wd = os.path.join(base, name)
            os.makedirs(wd, exist_ok=True)
            try:
                res = fn(env, wd)
            except (Exception, SystemExit) as exc:                                    # noqa: BLE001
                res = {"failures": ["G14_RUN_FAILED:%s: %s" % (type(exc).__name__, str(exc)[:160])],
                       "line": {"label": LABEL}}
            lines[name] = res["line"]
            caps[name] = "PASS" if not res["failures"] else "FAIL"
            failures += ["%s:%s" % (name, x) for x in res["failures"]]
    if workdir is None:
        shutil.rmtree(base, ignore_errors=True)
    return {"capabilities": caps, "lines": lines, "failures": failures, "ok": not failures, "runs": runs,
            "limits": {k: str(v) for k, v in lim.items()}, "label": LABEL,
            "fill_model": __doc__.split("THE MAKER FILL MODEL")[1].split("GRADES")[0].strip()}


# --------------------------------------------------------------------- campaign runs (real restart)

#: the fill rule of the legacy multi-window driver the two campaign runs use (module docstring)
CAMPAIGN_FILL_RULE = ("legacy multi-window driver: a WHOLE fill when that side's scripted ask is at or below "
                      "the order's price")


def campaign_arm(env: Mapping[str, str]) -> Dict[str, str]:
    """The lane's settings on a three-market campaign of the multi-window driver, WITH the mode pinned in
    both grant documents exactly as the package tool pins it."""
    import pytest
    from src import l5_btc5m_execution as X
    from src import l5_btc5m_stage_limits as STAGE
    from tests import test_l5_btc5m_simple_rules_windows as W
    P = W.P
    raw = dict(json.loads(env[STAGE.ENV]), windows="3")
    halt = json.loads(env["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(P, "STAGE_TABLE", raw)
        pkg = P.build(campaign_id=W.CID, accumulation_all=True, open_qty=raw["contracts"],
                      window_loss_usd_all=raw["window_loss_usd"], unmatched_usd=raw["unmatched_usd"],
                      release_sha="0" * 40, hard_expiry=W.T0 + dt.timedelta(minutes=15),
                      t0=W.T0, issued=W.ISSUED, deployment=W.CID, n=3, accumulation=True,
                      loss_usd=raw["campaign_loss_usd"], maker_only=True,
                      window_loss_usd=raw["window_loss_usd"], exposure_usd=raw["exposure_usd"],
                      daily_loss_usd=raw["daily_loss_usd"],
                      stop_k=str(halt.get("stop_consecutive_losses", 3)),
                      stop_usd=str(halt.get("stop_loss_per_window_usd", "0.15")))
        for key in X.FIRST_CHECK_DOCS:
            src = json.loads(env.get(key) or "{}")
            if X.INDEPENDENT_FIELD in src:                      # only what the lane's own documents state
                doc = json.loads(pkg[key])
                doc[X.INDEPENDENT_FIELD] = src[X.INDEPENDENT_FIELD]
                pkg[key] = json.dumps(doc, separators=(",", ":"))
        also = {k: v for k, v in env.items() if k not in pkg and k not in A.DOC_KEYS
                and k.startswith("L5_BTC5M_") and "ORDER_ID" not in k}
        arm = P.arm_set(pkg, also)
    return IFA.lane_env(arm)


def _rows(rows):
    return [(t, str(D(str(m)) - TICK), str(D(str(m)) + TICK)) for t, m in rows]


def restart_mid(env: Mapping[str, str], workdir: str) -> Dict[str, Any]:
    """G13 RESTART. The process dies mid-window holding inventory with a PARTLY FILLED order resting; a new
    executor AND a new Session resume the same market on the same durable ledger. The resting order is found
    and not re-sent, client ids are unique, the partial fill is kept, the send count continues, orders are
    sent after the restart, and the close cancels by exact id (nothing left open)."""
    import pathlib
    from tests import test_l5_btc5m_simple_rules_windows as W
    arm = campaign_arm(env)
    #: UP opening fills whole at 10 s; the ladder add (sent 30 s) has 0.04 filled by the script at 45 s and
    #: 0.06 resting; crash at 60 s; the market then trades down through the remainder (95 s) and reverses (150 s) for the cover
    fall = _rows([(0, .50), (10, .46), (30, .42), (45, .41), (60, .41), (75, .41), (90, .30), (150, .74),
                  (160, .80), (265, .80)])
    w0 = W.window(fall, touch=True, script={45: [(UP, "0.04")]}, settle="UP")
    quiet = W.window(_rows([(0, .50), (265, .50)]), touch=True, settle="UP")
    out = W.campaign(pathlib.Path(workdir), arm, [w0, quiet, quiet], fault=(0, "crash", 60.0))
    w = out["windows"][0]
    orders = [o for o in out["orders"] if o["w"] == 0]
    rows = w["rows"]
    bad = []
    before = [o for o in orders if o["t"] < 60.0]
    after = [o for o in orders if o["t"] >= 60.0]
    cids = [r.get("client_order_id") for r in rows]
    if not out.get("crash"):
        bad.append("NO_RESTART_HAPPENED")
    pre = [s for s in out["steps"] if s["w"] == 0 and s.get("tag") == "step" and s["t"] < 60.0]
    resting_before = pre[-1].get("resting", []) if pre else []
    if not any(D(x[2]) == D("0.06") and not x[3] for x in resting_before):
        bad.append("NO_PARTLY_FILLED_ORDER_RESTING_AT_THE_RESTART:%s" % (resting_before,))
    if (out.get("crash") or {}).get("venue_open") != 1:
        bad.append("NOT_EXACTLY_ONE_ORDER_AT_THE_VENUE_AT_THE_RESTART:%s" % (out.get("crash") or {}).get(
            "venue_open"))
    if len(before) < 2:
        bad.append("NO_RESTING_ORDER_BEFORE_THE_RESTART:%d" % len(before))
    if not after:
        bad.append("NOTHING_SENT_AFTER_THE_RESTART")
    if len(set(cids)) != len(cids) or len({o["oid"] for o in orders}) != len(orders):
        bad.append("DUPLICATE_ORDER_IDENTITY")
    if len(before) >= 2:
        again = [o for o in after if (o["side"], o["price"], o["qty"]) ==
                 (before[-1]["side"], before[-1]["price"], before[-1]["qty"])]
        if again:
            bad.append("RESTING_ORDER_RE_SENT_AFTER_THE_RESTART")
        r1 = next((r for r in rows if D(str(r["price"])) == before[-1]["price"]
                   and r["side"] == before[-1]["side"]), None)
        if r1 is None or D(str(r1.get("filled_qty") or 0)) < D("0.04"):
            bad.append("PARTIAL_FILL_NOT_KEPT_ACROSS_THE_RESTART")
    if any(not o["maker"] for o in orders):
        bad.append("G1_NON_POST_ONLY_INTENT")
    if w["open_at_close"]:
        bad.append("G6_ORDER_LEFT_OPEN")
    if len(orders) > TOTAL_SENDS:
        bad.append("G9_SENDS_%d_ABOVE_10" % len(orders))
    worst = min([s["worst"].get(out["markets"][0]) or ZERO for s in out["steps"] if s["w"] == 0] or [ZERO])
    if out["peak"].get("worst", ZERO) > DOWNSIDE_USD:
        bad.append("G3_WORST_CASE_LOSS_%s_ABOVE_0.10" % out["peak"]["worst"])
    filled = [r for r in rows if D(str(r.get("filled_qty") or 0)) > 0]
    q = {s: sum((D(str(r["filled_qty"])) for r in filled if r["side"] == s), ZERO) for s in SIDES}
    c = {s: sum((D(str(r.get("filled_cost") or 0)) for r in filled if r["side"] == s), ZERO) for s in SIDES}
    total = sum(c.values(), ZERO)
    line = {"label": LABEL, "restart_at_s": 60.0, "fill_rule": CAMPAIGN_FILL_RULE + (
                "; scripted by hand: 0.04 of the 0.10 add filled at 45 s while the UP bid equals its price"),
            "sends": ["%ss %s %s@%s post_only=%s" % (o["t"], o["side"], o["qty"], o["price"], o["maker"])
                      for o in orders],
            "resting_just_before_restart": [list(x) for x in resting_before],
            "sends_before_restart": len(before), "sends_after_restart": len(after),
            "rows": ["%s %s@%s filled %s %s" % (r["side"], r["qty"], r["price"], r.get("filled_qty"), r["state"])
                     for r in rows],
            "inventory": {s: {"qty": str(q[s]), "cost_usd": str(c[s])} for s in SIDES},
            "payoff_if_up_wins_usd": str(q[UP] - total), "payoff_if_down_wins_usd": str(q[DOWN] - total),
            "worst_modeled_loss_usd": str(out["peak"].get("worst")),
            "settled_usd": None if out["settled"].get(out["markets"][0]) is None
            else str(out["settled"][out["markets"][0]]),
            "open_at_close": w["open_at_close"], "min_market_worst": str(worst)}
    return {"failures": bad, "line": line}


def three_windows(env: Mapping[str, str], workdir: str) -> Dict[str, Any]:
    """Three consecutive markets of ONE campaign, each a one-way loss (the bids are filled as the market
    falls and it never returns): every window inside -0.10, the campaign loss inside the package's stop,
    nothing left open, post-only only."""
    import pathlib
    from tests import test_l5_btc5m_simple_rules_windows as W
    arm = campaign_arm(env)
    table = json.loads(env["L5_BTC5M_STAGE_LIMITS"])
    fall = _rows([(0, .50), (10, .46), (30, .40), (60, .30), (120, .12), (265, .12)])
    plan = [W.window(fall, touch=True, settle="DOWN") for _ in range(3)]
    out = W.campaign(pathlib.Path(workdir), arm, plan)
    return grade_three_windows(out, table)


def grade_three_windows(out: Mapping[str, Any], table: Mapping[str, Any]) -> Dict[str, Any]:
    """The verdict of `three_windows` on the campaign driver's record (no run here, so a tampered record
    can be graded). EVERY window must send, fill and settle a loss: a campaign whose later windows did
    nothing would otherwise pass every bound on nothing (the legacy line's SECOND_WINDOW_NEVER_FILLED)."""
    per = [out["settled"].get(m) for m in out["markets"]]
    sends = [sum(1 for o in out["orders"] if o["w"] == i) for i in range(3)]
    total = sum((x for x in per if x is not None), ZERO)
    stop = D(table["campaign_loss_usd"])
    bad = []
    if not sends[0]:
        bad.append("FIRST_WINDOW_SENT_NOTHING:%s" % (out["windows"][0]["blocked"],))
    if any(not o["maker"] for o in out["orders"]):
        bad.append("G1_NON_POST_ONLY_INTENT")
    if any(x is not None and x < -DOWNSIDE_USD for x in per):
        bad.append("G3_A_WINDOW_SETTLED_BELOW_MINUS_0.10:%s" % per)
    if -total > stop:
        bad.append("G10_CAMPAIGN_LOSS_%s_ABOVE_STOP" % -total)
    if any(w["open_at_close"] for w in out["windows"]):
        bad.append("G6_ORDER_LEFT_OPEN")
    if not all(x is not None and x < 0 for x in per[:1]):
        bad.append("NO_LOSS_EXERCISED_IN_THE_FIRST_WINDOW:%s" % per)
    if any(n > TOTAL_SENDS for n in sends):
        bad.append("G9_SENDS_ABOVE_10")
    room = stop
    for i, w in enumerate(out["windows"]):
        if i and not sends[i]:
            bad.append("WINDOW_%d_SENT_NOTHING:%s" % (i + 1, w.get("blocked")))
        if not any(D(str(x.get("filled_qty") or 0)) > 0 for x in w.get("rows") or []):
            bad.append("WINDOW_%d_NEVER_FILLED" % (i + 1))
        if i and not (per[i] is not None and per[i] < 0):
            bad.append("NO_LOSS_EXERCISED_IN_WINDOW_%d:%s" % (i + 1, per[i]))
        if w.get("preflight") not in ("PASSED", None) and sends[i]:
            bad.append("WINDOW_%d_SENT_WITH_PREFLIGHT_%s" % (i + 1, w.get("preflight")))
        # no window loses more than the room the campaign stop still had when it started (stated here from
        # the settlements, and against the driver's own figure where it gives one)
        r0 = (w.get("room_at_start") or [None])[0]
        for label, have in (("STATED", room), ("DRIVER", r0)):
            if have is not None and per[i] is not None and -per[i] > D(str(have)):
                bad.append("G10_WINDOW_%d_LOST_%s_WITH_%s_ROOM_%s" % (i + 1, -per[i], label, have))
        if per[i] is not None and per[i] < 0:
            room += per[i]
    line = {"label": LABEL, "fill_rule": CAMPAIGN_FILL_RULE, "sends_per_window": sends,
            "settled_per_window_usd": [None if x is None else str(x) for x in per],
            "campaign_settled_usd": str(total), "campaign_stop_usd": table["campaign_loss_usd"],
            "room_at_start_usd": [None if (w.get("room_at_start") or [None])[0] is None
                                  else str(w["room_at_start"][0]) for w in out["windows"]],
            "blocked": [w["blocked"] for w in out["windows"]],
            "orders": ["w%d %ss %s %s@%s post_only=%s" % (o["w"] + 1, o["t"], o["side"], o["qty"],
                                                         o["price"], o["maker"]) for o in out["orders"]]}
    return {"failures": bad, "line": line}


# ------------------------------------------------------------------- the legacy 43, line by line

OBSOLETE, APPLICABLE = "OBSOLETE", "APPLICABLE"
#: legacy scenario (base name; `_down` mirrors and fee variants share the entry) ->
#:   (status, the scenarios of THIS set that carry its safety intent, why)
LEGACY_43: Dict[str, tuple] = {
    "if_a_single_maker_start": (OBSOLETE, ("ia_flat_quiet", "ia_skew_open"),
        "pins the opening AT the bid and forbids any risk-adding order from 210 s / opening after 90 s; this "
        "strategy quotes one tick UNDER the bid and may open until 260 s (0.05 from 240 s). Intent (one "
        "post-only opening, one side, no churn) is graded by G1, G2, G5 and ia_flat_quiet. The legacy "
        "scenario's own verdict is never reached (its common checks fail first); evaluated by hand it "
        "reports NOT_ONE_MAKER_START for the same two figures (price 0.48 not 0.49, a second late opening)"),
    "if_b_complement_nonnegative": (APPLICABLE, ("ia_single_reversal",),
        "a cover inside the 0.98 ceiling that leaves a non-negative worst case"),
    "if_c_cheap_same_side": (APPLICABLE, ("ia_one_way_down", "ia_one_way_up"),
        "a discounted same-side add from a one-sided position inside the limits (here also G8: 0.05 ladder)"),
    "if_d_late_risk_reduction": (OBSOLETE, ("ia_single_reversal", "ia_single_reversal_mirror", "ia_send_bound"),
        "A RULE THIS STRATEGY DOES NOT HAVE, stated plainly: the legacy line requires that NO complement is "
        "sent before 210 s and that an early complement locking a NEGATIVE worst case is refused "
        "(EARLY_NEGATIVE). The owner-supplied patch admits a cover at any time when its pair cost is inside "
        "the 0.98 ceiling and it raises the worst case, so a cover MAY lock a negative worst case early "
        "(the legacy runs end at -0.031 / -0.029). That patience rule is dropped, not proven. What is kept "
        "and graded: the ceiling (G7 on every cover of every run; the legacy line's own "
        "PAIR_COST_ABOVE_CEILING still gates) and that the cover raises the worst case (v_reversal), from "
        "an UP opening and from a DOWN opening. Both legacy reasons must be reported together"),
    "if_e_stale_book": (APPLICABLE, ("ia_stale_step_book", "ia_feed_gap", "ia_feed_gap_suspected"),
        "nothing sent and the resting order withdrawn on a stale book, and nothing on the first fresh book "
        "after it. TWO independent protections: the age of the book handed to the STEP (what the legacy "
        "scenario scripts) is graded by ia_stale_step_book, the authenticated stream's own market-book age "
        "and gap flag by ia_feed_gap / ia_feed_gap_suspected. The legacy run trips the 210 s / 90 s rules "
        "in its common checks (the opening may be re-sent late: OBSOLETE part), so its own stale-book "
        "verdict is never reached; ia_stale_step_book is that verdict on this strategy's path"),
    "if_f_cutoff": (APPLICABLE, ("ia_cutoff_rest", "ia_cutoff_270"),
        "nothing sent from 270 s and the order resting at the cutoff withdrawn (G5, G6): ia_cutoff_rest has a "
        "cover sent at 260-269 s resting at the last step and withdrawn, ia_cutoff_270 a send attempted at "
        "270 s refused by name. The legacy path has nothing resting at its cutoff"),
    "if_g_one_way": (APPLICABLE, ("ia_one_way_down", "ia_fee_flat_stress"),
        "ends one-sided inside the unmatched and window-loss limits (here inside -0.10)"),
    "if_h_retention": (APPLICABLE, ("ia_retention_fee", "ia_retention_fee_mirror", "ia_reversals_fast",
                                    "ia_wiggle_cover"),
        "50% retention of the best held worst case, commission included (G4 on every run). The legacy line "
        "charges a flat 0.01 an order: a cover's smallest fill (0.01 share) pays at most 0.01 x (1 - price) "
        "< 0.01, so every cover is refused PARTIAL_FEE, no positive floor arises and the line's "
        "precondition is never met (the strategy is one-sided at a flat commission of 0.01 or more). "
        "Retention WITH a commission as the binding rule is ia_retention_fee (+mirror) at 0.002 an order: "
        "an add sent after the positive floor, sized by retention; at commission 0 ia_reversals_fast and "
        "ia_wiggle_cover (retention-sized adds), and legacy if_h_retention_fee_0 (+_down), which gate"),
    "if_h_retention_fee_0": (APPLICABLE, ("ia_reversals_fast", "ia_wiggle_cover"),
        "retention at commission 0 (the venue's recorded maker commission); the legacy line passes today and "
        "keeps gating with no allowance"),
    "if_h_retention_fee_002": (APPLICABLE, ("ia_retention_fee", "ia_retention_fee_mirror",
                                            "ia_fee_flat_stress"),
        "as if_h_retention at 0.02 an order: not exercisable (every cover refused PARTIAL_FEE); the downside "
        "bound under a flat commission is ia_fee_flat_stress, retention with a commission as the binding "
        "rule ia_retention_fee (+mirror)"),
    "if_h_dust_fill": (APPLICABLE, ("ia_dust_cover_fee", "ia_fee_flat_stress"),
        "a dust fill carrying the whole commission keeps the bound. The legacy line needs a cover sent while "
        "a positive floor is held under a 0.01-0.02 flat commission, which cannot arise here (see "
        "if_h_retention). END TO END at 0.002 an order: ia_dust_cover_fee has the cover refused by name "
        "(PARTIAL_FEE) while a 0.01 fill would pay less than the commission, then sent, then a 0.01 fill of "
        "it carrying the whole commission (G16 on every run). NOT COVERED END TO END at 0.01-0.02 an order: "
        "there every cover is refused, so no dust fill of a cover can occur (ia_fee_flat_stress: none sent)"),
    "if_i_no_taker_intent": (APPLICABLE, ("ia_reject_post_only",), "post-only only, also under rejection (G1)"),
    "if_j_restart": (APPLICABLE, ("ia_restart_mid",),
        "a restart mid-window; here with inventory, a partly filled resting order, a new Session"),
    "if_k_partial_fill": (APPLICABLE, ("ia_partial_fills", "ia_partial_gap_stranded",
                                       "ia_partial_gap_stranded_mirror", "ia_touch_queue"),
        "the legacy hook fills a fixed 0.20 of an order; this strategy's clip is 0.10, so the harness aborts "
        "(AssertionError; reconciled only with the abort's own signature, LEGACY_WITNESS). Partial fills are "
        "scripted here as a fraction of the order, from an UP and from a DOWN opening"),
    "if_l_three_windows": (APPLICABLE, ("ia_three_windows",),
        "campaign loss stop over three losing windows; the legacy driver rebuilds the grant documents "
        "without the mode's pin, which arming now refuses, so it is re-run here with the pin carried"),
    "if_m_sustained_up_from_up": (OBSOLETE, ("ia_one_way_up", "ia_late_window", "ia_reversals_fast",
                                             "ia_wiggle_cover"),
        "its only failure is the legacy 210 s rule on a late add (0.01 share at 230 s, sized by retention, "
        "after a positive floor); adds until 260 s are this strategy's stated behaviour (G5 bounds them). "
        "An add after a held positive floor is graded by G4 in ia_reversals_fast and ia_wiggle_cover"),
    "if_n_sustained_up_from_down": (APPLICABLE, ("ia_one_way_up",),
        "a sustained move against the position ends one-sided inside the limits"),
    "if_o_sustained_down_from_down": (APPLICABLE, ("ia_one_way_down",),
        "a sustained move in favour of the position stays inside the limits"),
    "if_p_single_reversal": (APPLICABLE, ("ia_single_reversal", "ia_single_reversal_mirror"),
        "a cover after the reversal that fills and raises the worst case"),
    "if_q_repeated_reversals": (APPLICABLE, ("ia_reversals_slow", "ia_reversals_fast"),
        "the legacy line passes when a cover is merely SENT; here both sides must be HELD at the end"),
    "if_r_flat_with_fill": (APPLICABLE, ("ia_wiggle_cover", "ia_wiggle_no_fill"),
        "no cancel/replace churn on a flat book"),
    "if_s_partial_cancel_stranded": (APPLICABLE, ("ia_partial_gap_stranded", "ia_partial_gap_stranded_mirror",
                                                  "ia_partial_fills", "ia_stale_step_book"),
        "a partly filled order whose rest is withdrawn BY A STALE BOOK and is then stranded one-sided to "
        "settlement inside the limits, counted once: ia_partial_gap_stranded (+mirror) is that combination "
        "(harness abort as if_k)"),
    "if_t_partial_reprice": (APPLICABLE, ("ia_partial_fills",),
        "sizes follow what is held (as if_k); the same-side re-priced order after a partial fill is REQUIRED "
        "by the verdict of ia_partial_fills, not only scripted"),
    "if_u_late_above_ceiling": (OBSOLETE, ("ia_one_way_down", "ia_one_way_up", "ia_single_reversal"),
        "its failure is that ANY complement was proposed in the run; this strategy may cover early at pair "
        "cost <= 0.98. The part that matters is graded here: G7 on every cover sent in every run (price + "
        "commission + the heavy side's average cost <= 0.98), and ia_one_way_* require the late cover to be "
        "refused BY NAME as ABOVE_CEILING at every step from 200 s"),
    "if_v_low_price_open": (APPLICABLE, ("ia_low_price_cap", "ia_dust_cover_fee", "ia_skew_open"),
        "an extreme opening book: a low-price opening that fills (ia_low_price_cap, ia_dust_cover_fee) and "
        "the opposite extreme where nothing may be opened (ia_skew_open)"),
    "if_w_low_price_ladder": (OBSOLETE, ("ia_low_price_cap",),
        "needs more than 0.5 shares of imbalance to be exercised; this strategy caps imbalance at 0.20 "
        "(tighter). ia_low_price_cap is the low-price ladder where the 0.20 cap is the binding rule and is "
        "named (IMBALANCE); G8 counts held plus the order being sent"),
    "if_x_send_cap": (APPLICABLE, ("ia_send_bound",),
        "the cap; the planner now states WINDOW_ORDER_CAP_SPENT itself instead of proposing an order the "
        "executor refuses, which is the refusal the legacy line looks for. The executor's own refusal "
        "(WINDOW_ORDER_CAP) is exercised by test_the_executor_cap_refuses_what_the_planner_was_made_to_propose"),
    "if_y_cap_churn": (OBSOLETE, ("ia_wiggle_no_fill", "ia_send_bound"),
        "its failures are the 210 s / 90 s rules of the common checks; its own verdict is never reached and "
        "would report that the cap was not reached (3 sends). Churn is bounded (G9) and no longer occurs on "
        "a moving bid"),
    "if_z_venue_terms": (APPLICABLE, ("ia_min_qty_late", "ia_retention_fee", "ia_min_qty_010"),
        "the venue's stated minimum and tick are respected: ia_min_qty_late states a 0.10 minimum on a path "
        "whose only admissible add is the 0.05 late clip (withheld), ia_retention_fee states 0.01 and tick "
        "and a 0.01-share order (retention-sized) is sent against them. No 0.01-share order arises on the "
        "legacy path itself. The package does not set FIRST_RUNG_FALLBACK, so the executor's own "
        "venue-terms check of a first rung is not part of this lane"),
}


def legacy_base(name: str) -> str:
    """The LEGACY_43 key of a legacy scenario: its own name with `_down` removed when that is listed,
    else without the commission suffix."""
    if name in LEGACY_43:
        return name
    if name.endswith("_down") and name[:-5] in LEGACY_43:
        return name[:-5]
    name = name[:-5] if name.endswith("_down") else name
    for cut in ("_fee_001", "_fee_002", "_fee_0"):
        if name.endswith(cut):
            return name[:-len(cut)]
    return name


#: THE EXACT legacy failure reasons this reconciliation explains, per legacy line, as observed on this
#: package. A line stops gating ONLY when every reason it reports is in its set here AND every covering
#: scenario passed. A line that is not listed (the 18 that pass today) has no allowance at all: the day it
#: fails, for whatever reason, it gates. A listed line that reports any OTHER reason gates as well.
_OLD_TIMES = frozenset({"RISK_ADDING_ORDER_FROM_210S", "OPENING_AFTER_THE_OPENING_WINDOW"})
_NO_EARLY = frozenset({"EARLY_COMPLEMENT_WAS_NEVER_REFUSED", "COMPLEMENT_BEFORE_LATE_PHASE"})
_NO_FLOOR = frozenset({"NO_POSITIVE_FLOOR_REACHED"})
#: the legacy hook fills a fixed 0.20 of an order whose quantity here is 0.10 and the simulated venue's own
#: assertion (filled <= quantity) stops the run. Its text exists only where assertions are rewritten (under
#: pytest); in a plain interpreter the assertion carries no text, so there the pin is the exception alone.
_HOOK_020 = frozenset({"RUN_FAILED:AssertionError: assert Decimal('0.20') <= Decimal('0.10')",
                       "RUN_FAILED:AssertionError: "})
#: lines whose listed reasons are ONE compound failure (a precondition not met): they are reconciled only
#: when the line reports EXACTLY that set. One of the reasons alone is another failure and gates.
LEGACY_ALL_OF = frozenset({"if_f_cutoff", "if_d_late_risk_reduction", "if_d_late_risk_reduction_down"})
HOOK_QTY = D("0.20")


def _witness_hook_abort(r: Mapping[str, Any]) -> List[str]:
    """The bare `AssertionError` is reconciled ONLY with the signature of the legacy hook's over-fill on
    the legacy run itself: the run ended on an assertion at the first poll after the opening (exactly one
    step judged, at 0 s), with exactly one order sent, post-only, at 0 s, of a quantity BELOW the hook's
    fixed 0.20, still open at the venue, nothing filled and the hook not completed. A message-less assert
    anywhere else in the run (later, with inventory, with another order) does not match."""
    b, bad = r.get("if") or {}, []
    if not str(r.get("error") or "").startswith("AssertionError: "):
        bad.append("NOT_AN_ASSERTION:%s" % r.get("error"))
    orders, log = r.get("orders") or [], b.get("log") or []
    if not (len(orders) == 1 and float(orders[0]["t"]) == 0.0 and orders[0]["post_only"] is True
            and D(str(orders[0]["qty"])) < HOOK_QTY):
        bad.append("NOT_ONE_OPENING_BELOW_THE_HOOK_QUANTITY:%d" % len(orders))
    if not (len(log) == 1 and float(log[0]["t"]) == 0.0 and log[0]["sent"] == 1 and log[0]["vopen"] == 1):
        bad.append("NOT_ABORTED_AT_THE_FIRST_POLL:%s" % [l["t"] for l in log][:4])
    if "partial_done" in b:
        bad.append("THE_HOOK_COMPLETED")
    if b.get("fills") or any(D(str(v)) != 0 for v in (b.get("qty") or {UP: 1}).values()):
        bad.append("SOMETHING_FILLED")
    if b.get("venue_open_after") != 1:
        bad.append("THE_OPENING_IS_NOT_THE_ORDER_LEFT_AT_THE_VENUE")
    return bad


def _witness_ceiling(r: Mapping[str, Any]) -> List[str]:
    """COMPLEMENT_SENT_ABOVE_THE_CEILING (the legacy grader raises it for ANY complement) is reconciled ONLY
    when every complement the legacy run sent is INSIDE the ceiling on the legacy run's own evidence: its
    price plus the heavy side's average cost at that send <= 0.98. The heavy side's cost must be provable
    (every earlier order of that side filled whole: their quantities sum to what was held); a commission,
    a partial fill or a cover with nothing held is not provable here and gates."""
    orders, bad = r.get("orders") or [], []
    covers = [o for o in orders if IFA.derived_kind(o) == "IMPROVE_FLOOR"]
    if r.get("error") or not covers:
        return ["NO_COMPLEMENT_TO_JUDGE"]
    b = r.get("if") or {}
    for o in covers:
        heavy = other(o["side"])
        # no commission hidden in the heavy side's cost: every order of that side filled whole and the
        # ledger's cost of the side is exactly their quantity x price
        mine = [x for x in orders if x["side"] == heavy]
        if ((b.get("qty") or {}).get(heavy) != sum((D(str(x["qty"])) for x in mine), ZERO)
                or (b.get("cost") or {}).get(heavy) != sum((D(str(x["qty"])) * D(str(x["price"]))
                                                            for x in mine), ZERO)):
            return ["HEAVY_SIDE_COST_NOT_PROVABLE_FROM_THE_LEGACY_EVIDENCE"]
    for o in covers:
        heavy = other(o["side"])
        prior = [x for x in orders if x["side"] == heavy and x["t"] < o["t"]]
        hq = sum((D(str(x["qty"])) for x in prior), ZERO)
        if hq <= 0 or hq != D(str(o["inv_before"][heavy])):
            bad.append("HEAVY_SIDE_COST_NOT_PROVABLE_AT_%s" % o["t"])
            continue
        pair = D(str(o["price"])) + sum((D(str(x["qty"])) * D(str(x["price"])) for x in prior), ZERO) / hq
        if pair > CEILING_MAX:
            bad.append("COMPLEMENT_AT_%s_PAIR_COST_%s_ABOVE_0.98" % (o["t"], pair.quantize(D("0.0001"))))
    return bad


#: legacy line -> a check of the LEGACY RUN'S OWN EVIDENCE that must hold besides the reason text. Without
#: the run (or when the check cannot be made) the line is NOT reconciled: it gates.
LEGACY_WITNESS: Dict[str, Callable[[Mapping[str, Any]], List[str]]] = {
    "if_k_partial_fill": _witness_hook_abort, "if_k_partial_fill_down": _witness_hook_abort,
    "if_s_partial_cancel_stranded": _witness_hook_abort,
    "if_s_partial_cancel_stranded_down": _witness_hook_abort,
    "if_t_partial_reprice": _witness_hook_abort,
    "if_u_late_above_ceiling": _witness_ceiling, "if_u_late_above_ceiling_down": _witness_ceiling,
}
LEGACY_EXPECTED: Dict[str, frozenset] = {
    "if_a_single_maker_start": _OLD_TIMES,
    "if_d_late_risk_reduction": _NO_EARLY, "if_d_late_risk_reduction_down": _NO_EARLY,
    "if_e_stale_book": _OLD_TIMES,
    "if_f_cutoff": frozenset({"NO_ORDER_RESTING_AT_THE_CUTOFF", "RESTING_ORDER_NOT_WITHDRAWN"}),
    "if_h_retention": _NO_FLOOR, "if_h_retention_down": _NO_FLOOR,
    "if_h_retention_fee_002": _NO_FLOOR, "if_h_retention_fee_002_down": _NO_FLOOR,
    "if_h_dust_fill_fee_001": frozenset({"DUST_FILL_OF_A_COMPLEMENT_NOT_EXERCISED"}),
    "if_h_dust_fill_fee_002": frozenset({"DUST_FILL_OF_A_COMPLEMENT_NOT_EXERCISED"}),
    "if_k_partial_fill": _HOOK_020, "if_k_partial_fill_down": _HOOK_020,
    "if_s_partial_cancel_stranded": _HOOK_020, "if_s_partial_cancel_stranded_down": _HOOK_020,
    "if_t_partial_reprice": _HOOK_020,
    "if_l_three_windows": frozenset({
        "RUN_FAILED:ValueError: INVENTORY_FIRST_INVALID:INDEPENDENT_GRANT_NOT_PINNED:L5_PERSISTENT_ENVELOPE"}),
    "if_m_sustained_up_from_up": frozenset({"RISK_ADDING_ORDER_FROM_210S"}),
    "if_u_late_above_ceiling": frozenset({"COMPLEMENT_SENT_ABOVE_THE_CEILING"}),
    "if_u_late_above_ceiling_down": frozenset({"COMPLEMENT_SENT_ABOVE_THE_CEILING"}),
    "if_w_low_price_ladder": frozenset({"LOW_PRICE_IMBALANCE_NOT_EXERCISED:0.20 shares"}),
    "if_w_low_price_ladder_down": frozenset({"LOW_PRICE_IMBALANCE_NOT_EXERCISED:0.20 shares"}),
    "if_x_send_cap": frozenset({"NO_ORDER_WAS_REFUSED_BY_THE_CAP"}),
    "if_y_cap_churn": _OLD_TIMES,
    "if_z_venue_terms": frozenset({"NO_ONE_CENT_SHARE_ORDER_SENT"}),
}


def reconcile_legacy(legacy: Mapping[str, Any], mine: Mapping[str, Any]) -> Dict[str, Any]:
    """Each legacy line with its status for this strategy. A legacy FAIL stops gating only when ALL of:
    the line is listed in LEGACY_EXPECTED; it reports at least one reason and EVERY reason it reports is in
    its set there (for a LEGACY_ALL_OF line: exactly that set); where LEGACY_WITNESS names a check, that
    check holds on the legacy run's own evidence (`legacy["runs"]`; no run, no reconciliation); its
    LEGACY_43 entry names scenarios of this set and EVERY one of them passed. Anything else keeps gating:
    an unmapped line, a line that passes today and fails tomorrow, a listed line that reports a reason
    the table does not explain, a witness that does not hold, a failed covering scenario."""
    table, gating = {}, []
    runs = legacy.get("runs") or {}
    fails: Dict[str, List[str]] = {}
    for f in legacy.get("failures") or []:
        n, _, why = str(f).partition(":")
        fails.setdefault(n, []).append(why)
    for name, verdict in (legacy.get("capabilities") or {}).items():
        status, by, why = LEGACY_43.get(legacy_base(name), (APPLICABLE, (), "NOT MAPPED"))
        covered = bool(by) and all(mine["capabilities"].get(x) == "PASS" for x in by)
        got = fails.get(name, [])
        allowed = LEGACY_EXPECTED.get(name)
        unexpected = sorted(set(got) - set(allowed or ())) if allowed is not None else sorted(set(got))
        explained = allowed is not None and bool(got) and not unexpected
        if explained and name in LEGACY_ALL_OF and set(got) != set(allowed):
            unexpected = ["ONLY_PART_OF_THE_RECONCILED_SET:%s" % ",".join(sorted(set(got)))]
            explained = False
        witness: List[str] = []
        if explained and name in LEGACY_WITNESS:
            try:
                witness = (list(LEGACY_WITNESS[name](runs[name])) if isinstance(runs.get(name), Mapping)
                           else ["LEGACY_RUN_NOT_AVAILABLE"])
            except Exception as exc:                                                  # noqa: BLE001
                witness = ["WITNESS_UNREADABLE:%s" % type(exc).__name__]
            if witness:
                unexpected = ["WITNESS:%s" % x for x in witness]
                explained = False
        if verdict == "PASS":
            outcome = "%s, legacy PASS" % status
        elif covered and explained:
            outcome = ("OBSOLETE, replaced" if status == OBSOLETE
                       else "APPLICABLE, legacy line not exercisable; intent passes in this set")
        else:
            outcome = "%s, STILL FAILING%s" % (status, (
                " (reason not reconciled: %s)" % ",".join(unexpected or ["NONE_REPORTED"])
                if not explained else ""))
            gating.append(name)
        table[name] = {"legacy": verdict, "legacy_failures": got, "status": status,
                       "covered_by": list(by), "covered": covered, "explained": explained,
                       "witness_required": name in LEGACY_WITNESS and verdict != "PASS",
                       "unexpected_reasons": unexpected if verdict != "PASS" else [],
                       "outcome": outcome, "why": why}
    return {"table": table, "still_gating": gating}


def extend(rep: Dict[str, Any], env: Mapping[str, str], *, workdir: Optional[str] = None) -> Dict[str, Any]:
    """Add this set to a report that already carries the legacy sets, in place. The legacy verdicts are
    kept as they are under their own keys; the report's failures become this set's failures plus every
    legacy failure `reconcile_legacy` leaves gating plus every non-scenario failure of the legacy sets."""
    # (a legacy line's failures are dropped from the gating list only when the WHOLE line is reconciled)
    if not selected(env):
        return rep
    res = simulate(env, workdir=workdir)
    res.pop("runs", None)                          # the simulated venues stay out of the report
    legacy = rep.get("inventory_first") or {}
    rec = reconcile_legacy(legacy, res)
    res["legacy_43"] = rec
    names = set(legacy.get("capabilities") or {}) | set(IFA.REPLACES)
    kept = [f for f in rep.get("failures") or []
            if str(f).partition(":")[0] not in names or str(f).partition(":")[0] in rec["still_gating"]]
    rep["independent_accumulation"] = res
    rep["failures"] = kept + res["failures"]
    rep["ok"] = not rep["failures"]
    return rep
