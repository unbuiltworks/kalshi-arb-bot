"""OFFLINE dry-run reconciliation of the shared account through the account
journal's own snapshot builder. READS A JSON FILE AND WRITES JSON. It makes
no network request, opens no production ledger and writes no journal outside
a temporary directory it deletes.

    python scripts/l5_account_journal_dry_run.py \
        analysis/l5/account_journal/dry_run_inputs_2026-12-07.json

WHY IT IS BUILT THIS WAY. The only venue data available offline are log
lines of two deployed read-only runs: totals per class of row, and forty of
the sixty per-market differences. The venue rows themselves were never
printed. So the journal here holds NO events; each difference the logs name
is entered as an audited RESERVE entry (a per-market one where the row was
logged, one group entry for the unlisted remainder and one for the BTC5m
lane's own attested figure) and the snapshot is built by the production
function. Every entry carries the log line it came from.

THESE ENTRIES ARE STAND-INS FOR THIS DRY RUN ONLY and must never be written
to a production corrections log: in production the journal holds the venue
rows and computes the same differences itself, so entering them as well
would count them twice.
"""
from __future__ import annotations

import datetime as dt
import json
import shutil
import sys
import tempfile
from decimal import Decimal as D
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import l5_account_journal as AJ      # noqa: E402
from src import l5_account_snapshot as SNAP   # noqa: E402

AS_OF = dt.datetime(2026, 12, 7, 17, 33, 24, tzinfo=dt.timezone.utc)
WHO = "dry-run (offline, not a production entry)"


def run(inputs: Dict[str, Any]) -> Dict[str, Any]:
    led, vb = inputs["ledger"], inputs["venue_basis"]
    act, rew, ven = inputs["activities"], inputs["rewards"], inputs["venue"]
    src = inputs["sources"]
    rows: List[Dict[str, Any]] = []

    def row(group, item, usd, treatment, source, n=1, note=None):
        rows.append({"group": group, "item": item, "rows": n,
                     "usd": None if usd is None else str(usd),
                     "treatment": treatment, "source": source, "note": note})

    tmp = tempfile.mkdtemp(prefix="l5-account-dry-run-")
    try:
        j = AJ.Journal(tmp)
        when = AS_OF.isoformat()
        down = [r for r in vb["largest_differences"]
                if D(r["difference_usd"]) < 0]
        up = [r for r in vb["largest_differences"]
              if D(r["difference_usd"]) > 0]
        row("LEDGER", "booked lifetime since the 2026-11-16 re-anchor",
            D(led["lifetime_realized_usd"]), "REALIZED_TRADING",
            led["source"], n=led["results_since_rebase_markets"])
        for r in down:
            j.append_correction({
                "id": "dry-" + r["market"], "kind": AJ.RESERVE_KIND,
                "market": r["market"], "amount_usd": r["difference_usd"],
                "utc_day": "historical", "who": WHO, "when_utc": when,
                "why": "venue fills worse than the booking (%s)" % r["class"],
                "evidence": [src["VENUE_BASIS"]]})
            row("VENUE_DOWNWARD", r["market"], D(r["difference_usd"]),
                "RESERVE", "VENUE_BASIS largest_differences",
                note="%s booked %s venue %s" % (
                    r["class"], r["booked_usd"], r["venue_usd"]))
        rest_down = D(vb["downward_adjustment_usd"]) - sum(
            (D(r["difference_usd"]) for r in down), D(0))
        n_rest = vb["differences_total"] - len(vb["largest_differences"])
        j.append_correction({
            "id": "dry-venue-downward-unlisted", "kind": AJ.RESERVE_KIND,
            "amount_usd": str(rest_down), "utc_day": "historical",
            "who": WHO, "when_utc": when,
            "why": "downward differences of the rows the log did not list",
            "evidence": [src["VENUE_BASIS"]]})
        row("VENUE_DOWNWARD", "unlisted rows (group)", rest_down, "RESERVE",
            "VENUE_BASIS downward_adjustment_usd less the listed rows",
            n=n_rest, note="rows not in the log; at most %d markets" % n_rest)
        lane = D(inputs["btc5m_lane_attested"][
            "btc5m_lifetime_losses_added_usd"])
        j.append_correction({
            "id": "dry-btc5m-lane-attested", "kind": AJ.RESERVE_KIND,
            "amount_usd": str(lane), "utc_day": "historical", "who": WHO,
            "when_utc": when,
            "why": "BTC5m lane's settled losses the ledger has not booked",
            "evidence": [src["BTC5M_LANE"]]})
        row("LANE_ATTESTED", "BTC5m settled losses not in the ledger (group)",
            lane, "RESERVE", "BTC5M_LANE",
            note="per-market rows are on the lane's volume, not read")
        for r in up:
            row("VENUE_UPWARD", r["market"], D(r["difference_usd"]),
                "PENDING_NOT_CREDITED", "VENUE_BASIS largest_differences",
                note="%s booked %s venue %s" % (
                    r["class"], r["booked_usd"], r["venue_usd"]))
        rest_up = D(vb["upward_difference_pending_usd"]) - sum(
            (D(r["difference_usd"]) for r in up), D(0))
        row("VENUE_UPWARD", "unlisted rows (group)", rest_up,
            "PENDING_NOT_CREDITED",
            "VENUE_BASIS upward_difference_pending_usd less the listed rows",
            n=n_rest)
        for reason, n in sorted(vb["incomplete_by_reason"].items()):
            row("VENUE_INCOMPLETE", reason, None,
                "RESERVE_AT_WORST_CASE_WHEN_ROWS_ARE_READ"
                if reason == "SETTLEMENT_VALUE_UNKNOWN"
                else "LEDGER_BOOKING_STANDS_OR_REFUSES_IF_UNBOOKED",
                "VENUE_BASIS incomplete_by_reason", n=n,
                note="no figure offline: the fills were not logged")
        for g in act["cash_groups"]:
            row("EXTERNAL_CASH", g["venue_type"], D(g["usd"]),
                AJ.CLASS_OF.get(g["category"], AJ.UNKNOWN), act["source"],
                n=g["rows"],
                note=g.get("note") or "group: amounts per row not logged")
        row("REWARDS", "earnings PAID", D(rew["paid"]["usd"]),
            "INCENTIVE_ATTRIBUTION", rew["source"], n=rew["paid"]["rows"])
        row("REWARDS", "earnings SKIPPED", D(rew["skipped"]["usd"]),
            "NOT_MONEY", rew["source"], n=rew["skipped"]["rows"])
        row("FEES", "taker fees charged (inside trading)",
            -D(act["fees"]["taker_fees_charged_usd"]), "INSIDE_TRADING_ONCE",
            act["source"])
        row("FEES", "maker rebates per fill (inside trading)",
            D(act["fees"]["maker_rebates_credited_usd"]),
            "INSIDE_TRADING_ONCE", act["source"])

        state = {"retired_markets": {},
                 "accounting_rebase_log": [{"t": led["rebased_at_utc"]}],
                 "cash_anchor": {"at_read_utc": led["cash_read_utc"],
                                 "at_read_balance":
                                     led["cash_anchor_balance_usd"]}}
        snap = AJ.build_snapshot(
            now=AS_OF, sequence=0, state=state, journal=j,
            lifetime_booked=led["lifetime_realized_usd"],
            utc_day=led["utc_day"],
            utc_day_realized=led["utc_day_realized_usd"],
            ceiling=led["cumulative_loss_ceiling_usd"],
            daily_halt=led["daily_halt_usd"],
            portfolio_drawdown=led["portfolio_drawdown"],
            equity_baseline=led["equity_baseline"],
            closing_cash=ven["buying_power_usd"], cash_age_s=None,
            order_holds=ven["resting_buy_notional_usd"], venue_positions={},
            ledger_unresolved=0, journal_age_s=None, full_pass_age_s=None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # ---- the cash identity, as far as the logged groups allow
    opening = D(led["cash_anchor_balance_usd"])
    closing = D(ven["buying_power_usd"])
    booked = D(led["lifetime_realized_usd"])
    cons = D(snap["conservative"]["lifetime_usd"])
    groups = {g["category"]: D(g["usd"]) for g in act["cash_groups"]}
    non_deposit = sum((v for k, v in groups.items() if k != AJ.DEPOSIT), D(0))
    lifetime_in = sum(groups.values(), D(0))
    paid = D(rew["paid"]["usd"])
    cash = {
        "since_anchor": {
            "opening_cash_usd": str(opening),
            "opening_at_utc": led["cash_read_utc"],
            "closing_cash_usd": str(closing),
            "change_usd": str(closing - opening),
            "booked_trading_usd": str(booked),
            "external_inflows_needed_to_close_on_booked_usd":
                str(closing - opening - booked),
            "external_inflows_needed_to_close_on_conservative_usd":
                str(closing - opening - cons),
            "non_deposit_inflows_whole_feed_usd": str(non_deposit),
            "residual_usd": None,
            "status": "OPEN",
            "why": ("the %d non-trade rows' times and amounts were never "
                    "logged, so what arrived after the anchor is unknown; "
                    "the identity closes on the booked figure only if "
                    "exactly the first amount came in after the anchor"
                    % sum(g["rows"] for g in act["cash_groups"]))},
        "whole_feed": {
            "external_inflows_usd": str(lifetime_in),
            "closing_cash_usd": str(closing),
            "implied_net_trading_usd": str(closing - lifetime_in),
            "note": ("transfers taken as inflows (the signed sum of the "
                     "venue's amount field); pre-anchor trading is not "
                     "re-opened and is not in any gate")},
        "incentives": {
            "rewards_paid_per_earnings_usd": str(paid),
            "transfer_rows_usd": str(groups[AJ.TRANSFER]),
            "rewards_confirmed_usd": str(min(paid, groups[AJ.TRANSFER])),
            "transfers_not_explained_by_paid_rewards_usd":
                str(groups[AJ.TRANSFER] - paid)}}
    missing = {
        "rows_missing_offline": [
            "the %d ACTIVITY_TYPE_TRANSFER rows (time, signed amount, "
            "status, transactionId)" % 14,
            "the 4 ACTIVITY_TYPE_ACCOUNT_DEPOSIT, 3 "
            "ACTIVITY_TYPE_REFERRAL_BONUS and 1 "
            "ACTIVITY_TYPE_TAKER_FEE_REBATE rows (same fields)",
            "the 5,732 trade rows and 706 resolution rows (the journal's "
            "per-market results, incl. the 20 unlisted differences and the "
            "30 + 16 venue-incomplete markets)",
            "the 220 earnings rows (id, program, market, status, amount)",
            "the BTC5m lane's per-market settled history (its own volume)"],
        "get_only_run_needed": (
            "one deployment of the account service at the publisher "
            "candidate with L5_ACCOUNT_JOURNAL=PUBLISH and submission "
            "disabled: GET /v1/portfolio/activities to its eof (about 323 "
            "pages at the existing pace) and one GET "
            "/v1/incentives/earnings, written only to the journal "
            "directory on its own volume. No order route, no ledger "
            "write. NOT RUN: needs the owner's approval for that SHA.")}
    # ---- the correction dry run, as far as the logged rows allow
    listed = [dict(r) for r in vb["largest_differences"]]
    c_rows = []
    for r in sorted(listed, key=lambda r: r["market"]):
        diff = D(r["difference_usd"])
        c_rows.append({
            "market": r["market"], "class": r["class"],
            "booked_usd": r.get("booked_usd"), "venue_usd": r.get("venue_usd"),
            "difference_usd": str(diff),
            "direction": "DOWNWARD" if diff < 0 else "UPWARD",
            "now": ("RESERVED_AGAINST_THE_CEILING" if diff < 0
                    else "PENDING_NOT_CREDITED"),
            "independently_verified": False})
    assert len({r["market"] for r in c_rows}) == len(c_rows)
    l_down = sum((D(r["difference_usd"]) for r in c_rows
                  if r["direction"] == "DOWNWARD"), D(0))
    l_up = sum((D(r["difference_usd"]) for r in c_rows
                if r["direction"] == "UPWARD"), D(0))
    t_down, t_up = (D(vb["downward_adjustment_usd"]),
                    D(vb["upward_difference_pending_usd"]))
    lane_add = D(inputs["btc5m_lane_attested"][
        "btc5m_lifetime_losses_added_usd"])
    corrections = {
        "rows": c_rows, "listed_markets": len(c_rows),
        "differences_total": vb["differences_total"],
        "unlisted_markets": vb["differences_total"] - len(c_rows),
        "listed_downward_usd": str(l_down), "listed_upward_usd": str(l_up),
        "unlisted_downward_usd": str(t_down - l_down),
        "unlisted_upward_usd": str(t_up - l_up),
        "total_downward_usd": str(t_down), "total_upward_usd": str(t_up),
        "net_if_every_row_were_booked_usd": str(t_down + t_up),
        "btc5m_lane_component": {
            "usd": str(lane_add),
            "re_read": ("l5-btc5m-live deployment f290c20c, "
                        "L5_BTC5M_BLOCKED 2026-12-06T22:36:39Z, risk."
                        "btc5m_lifetime_losses_added_usd = -3.04 with "
                        "basis_complete true (37 markets in full, 205 at "
                        "their gap to the booking, 283 inside the cash "
                        "anchor)"),
            "per_market": None,
            "why_not_per_market": (
                "the line carries the total and the counts, not the "
                "markets; the lane's settled history is on its own volume "
                "and no endpoint serves it"),
            "overlap_with_venue_rows_usd": {
                "at_most": str(-(t_down - l_down)),
                "why": ("no LISTED downward row is one of the lane's own "
                        "markets, so any double count is inside the "
                        "unlisted rows")}},
        "identity": {
            "ledger_booked_usd": str(booked),
            "plus_downward_usd": str(t_down),
            "plus_btc5m_lane_usd": str(lane_add),
            "conservative_usd": str(booked + t_down + lane_add),
            "if_upward_were_verified_and_booked_usd":
                str(booked + t_down + lane_add + t_up),
            "labels": ("the last figure is NOT available: no upward row "
                       "is verified, none is booked, and none adds "
                       "headroom")},
        "existing_paths": {
            "BOOKED_TOO_OPTIMISTIC / BOOKED_MORE_PESSIMISTIC": (
                "src/l5_venue_superset_correction.py: a shipped manifest "
                "of exact figures, INSPECT against a detached copy, then "
                "APPLY only with the manifest's sha256 as approval "
                "(the store's attest_retired_market_cost)"),
            "UNBOOKED": (
                "the ledger holds no row for the market. The path the "
                "report names per row (l5_venue_basis.correction_path) is "
                "printed by the live diff; offline the rows carry no path")},
        "status": "NOT_VERIFIED",
        "what_verifies_it": (
            "a completed journal pass: the publisher then emits "
            "L5_ACCOUNT_JOURNAL_CORRECTION_DIFF with EVERY market (the 20 "
            "unlisted ones included), its existing path, and the sha256 "
            "the owner approves. Until then nothing is booked and no "
            "headroom is claimed.")}
    sports_today = D(led["cumulative_loss_ceiling_usd"]) + booked
    proposals = {
        "lifetime_basis": {
            "before": {
                "btc5m_lane": {"lifetime_usd": str(cons),
                               "headroom_usd": str(D(led[
                                   "cumulative_loss_ceiling_usd"]) + cons)},
                "sports_lane": {
                    "lifetime_usd": str(booked),
                    "headroom_usd": str(sports_today),
                    "note": ("the ledger figure plus only its own open "
                             "marks; it reads neither the venue rows nor "
                             "the BTC5m lane's figure")}},
            "after_with_L5_ACCOUNT_SNAPSHOT": {
                "both_lanes": {
                    "lifetime_usd": snap["conservative"]["lifetime_usd"],
                    "headroom_usd": snap["headroom"]["lifetime_usd"]},
                "also_reserved_once_rows_are_read": (
                    "the worst case of the 30 markets whose settlement "
                    "value is unknown, fresh unbooked losses, and any "
                    "cash the identity cannot explain: each can only "
                    "lower the figure")},
            "ceiling_usd": led["cumulative_loss_ceiling_usd"],
            "default": "OFF"},
        "equity_baseline_net_of_cash_flows": {
            "before": {"room_usd": led["equity_baseline"]["room_usd"],
                       "refusal": led["equity_baseline"]["refusal"]},
            "after": {"room_usd": led["equity_baseline"]["room_usd"],
                      "refusal": led["equity_baseline"]["refusal"]},
            "note": ("no money has moved since this baseline, so the two "
                     "are equal today. They differ only after a transfer: "
                     "before, the baseline refuses "
                     "(EQUITY_TRANSFERS_NOT_ESTABLISHED); after, it is "
                     "measured net of the classified rows"),
            "switch": AJ.EQUITY_NET_OF_FLOWS_ENV, "default": "OFF"},
        "drawdown_gate": {
            "before": {"sports_lane": "gated by portfolio_drawdown.room_usd",
                       "btc5m_lane": "not gated by it"},
            "after_with_L5_ACCOUNT_SNAPSHOT": (
                "both lanes: headroom.new_exposure_usd is the least of "
                "lifetime, daily, drawdown and equity"),
            "room_usd": led["portfolio_drawdown"]["room_usd"],
            "default": "OFF"}}
    return {"as_of_utc": AS_OF.isoformat(), "rows": rows, "snapshot": snap,
            "cash_identity": cash, "missing": missing,
            "corrections_dry_run": corrections, "proposals": proposals,
            "result": {
                "realized_trading_pnl_usd":
                    snap["trading"]["realized_trading_pnl_usd"],
                "unresolved_reserve_usd": snap["reserve"]["unresolved_usd"],
                "conservative_lifetime_usd":
                    snap["conservative"]["lifetime_usd"],
                "cumulative_loss_ceiling_usd":
                    snap["limits"]["cumulative_loss_ceiling_usd"],
                "lifetime_headroom_usd": snap["headroom"]["lifetime_usd"],
                "upward_pending_not_credited_usd":
                    vb["upward_difference_pending_usd"],
                "reconciliation_status": snap["reconciliation"]["status"],
                "reconciliation_reasons": snap["reconciliation"]["reasons"],
                "reader_verdict": SNAP.evaluate(snap, now=AS_OF)}}


def main(argv: List[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    out = run(json.loads(Path(argv[1]).read_text()))
    text = json.dumps(out, indent=1, default=str)
    if len(argv) > 2:
        Path(argv[2]).write_text(text + "\n")
    for r in out["rows"]:
        print("%-16s %-52s %5s %12s  %s" % (
            r["group"], str(r["item"])[:52], r["rows"],
            "" if r["usd"] is None else r["usd"], r["treatment"]))
    print(json.dumps(out["result"], indent=1, default=str))
    print(json.dumps(out["cash_identity"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
