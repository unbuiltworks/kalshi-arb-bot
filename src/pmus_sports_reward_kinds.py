"""Reward-eligible sports market inventory BY KIND (pure; stdlib only; no I/O).

Default off by construction: nothing in the engine imports this module. It is
an offline/read-only discovery helper for `analysis/l5/sports/reward_select/
discover_kinds.py`, which feeds it the PUBLIC gateway listing
(`/v1/events?slug=` markets) and `/v1/incentives?symbols=` programmes.

Why a kind map: moneyline economics (our only settled evidence) must not be
assumed for spreads, totals, props or set/period winners. Every figure built
on top of this is MODELLED until our own fills on that kind settle.
"""
from __future__ import annotations

import statistics
from typing import Any, Dict, Iterable, Mapping, Optional

KINDS = ("moneyline", "spread", "total", "prop", "other_derivative", "futures")


def kind_of(sports_market_type: Optional[str]) -> str:
    """Coarse kind of a venue `sportsMarketType` string."""
    t = str(sports_market_type or "").strip().lower()
    if t == "futures":
        return "futures"
    if "_player_" in t:
        return "prop"
    if "spread" in t or "handicap" in t:
        return "spread"
    if "total" in t or "race_to" in t:
        return "total"
    if t == "moneyline" or t.endswith(("full_game_winner", "full_time_winner",
                                       "match_winner")):
        return "moneyline"
    return "other_derivative"


def _med(v: Iterable[Any]) -> Optional[float]:
    xs = [float(x) for x in v if x is not None]
    return round(statistics.median(xs), 4) if xs else None


def inventory(markets: Mapping[str, Mapping[str, Any]],
              programs: Mapping[str, Mapping[str, Any]]) -> Dict[str, Any]:
    """{kind: {markets, eligible, by_period: {period: n, pool/target/
    maxSpread/discount medians}}}. `markets` = {slug: {"type": ...}},
    `programs` = {slug: incentives row with `timePeriods`}."""
    out: Dict[str, Any] = {k: {"markets": 0, "eligible": 0, "by_period": {}}
                           for k in KINDS}
    acc: Dict[tuple, Dict[str, list]] = {}
    for slug, m in markets.items():
        k = kind_of(m.get("type"))
        out[k]["markets"] += 1
        p = programs.get(slug)
        if not p:
            continue
        out[k]["eligible"] += 1
        for tp in p.get("timePeriods") or ():
            a = acc.setdefault((k, str(tp.get("period"))),
                               {"pool": [], "target": [], "maxSpread": [],
                                "df": [], "n": []})
            a["n"].append(1)
            a["pool"].append(tp.get("rewardPool"))
            a["target"].append(tp.get("targetSize"))
            a["maxSpread"].append(tp.get("maxSpread"))
            a["df"].append(tp.get("discountFactor"))
    for (k, per), a in sorted(acc.items()):
        out[k]["by_period"][per] = {
            "n": len(a["n"]),
            "pool_median": _med(a["pool"]),
            "pool_sum": round(sum(float(x) for x in a["pool"]
                                  if x is not None), 2),
            "target_median": _med(a["target"]),
            "maxSpread_median": _med(a["maxSpread"]),
            "maxSpread_unset": sum(1 for x in a["maxSpread"] if x is None),
            "discount_median": _med(a["df"])}
    return out


def modelled_usd_per_contract_hour(pool: float, period_hours: float,
                                   bid_share: float, ask_share: float) -> float:
    """MODELLED, never money: pool spread evenly over the period, our share
    of each side (from pmus_sports_rewards.quote_shares with 1 contract at
    each touch), per resting contract (2 contracts). Ignores the UTC-day $1
    floor, competition changes, fills and adverse selection."""
    if period_hours <= 0:
        return 0.0
    return float(pool) / period_hours * 0.5 * (bid_share + ask_share) / 2.0
