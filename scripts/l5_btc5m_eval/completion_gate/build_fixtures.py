"""Research-parity fixtures for the BTC5m completion gate (pre-registration
reports/l5_btc5m_completion_gate_preregistration_20261206.md, section 3).

For every EXT completion state of the lifelines study priced at the PLACING STEP (the research decision-time
state), this writes the gate's inputs (side, limit = fill price, qty, inventory BEFORE the fill, the placing
STEP's YES bid/ask, t = placing time, prior growing fills) and the research outputs (gap_place, imb_qty, t0_min,
n_grow and P from the refitted lifelines Cox model, exactly completion.attribution(at='place')). The gate build's
own `features()` / `probability()` are then compared to these (tests/test_l5_btc5m_completion_gate.py ships the
fixture). Historical windows only; nothing here looks at a post-freeze window.
usage: python3 -I build_fixtures.py GATE_TREE OUT_FIXTURE.json [--summary out.json]
"""
import argparse, json, math, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'lifelines_fill'))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import attempts as AT  # noqa: E402
import completion as CP  # noqa: E402
import data  # noqa: E402
import numpy as np  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('tree')
ap.add_argument('out')
ap.add_argument('--summary')
A = ap.parse_args()
sys.path.insert(0, os.path.abspath(A.tree))
from src import l5_btc5m_completion_gate as CG  # noqa: E402

FW, STEPS, WIN, UPW, SRC = data.load_all()
rows = []
for s in WIN:
    F = FW.get(s, [])
    for st in CP.states_for_window(s, F, STEPS.get(s, [])):
        st['split'] = 'test' if s[-16:] >= AT.SPLIT else 'train'
        x = F[st['i']]
        rp = CP.step_at(STEPS.get(s, []), st['t_place']) if st['t_place'] is not None else None
        st.update(q=x['q'], p=x['p'], bid=None if rp is None else data.f(rp['bid']),
                  ask=None if rp is None else data.f(rp['ask']))
        rows.append(st)
import pandas as pd  # noqa: E402
d = pd.DataFrame(rows)
cph, cols = CP.fit_cox(d[d['split'] == 'train'])
frozen = json.loads(CG.MODEL_TEXT)
assert cols == frozen['covariates'], cols
assert all(abs(cph.params_[c] - frozen['coef'][c]) < 1e-12 for c in cols), 'refit differs from the frozen model'
dp = d.copy()
ok = dp['t_place'].notna()
dp.loc[ok, 't0'] = dp.loc[ok, 't_place']
dp['gap_ticks'] = dp['gap_place']
d['p_research'] = CP.predict(cph, cols, dp)
tr = d[(d['split'] == 'train') & (d['kind'] == 'EXT')]['p_research']
q1 = float(np.quantile(tr, 1 / 3))
assert q1 == CG.CUT, (q1, CG.CUT)

m = CG.model()
fx, diffs, flips = [], [], 0
for r in d[(d['kind'] == 'EXT') & d['t_place'].notna() & d['gap_place'].notna() & d['bid'].notna()].itertuples():
    heavy, light = r.heavy, CP.OTHER[r.heavy]
    q_before = r.heavy_qty - r.q
    inv = {heavy: {'qty': round(q_before, 6), 'cost': round(r.avg_heavy * r.heavy_qty - r.q * r.p, 10)},
           light: {'qty': round(r.heavy_qty - r.imb_qty, 6), 'cost': 0.0}}
    g = CG.features(side=heavy, price=r.p, qty=r.q, inventory=inv, bid=r.bid, ask=r.ask, t=r.t_place,
                    grows_before=int(r.n_grow) - 1)
    pg = CG.probability(g, m)
    diffs.append(abs(pg - r.p_research))
    flips += (pg < CG.CUT) != (r.p_research < CG.CUT)
    fx.append(dict(slug=r.slug, i=int(r.i), split=r.split, side=heavy, price=r.p, qty=r.q, inventory=inv,
                   bid=r.bid, ask=r.ask, t=r.t_place, grows_before=int(r.n_grow) - 1,
                   research=dict(gap_ticks=float(min(max(r.gap_place, 0), 30)), imb_qty=float(r.imb_qty),
                                 t0_min=float(r.t_place / 60.0), n_grow=float(min(r.n_grow, 10)),
                                 p=float(r.p_research))))
json.dump(dict(doc=__doc__.split('\n')[0], cut=CG.CUT, model_sha256=CG.MODEL_SHA256, states=fx),
          open(A.out, 'w'), indent=0)
S = dict(states=len(fx), max_abs_p_diff=float(max(diffs)), mean_abs_p_diff=float(np.mean(diffs)),
         p99_abs_p_diff=float(np.quantile(diffs, .99)), decision_flips_vs_research=int(flips), cut_check=q1)
print(json.dumps(S, indent=1))
if A.summary:
    json.dump(S, open(A.summary, 'w'), indent=1)
