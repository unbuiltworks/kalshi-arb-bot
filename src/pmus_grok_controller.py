"""Grok decision step (reviewed and corrected, 30 Nov 2026).

An alternative QUOTE PROPOSER for the sports controller. It never places,
cancels, reserves or reconciles anything and owns no inventory: the engine
(src/pmus_sports_two_sided.py, PMUS_GROK_ENGINE=1) passes it the durable
book's position, the resting and reserved orders, an independent fair band
and the public book, and every proposal it returns still goes through the
engine's own gates (intl guard, depth, pause, pin, campaign caps,
final_gate, loss stops, lease).

Owner/reviewer defects fixed here (numbers refer to the review list):

 (1) Inventory is REQUIRED. A missing or unreadable position, or resting /
     reserved order list, refuses all new exposure (``why`` starts
     ``inventory_``); it never defaults to flat.
 (2) Fill probability comes from ``FillModel``: a constant-hazard survival
     fit per (ticks from touch x queue-to-flow ratio) bin, calibrated on the
     21 Nov recorded tape (analysis/l5/sports/grok/calibrate_fill.py ->
     fill_calibration_21nov.json) from displayed depth, the queue ahead,
     our size, the traded volume and the resting duration. No calibration
     file -> no proposal. The adverse-selection cost per contract is the
     larger of the calibrated 60 s markout for that depth and the observed
     production opening markout for the phase (both from that file).
 (3) The liquidity reward is computed ONCE for the whole proposed quote set
     as the increase in the programme share of (resting + set) over resting
     alone, and only when the programme terms are verified and the
     competing qualifying size is known. It is never credited per side.
 (4) Resting-capital opportunity cost = capital the set reserves x hurdle
     rate x resting hours, deducted whether or not anything fills.
 (5) Candidate sets (YES option or none) x (NO option or none) are scored
     jointly: expected trading value per quote, the expected change in the
     inventory-risk function over all four fill scenarios (none, YES only,
     NO only, BOTH -- simultaneous fills), with resting and reserved
     (including uncertain) orders assumed filled for exposure; the worst
     case (everything resting, reserved and proposed fills, the unpaired
     part worthless) must fit the caller's caps.
 (6) Every economic input is validated (finite, in range, non-negative
     costs and sizes, positive finite durations and tick, uncrossed and
     unlocked book, fair band ordered inside [0, 1]); any failure returns no
     quotes with the reason.
 (7) Maker rebates are zero unless ``rebate_verified`` is True (account
     eligibility source-confirmed by the caller).

Labels: everything here is a MODEL estimate; nothing is realized.
"""
from __future__ import annotations

import json
import math
import os
from decimal import Decimal as D, InvalidOperation, ROUND_DOWN
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from src import pmus_fees as fees

ONE = D("1")
ZERO = D("0")
TICK = D("0.01")
CAL_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(
    __file__))), "analysis", "l5", "sports", "grok",
    "fill_calibration_21nov.json")


#: joint sets are searched over each side's best TOP_K single quotes
TOP_K = 4


class Invalid(ValueError):
    """An economic input failed validation (fail closed)."""


def _d(v: Any, name: str, *, lo: Optional[D] = None, hi: Optional[D] = None,
       lo_open: bool = False, hi_open: bool = False) -> D:
    if isinstance(v, bool) or v is None:
        raise Invalid("invalid %s: %r" % (name, v))
    try:
        d = D(str(v))
    except (InvalidOperation, TypeError, ValueError):
        raise Invalid("invalid %s: %r" % (name, v)) from None
    if not d.is_finite():
        raise Invalid("nonfinite %s: %r" % (name, v))
    if lo is not None and (d < lo or (lo_open and d == lo)):
        raise Invalid("%s out of range: %s" % (name, d))
    if hi is not None and (d > hi or (hi_open and d == hi)):
        raise Invalid("%s out of range: %s" % (name, d))
    return d


def _f(v: Any, name: str, *, lo: float = 0.0, lo_open: bool = False) -> float:
    if isinstance(v, bool) or v is None:
        raise Invalid("invalid %s: %r" % (name, v))
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise Invalid("invalid %s: %r" % (name, v)) from None
    if not math.isfinite(x) or x < lo or (lo_open and x == lo):
        raise Invalid("invalid %s: %r" % (name, v))
    return x


def _floor(px: D, tick: D) -> D:
    return (px / tick).to_integral_value(rounding=ROUND_DOWN) * tick


# ---------------------------------------------------------------- fill model
class FillModel:
    """Calibrated maker-fill hazard. ``prob`` = P(fill within resting_s)
    = 1 - exp(-lambda(bin) * resting_s). Unknown queue or flow takes the
    WORST (lowest-hazard) queue bin for that depth."""

    def __init__(self, cal: Mapping[str, Any]):
        try:
            self.edges = [float(x) for x in cal["x_edges"]]
            self.bins = {k: float(v["hazard_per_s"])
                         for k, v in cal["bins"].items()}
            self.mo = {int(k): (None if v.get("mean") is None
                                else float(v["mean"]))
                       for k, v in cal["markout_c"].items()}
            po = cal["production_observed"]
            self.prod_mo = {"live": float(po["markout_open_live_c"]),
                            "pregame": float(po["markout_open_pregame_c"])}
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise Invalid("fill calibration unreadable: %s" % exc) from None
        if not self.bins or any(not math.isfinite(h) or h < 0
                                for h in self.bins.values()):
            raise Invalid("fill calibration has invalid hazards")
        self.kmax = max(int(k.split("/")[0]) for k in self.bins)
        # conservative monotone fit: a deeper bid never fills faster than a
        # shallower one in the same queue bin (the 3-tick bin is thin and
        # selected: the recorder keeps three levels)
        nb = len(self.edges) + 1
        for k in range(1, self.kmax + 1):
            for b in range(nb):
                a_, b_ = "%d/%d" % (k - 1, b), "%d/%d" % (k, b)
                if a_ in self.bins and b_ in self.bins:
                    self.bins[b_] = min(self.bins[b_], self.bins[a_])
        self.source = cal.get("tape")

    @classmethod
    def load(cls, path: str = CAL_PATH) -> Optional["FillModel"]:
        try:
            with open(path) as fh:
                return cls(json.load(fh))
        except (OSError, ValueError):
            return None

    def _bin(self, x: Optional[float]) -> Optional[int]:
        if x is None:
            return None
        b = 0
        for e in self.edges:
            if x >= e:
                b += 1
        return b

    def hazard(self, k: int, x: Optional[float]) -> float:
        k = min(max(int(k), 0), self.kmax)
        b = self._bin(x)
        if b is None:
            return min(v for kk, v in self.bins.items()
                       if kk.startswith("%d/" % k))
        return self.bins["%d/%d" % (k, b)]

    def prob(self, *, ticks_behind: int, queue_ahead: Optional[D], qty: D,
             flow_300s: Optional[D], resting_s: float) -> float:
        if ticks_behind < 0:
            ticks_behind = 0          # improving the touch: nobody ahead
            queue_ahead = ZERO
        x = None
        if queue_ahead is not None and flow_300s is not None:
            x = float(queue_ahead + qty) / (float(flow_300s) + 1.0)
        return 1.0 - math.exp(-self.hazard(ticks_behind, x) * resting_s)

    def adverse_usd(self, ticks_behind: int, phase: str) -> D:
        """Per-contract adverse-selection cost (>= 0): the worse of the
        calibrated 60 s markout at this depth and production's observed
        opening markout for the phase."""
        k = min(max(int(ticks_behind), 0), self.kmax)
        cal = self.mo.get(k)
        prod = self.prod_mo["live" if phase == "live" else "pregame"]
        worst = min(x for x in (cal, prod) if x is not None)
        return max(ZERO, D(str(-worst)) / 100)


_MODEL: Dict[str, Optional[FillModel]] = {}


def default_model() -> Optional[FillModel]:
    if CAL_PATH not in _MODEL:
        _MODEL[CAL_PATH] = FillModel.load(CAL_PATH)
    return _MODEL[CAL_PATH]


# ----------------------------------------------------------- inventory risk
class InventoryRisk:
    """risk(e) = aversion * e^2, e = YES-minus-NO contract exposure."""

    def __init__(self, aversion: D):
        self.aversion = aversion

    def risk(self, e: D) -> D:
        return self.aversion * e * e


# ------------------------------------------------------------------ context
_REQ = ("yes_bid", "yes_ask", "fair", "pos", "cost", "resting", "reserved",
        "resting_s", "max_new_usd", "max_unpaired_usd")


def validate(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    """Validated, normalised copy of the decision context or Invalid."""
    if not isinstance(ctx, Mapping):
        raise Invalid("context missing")
    pos = ctx.get("pos")
    if not isinstance(pos, Mapping) or any(s not in pos for s in
                                           ("YES", "NO")):
        raise Invalid("inventory_missing")
    for k in ("resting", "reserved"):
        if ctx.get(k) is None or isinstance(ctx.get(k), (str, bytes)):
            raise Invalid("inventory_%s_unreadable" % k)
    for k in _REQ:
        if k not in ctx:
            raise Invalid("missing %s" % k)
    out: Dict[str, Any] = {}
    tick = _d(ctx.get("tick", TICK), "tick", lo=ZERO, hi=ONE, lo_open=True,
              hi_open=True)
    b = _d(ctx["yes_bid"], "yes_bid", lo=ZERO, hi=ONE, lo_open=True,
           hi_open=True)
    a = _d(ctx["yes_ask"], "yes_ask", lo=ZERO, hi=ONE, lo_open=True,
           hi_open=True)
    if a <= b:
        raise Invalid("crossed_or_locked_book")
    fr = ctx["fair"]
    if not isinstance(fr, Mapping):
        raise Invalid("fair missing")
    lo = _d(fr.get("lo"), "fair.lo", lo=ZERO, hi=ONE)
    p = _d(fr.get("p"), "fair.p", lo=ZERO, hi=ONE)
    hi = _d(fr.get("hi"), "fair.hi", lo=ZERO, hi=ONE)
    if not lo <= p <= hi:
        raise Invalid("fair band unordered")
    try:
        out["pos"] = {s: _d(pos[s], "pos." + s, lo=ZERO) for s in
                      ("YES", "NO")}
        cost = ctx["cost"]
        out["cost"] = {s: _d(cost[s], "cost." + s, lo=ZERO) for s in
                       ("YES", "NO")}
    except (KeyError, TypeError):
        raise Invalid("inventory_unreadable") from None
    except Invalid as exc:
        raise Invalid("inventory_unreadable: %s" % exc) from None

    def orders(rows: Iterable[Any], name: str) -> List[tuple]:
        res = []
        try:
            for r in rows:
                sd = str(r["side"]).upper()
                if sd not in ("YES", "NO"):
                    raise Invalid("%s side" % name)
                res.append((sd, _d(r["px"], name + ".px", lo=ZERO, hi=ONE,
                                   lo_open=True, hi_open=True),
                            _d(r["qty"], name + ".qty", lo=ZERO,
                               lo_open=True)))
        except (KeyError, TypeError) as exc:
            raise Invalid("inventory_%s_unreadable" % name) from exc
        return res
    out["resting"] = orders(ctx["resting"], "resting")
    out["reserved"] = orders(ctx["reserved"], "reserved")
    out["fixed"] = orders(ctx.get("fixed") or (), "fixed")
    out.update(tick=tick, yes_bid=b, yes_ask=a, lo=lo, p=p, hi=hi)
    out["resting_s"] = _f(ctx["resting_s"], "resting_s", lo_open=True)
    out["max_new_usd"] = _d(ctx["max_new_usd"], "max_new_usd", lo=ZERO)
    out["max_unpaired_usd"] = _d(ctx["max_unpaired_usd"],
                                 "max_unpaired_usd", lo=ZERO)
    out["aversion"] = _d(ctx.get("inventory_aversion", "0"),
                         "inventory_aversion", lo=ZERO)
    out["hurdle"] = _d(ctx.get("capital_cost_usd_per_usd_h", "0"),
                       "capital_cost_usd_per_usd_h", lo=ZERO)
    out["min_qty"] = _d(ctx.get("min_qty", "1"), "min_qty", lo=ZERO,
                        lo_open=True)
    out["max_qty"] = _d(ctx.get("max_qty", "2"), "max_qty", lo=ZERO,
                        lo_open=True)
    out["max_depth"] = int(_d(ctx.get("max_depth", 3), "max_depth", lo=ZERO))
    out["phase"] = "live" if ctx.get("phase") == "live" else "pregame"
    mt = ctx.get("min_ticks") or {}
    if not isinstance(mt, Mapping):
        raise Invalid("invalid min_ticks")
    out["min_ticks"] = {str(k).upper(): int(_d(v, "min_ticks", lo=D(-1)))
                        for k, v in mt.items()}
    sizes = ctx.get("sizes") or (1, 2, 3, 5)
    out["sizes"] = sorted({_d(s, "size", lo=ZERO, lo_open=True)
                           for s in sizes})
    for k in ("queue_ahead", "flow_300s"):
        v = ctx.get(k)
        if v is None:
            out[k] = None
        elif k == "flow_300s":
            out[k] = _d(v, k, lo=ZERO)
        else:
            if not isinstance(v, Mapping):
                raise Invalid("invalid queue_ahead")
            out[k] = {}
            for sd, lv in v.items():
                # {side: {px: qty}} displayed size at each of our prices
                out[k][str(sd).upper()] = {
                    _d(px_, "queue.px", lo=ZERO, hi=ONE):
                        _d(q_, "queue.qty", lo=ZERO)
                    for px_, q_ in (lv or {}).items()}
    rw = ctx.get("reward") or {}
    out["reward"] = None
    if rw:
        if not isinstance(rw, Mapping):
            raise Invalid("invalid reward")
        rate = _d(rw.get("rate_usd_h", 0), "reward.rate_usd_h", lo=ZERO)
        if rw.get("verified") is True and rate > 0 and \
                rw.get("competing_qty") is not None:
            out["reward"] = {
                "rate": rate,
                "comp": _d(rw["competing_qty"], "reward.competing_qty",
                           lo=ZERO),
                "max_spread": _d(rw.get("max_spread", "0.03"),
                                 "reward.max_spread", lo=ZERO, hi=ONE),
                "min_size": _d(rw.get("min_size", "0"), "reward.min_size",
                               lo=ZERO),
                "two_sided": bool(rw.get("two_sided", True))}
    out["rebate_verified"] = ctx.get("rebate_verified") is True
    return out


# ----------------------------------------------------------------- economics
def _touch(c: Mapping[str, Any], side: str) -> D:
    return c["yes_bid"] if side == "YES" else ONE - c["yes_ask"]


def _cross(c: Mapping[str, Any], side: str) -> D:
    return c["yes_ask"] if side == "YES" else ONE - c["yes_bid"]


def _fair_cons(c: Mapping[str, Any], side: str) -> D:
    return c["lo"] if side == "YES" else ONE - c["hi"]


def reward_share(c: Mapping[str, Any], orders: Sequence[tuple]) -> D:
    """Programme share of the given order set (0 when unqualified)."""
    rw = c["reward"]
    if rw is None:
        return ZERO
    mid = (c["yes_bid"] + c["yes_ask"]) / 2
    q = {"YES": ZERO, "NO": ZERO}
    for sd, px, qty in orders:
        ref = mid if sd == "YES" else ONE - mid
        if ref - px <= rw["max_spread"] and qty >= rw["min_size"]:
            q[sd] += qty
    mine = min(q["YES"], q["NO"]) if rw["two_sided"] else \
        q["YES"] + q["NO"]
    if mine <= 0:
        return ZERO
    return mine / (mine + rw["comp"])


def evaluate_set(c: Mapping[str, Any], quotes: Sequence[Mapping[str, Any]],
                 model: FillModel) -> Dict[str, Any]:
    """Joint economics of one proposed quote set (0-2 quotes, one a side)."""
    hours = D(str(c["resting_s"])) / D(3600)
    pos, cost = c["pos"], c["cost"]
    outstanding = c["resting"] + c["reserved"] + c["fixed"]
    # exposure: resting / reserved / fixed orders assumed FILLED
    base = dict(pos)
    base_cost = dict(cost)
    for sd, px, qty in outstanding:
        base[sd] += qty
        base_cost[sd] += px * qty
    rows, trading, adverse, rebate, capital = [], ZERO, ZERO, ZERO, ZERO
    probs = []
    for qt in quotes:
        sd, px, qty = qt["side"], qt["px"], qt["qty"]
        if px >= _cross(c, sd) or px <= 0:
            return {"ok": False, "why": "would_cross"}
        k = int(((_touch(c, sd) - px) / c["tick"]).to_integral_value())
        qa = None
        if c["queue_ahead"] is not None:
            qa = (c["queue_ahead"].get(sd) or {}).get(px)
            if qa is None and px > _touch(c, sd):
                qa = ZERO
        p = model.prob(ticks_behind=k, queue_ahead=qa, qty=qty,
                       flow_300s=c["flow_300s"], resting_s=c["resting_s"])
        pd = D(str(round(p, 6)))
        adv = model.adverse_usd(k, c["phase"])
        fee = fees.maker_rebate(px, qty) if c["rebate_verified"] else ZERO
        edge = (_fair_cons(c, sd) - px) * qty
        trading += pd * edge
        adverse += pd * adv * qty
        rebate += pd * fee
        capital += px * qty
        probs.append(p)
        rows.append({"side": sd, "px": px, "qty": qty, "ticks_behind": k,
                     "fill_prob": round(p, 4), "edge_usd": edge,
                     "adverse_usd_per_contract": adv})
    # (5) worst case: everything outstanding and proposed fills, the
    # unpaired part worthless
    wc = dict(base)
    wc_cost = dict(base_cost)
    for r in rows:
        wc[r["side"]] += r["qty"]
        wc_cost[r["side"]] += r["px"] * r["qty"]
    heavy = "YES" if wc["YES"] > wc["NO"] else "NO"
    light = "NO" if heavy == "YES" else "YES"
    unp_qty = wc[heavy] - wc[light]
    unp_usd = ZERO if wc[heavy] == 0 else \
        wc_cost[heavy] * unp_qty / wc[heavy]
    if capital > c["max_new_usd"]:
        return {"ok": False, "why": "cap_new_usd", "capital_usd": capital}
    # every subset of the set may fill alone (one side filling without the
    # other is the worst case for a two-sided set)
    worst_sub = ZERO
    for mask in range(1, 1 << len(rows)):
        w_, wc_ = dict(base), dict(base_cost)
        for i, r in enumerate(rows):
            if mask >> i & 1:
                w_[r["side"]] += r["qty"]
                wc_[r["side"]] += r["px"] * r["qty"]
        h_ = "YES" if w_["YES"] > w_["NO"] else "NO"
        l_ = "NO" if h_ == "YES" else "YES"
        if w_[h_] > 0:
            worst_sub = max(worst_sub,
                            wc_[h_] * (w_[h_] - w_[l_]) / w_[h_])
    unp_usd = max(unp_usd, worst_sub)
    bh = "YES" if base["YES"] > base["NO"] else "NO"
    bl = "NO" if bh == "YES" else "YES"
    base_unp_usd = ZERO if base[bh] == 0 else \
        base_cost[bh] * (base[bh] - base[bl]) / base[bh]
    # over the cap only when the set can ADD unpaired exposure (a
    # completion that only reduces it stays allowed)
    if unp_usd > c["max_unpaired_usd"] and unp_usd > base_unp_usd:
        return {"ok": False, "why": "cap_unpaired_worst_case",
                "worst_unpaired_usd": unp_usd}
    # (5) inventory risk over the joint fill scenarios (independent fills;
    # BOTH = simultaneous), relative to the outstanding exposure
    risk = InventoryRisk(c["aversion"])
    e0 = base["YES"] - base["NO"]
    exp_risk = ZERO
    n = len(rows)
    for mask in range(1 << n):
        pr = 1.0
        e = e0
        for i, r in enumerate(rows):
            if mask >> i & 1:
                pr *= probs[i]
                e += r["qty"] if r["side"] == "YES" else -r["qty"]
            else:
                pr *= 1.0 - probs[i]
        exp_risk += D(str(round(pr, 8))) * risk.risk(e)
    inv_delta = exp_risk - risk.risk(e0)
    # (3) incremental reward of the SET, once
    held = [(sd, px, q) for sd, px, q in c["resting"]]
    reward_inc = ZERO
    if c["reward"] is not None and quotes:
        prop = [(r["side"], r["px"], r["qty"]) for r in rows]
        reward_inc = c["reward"]["rate"] * hours * (
            reward_share(c, held + prop) - reward_share(c, held))
        reward_inc = max(ZERO, reward_inc)
    # (4) opportunity cost of the reserved capital, NOT scaled by fills
    opp = capital * c["hurdle"] * hours
    trading_net = trading - adverse + rebate
    score = trading_net - inv_delta - opp + reward_inc
    return {"ok": True, "quotes": rows, "trading_ev_usd": trading_net,
            "trading_gross_usd": trading, "adverse_usd": adverse,
            "rebate_usd": rebate, "inventory_risk_delta_usd": inv_delta,
            "opportunity_cost_usd": opp, "reward_incremental_usd":
            reward_inc, "capital_usd": capital,
            "worst_unpaired_usd": unp_usd, "score": score}


def candidates(c: Mapping[str, Any], side: str) -> List[Dict[str, Any]]:
    out = []
    touch, tick = _touch(c, side), c["tick"]
    k0 = int((c.get("min_ticks") or {}).get(side, -1))
    for k in range(max(-1, k0), max(c["max_depth"], k0) + 1):
        # -1: one tick inside the touch; min_ticks: the engine's pause depth
        px = _floor(touch - k * tick, tick)
        if px <= 0 or px >= _cross(c, side):
            continue
        for q in c["sizes"]:
            if c["min_qty"] <= q <= c["max_qty"]:
                out.append({"side": side, "px": px, "qty": q})
    return out


def propose(ctx: Mapping[str, Any],
            model: Optional[FillModel] = None) -> Dict[str, Any]:
    """Best joint quote set or none. Never raises on bad input."""
    model = model or default_model()
    if model is None:
        return {"quotes": [], "why": "no_fill_calibration"}
    try:
        c = validate(ctx)
    except Invalid as exc:
        return {"quotes": [], "why": str(exc).split(":")[0].replace(
            " ", "_") if str(exc).startswith("inventory") else
            "invalid:" + str(exc)}
    allowed = ctx.get("sides") or ("YES", "NO")
    opts = {sd: [None] + (candidates(c, sd) if sd in allowed else [])
            for sd in ("YES", "NO")}
    best, best_s, why = None, ZERO, "no_positive_set"
    # singles first; the joint sets are formed from each side's TOP_K
    # singles (by single score) -- every joint set is still scored jointly
    short: Dict[str, List[Any]] = {}
    for sd in ("YES", "NO"):
        sc = []
        for x in opts[sd][1:]:
            r = evaluate_set(c, [x], model)
            if not r["ok"]:
                why = r["why"] if best is None else why
                continue
            sc.append((r["score"], x))
            if r["score"] > best_s:
                best, best_s = r, r["score"]
        sc.sort(key=lambda z: z[0], reverse=True)
        short[sd] = [x for _s, x in sc[:TOP_K]]
    for y in short["YES"]:
        for n in short["NO"]:
            r = evaluate_set(c, [y, n], model)
            if not r["ok"]:
                continue
            if r["score"] > best_s:
                best, best_s = r, r["score"]
    if best is None:
        return {"quotes": [], "why": why}
    return {"quotes": best["quotes"], "why": None,
            "set": {k: (str(v) if isinstance(v, D) else v)
                    for k, v in best.items() if k != "quotes"}}


class GrokController:
    """Thin stateless facade: propose(ctx) -> proposal dict."""

    def __init__(self, model: Optional[FillModel] = None):
        self.model = model

    def propose(self, ctx: Mapping[str, Any]) -> Dict[str, Any]:
        return propose(ctx, self.model)
