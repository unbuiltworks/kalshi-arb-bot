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


def _windows(text, section='core'):
    out = [json.loads(l.split(' ', 1)[1]) for l in text.splitlines() if l.startswith('L5_PMDATA_ANALYSIS_WINDOW')]
    return [w for w in out if w['section'] == section]


def _summ(text, section='core', split=None):
    out = [json.loads(l.split(' ', 1)[1]) for l in text.splitlines() if l.startswith('L5_PMDATA_ANALYSIS_SUMMARY')]
    return [x for x in out if x['section'] == section and (split is None or x.get('split') == split)][0]


def test_sockets_blocked():
    for f in (lambda: socket.socket(), lambda: socket.create_connection(('example.com', 443)),
              lambda: socket.getaddrinfo('example.com', 443)):
        with pytest.raises(P.NetworkBlocked):
            f()


def test_output_lines_shape_and_size(run):
    rc, text, root, _ = run
    lines = text.strip().splitlines()
    assert rc == 0
    # two sections per window; summaries: core + lock experiment ALL / TRAIN / HELDOUT (two window dates)
    assert [l.split(' ', 1)[0] for l in lines] == ['L5_PMDATA_ANALYSIS_WINDOW'] * 4 + ['L5_PMDATA_ANALYSIS_SUMMARY'] * 4
    for l in lines:
        assert len(l) < 60_000
        assert json.loads(l.split(' ', 1)[1])['schema_version'] == 'pmdata-analysis-v2'
    assert [json.loads(l.split(' ', 1)[1])['section'] for l in lines[:4]] == ['core', 'lock_experiment'] * 2
    s = _summ(text)
    assert 'supersedes' in s
    assert s['windows'] == 2 and len(s['missing_expected']) == 8
    for st in P.STRATS:
        for v in ('|forced_rebalance', '|no_forced_rebalance'):
            assert st + v in s['strategies']
    w = json.loads(lines[0].split(' ', 1)[1])
    assert set(w) >= {'audit', 'settlement', 'markouts', 'simulations', 'losing_window_diagnostics', 'tie',
                      'tie_sensitivity_cons_vs_opt', 'markout_censoring'}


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
    for w in _windows(text):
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
    s = _summ(text)
    assert s['params']['taker_notional_max_per_order'] == 0.10
    for w in _windows(text):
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


# ================================================================================ v2 regression fixtures
NS = P.NS
START = 1_800_000_000 * NS


def _book(t_s, bids, asks):
    return dict(exch=START + int(round(t_s * NS)), bids=dict(bids), asks=dict(asks))


def _trade(t_s, px, qty, aggr):
    return dict(exch=START + int(round(t_s * NS)), px=px, qty=qty, aggr=aggr)


BIDS = {0.50: 10.0, 0.49: 10.0, 0.48: 10.0}
ASKS = {0.52: 10.0, 0.53: 10.0, 0.54: 10.0}


def _a_pure(applied, trs, tie):
    r = P.run_strategy('A_PURE_MAKER', applied, trs, P.B.Path(applied), START, None, False,
                       P.X.order_events(applied, trs, tie))
    return r['shares_by_kind'].get('maker', 0.0)


def test_fix1_tied_timestamp_no_double_queue_consumption():
    """Touch bid 0.50 shows 10; a 6-lot sell prints at T and the book at the SAME T shows the post-trade 4.
    Contract order (trade, then post-trade book): 6 of the 10 ahead are consumed -> no fill. The v1 order
    (book first) shrank ahead to 4 and then subtracted the same 6 again -> a phantom 2-share fill."""
    applied = [_book(-1, BIDS, ASKS), _book(1.5, {**BIDS, 0.50: 4.0}, ASKS)]
    trs = [_trade(1.5, 0.50, 6.0, -1)]
    assert _a_pure(applied, trs, 'CONS') == 0.0
    assert _a_pure(applied, trs, 'OPT') == 2.0                   # the optimistic bound == the v1 behaviour
    assert P.run_strategy('A_PURE_MAKER', applied, trs, P.B.Path(applied), START, None, False)['maker_fills'] == 0
    # no tie -> both orders agree
    applied2 = [_book(-1, BIDS, ASKS), _book(1.6, {**BIDS, 0.50: 4.0}, ASKS)]
    assert _a_pure(applied2, trs, 'CONS') == _a_pure(applied2, trs, 'OPT') == 0.0
    ev = P.X.order_events(applied, trs, 'CONS')
    assert [k for _, k, _ in ev] == [0, 1, 0] and [k for _, k, _ in P.X.order_events(applied, trs, 'OPT')] == [0, 0, 1]


def _frames(seq=None):
    import pandas as pd
    ts = lambda s: pd.Timestamp(START + int(s * NS), unit='ns', tz='UTC')            # noqa: E731
    l2 = pd.DataFrame([T._row('m', START + int(s * NS), START + int(s * NS) + 1000, b, ASKS, 'MARKET_STATE_OPEN')
                       for s, b in ((-1, BIDS), (1.5, {**BIDS, 0.50: 4.0}))])
    tr = pd.DataFrame([dict(market_slug='m', timestamp=ts(s), local_timestamp=ts(s), event_type='trade', price=px,
                            quantity=q, trade_id='x%d' % i, maker_side='ORDER_SIDE_BUY',
                            maker_intent='ORDER_INTENT_BUY_LONG', taker_side='ORDER_SIDE_SELL',
                            taker_intent='ORDER_INTENT_SELL_LONG', state='TRADE_STATE_NEW')
                       for i, (s, px, q) in enumerate(((1.5, 0.50, 6.0), (2.2, 0.50, 1.0)))])
    if seq:
        l2['sequence'], tr['sequence'] = seq[0], seq[1]
    return l2, tr


def test_fix1_tie_counts_bounds_and_authoritative_sequence():
    applied, path, trs, tie = P.tape(*_frames(), START)
    assert (tie['trades_in_window'], tie['trades_tied_with_book'], tie['tied_timestamps']) == (2, 1, 1)
    assert tie['order_source'].startswith('none') and tie['primary'] == 'CONS' and tie['tied_trade_share'] == 0.5
    assert tie['evs']['CONS'] != tie['evs']['OPT']
    assert _a_pure(applied, trs, 'CONS') == 0.0 and _a_pure(applied, trs, 'OPT') > 0
    # sequence says trade (2) precedes the tied book (3): both bounds collapse onto the trade-first order
    applied, path, trs, tie = P.tape(*_frames(([1, 3], [2, 4])), START)
    assert tie['order_source'] == 'sequence:sequence' and tie['primary'] == 'SEQUENCE'
    assert tie['evs']['CONS'] == tie['evs']['OPT'] and [k for _, k, _ in tie['evs']['CONS']] == [0, 1, 0, 1]
    # sequence says the tied book (2) precedes the trade (3): book first in both
    applied, path, trs, tie = P.tape(*_frames(([1, 2], [3, 4])), START)
    assert [k for _, k, _ in tie['evs']['CONS']] == [0, 0, 1, 1] == [k for _, k, _ in tie['evs']['OPT']]


def test_fix2_pooled_markout_uses_per_horizon_finite_count():
    recs = [dict(markouts={'S|all': dict(n=10, shares=1.0, mid_60s=dict(mean=0.02, n=2, p50=0.0))}),
            dict(markouts={'S|all': dict(n=10, shares=1.0, mid_60s=dict(mean=-0.01, n=8, p50=0.0),
                                         mid_1s=dict(mean=0.01, n=10, p50=0.0))})]
    m = P.pool_markouts(recs)['S|all']
    assert m['n'] == 20 and m['windows'] == 2
    assert m['mid_60s'] == dict(mean=-0.004, n=10, window_mean=0.005, windows=2)     # v1: -0.04 / 20 = -0.002
    assert m['mid_1s'] == dict(mean=0.01, n=10, window_mean=0.01, windows=1)         # v1: 0.1 / 20 = 0.005


def test_fix3_markouts_pre_mid_buckets_and_censoring():
    two = lambda b, a: ({b: 10.0}, {a: 10.0})                                         # noqa: E731
    applied = [_book(-1, *two(0.50, 0.52)), _book(9, *two(0.50, 0.52)), _book(10.5, *two(0.49, 0.51)),
               _book(250, *two(0.49, 0.51)), _book(255, {0.49: 10.0}, {}), _book(262, *two(0.40, 0.42))]
    trs = [_trade(10, 0.50, 2.0, -1),       # A: fresh pre-trade book; only the 1 s horizon has a fresh book
           _trade(100, 0.49, 1.0, -1),      # C: pre-trade book 89.5 s old -> dropped
           _trade(250.5, 0.49, 3.0, -1),    # B: 5 s one-sided, 10/30 s stale, 60 s beyond the window close
           _trade(256, 0.49, 1.0, -1)]      # D: one-sided pre-trade book (NaN pre-mid)
    mk, cen = P.markouts(applied, P.B.Path(applied), trs, START)
    assert cen == dict(trades_with_side=4, trades_at_touch=3, pre_book_stale=1, pre_mid_nan=1,
                       horizon_crosses_close=2, horizon_book_stale=9, horizon_mid_nan=2, horizon_obs_kept=2)
    a = mk['UP_BID_hit_by_sell|all']
    assert a['n'] == 3 and a['shares'] == 6.0
    assert a['mid_1s'] == dict(mean=0.005, n=2, p50=0.005)          # A: 0.50 - 0.50 ; B: 0.50 - 0.49
    assert a['pre_1s'] == dict(mean=-0.005, n=2, p50=-0.005)        # A: 0.50 - 0.51 ; B: 0.50 - 0.50
    assert not any(k.endswith(('_5s', '_10s', '_30s', '_60s')) for k in a)
    assert set(mk) == {'UP_BID_hit_by_sell|' + b for b in ('all', 'depth_lt50', 'px_40_60', 'tte_gt180',
                                                             'tte_le60')}
    assert mk['UP_BID_hit_by_sell|tte_gt180']['pre_1s'] == dict(mean=-0.01, n=1)      # bucket rows: mean + n
    assert mk['UP_BID_hit_by_sell|tte_le60']['n'] == 2 and 'micro_1s' not in mk['UP_BID_hit_by_sell|tte_le60']


# ================================================================================ lock experiment
def _arm(applied, trs, key, **par):
    Pm = P.X.Params(**dict(P.LOCK_PARAMS, **par))
    arm = dict(P.X.arms(Pm))[key]
    return P.X.run_arm(arm, applied, trs, P.X.order_events(applied, trs, arm['bound']), START, True, Pm)


UPBID = [_trade(2.0, 0.50, 10.0, -1), _trade(2.0, 0.49, 20.0, -1)]      # sweep: our 0.49 bid fills 5 behind 10
RALLY = _book(3.0, {0.56: 3.0, 0.55: 10.0}, {0.58: 10.0})               # DOWN asks: 3 @ 0.44, 10 @ 0.45


def test_lock_adaptive_locks_fixed_does_not_maker_only_misses():
    applied = [_book(-1, BIDS, ASKS), RALLY]
    ad = _arm(applied, UPBID, 'T1|TAKER_LOCK_ADAPTIVE|CONS')
    e, h, p = ad['executable_modeled_fills'], ad['hypothetical_opportunities'], ad['payoff']
    # 5 UP @ 0.49 (2.45) + taker 3 @ 0.44 + 2 @ 0.45 (2.22) + fee 0.095 * 1.2342 = 0.117 -> 0.12
    assert (p['up_shares'], p['down_shares'], p['cost_all_in'], p['fees_taker_modelled']) == (5.0, 5.0, 4.79, 0.12)
    assert p['net_if_up'] == p['net_if_down'] == p['floor'] == 0.21 and p['locked_at_close']
    assert p['settled_net'] == 0.21 and p['settled_label'] == 'HYPOTHETICAL_SETTLED_INFERRED'
    assert (e['maker_fills'], e['taker_attempts'], e['taker_full'], e['locks'], e['lock_by']) == (1, 1, 1, 1,
                                                                                                 {'taker': 1})
    assert e['time_to_first_lock_s'] == 3.17 and e['first_fill_to_lock_s'] == 1.17
    assert h['opp_episodes_event_level'] == 1 and h['missed_opp_seconds'] == 0
    assert e['guard_rejections'].get('LOWERS_SECURED_FLOOR', 0) > 0        # no replenish below the secured floor
    # Friday fixed rule: 0.49 + 0.44 > 0.90 -> never takes; the same book is a (missed) hypothetical opportunity
    for key in ('T1|TAKER_LOCK_FIXED|CONS', 'T1|MAKER_ONLY|CONS'):
        r = _arm(applied, UPBID, key)
        assert r['executable_modeled_fills']['taker_attempts'] == 0 and r['executable_modeled_fills']['locks'] == 0
        assert r['payoff']['floor'] == -2.45 and not r['payoff']['locked_at_close']
        ho = r['hypothetical_opportunities']
        assert ho['opp_seconds'] == ho['missed_opp_seconds'] == 296 and ho['first_opp_s'] == 4
        assert ho['opp_seconds_by_minute'] == [56, 60, 60, 60, 60] and ho['stranded_seconds'] == 297
    # 2 ticks below the best bid quotes 0.48: the same sweep leaves it 10 behind -> no fill at all
    assert _arm(applied, UPBID, 'T2|MAKER_ONLY|CONS')['executable_modeled_fills']['maker_fills'] == 0
    # fee sensitivity changes only the modelled fee
    assert _arm(applied, UPBID, 'T1|TAKER_LOCK_ADAPTIVE|CONS|theta0.07')['payoff']['fees_taker_modelled'] == 0.09
    assert _arm(applied, UPBID, 'T1|TAKER_LOCK_ADAPTIVE|CONS|theta0.12')['payoff']['floor'] == 0.18


def test_lock_latency_unsuccessful_attempt_and_partial_fill():
    gone = [_book(-1, BIDS, ASKS), RALLY, _book(3.1, {0.50: 10.0}, {0.58: 10.0})]        # bid pulled in 100 ms
    r = _arm(gone, UPBID, 'T1|TAKER_LOCK_ADAPTIVE|CONS')['executable_modeled_fills']
    assert (r['taker_attempts'], r['taker_unsuccessful'], r['taker_full'], r['locks']) == (1, 1, 0, 0)
    fast = _arm(gone, UPBID, 'T1|TAKER_LOCK_ADAPTIVE|CONS|lat0.05')['executable_modeled_fills']
    assert (fast['taker_full'], fast['locks']) == (1, 1)
    part = [_book(-1, BIDS, ASKS), RALLY, _book(3.1, {0.56: 3.0, 0.50: 10.0}, {0.58: 10.0})]
    r = _arm(part, UPBID, 'T1|TAKER_LOCK_ADAPTIVE|CONS')
    e = r['executable_modeled_fills']
    # 3 @ 0.44 within the 0.45 limit (partial); the eaten level is not reused: the re-plan takes 2 @ 0.50
    assert (e['taker_partial'], e['taker_full'], e['taker_attempts']) == (1, 1, 2)
    assert r['payoff']['cost_all_in'] == 4.89 and r['payoff']['floor'] == 0.11 and e['locks'] == 1


def test_lock_queue_and_tie_bounds():
    # tie: 6 sell at our 0.49 level and the post-trade book (4 left) share one exchange timestamp
    applied = [_book(-1, BIDS, ASKS), _book(2.0, {**BIDS, 0.49: 4.0}, ASKS)]
    trs = [_trade(2.0, 0.49, 6.0, -1)]
    assert _arm(applied, trs, 'T1|MAKER_ONLY|CONS')['executable_modeled_fills']['maker_shares'] == 0.0
    assert _arm(applied, trs, 'T1|MAKER_ONLY|OPT')['executable_modeled_fills']['maker_shares'] == 2.0
    # queue: 10 join behind us, then 8 disappear without a trade. CONS: all 8 were behind; OPT: ahead of us
    applied = [_book(-1, BIDS, ASKS), _book(0.5, {**BIDS, 0.49: 20.0}, ASKS),
               _book(1.0, {**BIDS, 0.49: 12.0}, ASKS)]
    trs = [_trade(2.0, 0.49, 5.0, -1)]
    assert _arm(applied, trs, 'T1|MAKER_ONLY|CONS')['executable_modeled_fills']['maker_shares'] == 0.0
    assert _arm(applied, trs, 'T1|MAKER_ONLY|OPT')['executable_modeled_fills']['maker_shares'] == 3.0


def test_lock_cancel_race_fill_and_caps():
    # touch drops at 4.5 s; the re-price at the 5 s mark leaves the old 0.49 bid live until 5.174 s
    applied = [_book(-1, BIDS, ASKS), _book(4.5, {0.47: 10.0, 0.46: 10.0}, ASKS)]
    r = _arm(applied, [_trade(5.1, 0.47, 30.0, -1)], 'T1|MAKER_ONLY|CONS')['executable_modeled_fills']
    assert (r['maker_fills'], r['cancel_race_fills'], r['reprices']) == (1, 1, 1)
    # a seller every 6 s for the whole window: the per-side cap (6 clips of 5) is never exceeded
    trs = [_trade(1 + 6 * i, 0.40, 100.0, -1) for i in range(49)]
    r = _arm([_book(-1, BIDS, ASKS)], trs, 'T1|MAKER_ONLY|CONS')
    assert r['payoff']['up_shares'] == P.CAP_CLIPS * P.CLIP == 30.0 and r['payoff']['down_shares'] == 0.0
    assert r['payoff']['max_capital'] == 14.7


def test_lock_output_separation_pooling_and_holdout(run):
    _, text, _, _ = run
    X = P.X
    assert X.holdout_dates(['2026-11-08']) == [] and X.holdout_dates(['2026-11-08'] * 3) == []
    assert X.holdout_dates(['2026-11-08', '2026-11-09', '2026-11-10', '2026-11-10']) == ['2026-11-10']
    assert X.holdout_dates(['2026-11-%02d' % d for d in range(8, 15)]) == ['2026-11-13', '2026-11-14']
    keys = [k for k, _ in X.arms(X.Params())]
    assert len(keys) == 28 and len(set(keys)) == 28
    locks = _windows(text, 'lock_experiment')
    for w in locks:
        assert set(w['arms']) == set(keys)
        for a in w['arms'].values():
            assert set(a) == {'hypothetical_opportunities', 'executable_modeled_fills', 'payoff'}
            p, e = a['payoff'], a['executable_modeled_fills']
            assert p['up_shares'] <= 30.0 and p['down_shares'] <= 30.0
            assert p['floor'] == min(p['net_if_up'], p['net_if_down'])
            assert e['taker_attempts'] == e['taker_full'] + e['taker_partial'] + e['taker_unsuccessful']
            assert a['hypothetical_opportunities']['missed_opp_seconds'] <= a['hypothetical_opportunities'][
                'opp_seconds'] <= a['hypothetical_opportunities']['stranded_seconds'] <= 300
        for k in keys:
            if 'MAKER_ONLY' in k:
                assert w['arms'][k]['executable_modeled_fills']['taker_attempts'] == 0
                assert w['arms'][k]['payoff']['fees_taker_modelled'] == 0.0
    al, tr_, ho = (_summ(text, 'lock_experiment', s) for s in ('ALL', 'TRAIN', 'HELDOUT'))
    assert al['windows'] == 2 and tr_['windows'] == 1 and ho['windows'] == 1
    assert ho['dates'] == ['2026-11-11'] == al['heldout_dates'] and tr_['dates'] == ['2026-11-08']
    for k in keys:
        a = al['arms'][k]
        assert a['windows'] == 2 == a['settled_windows'] + a['ambiguous_windows']
        assert a['locks'] == tr_['arms'][k]['locks'] + ho['arms'][k]['locks']
        assert abs(a['worst_case_all_windows'] - sum(w['arms'][k]['payoff']['floor'] for w in locks)) < 1e-3
        assert a['settled_label'] == 'HYPOTHETICAL_SETTLED_INFERRED'
    assert set(al['fixed_caps_vs_adaptive_quantities']) == {'T%d|TAKER_LOCK_ADAPTIVE|%s' % (t, b)
                                                           for t in (1, 2) for b in ('CONS', 'OPT')}
    assert al['params']['clip'] == P.CLIP and al['params']['cap_clips'] == P.CAP_CLIPS
    assert al['params']['friday_notional'] == 0.10 and al['params']['friday_pair_max'] == 0.90
    core = _summ(text)
    assert core['tie_sensitivity_cons_vs_opt']['trades_in_window'] > 0
    assert set(core['tie_sensitivity_cons_vs_opt']['by_strategy']) == set(core['strategies'])
    assert 'FRIDAY|no_forced_rebalance' in core['strategies']                     # frozen baseline kept


def test_lock_break_attribution_and_event_level_protection():
    """UP 5 fills, UP is replenished at the 7 s mark, DOWN 5 fills at 7.5 s -> lock (5/5, floor 0.20) while the
    replenished UP bid still rests. Release 65df7726 re-checked resting orders only at the next one-second mark,
    so a sweep at 7.7 s filled it with no cancel requested and broke the lock. Now the lock itself cancels it
    (effective 7.674 s): the 7.7 s sweep misses; only a sweep inside the cancel latency can still break it."""
    applied = [_book(-1, BIDS, ASKS)]
    base = UPBID + [_trade(7.5, 0.52, 10.0, 1), _trade(7.5, 0.53, 20.0, 1)]
    sweep = lambda t: [_trade(t, 0.50, 10.0, -1), _trade(t, 0.49, 20.0, -1)]          # noqa: E731
    r = _arm(applied, base + sweep(7.7), 'T1|MAKER_ONLY|CONS')
    e = r['executable_modeled_fills']
    assert (e['locks'], e['lock_breaks'], e['event_guard_cancels'], e['lock_break_causes']) == (1, 0, 1, {})
    assert r['payoff']['floor'] == 0.2 and r['payoff']['locked_at_close'] and e['time_to_first_lock_s'] == 7.5
    r = _arm(applied, base + sweep(7.6), 'T1|MAKER_ONLY|CONS')
    e = r['executable_modeled_fills']
    assert (e['locks'], e['lock_breaks'], e['cancel_race_fills']) == (1, 1, 1)
    assert e['lock_break_causes'] == {'CANCEL_RACE_MAKER_FILL': 1} and not r['payoff']['locked_at_close']
