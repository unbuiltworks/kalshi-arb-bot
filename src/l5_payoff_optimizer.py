"""Shared payoff / price / quantity optimizer for settlement-state inventories (pure; stdlib only; no I/O).

Pure: nothing here submits, cancels or arms anything. Its only caller in a decision path is src/l5_winwin_decide.py,
behind a default-off per-lane flag (PMUS_WINWIN_DECIDE / L5_BTC5M_WINWIN_DECIDE) that can only drop, shrink or
lower-price orders every existing gate already admitted.

MODEL. A market family settles into exactly one of S mutually exclusive STATES. A CONTRACT is a per-contract
payout for every state plus an expiry id; all legs evaluated together must share the expiry and the state count.

  * binary (BTC5m Up/Down): 2 states. State 0 = YES/UP wins, state 1 = NO/DOWN wins.
        YES payout (1, 0)      NO payout (0, 1)
  * nested-strike ladder, N strictly increasing strikes K_0 < ... < K_{N-1}: N + 1 states (intervals).
        state i = "exactly i strikes are at or below the settlement value":
        state 0 = below K_0, state i = between K_{i-1} and K_i, state N = at/above K_{N-1}.
        YES(K_k) ("settles above K_k") pays 1 in states i >= k + 1;  NO(K_k) pays 1 in states i <= k.
    Owner fixture (2 strikes -> states [below lower, between, above higher]):
        59 YES(lower) @ 0.92 pays [0, 59, 59];  65 NO(higher) @ 0.07 pays [65, 65, 0];  cost 58.83
        net payoff vector = [65 - 58.83, 124 - 58.83, 59 - 58.83] = [6.17, 65.17, 0.17]
  * generic: Contract(name, expiry, payout=(p_0, ..., p_{S-1})).

TWO BASES, NEVER MIXED.
  GUARANTEED_AFTER_ACTUAL_FILLS  payoff_vector()/floor() of legs that are ACTUAL fills at their all-in cost
                                 (fees included). Only this is a secured floor.
  MODELED_EXECUTION              anything that involves an outstanding or candidate order (maker limit price or
                                 taker walk of displayed depth, modelled fees). Every such result carries
                                 basis=MODELED. A modeled floor is never a secured floor.
Marginal EV and rewards (marginal_economics) are reported separately and are NEVER added to a floor.

CONTROLLED ASYMMETRY. guard() does not require a positive floor on an opening fill and never forces a
completion: with no secured positive floor an order is limited only by the explicit caps (capital, loss,
position, depth, staleness, increments). Once the actual inventory has a secured POSITIVE floor, any new order
whose fill -- alone, partially, or in any combination with the outstanding orders -- could take the floor below
the secured value is rejected.

All arithmetic is decimal.Decimal (inputs are converted through str()); fees are cent-rounded per order.
"""
from decimal import Decimal as D, ROUND_HALF_EVEN
from itertools import product

GUARANTEED = 'GUARANTEED_AFTER_ACTUAL_FILLS'
MODELED = 'MODELED_EXECUTION'
CENT = D('0.01')
ZERO = D(0)


def _d(x):
    return x if isinstance(x, D) else D(str(x))


class Contract:
    __slots__ = ('name', 'expiry', 'payout')

    def __init__(self, name, expiry, payout):
        self.name, self.expiry, self.payout = name, expiry, tuple(_d(p) for p in payout)
        if not self.payout:
            raise ValueError('contract needs at least one state')


class Leg:
    """An ACTUAL fill (or an aggregate of fills): qty contracts at total all-in cost (fees included)."""
    __slots__ = ('contract', 'qty', 'cost')

    def __init__(self, contract, qty, cost):
        self.contract, self.qty, self.cost = contract, _d(qty), _d(cost)


class Order:
    """An outstanding or candidate order (MODELED). kind 'maker': rests at `price`. kind 'taker': walks `depth`
    = [(price, size), ...] (executable opposite levels) up to the marketable-limit `price` (None = no limit);
    book_age_s = age of the book the depth was read from."""
    __slots__ = ('contract', 'qty', 'kind', 'price', 'depth', 'book_age_s')

    def __init__(self, contract, qty, kind='maker', price=None, depth=None, book_age_s=None):
        if kind not in ('maker', 'taker'):
            raise ValueError('kind')
        if kind == 'maker' and price is None:
            raise ValueError('maker order needs a limit price')
        self.contract, self.qty, self.kind = contract, _d(qty), kind
        self.price = None if price is None else _d(price)
        self.depth = None if depth is None else sorted((_d(p), _d(s)) for p, s in depth)
        self.book_age_s = book_age_s


def binary_contracts(expiry, yes='YES', no='NO'):
    """-> (yes, no). State 0 = yes wins, state 1 = no wins."""
    return Contract(yes, expiry, (1, 0)), Contract(no, expiry, (0, 1))


def ladder_contracts(strikes, expiry):
    """-> {('YES', k): Contract, ('NO', k): Contract} over N + 1 interval states (see module docstring).
    Duplicate / non-increasing (overlapping) strikes are rejected."""
    ks = [_d(k) for k in strikes]
    if not ks or any(b <= a for a, b in zip(ks, ks[1:])):
        raise ValueError('strikes must be strictly increasing (duplicate/overlapping strikes rejected)')
    n = len(ks)
    out = {}
    for k in range(n):
        out[('YES', k)] = Contract('YES@%s' % ks[k], expiry, [1 if i >= k + 1 else 0 for i in range(n + 1)])
        out[('NO', k)] = Contract('NO@%s' % ks[k], expiry, [1 if i <= k else 0 for i in range(n + 1)])
    return out


# ------------------------------------------------------------------------------------------------ fees
def no_fee(fills, kind):
    return ZERO


def theta_fee(theta, maker_theta=0):
    """fee = theta * sum(q * p * (1 - p)) over the order's fills, banker's-rounded to the cent PER ORDER."""
    th = {'taker': _d(theta), 'maker': _d(maker_theta)}

    def fee(fills, kind):
        raw = th[kind] * sum((q * p * (1 - p) for p, q in fills), ZERO)
        return raw.quantize(CENT, rounding=ROUND_HALF_EVEN)
    return fee


def linear_fee(maker_rate=0, taker_rate=0):
    """fee = rate * sum(q * p * (1 - p)), NOT rounded: the per-contract venue feeCoefficient model the sports
    (pmus_rn1_replica.fee) and BTC5m (Params.taker_fee_coef) lanes already use, so costs match those lanes."""
    th = {'taker': _d(taker_rate), 'maker': _d(maker_rate)}

    def fee(fills, kind):
        return th[kind] * sum((q * p * (1 - p) for p, q in fills), ZERO)
    return fee


# ------------------------------------------------------------------------------------------------ payoff
def _check(contracts):
    cs = list(contracts)
    if len({c.expiry for c in cs}) > 1:
        raise ValueError('EXPIRY_MISMATCH')
    if len({len(c.payout) for c in cs}) > 1:
        raise ValueError('STATE_MISMATCH')
    return len(cs[0].payout) if cs else 0


def payoff_vector(legs, n_states=None):
    """Net payoff per settlement state of ACTUAL legs: sum(qty * payout[state]) - sum(all-in cost)."""
    legs = list(legs)
    n = _check(l.contract for l in legs) or (n_states or 0)
    cost = sum((l.cost for l in legs), ZERO)
    return tuple(sum((l.qty * l.contract.payout[i] for l in legs), ZERO) - cost for i in range(n))


def floor(vec):
    """Minimum net payoff across states (0 for an empty vector)."""
    return min(vec) if vec else ZERO


def executable_depth(order):
    """Total displayed size within the order's marketable limit (taker); the order qty for a maker."""
    if order.kind == 'maker':
        return order.qty
    return sum((s for p, s in order.depth or [] if order.price is None or p <= order.price), ZERO)


def fill(order, qty, fee_fn=no_fee):
    """MODELED fill of `qty` -> (filled, all-in cost, worst price touched or None). Maker: all of qty at the
    limit. Taker: walk the depth levels within the limit; filled may be less than qty."""
    qty = _d(qty)
    if qty <= 0:
        return ZERO, ZERO, None
    if order.kind == 'maker':
        fills = [(order.price, qty)]
    else:
        fills, left = [], qty
        for p, s in order.depth or []:
            if left <= 0 or (order.price is not None and p > order.price):
                break
            q = min(left, s)
            if q > 0:
                fills.append((p, q))
                left -= q
    got = sum((q for _, q in fills), ZERO)
    if got <= 0:
        return ZERO, ZERO, None
    cost = sum((p * q for p, q in fills), ZERO) + fee_fn(fills, order.kind)
    return got, cost, fills[-1][0]


def after_fill(legs, order, qty, fee_fn=no_fee):
    """MODELED: legs plus the modelled fill of qty (unfillable remainder dropped)."""
    got, cost, _ = fill(order, qty, fee_fn)
    return list(legs) + ([Leg(order.contract, got, cost)] if got > 0 else [])


def _grid(order, increment, q_max=None):
    inc = _d(increment)
    top = min(order.qty, executable_depth(order))
    if q_max is not None:
        top = min(top, _d(q_max))
    return [inc * k for k in range(1, int(top // inc) + 1)]


def floor_by_quantity(legs, order, fee_fn=no_fee, increment=1, q_max=None):
    """MODELED: [(qty, floor, vector, all-in cost, worst price)] for every increment multiple up to
    min(order.qty, executable depth, q_max), holding the existing legs fixed."""
    legs = list(legs)
    _check([l.contract for l in legs] + [order.contract])
    out = []
    for q in _grid(order, increment, q_max):
        got, cost, px = fill(order, q, fee_fn)
        vec = payoff_vector(legs + [Leg(order.contract, got, cost)])
        out.append((q, floor(vec), vec, cost, px))
    return out


def profitable_interval(legs, order, fee_fn=no_fee, increment=1, q_max=None, threshold=0):
    """MODELED: the increment-multiple quantities of the candidate whose resulting floor is > threshold, for the
    fixed inventory. Cent-rounded fees can make the set non-contiguous, so the set itself is returned."""
    qs = [q for q, f, _, _, _ in floor_by_quantity(legs, order, fee_fn, increment, q_max) if f > _d(threshold)]
    inc = _d(increment)
    return dict(quantities=qs, lo=qs[0] if qs else None, hi=qs[-1] if qs else None,
                contiguous=all(b - a == inc for a, b in zip(qs, qs[1:])), basis=MODELED)


def best_floor_quantity(legs, order, fee_fn=no_fee, increment=1, q_max=None):
    """MODELED: the quantity (0 allowed; smallest on ties) that maximizes the floor, with the marketable-limit
    price it needs (worst level touched)."""
    legs = list(legs)
    f0 = floor(payoff_vector(legs, len(order.contract.payout)))
    best = dict(qty=ZERO, floor=f0, vector=payoff_vector(legs, len(order.contract.payout)), cost=ZERO,
                limit_price=None)
    for q, f, vec, cost, px in floor_by_quantity(legs, order, fee_fn, increment, q_max):
        if f > best['floor']:
            best = dict(qty=q, floor=f, vector=vec, cost=cost, limit_price=px)
    best.update(floor_now=f0, basis=MODELED if best['qty'] > 0 else GUARANTEED)
    return best


def max_admissible_price(legs, contract, qty, fee_fn=no_fee, kind='maker', tick='0.01', threshold=0,
                         lo='0.01', hi='0.99'):
    """MODELED: the highest tick price at which buying exactly qty of `contract` (all at that price) leaves the
    floor > threshold, for the fixed inventory; None when no tick price does."""
    tick, p, lo, thr = _d(tick), _d(hi), _d(lo), _d(threshold)
    legs = list(legs)
    while p >= lo:
        o = Order(contract, qty, kind, p, depth=[(p, qty)] if kind == 'taker' else None)
        got, cost, _ = fill(o, qty, fee_fn)
        if floor(payoff_vector(legs + [Leg(contract, got, cost)])) > thr:
            return p
        p -= tick
    return None


# ------------------------------------------------------------------------------------------------ scenarios
def scenarios(legs, orders, fee_fn=no_fee, increment=1, max_scenarios=4096):
    """MODELED fill outcomes of outstanding / candidate orders: every combination of per-order fills on the
    increment grid 0..min(qty, executable depth) (plus the exact maximum). When the grid exceeds max_scenarios
    only the vertices (nothing / maximum per order) are enumerated and exhaustive=False."""
    legs, orders = list(legs), list(orders)
    n = _check([l.contract for l in legs] + [o.contract for o in orders])
    inc = _d(increment)
    grids = []
    for o in orders:
        top = min(o.qty, executable_depth(o))
        g = [ZERO] + [inc * k for k in range(1, int(top // inc) + 1)]
        if top > g[-1]:
            g.append(top)
        grids.append(g)
    size = 1
    for g in grids:
        size *= len(g)
    exhaustive = size <= max_scenarios
    if not exhaustive:
        grids = [[g[0], g[-1]] if len(g) > 1 else g for g in grids]
    # PURE PERFORMANCE (dev/l5-latency-bench): fill() is pure, so each (order, grid qty) is filled once
    # instead of once per combination. Same legs in the same order -> identical vectors and floors.
    memo = []
    for o, g in zip(orders, grids):
        m = {}
        for q in g:
            got, cost, _ = fill(o, q, fee_fn)
            m[q] = Leg(o.contract, got, cost) if got > 0 else None
        memo.append(m)
    out = []
    for combo in product(*grids):
        ls = list(legs)
        for m, q in zip(memo, combo):
            leg = m[q]
            if leg is not None:
                ls.append(leg)
        vec = payoff_vector(ls, n)
        out.append(dict(fills=combo, vector=vec, floor=floor(vec)))
    fl = [s['floor'] for s in out]
    return dict(outcomes=out, worst_floor=min(fl), best_floor=max(fl), exhaustive=exhaustive, basis=MODELED)


def guard(legs, outstanding, candidate, fee_fn=no_fee, increment=1, capital_cap=None, loss_cap=None,
          max_position=None, max_book_age_s=None, max_scenarios=4096):
    """Admission check for a NEW order next to the actual legs and the outstanding orders.
    -> dict(accept, reasons, secured_floor [GUARANTEED], worst_floor_modeled [MODELED or None], executable_qty).
    Reasons: EXPIRY_MISMATCH, STATE_MISMATCH, BAD_QUANTITY_INCREMENT, STALE_BOOK, NO_EXECUTABLE_DEPTH,
    EXCEEDS_EXECUTABLE_DEPTH, INVENTORY_LIMIT, CAPITAL_CAP, LOSS_CAP, LOWERS_SECURED_FLOOR.
    max_position: a number (every contract) or {contract name: limit}. No reason is ever waived by EV/reward."""
    legs, outstanding = list(legs), list(outstanding)
    res = dict(accept=False, reasons=[], secured_floor=None, worst_floor_modeled=None, executable_qty=None,
               secured_basis=GUARANTEED, modeled_basis=MODELED)
    cs = [l.contract for l in legs] + [o.contract for o in outstanding] + [candidate.contract]
    if len({c.expiry for c in cs}) > 1:
        res['reasons'].append('EXPIRY_MISMATCH')
    if len({len(c.payout) for c in cs}) > 1:
        res['reasons'].append('STATE_MISMATCH')
    if res['reasons']:
        return res
    n = len(candidate.contract.payout)
    secured = floor(payoff_vector(legs, n))
    res['secured_floor'] = secured
    inc = _d(increment)
    if candidate.qty <= 0 or candidate.qty % inc != 0:
        res['reasons'].append('BAD_QUANTITY_INCREMENT')
    ex = executable_depth(candidate)
    res['executable_qty'] = min(ex, candidate.qty)
    if candidate.kind == 'taker':
        if max_book_age_s is not None and (candidate.book_age_s is None or candidate.book_age_s > max_book_age_s):
            res['reasons'].append('STALE_BOOK')
        if ex <= 0:
            res['reasons'].append('NO_EXECUTABLE_DEPTH')
        elif ex < candidate.qty:
            res['reasons'].append('EXCEEDS_EXECUTABLE_DEPTH')
    orders = outstanding + [candidate]
    if max_position is not None:
        pos = {}
        for l in legs:
            pos[l.contract.name] = pos.get(l.contract.name, ZERO) + l.qty
        for o in orders:
            pos[o.contract.name] = pos.get(o.contract.name, ZERO) + o.qty
        lim = max_position.get(candidate.contract.name) if isinstance(max_position, dict) else max_position
        if lim is not None and pos[candidate.contract.name] > _d(lim):
            res['reasons'].append('INVENTORY_LIMIT')
    if capital_cap is not None:
        cap = sum((l.cost for l in legs), ZERO)
        for o in orders:
            cap += fill(o, o.qty, fee_fn)[1] if o.kind == 'taker' else o.price * o.qty + fee_fn(
                [(o.price, o.qty)], 'maker')
        if cap > _d(capital_cap):
            res['reasons'].append('CAPITAL_CAP')
    if secured > 0 or loss_cap is not None:
        sc = scenarios(legs, orders, fee_fn, increment, max_scenarios)
        res['worst_floor_modeled'] = sc['worst_floor']
        if secured > 0 and sc['worst_floor'] < secured:
            res['reasons'].append('LOWERS_SECURED_FLOOR')
        if loss_cap is not None and -sc['worst_floor'] > _d(loss_cap):
            res['reasons'].append('LOSS_CAP')
    res['accept'] = not res['reasons']
    return res


def marginal_economics(legs, order, qty, fee_fn=no_fee, state_probs=None, reward=0):
    """SEPARATE economics of a modelled fill: marginal expected value under caller-supplied state probabilities
    and a caller-supplied reward estimate. Neither is ever credited to the floor: floor_after is the payoff
    floor of the modelled fill alone."""
    legs = list(legs)
    n = len(order.contract.payout)
    v0 = payoff_vector(legs, n)
    v1 = payoff_vector(after_fill(legs, order, qty, fee_fn), n)
    ev = None
    if state_probs is not None:
        pr = [_d(p) for p in state_probs]
        if len(pr) != n or abs(sum(pr, ZERO) - 1) > D('1e-9'):
            raise ValueError('state_probs must cover every state and sum to 1')
        ev = sum((p * (b - a) for p, a, b in zip(pr, v0, v1)), ZERO)
    return dict(marginal_ev=ev, reward_modeled=_d(reward), floor_before=floor(v0), floor_after=floor(v1),
                credited_to_floor=False, basis=MODELED)
