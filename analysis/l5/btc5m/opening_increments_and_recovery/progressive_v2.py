"""Offline stdlib: full-5 vs 1->3->5 vs 2->5 on the two venue-settled five-contract campaigns (2026-12-17).
MODELLED, not realized. Assumptions (same as increments.py / NOTE.md):
 A1 a stranded window strands on its FIRST increment at the same price, so loss = n1 * actual per-contract loss;
 A2 progressive retains a fraction r of each profitable window's settled result (r=1: every later increment fills
    and pairs as the full-size set did; floor r=n1/5 if the first increment pairs at the same margin);
 A3 zero windows stay zero; no new strand in later increments unless the late-strand column says so."""
from decimal import Decimal as D
W = {  # window: (settled usd, kind, per-contract strand loss)
 '1000z': (D('0.5552'), 'P', None), '1005z': (D('0'), 'Z', None), '1010z': (D('0.3572'), 'P', None),
 '1015z': (D('0.4356'), 'P', None), '1020z': (D('0'), 'Z', None), '1025z': (D('-1.85'), 'S', D('0.37')),
 '1500z': (D('0'), 'Z', None), '1505z': (D('0'), 'Z', None), '1510z': (D('0.4416'), 'P', None),
 '1515z': (D('-2.15'), 'S', D('0.43')), '1520z': (D('0'), 'Z', None), '1525z': (D('0'), 'Z', None)}
P = sum(v for v, k, _ in W.values() if k == 'P'); L = -sum(v for v, k, _ in W.values() if k == 'S')
c1 = sum(v for w, (v, k, _) in W.items() if w < '1500z'); c2 = sum(v for w, (v, k, _) in W.items() if w >= '1500z')
print('check: campaign 1000z %s (src -0.5020), 1500z %s (src -1.7084); profitable %s (owner 1.7896); strand loss %s (owner 4.00)' % (c1, c2, P, L))
S = {'full5': 5, '1-3-5': 1, '2-5': 2}
Ls = {k: sum(n1 * s for v, kk, s in W.values() if kk == 'S') for k, n1 in S.items()}
full = P - L
print('full-5 net (= realized total) %+.4f' % full)
for k, n1 in S.items():
    if k == 'full5': continue
    be_vs_full = 1 - (L - Ls[k]) / P; be_zero = Ls[k] / P
    print('%-5s strand loss %.2f | r* vs full-5 = %+.3f (any r >= 0 wins) | r for net >= 0 = %.3f | floor r = n1/5 = %.2f'
          % (k, Ls[k], be_vs_full, be_zero, D(n1) / 5))
print('\nSensitivity: modelled net over 12 windows; late = extra late-increment strands in the 4 profitable windows,'
      ' each losing (5-n1) x 0.40')
print('%-5s %-5s | %-8s %-8s %-8s' % ('r', 'late', 'full5', '1-3-5', '2-5'))
for late in (0, 1, 2):
    for r in (D('0'), D('0.2'), D('0.4'), D('0.6'), D('0.8'), D('1')):
        row = [full] + [r * P - Ls[k] - late * (5 - n1) * D('0.40') for k, n1 in S.items() if k != 'full5']
        print('%-5s %-5d | ' % (r, late) + ' '.join('%+8.4f' % x for x in row))
m = P / (4 * 5); s = L / 10
print('\nper-contract m=%.4f s=%.4f sigma_hat=2/6=%.3f sigma*=m/(m+s)=%.3f' % (m, s, 2 / 6, m / (m + s)))
