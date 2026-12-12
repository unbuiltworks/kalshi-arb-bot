"""Owner-pinned venue transfer classification (GOODWILL_VENUE_CREDIT) and the
report-first reward/transfer aggregate matcher. Offline only; synthetic
figures mirroring the 35.92 / 25.10 / 10.82 attribution alert."""
from __future__ import annotations

import json
from decimal import Decimal as D

from src import l5_account_journal as AJ
from src import l5_account_snapshot as SNAP

from tests.test_l5_account_journal import (  # noqa: F401
    M1, NOW, base_rows, cash, earning, journal, snap, store)

GW = [{"date": "2026-09-06", "amount_usd": "10.00",
       "class": "GOODWILL_VENUE_CREDIT"}]
PIN = "d88f7d6f3228a50ceecbd8d80e66f661b5b02e94f28f8dc6e733e6febbf65def"


def env_of(entries=GW, pin=None):
    return {AJ.TRANSFER_CLASSIFY_ENV: json.dumps(entries),
            AJ.TRANSFER_CLASSIFY_SHA_ENV:
                pin if pin is not None else AJ.apply_list_sha256(entries)}


def rows(extra=()):
    """35.92 in: the 10 goodwill on 09-06 plus 25.92 of reward transfers."""
    return base_rows() + [
        cash("TRANSFER", "10", "t0", t="2026-09-06T18:06:46Z"),
        cash("TRANSFER", "16.52", "t1", t="2026-11-17T18:41:54Z"),
        cash("TRANSFER", "9.40", "t2", t="2026-11-19T15:37:29Z")] + list(extra)


def with_paid(j):
    j.ingest([earning(M1, "PAID", "15.70", day="2026-11-15"),
              earning(M1 + "x", "PAID", "9.40", day="2026-11-18")],
             source="earnings", now=NOW)
    return j


def alert(s):
    return [a for a in s["reconciliation"]["alerts"]
            if a.startswith("REWARD_TRANSFER_ATTRIBUTION_OPEN")]


def build(store, j, monkeypatch, e=None, **kw):
    for k in (AJ.TRANSFER_CLASSIFY_ENV, AJ.TRANSFER_CLASSIFY_SHA_ENV,
              AJ.REWARD_AGGREGATE_ENV):
        monkeypatch.delenv(k, raising=False)
    for k, v in (e or {}).items():
        monkeypatch.setenv(k, v)
    kw.setdefault("reward_aggregate", (e or {}).get(AJ.REWARD_AGGREGATE_ENV))
    return snap(store, j, **kw)


def test_the_pin_of_the_owner_entry_is_stable():
    assert SNAP.canonical_json(GW) == (
        '[{"amount_usd":"10.00","class":"GOODWILL_VENUE_CREDIT",'
        '"date":"2026-09-06"}]')
    assert AJ.apply_list_sha256(GW) == PIN


def test_default_off_changes_nothing(store, tmp_path, monkeypatch):
    j = with_paid(journal(tmp_path, rows()))
    assert AJ.apply_env_transfer_classify(j, now=NOW, env={}) == {
        "status": "NOT_SET"}
    s = build(store, j, monkeypatch)
    assert alert(s) == ["REWARD_TRANSFER_ATTRIBUTION_OPEN:10.82"]
    assert "reward_aggregate" not in s
    assert AJ.GOODWILL not in s["external_cash_flows"]


def test_match_moves_the_row_and_the_alert_drops_to_082(
        store, tmp_path, monkeypatch):
    j = with_paid(journal(tmp_path, rows()))
    before = build(store, j, monkeypatch)
    e = env_of()
    r = AJ.apply_env_transfer_classify(j, now=NOW, env=e)
    assert r["status"] == "APPLIED" and r["appended"] == 1
    assert r["matches"] == [{"date": "2026-09-06", "amount": "10.00",
                             "class": AJ.GOODWILL, "match": "MATCHED"}]
    assert "t0" not in json.dumps(r)              # no ids in the log line
    s = build(store, j, monkeypatch, e)
    assert alert(s) == ["REWARD_TRANSFER_ATTRIBUTION_OPEN:0.82"]
    assert s["external_cash_flows"][AJ.GOODWILL] == {"n": 1, "usd": "10"}
    assert s["external_cash_flows"]["TRANSFER"]["usd"] == "25.92"
    # not a reward, not trading, realized unchanged
    assert s["incentives"] == before["incentives"]
    assert s["trading"] == before["trading"]
    assert s["conservative"] == before["conservative"]
    # idempotent
    r2 = AJ.apply_env_transfer_classify(j, now=NOW, env=e)
    assert r2["appended"] == 0
    assert r2["matches"][0]["match"] == "MATCHED_ALREADY_CLASSIFIED"
    # unsetting the pin withdraws it
    s3 = build(store, j, monkeypatch)
    assert alert(s3) == ["REWARD_TRANSFER_ATTRIBUTION_OPEN:10.82"]


def test_no_match_fails_closed(tmp_path):
    j = journal(tmp_path, rows())
    e = env_of([dict(GW[0], date="2026-09-07")])
    r = AJ.apply_env_transfer_classify(j, now=NOW, env=e)
    assert r["status"] == "REFUSED"
    assert r["reason"] == "TRANSFER_CLASSIFY_NO_MATCH"
    assert j.corrections == []
    e = env_of([dict(GW[0], amount_usd="10.01")])
    assert AJ.apply_env_transfer_classify(j, now=NOW, env=e)["reason"] \
        == "TRANSFER_CLASSIFY_NO_MATCH"


def test_double_match_fails_closed(tmp_path):
    j = journal(tmp_path, rows([cash("TRANSFER", "10.00", "t9",
                                     t="2026-09-06T20:00:00Z")]))
    r = AJ.apply_env_transfer_classify(j, now=NOW, env=env_of())
    assert r["reason"] == "TRANSFER_CLASSIFY_MULTIPLE_MATCH"
    assert r["matches"][0]["match"] == "MULTIPLE_MATCH:2"
    assert j.corrections == []


def test_bad_pin_json_and_class_fail_closed(tmp_path):
    j = journal(tmp_path, rows())
    assert AJ.apply_env_transfer_classify(
        j, now=NOW, env=env_of(pin="0" * 64))["reason"] == \
        "TRANSFER_CLASSIFY_SHA256_MISMATCH"
    assert AJ.apply_env_transfer_classify(j, now=NOW, env={
        AJ.TRANSFER_CLASSIFY_ENV: "[{", AJ.TRANSFER_CLASSIFY_SHA_ENV: PIN}
    )["reason"] == "TRANSFER_CLASSIFY_JSON_MALFORMED"
    bad = [dict(GW[0], **{"class": "REWARD"})]
    assert AJ.apply_env_transfer_classify(j, now=NOW, env=env_of(bad))[
        "reason"] == "TRANSFER_CLASSIFY_UNKNOWN_CLASS"
    assert AJ.apply_env_transfer_classify(j, now=NOW, env={
        AJ.TRANSFER_CLASSIFY_ENV: json.dumps(GW)})["reason"] == \
        "TRANSFER_CLASSIFY_NEEDS_BOTH_LIST_AND_SHA256"
    assert j.corrections == []


def test_deferred_without_a_complete_pass(tmp_path):
    j = journal(tmp_path, rows(), complete=False)
    assert AJ.apply_env_transfer_classify(j, now=NOW, env=env_of())[
        "status"] == "DEFERRED"


# ------------------------------------------------ the aggregate matcher

def test_aggregate_off_report_and_clear(store, tmp_path, monkeypatch):
    j = with_paid(journal(tmp_path, rows()))
    AJ.apply_env_transfer_classify(j, now=NOW, env=env_of())
    # the one-to-one matcher cannot pair 16.52 with 15.70; add 0.82 PAID
    # before the latest transfer as several rows -> aggregate closes
    j.ingest([earning(M1 + "y", "PAID", "0.41", day="2026-11-16"),
              earning(M1 + "z", "PAID", "0.41", day="2026-11-16"),
              earning(M1 + "w", "PAID", "3.00", day="2026-11-20")],
             source="earnings", now=NOW)
    e = env_of()
    s = build(store, j, monkeypatch, e)
    assert alert(s)                               # off: alert stays
    e2 = dict(e, **{AJ.REWARD_AGGREGATE_ENV: "REPORT"})
    s = build(store, j, monkeypatch, e2)
    a = s["reward_aggregate"]
    assert D(a["residual_usd"]) == 0 and a["within_tolerance"] is True
    assert a["paid_not_yet_cashed_usd"] == "3.00"
    assert a["alert_cleared"] is False and alert(s)
    s = build(store, j, monkeypatch,
              dict(e, **{AJ.REWARD_AGGREGATE_ENV: "CLEAR"}))
    assert s["reward_aggregate"]["alert_cleared"] is True and not alert(s)


def test_aggregate_clear_keeps_the_alert_outside_tolerance(
        store, tmp_path, monkeypatch):
    j = with_paid(journal(tmp_path, rows()))
    AJ.apply_env_transfer_classify(j, now=NOW, env=env_of())
    s = build(store, j, monkeypatch,
              dict(env_of(), **{AJ.REWARD_AGGREGATE_ENV: "CLEAR"}))
    a = s["reward_aggregate"]
    assert a["residual_usd"] == "0.82" and a["within_tolerance"] is False
    assert alert(s) == ["REWARD_TRANSFER_ATTRIBUTION_OPEN:0.82"]
