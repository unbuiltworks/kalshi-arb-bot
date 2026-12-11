"""Boot-time, hash-pinned, lowering-only apply path for RESULT corrections
(`L5_ACCOUNT_CORRECTION_APPLY` + `L5_ACCOUNT_CORRECTION_APPLY_SHA256`)."""
from __future__ import annotations

import json
from decimal import Decimal as D

from src import l5_account_journal as AJ
from tests.test_l5_account_journal import (  # noqa: F401  (fixture)
    M1, M4, NOW, base_rows, fill, journal, retire, snap, store)

#: M4: a pair the venue shows at -0.30 that the ledger booked at -0.10
#: (fees/cost omitted): BOOKED_TOO_OPTIMISTIC, reserved -0.20 today
M4_T = "2026-11-16T03:51:00Z"


def rows4():
    return base_rows() + [
        fill(M4, "DOWN", "2", "0.55", "T-D4", "V-D4", t=M4_T),
        fill(M4, "UP", "2", "0.60", "T-U4", "V-U4", t=M4_T)]


def book4(store):
    retire(store, M4, up="2", dn="2", cost={"UP": "1.20", "DOWN": "0.90"},
           yes="0", t="2026-11-16T03:56:00+00:00")
    assert store.state["retired_markets"][M4]["settlement_pnl"] in (
        "-0.10", "-0.1", "-0.10000000")


def entry(cid, market, result):
    return {"id": cid, "kind": "RESULT", "market": market,
            "result_usd": result, "who": "owner-approved 2026-12-11",
            "why": "venue fees omitted", "when_utc": "2026-12-11T12:00:00Z",
            "evidence": ["venue fill rows", "feed_complete true"]}


def env(entries, sha=None):
    raw = json.dumps(entries)
    return {AJ.APPLY_ENV: raw,
            AJ.APPLY_SHA_ENV: sha or AJ.apply_list_sha256(entries)}


def apply(j, store, e):
    return AJ.apply_env_corrections(j, store.state, now=NOW, env=e)


def test_not_set_is_a_no_op(store, tmp_path):
    j = journal(tmp_path, rows=rows4())
    assert apply(j, store, {})["status"] == "NOT_SET"
    assert j.corrections == []


def test_hash_mismatch_refuses_and_appends_nothing(store, tmp_path):
    book4(store)
    j = journal(tmp_path, rows=rows4())
    out = apply(j, store, env([entry("a", M4, "-0.30")], sha="0" * 64))
    assert (out["status"], out["reason"]) == ("REFUSED",
                                              "APPLY_SHA256_MISMATCH")
    assert j.corrections == []


def test_malformed_json_refuses(store, tmp_path):
    j = journal(tmp_path, rows=rows4())
    for raw in ("[{", "{}", "[]", "[1]", ""):
        out = apply(j, store, {AJ.APPLY_ENV: raw, AJ.APPLY_SHA_ENV: "ab"})
        assert out["status"] == "REFUSED", raw
    assert j.corrections == []


def test_a_raising_entry_refuses_the_whole_list(store, tmp_path):
    book4(store)
    j = journal(tmp_path, rows=rows4())
    # M1 booked -2.00, venue +0.34: raising -> must go via APPROVED
    out = apply(j, store, env([entry("a", M4, "-0.30"),
                               entry("b", M1, "0.34")]))
    assert out["reason"] == "APPLY_RAISES_BOOKED_FIGURE"
    assert j.corrections == []


def test_below_booked_but_above_venue_refuses(store, tmp_path):
    book4(store)
    j = journal(tmp_path, rows=rows4())
    out = apply(j, store, env([entry("a", M4, "-0.20")]))
    assert out["reason"] == "APPLY_ABOVE_VENUE_RESULT"
    assert j.corrections == []


def test_only_result_kind_and_only_verified_markets(store, tmp_path):
    book4(store)
    j = journal(tmp_path, rows=rows4())
    e = dict(entry("a", M4, "-0.30"), kind="RESERVE")
    assert apply(j, store, env([e]))["reason"] == "APPLY_KIND_NOT_RESULT"
    out = apply(j, store, env([entry("a", "cpc-unknown-market", "-1")]))
    assert out["reason"] == "APPLY_MARKET_NOT_VENUE_VERIFIED"
    assert apply(j, store, env([entry("a", M4, -0.3)]))["reason"] \
        == "APPLY_RESULT_UNREADABLE"            # a float is not exact
    assert j.corrections == []


def test_deferred_until_a_complete_pass(store, tmp_path):
    book4(store)
    j = journal(tmp_path, rows=rows4(), complete=False)
    assert apply(j, store, env([entry("a", M4, "-0.30")]))["status"] \
        == "DEFERRED"
    assert j.corrections == []


def test_applies_then_idempotent_on_second_boot(store, tmp_path):
    book4(store)
    j = journal(tmp_path, rows=rows4())
    e = env([entry("a", M4, "-0.30")])
    out = apply(j, store, e)
    assert out["status"] == "APPLIED" and out["appended"] == ["a"]
    head = j.corrections_head
    j2 = AJ.Journal(j.dir if hasattr(j, "dir") else str(tmp_path / "j"))
    assert [c["id"] for c in j2.corrections] == ["a"]
    out2 = apply(j2, store, e)
    assert out2["appended"] == [] and out2["skipped"] == ["a"]
    assert j2.corrections_head == head and len(j2.corrections) == 1


def test_ids_already_present_are_skipped(store, tmp_path):
    book4(store)
    j = journal(tmp_path, rows=rows4())
    j.append_correction(entry("a", M4, "-0.30"))
    out = apply(j, store, env([entry("a", M4, "-0.30"),
                               entry("b", M4, "-0.30")]))
    assert out["appended"] == ["b"] and out["skipped"] == ["a"]
    assert [c["id"] for c in j.corrections] == ["a", "b"]


def test_reserve_is_replaced_not_added(store, tmp_path):
    book4(store)
    life = store.realized_today()
    j = journal(tmp_path, rows=rows4())
    before = snap(store, j, lifetime_booked=life)
    items = {i["market"]: i for i in AJ.market_ledger(
        store.state, AJ.rows_by_market(j.current()), feed_complete=True,
        now=NOW, corrections=AJ.active_corrections([], None))["items"]}
    assert items[M4]["reason"] == "BOOKED_TOO_OPTIMISTIC"
    assert D(items[M4]["usd"]) == D("-0.20")
    assert apply(j, store, env([entry("a", M4, "-0.30")]))["status"] \
        == "APPLIED"
    after = snap(store, j, lifetime_booked=life)
    tr_b, tr_a = before["trading"], after["trading"]
    assert D(tr_a["corrections_booked_usd"]) == D("-0.20")
    assert D(tr_a["realized_trading_pnl_usd"]) \
        == D(tr_b["realized_trading_pnl_usd"]) - D("0.20")
    rb, ra = (D(x["reserve"]["unresolved_usd"]) for x in (before, after))
    assert ra == rb + D("0.20")                 # the -0.20 reserve is gone
    assert after["conservative"] == before["conservative"]
