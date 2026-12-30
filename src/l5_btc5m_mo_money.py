"""BTC5m MO MONEY (L5_BTC5M_MO_MONEY=ON only; default OFF; research-only; PAPER FIRST).

Issue #260. One deterministic proposer for the Win-Win two-sided set step,
inspired by the public fills of the international wallet studied there. It
replaces ONLY the proposal: every check after the proposer chain and every
gate in `_place` runs on its output unchanged, exactly as for the SIMPLE
RULES overlay (src/l5_btc5m_simple_rules.py), whose lot-ledger convention
it reuses. Pure: no environment read, no ledger, no clock, no I/O, no module
state. The only names this module knows are the ones handed to `propose`.

WHAT IT IS NOT. Not a copy of the wallet's private algorithm (none is
held), not a forced opening pair, not a fixed hedge ratio, not "buy every
cheap side". Each side is judged on its own at every decision. A quantity
past flat is a NEW DIRECTIONAL POSITION and has its own gate. Nothing here
predicts a fill from a touch or an acknowledgement. Every number its trace
carries is settlement arithmetic on confirmed fills and reserved orders,
never a result.

DECISIONS (reason codes; one per side per step, plus the window state):

  SKIP            nothing wanted on this side, and why
  HOLD            a resting order of this mode is kept at its price
  ENTRY           first clip on a side with nothing held on it (flat, or a
                  REVERSE that closes the gap first)
  SAME_SIDE_ADD   a staged add on the side already held: no sooner than
                  `add_min_gap_s` after that side's last fill, only when its
                  bid stands `add_confirm_c` above that fill, only with the
                  entry signal
  REDUCE_GAP      a light-side buy that completes open lots at an all-in
                  pair cost within the cover ceiling but not under 1.00: it
                  raises the worst settlement payoff, locks nothing
  LOCK_PAIR       the same, at an all-in pair cost under 1.00
  REVERSE         light-side quantity past flat: the cover part is gated by
                  the ceiling, the new-risk part by the entry signal and the
                  downside; both are recorded separately
  CANCEL          a resting order no longer wanted (outside its class, past
                  the withdraw time, or in STOP)
  REPRICE         a resting order more than `behind_ticks_max` under its own
                  side's bid for at least `rest_s` of venue-confirmed rest:
                  withdrawn; its replacement is proposed on a later step at
                  the fresh price (the executor places nothing in a step
                  that cancelled)
  STOP            the reserved worst case has reached the downside: nothing
                  new that adds risk; gap-reducing covers may still rest

ENTRY SIGNAL (section 3C of the issue; a HYPOTHESIS, configurable, never a
forecast of settlement):
  REF     a BTC settlement-index estimate `ref` = {"p_up", "age_s"} no older
          than `ref_max_age_s` gives this side a lead over the book's mid of
          at least `lead_min_c`, and the book's mid has not moved against
          the side over `confirm_window_s`
  BOOK    the side's mid has moved at least `lead_min_c` in its favour over
          `confirm_window_s` of causal history `hist`
  EITHER  REF when a fresh reference exists, else BOOK
  NONE    no signal: entries are refused (covers still run)
A side is entered only at or under `entry_max_px`. Missing history or a
missing/stale reference FAIL CLOSED: no entry, reason recorded.

COVER CEILING (section 3B): the all-in pair cost (lot unit cost incl. fee +
cover price + fee) a cover may complete a lot at.
  FIXED    `pair_ceiling` (0.73 and 0.71 are the frozen controls)
  DYNAMIC  pair_ceiling + dyn_time_relief * t/300 + dyn_inventory_relief *
           (open-lot cost / downside), capped at `pair_ceiling_max`
Lots pair cheapest-first; a matched contract is never priced against again.

RISK (both paths): with every outstanding order of ours reserved at its
worst, the lowest settlement payoff may not fall under -downside_usd, and
confirmed cost plus outstanding commitments may not exceed gross_usd. Limits
the caller hands over (`limits`, `cap_usd`) only TIGHTEN these. The
caller's `guard(legs) -> [breach names]` is asked of every wanted set (the
executor passes the lane's own hard limits and retention; the paper adapter
passes its own). An order is sized down on the 0.01 grid until everything
passes, or dropped.

Every leg records the settlement payoffs before, after its own fill alone,
and the reserved worst case with it outstanding. `propose` returns
(want, {"mo_money": trace}) in the shape the executor consumes:
[{"side","price","qty","post_only": True,"kind"}].
"""
import json
from decimal import Decimal as D, InvalidOperation

from src import l5_btc5m_simple_rules as SR
from src import l5_btc5m_winwin_seed as W

UP, DOWN, SIDES = W.UP, W.DOWN, W.SIDES
ZERO, ONE, TICK = D("0"), D("1"), D("0.01")
PRICE_MIN, PRICE_MAX = D("0.01"), D("0.99")
KEY = "mo_money"
INVALID = "INVALID"

# ---------------------------------------------------------------------------------- reason codes
SKIP, HOLD, ENTRY, SAME_SIDE_ADD, REDUCE_GAP, LOCK_PAIR, REVERSE, CANCEL, REPRICE, STOP = (
    "SKIP", "HOLD", "ENTRY", "SAME_SIDE_ADD", "REDUCE_GAP", "LOCK_PAIR", "REVERSE", "CANCEL", "REPRICE",
    "STOP")
DECISIONS = frozenset((SKIP, HOLD, ENTRY, SAME_SIDE_ADD, REDUCE_GAP, LOCK_PAIR, REVERSE, CANCEL, REPRICE,
                       STOP))
#: leg kinds (the executor records them; none is special-cased there)
K_ENTRY, K_ADD, K_REDUCE, K_LOCK, K_REVERSE = "MM_ENTRY", "MM_ADD", "MM_REDUCE", "MM_LOCK", "MM_REVERSE"
KINDS = frozenset((K_ENTRY, K_ADD, K_REDUCE, K_LOCK, K_REVERSE))
KIND_OF = {ENTRY: K_ENTRY, SAME_SIDE_ADD: K_ADD, REDUCE_GAP: K_REDUCE, LOCK_PAIR: K_LOCK, REVERSE: K_REVERSE}
#: what a leg does against what rests on its side
NEW, KEPT, REPLACEMENT = SR.NEW, SR.KEPT, SR.REPLACEMENT
#: resting verdicts (SR.assess vocabulary) and outcomes
INSIDE, OUTSIDE, WITHIN_REST, UNCONFIRMED, BOOK_STALE, CANCEL_IN_FLIGHT = (
    SR.INSIDE, SR.OUTSIDE, SR.WITHIN_REST, SR.UNCONFIRMED, SR.BOOK_STALE, SR.CANCEL_IN_FLIGHT)
WITHDRAWN = SR.WITHDRAWN
#: breach names of this module's own checks (the guard's names are the caller's)
DOWNSIDE, GROSS, PRICE_GRID, SIDE_QTY = "DOWNSIDE", "GROSS", "PRICE_GRID", "SIDE_QTY"

# ---------------------------------------------------------------------------------- configuration
ENUMS = {"stage_adds": ("ON", "OFF"), "signal": ("REF", "BOOK", "EITHER", "NONE"),
         "price_mode": ("AT_BID", "BELOW_BID"), "cover": ("FIXED", "DYNAMIC"), "reverse": ("ON", "OFF")}
DEFAULTS = {
    # timing (seconds into the five-minute window)
    "open_from_s": D("5"), "no_new_after_s": D("270"), "withdraw_after_s": D("290"),
    # entries and staged adds (section 3A)
    "entry_max_px": D("0.50"), "entry_qty": D("1"), "add_qty": D("1"), "max_side_qty": D("5"),
    "stage_adds": "ON", "add_min_gap_s": D("9"), "add_confirm_c": D("0.03"),
    # the entry signal (section 3C)
    "signal": "EITHER", "lead_min_c": D("0.03"), "confirm_window_s": D("10"), "ref_max_age_s": D("2"),
    # pricing
    "price_mode": "AT_BID",
    # the cover ceiling (section 3B)
    "cover": "FIXED", "pair_ceiling": D("0.73"), "dyn_time_relief": ZERO, "dyn_inventory_relief": ZERO,
    "pair_ceiling_max": D("0.99"), "reverse": "OFF",
    # risk, research scale (the executor's limits only tighten these)
    "downside_usd": D("150"), "gross_usd": D("200"),
    # resting orders
    "behind_ticks_max": D("1"), "rest_s": D("3"),
    "min_qty": D("0.01"),
}
BOUNDS = {
    "open_from_s": (ZERO, D("300")), "no_new_after_s": (ZERO, D("300")), "withdraw_after_s": (ZERO, D("300")),
    "entry_max_px": (PRICE_MIN, PRICE_MAX), "entry_qty": (D("0.01"), D("10000")),
    "add_qty": (D("0.01"), D("10000")), "max_side_qty": (D("0.01"), D("100000")),
    "add_min_gap_s": (ZERO, D("300")), "add_confirm_c": (ZERO, D("0.50")),
    "lead_min_c": (ZERO, D("0.50")), "confirm_window_s": (D("1"), D("300")), "ref_max_age_s": (ZERO, D("60")),
    "pair_ceiling": (D("0.02"), D("1.20")), "dyn_time_relief": (ZERO, D("0.50")),
    "dyn_inventory_relief": (ZERO, D("0.50")), "pair_ceiling_max": (D("0.02"), D("1.20")),
    "downside_usd": (D("0.01"), D("100000")), "gross_usd": (D("0.01"), D("100000")),
    "behind_ticks_max": (ZERO, D("50")), "rest_s": (ZERO, D("300")), "min_qty": (D("0.01"), D("100")),
}


def config(raw=None):
    """`raw`: a JSON object as text (or None / "" for the defaults) -> the typed configuration, or
    INVALID. Unknown keys, booleans, out-of-bound or non-finite numbers and inconsistent times are
    all INVALID. Pure: reads nothing."""
    out = dict(DEFAULTS)
    raw = "" if raw is None else str(raw).strip()
    if raw:
        try:
            doc = json.loads(raw)
        except ValueError:
            return INVALID
        if not isinstance(doc, dict):
            return INVALID
        for k, v in doc.items():
            if k not in DEFAULTS or isinstance(v, bool):
                return INVALID
            if k in ENUMS:
                if v not in ENUMS[k]:
                    return INVALID
                out[k] = v
                continue
            try:
                x = D(str(v))
            except (InvalidOperation, ValueError, TypeError):
                return INVALID
            lo, hi = BOUNDS[k]
            if not x.is_finite() or not lo <= x <= hi:
                return INVALID
            out[k] = x
    if not out["open_from_s"] <= out["no_new_after_s"] <= out["withdraw_after_s"]:
        return INVALID
    if out["pair_ceiling"] > out["pair_ceiling_max"]:
        return INVALID
    if out["entry_qty"] > out["max_side_qty"] or out["add_qty"] > out["max_side_qty"]:
        return INVALID
    if min(out["entry_qty"], out["add_qty"]) < out["min_qty"]:
        return INVALID
    return out


# ---------------------------------------------------------------------------------- arithmetic
def _other(side):
    return DOWN if side == UP else UP


def _d(x):
    return W._d(x)


def _q(x):
    return W._q(x)


def _cent(x):
    return W._cent(x)


def side_price(side, book, mode):
    """the price this mode bids on `side` from the UP-terms book, or None: at the side's bid, or one
    tick under it."""
    bid = W.bid_of(side, book)
    if bid is None:
        return None
    return _cent(bid if mode == "AT_BID" else bid - TICK)


def side_mid(side, book):
    b, a = W.bid_of(side, book), W.ask_of(side, book)
    return None if b is None or a is None else (b + a) / 2


def payoffs(qty, cost):
    return W.payoffs(qty, cost)


def reserved(qty, cost, orders):
    """per-outcome payoff with every order [(side, q, px, fee)] reserved at its worst (= the worst
    fill subset, payoffs being linear in the fill fractions)."""
    return W.reserved(qty, cost, orders)


def after_fill(qty, cost, side, q, px, fee):
    """per-outcome payoff with exactly this order filled in full."""
    p = payoffs(qty, cost)
    c = W.contrib(side, q, px, fee)
    return {o: p[o] + c[o] for o in SIDES}


def ceiling(cfg, t, lots_cost):
    """the all-in pair cost a cover may complete a lot at, at second `t` with `lots_cost` open."""
    c = cfg["pair_ceiling"]
    if cfg["cover"] == "DYNAMIC":
        c += cfg["dyn_time_relief"] * (max(ZERO, min(t, D("300"))) / D("300"))
        c += cfg["dyn_inventory_relief"] * (lots_cost / cfg["downside_usd"])
    return min(c, cfg["pair_ceiling_max"])


def signal(side, cfg, book, hist, ref, t):
    """the entry signal for `side` -> {"ok": bool, "mode", "why", ...numbers as strings}. Fails
    closed on anything missing or stale; never a settlement forecast."""
    out = {"ok": False, "mode": cfg["signal"]}
    mode = cfg["signal"]
    if mode == "NONE":
        out["why"] = "SIGNAL_OFF"
        return out
    mid = side_mid(side, book)
    if mid is None:
        out["why"] = "BOOK_UNREADABLE"
        return out
    # the mid of this side at the latest causal row at least confirm_window_s old
    then = None
    t0 = t - cfg["confirm_window_s"]
    for row in hist or ():
        try:
            rt, rb, ra = _d(row[0]), _d(row[1]), _d(row[2])
        except (TypeError, IndexError):
            out["why"] = "HISTORY_UNREADABLE"
            return out
        if rt is None or rb is None or ra is None or rt > t:
            out["why"] = "HISTORY_UNREADABLE" if rt is None or rb is None or ra is None else "HISTORY_NOT_CAUSAL"
            return out
        if rt <= t0 and (then is None or rt > then[0]):
            then = (rt, side_mid(side, {"bid": rb, "ask": ra}))
    move = None if then is None or then[1] is None else mid - then[1]
    if move is not None:
        out["move_c"] = str(move)

    def by_book():
        if move is None:
            return False, "HISTORY_SHORT"
        return (move >= cfg["lead_min_c"]), ("BOOK_LEAD" if move >= cfg["lead_min_c"] else "NO_MOMENTUM")

    def by_ref():
        if not isinstance(ref, dict):
            return None, "NO_REFERENCE"
        p, age = _d(ref.get("p_up")), _d(ref.get("age_s"))
        if p is None or age is None or not ZERO <= p <= ONE or age < ZERO:
            return None, "REFERENCE_UNREADABLE"
        if age > cfg["ref_max_age_s"]:
            return None, "REFERENCE_STALE"
        ps = p if side == UP else ONE - p
        lead = ps - mid
        out["lead_c"] = str(lead)
        if lead < cfg["lead_min_c"]:
            return False, "NO_LEAD"
        if move is None:
            return False, "HISTORY_SHORT"
        if move < ZERO:
            return False, "MOVING_AGAINST"
        return True, "REF_LEAD"

    if mode == "BOOK":
        ok, why = by_book()
    else:
        ok, why = by_ref()
        if ok is None and mode == "EITHER":
            out["ref_why"] = why
            ok, why = by_book()
        ok = bool(ok)
    out.update(ok=ok, why=why)
    return out


def _leg(side, price, qty, kind):
    return {"side": side, "price": price, "qty": qty, "post_only": True, "kind": kind}


def assess(bid, price, rested, cfg):
    """SR.assess with this module's bound and rest time."""
    d = SR._behind(bid, price)
    if d is None:
        return BOOK_STALE, None
    if d <= int(cfg["behind_ticks_max"]):
        return INSIDE, d
    if rested is None:
        return UNCONFIRMED, d
    return (WITHIN_REST if _d(rested) < cfg["rest_s"] else OUTSIDE), d


# ---------------------------------------------------------------------------------- the proposer
def propose(*, qty, cost, fills, pending, own, inflight, book, t_in_window_s, cfg, fee, cap_usd=None,
            limits=None, guard=None, rested=None, hist=None, ref=None, fill_t=None):
    """-> (want, {"mo_money": trace}).

    qty, cost       {"UP","DOWN"} filled quantity and all-in cost (venue-confirmed)
    fills           [(side, qty, cost incl. fee)] in order-row order (the lot ledger's convention)
    pending         [(side, left, price, fee)] outstanding orders that are NOT this mode's
    own             [(side, remainder, price)] this mode's resting orders (cancel not requested)
    inflight        [(side, left, price, fee)] this mode's orders whose cancel is requested, unconfirmed
    book            UP-terms {"bid","ask",...} or None
    t_in_window_s   seconds into the window
    cfg             `config(...)` result (INVALID or not a dict: nothing proposed, nothing held)
    fee             maker fee per share
    cap_usd         the caller's gross cap (None: cfg gross only); limits: {"window_loss_usd", ...}
                    (only "window_loss_usd" is read; it tightens the downside)
    guard           callable(legs) -> list of breach names (empty = ok), or None
    rested          per entry of `own`: seconds the venue has confirmed it resting, or None
    hist            [(t, up_bid, up_ask)] causal rows, each t <= t_in_window_s
    ref             {"p_up", "age_s"} or None: the BTC settlement-index estimate
    fill_t          {"UP": t, "DOWN": t} seconds of each side's last confirmed fill (None: unknown)
    """
    tr = {"on": True, "sides": {}, "legs": [], "resting": [], "why": {}}
    out = {KEY: tr}
    why = tr["why"]

    def done(want, decisions, rest=None, bid=None, look=None, flying=()):
        want = list(want)
        for w, dec in zip(want, decisions):
            was = [px for _, px, _ in (rest or {}).get(w["side"], ())]
            tr["legs"].append({"side": w["side"], "price": str(w["price"]), "qty": str(w["qty"]),
                               "kind": w["kind"], "decision": dec,
                               "action": KEPT if w["price"] in was else REPLACEMENT if was else NEW,
                               "behind_ticks": SR._behind((bid or {}).get(w["side"]), w["price"])})
        for s in SIDES:
            for q, px, age in (rest or {}).get(s, ()):
                verdict, d = (look or {}).get((s, px)) or (BOOK_STALE, None)
                hit = [w for w in want if w["side"] == s]
                tr["resting"].append({
                    "side": s, "price": str(px), "qty": str(q), "behind_ticks": d,
                    "rested_s": None if age is None else round(float(age), 3), "verdict": verdict,
                    "then": KEPT if any(w["price"] == px for w in hit) else REPRICE if hit else WITHDRAWN})
        for s, q, px, _fe in flying:
            tr["resting"].append({"side": s, "price": str(px), "qty": str(q),
                                  "behind_ticks": SR._behind((bid or {}).get(s), px), "rested_s": None,
                                  "verdict": CANCEL_IN_FLIGHT, "then": CANCEL_IN_FLIGHT})
        return want, out

    # ---- inputs
    if not isinstance(cfg, dict):
        why["ALL"] = "CONFIG_INVALID"
        return done([], [])
    t, fee = _d(t_in_window_s), _d(fee)
    try:
        qty, cost = {s: _d(qty[s]) for s in SIDES}, {s: _d(cost[s]) for s in SIDES}
    except (KeyError, TypeError):
        qty = cost = {UP: None, DOWN: None}
    if (t is None or fee is None or fee < ZERO
            or any(v is None or v < ZERO for v in list(qty.values()) + list(cost.values()))):
        why["ALL"] = "INPUT_UNREADABLE"
        return done([], [])
    tr["t"] = str(t)
    try:
        base = [(s, _d(q) or ZERO, _d(px) or ZERO, _d(fe) or ZERO) for s, q, px, fe in list(pending) + list(inflight)]
    except (TypeError, ValueError):
        why["ALL"] = "INPUT_UNREADABLE"
        return done([], [])
    flying = base[len(list(pending)):]
    ages = list(rested or ())
    ages += [None] * (len(own) - len(ages))
    try:
        rest = {s: [(_d(q), _d(px), age) for (sd, q, px), age in zip(own, ages) if sd == s] for s in SIDES}
    except (TypeError, ValueError):
        why["ALL"] = "OWN_ORDER_UNREADABLE"
        return done([], [])
    if any(q is None or px is None or q <= ZERO for s in SIDES for q, px, _ in rest[s]):
        why["ALL"] = "OWN_ORDER_UNREADABLE"
        return done([], [])
    lg = SR.lots(fills)
    heavy, held = lg["side"], lg["open"]
    net = qty[UP] - qty[DOWN]
    if (net if heavy == UP else -net if heavy == DOWN else abs(net)) != lg["unmatched"]:
        why["ALL"] = "LOTS_DO_NOT_MATCH_INVENTORY"
        return done([], [])
    lots_cost = sum((q * u for q, u in held), ZERO)
    tr.update(heavy=heavy, matched=str(lg["matched"]), unmatched=str(lg["unmatched"]), pairs=len(lg["pairs"]),
              lots=[[str(q), str(u)] for q, u in held], lots_cost=str(lots_cost))
    bid = {s: W.bid_of(s, book) for s in SIDES}
    readable = bid[UP] is not None
    look = {(s, px): assess(bid[s], px, age, cfg) for s in SIDES for _q_, px, age in rest[s]}
    fill_t = fill_t if isinstance(fill_t, dict) else {}

    # ---- risk: the module's own bounds, tightened by the caller's
    downside = cfg["downside_usd"]
    wl = _d((limits or {}).get("window_loss_usd")) if isinstance(limits, dict) else None
    if wl is not None and ZERO < wl < downside:
        downside = wl
    gross_cap = cfg["gross_usd"]
    cap = _d(cap_usd)
    if cap is not None and ZERO < cap < gross_cap:
        gross_cap = cap
    spent = cost[UP] + cost[DOWN]
    held_usd = sum((q * px + fe for _, q, px, fe in base), ZERO)
    before = payoffs(qty, cost)
    worst_now = min(reserved(qty, cost, base).values())
    tr.update(downside_usd=str(downside), gross_usd=str(gross_cap), payoff_before={o: str(before[o]) for o in SIDES},
              worst_reserved_now=str(worst_now), gross_now=str(spent + held_usd))
    last = {"breach": []}

    def fits(legs):
        add = [(w["side"], w["qty"], w["price"], w["qty"] * fee) for w in legs]
        breach = []
        if spent + held_usd + sum((q * px + fe for _, q, px, fe in add), ZERO) > gross_cap:
            breach.append(GROSS)
        if min(reserved(qty, cost, base + add).values()) < -downside:
            breach.append(DOWNSIDE)
        for w in legs:
            if qty[w["side"]] + sum((x["qty"] for x in legs if x["side"] == w["side"]), ZERO) > cfg["max_side_qty"]:
                breach.append(SIDE_QTY)
                break
        if not breach and guard is not None:
            breach.extend(str(b) for b in (guard([dict(w) for w in legs]) or ()))
        last["breach"] = breach
        return not breach

    def largest(make, hi, also=None):
        """largest quantity on the 0.01 grid in [min_qty, hi] whose set fits (bisection: every check
        only tightens as an order grows), or None."""
        mq = cfg["min_qty"]

        def ok(x):
            return fits(make(x)) and (also is None or also(x))
        if hi is None or hi < mq:
            last["breach"] = ["BELOW_MIN_QTY"]
            return None
        if ok(hi):
            return hi
        breach = list(last["breach"])
        if not ok(mq):
            return None
        a, b = int(mq / TICK), int(hi / TICK)
        while b - a > 1:
            m = (a + b) // 2
            if ok(m * TICK):
                a = m
            else:
                b = m
        tr.setdefault("sized_down", []).append({"from": str(hi), "to": str(a * TICK), "breach": breach})
        fits(make(a * TICK))
        return a * TICK

    # ---- the resting orders: what still stands, what goes
    stop = worst_now <= -downside
    tr["stop"] = "DOWNSIDE_REACHED" if stop else None
    past_new = t >= cfg["no_new_after_s"]
    past_all = t >= cfg["withdraw_after_s"]
    tr["phase"] = "WITHDRAW" if past_all else "COMPLETE_ONLY" if past_new else "OPEN" if t >= cfg["open_from_s"] else "PRE_OPEN"
    light = _other(heavy) if heavy else None
    cl = ceiling(cfg, t, lots_cost)
    tr["ceiling"] = str(cl.quantize(D("0.0001")))

    def cover_eligible(price):
        """quantity of open lots `price` completes within the ceiling, and whether all of them lock."""
        if heavy is None or price is None:
            return ZERO, False
        q = sum((lq for lq, u in held if u + price + fee <= cl), ZERO)
        locks = bool(q) and all(u + price + fee < ONE for lq, u in held if u + price + fee <= cl)
        return _q(q), locks

    want, decs = [], []
    for s in SIDES:
        sd = tr["sides"].setdefault(s, {})
        if not rest[s]:
            continue
        if len(rest[s]) > 1:
            sd.update(decision=CANCEL, why="MORE_THAN_ONE_RESTING")
            continue
        q, px, age = rest[s][0]
        verdict, _d_ = look[(s, px)]
        if past_all:
            sd.update(decision=CANCEL, why="PAST_WITHDRAW_TIME")
            continue
        if verdict == OUTSIDE:
            sd.update(decision=REPRICE, why="OUTSIDE_BOUND")
            continue
        is_cover = heavy is not None and s == light
        if is_cover:
            elig, locks = cover_eligible(px)
            if elig < cfg["min_qty"]:
                sd.update(decision=CANCEL, why="RESTING_ABOVE_CEILING")
                continue
            keep_q = min(q, elig)
            kind = K_LOCK if locks else K_REDUCE
            if q > elig:
                #: the part past the lots is new risk: kept only with the reverse gate
                if cfg["reverse"] == "ON" and not stop and not past_new and signal(s, cfg, book, hist, ref, t)["ok"]:
                    keep_q, kind = q, K_REVERSE
            w = _leg(s, px, keep_q, kind)
        else:
            if stop:
                sd.update(decision=CANCEL, why="STOP_DOWNSIDE_REACHED")
                continue
            if past_new:
                sd.update(decision=CANCEL, why="COMPLETE_ONLY_PHASE")
                continue
            w = _leg(s, px, q, K_ADD if qty[s] > ZERO else K_ENTRY)
        if not fits(want + [w]):
            sd.update(decision=CANCEL, why="LIMIT:%s" % ",".join(last["breach"]))
            continue
        want.append(w)
        decs.append(HOLD)
        sd.update(decision=HOLD, why="INSIDE_BOUND" if verdict == INSIDE else verdict, price=str(px), qty=str(w["qty"]),
                  kind=w["kind"])

    if pending:
        why["ALL"] = "OTHER_ORDER_OUTSTANDING"
        return done(want, decs, rest, bid, look, flying)
    if not readable:
        why["ALL"] = "BOOK_UNREADABLE"
        return done(want, decs, rest, bid, look, flying)
    if inflight:
        why["ALL"] = "CANCEL_IN_FLIGHT"
        return done(want, decs, rest, bid, look, flying)
    if past_all:
        why["ALL"] = "PAST_WITHDRAW_TIME"
        return done(want, decs, rest, bid, look, flying)

    # ---- new orders, each side on its own
    for s in SIDES:
        sd = tr["sides"].setdefault(s, {})
        if any(w["side"] == s for w in want) or sd.get("decision") in (REPRICE, CANCEL):
            if sd.get("decision") == REPRICE:
                sd["replacement"] = "NEXT_STEP"
            continue
        px = side_price(s, book, cfg["price_mode"])
        if px is None or not PRICE_MIN <= px <= PRICE_MAX:
            sd.update(decision=SKIP, why="PRICE_OFF_GRID")
            continue
        sd["price"] = str(px)
        is_light = heavy is not None and s == light
        leg = None
        if is_light:
            elig, locks = cover_eligible(px)
            sd["cover_eligible_qty"] = str(elig)
            cover_q = elig if elig >= cfg["min_qty"] else ZERO
            new_q = ZERO
            dec = LOCK_PAIR if locks else REDUCE_GAP
            if cfg["reverse"] == "ON" and not stop and not past_new and t >= cfg["open_from_s"]:
                if elig >= lg["unmatched"]:
                    sg = signal(s, cfg, book, hist, ref, t)
                    sd["signal"] = sg
                    if sg["ok"] and px <= cfg["entry_max_px"]:
                        new_q = cfg["entry_qty"]
                        dec = REVERSE
                    elif sg["ok"]:
                        sd["reverse_why"] = "PRICE_ABOVE_ENTRY_MAX"
                else:
                    sd["reverse_why"] = "GAP_NOT_CLOSABLE"
            if cover_q == ZERO and new_q == ZERO:
                sd.update(decision=SKIP, why="ABOVE_CEILING" if elig < cfg["min_qty"] else "BELOW_MIN_QTY")
                continue
            sd.update(cover_qty=str(cover_q), new_risk_qty=str(new_q))
            if new_q:
                got = largest(lambda x: want + [_leg(s, px, cover_q + x, K_REVERSE)], new_q,
                              also=None)
                if got is None:
                    if cover_q == ZERO:
                        sd.update(decision=SKIP, why="LIMIT:%s" % ",".join(last["breach"]))
                        continue
                    sd["reverse_why"] = "LIMIT:%s" % ",".join(last["breach"])
                    new_q, dec = ZERO, (LOCK_PAIR if locks else REDUCE_GAP)
                else:
                    new_q = got
                    sd["new_risk_qty"] = str(new_q)
            if new_q == ZERO:
                got = largest(lambda x: want + [_leg(s, px, x, K_LOCK if locks else K_REDUCE)], cover_q)
                if got is None:
                    sd.update(decision=SKIP, why="LIMIT:%s" % ",".join(last["breach"]))
                    continue
                cover_q = got
                sd["cover_qty"] = str(cover_q)
            leg = _leg(s, px, cover_q + new_q, KIND_OF[dec])
        else:
            if stop:
                sd.update(decision=STOP, why="DOWNSIDE_REACHED")
                continue
            if past_new:
                sd.update(decision=SKIP, why="COMPLETE_ONLY_PHASE")
                continue
            if t < cfg["open_from_s"]:
                sd.update(decision=SKIP, why="BEFORE_OPEN_FROM")
                continue
            if px > cfg["entry_max_px"]:
                sd.update(decision=SKIP, why="PRICE_ABOVE_ENTRY_MAX")
                continue
            if qty[s] > ZERO:
                if cfg["stage_adds"] != "ON":
                    sd.update(decision=SKIP, why="ADDS_OFF")
                    continue
                ft = _d(fill_t.get(s))
                if ft is None:
                    sd.update(decision=SKIP, why="LAST_FILL_TIME_UNKNOWN")
                    continue
                if t - ft < cfg["add_min_gap_s"]:
                    sd.update(decision=SKIP, why="ADD_GAP_TOO_SOON")
                    continue
                own_rows = [(q_, c_) for sd_, q_, c_ in fills if sd_ == s and _d(q_) and _d(q_) > ZERO]
                if not own_rows:
                    sd.update(decision=SKIP, why="LAST_FILL_PRICE_UNKNOWN")
                    continue
                lq, lc = _d(own_rows[-1][0]), _d(own_rows[-1][1])
                last_px = lc / lq
                sd["last_fill_px"] = str(last_px)
                if bid[s] < last_px + cfg["add_confirm_c"]:
                    sd.update(decision=SKIP, why="ADD_NOT_CONFIRMED")
                    continue
                dec, hi = SAME_SIDE_ADD, cfg["add_qty"]
            else:
                dec, hi = ENTRY, cfg["entry_qty"]
            sg = signal(s, cfg, book, hist, ref, t)
            sd["signal"] = sg
            if not sg["ok"]:
                sd.update(decision=SKIP, why="NO_SIGNAL:%s" % sg["why"])
                continue
            hi = min(hi, cfg["max_side_qty"] - qty[s])
            got = largest(lambda x: want + [_leg(s, px, x, KIND_OF[dec])], _q(hi))
            if got is None:
                sd.update(decision=SKIP, why="LIMIT:%s" % ",".join(last["breach"]))
                continue
            leg = _leg(s, px, got, KIND_OF[dec])
        want.append(leg)
        decs.append(dec)
        af = after_fill(qty, cost, s, leg["qty"], px, leg["qty"] * fee)
        wr = reserved(qty, cost, base + [(w["side"], w["qty"], w["price"], w["qty"] * fee) for w in want])
        sd.update(decision=dec, why=dec, qty=str(leg["qty"]), kind=leg["kind"],
                  payoff_after_fill={o: str(af[o]) for o in SIDES},
                  worst_reserved_after=str(min(wr.values())),
                  worst_improves=min(af.values()) > min(before.values()))
    #: the whole wanted set once more (two new legs together), dropping the newest first
    while want and not fits(want):
        dropped = want.pop()
        dec = decs.pop()
        tr.setdefault("dropped", []).append({"side": dropped["side"], "decision": dec, "breach": list(last["breach"])})
        tr["sides"][dropped["side"]].update(decision=SKIP, why="LIMIT_TOGETHER:%s" % ",".join(last["breach"]))
    wr = reserved(qty, cost, base + [(w["side"], w["qty"], w["price"], w["qty"] * fee) for w in want])
    tr["worst_reserved_after"] = str(min(wr.values()))
    tr["gross_after"] = str(spent + held_usd + sum((w["qty"] * w["price"] + w["qty"] * fee for w in want), ZERO))
    return done(want, decs, rest, bid, look, flying)
