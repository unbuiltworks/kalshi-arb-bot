"""BTC5m SIMPLE RULES (L5_BTC5M_SIMPLE_RULES=ON only; default OFF; research-only).

One deterministic proposer for the Win-Win two-sided set step. It replaces ONLY
the proposal: every check after the proposer chain and every gate in `_place`
runs on its output unchanged. Pure: no environment read, no ledger, no clock,
no I/O, no module state, no forecast, probability or score. (The reused
`DI.set_ok` applies the lane's configured limits and loss-opening budget, as
it does for every other proposer.)

The three rules, on the cent price grid and the 0.01 size grid:

1. OPEN BOTH SIDES. With no unmatched lot (flat, or balanced after pairs):
   one post-only bid a side, both together, only when the two prices plus
   fees are at or under 1.00.
2. COMPLETE PROFITABLE PAIRS. With unmatched lots on the heavy side: one bid
   on the other side, priced per LOT (cheapest lot first), only when its
   price completes that lot at or under 0.99.
3. ACCUMULATE, BOUNDED. Only while no profitable completion is available: one
   rung on the heavy side, only when its price is at least LADDER_STEP under
   the cheapest unmatched lot. A filled rung is the new cheapest lot, so a
   reversal completes it first and the rule can act again.

PRICE: EXACTLY ONE TICK UNDER THE ACTUAL SAME-SIDE BID. Every new order of
every rule is priced at that side's bid - TICK on the book the executor
hands over. When that price breaks the rule's own bound (pair at or under
1.00, completion at or under 0.99 less the lot, a ladder step under the lot),
the retention rule, the reservation or a hard limit, NOTHING is sent on that
side in that step. No deeper order is ever proposed.

THE DISTANCE BOUND ON WORKING ORDERS (`assess`). A resting order of this mode
may stand at most BEHIND_TICKS ticks under the fresh bid of its own side: at
the bid or above it (the bid fell), or one tick under it, it keeps its price
and its queue place for as long as it is otherwise eligible. A fall in the
bid cancels nothing and the passing of time cancels nothing. Further behind,
once the venue has confirmed it resting for REST_S seconds, it is cancelled,
whatever kind of order it is; the replacement, at bid - TICK, is proposed
only on a later step (the executor places nothing in a step that cancelled,
and nothing while a cancel is unconfirmed) and only when that price is then
eligible. When it is not, the order is withdrawn and nothing replaces it:
no bid of this mode is left resting deep, "at its ceiling" or otherwise.

THIS REPLACES two earlier rules of this module: "the opening's second leg is
never re-priced or cancelled by the policy", and "re-quote when a bid has
moved two ticks either way". Queue place is preserved only inside the bound.
An unfilled opening pair: a leg outside the bound is replaced only when the
pair (the replacement and the sibling at its resting price, if the sibling is
inside the bound) is at or under 1.00; otherwise BOTH legs are withdrawn, as
a lone unfilled opening leg must not rest. One leg filled and the other
outside the bound with bid - TICK above 0.99 less the lot: the other leg is
withdrawn, no completion bid rests until the price comes back, and only the
existing opening recovery can act, on its own timing and allowance.

NOT A CONTINUOUS GUARANTEE. The bound is applied when a step decides, on that
step's book. Between steps, inside REST_S, before the venue has confirmed an
order, while a cancel is unconfirmed and when the book is stale or missing
(a distance is then unknown: nothing is sent and nothing is cancelled), an
order can stand outside the bound. `resting` in the trace gives, per resting
order and step, its distance, its confirmed rest and the reason it is still
there, so the time outside the bound can be summed.

"Otherwise eligible" is the rules as they already were, and it does not wait
for a fresh book or for REST_S: an order the rules would not hold at any
book is withdrawn at once (a rung in the completion-only phase or above the
ladder step, a completion bid above 0.99 less its lot or larger than the
lots it completes, an opening pair above 1.00). After a PARTIAL opening the
light side's remainder is therefore re-sent for the open lot's quantity and
the heavy side's remainder goes with it, even when both stand inside the
bound.

A rung is sized so that every open lot, the rung included, can still be
completed inside the limits.

Nothing here stops after a profit and nothing tests the sign of the floor.
Sizes come from the existing limits and the existing retention rule through
`DI.set_ok`, the same call the executor makes on the wanted set.

LOT LEDGER (no double counting; THE convention). `fills` is replayed in the
order given, and the executor gives the ledger's ORDER ROWS in creation
order, each row with the total it has filled. A row's fill first pairs with
the open lots of the other side, cheapest unit cost first (ties: earliest),
and only its remainder becomes an open lot. Open lots therefore exist on at
most one side; a matched contract stays matched: it is never an anchor, never
priced against again and never counted as unmatched. Rebuilt on every call.

WHAT IT IS INVARIANT TO, AND WHAT IT IS NOT. The ledger is a function of the
order rows (per-order totals, creation order). So it is the same whatever
order the fills ARRIVED in, however a fill was split into partial deltas, and
after a restart that reads the same ledger again. It is NOT the sequence in
which the fills happened. When an old order fills late (a cancel race: the
opening's second leg fills as its cancel arrives, after a rung has filled),
the late fill is booked at its order's place in the ledger and pairs with its
original partner: DOWN 0.50 at 0.61 and a rung 0.19 at 0.50, then the
opening's UP 0.50 at 0.36, leaves 0.19 DOWN open at 0.50 (completion cap
0.49), where the fills in the order they happened would leave 0.19 at 0.61
(cap 0.38). The reason is plain: the ledger records fills per order, not per
time. The attribution decides only which next order counts as a pair at or
under 0.99; the settlement payoffs of the inventory are the same under every
attribution, and the checks on them (`DI.set_ok` with its hard limits and the
retention rule, and the exact open-lot check below) bound the risk whatever
the attribution.

A FILL THAT IS NOT SETTLED. While a cancel of an order of this mode is
requested and not confirmed, its remainder can still fill and move the
ledger: no completion bid, no rung and no opening leg is PRICED then
(`CANCEL_IN_FLIGHT`); resting orders are only held at their own prices or
withdrawn. (The state reader refuses the whole step while any order is
UNCERTAIN, and the executor places nothing while a cancel is unconfirmed.)

EXACT OPEN-LOT COST. Beside the existing checks of `DI.set_ok`, which price
the unmatched quantity at the heavy side's AVERAGE cost, every wanted set is
checked on the ledger itself: with any subset of the outstanding and wanted
orders filled, the cost of the lots left open under the convention above
must be within the existing unmatched limit (`OPEN_LOT_COST`). An order that
fills is booked after the rows already filled (a new order is the newest
row; the proposer is not told where a resting order's row stands). It can
only refuse or shrink an order; no limit is changed.

OPEN-LOT BOUND (a risk check, NOT the convention). A resting order whose row
stands before a row that filled later is booked at its own row when it
fills, so the next read of the ledger can leave other lots open than the
check above assumed. Whatever the place of a row, the open lots can cost no
more than the heavy side's DEAREST contracts, as many as are unmatched. For
every fill subset that holds an order ALREADY AT THE VENUE (outstanding, or
a wanted leg at a resting order's price) that figure too must be within the
existing unmatched limit (`OPEN_LOT_BOUND`); it sizes an order down or drops
it exactly as `OPEN_LOT_COST` does. A subset of new orders is not asked: a
new order is the newest row and the exact check is exact for it. It prices
nothing: lots, completion caps and ladder steps are those of the convention.

KEEPING A RESTING ORDER. The executor keeps a resting order only when the
wanted set repeats it at the IDENTICAL price (and a quantity not below its
remainder); a set that does not repeat it cancels it by exact id. Every hold
below therefore returns the resting price unchanged.
"""
from decimal import Decimal as D

from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_winwin_seed as W

UP, DOWN, SIDES = W.UP, W.DOWN, W.SIDES
ZERO = D("0")
TICK = D("0.01")
OPEN_PAIR_MAX = D("1.00")
COMPLETE_PAIR_MAX = D("0.99")
#: ticks the bid may stand above a resting order before it is corrected
BEHIND_TICKS = 1
#: seconds of venue-confirmed resting before a resting order is looked at again
REST_S = 3
LADDER_STEP = D("0.05")
PRICE_MIN, PRICE_MAX = D("0.01"), D("0.99")

KEY = "simple_rules"
OPEN_2S, ACCUM_2S, COMPLEMENT, LADDER_RUNG = "OPEN_2S", "ACCUM_2S", "COMPLEMENT", "LADDER_RUNG"
R1_OPEN, R1_HOLD = "R1_OPEN", "R1_HOLD"
R2_COMPLETE, R2_KEEP = "R2_COMPLETE", "R2_KEEP"
R3_RUNG, R3_HOLD = "R3_RUNG", "R3_HOLD"
HOLD_OTHER_ORDER = "HOLD_OTHER_ORDER"
#: one order of the wanted set against what rests on its side
NEW, KEPT, REPLACEMENT = "NEW", "KEPT", "REPLACEMENT"
#: one resting order against the fresh bid of its side (`assess`), and what became of it
INSIDE, OUTSIDE, WITHIN_REST, UNCONFIRMED, BOOK_STALE, CANCEL_IN_FLIGHT = (
    "INSIDE", "OUTSIDE", "WITHIN_REST", "UNCONFIRMED", "BOOK_STALE", "CANCEL_IN_FLIGHT")
REPLACED, WITHDRAWN = "REPLACED", "WITHDRAWN"
#: the exact check on the lot ledger (the average-cost check of the hard limits is "UNMATCHED")
OPEN_LOT_COST = "OPEN_LOT_COST"
#: the attribution-free bound on the same quantity, for fill subsets that hold an order already at
#: the venue (a risk check only, never the lot convention)
OPEN_LOT_BOUND = "OPEN_LOT_BOUND"


def _other(side):
    return DOWN if side == UP else UP


def lots(fills):
    """`fills` [(side, qty, cost incl. fee)] in the order given -> the lot ledger.

    {"side": heavy side or None, "open": [(qty, unit cost)] in creation order,
     "pairs": [{"qty", "cost"}] (all-in cost per matched pair), "matched",
     "unmatched"}. Entries with a non-positive quantity are ignored."""
    open_ = {UP: [], DOWN: []}
    pairs = []
    for side, q, c in fills:
        q, c = W._d(q), W._d(c)
        if side not in SIDES or q is None or c is None or q <= ZERO:
            continue
        unit = c / q
        book = open_[_other(side)]
        while q > ZERO and book:
            i = min(range(len(book)), key=lambda k: (book[k][1], k))    # cheapest, then earliest
            m = min(q, book[i][0])
            pairs.append({"qty": m, "cost": book[i][1] + unit})
            q -= m
            if book[i][0] == m:
                del book[i]
            else:
                book[i] = (book[i][0] - m, book[i][1])
        if q > ZERO:
            open_[side].append((q, unit))
    heavy = UP if open_[UP] else DOWN if open_[DOWN] else None
    held = list(open_[heavy]) if heavy else []
    return {"side": heavy, "open": held, "pairs": pairs,
            "matched": sum((p["qty"] for p in pairs), ZERO),
            "unmatched": sum((q for q, _ in held), ZERO)}


def dearest_open(fills):
    """the most any attribution of `fills` [(side, qty, cost incl. fee)] can leave open: the cost of
    the dearest contracts of the side that holds more, as many as it holds more. Order-free."""
    units = {UP: [], DOWN: []}
    for side, q, c in fills:
        q, c = W._d(q), W._d(c)
        if side in SIDES and q is not None and c is not None and q > ZERO:
            units[side].append((c / q, q))
    total = {s: sum((q for _, q in units[s]), ZERO) for s in SIDES}
    left = abs(total[UP] - total[DOWN])
    cost = ZERO
    for unit, q in sorted(units[UP if total[UP] > total[DOWN] else DOWN], key=lambda lot: -lot[0]):
        take = min(q, left)
        cost += take * unit
        left -= take
    return cost


def _eligible(held, price, fee, ceiling):
    """total quantity of the open lots that `price` completes at or under `ceiling`."""
    return sum((q for q, u in held if u + price + fee <= ceiling), ZERO)


def _leg(side, price, qty, kind):
    return {"side": side, "price": price, "qty": qty, "post_only": True, "kind": kind}


def _behind(bid, price):
    """whole ticks the bid stands above `price` (negative: the bid fell through it); None: no bid."""
    return None if bid is None else int((bid - price) / TICK)


def assess(bid, price, rested):
    """One resting order against the fresh bid of its side -> (verdict, ticks behind or None).

    BOOK_STALE   no fresh bid: the distance is unknown, nothing is decided on it
    INSIDE       at most BEHIND_TICKS behind: at the bid, above it (the bid fell), or one tick under
    UNCONFIRMED  further behind, the venue has not yet confirmed it resting (`rested` None)
    WITHIN_REST  further behind, confirmed resting for less than REST_S
    OUTSIDE      further behind, confirmed resting for REST_S or more: it is cancelled
    Every verdict but OUTSIDE leaves the order where it is."""
    d = _behind(bid, price)
    if d is None:
        return BOOK_STALE, None
    if d <= BEHIND_TICKS:
        return INSIDE, d
    if rested is None:
        return UNCONFIRMED, d
    return (WITHIN_REST if rested < REST_S else OUTSIDE), d


def propose(*, qty, cost, fills, pending, own, inflight, book, t_in_window_s, cfg, dcfg, limits,
            cap_usd, fee, open_qty, recovery_open, rested=None):
    """-> (want, {"simple_rules": trace}).

    qty, cost       {"UP","DOWN"} filled quantity and all-in cost (venue-confirmed)
    fills           [(side, qty, cost incl. fee)], the order the state reader gives them (order rows)
    pending         [(side, left, price, fee)] outstanding orders that are NOT this mode's resting orders
    own             [(side, remainder, price)] this mode's resting orders (cancel not requested)
    inflight        [(side, left, price, fee)] this mode's orders whose cancel is requested, not confirmed
    book            UP-terms {"bid","ask",...} or None
    cfg             the seed parameters (phase cutoffs, min_qty); dcfg: the retention parameters
    limits, cap_usd the window limits and the gross cap exactly as the executor hands them on
    fee             maker fee per share
    open_qty        the configured opening quantity per side (None: unreadable, nothing new is proposed)
    recovery_open   True while the opening taker recovery may still act for this window (no rung then)
    rested          per entry of `own`, in the same order: seconds since the venue confirmed that order
                    resting, or None while it has not (missing = None)

    Trace: `legs` (the wanted set: rule and NEW / KEPT / REPLACEMENT per order) and `resting` (every
    resting order of this mode, cancel requested or not: ticks behind its bid, confirmed rest, the
    `assess` verdict and what this step wants of it: KEPT / REPLACED / WITHDRAWN / CANCEL_IN_FLIGHT).
    """
    tr = {"on": True, "legs": [], "resting": [], "why": {}}
    out = {KEY: tr}
    why = tr["why"]
    look = {}

    def done(want, rules):
        """the wanted set and, from it, what becomes of every resting order."""
        tr["legs"], tr["resting"] = [], []
        for w, r in zip(want, rules):
            was = [px for _, px, _ in rest.get(w["side"], ())] if look is not None else []
            tr["legs"].append({
                "side": w["side"], "price": str(w["price"]), "qty": str(w["qty"]), "kind": w["kind"],
                "rule": r, "action": KEPT if w["price"] in was else REPLACEMENT if was else NEW,
                "behind_ticks": _behind(bid.get(w["side"]), w["price"])})
        for s in SIDES:
            for q, px, age in rest.get(s, ()):
                verdict, d = look.get((s, px)) or assess(bid.get(s), px, age)
                hit = [w for w in want if w["side"] == s]
                tr["resting"].append({
                    "side": s, "price": str(px), "qty": str(q), "behind_ticks": d,
                    "rested_s": None if age is None else round(float(age), 3), "verdict": verdict,
                    "then": KEPT if any(w["price"] == px for w in hit) else REPLACED if hit else WITHDRAWN})
        for s, q, px, _fe in flying:
            tr["resting"].append({"side": s, "price": str(px), "qty": str(q),
                                  "behind_ticks": _behind(bid.get(s), px), "rested_s": None,
                                  "verdict": CANCEL_IN_FLIGHT, "then": CANCEL_IN_FLIGHT})
        return want, out

    rest, bid, flying = {}, {}, []

    t = W._d(t_in_window_s)
    fee = W._d(fee)
    try:
        qty, cost = {s: W._d(qty[s]) for s in SIDES}, {s: W._d(cost[s]) for s in SIDES}
    except (KeyError, TypeError):
        qty = cost = {UP: None, DOWN: None}
    if (t is None or fee is None or fee < ZERO or not isinstance(dcfg, dict)
            or any(v is None or v < ZERO for v in list(qty.values()) + list(cost.values()))):
        why["ALL"] = "INPUT_UNREADABLE"
        return done([], [])
    phase = W.phase_of(t, cfg)
    tr["phase"] = phase
    if phase == W.LATE:
        why["ALL"] = "PAST_LAST_COMPLETION_TIME"
        return done([], [])
    opening_phase = phase != W.LATE_COMPLETION
    #: the existing minimum: the configured one, the 0.01 grid and any venue minimum the book carries
    min_qty = W.venue_min_qty(cfg, book if isinstance(book, dict) else None)
    oq = W._d(open_qty)
    oq = None if oq is None or oq < min_qty else W._q(oq)
    tr["open_qty"] = None if oq is None else str(oq)
    cap = W._d(cap_usd)
    spent = cost[UP] + cost[DOWN]
    base = [(s, W._d(q) or ZERO, W._d(px) or ZERO, W._d(fe) or ZERO)
            for s, q, px, fe in list(pending) + list(inflight)]
    held_usd = sum((q * px + fe for _, q, px, fe in base), ZERO)
    last = {}

    def fits(legs):
        """the SAME verdict the executor reaches on this wanted set: hard limits on every fill subset,
        the retention rule, and the gross cap."""
        add = [(w["side"], w["qty"], w["price"], w["qty"] * fee) for w in legs]
        if cap is not None and spent + held_usd + sum((q * px + fe for _, q, px, fe in add), ZERO) > cap:
            last["breach"] = ["EXPOSURE_CAP"]
            return False
        rk = DI.set_ok(qty, cost, base + add, fills, dcfg, limits)
        last["breach"] = list(rk["breach"])
        #: an order that is already at the venue: outstanding, or a wanted leg at a resting order's price
        old = [True] * len(base) + [any(px == w["price"] for _, px, _ in rest.get(w["side"], ()))
                                    for w in legs]
        over = lots_within(base + add, old) if rk["ok"] else None
        if over:
            last["breach"] = [over]
            return False
        if rk["ok"]:
            last["passed"] = add
        return rk["ok"]

    def lots_within(orders, old):
        """None, or which check on the open lots refuses `orders` [(side, q, price, fee)]; `old[k]`:
        order k is already at the venue. With any subset filled in full (per order the open cost falls
        and then rises with the quantity filled, so the worst case is a subset filled in full, as for
        the hard checks):

        OPEN_LOT_COST   EXACT on the ledger: booked after the rows already filled, the lots the
                        convention leaves open cost more than the existing unmatched limit. A new
                        order is the newest row, so for a subset of new orders this is all there is.
        OPEN_LOT_BOUND  RISK BOUND, asked only of a subset that holds an order already at the venue.
                        Its row may stand BEFORE a row that filled later, and its fill is booked at
                        its own row, which the proposer is not told. Whatever the place of a row, no
                        more can be left open than the dearest contracts of the heavy side, as many as
                        are unmatched; that figure too must be within the limit. It is a check only:
                        lots, caps and completion prices stay those of the convention."""
        room = W.bound_limits(limits)["unmatched_usd"]
        got, over = list(fills), None
        for pick in range(1, 2 ** len(orders)):
            sub = [(s, q, q * px + fe) for k, (s, q, px, fe) in enumerate(orders)
                   if pick >> k & 1 and q > ZERO]
            ledger = lots(got + sub)
            if sum((q * u for q, u in ledger["open"]), ZERO) > room:
                return OPEN_LOT_COST
            if any(old[k] for k in range(len(orders)) if pick >> k & 1) and dearest_open(got + sub) > room:
                over = OPEN_LOT_BOUND                  # named only if no subset breaks the exact check
        return over

    def largest(make, hi, also=None):
        """largest quantity on the 0.01 grid in [min_qty, hi] whose set fits, or None. Every limit and
        the retention rule only tighten as an order grows, so the search is a bisection; the result is
        the set the executor will check. `also(quantity)`: one more condition of the same kind, asked
        only of a set the plain check passed."""
        def ok(x):
            return fits(make(x)) and (also is None or also(x))
        if hi is None or hi < min_qty:
            last["breach"] = ["OPEN_QTY_UNREADABLE"]
            return None
        if ok(hi):
            return hi
        breach = list(last["breach"])
        if not ok(min_qty):
            return None
        a, b = int(min_qty / TICK), int(hi / TICK)
        tight = breach
        while b - a > 1:
            m = (a + b) // 2
            if ok(m * TICK):
                a = m
            else:
                b, tight = m, list(last["breach"])
        last["breach"] = breach                       # the limit that bound the full size
        #: `bound`: what refused the next size up on the 0.01 grid
        tr.setdefault("sized_down", []).append({"from": str(hi), "to": str(a * TICK), "breach": breach,
                                                "bound": tight})
        fits(make(a * TICK))                          # leave the returned set as the last one checked
        return a * TICK

    lg = lots(fills)
    heavy, held = lg["side"], lg["open"]
    tr.update(heavy=heavy, matched=str(lg["matched"]), unmatched=str(lg["unmatched"]),
              pairs=len(lg["pairs"]), lots=[[str(q), str(u)] for q, u in held])
    net = qty[UP] - qty[DOWN]
    if (net if heavy == UP else -net if heavy == DOWN else abs(net)) != lg["unmatched"]:
        why["ALL"] = "LOTS_DO_NOT_MATCH_INVENTORY"
        return done([], [])
    ages = list(rested or ())
    ages += [None] * (len(own) - len(ages))
    mine = {s: [(W._d(q), W._d(px), age) for (sd, q, px), age in zip(own, ages) if sd == s]
            for s in SIDES}
    if any(q is None or px is None or q <= ZERO for s in SIDES for q, px, _ in mine[s]):
        why["ALL"] = "OWN_ORDER_UNREADABLE"
        return done([], [])
    rest.update(mine)
    flying.extend((s, q, px, fe) for s, q, px, fe in base[len(list(pending)):] if s in SIDES)
    bid.update({s: W.bid_of(s, book) for s in SIDES})
    readable = bid[UP] is not None
    for s in SIDES:
        for q, px, age in rest[s]:
            look[(s, px)] = assess(bid[s], px, age)

    def outside(s):
        """the one resting order of side `s` is outside the distance bound and goes."""
        return bool(rest[s]) and look[(s, rest[s][0][1])][0] == OUTSIDE
    one_each = len(rest[UP]) == 1 and len(rest[DOWN]) == 1
    #: a resting pair (opening legs, or what is left of them) at or under break-even
    pair_ok = (one_each and opening_phase
               and rest[UP][0][1] + rest[DOWN][0][1] + 2 * fee <= OPEN_PAIR_MAX)

    def checked(want):
        return last.get("passed") == [(w["side"], w["qty"], w["price"], w["qty"] * fee) for w in want]

    def settle(want, rules, unit):
        """drop until the set fits: the rung first, the opening pair as a unit, a completion last."""
        while want and not (checked(want) or fits(want)):
            tr.setdefault("dropped", []).append({
                "legs": list(rules if unit else rules[-1:]), "breach": list(last["breach"])})
            want, rules = ([], []) if unit else (want[:-1], rules[:-1])
        return done(want, rules)

    if pending:
        #: an order of ours that is not this mode's is outstanding: nothing new; what rests stays
        #: (from 210 s only a completion bid may rest)
        why["ALL"] = "OTHER_ORDER_OUTSTANDING"
        want, rules = [], []
        for s in ([_other(heavy), heavy] if heavy else list(SIDES)):
            if not opening_phase and (heavy is None or s == heavy):
                continue
            for q, px, age in rest[s][:1]:
                if outside(s):
                    continue                              # outside the bound: withdrawn like any other
                want.append(_leg(s, px, q, COMPLEMENT if heavy and s != heavy
                                 else LADDER_RUNG if heavy else OPEN_2S))
                rules.append(HOLD_OTHER_ORDER)
        return settle(want, rules, heavy is None and len(want) == 2)

    if heavy is None:
        # ---------------------------------------------------------------- rule 1
        flat = qty[UP] == ZERO and qty[DOWN] == ZERO
        kind = OPEN_2S if flat else ACCUM_2S
        if not opening_phase:
            why["R1"] = "COMPLETION_ONLY_PHASE"
            return done([], [])
        if len(rest[UP]) > 1 or len(rest[DOWN]) > 1:
            why["R1"] = "MORE_THAN_ONE_RESTING"
            return done([], [])
        if rest[UP] or rest[DOWN]:
            #: an opening pair with no unmatched fill, or one leg of it. A leg outside the bound goes;
            #: it (or a missing leg) is priced again at its bid - TICK only when the pair, with the
            #: sibling at its resting price if the sibling is inside the bound, is at or under 1.00.
            #: Otherwise both legs are withdrawn: one unfilled opening leg never rests alone
            there = [s for s in SIDES if rest[s]]
            px = {s: rest[s][0][1] for s in there}
            stay = [s for s in there if not outside(s)]

            def hold():
                return settle([_leg(s, px[s], rest[s][0][0], kind) for s in there],
                              [R1_HOLD] * len(there), True)
            if one_each and not pair_ok:
                why["R1"] = "PAIR_ABOVE_BREAK_EVEN"
                return done([], [])
            if one_each and len(stay) == 2:
                return hold()
            if not readable:
                why["R1"] = "BOOK_UNREADABLE"            # the distance is unknown: nothing changes
                return hold()
            if inflight:
                why["R1"] = "CANCEL_IN_FLIGHT"           # a cancel is not confirmed: no leg is priced
                return hold()
            new = {s: px[s] if s in stay else W._cent(bid[s] - TICK) for s in SIDES}
            if (min(new.values()) < PRICE_MIN or max(new.values()) > PRICE_MAX
                    or new[UP] + new[DOWN] + 2 * fee > OPEN_PAIR_MAX):
                tr["pair"] = "WITHDRAWN"
                why["R1"] = "NO_PAIR_WITHIN_BOUND"
                return done([], [])
            tr["pair"] = "SIBLING_KEPT" if stay else "BOTH_REPLACED"
            size = min(rest[s][0][0] for s in there)
            want = [_leg(s, new[s], rest[s][0][0] if s in stay else size, kind) for s in SIDES]
            got = settle(want, [R1_HOLD if s in stay else R1_OPEN for s in SIDES], True)
            if not got[0]:
                tr["pair"] = "WITHDRAWN"
                why["R1"] = "LIMIT:%s" % ",".join(last["breach"])
            return got
        if inflight:
            why["R1"] = "CANCEL_IN_FLIGHT"
            return done([], [])
        if not readable:
            why["R1"] = "BOOK_UNREADABLE"
            return done([], [])
        px = {s: W._cent(bid[s] - TICK) for s in SIDES}
        tr["open_prices"] = {s: str(px[s]) for s in SIDES}
        if min(px.values()) < PRICE_MIN or max(px.values()) > PRICE_MAX:
            why["R1"] = "PRICE_OFF_GRID"
            return done([], [])
        if px[UP] + px[DOWN] + 2 * fee > OPEN_PAIR_MAX:
            why["R1"] = "ABOVE_BREAK_EVEN"
            return done([], [])

        def pair(q):
            return [_leg(s, px[s], q, kind) for s in SIDES]
        if oq is None:
            why["R1"] = "OPEN_QTY_UNREADABLE"
            return done([], [])
        #: flat: the configured opening quantity, all or nothing; balanced with inventory: the largest
        #: equal size the limits and the retention rule allow
        q = (oq if fits(pair(oq)) else None) if flat else largest(pair, oq)
        if q is None:
            why["R1"] = "LIMIT:%s" % ",".join(last["breach"])
            return done([], [])
        return settle(pair(q), [R1_OPEN, R1_OPEN], True)

    # ------------------------------------------------------------------ rules 2 and 3
    light = _other(heavy)
    u_min = min(u for _, u in held)
    cap_px = W._cent(COMPLETE_PAIR_MAX - fee - u_min)
    rung_top = W._cent(u_min - LADDER_STEP)
    tr.update(u_min=str(u_min), completion_cap=str(cap_px), rung_cap=str(rung_top))
    want, rules = [], []

    def completion():
        """the completion bid: exactly one tick under the light side's bid, and only when that price
        completes the cheapest lot at or under COMPLETE_PAIR_MAX; sized to the lots it completes.
        (leg, None) or (None, why): never a deeper bid."""
        if inflight:
            return None, "CANCEL_IN_FLIGHT"               # a remainder may still fill: no lot is priced
        if not readable:
            return None, "BOOK_UNREADABLE"
        price = W._cent(bid[light] - TICK)
        if price < PRICE_MIN:
            return None, "PRICE_OFF_GRID"
        if price > cap_px:
            return None, "ABOVE_COMPLETION_CAP"
        q = W._q(_eligible(held, price, fee, COMPLETE_PAIR_MAX))
        if q < min_qty:
            return None, "BELOW_MIN_QTY"
        got = largest(lambda x: [_leg(light, price, x, COMPLEMENT)], q)
        if got is None:
            return None, "LIMIT:%s" % ",".join(last["breach"])
        return _leg(light, price, got, COMPLEMENT), None

    def rung():
        """one rung on the heavy side, exactly one tick under its bid, only while no profitable
        completion is available and only when that price is a ladder step under the cheapest lot.
        Sized so that the hard limits and the gross cap still hold with the rung filled AND every
        open lot, the rung included, completed: a lot the wanted completion bid covers at that bid's
        own price when that is above the lot's completion price (a kept opening leg), every other
        lot at its completion price. A rung never uses the room its completion needs. No fill is
        assumed; this only reserves room. (leg, None) or (None, why): never a deeper bid."""
        if inflight:
            return None, "CANCEL_IN_FLIGHT"
        if not readable:
            return None, "BOOK_UNREADABLE"
        if cap_px >= bid[light]:
            return None, "COMPLETION_AVAILABLE"
        r = W._cent(bid[heavy] - TICK)
        if r < PRICE_MIN:
            return None, "PRICE_OFF_GRID"
        if r > rung_top:
            return None, "NOT_A_STEP_BELOW_CHEAPEST_LOT"
        cap_r = W._cent(COMPLETE_PAIR_MAX - fee - r)
        bidq, bidpx = next(((w["qty"], w["price"]) for w in want if w["side"] == light), (ZERO, ZERO))
        owed = ZERO
        for q, u in sorted(held, key=lambda lot: lot[1]):
            c = W._cent(COMPLETE_PAIR_MAX - fee - u)
            covered = min(q, bidq)
            bidq -= covered
            owed += covered * max(c, bidpx) + (q - covered) * c

        def completable(x):
            need = owed + x * cap_r
            total = lg["unmatched"] + x
            hyp = [(heavy, x, r, x * fee), (light, total, need / total, total * fee)]
            if cap is not None and spent + held_usd + x * r + need + (x + total) * fee > cap:
                last["breach"] = ["EXPOSURE_CAP_AFTER_COMPLETION"]
                return False
            rk = DI.risk(qty, cost, base + hyp, limits)
            if not rk["ok"]:
                last["breach"] = ["%s_AFTER_COMPLETION" % b for b in rk["breach"]]
            return rk["ok"]

        got = largest(lambda x: want + [_leg(heavy, r, x, LADDER_RUNG)], oq, completable)
        if got is None:
            return None, "LIMIT:%s" % ",".join(last["breach"])
        return _leg(heavy, r, got, LADDER_RUNG), None

    # rule 2: the completion bid on the light side
    #: what is left of an opening pair still rests on both sides, both inside the bound: held
    #: together, at the same prices (a heavy order a full step under the cheapest lot is a rung,
    #: never a pair remainder)
    hold_pair = (pair_ok and u_min + rest[light][0][1] + fee <= OPEN_PAIR_MAX
                 and rest[heavy][0][1] > rung_top and not outside(heavy))
    light_stays = False
    if len(rest[light]) > 1:
        why["R2"] = "MORE_THAN_ONE_RESTING"
    elif rest[light]:
        rem, p_own, _age = rest[light][0]
        own_lots = _eligible(held, p_own, fee, OPEN_PAIR_MAX)
        if u_min + p_own + fee > OPEN_PAIR_MAX:
            why["R2"] = "RESTING_ABOVE_BREAK_EVEN"
        elif rem > own_lots + (rest[heavy][0][0] if hold_pair else ZERO):
            why["R2"] = "RESTING_LARGER_THAN_LOTS"
        elif outside(light):
            #: the resting bid (the opening's second leg included) is outside the bound: it goes.
            #: Its replacement is named only when bid - TICK is eligible now; else it is withdrawn
            leg, reason = completion()
            if leg is None:
                why["R2"] = "WITHDRAWN:%s" % reason
            else:
                want.append(leg)
                rules.append(R2_COMPLETE)
        else:
            want.append(_leg(light, p_own, rem, COMPLEMENT))
            rules.append(R2_KEEP)
            light_stays = True
    elif inflight:
        why["R2"] = "CANCEL_IN_FLIGHT"
    else:
        leg, reason = completion()
        if leg is None:
            why["R2"] = reason
        else:
            want.append(leg)
            rules.append(R2_COMPLETE)

    # rule 3: one rung on the heavy side
    if not opening_phase:
        why["R3"] = "COMPLETION_ONLY_PHASE"
    elif len(rest[heavy]) > 1:
        why["R3"] = "MORE_THAN_ONE_RESTING"
    elif rest[heavy] and hold_pair and light_stays:
        rem, p_own, _age = rest[light][0]
        both = want + [_leg(heavy, rest[heavy][0][1], rest[heavy][0][0], LADDER_RUNG)]
        if fits(both):
            want, rules = both, rules + [R1_HOLD]
        else:
            tr.setdefault("dropped", []).append({"legs": [R1_HOLD], "breach": list(last["breach"])})
            why["R3"] = "PAIR_REMAINDER_DROPPED"
            if rem > _eligible(held, p_own, fee, OPEN_PAIR_MAX):
                #: the light leg was sized for the pair: without the heavy remainder it is too large
                want, rules = [], []
                why["R2"] = "RESTING_LARGER_THAN_LOTS"
    elif recovery_open:
        why["R3"] = "OPENING_RECOVERY_OPEN"
    elif rest[heavy]:
        rem, r_own, _age = rest[heavy][0]
        if r_own > rung_top:
            why["R3"] = "RUNG_REQUOTE"
        elif outside(heavy):
            leg, reason = rung()
            if leg is None:
                why["R3"] = "WITHDRAWN:%s" % reason
            else:
                want, rules = want + [leg], rules + [R3_RUNG]
        else:
            want.append(_leg(heavy, r_own, rem, LADDER_RUNG))
            rules.append(R3_HOLD)
    else:
        leg, reason = rung()
        if leg is None:
            why["R3"] = reason
        else:
            want, rules = want + [leg], rules + [R3_RUNG]
    return settle(want, rules, False)
