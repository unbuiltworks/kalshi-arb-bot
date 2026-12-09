"""Sports lane behind L5_VENUE_AUTHORITATIVE (default OFF)."""
from decimal import Decimal as D

import pytest

from src import l5_account_canonical as CAN
from src import l5_venue_authoritative as VA
import datetime as dt

from tests.l5_venue_auth_fixture import ALONE, block
from tests.test_pmus_sports_account_reservation import (  # noqa: F401
    S1, _doc, a, sent)


@pytest.fixture(autouse=True)
def off(monkeypatch):
    for k in (VA.LANE_MODE_ENV, CAN.LIFETIME_ENV, CAN.AGGREGATE_ENV):
        monkeypatch.delenv(k, raising=False)


def doc_with(box, life="-90.5407", ceiling="85", **kw):
    d = _doc("0", mx="25")
    d["account_risk"].update(lifetime_realized_usd=life,
                             cumulative_loss_ceiling_usd=ceiling)
    d["account_risk"][VA.BLOCK_KEY] = block(ceiling=ceiling, **kw)
    box["doc"] = d
    return d


def test_off_the_verdict_is_unchanged(a, monkeypatch):
    e, v, box = a
    doc_with(box)
    r = e.account_risk()
    assert r["ok"] is False and r["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert "venue_authoritative" not in r


def test_shadow_reports_and_changes_nothing(a, monkeypatch):
    e, v, box = a
    doc_with(box)
    monkeypatch.setenv(VA.LANE_MODE_ENV, "SHADOW")
    r = e.account_risk()
    assert r["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert r["venue_authoritative"]["headroom_usd"] == "10.7485"
    assert r["venue_authoritative"]["lane_headroom_usd"] == "5.3742"


def test_enforce_uses_the_venue_figure_dec7(a, monkeypatch):
    e, v, box = a
    doc_with(box, lane_shares=ALONE["sports"])
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    r = e.account_risk()
    assert r["ok"], r
    assert D(r["lifetime_realized_usd"]) == D("-74.2515")
    assert D(r["loss_room_usd"]) == D("10.7485")
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == [(S1, "YES", "0.55")]


@pytest.mark.parametrize("kw", [{"cash_usd": None}, {"register": None},
                                {"unreadable_keys": ["x"]}])
def test_enforce_refuses_when_block_refuses(a, monkeypatch, kw):
    e, v, box = a
    doc_with(box, **kw)
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    r = e.account_risk()
    assert r["ok"] is False and r["reason"].startswith("VENUE_AUTHORITATIVE:")
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == []


def test_enforce_refuses_missing_block_and_ceiling_disagreement(
        a, monkeypatch):
    e, v, box = a
    d = doc_with(box)
    d["account_risk"]["cumulative_loss_ceiling_usd"] = "80"
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    assert e.account_risk()["reason"].endswith("CEILING_DISAGREES_WITH_ACCOUNT_RISK")
    d = doc_with(box)
    del d["account_risk"][VA.BLOCK_KEY]
    e._acct_risk = None
    assert e.account_risk()["reason"].endswith("NOT_PUBLISHED")


def test_enforce_own_unbooked_losses_not_counted_twice(a, monkeypatch):
    e, v, box = a
    doc_with(box)
    mk = e.b.m("aec-open")
    mk["mark0"] = {"date": e._today(), "value": "0"}
    mk["mark"] = "-0.25"
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    r = e.account_risk()
    assert D(r["lifetime_realized_usd"]) == D("-79.6258")   # 5.3742 - 85


def test_enforce_daily_halt_still_binds(a, monkeypatch):
    e, v, box = a
    d = doc_with(box)
    d["account_risk"]["utc_day_realized_usd"] = "-50"
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    assert e.account_risk()["reason"] == "ACCOUNT_DAILY_LOSS_HALT"


def test_enforce_shared_room_is_this_lanes_half(a, monkeypatch):
    e, v, box = a
    doc_with(box)
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    r = e.account_risk()
    assert r["ok"] and D(r["loss_room_usd"]) == D("5.3742")
    assert r["venue_authoritative"]["account_lifetime_usd"] == "-74.2515"


def _stale(box):
    box["doc"]["account_risk"][VA.BLOCK_KEY] = block(
        now=dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=60))


def _reseal(box, **over):
    b = dict(box["doc"]["account_risk"][VA.BLOCK_KEY], **over)
    box["doc"]["account_risk"][VA.BLOCK_KEY] = VA.seal(b)


@pytest.mark.parametrize("mut,code", [
    (lambda box: box["doc"]["account_risk"].pop(VA.BLOCK_KEY),
     "NOT_PUBLISHED"),
    (_stale, "STALE"),
    (lambda box: box["doc"]["account_risk"].__setitem__(VA.BLOCK_KEY, block(
        journal={"corrupt": None, "full_pass_utc": None,
                 "last_pass_utc": None})), "JOURNAL_NO_COMPLETE_PASS"),
    (lambda box: _reseal(box, trading_only_usd="-60"), "IDENTITY_FAILED"),
    (lambda box: _reseal(box, anchor={"utc": "2026-12-07T21:26:00Z",
                                      "cash_usd": "293.4641"}),
     "ANCHOR_NOT_PINNED"),
    (lambda box: _reseal(box, schema="l5-venue-authoritative/0"), "SCHEMA"),
    (lambda box: box["doc"]["account_risk"].__setitem__(VA.BLOCK_KEY, block(
        register=[{"id": "x", "status": "OPEN"}])), "REGISTER_OPEN:x"),
    (lambda box: box["doc"]["account_risk"].__setitem__(VA.BLOCK_KEY, block(
        lane_shares="BTC5M=1")), "NO_SHARE_FOR_LANE"),
])
def test_enforce_matrix_distinct_reasons_and_nothing_sent(
        a, monkeypatch, mut, code):
    e, v, box = a
    doc_with(box)
    mut(box)
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    r = e.account_risk()
    assert r["ok"] is False and r["reason"] == "VENUE_AUTHORITATIVE:" + code
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == []
