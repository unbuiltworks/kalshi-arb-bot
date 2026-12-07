"""Reference for the Chainlink-settled commodity 15m series (gold, silver).

SETTLEMENT EQUIVALENCE, MEASURED (analysis/l5/commodity/, 2026-12-07).
273 settled gold and 273 settled silver 15m windows (2026-12-02..07, every
window the venue listed in the last 120 h) were compared with the venue's
public 1-second series `/v1/asset-prices/history?assets=commodity:<a>`:

  rule "first fresh tick at/after the boundary" (the first 1 s candle with
  timestamp >= boundary and tickCount >= 1):
      gold   273/273 open == priceToBeat, 273/273 close == settlementPrice,
             max abs error 0; silver identical (273/273, 273/273, 0).
  rule "candle stamped exactly at the boundary" (close field):
      gold 268/268 opens and closes, max error $0.40; silver 269/269, max
      $0.016. Every miss was a boundary whose candle had tickCount 0 (a
      forward-filled carry) and the settlement was the next fresh print
      1-2 s later.
  priceToBeat(N) == settlementPrice(N-1) in 536/536 consecutive pairs; one
  exact tie (gold 2026-12-03-2030z) settled UP, so "close >= open, ties
  Up" holds; outcome agreed with that rule on 546/546.

So the venue's own 1 s series IS the settlement source, sampled at the
first real tick at/after each boundary. That is what this module prices.

PROBABILITY MODEL (raw spot, no averaging -- unlike BTC's 60 s BRTI):
  S = first fresh print at/after window_end. From the last fresh print x at
  time t, S - x ~ Normal(0, sigma^2 * tau), tau = window_end - t (+1 s for
  the sampling lag to the next print). A driftless arithmetic walk; over 15
  minutes at sigma ~3e-5/sqrt(s) relative it is indistinguishable from a
  lognormal. sigma per sqrt-second is REALIZED from consecutive fresh
  prints over LOOKBACK_S (sum of squared moves / elapsed seconds), floored
  at SIGMA_REL_FLOOR * x and multiplied by VOL_INFLATION (provisional,
  uncalibrated -- a margin, not a fit). Ties settle Up, so
      P(up) = P(S >= K) = Phi((x - (K - tick/2)) / sd)
  with prices rounded to the series' decimals.

FAIL-CLOSED. No probability when: the series has no fresh print within
MAX_AGE_S (this is also how a closed market -- weekend, daily break --
shows up), too little history, the venue strike is missing/for another
market, or the venue strike disagrees with the series' own first fresh
print at window start by more than half a tick.
"""
from __future__ import annotations

import collections
import math
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

GATEWAY = "https://gateway.polymarket.us"
SOURCE = "VENUE_COMMODITY_1S_FIRST_FRESH"
KEEP_S = 1800
LOOKBACK_S = 900
MIN_FRESH_TICKS = 120
MAX_AGE_S = 5.0
CLOCK_SKEW_S = 2.0
SIGMA_REL_FLOOR = 5e-6
VOL_INFLATION = 1.25
SAMPLING_LAG_S = 1.0


def _fin(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def first_fresh_at_or_after(ticks: List[Tuple[int, float]], t: float
                            ) -> Optional[Tuple[int, float]]:
    """The settlement sampling rule: first fresh print stamped >= t."""
    for ts, v in ticks:
        if ts >= t:
            return ts, v
    return None


def sigma_per_second(ticks: List[Tuple[int, float]], *, now_t: int,
                     lookback_s: int = LOOKBACK_S) -> Optional[float]:
    """Realized dollar vol per sqrt-second from consecutive fresh prints."""
    pts = [(t, v) for t, v in ticks if now_t - lookback_s <= t <= now_t]
    if len(pts) < MIN_FRESH_TICKS:
        return None
    ss = 0.0
    el = 0
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        ss += (v1 - v0) ** 2
        el += t1 - t0
    if el <= 0:
        return None
    return math.sqrt(ss / el)


def probability_up(*, ticks: List[Tuple[int, float]], strike: float,
                   window_start: float, window_end: float, now: float,
                   decimals: int) -> Dict[str, Any]:
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, p_up=None, reason=reason,
                    decision_t=float(now))
    if not ticks:
        return no("NO_INDEX")
    k = _fin(strike)
    if k is None or k <= 0:
        return no("NO_STRIKE")
    t_last, x = ticks[-1]
    age = float(now) - (float(t_last) + 1.0)
    if age > MAX_AGE_S:
        return no("INDEX_STALE", index_age_s=age, bucket_t=t_last)
    if age < -CLOCK_SKEW_S:
        return no("CLOCK_MISALIGNED", index_age_s=age, bucket_t=t_last)
    if float(now) < float(window_start):
        return no("WINDOW_NOT_STARTED")
    tau = float(window_end) - float(now)
    if tau <= 0:
        return no("WINDOW_OVER", seconds_left=tau)
    half_tick = 0.5 * 10.0 ** (-int(decimals))
    #: the venue strike must be the series' own opening print
    op = first_fresh_at_or_after(ticks, float(window_start))
    if op is not None and abs(op[1] - k) > half_tick + 1e-12:
        return no("STRIKE_SERIES_DISAGREE", strike=k, series_open=op[1])
    sig = sigma_per_second(ticks, now_t=int(t_last))
    if sig is None:
        return no("TOO_LITTLE_HISTORY_FOR_VOLATILITY")
    sig_used = max(sig, SIGMA_REL_FLOOR * x) * VOL_INFLATION
    horizon = float(window_end) - float(t_last) + SAMPLING_LAG_S
    sd = sig_used * math.sqrt(max(horizon, 1e-9))
    z = (x - (k - half_tick)) / sd
    p = 0.5 * math.erfc(-z / math.sqrt(2.0))
    if not math.isfinite(p):
        return no("PROBABILITY_NOT_FINITE")
    return {"ok": True, "p_up": min(1.0, max(0.0, p)), "reason": None,
            "decision_t": float(now), "bucket_t": int(t_last),
            "index_age_s": age, "index": x, "strike": k,
            "distance": x - k, "expected_settlement": x, "sd": sd, "z": z,
            "seconds_left": tau, "sigma_per_second": sig,
            "sigma_used": sig_used, "vol_inflation": VOL_INFLATION,
            "source": SOURCE}


class CommoditySpotReference:
    """Polling feed with the runner's Reference surface
    (start/stop/want/poll_once/series/strike/estimate)."""

    def __init__(self, spec: Any, *, fetch: Optional[Callable[[str], Any]]
                 = None, clock: Callable[[], float] = time.time,
                 gateway: str = GATEWAY, poll_s: float = 1.0) -> None:
        if spec.reference_kind != "chainlink_stream":
            raise ValueError("not a chainlink spec: %r" % spec.key)
        if fetch is None:
            from src import l5_btc_reference as REF
            fetch = REF._http_json
        self.spec = spec
        self.asset = spec.asset
        #: the venue publishes indexSymbol "" for commodity markets; the
        #: strike parser checks it equals this
        self.index_symbol = ""
        self.window_s = float(spec.window_s)
        self.decimals = int(spec.price_decimals)
        self._fetch, self._clock = fetch, clock
        self._gateway, self._poll_s = gateway.rstrip("/"), float(poll_s)
        self._lock = threading.Lock()
        self._ticks: Deque[Tuple[int, float]] = collections.deque()
        self._last_ts: Optional[int] = None
        self._strikes: Dict[str, Dict[str, Any]] = {}
        self._want: Optional[Tuple[str, float]] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.stats: Dict[str, int] = collections.Counter()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="l5-commodity-reference")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def want(self, slug: str, window_start: float) -> None:
        with self._lock:
            self._want = (str(slug), float(window_start))

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
            except BaseException as exc:                       # noqa: BLE001
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                self.stats["poll_error:%s" % type(exc).__name__] += 1
            self._stop.wait(self._poll_s)

    def poll_once(self) -> None:
        self._poll_index()
        self._poll_strike()

    def _poll_index(self) -> None:
        now = self._clock()
        with self._lock:
            last = self._last_ts
        start = int(now) - KEEP_S if last is None else last + 1
        start = max(start, int(now) - KEEP_S)
        doc = self._fetch(
            "%s/v1/asset-prices/history?assets=commodity:%s"
            "&bucket=ASSET_PRICE_BUCKET_1S&from=%d&to=%d"
            % (self._gateway, self.asset, start, int(now) + 2))
        rows: List[Tuple[int, float]] = []
        max_ts = last
        for s in (doc.get("series") or []) if isinstance(doc, dict) else []:
            a = s.get("asset") if isinstance(s, dict) else None
            if not isinstance(a, dict) or \
                    str(a.get("symbol")).lower() != self.asset or \
                    str(s.get("currency")) != "USD":
                self.stats["index_series_rejected"] += 1
                continue
            for c in s.get("candles") or []:
                ts, v = c.get("timestamp"), _fin(c.get("close"))
                if not isinstance(ts, int) or v is None or v <= 0:
                    self.stats["index_bucket_rejected"] += 1
                    continue
                #: a tickCount-0 candle is a carry, not a print; it can
                #: never be the settlement sample. Advance past it only
                #: once it is not the newest second (it may still fill).
                if int(c.get("tickCount") or 0) < 1:
                    self.stats["index_carry_skipped"] += 1
                    continue
                rows.append((ts, v))
                max_ts = ts if max_ts is None else max(max_ts, ts)
        rows.sort()
        with self._lock:
            for ts, v in rows:
                if not self._ticks or ts > self._ticks[-1][0]:
                    self._ticks.append((ts, v))
            while self._ticks and self._ticks[0][0] < int(now) - KEEP_S - 5:
                self._ticks.popleft()
            if max_ts is not None:
                self._last_ts = max_ts
        self.stats["index_polls"] += 1

    def _poll_strike(self) -> None:
        from src import l5_btc_reference as REF
        with self._lock:
            want = self._want
            have = self._strikes.get(want[0]) if want else None
        if want is None or (have is not None and have.get("ok")):
            return
        if have is not None and \
                self._clock() - float(have.get("checked_t", 0)) < 2.0:
            return
        slug, ws = want
        got = REF.parse_strike(
            self._fetch("%s/v1/market/slug/%s" % (self._gateway, slug)),
            slug=slug, window_start=ws, window_s=self.window_s,
            index_symbol=self.index_symbol, asset=self.asset)
        got["checked_t"] = self._clock()
        with self._lock:
            self._strikes[slug] = got
            for old in [k for k in self._strikes if k != slug][:-3]:
                self._strikes.pop(old, None)
        self.stats["strike_polls"] += 1

    def series(self) -> List[Tuple[int, float]]:
        with self._lock:
            return list(self._ticks)

    def strike(self, slug: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            got = self._strikes.get(str(slug))
            return dict(got) if got is not None else None

    def estimate(self, slug: str, window_start: float,
                 now: Optional[float] = None) -> Dict[str, Any]:
        now = self._clock() if now is None else float(now)
        self.want(slug, window_start)
        k = self.strike(slug)
        if k is None:
            return {"ok": False, "p_up": None, "decision_t": now,
                    "reason": "STRIKE_NOT_FETCHED_YET"}
        if not k.get("ok"):
            return {"ok": False, "p_up": None, "decision_t": now,
                    "reason": str(k.get("reason")), "strike_record": k}
        if abs(float(k["window_start"]) - float(window_start)) > 0.5:
            return {"ok": False, "p_up": None, "decision_t": now,
                    "reason": "STRIKE_WINDOW_MISALIGNED"}
        out = probability_up(ticks=self.series(), strike=k["strike"],
                             window_start=k["window_start"],
                             window_end=k["window_end"], now=now,
                             decimals=self.decimals)
        out["slug"] = str(slug)
        out["strike_source"] = k.get("source")
        out["reference_feed"] = self.spec.reference_feed
        return out
