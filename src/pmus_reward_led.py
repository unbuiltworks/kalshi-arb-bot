"""Reward-led market lane inside the existing sports controller (29 Nov 2026).

DEFAULT OFF (PMUS_RN1_REWARD_LED=1 enables). With the flag off no caller
reaches the engine hooks and the controller behaves exactly as before.

WHY. reward_discovery only queried the 2-5 markets that survived the cheap
screen each cycle, while 870 of 1,084 open sports markets carry a liquidity
programme (REWARD_FEASIBILITY_20261129). The achievable share sits in
esports live, ITF tennis, ATP doubles and Czech table tennis; major sports
have ~0 share and stay trading-led, unchanged.

WHAT (all THEORETICAL; reward is never booked as realized):
  1. Discovery   pages /v1/incentives over the WHOLE slate, a bounded number
                 of requests per cycle, cached per market and per
                 programme/period; runs every cycle, slots full or not.
  2. Ranking     conservative share x pool rate / (capital + worst one-leg
                 loss), re-estimated from the CURRENT live book at quote time
                 (competing qualifying depth); a pre-game-only estimate is
                 discounted by PREGAME_FACTOR (default 0 = skipped).
  3. Fair        a reward-led market is a candidate only with an independent
                 fair (intl / Kalshi via the existing guard and live_fair);
                 table tennis and ATP doubles intl mappings and ITF Kalshi
                 series are added here, each a unique match. Esports stays
                 FAIL CLOSED (the venue state has no best-of); an intl
                 format parser is provided (esports_format) but not wired.
  4. Quotes      QTY contracts (default 5) on reward-led markets only, within
                 every existing cap/stop (the final gate re-checks each
                 order incl. resting + reserved); trading EV at the final
                 quantity must be >= 0 against the conservative fair band.
                 Reward never enters that test.
  5. Tags        each reward-led market carries programme/period/day so
                 CAMPAIGN_ECONOMICS can reconcile /v1/incentives/earnings
                 2-4 days later (reconcile()).
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.parse
from datetime import datetime, timezone
from decimal import Decimal as D
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

LABEL = "THEORETICAL_NOT_REALIZED"


def _env(name: str, default: str) -> str:
    return str(os.getenv(name, default)).strip()


def _f(name: str, default: str) -> float:
    try:
        return float(_env(name, default))
    except ValueError:
        return float(default)


ON = _env("PMUS_RN1_REWARD_LED", "0") == "1"
QTY = D(_env("PMUS_RN1_REWARD_LED_QTY", "5"))
MARKETS = max(0, int(_f("PMUS_RN1_REWARD_LED_MARKETS", "1")))
#: SOFT reservation: slots a qualifying reward-led candidate may claim
#: ahead of trading-led ones. Unused (no candidate qualifies) = free for
#: trading-led markets.
RESERVE = max(0, int(_f("PMUS_RN1_REWARD_LED_RESERVE", "1")))
DISC_REQS = max(1, int(_f("PMUS_RN1_REWARD_LED_DISCOVERY_REQS", "2")))
DISC_REFRESH_S = _f("PMUS_RN1_REWARD_LED_REFRESH_S", "900")
DISC_EVERY_S = _f("PMUS_RN1_REWARD_LED_DISCOVERY_S", "60")
BOOKS_PER_CYCLE = max(1, int(_f("PMUS_RN1_REWARD_LED_BOOKS", "3")))
SCORE_TTL_S = _f("PMUS_RN1_REWARD_LED_SCORE_TTL_S", "60")
CONS_FACTOR = _f("PMUS_RN1_REWARD_LED_CONS", str(0.343 * 0.5))
PREGAME_FACTOR = _f("PMUS_RN1_REWARD_LED_PREGAME_FACTOR", "0")
MIN_SCORE = _f("PMUS_RN1_REWARD_LED_MIN_SCORE", "0")
MAKER_FEE = D(_env("PMUS_RN1_REWARD_LED_MAKER_FEE", "0"))
BAND_HALF = _f("PMUS_RN1_REWARD_LED_BAND_HALF", "0.01")
ROTATE_S = _f("PMUS_RN1_REWARD_LED_ROTATE_S", "120")
LEAGUE_LIST = tuple(dict.fromkeys(x.strip().lower() for x in _env(
    "PMUS_RN1_REWARD_LED_LEAGUES",
    "setkamecz,itfwo,itfme,atpdb,dota2,valorant,cs2").split(",")
    if x.strip()))
LEAGUES = frozenset(LEAGUE_LIST)
#: PMUS_RN1_REWARD_LED_LEAGUE_ORDER=1 (default off): the LEAGUES list order
#: is a strict preference -- every qualifying market of an earlier league
#: ranks (and has its book read) before any of a later one; score orders
#: within a league. Owner 29 Nov: table tennis (setkamecz) first, rolling
#: from one match to the next. Off = pool rate / score only, as before.
LEAGUE_ORDER = _env("PMUS_RN1_REWARD_LED_LEAGUE_ORDER", "0") == "1"
ESPORTS = frozenset(("dota2", "valorant", "cs2", "lol", "val"))
#: intl event-slug prefix per PMUS league (name-matched, unique)
INTL_PREFIX = {"setkamecz": "setkamecz-", "atpdb": "atp-doubles-"}
#: Kalshi series per PMUS league (read-only reference, unique match)
KALSHI_SERIES = {"itfwo": "KXITFWMATCH", "itfme": "KXITFMATCH"}


def league(slug: str) -> str:
    p = str(slug or "").split("-")
    return p[1].lower() if len(p) > 2 and p[0] == "aec" else ""


def league_rank(slug: str) -> int:
    """0 for every league unless LEAGUE_ORDER: then its position in
    PMUS_RN1_REWARD_LED_LEAGUES (unlisted = after all listed)."""
    if not LEAGUE_ORDER:
        return 0
    lg = league(slug)
    return LEAGUE_LIST.index(lg) if lg in LEAGUES else len(LEAGUE_LIST)


def qualifying(orders: Mapping[str, Any], bbo: Mapping[str, Any],
               max_spread: Any) -> bool:
    """Qualifying presence NOW (metrics only, never a decision): an open
    YES bid AND an open NO bid, the best of each within the programme's
    maxSpread of the current mid (the venue's two-sided rule;
    src.pmus_sports_rewards.legs_within_max_spread). Target size is not
    checked here: the share estimate already discounts for it."""
    from src import pmus_sports_rewards as R
    best: Dict[str, float] = {}
    try:
        for o in (orders or {}).values():
            if o.get("open"):
                sd = str(o.get("side")).upper()
                best[sd] = max(best.get(sd, 0.0), float(o["px"]))
        if "YES" not in best or "NO" not in best:
            return False
        ms = None if max_spread is None else float(max_spread)
        return R.legs_within_max_spread(best["YES"], best["NO"],
                                        float(bbo["bid"]), float(bbo["ask"]),
                                        ms)
    except Exception:                                     # noqa: BLE001
        return False


def is_reward_led_league(slug: str) -> bool:
    return league(slug) in LEAGUES


def category(slug: str) -> str:
    lg = league(slug)
    if lg in ESPORTS:
        return "esports"
    if lg.startswith("setka"):
        return "table_tennis"
    if lg.startswith("itf"):
        return "itf_tennis"
    if lg == "atpdb":
        return "atp_doubles"
    return "trading_led"


def fair_mapped(slug: str) -> bool:
    """Is there an independent-fair route for this league (intl or Kalshi)
    added or already present? Esports: none (fail closed)."""
    lg = league(slug)
    return lg in INTL_PREFIX or lg in KALSHI_SERIES


# ------------------------------------------------------------ 1. discovery
class Discovery:
    """Continuous programme discovery over the whole slate.

    ``feed(slugs)`` sets the universe; ``step()`` spends at most DISC_REQS
    incentives requests (each up to SYMBOLS_BATCH symbols) on the stalest
    slugs. Programmes are cached per slug (refresh DISC_REFRESH_S) and the
    period terms per (programId, start)."""

    def __init__(self, get: Callable[[str], Any],
                 clock: Callable[[], float] = time.time,
                 reqs: int = DISC_REQS, refresh_s: float = DISC_REFRESH_S):
        self.get, self.clock = get, clock
        self.reqs, self.refresh_s = reqs, refresh_s
        self.universe: set = set()
        self.seen: Dict[str, float] = {}
        self.prog: Dict[str, Optional[Dict[str, Any]]] = {}
        self.periods: Dict[tuple, Dict[str, Any]] = {}
        self.stats = {"steps": 0, "requests": 0, "errors": 0,
                      "programmes": 0, "last_step": None}

    def feed(self, slugs: Iterable[str]) -> None:
        self.universe |= {str(s) for s in slugs if s}

    def stale(self) -> List[str]:
        now = self.clock()
        return sorted((s for s in self.universe
                       if now - self.seen.get(s, -1e18) > self.refresh_s),
                      key=lambda s: (self.seen.get(s, -1e18), s))

    def step(self) -> Dict[str, Any]:
        from src import pmus_sports_rewards as R
        st = self.stale()
        batch = R.SYMBOLS_BATCH
        want = st[:self.reqs * batch]
        if not want:
            self.stats["last_step"] = self.clock()
            return {"queried": 0, "requests": 0}
        found, diag = R.fetch_programs(self.get, want, batch=batch)
        pm = R.build_program_map(found)
        now = self.clock()
        if diag["errors"]:
            self.stats["errors"] += len(diag["errors"])
        ok = not diag["errors"]
        for s in want:
            if ok or s in found:
                self.seen[s] = now
                self.prog[s] = pm.get(s)
        for row in pm.values():
            for p in row["periods"]:
                self.periods[(p.get("programId"), p.get("start"))] = p
        self.stats["steps"] += 1
        self.stats["requests"] += diag["requests"]
        self.stats["programmes"] = sum(1 for v in self.prog.values() if v)
        self.stats["last_step"] = now
        return {"queried": len(want), "requests": diag["requests"],
                "rewarded": len(pm), "errors": diag["errors"][:3]}

    def current_period(self, slug: str, live: bool) -> Optional[dict]:
        """Check a discovery result without fetching or renewing its age.

        The persisted book tag describes which period earned our selection.
        Only a fresh, active venue period can support another bid.
        """
        from src import pmus_sports_rewards as R
        try:
            now = self.clock()
            age = now - self.seen[slug]
            prog = self.prog[slug]
            if not (prog and 0 <= age <= self.refresh_s < math.inf):
                return None
            if prog.get("instrumentState") not in (None, "INSTRUMENT_STATE_OPEN"):
                return None
            valid = []
            for p in prog["periods"]:
                pid = p.get("programId")
                if (not isinstance(pid, str) or not pid.strip()
                        or p.get("status") != "active" or p.get("unknown_terms")
                        or R._ts(p.get("start")) is None
                        or (p.get("end") is not None and R._ts(p["end"]) is None)
                        or not 0 < p["pool"] < math.inf
                        or not 0 < p["target"] < math.inf
                        or not 0 <= p["df"] <= 1
                        or (p.get("maxSpread_raw") is not None
                            and not p.get("maxSpread"))):
                    continue
                valid.append(p)
            return R.paying_period(dict(prog, periods=valid), now, event_live=live)
        except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError, OSError):
            return None

    def coverage(self) -> Dict[str, Any]:
        now = self.clock()
        fresh = sum(1 for s in self.universe
                    if now - self.seen.get(s, -1e18) <= self.refresh_s)
        return {"universe": len(self.universe), "fresh": fresh,
                "with_programme": self.stats["programmes"],
                "periods_cached": len(self.periods), **self.stats}


# -------------------------------------------------------------- 2. scoring
def score(book_md: Mapping[str, Any], period: Mapping[str, Any],
          qty: Any, tick: float, live: bool) -> Dict[str, Any]:
    """Conservative reward per dollar of (capital + worst one-leg loss) for
    QTY joined at the CURRENT best bid and best ask. Competing depth is the
    live book's own. A pre-game book (live=False) is discounted by
    PREGAME_FACTOR (0 = skipped: thin pre-game books inflate share)."""
    from src import pmus_sports_rewards as R
    bids, asks = R.book_sides(book_md or {})
    if not bids or not asks:
        return {"why": "no_two_sided_book"}
    q = float(qty)
    s = R.quote_shares(bids, asks, float(tick), float(period["df"]),
                       float(period["targetSize"]), q,
                       period.get("maxSpread"))
    raw = 0.5 * (s["bid"]["share"] + s["ask"]["share"])
    phase_f = 1.0 if live else PREGAME_FACTOR
    if phase_f <= 0:
        return {"why": "pregame_estimate_skipped", "raw_share": raw}
    cons = raw * CONS_FACTOR * phase_f
    bb, ba = bids[0][0], asks[0][0]
    capital = q * (bb + (1.0 - ba))
    worst = q * max(bb, 1.0 - ba)
    usd_h = float(period["pool_rate_usd_s"]) * cons * 3600.0
    denom = capital + worst
    return {"raw_share": round(raw, 6), "cons_share": round(cons, 6),
            "usd_per_hour": round(usd_h, 6), "capital_usd": round(capital, 4),
            "worst_one_leg_usd": round(worst, 4),
            "score": (usd_h / denom) if denom > 0 else 0.0,
            "best_bid": bb, "best_ask": ba, "live": bool(live),
            "phase_factor": phase_f, "label": LABEL}


# ------------------------------------------------------------- 4. trade EV
def side_ev(band: Optional[Mapping[str, Any]], side: str, px: Any,
            qty: Any = 1) -> Optional[D]:
    """Trading EV (USD) of a resting maker bid at ``px`` for ``qty`` on
    ``side`` against the CONSERVATIVE edge of the independent fair band
    (YES: band low; NO: 1 - band high), net of MAKER_FEE per contract.
    None = no fair (do not quote). Reward is never part of this."""
    if not band:
        return None
    try:
        lo = D(str(band.get("lo", band.get("p"))))
        hi = D(str(band.get("hi", band.get("p"))))
        p, q = D(str(px)), D(str(qty))
    except Exception:                                     # noqa: BLE001
        return None
    worth = lo if str(side).upper() == "YES" else (D(1) - hi)
    return (worth - p - MAKER_FEE) * q


# -------------------------------------------------- 3. fair mappings (intl)
def _norm(x: Any) -> str:
    return " ".join(re.sub(r"[^a-z0-9 /]", " ",
                           str(x or "").lower()).split())


def _doubles_surnames(team: str) -> Optional[tuple]:
    """'Ambrogi L E / Gomez J S' -> ('ambrogi','gomez'); intl 'Arias/Carou'
    -> ('arias','carou'). Words of one letter (initials) are dropped; a
    multi-word surname is joined ('alvarez valdes' -> 'alvarezvaldes')."""
    parts = [p for p in str(team or "").split("/")]
    if len(parts) != 2:
        return None
    out = []
    for p in parts:
        w = [x for x in _norm(p).replace("/", " ").split() if len(x) > 1]
        if not w:
            return None
        out.append("".join(w))
    return tuple(out)


def _intl_events(gamma_get: Callable[[str], Any], q: str) -> list:
    res = gamma_get("/public-search?" + urllib.parse.urlencode(
        {"q": q, "limit_per_type": 40, "events_status": "active"})) or {}
    return [e for e in ((res.get("events") or [])
                        if isinstance(res, Mapping) else [])
            if isinstance(e, Mapping) and not e.get("closed")]


def _slug_date(slug: str):
    from datetime import date
    try:
        y, mo, d = str(slug).rsplit("-", 3)[-3:]
        return date(int(y), int(mo), int(d))
    except (ValueError, TypeError):
        return None


def _surname_eq(a: str, b: str) -> bool:
    """Equal, or a compound surname whose last part is the other name
    ('depena' / 'pena'), at least 4 letters."""
    if a == b:
        return True
    s_, l_ = sorted((a, b), key=len)
    return len(s_) >= 4 and l_.endswith(s_)


def _same(got: list, want: list, lg: str) -> bool:
    if None in got:
        return False
    if lg != "atpdb":
        return got == want
    return all(len(g) == 2 and len(w) == 2 and
               all(_surname_eq(x, y) for x, y in zip(g, w))
               for g, w in zip(got, want))


def resolve_intl(gamma_get: Callable[[str], Any], slug: str,
                 pm_outcomes: Optional[list]) -> Optional[str]:
    """The intl token that prices PMUS YES for a table-tennis or ATP-doubles
    market, or None. EVERY condition must hold, for exactly one market:
      * league in INTL_PREFIX; intl event slug has that prefix;
      * slug dates within one day; event and market open; the market is
        the event's own 'moneyline' with exactly two outcomes/tokens;
      * both sides' names equal (singles: full normalized names; doubles:
        both surnames of both teams), in the same or swapped order -- a
        swapped match takes intl's SECOND token (still PMUS YES)."""
    if os.getenv("PMUS_RN1_REWARD_LED_FAIR", "0").strip() != "1":
        return None
    lg = league(slug)
    pre = INTL_PREFIX.get(lg)
    if not pre or not pm_outcomes or len(pm_outcomes) != 2:
        return None
    when = _slug_date(slug)
    if when is None:
        return None
    if lg == "atpdb":
        want = [_doubles_surnames(pm_outcomes[0]),
                _doubles_surnames(pm_outcomes[1])]
        key = _doubles_surnames
        q = " ".join(want[0] or ())
    else:
        want = [_norm(pm_outcomes[0]), _norm(pm_outcomes[1])]
        key = _norm
        q = want[0].split()[0] if want[0] else ""
    if not all(want) or want[0] == want[1] or not q:
        return None
    hits = set()
    for ev in _intl_events(gamma_get, q):
        es = str(ev.get("slug") or "")
        if not es.startswith(pre):
            continue
        d = _slug_date(es)
        if d is None or abs((d - when).days) > 1:
            continue
        for x in ev.get("markets") or []:
            if not isinstance(x, Mapping) or x.get("slug") != es or \
                    x.get("closed") or \
                    str(x.get("sportsMarketType") or "") != "moneyline":
                continue
            try:
                io = json.loads(x.get("outcomes") or "[]")
                toks = json.loads(x.get("clobTokenIds") or "[]")
            except (TypeError, ValueError):
                continue
            if len(io) != 2 or len(toks) != 2:
                continue
            got = [key(io[0]), key(io[1])]
            if _same(got, want, lg):
                hits.add(str(toks[0]))
            elif _same(got, want[::-1], lg):
                hits.add(str(toks[1]))
    return hits.pop() if len(hits) == 1 else None


def kalshi_series(lg: str) -> Optional[str]:
    if os.getenv("PMUS_RN1_REWARD_LED_FAIR", "0").strip() != "1":
        return None
    return KALSHI_SERIES.get(lg)


def kalshi_settlement_ok(km: Mapping[str, Any]) -> Optional[str]:
    """ITF: Kalshi's rule is '<player> wins the <A> vs <B> professional
    tennis match ...' (a full-match winner). None = acceptable."""
    if str(km.get("market_type") or "binary") != "binary":
        return "not_binary"
    rule = str(km.get("rules_primary") or "").lower()
    if " wins the " not in rule or " match" not in rule:
        return "rule_not_match_winner"
    if any(w in rule for w in (" set ", "game winner", "handicap",
                               "spread", "total ")):
        return "rule_not_full_match"
    return None


def esports_format(event: Mapping[str, Any]) -> Optional[int]:
    """Best-of from an intl esports event: title '(BO3)' and/or score
    '...|Bo3'. Both present must agree; odd 1..7 only. NOT wired into the
    opening rule (esports stays fail closed until verified reliable)."""
    got = set()
    m = re.search(r"\(bo(\d)\)", str(event.get("title") or "").lower())
    if m:
        got.add(int(m.group(1)))
    m = re.search(r"\|bo(\d)\s*$", str(event.get("score") or "").lower())
    if m:
        got.add(int(m.group(1)))
    if len(got) != 1:
        return None
    bo = got.pop()
    return bo if 1 <= bo <= 7 and bo % 2 == 1 else None


# ---------------------------------------------------------- 5. reconcile
def tag(slug: str, period: Mapping[str, Any], sc: Mapping[str, Any],
        now: Optional[float] = None) -> Dict[str, Any]:
    now = time.time() if now is None else now
    return {"programId": period.get("programId"),
            "period": period.get("period"), "start": period.get("start"),
            "pool": period.get("pool"), "category": category(slug),
            "day": datetime.fromtimestamp(now, timezone.utc
                                          ).strftime("%Y-%m-%d"),
            "tagged_at": now, "est_usd_per_hour": sc.get("usd_per_hour"),
            "cons_share": sc.get("cons_share"), "qty": str(QTY),
            "label": LABEL}


def reconcile(tags: Mapping[str, Iterable[Mapping[str, Any]]],
              rows: Iterable[Mapping[str, Any]],
              now: Optional[float] = None) -> Dict[str, Any]:
    """Per tagged reward-led market: venue rows by status vs the tag's day;
    'awaiting' until 4 days after the tag, then 'credited' (a PAID row) or
    'not_credited'. Only PAID is realized; nothing here touches P&L."""
    now = time.time() if now is None else now
    by: Dict[str, Dict[str, D]] = {}
    for r in rows or ():
        if not isinstance(r, Mapping):
            continue
        s = str(r.get("marketSlug") or "")
        if s not in tags:
            continue
        st = str(r.get("status") or "").upper()
        b = "paid" if "PAID" in st else "pending" if "PEND" in st \
            else "skipped" if "SKIP" in st else "other"
        try:
            amt = D(str(r.get("reward", r.get("amount")) or 0))
        except Exception:                                 # noqa: BLE001
            amt = D(0)
        by.setdefault(s, {k: D(0) for k in
                          ("paid", "pending", "skipped", "other")})[b] += amt
    out = {}
    for s, tl in tags.items():
        tl = list(tl)
        if not tl:
            continue
        t0 = min(float(t.get("tagged_at") or now) for t in tl)
        r_ = by.get(s) or {k: D(0) for k in
                           ("paid", "pending", "skipped", "other")}
        age_d = (now - t0) / 86400.0
        status = "credited" if r_["paid"] > 0 else \
            "awaiting" if age_d < 4.0 else "not_credited"
        out[s] = {"category": tl[-1].get("category"),
                  "programmes": sorted({str(t.get("programId"))
                                        for t in tl}),
                  "days": sorted({str(t.get("day")) for t in tl}),
                  "age_days": round(age_d, 2), "status": status,
                  **{k + "_usd": str(v) for k, v in r_.items()}}
    return {"markets": out, "n": len(out),
            "credited": sum(1 for v in out.values()
                            if v["status"] == "credited"),
            "awaiting": sum(1 for v in out.values()
                            if v["status"] == "awaiting"),
            "label": "only PAID rows are realized reward"}


def cfg() -> Dict[str, Any]:
    return {"on": ON, "qty": str(QTY), "markets": MARKETS,
            "reserve_soft": RESERVE, "discovery_reqs": DISC_REQS,
            "refresh_s": DISC_REFRESH_S, "books_per_cycle": BOOKS_PER_CYCLE,
            "cons_factor": CONS_FACTOR, "pregame_factor": PREGAME_FACTOR,
            "min_score": MIN_SCORE, "leagues": list(LEAGUE_LIST),
            "league_order": LEAGUE_ORDER,
            "esports": "fail_closed_without_format",
            "fair": _env("PMUS_RN1_REWARD_LED_FAIR", "0") == "1"}
