"""Rank CURRENTLY ACTIVE sports GAME markets on L5-relevant signals.

OWNER 2026-09-10: "Rank currently active sports/game markets by L5-relevant
flow, two-sided activity, movement, spread/depth, completion opportunity,
time remaining, and current incentive eligibility. Prioritize actual games
over futures. Do not optimize for raw session count or liquidity rewards."

WHAT IS DELIBERATELY NOT A SCORING TERM. Reward pool, program eligibility,
target size, discount factor. `incentive_program` is carried as a REPORTED
column so a reader can see it; it never moves a market up the ranking. Nor
does anything that rewards attempt count -- the ordering key is opportunity
per market, not markets per hour.
(Exception, DEFAULT OFF: ``rank(..., by="net_per_capital_hour")`` or
PMUS_RANK_NET_PER_CAPITAL_HOUR=1 orders the same eligible set by conservative
net $ per capital-hour, where the EXPECTED reward enters only at its lower
bound and only when the $1 floor is cleared. With the flag off the ordering
is exactly the flow order above.)

THE TWO MEASUREMENTS THAT ARE NOT PROXIES
-----------------------------------------
1. FLOW is real traded notional. `/v1/markets/<slug>/book` carries a `stats`
   block with cumulative `notionalTraded`; differencing it across two
   snapshots minutes apart gives dollars actually traded per minute. The
   existing universe ranker (src/pmus_universe_rank.py) documents this term
   as unavailable on the public gateway and scores it 0. It is available.

2. COMPLETION MARGIN is the spread itself, not a proxy for it. PMUS quotes
   on YES, and a NO buy at p is the complement of a YES sell at 1-p -- the
   convention pmus_q1_executor_v4.outcome_bbo already encodes. So a maker
   joining both touches pays

       maker_pair_cost = best_bid + (1 - best_ask) = 1 - spread

   and the spread IS the matched-pair margin of a <=$1.00 completion. A
   one-cent spread is a one-cent margin on a one-dollar pair.

WHY `offers`, NOT `asks`. The venue serves sell depth under `offers`.
Reading `asks` returns [] on every market and is indistinguishable from a
genuinely one-sided book -- the repo already fixed this once in
src/pmus_sports_offers_hotfix.py (OWNER 5534675078). A book parsed the wrong
way here would silently disqualify the entire universe.

This module RANKS. It selects nothing, submits nothing, and is not on the
probe's deploy watch path.
"""
from __future__ import annotations

import datetime
import re
import statistics as st
from typing import Any, Mapping, Optional, Sequence

# R5F's own entry band, mirrored here so the ranking answers "what could the
# LIVE engine actually enter", not "what looks good in the abstract".
BAND_LO, BAND_HI = 0.25, 0.75
MIN_BAND_FRACTION = 0.5
PAIR_CEILING = 1.00

# SETTLEMENT HORIZON, from the market's own dated slug.
#
# MEASURED 2026-09-10T21:0xZ over the 18 markets R5F worked that day: all 17
# whose slug date was that day or the previous one had EXPIRED; the single
# market still OPEN was dated 2026-09-08 -- a four-day County Championship
# fixture, 69.5h old, and ALREADY ~48h old when the engine admitted it. It
# then held the only acquisition slot for 5h20m while sitting outside the
# entry band, so the engine could not even work the position it was guarding.
#
# The signal was available at admission time and nothing was reading it.
#
# CALIBRATION IS THIN AND SAYING SO IS PART OF THE GATE: n=18 with exactly
# ONE positive case. 48h is chosen because the next-oldest market that
# settled cleanly was 38h old at admission (aec-itfme-...-2026-09-09), so a
# 24h rule would have refused a market that was fine. That is a 10-hour
# margin on one observation -- enough to exclude multi-day formats, not
# enough to call the threshold tuned.
MAX_MARKET_AGE_H = 48.0


def _f(x: Any) -> Optional[float]:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _ts(x: Any) -> Optional[datetime.datetime]:
    try:
        return datetime.datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def touch(side_levels: Optional[Sequence[Mapping[str, Any]]]) -> tuple:
    """(price, qty) at the touch, or (None, None). An empty or unparseable
    level is absent, never zero -- a 0.00 price would read as a free side."""
    if not side_levels:
        return None, None
    lvl = side_levels[0]
    px = lvl.get("px")
    px = px.get("value") if isinstance(px, Mapping) else px
    return _f(px), _f(lvl.get("qty"))


def maker_pair_cost(best_bid: Optional[float],
                    best_ask: Optional[float]) -> Optional[float]:
    """What a maker pays to hold one matched pair by joining BOTH touches.

    Returns None unless both sides exist: a one-sided book has no pair cost,
    and defaulting it to a number would let an uncompletable market rank.
    """
    if best_bid is None or best_ask is None:
        return None
    return best_bid + (1.0 - best_ask)


def flow_usd_per_min(snap_a: Mapping[str, Any],
                     snap_b: Mapping[str, Any],
                     min_window_min: float = 0.5) -> Optional[float]:
    """Real traded notional per minute between two book snapshots.

    None -- not 0.0 -- when it cannot be established: a missing counter and
    a genuinely quiet market must not collapse into the same answer, because
    the first is ignorance and the second is evidence.
    """
    na, nb = _f(snap_a.get("notional_traded")), _f(snap_b.get("notional_traded"))
    ta, tb = _ts(snap_a.get("transact_time")), _ts(snap_b.get("transact_time"))
    if None in (na, nb) or ta is None or tb is None:
        return None
    mins = (tb - ta).total_seconds() / 60.0
    if mins < min_window_min:
        return None
    return max(0.0, nb - na) / mins


def hour_shape(history: Sequence[Mapping[str, Any]]) -> dict:
    """Movement and band occupancy from per-minute quote history.

    `longPrice` is the Yes display price from the best ask; `shortPrice` is
    one minus the best bid. So yes_bid = 1 - shortPrice and yes_ask =
    longPrice, and their gap is the spread the venue says these two
    deliberately preserve.
    """
    mids, spreads = [], []
    for p in history or []:
        lp, sp = _f(p.get("longPrice")), _f(p.get("shortPrice"))
        if lp is None or sp is None:
            continue
        yes_bid, yes_ask = 1.0 - sp, lp
        mids.append((yes_bid + yes_ask) / 2.0)
        spreads.append(yes_ask - yes_bid)
    if not mids:
        return {"points": 0, "mid_stdev": None, "mid_range": None,
                "median_spread": None, "in_band_fraction": None}
    return {
        "points": len(mids),
        "mid_stdev": st.pstdev(mids) if len(mids) > 2 else None,
        "mid_range": max(mids) - min(mids),
        "median_spread": st.median(spreads),
        "in_band_fraction": sum(1 for m in mids
                                if BAND_LO <= m <= BAND_HI) / len(mids),
    }


# The date is NOT always the last token. `aec-atp-a-b-2026-09-10` ends with
# it, but `atc-ucl-fen-rom-2026-09-10-rom` and
# `astatc-ucl-mnu-sab1-2026-09-10-cor-all-gt9pt5` carry an outcome suffix
# after it. An end-anchored pattern parsed every one of those as UNDATED and
# -- because undated is refused -- emptied the entire live UCL slate: 32 of
# 32 eligible markets dropped. Search anywhere and take the LAST date found.
_SLUG_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def market_age_hours(slug: str, now: Optional[datetime.datetime] = None):
    """Hours since the date in the slug, or None when there is no date.

    None is NOT young. A slug carrying no date tells us nothing about the
    format's length, and the eligibility gate treats that as a refusal --
    the ranker has thousands of candidates and no reason to guess.
    """
    found = _SLUG_DATE.findall(str(slug or ""))
    if not found:
        return None
    y, mo, d = found[-1]
    now = now or datetime.datetime.now(datetime.timezone.utc)
    when = datetime.datetime(int(y), int(mo), int(d),
                             tzinfo=datetime.timezone.utc)
    return (now - when).total_seconds() / 3600.0


def within_settlement_horizon(slug: str, now=None,
                              max_age_h: float = MAX_MARKET_AGE_H) -> bool:
    """Refuse multi-day formats. A market dated in the FUTURE is a pre-game
    listing and is fine -- age is negative, not old."""
    age = market_age_hours(slug, now)
    if age is None:
        return False
    return age <= max_age_h


def is_game(market: Mapping[str, Any]) -> bool:
    """Actual games only. OWNER: "Prioritize actual games over futures."
    A future is excluded by TYPE, never by how far away its date is -- a
    season-long future carries a gameStartTime like everything else."""
    return not str(market.get("sportsMarketTypeV2") or "").endswith("FUTURE")


def eligibility(row: Mapping[str, Any]) -> dict:
    """R5F-eligibility, each gate reported by name so a zero-length result
    says WHICH gate emptied it rather than just being empty."""
    checks = {
        "state_open": row.get("state") == "MARKET_STATE_OPEN",
        "two_sided": row.get("bid") is not None and row.get("ask") is not None,
        "pair_at_or_below_ceiling":
            (row.get("maker_pair_cost") is not None
             and row["maker_pair_cost"] <= PAIR_CEILING),
        "in_band": (row.get("in_band_fraction") or 0.0) >= MIN_BAND_FRACTION,
        "flow_observed": (row.get("flow_usd_per_min") or 0.0) > 0.0,
        # a settlement horizon measured in DAYS can consume the whole live
        # budget at one acquisition slot -- see MAX_MARKET_AGE_H
        "within_settlement_horizon": within_settlement_horizon(
            row.get("slug"), row.get("now")),
    }
    return {"eligible": all(checks.values()), "checks": checks,
            "failed": sorted(k for k, v in checks.items() if not v)}


def rank(rows: Sequence[Mapping[str, Any]], by: Optional[str] = None) -> list:
    """Eligible markets, most contemporaneous flow first.

    Flow is the ordering key on purpose. The other signals are GATES or
    reported context: a market either can be entered and completed or it
    cannot, and among those that can, the one where dollars are actually
    changing hands is where a first leg gets filled and a complement gets
    met. Blending them into one weighted score would hide which term
    actually moved a market up.

    ``by="net_per_capital_hour"`` (or env PMUS_RANK_NET_PER_CAPITAL_HOUR=1;
    DEFAULT OFF) orders the SAME eligible set by conservative net $ per
    capital-hour instead -- see ``net_per_capital_hour``. Eligibility gates
    are unchanged; markets whose economics are unknown keep flow order after
    every market whose economics are known.
    """
    elig = [r for r in rows if eligibility(r)["eligible"]]
    mode = by or ("net_per_capital_hour" if net_rank_enabled() else "flow")
    if mode == "flow":
        return sorted(elig, key=lambda r: -(r.get("flow_usd_per_min") or 0.0))
    if mode != "net_per_capital_hour":
        raise ValueError("unknown rank mode %r" % (mode,))
    scored = [(net_per_capital_hour(r), r) for r in elig]

    def key(sr):
        v, r = sr
        return (0 if v is not None else 1,
                -(v if v is not None else 0.0),
                -(r.get("flow_usd_per_min") or 0.0))
    out = []
    for v, r in sorted(scored, key=key):
        rr = dict(r)
        rr["net_usd_per_capital_hour"] = v
        out.append(rr)
    return out


# ------------------------------------------------------------------------
# DEFAULT-OFF: conservative net $ per capital-hour (issue #251 review).
#
# Ranks by (EXPECTED reward at its LOWER bound + matched-pair economics -
# adverse selection - fees) / capital, never by volume or pair count. The
# reward term comes from src/pmus_reward_allocation (time-aligned, per-second
# normalised qualified score against the shared programme budget) times the
# lower 90% bound of venue/forecast from the backtest on our own venue rows
# (reports/pmus_reward_allocation_model_20261205.md), and it is ZERO unless
# the caller asserts ``reward_floor_cleared`` (the account's UTC period-end
# day clears the $1 minimum at that lower bound). EXPECTED reward is not
# credited reward; modelled net is not realized P&L. Ranking only: nothing
# here selects, sizes or submits.
NET_RANK_ENV = "PMUS_RANK_NET_PER_CAPITAL_HOUR"
REWARD_LOWER_FACTOR = 0.56     # backtest lower 90% bound, day clusters
NET_FIELDS = ("reward_expected_usd_h", "matched_pair_usd_h",
              "adverse_selection_usd_h", "fees_usd_h", "capital_usd")


def net_rank_enabled() -> bool:
    import os
    return os.getenv(NET_RANK_ENV, "0").strip() == "1"


def net_per_capital_hour(row: Mapping[str, Any],
                         reward_lower_factor: Optional[float] = None
                         ) -> Optional[float]:
    """Conservative net $ per capital-hour of one row, or None when any input
    is missing or capital is not positive (unknown is not zero).

    Row fields ($/h unless stated): reward_expected_usd_h (EXPECTED, from
    pmus_reward_allocation), matched_pair_usd_h, adverse_selection_usd_h,
    fees_usd_h, capital_usd ($), reward_floor_cleared (bool; absent = False,
    so the reward term is 0)."""
    from src import pmus_reward_allocation as RA
    vals = [_f(row.get(k)) for k in NET_FIELDS]
    if any(v is None for v in vals):
        return None
    rew, mp, adv, fee, cap = vals
    f = REWARD_LOWER_FACTOR if reward_lower_factor is None \
        else reward_lower_factor
    return RA.conservative_net_per_capital_hour(
        rew, mp, adv, fee, cap, reward_lower_factor=f,
        floor_cleared=bool(row.get("reward_floor_cleared", False))
    )["net_usd_per_capital_hour"]


# ------------------------------------------------------------------------
# DEFAULT-OFF: reward-aware single-slot allocation (6 Dec 2026,
# reports/pmus_esports_reward_eval_20261206.md).
#
# Live work is ONE market at a time. Given the capital available, the
# per-market cap and the candidates' conservative economics, which market
# (and quote size) should hold the single slot -- or should the slot stay
# empty? The answer is "empty" unless a candidate's FAMILY has passed the
# pre-registered reward-model rule (``family_pass``) AND its own conservative
# net $/h is positive. Expected reward enters only at its lower bound and only
# when the $1 floor clears (``net_per_capital_hour`` semantics). An open
# residual blocks any new first leg elsewhere (CLAUDE.md: no new first leg
# while unrelated residual exposure exists). Ranking/recommendation only:
# nothing here sizes beyond the candidate's own q, arms or submits.
SLOT_ALLOC_ENV = "PMUS_REWARD_SLOT_ALLOCATOR"
SLOT_LABEL = ("MODELLED recommendation; expected reward is not credited "
              "reward and modelled net is not realized P&L")


def slot_allocator_enabled() -> bool:
    import os
    return os.getenv(SLOT_ALLOC_ENV, "0").strip() == "1"


def conservative_net_usd_h(row: Mapping[str, Any]) -> Optional[float]:
    """Conservative net $/h of one candidate (same inputs as
    ``net_per_capital_hour``; ``reward_lower_factor`` per row, default
    REWARD_LOWER_FACTOR). None when an input is unknown."""
    from src import pmus_reward_allocation as RA
    vals = [_f(row.get(k)) for k in NET_FIELDS]
    if any(v is None for v in vals):
        return None
    rew, mp, adv, fee, cap = vals
    f = _f(row.get("reward_lower_factor"))
    return RA.conservative_net_per_capital_hour(
        rew, mp, adv, fee, cap,
        reward_lower_factor=REWARD_LOWER_FACTOR if f is None else f,
        floor_cleared=bool(row.get("reward_floor_cleared", False))
    )["net_usd_h"]


def allocate_single_slot(candidates: Sequence[Mapping[str, Any]],
                         capital_usd: float, per_market_cap_usd: float,
                         incumbent: Optional[str] = None,
                         min_net_usd_h: float = 0.0,
                         switch_margin_usd_h: float = 0.0) -> dict:
    """Pick at most ONE (market, q) candidate for the live slot.

    Candidate fields: slug, the NET_FIELDS ($/h; capital_usd = resting
    collateral + carried inventory for that q), reward_floor_cleared,
    reward_lower_factor (optional), family_pass (bool, the pre-registered
    family verdict), residual_shares (open residual on that market, 0 if
    none), q (optional).

    Order of rules:
      1. a candidate holding open residual keeps the slot (work it out;
         never open a first leg elsewhere while it exists);
      2. admissible = family_pass and capital_usd <= min(capital,
         per-market cap) and conservative net $/h known and > min_net_usd_h;
      3. best = highest conservative net $/h (ties: net per capital-hour,
         then slug); the incumbent keeps the slot unless the best beats it
         by more than ``switch_margin_usd_h``;
      4. nothing admissible -> NO_SLOT (hold cash), with the best blocked
         candidate and the gate that blocked it.
    """
    limit = min(float(capital_usd), float(per_market_cap_usd))
    held = [c for c in candidates or []
            if (_f(c.get("residual_shares")) or 0.0) > 1e-9]
    if held:
        h = held[0]
        return {"decision": "KEEP_RESIDUAL", "slug": h.get("slug"),
                "q": h.get("q"), "net_usd_h": conservative_net_usd_h(h),
                "reason": "open residual must be worked before any new "
                          "first leg", "label": SLOT_LABEL}
    scored, blocked = [], []
    for c in candidates or []:
        net = conservative_net_usd_h(c)
        cap = _f(c.get("capital_usd"))
        why = None
        if not c.get("family_pass"):
            why = "family has not passed the pre-registered rule"
        elif cap is None or cap <= 0:
            why = "capital unknown"
        elif cap > limit + 1e-12:
            why = "capital %.2f > min(capital, per-market cap) %.2f" % (
                cap, limit)
        elif net is None:
            why = "economics unknown"
        elif net <= min_net_usd_h:
            why = "conservative net %.4f $/h <= %.4f" % (net, min_net_usd_h)
        rec = {"slug": c.get("slug"), "q": c.get("q"), "net_usd_h": net,
               "net_per_capital_h": (net / cap) if (net is not None and cap)
               else None, "capital_usd": cap}
        if why:
            rec["blocked_by"] = why
            blocked.append(rec)
        else:
            scored.append(rec)
    scored.sort(key=lambda r: (-r["net_usd_h"],
                               -(r["net_per_capital_h"] or 0.0),
                               str(r["slug"])))
    if not scored:
        bb = sorted(blocked, key=lambda r: -(r["net_usd_h"]
                                             if r["net_usd_h"] is not None
                                             else -1e9))
        return {"decision": "NO_SLOT", "slug": None,
                "reason": "no admissible candidate (%d considered)"
                          % len(blocked),
                "best_blocked": bb[0] if bb else None, "label": SLOT_LABEL}
    best = scored[0]
    inc = next((r for r in scored if r["slug"] == incumbent), None)
    if inc is not None and inc is not best and \
            best["net_usd_h"] - inc["net_usd_h"] <= switch_margin_usd_h:
        best = inc
        reason = "incumbent kept (challenger within switch margin)"
    else:
        reason = "highest conservative net $/h among %d admissible" % \
            len(scored)
    return {"decision": "ALLOCATE", "slug": best["slug"], "q": best["q"],
            "net_usd_h": best["net_usd_h"],
            "net_per_capital_h": best["net_per_capital_h"],
            "capital_usd": best["capital_usd"], "reason": reason,
            "ranked": scored, "label": SLOT_LABEL}


def slot_recommendation(rows: Sequence[Mapping[str, Any]], capital_usd: float,
                        per_market_cap_usd: float,
                        incumbent: Optional[str] = None) -> Optional[dict]:
    """Selector-path hook. None unless PMUS_REWARD_SLOT_ALLOCATOR=1 (DEFAULT
    OFF). Applies the same eligibility gates as ``rank`` and then
    ``allocate_single_slot``; a market already holding residual is kept
    whatever its eligibility."""
    if not slot_allocator_enabled():
        return None
    cands = [r for r in rows or []
             if eligibility(r)["eligible"]
             or (_f(r.get("residual_shares")) or 0.0) > 1e-9]
    return allocate_single_slot(cands, capital_usd, per_market_cap_usd,
                                incumbent=incumbent)
