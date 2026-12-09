"""Category-specific unpaired-inventory caps + adaptive inventory management
for the Sports Win-Win controller (SHADOW / OFFLINE ONLY, default OFF).
Issue #251.

Flags (both default OFF; with both off nothing in this module is consulted
and the controller behaves exactly as before):
  PMUS_SPORTS_UNPAIRED_CAPS=1      per sport/category cap on UNPAIRED
                                   contracts and UNPAIRED notional.
  PMUS_SPORTS_ADAPTIVE_INVENTORY=1 (only together with the caps flag)
                                   shrink same-side adds as the unpaired
                                   residual grows, stop them near the cap,
                                   and tighten a category's cap after
                                   realized (settled) residual losses.
  PMUS_SPORTS_UNPAIRED_CAPS_JSON   optional override of the cap table,
                                   e.g. {"cfb": {"qty": 0, "usd": 0}}.

Why (analysis/l5/sports_economics/MARKET_DECOMP.md, b6465031): paid-only
net -$41.01 over 242 audited markets; pairs roughly break-even (+$0.60
gross pair margin); the loss is the filled residual/unpaired tail
(residual settled -$61.23; worst 10 markets = 64% of the loss), mostly
setkameua, itfwo, cfb and cs2. The decomposition recommends a hard
per-category residual cap with re-admission only on new settled evidence.

What this does NOT do: it never restricts a COMPLETE (an add on the short
side up to the equalising quantity always passes; completion is preferred),
it never places/cancels/amends anything, and it never uses rewards. The cap
numbers below are research placeholders derived from one small sample,
NOT authorized limits and NOT a profit rule.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from decimal import Decimal as D, ROUND_DOWN
from typing import Any, Dict, Mapping, Optional, Tuple

FLAG_CAPS = "PMUS_SPORTS_UNPAIRED_CAPS"
FLAG_ADAPTIVE = "PMUS_SPORTS_ADAPTIVE_INVENTORY"
ENV_JSON = "PMUS_SPORTS_UNPAIRED_CAPS_JSON"
ZERO = D(0)

# Same grouping as analysis/l5/sports_economics/market_decomp.py.
CATEGORIES = {
    "tennis": "atp atpdb wta wtadb itfme itfwo utr".split(),
    "table_tennis": "setkamecz setkamemd setkameua wtt".split(),
    "esports": "cs2 dota2 valorant".split(),
    "us_major": "nba nfl nhl cfb cbb".split(),
    "soccer_other": "lal sea engnl ligaf acb testcr".split(),
}
CATEGORY_OF = {s: c for c, ss in CATEGORIES.items() for s in ss}

# Cap table: lookup order sport -> category -> "default".
# qty = max unpaired contracts after the add; usd = max unpaired notional
# (held average cost of the heavy side) after the add.
#  * loss-tail sports in the decomposition (setkameua -9.86, itfwo -7.73,
#    cfb -7.57, cs2 -4.11 net): 0 -> no NEW unpaired; completion only.
#  * tennis / table tennis categories (net -15.02 / -11.08, 300 s markout
#    -3.9c for tennis): half the default.
#  * everything else: default (no category is net positive at size).
DEFAULT_CAPS: Dict[str, Dict[str, str]] = {
    "default": {"qty": "10", "usd": "5"},
    "tennis": {"qty": "5", "usd": "2.5"},
    "table_tennis": {"qty": "5", "usd": "2.5"},
    "setkameua": {"qty": "0", "usd": "0"},
    "itfwo": {"qty": "0", "usd": "0"},
    "cfb": {"qty": "0", "usd": "0"},
    "cs2": {"qty": "0", "usd": "0"},
}
ADAPTIVE_DEFAULTS = {
    "shrink_start": D("0.25"),  # start shrinking at 25% of the cap used
    "stop_frac": D("0.80"),     # no same-side add at >= 80% of the cap
    "loss_step_usd": D("2"),    # each $2 of realized residual loss ...
    "tighten": D("0.5"),        # ... halves the category's cap
    "min_qty": D("1"),          # caps below this become 0 (excluded)
}


def _on(env: Mapping[str, str], k: str) -> bool:
    return (env.get(k) or "0").strip().lower() in ("1", "true", "yes", "on")


def sport_of(slug: str) -> str:
    return slug.split("-")[1] if slug.startswith("aec-") else slug.split("-")[0]


def category_of(sport: str) -> str:
    return CATEGORY_OF.get(sport, "other")


def _d(v: Any) -> D:
    return v if isinstance(v, D) else D(str(v or 0))


@dataclass
class CategoryLedger:
    """Realized (SETTLED) residual losses per sport and category. Fed only
    from settlement-audited numbers; never from marks, shadow or rewards."""
    losses: Dict[str, D] = field(default_factory=dict)

    def record_settled_residual(self, sport: str, pnl_usd: Any) -> None:
        p = _d(pnl_usd)
        if p >= 0:
            return
        for k in (sport, category_of(sport)):
            self.losses[k] = self.losses.get(k, ZERO) - p

    def loss(self, key: str) -> D:
        return self.losses.get(key, ZERO)


@dataclass
class UnpairedPolicy:
    caps: Dict[str, Dict[str, D]]
    adaptive: bool = False
    params: Dict[str, D] = field(default_factory=lambda: dict(ADAPTIVE_DEFAULTS))
    ledger: CategoryLedger = field(default_factory=CategoryLedger)
    qty_step: D = D("0.01")

    def base_cap(self, sport: str) -> Tuple[D, D, str]:
        for k in (sport, category_of(sport), "default"):
            if k in self.caps:
                return self.caps[k]["qty"], self.caps[k]["usd"], k
        return ZERO, ZERO, "none"

    def cap(self, sport: str) -> Tuple[D, D, str]:
        """Effective cap: the base cap, tightened (adaptive only) by the
        worse of the sport's and the category's realized residual losses."""
        q, u, key = self.base_cap(sport)
        if not self.adaptive:
            return q, u, key
        lost = max(self.ledger.loss(sport), self.ledger.loss(category_of(sport)))
        steps = int(lost / self.params["loss_step_usd"]) if \
            self.params["loss_step_usd"] > 0 else 0
        f = self.params["tighten"] ** steps if steps else D(1)
        q, u = q * f, u * f
        if q < self.params["min_qty"]:
            q, u = ZERO, ZERO
        return q, u, key + ("|tightened:%d" % steps if steps else "")

    def allowed_add(self, sport: str, pos: Mapping[str, Any],
                    cost: Mapping[str, Any], side: str, px: Any,
                    qty: Any) -> Tuple[D, str]:
        """Largest part of a BUY of `qty` `side` at `px` that this policy
        allows. Completion (short side, up to the equalising quantity) is
        never restricted; anything that adds unpaired inventory is capped."""
        px, qty = _d(px), _d(qty)
        py, pn = _d(pos.get("YES")), _d(pos.get("NO"))
        held, opp = (py, pn) if side == "YES" else (pn, py)
        complete = max(ZERO, min(qty, opp - held))   # reduces unpaired
        rest = qty - complete
        if rest <= 0:
            return qty, "unpaired:completion"
        unp = max(ZERO, held + complete - opp)       # 0 after completion
        heavy_cost = _d(cost.get(side))
        avg = heavy_cost / held if held > 0 else px
        unp_usd = unp * avg
        qcap, ucap, key = self.cap(sport)
        room_q = max(ZERO, qcap - unp)
        room_u = max(ZERO, (ucap - unp_usd) / px) if px > 0 else room_q
        allow = min(rest, room_q, room_u)
        reason = "unpaired:cap[%s]" % key
        if self.adaptive and qcap > 0:
            used = unp / qcap
            if used >= self.params["stop_frac"]:
                allow, reason = ZERO, "unpaired:adaptive_stop[%s]" % key
            elif used > self.params["shrink_start"]:
                f = (self.params["stop_frac"] - used) / (
                    self.params["stop_frac"] - self.params["shrink_start"])
                allow = min(allow, rest * f)
                reason = "unpaired:adaptive_shrink[%s]" % key
        allow = (allow / self.qty_step).to_integral_value(
            rounding=ROUND_DOWN) * self.qty_step
        kept = complete + max(ZERO, allow)
        if kept >= qty:
            return qty, "unpaired:within_cap[%s]" % key
        return kept, reason


def parse_caps(raw: Optional[str]) -> Dict[str, Dict[str, D]]:
    table = {k: dict(v) for k, v in DEFAULT_CAPS.items()}
    if raw:
        try:
            over = json.loads(raw)
            if isinstance(over, dict):
                for k, v in over.items():
                    if isinstance(v, dict):
                        table.setdefault(str(k), dict(table["default"]))
                        table[str(k)].update({kk: v[kk] for kk in ("qty", "usd")
                                              if kk in v})
        except Exception:                                 # noqa: BLE001
            pass                    # fail closed to the (tighter) defaults
    out = {}
    for k, v in table.items():
        try:
            q, u = D(str(v["qty"])), D(str(v["usd"]))
            if not (q.is_finite() and u.is_finite()) or q < 0 or u < 0:
                raise ValueError
        except Exception:                                 # noqa: BLE001
            q = D(DEFAULT_CAPS.get(k, DEFAULT_CAPS["default"])["qty"])
            u = D(DEFAULT_CAPS.get(k, DEFAULT_CAPS["default"])["usd"])
        out[k] = {"qty": q, "usd": u}
    return out


def policy_from_env(env: Mapping[str, str] = os.environ,
                    ledger: Optional[CategoryLedger] = None
                    ) -> Optional[UnpairedPolicy]:
    """None (feature OFF) unless PMUS_SPORTS_UNPAIRED_CAPS=1."""
    if not _on(env, FLAG_CAPS):
        return None
    return UnpairedPolicy(caps=parse_caps(env.get(ENV_JSON)),
                          adaptive=_on(env, FLAG_ADAPTIVE),
                          ledger=ledger or CategoryLedger())
