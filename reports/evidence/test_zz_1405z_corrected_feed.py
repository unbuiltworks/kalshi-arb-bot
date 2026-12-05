"""1405z under the DEPLOYED lane fill-price correction (612f3cfdc/6cc5b60b4).

Production 14:05z: the lane's feed published the LIMIT price 0.05 for
E48W007G15P7, which the venue executed at 0.03 (refused, bound kept). Since
612f3cfdc the lane books every fill at the venue's executed price, so the
feed it publishes for this record carries the venue cost. Replayed here:
"""
import pytest
from decimal import Decimal as D
import tests.test_l5_btc5m_held_feed_settlement as T
from tests.test_l5_btc5m_held_feed_settlement import on, _env  # noqa: F401

INC = [i for i in T.INCIDENTS if i["window"] == "1405z"][0]


@pytest.mark.parametrize("with_activity", [True, False])
def test_corrected_feed_books_1405z_at_the_restatement(tmp_path, on,
                                                       monkeypatch,
                                                       with_activity):
    inc = dict(INC, window="1405z-corrected", feed_price_at_settlement={})
    monkeypatch.setitem(T.EXPECT, "1405z-corrected", "FEED")
    T.test_production_incident_replay(tmp_path, on, monkeypatch, inc,
                                      with_activity)


@pytest.mark.parametrize("with_activity", [True, False])
def test_limit_priced_feed_still_fails_closed(tmp_path, on, monkeypatch,
                                              with_activity):
    #: the production record as it was (limit price in the feed): refused,
    #: the bound kept -- the corrected lane would never publish this as a
    #: confirmed cost, and if it did the account side still refuses
    T.test_production_incident_replay(tmp_path, on, monkeypatch, INC,
                                      with_activity)
