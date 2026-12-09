"""PMUS crypto combo scanner: family-agnostic settlement-state enumeration,
exact payoff floors, depth-limited combo search.  RESEARCH ONLY / READ-ONLY.

Extends the existing census (`src/polymarket_us_crypto_census.py`, which
enumerated only the long-dated `btc` series) and generalises the Kalshi
strike-ladder scan (`analysis/l5/kalshi_ladder/ladder_scan.py`, YES K1 + NO K2
on one expiry) to every PMUS crypto family the venue lists: up/down
(5m/15m/1h/4h/1d), hourly/daily/weekly strikes, hourly/daily/weekly ranges,
weekly/monthly one-touch, and the yearly `btc` series.

No orders, no credentials, no signed calls.  Every number it emits is a
snapshot or counterfactual figure.

SETTLEMENT MODEL (all from the market object; see REPORT.md for citations)
--------------------------------------------------------------------------
Every contract is a predicate "lo <= V < hi" on ONE settlement variable V,
where lo/hi are constants or another settlement variable:

* V = X(index, method, decimals, T): the index's settlement value at time T
  (`assetPriceTerms.windowEnd`).  Rules text: "in the last minute before T, 60
  <INDEX> prices are collected ... simple average ... rounded to the nearest
  N decimal places".  Every strike, range and up/down contract with the same
  (index, method, N, T) settles on the SAME number.
* ABOVE_BELOW strike K: YES iff X_T >= K ("exactly equal settles to Yes").
* RANGE [L, U] "inclusive of both bounds": X_T is on the 10^-N grid, so
  YES iff L <= X_T < U + 10^-N.  BELOW kind: X_T < U + unit.  ABOVE: X_T >= L.
* UP_DOWN: Up iff X_T >= X_{T0} with T0 = windowStart.  X_{T0} is a constant
  once published (`assetPriceTerms.priceToBeat`), otherwise a free variable.
* ONE_TOUCH: path variable M = running max (UP) / min (DOWN) of a TRIMMED
  60-s mean over the window.  It is a different method, so it is never linked
  to X_T here (no guarantee is claimed between touch and terminal contracts).

NO pays 1 exactly where YES pays 0.  Void / cancellation is NOT modelled; the
contract terms (CPC.pdf) were not read -> UNVERIFIED.

Different variables are independent: the enumerator takes the product of
their state spaces, so a cross-asset or unknown-reference combo never gets a
guaranteed floor it does not have.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction as F
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

ZERO, ONE = F(0), F(1)
QTY_STEP = F(1, 100)          # market `minimumTradeQty` 0.01 observed on every crypto market
MAX_STATES = 200_000

EXEC_SNAPSHOT = "EXECUTABLE-AT-SNAPSHOT"      # taker, displayed asks, both legs read together
COUNTERFACTUAL = "COUNTERFACTUAL"             # maker / unknown ref / stale books


# ---------------------------------------------------------------- variables
@dataclass(frozen=True)
class Var:
    """A settlement random variable.  Equal Vars are the same number."""
    kind: str                   # "X" terminal value, "MAX"/"MIN" path extremum
    index: str
    method: str                 # "simple_avg_60s" | "trimmed_mean_60s" | "unknown"
    decimals: Optional[int]
    t: str                      # observation time (X) or "start/end" (path)

    @property
    def domain(self) -> Tuple[str, str, Optional[int], str]:
        # X variables of one index/method/rounding are comparable (up/down
        # compares two of them); path variables only with themselves.
        return (self.index, self.method, self.decimals,
                "X" if self.kind == "X" else self.kind + "@" + self.t)

    @property
    def unit(self) -> Optional[F]:
        return None if self.decimals is None else F(1, 10 ** self.decimals)


Bound = Union[None, F, Var]


@dataclass(frozen=True)
class Contract:
    slug: str
    family: str                 # series slug, e.g. btc-strike-hourly
    asset: str
    market_type: str
    var: Var
    lo: Bound                   # YES iff lo <= var < hi   (None = unbounded)
    hi: Bound
    fee_coef: F
    tick: F
    verified: bool              # rules fully parsed (decimals + method)
    note: str = ""

    def yes(self, values: Dict[Var, F]) -> bool:
        v = values[self.var]
        lo = values[self.lo] if isinstance(self.lo, Var) else self.lo
        hi = values[self.hi] if isinstance(self.hi, Var) else self.hi
        return (lo is None or v >= lo) and (hi is None or v < hi)

    def pays(self, side: str, values: Dict[Var, F]) -> int:
        y = self.yes(values)
        return int(y) if side == "YES" else int(not y)

    def vars(self) -> List[Var]:
        return [x for x in (self.var, self.lo, self.hi) if isinstance(x, Var)]


def _fr(x: Any) -> Optional[F]:
    if x is None:
        return None
    if isinstance(x, dict):
        x = x.get("value")
    if x in (None, ""):
        return None
    return F(Decimal(str(x)))


_DEC_RE = re.compile(r"rounded to the nearest (\d+) decimal places")


def parse_method(description: str) -> Tuple[str, Optional[int]]:
    d = description or ""
    m = _DEC_RE.search(d)
    dec = int(m.group(1)) if m else None
    if "trimmed mean" in d:
        return "trimmed_mean_60s", dec
    if "simple average" in d and "60" in d:
        return "simple_avg_60s", dec
    return "unknown", dec


def contract_from_market(m: Dict[str, Any], family: str = "") -> Optional[Contract]:
    """Market object (GET /v1/events -> markets[]) -> Contract, or None."""
    t = m.get("assetPriceTerms") or {}
    mt = t.get("marketType") or ""
    index = t.get("indexSymbol") or ""
    asset = ((t.get("asset") or {}).get("symbol") or "").lower()
    method, dec = parse_method(m.get("description") or "")
    verified = method != "unknown" and dec is not None
    fee = _fr(m.get("feeCoefficient")) or F(0)
    tick = _fr(m.get("orderPriceMinTickSize")) or F(1, 100)
    common = dict(slug=m["slug"], family=family, asset=asset, market_type=mt,
                  fee_coef=fee, tick=tick)
    unit = F(1, 10 ** dec) if dec is not None else None
    if mt == "ASSET_PRICE_MARKET_TYPE_ONE_TOUCH":
        k = _fr(t.get("strike"))
        win = "%s/%s" % (t.get("windowStart"), t.get("windowEnd"))
        up = (t.get("direction") or "").endswith("UP")
        var = Var("MAX" if up else "MIN", index, method, dec, win)
        if k is None:
            return None
        if up:          # max >= K
            return Contract(var=var, lo=k, hi=None, verified=verified,
                            note="window starts at later of listing and windowStart", **common)
        if unit is None:
            return None
        return Contract(var=var, lo=None, hi=k + unit, verified=verified,  # min <= K
                        note="window starts at later of listing and windowStart", **common)
    var = Var("X", index, method, dec, t.get("windowEnd") or m.get("endDate") or "")
    if mt == "ASSET_PRICE_MARKET_TYPE_ABOVE_BELOW":
        k = _fr(t.get("strike"))
        return None if k is None else Contract(var=var, lo=k, hi=None, verified=verified, **common)
    if mt == "ASSET_PRICE_MARKET_TYPE_RANGE":
        lo, hi = _fr(t.get("rangeLower")), _fr(t.get("rangeUpper"))
        kind = t.get("rangeKind") or ""
        if hi is not None:
            if unit is None:
                return None
            hi = hi + unit
        if kind.endswith("ABOVE"):
            hi = None
        if kind.endswith("BELOW"):
            lo = None
        return Contract(var=var, lo=lo, hi=hi, verified=verified, **common)
    if mt == "ASSET_PRICE_MARKET_TYPE_UP_DOWN":
        ref = _fr(t.get("priceToBeat"))
        lo: Bound = ref if ref is not None else Var("X", index, method, dec, t.get("windowStart") or "")
        return Contract(var=var, lo=lo, hi=None, verified=verified,
                        note="" if ref is not None else "opening reference not yet published",
                        **common)
    return None


# ------------------------------------------------------- state enumeration
@dataclass
class State:
    values: Dict[Var, F]
    label: str


def _domain_grid(consts: Sequence[F], n_free: int, unit: Optional[F]) -> List[F]:
    """Grid on which every weak ordering of `n_free` free variables against
    `consts` (and each other) is realised.  With a rounding unit the grid
    contains only representable values, so cells narrower than one unit
    produce no state (they cannot occur)."""
    cs = sorted(set(consts))
    u = unit if unit is not None else F(1, 10 ** 9)
    k = max(1, n_free)
    pts: List[F] = list(cs)
    if not cs:
        return [F(j) for j in range(k)]
    pts += [cs[0] - u * j for j in range(1, k + 1)]
    pts += [cs[-1] + u * j for j in range(1, k + 1)]
    for a, b in zip(cs, cs[1:]):
        if unit is None:
            pts += [a + (b - a) * j / (k + 1) for j in range(1, k + 1)]
        else:
            inner = int((b - a) / u) - 1        # representable values strictly inside
            pts += [a + u * j for j in range(1, min(k, inner) + 1)]
    return sorted(set(pts))


def enumerate_states(contracts: Sequence[Contract]) -> List[State]:
    """Every distinguishable settlement state of the joint variables.

    Variables of different domains are independent (product); within one
    domain the grid realises every ordering against the constants."""
    vars_: List[Var] = []
    for c in contracts:
        for v in c.vars():
            if v not in vars_:
                vars_.append(v)
    by_dom: Dict[Any, List[Var]] = {}
    for v in vars_:
        by_dom.setdefault(v.domain, []).append(v)
    per_domain: List[List[Dict[Var, F]]] = []
    for dom, vs in by_dom.items():
        consts = [b for c in contracts for b in (c.lo, c.hi)
                  if isinstance(b, F) and c.var.domain == dom]
        grid = _domain_grid(consts, len(vs), vs[0].unit)
        n = len(grid) ** len(vs)
        if n > MAX_STATES:
            raise ValueError("state space too large: %d" % n)
        per_domain.append([dict(zip(vs, combo)) for combo in itertools.product(grid, repeat=len(vs))])
    states: List[State] = []
    total = 1
    for d in per_domain:
        total *= len(d)
    if total > MAX_STATES:
        raise ValueError("state space too large: %d" % total)
    seen = set()
    for parts in itertools.product(*per_domain):
        vals: Dict[Var, F] = {}
        for p in parts:
            vals.update(p)
        sig = tuple(c.yes(vals) for c in contracts)
        if sig in seen:
            continue
        seen.add(sig)
        states.append(State(vals, ",".join("%s=%s" % (v.t[-6:] if v.kind == "X" else v.kind, float(x))
                                           for v, x in vals.items())))
    return states


# ---------------------------------------------------------------- fees
def fee_raw(theta: F, qty: F, price: F) -> F:
    """theta * C * p * (1-p): PMUS taker formula (src/pmus_fees.py,
    docs.polymarket.us/fees)."""
    if qty <= 0 or price <= 0 or price >= 1:
        return ZERO
    return theta * qty * price * (1 - price)


def fee_venue(theta: F, qty: F, price: F) -> F:
    """Venue presentation: banker's rounding to the cent, per fill."""
    d = Decimal(fee_raw(theta, qty, price).numerator) / Decimal(fee_raw(theta, qty, price).denominator)
    return F(d.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN))


def fee_conservative(theta: F, qty: F, price: F) -> F:
    """Ceil to the cent: never below the venue's rounded charge."""
    c = fee_raw(theta, qty, price) * 100
    return F(-((-c.numerator) // c.denominator), 100)


def taker_theta(contract: Contract, account_theta: Optional[F] = None) -> F:
    """The larger of the market's own feeCoefficient and the account tier."""
    if account_theta is None:
        try:
            from src.pmus_fees import account_thetas
            account_theta = F(account_thetas()[0])
        except Exception:  # pragma: no cover
            account_theta = ZERO
    return max(contract.fee_coef, account_theta)


# ---------------------------------------------------------------- books
Level = Tuple[F, F]   # (price, qty)


@dataclass
class Book:
    """Long (YES) side book as served by GET /v1/markets/{slug}/book.
    Buying NO = selling YES: NO ask = 1 - YES bid, size = bid size.  (Market
    object check: marketSides[No].quote == 1 - bestBidQuote.)"""
    bids: List[Level]
    asks: List[Level]
    t: float = 0.0

    def asks_for(self, side: str) -> List[Level]:
        if side == "YES":
            return sorted(self.asks)
        return sorted((ONE - p, q) for p, q in self.bids)

    def bid_for(self, side: str) -> Optional[F]:
        if side == "YES":
            return max((p for p, _ in self.bids), default=None)
        a = min((p for p, _ in self.asks), default=None)
        return None if a is None else ONE - a


def book_from_payload(payload: Dict[str, Any], t: float = 0.0) -> Book:
    md = payload.get("marketData") or payload

    def lv(rows):
        out = []
        for r in rows or []:
            try:
                if isinstance(r, dict):
                    out.append((_fr(r["px"]), _fr(r["qty"])))
                else:
                    out.append((_fr(r[0]), _fr(r[1])))
            except (KeyError, TypeError, ValueError, IndexError):
                continue
        return [x for x in out if x[0] is not None and x[1] and x[1] > 0]
    return Book(lv(md.get("bids")), lv(md.get("offers") or md.get("asks")), t)


# ---------------------------------------------------------------- evaluator
@dataclass(frozen=True)
class Holding:
    slug: str
    side: str          # "YES" | "NO"
    qty: F
    cost: F            # all-in cost already paid (incl. fees)


@dataclass
class Leg:
    slug: str
    side: str
    qty: F
    fills: List[Level]          # (price, qty) levels swept
    fee: F                      # conservative fee for these fills
    notional: F

    @property
    def cost(self) -> F:
        return self.notional + self.fee

    def row(self) -> Dict[str, Any]:
        return {"slug": self.slug, "side": self.side, "qty": str(float(self.qty)),
                "fills": [[str(float(p)), str(float(q))] for p, q in self.fills],
                "avg_px": str(round(float(self.notional / self.qty), 6)) if self.qty else None,
                "notional": str(round(float(self.notional), 6)),
                "fee": str(round(float(self.fee), 4)), "cost": str(round(float(self.cost), 6))}


def sweep(contract: Contract, book: Book, side: str, qty: F, theta: F) -> Optional[Leg]:
    """Take `qty` from the displayed asks; None if depth is insufficient."""
    need, fills, notional, fee = qty, [], ZERO, ZERO
    for p, q in book.asks_for(side):
        if need <= 0:
            break
        take = min(need, q)
        fills.append((p, take))
        notional += p * take
        fee += fee_conservative(theta, take, p)
        need -= take
    if need > 0:
        return None
    return Leg(contract.slug, side, qty, fills, fee, notional)


@dataclass
class Evaluation:
    label: str
    legs: List[Leg]
    payoff_by_state: List[Tuple[str, F]]
    floor_payoff: F
    cost: F
    guaranteed_net: F            # min-state payoff - all-in cost (incl. inventory)
    delta_guaranteed: F          # improvement vs inventory alone
    max_net: F
    guaranteed: bool             # floor_payoff > 0 over EVERY state
    exec_label: str
    capital_locked: F

    def row(self) -> Dict[str, Any]:
        return {"label": self.label, "exec_label": self.exec_label,
                "legs": [l.row() for l in self.legs],
                "states": [{"state": s, "payoff": str(float(p))} for s, p in self.payoff_by_state],
                "floor_payoff": str(float(self.floor_payoff)),
                "cost_total": str(round(float(self.cost), 6)),
                "guaranteed_net": str(round(float(self.guaranteed_net), 6)),
                "delta_guaranteed": str(round(float(self.delta_guaranteed), 6)),
                "margin_per_unit_cost": (str(round(float(self.guaranteed_net / self.cost), 6))
                                         if self.cost else None),
                "max_net": str(round(float(self.max_net), 6)),
                "capital_locked": str(round(float(self.capital_locked), 6)),
                "guaranteed": self.guaranteed}


def evaluate(contracts: Dict[str, Contract], legs: Sequence[Leg],
             inventory: Sequence[Holding] = (), label: str = "",
             exec_label: str = EXEC_SNAPSHOT) -> Evaluation:
    """Full settlement payoff vector of inventory + legs against all-in cost.

    This is the controller-facing entry point: pass current inventory and a
    candidate action (one leg = single purchase, several = combo); compare
    `delta_guaranteed` across candidates."""
    involved = list({h.slug for h in inventory} | {l.slug for l in legs})
    cs = [contracts[s] for s in involved]
    states = enumerate_states(cs)
    inv_cost = sum((h.cost for h in inventory), ZERO)
    leg_cost = sum((l.cost for l in legs), ZERO)
    before, after = [], []
    for st in states:
        b = sum((h.qty * contracts[h.slug].pays(h.side, st.values) for h in inventory), ZERO)
        a = b + sum((l.qty * contracts[l.slug].pays(l.side, st.values) for l in legs), ZERO)
        before.append(b)
        after.append((st.label, a))
    floor_after = min(p for _, p in after)
    floor_before = min(before) if inventory else ZERO
    g_after = floor_after - inv_cost - leg_cost
    g_before = floor_before - inv_cost
    return Evaluation(label, list(legs), after, floor_after, leg_cost, g_after,
                      g_after - g_before, max(p for _, p in after) - inv_cost - leg_cost,
                      g_after > 0, exec_label, leg_cost)


# ---------------------------------------------------------------- grouping
def group_key(c: Contract) -> Tuple:
    return (c.var.index, c.var.method, c.var.decimals, c.var.kind, c.var.t)


def single_variable_groups(contracts: Iterable[Contract]) -> Dict[Tuple, List[Contract]]:
    """Contracts that settle on ONE variable with only constant bounds.
    Within such a group every guaranteed structure is a cover of the line."""
    g: Dict[Tuple, List[Contract]] = {}
    for c in contracts:
        if not c.verified or isinstance(c.lo, Var) or isinstance(c.hi, Var):
            continue
        g.setdefault(group_key(c), []).append(c)
    return g


def _pieces(c: Contract, side: str) -> List[Tuple[Optional[F], Optional[F]]]:
    if side == "YES":
        return [(c.lo, c.hi)]
    out = []
    if c.lo is not None:
        out.append((None, c.lo))
    if c.hi is not None:
        out.append((c.hi, None))
    return out


def cheapest_unit_cover(group: Sequence[Contract], price: Dict[Tuple[str, str], F]
                        ) -> Optional[Tuple[F, List[Tuple[str, str]]]]:
    """Cheapest set of (slug, side) whose payoff is >= 1 in every state of the
    group's variable, at per-unit prices `price` (ask + per-unit fee).

    Shortest path over breakpoints: a single-interval predicate [a, b) is an
    edge from any node in [a, b) to b.  Two-piece predicates (NO on an
    interior range) are handled as "this leg + cheapest cover of the gap"."""
    pts = sorted({b for c in group for b in (c.lo, c.hi) if b is not None})
    NEG, POS = "-inf", "+inf"
    nodes: List[Any] = [NEG] + pts + [POS]
    idx = {n: i for i, n in enumerate(nodes)}

    def node_of(x, is_lo):
        return (NEG if is_lo else POS) if x is None else x

    edges = []   # (start_idx, end_idx, cost, key)
    twop = []
    for c in group:
        for side in ("YES", "NO"):
            k = (c.slug, side)
            if k not in price:
                continue
            pcs = _pieces(c, side)
            if len(pcs) == 1:
                a, b = pcs[0]
                edges.append((idx[node_of(a, True)], idx[node_of(b, False)], price[k], k))
            elif len(pcs) == 2:
                twop.append((c, price[k], k))

    def dp(start: int, end: int):
        best = {start: (ZERO, [])}
        for i in range(start, end):
            if i not in best:
                continue
            ci, pi = best[i]
            for a, b, w, k in edges:
                if a <= i < b:
                    j = min(b, end)
                    if j not in best or ci + w < best[j][0]:
                        best[j] = (ci + w, pi + [k])
        return best.get(end)

    res = dp(0, len(nodes) - 1)
    for c, w, k in twop:          # NO-range covers outside [lo, hi): fill the gap
        sub = dp(idx[c.lo], idx[c.hi])
        if sub is not None and (res is None or w + sub[0] < res[0]):
            res = (w + sub[0], [k] + sub[1])
    return res


def _unit_prices(group, books, thetas, consumed) -> Dict[Tuple[str, str], Tuple[F, F]]:
    out = {}
    for c in group:
        b = books.get(c.slug)
        if b is None:
            continue
        for side in ("YES", "NO"):
            used = consumed.get((c.slug, side), ZERO)
            for p, q in b.asks_for(side):
                if q > used:
                    out[(c.slug, side)] = (p, q - used)
                    break
                used -= q
    return out


def scan_group(group: Sequence[Contract], books: Dict[str, Book],
               max_cost: Optional[F] = None, account_theta: Optional[F] = None,
               min_margin: F = ZERO) -> Optional[Evaluation]:
    """Depth-limited greedy accumulation of the cheapest unit cover while the
    marginal unit is strictly profitable after conservative fees.  Returns
    the aggregate combo (one Evaluation) or None if no unit is profitable."""
    cmap = {c.slug: c for c in group}
    thetas = {c.slug: taker_theta(c, account_theta) for c in group}
    consumed: Dict[Tuple[str, str], F] = {}
    total_cost = ZERO
    chosen_qty: Dict[Tuple[str, str], F] = {}
    for _ in range(500):
        top = _unit_prices(group, books, thetas, consumed)
        unit = {k: p + fee_raw(thetas[k[0]], ONE, p) for k, (p, _) in top.items()}
        cov = cheapest_unit_cover(group, unit)
        if cov is None or cov[0] >= ONE - min_margin:
            break
        keys = cov[1]
        q = min(top[k][1] for k in keys)
        q = F(int(q / QTY_STEP)) * QTY_STEP
        if max_cost is not None:
            room = max_cost - total_cost
            per = sum(unit[k] for k in keys)
            q = min(q, F(int(room / per / QTY_STEP)) * QTY_STEP) if per > 0 else q
        if q <= 0:
            break
        for k in keys:
            consumed[k] = consumed.get(k, ZERO) + q
            chosen_qty[k] = chosen_qty.get(k, ZERO) + q
        total_cost += q * cov[0]
    if not chosen_qty:
        return None
    def build(scale_steps: int):
        legs = []
        for (slug, side), q in chosen_qty.items():
            leg = sweep(cmap[slug], books[slug], side, q - QTY_STEP * scale_steps, thetas[slug])
            if leg is None or leg.qty <= 0:
                return None
            legs.append(leg)
        return legs
    legs = build(0)
    shrink = 0
    # conservative (ceil-cent) fees can push the exact cost over budget: trim
    while legs is not None and max_cost is not None and sum(l.cost for l in legs) > max_cost:
        shrink += 1
        legs = build(shrink) if all(q - QTY_STEP * shrink > 0 for q in chosen_qty.values()) else None
    if legs is None:
        return None
    ev = evaluate(cmap, legs, label="cover:" + "+".join("%s:%s" % k for k in chosen_qty))
    return ev if ev.guaranteed_net > 0 else None


def rank_actions(contracts: Dict[str, Contract], books: Dict[str, Book],
                 inventory: Sequence[Holding] = (), unit_qty: F = ONE,
                 max_cost: Optional[F] = None, account_theta: Optional[F] = None
                 ) -> List[Evaluation]:
    """Controller-facing ranking: every single purchase (unit_qty at displayed
    asks) and every positive cover combo, each evaluated against the SAME
    inventory, sorted by improvement of the guaranteed net floor."""
    out: List[Evaluation] = []
    for slug, c in contracts.items():
        b = books.get(slug)
        if b is None:
            continue
        th = taker_theta(c, account_theta)
        for side in ("YES", "NO"):
            leg = sweep(c, b, side, unit_qty, th)
            if leg is None or (max_cost is not None and leg.cost > max_cost):
                continue
            try:
                out.append(evaluate(contracts, [leg], inventory, label="single:%s:%s" % (slug, side)))
            except ValueError:
                continue
    for g in single_variable_groups(contracts.values()).values():
        ev = scan_group(g, books, max_cost=max_cost, account_theta=account_theta)
        if ev is not None:
            if inventory:
                ev = evaluate(contracts, ev.legs, inventory, label=ev.label)
            out.append(ev)
    out.sort(key=lambda e: e.delta_guaranteed, reverse=True)
    return out


# ---------------------------------------------------------------- live scan
def discover(http) -> List[Tuple[str, Dict[str, Any]]]:
    """Every open crypto market, via the existing census discovery
    (`crypto_series` + `open_markets`), kept only where the venue's own
    `assetPriceTerms.asset.assetClass` says CRYPTO."""
    from src.polymarket_us_crypto_census import crypto_series, open_markets
    import time as _t
    out = []
    for s in crypto_series(http):
        for m in open_markets(http, s["id"]):
            t = m.get("assetPriceTerms") or {}
            if (t.get("asset") or {}).get("assetClass") == "ASSET_CLASS_CRYPTO":
                out.append((s.get("slug") or "", m))
        _t.sleep(0.25)
    return out


def scan_once(http, gateway: str = "https://gateway.polymarket.us",
              max_cost: Optional[F] = None, pause_s: float = 0.12,
              max_span_s: float = 30.0) -> Dict[str, Any]:
    """One full read-only pass: discover, read books group by group, report
    every group's cheapest top-of-book unit cover (diagnostic) and every
    positive depth-limited cover (opportunity rows)."""
    import time as _t
    mk = discover(http)
    contracts: Dict[str, Contract] = {}
    for fam, m in mk:
        c = contract_from_market(m, fam)
        if c is not None:
            contracts[c.slug] = c
    now_iso = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # skip variables already observed (expired terminal groups); path groups keep "start/end"
    groups = {k: g for k, g in single_variable_groups(contracts.values()).items()
              if k[3] != "X" or k[4] > now_iso}
    rows, diag = [], []
    for key, g in sorted(groups.items(), key=lambda kv: str(kv[0])):
        if len(g) < 1:
            continue
        books: Dict[str, Book] = {}
        t0 = _t.time()
        for c in g:
            r = http.get("%s/v1/markets/%s/book" % (gateway, c.slug))
            if r.status_code == 200:
                books[c.slug] = book_from_payload(r.json(), _t.time())
            _t.sleep(pause_s)
        span = _t.time() - t0
        top = _unit_prices(g, books, None, {})
        unit = {k: p + fee_raw(taker_theta(contracts[k[0]]), ONE, p) for k, (p, _) in top.items()}
        cov = cheapest_unit_cover(g, unit)
        fams = sorted({c.family for c in g})
        diag.append({"group": [str(x) for x in key], "families": fams, "n": len(g),
                     "books": len(books), "read_span_s": round(span, 1),
                     "best_unit_cover_cost_incl_fee": None if cov is None else round(float(cov[0]), 4),
                     "best_unit_cover_legs": None if cov is None else ["%s:%s" % k for k in cov[1]],
                     "best_unit_cover_cost_no_fee": None if cov is None else
                     round(float(sum(top[k][0] for k in cov[1])), 4)})
        ev = scan_group(g, books, max_cost=max_cost)
        if ev is not None:
            ev.exec_label = EXEC_SNAPSHOT if span <= max_span_s else COUNTERFACTUAL + ":BOOK_READ_SPAN"
            row = ev.row()
            row.update({"group": [str(x) for x in key], "families": fams, "read_span_s": round(span, 1)})
            rows.append(row)
    return {"observed_at_utc": __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc).isoformat(),
            "markets": len(contracts), "groups": len(groups), "opportunities": rows, "groups_diag": diag,
            "inventory": inventory_table(contracts)}


def inventory_table(contracts: Dict[str, Contract]) -> List[Dict[str, Any]]:
    agg: Dict[Tuple, Dict[str, Any]] = {}
    for c in contracts.values():
        k = (c.family, c.asset, c.market_type, c.var.index, c.var.method, c.var.decimals)
        a = agg.setdefault(k, {"family": c.family, "asset": c.asset, "type": c.market_type,
                               "index": c.var.index, "method": c.var.method,
                               "decimals": c.var.decimals, "markets": 0, "expiries": set(),
                               "fee_coef": set(), "verified": True})
        a["markets"] += 1
        a["expiries"].add(c.var.t)
        a["fee_coef"].add(str(float(c.fee_coef)))
        a["verified"] &= c.verified
    out = []
    for a in agg.values():
        a["expiries"] = sorted(a["expiries"])
        a["fee_coef"] = sorted(a["fee_coef"])
        out.append(a)
    return sorted(out, key=lambda a: a["family"])


if __name__ == "__main__":  # pragma: no cover
    import argparse
    import json
    import httpx
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-cost", default=None)
    a = ap.parse_args()
    with httpx.Client(timeout=20, headers={"User-Agent": "readonly-crypto-combo-scan/1.0"}) as h:
        res = scan_once(h, max_cost=F(a.max_cost) if a.max_cost else None)
    with open(a.out, "a") as f:
        f.write(json.dumps(res, default=str) + "\n")
    print(json.dumps({"markets": res["markets"], "groups": res["groups"],
                      "opportunities": len(res["opportunities"])}))


# ------------------------------------------------- maker-side counterfactual
def maker_bid_cover(group: Sequence[Contract], books: Dict[str, Book]
                    ) -> Optional[Tuple[F, List[Tuple[str, str]]]]:
    """Cheapest guaranteed unit cover if EVERY leg were bought as a maker at
    the current best bid (maker fee 0, no rebate).  COUNTERFACTUAL: it needs
    every leg to fill, and nothing here says they would."""
    price = {}
    for c in group:
        b = books.get(c.slug)
        if b is None:
            continue
        for side in ("YES", "NO"):
            p = b.bid_for(side)
            if p is not None and p > 0:
                price[(c.slug, side)] = p
    return cheapest_unit_cover(group, price)


def near_money(markets: Sequence[Dict[str, Any]], n: int) -> List[str]:
    """Recorder-coverage helper (proposal only): the n slugs of one event whose
    displayed YES mid is closest to 0.5, read from the event payload's own
    bestBidQuote/bestAskQuote, so selection needs no extra GET."""
    scored = []
    for m in markets:
        b, a = _fr(m.get("bestBidQuote")), _fr(m.get("bestAskQuote"))
        if b is None and a is None:
            continue
        mid = ((b or ZERO) + (a if a is not None else ONE)) / 2
        scored.append((abs(mid - F(1, 2)), m.get("slug")))
    scored.sort(key=lambda x: (x[0], str(x[1])))
    return [s for _, s in scored[:max(0, n)] if s]
