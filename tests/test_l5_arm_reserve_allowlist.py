"""Owner-pinned reserve allowlist for arming (default OFF).

RESERVED is accepted only for exactly the pinned historical 0150z -0.16
item; everything else fails closed with a named reason; with the flag off
the gates are byte-for-byte the strict RECONCILED behaviour; headroom is
never changed."""
import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_account_snapshot as SNAP
from src import l5_arm_reserve_allowlist as RA
from src import l5_btc5m_runner as R

import test_l5_btc5m_runner as TR

NOW = dt.datetime(2026, 12, 12, 12, 0, 0, tzinfo=dt.timezone.utc)
CID = "btc5m-campaign-20261212-test"
MKT = "cpc-btc-updown-5m-2026-11-16-0150z"
EVID = "5274b79845dcb8084fa7a50670a35e3b96639bc8fd69ad742948cad86065cfe7"
ITEM = {"market": MKT, "reason": "SETTLEMENT_UNKNOWN_WORST_CASE",
        "usd": "-0.16", "evidence_sha256": EVID}


def allowlist(**over):
    a = {"schema": RA.SCHEMA, "campaign_id": CID,
         "issued_utc": "2026-12-12T00:00:00Z",
         "expires_utc": "2026-12-15T00:00:00Z",
         "cap_usd": "0.25", "total_usd": "-0.16",
         "items": [dict(ITEM)]}
    a.update(over)
    return a


def env(a=None, pin=None, cid=CID):
    a = allowlist() if a is None else a
    return {RA.ALLOWLIST_ENV: json.dumps(a),
            RA.SHA256_ENV: RA.canonical_sha256(a) if pin is None else pin,
            RA.CAMPAIGN_ENV: cid}


def snapshot(*, status="RESERVED", reasons=(), alerts=(), rows=None,
             reserve="-0.16", items=None, by_reason=None, now=NOW,
             realized="-70", ceiling="100", daily="50", unq=0):
    rows = [{"market": MKT, "usd": "-0.16",
             "reason": "SETTLEMENT_UNKNOWN_WORST_CASE"}] if rows is None \
        else rows
    life = D(realized) + D(reserve)
    h_life = D(ceiling) + life
    s = {"schema": SNAP.SCHEMA, "sequence": 7,
         "as_of_utc": (now - dt.timedelta(seconds=2)).isoformat(),
         "limits": {"cumulative_loss_ceiling_usd": ceiling},
         "trading": {"realized_trading_pnl_usd": realized},
         "reserve": {"unresolved_usd": reserve,
                     "items": len(rows) if items is None else items,
                     "by_reason": by_reason if by_reason is not None else {
                         "SETTLEMENT_UNKNOWN_WORST_CASE": {
                             "n": len(rows), "usd": reserve}},
                     "largest": rows, "unquantified_markets": unq},
         "conservative": {"lifetime_usd": str(life)},
         "headroom": {"lifetime_usd": str(h_life), "daily_usd": daily,
                      "new_exposure_usd": str(min(h_life, D(daily)))},
         "reconciliation": {"status": status, "reasons": list(reasons),
                            "alerts": list(alerts)}}
    return {"account_risk": {SNAP.BLOCK_KEY: SNAP.seal(s)}}


def gate(doc, e):
    return R.prearm_headroom_gate(url="http://x", now=NOW,
                                  fetch=lambda u: doc, env=e)


# ------------------------------------------------------------ acceptance

def test_accepts_exactly_the_allowlisted_016_state():
    out = gate(snapshot(), env())
    assert out["verdict"] == "ARM_OK", out
    assert out["reserve_allowlist"]["ok"] is True
    # headroom unchanged: the reserve stays deducted (100 - 70.16)
    assert out["lifetime_headroom_usd"] == "29.84"
    assert out["unresolved_reserve_usd"] == "-0.16"


def test_headroom_figures_identical_to_the_shared_reader():
    doc = snapshot()
    v = SNAP.evaluate(doc, now=NOW, max_age_s=R.RISK_MAX_AGE_S)
    out = gate(doc, env())
    for k in ("headroom_usd", "lifetime_headroom_usd",
              "conservative_lifetime_usd", "unresolved_reserve_usd"):
        assert out[k] == v[k]


def test_no_headroom_still_refuses_under_the_allowlist():
    out = gate(snapshot(realized="-99.90"), env())
    assert out["verdict"] == "REFUSE"
    assert out["reason"].startswith("ACCOUNT_SNAPSHOT:NO_HEADROOM")


# ------------------------------------------------------------ refusals

def _refuse(doc, e, reason):
    out = gate(doc, e)
    assert out["verdict"] == "REFUSE", out
    assert out["reason"] == "ACCOUNT_SNAPSHOT:RESERVE_ALLOWLIST:" + reason
    assert out["latch_written"] is False


def test_refuses_extra_item():
    rows = [{"market": MKT, "usd": "-0.16",
             "reason": "SETTLEMENT_UNKNOWN_WORST_CASE"},
            {"market": "cpc-btc-updown-5m-2026-12-01-0100z", "usd": "-0.05",
             "reason": "SETTLEMENT_UNKNOWN_WORST_CASE"}]
    _refuse(snapshot(rows=rows, reserve="-0.21"), env(),
            "ITEM_COUNT_MISMATCH")


def test_refuses_unlisted_item_in_place_of_the_listed_one():
    rows = [{"market": "cpc-btc-updown-5m-2026-12-01-0100z", "usd": "-0.16",
             "reason": "SETTLEMENT_UNKNOWN_WORST_CASE"}]
    _refuse(snapshot(rows=rows), env(), "ITEM_NOT_ALLOWLISTED")


def test_refuses_changed_usd():
    rows = [{"market": MKT, "usd": "-0.17",
             "reason": "SETTLEMENT_UNKNOWN_WORST_CASE"}]
    _refuse(snapshot(rows=rows, reserve="-0.17"), env(), "ITEM_USD_MISMATCH")


def test_refuses_changed_reason():
    rows = [{"market": MKT, "usd": "-0.16", "reason": "SOMETHING_ELSE"}]
    _refuse(snapshot(rows=rows, by_reason={"SOMETHING_ELSE": {
        "n": 1, "usd": "-0.16"}}), env(), "ITEM_REASON_MISMATCH")


def test_refuses_evidence_mismatch_when_the_row_carries_one():
    rows = [{"market": MKT, "usd": "-0.16", "evidence_sha256": "0" * 64,
             "reason": "SETTLEMENT_UNKNOWN_WORST_CASE"}]
    _refuse(snapshot(rows=rows), env(), "ITEM_EVIDENCE_MISMATCH")


def test_refuses_alert_present():
    _refuse(snapshot(alerts=["REWARD_TRANSFER_ATTRIBUTION_OPEN:0.02"]),
            env(), "ALERTS_PRESENT")


def test_refuses_reason_present():
    # the shared reader refuses UNRECONCILED itself; a RESERVED snapshot
    # that nonetheless lists a reason is refused by the allowlist
    _refuse(snapshot(reasons=["CASH_UNREADABLE"]), env(), "REASONS_PRESENT")


def test_unreconciled_refuses_before_the_allowlist():
    out = gate(snapshot(status="UNRECONCILED", reasons=["X"]), env())
    assert out["reason"] == "ACCOUNT_SNAPSHOT:RECONCILIATION_UNRECONCILED"


def test_refuses_expired():
    _refuse(snapshot(), env(allowlist(issued_utc="2026-12-05T00:00:00Z",
                                      expires_utc="2026-12-12T00:00:00Z")),
            "EXPIRED")


def test_refuses_validity_over_seven_days():
    _refuse(snapshot(), env(allowlist(expires_utc="2026-12-19T00:00:01Z")),
            "VALIDITY_OVER_7_DAYS")


def test_refuses_wrong_campaign():
    _refuse(snapshot(), env(cid="btc5m-campaign-other"), "WRONG_CAMPAIGN")
    _refuse(snapshot(), env(cid=""), "WRONG_CAMPAIGN")


@pytest.mark.parametrize("pin,reason", [
    ("", "PIN_NOT_SET"), ("zz", "PIN_NOT_SET"),
    ("0" * 64, "PIN_MISMATCH")])
def test_refuses_bad_pin(pin, reason):
    _refuse(snapshot(), env(pin=pin), reason)


def test_refuses_edited_document_under_the_old_pin():
    e = env()
    a = allowlist(items=[dict(ITEM, usd="-0.20")], total_usd="-0.20")
    e[RA.ALLOWLIST_ENV] = json.dumps(a)
    _refuse(snapshot(), e, "PIN_MISMATCH")


def test_refuses_cap_exceeded():
    _refuse(snapshot(), env(allowlist(cap_usd="0.10")), "CAP_EXCEEDED")
    _refuse(snapshot(), env(allowlist(cap_usd="0.30")), "CAP_OUT_OF_BOUNDS")


def test_refuses_snapshot_total_not_the_allowlist_total():
    _refuse(snapshot(reserve="-0.20", by_reason={
        "SETTLEMENT_UNKNOWN_WORST_CASE": {"n": 1, "usd": "-0.20"}}),
        env(), "RESERVE_TOTAL_MISMATCH")


def test_refuses_extra_by_reason_bucket():
    _refuse(snapshot(by_reason={
        "SETTLEMENT_UNKNOWN_WORST_CASE": {"n": 1, "usd": "-0.16"},
        "CASH_SHORTFALL": {"n": 1, "usd": "-0.01"}}), env(),
        "BY_REASON_MISMATCH")


def test_refuses_unquantified_and_missing_fields():
    _refuse(snapshot(unq=1), env(), "UNQUANTIFIED_PRESENT")
    _refuse(snapshot(rows=[{"market": MKT, "usd": "-0.16"}]), env(),
            "SNAPSHOT_ROW_FIELD_MISSING")
    a = allowlist(items=[{k: v for k, v in ITEM.items()
                          if k != "evidence_sha256"}])
    _refuse(snapshot(), env(a), "ITEM_FIELDS")


def test_refuses_unreadable_allowlist_and_snapshot():
    e = env()
    e[RA.ALLOWLIST_ENV] = "{not json"
    _refuse(snapshot(), e, "UNREADABLE")
    assert RA.check(None, now=NOW, campaign_id=CID, env=env())[
        "reason"] == "RESERVE_ALLOWLIST:SNAPSHOT_UNREADABLE"


def test_refuses_a_recent_market():
    a = allowlist(items=[dict(ITEM, market="cpc-btc-updown-5m-2026-12-11-2358z")])
    _refuse(snapshot(), env(a), "ITEM_NOT_HISTORICAL")


# ------------------------------------------------------------ flag off

def test_flag_off_is_strict_reconciled():
    out = gate(snapshot(), {})
    assert out["verdict"] == "REFUSE"
    assert out["reason"] == "ACCOUNT_SNAPSHOT:RECONCILIATION_RESERVED"
    assert "reserve_allowlist" not in out
    ok = gate(snapshot(status="RECONCILED", reserve="0", rows=[],
                       by_reason={}), {})
    assert ok["verdict"] == "ARM_OK"


def test_reconciled_never_consults_the_allowlist():
    e = env(pin="0" * 64)          # a broken allowlist is irrelevant here
    ok = gate(snapshot(status="RECONCILED", reserve="0", rows=[],
                       by_reason={}), e)
    assert ok["verdict"] == "ARM_OK" and "reserve_allowlist" not in ok


# ------------------------------------------------------------ in campaign

def _risk_doc_with(snap_doc, now):
    d = TR.risk_doc()
    d["account_risk"][SNAP.BLOCK_KEY] = snap_doc["account_risk"][
        SNAP.BLOCK_KEY]
    return d


def _risk(monkeypatch, snap_doc, e):
    for k in (RA.ALLOWLIST_ENV, RA.SHA256_ENV, RA.CAMPAIGN_ENV):
        monkeypatch.delenv(k, raising=False)
    for k, v in e.items():
        monkeypatch.setenv(k, v)
    d = _risk_doc_with(snap_doc, TR.NOW)
    return R.account_risk(url="http://15m/registry", now=TR.NOW,
                          own_unaccounted=D(0), fetch=lambda u: d)


#: the runner fixture's clock is 2026-11-12, so its pinned item is older
MKT_OLD = "cpc-btc-updown-5m-2026-11-10-0150z"
ROW_OLD = {"market": MKT_OLD, "usd": "-0.16",
           "reason": "SETTLEMENT_UNKNOWN_WORST_CASE"}


def _tr_env(**over):
    a = allowlist(issued_utc="2026-11-12T00:00:00Z",
                  expires_utc="2026-11-13T00:00:00Z",
                  items=[dict(ITEM, market=MKT_OLD)], **over)
    return env(a)


def _snap_old(**kw):
    kw.setdefault("rows", [dict(ROW_OLD)])
    return snapshot(now=TR.NOW, **kw)


def test_in_campaign_flag_off_unchanged(monkeypatch):
    base = R.account_risk(url="http://15m/registry", now=TR.NOW,
                          own_unaccounted=D(0),
                          fetch=lambda u: TR.risk_doc())
    got = _risk(monkeypatch, snapshot(now=TR.NOW), {})
    assert got["ok"] is True and base["ok"] is True
    assert got["loss_room_usd"] == base["loss_room_usd"]
    assert "reserve_allowlist" not in got


def test_in_campaign_recheck_passes_and_room_unchanged(monkeypatch):
    base = _risk(monkeypatch, _snap_old(), {})
    got = _risk(monkeypatch, _snap_old(), _tr_env())
    assert got["ok"] is True, got
    assert got["loss_room_usd"] == base["loss_room_usd"]
    assert got["reserve_allowlist"]["ok"] is True


def test_in_campaign_recheck_halts_new_submissions(monkeypatch):
    rows = [dict(ROW_OLD),
            {"market": "cpc-btc-updown-5m-2026-11-12-1400z", "usd": "-0.05",
             "reason": "SETTLEMENT_UNKNOWN_WORST_CASE"}]
    got = _risk(monkeypatch, _snap_old(rows=rows, reserve="-0.21"),
                _tr_env())
    assert got["ok"] is False
    assert got["reason"] == ("ACCOUNT_SNAPSHOT:RESERVE_ALLOWLIST:"
                             "ITEM_COUNT_MISMATCH")
    got = _risk(monkeypatch, _snap_old(alerts=["A"]), _tr_env())
    assert got["reason"] == "ACCOUNT_SNAPSHOT:RESERVE_ALLOWLIST:ALERTS_PRESENT"


def test_in_campaign_recheck_refuses_missing_snapshot(monkeypatch):
    for k, v in _tr_env().items():
        monkeypatch.setenv(k, v)
    got = R.account_risk(url="http://15m/registry", now=TR.NOW,
                         own_unaccounted=D(0), fetch=lambda u: TR.risk_doc())
    assert got["ok"] is False
    assert got["reason"] == "ACCOUNT_SNAPSHOT:NOT_PUBLISHED"


def test_template_and_pin_helper_agree():
    import os
    import subprocess
    import sys
    here = os.path.join(os.path.dirname(__file__), "..", "analysis", "l5",
                        "btc5m", "profit_lock", "reserve_allowlist")
    out = subprocess.run(
        [sys.executable, os.path.join(here, "pin.py"), "--campaign-id", CID,
         "--issued", "2026-12-12T00:00:00Z",
         "--expires", "2026-12-15T00:00:00Z"],
        capture_output=True, text=True, check=True).stdout.splitlines()
    raw = out[0].split("=", 1)[1]
    pin = out[1].split("=", 1)[1]
    e = {RA.ALLOWLIST_ENV: raw, RA.SHA256_ENV: pin, RA.CAMPAIGN_ENV: CID}
    assert gate(snapshot(), e)["verdict"] == "ARM_OK"
    assert json.loads(raw)["items"] == [ITEM]
