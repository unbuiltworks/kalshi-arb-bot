from datetime import date
import pandas as pd
import pytest
from pmus_event_audit import audit, book_row_ok, manifest


def test_manifest_excludes_old_gaps_and_recent_paid_data():
    rows = [dict(exchange='polymarket_us', market_slug=f'cpc-btc-updown-5m-2026-11-{d:02d}-1200z',
                 record_start=f'2026-11-{d:02d}', record_end=f'2026-11-{d:02d}')
            for d in (7, 8, 9, 14, 15, 25)]
    result = manifest(rows, date(2026,11,1), date(2026,11,30), date(2026,12,6), 300)
    assert [r['date'] for r in result] == ['2026-11-08','2026-11-09','2026-11-14']
    assert len(manifest(rows, date(2026,11,1), date(2026,11,30), date(2026,12,6), 1)) == 1


def test_fractional_book_validation():
    row = dict(bid_prices=[.48,.47], bid_sizes=[.13,3], offer_prices=[.50,.51], offer_sizes=[.3,2])
    assert book_row_ok(row)
    assert not book_row_ok(dict(row, bid_prices=[.47,.48]))
    assert not book_row_ok(dict(row, bid_sizes=[1]))
    assert not book_row_ok(dict(row, offer_sizes=[float('nan'),1]))


def test_audit_reports_without_reordering():
    base = dict(market_slug='x', timestamp='2026-11-10T00:00:01Z', local_timestamp='2026-11-10T00:00:01.100Z', state='MARKET_STATE_OPEN')
    book = dict(base,bid_prices=[.48], bid_sizes=[.1],offer_prices=[.5],offer_sizes=[.2])
    l2 = pd.DataFrame([book,dict(book,timestamp='2026-11-10T00:00:00Z',bid_prices=[.51])])
    trade = dict(base, price=.48,quantity=.01,trade_id='1',maker_side='ORDER_SIDE_BUY',maker_intent='ORDER_INTENT_BUY_LONG',taker_side='ORDER_SIDE_SELL',taker_intent='ORDER_INTENT_SELL_LONG',state='TRADE_STATE_NEW')
    trades = pd.DataFrame([trade,trade])
    r = audit(l2,trades)
    assert r['l2']['exchange_time_reversals'] == 1
    assert r['open_locked_or_crossed'] == 1
    assert r['duplicate_trade_ids'] == 1
    with pytest.raises(ValueError,match='slug mismatch'):
        audit(l2,trades.assign(market_slug='y'))
