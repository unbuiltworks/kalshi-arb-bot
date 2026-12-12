"""Owner-approved, hash-pinned RAISE path (`L5_ACCOUNT_CORRECTION_RAISE` +
`L5_ACCOUNT_CORRECTION_RAISE_SHA256`), default off."""
from __future__ import annotations

import json
from decimal import Decimal as D

from src import l5_account_journal as AJ
from tests.test_l5_account_journal import (  # noqa: F401  (fixture)
    M1, M2, NOW, journal, snap, store)
from tests.test_l5_account_correction_apply import (
    M4, book4, entry, env as lower_env, rows4)

#: M1: booked -2.00 at the bound (ledger saw UP 2 only), venue pair +0.34


def raise_entry(cid="r1", market=M1, frm="-2.00", to="0.34", ev="0" * 64):
    return {"id": cid, "market": market, "from_booked_usd": frm,
            "to_venue_usd": to, "evidence_sha256": ev,
            "who": "owner, own words, 2026-12-12", "why": "venue basis",
            "when_utc": "2026-12-12T06:00:00Z"}


def renv(entries, sha=None):
    return {AJ.RAISE_ENV: json.dumps(entries),
            AJ.RAISE_SHA_ENV: sha or AJ.apply_list_sha256(entries)}


def go(j, store, e, **kw):
    return AJ.apply_env_raises(j, store.state, now=NOW, env=e, **kw)


def evidence_sha(j, store, market=M1):
    """What the owner reads from a refusal before pinning a list."""
    out = go(j, store, renv([raise_entry(market=market)]))
    assert out["reason"] == "RAISE_EVIDENCE_SHA256_MISMATCH", out
    assert j.corrections == []
    return out["evidence_sha256"]


def test_default_off(store, tmp_path):
    j = journal(tmp_path)
    assert go(j, store, {})["status"] == "NOT_SET"
    assert AJ.raise_pins_from_env({}) == []
    assert j.corrections == []


def test_unpinned_or_wrong_hash_refuses(store, tmp_path):
    j = journal(tmp_path)
    good = [raise_entry(ev=evidence_sha(j, store))]
    assert go(j, store, {AJ.RAISE_ENV: json.dumps(good)})["reason"] \
        == "RAISE_NEEDS_BOTH_LIST_AND_SHA256"
    assert go(j, store, renv(good, sha="f" * 64))["reason"] \
        == "RAISE_SHA256_MISMATCH"
    assert j.corrections == []


def test_mismatched_evidence_refuses(store, tmp_path):
    j = journal(tmp_path)
    ev = evidence_sha(j, store)
    # target differs from the venue by more than 0.005
    out = go(j, store, renv([raise_entry(ev=ev, to="0.35")]))
    assert out["reason"] == "RAISE_VENUE_DOES_NOT_MATCH_TARGET"
    # booked figure not the listed one
    out = go(j, store, renv([raise_entry(ev=ev, frm="-1.00")]))
    assert out["reason"] == "RAISE_FROM_BOOKED_MISMATCH"
    out = go(j, store, renv([raise_entry(ev=ev, frm="UNBOOKED")]))
    assert out["reason"] == "RAISE_FROM_BOOKED_MISMATCH"
    # a lowering entry is not a raise
    out = go(j, store, renv([raise_entry(ev=ev, frm="0.50", to="0.34")]))
    assert out["reason"] == "RAISE_DOES_NOT_RAISE"
    # evidence hash differs
    out = go(j, store, renv([raise_entry(ev="a" * 64)]))
    assert out["reason"] == "RAISE_EVIDENCE_SHA256_MISMATCH"
    # unknown market
    out = go(j, store, renv([raise_entry(ev=ev, market="cpc-unknown")]))
    assert out["reason"] == "RAISE_MARKET_NOT_VENUE_VERIFIED"
    assert j.corrections == []


def test_one_bad_entry_refuses_the_whole_list(store, tmp_path):
    book4(store)
    j = journal(tmp_path, rows=rows4())
    ev = evidence_sha(j, store)
    out = go(j, store, renv([raise_entry(ev=ev),
                             raise_entry("r2", market=M4, frm="-0.10",
                                         to="0.50", ev=ev)]))
    assert out["status"] == "REFUSED"
    assert j.corrections == []


def test_unsettled_refuses(store, tmp_path):
    j = journal(tmp_path)
    ev = evidence_sha(j, store)
    out = go(j, store, renv([raise_entry(ev=ev)]), open_markets=[M1])
    assert out["reason"] == "RAISE_MARKET_NOT_SETTLED"
    out = go(j, store, renv([raise_entry(ev=ev)]), open_markets_known=False)
    assert out["reason"] == "RAISE_OPEN_POSITIONS_UNKNOWN"
    assert j.corrections == []


def test_unbooked_matched_pair_without_outcome_is_not_settled(store,
                                                              tmp_path):
    # M2 is a matched pair the ledger never booked: its arithmetic is
    # outcome-independent, but nothing says the market settled
    j = journal(tmp_path)
    b = {x["market"]: x for x in AJ.VBR.build(
        store.state, AJ.rows_by_market(j.current()), feed_complete=True,
        started_at=NOW)["entries"]}
    if M2 in b and b[M2]["comparison"].get("difference") is not None:
        ev = AJ.raise_evidence(b[M2])["sha256"]
        out = go(j, store, renv([raise_entry(market=M2, frm="UNBOOKED",
                                             to=b[M2]["comparison"]
                                             ["venue_pnl"].__str__(),
                                             ev=ev)]))
        assert out["reason"] in ("RAISE_MARKET_NOT_SETTLED",
                                 "RAISE_DOES_NOT_RAISE")
    assert j.corrections == []


def test_deferred_until_a_complete_pass(store, tmp_path):
    j = journal(tmp_path, complete=False)
    out = go(j, store, renv([raise_entry()]))
    assert out["status"] == "DEFERRED"


def test_applies_counts_only_while_pinned_and_is_idempotent(
        store, tmp_path, monkeypatch):
    j = journal(tmp_path)
    life = store.realized_today()
    monkeypatch.delenv(AJ.RAISE_ENV, raising=False)
    monkeypatch.delenv(AJ.RAISE_SHA_ENV, raising=False)
    before = snap(store, j, lifetime_booked=life)
    ev = evidence_sha(j, store)
    lst = [raise_entry(ev=ev, to="0.343")]          # within 0.005
    e = renv(lst)
    out = go(j, store, e)
    assert out["status"] == "APPLIED" and out["appended"] == ["r1"]
    ba = out["before_after"][0]
    assert (D(ba["booked_before_usd"]), D(ba["result_after_usd"]),
            D(ba["delta_usd"])) == (D("-2.00"), D("0.343"), D("2.343"))
    c = j.corrections[-1]
    assert c["kind"] == "RESULT" and c["raise_list_sha256"] == e[
        AJ.RAISE_SHA_ENV] and c["evidence_sha256"] == ev
    # not pinned in this process yet: the RESULT is pending, nothing raised
    mid = snap(store, j, lifetime_booked=life)
    assert mid["conservative"] == before["conservative"]
    # pinned: it counts
    monkeypatch.setenv(AJ.RAISE_ENV, e[AJ.RAISE_ENV])
    monkeypatch.setenv(AJ.RAISE_SHA_ENV, e[AJ.RAISE_SHA_ENV])
    after = snap(store, j, lifetime_booked=life)
    assert D(after["trading"]["corrections_booked_usd"]) == D("2.343")
    # restart: same chain, nothing appended twice
    head = j.corrections_head
    j2 = AJ.Journal(str(tmp_path / "j"))
    out2 = go(j2, store, e)
    assert out2["appended"] == [] and out2["skipped"] == ["r1"]
    assert j2.corrections_head == head and len(j2.corrections) == 1
    # rollback: unset the pin and the raise stops counting
    monkeypatch.delenv(AJ.RAISE_ENV)
    monkeypatch.delenv(AJ.RAISE_SHA_ENV)
    back = snap(store, j2, lifetime_booked=life)
    assert back["conservative"] == before["conservative"]


def test_lower_only_path_unchanged(store, tmp_path, monkeypatch):
    book4(store)
    j = journal(tmp_path, rows=rows4())
    # raising still refused there, even with a raise pin set
    ev = evidence_sha(j, store)
    re = renv([raise_entry(ev=ev)])
    for k, v in re.items():
        monkeypatch.setenv(k, v)
    out = AJ.apply_env_corrections(j, store.state, now=NOW, env=lower_env(
        [entry("b", M1, "0.34")]))
    assert out["reason"] == "APPLY_RAISES_BOOKED_FIGURE"
    out = AJ.apply_env_corrections(j, store.state, now=NOW, env=lower_env(
        [entry("a", M4, "-0.30")]))
    assert out["status"] == "APPLIED" and out["appended"] == ["a"]
    # a hand-appended upward RESULT without the raise pin field stays pending
    j.append_correction(entry("c", M1, "0.34"))
    corr = AJ.active_corrections(j.corrections, None,
                                 AJ.raise_pins_from_env())
    assert {c["id"]: c["approved"] for c in corr["entries"]}["c"] is False


def test_cash_unreadable_slug_is_logged_without_ids():
    rec = {"cash": {"evaluated": False,
                    "why": "MARKET_UNREADABLE_AND_UNBOOKED",
                    "market": "aec-x-2026-11-17", "sale_reason": "SALE_X"}}
    assert AJ.cash_unreadable_detail(rec) == {
        "cash_unevaluated_market": "aec-x-2026-11-17",
        "cash_unevaluated_sale_reason": "SALE_X"}
    assert AJ.cash_unreadable_detail({"cash": {"evaluated": True}}) == {}
