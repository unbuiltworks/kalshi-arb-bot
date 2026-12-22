"""Offline regression for the 21 Dec false zero account audit."""
from unittest.mock import Mock
import time

import pytest

from src import pmus_sports_two_sided as M
from src import pmus_settlement_auditor as SA


@pytest.fixture
def audit(monkeypatch):
    e = M.Engine.__new__(M.Engine)
    e.b = Mock(d={"markets": {}})
    e.audit_transport = Mock(return_value=Mock())
    e.safety_reads = M.contextlib.nullcontext
    e.inventory_reconcile = Mock(return_value={"reconciled": True, "sports_open_unmatched_cost_usd": "0", "sports_pending_resolution_cost_usd": "0"})
    e.pilot_meter, e.crypto_meter = Mock(), Mock()
    e.settle_lookups, e.open_gate_snapshot = Mock(), Mock()
    e._pilot_at = e._crypto_meter_at = 10
    e._audit_ok_at = 10
    e._pilot = e._crypto_meter = {"realized_net_usd": "1"}
    events = {}
    monkeypatch.setattr(M, "log", lambda kind, **kw: events.update({kind: kw}))
    monkeypatch.setattr(SA, "_cursor_param", {"name": None})
    return e, e.audit_transport.return_value.request, events


def test_sports_reads_bounded_pages_and_validates_inventory(audit):
    e, req, events = audit
    req.side_effect = [{"activities": [{"type": "OTHER"}], "nextCursor": "next+token"},
                       {"activities": [], "eof": True}]
    assert e.account_audit()
    assert [c.args for c in req.call_args_list] == [
        ("GET", "/v1/portfolio/activities?limit=100"),
        ("GET", "/v1/portfolio/activities?cursor=next%2Btoken&limit=100")]
    assert events["ACCOUNT_AUDIT"]["pages"] == 2
    assert e._audit_ok_at > 10


def test_capped_walk_never_refreshes_or_publishes_zero(audit, monkeypatch):
    e, req, events = audit
    req.side_effect = [{"activities": [{"type": "OTHER"}], "nextCursor": str(n)} for n in range(200)]
    e.reward_check = lambda: True
    monkeypatch.setattr(M, "ECONOMICS_REPORT", False)
    e._last_reward = t = time.monotonic()
    assert not e.audit_round()
    assert req.call_count == 200
    assert e._last_reward == t
    assert e._audit_ok_at == 10
    assert e._pilot_at is None and e._crypto_meter_at is None
    assert e._pilot == e._crypto_meter == {"realized_net_usd": "1"}
    e.inventory_reconcile.assert_called_once()
    e.pilot_meter.assert_not_called()
    e.crypto_meter.assert_not_called()
    report = events["ACCOUNT_AUDIT"]
    assert not report["ok"] and report["walk_ended"] == "max_pages"
    assert report["report"] is None


@pytest.mark.parametrize("page", [None, {}, {"activities": [], "eof": False},
                                   {"activities": [None], "eof": True},
                                   {"activities": [{}], "eof": "false"},
                                   {"activities": [{}], "nextCursor": "loop"}])
def test_broken_or_repeated_page_fails_closed(audit, page):
    e, req, events = audit
    req.return_value = page
    assert not e.account_audit()
    assert req.call_count <= 2
    assert not events["ACCOUNT_AUDIT"]["ok"]
    assert e._audit_ok_at == 10


def test_incomplete_positions_never_refresh(audit):
    e, req, events = audit
    req.return_value = {"activities": [], "eof": True}
    e.inventory_reconcile.return_value["reconciled"] = False
    assert not e.account_audit()
    assert not events["ACCOUNT_AUDIT"]["ok"]
    assert e._audit_ok_at == 10


def test_empty_history_cannot_explain_known_fills(audit):
    e, req, events = audit
    e.b.d["markets"] = {"game": {"orders": {"order": {"filled": "0.5"}}}}
    req.return_value = {"activities": [], "eof": True}
    assert not e.account_audit()
    assert events["ACCOUNT_AUDIT"]["missing_trades"]
    e.pilot_meter.assert_not_called()


def test_failed_round_does_not_republish_cached_money(audit, monkeypatch):
    from src import pmus_campaign_economics as ce
    e, _, events = audit
    e._reward_rows = (time.monotonic(), True, [], 0)
    e.since = None
    economics = Mock(return_value={})
    monkeypatch.setattr(ce, "economics", economics)
    monkeypatch.setattr(M.RL, "ON", False)
    e.economics_report(True, False, force=True)
    assert economics.call_args.args[0] is None
