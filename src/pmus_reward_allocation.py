"""PMUS liquidity-reward ALLOCATION model: EXPECTED reward of a quote
trajectory from time-aligned, per-second normalised qualified score against
the shared programme budget. Pure arithmetic: no network, no clock, no
credential, no order path.

EXPECTED IS NOT CREDITED. Everything this module returns is MODELLED
(``LABEL_EXPECTED``). The only reward money is a venue ``/v1/incentives/
earnings`` row with status PAID (``LABEL_ACTUAL``); ``compare_to_venue``
keeps the two in separate columns and never nets one into the other.

Venue rule (docs.polymarket.us/incentives/liquidity and polymarket.us/rewards,
re-read 2026-12-05):

  * every second a random snapshot of the book is taken;
  * per side, the exchange walks from the best price outward, one whole price
    level at a time, accumulating RAW size (all participants) until Target
    Size is reached; every order inside the walk scores
    ``discountFactor ** ticks_from_best * size``; orders beyond it score 0;
    a side that never reaches Target Size does not qualify;
  * each side is normalised to 1.0 per qualifying snapshot (our share of that
    side = our score / total score in the walk), so each side carries half of
    the second's budget;
  * Max Spread (optional): both sides must reach Target Size and each side's
    size-adjusted price (the level where its walk reaches Target Size) must
    lie within Max Spread of the midpoint of the two size-adjusted prices
    (gap <= 2 x maxSpread), else NOBODY is paid that second; without Max
    Spread each side stands alone;
  * every second of the time period is weighted equally; a forfeited second
    still counts toward the period, its budget is not redistributed;
  * the reward pool is the total paid for a time period, "shared across the
    program's markets -- never summed per market" (the split between markets
    is NOT published: see ``SHARING_MODES``);
  * rewards under $1.00 are not paid. The grouping the floor applies to was
    verified against all 116 bot-era venue rows (analysis/l5/sports/
    REWARD_PAYOUT_GROUPING_20261202.md): ONE group per account per UTC day on
    which the time period ENDS, across every programme, no carry-over;
  * rewards are calculated within 5 business days of the period's end and
    credited within 2 more business days.

Time periods: early = listing -> event start - 6 h; day_of = event start -
6 h -> event start; live = event start -> settlement; daily_event = 00:00 ->
24:00 ET. The per-second budget is ``pool / ACTUAL period seconds``: a 25-min
table-tennis live period pays its pool in 25 minutes, not over an assumed 3 h.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, \
    Tuple

LABEL_EXPECTED = "EXPECTED_REWARD_MODELLED_NOT_CREDITED"
LABEL_ACTUAL = "ACTUAL_VENUE_ROW_ONLY_PAID_IS_MONEY"
EPS = 1e-9
PAYOUT_FLOOR_USD = 1.0

# How the published pool of ONE time period is split between the markets it
# covers. The venue publishes only that the pool is shared and never summed
# per market. ``market`` is the upper bound every earlier script used;
# ``event`` divides by the markets of the same event in the programme;
# ``program`` divides by the programme's markets paying in the same second
# (a lower bound when the count is complete). ``compare_to_venue`` on our own
# rows decides between them (reports/pmus_reward_allocation_model_20261205.md).
SHARING_MODES = ("market", "event", "program")

PERIOD_FIXED_S = {"day_of": 6 * 3600.0, "daily": 86400.0,
                  "daily_event": 86400.0}

Level = Tuple[float, float]          # (price, size), YES-book orientation


@dataclass(frozen=True)
class ProgramTerms:
    """One liquidity time period of one market, as ``/v1/incentives``
    publishes it, plus the ACTUAL length of the period in seconds."""
    program_id: str
    pool_usd: float
    period_s: float
    discount_factor: float
    target_size: float
    max_spread: Optional[float] = None
    tick: float = 0.01
    period: str = ""

    def __post_init__(self) -> None:
        if not (self.pool_usd >= 0 and self.period_s > 0):
            raise ValueError("pool_usd >= 0 and period_s > 0 required")
        if not (0 < self.discount_factor <= 1):
            raise ValueError("discount_factor must be in (0, 1]")
        if not (self.target_size >= 0 and self.tick > 0):
            raise ValueError("target_size >= 0 and tick > 0 required")
        if self.max_spread is not None and self.max_spread <= 0:
            raise ValueError("max_spread must be > 0 or None")


def period_seconds(period: str, event_start: Optional[datetime] = None,
                   period_end: Optional[datetime] = None,
                   listing: Optional[datetime] = None) -> Optional[float]:
    """Actual length of a time period. ``live`` runs from event start to
    settlement, ``early`` from listing to event start - 6 h; both need their
    bounds (None when unknown: the caller must not guess a length)."""
    p = str(period or "")
    if p in PERIOD_FIXED_S:
        return PERIOD_FIXED_S[p]
    if p == "live" and event_start and period_end:
        s = (period_end - event_start).total_seconds()
        return s if s > 0 else None
    if p == "early" and listing and event_start:
        s = (event_start - listing).total_seconds() - 6 * 3600.0
        return s if s > 0 else None
    return None


def sharing_divisor(mode: str, n_event: int = 1,
                    n_program: int = 1) -> int:
    """Markets the per-second budget is split between under ``mode``."""
    if mode == "market":
        return 1
    if mode == "event":
        return max(1, int(n_event))
    if mode == "program":
        return max(1, int(n_program))
    raise ValueError("unknown sharing mode %r" % (mode,))


def budget_per_side_second(terms: ProgramTerms, divisor: int = 1) -> float:
    """USD one side of one market can pay in one second: half of
    pool / period seconds / markets sharing the pool."""
    return terms.pool_usd / terms.period_s / max(1, int(divisor)) * 0.5


# ---------------------------------------------------------------- one side

def side_walk(public: Sequence[Level], own: Sequence[Level], terms:
              ProgramTerms, is_bid: bool, own_in_public: bool = True) -> dict:
    """Score ONE side of one snapshot under the venue rule.

    ``public`` is that side's book as the venue shows it (any order).
    ``own`` are our orders on that side. ``own_in_public``: our orders are
    already in ``public`` (live resting orders) and are removed first so they
    are counted exactly once; False for a hypothetical quote.
    Returns qualifies, own_score, total_score, share, size_adj_px."""
    tick = terms.tick
    lv: Dict[int, float] = {}
    mine: Dict[int, float] = {}
    for px, q in public or ():
        if q is None or px is None or float(q) <= 0:
            continue
        k = int(round(float(px) / tick))
        lv[k] = lv.get(k, 0.0) + float(q)
    for px, q in own or ():
        if q is None or px is None or float(q) <= 0:
            continue
        k = int(round(float(px) / tick))
        mine[k] = mine.get(k, 0.0) + float(q)
    if own_in_public:
        for k, q in mine.items():
            lv[k] = max(0.0, lv.get(k, 0.0) - q)
    for k, q in mine.items():
        lv[k] = lv.get(k, 0.0) + q
    keys = sorted((k for k, q in lv.items() if q > EPS), reverse=is_bid)
    out = {"qualifies": False, "own_score": 0.0, "total_score": 0.0,
           "share": 0.0, "size_adj_px": None, "in_walk_size": 0.0,
           "own_inside": False}
    if not keys:
        return out
    best = keys[0]
    cum = total = ours = 0.0
    adj = best
    for i, k in enumerate(keys):
        if i > 0 and cum >= terms.target_size - EPS:
            break                     # whole boundary level already scored
        w = terms.discount_factor ** abs(k - best)
        total += w * lv[k]
        cum += lv[k]
        adj = k
        if mine.get(k, 0.0) > 0:
            ours += w * mine[k]
            out["own_inside"] = True
    qual = cum >= terms.target_size - EPS
    out.update(qualifies=qual, own_score=ours, total_score=total,
               share=(ours / total) if (qual and total > 0) else 0.0,
               size_adj_px=adj * tick, in_walk_size=cum)
    return out


def own_from_yes_no(yes_bids: Sequence[Level] = (),
                    no_bids: Sequence[Level] = ()) -> Tuple[list, list]:
    """(own YES-book bids, own YES-book asks): a NO bid at n is a YES offer
    at 1 - n."""
    return ([(float(p), float(q)) for p, q in yes_bids or ()],
            [(1.0 - float(p), float(q)) for p, q in no_bids or ()])


def snapshot_allocation(bids: Sequence[Level], asks: Sequence[Level],
                        own_bids: Sequence[Level], own_asks: Sequence[Level],
                        terms: ProgramTerms, own_in_public: bool = True
                        ) -> dict:
    """One second: per-side share of the normalised (1.0 per side) score,
    after the Max Spread test of the BOOK. ``forfeited`` = nobody is paid
    this second (Max Spread failed); a side with ``qualifies`` False pays
    nobody on that side."""
    b = side_walk(bids, own_bids, terms, True, own_in_public)
    a = side_walk(asks, own_asks, terms, False, own_in_public)
    forfeited = False
    ms_ok = None
    if terms.max_spread is not None:
        both = b["qualifies"] and a["qualifies"]
        ms_ok = bool(both and (a["size_adj_px"] - b["size_adj_px"])
                     <= 2.0 * terms.max_spread + EPS)
        forfeited = not ms_ok
    sb = 0.0 if forfeited else b["share"]
    sa = 0.0 if forfeited else a["share"]
    return {"bid": b, "ask": a, "bid_share": sb, "ask_share": sa,
            "max_spread_ok": ms_ok, "forfeited": forfeited,
            "own_resting": bool(own_bids or own_asks)}


# ------------------------------------------------------------- trajectory

@dataclass
class Snapshot:
    """A book observation held for ``dt_s`` seconds. ``dt_unmeasured_s`` are
    further seconds in which we rested but no book was observed (the central
    estimate carries this snapshot's rate over them; the lower bound pays
    them nothing). ``n_sharing`` overrides the trajectory's divisor."""
    t: float
    bids: Sequence[Level]
    asks: Sequence[Level]
    own_bids: Sequence[Level] = ()
    own_asks: Sequence[Level] = ()
    dt_s: float = 1.0
    dt_unmeasured_s: float = 0.0
    n_sharing: Optional[int] = None


def hold_durations(times: Sequence[float], t_end: float,
                   max_hold_s: float) -> List[Tuple[float, float]]:
    """Per sorted sample time: (measured seconds, unmeasured seconds). A
    sample stands for at most ``max_hold_s`` seconds up to the next sample
    (or ``t_end``); the rest of the gap is unmeasured."""
    out = []
    for i, t in enumerate(times):
        nxt = times[i + 1] if i + 1 < len(times) else t_end
        gap = max(0.0, float(nxt) - float(t))
        m = min(gap, float(max_hold_s))
        out.append((m, gap - m))
    return out


def expected_reward(snapshots: Iterable[Snapshot], terms: ProgramTerms,
                    divisor: int = 1, own_in_public: bool = True) -> dict:
    """EXPECTED reward of our quote trajectory over the snapshots.

    usd_central = sum over snapshots of (dt + dt_unmeasured) x per-side
    budget x (bid share + ask share); usd_lower counts measured seconds
    only. Labelled EXPECTED, never credited."""
    c = lo = 0.0
    sec = {"measured": 0.0, "unmeasured": 0.0, "own_resting": 0.0,
           "paying_with_own": 0.0, "forfeited": 0.0, "unqualified_side": 0.0}
    by_side = {"bid": 0.0, "ask": 0.0}
    n = 0
    for s in snapshots:
        n += 1
        d = max(0.0, float(s.dt_s))
        du = max(0.0, float(s.dt_unmeasured_s))
        al = snapshot_allocation(s.bids, s.asks, s.own_bids, s.own_asks,
                                 terms, own_in_public)
        bud = budget_per_side_second(
            terms, s.n_sharing if s.n_sharing else divisor)
        rate_b, rate_a = bud * al["bid_share"], bud * al["ask_share"]
        lo += d * (rate_b + rate_a)
        c += (d + du) * (rate_b + rate_a)
        by_side["bid"] += (d + du) * rate_b
        by_side["ask"] += (d + du) * rate_a
        sec["measured"] += d
        sec["unmeasured"] += du
        if al["own_resting"]:
            sec["own_resting"] += d + du
            if al["bid_share"] + al["ask_share"] > 0:
                sec["paying_with_own"] += d + du
        if al["forfeited"]:
            sec["forfeited"] += d + du
        elif not (al["bid"]["qualifies"] and al["ask"]["qualifies"]):
            sec["unqualified_side"] += d + du
    return {"usd_central": c, "usd_lower": lo, "by_side_usd": by_side,
            "seconds": sec, "snapshots": n, "divisor": divisor,
            "program_id": terms.program_id, "label": LABEL_EXPECTED}


# ----------------------------------------------- logged share reconstruction

def competing_from_logged_share(share: float, probe_qty: float
                                ) -> Optional[float]:
    """Total score in a side's walk implied by a logged share of a probe of
    ``probe_qty`` at the touch: share = q / (q + others) -> others. None when
    the side did not qualify (share 0) or the share is unusable."""
    if share is None or not (0.0 < float(share) <= 1.0) or probe_qty <= 0:
        return None
    return float(probe_qty) * (1.0 / float(share) - 1.0)


def own_share_given_competing(own_score: float, competing: Optional[float],
                              own_already_counted: bool = False) -> float:
    """Our share of a side whose walk carries ``competing`` score besides a
    probe. ``own_already_counted``: our resting order was already in the
    book the share was computed on (upper reading)."""
    if competing is None or own_score <= 0:
        return 0.0
    if own_already_counted:
        return min(1.0, own_score / max(competing, own_score))
    return own_score / (competing + own_score)


# ------------------------------------------------------- payout grouping

def _utc_day(x: Any) -> str:
    if isinstance(x, datetime):
        d = x if x.tzinfo else x.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%d")
    if isinstance(x, (int, float)):
        return datetime.fromtimestamp(float(x), timezone.utc).strftime(
            "%Y-%m-%d")
    s = str(x or "")
    if len(s) >= 10 and "T" in s:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return _utc_day(d)
    return s[:10]


def payable_by_period_end_day(items: Iterable[Mapping[str, Any]],
                              floor: float = PAYOUT_FLOOR_USD,
                              key: str = "usd") -> dict:
    """Verified venue grouping: ONE group per account per UTC day on which
    the time period ENDS (``period_end``), every programme pooled; a group
    under ``floor`` pays nothing and is never carried over. Items: dicts with
    ``period_end`` (datetime, epoch or ISO) and ``key`` (USD)."""
    days: Dict[str, float] = {}
    for it in items or ():
        d = _utc_day(it.get("period_end"))
        days[d] = days.get(d, 0.0) + float(it.get(key) or 0.0)
    out = {d: {"usd": v, "payable_usd": v if v >= floor - EPS else 0.0,
               "status_expected": "PAID" if v >= floor - EPS else "SKIPPED"}
           for d, v in sorted(days.items())}
    return {"days": out,
            "usd": sum(v["usd"] for v in out.values()),
            "payable_usd": sum(v["payable_usd"] for v in out.values()),
            "grouping": "account_x_utc_period_end_day_no_carry",
            "label": LABEL_EXPECTED}


# ------------------------------------------- forecast vs venue (backtest)

def _q(xs: Sequence[float], p: float) -> Optional[float]:
    xs = sorted(xs)
    if not xs:
        return None
    i = (len(xs) - 1) * p
    lo, hi = int(math.floor(i)), int(math.ceil(i))
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


def compare_to_venue(rows: Iterable[Mapping[str, Any]],
                     cent_floor: float = 0.005) -> dict:
    """Forecast (EXPECTED) against the venue's COMPUTED amount per row.

    rows: ``forecast_usd`` (expected) and ``venue_usd`` (the venue row's
    amount, PAID or SKIPPED: the computed reward before the payout floor) and
    ``status``. Venue amounts are cent-rounded, so both sides are floored at
    ``cent_floor`` for the log error. Returns aggregate ratio venue /
    forecast, per-row log10(venue / forecast) quantiles, and the share of
    rows within 2x and 3x. PAID money is reported separately."""
    rs = [r for r in rows if r.get("forecast_usd") is not None
          and r.get("venue_usd") is not None]
    f = sum(float(r["forecast_usd"]) for r in rs)
    v = sum(float(r["venue_usd"]) for r in rs)
    paid = sum(float(r["venue_usd"]) for r in rs
               if str(r.get("status")) == "PAID")
    logs = [math.log10(max(float(r["venue_usd"]), cent_floor) /
                       max(float(r["forecast_usd"]), cent_floor))
            for r in rs]
    absl = [abs(x) for x in logs]
    return {"rows": len(rs), "forecast_usd": f, "venue_computed_usd": v,
            "venue_paid_usd": paid,
            "aggregate_ratio": (v / f) if f > 0 else None,
            "log10_ratio_p10": _q(logs, 0.10),
            "log10_ratio_p25": _q(logs, 0.25),
            "log10_ratio_median": _q(logs, 0.5),
            "log10_ratio_p75": _q(logs, 0.75),
            "log10_ratio_p90": _q(logs, 0.90),
            "median_abs_log10_error": _q(absl, 0.5),
            "within_2x": (sum(1 for x in absl if x <= math.log10(2) + EPS)
                          / len(absl)) if absl else None,
            "within_3x": (sum(1 for x in absl if x <= math.log10(3) + EPS)
                          / len(absl)) if absl else None,
            "label": "forecast = EXPECTED; venue = ACTUAL computed rows "
                     "(only PAID is money)"}


def cluster_bootstrap_ratio(rows: Sequence[Mapping[str, Any]],
                            n_boot: int = 2000, seed: int = 7,
                            cluster_key: str = "cluster") -> dict:
    """Aggregate venue/forecast ratio with a cluster bootstrap CI (clusters
    = ``cluster_key``, e.g. the UTC day). Deterministic for a seed."""
    import random
    rng = random.Random(seed)
    cl: Dict[Any, List[Mapping[str, Any]]] = {}
    for r in rows:
        cl.setdefault(r.get(cluster_key), []).append(r)
    keys = list(cl)
    if not keys:
        return {"ratio": None, "lo90": None, "hi90": None}

    def ratio(sample: Iterable[Any]) -> Optional[float]:
        f = v = 0.0
        for k in sample:
            for r in cl[k]:
                f += float(r["forecast_usd"])
                v += float(r["venue_usd"])
        return v / f if f > 0 else None

    bs = []
    for _ in range(n_boot):
        x = ratio(rng.choice(keys) for _ in keys)
        if x is not None:
            bs.append(x)
    return {"ratio": ratio(keys), "lo90": _q(bs, 0.05), "hi90": _q(bs, 0.95),
            "clusters": len(keys), "n_boot": n_boot}


# --------------------------------------- conservative net per capital-hour

def conservative_net_per_capital_hour(
        reward_expected_usd_h: float, matched_pair_usd_h: float,
        adverse_selection_usd_h: float, fees_usd_h: float,
        capital_usd: float, reward_lower_factor: float = 1.0,
        floor_cleared: bool = True) -> dict:
    """Conservative net $ per capital-hour of one opportunity.

    reward term = EXPECTED reward x ``reward_lower_factor`` (the lower
    confidence bound of venue/forecast from the backtest), and 0 when the
    account's UTC period-end day is not expected to clear the $1 floor at
    that lower bound (``floor_cleared`` False). Matched-pair economics are
    added, adverse selection and fees subtracted (all positive numbers in
    $/h). ``capital_usd`` = resting collateral + inventory carried. Returns
    None ratios when capital is not positive (unknown is not zero)."""
    rew = max(0.0, float(reward_expected_usd_h)) * max(
        0.0, float(reward_lower_factor)) if floor_cleared else 0.0
    net = rew + float(matched_pair_usd_h) - abs(
        float(adverse_selection_usd_h)) - abs(float(fees_usd_h))
    cap = float(capital_usd) if capital_usd is not None else 0.0
    return {"reward_lower_usd_h": rew, "net_usd_h": net,
            "capital_usd": cap,
            "net_usd_per_capital_hour": (net / cap) if cap > 0 else None,
            "label": "MODELLED conservative bound; expected reward is not "
                     "credited reward and modelled net is not realized P&L"}
