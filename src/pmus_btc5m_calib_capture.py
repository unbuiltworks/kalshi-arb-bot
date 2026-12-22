"""BTC5m calibration capture for the WS evidence recorder. READ-ONLY, OFF.

Off unless PMUS_BTC5M_CALIB is exactly "1". When off, nothing in this
module runs and the recorder's behaviour and output are byte-identical
(tests/test_pmus_btc5m_calib_capture.py::test_off_parity).

What it records, under <PMUS_WS_ROOT>/calib/btc5m_YYYYMMDD_HH.jsonl, one JSON
object per line, every row carrying `kind` and `recv_t` (local receipt time,
epoch seconds):

  index     one row per NEW 1-second BRTI candle from the public gateway
            (`/v1/asset-prices/history`, unauthenticated). `event_ts` is the
            venue's candle timestamp. VERIFIED 2026-12-10: the candle stamped
            T is the 60-second average AS OF instant T (first visible 0.07-0.4s
            after T, never revised), strike = candle(windowStart-1) and
            settlementPrice = candle(windowEnd-1), 144/144 windows. So
            event_ts is the sample instant, not the start of a [T,T+1) bucket.
            `req_t0`/`recv_t` bracket the HTTP request.
  clock     venue server clock sample: HTTP `Date` header (1-second
            resolution) with the request bracket, every CLOCK_EVERY_S.
  strike    once per window: priceToBeat, windowStart/End, indexSymbol.
  model     model INPUTS per new candle while a window is live: A(t),
            A(t-1), strike, seconds_left = (windowEnd-1) - event_ts, and the
            one-minute-move sigma over the last 900 candles. No probability is
            computed here: the analysis computes it from these inputs.
  settle    after close: settlementPrice, outcomePrices, and our own candle
            at windowEnd-1 for cross-check (label only; never acted on).
  depth     top-5 bids/asks of a BTC5m market, written ONLY when the top-5
            changes, from book frames the recorder already receives.
  trade     PUBLIC venue trades on BTC5m markets as seen on the market-data
            feed. `public: true`. These are NOT our fills; own-order
            telemetry stays in the lane's logs and is never written here.

No credential, account identifier or order id is read or written. Outbound
traffic is GETs to the public gateway the recorder image already reaches.
Writes stop when this capture's byte budget is used or the volume's free
space falls under the floor; neither condition touches the recorder's own
raw tape.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import json
import math
import os
import shutil
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

FLAG_ENV = "PMUS_BTC5M_CALIB"
STATUS_EVERY_S = 60.0
DEPTH_MIN_GAP_S = 1.0
MAX_BYTES_ENV = "PMUS_BTC5M_CALIB_MAX_BYTES"
MIN_FREE_ENV = "PMUS_BTC5M_CALIB_MIN_FREE_BYTES"
DEFAULT_MAX_BYTES = 2 * 1024 ** 3          # this capture's own budget
DEFAULT_MIN_FREE = 5 * 1024 ** 3           # stop writing below 5 GiB free
GATEWAY = "https://gateway.polymarket.us"
SLUG_PREFIX = "cpc-btc-updown-5m-"
WINDOW_S = 300
POLL_S = 0.5
CLOCK_EVERY_S = 30.0
DEPTH_LEVELS = 5
SIGMA_LOOKBACK_S = 900
HTTP_TIMEOUT_S = 2.5


def enabled() -> bool:
    return str(os.getenv(FLAG_ENV, "")).strip() == "1"


def _fin(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _epoch(iso: Any) -> Optional[float]:
    try:
        return dt.datetime.fromisoformat(
            str(iso).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def window_slug(window_start: float) -> str:
    return SLUG_PREFIX + dt.datetime.fromtimestamp(
        window_start, dt.timezone.utc).strftime("%Y-%m-%d-%H%Mz")


def is_btc5m(slug: Any) -> bool:
    return str(slug or "").startswith(SLUG_PREFIX)


# ------------------------------------------------------------------ pure
def public_taker_side(ev: Mapping[str, Any]) -> Optional[str]:
    """Only an explicit aggressor on the YES book. Never infer from price or intent."""
    def side(v: Any) -> Optional[str]:
        if isinstance(v, str):
            return {"BUY": "BUY", "SELL": "SELL", "ORDER_SIDE_BUY": "BUY",
                    "ORDER_SIDE_SELL": "SELL"}.get(v.strip().upper())
        return None

    def nested(key: str) -> Any:
        row = ev.get(key)
        return row.get("side") if isinstance(row, Mapping) else None

    stated = {side(v) for v in (ev.get("side"), nested("taker")) if v is not None}
    if len(stated) != 1 or None in stated:
        return None
    taker = stated.pop()
    maker = nested("maker")
    if maker is not None and side(maker) != ("SELL" if taker == "BUY" else "BUY"):
        return None
    return taker


def top_levels(levels: Any, n: int = DEPTH_LEVELS) -> List[List[str]]:
    out: List[List[str]] = []
    if not isinstance(levels, list):
        return out
    for lv in levels[:n]:
        if isinstance(lv, Mapping):
            px = lv.get("px") if lv.get("px") is not None else lv.get("price")
            q = lv.get("qty") if lv.get("qty") is not None else lv.get("size")
        elif isinstance(lv, (list, tuple)) and len(lv) >= 2:
            px, q = lv[0], lv[1]
        else:
            continue
        if isinstance(px, Mapping):
            px = px.get("value")
        if isinstance(q, Mapping):
            q = q.get("value")
        if px is None or q is None:
            continue
        out.append([str(px), str(q)])
    return out


def sigma_inputs(series: Mapping[int, float], now_ts: int,
                 lookback_s: int = SIGMA_LOOKBACK_S) -> Optional[float]:
    """Per-second sigma of the raw index from 1-s changes of the 60-s
    average (60*(A(t)-A(t-1)) = R(t)-R(t-60)). Input only, not a belief."""
    d2 = [(60.0 * (series[t] - series[t - 1])) ** 2
          for t in range(now_ts - lookback_s, now_ts + 1)
          if t in series and (t - 1) in series]
    if len(d2) < 60:
        return None
    return math.sqrt(sum(d2) / len(d2) / 60.0)


def model_row(series: Mapping[int, float], ts: int,
              strike: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    if not strike or ts not in series:
        return None
    we = float(strike["window_end"])
    left = (we - 1.0) - ts
    if left < 0 or left > WINDOW_S:
        return None
    return {"kind": "model", "slug": strike["slug"], "event_ts": ts,
            "a_now": series[ts], "a_prev": series.get(ts - 1),
            "strike": strike["strike"], "seconds_left": left,
            "sigma_per_s": sigma_inputs(series, ts),
            "note": "inputs only; p_up computed offline per PREREG"}


# ---------------------------------------------------------------- writer
class Sink:
    """Hour-parted JSONL under <root>/calib with a byte budget and a
    volume free-space floor. Refuses (and counts) rather than deleting."""

    def __init__(self, root: Path, max_bytes: int, min_free: int,
                 free_fn: Callable[[Path], int] = lambda p:
                 shutil.disk_usage(p).free) -> None:
        self.dir = Path(root) / "calib"
        self.max_bytes, self.min_free, self.free_fn = max_bytes, min_free, \
            free_fn
        self.written = 0
        self.refused = 0
        self.lock = threading.Lock()
        self._used: Optional[int] = None

    def _usage(self) -> int:
        if self._used is None:
            self._used = sum(p.stat().st_size for p in self.dir.glob("*")
                             if p.is_file()) if self.dir.exists() else 0
        return self._used

    def write(self, row: Mapping[str, Any]) -> bool:
        line = (json.dumps(row, separators=(",", ":"), sort_keys=True)
                + "\n").encode()
        with self.lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            if (self._usage() + len(line) > self.max_bytes
                    or self.free_fn(self.dir) < self.min_free):
                self.refused += 1
                return False
            now = dt.datetime.now(dt.timezone.utc)
            with open(self.dir / f"btc5m_{now:%Y%m%d_%H}.jsonl", "ab") as f:
                f.write(line)
            self._used = self._usage() + len(line)
            self.written += 1
            return True


# --------------------------------------------------------------- capture
class Capture:
    def __init__(self, sink: Sink,
                 http: Optional[Callable[[str], Tuple[Any, Optional[str]]]]
                 = None, clock: Callable[[], float] = time.time) -> None:
        self.sink, self.clock = sink, clock
        self.http = http or self._http
        self.series: Dict[int, float] = {}
        self.strikes: Dict[str, Dict[str, Any]] = {}
        self.settled: set = set()
        self.last_depth: Dict[str, Tuple] = {}
        self.last_depth_meta: Dict[str, Tuple] = {}
        self.last_clock = 0.0
        self.lock = threading.Lock()

    @staticmethod
    def _http(path: str) -> Tuple[Any, Optional[str]]:
        req = urllib.request.Request(GATEWAY + path,
                                     headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:  # noqa: S310
            return json.loads(r.read().decode("utf-8")), r.headers.get("Date")

    # -- index + clock
    def poll_index(self) -> None:
        now = self.clock()
        frm = int(now) - (5 if self.series else SIGMA_LOOKBACK_S + 5)
        t0 = self.clock()
        body, date = self.http(
            "/v1/asset-prices/history?assets=crypto:btc"
            "&bucket=ASSET_PRICE_BUCKET_1S&from=%d&to=%d" % (frm, int(now) + 2))
        t1 = self.clock()
        if date and t1 - self.last_clock >= CLOCK_EVERY_S:
            self.last_clock = t1
            try:
                srv = email.utils.parsedate_to_datetime(date).timestamp()
            except (TypeError, ValueError):
                srv = None
            self.sink.write({"kind": "clock", "req_t0": t0, "recv_t": t1,
                             "server_date_s": srv,
                             "note": "server Date has 1s resolution"})
        try:
            candles = body["series"][0]["candles"]
        except (KeyError, IndexError, TypeError):
            return
        for c in candles:
            ts, px = c.get("timestamp"), _fin(c.get("close"))
            if not isinstance(ts, int) or px is None or ts in self.series:
                continue
            if c.get("tickCount") != 60:
                continue
            self.series[ts] = px
            self.sink.write({"kind": "index", "event_ts": ts, "close":
                             c.get("close"), "tick_count": c.get("tickCount"),
                             "req_t0": t0, "recv_t": t1})
            strike = self._live_strike(ts)
            row = model_row(self.series, ts, strike)
            if row:
                row["recv_t"] = t1
                self.sink.write(row)
        for k in [k for k in self.series if k < int(now) - 1500]:
            del self.series[k]

    def _live_strike(self, ts: int) -> Optional[Dict[str, Any]]:
        ws = (ts + 1) // WINDOW_S * WINDOW_S
        if ts + 1 == ws:      # candle ws-1 settles the window ending at ws
            ws -= WINDOW_S
        return self.strikes.get(window_slug(ws))

    # -- strike + settle
    def poll_market(self, slug: str) -> Optional[Mapping[str, Any]]:
        t0 = self.clock()
        body, _ = self.http("/v1/market/slug/" + slug)
        t1 = self.clock()
        m = body.get("market") if isinstance(body, Mapping) else None
        if not isinstance(m, Mapping) or str(m.get("slug")) != slug:
            return None
        terms = m.get("assetPriceTerms") or {}
        ptb = (terms.get("priceToBeat") or {}).get("value")
        if slug not in self.strikes and _fin(ptb):
            ws, we = _epoch(terms.get("windowStart")), \
                _epoch(terms.get("windowEnd"))
            self.strikes[slug] = {"slug": slug, "strike": _fin(ptb),
                                  "window_start": ws, "window_end": we}
            self.sink.write({"kind": "strike", "slug": slug, "price_to_beat":
                             ptb, "window_start": ws, "window_end": we,
                             "index_symbol": terms.get("indexSymbol"),
                             "req_t0": t0, "recv_t": t1})
        sp = (terms.get("settlementPrice") or {}).get("value")
        we = _epoch(terms.get("windowEnd"))
        own = self.series.get(int(we) - 1) if we else None
        #: wait (up to 120s past close) for our own settlement candle so
        #: the label carries its independent cross-check
        if sp is not None and slug not in self.settled and (
                own is not None or we is None or t1 > we + 120):
            self.settled.add(slug)
            self.sink.write({
                "kind": "settle", "slug": slug, "settlement_price": sp,
                "price_to_beat": ptb, "outcome_prices": m.get("outcomePrices"),
                "closed": m.get("closed"), "own_candle_we_m1": own,
                "own_matches": (own is not None and _fin(sp) is not None
                                and abs(own - _fin(sp)) < 0.005),
                "label": "venue settlement; research label only",
                "req_t0": t0, "recv_t": t1})
        return m

    def poll_markets(self) -> None:
        now = self.clock()
        cur = int(now) // WINDOW_S * WINDOW_S
        for ws in (cur, cur + WINDOW_S):
            if window_slug(ws) not in self.strikes:
                self._safe(self.poll_market, window_slug(ws))
        for slug, s in list(self.strikes.items()):
            if slug not in self.settled and now > (s["window_end"] or 0) + 5:
                self._safe(self.poll_market, slug)
        for slug in [k for k in self.strikes
                     if k in self.settled and
                     (self.strikes[k]["window_end"] or 0) < now - 3600]:
            self.strikes.pop(slug, None)

    @staticmethod
    def _safe(fn: Callable, *a: Any) -> None:
        try:
            fn(*a)
        except Exception:                                   # noqa: BLE001
            pass

    # -- WS hook (called from the recorder's apply_events when ON)
    def observe(self, msg: Any, now: float, walk: Callable) -> None:
        events: list = []
        walk(msg, events)
        for ev in events:
            slug = ev.get("slug")
            if not is_btc5m(slug):
                continue
            if ev["kind"] == "book":
                key = (tuple(map(tuple, top_levels(ev.get("bids")))),
                       tuple(map(tuple, top_levels(ev.get("asks")))))
                if not key[0] and not key[1]:
                    continue
                top = (key[0][:1], key[1][:1])
                with self.lock:
                    if self.last_depth.get(slug) == key:
                        continue
                    # Throttle: a change at the touch is always written;
                    # deeper-level churn at most once per DEPTH_MIN_GAP_S.
                    prev_top, prev_t = self.last_depth_meta.get(
                        slug, (None, -1e18))
                    if top == prev_top and now - prev_t < DEPTH_MIN_GAP_S:
                        continue
                    self.last_depth[slug] = key
                    self.last_depth_meta[slug] = (top, now)
                self.sink.write({"kind": "depth", "slug": slug,
                                 "bids": [list(x) for x in key[0]],
                                 "asks": [list(x) for x in key[1]],
                                 "recv_t": now})
            elif ev["kind"] == "trade":
                self.sink.write({"kind": "trade", "public": True,
                                 "slug": slug, "price": ev.get("price"),
                                 "qty": ev.get("qty"),
                                 "taker_side": public_taker_side(ev),
                                 "event_time": ev.get("trade_time"),
                                 "recv_t": now,
                                 "label": "PUBLIC market trade, not our fill"})

    def status(self) -> Dict[str, Any]:
        sink = self.sink
        try:
            free = int(sink.free_fn(sink.dir if sink.dir.exists()
                                    else sink.dir.parent))
        except Exception:                                   # noqa: BLE001
            free = None
        return {"written": sink.written, "refused": sink.refused,
                "bytes": sink._used, "max_bytes": sink.max_bytes,
                "free_bytes": free, "min_free": sink.min_free,
                "strikes": len(self.strikes), "settled": len(self.settled),
                "index_points": len(self.series)}

    def run_forever(self) -> None:
        last_status = 0.0
        while True:
            self._safe(self.poll_index)
            self._safe(self.poll_markets)
            if self.clock() - last_status >= STATUS_EVERY_S:
                last_status = self.clock()
                try:
                    print("PMUS_BTC5M_CALIB_STATUS "
                          + json.dumps(self.status(), sort_keys=True),
                          flush=True)
                except Exception:                           # noqa: BLE001
                    pass
            time.sleep(POLL_S)


def _int_env(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name, "")).strip() or default)
    except ValueError:
        return default


def install(base: Any) -> Optional[Capture]:
    """Wrap base.apply_events and start the poller. No-op when off."""
    if not enabled():
        return None
    root = Path(os.getenv("PMUS_WS_ROOT", "/state/pmus-ws"))
    cap = Capture(Sink(root, _int_env(MAX_BYTES_ENV, DEFAULT_MAX_BYTES),
                       _int_env(MIN_FREE_ENV, DEFAULT_MIN_FREE)))
    orig = base.apply_events
    walk = base._walk_market_events

    def apply_events(state: dict, msg: Any, now: float) -> None:
        orig(state, msg, now)
        try:
            cap.observe(msg, now, walk)
        except Exception:                                   # noqa: BLE001
            pass                    # capture can never affect the recorder

    base.apply_events = apply_events
    threading.Thread(target=cap.run_forever, name="pmus-btc5m-calib",
                     daemon=True).start()
    print("PMUS_BTC5M_CALIB {\"on\":true}", flush=True)
    return cap
