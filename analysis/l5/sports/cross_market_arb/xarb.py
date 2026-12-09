"""Cross-market (combinatorial) arbitrage model for PMUS sports events.

READ-ONLY RESEARCH. Nothing here places, quotes or cancels an order.

Model
-----
A full-game PMUS sports market is a predicate on the FINAL SCORE (h, a)
(home, away), overtime included, NHL shootout counted as one goal for the
winner -- every leg admitted here must say so in its own settlement text,
otherwise it is refused. Admitted families (exact relationships only):

  moneyline   YES = long team wins; tie -> 0.50 when the rules text says so
  spread      YES = team margin + line > 0       (half-point lines only)
  total       YES = h + a > line                 (half-point lines only)
  team_total  YES = team score > line            (half-point lines only)
  margin      YES = team wins by lo..hi (or lo+) (basketball winning margin)

Period markets (halves, quarters, NHL periods), player props, race-to,
overtime-yes/no and soccer 90-minute markets need extra state variables and
are NOT in this model (they are counted, not priced).

Joint outcomes: every (h, a) on a grid large enough that every predicate is
constant beyond it (see `grid_bound`), ties only where the moneyline text
defines a tie payoff. States are de-duplicated by payoff signature. The VOID
state (postponed > 48 h, cancelled) settles EVERY leg at the venue's
"last fair market price" -- venue discretion, not a score -- so no portfolio
is exactly riskless in it; it is reported, never assumed away.

Execution model (PMUS, docs.polymarket.us): one instrument per market.
Buy YES = lift the offer; buy NO = hit the bid (sell the instrument short),
costing 1 - bid of buying power (full collateralisation, no offset relief).
Taker fee 0.0695 * p * (1 - p) per contract at the instrument trade price
(API flat coefficient; app Tier-1 is 0.11 -- `theta` is a parameter).
The 70% API taker rebate and maker rebates are NOT counted.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

TAKER_THETA = 0.0695
OT_TEXT = "overtime is included if played"
SHOOTOUT_TEXT = "shootout will count as one goal for the winning team"


class Refusal(Exception):
    pass


@dataclass
class Leg:
    """One market as a predicate on the final score.

    kind: moneyline | spread | total | team_total | margin
    team: 'home' | 'away' | None ; line: float ; lo/hi for margin (hi=None
    means open-ended). tie_value: YES payoff on a tie (moneyline only)."""
    slug: str
    kind: str
    team: Optional[str] = None
    line: Optional[float] = None
    lo: Optional[int] = None
    hi: Optional[int] = None
    tie_value: Optional[float] = None
    bid: Optional[float] = None
    ask: Optional[float] = None
    notes: List[str] = field(default_factory=list)

    def thresholds(self) -> List[float]:
        out = []
        for v in (self.line, self.lo, self.hi):
            if v is not None:
                out.append(abs(float(v)))
        return out

    def yes_payoff(self, h: np.ndarray, a: np.ndarray) -> np.ndarray:
        own, opp = (h, a) if self.team == "home" else (a, h)
        if self.kind == "moneyline":
            out = (own > opp).astype(float)
            if self.tie_value is not None:
                out = np.where(own == opp, self.tie_value, out)
            return out
        if self.kind == "spread":
            return ((own - opp + self.line) > 0).astype(float)
        if self.kind == "total":
            return ((h + a) > self.line).astype(float)
        if self.kind == "team_total":
            return (own > self.line).astype(float)
        if self.kind == "margin":
            m = own - opp
            ok = m >= self.lo
            if self.hi is not None:
                ok &= m <= self.hi
            return ok.astype(float)
        raise Refusal("kind:%s" % self.kind)


# ------------------------------------------------------------ outcome grid
def grid_bound(legs: Sequence[Leg]) -> int:
    """N such that enumerating 0 <= h, a <= N reaches every payoff signature.

    Every predicate is a threshold (or interval) in h, a, h-a or h+a with
    |threshold| <= C. A state with h > N = 2C + 4 has the signature of a
    state inside the grid: h, a, h+a thresholds saturate at C + 1 and the
    margin only matters inside [-C-1, C+1], which is reachable with both
    scores <= 2C + 4."""
    c = max([t for lg in legs for t in lg.thresholds()] + [1.0])
    return int(math.ceil(c)) * 2 + 4


def enumerate_states(legs: Sequence[Leg], allow_ties: bool
                     ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(Y, reps, counts): Y[s, j] = YES payoff of leg j in unique state s,
    reps[s] = one representative (h, a), counts = grid states per class."""
    n = grid_bound(legs)
    h, a = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij")
    h, a = h.ravel(), a.ravel()
    if not allow_ties:
        keep = h != a
        h, a = h[keep], a[keep]
    cols = np.stack([lg.yes_payoff(h, a) for lg in legs], axis=1) \
        if legs else np.zeros((len(h), 0))
    Y, idx, counts = np.unique(cols, axis=0, return_index=True,
                               return_counts=True)
    reps = np.stack([h[idx], a[idx]], axis=1)
    return Y, reps, counts


# ------------------------------------------------------------- fees/costs
def taker_fee(p: float, theta: float = TAKER_THETA) -> float:
    return theta * p * (1.0 - p)


def side_cost(price_yes: float, side: str, theta: float = TAKER_THETA
              ) -> float:
    """Buying-power cost per contract of taking `side` at instrument price
    `price_yes` (the ask for YES, the bid for NO), fee included."""
    base = price_yes if side == "yes" else 1.0 - price_yes
    return base + taker_fee(price_yes, theta)


# --------------------------------------------------------------------- LP
@dataclass
class Result:
    value: float                  # touch: min-payout/cost - 1 ; depth: $
    cost: float
    min_payout: float
    positions: List[Tuple[str, str, float, float]]  # slug, side, px, qty
    n_states: int


def _solve(cost: np.ndarray, pay: np.ndarray, ub: Optional[np.ndarray],
           budget: Optional[float], equal: bool = False):
    """max z - c.x  s.t. z <= pay[s].x  for all s, 0 <= x <= ub,
    c.x <= budget (c.x == budget if `equal`). Returns (x, z) or None."""
    from scipy.optimize import linprog
    k = len(cost)
    c = np.concatenate([cost, [-1.0]])
    A = np.hstack([-pay, np.ones((pay.shape[0], 1))])
    b = np.zeros(pay.shape[0])
    aeq = beq = None
    if budget is not None and equal:
        aeq = np.concatenate([cost, [0.0]])[None, :]
        beq = np.array([budget])
    elif budget is not None:
        A = np.vstack([A, np.concatenate([cost, [0.0]])])
        b = np.concatenate([b, [budget]])
    bounds = [(0, None if ub is None else float(u)) for u in
              (ub if ub is not None else [None] * k)] + [(None, None)]
    r = linprog(c, A_ub=A, b_ub=b, A_eq=aeq, b_eq=beq, bounds=bounds,
                method="highs")
    if r.status != 0:
        return None
    return r.x[:k], r.x[k]


def touch_arb(legs: Sequence[Leg], allow_ties: bool,
              theta: float = TAKER_THETA) -> Optional[Result]:
    """Best guaranteed return per $1 of buying power at the touch.

    value = min payout / cost - 1 of the best portfolio (> 0 is an arb)."""
    vars_ = []
    for j, lg in enumerate(legs):
        if lg.ask is not None and 0 < lg.ask < 1:
            vars_.append((j, "yes", lg.ask, side_cost(lg.ask, "yes", theta)))
        if lg.bid is not None and 0 < lg.bid < 1:
            vars_.append((j, "no", lg.bid, side_cost(lg.bid, "no", theta)))
    if not vars_:
        return None
    Y, reps, _ = enumerate_states(legs, allow_ties)
    pay = np.stack([Y[:, j] if s == "yes" else 1.0 - Y[:, j]
                    for j, s, _, _ in vars_], axis=1)
    cost = np.array([v[3] for v in vars_])
    sol = _solve(cost, pay, None, 1.0, equal=True)
    if sol is None:
        return None
    x, z = sol
    spent = float(cost @ x)
    pos = [(legs[j].slug, s, px, float(q))
           for (j, s, px, _), q in zip(vars_, x) if q > 1e-9]
    return Result(float(z) / spent - 1.0, spent, float(z), pos, len(Y))


def depth_arb(legs: Sequence[Leg], books: Mapping[str, Mapping[str, list]],
              allow_ties: bool, theta: float = TAKER_THETA,
              budget: Optional[float] = None) -> Optional[Result]:
    """Maximum guaranteed $ profit walking displayed depth.

    books[slug] = {'bids': [(px, qty)...], 'offers': [(px, qty)...]};
    each level is its own variable capped at its quantity."""
    vars_ = []
    for j, lg in enumerate(legs):
        bk = books.get(lg.slug) or {}
        for px, q in bk.get("offers") or []:
            if 0 < px < 1 and q > 0:
                vars_.append((j, "yes", px, side_cost(px, "yes", theta), q))
        for px, q in bk.get("bids") or []:
            if 0 < px < 1 and q > 0:
                vars_.append((j, "no", px, side_cost(px, "no", theta), q))
    if not vars_:
        return None
    Y, _, _ = enumerate_states(legs, allow_ties)
    pay = np.stack([Y[:, j] if s == "yes" else 1.0 - Y[:, j]
                    for j, s, _, _, _ in vars_], axis=1)
    cost = np.array([v[3] for v in vars_])
    ub = np.array([v[4] for v in vars_])
    sol = _solve(cost, pay, ub, budget)
    if sol is None:
        return None
    x, z = sol
    spent = float(cost @ x)
    pos = [(legs[j].slug, s, px, float(q))
           for (j, s, px, _, _), q in zip(vars_, x) if q > 1e-6]
    return Result(float(z) - spent, spent, float(z), pos, len(Y))


def payoff_by_state(legs: Sequence[Leg], positions, allow_ties: bool):
    """Payoff vector of a held portfolio over the unique states."""
    Y, reps, _ = enumerate_states(legs, allow_ties)
    ix = {lg.slug: j for j, lg in enumerate(legs)}
    v = np.zeros(len(Y))
    for slug, side, _px, q in positions:
        col = Y[:, ix[slug]]
        v += q * (col if side == "yes" else 1.0 - col)
    return v, reps


def leg_risk(legs: Sequence[Leg], positions, allow_ties: bool,
             theta: float = TAKER_THETA) -> Dict[str, float]:
    """Worst settlement P&L if exactly one market's legs never fill and the
    others do (the partial-execution exposure), keyed by the missing slug;
    plus 'first_leg_only' worst case for each slug filled alone."""
    out = {}
    slugs = sorted({p[0] for p in positions})
    for miss in slugs:
        held = [p for p in positions if p[0] != miss]
        v, _ = payoff_by_state(legs, held, allow_ties)
        c = sum(side_cost(px, s, theta) * q for _, s, px, q in held)
        out["missing:" + miss] = float(v.min() - c)
    for only in slugs:
        held = [p for p in positions if p[0] == only]
        v, _ = payoff_by_state(legs, held, allow_ties)
        c = sum(side_cost(px, s, theta) * q for _, s, px, q in held)
        out["only:" + only] = float(v.min() - c)
    return out


# --------------------------------------------------- PMUS market -> Leg
_WM = re.compile(r"-wm-([a-z0-9]+)-(\d+)(?:-(\d+)|p)$")


def _q(m: Mapping[str, Any], k: str) -> Optional[float]:
    v = m.get(k)
    if isinstance(v, Mapping):
        v = v.get("value")
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def event_teams(markets: Sequence[Mapping[str, Any]], event_slug: str
                ) -> Tuple[str, str]:
    """(away, home) abbreviations from the moneyline slug aec-lg-away-home-date."""
    for m in markets:
        s = str(m.get("slug") or "")
        if s.startswith("aec-"):
            p = s.split("-")
            return p[2], p[3]
    raise Refusal("no_moneyline")


def leg_from_market(m: Mapping[str, Any], away: str, home: str) -> Leg:
    """Admit one PMUS market as an exact score predicate, or raise Refusal.

    Uses src.pmus_market_types.classify for spreads and totals (its checks:
    half-point lines, every line carrier agrees, text matches line, fg
    period text says overtime included)."""
    slug = str(m.get("slug") or "")
    t = str(m.get("sportsMarketType") or "")
    desc = " ".join(str(m.get("description") or "").lower().split())
    sport = t.split("_")[0]
    if sport not in ("basketball", "football", "hockey"):
        raise Refusal("sport:%s" % sport)
    if m.get("closed") or str(m.get("status") or "") not in (
            "", "MARKET_STATUS_OPEN"):
        raise Refusal("not_open")
    side = lambda ab: "home" if ab == home else "away" if ab == away \
        else None  # noqa: E731
    bid, ask = _q(m, "bestBidQuote"), _q(m, "bestAskQuote")
    if sport == "hockey" and t != "hockey_team_full_game_winner" and \
            SHOOTOUT_TEXT not in desc:
        raise Refusal("hockey_shootout_rule_missing")
    if slug.startswith("aec-") and t.endswith("full_game_winner"):
        longs = [s for s in m.get("marketSides") or [] if s.get("long")]
        ab = str(((longs[0].get("team") or {}).get("abbreviation")
                  if longs else "") or "").lower()
        if side(ab) is None:
            raise Refusal("moneyline_team")
        ot = OT_TEXT if sport != "hockey" else \
            "overtime and any shootout are included if played"
        if ot not in desc:
            raise Refusal("overtime_rule_unverified")
        tie = 0.5 if "ends in a tie, the market will settle to $0.50" \
            in desc else None
        return Leg(slug, "moneyline", side(ab), tie_value=tie, bid=bid,
                   ask=ask)
    if t.endswith("game_winning_margin"):
        mm = _WM.search(slug)
        if not mm or side(mm.group(1)) is None or OT_TEXT not in desc:
            raise Refusal("margin_unparsed")
        lo, hi = int(mm.group(2)), (int(mm.group(3)) if mm.group(3)
                                    else None)
        want = ("wins by a margin of %d-%d points" % (lo, hi)) if hi \
            else ("wins by a margin of %d or more points" % lo)
        if want not in desc or lo < 1:
            raise Refusal("margin_text_mismatch")
        return Leg(slug, "margin", side(mm.group(1)), lo=lo, hi=hi,
                   bid=bid, ask=ask)
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from src import pmus_market_types as PMT
    try:
        spec = PMT.classify(m)
    except PMT.Refusal as e:
        raise Refusal(str(e))
    if spec["period"] != "fg" or spec["kind"] not in (
            "spread", "total", "team_total"):
        raise Refusal("kind_or_period:%s/%s" % (spec["kind"], spec["period"]))
    team = side(spec["team"]["abbr"]) if spec.get("team") else None
    if spec["kind"] != "total" and team is None:
        raise Refusal("team_unmapped")
    return Leg(slug, spec["kind"], team, line=float(spec["line"]),
               bid=bid, ask=ask)


def event_legs(event: Mapping[str, Any]) -> Tuple[List[Leg], Dict[str, int],
                                                    bool]:
    """(legs, refusal counts, allow_ties) for one event detail payload."""
    ms = [m for m in event.get("markets") or [] if isinstance(m, Mapping)]
    away, home = event_teams(ms, str(event.get("slug")))
    legs, refused = [], {}
    for m in ms:
        try:
            legs.append(leg_from_market(m, away, home))
        except Refusal as e:
            k = str(e).split(":")[0]
            refused[k] = refused.get(k, 0) + 1
    ml = [lg for lg in legs if lg.kind == "moneyline"]
    allow_ties = bool(ml and ml[0].tie_value is not None)
    return legs, refused, allow_ties


def crossed_books(legs: Sequence[Leg], theta: float = TAKER_THETA) -> int:
    """'Market rebalancing' on PMUS: buying YES at the ask and NO at 1-bid
    costs 1 + (ask - bid) + fees, so it is an arb only on a crossed book
    (bid > ask + fees). Count those."""
    n = 0
    for lg in legs:
        if lg.bid is not None and lg.ask is not None and \
                lg.bid - lg.ask > taker_fee(lg.ask, theta) + \
                taker_fee(lg.bid, theta):
            n += 1
    return n
