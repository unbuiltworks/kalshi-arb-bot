"""Offline Sports / account publisher boundary. No credentials or network."""
import datetime as dt
import os
import unittest
from decimal import Decimal as D
from unittest.mock import patch

from src import l5_account_risk as ar
from src import l5_venue_authoritative as va

NOW = dt.datetime(2026, 12, 20, 15, 35, tzinfo=dt.timezone.utc)
LANE = "pmus-sports-two-sided"


def make_doc(loss="82.0011", share="0.5", ceiling="104"):
    block = va.seal(dict(
        schema=va.SCHEMA, sequence=7, as_of_utc=va.iso(NOW), status=va.OK,
        anchor=dict(utc=va.ANCHOR_UTC, cash_usd=str(va.ANCHOR_CASH_USD)),
        authorized_ceiling_usd=ceiling, ceiling_usd=ceiling,
        worst_case_equity_usd=str(va.ANCHOR_CASH_USD - D(loss)),
        equity_change_since_anchor_usd=str(-D(loss)), register_reserve_usd="0",
        non_trade_flows_usd="0", non_trade_flows_by_class={},
        trading_only_usd=str(-D(loss)), lifetime_for_ceiling_usd=str(-D(loss)),
        headroom_usd=str(D(ceiling) - D(loss)), lane_shares={LANE: share}))
    return dict(as_of_utc=va.iso(NOW), account_risk=dict(
        venue_authoritative=block, cumulative_loss_ceiling_usd=ceiling,
        utc_day="2026-12-20", daily_halt_usd="4", utc_day_realized_usd="0",
        readable=True))


def run_lane(doc, lane=LANE, **kw):
    return va.lane_document(doc, now=NOW, lane=lane, **kw)


class TestSportsPublisher(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {va.SPORTS_COMPAT_ENV: "1",
                                      ar.DRAWDOWN_REQUIRED_ENV: "0"})
        env.start()
        self.addCleanup(env.stop)

    def test_default_refuses(self):
        os.environ.pop(va.SPORTS_COMPAT_ENV)
        self.assertIsNone(run_lane(make_doc())["doc"])

    def test_legacy(self):
        d = make_doc(ceiling="85")
        with patch.dict(os.environ, {va.SPORTS_COMPAT_ENV: "0"}):
            old = run_lane(d)
        self.assertEqual(old, run_lane(d))
        self.assertTrue(old["verdict"]["ok"])

    def test_cap_before_share_and_account_gate(self):
        d = make_doc()
        view = run_lane(d, own_add="-0.05")
        self.assertEqual(view["verdict"]["lane_headroom_usd"], "1.4994")
        result = ar.evaluate(view["doc"], now=NOW, own_unaccounted="-0.05")
        self.assertTrue(result["ok"])
        self.assertEqual(D(result["loss_room_usd"]), D("1.4994"))
        self.assertNotIn("lifetime_realized_usd", d["account_risk"])

    def test_no_room(self):
        for d in (make_doc("85"), make_doc("86"), make_doc(share="0")):
            view = run_lane(d)
            self.assertFalse(view["verdict"]["ok"])
            self.assertFalse(ar.evaluate(view["doc"], now=NOW)["ok"])

    def test_unapproved(self):
        for cap in ("86", "103", "104.01", "105"):
            self.assertIsNone(run_lane(make_doc(ceiling=cap))["doc"])
        for lane in (None, "btc5m"):
            self.assertIsNone(run_lane(make_doc(), lane)["doc"])

    def test_external_ceiling_must_agree(self):
        for cap in (None, "85", "bad"):
            d = make_doc()
            d["account_risk"]["cumulative_loss_ceiling_usd"] = cap
            self.assertIsNone(run_lane(d)["doc"])

    def test_malformed_or_stale(self):
        for change in (dict(lane_shares={}), dict(lane_shares={LANE: "1.1"}),
                       dict(authorized_ceiling_usd="105"), dict(headroom_usd="99"),
                       dict(as_of_utc=va.iso(NOW - dt.timedelta(minutes=1)))):
            d = make_doc()
            r = d["account_risk"]
            r[va.BLOCK_KEY] = va.seal(dict(r[va.BLOCK_KEY], **change))
            self.assertIsNone(run_lane(d)["doc"])

    def test_seal_and_sequence(self):
        d = make_doc()
        self.assertIsNone(run_lane(d, last_sequence=8)["doc"])
        d["account_risk"][va.BLOCK_KEY]["sequence"] = 8
        self.assertIsNone(run_lane(d)["doc"])

    def test_daily_halt_and_readability(self):
        for change in (dict(utc_day_realized_usd="-4"), dict(readable=False)):
            d = make_doc()
            d["account_risk"].update(change)
            self.assertFalse(ar.evaluate(run_lane(d)["doc"], now=NOW)["ok"])

    def test_drawdown_still_enforced(self):
        d = make_doc()
        d["account_risk"]["portfolio_drawdown"] = dict(
            state="ON", drawdown_usd="30", max_drawdown_usd="30")
        v = ar.evaluate(run_lane(d)["doc"], now=NOW, own_at_risk="0",
                        own_added_since="0", own_resting="0")
        self.assertFalse(v["ok"])
        self.assertEqual(v["reason"], "ACCOUNT_DRAWDOWN_LIMIT")

    def test_no_share_or_publication(self):
        for shares in (None, {"other": "1"}, {LANE: "0.8", "other": "0.3"}):
            d = make_doc()
            r = d["account_risk"]
            r[va.BLOCK_KEY] = va.seal(dict(r[va.BLOCK_KEY], lane_shares=shares))
            self.assertIsNone(run_lane(d)["doc"])
        self.assertIsNone(run_lane({})["doc"])
