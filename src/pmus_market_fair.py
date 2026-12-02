"""Market-derived fair probability band (and an external/market hybrid).

Pure and fast, memory only: no network, no venue imports, no order path.
Everything here is flag-gated and DEFAULT OFF; with both flags off the
engine never imports this module (src/pmus_sports_two_sided.py
`rn1_directional_prob` hook) and behaviour is unchanged.

WHAT IT ESTIMATES. The YES probability implied by the traded market's own
order book and recent activity, as a band with an explicit confidence
(band width) and freshness (age), in the shape
`pmus_directional_alloc.probability` returns:
    {"p", "lo", "hi" (Decimal), "source" (str), "age_s" (str)}
plus "conf" (0..1, 1 - width / max_band) and "mf" (diagnostics).

INPUTS (per market, fed with `MarketFair.observe`):
  * book levels with sizes (best levels; up to PMUS_EVIDENCE_DEPTH = 5);
  * optional cumulative traded volume and last trade price (signed flow by
    the tick rule against the previous mid);
  * optional `related` bands already mapped to this market's YES
    probability (e.g. a sibling market of the same event, the set/match
    market). They are combined by inverse variance when they agree and
    widen the band when they do not; they can never narrow a refusal into
    an admission on their own.

MODEL (coefficients fitted on 28 Nov 2026 tapes ONLY -- the train split of
analysis/l5/sports/market_fair_20261202/; every evaluation uses later data):
    hs      = (ask - bid) / 2
    I1      = (bid_qty - ask_qty) / (bid_qty + ask_qty)        touch
    Id      = depth imbalance over levels within DEPTH_TICKS of the touch,
              weights 1/(1 + ticks behind)
    F       = signed traded volume / traded volume over FLOW_S
    mom     = mid(now) - mid(now - MOM_S)
    p       = mid + hs (B_I1 I1 + B_ID Id + B_F F) + B_MOM mom,
              clipped inside [bid, ask]
    sigma^2 = (hs / sqrt 3)^2 + vol^2 + depth_pen^2 + SIG_FLOOR^2
    band    = p -/+ Z sigma (never narrower than the half spread), then
              widened by DRIFT_PER_S x age and refused past MAX_AGE_S
              (pmus_directional_alloc.probability).

REFUSALS (fail closed, `explain()["why"]`): no two-sided book, crossed or
locked book, spread > MAX_SPREAD, touch size < MIN_DEPTH (or unknown with
REQUIRE_DEPTH), mid outside [PX_MIN, PX_MAX], fewer than MIN_OBS
observations in WINDOW_S, age > MAX_AGE_S, band width > MAX_BAND,
confidence < MIN_CONF.

HYBRID (`combine`). External band (intl / Kalshi / sportsbook) and the
market band are combined by inverse variance (sigma = half width / Z) when
both are present, fresh and agree within HYBRID_MAX_DISAGREE (and within
HYBRID_K combined sigmas); disagreement refuses (None). A missing or
refused market band leaves the external band unchanged. An external band
older than HYBRID_EXT_MAX_AGE_S is refused.

ENGINE HOOK (`engine_prob`). Fallback (PMUS_MARKET_FAIR=1): only when the
external chain gave None AND the market has no mapped independent source
at all (no intl token, no Kalshi ticker, no sportsbook state, not soccer);
a refused external fair (stale, disagreeing, unsettled) is never replaced.
Hybrid (PMUS_MARKET_FAIR_HYBRID=1): an external band is combined as above.
"""
from __future__ import annotations

import math
import os
import threading
import time
from decimal import Decimal as D
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, \
    Tuple

# ----------------------------------------------------------------- config
#: fitted on the 28 Nov train tapes (see module docstring); not env-tunable
#: on purpose -- a coefficient change is a code change with evidence.
B_I1 = 0.00     # touch imbalance: no extra signal once Id is in (train)
B_ID = 0.50     # depth imbalance: 30 s train slope 0.49 x half spread
B_F = 0.00      # signed flow: train slope ~0 (-0.02 alone) -> unused
B_MOM = 0.00    # 60 s momentum: train slope -0.01 -> unused
Z = 1.0
SIG_FLOOR = 0.005
DEPTH_TICKS = 3
FLOW_S = 60.0
MOM_S = 60.0
VOL_S = 120.0

_DEFAULTS: Dict[str, str] = {
    "PMUS_MARKET_FAIR": "0",
    "PMUS_MARKET_FAIR_HYBRID": "0",
    "PMUS_MARKET_FAIR_MAX_AGE_S": "10",
    "PMUS_MARKET_FAIR_MAX_BAND": "0.08",
    "PMUS_MARKET_FAIR_MIN_CONF": "0.25",
    "PMUS_MARKET_FAIR_MAX_SPREAD": "0.04",
    "PMUS_MARKET_FAIR_MIN_DEPTH": "5",
    "PMUS_MARKET_FAIR_REQUIRE_DEPTH": "1",
    "PMUS_MARKET_FAIR_MIN_OBS": "3",
    "PMUS_MARKET_FAIR_WINDOW_S": "120",
    "PMUS_MARKET_FAIR_PX_MIN": "0.05",
    "PMUS_MARKET_FAIR_PX_MAX": "0.95",
    "PMUS_MARKET_FAIR_DRIFT": "0.002",
    "PMUS_MARKET_FAIR_HYBRID_MAX_DISAGREE": "0.05",
    "PMUS_MARKET_FAIR_HYBRID_K": "3",
    "PMUS_MARKET_FAIR_HYBRID_EXT_MAX_AGE_S": "30",
}


def _env(name: str) -> str:
    return os.environ.get(name, _DEFAULTS[name])


def _pos(name: str) -> Optional[float]:
    """A finite value >= 0 from the environment, else None (invalid)."""
    try:
        v = float(_env(name))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v) or v < 0:
        return None
    return v


def cfg() -> Dict[str, Any]:
    """Current configuration (read from the environment on every call, so
    a test or an operator change applies without a restart). Any invalid
    numeric value makes the configuration invalid: `valid` False and every
    estimate refuses (`config_invalid`)."""
    c: Dict[str, Any] = {
        "market": _env("PMUS_MARKET_FAIR").strip() == "1",
        "hybrid": _env("PMUS_MARKET_FAIR_HYBRID").strip() == "1",
        "require_depth": _env("PMUS_MARKET_FAIR_REQUIRE_DEPTH").strip()
        != "0"}
    ok = True
    for k, short in (("MAX_AGE_S", "max_age_s"), ("MAX_BAND", "max_band"),
                     ("MIN_CONF", "min_conf"), ("MAX_SPREAD", "max_spread"),
                     ("MIN_DEPTH", "min_depth"), ("MIN_OBS", "min_obs"),
                     ("WINDOW_S", "window_s"), ("PX_MIN", "px_min"),
                     ("PX_MAX", "px_max"), ("DRIFT", "drift"),
                     ("HYBRID_MAX_DISAGREE", "max_disagree"),
                     ("HYBRID_K", "hybrid_k"),
                     ("HYBRID_EXT_MAX_AGE_S", "ext_max_age_s")):
        v = _pos("PMUS_MARKET_FAIR_" + k)
        if v is None:
            ok = False
            v = 0.0
        c[short] = v
    if not (0 < c["px_min"] < c["px_max"] < 1) or c["max_band"] <= 0 or \
            c["min_conf"] > 1:
        ok = False
    c["valid"] = ok
    return c


# --------------------------------------------------------------- features
def _levels(rows: Any) -> List[Tuple[float, Optional[float]]]:
    out: List[Tuple[float, Optional[float]]] = []
    for r in rows or ():
        try:
            if isinstance(r, Mapping):
                px = r.get("px", r.get("price"))
                q = r.get("qty", r.get("size"))
            else:
                px = r[0]
                q = r[1] if len(r) > 1 else None
            pxf = float(px)
            qf = None if q is None else float(q)
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if not math.isfinite(pxf) or not (0 < pxf < 1):
            continue
        if qf is not None and (not math.isfinite(qf) or qf < 0):
            qf = None
        out.append((pxf, qf))
    return out


def features(bids: Any, asks: Any, tick: float = 0.01
             ) -> Optional[Dict[str, Any]]:
    """Book features of one snapshot, or None without a two-sided book.
    Levels are [(px, qty)] in any order; qty may be None (unknown)."""
    b = sorted(_levels(bids), key=lambda x: -x[0])
    a = sorted(_levels(asks), key=lambda x: x[0])
    if not b or not a:
        return None
    bid, bq = b[0]
    ask, aq = a[0]
    mid = (bid + ask) / 2.0
    hs = (ask - bid) / 2.0
    out: Dict[str, Any] = {"bid": bid, "ask": ask, "bq": bq, "aq": aq,
                           "mid": mid, "hs": hs, "crossed": ask <= bid,
                           "sized": bq is not None and aq is not None}
    if out["sized"] and (bq + aq) > 0:
        out["i1"] = (bq - aq) / (bq + aq)
    else:
        out["i1"] = 0.0
    tk = tick if tick > 0 else 0.01

    def _dep(rows: Sequence[Tuple[float, Optional[float]]], best: float,
             sgn: int) -> Optional[float]:
        s = 0.0
        for px, q in rows:
            if q is None:
                return None
            n = round(sgn * (best - px) / tk)
            if n > DEPTH_TICKS:
                break
            s += q / (1.0 + max(0, n))
        return s
    db, da = _dep(b, bid, 1), _dep(a, ask, -1)
    if db is not None and da is not None and db + da > 0:
        out["id"] = (db - da) / (db + da)
    else:
        out["id"] = 0.0
    out["dbid"], out["dask"] = db, da
    return out


# ---------------------------------------------------------------- history
class MarketFair:
    """Per-market rolling observations and the band built from them.
    Thread-safe; bounded memory (max_obs per market, max_markets)."""

    def __init__(self, clock=time.time, max_obs: int = 600,
                 max_markets: int = 512):
        self.clock = clock
        self.max_obs = max(8, int(max_obs))
        self.max_markets = max(1, int(max_markets))
        self._h: Dict[str, List[Dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def observe(self, slug: str, t: float, bids: Any, asks: Any,
                volume: Any = None, last: Any = None,
                tick: float = 0.01) -> bool:
        """Record one book snapshot at time t (seconds). Returns False (and
        records nothing) for an unusable snapshot. An identical repeat of
        the latest snapshot time is ignored."""
        try:
            t = float(t)
        except (TypeError, ValueError):
            return False
        f = features(bids, asks, tick)
        if f is None or not math.isfinite(t):
            return False
        try:
            vol = None if volume is None else float(volume)
        except (TypeError, ValueError):
            vol = None
        try:
            lst = None if last is None else float(last)
        except (TypeError, ValueError):
            lst = None
        f["t"], f["vol"], f["last"] = t, vol, lst
        with self._lock:
            h = self._h.get(slug)
            if h is None:
                if len(self._h) >= self.max_markets:
                    oldest = min(self._h, key=lambda k: self._h[k][-1]["t"]
                                 if self._h[k] else -1e18)
                    self._h.pop(oldest, None)
                h = self._h[slug] = []
            if h and t <= h[-1]["t"]:
                return False
            h.append(f)
            if len(h) > self.max_obs:
                del h[:len(h) - self.max_obs]
        return True

    def drop(self, slug: str) -> None:
        with self._lock:
            self._h.pop(slug, None)

    def history(self, slug: str) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._h.get(slug) or ())

    # ------------------------------------------------------------ estimate
    def explain(self, slug: str, now: Optional[float] = None,
                c: Optional[Mapping[str, Any]] = None,
                related: Optional[Iterable[Mapping[str, Any]]] = None
                ) -> Dict[str, Any]:
        """{'ok', 'why', 'band' (or None), 'feat'}. Never raises."""
        try:
            return _estimate(self.history(slug),
                             self.clock() if now is None else float(now),
                             cfg() if c is None else c, related)
        except Exception as exc:                          # noqa: BLE001
            return {"ok": False, "why": "error:%s" % type(exc).__name__,
                    "band": None, "feat": {}}

    def estimate(self, slug: str, now: Optional[float] = None,
                 c: Optional[Mapping[str, Any]] = None,
                 related: Optional[Iterable[Mapping[str, Any]]] = None
                 ) -> Optional[Dict[str, Any]]:
        return self.explain(slug, now, c, related).get("band")


def _flow(h: Sequence[Mapping[str, Any]], now: float) -> float:
    num = den = 0.0
    for prev, cur in zip(h, h[1:]):
        if cur["t"] < now - FLOW_S or prev["vol"] is None or \
                cur["vol"] is None:
            continue
        dv = cur["vol"] - prev["vol"]
        if dv <= 0:
            continue
        ref = cur["last"] if cur["last"] is not None else cur["mid"]
        s = 1.0 if ref > prev["mid"] + 1e-9 else \
            -1.0 if ref < prev["mid"] - 1e-9 else 0.0
        num += s * dv
        den += dv
    return num / den if den > 0 else 0.0


def _at_or_before(h: Sequence[Mapping[str, Any]], t: float
                  ) -> Optional[Mapping[str, Any]]:
    best = None
    for x in h:
        if x["t"] <= t:
            best = x
        else:
            break
    return best


def _estimate(h: Sequence[Mapping[str, Any]], now: float,
              c: Mapping[str, Any],
              related: Optional[Iterable[Mapping[str, Any]]]
              ) -> Dict[str, Any]:
    from src import pmus_directional_alloc as DA

    def no(why: str, **feat: Any) -> Dict[str, Any]:
        return {"ok": False, "why": why, "band": None, "feat": feat}
    if not c.get("valid", False):
        return no("config_invalid")
    h = [x for x in h if x["t"] <= now]
    if not h:
        return no("no_book")
    cur = h[-1]
    age = max(0.0, now - cur["t"])
    feat: Dict[str, Any] = {"bid": cur["bid"], "ask": cur["ask"],
                            "age_s": round(age, 2)}
    if age > c["max_age_s"]:
        return no("stale", **feat)
    if cur["crossed"]:
        return no("crossed", **feat)
    spread = cur["ask"] - cur["bid"]
    if spread > c["max_spread"] + 1e-9:
        return no("wide_spread", **feat)
    if not (c["px_min"] <= cur["mid"] <= c["px_max"]):
        return no("px_out_of_range", **feat)
    if not cur["sized"]:
        if c.get("require_depth", True):
            return no("depth_unknown", **feat)
    elif min(cur["bq"], cur["aq"]) < c["min_depth"]:
        return no("thin_touch", **feat)
    win = [x for x in h if x["t"] >= now - c["window_s"]]
    if len(win) < c["min_obs"]:
        return no("warmup", n=len(win), **feat)
    hs = cur["hs"]
    flow = _flow(win, now)
    ref = _at_or_before(win, now - MOM_S)
    mom = cur["mid"] - ref["mid"] if ref is not None else 0.0
    p = cur["mid"] + hs * (B_I1 * cur["i1"] + B_ID * cur["id"] +
                           B_F * flow) + B_MOM * mom
    p = min(max(p, cur["bid"]), cur["ask"])
    mids = [x["mid"] for x in h if x["t"] >= now - VOL_S]
    if len(mids) >= 2:
        mu = sum(mids) / len(mids)
        vol = math.sqrt(sum((m - mu) ** 2 for m in mids) / (len(mids) - 1))
    else:
        vol = 0.0
    if cur["sized"]:
        dpen = 0.01 * math.sqrt(10.0 / max(1.0, min(cur["bq"], cur["aq"])))
        dpen = min(dpen, 0.02)
    else:
        dpen = 0.02
    sig = math.sqrt((hs / math.sqrt(3)) ** 2 + vol ** 2 + dpen ** 2 +
                    SIG_FLOOR ** 2)
    half = max(hs, Z * sig)
    lo, hi = p - half, p + half
    rel_used = 0
    for r in related or ():
        try:
            rp, rlo, rhi = float(r["p"]), float(r["lo"]), float(r["hi"])
            rage = float(r.get("age_s") or 0.0)
        except (TypeError, ValueError, KeyError):
            continue
        if not (0 < rlo <= rp <= rhi < 1) or rage > c["max_age_s"]:
            continue
        rs = max((rhi - rlo) / 2.0 / max(Z, 1e-9), SIG_FLOOR)
        s0 = max(half / max(Z, 1e-9), SIG_FLOOR)
        if abs(rp - p) <= c["hybrid_k"] * math.sqrt(s0 ** 2 + rs ** 2):
            w0, w1 = 1 / s0 ** 2, 1 / rs ** 2
            p = (w0 * p + w1 * rp) / (w0 + w1)
            half = max(Z / math.sqrt(w0 + w1), hs * 0.5)
            lo, hi = p - half, p + half
        else:                       # disagreement can only widen
            lo, hi = min(lo, rlo), max(hi, rhi)
        rel_used += 1
    feat.update({"mid": round(cur["mid"], 4), "i1": round(cur["i1"], 3),
                 "id": round(cur["id"], 3), "flow": round(flow, 3),
                 "mom": round(mom, 4), "vol": round(vol, 4),
                 "n": len(win), "related": rel_used})
    eps = 1e-4
    lo, hi = max(eps, lo), min(1 - eps, hi)
    width = (hi - lo) + 2 * c["drift"] * age
    feat["width"] = round(width, 4)
    if width > c["max_band"] + 1e-12:
        return no("band_too_wide", **feat)
    conf = max(0.0, 1.0 - width / c["max_band"])
    feat["conf"] = round(conf, 3)
    if conf < c["min_conf"]:
        return no("low_confidence", **feat)
    band = DA.probability(D("%.4f" % p), D("%.4f" % lo), D("%.4f" % hi),
                          source="market:book", age_s=round(age, 2),
                          max_age_s=c["max_age_s"], drift_per_s=c["drift"])
    if band is None:
        return no("band_invalid", **feat)
    band["conf"] = round(conf, 3)
    band["mf"] = feat
    return {"ok": True, "why": None, "band": band, "feat": feat}


# ----------------------------------------------------------------- hybrid
def _f(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def combine(ext: Optional[Mapping[str, Any]],
            mkt: Optional[Mapping[str, Any]],
            c: Optional[Mapping[str, Any]] = None
            ) -> Optional[Dict[str, Any]]:
    """Inverse-variance hybrid of an external band and a market band.
    ext None -> None (the hybrid never creates a fair on its own; the
    fallback is a separate, separately flagged path). mkt None -> ext
    unchanged. Stale external (> HYBRID_EXT_MAX_AGE_S) or disagreement ->
    None (fail closed)."""
    from src import pmus_directional_alloc as DA
    c = cfg() if c is None else c
    if ext is None:
        return None
    if not c.get("valid", False):
        return None
    eage = _f(ext.get("age_s"))
    if eage is not None and eage > c["ext_max_age_s"]:
        return None
    if mkt is None:
        return dict(ext)
    ep, elo, ehi = _f(ext.get("p")), _f(ext.get("lo")), _f(ext.get("hi"))
    mp, mlo, mhi = _f(mkt.get("p")), _f(mkt.get("lo")), _f(mkt.get("hi"))
    if None in (ep, elo, ehi, mp, mlo, mhi):
        return None
    se = max((ehi - elo) / 2.0 / max(Z, 1e-9), SIG_FLOOR)
    sm = max((mhi - mlo) / 2.0 / max(Z, 1e-9), SIG_FLOOR)
    d = abs(ep - mp)
    if d > c["max_disagree"] + 1e-12 or \
            d > c["hybrid_k"] * math.sqrt(se ** 2 + sm ** 2):
        return None
    we, wm = 1.0 / se ** 2, 1.0 / sm ** 2
    p = (we * ep + wm * mp) / (we + wm)
    half = Z / math.sqrt(we + wm)
    eps = 1e-4
    lo, hi = max(eps, p - half), min(1 - eps, p + half)
    ages = [a for a in (eage, _f(mkt.get("age_s"))) if a is not None]
    out = DA.probability(D("%.4f" % p), D("%.4f" % lo), D("%.4f" % hi),
                         source="hybrid:%s+market" % (ext.get("source")
                                                      or "ext"),
                         age_s=max(ages) if ages else None)
    if out is None:
        return None
    for k, v in ext.items():
        if k not in out and k not in ("conf", "mf"):
            out[k] = v
    out["hybrid"] = {"w_ext": round(we / (we + wm), 3),
                     "ext_p": str(ext.get("p")), "mkt_p": str(mkt.get("p")),
                     "disagree": round(d, 4)}
    return out


# ------------------------------------------------------------ engine hook
_REG: Optional[MarketFair] = None
_REG_LOCK = threading.Lock()


def registry() -> MarketFair:
    global _REG
    with _REG_LOCK:
        if _REG is None:
            _REG = MarketFair()
        return _REG


def external_mapped(engine: Any, slug: str) -> bool:
    """True when the market has ANY mapped independent source (memory
    reads only): soccer (own workstream), an intl token, a Kalshi ticker,
    or sportsbook shadow state. Then a None from the external chain is a
    refusal and is never replaced by the market fair. Errors -> True
    (fail closed)."""
    try:
        ok = getattr(engine, "rn1_soccer_ok", None)
        if callable(ok) and ok(slug):
            return True
        g = getattr(engine, "guard", None)
        if g is not None and g.token(slug):
            return True
        b = getattr(engine, "b", None)
        st = (((getattr(b, "d", None) or {}).get("sharp_shadow") or {})
              .get(slug) or {})
        if st:
            return True
        lf = getattr(engine, "_live_fair", None)
        k = getattr(lf, "kalshi", None) if lf is not None else None
        if k is not None and k.ticker(slug):
            return True
        return False
    except Exception:                                     # noqa: BLE001
        return True


def feed_from_engine(engine: Any, slug: str, reg: MarketFair,
                     now: float) -> None:
    """Record the engine's in-memory depth for `slug` (the evidence tape's
    levels via engine.taker_shadow_levels; the gateway sharesTraded cache
    as volume). No request is made."""
    fn = getattr(engine, "taker_shadow_levels", None)
    lv = fn(slug) if callable(fn) else None
    if not lv:
        return
    age = _f(lv.get("age_s"))
    t = now - (age if age is not None else 0.0)
    vol = None
    tr = (getattr(engine, "__dict__", {}).get("_traded") or {}).get(slug)
    if tr:
        vol = _f(tr[1])
    reg.observe(slug, round(t, 3), lv.get("bids"), lv.get("asks"),
                volume=vol)


def engine_prob(engine: Any, slug: str,
                ext: Optional[Mapping[str, Any]],
                now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The rn1_directional_prob hook. Never raises; any error returns None
    (fail closed)."""
    try:
        c = cfg()
        if not (c["market"] or c["hybrid"]):
            return None if ext is None else ext
        reg = registry()
        now = time.time() if now is None else float(now)
        feed_from_engine(engine, slug, reg, now)
        if ext is None:
            if not c["market"] or external_mapped(engine, slug):
                return None
            return reg.estimate(slug, now, c)
        if not c["hybrid"]:
            return ext
        return combine(ext, reg.estimate(slug, now, c), c)
    except Exception:                                     # noqa: BLE001
        return None
