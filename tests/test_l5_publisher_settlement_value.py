"""The settlement value of an unbooked/unvalued market, read from the venue's
own position_resolution row -- fail closed on any ambiguity."""
from __future__ import annotations

import copy
from decimal import Decimal as D

from src import l5_account_journal as AJ
from src import l5_venue_basis_report as VBR
from tests.test_l5_account_journal import (  # noqa: F401  (fixtures)
    M1, M2, M3, NOW, base_rows, journal, pair, resolution, snap, store)
from tests.test_l5_venue_cost_attestation import fill

T_RES = "2026-11-16T03:50:10Z"


def m3_rows(realized=None, **stated):
    rows = base_rows()
    if realized is not None:
        r = resolution(M3, T_RES, realized)
        r["positionResolution"].update(stated)
        rows.append(r)
    return rows


def ml_of(store, tmp_path, rows, name="j"):
    j = journal(tmp_path, rows, name=name)
    sink = {}
    s = snap(store, j, ledger_sink=sink)
    return s, sink["ml"]


def identity(s):
    assert D(s["conservative"]["lifetime_usd"]) == (
        D(s["trading"]["realized_trading_pnl_usd"])
        + D(s["reserve"]["unresolved_usd"]))


def by_reason(s):
    return s["reserve"]["by_reason"]


def test_missing_resolution_keeps_the_worst_case(store, tmp_path):
    s, ml = ml_of(store, tmp_path, m3_rows())
    assert by_reason(s)["SETTLEMENT_UNKNOWN_WORST_CASE"]["usd"] == "-0.80"
    e = [e for e in ml["entries"] if e["market"] == M3][0]
    assert e["settlement_value_source"] == "ABSENT"
    identity(s)


def test_a_resolved_loss_is_used(store, tmp_path):
    s, ml = ml_of(store, tmp_path, m3_rows("-0.80"))
    assert "SETTLEMENT_UNKNOWN_WORST_CASE" not in by_reason(s)
    e = [e for e in ml["entries"] if e["market"] == M3][0]
    assert e["settlement_value_source"] == "VENUE_RESOLVED"
    assert e["result"]["pnl"] == D("-0.80")
    assert D(s["reserve"]["unresolved_usd"]) == D("-1.10")   # same loss
    identity(s)


def test_a_resolved_win_releases_the_reserve_and_credits_nothing(
        store, tmp_path):
    s, _ = ml_of(store, tmp_path, m3_rows("1.20"))
    assert "SETTLEMENT_UNKNOWN_WORST_CASE" not in by_reason(s)
    assert D(s["reserve"]["unresolved_usd"]) == D("-0.30")
    # the +1.20 is pending, never booked
    assert D(s["reserve"]["upward_pending_not_credited_usd"]) \
        == D("2.34") + D("1.20")
    assert D(s["trading"]["realized_trading_pnl_usd"]) == D("-2")
    identity(s)


def test_conflicting_sources_fall_back_to_the_worst_case(store, tmp_path):
    # realized says YES won; the row's own settlementPx says NO
    s, ml = ml_of(store, tmp_path, m3_rows("1.20", settlementPx="0"))
    assert by_reason(s)["SETTLEMENT_UNKNOWN_WORST_CASE"]["usd"] == "-0.80"
    e = [e for e in ml["entries"] if e["market"] == M3][0]
    assert e["settlement_value_source"] == "CONFLICTING_SOURCES"
    identity(s)


def test_an_unmatched_realized_or_two_rows_fall_back(store, tmp_path):
    s, _ = ml_of(store, tmp_path, m3_rows("0.33"))
    assert by_reason(s)["SETTLEMENT_UNKNOWN_WORST_CASE"]["usd"] == "-0.80"
    rows = m3_rows("1.20") + [resolution(M3, "2026-11-16T03:51:00Z", "1.20")]
    s, _ = ml_of(store, tmp_path, rows, name="j2")
    assert by_reason(s)["SETTLEMENT_UNKNOWN_WORST_CASE"]["usd"] == "-0.80"


def test_unit_venue_yes_value_states():
    fills = [{"side": "UP", "action": "BUY", "qty": "2", "price": "0.40",
              "fee": "0", "id": "a"}]
    r = lambda v, **k: dict(resolution(M3, T_RES, v), **{})  # noqa: E731
    ok = VBR.venue_yes_value([r("1.20")], fills, feed_complete=True)
    assert ok == {"value": D(1), "state": "VENUE_RESOLVED"}
    assert VBR.venue_yes_value([], fills, feed_complete=True)["value"] is None
    bad = copy.deepcopy(r("1.20"))
    bad["positionResolution"]["settlementPx"] = "0.5"
    assert VBR.venue_yes_value([bad], fills, feed_complete=True)["state"] \
        == "CONFLICTING_SOURCES"
    agree = copy.deepcopy(r("1.20"))
    agree["positionResolution"]["settlementPx"] = "1"
    assert VBR.venue_yes_value([agree], fills, feed_complete=True)["value"] \
        == D(1)
    # an incomplete feed never yields a value
    assert VBR.venue_yes_value([r("1.20")], fills,
                               feed_complete=False)["value"] is None


def test_a_matched_pair_is_unaffected(store, tmp_path):
    base, ml0 = ml_of(store, tmp_path, base_rows())
    rows = base_rows() + [resolution(M2, T_RES, "9.99")]
    s, ml = ml_of(store, tmp_path, rows, name="j2")
    e = [e for e in ml["entries"] if e["market"] == M2][0]
    assert e["result"]["outcome_independent"] is True
    assert e["settlement_value_source"] == "OUTCOME_INDISTINGUISHABLE"
    assert s["reserve"]["unresolved_usd"] == base["reserve"]["unresolved_usd"]


def test_recent_unbooked_uses_the_resolution(store, tmp_path):
    new = "cpc-btc-updown-5m-2026-11-16-1150z"
    extra = [fill(new, "UP", "4", "0.50", "T-UN", "V-UN",
                  t="2026-11-16T11:56:00Z")]
    s, _ = ml_of(store, tmp_path, base_rows() + extra)
    assert by_reason(s)["RECENT_UNBOOKED_WORST_CASE"]["usd"] == "-2.00"
    s, _ = ml_of(store, tmp_path, base_rows() + extra
                 + [resolution(new, "2026-11-16T11:55:10Z", "2.00")],
                 name="j2")
    assert "RECENT_UNBOOKED_WORST_CASE" not in by_reason(s)
    assert "RECENT_UNBOOKED_VENUE_RESOLVED" not in by_reason(s)   # a win
    s, _ = ml_of(store, tmp_path, base_rows() + extra
                 + [resolution(new, "2026-11-16T11:55:10Z", "-2.00")],
                 name="j3")
    assert by_reason(s)["RECENT_UNBOOKED_VENUE_RESOLVED"]["usd"] == "-2.00"
    s, _ = ml_of(store, tmp_path, base_rows() + extra
                 + [resolution(new, "2026-11-16T11:55:10Z", "0.7")],
                 name="j4")
    assert by_reason(s)["RECENT_UNBOOKED_WORST_CASE"]["usd"] == "-2.00"
    identity(s)


def test_no_market_is_both_reserved_and_unverified(store, tmp_path):
    rows = base_rows() + [resolution(M3, T_RES, "-0.80")]
    s, ml = ml_of(store, tmp_path, rows)
    reserved = {i["market"] for i in ml["items"]}
    unv = {u["market"] for u in ml["unverified"]}
    assert not reserved & unv
    lines = AJ.reserve_log_lines(ml)
    listed = [r["market"] for ln in lines for r in ln["rows"]]
    assert len(listed) == len(set(listed))
    assert len(listed) == len(ml["items"]) + len(ml["unverified"])


def test_the_log_line_is_capped_and_carries_no_ids():
    items = [{"market": "cpc-btc-updown-5m-2026-11-16-%04dz" % i,
              "usd": D("-0.01"), "reason": "SETTLEMENT_UNKNOWN_WORST_CASE",
              "utc_day": "2026-11-16"} for i in range(1000)]
    unv = [{"market": "aec-mlb-x-%d" % i, "booked_usd": D("1"),
            "reason": ["VENUE_HAS_NO_FILLS"]} for i in range(3)]
    lines = AJ.reserve_log_lines({"items": items, "unverified": unv})
    assert len(lines) == AJ.RESERVE_LOG_MAX_LINES
    assert all(len(ln["rows"]) <= AJ.RESERVE_LOG_ROWS_PER_LINE for ln in lines)
    assert lines[0]["total_rows"] == 1003
    assert lines[0]["omitted"] == 1003 - AJ.RESERVE_LOG_MAX_LINES \
        * AJ.RESERVE_LOG_ROWS_PER_LINE
    for ln in lines:
        for r in ln["rows"]:
            assert set(r) == {"kind", "market", "category", "usd", "reason"}
    assert AJ.reserve_log_lines({"items": [], "unverified": []})[0]["rows"] \
        == []
