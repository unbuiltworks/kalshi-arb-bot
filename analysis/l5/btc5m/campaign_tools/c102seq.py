"""Per-window ACQUISITION SEQUENCE from saved L5_BTC5M_SESSION_REPORT lines.

usage: python3 c102seq.py <logs.json> [...] [--window HHMM]
Source: the lane's session report (venue-confirmed orders: createTime, lastTransactTime,
side, limit px, qty, filled qty, post-only flag, venue fee per order). Prints, in venue
time order, every order sent and every fill, with time-in-window, and walks inventory:
  OPEN pair (first UP + first DOWN order sent), whether it completed before any later add,
  each later acquisition (EXT = adds to the heavy side / CYC = new cycle leg from balance)
  and each complementary fill (COMP), pair cost per completed pair (FIFO matching of the
  light side against the heavy side), worst-case floor and its running high-water after
  every fill, and the incomplete residual at the close with the complementary orders that
  were working / cancelled for it. Maker = post-only sent; taker = not post-only.
Labels: FILLED = venue-confirmed fill; SETTLED only where the report carries settled_net.
Never prints order ids or account fields.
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


def secs(iso, ws):
    if not iso:
        return None
    hh, mm, ss = iso[11:13], iso[14:16], iso[17:]
    s = int(hh) * 3600 + int(mm) * 60 + float(ss.rstrip('Z')[:9])
    return round(s - ws, 1)


only = None
av = sys.argv[1:]
if '--window' in av:
    i = av.index('--window'); only = av[i + 1]; del av[i:i + 2]
args = av
reports = {}
for p in args:
    for ts, m in rows(p):
        lab, _, body = m.partition(' ')
        if lab != 'L5_BTC5M_SESSION_REPORT':
            continue
        try:
            j = json.loads(body)
        except Exception:
            continue
        mk = (j.get('market') or '')[-5:]
        reports[mk] = j

for mk in sorted(reports):
    if only and not mk.startswith(only):
        continue
    r = reports[mk]
    ws = int(mk[:2]) * 3600 + int(mk[2:4]) * 60
    fees = ((r.get('venue_fees') or {}).get('per_order') or {})
    orders = []
    for o in r.get('orders') or []:
        v = o.get('venue') or {}
        if not v.get('createTime') and D(str(o.get('filled_qty') or 0)) == 0:
            orders.append(dict(o=o, t_sent=None, t_fill=None, fee=D(0), sent=False))
            continue
        fee = D(str(fees.get(o.get('venue_order_id') or '', '0') or 0))
        orders.append(dict(o=o, t_sent=secs(v.get('createTime'), ws),
                           t_fill=secs(v.get('lastTransactTime'), ws) if D(str(o.get('filled_qty') or 0)) > 0 else None,
                           fee=fee, sent=True))
    sent = sorted([x for x in orders if x['sent']], key=lambda x: x['t_sent'] if x['t_sent'] is not None else 1e9)
    print(f"\n=== {mk}  sent={len(sent)} not_sent/refused={len(orders)-len(sent)} "
          f"settled_net={r.get('settled_net_usd')} settlement={(r.get('settlement') or {}).get('outcome') if isinstance(r.get('settlement'), dict) else r.get('settlement')}")
    first_up = next((x for x in sent if x['o']['side'] == 'UP'), None)
    first_dn = next((x for x in sent if x['o']['side'] == 'DOWN'), None)
    for tag, x in (('OPEN UP  ', first_up), ('OPEN DOWN', first_dn)):
        if x:
            o = x['o']
            print(f"  {tag} sent t+{x['t_sent']}s px={o['price']} qty={o['qty']} filled={o['filled_qty']} "
                  f"fill_t={'t+'+str(x['t_fill'])+'s' if x['t_fill'] is not None else '-'} state={o.get('state')} "
                  f"{'maker' if o.get('sent_post_only') else 'TAKER'}")
        else:
            print(f"  {tag} none sent")
    # event stream
    ev = []
    for x in sent:
        o = x['o']
        ev.append((x['t_sent'], 0, 'SEND', x))
        if x['t_fill'] is not None:
            ev.append((x['t_fill'], 1, 'FILL', x))
    ev.sort(key=lambda e: (e[0] if e[0] is not None else 1e9, e[1]))
    up = dn = cost = fee_tot = D(0)
    lots = {'UP': collections.deque(), 'DOWN': collections.deque()}
    hw = None
    pairs = []
    open_pair_done_at = None
    later_add_before_open_done = False
    n_mk = n_tk = 0
    for t, _, kind, x in ev:
        o = x['o']
        s = o['side']
        px = D(str(o['price']))
        if kind == 'SEND':
            if x is first_up or x is first_dn:
                continue
            heavy = 'UP' if up > dn else 'DOWN' if dn > up else None
            role = 'COMP' if heavy and s != heavy else ('EXT' if heavy else 'CYC')
            if open_pair_done_at is None and role != 'COMP' and (x is not first_up and x is not first_dn):
                later_add_before_open_done = True
            print(f"  t+{t:>6}s SEND {role:4} {s:4} px={px} qty={o['qty']} "
                  f"{'maker' if o.get('sent_post_only') else 'TAKER'} -> {o.get('state')} filled={o['filled_qty']}")
            continue
        q = D(str(o['filled_qty']))
        # venue avgPx may be quoted on the long-UP book; use our limit px for maker, avg for taker UP
        fpx = px
        if s == 'UP':
            up += q
        else:
            dn += q
        cost += q * fpx
        fee_tot += x['fee']
        if o.get('sent_post_only'):
            n_mk += 1
        else:
            n_tk += 1
        other = 'DOWN' if s == 'UP' else 'UP'
        rem = q
        while rem > 0 and lots[other]:
            oq, opx = lots[other][0]
            m = min(rem, oq)
            pairs.append((t, m, opx + fpx))
            rem -= m
            if m == oq:
                lots[other].popleft()
            else:
                lots[other][0] = (oq - m, opx)
        if rem > 0:
            lots[s].append((rem, fpx))
        floor = min(up, dn) - cost - fee_tot
        hw = floor if hw is None else max(hw, floor)
        if open_pair_done_at is None and first_up and first_dn and up >= D(str(first_up['o']['qty'])) \
                and dn >= D(str(first_dn['o']['qty'])):
            open_pair_done_at = t
        matched = min(up, dn)
        locked = matched - sum(p[1] * p[2] for p in pairs) if pairs else D(0)
        print(f"  t+{t:>6}s FILL {s:4} {q}@{fpx} fee={x['fee']} | UP={up} DOWN={dn} matched={matched} "
              f"resid={abs(up-dn)} cost={cost} floor={floor:+.4f} hw={hw:+.4f} "
              f"pairs_locked={locked:+.4f}" + (f" PAIR_DONE cost={pairs[-1][2]}" if rem < q else ""))
    print(f"  OPEN pair completed: {'yes at t+'+str(open_pair_done_at)+'s' if open_pair_done_at is not None else 'NO'}; "
          f"later adds before open complete: {later_add_before_open_done}")
    print(f"  completed pairs={len(pairs)} pair costs={[str(p[2]) for p in pairs]} "
          f"maker_fills={n_mk} taker_fills={n_tk} fees={fee_tot}")
    resid_side = 'UP' if up > dn else 'DOWN' if dn > up else None
    if resid_side:
        comp_side = 'DOWN' if resid_side == 'UP' else 'UP'
        lastfill = max((x['t_fill'] for x in sent if x['t_fill'] is not None), default=None)
        tries = [x for x in sent if x['o']['side'] == comp_side and D(str(x['o']['filled_qty'])) == 0]
        print(f"  INCOMPLETE: residual {abs(up-dn)} {resid_side} (avg held {[str(l[1]) for l in lots[resid_side]]}); "
              f"unfilled {comp_side} orders sent={len(tries)} at px={[x['o']['price'] for x in tries][-6:]} "
              f"last at t+{tries[-1]['t_sent'] if tries else '-'}s; refused/not-sent decisions={len(orders)-len(sent)}")
    if hw is not None:
        print(f"  floor high-water={hw:+.4f} final={floor:+.4f} LATE_EROSION={(hw-floor) if hw>floor else 0}")
