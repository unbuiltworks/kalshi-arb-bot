"""BTC5m MAKER-FIRST HYBRID ("M"). DEFAULT OFF; pure, no I/O.

`L5_BTC5M_MAKER_HYBRID` (exact "YES" enables; anything else, or unset, is OFF and the executor reads nothing
here) + `L5_BTC5M_MAKER_HYBRID_PARAMS` JSON (every key optional; unknown keys, malformed or out-of-range values
make the whole document INVALID: the executor then places NOTHING new through this mode -- fail closed):

  OPENING
    open_ticks_below      int, default 2, 0..5: each side's opening post-only BUY rests this many ticks below
                          that side's REFERENCE: its mid, or its best bid when the spread is one tick (a mid
                          then sits on the half cent); rounded DOWN to the cent; never at or above its ask.
    open_band             [lo, hi], default ["0.40","0.60"]: an opening only while BOTH sides' mids are inside.
    open_qty              Decimal, default 0.50, 0.01..2.00 (reduced until the worst case passes, or none).
    open_by_s             int, default 60, 0..240: no opening later in the window.
  ACCUMULATION (lone post-only legs; never atomic pairs, never a required profitable pair)
    ladder_mode           "CYCLE" (default) | "INVENTORY" | "FIXED" | "BOTH" | "OFF".
                          CYCLE (continuous accumulation all window, `cycle_plan`): BALANCED (no side holds
                          >= 0.01 unmatched) and t <= ladder_until_s -> an INITIATING pair of post-only bids,
                          one a side at its best bid - init_ticks (never at/above its ask), cycle_qty each,
                          only if the worst case with BOTH filling on the losing side (plus everything held
                          and outstanding) stays inside every hard limit and the retention rule; IMBALANCED
                          (one side holds U unmatched at FIFO avg a) -> the light side's bid is replaced by
                          COMPLETION RUNGS at min(light best bid, floor_cent(1 - a - fee - margin_k)) for
                          margins `rung_margins`, total rung qty <= U (resting light bids included), re-priced
                          every step; no initiating bid while U >= 0.01 -- stacking on the heavy side only via
                          LADDER-DOWN adds (below). Rungs run to the window end; the cutoff (ladder_until_s,
                          default 285 s) stops initiation and ladder-down only. Every block is logged
                          (CYCLE_BLOCKED:<WINDOW_LOSS|UNMATCHED|PER_SIDE|EXPOSURE|RETENTION|CUTOFF|SLOTS|BOOK>).
                          With the taker fallback on, the OPENING's own light leg is kept for the fallback to
                          manage; without it, CYCLE rungs replace it too.
                          INVENTORY: (a) COMPLETE: on a side whose opposite holds UNMATCHED shares (FIFO ledger),
                          a bid at <= 1 - opposite unmatched avg - fee - margin (and at or below that side's best
                          bid) for at most the uncovered quantity; (b) RE-ENTRY: on a side with no unmatched
                          shares, a bid at min(its opening price, its best bid) when that price + the opposite
                          best bid + fees <= 1 - margin (a new pair can form at a discount).
                          FIXED: the `ladder` levels below each side's best bid where level + fee + (opposite
                          unmatched avg, else opposite best bid) <= 1 - margin. BOTH: all. OFF: no
                          accumulation (the opening's own legs are kept; that is config "B").
    ladder                list, default ["0.40","0.35","0.30","0.25","0.20"]: cent grid, 0.01..0.98,
                          strictly descending, 1..10 entries.
    level_qty             Decimal, default 0.50, 0.01..2.00: shares per accumulation bid.
    margin                Decimal, default 0.02, 0..0.20.
    pair_ceiling          Decimal, default 0.96, 0.80..0.96 (cent grid): THE ALL-IN PAIR CEILING (owner direction
                          2026-12-15). Every pair this mode can complete -- a completion rung against the exact
                          FIFO lots its fill will pair with, the initiating pair, the opening pair, the INVENTORY /
                          FIXED / RE-ENTRY bids and the taker fallback (taker fee included) -- costs <= this per
                          pair, fees included. It binds BESIDE the margins: a rung's price is
                          min(light best bid, floor_cent(1 - a - fee - margin_k),
                              floor_cent(pair_ceiling - fee - dearest FIFO lot that rung can pair with)),
                          non-increasing down the rungs. It cannot be raised above 0.96 by params.
    ladder_until_s        int, default 285, 0..295: the add cutoff -- no initiation, ladder-down or other new
                          accumulation bid later (completions continue to the window end).
    init_ticks            int, default 2, 0..5: CYCLE initiation distance below each side's best bid.
    cycle_qty             Decimal, default 0.50, 0.01..2.00: shares per initiating leg.
    rung_margins          list, default ["0.02","0.06","0.12"]: 1..5 ascending cent-grid margins, 0..0.50.
    ld_step               int, default 3, 1..10: LADDER-DOWN on the heavy side H only at p <= H's unmatched avg
                          minus this many ticks (and at or below H's best bid).
    ld_min_remaining_s    int, default 60, 0..300: no ladder-down with less time left in the window.
    ld_max_reversal_ticks int, default 15, 1..50: no ladder-down unless the completion target after it
                          (1 - new unmatched avg - fee - min rung margin) is within this many ticks of the light
                          side's best bid -- never buying the losing side blindly.
    ld_max_adds           int or null, default null, 0..10: the most LADDER-DOWN adds per incomplete cycle
                          (0 = no ladder-down). An add counts once its order has filled (any qty) and is no
                          longer resting; a resting add is kept. null = no count limit (only the gates and
                          limits above bound it). When reached: CYCLE_BLOCKED:LD_MAX_ADDS.
    ld_dynamic            bool, default false: DYNAMIC REPEATED LADDER-DOWN (feature F1). OFF = byte-identical
                          plans to the release before it. ON (needs an integer ld_max_adds): once ld_max_adds adds
                          have filled in the cycle, up to ld_dynamic_max_adds MORE same-side adds, each one only
                          when EVERY gate below passes (refusals: tr["refused"] action LADDER_DOWN_DYN, why DYN_*):
                            DYN_STATE_MISSING   no `dyn_state` (held inventory, limits, book/fill history) given;
                            DYN_LIMITS_MISSING  a hard limit (window_loss/unmatched/side/exposure/account usd) absent;
                            DYN_HISTORY_SHORT   the book history does not reach half the adverse window back;
                            DYN_ADVERSE_MOVE    the heavy side's best bid fell more than ld_dynamic_adverse_ticks
                                                below its high over the last ld_dynamic_adverse_window_s seconds;
                            DYN_ONE_SIDED_FLOW  >= ld_dynamic_onesided_fills heavy-side fills and none on the light
                                                side in that window (fills arriving only on the losing side);
                            DYN_AVG_NOT_IMPROVED / DYN_ECONOMICS  the add must LOWER the heavy unmatched average
                                                and its marginal settlement value if completed at the light best
                                                bid -- 1 - (p + fee) - (light bid + fee) [+ an explicit, credited,
                                                zero-default reward input; never a param] -- must be
                                                >= ld_dynamic_min_edge, with the pair (no reward) <= pair_ceiling;
                            DYN_IMBALANCE       held + resting heavy-side imbalance with the add, in shares, over
                                                min(ld_dynamic_max_unmatched_qty, limits unmatched_qty if given);
                            DYN_WC_<LIMIT>      the planner's own exhaustive check: EVERY combination of every
                                                outstanding order (kept, rungs, the add) filling, on the held
                                                inventory, inside window loss / unmatched / per side / exposure /
                                                account caps (`dyn_worst_case`); DYN_TOO_MANY_ORDERS above 12;
                          then the executor's own `risk_fn` as for every add. No limit is raised by any of this.
                          When the extra adds are used up: LD_MAX_ADDS (+ DYN_MAX_ADDS).
    ld_dynamic_max_adds   int, default 1, 1..5.          ld_dynamic_min_edge  Decimal, default 0.04, 0.01..0.20.
    ld_dynamic_max_unmatched_qty  Decimal, default 1.50, 0.01..4.00 (cent grid).
    ld_dynamic_adverse_ticks int, default 3, 1..20.      ld_dynamic_adverse_window_s int, default 30, 5..120.
    ld_dynamic_onesided_fills int, default 3, 2..20.
    tk_late_s, tk_move_ticks  ints, default 30 / 5: with D, the existing profit-locking taker completion is
                          tried only when < tk_late_s seconds remain OR the light side's best bid has moved >=
                          tk_move_ticks above our highest resting completion rung.
    reprice_ticks         int, default 1, 0..5: a resting bid within this many ticks of the wanted price is kept
                          (patience); further away it is withdrawn by exact id and re-proposed only after the
                          cancel is confirmed (the set step's cancel-before-replace).
    Every candidate is ranked by locked value per $ of ADDED worst-case window loss, with EVERY resting order
    filling on the losing side, and admitted only inside the unchanged limits (window loss, unmatched, per
    side, exposure) and the order-slot bound.
  PROFIT PROTECTION (once the filled inventory's high water is > 0)
    retention             "SPLIT_BUDGET" (default) | "STRICT" (src/l5_btc5m_dynamic_inventory.retention).
    retain_frac           Decimal, default 0.5, 0..1.
    inventory_risk_budget "AUTO" (default) | Decimal 0..0.50: AUTO = the worst-case cost of ONE initiating cycle
                          at the current book and cycle_qty (cycle_qty * the dearer initiating price), so
                          protection never silently stalls cycling; DI caps it so protected - budget >=
                          -window_loss (the existing limit). Below 0 high water nothing is protected (an
                          unprofitable opening never blocks the cycles; only the hard limits gate).
  TAKER FALLBACK (only with `L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK`=YES, its own owner switch; reason
  TAKER_OPEN_COMPLETE), evaluated EVERY step of the opening phase and logged with its inputs and verdict:
    fallback_pair_cap     Decimal, default 1.02, 0.90..1.06: ACTUAL heavy avg + walked light limit <= this.
    fallback_max_loss_usd Decimal, default 0.10, (0, 0.10]: opening loss incl. all fees <= this (and <= room).
    fb_move_ticks         int, default 3, 1..20: cross when the light side's best bid is this many ticks above
                          our resting light bid ...
    fb_wait_s             int, default 20, 0..240: ... or this long after the heavy side's first fill.
    fallback_deadline_s   int, default 120, 0..240.   fallback_retries  int, default 1, 0..3.
    fee_coef_floor        Decimal, default 0.11, 0.0695..0.11: the fallback's cost-check fee coefficient floor
                          (the market's own feeCoefficient still raises it); lower only with owner approval.
  SUBSEQUENT-CYCLE TAKER FALLBACK (only with `L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK`=YES, its own owner switch,
  DEFAULT OFF; reason TAKER_CYCLE_COMPLETE; `cycle_taker_plan`). After the opening phase (some fill of the
  market came from an order that is neither an opening leg nor the opening fallback), a capped LIMIT
  (IOC-style: any remainder is cancelled by exact id at once; never a market order) BUY of the LIGHT side for
  at most the heavy side's unmatched quantity -- it only reduces existing unmatched exposure, never opens or
  adds. It crosses only when ALL hold, else it refuses with a tagged reason (CT_REFUSED:<why>):
    the maker completion has had its chance: the current unmatched exposure is >= ct_min_dwell_s old (and, only
    when ct_off_touch_ticks > 0, our best resting light bid, if any, is >= that many ticks below the light best
    bid -- off the touch);
    the all-in pair (dearest FIFO heavy lot it pairs + limit + worst taker fee per share, coefficient
    max(fee_coef_floor, venue), fee rounded UP to the cent) <= min(0.98, completion_ceiling);
    the limit is <= the observed best ask + ct_max_slip_ticks and the 0.25-haircut depth clears inside it;
    the window's worst-case settlement payoff (every heavy-side resting order filling) strictly improves;
    and every limit below. Every light-side resting order of ours is withdrawn (confirmed terminal) first.
    ct_min_dwell_s             int, default 45, 0..240.
    ct_off_touch_ticks         int, default 0 (not required), 0..20. Why not required by default: a rung off the
                               touch from its first margin m means light bid > 1 - avg - m, so the light ask
                               (>= bid + 1 tick) puts the taker pair above 1 - m + 0.01 + fee, i.e. above 0.98
                               whenever m <= 0.02; requiring it would almost never allow a cross. The dwell is
                               the maker's chance; the 0.98 all-in check decides the economics.
    ct_max_slip_ticks          int, default 1, 0..3: ticks beyond the observed best ask the limit may sit.
    ct_max_qty                 Decimal, default 0.50, 0.01..2.00: per order.
    ct_max_order_loss_usd      Decimal, default 0.03, (0, 0.10]: per order, the cost of crossing instead of
                               waiting at the touch: qty * (limit - light best bid) + worst taker fee.
    ct_max_window_orders       int, default 1, 0..5: crossing orders sent per window (0 = none).
    ct_max_window_notional_usd Decimal, default 0.50, (0, 2.00]: per window, sum of qty * limit + worst fee.
    ct_max_campaign_notional_usd Decimal, default 1.00, (0, 5.00]: the same, over every market of the ledger.
    ct_max_campaign_loss_usd   Decimal, default 0.10, (0, 0.50]: the order loss above, summed over the ledger.
    The counters are charged at SUBMISSION at the worst case (limit, worst fee), filled or not.
  D
    completion            bool, default false: + the EXISTING selective taker completion (STRADDLE_COMPLETION,
                          profit-locking >= its min margin, under its own three switches) throughout the window.
  LAST RESORT (opt-in; never the default opening)
    taker_pair_last_resort bool, default false: when NEITHER maker opening leg has filled by last_resort_after_s
                          and the window is still flat, both maker legs are withdrawn by exact id (confirmed
                          terminal) and the H1 taker opening pair runs under ALL its own gates and caps (it needs
                          L5_BTC5M_TAKER_OPEN=YES with valid params; its deadline_s counts from
                          last_resort_after_s). At most one maker opening per window when it is on.
    last_resort_after_s   int, default 45, 0..120 (window seconds).

PAIR LEDGER (`pair_ledger`): FIFO BY ORDER. Each order's filled quantity is one lot at its average all-in price
(fill price + its fee per share); lots are ordered by order creation time (ties by client order id); the oldest
open UP lot is matched with the oldest open DOWN lot for min(remaining) shares, repeatedly. A share is in at
most one pair by construction. It is accounting over the durable ledger, recomputed from it; the decision
engine is the window's full settlement payoff vector, not any single pair. `classify` labels each NEW fill
quantity, at the step it is first seen, COMPLETING (it pairs opposite unmatched shares held before it) or
CREATING (new unmatched inventory).

Nothing here assumes a rebate or reward.
"""
from __future__ import annotations

import json
import os
from decimal import Decimal as D, InvalidOperation, ROUND_DOWN, ROUND_FLOOR
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

ENV = "L5_BTC5M_MAKER_HYBRID"
PARAMS_ENV = "L5_BTC5M_MAKER_HYBRID_PARAMS"
FALLBACK_ENV = "L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK"
FALLBACK_REASON = "TAKER_OPEN_COMPLETE"
CYCLE_TAKER_ENV = "L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK"
CYCLE_TAKER_REASON = "TAKER_CYCLE_COMPLETE"
#: the code ceiling on the all-in pair a cycle taker may complete (completion_ceiling can only lower it)
CYCLE_TAKER_HARD_CEILING = D("0.98")
INVALID = "INVALID"
UP, DOWN, SIDES = "UP", "DOWN", ("UP", "DOWN")
ZERO, ONE, CENT = D("0"), D("1"), D("0.01")
MIN_QTY = D("0.01")

KIND_OPEN, KIND_COMPLETE, KIND_REENTRY, KIND_FIXED = "MH_OPEN", "MH_COMPLETE", "MH_REENTRY", "MH_FIXED"
KIND_INIT, KIND_RUNG, KIND_LADDER_DOWN = "MH_INIT", "MH_RUNG", "MH_LADDER_DOWN"
LADDER_MODES = ("CYCLE", "INVENTORY", "FIXED", "BOTH", "OFF")
RETENTIONS = ("SPLIT_BUDGET", "STRICT")
COMPLETING, CREATING = "COMPLETING", "CREATING"

DEFAULTS: Dict[str, Any] = {
    "open_ticks_below": 2, "open_band": [D("0.40"), D("0.60")], "open_qty": D("0.50"), "open_by_s": 60,
    "ladder_mode": "CYCLE", "init_ticks": 2, "cycle_qty": D("0.50"),
    "rung_margins": [D("0.02"), D("0.06"), D("0.12")],
    "ld_step": 3, "ld_min_remaining_s": 60, "ld_max_reversal_ticks": 15, "ld_max_adds": None, "tk_late_s": 30, "tk_move_ticks": 5,
    "ladder": [D("0.40"), D("0.35"), D("0.30"), D("0.25"), D("0.20")],
    "level_qty": D("0.50"), "margin": D("0.02"), "pair_ceiling": D("0.96"), "completion_ceiling": D("0.96"), "ladder_until_s": 285, "reprice_ticks": 1,
    "retention": "SPLIT_BUDGET", "retain_frac": D("0.5"), "inventory_risk_budget": "AUTO",
    "fallback_pair_cap": D("1.02"), "fallback_max_loss_usd": D("0.10"),
    "fb_move_ticks": 3, "fb_wait_s": 20, "fallback_deadline_s": 120, "fallback_retries": 1,
    "completion": False, "fee_coef_floor": D("0.11"),
    "taker_pair_last_resort": False, "last_resort_after_s": 45,
    "ld_dynamic": False, "ld_dynamic_max_adds": 1, "ld_dynamic_min_edge": D("0.04"),
    "ld_dynamic_max_unmatched_qty": D("1.50"), "ld_dynamic_adverse_ticks": 3, "ld_dynamic_adverse_window_s": 30,
    "ld_dynamic_onesided_fills": 3,
    "ct_min_dwell_s": 45, "ct_off_touch_ticks": 0, "ct_max_slip_ticks": 1, "ct_max_qty": D("0.50"),
    "ct_max_order_loss_usd": D("0.03"), "ct_max_window_orders": 1, "ct_max_window_notional_usd": D("0.50"),
    "ct_max_campaign_notional_usd": D("1.00"), "ct_max_campaign_loss_usd": D("0.10")}
_INTS = {"open_ticks_below": (0, 5), "init_ticks": (0, 5), "ld_step": (1, 10), "ld_min_remaining_s": (0, 300),
         "ld_max_reversal_ticks": (1, 50), "tk_late_s": (0, 300), "tk_move_ticks": (1, 20), "open_by_s": (0, 240), "ladder_until_s": (0, 295), "reprice_ticks": (0, 5),
         "fb_move_ticks": (1, 20), "fb_wait_s": (0, 240), "fallback_deadline_s": (0, 240),
         "fallback_retries": (0, 3), "last_resort_after_s": (0, 120),
         "ld_dynamic_max_adds": (1, 5), "ld_dynamic_adverse_ticks": (1, 20), "ld_dynamic_adverse_window_s": (5, 120),
         "ld_dynamic_onesided_fills": (2, 20),
         "ct_min_dwell_s": (0, 240), "ct_off_touch_ticks": (0, 20), "ct_max_slip_ticks": (0, 3),
         "ct_max_window_orders": (0, 5)}
#: (lo, hi, lo exclusive, cent grid)
_DECS = {"open_qty": (D("0.01"), D("2.00"), False, True), "level_qty": (D("0.01"), D("2.00"), False, True),
         "margin": (ZERO, D("0.20"), False, True), "pair_ceiling": (D("0.80"), D("0.96"), False, True),
         "completion_ceiling": (D("0.80"), D("0.98"), False, True),
         "cycle_qty": (D("0.01"), D("2.00"), False, True), "fallback_pair_cap": (D("0.90"), D("1.06"), False, True),
         "fallback_max_loss_usd": (ZERO, D("0.10"), True, True), "retain_frac": (ZERO, ONE, False, False),
         "fee_coef_floor": (D("0.0695"), D("0.11"), False, False),
         "ld_dynamic_min_edge": (D("0.01"), D("0.20"), False, True),
         "ld_dynamic_max_unmatched_qty": (D("0.01"), D("4.00"), False, True),
         "ct_max_qty": (D("0.01"), D("2.00"), False, True),
         "ct_max_order_loss_usd": (ZERO, D("0.10"), True, True),
         "ct_max_window_notional_usd": (ZERO, D("2.00"), True, True),
         "ct_max_campaign_notional_usd": (ZERO, D("5.00"), True, True),
         "ct_max_campaign_loss_usd": (ZERO, D("0.50"), True, True)}


def on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(ENV) or "") == "YES"


def fallback_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return on(env) and (env.get(FALLBACK_ENV) or "") == "YES"


def cycle_taker_on(env: Optional[Mapping[str, str]] = None) -> bool:
    """The subsequent-cycle taker fallback's own owner switch (exact YES, and only with M on). Default OFF."""
    env = os.environ if env is None else env
    return on(env) and (env.get(CYCLE_TAKER_ENV) or "") == "YES"


def _dec(x: Any) -> Optional[D]:
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = D(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return v if v.is_finite() else None


def floor_cent(x: D) -> D:
    return x.quantize(CENT, rounding=ROUND_FLOOR)


#: OPENING REFERENCE = BEST BID (owner acceptance criterion 1, 2026-12-15). Exact "ON" only; default OFF.
#: OFF: the opening rests open_ticks_below under the side's MID (its best bid only on a one-tick spread), unchanged.
#: ON: each side's opening rests open_ticks_below under that side's BEST BID on every spread. Nothing else changes:
#: the band, open_by_s, never-at-the-ask, the pair-ceiling shading and every risk check still apply.
OPEN_REF_BID_ENV = "L5_BTC5M_MH_OPEN_REF_BID"


def open_ref_bid_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(OPEN_REF_BID_ENV) or "").strip() == "ON"


#: OPENING ADMISSION v2 (2026-12-15; every switch default OFF / unset -> the cfg is byte-identical and the opening
#: is admitted exactly as before: both mids inside open_band, t <= open_by_s).
#:   L5_BTC5M_MH_OPEN_ADMISSION   "BAND" (= today) | "PAIR_COST": no fixed band; an opening is admitted when the
#:                                fitted maker pair (each side at its reference - open_ticks_below, shaded to the
#:                                unchanged pair_ceiling, never at/above the ask, >= 0.01) passes, the one-leg worst
#:                                case passes risk_fn (unchanged), and the recorded-data completion table says
#:                                P(complete) x pair edge - (1 - P) x E[one-leg loss] > 0 (`pair_cost_admit`).
#:   L5_BTC5M_MH_OPEN_BAND_LO / _HI  cent-grid overrides of open_band (0.05 <= lo < hi <= 0.95).
#:   L5_BTC5M_MH_OPEN_BY_S        integer override of open_by_s inside the existing 0..240 bound.
#: Anything set but unreadable makes the whole cfg INVALID (fail closed: nothing new is placed).
OPEN_ADMISSION_ENV = "L5_BTC5M_MH_OPEN_ADMISSION"
OPEN_BAND_LO_ENV, OPEN_BAND_HI_ENV = "L5_BTC5M_MH_OPEN_BAND_LO", "L5_BTC5M_MH_OPEN_BAND_HI"
OPEN_BY_S_ENV = "L5_BTC5M_MH_OPEN_BY_S"
#: OPENING STATE MACHINE (owner requirement 2026-12-15; exact "ON"; default OFF):
#:   OPENING -> OPENING_RECOVERY (an opening leg filled, the other not) -> ACCUMULATION (only once the opening's
#:   two-sided acquisition is confirmed complete: the window's inventory balanced with both sides > 0).
#: Recovery is evaluated at once on a confirmed opening fill (no move/wait trigger) as a bounded marketable LIMIT
#: (limit <= cap price, <= the existing slippage ticks past the ask; remainder cancelled by exact id), and its
#: deadline counts from the opening's placement: min(placed_t + fallback_deadline_s, ladder_until_s).
#: In OPENING and OPENING_RECOVERY no same-side purchase is made (no ladder-down, no extend, no initiation); the
#: opening fallback is never handed over because of a ladder fill; recovery uses its own allowance
#: (L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP / _MAX_LOSS_USD, default the approved 0.98 / 0.10, never above the existing
#: fallback terms), separate from the accumulation pair ceilings. Executor side: `l5_btc5m_execution`.
OPEN_STATES_ENV = "L5_BTC5M_MH_OPEN_STATES"
OPEN_RECOVERY_CAP_ENV = "L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP"
OPEN_RECOVERY_LOSS_ENV = "L5_BTC5M_MH_OPEN_RECOVERY_MAX_LOSS_USD"
OPEN_RECOVERY_CAP_MAX = D("1.12")
ST_OPENING, ST_RECOVERY, ST_ACCUM = "OPENING", "OPENING_RECOVERY", "ACCUMULATION"


def open_states_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(OPEN_STATES_ENV) or "").strip() == "ON"


def _open_v2(env: Mapping[str, str], out: Dict[str, Any]) -> bool:
    """Apply the opening-admission / state-machine env overrides to `out`. False = INVALID. Keys are only added
    when a switch is set, so the default cfg is unchanged."""
    adm = (env.get(OPEN_ADMISSION_ENV) or "").strip()
    if adm:
        if adm not in ("BAND", "PAIR_COST"):
            return False
        if adm == "PAIR_COST":
            out["open_admission"] = "PAIR_COST"
    lo_r, hi_r = (env.get(OPEN_BAND_LO_ENV) or "").strip(), (env.get(OPEN_BAND_HI_ENV) or "").strip()
    if lo_r or hi_r:
        lo = _dec(lo_r) if lo_r else out["open_band"][0]
        hi = _dec(hi_r) if hi_r else out["open_band"][1]
        if lo is None or hi is None or lo % CENT or hi % CENT or not D("0.05") <= lo < hi <= D("0.95"):
            return False
        out["open_band"] = [lo, hi]
    by = (env.get(OPEN_BY_S_ENV) or "").strip()
    if by:
        if not by.isdigit() or not 0 < int(by) < 240:
            return False
        out["open_by_s"] = int(by)
    if open_states_on(env):
        out["open_states"] = True
        cap = _dec((env.get(OPEN_RECOVERY_CAP_ENV) or "0.98").strip())
        loss = _dec((env.get(OPEN_RECOVERY_LOSS_ENV) or "0.10").strip())
        #: the opening allowance can only be the approved terms or tighter
        #: study range (owner, OFFLINE only): 0.98 (today's approved term, the default) .. 1.12
        if cap is None or cap % CENT or not D("0.80") <= cap <= OPEN_RECOVERY_CAP_MAX:
            return False
        if loss is None or loss % CENT or not ZERO < loss <= D("0.10"):
            return False
        out["open_recovery_pair_cap"], out["open_recovery_max_loss_usd"] = cap, loss
    return True


def config(env: Optional[Mapping[str, str]] = None) -> Any:
    """None when the flag is not exactly YES; INVALID; or the params dict (defaults filled)."""
    env = os.environ if env is None else env
    if not on(env):
        return None
    raw = (env.get(PARAMS_ENV) or "").strip()
    try:
        doc = json.loads(raw) if raw else {}
    except ValueError:
        return INVALID
    if not isinstance(doc, dict) or set(doc) - set(DEFAULTS):
        return INVALID
    out = dict(DEFAULTS)
    if open_ref_bid_on(env):
        #: only present when ON, so the default cfg is byte-identical to the release before it
        out["open_ref_bid"] = True
    for k, (lo, hi) in _INTS.items():
        if k in doc:
            v = doc[k]
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                return INVALID
            out[k] = v
    for k, (lo, hi, open_lo, grid) in _DECS.items():
        if k in doc:
            v = _dec(doc[k])
            if v is None or (grid and v % CENT != 0) or v > hi or v < lo or (open_lo and v <= lo):
                return INVALID
            out[k] = v
    if "ld_max_adds" in doc:
        v = doc["ld_max_adds"]
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 10):
            return INVALID
        out["ld_max_adds"] = v
    if "inventory_risk_budget" in doc:
        v = doc["inventory_risk_budget"]
        if v != "AUTO":
            v = _dec(v)
            if v is None or v % CENT != 0 or not ZERO <= v <= D("0.50"):
                return INVALID
        out["inventory_risk_budget"] = v
    if "rung_margins" in doc:
        rm = doc["rung_margins"]
        if not isinstance(rm, list) or not 1 <= len(rm) <= 5:
            return INVALID
        xs = [_dec(x) for x in rm]
        if any(x is None or x % CENT != 0 or not ZERO <= x <= D("0.50") for x in xs):
            return INVALID
        if any(a >= b for a, b in zip(xs, xs[1:])):
            return INVALID
        out["rung_margins"] = xs
    if "ladder_mode" in doc:
        if doc["ladder_mode"] not in LADDER_MODES:
            return INVALID
        out["ladder_mode"] = doc["ladder_mode"]
    if "retention" in doc:
        if doc["retention"] not in RETENTIONS:
            return INVALID
        out["retention"] = doc["retention"]
    for k in ("completion", "taker_pair_last_resort", "ld_dynamic"):
        if k in doc:
            if not isinstance(doc[k], bool):
                return INVALID
            out[k] = doc[k]
    if "open_band" in doc:
        b = doc["open_band"]
        if not isinstance(b, list) or len(b) != 2:
            return INVALID
        lo, hi = _dec(b[0]), _dec(b[1])
        if lo is None or hi is None or lo % CENT or hi % CENT or not D("0.05") <= lo < hi <= D("0.95"):
            return INVALID
        out["open_band"] = [lo, hi]
    if "ladder" in doc:
        lv = doc["ladder"]
        if not isinstance(lv, list) or not 1 <= len(lv) <= 10:
            return INVALID
        xs = [_dec(x) for x in lv]
        if any(x is None or x % CENT != 0 or not D("0.01") <= x <= D("0.98") for x in xs):
            return INVALID
        if any(a <= b for a, b in zip(xs, xs[1:])):
            return INVALID
        out["ladder"] = xs
    #: the exposure-reducing completion ceiling can only RELAX the preferred one (never tighten acquisition)
    if out["completion_ceiling"] < out["pair_ceiling"]:
        return INVALID
    #: dynamic adds are counted beyond an explicit ld_max_adds (null already means no count limit)
    if out["ld_dynamic"] and out["ld_max_adds"] is None:
        return INVALID
    if not _open_v2(env, out):
        return INVALID
    return out


def mode_label(cfg: Any, env: Optional[Mapping[str, str]] = None) -> str:
    if cfg is None:
        return "OFF"
    if cfg == INVALID:
        return INVALID
    lab = ("M" if cfg["ladder_mode"] != "OFF" else "B") + ":" + cfg["ladder_mode"]
    if fallback_on(env):
        lab += "+FALLBACK"
    if cycle_taker_on(env):
        lab += "+CYCLE_TAKER"
    if cfg.get("completion"):
        lab += "+COMPLETION"
    if cfg.get("taker_pair_last_resort"):
        lab += "+H1_LAST_RESORT"
    return lab


def fallback_cfg(cfg: Mapping[str, Any]) -> Dict[str, Any]:
    """The fallback's params in the shape `l5_btc5m_taker_open.plan_light` prices with."""
    return {"pair_cap": min(cfg["fallback_pair_cap"], cfg.get("completion_ceiling", cfg["pair_ceiling"])),
            "max_open_loss_usd": cfg["fallback_max_loss_usd"],
            #: all-in: heavy ACTUAL avg (incl. fees) + light limit + the light leg's worst taker fee per share
            #: the fallback only completes the opening (exposure-reducing): up to the completion ceiling
            "pair_ceiling_all_in": cfg.get("completion_ceiling", cfg["pair_ceiling"])}


def fallback_cfg_for(cfg: Mapping[str, Any]) -> Dict[str, Any]:
    """`fallback_cfg`, or with the opening state machine ON the opening recovery's OWN allowance (separate from
    the accumulation pair ceilings; default the approved 0.98 all-in / $0.10), never above the existing terms."""
    out = fallback_cfg(cfg)
    if cfg.get("open_states"):
        #: NOT clamped by completion_ceiling (owner, 2026-12-15): the initial acquisition has its own all-in cap;
        #: the per-order loss stays inside the existing fallback_max_loss_usd and every window/campaign limit
        out = {"pair_cap": cfg["open_recovery_pair_cap"],
               "max_open_loss_usd": min(out["max_open_loss_usd"], cfg["open_recovery_max_loss_usd"]),
               "pair_ceiling_all_in": cfg["open_recovery_pair_cap"]}
    return out


def pair_cap(cfg: Mapping[str, Any]) -> D:
    """The all-in pair cap every MH bid is priced under: min(1 - margin, pair_ceiling)."""
    return min(ONE - cfg["margin"], cfg["pair_ceiling"])


def fit_pair(px: Dict[str, D], fee: D, ceiling: D) -> Optional[Dict[str, D]]:
    """Shade a two-sided bid pair (dearer side first, one cent at a time) until px[UP] + px[DOWN] + 2 fee <=
    ceiling; None when a side would go below one cent."""
    out = dict(px)
    while out[UP] + out[DOWN] + 2 * fee > ceiling:
        s = UP if out[UP] >= out[DOWN] else DOWN
        out[s] -= CENT
        if out[s] < CENT:
            return None
    return out


def seg_max(lots: List[Tuple[D, D]], lo: D, hi: D) -> Optional[D]:
    """The dearest unit cost among FIFO lots [(left, unit), ...] (oldest first) overlapping the open-closed
    share interval (lo, hi]; None when the interval is empty or past the lots."""
    best, at = None, ZERO
    for left, unit in lots:
        a, b = at, at + left
        at = b
        if left <= 0:
            continue
        if b > lo and a < hi:
            best = unit if best is None or unit > best else best
    return best


def cycle_budget(cfg: Mapping[str, Any], book: Any) -> D:
    """The worst-case cost of ONE initiating cycle now: cycle_qty * the dearer initiating price (one leg filling
    on the losing side). 0.99 * cycle_qty when the book is unreadable (the most it can be)."""
    qs = quotes(book)
    if qs is None:
        return cfg["cycle_qty"] * D("0.99")
    px = max(max(CENT, qs[s]["bid"] - CENT * cfg["init_ticks"]) for s in SIDES)
    return (cfg["cycle_qty"] * px).quantize(CENT, rounding=ROUND_FLOOR)


def retention_cfg(cfg: Mapping[str, Any], book: Any = None) -> Dict[str, Any]:
    """The dynamic-inventory retention config M's whole outstanding set is held to (DI.set_ok)."""
    irb = cfg["inventory_risk_budget"]
    if irb == "AUTO":
        irb = cycle_budget(cfg, book)
    return {"retention": cfg["retention"], "retain_frac": cfg["retain_frac"],
            "inventory_risk_budget": irb, "engine": False, "maker_hybrid": True}


# ---------------------------------------------------------------- book

def quotes(book: Any) -> Optional[Dict[str, Dict[str, D]]]:
    """{side: {bid, ask, mid}} in each side's own terms (DOWN bid = 1 - UP ask), or None (not two-sided)."""
    if not isinstance(book, Mapping):
        return None
    b, a = _dec(book.get("bid")), _dec(book.get("ask"))
    if b is None or a is None or not ZERO < b < a < ONE:
        return None
    m = (b + a) / 2
    return {UP: {"bid": b, "ask": a, "mid": m}, DOWN: {"bid": ONE - a, "ask": ONE - b, "mid": ONE - m}}


def side_bids(book: Any) -> Optional[Dict[str, D]]:
    q = quotes(book)
    return None if q is None else {s: q[s]["bid"] for s in SIDES}


# ---------------------------------------------------------------- pair ledger

def pair_ledger(lots: List[Mapping[str, Any]]) -> Dict[str, Any]:
    """FIFO-by-order pair ledger. `lots`: [{id, side, qty, cost (all-in incl. fee), t}] in any order.
    Returns pairs [{up, down, qty, cost_per_pair}], matched/unmatched {side: {qty, cost}} and per-lot use."""
    rows = sorted((dict(l_) for l_ in lots if l_.get("side") in SIDES and (_dec(l_.get("qty")) or ZERO) > 0),
                  key=lambda l_: (str(l_.get("t") or ""), str(l_.get("id") or "")))
    q: Dict[str, List[Dict[str, Any]]] = {UP: [], DOWN: []}
    for r in rows:
        qty = _dec(r["qty"])
        unit = (_dec(r.get("cost")) or ZERO) / qty
        q[r["side"]].append({"id": r.get("id"), "left": qty, "qty": qty, "unit": unit})
    pairs = []
    i = j = 0
    while i < len(q[UP]) and j < len(q[DOWN]):
        u, d = q[UP][i], q[DOWN][j]
        m = min(u["left"], d["left"])
        if m > 0:
            pairs.append({"up": u["id"], "down": d["id"], "qty": m, "cost_per_pair": u["unit"] + d["unit"]})
            u["left"] -= m
            d["left"] -= m
        if u["left"] <= 0:
            i += 1
        if d["left"] <= 0:
            j += 1
    matched = {s: {"qty": ZERO, "cost": ZERO} for s in SIDES}
    unmatched = {s: {"qty": ZERO, "cost": ZERO} for s in SIDES}
    use = {}
    for s in SIDES:
        for l_ in q[s]:
            used = l_["qty"] - l_["left"]
            matched[s]["qty"] += used
            matched[s]["cost"] += used * l_["unit"]
            unmatched[s]["qty"] += l_["left"]
            unmatched[s]["cost"] += l_["left"] * l_["unit"]
            use[l_["id"]] = {"side": s, "qty": l_["qty"], "paired": used, "unpaired": l_["left"],
                             "unit": l_["unit"]}
    open_lots = {s: [(l_["left"], l_["unit"]) for l_ in q[s] if l_["left"] > 0] for s in SIDES}
    return {"rule": "FIFO_BY_ORDER", "pairs": pairs, "matched": matched, "unmatched": unmatched, "lots": use,
            "open_lots": open_lots}


def ledger_doc(pl: Mapping[str, Any]) -> Dict[str, Any]:
    """JSON-safe summary for telemetry."""
    f = lambda d_: {s: {k: str(v) for k, v in d_[s].items()} for s in SIDES}   # noqa: E731
    return {"rule": pl["rule"], "pairs": [{"up": p["up"], "down": p["down"], "qty": str(p["qty"]),
                                            "cost_per_pair": str(p["cost_per_pair"].quantize(D("0.0001")))}
                                           for p in pl["pairs"]],
            "matched": f(pl["matched"]), "unmatched": f(pl["unmatched"])}


def classify(prior_lots: List[Mapping[str, Any]], side: str, delta: D) -> Dict[str, D]:
    """Split a NEW fill of `delta` shares on `side` by the ledger BEFORE it: the part that pairs opposite
    unmatched shares then held is COMPLETING, the rest CREATING (new unmatched inventory)."""
    opp = DOWN if side == UP else UP
    un = pair_ledger(prior_lots)["unmatched"][opp]["qty"]
    c = min(delta, un)
    return {COMPLETING: c, CREATING: delta - c}


# ---------------------------------------------------------------- proposal

RiskFn = Callable[[List[Dict[str, Any]]], Tuple[bool, Optional[D], Any]]


def _leg(side: str, px: D, qty: D, kind: str, **kw: Any) -> Dict[str, Any]:
    return dict({"side": side, "price": px, "qty": qty, "post_only": True, "kind": kind}, **kw)


def opening_prices(cfg: Mapping[str, Any], book: Any, fee: D = ZERO) -> Tuple[Optional[Dict[str, D]], Dict[str, Any]]:
    """Each side's opening bid: reference (mid; best bid when the spread is one tick) - open_ticks_below,
    floored to the cent; None (with why) outside the band, on an unreadable book or at/above the ask."""
    qs = quotes(book)
    if qs is None:
        return None, {"why": "BOOK_UNREADABLE"}
    lo, hi = cfg["open_band"]
    tr: Dict[str, Any] = {"mid": {s: str(qs[s]["mid"]) for s in SIDES}, "band": [str(lo), str(hi)]}
    if not all(lo <= qs[s]["mid"] <= hi for s in SIDES):
        return None, dict(tr, why="OUTSIDE_OPEN_BAND")
    one_tick = qs[UP]["ask"] - qs[UP]["bid"] <= CENT
    px = {}
    for s in SIDES:
        ref = qs[s]["bid"] if one_tick else qs[s]["mid"]
        px[s] = floor_cent(ref - CENT * cfg["open_ticks_below"])
        if px[s] < CENT or px[s] >= qs[s]["ask"]:
            return None, dict(tr, why="OPEN_PRICE_INVALID")
    fit = fit_pair(px, fee, cfg["pair_ceiling"])
    if fit is None:
        return None, dict(tr, why="OPEN_PAIR_CEILING")
    if fit != px:
        tr["shaded_for_pair_ceiling"] = {s: str(px[s]) for s in SIDES}
        px = fit
    tr.update(reference="BEST_BID_ONE_TICK_SPREAD" if one_tick else "MID", open_px={s: str(px[s]) for s in SIDES})
    return px, tr


def opening_prices_bid(cfg: Mapping[str, Any], book: Any, fee: D = ZERO) -> Tuple[Optional[Dict[str, D]], Dict[str, Any]]:
    """L5_BTC5M_MH_OPEN_REF_BID=ON only: as `opening_prices` (band, never at/above the ask, pair-ceiling shading),
    but each side's reference is its BEST BID on every spread. `opening_prices` itself is left untouched."""
    qs = quotes(book)
    if qs is None:
        return None, {"why": "BOOK_UNREADABLE"}
    lo, hi = cfg["open_band"]
    tr: Dict[str, Any] = {"mid": {s: str(qs[s]["mid"]) for s in SIDES}, "band": [str(lo), str(hi)]}
    if not all(lo <= qs[s]["mid"] <= hi for s in SIDES):
        return None, dict(tr, why="OUTSIDE_OPEN_BAND")
    px = {}
    for s in SIDES:
        px[s] = floor_cent(qs[s]["bid"] - CENT * cfg["open_ticks_below"])
        if px[s] < CENT or px[s] >= qs[s]["ask"]:
            return None, dict(tr, why="OPEN_PRICE_INVALID")
    fit = fit_pair(px, fee, cfg["pair_ceiling"])
    if fit is None:
        return None, dict(tr, why="OPEN_PAIR_CEILING")
    if fit != px:
        tr["shaded_for_pair_ceiling"] = {s: str(px[s]) for s in SIDES}
        px = fit
    tr.update(reference="BEST_BID", open_px={s: str(px[s]) for s in SIDES})
    return px, tr


def opening_prices_for(cfg: Mapping[str, Any], book: Any, fee: D = ZERO) -> Tuple[Optional[Dict[str, D]], Dict[str, Any]]:
    """The opening price rule in force: `opening_prices` (unchanged) unless L5_BTC5M_MH_OPEN_REF_BID=ON.
    PAIR_COST admission (default OFF): no fixed band -- every other check of the rule in force is unchanged."""
    if cfg.get("open_admission") == "PAIR_COST":
        cfg = dict(cfg, open_band=[ZERO, ONE])
    if cfg.get("open_ref_bid"):
        return opening_prices_bid(cfg, book, fee)
    return opening_prices(cfg, book, fee)


#: PAIR_COST admission's completion table (analysis/l5/btc5m/open_admission_v2, recorded 2026-12-10 23:20 ->
#: 12-11 07:00Z, 91 windows, THROUGH fill model, maker completion at the pair ceiling; SIMULATED/REPLAY):
#: (abs(UP mid - 0.5) upper edge, time-remaining lower edge s) -> (P(complete | a leg filled), E[one-leg loss $
#: per 0.50 shares]). Signed settled one-leg P&L, Beta(1,1) / one prior observation shrunk.
OPEN_EV_TABLE: Tuple[Tuple[D, int, D, D], ...] = (
    (D("0.10"), 240, D("0.88"), D("0.23")), (D("0.10"), 180, D("0.85"), D("0.23")),
    (D("0.10"), 120, D("0.80"), D("0.23")), (D("0.10"), 0, D("0.78"), D("0.22")),
    (D("0.20"), 240, D("0.86"), D("0.22")), (D("0.20"), 180, D("0.81"), D("0.24")),
    (D("0.20"), 120, D("0.81"), D("0.22")), (D("0.20"), 0, D("0.71"), D("0.16")),
    (D("0.30"), 240, D("0.82"), D("0.15")), (D("0.30"), 180, D("0.71"), D("0.17")),
    (D("0.30"), 120, D("0.80"), D("0.16")), (D("0.30"), 0, D("0.72"), D("0.13")),
    (D("0.50"), 240, D("0.75"), D("0.19")), (D("0.50"), 180, D("0.78"), D("0.09")),
    (D("0.50"), 120, D("0.60"), D("0.04")), (D("0.50"), 0, D("0.64"), D("0.04")))


def pair_cost_admit(cfg: Mapping[str, Any], book: Any, px: Mapping[str, D], fee: D,
                    remaining_s: Optional[D]) -> Tuple[bool, Dict[str, Any]]:
    """EV(complete) - P(one-leg) x one-leg loss > 0 for the fitted opening pair, per 0.50 shares (scale-free
    sign). Unknown time or book: refused."""
    qs = quotes(book)
    if qs is None or remaining_s is None:
        return False, {"why": "STATE_UNKNOWN"}
    sk = abs(qs[UP]["mid"] - D("0.5"))
    p_c, loss = D("0"), D("0.25")
    for edge, t_lo, pc, ll in OPEN_EV_TABLE:
        if sk <= edge and remaining_s >= t_lo:
            p_c, loss = pc, ll
            break
    pair = px[UP] + px[DOWN] + 2 * fee
    gain = (ONE - pair) * D("0.50")
    ev = p_c * gain - (ONE - p_c) * loss
    return ev > 0, {"skew": str(sk), "remaining_s": str(remaining_s), "p_complete": str(p_c),
                    "one_leg_loss": str(loss), "pair_all_in": str(pair), "ev_usd": str(ev.quantize(D("0.0001")))}


def opening(*, cfg: Mapping[str, Any], book: Any, risk_fn: RiskFn, fee: D = ZERO,
            remaining_s: Optional[D] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """The flat window's opening: one post-only BUY a side at `opening_prices`, at the largest quantity <=
    open_qty (cent grid) whose window worst case passes `risk_fn`; both or neither."""
    px, tr = opening_prices_for(cfg, book, fee)
    if px is None:
        return [], tr
    if cfg.get("open_admission") == "PAIR_COST":
        ok_, adoc = pair_cost_admit(cfg, book, px, fee, remaining_s)
        tr["pair_cost_admission"] = adoc
        if not ok_:
            return [], dict(tr, why="OPEN_PAIR_COST_EV")
    lo, hi = 1, int(cfg["open_qty"] / CENT)
    best, last = None, None
    while lo <= hi:
        mid = (lo + hi) // 2
        q = CENT * mid
        legs = [_leg(s, px[s], q, KIND_OPEN) for s in SIDES]
        ok, worst, det = risk_fn(legs)
        if ok:
            best, lo = (legs, worst), mid + 1
        else:
            last, hi = det, mid - 1
    if best is None:
        return [], dict(tr, why="OPEN_WINDOW_RISK", risk=last)
    tr.update(open_qty=str(best[0][0]["qty"]), worst_loss_usd=None if best[1] is None else str(best[1]))
    return best[0], tr


def candidates(*, cfg: Mapping[str, Any], book: Any, unmatched: Mapping[str, Any], open_px: Mapping[str, Any],
               covered: Mapping[str, D], fee: D) -> Tuple[List[Tuple[D, Dict[str, Any]]], Dict[str, Any]]:
    """Lone accumulation bids (value, leg) for the ladder mode. `covered`: shares already bid per side by legs
    that are kept regardless (the opening's own resting legs)."""
    qs = quotes(book)
    if qs is None:
        return [], {"why": "BOOK_UNREADABLE"}
    mode, cap = cfg["ladder_mode"], pair_cap(cfg)
    out: List[Tuple[D, Dict[str, Any]]] = []
    if mode == "OFF":
        return out, {"mode": mode}
    for s in SIDES:
        o = DOWN if s == UP else UP
        bid, bid_o = qs[s]["bid"], qs[o]["bid"]
        uq = unmatched[o]["qty"]
        avg_o = unmatched[o]["cost"] / uq if uq > 0 else None
        if mode in ("INVENTORY", "BOTH"):
            gap = (uq - covered.get(s, ZERO)).quantize(CENT, rounding=ROUND_DOWN)
            if avg_o is not None and gap >= MIN_QTY:
                px = min(floor_cent(cap - avg_o - fee), bid)
                if px >= CENT:
                    q = min(cfg["level_qty"], gap)
                    out.append(((ONE - px - fee - avg_o) * q, _leg(
                        s, px, q, KIND_COMPLETE, pair_ref="UNMATCHED_%s_AVG" % o, ref_px=str(avg_o),
                        pair_cost=str(px + fee + avg_o))))
            op = _dec(open_px.get(s))
            if unmatched[s]["qty"] < MIN_QTY and op is not None:
                px = min(op, bid)
                if px >= CENT and px + bid_o + 2 * fee <= cap:
                    q = cfg["level_qty"]
                    out.append(((ONE - px - bid_o - 2 * fee) * q, _leg(
                        s, px, q, KIND_REENTRY, pair_ref="%s_BID" % o, ref_px=str(bid_o),
                        pair_cost=str(px + bid_o + 2 * fee))))
        if mode in ("FIXED", "BOTH"):
            ref = avg_o if avg_o is not None else bid_o + fee
            for x in cfg["ladder"]:
                if x >= bid or x + fee + ref > cap:
                    continue
                q = cfg["level_qty"]
                out.append(((ONE - x - fee - ref) * q, _leg(
                    s, x, q, KIND_FIXED, pair_ref=("UNMATCHED_%s_AVG" % o) if avg_o is not None else "%s_BID" % o,
                    ref_px=str(ref), pair_cost=str(x + fee + ref))))
    return out, {"mode": mode}


def choose(*, cands: List[Tuple[D, Dict[str, Any]]], keep: List[Dict[str, Any]], slots: int,
           risk_fn: RiskFn) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Greedy: the admissible candidate with the most locked value per $ of ADDED worst-case window loss
    (every resting order filling on the losing side), re-checked on the whole outstanding set, until the
    slots or the admissible candidates run out. One bid per (side, price); one COMPLETE per side."""
    tr: Dict[str, Any] = {"considered": len(cands), "chosen": []}
    ok0, base, det0 = risk_fn(list(keep))
    tr["worst_loss_before_usd"] = None if base is None else str(base)
    if not ok0:
        tr["why"] = "KEPT_SET_OUTSIDE_LIMITS"
        tr["breach"] = det0
        return [], tr
    chosen: List[Dict[str, Any]] = []
    cands = list(cands)
    while cands and slots > 0:
        best = None
        for val, leg in cands:
            if val <= 0:
                continue
            ok, worst, _det = risk_fn(list(keep) + chosen + [leg])
            if not ok:
                continue
            d_ = max(CENT / 10, (worst or ZERO) - (base or ZERO))
            score = val / d_
            if best is None or score > best[0]:
                best = (score, val, leg, worst)
        if best is None:
            break
        score, val, leg, worst = best
        chosen.append(leg)
        slots -= 1
        base = worst
        tr["chosen"].append({"side": leg["side"], "price": str(leg["price"]), "qty": str(leg["qty"]),
                             "kind": leg["kind"], "pair_cost": leg.get("pair_cost"),
                             "locked_value_usd": str(val), "score": str(score.quantize(D("0.0001"))),
                             "worst_loss_after_usd": None if worst is None else str(worst)})
        cands = [(v, l_) for v, l_ in cands
                 if (l_["side"], l_["price"]) != (leg["side"], leg["price"])
                 and not (l_["kind"] == KIND_COMPLETE and leg["kind"] == KIND_COMPLETE
                          and l_["side"] == leg["side"])]
    tr["worst_loss_after_usd"] = None if base is None else str(base)
    return chosen, tr


def fallback_trigger(*, cfg: Mapping[str, Any], book: Any, light: str, resting_px: List[D],
                     elapsed_s: Optional[D]) -> Tuple[bool, Dict[str, Any]]:
    """Whether the missing light leg should now be bought as a taker (cost checks are separate):
    moved_ticks (light best bid above our highest resting light bid, in ticks) >= fb_move_ticks, OR elapsed
    since the heavy side's first fill >= fb_wait_s."""
    bids = side_bids(book)
    doc: Dict[str, Any] = {"elapsed_s": None if elapsed_s is None else str(elapsed_s),
                           "fb_move_ticks": cfg["fb_move_ticks"], "fb_wait_s": cfg["fb_wait_s"]}
    if bids is None:
        return False, dict(doc, why="BOOK_UNREADABLE")
    mv = None
    if resting_px:
        mv = int(((bids[light] - max(resting_px)) / CENT).to_integral_value(rounding=ROUND_FLOOR))
    doc.update(light_bid=str(bids[light]), resting_px=str(max(resting_px)) if resting_px else None,
               moved_ticks=mv)
    by_move = mv is not None and mv >= cfg["fb_move_ticks"]
    by_wait = elapsed_s is not None and elapsed_s >= D(cfg["fb_wait_s"])
    doc.update(by_move=by_move, by_wait=by_wait)
    return by_move or by_wait, doc


def _blocked(det: Any) -> str:
    """The first named reason in a risk_fn refusal, for CYCLE_BLOCKED:<why>."""
    if isinstance(det, (list, tuple)) and det:
        w = str(det[0])
        return "RETENTION" if w in ("RESERVE", "RETENTION") else w
    return str(det or "RISK")


def completion_due_by_time(cfg: Mapping[str, Any], t_in_window_s: Any) -> bool:
    """D's taker completion timing: fewer than tk_late_s seconds left in the 300 s window."""
    t = _dec(t_in_window_s)
    return t is not None and D("300") - t < D(cfg["tk_late_s"])


# ---------------------------------------------------------------- dynamic ladder-down (F1; default OFF)

DYN_LIMIT_KEYS = ("window_loss_usd", "unmatched_usd", "side_usd", "exposure_usd", "account_usd")
DYN_MAX_ORDERS = 12


def dyn_worst_case(inventory: Mapping[str, Any], orders: List[Mapping[str, Any]], fee: D,
                   limits: Mapping[str, Any], max_unmatched_qty: D) -> Tuple[bool, Dict[str, Any]]:
    """EVERY combination of `orders` [{side, price, qty}] filling (each 0 or fully) on the held `inventory`
    {qty: {side}, cost: {side} (all-in)}, each fill paying `fee` per share. Window loss (cost - min payoff),
    per-side cost, exposure (total cost) and imbalance (|UP - DOWN| shares) are linear or convex in the fill
    fractions, so their maxima over every partial fill are at the 2^n vertices enumerated here; unmatched cost
    is bounded above by max imbalance * the dearest all-in unit held or bid (conservative). Caps: window loss
    <= min(window_loss_usd, unmatched_usd) (the subset-risk floor discipline), unmatched <= unmatched_usd,
    per side <= side_usd, exposure <= exposure_usd, exposure <= account_usd (the caller's account headroom),
    imbalance <= min(max_unmatched_qty, unmatched_qty when given). Returns (ok, doc with DYN_* breaches)."""
    import itertools
    lim = {k: _dec(limits.get(k)) for k in DYN_LIMIT_KEYS}
    doc: Dict[str, Any] = {"n_orders": len(orders)}
    if any(v is None or v < 0 for v in lim.values()):
        return False, dict(doc, breach=["DYN_LIMITS_MISSING"])
    if len(orders) > DYN_MAX_ORDERS:
        return False, dict(doc, breach=["DYN_TOO_MANY_ORDERS"])
    imb_cap = max_unmatched_qty
    uq = _dec(limits.get("unmatched_qty"))
    if uq is not None:
        imb_cap = min(imb_cap, uq)
    Q0 = {s: _dec(inventory["qty"][s]) or ZERO for s in SIDES}
    C0 = {s: _dec(inventory["cost"][s]) or ZERO for s in SIDES}
    #: an order may state its own all-in fee per share (another mode's pending order); else `fee`
    os_ = [(o["side"], D(str(o["qty"])), D(str(o["price"])) + (_dec(o.get("fee_per_share")) if _dec(
        o.get("fee_per_share")) is not None else fee)) for o in orders]
    units = [C0[s] / Q0[s] for s in SIDES if Q0[s] > 0] + [u for _s, _q, u in os_]
    umax = max(units) if units else ZERO
    w = {"loss": None, "side": None, "exposure": None, "imbalance": None}
    for combo in itertools.product((0, 1), repeat=len(os_)):
        Q, C = dict(Q0), dict(C0)
        for (s, q, u), x in zip(os_, combo):
            if x:
                Q[s] += q
                C[s] += q * u
        tot = C[UP] + C[DOWN]
        m = {"loss": tot - min(Q[UP], Q[DOWN]), "side": max(C[UP], C[DOWN]), "exposure": tot,
             "imbalance": abs(Q[UP] - Q[DOWN])}
        for k, v in m.items():
            if w[k] is None or v > w[k]:
                w[k] = v
    unm = w["imbalance"] * umax
    br = []
    if w["loss"] > min(lim["window_loss_usd"], lim["unmatched_usd"]):
        br.append("DYN_WC_WINDOW_LOSS")
    if unm > lim["unmatched_usd"]:
        br.append("DYN_WC_UNMATCHED")
    if w["side"] > lim["side_usd"]:
        br.append("DYN_WC_PER_SIDE")
    if w["exposure"] > lim["exposure_usd"]:
        br.append("DYN_WC_EXPOSURE")
    if w["exposure"] > lim["account_usd"]:
        br.append("DYN_WC_ACCOUNT")
    if w["imbalance"] > imb_cap:
        br.append("DYN_IMBALANCE")
    doc.update(n_vertices=2 ** len(os_), worst={k: str(v) for k, v in w.items()}, worst_unmatched_usd=str(unm),
               imbalance_cap=str(imb_cap), breach=br)
    return not br, doc


def dyn_pre(cfg: Mapping[str, Any], book: Any, heavy: str, dyn_state: Optional[Mapping[str, Any]]
            ) -> Tuple[Optional[str], Dict[str, Any]]:
    """The dynamic add's state and ADVERSE-SELECTION gates (independent of the add's price and size):
    (None, doc) to proceed, else (DYN_* reason, doc). `dyn_state`: {now_s, inventory, limits,
    book_hist [(t_s, book)], fills [(t_s, side, qty)], pending_orders [{side, price, qty, fee_per_share}]
    (other outstanding orders, counted in the exhaustive worst case)} (window seconds)."""
    doc: Dict[str, Any] = {}
    if not isinstance(dyn_state, Mapping) or not isinstance(dyn_state.get("inventory"), Mapping):
        return "DYN_STATE_MISSING", doc
    lims = dyn_state.get("limits")
    if not isinstance(lims, Mapping) or any(_dec(lims.get(k)) is None for k in DYN_LIMIT_KEYS):
        return "DYN_LIMITS_MISSING", doc
    now = _dec(dyn_state.get("now_s"))
    qs = quotes(book)
    if now is None or qs is None:
        return "DYN_STATE_MISSING", doc
    win = D(cfg["ld_dynamic_adverse_window_s"])
    hist = []
    for row in dyn_state.get("book_hist") or []:
        try:
            t_, bk_ = row
        except (TypeError, ValueError):
            continue
        t_, q_ = _dec(t_), quotes(bk_)
        if t_ is not None and q_ is not None and now - win <= t_ <= now:
            hist.append((t_, q_[heavy]["bid"]))
    doc.update(window_s=str(win), samples=len(hist))
    if not hist or now - min(t_ for t_, _b in hist) < win / 2:
        return "DYN_HISTORY_SHORT", doc
    hi = max(b for _t, b in hist + [(now, qs[heavy]["bid"])])
    drop = int(((hi - qs[heavy]["bid"]) / CENT).to_integral_value(rounding=ROUND_FLOOR))
    doc.update(heavy_bid=str(qs[heavy]["bid"]), heavy_bid_high=str(hi), adverse_ticks=drop,
               adverse_ticks_max=cfg["ld_dynamic_adverse_ticks"])
    if drop > cfg["ld_dynamic_adverse_ticks"]:
        return "DYN_ADVERSE_MOVE", doc
    n = {s: 0 for s in SIDES}
    for row in dyn_state.get("fills") or []:
        try:
            t_, s_, q_ = row
        except (TypeError, ValueError):
            continue
        t_, q_ = _dec(t_), _dec(q_)
        if t_ is not None and q_ is not None and q_ > 0 and s_ in SIDES and now - win <= t_ <= now:
            n[s_] += 1
    light = DOWN if heavy == UP else UP
    doc.update(fills_heavy=n[heavy], fills_light=n[light], onesided_fills_max=cfg["ld_dynamic_onesided_fills"])
    if n[heavy] >= cfg["ld_dynamic_onesided_fills"] and n[light] == 0:
        return "DYN_ONE_SIDED_FLOW", doc
    return None, doc


def cycle_plan(*, cfg: Mapping[str, Any], book: Any, unmatched: Mapping[str, Any], covered: Mapping[str, D],
               fee: D, initiate_ok: bool, remaining_s: Optional[D], slots: int, risk_fn: RiskFn,
               keep: List[Dict[str, Any]], ld_adds: int = 0,
               heavy_lots: Optional[List[Tuple[D, D]]] = None, dyn_state: Optional[Mapping[str, Any]] = None,
               credited_reward_per_share: D = ZERO, no_same_side: Optional[str] = None
               ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """CYCLE mode: the wanted NEW legs beside `keep` (legs kept regardless), and the refused alternatives.

    BALANCED: an initiating pair (both or none). IMBALANCED (heavy side H holds U unmatched at FIFO avg a):
    completion rungs on the light side (total <= U - covered), and at most ONE LADDER-DOWN add on H at
    p = min(H best bid, a - ld_step ticks), sized cycle_qty or the largest that fits, only when ALL hold: before
    the cutoff with >= ld_min_remaining_s left; the completion target T = 1 - new avg - fee - min margin is within
    ld_max_reversal_ticks of the light side's best bid (completion plausibly reachable); and the whole
    outstanding set, every order filling on the losing side, stays inside every limit (`risk_fn`: window loss =
    min payoff incl. pending, unmatched, per side, exposure, retention). No initiating bid while U >= 0.01.

    DYNAMIC (param ld_dynamic, default OFF; OFF leaves this function's output unchanged): once ld_adds >=
    ld_max_adds, up to ld_dynamic_max_adds further adds, each through `dyn_pre` (state, history, adverse move,
    one-sided flow), the economics gate (avg improved; 1 - p - light bid - 2 fee [+ credited_reward_per_share,
    an explicit zero-default input] >= ld_dynamic_min_edge; pair <= pair_ceiling), `dyn_worst_case` (every
    outstanding-order fill combination inside every cap and the imbalance bound) and then `risk_fn`.
    `dyn_state` is supplied by the caller; without it every dynamic add is refused (DYN_STATE_MISSING).

    PAIR CEILING: `heavy_lots` is H's open FIFO lots [(left qty, all-in unit cost)], oldest first (the pair
    ledger's `open_lots[H]`; None = one lot at the avg a). Light-side bids fill highest price first and each
    filled share pairs the oldest open H share, so rung k (prices non-increasing) pairs H's shares in
    (sum of earlier rungs, sum through rung k + every kept light bid]; its price is capped so that the DEAREST
    lot in that interval + the rung + fee <= pair_ceiling. The kept light bids are counted at the far end
    (whichever order they fill in, no rung pairs a lot outside its interval)."""
    qs = quotes(book)
    tr: Dict[str, Any] = {"refused": []}
    if qs is None:
        return [], dict(tr, state=None, blocked="CYCLE_BLOCKED:BOOK")
    heavy = [s for s in SIDES if unmatched[s]["qty"] >= MIN_QTY]
    if not heavy:
        tr["state"] = "BALANCED"
        if not initiate_ok:
            return [], dict(tr, blocked="CYCLE_BLOCKED:CUTOFF")
        if slots < 2:
            return [], dict(tr, blocked="CYCLE_BLOCKED:SLOTS")
        legs = []
        for s in SIDES:
            px = qs[s]["bid"] - CENT * cfg["init_ticks"]
            if px < CENT or px >= qs[s]["ask"]:
                return [], dict(tr, blocked="CYCLE_BLOCKED:BOOK")
            legs.append(_leg(s, px, cfg["cycle_qty"], KIND_INIT))
        fit = fit_pair({l_["side"]: l_["price"] for l_ in legs}, fee, cfg["pair_ceiling"])
        if fit is None:
            return [], dict(tr, blocked="CYCLE_BLOCKED:PAIR_CEILING")
        if any(fit[l_["side"]] != l_["price"] for l_ in legs):
            tr["init_shaded_for_pair_ceiling"] = {l_["side"]: str(l_["price"]) for l_ in legs}
            legs = [dict(l_, price=fit[l_["side"]]) for l_ in legs]
        for l_ in legs:
            l_["pair_cost"] = str(fit[UP] + fit[DOWN] + 2 * fee)
        ok, worst, det = risk_fn(list(keep) + legs)
        tr["init"] = {"px": {l_["side"]: str(l_["price"]) for l_ in legs}, "qty": str(cfg["cycle_qty"]),
                      "worst_loss_usd": None if worst is None else str(worst)}
        if not ok:
            return [], dict(tr, blocked="CYCLE_BLOCKED:%s" % _blocked(det), breach=det)
        return legs, tr
    h = heavy[0]
    lt = DOWN if h == UP else UP
    U = unmatched[h]["qty"]
    a = unmatched[h]["cost"] / U
    tr.update(state="IMBALANCED", heavy=h, light=lt, unmatched_qty=str(U), unmatched_avg=str(a),
              no_new_initiation="UNMATCHED_HELD")
    ld_time = initiate_ok and remaining_s is not None and remaining_s >= D(cfg["ld_min_remaining_s"])
    mx = cfg.get("ld_max_adds")
    tr["ld_adds"] = int(ld_adds)
    tr["ld_max_adds"] = mx
    dyn_add = False
    if no_same_side:
        #: OPENING STATE MACHINE (default OFF; None = unchanged): no same-side add before the opening completes
        ld_time = False
        tr["refused"].append({"action": "LADDER_DOWN", "why": no_same_side})
    elif not ld_time:
        tr["refused"].append({"action": "LADDER_DOWN", "why": "CUTOFF_OR_REMAINING_TIME"})
    elif mx is not None and ld_adds >= mx and cfg.get("ld_dynamic") \
            and ld_adds < mx + cfg["ld_dynamic_max_adds"]:
        #: DYNAMIC add (F1, default OFF): beyond ld_max_adds only through every DYN gate
        dyn_add = True
        why0, ddoc = dyn_pre(cfg, book, h, dyn_state)
        tr["ld_dynamic"] = dict(ddoc, add_index=int(ld_adds) + 1,
                                max_adds_total=mx + cfg["ld_dynamic_max_adds"])
        if why0:
            ld_time = False
            tr["ld_dynamic"]["why"] = why0
            tr["refused"].append({"action": "LADDER_DOWN_DYN", "why": why0})
    elif mx is not None and ld_adds >= mx:
        ld_time = False
        tr["refused"].append({"action": "LADDER_DOWN", "why": "LD_MAX_ADDS"})
        tr["blocked"] = "CYCLE_BLOCKED:LD_MAX_ADDS"
        if cfg.get("ld_dynamic"):
            tr["refused"].append({"action": "LADDER_DOWN_DYN", "why": "DYN_MAX_ADDS"})
    rung_slots = max(0, slots - (1 if ld_time and slots >= 2 else 0))
    left = (U - covered.get(lt, ZERO)).quantize(CENT, rounding=ROUND_DOWN)
    lots = list(heavy_lots) if heavy_lots else [(U, a)]
    ceil_ = cfg["pair_ceiling"]
    relief_ceil = cfg.get("completion_ceiling", ceil_)
    kept_lt = covered.get(lt, ZERO)
    kept_px = {D(str(k_["price"])) for k_ in keep if k_.get("side") == lt and k_.get("price") is not None}
    #: provisional prices from the margins alone fix the rung count and sizes (one rung per distinct price)
    prov = []
    for m in cfg["rung_margins"]:
        px = min(qs[lt]["bid"], floor_cent(ONE - a - fee - m))
        if px >= CENT and px not in [p_ for p_, _m in prov]:
            prov.append((px, m))
    prov = prov[:rung_slots]
    legs: List[Dict[str, Any]] = []
    if left < MIN_QTY:
        tr["rungs_note"] = "GAP_COVERED"
    elif not prov:
        tr["refused"].append({"action": "RUNGS", "why": "SLOTS" if rung_slots <= 0 else "RUNG_PRICE"})
    else:
        n = len(prov)
        per = (left / n).quantize(CENT, rounding=ROUND_DOWN)
        qtys = [per] * n
        qtys[0] += left - per * n
        lo, prev = ZERO, None
        for (px, m), q in zip(prov, qtys):
            if q < MIN_QTY:
                continue
            dear = seg_max(lots, lo, lo + q + kept_lt)
            dear = a if dear is None else dear
            cpx = floor_cent(ceil_ - fee - dear)
            fpx = min(px, cpx) if prev is None else min(px, cpx, prev)
            rung_ceil, relief = ceil_, None
            if prev is None and relief_ceil > ceil_ and qs[lt]["bid"] > fpx:
                #: EXPOSURE-REDUCING RELIEF (top rung only): the preferred <= pair_ceiling price sits below the
                #: light touch (the market moved away; the 0.96 rung is not at the touch). Raise the top rung
                #: to the touch, capped so the dearest lot it pairs + rung + fee <= completion_ceiling: it only
                #: pairs existing unmatched shares (qty <= U - covered), stays a post-only bid at or below the
                #: best bid, and still locks >= 1 - completion_ceiling per pair after fees.
                rpx = min(qs[lt]["bid"], floor_cent(relief_ceil - fee - dear))
                if rpx > fpx:
                    relief = {"preferred_px": str(fpx), "relief_px": str(rpx), "light_bid": str(qs[lt]["bid"]),
                              "pair_cost": str(rpx + fee + dear), "completion_ceiling": str(relief_ceil)}
                    fpx, rung_ceil = rpx, relief_ceil
            #: never at a kept light bid's price (one order per (side, price)): one cent below it, cheaper
            while fpx in kept_px:
                fpx -= CENT
            lo += q
            if fpx < CENT:
                tr["refused"].append({"action": "RUNG@%s" % px, "why": "PAIR_CEILING"})
                break
            if legs and legs[-1]["price"] == fpx:
                #: same price after the ceiling: one order (its interval is the union, its price fits both)
                legs[-1] = dict(legs[-1], qty=legs[-1]["qty"] + q,
                                pair_cost=str(fpx + fee + max(dear, D(legs[-1]["pair_ref_dearest"]))),
                                pair_ref_dearest=str(max(dear, D(legs[-1]["pair_ref_dearest"]))))
            else:
                legs.append(_leg(lt, fpx, q, KIND_RUNG, margin=str(m), pair_cost=str(fpx + fee + dear),
                                 pair_ref_dearest=str(dear), pair_ceiling=str(rung_ceil),
                                 ceiling_bound=fpx < px, **({"relief": True} if relief else {})))
                if relief:
                    tr["relief"] = relief
            prev = fpx
        #: rungs only REDUCE the window's worst case; still re-checked, dropping the deepest first
        while legs:
            ok, worst, det = risk_fn(list(keep) + legs)
            if ok:
                break
            tr["refused"].append({"action": "RUNG@%s" % legs[-1]["price"], "why": _blocked(det)})
            legs = legs[:-1]
    tr["rungs"] = [{"price": str(l_["price"]), "qty": str(l_["qty"]), "margin": l_["margin"],
                    "pair_cost": l_.get("pair_cost"), "ceiling_bound": l_.get("ceiling_bound")} for l_ in legs]
    tr["pair_ceiling"] = str(ceil_)
    tr["completion_ceiling"] = str(relief_ceil)
    if ld_time and slots - len(legs) >= 1:
        p = min(qs[h]["bid"], floor_cent(a - CENT * cfg["ld_step"]))
        if p < CENT:
            tr["refused"].append({"action": "LADDER_DOWN", "why": "PRICE_BELOW_TICK"})
        else:
            m_min = cfg["rung_margins"][0]
            best, why = None, None
            q = cfg["cycle_qty"]
            if dyn_add:
                #: marginal settlement value per added share if completed at the light touch, net of both
                #: fees; a reward counts only as an explicit, already-credited input (default 0)
                lb = qs[lt]["bid"]
                rw = _dec(credited_reward_per_share) or ZERO
                pair_c = p + fee + lb + fee
                edge = ONE - pair_c + max(ZERO, rw)
                tr["ld_dynamic"].update(price=str(p), light_bid=str(lb), pair_cost_at_touch=str(pair_c),
                                        marginal_edge=str(edge), min_edge=str(cfg["ld_dynamic_min_edge"]),
                                        credited_reward_per_share=str(rw))
                if p + fee >= a:
                    why, q = "DYN_AVG_NOT_IMPROVED", ZERO
                elif pair_c > cfg["pair_ceiling"] or edge < cfg["ld_dynamic_min_edge"]:
                    why, q = "DYN_ECONOMICS", ZERO
            while q >= MIN_QTY:
                new_avg = (U * a + q * (p + fee)) / (U + q)
                target = min(ONE - m_min, cfg["pair_ceiling"]) - new_avg - fee
                if qs[lt]["bid"] - target > CENT * cfg["ld_max_reversal_ticks"]:
                    why = "COMPLETION_UNREACHABLE"
                else:
                    ld = _leg(h, p, q, KIND_LADDER_DOWN, new_unmatched_avg=str(new_avg.quantize(D("0.0001"))),
                              completion_target=str(floor_cent(target)))
                    dok = True
                    if dyn_add:
                        ld["dynamic"] = True
                        dok, wdoc = dyn_worst_case(dyn_state["inventory"], list(keep) + legs + [ld] + list(
                                                       dyn_state.get("pending_orders") or []), fee,
                                                   dyn_state["limits"], cfg["ld_dynamic_max_unmatched_qty"])
                        tr["ld_dynamic"]["worst_case@%s" % q] = wdoc
                        if not dok:
                            why = wdoc["breach"][0]
                    if dok:
                        ok, _w, det = risk_fn(list(keep) + legs + [ld])
                        if ok:
                            best = ld
                            break
                        why = _blocked(det)
                q = (q / 2).quantize(CENT, rounding=ROUND_DOWN)
            if best is not None:
                legs.append(best)
                tr["ladder_down"] = {"price": str(p), "qty": str(best["qty"]),
                                     "new_unmatched_avg": best["new_unmatched_avg"],
                                     "completion_target": best["completion_target"]}
                if dyn_add:
                    tr["ladder_down"]["dynamic"] = True
            elif dyn_add:
                tr["ld_dynamic"]["why"] = why
                tr["refused"].append({"action": "LADDER_DOWN_DYN@%s" % p, "why": why})
            else:
                tr["refused"].append({"action": "LADDER_DOWN@%s" % p, "why": why})
    elif ld_time:
        tr["refused"].append({"action": "LADDER_DOWN", "why": "SLOTS"})
        if dyn_add:
            tr["ld_dynamic"]["why"] = "SLOTS"
    return legs, tr


# ---------------------------------------------------------------- subsequent-cycle taker fallback (default OFF)

TakerRiskFn = Callable[[List[Tuple[str, D, D, D]]], Tuple[bool, Any]]


#: the per-qty checks in the order they are applied (a refusal's rank = how far that qty got)
_CT_STAGES = ("INSUFFICIENT_HAIRCUT_DEPTH", "DEPTH_BEYOND_SLIPPAGE", "PAIR_ABOVE_CEILING_ALL_IN",
              "ORDER_LOSS_ABOVE_MAX", "WOULD_INCREASE_EXPOSURE", "CAMPAIGN_LOSS_ROOM", "WINDOW_NOTIONAL_ROOM",
              "CAMPAIGN_NOTIONAL_ROOM", "NO_WORST_CASE_IMPROVEMENT", "WINDOW_RISK")


def _ct_worst(qty: Mapping[str, D], cost: Mapping[str, D], pending: List[Tuple[str, D, D]]) -> D:
    """The window's worst-case settlement payoff: per outcome, held qty of the winner - everything paid, with
    every resting order on the LOSING side filling at its price (a winning-side fill below 1 only adds)."""
    paid = cost[UP] + cost[DOWN]
    return min(qty[s] - paid - sum((q * p for side, q, p in pending if side != s), ZERO) for s in SIDES)


def cycle_taker_plan(*, cfg: Mapping[str, Any], book: Any, qty: Mapping[str, D], cost: Mapping[str, D],
                     heavy_lots: Optional[List[Tuple[D, D]]], light_resting_px: List[D],
                     pending: List[Tuple[str, D, D]], exposure_age_s: Optional[D], coef: D,
                     window_orders: int, window_notional_usd: D, campaign_notional_usd: D,
                     campaign_loss_usd: D, haircut: D = D("0.25"),
                     risk_fn: Optional[TakerRiskFn] = None) -> Dict[str, Any]:
    """The subsequent-cycle taker fallback's decision: one exposure-REDUCING limit BUY of the light side, or a
    refusal with its reason. Pure. `qty` / `cost`: filled inventory per side (cost all-in incl. fees);
    `heavy_lots`: the heavy side's open FIFO lots [(left, unit all-in)], oldest first (None = one lot at the
    unmatched avg); `light_resting_px`: prices of our resting light-side bids (withdrawn before any send);
    `pending`: the OTHER resting orders of ours (side, remaining qty, price) that stay; `exposure_age_s`: how long
    the current unmatched exposure has existed (window seconds since its oldest open heavy lot first filled);
    `coef`: the cost check's fee coefficient; the counters: what earlier TAKER_CYCLE_COMPLETE orders of this
    window / of the whole ledger were charged at submission. `risk_fn((side, qty, limit, fee))` is the
    executor's whole-outstanding-set window-limit check (None: skipped, pure tests).

    Returns {ok, why, legs: [(side, qty, limit, fee)], ...the inputs and the priced figures}. The largest qty
    on the cent grid <= min(ct_max_qty, unmatched gap) passing EVERY check is chosen; `why` is the BINDING
    refusal (the furthest check any qty reached) and `why_at_max` the refusal at the largest qty."""
    from src import l5_btc5m_taker_open as TO
    doc: Dict[str, Any] = {"reason": CYCLE_TAKER_REASON}

    def no(why: str, **kw: Any) -> Dict[str, Any]:
        return dict(doc, ok=False, why=why, **kw)

    qs = quotes(book)
    if qs is None:
        return no("BOOK_UNREADABLE")
    gapq = qty[UP] - qty[DOWN]
    if abs(gapq) < MIN_QTY:
        return no("BALANCED")
    h = UP if gapq > 0 else DOWN
    lt = DOWN if h == UP else UP
    gap = abs(gapq).quantize(CENT, rounding=ROUND_DOWN)
    U = qty[h] - qty[lt]
    a = None
    lots = list(heavy_lots) if heavy_lots else None
    if lots is None:
        #: one lot at the heavy side's unmatched average (FIFO-free fallback for the pure tests)
        a = cost[h] / qty[h] if qty[h] > 0 else ZERO
        lots = [(U, a)]
    ceiling = min(CYCLE_TAKER_HARD_CEILING, cfg.get("completion_ceiling", cfg["pair_ceiling"]))
    light_bid = qs[lt]["bid"]
    doc.update(heavy=h, light=lt, gap=str(gap), light_bid=str(light_bid), pair_ceiling_all_in=str(ceiling),
               exposure_age_s=None if exposure_age_s is None else str(exposure_age_s),
               light_resting_px=[str(p) for p in light_resting_px], fee_coef=str(coef),
               counters={"window_orders": int(window_orders), "window_notional_usd": str(window_notional_usd),
                         "campaign_notional_usd": str(campaign_notional_usd),
                         "campaign_loss_usd": str(campaign_loss_usd)})
    if gap < MIN_QTY:
        return no("GAP_BELOW_MIN")
    if window_orders >= cfg["ct_max_window_orders"]:
        return no("WINDOW_MAX_ORDERS", limit=cfg["ct_max_window_orders"])
    #: MAKER FIRST: the maker completion must have had its dwell and be off the touch
    if exposure_age_s is None or exposure_age_s < D(cfg["ct_min_dwell_s"]):
        return no("MAKER_DWELL", min_dwell_s=cfg["ct_min_dwell_s"])
    if light_resting_px and cfg["ct_off_touch_ticks"] > 0:
        off = int(((light_bid - max(light_resting_px)) / CENT).to_integral_value(rounding=ROUND_FLOOR))
        doc["off_touch_ticks"] = off
        if off < cfg["ct_off_touch_ticks"]:
            return no("MAKER_AT_TOUCH", min_off_touch_ticks=cfg["ct_off_touch_ticks"])
    lv = TO.offers(lt, book)
    if not lv:
        return no("BOOK_UNREADABLE")
    best_ask = min(p for p, _s in lv)
    lim_max = min(best_ask + CENT * cfg["ct_max_slip_ticks"], D("0.99"))
    doc.update(best_ask=str(best_ask), limit_max=str(lim_max), max_slip_ticks=cfg["ct_max_slip_ticks"])
    worst_before = _ct_worst(qty, cost, pending)
    doc["worst_before_usd"] = str(worst_before)
    w_room = cfg["ct_max_window_notional_usd"] - window_notional_usd
    c_room = cfg["ct_max_campaign_notional_usd"] - campaign_notional_usd
    l_room = cfg["ct_max_campaign_loss_usd"] - campaign_loss_usd

    def at(q: D) -> Dict[str, Any]:
        d: Dict[str, Any] = {"qty": str(q)}
        w = TO.walk(lv, q, haircut)
        if w is None:
            return dict(d, why="INSUFFICIENT_HAIRCUT_DEPTH")
        d.update(walk_top=str(w["top"]), vwap=str(w["vwap"]))
        if w["top"] > lim_max:
            return dict(d, why="DEPTH_BEYOND_SLIPPAGE")
        dear = seg_max(lots, ZERO, q)
        dear = (a if a is not None else lots[0][1]) if dear is None else dear
        d["pair_ref_dearest"] = str(dear)
        #: the HIGHEST limit in [walk top, best ask + slip] whose all-in pair and order loss both pass (more
        #: room to fill, never beyond either bound)
        lim, fee, pair, loss = lim_max, ZERO, ZERO, ZERO
        while lim >= w["top"]:
            fee = TO.worst_fee(w["vwap"], lim, q, coef)
            pair = dear + lim + fee / q
            loss = q * (lim - light_bid) + fee
            if pair <= ceiling and loss <= cfg["ct_max_order_loss_usd"]:
                break
            lim -= CENT
        if lim < w["top"]:
            #: refused at the cheapest limit that still clears the depth
            d.update(limit=str(w["top"]), fee=str(fee), pair_all_in=str(pair.quantize(D("0.0001"))),
                     order_loss_usd=str(loss))
            return dict(d, why="PAIR_ABOVE_CEILING_ALL_IN" if pair > ceiling else "ORDER_LOSS_ABOVE_MAX")
        notional = q * lim + fee
        qa = dict(qty)
        ca = dict(cost)
        qa[lt] = qa[lt] + q
        ca[lt] = ca[lt] + notional
        worst_after = _ct_worst(qa, ca, pending)
        d.update(limit=str(lim), fee=str(fee), pair_all_in=str(pair.quantize(D("0.0001"))),
                 notional_usd=str(notional), order_loss_usd=str(loss), worst_after_usd=str(worst_after),
                 slip_ticks=int(((lim - best_ask) / CENT).to_integral_value()))
        if q > qty[h] - qty[lt]:
            return dict(d, why="WOULD_INCREASE_EXPOSURE")
        if loss > l_room:
            return dict(d, why="CAMPAIGN_LOSS_ROOM")
        if notional > w_room:
            return dict(d, why="WINDOW_NOTIONAL_ROOM")
        if notional > c_room:
            return dict(d, why="CAMPAIGN_NOTIONAL_ROOM")
        if not worst_after > worst_before:
            return dict(d, why="NO_WORST_CASE_IMPROVEMENT")
        if risk_fn is not None:
            rk, rdet = risk_fn([(lt, q, lim, fee)])
            if not rk:
                return dict(d, why="WINDOW_RISK", risk=rdet)
        return dict(d, why=None, legs=[(lt, q, lim, fee)])

    qmax = min(cfg["ct_max_qty"], gap)
    n = int(qmax / CENT)
    first, deep = None, None
    for i in range(n, 0, -1):
        r = at(CENT * i)
        if r["why"] is None:
            legs = r.pop("legs")
            doc.update(r)
            return dict(doc, ok=True, why=None, legs=legs, why_at_max=None if first is None else first["why"])
        first = first or r
        if deep is None or _CT_STAGES.index(r["why"]) > _CT_STAGES.index(deep["why"]):
            deep = r
    if deep is None:
        return no("QTY_BELOW_MIN")
    #: the refusal reported is the BINDING one: the furthest check any qty reached
    return dict(doc, ok=False, why=deep["why"], why_at_max=first["why"], at_binding=deep, at_max=first)


# ---------------------------------------------------------------- opening candidate (2026-12-16; every switch
# default OFF; pure). Used by the executor for EVERY controller's opening (M on or off), not only M's.
#
#   L5_BTC5M_OPEN_MIN_DELAY_S       seconds, 0..30 (unset / 0 = off). No order that STARTS a window's inventory
#                                   (flat, nothing of ours open in the market) is placed by a step that began
#                                   before window start + this. A deliberate hold; open_by_s and every other
#                                   cutoff are untouched (they are never shifted by it).
#   L5_BTC5M_OPEN_MAX_SPREAD_TICKS  integer 1..20 (unset = off). Such an order is placed only by a step whose
#                                   pricing book is fresh and whose spread (ask - bid, ticks; the DOWN book is the
#                                   UP book's complement, so both sides share it) is <= this; else the opening
#                                   is re-evaluated on the next step, until the controller's own opening cutoff.
#   L5_BTC5M_OPEN_MAX_BOOK_AGE_S    seconds, 0.2..3.0; the freshness bound of the spread gate (only read with
#                                   it). Unset: 3.0, the bound a crossing order's book already has to meet.
#   L5_BTC5M_OPEN_BOOK_QUIET_CONFIRM exact "ON" (only read with the spread gate): a QUIET but healthy stream (no
#                                   frame within the bound, yet connected, no gap, last frame within the 2.0 s
#                                   every maker price already needs) counts as fresh when the public record read
#                                   in the same step, itself within the bound, shows the same best bid and ask.
#                                   Off: a frame within the bound, or the opening is held. See `book_freshness`.
#   L5_BTC5M_FB_FAST_CANCEL_CONFIRM exact "ON": in the opening taker recovery, a light-leg cancel that a later
#                                   step's exact-id read CONFIRMS terminal is re-evaluated in that same step
#                                   (one re-entry on re-derived state) instead of the next one.
#   L5_BTC5M_OPEN_ATTRIBUTION       exact "ON": the STEP record's `open_attr` (log only) without any gate.
#   L5_BTC5M_OPEN_PATIENT_WAIT_S    integer 1..90 (unset / 0 = off = today). PATIENT MAKER for the opening's
#                                   missing leg. After the first opening fill: (a) the opening taker recovery's
#                                   wait is max(its own configured wait fb_wait_s / _WW_OPEN_TAKER_WAIT_S, THIS)
#                                   seconds since that fill -- the switch can only make the taker LATER, never
#                                   earlier; nothing else of the recovery changes -- and (b) while that taker
#                                   recovery can still come (enabled and valid, before its deadline, an order
#                                   left) and before the controller's late completion (late_from_s), until it has
#                                   elapsed the missing leg's resting opening bid is never re-priced UPWARD: it
#                                   keeps its original price and queue position -- unless the missing side's best
#                                   bid already stands the recovery's move ticks above its value at the first fill
#                                   (a genuine post-fill move releases the hold, as it releases the taker). A
#                                   lower re-price, a withdrawal with no replacement, every cutoff and every
#                                   unwind are untouched. First-fill time unknown: nothing is held.
#   L5_BTC5M_OPEN_MOVE_FROM_FILL    exact "ON". The recovery's MOVE condition (unchanged tick count) measures the
#                                   missing side's best bid against its best bid in the step that first observed
#                                   the first fill (fresh book; stamped once per window on the opening's rows) -- the market's movement
#                                   AFTER the fill -- instead of against our resting bid (M) / the best bid when the
#                                   opening was placed (seed). No such reference (stale or unreadable book then, a
#                                   restart since): NO early trigger; the wait alone decides. Never the old rule.
#                                   With either of the two set, M's rapid recovery (cross at once on a fill) is off.
# A value that is set but unreadable or out of range is OFF (behaviour unchanged) and named in `invalid`.
OPEN_MIN_DELAY_ENV = "L5_BTC5M_OPEN_MIN_DELAY_S"
OPEN_MAX_SPREAD_ENV = "L5_BTC5M_OPEN_MAX_SPREAD_TICKS"
OPEN_MAX_BOOK_AGE_ENV = "L5_BTC5M_OPEN_MAX_BOOK_AGE_S"
FB_FAST_CONFIRM_ENV = "L5_BTC5M_FB_FAST_CANCEL_CONFIRM"
OPEN_ATTRIBUTION_ENV = "L5_BTC5M_OPEN_ATTRIBUTION"
OPEN_PATIENT_WAIT_ENV = "L5_BTC5M_OPEN_PATIENT_WAIT_S"
OPEN_MOVE_FROM_FILL_ENV = "L5_BTC5M_OPEN_MOVE_FROM_FILL"
#: exact "ON" (default off; only read with the spread gate): see `book_freshness`
OPEN_BOOK_QUIET_CONFIRM_ENV = "L5_BTC5M_OPEN_BOOK_QUIET_CONFIRM"
#: a quiet stream is never confirmed past this last-frame age: the bound every maker price already has to meet
#: (SAFE.AUTH_PRICING_MAX_STREAM_AGE_S; a test pins the two together)
OPEN_BOOK_QUIET_MAX_AGE_S = D("2.0")
OPEN_PATIENT_WAIT_MAX_S = 90
OPEN_MIN_DELAY_MAX_S = D("30")
OPEN_MAX_SPREAD_RANGE = (1, 20)
OPEN_BOOK_AGE_RANGE = (D("0.2"), D("3.0"))
OPEN_BOOK_AGE_DEFAULT_S = D("3.0")
HELD_MIN_DELAY, HELD_SPREAD, HELD_STALE = "OPEN_HELD:MIN_DELAY", "OPEN_HELD:SPREAD_WIDE", "OPEN_HELD:BOOK_STALE"
HELD_BOOK, HELD_TIME = "OPEN_HELD:BOOK_UNREADABLE", "OPEN_HELD:TIME_UNREADABLE"


def _ascii_int(raw: Any) -> Optional[int]:
    """A non-negative integer written in ASCII digits only, else None. (`str.isdigit` alone also accepts
    superscripts, which `int` rejects by raising, and other scripts' digits, which it silently accepts.)"""
    raw = raw if isinstance(raw, str) else ""
    if not raw or not raw.isascii() or not raw.isdigit() or len(raw) > 6:
        return None
    return int(raw)


def _ascii_dec(raw: Any) -> Optional[D]:
    """`_dec` of an ASCII-only string (Decimal itself accepts other scripts' digits), else None."""
    if not isinstance(raw, str) or not raw.isascii():
        return None
    return _dec(raw)


def fb_fast_confirm_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(FB_FAST_CONFIRM_ENV) or "") == "ON"


def open_attribution_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(OPEN_ATTRIBUTION_ENV) or "") == "ON"


def open_patient_wait_s(env: Optional[Mapping[str, str]] = None) -> Optional[int]:
    """The patient wait in whole seconds, or None (unset, unreadable or out of 0..90 = today's behaviour)."""
    env = os.environ if env is None else env
    raw = (env.get(OPEN_PATIENT_WAIT_ENV) or "").strip()
    v = _ascii_int(raw)
    #: 0 is OFF (as unset): the switch can only ADD patience
    if v is None or not 1 <= v <= OPEN_PATIENT_WAIT_MAX_S:
        return None
    return v


def open_move_from_fill_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(OPEN_MOVE_FROM_FILL_ENV) or "") == "ON"


#   L5_BTC5M_EARLY_RECOVERY         exact "ON" (default off). EARLY RECOVERY of a stranded opening: once one
#                                   opening leg has filled and the other has not, the opening taker recovery's
#                                   trigger (fb_wait_s / fb_move_ticks) is also met while the time since that
#                                   first fill is in [delay, delay + EARLY_RECOVERY_WINDOW_S) AND the light side has
#                                   moved ADVERSELY by >= move ticks (the trigger's own `moved_ticks`: light best
#                                   bid above the light reference, the fb_move_ticks basis), i.e. evidence the
#                                   maker leg is being lost -- time alone never fires it. It ONLY opens the
#                                   trigger: the cross still needs the unchanged plan (fresh book, haircut depth,
#                                   venue fee rounding, pair cap / all-in ceiling, per-contract and cumulative
#                                   loss allowance, window risk, shared reservation) and the exact-id withdrawal
#                                   of the resting light leg confirmed terminal first. No limit changes. Off when
#                                   L5_BTC5M_OPEN_PATIENT_WAIT_S is set (that switch promises "never earlier").
#   L5_BTC5M_EARLY_RECOVERY_DELAY_S integer 0..10 (unset = 0 = immediate: the step that first sees the fill).
#                                   Unreadable / out of range: the early recovery is OFF.
#   L5_BTC5M_EARLY_RECOVERY_MOVE_TICKS integer 1..20 (unset = EARLY_RECOVERY_MOVE_DEFAULT = 6). Unreadable /
#                                   out of range: OFF.
EARLY_RECOVERY_ENV = "L5_BTC5M_EARLY_RECOVERY"
EARLY_RECOVERY_DELAY_ENV = "L5_BTC5M_EARLY_RECOVERY_DELAY_S"
EARLY_RECOVERY_DELAY_MAX_S = 10
EARLY_RECOVERY_MOVE_ENV = "L5_BTC5M_EARLY_RECOVERY_MOVE_TICKS"
#: above the ~4-tick seed offset a normal first fill implies (the light bid rises by about the heavy side's
#: offset when the heavy maker fills at the touch); below the 8 ticks seen at 19:20Z fill+0.03 s
EARLY_RECOVERY_MOVE_DEFAULT = 6
#: how long after `delay` the early trigger stays open; afterwards only the patient trigger
EARLY_RECOVERY_WINDOW_S = 10


def early_recovery_cfg(env: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, int]]:
    """None = off (today). Else {delay_s, window_s}."""
    env = os.environ if env is None else env
    if (env.get(EARLY_RECOVERY_ENV) or "") != "ON":
        return None
    raw = (env.get(EARLY_RECOVERY_DELAY_ENV) or "").strip()
    d = 0 if not raw else _ascii_int(raw)
    if d is None or not 0 <= d <= EARLY_RECOVERY_DELAY_MAX_S:
        return None
    raw = (env.get(EARLY_RECOVERY_MOVE_ENV) or "").strip()
    m = EARLY_RECOVERY_MOVE_DEFAULT if not raw else _ascii_int(raw)
    if m is None or not 1 <= m <= 20:
        return None
    return {"delay_s": d, "window_s": EARLY_RECOVERY_WINDOW_S, "move_ticks": m}


def early_trigger(ecfg: Optional[Mapping[str, int]], elapsed_s: Any, moved_ticks: Any) -> bool:
    """Is the early trigger open at `elapsed_s` since the first opening fill, with the light side moved
    `moved_ticks` against us (`fallback_trigger`'s doc)? Unknown elapsed or move: False. A slightly negative
    elapsed (step clock vs fill stamp, e.g. -0.02 s at 15:15Z) counts as 0."""
    el = _dec(elapsed_s)
    if ecfg is None or el is None or not isinstance(moved_ticks, int) or isinstance(moved_ticks, bool):
        return False
    if moved_ticks < ecfg["move_ticks"]:
        return False
    el = max(el, D(0))
    return D(ecfg["delay_s"]) <= el < D(ecfg["delay_s"] + ecfg["window_s"])


#   L5_BTC5M_PIVOT_TRIGGER          exact "ON" (default off). WIN-WIN PIVOT of a one-legged opening: the opening
#                                   taker recovery's trigger also opens as soon as the missing leg's resting
#                                   maker bid is no longer at the touch (light best bid >= 1 tick above it, the
#                                   same `moved_ticks` `fallback_trigger` reports), instead of only after
#                                   fb_wait_s / fb_move_ticks. Evidence 2026-12-18 05:30Z: DOWN 1@0.75 filled at
#                                   t 7.7 s with UP ask 0.26 (plan ok: all-in 1.031, loss 0.031/ct) but the
#                                   trigger waited (moved 5 < 20, early 6); by t 19 s the plan exceeded 0.08/ct and
#                                   the window settled -0.75. Opens the trigger ONLY: every cost check (loss per
#                                   contract, pair all-in ceiling, open-loss allowance), reservation, risk and
#                                   exact-id cancel check is unchanged, so no taker limit is widened. Not read
#                                   while the patient maker (OPEN_PATIENT_WAIT_S) is set: patience wins.
PIVOT_TRIGGER_ENV = "L5_BTC5M_PIVOT_TRIGGER"


def pivot_trigger_on(env: Optional[Mapping[str, str]] = None) -> bool:
    return ((os.environ if env is None else env).get(PIVOT_TRIGGER_ENV) or "") == "ON"


def pivot_min_ticks(env: Optional[Mapping[str, str]] = None) -> int:
    """Ticks behind the touch that count as "lost the touch". With the opening touch cap
    (L5_BTC5M_WW_OPEN_TOUCH_TICKS = N, 1..5) the legs rest up to N ticks below their bid by design,
    so the pivot needs N + 1; otherwise 1. Read here (not imported) to keep this module standalone."""
    v = ((os.environ if env is None else env).get("L5_BTC5M_WW_OPEN_TOUCH_TICKS") or "").strip()
    try:
        n = int(v)
    except ValueError:
        return 1
    return n + 1 if 1 <= n <= 5 else 1


def pivot_trigger(on: bool, moved_ticks: Any, env: Optional[Mapping[str, str]] = None) -> bool:
    """Open the recovery trigger because the missing maker leg has lost the touch? Unknown move: False."""
    if not on or not isinstance(moved_ticks, int) or isinstance(moved_ticks, bool):
        return False
    return moved_ticks >= pivot_min_ticks(env)


def patient_trigger_inputs(cfg: Mapping[str, Any], resting_px: List[D], *, wait_s: Optional[int],
                           move_from_fill: bool, fill_ref_bid: Optional[D]
                           ) -> Tuple[Mapping[str, Any], List[D]]:
    """The (cfg, reference prices) `fallback_trigger` is called with. Both switches off: its inputs, untouched.
    wait_s: replaces fb_wait_s. move_from_fill: the only reference is the missing side's best bid at the first
    fill; without one there is NO reference (so no move trigger) -- never the caller's old one."""
    if wait_s is not None:
        #: never EARLIER than the recovery's own configured wait: the switch can only add patience
        try:
            base = int(cfg.get("fb_wait_s"))
        except (TypeError, ValueError):
            base = 0
        cfg = dict(cfg, fb_wait_s=max(base, int(wait_s)))
    if move_from_fill:
        resting_px = [fill_ref_bid] if fill_ref_bid is not None else []
    return cfg, resting_px


def patient_keep(resting_px: Any, resting_rem: Any, want_px: Any, want_qty: Any, elapsed_s: Any,
                 wait_s: Optional[int]) -> bool:
    """Keep the missing opening leg at its ORIGINAL price instead of the wanted re-price? Only inside the patient
    wait (elapsed known and < wait_s), only for a re-price UPWARD, and only when the resting remainder is within
    the wanted quantity. Anything unreadable: False (today's behaviour)."""
    rp, rq, wp, wq, el = _dec(resting_px), _dec(resting_rem), _dec(want_px), _dec(want_qty), _dec(elapsed_s)
    if wait_s is None or None in (rp, rq, wp, wq, el):
        return False
    return 0 <= el < wait_s and wp > rp and 0 < rq <= wq


def open_gate_config(env: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, Any]]:
    """None when neither gate is on (nothing else is read then); else {min_delay_s, max_spread_ticks,
    max_book_age_s, invalid}. Strict: an unreadable or out-of-range value turns THAT switch off."""
    env = os.environ if env is None else env
    raw_d, raw_s = (env.get(OPEN_MIN_DELAY_ENV) or "").strip(), (env.get(OPEN_MAX_SPREAD_ENV) or "").strip()
    if not raw_d and not raw_s:
        return None
    invalid: List[str] = []
    delay = ZERO
    if raw_d:
        v = _ascii_dec(raw_d)
        if v is None or not ZERO <= v <= OPEN_MIN_DELAY_MAX_S:
            invalid.append(OPEN_MIN_DELAY_ENV)
        else:
            delay = v
    spread = None
    if raw_s:
        _sv = _ascii_int(raw_s)
        if _sv is not None and OPEN_MAX_SPREAD_RANGE[0] <= _sv <= OPEN_MAX_SPREAD_RANGE[1]:
            spread = _sv
        else:
            invalid.append(OPEN_MAX_SPREAD_ENV)
    age = OPEN_BOOK_AGE_DEFAULT_S
    raw_a = (env.get(OPEN_MAX_BOOK_AGE_ENV) or "").strip()
    if raw_a and spread is not None:
        v = _ascii_dec(raw_a)
        if v is None or not OPEN_BOOK_AGE_RANGE[0] <= v <= OPEN_BOOK_AGE_RANGE[1]:
            invalid.append(OPEN_MAX_BOOK_AGE_ENV)
        else:
            age = v
    if delay == 0 and spread is None and not invalid:
        return None
    raw_q = env.get(OPEN_BOOK_QUIET_CONFIRM_ENV) or ""
    if raw_q not in ("", "ON"):
        invalid.append(OPEN_BOOK_QUIET_CONFIRM_ENV)
    return {"min_delay_s": delay, "max_spread_ticks": spread, "max_book_age_s": age, "invalid": invalid,
            "quiet_confirm": spread is not None and raw_q == "ON"}


def spread_ticks(book: Any) -> Optional[int]:
    """ask - bid in whole ticks (rounded UP, so a fraction never passes a gate); None on an unreadable book."""
    qs = quotes(book)
    if qs is None:
        return None
    return int(((qs[UP]["ask"] - qs[UP]["bid"]) / CENT).to_integral_value(rounding="ROUND_CEILING"))


def open_book_quiet_confirm_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(OPEN_BOOK_QUIET_CONFIRM_ENV) or "") == "ON"


def book_freshness(book: Any, max_age_s: D, *, quiet_confirm: bool = False) -> Dict[str, Any]:
    """Is the pricing book FRESH for the opening's spread gate? {"fresh": bool, "why": ..., evidence...}.

    The book's `age_s` is the authenticated stream's last-FRAME age (any frame: this market, another subscribed
    market, a print, a heartbeat) -- not the age of the last book change, so an unchanged book on a busy socket is
    fresh. `book["freshness"]` (present only when the runner built the book from the authenticated stream with the
    spread gate on) carries the stream's own liveness evidence and the public record read in the same step.

    FRESH needs ALL of: a two-sided, uncrossed snapshot (the caller's `spread_ticks`); the stream CONNECTED and no
    GAP suspected, wherever the evidence says (an explicit False / True refuses; evidence the source does not
    give is not invented); and
      * a frame of any kind within `max_age_s`  -> "FRAME"; or
      * ONLY with L5_BTC5M_OPEN_BOOK_QUIET_CONFIRM=ON, a QUIET stream: the last frame is older than `max_age_s`
        but within OPEN_BOOK_QUIET_MAX_AGE_S (the bound every maker price already has to meet), the evidence
        says connected=True and gap_suspected=False EXPLICITLY, and the public record read in this same step, no
        older than `max_age_s`, shows exactly the same best bid and ask -> "QUIET_CONFIRMED". A second,
        independent, sub-bound read replaces the missing frame; the bound itself is not loosened.
    Anything else is NOT fresh (the gate holds OPEN_HELD:BOOK_STALE): a disconnected, gapped, silent-too-long or
    unconfirmed-quiet stream, and any age that cannot be read."""
    age = _dec(book.get("age_s")) if isinstance(book, Mapping) else None
    fr = book.get("freshness") if isinstance(book, Mapping) else None
    fr = fr if isinstance(fr, Mapping) else None
    doc: Dict[str, Any] = {"fresh": False, "why": None, "age_s": None if age is None else str(age),
                           "max_age_s": str(max_age_s), "evidence": "AGE_ONLY" if fr is None else "STREAM"}
    if fr is not None:
        pub = fr.get("public") if isinstance(fr.get("public"), Mapping) else {}
        doc.update(connected=fr.get("connected"), gap_suspected=fr.get("gap_suspected"),
                   slug_frame_age_s=None if fr.get("slug_frame_age_s") is None else str(fr.get("slug_frame_age_s")),
                   book_change_age_s=(None if fr.get("book_change_age_s") is None
                                      else str(fr.get("book_change_age_s"))),
                   conn_age_s=None if fr.get("conn_age_s") is None else str(fr.get("conn_age_s")),
                   public={k: None if pub.get(k) is None else str(pub.get(k)) for k in ("bid", "ask", "age_s")})
        if fr.get("connected") is False:
            return dict(doc, why="DISCONNECTED")
        if fr.get("gap_suspected") is True:
            return dict(doc, why="GAP_SUSPECTED")
    if age is None or age < 0:
        return dict(doc, why="AGE_UNREADABLE")
    if age <= max_age_s:
        return dict(doc, fresh=True, why="FRAME")
    if not quiet_confirm or fr is None:
        return dict(doc, why="NO_FRAME_WITHIN_BOUND")
    if age > OPEN_BOOK_QUIET_MAX_AGE_S:
        return dict(doc, why="SILENT_TOO_LONG")
    if fr.get("connected") is not True or fr.get("gap_suspected") is not False:
        return dict(doc, why="QUIET_LIVENESS_UNPROVEN")
    pub = fr.get("public") if isinstance(fr.get("public"), Mapping) else {}
    pb, pa, page = _dec(pub.get("bid")), _dec(pub.get("ask")), _dec(pub.get("age_s"))
    b, a = _dec(book.get("bid")), _dec(book.get("ask"))
    if pb is None or pa is None or page is None or page < 0 or page > max_age_s:
        return dict(doc, why="QUIET_NO_FRESH_CONFIRM")
    if b is None or a is None or pb != b or pa != a:
        return dict(doc, why="QUIET_CONFIRM_DISAGREES")
    return dict(doc, fresh=True, why="QUIET_CONFIRMED")


def open_gate(cfg: Optional[Mapping[str, Any]], t_in_window_s: Any, book: Any) -> Optional[Dict[str, Any]]:
    """The step's opening-gate verdict: {"hold": None | "OPEN_HELD:<why>", t, spread_ticks, book_age_s, ...}.
    None when no gate is on. Fail closed: with a gate on, what it needs and cannot read HOLDS."""
    if cfg is None or (cfg["min_delay_s"] == 0 and cfg["max_spread_ticks"] is None):
        return None
    t = _dec(t_in_window_s)
    sp = spread_ticks(book)
    age = _dec(book.get("age_s")) if isinstance(book, Mapping) else None
    doc: Dict[str, Any] = {"min_delay_s": str(cfg["min_delay_s"]), "max_spread_ticks": cfg["max_spread_ticks"],
                           "t": None if t is None else str(t), "spread_ticks": sp,
                           "book_age_s": None if age is None else str(age), "hold": None}
    if cfg["max_spread_ticks"] is not None:
        doc["max_book_age_s"] = str(cfg["max_book_age_s"])
    if cfg["min_delay_s"] > 0:
        if t is None:
            return dict(doc, hold=HELD_TIME)
        if t < cfg["min_delay_s"]:
            return dict(doc, hold=HELD_MIN_DELAY)
    if cfg["max_spread_ticks"] is not None:
        if sp is None:
            return dict(doc, hold=HELD_BOOK)
        fv = book_freshness(book, cfg["max_book_age_s"], quiet_confirm=bool(cfg.get("quiet_confirm")))
        if fv["evidence"] != "AGE_ONLY" or cfg.get("quiet_confirm"):
            doc["freshness"] = fv
        if not fv["fresh"]:
            return dict(doc, hold=HELD_STALE)
        if sp > cfg["max_spread_ticks"]:
            return dict(doc, hold=HELD_SPREAD)
    return doc


def open_candidate_doc(env: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, Any]]:
    """The boot/config line's view of these switches; None when none of them is set (the line is unchanged)."""
    env = os.environ if env is None else env
    names = (OPEN_MIN_DELAY_ENV, OPEN_MAX_SPREAD_ENV, OPEN_MAX_BOOK_AGE_ENV, FB_FAST_CONFIRM_ENV,
             OPEN_ATTRIBUTION_ENV, OPEN_PATIENT_WAIT_ENV, OPEN_MOVE_FROM_FILL_ENV, OPEN_BOOK_QUIET_CONFIRM_ENV)
    if not any((env.get(k) or "").strip() for k in names):
        return None
    g = open_gate_config(env) or {"min_delay_s": ZERO, "max_spread_ticks": None,
                                  "max_book_age_s": OPEN_BOOK_AGE_DEFAULT_S, "invalid": [],
                                  "quiet_confirm": False}
    inv = list(g["invalid"])
    for k in (FB_FAST_CONFIRM_ENV, OPEN_ATTRIBUTION_ENV, OPEN_MOVE_FROM_FILL_ENV):
        if (env.get(k) or "") not in ("", "ON"):
            inv.append(k)
    if (env.get(OPEN_PATIENT_WAIT_ENV) or "").strip() and open_patient_wait_s(env) is None:
        inv.append(OPEN_PATIENT_WAIT_ENV)
    #: SET BUT INERT (reporting only): what each set switch needs from the rest of the configuration to act.
    #: The patient wait, the move-from-fill reference and the fast cancel confirm all act on the opening's own
    #: rows, which are recognised by the `open_pair` stamp (written only by a pre-validated pair-or-skip seed
    #: opening), and only around an enabled opening taker recovery.
    inert: Dict[str, List[str]] = {}
    why: List[str] = []
    m_on = on(env)
    if not m_on:
        if (env.get("L5_BTC5M_OPEN_PAIR_OR_SKIP") or "").strip() != "ON" \
                or (env.get("L5_BTC5M_OPEN_PAIR_PREVALIDATE") or "").strip() != "ON":
            why.append("OPENING_ROWS_NOT_STAMPED:needs L5_BTC5M_OPEN_PAIR_OR_SKIP=ON and "
                       "L5_BTC5M_OPEN_PAIR_PREVALIDATE=ON")
        if (env.get("L5_BTC5M_WINWIN_SEED") or "").strip() != "ON" \
                or (env.get("L5_BTC5M_WW_OPEN_TAKER_RECOVERY") or "") != "ON":
            why.append("NO_OPENING_TAKER_RECOVERY:needs L5_BTC5M_WINWIN_SEED=ON and "
                       "L5_BTC5M_WW_OPEN_TAKER_RECOVERY=ON with valid terms")
    elif not fallback_on(env):
        why.append("NO_OPENING_TAKER_RECOVERY:needs %s=YES" % FALLBACK_ENV)
    if open_book_quiet_confirm_on(env) and g["max_spread_ticks"] is None:
        inert[OPEN_BOOK_QUIET_CONFIRM_ENV] = ["NO_SPREAD_GATE:needs %s" % OPEN_MAX_SPREAD_ENV]
    if why:
        for k, is_set in ((OPEN_PATIENT_WAIT_ENV, open_patient_wait_s(env) is not None),
                          (OPEN_MOVE_FROM_FILL_ENV, open_move_from_fill_on(env)),
                          (FB_FAST_CONFIRM_ENV, fb_fast_confirm_on(env))):
            if is_set:
                inert[k] = list(why)
    return {"inert": inert, "open_book_quiet_confirm": bool(g.get("quiet_confirm")),
            "open_min_delay_s": str(g["min_delay_s"]), "open_max_spread_ticks": g["max_spread_ticks"],
            "open_max_book_age_s": str(g["max_book_age_s"]) if g["max_spread_ticks"] is not None else None,
            "fb_fast_cancel_confirm": fb_fast_confirm_on(env), "open_attribution": open_attribution_on(env),
            "open_patient_wait_s": open_patient_wait_s(env), "open_move_from_fill": open_move_from_fill_on(env),
            "invalid": inv}


# ---------------------------------------------------------------- inventory-sensitive opening recovery
#   L5_BTC5M_INV_RECOVERY           exact "ON" (default off). INVENTORY-SENSITIVE OPENING RECOVERY: while a
#                                   one-legged opening waits for its maker completion, the taker recovery's
#                                   trigger also opens when the marginal hedge cost of completing NOW (taker
#                                   all-in pair vs our resting maker price, H = q x (pair_all_in - heavy_avg -
#                                   resting_px)) is at most KAPPA x hazard x the stranded exposure at risk
#                                   (R = q x heavy_avg, the loss if the light side wins and is never bought).
#                                   hazard = first-passage probability that the light ask rises by the room
#                                   left under the existing cost gates before the recovery deadline, for a
#                                   Brownian motion whose drift (recent light-ask velocity) and volatility are
#                                   estimated ONLY from this window's past steps. Opens the trigger ONLY; the
#                                   plan it acts on passes every existing cost, allowance, reservation, risk
#                                   and exact-id cancel check (whole-position partial sizing, below, included).
#   L5_BTC5M_INV_RECOVERY_KAPPA     decimal in (0, 4] (default 0.10; offline sensitivity in
#                                   l5_durable/recovery/REPORT.md -- NOT a validated optimum).
#   L5_BTC5M_FB_LOCKIN_TRIGGER      decimal in [-0.05, 0.08] (default unset = OFF; malformed or out of range =
#                                   OFF). LOCK-IN trigger of a one-legged opening's taker recovery: the trigger
#                                   also opens when the existing recovery plan is already ok (every cost gate,
#                                   allowance, reservation and risk check passed) AND its all-in loss per
#                                   contract (heavy avg + limit + exact taker fee - 1) is <= this value.
#                                   Evidence ww3 2026-12-20 00:50Z: UP 0.5@0.65 filled at t 75 s; at t 103.5 s
#                                   DOWN ask 0.31 gave a plan ok at -0.0165/ct (pair 0.9835 all-in, a locked
#                                   gain) but the trigger waited (moved 0 < 20, elapsed 27.8 < 30); the cross
#                                   sent 9 s later missed and the window settled -0.325. In the same campaign
#                                   every other WAIT_TRIGGER with a feasible plan was at +0.015..+0.072/ct and
#                                   waiting then got a cheaper completion, so the proposed value is 0.00 (open
#                                   only on a break-even-or-better lock). Opens the trigger ONLY: the plan it
#                                   acts on is the plan already priced; no cap, ceiling or limit is widened.
FB_LOCKIN_TRIGGER_ENV = "L5_BTC5M_FB_LOCKIN_TRIGGER"
FB_LOCKIN_MIN, FB_LOCKIN_MAX = D("-0.05"), D("0.08")


def lockin_trigger_max_loss(env: Optional[Mapping[str, str]] = None) -> Optional[D]:
    """The configured lock-in threshold (USD per contract), or None (off; also when malformed)."""
    raw = ((os.environ if env is None else env).get(FB_LOCKIN_TRIGGER_ENV) or "").strip()
    if not raw:
        return None
    v = _ascii_dec(raw)
    if v is None or not v.is_finite() or not FB_LOCKIN_MIN <= v <= FB_LOCKIN_MAX:
        return None
    return v


def lockin_trigger(max_loss: Optional[D], plan: Mapping[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    """(open?, doc): True only when `max_loss` is set, the plan is ok and states a readable
    loss_per_contract <= max_loss. Pure; refusal reasons are named."""
    doc: Dict[str, Any] = {"max_loss_per_contract": None if max_loss is None else str(max_loss)}
    if max_loss is None:
        return False, dict(doc, why="LOCKIN_OFF")
    if not plan.get("ok"):
        return False, dict(doc, why="PLAN_NOT_OK")
    lpc = _dec(plan.get("loss_per_contract"))
    if lpc is None:
        return False, dict(doc, why="LOSS_PER_CONTRACT_UNREADABLE")
    doc["loss_per_contract"] = str(lpc)
    if lpc > max_loss:
        return False, dict(doc, why="ABOVE_LOCKIN")
    return True, dict(doc, why=None)


INV_RECOVERY_ENV = "L5_BTC5M_INV_RECOVERY"
INV_RECOVERY_KAPPA_ENV = "L5_BTC5M_INV_RECOVERY_KAPPA"
INV_RECOVERY_KAPPA_DEFAULT = D("0.10")
INV_RECOVERY_LOOKBACK_STEPS = 2
INV_RECOVERY_MIN_OBS = 3
INV_RECOVERY_HIST_MAX = 120


def inv_recovery_on(env: Optional[Mapping[str, str]] = None) -> bool:
    return ((os.environ if env is None else env).get(INV_RECOVERY_ENV) or "") == "ON"


def inv_recovery_kappa(env: Optional[Mapping[str, str]] = None) -> Optional[D]:
    """The KAPPA in use, or None when the value is malformed (fail closed: the trigger never opens)."""
    raw = ((os.environ if env is None else env).get(INV_RECOVERY_KAPPA_ENV) or "").strip()
    if not raw:
        return INV_RECOVERY_KAPPA_DEFAULT
    k = _ascii_dec(raw)
    if k is None or not D(0) < k <= D(4):
        return None
    return k


def light_ask_of(light: str, bid_up: Any, ask_up: Any) -> Optional[float]:
    """The light side's ask from the UP book (DOWN ask = 1 - UP bid)."""
    b, a = _dec(bid_up), _dec(ask_up)
    if b is None or a is None:
        return None
    return float(a) if light == "UP" else float(D(1) - b)


def first_passage_hazard(hist: List[Tuple[float, float]], room: float, tau_s: float,
                         look: int = INV_RECOVERY_LOOKBACK_STEPS) -> Optional[float]:
    """P(the light ask rises by >= `room` within `tau_s` s) for a Brownian motion with drift v = the ask's
    velocity over the last `look` observations and volatility sigma = RMS of every past increment per
    sqrt(second), both from `hist` [(t_s, light_ask)] -- PAST observations only, oldest first.
    room <= 0: 1.0 (the gates are already closing). Too few observations or no time: None (unknown)."""
    import math
    pts = [(float(t), float(a)) for t, a in hist]
    pts = [p for i, p in enumerate(pts) if i == 0 or p[0] > pts[i - 1][0]]
    if room <= 0:
        return 1.0
    if tau_s <= 0 or len(pts) < INV_RECOVERY_MIN_OBS:
        return None
    inc = [(pts[i][1] - pts[i - 1][1], pts[i][0] - pts[i - 1][0]) for i in range(1, len(pts))]
    s = max(math.sqrt(sum(d * d / dt_ for d, dt_ in inc) / len(inc)), 1e-4)
    k = min(look, len(pts) - 1)
    v = (pts[-1][1] - pts[-1 - k][1]) / max(1e-6, pts[-1][0] - pts[-1 - k][0])

    def phi(x: float) -> float:
        return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))

    st = s * math.sqrt(tau_s)
    e = 2.0 * v * room / (s * s)
    h = phi((-room + v * tau_s) / st) + (math.exp(e) if e < 50 else 1e20) * phi((-room - v * tau_s) / st)
    return max(0.0, min(1.0, h))


def inventory_trigger(*, plan: Mapping[str, Any], heavy_avg: D, resting_px: List[D],
                      hist: List[Tuple[float, float]], t_s: Any, deadline_s: Any, kappa: Optional[D],
                      gate_ceiling: D) -> Tuple[bool, Dict[str, Any]]:
    """Should the opening's PRICED recovery `plan` (an ok plan_light / plan_light_partial / whole-position
    plan) be sent now rather than waiting for the maker completion? Cross iff H <= kappa x hazard x R:
      H  = q x (pair_all_in - heavy_avg - maker_px)   spread forgone vs our resting maker light bid
           (maker_px = the highest resting light bid; none resting: the plan's limit, so H is the fee only);
      R  = q x heavy_avg                                exposure stranded if the light side wins uncompleted;
      hazard: `first_passage_hazard` with room = gate_ceiling - pair_all_in and tau = deadline - t.
    Fails closed (False) on any unreadable input."""
    doc: Dict[str, Any] = {"on": True, "kappa": None if kappa is None else str(kappa)}
    q, pair = _dec(plan.get("qty")), _dec(plan.get("pair_all_in"))
    lim = _dec(plan.get("limit"))
    t, dl = _dec(t_s), _dec(deadline_s)
    if kappa is None:
        return False, dict(doc, why="KAPPA_INVALID")
    if not plan.get("ok") or q is None or q <= 0 or pair is None or lim is None or t is None or dl is None:
        return False, dict(doc, why="INPUT_UNREADABLE")
    mk = max(resting_px) if resting_px else lim
    H = q * (pair - heavy_avg - mk)
    R = q * heavy_avg
    room = float(gate_ceiling - pair)
    h = first_passage_hazard(hist, room, float(dl - t))
    doc.update(H_usd=str(H.quantize(D("0.0001"))), R_usd=str(R.quantize(D("0.0001"))), maker_px=str(mk),
               room=str(round(room, 4)), tau_s=str(dl - t), n_obs=len(hist),
               hazard=None if h is None else round(h, 4))
    if h is None:
        return False, dict(doc, why="HAZARD_UNKNOWN")
    fire = H <= kappa * D(str(h)) * R
    return fire, dict(doc, fire=fire, why=None if fire else "HEDGE_COST_ABOVE_RISK")
