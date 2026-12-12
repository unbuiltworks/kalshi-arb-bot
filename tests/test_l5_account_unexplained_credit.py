"""Owner-pinned UNEXPLAINED_VENUE_CREDIT for the 0.82 transfers-minus-PAID
residual. Offline; synthetic figures mirroring 25.92 / 25.10 / 0.82."""
from __future__ import annotations

import json
from decimal import Decimal as D

from src import l5_account_journal as AJ

from tests.test_l5_account_journal import (  # noqa: F401
    M1, NOW, cash, earning, journal, store)
from tests.test_l5_account_transfer_classify import (
    alert, build, env_of, rows, with_paid)


def uvc_env(amount="0.82", pin=None, **over):
    e = [dict({"amount_usd": amount, "class": AJ.UNEXPLAINED_CLASS,
               "basis": AJ.UNEXPLAINED_BASIS, "as_of": "t"}, **over)]
    return (json.dumps(e), pin if pin is not None
            else AJ.apply_list_sha256(e))


def setup(tmp_path, extra=()):
    j = with_paid(journal(tmp_path, rows(extra)))
    assert AJ.apply_env_transfer_classify(
        j, now=NOW, env=env_of())["status"] == "APPLIED"
    return j


def closing_for(store, j, monkeypatch):
    s = build(store, j, monkeypatch, env_of())
    c = s["reconciliation"]["cash"]
    assert c["evaluated"], c
    return c["expected_closing_usd"][0]


def go(store, j, monkeypatch, cfg, closing=None, **kw):
    if closing is None:
        closing = closing_for(store, j, monkeypatch)
    return build(store, j, monkeypatch, env_of(), closing_cash=closing,
                 unexplained_credit=cfg, **kw)


FIG = ("trading", "incentives", "conservative", "headroom", "net_pnl_usd",
       "strategy_pnl", "external_cash_flows", "cash_flows_by_class",
       "balance_based")


def test_accepts_the_exact_residual(store, tmp_path, monkeypatch):
    j = setup(tmp_path)
    closing = closing_for(store, j, monkeypatch)
    before = build(store, j, monkeypatch, env_of(), closing_cash=closing)
    assert alert(before) == ["REWARD_TRANSFER_ATTRIBUTION_OPEN:0.82"]
    sink = {}
    s = go(store, j, monkeypatch, uvc_env(), closing, ledger_sink=sink)
    u = s["unexplained_venue_credit"]
    assert u["status"] == "APPLIED"
    assert u["unexplained_venue_credit_usd"] == "0.82"
    assert alert(s) == []
    assert sink["uvc"]["residual_usd"] == "0.82"
    for k in FIG:                     # nothing a lane acts on moves
        assert s[k] == before[k], k
    assert s["reconciliation"]["cash"] == before["reconciliation"]["cash"]
    assert s["reconciliation"]["reasons"] == \
        before["reconciliation"]["reasons"]


def test_refuses_mismatch_negative_and_bad_pin(store, tmp_path, monkeypatch):
    j = setup(tmp_path)
    for cfg, why in (
            (uvc_env("0.80"), "UNEXPLAINED_CREDIT_RESIDUAL_MISMATCH"),
            (uvc_env("-0.82"),
             "UNEXPLAINED_CREDIT_AMOUNT_NOT_A_POSITIVE_CREDIT"),
            (uvc_env(pin="0" * 64), "UNEXPLAINED_CREDIT_SHA256_MISMATCH"),
            ((uvc_env()[0], ""),
             "UNEXPLAINED_CREDIT_NEEDS_BOTH_ENTRY_AND_SHA256"),
            (uvc_env(**{"class": "REWARD"}),
             "UNEXPLAINED_CREDIT_CLASS_OR_BASIS_UNKNOWN")):
        s = go(store, j, monkeypatch, cfg)
        u = s["unexplained_venue_credit"]
        assert u["status"] == "REFUSED" and u["reason"] == why, (cfg, u)
        assert u["unexplained_venue_credit_usd"] == "0"
        assert alert(s) == ["REWARD_TRANSFER_ATTRIBUTION_OPEN:0.82"]


def test_refuses_a_shortfall_residual(store, tmp_path, monkeypatch):
    j = setup(tmp_path)
    j.ingest([earning(M1 + "q", "PAID", "1.64", day="2026-11-16")],
             source="earnings", now=NOW)                # paid > transfers
    s = go(store, j, monkeypatch, uvc_env("-0.82"))
    assert s["unexplained_venue_credit"]["status"] == "REFUSED"
    s = go(store, j, monkeypatch, uvc_env("0.82"))
    assert s["unexplained_venue_credit"]["reason"] == \
        "UNEXPLAINED_CREDIT_RESIDUAL_NOT_POSITIVE"
    assert alert(s) == ["REWARD_TRANSFER_ATTRIBUTION_OPEN:-0.82"]


def test_refuses_when_cash_identity_shows_a_discrepancy(
        store, tmp_path, monkeypatch):
    j = setup(tmp_path)
    c = build(store, j, monkeypatch, env_of())["reconciliation"]["cash"]
    closing = str(D(c["expected_closing_usd"][1]) + D("0.50"))
    s = go(store, j, monkeypatch, uvc_env(), closing)
    u = s["unexplained_venue_credit"]
    assert u["reason"] == "UNEXPLAINED_CREDIT_CASH_IDENTITY_DISCREPANCY"
    assert "REWARD_TRANSFER_ATTRIBUTION_OPEN:0.82" in \
        s["reconciliation"]["alerts"]
    assert any(a.startswith("CASH_SURPLUS_NOT_CREDITED")
               for a in s["reconciliation"]["alerts"])
    s = go(store, j, monkeypatch, uvc_env(), closing=None,
           equity_baseline={"state": "ON",
                            "refusal": "EQUITY_NE_BUYING_POWER_PLUS_MATCHED"})
    assert s["unexplained_venue_credit"]["reason"] == \
        "UNEXPLAINED_CREDIT_EQUITY_BASELINE_DISCREPANCY"


def test_alert_returns_when_the_residual_changes(store, tmp_path,
                                                 monkeypatch):
    j = setup(tmp_path, [cash("TRANSFER", "1.00", "t5",
                              t="2026-11-24T10:00:00Z")])
    s = go(store, j, monkeypatch, uvc_env())
    assert s["unexplained_venue_credit"]["reason"] == \
        "UNEXPLAINED_CREDIT_RESIDUAL_MISMATCH"
    assert alert(s) == ["REWARD_TRANSFER_ATTRIBUTION_OPEN:1.82"]


def test_default_off_unchanged(store, tmp_path, monkeypatch):
    j = setup(tmp_path)
    a = build(store, j, monkeypatch, env_of())
    b = go(store, j, monkeypatch, None, closing=a["reconciliation"]["cash"]
           .get("closing_cash_usd"))
    assert "unexplained_venue_credit" not in a
    assert "unexplained_venue_credit" not in b
    assert AJ.unexplained_credit_from_env({}) is None


def test_helper_prints_a_pin_that_verifies():
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "scripts/l5_unexplained_credit_pin.py"],
                         capture_output=True, text=True, check=True).stdout
    kv = dict(ln.split("=", 1) for ln in out.strip().splitlines())
    raw, pin = kv[AJ.UNEXPLAINED_CREDIT_ENV], kv[AJ.UNEXPLAINED_CREDIT_SHA_ENV]
    assert AJ.apply_list_sha256(json.loads(raw)) == pin
    assert json.loads(raw)[0]["amount_usd"] == "0.82"
