"""Owner-pinned settlement evidence for SETTLEMENT_UNKNOWN markets
(`L5_ACCOUNT_SETTLEMENT_EVIDENCE` + `_SHA256`), the lower path's UNBOOKED
booking, and the report-only reserve/reward detail. Default off."""
from __future__ import annotations

import json
from decimal import Decimal as D

from src import l5_account_journal as AJ
from tests.test_l5_account_journal import (  # noqa: F401  (fixture)
    CLOSING, M1, M2, M3, NOW, base_rows, cash, earning, journal, resolution,
    retire, snap, store)
from tests.test_l5_account_correction_apply import entry, env as lower_env

RES_T = "2026-11-16T03:50:00Z"


def sentry(cid="s1", market=M3, win="YES", result="1.20", ev="0" * 64,
           status="MARKET_STATUS_RESOLVED"):
    return {"id": cid, "market": market, "winning_outcome": win,
            "venue_status": status, "result_usd": result,
            "evidence_sha256": ev, "who": "owner, own words, 2026-12-12",
            "why": "venue public market record",
            "when_utc": "2026-12-12T06:00:00Z"}


def senv(entries, sha=None):
    return {AJ.SETTLE_ENV: json.dumps(entries),
            AJ.SETTLE_SHA_ENV: sha or AJ.apply_list_sha256(entries)}


def go(j, store, e, **kw):
    return AJ.apply_env_settlements(j, store.state, now=NOW, env=e, **kw)


def evidence(j, store, market=M3, win="YES"):
    out = go(j, store, senv([sentry(market=market, win=win)]))
    assert out["reason"] == "SETTLE_EVIDENCE_SHA256_MISMATCH", out
    assert j.corrections == []
    return out


def ok_entry(j, store, win="YES", cid="s1"):
    ev = evidence(j, store, win=win)
    return sentry(cid=cid, win=win, ev=ev["evidence_sha256"],
                  result=ev["exact_result_usd"])


# ------------------------------------------------------------ default off

def test_default_off_and_unchanged_when_unset(store, tmp_path, monkeypatch):
    for k in (AJ.SETTLE_ENV, AJ.SETTLE_SHA_ENV, AJ.RAISE_ENV,
              AJ.RAISE_SHA_ENV):
        monkeypatch.delenv(k, raising=False)
    j = journal(tmp_path)
    before = snap(store, j)
    assert go(j, store, {})["status"] == "NOT_SET"
    assert AJ.settlement_pins_from_env({}) == []
    assert AJ.approval_pins_from_env({}) == []
    assert j.corrections == []
    after = snap(store, j)
    assert before["reserve"] == after["reserve"]
    assert before["trading"] == after["trading"]


def test_needs_both_and_the_right_hash(store, tmp_path):
    j = journal(tmp_path)
    good = [ok_entry(j, store)]
    assert go(j, store, {AJ.SETTLE_ENV: json.dumps(good)})["reason"] \
        == "SETTLE_NEEDS_BOTH_LIST_AND_SHA256"
    assert go(j, store, senv(good, sha="f" * 64))["reason"] \
        == "SETTLE_SHA256_MISMATCH"
    for raw in ("[{", "{}", "[]", "[1]"):
        assert go(j, store, {AJ.SETTLE_ENV: raw,
                             AJ.SETTLE_SHA_ENV: "ab"})["status"] == "REFUSED"
    assert j.corrections == []


def test_evidence_mismatch_refuses_and_shows_holdings(store, tmp_path):
    j = journal(tmp_path)
    ev = evidence(j, store)
    assert ev["held"] == {"up_qty": "2", "dn_qty": "0", "cost": "0.80",
                          "fees": "0"}
    assert D(ev["exact_result_usd"]) == D("1.20")
    assert "fill_ids" not in json.dumps(ev)


def test_bad_entries_refuse(store, tmp_path):
    j = journal(tmp_path)
    good = ok_entry(j, store)
    for bad, why in (
            (dict(good, venue_status="MARKET_STATUS_OPEN"),
             "SETTLE_MARKET_NOT_RESOLVED"),
            (dict(good, winning_outcome="MAYBE"), "SETTLE_OUTCOME_UNREADABLE"),
            (dict(good, result_usd="0.50"),
             "SETTLE_RESULT_DOES_NOT_MATCH_HOLDINGS"),
            (dict(good, when_utc="soon"), "SETTLE_WHEN_UNREADABLE")):
        out = go(j, store, senv([bad]))
        assert (out["status"], out["reason"]) == ("REFUSED", why), out
    assert go(j, store, senv([good, dict(good, id="s2")]))["reason"] \
        == "SETTLE_MARKET_REPEATED_IN_LIST"
    # M1 is booked and venue-verified: not a worst-case market
    out = go(j, store, senv([sentry(market=M1)]))
    assert out["reason"] == "SETTLE_MARKET_NOT_SETTLEMENT_UNKNOWN"
    # still held at the venue
    out = go(j, store, senv([good]), open_markets=[M3])
    assert out["reason"] == "SETTLE_MARKET_STILL_HELD"
    out = go(j, store, senv([good]), open_markets_known=False)
    assert out["reason"] == "SETTLE_OPEN_POSITIONS_UNKNOWN"
    assert j.corrections == []


def test_a_venue_row_naming_another_outcome_refuses(store, tmp_path):
    #: a realized figure matching neither outcome keeps the market a worst
    #: case; the row's stated settlement price says NO
    row = resolution(M3, RES_T, "5")
    row["positionResolution"]["settlementPx"] = "0"
    j = journal(tmp_path, rows=base_rows() + [row])
    out = go(j, store, senv([sentry()]))
    assert out["reason"] == "SETTLE_EVIDENCE_SHA256_MISMATCH", out
    good = sentry(ev=out["evidence_sha256"], result="1.20")
    out = go(j, store, senv([good]))
    assert out["reason"] == "SETTLE_OUTCOME_DISAGREES_WITH_VENUE_ROW", out
    assert j.corrections == []


def test_a_release_counts_only_while_the_pin_is_set(store, tmp_path,
                                                    monkeypatch):
    j = journal(tmp_path)
    base = snap(store, j)
    good = [ok_entry(j, store, win="YES")]
    e = senv(good)
    out = go(j, store, e)
    assert out["status"] == "APPLIED" and out["appended"] == ["s1"]
    assert out["before_after"][0]["result_after_usd"] == "1.20"
    # unset: a release is pending, the worst case stands
    pend = snap(store, j)
    assert pend["reserve"]["unresolved_usd"] == base["reserve"][
        "unresolved_usd"]
    assert any(p["id"] == "s1" for p in
               pend["reserve"]["corrections_awaiting_approval"])
    # pinned: the reserve is released and the exact value is booked
    for k, v in e.items():
        monkeypatch.setenv(k, v)
    s = snap(store, j)
    assert "SETTLEMENT_UNKNOWN_WORST_CASE" not in s["reserve"]["by_reason"]
    assert D(s["reserve"]["unresolved_usd"]) \
        == D(base["reserve"]["unresolved_usd"]) + D("0.80")
    assert D(s["trading"]["realized_trading_pnl_usd"]) \
        == D(base["trading"]["realized_trading_pnl_usd"]) + D("1.20")
    # idempotent
    again = go(j, store, e)
    assert again["appended"] == [] and again["skipped"] == ["s1"]
    assert len(j.corrections) == 1


def test_a_losing_outcome_books_the_loss_without_the_pin(store, tmp_path):
    j = journal(tmp_path)
    base = snap(store, j)
    good = [ok_entry(j, store, win="NO")]
    assert go(j, store, senv(good))["status"] == "APPLIED"
    s = snap(store, j)
    assert "SETTLEMENT_UNKNOWN_WORST_CASE" not in s["reserve"]["by_reason"]
    assert D(s["trading"]["realized_trading_pnl_usd"]) \
        == D(base["trading"]["realized_trading_pnl_usd"]) - D("0.80")
    assert s["conservative"]["lifetime_usd"] \
        == base["conservative"]["lifetime_usd"]


def test_it_can_increase_a_booked_loss(store, tmp_path):
    """The ledger booked M3 as if YES won (+1.20); the venue says NO."""
    retire(store, M3, up="2", cost={"UP": "0.80"}, yes="1",
           t="2026-11-16T03:50:00+00:00")
    #: a booking with no recorded settlement value: the walk is incomplete
    del store.state["retired_markets"][M3]["yes_value"]
    j = journal(tmp_path)
    base = snap(store, j, lifetime_booked=store.realized_today())
    out = go(j, store, senv([sentry(win="NO")]))
    assert out["reason"] == "SETTLE_EVIDENCE_SHA256_MISMATCH", out
    good = [sentry(win="NO", ev=out["evidence_sha256"],
                   result=out["exact_result_usd"])]
    assert go(j, store, senv(good))["status"] == "APPLIED"
    s = snap(store, j, lifetime_booked=store.realized_today())
    assert D(s["trading"]["realized_trading_pnl_usd"]) \
        == D(base["trading"]["realized_trading_pnl_usd"]) - D("2.00")


def test_reserve_log_lines_carry_holdings_not_ids(store, tmp_path):
    j = journal(tmp_path)
    sink = {}
    snap(store, j, ledger_sink=sink)
    rows = [r for ln in AJ.reserve_log_lines(sink["ml"]) for r in ln["rows"]]
    m3 = [r for r in rows if r["market"] == M3][0]
    assert (m3["up_qty"], m3["dn_qty"], m3["cost"], m3["fees"]) \
        == ("2", "0", "0.80", "0")
    assert "V-U3" not in json.dumps(rows) and "T-U3" not in json.dumps(rows)


# ------------------------------------------------- lower path: UNBOOKED

def unbooked_rows():
    return base_rows() + [resolution(M2, RES_T, "-0.30")]


def ub(result="-0.30", cid="u1"):
    return dict(entry(cid, M2, result), from_booked_usd="UNBOOKED")


def lower(j, store, e, **kw):
    return AJ.apply_env_corrections(j, store.state, now=NOW, env=e, **kw)


def test_unbooked_without_the_field_is_still_refused(store, tmp_path):
    j = journal(tmp_path, rows=unbooked_rows())
    out = lower(j, store, lower_env([entry("u1", M2, "-0.30")]),
                open_markets_known=True)
    assert out["reason"] == "APPLY_MARKET_NOT_BOOKED"


def test_unbooked_loss_refusals(store, tmp_path):
    j = journal(tmp_path, rows=unbooked_rows())
    assert lower(j, store, lower_env([ub()]))["reason"] \
        == "APPLY_OPEN_POSITIONS_UNKNOWN"
    assert lower(j, store, lower_env([ub("-0.50")]),
                 open_markets_known=True)["reason"] \
        == "APPLY_UNBOOKED_NOT_VENUE_RESULT"
    assert lower(j, store, lower_env([ub()], sha="0" * 64),
                 open_markets_known=True)["reason"] == "APPLY_SHA256_MISMATCH"
    assert lower(j, store, lower_env([ub()]), open_markets_known=True,
                 open_markets=[M2])["reason"] == "APPLY_MARKET_NOT_SETTLED"
    bad = dict(ub(), from_booked_usd="0")
    assert lower(j, store, lower_env([bad]), open_markets_known=True)[
        "reason"] == "APPLY_FROM_BOOKED_UNREADABLE"
    # booked market listed as UNBOOKED
    assert lower(j, store, lower_env([dict(entry("x", M1, "-3"),
                                           from_booked_usd="UNBOOKED")]),
                 open_markets_known=True)["status"] == "REFUSED"
    assert j.corrections == []


def test_unbooked_loss_is_booked_once(store, tmp_path):
    j = journal(tmp_path, rows=unbooked_rows())
    base = snap(store, j)
    e = lower_env([ub()])
    out = lower(j, store, e, open_markets_known=True)
    assert out["status"] == "APPLIED" and out["appended"] == ["u1"], out
    assert j.corrections[0]["from_booked_usd"] == "UNBOOKED"
    s = snap(store, j)
    assert "UNBOOKED" not in s["reserve"]["by_reason"]
    assert D(s["trading"]["realized_trading_pnl_usd"]) \
        == D(base["trading"]["realized_trading_pnl_usd"]) - D("0.30")
    assert s["conservative"]["lifetime_usd"] \
        == base["conservative"]["lifetime_usd"]
    again = lower(j, store, e, open_markets_known=True)
    assert again["appended"] == [] and again["skipped"] == ["u1"]


# ------------------------------------------------- reward detail (report)

def test_reward_alert_detail_lists_unmatched_transfers(store, tmp_path):
    j = journal(tmp_path)
    j.ingest([earning(M1, "PAID", "1.10", day="2026-11-24"),
              earning(M1, "PENDING", "0.50", day="2026-11-25")],
             source="earnings", now=NOW)
    j.ingest([cash("TRANSFER", "1.10", "tx1", t="2026-11-24T05:00:00Z"),
              cash("TRANSFER", "1.4199999999999998", "tx2",
                   t="2026-11-26T05:00:00Z")], now=NOW)
    sink = {}
    s = snap(store, j, ledger_sink=sink,
             closing_cash=str(D(CLOSING) + D("2.5199999999999998")))
    assert "REWARD_TRANSFER_ATTRIBUTION_OPEN:1.42" \
        in s["reconciliation"]["alerts"]
    rw = sink["reward"]
    assert rw["transfers_unmatched"] == [
        {"date": "2026-11-26", "usd": "1.4199999999999998"}]
    assert {(x["status"], x["usd"]) for x in rw["earnings"]} \
        == {("PAID", "1.10"), ("PENDING", "0.50")}
    assert all(x["program"] == "liquidityProgram" for x in rw["earnings"])
    blob = json.dumps(rw)
    assert "tx1" not in blob and "tx2" not in blob


def test_no_reward_detail_when_attribution_closes(store, tmp_path):
    sink = {}
    snap(store, journal(tmp_path), ledger_sink=sink)
    assert "reward" not in sink
