"""BTC5m lane behind L5_VENUE_AUTHORITATIVE (default OFF). Same Dec 7
fixture as the sports lane test: the same 10.7485."""
from decimal import Decimal as D

import pytest

from src import l5_account_canonical as CAN
from src import l5_btc5m_runner as RUN
from src import l5_venue_authoritative as VA
from tests.l5_venue_auth_fixture import ALONE, block
from tests.test_l5_btc5m_lifetime_own_losses import (
    PRIOR, TODAY, basis, hist, own)
import datetime as dt

from tests.test_l5_btc5m_runner import risk_doc

#: the account as of the Dec 7 flat read (the fixture's rows postdate the
#: runner tests' November NOW)
NOW = dt.datetime(2026, 12, 7, 21, 27, tzinfo=dt.timezone.utc)

URL = "http://15m/registry"
DAY = NOW.strftime("%Y-%m-%d")
LOSS = {PRIOR: "-0.30", TODAY: "-0.05"}


@pytest.fixture(autouse=True)
def off(monkeypatch):
    for k in (VA.LANE_MODE_ENV, CAN.LIFETIME_ENV, CAN.AGGREGATE_ENV,
              CAN.PEER_URLS_ENV):
        monkeypatch.delenv(k, raising=False)
    RUN._VA_SEQ.clear()
    RUN._PUBLISHED_LOSSES.update(losses=None, at=None)


def read(blk="dec7", ceiling="85", life="-79.4351", shares=None, **over):
    kw = dict(utc_day=DAY, utc_day_realized_usd="0", daily_halt_usd="50",
              lifetime_realized_usd=life,
              cumulative_loss_ceiling_usd=ceiling, lifetime_basis=basis({}),
              venue_basis={"state": "REPORT", "summary": {
                  "downward_adjustment_usd": "-8.0656",
                  "upward_difference_pending_usd": "0"}})
    kw.update(over)
    doc = risk_doc(**kw)
    doc["as_of_utc"] = (NOW - dt.timedelta(seconds=3)).isoformat()
    if blk == "dec7":
        blk = block(now=NOW, ceiling=ceiling,
                    **({} if shares is None else {"lane_shares": shares}))
    if blk is not None:
        doc["account_risk"][VA.BLOCK_KEY] = blk
    return RUN.account_risk(url=URL, now=NOW, own_unaccounted=own(
        hist(**LOSS)), fetch=lambda u: doc)


def test_off_unchanged_conservative_basis_blocks():
    r = read()
    assert r["ok"] is False
    assert r["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert "venue_authoritative" not in r


def test_shadow_reports_only(monkeypatch):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "SHADOW")
    r = read()
    assert r["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert r["venue_authoritative"]["headroom_usd"] == "10.7485"
    assert r["venue_authoritative"]["lane_headroom_usd"] == "5.3742"


def test_enforce_dec7_headroom_identical_to_sports(monkeypatch):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    r = read(shares=ALONE["btc5m"])
    assert r["ok"], r
    assert D(r["lifetime_realized_usd"]) == D("-74.2515")
    assert D(r["loss_room_usd"]) == D("10.7485")


@pytest.mark.parametrize("blk", [None, {"schema": "x"}])
def test_enforce_refuses_missing_or_bad_block(monkeypatch, blk):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    r = read(blk=blk)
    assert r["ok"] is False and r["reason"].startswith("VENUE_AUTHORITATIVE:")


def test_enforce_refuses_refused_block_and_ceiling_disagreement(monkeypatch):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    r = read(blk=block(now=NOW, cash_usd=None))
    assert r["reason"] == "VENUE_AUTHORITATIVE:CASH_NOT_READ"
    r = read(blk=block(now=NOW, ceiling="85"), ceiling="80")
    assert r["reason"].endswith("CEILING_DISAGREES_WITH_ACCOUNT_RISK")


def test_enforce_ceiling_reached_still_refuses(monkeypatch):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    r = read(blk=block(now=NOW, cash_usd="250"))
    assert r["ok"] is False
    assert r["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"


def test_enforce_daily_halt_still_binds(monkeypatch):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    r = read(utc_day_realized_usd="-50")
    assert r["reason"] == "ACCOUNT_DAILY_LOSS_HALT"


def test_enforce_shared_room_is_this_lanes_half(monkeypatch):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    r = read()
    assert r["ok"] and D(r["loss_room_usd"]) == D("5.3742")
    assert r["venue_authoritative"]["account_lifetime_usd"] == "-74.2515"


def _resealed(**over):
    return VA.seal(dict(block(now=NOW), **over))


@pytest.mark.parametrize("blk,now_shift,code", [
    (None, 0, "NOT_PUBLISHED"),
    ("dec7", 31, "STALE"),
    (lambda: block(now=NOW, journal={"corrupt": None, "full_pass_utc": None,
                                     "last_pass_utc": None}), 0,
     "JOURNAL_NO_COMPLETE_PASS"),
    (lambda: _resealed(trading_only_usd="-60"), 0, "IDENTITY_FAILED"),
    (lambda: _resealed(anchor={"utc": "2026-12-07T21:26:00Z",
                               "cash_usd": "293.4641"}), 0,
     "ANCHOR_NOT_PINNED"),
    (lambda: _resealed(schema="l5-venue-authoritative/0"), 0, "SCHEMA"),
    (lambda: block(now=NOW, register=[{"id": "x", "status": "OPEN"}]), 0,
     "REGISTER_OPEN:x"),
    (lambda: block(now=NOW, lane_shares="pmus-sports-two-sided=1"), 0,
     "NO_SHARE_FOR_LANE"),
])
def test_enforce_matrix_distinct_reasons(monkeypatch, blk, now_shift, code):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    if callable(blk):
        blk = blk()
    if now_shift:
        blk = block(now=NOW - dt.timedelta(seconds=now_shift))
    r = read(blk=blk)
    assert r["ok"] is False and r["reason"] == "VENUE_AUTHORITATIVE:" + code
