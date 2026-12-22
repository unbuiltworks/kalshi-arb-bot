"""Account activity, positions and orders must justify an audit independently."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src import pmus_settlement_auditor as SA
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_audit_starvation import eng  # noqa: F401


@pytest.fixture
def rig(eng, monkeypatch):
    monkeypatch.setattr(M, "REWARD_CHECK_S", 3600.)
    monkeypatch.setattr(M, "AUDIT_MAX_AGE_S", 0)
    monkeypatch.setattr(M, "ECONOMICS_REPORT", True)
    monkeypatch.setattr(SA, "_cursor_param", {"name": None})
    monkeypatch.setattr(eng, "audit_transport", lambda: object())
    monkeypatch.setattr(eng, "reward_check", Mock(return_value=True))
    for attr in ("pilot_meter", "crypto_meter", "settle_lookups", "economics_report"):
        monkeypatch.setattr(eng, attr, Mock())
    eng.v.positions_snapshot = Mock(return_value={
        "rows": [], "open_orders": [], "pages": 1, "complete": True})
    eng._audit_ok_at = 10.
    eng._pilot, eng._pilot_at = {"still": "loss"}, 9.
    eng._last_reward = M.time.monotonic()
    return eng


def _no_refresh(e):
    assert e._audit_ok_at == 10. and e._pilot_at == 9.
    assert e._pilot == {"still": "loss"}
    assert e.audit_blocks()
    for f in (e.pilot_meter, e.crypto_meter, e.economics_report):
        f.assert_not_called()


def _raw(mp, *pages):
    read = Mock(side_effect=pages)
    mp.setattr(SA.q1.base, "_get_with_retry", read)
    return read


def test_production_page_cap_suppresses_partial_economics_and_recovers(rig, monkeypatch, capsys):
    read = _raw(monkeypatch, *[
        {"activities": [{"id": str(i)}], "nextCursor": str(i), "eof": False}
        for i in range(200)], {"activities": [], "eof": True})
    before = rig._last_reward
    assert not rig.audit_round()
    assert read.call_count == 200
    _no_refresh(rig)
    assert rig._last_reward == before
    rig.v.positions_snapshot.assert_called_once()
    rig.settle_lookups.assert_called_once()
    line = next(x for x in capsys.readouterr().out.splitlines() if '"ACCOUNT_AUDIT"' in x)
    assert '"ok":false' in line and '"walk_ended":"max_pages"' in line
    assert "settled_realized_usd" not in line
    rig.reward_check.return_value = False
    assert not rig.audit_round()
    assert rig._last_reward < before and rig.v.positions_snapshot.call_count == 2
    _no_refresh(rig)
    assert read.call_count == 200
    rig.reward_check.return_value = True
    rig._history_limited_until = 0
    assert rig.audit_round()
    for f in (rig.pilot_meter, rig.crypto_meter, rig.economics_report):
        f.assert_called_once()
    assert read.call_count == 201
    assert not rig.audit_blocks() and rig._audit_ok_at > 10.


@pytest.mark.parametrize("reply", [
    None, {}, {"eof": True}, {"activities": {}, "eof": True},
    {"activities": [None], "eof": True}, {"activities": [{}], "eof": True},
    {"activities": [], "eof": "false"}, {"activities": [], "eof": 1},
    {"activities": [], "eof": False}, {"activities": []},
    {"activities": [], "eof": True, "nextCursor": "x"},
    {"activities": [], "eof": False, "nextCursor": "x"}, RuntimeError("offline")])
def test_bad_first_page_cannot_claim_no_income(rig, monkeypatch, reply):
    _raw(monkeypatch, reply)
    assert not rig.audit_round()
    _no_refresh(rig)
    rig.v.positions_snapshot.assert_called_once()


@pytest.mark.parametrize("last", [RuntimeError("offline"),
    {"activities": [{"id": "b"}], "nextCursor": "p", "eof": True},
    {"activities": [False], "eof": True}])
def test_incomplete_after_good_first_page(rig, monkeypatch, last):
    _raw(monkeypatch, {"activities": [{"id": "a"}], "nextCursor": "p"}, last)
    assert not rig.audit_round()
    _no_refresh(rig)


def test_bad_middle_page_is_not_forgotten(rig, monkeypatch):
    _raw(monkeypatch, {"activities": [{"id": "a"}], "nextCursor": "p"},
         {"activities": [{"id": "b"}], "nextCursor": "p"},
         {"activities": [], "eof": True})
    assert not rig.audit_round()
    _no_refresh(rig)


@pytest.mark.parametrize("delta", [
    {"since": "later"}, {"complete_to_since": 1}, {"pages_intact": None},
    {"errors": ["429"]}, {"truncated_by_page_cap": True},
    {"truncated_by_error": True}, {"ended": "unknown"}, {"rows": None}])
def test_contradictory_walk_is_not_trusted(rig, monkeypatch, delta):
    answer = dict(rows=[], ended="eof", pages_intact=True, complete_to_since=True,
                  since=rig.AUDIT_SINCE)
    answer.update(delta)
    monkeypatch.setattr(SA, "activity_pages", lambda *a, **kw: answer)
    assert not rig.audit_round()
    _no_refresh(rig)


@pytest.mark.parametrize("ts,ok", [
    ("2026-11-14T15:29:59Z", True), ("2026-11-14T15:30:00.123Z", False),
    ("2026-11-14T15:29:59-01:00", False), ("000", False),
    ("2026-11-14T15:29:59", False)])
def test_since_boundary_uses_aware_instant(rig, monkeypatch, ts, ok):
    rig.AUDIT_SINCE = "2026-11-14T15:30:00Z"
    _raw(monkeypatch, {"activities": [{"createTime": ts}], "nextCursor": "x"})
    assert rig.audit_round() is ok
    if not ok:
        _no_refresh(rig)


def test_partial_positions_do_not_clear_a_known_mismatch(rig, monkeypatch):
    _raw(monkeypatch, {"activities": [], "eof": True})
    rig._audit_strikes = {"position_mismatch": 1}
    rig.v.positions_snapshot.return_value["complete"] = False
    assert not rig.audit_round()
    assert rig._audit_strikes == {"position_mismatch": 1}
    assert rig._venue_net is None
    _no_refresh(rig)


def test_inventory_and_history_must_agree(rig, monkeypatch):
    _raw(monkeypatch, {"activities": [], "eof": True})
    rig.b.m("aec-x")["pos"]["YES"] = "1"
    assert not rig.audit_round()
    _no_refresh(rig)


def _snapshot(*answers, limit=20):
    get = Mock(side_effect=answers)
    v = SimpleNamespace(q1=SimpleNamespace(base=SimpleNamespace(_get_with_retry=get)), t=object())
    return M.Venue.positions_snapshot(v, limit), get


@pytest.mark.parametrize("bad", [
    None, {}, {"positions": None, "eof": True},
    {"positions": [], "eof": "true"}, {"positions": [], "eof": False},
    {"positions": [], "nextCursor": "x", "eof": True},
    {"positions": [None], "eof": True}, {"positions": {"s": False}, "eof": True},
    {"positions": {"s": {"marketSlug": "t", "netPosition": 1}}, "eof": True},
    {"positions": [{"marketSlug": "s"}], "eof": True},
    {"positions": {"s": {"netPosition": "NaN"}}, "eof": True},
    {"positions": {"s": {"netPosition": "Infinity"}}, "eof": True},
    {"positions": [{"marketSlug": "s", "qty": "1"}] * 2, "eof": True}])
def test_bad_position_replies_are_not_evidence_of_flat_inventory(bad):
    snap, _ = _snapshot(bad, {"orders": []})
    assert not snap["complete"]


@pytest.mark.parametrize("bad", [None, {}, {"orders": {}}, {"orders": [None]},
    {"orders": [], "nextCursor": "p"}, {"orders": [], "eof": False},
    {"orders": [{"id": "x"}]}, {"orders": [{"id": "x", "marketSlug": "s"}] * 2}])
def test_unverified_orders_are_not_an_empty_order_list(bad):
    snap, _ = _snapshot({"positions": {}, "eof": True}, bad)
    assert not snap["complete"]


def test_valid_paginated_inventory_and_explicit_end():
    snap, get = _snapshot(
        {"positions": {"s": {"netPosition": 1}}, "nextCursor": "p&1"},
        {"positions": [{"marketSlug": "t", "qtyBought": 1, "qtySold": 2}], "eof": True},
        {"orders": [{"id": "x", "marketSlug": "t"}]})
    assert snap["complete"] and snap["pages"] == 2
    assert get.call_args_list[1].args[1].endswith("cursor=p%261")
    assert len(snap["rows"]) == 2 and len(snap["open_orders"]) == 1


def test_position_page_limit_and_repeated_cursor():
    p = {"positions": {"s": {"netPosition": 1}}, "nextCursor": "p"}
    q = {"positions": {"t": {"netPosition": 1}}, "nextCursor": "p"}
    assert not _snapshot(p, {"orders": []}, limit=1)[0]["complete"]
    assert not _snapshot(p, q, {"orders": []})[0]["complete"]


def test_shared_crypto_meter_cannot_trade_on_old_positive_evidence(rig, monkeypatch):
    rig._crypto_meter = {"positions_checked": True, "unconfirmed": []}
    rig._crypto_meter_at = M.time.monotonic()
    assert rig.crypto_meter_block() is None
    _raw(monkeypatch, {}, {"activities": [], "eof": True})
    assert not rig.audit_round()
    assert rig.crypto_meter_block() == "account_audit_incomplete"
    assert rig.audit_round()
    rig.crypto_meter.assert_called_once()


@pytest.mark.parametrize("ordinary_gate", [False, True])
def test_placement_rechecks_bad_audit_and_remaining_completion_room(
        rig, monkeypatch, ordinary_gate, capsys):
    monkeypatch.setattr(M, "FINAL_GATE", ordinary_gate)
    monkeypatch.setattr(M, "MIN_TOUCH_QTY", M.D("0"))
    rig.v.states = {}
    slug = "aec-atp-a-b-2026-11-25"
    mk = rig.b.m(slug)
    _raw(monkeypatch, {})
    assert not rig.audit_round()
    for stage in ("rn1_open", "rn1_extend", "two_sided_complete"):
        rig.place(slug, "YES", M.D("0.40"), M.D("1"), stage)
    assert not rig.v.orders
    assert "place_refused_final_gate" in capsys.readouterr().out
    mk["pos"]["NO"], mk["cost"]["NO"] = "1", "0.45"
    rig.place(slug, "YES", M.D("0.40"), M.D("1"), "two_sided_complete")
    assert len(rig.v.orders) == 1
    # The resting completion has consumed the available room already.
    assert rig.final_gate(slug, "YES", "0.40", "1", "two_sided_complete") == \
        "account_audit_incomplete"
