"""Reward allocation ADVISORY (default OFF: PMUS_RN1_REWARD_ALLOC_ADVISORY=1).

Runs src/l5_reward_allocation_frontier.frontier (exact, exponential) in a
bounded BACKGROUND thread on a cached snapshot of executable candidates and
the actual remaining capital / risk. The execution loop only submits a
snapshot (non-blocking) and reads the last result; it never runs the search.

Advisory only: the result may move preferred markets to the front of the
existing allocator's candidate order. It never drops a candidate, never adds
one, and never feeds a reward number into any trading EV, gate, completion,
cancel, reconcile, loss-stop or watchdog path. Reward credit in live EV stays
0 (REWARD_CREDIT_USD below is a constant for attribution only).

PROVISIONAL: pooling the payment floor per (family, Eastern date) is based on
125 of 135 resolved historical rows; it is not a verified venue rule.

Bounds: at most MAX_CANDIDATES candidates and a pre-checked state bound
(prod(group size + 1) <= MAX_STATES) so the search terminates; a result that
finishes after TIMEOUT_S, is older than MAX_AGE_S, was computed for a
different capital/risk budget, or raised, is ignored.
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from typing import Any, Callable, Dict, List, Mapping, Optional

from src import l5_reward_allocation_frontier as F

ON = os.getenv("PMUS_RN1_REWARD_ALLOC_ADVISORY", "0").strip() == "1"
MAX_CANDIDATES = int(os.getenv("PMUS_RN1_REWARD_ALLOC_MAX_CANDIDATES", "12"))
MAX_STATES = int(os.getenv("PMUS_RN1_REWARD_ALLOC_MAX_STATES", "5000"))
TIMEOUT_S = float(os.getenv("PMUS_RN1_REWARD_ALLOC_TIMEOUT_S", "2"))
MAX_AGE_S = float(os.getenv("PMUS_RN1_REWARD_ALLOC_MAX_AGE_S", "120"))
MIN_INTERVAL_S = float(os.getenv("PMUS_RN1_REWARD_ALLOC_INTERVAL_S", "30"))
HORIZON_S = float(os.getenv("PMUS_RN1_REWARD_ALLOC_HORIZON_S", "3600"))
SHARE_HAIRCUT = D(os.getenv("PMUS_RN1_REWARD_ALLOC_SHARE_HAIRCUT", "0.5"))
REWARD_CREDIT_USD = D("0")          # never credited in live EV
DATE_POOLING = "provisional:125/135_historical_rows;not_verified_venue_rule"


def eastern_date(t: float) -> str:
    # fixed UTC-5 (conservative; DST ignored): label only
    return (datetime.fromtimestamp(t, timezone.utc)
            - timedelta(hours=5)).date().isoformat()


def candidate(slug: str, prog: Mapping[str, Any], est: Mapping[str, Any],
              now: float) -> Optional[F.Candidate]:
    """Conservative Candidate from a cached share estimate and the published
    programme. Missing / unreadable fields -> None (not a candidate)."""
    try:
        cap = D(str(est["capital_usd"]))
        share = D(str(est.get("share")))
        rate = D(str(prog["pool_rate_usd_s"]))
    except Exception:                                   # noqa: BLE001
        return None
    if not (cap.is_finite() and share.is_finite() and rate.is_finite()) \
            or cap <= 0 or share <= 0 or share >= 1 or rate <= 0:
        return None
    own = share * SHARE_HAIRCUT                         # lower own score
    period = str(prog.get("period") or "")
    return F.Candidate(
        program_period="%s|%s" % (slug, period) if period else "",
        capital=cap, worst_loss=cap,                    # bid cost bounds loss
        pool=rate * D(str(HORIZON_S)), own_score_lower=own,
        competing_score_upper=D(1) - own,
        trading_net_lower=D(0),                         # trading EV is gated elsewhere
        verified=bool(period), family="sports",
        reward_date=eastern_date(now))


def _states_bound(cands: List[F.Candidate]) -> int:
    g: Dict[str, int] = {}
    for c in cands:
        if c.verified and c.program_period:
            g[c.program_period] = g.get(c.program_period, 0) + 1
    n = 1
    for k in g.values():
        n *= k + 1
        if n > MAX_STATES:
            break
    return n


class Advisor:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._result: Optional[Dict[str, Any]] = None
        self._last_submit = -1e18
        self.stats = {"submitted": 0, "done": 0, "ignored": 0,
                      "skipped_size": 0, "error": 0}

    def submit(self, cands: Mapping[str, F.Candidate], capital: D,
               loss: D) -> bool:
        """Start one background computation if none is running and the
        interval elapsed. Never blocks; never raises."""
        now = self.clock()
        with self._lock:
            if (self._thread is not None and self._thread.is_alive()) or \
                    now - self._last_submit < MIN_INTERVAL_S:
                return False
            self._last_submit = now
            items = sorted(cands.items())[:max(0, MAX_CANDIDATES)]
            vals = [c for _s, c in items]
            if _states_bound(vals) > MAX_STATES:
                self.stats["skipped_size"] += 1
                return False
            try:
                capital, loss = max(D(0), D(capital)), max(D(0), D(loss))
            except Exception:                           # noqa: BLE001
                return False
            self.stats["submitted"] += 1
            t = threading.Thread(target=self._run, daemon=True,
                                 name="reward-alloc-advisory",
                                 args=(items, capital, loss, now))
            self._thread = t
        t.start()
        return True

    def _run(self, items, capital, loss, started) -> None:
        try:
            cap, risk, net, chosen = F.frontier(
                [c for _s, c in items], capital, loss)
            by = {id(c): s for s, c in items}
            res = {"slugs": [by[id(c)] for c in chosen],
                   "net_lower": str(net), "capital": str(cap),
                   "worst_loss": str(risk), "budget": (capital, loss),
                   "started": started, "finished": self.clock(),
                   "n": len(items)}
        except Exception as exc:                        # noqa: BLE001
            with self._lock:
                self.stats["error"] += 1
                self._result = {"error": type(exc).__name__,
                                "started": started, "finished": self.clock()}
            return
        with self._lock:
            self.stats["done"] += 1
            self._result = res

    def fresh(self, capital: D, loss: D) -> Optional[Dict[str, Any]]:
        """Last valid result, or None when absent, failed, late, stale or
        computed for a larger budget than now remains."""
        with self._lock:
            r = self._result
        if not r or "error" in r:
            return None
        now = self.clock()
        bad = (r["finished"] - r["started"] > TIMEOUT_S
               or now - r["started"] > MAX_AGE_S
               or r["budget"][0] > capital or r["budget"][1] > loss)
        if bad:
            self.stats["ignored"] += 1
            return None
        return dict(r, age_s=round(now - r["started"], 3))

    def staleness(self) -> Optional[float]:
        with self._lock:
            r = self._result
        return None if not r else round(self.clock() - r["started"], 3)


def prefer(scored: list, slugs: List[str]) -> list:
    """Stable: advised slugs first (in existing order), then the rest. Never
    adds or drops a row."""
    s = set(slugs)
    return [r for r in scored if r[2] in s] + \
        [r for r in scored if r[2] not in s]


# ---------------------------------- reward ledger: minimum, ranking report
# PMUS_REWARD_LEDGER (engine flag, default off). Pure report functions; no
# caller feeds a result into selection, sizing or any gate.
#
# MINIMUM-PAYOUT AGGREGATION IS AN ASSUMPTION, NOT A VERIFIED VENUE RULE.
# The venue says "Rewards under $1.00 are not paid out" for a programme
# time period; whether our rows are summed per contract, per programme and
# period, or per account and reward date before that test is NOT published.
#   program_period_day  (default; the documented reading, strictest that the
#                        docs support): one total per programme id + period
#                        + reward date, over every market paying from it.
#                        Programmes never pool.
#   account_day         INFERRED from our own rows only (125 of 135 resolved
#                        rows follow the account's total for the reward
#                        date); reported next to the default, never used to
#                        call anything payable unless selected explicitly.
#   contract_period     one total per market + programme + period + date.
MIN_SCOPES = ("program_period_day", "account_day", "contract_period")
MIN_SCOPE_DEFAULT = "program_period_day"
MIN_SCOPE_BASIS = {
    "program_period_day": "venue_documented_per_time_period;"
                          "aggregation_across_markets_unverified",
    "account_day": "inferred_from_own_rows_125_of_135;not_a_venue_rule",
    "contract_period": "strictest;contradicted_by_paid_rows_of_0.01"}


def min_scope(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    return s if s in MIN_SCOPES else MIN_SCOPE_DEFAULT


def min_group(scope: str, day: str, slug: str, program_id: Any,
              period: Any) -> str:
    """The total a projected reward is added to before the minimum test."""
    if scope == "account_day":
        return "account|%s" % day
    if scope == "contract_period":
        return "%s|%s|%s|%s" % (slug, program_id, period, day)
    return "%s|%s|%s" % (program_id, period, day)


def payable_by_group(items: List[Mapping[str, Any]], scope: str,
                     floor: Any, buffer: Any = 0) -> Dict[str, Any]:
    """Apply the minimum under ``scope`` with the allocation frontier's own
    floor arithmetic (F.portfolio_reward: a group is counted only when its
    TOTAL reaches floor + buffer; groups never pool). ``items``: {"day",
    "slug", "programId", "period", "usd", "eligible"}; an ineligible or
    unknown-scope item projects nothing."""
    floor, buffer = D(str(floor)), D(str(buffer))
    groups: Dict[str, Dict[str, Any]] = {}
    for it in items:
        g = min_group(scope, str(it.get("day")), str(it.get("slug")),
                      it.get("programId"), it.get("period"))
        try:
            usd = D(str(it.get("usd") or 0))
        except Exception:                               # noqa: BLE001
            usd = D(0)
        ok = bool(it.get("eligible", True)) and bool(it.get("programId")) \
            and bool(it.get("period")) and usd.is_finite() and usd > 0
        r = groups.setdefault(g, {"cands": [], "projected_usd": D(0),
                                  "ineligible_usd": D(0), "markets": set()})
        r["markets"].add(str(it.get("slug")))
        if not ok:
            r["ineligible_usd"] += max(D(0), usd) if usd.is_finite() else D(0)
            continue
        r["projected_usd"] += usd
        # family = the group, so F never pools two groups
        r["cands"].append(F.Candidate(
            program_period="%s|%s" % (g, it.get("slug")), capital=D(0),
            worst_loss=D(0), pool=usd, own_score_lower=D(1),
            competing_score_upper=D(0), trading_net_lower=D(0),
            verified=True, family=g, reward_date=str(it.get("day"))))
    out = {}
    for g, r in sorted(groups.items()):
        pay = F.portfolio_reward(r["cands"], floor, buffer)
        out[g] = {"projected_usd": str(round(r["projected_usd"], 6)),
                  "ineligible_usd": str(round(r["ineligible_usd"], 6)),
                  "minimum_usd": str(floor + buffer),
                  "below_minimum": pay <= 0,
                  "shortfall_usd": str(max(D(0), floor + buffer -
                                           r["projected_usd"]).quantize(
                                               D("0.000001"))),
                  "payable_if_paid_as_projected_usd": str(round(pay, 6)),
                  "markets": len(r["markets"])}
        n_ok = len({c.program_period for c in r["cands"]})
        if n_ok and r["projected_usd"] > 0:
            mean = r["projected_usd"] / n_ok
            out[g]["mean_projected_per_market_usd"] = str(round(mean, 6))
            # markets like these the group would need to reach the minimum
            out[g]["markets_needed_at_this_rate"] = int(
                ((floor + buffer) / mean).to_integral_value(
                    rounding="ROUND_CEILING"))
    return out


def concentration(amounts: Mapping[str, Any], floor: Any, buffer: Any = 0
                  ) -> Dict[str, Any]:
    """What-if on the minimum only: the same total projected reward spread
    over its groups as it is, against all of it earned in ONE group. E.g.
    $0.20 in each of five programmes with a $1 minimum pays nothing; the
    same $1.00 in one programme reaches the minimum. Reward arithmetic
    only: it says nothing about whether one programme can absorb the
    quoting (competing depth, caps and trading EV are not modelled here)."""
    floor, buffer = D(str(floor)), D(str(buffer))
    need = floor + buffer
    amt = {}
    for k, v in (amounts or {}).items():
        try:
            d = D(str(v or 0))
        except Exception:                               # noqa: BLE001
            continue
        if d.is_finite() and d > 0:
            amt[str(k)] = d
    total = sum(amt.values(), D(0))
    spread = sum((v for v in amt.values() if v >= need), D(0))
    conc = total if total >= need else D(0)
    return {"groups": len(amt), "total_projected_usd": str(total),
            "minimum_usd": str(need),
            "spread_payable_usd": str(spread),
            "groups_below_minimum": sorted(k for k, v in amt.items()
                                           if v < need),
            "concentrated_payable_usd": str(conc),
            "concentration_crosses_minimum": conc > 0 and spread < conc,
            "lost_to_minimum_when_spread_usd": str(total - spread),
            "label": "THEORETICAL what-if on the minimum payout only"}


def rank_report(markets: List[Mapping[str, Any]], scope: str, floor: Any,
                calibration: Any, buffer: Any = 0,
                groups: Optional[Mapping[str, Any]] = None
                ) -> Dict[str, Any]:
    """REPORT ONLY. Per market, in USD per hour:

      trading_edge   admitted best-bid edge per contract (fair - price, the
                     existing admission inequality, BEFORE fee and the
                     adverse-selection allowance) x fill-rate proxy
      + reward       expected PAYABLE reward: the conservative projection,
                     0 when its group is below the minimum under ``scope``,
                     x the calibration ratio (0 until calibrated), and 0
                     when the trading edge after costs is negative (a
                     reward never rescues a losing trade)
      + rebates      0 (none credited)
      - costs        (fee + adverse-selection allowance) x fill-rate proxy

    ``markets``: {"slug", "day", "fills_per_hour", "edge_gross_usd",
    "cost_usd" (per contract), "admitted", "rewards": [{"programId",
    "period", "usd_per_hour", "projected_usd", "eligible"}]}. ``groups``:
    the minimum groups already computed over EVERY projection of the reward
    date (payable_by_group); default = over these markets only."""
    cal = max(0.0, min(1.0, float(calibration or 0.0)))
    items = []
    for m in markets:
        for r in m.get("rewards") or ():
            items.append({"day": m.get("day"), "slug": m.get("slug"),
                          "programId": r.get("programId"),
                          "period": r.get("period"),
                          "usd": r.get("projected_usd"),
                          "eligible": r.get("eligible", True)})
    if groups is None:
        groups = payable_by_group(items, scope, floor, buffer)
    rows = []
    for m in markets:
        fph = max(0.0, float(m.get("fills_per_hour") or 0.0))
        adm = bool(m.get("admitted"))
        gross = float(m.get("edge_gross_usd") or 0.0) if adm else 0.0
        cost = float(m.get("cost_usd") or 0.0) if adm else 0.0
        trade = gross * fph
        costs = cost * fph
        theo = pay = 0.0
        below = []
        for r in m.get("rewards") or ():
            g = min_group(scope, str(m.get("day")), str(m.get("slug")),
                          r.get("programId"), r.get("period"))
            usd_h = max(0.0, float(r.get("usd_per_hour") or 0.0))
            theo += usd_h
            gi = groups.get(g) or {}
            if gi.get("below_minimum", True) or not r.get("eligible", True):
                below.append(g)
                continue
            pay += usd_h * cal
        net_trade = trade - costs
        counted = pay if (adm and gross - cost >= 0) else 0.0
        rows.append({
            "slug": m.get("slug"), "admitted": adm,
            "fills_per_hour": round(fph, 4),
            "fill_basis": m.get("fill_basis"),
            "trading_edge_usd_h": round(trade, 6),
            "execution_cost_usd_h": round(costs, 6),
            "trading_net_usd_h": round(net_trade, 6),
            "reward_payable_usd_h": round(counted, 6),
            "reward_theoretical_usd_h": round(theo, 6),
            "rebates_usd_h": 0.0,
            "total_usd_h": round(net_trade + counted, 6),
            "below_minimum_groups": sorted(set(below)),
            "capital_usd": m.get("capital_usd"),
            "worst_loss_usd": m.get("worst_loss_usd")})
    rows.sort(key=lambda r: (-r["total_usd_h"], str(r["slug"])))
    for i, r in enumerate(rows):
        r["rank"] = i + 1
    conc = concentration({g: v["projected_usd"] for g, v in groups.items()},
                         floor, buffer)
    return {"ranked": rows, "groups": groups, "concentration": conc,
            "min_scope": scope, "min_scope_basis": MIN_SCOPE_BASIS[scope],
            "calibration_applied": cal, "rebates": "0_none_credited",
            "wired_into_selection": False,
            "label": "REPORT ONLY; reward terms THEORETICAL until PAID; "
                     "selection, sizing and every gate are unchanged"}


def marginal_payable(group_projected: Mapping[str, Any],
                     deltas: List[Any], floor: Any, calibration: Any,
                     buffer: Any = 0) -> Dict[str, Any]:
    """What a set of additions is worth in PAYABLE reward: the payable
    total WITH them minus the payable total WITHOUT them, the minimum
    applied to each group's WHOLE total, once.

    ``group_projected`` {group: USD the ledger already projects for the
    group, every market in it included}. ``deltas`` [(group, USD the
    additions add to that group's projection)]; several entries may name
    the same group (other levels, the other side, another market of the
    same programme period): they are summed into the group BEFORE the
    minimum test, so nothing is counted twice and a group that crosses the
    minimum is credited once. A group that was already payable is credited
    only the increment; one that stays below the minimum is credited 0.
    x calibration (0 until calibrated, never above 1). Pure."""
    floor, buffer = D(str(floor)), D(str(buffer))
    need = floor + buffer
    cal = D(str(max(0.0, min(1.0, float(calibration or 0.0)))))
    add: Dict[str, D] = {}
    for g, v in deltas or ():
        try:
            d = D(str(v or 0))
        except Exception:                               # noqa: BLE001
            continue
        if d.is_finite() and g:
            add[str(g)] = add.get(str(g), D(0)) + d
    tot = theo = D(0)
    by = {}
    for g, d in sorted(add.items()):
        try:
            p0 = D(str((group_projected or {}).get(g) or 0))
        except Exception:                               # noqa: BLE001
            p0 = D(0)
        p1 = max(D(0), p0 + d)
        pay0 = p0 if p0 >= need else D(0)
        pay1 = p1 if p1 >= need else D(0)
        inc = (pay1 - pay0) * cal
        tot += inc
        theo += d
        by[g] = {"without_usd": str(round(p0, 6)),
                 "with_usd": str(round(p1, 6)),
                 "crosses_minimum": pay0 == 0 and pay1 > 0,
                 "below_minimum_with": pay1 == 0,
                 "payable_increment_usd": str(round(inc, 6))}
    return {"payable_usd": float(tot), "theoretical_usd": float(theo),
            "calibration_applied": float(cal), "groups": by,
            "label": "THEORETICAL marginal reward of the additions"}
