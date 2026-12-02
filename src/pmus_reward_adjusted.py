"""Reward-adjusted market ranking and capital allocation (default OFF).

    PMUS_REWARD_ADJ_RANK=1   reorder selection candidates by modelled
                             reward-adjusted EV per capital-hour
    PMUS_REWARD_ADJ_ALLOC=1  redistribute the EXISTING per-market dollar cap,
                             campaign spend budget and favoured-side ladder
                             depth toward the best markets (reduce-only)
    PMUS_REWARD_ADJ_REDISTRIBUTE=1  (DEVELOPMENT ONLY; a modifier of the two
                             flags above, nothing without them) promotion
                             on the POOLED account x UTC-day total and the
                             JOINT (trading edge + reward) EV; allocation
                             may also INCREASE a confident market's ladder
                             depth up to the configured ladder N and its
                             budget up to the existing per-market cap,
                             taking free campaign spend from worse markets.
                             Every cap stays a ceiling; see the
                             REDISTRIBUTE section at the end

Pure arithmetic. No network, no clock, no order path: the engine passes in
only data it has already fetched and cached (the incentives programme map,
the public book kept by its last read, its spec cache, its listing-edge
hint). Every reward figure here is MODELLED / THEORETICAL, never realized:
a programme is a published pool, not a payment.

Per market, for our feasible quote (our clip, at the touch minus the
configured offset, the pair cap applied as the quoting rule does):

    reward_gross_usd_h  = score_quote(...)["usd_per_hour"]
                          (= our score share x pool rate, venue rule)
    reward_model_usd_h  = reward_gross x qualifying uptime x calibration
    projected_usd       = reward_model x min(horizon, period) hours
    reward_payable_usd_h= reward_model if the projected total of the
                          market's PAYOUT GROUPING reaches the $1 floor,
                          else 0 (rewards under $1 are not paid). The
                          grouping is the one verified against every
                          bot-era venue row (analysis/l5/sports/
                          REWARD_PAYOUT_GROUPING_20261202.md): ONE group
                          per account per UTC calendar date on which the
                          paid time period ENDS, across every programme,
                          with no carry-over of a sub-$1 day
                          (PMUS_REWARD_ADJ_GROUP_SCOPE, see GROUP_SCOPE)
    risk_usd_h          = fills per resting contract-hour x contracts
                          resting x adverse move per filled contract
                          (ASSUMED allowances unless measured)
    reward_adj_usd_h    = reward_payable - risk
    capital_usd         = what the quote commits (both legs filled)
    ev_per_capital_h    = reward_adj / capital
    trade_edge          = the engine's existing trading-edge estimate,
                          per contract, REPORTED SEPARATELY and never
                          added: rewards are additive economics, never
                          permission for a negative-edge trade.

Ranking (PMUS_REWARD_ADJ_RANK): candidates with a fresh, positive
ev_per_capital_h and a trading edge that is not known to be negative move
to the front, best first; every other candidate keeps its existing
relative order behind them. Nothing is dropped; every bid still passes
every gate and cap.

Allocation (PMUS_REWARD_ADJ_ALLOC): see allocate(). Never above any
existing cap, never above the existing clip, never more total exposure;
any missing or stale input -> the existing behaviour for that market (and
for the budget split, for every market).

THE ADAPTER: score_quote() is the ONE call into the venue scoring
functions (src/pmus_sports_rewards). A corrected scorer (tick size, side
ordering, pool normalisation, competition) drops in there and nowhere
else.
"""
from __future__ import annotations

import os
from decimal import Decimal as D
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional

LABEL = "MODELLED_REWARD_NOT_REALIZED"


def _f(name: str, default: str) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return float(default)


RANK_ON = os.getenv("PMUS_REWARD_ADJ_RANK", "0").strip() == "1"
ALLOC_ON = os.getenv("PMUS_REWARD_ADJ_ALLOC", "0").strip() == "1"
#: DEVELOPMENT ONLY (default OFF): modifies RANK / ALLOC, see redistribute
REDIST_ON = os.getenv("PMUS_REWARD_ADJ_REDISTRIBUTE", "0").strip() == "1"
#: a cached book / programme older than this is stale -> not ranked
MAX_AGE_S = _f("PMUS_REWARD_ADJ_MAX_AGE_S", "120")
#: projection horizon for the payout floor (bounded by the period)
HORIZON_H = _f("PMUS_REWARD_ADJ_HORIZON_H", "3")
#: venue minimum payout per grouping (rewards under $1 are not paid)
PAYOUT_FLOOR_USD = _f("PMUS_REWARD_ADJ_PAYOUT_FLOOR_USD", "1")
#: Which grouping the $1 floor is applied to.
#:   "account_utc_period_end" (default; VERIFIED 2 Dec 2026 against all
#:     116 bot-era venue rows, 0 misexplained, day boundary 00:00Z +-15
#:     min): one group per account per UTC calendar date on which the paid
#:     time period ends (day_of: at event start; live: at settlement).
#:     Every programme and period of the account pools into it. A group
#:     under $1 is SKIPPED outright: nothing carries over to a later day.
#:   "programme_period_et": the earlier advisory default (programme |
#:     period | Eastern date), kept only for comparison; it misexplains
#:     56 of the 116 rows.
GROUP_SCOPE_VERIFIED = "account_utc_period_end"
GROUP_SCOPE_LEGACY = "programme_period_et"
_scope = os.getenv("PMUS_REWARD_ADJ_GROUP_SCOPE",
                   GROUP_SCOPE_VERIFIED).strip()
GROUP_SCOPE = _scope if _scope in (GROUP_SCOPE_VERIFIED,
                                   GROUP_SCOPE_LEGACY) \
    else GROUP_SCOPE_VERIFIED
# ASSUMED allowances (used only when no measurement is passed in)
UPTIME_ASSUMED = _f("PMUS_REWARD_ADJ_UPTIME", "0.5")
FILLS_PER_CONTRACT_H_ASSUMED = _f("PMUS_REWARD_ADJ_FILLS_PER_CONTRACT_H",
                                  "0.5")
ADVERSE_TICKS_ASSUMED = _f("PMUS_REWARD_ADJ_ADVERSE_TICKS", "2")
#: relative fill rate of ladder level k vs level 0 (= decay ** k), ASSUMED
LEVEL_FILL_DECAY = _f("PMUS_REWARD_ADJ_LEVEL_FILL_DECAY", "0.5")
#: allocation recomputed at most this often (engine side)
ALLOC_S = _f("PMUS_REWARD_ADJ_ALLOC_S", "30")
LOG_S = _f("PMUS_REWARD_ADJ_LOG_S", "60")
EPS = 1e-12
#: REDISTRIBUTE confidence: every MODELLED gain (reward and trading edge) is
#: multiplied by this haircut before the ASSUMED risk is subtracted; an
#: increase needs the haircut joint EV per capital-hour > REDIST_MIN_EV
REDIST_HAIRCUT = max(0.0, min(1.0, _f("PMUS_REWARD_ADJ_REDIST_HAIRCUT",
                                      "0.5")))
REDIST_MIN_EV = _f("PMUS_REWARD_ADJ_REDIST_MIN_EV", "0")


def config() -> Dict[str, Any]:
    return {"rank": RANK_ON, "alloc": ALLOC_ON, "redistribute": REDIST_ON,
            "redist_haircut": REDIST_HAIRCUT, "redist_min_ev": REDIST_MIN_EV,
            "max_age_s": MAX_AGE_S,
            "horizon_h": HORIZON_H, "payout_floor_usd": PAYOUT_FLOOR_USD,
            "group_scope": GROUP_SCOPE,
            "uptime_assumed": UPTIME_ASSUMED,
            "fills_per_contract_h_assumed": FILLS_PER_CONTRACT_H_ASSUMED,
            "adverse_ticks_assumed": ADVERSE_TICKS_ASSUMED,
            "level_fill_decay_assumed": LEVEL_FILL_DECAY, "label": LABEL}


# ---------------------------------------------------------------- ADAPTER
def score_quote(book_md: Mapping[str, Any], period: Mapping[str, Any],
                yes_levels: List[tuple], no_levels: List[tuple],
                tick: float, own_yes: Optional[List[tuple]] = None,
                own_no: Optional[List[tuple]] = None) -> Dict[str, Any]:
    """THE scoring adapter: theoretical reward of OUR complete quote
    (YES bids ``yes_levels`` [(px, qty)], NO bids ``no_levels`` [(contract
    px, qty)]) in this public book under the programme ``period`` (the
    dict pmus_sports_rewards.paying_period returns). ``own_*``: our size
    already visible in the book at those prices (removed once).

    Returns {"usd_per_hour", "share", "bid_share", "ask_share",
    "max_spread_ok"}. Replace the body to plug in a corrected scorer."""
    from src import pmus_sports_rewards as R
    est = R.ladder_quote_estimate(book_md or {}, period, list(yes_levels),
                                  list(no_levels), float(tick),
                                  list(own_yes or []), list(own_no or []))
    ev = est.get("rate_usd_s_event_shared")
    return {"usd_per_hour": float(est.get("est_usd_per_hour") or 0.0),
            # the event-split reading of the shared pool (2 Dec scoring
            # validation: the best-supported split); None = not reported
            "usd_per_hour_event_shared":
                None if ev is None else float(ev) * 3600.0,
            "share": float(est.get("share") or 0.0),
            "bid_share": float(est.get("bid_share") or 0.0),
            "ask_share": float(est.get("ask_share") or 0.0),
            "max_spread_ok": est.get("max_spread_ok")}


SCORER: Callable[..., Dict[str, Any]] = score_quote


# ------------------------------------------------------------- the quote
def feasible_quote(best_bid: float, best_ask: float, tick: float,
                   pair_cap: Optional[float],
                   offset_ticks: int = 0) -> Optional[tuple]:
    """(yes_px, no_px) our two first bids would rest at: each touch minus
    ``offset_ticks``; when the pair exceeds the pair cap the dearer leg is
    lowered to fit (the quoting rule's arithmetic). None = no room."""
    if tick <= 0:
        return None
    y = round(best_bid - offset_ticks * tick, 10)
    n = round((1.0 - best_ask) - offset_ticks * tick, 10)
    if pair_cap is not None and y + n > pair_cap + EPS:
        over = y + n - pair_cap
        if y >= n:
            y -= over
        else:
            n -= over
        # back onto the tick grid, downward
        y = int(y / tick + 1e-9) * tick
        n = int(n / tick + 1e-9) * tick
    if not (0.0 < y < 1.0 and 0.0 < n < 1.0):
        return None
    return round(y, 10), round(n, 10)


def _best(levels: Any, bid: bool) -> Optional[float]:
    best = None
    for lv in levels or ():
        try:
            if isinstance(lv, Mapping):
                px = lv.get("px")
                px = px.get("value") if isinstance(px, Mapping) else px
                q = float(lv.get("qty"))
            else:
                px, q = lv[0], float(lv[1])
            px = float(px)
        except Exception:                                 # noqa: BLE001
            continue
        if q <= 0:
            continue
        if best is None or (px > best if bid else px < best):
            best = px
    return best


def touch(book_md: Mapping[str, Any]) -> Optional[tuple]:
    """(best bid, best ask) of a public book (``offers`` preferred)."""
    if not isinstance(book_md, Mapping):
        return None
    b = _best(book_md.get("bids"), True)
    a = _best(book_md.get("offers") if "offers" in book_md
              else book_md.get("asks"), False)
    if b is None or a is None or not b < a:
        return None
    return b, a


def _ts(v: Any) -> Optional[float]:
    """Epoch seconds from an ISO time ("2026-12-05 19:00:00+00",
    "...Z", "...+00:00") or a number; None when unreadable."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        s = str(v).strip().replace(" ", "T").replace("Z", "+00:00")
        if len(s) >= 3 and s[-3] in "+-" and s[-2:].isdigit():
            s += ":00"                       # "+00" -> "+00:00"
        d = datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.timestamp()
    except (TypeError, ValueError):
        return None


def period_end_ts(period: Mapping[str, Any], now: float,
                  event_start: Any = None) -> Optional[float]:
    """When the paid time period ends (epoch s), the instant that decides
    its payout group. day_of: at event start. live: at settlement, which
    is not known in advance -> event start (or now, if unknown) plus the
    period's paced length (period_s), never before now. early: 6 h before
    event start. daily / daily_event: the next midnight Eastern (fixed
    UTC-5, as the advisory). None when the inputs do not say."""
    per = str(period.get("period") or "")
    est = _ts(event_start)
    secs = float(period.get("period_s") or 0.0)
    if per == "day_of":
        return est
    if per == "early":
        return None if est is None else est - 6 * 3600.0
    if per == "live":
        start = est if est is not None and est <= now else now
        return max(now, start + secs)
    if per in ("daily", "daily_event"):
        et = datetime.fromtimestamp(now, timezone.utc) - timedelta(hours=5)
        nxt = datetime(et.year, et.month, et.day, tzinfo=timezone.utc) + \
            timedelta(days=1, hours=5)
        return nxt.timestamp()
    return None


def payout_day(period: Optional[Mapping[str, Any]], now: float,
               event_start: Any = None, et_day: str = "") -> str:
    """The ``day`` part of the market's payout group. Verified scope: the
    UTC calendar date on which the paid period ends (now when unknown).
    Legacy scope: ``et_day`` (the Eastern date the caller passes)."""
    if GROUP_SCOPE == GROUP_SCOPE_LEGACY:
        return et_day
    end = period_end_ts(period, now, event_start) if period else None
    end = now if end is None else end
    return datetime.fromtimestamp(end, timezone.utc).date().isoformat()


def group_key(slug: str, period: Mapping[str, Any], day: str) -> str:
    """The payout grouping the $1 floor is applied to. Verified scope:
    ``account|<UTC date the paid period ends>`` -- every programme and
    period pools; ``day`` must come from payout_day(). Legacy scope:
    programme | period | Eastern date."""
    if GROUP_SCOPE == GROUP_SCOPE_LEGACY:
        return "%s|%s|%s" % (period.get("programId"), period.get("period"),
                             day)
    return "account|%s" % day


# ------------------------------------------------------------ market row
def market_row(slug: str, *, period: Optional[Mapping[str, Any]],
               book_md: Optional[Mapping[str, Any]],
               book_age_s: Optional[float], tick: Optional[float],
               qty: Optional[float], pair_cap: Optional[float],
               day: str = "", offset_ticks: int = 0, levels: int = 1,
               step_ticks: int = 1, uptime: Optional[float] = None,
               fills_per_contract_h: Optional[float] = None,
               adverse_usd: Optional[float] = None, cal: float = 1.0,
               trade_edge: Optional[float] = None,
               own_yes: Optional[List[tuple]] = None,
               own_no: Optional[List[tuple]] = None,
               scorer: Optional[Callable[..., Dict[str, Any]]] = None
               ) -> Dict[str, Any]:
    """One market's modelled figures BEFORE the payout floor (apply_floor
    adds the payable fields). {"slug", "status": "ok" | <why not ranked>,
    ...}. Never raises."""
    row: Dict[str, Any] = {"slug": slug, "status": "ok",
                           "trade_edge_usd_per_contract":
                               None if trade_edge is None
                               else round(float(trade_edge), 6),
                           "label": LABEL}
    try:
        return _market_row(row, period, book_md, book_age_s, tick, qty,
                           pair_cap, day, offset_ticks, levels, step_ticks,
                           uptime, fills_per_contract_h, adverse_usd, cal,
                           own_yes, own_no, scorer or SCORER)
    except Exception as exc:                              # noqa: BLE001
        row["status"] = "error:%s" % type(exc).__name__
        return row


def _market_row(row, period, book_md, book_age_s, tick, qty, pair_cap, day,
                offset_ticks, levels, step_ticks, uptime, fpch, adverse,
                cal, own_yes, own_no, scorer):
    if not period:
        row["status"] = "no_paying_programme"
        return row
    if book_md is None or book_age_s is None:
        row["status"] = "no_cached_book"
        return row
    if book_age_s > MAX_AGE_S or book_age_s < 0:
        row["status"] = "stale_book"
        return row
    if not tick or tick <= 0 or not qty or qty <= 0:
        row["status"] = "no_spec_or_clip"
        return row
    tch = touch(book_md)
    if tch is None:
        row["status"] = "no_two_sided_book"
        return row
    q = feasible_quote(tch[0], tch[1], tick, pair_cap, offset_ticks)
    if q is None:
        row["status"] = "no_room_for_a_bid"
        return row
    yes_px, no_px = q
    qty = float(qty)
    base = scorer(book_md, period, [(yes_px, qty)], [(no_px, qty)], tick,
                  own_yes, own_no)
    up_basis = "measured"
    if uptime is None:
        uptime, up_basis = UPTIME_ASSUMED, "ASSUMED"
    uptime = max(0.0, min(1.0, float(uptime)))
    fill_basis = "measured"
    if fpch is None:
        fpch, fill_basis = FILLS_PER_CONTRACT_H_ASSUMED, "ASSUMED"
    adv_basis = "measured"
    if adverse is None:
        adverse, adv_basis = ADVERSE_TICKS_ASSUMED * tick, "ASSUMED"
    cal = max(0.0, min(1.0, float(cal)))
    gross = max(0.0, float(base["usd_per_hour"]))
    model = gross * uptime * cal
    _ev = base.get("usd_per_hour_event_shared")
    model_ev = model if _ev is None else \
        max(0.0, float(_ev)) * uptime * cal
    period_h = float(period.get("period_s") or 0.0) / 3600.0
    hours = min(HORIZON_H, period_h) if period_h > 0 else HORIZON_H
    risk = float(fpch) * 2.0 * qty * float(adverse)
    capital = qty * (yes_px + no_px)
    # deeper levels on each side, one at a time (marginal, same snapshot)
    lv: Dict[str, list] = {"YES": [], "NO": []}
    for side in ("YES", "NO"):
        y_l, n_l = [(yes_px, qty)], [(no_px, qty)]
        prev = gross
        for k in range(1, max(1, int(levels))):
            px = (yes_px if side == "YES" else no_px) - \
                k * max(1, int(step_ticks)) * tick
            px = round(px, 10)
            if px <= 0:
                break
            (y_l if side == "YES" else n_l).append((px, qty))
            got = max(0.0, float(scorer(book_md, period, y_l, n_l, tick,
                                        own_yes, own_no)["usd_per_hour"]))
            lv[side].append({
                "k": k, "px": px,
                "reward_model_usd_h": round((got - prev) * uptime * cal, 6),
                "risk_usd_h": round(float(fpch) * (LEVEL_FILL_DECAY ** k)
                                    * qty * float(adverse), 6),
                "capital_usd": round(px * qty, 6)})
            prev = got
    row.update(
        programId=period.get("programId"), period=period.get("period"),
        group=group_key(row["slug"], period, day),
        pool_rate_usd_h=round(float(period.get("pool_rate_usd_s") or 0.0)
                              * 3600.0, 6),
        df=period.get("df"), target=period.get("targetSize"),
        yes_px=yes_px, no_px=no_px, qty=qty,
        share=round(float(base["share"]), 9),
        bid_share=round(float(base["bid_share"]), 9),
        ask_share=round(float(base["ask_share"]), 9),
        max_spread_ok=base.get("max_spread_ok"),
        reward_gross_usd_h=round(gross, 6),
        uptime=round(uptime, 4), uptime_basis=up_basis,
        calibration=round(cal, 4),
        reward_model_usd_h=round(model, 6),
        projected_usd=round(model * hours, 6), projection_h=round(hours, 4),
        reward_model_event_usd_h=round(model_ev, 6),
        projected_event_usd=round(model_ev * hours, 6),
        fills_per_contract_h=float(fpch), fills_basis=fill_basis,
        adverse_usd=round(float(adverse), 6), adverse_basis=adv_basis,
        risk_usd_h=round(risk, 6), capital_usd=round(capital, 6),
        capital_h=round(capital * hours, 6), tick=float(tick),
        levels=lv, book_age_s=round(float(book_age_s), 1))
    return row


def apply_floor(rows: Mapping[str, Dict[str, Any]],
                held: Optional[List[str]] = None,
                floor: Optional[float] = None,
                accrued: Optional[Mapping[str, float]] = None
                ) -> Dict[str, Dict[str, Any]]:
    """Payable reward under the $1 per-grouping floor. A HELD market's
    grouping total is the sum over every held market in it; a CANDIDATE is
    judged as if added alone to the held set (its grouping's held total
    plus its own projection). ``accrued``: {group: USD} already earned in
    that group by periods not among ``rows`` (e.g. markets whose period
    ended earlier the same UTC day); MODELLED, added to the group total
    and never to any row. Each group stands alone: a sub-$1 group is not
    carried into another day's (verified: no carry-over). Below the floor
    -> payable 0. Adds reward_payable_usd_h, floor_ok, group_projected_usd,
    reward_adj_usd_h, ev_per_capital_h to each "ok" row (in place; returns
    rows)."""
    floor = PAYOUT_FLOOR_USD if floor is None else float(floor)
    held = set(held or ())
    base: Dict[str, float] = {}
    for g, v in (accrued or {}).items():
        try:
            base[str(g)] = base.get(str(g), 0.0) + max(0.0, float(v))
        except (TypeError, ValueError):
            continue
    for s, r in rows.items():
        if s in held and r.get("status") == "ok":
            base[r["group"]] = base.get(r["group"], 0.0) + r["projected_usd"]
    for s, r in rows.items():
        if r.get("status") != "ok":
            continue
        tot = base.get(r["group"], 0.0) + (
            0.0 if s in held else r["projected_usd"])
        ok = tot + EPS >= floor
        pay = r["reward_model_usd_h"] if ok else 0.0
        adj = pay - r["risk_usd_h"]
        r.update(group_projected_usd=round(tot, 6), floor_ok=ok,
                 reward_payable_usd_h=round(pay, 6),
                 reward_adj_usd_h=round(adj, 6),
                 ev_per_capital_h=round(adj / r["capital_usd"], 6)
                 if r["capital_usd"] > 0 else 0.0)
    return dict(rows)


def promotable(r: Optional[Mapping[str, Any]]) -> bool:
    """A row the ranking may move forward: fresh, positive reward-adjusted
    EV per capital-hour, trading edge not known to be negative."""
    if not r or r.get("status") != "ok" or "ev_per_capital_h" not in r:
        return False
    if r.get("chase_ok") is False:
        # PMUS_REWARD_DAY_GUARD: the marginal payable value of the UTC day
        # does not cover the quote's ASSUMED inventory risk
        return False
    te = r.get("trade_edge_usd_per_contract")
    return r["ev_per_capital_h"] > 0 and (te is None or te >= 0)


def rank(scored: list, rows: Mapping[str, Mapping[str, Any]],
         slug_of: Callable[[Any], str] = lambda r: r[2]) -> list:
    """Promotable candidates first (best ev_per_capital_h first), then all
    the others in their existing order. Same members, never drops."""
    pro = [r for r in scored if promotable(rows.get(slug_of(r)))]
    pro.sort(key=lambda r: -rows[slug_of(r)]["ev_per_capital_h"])
    ids = {id(r) for r in pro}
    return pro + [r for r in scored if id(r) not in ids]


def level_count(row: Optional[Mapping[str, Any]], side: str, n: int) -> int:
    """Favoured-side ladder depth for this market, <= n (the existing
    depth). Unchanged (n) when the row is missing / stale / not a paying
    programme, or when the market's trading edge is known non-negative
    (the trading rule, not the reward, justifies its levels). Otherwise
    level 0 plus each consecutive deeper level whose marginal payable
    reward exceeds its marginal ASSUMED inventory risk."""
    n = max(1, int(n))
    if not row or row.get("status") != "ok" or "floor_ok" not in row:
        return n
    te = row.get("trade_edge_usd_per_contract")
    if te is not None and te >= 0:
        return n
    keep = 1
    fac = row.get("payable_factor")           # threshold-chase guard
    for lv in (row.get("levels") or {}).get(side) or ():
        if keep >= n:
            break
        if fac is not None:
            rw = lv["reward_model_usd_h"] * float(fac)
        else:
            rw = lv["reward_model_usd_h"] if row["floor_ok"] else 0.0
        if rw - lv["risk_usd_h"] > EPS:
            keep += 1
        else:
            break
    return min(n, keep)


def allocate(held: List[str], rows: Mapping[str, Mapping[str, Any]],
             committed: Mapping[str, D], per_market_cap: D,
             total_cap: D) -> Optional[Dict[str, D]]:
    """Per-market spend budgets that split the campaign's FREE spend
    (total_cap - everything already committed) greedily: best
    ev_per_capital_h first, each up to its own per-market cap; markets
    that are not promotable come after, in their given order. Each budget
    is min(per_market_cap, what the market already committed + its
    share of the free spend) -- never above per_market_cap -- and
    their headroom sums to at most the free spend -> never more exposure
    than the existing caps allow. None (= existing behaviour for every
    market) when any held market has no fresh row."""
    if not held:
        return {}
    if any((rows.get(s) or {}).get("status") != "ok" or
           "ev_per_capital_h" not in (rows.get(s) or {}) for s in held):
        return None
    cap, tot = D(str(per_market_cap)), D(str(total_cap))
    com = {s: max(D(0), D(str(committed.get(s) or 0))) for s in held}
    free = max(D(0), tot - sum(com.values(), D(0)))
    pro = sorted((s for s in held if promotable(rows[s])),
                 key=lambda s: -rows[s]["ev_per_capital_h"])
    order = pro + [s for s in held if s not in pro]
    out: Dict[str, D] = {}
    for s in order:
        room = max(D(0), cap - com[s])
        te = rows[s].get("trade_edge_usd_per_contract")
        if rows[s].get("chase_ok") is False and not (te is not None and
                                                     te >= 0):
            # threshold-chase guard: no NEW reward-motivated spend; what
            # is committed stays (reduce-only, never a forced exit)
            room = D(0)
        give = min(room, free)
        free -= give
        out[s] = min(cap, com[s] + give)
    return out


def compact(rows: Mapping[str, Mapping[str, Any]], order: List[str],
            n: int = 4) -> List[Dict[str, Any]]:
    """The fields the ranking log line carries for the first ``n``."""
    out = []
    for s in order[:n]:
        r = rows.get(s) or {}
        out.append({k: r.get(k) for k in (
            "slug", "status", "ev_per_capital_h", "reward_payable_usd_h",
            "reward_model_usd_h", "floor_ok", "group_projected_usd",
            "risk_usd_h", "capital_usd", "share", "uptime_basis",
            "trade_edge_usd_per_contract", "marginal_payable_usd",
            "risk_horizon_usd", "chase_ok") if k in r or k == "slug"})
        out[-1]["slug"] = s
    return out


# ===================================================== REDISTRIBUTE (dev)
# PMUS_REWARD_ADJ_REDISTRIBUTE=1, DEVELOPMENT ONLY, default OFF. Read only
# by the engine when PMUS_REWARD_ADJ_RANK / _ALLOC are also on. Three
# corrections of the reduce-only design (TT_REWARD_HISTORY_AND_ALLOCATOR_
# 20261202.md):
#
#  (a) pool_floor: the $1 floor is judged on the POOLED account x UTC-day
#      total. A candidate counts with what the day already accrued
#      (``accrued``), every held market of the day, and the best other
#      candidates of the same day that could fill the remaining free slots
#      (``slots`` - 1 of them). A held market keeps apply_floor's rule
#      (held markets only: nothing speculative raises a held market).
#  (b) joint(): reward-adjusted EV = payable reward - ASSUMED inventory
#      risk + the engine's trading edge per contract x expected filled
#      contracts per hour. A market with a positive trading edge and a
#      modest (even sub-floor) reward can be promoted. A trading edge KNOWN
#      NEGATIVE is never promoted or increased, whatever the reward
#      (rewards are additive economics, never permission for a bad trade).
#  (c) allocate_redistribute / level_count_joint: a CONFIDENT market
#      (haircut joint EV per capital-hour > REDIST_MIN_EV) may be given
#      MORE: ladder depth up to ``n_max`` (the configured ladder N, never
#      above) and budget up to the existing per-market cap (never above),
#      with the campaign's free spend taken from worse markets (joint EV
#      <= 0: no new spend; what is committed stays, never a forced exit).
#      The engine still applies every other limit unchanged on every order
#      ($1 residual, pair cap, campaign stop incl. resting, MAX_MARKETS,
#      open pace, clip, final gate).
# Any missing / stale input -> the existing behaviour for that market.

def pool_floor(rows: Mapping[str, Dict[str, Any]],
               held: Optional[List[str]] = None, slots: int = 1,
               floor: Optional[float] = None,
               accrued: Optional[Mapping[str, float]] = None
               ) -> Dict[str, Dict[str, Any]]:
    """apply_floor, then each CANDIDATE re-judged on the pooled day total:
    accrued + held + its own projection + the best ``slots`` - 1 other
    candidates' projections of the same group. Can only turn a candidate's
    floor_ok from False to True (never the reverse); held rows unchanged.
    Adds pooled_usd and pooled_with to candidates."""
    apply_floor(rows, held, floor, accrued)
    floor = PAYOUT_FLOOR_USD if floor is None else float(floor)
    held_s = set(held or ())
    k = max(0, int(slots)) - 1
    by_g: Dict[str, List[tuple]] = {}
    for s, r in rows.items():
        if s not in held_s and r.get("status") == "ok" and \
                "group_projected_usd" in r:
            by_g.setdefault(r["group"], []).append(
                (max(0.0, float(r.get("projected_usd") or 0.0)), s))
    for g, cs in by_g.items():
        cs.sort(key=lambda x: (-x[0], x[1]))
        for own, s in cs:
            r = rows[s]
            others = [c for c in cs if c[1] != s][:max(0, k)]
            tot = float(r["group_projected_usd"]) + sum(o for o, _ in others)
            r["pooled_usd"] = round(tot, 6)
            r["pooled_with"] = [o_s for _o, o_s in others]
            if r.get("floor_ok") or tot + EPS < floor:
                continue
            pay = r["reward_model_usd_h"]
            adj = pay - r["risk_usd_h"]
            r.update(floor_ok=True, floor_basis="pooled_utc_day",
                     reward_payable_usd_h=round(pay, 6),
                     reward_adj_usd_h=round(adj, 6),
                     ev_per_capital_h=round(adj / r["capital_usd"], 6)
                     if r["capital_usd"] > 0 else 0.0)
    return dict(rows)


def _trade_usd_h(r: Mapping[str, Any], extra: float = 0.0,
                 fill_frac: float = 1.0) -> float:
    te = r.get("trade_edge_usd_per_contract")
    if te is None:
        return 0.0
    return (float(te) + extra) * float(r.get("fills_per_contract_h") or 0.0) \
        * fill_frac * float(r.get("qty") or 0.0)


def joint(rows: Mapping[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Joint (trading + reward) EV on every priced "ok" row, in place:
    trade_usd_h (edge per contract x fills per resting contract-hour x the
    favoured-side clip; 0 when the edge is unknown), joint_usd_h =
    payable - risk + trade, joint_ev_per_capital_h, and the confidence
    figure joint_low_ev_per_capital_h (gains x REDIST_HAIRCUT - risk).
    Uses whatever payable apply_floor / pool_floor / the chase guard left.
    The reward and the trading edge stay reported separately."""
    for r in rows.values():
        if r.get("status") != "ok" or "reward_payable_usd_h" not in r:
            continue
        pay = max(0.0, float(r["reward_payable_usd_h"]))
        tr = _trade_usd_h(r)
        risk = float(r.get("risk_usd_h") or 0.0)
        cap = float(r.get("capital_usd") or 0.0)
        j = pay - risk + tr
        lo = REDIST_HAIRCUT * (pay + tr) - risk
        r.update(trade_usd_h=round(tr, 6), joint_usd_h=round(j, 6),
                 joint_ev_per_capital_h=round(j / cap, 6) if cap > 0
                 else 0.0,
                 joint_low_ev_per_capital_h=round(lo / cap, 6) if cap > 0
                 else 0.0, joint_label="MODELLED joint EV (reward payable "
                 "+ trading edge x ASSUMED fills - ASSUMED risk)")
    return dict(rows)


def _edge_known_negative(r: Mapping[str, Any]) -> bool:
    te = r.get("trade_edge_usd_per_contract")
    return te is not None and float(te) < 0


def promotable_joint(r: Optional[Mapping[str, Any]]) -> bool:
    """Fresh, joint EV per capital-hour > 0, trading edge not known
    negative; a chase-guard refusal blocks only a row whose trading edge
    is unknown (then the reward alone would be the motive)."""
    if not r or r.get("status") != "ok" or \
            "joint_ev_per_capital_h" not in r:
        return False
    if _edge_known_negative(r):
        return False
    if r.get("chase_ok") is False and \
            r.get("trade_edge_usd_per_contract") is None:
        return False
    return float(r["joint_ev_per_capital_h"]) > 0


def confident(r: Optional[Mapping[str, Any]]) -> bool:
    """Promotable AND the haircut joint EV per capital-hour clears
    REDIST_MIN_EV: the only rows allowed MORE depth / budget."""
    return promotable_joint(r) and \
        float(r.get("joint_low_ev_per_capital_h") or 0.0) > REDIST_MIN_EV


def worse(r: Optional[Mapping[str, Any]]) -> bool:
    """A priced row whose joint EV is <= 0 (or whose edge is known
    negative): no NEW spend under redistribution."""
    if not r or r.get("status") != "ok" or \
            "joint_ev_per_capital_h" not in r:
        return False
    return _edge_known_negative(r) or float(r["joint_ev_per_capital_h"]) <= 0


def rank_joint(scored: list, rows: Mapping[str, Mapping[str, Any]],
               slug_of: Callable[[Any], str] = lambda r: r[2]) -> list:
    """rank() on the joint EV: promotable_joint first (best
    joint_ev_per_capital_h first), every other candidate in its existing
    order. Same members, never drops."""
    pro = [r for r in scored if promotable_joint(rows.get(slug_of(r)))]
    pro.sort(key=lambda r: -float(
        rows[slug_of(r)]["joint_ev_per_capital_h"]))
    ids = {id(r) for r in pro}
    return pro + [r for r in scored if id(r) not in ids]


def level_count_joint(row: Optional[Mapping[str, Any]], side: str,
                      n_cur: int, n_max: int) -> int:
    """Favoured-side depth under redistribution, in [1, n_max] with
    n_max the configured ladder N (never above). ``n_cur`` is what the
    existing rules give (returned unchanged for a missing / stale /
    unpriced row, and for a row that is not confident: no increase without
    confidence). For a confident row: level 0 plus each consecutive deeper
    level whose haircut marginal joint value (reward at that level x the
    payable factor + the deeper level's trading edge x its ASSUMED fill
    rate) exceeds its marginal ASSUMED risk."""
    n_max = max(1, int(n_max))
    n_cur = max(1, min(n_max, int(n_cur)))
    if not confident(row):
        return n_cur
    fac = row.get("payable_factor")
    fac = float(fac) if fac is not None else (
        1.0 if row.get("floor_ok") else 0.0)
    tick = float(row.get("tick") or 0.0)
    keep = 1
    for lv in (row.get("levels") or {}).get(side) or ():
        if keep >= n_max:
            break
        k = int(lv.get("k") or keep)
        rw = float(lv["reward_model_usd_h"]) * fac
        tr = _trade_usd_h(row, extra=k * tick,
                          fill_frac=LEVEL_FILL_DECAY ** k)
        if REDIST_HAIRCUT * (rw + max(0.0, tr)) + min(0.0, tr) - \
                float(lv["risk_usd_h"]) > EPS:
            keep += 1
        else:
            break
    return max(1, min(n_max, keep))


def allocate_redistribute(held: List[str],
                          rows: Mapping[str, Mapping[str, Any]],
                          committed: Mapping[str, D], per_market_cap: D,
                          total_cap: D,
                          conf_fn: Optional[Callable[[Any], bool]] = None,
                          worse_fn: Optional[Callable[[Any], bool]] = None
                          ) -> Optional[Dict[str, D]]:
    """Split the campaign's FREE spend (total_cap - everything committed):
    confident markets first (best joint EV per capital-hour first), then
    the unproven ones in their given order, each up to its own per-market
    cap; WORSE markets (joint EV <= 0 or edge known negative) get no new
    spend (budget = what they already committed, capped). Each budget is
    min(per_market_cap, committed + its share) -- never above the cap --
    and the headroom sums to at most the free spend. None (= existing
    behaviour) when any held market has no priced row. ``conf_fn`` /
    ``worse_fn`` replace confident() / worse() (PMUS_EDGE_ACCUM passes the
    edge-joint predicates; None = unchanged)."""
    conf_fn = conf_fn or confident
    worse_fn = worse_fn or worse
    if not held:
        return {}
    if any((rows.get(s) or {}).get("status") != "ok" or
           "joint_ev_per_capital_h" not in (rows.get(s) or {})
           for s in held):
        return None
    cap, tot = D(str(per_market_cap)), D(str(total_cap))
    if cap < 0:
        cap = D(0)
    com = {s: max(D(0), D(str(committed.get(s) or 0))) for s in held}
    free = max(D(0), tot - sum(com.values(), D(0)))
    conf = sorted((s for s in held if conf_fn(rows[s])),
                  key=lambda s: -float(rows[s]["joint_ev_per_capital_h"]))
    bad = [s for s in held if s not in conf and worse_fn(rows[s])]
    mid = [s for s in held if s not in conf and s not in bad]
    out: Dict[str, D] = {}
    for s in conf + mid + bad:
        room = max(D(0), cap - com[s])
        if s in bad:
            room = D(0)
        give = min(room, free)
        free -= give
        out[s] = min(cap, com[s] + give)
    return out


# ===================================================================
# TOTAL NET EV: TRADING-LED and REWARD-LED modes (dev, both default OFF;
# PMUS_EDGE_ACCUM = trading-led, PMUS_REWARD_LED = reward-led, in
# src/pmus_sports_two_sided.py; modifiers of PMUS_REWARD_ADJ_RANK / _ALLOC
# / _REDISTRIBUTE). Owner objective (2 Dec): positive RISK-ADJUSTED TOTAL
# net EV including CONSERVATIVELY estimated rewards. Per market / side:
#
#   trade_ev_usd_h   = (edge - adverse) x fills per resting contract-hour
#                      x size    (fills / adverse ASSUMED unless measured;
#                      edge from a fresh external fair, or the listing hint)
#   reward_cons_usd_h= the CONSERVATIVE modelled rate (raw estimator x the
#                      campaign calibration, applied ONCE: pmus_reward_
#                      campaign.cons_rate) x P(UTC day >= $1) (verified
#                      account x UTC-day grouping, day_dist) x reward_q
#                      (a conservative-quantile haircut). Credited rebates
#                      are never assumed here.
#
#   TRADING-LED  edge known, trade_ev > 0; total = trade_ev + reward_cons
#                (rewards add on top)                       -> total > 0
#   REWARD-LED   (liquidity provision) only when ALL hold:
#                  confidence: the edge comes from a FRESH EXTERNAL fair;
#                  reliability: row fresh and priced, calibration known,
#                    P(day >= $1) known and >= reward_led_min_p_clear;
#                  small trading cost: max(0, adverse - edge) per contract
#                    <= reward_led_max_loss_pc;
#                  offset = reward_offset_frac x reward_cons (only a
#                    fraction of a conservative reward may offset a loss);
#                total = trade_ev + offset                  -> total > 0
#   anything else -> rejected with the reason (edge_reject).
# Every cap, the $1 residual, the pair cap and every gate are unchanged.
# ===================================================================
def edge_joint_row(r: Dict[str, Any], edge: Optional[Mapping[str, Any]],
                   params: Mapping[str, Any],
                   reward: Optional[Mapping[str, Any]] = None,
                   modes: Any = ("trading",)) -> Dict[str, Any]:
    """Annotate one priced row in place (and return it). ``edge``:
    {"side", "edge" (USD / contract), "basis" ("external_fresh" |
    "listing_hint" | ...), "source", "age_s", "band"} or None (unknown).
    ``reward``: {"cons_usd_h", "p_clear"} from the caller (None: no
    reliable reward). ``params``: pmus_directional_alloc.EDGE_DEFAULTS
    keys. The row's MEASURED fill rate wins over the ASSUMED one."""
    if r.get("status") != "ok" or "reward_payable_usd_h" not in r:
        return r
    P = {k: float(params[k]) for k in (
        "fills_per_contract_h", "adverse_usd", "reward_q",
        "reward_offset_frac", "reward_led_max_loss_pc",
        "reward_led_min_p_clear")}
    qty = float(r.get("qty") or 0.0)
    fb = r.get("fills_basis")
    fp = float(r.get("fills_per_contract_h") or 0.0) if fb == "measured" \
        else P["fills_per_contract_h"]
    adv = P["adverse_usd"]
    cap = float(r.get("capital_usd") or 0.0)
    pc = None if not reward or reward.get("p_clear") is None \
        else max(0.0, min(1.0, float(reward["p_clear"])))
    rc = 0.0 if not reward or pc is None else \
        max(0.0, float(reward.get("cons_usd_h") or 0.0)) * pc * \
        max(0.0, min(1.0, P["reward_q"]))
    out: Dict[str, Any] = {
        "edge_side": None, "edge_usd": None, "edge_basis": None,
        "edge_fills_per_contract_h": round(fp, 6),
        "edge_fills_basis": "measured" if fb == "measured" else "ASSUMED",
        "edge_adverse_usd": round(adv, 6), "edge_adverse_basis": "ASSUMED",
        "trade_ev_usd_h": None, "reward_cons_usd_h": round(rc, 6),
        "reward_p_clear": pc, "reward_counted_usd_h": 0.0,
        "edge_total_usd_h": None, "edge_joint_ev_per_capital_h": None,
        "edge_mode": None, "edge_reject": None,
        "edge_joint_label": "MODELLED total net EV: trading edge x ASSUMED "
                            "fills x size - ASSUMED adverse selection + "
                            "conservative reward (cal once x P(day>=$1) "
                            "x quantile); not realized"}
    e = None
    if edge is not None and edge.get("edge") is not None:
        try:
            e = float(edge["edge"])
        except (TypeError, ValueError):
            e = None
    if e is None:
        out["edge_reject"] = "edge_unknown"
        r.update(out)
        return r
    tr = (e - adv) * fp * qty
    out.update(edge_side=edge.get("side"), edge_usd=round(e, 6),
               edge_basis=edge.get("basis"), edge_source=edge.get("source"),
               edge_age_s=edge.get("age_s"), edge_band=edge.get("band"),
               trade_ev_usd_h=round(tr, 6))
    modes = set(modes or ())
    mode, why, total, counted = None, None, None, 0.0
    if "trading" in modes and tr > EPS:
        total, counted = tr + rc, rc
        mode = "trading_led" if total > EPS else None
        why = None if mode else "total_ev_nonpositive"
    else:
        why = "trading_ev_nonpositive" if "trading" in modes else \
            "trading_led_off"
    if mode is None and "reward" in modes:
        loss_pc = max(0.0, adv - e)
        off = P["reward_offset_frac"] * rc
        if edge.get("basis") != "external_fresh":
            why = "reward_led:fair_not_fresh_external"
        elif not reward or pc is None or r.get("calibration") is None:
            why = "reward_led:reward_unreliable"
        elif pc < P["reward_led_min_p_clear"]:
            why = "reward_led:p_clear_below_min"
        elif loss_pc > P["reward_led_max_loss_pc"] + 1e-12:
            why = "reward_led:trading_loss_too_large"
        elif tr + off <= EPS:
            why = "reward_led:total_ev_nonpositive"
        else:
            mode, why, total, counted = "reward_led", None, tr + off, off
    if total is None:
        total = tr + (rc if tr > EPS else 0.0)
    out.update(edge_mode=mode, edge_reject=why,
               reward_counted_usd_h=round(counted if mode else 0.0, 6),
               edge_total_usd_h=round(total, 6),
               edge_joint_ev_per_capital_h=round(total / cap, 6)
               if cap > 0 else 0.0)
    r.update(out)
    return r


def edge_joint(rows: Mapping[str, Dict[str, Any]],
               edges: Mapping[str, Optional[Mapping[str, Any]]],
               params: Mapping[str, Any],
               rewards: Optional[Mapping[str, Mapping[str, Any]]] = None,
               modes: Any = ("trading",)) -> Dict[str, Dict[str, Any]]:
    """edge_joint_row on every row (edges[slug], else the row's listing
    hint trade_edge_usd_per_contract labelled basis "listing_hint", else
    unknown)."""
    for s, r in rows.items():
        e = edges.get(s)
        if e is None and r.get("trade_edge_usd_per_contract") is not None:
            e = {"side": None, "edge": r["trade_edge_usd_per_contract"],
                 "basis": "listing_hint"}
        edge_joint_row(r, e, params, (rewards or {}).get(s), modes)
    return dict(rows)


def promotable_edge(r: Optional[Mapping[str, Any]]) -> bool:
    """Admitted by one of the enabled modes with total net EV > 0."""
    if not r or r.get("status") != "ok" or r.get("edge_mode") is None:
        return False
    return float(r.get("edge_total_usd_h") or 0.0) > EPS


def confident_edge(r: Optional[Mapping[str, Any]]) -> bool:
    """The only rows that may get MORE depth / budget: promotable_edge and
    the existing confidence test."""
    return promotable_edge(r) and confident(r)


def worse_edge(r: Optional[Mapping[str, Any]]) -> bool:
    """No NEW spend: a priced row no enabled mode admits."""
    return bool(r) and r.get("status") == "ok" and \
        "edge_reject" in r and r.get("edge_mode") is None


def rank_edge(scored: list, rows: Mapping[str, Mapping[str, Any]],
              slug_of: Callable[[Any], str] = lambda r: r[2]) -> list:
    """promotable_edge rows first (best total EV per capital-hour first);
    every other candidate keeps its existing order. Same members, never
    drops."""
    pro = [r for r in scored if promotable_edge(rows.get(slug_of(r)))]
    pro.sort(key=lambda r: -float(
        rows[slug_of(r)]["edge_joint_ev_per_capital_h"]))
    ids = {id(r) for r in pro}
    return pro + [r for r in scored if id(r) not in ids]
