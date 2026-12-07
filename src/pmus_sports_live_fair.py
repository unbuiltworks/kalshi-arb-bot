"""IN-PLAY independent fair value for the sports lane (29 Nov 2026).

Default OFF (PMUS_LIVE_FAIR=1 enables). With the flag off no caller reaches
this module and the controller behaves exactly as before.

WHY. Once a game starts the sportsbook fair disappears: the sharp shadow
only takes markets whose start is >= PMUS_SHARP_CUTOFF_S in the FUTURE
(pmus_sports_sharp.in_window), polls on a free-tier budget (8 calls/day,
900 s odds ceiling) and so has no in-play row at all (sportsbook_age_s None
-> tf_no_fair). The international mid is fresh in play but never "settled"
(its 30 s range exceeds RN1_FAIR_MAX_RANGE_USD while the game moves), so
trading-first had nothing to price against and NFL/NBA/NHL games got no
quotes once live.

SOURCES, in priority order (PMUS_LIVE_FAIR_SOURCES, default "intl,kalshi"):
  intl    the international venue's public market socket (the guard's
          IntlBook; already the leading venue, measured 2026-11-21).
  kalshi  Kalshi's public market data for the same game (READ-ONLY
          reference; this module has no order path to any venue).

RULES (every one fails closed = None = no new exposure; completions and
cancels never consult this module):
  * a reading must be two-sided, spread <= PMUS_LIVE_FAIR_MAX_SPREAD and
    younger than PMUS_LIVE_FAIR_MAX_AGE_S (the freshness ceiling);
  * the FIRST usable source in priority order sets the point `p` (no
    averaging: one fair, one source -- no double counting);
  * every other usable source can only WIDEN the band by its disagreement
    with `p`, and a disagreement above PMUS_LIVE_FAIR_MAX_DISAGREE refuses;
  * half-width = half the primary spread + PMUS_LIVE_FAIR_BASE_HALF +
    PMUS_LIVE_FAIR_DRIFT_PER_S x primary age + disagreement;
  * with PMUS_LIVE_FAIR_REQUIRE_CONFIRM=1 a second source must agree.

KALSHI FRESHNESS (2 Dec 2026). A Kalshi reading's `age_s` is the time since
our last successful POLL; `chg_age_s` (logged in by_source) is the time
since its price last CHANGED. Default unchanged: a Kalshi disagreement
refuses. Only with PMUS_LIVE_FAIR_KALSHI_STALE_S=N (default 0 = off): a
Kalshi CONFIRMING reading unchanged for >= N s while the intl mid moved
>= PMUS_LIVE_FAIR_KALSHI_STALE_MOVE (default 0.01) over that period is
marked stale_ignored and neither widens nor refuses the intl fair.
"""
from __future__ import annotations

import os
import threading
import time
from decimal import Decimal as D
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

def _env(name: str, default: str) -> str:
    return str(os.getenv(name, default)).strip()


def _envd(name: str, default: str) -> D:
    try:
        return D(_env(name, default))
    except Exception:                                     # noqa: BLE001
        return D(default)


def enabled() -> bool:
    return _env("PMUS_LIVE_FAIR", "0") == "1"


def sources() -> List[str]:
    return [s.strip().lower() for s in _env(
        "PMUS_LIVE_FAIR_SOURCES", "intl,kalshi").split(",") if s.strip()]


def cfg() -> Dict[str, Any]:
    return {"max_age_s": float(_env("PMUS_LIVE_FAIR_MAX_AGE_S", "15")),
            "max_spread": _envd("PMUS_LIVE_FAIR_MAX_SPREAD", "0.06"),
            "max_disagree": _envd("PMUS_LIVE_FAIR_MAX_DISAGREE", "0.04"),
            "base_half": _envd("PMUS_LIVE_FAIR_BASE_HALF", "0.005"),
            "drift_per_s": _envd("PMUS_LIVE_FAIR_DRIFT_PER_S", "0.001"),
            "require_confirm":
                _env("PMUS_LIVE_FAIR_REQUIRE_CONFIRM", "0") == "1"}


def _reading_ok(r: Optional[Mapping[str, Any]], c: Mapping[str, Any]
                ) -> Optional[Dict[str, Any]]:
    """{'mid','spread','age_s'} of a usable reading, else None."""
    if not r:
        return None
    try:
        b, a = D(str(r["bid"])), D(str(r["ask"]))
        age = float(r["age_s"])
    except Exception:                                     # noqa: BLE001
        return None
    if not (D(0) < b < a < D(1)) or age < 0 or age > c["max_age_s"]:
        return None
    if a - b > c["max_spread"]:
        return None
    return {"mid": (a + b) / 2, "spread": a - b, "age_s": age}


def combine(readings: Mapping[str, Optional[Mapping[str, Any]]],
            order: Optional[Iterable[str]] = None,
            c: Optional[Mapping[str, Any]] = None,
            stale: Optional[Iterable[str]] = None
            ) -> Dict[str, Any]:
    """PURE. readings: source -> {'bid','ask','age_s'} (YES side) or None.
    Returns {'ok': True, 'p','lo','hi','source','by_source',...} or
    {'ok': False, 'why', 'by_source'}. `stale` (default none): CONFIRMING
    sources whose content is judged stale (PMUS_LIVE_FAIR_KALSHI_STALE_S);
    they neither widen nor refuse. A stale source that is the primary is
    used as before."""
    c = dict(cfg(), **(c or {}))
    order = list(order if order is not None else sources())
    by: Dict[str, Any] = {}
    good: List[tuple] = []
    for s in order:
        g = _reading_ok(readings.get(s), c)
        by[s] = None if g is None else {
            "mid": str(g["mid"]), "spread": str(g["spread"]),
            "age_s": round(g["age_s"], 1)}
        if g is not None:
            ca = (readings.get(s) or {}).get("chg_age_s")
            if ca is not None:
                by[s]["chg_age_s"] = round(float(ca), 1)
            good.append((s, g))
    if not good:
        return {"ok": False, "why": "live_fair_no_fresh_source",
                "by_source": by}
    src, pg = good[0]
    p = pg["mid"]
    if stale:
        stale = set(stale)
        for s_, _g in good[1:]:
            if s_ in stale:
                by[s_]["stale_ignored"] = True
        good = [good[0]] + [(s_, g_) for s_, g_ in good[1:]
                            if s_ not in stale]
    dis = max([abs(g["mid"] - p) for _s, g in good[1:]] or [D(0)])
    if dis > c["max_disagree"]:
        return {"ok": False, "why": "live_fair_disagree",
                "disagree": str(dis), "by_source": by}
    if c["require_confirm"] and len(good) < 2:
        return {"ok": False, "why": "live_fair_unconfirmed", "by_source": by}
    half = pg["spread"] / 2 + c["base_half"] + \
        c["drift_per_s"] * D(str(pg["age_s"])) + dis
    eps = D("0.0001")
    lo, hi = max(eps, p - half), min(D(1) - eps, p + half)
    if not (lo < p < hi):
        return {"ok": False, "why": "live_fair_degenerate", "by_source": by}
    return {"ok": True, "p": p, "lo": lo, "hi": hi,
            "source": "live:%s" % src,
            "confirmed_by": [s for s, _g in good[1:]],
            "disagree": str(dis), "age_s": round(pg["age_s"], 1),
            "by_source": by}


# --------------------------------------------- esports (logging only)
def esports_slug(slug: str) -> bool:
    """True for a PMUS esports market while PMUS_ESPORTS_FAIR_MAP is on
    (always False with it off, so nothing changes then)."""
    from src import pmus_sports_xv as XV
    if not XV.esports_fair_map_on():
        return False
    parts = str(slug or "").split("-")
    return len(parts) > 1 and parts[1].lower() in XV.ESPORTS_GATE_LEAGUES


def esports_combine(readings: Mapping[str, Optional[Mapping[str, Any]]],
                    bo: Optional[int],
                    c: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """PURE. The live esports fair from the same rules as combine(), with
    the format decided first:
      * format unknown (no "(BOn)" on the intl match) -> refused
        (esports_format_unknown): the band is logged, never guessed;
      * an even best-of (BO2) can end level; PMUS and intl both settle a
        tie at 0.50 but a Kalshi binary "X wins" pays NO on a tie, so
        Kalshi is not comparable and is dropped (kalshi_bo_even);
      * otherwise intl is primary and Kalshi can only widen or refuse."""
    if bo is None:
        return {"ok": False, "why": "esports_format_unknown",
                "by_source": {}}
    order = [s for s in sources() if s in ("intl", "kalshi")]
    dropped = None
    if bo % 2 == 0 and "kalshi" in order:
        order.remove("kalshi")
        dropped = "kalshi_bo_even"
    got = combine(readings, order=order, c=c)
    if dropped:
        got = dict(got, dropped=dropped)
    return got


# ------------------------------------------------------- intl reading
def intl_reading(guard: Any, slug: str, now: Optional[float] = None
                 ) -> Optional[Dict[str, Any]]:
    """The international top of book for the US YES side, with its age
    (since its last update). Read from the guard's IntlBook; None when the
    guard does not map the market."""
    if guard is None:
        return None
    try:
        tok = guard.token(slug)
        t = guard.intl.top.get(tok) if tok else None
        if not t or t.get("bid") is None or t.get("ask") is None:
            return None
        now = guard.intl.clock() if now is None else now
        return {"bid": t["bid"], "ask": t["ask"],
                "age_s": max(0.0, now - float(t["t"]))}
    except Exception:                                     # noqa: BLE001
        return None


# ----------------------------------------------------- kalshi reference
# Mapping and polling REUSE src/pmus_sports_kalshi.py (the existing
# unique-match matcher and batched reader); this module adds only the
# settlement check and the reading-with-age shape the combiner needs.
def settlement_why(km: Mapping[str, Any]) -> Optional[str]:
    """None when the Kalshi market is a plain full-game winner contract (the
    event a US moneyline settles on); otherwise why not."""
    if str(km.get("market_type") or "binary") != "binary":
        return "not_binary"
    rule = str(km.get("rules_primary") or "").lower()
    if " wins the " not in rule or " game" not in rule:
        return "rule_not_game_winner"
    if any(w in rule for w in ("half", "quarter", "period", "spread",
                               "points", "regulation")):
        return "rule_not_full_game"
    return None


def kalshi_resolve(slug: str, pm_market: Mapping[str, Any],
                   markets: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    """{'ticker'} of the Kalshi market for the US YES side (unique match by
    pmus_sports_kalshi.match) whose rule is a full-game winner, or {'why'}."""
    from src import pmus_sports_kalshi as KS
    ms = list(markets)
    tk = KS.match(slug, pm_market, ms)
    if not tk:
        return {"why": "no_unique_match"}
    km = next((m for m in ms if str(m.get("ticker")) == tk), {})
    p = KS.slug_parts(slug) or {}
    if p.get("league") in KS.ESPORTS_SERIES:
        # PMUS_ESPORTS_FAIR_MAP only (series_of maps esports only then)
        sw = KS.esports_settlement_why(km, p["league"])
        return {"why": sw} if sw else {"ticker": tk}
    sw = settlement_why(km)
    if sw and p.get("league") == "atp" and KS.atp_challenger_on():
        # a tennis rule names a MATCH, never a game: the full-match winner
        # test of the ITF lane applies
        from src import pmus_reward_led as RL
        sw = RL.kalshi_settlement_ok(km)
    elif sw and p.get("league") not in KS.SERIES and \
            p.get("league") != "wcbb" and \
            KS.series_of(p.get("league") or ""):
        # reward-led ITF series (flag on): a full-MATCH winner rule
        from src import pmus_reward_led as RL
        sw = RL.kalshi_settlement_ok(km)
    return {"why": sw} if sw else {"ticker": tk}


class KalshiRef:
    """READ-ONLY Kalshi reference over pmus_sports_kalshi.KalshiFair: maps
    noted US markets on a background thread and polls the mapped tickers
    every PMUS_LIVE_FAIR_KALSHI_POLL_S. A reading's age is the time since
    our last successful poll. No order path exists here."""

    def __init__(self, get_json: Optional[Callable[[str], Any]] = None,
                 clock: Callable[[], float] = time.time,
                 pm_get: Optional[Callable[[str], Any]] = None):
        from src import pmus_sports_kalshi as KS
        self.KS = KS
        self.clock, self.pm_get = clock, pm_get
        self.poll_s = float(_env("PMUS_LIVE_FAIR_KALSHI_POLL_S", "2"))
        self.retry_s = float(_env("PMUS_LIVE_FAIR_KALSHI_LIST_S", "300"))
        self.kf = KS.KalshiFair(get_json or KS.kalshi_get, clock=clock,
                                list_ttl_s=self.retry_s, poll_s=self.poll_s)
        self._lock = threading.Lock()
        self.want: Dict[str, Optional[Mapping[str, Any]]] = {}
        self.map: Dict[str, Dict[str, Any]] = {}
        self.stop = False
        self._started = False
        self.stats = {"errors": 0, "last_err": None}

    def note(self, slug: str,
             pm_market: Optional[Mapping[str, Any]] = None) -> None:
        """Queue a US market for mapping (its market JSON is fetched on the
        background thread through pm_get when not given)."""
        with self._lock:
            if slug not in self.want or isinstance(pm_market, Mapping):
                self.want[slug] = pm_market

    def set_priority(self, slugs: Any) -> None:
        """Resolve these noted markets first, in this order (the engine's
        PMUS_RC5_SEAT_POLICY). Never set: the noted order, as before."""
        self.prio = {s: i for i, s in enumerate(slugs)}

    def ticker(self, slug: str) -> Optional[str]:
        return (self.map.get(slug) or {}).get("ticker")

    def reading(self, slug: str) -> Optional[Dict[str, Any]]:
        tk = self.ticker(slug)
        q = self.kf.top.get(tk) if tk else None
        if not q:
            return None
        out = {"bid": q["bid"], "ask": q["ask"],
               "age_s": max(0.0, self.clock() - q["t"])}
        tc = getattr(self.kf, "chg", {}).get(tk)
        if tc is not None:
            # since the price last CHANGED (age_s is since our last poll)
            out["chg_age_s"] = max(0.0, self.clock() - tc)
        return out

    def resolve_once(self) -> None:
        with self._lock:
            want = dict(self.want)
        now = self.clock()
        prio = getattr(self, "prio", None)
        items = list(want.items())
        if prio:
            items.sort(key=lambda kv: prio.get(kv[0], len(prio)))
        for slug, pm in items:
            prev = self.map.get(slug)
            if prev and (prev.get("ticker") or
                         now - prev.get("t", 0) < self.retry_s):
                continue
            if pm is None and self.pm_get is not None:
                md = self.pm_get("/v1/market/slug/%s" % slug) or {}
                pm = md.get("market") if isinstance(md, Mapping) and \
                    "market" in md else md
                if isinstance(pm, Mapping):
                    with self._lock:
                        self.want[slug] = pm
            if not isinstance(pm, Mapping):
                self.map[slug] = {"why": "no_us_market", "t": now}
                continue
            p = self.KS.slug_parts(slug)
            if not p or not self.KS.series_of(p["league"]):
                self.map[slug] = {"why": "league", "t": now}
                continue
            rows = self.kf.listing(self.KS.series_of(p["league"]))
            self.map[slug] = dict(kalshi_resolve(slug, pm, rows), t=now)
        self.kf.set_want(v["ticker"] for v in self.map.values()
                         if v.get("ticker"))

    def poll_once(self) -> None:
        self.kf.poll_once()

    def _run(self) -> None:
        while not self.stop:
            try:
                self.resolve_once()
                self.poll_once()
            except Exception as exc:                      # noqa: BLE001
                self.stats["errors"] += 1
                self.stats["last_err"] = type(exc).__name__
            time.sleep(self.poll_s)

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        threading.Thread(target=self._run, daemon=True,
                         name="live-fair-kalshi").start()

    def status(self) -> Dict[str, Any]:
        return {"mapped": sum(1 for v in self.map.values()
                              if v.get("ticker")),
                "unmapped": {k: v.get("why") for k, v in self.map.items()
                             if not v.get("ticker")},
                "quotes": len(self.kf.top), "kf": dict(self.kf.stats),
                **self.stats}


class LiveFair:
    """The engine-facing object: band(slug) -> DA.probability()-shaped dict
    or None, and the last attribution per slug for logging."""

    def __init__(self, guard: Any, kalshi: Optional[KalshiRef] = None,
                 log: Optional[Callable[..., Any]] = None,
                 log_every_s: float = 30.0):
        self.guard = guard
        self.kalshi = kalshi
        self.log = log
        self.log_every_s = log_every_s
        self._logged: Dict[str, float] = {}
        self.last: Dict[str, Dict[str, Any]] = {}
        #: wall time each `last` entry was computed (evidence: how old the
        #: fair an order was priced from is when the order leaves)
        self.last_t: Dict[str, float] = {}
        self.stats = {"ok": 0, "refused": 0}
        #: PMUS_LIVE_FAIR_KALSHI_STALE_S only: slug -> [(wall t, intl mid)]
        self._ihist: Dict[str, List[tuple]] = {}

    def readings(self, slug: str) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for s in sources():
            if s == "intl":
                out[s] = intl_reading(self.guard, slug)
            elif s == "kalshi" and self.kalshi is not None:
                self.kalshi.note(slug)
                out[s] = self.kalshi.reading(slug)
        return out

    def _kalshi_stale(self, slug: str, rd: Mapping[str, Any],
                      now: float) -> Optional[set]:
        """PMUS_LIVE_FAIR_KALSHI_STALE_S=N (default 0 = off): {'kalshi'}
        when the Kalshi price has not CHANGED for >= N s while the intl mid
        moved >= PMUS_LIVE_FAIR_KALSHI_STALE_MOVE (default 0.01) over that
        same period (measured on this object's own per-step intl history);
        else None. Off -> None and no history is kept."""
        n = float(_envd("PMUS_LIVE_FAIR_KALSHI_STALE_S", "0"))
        if n <= 0:
            return None
        h = self._ihist.setdefault(slug, [])
        g = _reading_ok(rd.get("intl"), cfg())
        if g is not None:
            h.append((now, g["mid"]))
        keep = max(n, 600.0)
        while h and now - h[0][0] > keep:
            h.pop(0)
        if len(h) > 2000:
            del h[:len(h) - 2000]
        k = rd.get("kalshi") or {}
        ca = k.get("chg_age_s")
        if g is None or ca is None or float(ca) < n:
            return None
        win = [m for t_, m in h if now - t_ <= float(ca)]
        if not win or max(win) - min(win) < _envd(
                "PMUS_LIVE_FAIR_KALSHI_STALE_MOVE", "0.01"):
            return None
        return {"kalshi"}

    def band(self, slug: str) -> Optional[Dict[str, Any]]:
        from src import pmus_directional_alloc as DA
        if esports_slug(slug):
            # PMUS_ESPORTS_FAIR_MAP: mapping + fair LOGGING only. An esports
            # market never receives a fair from here (None = fail closed),
            # whatever the readings say; the band is logged for validation.
            self.esports_band(slug)
            return None
        rd = self.readings(slug)
        stale = self._kalshi_stale(slug, rd, time.time())
        got = combine(rd, stale=stale)
        if stale and (got.get("by_source") or {}).get("kalshi", {}) and \
                got["by_source"]["kalshi"].get("stale_ignored"):
            self.stats["kalshi_stale_ignored"] = \
                self.stats.get("kalshi_stale_ignored", 0) + 1
        self.last[slug] = got
        self.last_t[slug] = time.time()
        self._log(slug, got)
        try:                         # evidence tape: measurement only
            from src import pmus_evidence_capture as EVC
            EVC.on_fair(slug, got, self.last_t[slug])
        except Exception:                                 # noqa: BLE001
            pass
        if not got.get("ok"):
            self.stats["refused"] += 1
            return None
        pr = DA.probability(got["p"], got["lo"], got["hi"],
                            source=got["source"], age_s=got["age_s"])
        if pr is None:
            self.stats["refused"] += 1
            return None
        self.stats["ok"] += 1
        pr["by_source"] = got["by_source"]
        pr["confirmed_by"] = got["confirmed_by"]
        return pr

    def esports_band(self, slug: str) -> Dict[str, Any]:
        """The esports fair (esports_combine) for logging and validation;
        never returned to a trading caller."""
        from src import pmus_sports_xv as XV
        meta = XV.ESPORTS_META.get(slug) or {}
        got = esports_combine(self.readings(slug), meta.get("bo"))
        got = dict(got, esports_format=meta.get("bo"),
                   intl_slug=meta.get("intl_slug"),
                   map_how=meta.get("how"), trading="blocked")
        self.last[slug] = got
        self.last_t[slug] = time.time()
        self.stats["esports_logged"] = self.stats.get("esports_logged", 0) + 1
        self._log(slug, got)
        return got

    def _log(self, slug: str, got: Mapping[str, Any]) -> None:
        """LIVE_FAIR attribution line, at most once per slug per
        log_every_s and on every ok/refused flip."""
        if self.log is None:
            return
        now = time.time()
        key = slug + (":ok" if got.get("ok") else ":no")
        if now - self._logged.get(key, 0.0) < self.log_every_s:
            return
        self._logged[key] = now
        try:
            self.log("LIVE_FAIR", slug=slug, ok=bool(got.get("ok")),
                     why=got.get("why"), source=got.get("source"),
                     p=None if got.get("p") is None else str(got["p"]),
                     lo=None if got.get("lo") is None else str(got["lo"]),
                     hi=None if got.get("hi") is None else str(got["hi"]),
                     confirmed_by=got.get("confirmed_by"),
                     disagree=got.get("disagree"),
                     by_source=got.get("by_source"),
                     **({k: got.get(k) for k in (
                         "esports_format", "intl_slug", "map_how",
                         "trading") if k in got}),
                     label="independent in-play fair; reference only")
        except Exception:                                 # noqa: BLE001
            pass

    def status(self) -> Dict[str, Any]:
        return dict(self.stats, kalshi=None if self.kalshi is None
                    else self.kalshi.status())


def build(guard: Any, pm_get: Optional[Callable[[str], Any]],
          log: Optional[Callable[..., Any]] = None) -> Optional[LiveFair]:
    """The engine's LiveFair, or None with the flag off. Kalshi's reader is
    started only when 'kalshi' is a listed source."""
    if not enabled():
        return None
    kr = None
    if "kalshi" in sources():
        kr = KalshiRef(pm_get=pm_get)
        kr.start()
    return LiveFair(guard, kr, log=log)
