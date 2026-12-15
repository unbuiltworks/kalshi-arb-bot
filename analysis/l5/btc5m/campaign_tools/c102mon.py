"""Per-window c102 summary from saved Railway log JSON files (get-logs or railql rows).

usage: python3 c102mon.py <logs.json> [...]
Prints, per window: opening latency, fills, cycles/pairs, accumulation, pair cost,
residual, locked payoff (final) and its in-window high water (late-cycle erosion),
settled net if present. Labels: FILLED (venue-confirmed) vs SETTLED. No account ids printed.
"""
import json, sys, collections
from decimal import Decimal as D


def rows(path):
    j = json.load(open(path))
    if 'deploy' in j:
        for e in j['deploy']:
            yield e['timestamp'], e['message']
    else:
        cols = [c['name'] for c in j['rows']['columns']]
        for r in j['rows']['rows']:
            rec = dict(zip(cols, r))
            yield rec['timestamp'], rec['message']


def parse(m):
    lab, _, body = m.partition(' ')
    try:
        return lab, json.loads(body)
    except Exception:
        return lab, None


reports, submits, lat = {}, collections.defaultdict(list), collections.defaultdict(list)
for p in sys.argv[1:]:
    for ts, m in rows(p):
        lab, j = parse(m)
        if j is None:
            continue
        mk = (j.get('market') or '')[-5:]
        if lab == 'L5_BTC5M_SESSION_REPORT':
            reports[mk] = j
        elif lab == 'L5_BTC5M_SUBMIT_EVIDENCE':
            submits[mk].append(j)
        elif lab == 'L5_BTC5M_STEP':
            l = j.get('latency')
            if isinstance(l, dict):
                lat[mk].append(l)


def floor_path(orders):
    """Worst-case payoff after each fill, in venue fill-time order (fees 0 maker)."""
    fills = []
    for o in orders:
        q = D(str(o.get('filled_qty') or 0))
        if q > 0:
            t = (o.get('venue') or {}).get('lastTransactTime') or ''
            fills.append((t, o['side'], q, D(str(o['price']))))
    fills.sort()
    up = dn = cost = cu = cd = D(0)
    path = []
    for t, s, q, px in fills:
        if s == 'UP':
            up += q; cu += q * px
        else:
            dn += q; cd += q * px
        cost += q * px
        path.append((t[11:19], min(up, dn) - cost if False else min(up - cost, dn - cost)))
    return path, up, dn, cost, ((cu/up + cd/dn).quantize(D('0.0001')) if up and dn else None)


tot = D(0)
for mk in sorted(set(reports) | set(submits)):
    r = reports.get(mk, {})
    subs = submits.get(mk, [])
    acc = [s for s in subs if s.get('outcome') == 'ACCEPTED']
    ref = [s for s in subs if s.get('outcome') != 'ACCEPTED']
    first = min((s for s in acc), key=lambda s: s.get('t_send_local', 1e18), default=None)
    open_lat = None
    if first:
        # window start from slug hhmm
        hh, mm = int(mk[:2]), int(mk[2:4])
        ws = first['t_send_local'] - ((first['t_send_local'] - (hh * 3600 + mm * 60)) % 86400)
        open_lat = (round(first['t_send_local'] - ws, 2),
                    round(first.get('t_ack_local', first['t_send_local']) - first['t_send_local'], 3))
    d2a = [x.get('decision_to_ack_s') for x in lat.get(mk, []) if x.get('decision_to_ack_s') is not None]
    path, up, dn, cost, avgpair = floor_path(r.get('orders') or [])
    hw = max((f for _, f in path), default=None)
    final = path[-1][1] if path else None
    erosion = (hw - final) if (hw is not None and hw > 0 and final is not None and final < hw) else D(0)
    matched = min(up, dn)
    bs = (r.get('by_strategy') or {}).get('ACCUMULATE') or {}
    sn = r.get('settled_net_usd')
    if sn is not None:
        tot += D(str(sn))
    print(f"{mk} sent={len(acc)} refused={len(ref)} filled_orders={r.get('filled_orders')} "
          f"open_send_s,ack_s={open_lat} decision_to_ack_s={[round(float(x),2) for x in d2a[:4]]} "
          f"UP={up} DOWN={dn} cost={cost} matched={matched} "
          f"avg_pair_cost={avgpair} residual={abs(up-dn)} "
          f"payoff_UP={bs.get('payoff_if_up_usd')} payoff_DOWN={bs.get('payoff_if_down_usd')} "
          f"floor_hw={hw} floor_final={final} LATE_EROSION={erosion if erosion else 0} "
          f"settled_net={sn} uncertain={r.get('submit_uncertain')} refusal_reasons="
          f"{dict(collections.Counter(s.get('refusal') for s in ref))}")
print('settled_net_total', tot)
