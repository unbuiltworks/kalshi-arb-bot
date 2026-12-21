"""Dec 14 C8 STEP submissions vs terminal SESSION_REPORT rows. No IDs or
balances. The two lists are independent. Never assign a terminal state by
position in a list. STEP fill observations are incomplete in 05:35.
"""
from collections import Counter
from decimal import Decimal as D
import json
from pathlib import Path

import pytest

from tests.test_l5_c8_prepair_comparison import H, IP, ENV, W, clean

ROOT = Path(__file__).parent / 'fixtures'
ACTIONS = json.loads((ROOT / 'l5_c8_actions_20261214.json').read_text())
DEPTH = ROOT / 'l5_c8_public_quotes_20261214.json'


def key(row):
    side, price, qty = row[:3]
    return side, D(price), D(qty)


def test_terminal_accounting():
    outcomes = Counter()
    missing = {}
    assert len(ACTIONS) == 24
    for window, r in ACTIONS.items():
        assert Counter(key(o[1:]) for o in r['placed']) == Counter(map(key, r['orders']))
        q = {'UP': D(0), 'DOWN': D(0)}
        cost = D(0)
        for side, px, size, filled, state in r['orders']:
            outcomes[state] += 1
            assert D(filled) == (D(size) if state == 'FILLED' else 0)
            q[side] += D(filled)
            cost += D(filled)*D(px)
        assert cost == D(r['cost'])
        assert min(q.values()) - cost == D(r['final'])
        if len(r['fills']) != r['n']:
            missing[window] = r['n'] - len(r['fills'])
    assert missing == {'0535': 1}
    assert outcomes == Counter(FILLED=84, REJECTED=20, CANCELED=41)


@pytest.mark.parametrize('window', sorted(ACTIONS))
def test_opening_and_trace(tmp_path, monkeypatch, window):
    r = ACTIONS[window]
    monkeypatch.setattr(H, 'SRC', str(DEPTH))
    monkeypatch.setitem(H.ARMS, 'control', dict(ENV, **{W.PREPAIR_ACCUM_ENV:'OFF'}))
    sim = H.run(tmp_path, monkeypatch, window, 'control', None)
    IP.invariants(sim, takers=0)
    actual = [key(o[1:]) for o in r['placed']]
    sent = [(o['side'], D(str(o['price'])), D(str(o['qty']))) for o in sim.venue.sent]
    assert sent[:2] == actual[:2]
    # Diagnose discrepancies only. Never feed terminal labels to the strategy.
    opening = set(actual[:2])
    states = {k: {o[4] for o in r['orders'] if key(o) == k} for k in opening}
    assert all(len(v) == 1 for v in states.values())
    filled = {key((o['side'], str(o['price']), str(o['qty'])))
              for oid, o in sim.venue.by_oid.items() if D(str(sim.venue.cum[oid])) > 0}
    rejected = {k for k in opening if states[k] == {'REJECTED'}}
    assert all(actual.count(k) == sent.count(k) == 1 for k in rejected)
    delay = next(row['t'] for row in sim.trace if row['sent']) - r['placed'][0][0]
    print('ACTION', window, round(delay, 2), int(actual == sent),
          len(rejected), len(rejected & filled), len(sent))


def test_recorded_first_decisions(monkeypatch):
    """Feed only the first pricing observation to the seed planner.
    Historical comparisons are made after the decision. No future fills.
    """
    import os
    for name in list(os.environ):
        if name.startswith("L5_BTC5M_"):
            monkeypatch.delenv(name)
    cfg = W.config({W.PARAMS_ENV: '{"phased":2,"two_sided_open":true}'})
    for window, rows in json.loads(DEPTH.read_text()).items():
        t, bid, ask, *_ = rows[0]
        orders, _ = W.propose_set(
            qty=dict(UP=D(0), DOWN=D(0)), cost=dict(UP=D(0), DOWN=D(0)),
            pending=[], fills=[], book=dict(bid=bid, ask=ask),
            t_in_window_s=t, cfg=cfg, limits=W.TWO_SIDED_LIMITS, cap_usd=D(2))
        observed = ACTIONS[window]['placed'][:2]
        assert all(row[0] == t for row in observed)
        assert [(o['side'], o['price'], o['qty']) for o in orders] == [
            key(row[1:]) for row in observed], window
