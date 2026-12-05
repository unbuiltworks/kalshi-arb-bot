"""Task 2: recompute the opportunity report's naive "simple replay" (pair completion rate, pairs per window) and
capacity on the full BTC15m tape, with the queue fill models of engine.py (BACK, FRONT) driven by signed trades, and
THROUGH on both BTC15m and the BTC5m step-log books (same harness).

Naive policy, exactly as reports/pmus_crypto_opportunities_20261205.md section 3 states it (1 contract):
  * flat: a maker bid on UP at its touch (YES bid) and on DOWN at its touch (1 - YES ask), repriced every step;
  * after a first leg fills at p: the other first-leg bid is cancelled and one completion bid rests on the other side
    at min(0.96 - p, that side's touch), repriced every step; no extend;
  * no new first leg in the last max(30 s, 10% of the window); when a completion fills, the cycle restarts.
The venue (latencies, queue, book-through) is engine.Sim; the controller is NOT involved here.

Capacity (15m tape only):
  * report rule recomputed: 2 x min(10% median touch shares, 10% mean shares traded per 5 min) x median resting price;
  * back-of-queue fillable: a bid of unlimited size resting at each side's touch, rejoined at the back every time the
    touch moves; the shares it would have been filled per window (BACK model) bound what any size could take there.
Labels: REPLAY of hypothetical orders. Not fills of ours, not realized P&L.
usage: python3 naive_completion.py TAPE_DIR OUTCOMES_JSON STEPS_CSV_GZ WINDOWS_CSV OUT_DIR"""
import sys, os, json, gzip, csv, statistics, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as E
import run_replay as L

tape, outcomes, steps_csv, windows_csv, out = sys.argv[1:6]
os.makedirs(out, exist_ok=True)
PAIR = 0.96


def touch(book, side):
    return book['bid'] if side == 'UP' else round(1 - book['ask'], 2)


class Naive:
    def __init__(self, sim, window_s, qty=1.0, cap_mode=False):
        self.s, self.ws, self.qty, self.cap = sim, window_s, qty, cap_mode
        self.first = {}            # side -> order (flat state)
        self.leg = None            # (side, px) of the open first leg
        self.comp = None           # completion order
        self.late = None           # the other first-leg bid, cancelled when the first leg filled (may still fill)
        self.cycles = []           # dicts: first side/px, completed, pair cost, how
        self.cut = window_s - max(30.0, 0.1 * window_s)

    def place(self, side, px, t, book, reason):
        s = self.s; s.n += 1
        o = E.Order(s.n, side, px, self.qty, True, reason, t, 0.5)
        s.orders.append(o); return o

    def cancel(self, o, t):
        if o is not None and o.cancel_at is None and o.left > E.EPS: o.cancel_at = t + E.LAT_CANCEL_S

    def step(self, t, book):
        s = self.s; s.expire(t)
        # first-leg fills
        if self.leg is None:
            done = [o for o in self.first.values() if o.filled >= o.qty - E.EPS]
            if len(done) == 2:      # both touch bids filled before either cancel landed: an immediate pair
                c = sum(o.px for o in done)
                self.cycles.append({'side': 'BOTH', 'p': c, 'completed': c <= PAIR + 1e-9, 'pair': c, 'how': 'BOTH'})
                self.first = {}
            elif len(done) == 1:
                o = done[0]; self.leg = (o.side, o.px)
                for x in self.first.values():
                    if x is not o: self.cancel(x, t); self.late = x
                self.first = {}
                self.cycles.append({'side': o.side, 'p': o.px, 'completed': False, 'pair': None, 'how': None})
        if self.leg is not None and self.late is not None and self.late.filled >= self.late.qty - E.EPS:
            c = self.leg[1] + self.late.px          # the cancel arrived too late: the touch bid made the pair
            self.cycles[-1].update(completed=c <= PAIR + 1e-9, pair=c, how='LATE_FIRST')
            self.cancel(self.comp, t); self.leg, self.comp, self.late = None, None, None
        if self.leg is not None and self.comp is not None and self.comp.filled >= self.comp.qty - E.EPS:
            c = self.leg[1] + self.comp.px
            self.cycles[-1].update(completed=c <= PAIR + 1e-9, pair=c, how='COMPLETED')
            self.leg, self.comp, self.late = None, None, None
        if book is None: return
        if self.cap:
            for side in ('UP', 'DOWN'):
                o = self.first.get(side); px = touch(book, side)
                if o is not None and o.cancel_at is None and abs(o.px - px) < 1e-6: continue
                self.cancel(o, t); self.first[side] = self.place(side, px, t, book, 'CAP')
            return
        if self.leg is None:
            for side in ('UP', 'DOWN'):
                o = self.first.get(side); px = touch(book, side)
                if t >= self.cut:
                    self.cancel(o, t); self.first.pop(side, None); continue
                if o is not None and o.cancel_at is None and abs(o.px - px) < 1e-6: continue
                if o is not None and o.filled > E.EPS: continue      # partially filled: keep its queue place
                self.cancel(o, t)
                if 0 < px < 1: self.first[side] = self.place(side, px, t, book, 'FIRST')
        else:
            other = 'DOWN' if self.leg[0] == 'UP' else 'UP'
            px = round(min(PAIR - self.leg[1], touch(book, other)) - 1e-9, 2)
            o = self.comp
            if o is not None and o.cancel_at is None and abs(o.px - px) < 1e-6: return
            if o is not None and o.filled > E.EPS: return
            self.cancel(o, t)
            self.comp = self.place(other, px, t, book, 'COMPLETE') if px > 0 else None


class CapSim(E.Sim):
    """capacity probe: an unlimited bid can only take what the prints deliver -- a print fills it for at most the
    print's size, and a book-through (no print attached) adds nothing"""
    def on_book(self, t, book, definite=True):
        return super().on_book(t, book, definite=False)

    def on_trade(self, t, px, qty, d):
        self._pq = qty; return super().on_trade(t, px, qty, d)

    def fill(self, o, q, px, t, kind):
        if kind == 'PRINT_THROUGH': q = min(q, self._pq)
        return super().fill(o, q, px, t, kind)


def run_one(events, model, window_s, up_won, step_times=None, cap_mode=False):
    sim = (CapSim if cap_mode else E.Sim)(None, None, model, window_s, None)
    nv = Naive(sim, window_s, qty=(1e6 if cap_mode else 1.0), cap_mode=cap_mode)
    stop = window_s - E.CANCEL_LEAD_S
    steps = step_times if step_times is not None else \
        [E.FIRST_STEP_S + k * E.STEP_S for k in range(int((stop - E.FIRST_STEP_S) / E.STEP_S) + 1)]
    steps = [x for x in steps if x < stop]
    i, last, lbt = 0, None, None
    for ts in steps + [stop]:
        while i < len(events) and events[i][1] <= ts:
            e = events[i]; i += 1
            if e[0] == 'L':
                last, lbt = e[2], e[1]
                if model != 'THROUGH' and e[2] is not None: sim.on_book(e[1], e[2])
            else: sim.on_trade(e[1], e[2], e[3], e[4])
        if model == 'THROUGH' and last is not None: sim.on_book(ts, last)
        if ts >= stop:
            for o in sim.orders: nv.cancel(o, ts)
            break
        bk = last if (last is not None and ts - lbt <= 20.0) else None
        nv.step(ts, bk)
    end = stop + E.LAT_CANCEL_S
    while i < len(events) and events[i][1] <= end:
        e = events[i]; i += 1
        if e[0] == 'L':
            if e[2] is not None: sim.on_book(e[1], e[2])
        else: sim.on_trade(e[1], e[2], e[3], e[4])
    sim.expire(1e18); nv.step(end, None)
    q_up, c_up = sim.inv['UP']; q_dn, c_dn = sim.inv['DOWN']
    m, r = E.split_matched(sim.fills, up_won)
    return {'settled': (q_up if up_won else q_dn) - c_up - c_dn, 'capital': c_up + c_dn, 'matched': m, 'residual': r,
            'q_up': q_up, 'q_dn': q_dn, 'cycles': nv.cycles,
            'fill_sh': {sd: sum(f['q'] for f in sim.fills if f['side'] == sd) for sd in ('UP', 'DOWN')},
            'fill_usd': sum(f['q'] * f['p'] for f in sim.fills)}


def summarise(tag, res):
    n = len(res); cyc = [c for r in res.values() for c in r['cycles']]
    legs = [c for c in cyc if c['side'] != 'BOTH']; both = [c for c in cyc if c['side'] == 'BOTH']
    comp = [c for c in legs if c['completed']]
    pairs = len(comp) + sum(1 for c in both if c['completed'])
    S = sum(r['settled'] for r in res.values()); K = sum(r['capital'] for r in res.values())
    o = {'tag': tag, 'windows': n, 'first_legs': len(legs), 'first_legs_w': len(legs) / n,
         'completed_le_096': len(comp), 'completion_rate': len(comp) / len(legs) if legs else 0.0,
         'both_fill_pairs': len(both), 'both_fill_le_096': sum(1 for c in both if c['completed']),
         'pairs_le_096_w': pairs / n, 'mean_pair_cost': statistics.mean([c['pair'] for c in comp]) if comp else None,
         'settled_w': S / n, 'capital_w': K / n, 'per_usd': S / K if K else 0.0,
         'matched_w': sum(r['matched'] for r in res.values()) / n,
         'residual_w': sum(r['residual'] for r in res.values()) / n}
    print('%-14s n %3d | first legs/w %.2f | completed <=0.96 %.0f%% (%d/%d) | both-fill pairs %d (%d <=0.96) | '
          'pairs<=0.96/w %.2f | settled/w %+.4f capital/w %.3f per$ %+.1f%% matched/w %+.4f residual/w %+.4f'
          % (tag, n, o['first_legs_w'], 100 * o['completion_rate'], len(comp), len(legs), len(both),
             o['both_fill_le_096'], o['pairs_le_096_w'], o['settled_w'], o['capital_w'], 100 * o['per_usd'],
             o['matched_w'], o['residual_w']), flush=True)
    return o


W15 = L.load_15m(tape, outcomes); W5 = L.load_5m(steps_csv, windows_csv)
print('REPLAY of the naive 1-contract policy; not fills of ours, not realized P&L.')
print('BTC15m windows %d, BTC5m windows %d\n' % (len(W15), len(W5)))
summary = {}; perwin = []
for model in ('BACK', 'FRONT', 'THROUGH'):
    res = {s: run_one(W15[s][0], model, 900.0, W15[s][1]) for s in sorted(W15, key=L.w0_of)}
    summary['15m_' + model] = summarise('15m ' + model, res)
    for s, r in res.items():
        perwin.append({'market': '15m', 'model': model, 'slug': s, 'first_legs': sum(1 for c in r['cycles'] if c['side'] != 'BOTH'),
                       'completed': sum(1 for c in r['cycles'] if c['completed']), 'settled': round(r['settled'], 6),
                       'capital': round(r['capital'], 6)})
res5 = {s: run_one(W5[s][0], 'THROUGH', 300.0, W5[s][1], step_times=W5[s][2]) for s in sorted(W5, key=L.w0_of)}
summary['5m_THROUGH'] = summarise('5m THROUGH', res5)
for s, r in res5.items():
    perwin.append({'market': '5m', 'model': 'THROUGH', 'slug': s, 'first_legs': sum(1 for c in r['cycles'] if c['side'] != 'BOTH'),
                   'completed': sum(1 for c in r['cycles'] if c['completed']), 'settled': round(r['settled'], 6),
                   'capital': round(r['capital'], 6)})

# ---------------------------------------------------------------- capacity (15m tape)
touch_sh, trade_sh, px = [], [], []
for s, (ev, _, _) in W15.items():
    for e in ev:
        if e[0] == 'L' and e[2] is not None:
            b = e[2]; touch_sh += [b['bids'][0][1], b['asks'][0][1]]; px += [b['bid'], round(1 - b['ask'], 2)]
    trade_sh.append(sum(e[3] for e in ev if e[0] == 'T') / 3.0)       # per 5 min of a 15-min window
med_touch, mean_tr, med_px = statistics.median(touch_sh), statistics.mean(trade_sh), statistics.median(px)
cap_rule = 2 * min(0.1 * med_touch, 0.1 * mean_tr) * med_px
print('\nCAPACITY (15m tape, %d windows; trade rows are capped at 200 per ~5 s message, so traded volume is a floor)'
      % len(W15))
print('  median touch %.0f shares | mean traded %.0f shares per 5 min | median resting price %.2f | '
      '10%% rule: $%.1f' % (med_touch, mean_tr, med_px, cap_rule))
capres = {}
for model in ('BACK', 'FRONT'):
    rr = [run_one(W15[s][0], model, 900.0, W15[s][1], cap_mode=True) for s in W15]
    sh = sorted(r['fill_sh']['UP'] + r['fill_sh']['DOWN'] for r in rr); usd = sorted(r['fill_usd'] for r in rr)
    capres[model] = {'fill_sh_w_mean': statistics.mean(sh), 'fill_sh_w_median': statistics.median(sh),
                     'fill_usd_w_mean': statistics.mean(usd), 'fill_usd_w_median': statistics.median(usd),
                     'fill_sh_w_p10': sh[len(sh) // 10]}
    print('  unlimited bid always at both touches, %-5s: fillable %.0f shares/w mean (median %.0f, p10 %.0f) = $%.1f/w '
          'mean (median $%.1f); 10%% of it = $%.1f/w'
          % (model, capres[model]['fill_sh_w_mean'], capres[model]['fill_sh_w_median'], capres[model]['fill_sh_w_p10'],
             capres[model]['fill_usd_w_mean'], capres[model]['fill_usd_w_median'], 0.1 * capres[model]['fill_usd_w_median']))
summary['capacity'] = {'median_touch_sh': med_touch, 'mean_traded_sh_per_5min': mean_tr, 'median_px': med_px,
                       'rule_usd': cap_rule, 'back_of_queue': capres}
json.dump(summary, open(os.path.join(out, 'naive_summary.json'), 'w'), indent=1)
with open(os.path.join(out, 'naive_windows.csv'), 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(perwin[0])); w.writeheader(); w.writerows(perwin)
