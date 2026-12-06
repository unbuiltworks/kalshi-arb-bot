"""BTC5m completion-gate v2 on the PMData BTC5m 2026-11-08..14 tape: data set (b) of the v2 pre-registration.

SIMULATED. Runs the FROZEN v2_sim.py (sha256 723fffde...1ee785e3, unchanged) on STEP rows built from the PMData
L2 tape instead of our live STEP logs. Nothing in the policy, model, arms, metrics or bootstrap changes here:
this file only supplies the windows.
  * books: hbt_adapter.build_events (applied OPEN books, crossed/locked rows skipped) -> hbt_benchmark.Path ->
    hbt_benchmark.step_rows (the lane's decision clock: 3.5 s then every 5.5 s; top of book + touch sizes);
  * settlement: hbt_benchmark.infer_settlement (final OPEN book at or before end + 60 s: mid >= 0.85 Up,
    <= 0.15 Down, else AMBIGUOUS). AMBIGUOUS windows are EXCLUDED from P&L and counted (pre-declared);
  * fills: the CLS with the train-only hazard fill model (lifelines fillmodel_train.json, v2_sim default).
Writes the window manifest (slug, settlement label, valid steps, adapter counts) next to the v2_sim JSON.
usage: python3 -I v2_pmdata_eval.py CONTROLLER_TREE MODEL.json --dir data/pmdata --json OUT.json [--seeds 5]
"""
import argparse
import json
import os
import sys

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'event_data'))
import hbt_benchmark as HB  # noqa: E402
import hbt_adapter as A  # noqa: E402
import v2_sim  # noqa: E402


def window_start_ns(slug):
    return int(np.datetime64('%sT%s:%s:00' % (slug[-16:-6], slug[-5:-3], slug[-3:-1]), 'ns').astype(np.int64))


def build(root_dir):
    steps, upw, win, manifest = {}, {}, [], []
    for slug, l2, tr, _ in HB.pmdata_windows(root_dir):
        start = window_start_ns(slug)
        _ev, rep, applied = A.build_events(l2, tr, 'UP', t_from_ns=start - 120 * A.NS, t_to_ns=start + 330 * A.NS)
        path = HB.Path(applied)
        up, lab = HB.infer_settlement(path, start)
        rows = HB.step_rows(path, start)
        valid = sum(1 for r in rows if r['bid'] and r['ask'])
        manifest.append(dict(slug=slug, settlement=lab, up_won=up, steps=len(rows), valid_steps=valid,
                             adapter={k: (v if isinstance(v, (int, float, str)) else str(v)) for k, v in rep.items()}))
        if up is None:
            continue
        steps[slug], upw[slug] = rows, bool(up)
        win.append(slug)
    return steps, upw, win, manifest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('tree')
    ap.add_argument('model')
    ap.add_argument('--dir', default='data/pmdata')
    ap.add_argument('--seeds', type=int, default=5)
    ap.add_argument('--json', required=True)
    a = ap.parse_args()
    steps, upw, win, manifest = build(a.dir)
    amb = [m for m in manifest if m['up_won'] is None]
    print('== PMData BTC5m tape (data set b), SIMULATED: %d windows on disk, %d settled (INFERRED_FINAL_BOOK), '
          '%d AMBIGUOUS excluded %s' % (len(manifest), len(win), len(amb),
                                        sorted(collections_count(m['settlement'] for m in amb).items())))
    json.dump(dict(windows=manifest, evaluated=win), open(a.json.replace('.json', '_windows.json'), 'w'), indent=1,
              default=str)
    v2_sim.data.load_all = lambda: ({}, steps, list(win), upw, {})
    sys.argv = ['v2_sim.py', a.tree, a.model, '--windows', 'all', '--seeds', str(a.seeds), '--json', a.json]
    v2_sim.main()


def collections_count(it):
    import collections
    return collections.Counter(it)


if __name__ == '__main__':
    main()
