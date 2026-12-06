from audit_sync import audit, classify, epoch
import pytest

BASE = 1796550000.0
ROW = dict(k='xv_sync', slug='m', token='yes', us_source='authenticated_ws',
           intl_source='public_ws', observed_t=BASE+1, us_read_t=BASE+.9,
           us_age_s=.2, intl_received_t=BASE+.8, us_source_ts=BASE,
           intl_source_ts=BASE+.1, us_depth=dict(bid='.45',ask='.46',bid_qty='10.25',ask_qty='11'),
           intl_bid=.46, intl_ask=.47)

def test_valid_and_duplicate():
    assert classify(ROW)[0] == 'timing_valid'
    assert audit([ROW, ROW])['counts'] == {'timing_valid':1,'duplicate_valid_observation':1}

@pytest.mark.parametrize('changes,reason', [
    (dict(us_source='rest'), 'wrong_source'),
    (dict(token=''), 'missing_mapping'),
    (dict(us_read_t=BASE+2), 'receipt_clock_order'),
    (dict(us_age_s=-1), 'receipt_clock_order'),
    (dict(us_age_s=8), 'stale_receipt'),
    (dict(intl_bid=.48), 'invalid_book'),
    (dict(intl_ask=float('nan')), 'invalid_observation'),
    (dict(us_source_ts=None), 'missing_or_invalid_source_time'),
    (dict(us_source_ts=BASE+.95), 'source_clock_order'),
    (dict(us_source_ts=BASE-10), 'stale_source'),
])
def test_fail_closed(changes,reason):
    assert classify(dict(ROW,**changes))[0] == reason

def test_timestamp_units():
    assert epoch(BASE*1000) == BASE
    assert epoch('2026-12-06T00:00:00Z') == 1796515200
    with pytest.raises(ValueError): epoch('2026-12-06T00:00:00')
