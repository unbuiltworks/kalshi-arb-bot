"""The one-time campaign-scoped allowance past the account's cumulative
loss ceiling (owner authorization 2026-12-03). It may only replace the
cumulative check, for the named campaign, down to a frozen figure."""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests.test_l5_btc5m_runner import NOW, _on, risk, risk_doc

CID = "btc5m-campaign-test"


def allowance(**over):
    a = {"campaign_id": CID, "anchor_lifetime_usd": "-20.50",
         "allowance_usd": "0.60",
         "issued_utc": (NOW - dt.timedelta(minutes=5)).isoformat(),
         "expires_utc": (NOW + dt.timedelta(hours=2)).isoformat()}
    a.update(over)
    return json.dumps(a)


@pytest.fixture
def armed(monkeypatch):
    monkeypatch.setenv(X.CAMPAIGN_LOSS_HALT_ENV,
                       json.dumps({"campaign_id": CID}))
    monkeypatch.setenv(RUN.CEILING_ALLOWANCE_ENV, allowance())


def over_ceiling(life="-20.50", **o):
    return risk(lifetime_realized_usd=life, **o)


def test_without_the_document_the_ceiling_refuses_as_before(monkeypatch):
    monkeypatch.delenv(RUN.CEILING_ALLOWANCE_ENV, raising=False)
    got = over_ceiling()
    assert got["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert got["ceiling_allowance"]["why"] == "NOT_SET"


def test_the_allowance_admits_at_most_its_amount_below_the_anchor(armed):
    got = over_ceiling()
    assert got["ok"] is True and D(got["loss_room_usd"]) == D("0.60")
    got = over_ceiling(life="-20.90")
    assert got["ok"] is True and D(got["loss_room_usd"]) == D("0.20")


def test_it_never_replenishes(armed):
    #: 0.60 lost below the frozen anchor: spent, whatever happens next
    got = over_ceiling(life="-21.10")
    assert got["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert got["ceiling_allowance"]["why"] == "ALLOWANCE_SPENT"


@pytest.mark.parametrize("over,why", [
    ({"campaign_id": "another"}, "NOT_THIS_CAMPAIGN"),
    ({"allowance_usd": "0.61"}, "ALLOWANCE_OUT_OF_RANGE"),
    ({"allowance_usd": "0"}, "ALLOWANCE_OUT_OF_RANGE"),
    ({"anchor_lifetime_usd": "1"}, "ANCHOR_OUT_OF_RANGE"),
    ({"expires_utc": (NOW + dt.timedelta(hours=4)).isoformat()},
     "DATES_INCOHERENT"),
    ({"issued_utc": (NOW + dt.timedelta(minutes=1)).isoformat()},
     "NOT_YET_VALID"),
    ({"issued_utc": (NOW - dt.timedelta(hours=2)).isoformat(),
      "expires_utc": (NOW - dt.timedelta(seconds=1)).isoformat()},
     "EXPIRED"),
    ({"anchor_lifetime_usd": None}, "UNREADABLE"),
])
def test_every_flaw_refuses(armed, monkeypatch, over, why):
    monkeypatch.setenv(RUN.CEILING_ALLOWANCE_ENV, allowance(**over))
    got = over_ceiling()
    assert got["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert got["ceiling_allowance"]["why"] == why


def test_no_campaign_loss_halt_means_no_allowance(armed, monkeypatch):
    monkeypatch.delenv(X.CAMPAIGN_LOSS_HALT_ENV, raising=False)
    assert over_ceiling()["ceiling_allowance"]["why"] == "UNREADABLE"


def test_the_daily_halt_still_binds_first(armed):
    got = over_ceiling(utc_day_realized_usd="-5.00")
    assert got["reason"] == "ACCOUNT_DAILY_LOSS_HALT"


def test_the_daily_room_still_caps_the_allowance(armed):
    got = over_ceiling(utc_day_realized_usd="-4.80")
    assert got["ok"] is True and D(got["loss_room_usd"]) == D("0.20")


@pytest.mark.parametrize("key,tag", [
    ("portfolio_drawdown", "ACCOUNT_DRAWDOWN"),
    ("equity_baseline", "ACCOUNT_EQUITY_BASELINE")])
def test_the_venue_equity_controls_still_bind(armed, key, tag):
    got = over_ceiling(**{key: _on(refusal="LIMIT")})
    assert got["reason"] == "%s:LIMIT" % tag
    got = over_ceiling(**{key: _on(room="0.10")})
    assert got["ok"] is True and D(got["loss_room_usd"]) == D("0.10")


def test_inside_the_ceiling_the_document_changes_nothing(armed):
    with_doc = risk()
    assert with_doc["ok"] is True and "ceiling_allowance" not in with_doc
