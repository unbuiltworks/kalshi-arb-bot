"""BTC5m lane allocation gate on the real `_place` path (refuse-only, off
unless L5_LANE_ALLOCATION_PATH is set). Self-contained: the published
venue-authoritative block is built here, not from the account journal."""
import datetime as dt
import json
import os
import types
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_lane_allocation as LA
from src import l5_venue_authoritative as VA
from tests import test_l5_btc5m_execution as TB

SP = LA.SPORTS_LANE
BT = LA.BTC5M_LANE


def block(shares, at, **over):
    """A sealed OK block whose identities close: $10 trading loss against
    the $85 ceiling, $75 headroom."""
    anchor = VA.ANCHOR_CASH_USD
    b = {"schema": VA.SCHEMA, "sequence": 1, "as_of_utc": VA.iso(at),
         "anchor": {"utc": VA.ANCHOR_UTC, "cash_usd": str(anchor)},
         "authorized_ceiling_usd": str(VA.AUTHORIZED_CEILING_USD),
         "status": VA.OK, "reason": None, "ceiling_usd": "85",
         "worst_case_equity_usd": str(anchor - 10),
         "equity_change_since_anchor_usd": "-10",
         "non_trade_flows_by_class": {}, "non_trade_flows_usd": "0",
         "register_reserve_usd": "0", "trading_only_usd": "-10",
         "lifetime_for_ceiling_usd": "-10", "headroom_usd": "75",
         "lane_shares": shares}
    b.update(over)
    return VA.seal(b)


def write_doc(path, shares, issued="2026-11-11T11:00:00Z", confirm=True):
    doc = LA.seal({"schema": LA.SCHEMA, "allocation_id": "a1",
                   "issued_utc": issued,
                   "shares": {k: str(v) for k, v in shares.items()}})
    with open(path, "w") as fh:
        json.dump(doc, fh)
    if confirm:
        with open(path + ".confirm", "w") as fh:
            fh.write(LA.confirmation_for(doc["content_sha256"]))
    return doc


def published(path, at):
    """What the publisher would put in the block from the owner's doc."""
    holder = types.SimpleNamespace()
    return block(LA.current_shares(holder, 0.0, env={LA.PATH_ENV: path}), at)


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    for k in TB.ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("L5_ACCOUNT_LANE_SHARES", raising=False)
    TB.authorize_5m(monkeypatch, tmp_path, now_fn=lambda: TB.T0,
                    starts=(TB.W_1200, TB.W_1205))
    for k, v in TB.ARMED.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("L5_SHARED_RESERVATION",
                       str(tmp_path / "shared_reservation.json"))
    return TB.Rig(tmp_path)


@pytest.fixture()
def on(tmp_path, monkeypatch):
    p = str(tmp_path / "alloc.json")
    monkeypatch.setenv(LA.PATH_ENV, p)
    return p


def lane_refused(rep):
    return [r for r in TB.reasons(rep) if r.startswith("LANE_ALLOCATION")]


class TestOff:

    def test_path_unset_places_as_before_and_reads_nothing(
            self, rig, monkeypatch):
        monkeypatch.delenv(LA.PATH_ENV, raising=False)
        rig.ex.lane_block = "garbage that would refuse if read"
        rep = rig.step()
        assert rig.sent() == [TB.FIRST], rep
        assert "lane_allocation" not in rep["exposure"]


class TestOn:

    def test_confirmed_share_one_admits_within_headroom(self, rig, on):
        write_doc(on, {BT: 1})
        rig.ex.lane_block = published(on, TB.T0)
        rep = rig.step()
        assert rig.sent() == [TB.FIRST], rep
        g = rep["exposure"]["lane_allocation"]
        assert g["ok"], g

    def test_add_beyond_headroom_refuses(self, rig, on):
        write_doc(on, {BT: "0.001", SP: "0.999"})   # 0.0750 < 0.0986
        rig.ex.lane_block = published(on, TB.T0)
        rep = rig.step()
        assert rig.venue.sent == []
        assert lane_refused(rep), TB.reasons(rep)

    def test_share_zero_refuses_adds_but_completion_passes(
            self, rig, on, monkeypatch):
        write_doc(on, {BT: 1})
        rig.ex.lane_block = published(on, TB.T0)
        TB.opened(rig)
        rig.venue.fill("v1")
        # the owner moves the whole share to sports
        write_doc(on, {BT: 0, SP: 1}, issued="2026-11-11T11:30:00Z")
        rig.tick()
        rig.ex.lane_block = published(on, rig.now)
        rep = rig.step(bid="0.63", ask="0.65")
        assert rep["action"] == C.HEDGE_UNDERDOG
        assert rig.sent() == [TB.FIRST, ("DOWN", D("0.35"), D("0.17"))], rep
        # a same-side add at share 0 refuses
        rig.tick()
        rig.ex.lane_block = published(on, rig.now)
        TB.scripted(monkeypatch, TB.place(side="UP", price="0.30",
                                          qty="0.20"))
        rep = rig.step()
        assert lane_refused(rep), TB.reasons(rep)
        assert len(rig.venue.sent) == 2

    @pytest.mark.parametrize("case,why", [
        ("missing", "VENUE_AUTHORITATIVE:NOT_PUBLISHED"),
        ("stale", "VENUE_AUTHORITATIVE:STALE"),
        ("unsealed", "VENUE_AUTHORITATIVE:SEAL_MISMATCH"),
    ])
    def test_bad_block_refuses(self, rig, on, case, why):
        write_doc(on, {BT: 1})
        b = published(on, TB.T0)
        if case == "missing":
            b = None
        elif case == "stale":
            b = published(on, TB.T0 - dt.timedelta(seconds=60))
        else:
            b = dict(b, headroom_usd="80")
        rig.ex.lane_block = b
        rep = rig.step()
        assert rig.venue.sent == []
        assert lane_refused(rep) == ["LANE_ALLOCATION:" + why]

    @pytest.mark.parametrize("case", ["tampered", "unconfirmed", "absent"])
    def test_bad_document_fails_closed(self, rig, on, case):
        doc = write_doc(on, {BT: 1}, confirm=(case != "unconfirmed"))
        if case == "tampered":
            doc["shares"][BT] = "0.9"           # seal no longer matches
            with open(on, "w") as fh:
                json.dump(doc, fh)
        elif case == "absent":
            os.remove(on)
        rig.ex.lane_block = published(on, TB.T0)
        rep = rig.step()
        assert rig.venue.sent == []
        assert lane_refused(rep), TB.reasons(rep)
