"""Real Polymarket US market discovery and observation loader.

Fetches live markets, BBO/book, and incentive programs from public endpoints.
Does not require authentication. Does not place orders.
"""
from __future__ import annotations

import json
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal as D
from typing import Any, Dict, List, Optional


GATEWAY = "https://gateway.polymarket.us"
INCENTIVES = "https://api.prod.polymarketexchange.com"


def _get(url: str, timeout: int = 15) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": "pmus-ranker/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


@dataclass
class VenueObservation:
    slug: str
    question: str = ""
    category: str = ""
    game_start: Optional[str] = None
    end_date: Optional[str] = None
    # BBO
    best_bid: Optional[D] = None
    best_ask: Optional[D] = None
    last_trade: Optional[D] = None
    shares_traded: D = D("0")
    open_interest: D = D("0")
    bid_shares_at_touch: D = D("0")
    ask_shares_at_touch: D = D("0")
    observation_ts: Optional[str] = None
    # Incentive
    reward_pool: D = D("0")
    discount_factor: D = D("0.3")
    target_size: D = D("0")
    max_spread: Optional[D] = None
    period: str = ""
    program_id: str = ""
    # Derived
    mid: Optional[D] = None
    spread: Optional[D] = None
    fair_proxy: Optional[D] = None  # last or mid; not independent
    fair_confidence: float = 0.4
    notes: str = ""

    def __post_init__(self) -> None:
        if self.best_bid is not None and self.best_ask is not None:
            self.mid = (self.best_bid + self.best_ask) / 2
            self.spread = self.best_ask - self.best_bid
            self.fair_proxy = self.last_trade or self.mid


def fetch_active_incentives(page_size: int = 400) -> List[Dict[str, Any]]:
    url = f"{INCENTIVES}/v1/incentives?pageSize={page_size}&statuses=active"
    data = _get(url)
    return data.get("programs", [])


def fetch_bbo(slug: str) -> Dict[str, Any]:
    url = f"{GATEWAY}/v1/markets/{slug}/bbo"
    return _get(url)


def discover_markets(
    prefer_categories: Optional[List[str]] = None,
    min_pool: D = D("10"),
    max_markets: int = 20,
    sleep_s: float = 0.15,
) -> List[VenueObservation]:
    """Return live observations for active reward-eligible markets.

    Prefers NBA/NFL/sports with recent activity. Rate-limited.
    """
    prefer_categories = prefer_categories or ["nba", "nfl"]
    programs = fetch_active_incentives()
    observations: List[VenueObservation] = []

    # Prioritize today's or near-term high-pool sports
    scored = []
    for p in programs:
        slug = p.get("marketSlug") or ""
        tps = p.get("timePeriods") or [{}]
        tp = tps[0]
        pool = D(str(tp.get("rewardPool") or 0))
        if pool < min_pool:
            continue
        priority = 0
        if any(c in slug.lower() for c in prefer_categories):
            priority += 10
        if "2026-11-30" in slug or "2026-12-01" in slug:
            priority += 5
        scored.append((priority, pool, p))

    scored.sort(key=lambda x: (-x[0], -x[1]))

    for _, _, p in scored[: max_markets * 2]:
        if len(observations) >= max_markets:
            break
        slug = p.get("marketSlug") or ""
        try:
            bbo_data = fetch_bbo(slug)
            md = bbo_data.get("marketData") or {}
            tp = (p.get("timePeriods") or [{}])[0]
            obs = VenueObservation(
                slug=slug,
                category=p.get("subcategory") or p.get("category") or "",
                best_bid=D(str(md.get("bestBid", {}).get("value") or "0")) if md.get("bestBid") else None,
                best_ask=D(str(md.get("bestAsk", {}).get("value") or "0")) if md.get("bestAsk") else None,
                last_trade=D(str(md.get("lastTradePx", {}).get("value") or "0")) if md.get("lastTradePx") else None,
                shares_traded=D(str(md.get("sharesTraded") or 0)),
                open_interest=D(str(md.get("openInterest") or 0)),
                bid_shares_at_touch=D(str(md.get("bidShares") or 0)),
                ask_shares_at_touch=D(str(md.get("askShares") or 0)),
                observation_ts=md.get("lastPriceSample", {}).get("ts"),
                reward_pool=D(str(tp.get("rewardPool") or 0)),
                discount_factor=D(str(tp.get("discountFactor") or "0.3")),
                target_size=D(str(tp.get("targetSize") or 0)),
                max_spread=D(str(tp["maxSpread"])) if tp.get("maxSpread") is not None else None,
                period=str(tp.get("period") or ""),
                program_id=str(tp.get("programId") or ""),
                notes="Public API observation. Fair proxy is last/mid, not independent model. Pool may be shared across program markets.",
            )
            if obs.best_bid and obs.best_ask and obs.best_bid > 0:
                observations.append(obs)
            time.sleep(sleep_s)
        except Exception as exc:
            # Skip on rate limit or missing
            continue

    return observations


def load_recorded_tape_summary(path: str) -> Dict[str, Any]:
    """Placeholder for existing tape infrastructure.

    In production this would load from the recorder / analysis/l5 tapes.
    Returns empty dict if unavailable so caller can fall back.
    """
    # Existing repo has analysis/l5 but no live tape mounted here.
    return {"available": False, "note": "No recorded tape mounted in this environment; using live public observations only."}
