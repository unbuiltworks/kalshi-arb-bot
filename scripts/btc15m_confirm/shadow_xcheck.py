"""Task 4: the BTC15m straddle shadow (`l5-btc15m-straddle-shadow`, BTC5M_STRADDLE_SHADOW rows) against the recorder
tape. The shadow is a fixed 0.08/0.08 straddle whose fills are judged by polled touch dips; it is NOT the controller.
For every shadow window that is also on the tape, the same 1-share bids at 0.08 on both sides from t = 3.5 s are
replayed with engine.Sim under THROUGH (opposite touch reaches 0.08), BACK and FRONT (signed-print queue), and
compared with the shadow's own fill flags and pnl_per_share. SHADOW and REPLAY only; nothing here is realized.
usage: python3 shadow_xcheck.py SHADOW_LOG_JSON TAPE_DIR OUTCOMES_JSON OUT_JSON"""
import sys, os, json, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as E
import run_replay as L

logf, tape, outcomes, outp = sys.argv[1:5]
dec = json.JSONDecoder(); SH = {}
for e in json.load(open(logf))['deploy']:
    m = e.get('message', '')
    if m.startswith('BTC5M_STRADDLE_SHADOW ') and '{' in m:
        o, _ = dec.raw_decode(m[m.index('{'):])
        if o.get('usable'): SH[o['market']] = o
W = L.load_15m(tape, outcomes)
PX = float(next(iter(SH.values()))['price'])


def replay(events, model, up_won):
    sim = E.Sim(None, None, model, 900.0, None)
    for side in ('UP', 'DOWN'):
        sim.n += 1; sim.orders.append(E.Order(sim.n, side, PX, 1.0, True, 'SHADOW_XCHECK', E.FIRST_STEP_S, 0.5))
    for e in events:
        if e[1] > 900.0 - E.CANCEL_LEAD_S: break
        if e[0] == 'L':
            if e[2] is not None: sim.on_book(e[1], e[2], definite=True)
        elif model != 'THROUGH': sim.on_trade(e[1], e[2], e[3], e[4])
    q = {s: sim.inv[s][0] for s in ('UP', 'DOWN')}
    pnl = sum(q[s] * ((1.0 if (s == 'UP') == up_won else 0.0) - PX) for s in q)
    return {s: q[s] >= 1 - E.EPS for s in q}, pnl


both = sorted(set(SH) & set(W), key=L.w0_of)
res = {'windows_shadow': len(SH), 'windows_on_tape': len(both), 'price': PX, 'models': {}}
sh_cases = collections.Counter(SH[s]['case'] for s in SH)
sh_pnl = sum(float(SH[s]['pnl_per_share']) for s in SH)
res['shadow_all'] = {'cases': dict(sh_cases), 'pnl_per_share_total': sh_pnl, 'pnl_per_share_w': sh_pnl / len(SH)}
print('SHADOW (all usable windows %d): cases %s, pnl_per_share total %+.2f (%+.4f per window per share)'
      % (len(SH), dict(sh_cases), sh_pnl, sh_pnl / len(SH)))
won_disagree = sum(1 for s in both if (SH[s]['won'] == 'UP') != W[s][1])
print('windows on both shadow and tape: %d; settlement disagreements %d' % (len(both), won_disagree))
sp = sum(float(SH[s]['pnl_per_share']) for s in both)
print('  shadow on these: pnl/share total %+.2f (%+.4f/w)' % (sp, sp / len(both)))
for model in ('THROUGH', 'BACK', 'FRONT'):
    agree = collections.Counter(); tot = 0.0
    for s in both:
        f, pnl = replay(W[s][0], model, W[s][1]); tot += pnl
        for side, key in (('UP', 'up_t'), ('DOWN', 'down_t')):
            agree[(SH[s][key] is not None, f[side])] += 1
    res['models'][model] = {'pnl_per_share_total': tot, 'pnl_per_share_w': tot / len(both),
                            'side_fill_agreement': {'shadow_yes_tape_yes': agree[(True, True)],
                                                    'shadow_yes_tape_no': agree[(True, False)],
                                                    'shadow_no_tape_yes': agree[(False, True)],
                                                    'shadow_no_tape_no': agree[(False, False)]}}
    print('  tape %-7s pnl/share total %+.2f (%+.4f/w) | side fills shadow&tape %d, shadow only %d, tape only %d, neither %d'
          % (model, tot, tot / len(both), agree[(True, True)], agree[(True, False)], agree[(False, True)], agree[(False, False)]))
json.dump(res, open(outp, 'w'), indent=1)
