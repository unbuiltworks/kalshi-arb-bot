"""Reward calibration: venue reward rows over the bot's own THEORETICAL
reward estimates, by competition (and programme). READ-ONLY.

Engine flag PMUS_RN1_REWARD_CALIBRATION (see src/pmus_sports_two_sided.py).
Nothing here places, cancels or blocks an order, and nothing here changes a
setting: the ratio it reports is evidence for the owner, who sets
PMUS_RN1_REWARD_CALIBRATION_TABLE. It is never applied automatically.

Inputs
  rows   venue ``/v1/incentives/earnings`` rows (REWARD_CHECK rows_detail):
         marketSlug, date, an amount field, status, optional programId.
  theo   {slug: {day: theoretical USD}}: the bot's own accrual of the
         THEORETICAL reward rate of its resting legs (``rn1_reward_est``,
         the full programme pool credited to the market under the venue's
         published scoring rule, no haircut) times resting time, keyed by
         the venue's reward day.

Output, per competition: venue USD by status, theoretical USD of the
market-days with a row, ratios actual / theoretical on the settled rows
(PAID over the theoretical of PAID + SKIPPED rows: preferred, money) and on
the PENDING rows (flagged: accrued, not credited),
sample counts, and the theoretical USD of market-days with no row at all
(not in any ratio: the venue may not have posted the day yet).
"""
from __future__ import annotations

import math
from decimal import Decimal as D
from typing import Any, Dict, Mapping, Optional

from src import pmus_campaign_economics as CE

LABEL = ("actual / THEORETICAL reward by competition; PAID rows are money, "
         "PENDING rows are accrued and NOT credited; evidence for the "
         "calibration table, never applied automatically")
AMOUNT_KEYS = ("amount", "amountUsd", "usd", "value", "reward", "earned",
               "total")


def row_amount(row: Mapping[str, Any]) -> Optional[D]:
    for k in AMOUNT_KEYS:
        v = CE._d(row.get(k))
        if v is not None:
            return v
    return None


def _blank() -> Dict[str, Any]:
    return {"rows": 0, "rows_matched": 0, "paid_usd": D(0),
            "pending_usd": D(0), "skipped_usd": D(0), "other_usd": D(0),
            "theo_paid_usd": D(0), "theo_pending_usd": D(0),
            "theo_skipped_usd": D(0), "n_paid": 0, "n_pending": 0,
            "n_skipped": 0, "theo_no_row_usd": D(0), "n_no_row": 0,
            "paid_matched_usd": D(0), "pending_matched_usd": D(0)}


def _ratio(a: D, b: D) -> Optional[float]:
    return round(float(a / b), 4) if b > 0 else None


def calibrate(rows: Any, theo: Mapping[str, Mapping[str, Any]],
              program_rows: bool = True) -> Dict[str, Any]:
    """See module doc. Pure; never raises on a malformed row (skipped)."""
    by: Dict[str, Dict[str, Any]] = {}
    by_prog: Dict[str, Dict[str, Any]] = {}
    seen = set()
    for r in rows or ():
        if not isinstance(r, Mapping):
            continue
        if str(r.get("programType") or "liquidityProgram") != \
                "liquidityProgram":
            continue
        slug = str(r.get("marketSlug") or "")
        day = CE._row_day(r)
        amt = row_amount(r)
        if not slug or day is None or amt is None:
            continue
        comp = CE.sport_of(slug)
        b = CE.bucket(r.get("status"))
        th = CE._d((theo.get(slug) or {}).get(day))
        groups = [by.setdefault(comp, _blank())]
        if program_rows and r.get("programId"):
            groups.append(by_prog.setdefault(str(r["programId"]), _blank()))
        for g in groups:
            g["rows"] += 1
            g[b + "_usd"] += amt
            if th is not None and th > 0:
                g["rows_matched"] += 1
                if b in ("paid", "pending", "skipped"):
                    g["theo_%s_usd" % b] += th
                    g["n_%s" % b] += 1
                if b in ("paid", "pending"):
                    g["%s_matched_usd" % b] += amt
        seen.add((slug, day))
    for slug, days in (theo or {}).items():
        for day, v in (days or {}).items():
            th = CE._d(v)
            if th is None or th <= 0 or (slug, day) in seen:
                continue
            g = by.setdefault(CE.sport_of(slug), _blank())
            g["theo_no_row_usd"] += th
            g["n_no_row"] += 1

    def fin(g: Dict[str, Any]) -> Dict[str, Any]:
        # settled rows: PAID is money, SKIPPED was not paid (actual 0)
        rp = _ratio(g["paid_matched_usd"], g["theo_paid_usd"] +
                    g["theo_skipped_usd"]) \
            if (g["n_paid"] + g["n_skipped"]) else None
        rq = _ratio(g["pending_matched_usd"], g["theo_pending_usd"]) \
            if g["n_pending"] else None
        # every market-day the bot estimated, a day with no venue row
        # counted as zero (lower bound; the venue may not have posted it)
        th_all = g["theo_paid_usd"] + g["theo_pending_usd"] + \
            g["theo_skipped_usd"] + g["theo_no_row_usd"]
        r0 = _ratio(g["paid_matched_usd"] + g["pending_matched_usd"],
                    th_all) if th_all > 0 else None
        basis = "PAID" if rp is not None else (
            "PENDING_NOT_CREDITED" if rq is not None else None)
        out = {k: (str(v) if isinstance(v, D) else v) for k, v in g.items()}
        out.update(ratio_paid=rp, ratio_pending=rq,
                   ratio_no_row_as_zero=r0,
                   ratio=rp if rp is not None else rq, basis=basis)
        return out
    return {"by_competition": {k: fin(v) for k, v in sorted(by.items())},
            "by_program": {k: fin(v) for k, v in sorted(by_prog.items())},
            "label": LABEL}


# ------------------------------------------- reward ledger (reconcile)
# PMUS_REWARD_LEDGER (engine flag, default off). Venue reward rows against
# the ledger's own projections, exact-once. Pure; nothing decides an order.
LEDGER_LABEL = ("PAID rows are money; PENDING, SKIPPED and every projection "
                "are THEORETICAL and never counted as earned")


def row_key(row: Mapping[str, Any]) -> Optional[str]:
    """Identity of a venue reward row. The venue's rows carry marketSlug,
    date, programType and status and (so far) no programme id or period, so
    one row per (market, date, programme type, programme id if present) is
    the finest identity available. A row that changes status (PENDING ->
    PAID) keeps its key and REPLACES the earlier reading."""
    if not isinstance(row, Mapping):
        return None
    slug = str(row.get("marketSlug") or "")
    day = CE._row_day(row)
    if not slug or day is None:
        return None
    return "|".join((day, slug, str(row.get("programType") or
                                    "liquidityProgram"),
                     str(row.get("programId") or "")))


def merge_rows(store: Dict[str, Any], rows: Any, seen: Any = None
               ) -> Dict[str, int]:
    """Upsert venue rows into ``store`` {key: {...}} exact-once. Returns
    counts. A PAID row never goes back to a lesser status (a later partial
    read cannot un-pay it); its amount is the venue's latest."""
    n = {"read": 0, "new": 0, "changed": 0, "unusable": 0}
    for r in rows or ():
        k = row_key(r)
        amt = row_amount(r) if isinstance(r, Mapping) else None
        if k is None or amt is None:
            n["unusable"] += 1
            continue
        n["read"] += 1
        b = CE.bucket(r.get("status"))
        cur = store.get(k)
        new = {"day": CE._row_day(r), "slug": str(r.get("marketSlug")),
               "programType": str(r.get("programType") or
                                  "liquidityProgram"),
               "programId": r.get("programId") or None,
               "status": str(r.get("status") or "").upper(), "bucket": b,
               "usd": str(amt), "first_seen": seen, "last_seen": seen}
        if cur is None:
            store[k] = new
            n["new"] += 1
            continue
        new["first_seen"] = cur.get("first_seen")
        if cur.get("bucket") == "paid" and b != "paid":
            cur["last_seen"] = seen
            continue
        if cur.get("bucket") != b or cur.get("usd") != new["usd"]:
            n["changed"] += 1
        store[k] = new
    return n


def ledger_reconcile(store: Mapping[str, Mapping[str, Any]],
                     proj: Mapping[str, Mapping[str, Mapping[str, Any]]],
                     min_rows: int = 5) -> Dict[str, Any]:
    """Venue rows (deduplicated ``store``) against the ledger's projection.

    ``proj`` {day: {slug: {pool: {"cons_usd", "programId", "period"}}}}:
    the conservative THEORETICAL reward the ledger accrued for our resting
    orders. The venue's row has no programme id, so a row is matched to the
    market-day and attributed to that market-day's programme periods in
    proportion to their projection (labelled ``attribution``).

    calibration ratio = PAID USD / projected USD over the market-days whose
    row is RESOLVED (PAID or SKIPPED; a SKIPPED row counts as $0 paid) and
    that the ledger measured. That ratio mixes estimator error with the $1
    payout floor; ``ratio_computed_over_projected`` (PAID + SKIPPED amounts,
    the reward the venue computed) is the estimator test, reported beside
    it and never applied. PENDING rows and market-days without a row
    are never in the ratio. ``calibrated`` needs at least ``min_rows``
    resolved, measured market-days; until then the ratio is evidence only
    and callers must use 0."""
    tot = {b: D(0) for b in CE._BUCKETS}
    cnt = {b: 0 for b in CE._BUCKETS}
    by_md: Dict[tuple, Dict[str, Any]] = {}
    for k, r in (store or {}).items():
        amt = CE._d(r.get("usd"))
        b = r.get("bucket")
        if amt is None or b not in tot:
            continue
        tot[b] += amt
        cnt[b] += 1
        g = by_md.setdefault((r.get("day"), r.get("slug")),
                             {x: D(0) for x in CE._BUCKETS})
        g[b] += amt
    groups: Dict[str, Dict[str, Any]] = {}
    res_paid = res_proj = D(0)
    res_comp = D(0)
    log_err: list = []
    n_res = 0
    md_out: Dict[str, Any] = {}
    no_row_usd = D(0)
    n_no_row = 0
    for day, slugs in sorted((proj or {}).items()):
        for slug, pools in sorted((slugs or {}).items()):
            pj = {pk: (CE._d((v or {}).get("cons_usd")) or D(0))
                  for pk, v in (pools or {}).items()}
            p_tot = sum(pj.values(), D(0))
            row = by_md.get((day, slug))
            if row is None:
                if p_tot > 0:
                    no_row_usd += p_tot
                    n_no_row += 1
            else:
                resolved = row["paid"] > 0 or row["skipped"] > 0
                if resolved and row["pending"] == 0 and p_tot > 0:
                    res_paid += row["paid"]
                    res_proj += p_tot
                    # the venue's COMPUTED reward: a SKIPPED row still
                    # carries the amount it calculated (then withheld under
                    # the $1 floor), so PAID + SKIPPED tests the estimator
                    comp_amt = row["paid"] + row["skipped"]
                    res_comp += comp_amt
                    if comp_amt > 0:
                        log_err.append(round(math.log10(
                            float(p_tot) / float(comp_amt)), 4))
                    n_res += 1
                md_out["%s|%s" % (day, slug)] = {
                    "paid_usd": str(row["paid"]),
                    "pending_usd": str(row["pending"]),
                    "skipped_usd": str(row["skipped"]),
                    "projected_usd": str(round(p_tot, 6)),
                    "paid_over_projected": _ratio(row["paid"], p_tot)
                    if resolved and row["pending"] == 0 else None}
            for pk, v in pj.items():
                g = groups.setdefault("%s|%s" % (day, pk), {
                    "day": day, "pool": pk, "projected_usd": D(0),
                    "paid_usd": D(0), "pending_usd": D(0),
                    "skipped_usd": D(0), "markets": 0, "markets_with_row": 0})
                g["projected_usd"] += v
                g["markets"] += 1
                if row is not None:
                    g["markets_with_row"] += 1
                    w = (v / p_tot) if p_tot > 0 else \
                        D(1) / D(max(1, len(pj)))
                    for b in ("paid", "pending", "skipped"):
                        g[b + "_usd"] += row[b] * w
    unmatched = {b: D(0) for b in ("paid", "pending", "skipped")}
    for (day, slug), row in by_md.items():
        if slug not in ((proj or {}).get(day) or {}):
            for b in unmatched:
                unmatched[b] += row[b]
    ratio = _ratio(res_paid, res_proj)
    calibrated = ratio is not None and n_res >= max(1, int(min_rows))
    return {
        "rows": sum(cnt.values()),
        "paid_usd": str(tot["paid"]), "pending_usd": str(tot["pending"]),
        "skipped_usd": str(tot["skipped"]), "other_usd": str(tot["other"]),
        "n_paid": cnt["paid"], "n_pending": cnt["pending"],
        "n_skipped": cnt["skipped"],
        "money_usd": str(tot["paid"]),
        "rows_outside_ledger_usd": {b: str(v) for b, v in unmatched.items()},
        "projected_no_row_usd": str(round(no_row_usd, 6)),
        "market_days_no_row": n_no_row,
        "calibration": {"ratio_paid_over_projected": ratio,
                        # estimator error without the payout floor folded in
                        "ratio_computed_over_projected":
                            _ratio(res_comp, res_proj),
                        "resolved_computed_usd": str(res_comp),
                        # log10(projected / computed) per resolved market-day
                        "per_market_day_log_errors": log_err,
                        "resolved_market_days": n_res,
                        "resolved_paid_usd": str(res_paid),
                        "resolved_projected_usd": str(round(res_proj, 6)),
                        "min_rows": int(min_rows), "calibrated": calibrated,
                        "applied": min(1.0, ratio) if calibrated else 0.0},
        "by_program_period": {
            k: {kk: (str(round(vv, 6)) if isinstance(vv, D) else vv)
                for kk, vv in g.items()} for k, g in sorted(groups.items())},
        "by_market_day": md_out,
        "attribution": "venue rows carry no programme id: a market-day row "
                       "is split over that market-day's measured programme "
                       "periods in proportion to their projection",
        "label": LEDGER_LABEL}
