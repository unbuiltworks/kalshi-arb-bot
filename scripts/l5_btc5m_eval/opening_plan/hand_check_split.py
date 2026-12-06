"""Hand check of the evaluator split-inventory correction (ee62b4f79) on constructed states.

usage: python3 -I hand_check_split.py <worktree with the corrected src/l5_action_value.py> [<base worktree>]
For each state the expected ev_trading is computed by hand from the definition
  ev_trading = P(fill) * (completed * completion_edge + excess * opening_edge - q * fee)
with completed = min(q, max(0, held_other - held_side)) and compared with the module output.
"""
import sys
from decimal import Decimal as D
sys.dont_write_bytecode = True


def load(root):
    import importlib.util
    spec = importlib.util.spec_from_file_location('av_%d' % abs(hash(root)), root + '/src/l5_action_value.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


PF, CE, OE = D('0.5'), D('0.02'), D('-0.03')
MODEL = {'qty_grid': ['0.02', '0.05', '0.08'], 'maker_depths': [0], 'fill_prob': {0: str(PF)},
         'maker_edge': {0: str(OE)}, 'completion_edge': str(CE),
         'continuation': {'0:mid': {'p_complete': '0.4', 'edge': '0.05'}}}
BOOK = {'bid': '0.48', 'ask': '0.50', 'bid_shares': '50', 'ask_shares': '50'}   # UP 0.48/0.50, DOWN 0.50/0.52
STATES = [
    # name, inventory {UP:(q,c), DOWN:(q,c)}, side bought, qty
    ('deficit-only buy (DOWN 0.02 vs UP deficit 0.05)', {'UP': ('0.05', '0.025'), 'DOWN': ('0', '0')}, 'DOWN', '0.02'),
    ('buy overshooting the deficit (DOWN 0.08 vs deficit 0.05)', {'UP': ('0.05', '0.025'), 'DOWN': ('0', '0')}, 'DOWN', '0.08'),
    ('heavy-side buy (UP 0.05 while UP is heavy)', {'UP': ('0.05', '0.025'), 'DOWN': ('0', '0')}, 'UP', '0.05'),
    ('no deficit, balanced book (DOWN 0.05)', {'UP': ('0.05', '0.025'), 'DOWN': ('0.05', '0.024')}, 'DOWN', '0.05'),
    ('flat, no inventory (UP 0.05)', {'UP': ('0', '0'), 'DOWN': ('0', '0')}, 'UP', '0.05'),
]


def run(AV):
    rows = []
    for name, inv, side, q in STATES:
        I = {AV.UP: (D(inv['UP'][0]), D(inv['UP'][1])), AV.DOWN: (D(inv['DOWN'][0]), D(inv['DOWN'][1]))}
        r = AV.evaluate(inv=I, book=BOOK, working=[], t=30.0, limits={}, model=MODEL, top=1000)
        px = D('0.48') if side == 'UP' else D('0.50')
        c = [x for x in r['top'] if x['kind'] == 'MAKER' and x['side'] == side and D(x['price']) == px
             and D(x['qty']) == D(q)]
        assert len(c) == 1, (name, len(c))
        c = c[0]
        o = 'DOWN' if side == 'UP' else 'UP'
        deficit = max(D(0), D(inv[o][0]) - D(inv[side][0]))
        comp = min(D(q), deficit)
        exc = D(q) - comp
        hand_trade = PF * (comp * CE + exc * OE)
        hand_cont = PF * exc * D('0.4') * D('0.05')
        rows.append((name, c['value']['ev_trading'], str(hand_trade), c['value']['ev_continuation'], str(hand_cont)))
    return rows


if __name__ == '__main__':
    for root in sys.argv[1:]:
        print('==', root)
        for name, et, ht, ec, hc in run(load(root)):
            ok = D(et) == D(ht) and D(ec) == D(hc)
            print('  %-58s ev_trading %-10s hand %-10s | ev_cont %-10s hand %-10s %s'
                  % (name, D(et).normalize(), D(ht).normalize(), D(ec).normalize(), D(hc).normalize(),
                     'OK' if ok else 'DIFFERS'))
