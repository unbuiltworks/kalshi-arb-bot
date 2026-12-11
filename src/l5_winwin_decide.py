"""Win-Win decision step over ALREADY-ADMITTED candidate orders (pure; stdlib + src.l5_payoff_optimizer; no I/O).

Shared, byte-identical, by the sports RN1 lane (PMUS_WINWIN_DECIDE) and the BTC5m controller
(L5_BTC5M_WINWIN_DECIDE). Each lane maps its own state into `decide()` and applies the result. Both flags are
default OFF; with the flag off the lane never calls this module.

WHAT IT DOES. For each candidate BUY (in the order given) it evaluates the FULL settlement payoff vector of the
whole inventory (actual fills at their booked all-in cost) plus every outstanding and uncertain order (each may
fill anywhere from 0 to its whole remaining quantity -- modeled worst case) plus the candidates already kept,
and then decides KEEP / SHRINK / REPRICE (lower only) / DROP. It can never add an order, raise a price, raise a
quantity, or turn a maker order into a taker: every existing gate of the lane stays in front and unchanged.

  * opening / extension (role != complete): needs a conservative fair band. The marginal trading EV of the
    fill is computed with the side's LEAST favourable fair (YES vs fair_yes_lo, NO vs fair_yes_hi), fees
    included. EV <= min_ev -> try lower venue-valid prices (at most max_reprice_ticks) -> else DROP.
    Asymmetric accumulation is allowed: there is NO pairing requirement and NO freeze at a positive floor.
  * completion (role == complete): passed through unchanged unless selective_completion is on (default OFF,
    pending owner approval); when on, it is kept only when its fee-inclusive pair cost against the held
    average is <= completion_pair_cap (default 1) and then at the floor-maximising quantity <= its own
    quantity (fee- and depth-aware via the optimizer), else dropped.
  * reward: `credited_reward_usd` x reward_weight (default 0) is reported as a SEPARATE labelled term. It is
    never added to the trading EV used for the decision, so a reward can never by itself justify an add.
  * settlement semantics: 'binary' (YES/NO) and 'binary_void_half' (YES/NO plus a void state paying 0.5/0.5)
    are supported. Venue rules (checked 2026-12-07): sports moneylines void to the LAST FAIR MARKET PRICE
    (older markets 50-50) and BTC5m ties settle Up; both are convex combinations of the binary states, so
    'binary' bounds every floor for them. Anything else (multi-outcome groups, pushes with unknown payout, unknown) fails closed:
    every candidate is dropped, completions included.
  * optional risk policies, both OFF by default: floor_min_usd (worst modeled floor after all outstanding
    fills must stay >= it) and keep_secured_floor (never lower a secured positive floor). The latter is the
    rejected "floor guard" and must not be described as a profit rule.

No accumulation rule here is established by settled evidence; this is a decision step, not a validated rule.
"""
from decimal import Decimal as D, ROUND_DOWN

from src import l5_payoff_optimizer as O

ZERO, ONE = D(0), D(1)
SUPPORTED = ('binary', 'binary_void_half')
DEFAULTS = dict(reward_weight='0', min_ev_usd='0', selective_completion=False, max_reprice_ticks=2,
                floor_min_usd=None, keep_secured_floor=False, single_action=False, void_prob='0',
                completion_pair_cap='1')
SIDES = ('YES', 'NO')


def _d(x):
    return x if isinstance(x, D) else D(str(x))


def contracts_for(semantics):
    if semantics == 'binary':
        return {'YES': O.Contract('YES', 'E', (1, 0)), 'NO': O.Contract('NO', 'E', (0, 1))}
    if semantics == 'binary_void_half':
        h = D('0.5')
        return {'YES': O.Contract('YES', 'E', (1, 0, h)), 'NO': O.Contract('NO', 'E', (0, 1, h))}
    return None


def _probs(semantics, p_yes, void_prob):
    if semantics == 'binary':
        return (p_yes, ONE - p_yes)
    v = _d(void_prob)
    return (p_yes * (ONE - v), (ONE - p_yes) * (ONE - v), v)


def _venue_valid(px, qty, tick, min_qty, qty_step, px_min):
    """(px, qty) floored onto the venue grid (never raised), or None when nothing valid remains."""
    px = (px / tick).to_integral_value(rounding=ROUND_DOWN) * tick
    qty = (qty / qty_step).to_integral_value(rounding=ROUND_DOWN) * qty_step
    if px < px_min or px >= ONE or qty < min_qty or qty <= 0:
        return None
    return px, qty


def decide(*, semantics, inventory, outstanding, candidates, fair_yes_lo=None, fair_yes_hi=None, tick='0.01',
           min_qty='1', qty_step=None, px_min=None, maker_fee_rate='0', credited_reward_usd=None, cfg=None,
           fair_fn=None):
    """fair_fn (default None = unchanged): optional callable (side, px) -> (P(YES) or None, info) that replaces the
    fair band for opening/extension candidates only, evaluated at each price tried (completions never use it).
    inventory {side: (qty, all-in cost)}; outstanding [{side, px, qty[, uncertain]}] (remaining quantities);
    candidates [{side, px, qty, role, ...}]. -> dict(kept=[candidate copies, possibly shrunk/lower-priced],
    decisions=[...], semantics_ok, label)."""
    k = dict(DEFAULTS, **(cfg or {}))
    tick, min_qty = _d(tick), _d(min_qty)
    qty_step = _d(qty_step) if qty_step is not None else min_qty
    px_min = _d(px_min) if px_min is not None else tick
    fee_fn = O.linear_fee(maker_rate=maker_fee_rate)
    out = dict(kept=[], decisions=[], semantics=semantics, semantics_ok=False,
               label='MODELED decision step; not a fill, not realized P&L')
    cons = contracts_for(semantics)
    if cons is None:
        for c in candidates:
            out['decisions'].append(dict(side=c.get('side'), action='drop', why='unsupported_settlement:%s'
                                         % semantics))
        return out
    out['semantics_ok'] = True
    legs = [O.Leg(cons[s], _d(q), _d(c)) for s, (q, c) in inventory.items() if _d(q) > 0]
    n = len(cons['YES'].payout)
    vec0 = O.payoff_vector(legs, n)
    secured = O.floor(vec0)
    out.update(vector_now=[str(x) for x in vec0], secured_floor=str(secured), basis_now=O.GUARANTEED)
    base_orders = [O.Order(cons[o['side']], _d(o['qty']), 'maker', _d(o['px']))
                   for o in outstanding if _d(o['qty']) > 0]
    kept_orders = []
    lo = None if fair_yes_lo is None else _d(fair_yes_lo)
    hi = None if fair_yes_hi is None else _d(fair_yes_hi)
    rw = _d(k['reward_weight'])
    for i, c in enumerate(candidates):
        side, role = c['side'], c.get('role')
        rec = dict(side=side, role=role, px_in=str(c['px']), qty_in=str(c['qty']))
        out['decisions'].append(rec)
        if side not in SIDES:
            rec.update(action='drop', why='unknown_side')
            continue
        vv = _venue_valid(_d(c['px']), _d(c['qty']), tick, min_qty, qty_step, px_min)
        if vv is None:
            rec.update(action='drop', why='venue_invalid')
            continue
        px, qty = vv
        others = base_orders + kept_orders
        if role == 'complete':
            if not k['selective_completion']:
                rec.update(action='keep', why='completion_passthrough', px=str(px), qty=str(qty))
                kept_orders.append(O.Order(cons[side], qty, 'maker', px))
                out['kept'].append(dict(c, px=px, qty=qty))
                continue
            oth = 'NO' if side == 'YES' else 'YES'
            oq, oc = inventory.get(oth, (ZERO, ZERO))
            if _d(oq) > 0:
                pair = _d(oc) / _d(oq) + px + fee_fn([(px, ONE)], 'maker')
                rec['pair_cost_all_in'] = str(pair)
                if pair > _d(k['completion_pair_cap']):
                    rec.update(action='drop', why='completion_pair_cost_above_cap')
                    continue
            best = O.best_floor_quantity(legs, O.Order(cons[side], qty, 'maker', px), fee_fn, qty_step, qty)
            if best['qty'] < min_qty or best['floor'] <= best['floor_now']:
                rec.update(action='drop', why='completion_not_floor_improving', floor_now=str(best['floor_now']))
                continue
            q2 = best['qty']
            rec.update(action='keep' if q2 == qty else 'shrink', why='completion_floor_max', px=str(px),
                       qty=str(q2), floor_after=str(best['floor']), basis=O.MODELED)
            kept_orders.append(O.Order(cons[side], q2, 'maker', px))
            out['kept'].append(dict(c, px=px, qty=q2))
            continue
        if fair_fn is None and (lo is None or hi is None or not (ZERO < lo <= hi < ONE)):
            rec.update(action='drop', why='no_conservative_fair')
            continue
        if fair_fn is None:
            p_yes = lo if side == 'YES' else hi
            probs = _probs(semantics, p_yes, k['void_prob'])
        choice = None
        for j in range(int(k['max_reprice_ticks']) + 1):
            p2 = px - tick * j
            if p2 < px_min:
                break
            if fair_fn is not None:
                p_yes, info = fair_fn(side, p2)
                rec['fcv'] = info
                if p_yes is None or not (ZERO < _d(p_yes) < ONE):
                    p_yes = None
                    break
                p_yes = _d(p_yes)
                probs = _probs(semantics, p_yes, k['void_prob'])
            order = O.Order(cons[side], qty, 'maker', p2)
            me = O.marginal_economics(legs, order, qty, fee_fn, state_probs=probs)
            if me['marginal_ev'] <= _d(k['min_ev_usd']):
                rec.setdefault('ev_tried', []).append([str(p2), str(me['marginal_ev'])])
                continue
            sc = O.scenarios(legs, others + [order], fee_fn, qty_step)
            wf = sc['worst_floor']
            if k['floor_min_usd'] is not None and wf < _d(k['floor_min_usd']):
                rec.setdefault('floor_tried', []).append([str(p2), str(wf)])
                continue
            if k['keep_secured_floor'] and secured > 0 and wf < secured:
                rec.setdefault('floor_tried', []).append([str(p2), str(wf)])
                continue
            choice = (p2, order, me, sc)
            break
        reward = (_d(credited_reward_usd) if credited_reward_usd is not None else ZERO) * rw
        rec['reward_term_usd'] = str(reward)
        rec['reward_label'] = 'credited-only, weight %s; NOT part of the decision EV' % rw
        if fair_fn is not None and p_yes is None:
            rec.update(action='drop', why='no_conservative_fair')
            continue
        if choice is None:
            rec.update(action='drop', why='no_positive_conservative_ev' if 'floor_tried' not in rec
                       else 'floor_policy')
            continue
        p2, order, me, sc = choice
        after = O.payoff_vector(O.after_fill(legs, order, qty, fee_fn), n)
        rec.update(action='keep' if p2 == px else 'reprice', why='conservative_ev_positive', px=str(p2),
                   qty=str(qty), ev_trading_usd=str(me['marginal_ev']), vector_after_full=[str(x) for x in after],
                   worst_floor_modeled=str(sc['worst_floor']), scenarios_exhaustive=sc['exhaustive'],
                   basis=O.MODELED, fair_used=str(p_yes))
        kept_orders.append(order)
        out['kept'].append(dict(c, px=p2, qty=qty, _ww_ev=me['marginal_ev']))
    if k['single_action'] and len(out['kept']) > 1:
        comp = [x for x in out['kept'] if x.get('role') == 'complete']
        best = comp[:1] or [max(out['kept'], key=lambda x: x.get('_ww_ev', ZERO))]
        for x in out['kept']:
            if x is not best[0]:
                out['decisions'].append(dict(side=x['side'], action='drop', why='single_action_not_best'))
        out['kept'] = best
    for x in out['kept']:
        x.pop('_ww_ev', None)
    return out


def propose(*, semantics, inventory, outstanding, admitted, touch, fair_yes_lo=None, fair_yes_hi=None,
            tick='0.01', min_qty='1', qty_step=None, px_min=None, maker_fee_rate='0', min_edge='0',
            pair_cap='1', completions=False):
    """PROPOSER (separate default-off lane flag). For each side the lane ADMITTED (`admitted`, after the
    filter), propose the highest venue-valid MAKER price p <= touch[side] (the side's best bid: never
    crossing) whose conservative EV per contract (fair - p - fee) exceeds min_edge, at the admitted quantity
    (never larger: the lane sized it under its caps). Completions are re-priced only with completions=True,
    to the highest p <= touch whose fee-inclusive pair cost vs the held average is <= pair_cap.
    Returns [dict(candidate, px=proposed, proposed_from=old px, why)] -- every proposal must still pass the
    lane's own gates (the caller re-validates; a raise it cannot re-validate is not made)."""
    tick, min_qty = _d(tick), _d(min_qty)
    qty_step = _d(qty_step) if qty_step is not None else min_qty
    px_min = _d(px_min) if px_min is not None else tick
    fee_fn = O.linear_fee(maker_rate=maker_fee_rate)
    if contracts_for(semantics) is None:
        return []
    lo = None if fair_yes_lo is None else _d(fair_yes_lo)
    hi = None if fair_yes_hi is None else _d(fair_yes_hi)
    out = []
    for c in admitted:
        side, role = c['side'], c.get('role')
        top = touch.get(side)
        if top is None:
            out.append(dict(c, why='propose:no_touch'))
            continue
        p = (_d(top) / tick).to_integral_value(rounding=ROUND_DOWN) * tick
        if role == 'complete':
            if not completions:
                out.append(dict(c, why='propose:completion_unchanged'))
                continue
            oth = 'NO' if side == 'YES' else 'YES'
            oq, oc = inventory.get(oth, (ZERO, ZERO))
            if _d(oq) <= 0:
                out.append(dict(c, why='propose:completion_unchanged'))
                continue
            avg = _d(oc) / _d(oq)
            while p >= px_min and avg + p + fee_fn([(p, ONE)], 'maker') > _d(pair_cap):
                p -= tick
        else:
            if lo is None or hi is None:
                out.append(dict(c, why='propose:no_conservative_fair'))
                continue
            fair = lo if side == 'YES' else ONE - hi
            while p >= px_min and fair - p - fee_fn([(p, ONE)], 'maker') <= _d(min_edge):
                p -= tick
        if p < px_min:
            out.append(dict(c, why='propose:none_feasible'))
            continue
        out.append(dict(c, px=p, proposed_from=c['px'], why='propose:highest_feasible_maker'))
    return out
