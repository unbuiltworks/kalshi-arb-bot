"""Extension-budget reallocation policies (pre-registration
reports/l5_btc5m_extension_reallocation_preregistration_20261206.md, section 5), as overlays on the controller's
output inside the CLS (`cls.simulate(..., policy=...)`).

CURRENT  unchanged.   SKIP  withhold every in-position TRAJECTORY_ADD leg.
XR       withhold an extension when its joint value is <= 0 or a reallocation of its dollars is worth more; spend the
         window budget B on the best (b) low-cost completion / (a) fresh acquisition with joint value > 0.
XRW      (diagnostic, not pre-registered) XR's withholding with no reallocation, to split XR into its parts.
RAND     XR's withholding, but B spent on a uniformly random eligible alternative (p = 0.3 per eligible STEP), capped
         at the dollars XR placed in the same window and seed (equal-capital control).
Joint values: src/l5_action_value.evaluate (completion/excess split) with the TRAIN tables of calib.py.
"""
import collections, math
from decimal import Decimal as D

XR_REASON = 'XR_ALT'
AGE_S = 240.0
T_ACQ_END = 240.0
PAIR_CAP = 0.96
LIMITS = {'side_cap_usd': D('0.30'), 'unmatched_cap_usd': D('0.10'), 'window_loss_usd': D('0.20')}
OTHER = {'UP': 'DOWN', 'DOWN': 'UP'}


def floor2(x):
    return math.floor(x * 100 + 1e-9) / 100


def models(AV, calib):
    base = dict(AV.DEFAULT_MODEL)
    base.update(maker_edge={0: '0'}, completion_edge=calib['completion_edge'])
    return (dict(base, continuation=calib['tables']['EXT']['continuation']),
            dict(base, continuation=calib['tables']['ACQ']['continuation']))


class Policy:
    def __init__(self, mode, AV, calib, rng=None, spend_cap=None):
        self.mode, self.AV, self.rng, self.cap = mode, AV, rng, spend_cap
        self.M_EXT, self.M_ACQ = models(AV, calib)
        self.withheld = 0.0
        self.placed_usd = 0.0
        self.n = collections.Counter()
        self.examples = []

    # ---------------------------------------------------------------- helpers
    def budget(self, ctx):
        live = sum(o['px'] * o['qty'] for o in ctx['rest'] + ctx['dying'] if o.get('reason') == XR_REASON)
        filled = sum(q * px for _k, role, _s, q, px in ctx['fill_log'] if role == XR_REASON)
        return max(0.0, self.withheld - live - filled)

    def ev(self, ctx, working, model, side, px, q, depth):
        inv = {s: (D('%.6f' % ctx['pos'][s]), D('%.8f' % ctx['cost'][s])) for s in ('UP', 'DOWN')}
        bk = ctx['book']
        book = {'bid': bk['bid'], 'ask': bk['ask'], 'bid_shares': bk.get('bid_shares'),
                'ask_shares': bk.get('ask_shares')}
        m = dict(model, maker_depths=[depth], qty_grid=['%.2f' % q])
        try:
            r = self.AV.evaluate(inv=inv, book=book, working=working, t=float(ctx['t']), limits=LIMITS,
                                 model=m, top=100)
        except Exception:                                   # noqa: BLE001
            return None
        if r.get('why'):
            return None
        for c in r.get('top') or ():
            if c['kind'] == 'MAKER' and c['side'] == side and abs(float(c['price']) - px) < 1e-9 \
                    and abs(float(c['qty']) - q) < 1e-9:
                return float(c['ev'])
        return None                                         # hard-blocked (infeasible) or not enumerated

    def own_bid_ask(self, ctx, side):
        b, a = ctx['bid'], ctx['ask']
        return (b, a) if side == 'UP' else (round(1 - a, 4), round(1 - b, 4))

    def alternatives(self, ctx, working, budget):
        pos, cost = ctx['pos'], ctx['cost']
        out = []
        if budget < 0.0001:
            return out
        h = 'UP' if pos['UP'] > pos['DOWN'] else 'DOWN'
        d = OTHER[h]
        gap = pos[h] - pos[d]
        if gap >= 0.01 - 1e-12:
            cover = sum(float(o['qty']) for o in working if o['side'] == d)
            need = gap - cover
            if need >= 0.01 - 1e-12 and pos[h] > 1e-9:
                havg = cost[h] / pos[h]
                bd, ad = self.own_bid_ask(ctx, d)
                for depth in (0, 1, 2):
                    px = round(bd - 0.01 * depth, 2)
                    if px < 0.01 or px >= ad - 1e-9 or havg + px > PAIR_CAP + 1e-9:
                        continue
                    q = floor2(min(need, budget / px))
                    if q < 0.01:
                        continue
                    v = self.ev(ctx, working, self.M_EXT, d, px, q, depth)
                    if v is not None:
                        out.append(dict(kind='COMPLETION', legs=[(d, px, q)], ev=v, usd=px * q, depth=depth))
        elif abs(gap) < 0.01 and ctx['t'] < T_ACQ_END:
            #: AMENDMENT B: fresh acquisition is ONE maker buy at a side's bid, valued by the ACQ table -- exactly how
            #: ACQ lots were measured (a lot opened at balance plus the completions it later received). Valuing a
            #: pair as two ACQ lots would count the pair's matched profit twice.
            for s_ in ('UP', 'DOWN'):
                b_, a_ = self.own_bid_ask(ctx, s_)
                if b_ < 0.01 or b_ >= a_ - 1e-9:
                    continue
                q = floor2(budget / b_)
                if q < 0.01:
                    continue
                v = self.ev(ctx, working, self.M_ACQ, s_, b_, q, 0)
                if v is not None:
                    out.append(dict(kind='ACQUISITION', legs=[(s_, b_, q)], ev=v, usd=b_ * q, depth=0))
        return out

    def place(self, orders, alt):
        for s, px, q in alt['legs']:
            orders.append({'op': 'PLACE', 'side': s, 'price': D('%.2f' % px), 'qty': D('%.2f' % q),
                           'post_only': True, 'intent': 'BUY', 'reason': XR_REASON})
        self.placed_usd += alt['usd']
        self.n['alt_%s' % alt['kind'].lower()] += 1

    def choose_spend(self, alts, budget):
        if self.mode == 'XR':
            good = [a for a in alts if a['ev'] > 0]
            return max(good, key=lambda a: a['ev']) if good else None
        if self.mode == 'XRW':
            return None                      # diagnostic: XR's withholding, never reallocates
        if self.mode == 'RAND':
            room = (self.cap - self.placed_usd) if self.cap is not None else budget
            ok = [a for a in alts if a['usd'] <= room + 1e-12]
            if ok and self.rng.random() < 0.3:
                return ok[self.rng.randrange(len(ok))]
        return None

    # ---------------------------------------------------------------- policy
    def __call__(self, out, ctx):
        if self.mode == 'CURRENT' or ctx['flat']:
            return out
        orders = list(out['orders'])
        ps = (out.get('evaluation') or {}).get('payoff_sizing') or {}

        def is_ext(o):
            v = ps.get(o.get('side')) if isinstance(ps, dict) else None
            return (o.get('op', 'PLACE') == 'PLACE' and o.get('reason') == 'STRADDLE_LEG'
                    and isinstance(v, dict) and v.get('why') == 'TRAJECTORY_ADD')
        ext = [o for o in orders if is_ext(o)]
        for x in ctx['rest']:
            if x.get('reason') == XR_REASON and ctx['t'] - x['t0'] >= AGE_S:
                orders.append({'op': 'CANCEL', 'id': x['id']})
        if self.mode == 'SKIP':
            for o in ext:
                orders.remove(o)
                self.withheld += float(o['price']) * float(o['qty'])
                self.n['ext_withheld'] += 1
            return dict(out, orders=orders)
        cancel_ids = {o['id'] for o in orders if o.get('op') == 'CANCEL'}
        base_work = [{'side': o['side'], 'price': D('%.2f' % o['px']), 'qty': D('%.2f' % o['qty'])}
                     for o in ctx['rest'] + ctx['dying'] if o['id'] not in cancel_ids]
        new_work = [o for o in orders if o.get('op', 'PLACE') == 'PLACE' and o.get('intent', 'BUY') == 'BUY']
        budget = self.budget(ctx)
        acted = False
        for o in ext:
            self.n['ext_seen'] += 1
            others = [{'side': x['side'], 'price': x['price'], 'qty': x['qty']} for x in new_work if x is not o]
            work = base_work + others
            px, q = float(o['price']), float(o['qty'])
            bo, _ao = self.own_bid_ask(ctx, o['side'])
            dep = max(0, int(round((bo - px) / 0.01)))
            ev_ext = self.ev(ctx, work, self.M_EXT, o['side'], px, q, dep)
            alts = self.alternatives(ctx, work, budget + px * q)
            best = max(alts, key=lambda a: a['ev']) if alts else None
            withhold = ((best is not None and best['ev'] > 0 and (ev_ext is None or best['ev'] > ev_ext))
                        or (ev_ext is not None and ev_ext <= 0))
            if ev_ext is None:
                self.n['ext_eval_unavailable'] += 1
            if not withhold:
                self.n['ext_kept'] += 1
                continue
            orders.remove(o)
            new_work.remove(o)
            self.withheld += px * q
            budget += px * q
            self.n['ext_withheld'] += 1
            spend = self.choose_spend(alts, budget)
            if spend is not None:
                self.place(orders, spend)
                budget -= spend['usd']
                acted = True
            if len(self.examples) < 6:
                self.examples.append(dict(t=round(ctx['t'], 1), inv={s: round(ctx['pos'][s], 2) for s in ctx['pos']},
                                          ext=(o['side'], px, q), ev_ext=ev_ext,
                                          chosen=None if spend is None else (spend['kind'], spend['legs'],
                                                                             round(spend['ev'], 6)),
                                          alts=[(a['kind'], a['legs'], round(a['ev'], 6)) for a in alts][:4]))
        if not ext and not acted and budget >= 0.0001:
            work = base_work + [{'side': x['side'], 'price': x['price'], 'qty': x['qty']} for x in new_work]
            alts = self.alternatives(ctx, work, budget)
            spend = self.choose_spend(alts, budget)
            if spend is not None:
                self.place(orders, spend)
        return dict(out, orders=orders)
