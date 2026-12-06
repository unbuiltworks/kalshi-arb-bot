"""Descriptive (not deciding) subsets of the pre-registered held-out result: Nov 15 only (forward chronology) and
Nov 14 only. SIMULATED. usage: python3 -I heldout_subsets.py heldout_result.json"""
import json, os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'pricethrough'))
import pt_core as P  # noqa: E402

r = json.load(open(sys.argv[1]))['primary']['per_window']
for day in ('2026-11-15', '2026-11-14'):
    sub = {a: {k: v for k, v in r[a].items() if day in k} for a in r}
    n = len(sub['C'])
    print('%s (%d windows): net/w C %+.5f PS1 %+.5f RAND %+.5f' % (day, n, *(P.agg(sub[a])['net_w'] for a in
                                                                          ('C', 'PS1', 'RAND'))))
    for base in ('C', 'RAND'):
        print('  PS1 - %-4s d_net_w %+.5f [%+.5f, %+.5f]  d_net/$ %+.4f [%+.4f, %+.4f]' % (
            base, *P.cluster_boot(sub['PS1'], sub[base], 'net'), *P.cluster_boot(sub['PS1'], sub[base], ratio=True)))
