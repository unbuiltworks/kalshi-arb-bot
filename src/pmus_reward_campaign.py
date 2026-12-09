"""Reward campaign instrumentation and the threshold-chase guard (2 Dec 2026).

Every flag defaults OFF. With all of them off no engine hook reaches this
module and the controller behaves exactly as before. Pure arithmetic: no
network, no order path, no clock (callers pass ``now``).

    PMUS_REWARD_DAY=1          REWARD_DAY log (rate limited): per UTC payout
                               day, the MODELLED reward of the markets whose
                               paid period ends that day (held + completed),
                               credited venue amounts when known, an
                               uncertainty model and P(day total >= $1)
    PMUS_REWARD_DAY_GUARD=1    threshold-chase guard inside the existing
                               reward-adjusted ranking / allocation
                               (PMUS_REWARD_ADJ_RANK / _ALLOC): the value of
                               adding or keeping a market's quote is the
                               threshold-aware MARGINAL expected payable
                               reward of its UTC day, E[pay | with] -
                               E[pay | without]; when the ASSUMED inventory
                               risk of the quote exceeds it the market is not
                               promoted, its reward-justified deeper levels
                               are dropped and it gets no NEW spend from the
                               allocation (reduce-only; a market whose
                               trading edge is known non-negative is left to
                               the trading rule)
    PMUS_CAPITAL_RECYCLE=1     CAPITAL_RECYCLE log: per market capital-hours
                               committed, time from first commitment to
                               release (settlement / cancel / pairing),
                               turnover across successive short markets
    PMUS_CAMPAIGN_ECON_SPLIT=1 adds a ``realized_split`` block to the
                               existing CAMPAIGN_ECONOMICS line: settled
                               trading (venue reconciled), credited rewards,
                               credited rebates, fees, total realized net,
                               and -- in a separately labelled field -- the
                               MODELLED reward projection (never realized)

THE VERIFIED PAYOUT RULE (analysis/l5/sports/REWARD_PAYOUT_GROUPING_
20261202.md, 116 of 116 rows): the venue's $1 minimum applies once per
account per UTC calendar day to the total of every paid period that ENDS on
that day, across all programmes; a day under $1 is skipped outright, with
no carry-over. A live period ends at settlement, a day_of period at event
start (the pregame period crossing midnight is the remaining uncertainty).

CONSERVATIVE INPUT. Every market figure here is the event-split pool
reading (pmus_sports_rewards rate_usd_s_event_shared) times CAL
(PMUS_REWARD_DAY_CAL, default 0.43 = the backtested venue/estimate ratio),
never the per-market upper bound.

UNCERTAINTY MODEL. A day's MODELLED total Y (sum of per-market
projections) is treated as lognormal with mean equal to the point
projection (mean preserving) and log-sd ``s`` = the projection-weighted
log-sd of its markets' calibration spread: s = ln(p75 / p25) / 1.349 of the
historical venue/model calibration per programme family (table tennis live
0.03/0.25/1.04 -> 2.63; doubles 0.23/1.50/3.06 -> 1.92; esports
0.19/0.74/2.47 -> 1.90; ATP/WTA 1.29/1.94/5.05 -> 1.01; table tennis day_of
0.61/0.86/1.04 -> 0.40; else PMUS_REWARD_DAY_SIGMA, default 1.5). Errors
are taken as fully correlated within a day (one scorer, one calibration),
which is the conservative choice for P(clear). Credited amounts K are
certain. Then, with F' = $1 - K:

    P(clear)     = 1 if K >= $1 else Phi((ln M - s^2/2 - ln F') / s)
    E[payable]   = P(clear) * (K + M)        (conservative; decides)
    E_lognormal  = K * P(clear) + M * Phi((ln M + s^2/2 - ln F') / s)
                                              (tail-inclusive; reported)

Everything here is MODELLED. Nothing is realized until the venue credits it.
"""
from __future__ import annotations

import math
import os
from decimal import Decimal as D
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

LABEL = "MODELLED_NOT_REALIZED"


def _f(name: str, default: str) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return float(default)


def _on(name: str) -> bool:
    return os.getenv(name, "0").strip() == "1"


DAY_ON = _on("PMUS_REWARD_DAY")
GUARD_ON = _on("PMUS_REWARD_DAY_GUARD")
RECYCLE_ON = _on("PMUS_CAPITAL_RECYCLE")
ECON_SPLIT_ON = _on("PMUS_CAMPAIGN_ECON_SPLIT")
#: REWARD_DAY / CAPITAL_RECYCLE log at most this often (a release event
#: logs CAPITAL_RECYCLE at once)
DAY_LOG_S = _f("PMUS_REWARD_DAY_LOG_S", "300")
RECYCLE_LOG_S = _f("PMUS_CAPITAL_RECYCLE_LOG_S", "300")
FLOOR_USD = _f("PMUS_REWARD_ADJ_PAYOUT_FLOOR_USD", "1")
#: a log-sd for every market (overrides the per-family table) when set
_SIGMA_ENV = os.getenv("PMUS_REWARD_DAY_SIGMA", "").strip()
SIGMA_DEFAULT = 1.5
#: (p25, p75) calibration per family, REWARD_PAYOUT_GROUPING_20261202 s.7
CAL_SPREAD = {
    "table_tennis|live": (0.03, 1.04),
    "table_tennis|day_of": (0.61, 1.04),
    "doubles|live": (0.23, 3.06),
    "esports|live": (0.19, 2.47),
    "tennis|live": (1.29, 5.05),
}
#: CONSERVATIVE calibration applied to every modelled figure here, on top of
#: the event-split pool reading (REWARD_SCORING_VALIDATION_20261202: venue /
#: estimate 0.43 aggregate, median ~2.6x too high even with the event
#: split). Never above 1.
CAL = max(0.0, min(1.0, _f("PMUS_REWARD_DAY_CAL", "0.43")))
#: days kept in the tracker (UTC payout days)
KEEP_DAYS = int(_f("PMUS_REWARD_DAY_KEEP", "4"))
ESPORTS = ("cs2", "dota2", "valorant", "val", "lol", "codmw", "r6")


def any_on() -> bool:
    return DAY_ON or GUARD_ON or RECYCLE_ON or ECON_SPLIT_ON


def config() -> Dict[str, Any]:
    return {"day": DAY_ON, "guard": GUARD_ON, "recycle": RECYCLE_ON,
            "econ_split": ECON_SPLIT_ON, "floor_usd": FLOOR_USD,
            "sigma_override": _SIGMA_ENV or None,
            "sigma_default": SIGMA_DEFAULT, "calibration_cap": CAL,
            "calibration_method": CAL_METHOD,
            "label": LABEL}


# --------------------------------------------------------------- families
def family(slug: str) -> str:
    p = str(slug or "").split("-")
    lg = p[1].lower() if len(p) > 2 else ""
    if lg.startswith("setka") or lg in ("wtt", "ttstar", "ttcup"):
        return "table_tennis"
    if lg in ("atpdb", "wtadb"):
        return "doubles"
    if lg in ESPORTS:
        return "esports"
    if lg in ("atp", "wta", "itfme", "itfwo", "utr", "challenger"):
        return "tennis"
    return lg or "?"


def sigma_for(slug: str, period: Optional[str]) -> Tuple[float, str]:
    """(log-sd, basis) of one market's MODELLED reward."""
    if _SIGMA_ENV:
        try:
            return max(0.0, float(_SIGMA_ENV)), "env"
        except ValueError:
            pass
    sp = CAL_SPREAD.get("%s|%s" % (family(slug), period or ""))
    if sp and sp[0] > 0 and sp[1] > sp[0]:
        return math.log(sp[1] / sp[0]) / 1.349, "calibration_iqr"
    return SIGMA_DEFAULT, "default"


#: ONE calibration method, applied exactly once: the RAW estimator (event
#: split) x CAL. The engine row may already carry its own calibration
#: (pmus_reward_adjusted ``calibration``, from rn1_reward_cal); it is
#: divided out first, so the two are never stacked. The per-programme
#: calibrations of REWARD_PAYOUT_GROUPING s.7 are NOT applied here.
CAL_METHOD = "raw_estimator_event_split_x_cal_once"


def _uncal(row: Mapping[str, Any], v: Any) -> float:
    """The raw (uncalibrated) estimator figure of a row value; 0 when the
    row's own calibration is 0 or unreadable (fail closed)."""
    try:
        c = float(row.get("calibration", 1.0))
    except (TypeError, ValueError):
        return 0.0
    if not c > 0:
        return 0.0
    return max(0.0, float(v or 0.0)) / c


def cons_rate(row: Mapping[str, Any]) -> float:
    """A row's CONSERVATIVE modelled USD/h: the raw event-split rate (the
    per-market rate when the scorer did not report one) x CAL, once."""
    v = row.get("reward_model_event_usd_h")
    if v is None:
        v = row.get("reward_model_usd_h")
    return _uncal(row, v) * CAL


def cons_projection(row: Mapping[str, Any]) -> float:
    v = row.get("projected_event_usd")
    if v is None:
        v = row.get("projected_usd")
    return _uncal(row, v) * CAL


# ------------------------------------------------------------ the day law
def _phi(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def day_dist(items: Iterable[Tuple[float, float]], credited: float = 0.0,
             floor: Optional[float] = None) -> Dict[str, float]:
    """The day's payable law. ``items``: (modelled mean USD, log-sd) per
    market; ``credited``: venue-credited USD already in the day (certain).
    Returns mean, P(total >= floor), E[payable], quantiles."""
    floor = FLOOR_USD if floor is None else float(floor)
    items = [(max(0.0, float(m)), max(0.0, float(s))) for m, s in items]
    k = max(0.0, float(credited or 0.0))
    mm = sum(m for m, _s in items)
    s = (sum(m * s_ for m, s_ in items) / mm) if mm > 0 else 0.0
    out = {"modelled_usd": round(mm, 6), "credited_usd": round(k, 6),
           "log_sd": round(s, 4)}
    rest = floor - k
    if rest <= 0:
        p, tail = 1.0, mm
    elif mm <= 0:
        p, tail = 0.0, 0.0
    elif s <= 1e-9:
        p = 1.0 if mm + 1e-12 >= rest else 0.0
        tail = mm * p
    else:
        lm, lr = math.log(mm), math.log(rest)
        p = _phi((lm - s * s / 2.0 - lr) / s)
        tail = mm * _phi((lm + s * s / 2.0 - lr) / s)
    out["p_clear"] = round(p, 6)
    # CONSERVATIVE expectation used by the guard and the forecast:
    # P(clear) x (credited + modelled mean). It is a lower bound of the
    # lognormal E[T; T >= floor] (E[T | T >= floor] >= mean), which with a
    # wide log-sd is dominated by rare large outcomes; that tail-inclusive
    # figure is reported beside it, never used to decide.
    out["e_payable_usd"] = round(p * (k + mm), 6)
    out["e_payable_lognormal_usd"] = round(k * p + tail, 6)
    if mm > 0 and s > 1e-9:
        mu = math.log(mm) - s * s / 2.0
        out["p10_usd"] = round(k + math.exp(mu - 1.2816 * s), 6)
        out["p50_usd"] = round(k + math.exp(mu), 6)
        out["p90_usd"] = round(k + math.exp(mu + 1.2816 * s), 6)
    else:
        out["p10_usd"] = out["p50_usd"] = out["p90_usd"] = round(k + mm, 6)
    return out


def e_payable(items: Iterable[Tuple[float, float]], credited: float = 0.0,
              floor: Optional[float] = None) -> float:
    return day_dist(items, credited, floor)["e_payable_usd"]


def marginal(others: List[Tuple[float, float]], mine: Tuple[float, float],
             credited: float = 0.0, floor: Optional[float] = None) -> float:
    """Threshold-aware marginal expected payable reward of one market's
    quote: E[payable | others + mine] - E[payable | others]."""
    return e_payable(list(others) + [mine], credited, floor) - \
        e_payable(others, credited, floor)


# --------------------------------------------------------- day tracker
class RewardDay:
    """Per UTC payout day, per market: MODELLED reward accrued while held
    (rate x time, from the reward-adjusted row) and the projection of the
    rest of its paid period; completed markets keep what they accrued;
    credited venue amounts replace a market's model when known."""

    def __init__(self) -> None:
        self.days: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.credited: Dict[str, Dict[str, float]] = {}

    def _rec(self, day: str, slug: str) -> Dict[str, Any]:
        return self.days.setdefault(day, {}).setdefault(slug, {
            "accrued_usd": 0.0, "rate_usd_h": 0.0, "remaining_h": 0.0,
            "t": None, "held": True, "period": None})

    def note_held(self, slug: str, row: Mapping[str, Any], now: float,
                  period_end: Optional[float]) -> Optional[str]:
        """Accrue since the last note at the previous rate, then take the
        row's rate and remaining period. Returns the payout day or None."""
        if not row or row.get("status") != "ok":
            self.pause(slug, now)
            return None
        g = str(row.get("group") or "")
        day = g.split("|", 1)[1] if "|" in g else g
        if not day:
            return None
        # a market can only be in one day: move it if its end day changed
        for d_, ms in self.days.items():
            if d_ != day and slug in ms and ms[slug].get("held"):
                ms[slug]["held"] = False
                ms[slug]["remaining_h"] = 0.0
        r = self._rec(day, slug)
        if r["t"] is not None and r["held"]:
            r["accrued_usd"] += r["rate_usd_h"] * max(
                0.0, now - r["t"]) / 3600.0
        r["rate_usd_h"] = cons_rate(row)
        rem = 0.0 if period_end is None else max(0.0, period_end - now)
        r["remaining_h"] = min(rem / 3600.0, float(row.get("projection_h")
                                                   or rem / 3600.0))
        r.update(t=now, held=True, period=row.get("period"))
        return day

    def pause(self, slug: str, now: float) -> None:
        """No row this pass (stale input): accrue to now, stop accruing."""
        for ms in self.days.values():
            r = ms.get(slug)
            if r and r["held"] and r["t"] is not None:
                r["accrued_usd"] += r["rate_usd_h"] * max(
                    0.0, now - r["t"]) / 3600.0
                r["t"], r["rate_usd_h"] = now, 0.0

    def release(self, slug: str, now: float) -> None:
        """The market is no longer quoted: what it accrued stays in its
        day; nothing more is projected. A LIVE period ends at settlement,
        which the projection could only estimate (start + paced length):
        released while live, the market moves to the UTC day of ``now``
        (the release is the closest observed end)."""
        from datetime import datetime, timezone
        self.pause(slug, now)
        rday = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        for d_ in list(self.days):
            r = self.days[d_].get(slug)
            if not r:
                continue
            r["held"], r["remaining_h"] = False, 0.0
            if r.get("period") == "live" and d_ != rday:
                self.days[d_].pop(slug)
                prev = self.days.setdefault(rday, {}).get(slug)
                if prev:
                    prev["accrued_usd"] += r["accrued_usd"]
                else:
                    self.days[rday][slug] = r
                if not self.days[d_]:
                    self.days.pop(d_)

    def credit(self, day: str, slug: str, usd: float) -> None:
        self.credited.setdefault(day, {})[slug] = float(usd)

    def items(self, day: str, exclude: Optional[str] = None
              ) -> List[Tuple[float, float]]:
        out = []
        cr = self.credited.get(day) or {}
        for slug, r in (self.days.get(day) or {}).items():
            if slug == exclude or slug in cr:
                continue
            m = r["accrued_usd"] + (r["rate_usd_h"] * r["remaining_h"]
                                    if r["held"] else 0.0)
            out.append((m, sigma_for(slug, r.get("period"))[0]))
        return out

    def credited_usd(self, day: str) -> float:
        return sum((self.credited.get(day) or {}).values())

    def summary(self, day: str) -> Dict[str, Any]:
        ms = self.days.get(day) or {}
        held = [s for s, r in ms.items() if r["held"]]
        out = {"day_utc": day, "markets_held": len(held),
               "markets_completed": len(ms) - len(held),
               "modelled_accrued_usd": round(sum(
                   r["accrued_usd"] for r in ms.values()), 6),
               "modelled_remaining_usd": round(sum(
                   r["rate_usd_h"] * r["remaining_h"]
                   for r in ms.values() if r["held"]), 6)}
        out.update(day_dist(self.items(day), self.credited_usd(day)))
        out["by_market"] = {s: {"accrued_usd": round(r["accrued_usd"], 6),
                                "rate_usd_h": round(r["rate_usd_h"], 6),
                                "remaining_h": round(r["remaining_h"], 4),
                                "held": r["held"],
                                "log_sd": round(sigma_for(
                                    s, r.get("period"))[0], 3)}
                            for s, r in sorted(ms.items())[:12]}
        return out

    def prune(self, today: str) -> None:
        for d in sorted(self.days)[:-KEEP_DAYS]:
            if d < today:
                self.days.pop(d, None)
                self.credited.pop(d, None)


# ---------------------------------------------------- threshold-chase guard
def chase_guard(rows: Mapping[str, Dict[str, Any]], held: Iterable[str],
                tracker: Optional[RewardDay] = None,
                floor: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
    """Annotate every "ok" row that apply_floor priced with its
    threshold-aware marginal value (in place):

      marginal_payable_usd  E[day payable | with] - E[day payable | without]
                            (a candidate is added to the held set; a held
                            market is compared with the day without it)
      risk_horizon_usd      ASSUMED inventory risk over the same hours
      chase_ok              marginal_payable_usd >= risk_horizon_usd
      payable_factor        payable-at-the-margin USD/h over the row's
                            modelled USD/h (0..1; includes the event split
                            and CAL); deeper ladder levels use it

    and replace reward_payable_usd_h / reward_adj_usd_h / ev_per_capital_h
    with the marginal figures. Never raises a cap or a size."""
    held = set(held or ())
    by_day: Dict[str, List[Tuple[str, float, float]]] = {}
    for s, r in rows.items():
        if r.get("status") != "ok" or "floor_ok" not in r:
            continue
        g = str(r.get("group") or "")
        day = g.split("|", 1)[1] if "|" in g else g
        sg = sigma_for(s, r.get("period"))[0]
        r["_day"], r["_sigma"] = day, sg
        if s in held:
            by_day.setdefault(day, []).append((s, cons_projection(r), sg))
    for s, r in rows.items():
        if "_day" not in r:
            continue
        day, sg = r.pop("_day"), r.pop("_sigma")
        base = [] if tracker is None else tracker.items(day, exclude=s)
        cr = 0.0 if tracker is None else tracker.credited_usd(day)
        # held markets not yet in the tracker count with their projection
        known = set() if tracker is None else set(
            (tracker.days.get(day) or {}).keys())
        base += [(m, sg_) for s_, m, sg_ in by_day.get(day, ())
                 if s_ != s and s_ not in known]
        mine = (cons_projection(r), sg)
        mg = max(0.0, marginal(base, mine, cr, floor))
        hours = float(r.get("projection_h") or 0.0)
        risk_h = float(r.get("risk_usd_h") or 0.0) * hours
        fac = 0.0 if mine[0] <= 0 else max(0.0, min(1.0, mg / mine[0]))
        pay_h = cons_rate(r) * fac
        model = float(r.get("reward_model_usd_h") or 0.0)
        adj = pay_h - float(r.get("risk_usd_h") or 0.0)
        r.update(marginal_payable_usd=round(mg, 6),
                 risk_horizon_usd=round(risk_h, 6),
                 chase_ok=bool(mg > 0 and mg + 1e-12 >= risk_h),
                 payable_factor=round(pay_h / model, 6) if model > 0
                 else 0.0,
                 calibration_cap=CAL,
                 reward_payable_usd_h=round(pay_h, 6),
                 reward_adj_usd_h=round(adj, 6),
                 ev_per_capital_h=round(adj / r["capital_usd"], 6)
                 if r.get("capital_usd") else 0.0,
                 chase_basis="threshold_aware_marginal_ASSUMED_risk")
    return dict(rows)


# ------------------------------------------------------ capital recycling
class CapitalRecycle:
    """Capital committed per market over time: resting bid notional plus
    the cost of unpaired filled contracts (a completed pair is paid at
    pairing, so its capital is released then). A market's cycle runs from
    its first commitment to its release (nothing committed and no longer
    quoted, or settled)."""

    def __init__(self) -> None:
        self.mk: Dict[str, Dict[str, Any]] = {}
        self.t0: Optional[float] = None
        self.t_last: Optional[float] = None
        self.total_usd_s = 0.0
        self.peak_total = 0.0
        self.released: List[Dict[str, Any]] = []

    def observe(self, now: float, committed: Mapping[str, Any],
                active: Iterable[str]) -> List[str]:
        """One sample. ``committed``: {slug: USD}. Returns the slugs whose
        cycle ended at this sample."""
        active = set(active)
        dt = 0.0 if self.t_last is None else max(0.0, now - self.t_last)
        ended = []
        tot = 0.0
        for slug in set(committed) | set(self.mk):
            c = max(0.0, float(committed.get(slug) or 0.0))
            r = self.mk.get(slug)
            if r is None:
                if c <= 0:
                    continue
                r = self.mk[slug] = {"first_t": now, "usd_s": 0.0,
                                     "peak_usd": 0.0, "last_c": 0.0,
                                     "release_t": None, "cycles": 0}
                if self.t0 is None:
                    self.t0 = now
            if r["release_t"] is not None:
                if c <= 0:
                    continue
                # re-entered: a new cycle in the same market
                r.update(first_t=now, release_t=None, usd_s=0.0,
                         peak_usd=0.0, last_c=0.0)
            r["usd_s"] += r["last_c"] * dt
            r["last_c"] = c
            r["peak_usd"] = max(r["peak_usd"], c)
            tot += c
            if c <= 0 and slug not in active:
                r["release_t"] = now
                r["cycles"] += 1
                self.released.append({
                    "slug": slug, "capital_h_usd": round(r["usd_s"] / 3600.0,
                                                         6),
                    "time_to_release_s": round(now - r["first_t"], 1),
                    "peak_usd": round(r["peak_usd"], 6)})
                ended.append(slug)
        self.total_usd_s += (self._last_tot if self.t_last is not None
                             else 0.0) * dt
        self._last_tot = tot
        self.peak_total = max(self.peak_total, tot)
        self.t_last = now
        return ended

    _last_tot = 0.0

    def summary(self) -> Dict[str, Any]:
        span_h = 0.0 if self.t0 is None or self.t_last is None else \
            max(0.0, self.t_last - self.t0) / 3600.0
        rel = self.released
        ttr = sorted(r["time_to_release_s"] for r in rel)
        peak_sum = sum(r["peak_usd"] for r in rel) + sum(
            r["peak_usd"] for r in self.mk.values()
            if r["release_t"] is None)
        avg = (self.total_usd_s / 3600.0 / span_h) if span_h > 0 else 0.0
        open_ = {s: {"capital_h_usd": round(r["usd_s"] / 3600.0, 6),
                     "age_s": round((self.t_last or 0) - r["first_t"], 1),
                     "committed_usd": round(r["last_c"], 6)}
                 for s, r in self.mk.items() if r["release_t"] is None}
        return {
            "span_h": round(span_h, 4),
            "capital_h_usd": round(self.total_usd_s / 3600.0, 6),
            "avg_committed_usd": round(avg, 6),
            "peak_committed_usd": round(self.peak_total, 6),
            "markets_released": len(rel),
            "median_time_to_release_s": ttr[len(ttr) // 2] if ttr else None,
            "max_time_to_release_s": ttr[-1] if ttr else None,
            "releases_per_h": round(len(rel) / span_h, 4) if span_h > 0
            else None,
            # how many times the same dollars were put to work: the sum of
            # every market's peak commitment over the peak total commitment
            "recycle_ratio": round(peak_sum / self.peak_total, 4)
            if self.peak_total > 0 else None,
            "released": rel[-12:], "open": dict(list(open_.items())[:12]),
            "label": "capital committed = resting bid notional + unpaired "
                     "filled cost (a completed pair is cash at pairing); "
                     "measured from the bot's own book"}


def committed_usd(mk: Mapping[str, Any], own_ids: Iterable[str]) -> float:
    """One market's committed capital from the engine book."""
    own = set(own_ids)
    tot = D(0)
    for oid, o in (mk.get("orders") or {}).items():
        if not o.get("open") or (own and oid not in own):
            continue
        left = D(str(o.get("qty") or 0)) - D(str(o.get("filled") or 0))
        if left > 0:
            tot += left * D(str(o.get("px") or 0))
    pos, cost = mk.get("pos") or {}, mk.get("cost") or {}
    y, n = D(str(pos.get("YES") or 0)), D(str(pos.get("NO") or 0))
    cy, cn = D(str(cost.get("YES") or 0)), D(str(cost.get("NO") or 0))
    if mk.get("settle_px") is None:
        if y > n and y > 0:
            tot += cy * (y - n) / y
        elif n > y and n > 0:
            tot += cn * (n - y) / n
    return float(tot)


# --------------------------------------------------------- economics split
def realized_split(pilot: Optional[Mapping[str, Any]],
                   econ: Mapping[str, Any],
                   modelled_days: Optional[Mapping[str, Any]] = None,
                   rebates_account_usd: Optional[Any] = None
                   ) -> Dict[str, Any]:
    """total_realized_net = settled trading (gross of fees, venue
    reconciled) + credited rewards + credited rebates - fees. Fees are those
    charged on the SETTLED markets (unsettled markets' fees are listed
    apart). Modelled rewards are a separate, labelled field and never enter
    a realized figure."""
    gross = fees = fees_open = reb = D(0)
    settled = 0
    for slug, t in ((pilot or {}).get("by_market") or {}).items():
        if not isinstance(t, Mapping):
            continue
        st = t.get("status")
        if st in ("fills_unconfirmed", "position_unconfirmed"):
            continue
        fc = D(str(t.get("fees_charged") or 0))
        reb += D(str(t.get("rebates_credited") or 0))
        if st == "settled" and t.get("net") is not None:
            settled += 1
            gross += D(str(t["net"])) + fc
            fees += fc
        else:
            fees_open += fc
    if rebates_account_usd is not None:
        try:
            reb += D(str(rebates_account_usd))
        except Exception:                                 # noqa: BLE001
            pass
    camp = econ.get("campaign") or {}
    rw = D(str(camp.get("rewards_paid_usd") or 0))
    total = gross + rw + reb - fees
    md = {}
    for day, s in (modelled_days or {}).items():
        md[day] = {k: s.get(k) for k in (
            "modelled_usd", "credited_usd", "p_clear", "e_payable_usd",
            "p10_usd", "p90_usd")}
    return {
        "trading_settled_gross_usd": str(gross),
        "settled_markets": settled,
        "fees_settled_usd": str(fees),
        "fees_unsettled_usd": str(fees_open),
        "rewards_credited_usd": str(rw),
        "rebates_credited_usd": str(reb),
        "total_realized_net_usd": str(total),
        "rewards_pending_usd_not_realized": camp.get("rewards_pending_usd"),
        "modelled_rewards_NOT_REALIZED": md,
        "label": "total_realized_net = settled trading (gross, venue "
                 "reconciled) + credited rewards + credited rebates - fees; "
                 "modelled_rewards_NOT_REALIZED is a projection, never "
                 "money"}
