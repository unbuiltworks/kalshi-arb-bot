"""BTC5m SIMPLE RULES (L5_BTC5M_SIMPLE_RULES=ON only; default OFF; research-only).

One deterministic proposer for the Win-Win two-sided set step. It replaces ONLY
the proposal: every check after the proposer chain and every gate in `_place`
runs on its output unchanged. Pure: no environment read, no ledger, no clock,
no I/O, no module state, no forecast, probability or score. (The reused
`DI.set_ok` applies the lane's configured limits and loss-opening budget, as
it does for every other proposer.)

The three rules, on the cent price grid and the 0.01 size grid:

1. OPEN BOTH SIDES. With no unmatched lot (flat, or balanced after pairs):
   one post-only bid a side, each one tick below that side's actual bid, both
   together, only when the two prices plus fees are at or under 1.00.
2. COMPLETE PROFITABLE PAIRS. With unmatched lots on the heavy side: one bid
   on the other side, priced per LOT (cheapest lot first), never above the
   price that completes that lot at or under 0.99.
3. ACCUMULATE, BOUNDED. Only while no profitable completion is available: one
   rung on the heavy side, one tick below its bid and at least LADDER_STEP
   under the cheapest unmatched lot. A filled rung is the new cheapest lot, so
   a reversal completes it first and the rule can act again.

A resting completion bid keeps its place: it is priced again only when a
cheaper lot exists. A rung is sized so that every open lot, the rung included,
can still be completed inside the limits.

Nothing here stops after a profit and nothing tests the sign of the floor.
Sizes come from the existing limits and the existing retention rule through
`DI.set_ok`, the same call the executor makes on the wanted set.

LOT LEDGER (no double counting). `fills` is replayed in the order given. A
fill on one side first pairs with the open lots of the other side, cheapest
unit cost first (ties: earliest), and only its remainder becomes an open lot.
Open lots therefore exist on at most one side; a matched contract is never an
anchor, never priced against again and never counted as unmatched. Rebuilt
from `fills` on every call.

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
REQUOTE_TICKS = 2
LADDER_STEP = D("0.05")
PRICE_MIN, PRICE_MAX = D("0.01"), D("0.99")

KEY = "simple_rules"
OPEN_2S, ACCUM_2S, COMPLEMENT, LADDER_RUNG = "OPEN_2S", "ACCUM_2S", "COMPLEMENT", "LADDER_RUNG"
R1_OPEN, R1_HOLD = "R1_OPEN", "R1_HOLD"
R2_COMPLETE, R2_KEEP = "R2_COMPLETE", "R2_KEEP"
R3_RUNG, R3_HOLD = "R3_RUNG", "R3_HOLD"
HOLD_OTHER_ORDER = "HOLD_OTHER_ORDER"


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


def _eligible(held, price, fee, ceiling):
    """total quantity of the open lots that `price` completes at or under `ceiling`."""
    return sum((q for q, u in held if u + price + fee <= ceiling), ZERO)


def _leg(side, price, qty, kind):
    return {"side": side, "price": price, "qty": qty, "post_only": True, "kind": kind}


def _near(bid, price):
    """the bid has not moved REQUOTE_TICKS or more from where `price` was one tick under it."""
    return bid is not None and abs(bid - (price + TICK)) < REQUOTE_TICKS * TICK


def propose(*, qty, cost, fills, pending, own, inflight, book, t_in_window_s, cfg, dcfg, limits,
            cap_usd, fee, open_qty, recovery_open):
    """-> (want, {"simple_rules": trace}).

    qty, cost       {"UP","DOWN"} filled quantity and all-in cost (venue-confirmed)
    fills           [(side, qty, cost incl. fee)], the order the state reader gives them
    pending         [(side, left, price, fee)] outstanding orders that are NOT this mode's resting orders
    own             [(side, remainder, price)] this mode's resting orders (cancel not requested)
    inflight        [(side, left, price, fee)] this mode's orders whose cancel is requested, not confirmed
    book            UP-terms {"bid","ask",...} or None
    cfg             the seed parameters (phase cutoffs, min_qty); dcfg: the retention parameters
    limits, cap_usd the window limits and the gross cap exactly as the executor hands them on
    fee             maker fee per share
    open_qty        the configured opening quantity per side (None: unreadable, nothing new is proposed)
    recovery_open   True while the opening taker recovery may still act for this window (no rung then)
    """
    tr = {"on": True, "legs": [], "why": {}}
    out = {KEY: tr}
    why = tr["why"]

    def done(want, rules):
        tr["legs"] = [{"side": w["side"], "price": str(w["price"]), "qty": str(w["qty"]),
                       "kind": w["kind"], "rule": r} for w, r in zip(want, rules)]
        return want, out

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
        if rk["ok"]:
            last["passed"] = add
        return rk["ok"]

    def largest(make, hi, also=None):
        """largest quantity on the 0.01 grid in [min_qty, hi] whose set fits, or None. Every limit and
        the retention rule only tighten as an order grows, so the search is a bisection; the result is
        the set the executor will check. `also(quantity)`: one more condition of the same kind."""
        def ok(x):
            return (also is None or also(x)) and fits(make(x))
        if hi is None or hi < min_qty:
            last["breach"] = ["OPEN_QTY_UNREADABLE"]
            return None
        if ok(hi):
            return hi
        breach = list(last["breach"])
        if not ok(min_qty):
            return None
        a, b = int(min_qty / TICK), int(hi / TICK)
        while b - a > 1:
            m = (a + b) // 2
            if ok(m * TICK):
                a = m
            else:
                b = m
        last["breach"] = breach                       # the limit that bound the full size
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
    rest = {s: [(W._d(q), W._d(px)) for sd, q, px in own if sd == s] for s in SIDES}
    if any(q is None or px is None or q <= ZERO for s in SIDES for q, px in rest[s]):
        why["ALL"] = "OWN_ORDER_UNREADABLE"
        return done([], [])
    bid = {s: W.bid_of(s, book) for s in SIDES}
    readable = bid[UP] is not None
    ask = {s: DI.ask_of(s, book) for s in SIDES} if readable else {UP: None, DOWN: None}
    one_each = len(rest[UP]) == 1 and len(rest[DOWN]) == 1
    #: a resting pair (opening legs, or what is left of them) is held as a pair
    pair_held = (one_each and opening_phase
                 and rest[UP][0][1] + rest[DOWN][0][1] + 2 * fee <= OPEN_PAIR_MAX
                 and all(_near(bid[s], rest[s][0][1]) for s in SIDES))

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
            for q, px in rest[s][:1]:
                want.append(_leg(s, px, q, COMPLEMENT if heavy and s != heavy
                                 else LADDER_RUNG if heavy else OPEN_2S))
                rules.append(HOLD_OTHER_ORDER)
        return settle(want, rules, heavy is None)

    if heavy is None:
        # ---------------------------------------------------------------- rule 1
        flat = qty[UP] == ZERO and qty[DOWN] == ZERO
        kind = OPEN_2S if flat else ACCUM_2S
        if not opening_phase:
            why["R1"] = "COMPLETION_ONLY_PHASE"
            return done([], [])
        if rest[UP] or rest[DOWN]:
            if not pair_held:
                why["R1"] = "PAIR_REQUOTE" if one_each else "LONE_LEG"
                return done([], [])
            return settle([_leg(s, rest[s][0][1], rest[s][0][0], kind) for s in SIDES],
                          [R1_HOLD, R1_HOLD], True)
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
    tr.update(u_min=str(u_min), completion_cap=str(cap_px))
    want, rules = [], []

    def completion():
        """the fresh completion bid: the cheapest lot's price, never through the ask; sized to the lots
        it completes at or under COMPLETE_PAIR_MAX. (leg, None) or (None, why)."""
        if not readable:
            return None, "BOOK_UNREADABLE"
        price = min(cap_px, W._cent(ask[light] - TICK))
        if price < PRICE_MIN:
            return None, "NO_PROFITABLE_PRICE"
        q = W._q(_eligible(held, price, fee, COMPLETE_PAIR_MAX))
        if q < min_qty:
            return None, "BELOW_MIN_QTY"
        got = largest(lambda x: [_leg(light, price, x, COMPLEMENT)], q)
        if got is None:
            return None, "LIMIT:%s" % ",".join(last["breach"])
        return _leg(light, price, got, COMPLEMENT), None

    # rule 2: the completion bid on the light side
    #: what is left of an opening pair still rests on both sides: held together, at the same prices
    #: (a heavy order a full step under the cheapest lot is a rung, never a pair remainder)
    hold_pair = (pair_held and u_min + rest[light][0][1] + fee <= OPEN_PAIR_MAX
                 and rest[heavy][0][1] > u_min - LADDER_STEP)
    if len(rest[light]) > 1:
        why["R2"] = "MORE_THAN_ONE_RESTING"
    elif rest[light]:
        rem, p_own = rest[light][0]
        own_lots = _eligible(held, p_own, fee, OPEN_PAIR_MAX)
        if u_min + p_own + fee > OPEN_PAIR_MAX:
            why["R2"] = "RESTING_ABOVE_BREAK_EVEN"
        elif rem > own_lots + (rest[heavy][0][0] if hold_pair else ZERO):
            why["R2"] = "RESTING_LARGER_THAN_LOTS"
        else:
            leg = None
            #: a resting completion bid keeps its place. It is priced again only when a cheaper lot
            #: now exists (the cheapest lot's price is a full ladder step above it) and the new price
            #: is a real move; the opening's second leg is therefore not re-priced after the first fill
            if not hold_pair and not inflight and readable and cap_px - p_own >= LADDER_STEP \
                    and min(cap_px, W._cent(ask[light] - TICK)) - p_own >= REQUOTE_TICKS * TICK:
                leg, _ = completion()
            if leg is not None:
                tr["requote"] = {"side": light, "from": str(p_own), "to": str(leg["price"])}
                want.append(leg)
                rules.append(R2_COMPLETE)
            else:
                want.append(_leg(light, p_own, rem, COMPLEMENT))
                rules.append(R2_KEEP)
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
    elif rest[heavy] and hold_pair and rules == [R2_KEEP]:
        rem, p_own = rest[light][0]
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
        rem, r_own = rest[heavy][0]
        if r_own <= u_min - LADDER_STEP and _near(bid[heavy], r_own):
            want.append(_leg(heavy, r_own, rem, LADDER_RUNG))
            rules.append(R3_HOLD)
        else:
            why["R3"] = "RUNG_REQUOTE"
    elif inflight:
        why["R3"] = "CANCEL_IN_FLIGHT"
    elif not readable:
        why["R3"] = "BOOK_UNREADABLE"
    elif cap_px >= bid[light]:
        why["R3"] = "COMPLETION_AVAILABLE"
    else:
        r = W._cent(bid[heavy] - TICK)
        if r < PRICE_MIN:
            why["R3"] = "PRICE_OFF_GRID"
        elif r > u_min - LADDER_STEP:
            why["R3"] = "NOT_A_STEP_BELOW_CHEAPEST_LOT"
        else:
            cap_r = W._cent(COMPLETE_PAIR_MAX - fee - r)

            def completable(x):
                """the hard limits and the gross cap still hold with the rung filled AND every open
                lot, the rung included, completed at its own completion price: a rung never uses the
                room its completion needs. One bid for all of it; no fill is assumed, this only
                reserves room."""
                need = sum((q * W._cent(COMPLETE_PAIR_MAX - fee - u) for q, u in held), ZERO) + x * cap_r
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
                why["R3"] = "LIMIT:%s" % ",".join(last["breach"])
            else:
                want, rules = want + [_leg(heavy, r, got, LADDER_RUNG)], rules + [R3_RUNG]
    return settle(want, rules, False)
