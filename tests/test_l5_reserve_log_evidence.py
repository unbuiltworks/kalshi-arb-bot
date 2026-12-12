from decimal import Decimal as D

import src.l5_account_journal as AJ


def _ml():
    return {"items": [
        {"market": "cpc-btc-updown-5m-2026-11-16-0150z", "usd": D("-0.16"),
         "reason": "SETTLEMENT_UNKNOWN_WORST_CASE",
         "held": {"up_qty": "0", "dn_qty": "2", "cost": "0.16", "fees": "0"},
         "evidence_sha256": "ab" * 32},
        {"market": "aec-x-2026-11-30", "usd": D("-0.004"),
         "reason": "BOOKED_TOO_OPTIMISTIC", "booked_usd": D("-0.1"),
         "venue_usd": D("-0.104")}]}


def test_default_off_rows_unchanged():
    rows = [r for ln in AJ.reserve_log_lines(_ml(), env={})
            for r in ln["rows"]]
    for r in rows:
        assert "evidence_sha256" not in r and "booked_usd" not in r
        assert "venue_usd" not in r


def test_on_adds_report_only_fields():
    env = {AJ.RESERVE_LOG_EVIDENCE_ENV: "1"}
    rows = {r["market"]: r for ln in AJ.reserve_log_lines(_ml(), env=env)
            for r in ln["rows"]}
    assert rows["cpc-btc-updown-5m-2026-11-16-0150z"]["evidence_sha256"] \
        == "ab" * 32
    b = rows["aec-x-2026-11-30"]
    assert b["booked_usd"] == "-0.1" and b["venue_usd"] == "-0.104"
    assert "evidence_sha256" not in b


def test_settlement_evidence_sha_matches_settle_path_hash():
    entry = {"market": "m", "result": {
        "up_qty": D("2"), "dn_qty": D("0"), "cost": D("0.16"),
        "fees": D("0"), "fills": 1, "sells": 0, "fill_ids": ["f1"]}}
    a = AJ.settlement_evidence(entry)["sha256"]
    assert a == AJ.settlement_evidence(dict(entry))["sha256"] and len(a) == 64
