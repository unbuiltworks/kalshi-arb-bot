"""MARKET_DOMINANCE v3 on RECORDED windows (owner #251 follow-up). OFFLINE.

Drives the real src step with L5_BTC5M_DACC_MARKET_DOMINANCE on (passed as
an argument, never via env) through deterioration_sim.run_window (BACK
queue fills, same caps) over all 13 eligible windows and reports, per window
and in total: directional (path b) opportunities evaluated / placed, orders
that fill under BACK, net-direction reversals, acquisitions after pairing,
pair vs residual settled P&L, refusal split, idle share.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deterioration_sim as S                        # noqa: E402
from src import l5_btc5m_dynamic_accum as DA         # noqa: E402

ECON = {'DACC_NEGATIVE_MARGINAL_EV'}
ROOM = {'DACC_ROOM_EXHAUSTED', 'DACC_CLIP', 'DACC_GROSS_CEILING', 'DACC_SIDE_CAP',
        'DACC_UNMATCHED_CAP', 'DACC_WINDOW_WORST_CASE', 'DACC_EXPOSURE_CAP',
        'DACC_CAMPAIGN_LOSS_STOP'}
CUT = {'DACC_TOO_LATE'}


def cat(why):
    if why in ECON: return 'econ'
    if why in ROOM: return 'room'
    if why in CUT: return 'cutoff'
    return 'other'


def main():
    WS = [w for w in S.windows() if w['K'] is not None]
    integ = DA.IntegConfig(passive_ticks=0, cycle=True)
    out = ['# MARKET_DOMINANCE v3 on recorded windows (offline; SIMULATED BACK-queue fills)',
           '%-3s %-3s %5s %5s %5s %5s %4s %5s %8s %8s %8s %5s %5s %5s %5s %5s %6s' % (
               '#', 'y', 'evalB', 'plcB', 'plcA', 'fillO', 'rev', 'aftP', 'pair', 'resid', 'net',
               'econ', 'room', 'ceil', 'cut', 'oth', 'idle')]
    tot = dict(evalB=0, plcB=0, plcA=0, fillO=0, rev=0, aftP=0, pair=0.0, resid=0.0, net=0.0,
               econ=0, room=0, ceil=0, cut=0, oth=0, idle=0, steps=0)
    for i, w in enumerate(WS, 1):
        log = []
        r = S.run_window(w, ticks=0, det=None, integ=integ, dom=True, log=log)
        ev = plb = pla = ec = rm = ce = cu = ot = idle = 0
        for st in log:
            tr = st['tr']
            places = [o for o in st['orders'] if o['op'] == 'PLACE']
            for c in tr.get('candidates', []):
                if c.get('path_b_directional') is not None:
                    ev += 1
                if c.get('path_a_completion') == 'DACC_PAIR_CEILING':
                    ce += 1
            if places:
                if tr.get('role') == 'COMPLETE':
                    pla += 1
                else:
                    plb += 1
            else:
                k = cat(tr.get('why'))
                cw = [c.get('why') for c in tr.get('candidates', [])]
                if tr.get('why') == 'DACC_NO_CANDIDATE' and cw and all(x == 'DACC_BOUNDARY_PRICE' for x in cw):
                    k = 'cutoff'           # existing 0.05..0.95 price boundary
                if tr.get('why') in ('DACC_ONE_ORDER_AT_A_TIME', 'DACC_NO_CANDIDATE') or \
                        any(c.get('why') == 'DACC_ONE_ORDER_AT_A_TIME' for c in tr.get('candidates', [])):
                    k = 'resting' if st['had_rest'] else k
                if k == 'econ': ec += 1
                elif k == 'room': rm += 1
                elif k == 'cutoff': cu += 1
                elif k != 'resting': ot += 1
            if not st['had_rest'] and not places:
                idle += 1
        fo = len({f['oid'] for f in r['fills']})
        # net-direction reversals and acquisitions after pairing (from fills)
        sign = 0; rev = 0; aft = 0; up = dn = 0.0
        for f in sorted(r['fills'], key=lambda f: f['ts']):
            if min(up, dn) > 0:
                aft += 1
            if f['side'] == 'UP': up += f['q']
            else: dn += f['q']
            s = (up > dn) - (up < dn)
            if s and sign and s != sign:
                rev += 1
            if s:
                sign = s
        row = dict(evalB=ev, plcB=plb, plcA=pla, fillO=fo, rev=rev, aftP=aft, pair=r['pair'],
                   resid=r['resid'], net=r['pnl'], econ=ec, room=rm, ceil=ce, cut=cu, oth=ot,
                   idle=idle, steps=len(log))
        for k in tot: tot[k] += row[k]
        out.append('%-3d %-3s %5d %5d %5d %5d %4d %5d %+8.4f %+8.4f %+8.4f %5d %5d %5d %5d %5d %5.0f%%' % (
            i, 'UP' if w['y'] else 'DN', ev, plb, pla, fo, rev, aft, r['pair'], r['resid'], r['pnl'],
            ec, rm, ce, cu, ot, 100.0 * idle / max(1, len(log))))
    out.append('%-7s %5d %5d %5d %5d %4d %5d %+8.4f %+8.4f %+8.4f %5d %5d %5d %5d %5d %5.0f%%' % (
        'TOTAL', tot['evalB'], tot['plcB'], tot['plcA'], tot['fillO'], tot['rev'], tot['aftP'],
        tot['pair'], tot['resid'], tot['net'], tot['econ'], tot['room'], tot['ceil'], tot['cut'],
        tot['oth'], 100.0 * tot['idle'] / tot['steps']))
    out.append('columns: evalB = side-steps where the directional path was evaluated; plcB/plcA = '
               'directional / completion PLACEs; fillO = distinct orders that filled (BACK); rev = '
               'net-inventory sign flips; aftP = fills while already paired; refusal steps: econ = '
               'NEGATIVE_MARGINAL_EV, room = ROOM_EXHAUSTED or a cap, cut = TOO_LATE or both sides outside the existing 0.05..0.95 price boundary (the replay stops at t=255 s, before the 45 s no-entry cutoff), oth = other '
               '(steps with our order resting are not refusals); ceil = side-steps whose COMPLETION '
               'path was refused by the pair ceiling; idle = steps with no resting order and no PLACE.')
    txt = '\n'.join(out)
    print(txt)
    open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dom_replay_out.txt'), 'w').write(txt + '\n')


if __name__ == '__main__':
    main()
