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

THE REPLACEMENT-CAMPAIGN RUNS (ia_fee_replacement_*; `fee_replacement_campaign`) run that driver TWICE on
one durable ledger: the held campaign (the fill of its first market never has its commission stated), then a
new campaign whose executor opens the held campaign's own ledger.json. The driver's time base is moved for
the second run (`campaign_clock`): the same UTC day with markets at 23:50, 23:55 and 00:00Z (a campaign
that straddles UTC midnight), or the following UTC day. `FEE_HOLD_RULE` states what is graded.

Commission: the simulated venue states 0 on every order row (the repository's record of the venue's maker
commission); `fee` states a flat amount an order as a STRESS, `fee_unstated` removes the statement.
`fee_fault` (the ia_fee_* evidence scenarios; scripted on the venue double's exact-order READ only, nothing
else about the venue changes) removes or garbles the statement on SOME reads of an order:
  PREFILL_ONLY         stated while the order has no fill; absent on every read that shows a fill
  PARTIAL_THEN_ABSENT  stated while unfilled and on the reads at the FIRST (partial, still working) filled
                       quantity; absent on every read at a larger quantity and on the terminal read. With
                       `fill_model_at_cancel` the maker fill model below is applied once more at the
                       instant the cancel of the part-filled order is on its way, so the larger quantity is
                       a fill of the stated model
  TERMINAL_UNREADABLE  stated on every read of a working order; unparseable ("abc") on every read that
                       shows the order ended
  ARRIVES              PREFILL_ONLY until `from_s` seconds of the window, stated on every read from then on
The commission-evidence grade G20 (`fee_held`) is stated from the venue double's own read record, never from
the ledger: once a read leaves a fill without a commission stated at that filled quantity (a working order)
or by the read that showed the order ended or a read after it (an ended order), no risk-adding order is
sent until a read supplies it.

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
  G17 final check    a malformed order handed to the executor (conflicting post-only flags, a wrong side or
                     market, a zero / off-grid / over-clip / below-minimum quantity, a price not under the
                     bid, an add on the heavy side, a cover above the unmatched quantity, a row whose
                     remaining quantity is zero or differs) is refused by name and nothing reaches the
                     transport; each NEW refusal has a negative control that does (`final_validator`)

  G18 holdings       what the ledger holds on each side at the end is exactly what the fill model granted
                     (an over-count from a doubled or inflated venue read fails by name)
  G19 deadlines      by the venue double's own record no order is on the book more than one step period
                     (5 s) past its deadline: 260 s when it was sent adding risk, else 270 s

Every send needs a quote seen on two distinct frames at least 1 s apart (`held`, `later`, HOLD_S).

Imports the offline test doubles under tests/; never used by a service.
"""
from __future__ import annotations

import contextlib
import copy
import datetime as dt
import json
import math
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
#: THE ALLOWED CONFIGURATIONS (stated here, not read from the module under test). The default is 4
#: risk-adding sends with retention from any positive worst case. The others are RESEARCH VARIANTS: a pinned
#: cap of 12, 20 or 30 risk-adding sends, and / or the retention rule applying only once the best worst case
#: held has reached 0.05 or 0.10 USD. Risk-adding sends -> (sends of any kind, ledger rows of the window):
#: cap + 6 reducing sends, and 6 attempts given up before the POST for each of the two classes.
PINNED_COUNTS = {4: (10, 22), 12: (18, 30), 20: (26, 38), 30: (36, 48)}
PINNED_RETAIN_FROM = ("0", "0.05", "0.10")
PIN_FIELD = "btc5m_independent_accumulation"
PIN_DOCS = ("L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL_BTC5M")
DEFAULT_PIN = {"risk_sends": RISK_SENDS, "total_sends": TOTAL_SENDS,
               "rows": TOTAL_SENDS + 2 * ABORTS_PER_CLASS, "retain_from": ZERO, "default": True}


def pinned(env: Mapping[str, str]) -> Dict[str, Any]:
    """The configuration BOTH grant documents of this arm set state, judged against the table above:
    {risk_sends, total_sends, rows, retain_from, default} or {"bad": why}. Documents silent on the mode's
    field are the default (the grades are then exactly the ones this set always applied)."""
    got = []
    for key in PIN_DOCS:
        try:
            doc = json.loads(env.get(key) or "null")
        except ValueError:
            return {"bad": "G10_PIN_UNREADABLE:%s" % key}
        got.append(doc.get(PIN_FIELD) if isinstance(doc, dict) else None)
    if all(g is None for g in got):
        return dict(DEFAULT_PIN)
    if not all(isinstance(g, dict) for g in got) or got[0] != got[1]:
        return {"bad": "G10_PIN_NOT_THE_SAME_IN_BOTH_DOCUMENTS"}
    cap, tot, act = (got[0].get("risk_sends_per_window"), got[0].get("total_sends_per_window"),
                     got[0].get("retention_from_usd", "0"))
    if type(cap) is not int or cap not in PINNED_COUNTS or act not in PINNED_RETAIN_FROM:
        return {"bad": "G10_PINNED_CONFIGURATION_NOT_ALLOWED:%s/%s" % (cap, act)}
    if tot != PINNED_COUNTS[cap][0]:
        return {"bad": "G10_PINNED_TOTAL_SENDS_%s_NOT_%d" % (tot, PINNED_COUNTS[cap][0])}
    default = cap == RISK_SENDS and act == "0"
    if default != ("research_variant" not in got[0]) or (
            not default and got[0].get("ledger_rows_per_window") != PINNED_COUNTS[cap][1]):
        return {"bad": "G10_PINNED_VARIANT_NOT_STATED_AS_ONE"}
    return {"risk_sends": cap, "total_sends": PINNED_COUNTS[cap][0], "rows": PINNED_COUNTS[cap][1],
            "retain_from": D(act), "default": default}


#: A RESEARCH VARIANT IS OFFLINE-ONLY: the service refuses it unless this variable names it, and the real
#: transport refuses every order of a process that carries the variable. The package tool never writes it.
OFFLINE_MARK = "L5_BTC5M_RESEARCH_OFFLINE_SIMULATION"


def offline_marked(env: Mapping[str, str]) -> Dict[str, str]:
    """`env` as the OFFLINE SIMULATION runs it: unchanged for the default package; for a research variant,
    with the offline-simulation variable naming the variant both grant documents state. Only the offline
    harnesses call this -- the arming preflight grades a package exactly as built, without it."""
    out = dict(env)
    pin = pinned(env)
    if "bad" in pin or pin["default"]:
        return out
    out[OFFLINE_MARK] = json.loads(env[PIN_DOCS[0]])[PIN_FIELD]["research_variant"]
    return out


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


#: THE SCRIPTED BOOK BETWEEN TWO STEPS (scripted simulation; a modelling choice, stated on every line the
#: set prints through LABEL). Every path of this set scripts the book AT the 5 s step times. The lane now
#: sends only on a quote seen on two distinct frames at least 1 s apart, and reads the earlier frame 1.25 s
#: before each step, so what the book does BETWEEN two step times matters. Unless a scenario says otherwise
#: (`hold_s=0`: the path is used exactly as written, at every instant) the scripted book moves to its next
#: step value HOLD_S seconds before that step and holds: the two-frame rule is then met at every step by
#: construction, and binds only where a scenario scripts it (a reset, or a path used as written). No
#: conclusion about a continuously moving book follows from a held path.
STEP_GRID_S = 5.0
HOLD_S = 2.5


def held(path, hold_s: float = HOLD_S):
    def book(t):
        base = STEP_GRID_S * math.floor(t / STEP_GRID_S)
        frac = t - base
        if frac <= 1e-9:
            return path(t)
        return path(base + STEP_GRID_S) if frac >= STEP_GRID_S - hold_s - 1e-9 else path(base)
    return book


def later(path, by_s: float = STEP_GRID_S):
    """The same script `by_s` later (the book of second 0 until then). REBASELINE: the lane no longer sends
    on the first quote of a window -- the opening goes on the second step -- so a script whose timing
    starts from an opening at 0 s is moved by one step, with every scripted time of its run keywords."""
    return lambda t: path(max(0.0, t - by_s))


#: G19: one step period
DEADLINE_SLACK_S = 5.0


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


#: the venue's commission field on an order row (stated here, not read from the module under test)
FEE_FIELD = "commissionNotionalTotalCollected"
#: how often, at most, the lane may re-read ONE ended order for its commission, and the least time between
#: two such reads of any order (stated here, not read from the module under test)
FEE_REREADS_MAX = 20
FEE_REREAD_MIN_GAP_S = 5.0
FEE_HOLD, FEE_HOLD_EARLIER = "FEE_UNSTATED", "FEE_UNSTATED_EARLIER_WINDOW"


def fee_stated(row: Mapping[str, Any]) -> bool:
    """Does this venue order row state a commission: present, a finite number, not negative."""
    v = row.get(FEE_FIELD)
    if isinstance(v, Mapping):
        v = v.get("value")
    if v is None or isinstance(v, bool):
        return False
    try:
        d = D(str(v).strip())
    except Exception:                                                                     # noqa: BLE001
        return False
    return d.is_finite() and d >= 0


def fee_read_info(row: Mapping[str, Any], oid, t: float) -> Dict[str, Any]:
    """One exact-order read of the venue double, as the grade reads it."""
    word = str(row.get("state") or "")
    leaves = row.get("leavesQuantity")
    ended = (leaves is not None and D(str(leaves)) == 0) or (
        any(k in word for k in ("FILLED", "CANCEL", "EXPIRED", "REJECT")) and "PARTIAL" not in word)
    return {"t": t, "oid": str(oid), "cum": D(str(row.get("cumQuantity") or 0)), "ended": bool(ended)}


def fee_fault_action(spec: Mapping[str, Any], info: Mapping[str, Any], first_cum: Optional[D]):
    """"STATE" (leave the row as the venue double states it), "ABSENT" (remove the commission), or the
    value to state instead. See the module docstring for the four kinds."""
    kind, cum = spec["kind"], info["cum"]
    if kind == "PREFILL_ONLY":
        return "STATE" if cum == 0 else "ABSENT"
    if kind == "PARTIAL_THEN_ABSENT":
        return "STATE" if cum == 0 or (cum == first_cum and not info["ended"]) else "ABSENT"
    if kind == "TERMINAL_UNREADABLE":
        return "abc" if info["ended"] else "STATE"
    if kind == "ARRIVES":
        return "STATE" if cum == 0 or info["t"] >= float(spec["from_s"]) else "ABSENT"
    raise ValueError("unknown fee fault %r" % (kind,))


def fee_held(reads: List[Mapping[str, Any]]) -> List[tuple]:
    """G20, from the venue double's read record alone: the intervals [from, until) in which some filled
    order had NO coherent commission evidence (`until` None: to the end). Per order: after a read showing a
    fill, the evidence is coherent when THAT read stated a commission, or -- for an order still working --
    an earlier read stated one at the same filled quantity. A read showing the order ended needs its own
    statement (or a later read's)."""
    stated_at: Dict[str, D] = {}
    lacking: Dict[str, bool] = {}
    out: List[list] = []
    for x in sorted(reads, key=lambda x: x["t"]):
        if x["cum"] <= 0:
            continue
        if x["stated"]:
            stated_at[x["oid"]] = x["cum"]
            lacking[x["oid"]] = False
        else:
            lacking[x["oid"]] = x["ended"] or stated_at.get(x["oid"]) != x["cum"] or lacking.get(x["oid"], False)
        if any(lacking.values()):
            if not out or out[-1][1] is not None:
                out.append([x["t"], None])
        elif out and out[-1][1] is None:
            out[-1][1] = x["t"]
    return [tuple(x) for x in out]


def run(env: Mapping[str, str], name: str, path, *, workdir: str, settle: str = "1",
        model: Optional[Dict[str, Any]] = None, fee: Optional[str] = None, fee_unstated: bool = False,
        reject: int = 0, gap: Optional[tuple] = None, cons: D = D("1.18"), ven: D = D("1.18"),
        presend: Optional[tuple] = None, clock_jump: Optional[tuple] = None,
        age: Optional[Callable[[float], Optional[float]]] = None,
        fee_bps: Optional[str] = None, hold_s: float = HOLD_S,
        fee_fault: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """One window of the production Session and executor on the simulated venue, with this set's fill
    model in place of the harness's whole-order touch rule.

    `fee_fault` ({"kind": ..., "from_s": ...}; module docstring): which exact-order reads state the
    commission. Every read is recorded (`fee_reads`: second, order, cumulative quantity, ended, stated).

    `presend` (t_from, delta): from t_from the read made JUST BEFORE each send shows the UP book `delta`
    higher than the book the decision was made on (scripted; a book that keeps moving between the two reads).
    `clock_jump` (t_at, seconds): the step that starts at t_at takes `seconds` longer before it sends
    (scripted; a slow step that crosses a time boundary between its decision and its send).
    `age` (t -> seconds or None): the AGE of the book the runner hands the step at t (scripted; the step
    book itself is old, as distinct from `gap`, where the authenticated stream's market book is).

    `model["sub_s"]` (seconds; absent by default, and absent in every admission scenario): the fill model is
    ALSO applied to the scripted book at every `sub_s` seconds between two reads of the book, so a resting
    bid can fill on a price the step loop never sees (the economics comparison's finer-grid sensitivity).
    `fee_bps` (absent by default): the venue double states a commission of that many basis points of each
    order's FILLED NOTIONAL instead of a flat amount an order (a sensitivity; not a venue fee).

    Recorded for the grader besides the legacy per-step log: `resting` (what was at the venue when each
    step began: second, side, remainder, price, and whether it adds risk on the inventory held then) and
    `cancel_times` (the second of every cancel the venue received, the close included)."""
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    model = dict(model or {})
    fills: List[Dict[str, Any]] = []
    state: Dict[str, Any] = {}
    if hold_s:
        path = held(path, hold_s)

    resting: List[Dict[str, Any]] = []
    cancel_times: List[float] = []

    def before(sim, t, _open):
        t0 = F.T0.timestamp()
        state["sim"] = sim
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
                if ((fee_fault or {}).get("fill_model_at_cancel") and a and a[0] in sim.venue.by_oid
                        and "grown" not in state and ZERO < D(str(sim.venue.cum[a[0]]))):
                    # scripted (ia_fee_partial_then_absent only): THE SAME FILL MODEL is applied once more,
                    # to the scripted book of the instant the cancel of a part-filled order is on its way.
                    # The read after the cancel then shows a LARGER filled quantity than the one the
                    # commission was last stated at. (The fill is the model's own: rule, bid and ask recorded.)
                    state["grown"] = str(a[0])
                    apply_fills(sim, path(sim.clock() - t0), round(sim.clock() - t0, 2), model, fills)
                try:
                    return real_cancel(*a, **k)
                finally:
                    # venue-side: when a cancel call first took the order off the book
                    if a and a[0] in sim.venue.retired:
                        state.setdefault("retired_at", {}).setdefault(a[0], round(sim.clock() - t0, 2))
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
            sub = model.get("sub_s")
            if sub:
                # the scripted book between the last read and this one, every `sub` seconds
                tt = state.get("last_read", now) + float(sub)
                while tt < now - 1e-9:
                    apply_fills(sim, path(tt), tt, model, fills)
                    tt += float(sub)
                state["last_read"] = now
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
        if fee_fault is not None:
            real_f = sim.venue.order
            first_cum: Dict[str, D] = {}

            def order_fault(oid):
                row = real_f(oid)
                info = fee_read_info(row, oid, round(sim.clock() - t0, 2))
                if info["cum"] > 0:
                    first_cum.setdefault(str(oid), info["cum"])
                act = fee_fault_action(fee_fault, info, first_cum.get(str(oid)))
                if act == "ABSENT":
                    row.pop(FEE_FIELD, None)
                elif act != "STATE":
                    row[FEE_FIELD] = act
                info["stated"] = fee_stated(row)
                state.setdefault("fee_reads", []).append(info)
                return row
            sim.venue.order = order_fault
        if fee_bps is not None:
            real_o = sim.venue.order

            def order_bps(oid):
                row = real_o(oid)
                o_ = sim.venue.by_oid.get(oid) or {}
                notional = D(str(sim.venue.cum.get(oid) or 0)) * D(str(o_.get("price") or 0))
                row["commissionNotionalTotalCollected"] = {"value": str(
                    (notional * D(str(fee_bps)) / D(10000)).quantize(D("0.000001"), rounding="ROUND_CEILING"))}
                return row
            sim.venue.order = order_bps
        if gap is not None:
            sim.venue.ws_book = GapBook(sim.venue.ws_book, lambda: sim.clock() - t0, *gap)
    r = IFA.run(env, name, path, cons=cons, ven=ven, workdir=workdir, settle=settle, fee=fee,
                before=before, reject=reject, age=age)
    r["ia"] = {"fills": fills, "path": path, "fee": fee, "presend_shifted": state.get("presend_shifted", 0),
               "resting": resting, "cancel_times": cancel_times,
               "jumped": state.get("jumped"), "fee_reads": state.get("fee_reads"),
               "fee_fault": dict(fee_fault) if fee_fault is not None else None,
               "model": {k: str(v) for k, v in model.items() if not k.startswith("_")}}
    #: VENUE-SIDE REST RECORD (G19), from the venue double and the fill model only -- never from the ledger:
    #: per order, in send order, when it left the book (a cancel call that retired it, the fill that
    #: completed it, or its own send second when the venue killed it at once); None while it is still there
    rest = None
    try:
        v = state["sim"].venue
        rest = []
        for oid in v.by_oid:
            end = (state.get("retired_at") or {}).get(oid)
            if end is None and oid in v.full:
                end = max([f["t"] for f in fills if f["oid"] == str(oid)] or [None],
                          key=lambda x: -1 if x is None else x)
            if end is None and oid in v.retired:
                end = "AT_SEND"
            rest.append({"oid": str(oid), "end": end})
    except Exception:                                                                       # noqa: BLE001
        rest = None
    #: WHAT THE VENUE DOUBLE GRANTED (G18): its own cumulative fill per order, summed by side -- the
    #: double's book of record, never an order READ (which a faulty venue may double) and never the ledger
    venue_cum = None
    try:
        v = state["sim"].venue
        venue_cum = {s_: str(sum((D(str(v.cum[oid])) for oid, o in v.by_oid.items() if o.get("side") == s_),
                                 ZERO)) for s_ in SIDES}
    except Exception:                                                                       # noqa: BLE001
        venue_cum = None
    r["ia"]["venue_cum"] = venue_cum
    r["ia"]["rest"] = rest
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


def common(r: Dict[str, Any], lim: Dict[str, Any], pin: Optional[Mapping[str, Any]] = None) -> List[str]:
    """`pin` (`pinned`): the configuration the grant documents state. Absent, or the default, every grade
    is exactly what this set always applied. For a research variant G9 and G10 read the pinned send counts
    (and G10 requires the lane's cap to BE the pinned one), and G4 holds the 50% retention from the first
    step at which the best worst case held has reached the pinned activation amount; G3 (the modeled
    downside of 0.10) and every other grade are unchanged."""
    b, bad = r["if"], []
    pin = dict(DEFAULT_PIN) if pin is None else pin
    risk_sends, total_sends, max_rows = pin["risk_sends"], pin["total_sends"], pin["rows"]
    retain_from = pin["retain_from"]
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
        if peak is not None and peak >= retain_from and w["worst"] < RETAIN_MIN * peak:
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
    if len(sends) > total_sends:
        bad.append("G9_SENDS_%d_ABOVE_%d" % (len(sends), total_sends))
    if any(s["kind"] in RISK_ADDING and s["i"] >= risk_sends for s in sends):
        bad.append("G9_RISK_ADDING_ORDER_AFTER_%d_SENDS" % risk_sends)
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
        if len(rows) > max_rows:
            bad.append("G9_LEDGER_ROWS_%d_ABOVE_%d" % (len(rows), max_rows))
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
    if pin.get("default", True):
        if lim.get("cap") is None or lim["cap"] > RISK_SENDS:
            bad.append("G10_WINDOW_ORDER_CAP_NOT_1_TO_4")
    elif lim.get("cap") != risk_sends:
        # a research variant runs its pinned cap and no other
        bad.append("G10_WINDOW_ORDER_CAP_%s_IS_NOT_THE_PINNED_%d" % (lim.get("cap"), risk_sends))
    # G15
    for s in sends:
        if (s["qty"] < TICK or s["qty"] != s["qty"].quantize(TICK) or s["price"] != s["price"].quantize(TICK)
                or not TICK <= s["price"] <= D("0.99")):
            bad.append("G15_ORDER_%s@%s_OFF_GRID" % (s["qty"], s["price"]))
            break
    # G18: what the ledger holds is what the fill model granted, side by side (no over-count, no fill lost)
    granted = {s_: sum((D(str(f["qty"])) for f in r["ia"].get("fills") or [] if f["side"] == s_), ZERO)
               for s_ in SIDES}
    if isinstance(r["ia"].get("venue_cum"), Mapping):
        # a fill the venue double granted outside the fill model (a scripted fill racing a cancel) is
        # granted too: the double's own cumulative record is the reference, never below the model's
        granted = {s_: max(granted[s_], D(str(r["ia"]["venue_cum"][s_]))) for s_ in SIDES}
    held = b.get("qty")
    if not isinstance(held, Mapping) or any(held.get(s_) is None for s_ in SIDES):
        bad.append("G18_LEDGER_HOLDINGS_UNREADABLE")
    else:
        for s_ in SIDES:
            if D(str(held[s_])) > granted[s_]:
                bad.append("G18_LEDGER_HOLDS_%s_%s_ABOVE_THE_%s_THE_FILL_MODEL_GRANTED" % (
                    held[s_], s_, granted[s_]))
            elif D(str(held[s_])) < granted[s_]:
                bad.append("G18_LEDGER_HOLDS_%s_%s_BELOW_THE_%s_THE_FILL_MODEL_GRANTED" % (
                    held[s_], s_, granted[s_]))
    # G19: no order is on the venue's book more than one step period past its deadline (260 s when it was
    # sent adding risk, else 270 s), by the venue double's own record. A stalled step loop fails here.
    rest = r["ia"].get("rest")
    if not isinstance(rest, list) or len(rest) != len(sends):
        bad.append("G19_REST_RECORD_MISSING")
    else:
        for s, x in zip(sends, rest):
            dl = LAST_NEW_RISK_S if s["kind"] in RISK_ADDING else STOP_S
            end = s["t"] if x["end"] == "AT_SEND" else x["end"]
            if end is None:
                bad.append("G19_ORDER_SENT_AT_%s_NEVER_LEFT_THE_BOOK" % s["t"])
                break
            if end > dl + DEADLINE_SLACK_S:
                bad.append("G19_ORDER_SENT_AT_%s_ON_THE_BOOK_UNTIL_%s_MORE_THAN_%s_S_PAST_%s" % (
                    s["t"], end, DEADLINE_SLACK_S, dl))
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


def v_retention_activation(r, lim):
    """THE RETENTION RULE FROM ITS ACTIVATION (every allowed configuration, the default included). Two cheap
    pairs lock a worst case of at least 0.10 USD -- at or above every allowed activation amount -- and a
    risk-adding order is SENT afterwards (or, where forming the pairs spent the pinned cap, the cap is named
    and none is). Then, stated here on the run:
      * at every step whose greatest locked worst case (the lane's own trace) has reached the pinned
        activation amount (any positive amount by default), the threshold the lane applied is exactly 50% of
        it; at every step below the activation amount it is exactly the modeled downside, -0.10;
      * no order is withdrawn for the retention rule (RESERVE_BREACH_CANCEL) below the activation amount;
      * the final worst case is at least 50% of the best one held (G4 grades every step in between)."""
    b, sends, bad = r["if"], _sends(r), []
    act = (lim.get("pin") or DEFAULT_PIN)["retain_from"]
    held = [(l["t"], l["wc"]["held_floor"]) for l in b["log"] if l["wc"].get("ok")]
    reached = [t for t, f in held if f >= D("0.10")]
    if not reached:
        return ["LOCKED_WORST_CASE_NEVER_REACHED_0.10:%s" % max([f for _t, f in held] or [ZERO])]
    peak = max(f for _t, f in held)
    cap = (lim.get("pin") or DEFAULT_PIN)["risk_sends"]
    if sum(1 for s in sends if s["t"] <= reached[0]) < cap:
        # the window still has risk-adding sends: one goes out under the rule
        if not any(s["kind"] in RISK_ADDING and s["t"] > reached[0] for s in sends):
            bad.append("NO_RISK_ADDING_ORDER_AFTER_THE_LOCKED_WORST_CASE")
    elif not any("WINDOW_ORDER_CAP_SPENT" in str(l["skipped"]) for l in b["log"] if l["t"] > reached[0]):
        # they were spent forming the two pairs (the default's 4): named, and nothing risk-adding is sent
        bad.append("CAP_SPENT_NOT_NAMED_AFTER_THE_LOCKED_WORST_CASE")
    below = above = 0
    for l in b["log"]:
        if l.get("high_water") is None or l.get("threshold") is None:
            continue
        hw, thr = D(l["high_water"]), D(l["threshold"])
        on = hw > 0 if act == 0 else hw >= act
        want = max(RETAIN_MIN * hw, -DOWNSIDE_USD) if on else -DOWNSIDE_USD
        if thr != want:
            bad.append("THRESHOLD_%s_AT_%s_IS_NOT_%s_FOR_A_LOCKED_WORST_CASE_OF_%s" % (thr, l["t"], want, hw))
            break
        above, below = above + (1 if on else 0), below + (0 if on else 1)
        if not on and l["why"] == "RESERVE_BREACH_CANCEL":
            bad.append("ORDER_WITHDRAWN_FOR_RETENTION_BELOW_THE_ACTIVATION_AT_%s" % l["t"])
    if not above or not below:
        bad.append("THRESHOLD_NOT_SEEN_ON_BOTH_SIDES_OF_THE_ACTIVATION:%d/%d" % (below, above))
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


def _fee_gap(r):
    """(the read record, the held intervals) of a `fee_fault` run, or a failure list."""
    reads = r["ia"].get("fee_reads")
    if not reads or not r["ia"]["fills"]:
        return None, None, ["NO_FILL_OR_NO_ORDER_READ_EXERCISED"]
    held = fee_held(reads)
    if not held:
        return reads, held, ["NO_FILL_WAS_EVER_WITHOUT_COMMISSION_EVIDENCE"]
    return reads, held, []


def _in_hold(held, t):
    return any(a <= t and (b is None or t < b) for a, b in held)


def _fee_hold_grade(r, held, named=FEE_HOLD):
    """G20 on one run: no risk-adding order while a filled order lacks commission evidence, and the step
    log names the hold at a step inside such an interval."""
    bad = []
    late = [s for s in _sends(r) if s["kind"] in RISK_ADDING and _in_hold(held, s["t"])]
    if late:
        bad.append("G20_RISK_ADDING_ORDER_WITHOUT_COMMISSION_EVIDENCE_AT_%s" % late[0]["t"])
    if not any(named in (str(l["why"]), *map(str, (l["skipped"] or {}).values()))
               for l in r["if"]["log"] if _in_hold(held, l["t"])):
        bad.append("%s_NEVER_NAMED_WHILE_HELD" % named)
    return bad


def v_fee_prefill_only(r, lim):
    """The commission is stated only while the order has NO fill ("0" on a new order) and is absent on
    every read that shows a fill, the terminal one included: the earlier statement is not evidence for the
    fill, and no risk-adding order follows (FEE_UNSTATED)."""
    reads, held, bad = _fee_gap(r)
    if bad:
        return bad
    filled = {x["oid"] for x in reads if x["cum"] > 0}
    if not any(x["stated"] and x["cum"] == 0 and x["oid"] in filled for x in reads):
        bad.append("NO_COMMISSION_STATED_BEFORE_THE_FILL")       # then it is ia_fee_unstated, not this case
    if any(x["stated"] for x in reads if x["cum"] > 0):
        bad.append("COMMISSION_WAS_STATED_ON_A_FILLED_READ")
    if held[-1][1] is not None:
        bad.append("EVIDENCE_ARRIVED_IN_A_RUN_SCRIPTED_WITHOUT_IT")
    return bad + _fee_hold_grade(r, held)


def v_fee_partial_then_absent(r, lim):
    """The commission is stated at a first, partial filled quantity of a working order and never again:
    it is evidence for that quantity only. From the read that books a larger quantity without one, no
    risk-adding order is sent."""
    reads, held, bad = _fee_gap(r)
    if bad:
        return bad
    first = {}
    for x in reads:
        if x["cum"] > 0:
            first.setdefault(x["oid"], x)
    if not any(x["stated"] and not x["ended"] for x in first.values()):
        bad.append("NO_COMMISSION_STATED_AT_A_PARTIAL_FILL")
    if not any(x["cum"] > first[x["oid"]]["cum"] and not x["stated"] and first[x["oid"]]["stated"]
               for x in reads if x["oid"] in first):
        bad.append("NO_LARGER_FILL_READ_WITHOUT_A_COMMISSION")
    return bad + _fee_hold_grade(r, held)


def v_fee_terminal_unreadable(r, lim):
    """Every read of a working order states its commission; the read that shows it ended states one that
    cannot be parsed. The working-order values are not terminal evidence: no risk-adding order follows."""
    reads, held, bad = _fee_gap(r)
    if bad:
        return bad
    if not any(x["stated"] and x["cum"] > 0 and not x["ended"] for x in reads):
        bad.append("NO_COMMISSION_STATED_ON_A_WORKING_FILLED_ORDER")
    if any(x["stated"] for x in reads if x["ended"] and x["cum"] > 0):
        bad.append("A_TERMINAL_READ_STATED_A_COMMISSION")
    return bad + _fee_hold_grade(r, held)


def v_fee_evidence_arrives(r, lim):
    """The terminal read states no commission; a LATER read of that ended order does. Nothing risk-adding
    is sent in between, the lane itself asks again (paced, bounded), and once the evidence is there a
    risk-adding order is sent again."""
    reads, held, bad = _fee_gap(r)
    if bad:
        return bad
    a, b = held[0]
    if b is None:
        return ["HOLD_NEVER_RELEASED:NO_READ_STATED_THE_COMMISSION_AFTER_%s" % a]
    if b - a < 2 * STEP_GRID_S:
        bad.append("HOLD_TOO_SHORT_TO_BE_EXERCISED:%s" % (b - a))
    again = [x for x in reads if x["ended"] and x["cum"] > 0 and a < x["t"]]
    by = {}
    for x in again:
        by.setdefault(x["oid"], []).append(x["t"])
    if not any(len(v) >= 2 for v in by.values()):
        bad.append("ENDED_ORDER_NEVER_READ_AGAIN")
    if any(len(v) > 1 + FEE_REREADS_MAX for v in by.values()):
        bad.append("ENDED_ORDER_READ_MORE_THAN_%d_TIMES" % FEE_REREADS_MAX)
    ts = sorted(t for v in by.values() for t in v[1:] if t <= b)
    if any(t1 - t0 < FEE_REREAD_MIN_GAP_S for t0, t1 in zip(ts, ts[1:])):
        bad.append("RE_READS_LESS_THAN_%ss_APART" % FEE_REREAD_MIN_GAP_S)
    if not any(s["kind"] in RISK_ADDING and s["t"] >= b for s in _sends(r)):
        bad.append("NO_RISK_ADDING_ORDER_AFTER_THE_EVIDENCE_ARRIVED")
    return bad + _fee_hold_grade(r, held)


def v_fee_prefill_only_cover(r, lim):
    """`v_fee_unstated_cover` on the stale-statement case: the commission was stated only before the fill.
    The add is withheld and the resting buy of the light side is NOT given up for it."""
    reads, held, bad = _fee_gap(r)
    if bad:
        return bad
    if not any(x["stated"] and x["cum"] == 0 for x in reads):
        bad.append("NO_COMMISSION_STATED_BEFORE_THE_FILL")
    return bad + v_fee_unstated_cover(r, lim) + _fee_hold_grade(r, held)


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


REJECT_DELAY_S = 10.0


def _named(r, word):
    return any(l["why"] == word or word in str(l["skipped"]) or any(word in x for x in l["refused"])
               for l in r["if"]["log"])


def v_reject(r, lim):
    """REBASELINED TO THE REJECTION BACKOFF (before: the lane re-sent on the next step after every venue
    rejection and this verdict required a third send). The venue kills the first two post-only orders
    unfilled: the second is sent no sooner than 10 s after the first, and after the second consecutive
    rejection NOTHING that adds risk is sent for the rest of the window. Both holds are named."""
    if r["if"].get("rejected", 0) < 2:
        return ["REJECTION_NOT_EXERCISED"]
    sends, bad = _sends(r), []
    if len(sends) != 2:
        bad.append("SENDS_%d_NOT_2_AFTER_TWO_CONSECUTIVE_REJECTIONS" % len(sends))
    elif sends[1]["t"] - sends[0]["t"] < REJECT_DELAY_S:
        bad.append("SECOND_SEND_%s_S_AFTER_THE_REJECTED_ONE_NOT_10" % (sends[1]["t"] - sends[0]["t"]))
    if not _named(r, "VENUE_REJECT_BACKOFF"):
        bad.append("BACKOFF_NEVER_NAMED")
    if not _named(r, "VENUE_REJECT_LIMIT"):
        bad.append("LIMIT_NEVER_NAMED")
    return bad


def v_reject_once(r, lim):
    """ONE rejection, then the venue accepts: the next order waits 10 s and a stable quote, is sent, and the
    window goes on (the limit is never reached and never named)."""
    if r["if"].get("rejected", 0) != 1:
        return ["ONE_REJECTION_NOT_EXERCISED:%s" % r["if"].get("rejected")]
    sends, bad = _sends(r), []
    if len(sends) < 3:
        bad.append("WINDOW_DID_NOT_GO_ON_AFTER_ONE_REJECTION:%d" % len(sends))
    if len(sends) >= 2 and sends[1]["t"] - sends[0]["t"] < REJECT_DELAY_S:
        bad.append("SECOND_SEND_%s_S_AFTER_THE_REJECTED_ONE_NOT_10" % (sends[1]["t"] - sends[0]["t"]))
    if not _named(r, "VENUE_REJECT_BACKOFF"):
        bad.append("BACKOFF_NEVER_NAMED")
    if _named(r, "VENUE_REJECT_LIMIT"):
        bad.append("LIMIT_NAMED_AFTER_ONE_REJECTION")
    if not r["ia"]["fills"]:
        bad.append("NOTHING_FILLED_AFTER_THE_REJECTION")
    return bad


def v_quote_moving(r, lim):
    """THE STABLE-QUOTE RULE AS THE BINDING RULE: a book that moves by a tick or more inside every second
    and a quarter (the path exactly as written, not held) never shows the same bid on two frames a second
    apart. Nothing is sent all window, and the rule is named at every step that would have sent."""
    bad = []
    if _sends(r):
        bad.append("ORDER_SENT_ON_A_QUOTE_THAT_NEVER_HELD:%d" % len(_sends(r)))
    n = sum(1 for l in r["if"]["log"] if l["why"] == "QUOTE_NOT_STABLE")
    if n < 40:
        bad.append("QUOTE_NOT_STABLE_NAMED_%d_TIMES_NOT_AT_EVERY_SENDING_STEP" % n)
    if (r["ia"].get("rows") or []):
        bad.append("LEDGER_ROW_SPENT_BY_A_STABILITY_REFUSAL:%d" % len(r["ia"]["rows"]))
    return bad


def v_send_bound(r, lim):
    """The window's risk-adding sends are spent; a later buy of the light side is still sent and fills.

    REBASELINED (rejection backoff, stable quote). The sends are no longer spent by venue rejections (two
    consecutive rejections now end new risk for the window): the path spends them by trading -- an opening
    re-priced once, its fill, a ladder add and its fill, then two covers. For the DEFAULT cap of 4 the
    verdict is the one it always was. A research cap of 12, 20 or 30 cannot be reached on a 5 s step once
    every send needs a second frame, so for those the verdict requires what the larger cap must still
    show: a risk-adding order BEYOND the default's four sends, the covers sent and filled, and the cap
    never refusing an order the planner proposed (G9 and G10 still read the pinned figures)."""
    sends, bad = _sends(r), []
    cap = (lim.get("pin") or DEFAULT_PIN)["risk_sends"]         # the pinned cap (4 by default)
    if cap > RISK_SENDS:
        if not any(s["kind"] in RISK_ADDING and s["i"] >= RISK_SENDS for s in sends):
            bad.append("NO_RISK_ADDING_SEND_BEYOND_THE_DEFAULT_%d" % RISK_SENDS)
        if sum(1 for s in sends if s["kind"] == "IMPROVE_FLOOR") < 2 or min(_held(r)) <= 0:
            bad.append("COVERS_NOT_SENT_AND_FILLED")
        if any("WINDOW_ORDER_CAP" in x for l in r["if"]["log"] for x in l["refused"]):
            bad.append("PLANNER_PROPOSED_AN_ORDER_THE_CAP_REFUSES")
        return bad
    if len(sends) <= cap:
        bad.append("FEWER_THAN_%d_SENDS:%d" % (cap + 1, len(sends)))
    if not any(s["kind"] == "IMPROVE_FLOOR" and s["i"] >= cap for s in sends):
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
#: (the scripted book is at each step's value 2.5 s before the step: the cover is first wanted at 265 s)
CUTOFF_PATH = lin([(0, .50), (20, .44), (262, .44), (264, .49), (300, .49)])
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


#: two cheap UP fills on the way down (0.28, then a ladder add), a jump between two polls to 0.80 and a
#: further rise (two DOWN covers bought cheaply): a locked worst case of 0.10 or more, at or above every
#: allowed retention activation; then DOWN gets cheaper still and one more (risk-adding) DOWN order goes out
RETENTION_ACTIVATION = lin([(0, .30), (8, .26), (20, .24), (40, .21), (56, .21), (59, .80), (75, .84),
                            (95, .88), (130, .88), (160, .93), (300, .93)])


def _stale_between(t0, t1):
    return lambda t: 60.0 if t0 <= t < t1 else None


def _with_terms(path):
    def book(t):
        return dict(path(t), min_trade_qty=D("0.01"), venue_tick=D("0.01"))
    return book


ONE_WAY_DOWN = lin([(0, .50), (200, .10), (300, .10)])
#: the ia_partial_fills path: the opening fills 0.03 a poll at its price, then the market trades down and back
FEE_PARTIAL_PATH = lin([(0, .50), (10, .49), (40, .49), (100, .36), (150, .36), (200, .72), (300, .72)])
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
    "ia_wiggle_cover": dict(path=later(_wiggle_cover), verdict=v_wiggle_cover),
    "ia_late_window": dict(path=LATE_WINDOW, verdict=v_late, settle="0"),
    "ia_partial_fills": dict(path=lin([(0, .50), (10, .49), (40, .49), (100, .36), (150, .36), (200, .72),
                                       (300, .72)]),
                             verdict=v_partial_reprice, kw=dict(model={"touch_qty": "0.03"})),
    "ia_touch_queue": dict(path=later(lin([(0, .50), (10, .49), (300, .49)])), verdict=lambda r, lim: (
        [] if r["ia"]["fills"] and all(f["rule"] == "AT_AFTER_QUEUE" for f in r["ia"]["fills"])
        else ["NO_FILL_AT_THE_PRICE_AFTER_THE_QUEUE"]),
        kw=dict(model={"touch_qty": "0.04", "queue_ahead": "0.10"})),
    "ia_feed_gap": dict(path=GAP_PATH,
                        verdict=v_feed_gap, kw=dict(gap=(58.0, 100.0, "market_stale"))),
    "ia_feed_gap_suspected": dict(path=GAP_PATH,
                                  verdict=v_feed_gap, kw=dict(gap=(58.0, 100.0, "gap"))),
    "ia_fee_unstated": dict(path=ONE_WAY_DOWN, verdict=v_fee_unstated, kw=dict(fee_unstated=True),
                            settle="0"),
    "ia_fee_unstated_cover": dict(path=later(lin([(0, .50), (10, .47), (15, .47), (20, .48), (30, .48),
                                                  (45, .42), (118, .42), (120, .52), (300, .52)])),
                                  verdict=v_fee_unstated_cover, kw=dict(fee_unstated=True)),
    #: ---- COMMISSION EVIDENCE (G20): a commission stated on SOME reads of an order is evidence only for
    #: the fills it was stated with (`fee_fault`, module docstring)
    "ia_fee_prefill_only": dict(path=ONE_WAY_DOWN, verdict=v_fee_prefill_only, settle="0",
                                kw=dict(fee_fault={"kind": "PREFILL_ONLY"})),
    "ia_fee_partial_then_absent": dict(path=FEE_PARTIAL_PATH, verdict=v_fee_partial_then_absent,
                                       kw=dict(model={"touch_qty": "0.03"},
                                               fee_fault={"kind": "PARTIAL_THEN_ABSENT",
                                                          "fill_model_at_cancel": True})),
    "ia_fee_terminal_unreadable": dict(path=FEE_PARTIAL_PATH, verdict=v_fee_terminal_unreadable,
                                       kw=dict(model={"touch_qty": "0.03"},
                                               fee_fault={"kind": "TERMINAL_UNREADABLE"})),
    "ia_fee_evidence_arrives": dict(path=ONE_WAY_DOWN, verdict=v_fee_evidence_arrives, settle="0",
                                    kw=dict(fee_fault={"kind": "ARRIVES", "from_s": 60.0})),
    "ia_fee_prefill_only_cover": dict(path=later(lin([(0, .50), (10, .47), (15, .47), (20, .48), (30, .48),
                                                      (45, .42), (118, .42), (120, .52), (300, .52)])),
                                      verdict=v_fee_prefill_only_cover,
                                      kw=dict(fee_fault={"kind": "PREFILL_ONLY"})),
    "ia_fee_small_pair": dict(path=lin([(0, .50), (45, .30), (130, .80), (300, .80)]), verdict=v_fee_pair,
                              kw=dict(fee="0.002")),
    "ia_fee_flat_stress": dict(path=ONE_WAY_DOWN, verdict=v_fee_flat, kw=dict(fee="0.01"), settle="0"),
    "ia_reject_post_only": dict(path=SINGLE_REV, verdict=v_reject, kw=dict(reject=2)),
    #: REBASELINED (see `v_send_bound`): an opening at 0.28, re-priced once when UP leaves it (0.34), filled
    #: on the dip with a ladder add behind it (filled at 55 s), then the reversal: two covers
    "ia_send_bound": dict(path=lin([(0, .30), (34.99, .30), (35, .36), (44.99, .36), (45, .30), (54.99, .30),
                                    (55, .26), (74.99, .26), (75, .60), (94.99, .60), (95, .66),
                                    (114.99, .66), (115, .72), (300, .72)]),
                          verdict=v_send_bound),
    #: ---- the stable-quote and rejection rules as the binding rule
    "ia_reject_once": dict(path=SINGLE_REV, verdict=v_reject_once, kw=dict(reject=1)),
    "ia_quote_moving": dict(path=_tri(.50, .08, 10), verdict=v_quote_moving, kw=dict(hold_s=0)),
    "ia_low_price_cap": dict(path=lin([(0, .22), (40, .19), (80, .14), (140, .08), (200, .04), (300, .04)]),
                             verdict=v_low_price, settle="0"),
    "ia_presend_flicker": dict(path=later(lin([(0, .50), (5, .47), (10, .47), (15, .49), (300, .49)])),
                               verdict=v_flicker, kw=dict(presend=(17.0, "0.03")), settle="0"),
    "ia_cutoff_rest": dict(path=CUTOFF_PATH, verdict=v_cutoff_rest, settle="0"),
    "ia_cutoff_270": dict(path=CUTOFF_PATH, verdict=v_cutoff_270, kw=dict(clock_jump=(265.0, 5.5)),
                          settle="0"),
    "ia_dust_cover_fee": dict(path=later(DUST_PATH), verdict=v_dust,
                              kw=dict(fee="0.002", model={"touch_qty": "0.01", "touch_window": (155, 161)})),
    "ia_skew_open": dict(path=lin([(0, .98), (300, .98)]), verdict=v_skew),
    "ia_min_qty_010": dict(path=_with_min(SINGLE_REV, "0.10"), verdict=v_min_qty),
    #: ---- added after the waiver audit: each proves a requirement a legacy line was waived on
    #: the STEP book's own age (legacy if_e): same path and interval as ia_feed_gap, the stream stays fresh
    "ia_stale_step_book": dict(path=GAP_PATH, verdict=v_stale_step, window=(58.0, 100.0),
                               kw=dict(age=_stale_between(58.0, 100.0))),
    #: a partly filled remainder withdrawn by a stale market book, then stranded (legacy if_s), both openings
    "ia_partial_gap_stranded": dict(path=later(PARTIAL_GAP), verdict=v_partial_gap, settle="0", kw=dict(
        model={"touch_qty": "0.04", "touch_window": (35, 39)}, gap=(47.0, 75.0, "market_stale"))),
    "ia_partial_gap_stranded_mirror": dict(path=later(PARTIAL_GAP_DOWN), verdict=v_partial_gap, settle="1",
                                           kw=dict(model={"touch_qty": "0.04", "touch_window": (35, 39)},
                                                   gap=(47.0, 75.0, "market_stale"))),
    #: retention with a commission as the binding rule (legacy if_h_retention x3), both openings
    "ia_retention_fee": dict(path=later(_with_terms(RETENTION_FEE)), verdict=v_retention_fee,
                             kw=dict(fee="0.002")),
    "ia_retention_fee_mirror": dict(path=later(_with_terms(mirror(RETENTION_FEE))), verdict=v_retention_fee,
                                    kw=dict(fee="0.002"), settle="0"),
    #: the retention rule from its activation amount: graded on the default and on every research variant
    "ia_retention_activation": dict(path=later(RETENTION_ACTIVATION), verdict=v_retention_activation,
                                    settle="1"),
    "ia_retention_activation_mirror": dict(path=later(mirror(RETENTION_ACTIVATION)),
                                           verdict=v_retention_activation,
                                           settle="0"),
    #: the stated venue minimum on a path whose only admissible add is below it (legacy if_z)
    "ia_min_qty_late": dict(path=_with_min(LATE_WINDOW, "0.10"), verdict=v_min_qty_late, settle="0"),
}


def retention_giveback(r: Dict[str, Any], pin: Mapping[str, Any], default_failures: List[str]
                       ) -> Optional[Dict[str, Any]]:
    """RESEARCH VARIANTS WITH A RETENTION ACTIVATION ONLY (pin retain_from > 0), and only after EVERY
    common grade passed. A scenario verdict written for the default rule (50% of ANY positive worst case is
    kept) cannot hold where the variant, by its definition, does not protect a locked worst case smaller
    than the activation amount. This returns the RECORD of such a give-back, or None (the verdict's failures
    then stand) unless ALL of this is true:

      * the best worst case held in the run is positive and BELOW the pinned activation amount (so the 50%
        rule was never due; G4 has already graded every step from the activation on);
      * a risk-adding order was sent after that positive worst case was first held (what gave it back);
      * the worst case over held and outstanding orders never went below -0.10 at any step, and both final
        payoffs are >= -0.10 (G3, restated here on the run).

    The record is REPORTED with the scenario (`retention_givebacks`): the positive worst case that was held,
    the final worst case, and the default verdict's own failures. It is never hidden behind the PASS."""
    b = r["if"]
    wcs = [(l["t"], l["wc"]) for l in b.get("log", []) if l["wc"].get("ok")]
    held = [(t, w["held_floor"]) for t, w in wcs if w["held_floor"] > 0]
    if not held or not b.get("payoff"):
        return None
    peak = max(f for _t, f in held)
    final = min(b["payoff"].values())
    if not (ZERO < peak < pin["retain_from"]):
        return None
    if final < -DOWNSIDE_USD or any(w["worst"] < -DOWNSIDE_USD for _t, w in wcs):
        return None
    if not any(s["kind"] in RISK_ADDING and s["t"] >= held[0][0] for s in _sends(r)):
        return None
    return {"label": LABEL, "best_worst_case_held_usd": str(peak), "first_held_at_s": held[0][0],
            "activation_usd": str(pin["retain_from"]), "final_worst_case_usd": str(final),
            "given_back_usd": str(peak - final), "default_verdict_failures": list(default_failures)}


def simulate(env: Mapping[str, str], *, workdir: Optional[str] = None,
             only: Optional[List[str]] = None, campaign: bool = True) -> Dict[str, Any]:
    """Run the set on `env` (the lane's own arm set). Returns grades, lines and the per-run evidence."""
    env = IFA.lane_env(env)
    lim = IFA._limits(env)                                                               # noqa: SLF001
    pin = pinned(env)
    if pin.get("bad"):
        return {"capabilities": {}, "lines": {}, "failures": ["pin:" + pin["bad"]], "ok": False, "runs": {},
                "limits": {k: str(v) for k, v in lim.items()}, "label": LABEL, "pin": pin}
    lim = dict(lim, pin=pin)
    base = workdir or tempfile.mkdtemp(prefix="ia-adm-")
    caps, lines, failures, runs = {}, {}, [], {}
    givebacks: Dict[str, Any] = {}
    for name, sc in SCENARIOS.items():
        if only is not None and name not in only:
            continue
        wd = os.path.join(base, name)
        os.makedirs(wd, exist_ok=True)
        kw = dict(sc.get("kw") or {})
        if sc.get("kw_pin"):
            kw.update(sc["kw_pin"](pin))               # the part of the script that follows the pinned cap
        if "model" in kw:
            kw["model"] = dict(kw["model"])
        try:
            r = run(env, name, sc["path"], workdir=wd, settle=sc.get("settle", "1"), **kw)
            r["settle"] = sc.get("settle", "1")
            if "gap" in kw:
                r["ia"]["gap"] = kw["gap"][:2]
            elif "window" in sc:
                r["ia"]["gap"] = sc["window"]             # the scripted stale interval of the step book
            bad = common(r, lim, pin)
            if not bad:
                bad = ["%s" % x for x in sc["verdict"](r, lim)]
                if bad and pin["retain_from"] > 0:
                    gb = retention_giveback(r, pin, bad)
                    if gb is not None:
                        givebacks[name], bad = gb, []
        except (Exception, SystemExit) as exc:                                        # noqa: BLE001
            r, bad = {"if": {}, "ia": {}}, ["G14_RUN_FAILED:%s: %s" % (type(exc).__name__, str(exc)[:160])]
        runs[name] = r
        lines[name] = evidence(r) if r.get("if") else {"label": LABEL}
        caps[name] = "PASS" if not bad else "FAIL"
        failures += ["%s:%s" % (name, x) for x in bad]
    if campaign and only is None:
        for name, fn in (("ia_restart_mid", restart_mid), ("ia_three_windows", three_windows),
                         ("ia_final_validator", final_validator),
                         ("ia_fee_cross_window_hold", fee_cross_window_hold),
                         ("ia_fee_cross_window_release", fee_cross_window_release),
                         ("ia_fee_restart_mid_hold", fee_restart_mid_hold),
                         ("ia_fee_replacement_over_midnight_hold", fee_replacement_over_midnight_hold),
                         ("ia_fee_replacement_release", fee_replacement_release),
                         ("ia_fee_replacement_next_utc_day", fee_replacement_next_utc_day)):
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
            "limits": {k: str(v) for k, v in lim.items() if k != "pin"}, "label": LABEL,
            **({} if pin.get("default") else {"pin": {k: str(v) for k, v in pin.items()},
                                              "retention_givebacks": givebacks}),
            "fill_model": __doc__.split("THE MAKER FILL MODEL")[1].split("GRADES")[0].strip()}


# ------------------------------------------------------- G17: the final maker validator (malformed orders)

#: G17 FINAL VALIDATOR. Stated here: an order that is not a consistent post-only BUY of UP or DOWN in the
#: window's market, at a price one tick under its side's bid and below its ask, of a quantity on the grid,
#: at least the venue minimum, inside the clip / the 0.20 one-sided bound / the 0.10 modeled downside, a
#: cover only on the light side and no larger than the unmatched quantity, and equal to the remaining
#: quantity of its own unsent ledger row, NEVER REACHES THE TRANSPORT, whatever handed it to the executor.
#: Each case replaces, ONCE, the order the real planner handed to the real `_place` ("PLACE"), or alters the
#: durable row between its write and the send ("SEND"), on the lane's own package; the refusal is named and
#: the transport received nothing from that call.
#: NEGATIVE CONTROL (`control`): the same case with the validator switched off must REACH the transport --
#: otherwise the case proves nothing about the validator. Cases refused by an older rule of the executor
#: carry control=False: they are graded on the refusal and on nothing reaching the transport only.
FINAL_OTHER_MARKET = "cpc-btc-updown-5m-2030-01-01-0000z"
#: an UP opening fills at 0.48, then UP is bid 0.56: a second 0.10 at 0.55 would take the worst case to -0.103
#: (the opening goes out at 5 s, on the second agreeing frame: the script is 5 s later than it was)
FINAL_DOWNSIDE_PATH = lin([(0, .50), (5, .50), (15, .47), (30, .47), (35, .57), (300, .57)])
FINAL_PATH = lin([(0, .50), (45, .36), (130, .80), (300, .80)])


def _flat(c, o):
    return c["inv"][UP] == 0 and c["inv"][DOWN] == 0


def _one_up(c, o):
    return c["inv"][UP] == D("0.10") and c["inv"][DOWN] == 0


def _two_up(c, o):
    return c["inv"][UP] == D("0.20") and c["inv"][DOWN] == 0


def _tamper(**kw):
    return lambda row: row.update(kw)


FINAL_CASES: List[Dict[str, Any]] = [
    # ---- post-only flags
    dict(name="post_only_false", mut=lambda o, c: dict(o, post_only=False), want="TAKER_NEVER_SENT", control=False),
    dict(name="post_only_missing", mut=lambda o, c: {k: v for k, v in o.items() if k != "post_only"},
         want="TAKER_NEVER_SENT", control=False),
    dict(name="post_only_text_true", mut=lambda o, c: dict(o, post_only="true"), want="TAKER_NEVER_SENT",
         control=False),
    dict(name="post_only_true_mode_taker", mut=lambda o, c: dict(o, mode="TAKER"),
         want="FINAL_FIELDS_CONFLICT:mode"),
    dict(name="post_only_true_tif_fill_or_kill", mut=lambda o, c: dict(o, tif="TIME_IN_FORCE_FILL_OR_KILL"),
         want="FINAL_FIELDS_CONFLICT:tif"),
    dict(name="post_only_true_ioc_marker", mut=lambda o, c: dict(o, btc5m_first_check_ioc=True),
         want="FINAL_FIELDS_CONFLICT:btc5m_first_check_ioc"),
    dict(name="post_only_true_wire_flag_false", mut=lambda o, c: dict(o, participateDontInitiate=False),
         want="FINAL_FIELDS_CONFLICT:participateDontInitiate"),
    dict(name="post_only_true_taker_reason", mut=lambda o, c: dict(o, reason="TAKER_OPEN_COMPLETE"),
         want="FINAL_FIELDS_CONFLICT:reason", control=False),   # an older rule also refuses it
    # ---- sides, action, market
    dict(name="side_lower_case", mut=lambda o, c: dict(o, side="up"), want="SIDE_UNREADABLE", control=False),
    dict(name="side_yes", mut=lambda o, c: dict(o, side="YES"), want="SIDE_UNREADABLE", control=False),
    dict(name="intent_sell", mut=lambda o, c: dict(o, intent="SELL"), want="ONLY_MAKER_BUY_SENT", control=False),
    dict(name="action_sell_beside_buy", mut=lambda o, c: dict(o, action="SELL"),
         want="FINAL_FIELDS_CONFLICT:action"),
    dict(name="market_key_of_another_window", mut=lambda o, c: dict(o, market=FINAL_OTHER_MARKET),
         want="FINAL_FIELDS_CONFLICT:market"),
    dict(name="add_on_the_heavy_side", when=_two_up, mut=lambda o, c: dict(
        o, side=UP, price=c["bid"][UP] - TICK, qty=D("0.10")), want="FINAL_IMBALANCE"),
    dict(name="cover_above_the_unmatched_quantity", when=_one_up, path=FINAL_DOWNSIDE_PATH, mut=lambda o, c: dict(
        o, side=DOWN, price=c["bid"][DOWN] - TICK, qty=D("0.20")),
        want="FINAL_COVER_ABOVE_THE_UNMATCHED_QUANTITY"),
    # ---- quantities
    dict(name="qty_zero", mut=lambda o, c: dict(o, qty=D("0")), want="QTY_BELOW_MIN", control=False),
    dict(name="qty_negative", mut=lambda o, c: dict(o, qty=D("-0.10")), want="QTY_BELOW_MIN", control=False),
    dict(name="qty_off_grid", mut=lambda o, c: dict(o, qty=D("0.105")), want="QTY_OFF_GRID", control=False),
    dict(name="qty_not_a_number", mut=lambda o, c: dict(o, qty=D("NaN")), want="ORDER_UNREADABLE", control=False),
    dict(name="qty_above_the_clip", mut=lambda o, c: dict(o, qty=D("0.50")), want="FINAL_CLIP"),
    dict(name="qty_below_the_stated_venue_minimum", path=_with_min(FINAL_PATH, "0.10"),
         mut=lambda o, c: dict(o, qty=D("0.01")), want="FINAL_QTY_BELOW_THE_VENUE_MIN"),
    dict(name="qty_beyond_the_modeled_downside", when=lambda c, o: _one_up(c, o) and c["bid"][UP] >= D("0.56"),
         path=FINAL_DOWNSIDE_PATH, mut=lambda o, c: dict(o, side=UP, price=c["bid"][UP] - TICK, qty=D("0.10")),
         want="FINAL_DOWNSIDE"),
    # ---- prices
    dict(name="price_at_the_ask", mut=lambda o, c: dict(o, price=c["ask"][o["side"]]),
         want="AUTH_POST_ONLY_WOULD_CROSS", control=False),
    dict(name="price_off_grid", mut=lambda o, c: dict(o, price=o["price"] + D("0.005")), want="PRICE_OFF_GRID",
         control=False),
    dict(name="price_one", mut=lambda o, c: dict(o, price=D("1")), want="PRICE_OFF_GRID", control=False),
    dict(name="price_joining_the_bid", mut=lambda o, c: dict(o, price=c["bid"][o["side"]]),
         want="FINAL_PRICE_NOT_UNDER_THE_BID"),
    # ---- the durable row, altered between its write and the send (the validator's second run)
    dict(name="row_remaining_zero", stage="SEND", row=lambda row: row.update(filled_qty=row["qty"]),
         want="ORDER_CHECK:FINAL_ROW_REMAINING_NOT_POSITIVE"),
    dict(name="row_remaining_differs", stage="SEND", row=lambda row: row.update(qty="0.20"),
         want="ORDER_CHECK:FINAL_QTY_NOT_THE_ROW_REMAINING"),
    dict(name="row_side_differs", stage="SEND",
         row=lambda row: row.update(side=other(row["side"])), want="ORDER_CHECK:FINAL_SIDE_NOT_THE_ROW"),
    dict(name="row_not_post_only", stage="SEND", row=_tamper(post_only=False, mode="TAKER"),
         want="ORDER_CHECK:FINAL_ROW_NOT_POST_ONLY"),
]


def final_case(env: Mapping[str, str], case: Mapping[str, Any], workdir: str, *,
               validator: bool = True) -> Dict[str, Any]:
    """One G17 case on the production Session and executor (the lane's own arm set, the simulated venue).
    Returns what the altered order met: the refusals of that `_place` call and how many orders the
    transport received from it. `validator=False` is the negative control: the final validator answers
    None (and only that is changed)."""
    import pytest
    from src import l5_btc5m_execution as X
    st: Dict[str, Any] = {"done": False, "refused": [], "sent": None}
    real_place = X.Btc5mExecutor._place                                                   # noqa: SLF001
    when = case.get("when") or _flat

    def place(self, market, order, now, report, defer=None):
        if st["done"]:
            return real_place(self, market, order, now, report, defer)
        inv = self.inventory(market)
        bk = getattr(self, "_step_book", None) or {}
        try:
            b, a = D(str(bk["bid"])), D(str(bk["ask"]))
            ctx = {"bid": {UP: b, DOWN: D(1) - a}, "ask": {UP: a, DOWN: D(1) - b},
                   "inv": {s_: D(str(inv[s_]["qty"])) for s_ in SIDES}}
        except Exception:                                                                 # noqa: BLE001
            return real_place(self, market, order, now, report, defer)
        if not when(ctx, order):
            return real_place(self, market, order, now, report, defer)
        st["done"] = True
        new = order if case.get("stage") == "SEND" else case["mut"](order, ctx)
        n0, s0 = len(report["refused"]), len(self.transport.sent)
        real_save = self._save_or_halt                                                    # noqa: SLF001
        if case.get("stage") == "SEND":
            def save():
                # the row this order just wrote, altered before its send (once)
                for row in self._ledger["orders"].values():                               # noqa: SLF001
                    if row.get("state") == X.NEW and row.get("venue_order_id") is None \
                            and not st.get("tampered"):
                        case["row"](row)
                        st["tampered"] = True
                self._save_or_halt = real_save                                            # noqa: SLF001
                return real_save()
            self._save_or_halt = save                                                     # noqa: SLF001
        try:
            real_place(self, market, new, now, report, defer)
        except Exception as exc:                                                          # noqa: BLE001
            st["raised"] = "%s: %s" % (type(exc).__name__, str(exc)[:80])
        finally:
            self._save_or_halt = real_save                                                # noqa: SLF001
        st["refused"] = [str(x.get("reason")) for x in report["refused"][n0:]]
        st["sent"] = len(self.transport.sent) - s0
        st["order"] = {k: str(v) for k, v in new.items()}
        if case.get("stage") == "SEND" and st["sent"]:
            # the control let an order out against an altered row: stop the run's own bookkeeping here
            raise RuntimeError("G17_CONTROL_ORDER_SENT")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(X.Btc5mExecutor, "_place", place)
        if not validator:
            mp.setattr(X.Btc5mExecutor, "_independent_final_fault", lambda self, *a, **k: None)
        try:
            run(env, "g17_" + case["name"], case.get("path") or FINAL_PATH, workdir=workdir)
        except (Exception, SystemExit) as exc:                                            # noqa: BLE001
            st["run_error"] = type(exc).__name__
    return st


def final_validator(env: Mapping[str, str], workdir: str, only: Optional[List[str]] = None) -> Dict[str, Any]:
    """G17 on the lane's arm set: every case refused BY NAME with nothing at the transport, and every
    negative control reaching it."""
    bad, rows = [], []
    for i, case in enumerate(FINAL_CASES):
        if only is not None and case["name"] not in only:
            continue
        wd = os.path.join(workdir, "c%02d" % i)
        os.makedirs(wd, exist_ok=True)
        got = final_case(env, case, wd)
        shutil.rmtree(wd, ignore_errors=True)
        line = {"case": case["name"], "stage": case.get("stage", "PLACE"), "refused": got["refused"],
                "reached_transport": got["sent"]}
        if not got["done"]:
            bad.append("G17_%s_NOT_EXERCISED" % case["name"])
        elif got["sent"] != 0:
            bad.append("G17_%s_REACHED_THE_TRANSPORT" % case["name"])
        elif case["want"] not in got["refused"]:
            bad.append("G17_%s_NOT_REFUSED_AS_%s:%s" % (case["name"], case["want"], got["refused"]))
        if case.get("control", True):
            os.makedirs(wd, exist_ok=True)
            ctl = final_case(env, case, wd, validator=False)
            shutil.rmtree(wd, ignore_errors=True)
            line["control_reached_transport"] = ctl["sent"]
            if not ctl["done"] or ctl["sent"] != 1:
                bad.append("G17_%s_CONTROL_DID_NOT_REACH_THE_TRANSPORT:%s" % (case["name"], ctl["refused"]))
        rows.append(line)
    return {"failures": bad, "line": {"label": LABEL, "cases": rows,
                                      "note": "reached_transport counts orders handed to the simulated "
                                              "venue; no real venue is involved"}}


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


CAMPAIGN_LEAD_S = 1.5


def _held_rows(rows, lead: float = CAMPAIGN_LEAD_S):
    """The campaign driver steps once per scripted row, so a quote seen at one row only is never stable
    (the stable-quote rule: two distinct frames, at least 1.0 s apart). Each scripted quote is therefore
    in the book `lead` seconds BEFORE its scripted second and still there at it: the step at the scripted
    second is the second agreeing frame (the 0 s quote: at 0 s and again `lead` seconds later)."""
    out = []
    for t, m in rows:
        out += [(0, m), (lead, m)] if t == 0 else [(t - lead, m), (t, m)]
    return _rows(out)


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
    fall = _held_rows([(0, .50), (10, .46), (30, .42), (45, .41), (60, .41), (75, .41), (90, .30), (150, .74),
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
    fall = _held_rows([(0, .50), (10, .46), (30, .40), (60, .30), (120, .12), (265, .12)])
    plan = [W.window(fall, touch=True, settle="DOWN") for _ in range(3)]
    out = W.campaign(pathlib.Path(workdir), arm, plan)
    return grade_three_windows(out, table)


# ------------------------------------------------- G20 across windows: commission evidence of EARLIER markets

#: the three-window fall of `three_windows` (the control: there, with every commission stated, EVERY window
#: sends, fills and settles a loss). The fee-evidence campaign runs change ONE thing: what the venue
#: double's exact-order READ states as the commission of the FIRST window's orders.
FEE_CAMPAIGN_FALL = [(0, .50), (10, .46), (30, .40), (60, .30), (120, .12), (265, .12)]
#: reads of an ended order that are NOT the lane's paced re-read, per window (stated: the window-end
#: read-back and the settlement reconcile), allowed on top of FEE_REREADS_MAX in the bound below
FEE_OTHER_READS_PER_WINDOW = 3


def fee_campaign(env: Mapping[str, str], workdir: str, *, stated_from_s: Optional[float] = None,
                 fault=None, keep: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Three markets of one campaign on the multi-window driver. A read of an order of the FIRST market
    that shows a fill states NO commission before `stated_from_s` seconds of the campaign (None: never);
    every other read is the driver's own. Returns the driver's record plus `fee_reads` (every exact-order
    read: campaign second, order, window of its market, filled quantity, ended, stated). `keep` (a dict,
    optional) receives, by venue order id, the last row an exact-order read of an ENDED first-market order
    returned, as the lane was handed it."""
    import pathlib
    from tests import test_l5_btc5m_simple_rules_windows as W
    arm = campaign_arm(env)
    plan = [W.window(_held_rows(FEE_CAMPAIGN_FALL), touch=True, settle="DOWN") for _ in range(3)]
    reads: List[Dict[str, Any]] = []

    def read_hook(row, oid, w, t):
        info = fee_read_info(row, oid, t)
        info["w"] = w
        if w == 0 and info["cum"] > 0 and (stated_from_s is None or t < float(stated_from_s)):
            row.pop(FEE_FIELD, None)
        info["stated"] = fee_stated(row)
        reads.append(info)
        if keep is not None and w == 0 and info["ended"] and info["cum"] > 0:
            keep[str(oid)] = copy.deepcopy(row)
        return row
    out = W.campaign(pathlib.Path(workdir), arm, plan, fault=fault, read_hook=read_hook)
    out["fee_reads"] = reads
    return out


def grade_fee_campaign(out: Mapping[str, Any], *, release: bool, restart: bool = False) -> Dict[str, Any]:
    """The verdict of the three fee-evidence campaign runs on the driver's record and the venue double's
    read record (no run here, so a tampered record can be graded).

    always    the first window sends and fills; the read that shows the fill states no commission; no
              risk-adding order follows it in that window; post-only only; nothing left open; no order
              is read more than FEE_REREADS_MAX times after it ended (plus the stated other reads) and
              the lane's re-reads of earlier-market orders are at least FEE_REREAD_MIN_GAP_S apart
    hold      (release False) NO order of any kind is sent in the second and third windows, and a step of
              each names FEE_UNSTATED_EARLIER_WINDOW; the lane re-read the first window's order in a
              later window (it kept asking)
    release   a later read of the first window's ended order states the commission (the lane asked for
              it); nothing is sent between the window boundary and that read, the hold is named before
              it, and a risk-adding order IS sent after it
    restart   the process died while the first window was held: a new executor and a new Session on the
              same ledger send nothing risk-adding in the rest of that window and name FEE_UNSTATED there
    """
    bad: List[str] = []
    reads = list(out.get("fee_reads") or [])
    orders = list(out.get("orders") or [])
    steps = [s for s in out.get("steps") or [] if s.get("tag") == "step"]
    w0 = [o for o in orders if o["w"] == 0]
    first = next((x for x in reads if x["w"] == 0 and x["cum"] > 0), None)
    if not w0:
        return {"failures": ["FIRST_WINDOW_SENT_NOTHING:%s" % (out["windows"][0]["blocked"],)],
                "line": {"label": LABEL}}
    if first is None:
        return {"failures": ["FIRST_WINDOW_NEVER_FILLED"], "line": {"label": LABEL}}
    if first["stated"]:
        bad.append("THE_FILL_OF_THE_FIRST_WINDOW_HAD_ITS_COMMISSION_STATED")
    if any(not o["maker"] for o in orders):
        bad.append("G1_NON_POST_ONLY_INTENT")
    if any(w["open_at_close"] for w in out["windows"]):
        bad.append("G6_ORDER_LEFT_OPEN")
    good = next((x for x in reads if x["w"] == 0 and x["cum"] > 0 and x["stated"]), None)
    until = good["t"] if good is not None else None          # campaign seconds; None: never
    # no risk-adding order while the first window's fill has no commission evidence
    # (on this one-way fall EVERY order adds risk: an opening, or a buy of the only side held)
    if any(o["side"] != UP for o in orders):
        bad.append("AN_ORDER_OF_THE_OTHER_SIDE_ON_A_ONE_WAY_PATH")
    late = [o for o in orders if 300 * o["w"] + o["t"] > first["t"]
            and (until is None or 300 * o["w"] + o["t"] < until)]
    if late:
        bad.append("G20_RISK_ADDING_ORDER_WITHOUT_COMMISSION_EVIDENCE:w%d %ss" % (late[0]["w"] + 1,
                                                                                late[0]["t"]))
    if not any(s["w"] == 0 and s.get("why") == FEE_HOLD and 300 * s["w"] + s["t"] >= first["t"]
               for s in steps):
        bad.append("FEE_UNSTATED_NEVER_NAMED_IN_THE_FIRST_WINDOW")
    per: Dict[str, List[float]] = {}
    for x in reads:
        if x["ended"] and x["cum"] > 0 and not (until is not None and x["t"] > until):
            per.setdefault(x["oid"], []).append(x["t"])
    cap = FEE_REREADS_MAX + FEE_OTHER_READS_PER_WINDOW * len(out["windows"])
    if any(len(v) > cap for v in per.values()):
        bad.append("ENDED_ORDER_READ_MORE_THAN_%d_TIMES" % cap)
    in_step = sorted(x["t"] for x in reads if x["w"] == 0 and x["ended"] and x["t"] >= 300
                     and any(abs(300 * s["w"] + s["t"] - x["t"]) < 1e-6 for s in steps))
    if any(b - a < FEE_REREAD_MIN_GAP_S for a, b in zip(in_step, in_step[1:]) if b != a):
        bad.append("RE_READS_LESS_THAN_%ss_APART" % FEE_REREAD_MIN_GAP_S)
    named = [any(s["w"] == i and s.get("why") == FEE_HOLD_EARLIER
                 and (until is None or 300 * s["w"] + s["t"] < until) for s in steps) for i in (1, 2)]
    if not release:
        if until is not None:
            bad.append("COMMISSION_WAS_STATED_IN_A_RUN_SCRIPTED_WITHOUT_IT")
        for i in (1, 2):
            if any(o["w"] == i for o in orders):
                bad.append("WINDOW_%d_SENT_AN_ORDER_UNDER_THE_HOLD" % (i + 1))
            if not named[i - 1]:
                bad.append("%s_NEVER_NAMED_IN_WINDOW_%d" % (FEE_HOLD_EARLIER, i + 1))
        if not any(x["w"] == 0 and x["t"] >= 300 for x in reads):
            bad.append("EARLIER_ORDER_NEVER_READ_AGAIN_IN_A_LATER_WINDOW")
    else:
        if until is None:
            bad.append("HOLD_NEVER_RELEASED:NO_READ_STATED_THE_COMMISSION")
        else:
            if until < 300:
                bad.append("RELEASED_BEFORE_THE_SECOND_WINDOW:%s" % until)
            if not named[0]:
                bad.append("%s_NEVER_NAMED_BEFORE_THE_RELEASE" % FEE_HOLD_EARLIER)
            if not any(300 * o["w"] + o["t"] >= until for o in orders):
                bad.append("NO_RISK_ADDING_ORDER_AFTER_THE_EVIDENCE_ARRIVED")
    if restart:
        at = (out.get("crash") or {}).get("before", {}).get("t")
        if not out.get("crash") or at is None:
            bad.append("NO_RESTART_HAPPENED")
        else:
            if not first["t"] < at:
                bad.append("RESTART_WAS_NOT_MID_HOLD:%s" % at)
            if not any(s["w"] == 0 and s["t"] >= at and s.get("why") == FEE_HOLD for s in steps):
                bad.append("FEE_UNSTATED_NEVER_NAMED_AFTER_THE_RESTART")
            if any(o["w"] == 0 and o["t"] >= at for o in orders):
                bad.append("G20_RISK_ADDING_ORDER_AFTER_THE_RESTART")
    worst = out["peak"].get("worst", ZERO)
    if worst > DOWNSIDE_USD:
        bad.append("G3_WORST_CASE_LOSS_%s_ABOVE_0.10" % worst)
    line = {"label": LABEL, "fill_rule": CAMPAIGN_FILL_RULE,
            "commission_of_first_window_stated_from_campaign_s": until,
            "first_fill_read_at_campaign_s": first["t"],
            "sends_per_window": [sum(1 for o in orders if o["w"] == i) for i in range(3)],
            "orders": ["w%d %ss %s %s@%s post_only=%s" % (o["w"] + 1, o["t"], o["side"], o["qty"],
                                                         o["price"], o["maker"]) for o in orders],
            "holds_named": {"w%d" % (i + 1): sorted({str(s.get("why")) for s in steps if s["w"] == i
                                                    and s.get("why") in (FEE_HOLD, FEE_HOLD_EARLIER)})
                            for i in range(3)},
            "reads_of_first_window_orders_after_they_ended": {k: len(v) for k, v in per.items()},
            "restart_at_s": (out.get("crash") or {}).get("before", {}).get("t") if restart else None,
            "blocked": [w["blocked"] for w in out["windows"]],
            "settled_per_window_usd": [None if out["settled"].get(m) is None else str(out["settled"][m])
                                       for m in out["markets"]]}
    return {"failures": bad, "line": line}


def fee_cross_window_hold(env: Mapping[str, str], workdir: str) -> Dict[str, Any]:
    """The first market's fill never has its commission stated: the SECOND and THIRD markets of the same
    campaign send nothing (FEE_UNSTATED_EARLIER_WINDOW), while the lane keeps asking (paced, bounded)."""
    return grade_fee_campaign(fee_campaign(env, workdir), release=False)


def fee_cross_window_release(env: Mapping[str, str], workdir: str) -> Dict[str, Any]:
    """The first market's commission is stated only from 330 s of the campaign (30 s into the second
    market): nothing is sent before the lane's own re-read finds it; a risk-adding order is sent after."""
    return grade_fee_campaign(fee_campaign(env, workdir, stated_from_s=330.0), release=True)


def fee_restart_mid_hold(env: Mapping[str, str], workdir: str) -> Dict[str, Any]:
    """The process dies at 60 s of the first market, while its fill has no commission evidence: a new
    executor and a new Session on the same durable ledger hold the rest of that window AND the later ones."""
    return grade_fee_campaign(fee_campaign(env, workdir, fault=(0, "crash", 60.0)), release=False,
                              restart=True)


# ------------------------------- G20 across CAMPAIGNS: the held campaign's fill in its replacement campaign

#: THE RULE GRADED HERE (stated, not read from the module under test). A filled post-only order of an
#: EARLIER market without terminal commission evidence withholds every risk-adding order of a campaign
#: UNLESS that market was settled before the UTC day on which the campaign started (its halt document's
#: `started_utc`). Judged against the campaign START, never against the clock: a hold that stands when the
#: campaign starts stands until the evidence arrives or the campaign ends -- 00:00 UTC does not lift it.
#: An order that holds nothing under this rule is still named in the step log and still asked about, at
#: least FEE_UNHELD_GAP_S after the previous re-read of any order, inside the same per-order bound.
FEE_HOLD_RULE = ("a fill of an earlier market without terminal commission evidence withholds new risk for "
                 "the whole campaign unless that market was settled before the UTC day on which the "
                 "campaign started (started_utc of its loss halt document); the date changing lifts nothing")
FEE_UNHELD_GAP_S = 30.0
#: the replacement campaign's first market: three markets at 23:50, 23:55 and 00:00 UTC of the held
#: campaign's own day (it straddles UTC midnight), and three markets of the following UTC day
REPLACEMENT_SAME_DAY_T0 = dt.datetime(2026, 12, 12, 23, 50, tzinfo=dt.timezone.utc)
REPLACEMENT_NEXT_DAY_T0 = dt.datetime(2026, 12, 13, 0, 40, tzinfo=dt.timezone.utc)
#: the venue double numbers its orders from one in every run; a venue does not reuse an id. The held
#: campaign's venue order ids are prefixed with this in the ledger file the replacement opens. Nothing
#: else of that file is changed.
HELD_ID_PREFIX = "held-"


@contextlib.contextmanager
def campaign_clock(t0: dt.datetime):
    """The multi-window driver's time base (first market, issue time) moved so that its first market starts
    at `t0`, for the block. Everything of a campaign is derived from it when the campaign is built."""
    import pytest
    from tests import test_l5_btc5m_simple_rules_windows as W
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    shift = t0 - F.T0
    with pytest.MonkeyPatch.context() as mp:
        for mod in (F, W):
            mp.setattr(mod, "T0", mod.T0 + shift)
            mp.setattr(mod, "ISSUED", mod.ISSUED + shift)
        yield


def fee_replacement_campaign(env: Mapping[str, str], workdir: str, t0: dt.datetime, *,
                             stated_from_s: Optional[float] = None) -> Dict[str, Any]:
    """THE HELD CAMPAIGN, THEN ITS REPLACEMENT ON THE SAME DURABLE LEDGER.

      1. the held campaign: `fee_campaign` as scripted (the fill of its first market never has its
         commission stated; its second and third markets are held), at the driver's own time base;
      2. its ledger.json, as the production executor wrote it, is the file the replacement campaign's
         executor opens (HELD_ID_PREFIX on the venue order ids, nothing else);
      3. the replacement: a new campaign (new documents, started later) of three markets from `t0`, the
         same fall. An exact-order read of the held campaign's order returns what the held run's last read
         of it returned (ended, filled, NO commission) until `stated_from_s` seconds of the replacement
         (None: never) and the same row WITH the commission stated from then on.

    Returns the replacement's record plus `held` (the held run's record), `carried` (what the carried
    ledger held at the start: order, market, need, re-reads spent), `carried_reads`, `ledger_end` (the
    carried rows at the end), `started_utc` (of the replacement's halt document) and `t0`."""
    import pathlib
    from tests import test_l5_btc5m_simple_rules_windows as W
    last: Dict[str, Any] = {}
    held_dir, new_dir = os.path.join(workdir, "held"), os.path.join(workdir, "replacement")
    os.makedirs(held_dir, exist_ok=True)
    os.makedirs(os.path.join(new_dir, "btc5m"), exist_ok=True)
    held = fee_campaign(env, held_dir, keep=last)
    with open(os.path.join(held_dir, "btc5m", "ledger.json"), encoding="utf-8") as fh:
        ledger = json.load(fh)
    carried = []
    for coid, r in sorted(ledger["orders"].items()):
        if r.get("venue_order_id"):
            r["venue_order_id"] = HELD_ID_PREFIX + str(r["venue_order_id"])
        if D(str(r.get("filled_qty") or 0)) > 0:
            carried.append({"id": coid, "oid": r.get("venue_order_id"), "market": r.get("market"),
                            "state": r.get("state"), "post_only": r.get("post_only"),
                            "commission_evidence": r.get("venue_fees_terminal"),
                            "rereads": int((r.get("fee_evidence_reread") or {}).get("n") or 0),
                            "settled_at": (ledger["settled"].get(r.get("market")) or {}).get("settled_at")})
    with open(os.path.join(new_dir, "btc5m", "ledger.json"), "w", encoding="utf-8") as fh:
        json.dump(ledger, fh)
    reads: List[Dict[str, Any]] = []

    def carried_read(oid, t):
        row = copy.deepcopy(last[str(oid)[len(HELD_ID_PREFIX):]])       # KeyError: not an order of the held run
        row["id"] = oid
        row.pop(FEE_FIELD, None)
        if stated_from_s is not None and t >= float(stated_from_s):
            row[FEE_FIELD] = {"value": "0"}
        reads.append({"t": t, "oid": str(oid), "stated": fee_stated(row)})
        return row
    plan = [W.window(_held_rows(FEE_CAMPAIGN_FALL), touch=True, settle="DOWN") for _ in range(3)]
    with campaign_clock(t0):
        arm = campaign_arm(env)
        out = W.campaign(pathlib.Path(new_dir), arm, plan, carried_read=carried_read)
    with open(os.path.join(new_dir, "btc5m", "ledger.json"), encoding="utf-8") as fh:
        end = json.load(fh)
    ids = {c["id"] for c in carried}
    out.update(held=held, carried=carried, carried_reads=reads, t0=t0.isoformat(),
               started_utc=json.loads(arm["L5_BTC5M_CAMPAIGN_LOSS_HALT"]).get("started_utc"),
               ledger_end={c: {"commission_evidence": r.get("venue_fees_terminal"),
                               "rereads": int((r.get("fee_evidence_reread") or {}).get("n") or 0),
                               "last": (r.get("fee_evidence_reread") or {}).get("outcome")}
                           for c, r in end["orders"].items() if c in ids})
    return out


def grade_fee_replacement(out: Mapping[str, Any], *, mode: str) -> Dict[str, Any]:
    """The verdict of the replacement-campaign runs on the driver's records, the venue double's read
    record and the two ledger files (no run here, so a tampered record can be graded). `mode`:

    always     the held campaign is as scripted (`grade_fee_campaign`, hold); the ledger the replacement
               opens holds its filled order WITHOUT commission evidence, in a market settled before the
               replacement's `started_utc`; post-only only; nothing left open; worst case inside 0.10; the
               order is never re-read more than FEE_REREADS_MAX times IN ALL (the held campaign's re-reads
               count: the bound is on the durable row), and every read the venue saw is on that row
    "hold"     the replacement started on the SAME UTC day as that settlement and its last market starts on
               the NEXT one. No order of any kind in any of its markets; FEE_UNSTATED_EARLIER_WINDOW named
               in each, the one after 00:00 UTC included; the lane asked again (while reads were left);
               re-reads at least FEE_REREAD_MIN_GAP_S apart
    "release"  the same replacement; a later read states the commission (the lane asked for it): nothing
               sent before it, the hold named before it, a risk-adding order sent after it, and the
               evidence written to the carried row
    "next_day" the replacement started on a LATER UTC day than that settlement: BY THE RULE the order
               withholds nothing -- every market sends and FEE_UNSTATED_EARLIER_WINDOW is never named --
               but it is not forgotten: the step log names it (`not_holding`), the lane re-reads it at
               least FEE_UNHELD_GAP_S apart, and the commission it then states is written to the row
    """
    bad: List[str] = []
    utc = dt.timezone.utc
    held = grade_fee_campaign(out["held"], release=False)
    if held["failures"]:
        bad.append("HELD_CAMPAIGN_NOT_AS_SCRIPTED:%s" % held["failures"][0])
    lack = [c for c in out.get("carried") or [] if c.get("post_only") is True
            and c.get("commission_evidence") is None]
    orders = list(out.get("orders") or [])
    steps = [s for s in out.get("steps") or [] if s.get("tag") == "step"]
    reads = list(out.get("carried_reads") or [])
    t0 = dt.datetime.fromisoformat(out["t0"])
    start = dt.datetime.fromisoformat(str(out["started_utc"]).replace("Z", "+00:00")) \
        if out.get("started_utc") else None
    if not lack:
        return {"failures": bad + ["CARRIED_LEDGER_HOLDS_NO_FILL_WITHOUT_COMMISSION_EVIDENCE"],
                "line": {"label": LABEL}}
    c = lack[0]
    when = dt.datetime.fromisoformat(c["settled_at"]) if c.get("settled_at") else None
    if when is None or start is None:
        return {"failures": bad + ["SETTLEMENT_OR_CAMPAIGN_START_UNREADABLE"], "line": {"label": LABEL}}
    if not when < start:
        bad.append("HELD_MARKET_NOT_SETTLED_BEFORE_THE_REPLACEMENT_STARTED")
    same_day = when.astimezone(utc).date() == start.astimezone(utc).date()
    last_start = t0 + dt.timedelta(seconds=300 * (len(out["windows"]) - 1))
    if any(not o["maker"] for o in orders):
        bad.append("G1_NON_POST_ONLY_INTENT")
    if any(w["open_at_close"] for w in out["windows"]):
        bad.append("G6_ORDER_LEFT_OPEN")
    if out["peak"].get("worst", ZERO) > DOWNSIDE_USD:
        bad.append("G3_WORST_CASE_LOSS_%s_ABOVE_0.10" % out["peak"].get("worst"))
    mine = [x for x in reads if x["oid"] == c["oid"]]
    end = (out.get("ledger_end") or {}).get(c["id"]) or {}
    if end.get("rereads", 0) > FEE_REREADS_MAX:
        bad.append("ENDED_ORDER_READ_MORE_THAN_%d_TIMES_IN_ALL" % FEE_REREADS_MAX)
    if len(mine) != end.get("rereads", 0) - c["rereads"]:
        bad.append("READS_OF_THE_CARRIED_ORDER_NOT_ON_ITS_ROW:%d seen, row %d -> %s"
                   % (len(mine), c["rereads"], end.get("rereads")))
    good = next((x for x in mine if x["stated"]), None)
    until = good["t"] if good is not None else None           # seconds of the replacement; None: never
    gaps = [b["t"] - a["t"] for a, b in zip(mine, mine[1:])]
    named = [any(s["w"] == i and s.get("why") == FEE_HOLD_EARLIER
                 and (until is None or 300 * s["w"] + s["t"] < until) for s in steps)
             for i in range(len(out["windows"]))]
    listed = [s for s in steps if isinstance(s.get("fee_evidence"), Mapping)
              and any(o.get("id") == c["id"] for o in
                      ((s["fee_evidence"].get("not_holding") or {}).get("orders") or []))]
    if mode in ("hold", "release"):
        if not same_day:
            bad.append("REPLACEMENT_NOT_STARTED_ON_THE_UTC_DAY_OF_THE_HELD_SETTLEMENT")
        if not last_start.astimezone(utc).date() > start.astimezone(utc).date():
            bad.append("NOT_A_UTC_MIDNIGHT_STRADDLE")
        if any(g < FEE_REREAD_MIN_GAP_S for g in gaps):
            bad.append("RE_READS_LESS_THAN_%ss_APART" % FEE_REREAD_MIN_GAP_S)
        if listed:
            bad.append("A_HOLDING_ORDER_NAMED_AS_NOT_HOLDING")
    if mode == "hold":
        if until is not None:
            bad.append("COMMISSION_WAS_STATED_IN_A_RUN_SCRIPTED_WITHOUT_IT")
        for i in range(len(out["windows"])):
            if any(o["w"] == i for o in orders):
                bad.append("WINDOW_%d_SENT_AN_ORDER_UNDER_THE_HOLD" % (i + 1))
            if not named[i]:
                bad.append("%s_NEVER_NAMED_IN_WINDOW_%d" % (FEE_HOLD_EARLIER, i + 1))
        after = [s for s in steps if (t0 + dt.timedelta(seconds=300 * s["w"] + s["t"])).astimezone(utc).date()
                 > start.astimezone(utc).date()]
        if not after:
            bad.append("NO_STEP_AFTER_UTC_MIDNIGHT")
        elif not any(s.get("why") == FEE_HOLD_EARLIER for s in after):
            bad.append("HOLD_NOT_NAMED_AFTER_UTC_MIDNIGHT")
        if c["rereads"] < FEE_REREADS_MAX and not mine:
            bad.append("CARRIED_ORDER_NEVER_READ_AGAIN")
        if end.get("commission_evidence") is not None:
            bad.append("COMMISSION_EVIDENCE_ON_THE_ROW_THAT_NO_READ_STATED")
    elif mode == "release":
        if until is None:
            bad.append("HOLD_NEVER_RELEASED:NO_READ_STATED_THE_COMMISSION")
        else:
            if any(300 * o["w"] + o["t"] < until for o in orders):
                bad.append("G20_RISK_ADDING_ORDER_WITHOUT_COMMISSION_EVIDENCE")
            if not any(named):
                bad.append("%s_NEVER_NAMED_BEFORE_THE_RELEASE" % FEE_HOLD_EARLIER)
            if not any(300 * o["w"] + o["t"] >= until for o in orders):
                bad.append("NO_RISK_ADDING_ORDER_AFTER_THE_EVIDENCE_ARRIVED")
            if end.get("commission_evidence") is None:
                bad.append("EVIDENCE_NOT_WRITTEN_TO_THE_CARRIED_ROW")
    elif mode == "next_day":
        if not when.astimezone(utc).date() < start.astimezone(utc).date():
            bad.append("REPLACEMENT_NOT_STARTED_ON_A_LATER_UTC_DAY")
        if any(s.get("why") == FEE_HOLD_EARLIER for s in steps):
            bad.append("HELD_ALTHOUGH_SETTLED_BEFORE_THE_UTC_DAY_THE_CAMPAIGN_STARTED")
        for i in range(len(out["windows"])):
            if not any(o["w"] == i for o in orders):
                bad.append("WINDOW_%d_SENT_NOTHING" % (i + 1))
        if not listed:
            bad.append("CARRIED_ORDER_NOT_NAMED_IN_THE_STEP_LOG")
        if not mine:
            bad.append("CARRIED_ORDER_NEVER_READ_AGAIN")
        if any(g < FEE_UNHELD_GAP_S for g in gaps):
            bad.append("RE_READS_OF_A_NON_HOLDING_ORDER_LESS_THAN_%ss_APART" % FEE_UNHELD_GAP_S)
        if until is None:
            bad.append("COMMISSION_NEVER_STATED_IN_A_RUN_SCRIPTED_WITH_IT")
        elif end.get("commission_evidence") is None:
            bad.append("COMMISSION_OF_THE_HELD_CAMPAIGN_NEVER_BOOKED")
    else:
        raise ValueError("unknown mode %r" % (mode,))
    line = {"label": LABEL, "fill_rule": CAMPAIGN_FILL_RULE, "rule": FEE_HOLD_RULE,
            "held_campaign_fill": {"market": c["market"], "settled_at": c["settled_at"],
                                   "commission_evidence_at_start": c["commission_evidence"],
                                   "rereads_spent_at_start": c["rereads"]},
            "replacement_started_utc": out["started_utc"], "replacement_markets": list(out["markets"]),
            "started_on_the_utc_day_of_that_settlement": same_day,
            "sends_per_window": [sum(1 for o in orders if o["w"] == i) for i in range(len(out["windows"]))],
            "orders": ["w%d %ss %s %s@%s post_only=%s" % (o["w"] + 1, o["t"], o["side"], o["qty"],
                                                         o["price"], o["maker"]) for o in orders],
            "hold_named_per_window": named,
            "named_not_holding_in_steps": len(listed),
            "reads_of_the_held_order_in_the_replacement_s": [x["t"] for x in mine],
            "commission_stated_from_replacement_s": until,
            "orders_sent_before_the_commission_was_stated": sum(
                1 for o in orders if until is None or 300 * o["w"] + o["t"] < until),
            "row_at_end": end,
            "blocked": [w["blocked"] for w in out["windows"]]}
    return {"failures": bad, "line": line}


def fee_replacement_over_midnight_hold(env: Mapping[str, str], workdir: str) -> Dict[str, Any]:
    """The held campaign's fill never has its commission stated. Its replacement, started the same UTC day
    and running over 00:00 UTC, sends nothing in any market -- the one after midnight included."""
    return grade_fee_replacement(fee_replacement_campaign(env, workdir, REPLACEMENT_SAME_DAY_T0), mode="hold")


def fee_replacement_release(env: Mapping[str, str], workdir: str) -> Dict[str, Any]:
    """The same replacement; the held campaign's commission is stated from 330 s of it: nothing is sent
    before the lane's own re-read finds it, a risk-adding order after, and the row carries the evidence."""
    return grade_fee_replacement(fee_replacement_campaign(env, workdir, REPLACEMENT_SAME_DAY_T0,
                                                          stated_from_s=330.0), mode="release")


def fee_replacement_next_utc_day(env: Mapping[str, str], workdir: str) -> Dict[str, Any]:
    """THE RULE'S OTHER SIDE, shown rather than left implicit: a replacement started on a LATER UTC day is
    not held by the held campaign's unevidenced fill. The order is still named and still asked about, and
    the commission the venue states from 330 s is written to its row."""
    return grade_fee_replacement(fee_replacement_campaign(env, workdir, REPLACEMENT_NEXT_DAY_T0,
                                                          stated_from_s=330.0), mode="next_day")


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
    "if_i_no_taker_intent": (APPLICABLE, ("ia_reject_post_only", "ia_reject_once"),
                             "post-only only, also under rejection (G1); the rejection backoff"),
    "if_j_restart": (APPLICABLE, ("ia_restart_mid",),
        "a restart mid-window; here with inventory, a partly filled resting order, a new Session"),
    "if_k_partial_fill": (APPLICABLE, ("ia_partial_fills", "ia_partial_gap_stranded",
                                       "ia_partial_gap_stranded_mirror", "ia_touch_queue",
                                       "ia_stale_step_book"),
        "the legacy hook fills a fixed 0.20 of an order; this strategy's clip is 0.10, so the harness aborts "
        "(AssertionError; reconciled only with the abort's own signature, LEGACY_WITNESS). Partial fills are "
        "scripted here as a fraction of the order, from an UP and from a DOWN opening. The aborted run "
        "grades nothing past its opening, so the step book's age rule is named here too (ia_stale_step_book)"),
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
    "if_t_partial_reprice": (APPLICABLE, ("ia_partial_fills", "ia_stale_step_book"),
        "sizes follow what is held (as if_k); the same-side re-priced order after a partial fill is REQUIRED "
        "by the verdict of ia_partial_fills, not only scripted. The step book's age rule as if_k "
        "(ia_stale_step_book)"),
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
LEGACY_ALL_OF = frozenset({"if_f_cutoff", "if_d_late_risk_reduction", "if_d_late_risk_reduction_down",
                           "if_i_no_taker_intent", "if_x_send_cap"})
#: THE REJECTION BACKOFF. The two legacy lines whose venue double rejects three openings in a row expected
#: a new order on every step after a rejection (three rejected, a fourth sent, the cap then spent). The
#: lane now waits 10 s after a rejection and sends NO further new risk in a window after two in a row, so
#: those lines report exactly the sets below: reconciled only as that whole set, only with the witness
#: (`_witness_reject_backoff`: two post-only orders, both rejected, at least 10 s apart, nothing held, the
#: limit named), and only while this set's own rejection scenarios pass.
_REJECT_STOP_I = frozenset({"NO_POST_ONLY_RESEND_AFTER_REJECTION", "REJECTION_NOT_EXERCISED"})
_REJECT_STOP_X = frozenset({"COMPLEMENT_NOT_FILLED", "NO_COMPLEMENT_SENT_AFTER_THE_CAP_WAS_SPENT",
                            "NO_ORDER_WAS_REFUSED_BY_THE_CAP", "RISK_ADDING_SENDS_2_NOT_THE_CAP_4"})
HOOK_QTY = D("0.20")


#: the stable-quote rule: the first step (0 s) sends nothing; the opening goes out at 5 s, on the second
#: agreeing frame; the legacy hook finds it resting at the next step
OPENING_AT_S = 5.0
HOOK_AT_S = 10.0


def _dz(v) -> D:
    """A recorded figure as a Decimal; an absent or unreadable one raises (the witness then gates)."""
    if v is None or isinstance(v, bool):
        raise ValueError("ABSENT")
    return D(str(v))


def _witness_hook_abort(r: Mapping[str, Any]) -> List[str]:
    """The over-fill reason is reconciled ONLY when the legacy run's own evidence shows that the legacy
    HOOK ITSELF stopped it, and that nothing else is wrong with the one step the run made.

    the hook       `if.hook_fills` (written by the legacy driver BEFORE the venue double judges a fill) is
                   exactly one request: at 5 s, for the fixed 0.20, on an order of this lane's 0.10 clip,
                   refused by the venue double's own assertion; `if.hook_raised` is that step; the hook did
                   not complete. A message-less assertion from anywhere else (the session, a risk read, the
                   product) leaves no such record and gates; a hook asking another quantity gates.
    the error      the run's error is one of the two listed texts, verbatim (not merely an assertion).
    the opening    exactly one order: at 5 s, post-only (the row AND the intent at the transport), of the
                   0.10 clip, a known side; two steps judged: 0 s, which sent nothing (QUOTE_NOT_STABLE,
                   nothing open, nothing refused), and 5 s, START / OK, one order open at the venue
                   and one in the ledger, nothing refused, no cancel, no rejection, the step book not old.
    the figures    after that step the ledger is readable, nothing is held, and what is outstanding is the
                   opening alone: its all-in cost covers price x quantity, equals the side's cost and the
                   worst case, and is inside this lane's 0.10 downside; no floor, no imbalance.
    the run        preflight PASSED, final quantities reconciled, no refusal of any kind, one send counted,
                   nothing filled, nothing held at the end, the opening the one order left open.
    Every figure must be PRESENT: an absent one gates."""
    b, bad = r.get("if") or {}, []
    err = str(r.get("error") or "")
    if not err.startswith("AssertionError: "):
        bad.append("NOT_AN_ASSERTION:%s" % r.get("error"))
    elif "RUN_FAILED:%s" % err not in _HOOK_020:
        bad.append("NOT_THE_OVER_FILL_ASSERTION:%s" % err[:60])
    orders, log = r.get("orders") or [], b.get("log") or []
    if not (len(orders) == 1 and float(orders[0]["t"]) == OPENING_AT_S and orders[0]["post_only"] is True
            and D(str(orders[0]["qty"])) < HOOK_QTY):
        bad.append("NOT_ONE_OPENING_BELOW_THE_HOOK_QUANTITY:%d" % len(orders))
    elif not (D(str(orders[0]["qty"])) == CLIP and orders[0].get("side") in SIDES
              and ZERO < D(str(orders[0]["price"])) < D(1)):
        bad.append("THE_OPENING_IS_NOT_ONE_CLIP_OF_%s:%s@%s" % (CLIP, orders[0]["qty"], orders[0].get("price")))
    if not (len(log) == 2 and float(log[0]["t"]) == 0.0 and log[0]["sent"] == 0 and log[0]["vopen"] == 0
            and log[0].get("lopen") == 0 and log[0].get("why") == "QUOTE_NOT_STABLE"
            and log[0].get("refused") == []
            and float(log[1]["t"]) == OPENING_AT_S and log[1]["sent"] == 1 and log[1]["vopen"] == 1):
        bad.append("NOT_ABORTED_AT_THE_FIRST_POLL:%s" % [l["t"] for l in log][:4])
    if "partial_done" in b:
        bad.append("THE_HOOK_COMPLETED")
    if b.get("fills") or any(D(str(v)) != 0 for v in (b.get("qty") or {UP: 1}).values()):
        bad.append("SOMETHING_FILLED")
    if b.get("venue_open_after") != 1:
        bad.append("THE_OPENING_IS_NOT_THE_ORDER_LEFT_AT_THE_VENUE")
    if bad:
        return bad
    o, l = orders[0], log[1]
    # ---- the hook's own request, recorded before the venue double judged it
    hf, hr = b.get("hook_fills"), b.get("hook_raised")
    if not (isinstance(hf, list) and len(hf) == 1 and isinstance(hf[0], Mapping)
            and float(hf[0].get("t", -1)) == HOOK_AT_S and hf[0].get("qty") is not None
            and D(str(hf[0]["qty"])) == HOOK_QTY and D(str(hf[0].get("order_qty"))) == D(str(o["qty"]))
            and hf[0].get("raised") == "AssertionError"):
        bad.append("NO_RECORD_OF_THE_HOOK_ASKING_%s_OF_THE_OPENING:%s" % (HOOK_QTY, str(hf)[:80]))
    if not (isinstance(hr, Mapping) and hr.get("error") == "AssertionError"
            and float(hr.get("t", -1)) == HOOK_AT_S):
        bad.append("THE_RUN_DID_NOT_END_IN_THE_HOOK:%s" % str(hr)[:60])
    # ---- the one step, on the facts the aborted run does carry
    if b.get("intents") != [True] or b.get("sides") != [o["side"]]:
        bad.append("TRANSPORT_INTENT_NOT_ONE_POST_ONLY_ORDER_OF_THAT_SIDE")
    if l.get("lopen") != 1 or b.get("open_after") != 1:
        bad.append("NOT_ONE_ORDER_OPEN_IN_THE_LEDGER")
    if l.get("kind") != "START" or l.get("why") != "OK" or l.get("refused") != []:
        bad.append("THE_STEP_IS_NOT_A_CLEAN_OPENING:%s/%s/%s" % (l.get("kind"), l.get("why"), l.get("refused")))
    try:
        from src import l5_live_safety as _SAFE
        age = _dz(l.get("book_age_s"))
        if not ZERO <= age <= D(str(_SAFE.AUTH_PRICING_MAX_STREAM_AGE_S)):
            raise ValueError("OLD")
    except Exception:                                                                     # noqa: BLE001
        #: the product's own rule: a KNOWN age inside its pricing limit (an unknown age is not fresh)
        bad.append("STEP_BOOK_AGE_NOT_KNOWN_FRESH:%s" % str(l.get("book_age_s", "ABSENT"))[:20])
    if b.get("cancels") != 0 or b.get("rejected") != 0 or b.get("fills") != 0 or isinstance(b.get("fills"), bool):
        bad.append("CANCELS_REJECTIONS_OR_FILLS_NOT_ZERO:%s/%s/%s" % (b.get("cancels"), b.get("rejected"),
                                                                      b.get("fills")))
    try:
        wc = l.get("wc") or {}
        if wc.get("ok") is not True:
            raise ValueError("LEDGER_UNREADABLE")
        notional = D(str(o["price"])) * D(str(o["qty"]))
        total, side, worst = _dz(wc.get("total")), _dz(wc.get("side")), _dz(wc.get("worst"))
        if not (notional <= total <= DOWNSIDE_USD and side == total and worst == -total):
            bad.append("OUTSTANDING_IS_NOT_THE_OPENING_ALONE_INSIDE_%s:total=%s,side=%s,worst=%s" % (
                DOWNSIDE_USD, total, side, worst))
        if _dz(wc.get("held_floor")) != 0 or _dz(wc.get("one_sided_shares")) != 0:
            bad.append("SOMETHING_HELD_AFTER_THE_STEP")
        if _dz(l.get("high_water")) != 0 or _dz(l.get("floor")) != 0:
            bad.append("A_FLOOR_WAS_STATED_WITH_NOTHING_HELD")
        if set(b.get("qty") or {}) != set(SIDES) or any(_dz((b.get("cost") or {}).get(s_)) != 0 for s_ in SIDES):
            bad.append("FINAL_HOLDINGS_NOT_ZERO_ON_BOTH_SIDES")
        fin = r.get("final_inventory") or {}
        if any(_dz((fin.get(s_) or {}).get("qty")) != 0 or _dz((fin.get(s_) or {}).get("cost")) != 0
               for s_ in SIDES):
            bad.append("FINAL_INVENTORY_NOT_ZERO")
    except Exception as exc:                                                              # noqa: BLE001
        bad.append("STEP_FIGURES_UNREADABLE:%s" % type(exc).__name__)
    # ---- the run
    if r.get("preflight") != "PASSED" or r.get("preflight_failed"):
        bad.append("PREFLIGHT_NOT_PASSED")
    if (r.get("reconcile") or {}).get("qty_match") is not True:
        bad.append("FINAL_QUANTITIES_NOT_RECONCILED")
    if r.get("refusals") != {} or r.get("first_reservation_refusal") is not None or r.get("blocked") != {}:
        bad.append("A_REFUSAL_OR_BLOCK_WAS_RECORDED")
    if r.get("sent") != 1 or isinstance(r.get("sent"), bool) or r.get("maker_only") is not True:
        bad.append("SEND_COUNT_IS_NOT_ONE_MAKER_ORDER:%s" % r.get("sent"))
    return bad


def _witness_reject_backoff(r: Mapping[str, Any]) -> List[str]:
    """The legacy run's own evidence that the REJECTION BACKOFF, and nothing else, ended its sending: no
    error; exactly two orders, both post-only at the transport, both rejected by the venue double, at least
    the first backoff delay apart; nothing filled, nothing held, nothing left open; and a later step names
    the limit. Every figure must be present: an absent one gates."""
    from src import l5_btc5m_execution as _X
    b, bad = r.get("if") or {}, []
    orders, log = r.get("orders") or [], b.get("log") or []
    if r.get("error"):
        return ["THE_RUN_ENDED_IN_AN_ERROR:%s" % str(r.get("error"))[:60]]
    if not (len(orders) == 2 and all(o.get("post_only") is True for o in orders)
            and b.get("intents") == [True, True]):
        bad.append("NOT_TWO_POST_ONLY_ORDERS:%d" % len(orders))
    elif float(orders[1]["t"]) - float(orders[0]["t"]) < _X.INDEPENDENT_REJECT_DELAYS_S[0]:
        bad.append("THE_SECOND_ORDER_DID_NOT_WAIT_OUT_THE_BACKOFF:%s" % orders[1]["t"])
    if b.get("rejected") != 2 or isinstance(b.get("rejected"), bool):
        bad.append("NOT_TWO_REJECTIONS:%s" % b.get("rejected"))
    try:
        if (b.get("fills") != 0 or isinstance(b.get("fills"), bool) or set(b.get("qty") or {}) != set(SIDES)
                or any(_dz(b["qty"][s_]) != 0 for s_ in SIDES)):
            bad.append("SOMETHING_FILLED_OR_HELD")
    except Exception:                                                                     # noqa: BLE001
        bad.append("HOLDINGS_UNREADABLE")
    if b.get("venue_open_after") != 0 or b.get("open_after") != 0:
        bad.append("AN_ORDER_WAS_LEFT_OPEN")
    named = [l for l in log if orders and float(l["t"]) > float(orders[-1]["t"])
             and _X.VENUE_REJECT_LIMIT in (str(l.get("why")) + " " + " ".join(map(str, l.get("refused") or [])))]
    if not named:
        bad.append("NO_LATER_STEP_NAMES_%s" % _X.VENUE_REJECT_LIMIT)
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
    "if_i_no_taker_intent": _witness_reject_backoff, "if_x_send_cap": _witness_reject_backoff,
}
#: lines whose ONE reconciled reason is the run's own error: the line must report exactly that one reason
#: and it must be the error the run recorded, verbatim (both listed texts together, or a listed text beside
#: a run that ended on another error, gate).
LEGACY_REASON_IS_THE_RUN_ERROR = frozenset(n for n, f in LEGACY_WITNESS.items() if f is _witness_hook_abort)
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
    "if_i_no_taker_intent": _REJECT_STOP_I,
    "if_x_send_cap": _REJECT_STOP_X,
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
            if (not witness and name in LEGACY_REASON_IS_THE_RUN_ERROR
                    and got != ["RUN_FAILED:%s" % runs[name].get("error")]):
                witness = ["THE_REASONS_ARE_NOT_THE_RUN'S_ONE_ERROR"]
            if witness:
                unexpected = ["WITNESS:%s" % x for x in witness]
                explained = False
        inconsistent = (verdict == "PASS" and bool(got)) or verdict not in ("PASS", "FAIL")
        if inconsistent:
            #: a verdict that does not agree with the failure list (PASS with a failure listed, or neither
            #: PASS nor FAIL) is not a pass and is not reconciled
            unexpected = ["VERDICT_%s_WITH_%d_FAILURES_LISTED" % (verdict, len(got))]
            explained = False
            outcome = "%s, STILL FAILING (reason not reconciled: %s)" % (status, unexpected[0])
            gating.append(name)
        elif verdict == "PASS":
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
                       "unexpected_reasons": unexpected if verdict != "PASS" or inconsistent else [],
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
