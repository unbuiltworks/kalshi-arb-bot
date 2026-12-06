"""Rules for price-through avoidance on OPEN/EXTEND maker legs (pre-registration PREREG_pricethrough_v1.md).
A rule is rule(features, role, t_in_window_s) -> True to fire (skip the new OPEN/EXTEND post-only order).
features: pt_core.features() -- own bid/ask, own-touch displayed size qb, opposite-touch size qa, imbalance
imb = qb/(qb+qa), dob = own-bid change (ticks) since the previous STEP, qb_ratio = qb / previous-STEP qb at the
same level, spread, order price/gap, kind. All are decision-time observables of the STEP book.

RULES is the FROZEN pre-registered set (3 rules, one mechanism at three thresholds):
  DEEP_QUEUE_SKIP(Q): skip a new OPEN/EXTEND post-only buy when the displayed size at the own touch is >= Q
  contracts. Mechanism (PMData train tape): with Q ahead of a 0.07-contract order, queue consumption essentially
  never fills it within the order's life (consumed-first share 5% at Q >= 1000), so the only remaining fill path is
  the price trading through our level, which is the adversely selected one.
CANDIDATES holds every rule tried on the train windows (results in train_grid_out.txt), kept for transparency."""
import math


def _num(x):
    return x is not None and isinstance(x, (int, float)) and math.isfinite(x)


def deep_queue(qmin):
    return lambda f, role, t: _num(f.get('qb')) and f['qb'] >= qmin


def thin_touch(qmax):
    return lambda f, role, t: _num(f.get('qb')) and f['qb'] < qmax


def thinning(ratio):
    return lambda f, role, t: _num(f.get('qb_ratio')) and f['qb_ratio'] < ratio


def own_heavy(th):
    return lambda f, role, t: _num(f.get('imb')) and f['imb'] >= th


def drift_down(k):
    return lambda f, role, t: _num(f.get('dob')) and f['dob'] <= -k


def skip_only(rule):
    return lambda f, role, t: f.get('kind') == 'PLACE' and rule(f, role, t)


def open_only(rule):
    return lambda f, role, t: role == 'OPEN' and rule(f, role, t)


#: tried on TRAIN only (Nov 8-12), with pull=True unless named _SKIP
CANDIDATES = {
    'DQ300': deep_queue(300), 'DQ500': deep_queue(500), 'DQ1000': deep_queue(1000), 'DQ2000': deep_queue(2000),
    'DQ3000': deep_queue(3000), 'DQ1000_SKIP': skip_only(deep_queue(1000)), 'DQ1000_OPEN': open_only(deep_queue(1000)),
    'THIN20': thin_touch(20), 'THINR50': thinning(0.5), 'THINR25': thinning(0.25),
    'HEAVY50': own_heavy(0.5), 'HEAVY80': own_heavy(0.8),
    'DRIFT1': drift_down(1), 'DRIFT2': drift_down(2),
}

#: FROZEN pre-registered rules (skip-only; Gate(pull=False))
RULE_Q = {'R1': 1000, 'R2': 500, 'R3': 300}
RULES = {k: deep_queue(q) for k, q in RULE_Q.items()}
#: Bonferroni over the 3 rules: two-sided 1 - 0.05/3 = 98.33% window-cluster bootstrap intervals
ALPHA = 0.05 / 3
