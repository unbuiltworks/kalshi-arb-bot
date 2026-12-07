import json
import numpy as np
import pandas as pd
import pytest
import hbt_adapter as A
import synth_tape

T0 = pd.Timestamp('2026-11-10T12:00:00Z')


def row(sec, bids, asks, state='MARKET_STATE_OPEN', lag_ms=2):
    ts = T0 + pd.Timedelta(seconds=sec)
    return dict(market_slug='m', timestamp=ts, local_timestamp=ts + pd.Timedelta(milliseconds=lag_ms),
                event_type='marketData', bid_prices=[p for p, _ in bids], bid_sizes=[q for _, q in bids],
                offer_prices=[p for p, _ in asks], offer_sizes=[q for _, q in asks], state=state)


def trade(sec, px, qty, taker='ORDER_SIDE_SELL', intent='ORDER_INTENT_SELL_LONG', maker='ORDER_SIDE_BUY'):
    ts = T0 + pd.Timedelta(seconds=sec)
    return dict(market_slug='m', timestamp=ts, local_timestamp=ts + pd.Timedelta(milliseconds=1), event_type='trade',
                price=px, quantity=qty, trade_id='t%s' % sec, maker_side=maker, maker_intent='x',
                taker_side=taker, taker_intent=intent, state='TRADE_STATE_NEW')


def test_fault_reporting_on_synthetic_tape():
    l2, tr, info = synth_tape.window(seed=3, inject=True)
    ev, rep, applied = A.build_events(l2, tr, 'UP')
    assert rep['crossed_rows'] == 1 and rep['locked_rows'] == 1 and rep['crossed_or_locked_skipped'] == 2
    assert rep['one_sided_rows'] >= 1 and rep['off_tick_prices'] == 1
    assert rep['negative_lag_clamped'] == 1 and rep['exch_ts_clamped'] == 1
    assert rep['non_open_states'] == {'MARKET_STATE_PREOPEN': 3, 'MARKET_STATE_EXPIRED': 1}
    assert rep['trades_in_range'] == info['trades'] and rep['trades_side_intent_mismatch'] == 0
    from hftbacktest.data import validate_event_order
    validate_event_order(ev)
    assert all(b['flag'] in ('OK', 'ONE_SIDED') for b in applied)


def test_diff_events_down_complement_and_state():
    l2 = pd.DataFrame([row(0, [(0.40, 10.0), (0.39, 5.5)], [(0.42, 7.25)]),
                       row(1, [(0.40, 8.0), (0.39, 5.5)], [(0.42, 7.25), (0.43, 1.0)]),
                       row(2, [], [], state='MARKET_STATE_SUSPENDED'),
                       row(3, [(0.41, 2.0)], [(0.42, 1.0)])])
    ev, rep, applied = A.build_events(l2, None, 'UP', correct_order=False)
    kinds = [(int(e) & 0xFF, round(float(p), 2), float(q)) for e, p, q in zip(ev['ev'], ev['px'], ev['qty'])]
    # row 0: 2 clears + 3 snapshot levels; row 1: bid 0.40 -> 8, new ask 0.43; row 2: clears; row 3: clears + 2
    assert [k for k, _p, _q in kinds] == [3, 3, 4, 4, 4, 1, 1, 3, 3, 3, 3, 4, 4]
    assert (1, 0.40, 8.0) in kinds and (1, 0.43, 1.0) in kinds
    assert rep['open_intervals'] == 2 and rep['non_open_rows'] == 1 and rep['non_open_seconds'] == pytest.approx(1.0)
    down = A.normalize_books(l2.iloc[:1], 'DOWN')[0]
    assert down['bids'] == {0.58: 7.25} and down['asks'] == {0.60: 10.0, 0.61: 5.5}
    bf, _ = A.book_frame(l2, 'DOWN', levels=2)
    assert list(bf.bb.round(2)) == [0.58, 0.58, 0.58] and list(bf.ba.round(2)) == [0.60, 0.60, 0.59]


def test_trade_side_semantics():
    tr = pd.DataFrame([trade(0, 0.40, 1.5),                                   # sell-initiated (hits bid)
                       trade(1, 0.42, 2.0, 'ORDER_SIDE_BUY', 'ORDER_INTENT_SELL_SHORT', 'ORDER_SIDE_SELL'),
                       trade(2, 0.42, 1.0, 'ORDER_SIDE_BUY', 'ORDER_INTENT_BUY_SHORT', 'ORDER_SIDE_BUY'),
                       trade(3, 0.42, 1.0, None, 'ORDER_INTENT_BUY_LONG', None)])
    rep = A.new_report()
    up = A.normalize_trades(tr, 'UP', rep=rep)
    assert [t['aggr'] for t in up] == [-1, 1, 1, 1]
    assert rep['trades_side_intent_mismatch'] == 1 and rep['trades_maker_taker_same_side'] == 1
    down = A.normalize_trades(tr, 'DOWN')
    assert [t['aggr'] for t in down] == [1, -1, -1, -1] and down[0]['px'] == 0.60


def _queue_tape():
    """Q=10 ahead at 0.40; 10 more join behind us; 10 cancel; then a 6-lot sell trade at 0.40."""
    l2 = pd.DataFrame([row(0, [(0.40, 10.0)], [(0.42, 50.0)]),
                       row(2, [(0.40, 20.0)], [(0.42, 50.0)]),
                       row(3, [(0.40, 10.0)], [(0.42, 50.0)]),
                       row(4, [(0.40, 4.0)], [(0.42, 50.0)]),
                       row(9, [(0.40, 4.0)], [(0.42, 50.0)])])
    tr = pd.DataFrame([trade(4, 0.40, 6.0)])
    return l2, tr


@pytest.mark.parametrize('queue,expect_fill', [('RA', False), ('POW3', True)])
def test_hftbacktest_queue_models_on_adapter_events(queue, expect_fill):
    import hbt_benchmark as B
    from hftbacktest import HashMapMarketDepthBacktest
    from hftbacktest.order import GTX, LIMIT, FILLED
    l2, tr = _queue_tape()
    ev, rep, _ = A.build_events(l2, tr, 'UP')
    hbt = HashMapMarketDepthBacktest([B.make_asset(ev, queue, (0.01, 0.01))])
    hbt.elapse(1)
    hbt.elapse(int(0.5 * A.NS))
    assert hbt.depth(0).best_bid == pytest.approx(0.40)
    assert hbt.submit_buy_order(0, 1, 0.40, 0.07, GTX, LIMIT, False) == 0
    hbt.elapse(8 * A.NS)
    o = hbt.orders(0).get(1)
    assert (o.status == FILLED) == expect_fill
    hbt.close()


def test_recorder_rows_to_pmdata_schema():
    rows = [json.dumps(dict(kind='ws', t='2026-11-10T12:00:00.010Z', msg={'marketData': {
                'marketSlug': 'm', 'transactTime': '2026-11-10T12:00:00.000Z', 'state': 'MARKET_STATE_OPEN',
                'bids': [{'px': {'value': '0.40'}, 'qty': '10.5'}], 'offers': [{'px': {'value': '0.42'}, 'qty': '3'}]}})),
            json.dumps(dict(kind='ws', t='2026-11-10T12:00:01.010Z', msg={'trade': {
                'marketSlug': 'm', 'tradeTime': '2026-11-10T12:00:01.000Z', 'price': {'value': '0.40'},
                'quantity': {'value': '1.25'}, 'maker': {'side': 'ORDER_SIDE_BUY', 'intent': 'ORDER_INTENT_BUY_LONG'},
                'taker': {'side': 'ORDER_SIDE_SELL', 'intent': 'ORDER_INTENT_SELL_LONG'}, 'id': 'x1',
                'state': 'TRADE_STATE_NEW'}})),
            json.dumps(dict(kind='recorder_start'))]
    l2, tr = A.recorder_to_pmdata(rows)
    assert l2.bid_prices[0] == [0.40] and l2.offer_sizes[0] == [3.0] and tr.quantity[0] == 1.25
    ev, rep, _ = A.build_events(l2, tr, 'UP')
    assert rep['applied_rows'] == 1 and rep['trades_sell_aggr'] == 1
    import pmus_event_audit
    assert pmus_event_audit.audit(l2, tr)['open_locked_or_crossed'] == 0


def test_ns_is_nanoseconds_for_any_stored_resolution():
    base = pd.Series([pd.Timestamp(1_794_312_001_123_456_000, unit='ns', tz='UTC')])
    for unit in ('ns', 'us', 'ms', 's'):
        got = A._ns(base.dt.as_unit(unit))[0]
        assert got == {'ns': 1_794_312_001_123_456_000, 'us': 1_794_312_001_123_456_000,
                       'ms': 1_794_312_001_123_000_000, 's': 1_794_312_001_000_000_000}[unit]
    l2 = pd.DataFrame([row(0, [(0.40, 10.0)], [(0.42, 7.0)]), row(2, [(0.40, 9.0)], [(0.42, 7.0)])])
    for unit in ('ns', 'us', 'ms'):
        f = l2.assign(timestamp=l2.timestamp.dt.as_unit(unit), local_timestamp=l2.local_timestamp.dt.as_unit(unit))
        b = A.normalize_books(f)
        assert b[1]['exch'] - b[0]['exch'] == 2 * A.NS and b[0]['exch'] == T0.value if unit == 'ns' else True
        assert b[1]['exch'] - b[0]['exch'] == 2 * A.NS and b[0]['local'] - b[0]['exch'] == 2_000_000
