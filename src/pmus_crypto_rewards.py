"""Daily-crypto liquidity-reward controller: decisions, limits, accounting.

A lane of its own inside the sports engine (src/pmus_sports_two_sided.py).
The engine keeps every side effect -- placement, exact-id cancel, fills, the
durable book, the watchdog registry, shutdown -- and calls this module for a
crypto market INSTEAD of the RN1 / two-sided sports decisions. This module is
PURE: no network, no credentials, no clock of its own.

DEFAULT OFF AND DISARMED. Three independent keys, all required to place:
  PMUS_CRYPTO_REWARDS=1          controller on (alone: SHADOW -- it selects,
                                 prices, models and logs; it places nothing)
  PMUS_CRYPTO_ARM=YES            owner arms the pilot
  PMUS_CRYPTO_PILOT_APPROVAL     owner approval document (JSON) naming the
                                 exact release SHA, window and limits; every
                                 field must equal the running configuration
The sports lane's own lock, halt and account gates still apply on top.

MARKETS. ETH, SOL and XRP daily up/down only (slug table below). BTC is not
in the table and cannot be configured in.

VENUE RULES (docs.polymarket.us/incentives/liquidity, re-read 2026-11-22;
live programme crypto_alt_updown_1d_20261110: pool $150/day shared by the
three markets, discountFactor 0.3, targetSize 2000, maxSpread 0.05, period
daily_event):
  * score = DF ** ticks_from_best * size, per order, per side, every second;
  * per side the venue walks from the best price outward until cumulative
    RAW size reaches Target Size. Orders inside the walk score, orders
    beyond it score ZERO -- so "one tick behind" earns nothing whenever the
    best level alone already holds Target Size;
  * there is NO minimum qualifying order size (Target Size is a test of the
    whole side, not of one order);
  * Max Spread: each side's size-adjusted price (the price at which its walk
    reaches Target Size) must be within Max Spread of the midpoint OF THOSE
    TWO PRICES, else nobody is paid that second and the second is forfeited;
    a side that never reaches Target Size forfeits the second too;
  * each side is normalised to 1.0 per paying second (two equal halves);
  * rewards under $1.00 are not paid; calculated within 5 business days of
    the period's end and credited within 2 more.
`assess` applies exactly this. (src/pmus_sports_rewards.py measures Max
Spread from the touch mid with an average price -- the older reading; it is
left untouched for sports.)

LABELS. Three figures that are never added together unless stated:
  MODELLED   our share of the displayed book x the published pool. Not money.
  VENUE      reward rows the venue lists for a crypto market; only a row in a
             paid status is money (`credited`), the rest is `pending`.
  REALIZED   venue-reconciled cash result of the crypto markets (pairs paid
             at pairing, settled residual legs, fees charged), plus CREDITED
             rewards.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from decimal import ROUND_DOWN, Decimal as D
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

ONE, ZERO = D(1), D(0)
EPS = 1e-9

#: the only markets this lane may trade; a slug must start with one of these
ASSET_PREFIX = {"eth": "cpceth-eth-updown-1d-",
                "sol": "cpcsol-sol-updown-1d-",
                "xrp": "cpcxrp-xrp-updown-1d-"}
STAGE_OPEN, STAGE_COMPLETE = "crypto_open", "crypto_complete"
STAGES = (STAGE_OPEN, STAGE_COMPLETE)
LANE = "crypto"
#: owner 2026-11-22: $300 is the MAXIMUM crypto allocation. A constant, not a
#: setting -- configuration can lower the total, never raise it past this.
HARD_TOTAL_USD = D("300")
HARD_MARKET_DAYS = 3


def _d(name: str, default: str) -> D:
    try:
        v = D(str(os.getenv(name, default)).strip())
        return v if v.is_finite() else D(default)
    except Exception:                                    # noqa: BLE001
        return D(default)


def _f(name: str, default: str) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


def _i(name: str, default: str) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return int(default)


ON_ENV, ARM_ENV = "PMUS_CRYPTO_REWARDS", "PMUS_CRYPTO_ARM"
APPROVAL_ENV = "PMUS_CRYPTO_PILOT_APPROVAL"
COMBINED_CAP_ENV = "PMUS_COMBINED_MAX_EXPOSURE_USD"
SHA_ENV = "RAILWAY_GIT_COMMIT_SHA"

ON = os.getenv(ON_ENV, "0").strip() == "1"
ASSETS = tuple(a for a in (x.strip().lower() for x in os.getenv(
    "PMUS_CRYPTO_ASSETS", "eth,sol,xrp").split(",")) if a in ASSET_PREFIX)
QTY = _d("PMUS_CRYPTO_QTY", "100")                 # contracts per side
MIN_QTY = _d("PMUS_CRYPTO_MIN_QTY", "25")          # smaller is not worth risk
DEPTH_TICKS = _i("PMUS_CRYPTO_DEPTH_TICKS", "1")   # behind the best price
#: join the best price when one tick behind is outside the scoring walk.
#: OFF: at the best price the modelled share is ~3x and so is the pick-off.
ALLOW_TOUCH = os.getenv("PMUS_CRYPTO_ALLOW_TOUCH", "0").strip() == "1"
#: quote only when BOTH sides are reward-eligible (simultaneous YES/NO)
REQUIRE_BOTH = os.getenv("PMUS_CRYPTO_REQUIRE_BOTH", "1").strip() != "0"
PER_MARKET_USD = _d("PMUS_CRYPTO_PER_MARKET_USD", "100")
TOTAL_USD = min(_d("PMUS_CRYPTO_TOTAL_USD", "300"), HARD_TOTAL_USD)
MAX_UNPAIRED_USD = _d("PMUS_CRYPTO_MAX_UNPAIRED_USD", "150")
MAX_OPEN_ORDERS = _i("PMUS_CRYPTO_MAX_OPEN_ORDERS", "6")
MAX_MARKETS = _i("PMUS_CRYPTO_MAX_MARKETS", "3")
LOSS_STOP_USD = _d("PMUS_CRYPTO_LOSS_STOP_USD", "30")
#: opening pair (both bids + maker fees) must cost no more than this
PAIR_CAP = _d("PMUS_CRYPTO_PAIR_CAP", "0.99")
#: a completion never locks a pair above this (1.00 = never a locked loss)
COMPLETE_MAX_PAIR = _d("PMUS_CRYPTO_COMPLETE_MAX_PAIR", "1.00")
PX_MIN = _d("PMUS_CRYPTO_PX_MIN", "0.05")
PX_MAX = _d("PMUS_CRYPTO_PX_MAX", "0.95")
#: maker fee per contract = rate * p * (1 - p). Order previews show 0 bps
#: (2026-11-21); what the venue actually charged is measured, not assumed.
MAKER_FEE_RATE = _d("PMUS_CRYPTO_MAKER_FEE_RATE", "0")
CUTOFF_S = _f("PMUS_CRYPTO_CUTOFF_S", "7200")      # no new quotes this late
BOOK_S = _f("PMUS_CRYPTO_BOOK_S", "10")            # depth re-read interval
#: the feed thread re-reads the crypto event list and programmes this often
DISCOVER_S = _f("PMUS_CRYPTO_DISCOVER_S", "300")
#: a market whose open/tick spec is older than this is not quoted
SPEC_MAX_AGE_S = _f("PMUS_CRYPTO_SPEC_MAX_AGE_S", "300")
BOOK_MAX_AGE_S = _f("PMUS_CRYPTO_BOOK_MAX_AGE_S", "30")
MARKET_DAYS = min(_i("PMUS_CRYPTO_MARKET_DAYS", "3"), HARD_MARKET_DAYS)
#: the venue-reconciled result must be this fresh or new quotes stop
METER_MAX_AGE_S = _f("PMUS_CRYPTO_METER_MAX_AGE_S", str(2 * 3600 + 600))
#: paired YES+NO inventory keeps counting as deployed capital until the
#: market settles. 0 only once the venue is confirmed to net pairs to cash.
COUNT_PAIRED = os.getenv("PMUS_CRYPTO_COUNT_PAIRED", "1").strip() != "0"
#: HARD LOSS BUDGET (owner 2026-11-22: "losses that can exceed the proposed
#: $30 stop" is an unresolved risk). ON (default): quotes are SIZED so that
#: the worst settlement of everything the lane holds or could be left
#: holding -- every unpaired leg lost in full, plus the dearest leg each
#: market's resting quotes could strand -- together with losses already
#: closed, cannot exceed LOSS_STOP_USD. The budget is split evenly over
#: MAX_MARKETS. The stop then is a bound, not only a trigger (maker fees,
#: previewed at 0, are outside it). OFF: sizes follow QTY and a held leg can
#: lose more than the stop; the approval must say so explicitly.
HARD_LOSS_BUDGET = os.getenv("PMUS_CRYPTO_HARD_LOSS_BUDGET",
                             "1").strip() != "0"
# ---- REWARD ECONOMICS (owner 2026-11-28/29). Every opening of this lane is
# reward-dependent: it has no trading edge of its own, so it may rest only
# where a CONSERVATIVE reward scenario, net of expected fill loss, is
# positive -- and never on an unverified pool.
#: The gate itself is not a setting: with unknown allocation or period the
#: lane's openings fail closed. (Tests of the lane's other limits switch it
#: off in their fixture; nothing in configuration can.)
ECON_GATE = True
#: verified LOWER BOUND of each market's fraction of the programme's stated
#: pool, as JSON {"eth": "0.2", ...}, from venue evidence. Unset ->
#: unverified. An equal split or a whole pool is never assumed.
ALLOCATION_ENV = "PMUS_CRYPTO_POOL_ALLOCATION"
#: over what the venue tests its $1.00 payout minimum: "program_period"
#: (the markets of one programme add up over its period) or "market".
#: Unset or anything else -> unverified.
PAYOUT_SCOPE_ENV = "PMUS_CRYPTO_PAYOUT_SCOPE"
PAYOUT_SCOPES = ("program_period", "market")
#: until MIN_OBS_S of this period has been observed, the fraction of the
#: remaining period expected to qualify is this prior. 0 = no quote before
#: the lane has watched the period (observe first, then quote).
QUALIFY_PRIOR = _d("PMUS_CRYPTO_QUALIFY_PRIOR", "0")
MIN_OBS_S = _f("PMUS_CRYPTO_MIN_OBS_S", "1800")
#: expected fill loss, upper bounds: chance per day that a resting pair is
#: hit on one side, and the fraction of that leg's cost then lost. Once
#: MARKOUT_MIN_FILLS fills have a 300 s markout, a WORSE measured loss
#: replaces the assumption (never a better one).
FILL_PROB_DAY_UPPER = _d("PMUS_CRYPTO_FILL_PROB_DAY_UPPER", "1")
FILL_LOSS_FRAC_UPPER = _d("PMUS_CRYPTO_FILL_LOSS_FRAC_UPPER", "0.10")
MARKOUT_MIN_FILLS = 5
#: "concentrate": only the CONCENTRATE_K best eligible markets by net return
#: per dollar-hour may open, each sized from the whole remaining loss
#: budget. "equal": every eligible market, the budget split evenly.
ALLOC_MODE = (os.getenv("PMUS_CRYPTO_ALLOC_MODE", "concentrate").strip()
              .lower())
CONCENTRATE_K = max(1, _i("PMUS_CRYPTO_CONCENTRATE_K", "1"))
#: a challenger replaces a market already quoted only if its net return per
#: dollar-hour is this many times better (no flapping between markets)
SWITCH_GAIN = _d("PMUS_CRYPTO_SWITCH_GAIN", "1.25")
#: after any fill in a market, no NEW opening there for this long: a fill
#: is itself evidence the price is moving
FILL_COOLDOWN_S = _f("PMUS_CRYPTO_FILL_COOLDOWN_S", "900")
OPP_MAX_AGE_S = 120.0
# ---- PAYOUT PROBE (owner 2026-11-29). The economics gate refuses every
# opening on an unverified pool -- and the only way to verify the pool is to
# rest a quote and read the venue's reward row. A probe is that one case,
# and nothing else: a schedule of Eastern days and the markets to quote on
# each, with a HARD cap on everything it may ever fill. It waives ONLY the
# pool-scope / payout-floor test, for the scheduled markets on their day.
# Every other gate (clip, final gate, touch gate, pair cap, shared loss
# room, loss budget, daily halt, lock, latch, account state, feed
# freshness, arming) binds as always. It is OFF unless PMUS_CRYPTO_PROBE is
# set, readable, inside the constants below AND repeated exactly in the
# signed approval document.
PROBE_ENV = "PMUS_CRYPTO_PROBE"
#: constants, not settings: the most a probe may ever be configured for
HARD_PROBE_CUM_FILL_USD = D("10")
HARD_PROBE_DAYS = 3
MARKOUT_S = (60, 300, 1800)
PAYOUT_FLOOR_USD = D("1.00")


def cfg() -> Dict[str, Any]:
    return {"assets": list(ASSETS), "qty": str(QTY), "min_qty": str(MIN_QTY),
            "depth_ticks": DEPTH_TICKS, "allow_touch": ALLOW_TOUCH,
            "require_both": REQUIRE_BOTH,
            "per_market_usd": str(PER_MARKET_USD),
            "total_usd": str(TOTAL_USD), "hard_total_usd": str(HARD_TOTAL_USD),
            "max_unpaired_usd": str(MAX_UNPAIRED_USD),
            "max_open_orders": MAX_OPEN_ORDERS, "max_markets": MAX_MARKETS,
            "loss_stop_usd": str(LOSS_STOP_USD),
            "hard_loss_budget": HARD_LOSS_BUDGET,
            "pair_cap": str(PAIR_CAP),
            "complete_max_pair": str(COMPLETE_MAX_PAIR),
            "px_min": str(PX_MIN), "px_max": str(PX_MAX),
            "maker_fee_rate": str(MAKER_FEE_RATE), "cutoff_s": CUTOFF_S,
            "market_days": MARKET_DAYS, "count_paired": COUNT_PAIRED,
            "economics": {"gate": ECON_GATE, "scope": pool_scope(),
                          "qualify_prior": str(QUALIFY_PRIOR),
                          "min_obs_s": MIN_OBS_S,
                          "fill_prob_day_upper": str(FILL_PROB_DAY_UPPER),
                          "fill_loss_frac_upper": str(FILL_LOSS_FRAC_UPPER),
                          "alloc_mode": ALLOC_MODE,
                          "concentrate_k": CONCENTRATE_K,
                          "switch_gain": str(SWITCH_GAIN),
                          "fill_cooldown_s": FILL_COOLDOWN_S},
            "probe": probe(),
            "taker": "none: this lane has no taker path"}


# ------------------------------------------------------------- pool scope

def pool_scope(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """{"verified": bool, "why", "allocation": {asset: str}, "payout_scope"}.
    Verified only when BOTH the allocation lower bounds and the payout
    scope are configured and readable. Each fraction is that market's
    verified share of the programme's stated pool and must lie in (0, 1];
    a missing asset has none. The fractions are NOT required to sum to at
    most 1: whether the stated pool is one amount shared by the programme's
    markets or an amount per market is exactly what is unknown, and a
    venue that pays each market the full stated pool has every fraction at
    1. The values are evidence the owner signs, never a default."""
    env = os.environ if env is None else env

    def no(why: str) -> Dict[str, Any]:
        return {"verified": False, "why": why, "allocation": {},
                "payout_scope": None}
    raw = str(env.get(ALLOCATION_ENV, "") or "").strip()
    scope = str(env.get(PAYOUT_SCOPE_ENV, "") or "").strip().lower()
    if not raw:
        return no("allocation_unset")
    try:
        d = json.loads(raw)
        if not isinstance(d, Mapping) or not d:
            return no("allocation_unreadable")
        alloc = {}
        for k, v in d.items():
            a = str(k).strip().lower()
            x = D(str(v))
            if isinstance(v, bool) or a not in ASSET_PREFIX or \
                    not x.is_finite() or not ZERO < x <= ONE:
                return no("allocation_unreadable")
            alloc[a] = x
    except Exception:                                    # noqa: BLE001
        return no("allocation_unreadable")
    if scope not in PAYOUT_SCOPES:
        return no("payout_scope_unset")
    return {"verified": True, "why": None,
            "allocation": {a: str(x) for a, x in sorted(alloc.items())},
            "payout_scope": scope}


def probe(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """The configured payout probe: {"on": bool, "why", "id", "since",
    "days": {ET day: [assets]}, "max_cum_fill_usd"}. Anything missing,
    unreadable or outside the hard constants is NOT a probe (and the
    economics gate then applies in full).

    PMUS_CRYPTO_PROBE = {"id": "...", "since": "<ISO time the probe's fill
    count starts>", "days": {"2026-11-30": ["sol"], ...},
    "max_cum_fill_usd": "4.40"}

    max_cum_fill_usd is the hard cumulative exposure: the dollars of ALL
    crypto OPENING fills since `since` -- every re-quote after a fill
    included -- plus everything resting opening bids could still fill may
    never exceed it. An opening leg cannot lose more than it cost and a
    completion cannot add loss, so the probe's total loss before fees is
    bounded by it however often it replenishes."""
    env = os.environ if env is None else env
    raw = str(env.get(PROBE_ENV, "") or "").strip()
    if not raw:
        return {"on": False, "why": "probe_unset"}

    def no(why: str) -> Dict[str, Any]:
        return {"on": False, "why": why}
    try:
        d = json.loads(raw)
        if not isinstance(d, Mapping):
            return no("probe_unreadable")
        pid = str(d.get("id") or "").strip()
        since = _ts(d.get("since"))
        cap = D(str(d.get("max_cum_fill_usd")))
        days_in = d.get("days")
        if not pid or since is None or isinstance(
                d.get("max_cum_fill_usd"), bool) or not cap.is_finite() \
                or not isinstance(days_in, Mapping) or not days_in:
            return no("probe_unreadable")
        if not ZERO < cap <= HARD_PROBE_CUM_FILL_USD:
            return no("probe_cap_out_of_range")
        if len(days_in) > HARD_PROBE_DAYS:
            return no("probe_too_many_days")
        days: Dict[str, List[str]] = {}
        for day, assets in days_in.items():
            dt.date.fromisoformat(str(day))
            if not isinstance(assets, list) or not assets:
                return no("probe_unreadable")
            al = [str(a).lower() for a in assets]
            if any(a not in ASSETS for a in al) or len(set(al)) != len(al):
                return no("probe_asset_not_allowed")
            days[str(day)] = sorted(al)
    except Exception:                                    # noqa: BLE001
        return no("probe_unreadable")
    return {"on": True, "why": None, "id": pid, "since": since,
            "days": dict(sorted(days.items())),
            "max_cum_fill_usd": str(cap)}


def probe_filled_usd(markets: Mapping[str, Mapping[str, Any]],
                     since: float) -> D:
    """Dollars of every crypto OPENING fill on orders placed at or after
    `since` -- first quotes and every replenished quote alike. Completions
    are not counted: one only turns a held leg into a pair that pays $1
    for at most COMPLETE_MAX_PAIR, so it cannot add loss."""
    out = ZERO
    for mk in lane_markets(markets).values():
        for o in (mk.get("orders") or {}).values():
            if o.get("stage") == STAGE_OPEN and \
                    float(o.get("placed_at") or 0) >= since:
                out += D(str(o.get("filled") or "0")) * D(str(o["px"]))
    return out


def probe_resting_usd(markets: Mapping[str, Mapping[str, Any]]) -> D:
    """Dollars every resting crypto OPENING bid could still fill, BOTH
    sides of every market (both can fill)."""
    return sum((max(ZERO, D(str(o["qty"])) - D(str(o.get("filled") or "0")))
                * D(str(o["px"]))
                for mk in lane_markets(markets).values()
                for o in (mk.get("orders") or {}).values()
                if o.get("open") and o.get("stage") == STAGE_OPEN), ZERO)


def probe_block(p: Mapping[str, Any], markets: Mapping[str, Mapping[str, Any]],
                slug: str, et_day: str, new_usd: Any = 0) -> Optional[str]:
    """Why the probe does not allow a NEW opening in `slug` now, or None.
    Scheduled market, scheduled day, and the hard cumulative cap:
    opening dollars filled since the probe began + every resting opening
    bid + `new_usd` (what is about to be ADDED) must fit inside it."""
    today = (p.get("days") or {}).get(et_day)
    if today is None:
        return "probe_day_not_scheduled"
    if asset_of(slug) not in today:
        return "probe_market_not_scheduled"
    try:
        new = D(str(new_usd or 0))
        if not new.is_finite() or new < ZERO:
            return "probe_unreadable"
        if probe_filled_usd(markets, float(p["since"])) + \
                probe_resting_usd(markets) + new > \
                D(str(p["max_cum_fill_usd"])):
            return "probe_cum_exposure"
    except Exception:                                    # noqa: BLE001
        return "probe_unreadable"
    return None


def reward_period(program: Optional[Mapping[str, Any]], et_day: str,
                  left_s: float) -> Optional[Dict[str, Any]]:
    """The reward period a programme row is in now, or None when it is not
    one this lane understands (then nothing reward-dependent opens).
    daily_event / daily: the venue's day, midnight to midnight Eastern --
    NOT the market's own window. Key = programId|period|ET day, so the
    markets of one programme, and a market and its next-day successor, fall
    in the same or the right period without being counted twice."""
    if not program or program.get("period") not in ("daily_event", "daily"):
        return None
    pid = str(program.get("programId") or "")
    if not pid or not et_day or not 0 < float(left_s) <= 86400:
        return None
    return {"key": "%s|%s|%s" % (pid, program.get("period"), et_day),
            "period_s": 86400.0, "remaining_s": float(left_s)}


def observe(pstate: Dict[str, Any], slug: str, now: float, eligible: bool,
            share: float, max_gap_s: float = 120.0) -> None:
    """Add the interval since the last look to one market's record for
    this period: time watched, time the rule could quote both sides and be
    paid, and the share it would have had. A gap over max_gap_s (restart,
    stalled feed) is NOT counted as watched."""
    m = pstate.setdefault("markets", {}).setdefault(
        slug, {"obs_s": 0.0, "elig_s": 0.0, "share_s": 0.0,
               "rest_share_s": 0.0, "t": None, "elig": False, "share": 0.0})
    last = m.get("t")
    if last is not None:
        gap = now - float(last)
        if 0 < gap <= max_gap_s:
            m["obs_s"] += gap
            if m.get("elig"):                # state held over the interval
                m["elig_s"] += gap
                m["share_s"] += float(m.get("share") or 0.0) * gap
    m.update(t=now, elig=bool(eligible), share=float(share or 0.0))


def measured_loss_frac(markets: Mapping[str, Mapping[str, Any]]
                       ) -> Optional[D]:
    """Fraction of a filled leg's cost lost at the 300 s markout, over the
    lane's own fills, once there are MARKOUT_MIN_FILLS of them. None before
    that. Negative markouts only raise it: a gain is not counted as zero
    loss going forward, it is simply not a loss."""
    n = 0
    loss = paid = ZERO
    for mk in lane_markets(markets).values():
        for f in mk.get("crypto_fills") or ():
            mo = (f.get("mo") or {}).get("300")
            if mo is None:
                continue
            n += 1
            q = D(str(f["qty"]))
            paid += D(str(f["px"])) * q
            loss += max(ZERO, -D(str(mo))) * q
    if n < MARKOUT_MIN_FILLS or paid <= 0:
        return None
    return loss / paid


def opportunity(*, program: Optional[Mapping[str, Any]], asset: Optional[str],
                period: Optional[Mapping[str, Any]],
                hist: Optional[Mapping[str, Any]], share_now: Any,
                legs_usd: Iterable[Any], accrued_market_usd: Any = 0,
                accrued_period_usd: Any = 0,
                loss_frac: Optional[D] = None,
                scope: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """One market's CONSERVATIVE reward economics for opening the given
    quote (legs_usd = notional of each resting leg). Fails closed on an
    unverified pool, an unknown period, or anything unreadable.

      share        the lower of the share now and the period's time average
      qualifying   observed fraction of the period in which the rule could
                   quote and be paid (QUALIFY_PRIOR before MIN_OBS_S)
      cost         fill-probability upper bound x loss-fraction upper bound
                   x the dearest leg (the leg a one-sided fill leaves)
      reward       src/pmus_crypto_reward_economics.evaluate: verified
                   allocation, no accrued reward re-counted, $1.00 floor
                   over the configured payout scope
      net_per_dollar_hour   net / (resting notional x hours remaining)
    """
    from src import pmus_crypto_reward_economics as RE
    sc = pool_scope() if scope is None else scope
    out: Dict[str, Any] = {"eligible": False, "net_per_dollar_hour": None,
                           "label": "modelled_not_paid"}
    if not sc.get("verified"):
        return dict(out, reason="reward_scope_unverified:%s" % sc.get("why"))
    if period is None:
        return dict(out, reason="reward_period_unknown")
    alloc = (sc.get("allocation") or {}).get(asset or "")
    if alloc is None:
        return dict(out, reason="reward_scope_unverified:no_allocation_for_"
                    + str(asset))
    try:
        legs = [D(str(x)) for x in legs_usd]
        if not legs or any(x <= 0 for x in legs):
            return dict(out, reason="no_quote")
        h = hist or {}
        obs, elig = float(h.get("obs_s") or 0), float(h.get("elig_s") or 0)
        snap = D(str(share_now or 0))
        if obs >= MIN_OBS_S and obs > 0:
            qual = D(str(elig / obs))
            avg_share = D(str(float(h.get("share_s") or 0) / elig)) \
                if elig > 0 else ZERO
            share = min(snap, avg_share)
            basis = "observed"
        else:
            qual, share, basis = QUALIFY_PRIOR, snap, "prior"
        qual = max(ZERO, min(ONE, qual))
        share = max(ZERO, min(ONE, share))
        lf = FILL_LOSS_FRAC_UPPER if loss_frac is None \
            else max(FILL_LOSS_FRAC_UPPER, D(str(loss_frac)))
        rem = D(str(period["remaining_s"]))
        prob = min(ONE, FILL_PROB_DAY_UPPER * rem / D(86400))
        cost = prob * min(ONE, lf) * max(legs)
        pool = D(str(program.get("pool")))
        mine = D(str(accrued_market_usd or 0))
        floor_acc = D(str(accrued_period_usd or 0)) \
            if sc.get("payout_scope") == "program_period" else mine
        ev = RE.evaluate(
            pool=pool, period_seconds=period["period_s"],
            remaining_seconds=rem, share_lower=share,
            qualifying_fraction_lower=qual, allocation_lower=alloc,
            accrued_lower=min(mine, pool * D(str(alloc))),
            incremental_cost_upper=cost, scope_verified=True,
            floor_accrued_lower=max(min(floor_acc, pool),
                                    min(mine, pool * D(str(alloc)))))
    except Exception as exc:                             # noqa: BLE001
        return dict(out, reason="economics_unreadable:" + type(exc).__name__)
    capital = sum(legs, ZERO)
    hours = rem / D(3600)
    net = ev.get("net_lower")
    out.update(
        eligible=bool(ev.get("eligible")),
        reason=ev.get("reason"), basis=basis,
        share_lower=str(share), qualifying_lower=str(qual),
        allocation_lower=str(alloc), payout_scope=sc.get("payout_scope"),
        reward_lower_usd=str(ev.get("incremental_reward")),
        cost_upper_usd=str(cost), net_lower_usd=None if net is None
        else str(net), capital_usd=str(capital),
        remaining_h=str(hours.quantize(D("0.01"))),
        net_per_dollar_hour=None if net is None or capital <= 0 or hours <= 0
        else str(net / (capital * hours)))
    return out


def choose(opps: Mapping[str, Mapping[str, Any]],
           holders: Iterable[str] = ()) -> List[str]:
    """Which markets may open, best first. Only eligible opportunities are
    ranked, by net return per dollar-hour. "equal": all of them.
    "concentrate": the CONCENTRATE_K best -- a market already quoted keeps
    its place unless a challenger is SWITCH_GAIN times better."""
    def val(s: str) -> D:
        return D(str(opps[s].get("net_per_dollar_hour") or 0))
    ok = [s for s, o in opps.items() if o.get("eligible") and
          o.get("net_per_dollar_hour") is not None and val(s) > 0]
    ranked = sorted(ok, key=lambda s: (-val(s), s))
    if ALLOC_MODE != "concentrate":
        return ranked
    chosen = [s for s in ranked if s in set(holders)][:CONCENTRATE_K]
    for s in ranked:
        if s in chosen:
            continue
        if len(chosen) < CONCENTRATE_K:
            chosen.append(s)
            continue
        weakest = min(chosen, key=val)
        if val(s) >= val(weakest) * SWITCH_GAIN:
            chosen[chosen.index(weakest)] = s
    return sorted(chosen, key=lambda s: (-val(s), s))


# ------------------------------------------------------------- identity

def is_crypto(slug: str) -> bool:
    """Any crypto up/down market, BTC included: none of them may ever be
    handled by the sports / RN1 decisions."""
    s = str(slug)
    return s.startswith("cpc") and "-updown-" in s


def asset_of(slug: str) -> Optional[str]:
    """The pilot asset a slug belongs to, or None (BTC, 5m/15m, anything
    else): only these may be quoted."""
    s = str(slug)
    for a in ASSETS:
        if s.startswith(ASSET_PREFIX[a]):
            return a
    return None


def tradable(slug: str) -> bool:
    return asset_of(slug) is not None


def is_crypto_market(slug: str, mk: Optional[Mapping[str, Any]] = None) -> bool:
    return is_crypto(slug) or bool(mk and mk.get("lane") == LANE)


def day_key(slug: str) -> str:
    """The market day a slug belongs to (its date token), for the pilot's
    market-day count: ...-updown-1d-2026-11-21-2200z -> 2026-11-21-2200z."""
    s = str(slug)
    return s.split("-updown-1d-", 1)[1] if "-updown-1d-" in s else s


def _ts(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        t = dt.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.timestamp()


def seconds_left(end: Any, now: float) -> Optional[float]:
    e = _ts(end)
    return None if e is None else e - now


def late(end: Any, now: float) -> Optional[str]:
    """Why no NEW quote may open this close to the market's end, or None.
    An unknown end time is late (fail closed)."""
    left = seconds_left(end, now)
    if left is None:
        return "crypto_end_unknown"
    return "crypto_last_%ds" % int(CUTOFF_S) if left <= CUTOFF_S else None


def pick_targets(targets: Iterable[Mapping[str, Any]], now: float
                 ) -> List[Mapping[str, Any]]:
    """One market per pilot asset: the one ending soonest that is not yet
    inside the cutoff (two daily markets of an asset overlap for hours)."""
    best: Dict[str, Tuple[float, Mapping[str, Any]]] = {}
    for tg in targets:
        a = asset_of(str(tg.get("slug") or ""))
        if a is None:
            continue
        left = seconds_left(tg.get("end"), now)
        if left is None or left <= CUTOFF_S:
            continue
        if a not in best or left < best[a][0]:
            best[a] = (left, tg)
    return [best[a][1] for a in ASSETS if a in best]


# ------------------------------------------------------------- venue scoring

def _num(v: Any) -> Optional[float]:
    if isinstance(v, Mapping):
        v = v.get("value") if v.get("value") is not None else v.get("px")
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def book_levels(book_md: Optional[Mapping[str, Any]], tick: float
                ) -> Tuple[Dict[int, float], Dict[int, float]]:
    """({bid price in ticks: size}, {ask price in ticks: size}) from the
    public book (`offers` is the ask side)."""
    md = book_md or {}

    def side(rows: Any) -> Dict[int, float]:
        out: Dict[int, float] = {}
        for r in rows or ():
            if not isinstance(r, Mapping):
                continue
            px = _num(r.get("px") if "px" in r else r.get("price"))
            q = _num(r.get("qty") if "qty" in r else r.get("size"))
            if px is None or q is None or q <= 0 or not 0.0 < px < 1.0:
                continue
            k = int(round(px / tick))
            out[k] = out.get(k, 0.0) + q
        return out
    return side(md.get("bids")), side(md.get("offers") if "offers" in md
                                      else md.get("asks"))


def _own_ticks(orders: Iterable[Tuple[str, Any, Any]], tick: float
               ) -> Tuple[Dict[int, float], Dict[int, float]]:
    """Our orders as YES-book levels: a YES bid at p is a bid at p; a NO bid
    at n is an offer at 1 - n."""
    bid: Dict[int, float] = {}
    ask: Dict[int, float] = {}
    for side, px, qty in orders:
        q = float(qty)
        if q <= 0:
            continue
        if str(side).upper() == "YES":
            k = int(round(float(px) / tick))
            bid[k] = bid.get(k, 0.0) + q
        else:
            k = int(round((1.0 - float(px)) / tick))
            ask[k] = ask.get(k, 0.0) + q
    return bid, ask


def walk(levels: Mapping[int, float], ours: Mapping[int, float],
         target: float, df: float, is_bid: bool) -> Dict[str, Any]:
    """One side under the venue rule. `levels` INCLUDES our size; `ours` is
    the part of each level that is our order."""
    keys = sorted((k for k, q in levels.items() if q > EPS), reverse=is_bid)
    out = {"qualifies": False, "best": keys[0] if keys else None,
           "adj": None, "total": 0.0, "ours": 0.0, "share": 0.0,
           "inside": False, "ticks_from_best": None, "raw": 0.0}
    if not keys:
        return out
    best = keys[0]
    cum = total = mine = 0.0
    for k in keys:
        t = abs(k - best)
        q = levels[k]
        total += (df ** t) * q
        cum += q
        out["adj"] = k
        o = min(q, ours.get(k, 0.0))
        if o > 0:
            mine += (df ** t) * o
            out["inside"] = True
            if out["ticks_from_best"] is None:
                out["ticks_from_best"] = t
        if cum >= target - EPS:
            break
    out.update(qualifies=cum >= target - EPS, total=total, ours=mine,
               raw=cum)
    if out["qualifies"] and total > 0:
        out["share"] = mine / total
    return out


def assess(book_md: Optional[Mapping[str, Any]], program: Mapping[str, Any],
           tick: Any, quotes: Iterable[Tuple[str, Any, Any]] = (),
           resting: Iterable[Tuple[str, Any, Any]] = ()) -> Dict[str, Any]:
    """MODELLED reward position of `quotes` [(side, px, qty)] against the
    public book. `resting` is our size ALREADY in that book: it is removed
    first, so our orders are counted exactly once.

    pays       this second qualifies under Target Size and Max Spread
    share      our fraction of the market's pool for a paying second
               (0.5 x bid-side share + 0.5 x ask-side share)
    usd_day    share x pool / markets sharing the pool -- a SCENARIO: the
               split of a shared pool between its markets is not published.
    """
    t = float(tick)
    df = float(program.get("df") if program.get("df") is not None
               else program.get("discountFactor"))
    target = float(program.get("targetSize") if program.get("targetSize")
                   is not None else program.get("target"))
    ms = program.get("maxSpread")
    ms = None if ms in (None, "", 0) else float(ms)
    bids, asks = book_levels(book_md, t)
    rb, ra = _own_ticks(resting, t)
    for lv, own in ((bids, rb), (asks, ra)):
        for k, q in own.items():
            if k in lv:
                lv[k] = max(0.0, lv[k] - q)
    ex_bid = max((k for k, q in bids.items() if q > EPS), default=None)
    ex_ask = min((k for k, q in asks.items() if q > EPS), default=None)
    qb, qa = _own_ticks(quotes, t)
    for lv, own in ((bids, qb), (asks, qa)):
        for k, q in own.items():
            lv[k] = lv.get(k, 0.0) + q
    b = walk(bids, qb, target, df, True)
    a = walk(asks, qa, target, df, False)
    if ms is None:
        pays_b, pays_a = b["qualifies"], a["qualifies"]
        why = None
    else:
        both = b["qualifies"] and a["qualifies"]
        ok = both and (a["adj"] - b["adj"]) * t <= 2 * ms + EPS
        pays_b = pays_a = bool(ok)
        why = None if ok else ("target_size_not_met" if not both
                               else "max_spread")
    sb = b["share"] if pays_b else 0.0
    sa = a["share"] if pays_a else 0.0
    share = 0.5 * (sb + sa)
    pool = float(program.get("pool") or program.get("rewardPool") or 0.0)
    period_s = float(program.get("period_s") or 86400.0)
    m = max(1, int(program.get("M_program") or 1))
    rate = pool / period_s / m * share
    return {
        "pays": bool(pays_b or pays_a), "why_not": why,
        "share": share, "bid_share": sb, "ask_share": sa,
        "yes_inside": bool(b["inside"] and pays_b),
        "no_inside": bool(a["inside"] and pays_a),
        "yes_ticks_from_best": b["ticks_from_best"],
        "no_ticks_from_best": a["ticks_from_best"],
        "bid_adj_px": None if b["adj"] is None else round(b["adj"] * t, 6),
        "ask_adj_px": None if a["adj"] is None else round(a["adj"] * t, 6),
        "bid_raw": b["raw"], "ask_raw": a["raw"],
        "best_bid_ex_own": None if ex_bid is None else ex_bid * t,
        "best_ask_ex_own": None if ex_ask is None else ex_ask * t,
        "rate_usd_s": rate, "usd_day": rate * 86400.0,
        "markets_sharing_pool": m,
        "label": "MODELLED share of the displayed book; not earned, not "
                 "credited; pool split between markets is an even-split "
                 "SCENARIO"}


# ------------------------------------------------------------- quoting

def _floor(x: D, tick: D) -> D:
    return (x / tick).to_integral_value(rounding=ROUND_DOWN) * tick


def fee(px: D, rate: D) -> D:
    return rate * px * (ONE - px)


def avg(cost: Any, qty: Any) -> D:
    q = D(str(qty or 0))
    return D(str(cost or 0)) / q if q > 0 else ZERO


def market_capital(mk: Mapping[str, Any], count_paired: Optional[bool] = None
                   ) -> Dict[str, D]:
    """Dollars one unsettled crypto market has deployed: filled cost (paired
    inventory included unless count_paired is off) and resting bids."""
    cp = COUNT_PAIRED if count_paired is None else count_paired
    y, n = D(str(mk["pos"]["YES"])), D(str(mk["pos"]["NO"]))
    cy, cn = D(str(mk["cost"]["YES"])), D(str(mk["cost"]["NO"]))
    if y > n:
        unpaired = cy * (y - n) / y
    elif n > y:
        unpaired = cn * (n - y) / n
    else:
        unpaired = ZERO
    resting = ZERO
    orders = 0
    for o in (mk.get("orders") or {}).values():
        if o.get("open"):
            orders += 1
            resting += max(ZERO, D(str(o["qty"])) -
                           D(str(o.get("filled") or "0"))) * D(str(o["px"]))
    filled = (cy + cn) if cp else unpaired
    return {"filled": filled, "unpaired": unpaired, "resting": resting,
            "capital": filled + resting, "open_orders": D(orders),
            "unpaired_qty": abs(y - n)}


def lane_markets(markets: Mapping[str, Mapping[str, Any]]
                 ) -> Dict[str, Mapping[str, Any]]:
    return {s: mk for s, mk in markets.items() if is_crypto_market(s, mk)}


def exposure(markets: Mapping[str, Mapping[str, Any]],
             exclude: Optional[str] = None) -> Dict[str, Any]:
    """Crypto lane totals over every crypto market that has not settled.
    A closed market still counts until its settlement price is recorded."""
    tot = {"capital": ZERO, "unpaired": ZERO, "resting": ZERO,
           "open_orders": ZERO, "filled": ZERO}
    live_unpaired = ZERO
    per: Dict[str, Any] = {}
    for s, mk in lane_markets(markets).items():
        if s == exclude or mk.get("settle_px") is not None:
            continue
        c = market_capital(mk)
        if c["capital"] == 0 and c["open_orders"] == 0:
            continue
        per[s] = {k: str(v) for k, v in c.items()}
        for k in tot:
            tot[k] += c[k]
        if not mk.get("done"):
            live_unpaired += c["unpaired"]
    # unpaired_open: legs in markets still trading. A closed market's leg
    # is already counted lost in full by closed_pnl / unpaired_cap.
    return {**tot, "unpaired_open": live_unpaired, "by_market": per}


def _at_risk(ex: Mapping[str, Any]) -> D:
    """Unpaired dollars that count against the unpaired / loss budget."""
    return ex["unpaired_open"] if HARD_LOSS_BUDGET else ex["unpaired"]


def quotes(*, book_md: Optional[Mapping[str, Any]],
           program: Optional[Mapping[str, Any]], tick: Any,
           pos: Mapping[str, Any], cost: Mapping[str, Any],
           resting: Iterable[Tuple[str, Any, Any]] = (),
           min_qty: Any = "0.01", capital_used: Any = 0,
           max_leg_usd: Any = None,
           c: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Resting maker bids for one crypto market:
    {"YES": {...}|None, "NO": {...}|None, "why_YES", "why_NO", "model"}.

    Flat or paired -> OPEN both sides DEPTH_TICKS behind the best price that
    is not our own, QTY each, only where the order would actually score
    under the venue rule (inside the Target Size walk, second pays).
    One side heavier -> the lighter side is the COMPLETION (never above a
    COMPLETE_MAX_PAIR pair); the heavier side gets NO new order until the
    market is paired or settled. Never a sell, never a taker."""
    k = dict(c or {})
    qty0 = D(str(k.get("qty", QTY)))
    qmin = D(str(k.get("min_qty", MIN_QTY)))
    depth = int(k.get("depth_ticks", DEPTH_TICKS))
    touch_ok = bool(k.get("allow_touch", ALLOW_TOUCH))
    both = bool(k.get("require_both", REQUIRE_BOTH))
    pcap = D(str(k.get("pair_cap", PAIR_CAP)))
    ccap = D(str(k.get("complete_max_pair", COMPLETE_MAX_PAIR)))
    pmin, pmax = D(str(k.get("px_min", PX_MIN))), D(str(k.get("px_max", PX_MAX)))
    mcap = D(str(k.get("per_market_usd", PER_MARKET_USD)))
    frate = D(str(k.get("maker_fee_rate", MAKER_FEE_RATE)))
    t = D(str(tick))
    resting = list(resting)
    out: Dict[str, Any] = {"YES": None, "NO": None, "model": None}
    if not program:
        out["why"] = "no_paying_program"
    base = assess(book_md, program or {"df": 1, "targetSize": 0},
                  tick, (), resting)
    bb, ba = base["best_bid_ex_own"], base["best_ask_ex_own"]
    if bb is None or ba is None or not 0 < bb < ba < 1:
        out["why"] = "no_two_sided_book"
        return out
    yb = _floor(D(str(round(bb, 6))) + t / 2, t)
    ya = _floor(D(str(round(ba, 6))) + t / 2, t)
    out["best"] = {"bid": str(yb), "ask": str(ya)}
    p = {s: D(str(pos.get(s) or 0)) for s in ("YES", "NO")}
    cs = {s: D(str(cost.get(s) or 0)) for s in ("YES", "NO")}
    touch = {"YES": yb, "NO": ONE - ya}
    opp = {"YES": ya, "NO": ONE - yb}        # price at which a bid would cross
    if p["YES"] != p["NO"]:
        heavy = "YES" if p["YES"] > p["NO"] else "NO"
        light = "NO" if heavy == "YES" else "YES"
        out["why_" + heavy] = "await_pair"
        a_h = cs[heavy] / p[heavy]
        px = _floor(touch[light] - depth * t, t)
        ceiling = _floor(ccap - a_h, t)
        while ceiling > ZERO and ceiling + fee(ceiling, frate) + a_h > ccap:
            ceiling -= t
        px = min(px, ceiling)
        need = p[heavy] - p[light]
        if px < t:
            out["why_" + light] = "no_breakeven_price"
        elif px >= opp[light]:
            out["why_" + light] = "would_cross"
        else:
            out[light] = {"px": px, "qty": max(need, D(str(min_qty))),
                          "role": "complete"}
        return out
    if "why" in out:
        return out
    # flat / paired: both sides, sized to the market's remaining capital
    want: Dict[str, Any] = {}
    for d in ([depth, 0] if (touch_ok and depth > 0) else [depth]):
        want = {s: _floor(touch[s] - d * t, t) for s in ("YES", "NO")}
        m = assess(book_md, program, tick,
                   [(s, want[s], qty0) for s in ("YES", "NO")], resting)
        inside = {"YES": m["yes_inside"], "NO": m["no_inside"]}
        if all(inside.values()) or d == 0 or not touch_ok:
            break
    for s in ("YES", "NO"):
        px = want[s]
        if px < pmin or px > pmax:
            out["why_" + s] = "price_band"
        elif px >= opp[s]:
            out["why_" + s] = "would_cross"
        elif not m["pays"]:
            out["why_" + s] = "second_not_paying:" + str(m["why_not"])
        elif not inside[s]:
            out["why_" + s] = "outside_scoring_walk"
        else:
            out[s] = {"px": px, "qty": qty0, "role": "open"}
    live = [s for s in ("YES", "NO") if out[s]]
    if both and len(live) == 1:
        out[live[0]] = None
        out["why_" + live[0]] = "other_side_not_eligible"
        live = []
    if len(live) == 2:
        pair = sum((out[s]["px"] + fee(out[s]["px"], frate) for s in live),
                   ZERO)
        if pair > pcap:
            for s in live:
                out[s] = None
                out["why_" + s] = "pair_cap"
            live = []
    if live:
        per_contract = sum((out[s]["px"] for s in live), ZERO)
        room = mcap - D(str(capital_used or 0))
        q = min(qty0, _floor(room / per_contract, D("1"))) \
            if per_contract > 0 else ZERO
        short = "per_market_cap"
        if max_leg_usd is not None:
            # hard loss budget: the dearest leg, filled alone and lost in
            # full, must fit what is left of the budget for this market
            dear = max(out[s]["px"] for s in live)
            ql = _floor(max(ZERO, D(str(max_leg_usd))) / dear, D("1"))
            if ql < q:
                q, short = ql, "loss_budget"
        if q < max(qmin, D(str(min_qty))):
            for s in live:
                out[s] = None
                out["why_" + s] = short
        else:
            for s in live:
                out[s]["qty"] = q
    out["model"] = m
    return out


def fit_caps(markets: Mapping[str, Mapping[str, Any]], slug: str,
             want: Dict[str, Any], why: Dict[str, Any],
             room: Optional[D] = None) -> None:
    """Drop this market's OPENING targets unless the whole lane, with them
    resting, stays inside the crypto total, the unpaired bound and the
    outstanding-order bound. Completions are never dropped: they shrink
    what is unpaired."""
    opens = [s for s in ("YES", "NO")
             if want.get(s) and want[s]["role"] == "open"]
    if not opens:
        return
    other = exposure(markets, exclude=slug)
    mk = markets.get(slug) or {"pos": {"YES": "0", "NO": "0"},
                               "cost": {"YES": "0", "NO": "0"}}
    held = market_capital({**mk, "orders": {}})
    new_rest = sum((want[s]["px"] * want[s]["qty"]
                    for s in ("YES", "NO") if want.get(s)), ZERO)
    n_orders = sum(1 for s in ("YES", "NO") if want.get(s))
    worst_leg = max((want[s]["px"] * want[s]["qty"] for s in opens),
                    default=ZERO)
    other_worst = sum((_worst_new_leg(markets[s_])
                       for s_ in other["by_market"]), ZERO)
    over = None
    if other["capital"] + held["filled"] + new_rest > TOTAL_USD:
        over = "crypto_total_cap"
    elif _at_risk(other) + other_worst + held["unpaired"] + worst_leg \
            > unpaired_cap(markets, room):
        over = "crypto_loss_budget" if (HARD_LOSS_BUDGET or
                                        room is not None) \
            else "crypto_unpaired_cap"
    elif other["open_orders"] + n_orders > MAX_OPEN_ORDERS:
        over = "crypto_open_order_cap"
    if over:
        for s in opens:
            want[s] = None
            why[s] = over


def closed_pnl(markets: Mapping[str, Mapping[str, Any]]) -> D:
    """Book result of crypto markets that have closed (settled at the
    venue's price; closed but unread = unpaired leg at zero)."""
    per = book_pnl({s: mk for s, mk in lane_markets(markets).items()
                    if mk.get("done") or mk.get("settle_px") is not None})
    return per["usd"]


def unpaired_cap(markets: Mapping[str, Mapping[str, Any]],
                 room: Optional[D] = None) -> D:
    """Most the lane may have unpaired or strandable at once. With the hard
    loss budget: what is left of LOSS_STOP_USD after losses already closed
    (gains do not enlarge it). `room` is the ACCOUNT's remaining loss room
    left for this lane after the sports campaign's stop is reserved; when
    given it caps the figure whatever the lane's own budget says, so a
    crypto stop is never assumed to fit beside the sports stop."""
    cap = MAX_UNPAIRED_USD if not HARD_LOSS_BUDGET else max(ZERO, min(
        MAX_UNPAIRED_USD, LOSS_STOP_USD + min(ZERO, closed_pnl(markets))))
    if room is not None:
        cap = max(ZERO, min(cap, D(str(room))))
    return cap


def leg_budget(markets: Mapping[str, Mapping[str, Any]], slug: str,
               room: Optional[D] = None) -> Optional[D]:
    """Dollars the dearest opening leg of `slug` may cost, or None when the
    hard loss budget is off: an even share of the lane's budget, never more
    than what the other markets leave."""
    if not HARD_LOSS_BUDGET and room is None:
        return None
    cap = unpaired_cap(markets, room)
    other = exposure(markets, exclude=slug)
    used = _at_risk(other) + sum((_worst_new_leg(markets[s_])
                                  for s_ in other["by_market"]), ZERO)
    if (ECON_GATE and ALLOC_MODE == "concentrate") or not HARD_LOSS_BUDGET:
        # the chosen market is sized from everything the others leave
        return max(ZERO, cap - used)
    return max(ZERO, min(cap / D(max(1, MAX_MARKETS)), cap - used))


def budget_ok(markets: Mapping[str, Mapping[str, Any]], slug: str,
              new_leg_usd: D, room: Optional[D] = None) -> bool:
    """Would one more opening leg of `new_leg_usd` in `slug` keep the lane's
    worst case (held unpaired + the dearest strandable leg per market)
    inside the cap? The placement choke point's own check."""
    other = exposure(markets, exclude=slug)
    used = _at_risk(other) + sum((_worst_new_leg(markets[s_])
                                  for s_ in other["by_market"]), ZERO)
    mk = markets.get(slug)
    held = market_capital(mk)["unpaired"] if mk else ZERO
    mine = max(D(str(new_leg_usd)), _worst_new_leg(mk) if mk else ZERO)
    return used + held + mine <= unpaired_cap(markets, room)


def _worst_new_leg(mk: Mapping[str, Any]) -> D:
    """The dearest lone leg a market's resting OPENING bids could create."""
    return max((max(ZERO, D(str(o["qty"])) - D(str(o.get("filled") or "0")))
                * D(str(o["px"])) for o in (mk.get("orders") or {}).values()
                if o.get("open") and o.get("stage") == STAGE_OPEN),
               default=ZERO)


# ------------------------------------------------------------- arming

APPROVAL_FIELDS = ("qty", "per_market_usd", "total_usd", "loss_stop_usd",
                   "market_days", "depth_ticks", "max_markets")


def approval_template(sha: str = "<release sha>") -> Dict[str, Any]:
    """What the owner signs. Values are the RUNNING configuration."""
    return {"approved_by": "", "release_sha": sha, "not_before": "",
            "not_after": "", "assets": list(ASSETS), "qty": str(QTY),
            "per_market_usd": str(PER_MARKET_USD),
            "total_usd": str(TOTAL_USD),
            "loss_stop_usd": str(LOSS_STOP_USD),
            "market_days": MARKET_DAYS, "depth_ticks": DEPTH_TICKS,
            "max_markets": MAX_MARKETS,
            "hard_loss_budget": HARD_LOSS_BUDGET,
            "alloc_mode": ALLOC_MODE,
            "pool_allocation": pool_scope().get("allocation") or {},
            "payout_scope": pool_scope().get("payout_scope"),
            "probe": _probe_doc(),
            "combined_max_exposure_usd": "", "taker": False}


def _probe_doc(env: Optional[Mapping[str, str]] = None
               ) -> Optional[Dict[str, Any]]:
    """The probe as the approval document must repeat it, or None."""
    p = probe(env)
    if not p.get("on"):
        return None
    return {"id": p["id"], "since": p["since"], "days": p["days"],
            "max_cum_fill_usd": p["max_cum_fill_usd"]}


def combined_cap(env: Optional[Mapping[str, str]] = None) -> Optional[D]:
    """The explicit sports + crypto exposure ceiling, or None when unset or
    unreadable (crypto then refuses; sports is as it was)."""
    env = os.environ if env is None else env
    raw = str(env.get(COMBINED_CAP_ENV, "") or "").strip()
    if not raw:
        return None
    try:
        v = D(raw)
    except Exception:                                    # noqa: BLE001
        return None
    return v if v.is_finite() and v > 0 else None


def arm_state(now: float, env: Optional[Mapping[str, str]] = None
              ) -> Dict[str, Any]:
    """{"armed": bool, "why": reason when not}. Fails closed on anything
    missing, unparseable or different from the running configuration."""
    env = os.environ if env is None else env

    def no(why: str) -> Dict[str, Any]:
        return {"armed": False, "why": why}
    if not ON:
        return no("crypto_off")
    if str(env.get(ARM_ENV, "") or "").strip() != "YES":
        return no("not_armed")
    raw = str(env.get(APPROVAL_ENV, "") or "").strip()
    if not raw:
        return no("no_approval")
    try:
        a = json.loads(raw)
    except ValueError:
        return no("approval_unreadable")
    if not isinstance(a, Mapping):
        return no("approval_unreadable")
    if not str(a.get("approved_by") or "").strip():
        return no("approval_unsigned")
    sha = str(env.get(SHA_ENV, "") or "").strip().lower()
    want_sha = str(a.get("release_sha") or "").strip().lower()
    if len(want_sha) < 9 or not sha or not sha.startswith(want_sha):
        return no("approval_release_mismatch")
    if a.get("taker") is not False:
        return no("approval_taker_must_be_false")
    lo, hi = _ts(a.get("not_before")), _ts(a.get("not_after"))
    if lo is None or hi is None or hi <= lo:
        return no("approval_window_unreadable")
    if hi - lo > (HARD_MARKET_DAYS + 1) * 86400:
        return no("approval_window_too_long")
    if now < lo:
        return no("approval_not_started")
    if now >= hi:
        return no("approval_expired")
    if sorted(str(x).lower() for x in (a.get("assets") or [])) != \
            sorted(ASSETS):
        return no("approval_mismatch:assets")
    running = approval_template()
    for f in APPROVAL_FIELDS:
        try:
            if D(str(a.get(f))) != D(str(running[f])):
                return no("approval_mismatch:" + f)
        except Exception:                                # noqa: BLE001
            return no("approval_mismatch:" + f)
    if a.get("hard_loss_budget") is not HARD_LOSS_BUDGET:
        return no("approval_mismatch:hard_loss_budget")
    sc = pool_scope(env)
    if str(a.get("alloc_mode") or "") != ALLOC_MODE:
        return no("approval_mismatch:alloc_mode")
    try:
        mine = {str(k).lower(): D(str(v)) for k, v in
                (a.get("pool_allocation") or {}).items()}
        cfg_ = {k: D(str(v)) for k, v in
                (sc.get("allocation") or {}).items()}
    except Exception:                                    # noqa: BLE001
        return no("approval_mismatch:pool_allocation")
    if mine != cfg_:
        return no("approval_mismatch:pool_allocation")
    if (a.get("payout_scope") or None) != (sc.get("payout_scope") or None):
        return no("approval_mismatch:payout_scope")
    raw_probe = str(env.get(PROBE_ENV, "") or "").strip()
    cfg_probe = _probe_doc(env)
    if raw_probe and cfg_probe is None:
        return no("probe_invalid:" + str(probe(env).get("why")))
    try:
        ap = a.get("probe")
        if ap is not None:
            ap = {"id": str(ap.get("id")), "since": _ts(ap.get("since")),
                  "days": {str(k): sorted(str(x).lower() for x in v)
                           for k, v in sorted((ap.get("days") or {}).items())},
                  "max_cum_fill_usd": str(D(str(ap.get("max_cum_fill_usd"))))}
        if cfg_probe is not None:
            cfg_probe = dict(cfg_probe, max_cum_fill_usd=str(
                D(cfg_probe["max_cum_fill_usd"])))
    except Exception:                                    # noqa: BLE001
        return no("approval_mismatch:probe")
    if ap != cfg_probe:
        return no("approval_mismatch:probe")
    cap = combined_cap(env)
    try:
        if cap is None or D(str(a.get("combined_max_exposure_usd"))) != cap:
            return no("approval_mismatch:combined_max_exposure_usd")
    except Exception:                                    # noqa: BLE001
        return no("approval_mismatch:combined_max_exposure_usd")
    return {"armed": True, "why": None, "approved_by": a.get("approved_by"),
            "release_sha": want_sha, "not_after": a.get("not_after")}


# ------------------------------------------------------------- loss

def book_pnl(markets: Mapping[str, Mapping[str, Any]]) -> Dict[str, Any]:
    """The lane's result from the bot's own book, every loop (the venue-
    reconciled meter runs hourly). Per crypto market that this lane traded:
      settled   YES x px + NO x (1 - px) - cost
      open      matched pairs at $1, the unpaired leg at its side's bid
                (the engine's mark) - cost
      closed, settlement price not yet read: the unpaired leg at ZERO.
    ESTIMATE; it never rounds a loss down."""
    total = ZERO
    per: Dict[str, str] = {}
    for s, mk in lane_markets(markets).items():
        y, n = D(str(mk["pos"]["YES"])), D(str(mk["pos"]["NO"]))
        if y == 0 and n == 0:
            continue
        paid = D(str(mk["cost"]["YES"])) + D(str(mk["cost"]["NO"]))
        px = mk.get("settle_px")
        if px is not None:
            v = y * D(str(px)) + n * (ONE - D(str(px))) - paid
        elif mk.get("done") or mk.get("mark") is None:
            v = min(y, n) - paid
        else:
            v = D(str(mk["mark"]))
        per[s] = str(v)
        total += v
    return {"usd": total, "by_market": per}


# ------------------------------------------------------------- markouts

def record_fill(mk: Dict[str, Any], side: str, px: Any, qty: Any, mid: Any,
                now: float) -> None:
    """Remember a fill and the mid at that moment, for adverse selection."""
    mk.setdefault("crypto_fills", []).append({
        "t": now, "side": side, "px": str(px), "qty": str(qty),
        "mid0": None if mid is None else str(mid), "mo": {}})


def update_markouts(mk: Dict[str, Any], mid: Any, now: float) -> bool:
    """Fill each elapsed horizon's markout once: the fair value of the side
    we bought (YES = mid, NO = 1 - mid) minus what we paid, per contract.
    Negative = the price moved against us after we were filled."""
    if mid is None:
        return False
    changed = False
    for f in mk.get("crypto_fills") or ():
        for h in MARKOUT_S:
            if str(h) in f["mo"] or now - float(f["t"]) < h:
                continue
            fair = D(str(mid)) if f["side"] == "YES" else ONE - D(str(mid))
            f["mo"][str(h)] = str(fair - D(f["px"]))
            changed = True
    return changed


def markout_summary(markets: Mapping[str, Mapping[str, Any]]
                    ) -> Dict[str, Any]:
    out: Dict[str, Any] = {"fills": 0, "contracts": "0"}
    usd = {str(h): ZERO for h in MARKOUT_S}
    cnt = {str(h): ZERO for h in MARKOUT_S}
    qty = ZERO
    for mk in lane_markets(markets).values():
        for f in mk.get("crypto_fills") or ():
            out["fills"] += 1
            qty += D(f["qty"])
            for h, v in f["mo"].items():
                usd[h] += D(v) * D(f["qty"])
                cnt[h] += D(f["qty"])
    out["contracts"] = str(qty)
    for h in usd:
        out["markout_%ss_usd" % h] = str(usd[h])
        out["markout_%ss_per_contract" % h] = \
            str(usd[h] / cnt[h]) if cnt[h] else None
        out["markout_%ss_contracts" % h] = str(cnt[h])
    out["label"] = ("adverse selection: fair value after the fill minus the "
                    "price paid; negative = picked off. Mid-based ESTIMATE")
    return out


# ------------------------------------------------------------- rewards

def _amount(row: Mapping[str, Any]) -> D:
    for key in ("reward", "amount", "amountUsd", "usd", "value", "earned",
                "total"):
        v = row.get(key)
        if isinstance(v, Mapping):
            v = v.get("value")
        if v is None or v == "":
            continue
        try:
            return D(str(v))
        except Exception:                                # noqa: BLE001
            continue
    return ZERO


def venue_rewards(rows: Iterable[Mapping[str, Any]],
                  credited_statuses: Iterable[str]) -> Dict[str, Any]:
    """Venue reward rows that NAME a crypto up/down market, split into money
    the venue has paid (`credited`) and everything else (`pending`). A row
    with an unrecognised or missing status is pending, never income."""
    paid = {str(s).upper() for s in credited_statuses}
    per: Dict[str, Dict[str, Any]] = {}
    cred = pend = ZERO
    n = 0
    for r in rows:
        if not isinstance(r, Mapping):
            continue
        slug = str(r.get("marketSlug") or "")
        if not is_crypto(slug):
            continue
        n += 1
        amt = _amount(r)
        st = str(r.get("status") or "STATUS_ABSENT").upper()
        m = per.setdefault(slug, {"credited": ZERO, "pending": ZERO,
                                  "statuses": {}})
        m["statuses"][st] = m["statuses"].get(st, 0) + 1
        if st in paid:
            m["credited"] += amt
            cred += amt
        else:
            m["pending"] += amt
            pend += amt
    return {"rows": n, "credited_usd": str(cred), "pending_usd": str(pend),
            "by_market": {s: {"credited_usd": str(m["credited"]),
                              "pending_usd": str(m["pending"]),
                              "statuses": m["statuses"]}
                          for s, m in sorted(per.items())},
            "label": "venue reward rows naming a crypto market; ONLY "
                     "credited_usd is money"}


def net_report(meter: Optional[Mapping[str, Any]],
               rewards: Optional[Mapping[str, Any]],
               modelled_usd: Any, book: Optional[Mapping[str, Any]] = None,
               markouts: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """The pilot's economics with each figure under its own label. The test
    passes only on venue figures: a credit row naming a crypto market AND
    settled trading net + credited rewards > 0 (proposal 2026-11-22)."""
    ex = (meter or {}).get("execution") or {}
    m = meter or {}
    trading = None if meter is None else D(str(m["realized_net_usd"]))
    credited = None if rewards is None else D(str(rewards["credited_usd"]))
    realized = None if trading is None or credited is None \
        else trading + credited
    outstanding = None if meter is None else \
        D(str(m.get("outstanding_contracts") or 0))
    traded = D(str(ex.get("contracts") or 0)) > 0
    verdict = "INCOMPLETE"
    if realized is not None and not m.get("unconfirmed") and traded \
            and m.get("positions_checked") and outstanding == 0:
        verdict = "PASS" if (credited > 0 and realized > 0) else \
            "FAIL_OR_AWAITING_CREDIT"
    settled = trading
    return {
        "modelled_reward_usd": str(modelled_usd),
        "venue_pending_reward_usd": None if rewards is None
        else rewards["pending_usd"],
        "venue_credited_reward_usd": None if credited is None
        else str(credited),
        "realized_trading_net_usd": None if settled is None
        else str(settled),
        "locked_pair_edge_usd": ex.get("locked_pair_edge_usd"),
        "settled_residual_usd": m.get("settled_residual_usd"),
        "maker_fees_charged_usd": m.get("fees_charged_usd"),
        "outstanding_contracts": m.get("outstanding_contracts"),
        "outstanding_cost_usd": m.get("outstanding_cost_usd"),
        "open_residual_worst_usd": m.get("open_residual_worst_usd"),
        "positions_checked": m.get("positions_checked"),
        "completed_pairs": ex.get("completed_pairs"),
        "avg_pair_cost": ex.get("avg_pair_cost"),
        "residual_contracts": ex.get("residual_contracts"),
        "residual_cost_usd": ex.get("residual_cost_usd"),
        "fills_unconfirmed": (meter or {}).get("unconfirmed"),
        "book_estimate_usd": None if book is None else str(book["usd"]),
        "adverse_selection": markouts,
        "realized_net_usd": None if realized is None else str(realized),
        "verdict": verdict,
        "labels": {
            "modelled_reward_usd": "MODELLED, never money",
            "venue_pending_reward_usd": "venue-listed, NOT paid",
            "venue_credited_reward_usd": "venue-paid",
            "realized_trading_net_usd": "cash basis: completed pairs "
                                        "(venue nets and pays $1 at "
                                        "pairing) - fees charged + settled "
                                        "residual legs; venue-reconciled "
                                        "fills and positions only",
            "realized_net_usd": "realized_trading_net + venue_credited "
                                "reward; nothing modelled or pending",
            "book_estimate_usd": "bot's own mark; drives the loss stop"}}
