"""The account ledger's event journal and the canonical risk snapshot.

Everything here is offline: venue rows shaped as the production feed sends
them (the attestation suite's builders), a real InventoryStore in a temp
dir, the real settlement path, and the journal on a temp directory.

One small account is used throughout. The ledger's cash anchor is 100.00
at 2026-11-16T00:00Z, re-anchored at 00:30Z; the ceiling is 85.
  M1  a pair (UP 2 @ 0.08, DOWN 2 @ 0.75) the ledger booked WRONGLY at the
      $1 bound: booked -2.00, venue +0.34   -> upward 2.34, pending
  M2  a pair the ledger never saw that lost: venue -0.30 -> reserve
  M3  one leg (UP 2 @ 0.40) the ledger never saw, outcome unknown
                                             -> worst case -0.80, reserve
"""
from __future__ import annotations

import collections
import copy
import datetime as dt
import inspect
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_account_journal as AJ
from src import l5_account_snapshot as SNAP
from src import l5_live_execution as LX
from src import l5_pmus_live_runner as R
from src import l5_venue_cost_attestation as VCA

from tests.test_l5_venue_cost_attestation import Feed, fill, retire

M1 = "cpc-btc-updown-5m-2026-11-16-0335z"
M2 = "cpc-btc-updown-5m-2026-11-16-0340z"
M3 = "cpc-btc-updown-5m-2026-11-16-0345z"
M4 = "cpc-btc-updown-5m-2026-11-16-0350z"
NOW = dt.datetime(2026, 11, 16, 12, 0, tzinfo=dt.timezone.utc)
T_RET = "2026-11-16T03:41:00+00:00"
DAY = "2026-11-16"


def pair(market, up, dn, tag, t="2026-11-16T03:36:00Z"):
    return [fill(market, "DOWN", "2", dn, "T-D" + tag, "V-D" + tag, t=t),
            fill(market, "UP", "2", up, "T-U" + tag, "V-U" + tag, t=t)]


def cash(kind, amount, tid, t="2026-11-16T05:00:00Z", **more):
    return {"type": "ACTIVITY_TYPE_" + kind, "accountBalanceChange": dict(
        {"transactionId": tid, "amount": {"value": amount,
                                          "currency": "USD"},
         "status": "COMPLETED", "time": t}, **more)}


def resolution(market, t, realized="0"):
    return {"type": "ACTIVITY_TYPE_POSITION_RESOLUTION",
            "positionResolution": {
                "marketSlug": market, "time": t,
                "afterPosition": {"realized": {"value": realized,
                                               "currency": "USD"}}}}


def earning(market, status, reward, day="2026-11-16"):
    return {"marketSlug": market, "programType": "liquidityProgram",
            "date": day, "status": status, "reward": reward}


def base_rows():
    return (pair(M1, "0.08", "0.75", "1") + pair(M2, "0.60", "0.55", "2")
            + [fill(M3, "UP", "2", "0.40", "T-U3", "V-U3",
                    t="2026-11-16T03:46:00Z")])


@pytest.fixture()
def store(tmp_path):
    s = LX.InventoryStore(str(tmp_path / "inv.json"))
    s.state["realized_attributed"] = "0"
    s.state["realized_unattributed"] = "0"
    s.state["realized_today"] = "0"
    s.state["accounting_rebase_log"] = [{"t": "2026-11-16T00:30:00+00:00",
                                         "attributed": "0",
                                         "unattributed": "0"}]
    s.state["cash_anchor"] = {"at_read_utc": "2026-11-16T00:00:00Z",
                              "at_read_balance": "100"}
    retire(s, M1, up="2", yes="0", t=T_RET)        # booked -2.00 at the bound
    return s


def journal(tmp_path, rows=None, name="j", complete=True):
    j = AJ.Journal(str(tmp_path / name))
    j.ingest(base_rows() if rows is None else rows, now=NOW)
    if complete:
        j.note_pass(complete=True, started_at=NOW, ended="eof", pages=1)
    return j


#: closing cash that closes the identity for the base account with M3 taken
#: at its worst: 100 + 0.34 - 0.30 - 0.80
CLOSING = "99.24"


def snap(store, j, **over):
    kw = dict(now=NOW, sequence=1, state=store.state, journal=j,
              lifetime_booked=store.realized_today(), utc_day=DAY,
              utc_day_realized="-2.00", ceiling="85", daily_halt="50",
              portfolio_drawdown={"state": "OFF"},
              equity_baseline={"state": "OFF"},
              closing_cash=CLOSING, cash_age_s=5.0, order_holds="0",
              venue_positions={}, ledger_unresolved=0,
              journal_age_s=10.0, full_pass_age_s=10.0)
    kw.update(over)
    return AJ.build_snapshot(**kw)


def figures(s):
    """Everything a lane can act on, without the journal's bookkeeping."""
    return {k: s[k] for k in ("trading", "incentives", "external_cash_flows",
                              "net_pnl_usd", "reserve", "conservative",
                              "headroom", "reconciliation", "ownership")}


def verdict(s, **kw):
    return SNAP.evaluate({"account_risk": {SNAP.BLOCK_KEY: s}},
                         now=kw.pop("now", NOW), **kw)


# ------------------------------------------------------------ the base case

class TestTheCanonicalFigure:

    def test_realized_reserve_and_headroom(self, store, tmp_path):
        s = snap(store, journal(tmp_path))
        assert D(s["trading"]["ledger_booked_lifetime_usd"]) == D("-2")
        assert D(s["trading"]["realized_trading_pnl_usd"]) == D("-2")
        assert D(s["reserve"]["unresolved_usd"]) == D("-1.10")
        assert s["reserve"]["by_reason"]["UNBOOKED"]["usd"] == "-0.30"
        assert D(s["reserve"]["by_reason"]["SETTLEMENT_UNKNOWN_WORST_CASE"]
                 ["usd"]) == D("-0.80")
        assert D(s["conservative"]["lifetime_usd"]) == D("-3.10")
        assert D(s["headroom"]["lifetime_usd"]) == D("81.90")
        assert D(s["headroom"]["daily_usd"]) == D("46.90")
        assert s["headroom"]["new_exposure_usd"] == s["headroom"]["daily_usd"]

    def test_an_upward_difference_is_pending_and_adds_nothing(
            self, store, tmp_path):
        s = snap(store, journal(tmp_path))
        assert D(s["reserve"]["upward_pending_not_credited_usd"]) == D("2.34")
        # the ledger's -2.00 stands: nothing of the +2.34 is in any figure
        assert D(s["conservative"]["lifetime_usd"]) \
            == D("-2.00") + D("-1.10")

    def test_it_is_sealed_versioned_and_accepted(self, store, tmp_path):
        s = snap(store, journal(tmp_path))
        assert s["schema"] == SNAP.SCHEMA
        assert s[SNAP.HASH_KEY] == SNAP.content_hash(s)
        assert s["reconciliation"]["status"] == SNAP.RESERVED
        assert s["reconciliation"]["cash"]["closes"] is True
        v = verdict(s)
        assert v["ok"] is True
        assert v["headroom_usd"] == s["headroom"]["new_exposure_usd"]

    def test_the_anchor_is_read_and_never_moved(self, store, tmp_path):
        before = copy.deepcopy(store.state)
        s = snap(store, journal(tmp_path))
        assert s["anchor"]["rebased_at_utc"] == "2026-11-16T00:30:00+00:00"
        assert s["anchor"]["cash_read_utc"] == "2026-11-16T00:00:00Z"
        assert store.state == before                # nothing was written

    def test_a_market_settled_before_the_anchor_is_not_reopened(
            self, store, tmp_path):
        old = "cpc-btc-updown-5m-2026-11-15-2300z"
        rows = base_rows() + pair(old, "0.90", "0.90", "o",
                                  t="2026-11-15T23:01:00Z")
        s = snap(store, journal(tmp_path, rows))
        assert D(s["reserve"]["unresolved_usd"]) == D("-1.10")
        assert s["reconciliation"]["cash"]["markets"] == 3


# ------------------------------------- duplicate / reordered / replayed rows

class TestIdempotence:

    def test_replaying_the_same_rows_changes_nothing(self, store, tmp_path):
        j = journal(tmp_path)
        head, n = j.head, len(j.events)
        once = figures(snap(store, j))
        for _ in range(3):
            got = j.ingest(base_rows(), now=NOW)
            assert got == {"appended": 0, "duplicates": 5, "revisions": 0}
        assert (j.head, len(j.events)) == (head, n)
        assert figures(snap(store, j)) == once

    def test_duplicates_inside_one_page(self, store, tmp_path):
        j = journal(tmp_path, base_rows() + base_rows())
        assert len(j.events) == 5
        assert figures(snap(store, j)) == figures(
            snap(store, journal(tmp_path, name="k")))

    def test_any_order_gives_the_same_figures(self, store, tmp_path):
        a = figures(snap(store, journal(tmp_path, name="a")))
        b = figures(snap(store, journal(
            tmp_path, list(reversed(base_rows())), name="b")))
        assert a == b

    def test_a_row_whose_content_changed_is_a_revision_not_a_second_fill(
            self, store, tmp_path):
        j = journal(tmp_path)
        changed = copy.deepcopy(base_rows()[0])
        changed["trade"]["updateTime"] = "2026-11-16T09:00:00Z"
        got = j.ingest([changed], now=NOW)
        assert got == {"appended": 0, "duplicates": 0, "revisions": 1}
        assert len(j.events) == 6 and len(j.by_key) == 5
        assert j.events[-1]["revises_seq"] == 0
        assert figures(snap(store, j))["reserve"] == figures(
            snap(store, journal(tmp_path, name="k")))["reserve"]

    def test_a_row_without_a_venue_id_gets_a_flagged_deterministic_key(self):
        row = {"type": "ACTIVITY_TYPE_TRANSFER", "accountBalanceChange": {
            "amount": "5", "time": "2026-11-16T05:00:00Z"}}
        a, b = AJ.classify(row), AJ.classify(copy.deepcopy(row))
        assert a["key"] == b["key"] and a["key_derived"] is True
        assert AJ.classify(cash("TRANSFER", "5", "tx-1"))["key_derived"] \
            is False


# ------------------------------------------------------------------ restarts

class TestRestarts:

    def test_reopening_reads_back_the_same_journal(self, store, tmp_path):
        j = journal(tmp_path)
        again = AJ.Journal(j.dir)
        assert again.head == j.head and len(again.events) == 5
        assert again.cursor["full_pass_utc"] == j.cursor["full_pass_utc"]
        assert again.cursor["boots"] == j.cursor["boots"] + 1
        assert figures(snap(store, again)) == figures(snap(store, j))

    def test_a_restart_in_the_middle_of_a_pass(self, store, tmp_path):
        rows = base_rows()
        pages = [rows[:2], rows[2:4], rows[4:]]

        class Dies(Feed):
            def _get(self, path):
                if "cursor=2" in path:
                    raise RuntimeError("process killed")
                return super()._get(path)
        d = str(tmp_path / "j")
        ing, j = AJ.Ingest(), AJ.Journal(d)
        ing.wall = lambda: NOW
        out = ing.step(j, Dies(pages), 1000.0)
        assert "walking" in out
        out = ing.step(j, Dies(pages), 1010.0)
        assert "walk_failed" in out
        assert len(j.events) == 4                  # two pages were kept
        assert not j.cursor.get("full_pass_utc")   # and no completeness claimed
        # ---- the process restarts: nothing in memory survives
        ing2, j2 = AJ.Ingest(), AJ.Journal(d)
        ing2.wall = lambda: NOW
        assert len(j2.events) == 4
        s = snap(store, j2)
        assert s["reconciliation"]["status"] == SNAP.UNRECONCILED
        assert "JOURNAL_NO_COMPLETE_PASS" in s["reconciliation"]["reasons"]
        t, out = 2000.0, {}
        while "pass" not in out:
            t += 10
            out = ing2.step(j2, Feed(pages), t)
        assert out["pass"]["complete"] is True and out["pass"]["new"] == 1
        assert len(j2.events) == 5
        assert figures(snap(store, j2)) == figures(
            snap(store, journal(tmp_path, name="k")))

    def test_a_torn_last_line_is_dropped_and_read_again(self, store,
                                                        tmp_path):
        j = journal(tmp_path)
        path = os.path.join(j.dir, AJ.EVENTS_FILE)
        text = open(path).read().rstrip("\n")
        cut = text[: text.rindex("\n") + 40]        # half of the last append
        open(path, "w").write(cut)
        j2 = AJ.Journal(j.dir)
        assert j2.corrupt is None and j2.torn_tail is True
        assert len(j2.events) == 4
        assert j2.ingest(base_rows(), now=NOW)["appended"] == 1
        assert figures(snap(store, j2)) == figures(snap(store, j))
        assert AJ.Journal(j.dir).corrupt is None

    def test_damage_anywhere_else_fails_closed(self, store, tmp_path):
        j = journal(tmp_path)
        path = os.path.join(j.dir, AJ.EVENTS_FILE)
        lines = open(path).read().split("\n")
        lines[1] = lines[1].replace('"TRADE"', '"TRADX"', 1)
        open(path, "w").write("\n".join(lines))
        j2 = AJ.Journal(j.dir)
        assert j2.corrupt is not None
        with pytest.raises(AJ.JournalCorrupt):
            j2.ingest(base_rows())
        s = snap(store, j2)
        assert "JOURNAL_CORRUPT" in s["reconciliation"]["reasons"]
        assert verdict(s)["ok"] is False

    def test_a_lost_cursor_loses_no_row_and_claims_nothing(self, store,
                                                           tmp_path):
        j = journal(tmp_path)
        os.remove(os.path.join(j.dir, AJ.CURSOR_FILE))
        j2 = AJ.Journal(j.dir)
        assert len(j2.events) == 5 and not j2.cursor.get("full_pass_utc")

    def test_sequence_never_goes_backwards_across_a_restart(self, tmp_path):
        a = AJ.Publisher(str(tmp_path / "j"))
        s1 = [a.sequence() for _ in range(3)]
        b = AJ.Publisher(str(tmp_path / "j"))
        assert b.sequence() > s1[-1]


# ------------------------------------------------- the paced, GET-only read

class TestIngest:

    def run(self, ing, j, feed, t=1000.0, want="pass"):
        out = {}
        for _ in range(200):
            t += VCA.STEP_INTERVAL_S + 1
            out = ing.step(j, feed, t)
            if want in out or "walk_failed" in out:
                break
        return out, t

    def test_only_gets_and_only_the_two_routes(self, tmp_path):
        class Both(Feed):
            def _get(self, path):
                if path.startswith(AJ.EARNINGS_PATH):
                    self.reads.append(path)
                    return {"earnings": [earning(M1, "PAID", "0.40")]}
                return super()._get(path)
        feed = Both([base_rows()])
        j, ing = AJ.Journal(str(tmp_path / "j")), AJ.Ingest()
        out, _ = self.run(ing, j, feed)
        assert out["pass"]["complete"] is True
        assert out["pass"]["earnings"]["appended"] == 1
        assert all(p.startswith(("/v1/portfolio/activities",
                                 AJ.EARNINGS_PATH)) for p in feed.reads)
        src = inspect.getsource(AJ)
        for word in ("place_order", "cancel", ".post(", "_post", "submit"):
            assert word not in src, word

    def test_a_short_pass_stops_on_overlap_and_a_new_row_is_incorporated(
            self, store, tmp_path, monkeypatch):
        old = [[r] for r in base_rows()]
        j, ing = AJ.Journal(str(tmp_path / "j")), AJ.Ingest()
        ing.wall = lambda: NOW
        out, t = self.run(ing, j, Feed(old))
        assert out["pass"]["complete"] is True
        new = fill(M4, "UP", "1", "0.50", "T-NEW", "V-NEW",
                   t="2026-11-16T09:00:00Z")
        feed = Feed([[new]] + old)
        out, t = self.run(ing, j, feed, t + AJ.INCREMENTAL_REFRESH_S)
        assert out["pass"] == {"complete": False, "ended": "overlap_reached",
                               "pages": 1 + AJ.OVERLAP_PAGES, "new": 1,
                               "earnings": None, "events": 6}
        assert len(feed.reads) == 1 + AJ.OVERLAP_PAGES   # not the whole feed
        assert j.cursor["full_pass_utc"] is not None

    def test_a_feed_the_venue_did_not_end_is_not_a_complete_pass(
            self, tmp_path):
        j, ing = AJ.Journal(str(tmp_path / "j")), AJ.Ingest()
        out, _ = self.run(ing, j, Feed([base_rows()], eof=False))
        assert "walk_failed" in out
        assert not j.cursor.get("full_pass_utc")
        assert len(j.events) == 5                  # the rows are still kept


# -------------------------------------------------------------- manual trades

class TestManualTradesAndOwnership:

    def manual(self, rows):
        out = copy.deepcopy(rows)
        for r in out:
            r["trade"]["passiveExecution"]["order"][
                "manualOrderIndicator"] = AJ.MANUAL
        return out

    def test_a_manual_trade_is_in_the_account_totals_like_any_other(
            self, store, tmp_path):
        auto = snap(store, journal(tmp_path, name="a"))
        rows = pair(M1, "0.08", "0.75", "1") + self.manual(
            pair(M2, "0.60", "0.55", "2")) + base_rows()[4:]
        man = snap(store, journal(tmp_path, rows, name="m"))
        for k in ("trading", "reserve", "conservative", "headroom"):
            assert man[k] == auto[k], k
        own = man["ownership"]["by_owner"]
        assert own["MANUAL"]["markets"] == 1
        assert own["MANUAL"]["venue_pnl_usd"] == "-0.30"
        assert "UNKNOWN" in own

    def test_attribution_never_changes_a_total(self, store, tmp_path):
        j = journal(tmp_path)
        before = snap(store, j)
        j.append_correction({
            "id": "attr-1", "kind": AJ.CLASSIFY, "market": M2,
            "owner": "OWNER_MANUAL", "who": "owner", "why": "attested",
            "when_utc": "2026-11-17T00:00:00Z", "evidence": ["issue #251"]})
        after = snap(store, j)
        assert after["ownership"]["by_owner"]["OWNER_MANUAL"]["markets"] == 1
        for k in ("trading", "reserve", "conservative", "headroom"):
            assert after[k] == before[k], k


# ----------------------------------------------- rewards, rebates and fees

class TestIncentivesAndFees:

    def test_a_reward_transfer_does_not_touch_the_trading_loss(
            self, store, tmp_path):
        plain = snap(store, journal(tmp_path, name="a"))
        j = journal(tmp_path, base_rows() + [
            cash("TRANSFER", "3.10", "tx-rw"),
            cash("REFERRAL_BONUS", "20", "tx-bonus"),
            cash("ACCOUNT_DEPOSIT", "100", "tx-dep")], name="b")
        j.ingest([earning(M1, "PAID", "3.10"), earning(M2, "SKIPPED", "9")],
                 source="earnings", now=NOW)
        s = snap(store, j, closing_cash=str(D(CLOSING) + D("123.10")))
        for k in ("trading", "reserve", "conservative"):
            assert s[k] == plain[k], k
        assert s["headroom"]["lifetime_usd"] == plain["headroom"][
            "lifetime_usd"]
        assert s["incentives"]["rewards_confirmed_usd"] == "3.10"
        assert s["incentives"]["rewards_not_credited_usd"] == "9"
        # the referral bonus is promotional: not a strategy incentive
        assert D(s["incentives"]["confirmed_usd"]) == D("3.10")
        assert s["promotional_bonus_usd"] == "20"
        assert s["external_cash_flows"]["DEPOSIT"] == {"n": 1, "usd": "100"}
        assert {k: D(v) for k, v in s["cash_flows_by_class"].items()} == {
            AJ.EXTERNAL_CAPITAL: D("100"), AJ.INTERNAL_TRANSFER: D("0"),
            AJ.PROMOTIONAL_BONUS: D("20"), AJ.STRATEGY_INCENTIVE: D("3.10")}
        assert D(s["net_pnl_usd"]) == D("-2.00") + D("3.10")
        sp = s["strategy_pnl"]
        assert D(sp["confirmed_realized_net_strategy_pnl_usd"]) == D("1.10")
        assert D(sp["trading_only_excluding_per_fill_rebates_usd"]) + D(
            sp["per_fill_rebates_since_anchor_usd"]) + D(
            sp["confirmed_incentives_usd"]) == D("1.10")
        assert s["reconciliation"]["cash"]["closes"] is True
        assert verdict(s)["ok"] is True

    def test_a_reward_is_counted_once_whichever_source_serves_it_again(
            self, store, tmp_path):
        j = journal(tmp_path, base_rows() + [cash("TRANSFER", "3.10", "tx")])
        e = earning(M1, "PAID", "3.10")
        for _ in range(3):
            j.ingest([e], source="earnings", now=NOW)
            j.ingest([cash("TRANSFER", "3.10", "tx")], now=NOW)
        s = snap(store, j, closing_cash=str(D(CLOSING) + D("3.10")))
        assert s["incentives"]["rewards_confirmed_usd"] == "3.10"
        assert s["external_cash_flows"]["TRANSFER"] == {"n": 1, "usd": "3.10"}

    def test_an_earning_that_turns_paid_is_one_row_not_two(self, tmp_path):
        j = AJ.Journal(str(tmp_path / "j"))
        j.ingest([earning(M1, "PENDING", "0.40")], source="earnings")
        got = j.ingest([earning(M1, "PAID", "0.40")], source="earnings")
        assert got["revisions"] == 1 and len(j.by_key) == 1
        assert AJ.cash_flows(j.current())["rewards_paid_usd"] == D("0.40")

    def test_a_paid_reward_with_no_cash_behind_it_is_not_confirmed(
            self, store, tmp_path):
        j = journal(tmp_path)
        j.ingest([earning(M1, "PAID", "5")], source="earnings", now=NOW)
        s = snap(store, j)
        assert s["incentives"]["rewards_confirmed_usd"] == "0"
        assert any(a.startswith("REWARD_TRANSFER_ATTRIBUTION_OPEN")
                   for a in s["reconciliation"]["alerts"])

    def test_a_fee_is_inside_the_result_once(self, store, tmp_path):
        rows = pair(M1, "0.08", "0.75", "1") + [
            fill(M2, "UP", "2", "0.60", "T-U2", "V-U2", fee="0.02",
                 t="2026-11-16T03:36:00Z"),
            fill(M2, "DOWN", "2", "0.55", "T-D2", "V-D2", fee="-0.01",
                 t="2026-11-16T03:36:00Z")]
        j = journal(tmp_path, rows)
        j.ingest(rows, now=NOW)                    # served twice
        # a rebate paid as its own row is an incentive, not a second fee
        j.ingest([cash("TAKER_FEE_REBATE", "0.02", "tx-rb")], now=NOW)
        s = snap(store, j, closing_cash="100.07")  # 100 + .34 - .31 + .02
        assert s["reserve"]["by_reason"]["UNBOOKED"]["usd"] == "-0.31"
        assert s["trading"]["fees_usd"] == "0.02"
        assert s["trading"]["per_fill_rebates_usd"] == "0.01"
        assert s["incentives"]["confirmed_usd"] == "0.02"
        assert s["reconciliation"]["cash"]["closes"] is True

    def test_a_failed_or_pending_cash_row_moves_no_money(self, store,
                                                         tmp_path):
        j = journal(tmp_path, base_rows() + [
            cash("ACCOUNT_DEPOSIT", "50", "tx-f", status="FAILED"),
            cash("ACCOUNT_WITHDRAWAL", "50", "tx-p", status="PENDING")])
        s = snap(store, j)
        assert s["external_cash_flows"] == {}
        assert s["reconciliation"]["cash"]["closes"] is True

    def test_a_withdrawal_is_negative_whatever_sign_the_venue_uses(self):
        for amt in ("25", "-25"):
            e = AJ.classify(cash("ACCOUNT_WITHDRAWAL", amt, "w"))
            assert e["cash_usd"] == "-25" and e["category"] == AJ.WITHDRAWAL


# ---------------------------------------- the equity baseline and transfers

class TestEquityIsNotTrippedByATransfer:

    def block(self, now_usd, **over):
        b = {"state": "ON", "baseline_id": "baseline-x",
             "baseline_at_utc": "2026-11-16T04:00:00+00:00",
             "baseline_equity_usd": "99.24", "max_drawdown_usd": "0.60",
             "equity_now_usd": now_usd, "net_transfers_usd": None,
             "transfers": {"net_usd": None,
                           "why": "MONEY_MOVED_SINCE_BASELINE"},
             "refusal": "EQUITY_TRANSFERS_NOT_ESTABLISHED"}
        b.update(over)
        return b

    def test_a_reward_transfer_no_longer_refuses(self, store, tmp_path):
        j = journal(tmp_path, base_rows() + [
            cash("TRANSFER", "3.10", "tx", t="2026-11-16T05:00:00Z")])
        s = snap(store, j, equity_net_of_flows=True, closing_cash="102.34",
                 equity_baseline=self.block("102.34"))
        assert s["reconciliation"]["status"] == SNAP.RESERVED
        assert s["reconciliation"][
            "equity_baseline_measured_net_of_cash_flows"] is True
        assert D(s["headroom"]["equity_baseline_usd"]) == D("0.60")
        assert verdict(s)["ok"] is True

    def test_a_trading_loss_behind_the_transfer_still_counts(self, store,
                                                             tmp_path):
        j = journal(tmp_path, base_rows() + [cash("TRANSFER", "3.10", "tx")])
        # equity rose 2.60: 3.10 came in, so trading lost 0.50
        s = snap(store, j, equity_net_of_flows=True, closing_cash="101.84",
                 equity_baseline=self.block("101.84"))
        assert D(s["headroom"]["equity_baseline_usd"]) == D("0.10")
        s = snap(store, j, equity_net_of_flows=True, closing_cash="101.74",
                 equity_baseline=self.block("101.74"))
        assert D(s["headroom"]["equity_baseline_usd"]) == D("0.00")
        assert verdict(s)["reason"].startswith("ACCOUNT_SNAPSHOT:NO_HEADROOM")

    def test_a_transfer_of_unverified_direction_can_only_remove_room(
            self, store, tmp_path):
        j = journal(tmp_path, base_rows() + [cash("TRANSFER", "-3.10", "tx")])
        s = snap(store, j, equity_net_of_flows=True, closing_cash="96.14",
                 equity_baseline=self.block("99.24"))
        # read as an inflow of 3.10: the period is taken as 3.10 worse
        assert D(s["headroom"]["equity_baseline_usd"]) == D("-2.50")

    def test_a_row_the_journal_cannot_classify_still_refuses(self, store,
                                                             tmp_path):
        j = journal(tmp_path, base_rows() + [
            {"type": "ACTIVITY_TYPE_SOMETHING_NEW",
             "accountBalanceChange": {"transactionId": "z", "amount": "4",
                                      "time": "2026-11-16T05:00:00Z"}}])
        s = snap(store, j, equity_net_of_flows=True, equity_baseline=self.block("99.24"))
        assert s["reconciliation"]["status"] == SNAP.UNRECONCILED
        assert verdict(s)["ok"] is False

    def test_any_other_refusal_of_the_baseline_stands(self, store, tmp_path):
        s = snap(store, journal(tmp_path), equity_net_of_flows=True, equity_baseline=self.block(
            "99.24", refusal="EQUITY_DRAWDOWN_LIMIT:1>=0.60"))
        assert s["headroom"]["new_exposure_usd"] is None
        assert verdict(s)["ok"] is False

    def test_off_the_existing_refusal_stands_and_both_figures_are_shown(
            self, store, tmp_path):
        """DEFAULT. What the equity baseline is judged on does not change
        until the owner turns the proposal on; the snapshot states the
        before and the after."""
        j = journal(tmp_path, base_rows() + [
            cash("TRANSFER", "3.10", "tx", t="2026-11-16T05:00:00Z")])
        s = snap(store, j, closing_cash="102.34",
                 equity_baseline=self.block("102.34"))
        assert s["reconciliation"]["status"] == SNAP.UNRECONCILED
        assert verdict(s)["ok"] is False
        p = s["proposals"]["equity_baseline_net_of_cash_flows"]
        assert p["applied"] is False
        assert p["before"]["room_usd"] is None and p["before"]["refusal"]
        assert D(p["after"]["room_usd"]) == D("0.60")
        assert p["after"]["refusal"] is None


# ------------------------------------------------- disjoint lane budgets

class TestLaneBudgets:
    SH = "BTC5M=0.4,pmus-sports-two-sided=0.5"

    def test_nothing_is_published_until_shares_are_configured(
            self, store, tmp_path):
        s = snap(store, journal(tmp_path))
        assert SNAP.BUDGETS_KEY not in s
        assert verdict(s)["ok"] and "lane_budget_usd" not in verdict(s)
        assert verdict(s, lane="BTC5M")["reason"] == \
            "ACCOUNT_SNAPSHOT:LANE_BUDGET_NOT_PUBLISHED"

    def test_budgets_are_shares_of_the_headroom_and_never_sum_past_it(
            self, store, tmp_path):
        s = snap(store, journal(tmp_path), lane_shares=self.SH)
        h = D(s["headroom"]["new_exposure_usd"])
        b = {k: D(v) for k, v in s[SNAP.BUDGETS_KEY]["budgets_usd"].items()}
        assert sum(b.values()) <= h and all(v >= 0 for v in b.values())
        assert b["BTC5M"] <= h * D("0.4")
        a_, b_ = (verdict(s, lane=k) for k in sorted(b))
        assert a_["ok"] and b_["ok"]
        #: the account figure is the same string for both lanes
        assert a_["headroom_usd"] == b_["headroom_usd"] == \
            s["headroom"]["new_exposure_usd"]
        assert D(a_["lane_budget_usd"]) + D(b_["lane_budget_usd"]) <= h

    def test_a_lane_is_held_to_its_budget_not_to_the_account_headroom(
            self, store, tmp_path):
        s = snap(store, journal(tmp_path), lane_shares=self.SH)
        v = verdict(s, lane="BTC5M")
        room = D(v["lane_budget_usd"])
        assert room < D(v["headroom_usd"])
        assert SNAP.permits(SNAP.NEW_EXPOSURE, v, worst_case_loss_usd=room)
        assert not SNAP.permits(SNAP.NEW_EXPOSURE, v,
                                worst_case_loss_usd=room + D("0.0001"))

    def test_both_lanes_committing_everything_stay_inside_the_account(
            self, store, tmp_path):
        s = snap(store, journal(tmp_path), lane_shares="a=0.5,b=0.5")
        h = D(s["headroom"]["new_exposure_usd"])
        took = D(0)
        for lane in ("a", "b"):
            v = verdict(s, lane=lane)
            want = h                       # each tries to take all of it
            if not SNAP.permits(SNAP.NEW_EXPOSURE, v,
                                worst_case_loss_usd=want):
                want = D(v["lane_budget_usd"])
                assert SNAP.permits(SNAP.NEW_EXPOSURE, v,
                                    worst_case_loss_usd=want)
            took += want
        assert took <= h

    @pytest.mark.parametrize("raw", ["a=0.6,b=0.5", "a=-0.1", "a", "a=x",
                                     "a=0.2,a=0.2"])
    def test_shares_that_cannot_be_disjoint_give_no_budget(
            self, store, tmp_path, raw):
        s = snap(store, journal(tmp_path), lane_shares=raw)
        assert "error" in s[SNAP.BUDGETS_KEY]
        assert verdict(s)["ok"] is True          # the account figure stands
        assert verdict(s, lane="a")["ok"] is False

    def test_a_lane_the_publisher_did_not_name_is_refused(self, store,
                                                          tmp_path):
        s = snap(store, journal(tmp_path), lane_shares="a=0.5")
        assert verdict(s, lane="b")["reason"] == \
            "ACCOUNT_SNAPSHOT:LANE_BUDGET_NOT_FOR_THIS_LANE"

    @pytest.mark.parametrize("edit, why", [
        (lambda b: b["budgets_usd"].update(a="999"), "OVER_ITS_SHARE"),
        (lambda b: b["shares"].update(a="0.7", b="0.7"), "SHARES_OVER_ONE"),
    ])
    def test_a_resealed_block_that_overcommits_is_refused(
            self, store, tmp_path, edit, why):
        s = dict(snap(store, journal(tmp_path), lane_shares="a=0.5,b=0.5"))
        blk = {k: dict(v) if isinstance(v, dict) else v
               for k, v in s[SNAP.BUDGETS_KEY].items()}
        edit(blk)
        s = SNAP.seal(dict(s, **{SNAP.BUDGETS_KEY: blk}))
        assert verdict(s, lane="a")["reason"] == \
            "ACCOUNT_SNAPSHOT:LANE_BUDGET_INCONSISTENT:%s" % why

    def test_the_drawdown_room_bounds_every_lanes_budget(self, store,
                                                         tmp_path):
        """The BTC5m drawdown gate: the budget is a share of the LEAST
        headroom, so a nearly spent drawdown limit binds both lanes."""
        s = snap(store, journal(tmp_path), lane_shares=self.SH,
                 portfolio_drawdown={"state": "ON", "drawdown_usd": "24",
                                     "max_drawdown_usd": "25",
                                     "room_usd": "1"})
        assert s["headroom"]["new_exposure_usd"] == "1"
        v = verdict(s, lane="BTC5M")
        assert v["binding"] == "drawdown_usd"
        assert D(v["lane_budget_usd"]) == D("0.4")
        s = snap(store, journal(tmp_path), lane_shares=self.SH,
                 portfolio_drawdown={"state": "ON", "drawdown_usd": "25",
                                     "max_drawdown_usd": "25",
                                     "room_usd": "0"})
        assert verdict(s, lane="BTC5M")["reason"] == \
            "ACCOUNT_SNAPSHOT:NO_HEADROOM:DRAWDOWN"


# ------------------------------------------- the venue balance as measure

class TestBalanceBased:
    ROWS = [("ACCOUNT_DEPOSIT", "100", "d0", "2026-10-15T22:41:47Z"),
            ("REFERRAL_BONUS", "10", "b0", "2026-10-15T22:42:02Z"),
            ("TRANSFER", "10", "t0", "2026-09-06T18:06:46Z"),
            ("TRANSFER", "8.66", "t1", "2026-11-19T15:37:29Z"),
            ("TRANSFER", "9.40", "t2", "2026-11-17T18:41:54Z"),
            ("REFERRAL_BONUS", "10", "b1", "2026-11-25T02:19:04Z"),
            ("TAKER_FEE_REBATE", "1.31", "r1", "2026-11-26T14:18:29Z")]

    def run(self, store, tmp_path, **over):
        """The audit of 2026-12-07 in miniature: anchor 338.3456, cash
        293.4641, flat, 18.06 of transfers, 10 of bonus and a 1.31 rebate
        after the anchor; deposits only before it."""
        store.state["cash_anchor"] = {
            "at_read_utc": "2026-11-16T00:11:52Z",
            "at_read_balance": "338.3456"}
        j = journal(tmp_path, [cash(k, a_, i, t=t)
                               for k, a_, i, t in self.ROWS])
        kw = dict(closing_cash="293.4641", order_holds="0")
        kw.update(over)
        return snap(store, j, **kw)

    def test_the_figures_of_the_audit(self, store, tmp_path):
        b = self.run(store, tmp_path)["balance_based"]
        assert b["evaluated"] is True and b["authorizes_nothing"] is True
        assert D(b["equity_change_usd"]) == D("-44.8815")
        assert {k: D(v) for k, v in
                b["flows_since_anchor_by_class"].items()} == {
            AJ.INTERNAL_TRANSFER: D("18.06"), AJ.PROMOTIONAL_BONUS: D("10"),
            AJ.STRATEGY_INCENTIVE: D("1.31")}
        assert {k: D(v) for k, v in b["loss_since_anchor"].items()} == {
            "A_net_of_external_capital_usd": D("-44.8815"),
            "B_also_net_of_promotional_bonus_usd": D("-54.8815"),
            "C_also_net_of_transfers_usd": D("-72.9415"),
            "D_trading_only_also_net_of_incentive_rows_usd": D("-74.2515")}
        assert D(b["beside_the_gates"]["headroom_on_trading_only_usd"]) \
            == D("10.7485")

    def test_it_changes_no_gate(self, store, tmp_path):
        s = self.run(store, tmp_path)
        b = s["balance_based"]["beside_the_gates"]
        assert b["conservative_usd"] == s["conservative"]["lifetime_usd"]
        assert b["headroom_on_conservative_usd"] == \
            s["headroom"]["lifetime_usd"]
        assert b["ceiling_usd"] == "85"
        #: the lane-facing headroom is the conservative one, as before
        v = verdict(s)
        assert v.get("lifetime_headroom_usd", s["headroom"][
            "lifetime_usd"]) == s["headroom"]["lifetime_usd"]
        assert "balance" not in json.dumps(v)

    def test_a_deposit_after_the_anchor_is_not_a_gain(self, store, tmp_path):
        self.ROWS = self.ROWS + [("ACCOUNT_DEPOSIT", "50", "d9",
                                  "2026-12-01T00:00:00Z")]
        b = self.run(store, tmp_path, closing_cash="343.4641")[
            "balance_based"]
        assert D(b["loss_since_anchor"][
            "A_net_of_external_capital_usd"]) == D("-44.8815")

    @pytest.mark.parametrize("over, why", [
        (dict(venue_positions={"m": {"UP": "1"}}),
         "OPEN_POSITIONS_NOT_VALUED"),
        (dict(closing_cash=None), "CLOSING_CASH_UNAVAILABLE"),
    ])
    def test_it_states_no_figure_it_cannot_measure(self, store, tmp_path,
                                                   over, why):
        b = self.run(store, tmp_path, **over)["balance_based"]
        assert b == {"evaluated": False, "authorizes_nothing": True,
                     "why": why}

    def test_an_incomplete_feed_states_no_figure(self, store, tmp_path):
        s = snap(store, journal(tmp_path, complete=False))
        assert s["balance_based"]["why"] == "FEED_NOT_COMPLETE"


# ------------------------------------------------- the correction dry run

class TestCorrectionDiff:

    def test_one_row_per_market_both_directions_and_nothing_is_written(
            self, store, tmp_path):
        j = journal(tmp_path)
        before = (copy.deepcopy(store.state), j.head, j.corrections_head)
        d = AJ.correction_diff(store.state, j, now=NOW)
        assert (store.state, j.head, j.corrections_head) == before
        ms = [r["market"] for r in d["rows"]]
        assert ms == sorted(set(ms)) and d["verified"] is True
        s = snap(store, j)
        down = sum(D(r["difference_usd"]) for r in d["rows"]
                   if r["direction"] == "DOWNWARD")
        up = sum(D(r["difference_usd"]) for r in d["rows"]
                 if r["direction"] == "UPWARD")
        assert D(d["downward_usd"]) == down and D(d["upward_usd"]) == up
        assert D(d["net_usd"]) == down + up
        #: an upward row is pending in the snapshot, and credited nowhere
        assert up == D(s["reserve"]["upward_pending_not_credited_usd"])
        for r in d["rows"]:
            assert r["now"] == ("RESERVED_AGAINST_THE_CEILING"
                                if r["direction"] == "DOWNWARD"
                                else "PENDING_NOT_CREDITED")
            assert D(r["venue_usd"]) - D(r["booked_usd"] or "0") == D(
                r["difference_usd"])

    def test_the_hash_names_this_exact_list(self, store, tmp_path):
        j = journal(tmp_path)
        a_ = AJ.correction_diff(store.state, j, now=NOW)
        b_ = AJ.correction_diff(store.state, j,
                                now=NOW + dt.timedelta(hours=1))
        assert a_["sha256"] == b_["sha256"]
        c_ = AJ.correction_diff(store.state, j, now=NOW,
                                lane_attested={"x-market": "-1.00"})
        assert c_["sha256"] != a_["sha256"]

    def test_a_lane_figure_for_the_same_market_is_never_added_to_it(
            self, store, tmp_path):
        j = journal(tmp_path)
        plain = AJ.correction_diff(store.state, j, now=NOW)
        r0 = next(r for r in plain["rows"] if r["direction"] == "DOWNWARD")
        worse = str(D(r0["venue_usd"]) - D("0.50"))
        d = AJ.correction_diff(store.state, j, now=NOW, lane_attested={
            r0["market"]: worse, "cpc-btc-updown-5m-lane-only": "-0.30",
            "cpc-btc-updown-5m-lane-gain": "0.40"})
        assert d["markets"] == plain["markets"] + 1
        r1 = next(r for r in d["rows"] if r["market"] == r0["market"])
        assert r1["to_book_usd"] == worse            # the worse, not the sum
        assert r1["difference_usd"] == r0["difference_usd"]
        only = next(r for r in d["rows"]
                    if r["market"] == "cpc-btc-updown-5m-lane-only")
        assert only["class"] == "LANE_ATTESTED_ONLY"
        assert only["to_book_usd"] == "-0.30"
        assert not any(r["market"].endswith("lane-gain") for r in d["rows"])

    def test_an_incomplete_feed_is_marked_not_verified(self, store,
                                                       tmp_path):
        d = AJ.correction_diff(store.state,
                               journal(tmp_path, complete=False), now=NOW)
        assert d["verified"] is False and d["feed_complete"] is False


# ---------------------------------------------- missing and unreadable rows

class TestMissingAndUnknownRows:

    def test_cash_the_rows_cannot_explain_is_reserved(self, store, tmp_path):
        j = journal(tmp_path)
        full = snap(store, j)
        s = snap(store, j, closing_cash="97.24")       # 2.00 unexplained
        assert s["reconciliation"]["cash"]["shortfall_usd"] == "2.00"
        assert s["reserve"]["by_reason"]["CASH_SHORTFALL"]["usd"] == "-2.00"
        assert D(s["headroom"]["lifetime_usd"]) \
            == D(full["headroom"]["lifetime_usd"]) - D("2.00")
        assert s["reconciliation"]["status"] == SNAP.RESERVED

    def test_a_missing_trade_row_shows_as_a_shortfall(self, store, tmp_path):
        rows = [r for r in base_rows() if r["trade"]["id"] != "T-U3"]
        s = snap(store, journal(tmp_path, rows))       # M3 never served
        assert s["reconciliation"]["cash"]["shortfall_usd"] == "0.80"
        assert D(s["reserve"]["unresolved_usd"]) == D("-1.10")

    def test_unexplained_extra_cash_is_never_credited(self, store, tmp_path):
        j = journal(tmp_path)
        s = snap(store, j, closing_cash="150")
        assert D(s["reserve"]["unresolved_usd"]) == D("-1.10")
        assert any(a.startswith("CASH_SURPLUS_NOT_CREDITED")
                   for a in s["reconciliation"]["alerts"])

    def test_an_unknown_row_type_is_kept_and_refuses(self, store, tmp_path):
        j = journal(tmp_path, base_rows() + [
            {"type": "ACTIVITY_TYPE_MYSTERY", "mystery": {"x": 1}}])
        assert j.events[-1]["category"] == AJ.UNKNOWN
        s = snap(store, j)
        assert s["reconciliation"]["status"] == SNAP.UNRECONCILED
        assert any(r.startswith("CASH_IDENTITY_NOT_EVALUATED:UNREADABLE")
                   for r in s["reconciliation"]["reasons"])
        assert verdict(s)["ok"] is False

    def test_an_unreadable_fill_on_an_unbooked_market_refuses(self, store,
                                                              tmp_path):
        rows = base_rows()
        bad = copy.deepcopy(rows[2])
        bad["trade"]["passiveExecution"]["order"].pop("outcomeSide")
        bad["trade"]["aggressorExecution"]["order"].pop("outcomeSide")
        rows[2] = bad
        s = snap(store, journal(tmp_path, rows))
        assert s["reserve"]["unquantified_markets"] == 1
        assert s["reconciliation"]["status"] == SNAP.UNRECONCILED

    def test_an_audited_reserve_quantifies_it(self, store, tmp_path):
        rows = base_rows()
        bad = copy.deepcopy(rows[2])
        bad["trade"]["passiveExecution"]["order"].pop("outcomeSide")
        bad["trade"]["aggressorExecution"]["order"].pop("outcomeSide")
        rows[2] = bad
        j = journal(tmp_path, rows)
        j.append_correction({
            "id": "rsv-m2", "kind": AJ.RESERVE_KIND, "market": M2,
            "amount_usd": "-2.30", "who": "ops", "why": "fills unreadable; "
            "whole cost reserved", "when_utc": "2026-11-16T10:00:00Z",
            "evidence": ["venue trade ids T-D2,T-U2"]})
        s = snap(store, j)
        assert s["reserve"]["unquantified_markets"] == 0
        assert D(s["reserve"]["unresolved_usd"]) == D("-3.10")

    def test_no_complete_pass_means_nothing_is_trusted(self, store,
                                                       tmp_path):
        s = snap(store, journal(tmp_path, complete=False),
                 journal_age_s=None, full_pass_age_s=None)
        assert s["reconciliation"]["status"] == SNAP.UNRECONCILED
        assert verdict(s)["ok"] is False

    def test_a_stale_journal_refuses(self, store, tmp_path):
        j = journal(tmp_path)
        s = snap(store, j, journal_age_s=AJ.JOURNAL_MAX_AGE_S + 1)
        assert "JOURNAL_STALE" in s["reconciliation"]["reasons"]
        s = snap(store, j, full_pass_age_s=AJ.FULL_MAX_AGE_S + 1)
        assert "JOURNAL_FULL_PASS_STALE" in s["reconciliation"]["reasons"]

    def test_unresolved_cost_basis_in_the_ledger_refuses(self, store,
                                                         tmp_path):
        s = snap(store, journal(tmp_path), ledger_unresolved=1)
        assert verdict(s)["ok"] is False


# ------------------------------------------- late and partial settlements

class TestSettlements:

    def test_an_open_position_is_exposure_not_a_loss(self, store, tmp_path):
        rows = base_rows() + [fill(M4, "UP", "3", "0.50", "T-U4", "V-U4",
                                   t="2026-11-16T11:58:00Z")]
        s = snap(store, journal(tmp_path, rows), closing_cash="97.74",
                 venue_positions={M4: {"UP": "3", "DOWN": "0"}})
        assert D(s["reserve"]["unresolved_usd"]) == D("-1.10")
        pos = s["reconciliation"]["positions"]
        assert pos["mismatch_count"] == 0
        assert pos["unsettled_exposure_usd"] == "1.50"
        assert s["reconciliation"]["cash"]["closes"] is True

    def test_a_late_settlement_is_incorporated_with_no_further_step(
            self, store, tmp_path):
        rows = base_rows() + [fill(M4, "UP", "3", "0.50", "T-U4", "V-U4",
                                   t="2026-11-16T03:51:00Z")]
        j = journal(tmp_path, rows)
        open_ = snap(store, j, closing_cash="97.74",
                     venue_positions={M4: {"UP": "3", "DOWN": "0"}})
        # the ledger retires it (lost): its own figure moves, the same
        # journal and the same call give the new snapshot
        retire(store, M4, up="3", cost={"UP": "1.50"}, yes="0",
               unknown=[], t="2026-11-16T09:00:00+00:00")
        later = snap(store, j, closing_cash="97.74", venue_positions={},
                     utc_day_realized="-3.50")
        assert D(later["trading"]["realized_trading_pnl_usd"]) == D("-3.50")
        assert D(later["headroom"]["lifetime_usd"]) \
            == D(open_["headroom"]["lifetime_usd"]) - D("1.50")
        assert later["reconciliation"]["cash"]["closes"] is True

    def test_a_fresh_loss_the_ledger_never_saw_is_reserved_at_once(
            self, store, tmp_path):
        """The report states an unbooked market only after an hour. A lane
        that lost a minute ago must not have that hour of extra headroom."""
        new = "cpc-btc-updown-5m-2026-11-16-1155z"
        rows = base_rows() + [fill(new, "UP", "4", "0.50", "T-N", "V-N",
                                   t="2026-11-16T11:56:00Z")]
        j = journal(tmp_path, rows)
        held = snap(store, j, closing_cash="97.24",
                    venue_positions={new: {"UP": "4", "DOWN": "0"}})
        assert D(held["reserve"]["unresolved_usd"]) == D("-1.10")
        gone = snap(store, j, closing_cash="97.24", venue_positions={})
        assert gone["reserve"]["by_reason"]["RECENT_UNBOOKED_WORST_CASE"] \
            == {"n": 1, "usd": "-2.00"}
        assert D(gone["headroom"]["lifetime_usd"]) \
            == D(held["headroom"]["lifetime_usd"]) - D("2.00")
        assert D(gone["headroom"]["daily_usd"]) \
            == D(held["headroom"]["daily_usd"]) - D("2.00")

    def test_a_partly_matched_market_reserves_only_what_is_still_unknown(
            self, store, tmp_path):
        rows = pair(M1, "0.08", "0.75", "1") + [
            fill(M2, "UP", "3", "0.50", "T-U2", "V-U2",
                 t="2026-11-16T03:41:00Z"),
            fill(M2, "DOWN", "1", "0.45", "T-D2", "V-D2",
                 t="2026-11-16T03:41:00Z")]
        # cost 1.95; the matched 1 pays 1.00 whatever the outcome
        j = journal(tmp_path, rows)
        s = snap(store, j, closing_cash="99.39")
        assert s["reserve"]["by_reason"][
            "SETTLEMENT_UNKNOWN_WORST_CASE"]["usd"] == "-0.95"
        assert s["reconciliation"]["cash"]["markets_with_outcome_range"] == 1

    def test_two_resolutions_of_one_market_are_two_rows_each_kept_once(
            self, tmp_path):
        j = AJ.Journal(str(tmp_path / "j"))
        a = resolution(M2, "2026-11-16T03:45:00Z", "0.50")
        b = resolution(M2, "2026-11-16T03:50:00Z", "0.50")
        for _ in range(2):
            j.ingest([b, a], now=NOW)
        assert len(j.events) == 2
        assert {e["key_derived"] for e in j.events} == {True}
        assert len(AJ.rows_by_market(j.current())[M2]) == 2

    def test_the_remainder_is_released_only_by_a_booked_result(
            self, store, tmp_path):
        j = journal(tmp_path)
        j.append_correction({
            "id": "res-m3", "kind": AJ.RESULT, "market": M3,
            "result_usd": "-0.80", "who": "owner", "why": "settled DOWN",
            "when_utc": "2026-11-16T10:00:00Z",
            "evidence": ["venue resolution row for M3"]})
        s = snap(store, j)
        assert "SETTLEMENT_UNKNOWN_WORST_CASE" not in s["reserve"]["by_reason"]
        assert s["trading"]["corrections_booked_usd"] == "-0.80"
        assert D(s["conservative"]["lifetime_usd"]) == D("-3.10")


    def test_a_result_better_than_the_reserve_waits_for_the_owner(
            self, store, tmp_path):
        j = journal(tmp_path)
        c = j.append_correction({
            "id": "res-m3", "kind": AJ.RESULT, "market": M3,
            "result_usd": "-0.10", "who": "ops", "why": "lane says so",
            "when_utc": "2026-11-16T10:00:00Z", "evidence": ["lane ledger"]})
        s = snap(store, j)
        assert D(s["reserve"]["unresolved_usd"]) == D("-1.10")
        assert s["reserve"]["corrections_awaiting_approval"] == [
            {"id": "res-m3", "market": M3, "usd": "0.70"}]
        s = snap(store, j, approved_hash=c["hash"])
        assert D(s["conservative"]["lifetime_usd"]) == D("-2.40")


# ---------------------------------------------------------------- corrections

def corr(cid, market, result, **more):
    return dict({"id": cid, "kind": AJ.RESULT, "market": market,
                 "result_usd": result, "who": "owner",
                 "why": "venue fills", "when_utc": "2026-11-16T10:00:00Z",
                 "evidence": ["venue trade ids"]}, **more)


class TestCorrections:

    def test_a_downward_correction_counts_at_once(self, store, tmp_path):
        j = journal(tmp_path)
        j.append_correction(corr("c-down", M2, "-0.50"))
        s = snap(store, j, closing_cash=CLOSING)
        assert s["trading"]["corrections_booked_usd"] == "-0.50"
        assert "UNBOOKED" not in s["reserve"]["by_reason"]
        assert D(s["conservative"]["lifetime_usd"]) == D("-3.30")

    def test_an_upward_correction_waits_for_the_owner(self, store, tmp_path,
                                                      monkeypatch):
        j = journal(tmp_path)
        before = snap(store, j)
        c = j.append_correction(corr("c-up", M1, "0.34"))
        s = snap(store, j)
        assert s["trading"]["corrections_booked_usd"] == "0"
        assert s["conservative"] == before["conservative"]
        assert s["reserve"]["corrections_awaiting_approval"] == [
            {"id": "c-up", "market": M1, "usd": "2.34"}]
        # a hash that is not in the log approves nothing
        assert snap(store, j, approved_hash="f" * 64)["conservative"] \
            == before["conservative"]
        ok = snap(store, j, approved_hash=c["hash"])
        assert D(ok["trading"]["corrections_booked_usd"]) == D("2.34")
        assert D(ok["trading"]["realized_trading_pnl_usd"]) == D("0.34")
        assert D(ok["conservative"]["lifetime_usd"]) == D("0.34") - D("1.10")
        assert ok["reserve"]["corrections_awaiting_approval"] == []
        assert ok["reserve"]["upward_pending_not_credited_usd"] == "0"

    def test_approval_covers_only_the_log_state_the_owner_saw(
            self, store, tmp_path):
        j = journal(tmp_path)
        c1 = j.append_correction(corr("c-1", M1, "0.34"))
        j.append_correction(corr("c-2", M2, "5.00"))     # added afterwards
        s = snap(store, j, approved_hash=c1["hash"])
        assert D(s["trading"]["corrections_booked_usd"]) == D("2.34")
        assert [p["id"] for p in s["reserve"][
            "corrections_awaiting_approval"]] == ["c-2"]

    def test_a_correction_is_not_counted_twice_when_the_ledger_fixes_itself(
            self, store, tmp_path):
        j = journal(tmp_path)
        c = j.append_correction(corr("c-up", M1, "0.34"))
        a = snap(store, j, approved_hash=c["hash"])
        # the ledger's own correction path later restates the booking
        store.state["retired_markets"][M1]["settlement_pnl"] = "0.34"
        b = snap(store, j, approved_hash=c["hash"], lifetime_booked="0.34")
        assert D(b["trading"]["corrections_booked_usd"]) == 0
        assert D(a["trading"]["realized_trading_pnl_usd"]) \
            == D(b["trading"]["realized_trading_pnl_usd"]) == D("0.34")

    def test_voiding_an_upward_correction_is_immediate(self, store, tmp_path):
        j = journal(tmp_path)
        c = j.append_correction(corr("c-up", M1, "0.34"))
        j.append_correction({"id": "v-1", "kind": AJ.VOID, "voids": "c-up",
                             "who": "owner", "why": "wrong market",
                             "when_utc": "2026-11-16T11:00:00Z",
                             "evidence": ["review"]})
        s = snap(store, j, approved_hash=c["hash"])
        assert s["trading"]["corrections_booked_usd"] == "0"

    def test_voiding_a_reserve_needs_the_owner(self, store, tmp_path):
        j = journal(tmp_path)
        j.append_correction({
            "id": "rsv", "kind": AJ.RESERVE_KIND, "amount_usd": "-3.04",
            "who": "ops", "why": "lane-attested unbooked losses",
            "when_utc": "2026-11-16T10:00:00Z", "evidence": ["lane log"]})
        v = j.append_correction({
            "id": "v-rsv", "kind": AJ.VOID, "voids": "rsv", "who": "owner",
            "why": "booked by the ledger", "evidence": ["ledger rows"],
            "when_utc": "2026-11-16T11:00:00Z"})
        s = snap(store, j)
        assert D(s["reserve"]["unresolved_usd"]) == D("-4.14")
        assert {"id": "v-rsv", "kind": AJ.VOID} in s["reserve"][
            "corrections_awaiting_approval"]
        s = snap(store, j, approved_hash=v["hash"])
        assert D(s["reserve"]["unresolved_usd"]) == D("-1.10")

    def test_a_reserve_and_the_journal_on_one_market_count_once(
            self, store, tmp_path):
        j = journal(tmp_path)
        j.append_correction({
            "id": "rsv-m2", "kind": AJ.RESERVE_KIND, "market": M2,
            "amount_usd": "-0.25", "who": "ops", "why": "lane figure",
            "when_utc": "2026-11-16T10:00:00Z", "evidence": ["lane log"]})
        assert D(snap(store, j)["reserve"]["unresolved_usd"]) == D("-1.10")
        j.append_correction({
            "id": "rsv-m2b", "kind": AJ.RESERVE_KIND, "market": M2,
            "amount_usd": "-0.45", "who": "ops", "why": "worse figure",
            "when_utc": "2026-11-16T10:05:00Z", "evidence": ["lane log"]})
        assert D(snap(store, j)["reserve"]["unresolved_usd"]) == D("-1.25")

    def test_the_log_is_audited_and_append_only(self, store, tmp_path):
        j = journal(tmp_path)
        good = corr("c-1", M2, "-0.50")
        for drop in ("who", "why", "when_utc", "evidence"):
            bad = dict(good)
            bad.pop(drop)
            with pytest.raises(ValueError):
                j.append_correction(bad)
        with pytest.raises(ValueError):
            j.append_correction(dict(good, evidence=[]))
        with pytest.raises(ValueError):
            j.append_correction({**good, "kind": AJ.RESERVE_KIND,
                                 "amount_usd": "1"})      # a positive reserve
        j.append_correction(good)
        with pytest.raises(ValueError):
            j.append_correction(good)                      # same id again
        path = os.path.join(j.dir, AJ.CORRECTIONS_FILE)
        size = os.path.getsize(path)
        j.append_correction(corr("c-2", M2, "-0.60"))
        assert os.path.getsize(path) > size
        assert open(path).read().startswith(open(path).read()[:size])
        # an edited entry breaks the chain and the journal fails closed
        text = open(path).read().replace('"-0.50"', '"9.99"')
        open(path, "w").write(text)
        assert AJ.Journal(j.dir).corrupt is not None

    def test_the_later_result_for_a_market_is_the_one_that_stands(
            self, store, tmp_path):
        j = journal(tmp_path)
        j.append_correction(corr("c-1", M2, "-0.50"))
        j.append_correction(corr("c-2", M2, "-0.70"))
        s = snap(store, j)
        assert s["trading"]["corrections_booked_usd"] == "-0.70"


# --------------------------------------------------------- the reader's side

class TestTheReader:

    def test_two_readers_of_one_snapshot_get_the_same_number(self, store,
                                                             tmp_path):
        s = snap(store, journal(tmp_path))
        wire = json.loads(json.dumps({"account_risk": {SNAP.BLOCK_KEY: s}}))
        a = SNAP.evaluate(wire, now=NOW)
        b = SNAP.evaluate(copy.deepcopy(wire), now=NOW)
        assert a == b and a["ok"] is True
        assert a["headroom_usd"] == s["headroom"]["new_exposure_usd"]

    def test_a_stale_snapshot_refuses_new_exposure_and_nothing_else(
            self, store, tmp_path):
        s = snap(store, journal(tmp_path))
        late = NOW + dt.timedelta(seconds=SNAP.MAX_AGE_S + 1)
        v = verdict(s, now=late)
        assert v["ok"] is False and v["reason"] == "ACCOUNT_SNAPSHOT:STALE"
        assert v["blocks"] == SNAP.NEW_EXPOSURE
        assert SNAP.permits(SNAP.NEW_EXPOSURE, v) is False
        assert SNAP.permits(SNAP.CANCEL, v) is True
        assert SNAP.permits(SNAP.RISK_REDUCING, v) is True
        for nothing in (None, {}, "garbage"):
            assert SNAP.permits(SNAP.CANCEL, nothing) is True
            assert SNAP.permits(SNAP.RISK_REDUCING, nothing) is True
            assert SNAP.permits(SNAP.NEW_EXPOSURE, nothing) is False

    def test_missing_edited_future_and_regressed_snapshots_refuse(
            self, store, tmp_path):
        s = snap(store, journal(tmp_path), sequence=7)
        assert verdict(None)["reason"] == "ACCOUNT_SNAPSHOT:NOT_PUBLISHED"
        assert SNAP.evaluate({"account_risk": {}}, now=NOW)["ok"] is False
        edited = copy.deepcopy(s)
        edited["headroom"]["new_exposure_usd"] = "999"
        assert verdict(edited)["reason"] == "ACCOUNT_SNAPSHOT:HASH_MISMATCH"
        assert verdict(dict(s, schema="l5-account-risk-snapshot/9"))[
            "reason"] == "ACCOUNT_SNAPSHOT:SCHEMA_UNKNOWN"
        early = NOW - dt.timedelta(seconds=60)
        assert verdict(s, now=early)["reason"] \
            == "ACCOUNT_SNAPSHOT:FROM_THE_FUTURE"
        assert verdict(s, last_sequence=8)["reason"] \
            == "ACCOUNT_SNAPSHOT:SEQUENCE_WENT_BACKWARDS"
        assert verdict(s, last_sequence=7)["ok"] is True
        assert verdict(AJ.unavailable("x")[SNAP.BLOCK_KEY])["ok"] is False

    def test_a_resealed_but_inconsistent_snapshot_refuses(self, store,
                                                          tmp_path):
        s = snap(store, journal(tmp_path))
        for path, value, why in (
                (("headroom", "lifetime_usd"), "84", "LIFETIME_HEADROOM"),
                (("conservative", "lifetime_usd"), "-1",
                 "CONSERVATIVE_LIFETIME"),
                (("reserve", "unresolved_usd"), "1", "RESERVE_POSITIVE"),
                (("headroom", "new_exposure_usd"), "80",
                 "NEW_EXPOSURE_HEADROOM")):
            bad = copy.deepcopy(s)
            bad[path[0]][path[1]] = value
            v = verdict(SNAP.seal(bad))
            assert v["ok"] is False and why in v["reason"], (path, v)

    def test_no_headroom_names_the_binding_limit(self, store, tmp_path):
        s = snap(store, journal(tmp_path), ceiling="3")
        v = verdict(s)
        assert v["ok"] is False
        assert v["reason"] == "ACCOUNT_SNAPSHOT:NO_HEADROOM:LIFETIME"
        assert D(v["headroom_usd"]) == D("-0.10")

    def test_new_exposure_must_fit_the_headroom(self, store, tmp_path):
        v = verdict(snap(store, journal(tmp_path)))
        assert SNAP.permits(SNAP.NEW_EXPOSURE, v, worst_case_loss_usd="1.50")
        assert not SNAP.permits(SNAP.NEW_EXPOSURE, v,
                                worst_case_loss_usd="46.91")
        assert not SNAP.permits("SOMETHING_ELSE", v)

    def test_the_reader_is_pure(self):
        src = inspect.getsource(SNAP)
        for word in ("urllib", "requests", "open(", "datetime.now",
                     "time.time", "from src"):
            assert word not in src, word


# -------------------------------- the publisher's wiring, flag and rollback

class _Runner:
    account_risk_line = R.Runner.account_risk_line
    day_realized_line = R.Runner.day_realized_line
    _retired_results_line = R.Runner._retired_results_line
    _lifetime_basis_line = R.Runner._lifetime_basis_line

    def __init__(self, store, feed=None):
        self.store = store
        self.transport = feed
        self.available_cash_usd = D(CLOSING)
        self.available_cash_t = 990.0
        self.stats = collections.Counter()

        class Lim:
            daily_realized_loss_halt_usd = D("50")
        self.limits = Lim()

        class VG:
            max_cumulative_loss_usd = D("85")

        class Ex:
            validation_gates = VG()
        self.executor = Ex()

    def equity_risk_lines(self):
        return {"portfolio_drawdown": {"state": "OFF"},
                "equity_baseline": {"state": "OFF"},
                "equity_value": {"usd": CLOSING}}


@pytest.fixture()
def clean(store, monkeypatch):
    """The fixture store with its bound row measured, so the record reads."""
    monkeypatch.delenv(AJ.MODE_ENV, raising=False)
    monkeypatch.delenv(AJ.DIR_ENV, raising=False)
    monkeypatch.delenv(AJ.APPROVED_ENV, raising=False)
    monkeypatch.setattr(R, "venue_basis_lines", lambda r: {"state": "OFF"})
    monkeypatch.setattr(R, "unresolved_line_of",
                        lambda s: {"count": 0, "markets": []})
    monkeypatch.setattr(R, "now_utc", lambda: NOW)
    return store


class TestPublisherWiring:

    def drive(self, rn, wall=NOW, t=1000.0):
        for _ in range(40):
            t += VCA.STEP_INTERVAL_S + 1
            AJ.step(rn, t, wall=wall)
        return t

    def test_off_the_record_is_exactly_what_it_was(self, clean, tmp_path):
        rn = _Runner(clean, Feed([base_rows()]))
        line = rn.account_risk_line()
        assert SNAP.BLOCK_KEY not in line
        assert list(line)[-1] == "labels"
        assert R.account_journal_lines(object()) == {}
        R.account_journal_step(rn, 2000.0)
        assert rn.transport.reads == []                # nothing was read
        assert not hasattr(rn, "_account_journal")
        assert not os.path.exists(str(tmp_path / "account_journal"))
        assert json.dumps(rn.account_risk_line(), default=str) \
            == json.dumps(line, default=str)

    def test_only_the_exact_token_turns_it_on(self, monkeypatch):
        for raw in ("", "1", "true", "publish", "REPORT", "PUBLISH "):
            monkeypatch.setenv(AJ.MODE_ENV, raw)
            assert AJ.mode() == (AJ.MODE_PUBLISH if raw.strip() == "PUBLISH"
                                 else AJ.MODE_OFF)

    def test_on_one_key_is_added_and_every_other_is_unchanged(
            self, clean, tmp_path, monkeypatch):
        rn = _Runner(clean, Feed([base_rows()]))
        off = rn.account_risk_line()
        monkeypatch.setenv(AJ.MODE_ENV, "PUBLISH")
        first = rn.account_risk_line()
        assert first[SNAP.BLOCK_KEY]["unavailable"] == "NOT_BUILT_YET"
        assert verdict(first[SNAP.BLOCK_KEY])["ok"] is False
        self.drive(rn)
        on = rn.account_risk_line()
        assert [k for k in on if k != SNAP.BLOCK_KEY] == list(off)
        assert {k: v for k, v in on.items() if k != SNAP.BLOCK_KEY} == off
        s = on[SNAP.BLOCK_KEY]
        assert D(s["conservative"]["lifetime_usd"]) == D("-3.10")
        assert D(s["headroom"]["lifetime_usd"]) == D("81.90")
        assert verdict(s)["ok"] is True
        assert os.path.exists(os.path.join(
            str(tmp_path), "account_journal", AJ.EVENTS_FILE))

    def test_nothing_is_written_to_the_ledger(self, clean, monkeypatch):
        monkeypatch.setenv(AJ.MODE_ENV, "PUBLISH")
        before = copy.deepcopy(clean.state)
        saved = []
        monkeypatch.setattr(clean, "save", lambda *a, **k: saved.append(1))
        self.drive(_Runner(clean, Feed([base_rows()])))
        assert clean.state == before and saved == []

    def test_an_unchanged_account_is_restamped_not_recomputed(
            self, clean, monkeypatch):
        monkeypatch.setenv(AJ.MODE_ENV, "PUBLISH")
        rn = _Runner(clean, Feed([base_rows()]))
        t = self.drive(rn)
        a = rn._account_journal.last
        calls = []
        real = AJ.build_snapshot
        monkeypatch.setattr(AJ, "build_snapshot",
                            lambda **kw: calls.append(1) or real(**kw))
        AJ.step(rn, t + 10, wall=NOW + dt.timedelta(seconds=10))
        b = rn._account_journal.last
        assert calls == [] and b["sequence"] > a["sequence"]
        assert b["as_of_utc"] != a["as_of_utc"]
        assert figures(a) == figures(b)
        assert b[SNAP.HASH_KEY] == SNAP.content_hash(b)

    def test_a_stopped_tick_goes_stale_at_the_reader(self, clean,
                                                     monkeypatch):
        monkeypatch.setenv(AJ.MODE_ENV, "PUBLISH")
        rn = _Runner(clean, Feed([base_rows()]))
        self.drive(rn)
        line = rn.account_risk_line()                  # served, never rebuilt
        later = NOW + dt.timedelta(seconds=SNAP.MAX_AGE_S + 5)
        assert verdict(line[SNAP.BLOCK_KEY], now=later)["reason"] \
            == "ACCOUNT_SNAPSHOT:STALE"

    def test_a_build_that_fails_withdraws_the_snapshot(self, clean,
                                                       monkeypatch):
        monkeypatch.setenv(AJ.MODE_ENV, "PUBLISH")
        rn = _Runner(clean, Feed([base_rows()]))
        t = self.drive(rn)

        def boom(self, **kw):
            raise RuntimeError("x")
        monkeypatch.setattr(AJ.Publisher, "rebuild", boom)
        AJ.step(rn, t + 10)
        got = rn.account_risk_line()[SNAP.BLOCK_KEY]
        assert got["unavailable"] == "BUILD_FAILED:RuntimeError"
        assert verdict(got)["ok"] is False

    def test_a_restart_republishes_the_same_figures(self, clean,
                                                    monkeypatch):
        monkeypatch.setenv(AJ.MODE_ENV, "PUBLISH")
        a = _Runner(clean, Feed([base_rows()]))
        self.drive(a)
        b = _Runner(clean, Feed([base_rows()]))        # a new process
        self.drive(b)
        sa, sb = a._account_journal.last, b._account_journal.last
        assert figures(sa) == figures(sb)
        assert sb["sequence"] > sa["sequence"]
        assert sb["journal"]["events"] == 5

    def test_the_watchdog_and_the_order_registry_do_not_read_it(self):
        from src import l5_order_registry_server as REG
        from src import l5_watchdog as WD
        for mod in (WD, REG):
            src = inspect.getsource(mod)
            assert SNAP.BLOCK_KEY not in src
            assert "l5_account_journal" not in src
            assert "l5_account_snapshot" not in src
        assert "account_risk" not in inspect.getsource(WD)

    def test_the_registry_document_keeps_every_other_field(
            self, clean, monkeypatch):
        from src import l5_order_registry_server as REG
        rn = _Runner(clean, Feed([base_rows()]))
        monkeypatch.setattr(R, "now_utc", lambda: NOW)
        off = REG.registry(clean, risk=rn.account_risk_line)
        monkeypatch.setenv(AJ.MODE_ENV, "PUBLISH")
        self.drive(rn)
        on = REG.registry(clean, risk=rn.account_risk_line)
        strip = lambda d: {k: v for k, v in d.items() if k != "as_of_utc"}
        assert set(on) == set(off)
        for k in ("readable", "orders", "adopted_not_ours",
                  "submission_disabled"):
            assert on[k] == off[k]
        assert {k: v for k, v in on["account_risk"].items()
                if k != SNAP.BLOCK_KEY} == off["account_risk"]
        assert strip(on).keys() == strip(off).keys()

    def test_the_tick_calls_it_once_and_the_image_carries_it(self):
        src = inspect.getsource(R)
        assert src.count("account_journal_step(self, now)") == 1
        assert src.count("out.update(account_journal_lines(self))") == 1
        df = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "deploy", "l5_pmus_live",
            "Dockerfile")).read()
        for name in ("l5_account_snapshot.py", "l5_account_journal.py"):
            assert "COPY src/%s src/%s" % (name, name) in df
