"""Controller-in-the-loop simulator (CLS) for BTC5m opening plans, on the logged STEP books of the live windows.

The RELEASE controller `decide()` (imported read-only from a checkout) is stepped on every logged STEP of a
window (the lane's own decision clock, ~5.5 s) with the simulated inventory and resting orders. Nothing here
is shadow, live or realized: every figure is a REPLAY counterfactual priced at the venue outcome.

Fill model, calibrated on the 1,908 ACTUAL order attempts of the same windows (fillcal.py):
  * an order placed at STEP k can fill from STEP k+1 on; a cancelled order can still fill at the next STEP
    (cancel->ack 0.17 s median, 0.30 s p99, against ~5.5 s STEPs);
  * our level CLEARED from a book that displays us (own bid < price or own ask <= price): the order fills in
    full at its limit, EXCEPT that an order placed at the touch is dead (post-only rejected / not live) with
    the measured probability (0.497 when cleared on the next STEP, 0.386 later); deeper orders 0.064;
    orders improving the touch 0;
  * not cleared: per-STEP fill hazard by queue position measured on the same attempts
    (TOUCH 0.234, 1 tick behind 0.220, 2-4 behind 0.162, 5+ behind 0.021);
  * crossing (completion-only taker) orders: fill at the next STEP's own ask if <= limit, fee 0.11 p(1-p) q
    (the venue charged 0 on our tiny takers: the fee is conservative);
  * maker fee 0, no rebate, no reward (none source-confirmed for BTC5m);
  * at most 50 submissions per window; no decisions at t >= 270 s (the controller's own cutoff); every order
    is cancelled at the first STEP at t >= 280 s.
Randomness (rejection, queue hazards) is drawn from a per-(window, seed) generator shared by all plans, so
plans are compared on common random numbers.

Optional in-position correction: CLS_POS_HAZ_MULT (default 1.0, the model above unchanged) scales the
not-cleared queue hazard of orders resting while the window holds inventory; CLS_POS_DEAD_MULT (default 1.0)
scales their dead-on-clear probability.

A PLAN overrides the controller's parameters only while the inventory is FLAT (the opening plan); once any
contract is held the LIVE parameters apply unchanged. HOLD places nothing.
"""
import json, os, random, sys
from decimal import Decimal as D
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import ctl, data  # noqa: E402

f = data.f
TICK = 0.01
DEAD_TOUCH_NEXT, DEAD_TOUCH_LATER, DEAD_DEEP = 0.497, 0.386, 0.064
JOINT_BC = (0.437, 0.385, 0.178)    # opening legs, one side cleared / other behind: none, one, both
HAZ_RAW = {'TOUCH': 0.234, 'B1': 0.220, 'B2_4': 0.162, 'B5': 0.021}
#: the raw hazards are measured over every placed order, 32.5% of which the venue rejected (post-only);
#: the simulator applies them to LIVE orders, so they are scaled by 1 / (1 - LIVE_SCALE_REJ)
LIVE_SCALE_REJ = float(os.environ.get('CLS_REJ', '0.325'))
HAZ = {k: min(1.0, v / (1 - LIVE_SCALE_REJ)) for k, v in HAZ_RAW.items()}
#: IN-POSITION FILL CORRECTION (2026-12-06, default 1.0 = the original model). The original CLS deploys
#: 12% less capital per window than the live windows did (0.1518 vs 0.1728) and fills 5.8 vs 7.9 times
#: per window; the opening outcome is calibrated separately (JOINT_BC), so the shortfall is in position.
#: This multiplies the NOT-CLEARED queue hazard of orders resting while the window holds inventory; it is
#: calibrated on the LIVE plan only (open_offset/calibrate_pos.py), never on a treatment's outcome.
POS_HAZ_MULT = float(os.environ.get('CLS_POS_HAZ_MULT', '1.0'))
#: ... and the probability that an in-position order whose level CLEARED was dead (default 1.0 = unchanged).
#: Lowering it adds the fills that come WITH the price moving through us (adversely selected), where raising
#: the queue hazard adds fills without that selection.
POS_DEAD_MULT = float(os.environ.get('CLS_POS_DEAD_MULT', '1.0'))
#: CONDITIONAL FILL MODEL (2026-12-06, default OFF = every rule above unchanged). CLS_FILL_MODEL=<json written by
#: scripts/l5_btc5m_eval/lifelines_fill/fillmodel.py> (or set_fill_model()) replaces the MAKER fill rules: a post-only
#: reject draw at placement by (role, touch/behind, thin queue), then a per-STEP fill hazard by (book state at our
#: price, first STEP after placement, role OPEN/EXTEND/COMPLETE by inventory geometry), fitted on train windows
#: only. The joint opening draw, dead-on-clear and the queue hazards are not used while it is on. Taker orders and
#: everything else are unchanged.
FM = None


def set_fill_model(model):
    """model: path / dict for lifelines_fill.fillmodel.Model, or None (off)."""
    global FM
    if model is None:
        FM = None
        return
    sys.path.insert(0, os.path.join(HERE, '..', 'lifelines_fill'))
    import fillmodel as _fm  # noqa: E402
    FM = _fm.Model(model)


if os.environ.get('CLS_FILL_MODEL'):
    set_fill_model(os.environ['CLS_FILL_MODEL'])
TAKER_FEE = 0.11
#: completion-only taker notional cap (the live campaigns' L5_BTC5M_TAKER_COMPLETION_MAX_USD). The CLS places
#: crossing orders only when the caller's params enable them (ctl.params(C, **ctl.TAKER_KW)).
TAKER_MAX_USD = 0.10
MAX_SUBS = 50
T_DECIDE_END, T_CANCEL = 270.0, 280.0


def own(bid, ask, side):
    return (bid, ask) if side == 'UP' else (round(1 - ask, 4), round(1 - bid, 4))


def simulate(C, P_live, P_open, steps, up_won, seed, hold=False, log=None, policy=None):
    """-> dict(net, capital, fills, outcome, open_legs, ...)."""
    rng = random.Random(seed)
    pos = {'UP': 0.0, 'DOWN': 0.0}
    cost = {'UP': 0.0, 'DOWN': 0.0}
    fees = 0.0
    rest = []          # live resting maker orders
    dying = []         # (order, last step index at which it can still fill)
    ioc = []
    subs = nid = 0
    last_px = {}
    open_fills = []    # fills while the opening plan was in force: (side, qty, px)
    fill_log = []      # every fill: (step, role at placement, side, qty, px)
    fill_lags = []     # every fill: STEPs from placement to the fill STEP (1 = first STEP after placement)
    first_fill_k = None
    n_fills = 0
    rec = {'maker_sent': 0, 'taker_sent': 0, 'filled_qty': '0', 'filled_usd': '0', 'first_age_s': None,
           'campaign': {'episodes': 0, 'locked_loss_usd': '0', 'expected_cost_usd': '0'}}
    acts = []
    for k, r in enumerate(steps):
        t = f(r['t'])
        bid, ask = f(r['bid']), f(r['ask'])
        book_ok = bid is not None and ask is not None and 0 < bid < ask < 1
        flat_before = pos['UP'] <= 1e-9 and pos['DOWN'] <= 1e-9

        def do_fill(o, px, fee=0.0):
            nonlocal fees, n_fills, first_fill_k
            pos[o['side']] += o['qty']
            cost[o['side']] += o['qty'] * px
            fees += fee
            n_fills += 1
            last_px[o['side']] = px
            if o.get('open'):
                open_fills.append((o['side'], o['qty'], px))
            fill_log.append((k, o.get('role'), o['side'], o['qty'], px))
            fill_lags.append(k - o['live'] + 1)
            if first_fill_k is None:
                first_fill_k = k
            if o.get('reason') == 'STRADDLE_RECOVERY':
                rec['filled_qty'] = str(D(rec['filled_qty']) + D('%.6f' % o['qty']))
                rec['filled_usd'] = str(D(rec['filled_usd']) + D('%.8f' % (o['qty'] * px)))
        # ---- fills at this snapshot
        joint = None
        if book_ok and flat_before and FM is None:
            # opening phase: JOINT draw when one side's level cleared and the other is behind (open_joint.py)
            stt = {}
            for o in rest:
                if o['live'] > k:
                    continue
                b, a = own(bid, ask, o['side'])
                sx = 'C' if (b < o['px'] - 1e-9 or a <= o['px'] + 1e-9) else ('T' if abs(b - o['px']) < 1e-9 else 'B')
                stt[o['side']] = min(stt.get(o['side'], 'Z'), sx)
            if len(stt) == 2 and sorted(stt.values()) == ['B', 'C']:
                u = rng.random()
                csd = 'UP' if stt['UP'] == 'C' else 'DOWN'
                joint = set() if u < JOINT_BC[0] else ({csd} if u < JOINT_BC[0] + JOINT_BC[1] else {'UP', 'DOWN'})
        if book_ok:
            done_sides = set()
            for o, last_k in [(o, None) for o in list(rest)] + list(dying):
                if o['live'] > k or (last_k is not None and k > last_k):
                    continue
                b, a = own(bid, ask, o['side'])
                px = o['px']
                if joint is not None and o in rest:
                    if o['side'] in joint and o['side'] not in done_sides:
                        do_fill(o, px)
                        done_sides.add(o['side'])
                        rest.remove(o)
                    elif b < px - 1e-9 or a <= px + 1e-9:
                        rest.remove(o)                # its level cleared without our fill: dead
                    continue
                if FM is not None and not o.get('taker'):
                    if b < px - 1e-9 or a <= px + 1e-9:
                        st = 'CLEARED'
                    else:
                        g_ = round((b - px) / TICK)
                        st = 'TOUCH' if g_ <= 0 else ('B1' if g_ == 1 else ('B2_4' if g_ <= 4 else 'B5'))
                    if rng.random() >= FM.hazard(st, k == o['live'], o.get('geo') or 'EXTEND'):
                        continue
                    do_fill(o, px)
                elif b < px - 1e-9 or a <= px + 1e-9:
                    if o['d'] == 0:
                        pdead = DEAD_TOUCH_NEXT if k == o['live'] else DEAD_TOUCH_LATER
                    else:
                        pdead = 0.0 if o['d'] < 0 else DEAD_DEEP
                    if not flat_before:
                        pdead *= POS_DEAD_MULT
                    dead = rng.random() < pdead
                    if not dead:
                        do_fill(o, px)
                else:
                    gap = round((b - px) / TICK)
                    h = HAZ['TOUCH'] if gap <= 0 else (HAZ['B1'] if gap == 1 else (HAZ['B2_4'] if gap <= 4 else HAZ['B5']))
                    if not flat_before:
                        h = min(1.0, h * POS_HAZ_MULT)
                    if rng.random() >= h:
                        continue
                    do_fill(o, px)
                if o in rest:
                    rest.remove(o)
                dying = [(x, u) for x, u in dying if x is not o]
            for o in list(ioc):
                a = own(bid, ask, o['side'])[1]
                if a <= o['px'] + 1e-9:
                    do_fill(o, a, TAKER_FEE * a * (1 - a) * o['qty'])
                ioc.remove(o)
        dying = [(x, u) for x, u in dying if u > k]
        if t >= T_CANCEL:
            dying += [(o, k + 1) for o in rest]
            rest = []
            continue
        if hold or not book_ok or r['armed'] != 'True' or t >= T_DECIDE_END:
            continue
        flat = pos['UP'] <= 1e-9 and pos['DOWN'] <= 1e-9
        P = P_open if flat else P_live
        inv = {s: {'qty': '%.6f' % pos[s], 'cost': '%.8f' % cost[s]} for s in pos}
        rs = [{'id': o['id'], 'side': o['side'], 'price': D('%.2f' % o['px']), 'qty': D('%.2f' % o['qty']),
               'age_s': t - o['t0'], 'reason': o['reason']} for o in rest]
        rs += [{'id': o['id'], 'side': o['side'], 'price': D('%.2f' % o['px']), 'qty': D('%.2f' % o['qty']),
                'age_s': t - o['t0'], 'reason': o['reason'], 'cancel_pending': True} for o, _u in dying]
        book = {'bid': r['bid'], 'ask': r['ask'], 'age_s': f(r['stream_age_s']) or 0.05,
                'bid_shares': r['bid_shares'], 'ask_shares': r['ask_shares']}
        out = C.decide(book=book, t_in_window_s=t, inventory=inv, resting=rs, params=P, p_up=None,
                       recovery_history=rec, last_fill_px={s: '%.2f' % v for s, v in last_px.items()})
        if policy is not None:
            #: an overlay on the controller's output (extension-reallocation study): it may remove PLACE orders,
            #: add its own post-only buys (reason XR_*) and cancel its own resting orders. None = unchanged.
            out = policy(out, dict(k=k, t=t, flat=flat, pos=dict(pos), cost=dict(cost), rest=list(rest),
                                   dying=[o for o, _u in dying], fill_log=fill_log, book=book, bid=bid, ask=ask))
        placed = []
        for o in out['orders']:
            if o.get('op') == 'CANCEL':
                for x in [x for x in rest if x['id'] == o['id']]:
                    rest.remove(x)
                    dying.append((x, k + 1))
            elif o.get('op', 'PLACE') == 'PLACE' and o.get('intent', 'BUY') == 'BUY':
                if subs >= MAX_SUBS:
                    continue
                subs += 1
                nid += 1
                side, px, q = o['side'], float(o['price']), float(o['qty'])
                b, a = own(bid, ask, side)
                _ps = (out.get('evaluation') or {}).get('payoff_sizing') or {}
                role = (o['reason'] if str(o.get('reason') or '').startswith('XR') else
                        'OPEN' if flat else 'REC' if o.get('reason') == 'STRADDLE_RECOVERY'
                        else ((_ps.get(side) or {}).get('why') if isinstance(_ps.get(side), dict) else None) or 'OTHER')
                x = dict(id='s%d' % nid, side=side, px=px, qty=q, live=k + 1, t0=t, reason=o.get('reason'),
                         d=round((b - px) / TICK), open=flat, role=role)
                if o.get('reason') == 'STRADDLE_RECOVERY':
                    rec['maker_sent'] += 1
                    rec['first_age_s'] = rec['first_age_s'] if rec['first_age_s'] is not None else 0.0
                if o.get('post_only', True):
                    if px >= a - 1e-9:
                        continue                      # would cross: post-only rejected
                    if FM is not None:
                        o_ = 'DOWN' if side == 'UP' else 'UP'
                        x['geo'] = 'OPEN' if flat else ('COMPLETE' if pos[side] < pos[o_] - 1e-9 else 'EXTEND')
                        if rng.random() < FM.p_reject(x['geo'], x['d'], f(r['bid_shares'] if side == 'UP' else r['ask_shares'])):
                            placed.append((side, '%.2f' % px, '%.2f' % q, o.get('reason')))
                            continue                  # venue post-only reject (modelled): never rests
                    rest.append(x)
                else:
                    #: the executor's completion-taker gate (l5_btc5m_execution.taker_completion_refusal),
                    #: emulated: a held basis on the other side, worst = max(own ask + 1 tick, limit), pair
                    #: profitable at the 0.11 fee coefficient with the 0.01 margin, notional <= the cap, depth.
                    o_ = 'DOWN' if side == 'UP' else 'UP'
                    if pos[o_] <= 1e-9:
                        continue
                    basis = cost[o_] / pos[o_]
                    worst = max(a + TICK, px)
                    shares = f(r['ask_shares'] if side == 'UP' else r['bid_shares'])
                    if (worst >= 1 or basis + worst + TAKER_FEE * worst * (1 - worst) > 1 - 0.01 + 1e-12
                            or worst * q > TAKER_MAX_USD + 1e-12 or shares is None or shares < q):
                        continue
                    x['role'] = 'TAKER'
                    ioc.append(x)
                placed.append((side, '%.2f' % px, '%.2f' % q, o.get('reason')))
        if rec['first_age_s'] is not None:
            rec['first_age_s'] = float(rec['first_age_s']) + 0.0
        acts.append((k, flat, out['action'], out['why'], tuple(placed)))
    net = (pos['UP'] if up_won else pos['DOWN']) - cost['UP'] - cost['DOWN'] - fees
    capital = cost['UP'] + cost['DOWN'] + fees
    ou = sum(q for s, q, p in open_fills if s == 'UP')
    od = sum(q for s, q, p in open_fills if s == 'DOWN')
    outcome = 'NONE' if not open_fills else ('BOTH' if ou > 1e-9 and od > 1e-9 else ('UP_ONLY' if ou > 0 else 'DOWN_ONLY'))
    mq = min(pos['UP'], pos['DOWN'])
    au = cost['UP'] / pos['UP'] if pos['UP'] > 1e-9 else 0.0
    ad = cost['DOWN'] / pos['DOWN'] if pos['DOWN'] > 1e-9 else 0.0
    matched = mq * (1 - au - ad) if mq > 1e-9 else 0.0
    if log is not None:
        log.extend(acts)
    open_sent = sum(1 for _k, fl, _a, _w, pl in acts if fl for x in pl if x[3] == 'STRADDLE_LEG')
    return dict(net=net, capital=capital, fills=n_fills, outcome=outcome, matched=matched,
                open_sent=open_sent, open_filled=len(open_fills), mq=mq, resid_qty=abs(pos['UP'] - pos['DOWN']),
                open_px=[p for _s, _q, p in open_fills], fill_log=fill_log,
                residual=net - matched + fees, fees=fees, open_capital=sum(q * p for _s, q, p in open_fills),
                first_fill_k=first_fill_k, subs=subs, fill_lags=fill_lags)


def windows():
    FW, STEPS, WIN, UPW = data.load()
    return FW, STEPS, WIN, UPW
