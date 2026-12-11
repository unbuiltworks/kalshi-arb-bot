"""DYNAMIC ACCUMULATION CAPABILITY (owner #251, 2026-12-10). DEFAULT OFF.

Functional capability only. It is NOT live economic eligibility: the held-out
evidence (analysis/l5/btc5m/dynamic_accum/DIAGNOSIS.md, FILL_CALIBRATION.md)
shows no positive conditional-on-fill acquisition edge, and the default
valuation below (CONSERVATIVE) refuses essentially every add on real books.

Runs only when BOTH
  * L5_BTC5M_DYNAMIC_ACCUM is exactly "ON" (unset -> OFF, anything else ->
    INVALID, which fails closed: no add, own accumulation order withdrawn),
  * the executor handed `decide` an accumulation arm with `on` True (the
    existing campaign-document ACCUMULATION windows, l5_behaviour_probe).
It then replaces the single-clip `controller.accumulate` step with a
portfolio-level marginal-EV step. Everything else is reused unchanged: the
core decision, `accumulation_blocked/withdraw`, the Win-Win narrowing, the
hybrid ladder, dynamic sizing, the executor gates (reservation, envelope,
$ ceiling, max live orders, arming, watchdog, exact-order cancel).

Decision (Win-Win engine, no pairing rule): every candidate maker BUY
(either side; role OPEN / EXTEND / COMPLETE / SWITCH is a LABEL, never a
rule) is judged against the settlement payoff vector of the actual filled
inventory PLUS every resting order (cancel-pending included) PLUS every PLACE
queued this step, all assumed able to fill. Marginal EV per contract is
`value(side) - price - maker fee`, value = conditional-on-fill win
probability from a pluggable VALUATION. EV <= min edge (> 0) is refused.
Size scales with EV, then is cut by independent hard constraints that the
valuation can never override:

  per-order clip, gross window expenditure ceiling (filled cost + resting
  commitments + queued + fees), side cap, unmatched notional, window
  worst-case loss (also <= campaign loss room), total exposure.

Each is min(this module's value, the existing Params value), so the existing
caps stay binding at their current values. Maker-only (post_only, joins the
own-side bid, never crosses); the taker path is untouched.

Repeated same-side adds and replenishment of filled rungs happen across
steps: one accumulation order rests at a time; once it fills the next step
may place another (on either side, whichever has the higher positive EV).

INTEGRATED CONTROLLER LAYER (owner #251 14:11Z/14:23Z). ALL DEFAULT OFF;
with every flag unset the step is byte-identical. Shared components, no
second controller; every hard cap above still binds. Completion (a buy on
the SHORT side) is never refused by any of them. Taker is never executed.

  L5_BTC5M_VALUATION_SETTLE_FILTER=ON  OPEN/EXTEND are valued with the
      settlement-filter P(UP) (src/l5_btc5m_settle_filter.py: exact 2-dp
      rounding, >= tie rule) carried in the arm as `settle`. Missing, not
      ok, unreadable or older than max_p_age_s -> DACC_SETTLE_UNAVAILABLE
      (and our resting OPEN/EXTEND accumulation order is cancelled). A
      valuation/refusal input, not an edge claim (still worse than mid).
  L5_BTC5M_DACC_PAYOFF_SIZING=ON  OPEN/EXTEND size = min(baseline q,
      half-Kelly of the remaining window loss room at the contemporaneous
      value: 0.5*(v-px-fee)/(1-px) * (loss_cap - worst_now) / (px+fee)).
      The post-fill payoff vector (filled inventory only; resting orders
      are cost, never payout) must keep worst case within loss_cap and the
      marginal expected value must be > 0. Maker fee 0 (pmus_fees Tier 1);
      the taker reference fee 0.095*p*(1-p) is logged only.
  L5_BTC5M_ACTION_EVAL=ON  logs, per side, HOLD / CANCEL / MAKER_JOIN /
      MAKER_IMPROVE / TAKER_COUNTERFACTUAL with net EV and payoff vector
      (taker fee at theta 0.095 and at the executor's 0.11 floor; never
      executable), and lets IMPROVE replace JOIN only when its modelled
      per-contract EV is strictly higher and every cap still holds.
  L5_BTC5M_POLICY_VARIANT=<preset>  turns on payoff sizing (SETTLE_HYBRID
      also the settle filter and action eval). Every preset, for OPEN/
      EXTEND only: direction from the contemporaneous model/proxy p
      (p_side >= 0.5), never from our inventory ratio; no lookahead; no
      OPEN while a PLACE on the other side is queued in the same step from
      flat (no unconditional both-side entry); no buys at >= 0.80 (no
      favourite chasing / cheap insurance is never bought because p_side
      < 0.5 is refused) except under LATE_HIGH_PROB.
    EARLY_PROBE_LATE_RESIDUAL  t_left >= 180 s: half-size probes; later:
        no new OPEN from flat, EXTEND only in the proxy direction.
    CLIPPED_REPEAT  half-size clips, repeated while EV stays positive;
        stops when EV deteriorates and resumes when it improves.
    ECONOMIC_PAIRING  a positive-EV completion is preferred over any add;
        OPEN/EXTEND need EV >= 2 * min_ev.
    LATE_HIGH_PROB  OPEN/EXTEND only when t_left <= 150 s and p_side >=
        0.80, with positive net EV after fees; tail check: the order's
        adverse-outcome loss <= 50% of the remaining loss room.
    SETTLE_HYBRID  settle filter + payoff sizing + action eval, no other
        restriction beyond the common rules.

HYBRID ACCUMULATION CYCLE (owner #251 16:00Z). DEFAULT OFF, maker only,
no taker, no cap or limit changes (every hard constraint above still binds).

  L5_BTC5M_DACC_PASSIVE_TICKS=1|2|3  the accumulation order rests k ticks
      BEHIND the own-side bid (price = own_bid - k*tick; never closer to
      the touch, never larger). A resting order whose price is no longer
      the current target is requoted (cancel by exact id, re-place next
      step), so it follows the book; a filled rung is replenished on the
      next step. Action-eval IMPROVE is disabled under this flag.
  L5_BTC5M_DACC_HYBRID_CYCLE=ON  three shared pieces in this one step:
    * LEDGER: the trace carries the settlement payoff vector (UP/DOWN) of
      the actual filled inventory, every resting/queued order charged as
      cost (never payout) net of fees, and the worst case.
    * PAIR COMPLETION ECONOMICS: a buy on the SHORT side is admitted when
      the incremental pair cost (average filled cost of the long side +
      this price + fee) <= 1 - min_ev, even if its standalone EV is not
      positive: it locks 1 - pair_cost per pair and raises the worst case.
      It is preferred over any add. Its size is the deficit (never more),
      cut by every cap. No forced pairing: nothing completes at a pair
      cost above that.
    * TWO-WAY SIZING: OPEN/EXTEND want = clip * min(1, EV/full_ev) / px
      with no time-taper floor, so it can size UP (to the clip) or DOWN
      with EV, then every cap binds; direction is re-chosen every step
      from the current per-side EV (a resting add whose EV fell below
      min_ev is requoted away). Adds continue after a pair completes,
      while EV and every cap allow.

DETERIORATION CANDIDATE (owner #251, 2026-12-10). DEFAULT OFF.
  L5_BTC5M_DACC_DETERIORATION=ON  src/l5_btc5m_deterioration.py: when a
      side's midpoint fell >= 2 ticks within 30 s AND the controller's own
      probability input for it fell too (causal), OPEN/EXTEND on that side
      is refused (DACC_DETERIORATION) and our resting OPEN/EXTEND there is
      cancelled by exact id; a cheapening with the probability holding is
      TEMPORARY_WEAKNESS and changes nothing. Completion is never refused.
      Only refuses/cancels; no cap, size or limit changes.

MARKET-DOMINANCE CANDIDATE v3 (owner #251 decoupling + follow-up). OFF.
  L5_BTC5M_DACC_MARKET_DOMINANCE=ON  forces the hybrid cycle; post-only
      maker only (never crosses, never takes). Both sides are re-evaluated
      every step with no anchoring to earlier purchase prices, and the
      opposite side has TWO INDEPENDENT acquisition paths:
    (a) PAIR COMPLETION: short side, average long cost + px + fee <= 1 -
        min_ev; size = the deficit. Unchanged; DACC_PAIR_CEILING is reported
        on the completion path only and never blocks (b).
    (b) DIRECTIONAL ACCUMULATION: value of a MAKER fill = side mid at
        decision time less the FILL_EV class delta only (COMPETITIVE at the
        touch, PASSIVE one tick behind; no extra haircut, no own-model
        calibration). Price = the touch when its EV >= 0, else one tick
        behind. Accepted when the whole-inventory marginal EV >= 0
        (payoff_table: hold/+1/+2/+3/+5); else DACC_NEGATIVE_MARGINAL_EV.
        EV and market dominance are SIZING inputs, not vetoes: share of the
        clip = max(0.2, dom_weight * max(0.5, EV/full_ev)); dom_weight is
        0.2 for both sides before 60 s and for a non-favoured or falling
        side, and grows with mid dominance x elapsed time for the favoured
        side. Selection: completion inside the ceiling, then the favoured
        side. A resting add on a falling long side is cancelled by exact id
        (reversal), then the new favourite is accumulated. Stops only when
        caps / room / cutoffs bind (DACC_ROOM_EXHAUSTED or the cap name).
      Own inventory ratio is never a signal; (1 - price) is never EV.
"""
from __future__ import annotations

import os
import time
from collections import deque
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Mapping, Optional

from src import l5_btc5m_controller as C
from src import l5_btc5m_maker_exec as MX
from src import l5_btc5m_settle_filter as SF
from src import l5_btc5m_fill_ev as FE
from src import l5_btc5m_fill_prob as FP
from src import l5_btc5m_deterioration as DET

D = Decimal
ZERO, ONE = D("0"), D("1")

ENV = "L5_BTC5M_DYNAMIC_ACCUM"
VALUATION_ENV = "L5_BTC5M_DYNAMIC_ACCUM_VALUATION"
GROSS_ENV = "L5_BTC5M_DYNAMIC_ACCUM_GROSS_USD"
CLIP_ENV = "L5_BTC5M_DYNAMIC_ACCUM_CLIP_USD"
#: DEFAULT-OFF model-minus-mid edge guard on OPEN/EXTEND (unmatched-side)
#: candidates. Unset/empty/0 = OFF (byte-identical behaviour). Garbage,
#: negative or non-finite values FAIL CLOSED (no adds, own order withdrawn,
#: why DACC_EDGE_CONFIG_INVALID). Completion adds are never blocked.
EDGE_ENV = "L5_BTC5M_DACC_MAX_MODEL_MID_EDGE"
#: "ON" (with EDGE_ENV set) = log would_block only, never refuse. Unset/
#: empty = off; any other non-empty value fails closed like EDGE_ENV.
EDGE_SHADOW_ENV = "L5_BTC5M_DACC_MAX_MODEL_MID_EDGE_SHADOW"
DOM_ENV = "L5_BTC5M_DACC_MARKET_DOMINANCE"
DOM_EARLY_S = 60.0
DOM_RAMP_S = 180.0
DOM_FULL_MID = 0.30          # mid - 0.5 at which dominance sizing is full

#: measured fill-proxy conditional value shortfall per contract
#: (DIAGNOSIS.md section 1: -0.042 [-0.067, -0.016] on filled rows); used as
#: the adverse-selection haircut of the market-mid valuation
MID_FILL_HAIRCUT = D("0.042")


def mode() -> str:
    raw = os.environ.get(ENV)
    if raw is None or raw.strip() == "":
        return "OFF"
    return "ON" if raw == "ON" else "INVALID"


# ------------------------------------------------------------- valuation

class Valuation:
    """Replaceable: conditional-on-fill value of ONE more contract of `side`
    bought at `price` (= its probability of settling $1, given that a
    passive buy at that price fills). None = unavailable -> refuse."""
    name = "ABSTRACT"

    def value(self, side: str, price: Decimal, ctx: Mapping[str, Any]
              ) -> Optional[Decimal]:
        raise NotImplementedError


class ModelValuation(Valuation):
    """The controller's existing estimate: model q less its haircut."""
    name = "MODEL"

    def __init__(self, cfg: Optional[C.AccumConfig] = None):
        self.cfg = cfg or C.AccumConfig()

    def value(self, side, price, ctx):
        return C.accumulation_economics(side=side, price=price,
                                        p_up=ctx["p_up"],
                                        cfg=self.cfg)["q_fill"]


class MidValuation(Valuation):
    """Market mid of the side, less the measured conditional-on-fill
    shortfall (held-out calibration: calibrated q ~= mid)."""
    name = "MID"

    def __init__(self, haircut: Decimal = MID_FILL_HAIRCUT):
        self.haircut = haircut

    def value(self, side, price, ctx):
        return max(ZERO, ctx["mid"][side] - self.haircut)


class CalibratedValuation(Valuation):
    """A fitted calibrator q -> q_cal, then the fill haircut. No calibrator
    ships in src (none is validated on live fills), so by default this is
    UNAVAILABLE and refuses."""
    name = "CALIBRATED"

    def __init__(self, calibrator: Optional[Callable[[Decimal], Decimal]]
                 = None, haircut: Decimal = MID_FILL_HAIRCUT):
        self.calibrator, self.haircut = calibrator, haircut

    def value(self, side, price, ctx):
        if self.calibrator is None:
            return None
        q = ctx["p_up"] if side == C.UP else ONE - ctx["p_up"]
        qc = D(str(self.calibrator(q)))
        if not (ZERO <= qc <= ONE):
            return None
        return max(ZERO, qc - self.haircut)


class FixedValuation(Valuation):
    """Test fixture: a fixed value per side. Never selectable by env."""
    name = "FIXTURE"

    def __init__(self, values: Mapping[str, Any]):
        self.values = {k: D(str(v)) for k, v in values.items()}

    def value(self, side, price, ctx):
        return self.values.get(side)


class ConservativeValuation(Valuation):
    """DEFAULT: the minimum of every available estimate (model, mid and,
    when supplied, calibrated). Any member unavailable -> it is skipped;
    none available -> unavailable."""
    name = "CONSERVATIVE"

    def __init__(self, members: Optional[List[Valuation]] = None):
        self.members = members or [ModelValuation(), MidValuation(),
                                   CalibratedValuation()]

    def value(self, side, price, ctx):
        vs = [m.value(side, price, ctx) for m in self.members]
        vs = [v for v in vs if v is not None]
        return min(vs) if vs else None


class FillEvValuation(Valuation):
    """Opt-in (VALUATION=FILL_EV): side mid less the measured fill-
    conditioned shortfall of OUR maker fills of that class (ECON2 sec. 2,
    src/l5_btc5m_fill_ev.DELTA): PASSIVE when the price is below the own-
    side bid, else COMPETITIVE. A weak prior, not a validated edge."""
    name = "FILL_EV"

    def value(self, side, price, ctx):
        bid, ask = ctx.get("bid"), ctx.get("ask")
        if bid is None or ask is None or price is None:
            return None
        own_bid = bid if side == C.UP else ONE - ask
        cls = "PASSIVE" if price < own_bid else "COMPETITIVE"
        return max(ZERO, ctx["mid"][side] - D(str(FE.DELTA[cls])))


def dom_from_env(env: Optional[Mapping[str, str]] = None) -> bool:
    """False when unset/empty; True on "ON"; ValueError otherwise."""
    env = os.environ if env is None else env
    raw = env.get(DOM_ENV)
    if raw is None or raw.strip() == "":
        return False
    if raw != "ON":
        raise ValueError(DOM_ENV)
    return True


FS_ENV = "L5_BTC5M_FALLING_SELECT"
FS_MAX_ASK = D("0.20")      # cheap side only (own ask)
FS_MIN_T_LEFT_S = 120.0     # analysis/l5/btc5m/falling_select/RESULT.md
FS_MIN_IMB = D("-0.5")      # own-side depth imbalance (bid-ask)/(bid+ask)


def fs_from_env(env: Optional[Mapping[str, str]] = None) -> str:
    """FALLING-SIDE SELECTIVE ADMISSION (default OFF). "OFF" when unset or
    empty; "SHADOW" or "ON"; ValueError otherwise (fails closed)."""
    env = os.environ if env is None else env
    raw = env.get(FS_ENV)
    if raw is None or raw.strip() == "":
        return "OFF"
    if raw not in ("OFF", "SHADOW", "ON"):
        raise ValueError(FS_ENV)
    return raw


def falling_select(*, side, own_ask, t_left, book) -> Dict[str, Any]:
    """Would the DACC_SIDE_FALLING guard be waived for this side? Decision-
    time inputs only: cheap own ask, time left, own-side depth imbalance.
    No price-path (stabilisation) condition: it did not separate offline."""
    bk = book if isinstance(book, dict) else {}
    bs, as_ = C._dec(bk.get("bid_shares")), C._dec(bk.get("ask_shares"))  # noqa: SLF001
    imb = None
    if bs is not None and as_ is not None and bs >= 0 and as_ >= 0 \
            and bs + as_ > 0:
        imb = (bs - as_) / (bs + as_)
        if side == C.DOWN:
            imb = -imb
    feats = {"own_ask": _s(own_ask), "t_left_s": t_left,
             "imbalance": None if imb is None else _s(imb.quantize(D("0.001")))}
    if own_ask > FS_MAX_ASK:
        why = "FS_NOT_CHEAP"
    elif t_left < FS_MIN_T_LEFT_S:
        why = "FS_TOO_LATE"
    elif imb is None:
        why = "FS_DEPTH_UNAVAILABLE"
    elif imb < FS_MIN_IMB:
        why = "FS_BOOK_AGAINST"
    else:
        why = "FS_ADMIT"
    return {"would_admit": why == "FS_ADMIT", "features": feats,
            "reason": why}


class DominanceValuation(Valuation):
    """MARKET_DOMINANCE (default off). Value = CONSERVATIVE probability of
    the side settling $1 given a fill: the side's book mid less the FILL_EV
    class delta (src/l5_btc5m_fill_ev.DELTA). No own-model calibration (it
    failed out of sample). Directional accumulation (path b) is offered only
    for both sides before DOM_EARLY_S, and afterwards only for the side the
    market favours (mid >= 0.5) whose mid is not falling; None otherwise.
    Pair completion (path a) is decided separately on pair cost."""
    name = "MARKET_DOMINANCE"

    def __init__(self, *, t, mid_up, falling, min_ev=None, full_ev=None):
        self.t, self.mid_up, self.falling = float(t), mid_up, falling

    def value(self, side, price, ctx):
        if price is None:
            return None
        m = self.mid_up if side == C.UP else ONE - self.mid_up
        bid, ask = ctx.get("bid"), ctx.get("ask")
        own_bid = bid if side == C.UP else ONE - ask
        cls = "PASSIVE" if price < own_bid else "COMPETITIVE"
        return max(ZERO, m - D(str(FE.DELTA[cls])))


DOM_MIN_SHARE = D("0.2")      # smallest presence, as a share of the clip


def dom_weight(*, t, mid_side, falling) -> Decimal:
    """Dominance SIZE weight in [DOM_MIN_SHARE, 1] (never a veto): both
    sides small before DOM_EARLY_S; afterwards the market-favoured, non-
    falling side scales with mid dominance x elapsed time; the other side
    (or a falling one) keeps the minimum presence."""
    if float(t) < DOM_EARLY_S or mid_side < D("0.5") or falling:
        return DOM_MIN_SHARE
    f = min(1.0, 2 * float(mid_side - D("0.5")) / DOM_FULL_MID) \
        * min(1.0, float(t) / DOM_RAMP_S)
    return max(DOM_MIN_SHARE, D(repr(round(f, 4))))


def payoff_table(*, held, spend, side, price, fee, p_side,
                 qtys=(0, 1, 2, 3, 5)):
    """Settlement payoff vector of the WHOLE inventory after buying q more
    of `side` at `price` (resting/queued orders charged as cost, never
    payout), its worst case and its expected value under p_side."""
    other = C._other(side)                                    # noqa: SLF001
    rows = []
    for q in qtys:
        q = D(q)
        vec = {s_: held[s_] + (q if s_ == side else ZERO) - spend
               - (price + fee) * q for s_ in C.SIDES}
        ev = p_side * vec[side] + (ONE - p_side) * vec[other]
        rows.append({"q": q, "payoff": vec, "worst": min(vec.values()),
                     "ev": ev})
    return rows


DOM_TRACKER = DET.Tracker()
DOM_DET = DET.DetConfig(use_p=False)


def valuation_from_env() -> Optional[Valuation]:
    raw = (os.environ.get(VALUATION_ENV) or "").strip()
    return {"": ConservativeValuation, "CONSERVATIVE": ConservativeValuation,
            "MODEL": ModelValuation, "MID": MidValuation,
            "CALIBRATED": CalibratedValuation,
            "FILL_EV": FillEvValuation}.get(raw, lambda: None)()


# --------------------------------------------------------------- config

@dataclass(frozen=True)
class DynAccumConfig:
    #: gross window expenditure ceiling: filled cost + resting commitments
    #: + queued + fees (proposal $10; existing caps still bind on top)
    gross_ceiling_usd: Decimal = D("10")
    #: per-order clip; None = the existing Params.clip_usd. Never above it.
    clip_usd: Optional[Decimal] = None
    #: these may only TIGHTEN the existing Params caps; None = existing
    unmatched_usd: Optional[Decimal] = None
    window_loss_usd: Optional[Decimal] = None
    exposure_usd: Optional[Decimal] = None
    side_usd: Optional[Decimal] = None
    min_ev_per_ct: Decimal = D("0.01")         # must be > 0
    full_ev_per_ct: Decimal = D("0.05")
    max_p_age_s: float = 5.0
    max_book_age_s: float = 5.0
    max_recorder_age_s: float = 30.0
    min_t_left_s: float = 45.0
    taper_s: float = 120.0
    px_lo: Decimal = D("0.05")
    px_hi: Decimal = D("0.95")
    maker_fee_per_ct: Decimal = D("0")


def config_from_env() -> Optional[DynAccumConfig]:
    """None when an override is present but unreadable or not positive."""
    cfg = DynAccumConfig()
    for env, field in ((GROSS_ENV, "gross_ceiling_usd"),
                       (CLIP_ENV, "clip_usd")):
        raw = (os.environ.get(env) or "").strip()
        if not raw:
            continue
        try:
            v = D(raw)
        except InvalidOperation:
            return None
        if not v.is_finite() or v <= 0:
            return None
        cfg = replace(cfg, **{field: v})
    return cfg


#: DEFAULT-OFF alternative to the edge guard: weight w in [0,1]; the p used
#: for OPEN/EXTEND valuation becomes mid + (1-w)*(p_model - mid) per side
#: (w=1 -> pure midpoint). Unset/empty = OFF. Garbage / out of range fails
#: closed (DACC_EDGE_CONFIG_INVALID). Setting BOTH this and EDGE_ENV (>0)
#: is a conflict: OPEN/EXTEND candidates are refused with
#: DACC_GUARD_CONFIG_CONFLICT; completion adds are still allowed.
SHRINK_ENV = "L5_BTC5M_DACC_MODEL_MID_SHRINK"
#: DEFAULT-OFF adverse-move cancel: k ticks (int; unset/empty/0 = OFF).
#: When a side's mid FALLS (against our resting buy on that side) by >= k
#: ticks from its max within the window, our resting OPEN/EXTEND accum
#: order on that side is cancelled by exact id and new OPEN/EXTEND on that
#: side refused (DACC_ADVERSE_MOVE) until a full window passes with no
#: trigger. Completion orders are never cancelled. Composes with SHRINK and
#: the edge guard. Garbage/negative fails closed (DACC_EDGE_CONFIG_INVALID).
ADVERSE_TICKS_ENV = "L5_BTC5M_DACC_ADVERSE_CANCEL_TICKS"
ADVERSE_WINDOW_ENV = "L5_BTC5M_DACC_ADVERSE_WINDOW_S"


# ------------------------------------------- integrated controller layer
#: All four are DEFAULT OFF. Unset/empty = OFF and the step is byte-identical
#: (no new trace keys, no new refusals). "ON" = on. Any other value fails
#: closed (DACC_INTEG_CONFIG_INVALID: no add, own accumulation withdrawn).
#: See the INTEGRATED CONTROLLER section of the module docstring.
SETTLE_ENV = SF.ENV                                # L5_BTC5M_VALUATION_SETTLE_FILTER
PAYOFF_ENV = "L5_BTC5M_DACC_PAYOFF_SIZING"
ACTION_EVAL_ENV = "L5_BTC5M_ACTION_EVAL"
POLICY_ENV = "L5_BTC5M_POLICY_VARIANT"
#: ECON2 (owner #251, 2026-12-10), both DEFAULT OFF; see src/l5_btc5m_fill_ev.py
MARGINAL_ENV = FE.MARGINAL_ENV                     # L5_BTC5M_DACC_MARGINAL_SIZING
#: probability source for marginal sizing: SETTLE (default) or MID
MARGINAL_P_ENV = "L5_BTC5M_DACC_MARGINAL_SIZING_P"
MARGINAL_P_SOURCES = ("SETTLE", "MID")
PASSIVE_TICKS_ENV = "L5_BTC5M_DACC_PASSIVE_TICKS"
CYCLE_ENV = "L5_BTC5M_DACC_HYBRID_CYCLE"
SELECTIVE_ENV = FE.SELECTIVE_ENV                   # L5_BTC5M_SELECTIVE_EXEC_EVAL
POLICIES = ("EARLY_PROBE_LATE_RESIDUAL", "CLIPPED_REPEAT",
            "ECONOMIC_PAIRING", "LATE_HIGH_PROB", "SETTLE_HYBRID")
#: taker fee for the COUNTERFACTUAL only (pmus_fees Tier 1 theta); the
#: executor's own taker gates floor the coefficient at 0.11 -- both logged
TAKER_THETA = D("0.095")
TAKER_THETA_EXEC_FLOOR = D("0.11")
#: preset constants (documented in the module docstring)
PROBE_FACTOR = D("0.5")
EARLY_S = 180.0
LATE_HIGH_T_LEFT_S = 150.0
LATE_HIGH_MIN_P = D("0.80")
LATE_HIGH_TAIL_SHARE = D("0.5")
CHASE_PX = D("0.80")
PAIRING_EV_MULT = D("2")
KELLY_FRACTION = D("0.5")


@dataclass(frozen=True)
class IntegConfig:
    settle: bool = False
    payoff: bool = False
    action_eval: bool = False
    policy: Optional[str] = None
    marginal: bool = False
    marginal_p: str = "SETTLE"
    selective: bool = False
    passive_ticks: int = 0
    cycle: bool = False

    @property
    def off(self) -> bool:
        return self == IntegConfig()


def integ_from_env(env: Optional[Mapping[str, str]] = None) -> IntegConfig:
    """Raises ValueError on a present-but-invalid value (fail closed).
    A preset turns on the shared components it is built from."""
    env = os.environ if env is None else env

    def flag(name):
        raw = env.get(name)
        if raw is None or raw.strip() == "":
            return False
        if raw != "ON":
            raise ValueError(name)
        return True
    settle, payoff, aev = flag(SETTLE_ENV), flag(PAYOFF_ENV), \
        flag(ACTION_EVAL_ENV)
    pol = (env.get(POLICY_ENV) or "").strip() or None
    if pol is not None and pol not in POLICIES:
        raise ValueError(POLICY_ENV)
    if pol is not None:
        payoff = True
        if pol == "SETTLE_HYBRID":
            settle = aev = True
    marg, sel = flag(MARGINAL_ENV), flag(SELECTIVE_ENV)
    msrc = (env.get(MARGINAL_P_ENV) or "").strip() or "SETTLE"
    if msrc not in MARGINAL_P_SOURCES:
        raise ValueError(MARGINAL_P_ENV)
    kraw = (env.get(PASSIVE_TICKS_ENV) or "").strip()
    if kraw and kraw not in ("1", "2", "3"):
        raise ValueError(PASSIVE_TICKS_ENV)
    return IntegConfig(settle, payoff, aev, pol, marg, msrc, sel,
                       int(kraw or "0"), flag(CYCLE_ENV))


def _pair_ok(row, inv, side, px, fee, cfg):
    """HYBRID_CYCLE completion test on the SHORT side: average filled cost
    of the long side + px + fee <= 1 - min_ev (locked pair economics)."""
    other = C._other(side)                                    # noqa: SLF001
    q_o, c_o = inv[other]
    if q_o <= 0 or inv[side][0] >= q_o or px is None:
        return False
    pc = c_o / q_o + px + fee
    row["pair_cost"] = pc
    ok = pc <= ONE - cfg.min_ev_per_ct
    if ok:
        row["pair_complete"] = True
    return ok


def _settle_p(arm, cfg):
    """(p_up or None, reason) from the arm's settlement-filter estimate."""
    st = (arm or {}).get("settle") if isinstance(arm, Mapping) else None
    if not isinstance(st, Mapping):
        return None, "SETTLE_MISSING"
    if st.get("ok") is not True:
        return None, "SETTLE_%s" % (st.get("reason") or "NOT_OK")
    ps, age = C._dec(st.get("p_up")), C._num(st.get("age_s"))  # noqa: SLF001
    if ps is None or not (ZERO <= ps <= ONE):
        return None, "SETTLE_UNREADABLE"
    if age is None or age < 0 or age > cfg.max_p_age_s:
        return None, "SETTLE_STALE"
    return ps, None


def _policy_refusal(pol, *, side, flat, p_side, px, e, t_left, cfg,
                    orders):
    """Why a preset refuses this OPEN/EXTEND candidate, or None. Direction
    comes from the contemporaneous model/proxy probability `p_side`, never
    from our own inventory ratio; nothing here reads the future."""
    if pol is None:
        return None
    if p_side is None:
        return "DACC_POLICY_NO_PROXY"
    if flat and any(o.get("op") == "PLACE" and o.get("side") != side
                    for o in orders):
        return "DACC_POLICY_BOTH_SIDE"
    if p_side < D("0.5"):
        return "DACC_POLICY_AGAINST_PROXY"
    if pol == "LATE_HIGH_PROB":
        if t_left > LATE_HIGH_T_LEFT_S or p_side < LATE_HIGH_MIN_P:
            return "DACC_POLICY_NOT_LATE_HIGH_PROB"
        return None                      # tail check is in sizing
    if px >= CHASE_PX:
        return "DACC_POLICY_FAVOURITE_CHASE"
    if pol == "EARLY_PROBE_LATE_RESIDUAL" and t_left < EARLY_S and flat:
        return "DACC_POLICY_LATE_NO_OPEN"
    if pol == "ECONOMIC_PAIRING" and e < PAIRING_EV_MULT * cfg.min_ev_per_ct:
        return "DACC_POLICY_PAIRING_EV"
    return None


def _size_factor(pol, t_left):
    if pol == "CLIPPED_REPEAT" or (pol == "EARLY_PROBE_LATE_RESIDUAL"
                                  and t_left >= EARLY_S):
        return PROBE_FACTOR
    return ONE


def taker_fee_per_ct(p, theta=TAKER_THETA):
    return theta * p * (ONE - p)


class MidTracker:
    """Per-side mid history (process-local; mutated only when ON)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.hist = {C.UP: deque(), C.DOWN: deque()}
        self.last_trigger = {}

    def observe(self, side, now, mid, window_s, move):
        h = self.hist[side]
        h.append((now, mid))
        while h and now - h[0][0] > window_s:
            h.popleft()
        if max(m for _t, m in h) - mid >= move:
            self.last_trigger[side] = now
        lt = self.last_trigger.get(side)
        return lt is not None and now - lt < window_s


TRACKER = MidTracker()


@dataclass(frozen=True)
class GuardConfig:
    edge_max: Optional[Decimal] = None
    shadow: bool = False
    shrink_w: Optional[Decimal] = None
    adverse_ticks: Optional[int] = None
    adverse_window_s: float = 20.0

    def variant(self) -> str:
        parts = []
        if self.edge_max is not None:
            parts.append("EDGE%s%s" % (self.edge_max,
                                       "_SHADOW" if self.shadow else ""))
        if self.shrink_w is not None:
            parts.append("SHRINK%s" % self.shrink_w)
        if self.adverse_ticks is not None:
            parts.append("ADV%dT%gS" % (self.adverse_ticks,
                                        self.adverse_window_s))
        return "+".join(parts) or "BASE"

    @property
    def conflict(self) -> bool:
        return self.edge_max is not None and self.shrink_w is not None


def guard_from_env(env: Optional[Mapping[str, str]] = None) -> GuardConfig:
    """Parse the guard options; raises ValueError on a present-but-invalid
    value (the caller fails closed)."""
    env = os.environ if env is None else env
    raw = (env.get(EDGE_ENV) or "").strip()
    sraw = (env.get(EDGE_SHADOW_ENV) or "").strip()
    wraw = (env.get(SHRINK_ENV) or "").strip()
    if sraw not in ("", "ON"):
        raise ValueError("shadow")
    edge = w = None
    if raw:
        try:
            edge = D(raw)
        except InvalidOperation:
            raise ValueError("edge") from None
        if not edge.is_finite() or edge < 0:
            raise ValueError("edge")
        if edge == 0:
            edge = None
    if wraw:
        try:
            w = D(wraw)
        except InvalidOperation:
            raise ValueError("shrink") from None
        if not w.is_finite() or not (ZERO <= w <= ONE):
            raise ValueError("shrink")
    kraw = (env.get(ADVERSE_TICKS_ENV) or "").strip()
    wsraw = (env.get(ADVERSE_WINDOW_ENV) or "").strip()
    k, win = None, 20.0
    if kraw:
        try:
            k = int(kraw)
        except ValueError:
            raise ValueError("adverse") from None
        if k < 0:
            raise ValueError("adverse")
        k = k or None
    if wsraw:
        try:
            win = float(wsraw)
        except ValueError:
            raise ValueError("adverse_window") from None
        if not (0 < win < 1e6):
            raise ValueError("adverse_window")
    return GuardConfig(edge, sraw == "ON" and edge is not None, w, k, win)


def edge_guard_from_env():
    """Back-compat helper: (edge_max or None, shadow)."""
    g = guard_from_env()
    return g.edge_max, g.shadow


def _side_mid(own_bid, own_ask) -> Optional[Decimal]:
    try:
        if not (ZERO < own_bid < own_ask < ONE):
            return None
        return (own_bid + own_ask) / 2
    except Exception:                                          # noqa: BLE001
        return None


def _tight(existing: Optional[Decimal], mine: Optional[Decimal]
           ) -> Decimal:
    e = existing if existing is not None else ZERO
    if mine is None:
        return e
    return min(e, mine)


# -------------------------------------------------------------- step

def accumulate(res: Dict[str, Any], *, book: Any, t_in_window_s: Any,
               inventory: Any, resting: Any, params: "C.Params", p_up: Any,
               p_age_s: Any, loss_room_usd: Any = None,
               accumulation: Any = None,
               valuation: Optional[Valuation] = None,
               cfg: Optional[DynAccumConfig] = None,
               guard: Optional[GuardConfig] = None,
               flag_on: Optional[bool] = None,
               now_s: Optional[float] = None,
               tracker: Optional[MidTracker] = None,
               integ: Optional[IntegConfig] = None,
               deterioration: Any = "ENV",
               det_tracker: Optional["DET.Tracker"] = None,
               dominance: Any = "ENV",
               dom_tracker: Optional["DET.Tracker"] = None
               ) -> Dict[str, Any]:
    """`res` plus at most one maker accumulation PLACE (and requote /
    stop CANCELs of our own accumulation order by exact id). Never raises:
    any error withdraws our own order and adds nothing."""
    try:
        out = dict(res)
        ev = dict(out.get("evaluation") or {})
        orders = list(out.get("orders") or [])
        trace = _step(orders, book=book, t=t_in_window_s, inventory=inventory,
                      resting=resting, params=params, p_up=p_up,
                      p_age_s=p_age_s, loss_room_usd=loss_room_usd,
                      arm=accumulation, valuation=valuation, cfg=cfg,
                      guard=guard, flag_on=flag_on, now_s=now_s,
                      tracker=tracker, integ=integ, det=deterioration,
                      det_tracker=det_tracker, dom=dominance,
                      dom_tracker=dom_tracker)
        ev["accumulation"] = trace
        out["evaluation"], out["orders"] = ev, orders
        if trace.get("action") == "PLACE" and out.get("action") == \
                C.HOLD_OR_SKIP:
            out["action"], out["why"] = C.ADD_FAVORITE, C.ACCUM_REASON
        return out
    except Exception as exc:                                   # noqa: BLE001
        w = C.accumulation_withdraw(res, resting=resting,
                                    why="DACC_ERROR:%s" % type(exc).__name__)
        w["evaluation"]["accumulation"]["dynamic"] = True
        return w


def _s(v):
    return str(v) if isinstance(v, Decimal) else v


def _trace(**kw):
    out = {"label": "MODELED marginal portfolio EV; not a fill",
           "dynamic": True, **kw}
    return {k: _s(v) for k, v in out.items()}


def _step(orders, *, book, t, inventory, resting, params, p_up, p_age_s,
          loss_room_usd, arm, valuation, cfg, guard=None, flag_on=None,
          now_s=None, tracker=None, integ=None, det="ENV",
          det_tracker=None, dom="ENV", dom_tracker=None):
    inv, rest = C._read_inventory(inventory), C._read_resting(resting)  # noqa: SLF001
    raw_mine = C._own_accum_ids(resting)                      # noqa: SLF001
    queued_cancels = {o.get("id") for o in orders if o.get("op") == "CANCEL"}
    pend_cancel = {o["id"] for o in (rest or []) if o.get("cancel_pending")}

    def stop(why, **kw):
        ids = [i for i in raw_mine
               if i not in queued_cancels and i not in pend_cancel]
        for i in ids:
            orders.append({"op": "CANCEL", "id": i, "reason": "ACCUM_STOP"})
        return _trace(action="CANCEL" if ids else "NONE", why=why,
                      cancelled=ids, **kw)

    if not ((mode() == "ON") if flag_on is None else flag_on):
        return stop("DACC_FLAG_INVALID")
    cfg = cfg or config_from_env()
    if cfg is None or cfg.min_ev_per_ct <= 0 or cfg.gross_ceiling_usd <= 0:
        return stop("DACC_CONFIG_INVALID")
    if guard is None:
        try:
            guard = guard_from_env()
        except ValueError:
            return stop("DACC_EDGE_CONFIG_INVALID")
    edge_max, edge_shadow, shrink_w = guard.edge_max, guard.shadow, \
        guard.shrink_w
    if integ is None:
        try:
            integ = integ_from_env()
        except ValueError:
            return stop("DACC_INTEG_CONFIG_INVALID")
    if det == "ENV":
        try:
            det = DET.from_env()
        except ValueError:
            return stop("DACC_DETERIORATION_CONFIG_INVALID")
    try:
        fs_mode = fs_from_env()
    except ValueError:
        return stop("DACC_FALLING_SELECT_CONFIG_INVALID")
    if dom == "ENV":
        try:
            dom = dom_from_env()
        except ValueError:
            return stop("DACC_DOMINANCE_CONFIG_INVALID")
    try:
        mx_improve = MX.improve_from_env()
    except ValueError:
        return stop("DACC_MAKER_IMPROVE_CONFIG_INVALID")
    if dom:
        #: at-touch post-only maker + hybrid cycle (completion / repeat)
        integ = replace(integ, cycle=True, passive_ticks=0)
        valuation = valuation or Valuation()       # replaced below
    valuation = valuation or valuation_from_env()
    if valuation is None:
        return stop("DACC_VALUATION_INVALID")
    if inv is None or rest is None:
        return stop("DACC_STATE_UNREADABLE")
    # ---- freshness: p, book, clock, recorder, loss room (fail closed)
    p = C._dec(p_up)                                          # noqa: SLF001
    age = C._num(p_age_s)                                     # noqa: SLF001
    if p is None or not (ZERO <= p <= ONE):
        return stop("DACC_P_UNREADABLE")
    if age is None or age < 0 or age > cfg.max_p_age_s:
        return stop("DACC_P_STALE", p_age_s=age)
    bk = book if isinstance(book, dict) else {}
    bid, ask = C._dec(bk.get("bid")), C._dec(bk.get("ask"))  # noqa: SLF001
    bage = C._num(bk.get("age_s"))                            # noqa: SLF001
    if bid is None or ask is None or not (ZERO < bid < ask < ONE):
        return stop("DACC_BOOK_UNREADABLE")
    if bage is None or bage < 0 or bage > min(cfg.max_book_age_s,
                                              float(params.stale_book_s)):
        return stop("DACC_BOOK_STALE", book_age_s=bage)
    tt = C._num(t)                                            # noqa: SLF001
    if tt is None or tt < 0:
        return stop("DACC_CLOCK_UNREADABLE")
    t_left = float(params.window_s) - tt
    if t_left < cfg.min_t_left_s:
        return stop("DACC_TOO_LATE", t_left_s=t_left)
    rec = (arm or {}).get("recorder") if isinstance(arm, Mapping) else None
    if not isinstance(rec, Mapping) or rec.get("gate") != "ON":
        return stop("DACC_RECORDER_FRESHNESS_UNKNOWN")
    rage = C._num(rec.get("age_s"))                           # noqa: SLF001
    if rec.get("ok") is not True or rage is None or rage < 0 \
            or rage > cfg.max_recorder_age_s:
        return stop("DACC_RECORDER_STALE", recorder_age_s=rage)
    room = C._dec(loss_room_usd)                              # noqa: SLF001
    if room is None:
        return stop("DACC_LOSS_ROOM_MISSING")
    if room <= 0:
        return stop("DACC_CAMPAIGN_LOSS_STOP", loss_room_usd=room)
    ps = ps_why = None
    if integ.settle or integ.marginal or integ.selective:
        ps, ps_why = _settle_p(arm, cfg)

    # ---- hard constraints: min(this module, existing Params), never looser
    clip = _tight(params.clip_usd, cfg.clip_usd)
    side_cap = _tight(C._dec(params.straddle_max_side_usd), cfg.side_usd)  # noqa: SLF001
    unm_cap = _tight(C._dec(params.straddle_max_unmatched_usd),  # noqa: SLF001
                     cfg.unmatched_usd)
    wl_cap = _tight(C._dec(params.straddle_max_window_loss_usd),  # noqa: SLF001
                    cfg.window_loss_usd)
    exp_cap = _tight(params.max_exposure_usd, cfg.exposure_usd)
    if min(clip, side_cap, unm_cap, wl_cap, exp_cap) <= 0:
        return stop("DACC_CAPS_UNSET")
    loss_cap = min(wl_cap, room)
    fee = cfg.maker_fee_per_ct

    mine = [o for o in rest if o.get("reason") == C.ACCUM_REASON]
    pending = [(o["side"], o["price"], o["qty"]) for o in rest] + [
        (o["side"], C._dec(o["price"]), C._dec(o["qty"]))  # noqa: SLF001
        for o in orders if o.get("op") == "PLACE"]
    filled_cost = sum(inv[s][1] for s in C.SIDES)
    committed = sum((pp * qq for _s_, pp, qq in pending), ZERO)
    pend_fees = fee * sum((qq for _s_, _pp, qq in pending), ZERO)
    spend = filled_cost + committed + pend_fees
    #: RESTING IS NEVER INVENTORY (owner, 00:57Z): a resting/queued buy
    #: counts toward spend and worst-case loss as COST, and contributes NO
    #: settlement payout until it is actually filled.
    qty_all = {s: inv[s][0] for s in C.SIDES}
    pend_qty = {s: sum((qq for s_, _pp, qq in pending if s_ == s), ZERO)
                for s in C.SIDES}

    def worst_loss(extra_cost):
        return filled_cost + committed + pend_fees + extra_cost \
            - min(qty_all[C.UP], qty_all[C.DOWN])
    mid_up = (bid + ask) / 2
    dom_trace = None
    if dom:
        fall = (dom_tracker or DOM_TRACKER).observe(tt, mid_up, None, DOM_DET)
        falling = {s_: fall[s_]["state"] == DET.DETERIORATION
                   for s_ in C.SIDES}
        valuation = DominanceValuation(t=tt, mid_up=mid_up, falling=falling,
                                       min_ev=cfg.min_ev_per_ct,
                                       full_ev=cfg.full_ev_per_ct)
        dom_trace = {"falling": falling, "early": tt < DOM_EARLY_S}
    ctx = {"p_up": p, "bid": bid, "ask": ask,
           "mid": {C.UP: mid_up, C.DOWN: ONE - mid_up}}

    detst = {}
    if det is not None:
        #: DEFAULT-OFF deterioration vs temporary weakness (causal mid +
        #: probability trajectory); only refuses/cancels OPEN/EXTEND
        detst = (det_tracker or DET.TRACKER).observe(
            tt, mid_up, DET.p_input(arm, p, cfg.max_p_age_s), det)
    adverse = {}
    if guard.adverse_ticks is not None:
        trk = tracker or TRACKER
        now = time.monotonic() if now_s is None else now_s
        move = (C._dec(params.tick) or D("0.01")) * guard.adverse_ticks  # noqa: SLF001
        for s_ in C.SIDES:
            adverse[s_] = trk.observe(s_, now, ctx["mid"][s_],
                                      guard.adverse_window_s, move)
        for o in mine:
            o_side = o["side"]
            if adverse.get(o_side) and \
                    inv[o_side][0] >= inv[C._other(o_side)][0] \
                    and o["id"] not in queued_cancels \
                    and not o.get("cancel_pending"):  # noqa: SLF001
                orders.append({"op": "CANCEL", "id": o["id"],
                               "reason": "ACCUM_ADVERSE"})
                queued_cancels.add(o["id"])

    cands, vctxs = [], {}
    fs_log, fs_admit = {}, {}
    flat = qty_all[C.UP] == 0 and qty_all[C.DOWN] == 0 \
        and not any(o["side"] for o in rest)
    for side in C.SIDES:
        own_bid = bid if side == C.UP else ONE - ask
        own_ask = ask if side == C.UP else ONE - bid
        if dom:
            #: maker price: the touch when its fill-conditioned EV (mid -
            #: COMPETITIVE delta - px) is >= 0, else one tick behind it
            #: (PASSIVE class). Never closer to the touch, never crossing.
            vt = valuation.value(side, own_bid, ctx)
            if vt is None or vt - own_bid - fee < 0:
                own_bid = own_bid - (C._dec(params.tick) or D("0.01"))  # noqa: SLF001
        if integ.passive_ticks:
            #: only ever FURTHER from the touch than the own-side bid
            own_bid = own_bid - (C._dec(params.tick) or D("0.01")) \
                * integ.passive_ticks                         # noqa: SLF001
        mx_px = None
        if mx_improve:
            #: DEFAULT-OFF maker IMPROVE (src/l5_btc5m_maker_exec.py): one
            #: tick better than the own touch, never crossing, EV re-checked
            mx_px = MX.improved_price(
                side=side, own_bid=own_bid, own_ask=own_ask,
                touch=bid if side == C.UP else ONE - ask,
                tick=C._dec(params.tick) or D("0.01"),   # noqa: SLF001
                fee=fee, px_hi=cfg.px_hi, valuation=valuation, vctx=ctx)
            if mx_px is not None:
                own_bid = mx_px
        guarded = inv[side][0] >= inv[C._other(side)][0]  # noqa: SLF001
        vctx, shrink_bad = ctx, False
        p_g, settle_bad = p, False
        if integ.settle and guarded:
            #: OPEN/EXTEND valuation from the settlement filter; missing or
            #: stale -> refuse (completion keeps the reference p)
            if ps is None:
                settle_bad = True
            else:
                p_g = ps
                vctx = dict(ctx, p_up=ps)
        if shrink_w is not None and guarded and not guard.conflict:
            sm = _side_mid(own_bid, own_ask)
            if sm is None:
                shrink_bad = True
            else:
                q_side = p_g if side == C.UP else ONE - p_g
                q_s = sm + (ONE - shrink_w) * (q_side - sm)
                vctx = dict(ctx, p_up=q_s if side == C.UP else ONE - q_s)
        v = valuation.value(side, own_bid, vctx)
        e = None if v is None else v - own_bid - fee
        other = C._other(side)                                # noqa: SLF001
        row = {"side": side, "maker_px": own_bid, "valuation":
               valuation.name, "value": v, "ev_per_ct": e,
               "held": inv[side][0], "other_held": inv[other][0]}
        if mx_px is not None:
            row["maker_improve"] = True
        if vctx is not ctx and shrink_w is not None and guarded:
            row["shrunk_p_up"] = vctx["p_up"]
            row["shrink_w"] = shrink_w
        if integ.settle and guarded:
            row["settle_p_up"] = ps
            if settle_bad:
                row["settle_why"] = ps_why
        vctxs[side] = vctx
        if dom:
            row["path_b_directional"] = e is not None and e >= 0
            row["dom_weight"] = dom_weight(
                t=tt, mid_side=ctx["mid"][side],
                falling=dom_trace["falling"].get(side))
            if not guarded:
                row["path_a_completion"] = "OK" if _pair_ok(
                    row, inv, side, own_bid, fee, cfg) else "DACC_PAIR_CEILING"
            if v is not None and ZERO < own_bid < ONE:
                row["payoff_table"] = [
                    {"q": _s(r_["q"]), "payoff": {k: _s(x) for k, x in
                                                   r_["payoff"].items()},
                     "worst": _s(r_["worst"]), "ev": _s(r_["ev"])}
                    for r_ in payoff_table(
                        held=qty_all, spend=spend, side=side,
                        price=own_bid, fee=fee, p_side=v)]
        if not integ.off:
            row["_guarded"], row["_p_side"] = guarded, (
                None if settle_bad else
                (p_g if side == C.UP else ONE - p_g))
        if fs_mode != "OFF" and dom:
            if dom_trace["falling"].get(side):
                fs_log[side] = falling_select(
                    side=side, own_ask=own_ask, t_left=t_left, book=book)
            else:
                fs_log[side] = {"would_admit": False, "features": None,
                                "reason": "FS_NOT_FALLING"}
            fs_admit[side] = fs_mode == "ON" and \
                fs_log[side]["would_admit"]
        own = [o for o in mine if o["side"] == side]
        det_bad = guarded and (detst.get(side) or {}).get("state") \
            == DET.DETERIORATION
        if det is not None:
            row["deterioration"] = (detst.get(side) or {}).get("state")
        if own and own[0]["id"] in queued_cancels and adverse.get(side):
            row["why"] = "DACC_ADVERSE_CANCEL"
        elif own and det_bad:
            o = own[0]
            if o["id"] not in queued_cancels \
                    and not o.get("cancel_pending"):
                orders.append({"op": "CANCEL", "id": o["id"],
                               "reason": "ACCUM_DETERIORATION"})
                queued_cancels.add(o["id"])
                row["why"] = "DACC_DETERIORATION_CANCEL"
            else:
                row["why"] = "DACC_RESTING"
        elif own:
            o = own[0]
            vo = valuation.value(side, o["price"], vctx)
            eo = None if vo is None else vo - o["price"] - fee
            pair_keep = integ.cycle and not guarded and _pair_ok(
                {}, inv, side, o["price"], fee, cfg)
            ev_low = (eo is None or eo < 0) if dom else (
                eo is None or eo < cfg.min_ev_per_ct)
            dom_rev = bool(dom and guarded
                           and dom_trace["falling"].get(side)
                           and not fs_admit.get(side))
            if ((not pair_keep and ev_low) or dom_rev
                    or o["price"] != own_bid or settle_bad) \
                    and o["id"] not in queued_cancels \
                    and not o.get("cancel_pending"):
                orders.append({"op": "CANCEL", "id": o["id"],
                               "reason": "ACCUM_REQUOTE"})
                row["why"] = "DACC_REQUOTE_CANCEL"
            else:
                row["why"] = "DACC_RESTING"
        elif any(o.get("op") == "PLACE" and o.get("side") == side
                 for o in orders):
            row["why"] = "DACC_CORE_ORDER_ON_SIDE"
        elif any(o["side"] == side for o in rest):
            row["why"] = "DACC_SIDE_HAS_RESTING"
        elif not (cfg.px_lo <= own_bid <= cfg.px_hi) \
                or own_bid < C.PRICE_MIN or own_bid > C.PRICE_MAX \
                or own_bid >= own_ask:
            row["why"] = "DACC_BOUNDARY_PRICE"
        elif settle_bad:
            row["why"] = "DACC_SETTLE_UNAVAILABLE"
        elif dom and dom_trace["falling"].get(side) \
                and not fs_admit.get(side) and not (
                not guarded and _pair_ok(row, inv, side, own_bid, fee, cfg)):
            #: lifecycle fix: no DIRECTIONAL add into a side whose mid is
            #: falling (fill_lifecycle.py: 95 of 140 directional fills were
            #: submitted into a falling side); completion stays allowed
            row["why"] = "DACC_SIDE_FALLING"
        elif dom and v is None and not (not guarded and _pair_ok(
                row, inv, side, own_bid, fee, cfg)):
            row["why"] = "DACC_NOT_MARKET_FAVOURED"
        elif dom and e is not None and e < 0 and not (
                not guarded and _pair_ok(row, inv, side, own_bid, fee, cfg)):
            row["why"] = "DACC_NEGATIVE_MARGINAL_EV"
        elif v is None and not (integ.cycle and not guarded and _pair_ok(
                row, inv, side, own_bid, fee, cfg)):
            row["why"] = "DACC_VALUATION_UNAVAILABLE"
        elif not dom and e is not None and e < cfg.min_ev_per_ct and not (
                integ.cycle and not guarded and _pair_ok(
                    row, inv, side, own_bid, fee, cfg)):
            row["why"] = "DACC_EV_NOT_POSITIVE"
        else:
            row["why"] = "DACC_CANDIDATE"
            if guarded and adverse.get(side):
                row["why"] = "DACC_ADVERSE_MOVE"
            elif det_bad:
                row["why"] = "DACC_DETERIORATION"
            elif guarded and guard.conflict:
                row["why"] = "DACC_GUARD_CONFIG_CONFLICT"
            elif shrink_bad:
                row["why"] = "DACC_MID_UNREADABLE"
            elif edge_max is not None and guarded:
                # OPEN/EXTEND on the unmatched (or would-be) residual side;
                # completion on the short side is never guarded
                q_side = p_g if side == C.UP else ONE - p_g
                m = _side_mid(own_bid, own_ask)
                if m is None:
                    row["edge_guard"] = "DACC_MID_UNREADABLE"
                    if edge_shadow:
                        row["would_block"] = "DACC_MID_UNREADABLE"
                    else:
                        row["why"] = "DACC_MID_UNREADABLE"
                else:
                    edge = q_side - m
                    row["model_mid_edge"] = edge
                    row["model_mid_edge_max"] = edge_max
                    if edge > edge_max:
                        if edge_shadow:
                            row["would_block"] = "DACC_MODEL_MID_EDGE"
                        else:
                            row["why"] = "DACC_MODEL_MID_EDGE"
            if row["why"] == "DACC_CANDIDATE" and guarded and integ.policy:
                pr = _policy_refusal(integ.policy, side=side, flat=flat,
                                     p_side=row["_p_side"], px=own_bid,
                                     e=e, t_left=t_left, cfg=cfg,
                                     orders=orders)
                if pr is not None:
                    row["why"] = pr
        cands.append(row)

    if mine:
        for c in cands:
            if c["why"] == "DACC_CANDIDATE":
                c["why"] = "DACC_ONE_ORDER_AT_A_TIME"
    base = {"p_up": p, "t_left_s": t_left, "valuation": valuation.name,
            "spend_usd": spend, "filled_cost_usd": filled_cost,
            "commitments_usd": committed, "gross_ceiling_usd":
            cfg.gross_ceiling_usd, "loss_cap": loss_cap,
            "imbalance": qty_all[C.UP] - qty_all[C.DOWN],
            "resting_qty": {k: _s(v) for k, v in pend_qty.items()},
            "worst_now": worst_loss(ZERO),
            "candidates": [{k: _s(v) for k, v in c.items()
                            if not k.startswith("_")} for c in cands]}
    if fs_log:
        base["falling_select"] = {"mode": fs_mode, "sides": fs_log}
    if guard != GuardConfig():
        base["dacc_variant"] = guard.variant()
    if integ.cycle:
        base["ledger"] = FE.payoff_ledger(
            held={s_: qty_all[s_] for s_ in C.SIDES}, filled_cost=filled_cost,
            committed=committed, fees=pend_fees)
    if integ.passive_ticks:
        base["passive_ticks"] = integ.passive_ticks
    if dom_trace is not None:
        base["market_dominance"] = dom_trace
    if det is not None:
        base["deterioration"] = {s_: {k: _s(v) for k, v in d.items()}
                                 for s_, d in detst.items()}
    if not integ.off:
        base["integrated"] = {
            "settle_filter": integ.settle, "payoff_sizing": integ.payoff,
            "action_eval": integ.action_eval, "policy": integ.policy}
        if integ.marginal or integ.selective:
            base["integrated"].update(marginal_sizing=integ.marginal,
                                      marginal_p=integ.marginal_p,
                                      selective_exec_eval=integ.selective)
        if integ.selective:
            base["selective_exec"] = _selective_eval(
                bid=bid, ask=ask, t_left=t_left, ps=ps, mid_up=mid_up)
        if integ.settle:
            base["integrated"]["settle_p_up"] = _s(ps)
            base["integrated"]["settle_why"] = ps_why

    def action_eval(chosen_side=None, chosen_q=None, chosen_px=None):
        if not integ.action_eval:
            return {}
        return {"action_eval": _action_eval(
            cands, vctxs=vctxs, valuation=valuation, qty_all=qty_all,
            spend=spend, fee=fee, bid=bid, ask=ask, params=params, cfg=cfg,
            mine=mine, clip=clip, chosen_side=chosen_side,
            chosen_q=chosen_q, chosen_px=chosen_px)}
    acted = [c for c in cands if c["why"] in ("DACC_REQUOTE_CANCEL",
                                              "DACC_ADVERSE_CANCEL",
                                              "DACC_DETERIORATION_CANCEL")]
    best = [c for c in cands if c["why"] == "DACC_CANDIDATE"]
    if not best:
        return _trace(action="CANCEL" if acted else "NONE",
                      why=acted[0]["why"] if acted else "DACC_NO_CANDIDATE",
                      **base, **action_eval())
    if dom:
        #: completion inside the pair ceiling first, then the side the
        #: market favours (dominance weight), then EV; both sides are
        #: re-evaluated every step, no anchoring to earlier prices
        c = max(best, key=lambda r: (bool(r.get("pair_complete")),
                                     r["dom_weight"], r["ev_per_ct"]
                                     if r["ev_per_ct"] is not None else ZERO,
                                     r["side"] == C.UP))
    elif integ.policy == "ECONOMIC_PAIRING" or integ.cycle:
        #: a completion (short side) with positive EV is preferred
        c = max(best, key=lambda r: (not r["_guarded"], r["ev_per_ct"],
                                     r["side"] == C.UP))
    else:
        c = max(best, key=lambda r: (r["ev_per_ct"], r["side"] == C.UP))
    side, px, e = c["side"], c["maker_px"], c["ev_per_ct"]
    if e is None:
        e = ZERO          # cycle completion admitted on pair cost alone
    other = C._other(side)                                    # noqa: SLF001

    # ---- size scales with marginal EV (and time left), then hard caps
    f_edge = min(ONE, e / cfg.full_ev_per_ct)
    f_time = min(ONE, D(repr(max(0.0, (t_left - cfg.min_t_left_s)
                                 / cfg.taper_s))))
    want = C._floor_qty(clip * f_edge * max(f_time, D("0.25")) / px,  # noqa: SLF001
                        params)
    if dom:
        #: path (b): EV-scaled up to the clip; path (a): the deficit. The
        #: pair ceiling never limits (b); caps below bind both.
        #: EV is a SIZING input, not a veto: ~0 EV -> minimum presence
        share = max(DOM_MIN_SHARE, c["dom_weight"] * max(
            D("0.5"), min(ONE, max(ZERO, f_edge))))
        want_b = C._floor_qty(clip * share / px, params) \
            if c["ev_per_ct"] is not None and c["ev_per_ct"] >= 0 \
            and (not dom_trace["falling"].get(side)
                 or fs_admit.get(side)) else ZERO  # noqa: SLF001
        want_a = C._floor_qty(qty_all[other] - qty_all[side], params) \
            if not c.get("_guarded") and c.get("pair_complete") else ZERO  # noqa: SLF001
        want = max(want_a, want_b)
    elif integ.cycle:
        if not c.get("_guarded"):
            #: completion: exactly the deficit, never more (caps cut it)
            want = C._floor_qty(qty_all[other] - qty_all[side], params)  # noqa: SLF001
        else:
            #: two-way: EV-scaled up to the clip, no time-taper floor
            want = C._floor_qty(clip * max(ZERO, f_edge) / px, params)  # noqa: SLF001
    if integ.policy is not None and c.get("_guarded"):
        want = C._floor_qty(want * _size_factor(integ.policy, t_left),  # noqa: SLF001
                            params)
    restp = rest + [{"side": s_, "price": pp, "qty": qq}
                    for s_, pp, qq in pending[len(rest):]]
    side_committed = C._side_committed_usd(side, inv, rest) + sum(  # noqa: SLF001
        (pp * qq for s_, pp, qq in pending[len(rest):] if s_ == side), ZERO)

    def binding(q):
        if px * q > clip:
            return "DACC_CLIP"
        if spend + (px + fee) * q > cfg.gross_ceiling_usd:
            return "DACC_GROSS_CEILING"
        if side_committed + px * q > side_cap:
            return "DACC_SIDE_CAP"
        if C._prospective_unmatched_usd(side, px, q, inv, restp) > unm_cap:  # noqa: SLF001
            return "DACC_UNMATCHED_CAP"
        if worst_loss((px + fee) * q) > loss_cap:
            return "DACC_WINDOW_WORST_CASE"
        if filled_cost + committed + px * q > exp_cap:
            return "DACC_EXPOSURE_CAP"
        return None

    # largest q <= want on the min_qty grid that satisfies every constraint
    step = params.min_qty
    n_hi = int((want / step).to_integral_value(rounding="ROUND_FLOOR"))
    first_bind = binding(want) if want >= params.min_qty else "DACC_SIZE_ZERO"
    q = None
    lo, hi = 1, n_hi
    while lo <= hi:                       # constraints are monotone in q
        mid = (lo + hi) // 2
        qq = C._floor_qty(step * mid, params)                 # noqa: SLF001
        if qq >= params.min_qty and binding(qq) is None:
            q, lo = qq, mid + 1
        else:
            hi = mid - 1
    if q is None and dom and want >= params.min_qty:
        return _trace(action="CANCEL" if acted else "NONE",
                      why="DACC_ROOM_EXHAUSTED", binding=first_bind,
                      side=side, want_qty=want, ev_per_ct=e, **base,
                      **action_eval())
    if q is None:
        return _trace(action="CANCEL" if acted else "NONE",
                      why=first_bind or "DACC_SIZE_BELOW_MIN", side=side,
                      want_qty=want, ev_per_ct=e, **base, **action_eval())
    payoff_trace = None
    if integ.payoff and c.get("_guarded"):
        #: PAYOFF-AWARE RESIDUAL SIZING (OPEN/EXTEND only; completion keeps
        #: the baseline). Never larger than the baseline q.
        q_base = q
        headroom = loss_cap - worst_loss(ZERO)
        v_side = c["value"]
        f_k = KELLY_FRACTION * max(ZERO, v_side - px - fee) / (ONE - px) \
            if px < ONE else ZERO
        cap_usd = f_k * max(ZERO, headroom)
        if integ.policy == "LATE_HIGH_PROB":
            #: tail check: the adverse-outcome loss of this order may use
            #: at most LATE_HIGH_TAIL_SHARE of the remaining loss room
            cap_usd = min(cap_usd, LATE_HIGH_TAIL_SHARE * max(ZERO, headroom))
        q_pay = C._floor_qty(cap_usd / (px + fee), params)   # noqa: SLF001
        payoff_trace = {"q_base": q_base, "q_payoff": q_pay,
                        "kelly_fraction": f_k, "loss_headroom_usd": headroom,
                        "taker_fee_ref_per_ct": taker_fee_per_ct(v_side)}
        q = min(q, q_pay)
        if q < params.min_qty or q <= 0:
            return _trace(action="CANCEL" if acted else "NONE",
                          why="DACC_PAYOFF_SIZE_ZERO", side=side,
                          want_qty=want, ev_per_ct=e,
                          payoff_sizing={k: _s(v) for k, v in
                                         payoff_trace.items()},
                          **base, **action_eval())
        v_post = {s_: qty_all[s_] + (q if s_ == side else ZERO) - spend
                  - (px + fee) * q for s_ in C.SIDES}
        p_s = v_side
        ev_post = p_s * v_post[side] + (ONE - p_s) * v_post[other]
        ev_pre = p_s * (qty_all[side] - spend) + (ONE - p_s) * (
            qty_all[other] - spend)
        payoff_trace.update(q=q, ev_marginal_usd=ev_post - ev_pre,
                            worst_post_fill_usd=min(v_post.values()))
        if ev_post - ev_pre <= 0 or -min(v_post.values()) > loss_cap:
            return _trace(action="CANCEL" if acted else "NONE",
                          why="DACC_PAYOFF_EV_NOT_POSITIVE", side=side,
                          want_qty=want, ev_per_ct=e,
                          payoff_sizing={k: _s(v) for k, v in
                                         payoff_trace.items()},
                          **base, **action_eval())
    if integ.action_eval and not integ.passive_ticks:
        #: decision part of ACTION_EVAL: IMPROVE (+1 tick, still passive)
        #: replaces JOIN only when its modelled per-contract net EV is
        #: strictly higher and every hard constraint still holds at the
        #: better price. Fill probability is not modelled, so this is rare.
        tick = C._dec(params.tick) or D("0.01")               # noqa: SLF001
        own_ask_c = ask if side == C.UP else ONE - bid
        pi = px + tick
        if pi < own_ask_c and pi <= cfg.px_hi and pi <= C.PRICE_MAX:
            vi = valuation.value(side, pi, vctxs.get(side) or ctx)
            if vi is not None and vi - pi - fee > e:
                px0 = px
                px = pi
                if binding(q) is not None:
                    px = px0
                else:
                    e = vi - pi - fee
    marginal_trace = None
    if integ.marginal and c.get("_guarded"):
        #: MARGINAL PORTFOLIO SIZING (OPEN/EXTEND only; completion is never
        #: refused). Fill-conditioned payoff-vector EV; only shrinks/refuses.
        own_bid_c = bid if side == C.UP else ONE - ask
        own_ask_c = ask if side == C.UP else ONE - bid
        sm = _side_mid(own_bid_c, own_ask_c)
        p_set = None if ps is None else (ps if side == C.UP else ONE - ps)
        p_src = p_set if integ.marginal_p == "SETTLE" else sm
        fpe = FP.estimate(side, px, bid=bid, ask=ask, time_left_s=t_left)
        cls = fpe.get("class") or "UNKNOWN"
        got = FE.marginal_size(
            held=qty_all, spend=spend, side=side, price=px, q_base=q,
            p_side=p_src, p_fill=fpe.get("p_fill"), cls=cls, fee=fee,
            loss_cap=loss_cap, min_qty=params.min_qty, p_side_mid=sm)
        marginal_trace = {k: (_s(v) if not isinstance(v, dict) else
                              {kk: _s(vv) for kk, vv in v.items()})
                          for k, v in got.items()}
        marginal_trace.update(p_source=integ.marginal_p, p_settle=_s(p_set),
                              p_mid=_s(sm))
        qm = got["q"]
        if got.get("why") is not None or qm <= 0 or qm < params.min_qty:
            return _trace(action="CANCEL" if acted else "NONE",
                          why=got.get("why") or "DACC_MARGINAL_FLOOR",
                          side=side, want_qty=want, ev_per_ct=e,
                          marginal_sizing=marginal_trace,
                          **base, **action_eval())
        q = min(q, qm)
    held_after = qty_all[side] + q
    if qty_all[side] == 0 and qty_all[other] == 0:
        role = "OPEN"
    elif qty_all[side] >= qty_all[other]:
        role = "EXTEND"
    elif held_after > qty_all[other]:
        role = "SWITCH"
    else:
        role = "COMPLETE"
    #: payoff vector at settlement if NOTHING outstanding fills (payout of
    #: filled inventory only; every commitment charged as cost) and, for
    #: the candidate, IF it fills (its payout then counts)
    v_before = {s: qty_all[s] - spend for s in C.SIDES}
    v_if_fill = {s: qty_all[s] + (q if s == side else ZERO) - spend
                 - (px + fee) * q for s in C.SIDES}
    orders.append(dict(C._place(side, px, q, C.ACCUM_REASON,  # noqa: SLF001
                                post_only=True),
                       strategy=C.ACCUM_STRATEGY))
    return _trace(
        action="PLACE", why=C.ACCUM_REASON, side=side, price=px, qty=q,
        role=role, want_qty=want, ev_per_ct=e, marginal_ev_usd=e * q,
        binding=(first_bind if q < want else
                 "DACC_CLIP" if f_edge >= 1 and f_time >= 1 else None),
        spend_after_usd=spend + (px + fee) * q,
        payoff_before={k: _s(v) for k, v in v_before.items()},
        payoff_if_candidate_fills={k: _s(v) for k, v in v_if_fill.items()},
        worst_after=worst_loss((px + fee) * q),
        **({"payoff_sizing": {k: _s(v) for k, v in payoff_trace.items()}}
           if payoff_trace is not None else {}),
        **({"marginal_sizing": marginal_trace}
           if marginal_trace is not None else {}),
        **base, **action_eval(side, q, px))


def _selective_eval(*, bid, ask, t_left, ps, mid_up):
    """L5_BTC5M_SELECTIVE_EXEC_EVAL: per side, PASSIVE / COMPETITIVE maker
    and TAKER counterfactual with fill-conditioned EV under the settle
    filter p (when available) and under the mid. LOGGING ONLY."""
    out = {"label": "MODELED; logging only; TAKER never executed",
           "sides": []}
    for side in C.SIDES:
        ob = bid if side == C.UP else ONE - ask
        oa = ask if side == C.UP else ONE - bid
        row = {"side": side}
        for name, pu in (("settle", ps), ("mid", mid_up)):
            if pu is None:
                row[name] = None
                continue
            p_s = pu if side == C.UP else ONE - pu
            try:
                row[name] = FE.selective_alternatives(
                    p_side=float(p_s), own_bid=float(ob), own_ask=float(oa),
                    time_left_s=t_left)
            except Exception:                                  # noqa: BLE001
                row[name] = None
        out["sides"].append(row)
    return out


def _action_eval(cands, *, vctxs, valuation, qty_all, spend, fee, bid, ask,
                 params, cfg, mine, clip, chosen_side, chosen_q, chosen_px):
    """UNIFIED ACTION EVALUATION (L5_BTC5M_ACTION_EVAL). Per side: passive
    maker JOIN (own bid), competitive maker IMPROVE (+1 tick, still below
    the own ask), CANCEL (own resting accumulation order), HOLD, and TAKER
    (own ask, Tier-1 fee) as a COUNTERFACTUAL ONLY -- computed and logged,
    never executed. Net EV = q * (value - price - fee) per alternative, with
    the settlement payoff vector if it fills (resting orders are cost, never
    payout). Fill probability is NOT modelled, so IMPROVE can only win if
    the valuation rises by more than a tick at the better price. The
    decision taken is the step's own (`chosen`); this records the menu."""
    tick = C._dec(params.tick) or D("0.01")                   # noqa: SLF001
    out = {"label": "MODELED alternatives; TAKER is counterfactual only "
                    "(never executed)", "sides": []}

    def vec(side, px, q, f):
        return {s_: _s(qty_all[s_] + (q if s_ == side else ZERO) - spend
                       - (px + f) * q) for s_ in C.SIDES}
    for c in cands:
        side = c["side"]
        own_bid = c["maker_px"]
        own_ask = ask if side == C.UP else ONE - bid
        vctx = vctxs.get(side)
        q = chosen_q if (chosen_side == side and chosen_q) else \
            C._floor_qty(clip / own_bid, params) if own_bid > 0 else ZERO  # noqa: SLF001
        alts = [{"action": "HOLD", "net_ev_usd": "0",
                 "payoff_if_fill": vec(side, ZERO, ZERO, ZERO)}]
        if any(o["side"] == side for o in mine):
            alts.append({"action": "CANCEL", "net_ev_usd": "0",
                         "payoff_if_fill": vec(side, ZERO, ZERO, ZERO)})
        for name, px, f, execd in (
                ("MAKER_JOIN", own_bid, fee, True),
                ("MAKER_IMPROVE", own_bid + tick, fee,
                 own_bid + tick < own_ask and own_bid + tick <= cfg.px_hi),
                ("TAKER_COUNTERFACTUAL", own_ask, None, False)):
            try:
                v = valuation.value(side, px, vctx) if vctx else None
            except Exception:                                  # noqa: BLE001
                v = None
            if f is None:
                f = taker_fee_per_ct(v) if v is not None else None
                f_floor = (taker_fee_per_ct(v, TAKER_THETA_EXEC_FLOOR)
                           if v is not None else None)
            else:
                f_floor = None
            row = {"action": name, "price": _s(px), "qty": _s(q),
                   "value": _s(v), "fee_per_ct": _s(f),
                   "executable": bool(execd) and name != "TAKER_COUNTERFACTUAL"}
            if f_floor is not None:
                row["fee_per_ct_exec_floor_0_11"] = _s(f_floor)
            if v is not None and f is not None and q:
                row["net_ev_usd"] = _s((v - px - f) * q)
                row["payoff_if_fill"] = vec(side, px, q, f)
            alts.append(row)
        chosen = ("MAKER_JOIN" if chosen_side == side and chosen_px == own_bid
                  else "MAKER_IMPROVE" if chosen_side == side
                  else "HOLD")
        out["sides"].append({"side": side, "why": c.get("why"),
                             "chosen": chosen, "alternatives": alts})
    return out


def decide_logged_state(state: Mapping[str, Any],
                        env: Optional[Mapping[str, str]] = None,
                        res: Optional[Dict[str, Any]] = None
                        ) -> Dict[str, Any]:
    """Pure entry point for offline counterfactuals: the exact live
    `accumulate` decision for one logged state. `state` holds accumulate's
    keyword inputs (book, t_in_window_s, inventory, resting, params, p_up,
    p_age_s, loss_room_usd, accumulation, valuation, cfg). Guard options
    come from `env` (a mapping; never os.environ when given); the DACC flag
    is taken as ON. An invalid guard config fails closed exactly as live.

    The integrated-controller flags (L5_BTC5M_VALUATION_SETTLE_FILTER,
    L5_BTC5M_DACC_PAYOFF_SIZING, L5_BTC5M_ACTION_EVAL,
    L5_BTC5M_POLICY_VARIANT) are also read from `env` only, so one
    chronological counterfactual can run every preset through the live
    code. The settlement-filter estimate, when used, is
    `state["accumulation"]["settle"]` (the executor puts it there live);
    `SF.estimate` builds it offline from the logged 1-s series."""
    res = dict(res or {"action": C.HOLD_OR_SKIP, "why": "OFFLINE",
                       "orders": [], "evaluation": {}})
    try:
        g = guard_from_env(env or {})
    except ValueError:
        w = C.accumulation_withdraw(res, resting=state.get("resting"),
                                    why="DACC_EDGE_CONFIG_INVALID")
        w["evaluation"]["accumulation"]["dynamic"] = True
        return w
    try:
        ig = integ_from_env(env or {})
    except ValueError:
        w = C.accumulation_withdraw(res, resting=state.get("resting"),
                                    why="DACC_INTEG_CONFIG_INVALID")
        w["evaluation"]["accumulation"]["dynamic"] = True
        return w
    return accumulate(res, **dict(state), guard=g, flag_on=True, integ=ig)
