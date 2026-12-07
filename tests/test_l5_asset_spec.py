import calendar
import datetime as dt
import importlib
from decimal import Decimal

import pytest

from src import l5_asset_spec as A


def _ep(s):
    return calendar.timegm(dt.datetime.strptime(s, "%Y-%m-%d %H:%M").timetuple())


REAL = [
    (A.BTC5M, "cpc-btc-updown-5m-2026-11-21-0620z", "2026-11-21 06:20"),
    (A.BTC15M, "cpc-btc-updown-15m-2026-09-25-1500z", "2026-09-25 15:00"),
    (A.GOLD15M, "cpausp-gold-updown-15m-2026-12-06-2345z", "2026-12-06 23:45"),
    (A.SILVER15M, "cpagsp-silver-updown-15m-2026-12-06-2345z",
     "2026-12-06 23:45"),
]


@pytest.mark.parametrize("spec,slug,start", REAL)
def test_round_trip_real_examples(spec, slug, start):
    t = _ep(start)
    assert A.slug_for(spec, t) == slug
    assert A.parse_slug(slug) == (spec, t)


def test_hhmm_is_window_start_and_alignment():
    t = _ep("2026-12-06 23:45")
    assert A.window_start(A.GOLD15M, t + 899) == t
    assert A.window_start(A.GOLD15M, t + 900) == t + 900
    with pytest.raises(ValueError):
        A.slug_for(A.GOLD15M, t + 300)
    assert A.parse_slug("cpausp-gold-updown-15m-2026-12-06-2350z") is None
    assert A.parse_slug("cpc-btc-updown-5m-2026-12-06-2350z")[0] is A.BTC5M


def test_event_slug():
    t = _ep("2026-12-06 23:45")
    assert A.event_slug_for(A.GOLD15M, t) == "gold-updown-15m-2026-12-06-2345z"
    assert A.event_slug_for(A.BTC5M, t) is None


def test_unknown_fails_closed():
    with pytest.raises(KeyError):
        A.get("copper15m")
    with pytest.raises(KeyError):
        A.selected("btc5m", env={A.ENV: "gld"})
    assert A.parse_slug("cpc-btc-updown-5m-garbage") is None
    assert A.parse_slug("cpxx-copper-updown-15m-2026-12-06-2345z") is None


def test_default_when_unset():
    assert A.selected("btc5m", env={}) is A.BTC5M
    assert A.selected("btc15m", env={A.ENV: "  "}) is A.BTC15M
    assert A.selected("btc5m", env={A.ENV: "GOLD15M"}) is A.GOLD15M


def test_rewards_default_zero_and_unverified():
    for s in A.REGISTRY:
        assert s.maker_rebate == 0 and s.rewards_verified is False
    assert A.GOLD15M.taker_theta == Decimal("0.0695")
    assert A.SILVER15M.price_decimals == 3


def test_settlement_rule_ties_up_after_rounding():
    assert A.settles_up(A.GOLD15M, "3806.44", "3806.44") is True
    assert A.settles_up(A.GOLD15M, "3806.444", "3806.441") is True
    assert A.settles_up(A.SILVER15M, "46.9264", "46.9256") is True
    assert A.settles_up(A.SILVER15M, "46.926", "46.925") is False
    assert A.settles_up(A.GOLD15M, "x", "1") is None


def test_commodity_reference_fails_closed_without_data():
    ref = A.make_reference(A.GOLD15M)
    assert type(ref).__name__ == "CommoditySpotReference"
    out = ref.estimate("cpausp-gold-updown-15m-2026-12-06-2345z", 0.0, 1.0)
    assert out["ok"] is False and out["p_up"] is None
    assert out["reason"] == "STRIKE_NOT_FETCHED_YET"


def test_btc_reference_args_parity():
    seen = {}
    A.make_reference(A.BTC5M, btc_factory=lambda **kw: seen.update(kw))
    assert seen == {"window_s": 300.0, "asset": "btc", "index_symbol": "BRTI"}


def test_btc_default_parity_in_modules(monkeypatch):
    monkeypatch.delenv(A.ENV, raising=False)
    from src import l5_pmus_auth_book as AB
    from src import l5_behaviour_probe as P
    from src import l5_series_registry as REG
    AB = importlib.reload(AB)
    P = importlib.reload(P)
    assert AB.WINDOW_S == 900
    t = _ep("2026-11-06 03:00")
    assert AB.slug_for(t) == "cpc-btc-updown-15m-2026-11-06-0300z"
    assert P.SERIES_PREFIX == "cpc-btc-updown-5m-"
    assert P.slug_window_start("cpc-btc-updown-5m-2026-11-06-0305z") is not None
    assert P.slug_window_start("cpc-btc-updown-5m-2026-11-06-0303z") is None
    # BTC rows agree with the existing series registry
    for s in (A.BTC5M, A.BTC15M):
        r = REG.BY_PREFIX[s.market_prefix]
        assert float(s.window_s) == r.horizon_s
        assert s.reference_feed == r.index_symbol


def test_auth_book_selects_gold(monkeypatch):
    from src import l5_pmus_auth_book as AB
    monkeypatch.setenv(A.ENV, "gold15m")
    try:
        AB = importlib.reload(AB)
        t = _ep("2026-12-06 23:45")
        assert AB.slug_for(t) == "cpausp-gold-updown-15m-2026-12-06-2345z"
    finally:
        monkeypatch.delenv(A.ENV)
        importlib.reload(AB)


def test_observation_window_len():
    from src import l5_authenticated_observation as O
    assert O.window_len("cpc-btc-updown-5m-2026-11-06-0305z") == 900.0
    assert O.window_len("cpausp-gold-updown-15m-2026-12-06-2345z") == 900.0
