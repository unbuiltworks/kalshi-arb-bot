"""Offline joint-fill plan valuation. No order transport or controller wiring.

Scenario probabilities, fractional fills and conditional settlement probabilities
must be supplied by a causal model. No independence assumption or default edge.
Pending orders remain live until terminal confirmation, including cancel requests.
Prices are conservative all-in per-contract costs. No modeled rewards credited.
"""
from decimal import Decimal as D

Z, O = D(0), D(1)
SIDES = ('UP', 'DOWN')


def num(x):
    v = D(str(x))
    if not v.is_finite():
        raise ValueError('nonfinite input')
    return v


def unit(x):
    v = num(x)
    if not Z <= v <= O:
        raise ValueError('probability/fraction outside [0,1]')
    return v


def evaluate_plan(*, inventory, pending, additions, scenarios, limits):
    """Compare additions to no new orders on the SAME pending-fill paths.

    Orders: (side, all-in price, max qty). Inventory: side -> (qty, cost).
    Scenario: weight, p_up, fills (fractions for pending then additions).
    Limits: required side_cap, total_cap, unmatched_cap, loss_cap, optional floor.
    Returns exact Decimal metrics. Missing scenarios never imply positive EV.
    Cancellation is not modeled as certain: keep the order in pending.
    No market impact or future adaptive orders modeled.
    """
    inv = {s: tuple(map(num, inventory[s])) for s in SIDES}
    if any(q < Z or c < Z or (q == Z and c != Z) for q, c in inv.values()):
        raise ValueError('invalid inventory')
    orders = [(s, num(p), num(q)) for s, p, q in list(pending)+list(additions)]
    if len(orders) > 8 or any(s not in SIDES or p <= Z or q <= Z for s,p,q in orders):
        raise ValueError('invalid or too many orders')
    n = len(pending)
    caps = {k: num(limits[k]) for k in ('side_cap','total_cap','unmatched_cap','loss_cap')}
    if any(v < Z for v in caps.values()):
        raise ValueError('negative cap')

    def stress(os):
        q = {s: inv[s][0] for s in SIDES}
        c = {s: inv[s][1] for s in SIDES}
        for s,p,k in os:
            q[s] += k
            c[s] += p*k
        # Each settlement outcome is affine in each fill fraction. Choose
        # its adverse endpoint independently; this includes zero/partial fills.
        worst = min(inv[w][0]-sum(v[1] for v in inv.values()) +
                    sum(min(Z, (O if s == w else Z)*k-p*k) for s,p,k in os)
                    for w in SIDES)
        unmatched = {s: c[s]*max(Z, q[s]-inv[SIDES[1-SIDES.index(s)]][0])/q[s]
                     if q[s] else Z for s in SIDES}
        return c, worst, unmatched

    costs, floor, unmatched = stress(orders)
    _, base_floor, _ = stress(orders[:n])
    blocks = []
    if any(v > caps['side_cap'] for v in costs.values()): blocks.append('SIDE_CAP')
    if sum(costs.values()) > caps['total_cap']: blocks.append('TOTAL_CAP')
    if max(unmatched.values()) > caps['unmatched_cap']: blocks.append('UNMATCHED_CAP')
    if floor < -caps['loss_cap']: blocks.append('LOSS_CAP')
    if 'floor' in limits and floor < num(limits['floor']): blocks.append('LOCK_FLOOR')

    def payoff(os, fs):
        q = {s: inv[s][0] for s in SIDES}
        c = sum(v[1] for v in inv.values())
        for (s,p,k), f in zip(os, fs):
            q[s] += k*f
            c += p*k*f
        return q['UP']-c, q['DOWN']-c

    mass = delta = winwin = base_winwin = spend = Z
    for row in scenarios:
        w, p = unit(row['weight']), unit(row['p_up'])
        fs = tuple(map(unit, row['fills']))
        if len(fs) != len(orders): raise ValueError('fill vector length')
        a,b = payoff(orders,fs)
        x,y = payoff(orders[:n],fs[:n])
        mass += w
        delta += w*(p*(a-x)+(O-p)*(b-y))
        winwin += w*(min(a,b)>Z)
        base_winwin += w*(min(x,y)>Z)
        spend += w*sum(px*q*f for (_,px,q),f in zip(orders[n:],fs[n:]))
    if mass != O: raise ValueError('scenario weights must sum to 1')
    return {'incremental_ev':delta, 'expected_new_cost':spend,
            'winwin_probability':winwin, 'baseline_winwin_probability':base_winwin,
            'worst_after':floor, 'worst_before':base_floor,
            'committed_cost':sum(costs.values()), 'worst_unmatched':unmatched,
            'blocks':blocks, 'eligible_positive':not blocks and delta>Z}
