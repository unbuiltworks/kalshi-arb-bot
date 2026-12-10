"""Shared equal-risk ARM comparison (owner #251 18:54Z/18:56Z). OFFLINE ONLY.

One harness (deterioration_sim.run_window: the REAL src dynamic-accumulation
step, BACK-of-queue fills, identical caps, passive k=2 + hybrid cycle so
<= 1-min_ev pair completion is preserved in every arm), all 13 eligible
settled windows, chronological TRAIN (first 6) / TEST (last 7). Arms differ
ONLY in the valuation / sizing hook handed to the step; every cap, cutoff
(t_left >= 45 s, px <= 0.95) and the maker-only path are unchanged. The arm
valuations below are offline harness objects, not env-selectable in src.

  A      FILL_EV (baseline)
  B      repeated passive accumulation, NO standalone directional EV gate:
         every add is admitted at the minimum EV (value = px + min_ev), so
         size = 0.2 clip; caps/cutoffs still bind
  C      payoff-vector sizing (existing L5_BTC5M_DACC_PAYOFF_SIZING: half-
         Kelly of window loss room, post-fill worst case within loss cap,
         marginal portfolio EV > 0) on FILL_EV
  C-dom  market-dominance residual: early (t < 60 s) small passive presence
         on both sides; after that adds only on the side the MARKET favours
         (book mid >= 0.5 and mid not down >= 2 ticks over 30 s), size
         scaled by mid distance from 0.5 and elapsed time; opposite side only
         via pair completion. Own inventory ratio is never an input.
  D      hybrid probability sizing: value = calibrated p (logistic fit of
         the causal settle proxy on TRAIN steps only) less FILL_EV DELTA;
         size scales with (p_cal - price)
  DET    A + L5_BTC5M_DACC_DETERIORATION default config
  controls: FIXED (full clip both sides), FAV-only (mid >= .5 side),
            DOG-only (mid < .5 side), BALANCED (fixed size, both sides)

Reported directional EV is calibrated p - price per filled contract
(reporting only). (1-price)*shares is never used as EV.
"""
import math, os, statistics as st, sys
from decimal import Decimal as D
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))
import deterioration_sim as S                       # noqa: E402
from src import l5_btc5m_dynamic_accum as DA        # noqa: E402
from src import l5_btc5m_deterioration as DET       # noqa: E402
from src import l5_btc5m_fill_ev as FE              # noqa: E402

MIN_EV, FULL_EV = D('0.01'), D('0.05')


class Stateful(DA.Valuation):
    def __init__(self):
        self.t, self.mid, self.ps = 0.0, 0.5, None
        self.hist = []

    def observe(self, *, t, mid_up, ps):
        if self.hist and t < self.hist[-1][0]:
            self.hist = []
        self.t, self.mid, self.ps = t, mid_up, ps
        self.hist.append((t, mid_up))

    def mside(self, side):
        return self.mid if side == 'UP' else 1 - self.mid


class Admit(Stateful):
    """value = price + edge on admitted sides (no directional EV gate)."""
    name = 'ADMIT'

    def __init__(self, edge, which='BOTH'):
        super().__init__(); self.edge, self.which = edge, which

    def value(self, side, price, ctx):
        m = self.mside(side)
        if self.which == 'FAV' and m < 0.5:
            return None
        if self.which == 'DOG' and m >= 0.5:
            return None
        return price + self.edge


class Dom(Stateful):
    name = 'CDOM'

    def __init__(self, touch=False):
        super().__init__(); self.touch = touch

    def value(self, side, price, ctx):
        m = self.mside(side)
        if self.t < 60.0:
            return price + MIN_EV                       # small both-sided
        if self.touch and m < 0.5:
            return None      # at-touch execution: opposite side only via completion
        past = [x for tt, x in self.hist if self.t - tt <= 30.0]
        pk = max((x if side == 'UP' else 1 - x) for x in past)
        if m < 0.5 or pk - m >= 0.02:
            return None                                 # not favoured / falling
        # size inputs: market dominance and elapsed time (causal)
        f = min(1.0, 2 * (m - 0.5) / 0.3) * min(1.0, self.t / 180.0)
        return price + MIN_EV + D(repr(round(f, 4))) * (FULL_EV - MIN_EV)


class Cal(Stateful):
    name = 'CAL'

    def __init__(self, a, b):
        super().__init__(); self.a, self.b = a, b

    def p(self, side):
        if self.ps is None:
            return None
        x = min(max(self.ps, 1e-4), 1 - 1e-4)
        pu = 1 / (1 + math.exp(-(self.a + self.b * math.log(x / (1 - x)))))
        return pu if side == 'UP' else 1 - pu

    def value(self, side, price, ctx):
        p = self.p(side)
        if p is None:
            return None
        bid, ask = ctx['bid'], ctx['ask']
        own_bid = bid if side == 'UP' else 1 - ask
        cls = 'PASSIVE' if price < own_bid else 'COMPETITIVE'
        return max(D(0), D(repr(round(p, 4))) - D(str(FE.DELTA[cls])))


def fit_platt(ws):
    xs, ys = [], []
    for w in ws:
        for t in range(5, 256, 5):
            p = S.psettle(w, t)
            if p is not None:
                p = min(max(p, 1e-4), 1 - 1e-4)
                xs.append(math.log(p / (1 - p))); ys.append(w['y'])
    a, b = 0.0, 1.0
    for _ in range(300):                       # ridge-regularised GD
        ga = gb = 0.0
        for x, y in zip(xs, ys):
            q = 1 / (1 + math.exp(-(a + b * x)))
            ga += q - y; gb += (q - y) * x
        n = len(xs)
        a -= 0.5 * (ga / n + 0.1 * a); b -= 0.5 * (gb / n + 0.1 * (b - 1))
    return a, b


def maxdd(v):
    c = pk = dd = 0.0
    for x in v:
        c += x; pk = max(pk, c); dd = min(dd, c - pk)
    return dd


def main():
    WS = [w for w in S.windows() if w['K'] is not None]
    h = len(WS) // 2
    TRAIN, TEST = WS[:h], WS[h:]
    a, b = fit_platt(TRAIN)
    cyc = DA.IntegConfig(passive_ticks=2, cycle=True)
    touch = DA.IntegConfig(passive_ticks=0, cycle=True)
    pay = DA.IntegConfig(passive_ticks=2, cycle=True, payoff=True)
    ARMS = [
        ('A FILL_EV', lambda: DA.FillEvValuation(), cyc, None),
        ('B no-EV-gate', lambda: Admit(MIN_EV), cyc, None),
        ('C payoff', lambda: DA.FillEvValuation(), pay, None),
        ('C-dom', lambda: Dom(), cyc, None),
        ('D cal-p sizing', lambda: Cal(a, b), cyc, None),
        ('X1 C-dom 2-tick both', lambda: Dom(), cyc, None),
        ('X1+DET requote', lambda: Dom(), cyc, DET.DetConfig()),
        ('X2 C-dom at-touch', lambda: Dom(True), touch, None),
        ('SRC MARKET_DOMINANCE', lambda: DA.FillEvValuation(), cyc, 'DOM'),
        ('X3 X2+DET requote', lambda: Dom(True), touch, DET.DetConfig()),
        ('DET (A+deterior.)', lambda: DA.FillEvValuation(), cyc, DET.DetConfig()),
        ('ctl FIXED', lambda: Admit(FULL_EV), cyc, None),
        ('ctl FAV-only', lambda: Admit(FULL_EV, 'FAV'), cyc, None),
        ('ctl DOG-only', lambda: Admit(FULL_EV, 'DOG'), cyc, None),
        ('ctl BALANCED', lambda: Admit(D('0.03')), cyc, None),
    ]
    out = []
    P = lambda *z: out.append(' '.join(str(x) for x in z))
    P('# ARMS replay (offline; sanitized; SIMULATED fills only; BACK queue)')
    P('windows %d; TRAIN first %d, TEST last %d; Platt fit on TRAIN a=%.3f b=%.3f'
      % (len(WS), len(TRAIN), len(TEST), a, b))
    P('identical caps all arms (clip 0.05, side 0.30, unmatched 0.10, window loss 0.20, room 0.087, exposure 0.60), passive k=2, hybrid cycle')
    for split, ws in (('TEST', TEST), ('ALL', WS)):
        P('\n## %s windows (%d)' % (split, len(ws)))
        P('%-18s %4s %5s %6s %-28s %-28s %8s %8s %6s %7s %-27s %-27s %-27s' % (
            'arm', 'act', 'fills', 'ct', 'net/window [CI]', 'diff vs A paired [CI]',
            'pair', 'resid', 'cost', 'maxDD', 'settle-px|fill /ct [CI]',
            '30s markout /ct [CI]', 'cal p - px |fill /ct [CI]'), '| markout 1s / 5s / 15s per ct')
        base = None
        for nm, mk, integ, det in ARMS:
            rr = []
            for w in ws:
                r = S.run_window(w, ticks=2, det=None if det == 'DOM' else det, val=mk(), integ=integ,
                                 dom=det == 'DOM')
                cal = Cal(a, b)
                for f in r['fills']:
                    if f['pcal'] is None:
                        f['dev'] = None
                    else:
                        cal.ps = f['pcal'] if f['side'] == 'UP' else 1 - f['pcal']
                        f['dev'] = cal.p(f['side']) - f['px']
                rr.append(r)
            v = [r['pnl'] for r in rr]
            base = base or v
            d = [x - y for x, y in zip(v, base)]
            P('%-18s %4d %5d %6.2f %+.4f [%+.4f, %+.4f] %+.4f [%+.4f, %+.4f] %+8.4f %+8.4f %6.3f %+7.4f %-27s %-27s %-27s' % (
                (nm, sum(r['act'] for r in rr), sum(r['nfill'] for r in rr),
                 sum(r['ct'] for r in rr)) + S.boot(v) + S.boot(d) +
                (st.mean(r['pair'] for r in rr), st.mean(r['resid'] for r in rr),
                 st.mean(r['cost'] for r in rr), maxdd(v), S.boot_fill(rr, 'val'),
                 S.boot_fill(rr, 'mk30'), S.boot_fill(rr, 'dev'))) + ' | ' +
              ' / '.join(S.boot_fill(rr, 'mk%d' % hz) for hz in (1, 5, 15)))
    txt = '\n'.join(out)
    print(txt)
    open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'arms_out.txt'), 'w').write(txt + '\n')


if __name__ == '__main__':
    main()
