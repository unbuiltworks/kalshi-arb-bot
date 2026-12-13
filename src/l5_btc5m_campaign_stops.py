"""CAMPAIGN STOP CONTROLS (BTC5m, for owner review). PURE verdicts; every control default OFF; DISARM-ONLY.

A triggered stop may only (1) end new submissions -- the executor latches a durable ledger halt of kind
CAMPAIGN_STOP that `_why_not_submit` refuses on and nothing in code clears -- and (2) cancel our own resting
orders through the existing exact-order cancel path (`Btc5mExecutor._cancel`). Nothing here can place,
amend or reprice an order. Nothing here reads a clock, file, network or credential except the env flags.

(a) ONE-SIDED STOP  L5_BTC5M_STOP_ONESIDED=ON  (params L5_BTC5M_STOP_ONESIDED_PARAMS, JSON)
    Two components, BOTH required:
      frequency: rate = one-sided windows / windows with any fill; n >= n_min (12) and the exact
                 (Clopper-Pearson) one-sided 95% lower bound on the rate > p_lower (0.22) -- i.e. the rate
                 is credibly above ~27% only;
      economics: cumulative settled residual P&L over the same windows <= residual_floor_usd (-0.80).
    A window's residual P&L is the settled P&L of its unmatched shares only (matched pairs excluded), from the
    settlement audit -- never mark-to-market. Residual inventory is not inherently bad; some one-sided windows
    win, so frequency alone never stops the campaign.
(b) LATENCY STOP    L5_BTC5M_STOP_LATENCY=ON  (params L5_BTC5M_STOP_LATENCY_PARAMS) -- parameterised hook.
    Default metric: rolling median over the last `window` (10) submits of venue-ack latency
    = venue insertTime - our submit-sent time; triggers when median > max_median_s (2.0) with >= min_n (10)
    samples. The exact metric is to come from the separate latency study.
(c) MAKER-FEE STOP  L5_BTC5M_STOP_MAKER_FEE=ON
    Any of our MAKER fills with: nonzero makerCommissionsBasisPoints (venue order row, kept by
    `venue_order_evidence` in the ledger row's `venue_evidence`); nonzero `venue_fees` (ledger copy of the
    venue order row's commissionNotionalTotalCollected, written by `Btc5mExecutor._read`); or a nonzero fee
    row in the account journal that names one of our orders.
"""
from __future__ import annotations

import json
import math
import os
import statistics
from decimal import Decimal as D, InvalidOperation
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence

ONESIDED_ENV, ONESIDED_PARAMS_ENV = "L5_BTC5M_STOP_ONESIDED", "L5_BTC5M_STOP_ONESIDED_PARAMS"
LATENCY_ENV, LATENCY_PARAMS_ENV = "L5_BTC5M_STOP_LATENCY", "L5_BTC5M_STOP_LATENCY_PARAMS"
MAKER_FEE_ENV = "L5_BTC5M_STOP_MAKER_FEE"
HALT_KIND = "CAMPAIGN_STOP"
INVALID = "INVALID"

ONESIDED_DEFAULTS = {"n_min": 12, "p_lower": 0.22, "conf": 0.95, "residual_floor_usd": -0.80}
LATENCY_DEFAULTS = {"window": 10, "min_n": 10, "max_median_s": 2.0}
ONESIDED_BOUNDS = {"n_min": (5, 200), "p_lower": (0.05, 0.9), "conf": (0.8, 0.999),
                   "residual_floor_usd": (-50.0, 0.0)}
LATENCY_BOUNDS = {"window": (3, 200), "min_n": (3, 200), "max_median_s": (0.05, 30.0)}


def _on(env, key):
    return (env.get(key) or "").strip() == "ON"


def _params(env, key, defaults, bounds):
    out = dict(defaults)
    raw = (env.get(key) or "").strip()
    if not raw:
        return out
    try:
        doc = json.loads(raw)
    except ValueError:
        return INVALID
    if not isinstance(doc, dict):
        return INVALID
    for k, v in doc.items():
        if k not in defaults or isinstance(v, bool) or not isinstance(v, (int, float)):
            return INVALID
        lo, hi = bounds[k]
        if not (lo <= v <= hi) or (isinstance(defaults[k], int) and int(v) != v):
            return INVALID
        out[k] = type(defaults[k])(v)
    return out


def config(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """{"onesided": params|None|INVALID, "latency": ..., "maker_fee": True|None}. An INVALID parameter
    document is reported, and that control is treated as ON with its DEFAULTS (a stop must not be switched off
    by a typo)."""
    env = os.environ if env is None else env
    out: Dict[str, Any] = {"onesided": None, "latency": None, "maker_fee": None, "invalid": []}
    if _on(env, ONESIDED_ENV):
        p = _params(env, ONESIDED_PARAMS_ENV, ONESIDED_DEFAULTS, ONESIDED_BOUNDS)
        if p == INVALID:
            out["invalid"].append("onesided")
            p = dict(ONESIDED_DEFAULTS)
        out["onesided"] = p
    if _on(env, LATENCY_ENV):
        p = _params(env, LATENCY_PARAMS_ENV, LATENCY_DEFAULTS, LATENCY_BOUNDS)
        if p == INVALID:
            out["invalid"].append("latency")
            p = dict(LATENCY_DEFAULTS)
        out["latency"] = p
    if _on(env, MAKER_FEE_ENV):
        out["maker_fee"] = True
    return out


# --------------------------------------------------------------------------- statistics (stdlib only)
def binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k), X ~ Bin(n, p)."""
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))


def cp_lower(k: int, n: int, conf: float = 0.95) -> float:
    """exact one-sided Clopper-Pearson lower bound: the p with P(X >= k | p) = 1 - conf."""
    if k <= 0:
        return 0.0
    alpha = 1 - conf
    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if 1 - binom_cdf(k - 1, n, mid) < alpha:     # P(X >= k) too small: p must be larger
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def k_required(n: int, p_lower: float = 0.22, conf: float = 0.95) -> Optional[int]:
    """smallest k with cp_lower(k, n) > p_lower."""
    for k in range(n + 1):
        if cp_lower(k, n, conf) > p_lower:
            return k
    return None


def false_trigger_rate(p_true: float, n_min: int = 12, n_max: int = 40, p_lower: float = 0.22,
                       conf: float = 0.95, sequential: bool = True) -> float:
    """frequency component only. sequential=True: probability the bound test fires at ANY n in
    [n_min, n_max] when checked after every window (exact DP); False: at n_min only."""
    if not sequential:
        k = k_required(n_min, p_lower, conf)
        return 0.0 if k is None else 1 - binom_cdf(k - 1, n_min, p_true)
    need = {n: k_required(n, p_lower, conf) for n in range(n_min, n_max + 1)}
    dist = {0: 1.0}                                   # k -> prob, among paths not yet triggered
    fired = 0.0
    for n in range(1, n_max + 1):
        nd: Dict[int, float] = {}
        for k, pr in dist.items():
            nd[k + 1] = nd.get(k + 1, 0.0) + pr * p_true
            nd[k] = nd.get(k, 0.0) + pr * (1 - p_true)
        if n >= n_min and need[n] is not None:
            for k in [k for k in nd if k >= need[n]]:
                fired += nd.pop(k)
        dist = nd
    return fired


# --------------------------------------------------------------------------- verdicts
def _dec(x: Any) -> Optional[D]:
    try:
        v = D(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return v if v.is_finite() else None


def onesided_verdict(windows: Sequence[Mapping[str, Any]], p: Mapping[str, Any]) -> Dict[str, Any]:
    """`windows`: settled campaign windows [{"any_fill": bool, "one_sided": bool, "residual_pnl_usd": str}].
    A window with any fill whose residual P&L is unreadable makes the verdict UNREADABLE, which triggers
    (fail closed): a stop that cannot read its own evidence does not keep trading."""
    filled = [w for w in windows if w.get("any_fill")]
    n = len(filled)
    k = sum(1 for w in filled if w.get("one_sided"))
    res = [_dec(w.get("residual_pnl_usd")) for w in filled]
    out = {"metric": "one_sided_rate_and_residual_pnl", "n": n, "k": k,
           "rate": (k / n) if n else None, "n_min": p["n_min"]}
    if any(r is None for r in res):
        out.update(trigger=True, why="RESIDUAL_PNL_UNREADABLE")
        return out
    cum = sum(res, D("0"))
    lb = cp_lower(k, n, p["conf"]) if n else 0.0
    out.update(lower_bound=round(lb, 4), p_lower=p["p_lower"], residual_pnl_usd=str(cum),
               residual_floor_usd=p["residual_floor_usd"])
    if n < p["n_min"]:
        out.update(trigger=False, why="BELOW_MIN_SAMPLE")
        return out
    freq = lb > p["p_lower"]
    econ = cum <= D(str(p["residual_floor_usd"]))
    out.update(frequency_component=freq, economic_component=econ, trigger=freq and econ,
               why="ONE_SIDED_STOP" if freq and econ else "NOT_BOTH")
    return out


def latency_verdict(samples: Sequence[Mapping[str, Any]], p: Mapping[str, Any]) -> Dict[str, Any]:
    """`samples`: our submits in send order [{"sent_s": float, "insert_s": float|None}] (epoch seconds).
    A submit with no venue insertTime is skipped (it has no ack latency) and counted."""
    lat = []
    skipped = 0
    for s in samples:
        a, b = s.get("sent_s"), s.get("insert_s")
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            lat.append(float(b) - float(a))
        else:
            skipped += 1
    last = lat[-p["window"]:]
    out = {"metric": "rolling_median_venue_ack_latency_s", "n": len(last), "skipped": skipped,
           "min_n": p["min_n"], "max_median_s": p["max_median_s"]}
    if len(last) < p["min_n"]:
        out.update(trigger=False, why="BELOW_MIN_SAMPLE")
        return out
    med = statistics.median(last)
    out.update(median_s=round(med, 4), trigger=med > p["max_median_s"],
               why="LATENCY_STOP" if med > p["max_median_s"] else "OK")
    return out


def _nonzero(x: Any) -> Optional[bool]:
    if isinstance(x, Mapping):
        x = x.get("value")
    if x is None:
        return None
    v = _dec(x)
    return None if v is None else v != 0


def maker_fee_verdict(order_rows: Iterable[Mapping[str, Any]],
                      journal_rows: Iterable[Mapping[str, Any]] = ()) -> Dict[str, Any]:
    """`order_rows`: our ledger order rows (`Btc5mExecutor._ledger["orders"]` values) with filled_qty > 0.
    Checks per filled order: venue_evidence.makerCommissionsBasisPoints != 0 (venue order row field);
    venue_fees != 0 (commissionNotionalTotalCollected, ledger copy). `journal_rows`: account-journal rows
    [{"category", "usd", "order_id"|"client_order_id"}]; a row whose category mentions FEE or COMMISSION, with
    nonzero usd, naming one of our filled orders, triggers. Our maker orders are post-only; a taker fill of
    ours would itself be a defect and also triggers if it carries a fee."""
    hits = []
    ids = set()
    nf = 0
    for r in order_rows:
        if (_dec(r.get("filled_qty")) or D("0")) <= 0:
            continue
        nf += 1
        ids.update(str(x) for x in (r.get("client_order_id"), r.get("venue_order_id")) if x)
        ev = r.get("venue_evidence") if isinstance(r.get("venue_evidence"), Mapping) else {}
        if _nonzero(ev.get("makerCommissionsBasisPoints")):
            hits.append({"source": "venue_order_row.makerCommissionsBasisPoints",
                         "value": str(ev.get("makerCommissionsBasisPoints"))})
        if _nonzero(r.get("venue_fees")):
            hits.append({"source": "venue_order_row.commissionNotionalTotalCollected(ledger venue_fees)",
                         "value": str(r.get("venue_fees"))})
    for j in journal_rows:
        cat = str(j.get("category") or j.get("type") or "").upper()
        ref = {str(j.get(k)) for k in ("order_id", "client_order_id", "venue_order_id") if j.get(k)}
        if ("FEE" in cat or "COMMISSION" in cat) and ref & ids and _nonzero(j.get("usd")):
            hits.append({"source": "account_journal.%s" % cat, "value": str(j.get("usd"))})
    # values are fee amounts only; no order id or account datum is returned
    return {"metric": "maker_fee_nonzero", "n_filled_orders": nf,
            "hits": hits, "trigger": bool(hits), "why": "MAKER_FEE_STOP" if hits else "OK"}


def evaluate(cfg: Mapping[str, Any], *, windows=(), latency_samples=(), order_rows=(),
             journal_rows=()) -> Dict[str, Any]:
    """every enabled control's verdict; `trigger` if any fires."""
    out: Dict[str, Any] = {"controls": {}, "invalid": list(cfg.get("invalid") or [])}
    if cfg.get("onesided"):
        out["controls"]["onesided"] = onesided_verdict(list(windows), cfg["onesided"])
    if cfg.get("latency"):
        out["controls"]["latency"] = latency_verdict(list(latency_samples), cfg["latency"])
    if cfg.get("maker_fee"):
        out["controls"]["maker_fee"] = maker_fee_verdict(list(order_rows), list(journal_rows))
    fired = [k for k, v in out["controls"].items() if v.get("trigger")]
    out["fired"] = fired
    out["trigger"] = bool(fired)
    return out
