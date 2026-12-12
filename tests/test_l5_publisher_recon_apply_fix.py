"""The two whole-list refusals of the 2026-12-12 16:08Z boot (ca198fdc):

1. APPLY_MARKET_NOT_SETTLED on an UNBOOKED matched pair with no venue
   resolution row (the venue never resolves a netted-flat book);
2. SETTLE_VENUE_ROW_UNREADABLE on a resolution row carrying a non-0/1
   number under an outcome key (inferred: the underlying's price in the
   nested `market` object of a BTC up/down resolution row)."""
from __future__ import annotations

from decimal import Decimal as D

from src import l5_account_journal as AJ
from src import l5_venue_basis_report as VBR
from tests.test_l5_account_journal import (  # noqa: F401  (fixture)
    M2, M3, NOW, base_rows, journal, resolution, store)
from tests.test_l5_account_correction_apply import entry, env as lower_env
from tests.test_l5_account_settlement_evidence import (
    RES_T, go, senv, sentry)


def ub(result="-0.30", cid="u1"):
    return dict(entry(cid, M2, result), from_booked_usd="UNBOOKED")


def lower(j, store, e, **kw):
    return AJ.apply_env_corrections(j, store.state, now=NOW, env=e, **kw)


# ------------------------------------------- 1. UNBOOKED flat matched pair

def test_exact_failing_shape_unbooked_flat_pair_now_applies(store, tmp_path):
    # M2: UP 2 @0.60 + DOWN 2 @0.55, never booked, NO resolution row
    j = journal(tmp_path)
    b = {x["market"]: x for x in VBR.build(
        store.state, AJ.rows_by_market(j.current()), feed_complete=True,
        started_at=NOW)["entries"]}[M2]
    assert b["venue_resolution"]["state"] == "ABSENT"
    assert b["result"]["yes_value"] is None
    assert b["result"]["outcome_independent"] is True
    assert b["comparison"]["venue_pnl"] == D("-0.30")
    out = lower(j, store, lower_env([ub()]), open_markets_known=True)
    assert out["status"] == "APPLIED", out
    assert out["appended"] == ["u1"]


def test_flat_pair_still_held_or_unknown_still_refuses(store, tmp_path):
    j = journal(tmp_path)
    assert lower(j, store, lower_env([ub()]), open_markets_known=True,
                 open_markets=[M2])["reason"] == "APPLY_MARKET_NOT_SETTLED"
    assert lower(j, store, lower_env([ub()]))["reason"] \
        == "APPLY_OPEN_POSITIONS_UNKNOWN"
    assert lower(j, store, lower_env([ub("-0.50")]),
                 open_markets_known=True)["reason"] \
        == "APPLY_UNBOOKED_NOT_VENUE_RESULT"
    assert j.corrections == []


def test_settled_helper_exception_is_opt_in_and_narrow(store, tmp_path):
    j = journal(tmp_path)
    b = {x["market"]: x for x in VBR.build(
        store.state, AJ.rows_by_market(j.current()), feed_complete=True,
        started_at=NOW)["entries"]}
    e2 = b[M2]
    # the default (RAISE path) keeps the strict rule
    assert AJ._settled(e2, store.state, set()) is False
    assert AJ._settled(e2, store.state, set(), flat_matched_ok=True) is True
    # single-sided, outcome unknown: never
    assert AJ._settled(b[M3], store.state, set(),
                       flat_matched_ok=True) is False
    # a matched pair with unequal quantities, or not independent: never
    for bad in ({"outcome_independent": False},
                {"dn_qty": D("1")}, {"pnl": None}):
        e = dict(e2, result=dict(e2["result"], **bad))
        assert AJ._settled(e, store.state, set(),
                           flat_matched_ok=True) is False


# --------------------------------------- 2. non-0/1 under an outcome key

def _m3_row(**market):
    #: realized matching neither outcome keeps M3 a worst case
    row = resolution(M3, RES_T, "5")
    row["positionResolution"]["market"] = dict(
        {"slug": M3, "feeCoefficient": "0"}, **market)
    return row


def _m3_top(**kw):
    #: outcome keys at the positionResolution level (not under `market`)
    row = _m3_row()
    row["positionResolution"].update(kw)
    return row


def _settle(store, tmp_path, row, win="YES", name="j"):
    j = journal(tmp_path, rows=base_rows() + [row], name=name)
    out = go(j, store, senv([sentry(win=win)]))
    if out.get("reason") != "SETTLE_EVIDENCE_SHA256_MISMATCH":
        return out, j
    good = sentry(win=win, ev=out["evidence_sha256"],
                  result=out["exact_result_usd"])
    return go(j, store, senv([good])), j


def test_underlying_price_under_outcome_key_is_ignored(store, tmp_path):
    for i, v in enumerate(("78915.74", {"value": "78915.74",
                                        "currency": "USD"}, "-1", 2)):
        out, _ = _settle(store, tmp_path,
                         _m3_row(settlementPrice=v), name="p%d" % i)
        assert out["status"] == "APPLIED", (v, out)


def test_contradictory_or_unreadable_rows_still_refuse(store, tmp_path):
    for i, v in enumerate(("0.5", "OUTCOME_SIDE_YES", "abc",
                           {"value": "1", "currency": "EUR"})):
        out, j = _settle(store, tmp_path, _m3_top(settlementPx=v),
                         name="b%d" % i)
        assert out["reason"] == "SETTLE_VENUE_ROW_UNREADABLE", (v, out)
        assert j.corrections == []
    # a stated 0/1 that disagrees with the owner's outcome
    out, j = _settle(store, tmp_path, _m3_top(settlementPx="0"), name="d")
    assert out["reason"] == "SETTLE_OUTCOME_DISAGREES_WITH_VENUE_ROW", out
    out, _ = _settle(store, tmp_path, _m3_top(settlementPx="1.0000"),
                     name="a")
    assert out["status"] == "APPLIED", out


def test_stated_outcome_classification():
    f, bad = VBR._stated_outcome({"settlementPx": "1",
                                  "market": {"settlementPrice": "91000.5"}})
    assert (f, bad) == ([D(1)], False)
    assert VBR._stated_outcome({"yes_value": "0.4"})[1] is True


def test_diag_is_default_off_and_carries_no_values(monkeypatch, capsys):
    body = {"settlementPx": "91000.5",
            "market": {"settlementPrice": "0.5421"}, "marketSlug": "cpc-x"}
    monkeypatch.delenv(VBR.OUTCOME_DIAG_ENV, raising=False)
    VBR._stated_outcome(body)
    assert "L5_VENUE_OUTCOME_DIAG" not in capsys.readouterr().out
    monkeypatch.setenv(VBR.OUTCOME_DIAG_ENV, "REPORT")
    VBR._stated_outcome(body)
    out = capsys.readouterr().out
    assert "L5_VENUE_OUTCOME_DIAG" in out
    assert "market.settlementPrice=IGNORED_MARKET_METADATA:str" in out
    assert "settlementPx=NOT_AN_OUTCOME:str" in out
    assert "91000" not in out and "0.5421" not in out and "cpc-x" not in out


# ------------------------- 3. XRP: price in (0, 1) under the nested market

def test_xrp_shaped_market_metadata_price_is_ignored(store, tmp_path):
    out, _ = _settle(store, tmp_path, _m3_row(
        settlementPrice="0.5421", settlementPx=0.5421,
        yesValue={"value": "0.5421", "currency": "USD"}), name="x")
    assert out["status"] == "APPLIED", out
    f, bad = VBR._stated_outcome({"positionResolution": {
        "market": {"settlementPrice": "0.5421",
                   "market": {"yes_value": "0.3"}}}})
    assert (f, bad) == ([], False)
    # top-level 0.5 still BAD; a stated 0 beside metadata still counted
    assert VBR._stated_outcome({"settlementPx": "0.5"})[1] is True
    assert VBR._stated_outcome({"positionResolution": {
        "settlementPx": "0", "market": {"settlementPrice": "0.54"}}}) \
        == ([D(0)], False)


def test_unreadable_refusal_emits_value_free_diag(store, tmp_path, capsys):
    out, _ = _settle(store, tmp_path, _m3_top(
        settlementPx="0.5", market={"slug": M3,
                                     "settlementPrice": "0.5421"}), name="u")
    assert out["reason"] == "SETTLE_VENUE_ROW_UNREADABLE", out
    lines = [x for x in capsys.readouterr().out.splitlines()
             if x.startswith("L5_SETTLE_VENUE_ROW_UNREADABLE_DIAG")]
    assert len(lines) == 1, lines
    ln = lines[0]
    assert "market=%s" % M3 in ln
    assert "settlementPx=BAD:str" in ln
    assert "market.settlementPrice=IGNORED_MARKET_METADATA:str" in ln
    assert "0.5" not in ln.replace(M3, "")
    assert str(out.get("id", "@@none@@")) not in ln
