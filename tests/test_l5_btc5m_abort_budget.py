import pytest
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_hold_release import armed, live, rig, wander


@pytest.mark.parametrize("n,other,expected", [(5,0,4),(6,0,2),(7,0,2),(0,6,4)])
def test_cycle_off_abort_bound_applies_in_every_mode(rig, monkeypatch, n, other, expected):
    """REWRITTEN (owner requirement: pre-send-aborted attempts are bounded per
    window for risk-adding orders in ALL modes, with the existing constant 6).
    Below the bound the legacy budget is unchanged: aborts do not spend the
    send cap. At the bound no further risk-adding order is sent. Aborts of
    another market never count."""
    monkeypatch.setenv(X.WINDOW_ORDER_CAP_ENV, "4")
    monkeypatch.delenv(X.POSITION_CYCLE_ENV, raising=False)
    wander(rig, 1)
    orders = rig.ex._ledger["orders"]
    real = next(iter(orders.values()))
    assert len(rig.venue.sent) == 2
    for i in range(n + other):
        key = "aborted-%s" % i
        orders[key] = dict(real, client_order_id=key, state=X.CANCELLED,
                           market=real["market"] if i < n else "other",
                           filled_qty="0", filled_cost="0", venue_order_id=None,
                           presend_abort={"why": "PRESEND_WOULD_CROSS"})
    steps = wander(rig, 8, start=1)
    assert len(rig.venue.sent) == expected
    bounded = n >= X.WINDOW_ABORT_LIMIT
    assert any("WINDOW_ORDER_CAP" in step["refused"] for step in steps) is not bounded
    assert any("WINDOW_PRESEND_ABORT_CAP" in step["refused"] for step in steps) is bounded
    assert X._window_counts(orders, real["market"])[1] == n


@pytest.mark.parametrize("change", [dict(venue_order_id="accepted"),dict(state=X.NEW),
                                    dict(filled_qty=".01"),dict(filled_cost=".01"),
                                    dict(presend_abort={}),dict(presend_abort=True),
                                    dict(presend_abort={"why": " "}),
                                    dict(presend_abort={"unknown": 1})])
def test_uncertainty_spends_a_send(change):
    row = dict(venue_order_id=None, state=X.CANCELLED, filled_qty="0",
               filled_cost="0", presend_abort={"why":"PRESEND_WOULD_CROSS"})
    assert X._confirmed_abort(row)
    assert not X._confirmed_abort(dict(row, **change))


def test_persisted_counts_include_unknowns_and_no_other_market():
    import json
    stopped = dict(market="M", state=X.CANCELLED, filled_qty="0", filled_cost="0",
                   venue_order_id=None, presend_abort={"why":"PRESEND_WOULD_CROSS"})
    rows = {str(i):dict(stopped) for i in range(3)}
    rows["real"] = dict(market="M", state=X.CANCELLED, venue_order_id="example")
    rows["previous"] = dict(stopped, market="previous")
    assert X._window_counts(json.loads(json.dumps(rows)), "M") == (1, 3)
    rows["unknown"] = dict(stopped, state=X.UNCERTAIN)
    assert X._window_counts(json.loads(json.dumps(rows)), "M") == (2, 3)


@pytest.mark.parametrize("n,bounded", [(5, False), (6, True)])
def test_the_abort_bound_needs_no_configured_ceiling(rig, monkeypatch, n, bounded):
    """No L5_BTC5M_MAX_ORDERS_PER_WINDOW at all: sends stay uncapped as on the
    parent, but six aborted attempts in the window stop further risk."""
    monkeypatch.delenv(X.WINDOW_ORDER_CAP_ENV, raising=False)
    monkeypatch.delenv(X.POSITION_CYCLE_ENV, raising=False)
    wander(rig, 1)
    orders = rig.ex._ledger["orders"]
    real = next(iter(orders.values()))
    first = len(rig.venue.sent)
    for i in range(n):
        key = "aborted-%s" % i
        orders[key] = dict(real, client_order_id=key, state=X.CANCELLED,
                           filled_qty="0", filled_cost="0", venue_order_id=None,
                           presend_abort={"why": "PRESEND_WOULD_CROSS"})
    steps = wander(rig, 8, start=1)
    assert (len(rig.venue.sent) == first) is bounded
    assert any("WINDOW_PRESEND_ABORT_CAP" in step["refused"] for step in steps) is bounded
    assert all("WINDOW_ORDER_CAP" not in step["refused"] for step in steps)


@pytest.mark.parametrize("cap", [None, "4"])
@pytest.mark.parametrize("n,bounded", [(5, False), (6, True)])
def test_the_abort_bound_survives_a_restart(rig, monkeypatch, cap, n, bounded):
    """Legacy mode (no position cycle). The count is read from the durable
    rows: a fresh executor over the same ledger file is bound exactly as the
    one that recorded the aborts, with or without a configured ceiling."""
    monkeypatch.delenv(X.POSITION_CYCLE_ENV, raising=False)
    if cap is None:
        monkeypatch.delenv(X.WINDOW_ORDER_CAP_ENV, raising=False)
    else:
        monkeypatch.setenv(X.WINDOW_ORDER_CAP_ENV, cap)
    wander(rig, 1)
    orders = rig.ex._ledger["orders"]
    real = next(iter(orders.values()))
    for i in range(n):
        key = X.COID_PREFIX + "aborted-%s" % i          # a row this module would accept on reload
        orders[key] = dict(real, client_order_id=key, state=X.CANCELLED,
                           filled_qty="0", filled_cost="0", venue_order_id=None,
                           presend_abort={"why": "PRESEND_WOULD_CROSS"})
    rig.ex._save()
    before, first = rig.ex, len(rig.venue.sent)
    fresh = rig.restart()
    assert fresh is not before and fresh._ledger_ok and fresh._ledger is not orders
    assert sum(1 for r in fresh._ledger["orders"].values() if r.get("presend_abort")) == n
    steps = wander(rig, 8, start=1)
    assert any("WINDOW_PRESEND_ABORT_CAP" in step["refused"] for step in steps) is bounded
    if bounded:
        assert len(rig.venue.sent) == first
