"""A post-pair reversal must respect the payoff controller's maker dwell.
Scripted venue, real order reads, controller, ladder, cancels and submissions.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_winwin_seed as WW
from tests.test_l5_btc5m_execution import Rig, armed, clean_env
from tests.test_l5_btc5m_interleaved_peak import _observe, _rest


def _settings(monkeypatch):
    for key, value in {
        "L5_BTC5M_WINWIN_SEED": "ON",
        "L5_BTC5M_WINWIN_SEED_PARAMS": '{"phased":2,"two_sided_open":true}',
        DI.ENGINE_ENV: "ON",
        DI.ENGINE_ENV + "_PARAMS": '{"rest_scoring":"ON"}',
        WW.CHEAP_LADDER_ENV: "ON",
        WW.COMPLETION_PAYOFF_ENV: "ACCUMULATION",
        WW.LOT_COMPLEMENT_ENV: "0.98",
        WW.WPR_ENV: "ON",
        "L5_BTC5M_AC_MIN_DWELL_S": "20",
        "L5_BTC5M_SAME_CYCLE_REPLACE": "OFF",
    }.items():
        monkeypatch.setenv(key, value)


@pytest.mark.parametrize("light,heavy", [("UP", "DOWN"), ("DOWN", "UP")])
@pytest.mark.parametrize("age", [1, 19, 20])
def test_lot_complement_respects_payoff_dwell(armed, tmp_path, monkeypatch,
                                             light, heavy, age):
    _settings(monkeypatch)
    rig = Rig(tmp_path)
    for side, qty, px in [(light, ".50", ".35"), (heavy, ".50", ".54"),
                          (heavy, ".10", ".19")]:
        _observe(rig, _rest(rig, side, qty, px), qty, qty)
    # The executor itself submits the original .68 maker at the light bid.
    initial, reversal = ((".68", ".69"), (".77", ".78")) if light == "UP" else (
        (".31", ".32"), (".22", ".23"))
    first = rig.tick().step(*initial, t=100)
    original, = first["placed"]
    oid = original["venue_order_id"]
    assert original["post_only"] and rig.sent()[-1] == (light, D(".68"), D(".10"))

    decision = rig.tick(age).step(*reversal, t=100 + age)
    payoff = decision["winwin"]["completion_payoff"]
    assert D(payoff["target"]) == D(".77")
    again = rig.tick().step(*reversal, t=101 + age)
    assert not decision["refused"] and not again["refused"]
    if age < 20:
        assert payoff["why"] == "KEEP_DWELL"
        assert D(payoff["price"]) == D(".68")
        assert decision["winwin"]["kept"] == [original["client_order_id"]]
        assert not decision["cancelled"] and not decision["placed"]
        if age == 1:
            assert not rig.venue.cancelled and not again["placed"]
            assert _observe(rig, oid, ".10", ".10") == D(".068")
        else:
            assert rig.venue.cancelled_ids() == [oid]  # now at the boundary
    else:
        assert payoff["why"] == "REPRICE_TARGET_MOVED"
        assert rig.venue.cancelled_ids() == [oid]
        assert decision["cancelled"][0]["terminal"] and not decision["placed"]
        replacement, = again["placed"]
        assert replacement["post_only"] and replacement["venue_order_id"] != oid
        assert rig.sent()[-1] == (light, D(".77"), D(".10"))
        assert _observe(rig, replacement["venue_order_id"], ".10", ".10") == D(".059")


def test_campaign_f_existing_78_cent_maker(armed, tmp_path, monkeypatch):
    """Recreate the Dec 20 15:00 position and the decision at 109.98s.
    The historical path ends here. No alternate fill is assumed.
    """
    from tests.test_l5_btc5m_campaign_f_1500 import STEPS

    _settings(monkeypatch)
    rig = Rig(tmp_path)
    by_index = {}
    for t, bid, ask, placed, fills, _ in STEPS:
        for i, side, price, size, _ in placed:
            by_index[i] = (side, size, price)
        for i, size, _ in fills:
            _observe(rig, _rest(rig, *by_index[i]), size, size)
        if t == 106.15:
            placed_now = rig.tick().step(bid, ask, t=t)["placed"]
            break
    expected = by_index[7]
    resting, = [p for p in placed_now if p["side"] == "UP"]
    assert (resting["side"], D(resting["qty"]), D(resting["price"])) == (
        expected[0], D(expected[1]), D(expected[2]))
    _, bid, ask, _, _, cancels = next(row for row in STEPS if row[0] == 109.98)
    assert cancels == [7]
    report = rig.tick(3.83).step(bid, ask, t=109.98)
    cp = report["winwin"]["completion_payoff"]
    assert cp["why"] == "KEEP_DWELL" and D(cp["worst_now"]) == D(".0431")
    assert D(cp["target"]) == D(".82") and D(cp["price"]) == D(".78")
    assert resting["client_order_id"] in report["winwin"]["kept"]
    assert resting["venue_order_id"] not in rig.venue.cancelled_ids()
