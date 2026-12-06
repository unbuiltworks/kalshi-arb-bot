"""Latency-profile wrapper around the FROZEN cadence-study simulator (exec_cadence/ec_sim.py, unchanged, imported).
Research only: every P&L is SIMULATED (replay on PMData books that contain none of our orders).

What changes against ec_sim, and only through its public module state (nothing in ec_sim.py is edited):
  * latency profiles FAST / FAST_SLOW are ADDED to ec_sim.LAT (OBS / SLOW untouched): the improved decision ->
    venue latencies of the l5-btc5m-latency flags, from the simulated latency harness (lat_harness.py), scaled onto
    the live measurements (see PREREG_latency_v1.md section 3).
  * under FAST / FAST_SLOW the limiter charges the account-state reuse saving: within one decision the 2nd+
    placement pays 1 token (the order POST) instead of 3 (open_orders + positions + POST) -- ReuseBucket.
  * every top-up post-only draw (JOIN orders, ec_sim's p_top) is recorded with its uniform u, so an order that the
    CURRENT profile's p_top would have rejected and the faster profile's smaller p_top accepts ("converted reject")
    is identified exactly; each of its filled contracts is charged -3.5 c (post-only rejection report) in place of
    its simulated settlement P&L: net_adj.
"""
import os
import sys
import zlib as _zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'exec_cadence'))
import ec_sim as E  # noqa: E402

CONVERTED_C = -0.035          # $/contract, l5_btc5m_postonly_rejections_20261205.md (accepted-at-own-price markout)
_OrigBucket = E.Bucket


class ReuseBucket(_OrigBucket):
    """ec_sim's bucket; at each decision time t the first call is the poll, then placements pay 3 each. With
    account-state reuse the 2nd+ placement of the same decision pays 1 (the POST only)."""

    def __init__(self, t0):
        super().__init__(t0)
        self._t = None
        self._k = 0

    def pay_at(self, t, n):
        if t != self._t:
            self._t, self._k = t, 0
        else:
            self._k += 1
            if n == 3 and self._k >= 2:
                n = 1
        return super().pay_at(t, n)


class _Zl:
    """zlib shim for ec_sim: records the top-up draws '%s|%.2f|%s|%.2f' (slug, t, side, price) -> u."""

    def __init__(self):
        self.draws = {}

    def crc32(self, b):
        v = _zlib.crc32(b)
        s = b.decode()
        parts = s.split('|')
        if len(parts) == 4:
            self.draws[(parts[1], parts[2], parts[3])] = (v % 10 ** 6) / 1e6
        return v


def run(p, policy, params, arm, prof, p_top, p_top_cur=None, rr_p=None, rs_times=None, seed=0):
    """One window, one arm, one latency profile. -> ec_sim metrics + net_adj / converted counts."""
    fast = prof in ('FAST', 'FAST_SLOW')
    E.Bucket = ReuseBucket if fast else _OrigBucket
    zl = _Zl()
    E.zlib = zl
    cap = {}
    orig_metrics = E.metrics

    def metrics(p_, fills, pos, cost, st):
        cap['fills'] = fills
        return orig_metrics(p_, fills, pos, cost, st)
    E.metrics = metrics
    try:
        r = E.run_window(p, policy, params, arm, lat=prof, p_top=p_top, rr_p=rr_p, rs_times=rs_times, seed=seed)
    finally:
        E.metrics, E.zlib, E.Bucket = orig_metrics, _zlib, _OrigBucket
    adj, conv_q, conv_n = 0.0, 0.0, 0
    conv = set()
    if p_top_cur is not None and p_top_cur > p_top:
        conv = {k for k, u in zl.draws.items() if p_top <= u < p_top_cur}
    for f in cap.get('fills') or ():
        if f['taker']:
            continue
        k = ('%.2f' % f['t_place'], f['side'], '%.2f' % f['p'])
        if k in conv:
            stl = (float((f['side'] == 'UP') == p['up']) - f['p']) * f['q']
            adj += CONVERTED_C * f['q'] - stl
            conv_q += f['q']
            conv_n += 1
    r = dict(r)
    r['net_adj'] = r['net'] + adj
    r['converted_fill_q'] = conv_q
    r['converted_fills'] = conv_n
    r['converted_orders'] = len(conv)
    r['topup_draws'] = len(zl.draws)
    return r
