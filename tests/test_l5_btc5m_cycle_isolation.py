"""Legacy documents cannot opt in. A detached first-check grant must refuse."""
import json

import pytest

from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_first_check import first_check_env


@pytest.mark.parametrize("key", X.FIRST_CHECK_DOCS + ("L5_CAMPAIGN_APPROVAL",))
@pytest.mark.parametrize("raw", [r'{"note":"\u2603"', r'{"note":"\u2603"}', 'not json',
                                  '{"note":"btc5m_opening_recovery"}', '[]', 'null'])
def test_unrelated_grant_does_not_own_legacy_step(key, raw):
    # The existing approval parser remains responsible for refusing invalid grants.
    lane = {key: raw}
    assert not X.position_cycle_requested(lane)
    assert X.position_cycle_fault(lane, arming=True) is None


@pytest.mark.parametrize("key", X.FIRST_CHECK_DOCS + ("L5_CAMPAIGN_APPROVAL",))
@pytest.mark.parametrize("field", [X.FIRST_CHECK_FIELD, X.CYCLE_BOUNDS_FIELD])
def test_escaped_or_incomplete_cycle_grant_cannot_fall_back(key, field):
    for raw in [json.dumps({field: True}).replace("btc5m", r"\u0062tc5m"),
                '{"' + field + '":']:
        lane = {key: raw}
        assert X.position_cycle_requested(lane)
        assert X.position_cycle_fault(lane, arming=True)
        assert X.position_cycle_fault(lane)


def test_no_other_order_limit_is_accepted_in_settings_or_grant():
    """REWRITTEN (owner: exactly four orders per window; the 8 alternative is
    removed). Neither the service value nor a grant stating 8 is accepted."""
    lane = first_check_env()
    assert lane[X.WINDOW_ORDER_CAP_ENV] == "4"
    assert X.position_cycle_fault(lane, arming=True) is None
    for arming in (False, True):
        assert X.position_cycle_fault(dict(lane, **{X.WINDOW_ORDER_CAP_ENV: "8"}),
                                      arming=arming) == X.POSITION_CYCLE_INVALID + ":BOUND"
    eight = dict(lane)
    for key in X.FIRST_CHECK_DOCS:
        doc = json.loads(eight[key])
        doc[X.CYCLE_BOUNDS_FIELD]["orders_per_window"] = 8
        eight[key] = json.dumps(doc, separators=(",", ":"))
    eight["L5_CAMPAIGN_APPROVAL"] = eight["L5_CAMPAIGN_APPROVAL_BTC5M"]
    assert X.position_cycle_fault(eight, arming=True) == X.POSITION_CYCLE_INVALID + ":FIRST_CHECK_BOUNDS"
