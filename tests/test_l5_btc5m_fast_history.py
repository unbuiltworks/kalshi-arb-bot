"""Offline parity, stale-history and risk tests for the opt-in history path."""
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_fast_ledger as H
from tests import test_l5_btc5m_fast_pair as F

NOW = dt.datetime(2026, 12, 23, 19, 11, tzinfo=dt.timezone.utc)
LEGS = [("UP", D("0.50"), D("0.52"))]


def load(tmp_path, mp):
    mp.setenv(X.OPEN_FAST_HISTORY_ENV, "ON")
    ex, path = H.load(tmp_path, mp)
    assert X._fast_history_on()
    return ex, path


def same(mp, fn):
    with mp.context() as legacy:
        legacy.delenv(X.OPEN_FAST_HISTORY_ENV)
        old = fn()
    new = fn()
    assert new == old
    return new


@pytest.mark.parametrize("value", [None, "on", "ON ", "1", "OFF", "ON"])
def test_exact_opt_in_requires_fast_pair_and_btc(tmp_path, monkeypatch, value):
    ex, _ = load(tmp_path, monkeypatch)
    if value is None:
        monkeypatch.delenv(X.OPEN_FAST_HISTORY_ENV)
    else:
        monkeypatch.setenv(X.OPEN_FAST_HISTORY_ENV, value)
    assert X._fast_history_on() is (value == "ON")
    ex._ledger["settled"]["a"] = dict(settled_at=NOW.isoformat(), settlement_pnl=".05")
    assert ex.day_settled_pnl(NOW) == D(".05")
    assert bool(ex._settlement_parses) is (value == "ON")
    monkeypatch.delenv(X.OPEN_FAST_PAIR_ENV)
    assert not X._fast_history_on()
    monkeypatch.setenv(X.OPEN_FAST_PAIR_ENV, "ON")
    monkeypatch.setattr(X, "STRATEGY", "OTHER")
    assert not X._fast_history_on()


def test_history_is_always_fresh_including_metadata_and_restart(tmp_path, monkeypatch):
    ex, path = load(tmp_path, monkeypatch)
    def query():
        return ex.day_settled_pnl(NOW), ex.day_settled_by_market(NOW), ex.settled_history()
    data = ex._ledger["settled"]
    row = dict(settled_at=NOW.isoformat(), settlement_pnl=".0100", residual_qty=".2",
               provisional=True, attribution={"fees_usd": ".01"})
    data["a"] = row
    assert same(monkeypatch, query)[0] == D(".01")
    row.update(settlement_pnl="-.025", provisional=False, residual_qty="0")
    row["attribution"]["fees_usd"] = ".02"
    day, _, hist = same(monkeypatch, query)
    assert day == D("-.025") and hist["a"]["venue_fees_usd"] == D(".02")
    data["a"] = dict(row, settled_at=(NOW - dt.timedelta(days=1)).isoformat())
    assert same(monkeypatch, query)[0] == D("0")
    data["b"] = data.pop("a")
    data["a"] = dict(row, settlement_pnl={"value": ".04"})
    assert same(monkeypatch, query)[0] == D(".04")
    data["a"]["settlement_pnl"]["value"] = "-.09"
    assert same(monkeypatch, query)[0] == D("-.09")
    data["a"] = row
    H.check(ex, path)
    resumed = X.Btc5mExecutor(None, path)
    assert resumed._ledger_ok and resumed.settled_history() == ex.settled_history()


@pytest.mark.parametrize("edit", [dict(settlement_pnl="NaN"), dict(settlement_pnl=True),
                                  dict(settled_at=None), dict(settled_at="2026-12-23")])
def test_bad_past_result_never_reuses_a_good_parse(tmp_path, monkeypatch, edit):
    ex, _ = load(tmp_path, monkeypatch)
    row = dict(settled_at=NOW.isoformat(), settlement_pnl=".01")
    ex._ledger["settled"]["a"] = row
    assert ex.day_settled_pnl(NOW) == D(".01")
    row.update(edit)
    assert ex.day_settled_pnl(NOW) is None and ex.day_settled_by_market(NOW) is None
    assert ex.settled_history() is None


@pytest.mark.parametrize("state", [X.NEW, X.LIVE, X.UNCERTAIN, X.CANCELLED])
def test_open_risk_and_fills_always_count(tmp_path, monkeypatch, state):
    ex, _ = load(tmp_path, monkeypatch)
    orders = ex._ledger["orders"]
    orders[H.FIRST].update(state=state, filled_qty=".20", filled_cost=".1040",
                           cancel_requested=True)
    ex._ledger["inventory"][H.MARKET] = {"UP": {"qty": ".20", "cost": ".1040"}}
    for settled in (False, True):
        if settled:
            ex._ledger["settled"][H.MARKET] = {}
        cost = same(monkeypatch, ex.pending_worst_case_usd)
        assert cost == (D(".2600") if state in X.OPEN else D("0" if settled else ".1040"))
        assert same(monkeypatch, lambda: ex.pending_worst_case_usd(H.MARKET)) == 0
        same(monkeypatch, lambda: X._loss_comparison(ex, H.MARKET, NOW, LEGS))
        same(monkeypatch, lambda: ex._taker_open_rows(H.MARKET))
        same(monkeypatch, lambda: ex._mh_lots(H.MARKET))
    ex._ledger_ok = False
    with pytest.raises(X.PendingSettlementUnreadable):
        ex.pending_worst_case_usd()


def test_loss_views_are_never_shared_between_checks(tmp_path, monkeypatch):
    ex, _ = load(tmp_path, monkeypatch)
    def loss():
        return X._loss_comparison(ex, H.MARKET, NOW, LEGS)
    assert same(monkeypatch, loss) == (D(".26"), 0)
    row = ex._ledger["orders"][H.FIRST]
    row["state"] = X.UNCERTAIN
    assert same(monkeypatch, loss) == (D(".52"), D(".26"))
    row["price"] = "bad"
    assert same(monkeypatch, loss) == (None, None)
    with pytest.raises(X.PendingSettlementUnreadable):
        ex.pending_worst_case_usd()


@pytest.mark.parametrize("key,own", [(H.FIRST, True), (H.FIRST, False), ("unknown", True)])
def test_holds_match_only_own_market_and_lane(tmp_path, monkeypatch, key, own):
    ex, _ = load(tmp_path, monkeypatch)
    ex._step_loss_room = D("1")
    holds = {key: {"usd": D(".2"), "lane": X.STRATEGY if own else "OTHER"}}
    monkeypatch.setattr(X.RESV, "snapshot", lambda: {"ok": True, "holds": holds})
    def verdict():
        detail = {"scaled_campaign_loss_budget_usd": ".30"}
        return ex._scaled_loss_fault(H.MARKET, LEGS, NOW, detail)
    assert (same(monkeypatch, verdict) is None) is (key == H.FIRST and own)
    ex._ledger["orders"][H.FIRST]["market"] = "different"
    assert same(monkeypatch, verdict)[0] == "CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM"


@pytest.mark.parametrize("stop", [False, True])
def test_full_pair_boundary(tmp_path, monkeypatch, stop):
    monkeypatch.setenv(X.OPEN_FAST_HISTORY_ENV, "ON")
    def inject(sim, t, a):
        if stop:
            def fail():
                if len(sim.ex.orders()) == 2:
                    raise OSError("durability check")
                save()
            save = sim.ex._save
            monkeypatch.setattr(sim.ex, "_save", fail)
    a = F.run_pair(tmp_path, monkeypatch, [F.P.DEC]*6, inject=inject)
    if stop:
        assert not a.previews and not a.orders and not a.report["placed"]
    else:
        assert len(a.writes) == 1 and len(a.writes[0]) == 2
        assert a.events == ["preview", "preview", "post", "post"]
        assert all(r["claim_sid"] and r["post_only"] for r in a.writes[0].values())
        assert X.RESV.aggregate()["holds"] == 2
