import io
import json
import os
import socket
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', '..', 'scripts', 'l5_btc5m_eval', 'event_data'))
import pmdata_analysis as P  # noqa: E402  (blocks the network on import)
import synth_tape as T  # noqa: E402

SLUGS = ['cpc-btc-updown-5m-2026-11-11-0045z', 'cpc-btc-updown-5m-2026-11-08-0235z']


@pytest.fixture(scope='module')
def run(tmp_path_factory):
    root = tmp_path_factory.mktemp('state')
    raw = {}
    for i, s in enumerate(SLUGS):
        l2, tr, info = T.window(s, seed=i, rate_hz=6.0)
        raw[s] = (l2, tr)
        for k, df in (('l2', l2), ('trades', tr)):
            d = root / 'pmdata' / 'polymarket_us' / k / '2026' / '11' / s[-13:-11]
            d.mkdir(parents=True, exist_ok=True)
            df.to_parquet(d / (s + '.parquet'))
    out = io.StringIO()
    rc = P.main(root=str(root), out=out)
    return rc, out.getvalue(), root, raw


def test_sockets_blocked():
    for f in (lambda: socket.socket(), lambda: socket.create_connection(('example.com', 443)),
              lambda: socket.getaddrinfo('example.com', 443)):
        with pytest.raises(P.NetworkBlocked):
            f()


def test_output_lines_shape_and_size(run):
    rc, text, root, _ = run
    lines = text.strip().splitlines()
    assert rc == 0
    assert [l.split(' ', 1)[0] for l in lines] == ['L5_PMDATA_ANALYSIS_WINDOW'] * 2 + ['L5_PMDATA_ANALYSIS_SUMMARY']
    for l in lines:
        assert len(l) < 60_000
        json.loads(l.split(' ', 1)[1])
    s = json.loads(lines[-1].split(' ', 1)[1])
    assert s['windows'] == 2 and len(s['missing_expected']) == 8
    for st in P.STRATS:
        for v in ('|forced_rebalance', '|no_forced_rebalance'):
            assert st + v in s['strategies']
    w = json.loads(lines[0].split(' ', 1)[1])
    assert set(w) >= {'audit', 'settlement', 'markouts', 'simulations', 'losing_window_diagnostics'}


def test_written_files_match_printed(run):
    _, text, root, _ = run
    d = os.path.join(root, 'pmdata', 'analysis')
    (rid,) = os.listdir(d)
    assert sorted(os.listdir(os.path.join(d, rid))) == ['summary.json', 'windows.jsonl']
    wl = open(os.path.join(d, rid, 'windows.jsonl')).read().splitlines()
    printed = [l.split(' ', 1)[1] for l in text.splitlines() if l.startswith('L5_PMDATA_ANALYSIS_WINDOW')]
    assert wl == printed


def test_no_raw_rows_in_output(run):
    _, text, root, raw = run
    d = os.path.join(root, 'pmdata', 'analysis')
    blob = text + ''.join(open(os.path.join(dp, f)).read() for dp, _, fs in os.walk(d) for f in fs)
    for col in ('bid_prices', 'offer_sizes', 'trade_id', 'local_timestamp', 'taker_intent'):
        assert '"%s"' % col not in blob
    for l2, tr in raw.values():
        for tid in tr.trade_id.head(50):
            assert '"%s"' % tid not in blob
        for ts in list(tr.timestamp.head(20)) + list(l2.timestamp.head(20)):
            assert ts.isoformat() not in blob
        # no trade (price, quantity) pair and no book level list is echoed
        for p, q in zip(tr.price.head(200), tr.quantity.head(200)):
            assert '[%r, %r]' % (float(p), float(q)) not in blob
        for bp in l2.bid_prices.head(50):
            if len(bp) >= 3:
                assert json.dumps([float(x) for x in bp]) not in blob
    for key in ('"quantity"', '"price"', '"bids"', '"asks"', '"exch"'):
        assert key not in blob


def test_fee_rounding():
    assert P.fee(0.5, 5) == 0.12          # 0.095*5*0.25 = 0.11875 -> 0.12
    assert P.fee(0.9, 1) == 0.01


def test_sim_accounting_consistency(run):
    _, text, _, _ = run
    for l in text.splitlines()[:-1]:
        w = json.loads(l.split(' ', 1)[1])
        for k, v in w['simulations'].items():
            if v['settled_net'] is None:
                continue
            assert abs(v['paired_pnl'] + (v['residual_pnl'] or 0) - v['fees_taker_modelled'] - v['settled_net']) < 1e-3
            assert v['up_shares'] <= P.CAP_CLIPS * P.CLIP + 1e-6 + (30 if 'forced' in k or k.startswith(('C_', 'D_'))
                                                                    else 0)
            if k.startswith('A_PURE_MAKER') and 'no_forced' in k:
                assert v['taker_fills'] == 0


def test_friday_notional_cap_and_dropped_fields(run):
    _, text, _, _ = run
    for f in ('"final_best_bid"', '"final_best_ask"', '"last_trade_px"', 'mid_path'):
        assert f not in text
    s = json.loads(text.splitlines()[-1].split(' ', 1)[1])
    assert s['params']['taker_notional_max_per_order'] == 0.10
    for l in text.splitlines()[:-1]:
        w = json.loads(l.split(' ', 1)[1])
        assert {'move_ticks_up', 'realized_vol_ticks'} <= set(w['price_features'])


def test_notional_cap_unit():
    import numpy as np

    class FakePath:
        t = np.array([0], dtype=np.int64)
        bb, ba, bq, aq = np.array([0.4]), np.array([0.5]), np.array([100.0]), np.array([100.0])

        def at(self, ns):
            return 0
    cap = P.Sim('FRIDAY', 0, FakePath())
    unc = P.Sim('B_MAKER_SELECTIVE_COMPLETION|uncapped', 0, FakePath())
    assert cap.take('UP', 1.0, 0.99, 5, 'taker_completion') == 0.2        # 0.2 * 0.50 = $0.10
    assert unc.take('UP', 1.0, 0.99, 5, 'taker_completion') == 5
    assert cap.take('UP', 1.0, 0.99, 5, 'x', pair_ref=0.41) == 0.0        # 0.41 + 0.50 > 0.90
