"""Controller hooks for spread / total / team-total / player-prop markets
(29 Nov, issue #251). Classification and strict cross-venue resolution live
in src/pmus_market_types.py; this module is the ONLY thing the trading-first
controller (src/pmus_sports_two_sided.py) calls, through narrow hooks marked
`# MARKET-TYPES HOOK`.

DEFAULT OFF. PMUS_RN1_MARKET_TYPES defaults to "moneyline": `start()` then
returns None, every hook returns its input / None at once, and the
controller behaves exactly as before (flag_off_equivalence.py).

  PMUS_RN1_MARKET_TYPES   moneyline[,spread,total,team_total,prop]
  PMUS_RN1_MKT_SPORTS     leagues whose line markets may be read
                          (default nba,nhl,nfl,cbb,cfb)
  PMUS_RN1_MKT_PERIODS    periods admitted (default fg = full game only)
  PMUS_RN1_MKT_PER_EVENT  candidates per event and kind, nearest 0.50
                          (default 2)
  PMUS_RN1_MKT_REFRESH_S  how often an event is re-read and re-verified
                          (default 120)
  PMUS_RN1_MKT_MAX_AGE_S  a verification older than this admits and keeps
                          nothing (default 360; fail closed)
  PMUS_RN1_EVENT_MULTI    1 = a game's moneyline, spread and total may be
                          held together (default 0 = one market per game,
                          as before). Either way the per-EVENT caps apply.
  PMUS_RN1_EVENT_MAX_MARKETS  markets of one game held at once (default 3)
  PMUS_RN1_EVENT_SPEND_USD / PMUS_RN1_EVENT_UNPAIRED_USD
                          per-event caps. Default AND ceiling = the existing
                          per-market caps (RN1.PER_MARKET_USD /
                          RN1.RESIDUAL_CAP_USD): a value can only lower them.
  PMUS_RN1_MKT_MAX_INTL_SPREAD  widest international book (ask - bid) whose
                          mid may serve as the fair for a line / prop bid
                          (default 0.03). Measured 29 Nov: international
                          moneylines are ~1c wide, but CFB totals averaged
                          15c -- the mid of such a book is not a fair.
  PMUS_RN1_MKT_FAIR_MODE  mid (default) | book. `book`: for a line market the
                          conservative fair is the international BOOK
                          itself -- a YES bid is measured against the
                          international best bid, a NO bid against one minus
                          the best ask (the engine's settled band is widened
                          to them) -- and the width limit becomes
                          PMUS_RN1_MKT_BOOK_MAX_WIDTH (default 0.08). A wide
                          book then LOWERS the bid instead of refusing it.
                          Never a higher bid than `mid` mode gives.
  PMUS_RN1_MKT_MAX_ACTIVE at most this many line / prop markets held at once
                          across all games (default 0 = no extra bound; a
                          probe sets 2). It only refuses selections.
  PMUS_RN1_MKT_REFUSE     families (league:kind:period) never admitted
                          because the international book failed the
                          independence check (analysis/l5/sports/
                          market_types/independence.py: the same top-of-book
                          size on both venues = one market maker quoting
                          both). Default empty: on 29 Nov no family failed
                          (CFB spread/total and NHL total PASS; the rest
                          are not yet recorded -- see PMUS_RN1_MKT_FAMILIES).
  PMUS_RN1_MKT_FAMILIES   optional ALLOWLIST of families; empty = every
                          family not refused. A malformed entry admits
                          nothing.
  PMUS_RN1_PROP_YES_ONLY  1 = a player prop may be bid on its YES side only
                          (see settlement_equivalence); default 0 = props
                          are refused even when `prop` is listed.
  PMUS_RN1_PROP_STATS     prop stat types admitted (default
                          points,rebounds,assists)
  PMUS_RN1_PROP_LIVE      1 = props may be bid in play (default 0: a
                          mid-game injury or ejection is not observable)
  PMUS_RN1_PROP_MAX_FAIR_AGE_S  international quote age above which a prop
                          bid is refused (default 5; the guard's own limit
                          is 20)

What these hooks can do: REMOVE candidates, REMOVE bids, LOWER what an event
may hold. They never place, enlarge or reprice an order and never raise a
limit. Reconcile ownership, the watchdog registry, loss stops, pauses, the
late cutoff and the kickoff rule are the controller's own and are keyed by
market slug, so they cover these markets unchanged; the one thing that is
keyed by the LISTED slug -- the live game state the late cutoff and kickoff
rule read -- is aliased from the game's moneyline here (alias_states)."""
from __future__ import annotations

import os
import threading
import time
from decimal import Decimal as D
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, \
    Tuple

from src import pmus_market_types as MT

NON_ML_PREFIXES = ("asc-", "tsc-", "astatc-")


def _csv(name: str, default: str) -> Tuple[str, ...]:
    return tuple(x.strip().lower() for x in
                 os.getenv(name, default).split(",") if x.strip())


def enabled_kinds(raw: Optional[str] = None) -> Tuple[str, ...]:
    """Kinds PMUS_RN1_MARKET_TYPES admits. Unknown words admit nothing
    (and are reported by `config()`); moneyline is always present -- this
    flag adds types, it never removes the existing book."""
    words = _csv("PMUS_RN1_MARKET_TYPES", "moneyline") if raw is None else \
        tuple(x.strip().lower() for x in raw.split(",") if x.strip())
    out = ["moneyline"]
    for w in words:
        for k in MT.FLAG_KINDS.get(w, ()):
            if k not in out:
                out.append(k)
    return tuple(out)


def unknown_words(raw: Optional[str] = None) -> Tuple[str, ...]:
    words = _csv("PMUS_RN1_MARKET_TYPES", "moneyline") if raw is None else \
        tuple(x.strip().lower() for x in raw.split(",") if x.strip())
    return tuple(w for w in words if w not in MT.FLAG_KINDS)


def is_non_moneyline(slug: Any) -> bool:
    return str(slug or "").startswith(NON_ML_PREFIXES)


#: line-market slug -> its game's moneyline slug, for alias_states. Filled
#: only by a running MarketTypes; empty when the flag is off.
_SIBLING: Dict[str, str] = {}


def alias_states(states: Dict[str, Any]) -> Dict[str, Any]:
    """MARKET-TYPES HOOK (Venue._live_sports). The live listing carries a
    game's state under its moneyline slug only; a spread/total/prop of the
    same game gets the SAME state object, so the late cutoff, overtime
    block and kickoff rule judge it exactly like the moneyline. Returns
    `states` itself, untouched, when nothing is registered."""
    if not _SIBLING:
        return states
    for slug, sib in list(_SIBLING.items()):
        if sib in states:
            states[slug] = states[sib]
        else:
            states.pop(slug, None)
    return states


def event_caps(per_market_usd: Any, residual_usd: Any) -> Dict[str, D]:
    """Per-event caps: the existing per-market caps, optionally LOWERED."""
    def cap(env: str, ceiling: Any) -> D:
        c = D(str(ceiling))
        raw = os.getenv(env, "").strip()
        if not raw:
            return c
        try:
            v = D(raw)
        except Exception:                                # noqa: BLE001
            return D(0)                # unreadable limit = no room
        return min(c, v) if v.is_finite() and v >= 0 else D(0)
    return {"spend": cap("PMUS_RN1_EVENT_SPEND_USD", per_market_usd),
            "unmatched": cap("PMUS_RN1_EVENT_UNPAIRED_USD", residual_usd)}


def event_exposure(markets: Mapping[str, Any], event: str,
                   committed: Callable, *, event_key: Callable,
                   resting_of: Callable[[str, Mapping[str, Any]], list],
                   extra: Optional[Tuple[str, str, Any, Any]] = None
                   ) -> Dict[str, Any]:
    """Committed spend and unpaired cost of EVERY unsettled market of one
    game, added together (treated as fully correlated: the conservative
    sum, no netting between a game's markets). `extra` = (slug, side, px,
    qty) of the order being considered."""
    tot = {"spend": D(0), "unmatched": D(0), "markets": []}
    seen_extra = False
    for s_, mk in (markets or {}).items():
        if event_key(s_) != event or not isinstance(mk, Mapping) or \
                mk.get("settle_px") is not None:
            continue
        rest = list(resting_of(s_, mk))
        if extra and extra[0] == s_:
            rest.append((extra[1], D(str(extra[2])), D(str(extra[3])), False))
            seen_extra = True
        pos = mk.get("pos") or {"YES": "0", "NO": "0"}
        cost = mk.get("cost") or {"YES": "0", "NO": "0"}
        if mk.get("done") and not rest and \
                D(str(pos["YES"])) == 0 and D(str(pos["NO"])) == 0:
            continue
        c = committed(pos, cost, rest)
        tot["spend"] += c["spend"]
        tot["unmatched"] += c["unmatched"]
        if c["spend"] > 0 or c["unmatched"] > 0:
            tot["markets"].append(s_)
    if extra and not seen_extra:
        c = committed({"YES": "0", "NO": "0"}, {"YES": "0", "NO": "0"},
                      [(extra[1], D(str(extra[2])), D(str(extra[3])), False)])
        tot["spend"] += c["spend"]
        tot["unmatched"] += c["unmatched"]
        tot["markets"].append(extra[0])
    return tot


def event_cap_why(markets: Mapping[str, Any], slug: str, side: str, px: Any,
                  qty: Any, *, committed: Callable, event_key: Callable,
                  resting_of: Callable, per_market_usd: Any,
                  residual_usd: Any) -> Optional[str]:
    """Why this exposure-adding order breaks the per-EVENT caps, or None.
    Unreadable = refuse."""
    try:
        caps = event_caps(per_market_usd, residual_usd)
        e = event_exposure(markets, event_key(slug), committed,
                           event_key=event_key, resting_of=resting_of,
                           extra=(slug, side, px, qty))
        tol = D("0.000001")
        if e["spend"] > caps["spend"] + tol:
            return "event_spend:%s>%s" % (e["spend"], caps["spend"])
        if e["unmatched"] > caps["unmatched"] + tol:
            return "event_unpaired:%s>%s" % (e["unmatched"],
                                             caps["unmatched"])
        return None
    except Exception as exc:                             # noqa: BLE001
        return "event_cap_error:%s" % type(exc).__name__


class MarketTypes:
    """Background reader + verifier. Owns no order path: it is given two
    READ functions (PMUS public gateway, international gamma)."""

    def __init__(self, pm_get: Callable[[str], Any],
                 gamma_get: Callable[[str], Any], *,
                 log: Optional[Callable] = None,
                 clock: Callable[[], float] = time.time,
                 kinds: Optional[Iterable[str]] = None,
                 register_siblings: bool = True):
        self.pm_get, self.gamma_get = pm_get, gamma_get
        self.log = log or (lambda *a, **k: None)
        self.clock = clock
        self.kinds = tuple(kinds) if kinds is not None else enabled_kinds()
        #: False for the shadow's own instance: nothing it verifies is
        #: registered with the engine (alias_states, guard)
        self.register_siblings = bool(register_siblings)
        self.sports = _csv("PMUS_RN1_MKT_SPORTS", "nba,nhl,nfl,cbb,cfb")
        self.periods = _csv("PMUS_RN1_MKT_PERIODS", "fg")
        self.per_event = int(os.getenv("PMUS_RN1_MKT_PER_EVENT", "2"))
        self.refresh_s = float(os.getenv("PMUS_RN1_MKT_REFRESH_S", "120"))
        self.max_age_s = float(os.getenv("PMUS_RN1_MKT_MAX_AGE_S", "360"))
        self.gap_s = float(os.getenv("PMUS_RN1_MKT_GAP_S", "0.5"))
        self.multi = os.getenv("PMUS_RN1_EVENT_MULTI", "0").strip() == "1"
        self.event_max = int(os.getenv("PMUS_RN1_EVENT_MAX_MARKETS", "3"))
        self.prop_yes_only = os.getenv("PMUS_RN1_PROP_YES_ONLY",
                                       "0").strip() == "1"
        self.prop_stats = _csv("PMUS_RN1_PROP_STATS",
                               ",".join(MT.DEFAULT_PROP_STATS))
        self.prop_live = os.getenv("PMUS_RN1_PROP_LIVE", "0").strip() == "1"
        self.prop_max_fair_age_s = float(os.getenv(
            "PMUS_RN1_PROP_MAX_FAIR_AGE_S", "5"))
        self.max_intl_spread = float(os.getenv(
            "PMUS_RN1_MKT_MAX_INTL_SPREAD", "0.03"))
        self.fair_mode = os.getenv("PMUS_RN1_MKT_FAIR_MODE",
                                   "mid").strip().lower()
        if self.fair_mode not in ("mid", "book"):
            self.fair_mode = "mid"
        if self.fair_mode == "book":
            self.max_intl_spread = float(os.getenv(
                "PMUS_RN1_MKT_BOOK_MAX_WIDTH", "0.08"))
        try:
            self.max_active = max(0, int(os.getenv(
                "PMUS_RN1_MKT_MAX_ACTIVE", "0")))
        except ValueError:
            self.max_active = 1            # unreadable bound = tightest
        self.refuse = set(_csv("PMUS_RN1_MKT_REFUSE", ""))
        fams = _csv("PMUS_RN1_MKT_FAMILIES", "")
        #: None = no allowlist; a malformed entry leaves an allowlist that
        #: matches nothing (fail closed)
        self.families = None if not fams else {
            f for f in fams if len(f.split(":")) == 3}
        if fams and len(self.families) != len(fams):
            self.families = set()
        self.stop = False
        self._lock = threading.Lock()
        #: event -> {"sibling": aec slug, "game_start": epoch}
        self._want: Dict[str, Dict[str, Any]] = {}
        self._read_at: Dict[str, float] = {}
        #: slug -> {"t", "token", "kind", "sides", "event", "stat", ...}
        self.res: Dict[str, Dict[str, Any]] = {}
        self._targets: Dict[str, Dict[str, Any]] = {}
        self.lost: Dict[str, str] = {}
        self.why: Dict[str, int] = {}
        self.stats = {"events_read": 0, "read_errors": 0, "verified_n": 0,
                      "side_blocks": 0, "event_cap_blocks": 0}
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------ feeding
    def note_siblings(self, targets: Iterable[Mapping[str, Any]]) -> None:
        """The slate's moneyline targets name the games worth reading."""
        want: Dict[str, Dict[str, Any]] = {}
        for tg in targets or []:
            slug = str((tg or {}).get("slug") or "")
            if not slug.startswith("aec-"):
                continue
            ev = MT.event_key(slug)
            if ev is None or ev.split("-")[0] not in self.sports or \
                    "aec-" + ev != slug:
                continue
            want[ev] = {"sibling": slug, "game_start": tg.get("game_start")}
        with self._lock:
            self._want = want

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True,
                                            name="market-types")
            self._thread.start()

    def _loop(self) -> None:
        while not self.stop:
            try:
                self.refresh_once()
            except Exception as exc:                     # noqa: BLE001
                self.stats["read_errors"] += 1
                self.log("market_types_error",
                         err="%s:%s" % (type(exc).__name__, str(exc)[:120]))
            time.sleep(max(2.0, self.refresh_s / 10))

    def refresh_once(self, sleep: Callable[[float], None] = time.sleep
                     ) -> int:
        """Re-read and re-verify every wanted event that is due. Returns
        the number of events read."""
        with self._lock:
            want = dict(self._want)
        now = self.clock()
        n = 0
        for ev, info in want.items():
            if now - self._read_at.get(ev, -1e18) < self.refresh_s:
                continue
            self._read_event(ev, info)
            self._read_at[ev] = self.clock()
            n += 1
            sleep(self.gap_s)
        self._expire(set(want))
        return n

    def _read_event(self, ev: str, info: Mapping[str, Any]) -> None:
        now = self.clock()
        try:
            d = self.pm_get("/v1/events/slug/%s" % ev) or {}
            ue = d.get("event") if isinstance(d, Mapping) and "event" in d \
                else d
            ie = self.gamma_get("/events?slug=%s" % ev)
            markets = [m for m in (ue or {}).get("markets") or []
                       if isinstance(m, Mapping)]
        except Exception as exc:                         # noqa: BLE001
            self.stats["read_errors"] += 1
            self._drop_event(ev, "read_error:%s" % type(exc).__name__)
            return
        self.stats["events_read"] += 1
        ok: Dict[str, Dict[str, Any]] = {}
        cands: Dict[str, list] = {}
        why: Dict[str, int] = {}
        for m in markets:
            kind = MT.kind_of(m)
            if kind == "moneyline" or kind not in self.kinds:
                continue
            slug = str(m.get("slug") or "")
            if m.get("closed") or m.get("active") is False:
                continue
            try:
                if not is_non_moneyline(slug):
                    # every hook recognises a line / prop market by its
                    # slug family: one outside it would be judged as a
                    # moneyline (unverified), so it is never admitted
                    raise MT.Refusal("slug_family_unexpected")
                spec = MT.classify(m)
                if spec["kind"] != kind:
                    raise MT.Refusal("kind_field_vs_structure_mismatch")
                if spec["event"] != ev:
                    raise MT.Refusal("event_mismatch")
                if kind == "prop" and spec["stat"] not in self.prop_stats:
                    raise MT.Refusal("prop_stat_not_enabled")
                family = "%s:%s:%s" % (spec["league"], kind, spec["period"])
                if family in self.refuse:
                    raise MT.Refusal("family_not_independent")
                if self.families is not None and \
                        family not in self.families:
                    raise MT.Refusal("family_not_allowlisted")
                r = MT.resolve(spec, m, ie, periods=self.periods,
                               prop_yes_only=self.prop_yes_only)
            except MT.Refusal as exc:
                key = "%s:%s" % (kind, exc.why)
                why[key] = why.get(key, 0) + 1
                continue
            except Exception as exc:                     # noqa: BLE001
                key = "%s:error:%s" % (kind, type(exc).__name__)
                why[key] = why.get(key, 0) + 1
                continue
            ok[slug] = {"t": now, "token": r["token"], "kind": kind,
                        "sides": tuple(r["sides"]), "event": ev,
                        "period": spec["period"], "line": r["line"],
                        "stat": spec.get("stat"), "intl": r["intl_slug"],
                        "notes": list(r["notes"]),
                        "sibling": info.get("sibling"),
                        "game_start": spec.get("start") or
                        info.get("game_start")}
            um = MT.us_long_mid(m)
            cands.setdefault(kind, []).append((
                abs(um - D("0.5")) if um is not None else D(9), slug, m))
        with self._lock:
            for slug in [s for s, r in self.res.items()
                         if r["event"] == ev and s not in ok]:
                self.res.pop(slug, None)
                self._targets.pop(slug, None)
                self._unregister(slug)
                self.lost[slug] = "verification_lost"
            for slug, r in ok.items():
                self.res[slug] = r
                self.lost.pop(slug, None)
                if self.register_siblings:
                    _SIBLING[slug] = str(info.get("sibling"))
            for slug in [s for s, t in self._targets.items()
                         if t["event"] == ev]:
                self._targets.pop(slug, None)
            for kind, rows in cands.items():
                rows.sort(key=lambda x: (x[0], x[1]))
                for _d, slug, m in rows[:max(0, self.per_event)]:
                    self._targets[slug] = {
                        "event": ev, "slug": slug,
                        "game_start": ok[slug]["game_start"],
                        "market_meta": {k: m.get(k) for k in
                                        ("bestBidQuote", "bestAskQuote")
                                        if m.get(k) is not None}}
            self.stats["verified_n"] = len(self.res)
            for k, v in why.items():
                self.why[k] = self.why.get(k, 0) + v
        self.log("MARKET_TYPES", event=ev, verified=len(ok),
                 candidates=sum(min(len(v), self.per_event)
                                for v in cands.values()), refused=why,
                 label="strict cross-venue resolution; read-only; nothing "
                       "placed")

    def _drop_event(self, ev: str, why: str) -> None:
        with self._lock:
            for slug in [s for s, r in self.res.items() if r["event"] == ev]:
                self.res.pop(slug, None)
                self._targets.pop(slug, None)
                self._unregister(slug)
                self.lost[slug] = why

    def _expire(self, want: set) -> None:
        now = self.clock()
        with self._lock:
            for slug in [s for s, r in self.res.items()
                         if now - r["t"] > self.max_age_s]:
                r = self.res.pop(slug)
                self._targets.pop(slug, None)
                self.lost[slug] = "verification_stale"
                if r["event"] not in want:
                    self._unregister(slug)

    def _unregister(self, slug: str) -> None:
        """Drop the engine-visible state alias of a market this instance
        registered. An instance that registers nothing (the shadow's own
        verifier) removes nothing either: it must never take away an alias
        the LIVE verifier holds for the same market."""
        if self.register_siblings:
            _SIBLING.pop(slug, None)

    # ----------------------------------------------------------- answers
    def verified(self, slug: str) -> Optional[Dict[str, Any]]:
        """The fresh verification for a market, or None (fail closed)."""
        r = self.res.get(slug)
        if not r or self.clock() - r["t"] > self.max_age_s:
            return None
        return r

    def token(self, slug: str) -> Optional[str]:
        r = self.verified(slug)
        return r["token"] if r else None

    def guard_override(self, slug: str) -> Optional[Tuple[bool,
                                                          Optional[str]]]:
        """For the international guard's resolver: (True, token | None) for
        a non-moneyline slug (this module is the ONLY resolver for it), None
        for everything else (the guard resolves it as before)."""
        if not is_non_moneyline(slug):
            return None
        return True, self.token(slug)

    def feed_guard(self, guard: Any) -> None:
        """Keep the guard's token table in step with the verifications:
        a market whose verification lapsed loses its token at once, so the
        guard (require mode) blocks its openings."""
        if guard is None:
            return
        known = set(self.res) | set(self.lost) | {
            s for s in list(getattr(guard, "resolved", {}))
            if is_non_moneyline(s)}
        for slug in known:
            guard.resolved[slug] = self.token(slug)

    def targets(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [{k: v for k, v in t.items() if k != "event"}
                    for s, t in self._targets.items() if self.verified(s)]

    def admit_why(self, slug: str, *, guard: Any, state: Any,
                  now: Optional[float] = None) -> Optional[str]:
        """Why a NON-moneyline market may not be selected / opened, or None.
        Moneylines are not judged here."""
        if not is_non_moneyline(slug):
            return None
        r = self.verified(slug)
        if r is None:
            return "unverified:%s" % self.lost.get(slug, "never_verified")
        if r["kind"] not in self.kinds:
            return "kind_not_enabled:%s" % r["kind"]
        if guard is None or not getattr(guard, "require", False):
            return "no_required_independent_fair"
        if guard.token(slug) != r["token"]:
            return "guard_token_mismatch"
        now = self.clock() if now is None else now
        gs = r.get("game_start")
        if gs is None:
            return "game_start_unknown"
        started = now >= float(gs)
        if started and not state:
            return "in_play_without_event_state"
        if r["kind"] == "prop" and started and not self.prop_live:
            return "prop_in_play_not_enabled"
        return None

    def side_why(self, slug: str, side: str, *, guard: Any, state: Any,
                 now: Optional[float] = None) -> Optional[str]:
        """Why an exposure-ADDING bid on this side is withheld, or None."""
        if not is_non_moneyline(slug):
            return None
        why = self.admit_why(slug, guard=guard, state=state, now=now)
        if why is None:
            r = self.verified(slug) or {}
            if side not in r.get("sides", ()):
                why = "side_not_priced:%s" % side
            else:
                age, width = self._fair_quote(guard, r.get("token"))
                if r.get("kind") == "prop" and (
                        age is None or age > self.prop_max_fair_age_s):
                    why = "prop_fair_stale"
                elif width is None:
                    why = "no_fresh_intl_quote"
                elif width > self.max_intl_spread + 1e-9:
                    why = "intl_book_too_wide:%.3f>%.3f" % (
                        width, self.max_intl_spread)
        if why:
            self.stats["side_blocks"] += 1
        return why

    def widen_band(self, slug: str, guard: Any, lo: Any, hi: Any,
                   source: str) -> Tuple[Any, Any, str]:
        """MARKET-TYPES HOOK (rn1_directional_prob). In `book` mode a line
        market's settled band is widened to the international best bid /
        best ask; it can only widen. Moneylines and `mid` mode: unchanged.
        No fresh two-sided quote: unchanged (side_why refuses the bid)."""
        if self.fair_mode != "book" or not is_non_moneyline(slug) or \
                lo is None or hi is None:
            return lo, hi, source
        try:
            it = guard.intl.fresh(self.token(slug), guard.max_age)
            b, a = D(str(it["bid"])), D(str(it["ask"]))
            if not (D(0) < b < a < D(1)):
                return lo, hi, source
            return min(D(str(lo)), b), max(D(str(hi)), a), source + "_book"
        except Exception:                                # noqa: BLE001
            return lo, hi, source

    @staticmethod
    def _fair_quote(guard: Any, tok: Any) -> Tuple[Optional[float],
                                                   Optional[float]]:
        """(age_s, ask - bid) of the international quote, (None, None)
        when there is no fresh two-sided one."""
        try:
            it = guard.intl.fresh(tok, guard.max_age)
            if not it or it.get("bid") is None or it.get("ask") is None \
                    or float(it["ask"]) <= float(it["bid"]):
                return None, None
            return (guard.intl.clock() - it["t"],
                    float(it["ask"]) - float(it["bid"]))
        except Exception:                                # noqa: BLE001
            return None, None

    def same_event_ok(self, slug: str, other: str) -> bool:
        """May `slug` be held together with `other` of the SAME game?
        Only with PMUS_RN1_EVENT_MULTI=1, only for two different verified
        (or moneyline) markets, never two props, and the per-event caps
        still bound the game as one risk."""
        if not self.multi or slug == other:
            return False
        if not (is_non_moneyline(slug) or is_non_moneyline(other)):
            return False
        for s in (slug, other):
            if is_non_moneyline(s) and self.verified(s) is None:
                return False
            if not (s.startswith("aec-") or is_non_moneyline(s)):
                return False
        ka = (self.verified(slug) or {}).get("kind", "moneyline")
        kb = (self.verified(other) or {}).get("kind", "moneyline")
        return not (ka == "prop" and kb == "prop")

    def status(self) -> Dict[str, Any]:
        with self._lock:
            by: Dict[str, int] = {}
            for r in self.res.values():
                by[r["kind"]] = by.get(r["kind"], 0) + 1
            top = sorted(self.why.items(), key=lambda kv: -kv[1])[:12]
            return {"kinds": list(self.kinds), "events": len(self._want),
                    "verified": by, "targets": len(self._targets),
                    "lost": len(self.lost), "refused_top": dict(top),
                    "multi": self.multi, **self.stats}


# ------------------------------------------------------------ engine glue
def config() -> Dict[str, Any]:
    return {"kinds": list(enabled_kinds()), "unknown": list(unknown_words()),
            "multi": os.getenv("PMUS_RN1_EVENT_MULTI", "0").strip() == "1"}


def start(venue: Any, log: Optional[Callable] = None,
          gamma_get: Optional[Callable] = None) -> Optional[MarketTypes]:
    """A running MarketTypes when a non-moneyline kind is enabled, else
    None (and then every hook below is a no-op)."""
    kinds = enabled_kinds()
    if kinds == ("moneyline",) or unknown_words():
        if unknown_words() and log:
            log("market_types_config_error", unknown=list(unknown_words()),
                effect="moneyline only (fail closed)")
        return None
    if gamma_get is None:
        from src import pmus_sports_xv as XV
        gamma_get = XV.gamma_get
    mt = MarketTypes(venue.gget, gamma_get, log=log, kinds=kinds)
    g = getattr(venue, "guard", None)
    if g is not None:
        g.resolver_override = mt.guard_override
    mt.start()
    if log:
        log("market_types_enabled", kinds=list(kinds), sports=list(mt.sports),
            periods=list(mt.periods), multi=mt.multi,
            prop_yes_only=mt.prop_yes_only,
            guard=None if g is None else bool(getattr(g, "require", False)),
            label="non-moneyline markets need a fresh strict cross-venue "
                  "verification; refused otherwise")
    return mt


def slate(mt: Optional[MarketTypes], out: list, guard: Any = None) -> list:
    """MARKET-TYPES HOOK (Engine.slate_targets): verified line/prop
    candidates join the slate after the listing's own markets."""
    if mt is None:
        return out
    mt.note_siblings(out)
    mt.feed_guard(guard)
    seen = {t["slug"] for t in out}
    return out + [t for t in mt.targets() if t["slug"] not in seen]
