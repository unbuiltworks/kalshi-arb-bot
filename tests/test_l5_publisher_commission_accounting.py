"""A sibling lane's commission is counted EXACTLY ONCE by the account ledger.

THE INCIDENT (live 2026-12-15, cpc-btc-updown-5m-2026-12-15-1910z). The
5-minute lane crossed DOWN 0.5 at 0.39; the venue's terminal order row
stated a commission of 0.0100. `attest_other_strategy_cost` booked quantity
x price only, so the market was retired at -0.20500 while the venue's fills
say -0.21500, and the account journal turned the cent into an unexpected
reserve row (BOOKED_TOO_OPTIMISTIC -0.01).

Everything here is offline: a real InventoryStore in a temp dir, the real
attestation and settlement writers, the real journal and snapshot builder,
venue rows shaped as the production feed sends them. No order ids, balances
or account data: every id below is synthetic.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_account_journal as AJ
from src import l5_live_execution as LX
from src import l5_venue_basis as VB

from tests.test_l5_venue_cost_attestation import fill

M1910 = "cpc-btc-updown-5m-2026-12-15-1910z"
M1840 = "cpc-btc-updown-5m-2026-12-15-1840z"
M1640 = "cpc-btc-updown-5m-2026-12-15-1640z"
MX = "cpc-btc-updown-5m-2026-12-15-1700z"
DAY = "2026-12-15"
NOW = dt.datetime(2026, 12, 15, 23, 0, tzinfo=dt.timezone.utc)
ABSENT = object()

#: (id, side, qty, own price, commission on the venue's ORDER ROW,
#:  fee on OUR side of the ACTIVITY trade, taker?)
W1910 = [("A1", "UP", "1.5", "0.52", "0.0000", "0", False),
         ("A2", "DOWN", "0.5", "0.46", "0.0000", "0", False),
         ("A3", "DOWN", "0.5", "0.39", "0.0100", "0.01", True)]
#: C103 18:40Z: maker only, 1.5/1.5 for 1.455
W1840 = [("B1", "UP", "1.5", "0.49", "0.0000", "0", False),
         ("B2", "DOWN", "1.5", "0.48", "0.0000", "0", False)]
#: C102-like: a crossing fill too small for a whole cent (0.0013)
W1640 = [("C1", "UP", "0.5", "0.60", "0.0000", "0", False),
         ("C2", "DOWN", "0.44", "0.36", "0.0000", "0", False),
         ("C3", "DOWN", "0.06", "0.27", "0.0000", "0", True)]


def order_row(market, side, qty, own, commission):
    wire = D(own) if side == "UP" else D(1) - D(own)
    row = {"marketSlug": market, "state": "ORDER_STATE_FILLED",
           "quantity": qty, "cumQuantity": qty, "leavesQuantity": "0",
           "avgPx": {"value": str(wire)}}
    if commission is not ABSENT:
        row["commissionNotionalTotalCollected"] = {"value": commission}
    return row


def activity(market, window, t="2026-12-15T19:12:00Z"):
    """The account-scoped activity rows of a window, as production sends
    them; a taker fill carries OUR execution as the aggressor's."""
    rows = []
    for vid, side, qty, own, _c, fee, taker in window:
        r = fill(market, side, qty, own, "T-" + vid, vid, t=t, fee=fee)
        if taker:
            tr = r["trade"]
            tr["isAggressor"] = True
            tr["aggressorExecution"], tr["passiveExecution"] = \
                tr["passiveExecution"], tr["aggressorExecution"]
        rows.append(r)
    return rows


@pytest.fixture()
def store(tmp_path):
    s = LX.InventoryStore(str(tmp_path / "inv.json"))
    for k in ("realized_attributed", "realized_unattributed",
              "realized_today"):
        s.state[k] = "0"
    s.state["accounting_rebase_log"] = [{"t": "2026-12-15T00:30:00+00:00",
                                         "attributed": "0",
                                         "unattributed": "0"}]
    s.state["cash_anchor"] = {"at_read_utc": "2026-12-15T00:00:00Z",
                              "at_read_balance": "100"}
    return s


def book(s, market, window, yes, *, netted=False, t=None):
    """Adopt at the $1 bound, attest from the lane's fills and OUR order
    reads, settle through the one writer. Returns (attest, settled)."""
    gross = {"UP": D(0), "DOWN": D(0)}
    for _v, side, qty, *_ in window:
        gross[side] += D(qty)
    if netted:
        net = gross["UP"] - gross["DOWN"]
        held = {"%s|%s" % (market, "UP" if net > 0 else "DOWN"):
                str(abs(net))}
    else:
        held = {"%s|%s" % (market, sd): str(q) for sd, q in gross.items()
                if q}
    s.adopt_venue_position(market, held, why="test")
    fills = [{"venue_order_id": v, "side": side, "filled_qty": qty,
              "price": own} for v, side, qty, own, *_ in window]
    rows = {v: order_row(market, side, qty, own, c)
            for v, side, qty, own, c, *_ in window}
    att = s.attest_other_strategy_cost(
        market, fills, rows, source="BTC5M_LEDGER_FILLS_CONFIRMED_BY_VENUE_"
                                    "ORDER_READS",
        activity=({"ok": True, "rows": activity(market, window), "pages": 1,
                   "by": "END_OF_FEED"} if netted else None))
    assert att["attested"] is True, att
    out = s.retire_settled_market(
        market, yes_value=D(yes),
        resolution={"source": "VENUE_SETTLEMENT_PX", "market": market,
                    "yes_value": yes})
    assert out["retired"] is True, out
    s.state["retired_markets"][market]["t"] = t or (
        "%sT%s:%s:00+00:00" % (DAY, market[-5:-3], market[-3:-1]))
    s.save()
    return att, out


def journal(tmp_path, rows, name="j"):
    j = AJ.Journal(str(tmp_path / name))
    j.ingest(rows, now=NOW)
    j.note_pass(complete=True, started_at=NOW, ended="eof", pages=1)
    return j


def ledger(s, j):
    corr = AJ.active_corrections(j.corrections, None, ())
    return AJ.market_ledger(s.state, AJ.rows_by_market(j.current()),
                            feed_complete=True, now=NOW, corrections=corr)


def snap(s, j, closing):
    life = s.realized_today()
    return AJ.build_snapshot(
        now=NOW, sequence=1, state=s.state, journal=j, lifetime_booked=life,
        utc_day=DAY, utc_day_realized=life, ceiling="85", daily_halt="50",
        portfolio_drawdown={"state": "OFF"}, equity_baseline={"state": "OFF"},
        closing_cash=closing, cash_age_s=5.0, order_holds="0",
        venue_positions={}, ledger_unresolved=0, journal_age_s=10.0,
        full_pass_age_s=10.0)


def cmp_of(ml, market):
    return [e for e in ml["entries"] if e["market"] == market][0][
        "comparison"]


# ------------------------------------------------------- the 19:10Z window

@pytest.mark.parametrize("netted", [False, True], ids=["per_side", "netted"])
def test_1910z_is_booked_fee_inclusive_and_agrees_with_the_venue(
        store, tmp_path, netted):
    att, out = book(store, M1910, W1910, "0", netted=netted)
    # the fills alone, as before; the venue-stated cent inside the cost once
    assert D(out["up_cost"]) == D("0.780")
    assert D(out["dn_cost"]) == D("0.435")          # 0.425 fills + 0.01 fee
    assert D(out["cost_total"]) == D("1.215")
    assert D(out["settlement_pnl"]) == D("-0.21500")
    assert D(out["fees_usd_in_settlement_pnl"]) == D("0.01")
    assert "INSIDE the cost" in out["labels"]
    assert "not in settlement_pnl" in out["labels"]     # rebates only
    assert att["legs"]["DOWN"]["cost"] == str(D("0.5") * D("0.46")
                                              + D("0.5") * D("0.39"))
    assert D(att["commission"]["fees_usd_in_cost"]) == D("0.01")
    assert att["commission"]["orders_by_basis"] == {"VENUE_STATED": 3}
    row = store.state["retired_markets"][M1910]
    assert D(row["settlement_pnl"]) == D("-0.21500")
    assert D(row["fees_usd"]) == D("0.01")
    assert row["fees_in_settlement_pnl"] is True
    assert store.realized_today() == D("-0.215")

    j = journal(tmp_path, activity(M1910, W1910))
    ml = ledger(store, j)
    c = cmp_of(ml, M1910)
    assert c["class"] == VB.AGREES
    assert c["venue_pnl"] == D("-0.215") and c["difference"] == 0
    assert ml["items"] == [] and ml["pending"] == []
    assert ml["unverified"] == [] and ml["unquantified"] == []

    s = snap(store, j, closing="99.785")
    # the count the lane's reserve allowlist compares: unchanged, zero
    assert s["reserve"]["items"] == 0
    assert D(s["reserve"]["unresolved_usd"]) == 0
    assert D(s["trading"]["ledger_booked_lifetime_usd"]) == D("-0.215")
    assert D(s["trading"]["realized_trading_pnl_usd"]) == D("-0.215")
    # the informational fee line shows the cent and is NOT subtracted again
    assert D(s["trading"]["fees_usd"]) == D("0.01")
    assert D(s["conservative"]["lifetime_usd"]) == D("-0.215")
    assert D(s["trading"]["utc_day_realized_usd"]) == D("-0.215")
    assert D(s["headroom"]["lifetime_usd"]) == D("85") - D("0.215")
    assert D(s["headroom"]["daily_usd"]) == D("50") - D("0.215")
    # venue cash: opening 100 - cost 1.205 - fee 0.01 + payout 1.00
    assert s["reconciliation"]["cash"]["evaluated"] is True
    assert D(s["reconciliation"]["cash"]["shortfall_usd"]) == 0


def legacy_row(s, market, pnl):
    """The row as the release before this one wrote it for 19:10Z."""
    s.state["retired_markets"][market]["settlement_pnl"] = pnl
    s.state["retired_markets"][market].pop("fees_usd", None)
    s.state["retired_markets"][market].pop("fees_in_settlement_pnl", None)
    for k in ("realized_attributed", "realized_today"):
        s.state[k] = pnl
    s.save()


def result(market, usd, cid="res-1910"):
    return {"id": cid, "kind": AJ.RESULT, "market": market,
            "result_usd": usd, "who": "owner", "why": "venue fills",
            "when_utc": "2026-12-15T20:00:00Z",
            "evidence": ["venue trade rows"]}


def test_a_fee_exclusive_booking_is_still_reserved_never_hidden(
        store, tmp_path):
    """The protection is intact: a row booked WITHOUT the fee (the release
    before this one) is still one cent too optimistic and still reserved."""
    book(store, M1910, W1910, "0")
    legacy_row(store, M1910, "-0.20500")
    j = journal(tmp_path, activity(M1910, W1910))
    ml = ledger(store, j)
    assert [(i["market"], i["usd"], i["reason"]) for i in ml["items"]] == [
        (M1910, D("-0.01"), VB.BOOKED_TOO_OPTIMISTIC)]
    s = snap(store, j, closing="99.785")
    assert s["reserve"]["items"] == 1
    assert D(s["conservative"]["lifetime_usd"]) == D("-0.215")


def test_the_already_corrected_legacy_row_is_not_lowered_twice(
        store, tmp_path):
    """19:10Z as it stands after the owner's RESULT correction: the stored
    row stays -0.20500 (history is never rewritten), the correction carries
    the cent, the reserve row is gone and the total is -0.21500 once."""
    book(store, M1910, W1910, "0")
    legacy_row(store, M1910, "-0.20500")
    j = journal(tmp_path, activity(M1910, W1910))
    j.append_correction(result(M1910, "-0.21500"))
    ml = ledger(store, j)
    assert ml["items"] == [] and ml["corrections_pending"] == []
    assert ml["corrections_usd"] == D("-0.01")
    s = snap(store, j, closing="99.785")
    assert s["reserve"]["items"] == 0
    assert D(s["trading"]["ledger_booked_lifetime_usd"]) == D("-0.205")
    assert D(s["trading"]["corrections_booked_usd"]) == D("-0.01")
    assert D(s["conservative"]["lifetime_usd"]) == D("-0.215")
    assert D(s["trading"]["utc_day_realized_usd"]) == D("-0.215")


def test_a_result_correction_on_a_fee_inclusive_row_adds_nothing(
        store, tmp_path):
    """A market booked fee-inclusive by this release that ALSO carries a
    RESULT correction to the same figure: delta 0, counted once."""
    book(store, M1910, W1910, "0")
    j = journal(tmp_path, activity(M1910, W1910))
    j.append_correction(result(M1910, "-0.21500"))
    ml = ledger(store, j)
    assert ml["items"] == [] and ml["corrections_usd"] == 0
    s = snap(store, j, closing="99.785")
    assert s["reserve"]["items"] == 0
    assert D(s["conservative"]["lifetime_usd"]) == D("-0.215")
    assert D(s["trading"]["utc_day_realized_usd"]) == D("-0.215")


# ------------------------------------------------- zero-fee maker windows

@pytest.mark.parametrize("zero", ["0", "0.0000"])
def test_a_maker_only_window_is_booked_exactly_as_before(store, tmp_path,
                                                         zero):
    w = [(v, sd, q, px, zero, fee, tk) for v, sd, q, px, _c, fee, tk in W1840]
    att, out = book(store, M1840, w, "1")
    # byte for byte what quantity x price alone gives
    assert store.state["retired_markets"][M1840]["cost_total"] == str(
        D("1.5") * D("0.49") + D("1.5") * D("0.48")) == "1.455"
    assert out["up_cost"] == "0.735" and out["dn_cost"] == "0.720"
    assert out["settlement_pnl"] == "0.045"
    assert "commission" not in att
    assert "fees_usd_in_settlement_pnl" not in out
    row = store.state["retired_markets"][M1840]
    assert "fees_usd" not in row and "fees_in_settlement_pnl" not in row
    assert out["labels"].endswith("are their own lines elsewhere and are "
                                  "not in settlement_pnl.")
    j = journal(tmp_path, activity(M1840, w, t="2026-12-15T18:42:00Z"))
    ml = ledger(store, j)
    assert cmp_of(ml, M1840)["class"] == VB.AGREES
    assert ml["items"] == [] and ml["pending"] == []


def test_a_maker_rebate_is_a_credit_beside_the_row_not_inside_it(
        store, tmp_path):
    w = [("B1", "UP", "1.5", "0.49", "-0.0100", "-0.01", False),
         ("B2", "DOWN", "1.5", "0.48", "0.0000", "0", False)]
    att, out = book(store, M1840, w, "1")
    assert out["settlement_pnl"] == "0.045"            # unchanged
    assert D(att["commission"]["fees_usd_in_cost"]) == 0
    assert D(att["commission"]["venue_credit_usd_not_in_cost"]) == D("0.01")
    ml = ledger(store, journal(tmp_path, activity(M1840, w)))
    # the venue is one cent BETTER: pending, never credited, no reserve
    assert ml["items"] == []
    assert [(p["market"], p["usd"]) for p in ml["pending"]] == [
        (M1840, D("0.01"))]


# --------------------------------------------- fractional taker (C102-like)

def test_a_taker_fill_too_small_for_a_cent_changes_nothing(store, tmp_path):
    att, out = book(store, M1640, W1640, "0")
    fills_only = D("0.5") * D("0.60") + D("0.44") * D("0.36") \
        + D("0.06") * D("0.27")
    assert out["cost_total"] == str(fills_only)
    assert D(out["settlement_pnl"]) == D("0.50") - fills_only
    assert "commission" not in att
    ml = ledger(store, journal(tmp_path, activity(M1640, W1640)))
    assert cmp_of(ml, M1640)["class"] == VB.AGREES
    assert ml["items"] == [] and ml["pending"] == []


# ------------------------------------------------------------- rounding

#: qty, own price, formula at 0.11 (4dp), whole cents the venue charges,
#: the rounded-UP bound booked when the order row states nothing
ROUNDING = [("0.18", "0.45", "0.0049", "0.00", "0.01"),
            ("0.20", "0.35", "0.0050", "0.00", "0.01"),
            ("0.20", "0.35", "0.0050", "0.01", "0.01"),
            ("0.50", "0.39", "0.0131", "0.01", "0.02"),
            ("0.96", "0.39", "0.0251", "0.03", "0.03")]


def rounding_window(qty, px, order_commission, activity_fee):
    return [("R1", "UP", qty, "0.50", "0.0000", "0", False),
            ("R2", "DOWN", qty, px, order_commission, activity_fee, True)]


@pytest.mark.parametrize("qty,px,formula,cents,bound", ROUNDING)
def test_the_formula_and_the_rounded_up_bound(qty, px, formula, cents, bound):
    raw = D("0.11") * D(qty) * D(px) * (1 - D(px))
    assert raw.quantize(D("0.0001")) == D(formula)
    assert LX.unstated_commission_bound(D(qty), D(px)) == D(bound)
    assert D(bound) >= D(cents)            # never below a whole-cent charge


@pytest.mark.parametrize("qty,px,formula,cents,bound", ROUNDING)
def test_a_stated_commission_is_booked_as_stated_and_agrees(
        store, tmp_path, qty, px, formula, cents, bound):
    w = rounding_window(qty, px, cents, cents)
    att, out = book(store, MX, w, "1")
    fills_only = D(qty) * D("0.50") + D(qty) * D(px)
    assert D(out["cost_total"]) == fills_only + D(cents)
    assert D(out["settlement_pnl"]) == D(qty) - fills_only - D(cents)
    ml = ledger(store, journal(tmp_path, activity(MX, w)))
    assert cmp_of(ml, MX)["class"] == VB.AGREES
    assert ml["items"] == [] and ml["pending"] == []


@pytest.mark.parametrize("qty,px,formula,cents,bound", ROUNDING)
def test_an_unstated_commission_is_booked_at_the_bound_never_better(
        store, tmp_path, qty, px, formula, cents, bound):
    w = rounding_window(qty, px, ABSENT, cents)
    w[0] = ("R1", "UP", qty, "0.50", "0.0000", "0", False)
    att, out = book(store, MX, w, "1")
    fills_only = D(qty) * D("0.50") + D(qty) * D(px)
    assert D(out["cost_total"]) == fills_only + D(bound)
    assert att["commission"]["orders_by_basis"] == {
        "UNSTATED_FORMULA_BOUND_ROUNDED_UP": 1, "VENUE_STATED": 1}
    ml = ledger(store, journal(tmp_path, activity(MX, w)))
    c = cmp_of(ml, MX)
    # booked <= venue: never a reserve row; a bound above the venue's
    # charge is PENDING (reported, not credited)
    assert ml["items"] == []
    assert c["difference"] == D(bound) - D(cents)
    assert [p["usd"] for p in ml["pending"]] == (
        [] if D(bound) == D(cents) else [D(bound) - D(cents)])


@pytest.mark.parametrize("order_c,act_fee,usd", [
    ("0.0000", "0.01", "-0.01"),      # order row says 0, the fills say 0.01
    ("0.0100", "0.02", "-0.01"),      # order row understates
    ("0.0100", "0.0131", "-0.0031"),  # the fills charge the unrounded fee
])
def test_a_venue_disagreement_surfaces_as_a_reserve_row(
        store, tmp_path, order_c, act_fee, usd):
    """The order row and the venue's own fills disagree: NOT hidden. The
    booking keeps the order row's figure and the difference is reserved."""
    w = rounding_window("0.50", "0.39", order_c, act_fee)
    book(store, MX, w, "1")
    ml = ledger(store, journal(tmp_path, activity(MX, w)))
    assert [(i["market"], i["usd"], i["reason"]) for i in ml["items"]] == [
        (MX, D(usd), VB.BOOKED_TOO_OPTIMISTIC)]
    assert ml["pending"] == []


def test_an_order_row_that_overstates_is_pending_not_credited(
        store, tmp_path):
    w = rounding_window("0.50", "0.39", "0.0200", "0.01")
    book(store, MX, w, "1")
    ml = ledger(store, journal(tmp_path, activity(MX, w)))
    assert ml["items"] == []
    assert [(p["market"], p["usd"], p["reason"]) for p in ml["pending"]] == [
        (MX, D("0.01"), VB.BOOKED_MORE_PESSIMISTIC)]


@pytest.mark.parametrize("raw,want", [
    ({"value": "0.0100"}, ("0.0100", "0", "VENUE_STATED")),
    ({"value": "0"}, ("0", "0", "VENUE_STATED")),
    ("0.0300", ("0.0300", "0", "VENUE_STATED")),
    ({"value": "-0.0100"}, ("0", "0.0100", "VENUE_STATED_CREDIT_NOT_IN_COST")),
    (ABSENT, ("0.02", "0", "UNSTATED_FORMULA_BOUND_ROUNDED_UP")),
    ({}, ("0.02", "0", "UNSTATED_FORMULA_BOUND_ROUNDED_UP")),
    ({"value": "n/a"}, ("0.02", "0", "UNSTATED_FORMULA_BOUND_ROUNDED_UP")),
    ({"value": "NaN"}, ("0.02", "0", "UNSTATED_FORMULA_BOUND_ROUNDED_UP")),
    ({"value": "Infinity"}, ("0.02", "0",
                             "UNSTATED_FORMULA_BOUND_ROUNDED_UP")),
])
def test_the_commission_rule(raw, want):
    row = {} if raw is ABSENT else {"commissionNotionalTotalCollected": raw}
    got = LX.sibling_order_commission(row, D("0.5"), D("0.39"))
    assert (got["in_cost"], got["credit"], got["basis"]) == (
        D(want[0]), D(want[1]), want[2])


def test_a_refused_attestation_books_no_commission(store):
    """A miss writes nothing at all: the bound stays, fee or no fee."""
    store.adopt_venue_position(M1910, {"%s|DOWN" % M1910: "0.5"}, why="t")
    before = json.dumps(store.state["leg_cost"], sort_keys=True)
    row = order_row(M1910, "DOWN", "0.4", "0.39", "0.0100")
    got = store.attest_other_strategy_cost(
        M1910, [{"venue_order_id": "A3", "side": "DOWN", "filled_qty": "0.5",
                 "price": "0.39"}], {"A3": row}, source="T")
    assert got["attested"] is False
    assert got["reason"] == "VENUE_QUANTITY_DISAGREES"
    assert json.dumps(store.state["leg_cost"], sort_keys=True) == before


# ------------------------------------------- fee-free history, byte for byte

HERE = os.path.dirname(__file__)
INCIDENTS = os.path.join(HERE, "fixtures",
                         "l5_btc5m_held_bound_incidents_20261204.json")
GOLDEN = os.path.join(HERE, "fixtures",
                      "l5_publisher_commission_fee_free_golden_95ef05e4f.json")


def replay(tmp_path, zero):
    """The 2026-12-04 production windows (all maker, no fee) through the
    attestation and the settlement writer, in one ledger. The text of every
    booked figure, with the wall-clock stamps removed."""
    d = json.load(open(INCIDENTS))
    s = LX.InventoryStore(str(tmp_path / ("replay-%s.json" % len(zero))))
    for k in ("realized_unattributed", "realized_attributed",
              "realized_today"):
        s.state[k] = "0"
    out = {"markets": {}}
    for inc in d["incidents"]:
        mk = inc["market"]
        gross = {"UP": D(0), "DOWN": D(0)}
        fills, rows = [], {}
        for vid, sd, q, own, _t in inc["orders"]:
            gross[sd] += D(q)
            fills.append({"venue_order_id": vid, "side": sd,
                          "filled_qty": q, "price": own})
            wire = D(own) if sd == "UP" else D(1) - D(own)
            rows[vid] = {"id": vid, "marketSlug": mk,
                         "state": "ORDER_STATE_FILLED", "quantity": q,
                         "cumQuantity": q, "leavesQuantity": "0",
                         "avgPx": {"value": str(wire)},
                         "commissionNotionalTotalCollected": {"value": zero}}
        s.adopt_venue_position(mk, {"%s|%s" % (mk, sd): str(q)
                                    for sd, q in gross.items() if q},
                               why="replay")
        got = s.attest_other_strategy_cost(mk, fills, rows, source="REPLAY")
        assert got["attested"] is True, got
        lc = {k: v for k, v in s.state["leg_cost"].items()
              if k.startswith(mk)}
        r = s.retire_settled_market(
            mk, yes_value=D(inc["yes_value"]),
            resolution={"source": "VENUE_SETTLEMENT_PX", "market": mk,
                        "yes_value": inc["yes_value"]})
        assert r["retired"] is True, r
        row = dict(s.state["retired_markets"][mk])
        row.pop("t"), row.pop("booked_at")
        att = dict(s.state["other_strategy_cost_attested"][mk])
        att.pop("t")
        out["markets"][mk] = {
            "leg_cost": lc, "retired_row": row, "attested": att,
            "settled": {k: v for k, v in r.items() if k != "labels"},
            "labels": r["labels"]}
    out["realized_attributed"] = s.state["realized_attributed"]
    out["realized_today"] = s.state["realized_today"]
    return out


@pytest.mark.parametrize("zero", ["0", "0.0000"])
def test_fee_free_history_is_byte_identical_to_the_deployed_release(
        tmp_path, zero):
    """GOLDEN: this same replay run on 95ef05e4f (the release before the
    fix), commission stated "0". Every booked string must be unchanged,
    however the venue writes its zero."""
    golden = open(GOLDEN).read()
    got = json.dumps(replay(tmp_path, zero), indent=1, sort_keys=True) + "\n"
    assert got == golden
    assert json.loads(golden)["realized_attributed"] == "0.159500"
    assert len(json.loads(golden)["markets"]) == 21
