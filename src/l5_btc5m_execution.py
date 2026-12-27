"""Default-off execution adapter for PMUS BTC 5-minute up/down.

AUTHORIZED BY THE SAME MECHANISM AS THE 15-MINUTE STRATEGY. Every order
spends `l5_live_authorization.claim_btc5m_submission` immediately before
`submit`: the owner's approval document must name the 5-minute series and
enumerate this window, the strategy's exposure and settled day result must
be inside that document's limits, the shared submission budgets must have
room, and the order's own single-use lock is created and fsynced before the
wire. There is no other way for this module to send an order (owner
decision, 2026-11-11: "do not create a second, weaker authorization path").
The local switches below (`L5_BTC5M_LIVE`, `L5_BTC5M_MARKET`,
`L5_BTC5M_NOT_AFTER`) are an ADDITIONAL lock in front of that claim; they
authorize nothing on their own.

It was a prototype outside src/ until that claim existed. The guards that
kept it out (`tests/test_l5_one_submission_claim.py`) now list it as a
submission site with its claim, and still fail for any path without one.

NOT YET A SERVICE. Nothing imports this module and no image copies it: it
needs a runner that builds a venue transport for the window, installs
`owns_venue_order_id` as that transport's cancel-ownership test, supplies
an INDEPENDENT probability (the controller places nothing on the book mid
alone), and calls `settle` with the venue's own settlement.

`Btc5mExecutor` carries the decisions of the pure controller
(`l5_btc5m_controller.decide`) to a transport for ONE exactly named
5-minute market, and owns only the orders it created itself.

WHAT IT MAY TOUCH. Five transport calls and one attribute, nothing else:
`submit`, `cancel`, `order`, `open_orders`, `positions`, and a read of
`armed`. It holds no credentials and builds no transport. Every cancel names
one venue order id taken from this executor's own ledger; there is no sweep
and no cancel-all. An order whose client id does not start with `b5m-` AND
appear in this ledger is never cancelled, polled or booked, so an order of
the 15-minute executor (`l5f-`) is invisible here except as account
exposure.

OFF UNLESS THE OWNER SAYS SO. A submission needs all of: the arm token, the
exact market slug, a 5-minute slug, an unexpired NOT_AFTER, both shared
halts released, a clean ledger, an armed transport, and a readable shared
account ceiling. Anything else sends nothing; the order that would have
gone is reported under `would_submit`.

THE SHARED HALTS ARE READ AS THE 15-MINUTE SERVICE READS THEM, so the same
variable can never mean "halted" there and "running" here:
`L5_LIVE_HALT` blocks on any non-empty value (so on "1"), and
`L5_SHADOW_ONLY` blocks on anything but exactly "0" (so on "1", and when
unset).

THE LEDGER IS THE RECORD. One JSON file, replaced atomically. An order is
written to it (state NEW) BEFORE `submit` is called, so a crash between the
two leaves a row that says an order may exist rather than no row at all.
A row whose fate cannot be read is UNCERTAIN, and one UNCERTAIN row stops
every new submission until a later poll reads it cleanly. An unreadable
ledger is never overwritten and never trusted: nothing is submitted.

ACCOUNTING LABELS. Fills are booked from the venue's own cumulative
quantity at the order's own limit price (a post-only maker buy fills at its
limit). `settle` is settlement ARITHMETIC over those booked fills; it is
realized only when the venue credits the redemption. No rebate or reward is
assumed anywhere in this module.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from src import l5_btc5m_controller as C
from src import l5_live_authorization as AUTH
from src import l5_origin as ORIGIN
from src import l5_persistent_mode as PMODE
from src import l5_shared_reservation as RESV
from src import l5_btc5m_attribution as ATTR
from src import l5_btc5m_hard_expiry as HX
from src import l5_btc5m_boundary_stop as BSTOP

D = Decimal
ZERO = D("0")
CENT = D("0.01")

#: WHICH 5-MINUTE STRATEGY THIS PROCESS IS.
#:
#: Was the constant ORIGIN.BTC5M. One process still trades ONE series --
#: that has not changed and is not negotiable, because the coid prefix is
#: how the ownership registry tells lanes apart. What changed is that the
#: series is chosen by configuration instead of being welded in, so ETH,
#: SOL and XRP need another SERVICE rather than another executor.
#:
#: UNSET IS BTC5M, so every existing deployment is unchanged.
#:
#: IT REFUSES AT IMPORT, which is deliberate: a service that cannot say
#: which series it trades must not start, and a bad value here would
#: otherwise surface as orders placed under the wrong strategy's coid
#: prefix -- indistinguishable in the ownership registry, which is what
#: the watchdog latches on.
#:   * an unregistered name refuses;
#:   * a name whose horizon is not 300s refuses, so this executor can
#:     never be pointed at the 15-minute lane and write b5m- orders into
#:     the other strategy's series.
STRATEGY_ENV = "L5_5M_STRATEGY"


def _strategy() -> str:
    want = str(os.environ.get(STRATEGY_ENV, "")).strip().upper()
    if not want:
        return ORIGIN.BTC5M
    if want not in ORIGIN.STRATEGY_SERIES:
        raise ValueError(
            "%s=%r is not a registered strategy; known: %s"
            % (STRATEGY_ENV, want, sorted(ORIGIN.STRATEGY_SERIES)))
    if ORIGIN.STRATEGY_HORIZON_S.get(want) != 300.0:
        raise ValueError(
            "%s=%r is a %ss series; this executor is the FIVE-MINUTE one "
            "and must not trade another lane's series"
            % (STRATEGY_ENV, want, ORIGIN.STRATEGY_HORIZON_S.get(want)))
    return want


STRATEGY = _strategy()
COID_PREFIX = ORIGIN.STRATEGY_COID_PREFIX[STRATEGY]
MARKET_PREFIX = ORIGIN.STRATEGY_SERIES[STRATEGY]
LIVE_ENV = "L5_BTC5M_LIVE"
ARM_TOKEN = "ARMED_BY_OWNER"
MARKET_ENV = "L5_BTC5M_MARKET"
NOT_AFTER_ENV = "L5_BTC5M_NOT_AFTER"
HALT_ENV = "L5_LIVE_HALT"
SHADOW_ONLY_ENV = "L5_SHADOW_ONLY"
ACCOUNT_CAP_ENV = "L5_ACCOUNT_MAX_EXPOSURE_USD"
#: WHICH ENTRY RULE THE CONTROLLER RUNS. "ACCUMULATE" selects favorite
#: accumulation; anything else (including unset) keeps the original
#: edge-gated rule, so a deployment changes no behaviour until the owner
#: sets this variable. It selects a STRATEGY; it authorizes nothing: every
#: cap, both halts, the arm token and the per-order authorization claim are
#: unchanged and still apply to each order in either mode.
ENTRY_MODE_ENV = "L5_BTC5M_ENTRY_MODE"

#: THE MEASURED-RATE ENTRY GATE. OFF unless exactly "ON".
#:
#: WHY IT EXISTS. `straddle_probability` reads p_pair_natural and
#: p_complete from the environment; its docstring calls them "measured
#: rates" and nothing measures them. Over 148 AUTHENTICATED BTC15m
#: settlements the same two-sided maker mechanism prices at p_pair
#: 0.3716, pair margin +$0.1746, residual -$0.1375, so EV -$0.0190 a
#: market and a one-sigma lower bound of -$0.0750. On the bound that the
#: $1/share placeholders imply it is -$0.3392 instead -- a 15.8x
#: difference, and the gate must not be fed the wrong one.
#:
#: IT CAN ONLY EVER REFUSE. With no rate document it refuses; with rows
#: it refuses unless `ev_lower` clears the floor. There is no input that
#: makes it admit an order the existing chain would have refused, which
#: is why switching it on cannot widen what this executor may do.
#:
#: NOT WIRED TO BTC5m's OWN HISTORY YET, because BTC5m has none: its
#: ledger is on l5-btc5m-live's volume and holds one known fill (0.52
#: DOWN at 0.5700, $0.2964, 1930z, never completed). Until that lane
#: settles rows of its own, the honest setting is OFF, and ON refuses
#: everything -- which is the correct answer to "may we open on
#: unmeasured economics", not a malfunction.
MEASURED_ENTRY_GATE_ENV = "L5_BTC5M_MEASURED_ENTRY_GATE"
MEASURED_ENTRY_ROWS_ENV = "L5_BTC5M_MEASURED_ENTRY_ROWS"
MEASURED_ENTRY_MIN_EV_ENV = "L5_BTC5M_MEASURED_ENTRY_MIN_EV_USD"


def measured_entry_gate_on() -> bool:
    """ON only on an exact match, like every other gate here."""
    return str(os.environ.get(MEASURED_ENTRY_GATE_ENV, "")).strip() == "ON"


def measured_entry_refusal() -> Optional[str]:
    """Reason a new OPENING is refused on measured rates, or None.

    FAIL CLOSED AT EVERY STEP: gate on but no rows path, an unreadable
    path, a path that will not parse, too few authenticated rows, or an
    `ev_lower` that does not clear the floor -- each refuses. Only a
    readable file with enough authenticated rows AND a lower bound above
    the floor returns None.
    """
    if not measured_entry_gate_on():
        return None
    path = str(os.environ.get(MEASURED_ENTRY_ROWS_ENV, "")).strip()
    if not path:
        return "MEASURED_ENTRY_ROWS_UNSET"
    #: THE IMPORT IS ITS OWN FAILURE MODE, reported under its own name.
    #: Folded in with the file read it surfaced as
    #: MEASURED_ENTRY_ROWS_UNREADABLE:ImportError -- a refusal, so safe,
    #: but one that sends an operator to look at the rows file for a
    #: problem in the image. `test_lazy_src_imports_on_the_live_path_are_
    #: shipped` caught the missing COPY; this keeps the diagnosis honest
    #: if it ever happens again.
    try:
        from src import l5_measured_entry_rates as MER
    except BaseException as exc:                           # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return "MEASURED_ENTRY_MODULE_UNAVAILABLE:%s" % type(exc).__name__
    try:
        rows = []
        with open(path) as fh:
            for line in fh:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    except BaseException as exc:                           # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return "MEASURED_ENTRY_ROWS_UNREADABLE:%s" % type(exc).__name__
    try:
        est = MER.estimate(rows)
        floor = os.environ.get(MEASURED_ENTRY_MIN_EV_ENV, "0")
        verdict = MER.entry_is_justified(est, min_ev_usd=floor)
    except BaseException as exc:                           # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return "MEASURED_ENTRY_UNAVAILABLE:%s" % type(exc).__name__
    if verdict.get("justified"):
        return None
    return "MEASURED_ENTRY_EV:%s" % (verdict.get("why") or "REFUSED")
#: ACCUMULATE only: how many of our own entry orders may rest at once.
MAX_RESTING_ENV = "L5_BTC5M_MAX_RESTING_ENTRIES"
#: dollars per entry. Tunable WITHOUT a code change because the clip trades
#: order count against how much of the ceiling actually gets used -- measured
#: on the 142-window tape: $0.06 places 2,239 entries and fills 86.7% of the
#: cap, $0.10 places 1,256 and fills 82.3%, $0.15 places 957 and fills 94.5%.
#: It does NOT change the net: every one of those settles at about -$0.020 a
#: window, because the loss is per share and not a capacity problem.
CLIP_USD_ENV = "L5_BTC5M_CLIP_USD"
#: STRADDLE only; see `straddle_price`. Absent means the mode cannot trade.
STRADDLE_PRICE_ENV = "L5_BTC5M_STRADDLE_PRICE"
#: STRADDLE only: a comma-separated ladder, e.g. "0.05,0.06,0.07". Absent
#: means the single `STRADDLE_PRICE_ENV` rung.
STRADDLE_RUNGS_ENV = "L5_BTC5M_STRADDLE_RUNGS"
#: STRADDLE only: BOUNDED REPEATED ENTRIES. Absent or not "YES" keeps the
#: one-fill-per-side lockout, which is the historical behaviour.
STRADDLE_REPEAT_ENV = "L5_BTC5M_STRADDLE_REPEAT"
#: STRADDLE only, and BOTH are REQUIRED when repetition is enabled: the
#: controller refuses the mode outright without them, because repeated
#: entry with no unmatched ceiling is a directional bet wearing a
#: straddle's clothes.
STRADDLE_MAX_SIDE_USD_ENV = "L5_BTC5M_STRADDLE_MAX_SIDE_USD"
STRADDLE_MAX_UNMATCHED_USD_ENV = "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD"
#: THE ONE COMPARISON OVER EVERY ALTERNATIVE. Absent or not "YES" keeps
#: the narrower completion branch, which is the historical behaviour.
#: Without a reader this sat at its dataclass default forever -- the
#: defect that kept the entry-EV rates unset and the late favourite
#: silent, and that I reintroduced here.
INVENTORY_RANKING_ENV = "L5_BTC5M_INVENTORY_RANKING"
#: a ranker that could price nothing must not veto the completion
RANKER_VACUOUS_ENV = "L5_BTC5M_RANKER_VACUOUS_HOLD"
#: The expected value we will PAY to remove a worst case, in dollars.
#: Absent means NO budget, which `rank` treats as refusing any
#: alternative whose EV give-up cannot be measured.
COMPLETION_EV_GIVEUP_ENV = "L5_BTC5M_COMPLETION_EV_GIVEUP_USD"
#: a give-up larger than this is not a risk decision, it is a donation.
COMPLETION_EV_GIVEUP_MAX = D("0.10")

#: STRADDLE only: THE ENTRY-EV GATE'S THREE MEASURED RATES.
#:
#: These had NO READER. `Params` declares all three as None and
#: documents None as the value that REFUSES -- so the gate returned
#: ENTRY_EV_P_PAIR_NATURAL_NOT_SET on every step of every window and the
#: mode could not open a single leg. It is the same defect that silently
#: disabled the late favourite, in the same module, for the same reason:
#: a param with no env reader sits at its dataclass default forever, and
#: "refused every time" reads identically to "no opportunity" in a log.
#:
#: THEY STAY REFUSING BY DEFAULT. The gate exists so a rung is bought
#: because it is worth buying; a default rate would manufacture the very
#: edge it tests for. The owner sets them deliberately. Measured over
#: 503 shadow windows, for reference and NOT as a default:
#: p_pair_natural 0.070, p_complete 0.131, p_lone_win 0.0981.
STRADDLE_P_PAIR_NATURAL_ENV = "L5_BTC5M_STRADDLE_P_PAIR_NATURAL"
STRADDLE_P_COMPLETE_ENV = "L5_BTC5M_STRADDLE_P_COMPLETE"
STRADDLE_P_LONE_WIN_ENV = "L5_BTC5M_STRADDLE_P_LONE_WIN"
#: WHAT BASIS THOSE THREE RATES WERE MEASURED ON. The entry-EV gate needs
#: them CONDITIONAL ON OUR ORDER HAVING FILLED; an unconditional rate is a
#: different number and using one is the defect below.
STRADDLE_P_BASIS_ENV = "L5_BTC5M_STRADDLE_P_BASIS"
P_BASIS_CONDITIONAL = "CONDITIONAL_ON_FILL"
#: the fee charged against a rung in the gate's arithmetic, and the edge
#: a rung must clear after it. Both default to zero, which is the
#: historical value and the conservative direction for the second
#: (a zero minimum admits any non-negative EV; raising it narrows).
STRADDLE_FEE_PER_SHARE_ENV = "L5_BTC5M_STRADDLE_FEE_PER_SHARE"
STRADDLE_MIN_EV_ENV = "L5_BTC5M_STRADDLE_MIN_EV_PER_SHARE"
#: STRADDLE only: BOOK-RELATIVE TWO-SIDED QUOTING. Absent or not "YES"
#: keeps the fixed-rung behaviour, which is the historical one.
STRADDLE_BOOK_RELATIVE_ENV = "L5_BTC5M_STRADDLE_BOOK_RELATIVE"
STRADDLE_JOIN_TICKS_ENV = "L5_BTC5M_STRADDLE_JOIN_TICKS"
#: the COMBINED bound on the two quotes, replacing the per-leg 0.50.
STRADDLE_PAIR_CEILING_ENV = "L5_BTC5M_STRADDLE_PAIR_CEILING"
#: reserve the cost of completing what we are about to buy.
STRADDLE_COMPLETION_RESERVE_ENV = "L5_BTC5M_STRADDLE_COMPLETION_RESERVE"
#: ------------------------------------------------------------------
#: THE MEASUREMENT PERMISSION, and why it is not a plain YES.
#:
#: The entry-EV gate's three rates were measured at 0.08 rungs. At
#: book-relative prices they REFUSE (EV_NOT_POSITIVE), which is the gate
#: working. Declaring them applicable is therefore a statement that
#: someone has measured the fill model at these prices -- or that this is
#: a deliberately bounded discovery run whose decisions are UNMEASURED.
#:
#: The token spells that out so it cannot be set by someone who thinks
#: they are merely switching a feature on, and so it cannot silently
#: become normal autonomous trading: it reads as what it is.
STRADDLE_FILL_MODEL_ENV = "L5_BTC5M_STRADDLE_FILL_MODEL"
FILL_MODEL_TOKEN = "UNMEASURED_DISCOVERY_AUTHORIZED"
#: the ceiling must sit below 1.00 with room for fees, whatever is asked.
STRADDLE_PAIR_CEILING_MAX = D("0.99")
STRADDLE_JOIN_TICKS_CEILING = 3
#: STRADDLE only: inventory-aware repricing, in ticks per clip of
#: imbalance. Absent or zero keeps the fixed limit that cannot drift.
STRADDLE_REPRICE_TICKS_ENV = "L5_BTC5M_STRADDLE_REPRICE_TICKS"
#: STRADDLE book-relative only; see `Params.straddle_requote_ticks`. Absent,
#: unreadable, zero or negative keeps requoting OFF. Over-asking is clamped.
STRADDLE_REQUOTE_TICKS_ENV = "L5_BTC5M_STRADDLE_REQUOTE_TICKS"
STRADDLE_REQUOTE_TICKS_CEILING = 5
#: STRADDLE only; see `Params.straddle_max_window_loss_usd`. The most one
#: window may lose at settlement, checked before every leg. Absent,
#: unreadable, zero or negative keeps it OFF. Over-asking is clamped to the
#: ceiling below (set where the other straddle ceilings are defined).
STRADDLE_MAX_WINDOW_LOSS_USD_ENV = "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"
#: STRADDLE only; see `Params.straddle_leg_max_age_s`. Seconds a leg may
#: rest before the requote pass withdraws it. Absent, unreadable or not
#: positive keeps it OFF; over-asking is clamped below the watchdog's 300s.
STRADDLE_LEG_MAX_AGE_S_ENV = "L5_BTC5M_STRADDLE_LEG_MAX_AGE_S"
STRADDLE_LEG_MAX_AGE_S_CEILING = 280.0
#: STRADDLE only; see `completion_pair_cost`. Absent means no completion,
#: which is the mode's historical behaviour.
COMPLETION_PAIR_COST_ENV = "L5_BTC5M_COMPLETION_PAIR_COST"
#: THE POLICY CEILING ON A COMPLETED PAIR, enforced here rather than left to
#: whoever sets the variable. L5_OPERATING_MODEL keeps near-$1 pair
#: tolerance LOCKED -- it belongs to later incentive-era L5 behaviour and
#: stays locked until equivalent economics are source-confirmed for this
#: account -- and puts spring discipline at "materially cheaper", 0.96.
#: A larger value is clamped to this, so a typo or an eager operator cannot
#: buy the locked behaviour.
#:
#: TIGHTENED 0.96 -> 0.90 on 2026-11-16, because 0.96 is now MEASURED to be
#: worse than not completing at all. On 536 shadow windows, with the cheap
#: opposite rung cancelled when a completion is placed (which is what this
#: engine does since the 1925z defect):
#:
#:     completion OFF                              +7.10 c/share/window
#:     pair 1.00  (complete at 0.92)               +2.17 c
#:     pair 0.96  (complete at 0.88)               +5.64 c
#:     pair 0.93  (complete at 0.85)               +6.83 c
#:     pair 0.88  (complete at 0.80)               +8.04 c
#:     pair 0.83  (complete at 0.75)               +8.76 c
#:
#: Everything at or above a 0.90 pair is worse than leaving completion off,
#: so the clamp now refuses that whole region rather than clamping INTO it.
#: The old 0.96 ceiling let an operator buy a configuration the data says
#: loses 1.5 c a window against doing nothing.
#:
#: WHY THE CHEAP PAIR IS STILL BETTER THAN ANY COMPLETION: it pays +0.84
#: against +0.17 at a 0.83 pair. Completion earns its place by converting
#: the COMMON outcome -- a stranded lone leg, 89% of windows -- not by
#: beating the rare one.
COMPLETION_PAIR_COST_MAX = D("0.90")

#: What a contract that is not ours is charged at. Its cost is unknown to
#: this ledger and a contract cannot cost more than $1, so $1 is the bound.
FOREIGN_USD_PER_CONTRACT = D("1.00")
FOREIGN_BASIS = ("orders and positions this ledger did not create are "
                 "charged at $1.00 per contract: their cost is unknown here, "
                 "so this is the worst case and not a measured cost")

NEW, LIVE, FILLED, CANCELLED, UNCERTAIN = (
    "NEW", "LIVE", "FILLED", "CANCELLED", "UNCERTAIN")
STATES = (NEW, LIVE, FILLED, CANCELLED, UNCERTAIN)
TERMINAL = (FILLED, CANCELLED)
OPEN = (NEW, LIVE, UNCERTAIN)

BAD_OPEN_LEAVES = "ORDER_ROW_INCOHERENT:OPEN_KEEP_BID_LEAVES"
HALT_ORDER = "ORDER_UNCERTAIN"      # cleared by a clean read of every such order
HALT_WRITE = "LEDGER_WRITE"         # cleared by the next write that succeeds
HALT_LEDGER = "LEDGER"              # unreadable at load: never cleared here

#: sidecar written beside the ledger once one exists; see `_load`
HISTORY_MARKER_SUFFIX = ".history"
LEDGER_VERSION = 1
#: a cancel already sent is sent again only after this long without a
#: terminal read, or at once when the previous attempt raised
CANCEL_RESEND_S = 5.0
PRICE_MIN, PRICE_MAX = D("0.01"), D("0.99")
MIN_QTY = D("0.01")


# ------------------------------------------------------------------ readers

def _LAT() -> Any:
    """C6 execution timing (src/l5_btc5m_c6_timing.py), imported lazily:
    stdlib-only, no credential, no venue schema; every flag default off."""
    from src import l5_btc5m_c6_timing as m
    return m


def _btc5m_frame_epoch(value: Any) -> Optional[Decimal]:
    """UTC venue time to nanoseconds, rejecting ambiguous or lossy encodings."""
    if not isinstance(value, str) or len(value) > 35:
        return None
    if value.endswith("Z"):
        raw = value[:-1]
    elif value.endswith("+00:00"):
        raw = value[:-6]
    else:
        return None
    whole, dot, fraction = raw.partition(".")
    if dot and (len(fraction) > 9 or not fraction.isascii() or not fraction.isdecimal()):
        return None
    try:
        second = dt.datetime.fromisoformat(whole + "+00:00")
        if second.isoformat(timespec="seconds") != whole + "+00:00":
            return None
        return D(int(second.timestamp())) + D("0." + (fraction or "0"))
    except (ValueError, OverflowError, OSError):
        return None


def _dec(x: Any) -> Optional[Decimal]:
    """A finite Decimal, or None. Accepts the venue's {"value": ...} form."""
    if isinstance(x, Mapping):
        x = x.get("value")
    if x is None or isinstance(x, bool):
        return None
    try:
        d = x if isinstance(x, Decimal) else D(str(x).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


#: HOW AN ORDER'S STRATEGY IS DECIDED. The controller tags the late
#: favourite explicitly; the straddle's own orders are identified by the
#: reasons it has always emitted. An order we cannot place in either is
#: attributed to UNKNOWN rather than silently to one of them, because a
#: wrong attribution is worse than an absent one.
STRATEGY_BY_REASON = {
    "STRADDLE_LEG": "STRADDLE",
    "STRADDLE_COMPLETION": "STRADDLE",
    #: arm B's repriced maker completion is part of the straddle
    "ADAPTIVE_COMPLETION": "STRADDLE",
    #: the opt-in loss recovery (default off) is part of the straddle
    C.RECOVERY_REASON: "STRADDLE",
    "LATE_FAVORITE": "LATE_FAVORITE",
    #: the accumulation arm (default off): its own envelope strategy
    C.ACCUM_REASON: C.ACCUM_STRATEGY,
    #: the maker-first hybrid's taker fallback (default OFF) completes an
    #: accumulation opening
    "TAKER_OPEN_COMPLETE": C.ACCUM_STRATEGY,
    #: its subsequent-cycle taker (default OFF) completes accumulation
    #: inventory of the same window
    "TAKER_CYCLE_COMPLETE": C.ACCUM_STRATEGY,
    #: the Win-Win seed / PAIR mode (src/l5_btc5m_winwin_seed.py) is
    #: inventory accumulation. Unmapped it was UNKNOWN, and a persistent
    #: envelope (strategies STRADDLE, ACCUMULATE) refused every one of its
    #: orders ENVELOPE:STRATEGY_NOT_AUTHORIZED once the lane was armed
    #: (fix2, found driving the production path, 2026-12-12). It is
    #: authorized only where the owner's envelope lists ACCUMULATE.
    "WINWIN_SEED": C.ACCUM_STRATEGY,
    #: the default-OFF taker opening pair (src/l5_btc5m_taker_open.py) is
    #: the opening of that same Win-Win inventory
    "TAKER_OPEN_PAIR": C.ACCUM_STRATEGY,
}
UNATTRIBUTED = "UNKNOWN"


def _strategy_of(order: Any) -> str:
    """The strategy an order belongs to, from its own tag or its reason."""
    tag = str((order or {}).get("strategy") or "").strip().upper()
    if tag:
        return tag
    return STRATEGY_BY_REASON.get(
        str((order or {}).get("reason") or "").strip().upper(), UNATTRIBUTED)


def _s(d: Decimal) -> str:
    return format(d, "f")


def _canon(d: Decimal) -> str:
    """One spelling per number: 0.50 and 0.5 are the same intent."""
    return format(d.normalize(), "f")


def _utc(x: Any) -> Optional[dt.datetime]:
    """An aware UTC datetime from a datetime or epoch seconds, or None."""
    if isinstance(x, dt.datetime):
        return x.astimezone(dt.timezone.utc) if x.tzinfo is not None else None
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        return dt.datetime.fromtimestamp(float(x), dt.timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _parse_utc(raw: Any) -> Optional[dt.datetime]:
    """ISO-8601 with an explicit offset (or Z). A naive time is unreadable."""
    try:
        got = dt.datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return _utc(got)


#: LOST-ACK DIAGNOSTIC (exact "ON"; default OFF: one env read and `_locate`
#: is unchanged). DIAGNOSTIC ONLY (owner review of 8a3994e32, #251): it
#: never writes `venue_order_id`, so nothing it finds can be read as ours,
#: booked or cancelled. See `Btc5mExecutor._recover_uncertain`.
UNCERTAIN_RECOVER_ENV = "L5_BTC5M_UNCERTAIN_RECOVER"
UNCERTAIN_RECOVER_MAX_READS = 8
#: the venue's insert time may precede our ledger clock by clock skew and
#: follow it by the POST round trip; outside this it is not our order
UNCERTAIN_RECOVER_EARLY_S = 5.0
UNCERTAIN_RECOVER_LATE_S = 60.0
_OUTCOME_WORDS = {"OUTCOME_SIDE_YES": "UP", "OUTCOME_SIDE_NO": "DOWN",
                  "ORDER_INTENT_BUY_LONG": "UP", "ORDER_INTENT_BUY_SHORT": "DOWN"}


def uncertain_recover_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(UNCERTAIN_RECOVER_ENV) or "") == "ON"


def uncertain_order_matches(row: Mapping[str, Any], made: dt.datetime,
                            vid: str, got: Any) -> str:
    """Compare the venue order `got` (read by exact id `vid`) with an
    id-less ledger row: "MATCH" (every field present and equal),
    "MISMATCH" (a readable field differs) or "INCOMPLETE" (a field is
    missing or unreadable, so the order can be neither matched nor ruled
    out). DIAGNOSTIC ONLY: a match is not proof of ownership."""
    if not isinstance(got, Mapping) or str(got.get("id") or "") != str(vid):
        return "INCOMPLETE"
    gaps = 0
    if got.get("marketSlug") is None:
        gaps += 1
    elif got.get("marketSlug") != row.get("market"):
        return "MISMATCH"
    side = _OUTCOME_WORDS.get(str(_first(got, ("intent", "outcomeSide")) or ""))
    if side is None:
        gaps += 1
    elif side != row.get("side"):
        return "MISMATCH"
    if str(got.get("action") or "ORDER_ACTION_BUY") != "ORDER_ACTION_BUY":
        return "MISMATCH"
    qty, want_q = _dec(got.get("quantity")), _dec(row.get("qty"))
    if qty is None or want_q is None:
        gaps += 1
    elif qty != want_q:
        return "MISMATCH"
    px = got.get("price")
    wire = _dec(px.get("value") if isinstance(px, Mapping) else px)
    want_p = _dec(row.get("price"))
    if wire is None or want_p is None:
        gaps += 1
    else:
        #: the wire price is the YES side's; with the side unreadable either
        #: reading may be ours
        owns = [venue_own_avg_price(s_, wire) for s_ in
                ((side,) if side is not None else (C.UP, C.DOWN))]
        if want_p not in owns:
            return "MISMATCH"
    pdi = got.get("participateDontInitiate")
    if not isinstance(pdi, bool):
        gaps += 1
    elif pdi != (row.get("post_only") is not False):
        return "MISMATCH"
    t = _parse_utc(_first(got, ("insertTime", "createTime")))
    if t is None:
        gaps += 1
    else:
        d = (t - made).total_seconds()
        if not -UNCERTAIN_RECOVER_EARLY_S <= d <= UNCERTAIN_RECOVER_LATE_S:
            return "MISMATCH"
    return "INCOMPLETE" if gaps else "MATCH"


def _first(row: Mapping[str, Any], keys) -> Any:
    for k in keys:
        if row.get(k) is not None:
            return row.get(k)
    return None


# Read-only evidence. Keep counts separate from the transient working-size
# check and last venue row. Never copy a wire value or identifier into it.
_OPEN_READ_KEYS = frozenset(
    prefix + reason for prefix in ("new_", "partial_")
    for reason in ("confirmed", "missing", "zero", "mismatch", "wrong_id", "invalid"))


def opening_read_counts(row):
    raw = row.get("opening_reads")
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items()
            if k in _OPEN_READ_KEYS and type(v) is int and 0 < v <= 65535}


def _note_opening_read(row, got, vid, qty, booked, cum):
    """One classification per NEW or PARTIALLY_FILLED exact order poll.
    A match confirms only the working-size fields, never trading permission.
    """
    try:
        state = str(got.get("state") or "").upper()
        prefix = {"ORDER_STATE_NEW": "new_",
                  "ORDER_STATE_PARTIALLY_FILLED": "partial_"}.get(state)
        if not prefix:
            return
        echo = _first(got, ("id", "orderId", "order_id"))
        leaves = _dec(got.get("leavesQuantity"))
        if echo is None or str(echo) != str(vid):
            reason = "wrong_id"
        elif cum is None or not booked <= cum < qty:
            reason = "invalid"
        elif got.get("leavesQuantity") is None:
            reason = "missing"
        elif leaves is None or leaves < ZERO:
            reason = "invalid"
        elif leaves == ZERO:
            reason = "zero"
        elif leaves != qty - cum or ("quantity" in got and _dec(got["quantity"]) != qty):
            reason = "mismatch"
        else:
            reason = "confirmed"
        counts = opening_read_counts(row)
        key = prefix + reason
        counts[key] = min(65535, counts.get(key, 0) + 1)
        row["opening_reads"] = counts
    except Exception:                                          # noqa: BLE001
        # Diagnostics must not change the handling of any order read.
        pass


#: WHAT THE VENUE SAYS ABOUT ONE OF OUR ORDERS, kept as it was said.
#:
#: Observed 2026-11-21 (cpc-btc-updown-5m-2026-11-21-0620z): 13 of 20
#: cancelled orders had no cancel of ours in the logs, and nothing recorded
#: showed whether the venue treated the orders as post-only or when it
#: matched them. The single-order read already returns that row; this keeps
#: the descriptive part of it. It decides NOTHING -- no state, quantity or
#: fee is read from here -- and it keeps only short scalar values whose key
#: names a time, a reason, an order type, a liquidity flag or the manual
#: indicator. Identifiers (account, user, position, client ids) are
#: excluded by name.
EVIDENCE_KEY_WORDS = ("time", "reason", "manual", "tif", "inforce", "post",
                      "participate", "type", "liquidity", "maker", "taker",
                      "state", "status", "avgpx", "text")
EVIDENCE_KEY_EXCLUDE = ("account", "user", "position", "client", "owner",
                        "key", "token", "secret", "sign")
EVIDENCE_MAX_KEYS = 24
EVIDENCE_MAX_CHARS = 64


def venue_order_evidence(got: Any) -> Dict[str, Any]:
    """Short descriptive scalars from a venue order row. Never raises."""
    out: Dict[str, Any] = {}
    if not isinstance(got, Mapping):
        return out
    for k in sorted(str(x) for x in got.keys()):
        low = k.lower()
        if any(w in low for w in EVIDENCE_KEY_EXCLUDE):
            continue
        if not any(w in low for w in EVIDENCE_KEY_WORDS):
            continue
        v = got.get(k)
        if isinstance(v, Mapping):
            v = v.get("value")
        if v is None or isinstance(v, (list, tuple, dict, set)):
            continue
        out[k] = v if isinstance(v, bool) else str(v)[:EVIDENCE_MAX_CHARS]
        if len(out) >= EVIDENCE_MAX_KEYS:
            break
    return out


#: A CEILING ON ORDERS PER WINDOW, separate from the campaign's totals.
#:
#: The campaign budgets count orders across every window of an approval, so
#: one busy window can spend what the later ones needed (2026-11-21: 47 of
#: 60 in the first window, and the campaign could no longer open anything
#: twelve minutes in). This bounds each window on its own. Unset: no
#: per-window ceiling, exactly as before. Set but not a positive whole
#: number: every risk-adding order is refused, because a limit someone
#: tried to set must not silently vanish.
#:
#: LIKE THE FLAT TOTAL, IT NEVER REFUSES AN ORDER THAT REDUCES UNMATCHED
#: INVENTORY: a count that can refuse the completing leg can only strand
#: what the other orders created.
WINDOW_ORDER_CAP_ENV = "L5_BTC5M_MAX_ORDERS_PER_WINDOW"


# Bound retries independently of the send ceiling. Count durable abort
# rows across process restarts. Uncertain submissions spend a send slot.
WINDOW_ABORT_LIMIT = 6
#: POSITION CYCLE: a maker order whose preview was refused before the order
#: POST was attempted (proved by the one-use HX.MAKER_PREVIEW observation).
CYCLE_MAKER_PREVIEW_REFUSED = "CYCLE_MAKER_PREVIEW_REFUSED"
#: At most this many such aborts per market window; the next refused maker
#: preview is UNCERTAIN, counted as sent and halts the lane, as before.
CYCLE_MAKER_PREVIEW_ABORT_LIMIT = 1


def _confirmed_abort(r):
    marker = r.get("presend_abort")
    return (isinstance(marker, dict) and isinstance(marker.get("why"), str)
            and bool(marker["why"].strip())
            and r.get("state") == CANCELLED
            and "venue_order_id" in r and r["venue_order_id"] is None
            and _dec(r.get("filled_qty")) == ZERO
            and _dec(r.get("filled_cost")) == ZERO)


def _window_counts(orders, market):
    """Count all sends, including uncertain outcomes, for this market."""
    sent = aborted = 0
    for row in orders.values():
        if row.get("market") == market:
            if _confirmed_abort(row):
                aborted += 1
            else:
                sent += 1
    return sent, aborted


# POSITION CYCLE ONLY. Per-window submission budgets, all derived from the
# durable ledger rows of the market, so a process restart cannot reset one.
#   * THE WINDOW LIMIT IS CHRONOLOGICAL: WINDOW_ORDER_CAP_ENV (the profile
#     requires exactly 4) counts EVERY order sent in the window, in time
#     order, whatever its class: opening legs, adds, covers, re-sends and
#     the crossing order. A row whose pre-send abort is not confirmed counts
#     as sent. Once 4 were sent no order that adds new risk is sent again.
#   * beyond the fourth send only verified gap-reducing orders may go (checked
#     against confirmed inventory when sent, never larger than the confirmed
#     gap), at most CYCLE_REDUCING_SEND_BUDGET of them.
#   * re-sends after an unfilled cancellation: CYCLE_UNFILLED_REPLACE_LIMIT,
#     in addition to the two bounds above (a re-send is a send like any other).
#   * the opening recovery crossing: CYCLE_TAKER_SEND_LIMIT. Any recorded
#     attempt spends it, including one refused before sending. When sent it
#     is one of the chronological sends, and one of the reducing sends when
#     it comes after the fourth.
# Absolute worst case of orders sent in one window: 4 + 6 = 10.
# Attempts aborted before sending are bounded per class by
# WINDOW_ABORT_LIMIT, so previews in one window never exceed
# (4 + 6) + (6 + 6) + 1 = 23, one preview per ledger row.
#
# WINWIN_SURPLUS_REENTRY_V1 (separate, opt-in: CYCLE_REENTRY_ENV, absent =
# everything above exactly). With the setting on, up to N (1 or 2) of the
# six sends after the fourth may be RE-ENTRIES: one new-risk maker order of
# CYCLE_REENTRY_QTY, sent only from confirmed, balanced inventory whose
# fee-inclusive settlement floor is above zero, staked at most half of that
# floor and CYCLE_REENTRY_WINDOW_USD a window (`WW.reentry_fault`). They are
# taken OUT of the six, never added: the worst case stays 4 + 6 = 10 sends
# and 23 previews. Independently of the row marker, no re-entry is sent once
# CYCLE_REENTRY_NEW_RISK_SENDS new-risk maker orders were sent in the window.
# Nor while a filled maker order of the window has no commission stated by a
# terminal venue read, nor unless one unfilled-replace is left for the cover.
CYCLE_REDUCING_SEND_BUDGET = 6
CYCLE_REENTRY_ENV = "L5_BTC5M_CYCLE_WINWIN_REENTRY"
CYCLE_REENTRY_POLICY = "WINWIN_SURPLUS_REENTRY_V1"
CYCLE_REENTRY_ALLOWED = ("1", "2")
#: pinned inside the grant documents' CYCLE_BOUNDS_FIELD, beside CYCLE_BOUNDS
CYCLE_REENTRY_BOUND_KEY = "winwin_reentries_per_window"
CYCLE_REENTRY_RULE_KEY = "winwin_reentry_rule"
CYCLE_REENTRY_RULE_VERSION = 1
#: row markers of a re-entry: the marker, its stake and the floor before it
CYCLE_REENTRY_KEY = "cycle_reentry"
CYCLE_REENTRY_STAKE_KEY = "cycle_reentry_stake"
CYCLE_REENTRY_FLOOR_KEY = "cycle_reentry_floor"
CYCLE_REENTRY_QTY = D("0.01")
CYCLE_REENTRY_NEW_RISK_SENDS = 4
CYCLE_REENTRY_LAST_SENT = 7
CYCLE_REENTRY_WINDOW_USD = D("0.02")
CYCLE_UNFILLED_REPLACE_LIMIT = 2
CYCLE_TAKER_SEND_LIMIT = 1
#: row markers written by `_place` under the position cycle only
CYCLE_CLASS_KEY = "cycle_class"
CYCLE_REPLACE_KEY = "cycle_unfilled_replace"
CYCLE_RISK, CYCLE_REDUCE, CYCLE_TAKER = "NEW_RISK", "REDUCING", "TAKER"
# The existing cutoffs of the two-sided package: risk-adding stops at
# late_from_s (210), the runner stops stepping at 270 (CANCEL_LEAD_S before
# the end), the completion parameter is 295. The profile accepts no other.
CYCLE_ADD_STOP_S, CYCLE_RUNNER_STOP_S, CYCLE_COMPLETE_UNTIL_S = 210, 270, 295
CYCLE_BOUNDS = {"last_add_s": CYCLE_ADD_STOP_S, "late_from_s": CYCLE_ADD_STOP_S,
                "complete_until_s": CYCLE_COMPLETE_UNTIL_S, "orders_per_window": 4}


def _unfilled_cancel(row):
    """A sent maker order that ended cancelled without any fill."""
    return (row.get("post_only") is True and row.get("state") == CANCELLED
            and not _confirmed_abort(row)
            and _dec(row.get("filled_qty")) == ZERO)


def cycle_window_counts(orders, market):
    """Per-class counts of this market's rows. A row that is not a confirmed
    pre-send abort counts as sent. A row without a readable class marker
    counts as new risk (the strictest class). "sent" is every sent row of
    any class: the figure the chronological window limit is checked on."""
    out = {CYCLE_RISK: 0, CYCLE_REDUCE: 0, CYCLE_TAKER: 0, "replaced": 0, "aborted": 0,
           "aborted_reducing": 0, "sent": 0}
    for row in orders.values():
        if row.get("market") != market:
            continue
        if not _confirmed_abort(row):
            out["sent"] += 1               # every class, chronological limit
        taker = (row.get("reason") == TAKER_OPEN_COMPLETE_REASON
                 or row.get("post_only") is False)
        if taker:
            out[CYCLE_TAKER] += 1          # spent even when never sent
            continue
        reducing = row.get(CYCLE_CLASS_KEY) == CYCLE_REDUCE
        if _confirmed_abort(row):
            out["aborted_reducing" if reducing else "aborted"] += 1
            continue
        out[CYCLE_REDUCE if reducing else CYCLE_RISK] += 1
        if row.get(CYCLE_REPLACE_KEY):
            out["replaced"] += 1
    return out


def cycle_reentry_limit(env=None):
    """(n, fault) of the opt-in re-entry rule. (None, None) when the setting
    is absent or empty: the rule is off. (1 or 2, None) for exactly "1" or
    "2". Anything else, however close, is a fault and never a number."""
    raw = (os.environ if env is None else env).get(CYCLE_REENTRY_ENV)
    if raw is None or raw == "":
        return None, None
    if type(raw) is str and raw in CYCLE_REENTRY_ALLOWED:
        return int(raw), None
    return None, "WINWIN_REENTRY"


def cycle_reentry_counts(orders, market):
    """Re-entries of this market from the durable rows: marked rows that are
    not confirmed pre-send aborts and are not crossing rows. A marked row
    whose stake cannot be read spends the whole window budget."""
    out = {"sent": 0, "stake_usd": ZERO}
    for row in orders.values():
        if (row.get("market") != market or not row.get(CYCLE_REENTRY_KEY)
                or _confirmed_abort(row)
                or row.get("reason") == TAKER_OPEN_COMPLETE_REASON
                or row.get("post_only") is False):
            continue
        out["sent"] += 1
        stake = _dec(row.get(CYCLE_REENTRY_STAKE_KEY))
        out["stake_usd"] += (CYCLE_REENTRY_WINDOW_USD
                             if stake is None or not stake.is_finite() or stake <= ZERO
                             else stake)
    return out


def cycle_replaces_unfilled(orders, market, side):
    """True when the latest earlier order of ours on this side of the market
    was a maker order cancelled with no fill: the new one re-submits it."""
    rows = [r for r in orders.values()
            if r.get("market") == market and r.get("side") == side
            and not _confirmed_abort(r)]
    if not rows:
        return False
    last = max(enumerate(rows), key=lambda x: (str(x[1].get("created_at") or ""), x[0]))[1]
    return _unfilled_cancel(last)


RECOVERY_FEE_NONE, RECOVERY_FEE_VERIFIED = "NONE", "VERIFIED"
RECOVERY_FEE_UNVERIFIED, RECOVERY_FEE_EXCEEDED = "UNVERIFIED", "EXCEEDED"


def cycle_recovery_fee_state(orders, market, qty=None, cost=None, max_loss=None):
    """TERMINAL FEE VERIFICATION of the opening recovery crossing order.

    From the durable rows only. For each crossing row of the market with a
    fill: the reserved maximum is what the reservation holds for it before
    the venue states a commission -- `booked_order_fee` on the row with no
    stated fee, at the coefficient `_pending_risk_fee` reserves with (the
    venue floor, never below the first-check maximum).
      * no commission stated by a TERMINAL read (absent, unreadable,
        negative, or the order not yet read terminal): UNVERIFIED. The fee is
        NOT zero: the reserved maximum is the figure to count.
      * stated above the reserved maximum: EXCEEDED.
      * otherwise VERIFIED, and the stated amount is the fee (the row holds
        one amount; a later read replaces it and never adds to it).
    With `qty`, `cost` (fee-inclusive, per side) and `max_loss`: the matched
    part of the position must not have cost more than its payout plus
    `max_loss`, else EXCEEDED. UNVERIFIED and EXCEEDED stop new risk for the
    rest of the window; orders that reduce the gap are not affected."""
    out = {"state": RECOVERY_FEE_NONE, "rows": []}
    rank = {RECOVERY_FEE_NONE: 0, RECOVERY_FEE_VERIFIED: 1, RECOVERY_FEE_UNVERIFIED: 2,
            RECOVERY_FEE_EXCEEDED: 3}
    for cid, r in sorted(orders.items()):
        if (r.get("market") != market or r.get("reason") != TAKER_OPEN_COMPLETE_REASON
                or r.get("post_only") is not False):
            continue
        q = _dec(r.get("filled_qty")) or ZERO
        if q <= ZERO:
            continue
        px = _dec(r.get("price"))
        reserved = None if px is None or not ZERO < px < D("1") else booked_order_fee(
            dict(r, venue_fees=None), q,
            max(taker_fee_coef_floor() or D(".11"), D(".11")))
        stated = _dec(r.get("venue_fees_terminal"))
        if reserved is None or stated is None or stated < ZERO:
            state, fee = RECOVERY_FEE_UNVERIFIED, reserved
        elif stated > reserved:
            state, fee = RECOVERY_FEE_EXCEEDED, stated
        else:
            state, fee = RECOVERY_FEE_VERIFIED, stated
        out["rows"].append({"client_order_id": cid, "state": state,
                            "reserved_max": None if reserved is None else _s(reserved),
                            "stated": None if stated is None else _s(stated),
                            "counted": None if fee is None else _s(fee)})
        if rank[state] > rank[out["state"]]:
            out["state"] = state
    if (out["rows"] and qty is not None and cost is not None and max_loss is not None
            and out["state"] != RECOVERY_FEE_EXCEEDED):
        try:
            light, heavy = sorted(C.SIDES, key=lambda s_: qty[s_])
            m = qty[light]
            if m > ZERO and qty[heavy] > ZERO:
                paid = cost[light] + cost[heavy] * m / qty[heavy]
                out["matched_loss_usd"] = _s(paid - m)
                if paid - m > max_loss:
                    out["state"] = RECOVERY_FEE_EXCEEDED
                    out["why"] = "ACTUAL_LOSS_ABOVE_BOUND"
        except (ArithmeticError, KeyError, TypeError):
            out["state"] = RECOVERY_FEE_UNVERIFIED
    return out


def window_order_cap() -> Tuple[Optional[int], Optional[str]]:
    """(cap, refusal). (None, None) when unset."""
    raw = (os.environ.get(WINDOW_ORDER_CAP_ENV) or "").strip()
    if not raw:
        return None, None
    try:
        v = int(raw)
    except ValueError:
        return None, "WINDOW_ORDER_CAP_UNREADABLE"
    if v <= 0:
        return None, "WINDOW_ORDER_CAP_UNREADABLE"
    return v, None


def live_halt_engaged() -> bool:
    return bool((os.environ.get(HALT_ENV) or "").strip())


def shadow_only_engaged() -> bool:
    return (os.environ.get(SHADOW_ONLY_ENV, "1") or "").strip() != "0"


def entry_mode() -> str:
    """The owner's entry rule, defaulting to the original edge-gated one.

    An unrecognised value reads as EDGE_GATED rather than failing, so a
    typo narrows what trades instead of widening it.
    """
    want = (os.environ.get(ENTRY_MODE_ENV) or "").strip().upper()
    if want in (C.ACCUMULATE, C.STRADDLE):
        return want
    return C.EDGE_GATED


def straddle_price(default: Decimal = D("0")) -> Decimal:
    """STRADDLE only: the fixed own-price both legs rest at.

    Bounded to (0, 0.50) EXCLUSIVE, because a pair costs twice this and
    pays 1.00: at 0.50 or above it is a locked loss whatever happens. An
    unreadable or out-of-range value keeps the default of 0, which the
    controller refuses as PARAMS_UNREADABLE -- so selecting the MODE
    without choosing a price trades nothing rather than guessing one.
    """
    raw = _dec(os.environ.get(STRADDLE_PRICE_ENV))
    if raw is None or not (D("0") < raw < D("0.50")):
        return default
    return raw


#: THE LATE-FAVORITE's inputs. None of these had an environment reader,
#: so every one of them sat at its dataclass default of 0 and the
#: strategy was disabled three ways over: no edge margin (refused as
#: NO_EDGE_MARGIN_SET), no clip (qty 0), and a late window that could
#: never be stepped. The module deliberately has NO safe default for a
#: margin, and these keep that property: unreadable leaves 0, and 0
#: refuses.
LATE_WINDOW_ENV = "L5_LATE_FAVORITE_WINDOW_S"
LATE_CLIP_ENV = "L5_LATE_FAVORITE_CLIP_USD"
LATE_EDGE_ENV = "L5_LATE_FAVORITE_MIN_EDGE_PER_SHARE"
LATE_FEE_ENV = "L5_LATE_FAVORITE_FEE_PER_SHARE"

#: a late window must leave at least this much stepping time, or the
#: strategy is unreachable however its other inputs are set. The session
#: steps `while clock() < window_start + 300 - CANCEL_LEAD_S`, so a
#: window of exactly CANCEL_LEAD_S fires from the first instant the loop
#: has already stopped. `l5_live_safety.strategy_can_fire` is the gate
#: that refuses the unreachable combination; this bound keeps a typo
#: from producing one silently.
LATE_WINDOW_MIN_S = D("36")
#: HALF THE WINDOW, and not a round number chosen for comfort. At 150 the
#: strategy becomes eligible from the window's exact midpoint, which is
#: the widest band in which it is still a LATE strategy; past half the
#: market it is simply a second opener competing with the straddle over
#: the whole entry range, and the side-conflict rule would then refuse
#: almost every candidate anyway because the straddle rests on both
#: sides.
#:
#: Widening the band does NOT lower the bar -- it only gives the EV gate
#: more moments to look at, and the gate is unchanged. What makes the
#: midpoint interesting is the opposite of a weaker test: the settlement
#: average is the 60 seconds ending at the close, so at t=150 none of it
#: has formed and `p_up` still carries real diffusion. A level only
#: clears break-even there when the move is ALREADY large -- and that is
#: exactly when the book may not have repriced to 0.99 yet, so a 0.97
#: maker bid can rest un-crossed. The edge, where it exists, is the gap
#: between our model's confidence and the book's price, and that gap is
#: widest before the book catches up.
LATE_WINDOW_MAX_S = D("150")
LATE_CLIP_MAX_USD = D("5.00")
#: above this a "97c favourite" is not a favourite trade any more
LATE_EDGE_MAX = D("0.20")


def late_favorite_window_s(default: Decimal = D("0")) -> Decimal:
    """How late the favourite may be bought, in seconds before close.

    Bounded BELOW, not just above. A value at or under the cancel lead
    describes a window the session has already stopped stepping in, and
    the strategy would refuse TOO_EARLY on every step of every window
    while reporting nothing unusual -- which is what the shipped default
    of 30 did. Out of range keeps the default of 0, which refuses.
    """
    raw = _dec(os.environ.get(LATE_WINDOW_ENV))
    if raw is None or not (LATE_WINDOW_MIN_S <= raw <= LATE_WINDOW_MAX_S):
        return default
    return raw


def late_favorite_clip_usd(default: Decimal = D("0")) -> Decimal:
    """Dollars one late-favourite order may spend. 0 places nothing."""
    raw = _dec(os.environ.get(LATE_CLIP_ENV))
    if raw is None or not (ZERO < raw <= LATE_CLIP_MAX_USD):
        return default
    return raw


def late_favorite_min_edge_per_share(default: Decimal = D("0")) -> Decimal:
    """The edge a level must clear after fees to be worth resting at.

    THERE IS NO SAFE DEFAULT and this does not invent one. At 0.97 the
    break-even win rate is about 97%: one loss cancels roughly 32 wins,
    so the margin is the only thing standing between a modelled edge and
    a correlated loss. Unreadable leaves 0, and the strategy refuses.
    """
    raw = _dec(os.environ.get(LATE_EDGE_ENV))
    if raw is None or not (ZERO < raw <= LATE_EDGE_MAX):
        return default
    return raw


def late_favorite_fee_per_share(default: Decimal = D("0")) -> Decimal:
    """The venue's per-share commission, charged against every level.

    Zero is legitimate here -- a maker order may genuinely pay no
    commission -- so an unreadable value keeps the default rather than
    refusing. It makes the EV gate STRICTER to overstate it, never
    looser, and the gate still has to clear the margin above.
    """
    raw = _dec(os.environ.get(LATE_FEE_ENV))
    if raw is None or raw < ZERO or raw > D("0.10"):
        return default
    return raw


def straddle_repeat_enabled(default: bool = False) -> bool:
    """Whether a side may take more than one clip. Matches the other
    switches in this module: only an explicit YES turns it on."""
    raw = os.environ.get(STRADDLE_REPEAT_ENV)
    if raw is None:
        return default
    return raw.strip().upper() == "YES"


def straddle_max_side_usd(default: Decimal = D("0")) -> Decimal:
    """Per-side filled+resting ceiling. Unreadable or non-positive keeps
    the default of 0, which REFUSES the repetition mode rather than
    guessing a bound."""
    raw = _dec(os.environ.get(STRADDLE_MAX_SIDE_USD_ENV))
    if raw is None or raw <= ZERO:
        return default
    return min(raw, _STAGE().ceiling("side_usd", STRADDLE_MAX_SIDE_USD_CEILING))


def inventory_ranking_enabled(default: bool = False) -> bool:
    """Whether the one-arithmetic ranker decides the residual action."""
    raw = os.environ.get(INVENTORY_RANKING_ENV)
    if raw is None:
        return default
    return raw.strip().upper() == "YES"


def ranker_vacuous_hold_falls_back(default: bool = False) -> bool:
    """Does a HOLD with NO priceable alternative fall back to baseline?

    OFF unless the value is exactly "FALLBACK". The ranker passes
    `maker_fill_rate=None` deliberately, so MAKER_COMPLETE is always
    `available=False`; with taker completion disabled the only available
    route is HOLD, in every book. Honouring that as a decision withdrew
    the baseline risk-reducing completion and stranded the leg.

    This invents no fill rate, widens no cap and authorizes no taker: it
    only stops a comparison that compared nothing from vetoing one.
    """
    raw = os.environ.get(RANKER_VACUOUS_ENV)
    if raw is None:
        return default
    return raw.strip().upper() == "FALLBACK"


def completion_ev_giveup_usd(default: Optional[Decimal] = None
                             ) -> Optional[Decimal]:
    """Dollars of expected value we will pay to remove a worst case.

    None -- the default, and what an absent or negative value gives --
    means no budget, and `rank` then refuses any alternative whose EV
    give-up it cannot measure. Over-asking is CLAMPED DOWN.
    """
    raw = _dec(os.environ.get(COMPLETION_EV_GIVEUP_ENV))
    if raw is None or raw < ZERO:
        return default
    return min(raw, COMPLETION_EV_GIVEUP_MAX)


def straddle_book_relative(default: bool = False) -> bool:
    """Whether both legs are priced from the live book. Explicit YES."""
    raw = os.environ.get(STRADDLE_BOOK_RELATIVE_ENV)
    if raw is None:
        return default
    return raw.strip().upper() == "YES"


def straddle_join_ticks(default: int = 0) -> int:
    """Ticks ABOVE our own bid. 0 joins it. Clamped down, never up; a
    negative or unreadable value keeps the default."""
    raw = os.environ.get(STRADDLE_JOIN_TICKS_ENV)
    if raw is None:
        return default
    try:
        v = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if v < 0:
        return default
    return min(v, STRADDLE_JOIN_TICKS_CEILING)


def straddle_pair_ceiling(default: Decimal = D("0")) -> Decimal:
    """The COMBINED cost the two quotes may reach.

    Zero -- the default, and what an absent or non-positive value gives
    -- disables book-relative quoting entirely. Anything at or above
    `STRADDLE_PAIR_CEILING_MAX` is CLAMPED DOWN: at 1.00 a matched pair
    cannot profit before costs, so the owner's intent to quote is
    honoured and the arithmetic is not.
    """
    raw = _dec(os.environ.get(STRADDLE_PAIR_CEILING_ENV))
    if raw is None or raw <= ZERO:
        return default
    return min(raw, STRADDLE_PAIR_CEILING_MAX)


def straddle_completion_reserve(default: bool = False) -> bool:
    raw = os.environ.get(STRADDLE_COMPLETION_RESERVE_ENV)
    if raw is None:
        return default
    return raw.strip().upper() == "YES"


def straddle_fill_model_measured(default: bool = False) -> bool:
    """Whether the fill model at book-relative prices is declared
    applicable. Needs the exact token, not YES -- see
    `STRADDLE_FILL_MODEL_ENV`."""
    raw = os.environ.get(STRADDLE_FILL_MODEL_ENV)
    if raw is None:
        return default
    return raw.strip() == FILL_MODEL_TOKEN


def straddle_p_basis_attested() -> bool:
    """Has someone attested these rates are CONDITIONAL ON A FILL?

    THE DEFECT THIS CLOSES, measured 2026-11-19 on two hours of real
    1-second BRTI across 20 complete BTC5m windows. The gate was fed
    `p_lone_win = 0.0981` -- a sound UNCONDITIONAL estimate for a leg
    bought at 0.08, since in a prediction market the price is roughly the
    probability. But the EV needs the rate CONDITIONAL ON OUR RESTING
    ORDER HAVING BEEN FILLED, and those differ by exactly the adverse
    selection: a 0.08 leg is reached BECAUSE its probability collapsed, so
    all 20 reached legs settled worthless. Fed the unconditional rate the
    gate returned +0.0785 a share and ADMITTED; fed conditional estimates
    it returns -0.0643 and REFUSES.

    So the gate was never wrong. Its INPUT was unconditional where
    conditional is required, and nothing in the configuration said so.

    OFF BY DEFAULT MEANS REFUSE. Absent this attestation the three rates
    read as None and the entry gate declines, which is the correct state
    while no conditional estimate exists. 0/20 is NOT installed as a
    universal probability -- nothing is installed at all; the gate simply
    stops pricing with a number that does not mean what it is used for.
    """
    return (os.environ.get(STRADDLE_P_BASIS_ENV) or "").strip().upper() \
        == P_BASIS_CONDITIONAL


def straddle_probability(env_name: str,
                         default: Optional[Decimal] = None
                         ) -> Optional[Decimal]:
    """One of the entry-EV gate's measured rates.

    An absent, unreadable or out-of-range value returns None, which
    REFUSES the gate rather than guessing a rate. A probability outside
    (0, 1] is not a probability, so it refuses too instead of being
    clamped into one -- a clamped rate is a rate nobody measured.

    AND AN UNATTESTED BASIS REFUSES TOO. See
    `straddle_p_basis_attested`: a rate that is not conditional on a fill
    cannot price a resting order, however carefully it was measured.
    """
    if not straddle_p_basis_attested():
        return default
    raw = _dec(os.environ.get(env_name))
    if raw is None or raw <= ZERO or raw > D("1"):
        return default
    return raw


def straddle_fee_per_share(default: Decimal = D("0")) -> Decimal:
    raw = _dec(os.environ.get(STRADDLE_FEE_PER_SHARE_ENV))
    if raw is None or raw < ZERO:
        return default
    return raw


def straddle_min_ev_per_share(default: Decimal = D("0")) -> Decimal:
    """The edge a rung must clear. A NEGATIVE value would admit a rung
    the gate priced as a loss, so it refuses to the default instead."""
    raw = _dec(os.environ.get(STRADDLE_MIN_EV_ENV))
    if raw is None or raw < ZERO:
        return default
    return raw


def straddle_max_unmatched_usd(default: Decimal = D("0")) -> Decimal:
    """The unmatched-inventory ceiling, which is the real directional
    exposure and the window's worst-case loss. Same discipline.
    An S1 size-arm window (L5_BTC5M_SIZE_S1_LIMITS) uses its own value."""
    from src import l5_btc5m_winwin_seed as _WWS
    _ov = _WWS.size_limit_override("unmatched_usd")
    if _ov is not None:
        return _ov
    raw = _dec(os.environ.get(STRADDLE_MAX_UNMATCHED_USD_ENV))
    if raw is None or raw <= ZERO:
        return default
    return min(raw, _STAGE().ceiling("unmatched_usd", STRADDLE_MAX_UNMATCHED_USD_CEILING))


#: ONE-SIDED ACCUMULATION CONTROL. An explicit token, not a boolean: a
#: stray "1" or "true" must not switch a decision rule on.
STRADDLE_ONE_SIDED_ENV = "L5_BTC5M_STRADDLE_ONE_SIDED"
ONE_SIDED_TOKEN = "REQUIRE_EDGE_WHEN_PARTNER_CLOSED"


def straddle_one_sided_control(default: bool = False) -> bool:
    """Whether a leg that extends the imbalance must be justified when its
    partner can no longer be bought. See
    `Params.straddle_one_sided_control`. Only the exact token enables it;
    anything else, including an unreadable value, keeps the default."""
    raw = os.environ.get(STRADDLE_ONE_SIDED_ENV)
    if raw is None or not raw.strip():
        return default
    return raw.strip() == ONE_SIDED_TOKEN


#: STOP REPLENISHING THE HEAVIER SIDE ONCE IT IS THE UNDERDOG. An explicit
#: token, not a boolean, for the same reason as the one-sided control.
STRADDLE_HEAVY_UNDERDOG_ENV = "L5_BTC5M_STRADDLE_HEAVY_UNDERDOG"
HEAVY_UNDERDOG_TOKEN = "STOP_ADDING"
STRADDLE_HEAVY_UNDERDOG_MARGIN_ENV = "L5_BTC5M_STRADDLE_HEAVY_UNDERDOG_MARGIN"


#: =========================================================================
#: THE CAMPAIGN LOSS HALT. One loss budget for a multi-window test, held in
#: code rather than in the operator's arithmetic.
#:
#: The envelope's daily-loss room is this lane's own figure, net of the
#: day's gains, and starts again at 00:00 UTC. A test armed one window at a
#: time needs a bound that does none of those things. The owner states the
#: campaign once per arm in `L5_BTC5M_CAMPAIGN_LOSS_HALT`:
#:   {"campaign_id", "started_utc", "issued_utc", "expires_utc",
#:    "max_loss_usd", "venue_results": {market: settled result read from the
#:    VENUE'S position row}}
#: and every submission under a persistent envelope is then held to
#:   max_loss_usd - SUM over campaign markets of the LOSS in each,
#: a market's loss being the worse of this lane's own ledger and the
#: venue's row; a winning market offsets nothing. The remaining room also
#: caps the reservation, so open exposure counts against it.
#:
#: IT FAILS CLOSED. Refused when the document is absent, unreadable,
#: expired or not yet valid; when the lane's settled history cannot be
#: read; when a market the venue is said to have settled is missing from
#: the lane's ledger; when the two results for a market differ by more
#: than half a cent; and when a market settled inside the campaign before
#: this document was issued is not in `venue_results` -- so a window cannot
#: be armed on top of one that was never reconciled.
CAMPAIGN_LOSS_HALT_ENV = "L5_BTC5M_CAMPAIGN_LOSS_HALT"
CAMPAIGN_LOSS_MAX_USD = D("5.00")
CAMPAIGN_RESULT_TOLERANCE_USD = D("0.005")
CAMPAIGN_MAX_LIFE_S = 36 * 3600.0
#: what `campaign_loss_verdict` sums: the losing windows only
CAMPAIGN_LOSS_BASIS = "GROSS_LOSSES"
#: the refusal after which nothing more can be submitted under this
#: campaign in this process: gross losses never shrink, so the room it
#: measured cannot come back without a new owner document and a restart.
CAMPAIGN_TERMINAL_REFUSAL = "CAMPAIGN_LOSS_HALT:CAMPAIGN_LOSS_EXHAUSTED"
#: THE CONSECUTIVE-LOSS STOP (larger-package, 2026-12-10). Optional halt
#: document fields `stop_consecutive_losses` (int K, 2..CONSEC_STOP_MAX_K)
#: and `stop_loss_per_window_usd` (positive, <= CAMPAIGN_LOSS_MAX_USD):
#: when K consecutive SETTLED campaign windows (settlement order, from the
#: durable ledger) each resulted <= -stop_loss_per_window_usd, the verdict
#: refuses CONSECUTIVE_LOSS_STOP. Any such run anywhere in the campaign
#: counts, so a later result can never clear it; being recomputed from the
#: durable ledger it holds across a restart. It latches the same terminal
#: as CAMPAIGN_LOSS_EXHAUSTED (submit pause + exact-id cancel of our own
#: resting orders). Only a new owner document can lift it. Both fields
#: absent: no stop (legacy documents unchanged); one without the other, or
#: out of range: the document is refused.
CONSEC_STOP_K_FIELD = "stop_consecutive_losses"
CONSEC_STOP_USD_FIELD = "stop_loss_per_window_usd"
CONSEC_STOP_MAX_K = 24
CONSEC_STOP_REASON = "CONSECUTIVE_LOSS_STOP"
CAMPAIGN_CONSEC_TERMINAL_REFUSAL = "CAMPAIGN_LOSS_HALT:%s" % CONSEC_STOP_REASON
CAMPAIGN_TERMINAL_REFUSALS = (CAMPAIGN_TERMINAL_REFUSAL,
                              CAMPAIGN_CONSEC_TERMINAL_REFUSAL)


def consecutive_stop_params(doc: Any) -> Any:
    """(K, usd) when the document configures the stop, None when it does
    not, "UNREADABLE" when it does so incompletely or out of range."""
    if not isinstance(doc, Mapping):
        return None
    k, u = doc.get(CONSEC_STOP_K_FIELD), doc.get(CONSEC_STOP_USD_FIELD)
    if k is None and u is None:
        return None
    if isinstance(k, bool) or not isinstance(k, int) \
            or not (2 <= k <= CONSEC_STOP_MAX_K):
        return "UNREADABLE"
    usd = _dec(u) if isinstance(u, str) else None
    if usd is None or not (ZERO < usd <= _STAGE().ceiling("campaign_loss_usd", CAMPAIGN_LOSS_MAX_USD,
                                                           doc=doc)):
        return "UNREADABLE"
    return (k, usd)


def campaign_loss_halt_doc() -> Any:
    """The owner's campaign document: a mapping, None when unset, or the
    string "UNREADABLE" when set but not a JSON object."""
    raw = os.environ.get(CAMPAIGN_LOSS_HALT_ENV)
    if raw is None or not raw.strip():
        return None
    try:
        doc = json.loads(raw)
    except (TypeError, ValueError):
        return "UNREADABLE"
    return doc if isinstance(doc, dict) else "UNREADABLE"


def _history_net(row: Mapping[str, Any], pnl: Any) -> Optional[Decimal]:
    """One settled-history row's result NET OF FEES: its `net_pnl` when the
    row carries one (`Btc5mExecutor.settled_history`), never above its
    recorded figure `pnl` (`history_recorded`); the recorded figure when
    it carries none (a history built by hand). None when either cannot be
    read."""
    if pnl is None:
        return None
    if row.get("net_pnl") is None:
        return pnl
    net = _dec(row.get("net_pnl"))
    return None if net is None else min(net, pnl)


def campaign_loss_verdict(doc: Any, history: Any, now: Any) -> Dict[str, Any]:
    """May anything be submitted under this campaign, and how much may
    still be lost? Pure: `history` is `Btc5mExecutor.settled_history()`.
    See CAMPAIGN_LOSS_HALT_ENV."""
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=reason)

    if doc is None:
        return no("CAMPAIGN_LOSS_HALT_NOT_SET")
    if not isinstance(doc, Mapping):
        return no("CAMPAIGN_LOSS_HALT_UNREADABLE")
    cid = doc.get("campaign_id")
    start, issued, exp = (_parse_utc(doc.get(k)) for k in
                          ("started_utc", "issued_utc", "expires_utc"))
    cap = _dec(doc.get("max_loss_usd"))
    venue = doc.get("venue_results")
    at = _utc(now)
    if not isinstance(cid, str) or not cid.strip() or None in (
            start, issued, exp, cap, at) or not isinstance(venue, Mapping):
        return no("CAMPAIGN_LOSS_HALT_UNREADABLE")
    #: STAGE LIMITS (default unset: CAMPAIGN_LOSS_MAX_USD exactly): the halt document may state the
    #: configured stage's campaign loss ceiling itself (`size_stage_limits`)
    if not (ZERO < cap <= _STAGE().ceiling("campaign_loss_usd", CAMPAIGN_LOSS_MAX_USD, doc=doc)):
        return no("CAMPAIGN_LOSS_HALT_LIMIT_OUT_OF_RANGE")
    if not (start <= issued <= exp) \
            or (exp - start).total_seconds() > CAMPAIGN_MAX_LIFE_S:
        return no("CAMPAIGN_LOSS_HALT_DATES_INCOHERENT")
    out = {"campaign_id": cid, "max_loss_usd": _s(cap)}
    if at < issued:
        return no("CAMPAIGN_LOSS_HALT_NOT_YET_VALID", **out)
    if at >= exp:
        return no("CAMPAIGN_LOSS_HALT_EXPIRED", **out)
    stop = consecutive_stop_params(doc)
    if stop == "UNREADABLE":
        return no("CAMPAIGN_LOSS_HALT_STOP_UNREADABLE", **out)
    if not isinstance(history, Mapping):
        return no("CAMPAIGN_HISTORY_UNREADABLE", **out)
    lost = ZERO
    counted: Dict[str, str] = {}
    #: (settled at, market, result) of every campaign window, for the stop
    seq: list = []
    for market in sorted(venue):
        v = _dec(venue[market])
        if v is None:
            return no("CAMPAIGN_VENUE_RESULT_UNREADABLE", market=str(market),
                      **out)
        own = history.get(market)
        if not isinstance(own, Mapping) or own.get("pnl") is None:
            return no("CAMPAIGN_HISTORY_MISSING", market=str(market), **out)
        #: the record, restated to the venue's own commission where a fee
        #: adjustment stands (`history_recorded`); as recorded otherwise
        o = history_recorded(own)
        if o is None or abs(o - v) > CAMPAIGN_RESULT_TOLERANCE_USD:
            return no("CAMPAIGN_RESULT_DISAGREES", market=str(market),
                      own=None if o is None else _s(o), venue=_s(v), **out)
        #: THE COMPARISON ABOVE IS UNCHANGED: the venue's position row and
        #: the ledger's recorded figure, like for like. WHAT IS COUNTED is
        #: the worse of the venue's figure and the ledger's result NET OF
        #: FEES (`_history_net`): a fee is a cost of the window.
        n = _history_net(own, o)
        if n is None:
            return no("CAMPAIGN_HISTORY_UNREADABLE", **out)
        loss = min(ZERO, n, v)
        lost -= loss
        counted[str(market)] = _s(loss)
        seq.append((own.get("at"), str(market), min(n, v)))
    for market, row in sorted(history.items()):
        if market in venue or not isinstance(row, Mapping):
            continue
        when, o = row.get("at"), _history_net(row, history_recorded(row))
        if when is None or o is None:
            return no("CAMPAIGN_HISTORY_UNREADABLE", **out)
        if when < start:
            continue
        if when <= issued:
            #: settled in this campaign before the owner wrote this
            #: document, and not reconciled in it
            return no("CAMPAIGN_RESULT_NOT_RECONCILED", market=str(market),
                      **out)
        loss = min(ZERO, o)
        lost -= loss
        counted[str(market)] = _s(loss)
        seq.append((when, str(market), o))
    room = cap - lost
    if stop is not None:
        k, usd = stop
        if any(not isinstance(w, dt.datetime) for w, _m, _o in seq):
            return no("CAMPAIGN_HISTORY_UNREADABLE", **out)
        run, worst = [], []
        for _w, m, o in sorted(seq, key=lambda r: (r[0], r[1])):
            run = run + [m] if o <= -usd else []
            if len(run) >= k and not worst:
                worst = list(run)
        out.update(stop_consecutive_losses=k,
                   stop_loss_per_window_usd=_s(usd),
                   consecutive_losses_now=len(run))
        if worst:
            return no(CONSEC_STOP_REASON, lost_usd=_s(lost),
                      room_usd=_s(room), gross_lost_usd=_s(lost),
                      gross_room_usd=_s(room), loss_basis=CAMPAIGN_LOSS_BASIS,
                      stop_markets=worst, **out)
    #: THE BASIS IS NAMED, not changed: only losing windows count (a
    #: winning window does not give room back), so `lost_usd` is GROSS.
    out.update(lost_usd=_s(lost), room_usd=_s(room), markets=counted,
               loss_basis=CAMPAIGN_LOSS_BASIS, gross_lost_usd=_s(lost),
               gross_room_usd=_s(room))
    if room <= ZERO:
        return no("CAMPAIGN_LOSS_EXHAUSTED", **out)
    return dict(out, ok=True, reason=None)


STRADDLE_PACE_SIDE_CAP_ENV = "L5_BTC5M_STRADDLE_SIDE_CAP_PACING"
PACE_SIDE_CAP_TOKEN = "LINEAR_TO_ENTRY_CUTOFF"


def straddle_pace_side_cap(default: bool = False) -> bool:
    """See `Params.straddle_pace_side_cap`. Only the exact token enables
    it; anything else keeps the default."""
    raw = os.environ.get(STRADDLE_PACE_SIDE_CAP_ENV)
    if raw is None or not raw.strip():
        return default
    return raw.strip() == PACE_SIDE_CAP_TOKEN


STRADDLE_STOP_ADD_BELOW_COST_ENV = "L5_BTC5M_STRADDLE_STOP_ADD_BELOW_COST"


STRADDLE_PAYOFF_SIZING_ENV = "L5_BTC5M_STRADDLE_PAYOFF_SIZING"


def straddle_unified_sizing() -> bool:
    """`Params.straddle_unified_sizing`: on only for "1"/"ON"/"TRUE"."""
    return os.environ.get("L5_BTC5M_STRADDLE_UNIFIED_SIZING", "").strip(
    ).upper() in ("1", "ON", "TRUE")


#: LOG THE COMPLETION'S VERDICT IN EVERY STEP (default OFF; exactly "YES").
#:
#: `evaluation["completion"]` carries why the selective taker completion
#: did or did not cross (`cross_why`, the offer it priced, its limit, fee
#: and saving) and `evaluation["pair_completion"]` how the maker
#: completion was priced. Neither reached the step report, and the STEP
#: log's `hedge` block belongs to the disabled hedge path, so it is null
#: on every step of a straddle window: a stranded leg could not say from
#: the log whether the taker path was reached. With this on, both ride in
#: the STEP log under sizing.completion. Reporting only.
STEP_LOG_COMPLETION_ENV = "L5_BTC5M_STEP_LOG_COMPLETION"


#: SUBMIT EVIDENCE LOG (default OFF; reporting only, decides nothing).
#:
#: Offline replay of the 2026-12-08 campaigns could not model 7 of 10
#: opening rejects: the lane's own book at decision never crosses (the
#: post-only guard sees to that), the venue's order row carries no reject
#: reason, and 6 live orders have no surviving STEP line. With
#: L5_BTC5M_SUBMIT_EVIDENCE_LOG=YES each submit prints one
#: L5_BTC5M_SUBMIT_EVIDENCE line: the book this step priced on (as held,
#: scalars only), the local wall clock just before and after the venue
#: call, and the descriptive scalars of the venue's ack (same key filter
#: as `venue_order_evidence`, so a reject reason shows if the ack has one).
#: Nothing it computes is read back; any error in it is swallowed.
SUBMIT_EVIDENCE_LOG_ENV = "L5_BTC5M_SUBMIT_EVIDENCE_LOG"


WINWIN_PROTECT_ENV = "L5_BTC5M_WINWIN_PROTECT"


def winwin_protect_on() -> bool:
    """L5_BTC5M_WINWIN_PROTECT=ON: no adds once worst-case payoff >= 0."""
    return (os.environ.get(WINWIN_PROTECT_ENV) or "").strip() == "ON"


def submit_evidence_log_on() -> bool:
    return str(os.environ.get(SUBMIT_EVIDENCE_LOG_ENV) or "").strip().upper() in ("YES", "ON", "1", "TRUE")


def _scalars(doc: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if isinstance(doc, Mapping):
        for k, v in doc.items():
            if isinstance(v, Mapping) or isinstance(v, (list, tuple, set)):
                continue
            out[str(k)] = v if (v is None or isinstance(v, bool)) else str(v)[:EVIDENCE_MAX_CHARS]
    return out


def submit_evidence_doc(market: Any, coid: Any, intent: Mapping[str, Any], book: Any,
                        t_send: float, t_ack: float, ack: Any) -> Dict[str, Any]:
    """One submit's evidence. Pure apart from its inputs; never raises."""
    try:
        depth = book.get("depth_at_decision") if isinstance(book, Mapping) else None
        return {"market": market, "client_order_id": coid,
                "side": intent.get("side"), "price": str(intent.get("price")),
                "qty": str(intent.get("qty")), "post_only": intent.get("post_only"),
                "t_send_local": round(t_send, 4), "t_ack_local": round(t_ack, 4),
                "book": _scalars(book), "depth": _scalars(depth),
                "ack": venue_order_evidence(ack) if isinstance(ack, Mapping) else {},
                "ack_order": venue_order_evidence(ack.get("order"))
                if isinstance(ack, Mapping) and isinstance(ack.get("order"), Mapping) else {}}
    except Exception as exc:                                   # noqa: BLE001
        return {"market": market, "error": type(exc).__name__}


#: PER-PROCESS MONOTONIC SEQUENCES for log-loss detection (logging only).
#: `_SUBMIT_EVIDENCE_SEQ` numbers every L5_BTC5M_SUBMIT_EVIDENCE line and
#: `_STEP_ID_SEQ` numbers every executor step while the flag is on; the
#: runner numbers its STEP lines separately. A gap in any of them, within
#: one `proc`, means a line was lost. `proc` is a random per-process tag so
#: a restart's reset sequence is not read as a gap. No decision reads them.
#: stdlib only, imported where used so the module's import list (pinned by
#: its isolation test) is unchanged. next() on itertools.count is atomic
#: under the GIL, so concurrent steps cannot hand out one number twice.
EVIDENCE_PROC = os.urandom(6).hex()
_SEQS: Dict[str, Any] = {}

SUBMIT_OUTCOME_ACCEPTED = "ACCEPTED"
SUBMIT_OUTCOME_VENUE_REJECTED = "VENUE_REJECTED"
SUBMIT_OUTCOME_EXCEPTION = "EXCEPTION"
SUBMIT_OUTCOME_TIMEOUT = "TIMEOUT"
SUBMIT_OUTCOME_GUARD_REFUSED = "GUARD_REFUSED"


def _next(name: str) -> int:
    import itertools
    return next(_SEQS.setdefault(name, itertools.count(1)))


def next_step_id() -> int:
    return _next("step_id")


def _next_submit_seq() -> int:
    return _next("submit_evidence")


#: what an exception message must never carry into a log line
_REDACT_PATTERNS = (
    r"(?i)(authorization|bearer|api[-_ ]?key|secret|token|"
    r"signature|passw(or)?d|cookie|x-[a-z-]+)\s*[:=]?\s*\S+",
    r"0x[0-9a-fA-F]{8,}",                                     # wallet / hex ids
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",                         # uuids (accounts)
    r"[A-Za-z0-9+/_=-]{32,}",                                  # keys, sigs, b64
    r"\d{8,}",                                                 # account numbers
)


def safe_exception_text(exc: BaseException, limit: int = 160) -> str:
    """Exception message with anything credential- or identity-shaped
    redacted. Never raises."""
    try:
        import re
        msg = str(exc)
        for rx in _REDACT_PATTERNS:
            msg = re.sub(rx, "<redacted>", msg)
        return msg[:limit]
    except Exception:                                          # noqa: BLE001
        return "<unprintable>"


def _is_timeout(exc: BaseException) -> bool:
    try:
        import socket
        if isinstance(exc, (TimeoutError, socket.timeout)):
            return True
    except Exception:                                          # noqa: BLE001
        pass
    return "timeout" in type(exc).__name__.lower() \
        or "timed out" in str(exc).lower()


#: the accumulation campaign switch; named here and in
#: the probe module's ACCUMULATION_ENV (a test holds them equal)
ACCUMULATION_ENV = "L5_BTC5M_ACCUMULATION"


def _accum_evidence_fields(order: Any) -> Dict[str, Any]:
    """The order's reason and strategy for a submit-evidence line, so a
    line is attributable without the ledger. Empty unless the accumulation
    switch (L5_BTC5M_ACCUMULATION) is set. Never raises."""
    try:
        if not (os.environ.get(ACCUMULATION_ENV) or "").strip():
            return {}
        return {"reason": (order or {}).get("reason"),
                "strategy": _strategy_of(order)}
    except Exception:                                          # noqa: BLE001
        return {}


def _reservation_loss_evidence(why, detail, exposure, step_room):
    """Numeric evidence only. Use the original locked verdict, never reread holds."""
    if why != "SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_LOSS_ROOM":
        return {}
    try:
        values = {k: detail.get(k) for k in (
            "worst_case_loss_usd", "other_holds_usd", "loss_cap_usd")}
        values.update({k: exposure.get(k) for k in (
            "reservation_fee_usd", "scaled_campaign_loss_budget_usd", "daily_loss_room_usd")})
        values["step_loss_room_usd"] = step_room
        clean = {}
        for key, raw in values.items():
            value = _dec(raw)
            if value is not None:
                clean[key] = str(value)
        return {"reservation_loss": clean} if clean else {}
    except Exception:
        return {}


def emit_submit_evidence(outcome: str, doc: Mapping[str, Any],
                         step_id: Any, arm: Any = None) -> None:
    """Print one L5_BTC5M_SUBMIT_EVIDENCE line. Never raises. `arm` (the
    executor's accumulation arm for this step) is added only when set."""
    try:
        line = dict(doc)
        if arm is not None:
            line["accumulation_arm"] = arm
        if current_ab_arm() is not None:
            line["ab_arm"] = current_ab_arm()
        from src import l5_btc5m_winwin_seed as _WWS
        if _WWS.SIZE_STATE.get("arm") is not None:
            line["size_arm"] = _WWS.SIZE_STATE["arm"]
            line["open_qty"] = str(_WWS.SIZE_STATE["open_qty"])
            line["intended_open_qty"] = str(_WWS.SIZE_STATE["open_qty"])
            if _WWS.SIZE_STATE.get("last_open") is not None:
                line["size_open"] = _WWS.SIZE_STATE["last_open"]
        line.update({"outcome": outcome, "seq": _next_submit_seq(),
                     "step_id": step_id, "proc": EVIDENCE_PROC})
        print("L5_BTC5M_SUBMIT_EVIDENCE %s" % json.dumps(
            line, sort_keys=True, default=str), flush=True)
    except Exception:                                          # noqa: BLE001
        pass


_COMPLETION_VERDICT_KEYS = (
    "why", "side", "price", "qty", "pair_cost", "cross", "cross_why",
    "cross_ask", "cross_limit", "cross_fee_per_share",
    "cross_saving_per_share")
_PAIR_PLAN_KEYS = ("action", "held_side", "completing_side", "held_avg",
                   "book_bid", "cap", "cap_price")


def step_log_completion_on() -> bool:
    return os.environ.get(STEP_LOG_COMPLETION_ENV) == "YES"


def completion_verdict(comp: Any, pair_plan: Any = None
                       ) -> Optional[Dict[str, Any]]:
    """The compact, JSON-safe completion verdict for the STEP log, or None
    when the decision carried none. Pure; never raises."""
    try:
        if not isinstance(comp, Mapping):
            return None

        def plain(v: Any) -> Any:
            if v is None or isinstance(v, (bool, int, float, str)):
                return v
            return _s(v) if isinstance(v, Decimal) else str(v)

        out = {k: plain(comp.get(k)) for k in _COMPLETION_VERDICT_KEYS
               if k in comp}
        if isinstance(pair_plan, Mapping) and pair_plan.get("action"):
            out["maker"] = {k: plain(pair_plan.get(k))
                            for k in _PAIR_PLAN_KEYS if k in pair_plan}
        return out
    except Exception as exc:                                   # noqa: BLE001
        return {"error": type(exc).__name__}


#: OPENING GUARD AFTER A POST-ONLY REJECT (default OFF: unset, 0 or
#: unreadable). Seconds, capped at OPEN_AFTER_REJECT_GUARD_MAX_S.
#:
#: WHAT IT IS. The venue REJECTS a post-only buy whose limit is at or
#: through the offer when it arrives: between the book this lane priced
#: and the insert, the offer on that side fell to our bid. That is a
#: free, millisecond-resolution observation that the side is being sold
#: through. With the guard on, a FLAT window does not re-open the SAME
#: side at a LOWER price for this many seconds after such a reject.
#:
#: EVIDENCE (analysis/l5/btc5m/completion_forensic_20261208/): formed on
#: 16:40Z 2026-12-08 (UP 0.42 rejected, UP 0.35 sent 5.6 s later, filled
#: in 41 ms inside a sell sweep, never completable at any pair cost
#: below 1.00); out of sample on the 24 Friday openings it flags 4, of
#: which 2 never paired, against 3 of the other 20. Small samples: this
#: is a hypothesis for a bounded validation, not a proven rule.
#:
#: WHAT IT CANNOT DO. It only ever drops a PLACE. It never touches a
#: window that holds inventory on either side, so it cannot delay or
#: block a completion; it never sends, reprices, resizes or crosses.
OPEN_AFTER_REJECT_GUARD_ENV = "L5_BTC5M_OPEN_AFTER_REJECT_GUARD_S"
OPEN_AFTER_REJECT_GUARD_MAX_S = 60.0
OPEN_AFTER_REJECT_REASON = "OPEN_AFTER_REJECT_GUARD"
#: the opening legs this guard may drop; a completion is never one
OPEN_AFTER_REJECT_ORDER_REASONS = ("STRADDLE_LEG",)


def open_after_reject_guard_s() -> float:
    """Seconds the opening guard holds a side after a post-only reject.
    0.0 (off) for unset, unreadable, non-finite or non-positive."""
    raw = os.environ.get(OPEN_AFTER_REJECT_GUARD_ENV)
    if raw is None or not raw.strip():
        return 0.0
    try:
        v = float(raw.strip())
    except (TypeError, ValueError):
        return 0.0
    if not (v == v) or v in (float("inf"), float("-inf")) or v <= 0:
        return 0.0
    return min(v, OPEN_AFTER_REJECT_GUARD_MAX_S)


def open_after_reject_block(order: Any, rows: Any, inventory: Any,
                            now: Any, guard_s: float
                            ) -> Optional[Dict[str, Any]]:
    """Should this PLACE be dropped by the opening guard? Pure.

    Returns None (send it) unless ALL hold: the guard is on; the order is
    a post-only BUY opening leg; the window is flat on BOTH sides; and one
    of OUR orders on the same side was REJECTED by the venue unfilled
    within `guard_s` seconds at a price strictly above this one. Anything
    unreadable returns None: the guard never refuses on what it cannot
    read, and never refuses a completion.
    """
    try:
        if not guard_s or guard_s <= 0 or now is None:
            return None
        if not isinstance(order, Mapping) or order.get("op") != "PLACE":
            return None
        if order.get("post_only") is not True \
                or order.get("intent", "BUY") != "BUY" \
                or str(order.get("reason")) not in \
                OPEN_AFTER_REJECT_ORDER_REASONS:
            return None
        side, px = order.get("side"), _dec(order.get("price"))
        if side not in (C.UP, C.DOWN) or px is None:
            return None
        if not isinstance(inventory, Mapping):
            return None
        for s_ in (C.UP, C.DOWN):
            q = _dec((inventory.get(s_) or {}).get("qty"))
            if q is None or q != ZERO:
                return None                 # not flat: never our business
        best = None
        for r in rows or ():
            if not isinstance(r, Mapping) or r.get("side") != side:
                continue
            if "REJECTED" not in str(r.get("venue_state") or "").upper():
                continue
            if (_dec(r.get("filled_qty")) or ZERO) != ZERO:
                continue
            rpx, made = _dec(r.get("price")), _parse_utc(r.get("created_at"))
            if rpx is None or made is None or rpx <= px:
                continue
            age = (now - made).total_seconds()
            if age < 0 or age > guard_s:
                continue
            if best is None or age < best["age_s"]:
                best = {"rejected_price": _s(rpx), "age_s": round(age, 3),
                        "rejected_order": r.get("venue_order_id")}
        if best is None:
            return None
        return dict(best, side=side, price=_s(px), guard_s=guard_s)
    except Exception:                                          # noqa: BLE001
        return None                         # a guard that fails is off


def open_after_reject_detail(order: Any, blk: Any) -> Dict[str, Any]:
    """The structured refusal detail the STEP log carries beside the bare
    OPEN_AFTER_REJECT_GUARD reason. Pure; reporting only."""
    o = order if isinstance(order, Mapping) else {}
    b = blk if isinstance(blk, Mapping) else {}
    px = _dec(o.get("price"))
    return {"reason": OPEN_AFTER_REJECT_REASON,
            "side": o.get("side", b.get("side")),
            "our_price": _s(px) if px is not None else b.get("price"),
            "rejected_price": b.get("rejected_price"),
            "rejected_age_s": b.get("age_s"),
            "guard_s": b.get("guard_s")}


def opening_leg_classification(order: Any, inventory: Any, book: Any
                               ) -> Optional[Dict[str, Any]]:
    """FAVOURITE / UNDERDOG / TIE for an opening leg. Pure; reporting only.

    Applies to a STRADDLE_LEG PLACE in a window flat on BOTH sides. The
    book is UP's (bid, ask); DOWN's bid is 1 - UP's ask. The side's bid is
    compared with the other side's bid; where either bid is unreadable the
    mids are compared instead. None when not an opening leg or nothing
    readable: never raises.
    """
    try:
        if not isinstance(order, Mapping) or order.get("op") != "PLACE" \
                or str(order.get("reason")) != "STRADDLE_LEG":
            return None
        side = order.get("side")
        if side not in (C.UP, C.DOWN) or not isinstance(inventory, Mapping):
            return None
        for s_ in (C.UP, C.DOWN):
            q = _dec((inventory.get(s_) or {}).get("qty"))
            if q is None or q != ZERO:
                return None
        bk = book if isinstance(book, Mapping) else {}
        ub, ua = _dec(bk.get("bid")), _dec(bk.get("ask"))
        bids = {C.UP: ub, C.DOWN: (D(1) - ua) if ua is not None else None}
        mids = {C.UP: None, C.DOWN: None}
        if ub is not None and ua is not None:
            mids[C.UP] = (ub + ua) / 2
            mids[C.DOWN] = D(1) - mids[C.UP]
        other = C.DOWN if side == C.UP else C.UP
        basis, src = "bid", bids
        if bids[side] is None or bids[other] is None:
            basis, src = "mid", mids
        mine, theirs = src[side], src[other]
        if mine is None or theirs is None:
            cls = None
        elif mine > theirs:
            cls = "FAVOURITE"
        elif mine < theirs:
            cls = "UNDERDOG"
        else:
            cls = "TIE"
        px = _dec(order.get("price"))
        return {"side": side, "price": _s(px) if px is not None else None,
                "class": cls, "basis": basis,
                "side_px": _s(mine) if mine is not None else None,
                "other_px": _s(theirs) if theirs is not None else None}
    except Exception:                                          # noqa: BLE001
        return None


STRADDLE_TRAJECTORY_DIP_ENV = "L5_BTC5M_STRADDLE_TRAJECTORY_DIP_USD"
TRAJECTORY_DIP_MAX = D("0.10")


def straddle_trajectory_dip_usd() -> Decimal:
    """`Params.straddle_trajectory_dip_usd`. Accepted only in (0, 0.10];
    unset, unreadable or out of range is 0 (off: the lock stays terminal)."""
    try:
        v = D((os.environ.get(STRADDLE_TRAJECTORY_DIP_ENV) or "").strip())
    except Exception:                                  # noqa: BLE001
        return D("0")
    if not v.is_finite() or v <= 0 or v > TRAJECTORY_DIP_MAX:
        return D("0")
    return v


STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV = "L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE"


def straddle_trajectory_lock_preserve() -> bool:
    """`Params.straddle_trajectory_lock_preserve`: on only for the exact
    spelling "YES"; unset or anything else (including "ALTERNATE", which
    is resolved per window by `lock_grow_arm`) is off here."""
    return (os.environ.get(STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV) or ""
            ).strip() == "YES"


STRADDLE_TRAJECTORY_LOCK_MIN_ENV = "L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_MIN_USD"
LOCK_MIN_MAX = D("0.10")


def straddle_trajectory_lock_min_usd() -> Decimal:
    """`Params.straddle_trajectory_lock_min_usd`, accepted in [0, 0.10].
    Unset, unreadable or out of range is 0: protect EVERY lock (the
    stricter reading), never a larger threshold."""
    try:
        v = D((os.environ.get(STRADDLE_TRAJECTORY_LOCK_MIN_ENV) or "0"
               ).strip())
    except Exception:                                  # noqa: BLE001
        return D("0")
    if not v.is_finite() or v < 0 or v > LOCK_MIN_MAX:
        return D("0")
    return v


#: ORDER-READ RETRY (ww3 2026-12-20; default OFF, exact "ON" enables).
#: Live evidence: in 4 of 5 opening-fallback crossings the order filled at
#: the venue within ~2 ms of creation and the ONE exact-id read made right
#: after the ack raised a transport error (logged only as
#: ORDER_READ_FAILED:HTTPError); the order went UNCERTAIN, the ledger halted
#: for one step (10-20 s) and the next read booked the fill. The one
#: crossing that did NOT fill read cleanly. With this ON, `_read` retries a
#: read that RAISED (never one that answered: an incoherent row stays
#: UNCERTAIN at once) after each of ORDER_READ_RETRY_BACKOFF_S, then fails
#: closed exactly as before. It is a GET of the same venue id: nothing is
#: submitted, re-sent or cancelled, so no duplicate order is possible.
ORDER_READ_RETRY_ENV = "L5_BTC5M_ORDER_READ_RETRY"
ORDER_READ_RETRY_BACKOFF_S = (0.25, 0.5, 1.0)


def order_read_retry_on(env: Optional[Mapping[str, str]] = None) -> bool:
    return ((os.environ if env is None else env).get(ORDER_READ_RETRY_ENV)
            or "") == "ON"


def read_error_tag(exc: BaseException) -> str:
    """Type name plus the HTTP status when the exception carries one
    (`code` / `status`), e.g. "HTTPError:404"; evidence only."""
    code = getattr(exc, "code", None)
    if code is None:
        code = getattr(exc, "status", None)
    return type(exc).__name__ + ("" if code is None else ":%s" % code)


STRADDLE_NO_AVG_DOWN_TOL_ENV = "L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL"
NO_AVG_DOWN_TOL_MAX = D("0.10")


def straddle_no_avg_down_tol() -> Optional[Decimal]:
    """`Params.straddle_no_avg_down_tol`. UNSET (or empty) is None: the
    guard is off and nothing changes. A value in [0, 0.10] is the
    tolerance. Set but unreadable or out of range is 0, the STRICTEST
    reading (never "off" because a value was mistyped)."""
    raw = (os.environ.get(STRADDLE_NO_AVG_DOWN_TOL_ENV) or "").strip()
    if not raw:
        return None
    try:
        v = D(raw)
    except Exception:                                  # noqa: BLE001
        return D("0")
    if not v.is_finite() or v < 0 or v > NO_AVG_DOWN_TOL_MAX:
        return D("0")
    return v


STRADDLE_EXTEND_CUTOFF_ENV = "L5_BTC5M_STRADDLE_LATE_EXTEND_CUTOFF_S"
LATE_EXTEND_CUTOFF_MAX_S = 300.0


def straddle_extend_cutoff_s() -> Optional[float]:
    """`Params.straddle_extend_cutoff_s`. UNSET (or empty) is None:
    the cutoff is off and nothing changes. A number of seconds in
    [0, 300] is the cutoff. Set but unreadable or out of range is 0, the
    STRICTEST reading: completion-only for the whole window (never "off"
    because a value was mistyped)."""
    raw = (os.environ.get(STRADDLE_EXTEND_CUTOFF_ENV) or "").strip()
    if not raw:
        return None
    try:
        v = float(raw)
    except ValueError:
        return 0.0
    if not (v == v) or v < 0 or v > LATE_EXTEND_CUTOFF_MAX_S:
        return 0.0
    return v


COMPLETION_DEPTH_ENV = "L5_BTC5M_STRADDLE_COMPLETION_MAX_DEPTH_TICKS"
COMPLETION_DEPTH_MAX_TICKS = 99


def straddle_completion_max_depth_ticks() -> Optional[int]:
    """`Params.straddle_completion_max_depth_ticks`. UNSET (or empty) is
    None: off, nothing changes. An integer in [0, 99] is the cap. Set but
    unreadable or out of range is 0, the strictest reading (no deficit-side
    buy below that side's bid), never "off"."""
    raw = (os.environ.get(COMPLETION_DEPTH_ENV) or "").strip()
    if not raw:
        return None
    try:
        v = int(raw)
    except ValueError:
        return 0
    if v < 0 or v > COMPLETION_DEPTH_MAX_TICKS:
        return 0
    return v


ACTION_EVAL_ENV = "L5_BTC5M_ACTION_EVAL"


def action_eval_on() -> bool:
    """`Params.action_eval`: True only for the exact spelling SHADOW. It is
    evaluation only (a report field); it never changes an order."""
    return (os.environ.get(ACTION_EVAL_ENV) or "").strip() == "SHADOW"


def _slug_window_index(market: Any) -> Optional[int]:
    """5-minute window index since 00:00Z from a slug ending in
    `-YYYY-MM-DD-HHMMz`, or None. Plain string checks: this module's
    import surface is pinned to the stdlib it already uses."""
    if not isinstance(market, str) or len(market) < 17:
        return None
    tail = market[-17:]
    if tail[0] != "-" or tail[5] != "-" or tail[8] != "-" \
            or tail[11] != "-" or tail[-1] != "z":
        return None
    digits = tail[1:5] + tail[6:8] + tail[9:11] + tail[12:16]
    if not (digits.isascii() and digits.isdigit()):
        return None
    hh, mm = int(tail[12:14]), int(tail[14:16])
    if hh > 23 or mm > 59:
        return None
    return (hh * 60 + mm) // 5


STRADDLE_NO_AVG_DOWN_ARM_ENV = "L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM"


def no_avg_down_arm(market: Any) -> Dict[str, Any]:
    """PRE-REGISTERED A/B ASSIGNMENT for the no-averaging-down guard.

    Only when the guard is configured (`L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL`
    set) AND L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM is exactly ALTERNATE. The
    arm is a pure function of the window in the market slug, like
    `lock_grow_arm`: 5-minute window index since 00:00Z, odd -> G (guard
    ON), even -> C (control, guard OFF). An unparseable slug is arm C: the
    experiment can only ever fall back to the unchanged live rule. Without
    ALTERNATE a configured guard is on in every window. The anchor is
    recorded in both arms (a ledger field only), so a window's arm never
    depends on what the previous window recorded."""
    tol = straddle_no_avg_down_tol()
    if tol is None:
        return {"mode": "OFF", "arm": None, "on": False}
    mode = (os.environ.get(STRADDLE_NO_AVG_DOWN_ARM_ENV) or "").strip()
    if mode != "ALTERNATE":
        return {"mode": "ON", "arm": "G", "on": True, "tol": str(tol)}
    idx = _slug_window_index(market)
    if idx is None:
        return {"mode": "ALTERNATE", "arm": "C", "on": False,
                "tol": str(tol), "why": "SLUG_UNPARSEABLE"}
    on = idx % 2 == 1
    return {"mode": "ALTERNATE", "arm": "G" if on else "C", "on": on,
            "tol": str(tol), "window_index": idx}


STRADDLE_OPEN_OFFSET_TICKS_ENV = "L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS"
STRADDLE_OPEN_OFFSET_ARM_ENV = "L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM"


def straddle_open_offset_ticks() -> int:
    """`Params.straddle_open_offset_ticks`: exactly one of "0".."3".
    Unset, empty, unreadable or out of range is 0 (off)."""
    raw = (os.environ.get(STRADDLE_OPEN_OFFSET_TICKS_ENV) or "").strip()
    if raw in ("0", "1", "2", "3"):
        return int(raw)
    return 0


def open_offset_arm(market: Any) -> Dict[str, Any]:
    """PRE-REGISTERED A/B ASSIGNMENT for the opening-leg offset probe.

    Only when the offset is configured (L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS
    in 1..3). With L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM exactly ALTERNATE the
    arm is a pure function of the window in the market slug, like
    `no_avg_down_arm`: 5-minute window index since 00:00Z, odd -> T (offset
    ON), even -> C (control, opening legs at the book rung). An unparseable
    slug is arm C: the probe can only ever fall back to the unchanged live
    rule. Without ALTERNATE a configured offset is on in every window."""
    k = straddle_open_offset_ticks()
    if k == 0:
        return {"mode": "OFF", "arm": None, "on": False, "ticks": 0}
    mode = (os.environ.get(STRADDLE_OPEN_OFFSET_ARM_ENV) or "").strip()
    if mode != "ALTERNATE":
        return {"mode": "ON", "arm": "T", "on": True, "ticks": k}
    idx = _slug_window_index(market)
    if idx is None:
        return {"mode": "ALTERNATE", "arm": "C", "on": False, "ticks": k,
                "why": "SLUG_UNPARSEABLE"}
    on = idx % 2 == 1
    return {"mode": "ALTERNATE", "arm": "T" if on else "C", "on": on,
            "ticks": k, "window_index": idx}


ADAPTIVE_COMPLETION_ENV = "L5_BTC5M_ADAPTIVE_COMPLETION"
AC_LOSS_BUDGET_ENV = "L5_BTC5M_AC_LOSS_BUDGET_USD"
#: FILL REASSESS (candidate 2026-12-16; exact "ON", default unset = nothing
#: changes): see Btc5mExecutor._fill_reassess_ok.
FILL_REASSESS_ENV = "L5_BTC5M_WW_FILL_REASSESS"
#: "MEASURE": the decision stays the switch-off one; the step trace records
#: when the rule would have re-entered (fill_reassess_measure).
FILL_REASSESS_MEASURE = "MEASURE"
#: PAYOFF SLOTS measurement: at most one record per this many seconds of the
#: window while the difference is the same one; a NEW difference is recorded
#: at once. An evaluation slower than the budget switches measurement off
#: for the rest of the process (the trading path is never slowed twice).
PAYOFF_SLOTS_MEASURE_EVERY_S = D("30")
PAYOFF_SLOTS_MEASURE_BUDGET_S = 0.25
#: ACCUMULATION SPLIT (log only; exact "ON", default unset = the settlement
#: record has no such key): see src/l5_btc5m_accum_split.py.
ACCUM_SPLIT_ENV = "L5_BTC5M_ACCUM_SPLIT_LOG"
#: KEEP VALID RESTING (2026-12-16; default unset = nothing changes, nothing
#: is read). "ON" = a band of 2 ticks, or an integer "1".."5" = that many
#: ticks; anything else = off. See Btc5mExecutor._keep_valid_resting and
#: WW.KEEP_VALID_RESTING_ENV.
KEEP_VALID_RESTING_ENV = "L5_BTC5M_KEEP_VALID_RESTING"


def keep_valid_resting_ticks(env: Optional[Mapping[str, str]] = None
                             ) -> Optional[int]:
    """None = off (unset or unreadable); else the price band in ticks."""
    from src import l5_btc5m_winwin_seed as WW
    return WW.keep_valid_resting_ticks(env)


AC_MIN_DWELL_ENV = "L5_BTC5M_AC_MIN_DWELL_S"
AC_EV_MARGIN_ENV = "L5_BTC5M_AC_EV_MARGIN_USD"


def adaptive_completion_arm(market: Any) -> Dict[str, Any]:
    """PRE-REGISTERED A/B ASSIGNMENT for adaptive completion repricing.

    L5_BTC5M_ADAPTIVE_COMPLETION: unset/anything else -> OFF (arm A, the
    unchanged controller); exactly ON -> arm B every window; exactly
    ALTERNATE -> a pure function of the window in the slug, odd 5-minute
    index since 00:00Z -> B, even -> A. Unparseable slug -> A. The budget
    (L5_BTC5M_AC_LOSS_BUDGET_USD, default 0.05), dwell (..._MIN_DWELL_S,
    default 20) and EV margin (..._EV_MARGIN_USD, default 0.002) must read
    as non-negative numbers, the budget at most 0.50; otherwise arm A."""
    mode = (os.environ.get(ADAPTIVE_COMPLETION_ENV) or "").strip()
    if mode not in ("ON", "ALTERNATE"):
        return {"mode": "OFF", "arm": None, "on": False}

    def num(env, dflt):
        raw = (os.environ.get(env) or "").strip()
        try:
            v = D(raw) if raw else D(dflt)
        except (InvalidOperation, ValueError):
            return None
        return v if v.is_finite() and v >= 0 else None
    b = num(AC_LOSS_BUDGET_ENV, "0.05")
    dw = num(AC_MIN_DWELL_ENV, "20")
    mg = num(AC_EV_MARGIN_ENV, "0.002")
    cfg = {"budget_usd": None if b is None else str(b),
           "min_dwell_s": None if dw is None else str(dw),
           "ev_margin_usd": None if mg is None else str(mg)}
    if b is None or dw is None or mg is None or b > D("0.50"):
        return dict(cfg, mode=mode, arm="A", on=False, why="CONFIG_UNREADABLE")
    cfg.update(_budget=b, _dwell=float(dw), _margin=mg)
    if mode == "ON":
        return dict(cfg, mode="ON", arm="B", on=True)
    idx = _slug_window_index(market)
    if idx is None:
        return dict(cfg, mode="ALTERNATE", arm="A", on=False,
                    why="SLUG_UNPARSEABLE")
    on = idx % 2 == 1
    return dict(cfg, mode="ALTERNATE", arm="B" if on else "A", on=on,
                window_index=idx)


def lock_grow_arm(market: Any) -> Dict[str, Any]:
    """PRE-REGISTERED A/B ASSIGNMENT for the lock-and-grow experiment.

    Only for the exact spelling L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=
    ALTERNATE. The arm is a pure function of the window in the market slug
    (`...-YYYY-MM-DD-HHMMz`): 5-minute window index since 00:00Z, odd -> B
    (lock-and-grow ON), even -> A (live rule). Deterministic, survives any
    restart, and is reported on every STEP so each window's attribution
    is unambiguous. An unparseable slug is arm A (the unchanged live rule):
    the experiment can only ever fall back to the control."""
    mode = (os.environ.get(STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV) or ""
            ).strip()
    if mode == "YES":
        return {"mode": "YES", "arm": "B", "on": True}
    if mode != "ALTERNATE":
        return {"mode": "OFF", "arm": None, "on": False}
    idx = _slug_window_index(market)
    if idx is None:
        return {"mode": "ALTERNATE", "arm": "A", "on": False,
                "why": "SLUG_UNPARSEABLE"}
    on = idx % 2 == 1
    return {"mode": "ALTERNATE", "arm": "B" if on else "A", "on": on,
            "window_index": idx}


#: ---------------- OPT-IN LOSS RECOVERY. Every switch is DEFAULT OFF and
#: needs an exact spelling; anything else is off.
STRADDLE_RECOVERY_MODE_ENV = "L5_BTC5M_STRADDLE_RECOVERY_MODE"
RECOVERY_TAKER_ENV = "L5_BTC5M_RECOVERY_TAKER"
RECOVERY_PAIR_CAP_EXEMPT_ENV = "L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT"
#: no recovery cross may spend more than this, whatever params say
RECOVERY_TAKER_MAX_USD_CEILING = D("0.10")


def recovery_taker_allowed() -> bool:
    """Whether a recovery order may cross. Exact YES only."""
    return (os.environ.get(RECOVERY_TAKER_ENV) or "").strip() == "YES"


def straddle_recovery_mode() -> str:
    """`Params.straddle_recovery_mode`. "MAKER" or "MAKER_THEN_TAKER"
    exactly; anything else, unset included, is "OFF". MAKER_THEN_TAKER is
    granted only together with L5_BTC5M_RECOVERY_TAKER=YES and is
    otherwise reduced to MAKER, so the controller never plans a cross the
    executor would refuse."""
    raw = (os.environ.get(STRADDLE_RECOVERY_MODE_ENV) or "").strip()
    if raw == C.RECOVERY_MAKER:
        return C.RECOVERY_MAKER
    if raw == C.RECOVERY_MAKER_THEN_TAKER:
        return (C.RECOVERY_MAKER_THEN_TAKER if recovery_taker_allowed()
                else C.RECOVERY_MAKER)
    return C.RECOVERY_OFF


def recovery_pair_cap_exempt() -> bool:
    """`Params.straddle_recovery_pair_cap_exempt`. Exact YES only."""
    return (os.environ.get(RECOVERY_PAIR_CAP_EXEMPT_ENV) or "").strip() \
        == "YES"


def recovery_taker_fault(order: Mapping[str, Any],
                         inv: Mapping[str, Any],
                         working_same_side_qty: Decimal,
                         book: Any,
                         max_usd: Decimal,
                         fee_coef: Decimal,
                         depth_haircut: Decimal) -> Optional[str]:
    """Why this crossing RECOVERY may not be sent, or None.

    Judged on the executor's OWN ledger inventory, never on the order:
      * a fresh step book that shows the offer and enough displayed depth
        (at most `depth_haircut` of it is taken);
      * the price that could actually be paid -- the worse of the offer
        plus the slippage allowance and our own limit -- times the
        quantity within the recovery notional cap;
      * the quantity within the held unmatched deficit on the OTHER side,
        net of our own working orders on this side, so a recovery never
        flips the position or doubles a hedge already working;
      * and the worst settlement outcome, at that price plus the taker
        fee, strictly better than without it.
    """
    if str(order.get("reason")) != C.RECOVERY_REASON:
        return "RECOVERY_REASON_REQUIRED"
    side = order.get("side")
    if side not in C.SIDES:
        return "SIDE_UNREADABLE"
    qty, own = _dec(order.get("qty")), _dec(order.get("price"))
    if qty is None or qty <= 0 or own is None or not (ZERO < own < D("1")):
        return "ORDER_UNREADABLE"
    if not isinstance(book, Mapping):
        return "TAKER_BOOK_ABSENT"
    ask, shares = _dec(book.get("ask")), _dec(book.get("ask_shares"))
    try:
        age = float(book.get("age_s"))
    except (TypeError, ValueError):
        age = None
    if ask is None or not (ZERO < ask < D("1")):
        return "TAKER_ASK_UNREADABLE"
    if age is None or age < 0 or age > TAKER_BOOK_MAX_AGE_S:
        return "TAKER_BOOK_STALE"
    if shares is None or shares <= 0 or qty > shares * depth_haircut:
        return "TAKER_DEPTH_SHORT"
    worst = max(ask + (CENT * taker_slippage_ticks()), own)
    if worst >= D("1"):
        return "TAKER_PRICE_OFF_GRID"
    cap = min(_dec(max_usd) or ZERO, RECOVERY_TAKER_MAX_USD_CEILING)
    if cap <= 0:
        return "RECOVERY_NOTIONAL_UNSET"
    if worst * qty > cap:
        return "RECOVERY_NOTIONAL_CAP"
    try:
        q = {s_: _dec((inv.get(s_) or {}).get("qty")) for s_ in C.SIDES}
        c = {s_: _dec((inv.get(s_) or {}).get("cost")) for s_ in C.SIDES}
    except AttributeError:
        return "INVENTORY_UNREADABLE"
    if None in q.values() or None in c.values():
        return "INVENTORY_UNREADABLE"
    other = C.DOWN if side == C.UP else C.UP
    work = _dec(working_same_side_qty)
    if work is None or work < 0:
        return "RESTING_UNREADABLE"
    if qty > q[other] - q[side] - work:
        return "RECOVERY_EXCEEDS_DEFICIT"
    k = worst + (_dec(fee_coef) or ZERO) * worst * (D("1") - worst)
    tot = c[C.UP] + c[C.DOWN]
    before = min(q[C.UP] - tot, q[C.DOWN] - tot)
    q2 = dict(q)
    q2[side] += qty
    after = min(q2[C.UP] - tot - k * qty, q2[C.DOWN] - tot - k * qty)
    if not after > before:
        return "RECOVERY_DOES_NOT_IMPROVE_WORST"
    return None


def straddle_payoff_sizing() -> bool:
    """`Params.straddle_payoff_sizing`: on only for "1"/"ON"/"TRUE"."""
    return (os.environ.get(STRADDLE_PAYOFF_SIZING_ENV) or "").strip().upper() \
        in ("1", "ON", "TRUE")


def straddle_stop_adding_below_cost(default: bool = False) -> bool:
    """`Params.straddle_stop_adding_below_cost`: on only for "1"/"ON"."""
    raw = (os.environ.get(STRADDLE_STOP_ADD_BELOW_COST_ENV) or "").strip()
    if not raw:
        return default
    return raw.upper() in ("1", "ON", "TRUE")


def straddle_stop_adding_heavy_underdog(default: bool = False) -> bool:
    """See `Params.straddle_stop_adding_heavy_underdog`. Only the exact
    token enables it; anything else keeps the default."""
    raw = os.environ.get(STRADDLE_HEAVY_UNDERDOG_ENV)
    if raw is None or not raw.strip():
        return default
    return raw.strip() == HEAVY_UNDERDOG_TOKEN


def straddle_heavy_underdog_margin(default: Decimal = ZERO) -> Decimal:
    """How far below the other side's bid counts as the underdog. Accepted
    only inside [0, 0.50); anything else keeps the default."""
    raw = _dec(os.environ.get(STRADDLE_HEAVY_UNDERDOG_MARGIN_ENV))
    if raw is None or not (ZERO <= raw < D("0.50")):
        return default
    return raw


#: WHICH EXPECTED-VALUE BASIS THE ENTRY GATE USES. Only the exact token
#: selects the whole-position basis; anything else keeps the pair basis.
STRADDLE_EV_BASIS_ENV = "L5_BTC5M_STRADDLE_EV_BASIS"
STRADDLE_FILL_EDGE_ENV = "L5_BTC5M_STRADDLE_FILL_EDGE"


def straddle_ev_basis(default: str = "") -> str:
    """See `Params.straddle_ev_basis`."""
    raw = os.environ.get(STRADDLE_EV_BASIS_ENV)
    if raw is None or not raw.strip():
        return default
    return "POSITION" if raw.strip() == "POSITION" else default


def straddle_fill_edge_per_share(default: Optional[Decimal] = None
                                 ) -> Optional[Decimal]:
    """The measured value of a filled share minus its price. Unset or
    unreadable is None -- unmeasured -- and the position basis then refuses
    every leg. Accepted only inside (-0.50, 0.50)."""
    raw = _dec(os.environ.get(STRADDLE_FILL_EDGE_ENV))
    if raw is None or not (D("-0.50") < raw < D("0.50")):
        return default
    return raw


STRADDLE_MAX_COMPLETED_PAIR_COST_ENV = \
    "L5_BTC5M_STRADDLE_MAX_COMPLETED_PAIR_COST"


def straddle_max_completed_pair_cost(default: Decimal = ZERO) -> Decimal:
    """The most a pair may cost when a leg completes held inventory. See
    `Params.straddle_max_completed_pair_cost`. Accepted only inside
    (0.50, 1.00]: above 1.00 would be permission to lock a loss, which this
    switch does not grant. Anything else keeps the default."""
    raw = _dec(os.environ.get(STRADDLE_MAX_COMPLETED_PAIR_COST_ENV))
    if raw is None or not (D("0.50") < raw <= D("1.00")):
        return default
    return raw


STRADDLE_PAYOFF_GATE_ENV = "L5_BTC5M_STRADDLE_PAYOFF_GATE"
STRADDLE_PAYOFF_AS_ENV = "L5_BTC5M_STRADDLE_PAYOFF_AS"
TAKER_FEE_COEF_FLOOR_ENV = "L5_BTC5M_TAKER_FEE_COEF_FLOOR"


STRADDLE_BELOW_TICKS_ENV = "L5_BTC5M_STRADDLE_BELOW_TICKS"


def straddle_below_ticks(default: int = 0) -> int:
    """`Params.straddle_below_ticks`, accepted only as an integer 0..3."""
    raw = (os.environ.get(STRADDLE_BELOW_TICKS_ENV) or "").strip()
    if raw in ("0", "1", "2", "3"):
        return int(raw)
    return default


def straddle_payoff_gate() -> bool:
    """`Params.straddle_payoff_gate`: on only for an explicit "1"/"ON"."""
    return (os.environ.get(STRADDLE_PAYOFF_GATE_ENV) or "").strip().upper() \
        in ("1", "ON", "TRUE")


def straddle_payoff_as(default: Decimal = D("0.05")) -> Decimal:
    """The payoff gate's adverse-selection allowance per share. Accepted
    only in [0.05, 0.50]: it may be made MORE conservative than the
    replay's pre-registered 0.05, never less. Anything else keeps it."""
    raw = _dec(os.environ.get(STRADDLE_PAYOFF_AS_ENV))
    if raw is None or not (D("0.05") <= raw <= D("0.50")):
        return default
    return raw


def taker_fee_coef_floor() -> Optional[Decimal]:
    """A taker fee coefficient the completion economics must ALSO clear,
    or None. Accepted only in [0.095, 0.25]: it can raise the fee the
    gates believe (the live market objects quoted feeCoefficient 0.11 on
    2026-12-03 against the schedule's Tier-1 0.095), never lower it."""
    raw = _dec(os.environ.get(TAKER_FEE_COEF_FLOOR_ENV))
    if raw is None or not (D("0.095") <= raw <= D("0.25")):
        return None
    return raw


#: TAKER FEE BOOKING FLOOR (2026-12-15, window 1910z; default OFF, exact
#: "ON"). The venue's order row (`commissionNotionalTotalCollected`) and its
#: activity feed (the cash) are two readings of one fee. OFF: a stated
#: commission is booked as stated, exactly as before. ON: a filled CROSSING
#: order (post_only False) is never booked with a fee BELOW the documented
#: formula (coefficient floor 0.11, rounded UP to the cent) -- a stated zero
#: on a crossing fill cannot make this ledger more optimistic than the
#: venue's cash. It only ever raises a booked cost; it changes no limit.
TAKER_FEE_BOOKING_FLOOR_ENV = "L5_BTC5M_TAKER_FEE_BOOKING_FLOOR"


def taker_fee_booking_floor_on(env: Optional[Mapping[str, str]] = None
                               ) -> bool:
    e = os.environ if env is None else env
    return str(e.get(TAKER_FEE_BOOKING_FLOOR_ENV, "") or "") == "ON"


def booked_order_fee(r: Mapping[str, Any], q: Decimal,
                     coef: Decimal) -> Decimal:
    """The fee one filled order row is booked with (`q` = its filled
    quantity): the venue's stated commission when it is readable and not
    negative; otherwise, for a crossing order, the formula fee at its limit
    rounded UP to the cent, and zero for a post-only order. With
    TAKER_FEE_BOOKING_FLOOR_ENV on, a crossing order's stated commission
    below that formula fee is booked at the formula fee."""
    est = ZERO
    if r.get("post_only") is False:
        px = _dec(r.get("price")) or ZERO
        est = (coef * q * px * (D("1") - px)).quantize(
            CENT, rounding="ROUND_CEILING")
    f = _dec(r.get("venue_fees"))
    if f is None or f < 0:
        return est
    if est > f and taker_fee_booking_floor_on():
        return est
    return f


def _pending_risk_fee(r: Mapping[str, Any], q: Decimal, coef: Decimal) -> Decimal:
    """Keep the original crossing fee reserve on filled quantity until settlement.

    A venue may revise an initially reported zero. Do not count that saving
    toward another order or release it as cash. Leave venue reporting and
    settled commission reconciliation on the original booked_order_fee path.
    """
    booked = booked_order_fee(r, q, coef)
    if (r.get("post_only") is False and r.get("reason") == TAKER_OPEN_COMPLETE_REASON
            and first_check_active()):
        if _dec(r.get("price")) is None:
            raise ValueError("FIRST_CHECK_UNREADABLE_FEE_BASIS")
        return max(booked, booked_order_fee(
            dict(r, venue_fees=None), q, max(coef, D(".11"))))
    return booked


#: A COMMISSION THE VENUE STATES AFTER THE SETTLEMENT WAS RECORDED
#: (2026-12-25). The settlement record is written once and never rewritten,
#: and the orders of a settled market are all terminal, so nothing read
#: their rows again: a commission the venue corrected afterwards -- or
#: stated for the first time, where the record was written on the formula
#: estimate -- never reached this ledger. A record with the fee inside its
#: cost then stayed a cent away from what the account actually booked and
#: the lane-versus-account comparison refused every later window.
#:
#: `Btc5mExecutor.reconcile_settled_fees` reads OUR order back by its exact
#: venue id and, when that row states a different commission, appends ONE
#: entry to this ledger section ({market: [entry, ...]}, append-only). The
#: section is absent until the first entry, so a ledger without one is
#: byte-identical to before.
#:
#: A HIGHER commission is ALSO written onto the order row as an order read
#: writes it (`venue_fees`, the change kept in `venue_fees_corrections`),
#: so a reader that does not know this section still counts it; a LOWER one
#: is written in the entry only and the row is never lowered, so that
#: reader stays on the stricter recorded figure. An adjusted order is read
#: at its entry's commission INSTEAD of its row's: one fee, once.
#:
#: WHAT COUNTS AS EVIDENCE (`settled_fee_evidence`): a readable row that
#: echoes this order's own venue id AND this market's slug, contradicts
#: nothing the ledger holds about the order (quantity, side, limit), and
#: states a commission explicitly. A LOWER commission is taken only when in
#: addition the order reads terminal with exactly the filled quantity the
#: ledger booked, a second read of the same id says the same, and -- for a
#: record with the fee inside its cost -- the fees the rows book still add
#: up to the fee inside that record. Anything missing or conflicting leaves
#: the recorded figure standing and names why. A HIGHER commission needs
#: the identity and a stated fill that is not below the booked one and not
#: above the order's quantity; one read, as it only ever adds loss.
FEE_ADJUSTMENTS = "fee_adjustments"
FEE_EVIDENCE_SOURCE = "VENUE_ORDER_ROW_BY_EXACT_ID"
FEE_ADJUSTED_UP, FEE_ADJUSTED_DOWN = "UP", "DOWN"
#: the formula estimate replaced by a stated commission of the same amount
FEE_CONFIRMED = "CONFIRMED"
FEE_UNCHANGED = "UNCHANGED"
#: a higher commission written on the order row with NO entry: the fee the
#: order was recorded with could not be established
FEE_RAISED_ON_ROW = "RAISED_ON_ROW_ONLY"
_ORDER_ID_KEYS = ("id", "orderId", "order_id")
_ORDER_MARKET_KEYS = ("marketSlug", "market_slug", "market", "slug")
FEE_FIELD = "commissionNotionalTotalCollected"
#: order reads one `reconcile_settled_fees` call may make (a lower
#: commission takes two). A bound on new venue traffic, not a risk limit.
SETTLED_FEE_READS_MAX = 16


def settled_fee_evidence(got: Any, row: Mapping[str, Any]) -> tuple:
    """(evidence, None) when the venue order row `got` is about exactly the
    ledger row `row` and states a commission; (None, reason) otherwise.
    Pure. The evidence: {"fee", "cum", "state", "terminal"}."""
    if not isinstance(got, Mapping):
        return None, "ORDER_ROW_UNREADABLE"
    if not any(k in got for k in _ORDER_ID_KEYS):
        return None, "ORDER_ID_NOT_STATED"
    if not any(k in got for k in _ORDER_MARKET_KEYS):
        return None, "ORDER_MARKET_NOT_STATED"
    try:
        fault = _retry_order_fault(got, row)
    except Exception:                                          # noqa: BLE001
        fault = "UNREADABLE"
    if fault:
        return None, ("ORDER_ROW_UNREADABLE" if fault == "UNREADABLE"
                      else fault)
    if got.get(FEE_FIELD) is None:
        return None, "COMMISSION_NOT_STATED"
    fee = _dec(got.get(FEE_FIELD))
    if fee is None or fee < 0:
        return None, "COMMISSION_UNREADABLE"
    cum = _dec(got.get("cumQuantity"))
    if cum is None or cum < 0:
        return None, "FILL_NOT_STATED"
    if cum > (_dec(row.get("qty")) or ZERO):
        return None, "FILL_ABOVE_ORDER_QUANTITY"
    word = str(got.get("state") or "").upper()
    ended = "PENDING" not in word and (
        any(w in word for w in ("CANCEL", "EXPIRED", "REJECTED"))
        or ("FILLED" in word and "PARTIAL" not in word))
    if got.get("leavesQuantity") is not None:
        ended = ended and _dec(got.get("leavesQuantity")) == ZERO
    return {"fee": fee, "cum": cum, "state": word, "terminal": ended}, None


def history_recorded(row: Mapping[str, Any]) -> Optional[Decimal]:
    """The RECORDED figure of one settled-history row, as every comparison
    with another book reads it: `pnl_at_actual_fees` when the row carries
    one (a record with the fee inside its cost and a standing fee
    adjustment: the record restated to the venue's own commission), else
    `pnl` exactly as recorded. None when it cannot be read."""
    got = row.get("pnl_at_actual_fees")
    return got if isinstance(got, Decimal) else _dec(row.get("pnl"))


STRADDLE_ENTRY_BID_BAND_ENV = "L5_BTC5M_STRADDLE_ENTRY_BID_BAND"
#: what an unreadable band becomes: one no price can satisfy
ENTRY_BAND_REFUSE_ALL = (D("1"), D("0"))


def straddle_entry_bid_band(default: tuple = (ZERO, ZERO)) -> tuple:
    """(min, max) of the quote price a side may be bid at, from "0.55:0.85".
    See `Params.straddle_entry_bid_min`. Unset or empty keeps the default
    (no band). SET BUT UNREADABLE REFUSES EVERY LEG: a restriction that
    silently disappears on a typo is worse than no restriction."""
    raw = os.environ.get(STRADDLE_ENTRY_BID_BAND_ENV)
    if raw is None or not raw.strip():
        return default
    parts = raw.strip().split(":")
    lo = _dec(parts[0]) if len(parts) == 2 else None
    hi = _dec(parts[1]) if len(parts) == 2 else None
    if lo is None or hi is None or not (ZERO < lo <= hi < D("1")):
        return ENTRY_BAND_REFUSE_ALL
    return (lo, hi)


def straddle_reprice_ticks(default: int = 0) -> int:
    """Ticks per clip of imbalance. Unreadable keeps 0 (disabled)."""
    raw = os.environ.get(STRADDLE_REPRICE_TICKS_ENV)
    if raw is None:
        return default
    try:
        v = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if v < 0:
        return default
    return min(v, STRADDLE_REPRICE_TICKS_CEILING)


def straddle_max_window_loss_usd(default: Decimal = D("0")) -> Decimal:
    """Worst-case settlement loss one window may reach. Unreadable or not
    positive keeps the default (0, disabled); over-asking is clamped.
    An S1 size-arm window (L5_BTC5M_SIZE_S1_LIMITS) uses its own value."""
    from src import l5_btc5m_winwin_seed as _WWS
    _ov = _WWS.size_limit_override("window_loss_usd")
    if _ov is not None:
        return _ov
    raw = _dec(os.environ.get(STRADDLE_MAX_WINDOW_LOSS_USD_ENV))
    if raw is None or not raw.is_finite() or raw <= 0:
        return default
    return min(raw, _STAGE().ceiling("window_loss_usd", STRADDLE_MAX_WINDOW_LOSS_USD_CEILING))


def straddle_leg_max_age_s(default: float = 0.0) -> float:
    raw = os.environ.get(STRADDLE_LEG_MAX_AGE_S_ENV)
    if raw is None:
        return default
    try:
        v = float(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if not (v == v) or v <= 0 or v == float("inf"):
        return default
    return min(v, STRADDLE_LEG_MAX_AGE_S_CEILING)


def straddle_requote_ticks(default: int = 0) -> int:
    """Ticks a resting quote may trail the book before it is withdrawn.
    Unreadable keeps the default (0, disabled)."""
    raw = os.environ.get(STRADDLE_REQUOTE_TICKS_ENV)
    if raw is None:
        return default
    try:
        v = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if v < 0:
        return default
    return min(v, STRADDLE_REQUOTE_TICKS_CEILING)


def completion_pair_cost(default: Decimal = D("0")) -> Decimal:
    """STRADDLE only: what a COMPLETED pair may cost, in total.

    Zero -- the default, and what an absent or unreadable variable gives --
    disables completion entirely and leaves the mode byte-for-byte as it
    was. A value at or below 0.50 is refused rather than clamped up,
    because the cheap rung already rests there and asking for a completion
    below it is a contradiction rather than an aggressive setting.

    Anything above `COMPLETION_PAIR_COST_MAX` is CLAMPED DOWN to it, not
    refused: the owner's intent to complete is honoured, the locked
    near-$1 behaviour is not.
    """
    raw = _dec(os.environ.get(COMPLETION_PAIR_COST_ENV))
    if raw is None or raw <= D("0.50"):
        return default
    return min(raw, COMPLETION_PAIR_COST_MAX)


#: Per-entry clip ceilings, PER MODE. The directional modes keep the
#: original $0.45 -- one clip was the whole early exposure ceiling, and
#: their worst case is the ceiling itself.
#:
#: STRADDLE gets its own, higher bound by owner decision 2026-11-12,
#: because its risk shape is different: the worst case is exactly 2 x clip
#: whatever the ladder's width, and it is bounded further by the approved
#: cap. At $2.25 that is $4.50 a window, against roughly $45 of daily loss
#: room. Raising the shared bound instead would have widened favorite
#: accumulation by 5x as a side effect, which nobody asked for.
CLIP_MAX_USD = D("0.45")
STRADDLE_CLIP_MAX_USD = D("2.25")

#: CODE CEILINGS ON THE REPETITION BOUNDS, enforced here and not left to
#: whoever sets the variable. The unmatched ceiling IS the worst-case loss
#: a window can take -- matched inventory pays $1.00 a pair and cannot
#: lose -- so it is held to one clip's worth, and the per-side cap to two.
#: Over-asking is CLAMPED DOWN, never honoured: a typo must not widen risk.
#: =====================================================================
#: OPTIONAL TAKER PAIR COMPLETION.
#:
#: NOTHING HERE IS NEW EXECUTION MACHINERY. Three gates already existed
#: and all three are kept:
#:   1. `_order_fault` refuses every non-post_only order outright
#:      (`TAKER_NEVER_SENT`) -- the adapter's hard block.
#:   2. `l5_persistent_mode.may_submit` refuses a non-post_only order
#:      unless the standing envelope grants `taker_allowed`.
#:   3. `pmus_q1_executor.taker_completion_ok` prices the ALL-IN pair
#:      including the real taker fee and requires >= 1c locked.
#: The only change is that (1) gains a narrow, completion-only exception,
#: and that the economics of (3) are re-checked here against executable
#: depth and a slippage allowance before it is taken.
#:
#: WHY COMPLETION ONLY. A taker ENTRY pays the spread to acquire
#: directional risk; a taker COMPLETION pays it to retire risk already
#: held, and only when the resulting pair is locked profitable. The
#: former is never permitted by this adapter at any setting.
TAKER_COMPLETION_ENV = "L5_BTC5M_TAKER_COMPLETION"
#: ticks of adverse move allowed for between pricing and arrival. Charged
#: AGAINST us, so a larger value is more conservative, not less.
#: HOW MUCH NOTIONAL A COMPLETION MAY SPEND, which is what makes an
#: owner's LOSS ceiling hold unconditionally. Under the economics gate a
#: completed pair cannot lose, so the loss is just the unmatched residual
#: -- but that argument ASSUMES THE GATE IS RIGHT. This cap bounds the
#: damage if it is not: with it, the worst case is the unmatched clip
#: plus this figure plus the fee, even if every contract settled
#: worthless. Zero is the default and REFUSES completion entirely.
TAKER_COMPLETION_MAX_USD_ENV = "L5_BTC5M_TAKER_COMPLETION_MAX_USD"
TAKER_COMPLETION_MAX_USD_CEILING = D("1.00")
#: the MINIMUM net settlement margin a completed pair must lock, on top
#: of fees and slippage. `pmus_q1_executor.MIN_EDGE` (1c) is the FLOOR:
#: this can only ask for MORE, never less, so a misconfiguration cannot
#: loosen the economics.
#: how much of DISPLAYED depth is believed when walking the book. The
#: pmus-live lane prices against the same 0.25: displayed size is
#: displayed, not guaranteed, and crossing is paying for certainty we
#: have not got.
TAKER_DEPTH_HAIRCUT = D("0.25")
TAKER_MIN_MARGIN_ENV = "L5_BTC5M_TAKER_MIN_MARGIN"
TAKER_MIN_MARGIN_CEILING = D("0.20")
TAKER_SLIPPAGE_TICKS_ENV = "L5_BTC5M_TAKER_SLIPPAGE_TICKS"
TAKER_SLIPPAGE_TICKS_DEFAULT = 1
TAKER_SLIPPAGE_TICKS_CEILING = 5
#: a book older than this cannot price a crossing order
TAKER_BOOK_MAX_AGE_S = 3.0
#: the reasons a completion is the ONLY thing that may cross
TAKER_COMPLETION_REASONS = ("STRADDLE_COMPLETION",)
#: THE ONE TAKER ENTRY, and only under L5_BTC5M_TAKER_OPEN=YES (default
#: OFF; see src/l5_btc5m_taker_open.py and `Btc5mExecutor._taker_open_step`).
#: With the switch off the sentence above stands unchanged: no taker entry
#: is sent at any setting. With it on, ONLY the opening pair of a flat
#: window (and its capped light-side re-attempts) may cross, priced so the
#: two limits sum to <= pair_cap and the opening can lose no more than
#: max_open_loss_usd (fees included) and the window's remaining room.
TAKER_OPEN_REASON = "TAKER_OPEN_PAIR"


def _TO() -> Any:
    from src import l5_btc5m_taker_open as _m
    return _m


#: MAKER-FIRST HYBRID "M" (L5_BTC5M_MAKER_HYBRID=YES only; default OFF; see
#: src/l5_btc5m_maker_hybrid.py). Its ONE crossing order, under its own
#: owner switch L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK=YES: a capped taker
#: purchase of an asymmetric opening's missing quantity, sent only after
#: every resting light-side order of ours is confirmed terminal.
TAKER_OPEN_COMPLETE_REASON = "TAKER_OPEN_COMPLETE"
#: THE SAME FALLBACK FOR THE WIN-WIN SEED CONTROLLER (M off), under its own
#: switch L5_BTC5M_WW_OPEN_TAKER_RECOVERY (exact "ON"; default OFF: one env
#: read, nothing else changes). No new execution machinery: it runs M's
#: `_mh_fallback_step` (cancel the resting light leg by exact id, confirm
#: terminal, one price-protected marketable LIMIT for the missing quantity,
#: remainder cancelled) for a ONE-LEGGED OPENING only -- never once the
#: window's inventory has been balanced. Two parameters have NO default and
#: must be set by the owner (unset / unreadable = INVALID = no taker):
#:   L5_BTC5M_WW_OPEN_TAKER_PAIR_CAP      0.80..1.20, cent grid: heavy ACTUAL
#:       average (incl. fees) + light limit + the leg's worst taker fee per
#:       share (coef max(venue, 0.11), rounded UP per order) <= this. A
#:       value above 1.00 is a bounded opening cost, not a profit rule.
#:   L5_BTC5M_WW_OPEN_TAKER_MAX_LOSS_USD  (0, 0.10], half-cent grid: the opening
#:       priced on actual fills may lose no more than this, and never more
#:       than the window's remaining loss / unmatched room (unchanged).
#: Optional: _WAIT_S (default 20, 0..240: seconds after the heavy side's
#: first observed fill), _MOVE_TICKS (default 3, 1..20: or the light bid
#: this many ticks above our resting light bid), _DEADLINE_S (default 120,
#: 0..240), _MAX_ORDERS (default 1, 1..2 taker orders per window).
WW_OPEN_TAKER_ENV = "L5_BTC5M_WW_OPEN_TAKER_RECOVERY"
WW_OPEN_TAKER_CAP_ENV = "L5_BTC5M_WW_OPEN_TAKER_PAIR_CAP"
WW_OPEN_TAKER_LOSS_ENV = "L5_BTC5M_WW_OPEN_TAKER_MAX_LOSS_USD"
WW_OPEN_TAKER_WAIT_ENV = "L5_BTC5M_WW_OPEN_TAKER_WAIT_S"
WW_OPEN_TAKER_MOVE_ENV = "L5_BTC5M_WW_OPEN_TAKER_MOVE_TICKS"
WW_OPEN_TAKER_DEADLINE_ENV = "L5_BTC5M_WW_OPEN_TAKER_DEADLINE_S"
WW_OPEN_TAKER_ORDERS_ENV = "L5_BTC5M_WW_OPEN_TAKER_MAX_ORDERS"
#: FEE ROUNDING of the opening recovery's cost check (exact "VENUE"; default
#: unset: the formula fee rounded UP to the cent, unchanged). VENUE: the
#: venue's documented rule, nearest cent half-to-even, which every taker fill
#: on record matches or undercuts (6 of 7 equal, 1 charged $0.00). It changes
#: only the fee the recovery's pair cap / loss allowance are judged with;
#: booking uses the venue-charged fee unless its conservative floor is ON.
#: That floor also applies to pricing and prior recovery charges.
WW_OPEN_TAKER_FEE_ROUNDING_ENV = "L5_BTC5M_WW_OPEN_TAKER_FEE_ROUNDING"
#: COMBINED PRE-PAIR ACCUMULATION + OPENING RECOVERY (exact "ON"; default OFF:
#: one env read, and the two features stay mutually exclusive exactly as
#: before). Needs BOTH standalone switches ON as well. With it:
#:   * pre-pair adds are proposed only while the recovery is idle this step
#:     (WAITING_MAKER / NO_CROSS:*), nothing of ours is being withdrawn or
#:     uncertain, and no recovery order has ever been sent in the window;
#:   * the recovery withdraws EVERY resting order of ours in the market (the
#:     heavy-side pre-pair bid too) by exact id and crosses only when all are
#:     confirmed terminal, on the gap re-read from the ledger after those
#:     reads; `_place` refuses the crossing while any order is still open.
#: It grants no taker permission and changes no cap, allowance or limit.
WW_COMBINED_ENV = "L5_BTC5M_WW_COMBINED_ACCUM_RECOVERY"
WW_COMBINED_IDLE = ("WAITING_MAKER",)


def ww_combined_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return ((env.get(WW_COMBINED_ENV) or "") == "ON"
            and (env.get(WW_OPEN_TAKER_ENV) or "") == "ON"
            and (env.get("L5_BTC5M_WW_PREPAIR_ACCUM") or "") == "ON")


WW_OPEN_TAKER_CAP_MAX = D("1.20")
WW_OPEN_TAKER_LOSS_MAX = D("0.10")


def _opening_attempts(rows: List[Any], cfg: Mapping[str, Any]) -> int:
    """Count persisted seed recovery orders even if a restart lost the tag."""
    recoveries = [r for _, r in rows if r.get("reason") == TAKER_OPEN_COMPLETE_REASON]
    # Each opening recovery is one leg. A crash after the durable order
    # write, including a venue ACK, may precede the mh_fallback tag. Never
    # let an optional pricing switch decide whether that attempt counted.
    used = len(recoveries)
    for row in recoveries:
        tag = row.get("mh_fallback")
        if tag is None:
            continue
        n = tag.get("attempt") if isinstance(tag, Mapping) else None
        if type(n) is not int or n < 1:
            return max(used, 1 + int(cfg["fallback_retries"]))
        used = max(used, n)
    return used


def ww_open_taker_cfg(env: Optional[Mapping[str, str]] = None) -> Any:
    """None unless the switch is exactly ON and M is off (M has its own
    fallback switch); "INVALID" when a parameter is missing or unreadable;
    else M's default params with the opening-recovery terms filled in."""
    env = os.environ if env is None else env
    if (env.get(WW_OPEN_TAKER_ENV) or "") != "ON":
        return None
    from src import l5_btc5m_maker_hybrid as MH
    if MH.on(env):
        return None
    cap = _dec((env.get(WW_OPEN_TAKER_CAP_ENV) or "").strip())
    loss = _dec((env.get(WW_OPEN_TAKER_LOSS_ENV) or "").strip())
    if (cap is None or cap % CENT
            or not D("0.80") <= cap <= WW_OPEN_TAKER_CAP_MAX):
        return MH.INVALID
    #: STAGE LIMITS (default unset: WW_OPEN_TAKER_LOSS_MAX exactly): the dollar allowance ceiling is the
    #: `taker_allowance_usd` the configured stage states in the campaign document. It is still a DOLLAR
    #: cap and still binds; the per-contract figure is an additional bound (l5_btc5m_taker_open).
    if (loss is None or loss % D("0.005")       # half-cent grid (0.075)
            or not ZERO < loss <= _STAGE().ceiling("taker_allowance_usd", WW_OPEN_TAKER_LOSS_MAX,
                                                    env=env)):
        return MH.INVALID
    ints = {}
    for key, name, dflt, lo, hi in (
            ("fb_wait_s", WW_OPEN_TAKER_WAIT_ENV, 20, 0, 240),
            ("fb_move_ticks", WW_OPEN_TAKER_MOVE_ENV, 3, 1, 20),
            ("fallback_deadline_s", WW_OPEN_TAKER_DEADLINE_ENV, 120, 0, 240),
            ("orders", WW_OPEN_TAKER_ORDERS_ENV, 1, 1, 2)):
        raw = (env.get(name) or "").strip()
        if not raw:
            ints[key] = dflt
        elif raw.isascii() and raw.isdigit() and lo <= int(raw) <= hi:
            ints[key] = int(raw)
        else:
            return MH.INVALID
    out = dict(MH.DEFAULTS)
    out.update(open_states=True, seed_open_recovery=True,
               open_recovery_pair_cap=cap, open_recovery_max_loss_usd=loss,
               fallback_max_loss_usd=loss, fb_wait_s=ints["fb_wait_s"],
               fb_move_ticks=ints["fb_move_ticks"],
               fallback_deadline_s=ints["fallback_deadline_s"],
               fallback_retries=ints["orders"] - 1)
    return out


#: TWO RESEARCH SWITCHES OF THAT SEED RECOVERY (both default OFF: absent or any
#: other value is exactly the behaviour above; both listed in OPEN_EXPERIMENTS,
#: so no live configuration can arm with either). Neither grants a taker
#: permission nor changes a cap, allowance, wait, deadline or cutoff. Both need
#: the size-scaled gross/loss split (its book re-read) and zero slippage ticks.
#:   L5_BTC5M_WW_OPEN_TAKER_FRESH_QUOTE  exact "ON". A recovery order is never
#:       priced on the snapshot its step began with: with nothing to withdraw
#:       (the light bid's cancel was confirmed by a LATER step, or none rested)
#:       the book is re-read exactly as after a same-step withdrawal, and the
#:       residual, trigger, pricing, every cap, the risk and the reservation
#:       are judged again on it. The quote clock restarts at that re-read.
#:   L5_BTC5M_WW_OPEN_TAKER_ZERO_FILL_RETRY  exact "2" or "3": the TOTAL taker
#:       orders the opening recovery may send in a window, in place of
#:       ..._MAX_ORDERS (which is not raised and, while this is on, no longer
#:       grants a second order by itself). Every order after the first needs
#:       `_zero_fill_retry_why` to pass in that step, before anything is
#:       priced, and is then priced as FRESH_QUOTE. Any fill, however small,
#:       or any open, uncertain, unacknowledged or unconfirmed attempt ends
#:       the takers for the window: RETRIES_EXHAUSTED.
WW_OPEN_TAKER_FRESH_ENV = "L5_BTC5M_WW_OPEN_TAKER_FRESH_QUOTE"
WW_OPEN_TAKER_RETRY_ENV = "L5_BTC5M_WW_OPEN_TAKER_ZERO_FILL_RETRY"


def ww_open_taker_retry_total(env: Optional[Mapping[str, str]] = None) -> int:
    raw = (os.environ if env is None else env).get(WW_OPEN_TAKER_RETRY_ENV)
    return int(raw) if raw in ("2", "3") else 0


def zero_fill_retry_fault(fb: List[Any], total: int) -> Optional[str]:
    """Why the durable record alone forbids a further recovery taker, or
    None. `fb`: the market's TAKER_OPEN_COMPLETE rows. Unreadable = refused."""
    if total not in (2, 3) or not 1 <= len(fb) < total:
        return "ATTEMPT_BOUND"
    seen = []
    ids = set()
    for _c, r in fb:
        if not isinstance(r, Mapping):
            return "ATTEMPT_RECORD_INCOHERENT"
        tag = r.get("mh_fallback")
        #: `limit` is stamped only after the venue acknowledged the order
        if (not isinstance(tag, Mapping) or type(tag.get("attempt")) is not int
                or tag.get("limit") is None):
            return "ATTEMPT_NOT_ACKNOWLEDGED"
        seen.append(tag["attempt"])
        vid = r.get("venue_order_id")
        if (r.get("state") != CANCELLED or not isinstance(vid, str)
                or not vid or vid != vid.strip()
                or r.get("presend_abort") is not None
                or r.get("uncertain_reason") is not None
                or r.get("venue_state") != "ORDER_STATE_CANCELED"):
            return "ATTEMPT_NOT_CONFIRMED_CANCELLED"
        if _dec(r.get("filled_qty")) != ZERO or _dec(r.get("filled_cost")) != ZERO:
            return "ATTEMPT_FILLED"
        if r.get("zero_fill_retry_refused") is not None:
            return "ATTEMPT_CONFIRM_FAILED"
        if vid in ids:
            return "ATTEMPT_RECORD_INCOHERENT"
        ids.add(vid)
    if sorted(seen) != list(range(1, len(fb) + 1)):
        return "ATTEMPT_RECORD_INCOHERENT"
    return None


def _retry_order_fault(got: Any, row: Mapping[str, Any]) -> Optional[str]:
    """Check identity before trusting any cumulative quantity, including on re-poll."""
    if not isinstance(got, Mapping):
        return "UNREADABLE"
    ids = [got[k] for k in ("id", "orderId", "order_id") if k in got]
    if not ids or any(v != row["venue_order_id"] for v in ids):
        return "ORDER_ID_MISMATCH"
    if not row.get("market") or any(
            got[k] != row["market"] for k in ("marketSlug", "market_slug", "market", "slug")
            if k in got):
        return "ORDER_MARKET_MISMATCH"
    qty = _dec(row.get("qty"))
    if qty is None or qty <= ZERO or any(
            _dec(got[k]) != qty for k in ("quantity", "qty") if k in got):
        return "ORDER_QUANTITY_MISMATCH"
    side = row.get("side")
    # Venue side and limit are YES-denominated on both legs.
    if side not in (C.UP, C.DOWN):
        return "ORDER_SIDE_MISMATCH"
    echo = {"action": "ORDER_ACTION_BUY",
            "intent": "ORDER_INTENT_BUY_LONG" if side == C.UP else "ORDER_INTENT_BUY_SHORT",
            "outcomeSide": "OUTCOME_SIDE_YES" if side == C.UP else "OUTCOME_SIDE_NO",
            "side": "ORDER_SIDE_BUY" if side == C.UP else "ORDER_SIDE_SELL"}
    if any(got[k] != expected for k, expected in echo.items() if k in got):
        return "ORDER_SIDE_MISMATCH"
    if "price" in got:
        own = venue_own_avg_price(side, got["price"])
        if own is None or own != _dec(row.get("price")):
            return "ORDER_LIMIT_MISMATCH"
    if _dec(got.get("cumQuantity")) == ZERO and any(
            _dec(got[k]) != ZERO for k in ("avgPx", "commissionNotionalTotalCollected")
            if k in got):
        return "ZERO_FILL_CONTRADICTION"
    return None


def _retry_read_fault(got: Any, row: Mapping[str, Any]) -> Optional[str]:
    """Only a coherent response about this exact order can support a retry."""
    why = _retry_order_fault(got, row)
    if why:
        return why
    if got.get("state") != "ORDER_STATE_CANCELED":
        return "NOT_CANCELLED"
    if _dec(got.get("cumQuantity")) != ZERO:
        return "FILL_NOT_ZERO"
    if _dec(got.get("leavesQuantity")) != ZERO:
        return "LEAVES_NOT_ZERO"
    return None


#: M's SUBSEQUENT-CYCLE TAKER FALLBACK, under its own owner switch
#: L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK=YES (default OFF): a capped limit
#: purchase of the light side for at most the heavy side's unmatched
#: quantity after the opening phase -- exposure-reducing only.
MH_CYCLE_TAKER_REASON = "TAKER_CYCLE_COMPLETE"


def _MH() -> Any:
    from src import l5_btc5m_maker_hybrid as _m
    return _m


def _STAGE() -> Any:
    from src import l5_btc5m_stage_limits as _m
    return _m


def size_scaled_stage() -> bool:
    """True only while the SIZE-SCALED stage is in force
    (l5_btc5m_stage_limits.scaled_stage); False (today) otherwise or on error."""
    try:
        return _STAGE().scaled_stage() is not None
    except Exception:                                          # noqa: BLE001
        return False


def _CPM() -> Any:
    #: COMPLETION PRIORITY / EXTEND PROFIT GUARD / RESERVATION PRE-CHECK
    #: (src/l5_btc5m_completion_priority.py; every switch default OFF)
    from src import l5_btc5m_completion_priority as _m
    return _m


def _FL() -> Any:
    #: FINISHED-WINDOW WORST CASE (src/l5_btc5m_finished_loss.py; default OFF)
    from src import l5_btc5m_finished_loss as _m
    return _m


def _PK() -> Any:
    #: PROFIT KEEP (src/l5_btc5m_profit_keep.py; default OFF)
    from src import l5_btc5m_profit_keep as _m
    return _m


def _CYG() -> Any:
    #: LATE-CYCLE PROFIT GUARD (src/l5_btc5m_cycle_profit_guard.py;
    #: L5_BTC5M_CYCLE_PROFIT_GUARD, default OFF)
    from src import l5_btc5m_cycle_profit_guard as _m
    return _m


def _WWI() -> Any:
    #: WIN-WIN INVENTORY PLANNER (src/l5_btc5m_ww_inventory.py;
    #: L5_BTC5M_WW_INVENTORY, default OFF)
    from src import l5_btc5m_ww_inventory as _m
    return _m


def taker_completion_allowed(default: bool = False) -> bool:
    """Whether a COMPLETION may cross the spread. Explicit YES only, and
    this is still only one of three gates."""
    raw = os.environ.get(TAKER_COMPLETION_ENV)
    if raw is None:
        return default
    return raw.strip().upper() == "YES"


#: the behaviour-probe campaign's completion grant, spelled as
#: `l5_behaviour_probe.COMPLETION_PAYOFF_AWARE` (a test pins the equality;
#: this module may not import the probe).
PROBE_COMPLETION_GRANT = "PAYOFF_AWARE_BOUNDED"


def completion_taker_granted(probe: Any, now: Any) -> bool:
    """Do ALL THREE owner switches grant a completion-only cross this step?

    The probe verdict must be ok AND carry completion PAYOFF_AWARE_BOUNDED,
    the standing envelope must be in force with taker_allowed true, and
    L5_BTC5M_TAKER_COMPLETION must be YES. Anything unreadable is False.
    The grant admits STRADDLE_COMPLETION crossings only (see the
    controller's `_crossing_admitted`); `completion_taker_fault` and
    `may_submit` still re-check every order at submit time.
    """
    try:
        if not (isinstance(probe, Mapping) and probe.get("ok") is True
                and probe.get("completion") == PROBE_COMPLETION_GRANT):
            return False
        if not taker_completion_allowed():
            return False
        env = PMODE.envelope(now=now)
        return bool(env.get("ok")
                    and (env.get("scope") or {}).get("taker_allowed") is True)
    except Exception:                                      # noqa: BLE001
        return False


def taker_min_margin() -> Decimal:
    """Required locked margin per pair. Never below q1's 1c floor."""
    from src import pmus_q1_executor as _q1
    floor = _q1.MIN_EDGE
    raw = _dec(os.environ.get(TAKER_MIN_MARGIN_ENV))
    if raw is None or raw < floor:
        return floor
    return min(raw, TAKER_MIN_MARGIN_CEILING)


def taker_completion_max_usd(default: Decimal = D("0")) -> Decimal:
    """Notional one completion may spend. Unreadable or non-positive keeps
    the default of 0, which refuses completion rather than guessing a
    bound; over-asking is CLAMPED DOWN to the code ceiling."""
    raw = _dec(os.environ.get(TAKER_COMPLETION_MAX_USD_ENV))
    if raw is None or raw <= ZERO:
        return default
    return min(raw, TAKER_COMPLETION_MAX_USD_CEILING)


def taker_slippage_ticks(default: int = TAKER_SLIPPAGE_TICKS_DEFAULT) -> int:
    raw = os.environ.get(TAKER_SLIPPAGE_TICKS_ENV)
    if raw is None:
        return default
    try:
        v = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if v < 0:
        return default
    return min(v, TAKER_SLIPPAGE_TICKS_CEILING)


def completion_book(side: Any, book: Any) -> Optional[Dict[str, Any]]:
    """The offer on `side` in the step book, as `completion_taker_fault`
    reads it, or None when the step book is unreadable."""
    if not isinstance(book, Mapping):
        return None
    if side == C.UP:
        ask, shares = _dec(book.get("ask")), book.get("ask_shares")
    elif side == C.DOWN:
        bid = _dec(book.get("bid"))
        ask = None if bid is None else D("1") - bid
        shares = book.get("bid_shares")
    else:
        return None
    return {"ask": ask, "ask_shares": shares, "age_s": book.get("age_s")}


def completion_taker_fault(order: Mapping[str, Any],
                           held_qty: Decimal,
                           basis_px: Optional[Decimal],
                           resting_same_side_qty: Decimal = ZERO
                           ) -> Optional[str]:
    """Why this crossing COMPLETION may not be sent, or None.

    `held_qty` and `basis_px` come from the executor's OWN ledger, never
    from the order, because the first leg's cost is what decides whether
    the pair is profitable and a caller that supplied it could make any
    completion look good. `basis_px` is the DEAREST-LOT basis (see
    `Btc5mExecutor.dearest_basis`), not a blended average that would let
    cheap inventory subsidise dear inventory.

    `resting_same_side_qty` is our own working quantity on the COMPLETING
    side. A maker completion already resting would be retired by this
    cross as well, so counting it is what stops one deficit being
    completed twice and leaving fresh exposure on the other side.

    The order must carry the book it was priced against -- `ask`,
    `ask_shares` and `age_s` -- and all three are checked:
      * a stale book cannot price a crossing order;
      * `ask_shares` must cover the whole clip, because a partial
        completion leaves exactly the unmatched leg we were retiring;
      * the ask is charged `taker_slippage_ticks` WORSE than quoted.
    The economics then reuse `pmus_q1_executor.taker_completion_ok`,
    which includes the venue's real taker fee at this account's tier.
    """
    if str(order.get("reason")) not in TAKER_COMPLETION_REASONS:
        return "TAKER_ONLY_FOR_COMPLETION"
    if held_qty is None or held_qty <= 0:
        return "NOTHING_TO_COMPLETE"
    qty = _dec(order.get("qty"))
    if qty is None or qty <= 0:
        return "ORDER_UNREADABLE"
    #: DUPLICATE EXPOSURE. The deficit this cross may fill is what is
    #: held MINUS whatever we already have working on the completing
    #: side; ignoring our own resting completion would complete the same
    #: deficit twice.
    rest = _dec(resting_same_side_qty) or ZERO
    if rest < 0:
        return "RESTING_UNREADABLE"
    completable = held_qty - rest
    if completable <= 0:
        return "COMPLETION_ALREADY_WORKING"
    if qty > completable:
        #: completing MORE than is held (net of what is working) would
        #: open new directional risk on the other side under the name of
        #: a hedge
        return "COMPLETION_EXCEEDS_HELD"
    book = order.get("book")
    if not isinstance(book, Mapping):
        return "TAKER_BOOK_ABSENT"
    ask = _dec(book.get("ask"))
    shares = _dec(book.get("ask_shares"))
    age = book.get("age_s")
    try:
        age = float(age)
    except (TypeError, ValueError):
        age = None
    if ask is None or not (ZERO < ask < D("1")):
        return "TAKER_ASK_UNREADABLE"
    if age is None or age < 0 or age > TAKER_BOOK_MAX_AGE_S:
        return "TAKER_BOOK_STALE"
    #: EXECUTABLE DEPTH AT THE ACTUAL QUANTITY, walked over the rungs
    #: when the book gives them, rather than trusting a single
    #: top-of-book size. Reuses `l5_inventory_decision.walk_own_side`,
    #: which is the same walk the pmus-live lane prices against.
    rungs = book.get("rungs")
    if rungs:
        from src import l5_inventory_decision as _inv
        try:
            walk = _inv.walk_own_side(
                [(D(str(px_)), D(str(q_))) for px_, q_ in rungs], qty,
                haircut=TAKER_DEPTH_HAIRCUT)
        except Exception:
            return "TAKER_DEPTH_UNREADABLE"
        if not isinstance(walk, Mapping) or not walk.get("ok"):
            return "TAKER_DEPTH_SHORT"
        if not walk.get("clears_in_full"):
            return "TAKER_DEPTH_SHORT"
        vwap = _dec(walk.get("vwap"))
        if vwap is None:
            return "TAKER_DEPTH_UNREADABLE"
        if vwap > ask:
            #: walking the book costs more than the touch, so the
            #: economics are priced on what the walk actually pays
            ask = vwap
    elif shares is None or shares < qty:
        return "TAKER_DEPTH_SHORT"
    #: WHAT WE COULD ACTUALLY PAY, which is the worse of the quoted ask
    #: plus the slippage allowance and OUR OWN LIMIT. Pricing only
    #: against the book would leave a hole: a limit set above that figure
    #: can fill above it, and the economics would have been verified at a
    #: price we never paid.
    own = _dec(order.get("price"))
    if own is None or not (ZERO < own < D("1")):
        return "ORDER_UNREADABLE"
    worst = max(ask + (CENT * taker_slippage_ticks()), own)
    if worst >= D("1"):
        return "TAKER_PRICE_OFF_GRID"
    #: ECONOMICS FIRST, so an unprofitable pair is reported as one rather
    #: than as a notional breach -- the refusal reason is what an operator
    #: reads at 3am.
    if basis_px is None or basis_px <= ZERO:
        return "COST_BASIS_UNKNOWN"
    from src import pmus_q1_executor as _q1
    if not _q1.taker_completion_ok(basis_px, worst,
                                   min_edge=taker_min_margin()):
        return "TAKER_PAIR_NOT_PROFITABLE"
    #: AND AT THE FEE COEFFICIENT THE VENUE QUOTED, when one is set: the
    #: schedule's tier can understate what the market object charges.
    _coef = taker_fee_coef_floor()
    if _coef is not None:
        _fee = _coef * worst * (D("1") - worst)
        if basis_px + worst + _fee > D("1") - (taker_min_margin() or ZERO):
            return "TAKER_PAIR_NOT_PROFITABLE_AT_VENUE_FEE"
    #: THEN the notional cap, judged at the WORST price we could pay. This
    #: is not an economic test -- it is the bound that makes the owner's
    #: loss ceiling hold even if the economics above are wrong.
    cap = taker_completion_max_usd()
    if cap <= ZERO:
        return "TAKER_COMPLETION_NOTIONAL_UNSET"
    if worst * qty > cap:
        return "TAKER_COMPLETION_NOTIONAL_CAP"
    return None


STRADDLE_MAX_SIDE_USD_CEILING = STRADDLE_CLIP_MAX_USD * D("2")
STRADDLE_MAX_UNMATCHED_USD_CEILING = STRADDLE_CLIP_MAX_USD
STRADDLE_REPRICE_TICKS_CEILING = 5
#: no looser than the unmatched ceiling: a window may not be allowed to lose
#: more in total than it may hold unmatched.
STRADDLE_MAX_WINDOW_LOSS_USD_CEILING = STRADDLE_MAX_UNMATCHED_USD_CEILING


#: THE SMALLEST CLIP THAT CAN STILL BUY A VENUE LOT. The venue's verified
#: `minimumTradeQty` is 0.01 shares (live 2026-11-19), so one lot at the
#: cheapest tradeable price of 0.01 costs $0.0001. The previous floor here
#: was $0.02 with the comment "two cents buys at least one share at any
#: eligible price" -- which was true when a share was the lot, and is 200x
#: too high now that a hundredth of a share is.
CLIP_MIN_USD = D("0.0001")


def clip_usd_refusal(max_usd: Decimal = CLIP_MAX_USD) -> Optional[str]:
    """Why a CONFIGURED clip may not be used, or None.

    THE DEFECT THIS CLOSES, measured against this module. `clip_usd` fell
    back to its $0.10 DEFAULT whenever the configured value sat outside
    [0.02, max]. Its docstring justified that as "a typo must never widen
    the size this strategy trades in" -- but a value BELOW the floor is a
    request to trade SMALLER, and defaulting widened it. Measured: with
    L5_BTC5M_CLIP_USD=0.0008 the straddle sent 1.25 shares a side at 0.08,
    $0.10 a leg against $0.0008 asked -- 125 TIMES the configured size, with
    no refusal and nothing in the report saying the value had been ignored.

    A configured-but-unusable clip now REFUSES. An ABSENT variable still
    takes the default, because that is a choice not to configure rather than
    a configuration that cannot be honoured.
    """
    raw_s = os.environ.get(CLIP_USD_ENV)
    if raw_s is None or not str(raw_s).strip():
        return None
    raw = _dec(raw_s)
    if raw is None:
        return "CLIP_USD_UNREADABLE:%s" % str(raw_s)[:24]
    if raw <= ZERO:
        return "CLIP_USD_NOT_POSITIVE:%s" % raw
    if raw < CLIP_MIN_USD:
        return "CLIP_USD_BELOW_VENUE_LOT:%s<%s" % (raw, CLIP_MIN_USD)
    if raw > max_usd:
        return "CLIP_USD_ABOVE_MODE_CEILING:%s>%s" % (raw, max_usd)
    return None


def clip_usd(default: Decimal = D("0.10"),
             max_usd: Decimal = CLIP_MAX_USD) -> Decimal:
    """Dollars per entry. An ABSENT variable keeps the default.

    A configured value outside [CLIP_MIN_USD, max_usd] is NOT silently
    replaced by the default any more -- see `clip_usd_refusal`, which the
    submit path consults so such a configuration refuses instead of trading
    at a size nobody asked for. This function still returns the default for
    one so that every existing caller keeps a Decimal to compute with; the
    refusal is what stops the order.
    """
    raw = _dec(os.environ.get(CLIP_USD_ENV))
    if raw is None or not (CLIP_MIN_USD <= raw <= max_usd):
        return default
    return raw


def straddle_rungs(default: tuple = ()) -> tuple:
    """STRADDLE only: the ladder, as a comma-separated list of prices.

    EVERY rung must parse and sit inside (0, 0.50); one bad entry returns
    the default rather than silently dropping it, because a ladder that was
    not specified correctly must not half-trade. The controller applies the
    same bound again and refuses outright, so this is belt and braces.

    A LADDER IS LEVERAGE, NOT DIVERSIFICATION -- see `Params.straddle_rungs`
    for the measured economics. Sizing keeps one side's whole ladder at
    `clip_usd`, so widening it does not widen the worst case.
    """
    raw = (os.environ.get(STRADDLE_RUNGS_ENV) or "").strip()
    if not raw:
        return default
    out = []
    for part in raw.split(","):
        v = _dec(part.strip())
        if v is None or not (D("0") < v < D("0.50")):
            return default
        out.append(v)
    return tuple(sorted(set(out)))


def max_resting_entries(default: int = 4) -> int:
    """How many entry orders may rest at once. Out-of-range reads keep the
    default: a typo must not widen what the strategy may have working."""
    raw = (os.environ.get(MAX_RESTING_ENV) or "").strip()
    if not raw.isdigit():
        return default
    n = int(raw)
    return n if 1 <= n <= 8 else default


#: the executor's hard bound on simultaneously live orders OUTSIDE
#: accumulation. This is the original value and the edge-gated path must
#: keep it: that rule rests at most one entry at a time.
EDGE_GATED_LIVE_ORDERS = 2


def live_order_bound() -> int:
    """The executor's hard cap on simultaneously live orders.

    Each mode gets the bound ITS OWN PLAN NEEDS, because a bound smaller
    than the plan does not shrink the strategy -- it deforms it.

      ACCUMULATE  follows `max_resting_entries`.
      STRADDLE    needs TWO ORDERS PER RUNG, one a side. OBSERVED LIVE
                  2026-11-12 23:10Z: the mode fell through to the
                  EDGE_GATED 2, so a six-rung ladder could rest only two
                  orders, both landed on UP, and the window settled a
                  purely directional -$0.55. The single-rung straddle was
                  unaffected -- it wants exactly 2 -- which is why it had
                  worked all evening and hid this.
      EDGE_GATED  the original 2, unchanged.
    """
    mode = entry_mode()
    if mode == C.ACCUMULATE:
        return max(EDGE_GATED_LIVE_ORDERS, max_resting_entries())
    if mode == C.STRADDLE:
        rungs = len(straddle_rungs()) or 1
        return max(EDGE_GATED_LIVE_ORDERS, 2 * rungs)
    return EDGE_GATED_LIVE_ORDERS


def account_cap() -> Optional[Decimal]:
    """The shared account ceiling in dollars, or None (unset or unreadable)."""
    cap = _dec(os.environ.get(ACCOUNT_CAP_ENV))
    return cap if cap is not None and cap >= 0 else None


ACCOUNT_LANES_ENV = "L5_ACCOUNT_LANES"

#: the account-level aggregate across lanes. The same variable
#: `l5_account_canonical.AGGREGATE_ENV` names; OFF unless exactly "1".
ACCOUNT_AGGREGATE_ENV = "L5_ACCOUNT_AGGREGATE_RESERVATION"


def account_aggregate_on() -> bool:
    return str(os.environ.get(ACCOUNT_AGGREGATE_ENV, "") or "").strip() == "1"


#: STEP ACCOUNT SNAPSHOT (latency fix, default OFF). Campaign 4
#: (2026-12-13 13:00-14:35Z) measured the SECOND order of a two-order step
#: reaching the venue 1.58 s (p50; p95 1.64, n=49) after the first, against
#: 0.45 s for the first. Each `_place` re-reads open orders and positions
#: (two signed READS) through the shared read limiter (PMUS_RPS default
#: 1.5/s, burst 4), and by the second order the bucket is empty: two reads
#: at 1.5/s is 1.33 s of limiter wait plus two round trips. With this flag
#: set to exactly "1", the venue rows read by the FIRST `account_exposure`
#: of an executor step are reused by later calls in the SAME step, for at
#: most STEP_ACCOUNT_SNAPSHOT_MAX_AGE_S. Everything derived from OUR ledger
#: (own exposure, which venue rows are ours, our inventory netting) is
#: still recomputed on every call; only the two venue lists are reused. A
#: failed read is never cached, and every step starts with no snapshot.
STEP_ACCOUNT_SNAPSHOT_ENV = "L5_BTC5M_STEP_ACCOUNT_SNAPSHOT"
STEP_ACCOUNT_SNAPSHOT_MAX_AGE_S = 3.0


def step_account_snapshot_on() -> bool:
    return str(os.environ.get(STEP_ACCOUNT_SNAPSHOT_ENV, "")
               or "").strip() == "1"


#: PRE-DECISION ACCOUNT READ (submission-regression fix, 2026-12-15;
#: default OFF, exact value "ON"). Live 2026-12-15 14:00-14:20Z (e652c6f5):
#: every opening pair was withheld by the pre-send book check because the
#: book moved 3-12 ticks between the pricing decision and the pre-send read,
#: 2.5 s apart at window start (decision 14:15:04.279, pre-send refusal
#: 14:15:06.784). The same 2.50 s decision->POST gap existed on 455e6e7f
#: (0215z) and was harmless on a quiet book. The gap is the signed account
#: reads every opening leg's `_place` makes (open orders + positions, and in
#: REPORTED foreign mode the buying-power read) through the shared read
#: limiter, whose bucket the window-boundary reads have already drained.
#: With L5_BTC5M_PREDECISION_ACCOUNT_READ=ON the runner reads those venue
#: lists (and, in REPORTED mode, buying power) ONCE, immediately BEFORE it
#: reads the book it prices on, and the executor step that follows reuses
#: them for at most STEP_ACCOUNT_SNAPSHOT_MAX_AGE_S (measured from the start
#: of the read), exactly as L5_BTC5M_STEP_ACCOUNT_SNAPSHOT reuses the first
#: in-step read. Everything derived from OUR ledger is still recomputed on
#: every call; a failed or unreadable read is never cached (the step then
#: reads for itself, as before); a snapshot is consumed by one step only.
#: No check, limit, price or freshness rule changes: only WHERE the reads
#: happen (before the decision instead of between decision and send).
PREDECISION_ACCOUNT_ENV = "L5_BTC5M_PREDECISION_ACCOUNT_READ"


def predecision_account_on() -> bool:
    return str(os.environ.get(PREDECISION_ACCOUNT_ENV, "")
               or "").strip() == "ON"

#: THE MOST LANES THAT MAY SHARE ONE ACCOUNT. Not a risk limit -- a
#: typo guard. Sixteen $1 lanes already slice a $17 account past the
#: point where any of them can buy a share.
MAX_ACCOUNT_LANES = 16


def account_lanes() -> Optional[int]:
    """How many lanes share ACCOUNT_CAP_ENV, or None if unreadable.

    WHY THIS EXISTS. Under FOREIGN_REPORTED the ceiling is checked
    against `own_usd`, which is read from THIS lane's ledger. Each lane
    of the 5-minute fleet has its own ledger -- that separation is what
    stops two assets overwriting each other's orders -- so `own_usd`
    for the ETH lane does not include the BTC lane's inventory. Four
    lanes therefore each measured themselves against the WHOLE ceiling
    and could commit 4x it between them.

    UNSET IS ONE LANE, which is exactly today's behaviour for a single
    executor and keeps this a no-op for the armed BTC5m deployment.

    A VALUE THAT DOES NOT PARSE REFUSES rather than defaulting to 1,
    because 1 is the most permissive answer: a typo must not quietly
    hand this lane the entire account. `l5_5m_fleet` sets it from the
    child count so the lanes cannot disagree about it.
    """
    raw = str(os.environ.get(ACCOUNT_LANES_ENV, "")).strip()
    if not raw:
        return 1
    if not raw.isdigit():
        return None
    n = int(raw)
    return n if 1 <= n <= MAX_ACCOUNT_LANES else None


def lane_cap() -> Optional[Decimal]:
    """This lane's SHARE of the account ceiling, or None if unreadable.

    FLOORED TO THE CENT, so four lanes under a $17 ceiling get $4.25
    each and never 4 x $4.2500000001. Unreadable either half -- no cap,
    or a lane count that does not parse -- is None, and the caller
    refuses on None exactly as it does for an unreadable cap.

    ONE LANE IS THE CAP ITSELF, returned untouched. Not an optimisation:
    the ceiling is set to sub-cent values in places (a $0.0986 ceiling
    admitting exactly one 0.58 x 0.17 leg is a pinned case), and
    flooring a single lane's share would move that boundary and refuse
    an order the owner's ceiling allows. Dividing by one must not
    change the number.
    """
    cap, lanes = account_cap(), account_lanes()
    if cap is None or lanes is None:
        return None
    if lanes == 1:
        return cap
    return (cap / D(lanes)).quantize(CENT, rounding=ROUND_DOWN)


#: HOW ANOTHER LANE'S INVENTORY COUNTS AGAINST OUR ACCOUNT CEILING.
#:
#: "CHARGED" is the default and today's behaviour: every contract this
#: ledger did not create is charged at FOREIGN_USD_PER_CONTRACT ($1) and
#: counted against ACCOUNT_CAP_ENV. That was right when this was the only
#: automated lane on the account.
#:
#: WHY IT STOPPED BEING RIGHT, measured 2026-11-15T03:30Z. The owner's
#: sports lane held 45 contracts, which this priced at $48.90 against a
#: $17 ceiling, and BTC5m refused every order with ACCOUNT_EXPOSURE_CAP
#: for five consecutive windows at $0 of its own risk. Two different
#: things had been collapsed into one number:
#:   - OUR risk, which the owner's ceiling exists to bound; and
#:   - another lane's inventory, which is bounded by that lane's own
#:     limits and is not ours to lose.
#: The $1 charge is also a 12.5x overstatement at an 8c entry, the same
#: defect COST_BASIS_OVERSTATEMENT.md documents for our own legs.
#:
#: "REPORTED" separates them. The ceiling then bounds OUR exposure, and a
#: SECOND check -- the venue's own buying power -- bounds what the shared
#: account can actually fund. Foreign inventory is still read, still
#: reported in the account block, and still makes the account UNKNOWN when
#: it cannot be read; it just stops being charged to us.
#:
#: FAIL CLOSED EITHER WAY: unreadable buying power refuses, exactly as an
#: unreadable foreign book does. Unknown cash is never read as unlimited.
FOREIGN_EXPOSURE_ENV = "L5_BTC5M_FOREIGN_EXPOSURE"
FOREIGN_CHARGED, FOREIGN_REPORTED = "CHARGED", "REPORTED"


def _buying_power(transport: Any) -> Optional[Decimal]:
    """The venue's own account-scoped funds, or None if unreadable.

    Both halves come from the transport: `account()` for the answer and
    the transport class's own `buying_power` to read it. This module
    deliberately imports nothing that holds a credential or knows a venue
    schema (TestIsolationOfTheModule pins that), so it does not carry a
    second copy of the balances parser -- a transport that cannot parse
    its own answer reads as unreadable.

    ANY failure -- no cash route, a network error, no parser, a shape the
    parser does not know -- reads as unreadable, and an unreadable cash
    figure refuses the order. Unknown cash is never unlimited.
    """
    parse = getattr(type(transport), "buying_power", None)
    if parse is None:
        return None
    try:
        out = parse(transport.account())
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None
    return out if isinstance(out, Decimal) else None


def foreign_exposure_mode() -> str:
    """CHARGED unless EXACTLY "REPORTED" is set. Anything else is CHARGED."""
    raw = str(os.environ.get(FOREIGN_EXPOSURE_ENV, "")).strip().upper()
    return FOREIGN_REPORTED if raw == FOREIGN_REPORTED else FOREIGN_CHARGED


def auth_post_only_guard(order: Mapping[str, Any], book: Any
                         ) -> Tuple[Mapping[str, Any], Optional[str],
                                    Optional[Dict[str, Any]]]:
    """(order, refusal, note) after the authenticated post-only guard.

    A maker BUY at or above the authenticated offer on its side would cross
    the book the venue matches against and be rejected (observed 0320z and
    0325z on 2026-12-04). JOINING the authenticated best bid is allowed --
    it is strictly below the ask -- so a price under the limit passes
    unchanged. A price at or above it is REFUSED, never repriced: the
    controller's payoff/WIN_WIN/trajectory sizing was validated at the
    price it chose, and an order is only ever sent at that price. UP's
    limit is the auth ask; DOWN's is 1 - auth bid. Applies only to
    post-only orders on a step priced on the authenticated book. The order
    is always returned unchanged; `note` is unused and kept for the caller.
    """
    if (order.get("post_only") is not True or not isinstance(book, Mapping)
            or book.get("price_source") != "AUTH_WS"):
        return order, None, None
    from src import l5_live_safety as _SAFE
    lim = _SAFE.maker_price_limit(order.get("side"), book.get("auth_bid"),
                                  book.get("auth_ask"))
    px = _dec(order.get("price"))
    if lim is None or px is None:
        return order, "AUTH_PRICE_GUARD_UNREADABLE", None
    if px >= lim:
        return order, "AUTH_POST_ONLY_WOULD_CROSS", None
    return order, None, None


#: how a fill's cost was priced. VENUE: the venue's own average execution
#: price for the order. LIMIT: the venue gave no readable average, so the
#: limit is booked and the account ledger's attestation is the check.
FILL_PX_VENUE = "VENUE_AVG_PX"
FILL_PX_LIMIT = "LIMIT_NO_VENUE_AVG"
FILL_PX_TOLERANCE = D("0.0001")


def venue_own_avg_price(side: Any, avg_wire: Any) -> Optional[Decimal]:
    """The venue's average execution price for an order, in the outcome's
    OWN terms. The venue quotes the YES side: an UP share costs p, a DOWN
    share 1 - p. None when unreadable or outside (0, 1)."""
    p = _dec(avg_wire)
    if p is None or not (ZERO < p < D(1)):
        return None
    s = str(side or "").upper()
    if s == C.UP:
        return p
    if s == C.DOWN:
        return D(1) - p
    return None


def _booked_fill_price(r: Mapping[str, Any], limit: Decimal) -> Decimal:
    """The per-share price a ledger row's fills must be booked at. A row
    priced from the venue must carry that venue average, readable, and no
    worse than its limit; anything else raises (the ledger is unreadable)."""
    if r.get("fill_price_source") != FILL_PX_VENUE:
        return limit
    own = venue_own_avg_price(r.get("side"), r.get("venue_avg_px_wire"))
    if own is None or own > limit + FILL_PX_TOLERANCE:
        raise ValueError("venue-priced row without a usable venue price")
    return own


class PendingSettlementUnreadable(RuntimeError):
    """The pending-settlement set cannot be derived: the durable ledger
    did not load. Never treated as an empty set."""


SIMUL_OPEN_ENV = "L5_BTC5M_SIMUL_OPEN"


#: L5_BTC5M_AB_ALTERNATE=ON (default OFF): per-window A/B. Window index k =
#: (window_start - campaign T0) / 300. Even k -> arm A (existing D opening,
#: flags as configured); odd k -> arm B (PREOPEN_ARMING + SIMUL_OPEN for that
#: window only). Pricing, sizing, accumulation, limits and stops are the
#: same code in both arms; only the opening timing/concurrency differs.
#: T0 unknown -> arm A (never B by default).
AB_ENV = "L5_BTC5M_AB_ALTERNATE"
AB_STATE: Dict[str, Any] = {"arm": None}


def ab_alternate_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(AB_ENV) or "").strip() == "ON"


def ab_arm_for(window_start: Any, t0: Any, period_s: int = 300) -> str:
    """'A' or 'B'. Pure. Unknown/invalid inputs or a window before T0 -> 'A'."""
    try:
        k = int(round((window_start - t0).total_seconds())) // int(period_s)
    except Exception:                                          # noqa: BLE001
        return "A"
    return "B" if k >= 0 and k % 2 == 1 else "A"


def set_ab_arm(arm: Optional[str]) -> None:
    AB_STATE["arm"] = arm if arm in ("A", "B") else None


def current_ab_arm() -> Optional[str]:
    return AB_STATE.get("arm")


def simul_open_on(env: Optional[Mapping[str, str]] = None) -> bool:
    """L5_BTC5M_SIMUL_OPEN=ON (default OFF): send the opening two-sided
    WINWIN seed legs' POSTs concurrently (claims/reservations first).
    Also ON for an A/B arm-B window (L5_BTC5M_AB_ALTERNATE)."""
    if env is None and current_ab_arm() == "B" and ab_alternate_on():
        return True
    env = os.environ if env is None else env
    return (env.get(SIMUL_OPEN_ENV) or "").strip() == "ON"


def simul_send(sends: List[Any]) -> List[Tuple[Any, Any]]:
    """Run each `send()` (one POST each) concurrently; results in order.
    A send never raises (it returns (ack, exc))."""
    import threading
    out: List[Any] = [(None, None)] * len(sends)

    def _go(i: int, f: Any) -> None:
        try:
            out[i] = f()
        except BaseException as exc:                           # noqa: BLE001
            out[i] = (None, exc)
    th = [threading.Thread(target=_go, args=(i, f), daemon=True)
          for i, f in enumerate(sends)]
    for w_ in th:
        w_.start()
    for w_ in th:
        w_.join()
    return out


#: PRE-SEND BOOK REFRESH (exec correction #1, 2026-12-14; default OFF).
#: Live btc5m-ab-20261214-0525z 0710z: both opening legs were priced on the
#: step's book and POSTed 10.3 s later (SIMUL_OPEN does every claim,
#: reservation and ledger write first); the UP leg filled 1.2 s after the
#: send because the touch had already fallen to its price. With
#: L5_BTC5M_PRESEND_BOOK_REFRESH=ON every post-only BUY re-reads the verified
#: authenticated book immediately before its POST (the runner hands the
#: reader in as `presend_quote`). If the order would now cross, or its own-
#: side best bid is no longer the one it was priced against (so it is no
#: longer at its intended offset under the touch), the order is NOT sent:
#: its ledger row is closed CANCELLED with nothing filled and nothing sent
#: (its reservation is released by the normal ledger sync) and the next step
#: re-prices it on its own book through the unchanged pricing rules. Prices
#: are never changed here. An unreadable refresh aborts (fail closed).
PRESEND_REFRESH_ENV = "L5_BTC5M_PRESEND_BOOK_REFRESH"
PRESEND_ABORT_REASON = "PRESEND_BOOK_STALE"


def presend_refresh_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(PRESEND_REFRESH_ENV) or "").strip() == "ON"


#: OPENING PRE-SEND RE-DECIDE (2026-12-17; DEFAULT OFF, exactly "ON" of
#: L5_BTC5M_OPEN_PRESEND_REDECIDE enables it; meaningful only with
#: L5_BTC5M_PRESEND_BOOK_REFRESH=ON and a deferred opening set).
#:
#: WHY. Live btc5m-p5x6-20261217-1500z 15:00Z: nine consecutive flat
#: OPEN_2S sets were aborted PRESEND_BOOK_STALE. Each abort waited for the
#: next step / stale recompute (backoff 0.25 * 2^n), re-read a NEW decision
#: book and lost the same race against the moving touch, because the
#: decision book and the pre-send read are seconds apart.
#:
#: WHAT IT DOES. In the deferred-set abort, when EVERY fault is a moved book
#: (TOUCH_MOVED / WOULD_CROSS / SIBLING_STALE, at least one of the first
#: two), the market is flat (no inventory, no working order of ours in this
#: market) and the ledger is healthy: the abort happens exactly as before
#: (rows CANCELLED unsent, reservations released, claims spent), then ONE
#: re-decision is made at once on a FULL fresh book: the authenticated
#: socket is re-read through the runner's unchanged decision-book pipeline
#: (`open_redecide_book`: verified quote, depth sizing, step book), the
#: whole step book is replaced (prices, sizes, age, freshness evidence; the
#: public record is the stale-recompute's, as a recompute uses), it must
#: pass `C.decide`'s usability / staleness test, and the aborted set's
#: holds are given back by the ledger-derived `sync_reservation` first.
#: The unchanged proposer prices AND sizes the set on that book and every
#: leg goes through `_place` again (approval, OPEN budget, strict sizing,
#: exposure / account caps, reservation, subset risk, pair prevalidate) and
#: through the unchanged pre-send check on a NEW read before any POST. No
#: tolerance, price rule, size or cap is changed.
#:
#: BOUNDS. One per executor step; never nested; each one is taken from the
#: runner's existing per-window stale-recompute cap through
#: `open_redecide_take` (unwired -> never taken). Refusals are traced by
#: name in `winwin.open_redecide`.
OPEN_PRESEND_REDECIDE_ENV = "L5_BTC5M_OPEN_PRESEND_REDECIDE"
OPEN_REDECIDE_STABLE_ENV = "L5_BTC5M_OPEN_REDECIDE_STABLE"
OPEN_REDECIDE_UNSTABLE = "OPEN_REDECIDE_UNSTABLE"
OPEN_PRECLAIM_ENV = "L5_BTC5M_OPEN_PRECLAIM_RECHECK"
OPEN_REDECIDE_WHYS = frozenset((
    "PRESEND_TOUCH_MOVED", "PRESEND_WOULD_CROSS", "PRESEND_SIBLING_STALE"))
OPEN_REDECIDE_PRIMARY_WHYS = frozenset((
    "PRESEND_TOUCH_MOVED", "PRESEND_WOULD_CROSS"))


def open_presend_redecide_on(env: Optional[Mapping[str, str]] = None
                             ) -> bool:
    """Exactly "ON" (no other spelling, no whitespace)."""
    env = os.environ if env is None else env
    return env.get(OPEN_PRESEND_REDECIDE_ENV) == "ON"


def _opening_motion_fault(reads: List[Any], full: Mapping[str, Any],
                          count: int) -> Optional[Dict[str, Any]]:
    """Only for an already aborted, flat opening. Do not immediately chase
    another move. Compare the pre-send reads and the new full book, not the
    original decision (whose movement is why we are here). Check each own
    bid in its direction versus EVERY earlier sample, catching round trips
    and drift in several small steps. No price, size or tolerance override.
    """
    def fault(detail, **fields):
        return dict(why=OPEN_REDECIDE_UNSTABLE, detail=detail, **fields)

    if count < 2 or len(reads) != count:
        return fault("MISSING_READ")
    down, up = presend_touch_tol()
    bids = []
    for i, quote in enumerate([*reads, full]):
        if not isinstance(quote, Mapping) or (
                i < count and quote.get("ok") is not True):
            return fault("UNVERIFIED_READ", sample=i)
        b, a = _dec(quote.get("bid")), _dec(quote.get("ask"))
        if b is None or a is None or not ZERO < b < a < D("1"):
            return fault("UNUSABLE_READ", sample=i)
        current = {C.UP: b, C.DOWN: D("1") - a}
        for j, prev in enumerate(bids):
            for side in (C.UP, C.DOWN):
                ticks = (current[side] - prev[side]) / PRESEND_TICK
                if not -down <= ticks <= up:
                    return fault("TOUCH_MOVED_AGAIN", side=side,
                                 from_sample=j, sample=i, ticks=_s(ticks),
                                 down_ticks=down, up_ticks=up)
        bids.append(current)
    return None


def _own_side_bid_ask(side: Any, bid: Any, ask: Any
                      ) -> Tuple[Optional[Decimal], Optional[Decimal]]:
    """(own-side best bid, own-side best ask) from the UP-terms book."""
    b, a = _dec(bid), _dec(ask)
    if side == C.UP:
        return b, a
    if side == C.DOWN:
        return (None if a is None else D("1") - a,
                None if b is None else D("1") - b)
    return None, None


#: PRE-SEND TOUCH TOLERANCE (exec correction v3, 2026-12-14; default unset =
#: the exact-equality rule above, unchanged). Live btc5m-size-20261214-1900z
#: 19:00-19:15Z: 35 of 36 PRESEND_BOOK_STALE refusals were TOUCH_MOVED, half
#: of them the own-side bid moving UP (our resting price only further under
#: the touch, so no adverse-fill risk) and 19 of 35 a single 1c tick, i.e.
#: ordinary 5-second book motion. L5_BTC5M_PRESEND_TOUCH_TOL_TICKS="D,U"
#: (integers 0..5) tolerates an own-side bid that FELL by at most D ticks
#: provided the order stays strictly under the fresh touch whenever it was
#: priced under it (never newly joins/improves the bid), or ROSE by at most U
#: ticks. Everything else is unchanged: WOULD_CROSS and every unreadable case
#: still refuse, prices are never changed, and a malformed value means the
#: exact rule (strictest).
PRESEND_TOL_ENV = "L5_BTC5M_PRESEND_TOUCH_TOL_TICKS"
PRESEND_TICK = D("0.01")


def presend_touch_tol(env: Optional[Mapping[str, str]] = None
                      ) -> Tuple[int, int]:
    """(down_ticks, up_ticks); (0, 0) = exact (unset or malformed)."""
    env = os.environ if env is None else env
    raw = (env.get(PRESEND_TOL_ENV) or "").strip()
    if not raw:
        return 0, 0
    try:
        d_, u_ = [int(x.strip()) for x in raw.split(",")]
    except Exception:                                          # noqa: BLE001
        return 0, 0
    if not (0 <= d_ <= 5 and 0 <= u_ <= 5):
        return 0, 0
    return d_, u_


def presend_book_fault(side: Any, price: Any, decision_book: Any,
                       fresh: Any, tol: Optional[Tuple[int, int]] = None
                       ) -> Optional[Dict[str, Any]]:
    """None (send) or why a post-only BUY priced on `decision_book` must not
    be POSTed on the `fresh` verified quote. Pure.

    `fresh` is `verified_auth_quote`'s result ({"ok", "bid", "ask"}, UP
    terms). Refuses when: the fresh quote is not ok; the decision book's own
    side bid is unreadable; the price is at/above the fresh own-side ask
    (would cross); or the own-side best bid moved since the decision."""
    px = _dec(price)
    if px is None:
        return {"why": "PRESEND_PRICE_UNREADABLE"}
    if not isinstance(fresh, Mapping) or fresh.get("ok") is not True:
        return {"why": "PRESEND_BOOK_UNREADABLE",
                "detail": (fresh or {}).get("reason")
                if isinstance(fresh, Mapping) else None}
    fb, fa = _own_side_bid_ask(side, fresh.get("bid"), fresh.get("ask"))
    if fb is None or fa is None:
        return {"why": "PRESEND_BOOK_UNREADABLE"}
    if px >= fa:
        return {"why": "PRESEND_WOULD_CROSS", "price": _s(px),
                "own_ask_now": _s(fa)}
    db = (_own_side_bid_ask(side, decision_book.get("bid"),
                            decision_book.get("ask"))[0]
          if isinstance(decision_book, Mapping) else None)
    if db is None:
        return {"why": "PRESEND_DECISION_BOOK_UNREADABLE"}
    if fb != db and tol and (tol[0] or tol[1]):
        ticks = (fb - db) / PRESEND_TICK
        _off_ok = (fb - px) > ZERO or (db - px) <= ZERO
        if (ticks < 0 and -ticks <= tol[0] and _off_ok) or (
                ticks > 0 and ticks <= tol[1]):
            return None
    if fb != db:
        return {"why": "PRESEND_TOUCH_MOVED", "price": _s(px),
                "own_bid_at_decision": _s(db), "own_bid_now": _s(fb),
                "offset_at_decision": _s(db - px),
                "offset_now": _s(fb - px)}
    return None


#: OPENING SIBLING RESYNC (exec correction #2, 2026-12-14; default OFF).
#: Live 0610z: the DOWN opening leg was REJECTED at insert, re-placed on the
#: next step at the new book (0.44), while the resting UP leg stayed 18c
#: under the moved UP bid. With L5_BTC5M_OPEN_SIBLING_RESYNC=ON, while the
#: window is still flat (no inventory, no fill), when the proposer wants to
#: re-place one opening side at a price different from our order on that
#: side that just ended unfilled (venue-rejected or cancelled), the resting
#: opening order on the OTHER side is withdrawn by exact id instead of kept,
#: and nothing new is placed this step: the next proposal (or the same-cycle
#: re-derivation) prices both legs together on one book snapshot. Prices and
#: sizes are the proposer's, unchanged.
OPEN_SIBLING_RESYNC_ENV = "L5_BTC5M_OPEN_SIBLING_RESYNC"


#: RECOVERY DEADLINE FROM THE OPENING'S DURABLE PLACEMENT (default OFF;
#: exactly "ON"). Root cause it corrects: the opening recovery's deadline
#: (`min(t0 + fallback_deadline_s, ladder_until_s)`) took t0 from the
#: telemetry stamp `mh_placed_t`, which only `_mh_tag` writes and only M's
#: report path (`_mh_report`, M on) calls. The SEED controller's opening
#: rows (M off, L5_BTC5M_WW_OPEN_TAKER_RECOVERY) are never stamped, so t0
#: fell back to ZERO and the deadline became the bare 120 s (live 15:15Z:
#: opening placed ~97.7 s, heavy fill ~104.6 s, logged deadline_s "120").
#: ON: t0 is the earliest opening row's `created_at` -- the time written to
#: the fsync'd ledger row immediately before the venue POST, reloaded with
#: it on restart -- relative to the slug's window start. A missing,
#: unparseable, out-of-window, uncertain or unacknowledged opening row
#: FAILS CLOSED (no cross, named reason); never 0, never "now". The
#: absolute cutoff (ladder_until_s) still binds; no trigger, retry or limit
#: changes.
RECOVERY_DEADLINE_ENV = "L5_BTC5M_RECOVERY_DEADLINE_FROM_PLACEMENT"


def recovery_deadline_from_placement_on(
        env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(RECOVERY_DEADLINE_ENV) or "") == "ON"


#: RACED-FILL RECOVERY (default off; exact spelling ON only). A fill found
#: while cancelling (`raced`) makes THAT decision's placements stale, and
#: they stay refused. The opening-recovery fallback step does not use the
#: stale decision: it re-derives inventory, resting orders and the book from
#: the ledger the cancel just booked the fill into, and every cost, cap,
#: reservation and cancel check in it is unchanged. Without this switch the
#: step is skipped and recovery waits for the next step (23:30Z, 17 Dec:
#: fill booked at t=8.0 s, first recovery evaluation t=19.5 s).
RACED_FILL_RECOVERY_ENV = "L5_BTC5M_RACED_FILL_RECOVERY"

#: OPENING ROOM SHRINK (default off; exact ON). See `open_room_shrink_legs`.
OPEN_ROOM_SHRINK_ENV = "L5_BTC5M_OPEN_ROOM_SHRINK"
OPEN_ROOM_SHRINK_MARGIN = D("0.98")


# Independent research options. Exact ON only. No option grants a taker.
REBOUND_ENV = "L5_BTC5M_OPEN_REBOUND"
CANCEL_RECONCILE_ENV = "L5_BTC5M_OPEN_CANCEL_RECONCILE"
FEE_ROOM_ENV = "L5_BTC5M_OPEN_FEE_ROOM"
RUNG_EDGE_ENV = "L5_BTC5M_WW_RUNG_EDGE"
OPEN_FEE_FIT_ENV = "L5_BTC5M_OPEN_FEE_FIT"
# Keep the seed controller lazily loaded. Policy tests pin both seed keys.
OPEN_QUEUE_ENV = "L5_BTC5M_OPEN_PROTECT_QUEUE"
#: SIMPLE RULES (src/l5_btc5m_simple_rules.py; default OFF, exact ON only,
#: research-only). One strategy selector: with it on, that module is the
#: only proposer of the Win-Win set step and the legacy deciders after the
#: proposer chain stand aside. Every limit, cutoff, reservation, cancel and
#: `_place` gate runs unchanged. Any other value: nothing below is read.
SIMPLE_RULES_ENV = "L5_BTC5M_SIMPLE_RULES"
SIMPLE_RULES_INVALID = "SIMPLE_RULES_INVALID"
OPEN_EXPERIMENTS = (
    OPEN_QUEUE_ENV,
    REBOUND_ENV, CANCEL_RECONCILE_ENV, FEE_ROOM_ENV, RUNG_EDGE_ENV, OPEN_FEE_FIT_ENV,
    "L5_BTC5M_WW_INCREMENTAL_REPAIR", "L5_BTC5M_WW_POSITION_BUILD",
    WW_OPEN_TAKER_FRESH_ENV, WW_OPEN_TAKER_RETRY_ENV,
    SIMPLE_RULES_ENV,
)
EXPERIMENT_REFUSAL = "BTC5M_RESEARCH_ONLY"

#: INVENTORY FIRST (src/l5_btc5m_inventory_first.py). One selector, exact
#: value: absent or empty = off and nothing below is read; exactly "ON" =
#: that module is the only proposer of this market, ONE post-only order at
#: a time, no two-sided opening, no pair or lot identity and no taker path.
#: Any other value, and every configuration the mode cannot run under, is
#: refused BY NAME (`inventory_first_fault`) at readiness, the runner, the
#: runtime arm and the package tool, and again on every step.
INVENTORY_FIRST_ENV = "L5_BTC5M_INVENTORY_FIRST"
INVENTORY_FIRST_INVALID = "INVENTORY_FIRST_INVALID"
#: Strategy switches of OTHER deciders. With the selector on, the code that
#: reads them is never entered, so a package carrying one ACTIVE would hold
#: a control that silently does nothing: it is refused by name instead.
#: Active = set to anything but "", "OFF", "NO" or "0".
INVENTORY_FIRST_NOT_HONOURED = (
    "L5_BTC5M_WW_", "L5_BTC5M_WINWIN_", "L5_BTC5M_OPEN_", "L5_BTC5M_MH_",
    "L5_BTC5M_MAKER_", "L5_BTC5M_FB_", "L5_BTC5M_C6_", "L5_BTC5M_TAKER_",
    "L5_BTC5M_WHOLEPOS_", "L5_BTC5M_WHOLE_POSITION_",
    "L5_BTC5M_CYCLE_PROFIT_GUARD", "L5_BTC5M_EXTEND_PROFIT_GUARD",
    "L5_BTC5M_PROFIT_ACCUM", "L5_BTC5M_PROFIT_ABC", "L5_BTC5M_RECOVERY_",
    "L5_BTC5M_RACED_FILL_RECOVERY", "L5_BTC5M_COMPLETION_BUDGET_PRIORITY",
    "L5_BTC5M_FIRST_RUNG_FALLBACK", "L5_BTC5M_LADDER_",
    "L5_BTC5M_EARLY_RECOVERY", "L5_BTC5M_EXPAND_FILL",
    "L5_BTC5M_PROGRESSIVE_", "L5_BTC5M_SIZE_AB", "L5_BTC5M_SIZE_ALTERNATE",
    "L5_BTC5M_AB_ALTERNATE", "L5_BTC5M_SAME_CYCLE_REPLACE",
    "L5_BTC5M_ENGINE_HOOK", "L5_BTC5M_DYNAMIC_INVENTORY",
    "L5_BTC5M_DYNAMIC_ACCUM", "L5_BTC5M_BASE2",
    "L5_BTC5M_ADAPTIVE_COMPLETION", "L5_BTC5M_AC_",
    "L5_BTC5M_ACCUM_SELECTION", "L5_BTC5M_HYBRID_",
    #: the two-sided set step's simultaneous opening: never entered here
    "L5_BTC5M_SIMUL_OPEN",
    SIMPLE_RULES_ENV,
)
#: ... except the ones the mode itself reads and obeys:
#:   WINWIN_SEED / _PARAMS         the seed lane, its sizes, phases,
#:                                 retention and `seed_max_pair`
#:   WW_LOT_COMPLEMENT_CEILING     the complement's pair-cost ceiling
#:   OPEN_QTY / OPEN_QTY_STRICT    the clip; strict = an opening that the
#:                                 limits would shrink is not sent
#: (KEEP_VALID_RESTING, REPRICE_MIN_TICKS, PRESEND_BOOK_REFRESH and the
#: pre-send touch tolerance are outside these families and are obeyed.)
#: SHARED-PATH switches that carry one of those family names but are read
#: by code EVERY order of this lane goes through, this mode's included, so
#: they are obeyed here and a lane may keep them:
#:   OPEN_FAST_PAIR / OPEN_FAST_HISTORY   the ledger save (a failed
#:                                 directory sync raises instead of being
#:                                 passed over) and the one-scan settled /
#:                                 pending loss history
#:   FIRST_RUNG_FALLBACK           `_place` checks a 0.01-share post-only
#:                                 order against the venue's own order terms
INVENTORY_FIRST_HONOURED = (
    "L5_BTC5M_WINWIN_SEED", "L5_BTC5M_WINWIN_SEED_PARAMS",
    "L5_BTC5M_WW_LOT_COMPLEMENT_CEILING", "L5_BTC5M_OPEN_QTY",
    "L5_BTC5M_OPEN_QTY_STRICT",
    "L5_BTC5M_OPEN_FAST_PAIR", "L5_BTC5M_OPEN_FAST_HISTORY",
    "L5_BTC5M_FIRST_RUNG_FALLBACK",
)
_IF_INACTIVE = ("", "OFF", "NO", "0")
#: NUMBERS, not switches: "0" is a setting of a taker this mode does not
#: have, not "off". Refused whenever set at all (as the package tool does).
_IF_ABSENT_ONLY = (
    "L5_BTC5M_TAKER_SLIPPAGE_TICKS", "L5_BTC5M_TAKER_MIN_MARGIN",
    "L5_BTC5M_TAKER_COMPLETION_MAX_USD", "L5_BTC5M_WW_OPEN_TAKER_WAIT_S",
    "L5_BTC5M_WW_OPEN_TAKER_MOVE_TICKS",
)
#: The three shared-path switches act only on exactly "ON" (and the history
#: scan only together with the fast save): any other active spelling would
#: read as set and do nothing, so it is refused by name.
_IF_EXACT_ON = ("L5_BTC5M_OPEN_FAST_PAIR", "L5_BTC5M_OPEN_FAST_HISTORY",
                "L5_BTC5M_FIRST_RUNG_FALLBACK")
#: THE MODE'S ORDER COUNT. With the selector on, the window order cap
#: (WINDOW_ORDER_CAP_ENV) must be a readable whole number from 1 to this:
#: the mode does not run uncapped or above it. The same number is the count
#: of complement sends in a window after which a resting complement the
#: policy still admits is no longer re-priced (`_winwin_step`).
INVENTORY_FIRST_MAX_WINDOW_ORDERS = 4
#: A count budget that refuses the order which REDUCES unmatched inventory
#: can only strand what the other orders created. The class budget of the
#: completing order (a standing authorization protection: it stays) is
#: accepted only when it cannot run out: at least the most complements the
#: campaign can send. Tickets are durable for the campaign and never
#: returned, so the bound is per window times the authorized windows:
#:   * the mode sends at most ONE order per executor step (one order at a
#:     time; `_winwin_step` places once);
#:   * the runner steps only while t < window - CANCEL_LEAD_S (270 of 300 s)
#:     and its reconciliation steps are STEP_S (5 s) apart, never more of
#:     them with the own-fill wake (an early step replaces one):
#:     270 / 5 = 54;
#:   * with L5_BTC5M_EVENT_WAKEUP=ON a window may also take early decisions
#:     while nothing rests: L5_BTC5M_WAKE_MAX_EARLY_STEPS (default 20),
#:     never above the 60 steps of a window.
#: The runner's constants are restated here (the runner imports this
#: module); tests/test_l5_btc5m_inventory_first_review2 holds them equal.
INVENTORY_FIRST_NO_BUDGET = ("L5_LIVE_AUTH_MAX_COMPLETE",)
INVENTORY_FIRST_WINDOWS_ENV = "L5_LIVE_AUTH_MAX_WINDOWS"
INVENTORY_FIRST_STEPS_PER_WINDOW = 54
INVENTORY_FIRST_EARLY_DEFAULT, INVENTORY_FIRST_EARLY_CEILING = 20, 60


def inventory_first_complement_bound(env: Mapping[str, str]) -> Optional[int]:
    """The most complements the campaign this lane authorizes can send, or
    None when its window count is not an ascii whole number >= 1."""
    def whole(raw: Any) -> Optional[int]:
        raw = str(raw if raw is not None else "").strip()
        return int(raw) if raw.isascii() and raw.isdecimal() else None
    win = whole(env.get(INVENTORY_FIRST_WINDOWS_ENV))
    if win is None or win < 1:
        return None
    early = 0
    if str(env.get("L5_BTC5M_EVENT_WAKEUP") or "").strip() == "ON":
        cap = whole(env.get("L5_BTC5M_WAKE_MAX_EARLY_STEPS"))
        early = min(INVENTORY_FIRST_EARLY_DEFAULT if cap is None else cap,
                    INVENTORY_FIRST_EARLY_CEILING)
    return win * (INVENTORY_FIRST_STEPS_PER_WINDOW + early)


def inventory_first_budget_fault(env: Mapping[str, str]) -> Optional[str]:
    """None, or `<key>_<why>` for a completing-order budget that could run
    out: UNREADABLE, WINDOWS_UNREADABLE or BELOW_<bound>."""
    for k in INVENTORY_FIRST_NO_BUDGET:
        raw = str(env.get(k) if env.get(k) is not None else "").strip()
        if not raw:
            continue
        if not (raw.isascii() and raw.isdecimal()):
            return k + "_UNREADABLE"
        need = inventory_first_complement_bound(env)
        if need is None:
            return k + "_WINDOWS_UNREADABLE"
        if int(raw) < need:
            return k + "_BELOW_%d" % need
    return None


def inventory_first_window_cap(env: Mapping[str, str]) -> Optional[int]:
    """The lane's window order cap when it is an ascii whole number from 1
    to INVENTORY_FIRST_MAX_WINDOW_ORDERS, else None."""
    raw = str(env.get(WINDOW_ORDER_CAP_ENV) or "").strip()
    if not (raw.isascii() and raw.isdecimal()):
        return None
    v = int(raw)
    return v if 1 <= v <= INVENTORY_FIRST_MAX_WINDOW_ORDERS else None


def independent_v1_on(env: Optional[Mapping[str, str]] = None) -> bool:
    """INDEPENDENT ACCUMULATION V1 is the selected decider: the inventory-first
    selector exactly ON and a readable seed configuration that carries
    `independent_v1`. False on any doubt (the mode then does not run at all:
    `inventory_first_fault`)."""
    env = os.environ if env is None else env
    if env.get(INVENTORY_FIRST_ENV) != "ON":
        return False
    try:
        from src import l5_btc5m_winwin_seed as _seed
        cfg = _seed.config(env)
    except Exception:                                          # noqa: BLE001
        return False
    return isinstance(cfg, dict) and cfg.get("independent_v1") is True


def market_book_integrity_on(env: Optional[Mapping[str, str]] = None) -> bool:
    """The per-market book-integrity rules (this market's own complete
    two-sided book, stream gap, connection, numeric frame order, the
    send-time book proof) apply: the position cycle, and independent
    accumulation v1. Refusals only."""
    env = os.environ if env is None else env
    return env.get(POSITION_CYCLE_ENV) == "ON" or independent_v1_on(env)


FEE_UNSTATED = "FEE_UNSTATED"


def independent_new_risk_hold(orders, market) -> Optional[str]:
    """INDEPENDENT V1 ONLY. FEE_UNSTATED while a post-only order of this
    market holds a fill for which the venue has stated no readable
    commission: retention, the downside bound and the loss gates would be
    computed without a fee the venue may still state. None otherwise."""
    for r in orders.values():
        if r.get("market") != market or r.get("post_only") is not True:
            continue
        q = _dec(r.get("filled_qty"))
        if q is None or q <= ZERO:
            continue
        f = _dec(r.get("venue_fees"))
        if f is None or f < ZERO:
            return FEE_UNSTATED
    return None


def inventory_first_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return env.get(INVENTORY_FIRST_ENV) == "ON"


def inventory_first_not_honoured(env: Mapping[str, str]) -> List[str]:
    """Names of active switches the mode does not read (see above)."""
    return sorted(
        k for k, v in env.items()
        if isinstance(k, str) and k not in INVENTORY_FIRST_HONOURED
        and k.startswith(INVENTORY_FIRST_NOT_HONOURED)
        and str(v if v is not None else "").strip() not in (
            ("",) if k in _IF_ABSENT_ONLY else _IF_INACTIVE))


POSITION_CYCLE_ENV = "L5_BTC5M_POSITION_CYCLE"
POSITION_CYCLE_INVALID = "POSITION_CYCLE_INVALID"
FIRST_CHECK_DOCS = ("L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL_BTC5M")
FIRST_CHECK_FIELD = "btc5m_opening_recovery"
CYCLE_BOUNDS_FIELD = "btc5m_position_cycle"
FIRST_CHECK_POLICY = "FIRST_CHECK_ZERO_WAIT_SINGLE_IOC_V1"


def first_check_active():
    return (os.getenv(POSITION_CYCLE_ENV) == "ON"
            and os.getenv(WW_OPEN_TAKER_ENV) == "ON"
            and os.getenv(WW_OPEN_TAKER_WAIT_ENV) == "0")


#: POSITION CYCLE ONLY: the stream's own evidence that THIS market's book
#: is live, carried from the authenticated snapshot to every decision.
CYCLE_BOOK_LIVENESS_KEYS = ("connected", "gap_suspected", "btc5m_full_age_s",
                            "slug_frame_age_s", "conn_age_s", "book_change_age_s")
#: POSITION CYCLE ONLY: the oldest complete two-sided book of this market a
#: maker decision may still be taken on. This is the authenticated stream's
#: own bound for a dead socket (l5_pmus_auth_book.STALL_S; a legitimately
#: quiet market was measured silent ~2.8 s). It does not replace any
#: existing limit: the socket-age limits (2.0 s pricing, 3.0 s crossing)
#: apply unchanged, and a crossing order additionally requires this market's
#: own book within TAKER_BOOK_MAX_AGE_S (`first_check_crossing_book`).
CYCLE_BOOK_MAX_MARKET_AGE_S = D("10")


def cycle_book_liveness_fault(depth):
    """POSITION CYCLE ONLY (None with the cycle off): why the authenticated
    snapshot is not evidence of a live book for this market, or None.
    Absent or unreadable evidence refuses: the real stream always states it.
    Applies to independent accumulation v1 as well (`market_book_integrity_on`)
    : refusals only."""
    if not market_book_integrity_on():
        return None
    if not isinstance(depth, Mapping):
        return "AUTH_BOOK_UNREADABLE"
    if depth.get("connected") is not True:
        return "AUTH_BOOK_DISCONNECTED"
    if depth.get("gap_suspected") is not False:
        return "AUTH_BOOK_GAP_SUSPECTED"
    age = depth.get("btc5m_full_age_s")
    age = None if isinstance(age, bool) else _dec(age)
    if age is None or not ZERO <= age <= CYCLE_BOOK_MAX_MARKET_AGE_S:
        return "AUTH_BOOK_MARKET_STALE"
    return None


#: The refusals `cycle_book_liveness_fault` alone can produce. Each is
#: reached only AFTER the shared authenticated-quote check passed, i.e. on a
#: book the signed predecessor priced and traded on.
CYCLE_LIVENESS_ONLY = ("AUTH_BOOK_UNREADABLE", "AUTH_BOOK_DISCONNECTED",
                       "AUTH_BOOK_GAP_SUSPECTED", "AUTH_BOOK_MARKET_STALE")


def cycle_liveness_keep(book, inventory, rows, t_in_window_s, reason):
    """POSITION CYCLE ONLY. Ids of resting orders that stay in place while
    the step's book is refused by the cycle's own liveness rule ALONE.

    WHY. That refusal fed the fail-closed withdrawal of everything resting,
    including the resting cover of a one-sided position. Each episode cost
    a cancel, a chronological send and one of the two unfilled-replaces to
    put the cover back; a third episode in one window left the position
    unhedged with nothing resting and nothing allowed to be sent.

    RULE. Nothing is placed and nothing is re-priced on such a book (the
    caller's refusal is unchanged). Every order that could ADD exposure is
    withdrawn as before: both opening legs while flat, anything on the held
    side. Kept, at its own unchanged price and size, is only a resting
    post-only order of this mode on the side the CONFIRMED inventory is
    short of, when everything open on that side together does not exceed
    the confirmed gap: it can only reduce the unmatched quantity, at a
    price that was checked when it was placed. Any doubt keeps nothing.
    A socket-stale, crossed, unreadable or mismatched book never reaches
    this rule (`cycle_liveness_only` absent): everything is withdrawn."""
    try:
        if (not isinstance(book, Mapping)
                or book.get("cycle_liveness_only") not in CYCLE_LIVENESS_ONLY
                or book.get("bid") is not None or book.get("ask") is not None):
            return set()
        return cycle_cover_rows(inventory, rows, t_in_window_s, reason)
    except Exception:                                          # noqa: BLE001
        return set()


def cycle_cover_rows(inventory, rows, t_in_window_s, reason):
    """POSITION CYCLE ONLY. Ids of this mode's resting post-only orders that
    can only reduce the CONFIRMED unmatched quantity (see
    `cycle_liveness_keep`), or an empty set on any doubt."""
    try:
        if os.getenv(POSITION_CYCLE_ENV) != "ON":
            return set()
        t = _dec(t_in_window_s)
        if t is None or not ZERO <= t < CYCLE_RUNNER_STOP_S:
            return set()
        qu, qd = inventory[C.UP]["qty"], inventory[C.DOWN]["qty"]
        if qu == qd or min(qu, qd) < ZERO:
            return set()
        light = C.DOWN if qu > qd else C.UP
        gap = abs(qu - qd)
        keep, working = set(), ZERO
        for coid, r in rows:
            if r.get("state") not in OPEN or r.get("side") != light:
                continue
            rem = _dec(r.get("qty")) - (_dec(r.get("filled_qty")) or ZERO)
            if (r.get("reason") != reason or r.get("state") != LIVE
                    or r.get("post_only") is not True or not r.get("venue_order_id")
                    or r.get("cancel_requested") or r.get("uncertain_reason")
                    or rem <= ZERO):
                return set()
            working += rem
            keep.add(coid)
        return keep if keep and working <= gap else set()
    except Exception:                                          # noqa: BLE001
        return set()


#: FIRST CHECK, "IMMEDIATE ONLY": durable mark (on a filled opening row of
#: the market) that this window's crossing was closed without being sent.
FIRST_CHECK_CLOSED_KEY = "first_check_closed"


def first_check_closed(rows):
    """The durable closure of this market's crossing, or None."""
    for _c, r in rows:
        v = r.get(FIRST_CHECK_CLOSED_KEY)
        if v:
            return v
    return None


def first_check_crossing_book(book):
    """FIRST-CHECK CROSSING ONLY: (book to price the IOC on, None) or (None, why).

    With the first check off: (book, None), nothing read. On: the missing
    side's crossing order is priced and sized ONLY from a book that is
    two-sided with both sizes readable AND whose last complete frame for
    THIS market is no older than TAKER_BOOK_MAX_AGE_S. The returned copy
    carries the OLDER of the socket age and that market age as `age_s`,
    so every later age check of the crossing (decision delay, reservation,
    placement, and the final check on the sending thread) runs on it."""
    if not first_check_active():
        return book, None
    if not isinstance(book, Mapping):
        return None, "BOOK_UNREADABLE"
    age, own = _dec(book.get("age_s")), _dec(book.get("market_book_age_s"))
    lim = D(str(TAKER_BOOK_MAX_AGE_S))
    if age is None or own is None or not ZERO <= age <= lim or not ZERO <= own <= lim:
        return None, "BOOK_STALE_FOR_MARKET"
    b_, a_ = _dec(book.get("bid")), _dec(book.get("ask"))
    if (b_ is None or a_ is None or not ZERO < b_ < a_ < D("1")
            or _dec(book.get("ask_shares")) is None
            or _dec(book.get("bid_shares")) is None):
        return None, "BOOK_UNREADABLE_ONE_SIDE"
    out = dict(book)
    out["age_s"] = max(age, own)
    return out, None


def first_check_fee_fault(book):
    """The crossing order's fee term alone: the venue's coefficient must be
    stated on the book and no higher than the reserved maximum."""
    from src import l5_venue_constraints as VC
    if not isinstance(book, Mapping):
        return "FIRST_CHECK_BOOK_UNREADABLE"
    # An absent coefficient is unknown, not zero: never cross on it.
    c = _dec(book.get(VC.BOOK_FEE))
    # The shared reservation uses this maximum. Do not send where the
    # venue may charge more, even if cent rounding happens to agree.
    if c is None or not ZERO <= c <= min(D(".25"), max(
            taker_fee_coef_floor() or D(".11"), D(".11"))):
        return "FIRST_CHECK_UNRESERVED_FEE"
    return None


def first_check_order_fault(book, price, qty, crossing):
    """Enforce the current venue terms before withdrawal and again at placement."""
    from src import l5_venue_constraints as VC
    if not isinstance(book, Mapping):
        return "FIRST_CHECK_BOOK_UNREADABLE"
    if VC.BOOK_MIN_QTY in book or VC.BOOK_TICK in book or VC.required():
        why = VC.check_order(price, qty, VC.from_book(book))
        if why:
            return why
    if crossing:
        return first_check_fee_fault(book)
    return None


def first_check_per_contract_fault(price, qty, heavy_qty, heavy_cost, limit):
    """FINAL per-contract check of the opening recovery crossing order, on
    the confirmed inventory at send time. Refuses when
        limit price + reserved fee per contract
        + confirmed heavy-side average cost (its commission included) - 1
    is above `limit` (the existing per-contract loss bound; never read as
    more than 0.08 here). Any unreadable input refuses."""
    try:
        price, qty, hq, hc, limit = (_dec(x) for x in (price, qty, heavy_qty, heavy_cost, limit))
        if (None in (price, qty, hq, hc, limit) or not ZERO < price < D("1") or qty <= ZERO
                or hq <= ZERO or hc < ZERO or qty > hq or not ZERO < limit <= D(".08")):
            return "FIRST_CHECK_PER_CONTRACT_UNREADABLE"
        fee = booked_order_fee({"post_only": False, "price": _s(price)}, qty,
                               max(taker_fee_coef_floor() or D(".11"), D(".11")))
        if price + fee / qty + hc / hq - D("1") > limit:
            return "FIRST_CHECK_PER_CONTRACT_LOSS"
    except (ArithmeticError, TypeError, ValueError):
        return "FIRST_CHECK_PER_CONTRACT_UNREADABLE"
    return None


def first_check_pinned(e):
    """Keep the public selector and use the same document parser as the fleet."""
    return _STAGE().first_check_pinned(e)


def position_cycle_requested(e):
    """Validate only this selector and grants explicitly identifying it."""
    return e.get(POSITION_CYCLE_ENV) not in (None, "", "OFF") or first_check_pinned(e)


def position_cycle_fault(env=None, arming=False):
    """Small two-sided maker package, optionally with one explicit opening recovery."""
    e = os.environ if env is None else env
    pinned = first_check_pinned(e)
    if pinned and (e.get(POSITION_CYCLE_ENV) != "ON" or e.get(WW_OPEN_TAKER_ENV) != "ON"
                   or e.get(WW_OPEN_TAKER_WAIT_ENV) != "0"):
        return POSITION_CYCLE_INVALID + ":FIRST_CHECK_DOCUMENT"
    if e.get(POSITION_CYCLE_ENV) in (None, "", "OFF"):
        return None
    from src import l5_btc5m_winwin_seed as WW
    err = POSITION_CYCLE_INVALID + ":"
    for key in (POSITION_CYCLE_ENV, "L5_BTC5M_WINWIN_SEED", OPEN_PAIR_OR_SKIP_ENV,
                OPEN_PAIR_PREVALIDATE_ENV, PRESEND_REFRESH_ENV, WW.OPEN_QTY_STRICT_ENV):
        if e.get(key) != "ON":
            return err + key
    # WINWIN_SURPLUS_REENTRY_V1: its own setting, a finite set of values,
    # and only on the immediate-IOC profile whose grant documents pin it.
    _ren, _ref = cycle_reentry_limit(e)
    if _ref:
        return err + _ref
    if _ren is not None and not (e.get(WW_OPEN_TAKER_ENV) == "ON"
                                 and e.get(WW_OPEN_TAKER_WAIT_ENV) == "0"):
        return err + "WINWIN_REENTRY_PROFILE"
    if e.get(INVENTORY_FIRST_ENV) not in (None, ""):
        return err + INVENTORY_FIRST_ENV
    if e.get("L5_BTC5M_ACCUMULATION") != "ALL" or e.get(TAKER_COMPLETION_ENV) != "NO":
        return err + "MAKER_ONLY_ACCUMULATION_REQUIRED"
    recovery = e.get(WW_OPEN_TAKER_ENV) == "ON"
    allowed = {OPEN_PAIR_OR_SKIP_ENV, OPEN_PAIR_PREVALIDATE_ENV}
    if recovery:
        # The shared taker path defaults to one tick. This specific
        # recovery may never pay above the checked quote.
        if e.get(TAKER_SLIPPAGE_TICKS_ENV) != "0":
            return err + TAKER_SLIPPAGE_TICKS_ENV
        if e.get(WW_OPEN_TAKER_WAIT_ENV) == "0":
            if not resv_gross_loss_split_on(e):
                return err + RESV_GROSS_LOSS_SPLIT_ENV
            allowed.add(RESV_GROSS_LOSS_SPLIT_ENV)
        allowed.update((WW_OPEN_TAKER_ENV, WW_OPEN_TAKER_CAP_ENV, WW_OPEN_TAKER_LOSS_ENV,
                        WW_OPEN_TAKER_WAIT_ENV, WW_OPEN_TAKER_MOVE_ENV, TAKER_SLIPPAGE_TICKS_ENV))
        try:
            terms = ww_open_taker_cfg(e)
        except (ArithmeticError, AttributeError, TypeError, ValueError):
            # An unreadable override must withdraw the resting set like
            # every other guard failure, even after a valid arm.
            return err + "OPENING_RECOVERY_TERMS"
        if (not isinstance(terms, dict)
                or terms["open_recovery_pair_cap"] != D("1.15")
                or terms["open_recovery_max_loss_usd"] != D(".04")
                # Only the immediate native IOC variant exists in this
                # profile: no waiting, resting crossing order is accepted.
                or e.get(WW_OPEN_TAKER_WAIT_ENV) != "0"
                or terms["fb_move_ticks"] != 8
                or terms["fallback_deadline_s"] != 120 or terms["fallback_retries"] != 0):
            return err + "OPENING_RECOVERY_TERMS"
    conflicts = [k for k in inventory_first_not_honoured(e) if k not in allowed]
    if conflicts:
        return err + conflicts[0]
    if _TO().on(e) or _MH().on(e) or (e.get(RECOVERY_TAKER_ENV) or "").strip() not in _IF_INACTIVE:
        return err + "OTHER_ORDER_PATH"
    cfg = WW.config(e)
    if not WW.two_sided(cfg) or cfg.get("mode") != "PCT" or cfg["retain_frac"] < D(".5"):
        return err + "TWO_SIDED_RETENTION"
    if (cfg["max_imbalance_shares"] != D(".50") or WW.open_qty(e) != D(".50")
            or cfg["seed_max_pair"] > D(".98") or WW.lot_complement_ceiling(e) == WW.INVALID
            or cfg["last_add_s"] != CYCLE_ADD_STOP_S or cfg["late_from_s"] != CYCLE_ADD_STOP_S
            or cfg["complete_until_s"] != CYCLE_COMPLETE_UNTIL_S
            or e.get(WINDOW_ORDER_CAP_ENV) != str(CYCLE_BOUNDS["orders_per_window"])):
        return err + "BOUND"
    from src import l5_btc5m_stage_limits as stage
    caps = stage.scaled_stage(e)
    if (not caps or caps["stage"] != "0.5x3"
            or caps["contracts"] != D(".50") or caps["windows"] != 3
            or any(caps.get(k) is None or caps[k] > D(v) for k,v in (
                ("exposure_usd", "1"), ("window_loss_usd", ".5"),
                ("campaign_loss_usd", ".5"), ("unmatched_usd", ".40"),
                ("side_usd", "1"), ("daily_loss_usd", "4")))):
        return err + "STAGE"
    if recovery:
        if (caps.get("taker_allowance_usd") != D(".04")
                or caps.get("taker_allowance_per_contract_usd") != D(".08")):
            return err + "RECOVERY_ALLOWANCE"
        if e.get(WW_OPEN_TAKER_WAIT_ENV) == "0":
            # Use only the fee-inclusive heavy-leg basis and per-contract
            # bound in the first-check planner. An inherited "0" or "OFF"
            # is an invalid numeric override, not an absent one. The other
            # planners do not enforce the same fee and per-contract limits.
            TO = _TO()
            if (e.get(TO.PER_CONTRACT_LOSS_ENV) not in (None, "")
                    or TO.per_contract_loss(e) != D(".08")
                    or _MH().inv_recovery_on(e) or not TO.partial_recovery_on(e)):
                return err + "FIRST_CHECK_RECOVERY_PLAN"
    elif any(k in caps for k in stage.ALLOWANCE_KEYS):
        return err + "UNEXPECTED_TAKER_ALLOWANCE"
    if e.get(INVENTORY_FIRST_WINDOWS_ENV) != str(caps["windows"]):
        return err + INVENTORY_FIRST_WINDOWS_ENV
    # A step can submit at most one gap-reducing order. Reserve enough
    # completion tickets for every step, including configured early wakes.
    budget_fault = inventory_first_budget_fault(e)
    if budget_fault is not None:
        return err + budget_fault
    for key, limit in (("UNMATCHED", ".40"), ("WINDOW_LOSS", ".50"), ("SIDE", "1")):
        value = _dec(e.get("L5_BTC5M_STRADDLE_MAX_" + key + "_USD"))
        if value is None or not ZERO < value <= D(limit):
            return err + key
    if arming or recovery:
        try:
            doc = json.loads(e.get("L5_PERSISTENT_ENVELOPE") or "null")
        except (ValueError, TypeError):
            return err + "ENVELOPE_UNREADABLE"
        if not stage.stated_in(doc, e):
            return err + "ENVELOPE_STAGE"
        scope = doc.get("scope", {})
        if (doc.get("taker_allowed") is not recovery or not isinstance(scope, dict)
                or scope.get("taker_allowed", recovery) is not recovery):
            return err + "TAKER_PERMISSION_MISMATCH"
        # An old permission for a 30-second wait must never become a
        # zero-wait permission by changing just one service variable.
        first = recovery and e.get(WW_OPEN_TAKER_WAIT_ENV) == "0"
        if first or pinned:
            if (not e.get("L5_CAMPAIGN_APPROVAL_BTC5M") or e.get("L5_CAMPAIGN_APPROVAL")
                    != e["L5_CAMPAIGN_APPROVAL_BTC5M"]):
                return err + "FIRST_CHECK_APPROVAL_MISMATCH"
            for key in FIRST_CHECK_DOCS:
                try:
                    grant = json.loads(e.get(key) or "null")
                except (ValueError, TypeError):
                    return err + "FIRST_CHECK_DOCUMENT"
                if not first or not isinstance(grant, dict) or grant.get(
                        FIRST_CHECK_FIELD) != FIRST_CHECK_POLICY:
                    return err + "FIRST_CHECK_DOCUMENT"
                bounds = grant.get(CYCLE_BOUNDS_FIELD)
                expected = dict(CYCLE_BOUNDS)
                if _ren is not None:
                    # Setting and both documents must state the same N and
                    # the same rule version; any difference refuses.
                    expected.update({CYCLE_REENTRY_BOUND_KEY: _ren,
                                     CYCLE_REENTRY_RULE_KEY: CYCLE_REENTRY_RULE_VERSION})
                if (not isinstance(bounds, dict) or bounds != expected
                        or any(type(v) is not int for v in bounds.values())):
                    return err + "FIRST_CHECK_BOUNDS"
    return None


#: INDEPENDENT ACCUMULATION V1: the mode and its exact parameters, pinned in
#: BOTH grant documents (FIRST_CHECK_DOCS: the standing envelope and the
#: campaign approval) under INDEPENDENT_FIELD. An approval that does not
#: state them is not an approval of this mode, and an approval that states
#: them is an approval of nothing else. Whole numbers and text only.
INDEPENDENT_FIELD = "btc5m_independent_accumulation"
INDEPENDENT_POLICY = "INDEPENDENT_V1"
INDEPENDENT_STAGE = "0.1x3"
INDEPENDENT_BOUNDS = {
    "policy": INDEPENDENT_POLICY, "stage": INDEPENDENT_STAGE,
    "maker_only": True, "clip": "0.10", "late_clip": "0.05",
    "late_clip_from_s": 240, "max_imbalance_shares": "0.20",
    "modeled_downside_usd": "0.10", "retain_frac": "0.50", "swing": "0.05",
    "last_new_risk_s": 260, "stop_s": 270, "risk_sends_per_window": 4,
    "total_sends_per_window": 4 + CYCLE_REDUCING_SEND_BUDGET,
    #: attempts given up BEFORE the order POST (no order at the venue), per
    #: window and per class (risk-adding / gap-reducing): WINDOW_ABORT_LIMIT
    "presend_aborts_per_class_per_window": WINDOW_ABORT_LIMIT}
#: THE STAGE'S LIMIT FIGURES ARE PINNED, not only its label: the exact table
#: the package tool writes for this mode (exposure and per-side 1.00,
#: unmatched 0.40, window loss 0.50, campaign loss 0.50, three windows of
#: 0.10). L5_BTC5M_STAGE_LIMITS and the copy under `size_stage_limits` in
#: every owner document must equal it key for key and text for text: a
#: table with other figures under the label "0.1x3" is not this stage,
#: looser or tighter. No taker-allowance keys: the mode is maker-only.
INDEPENDENT_STAGE_TABLE = {
    "stage": INDEPENDENT_STAGE, "contracts": "0.10", "windows": "3",
    "scaling": "OPEN_QTY", "exposure_usd": "1.00", "side_usd": "1.00",
    "unmatched_usd": "0.40", "window_loss_usd": "0.50",
    "campaign_loss_usd": "0.50", "daily_loss_usd": "4"}
#: the owner documents that must each carry that table
INDEPENDENT_LIMIT_DOCS = (
    "L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL_BTC5M",
    "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", "L5_BTC5M_CAMPAIGN_LOSS_HALT")
#: THE LOSS-HALT DOCUMENT may be silent on the table: silent, it moves no
#: ceiling (stage_limits.ceiling keeps today's constant for it) and its one
#: figure, max_loss_usd, is held to the pinned campaign loss below either
#: way. A table it does carry must be the pinned one.
INDEPENDENT_TABLE_OPTIONAL_DOCS = ("L5_BTC5M_CAMPAIGN_LOSS_HALT",)
#: each document's OWN dollar figures, and the pinned figure none may
#: exceed (a lower one is a tighter limit; absent or unreadable refuses)
INDEPENDENT_DOC_FIGURES = (
    ("L5_PERSISTENT_ENVELOPE", "max_aggregate_usd", "exposure_usd"),
    ("L5_PERSISTENT_ENVELOPE", "max_per_market_usd", "exposure_usd"),
    ("L5_CAMPAIGN_APPROVAL_BTC5M", "max_total_exposure_usd", "exposure_usd"),
    ("L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", "max_window_loss_usd", "window_loss_usd"),
    ("L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", "max_window_loss_usd_all", "window_loss_usd"),
    ("L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", "max_campaign_loss_usd", "campaign_loss_usd"),
    ("L5_BTC5M_CAMPAIGN_LOSS_HALT", "max_loss_usd", "campaign_loss_usd"))
#: the service's own limit settings, and the pinned figure none may exceed
INDEPENDENT_ENV_LIMITS = (
    ("L5_BTC5M_STRADDLE_MAX_SIDE_USD", "side_usd"),
    ("L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD", "unmatched_usd"),
    ("L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD", "window_loss_usd"))
INDEPENDENT_PROFILE_ENV = "L5_BTC5M_SIZE_ALL_LIMITS"
INDEPENDENT_PROFILE_KEYS = ("unmatched_usd", "window_loss_usd")


def _independent_within(raw: Any, top: str) -> bool:
    """True only for a readable positive dollar figure not above `top`."""
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        return False
    v = _dec(raw)
    return v is not None and v.is_finite() and ZERO < v <= D(top)


def independent_limits_fault(env: Mapping[str, str], table: Any
                             ) -> Optional[str]:
    """ARMING ONLY, mode selected. None, or why the limits this set would
    run under are not the pinned stage's: the table on the service, the
    copy in each owner document, each document's own dollar figures and
    the service's own limit settings."""
    pin = INDEPENDENT_STAGE_TABLE
    if not isinstance(table, dict):
        return "INDEPENDENT_PARAMS_NOT_PINNED:stage_limits:UNREADABLE"
    for k in sorted(set(table) | set(pin)):
        if k not in table or k not in pin or type(table[k]) is not str \
                or table[k] != pin[k]:
            return "INDEPENDENT_PARAMS_NOT_PINNED:stage_limits:" + k
    for name, key in INDEPENDENT_ENV_LIMITS:
        # unset or blank is not a looser limit: the executor's reader
        # then keeps its default of 0, which refuses. Anything else must
        # be a readable figure not above the pinned one.
        if str(env.get(name) or "").strip() and not _independent_within(
                env.get(name), pin[key]):
            return "INDEPENDENT_PARAMS_NOT_PINNED:" + name
    raw = env.get(INDEPENDENT_PROFILE_ENV)
    if raw is not None and str(raw).strip():
        try:
            prof = json.loads(raw)
        except (ValueError, TypeError):
            prof = None
        if not isinstance(prof, dict) or not prof \
                or set(prof) - set(INDEPENDENT_PROFILE_KEYS) \
                or any(not _independent_within(v, pin[k])
                       for k, v in prof.items()):
            return "INDEPENDENT_PARAMS_NOT_PINNED:" + INDEPENDENT_PROFILE_ENV
    docs = {}
    for name in INDEPENDENT_LIMIT_DOCS:
        try:
            docs[name] = json.loads(env.get(name) or "null")
        except (ValueError, TypeError):
            docs[name] = None
        if not isinstance(docs[name], dict):
            return "INDEPENDENT_GRANT_NOT_PINNED:%s:UNREADABLE" % name
        got = docs[name].get("size_stage_limits")
        if name in INDEPENDENT_TABLE_OPTIONAL_DOCS \
                and "size_stage_limits" not in docs[name]:
            continue
        if not isinstance(got, dict) or set(got) != set(pin) or any(
                type(got[k]) is not str or got[k] != v for k, v in pin.items()):
            return "INDEPENDENT_GRANT_NOT_PINNED:%s:stage_limits" % name
    for name, field, key in INDEPENDENT_DOC_FIGURES:
        if not _independent_within(docs[name].get(field), pin[key]):
            return "INDEPENDENT_GRANT_NOT_PINNED:%s:%s" % (name, field)
    return None


#: THE WHOLE SEED CONFIGURATION IS PINNED: the keys the package tool writes
#: for this mode and no other. A key outside them (seed_max_pair, min_qty,
#: maker_fee_per_share, ...) changes what the lane does and is refused at
#: arming, tighter or not: the approval states one behaviour.
INDEPENDENT_SEED_KEYS = frozenset((
    "independent_v1", "phased", "retain_frac", "max_imbalance_shares",
    "seed_until_s", "late_from_s", "last_add_s", "complete_until_s", "swing",
    "seed_downside_usd", "seed_qty", "add_qty"))


def independent_effective(env: Mapping[str, str], cfg: Mapping[str, Any]
                          ) -> Dict[str, Any]:
    """What this configuration would actually run, in the shape of
    INDEPENDENT_BOUNDS (a value that cannot be stated is the text
    "UNREADABLE", which equals no pinned value)."""
    from src import l5_btc5m_winwin_seed as WW
    from src import l5_btc5m_inventory_first as IF

    def usd(v):
        try:
            return str(v.quantize(D("0.01"))) if v == v.quantize(D("0.01")) else str(v)
        except Exception:                                      # noqa: BLE001
            return "UNREADABLE"

    def sec(*vals):
        try:
            return (int(vals[0]) if all(v == vals[0] for v in vals)
                    and vals[0] == int(vals[0]) else "UNREADABLE")
        except Exception:                                      # noqa: BLE001
            return "UNREADABLE"
    oq = WW.open_qty(env)
    add, seed = ((oq, oq) if oq not in (None, WW.INVALID)
                 else (cfg.get("add_qty"), cfg.get("seed_qty")))
    cap = inventory_first_window_cap(env)
    try:
        table = json.loads(env.get("L5_BTC5M_STAGE_LIMITS") or "null")
    except (ValueError, TypeError):
        table = None
    return {
        "policy": INDEPENDENT_POLICY if cfg.get("independent_v1") is True else "UNREADABLE",
        "stage": table.get("stage") if isinstance(table, Mapping) else "UNREADABLE",
        "maker_only": True,
        "clip": usd(add) if add == seed and WW.open_qty_strict(env) else "UNREADABLE",
        "late_clip": usd(min(add, IF.IND_LATE_CLIP)) if isinstance(add, D) else "UNREADABLE",
        "late_clip_from_s": int(IF.IND_LATE_CLIP_FROM_S),
        "max_imbalance_shares": usd(cfg.get("max_imbalance_shares")),
        "modeled_downside_usd": usd(cfg.get("seed_downside_usd")),
        "retain_frac": usd(cfg.get("retain_frac")),
        "swing": usd(cfg.get("swing")),
        "last_new_risk_s": sec(cfg.get("last_add_s"), cfg.get("late_from_s"),
                               cfg.get("seed_until_s")),
        "stop_s": sec(cfg.get("complete_until_s")),
        "risk_sends_per_window": cap if cap is not None else "UNREADABLE",
        "total_sends_per_window": (cap + CYCLE_REDUCING_SEND_BUDGET
                                   if cap is not None else "UNREADABLE"),
        "presend_aborts_per_class_per_window": WINDOW_ABORT_LIMIT}


def independent_grant_fault(env: Mapping[str, str], cfg: Mapping[str, Any],
                            require: bool = False) -> Optional[str]:
    """ARMING ONLY. None, or why the grant documents and the configuration
    do not state the same independent-accumulation mode.

    With `independent_v1` selected: the effective parameters must equal
    INDEPENDENT_BOUNDS exactly (a looser value is refused here, not merely
    clamped by the planner), and both grant documents must carry exactly
    that under INDEPENDENT_FIELD. Without it: a document that carries the
    field, or the independent stage table, is refused -- an approval of
    this mode never runs another decider.

    THE PIN IS REQUIRED WHENEVER THE MODE IS SELECTED, with or without a
    stage table: a legacy inventory-first approval (stage 0.5x3, documents
    silent on this mode) does not arm INDEPENDENT_V1 because the seed
    parameters and an opening quantity were changed on the service, and a
    bare set (the mode selected, NO stage table, the field in no document)
    does not arm it either -- its stage is unreadable, which equals no
    pinned value. The seed parameters themselves must carry exactly
    INDEPENDENT_SEED_KEYS.

    THE STAGE IS PINNED BY ITS FIGURES, not only by its label
    (`independent_limits_fault`): the table on the service and the copy in
    every owner document must equal INDEPENDENT_STAGE_TABLE, and no
    document figure or service limit setting may exceed it. A table of
    2.00 / 0.80 / 1.00 still labelled "0.1x3" is refused.

    `require` is kept for the package tool's call and changes nothing: the
    lane's own arming is as strict as the package tool. Evaluation that is
    not an arming (`inventory_first_fault(env)`, shadow) does not come
    here."""
    docs = {}
    for key in FIRST_CHECK_DOCS:
        try:
            docs[key] = json.loads(env.get(key) or "null")
        except (ValueError, TypeError):
            docs[key] = None
    try:
        table = json.loads(env.get("L5_BTC5M_STAGE_LIMITS") or "null")
    except (ValueError, TypeError):
        table = None
    staged = isinstance(table, Mapping) and table.get("stage") == INDEPENDENT_STAGE
    stated = any(isinstance(d, Mapping) and INDEPENDENT_FIELD in d
                 for d in docs.values())
    if cfg.get("independent_v1") is not True:
        if staged or stated:
            return "INDEPENDENT_GRANT_WITHOUT_MODE"
        return None
    try:
        _seed = json.loads(env.get("L5_BTC5M_WINWIN_SEED_PARAMS") or "null")
    except (ValueError, TypeError):
        _seed = None
    if not isinstance(_seed, dict) or set(_seed) != INDEPENDENT_SEED_KEYS:
        _odd = sorted(set(_seed) ^ INDEPENDENT_SEED_KEYS) if isinstance(
            _seed, dict) else ["UNREADABLE"]
        return "INDEPENDENT_PARAMS_NOT_PINNED:seed_key:" + str(_odd[0])
    if type(_seed.get("phased")) is not int or _seed.get("phased") != 2:
        return "INDEPENDENT_PARAMS_NOT_PINNED:seed_key:phased"
    for _k in ("seed_qty", "add_qty"):
        # the executor overwrites both with the strict opening quantity;
        # the approval still states one value for each: the pinned clip
        _q = _seed.get(_k)
        if type(_q) not in (int, float) or _dec(_q) != D(INDEPENDENT_BOUNDS["clip"]):
            return "INDEPENDENT_PARAMS_NOT_PINNED:seed_key:" + _k
    eff = independent_effective(env, cfg)
    for k, v in INDEPENDENT_BOUNDS.items():
        if type(eff.get(k)) is not type(v) or eff.get(k) != v:
            return "INDEPENDENT_PARAMS_NOT_PINNED:" + k
    for key in FIRST_CHECK_DOCS:
        got = docs[key].get(INDEPENDENT_FIELD) if isinstance(docs[key], Mapping) else None
        if (not isinstance(got, dict) or set(got) != set(INDEPENDENT_BOUNDS)
                or any(type(got[k]) is not type(v) or got[k] != v
                       for k, v in INDEPENDENT_BOUNDS.items())):
            return "INDEPENDENT_GRANT_NOT_PINNED:" + key
    return independent_limits_fault(env, table)


def inventory_first_fault(env: Optional[Mapping[str, str]] = None,
                          arming: bool = False) -> Optional[str]:
    """None, or the named reason this configuration may not run (or be
    armed) with the selector. None when the selector is absent or empty.

    `arming` adds the checks that belong to an arm set and not to a step:
    the standing envelope must not grant a taker."""
    env = os.environ if env is None else env
    raw = env.get(INVENTORY_FIRST_ENV)
    if raw is None or raw == "":
        return None
    bad = INVENTORY_FIRST_INVALID + ":"
    if raw != "ON":
        return bad + "VALUE_NOT_EXACTLY_ON"
    from src import l5_btc5m_winwin_seed as WW
    if env.get("L5_BTC5M_WINWIN_SEED") != "ON":
        return bad + "WINWIN_SEED_OFF"
    cfg = WW.config(env)
    if cfg == WW.INVALID or not isinstance(cfg, dict):
        return bad + "SEED_PARAMS_INVALID"
    if WW.two_sided(cfg):
        return bad + "TWO_SIDED_OPEN"
    if cfg.get("mode") != "PCT" or cfg.get("retain_frac") < D("0.5"):
        return bad + "RETENTION_BELOW_HALF"
    if (env.get(WW_OPEN_TAKER_ENV) or "").strip() not in _IF_INACTIVE:
        return bad + "WW_OPEN_TAKER"
    if (env.get(TAKER_COMPLETION_ENV) or "").strip() not in _IF_INACTIVE:
        return bad + "TAKER_COMPLETION"
    if (env.get(RECOVERY_TAKER_ENV) or "").strip() not in _IF_INACTIVE:
        return bad + "RECOVERY_TAKER"
    if _MH().on(env):
        return bad + "MAKER_HYBRID_ON"
    if _TO().on(env) or (env.get(_TO().ENV) or "").strip() not in _IF_INACTIVE:
        return bad + "TAKER_OPEN"
    if simple_rules_on(env):
        return bad + "SIMPLE_RULES"
    for k in ("L5_BTC5M_PROFIT_ACCUM", "L5_BTC5M_PROFIT_ABC"):
        if (env.get(k) or "").strip() not in _IF_INACTIVE:
            return bad + "PROFIT_ACCUM"
    if not presend_refresh_on(env):
        #: every send is judged on the re-read made just before the POST
        return bad + "NO_PRESEND_REREAD"
    if WW.lot_complement_ceiling(env) == WW.INVALID:
        return bad + "LOT_COMPLEMENT_CEILING_UNREADABLE"
    if WW.open_qty(env) == WW.INVALID:
        return bad + "OPEN_QTY_UNREADABLE"
    inert = inventory_first_not_honoured(env)
    if inert:
        return bad + "NOT_HONOURED:" + inert[0]
    for k in _IF_EXACT_ON:
        v = str(env.get(k) if env.get(k) is not None else "").strip()
        if v not in _IF_INACTIVE and env.get(k) != "ON":
            return bad + "NOT_EXACTLY_ON:" + k
    if (env.get("L5_BTC5M_OPEN_FAST_HISTORY") == "ON"
            and env.get("L5_BTC5M_OPEN_FAST_PAIR") != "ON"):
        return bad + "OPEN_FAST_HISTORY_WITHOUT_OPEN_FAST_PAIR"
    _bf = inventory_first_budget_fault(env)
    if _bf is not None:
        return bad + _bf
    if inventory_first_window_cap(env) is None:
        return bad + "WINDOW_ORDER_CAP_NOT_1_TO_%d" % (
            INVENTORY_FIRST_MAX_WINDOW_ORDERS)
    if arming:
        try:
            doc = json.loads(env.get("L5_PERSISTENT_ENVELOPE") or "{}")
        except Exception:                                      # noqa: BLE001
            doc = None
        if not isinstance(doc, Mapping):
            return bad + "ENVELOPE_UNREADABLE"
        if (doc.get("taker_allowed") is not False and doc) or (
                isinstance(doc.get("scope"), Mapping)
                and doc["scope"].get("taker_allowed") is True):
            return bad + "TAKER_ALLOWED_IN_ENVELOPE"
        _ig = independent_grant_fault(env, cfg)
        if _ig is not None:
            return bad + _ig
    return None


def inventory_first_doc(env: Optional[Mapping[str, str]] = None
                        ) -> Dict[str, Any]:
    """The effective settings of the mode (reporting only)."""
    env = os.environ if env is None else env
    from src import l5_btc5m_winwin_seed as WW
    from src import l5_btc5m_inventory_first as IF
    out: Dict[str, Any] = {"on": inventory_first_on(env),
                           "fault": inventory_first_fault(env),
                           "arming_fault": inventory_first_fault(env, True)}
    try:
        cfg = WW.config(env)
        lot = WW.lot_complement_ceiling(env)
        if isinstance(cfg, dict):
            c = IF.complement_ceiling(cfg, None if lot in (None, WW.INVALID)
                                      else lot)
            oq = WW.open_qty(env)
            out.update(
                complement_ceiling=None if c is None else str(c),
                seed_max_pair=str(cfg["seed_max_pair"]),
                lot_complement_ceiling=None if lot is None else str(lot),
                completion_cap_max=str(WW.COMPLETION_CAP_MAX),
                clip_qty=str(cfg["add_qty"] if oq in (None, WW.INVALID)
                             else oq),
                open_qty=None if oq in (None, WW.INVALID) else str(oq),
                open_qty_strict=WW.open_qty_strict(env),
                retain_frac=str(cfg["retain_frac"]),
                seed_until_s=str(cfg["seed_until_s"]),
                late_from_s=str(cfg["late_from_s"]),
                complete_until_s=str(cfg["complete_until_s"]),
                swing=str(cfg["swing"]),
                keep_valid_resting_ticks=WW.keep_valid_resting_ticks(env),
                presend_reread=presend_refresh_on(env),
                not_honoured=inventory_first_not_honoured(env))
    except Exception as exc:                                   # noqa: BLE001
        out["error"] = type(exc).__name__
    return out


def simple_rules_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return env.get(SIMPLE_RULES_ENV) == "ON"


def _SR() -> Any:
    from src import l5_btc5m_simple_rules as _m
    return _m


def simple_rules_fault(dcfg: Any) -> Optional[str]:
    """Why the selector cannot own the set step in this configuration, or
    None. A named fault fails closed: no proposal, no placement."""
    if _MH().on():
        return SIMPLE_RULES_INVALID + ":MAKER_HYBRID_ON"
    from src import l5_btc5m_base2 as B2
    if B2.on():
        return SIMPLE_RULES_INVALID + ":BASE2_ON"
    if not isinstance(dcfg, Mapping):
        return SIMPLE_RULES_INVALID + ":NO_RETENTION_CONFIG"
    if dcfg.get("retention") != "STRICT" or dcfg.get("retain_frac") != D("0.5"):
        return SIMPLE_RULES_INVALID + ":RETENTION_NOT_STRICT_HALF"
    if not presend_refresh_on():
        #: the bound is enforced on the re-read made just before each POST
        #: (`simple_rules_send_fault`): without that re-read nothing is sent
        return SIMPLE_RULES_INVALID + ":NO_PRESEND_REREAD"
    return None


def simple_rules_rested(r: Mapping[str, Any],
                        now: Optional[dt.datetime]) -> Optional[float]:
    """Seconds since the VENUE says this order entered its book, or None.

    The time is the venue's own (`insertTime`, else `createTime`) as the
    last signed read of the order returned it and `venue_evidence` kept it.
    None until such a read has shown the acknowledged order working (so
    never in the step that sent it), and for any row that is not a plain
    working order. Venue clock against ours: a time ahead of `now` reads
    as 0.

    A working order whose venue row states no time falls back to
    `created_at`, which is written before the send and so can only
    overstate the rest: the order is then looked at no later than the rule
    asks, never left unexamined (an order nobody may examine could rest
    far behind the bid for the whole window)."""
    ev = r.get("venue_evidence")
    if (now is None or r.get("state") != LIVE or not r.get("venue_order_id")
            or r.get("cancel_requested") or not isinstance(ev, Mapping)
            or r.get("venue_state") not in ("ORDER_STATE_NEW",
                                            "ORDER_STATE_PARTIALLY_FILLED")):
        return None
    made = (_parse_utc(_first(ev, ("insertTime", "createTime")))
            or _parse_utc(r.get("created_at")))
    if made is None:
        return None
    return max(0.0, (now - made).total_seconds())


def simple_rules_book(book: Any, now: Optional[dt.datetime],
                      checked: Optional[dt.datetime]) -> Optional[Dict[str, Any]]:
    """The step's book for the simple-rules proposer, or None.

    None unless the book is proven fresh by the test this step already
    applies before it keeps an opening bid: a readable two-sided quote, a
    known age, and that age plus the time the step has spent since the
    runner checked the snapshot within min(AUTH_PRICING_MAX_STREAM_AGE_S,
    Params.stale_book_s). Without a fresh book the proposer sends nothing
    and cancels nothing: a distance to a bid that may have moved is not
    known. Read-only; no new limit."""
    from src import l5_btc5m_winwin_seed as WW
    from src import l5_live_safety as _SAFE
    if not isinstance(book, Mapping) or WW.bid_of("UP", dict(book)) is None:
        return None
    age = _dec(book.get("age_s"))
    if (age is None or age < ZERO or now is None or checked is None
            or checked < now):
        return None
    limit = min(_SAFE.AUTH_PRICING_MAX_STREAM_AGE_S, WW.wholepos_stale_s())
    if age + D(str((checked - now).total_seconds())) > limit:
        return None
    return dict(book)


def simple_rules_inputs(mine: List[Any], fee: Any, cfg: Mapping[str, Any],
                        recovery: Any, market: str,
                        now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """The inputs the simple-rules proposer takes beyond the ones every
    proposer gets. Read-only.

    rested         per resting order of this mode (cancel not requested),
                   in the order of `mine`: `simple_rules_rested`

    inflight       this mode's orders whose cancel is requested and not yet
                   confirmed (they are in neither `pending` nor `own`)
    open_qty       the configured opening quantity: L5_BTC5M_OPEN_QTY when
                   set and readable, the seed's add_qty when unset, None
                   (nothing new is proposed) when unreadable
    recovery_open  this step's opening taker recovery evaluation for this
                   market has not handed the window over
    """
    from src import l5_btc5m_winwin_seed as WW
    fee = _dec(fee) or ZERO
    inflight = []
    for _c, r in mine:
        left = (_dec(r.get("qty")) or ZERO) - (_dec(r.get("filled_qty")) or ZERO)
        if r.get("cancel_requested") and _dec(r.get("price")) is not None and left > ZERO:
            inflight.append((r.get("side"), left, _dec(r.get("price")), left * fee))
    oq = WW.open_qty()
    fb = recovery[1] if (isinstance(recovery, tuple) and len(recovery) == 2
                         and recovery[0] == market) else None
    oc = fb.get("outcome") if isinstance(fb, Mapping) else None
    return {"inflight": inflight,
            "rested": [simple_rules_rested(r, now) for _c, r in mine
                       if not r.get("cancel_requested")],
            "open_qty": cfg["add_qty"] if oq is None else None if oq == WW.INVALID else oq,
            #: a REFUSED recovery counts as open: a grant can appear later in
            #: the window, and a rung must not stand between it and the opening
            "recovery_open": isinstance(fb, Mapping) and not (
                str(oc).startswith("HANDED_OVER:") or oc in ("NO_OPENING", "FLAT", "BALANCED"))}


#: SIMPLE RULES, THE FINAL SEND BOUNDARY (L5_BTC5M_SIMPLE_RULES=ON only).
#: The price that reaches the venue for a post-only BUY of the Win-Win set
#: must be exactly one tick under the same-side bid of the re-read made just
#: before the POST. The pre-send touch tolerance (PRESEND_TOL_ENV) is not
#: applied: a bid that moved at all since the decision, a re-read that is
#: missing, unverified or stale, or a price that is not that bid less one
#: tick, aborts the send through the existing pre-send abort (row closed,
#: nothing sent, reservation released by the ledger sync). The claimed body
#: is never re-priced; the next step proposes afresh. Without the pre-send
#: reader (L5_BTC5M_PRESEND_BOOK_REFRESH not ON) every such send aborts.
SIMPLE_RULES_SEND_WHY = "PRESEND_NOT_ONE_TICK_UNDER_BID"
SIMPLE_RULES_SEND_BOUND = "BID_MINUS_ONE_TICK"


def simple_rules_send_gate(intent: Mapping[str, Any]) -> bool:
    """This order is held to the simple rules' bound at its send."""
    if not simple_rules_on():
        return False
    from src import l5_btc5m_winwin_seed as WW
    return (intent.get("post_only") is True and intent.get("action") == "BUY"
            and intent.get("reason") == WW.REASON)


def simple_rules_send_fault(side: Any, price: Any, decision_book: Any,
                            fresh: Any) -> Optional[Dict[str, Any]]:
    """None (send) or why not: the exact pre-send rule (no tolerance), then
    price == fresh own-side bid - one tick. Pure."""
    fault = presend_book_fault(side, price, decision_book, fresh)
    if fault is None:
        fb = _own_side_bid_ask(side, fresh.get("bid"), fresh.get("ask"))[0]
        px = _dec(price)
        if fb is None or px is None or px != fb - PRESEND_TICK:
            fault = {"why": SIMPLE_RULES_SEND_WHY, "price": _s(px),
                     "own_bid_now": _s(fb)}
    return None if fault is None else dict(fault, bound=SIMPLE_RULES_SEND_BOUND)


def blocked_open_experiments(env: Mapping[str, str]) -> Tuple[str, ...]:
    """A live configuration may only omit, clear or explicitly disable
    research switches. Report names only. Never infer a grant from syntax.
    """
    return tuple(key for key in OPEN_EXPERIMENTS
                 if key in env and env[key] not in ("", "OFF"))



def rebound_ok(plan, elapsed, ticks, age):
    """Missing bid has fallen from the first-fill reference. Only a
    whole-gap plan with conservative, unrounded charge qualifies."""
    if not plan.get("ok") or type(ticks) is not int or ticks > -2:
        return False
    q, gap, charge, elapsed, age = map(_dec, (
        plan.get("qty"), plan.get("gap"), plan.get("charge_usd"), elapsed, age))
    return (None not in (q, gap, charge, elapsed, age) and q == gap and q > ZERO
            and elapsed >= 10 and ZERO <= age <= D(str(TAKER_BOOK_MAX_AGE_S))
            and ZERO <= charge <= min(D("0.04"), q * D("0.06")))


def screen_rungs(orders, qty, cost, book, ceiling, fee, max_age):
    """Veto only. One rung from profitable balanced holdings, requiring
    room at the opposite maker bid. The bid is not an executable hedge.
    Never filter the completion, the opening or a balanced loss repair."""
    from src import l5_btc5m_winwin_seed as WW
    if min(qty.values()) <= sum(cost.values()):
        return orders, []
    kept, dropped = [], []
    used = False
    age = _dec(book.get("age_s")) if isinstance(book, dict) else None
    ceiling, fee, max_age = map(_dec, (ceiling, fee, max_age))
    for w in orders:
        if (w.get("kind") != "LADDER_RUNG"
                or qty[w["side"]] < max(qty.values())):
            kept.append(w)
            continue
        px = _dec(w.get("price"))
        opposite = WW.bid_of("DOWN" if w["side"] == "UP" else "UP", book)
        if qty["UP"] != qty["DOWN"]:
            # Never remove a light-side buy already capped by Finish Gap.
            reason = "FINISH_FIRST"
        elif used:
            reason = "ONE_RUNG"
        elif (None in (px, opposite, ceiling, age, fee, max_age)
              or fee < ZERO or not ZERO <= age <= max_age or not ZERO < ceiling < 1):
            reason = "NO_FRESH_REFERENCE"
        elif px + opposite + 2 * fee > ceiling:
            reason = "ABOVE_LOT_CEILING"
        else:
            used = True
            kept.append(w)
            continue
        dropped.append(dict(side=w["side"], price=str(px), why=reason))
    return kept, dropped


def open_room_shrink_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(OPEN_ROOM_SHRINK_ENV) or "") == "ON"


def open_room_shrink_legs(legs: Any, detail: Any) -> Optional[List[Dict[str, Any]]]:
    """A FLAT two-sided opening refused only by worst-case loss room: the
    same legs at one smaller EQUAL quantity, scaled by room / worst case
    (with a 2% margin), floored to the 0.01 grid. None when unreadable, not
    two equal legs, or below 0.01. Pure: the caller re-runs every check."""
    try:
        legs = list(legs or ())
        if len(legs) != 2 or len({w["side"] for w in legs}) != 2:
            return None
        q = {_dec(w["qty"]) for w in legs}
        if len(q) != 1 or None in q:
            return None
        q0 = q.pop()
        worst = _dec((detail or {}).get("worst_case_loss_usd"))
        room = _dec((detail or {}).get("loss_room_usd"))
        if worst is None or room is None or worst <= 0 or room <= 0 \
                or q0 <= 0:
            return None
        nq = (q0 * room * OPEN_ROOM_SHRINK_MARGIN / worst
              / MIN_QTY).to_integral_value(rounding="ROUND_FLOOR") * MIN_QTY
        if nq < MIN_QTY or nq >= q0:
            return None
        return [dict(w, qty=nq, room_shrink=True) for w in legs]
    except Exception:                                          # noqa: BLE001
        return None


def raced_fill_recovery_on(
        env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(RACED_FILL_RECOVERY_ENV) or "") == "ON"


def opening_placed_t0(market: Any, rows: Any, opening: Any):
    """(t0, None) or (None, reason): the window-relative placement time of
    the earliest opening order, from its durable ledger row. Pure."""
    ws = HX.slug_window_start(market)
    if ws is None:
        return None, "WINDOW_START_UNREADABLE"
    ts = []
    for c_, r in rows:
        if c_ not in opening:
            continue
        st = r.get("state")
        if st == UNCERTAIN:
            return None, "OPENING_ORDER_UNCERTAIN"
        if not r.get("venue_order_id"):
            if st == CANCELLED and (_dec(r.get("filled_qty")) or ZERO) <= 0:
                continue        # a refused/never-live submission
            return None, "OPENING_ORDER_UNACKNOWLEDGED"
        made = _parse_utc(r.get("created_at"))
        if made is None:
            return None, "PLACEMENT_TIME_MISSING"
        x = D(str((made - ws).total_seconds()))
        if x < 0 or x > 300:
            return None, "PLACEMENT_TIME_OUT_OF_WINDOW"
        ts.append(x)
    if not ts:
        return None, "PLACEMENT_TIME_MISSING"
    return min(ts).quantize(D("0.1")), None


def open_sibling_resync_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(OPEN_SIBLING_RESYNC_ENV) or "").strip() == "ON"


#: OPENING PARTIAL-FILL QUEUE PRESERVATION (default OFF; exact "ON").
#: After a PARTIAL fill of one opening leg (the heavy side) the proposer
#: sizes the light side to the gap and withholds the heavy side, and the
#: set step keeps a resting order only when its remainder is <= the wanted
#: quantity -- so the light leg (remainder > gap) and the heavy remainder
#: were both cancelled and the light leg re-placed at gap size, at the back
#: of the queue. With L5_BTC5M_OPEN_KEEP_PARTIAL=ON, while the opening is
#: not yet established (OPENING / OPENING_RECOVERY) and ALL of
#: `open_keep_partial` holds, both opening rows stay where they are:
#:   - the light opening row rests at exactly the side and price the
#:     proposer wants now (a re-price still withdraws, as before);
#:   - filled + outstanding quantities are EQUAL across the two sides, so
#:     the two remainders can only finish the opening as it was placed;
#:   - neither side can exceed the quantity the opening was placed with;
#:   - the ACTUAL outstanding set (every other order + both remainders at
#:     their real sizes) passes the same subset-risk and reserve checks a
#:     wanted set passes.
#: Anything else -- a risk or reserve breach, a re-price, a withdrawn
#: sibling, unequal totals -- is the unchanged behaviour (withdraw by exact
#: id, re-propose at the gap). No price, size, limit, permission, cutoff or
#: taker term is derived from it; nothing new is ever placed by it. The
#: taker recovery (`_mh_fallback_step`) withdraws the heavy remainder
#: together with the light leg before it crosses, and sizes the crossing
#: to the gap re-read after both cancels are confirmed terminal.
OPEN_KEEP_PARTIAL_ENV = "L5_BTC5M_OPEN_KEEP_PARTIAL"
KP_OPENING, KP_RECOVERY = "OPENING", "OPENING_RECOVERY"


def open_keep_partial_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(OPEN_KEEP_PARTIAL_ENV) or "").strip() == "ON"


#: RESERVATION GROSS/LOSS SPLIT (default OFF; ON only when exactly "ON";
#: effective only in the SIZE-SCALED stage). (a) `_place` bounds the shared
#: reservation (gross outlay) by the GROSS caps only (`_recovery_gross_cap`:
#: stage ceiling, envelope max_aggregate_usd, account cap); loss is bounded
#: by the existing worst-case checks (`_scaled_loss_fault`, envelope
#: `may_submit`). (b) A recovery cross that REPLACES light-side resting
#: orders withdrawn by exact id counts max(their hold, the replacement)
#: rather than the sum while they may still fill, and nothing is posted
#: until they are confirmed terminal and the reservation is re-synced to
#: the ledger; the cross is then checked on the real aggregate.
FB_PROTECT_PCT_ENV = "L5_BTC5M_FB_PROTECT_PCT"
FB_LOCKIN_RECHECK_ENV = "L5_BTC5M_FB_LOCKIN_RECHECK"
FB_TIMED_LOCKIN_ENV = "L5_BTC5M_FB_TIMED_LOCKIN"
RESV_GROSS_LOSS_SPLIT_ENV = "L5_BTC5M_RESV_GROSS_LOSS_SPLIT"


def resv_gross_loss_split_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(RESV_GROSS_LOSS_SPLIT_ENV) or "") == "ON"


def _timed_lockin_ok(plan, book, light, elapsed, *, ceiling=None):
    """Additional trigger only. Full 0.50 gap at the authenticated offer,
    no slip, max $0.005 all-in loss using the higher of exact and booked
    fees. Re-run on the reconciled inventory and book after withdrawal.
    """
    if (not isinstance(plan, Mapping) or plan.get("ok") is not True
            or not isinstance(book, Mapping) or book.get("price_source") != "AUTH_WS"
            or plan.get("side") != light or light not in C.SIDES):
        return False
    qty, gap, avg, limit, fee, exact, loss = (
        _dec(plan.get(k)) for k in ("qty", "gap", "heavy_avg", "limit", "fee",
                                     "fee_exact", "marginal_loss_usd"))
    b, a, nb, na, age = (_dec(book.get(k)) for k in (
        "bid", "ask", "bid_shares", "ask_shares", "age_s"))
    age_fill = _dec(elapsed)
    if None in (qty, gap, avg, limit, fee, exact, loss, b, a, nb, na, age, age_fill):
        return False
    return (12 <= age_fill < 30 and ZERO <= age <= D(str(TAKER_BOOK_MAX_AGE_S))
            and ZERO < b < a < 1 and b == _dec(book.get("auth_bid"))
            and a == _dec(book.get("auth_ask")) and min(na, nb) > ZERO
            and qty == gap == D("0.50") and ZERO < avg < 1
            and (na if light == C.UP else nb) * TAKER_DEPTH_HAIRCUT >= qty
            and limit == (a if light == C.UP else D(1) - b)
            and (ceiling is None or limit <= ceiling)
            and min(fee, exact) >= ZERO
            and loss == qty * (avg + limit - 1) + max(fee, exact)
            and loss <= CENT * qty)


def open_keep_partial(mine: Any, want: Any, qty: Any, pend: Any, state: Any,
                      intended: Any, risk_fn: Any
                      ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """({client id: the wanted leg it stands for, or None for the heavy
    remainder}, trace). Empty = nothing is kept by this rule (the set step's
    own rules decide, unchanged). Pure; `risk_fn([(side, qty, price)])` ->
    (ok, why) judges the ACTUAL outstanding remainders. Any error: empty."""
    try:
        if state not in (KP_OPENING, KP_RECOVERY):
            return {}, None
        rows: Dict[str, List[Any]] = {}
        for c, r in (mine or ()):
            if not r.get("open_pair") or r.get("cancel_requested"):
                continue
            rem = (_dec(r.get("qty")) or ZERO) - (_dec(r.get("filled_qty"))
                                                  or ZERO)
            px = _dec(r.get("price"))
            if rem <= 0 or px is None or r.get("side") not in C.SIDES:
                continue
            rows.setdefault(r["side"], []).append((c, rem, px))
        if not rows:
            return {}, None
        q = {s_: _dec((qty or {}).get(s_)) or ZERO for s_ in C.SIDES}
        tr: Dict[str, Any] = {"state": state}
        if q[C.UP] == q[C.DOWN]:
            tr["why"] = "NO_GAP"
            return {}, tr
        hv = C.UP if q[C.UP] > q[C.DOWN] else C.DOWN
        lt = C.DOWN if hv == C.UP else C.UP
        tr.update(heavy=hv, light=lt, gap=_s(q[hv] - q[lt]))
        if any(len(v) != 1 for v in rows.values()) or lt not in rows \
                or hv not in rows:
            #: (no heavy remainder: an oversize light leg alone could only
            #: over-complete the gap -- unchanged behaviour)
            tr["why"] = "NOT_ONE_OPENING_ROW_PER_SIDE"
            return {}, tr
        (lc, lrem, lpx), (hc, hrem, hpx) = rows[lt][0], rows[hv][0]
        w = next((w_ for w_ in (want or ()) if w_.get("side") == lt
                  and _dec(w_.get("price")) == lpx), None)
        if w is None:
            tr["why"] = "LIGHT_NOT_WANTED_AT_RESTING_PRICE"
            return {}, tr
        if any(w_.get("side") == hv for w_ in (want or ())):
            tr["why"] = "HEAVY_SIDE_WANTED"
            return {}, tr
        tot = {lt: q[lt] + lrem, hv: q[hv] + hrem}
        for p_ in (pend or ()):
            if p_[0] in tot:
                tot[p_[0]] += _dec(p_[1]) or ZERO
        tr["totals"] = {s_: _s(tot[s_]) for s_ in C.SIDES}
        if tot[C.UP] != tot[C.DOWN]:
            tr["why"] = "TOTALS_UNEQUAL"
            return {}, tr
        cap = _dec(intended)
        tr["opening_qty"] = None if cap is None else _s(cap)
        if cap is None or tot[C.UP] > cap:
            tr["why"] = "ABOVE_OPENING_QTY"
            return {}, tr
        ok, why = risk_fn([(lt, lrem, lpx), (hv, hrem, hpx)])
        if not ok:
            tr["why"] = "RISK_RECHECK_REFUSED"
            tr["risk"] = why
            return {}, tr
        tr.update(why="OK", kept={lt: _s(lrem), hv: _s(hrem)},
                  wanted_light_qty=_s(_dec(w.get("qty")) or ZERO))
        return {lc: w, hc: None}, tr
    except Exception as exc:                                   # noqa: BLE001
        return {}, {"why": "ERROR:%s" % type(exc).__name__}


def open_sibling_stale(mine: Any, want: Any, rows: Any, st_: Any,
                       book: Any = None) -> Optional[Dict[str, Any]]:
    """The resting sibling to withdraw, or None. Pure.

    ALL must hold: state readable and flat (no UP/DOWN quantity, no fill);
    exactly one resting order of ours (unfilled, not cancel-requested) on
    side S; the wanted set has a leg on the other side O and none of ours
    rests on O; our most recent order on O in `rows` ended unfilled
    (REJECTED by the venue or CANCELLED); and the S order was priced on a
    book (its ledger `priced_on`, recorded only with this flag on) whose
    S-side best bid differs from the current step `book`'s -- i.e. the O leg
    is about to be re-placed on a book the resting S leg was not priced on.
    No recorded `priced_on`, or an unreadable book: None (no change)."""
    try:
        if not isinstance(st_, Mapping) or not st_.get("ok"):
            return None
        q = st_.get("qty") or {}
        if any((_dec(q.get(s_)) or ZERO) != ZERO for s_ in C.SIDES):
            return None
        if st_.get("fills"):
            return None
        rest = [(c, r) for c, r in (mine or ())
                if not r.get("cancel_requested")]
        if len(rest) != 1 or len(list(mine or ())) != 1:
            return None
        coid, r = rest[0]
        if (_dec(r.get("filled_qty")) or ZERO) != ZERO:
            return None
        s_side = r.get("side")
        o_side = C.DOWN if s_side == C.UP else C.UP if s_side == C.DOWN \
            else None
        if o_side is None:
            return None
        o_want = [w for w in (want or ()) if w.get("side") == o_side]
        if len(o_want) != 1:
            return None
        o_px = _dec(o_want[0].get("price"))
        prev = [x for x in (rows or ()) if isinstance(x, Mapping)
                and x.get("side") == o_side]
        if not prev or o_px is None:
            return None
        po = r.get("priced_on")
        if not isinstance(po, Mapping) or not isinstance(book, Mapping):
            return None
        b_then = _own_side_bid_ask(s_side, po.get("bid"), po.get("ask"))[0]
        b_now = _own_side_bid_ask(s_side, book.get("bid"), book.get("ask"))[0]
        if b_then is None or b_now is None or b_then == b_now:
            return None
        last = max(prev, key=lambda x: str(x.get("created_at") or ""))
        vs = str(last.get("venue_state") or "").upper()
        if not (last.get("state") == CANCELLED or "REJECTED" in vs):
            return None
        if (_dec(last.get("filled_qty")) or ZERO) != ZERO:
            return None
        lpx = _dec(last.get("price"))
        return {"withdraw": coid, "side": s_side, "resting_px": r.get("price"),
                "own_bid_when_priced": _s(b_then), "own_bid_now": _s(b_now),
                "sibling_side": o_side,
                "sibling_old_px": None if lpx is None else _s(lpx),
                "sibling_new_px": _s(o_px),
                "sibling_old_state": vs or last.get("state")}
    except Exception:                                          # noqa: BLE001
        return None


#: OPEN PAIR OR SKIP (exec correction v2, 2026-12-14; default OFF).
#: Live 16:20-16:35Z: the campaign room (cap minus the pending worst case of
#: unsettled one-sided windows) let only ONE opening leg reserve
#: (SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP on the other), and the
#: lone first leg was posted -- each such window opened one-sided, which in
#: turn shrank the room further (a cascade). With L5_BTC5M_OPEN_PAIR_OR_SKIP=ON,
#: while the window is FLAT (no inventory, no fill, no outstanding order of
#: ours in this market): (1) a two-leg opening set is pre-checked WHOLE
#: (`_winwin_set_precheck`: slots, the SAME shared-reservation cap `_place`
#: uses, subset risk and reserve on the full set) and if it fails NEITHER leg
#: is placed (no lone leg; re-proposed next step); (2) a single-leg opening
#: proposal is never placed; (3) if the first leg was placed and the second
#: was then refused, the first is withdrawn by exact id (an unconfirmed or
#: refused cancel keeps it OPEN and reserved, reconciled by exact id later,
#: exactly as the ATOMIC_SET rollback). After the opening, nothing changes:
#: asymmetric accumulation and completion are untouched. No limit changes.
OPEN_PAIR_OR_SKIP_ENV = "L5_BTC5M_OPEN_PAIR_OR_SKIP"
OPEN_PAIR_OR_SKIP_REASON = "OPEN_PAIR_OR_SKIP"


def open_pair_or_skip_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(OPEN_PAIR_OR_SKIP_ENV) or "").strip() == "ON"


#: OPEN PAIR PRE-VALIDATE (exec correction v3, 2026-12-14; default OFF;
#: effective only with OPEN_PAIR_OR_SKIP=ON). Live 19:05Z/19:10Z: with
#: SIMUL_OPEN off the two opening legs were claimed, checked and POSTed one
#: after the other, each with its own pre-send book check. Leg 1 passed and
#: was POSTed; leg 2 then failed PRESEND_BOOK_STALE; the pair-or-skip
#: rollback cancel of leg 1 came after it had already filled (1905z UP 0.5
#: @0.16 alone; 1910z UP 0.25 @0.15 alone). With
#: L5_BTC5M_OPEN_PAIR_PREVALIDATE=ON, at a FLAT opening every leg is first
#: claimed, reserved and written to the ledger WITHOUT a POST (the
#: SIMUL_OPEN deferral); then (1) if any leg could not be deferred, no leg
#: is sent (each deferred row is closed CANCELLED, never POSTed, its
#: reservation released by the ledger sync); (2) every leg's pre-send book
#: check runs before either POST, and if ANY leg fails, NO leg is sent; (3)
#: only then are the POSTs sent together; (4) if the venue accepts one leg
#: and refuses the other, or the other's POST is UNCERTAIN, the accepted leg
#: is withdrawn by exact id (a fill already done stays in inventory and is
#: managed as usual; an unconfirmed cancel keeps the row OPEN and reserved;
#: the UNCERTAIN row keeps its reservation and halts re-entry as always).
#: Nothing is ever re-sent from this path, so no order is duplicated. After
#: the opening nothing changes. No price, size or limit changes.
OPEN_PAIR_PREVALIDATE_ENV = "L5_BTC5M_OPEN_PAIR_PREVALIDATE"
OPEN_PAIR_UNSENT_REASON = "OPEN_PAIR_SIBLING_NOT_DEFERRED"
OPEN_PAIR_LINK_ENV = "L5_BTC5M_OPEN_PAIR_LINK_ON_SECOND"
OPEN_PAIR_ABORT_ENV = "L5_BTC5M_OPEN_PAIR_ABORT_ONCE"
OPEN_FAST_PAIR_ENV = "L5_BTC5M_OPEN_FAST_PAIR"
FIRST_RUNG_ENV = "L5_BTC5M_FIRST_RUNG_FALLBACK"
OPEN_FAST_HISTORY_ENV = "L5_BTC5M_OPEN_FAST_HISTORY"


def _fast_history_on() -> bool:
    return (STRATEGY == ORIGIN.BTC5M and os.getenv(OPEN_FAST_HISTORY_ENV) == "ON"
            and os.getenv(OPEN_FAST_PAIR_ENV) == "ON")


def _loss_comparison(ex: Any, market: str, now: Any, legs: Any) -> tuple:
    """Compute before/after on one fresh view per synchronous comparison.
    Never share a view between the pair precheck, either leg or reservation.
    Preserve the two calls for test doubles and non-BTC executors."""
    if (_fast_history_on() and type(ex) is Btc5mExecutor
            and "market_worst_loss" not in vars(ex)):
        before = []
        after = ex.market_worst_loss(market, now, legs, _before=before,
                                     fees=True)
        return after, before[0] if before else None
    kw = _worst_loss_kw(ex)
    return (ex.market_worst_loss(market, now, legs, **kw),
            ex.market_worst_loss(market, now, **kw))


def _worst_loss_kw(ex: Any) -> Dict[str, Any]:
    """{"fees": True} for an executor whose `market_worst_loss` is this
    module's own (it then counts fees paid and the worst fee of every
    working order); {} for a test double or another executor, called
    exactly as before."""
    own = getattr(type(ex), "market_worst_loss", None)
    if own is Btc5mExecutor.market_worst_loss \
            and "market_worst_loss" not in getattr(ex, "__dict__", {}):
        return {"fees": True}
    return {}


def risk_worst_loss(ex: Any, market: str, now: Any) -> Optional[Decimal]:
    """`market_worst_loss` as a LOSS LIMIT reads it: fees included."""
    return ex.market_worst_loss(market, now, **_worst_loss_kw(ex))


def _settlement_values(rec: Any, cache: Any) -> tuple:
    """Memoize only the parse of two exact JSON strings. Never cache an
    order, hold, campaign verdict or aggregate. Every call visits every
    settlement, even a historical one or one added after loading."""
    if type(rec) is not dict and not isinstance(rec, Mapping):
        return None, None
    ts, raw = rec.get("settled_at"), rec.get("settlement_pnl")
    if (cache is None or type(ts) is not str or type(raw) is not str
            or len(ts) > 64 or len(raw) > 64):
        return _parse_utc(ts), _dec(raw)
    key = (ts, raw)
    parsed = cache.get(key)
    if parsed is None:
        parsed = _parse_utc(ts), _dec(raw)
        if None not in parsed:
            if len(cache) >= 4096:
                cache.clear()
            cache[key] = parsed
    return parsed


class _LinkOnSecond(list):
    """A two-leg flat prevalidated dispatch. Never shared across attempts."""
    first_id: Optional[str] = None


class _FastOpeningPair(_LinkOnSecond):
    """Two immutable, individually authorized orders, one durable dispatch.

    Check both orders on one authenticated quote before preview. At the
    transport's final ORDER_CHECK, wait for BOTH previews and limiter slots,
    then check a new shared quote. Never mutate an order after its claim.
    """
    def __init__(self, read: Any) -> None:
        import threading
        super().__init__()
        self.read = read
        self.sequence = ZERO
        self.fault = None
        self.before = None
        self.last = None
        self.barrier = threading.Barrier(2, action=self._last_quote, timeout=1.0)

    def quote(self) -> Dict[str, Any]:
        try:
            from src import l5_live_safety as safety
            q = dict(self.read())
            b, a, seq = (_dec(q.get(k)) for k in ("bid", "ask", "book_updates"))
            age = _dec(q.get("stream_age_s"))
            if (q.get("ok") is True and q.get("source") == "authenticated_ws"
                    and age is not None and ZERO <= age <= safety.AUTH_PRICING_MAX_STREAM_AGE_S
                    and b is not None and a is not None and ZERO < b < a < D(1)
                    and seq is not None and seq > ZERO and seq >= self.sequence
                    and seq == seq.to_integral_value()):
                self.sequence = seq
                return q
        except Exception:
            pass
        return {"ok": False, "reason": "OPEN_PAIR_BOOK_UNVERIFIED"}

    def _last_quote(self) -> None:
        fresh = self.last = self.quote()
        if not fresh["ok"] or not self.before or not self.before["ok"]:
            self.fault = "OPEN_PAIR_BOOK_UNVERIFIED"
        elif any(_dec(fresh[k]) != _dec(self.before[k]) for k in ("bid", "ask")):
            self.fault = "OPEN_PAIR_MOVED_DURING_PREVIEW"

    def evidence(self) -> Dict[str, Any]:
        def snapshot(q):
            if q is None:
                return None
            return {k: str(q[k]) for k in ("bid", "ask", "book_updates", "stream_age_s",
                                           "reason") if q.get(k) is not None}
        return {"before_preview": snapshot(self.before), "after_preview": snapshot(self.last),
                "veto": self.fault}

    def rendezvous(self) -> Optional[str]:
        import threading
        try:
            self.barrier.wait()
        except threading.BrokenBarrierError:
            # A worker seeing the common veto may abort the barrier before
            # its sibling wakes. Keep the shared refusal on BOTH ledger rows
            # so that the existing bounded recompute can classify the pair.
            return self.fault or "OPEN_PAIR_PREVIEW_INCOMPLETE"
        return self.fault


def open_pair_prevalidate_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(OPEN_PAIR_PREVALIDATE_ENV) or "").strip() == "ON"


#: CYCLE INITIATING PAIR PRE-VALIDATE (2026-12-15; default OFF). Live
#: btc5m-mhfb-20261215-0210z, 0230Z t=56 s: an MH_INIT pair (UP 0.50 /
#: DOWN 0.45) was planned "both or none", but the set loop POSTed UP first
#: and the pre-send refresh then refused DOWN (TOUCH_MOVED). UP filled 0.15 s
#: later, before the rollback cancel, leaving 0.5 UP unpaired; it settled
#: worthless (-$0.25 of the window's -$0.195). With
#: L5_BTC5M_MH_INIT_PAIR_PREVALIDATE=ON a two-sided set made ONLY of MH_INIT
#: legs, with no order of ours resting in the market, takes the same
#: deferred path the flat opening takes: both legs are claimed, reserved and
#: written (every per-leg check unchanged), re-checked on ONE fresh read, and
#: either both are POSTed together or neither is; an asymmetric venue
#: outcome withdraws the accepted leg by exact id. Prices are never changed.
MH_INIT_PREVALIDATE_ENV = "L5_BTC5M_MH_INIT_PAIR_PREVALIDATE"


def mh_init_prevalidate_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(MH_INIT_PREVALIDATE_ENV) or "").strip() == "ON"


#: CYCLE INITIATING PAIR PARTIAL-EXECUTION RECOVERY (feature 4, 2026-12-15;
#: default OFF -- unset or anything but exactly "ON" leaves every path
#: byte-identical). The initiating pair (MH_INIT) is planned "both or none",
#: but at execution one leg can be accepted while the other is refused,
#: rejected or UNCERTAIN, and the accepted leg can fill (wholly or partly)
#: before it is withdrawn. With L5_BTC5M_MH_INIT_PARTIAL_RECOVERY=ON:
#:   DETECT     an MH_INIT pair whose send outcome is asymmetric (deferred
#:              pre-validated path or the sequential set loop);
#:   CANCEL     every accepted leg is withdrawn by EXACT order id through the
#:              existing `_cancel` (cancel, then exact-id re-read; a fill
#:              that beat the cancel is booked by that re-read);
#:   RECONCILE  every order of the pair is re-read by exact id; until EVERY
#:              one is venue-terminal (FILLED / CANCELLED) the recovery HOLDS:
#:              nothing new is placed in the market, and an order whose state
#:              is unknown (cancel unconfirmed, refused, UNCERTAIN, no venue
#:              id) stays OPEN in the ledger, so its full remaining quantity
#:              stays reserved and counted as filling in every worst case;
#:   REPLAN     once reconciled, the TRUE filled inventory is re-derived from
#:              the durable ledger and, if it holds unmatched shares, the
#:              Win-Win step is re-run immediately (once) with the maker
#:              hybrid restricted to exposure-reducing COMPLETION RUNGS
#:              (MH_RUNG / MH_COMPLETE): post-only, at or below the light
#:              best bid, priced by `cycle_plan` under pair_ceiling (relief
#:              to completion_ceiling on the top rung only, as configured),
#:              every `_place` gate unchanged. No taker, no crossing, no
#:              initiation, no ladder-down in the recovery replan. Flat ->
#:              DONE (the normal planner resumes on the next step).
#: A HOLD persists across steps (rows tagged `mh_recovery_pair`) and is
#: resumed by exact-id reads at the start of each Win-Win step. No price,
#: size, cap or limit changes. Every step is traced with its reason in
#: report["mh_init_recovery"] and report["winwin"]["mh_init_recovery"].
MH_INIT_RECOVERY_ENV = "L5_BTC5M_MH_INIT_PARTIAL_RECOVERY"
MH_INIT_RECOVERY_KINDS = ("MH_RUNG", "MH_COMPLETE")


def mh_init_recovery_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(MH_INIT_RECOVERY_ENV) or "").strip() == "ON"


#: FIRST-LEG FILL LOG (default OFF; exact "ON"; LOGGING ONLY). With it, the
#: maker-hybrid step trace gains report["maker_hybrid"]["leg_fill_log"]: for
#: each initiating pair (the opening and every CYCLE MH_INIT pair) the first
#: leg's placement-to-fill delay and the OTHER side's best ask at the fill
#: step and at the first steps >= 1 s and >= 5 s later. It reads the durable
#: rows' existing telemetry stamps and the step's book; it writes only its own
#: in-memory notes and the report. No order, cancel, ledger row, limit or
#: decision depends on it (`Btc5mExecutor._mh_leg_fill_log`).
MH_LEG_FILL_LOG_ENV = "L5_BTC5M_MH_LEG_FILL_LOG"
MH_LEG_FILL_LOG_OFFSETS_S = (("1s", D("1")), ("5s", D("5")))


def mh_leg_fill_log_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return env.get(MH_LEG_FILL_LOG_ENV) == "ON"


def init_recovery_verdict(pair: Any, rows: Mapping[str, Any]) -> Dict[str, Any]:
    """Reconciliation verdict over the initiating pair's ledger rows. Pure.

    RECONCILED only when EVERY order of the pair is in the ledger and
    venue-terminal (FILLED / CANCELLED). Anything else -- missing row, OPEN
    (NEW / LIVE, e.g. cancel not yet confirmed), UNCERTAIN, unreadable
    quantities -- is HOLD: the order may still fill, so its remaining
    quantity stays reserved. `filled` is the booked filled quantity per side
    (all orders of the pair, terminal or not)."""
    out: Dict[str, Any] = {"state": "RECONCILED", "orders": [],
                           "hold": [], "filled": {s_: "0" for s_ in C.SIDES}}
    filled = {s_: ZERO for s_ in C.SIDES}
    for c_ in list(pair or []):
        r = rows.get(c_) if isinstance(rows, Mapping) else None
        if not isinstance(r, Mapping):
            out["hold"].append({"id": c_, "why": "ROW_MISSING"})
            continue
        q = _dec(r.get("qty"))
        fq = _dec(r.get("filled_qty"))
        st = r.get("state")
        doc = {"id": c_, "side": r.get("side"), "state": st,
               "qty": None if q is None else _s(q),
               "filled_qty": None if fq is None else _s(fq),
               "cancel_requested": bool(r.get("cancel_requested")),
               "venue_order_id": bool(r.get("venue_order_id"))}
        out["orders"].append(doc)
        if q is None or fq is None or r.get("side") not in C.SIDES:
            out["hold"].append({"id": c_, "why": "ROW_UNREADABLE"})
            continue
        filled[r["side"]] += fq
        if st == UNCERTAIN:
            out["hold"].append({"id": c_, "why": "UNCERTAIN_ASSUME_MAY_FILL",
                                "reserved_qty": _s(q - fq)})
        elif st not in TERMINAL:
            out["hold"].append({"id": c_, "why": (
                "CANCEL_UNCONFIRMED" if r.get("cancel_requested")
                else "OPEN_NOT_WITHDRAWN"), "reserved_qty": _s(q - fq)})
    out["filled"] = {s_: _s(filled[s_]) for s_ in C.SIDES}
    if out["hold"]:
        out["state"] = "HOLD"
    return out


def is_mh_init_pair(left: Any) -> bool:
    """A two-sided set made only of MH_INIT legs."""
    try:
        return (len(left) == 2 and {w["side"] for w in left} == set(C.SIDES)
                and all(w.get("kind") == "MH_INIT" for w in left))
    except (TypeError, KeyError, AttributeError):
        return False


OPEN_REJECT_RETRY_ENV = "L5_BTC5M_OPEN_REJECT_RETRY"


def _reject_retry_on() -> bool:
    return (STRATEGY == ORIGIN.BTC5M and os.getenv(OPEN_REJECT_RETRY_ENV) == "ON"
            and os.getenv(OPEN_FAST_PAIR_ENV) == "ON"
            and os.getenv(OPEN_PAIR_LINK_ENV) == "ON"
            and os.getenv("L5_BTC5M_OPEN_KEEP_BID") == "ON"
            and open_pair_or_skip_on() and open_pair_prevalidate_on()
            and presend_refresh_on() and open_presend_redecide_on())


def open_pair_orphan(mine: Any, rows: Any, st_: Any) -> Optional[Dict[str, Any]]:
    """The resting opening leg to withdraw, or None. Pure.

    ALL must hold: state readable and flat (no UP/DOWN quantity, no fill);
    exactly one open order of ours, unfilled and not cancel-requested, that
    carries an `open_pair` tag; every other member of that pair is in the
    ledger, terminal (CANCELLED) with nothing filled, and ended without our
    own cancel request (the venue rejected or cancelled it). An UNCERTAIN
    sibling is open, so it never qualifies (it keeps its reservation)."""
    try:
        if not isinstance(st_, Mapping) or not st_.get("ok"):
            return None
        q = st_.get("qty") or {}
        if any((_dec(q.get(s_)) or ZERO) != ZERO for s_ in C.SIDES):
            return None
        if st_.get("fills"):
            return None
        mine = list(mine or ())
        if len(mine) != 1:
            return None
        coid, r = mine[0]
        if r.get("cancel_requested") or r.get("state") not in (NEW, LIVE):
            return None
        if (_dec(r.get("filled_qty")) or ZERO) != ZERO:
            return None
        pair = r.get("open_pair")
        if not isinstance(pair, list) or coid not in pair or len(pair) < 2:
            return None
        sib = [c for c in pair if c != coid]
        for c in sib:
            x = rows.get(c) if isinstance(rows, Mapping) else None
            if not isinstance(x, Mapping) or x.get("state") != CANCELLED:
                return None
            if x.get("cancel_requested") or x.get("presend_abort"):
                return None
            if (_dec(x.get("filled_qty")) or ZERO) != ZERO:
                return None
            if x.get("venue_order_id") is None:
                return None
        return {"withdraw": coid, "side": r.get("side"),
                "sibling": sib,
                "sibling_venue_state": [
                    (rows.get(c) or {}).get("venue_state") for c in sib]}
    except Exception:                                          # noqa: BLE001
        return None


class _LedgerNumber:
    """Cache comparison only. Python equates True, 1 and 1.0 (also ±0.0).
    Reuse numeric JSON only while the exact immutable object is unchanged.
    """
    __slots__ = ("value",)

    def __init__(self, value: Any) -> None:
        self.value = value

    def __eq__(self, other: Any) -> bool:
        return self.value is other


def _ledger_snapshot(v: Any) -> Any:
    """Independent containers for a validated row loaded from JSON."""
    if type(v) is dict:
        return {k: _ledger_snapshot(x) for k, x in v.items()}
    if type(v) is list:
        return [_ledger_snapshot(x) for x in v]
    if type(v) in (bool, int, float):
        return _LedgerNumber(v)
    return v  # str or None


class Btc5mExecutor:
    """The controller's hands for one 5-minute market. See the module doc."""

    def __init__(self, transport: Any, ledger_path: str,
                 params: Optional[C.Params] = None,
                 now_fn: Optional[Callable[[], Any]] = None,
                 max_live_orders: int = 2,
                 ev_waiver_fn: Optional[Callable[..., Any]] = None,
                 accum_arm_fn: Optional[Callable[..., Any]] = None) -> None:
        #: THE ACCUMULATION-ARM HOOK, injected for the same reason as the
        #: probe hook below. None (the default): with the switch on every
        #: window is BASELINE (ARM_FN_NOT_WIRED) -- fail closed.
        self._accum_arm_fn = accum_arm_fn
        #: THE BEHAVIOUR-PROBE HOOK, and why it is injected rather than
        #: imported. This module may import only the stdlib and five named
        #: modules -- a guard its own test suite enforces -- and an
        #: exception to the economic gate is the last thing that should be
        #: reachable from every construction of the executor. So the
        #: executor knows nothing about probes: whoever builds it may hand
        #: it a function, the service entrypoint does, and with None --
        #: the default -- the hook does not exist.
        self._ev_waiver_fn = ev_waiver_fn
        #: set once by a CAMPAIGN_LOSS_EXHAUSTED refusal; never cleared
        self._campaign_terminal: Optional[Dict[str, Any]] = None
        self.transport = transport
        self.ledger_path = str(ledger_path)
        self.params = params if params is not None else C.Params()
        self._step_ceiling: Optional[Decimal] = None
        #: the account loss room of the current step (SIZE-SCALED stage only)
        self._step_loss_room: Optional[Decimal] = None
        self._now_fn = now_fn or (lambda: dt.datetime.now(dt.timezone.utc))
        self.max_live_orders = int(max_live_orders)
        self._ledger: Dict[str, Any] = {
            "version": LEDGER_VERSION, "orders": {}, "inventory": {},
            "settled": {}, "halted_reason": None, "halt_kind": None}
        #: False when the file on disk could not be read. It is then never
        #: written by this object, and nothing is submitted or cancelled:
        #: which orders are ours is exactly what could not be read.
        self._ledger_ok = True
        self._on_disk: Optional[str] = None      # the last text written
        self._order_json: Dict[str, Tuple[Any, str]] = {}
        self._settlement_parses: Dict[tuple, tuple] = {}
        #: rows restated at load from recorded venue prices (see
        #: `_restate_fill_costs_from_venue`); reported, never re-applied
        self.fill_cost_restatements: List[Dict[str, Any]] = []
        self._load()

    # ------------------------------------------------------------- ledger

    @property
    def halted_reason(self) -> Optional[str]:
        return self._ledger.get("halted_reason")

    def _halt(self, kind: str, reason: str) -> None:
        # an order halt outlives a write failure, and nothing replaces an
        # unreadable ledger
        held = self._ledger.get("halt_kind")
        if held == HALT_LEDGER or (held == HALT_ORDER and kind == HALT_WRITE):
            return
        self._ledger["halt_kind"] = kind
        self._ledger["halted_reason"] = reason

    def _fail_ledger(self, reason: str) -> None:
        self._ledger_ok = False
        self._ledger["halt_kind"] = HALT_LEDGER
        self._ledger["halted_reason"] = reason

    def _load(self) -> None:
        try:
            with open(self.ledger_path, "r", encoding="utf-8") as fh:
                raw = fh.read()
        except FileNotFoundError:
            # A MISSING LEDGER IS ONLY A FRESH ONE ON A VOLUME THAT NEVER
            # HELD ONE. The history marker is written beside the ledger the
            # first time a ledger exists; if it is here and the ledger is
            # not, the file disappeared, and an empty ledger would silently
            # reset the consecutive-loss stop and campaign loss history.
            if os.path.exists(self._history_marker_path()):
                self._fail_ledger("LEDGER_UNREADABLE:MISSING_WITH_HISTORY")
            return                                    # a true first boot
        except OSError as exc:
            self._fail_ledger("LEDGER_UNREADABLE:%s" % type(exc).__name__)
            return
        try:
            self._ledger = self._validated(json.loads(raw))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            self._fail_ledger("LEDGER_UNREADABLE:%s" % type(exc).__name__)
            return
        # a ledger that predates the marker gets one now
        self._ensure_history_marker()
        try:
            if self._restate_fill_costs_from_venue():
                self._save_or_halt()
        except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
            self._fail_ledger("FILL_COST_RESTATEMENT_FAILED:%s"
                              % type(exc).__name__)
            return
        # A NEW row at start means the process stopped between the ledger
        # write and the venue's answer: the order may or may not exist.
        found = [c for c, r in sorted(self._ledger["orders"].items())
                 if r["state"] == NEW]
        for coid in found:
            self._uncertain(coid, "NEW_AT_RESTART_SUBMIT_OUTCOME_UNKNOWN")
        if found:
            self._save_or_halt()
        if os.getenv(OPEN_FAST_PAIR_ENV) == "ON":
            # Build once, off the order path. No new persistence format,
            # history pruning, dirty flags or assumption of finality.
            self._order_json = {
                c: (_ledger_snapshot(r), json.dumps({c: r}, sort_keys=True)[1:-1])
                for c, r in self._ledger["orders"].items() if r["state"] not in OPEN
            }

    def _restate_fill_costs_from_venue(self) -> List[Dict[str, Any]]:
        """ONE-TIME REPAIR of rows booked at the limit before 2026-12-04.

        Every filled row that recorded the venue's own average price
        (`venue_avg_px_wire`, read from the venue's order row when the fill
        was booked) and whose cost differs from filled_qty * that price is
        restated to it: the row, its inventory leg and -- if the market has
        settled -- its settlement figures, which are recomputed from the
        restated inventory with the SAME recorded outcome and time. Nothing
        is booked twice: a restated row is marked venue-priced and is never
        touched again. A row without that evidence is left exactly as it
        was. Each restatement is kept in the row and returned."""
        out: List[Dict[str, Any]] = []
        touched = set()
        for coid, r in sorted(self._ledger["orders"].items()):
            if r.get("fill_price_source") == FILL_PX_VENUE:
                continue
            q, c, lim = (D(str(r["filled_qty"])), D(str(r["filled_cost"])),
                         D(str(r["price"])))
            own = venue_own_avg_price(r.get("side"),
                                      r.get("venue_avg_px_wire"))
            if q <= 0 or own is None or own > lim + FILL_PX_TOLERANCE:
                continue
            new = q * own
            r["fill_price_source"] = FILL_PX_VENUE
            if new == c:
                continue
            leg = (self._ledger["inventory"].get(r["market"]) or {}
                   ).get(r["side"])
            if not isinstance(leg, dict):
                raise ValueError("inventory leg missing for %s" % coid)
            leg["cost"] = _s(D(str(leg["cost"])) + (new - c))
            r["filled_cost"] = _s(new)
            rec = {"client_order_id": coid, "market": r["market"],
                   "side": r["side"], "filled_qty": _s(q),
                   "limit_price": _s(lim), "venue_own_price": _s(own),
                   "cost_before": _s(c), "cost_after": _s(new),
                   "evidence": "venue_avg_px_wire=%s" % r.get(
                       "venue_avg_px_wire")}
            r["cost_restated"] = rec
            out.append(rec)
            touched.add(r["market"])
        for market in sorted(touched):
            prior = self._ledger["settled"].get(market)
            if not isinstance(prior, dict):
                continue
            fresh = self.settlement_arithmetic(market, bool(prior["up_won"]))
            before = prior.get("settlement_pnl")
            for k, v in fresh.items():
                if k in ("settled_at", "already_settled"):
                    continue
                prior[k] = _s(v) if isinstance(v, Decimal) else v
            prior.setdefault("restated", []).append(
                {"settlement_pnl_before": before,
                 "settlement_pnl_after": prior.get("settlement_pnl"),
                 "why": "FILL_COST_RESTATED_TO_VENUE_AVG_PX"})
        self.fill_cost_restatements = out
        return out

    @staticmethod
    def _validated(doc: Any) -> Dict[str, Any]:
        """The ledger exactly as this module writes it, or raise."""
        if not isinstance(doc, dict) or doc.get("version") != LEDGER_VERSION:
            raise ValueError("not a version-%d ledger" % LEDGER_VERSION)
        orders, inventory = doc.get("orders"), doc.get("inventory")
        settled = doc.get("settled", {})
        if not all(isinstance(x, dict) for x in (orders, inventory, settled)):
            raise ValueError("ledger sections are not objects")
        booked: Dict[tuple, List[Decimal]] = {}
        for coid, r in orders.items():
            if not str(coid).startswith(COID_PREFIX) or not isinstance(r, dict):
                raise ValueError("order row %r is not ours" % (coid,))
            nums = [_dec(r.get(k)) for k in ("price", "qty", "filled_qty",
                                             "filled_cost")]
            if (not isinstance(r.get("market"), str) or not r["market"]
                    or r.get("side") not in C.SIDES
                    or r.get("state") not in STATES
                    or any(n is None or n < 0 for n in nums)
                    or nums[2] > nums[1]
                    # every fill is booked at the order's own price, or --
                    # when the row says so -- at the venue's own average
                    # execution price, which a buy never pays above its limit
                    or nums[3] != nums[2] * _booked_fill_price(r, nums[0])):
                raise ValueError("order row %r is unreadable" % (coid,))
            if "ww_observed_peak" in r:
                peak = _dec(r["ww_observed_peak"])
                if peak is None or peak <= 0 or nums[2] <= 0:
                    raise ValueError("unreadable observed Win-Win floor")
            if r.get("venue_order_id") is not None and not r["venue_order_id"]:
                raise ValueError("order row %r has a blank venue id" % (coid,))
            got = booked.setdefault((r["market"], r["side"]), [ZERO, ZERO])
            got[0] += nums[2]
            got[1] += nums[3]
        # inventory must be exactly what the order rows booked
        stated: Dict[tuple, List[Decimal]] = {}
        for market, legs in inventory.items():
            if not isinstance(legs, dict):
                raise ValueError("inventory for %r is unreadable" % (market,))
            for side, leg in legs.items():
                qty = _dec(leg.get("qty")) if isinstance(leg, dict) else None
                cost = _dec(leg.get("cost")) if isinstance(leg, dict) else None
                if side not in C.SIDES or qty is None or cost is None:
                    raise ValueError("inventory leg is unreadable")
                stated[(market, side)] = [qty, cost]
        for key in set(booked) | set(stated):
            if booked.get(key, [ZERO, ZERO]) != stated.get(key, [ZERO, ZERO]):
                raise ValueError("inventory disagrees with booked fills")
        reason = doc.get("halted_reason")
        if reason is not None and not isinstance(reason, str):
            raise ValueError("halted_reason is unreadable")
        out = {"version": LEDGER_VERSION, "orders": orders,
               "inventory": inventory, "settled": settled,
               "halted_reason": reason, "halt_kind": doc.get("halt_kind")}
        #: fee adjustments recorded after a settlement, kept exactly as
        #: written (FEE_ADJUSTMENTS). Absent in a ledger that has none. One
        #: that cannot be read is kept too and is read as NO adjustment
        #: (`_fee_entries`): the recorded figures then stand.
        if doc.get(FEE_ADJUSTMENTS) is not None:
            out[FEE_ADJUSTMENTS] = doc[FEE_ADJUSTMENTS]
        return out

    def _ledger_text(self) -> str:
        """Same bytes as json.dumps(sort_keys=True), including all history.

        Only reuse an order fragment if its entire snapshot still matches.
        Always walk the current keys and re-encode all other sections.
        """
        cache = self._order_json
        if not cache or os.getenv(OPEN_FAST_PAIR_ENV) != "ON":
            return json.dumps(self._ledger, sort_keys=True)
        parts = ["{"]
        for i, name in enumerate(sorted(self._ledger)):
            if i:
                parts.append(", ")
            value = self._ledger[name]
            if name != "orders":
                parts.append(json.dumps({name: value}, sort_keys=True)[1:-1])
                continue
            parts.append('"orders": {')
            for j, coid in enumerate(sorted(value)):
                if j:
                    parts.append(", ")
                row = value[coid]
                old = cache.get(coid)
                parts.append(old[1] if old and old[0] == row else
                             json.dumps({coid: row}, sort_keys=True)[1:-1])
            parts.append("}")
        parts.append("}")
        return "".join(parts)

    def _save(self) -> None:
        """Temp file, flush, then one atomic replace. Raises on failure.
        Nothing is written when the text on disk is already this text."""
        if not self._ledger_ok:
            raise OSError("ledger was unreadable and is never overwritten")
        meter = _LAT().save_meter(self) if getattr(self, "_lat", None) else None
        text = self._ledger_text()
        if text == self._on_disk:
            return
        if meter:
            meter("encode")
        folder = os.path.dirname(os.path.abspath(self.ledger_path))
        os.makedirs(folder, exist_ok=True)
        tmp = "%s.tmp.%d" % (self.ledger_path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            if meter:
                meter("write_flush")
            os.fsync(fh.fileno())
            if meter:
                meter("file_sync")
        os.replace(tmp, self.ledger_path)
        if meter:
            meter("close_replace")
        # the RENAME has to be durable too: the row written before a submit
        # is what says an order may exist, and a rename that a crash undoes
        # would leave a resting order this ledger never heard of
        try:
            dfd = os.open(folder, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            if os.getenv(OPEN_FAST_PAIR_ENV) == "ON":
                # The rename already occurred. A rollback to the previous
                # in-memory state must not mistake that state for disk.
                self._on_disk = None
                raise
            pass                    # the file itself is already fsynced
        self._on_disk = text
        if meter:
            meter("directory", len(text))
        self._ensure_history_marker()

    def _history_marker_path(self) -> str:
        return self.ledger_path + HISTORY_MARKER_SUFFIX

    def _ensure_history_marker(self) -> None:
        """Record, once and durably, that a ledger has existed here. Never
        removed by this code. Best effort: a marker that cannot be written
        only leaves the pre-fix behaviour (missing == fresh) in place."""
        mp = self._history_marker_path()
        if os.path.exists(mp):
            return
        try:
            with open(mp, "w", encoding="utf-8") as fh:
                fh.write("a ledger has existed at %s; if it is missing the "
                         "executor fails closed\n" % os.path.basename(
                             self.ledger_path))
                fh.flush()
                os.fsync(fh.fileno())
        except OSError:
            pass

    def _save_or_halt(self) -> bool:
        """Write the ledger. A failure halts submissions until a later write
        succeeds: memory is then ahead of disk, and a restart would forget."""
        if not self._ledger_ok:
            return False
        held = (self._ledger.get("halt_kind"), self._ledger.get("halted_reason"))
        if held[0] == HALT_WRITE:
            # the file must not say "write failed" once the write succeeded
            self._ledger["halt_kind"] = self._ledger["halted_reason"] = None
        try:
            self._save()
            return True
        except OSError as exc:
            if held[0] == HALT_WRITE:
                self._ledger["halt_kind"], self._ledger["halted_reason"] = held
            self._halt(HALT_WRITE, "LEDGER_WRITE_FAILED:%s" % type(exc).__name__)
            return False

    # -------------------------------------------------------------- reads

    def _now(self) -> Optional[dt.datetime]:
        return _utc(self._now_fn())

    def orders(self) -> Dict[str, Dict[str, Any]]:
        """Every order this executor ever created, by client order id."""
        return {c: dict(r) for c, r in self._ledger["orders"].items()}

    def live_orders(self) -> Dict[str, Dict[str, Any]]:
        """Our orders that may still be working: NEW, LIVE or UNCERTAIN."""
        return {c: dict(r) for c, r in self._ledger["orders"].items()
                if r["state"] in OPEN}

    def owns(self, client_order_id: Any) -> bool:
        return (isinstance(client_order_id, str)
                and client_order_id.startswith(COID_PREFIX)
                and client_order_id in self._ledger["orders"])

    def owns_venue_order_id(self, venue_order_id: Any) -> bool:
        """Is this VENUE order id one this ledger recorded for its own
        order? The venue's rows carry no client order id, so this -- not a
        prefix -- is what proves an order on the venue is ours. A runner
        installs it as the transport's cancel-ownership test."""
        if not self._ledger_ok or not isinstance(venue_order_id, str) \
                or not venue_order_id:
            return False
        return any(r.get("venue_order_id") == venue_order_id
                   for r in self._ledger["orders"].values())

    def day_settled_pnl(self, now: Any = None) -> Optional[Decimal]:
        """This strategy's settled result for the UTC day of `now`, NET OF
        FEES (`_net_of_fees`), from its
        own settlement records. None when it cannot be established: an
        unreadable ledger, an unreadable clock, or a settled row whose time
        or amount cannot be read. None refuses a submission; it is never
        read as zero."""
        at = _utc(now) if now is not None else self._now()
        if at is None or not self._ledger_ok:
            return None
        total = ZERO
        cache = self._settlement_parses if _fast_history_on() else None
        fees = None
        for market, rec in self._ledger["settled"].items():
            when, pnl = _settlement_values(rec, cache)
            if when is None or pnl is None:
                return None
            if when.date() == at.date():
                if fees is None:
                    fees = Btc5mExecutor._fees_by_market(self)
                total += Btc5mExecutor._net_of_fees(
                    self, market, rec, pnl, fees)
        return total

    def day_settled_by_market(self, now: Any = None
                              ) -> Optional[Dict[str, Decimal]]:
        """`day_settled_pnl`, one market at a time. None under exactly the
        conditions that method returns None."""
        at = _utc(now) if now is not None else self._now()
        if at is None or not self._ledger_ok:
            return None
        out: Dict[str, Decimal] = {}
        cache = self._settlement_parses if _fast_history_on() else None
        fees = None
        for market, rec in self._ledger["settled"].items():
            when, pnl = _settlement_values(rec, cache)
            if when is None or pnl is None:
                return None
            if when.date() == at.date():
                if fees is None:
                    fees = Btc5mExecutor._fees_by_market(self)
                out[str(market)] = Btc5mExecutor._net_of_fees(
                    self, market, rec, pnl, fees)
        return out

    def settled_history(self) -> Optional[Dict[str, Dict[str, Any]]]:
        """EVERY market this strategy has ever settled: when, and at what
        result. From the durable ledger, which only ever adds to `settled`.
        None when the ledger or any row's time or amount cannot be read --
        a history with a hole in it is not a history."""
        if not self._ledger_ok:
            return None
        out: Dict[str, Dict[str, Any]] = {}
        cache = self._settlement_parses if _fast_history_on() else None
        fees = Btc5mExecutor._fees_by_market(self) if self._ledger["settled"] else {}
        for market, rec in self._ledger["settled"].items():
            when, pnl = _settlement_values(rec, cache)
            if when is None or pnl is None:
                return None
            net, actual = Btc5mExecutor._settled_figures(
                self, market, rec, pnl, fees)
            out[str(market)] = {"at": when, "pnl": pnl,
                                #: what every loss limit counts: `pnl` less
                                #: the fees it does not carry (`_net_of_fees`)
                                "net_pnl": net,
                                #: read by the campaign reconciliation:
                                #: None when the row does not carry them
                                "residual_qty": _dec(rec.get("residual_qty")),
                                "cost_basis": rec.get("cost_basis"),
                                "provisional": rec.get("provisional"),
                                "fees_in_cost": rec.get("fees_in_cost"),
                                "venue_fees_usd": _dec(
                                    (rec.get("attribution") or {}).get(
                                        "fees_usd"))
                                if isinstance(rec.get("attribution"),
                                              Mapping)
                                and (rec.get("attribution") or {}).get("ok")
                                is not False else None,
                                "unresolved_orders":
                                    rec.get("unresolved_orders")}
            if actual is not None:
                #: only with a standing fee adjustment on a record that
                #: carries its fee: that record at the venue's own
                #: commission (`history_recorded`). `pnl` stays as recorded.
                out[str(market)]["pnl_at_actual_fees"] = actual
        return out

    def cycle_recovery_fee(self, market: str) -> Dict[str, Any]:
        """Terminal fee verification of this market's crossing order, with
        the actual matched cost checked against the recovery loss bound.
        One reading for the planner, `_place` and the session report."""
        try:
            legs = self.inventory(market)
            terms = ww_open_taker_cfg()
            # `inventory` carries the fees in cost only under payoff sizing;
            # here they are counted in either case, and once.
            paid = {} if straddle_payoff_sizing() else self.fees_paid(market)
            return cycle_recovery_fee_state(
                self._ledger["orders"], market,
                {s_: legs[s_]["qty"] for s_ in C.SIDES},
                {s_: legs[s_]["cost"] + (paid.get(s_) or ZERO) for s_ in C.SIDES},
                (terms or {}).get("open_recovery_max_loss_usd"))
        except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError):
            # unreadable terms or inventory: unknown, never "verified"
            out = cycle_recovery_fee_state(self._ledger["orders"], market)
            if out["rows"]:
                out["state"] = max(out["state"], RECOVERY_FEE_UNVERIFIED,
                                   key=(RECOVERY_FEE_NONE, RECOVERY_FEE_VERIFIED,
                                        RECOVERY_FEE_UNVERIFIED, RECOVERY_FEE_EXCEEDED).index)
            return out

    def _cycle_reentry_inputs(self, market: str) -> Dict[str, Any]:
        """The state inputs of `WW.reentry_fault`, all from the durable rows
        and the confirmed inventory. RAISES on anything unreadable; the two
        callers turn that into REENTRY_UNREADABLE. Cost carries the fees
        once, by the convention of `cycle_recovery_fee`."""
        n, bad = cycle_reentry_limit()
        cap, cap_bad = window_order_cap()
        if bad or n is None or cap_bad or cap is None:
            raise ValueError("REENTRY_SETTING")
        rows = self._ledger["orders"]
        cn = cycle_window_counts(rows, market)
        rc = cycle_reentry_counts(rows, market)
        legs = self.inventory(market)
        paid = {} if straddle_payoff_sizing() else self.fees_paid(market)
        working, crossing, unstated = 0, False, 0
        for _cid, r in self._taker_open_rows(market):
            if (r.get("state") not in TERMINAL
                    or (r.get("presend_abort") and not _confirmed_abort(r))):
                working += 1          # open, uncertain, or not provably unsent
            filled = _dec(r.get("filled_qty"))
            if filled is None or not filled.is_finite() or filled < ZERO:
                raise ValueError("REENTRY_ROW_UNREADABLE")
            if (r.get("post_only") is not True
                    or r.get("reason") == TAKER_OPEN_COMPLETE_REASON):
                crossing = crossing or filled > ZERO
            elif filled > ZERO:
                # A MAKER FILL IS NOT FREE UNTIL THE VENUE SAYS SO. Its
                # commission counts in the floor only as stated by a
                # terminal read (a stated zero is evidence of zero); with
                # none stated the floor is not confirmed.
                stated = _dec(r.get("venue_fees_terminal"))
                if stated is None or not stated.is_finite() or stated < ZERO:
                    unstated += 1
        return {"n": n, "sent": cn["sent"], "cap": cap, "new_risk_sent": cn[CYCLE_RISK],
                "reentry_sent": rc["sent"], "reentry_stake": rc["stake_usd"],
                "aborted": cn["aborted"], "working": working,
                "qty": {s_: legs[s_]["qty"] for s_ in C.SIDES},
                "cost_incl_fees": {s_: legs[s_]["cost"] + (paid.get(s_) or ZERO)
                                   for s_ in C.SIDES},
                "crossing_filled": crossing,
                "fee_state": self.cycle_recovery_fee(market)["state"],
                "replaced": cn["replaced"],
                "replaces": {s_: cycle_replaces_unfilled(rows, market, s_) is True
                             for s_ in C.SIDES},
                "maker_fee_unstated": unstated}

    def _cycle_reentry_state(self, market: str, t: Any) -> Optional[str]:
        """None when the confirmed state of this market allows one re-entry
        now (`WW.reentry_fault`, state rows only), else the failing name."""
        try:
            from src import l5_btc5m_winwin_seed as WW
            return WW.reentry_fault(t=t, add_stop_s=CYCLE_ADD_STOP_S,
                                    **self._cycle_reentry_inputs(market))
        except Exception:                                      # noqa: BLE001
            return "REENTRY_UNREADABLE"

    def _cycle_reentry_place_fault(self, market: str, side: str, qty: Any,
                                   price: Any) -> Tuple[Optional[str], Dict[str, Any]]:
        """(name or None, row markers) for THIS order at send time: the
        whole of `WW.reentry_fault` on the inventory as it is now and the
        fee, book and ceiling of the planner call of this step. No such
        call in this step, or anything unreadable: REENTRY_UNREADABLE."""
        try:
            from src import l5_btc5m_inventory_first as IF
            from src import l5_btc5m_winwin_seed as WW
            kw = self._cycle_reentry_inputs(market)
            ctx = getattr(self, "_cycle_reentry_ctx", None)
            if not isinstance(ctx, dict) or ctx.get("market") != market:
                # Not proposed under the rule in this step: the state's own
                # reason where it has one, and never a send.
                return (WW.reentry_fault(t=ZERO, add_stop_s=CYCLE_ADD_STOP_S, **kw)
                        or "REENTRY_UNREADABLE"), {}
            qty, price = _dec(qty), _dec(price)
            fee = IF.order_fee(qty, *ctx["fees"])
            other = C.DOWN if side == C.UP else C.UP
            name = WW.reentry_fault(
                t=ctx["t"], add_stop_s=CYCLE_ADD_STOP_S, side=side, x=qty, price=price,
                fee=fee, retain_frac=ctx["retain_frac"],
                other_ask=WW.ask_of(other, ctx["book"]), ceiling=ctx["ceiling"], **kw)
            if name is not None:
                return name, {}
            floor_ = kw["qty"][C.UP] - sum(kw["cost_incl_fees"].values())
            return None, {CYCLE_REENTRY_KEY: True,
                          CYCLE_REENTRY_STAKE_KEY: _s(qty * price + fee),
                          CYCLE_REENTRY_FLOOR_KEY: _s(floor_)}
        except Exception:                                      # noqa: BLE001
            return "REENTRY_UNREADABLE", {}

    def _order_class(self, market: str, side: str, qty: Decimal) -> tuple:
        """(class, reducing) for the shared submission budgets.

        COMPLETE and reducing: the order buys the side we are SHORT of and,
        with what is already working on that side, does not exceed the
        unmatched quantity -- it can only reduce it. REPLACE: an order of
        ours on this side in this market was cancelled before. OPEN:
        everything else, the only class that adds exposure.
        """
        legs = self.inventory(market)
        other = C.DOWN if side == C.UP else C.UP
        unmatched = legs[other]["qty"] - legs[side]["qty"]
        working = sum((D(r["qty"]) - D(r["filled_qty"])
                       for r in self._ledger["orders"].values()
                       if r["market"] == market and r["side"] == side
                       and r["state"] in OPEN), ZERO)
        if unmatched > 0 and qty + working <= unmatched:
            return "COMPLETE", True
        replaced = any(r["market"] == market and r["side"] == side
                       and r["state"] == CANCELLED
                       for r in self._ledger["orders"].values())
        return ("REPLACE" if replaced else "OPEN"), False

    def inventory(self, market: str) -> Dict[str, Dict[str, Decimal]]:
        """{side: {"qty", "cost"}} for one market, from OUR fills only.

        With dynamic payoff sizing on, each side's cost ALSO carries the
        fees paid on it: the venue's reported commission where it gave one,
        else -- for a filled crossing order -- the fee at the venue's
        coefficient (floor 0.11) rounded UP to the cent. Higher cost only
        ever makes the win-win test stricter."""
        legs = self._ledger["inventory"].get(market) or {}
        out = {side: {"qty": D(str((legs.get(side) or {}).get("qty", "0"))),
                      "cost": D(str((legs.get(side) or {}).get("cost", "0")))}
               for side in C.SIDES}
        if straddle_payoff_sizing():
            for side, fee in self.fees_paid(market).items():
                out[side]["cost"] += fee
        return out

    def _with_fill_lots(self, market: str, inv: Mapping[str, Any]
                        ) -> Dict[str, Any]:
        """A COPY of `inv` with each side's filled orders as lots
        [[qty, cost], ...] in order of creation (fill order under the
        one-outstanding-order discipline). Used only while
        L5_BTC5M_PAIR_CAP_UNMATCHED_BASIS is ON; the controller fails
        closed on lots that do not add up to the side's quantity."""
        out = {k: (dict(v) if isinstance(v, Mapping) else v)
               for k, v in inv.items()}
        rows = sorted((r for r in self._ledger["orders"].values()
                       if r.get("market") == market),
                      key=lambda r: str(r.get("created_at") or ""))
        for side in C.SIDES:
            lots = []
            for r in rows:
                if r.get("side") != side:
                    continue
                q, c = _dec(r.get("filled_qty")), _dec(r.get("filled_cost"))
                if q is not None and c is not None and q > 0:
                    lots.append([str(q), str(c)])
            if isinstance(out.get(side), dict):
                out[side]["lots"] = lots
        return out

    def _safe_inventory(self, market: str) -> Optional[Dict[str, Any]]:
        """`inventory` for reporting: None instead of raising."""
        try:
            return self.inventory(market)
        except Exception:                                      # noqa: BLE001
            return None

    def last_fill_px(self, market: str) -> Dict[str, Decimal]:
        """{side: our last fill price} for one market, from the ledger's
        inventory legs (recorded at every booked fill while the guard is
        configured, and persisted with the ledger, so it survives a
        restart unchanged).

        RECONSTRUCTED, STRICTER, WHEN ABSENT. A side we hold whose leg has
        no readable `last_px` (fills booked before the guard was configured,
        or a ledger written by an older build) gets the HIGHEST average fill
        price among our filled orders on that side in this market: never
        below the true last fill, so the guard can only be stricter. A side
        with no filled order is absent; the controller then treats a held
        side with no anchor as completion-only."""
        out: Dict[str, Decimal] = {}
        legs = self._ledger["inventory"].get(market) or {}
        for side in C.SIDES:
            leg = legs.get(side) or {}
            v = _dec(leg.get("last_px"))
            if v is not None and v.is_finite() and v > 0:
                out[side] = v
                continue
            best = None
            for r in self._ledger["orders"].values():
                if r.get("market") != market or r.get("side") != side:
                    continue
                q, c = _dec(r.get("filled_qty")), _dec(r.get("filled_cost"))
                if q is None or c is None or not q > 0:
                    continue
                px = c / q
                if px.is_finite() and px > 0 and (best is None or px > best):
                    best = px
            if best is not None:
                out[side] = best
        return out

    def fees_paid(self, market: str) -> Dict[str, Decimal]:
        """Fees on our filled orders in `market`, per side (see above)."""
        coef = taker_fee_coef_floor() or D("0.11")
        out = {side: ZERO for side in C.SIDES}
        for r in self._ledger["orders"].values():
            if r.get("market") != market or r.get("side") not in out:
                continue
            q = _dec(r.get("filled_qty")) or ZERO
            if q <= 0:
                continue
            out[r["side"]] += booked_order_fee(r, q, coef)
        return out

    def _fees_by_market(self) -> Dict[str, Decimal]:
        """`fees_paid`, both sides together, for EVERY market in one pass
        over the order rows: the venue's stated commission where the row
        carries one, else the formula fee of a filled crossing order
        (`booked_order_fee`). Markets without a fee are absent."""
        coef = taker_fee_coef_floor() or D("0.11")
        out: Dict[str, Decimal] = {}
        for r in self._ledger["orders"].values():
            vf = r.get("venue_fees")
            if r.get("post_only") is not False and (vf is None or (
                    type(vf) is str and vf and not vf.strip("0."))):
                #: no commission stated, or one spelt as zero, on an order
                #: that did not cross: booked at zero whatever filled. Most
                #: rows; skipped without parsing a number.
                continue
            if r.get("side") not in C.SIDES:
                continue
            q = _dec(r.get("filled_qty")) or ZERO
            if q <= 0:
                continue
            fee = booked_order_fee(r, q, coef)
            if fee > 0:
                m = str(r.get("market"))
                out[m] = out.get(m, ZERO) + fee
        return out

    def _net_of_fees(self, market: Any, rec: Mapping[str, Any], pnl: Decimal,
                     fees: Mapping[str, Decimal]) -> Decimal:
        """A settled market's result as the LOSS LIMITS count it: NET OF
        FEES, each fee once. The recorded `settlement_pnl` is not changed.

        A record whose `fees_in_cost` is not true -- false, or written
        before the field existed -- carries no fee, so the market's fees as
        the order rows state them NOW (`_fees_by_market`: never negative)
        are subtracted here, where the limits read it. An estimate is
        thereby replaced by the venue's own commission as soon as the row
        carries it, before or after the settlement.

        A record whose `fees_in_cost` is true (dynamic payoff sizing)
        carries in `cost_total` the fees as they stood when it was written
        and is returned as recorded -- less only what the rows state ABOVE
        that since (a commission the venue raised or first stated after the
        settlement). Never more than the result as recorded, EXCEPT by a
        standing fee adjustment (FEE_ADJUSTMENTS): the commission of an
        order the venue's own row restated, read back by exact id, replaces
        the fee that order was recorded with, upward or downward. A lower
        figure on a row WITHOUT such an entry still changes nothing."""
        return Btc5mExecutor._settled_figures(
            self, market, rec, pnl, fees)[0]

    def _settled_figures(self, market: Any, rec: Mapping[str, Any],
                         pnl: Decimal, fees: Mapping[str, Decimal]) -> tuple:
        """(net of fees, recorded at actual fees) of one settled market:
        THE ONE READER of a fee adjustment. The first is what every loss
        limit counts (`_net_of_fees`). The second is the recorded figure
        restated to the venue's own commission -- what the comparisons with
        the account service and the owner's `venue_results` read
        (`history_recorded`) -- and is None when the record carries no fee
        (`fees_in_cost` not true: the recorded figure has no fee to
        restate) or no adjustment stands for the market.

        EACH FEE ONCE. `fees` is what the order rows book. An adjusted
        order counts at its adjustment's commission INSTEAD of its row's
        (`_fee_restatement`), never in addition to it."""
        fee = fees.get(str(market), ZERO)
        try:
            adj = Btc5mExecutor._fee_restatement(self, market)
        except Exception:                                      # noqa: BLE001
            adj = None              # unreadable: no adjustment is read
        if rec.get("fees_in_cost") is not True:
            return pnl - fee - (adj[0] - adj[1] if adj else ZERO), None
        try:
            legs = self._ledger["inventory"].get(market)
            total = _dec(rec.get("cost_total"))
            if total is None or not isinstance(legs, Mapping) \
                    or (fee <= 0 and adj is None):
                return pnl, None
            raw = sum((D(str((legs.get(s_) or {}).get("cost", "0")))
                       for s_ in C.SIDES), ZERO)
        except Exception:                                      # noqa: BLE001
            return pnl, None
        inside = max(ZERO, total - raw)
        if adj is None:
            return pnl - max(ZERO, fee - inside), None
        #: the adjusted orders, signed, against the fee each was recorded
        #: with. What the OTHER rows state above the fee inside the record
        #: is still subtracted, and what they state below it still ignored.
        moved, on_rows = adj
        return (pnl - moved - max(ZERO, fee - inside - on_rows),
                pnl - moved)

    def _fee_restatement(self, market: Any) -> Optional[tuple]:
        """(moved, on_rows) over the orders of `market` with a fee
        adjustment, None when there is none. `moved`: the fee each is
        booked at under its LATEST adjustment, less the fee it was recorded
        with at settlement. `on_rows`: the fee its ROW books now, less that
        same recorded fee. A HIGHER commission is also written on the row
        (so `on_rows` already holds it and it is not counted again); a
        LOWER one is not, so the row keeps the stricter figure. An entry
        counts only while its order row exists, is in this market and
        carries this venue order id and still states what it stated when
        the entry was written; otherwise the row alone is read."""
        entries = Btc5mExecutor._fee_entries(self, market)
        if not entries:
            return None
        first: Dict[Any, Mapping[str, Any]] = {}
        last: Dict[Any, Mapping[str, Any]] = {}
        for e in entries:
            first.setdefault(e["venue_order_id"], e)
            last[e["venue_order_id"]] = e
        coef = taker_fee_coef_floor() or D("0.11")
        moved, on_rows, stands = ZERO, ZERO, False
        for vid, e in last.items():
            row = self._ledger["orders"].get(e.get("client_order_id"))
            was = _dec(first[vid].get("recorded_fee"))
            now = _dec(e.get("corrected_fee"))
            if (not isinstance(row, Mapping) or was is None or was < 0
                    or now is None or now < 0
                    or str(e.get("market")) != str(market)
                    or str(row.get("market")) != str(market)
                    or row.get("venue_order_id") != vid):
                continue
            q = _dec(row.get("filled_qty")) or ZERO
            if q <= 0:
                continue
            on_row = booked_order_fee(row, q, coef)
            if "row_fee" not in e or _dec(row.get("venue_fees")) \
                    != _dec(e["row_fee"]):
                #: the row no longer states what it stated when the entry
                #: was written: the entry is not read, the row is
                continue
            moved += booked_order_fee(
                dict(row, venue_fees=_s(now)), q, coef) - was
            on_rows += on_row - was
            stands = True
        return (moved, on_rows) if stands else None

    def _fee_entries(self, market: Any) -> Optional[List[Dict[str, Any]]]:
        """The fee adjustments recorded for `market`, oldest first: [] when
        there are none, None when the section or this market's part of it
        CANNOT BE READ (not the shape this module writes). None is never
        read as an adjustment and nothing is appended to it: the figures
        the rows and the record give stand, and `reconcile_settled_fees`
        leaves the market alone."""
        adj = self._ledger.get(FEE_ADJUSTMENTS)
        if adj is None:
            return []
        if not isinstance(adj, dict):
            return None
        got = adj.get(str(market))
        if got is None:
            return []
        if not isinstance(got, list) or not all(
                isinstance(e, dict)
                and isinstance(e.get("venue_order_id"), str)
                and isinstance(e.get("client_order_id"), str)
                and e["venue_order_id"] and e["client_order_id"]
                for e in got):
            return None
        return got

    def fee_adjustments(self, market: Any = None) -> List[Dict[str, Any]]:
        """Every readable fee adjustment recorded (FEE_ADJUSTMENTS), oldest
        first; `market` restricts it to one. Copies: the ledger is not
        handed out."""
        adj = self._ledger.get(FEE_ADJUSTMENTS)
        if not isinstance(adj, dict):
            return []
        return [dict(e) for m in sorted(adj, key=str)
                if market is None or str(m) == str(market)
                for e in (Btc5mExecutor._fee_entries(self, m) or [])]

    def reconcile_settled_fees(self, markets: Any) -> Dict[str, Any]:
        """Read back the orders of the SETTLED `markets` by exact venue id
        and record a fee adjustment for each whose row states a commission
        other than the one in force for it. See FEE_ADJUSTMENTS.

        READ-ONLY AT THE VENUE: order reads by id, nothing submitted or
        cancelled. The settlement record is not touched. Reading the same
        evidence again writes nothing; a later restatement appends a new
        entry that supersedes the earlier one for that order. Everything
        is written in ONE ledger write; if that write fails the ledger in
        memory is put back as it was, so no figure is read from a
        correction that is not on disk.

        A HIGHER commission is ALSO written on the order row's own fee
        field, which every reader before this one already counts: a
        release that does not know this section still reads it. A LOWER
        one is written in the entry only, so such a release stays on the
        stricter recorded figure.

        AT MOST SETTLED_FEE_READS_MAX ORDER READS A CALL, crossing orders
        first (the ones booked with a fee); an order beyond that is left
        for a later call and says so.

        Returns {"ok", "changed": [markets whose figures moved], "orders":
        {client order id: outcome}, "markets": {market: reason it was not
        read}, "reads"}. An outcome is FEE_ADJUSTED_UP/DOWN, FEE_CONFIRMED,
        FEE_UNCHANGED or the named reason the row was not taken as
        evidence. Never raises."""
        out: Dict[str, Any] = {"ok": True, "changed": [], "orders": {},
                               "markets": {}, "reads": 0}
        if not self._ledger_ok:
            return dict(out, ok=False, reason="LEDGER_UNREADABLE")
        coef = taker_fee_coef_floor() or D("0.11")
        try:
            names = sorted({str(m) for m in markets})
        except TypeError:
            return dict(out, ok=False, reason="MARKETS_UNREADABLE")
        left, wrote = [SETTLED_FEE_READS_MAX], False
        #: what a failed write puts back
        keep_adj = json.dumps(self._ledger.get(FEE_ADJUSTMENTS))
        keep_rows: Dict[str, str] = {}
        for market in names:
            rec = self._ledger["settled"].get(market)
            if not isinstance(rec, Mapping):
                out["markets"][market] = "MARKET_NOT_SETTLED"
                continue
            if self._fee_entries(market) is None:
                #: nothing is read and nothing appended to a section that
                #: cannot be read
                out["markets"][market] = "FEE_ADJUSTMENTS_UNREADABLE"
                continue
            rows = [(c, r) for c, r in sorted(
                self._ledger["orders"].items(),
                key=lambda kv: (kv[1].get("post_only") is not False, kv[0]))
                if r.get("market") == market
                and (_dec(r.get("filled_qty")) or ZERO) > 0]
            basis = self._settled_fee_basis_holds(market, rec, rows, coef)
            for coid, row in rows:
                keep_rows.setdefault(coid, json.dumps(row))
                try:
                    did = self._reconcile_order_fee(
                        market, rec, coid, row, coef, basis, left)
                except Exception as exc:                       # noqa: BLE001
                    did = "ORDER_NOT_RECONCILED:%s" % type(exc).__name__
                out["orders"][coid] = did
                if did in (FEE_ADJUSTED_UP, FEE_ADJUSTED_DOWN, FEE_CONFIRMED,
                           FEE_RAISED_ON_ROW):
                    wrote = True
                    if did != FEE_CONFIRMED and market not in out["changed"]:
                        out["changed"].append(market)
        out["reads"] = SETTLED_FEE_READS_MAX - left[0]
        if wrote and not self._save_or_halt():
            was = json.loads(keep_adj)
            if was is None:
                self._ledger.pop(FEE_ADJUSTMENTS, None)
            else:
                self._ledger[FEE_ADJUSTMENTS] = was
            for coid, text in keep_rows.items():
                self._ledger["orders"][coid].clear()
                self._ledger["orders"][coid].update(json.loads(text))
            return dict(out, ok=False, changed=[],
                        reason="LEDGER_NOT_WRITTEN")
        return out

    def _settled_fee_basis_holds(self, market: str, rec: Mapping[str, Any],
                                 rows: Any, coef: Decimal) -> bool:
        """Do the fees the order rows book still add up to the fee the
        settlement record was written with? True for a record that carries
        no fee (nothing to disagree with). For a record with the fee inside
        its cost: each order at the fee its first adjustment recorded, or
        at the fee its row books now, must sum to `cost_total` less the
        cost of the fills. False when anything cannot be read."""
        if rec.get("fees_in_cost") is not True:
            return True
        try:
            legs = self._ledger["inventory"].get(market)
            total = _dec(rec.get("cost_total"))
            if total is None or not isinstance(legs, Mapping):
                return False
            raw = sum((D(str((legs.get(s_) or {}).get("cost", "0")))
                       for s_ in C.SIDES), ZERO)
            was: Dict[Any, Decimal] = {}
            for e in self._fee_entries(market):
                was.setdefault(e["client_order_id"],
                               D(str(e["recorded_fee"])))
            booked = sum((was[c] if c in was else booked_order_fee(
                r, D(str(r["filled_qty"])), coef) for c, r in rows), ZERO)
        except Exception:                                      # noqa: BLE001
            return False
        return booked == total - raw

    def _reconcile_order_fee(self, market: str, rec: Mapping[str, Any],
                             coid: str, row: Dict[str, Any], coef: Decimal,
                             basis: bool, left: List[int]) -> str:
        """One order of a settled market: read it back, judge the row
        (`settled_fee_evidence`) and record the adjustment in memory. The
        caller writes the ledger. `left`: the order reads still allowed.
        Returns the outcome."""
        vid = row.get("venue_order_id")
        if not vid:
            return "NO_VENUE_ORDER_ID"
        if row.get("state") not in TERMINAL:
            return "ORDER_NOT_TERMINAL_IN_LEDGER"
        q = D(str(row["filled_qty"]))

        def read() -> tuple:
            if left[0] <= 0:
                return None, "NOT_READ:READ_BUDGET"
            left[0] -= 1
            try:
                return settled_fee_evidence(self.transport.order(vid), row)
            except BaseException as exc:                       # noqa: BLE001
                #: a refused, throttled or timed-out read is no evidence
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                return None, "ORDER_READ_FAILED:%s" % type(exc).__name__

        ev, why = read()
        if why:
            return why
        if ev["cum"] < q:
            return "FILL_BELOW_RECORDED"
        entries = self._ledger.get(FEE_ADJUSTMENTS, {}).get(market, [])
        prior = [e for e in entries if e.get("venue_order_id") == vid]
        fee = ev["fee"]
        #: the commission IN FORCE for this order: its latest adjustment's,
        #: else the one its row states (None: the formula estimate)
        held = _dec(prior[-1]["corrected_fee"]) if prior \
            else _dec(row.get("venue_fees"))
        if held is not None and held == fee:
            return FEE_UNCHANGED
        on_row = booked_order_fee(row, q, coef)
        booked = on_row if held is None else booked_order_fee(
            dict(row, venue_fees=_s(held)), q, coef)
        reads = 1
        if fee < booked:
            #: FAVOURABLE: nothing missing, nothing conflicting
            if ev["cum"] != q:
                return "FILL_ABOVE_RECORDED"
            if not ev["terminal"]:
                return "ORDER_NOT_TERMINAL"
            if not basis:
                return "SETTLED_FEE_BASIS_DISAGREES"
            again, why = read()
            if why == "NOT_READ:READ_BUDGET":
                return why
            if why or again != ev:
                return "EVIDENCE_READS_DISAGREE"
            reads = 2
        now = self._now()
        did = (FEE_ADJUSTED_DOWN if fee < booked else
               FEE_ADJUSTED_UP if fee > booked else FEE_CONFIRMED)
        if not basis and not prior:
            #: the fee this order was recorded with cannot be established,
            #: so there is nothing to key an entry to. A higher commission
            #: still goes on the row, where every reader counts it.
            if fee <= on_row:
                return "SETTLED_FEE_BASIS_DISAGREES"
            did = FEE_RAISED_ON_ROW
        #: ONLY A HIGHER COMMISSION IS WRITTEN ON THE ROW, as an order read
        #: writes it; the row never states less than it did
        raise_row = fee > on_row or (
            _dec(row.get("venue_fees")) is None and fee == on_row)
        if raise_row:
            if row.get("venue_fees") is not None:
                row.setdefault("venue_fees_corrections", []).append(
                    {"from": row.get("venue_fees"), "to": _s(fee),
                     "venue_state": ev["state"] or None})
            row["venue_fees"] = _s(fee)
            if ev["terminal"]:
                row["venue_fees_terminal"] = _s(fee)
            else:
                row.pop("venue_fees_terminal", None)
        if did == FEE_RAISED_ON_ROW:
            return did
        self._ledger.setdefault(FEE_ADJUSTMENTS, {}).setdefault(
            market, []).append({
                "market": market, "venue_order_id": vid,
                "client_order_id": coid, "seq": len(prior) + 1,
                #: the fee this order was recorded with at settlement, and
                #: whether that was the formula estimate (no commission
                #: stated)
                "recorded_fee": prior[0]["recorded_fee"] if prior
                else _s(on_row),
                "recorded_was_estimate": prior[0]["recorded_was_estimate"]
                if prior else held is None,
                "from_fee": None if held is None else _s(held),
                "corrected_fee": _s(fee), "direction": did,
                #: what the order row states once this entry is written
                "row_fee": row.get("venue_fees"),
                "source": FEE_EVIDENCE_SOURCE, "reads": reads,
                "venue_state": ev["state"] or None,
                "cum_qty": _s(ev["cum"]),
                "settled_at": rec.get("settled_at"),
                "at": now.isoformat() if now is not None else None})
        return did

    def fees_outside_cost(self, market: str) -> Decimal:
        """Fees paid on `market`'s fills that `inventory()` does NOT carry:
        all of them (`fees_paid`) unless dynamic payoff sizing puts them in
        the cost. What a worst case built on `inventory()` must add."""
        paid = (ZERO if straddle_payoff_sizing()
                else sum(Btc5mExecutor.fees_paid(self, market).values(), ZERO))
        if first_check_active():
            coef = taker_fee_coef_floor() or D(".11")
            for r in self._ledger["orders"].values():
                if r.get("market") == market and r.get("reason") == TAKER_OPEN_COMPLETE_REASON:
                    q = _dec(r.get("filled_qty")) or ZERO
                    if q > 0:
                        paid += _pending_risk_fee(r, q, coef) - booked_order_fee(r, q, coef)
        return paid

    def _working_fees(self, market: Any = None
                      ) -> Optional[Dict[str, Dict[str, Decimal]]]:
        """{market: {side: worst fee}} of the UNFILLED remainder of every
        order not read terminal (`_resv_fee`: a crossing order at the
        formula, rounded up to the cent; a post-only order zero, as it is
        booked). `market` restricts it to one. None when a row cannot be
        read: the caller's worst case is then unreadable too."""
        out: Dict[str, Dict[str, Decimal]] = {}
        for r in self._ledger["orders"].values():
            if r.get("state") not in OPEN or not r.get("market") \
                    or (market is not None and r.get("market") != market):
                continue
            left = (_dec(r.get("qty")) or ZERO) - (_dec(r.get("filled_qty"))
                                                   or ZERO)
            if left <= 0 or r.get("post_only") is True:
                continue
            fee = Btc5mExecutor._resv_fee(
                left, r.get("price"), r.get("post_only"))
            if fee is None:
                return None
            by = out.setdefault(str(r["market"]), {})
            by[r.get("side")] = by.get(r.get("side"), ZERO) + fee
        return out

    def held_lots(self, market: str, side: str) -> List[tuple]:
        """Filled LOTS on one side as (price, qty), DEAREST FIRST.

        Derived from the order rows, the same source `attribution` uses --
        never a second ledger. Each filled order is one lot at its own
        average fill price, which is what makes a lot-level cost basis
        possible at all.
        """
        out = []
        for r in self._ledger["orders"].values():
            if r.get("market") != market or r.get("side") != side:
                continue
            q, c = _dec(r.get("filled_qty")), _dec(r.get("filled_cost"))
            if q is None or c is None or q <= 0:
                continue
            out.append((c / q, q))
        out.sort(key=lambda t: t[0], reverse=True)
        return out

    def dearest_basis(self, market: str, side: str,
                      qty: Decimal) -> Optional[Decimal]:
        """Weighted average price of the DEAREST `qty` contracts held.

        WHY NOT THE BLENDED AVERAGE. Completing N contracts retires N held
        contracts, and a blended average lets cheap inventory subsidise
        dear inventory inside one number: a side holding 5 at 0.08 and 5
        at 0.60 averages 0.34, so a completion priced against 0.34 looks
        profitable while the 0.60 lot it is actually retiring is not. The
        dearest lots are therefore the basis, which can only refuse
        completions the average would have allowed -- never the reverse.
        """
        want = _dec(qty)
        if want is None or want <= 0:
            return None
        taken, cost = ZERO, ZERO
        for px, q in self.held_lots(market, side):
            use = min(q, want - taken)
            if use <= 0:
                break
            taken += use
            cost += px * use
            if taken >= want:
                break
        if taken < want or taken <= 0:
            return None
        return cost / taken

    def attribution(self, market: str,
                    up_won: Optional[bool] = None) -> Dict[str, Any]:
        """Filled quantity, cost, fees and settled result PER STRATEGY.

        DERIVED FROM THE ORDER ROWS, never from a second ledger. Each
        share was bought by one order, which belongs to one strategy, and
        a winning share redeems $1 whoever bought it -- so this is EXACT
        arithmetic, not a pro-rata allocation.

        WHAT IS NOT ATTRIBUTABLE, stated because the omission is
        deliberate: `matched_qty` and `pair_cost`. A matched pair can be
        one strategy's leg against another's, so pairing is a property of
        the MARKET and is reported there, not split between strategies.
        """
        out: Dict[str, Any] = {}
        for r in self._ledger["orders"].values():
            if r.get("market") != market:
                continue
            q, c = _dec(r.get("filled_qty")), _dec(r.get("filled_cost"))
            if q is None or c is None or q <= 0:
                continue
            who = str(r.get("strategy") or UNATTRIBUTED)
            side = r.get("side")
            if side not in C.SIDES:
                continue
            row = out.setdefault(who, {s: {"qty": ZERO, "cost": ZERO}
                                       for s in C.SIDES})
            row[side]["qty"] += q
            row[side]["cost"] += c
        for who, row in out.items():
            cost = row[C.UP]["cost"] + row[C.DOWN]["cost"]
            row["cost_total"] = cost
            row["filled_qty"] = row[C.UP]["qty"] + row[C.DOWN]["qty"]
            if up_won is None:
                row["redemption_total"] = None
                row["settled_net_usd"] = None
            else:
                red = row[C.UP]["qty"] if up_won else row[C.DOWN]["qty"]
                row["redemption_total"] = red
                row["settled_net_usd"] = red - cost
        return out

    def _resting(self, market: str, now: Optional[dt.datetime]
                 ) -> List[Dict[str, Any]]:
        """Our possibly-working orders in `market`, as the controller reads
        them. An UNCERTAIN order is included: it may be resting."""
        out = []
        for coid, r in sorted((c, row) for c, row in self._ledger["orders"].items()
                              if row["market"] == market and row["state"] in OPEN):
            left = D(r["qty"]) - D(r["filled_qty"])
            if left <= 0:
                continue
            made = _parse_utc(r.get("created_at"))
            age = ((now - made).total_seconds()
                   if now is not None and made is not None else 0.0)
            out.append({"id": coid, "side": r["side"], "price": D(r["price"]),
                        "qty": left, "age_s": max(0.0, age),
                        "reason": r.get("reason"),
                        #: a cancel in flight can still fill; the unified
                        #: controller counts it, every other mode ignores it
                        "cancel_pending": bool(r.get("cancel_requested"))})
        return out

    def recovery_history(self, market: str, now: Optional[dt.datetime]
                         ) -> Optional[Dict[str, Any]]:
        """This window's opt-in recovery orders, from our OWN ledger: how
        many were sent maker and taker, what they filled, and how long ago
        the first was sent. None when it cannot be read, and the
        controller then attempts no recovery."""
        try:
            rows = [r for r in self._ledger["orders"].values()
                    if r.get("market") == market
                    and r.get("reason") == C.RECOVERY_REASON]
            made = [_parse_utc(r.get("created_at")) for r in rows]
            if any(m is None for m in made) or (rows and now is None):
                return None
            return {
                "maker_sent": sum(1 for r in rows
                                  if r.get("post_only") is not False),
                "taker_sent": sum(1 for r in rows
                                  if r.get("post_only") is False),
                "filled_qty": _s(sum((D(r["filled_qty"]) for r in rows),
                                     ZERO)),
                "filled_usd": _s(sum((D(r["filled_cost"]) for r in rows),
                                     ZERO)),
                "first_age_s": (None if not rows else max(
                    0.0, (now - min(made)).total_seconds())),
                "campaign": self.recovery_campaign()}
        except Exception:                                  # noqa: BLE001
            return None

    def recovery_campaign(self) -> Dict[str, Any]:
        """Every recovery order of THIS campaign (created at or after the
        campaign document's `started_utc`), from our own ledger, for the
        controller's campaign guards:

        * `locked_loss_usd`: minus the recovery orders' net contribution,
          i.e. redemption less cost and fee, floored at 0. A settled market
          counts at its settled outcome. An unsettled one counts at the
          recovery leg's worst outcome, the hedge side losing, so
          settlement lag cannot hide a loss.
        * `expected_cost_usd`: the sum over filled recovery orders of
          filled qty x (price + fee - mid at send). Taker recovery pays a
          positive amount; maker recovery pays <= 0.

        RAISES when the campaign document, a row's time, or a filled
        row's recorded mid or fee cannot be read. The caller then returns
        no history and the controller attempts no recovery."""
        doc = campaign_loss_halt_doc()
        start = _parse_utc(doc.get("started_utc")) \
            if isinstance(doc, Mapping) else None
        if start is None:
            raise ValueError("CAMPAIGN_START_UNREADABLE")
        net, cost, markets = ZERO, ZERO, set()
        for r in self._ledger["orders"].values():
            if r.get("reason") != C.RECOVERY_REASON:
                continue
            made = _parse_utc(r.get("created_at"))
            if made is None:
                raise ValueError("RECOVERY_ROW_TIME_UNREADABLE")
            if made < start:
                continue
            markets.add(str(r.get("market")))
            q, c = D(r["filled_qty"]), D(r["filled_cost"])
            if q <= 0:
                continue
            meta = r.get("recovery") or {}
            fee = D(meta["fee_per_share"]) * q
            cost += c + fee - D(meta["mid"]) * q
            st = self._ledger["settled"].get(r.get("market"))
            won = st.get("up_won") if isinstance(st, Mapping) else None
            if isinstance(won, bool):
                pay = q if (r.get("side") == C.UP) == won else ZERO
            else:
                pay = ZERO
            net += pay - c - fee
        return {"episodes": len(markets),
                "locked_loss_usd": _s(max(ZERO, -net)),
                "expected_cost_usd": _s(cost)}

    def recovery_attribution(self, market: str,
                             up_won: Optional[bool] = None
                             ) -> Dict[str, Any]:
        """The opt-in recovery's orders in `market`, MAKER and TAKER
        accounted separately. Report only; this is not realized P&L.

        For each kind:
        * what was sent and what filled (qty, cost);
        * the fee recorded at send;
        * the EXPECTED trading cost at mid, i.e. filled qty x (price +
          fee - mid). This is recorded independently of the planned
          WORST-CASE improvement (`d_worst` at send) and of the fill
          fraction;
        * the recovery leg's own settled result, when the outcome is
          known.

        Venue fees are added by the session report, keyed by order id.
        Empty when the market has no recovery order."""
        out: Dict[str, Any] = {}
        for coid, r in sorted(self._ledger["orders"].items()):
            if r.get("market") != market \
                    or r.get("reason") != C.RECOVERY_REASON:
                continue
            meta = r.get("recovery") or {}
            kind = meta.get("kind") or (
                "TAKER" if r.get("post_only") is False else "MAKER")
            row = out.setdefault(kind, {
                "orders": [], "sent_qty": ZERO, "filled_qty": ZERO,
                "filled_cost_usd": ZERO, "recorded_fee_usd": ZERO,
                "expected_cost_at_mid_usd": ZERO,
                "planned_d_worst_usd": ZERO, "planned_d_ev_mid_usd": ZERO,
                "settled_leg_usd": None if up_won is None else ZERO})
            q, c = D(r["filled_qty"]), D(r["filled_cost"])
            fee_ps = _dec(meta.get("fee_per_share")) or ZERO
            mid = _dec(meta.get("mid"))
            row["orders"].append({
                "client_order_id": coid, "side": r.get("side"),
                "price": r.get("price"), "qty": r.get("qty"),
                "filled_qty": r["filled_qty"], "state": r.get("state"),
                "class": meta.get("class"),
                "d_worst": meta.get("d_worst"),
                "d_ev_mid": meta.get("d_ev_mid"),
                "worst_before": meta.get("worst_before"),
                "worst_after": meta.get("worst_after")})
            row["sent_qty"] += D(r["qty"])
            row["filled_qty"] += q
            row["filled_cost_usd"] += c
            row["recorded_fee_usd"] += fee_ps * q
            if mid is not None:
                row["expected_cost_at_mid_usd"] += c + fee_ps * q - mid * q
            row["planned_d_worst_usd"] += _dec(meta.get("d_worst")) or ZERO
            row["planned_d_ev_mid_usd"] += _dec(meta.get("d_ev_mid")) \
                or ZERO
            if up_won is not None:
                pay = q if (r.get("side") == C.UP) == bool(up_won) else ZERO
                row["settled_leg_usd"] += pay - c - fee_ps * q
        for row in out.values():
            for k, v in list(row.items()):
                if isinstance(v, Decimal):
                    row[k] = _s(v)
        return out

    def _seq(self, market: str) -> int:
        """How many of our orders in `market` have ended. The same intent
        keeps its id while its order is open and gets a new one after."""
        return sum(1 for r in self._ledger["orders"].values()
                   if r["market"] == market and r["state"] in TERMINAL)

    def coid(self, market: Any, seq: Any, side: Any, price: Any, qty: Any,
             slot: Any = 0) -> str:
        """This intent's one id. The SAME intent must hash the same, so a
        replayed decision is caught as DUPLICATE_INTENT instead of sent
        twice; a DIFFERENT intent must hash differently, or a legitimate
        order is refused as a duplicate.

        `slot` is which of the strategy's concurrent entries this is --
        always 0 outside ACCUMULATE, where accumulation deliberately rests
        several identical clips at once and `seq` alone cannot tell them
        apart. It is left out of the hashed string when it is 0, so every
        id this method produced before accumulation existed is unchanged.
        A slot is reused only after the order holding it went terminal,
        which has already moved `seq`, so no two orders collide."""
        px, q = _dec(price), _dec(qty)
        parts = [str(market), str(int(seq)), str(side),
                 _canon(px) if px is not None else str(price),
                 _canon(q) if q is not None else str(qty)]
        if int(slot) != 0:
            parts.append("s%d" % int(slot))
        raw = "|".join(parts)
        return COID_PREFIX + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    # ------------------------------------------------------------- arming

    def arming_refusal(self, market: Any, now: Any) -> Optional[str]:
        """Why nothing may be submitted for `market` at `now`, or None."""
        if os.environ.get(LIVE_ENV) != ARM_TOKEN:
            return "NOT_ARMED"
        configured = os.environ.get(MARKET_ENV)
        if not configured:
            return "MARKET_NOT_CONFIGURED"
        if not isinstance(market, str) or market != configured:
            return "MARKET_MISMATCH"
        if not market.startswith(MARKET_PREFIX):
            return "NOT_A_BTC5M_MARKET"
        raw = os.environ.get(NOT_AFTER_ENV)
        if raw is None or not raw.strip():
            return "NOT_AFTER_MISSING"
        deadline = _parse_utc(raw)
        if deadline is None:
            return "NOT_AFTER_UNREADABLE"
        at = _utc(now)
        if at is None:
            return "NOW_UNREADABLE"
        if at > deadline:
            return "NOT_AFTER_PASSED"
        #: HARD CAMPAIGN EXPIRY: the MIN of every configured deadline (env
        #: and documents), and no order for a window that ends after it.
        #: See src/l5_btc5m_hard_expiry.py (incident 2026-12-11).
        hx = HX.refusal(market, at)
        if hx:
            return hx
        #: WINDOW-BOUNDARY STOP (L5_BTC5M_BOUNDARY_STOP=ON only; unset, the
        #: first call returns None and nothing else is read). After a stop
        #: is requested no market without exposure may be opened; a market
        #: already held or working is not refused here and cancels never
        #: pass through this gate. See src/l5_btc5m_boundary_stop.py.
        if BSTOP.requested() is not None and BSTOP.market_opened(
                (getattr(self, "_ledger", None) or {}).get("orders"),
                market) is not True:
            return BSTOP.REASON
        if live_halt_engaged():
            return HALT_ENV
        if shadow_only_engaged():
            return SHADOW_ONLY_ENV
        if self.halted_reason:
            return "LEDGER_HALTED:%s" % self.halted_reason
        if self.transport is None:
            return "TRANSPORT_MISSING"
        if getattr(self.transport, "armed", None) is not True:
            return "TRANSPORT_NOT_ARMED"
        return None

    # ------------------------------------------------------ account-wide

    def _own_exposure(self) -> Dict[str, Decimal]:
        """Our resting notional and filled cost, unsettled markets only."""
        resting = filled = ZERO
        for r in self._ledger["orders"].values():
            if r["market"] in self._ledger["settled"]:
                continue
            filled += D(r["filled_cost"])
            if r["state"] in OPEN:
                resting += (D(r["qty"]) - D(r["filled_qty"])) * D(r["price"])
        return {"resting": resting, "filled": filled}

    def _own_exposure_by_state(self) -> Dict[str, Optional[Decimal]]:
        """`_own_exposure` with the open notional split: `resting` is what
        the venue acknowledged (LIVE); `uncertain` is everything whose
        outcome is not known (NEW, UNCERTAIN). Unreadable is None, which
        the reader refuses on."""
        try:
            rest = unc = filled = ZERO
            for r in self._ledger["orders"].values():
                if r["market"] in self._ledger["settled"]:
                    continue
                filled += D(r["filled_cost"])
                if r["state"] in OPEN:
                    left = (D(r["qty"]) - D(r["filled_qty"])) * D(r["price"])
                    if r["state"] == LIVE:
                        rest += left
                    else:
                        unc += left
            return {"resting": rest, "uncertain": unc, "filled": filled}
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return {"resting": None, "uncertain": None, "filled": None}

    def _cap_exempt(self, market: str, side: str, qty: Any) -> bool:
        """The opening-only checks' exemption. `_reduces_exposure` for every
        selector; with INVENTORY FIRST on, additionally the quantity-aware
        `_order_class` verdict, so a buy of the light side LARGER than the
        unmatched quantity (with what already works there) is counted as
        risk-adding. Only ever stricter, and only in that mode."""
        out = self._reduces_exposure(market, side, qty)
        if out and (inventory_first_on() or os.getenv(POSITION_CYCLE_ENV) == "ON"):
            try:
                out = bool(self._order_class(market, side, D(str(qty)))[1])
            except BaseException:                              # noqa: BLE001
                out = False
        return out

    def _independent_reducing(self, market: str, side: str, qty: Any) -> bool:
        """INDEPENDENT V1 ONLY: the class an order is counted under for the
        per-class bound on attempts given up before the POST. Exactly the
        quantity-aware `_cap_exempt` verdict (a buy of the light side no
        larger than the unmatched quantity); anything else is new risk."""
        return bool(self._cap_exempt(market, side, qty))

    def _reduces_exposure(self, market: str, side: str, qty: Any) -> bool:
        """True when this order buys the side we are NOT already long.

        Buying the complement of a held leg completes a pair and reduces
        worst-case loss; buying more of the held side adds risk. An
        unreadable inventory returns False, so an order of unknown effect
        is treated as risk-adding and must pass the gate.
        """
        try:
            inv = self.inventory(market)
            exp = C.exposure(inv, [])
            if exp is None:
                return False
            held = exp.get("unmatched_side")
            return bool(held) and str(side) != str(held)
        except BaseException:                              # noqa: BLE001
            return False

    #: HOW MANY per-order lookups one exposure read may make. A venue that
    #: omits the quantity on every row must not become an unbounded request
    #: storm on the submit path; past the bound the read refuses, which is
    #: where it started.
    FOREIGN_QTY_LOOKUP_MAX = 8

    def _foreign_remaining(self, vid: Any) -> Dict[str, Any]:
        """Remaining quantity for ONE foreign order, from `/v1/order/{id}`.

        READ-ONLY AND FAIL-CLOSED. Returns {"ok": True, "remaining": Decimal}
        only when the venue's own numbers are present, non-negative and
        mutually consistent. Every other outcome is {"ok": False, "why": ...}
        and the caller keeps its refusal.

        NOTHING HERE CLAIMS OWNERSHIP. It is called only for orders this
        ledger does NOT own, it submits nothing, cancels nothing, and the
        quantity it returns is charged at the foreign upper bound exactly as
        a readable row would be.

        CONSISTENCY IS CHECKED, not assumed. `leavesQuantity` is preferred,
        and where `quantity` and `cumQuantity` are also present their
        difference must agree with it -- a venue answer that contradicts
        itself is less trustworthy than no answer, so it refuses.
        """
        out: Dict[str, Any] = {"ok": False, "why": None}
        if vid is None or not str(vid).strip():
            out["why"] = "NO_VENUE_ORDER_ID"
            return out
        used = int(getattr(self, "_foreign_qty_lookups", 0))
        if used >= int(self.FOREIGN_QTY_LOOKUP_MAX):
            out["why"] = "LOOKUP_BUDGET_EXHAUSTED"
            return out
        self._foreign_qty_lookups = used + 1
        #: NO SECOND ALIAS. `t = self.transport` exists exactly once in this
        #: module and the architecture guard pins that, plus the fact that
        #: the alias only ever reads open_orders/positions. Aliasing here
        #: broke both clauses for no benefit, so this reads the attribute
        #: directly -- `order` is already in the guard's permitted set.
        if self.transport is None or not hasattr(self.transport, "order"):
            out["why"] = "NO_ORDER_READ_AVAILABLE"
            return out
        try:
            row = self.transport.order(str(vid))
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            out["why"] = "ORDER_READ_FAILED:%s" % type(exc).__name__
            return out
        if not isinstance(row, Mapping) or not row:
            out["why"] = "ORDER_READ_NOT_A_ROW"
            return out
        leaves = _dec(_first(row, ("leavesQuantity", "leaves_quantity")))
        total = _dec(_first(row, ("quantity", "orderQuantity")))
        cum = _dec(_first(row, ("cumQuantity", "cum_quantity",
                                "filledQuantity")))
        #: a derived value is used ONLY when leaves is absent
        derived = None
        if total is not None and cum is not None:
            if total < 0 or cum < 0 or cum > total:
                out["why"] = "ORDER_READ_QUANTITIES_INCOHERENT"
                return out
            derived = total - cum
        if leaves is None and derived is None:
            out["why"] = "ORDER_READ_NO_QUANTITY"
            return out
        if leaves is not None and leaves < 0:
            out["why"] = "ORDER_READ_NEGATIVE_LEAVES"
            return out
        if leaves is not None and derived is not None and leaves != derived:
            #: the venue disagreeing with itself is not a basis for charging
            #: a number against a risk limit
            out["why"] = "ORDER_READ_LEAVES_DISAGREES_WITH_FILLS"
            return out
        remaining = leaves if leaves is not None else derived
        out.update(ok=True, remaining=remaining, why=None,
                   basis=("leavesQuantity" if leaves is not None
                          else "quantity-cumQuantity"))
        return out

    def prime_step_account(self) -> Dict[str, Any]:
        """PRE-DECISION ACCOUNT READ (L5_BTC5M_PREDECISION_ACCOUNT_READ=ON
        only; see PREDECISION_ACCOUNT_ENV). Reads the venue's open-order and
        position lists (and buying power in REPORTED foreign mode) now, for
        the NEXT executor step to reuse. Off: nothing is read or kept."""
        self._primed_acct = None
        if not predecision_account_on():
            return {"primed": False, "why": "OFF"}
        _t = self._now()
        if self.transport is None or _t is None:
            return {"primed": False, "why": "NO_TRANSPORT_OR_CLOCK"}
        try:
            open_rows = self.transport.open_orders()
            pos_rows = self.transport.positions()
        except Exception as exc:                               # noqa: BLE001
            return {"primed": False,
                    "why": "READ_FAILED:%s" % type(exc).__name__}
        if not isinstance(open_rows, (list, tuple)) or not isinstance(
                pos_rows, (list, tuple)):
            return {"primed": False, "why": "ROWS_NOT_A_LIST"}
        bp = None
        if foreign_exposure_mode() == FOREIGN_REPORTED:
            bp = _buying_power(self.transport)   # None: not cached
        self._primed_acct = (_t.timestamp(), tuple(open_rows),
                             tuple(pos_rows), bp)
        _t2 = self._now()
        return {"primed": True, "buying_power": bp is not None,
                "read_s": (round(_t2.timestamp() - _t.timestamp(), 3)
                           if _t2 is not None else None)}

    def account_exposure(self) -> Dict[str, Any]:
        """Dollars at risk on the whole account, every market.

        Ours is exact: this ledger's resting notional plus filled cost.
        Everything else the venue lists is charged at $1.00 a contract.
        `unknown` is True when either list could not be read in full, and
        an unknown account refuses every submission.
        """
        own = self._own_exposure()
        #: PER-READ, not per-process. Left cumulative it would refuse every
        #: exposure read forever once eight lifetime lookups had happened,
        #: which is a slow-acting permanent halt rather than a bound.
        self._foreign_qty_lookups = 0
        out: Dict[str, Any] = {
            "own_usd": own["resting"] + own["filled"],
            "own_resting_usd": own["resting"], "own_filled_cost_usd": own["filled"],
            "other_usd": ZERO, "other_open_order_contracts": ZERO,
            "other_position_contracts": ZERO, "other_basis": FOREIGN_BASIS,
            "unknown": False, "unknown_reason": None}

        def unknown(why: str) -> Dict[str, Any]:
            out["unknown"], out["unknown_reason"] = True, why
            out["total_usd"] = out["own_usd"] + out["other_usd"]
            return out

        t = self.transport
        if t is None:
            return unknown("TRANSPORT_MISSING")
        _snap_on = step_account_snapshot_on() or predecision_account_on()
        _snap = getattr(self, "_step_acct_rows", None) \
            if _snap_on else None
        _mono = None
        if _snap_on:
            #: only with the flag on is the clock consulted at all, so the
            #: flag-off path is the original statement exactly
            _t = self._now()
            _mono = _t.timestamp() if _t is not None else None
        if (_snap is not None and _mono is not None
                and 0.0 <= _mono - _snap[0] <= STEP_ACCOUNT_SNAPSHOT_MAX_AGE_S):
            open_rows, pos_rows = list(_snap[1]), list(_snap[2])
            out["rows_source"] = "STEP_SNAPSHOT"
            out["rows_age_s"] = round(_mono - _snap[0], 3)
        else:
            try:
                open_rows, pos_rows = t.open_orders(), t.positions()
            except Exception as exc:                           # noqa: BLE001
                return unknown("ACCOUNT_READ_FAILED:%s" % type(exc).__name__)
            if (_snap_on and _mono is not None
                    and getattr(self, "_step_acct_armed", False)
                    and isinstance(open_rows, (list, tuple))
                    and isinstance(pos_rows, (list, tuple))):
                self._step_acct_rows = (_mono, tuple(open_rows),
                                        tuple(pos_rows))
        if not isinstance(open_rows, (list, tuple)) or not isinstance(
                pos_rows, (list, tuple)):
            return unknown("ACCOUNT_ROWS_NOT_A_LIST")
        our_vids = {r["venue_order_id"] for r in self._ledger["orders"].values()
                    if r.get("venue_order_id")}
        for row in open_rows:
            if not isinstance(row, Mapping):
                return unknown("OPEN_ORDER_ROW_UNREADABLE")
            cid = _first(row, ("clientOrderId", "client_order_id"))
            vid = _first(row, ("id", "order_id", "orderId"))
            if self.owns(cid) or (vid is not None and str(vid) in our_vids):
                continue                       # already counted, exactly
            left = _dec(_first(row, ("remainingQuantity", "remaining_qty",
                                     "leavesQuantity", "qty", "quantity")))
            if left is None or left < 0:
                #: THE OPEN-ORDERS LIST DOES NOT ALWAYS CARRY A QUANTITY.
                #: Measured 2026-11-19: the owner's hand-placed
                #: DT0VCZR013ZK came back with every one of those five
                #: fields absent, so account exposure read UNKNOWN and
                #: BTC5m refused every submission -- correctly, but
                #: permanently, because nothing was going to change that
                #: row.
                #:
                #: `/v1/order/{id}` is the authoritative single-order
                #: read and DOES carry quantity, cumQuantity and
                #: leavesQuantity. It is a GET and mutates nothing. This
                #: asks it, for FOREIGN orders only, and only when the
                #: list left the quantity unreadable.
                #:
                #: IT WIDENS NOTHING. The outcome is either a real number
                #: charged at the foreign $1-a-contract basis exactly as
                #: a readable row would be, or the same refusal as
                #: before. A missing, negative or self-contradictory
                #: answer is NOT read as zero.
                _looked = self._foreign_remaining(vid)
                if _looked.get("ok"):
                    left = _looked["remaining"]
                    out.setdefault("foreign_qty_recovered", []).append(
                        {"venue_order_id": str(vid), "remaining": str(left),
                         "source": "GET /v1/order/{id}",
                         "basis": _looked.get("basis")})
                else:
                    out["foreign_qty_lookup_failed"] = {
                        "venue_order_id": None if vid is None else str(vid),
                        "why": _looked.get("why")}
                    return unknown("OPEN_ORDER_QUANTITY_UNREADABLE")
            out["other_open_order_contracts"] += left
        for row in pos_rows:
            if not isinstance(row, Mapping):
                return unknown("POSITION_ROW_UNREADABLE")
            market = _first(row, ("marketSlug", "market_slug", "market", "slug"))
            if market is None or not str(market).strip():
                return unknown("POSITION_MARKET_UNREADABLE")
            #: THE DECIMAL FIELDS FIRST. The venue row carries both
            #: `qtyBought` and `qtyBoughtDecimal`; contracts here are
            #: fractional (0.05 clips) and the plain field is a WHOLE
            #: number. Observed 2026-11-21 06:23:17Z: with 0.39 bought and
            #: 0.56 sold in this lane's own market the plain fields read as
            #: 0 and 1, so 1 - 0.95 = 0.05 contracts were charged as a
            #: FOREIGN position for two steps. The same rounding reads a
            #: genuinely foreign 0.40 as 0 -- under-counting, which is the
            #: direction that matters. The account service has always read
            #: the decimal field first (`VENUE_POSITION_BOUGHT_KEYS`).
            bought = _dec(_first(row, ("qtyBoughtDecimal", "qtyBought")))
            sold = _dec(_first(row, ("qtySoldDecimal", "qtySold")))
            net = _dec(_first(row, ("netPositionDecimal", "netPosition",
                                    "net_position")))
            if bought is not None and sold is not None:
                held = abs(bought) + abs(sold)   # both outcome legs, gross
            elif net is not None:
                held = abs(net)
            else:
                return unknown("POSITION_QUANTITY_UNREADABLE")
            if str(market) not in self._ledger["settled"]:
                legs = self.inventory(str(market))
                held = max(ZERO, held - legs[C.UP]["qty"] - legs[C.DOWN]["qty"])
            out["other_position_contracts"] += held
        out["other_usd"] = FOREIGN_USD_PER_CONTRACT * (
            out["other_open_order_contracts"] + out["other_position_contracts"])
        out["total_usd"] = out["own_usd"] + out["other_usd"]
        return out

    # --------------------------------------------------------------- poll

    def _uncertain(self, coid: str, why: str) -> None:
        row = self._ledger["orders"][coid]
        row["state"], row["uncertain_reason"] = UNCERTAIN, why
        self._halt(HALT_ORDER, "%s:%s:%s" % (HALT_ORDER, coid, why))

    def _refresh_halt(self) -> None:
        """An order halt lifts only when no order is UNCERTAIN any more."""
        if self._ledger.get("halt_kind") != HALT_ORDER:
            return
        still = [c for c, r in sorted(self._ledger["orders"].items())
                 if r["state"] == UNCERTAIN]
        if not still:
            self._ledger["halt_kind"] = self._ledger["halted_reason"] = None
            # An exact-id read can clear the final uncertainty before this
            # existing halt check runs. Only now is the ledger usable again.
            for row in self._ledger["orders"].values():
                if row.get("ww_peak_pending"):
                    self._note_ww_peak(row)
        else:
            r = self._ledger["orders"][still[0]]
            self._ledger["halted_reason"] = "%s:%s:%s" % (
                HALT_ORDER, still[0], r.get("uncertain_reason"))

    def _order_read(self, vid: str, row: Dict[str, Any]) -> Any:
        """ONE exact-id order read, or (ORDER_READ_RETRY=ON) up to
        1 + len(ORDER_READ_RETRY_BACKOFF_S) reads of the SAME id, retrying
        only a read that raised. Read-only: never submits or cancels. The
        last exception is re-raised, so the caller fails closed exactly as
        with a single read. Every failed attempt is kept on the row."""
        if not order_read_retry_on():
            return self.transport.order(vid)
        sleep = getattr(self, "_read_retry_sleep", None)
        if sleep is None:
            import time
            sleep = time.sleep
        failed: List[str] = []
        last: Optional[BaseException] = None
        for wait in (0.0,) + tuple(ORDER_READ_RETRY_BACKOFF_S):
            if wait:
                sleep(wait)
            try:
                got = self.transport.order(vid)
            except Exception as exc:                           # noqa: BLE001
                failed.append(read_error_tag(exc))
                last = exc
                continue
            if failed:
                row.setdefault("read_retries", []).append(
                    {"failed": failed, "recovered": True})
            return got
        row.setdefault("read_retries", []).append(
            {"failed": failed, "recovered": False})
        assert last is not None
        raise last

    def _read(self, coid: str, fills: List[Dict[str, Any]], *,
              observed: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        """Read one of OUR orders by venue id and book what it says.

        The venue's cumulative quantity is the authority; the delta against
        what is already booked is the fill, so reading twice books once.
        """
        row = self._ledger["orders"][coid]
        vid = row.get("venue_order_id")
        row.pop("prepair_working_qty", None)
        row.pop("opening_queue_verified", None)

        def bad(why: str) -> Dict[str, Any]:
            self._uncertain(coid, why)
            return {"ok": False, "terminal": False, "filled": ZERO, "error": why}

        if not vid:
            return bad("NO_VENUE_ORDER_ID")
        try:
            # A retry confirmation may already have returned a fill.
            # Book that exact observation before any subsequent request.
            got = self._order_read(vid, row) if observed is None else observed
        except Exception as exc:                               # noqa: BLE001
            return bad("ORDER_READ_FAILED:%s" % type(exc).__name__)
        if not isinstance(got, Mapping):
            return bad("ORDER_ROW_UNREADABLE")
        # The generic poll also reads uncertain recovery orders. The same
        # conflicting reply cannot become evidence just because it recurs.
        retry_proof = row.get("reason") == TAKER_OPEN_COMPLETE_REASON and (
            row.get("zero_fill_retry_refused") is not None or ww_open_taker_retry_total())
        if first_check_active():
            fault = _retry_order_fault(got, row)
            if fault:
                return bad("FIRST_CHECK:" + fault)
        if retry_proof:
            fault = _retry_order_fault(got, row)
            if fault:
                row["zero_fill_retry_refused"] = fault
                return bad("ZERO_FILL_RETRY:" + fault)
        if (row.get("open_keep_bid_stop") == BAD_OPEN_LEAVES
                and str(_first(got, ("id", "orderId", "order_id"))) != str(vid)):
            return bad("ORDER_ROW_INCOHERENT:OPEN_KEEP_BID_ID")
        qty, booked = D(row["qty"]), D(row["filled_qty"])
        cum = _dec(got.get("cumQuantity"))
        if row.get("open_pair") and os.getenv("L5_BTC5M_OPEN_KEEP_BID") == "ON":
            # Observe before the incoherence exit, including NEW with zero leaves.
            _note_opening_read(row, got, vid, qty, booked, cum)
        if cum is None or cum < booked or cum > qty:
            return bad("ORDER_ROW_INCOHERENT")
        word = str(got.get("state") or "").upper()
        # a PENDING cancel has not ended anything yet
        ended = "PENDING" not in word and (
            any(w in word for w in ("CANCEL", "EXPIRED", "REJECTED"))
            or ("FILLED" in word and "PARTIAL" not in word))
        if got.get("leavesQuantity") is not None:
            leaves = _dec(got.get("leavesQuantity"))
            if ((leaves is None or leaves <= ZERO) and word == "ORDER_STATE_NEW"
                    and cum == ZERO and row.get("open_pair") and row.get("post_only") is True
                    and os.getenv("L5_BTC5M_OPEN_KEEP_BID") == "ON"):
                # An explicit contradiction cannot establish terminal status.
                # Preserve uncertainty and flag the pair for withdrawal.
                return bad(BAD_OPEN_LEAVES)
            if leaves is None or leaves < 0:
                return bad("ORDER_ROW_INCOHERENT")
            if leaves == 0 and not (ended or cum == qty):
                # nothing left, yet not ended and not filled: no such order
                return bad("ORDER_ROW_INCOHERENT")
            terminal = leaves == 0
        else:
            terminal = ended or cum == qty
        # THE VENUE'S OWN COMMISSION ON THIS ORDER, when it states one.
        # Recorded as reported (cumulative per order) and never estimated.
        _fee = _dec(got.get("commissionNotionalTotalCollected"))
        fee_changed = _fee is not None and _fee >= 0 and _fee != _dec(row.get("venue_fees"))
        if _fee is not None and _fee >= 0:
            _prev = row.get("venue_fees")
            if _prev is not None and _dec(_prev) != _fee:
                # A LATER READ STATING A DIFFERENT COMMISSION OVERRIDES the
                # earlier one, and the change is kept, never silently lost.
                row.setdefault("venue_fees_corrections", []).append(
                    {"from": _prev, "to": _s(_fee), "venue_state":
                     str(got.get("state") or "") or None})
            row["venue_fees"] = _s(_fee)
        _avg = _dec(got.get("avgPx"))
        if _avg is not None:
            row["venue_avg_px_wire"] = _s(_avg)
        if _TO().on() or _MH().on():
            #: TAKER OPENING / M only (absent otherwise): every fee, commission
            #: or rebate field the venue returns on this order, verbatim,
            #: so the gross fee and any rebate are kept apart in telemetry
            _ff = {str(k): (str(v)[:EVIDENCE_MAX_CHARS] if not isinstance(
                v, Mapping) else str(v.get("value"))[:EVIDENCE_MAX_CHARS])
                for k, v in got.items() if any(w in str(k).lower() for w in (
                    "rebate", "commission", "fee"))}
            if _ff:
                row["venue_fee_fields"] = _ff
        delta = cum - booked
        if delta > 0:
            # THE VENUE'S EXECUTION PRICE, NOT OUR LIMIT (2026-12-04, 1405z).
            # A crossing order fills at the book, which can be better than
            # its limit; booking the limit mis-states cost and the account
            # ledger then refuses the attestation. avgPx is the venue's
            # cumulative average for the order, in WIRE (YES) terms, so the
            # cumulative own cost is cum * own(avg) and this read books the
            # difference from what is already booked: partial fills at
            # several prices close exactly. A buy can never execute worse
            # than its limit; a row saying so is incoherent.
            own = venue_own_avg_price(row["side"], _avg)
            limit = D(row["price"])
            if own is not None and own > limit + FILL_PX_TOLERANCE:
                return bad("ORDER_FILL_PRICE_WORSE_THAN_LIMIT")
            if own is not None:
                cost = cum * own - D(row["filled_cost"])
                price = cost / delta
                row["fill_price_source"] = FILL_PX_VENUE
            else:
                price = limit
                cost = delta * price
                row["fill_price_source"] = FILL_PX_LIMIT
            row["filled_qty"] = _s(cum)
            row["filled_cost"] = _s(D(row["filled_cost"]) + cost)
            leg = self._ledger["inventory"].setdefault(
                row["market"], {}).setdefault(row["side"], {"qty": "0", "cost": "0"})
            leg["qty"] = _s(D(leg["qty"]) + delta)
            leg["cost"] = _s(D(leg["cost"]) + cost)
            #: the no-averaging-down anchor: OUR last fill price on this
            #: side. Written only while the guard is configured, so an
            #: unset guard leaves the ledger byte-identical.
            if straddle_no_avg_down_tol() is not None:
                leg["last_px"] = _s(price)
            fills.append({"client_order_id": coid, "venue_order_id": vid,
                          "market": row["market"], "side": row["side"],
                          "qty": delta, "price": price, "cost": cost})
            if vars(self).get("_oa_on"):
                #: OPENING ATTRIBUTION (log only; in memory): the venue's
                #: own time on the first fill row of this market
                try:
                    self.__dict__.setdefault("_oa_fill_ts", {}).setdefault(
                        row["market"], _LAT()._first_ts(
                            got, _LAT().FILL_TS_KEYS))
                except Exception:                              # noqa: BLE001
                    pass
            if _LAT().measure_on():
                #: C6 LATENCY (default off): the venue's own fill time
                if _LAT().detail_on():
                    _LAT().note_fill(self, got, coid, row["side"],
                                     row["market"])
                else:
                    _LAT().note_fill(self, got)
                if row.get("cancel_requested"):
                    _LAT().note_fill_in_flight(self, coid, delta)
        # A rejected cancellation can leave a maker working. Never drop its
        # hold or authorize a first-check IOC on a substring such as CANCEL.
        # Keep any confirmed fill above while waiting for coherent evidence.
        if first_check_active() and terminal:
            state = got.get("state")
            if _dec(got.get("leavesQuantity")) != ZERO or not (
                    (state == "ORDER_STATE_FILLED" and cum == qty)
                    or (state in ("ORDER_STATE_CANCELED", "ORDER_STATE_EXPIRED") and cum < qty)
                    or (state == "ORDER_STATE_REJECTED" and cum == ZERO)):
                return bad("FIRST_CHECK:TERMINAL_UNCONFIRMED")
        # Preserve an identity-checked fill above, but do not lift a halt
        # on a cancel rejection or any other ambiguous terminal response.
        if retry_proof and terminal and not (
                got.get("state") == "ORDER_STATE_CANCELED" or
                (got.get("state") == "ORDER_STATE_FILLED" and cum == qty)):
            row["zero_fill_retry_refused"] = "NOT_CANCELLED"
            return bad("ZERO_FILL_RETRY:NOT_CANCELLED")
        if terminal and _LAT().measure_on():
            _LAT().note_terminal(self, row["market"], coid)
        row["venue_state"] = word or None
        row["venue_evidence"] = venue_order_evidence(got)
        row["state"] = ((FILLED if cum == qty else CANCELLED) if terminal else LIVE)
        # Evidence for pre-pair adds and opening bid retention. Never infer
        # working size from a submit, a prior poll, or a contradictory read.
        # Booking, uncertainty and reservations use their usual rules.
        if not terminal and (os.getenv(POSITION_CYCLE_ENV) == "ON"
                             or os.getenv("L5_BTC5M_WW_PREPAIR_ACCUM") == "ON"
                             or os.getenv("L5_BTC5M_OPEN_KEEP_BID") == "ON"):
            echo = _first(got, ("id", "orderId", "order_id"))
            if (echo is not None and str(echo) == str(vid)
                    and _dec(got.get("leavesQuantity")) == qty - cum > ZERO
                    and ("quantity" not in got or _dec(got["quantity"]) == qty)):
                row["prepair_working_qty"] = _s(qty - cum)
        if (not terminal and row.get("open_pair") and os.getenv(OPEN_QUEUE_ENV) == "ON"
                and got.get("state") == "ORDER_STATE_NEW" and cum == ZERO
                and _dec(got.get("cumQuantity")) == ZERO
                and _dec(got.get("leavesQuantity")) == qty > ZERO
                and not _retry_order_fault(got, row)):
            row["opening_queue_verified"] = True
        # TERMINAL FEE EVIDENCE (start latency, 2026-12-04). The commission
        # stated by THIS read, when this read is the one that found the
        # order terminal -- the only value `Session.fees` may reuse without
        # asking the venue again. A terminal read with no readable fee
        # (missing, null, unparseable) leaves no evidence, so the report
        # reads the order back; a stated "0.0000" IS evidence of zero.
        # A non-terminal read's fee is never promoted to terminal evidence.
        if terminal and _fee is not None and _fee >= 0:
            row["venue_fees_terminal"] = _s(_fee)
        else:
            row.pop("venue_fees_terminal", None)
        row.pop("uncertain_reason", None)
        # A resting bid can fill after a newer order. Preserve the strongest
        # fee-inclusive floor actually observed, including partial fills. Only
        # the existing ledger write persists it. No additional venue request.
        if cum > 0 and (delta > 0 or fee_changed) and (self._winwin_two_sided_on() or inventory_first_on()):
            self._note_ww_peak(row)
        return {"ok": True, "terminal": terminal, "filled": delta, "error": None}

    def _note_ww_peak(self, row):
        if self._ledger.get("halt_kind") == HALT_ORDER:
            row["ww_peak_pending"] = True
            return
        observed = self._profit_lock_state(row["market"])
        if observed.get("ok"):
            row.pop("ww_peak_pending", None)
            floor = min(observed["qty"].values()) - sum(observed["cost"].values())
            if floor > observed.get("ww_observed_peak", ZERO):
                row["ww_observed_peak"] = _s(floor)

    def _locate(self, coid: str) -> None:
        """Find the venue id of an order whose submit gave none, by OUR
        client order id in the venue's open list. A read; sends nothing."""
        try:
            rows = self.transport.open_orders()
        except Exception:                                      # noqa: BLE001
            return
        for row in rows if isinstance(rows, (list, tuple)) else ():
            if (isinstance(row, Mapping) and _first(
                    row, ("clientOrderId", "client_order_id")) == coid):
                vid = _first(row, ("id", "order_id", "orderId"))
                if vid:
                    self._ledger["orders"][coid]["venue_order_id"] = str(vid)
                return
        if uncertain_recover_on():
            self._recover_uncertain(coid, rows)

    def _recover_uncertain(self, coid: str, open_rows: Any) -> None:
        """LOST-ACK DIAGNOSTIC (UNCERTAIN_RECOVER_ENV exactly ON; default off).

        Reads only, and records ONLY a note on the uncertain row. The venue
        takes and echoes no client order id, so ownership cannot be proven
        from its rows: an order that merely looks like ours may belong to
        another strategy or to the owner. This therefore NEVER writes
        `venue_order_id` -- the id `_read` books from and `_cancel` cancels
        by -- and the row, the halt and the reservation stay exactly as they
        were whatever is found. The note says how many unowned orders in
        the market were compared and how they compared, for the operator
        who has to resolve the row. Never submits or cancels."""
        row = self._ledger["orders"][coid]
        note: Dict[str, Any] = {"candidates": 0, "matched": 0, "incomplete": 0,
                                "why": None, "adopted": False}
        try:
            key = (row["market"], row["side"], D(row["price"]), D(row["qty"]))
            twins = [c for c, r in self._ledger["orders"].items()
                     if c != coid and not r.get("venue_order_id")
                     and r.get("state") in OPEN
                     and (r["market"], r["side"], D(r["price"]),
                          D(r["qty"])) == key]
            made = _parse_utc(row.get("created_at"))
            if twins:
                note["why"] = "TWIN_ROW"
            elif made is None:
                note["why"] = "NO_SEND_TIME"
            else:
                owned = {r.get("venue_order_id")
                         for r in self._ledger["orders"].values()}
                cand: List[str] = []
                for o in open_rows if isinstance(open_rows, (list, tuple)) else ():
                    if isinstance(o, Mapping) and o.get("marketSlug") == row["market"]:
                        cand.append(str(_first(o, ("id", "order_id", "orderId")) or ""))
                fn = getattr(self.transport, "recent_activities", None)
                if not callable(fn):
                    note["why"] = "NO_ACTIVITY_READ"
                    raise LookupError
                acts = fn(row["market"])
                if not isinstance(acts, (list, tuple)):
                    note["why"] = "ACTIVITY_UNREADABLE"
                    raise LookupError
                for a in acts:
                    tr = a.get("trade") if isinstance(a, Mapping) else None
                    if not isinstance(tr, Mapping) or tr.get("marketSlug") != row["market"]:
                        continue
                    agg = tr.get("isAggressor")
                    ex = tr.get("aggressorExecution" if agg is True else
                                "passiveExecution" if agg is False else "")
                    od = ex.get("order") if isinstance(ex, Mapping) else None
                    vid = (od.get("id") if isinstance(od, Mapping) else od) or (
                        ex.get("orderId") if isinstance(ex, Mapping) else None)
                    if vid:
                        cand.append(str(vid))
                cand = sorted({v for v in cand if v and v not in owned})
                note["candidates"] = len(cand)
                if len(cand) > UNCERTAIN_RECOVER_MAX_READS:
                    note["why"] = "TOO_MANY_CANDIDATES"
                    raise LookupError
                for vid in cand:
                    verdict = uncertain_order_matches(
                        row, made, vid, self.transport.order(vid))
                    note["matched"] += int(verdict == "MATCH")
                    note["incomplete"] += int(verdict == "INCOMPLETE")
                note["why"] = (
                    "INCOMPLETE" if note["incomplete"] else
                    "NO_MATCH" if not note["matched"] else
                    "AMBIGUOUS" if note["matched"] > 1 else
                    "UNIQUE_ATTRIBUTE_MATCH_NOT_PROOF")
        except LookupError:
            pass
        except Exception as exc:                               # noqa: BLE001
            note["why"] = "ERROR:%s" % type(exc).__name__
        row["recover_note"] = note

    def poll(self) -> Dict[str, Any]:
        """Read every one of OUR open orders and book new fills."""
        out: Dict[str, Any] = {"fills": [], "read": [], "uncertain": [],
                               "error": None}
        if not self._ledger_ok:
            out["error"] = self.halted_reason
            return out
        # OPEN_PROTECT_QUEUE: a queue verification belongs to the poll whose
        # read made it. A poll that reads nothing (no transport, or a row it
        # cannot ask about) must not leave an earlier step's, or an earlier
        # process's, flag standing. The key exists only with that switch on.
        for _r in self._ledger["orders"].values():
            _r.pop("opening_queue_verified", None)
        open_now = sorted(c for c, r in self._ledger["orders"].items()
                          if r["state"] in OPEN)
        if not open_now:
            return out
        if self.transport is None:
            out["error"] = "TRANSPORT_MISSING"
            return out
        for coid in open_now:
            row = self._ledger["orders"][coid]
            if not row.get("venue_order_id"):
                self._locate(coid)
            if not row.get("venue_order_id"):
                # nothing to ask the venue by: it stays UNCERTAIN, with the
                # reason it was given when its submit went unanswered
                out["uncertain"].append(coid)
                continue
            res = self._read(coid, out["fills"])
            (out["read"] if res["ok"] else out["uncertain"]).append(coid)
        self._refresh_halt()
        self._save_or_halt()
        return out

    # ------------------------------------------------------------- cancel

    def _cancel(self, coid: Any, now: Optional[dt.datetime],
                fills: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Cancel ONE order of ours by its exact venue id, then re-read it.

        The cancel's return value decides nothing: only the re-read does.
        A fill that beat the cancel is booked by that same re-read.
        """
        if not self.owns(coid):
            return {"id": coid, "refused": "NOT_OWNED"}
        row = self._ledger["orders"][coid]
        out: Dict[str, Any] = {"id": coid, "venue_order_id": row.get("venue_order_id"),
                               "market": row["market"], "side": row["side"],
                               "refused": None, "sent": False, "terminal": False,
                               "filled": ZERO, "cancel_error": None}
        if row["state"] in TERMINAL:
            out["terminal"] = True
            return out
        vid = row.get("venue_order_id")
        if not vid:
            out["refused"] = "NO_VENUE_ORDER_ID"
            return out
        if self.transport is None:
            out["refused"] = "TRANSPORT_MISSING"
            return out
        sent_at = _parse_utc(row.get("cancel_sent_at"))
        due = (sent_at is None or row.get("cancel_error") is not None
               or now is None
               or (now - sent_at).total_seconds() >= CANCEL_RESEND_S)
        if due:
            if _LAT().measure_on():
                _LAT().note_cancel_sent(self, coid)
            row["cancel_requested"] = True
            row["cancel_sent_at"] = now.isoformat() if now is not None else None
            try:
                self.transport.cancel(vid, market_slug=row["market"])
                row["cancel_error"] = None
            except Exception as exc:                           # noqa: BLE001
                # not a failure yet: the venue may already have retired it
                row["cancel_error"] = type(exc).__name__
            out["sent"], out["cancel_error"] = True, row["cancel_error"]
        res = self._read(coid, fills)
        out["terminal"], out["filled"] = res["terminal"], res["filled"]
        out["state"], out["read_error"] = row["state"], res["error"]
        #: C6 LATENCY (default off): the confirmation is timed inside
        #: `_read` (note_terminal), the exact-id re-read that proves it
        return out

    def _withdraw_bad_flat_pair(self, market, now, report):
        """A halt blocks new submits but cannot stop old bids from filling."""
        rows = [(c, r) for c, r in self._ledger["orders"].items()
                if r["market"] == market and r["state"] in OPEN]
        todo = [(c, r) for c, r in rows if r.get("open_keep_bid_stop") == BAD_OPEN_LEAVES]
        if not todo:
            if not any(r.get("uncertain_reason") == BAD_OPEN_LEAVES for _, r in rows):
                return False
            from src import l5_btc5m_winwin_seed as WW
            params = WW.surplus_params()
            pair = sorted(c for c, _ in rows)
            if (not WW.wholepos_surplus_on() or not self._winwin_two_sided_on()
                    or params == WW.INVALID or params["open_pair_ceiling"] <= ZERO
                    or WW.open_touch_ticks() is not None
                    or len(rows) != 2 or {r["side"] for _, r in rows} != set(C.SIDES)
                    or rows[0][1].get("venue_order_id") == rows[1][1].get("venue_order_id")
                    or any(v["qty"] for v in self.inventory(market).values())
                    or not all(r.get("open_pair") == pair and r.get("reason") == WW.REASON
                               and r.get("post_only") is True and _dec(r.get("filled_qty")) == ZERO
                               and self.owns(c) and self.owns_venue_order_id(r.get("venue_order_id"))
                               for c, r in rows)):
                return False
            todo = rows
            for _, r in todo:
                r["open_keep_bid_stop"] = BAD_OPEN_LEAVES
            self._save_or_halt()
        # Finish the withdrawal even if a fill races it. A later step can
        # manage actual inventory, but the flat opening must not restart.
        for c, _ in todo:
            result = self._cancel(c, now, report["fills"])
            if result.get("refused"):
                report["refused"].append({"order": {"op": "CANCEL", "id": c},
                                          "reason": result["refused"]})
            else:
                report["cancelled"].append(result)
        self._refresh_halt()
        self._save_or_halt()
        return True

    def _cancel_pending(self, market: str) -> List[str]:
        """Our orders in `market` asked to cancel and not yet read terminal."""
        return sorted(c for c, r in self._ledger["orders"].items()
                      if r["market"] == market and r["state"] in OPEN
                      and r.get("cancel_requested"))

    # --------------------------------------------------------------- place

    @staticmethod
    def _order_fault(order: Mapping[str, Any],
                     taker_ok: bool = False) -> Optional[str]:
        """Why this PLACE can never be sent by this adapter, or None.

        `taker_ok` defaults False, so every existing caller keeps the
        unconditional maker-only block. It is True only when the env
        switch is on, the order is a COMPLETION, and its all-in pair
        economics passed against executable depth -- see
        `completion_taker_fault`. The standing envelope refuses a
        crossing order separately in `may_submit`, so this is one of
        three gates and not the only one.
        """
        if order.get("post_only") is not True and not taker_ok:
            return "TAKER_NEVER_SENT"
        if order.get("intent") != "BUY":
            return "ONLY_MAKER_BUY_SENT"
        if order.get("side") not in C.SIDES:
            return "SIDE_UNREADABLE"
        price, qty = _dec(order.get("price")), _dec(order.get("qty"))
        if price is None or qty is None:
            return "ORDER_UNREADABLE"
        if not (PRICE_MIN <= price <= PRICE_MAX) or price % CENT != 0:
            return "PRICE_OFF_GRID"
        if qty < MIN_QTY:
            return "QTY_BELOW_MIN"
        if qty % CENT != 0:
            return "QTY_OFF_GRID"
        return None

    def _open_attr(self, market: str, now: Optional[dt.datetime],
                   t_in_window_s: Any,
                   report: Mapping[str, Any]) -> Dict[str, Any]:
        """OPENING ATTRIBUTION for the STEP record (log only, in memory, per
        market; present only with an opening-candidate switch or
        L5_BTC5M_OPEN_ATTRIBUTION=ON). Every `*_t` is the window time at
        the START of the step in which the fact was first seen, except
        first_fill_t (the venue's own fill time, when its row carries one).
        Separates entry timing (ready -> sent, held reasons), spread
        qualification (spread_at_entry_ticks) and fill reaction (first fill
        -> seen -> fallback evaluated -> cancel confirmed -> completion).
        No decision reads it."""
        mem = self.__dict__.setdefault("_oa_mem", {})
        a = mem.get(market)
        if a is None:
            if len(mem) > 8:
                mem.clear()
            a = mem[market] = {
                "opening_ready_t": None, "opening_held": {},
                "opening_held_s": None, "opening_sent_t": None,
                "spread_at_entry_ticks": None, "first_fill_t": None,
                "fill_seen_t": None, "fallback_eval_t": None,
                "cancel_confirm_t": None, "completion_t": None,
                "reprices": 0}
        t = _dec(t_in_window_s)
        ts = None if t is None else _s(D(t).quantize(D("0.01")))
        ww = report.get("winwin")
        ww = ww if isinstance(ww, Mapping) else {}
        if a["opening_ready_t"] is None and ww.get("open_ready"):
            a["opening_ready_t"] = ts
        held = ww.get("why") if ww.get("open_held") else None
        if held is None:
            held = next((r.get("reason") for r in report.get("refused") or ()
                         if str(r.get("reason")).startswith("OPEN_HELD:")),
                        None)
        if held:
            a["opening_held"][held] = a["opening_held"].get(held, 0) + 1
        if a["opening_sent_t"] is None and any(
                True for _p in report.get("placed") or ()):
            a["opening_sent_t"] = ts
            a["spread_at_entry_ticks"] = _MH().spread_ticks(
                getattr(self, "_step_book", None))
            r0 = _dec(a["opening_ready_t"])
            if t is not None and r0 is not None:
                a["opening_held_s"] = _s((t - r0).quantize(D("0.01")))
        if a["fill_seen_t"] is None and any(
                f.get("market") == market for f in report.get("fills") or ()):
            a["fill_seen_t"] = ts
            ft = (vars(self).get("_oa_fill_ts") or {}).get(market)
            if ft is not None and now is not None and t is not None:
                a["first_fill_t"] = _s((D(str(ft)) - D(str(
                    now.timestamp())) + t).quantize(D("0.01")))
        fb = (report.get("maker_hybrid") or {}).get("fallback") \
            if isinstance(report.get("maker_hybrid"), Mapping) else None
        fb = fb if isinstance(fb, Mapping) else {}
        if a["fallback_eval_t"] is None and "eval" in fb:
            a["fallback_eval_t"] = ts
        lc = fb.get("light_cancel")
        if a["cancel_confirm_t"] is None and (
                "fast_cancel_confirm" in fb
                or str(fb.get("outcome")).startswith("CANCEL_CONFIRMED")
                or (isinstance(lc, Mapping) and lc and all(
                    v == "CONFIRMED_TERMINAL" for v in lc.values()))):
            a["cancel_confirm_t"] = ts
        inv = self._ledger["inventory"].get(market) or {}
        q = {s_: _dec((inv.get(s_) or {}).get("qty", "0")) or ZERO
             for s_ in C.SIDES}
        if (a["completion_t"] is None and q[C.UP] > 0 and q[C.DOWN] > 0
                and abs(q[C.UP] - q[C.DOWN]) < MIN_QTY):
            a["completion_t"] = ts
        if (q[C.UP] > 0) != (q[C.DOWN] > 0) and ww.get("cancelled"):
            #: the existing controller re-pricing the missing leg
            a["reprices"] += 1
        return dict(a, opening_held=dict(a["opening_held"]))

    def _open_fill_ref(self, market: str) -> Optional[Dict[str, Any]]:
        """The window's first-fill record {t, light, bid} (Decimals or
        None), from memory or, after a restart, from the stamp on the
        opening's durable rows; None when there is none."""
        fr = (vars(self).get("_oc_fill_ref") or {}).get(market)
        if isinstance(fr, dict):
            return fr
        for _c, r in self._taker_open_rows(market):
            d_ = r.get("oc_fill_ref")
            if isinstance(d_, Mapping) and d_.get("light") in C.SIDES:
                fr = {"t": _dec(d_.get("t")), "light": d_.get("light"),
                      "bid": _dec(d_.get("bid"))}
                self.__dict__.setdefault("_oc_fill_ref", {})[market] = fr
                return fr
        return None

    def _open_fill_note(self, market: str, t_in_window_s: Any,
                        book: Any) -> None:
        """PATIENT MAKER / MOVE FROM FILL (default off; never an order).
        Called once per step, after the poll. While the market's inventory
        is balanced (flat included) it is marked seen-balanced; the FIRST
        step that then finds it one-sided is the step that first observes
        the first fill: its time and, from a readable book no older than a
        crossing order's book may be, the missing side's best bid are kept
        for the window -- in memory and stamped ONCE on the opening's own
        durable rows (`oc_fill_ref`; written only with a switch on), so a
        restart keeps them. One-sided with no balanced step seen before it
        in this process and no stamp: the record holds no time and no
        reference -> no early trigger, nothing held."""
        if self._open_fill_ref(market) is not None:
            return
        inv = self._ledger["inventory"].get(market) or {}
        q = {s_: _dec((inv.get(s_) or {}).get("qty", "0")) or ZERO
             for s_ in C.SIDES}
        seen = self.__dict__.setdefault("_oc_seen_balanced", set())
        if q[C.UP] == q[C.DOWN]:
            if len(seen) > 8:
                seen.clear()
            seen.add(market)
            return
        lt = C.DOWN if q[C.UP] > q[C.DOWN] else C.UP
        fresh = market in seen
        t, bid = (_dec(t_in_window_s) if fresh else None), None
        if fresh and isinstance(book, Mapping):
            bids = _MH().side_bids(book)
            try:
                age = float(book.get("age_s"))
            except (TypeError, ValueError):
                age = None
            if (bids is not None and age is not None
                    and 0 <= age <= TAKER_BOOK_MAX_AGE_S):
                bid = bids[lt]
        ref = self.__dict__.setdefault("_oc_fill_ref", {})
        if len(ref) > 8:
            ref.clear()
        ref[market] = {"t": t, "light": lt, "bid": bid}
        if t is not None:
            doc = {"t": _s(t), "light": lt,
                   "bid": None if bid is None else _s(bid)}
            dirty = False
            for _c, r in self._taker_open_rows(market):
                if r.get("open_pair") and r.get("oc_fill_ref") is None:
                    r["oc_fill_ref"] = dict(doc)
                    dirty = True
            if dirty:
                self._save_or_halt()

    def _open_recovery_pending(self, market: str, t: Decimal) -> bool:
        """Can the opening taker recovery still come for this market at
        window time `t`? The same facts `_mh_fallback_step` hands over on,
        read only: its switch and parameters are on and valid, `t` is not
        past its deadline (from the opening's placement, never past the add
        cutoff) and it has an order left. Anything unreadable: False."""
        from src import l5_btc5m_winwin_seed as WW
        MH = _MH()
        if MH.on():
            mcfg = MH.config() if MH.fallback_on() else None
        else:
            mcfg = (ww_open_taker_cfg() if (os.environ.get(
                "L5_BTC5M_WINWIN_SEED") or "").strip() == "ON" else None)
        if not isinstance(mcfg, dict):
            return False
        rows = self._taker_open_rows(market)
        if mcfg.get("open_states") and recovery_deadline_from_placement_on():
            _t0, _why = opening_placed_t0(market, rows, {
                c_ for c_, r in rows
                if r.get("reason") == WW.REASON and r.get("open_pair")})
            if _t0 is None:
                return False
            dl = min(_t0 + D(mcfg["fallback_deadline_s"]),
                     D(mcfg["ladder_until_s"]))
        elif mcfg.get("open_states"):
            _pt = [_dec(r.get("mh_placed_t")) for _c, r in rows
                   if r.get("reason") == WW.REASON and r.get("open_pair")
                   and r.get("mh_placed_t") is not None]
            _t0 = min([x for x in _pt if x is not None] or [ZERO])
            dl = min(_t0 + D(mcfg["fallback_deadline_s"]),
                     D(mcfg["ladder_until_s"]))
        else:
            dl = D(mcfg["fallback_deadline_s"])
        if t > dl:
            return False
        attempts = _opening_attempts(rows, mcfg)
        return attempts < 1 + int(mcfg["fallback_retries"])

    def _open_patient_elapsed(self, market: str, light: Any,
                              t_in_window_s: Any) -> Optional[Decimal]:
        """Seconds since the first opening fill was first observed, for the
        patient hold of the `light` side's opening leg. None = nothing is
        held (today's behaviour): the time is unknown; or the missing side's
        best bid now stands the recovery's own move ticks or more above its
        value at the first fill (a genuine post-fill move releases the
        hold, exactly as it releases the taker); or the controller's late
        completion has begun (t >= late_from_s: the hold never delays the
        late completion or any cutoff); or no taker recovery can still come
        (off or invalid, past its deadline, no order left) -- the hold only
        ever waits FOR that bounded recovery, never instead of the maker
        completion. Anything unreadable here: None."""
        t = _dec(t_in_window_s)
        fr = self._open_fill_ref(market)
        if t is None or fr is None or fr.get("light") != light \
                or fr.get("t") is None:
            return None
        try:
            from src import l5_btc5m_winwin_seed as WW
            if t >= D(WW.config()["late_from_s"]):
                return None
            if not self._open_recovery_pending(market, t):
                return None
        except Exception:                                      # noqa: BLE001
            return None
        bids = _MH().side_bids(getattr(self, "_step_book", None))
        if fr.get("bid") is not None and bids is not None:
            mcfg = _MH().config() if _MH().on() else ww_open_taker_cfg()
            k = (mcfg if isinstance(mcfg, dict) else _MH().DEFAULTS)[
                "fb_move_ticks"]
            if bids[light] - fr["bid"] >= CENT * k:
                return None
        return t - fr["t"]

    def _open_gate_hold(self, market: str) -> Optional[str]:
        """OPENING CANDIDATE GATES (default off -> always None). The reason
        this step may not START the window's inventory, or None. Applies
        only while the market holds no inventory AND no open order of ours
        (so a completion, a re-price beside a resting or filled leg, the
        taker recovery and every cancel are never held). The verdict is one
        per step, so an opening pair is held or admitted whole."""
        g = vars(self).get("_open_gate")
        if not isinstance(g, dict) or not g.get("hold"):
            return None
        inv = self._ledger["inventory"].get(market) or {}
        if any((_dec((inv.get(s_) or {}).get("qty", "0")) or ZERO) != 0
               for s_ in C.SIDES):
            return None
        if any(r.get("market") == market and r.get("state") in OPEN
               for r in self._ledger["orders"].values()):
            return None
        return str(g["hold"])

    def _winwin_protect_fault(self, market: str,
                              now: Optional[dt.datetime]) -> Optional[str]:
        """Why no inventory may be added because the window is PROTECTED,
        or None. Protected = both sides held and the ledger's own
        worst-case settlement loss (`market_worst_loss`: filled cost incl.
        fees, every possibly-working order at full cost) is <= 0, i.e. the
        payoff is >= 0 under BOTH outcomes. A stranded leg, a losing
        opening or any negative outcome is not protected: R10b recovery,
        accumulation, complements, pivot and rebalancing run unchanged."""
        inv = self._ledger["inventory"].get(market) or {}
        if not all((_dec((inv.get(s_) or {}).get("qty", "0")) or ZERO) > 0
                   for s_ in C.SIDES):
            return None
        #: NOT A LOSS LIMIT: a rule about when to stop adding. It reads the
        #: figure it always has (fees in it only when `inventory()` carries
        #: them); counting them here would protect LATER, i.e. add more.
        worst = self.market_worst_loss(market, now)
        if worst is None:
            return "WINWIN_PROTECT_PAYOFF_UNREADABLE"
        return "WINWIN_PROTECTED" if worst <= 0 else None

    def _place(self, market: str, order: Mapping[str, Any],
               now: Optional[dt.datetime], report: Dict[str, Any],
               defer: Optional[List[Any]] = None) -> None:
        """`defer` (L5_BTC5M_SIMUL_OPEN only): every check, the claim, the
        reservation and ledger row happen here. A fast pair persists both
        linked rows together before either preview. Only the venue POST and
        its post-processing are handed back
        as (send, finish) so the opening legs can be sent concurrently.
        None (always, unless that flag) is the original single path."""
        # Timing only. No order data or identifiers are handed to the clock.
        trace_deferred = defer is not None and _LAT().detail_on()
        if trace_deferred:
            _LAT().note_prepare(self, "start", order.get("side"))

        def refuse(why: str, **more: Any) -> None:
            report["refused"].append(dict(more, order=dict(order), reason=why))
            if why in CAMPAIGN_TERMINAL_REFUSALS \
                    and getattr(self, "_campaign_terminal", None) is None:
                _d = more.get("detail") if isinstance(
                    more.get("detail"), Mapping) else {}
                self._campaign_terminal = {
                    "reason": why, "campaign_id": _d.get("campaign_id"),
                    "loss_basis": _d.get("loss_basis"),
                    "gross_lost_usd": _d.get("gross_lost_usd"),
                    "gross_room_usd": _d.get("gross_room_usd"),
                    "max_loss_usd": _d.get("max_loss_usd"),
                    "market": market,
                    "at": now.isoformat() if now is not None else None,
                    "logged": False}
            #: SUBMIT_UNCERTAIN is logged at the venue call with its cause
            if why != "SUBMIT_UNCERTAIN" and submit_evidence_log_on():
                try:
                    emit_submit_evidence(SUBMIT_OUTCOME_GUARD_REFUSED, {
                        "market": market,
                        "client_order_id": more.get("client_order_id"),
                        "side": order.get("side"),
                        "price": str(order.get("price")),
                        "qty": str(order.get("qty")),
                        "post_only": order.get("post_only"),
                        "refusal": why,
                        **_reservation_loss_evidence(
                            why, more.get("detail"), report.get("exposure", {}),
                            getattr(self, "_step_loss_room", None)),
                        **_accum_evidence_fields(order)},
                        getattr(self, "_step_id", None),
                        getattr(self, "_accum_arm", None))
                except Exception:                              # noqa: BLE001
                    pass

        #: WIN-WIN PROTECTION (L5_BTC5M_WINWIN_PROTECT=ON; default off,
        #: R10b unchanged). Refuse-only: once both settlement outcomes are
        #: >= 0 on the ledger's worst case, no further inventory is added
        #: this window. Otherwise every R10b path proceeds unchanged.
        if winwin_protect_on():
            _wp = self._winwin_protect_fault(market, now)
            if _wp:
                return refuse(_wp)
        #: OPENING CANDIDATE GATES (default off: one attribute read). The
        #: backstop for every path that could start a window's inventory;
        #: it only refuses.
        if vars(self).get("_open_gate") is not None:
            _oh = self._open_gate_hold(market)
            if _oh:
                return refuse(_oh)
        #: THE CROSSING PERMISSION, computed here and nowhere else. A
        #: maker order never reaches any of this. Held inventory comes
        #: from our OWN ledger so the first leg's cost cannot be supplied
        #: by the caller.
        #: ONLY A COMPLETION ENTERS THE NEW PATH. Any other crossing order
        #: -- a SELL, an exit, a flip, a taker entry -- falls through to
        #: `_order_fault` and keeps its original TAKER_NEVER_SENT refusal,
        #: unchanged. Narrowing it here rather than inside the gate keeps
        #: every pre-existing refusal reason exactly as it was.
        taker_ok = False
        if (order.get("post_only") is not True
                and str(order.get("reason")) in TAKER_COMPLETION_REASONS):
            if not taker_completion_allowed():
                return refuse("TAKER_COMPLETION_DISABLED")
            if not isinstance(order.get("book"), Mapping):
                #: THE BOOK THIS STEP WAS PRICED ON, from the step itself
                #: and never from the caller: the completing side's offer
                #: (DOWN's is 1 - UP's bid), its displayed size and age.
                order = dict(order, book=completion_book(
                    order.get("side"), getattr(self, "_step_book", None)))
            inv = self.inventory(market)
            opp = C.DOWN if order.get("side") == C.UP else C.UP
            leg = inv.get(opp) or {}
            held_qty = _dec(leg.get("qty")) or ZERO
            want = _dec(order.get("qty")) or ZERO
            #: DEAREST-LOT basis for exactly the quantity being completed
            basis = self.dearest_basis(market, opp, want)
            #: our own working quantity on the COMPLETING side
            working = sum((o["qty"] for o in self._resting(market, now)
                           if o.get("side") == order.get("side")), ZERO)
            tf = completion_taker_fault(order, held_qty, basis, working)
            if tf:
                return refuse(tf)
            taker_ok = True
        elif (order.get("post_only") is not True
              and str(order.get("reason")) == C.RECOVERY_REASON):
            #: THE OPT-IN RECOVERY CROSS, under its OWN switch and its own
            #: checks on our own ledger. Off unless
            #: L5_BTC5M_RECOVERY_TAKER=YES; the envelope's taker_allowed
            #: is still required separately by `may_submit`.
            if not recovery_taker_allowed():
                return refuse("RECOVERY_TAKER_DISABLED")
            _rbook = order.get("book") if isinstance(
                order.get("book"), Mapping) else completion_book(
                    order.get("side"), getattr(self, "_step_book", None))
            working = sum((o["qty"] for o in self._resting(market, now)
                           if o.get("side") == order.get("side")), ZERO)
            tf = recovery_taker_fault(
                order, self.inventory(market), working, _rbook,
                self.params.straddle_recovery_max_usd,
                max(self.params.straddle_recovery_fee_coef,
                    taker_fee_coef_floor() or ZERO),
                self.params.straddle_recovery_depth_haircut)
            if tf:
                return refuse(tf)
            taker_ok = True
        elif (order.get("post_only") is not True
              and str(order.get("reason")) == TAKER_OPEN_REASON):
            #: THE TAKER OPENING PAIR (L5_BTC5M_TAKER_OPEN=YES only): the
            #: one narrowly scoped exception to the taker-ENTRY ban. Only a
            #: leg the executor's own planner priced THIS step (exact side,
            #: price and qty, single use) under every gate of
            #: `_taker_open_step` passes; `_taker_open_place_fault` re-checks
            #: the switch, the params, the envelope grant and the probe here.
            tf = self._taker_open_place_fault(market, order, now)
            if tf:
                return refuse(tf)
            taker_ok = True
        elif (order.get("post_only") is not True
              and str(order.get("reason")) == TAKER_OPEN_COMPLETE_REASON):
            #: M's TAKER FALLBACK (L5_BTC5M_MAKER_HYBRID=YES and
            #: L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK=YES only): exactly the leg
            #: its planner priced this step, and never while any other order
            #: of ours rests on that side (no over-completion)
            tf = self._mh_fallback_place_fault(market, order, now)
            if tf:
                return refuse(tf)
            taker_ok = True
        elif (order.get("post_only") is not True
              and str(order.get("reason")) == MH_CYCLE_TAKER_REASON):
            #: M's SUBSEQUENT-CYCLE TAKER (L5_BTC5M_MAKER_HYBRID=YES and
            #: L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK=YES only): exactly the
            #: leg its planner priced this step, never beside a same-side
            #: resting order of ours
            tf = self._mh_cycle_taker_place_fault(market, order, now)
            if tf:
                return refuse(tf)
            taker_ok = True
        fault = self._order_fault(order, taker_ok)
        if fault:
            return refuse(fault)
        if first_check_active():
            fault = first_check_order_fault(getattr(self, "_step_book", None),
                                            order["price"], order["qty"], taker_ok)
            if fault:
                return refuse(fault)
        if (os.getenv(FIRST_RUNG_ENV) == "ON" and STRATEGY == ORIGIN.BTC5M
                and order.get("post_only") is True and _dec(order["qty"]) == CENT
                and order.get("reason") == "WINWIN_SEED"):
            # Revalidate small maker orders, including a subsequent complement,
            # on the current book. Missing venue terms never imply 0.01.
            from src import l5_venue_constraints as VC
            spec = VC.from_book(getattr(self, "_step_book", None))
            reason = VC.check_order(order["price"], order["qty"], spec)
            if reason:
                return refuse(reason)
        #: POST-ONLY GUARD ON THE AUTHENTICATED BOOK; see
        #: `auth_post_only_guard`.
        _, _gref, _ = auth_post_only_guard(
            order, getattr(self, "_step_book", None))
        if _gref:
            return refuse(_gref)
        side, price, qty = order["side"], _dec(order["price"]), _dec(order["qty"])
        slot = order.get("slot") or 0
        coid = self.coid(market, self._seq(market), side, price, qty, slot)
        if coid in self._ledger["orders"]:
            return refuse("DUPLICATE_INTENT", client_order_id=coid)
        pending = self._cancel_pending(market)
        if pending:
            return refuse("CANCEL_PENDING", waiting_on=pending)
        if len(self.live_orders()) >= self.max_live_orders:
            return refuse("MAX_LIVE_ORDERS")
        exp = C.exposure(self.inventory(market), self._resting(market, now))
        notional = price * qty
        if exp is None:
            return refuse("EXPOSURE_UNREADABLE")
        #: OPENINGS ONLY. A hedge/completion REDUCES risk, and refusing it
        #: would convert held inventory into inventory that cannot be
        #: closed -- the same asymmetry the sports lane's
        #: is_completion_stage draws. `klass` is computed below for the
        #: authorization claim; the cheap structural test is whether this
        #: order buys the side we are already long.
        if not self._cap_exempt(market, side, qty):
            _mer = measured_entry_refusal()
            if _mer:
                return refuse(_mer)
            #: A CONFIGURED CLIP THAT CANNOT BE HONOURED REFUSES, rather than
            #: silently reverting to the $0.10 default -- which, for a value
            #: BELOW the floor, traded 125x the size that was asked for.
            #: Openings only: a completion or hedge reduces risk and must not
            #: be blocked by the size of an entry it is not.
            _cur = clip_usd_refusal(
                STRADDLE_CLIP_MAX_USD
                if self.params.entry_mode == C.STRADDLE else CLIP_MAX_USD)
            if _cur:
                return refuse(_cur)
        _independent_sent = _independent_stop = _independent_class = None
        if inventory_first_on():
            from src import l5_btc5m_winwin_seed as _seed
            _cfg = _seed.config()
            if isinstance(_cfg, dict) and _cfg.get("independent_v1"):
                _ind_cn = cycle_window_counts(self._ledger["orders"], market)
                _independent_sent = _ind_cn["sent"]
                _limit = inventory_first_window_cap(os.environ)
                if not _limit or _independent_sent >= _limit + CYCLE_REDUCING_SEND_BUDGET:
                    return refuse("WINDOW_ORDER_CAP", sent=_independent_sent, cap=_limit)
                _independent_stop = 270
                #: THE GAP-REDUCING CLASS HAS ITS OWN ATTEMPT BOUND. An order
                #: given up before the POST spends no send; without this a
                #: cover whose pre-send read keeps differing is attempted on
                #: every step. Counted from the durable rows (the class is
                #: written on the row), so a restart does not reset it.
                _ind_cx = self._independent_reducing(market, side, qty)
                if _ind_cx and _ind_cn["aborted_reducing"] >= WINDOW_ABORT_LIMIT:
                    return refuse("WINDOW_PRESEND_ABORT_CAP",
                                  aborted=_ind_cn["aborted_reducing"],
                                  cap=WINDOW_ABORT_LIMIT, reducing=True)
                _independent_class = {
                    CYCLE_CLASS_KEY: CYCLE_REDUCE if _ind_cx else CYCLE_RISK}
        _cyc = None
        if os.getenv(POSITION_CYCLE_ENV) == "ON":
            # Per-class budgets of this profile, from the durable rows.
            _cn = cycle_window_counts(self._ledger["orders"], market)
            _cx = self._cap_exempt(market, side, qty)
            _cw = window_order_cap()
            if _cw[1] or _cw[0] is None:
                return refuse(_cw[1] or "WINDOW_ORDER_CAP_UNREADABLE",
                              env=WINDOW_ORDER_CAP_ENV)
            if taker_ok:
                # One crossing per window, only to cover a confirmed gap.
                # A recorded attempt of any outcome spends it.
                if (_cn[CYCLE_TAKER] >= CYCLE_TAKER_SEND_LIMIT or not _cx
                        or order.get("reason") != TAKER_OPEN_COMPLETE_REASON):
                    return refuse("WINDOW_TAKER_LIMIT", taker=_cn[CYCLE_TAKER],
                                  cap=CYCLE_TAKER_SEND_LIMIT)
                if cycle_reentry_counts(self._ledger["orders"], market)["sent"] > 0:
                    # WINWIN_SURPLUS_REENTRY_V1: a re-entry that was SENT (a
                    # row that is not a confirmed pre-send abort) is covered
                    # by the maker complement only, never by the crossing
                    # order. Read from the rows whatever the setting says
                    # now: no such row exists unless that rule was on.
                    return refuse("WINDOW_TAKER_LIMIT", taker=_cn[CYCLE_TAKER],
                                  cap=CYCLE_TAKER_SEND_LIMIT, reentry="REENTRY_NO_CROSSING")
                if _cn["sent"] - _cw[0] >= CYCLE_REDUCING_SEND_BUDGET:
                    return refuse("WINDOW_REDUCING_BUDGET", sent=_cn["sent"],
                                  cap=_cw[0] + CYCLE_REDUCING_SEND_BUDGET, taker=True)
                # The per-contract loss bound once more, on the confirmed
                # inventory at send time, the heavy leg's commission included.
                try:
                    _hv = C.DOWN if side == C.UP else C.UP
                    _legs = self.inventory(market)
                    _hfee = ZERO if straddle_payoff_sizing() else (
                        self.fees_paid(market).get(_hv) or ZERO)
                    _pcf = first_check_per_contract_fault(
                        price, qty, _legs[_hv]["qty"], _legs[_hv]["cost"] + _hfee,
                        _TO().per_contract_loss())
                except Exception:                              # noqa: BLE001
                    _pcf = "FIRST_CHECK_PER_CONTRACT_UNREADABLE"
                if _pcf:
                    return refuse(_pcf, taker=True)
                _cyc = {CYCLE_CLASS_KEY: CYCLE_TAKER}
            else:
                _cyc = {CYCLE_CLASS_KEY: CYCLE_REDUCE if _cx else CYCLE_RISK}
                if cycle_replaces_unfilled(self._ledger["orders"], market, side):
                    if _cn["replaced"] >= CYCLE_UNFILLED_REPLACE_LIMIT:
                        return refuse("WINDOW_UNFILLED_REPLACE_LIMIT",
                                      replaced=_cn["replaced"],
                                      cap=CYCLE_UNFILLED_REPLACE_LIMIT)
                    _cyc[CYCLE_REPLACE_KEY] = True
                # Sends beyond the fourth are reducing by construction (new
                # risk is refused there below), so the durable count of them
                # is the total sent less the limit.
                if _cx and _cn["sent"] - _cw[0] >= CYCLE_REDUCING_SEND_BUDGET:
                    return refuse("WINDOW_REDUCING_BUDGET", sent=_cn["sent"],
                                  cap=_cw[0] + CYCLE_REDUCING_SEND_BUDGET)
                if _cx and _cn["aborted_reducing"] >= WINDOW_ABORT_LIMIT:
                    return refuse("WINDOW_PRESEND_ABORT_CAP",
                                  aborted=_cn["aborted_reducing"],
                                  cap=WINDOW_ABORT_LIMIT, reducing=True)
        _wcap, _wbad = window_order_cap()
        if not self._cap_exempt(market, side, qty):
            if _wbad:
                return refuse(_wbad, env=WINDOW_ORDER_CAP_ENV)
            # Count all sent rows.
            # A local abort costs
            # no send slot. Cycle
            # and independent modes
            # require confirmation
            # before omitting it.
            _sent = (_cn["sent"] if _cyc is not None else
                     sum(1 for r in self._ledger["orders"].values()
                         if r.get("market") == market
                         and not r.get("presend_abort")))
            if _independent_sent is not None:
                # Preserve the quantity-aware role check above. New risk
                # crossing a phase boundary in preview must be reconsidered.
                _sent = _independent_sent
                _independent_stop = 240 if qty > D(".05") else 260
            _rex: Dict[str, Any] = {}
            _rmk = None
            if _cyc is not None and _wcap is not None and _sent >= _wcap:
                #: WINWIN_SURPLUS_REENTRY_V1 (position cycle, its own setting;
                #: absent = `_rmk` stays None, `_rex` empty and the ceiling
                #: below refuses as it always did): ONE named exception to
                #: the ceiling, checked whole on the confirmed state now.
                _ren, _rebad = cycle_reentry_limit()
                if _rebad:
                    _rex = {"reentry": "REENTRY_SETTING_INVALID"}
                elif _ren is not None:
                    _rname, _rmk = self._cycle_reentry_place_fault(market, side, qty, price)
                    if _rname is not None or not _rmk:
                        _rex, _rmk = {"reentry": _rname or "REENTRY_UNREADABLE"}, None
            if _rmk:
                _cyc.update(_rmk)
            else:
                if _wcap is not None and _sent >= _wcap:
                    return refuse("WINDOW_ORDER_CAP", sent=_sent, cap=_wcap,
                                  note="orders that reduce unmatched inventory "
                                       "are not refused by this ceiling", **_rex)
            #: THE ABORTED ATTEMPTS HAVE THEIR OWN BOUND, in every mode and
            #: with or without a configured ceiling: they do not spend the
            #: ceiling above, and they are not unlimited either.
            _aborts = (_cn["aborted"] if _cyc is not None else
                       sum(1 for r in self._ledger["orders"].values()
                           if r.get("market") == market
                           and r.get("presend_abort")))
            if _aborts >= WINDOW_ABORT_LIMIT:
                return refuse("WINDOW_PRESEND_ABORT_CAP", aborted=_aborts,
                              cap=WINDOW_ABORT_LIMIT, sent=_sent)
            if _cyc is not None:
                # The crossing order's actual commission must be verified
                # on a terminal read before any further new risk.
                _rf = self.cycle_recovery_fee(market)
                if _rf["state"] in (RECOVERY_FEE_UNVERIFIED, RECOVERY_FEE_EXCEEDED):
                    return refuse("WINDOW_RECOVERY_FEE_" + _rf["state"], rows=_rf["rows"])
        _own_cap = self.own_exposure_cap()
        if exp["total_exposure_usd"] + notional > _own_cap:
            return refuse("BTC5M_EXPOSURE_CAP",
                          exposure_usd=exp["total_exposure_usd"],
                          cap_usd=_own_cap)
        _rc = getattr(self, "_step_ceiling", None)
        if _rc is not None and exp["total_exposure_usd"] + notional > _rc \
                and not (exp.get("unmatched_side")
                         and str(side) != str(exp.get("unmatched_side"))
                         and _dec(qty) is not None
                         and _dec(qty) <= exp.get("unmatched_qty", ZERO)):
            #: THE ROOM-BOUND CEILING of this step (min of the approved
            #: ceiling and the account's remaining loss room). Only an
            #: order that completes unmatched inventory -- and lowers the
            #: worst case -- may pass it.
            return refuse("BTC5M_ROOM_CEILING",
                          exposure_usd=exp["total_exposure_usd"],
                          cap_usd=_rc)
        intent = {"client_order_id": coid, "market": market, "side": side,
                  "price": _s(price), "qty": _s(qty), "mode": "MAKER",
                  "post_only": True, "action": "BUY",
                  "reason": order.get("reason")}
        if taker_ok:
            #: THE CROSS MUST BE SENT AS ONE. The intent was hard-coded
            #: MAKER/post_only, so a completion that passed every taker
            #: gate still reached the venue as post-only at or through
            #: the offer -- rejected, never filled -- and `may_submit`
            #: judged it as maker, never consulting the envelope's
            #: taker_allowed. `taker_ok` is True only for a
            #: STRADDLE_COMPLETION that passed `completion_taker_fault`,
            #: or an opt-in STRADDLE_RECOVERY that passed
            #: `recovery_taker_fault`.
            intent.update(mode="TAKER", post_only=False)
            if first_check_active() and order.get("reason") == TAKER_OPEN_COMPLETE_REASON:
                # A crossing GTC plus a subsequent client cancellation can
                # leave an order resting. Request native IOC on this profile.
                # The existing exact-id reconciliation is still mandatory.
                intent["btc5m_first_check_ioc"] = True
        blocked = self.arming_refusal(market, now)
        if blocked:
            report["would_submit"].append(dict(intent, blocked_by=blocked))
            return None
        # Pin the original upper bound. A later configuration change may
        # shorten a deadline during preview but must never extend this one.
        cutoff = HX.effective()["expiry"]
        start = HX.slug_window_start(market)
        # Pin the order's role before reserving it. A slow pre-send read
        # cannot extend either phase, even if deployment settings change.
        cycle_stop_s = None
        if os.getenv(POSITION_CYCLE_ENV) == "ON":
            cycle_stop_s = (CYCLE_RUNNER_STOP_S if self._cap_exempt(market, side, qty)
                            else CYCLE_ADD_STOP_S)
        # Capture on the executor thread. The transport calls _order_check
        # again after preview and limiter wait, immediately before HTTP.
        maker_proof = None
        if cycle_stop_s is not None and intent.get("post_only") is True:
            iq = getattr(self, "_if_quote", None) or {}
            if iq.get("market") == market:
                maker_proof = iq.get("auth_book_proof")
        recovery_end = recovery_age = timed_until = None
        if intent["reason"] == TAKER_OPEN_COMPLETE_REASON:
            recovery = getattr(self, "_mh_fb_ctx", None) or {}
            recovery_end = _dec(recovery.get("deadline_s"))
            timed_until = _dec(recovery.get("timed_until_s"))
            recovery_age = _dec(recovery.get("book_age_at_check_s"))
            if recovery_age is None or not ZERO <= recovery_age <= D(str(TAKER_BOOK_MAX_AGE_S)):
                return refuse("OPEN_RECOVERY_BOOK_STALE")
        cap = account_cap()
        if cap is None:
            return refuse("ACCOUNT_CAP_UNSET_OR_UNREADABLE")
        lanes = account_lanes()
        lcap = lane_cap()
        if lanes is None or lcap is None:
            return refuse("ACCOUNT_LANES_UNREADABLE",
                          lanes_raw=str(os.environ.get(ACCOUNT_LANES_ENV, "")))
        if trace_deferred:
            _LAT().note_prepare(self, "account_start", side)
        acct = self.account_exposure()
        report["exposure"]["account"] = acct
        if acct["unknown"]:
            return refuse("ACCOUNT_STATE_UNKNOWN", detail=acct["unknown_reason"])
        mode = foreign_exposure_mode()
        report["exposure"]["foreign_mode"] = mode
        if mode == FOREIGN_REPORTED:
            #: OUR exposure against the owner's ceiling, and the venue's own
            #: buying power against what we are about to commit. Foreign
            #: inventory is reported above and charged to nobody here.
            #: THIS LANE'S SHARE, not the whole ceiling. `own_usd` is read
            #: from this lane's own ledger and sees none of its siblings'
            #: inventory, so checking it against the undivided cap let
            #: every lane claim the account independently. The CHARGED
            #: branch below keeps the undivided cap on purpose: there a
            #: sibling lane IS foreign inventory and is already counted.
            report["exposure"]["account_lanes"] = lanes
            report["exposure"]["lane_cap_usd"] = _s(lcap)
            if acct["own_usd"] + notional > lcap:
                return refuse("ACCOUNT_EXPOSURE_CAP",
                              total_usd=acct["own_usd"], cap_usd=lcap,
                              account_cap_usd=_s(cap), account_lanes=lanes,
                              foreign_mode=mode,
                              other_usd_reported=_s(acct["other_usd"]))
            _sbp = getattr(self, "_step_bp", None) \
                if predecision_account_on() else None
            _nw = self._now() if _sbp is not None else None
            if (_sbp is not None and _nw is not None and 0.0 <= (
                    _nw.timestamp() - _sbp[0])
                    <= STEP_ACCOUNT_SNAPSHOT_MAX_AGE_S):
                bp = _sbp[1]
                report["exposure"]["buying_power_source"] = \
                    "PREDECISION_SNAPSHOT"
            else:
                bp = _buying_power(self.transport)
            report["exposure"]["buying_power_usd"] = (None if bp is None
                                                      else _s(bp))
            if bp is None:
                return refuse("ACCOUNT_CASH_UNREADABLE")
            if acct["own_usd"] + notional > bp:
                return refuse("ACCOUNT_CASH_SHORT",
                              own_usd=_s(acct["own_usd"]),
                              buying_power_usd=_s(bp))
        elif acct["total_usd"] + notional > cap:
            return refuse("ACCOUNT_EXPOSURE_CAP", total_usd=acct["total_usd"],
                          other_usd=acct["other_usd"], cap_usd=cap)
        # THE AUTHORIZATION CLAIM. The owner's approval for THIS 5-minute
        # window, the strategy's own exposure and day-result limits from
        # that approval, the shared submission budgets, and this order's
        # single-use lock -- created and fsynced before anything is sent,
        # and never returned by a cancel, a fill, a restart or a rejection.
        # A refusal sends nothing and writes no order row.
        if trace_deferred:
            _LAT().note_prepare(self, "account_done", side,
                                reused=acct.get("rows_source") == "STEP_SNAPSHOT")
        klass, reducing = self._order_class(market, side, qty)
        #: THE ACCOUNT-LEVEL AGGREGATE (owner direction 2026-12-07), OFF
        #: unless L5_ACCOUNT_AGGREGATE_RESERVATION=1. Every other lane on
        #: the account must be readable, fresh, on the same cap and split
        #: and inside its own share, and this lane's resting, uncertain
        #: and filled dollars plus this order must fit both its share and
        #: -- with the other lanes' -- the account cap
        #: (`l5_account_canonical.aggregate_gate`). It can only refuse:
        #: every check above and the reservation below are unchanged. An
        #: order that reduces exposure is not held up by another lane's
        #: record.
        #:
        #: THIS MODULE STILL READS NOTHING OVER THE NETWORK. The verdict is
        #: a callable the runner hands in (`account_aggregate`), as the
        #: transport is; with the switch on and no callable there is no
        #: verdict, and no verdict refuses.
        if account_aggregate_on() and not reducing:
            _fn = getattr(self, "account_aggregate", None)
            try:
                _agg = _fn(self._own_exposure_by_state(), notional, now) \
                    if callable(_fn) else {"ok": False, "reason": "NOT_WIRED"}
            except Exception as exc:                           # noqa: BLE001
                _agg = {"ok": False,
                        "reason": "VERDICT_RAISED:%s" % type(exc).__name__}
            if not isinstance(_agg, Mapping):
                _agg = {"ok": False, "reason": "VERDICT_UNREADABLE"}
            report["exposure"]["account_aggregate"] = {
                k: v for k, v in _agg.items() if k != "ok"}
            if _agg.get("ok") is not True:
                return refuse("ACCOUNT_AGGREGATE:%s" % _agg.get("reason"),
                              detail={k: v for k, v in _agg.items()
                                      if k not in ("ok", "reason")})
        #: THE STANDING ENVELOPE, when one is configured. Checked BEFORE
        #: the reservation because it has no side effect: a scope or
        #: daily-loss refusal then leaks no hold. It enforces what the
        #: reservation cannot -- which strategy, which market, which
        #: DEPLOYMENT, maker-only, the per-market ceiling, and the
        #: worst-case daily loss counting realized losses PLUS everything
        #: already at risk PLUS this order.
        #:
        #: THE ACCOUNT-WIDE FIGURE IT JUDGES IS THE SHARED RESERVATION's,
        #: not this lane's ledger: that is the whole point, since this
        #: lane's books cannot see its siblings.
        #:
        #: An envelope that is absent leaves the bounded path exactly as
        #: it was; one that is present and UNUSABLE refuses.
        env_raw = os.environ.get(PMODE.ENVELOPE_ENV)
        if env_raw is not None and str(env_raw).strip():
            agg = RESV.aggregate()
            if not agg.get("ok"):
                return refuse("SHARED_RESERVATION:%s" % agg.get("reason"))
            gate = PMODE.may_submit(
                market=market, strategy=_strategy_of(order),
                post_only=intent.get("post_only"),
                notional_usd=notional,
                market_exposure_usd=exp["total_exposure_usd"],
                aggregate_exposure_usd=agg["usd"],
                day_realized_usd=self.day_settled_pnl(now),
                now=now,
                #: the crossing-reason allowlist, only with the taker
                #: opening switched on (off: the call is unchanged)
                **({"reason": order.get("reason")}
                   if (_TO().on() or _MH().fallback_on()
                       or _MH().cycle_taker_on()) else {}))
            report["exposure"]["envelope"] = {
                k: v for k, v in gate.items() if k != "ok"}
            if not gate.get("ok"):
                return refuse("ENVELOPE:%s" % gate.get("reason"),
                              client_order_id=coid,
                              detail={k: v for k, v in gate.items()
                                      if k not in ("ok", "reason")})
        #: AFTER THE OWNER'S CLAIM, BEFORE THE VENUE. Authorization
        #: precedes risk: shared budget is not spent on an order
        #: nobody authorized. The cost is that a full budget burns
        #: one single-use claim, which is bounded and shows in the
        #: submission budget -- the other order would consume the
        #: budget on unauthorized attempts instead.
        #: THE ACCOUNT-WIDE RESERVATION, and the only place every lane
        #: meets. The four lanes are separate processes with separate
        #: ledgers, so `own_usd` above is this lane's alone: four lanes
        #: each clearing a $10 cap against their own books commit $40
        #: between them. This takes the worst case -- the WHOLE outlay,
        #: because a losing contract pays nothing -- out of one shared
        #: budget under an exclusive lock, before the venue is called.
        #:
        #: It is released by syncing to this ledger each step, never by a
        #: timer: an order whose outcome is unknown keeps holding its
        #: risk, because an uncertain order IS exposure.
        #: THE CAP THE HOLD ENFORCES IS THE EFFECTIVE ONE, and this is
        #: the difference between a bound and a hope.
        #:
        #: OBSERVED in the four-process test: `may_submit` checks the
        #: worst-case daily loss against an aggregate it READ A MOMENT
        #: AGO, outside the lock. Four lanes each passed that check on a
        #: stale figure and together reserved $8 against a $5 daily-loss
        #: budget. Every individual check was correct and the collective
        #: result was not.
        #:
        #: So the daily-loss room is folded into the cap the RESERVATION
        #: enforces, where it is evaluated under the same exclusive hold
        #: as the aggregate. Only then is "$5 daily loss" a ceiling on
        #: worst-case loss rather than a statement about settled losses.
        if trace_deferred:
            _LAT().note_prepare(self, "loss_checks", side)
        _cap, _why = self._reservation_cap(market, now, report["exposure"])
        if _why is not None:
            return refuse(_why[0], client_order_id=coid,
                          **({} if _why[1] is None else {"detail": _why[1]}))
        #: what the reservation holds and any atomic loss terms (split off:
        #: the notional, no loss terms -- the call is exactly as before)
        _resv_usd, _resv_kw = notional, {}
        if self.size_scaled():
            #: SIZE-SCALED STAGE (default off): worst-case settlement loss
            #: against the account loss room and the campaign loss room
            #: THE ORDER'S OWN WORST FEE is part of that loss. With the
            #: gross/loss split on it is added below, under the lock; with
            #: it off it is added here. A post-only order's is zero.
            _lf = None if resv_gross_loss_split_on() else self._resv_fee(
                qty, price, intent.get("post_only"))
            _slf = self._scaled_loss_fault(market, [(side, qty, price)], now,
                                           report["exposure"],
                                           **({"leg_fee": _lf} if _lf else {}))
            if _slf is not None:
                return refuse(_slf[0], client_order_id=coid, detail=_slf[1])
            if resv_gross_loss_split_on():
                #: GROSS/LOSS SPLIT (default off): the reservation holds
                #: gross outlay INCLUDING the order's worst fee against the
                #: gross caps, and -- under the SAME lock -- this market's
                #: worst-case settlement loss (fee included) plus every
                #: other hold at gross against the loss room
                _gc = self._recovery_gross_cap(_cap, now)
                report["exposure"]["reservation_gross_cap_usd"] = _s(_gc)
                _cap = _gc
                _sl = self._resv_split_terms(
                    market, side, qty, price, intent.get("post_only"), now,
                    report["exposure"])
                if _sl[0] is not None:
                    return refuse(_sl[0], client_order_id=coid,
                                  detail=_sl[1])
                _resv_usd, _resv_kw = _sl[1]["usd"], _sl[1]["kw"]
        _pkr = None if (simple_rules_on() or _PK().config() is None
                        ) else self._profit_keep_refusal(
            market, [(side, qty, price, intent.get("post_only"))],
            report["exposure"])
        if _pkr is not None:
            return refuse(_pkr, client_order_id=coid,
                          detail=report["exposure"].get("profit_keep"))
        if _CPM().any_on():
            #: COMPLETION PRIORITY / EXTEND PROFIT GUARD / PRE-CHECK (each
            #: default OFF; src/l5_btc5m_completion_priority.py). Side-effect
            #: free and BEFORE the claim, so nothing here spends a ticket.
            _cap, _cpr, _cpe = self._completion_priority(
                market, [(side, qty, price, intent.get("post_only"))],
                _cap, now)
            report["exposure"]["completion_priority"] = _cpe
            if _cpr is not None:
                return refuse(_cpr, client_order_id=coid, detail=_cpe)
            if _CPM().precheck_on():
                _snap = RESV.snapshot()
                if not _snap.get("ok"):
                    return refuse("SHARED_RESERVATION:%s" % _snap.get("reason"),
                                  client_order_id=coid,
                                  detail={"precheck": True})
                if coid not in _snap["holds"] \
                        and _snap["usd"] + _resv_usd > _cap:
                    return refuse("SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP",
                                  client_order_id=coid,
                                  detail={"precheck": True,
                                          "aggregate_usd": _s(_snap["usd"]),
                                          "adding": _s(_resv_usd),
                                          "cap_usd": _s(_cap)})
        #: THE CLAIM COMES AFTER EVERY SIDE-EFFECT-FREE GUARD (exec
        #: hygiene, 2026-12-10). Observed live: once the campaign loss halt
        #: was exhausted, each step's refused opening still consumed one
        #: OPEN ticket (44->150 over 15 minutes) until
        #: OPEN_BUDGET_EXHAUSTED, although nothing reached the venue. The
        #: envelope, daily-loss and campaign checks above have no side
        #: effect, so a refusal there now spends no ticket. The claim still
        #: precedes the reservation, the ledger row and the POST.
        if trace_deferred:
            _LAT().note_prepare(self, "claim", side)
        try:
            claim = AUTH.claim_btc5m_submission(
                market, coid,
                {"side": side, "price": _s(price), "qty": _s(qty),
                 "reason": order.get("reason")},
                worst_case_usd=exp["total_exposure_usd"] + notional,
                day_realized_usd=self.day_settled_pnl(now),
                klass=klass, reducing=reducing, now=now)
        except AUTH.Refused as exc:
            return refuse("AUTHORIZATION:%s" % exc.reason,
                          client_order_id=coid, klass=klass,
                          detail=exc.detail)
        except Exception as exc:                               # noqa: BLE001
            return refuse("AUTHORIZATION_UNAVAILABLE", client_order_id=coid,
                          detail=type(exc).__name__)
        if trace_deferred:
            _LAT().note_prepare(self, "reserve", side)
        resv = RESV.reserve(lane=STRATEGY, key=coid, usd=_resv_usd,
                            now=now, cap_usd=_cap, **_resv_kw)
        report["exposure"]["reservation"] = {
            k: v for k, v in resv.items() if k != "ok"}
        if not resv.get("ok"):
            return refuse("SHARED_RESERVATION:%s" % resv.get("reason"),
                          client_order_id=coid,
                          detail={k: v for k, v in resv.items()
                                  if k not in ("ok", "reason")})
        if trace_deferred:
            _LAT().note_prepare(self, "ledger", side)
        # THE LEDGER NEXT. If this write fails nothing is sent.
        self._ledger["orders"][coid] = {
            "client_order_id": coid, "market": market, "side": side,
            "price": _s(price), "qty": _s(qty), "venue_order_id": None,
            "state": NEW, "filled_qty": "0", "filled_cost": "0",
            "created_at": now.isoformat() if now is not None else None,
            "reason": order.get("reason"), "slot": int(slot),
            "klass": klass, "claim_sid": claim.get("sid"),
            #: WHICH STRATEGY BOUGHT THIS. On the durable order row, not
            #: in memory, so attribution survives a restart -- and on the
            #: ORDER rather than the inventory aggregate, so a partial
            #: fill attributes exactly what filled and a fill that races a
            #: cancel attributes to whoever placed it.
            "strategy": _strategy_of(order),
            #: what this lane SENT, for the per-order record. The intent
            #: is the only thing handed to the transport.
            "post_only": intent.get("post_only"),
            "mode": intent.get("mode")}
        if _cyc is not None:
            #: position cycle only: the class this order was admitted under
            self._ledger["orders"][coid].update(_cyc)
        elif _independent_class is not None:
            #: independent accumulation v1: the same durable class marker,
            #: read back only by `cycle_window_counts` for the attempt bound
            self._ledger["orders"][coid].update(_independent_class)
        if open_sibling_resync_on():
            #: the book this order was priced on (exec correction #2 only)
            _pb = getattr(self, "_step_book", None)
            if isinstance(_pb, Mapping):
                self._ledger["orders"][coid]["priced_on"] = {
                    "bid": None if _pb.get("bid") is None else str(_pb["bid"]),
                    "ask": None if _pb.get("ask") is None else str(_pb["ask"])}
        if order.get("reason") == C.RECOVERY_REASON \
                and isinstance(order.get("recovery"), Mapping):
            #: the opt-in recovery's own record: kind (MAKER / TAKER),
            #: class, mid and fee at send, expected cost and worst-case
            #: improvement. Only on recovery rows, so OFF is unchanged.
            self._ledger["orders"][coid]["recovery"] = {
                str(k): str(v) for k, v in order["recovery"].items()}
        # The first leg already counts in every risk check, even if its
        # ledger write is batched. Both single-use claims and reservations
        # are separate and durable. No worker can run before the pair save.
        sibling = None
        if isinstance(defer, _LinkOnSecond) and defer:
            first = self._ledger["orders"].get(defer.first_id)
            if (len(defer) != 1 or not first or first.get("market") != market
                    or first.get("state") != NEW or first.get("side") == side
                    or first.get("venue_order_id") or "open_pair" in first):
                del self._ledger["orders"][coid]
                return refuse("OPEN_PAIR_LINK_INVALID")
            sibling = first
            pair_ids = sorted((defer.first_id, coid))
            first["open_pair"] = pair_ids
            self._ledger["orders"][coid]["open_pair"] = list(pair_ids)
        staged = isinstance(defer, _FastOpeningPair) and not defer
        if not staged and not self._save_or_halt():
            if sibling is not None:
                sibling.pop("open_pair", None)
            del self._ledger["orders"][coid]
            return refuse("LEDGER_WRITE_FAILED")
        if isinstance(defer, _LinkOnSecond) and not defer:
            defer.first_id = coid
        if trace_deferred:
            _LAT().note_prepare(self, "staged" if staged else "saved", side)
        _ev_on = submit_evidence_log_on()
        _t_send = dt.datetime.now(dt.timezone.utc).timestamp() if _ev_on else 0.0

        def _evidence(outcome: str, ack: Any, **extra: Any) -> None:
            if not _ev_on:
                return
            try:
                doc = submit_evidence_doc(
                    market, coid, intent, getattr(self, "_step_book", None),
                    _t_send, dt.datetime.now(dt.timezone.utc).timestamp(), ack)
                doc.update(extra)
                doc.update(_accum_evidence_fields(order))
                emit_submit_evidence(outcome, doc,
                                     getattr(self, "_step_id", None),
                                     getattr(self, "_accum_arm", None))
            except Exception:                                  # noqa: BLE001
                pass

        def _finish_inner(ack: Any, exc: Any, _lat_t0: float) -> None:
            if exc is not None:
                # sent or not, we cannot tell. Never sent again.
                if _ev_on:
                    _evidence(SUBMIT_OUTCOME_TIMEOUT if _is_timeout(exc)
                              else SUBMIT_OUTCOME_EXCEPTION, None,
                              exc_type=type(exc).__name__,
                              exc_message=safe_exception_text(exc))
                self._uncertain(coid, "SUBMIT_RAISED:%s" % type(exc).__name__)
                self._save_or_halt()
                return refuse("SUBMIT_UNCERTAIN", client_order_id=coid,
                              detail=type(exc).__name__)
            if _lat_on:
                if _LAT().detail_on():
                    _tm = vars(self.transport).get("submit_timings")
                    _LAT().note_submit(
                        self, market, _lat_t0, _LAT().wall(), ack, coid,
                        side, _tm.pop(coid, None)
                        if isinstance(_tm, dict) else None)
                else:
                    _LAT().note_submit(self, market, _lat_t0, _LAT().wall(),
                                       ack)
            vid = None
            if isinstance(ack, Mapping):
                vid = _first(ack, ("order_id", "id", "orderId"))
                if vid is None and isinstance(ack.get("order"), Mapping):
                    vid = _first(ack["order"], ("id", "order_id", "orderId"))
            if _ev_on:
                _evidence(SUBMIT_OUTCOME_ACCEPTED if vid
                          else SUBMIT_OUTCOME_VENUE_REJECTED, ack,
                          venue_order_id=str(vid) if vid else None,
                          ack_type=type(ack).__name__)
            if not vid:
                self._uncertain(coid, "SUBMIT_RETURNED_NO_ORDER_ID")
                self._save_or_halt()
                return refuse("SUBMIT_UNCERTAIN", client_order_id=coid,
                              detail="NO_ORDER_ID")
            row = self._ledger["orders"][coid]
            row["venue_order_id"], row["state"] = str(vid), LIVE
            self._save_or_halt()
            report["placed"].append(dict(intent, venue_order_id=str(vid)))
            return None

        _lat_on = _LAT().measure_on()
        _sent: Dict[str, Any] = {}

        def _order_check(slug: str, body_slug: str) -> None:
            # Runs on the sending thread. Only the owning thread changes
            # ledger state, via _finish after all concurrent sends return.
            why = None
            try:
                at = self._now()
                if slug != market or body_slug != market or start is None:
                    why = "MARKET_MISMATCH"
                elif at is None or now is None or at < _sent.get("checked_at", now):
                    why = "CLOCK_UNREADABLE_OR_REVERSED"
                elif (cutoff is None or at >= cutoff or
                      at >= start + dt.timedelta(seconds=HX.WINDOW_S)):
                    why = HX.EXPIRED
                elif (_independent_stop is not None
                      and at >= start + dt.timedelta(seconds=_independent_stop)):
                    why = "INDEPENDENT_SEND_CUTOFF"
                elif cycle_stop_s is not None and at >= start + dt.timedelta(seconds=cycle_stop_s):
                    why = "POSITION_CYCLE_SEND_CUTOFF"
                elif (intent["reason"] == TAKER_OPEN_COMPLETE_REASON and
                      (recovery_end is None or
                       D(str((at - start).total_seconds())) > recovery_end or
                       (timed_until is not None and
                        D(str((at - start).total_seconds())) >= timed_until))):
                    why = "OPEN_RECOVERY_DEADLINE"
                elif (recovery_age is not None and
                      recovery_age + D(str((at - now).total_seconds())) > D(str(TAKER_BOOK_MAX_AGE_S))):
                    why = "OPEN_RECOVERY_BOOK_STALE"
                elif maker_proof is not None and not self._recovery_frame_fresh(maker_proof, at):
                    why = "POST_REFUSAL_BOOK_STALE"
                elif (os.getenv(AUTH.SUBMIT_PAUSE_ENV) or "").strip().lower() not in (
                        "", "0", "false", "no", "off"):
                    why = "SUBMISSION_PAUSED_FOR_DEPLOY"
                else:
                    why = self.arming_refusal(market, at)
                    if not why and taker_ok and not self._taker_open_granted(at):
                        why = "TAKER_GRANT_EXPIRED"
                _sent["checked_at"] = at
            except Exception:
                why = "ORDER_CHECK_UNREADABLE"
            if why:
                # Only this exact local refusal proves nothing went on the
                # wire. A timeout or an identically worded exception from
                # the HTTP layer MUST remain uncertain.
                _sent["veto"] = RuntimeError(str(why))
                raise _sent["veto"]

        def _wire_check(slug: str, body_slug: str) -> None:
            _order_check(slug, body_slug)
            why = defer.rendezvous()
            if why:
                _sent["veto"] = RuntimeError(why)
                raise _sent["veto"]
            # Waiting for the sibling must never extend the deadline.
            _order_check(slug, body_slug)

        def _send() -> Tuple[Any, Any]:
            #: THE ONLY PART THAT MAY RUN ON ANOTHER THREAD: one POST.
            _sent["t_send"] = (dt.datetime.now(dt.timezone.utc).timestamp()
                               if _ev_on else 0.0)
            _sent["lat_t0"] = _LAT().wall() if _lat_on else 0.0
            if trace_deferred:
                _sent["worker_start"] = _LAT().cost_clock()
            paired = isinstance(defer, _FastOpeningPair)
            token = HX.ORDER_CHECK.set(_wire_check if paired else _order_check)
            try:
                _order_check(market, intent["market"])
                # ONE call site reaches the wire, for every order. The
                # opening recovery IOC only adds its preview proof around it.
                request = dict(intent)
                attempt = proof_token = None
                if intent.get("btc5m_first_check_ioc") is True:
                    attempt = HX.PreviewAttempt(self.transport, request)
                    saved = dict(self._ledger["orders"][coid])
                    proof_token = HX.IOC_PREVIEW.set(attempt)
                # POSITION CYCLE maker order: the same one-use observation.
                # A preview refused before the order POST never reached the
                # venue; without this it was booked UNCERTAIN, counted as
                # one of the four chronological sends and halted the lane.
                mattempt = mtoken = None
                if (attempt is None and os.getenv(POSITION_CYCLE_ENV) == "ON"
                        and intent.get("post_only") is True):
                    mattempt = HX.PreviewAttempt(self.transport, request)
                    saved = dict(self._ledger["orders"][coid])
                    mtoken = HX.MAKER_PREVIEW.set(mattempt)
                try:
                    return self.transport.submit(request), None
                except Exception as exc:
                    if attempt is not None and attempt.proved(exc):
                        _sent["preview_refused"] = exc
                        _sent["preview_row"] = saved
                    if mattempt is not None and mattempt.proved(exc):
                        _sent["maker_preview_refused"] = exc
                        _sent["preview_row"] = saved
                    raise
                finally:
                    if proof_token is not None:
                        HX.IOC_PREVIEW.reset(proof_token)
                    if mtoken is not None:
                        HX.MAKER_PREVIEW.reset(mtoken)
            except Exception as exc:                           # noqa: BLE001
                if paired:
                    defer.barrier.abort()
                return None, exc
            finally:
                HX.ORDER_CHECK.reset(token)
                if trace_deferred:
                    _sent["worker_return"] = _LAT().cost_clock()

        def _finish(ack: Any, exc: Any) -> None:
            nonlocal _t_send
            if trace_deferred:
                _LAT().note_worker(self, side, _sent.get("worker_start"),
                                   _sent.get("worker_return"))
            if exc is not None and exc is _sent.get("veto"):
                return _presend_abort({"why": str(exc)}, "ORDER_CHECK:" + str(exc))
            if exc is not None and exc is _sent.get("preview_refused") and ack is None:
                row = self._ledger["orders"].get(coid)
                if (row and row == _sent["preview_row"] and row.get("state") == NEW
                        and row.get("client_order_id") == coid and row.get("market") == market
                        and row.get("reason") == TAKER_OPEN_COMPLETE_REASON
                        and "venue_order_id" in row and row["venue_order_id"] is None
                        and _dec(row.get("filled_qty")) == _dec(row.get("filled_cost")) == ZERO
                        and not row.get("uncertain_reason") and not row.get("presend_abort")):
                    # A local abort, never a venue cancellation. Persist before
                    # releasing anything. Keep the claim and IOC attempt spent.
                    now_checked = self._now()
                    fault = {"why": "FIRST_CHECK_IOC_PREVIEW_REFUSED",
                             "refused_at_s": (str(now_checked.timestamp())
                                              if now_checked is not None else None)}
                    row.update(state=CANCELLED, presend_abort=fault)
                    if self._save_or_halt():
                        return _report_abort(fault, fault["why"])
                    # The durable row may still say NEW. Preserve the hold.
                    row.pop("presend_abort", None)
                    self._uncertain(coid, "PREVIEW_ABORT_WRITE_FAILED")
                    self._save_or_halt()
                    return refuse("LEDGER_WRITE_FAILED", client_order_id=coid)
            if exc is not None and exc is _sent.get("maker_preview_refused") and ack is None:
                row = self._ledger["orders"].get(coid)
                if (row and row == _sent["preview_row"] and row.get("state") == NEW
                        and row.get("client_order_id") == coid and row.get("market") == market
                        and row.get("post_only") is True
                        and row.get("reason") != TAKER_OPEN_COMPLETE_REASON
                        and "venue_order_id" in row and row["venue_order_id"] is None
                        and _dec(row.get("filled_qty")) == _dec(row.get("filled_cost")) == ZERO
                        and not row.get("uncertain_reason") and not row.get("presend_abort")
                        # ONE per window. A second refused maker preview in
                        # the same market means the venue keeps reading our
                        # order differently from what we built: that is
                        # booked exactly as before this rule existed
                        # (UNCERTAIN, counted as a send, lane halted) and is
                        # never retried.
                        and sum(1 for r_ in self._ledger["orders"].values()
                                if r_.get("market") == market and _confirmed_abort(r_)
                                and r_["presend_abort"].get("why")
                                == CYCLE_MAKER_PREVIEW_REFUSED) < CYCLE_MAKER_PREVIEW_ABORT_LIMIT):
                    # A local abort, never a venue cancellation: the order
                    # POST was not attempted. The row is closed as a confirmed
                    # pre-send abort (bounded by WINDOW_ABORT_LIMIT per class)
                    # and is not one of the chronological sends. Any doubt
                    # falls through to UNCERTAIN below, counted as sent.
                    now_checked = self._now()
                    fault = {"why": CYCLE_MAKER_PREVIEW_REFUSED,
                             "refused_at_s": (str(now_checked.timestamp())
                                              if now_checked is not None else None)}
                    row.update(state=CANCELLED, presend_abort=fault)
                    if self._save_or_halt():
                        return _report_abort(fault, fault["why"])
                    row.pop("presend_abort", None)
                    self._uncertain(coid, "PREVIEW_ABORT_WRITE_FAILED")
                    self._save_or_halt()
                    return refuse("LEDGER_WRITE_FAILED", client_order_id=coid)
            _t_send = _sent.get("t_send", _t_send)
            _lat_t0 = _sent.get("lat_t0", 0.0)
            return _finish_inner(ack, exc, _lat_t0)

        #: PRE-SEND BOOK REFRESH (L5_BTC5M_PRESEND_BOOK_REFRESH=ON only;
        #: see `presend_book_fault`). Post-only BUYs only; the book the
        #: order was priced on is this step's, captured now.
        _dbook = getattr(self, "_step_book", None)
        _dbook = dict(_dbook) if isinstance(_dbook, Mapping) else None
        _pre_on = (presend_refresh_on() and intent.get("post_only") is True
                   and intent.get("action") == "BUY")

        _pf_seen: Dict[str, Any] = {}
        #: SIMPLE RULES (selector ON only; False = every line below as before)
        _srs = simple_rules_send_gate(intent)

        def _presend_fault() -> Optional[Dict[str, Any]]:
            if not _pre_on and not _srs:
                return None
            if isinstance(defer, _FastOpeningPair):
                _pf_seen["fresh"] = defer.before
                if _srs:
                    return simple_rules_send_fault(side, price, _dbook,
                                                   defer.before)
                # A move on either side requires a new, independently
                # claimed pair. Never chase by editing the claimed body.
                return presend_book_fault(side, price, _dbook, defer.before)
            _fn = getattr(self, "presend_quote", None)
            try:
                fresh = _fn() if callable(_fn) else {
                    "ok": False, "reason": "PRESEND_READER_NOT_WIRED"}
            except Exception as exc:                           # noqa: BLE001
                fresh = {"ok": False,
                         "reason": "PRESEND_READ_RAISED:%s" % type(exc).__name__}
            #: the read that judged this leg (OPENING PRE-SEND RE-DECIDE)
            _pf_seen["fresh"] = fresh
            if _srs:
                return simple_rules_send_fault(side, price, _dbook, fresh)
            _tol = presend_touch_tol()
            if _tol == (0, 0):
                return presend_book_fault(side, price, _dbook, fresh)
            return presend_book_fault(side, price, _dbook, fresh, tol=_tol)

        def _presend_abort(fault: Mapping[str, Any],
                           reason: str = PRESEND_ABORT_REASON) -> None:
            #: NOTHING WAS SENT: the row is closed with nothing filled, so
            #: the ledger sync releases its reservation; the single-use
            #: claim stays spent (as for any refusal after the claim)
            row = self._ledger["orders"].get(coid)
            if row is not None:
                row["state"] = CANCELLED
                row["presend_abort"] = dict(fault)
                self._save_or_halt()
            return _report_abort(fault, reason)

        def _report_abort(fault: Mapping[str, Any],
                          reason: str = PRESEND_ABORT_REASON) -> None:
            report.setdefault("presend_aborted", []).append(
                dict(fault, client_order_id=coid, side=side, price=_s(price)))
            return refuse(reason, client_order_id=coid,
                          detail=dict(fault))

        _finish.presend_fault = _presend_fault             # type: ignore
        _finish.presend_abort = _presend_abort             # type: ignore
        _finish.presend_fresh = lambda: _pf_seen.get("fresh")  # type: ignore
        if isinstance(defer, _LinkOnSecond):
            _finish.unsent_id = lambda: None if _sent else coid  # type: ignore
            _finish.report_abort = _report_abort                 # type: ignore
        if defer is not None:
            defer.append((_send, _finish))
            return None
        _pf = _presend_fault()
        if _pf is not None:
            return _presend_abort(_pf)
        _a, _e = _send()
        return _finish(_a, _e)

    # ---------------------------------------------------------------- step

    def effective_params(self, ceiling_usd: Any = None) -> "C.Params":
        """The controller's parameters with the ceiling that actually binds.

        The controller budgets entries against `max_exposure_usd`; left at
        its $5.00 default under a $0.45 account cap, entries could use the
        whole real cap and leave nothing for the completing order, which
        `_place` would then refuse. So the controller is given the smallest
        of: its own ceiling, the account cap (`L5_ACCOUNT_MAX_EXPOSURE_USD`)
        and the caller's approved ceiling for this window, and it reserves
        the completion cost inside that ("COMPLETION" mode). This only ever
        LOWERS the budget the controller plans with; every hard check in
        `_place` (strategy cap, account-wide cap, the authorization claim)
        is unchanged and still applies to each order."""
        eff = self.own_exposure_cap()
        for c in (account_cap(), _dec(ceiling_usd)):
            if c is not None:
                eff = min(eff, c)
        over: Dict[str, Any] = {"max_exposure_usd": max(ZERO, eff)}
        mode = entry_mode()
        if mode == C.ACCUMULATE:
            # FAVORITE ACCUMULATION. A directional inventory: no completing
            # order is ever placed, so there is nothing to reserve for and
            # entries may use the whole binding ceiling. The ceiling itself
            # is NOT raised -- it is still the smallest of the adapter's
            # own, the account cap and the owner's approved figure, and the
            # worst case of a one-sided book is exactly that ceiling, which
            # is what the runner already checks against the account's loss
            # room before it arms.
            over.update(entry_mode=C.ACCUMULATE, hedge_enabled=False,
                        reserve_mode="NONE",
                        clip_usd=clip_usd(self.params.clip_usd),
                        max_resting_entries=max_resting_entries(
                            self.params.max_resting_entries))
        elif mode == C.STRADDLE:
            # FIXED TWO-SIDED LIMITS. No favorite, no band, no requote, and
            # no completion: both legs are opened deliberately, so there is
            # nothing to reserve for. The price is NOT derived from the
            # book -- that is the point, since a fixed limit cannot drift
            # and the pair cost is therefore known before either leg fills.
            # `hedge_enabled` stays False ON PURPOSE even when a
            # completion is configured. The hedge path CANCELS anything on
            # the hedge side that is not at its own price, which would kill
            # the cheap rung; measured on 183 windows that is worse than
            # doing nothing (-1.33 c/window against +2.86). The completion
            # below is additive and lives in the straddle branch instead.
            over.update(entry_mode=C.STRADDLE, hedge_enabled=False,
                        reserve_mode="NONE",
                        #: THE GATE'S RATES, which had no reader and so
                        #: refused the mode on every step. Still refusing
                        #: unless the owner sets them.
                        straddle_p_pair_natural=straddle_probability(
                            STRADDLE_P_PAIR_NATURAL_ENV,
                            self.params.straddle_p_pair_natural),
                        straddle_p_complete=straddle_probability(
                            STRADDLE_P_COMPLETE_ENV,
                            self.params.straddle_p_complete),
                        straddle_p_lone_win=straddle_probability(
                            STRADDLE_P_LONE_WIN_ENV,
                            self.params.straddle_p_lone_win),
                        straddle_fee_per_share=straddle_fee_per_share(
                            self.params.straddle_fee_per_share),
                        straddle_min_ev_per_share=straddle_min_ev_per_share(
                            self.params.straddle_min_ev_per_share),
                        straddle_completion_pair_cost=completion_pair_cost(
                            self.params.straddle_completion_pair_cost),
                        #: HOW that completion is executed. Driven by the
                        #: SAME owner switches as the adapter's crossing
                        #: gate on purpose: one variable to set, two
                        #: independent places that enforce it. The
                        #: controller decides against the book it was
                        #: given; `completion_taker_fault` re-verifies
                        #: against the live book at submit time with its
                        #: own depth haircut and notional cap, and either
                        #: refusing is enough to keep the order resting.
                        #: BOOK-RELATIVE PLACEMENT. Readers exist so
                        #: these cannot sit at their dataclass defaults
                        #: forever -- the defect that kept the entry-EV
                        #: rates unset and the late favourite silent.
                        inventory_ranking_enabled=(
                            inventory_ranking_enabled(
                                self.params.inventory_ranking_enabled)),
                        ranker_vacuous_hold_falls_back=(
                            ranker_vacuous_hold_falls_back(
                                self.params
                                .ranker_vacuous_hold_falls_back)),
                        max_completion_ev_giveup_usd=(
                            completion_ev_giveup_usd(
                                self.params.max_completion_ev_giveup_usd)),
                        straddle_book_relative=straddle_book_relative(
                            self.params.straddle_book_relative),
                        straddle_join_ticks=straddle_join_ticks(
                            self.params.straddle_join_ticks),
                        straddle_pair_ceiling=straddle_pair_ceiling(
                            self.params.straddle_pair_ceiling),
                        straddle_completion_reserve=(
                            straddle_completion_reserve(
                                self.params.straddle_completion_reserve)),
                        straddle_fill_model_measured=(
                            straddle_fill_model_measured(
                                self.params.straddle_fill_model_measured)),
                        completion_cross_enabled=taker_completion_allowed(),
                        straddle_payoff_gate=straddle_payoff_gate(),
                        straddle_below_ticks=straddle_below_ticks(
                            self.params.straddle_below_ticks),
                        straddle_payoff_as=straddle_payoff_as(
                            self.params.straddle_payoff_as),
                        taker_fee_coef=max(
                            self.params.taker_fee_coef,
                            taker_fee_coef_floor() or ZERO),
                        completion_cross_slippage_ticks=taker_slippage_ticks(),
                        completion_cross_min_margin=taker_min_margin(),
                        straddle_price=straddle_price(
                            self.params.straddle_price),
                        straddle_rungs=straddle_rungs(
                            self.params.straddle_rungs),
                        #: THE REPETITION BOUNDS RIDE HERE for the same
                        #: reason the late-favorite's four do: a param
                        #: with no env reader sits at its dataclass
                        #: default forever, and "refused every time"
                        #: reads identically to "no opportunity" in a log.
                        straddle_repeat_enabled=straddle_repeat_enabled(
                            self.params.straddle_repeat_enabled),
                        straddle_max_side_usd=straddle_max_side_usd(
                            self.params.straddle_max_side_usd),
                        straddle_max_unmatched_usd=(
                            straddle_max_unmatched_usd(
                                self.params.straddle_max_unmatched_usd)),
                        straddle_reprice_ticks_per_clip=(
                            straddle_reprice_ticks(
                                self.params.straddle_reprice_ticks_per_clip)),
                        straddle_one_sided_control=(
                            straddle_one_sided_control(
                                self.params.straddle_one_sided_control)),
                        straddle_max_completed_pair_cost=(
                            straddle_max_completed_pair_cost(
                                self.params.straddle_max_completed_pair_cost)),
                        straddle_ev_basis=straddle_ev_basis(
                            self.params.straddle_ev_basis),
                        straddle_fill_edge_per_share=(
                            straddle_fill_edge_per_share(
                                self.params.straddle_fill_edge_per_share)),
                        straddle_pace_side_cap=straddle_pace_side_cap(
                            self.params.straddle_pace_side_cap),
                        straddle_payoff_sizing=straddle_payoff_sizing(),
                        straddle_unified_sizing=straddle_unified_sizing(),
                        straddle_trajectory_dip_usd=(
                            straddle_trajectory_dip_usd()
                            if straddle_unified_sizing() else D("0")),
                        straddle_trajectory_lock_preserve=(
                            straddle_trajectory_lock_preserve()),
                        straddle_trajectory_lock_min_usd=(
                            straddle_trajectory_lock_min_usd()),
                        straddle_no_avg_down_tol=straddle_no_avg_down_tol(),
                        straddle_extend_cutoff_s=(
                            straddle_extend_cutoff_s()),
                        action_eval=action_eval_on(),
                        straddle_completion_max_depth_ticks=(
                            straddle_completion_max_depth_ticks()),
                        straddle_open_offset_ticks=(
                            straddle_open_offset_ticks()),
                        straddle_stop_adding_below_cost=(
                            straddle_stop_adding_below_cost(
                                self.params.straddle_stop_adding_below_cost)),
                        straddle_stop_adding_heavy_underdog=(
                            straddle_stop_adding_heavy_underdog(
                                self.params
                                .straddle_stop_adding_heavy_underdog)),
                        straddle_heavy_underdog_margin=(
                            straddle_heavy_underdog_margin(
                                self.params.straddle_heavy_underdog_margin)),
                        straddle_recovery_mode=straddle_recovery_mode(),
                        straddle_recovery_pair_cap_exempt=(
                            recovery_pair_cap_exempt()),
                        straddle_entry_bid_min=straddle_entry_bid_band(
                            (self.params.straddle_entry_bid_min,
                             self.params.straddle_entry_bid_max))[0],
                        straddle_entry_bid_max=straddle_entry_bid_band(
                            (self.params.straddle_entry_bid_min,
                             self.params.straddle_entry_bid_max))[1],
                        straddle_requote_ticks=straddle_requote_ticks(
                            self.params.straddle_requote_ticks),
                        straddle_max_window_loss_usd=(
                            straddle_max_window_loss_usd(
                                self.params.straddle_max_window_loss_usd)),
                        straddle_leg_max_age_s=straddle_leg_max_age_s(
                            self.params.straddle_leg_max_age_s),
                        clip_usd=clip_usd(self.params.clip_usd,
                                          STRADDLE_CLIP_MAX_USD),
                        #: THE LATE-FAVORITE RIDES IN THIS BRANCH, because
                        #: `decide()` evaluates it inside the straddle arm
                        #: and the arbiter chooses between the two. Without
                        #: these four it is evaluated and refuses every
                        #: time, which reads identically to "no
                        #: opportunity" in a log.
                        late_favorite_window_s=late_favorite_window_s(
                            self.params.late_favorite_window_s),
                        late_favorite_clip_usd=late_favorite_clip_usd(
                            self.params.late_favorite_clip_usd),
                        late_favorite_min_edge_per_share=(
                            late_favorite_min_edge_per_share(
                                self.params.late_favorite_min_edge_per_share)),
                        late_favorite_fee_per_share=late_favorite_fee_per_share(
                            self.params.late_favorite_fee_per_share))
        else:
            over.update(entry_mode=C.EDGE_GATED, reserve_mode="COMPLETION")
        return type(self.params)(**dict(vars(self.params), **over))

    def stop(self, *, reason: Any, now: Optional[dt.datetime] = None
             ) -> Dict[str, Any]:
        """The operator STOP. Latch first, then unwind. IDEMPOTENT.

        THE LATCH IS WRITTEN BEFORE ANYTHING IS CANCELLED, and the order
        matters more than it looks. Cancellation talks to a venue and can
        fail, hang or race a fill; if the latch came second, a STOP whose
        cancels failed would leave a lane still able to submit. Latching
        first means the worst case is "stopped with orders we could not
        withdraw" -- bad, and visible -- rather than "still trading".
        The latch is durable, so it survives the restart that a hung
        cancel might otherwise invite.

        IT NEVER BELIEVES A CANCEL REQUEST. `_cancel` sends by exact
        venue id and then RE-READS the order; only the re-read decides,
        and a fill that beat the cancel is booked by that same re-read.
        So a partial fill or a fill racing the cancellation is reconciled
        rather than lost, and an order the venue will not confirm
        terminal is reported as still open instead of assumed gone.

        HOLDS ARE NOT RELEASED BY STOPPING. An order whose state is
        uncertain, and inventory that has not settled, both still carry
        risk; freeing their budget here would let a restart re-spend
        money that is still at stake. `sync_reservation` releases only
        what the ledger shows is genuinely finished.

        FAILS CLOSED. `ok` is True only when every order of ours reached
        a terminal state AND the latch was written. Anything else leaves
        `ok` False with the orders named, and the lane stays latched.
        """
        at = _utc(now) if now is not None else self._now()
        latched = PMODE.write_state(PMODE.STOPPED, why=reason, now=at)
        out: Dict[str, Any] = {
            "ok": False, "latched": bool(latched.get("ok")),
            "latch_reason": latched.get("reason"),
            "cancelled": [], "still_open": [], "refused": [],
            "fills_during_stop": [], "reservation": None,
            "label": ("STOP latches first and never treats a cancel request "
                      "as a confirmed cancellation: only the re-read of each "
                      "order decides, and holds stay on anything still at "
                      "risk")}
        fills: List[Dict[str, Any]] = []
        #: a snapshot, because cancelling mutates the ledger as it goes
        open_now = [c for c, r in sorted(self._ledger["orders"].items())
                    if r.get("state") in OPEN]
        for coid in open_now:
            res = self._cancel(coid, at, fills)
            if res.get("refused"):
                out["refused"].append({"id": coid,
                                       "reason": res["refused"]})
                continue
            if res.get("filled", ZERO) > 0:
                out["fills_during_stop"].append(
                    {"id": coid, "qty": _s(res["filled"])})
            if res.get("terminal"):
                out["cancelled"].append(coid)
            else:
                out["still_open"].append(coid)
        if fills:
            out["fills_during_stop"].append({"booked": len(fills)})
        self._refresh_halt()
        saved = self._save_or_halt()
        out["ledger_saved"] = bool(saved)
        #: release only what is genuinely finished; uncertain orders and
        #: unsettled inventory keep their holds.
        out["reservation"] = self.sync_reservation()
        out["ok"] = bool(latched.get("ok")) and saved \
            and not out["still_open"] and not out["refused"]
        return out

    def pending_worst_case_usd(self, exclude: Any = None) -> Decimal:
        """The most the unsettled markets (other than `exclude`) can still
        lose: for each, its filled cost less min(UP, DOWN) -- a matched pair
        redeems 1.00 whichever side wins, an unmatched share may redeem 0.
        Never negative per market.

        AN ORDER NOT YET READ TERMINAL IS STILL RESERVED (owner 2026-12-10,
        #251 7592640485). A NEW / LIVE / UNCERTAIN order in another market
        -- a cancel requested but not confirmed, a timed-out submit -- may
        still fill until the venue's own re-read says it ended, so its
        unfilled remainder counts at full price (payout 0) on top of the
        filled worst case, and its market counts even before any fill. It
        can only lower the room."""
        open_by_m: Dict[str, Decimal] = {}
        # Collect pending fills in the same scan as open orders. A working
        # order is always charged even if its market is marked settled.
        combine = (_fast_history_on() and type(self) is Btc5mExecutor
                   and self._ledger_ok and "pending_settlement" not in vars(self))
        settled = self._ledger["settled"] if combine else None
        pending = set()
        for r in self._ledger["orders"].values():
            if combine:
                m = r.get("market")
                if m and m not in settled and (_dec(r.get("filled_qty")) or ZERO) > 0:
                    pending.add(str(m))
            if r.get("state") not in OPEN or not r.get("market"):
                continue
            left = (_dec(r.get("qty")) or ZERO) - (_dec(r.get("filled_qty"))
                                                   or ZERO)
            px = _dec(r.get("price"))
            if left <= 0:
                continue
            if px is None:
                raise PendingSettlementUnreadable("OPEN_ORDER_PRICE_UNREADABLE")
            m = str(r["market"])
            open_by_m[m] = open_by_m.get(m, ZERO) + left * px
        total = ZERO
        if not combine:
            pending = set(self.pending_settlement())
        #: THE FEES COUNT TOO: what the fills already paid (unless the cost
        #: carries them) and the worst fee of every order still working
        working = Btc5mExecutor._working_fees(self)
        if working is None:
            raise PendingSettlementUnreadable("OPEN_ORDER_FEE_UNREADABLE")
        for m in sorted(pending | set(open_by_m)):
            if exclude is not None and str(m) == str(exclude):
                continue
            legs = self.inventory(m)
            cost = legs[C.UP]["cost"] + legs[C.DOWN]["cost"] \
                + Btc5mExecutor.fees_outside_cost(self, m)
            sure = min(legs[C.UP]["qty"], legs[C.DOWN]["qty"])
            total += max(ZERO, cost - sure) + open_by_m.get(m, ZERO) \
                + sum((working.get(m) or {}).values(), ZERO)
        return total

    def pending_settlement(self) -> List[str]:
        """Markets we hold fills in that the venue has not settled for us.

        DERIVED, NOT STORED. A window is pending exactly when it has
        filled orders and is absent from `settled`, both of which are
        already on the durable ledger -- so the pending set survives a
        restart with no second place to forget to write, and a crash
        between closing a window and settling it loses nothing.

        AN UNREADABLE LEDGER IS NOT AN EMPTY ONE. When the durable ledger
        failed to load (corrupt, truncated, foreign rows) the in-memory
        ledger is blank, and answering [] would report "nothing pending"
        for windows that still hold fills. It raises instead, so every
        caller's existing fail-closed path (reconcile_pending's `error`,
        the campaign gate's PENDING_SETTLEMENT_UNREADABLE) applies.
        """
        if not self._ledger_ok:
            raise PendingSettlementUnreadable(
                self._ledger.get("halted_reason") or "LEDGER_UNREADABLE")
        settled = self._ledger["settled"]
        out = set()
        for r in self._ledger["orders"].values():
            # Historical rows dominate a long-running lane. Test the
            # same membership first so settled rows need no decimal parse.
            m = r.get("market")
            if isinstance(m, str) and m in settled:
                continue
            q = _dec(r.get("filled_qty")) or ZERO
            if q > 0 and m and m not in settled:
                out.add(str(m))
        return sorted(out)

    def sync_reservation(self) -> Dict[str, Any]:
        """Bring this lane's holds down to what its ledger shows at risk.

        WHAT EACH ORDER STILL HOLDS, read from the durable ledger:

          NEW / LIVE / UNCERTAIN   the whole hold. It may still fill, and
                                   an order whose fate cannot be read IS
                                   exposure. A cancel that was only
                                   requested, or timed out, leaves the row
                                   here: only the venue's own re-read moves
                                   an order to a terminal state.
          terminal, filled > 0,    what the fill cost. The unfilled
            market not settled     remainder can no longer trade; the
                                   filled part is inventory, and a losing
                                   contract pays nothing.
          terminal, nothing filled nothing. The venue confirmed it ended
            or market settled      with no fill, or settlement has paid.

        A HOLD OUTLIVES ITS ORDER. Releasing on terminal order state alone
        would drop exactly the risk that just became real.

        ONE RULE FOR EVERY AWKWARD ENDING. A partial fill, a cancel that
        raced a fill, a submission that timed out, a process that
        restarted -- all are "what does this order still carry, according
        to the ledger". It is a statement of state, so repeating it frees
        nothing twice, and it touches only this lane's holds.

        CALLED EVERY STEP as well as between windows. Until 2026-11-20 it
        ran only between windows, so a cancelled quote kept its hold for
        the rest of the window and requoting alone exhausted the envelope.
        """
        settled = self._ledger["settled"]
        keep: Dict[str, Any] = {}
        for c, r in self._ledger["orders"].items():
            if r.get("state") in OPEN:
                keep[c] = None                       # may still fill
                continue
            # A still-open order always keeps its hold, even if marked
            # settled. Avoid parsing historical fills only after this check.
            if isinstance(r.get("market"), str) and r["market"] in settled:
                continue
            filled = _dec(r.get("filled_qty")) or ZERO
            if filled > 0 and r.get("market") not in settled:
                cost = _dec(r.get("filled_cost"))
                if cost is not None and cost > ZERO \
                        and resv_gross_loss_split_on() and self.size_scaled():
                    #: GROSS/LOSS SPLIT: the filled part keeps its fee too
                    try:
                        cost += _pending_risk_fee(
                            r, filled, max(taker_fee_coef_floor() or D("0.11"),
                                           D("0.11")))
                    except ValueError:
                        cost = None  # retain the entire existing hold
                #: an unreadable cost keeps the WHOLE hold, never a guess
                keep[c] = cost if cost is not None and cost > ZERO else None
        return RESV.settle_to(lane=STRATEGY, keep=keep)

    def step(self, *, market: str, book: Any, t_in_window_s: Any,
             p_up: Any = None, p_source: Any = None,
             p_age_s: Any = None, loss_room_usd: Any = None,
             exposure_ceiling_usd: Any = None,
             settle_est: Any = None) -> Dict[str, Any]:
        """Poll, decide, cancel, place. One pass; returns what happened.

        `settle_est` (default None) is the settlement-filter estimate
        (L5_BTC5M_VALUATION_SETTLE_FILTER); it is handed to the dynamic
        accumulation arm only, and only when given."""
        now = self._now()
        #: the opening-gate verdict never outlives its step
        self._open_gate = None
        #: OPENING ATTRIBUTION (log only; default off: None -> no key)
        self._oa_on = _MH().open_candidate_doc() is not None
        #: logging only: the id every evidence line of this step carries
        self._step_id = next_step_id() if submit_evidence_log_on() else None
        #: STEP ACCOUNT SNAPSHOT: every step starts without one; it is armed
        #: only for the duration of this step (see STEP_ACCOUNT_SNAPSHOT_ENV)
        self._step_acct_rows = None
        self._step_acct_armed = step_account_snapshot_on()
        if predecision_account_on():
            #: PRE-DECISION ACCOUNT READ: the rows the runner read just
            #: before this step's decision, consumed by this step only
            _pa = getattr(self, "_primed_acct", None)
            self._primed_acct = None
            self._step_acct_armed = True
            self._step_bp = None
            if _pa is not None:
                self._step_acct_rows = (_pa[0], _pa[1], _pa[2])
                self._step_bp = (_pa[0], _pa[3]) if _pa[3] is not None \
                    else None
        #: C6 LATENCY MEASUREMENT (default off): one env read when unset
        _lat_on = _LAT().measure_on()
        if _lat_on:
            _LAT().begin_step(self, market)
        report: Dict[str, Any] = {
            "market": market, "action": None, "why": None, "placed": [],
            "cancelled": [], "refused": [], "would_submit": [], "fills": [],
            "inventory": None, "exposure": {}, "halted_reason": None,
            "arming_refusal": None}

        def done() -> Dict[str, Any]:
            #: the step snapshot never outlives its step
            self._step_acct_rows, self._step_acct_armed = None, False
            if predecision_account_on():
                self._step_bp = None
            if _lat_on:
                _lr = _LAT().end_step(self)
                if _lr is not None:
                    report["latency"] = _lr
            report["arming_refusal"] = self.arming_refusal(market, now)
            if self._oa_on and self._ledger_ok and isinstance(market, str):
                #: reporting only; it can never fail or alter a step
                try:
                    report["open_attr"] = self._open_attr(
                        market, now, t_in_window_s, report)
                except Exception as exc:                       # noqa: BLE001
                    report["open_attr"] = {"error": type(exc).__name__}
            if self._ledger_ok:
                report["inventory"] = self.inventory(market)
                report["exposure"]["btc5m"] = C.exposure(
                    report["inventory"], self._resting(market, now))
            report["halted_reason"] = self.halted_reason
            #: WHERE THE RESIDUAL IS, as one named phase. REPORTED, not
            #: enforced: uncertainty is already enforced upstream by the
            #: HALT_ORDER latch and the CANCEL_PENDING refusal, and a
            #: second enforcement point over the same facts is how two
            #: records of one truth start disagreeing. This is the
            #: observable an operator reads.
            if self._ledger_ok:
                try:
                    from src import l5_residual_phase as _rp
                    report["residual_phase"] = _rp.phase(
                        orders=[r for r in self._ledger["orders"].values()
                                if r.get("market") == market],
                        inventory=report["inventory"] or {},
                        halted=bool(self.halted_reason),
                        window_closed=bool(report.get("window_closed")),
                        chosen_action=report.get("action"))
                except Exception as exc:                   # noqa: BLE001
                    #: an observable must never be able to fail a step
                    report["residual_phase"] = {
                        "phase": None,
                        "why": "PHASE_UNAVAILABLE:%s" % type(exc).__name__}
            return report

        if not self._ledger_ok or not isinstance(market, str) or not market:
            report["action"] = "HALTED" if not self._ledger_ok else "MARKET_UNREADABLE"
            report["why"] = self.halted_reason
            return done()
        if self._ledger.get("halt_kind") == HALT_WRITE:
            self._save_or_halt()                  # the disk may be back
        # 1. the venue's word on our orders, before anything is decided
        report["fills"].extend(self.poll()["fills"])
        self._step_book = book
        #: re-entry inputs belong to ONE step's planner call (set there only)
        self._cycle_reentry_ctx = None
        if _MH().inv_recovery_on():
            #: INVENTORY RECOVERY (default off): this window's UP book per
            #: step, the past-only input of the recovery hazard
            self._inv_book_note(market, t_in_window_s, book)
        #: OPENING CANDIDATE GATES (L5_BTC5M_OPEN_MIN_DELAY_S /
        #: L5_BTC5M_OPEN_MAX_SPREAD_TICKS; default off -> None, nothing
        #: reported): this step's verdict, from the step's own start time
        #: and pricing book, read by `_open_gate_hold`. It can only HOLD.
        _ogc = _MH().open_gate_config()
        if _ogc is not None:
            self._open_gate = _MH().open_gate(_ogc, t_in_window_s, book)
            if self._open_gate is not None:
                report["open_gate"] = dict(self._open_gate)
        #: PATIENT MAKER / MOVE FROM FILL (default off: two env reads):
        #: remember, in memory, the step that first sees the first fill
        if (_MH().open_patient_wait_s() is not None
                or _MH().open_move_from_fill_on()):
            try:
                self._open_fill_note(market, t_in_window_s, book)
            except Exception:                                  # noqa: BLE001
                #: no reference = no early trigger (never the old rule)
                pass
        #: the step's model probability, read only by the default-OFF
        #: loss-cap completion (L5_BTC5M_LOSSCAP_COMPLETION)
        self._step_p = (p_up, p_age_s)
        if _lat_on:
            _LAT().note_decision(self)
        #: C6 ENGINE HOOK (default off): the shared engine's keep-or-cancel
        #: call on every step/wake; cancels by exact id, confirmed by re-read
        if (vars(self).get("_c6_hook") is not None
                and _LAT().engine_hook_on() and self._ledger_ok):
            try:
                _LAT().run_hook(self, market, book, now, report)
            except Exception as exc:                           # noqa: BLE001
                report["engine_hook"] = {"error": type(exc).__name__}
            if report["cancelled"]:
                self._refresh_halt()
                self._save_or_halt()
        #: GIVE BACK WHAT THE POLL JUST PROVED FINISHED, before this step
        #: asks for room. Only when the ledger that proves it is on disk: a
        #: release justified by state a restart would not find is not one.
        #: A sync that fails releases nothing, which refuses and never
        #: permits.
        if self._ledger_ok and self._ledger.get("halt_kind") != HALT_WRITE:
            try:
                _sync = self.sync_reservation()
            except Exception as exc:                           # noqa: BLE001
                _sync = {"ok": False, "reason": type(exc).__name__}
            report["exposure"]["reservation_sync"] = _sync
        #: THE CONSECUTIVE-LOSS STOP is checked every step, not only when
        #: an order is attempted: after a restart with resting orders and
        #: no new decision it must still pause and cancel.
        if getattr(self, "_campaign_terminal", None) is None:
            _hd = campaign_loss_halt_doc()
            if consecutive_stop_params(_hd) not in (None, "UNREADABLE"):
                _cv = campaign_loss_verdict(_hd, self.settled_history(), now)
                if _cv.get("reason") == CONSEC_STOP_REASON:
                    self._campaign_terminal = {
                        "reason": CAMPAIGN_CONSEC_TERMINAL_REFUSAL,
                        "campaign_id": _cv.get("campaign_id"),
                        "loss_basis": _cv.get("loss_basis"),
                        "gross_lost_usd": _cv.get("gross_lost_usd"),
                        "gross_room_usd": _cv.get("gross_room_usd"),
                        "max_loss_usd": _cv.get("max_loss_usd"),
                        "stop_markets": _cv.get("stop_markets"),
                        "market": market,
                        "at": now.isoformat() if now is not None else None,
                        "logged": False}
        #: HARD CAMPAIGN EXPIRY, every step and independent of any order
        #: attempt: past the effective expiry (or with an unreadable
        #: deadline) our resting orders are cancelled by exact id and the
        #: durable state leaves ARMED, so a restart cannot resume. Every
        #: submit is refused by `arming_refusal` (the `_place` gate);
        #: polling and reconciliation go on. Nothing here re-arms.
        if now is not None and HX.passed(now):
            self._hard_expiry_unwind(now, report)
        #: CAMPAIGN TERMINAL: once the campaign loss halt has refused as
        #: exhausted, nothing is decided or submitted again by this
        #: process. Our resting orders are withdrawn by exact id and the
        #: step reports the latch. Nothing here clears it.
        if getattr(self, "_campaign_terminal", None) is not None:
            report["action"], report["why"] = "CAMPAIGN_TERMINAL", \
                self._campaign_terminal.get("reason")
            self._campaign_terminal_unwind(now, report)
            return done()
        if (os.getenv("L5_BTC5M_OPEN_KEEP_BID") == "ON"
                and self._withdraw_bad_flat_pair(market, now, report)):
            report["action"], report["why"] = "CANCEL", BAD_OPEN_LEAVES
            return done()
        # 2. the pure decision, on the ledger's inventory and resting orders
        try:
            self._step_ceiling = _dec(exposure_ceiling_usd)
            self._step_loss_room = _dec(loss_room_usd)
            _params = self.effective_params(exposure_ceiling_usd)
            #: LOCK-AND-GROW A/B: the arm is decided by the window alone
            #: and is the ONLY parameter that differs between arms.
            _lg = lock_grow_arm(market)
            if _lg["mode"] == "ALTERNATE":
                _params = type(_params)(**dict(
                    vars(_params),
                    straddle_trajectory_lock_preserve=_lg["on"]))
            #: NO-AVERAGING-DOWN A/B: likewise decided by the window alone.
            _nv = no_avg_down_arm(market)
            if _nv["mode"] == "ALTERNATE" and not _nv["on"]:
                _params = type(_params)(**dict(
                    vars(_params), straddle_no_avg_down_tol=None))
            if _nv["mode"] != "OFF":
                report["no_avg_down_arm"] = dict(_nv)
            #: OPENING-OFFSET PROBE: likewise decided by the window alone;
            #: the control arm runs with the offset at 0.
            _oo = open_offset_arm(market)
            if _oo["mode"] == "ALTERNATE" and not _oo["on"]:
                _params = type(_params)(**dict(
                    vars(_params), straddle_open_offset_ticks=0))
            if _oo["mode"] != "OFF":
                report["open_offset_arm"] = dict(_oo, ticks_applied=0)
            #: ADAPTIVE COMPLETION A/B: likewise decided by the window.
            #: Arm A (and OFF) leaves Params untouched.
            _ac = adaptive_completion_arm(market)
            if _ac["on"]:
                _params = type(_params)(**dict(
                    vars(_params), adaptive_completion=True,
                    ac_loss_budget_usd=_ac["_budget"],
                    ac_min_dwell_s=_ac["_dwell"],
                    ac_ev_margin_usd=_ac["_margin"]))
            from src import l5_btc5m_fcv as _FCV
            _fa = _FCV.arm(_slug_window_index(market))
            if _fa["mode"] == "ALTERNATE" and _fa["on"]:
                _params = type(_params)(**dict(vars(_params),
                                               winwin_fcv=True))
            if _fa["mode"] != "OFF":
                report["winwin_fcv_arm"] = dict(_fa)
            #: PROFIT A/B/C ROTATION (default off): one env read when unset.
            _pabc = self._profit_abc(market)
            if _pabc["mode"] != "OFF":
                report["profit_abc_arm"] = dict(_pabc)
            if _ac["mode"] != "OFF":
                report["adaptive_completion_arm"] = {
                    k: v for k, v in _ac.items() if not k.startswith("_")}
            if _lg["mode"] != "OFF":
                report["lock_grow"] = dict(
                    _lg, min_usd=str(_params.straddle_trajectory_lock_min_usd),
                    dip_usd=str(_params.straddle_trajectory_dip_usd))
            #: THE BEHAVIOUR PROBE. With no document in the environment
            #: this is one dict lookup and changes nothing -- not even the
            #: report. With one, the verdict is ALWAYS reported, and the
            #: waiver is attached only when the document is valid for THIS
            #: market at THIS instant and the effective configuration meets
            #: every precondition. It arms nothing: `_place` and the whole
            #: arming chain below are untouched.
            self._step_probe = None
            if self._ev_waiver_fn is not None:
                _probe = self._ev_waiver_fn(market=market, now=now,
                                            params=_params)
                #: read only by the default-OFF taker opening gate
                self._step_probe = _probe
                if isinstance(_probe, Mapping) and _probe.get("present"):
                    report["behaviour_probe"] = {
                        k: _probe.get(k) for k in (
                            "present", "ok", "reason", "class", "market",
                            "max_window_loss_usd", "expires_utc",
                            "completion")
                        if k in _probe}
                    if _probe.get("ok") is True:
                        _params = C.with_ev_waiver(_params)
                        if completion_taker_granted(_probe, now):
                            _params = C.with_completion_taker(_params)
                            report["behaviour_probe"][
                                "taker_completion_only"] = True
            #: ACCUMULATION CAMPAIGN ARM (default off; the injected
            #: `accum_arm_fn`). Off: nothing here runs
            #: beyond one environment read, and nothing is reported.
            _acc = None
            _accm = (os.environ.get(ACCUMULATION_ENV) or "").strip()
            if _accm in ("ALTERNATE", "ALL"):
                _pv = _probe if self._ev_waiver_fn is not None else None
                try:
                    _acc = (dict(self._accum_arm_fn(market, _pv))
                            if self._accum_arm_fn is not None else
                            {"mode": _accm, "arm": "BASELINE",
                             "on": False, "why": "ARM_FN_NOT_WIRED"})
                except Exception as _e:                    # noqa: BLE001
                    _acc = {"mode": _accm, "arm": "BASELINE",
                            "on": False,
                            "why": "ARM_ERROR:%s" % type(_e).__name__}
                report["accumulation_arm"] = dict(_acc)
                #: DYNAMIC ACCUMULATION (default off): its recorder-freshness
                #: input. Only fetched with L5_BTC5M_DYNAMIC_ACCUM set and the
                #: arm on; unset changes nothing here.
                if _acc.get("on") is True and (os.environ.get(
                        "L5_BTC5M_DYNAMIC_ACCUM") or "").strip():
                    try:
                        from src import l5_btc5m_recorder_gate as _RG
                        _acc = dict(_acc, recorder=dict(_RG.check(market)))
                    except Exception as _e:                # noqa: BLE001
                        _acc = dict(_acc, recorder={
                            "ok": False,
                            "why": "ERROR:%s" % type(_e).__name__})
                if _acc.get("on") is True and settle_est is not None:
                    _acc = dict(_acc, settle=(
                        dict(settle_est) if isinstance(settle_est, Mapping)
                        else {"ok": False, "reason": "UNREADABLE"}))
            self._accum_arm = (_acc or {}).get("arm")
            _inv_now = self.inventory(market)
            if isinstance(report.get("open_offset_arm"), dict):
                #: FLAT = no inventory on either side: the state in which a
                #: leg is an OPENING leg. Known in BOTH arms, so the control
                #: arm's opening legs can be counted the same way.
                report["open_offset_arm"]["flat"] = all(
                    (_inv_now.get(s_) or {}).get("qty", 0) == 0
                    for s_ in C.SIDES)
            decision = C.decide(
                book=book, t_in_window_s=t_in_window_s,
                inventory=(self._with_fill_lots(market, _inv_now)
                           if C.unmatched_basis_on() else _inv_now),
                resting=self._resting(market, now),
                params=_params,
                p_up=p_up, p_source=p_source,
                #: BOTH OF THESE WERE DROPPED HERE, and the late
                #: favourite cannot clear its own gates without them.
                #: `decide` defaults each to None; `LF.evaluate` then
                #: refuses PROBABILITY_STALE on an unreadable age and
                #: BUDGET_UNREADABLE on an unreadable loss room. Worse
                #: than refusing, it refused INVISIBLY: `why_s` keeps
                #: whatever the straddle decided, so the step reported
                #: ENTRY_EV_P_PAIR_NATURAL_NOT_SET and pointed the
                #: investigation at the straddle's parameters while the
                #: real cause was a value this signature never carried.
                p_age_s=p_age_s, loss_room_usd=loss_room_usd,
                recovery_history=(
                    self.recovery_history(market, now)
                    if _params.straddle_recovery_mode != C.RECOVERY_OFF
                    else None),
                last_fill_px=(
                    self.last_fill_px(market)
                    if _params.straddle_no_avg_down_tol is not None
                    else None),
                **({"accumulation": _acc} if _acc is not None
                   and _acc.get("on") is True else {}))
        except Exception as exc:                               # noqa: BLE001
            report["action"], report["why"] = "CONTROLLER_ERROR", type(exc).__name__
            return done()
        report["action"], report["why"] = decision["action"], decision["why"]
        #: DYNAMIC SIZING TRACE (observability only): present only when the
        #: sizing layer ran, so a flag-off step reports byte-identically.
        if isinstance(decision.get("dynamic_sizing"), Mapping):
            report["dynamic_sizing"] = decision["dynamic_sizing"]
        #: HYBRID LADDER TRACE (observability only): rung chosen per order,
        #: queue keeps and taker verdicts. Present only with HYBRID_EXEC on.
        if isinstance(decision.get("hybrid_exec"), Mapping):
            report["hybrid_exec"] = decision["hybrid_exec"]
        #: ADAPTIVE COMPLETION TRACE: payoffs, EVs, chosen action. Arm B only.
        if isinstance(decision.get("adaptive_completion"), Mapping):
            report["adaptive_completion"] = decision["adaptive_completion"]
        if isinstance((decision.get("evaluation") or {}).get("accumulation"),
                      Mapping):
            report["accumulation_eval"] = dict(
                decision["evaluation"]["accumulation"])
        #: WIN-WIN ACCUMULATION CANDIDATE TRACE (logging only): present
        #: only when the Win-Win step narrowed an accumulation add.
        if isinstance((decision.get("evaluation") or {}).get(
                "winwin_accum_trace"), Mapping):
            report["winwin_trace"] = dict(
                decision["evaluation"]["winwin_accum_trace"])
        report["entry_eval"] = {k: (_s(v) if isinstance(v, Decimal) else v)
                                for k, v in ((decision.get("evaluation") or {})
                                             .get("entry") or {}).items()}
        report["hedge_eval"] = {k: (_s(v) if isinstance(v, Decimal) else v)
                                for k, v in ((decision.get("evaluation") or {})
                                             .get("hedge") or {}).items()}
        _se = decision.get("evaluation") or {}
        if isinstance(report.get("open_offset_arm"), dict):
            #: the offset ACTUALLY applied this step: k only while the
            #: window is flat on both sides in the treatment arm, else 0
            _ooe = _se.get("open_offset") if isinstance(_se, Mapping) \
                else None
            if isinstance(_ooe, Mapping):
                report["open_offset_arm"]["ticks_applied"] = \
                    _ooe.get("ticks_applied", 0)
        if isinstance(_se, Mapping) and "recovery" in _se:
            #: present only when the opt-in recovery is on
            report["recovery_eval"] = _se.get("recovery")
        if isinstance(_se, Mapping) and ("payoff_sizing" in _se
                                         or "side_refusals" in _se):
            report["sizing_eval"] = {
                "payoff_sizing": _se.get("payoff_sizing"),
                "side_refusals": _se.get("side_refusals")}
            #: present only while the no-averaging-down guard is on
            if isinstance(_se.get("no_avg_down"), Mapping):
                report["sizing_eval"]["no_avg_down"] = {
                    k: v for k, v in _se["no_avg_down"].items()
                    if not str(k).startswith("_")}
            #: present only while the action evaluation is on: a compact
            #: summary, so the STEP log stays small
            if isinstance(_se.get("action_eval"), Mapping):
                _a = _se["action_eval"]
                report["action_eval"] = {
                    k: _a.get(k) for k in (
                        "fair", "worst_before", "best", "best_guarantee",
                        "lock_growing", "hard_blocked_guarantee",
                        "n_candidates", "n_positive", "blocked_positive",
                        "why", "error") if k in _a}
                report["action_eval"]["top"] = list(_a.get("top") or [])[:3]
            #: present only while the late-extension cutoff is configured
            if isinstance(_se.get("completion_depth_cap"), Mapping):
                report["sizing_eval"]["completion_depth_cap"] = dict(
                    _se["completion_depth_cap"])
            if isinstance(_se.get("late_extend_cutoff"), Mapping):
                report["sizing_eval"]["late_extend_cutoff"] = {
                    k: v for k, v in _se["late_extend_cutoff"].items()
                    if not str(k).startswith("_")}
        #: THE COMPLETION'S OWN VERDICT (default off; see
        #: STEP_LOG_COMPLETION_ENV). Reporting only, built after the
        #: decision: it cannot alter an order.
        if step_log_completion_on() and isinstance(_se, Mapping):
            _cv = completion_verdict(_se.get("completion"),
                                     _se.get("pair_completion"))
            if _cv is not None:
                if not isinstance(report.get("sizing_eval"), dict):
                    report["sizing_eval"] = {}
                report["sizing_eval"]["completion"] = _cv
        #: THE MISSED OPPORTUNITIES, which were being thrown away.
        #:
        #: Only `entry` and `hedge` were lifted out of the decision, so
        #: the late favourite's own evaluation never reached the step
        #: report or the log. That evaluation is the ONLY record of a
        #: qualifying opportunity we did not take: it carries the side,
        #: the favourite's ask and depth, and `considered` -- every one
        #: of 0.97/0.98/0.99 with its EV per share, its break-even
        #: probability and, when refused, whether it WOULD_CROSS or fell
        #: EDGE_BELOW_MARGIN.
        #:
        #: Without it a window that passed up a fill is indistinguishable
        #: from a window that had nothing to pass up, and the adverse-
        #: selection question -- were the ones we skipped the ones that
        #: would have lost? -- cannot be asked of the tape afterwards.
        #: The arbiter's choice goes beside it for the same reason: a
        #: candidate refused because a straddle rung outranked it is a
        #: different fact from one that never qualified.
        _ev = decision.get("evaluation") or {}
        report["late_eval"] = {
            k: (_s(v) if isinstance(v, Decimal) else v)
            for k, v in (_ev.get("late_favorite") or {}).items()}
        report["arbiter_eval"] = {
            k: (_s(v) if isinstance(v, Decimal) else v)
            for k, v in (_ev.get("arbiter") or {}).items()}
        if decision["action"] == C.DISABLED:
            return done()
        todo = [o for o in decision["orders"] if isinstance(o, Mapping)]
        #: ACCUMULATION HOUSEKEEPING. Only when the ledger holds one of our
        #: own accumulation orders, so a lane that never accumulated is
        #: untouched: (a) outside an ON arm every such order is withdrawn by
        #: its exact id; (b) inside one, when the core wants a PLACE that
        #: the live-order limit would refuse, ours yields its slot first.
        if any(r.get("reason") == C.ACCUM_REASON and r.get("state") in OPEN
               for r in self._ledger["orders"].values()):
            todo = self._accum_housekeeping(
                market, now, todo, bool(_acc and _acc.get("on") is True),
                report)
        #: TWO-SIDED OPEN (default off): the mode owns its own resting set
        #: and withdraws it itself (by exact id, on a failed subset-risk
        #: check, a reserve breach or a re-price); the core's per-step
        #: cancels of WINWIN_SEED orders would otherwise re-peg them every
        #: step (no patience). Hard expiry, campaign-terminal and halt
        #: unwinds still cancel every order of ours.
        #: INVENTORY FIRST owns its one order the same way, but ONLY on a
        #: book proven fresh: on a stale or unknown book the core's cancels
        #: run untouched and the mode itself withdraws its order below.
        _cycle = position_cycle_requested(os.environ)
        _ifm = inventory_first_on() or _cycle
        _if_book = self._inventory_first_book(now) if _ifm else None
        #: POSITION CYCLE, LIVENESS-ONLY REFUSAL (see `cycle_liveness_keep`):
        #: the resting cover of a confirmed one-sided position stays in
        #: place; nothing is placed or re-priced and everything else of ours
        #: is withdrawn exactly as on any other unusable book.
        _lh_keep: set = set()
        if _cycle and _if_book is None:
            _lh_keep = cycle_liveness_keep(
                getattr(self, "_step_book", None), self._safe_inventory(market),
                [(c_, r) for c_, r in self._ledger["orders"].items()
                 if r.get("market") == market], t_in_window_s, "WINWIN_SEED")
            #: remembered for the step(s) on which the book is back but not
            #: yet shown stable (see the FRESH_STABLE_BOOK_REQUIRED keep)
            self._cycle_lh = market if _lh_keep else None
            _lo = (getattr(self, "_step_book", None) or {}).get("cycle_liveness_only") \
                if isinstance(getattr(self, "_step_book", None), Mapping) else None
            if _lo in CYCLE_LIVENESS_ONLY and first_check_active():
                #: a CONFIRMED one-sided position on a book the cycle's own
                #: liveness rule refuses: the first check cannot be made on
                #: it, so the window's crossing is closed (never sent later)
                _li = self._safe_inventory(market)
                if (_li is not None and (_li[C.UP]["qty"] > ZERO) != (_li[C.DOWN]["qty"] > ZERO)
                        and not any(r.get("market") == market and (
                            r.get("reason") == TAKER_OPEN_COMPLETE_REASON
                            or r.get("post_only") is False)
                            for r in self._ledger["orders"].values())
                        and self._first_check_close(market, _lo, t_in_window_s)):
                    report["first_check_closed"] = _lo
            if _lh_keep:
                report["cycle_liveness_hold"] = {
                    "why": self._step_book.get("cycle_liveness_only"),
                    "kept": sorted(_lh_keep)}
                todo = [o for o in todo if not (
                    o.get("op") == "CANCEL" and o.get("id") in _lh_keep)]
        if self._winwin_two_sided_on() or (_ifm and _if_book is not None):
            _wwo = {c_ for c_, r in self._ledger["orders"].items()
                    if r.get("market") == market
                    and r.get("reason") == "WINWIN_SEED"}
            _skip = [o for o in todo if o.get("op") == "CANCEL"
                     and o.get("id") in _wwo]
            if _skip:
                report["winwin_core_cancel_skipped"] = [o.get("id")
                                                        for o in _skip]
                todo = [o for o in todo if not (
                    o.get("op") == "CANCEL" and o.get("id") in _wwo)]
        #: C6 INTEGRATED (default off): the engine's set step is the ONLY
        #: submitter/canceller during the window; the core's ops are a trace.
        #: Hard expiry, campaign-terminal, halt and end-of-window unwinds
        #: are separate paths and still cancel every order of ours.
        if (self._winwin_two_sided_on() and (os.environ.get(
                "L5_BTC5M_C6_INTEGRATED") or "").strip() == "ON" and todo):
            report["c6_core_ops_advisory"] = [
                {"op": o.get("op"), "side": o.get("side"),
                 "price": _s(_dec(o.get("price")) or ZERO)} for o in todo]
            todo = []
        # 3. cancels: only ours, by exact id, each proved by a re-read
        raced = False
        for op in (o for o in todo if o.get("op") == "CANCEL"):
            res = self._cancel(op.get("id"), now, report["fills"])
            if res.get("refused"):
                report["refused"].append({"order": dict(op),
                                          "reason": res["refused"]})
                continue
            report["cancelled"].append(res)
            raced = raced or res["filled"] > 0
        if report["cancelled"]:
            self._refresh_halt()
            self._save_or_halt()
        if _cycle:
            # Only the seed set owns maker placement. Even a malformed
            # selector must never fall through to another submitting path.
            todo = [o for o in todo if o.get("op") != "PLACE"]
        # 4. places. A fill found while cancelling changed the inventory the
        #    decision was made on, so that decision's orders are not sent.
        for op in (o for o in todo if o.get("op") == "PLACE"):
            if raced:
                report["refused"].append({
                    "order": dict(op),
                    "reason": "DECISION_STALE_FILL_DURING_CANCEL"})
                continue
            #: OPENING-LEG CLASSIFICATION. Reporting only: computed from
            #: the step's own book, appended to the report, never read.
            _ol = opening_leg_classification(
                op, self._safe_inventory(market),
                getattr(self, "_step_book", None))
            if _ol is not None:
                report.setdefault("opening_legs", []).append(_ol)
            #: OPENING GUARD (default off; see OPEN_AFTER_REJECT_GUARD_ENV)
            _gs = open_after_reject_guard_s()
            if _gs > 0:
                _blk = open_after_reject_block(
                    op, [r for r in self._ledger["orders"].values()
                         if r.get("market") == market],
                    self.inventory(market), now, _gs)
                if _blk is not None:
                    report["refused"].append({
                        "order": dict(op),
                        "reason": OPEN_AFTER_REJECT_REASON,
                        "detail": _blk})
                    #: structured twin of the bare reason (reporting only)
                    report.setdefault("refused_detail", []).append(
                        open_after_reject_detail(op, _blk))
                    continue
            #: WIN-WIN SEED MODE (default off; src/l5_btc5m_winwin_seed.py):
            #: the mode owns every new PLACE of this market; the core's
            #: cancels still run above.
            if (os.environ.get("L5_BTC5M_WINWIN_SEED") or "").strip() == "ON":
                report["refused"].append({
                    "order": dict(op), "reason": "WINWIN_MODE_OWNS_PLACEMENT"})
                continue
            if simple_rules_on() or _ifm:
                #: A selector without the Win-Win seed mode: fail closed
                report["refused"].append({
                    "order": dict(op),
                    "reason": ("INVENTORY_FIRST:WINWIN_SEED_OFF" if _ifm
                               else SIMPLE_RULES_INVALID + ":WINWIN_SEED_OFF")})
                continue
            #: PROFIT LOCK (default off; see src/l5_btc5m_profit_lock.py).
            #: Unset: one environment read, nothing imported or reported.
            if self._profit_lock_on(market):
                _pl = self._profit_lock_verdict(market, op, now)
                report.setdefault("profit_lock", []).append(_pl)
                if not _pl.get("ok"):
                    report["refused"].append({
                        "order": dict(op), "reason": _pl.get("reason"),
                        "detail": _pl.get("detail")})
                    continue
            self._place(market, op, now, report)
            if getattr(self, "_campaign_terminal", None) is not None:
                #: the rest of this decision's orders would be refused on
                #: the same verdict; they are not attempted
                break
        if _ifm:
            # Each selector owns all placement. Only the opt-in position
            # cycle with its separate grant can run opening recovery here.
            _iff = position_cycle_fault() if _cycle else inventory_first_fault()
            if _cycle and decision["action"] == C.DISABLED:
                _iff = "POSITION_CYCLE_DISABLED"
            if _iff is None and self._profit_accum_on(market):
                _iff = INVENTORY_FIRST_INVALID + ":PROFIT_ACCUM"
            if _iff is not None:
                report["winwin"] = {"why": "INVENTORY_FIRST_CONFIG_CONFLICT",
                                    "fault": _iff}
                self._inventory_first_withdraw(market, now, report)
            elif _if_book is None:
                #: FAIL CLOSED: nothing is sent on a stale or unknown book
                #: and nothing of the mode's stays resting on one
                report["winwin"] = {"why": "INVENTORY_FIRST_BOOK_STALE"}
                self._inventory_first_withdraw(market, now, report, keep=_lh_keep)
                #: and the next send needs a fresh AND stable quote
                self._if_quote = {"market": market, "prev": None,
                                  "need": True, "stable": {}}
            elif not raced and getattr(self, "_campaign_terminal", None) is None:
                _q = self._inventory_first_quote(market, _if_book, self._ledger["orders"].values())
                _na = len(report.get("presend_aborted") or ())
                try:
                    hold = False
                    if _cycle and os.environ.get(WW_OPEN_TAKER_ENV) == "ON":
                        # Call the same bounded recovery path as other seed
                        # packages. Let it see the flat book to anchor the
                        # opening bid. Never cross to fund a later cycle.
                        rows = self._taker_open_rows(market)
                        pending = any(r.get("reason") == TAKER_OPEN_COMPLETE_REASON
                                      and r.get("state") in OPEN for _, r in rows)
                        inv = self.inventory(market)
                        if pending or any(inv[s]["qty"] == ZERO for s in C.SIDES):
                            fb = self._mh_fallback_step(
                                market, now, t_in_window_s, report, loss_room_usd)
                            hold = bool(fb.get("hold_maker") or report.get("placed"))
                    if not hold and getattr(self, "_campaign_terminal", None) is None:
                        # The maker set can discover the first fill while
                        # withdrawing an opening. The normal check above
                        # would have seen flat inventory in that case.
                        nf, nc = len(report["fills"]), len(report["cancelled"])
                        self._winwin_step(market, now, t_in_window_s, report)
                        if (_cycle and os.getenv(WW_OPEN_TAKER_ENV) == "ON"
                                and os.getenv(WW_OPEN_TAKER_WAIT_ENV) == "0"
                                and len(report["fills"]) > nf
                                and len(report["cancelled"]) > nc
                                and not report["placed"] and not report["refused"]):
                            self._cycle_cancel_fill_check(
                                market, now, t_in_window_s, report, loss_room_usd, nf, nc)
                except Exception as exc:                       # noqa: BLE001
                    report["winwin"] = {"why": "INVENTORY_FIRST_ERROR:%s" % type(exc).__name__}
                    if _cycle:
                        self._mh_fb_ctx = None
                        self._inventory_first_withdraw(market, now, report)
                if _cycle and report.get("placed"):
                    _q["need"] = False
                if len(report.get("presend_aborted") or ()) > _na:
                    _q["need"] = True                  # a pre-send abort
            else:
                self._if_quote = None
            if getattr(self, "_campaign_terminal", None) is not None:
                self._campaign_terminal_unwind(now, report)
            return done()
        #: PROFIT-FUNDED ACCUMULATION (default off): one env read when unset.
        if (self._profit_accum_on(market)
                and not (self._winwin_two_sided_on() and (os.environ.get(
                    "L5_BTC5M_C6_INTEGRATED") or "").strip() == "ON")
                and not raced and decision["action"] != C.DISABLED
                and getattr(self, "_campaign_terminal", None) is None):
            try:
                self._profit_accum_step(market, now, t_in_window_s, report)
            except Exception as exc:                           # noqa: BLE001
                report["profit_accum"] = {
                    "why": "ERROR:%s" % type(exc).__name__}
        #: TAKER OPENING PAIR (L5_BTC5M_TAKER_OPEN=YES only; default OFF:
        #: one env read, nothing imported, nothing reported). It runs BEFORE
        #: the Win-Win step so a taker-acquired pair is the initial pair the
        #: maker layer (C7 replenishment) builds on in this same step.
        _to_hold = False
        #: MAKER-FIRST HYBRID "M" (L5_BTC5M_MAKER_HYBRID=YES only; default
        #: OFF: one env read). It owns placement through the Win-Win set
        #: step (its proposal replaces the seed's); its taker FALLBACK runs
        #: here, before that step, under its own switch. With M on the
        #: taker opening pair (H1) does not run.
        _mh_on = _MH().on()
        if (_mh_on
                and (os.environ.get("L5_BTC5M_WINWIN_SEED") or "").strip() == "ON"
                and not raced and decision["action"] != C.DISABLED
                and getattr(self, "_campaign_terminal", None) is None):
            _mc0 = _MH().config()
            if isinstance(_mc0, dict) and _mc0.get("taker_pair_last_resort"):
                try:
                    _to_hold = self._mh_last_resort(market, now, t_in_window_s,
                                                    report, loss_room_usd)
                except Exception as exc:                       # noqa: BLE001
                    self._taker_open_ctx = None
                    report.setdefault("maker_hybrid", {})["last_resort"] = {
                        "outcome": "REFUSED:ERROR:%s" % type(exc).__name__}
                    _to_hold = True
            if _MH().fallback_on() and not _to_hold:
                try:
                    _to_hold = bool(self._mh_fallback_step(
                        market, now, t_in_window_s, report,
                        loss_room_usd).get("hold_maker"))
                except Exception as exc:                       # noqa: BLE001
                    self._mh_fb_ctx = None
                    report.setdefault("maker_hybrid", {})["fallback"] = {
                        "outcome": "REFUSED:ERROR:%s" % type(exc).__name__,
                        "hold_maker": True}
                    _to_hold = True
            if _MH().cycle_taker_on() and not _to_hold:
                try:
                    _to_hold = bool(self._mh_cycle_taker_step(
                        market, now, t_in_window_s, report).get("hold_maker"))
                except Exception as exc:                       # noqa: BLE001
                    self._mh_ct_ctx = None
                    report.setdefault("maker_hybrid", {})["cycle_taker"] = {
                        "outcome": "CT_REFUSED:ERROR:%s" % type(exc).__name__,
                        "hold_maker": True}
                    _to_hold = True
            _mc = _MH().config()
            if (not _to_hold and isinstance(_mc, dict)
                    and _mc.get("completion")
                    and self._mh_taker_completion_due(market, t_in_window_s,
                                                      _mc, report)):
                #: D: the EXISTING selective taker completion (profit-
                #: locking, >= its min margin, its own three switches)
                try:
                    _ctr: Dict[str, Any] = {}
                    report.setdefault("maker_hybrid", {})["completion"] = _ctr
                    self._taker_open_h2(
                        market, now, report, {"h2_completion": True}, _ctr,
                        lambda oc, hold=False, **kw: _ctr.update(
                            kw, outcome=oc) or _ctr, "M_COMPLETION")
                except Exception as exc:                       # noqa: BLE001
                    report.setdefault("maker_hybrid", {})["completion"] = {
                        "outcome": "REFUSED:ERROR:%s" % type(exc).__name__}
        #: COMBINED (default off): this step's recovery evaluation, or None
        self._ww_comb_fb = None
        if (not _mh_on and os.environ.get(WW_OPEN_TAKER_ENV) == "ON"
                and (os.environ.get("L5_BTC5M_WINWIN_SEED") or "").strip() == "ON"
                and (not raced or raced_fill_recovery_on())
                and decision["action"] != C.DISABLED
                and getattr(self, "_campaign_terminal", None) is None):
            #: SEED-controller opening recovery (default OFF): M's existing
            #: fallback step on the seed's own two-sided opening
            if raced:
                report["raced_fill_recovery"] = True
            try:
                _to_hold = bool(self._mh_fallback_step(
                    market, now, t_in_window_s, report,
                    loss_room_usd).get("hold_maker"))
            except Exception as exc:                           # noqa: BLE001
                self._mh_fb_ctx = None
                report.setdefault("maker_hybrid", {})["fallback"] = {
                    "outcome": "REFUSED:ERROR:%s" % type(exc).__name__,
                    "hold_maker": True}
                _to_hold = True
            self._ww_comb_fb = (market, (report.get("maker_hybrid") or {})
                                .get("fallback"))
        if (_TO().on() and not _mh_on
                and (os.environ.get("L5_BTC5M_WINWIN_SEED") or "").strip() == "ON"
                and not raced and decision["action"] != C.DISABLED
                and getattr(self, "_campaign_terminal", None) is None):
            try:
                _to_hold = bool(self._taker_open_step(
                    market, now, t_in_window_s, report,
                    loss_room_usd).get("hold_maker"))
            except Exception as exc:                           # noqa: BLE001
                #: fail closed: nothing more is sent by this path this step,
                #: and the maker path is held for the step
                self._taker_open_ctx = None
                report["taker_open"] = {
                    "outcome": "REFUSED:ERROR:%s" % type(exc).__name__,
                    "hold_maker": True}
                _to_hold = True
        #: WIN-WIN SEED / PROTECTED ACCUMULATION (default off): one env read.
        if ((os.environ.get("L5_BTC5M_WINWIN_SEED") or "").strip() == "ON"
                and not raced and decision["action"] != C.DISABLED
                and getattr(self, "_campaign_terminal", None) is None
                and not _to_hold):
            try:
                self._winwin_step(market, now, t_in_window_s, report)
            except Exception as exc:                           # noqa: BLE001
                report["winwin"] = {"why": "ERROR:%s" % type(exc).__name__}
        if _mh_on:
            #: M telemetry (reporting only; never places or cancels)
            try:
                self._mh_report(market, t_in_window_s, report)
            except Exception as exc:                           # noqa: BLE001
                report.setdefault("maker_hybrid", {})["window_error"] = \
                    type(exc).__name__
        if getattr(self, "_campaign_terminal", None) is not None:
            self._campaign_terminal_unwind(now, report)
        return done()

    def _profit_abc(self, market: Any) -> Dict[str, Any]:
        """The PROFIT A/B/C arm of this window (L5_BTC5M_PROFIT_ABC=ROTATE),
        a pure function of the slug's slot; {"mode": "OFF"} when unset
        (nothing is imported)."""
        if (os.environ.get("L5_BTC5M_PROFIT_ABC") or "").strip() != "ROTATE":
            return {"mode": "OFF", "arm": None, "lock": False, "accum": False}
        from src import l5_btc5m_profit_lock as PL
        return PL.abc_arm(_slug_window_index(market))

    def _profit_lock_on(self, market: Any) -> bool:
        """ROTATE decides alone (arm A runs no veto even with
        L5_BTC5M_PROFIT_LOCK=ON); otherwise the existing flag."""
        a = self._profit_abc(market)
        if a["mode"] == "ROTATE":
            return bool(a["lock"])
        return (os.environ.get("L5_BTC5M_PROFIT_LOCK") or "").strip() == "ON"

    def _profit_accum_on(self, market: Any) -> bool:
        a = self._profit_abc(market)
        if a["mode"] == "ROTATE":
            return bool(a["accum"])
        return (os.environ.get("L5_BTC5M_PROFIT_ACCUM") or "").strip() == "ON"

    def _inventory_first_book(self, now: Optional[dt.datetime]) -> Any:
        """This step's book when it is proven fresh by the SAME test the
        simple-rules proposer uses (`simple_rules_book`: readable two-sided
        quote, known age, age plus time spent in the step within
        min(AUTH_PRICING_MAX_STREAM_AGE_S, Params.stale_book_s)); else
        None. No threshold of its own."""
        _chk = getattr(self, "_now", None)
        try:
            return simple_rules_book(getattr(self, "_step_book", None), now,
                                     _chk() if callable(_chk) else None)
        except Exception:                                      # noqa: BLE001
            return None

    def _inventory_first_quote(self, market: str, book: Any, orders=()) -> Dict[str, Any]:
        """FRESH AND STABLE QUOTE (in memory: after a restart no side is
        stable on the first step. A durable first-check refusal requires
        two fresh observations again, even on a new executor).
        `stable[side]`: the step before this one also had a fresh book of
        this market and that side's best bid then agrees with now within
        the existing pre-send touch tolerance (`presend_touch_tol`, ticks
        down / up; unset = equal). `need`: a stale book or a pre-send abort
        was seen and no order has been sent on a stable quote since; while
        it is set the mode sends nothing on a side whose quote is not
        stable. A resting complement is re-priced only on a stable quote,
        `need` or not. No threshold of its own."""
        from src import l5_btc5m_winwin_seed as WW
        was = getattr(self, "_if_quote", None)
        reset = not isinstance(was, dict) or was.get("market") != market
        # A stale step or executor restart erases the in-memory observation.
        # Recover the obligation, never a previous quote, from this market.
        refusal = None
        if reset or was.get("need"):
            refusal = next((r["presend_abort"] for r in orders
                            if r.get("market") == market
                            and r.get("reason") == TAKER_OPEN_COMPLETE_REASON
                            and _confirmed_abort(r)
                            and r["presend_abort"]["why"] == "FIRST_CHECK_IOC_PREVIEW_REFUSED"), None)
        if reset:
            was = {"prev": None, "need": bool(refusal) or getattr(self, "_if_quote", 0) is None}
        bids = {s_: WW.bid_of(s_, book) for s_ in C.SIDES}
        down, up = presend_touch_tol()
        stable = {}
        for s_ in C.SIDES:
            p0, p1 = (was.get("prev") or {}).get(s_), bids[s_]
            stable[s_] = (p0 is not None and p1 is not None
                          and -down <= (p1 - p0) / PRESEND_TICK <= up)
        quote = {"market": market, "prev": bids, "need": bool(was.get("need")), "stable": stable}
        if refusal and first_check_active():
            # Socket activity alone cannot establish two observations of
            # this market. Both must be fresh when sampled, after refusal.
            current = self._post_refusal_frame(book, refusal)
            prior = was.get("auth_book_proof")
            if (current is None or prior is None
                    or current[0] <= prior[0] or current[1] <= prior[1]
                    or current[2] <= prior[2]):
                quote["stable"] = dict.fromkeys(C.SIDES, False)
            quote["auth_book_proof"] = current
        self._if_quote = quote
        return quote

    @staticmethod
    def _recovery_frame_fresh(proof, checked):
        from src import l5_live_safety as safety
        _, receipt, venue = proof
        now = D(str(checked.timestamp()))
        return now - safety.AUTH_PRICING_MAX_STREAM_AGE_S <= venue <= receipt <= now

    def _post_refusal_frame(self, book, refusal):
        proof = book.get("auth_book_proof")
        if (book.get("price_source") != "AUTH_WS" or not isinstance(proof, tuple)
                or len(proof) != 3):
            return None
        count, receipt = map(_dec, proof[:2])
        venue = _btc5m_frame_epoch(proof[2])
        after = _dec(refusal.get("refused_at_s"))
        checked = self._now()
        if (count is None or count <= ZERO or count != count.to_integral_value()
                or receipt is None or after is None or checked is None
                or venue is None or not ZERO < after < venue):
            return None
        current = (count, receipt, venue)
        return current if self._recovery_frame_fresh(current, checked) else None

    def _inventory_first_withdraw(self, market: str,
                                  now: Optional[dt.datetime],
                                  report: Dict[str, Any], keep=()) -> None:
        """Cancel every open order of the mode in this market by exact id,
        then the same halt refresh and ledger save as the core cancel
        loop. `keep` (default none): ids `cycle_liveness_keep` proved to be
        the resting cover of a confirmed gap; never set outside that rule."""
        from src import l5_btc5m_winwin_seed as WW
        n = 0
        for coid, row in list(self._ledger["orders"].items()):
            if (row.get("market") == market and row.get("reason") == WW.REASON
                    and row.get("state") in OPEN and coid not in keep
                    and not row.get("cancel_requested")):
                res = self._cancel(coid, now, report["fills"])
                n += 1
                if res.get("refused"):
                    report["refused"].append({
                        "order": {"op": "CANCEL", "id": coid},
                        "reason": res["refused"]})
                else:
                    report["cancelled"].append(res)
        if n:
            self._refresh_halt()
            self._save_or_halt()

    def _inventory_first_fees(self, cfg_fee: Any) -> Tuple[Decimal, Decimal, Decimal]:
        """(per share, per order, per-share rate): the configured maker fee
        and the largest commission the VENUE HAS STATED for one of our own
        maker orders in this ledger -- the figure `booked_order_fee` books
        into cost and the reservation carries -- as an amount an order and
        as a rate a share (rounded up). Sizing reserves the largest."""
        flat, rate = ZERO, ZERO
        for r in self._ledger["orders"].values():
            if r.get("post_only") is not True:
                continue
            f, q = _dec(r.get("venue_fees")), _dec(r.get("filled_qty"))
            if f is None or f <= ZERO or q is None or q <= ZERO:
                continue
            flat = max(flat, f)
            rate = max(rate, (f / q).quantize(D("0.0001"),
                                              rounding="ROUND_CEILING"))
        return max(ZERO, _dec(cfg_fee) or ZERO), flat, rate

    def _profit_lock_state(self, market: str) -> Dict[str, Any]:
        """Durable-ledger state for the profit lock / profit accumulation:
        {"ok": True, qty, cost, fills, pending, cfg} or {"ok": False,
        "reason", "detail"}. Any doubt -> not ok (fail closed). `pending`
        is EVERY outstanding order (resting, cancel in flight, UNCERTAIN),
        reserved BEFORE any admission decision is made."""
        from src import l5_btc5m_profit_lock as PL
        def no(reason: str, why: str) -> Dict[str, Any]:
            return {"ok": False, "reason": reason, "detail": {"why": why}}
        try:
            cfg = PL.config()
            if self._profit_abc(market)["mode"] == "ROTATE":
                cfg = PL.abc_lock_cfg(cfg)          # retain_frac forced to 1.0
            if cfg == PL.INVALID:
                return no(PL.R_PARAMS, "PARAMS_UNREADABLE")
            if not self._ledger_ok or self.halted_reason:
                return no(PL.R_STATE, "LEDGER_HALTED")
            rows = sorted((r for r in self._ledger["orders"].values()
                           if r.get("market") == market),
                          key=lambda r: str(r.get("created_at") or ""))
            if any(r.get("state") == UNCERTAIN for r in rows):
                return no(PL.R_STATE, "ORDER_UNCERTAIN")
            coef = taker_fee_coef_floor() or D("0.11")
            peak = ZERO
            fills, rq = [], {s_: ZERO for s_ in C.SIDES}
            fee_side = {s_: ZERO for s_ in C.SIDES}
            pending = []
            for r in rows:
                side = r.get("side")
                if side not in C.SIDES:
                    return no(PL.R_STATE, "ROW_SIDE_UNREADABLE")
                if "ww_observed_peak" in r:
                    observed = _dec(r["ww_observed_peak"])
                    if observed is None or observed <= 0:
                        return no(PL.R_STATE, "OBSERVED_FLOOR_UNREADABLE")
                    peak = max(peak, observed)
                q, c = _dec(r.get("filled_qty")), _dec(r.get("filled_cost"))
                px = _dec(r.get("price"))
                if q is None or px is None:
                    return no(PL.R_STATE, "ROW_UNREADABLE")
                if q > 0:
                    if c is None:
                        return no(PL.R_STATE, "ROW_COST_UNREADABLE")
                    f = _pending_risk_fee(r, q, coef)
                    fills.append((side, q, c + f))
                    rq[side] += q
                    fee_side[side] += f
                if r.get("state") in OPEN:
                    left = (_dec(r.get("qty")) or ZERO) - q
                    if left > 0:
                        pending.append((side, left, px, PL.order_fee(
                            left, px, r.get("post_only"), cfg)))
            legs = self._ledger["inventory"].get(market) or {}
            qty, cost = {}, {}
            for s_ in C.SIDES:
                lq = _dec((legs.get(s_) or {}).get("qty", "0"))
                lc = _dec((legs.get(s_) or {}).get("cost", "0"))
                if lq is None or lc is None or lq != rq[s_]:
                    return no(PL.R_STATE, "INVENTORY_MISMATCH")
                qty[s_], cost[s_] = lq, lc + fee_side[s_]
            return {"ok": True, "qty": qty, "cost": cost, "fills": fills,
                    "pending": pending, "cfg": cfg,
                    **({"ww_observed_peak": peak} if peak > 0 else {})}
        except Exception as exc:                               # noqa: BLE001
            return no(PL.R_STATE, "ERROR:%s" % type(exc).__name__)

    def _unmatched_cap(self) -> Optional[Decimal]:
        from src import l5_btc5m_winwin_seed as _WWS
        _ov = _WWS.size_limit_override("unmatched_usd")
        if _ov is not None:
            return _ov
        try:
            v = _dec(getattr(self.params, "straddle_max_unmatched_usd", None))
        except Exception:                                      # noqa: BLE001
            return None
        return v if v is not None and v > 0 else None

    def _profit_lock_verdict(self, market: str, order: Mapping[str, Any],
                             now: Optional[dt.datetime]) -> Dict[str, Any]:
        """The profit-lock gate on one PLACE (only with L5_BTC5M_PROFIT_LOCK=ON).

        State from `_profit_lock_state`. Any doubt refuses the add; it never
        touches a cancel and never relaxes a cap (`_place` still runs every
        existing check on whatever passes)."""
        from src import l5_btc5m_profit_lock as PL
        st_ = self._profit_lock_state(market)
        if not st_.get("ok"):
            return {"ok": False, "reason": st_.get("reason"),
                    "detail": st_.get("detail")}
        try:
            cfg = st_["cfg"]
            qty, cost, pending = st_["qty"], st_["cost"], st_["pending"]
            side = order.get("side")
            oq, opx = _dec(order.get("qty")), _dec(order.get("price"))
            fee = (PL.order_fee(oq, opx, order.get("post_only"), cfg)
                   if oq is not None and opx is not None else None)
            _bk = getattr(self, "_step_book", None)
            ok, reason, det = PL.gate(
                qty=qty, cost=cost, fills=st_["fills"], pending=pending,
                candidate=(side, oq, opx, fee), book=_bk, cfg=cfg)
            det = dict(det, n_reserved=len(pending),
                       complement=PL.complement_target(
                           qty=qty, cost=cost, pending=pending,
                           book=dict(_bk) if isinstance(_bk, Mapping) else None,
                           cfg=cfg, max_downside_usd=self._unmatched_cap()))
            return {"ok": ok, "reason": reason, "detail": det,
                    "side": side, "price": None if opx is None else _s(opx),
                    "qty": None if oq is None else _s(oq)}
        except Exception as exc:                               # noqa: BLE001
            return {"ok": False, "reason": PL.R_STATE,
                    "detail": {"why": "ERROR:%s" % type(exc).__name__}}

    def _profit_accum_step(self, market: str, now: Optional[dt.datetime],
                           t_in_window_s: Any, report: Dict[str, Any]) -> None:
        """PROFIT-FUNDED ACCUMULATION (only with L5_BTC5M_PROFIT_ACCUM=ON).

        At most ONE resting PROFIT_ACCUM order. State is the profit-lock
        state (fail closed on any doubt: no add; a cancel of our own
        accumulation order still runs). The proposal is vetoed by the
        profit lock inside `propose`, again here on the current state, and
        is then sent through `_place`, so every existing cap, the post-only
        guard and the arming chain still apply. The class (FLOOR_RAISING /
        UPSIDE_SPEND) is logged on every decision."""
        from src import l5_btc5m_profit_accum as PA
        from src import l5_btc5m_profit_lock as PL
        tr: Dict[str, Any] = {}
        report["profit_accum"] = tr
        mine = [(c, r) for c, r in sorted(self._ledger["orders"].items())
                if r.get("market") == market and r.get("reason") == PA.REASON
                and r.get("state") in OPEN]
        st_ = self._profit_lock_state(market)
        prop = None
        if not st_.get("ok"):
            tr["why"] = "STATE:%s" % (st_.get("detail") or {}).get("why")
        else:
            _bk = getattr(self, "_step_book", None)
            #: our OWN resting accumulation order is the one being kept or
            #: replaced, so the proposal is computed without it; a new one is
            #: only ever placed once it is terminal (never two at once).
            _own = [(r.get("side"), (_dec(r.get("qty")) or ZERO)
                     - (_dec(r.get("filled_qty")) or ZERO), _dec(r.get("price")))
                    for _c, r in mine]
            _pend = []
            for p_ in st_["pending"]:
                if p_[:3] in _own:
                    _own.remove(p_[:3])
                    continue
                _pend.append(p_)
            _rot = self._profit_abc(market)["mode"] == "ROTATE"
            _pacfg = PA.config()
            if _rot and isinstance(_pacfg, dict):
                _pacfg = dict(_pacfg, upside_spend=ZERO)
            prop, ptr = PA.propose(
                qty=st_["qty"], cost=st_["cost"], fills=st_["fills"],
                pending=_pend,
                book=dict(_bk) if isinstance(_bk, Mapping) else None,
                t_in_window_s=t_in_window_s, lock_cfg=st_["cfg"],
                cfg=_pacfg, cap_usd=self._unmatched_cap())
            tr.update(ptr)
            #: LOGGING ONLY: the proposal as computed, before the ROTATE
            #: check below may forbid it. Strings, no ids; never raises.
            if prop is not None:
                try:
                    tr["proposed"] = {k: _s(prop[k]) if isinstance(
                        prop.get(k), Decimal) else prop.get(k) for k in (
                        "side", "price", "qty", "kind", "class",
                        "floor_before", "floor_after")}
                except Exception:                              # noqa: BLE001
                    tr["proposed"] = {"error": "UNSERIALISABLE"}
            if _rot and prop is not None:
                #: UPSIDE_SPEND is impossible under ROTATE: independent of the
                #: proposal's own label, the order must strictly raise the
                #: reserved floor (every other outstanding order at its worst).
                _fee = PL.order_fee(prop["qty"], prop["price"], True, st_["cfg"])
                _p = PL.outcome_payoffs(st_["qty"], st_["cost"], _pend)
                _c = PL.contrib(prop["side"], prop["qty"], prop["price"], _fee)
                _f0 = min(_p.values())
                _f1 = min(_p[o] + _c[o] for o in PL.SIDES)
                if prop.get("class") != PA.FLOOR_RAISING or not _f1 > _f0:
                    tr["why"] = "UPSIDE_SPEND_FORBIDDEN"
                    tr["forbidden"] = {"class": prop.get("class"),
                                       "floor_before": _s(_f0),
                                       "floor_after": _s(_f1)}
                    prop = None
        for coid, r in mine:
            if (prop is not None and r.get("side") == prop["side"]
                    and _dec(r.get("price")) == prop["price"]):
                tr["kept"] = coid
                return
            if r.get("cancel_requested"):
                continue
            res = self._cancel(coid, now, report["fills"])
            if res.get("refused"):
                report["refused"].append({"order": {"op": "CANCEL", "id": coid},
                                          "reason": res["refused"]})
            else:
                report["cancelled"].append(res)
            tr["cancelled"] = coid
        if prop is None or mine:
            #: a replaced order is re-proposed next step, on the new reservation
            return
        op = {"op": "PLACE", "side": prop["side"], "price": prop["price"],
              "qty": prop["qty"], "post_only": True, "intent": "BUY",
              "reason": PA.REASON, "slot": 7}
        _pl = self._profit_lock_verdict(market, op, now)
        report.setdefault("profit_lock", []).append(_pl)
        if not _pl.get("ok"):
            report["refused"].append({"order": dict(op),
                                      "reason": _pl.get("reason")})
            return
        tr["placed_kind"] = prop["kind"]
        tr["placed_class"] = prop["class"]
        n = len(report["placed"])
        self._place(market, op, now, report)
        tr["placed"] = len(report["placed"]) > n

    # ------------------------------------------------- taker opening pair

    def _taker_open_granted(self, now: Optional[dt.datetime]) -> bool:
        """The standing envelope is in force AND grants taker_allowed."""
        try:
            env = PMODE.envelope(now=now)
            return bool(env.get("ok") and (env.get("scope") or {}).get(
                "taker_allowed") is True)
        except Exception:                                      # noqa: BLE001
            return False

    def _taker_open_probe_ok(self) -> bool:
        p = getattr(self, "_step_probe", None)
        return isinstance(p, Mapping) and p.get("ok") is True

    def _taker_open_place_fault(self, market: str, order: Mapping[str, Any],
                                now: Optional[dt.datetime]) -> Optional[str]:
        """Why a TAKER_OPEN_PAIR crossing may not be sent, or None.

        GATE (in `_place`, before `_order_fault`): the switch is exactly YES,
        the params are valid, the envelope grants taker_allowed, the probe
        verdict of THIS step is ok, and the order is -- exactly, single use
        -- a leg the executor's own planner priced this step within its
        per-leg price ceiling. A caller cannot supply a leg."""
        TO = _TO()
        cfg = TO.config()
        if cfg is None:
            return "TAKER_OPEN_DISABLED"
        if cfg == TO.INVALID:
            return "TAKER_OPEN_PARAMS_INVALID"
        if not self._taker_open_granted(now):
            return "TAKER_OPEN_NO_ENVELOPE_GRANT"
        if not self._taker_open_probe_ok():
            return "TAKER_OPEN_PROBE_NOT_OK"
        ctx = getattr(self, "_taker_open_ctx", None)
        if not isinstance(ctx, dict) or ctx.get("market") != market:
            return "TAKER_OPEN_NOT_PLANNED"
        key = (order.get("side"), _dec(order.get("price")),
               _dec(order.get("qty")))
        if key not in ctx["legs"]:
            return "TAKER_OPEN_NOT_PLANNED"
        mx = ctx["max_px"].get(order.get("side"))
        if mx is None or key[1] is None or key[1] > mx:
            return "TAKER_OPEN_ABOVE_CAP"
        ctx["legs"].remove(key)
        return None

    @staticmethod
    def _taker_open_formula_fee(r: Mapping[str, Any],
                                coef: Any = None) -> Optional[str]:
        """The documented fee of a filled crossing row: coef * C * p * (1-p)
        at its average fill price, rounded UP to the cent (coef: the cost
        check's coefficient, 0.11 unless an owner-approved fee_coef_floor
        says otherwise; compared with the venue's charge by the TAKER_OPEN
        line and the campaign stop)."""
        q = _dec(r.get("filled_qty")) or ZERO
        if q <= 0:
            return None
        c = _dec(coef) if coef is not None else _TO().COEF_FLOOR
        p = D(r["filled_cost"]) / q
        return _s((c * q * p * (D("1") - p)).quantize(
            CENT, rounding="ROUND_CEILING"))

    #: the taker opening's own campaign stop: leg-2 failures among the first
    #: openings (owner study 2026-12-14)
    TAKER_OPEN_STOP_FIRST_N, TAKER_OPEN_STOP_ASYM_K = 16, 8

    def taker_open_campaign_stop(self, cfg: Mapping[str, Any]
                                 ) -> Optional[Dict[str, Any]]:
        """Why the taker opening must not open again on this ledger, or None.

        Derived from the durable ledger (so it survives a restart and needs
        no second record): (a) a taker opening whose ACTUAL average fills
        priced the pair above pair_cap; (b) a window whose opening cost more
        than max_open_loss_usd on its matched shares, all its taker fees
        charged; (c) a venue-charged fee above the documented formula; (d)
        an asymmetric (leg-2) outcome in >= 8 of the first 16 pair openings.
        Only ever refuses the taker opening; the maker path is unaffected."""
        TO = _TO()
        att: Dict[Any, List[Any]] = {}
        for r in self._ledger["orders"].values():
            if r.get("reason") != TO.REASON:
                continue
            meta = r.get("taker_open") or {}
            att.setdefault((r.get("market"), meta.get("attempt"),
                            meta.get("kind")), []).append(r)
            vf, ff = _dec(r.get("venue_fees")), _dec(
                self._taker_open_formula_fee(r, cfg.get("fee_coef_floor")))
            if vf is not None and ff is not None and vf > ff:
                return {"why": "FEE_ABOVE_FORMULA", "market": r.get("market"),
                        "venue_fee": _s(vf), "formula_fee": _s(ff)}
        by_m: Dict[Any, Dict[str, Any]] = {}
        for (m, _n, _k), rs in att.items():
            d_ = by_m.setdefault(m, {s_: [ZERO, ZERO] for s_ in C.SIDES})
            for r in rs:
                if r.get("side") in d_:
                    d_[r["side"]][0] += _dec(r.get("filled_qty")) or ZERO
                    d_[r["side"]][1] += _dec(r.get("filled_cost")) or ZERO
        for m, d_ in by_m.items():
            up, dn = d_[C.UP], d_[C.DOWN]
            if up[0] > 0 and dn[0] > 0:
                if up[1] / up[0] + dn[1] / dn[0] > cfg["pair_cap"]:
                    return {"why": "FILL_ABOVE_CAP", "market": m}
                matched = min(up[0], dn[0])
                fees = self.fees_paid(m)
                lost = (matched * (up[1] / up[0] + dn[1] / dn[0])
                        + fees[C.UP] + fees[C.DOWN] - matched)
                if lost > cfg["max_open_loss_usd"]:
                    return {"why": "OPENING_LOSS_ABOVE_MAX", "market": m,
                            "loss_usd": _s(lost)}
        pairs = sorted(((min(str(r.get("created_at") or "") for r in rs), rs)
                        for (m, _n, k), rs in att.items() if k == "PAIR"),
                       key=lambda x: x[0])
        first = pairs[:self.TAKER_OPEN_STOP_FIRST_N]
        asym = 0
        for _t, rs in first:
            full = [(_dec(r.get("filled_qty")) or ZERO) >= (_dec(r.get("qty"))
                                                            or ZERO)
                    for r in rs if r.get("venue_order_id")]
            if any(full) and not all(full):
                asym += 1
        if asym >= self.TAKER_OPEN_STOP_ASYM_K:
            return {"why": "LEG2_FAILURES", "asym": asym, "of": len(first)}
        return None

    def _first_check_close(self, market: str, why: str, t: Any) -> bool:
        """FIRST CHECK, IMMEDIATE ONLY (stricter only). The crossing order is
        the answer to the book seen when the one-sided fill is first acted
        on. The book-integrity rules added for the position cycle (this
        market's complete book too old, a reconnect backlog, no connection,
        no fee coefficient) refused that first evaluation WITHOUT spending
        the attempt, so the crossing was re-evaluated every step to the
        120 s deadline and could be sent minutes later, priced on a later
        book. Now such a refusal closes the window's crossing durably: it
        is never sent, and the missing side is left to the maker cover.
        The limit of one crossing per window and every price, loss and fee
        bound are unchanged; this only removes sends. Refusals that already
        existed (socket-stale book, cost) are exactly as they were."""
        if not first_check_active():
            return False
        try:
            rows = self._taker_open_rows(market)
            if first_check_closed(rows):
                return True
            for _c, r in rows:
                if ((_dec(r.get("filled_qty")) or ZERO) > ZERO
                        and r.get("reason") != TAKER_OPEN_COMPLETE_REASON):
                    r[FIRST_CHECK_CLOSED_KEY] = {
                        "why": str(why), "t_s": None if _dec(t) is None else _s(_dec(t))}
                    self._save_or_halt()
                    return True
        except Exception:                                      # noqa: BLE001
            pass
        return False

    def _taker_open_rows(self, market: str) -> List[Any]:
        if _fast_history_on():
            return sorted((c_, r) for c_, r in self._ledger["orders"].items()
                          if r.get("market") == market)
        return [(c_, r) for c_, r in sorted(self._ledger["orders"].items())
                if r.get("market") == market]

    def _taker_open_residual(self, market: str,
                             own_expired_ok: bool = False) -> Optional[str]:
        """Unrelated residual exposure: an open order of ours in another
        market, or an unsettled other market holding unmatched shares.

        `own_expired_ok` (the SEED opening recovery only): a market of this
        lane's own ledger whose 5-minute window ENDED before `market`'s
        began and that only awaits venue settlement is not "unrelated
        active exposure" -- nothing can be traded there any more. It keeps
        counting in every dollar limit (its reservation is released only
        at settlement; campaign/daily loss book it at settlement). An open
        order elsewhere, a market that has not expired, and a slug whose
        window cannot be read still refuse."""
        for r in self._ledger["orders"].values():
            if r.get("market") != market and r.get("state") in OPEN:
                return "OPEN_ORDER_ELSEWHERE"
        cur = HX.slug_window_start(market) if own_expired_ok else None
        for m in self.pending_settlement():
            if str(m) == str(market):
                continue
            inv = self.inventory(m)
            if abs(inv[C.UP]["qty"] - inv[C.DOWN]["qty"]) >= MIN_QTY:
                if cur is not None:
                    st = HX.slug_window_start(m)
                    if (st is not None and st + dt.timedelta(
                            seconds=300) <= cur):
                        continue
                return "UNMATCHED_ELSEWHERE"
        return None

    def taker_open_window_stats(self, market: str) -> Dict[str, Any]:
        """Per-window execution counters for the live test (reporting
        only): opening fills, maker rests/fills, extra pairs, unmatched."""
        TO = _TO()
        rows = [r for _c, r in self._taker_open_rows(market)]
        def filled(rs: List[Any], side: str) -> Decimal:
            return sum(((_dec(r.get("filled_qty")) or ZERO) for r in rs
                        if r.get("side") == side), ZERO)
        op = [r for r in rows if r.get("reason") == TO.REASON]
        mk = [r for r in rows if r.get("post_only") is True]
        tc = [r for r in rows if r.get("reason") == "STRADDLE_COMPLETION"
              and r.get("post_only") is False]
        inv = self._ledger["inventory"].get(market) or {}
        q = {s_: _dec((inv.get(s_) or {}).get("qty", "0")) or ZERO
             for s_ in C.SIDES}
        o_up, o_dn = filled(op, C.UP), filled(op, C.DOWN)
        return {
            "opening_sent": len([r for r in op if r.get("venue_order_id")]),
            "opening_filled": {C.UP: _s(o_up), C.DOWN: _s(o_dn)},
            "maker_rests": len([r for r in mk if r.get("venue_order_id")]),
            "maker_fills": len([r for r in mk
                                if (_dec(r.get("filled_qty")) or ZERO) > 0]),
            "maker_filled": {s_: _s(filled(mk, s_)) for s_ in C.SIDES},
            "taker_completions": len([r for r in tc
                                      if r.get("venue_order_id")]),
            "taker_completion_filled": {s_: _s(filled(tc, s_))
                                        for s_ in C.SIDES},
            "matched_pairs": _s(min(q[C.UP], q[C.DOWN])),
            "additional_pairs": _s(max(ZERO, min(q[C.UP], q[C.DOWN])
                                       - min(o_up, o_dn))),
            "unmatched_qty": _s(abs(q[C.UP] - q[C.DOWN])),
            "fees_charged": {k: _s(v) for k, v in
                             self.fees_paid(market).items()}}

    def _taker_open_settle(self, coids: List[str], now: Optional[dt.datetime],
                           report: Dict[str, Any]) -> Dict[str, Any]:
        """Read each sent leg by exact id; any UNFILLED REMAINDER is
        cancelled by exact id at once (a non-post-only order must not rest
        at a crossing price), and the cancel is proved by its re-read. An
        UNCERTAIN leg is not touched: it keeps its reservation and halts
        the executor until a clean read, as every uncertain order does."""
        out: Dict[str, Any] = {}
        _bk = getattr(self, "_step_book", None)
        _mkt_coef = (str(_bk.get("fee_coefficient"))
                     if isinstance(_bk, Mapping)
                     and _bk.get("fee_coefficient") is not None else None)
        for c_ in coids:
            r = self._ledger["orders"].get(c_)
            if r is None:
                continue
            d_: Dict[str, Any] = {"side": r.get("side")}
            out[c_] = d_
            if r.get("state") == UNCERTAIN or not r.get("venue_order_id"):
                d_["state"] = r.get("state")
                continue
            if r.get("state") not in TERMINAL:
                res = self._read(c_, report["fills"])
                d_["read_terminal"] = res.get("terminal")
                if res.get("ok") and not res.get("terminal"):
                    cres = self._cancel(c_, now, report["fills"])
                    if cres.get("refused"):
                        report["refused"].append(
                            {"order": {"op": "CANCEL", "id": c_},
                             "reason": cres["refused"]})
                    else:
                        report["cancelled"].append(cres)
                    d_["remainder_cancel"] = (
                        "REFUSED:%s" % cres["refused"] if cres.get("refused")
                        else "CONFIRMED_TERMINAL" if cres.get("terminal")
                        else "PENDING")
            r = self._ledger["orders"][c_]
            d_.update(state=r.get("state"), venue_order_id=r.get(
                "venue_order_id"), venue_state=r.get("venue_state"),
                filled_qty=r.get("filled_qty"),
                avg_px=(None if not (_dec(r.get("filled_qty")) or ZERO)
                        else _s(D(r["filled_cost"]) / D(r["filled_qty"]))),
                fee=r.get("venue_fees"),
                fee_formula=self._taker_open_formula_fee(
                    r, getattr(self, "_fee_check_coef", None)),
                fee_coef_check=_s(getattr(self, "_fee_check_coef", None)
                                  or _TO().COEF_FLOOR),
                #: the market object's own feeCoefficient (when the step
                #: book carries it) and the formula fee at it; the venue's
                #: gross fee and any rebate field it returns, separately
                fee_coef_market=_mkt_coef,
                fee_formula_market=(self._taker_open_formula_fee(r, _mkt_coef)
                                    if _mkt_coef is not None else None),
                venue_fee_fields=r.get("venue_fee_fields"),
                fill_price_source=r.get("fill_price_source"))
        self._refresh_halt()
        self._save_or_halt()
        return out

    def _taker_open_step(self, market: str, now: Optional[dt.datetime],
                         t_in_window_s: Any, report: Dict[str, Any],
                         loss_room_usd: Any = None,
                         last_resort_from: Any = None) -> Dict[str, Any]:
        """THE TAKER OPENING PAIR (L5_BTC5M_TAKER_OPEN=YES only).

        Returns its trace (report["taker_open"]); `hold_maker` True keeps the
        Win-Win maker step out of THIS step (an opening is still possible
        and the window must stay flat for it, or a remainder cancel is not
        yet confirmed). Every refusal of a STATIC gate (params, envelope
        grant, probe, mode) never holds: the lane runs its maker path.
        """
        from src import l5_btc5m_winwin_seed as WW
        TO = _TO()
        cfg = TO.config()
        tr: Dict[str, Any] = {"mode": TO.mode_label(cfg), "hold_maker": False}
        report["taker_open"] = tr

        def out(outcome: str, hold: bool = False, **kw: Any) -> Dict[str, Any]:
            tr.update(kw, outcome=outcome, hold_maker=hold)
            try:
                tr["window"] = self.taker_open_window_stats(market)
            except Exception as exc:                           # noqa: BLE001
                tr["window"] = {"error": type(exc).__name__}
            return tr

        # ---- static gates: never hold (fail closed = the maker path)
        if cfg == TO.INVALID:
            return out("REFUSED:PARAMS_INVALID")
        if not self._winwin_two_sided_on():
            return out("REFUSED:WINWIN_TWO_SIDED_OFF")
        if not self._taker_open_granted(now):
            return out("REFUSED:ENVELOPE_NO_TAKER_GRANT")
        if not self._taker_open_probe_ok():
            return out("REFUSED:PROBE_NOT_OK")
        _stop = self.taker_open_campaign_stop(cfg)
        if _stop is not None:
            #: the taker opening's OWN campaign stop (latched by the ledger);
            #: every existing stop is unchanged and still binds every order
            tr["campaign_stop"] = _stop
            return self._taker_open_h2(market, now, report, cfg, tr, out,
                                       "REFUSED:CAMPAIGN_STOP:%s"
                                       % _stop["why"])
        rows = self._taker_open_rows(market)
        mine = [(c_, r) for c_, r in rows if r.get("reason") == TO.REASON]
        # ---- an earlier leg not yet terminal: finish it first (exact id)
        pend = [c_ for c_, r in mine if r.get("state") in OPEN]
        if pend:
            tr["remainder"] = self._taker_open_settle(pend, now, report)
            if any(self._ledger["orders"][c_].get("state") in OPEN
                   for c_ in pend):
                return out("PENDING_REMAINDER", hold=True)
        if any(r.get("state") == UNCERTAIN for _c, r in rows):
            return out("REFUSED:ORDER_UNCERTAIN", hold=True)
        others = [r for _c, r in rows if r.get("reason") != TO.REASON]
        if last_resort_from is not None:
            #: M's LAST RESORT: the withdrawn maker opening legs (terminal,
            #: nothing filled) are not a hand-over; anything filled or open is
            others = [r for r in others if r.get("state") in OPEN
                      or (_dec(r.get("filled_qty")) or ZERO) > 0]
            tr["last_resort"] = True
        attempts = max([int((r.get("taker_open") or {}).get("attempt") or 0)
                        for _c, r in mine] or [0])
        inv = self._ledger["inventory"].get(market) or {}
        q = {s_: _dec((inv.get(s_) or {}).get("qty", "0")) or ZERO
             for s_ in C.SIDES}
        cst = {s_: _dec((inv.get(s_) or {}).get("cost", "0")) or ZERO
               for s_ in C.SIDES}
        flat = q[C.UP] == 0 and q[C.DOWN] == 0
        handed = bool(others)
        if not mine and (not flat or handed):
            return self._taker_open_h2(market, now, report, cfg, tr, out,
                                       "REFUSED:NOT_FLAT")
        if handed or (not flat and abs(q[C.UP] - q[C.DOWN]) < MIN_QTY):
            return self._taker_open_h2(market, now, report, cfg, tr, out,
                                       "DONE" if not handed else
                                       "HANDED_OVER")
        t = _dec(t_in_window_s)
        if t is None or t < 0:
            return out("REFUSED:WINDOW_TIME_UNREADABLE")
        if t - (_dec(last_resort_from) or ZERO) > D(cfg["deadline_s"]):
            return self._taker_open_h2(market, now, report, cfg, tr, out,
                                       "REFUSED:PAST_DEADLINE" if not mine
                                       else "HANDED_OVER:PAST_DEADLINE")
        if attempts >= 1 + cfg["retries"]:
            return self._taker_open_h2(market, now, report, cfg, tr, out,
                                       "HANDED_OVER:RETRIES_EXHAUSTED")
        try:
            res_why = self._taker_open_residual(market)
        except Exception as exc:                               # noqa: BLE001
            res_why = "UNREADABLE:%s" % type(exc).__name__
        if res_why:
            return out("REFUSED:UNRELATED_RESIDUAL:%s" % res_why)
        # ---- dynamic gates: inside the deadline a flat window is held
        hold = flat
        bk = getattr(self, "_step_book", None)
        bk = dict(bk) if isinstance(bk, Mapping) else None
        try:
            age = float((bk or {}).get("age_s"))
        except (TypeError, ValueError):
            age = None
        tr["book_age_s"] = age
        if age is None or age < 0 or age > TAKER_BOOK_MAX_AGE_S:
            return out("REFUSED:BOOK_STALE", hold=hold)
        _b, _a = _dec(bk.get("bid")), _dec(bk.get("ask"))
        if (_b is None or _a is None or not ZERO < _b < _a < D("1")
                or _dec(bk.get("ask_shares")) is None
                or _dec(bk.get("bid_shares")) is None):
            return out("REFUSED:BOOK_UNREADABLE_ONE_SIDE", hold=hold)
        lims = self._winwin_limits()
        bl = WW.bound_limits(lims)
        room = min(bl["window_loss_usd"], bl["unmatched_usd"])
        lr = _dec(loss_room_usd)
        if lr is not None:
            room = min(room, lr)
        coef = TO.fee_coef(bk, taker_fee_coef_floor(), cfg.get("fee_coef_floor"))
        self._fee_check_coef = coef
        tr["fee_coef"] = str(coef)
        tr["fee_coef_market"] = (None if bk.get("fee_coefficient") is None
                                 else str(bk.get("fee_coefficient")))

        def risk_ok(legs: List[Any]) -> Tuple[bool, Any]:
            st2 = self._profit_lock_state(market)
            if not st2.get("ok"):
                return False, "STATE:%s" % (st2.get("detail") or {}).get("why")
            if len(self.live_orders()) + len(legs) > self.max_live_orders:
                return False, "SLOT_BOUND"
            rk = WW.subset_risk(st2["qty"], st2["cost"],
                                list(st2["pending"]) + list(legs), lims)
            if not rk["ok"]:
                return False, {"breach": rk["breach"], "worst": rk["worst"]}
            ex_: Dict[str, Any] = {}
            cap_, why_ = self._reservation_cap(market, now, ex_)
            if why_ is not None:
                return False, "SHARED_RESERVATION:%s" % why_[0]
            if self.size_scaled():
                f_ = self._scaled_loss_fault(
                    market, [(l_[0], l_[1], l_[2]) for l_ in legs], now, ex_)
                if f_ is not None:
                    return False, f_[0]
            agg = RESV.aggregate()
            if not agg.get("ok"):
                return False, "SHARED_RESERVATION_UNREADABLE"
            add = sum((l_[1] * l_[2] for l_ in legs), ZERO)
            if agg["usd"] + add > self._recovery_gross_cap(cap_, now):
                return False, "SHARED_RESERVATION_ROOM"
            return True, None

        slip = taker_slippage_ticks()
        if flat:
            plan = TO.plan_pair(book=bk, cfg=cfg, room_usd=room, coef=coef,
                                slip_ticks=slip, haircut=TAKER_DEPTH_HAIRCUT,
                                min_qty=MIN_QTY, risk_ok=risk_ok)
            kind = "PAIR"
        else:
            h = C.UP if q[C.UP] > q[C.DOWN] else C.DOWN
            lt = C.DOWN if h == C.UP else C.UP
            gap = (q[h] - q[lt]).quantize(CENT, rounding=ROUND_DOWN)
            st0 = self._profit_lock_state(market)
            if not st0.get("ok"):
                return self._taker_open_h2(market, now, report, cfg, tr, out,
                                           "HANDED_OVER:STATE")
            if self.size_scaled() and TO.partial_recovery_on():
                #: PARTIAL RECOVERY (size-scaled stage only; see
                #: `TO.plan_light_partial`)
                _sp = self._recovery_spent(
                    market, lt, cst[h] / q[h], coef, False, (TO.REASON,))
                plan = ({"ok": False, "why": "RECOVERY_SPENT_UNREADABLE"}
                        if _sp["spent_usd"] is None else
                        TO.plan_light_partial(
                            book=bk, cfg=cfg, light=lt, gap=gap,
                            heavy_avg=cst[h] / q[h], room_usd=room,
                            coef=coef, slip_ticks=slip,
                            haircut=TAKER_DEPTH_HAIRCUT, min_qty=MIN_QTY,
                            risk_ok=risk_ok, spent_usd=_sp["spent_usd"],
                            working_light_qty=_sp["working_light_qty"]))
            else:
                plan = TO.plan_light(
                    book=bk, cfg=cfg, light=lt, gap=gap,
                    heavy_avg=cst[h] / q[h],
                    held_cost_usd=st0["cost"][C.UP] + st0["cost"][C.DOWN],
                    matched_after=q[h], room_usd=room, coef=coef,
                    slip_ticks=slip, haircut=TAKER_DEPTH_HAIRCUT,
                    risk_ok=risk_ok)
            kind = "LIGHT"
        tr["plan"] = {k: v for k, v in plan.items() if k != "legs"}
        if not plan.get("ok"):
            if flat:
                return out("REFUSED:%s" % plan.get("why"), hold=hold)
            return self._taker_open_h2(market, now, report, cfg, tr, out,
                                       "HANDED_OVER:%s" % plan.get("why"))
        return self._taker_open_send(market, now, report, cfg, tr, out,
                                     plan, kind, attempts + 1, flat)

    def _taker_open_send(self, market: str, now: Optional[dt.datetime],
                         report: Dict[str, Any], cfg: Mapping[str, Any],
                         tr: Dict[str, Any], out: Any, plan: Mapping[str, Any],
                         kind: str, attempt: int, flat: bool) -> Dict[str, Any]:
        """Claim, reserve and write EVERY leg without a POST (the v3
        pre-validated deferral); POST only when all legs are admitted, the
        legs concurrently; then settle (read, cancel remainder)."""
        TO = _TO()
        legs = plan["legs"]
        tr["attempt"] = {"n": attempt, "kind": kind,
                         "book": {k: str(v) for k, v in (
                             getattr(self, "_step_book", None) or {}).items()
                             if k in ("bid", "ask", "bid_shares",
                                      "ask_shares", "age_s")}}
        max_px: Dict[str, Decimal] = {}
        if kind == "PAIR":
            for s_, _q, lim, _f in legs:
                o_ = sum((l_[2] for l_ in legs if l_[0] != s_), ZERO)
                max_px[s_] = cfg["pair_cap"] - o_
        else:
            max_px[legs[0][0]] = _dec(plan.get("cap_px")) or ZERO
        self._taker_open_ctx = {"market": market, "max_px": max_px,
                                "legs": [(s_, lim, q_) for s_, q_, lim, _f
                                         in legs]}
        keys0 = set(self._ledger["orders"])
        defer: List[Any] = []
        nref = len(report["refused"])
        try:
            for s_, q_, lim, _f in legs:
                op = {"op": "PLACE", "side": s_, "price": lim, "qty": q_,
                      "post_only": False, "intent": "BUY",
                      "reason": TO.REASON, "slot": 6 if s_ == C.UP else 7}
                k = len(defer)
                self._place(market, op, now, report, defer=defer)
                if len(defer) == k:
                    break
        finally:
            self._taker_open_ctx = None
        new = sorted(c_ for c_ in set(self._ledger["orders"]) - keys0
                     if self._ledger["orders"][c_].get("market") == market)
        if len(defer) < len(legs):
            for _snd, fin in defer:
                getattr(fin, "presend_abort")(
                    {"why": "TAKER_OPEN_SIBLING_NOT_ADMITTED"},
                    "%s:UNSENT" % TO.REASON)
            why = (report["refused"][nref].get("reason")
                   if len(report["refused"]) > nref else
                   (report["would_submit"][-1].get("blocked_by")
                    if report.get("would_submit") else None))
            return out("REFUSED:LEG_NOT_ADMITTED:%s" % why, hold=flat)
        for c_ in new:
            self._ledger["orders"][c_]["taker_open"] = {
                "attempt": attempt, "kind": kind, "legs": list(new)}
        self._save_or_halt()
        _pq = getattr(self, "presend_quote", None)
        if presend_refresh_on() and callable(_pq):
            #: ONE fresh read before any POST: every leg's offer must still
            #: be at or under its limit, or NO leg is sent
            try:
                fq = _pq()
            except Exception as exc:                           # noqa: BLE001
                fq = {"ok": False, "reason": type(exc).__name__}
            bad = None
            if not (isinstance(fq, Mapping) and fq.get("ok")):
                bad = "PRESEND_UNREADABLE"
            else:
                for s_, _q, lim, _f in legs:
                    o_ = TO.offers(s_, {"bid": fq.get("bid"),
                                        "ask": fq.get("ask"),
                                        "ask_shares": "1", "bid_shares": "1"})
                    if o_ is None or o_[0][0] > lim:
                        bad = "PRESEND_OFFER_ABOVE_LIMIT"
            if bad:
                for _snd, fin in defer:
                    getattr(fin, "presend_abort")({"why": bad},
                                                  "%s:%s" % (TO.REASON, bad))
                return out("REFUSED:%s" % bad, hold=flat)
        t_send = dt.datetime.now(dt.timezone.utc).timestamp()
        res = (simul_send([snd for snd, _f in defer]) if len(defer) > 1
               else [defer[0][0]()])
        t_ack = dt.datetime.now(dt.timezone.utc).timestamp()
        acks = []
        for (_snd, fin), (a_, e_) in zip(defer, res):
            fin(a_, e_)
            acks.append({"ack": None if e_ is not None else (
                "ACCEPTED" if isinstance(a_, Mapping) and _first(
                    a_, ("order_id", "id", "orderId")) else "NO_ID"),
                "exc": None if e_ is None else type(e_).__name__})
        legs_out = self._taker_open_settle(new, now, report)
        t_read = dt.datetime.now(dt.timezone.utc).timestamp()
        want = {s_: q_ for s_, q_, _l, _f in legs}
        got = {}
        for c_ in new:
            r = self._ledger["orders"][c_]
            got[r["side"]] = got.get(r["side"], ZERO) + (
                _dec(r.get("filled_qty")) or ZERO)
        full = all(got.get(s_, ZERO) >= want[s_] for s_ in want)
        anyf = any(v > 0 for v in got.values())
        if kind == "PAIR":
            _eq = abs(got.get(C.UP, ZERO) - got.get(C.DOWN, ZERO)) < MIN_QTY
            oc = TO.BOTH if full else (
                "BOTH_PARTIAL" if anyf and _eq else
                TO.ASYM if anyf else TO.NONE)
        else:
            oc = "LIGHT_FILLED" if full else (
                "LIGHT_PARTIAL" if anyf else "LIGHT_NONE")
        inv = self.inventory(market)
        balanced = abs(inv[C.UP]["qty"] - inv[C.DOWN]["qty"]) < MIN_QTY
        tr["attempt"].update(
            intended={"limits": {s_: str(l_) for s_, _q, l_, _f in legs},
                      "qty": {s_: str(q_) for s_, q_, _l, _f in legs},
                      "pair_cap": str(cfg["pair_cap"]),
                      "max_open_loss_usd": str(cfg["max_open_loss_usd"])},
            t_send_unix=round(t_send, 3), send_to_ack_s=round(t_ack - t_send, 3),
            acks=acks, legs=legs_out,
            time_to_both_filled_s=(round(t_read - t_send, 3)
                                   if (oc == TO.BOTH or (kind == "LIGHT"
                                                         and balanced))
                                   else None))
        #: BOTH / a balancing top-up: the maker layer runs in THIS step;
        #: otherwise (ASYM / NONE) the next step re-evaluates (light-side
        #: retry, a fresh pair, or the maker handover)
        hold = not balanced or any(
            self._ledger["orders"][c_].get("state") in OPEN for c_ in new)
        return out(oc, hold=hold)

    def _taker_open_h2(self, market: str, now: Optional[dt.datetime],
                       report: Dict[str, Any], cfg: Mapping[str, Any],
                       tr: Dict[str, Any], out: Any,
                       outcome: str) -> Dict[str, Any]:
        """H2 (params h2_completion=true only): once the opening is no
        longer the taker opening's to manage, an imbalance may be completed
        by the EXISTING taker completion -- reason STRADDLE_COMPLETION,
        re-verified in `_place` by `completion_taker_fault` (locked margin
        after the real taker fee, haircut depth, book age, notional cap) --
        and only while ALL THREE of its owner switches grant it
        (`completion_taker_granted`). Never holds the maker path."""
        if not (isinstance(cfg, Mapping) and cfg.get("h2_completion")):
            return out(outcome)
        if not completion_taker_granted(getattr(self, "_step_probe", None),
                                        now):
            tr["h2"] = {"why": "COMPLETION_SWITCHES_NOT_GRANTED"}
            return out(outcome)
        rows = self._taker_open_rows(market)
        if any(r.get("state") == UNCERTAIN for _c, r in rows) or any(
                r.get("reason") in TAKER_COMPLETION_REASONS
                and r.get("state") in OPEN for _c, r in rows):
            tr["h2"] = {"why": "COMPLETION_WORKING_OR_UNCERTAIN"}
            return out(outcome)
        inv = self.inventory(market)
        h = C.UP if inv[C.UP]["qty"] > inv[C.DOWN]["qty"] else C.DOWN
        lt = C.DOWN if h == C.UP else C.UP
        working = sum(((_dec(r.get("qty")) or ZERO)
                       - (_dec(r.get("filled_qty")) or ZERO)
                       for _c, r in rows if r.get("side") == lt
                       and r.get("state") in OPEN), ZERO)
        gap = (inv[h]["qty"] - inv[lt]["qty"] - working).quantize(
            CENT, rounding=ROUND_DOWN)
        if gap < MIN_QTY:
            tr["h2"] = {"why": "NO_UNWORKED_IMBALANCE"}
            return out(outcome)
        bk = completion_book(lt, getattr(self, "_step_book", None))
        ask = None if bk is None else _dec(bk.get("ask"))
        if ask is None or not (ZERO < ask < D("1")):
            tr["h2"] = {"why": "BOOK_UNREADABLE"}
            return out(outcome)
        #: sized to the completion notional cap at the worst price the
        #: gate charges (ask + slippage), so a cap smaller than the gap
        #: completes part of it rather than none
        _worst = ask + CENT * taker_slippage_ticks()
        _cap = taker_completion_max_usd()
        if _cap > ZERO and _worst > ZERO:
            gap = min(gap, (_cap / _worst).quantize(CENT, rounding=ROUND_DOWN))
        if gap < MIN_QTY:
            tr["h2"] = {"why": "COMPLETION_NOTIONAL_CAP_BELOW_MIN"}
            return out(outcome)
        op = {"op": "PLACE", "side": lt, "price": ask, "qty": gap,
              "post_only": False, "intent": "BUY",
              "reason": "STRADDLE_COMPLETION", "slot": 5}
        keys0 = set(self._ledger["orders"])
        n = len(report["placed"])
        nref = len(report["refused"])
        self._place(market, op, now, report)
        new = sorted(c_ for c_ in set(self._ledger["orders"]) - keys0
                     if self._ledger["orders"][c_].get("market") == market)
        h2: Dict[str, Any] = {"side": lt, "qty": str(gap), "price": str(ask)}
        if len(report["placed"]) > n and new:
            h2["legs"] = self._taker_open_settle(new, now, report)
            h2["outcome"] = "SENT"
        else:
            h2["outcome"] = "REFUSED:%s" % (
                report["refused"][nref].get("reason")
                if len(report["refused"]) > nref else "NOT_SENT")
        tr["h2"] = h2
        return out(outcome)

    # ------------------------------------------- maker-first hybrid "M"

    def _mh_lots(self, market: str) -> List[Dict[str, Any]]:
        """Each filled order of `market` as one lot at its all-in cost (the
        venue's fee when stated, else the ledger's own estimate), for the
        FIFO pair ledger. Derived from the durable order rows only."""
        coef = taker_fee_coef_floor() or D("0.11")
        out = []
        rows = (self._taker_open_rows(market) if _fast_history_on()
                else sorted(self._ledger["orders"].items()))
        for c_, r in rows:
            if r.get("market") != market or r.get("side") not in C.SIDES:
                continue
            q = _dec(r.get("filled_qty")) or ZERO
            if q <= 0:
                continue
            fee = booked_order_fee(r, q, coef)
            out.append({"id": c_, "side": r["side"], "qty": q,
                        "cost": (_dec(r.get("filled_cost")) or ZERO) + fee,
                        "t": str(r.get("created_at") or "")})
        return out

    def _mh_risk_fn(self, st_: Dict[str, Any], pend: List[Any],
                    lims: Dict[str, Any], f: Any, cfg: Dict[str, Any],
                    dcfg: Any) -> Any:
        """The worst case the proposal is judged on: every subset (and
        partial fill) of EVERY outstanding order -- `pend` (orders that are
        not this mode's) plus the legs -- filling on the filled inventory,
        against the unchanged window limits, plus the mode's existing
        reserve/retention check. Returns (ok, worst window loss, breach)."""
        from src import l5_btc5m_winwin_seed as WW

        def fn(legs: List[Dict[str, Any]]) -> Tuple[bool, Any, Any]:
            p_ = list(pend) + [(l_["side"], l_["qty"], l_["price"],
                                l_["qty"] * f) for l_ in legs]
            rk = WW.subset_risk(st_["qty"], st_["cost"], p_, lims)
            br = list(rk["breach"])
            if not self._winwin_reserve_ok(st_, p_, cfg, dcfg, lims):
                br.append("RETENTION")
            return not br, _dec(rk["worst"]["loss"]), (br or None)
        return fn

    def _cycle_profit_guard(self, st_: Dict[str, Any], pend: List[Any],
                            keep: List[Dict[str, Any]],
                            new: List[Dict[str, Any]], f: Any, t: Any,
                            ctr: Dict[str, Any], tr: Dict[str, Any]
                            ) -> List[Dict[str, Any]]:
        """LATE-CYCLE PROFIT GUARD on a CYCLE initiating set (only called
        with L5_BTC5M_CYCLE_PROFIT_GUARD=ON). The worst case it protects is
        the filled inventory plus every outstanding order that stays
        whatever is decided here (`pend`, not this mode's, and `keep`);
        resting MH orders that are not kept are withdrawn by the set step
        unless re-wanted. Refused: every MH_INIT leg is dropped (the planner
        sends the pair both or none); any other leg is returned untouched.
        Unreadable state or settings: refused (fail closed)."""
        MH, CG = _MH(), _CYG()
        init = [w for w in new if w["kind"] == MH.KIND_INIT]
        rest = [w for w in new if w["kind"] != MH.KIND_INIT]
        try:
            fee = f or ZERO
            stay = list(pend) + [(k["side"], k["qty"], k["price"],
                                  k["qty"] * fee) for k in keep]
            v = CG.verdict(
                qty=st_["qty"], cost=st_["cost"], pending=stay,
                legs=[(w["side"], w["qty"], w["price"], w["qty"] * fee)
                      for w in init],
                remaining_s=None if t is None else D("300") - t,
                cfg=CG.settings())
        except Exception as exc:                               # noqa: BLE001
            v = {"ok": False, "reason": CG.REFUSE_STATE,
                 "detail": {"error": type(exc).__name__}}
        tr["cycle_profit_guard"] = dict(v.get("detail") or {},
                                        ok=bool(v.get("ok")),
                                        reason=v.get("reason"))
        if v.get("ok"):
            return new
        ctr.setdefault("refused", []).append(
            {"action": "INIT", "why": v.get("reason")})
        ctr["blocked"] = tr["why"] = "CYCLE_BLOCKED:%s" % v.get("reason")
        return rest

    def _ww_inventory(self, market: str, wcfg: Any, mcfg: Mapping[str, Any],
                      bk: Any, st_: Dict[str, Any], pend: List[Any],
                      mine: List[Any], keep: List[Dict[str, Any]],
                      new: List[Dict[str, Any]], pl: Mapping[str, Any],
                      f: Any, t: Any, initiate_ok: bool, slots: int,
                      risk_fn: Any, ost: Any, ctr: Dict[str, Any],
                      tr: Dict[str, Any], replan: Any) -> Any:
        """WIN-WIN INVENTORY PLANNER (only called with
        L5_BTC5M_WW_INVENTORY=ON; src/l5_btc5m_ww_inventory.py). From the
        CYCLE plan it REMOVES every MH_INIT leg (no independent fixed-size
        pair; ladder-down is already off through `no_same_side`) and KEEPS
        every completion rung; then, only in state ACCUMULATION (the
        opening confirmed balanced: needs L5_BTC5M_MH_OPEN_STATES=ON) and
        with valid params, appends the planner's lone post-only adds.
        Invalid params, a missing state machine or any error: no add (fail
        closed; completions keep working). Every add passes the unchanged
        `risk_fn` on the whole outstanding set and, when it is on, the
        existing extend-profit guard; nothing here raises a limit.

        ORDER SLOTS (the unchanged live-order bound): when the completion
        rungs take every free slot and a falling-side add WOULD be admitted
        with one, the CYCLE plan is recomputed with one slot fewer -- the
        same reservation the planner's own ladder-down makes -- so the
        unmatched quantity rests on fewer rungs, the top (dearest, most
        exposure-reducing) one first. The total rung quantity is unchanged.
        Returns (wanted new legs, the CYCLE trace in force)."""
        MH, WWI = _MH(), _WWI()

        def strip(legs_: List[Dict[str, Any]], c_: Dict[str, Any]) -> Any:
            r_ = [w for w in legs_ if w["kind"] != MH.KIND_INIT]
            if len(r_) != len(legs_):
                c_.pop("init", None)
            if str(c_.get("blocked") or "").startswith("CYCLE_BLOCKED"):
                #: the initiating pair's block reasons no longer apply
                c_.pop("blocked", None)
            return r_

        had_init = any(w["kind"] == MH.KIND_INIT for w in new)
        rest = strip(new, ctr)
        if str(tr.get("why") or "").startswith("CYCLE_BLOCKED"):
            tr.pop("why", None)
        wtr: Dict[str, Any] = {"on": True}
        if had_init:
            wtr["replaced_init_pair"] = True
        #: inside the CYCLE trace, which the step line already carries
        ctr["ww_inventory"] = wtr
        try:
            fee = f or ZERO
            core = self._ww_core(market, st_, t, ost)
            wtr.update(WWI.split(st_["qty"], st_["cost"], core))
            if wcfg == WWI.INVALID:
                wtr["why"] = "WW_PARAMS_INVALID"
                return rest, ctr
            if ost != MH.ST_ACCUM or core is None:
                wtr["why"] = ("WW_NEEDS_OPEN_STATES" if ost is None
                              else "CORE_NOT_BALANCED:%s" % ost)
                return rest, ctr
            #: our own orders whose cancel is in flight can still fill
            flying = []
            for _c, r in mine:
                rem = ((_dec(r.get("qty")) or ZERO)
                       - (_dec(r.get("filled_qty")) or ZERO))
                px = _dec(r.get("price"))
                if r.get("cancel_requested") and rem > 0 and px is not None:
                    flying.append((r.get("side"), rem, px, rem * fee))
            #: our own resting adds, for the planner's hold_ticks patience
            resting: Dict[str, Any] = {}
            for _c, r in mine:
                px = _dec(r.get("price"))
                if (r.get("mh_kind") == WWI.KIND_ADD and px is not None
                        and not r.get("cancel_requested")
                        and (_dec(r.get("qty")) or ZERO)
                        - (_dec(r.get("filled_qty")) or ZERO) > 0):
                    resting[r.get("side")] = max(
                        px, resting.get(r.get("side"), px))
            CP = _CPM()
            n_adds = sum(1 for _c, r in self._taker_open_rows(market)
                         if r.get("mh_kind") == WWI.KIND_ADD
                         and (_dec(r.get("filled_qty")) or ZERO) > 0)

            def run(rest_: List[Dict[str, Any]], slots_: int) -> Any:
                stay_legs = list(keep) + rest_
                stay = list(pend) + flying + [
                    (k["side"], k["qty"], k["price"], k["qty"] * fee)
                    for k in stay_legs]
                guard = None
                if CP.guard_on():
                    def guard(leg: Dict[str, Any]) -> Tuple[bool, Any]:
                        g = CP.guard_verdict(
                            st_["qty"], st_["cost"], stay,
                            [(leg["side"], leg["qty"], leg["price"],
                              leg["qty"] * fee)], CP.guard_retain())
                        return bool(g.get("ok")), dict(
                            g.get("detail") or {}, reason=g.get("reason"))
                return WWI.plan(
                    cfg=wcfg, book=bk, qty=st_["qty"], cost=st_["cost"],
                    stay=stay, open_lots=pl["open_lots"], fee=fee,
                    pair_ceiling=mcfg["pair_ceiling"],
                    remaining_s=None if t is None else D("300") - t,
                    before_cutoff=bool(initiate_ok), slots=slots_,
                    n_adds=n_adds, risk_fn=risk_fn, stay_legs=stay_legs,
                    extend_guard=guard, min_qty=self._mh_min_qty(),
                    resting=resting)

            adds, ptr = run(rest, slots - len(rest))
            if (not adds and slots >= 2 and len(rest) >= slots and any(
                    c_.get("why") == "SLOTS"
                    for c_ in ptr.get("candidates") or ())):
                #: would an add be admitted with one slot? Then reserve it
                probe, _p = run(rest, 1)
                if not probe:
                    #: report the reason that binds beyond the slot bound
                    ptr = dict(_p, slots_full=True)
                else:
                    new2, ctr2 = replan(slots - 1)
                    rest2 = strip(new2, ctr2)
                    adds2, ptr2 = run(rest2, slots - len(rest2))
                    if adds2:
                        ctr2["ww_inventory"] = wtr
                        wtr["slot_reserved_for_add"] = True
                        rest, ctr, adds, ptr = rest2, ctr2, adds2, ptr2
            wtr.update(ptr)
            return rest + adds, ctr
        except Exception as exc:                               # noqa: BLE001
            wtr["why"] = "WW_ERROR:%s" % type(exc).__name__
            return rest, ctr

    def _ww_core(self, market: str, st_: Mapping[str, Any], t: Any,
                 ost: Any) -> Optional[Dict[str, Any]]:
        """The CORE inventory milestone (WW planner ON only): the filled
        inventory at the first step the opening is seen balanced
        (ACCUMULATION), latched on the opening rows (durable in the ledger,
        like `mh_open_complete`). A reference only: nothing gates on its
        quantity. None before the opening has balanced."""
        from src import l5_btc5m_winwin_seed as WW
        MH = _MH()
        rows = [(c_, r) for c_, r in self._taker_open_rows(market)
                if r.get("reason") == WW.REASON and r.get("open_pair")]
        for _c, r in rows:
            if isinstance(r.get("ww_core"), dict):
                return r["ww_core"]
        if ost != MH.ST_ACCUM or not rows:
            return None
        core = {"qty": {s_: _s(st_["qty"][s_]) for s_ in C.SIDES},
                "cost": {s_: _s(st_["cost"][s_]) for s_ in C.SIDES},
                "t_s": None if t is None else _s(D(t).quantize(D("0.1")))}
        for c_, _r in rows:
            self._ledger["orders"][c_]["ww_core"] = core
        return core

    def _mh_dcfg(self, tr: Dict[str, Any]) -> Any:
        """M's retention config for the whole outstanding set (DI.set_ok via
        `_winwin_reserve_ok`): SPLIT_BUDGET by default, STRICT on request.
        "INVALID" (fail closed: nothing placed) on invalid M params."""
        MH = _MH()
        mcfg = MH.config()
        tr["maker_hybrid_retention"] = (
            mcfg["retention"] if mcfg not in (None, MH.INVALID) else "INVALID")
        if mcfg in (None, MH.INVALID):
            return "INVALID"
        rc = MH.retention_cfg(mcfg, getattr(self, "_step_book", None))
        tr["maker_hybrid_retention_budget_usd"] = _s(
            D(str(rc["inventory_risk_budget"])))
        return rc

    def _mh_propose(self, market: str, now: Optional[dt.datetime],
                    t_in_window_s: Any, st_: Dict[str, Any],
                    pend: List[Any], mine: List[Any], lims: Dict[str, Any],
                    f: Any, cfg: Dict[str, Any], dcfg: Any
                    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """M's wanted set for `_winwin_set_step` (which keeps the orders it
        names, withdraws the rest by exact id and places new ones only
        after every withdrawal is confirmed):

          OPENING  flat window, nothing outstanding, no unrelated residual,
                   t <= open_by_s, both mids inside open_band, v3
                   OPEN_PAIR_OR_SKIP + PREVALIDATE on: both sides at
                   reference - open_ticks_below, placed by that step's
                   pre-validated, concurrent, all-or-nothing opening path.
          KEEP     the opening's own resting legs (patience; the taker
                   fallback decides when the light one is withdrawn).
          LADDER   LONE accumulation bids by ladder_mode (`MH.candidates`):
                   inventory-relative completes and re-entries and/or the
                   fixed levels, ranked by locked value per $ of added
                   worst case (`MH.choose`) with every resting order filling
                   on the losing side, inside the unchanged limits and the
                   free order slots; a resting bid within reprice_ticks of a
                   chosen one is kept instead of re-priced.

        INVALID params: nothing (the set step withdraws ours)."""
        from src import l5_btc5m_winwin_seed as WW
        MH = _MH()
        mcfg = MH.config()
        tr: Dict[str, Any] = {"mode": MH.mode_label(mcfg)}
        if mcfg in (None, MH.INVALID):
            tr["why"] = "PARAMS_INVALID"
            return [], {"maker_hybrid": tr, "why": "MH_PARAMS_INVALID"}
        bk = getattr(self, "_step_book", None)
        bk = dict(bk) if isinstance(bk, Mapping) else None
        own = []
        for c_, r in mine:
            if r.get("cancel_requested"):
                continue
            rem = (_dec(r.get("qty")) or ZERO) - (_dec(r.get("filled_qty")) or ZERO)
            px = _dec(r.get("price"))
            if rem > 0 and px is not None:
                own.append({"id": c_, "side": r.get("side"), "price": px,
                            "qty": rem, "post_only": True,
                            "kind": "KEEP_OPEN" if r.get("open_pair") else "KEEP",
                            "open": bool(r.get("open_pair"))})
        risk_fn = self._mh_risk_fn(st_, pend, lims, f, cfg, dcfg)
        flat = (st_["qty"][C.UP] == 0 and st_["qty"][C.DOWN] == 0
                and not st_["fills"] and not st_["pending"] and not mine)
        t = _dec(t_in_window_s)
        want: List[Dict[str, Any]] = []
        if flat:
            if mcfg.get("taker_pair_last_resort") and self._taker_open_rows(
                    market):
                #: LAST RESORT on: at most one maker opening per window (after
                #: it is withdrawn the H1 pair, not a new maker pair, opens)
                tr["why"] = "ONE_MAKER_OPENING_PER_WINDOW"
            elif t is None or t < 0 or t > D(mcfg["open_by_s"]):
                tr["why"] = "OPEN_PAST_OPEN_BY"
            elif not (open_pair_or_skip_on() and open_pair_prevalidate_on()):
                tr["why"] = "OPEN_PAIR_PREVALIDATE_OFF"
            else:
                try:
                    res_why = self._taker_open_residual(market)
                except Exception as exc:                       # noqa: BLE001
                    res_why = "UNREADABLE:%s" % type(exc).__name__
                if res_why:
                    tr["why"] = "UNRELATED_RESIDUAL:%s" % res_why
                else:
                    want, otr = MH.opening(cfg=mcfg, book=bk, risk_fn=risk_fn,
                                           fee=f or ZERO,
                                           remaining_s=D("300") - t)
                    tr["opening"] = otr
        else:
            cyc = mcfg["ladder_mode"] == "CYCLE"
            #: OPENING STATE MACHINE (L5_BTC5M_MH_OPEN_STATES=ON; default
            #: OFF -> None, every line below unchanged)
            ost = (self._mh_open_state(market)
                   if mcfg.get("open_states") else None)
            in_open = ost in (MH.ST_OPENING, MH.ST_RECOVERY)
            if ost is not None:
                tr["open_state"] = ost
            #: the opening's own legs are kept (patience) -- in CYCLE mode
            #: only while the taker fallback manages the opening
            if not in_open:
                keep = [dict(k) for k in own if k["open"]
                        and (not cyc or MH.fallback_on())]
            else:
                #: OPENING: both opening legs. OPENING_RECOVERY: never the
                #: heavy side's remainder (withdrawn by exact id by the set
                #: step: it could only add same-side exposure); the light
                #: leg is kept while the fallback manages it, else CYCLE
                #: completion rungs re-price it (as before)
                hv_ = self._mh_heavy(st_)
                keep = [dict(k) for k in own if k["open"] and (
                    ost == MH.ST_OPENING
                    or (hv_ is not None and k["side"] != hv_
                        and (not cyc or MH.fallback_on())))]
            initiate_ok = t is not None and 0 <= t <= D(mcfg["ladder_until_s"])
            pl = MH.pair_ledger(self._mh_lots(market))
            open_px = {}
            for _c, r in self._taker_open_rows(market):
                if r.get("reason") == WW.REASON and r.get("open_pair"):
                    open_px.setdefault(r.get("side"), r.get("price"))
            covered = {s_: sum((k["qty"] for k in keep if k["side"] == s_),
                               ZERO) for s_ in C.SIDES}
            live_other = len([c_ for c_ in self.live_orders()
                              if c_ not in {k["id"] for k in own}])
            slots = max(0, self.max_live_orders - live_other - len(keep))
            #: F1 DYNAMIC LADDER-DOWN (param ld_dynamic, default OFF): its
            #: state is built and passed ONLY when on; off passes nothing
            dyn_kw = ({"dyn_state": self._mh_dyn_state(
                market, mcfg, t, bk, st_, pend, lims, f)}
                if cyc and mcfg.get("ld_dynamic") else {})
            #: WIN-WIN INVENTORY PLANNER (L5_BTC5M_WW_INVENTORY=ON; default
            #: OFF -> None: the module is not imported and every line
            #: below is unchanged)
            wwi = (_WWI().config() if cyc and (os.environ.get(
                "L5_BTC5M_WW_INVENTORY") or "") == "ON" else None)
            if cyc:
                def _cplan(slots_: int) -> Any:
                    return MH.cycle_plan(
                        cfg=mcfg, book=bk, unmatched=pl["unmatched"],
                        covered=covered, fee=f or ZERO,
                        initiate_ok=initiate_ok,
                        remaining_s=(None if t is None else D("300") - t),
                        slots=slots_, risk_fn=risk_fn, keep=keep,
                        ld_adds=self._mh_ld_adds(market),
                        **({"no_same_side": ost} if in_open else (
                            {"no_same_side": "WW_INVENTORY"}
                            if wwi is not None else {})),
                        heavy_lots=None if not any(
                            pl["unmatched"][s_]["qty"] >= MH.MIN_QTY
                            for s_ in C.SIDES) else pl["open_lots"][max(
                                C.SIDES,
                                key=lambda s_: pl["unmatched"][s_]["qty"])],
                        **dyn_kw)
                new, ctr = _cplan(slots)
                ctr["slots_free"] = slots
                tr["cycle"] = ctr
                if ctr.get("blocked"):
                    tr["why"] = ctr["blocked"]
                if wwi is not None:
                    #: no independent fixed-size initiating pair and no
                    #: ladder-down: lone adds judged on the whole window's
                    #: payoff vector instead (completion rungs untouched)
                    new, ctr = self._ww_inventory(
                        market, wwi, mcfg, bk, st_, pend, mine, keep, new,
                        pl, f, t, initiate_ok, slots, risk_fn, ost, ctr, tr,
                        _cplan)
                    ctr["slots_free"] = slots
                    tr["cycle"] = ctr
                if _CYG().on() and any(w["kind"] == MH.KIND_INIT
                                       for w in new):
                    #: LATE-CYCLE PROFIT GUARD (default OFF; exact ON;
                    #: src/l5_btc5m_cycle_profit_guard.py): only MH_INIT
                    #: legs can be removed, both or none
                    new = self._cycle_profit_guard(st_, pend, keep, new,
                                                   f, t, ctr, tr)
            else:
                cands, ctr = MH.candidates(cfg=mcfg, book=bk,
                                           unmatched=pl["unmatched"],
                                           open_px=open_px, covered=covered,
                                           fee=f or ZERO)
                if not initiate_ok:
                    #: past the cutoff only completions of held inventory
                    cands = [c_ for c_ in cands
                             if c_[1]["kind"] == MH.KIND_COMPLETE]
                    tr["why"] = "LADDER_PAST_UNTIL_COMPLETIONS_ONLY"
                new, ltr = MH.choose(cands=cands, keep=keep, slots=slots,
                                     risk_fn=risk_fn)
                ltr.update(ctr, slots_free=slots)
                tr["ladder"] = ltr
            if in_open:
                #: OPENING / OPENING_RECOVERY: no same-side purchase -- no
                #: ladder-down, extend or initiation; only light-side
                #: completions of the held opening shares
                hv = self._mh_heavy(st_)
                drop = [w for w in new if ost == MH.ST_OPENING or hv is None
                        or w["side"] == hv or w["kind"] not in (
                            MH.KIND_RUNG, MH.KIND_COMPLETE)]
                if drop:
                    tr["open_state_dropped"] = [
                        {"side": w["side"], "price": _s(w["price"]),
                         "kind": w["kind"]} for w in drop]
                new = [w for w in new if w not in drop]
            #: PATIENCE: a resting non-opening bid within reprice_ticks of a
            #: wanted one is kept at its own price instead
            spare = [k for k in own if k not in keep]
            #: two passes: an exact-price resting bid is matched first, then
            #: one within reprice_ticks -- and never onto a price another
            #: wanted leg on that side already holds (no duplicate order
            #: at one (side, price), e.g. when the pair ceiling pulls two
            #: rungs to adjacent cents)
            done: set = set()
            for tol in (0, int(mcfg["reprice_ticks"])):
                for i_, w in enumerate(new):
                    if i_ in done:
                        continue
                    for k in spare:
                        _d = w["price"] - k["price"]
                        if (k["side"] == w["side"] and k["qty"] <= w["qty"]
                                and abs(_d) <= CENT * tol
                                #: a completion / ladder-down bid is never
                                #: kept DEARER than its ledger-priced target
                                and (_d >= 0 or w["kind"] not in (
                                    MH.KIND_RUNG, MH.KIND_LADDER_DOWN,
                                    MH.KIND_COMPLETE, "MH_WW_ADD"))
                                and not any(
                                    j_ != i_ and o_["side"] == k["side"]
                                    and o_["price"] == k["price"]
                                    for j_, o_ in enumerate(new))):
                            alt = list(new)
                            alt[i_] = dict(w, price=k["price"], qty=w["qty"],
                                           kept_instead_of=_s(w["price"]))
                            if risk_fn(keep + alt)[0]:
                                new = alt
                                spare.remove(k)
                                done.add(i_)
                            break
            want = keep + new
        if getattr(self, "_mh_recovery_replan", None) == market:
            #: MH_INIT PARTIAL RECOVERY replan: completion rungs only
            want, tr["recovery_filter"] = self._mh_recovery_filter(
                want, mcfg, bk, flat)
        ok, worst, _b = risk_fn(want)
        tr["outstanding_worst_loss_usd"] = None if worst is None else _s(worst)
        try:
            #: THE DECISION LOG: state, payoff vector, budget, action
            pl_ = MH.pair_ledger(self._mh_lots(market))
            pay = WW.payoffs(st_["qty"], st_["cost"])
            dec_: Dict[str, Any] = {
                "qty": {s_: _s(st_["qty"][s_]) for s_ in C.SIDES},
                "cost_all_in": {s_: _s(st_["cost"][s_]) for s_ in C.SIDES},
                "matched_qty": _s(pl_["matched"][C.UP]["qty"]),
                "unmatched": {s_: {k_: _s(v_) for k_, v_ in
                                   pl_["unmatched"][s_].items()}
                              for s_ in C.SIDES},
                "pending_other": len(pend), "own_resting": len(own),
                "payoff_if": {s_: _s(pay[s_]) for s_ in C.SIDES},
                "worst_loss_incl_all_outstanding_usd":
                    tr["outstanding_worst_loss_usd"],
                "remaining_s": None if t is None else _s(D("300") - t),
                "action": [w["kind"] for w in want if not str(
                    w["kind"]).startswith("KEEP")] or ["HOLD"],
                "refused": (tr.get("cycle") or {}).get("refused") or (
                    [tr["why"]] if tr.get("why") else [])}
            if isinstance(dcfg, Mapping) and dcfg.get("maker_hybrid"):
                from src import l5_btc5m_dynamic_inventory as DI
                rt = DI.retention(st_["qty"], st_["cost"], list(pend) + [
                    (w["side"], w["qty"], w["price"], w["qty"] * f)
                    for w in want], st_["fills"], dcfg, lims)
                dec_["retention"] = rt
            tr["decision"] = dec_
        except Exception as exc:                               # noqa: BLE001
            tr["decision"] = {"error": type(exc).__name__}
        #: cycle id for new legs (telemetry tags; see `_mh_tag`)
        cyc_ids = [int(r.get("mh_cycle") or 0)
                   for _c, r in self._taker_open_rows(market)]
        last = max(cyc_ids or [0])
        #: a re-priced initiation stays in the same cycle while nothing of
        #: that cycle has filled; a new cycle id once the last one traded
        open_init = last > 0 and any(
            int(r.get("mh_cycle") or 0) == last
            for _c, r in self._taker_open_rows(market)) and not any(
            int(r.get("mh_cycle") or 0) == last
            and (_dec(r.get("filled_qty")) or ZERO) > 0
            for _c, r in self._taker_open_rows(market))
        nxt = (last + 1 if (want and want[0]["kind"] in (MH.KIND_OPEN,)
                            and not last) else last)
        self.__dict__.setdefault("_mh_last_want", {})[market] = [
            (w["side"], _s(w["price"]), w["kind"],
             (nxt if w["kind"] != MH.KIND_INIT else
              (last if open_init else last + 1)))
            for w in want]
        tr["want"] = [{"side": w["side"], "price": _s(w["price"]),
                       "qty": _s(w["qty"]), "kind": w["kind"]} for w in want]
        return want, {"maker_hybrid": tr}

    @staticmethod
    def _mh_heavy(st_: Mapping[str, Any]) -> Optional[str]:
        q_ = st_.get("qty") or {}
        u_, d_ = q_.get(C.UP) or ZERO, q_.get(C.DOWN) or ZERO
        if abs(u_ - d_) < MIN_QTY:
            return None
        return C.UP if u_ > d_ else C.DOWN

    def _mh_min_qty(self) -> Decimal:
        """The venue's own minimum order quantity (`minimumTradeQty`, carried
        on the step's book read as min_trade_qty; 0.01 verified live
        2026-11-19) when present and readable, else MIN_QTY (0.01): a gap
        smaller than one venue lot cannot be recovered, so it is balanced."""
        bk = getattr(self, "_step_book", None)
        v = _dec((bk or {}).get("min_trade_qty")) if isinstance(
            bk, Mapping) else None
        return v if v is not None and v > 0 else MIN_QTY

    def _mh_open_state(self, market: str) -> Optional[str]:
        """OPENING STATE MACHINE (L5_BTC5M_MH_OPEN_STATES=ON only). None when
        the window has no maker opening. OPENING: opening placed, nothing
        filled. OPENING_RECOVERY: some fill, the opening's two-sided
        acquisition not yet confirmed complete. ACCUMULATION: once the
        window's inventory has been balanced with both sides > 0 (latched on
        the opening rows as `mh_open_complete`, durable in the ledger)."""
        from src import l5_btc5m_winwin_seed as WW
        MH = _MH()
        rows = [(c_, r) for c_, r in self._taker_open_rows(market)
                if r.get("reason") == WW.REASON and r.get("open_pair")]
        if not rows:
            return None
        if any(r.get("mh_open_complete") for _c, r in rows):
            return MH.ST_ACCUM
        inv = self.inventory(market)
        u_, d_ = inv[C.UP]["qty"], inv[C.DOWN]["qty"]
        if u_ > 0 and d_ > 0 and abs(u_ - d_) < self._mh_min_qty():
            for c_, _r in rows:
                self._ledger["orders"][c_]["mh_open_complete"] = True
            return MH.ST_ACCUM
        if u_ > 0 or d_ > 0:
            return MH.ST_RECOVERY
        return MH.ST_OPENING

    def _open_keep_state(self, market: str, st_: Mapping[str, Any],
                         cfg: Mapping[str, Any]) -> Tuple[Any, Any]:
        """(opening state, opening quantity as placed) for
        L5_BTC5M_OPEN_KEEP_PARTIAL (only read with that switch ON). M's
        opening state machine when it is on; else derived from the window:
        None without a Win-Win opening pair, ACCUMULATION once the opening
        is established (`WW.opening_established`), OPENING with nothing
        filled, OPENING_RECOVERY otherwise."""
        from src import l5_btc5m_winwin_seed as WW
        MH = _MH()
        rows = [r for r in self._ledger["orders"].values()
                if r.get("market") == market and r.get("reason") == WW.REASON
                and r.get("open_pair")]
        if not rows:
            return None, None
        placed = max([_dec(r.get("qty")) or ZERO for r in rows])
        mcfg = MH.config() if MH.on() else None
        if isinstance(mcfg, dict) and mcfg.get("open_states"):
            return self._mh_open_state(market), placed
        q = st_["qty"]
        if WW.opening_established(q, cfg):
            return MH.ST_ACCUM, placed
        if q[C.UP] == 0 and q[C.DOWN] == 0:
            return KP_OPENING, placed
        return KP_RECOVERY, placed

    def _mh_last_resort(self, market: str, now: Optional[dt.datetime],
                        t_in_window_s: Any, report: Dict[str, Any],
                        loss_room_usd: Any = None) -> bool:
        """M's opt-in LAST RESORT (param taker_pair_last_resort; never the
        default opening). When NEITHER maker opening leg has filled by
        last_resort_after_s and the window is still flat: withdraw both by
        exact id, and only once both are CONFIRMED terminal with nothing
        filled, run the H1 taker opening pair under ALL its own gates and
        caps (`_taker_open_step`; its deadline counts from
        last_resort_after_s). Once it has fired, H1 manages its own legs
        (remainders, light-side retries, maker hand-over). Returns
        hold_maker."""
        from src import l5_btc5m_winwin_seed as WW
        TO, MH = _TO(), _MH()
        mcfg = MH.config()
        tr: Dict[str, Any] = {}
        report.setdefault("maker_hybrid", {})["last_resort"] = tr
        after = D(mcfg["last_resort_after_s"])
        rows = self._taker_open_rows(market)
        if any(r.get("reason") == TO.REASON for _c, r in rows):
            tr["outcome"] = "H1_ACTIVE"
            return bool(self._taker_open_step(
                market, now, t_in_window_s, report, loss_room_usd,
                last_resort_from=after).get("hold_maker"))
        opening = [(c_, r) for c_, r in rows
                   if r.get("reason") == WW.REASON and r.get("open_pair")]
        t = _dec(t_in_window_s)
        if not opening:
            tr["outcome"] = "NO_MAKER_OPENING"
            return False
        if t is None or t < after:
            tr["outcome"] = "WAITING:%s" % _s(after)
            return False
        inv = self.inventory(market)
        if (inv[C.UP]["qty"] > 0 or inv[C.DOWN]["qty"] > 0 or any(
                (_dec(r.get("filled_qty")) or ZERO) > 0 for _c, r in rows)):
            tr["outcome"] = "NOT_APPLICABLE:OPENING_FILLED"
            return False
        if TO.config() in (None, TO.INVALID):
            tr["outcome"] = "REFUSED:H1_NOT_CONFIGURED"
            return False
        legs = {}
        for c_, r in opening:
            if r.get("state") not in OPEN:
                continue
            if r.get("cancel_requested"):
                self._read(c_, report["fills"])
                legs[c_] = "READ"
                continue
            res = self._cancel(c_, now, report["fills"])
            if res.get("refused"):
                report["refused"].append({"order": {"op": "CANCEL", "id": c_},
                                          "reason": res["refused"]})
                legs[c_] = "REFUSED:%s" % res["refused"]
            else:
                report["cancelled"].append(res)
                legs[c_] = ("CONFIRMED_TERMINAL" if res.get("terminal")
                            else "PENDING")
        tr["maker_withdraw"] = legs
        self._refresh_halt()
        self._save_or_halt()
        if any(self._ledger["orders"][c_].get("state") in OPEN
               for c_, _r in opening):
            tr["outcome"] = "CANCEL_PENDING"
            return True
        inv = self.inventory(market)
        if inv[C.UP]["qty"] > 0 or inv[C.DOWN]["qty"] > 0:
            tr["outcome"] = "RACED_FILL"
            return False
        tr["outcome"] = "H1_TAKER_PAIR"
        return bool(self._taker_open_step(
            market, now, t_in_window_s, report, loss_room_usd,
            last_resort_from=after).get("hold_maker"))

    def _mh_taker_completion_due(self, market: str, t_in_window_s: Any,
                                 mcfg: Mapping[str, Any],
                                 report: Dict[str, Any]) -> bool:
        """D: the existing profit-locking taker completion is only TRIED
        (and still re-verified by `completion_taker_fault`: locked margin
        after the taker fee) when fewer than the param tk-late seconds remain
        in the window, or the
        light side's best bid stands >= tk_move_ticks above our highest
        resting light-side bid (the rungs). Otherwise the maker rungs keep
        working. Logged either way."""
        d_: Dict[str, Any] = {}
        report.setdefault("maker_hybrid", {})["completion_gate"] = d_
        t = _dec(t_in_window_s)
        inv = self.inventory(market)
        if abs(inv[C.UP]["qty"] - inv[C.DOWN]["qty"]) < MIN_QTY:
            d_["due"], d_["why"] = False, "BALANCED"
            return False
        h = C.UP if inv[C.UP]["qty"] > inv[C.DOWN]["qty"] else C.DOWN
        lt = C.DOWN if h == C.UP else C.UP
        bids = _MH().side_bids(getattr(self, "_step_book", None))
        rest = [_dec(r.get("price")) for _c, r in self._taker_open_rows(market)
                if r.get("side") == lt and r.get("state") in OPEN
                and _dec(r.get("price")) is not None]
        mv = (None if bids is None or not rest else int(
            (bids[lt] - max(rest)) / CENT))
        late = _MH().completion_due_by_time(mcfg, t)
        moved = mv is not None and mv >= mcfg["tk_move_ticks"]
        d_.update(remaining_s=None if t is None else _s(D("300") - t),
                  moved_ticks=mv, late=late, moved=moved, due=late or moved)
        return late or moved

    def _mh_fallback_place_fault(self, market: str, order: Mapping[str, Any],
                                 now: Optional[dt.datetime]) -> Optional[str]:
        """Why a TAKER_OPEN_COMPLETE crossing may not be sent, or None.

        GATE (in `_place`, before `_order_fault`): M on with valid params,
        its fallback switch exactly YES, the envelope grants taker_allowed,
        this step's probe verdict is ok, NO other order of ours is open on
        that side in this market (the resting light leg must be confirmed
        terminal first: never a resting leg and a taker for the same gap),
        and the order is exactly, single use, the leg the planner priced
        this step, at or under its cap."""
        MH = _MH()
        mcfg = MH.config() if MH.on() else ww_open_taker_cfg()
        if not (MH.fallback_on() or isinstance(mcfg, dict)):
            return "MH_FALLBACK_DISABLED"
        if mcfg in (None, MH.INVALID):
            return "MH_PARAMS_INVALID"
        if not self._taker_open_granted(now):
            return "MH_FALLBACK_NO_ENVELOPE_GRANT"
        if not self._taker_open_probe_ok():
            return "MH_FALLBACK_PROBE_NOT_OK"
        if any(r.get("market") == market and r.get("side") == order.get("side")
               and r.get("state") in OPEN
               for r in self._ledger["orders"].values()):
            return "MH_FALLBACK_SIDE_ORDER_OPEN"
        if (ww_combined_on() or os.getenv(POSITION_CYCLE_ENV) == "ON") and any(
                r.get("market") == market and r.get("state") in OPEN
                for r in self._ledger["orders"].values()):
            #: COMBINED: the gap may not move under the crossing
            return "MH_FALLBACK_MARKET_ORDER_OPEN"
        if os.getenv(POSITION_CYCLE_ENV) == "ON" and os.getenv(WW_OPEN_TAKER_WAIT_ENV) == "0":
            if position_cycle_fault() or not self.size_scaled():
                return "MH_FALLBACK_FIRST_CHECK_INVALID"
            inv = self.inventory(market)
            side = order.get("side")
            q = _dec(order.get("qty"))
            if (side not in C.SIDES or inv[side]["qty"] != ZERO or q is None
                    or not ZERO < q <= inv[C.DOWN if side == C.UP else C.UP]["qty"]):
                return "MH_FALLBACK_EMPTY_SIDE_REQUIRED"
        ctx = getattr(self, "_mh_fb_ctx", None)
        if not isinstance(ctx, dict) or ctx.get("market") != market:
            return "MH_FALLBACK_NOT_PLANNED"
        key = (order.get("side"), _dec(order.get("price")),
               _dec(order.get("qty")))
        if key not in ctx["legs"]:
            return "MH_FALLBACK_NOT_PLANNED"
        mx = ctx["max_px"].get(order.get("side"))
        if mx is None or key[1] is None or key[1] > mx:
            return "MH_FALLBACK_ABOVE_CAP"
        ctx["legs"].remove(key)
        return None

    def _inv_book_note(self, market: str, t_in_window_s: Any, book: Any) -> None:
        """Append (t, UP bid, UP ask) of this step to the market's bounded
        history (L5_BTC5M_INV_RECOVERY=ON only). Never fails a step."""
        try:
            hs = self.__dict__.setdefault("_inv_book_hist", {})
            if not isinstance(book, Mapping):
                return
            t, b, a = _dec(t_in_window_s), _dec(book.get("bid")), _dec(book.get("ask"))
            if t is None or b is None or a is None:
                return
            if market not in hs:
                hs.clear()                    # one market at a time
            h = [x for x in hs.get(market, []) if x[0] < t]
            h.append((t, b, a))
            hs[market] = h[-_MH().INV_RECOVERY_HIST_MAX:]
        except Exception:                                      # noqa: BLE001
            return

    def _inv_light_hist(self, market: str, light: str) -> List[Tuple[float, float]]:
        """The light side's ask per past step of `market` (DOWN = 1 - UP bid)."""
        out = []
        for t, b, a in (getattr(self, "_inv_book_hist", None) or {}).get(market, []):
            la = _MH().light_ask_of(light, b, a)
            if la is not None:
                out.append((float(t), la))
        return out

    @staticmethod
    def _prepair_confirmed(row):
        return (row.get("state") == LIVE and row.get("venue_order_id")
                and row.get("post_only") is True and not row.get("cancel_requested")
                and _dec(row.get("prepair_working_qty")) == D(row["qty"]) - D(row["filled_qty"]) > ZERO
                and row.get("venue_state") in ("ORDER_STATE_NEW", "ORDER_STATE_PARTIALLY_FILLED"))

    def _build_clip_ready(self, market, now, original, state, w):
        """Recheck before the extra maker. A failed or filled complement
        must not leave a speculative order as the sole new action."""
        if (state["fills"] != original["fills"] or state["qty"] != original["qty"]
                or state["cost"] != original["cost"] or len(state["pending"]) != 1):
            return "BUILD_STATE_CHANGED"
        h = w["side"]
        l, rem, price, _ = state["pending"][0]
        gap = state["qty"][h] - state["qty"][l]
        live = [r for r in self.live_orders().values() if r.get("market") == market]
        if (l == h or rem != gap or len(live) != 1 or live[0].get("side") != l
                or live[0].get("state") != LIVE or live[0].get("cancel_requested")
                or not live[0].get("venue_order_id") or live[0].get("post_only") is not True
                or _dec(live[0].get("price")) != price):
            return "BUILD_NEEDS_LIVE_COMPLEMENT"
        if w.get("prepair_add") and not self._prepair_confirmed(live[0]):
            return "PREPAIR_AWAIT_CONFIRMATION"
        if not (self.size_scaled() and ww_combined_on()):
            return None
        # The extra clip must not use the room needed for the bounded taker
        # fee on the new full gap. No discount or change to atomic holds.
        exposure = {}
        _, err = self._reservation_cap(market, now, exposure)
        budget = _dec(exposure.get("scaled_campaign_loss_budget_usd"))
        buf = self._resv_fee(gap + w["qty"], D("0.50"), False)
        if err is not None or budget is None or buf is None:
            return "BUILD_FEE_ROOM_UNKNOWN"
        exposure["scaled_campaign_loss_budget_usd"] = _s(budget - buf)
        fault = self._scaled_loss_fault(market, [(h, w["qty"], w["price"])], now, exposure)
        return "BUILD_FEE_ROOM" if fault is not None else None

    def _ww_combined_adds_ok(self, market: str, tr: Dict[str, Any]) -> bool:
        """COMBINED mode only: may the set step propose a pre-pair add?

        Only when this step's recovery evaluation ran and is idle, and the
        ledger shows no recovery order, no uncertain order and no withdrawal
        in flight for the market. Anything unreadable = no add."""
        why = None
        try:
            if not ww_combined_on():
                return False
            _m, fb = getattr(self, "_ww_comb_fb", None) or (None, None)
            if _m != market:
                fb = None
            oc = (fb or {}).get("outcome")
            rows = [r for r in self._ledger["orders"].values()
                    if r.get("market") == market]
            if not isinstance(fb, Mapping) or fb.get("hold_maker"):
                why = "RECOVERY_HOLD"
            elif not (oc in WW_COMBINED_IDLE or str(oc).startswith("NO_CROSS:")):
                why = "RECOVERY_NOT_IDLE:%s" % oc
            elif any(r.get("reason") == TAKER_OPEN_COMPLETE_REASON for r in rows):
                why = "RECOVERY_ORDER_ON_RECORD"
            elif any(r.get("state") == UNCERTAIN for r in rows):
                why = "ORDER_UNCERTAIN"
            elif any(r.get("state") in OPEN and r.get("cancel_requested")
                     for r in rows):
                why = "WITHDRAWAL_IN_FLIGHT"
        except Exception as exc:                               # noqa: BLE001
            why = "ERROR:%s" % type(exc).__name__
        tr["combined_adds"] = {"ok": why is None, "why": why}
        return why is None

    def _cycle_cancel_fill_check(self, market, now, t_in_window_s, report,
                                 loss_room_usd, nf, nc):
        """One evaluation after a confirmed opening fill during a maker cancel.

        This never places directly, retries an IOC, or reruns the maker set.
        Reconcile terminal orders by exact ID, refresh reservation and quote,
        then let the usual bounded opening path recheck every condition.
        """
        tr = report["opening_cancel_fill"] = {"outcome": "HELD"}
        def eligible():
            return (os.getenv(POSITION_CYCLE_ENV) == "ON"
                    and os.getenv(WW_OPEN_TAKER_ENV) == "ON"
                    and os.getenv(WW_OPEN_TAKER_WAIT_ENV) == "0"
                    and not position_cycle_fault() and self._ledger_ok
                    and not self.halted_reason and self._ledger.get("halt_kind") != HALT_WRITE
                    and getattr(self, "_campaign_terminal", None) is None
                    and resv_gross_loss_split_on() and self.size_scaled()
                    and self._taker_open_probe_ok()
                    and not any(r.get("reason") == TAKER_OPEN_COMPLETE_REASON
                                or r.get("state") == UNCERTAIN or r.get("cancel_requested")
                                and r.get("state") in OPEN
                                for _, r in self._taker_open_rows(market)))

        cancels = report["cancelled"][nc:]
        ids = [c.get("id") for c in cancels]
        if (not ids or len(set(ids)) != len(ids)
                or any(not c.get("terminal") or c.get("refused") or c.get("read_error")
                       or c.get("market") != market or not self.owns(c.get("id")) for c in cancels)
                or any(f.get("client_order_id") not in ids or f.get("market") != market
                       or not self._ledger["orders"][f["client_order_id"]].get("open_pair")
                       for f in report["fills"][nf:])):
            tr["outcome"] = "OPENING_NOT_CONFIRMED"
            return
        t, ws = _dec(t_in_window_s), HX.slug_window_start(market)
        if (not eligible() or now is None or t is None or ws is None
                or not ZERO <= t <= D(120) or not self._taker_open_granted(now)):
            return
        why, bk = self._resv_after_withdraw(market, ids, report, tr)
        if why:
            tr["outcome"] = why
            return
        fresh = self._now()
        start = _parse_utc(tr.get("reread_started_utc"))
        if (fresh is None or start is None or not now <= start <= fresh
                or not eligible() or not self._taker_open_granted(fresh)):
            return
        t = max(t + D(str((fresh - now).total_seconds())), D(str((fresh - ws).total_seconds())))
        age = _dec(bk.get("age_s")) + D(str((fresh - start).total_seconds()))
        if t > D(120) or fresh < ws or not ZERO <= age <= D(str(TAKER_BOOK_MAX_AGE_S)):
            tr["outcome"] = "CLOCK_OR_AGE"
            return
        inv = self.inventory(market)
        q = [inv[side]["qty"] for side in C.SIDES]
        if min(q) != ZERO or max(q) <= ZERO:
            tr["outcome"] = "NO_EMPTY_LEG_TO_COVER"
            return
        self._step_book = dict(bk, age_s=age)
        tr["first_evaluation"] = (report.get("maker_hybrid") or {}).get("fallback")
        fb = self._mh_fallback_step(market, fresh, t, report, loss_room_usd)
        tr["outcome"] = fb.get("outcome")

    def _mh_fallback_step(self, market: str, now: Optional[dt.datetime],
                          t_in_window_s: Any, report: Dict[str, Any],
                          loss_room_usd: Any = None) -> Dict[str, Any]:
        """M's TAKER FALLBACK (M on + L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK=YES).

        Evaluated EVERY step of the opening phase (all fills so far from the
        maker OPENING and earlier fallbacks; one side filled, fully or
        partly, the other short by `gap`), and every evaluation is logged
        with its inputs and verdict (tr["eval"]): elapsed time since the
        heavy side's first fill, the light side's adverse move (ticks its
        best bid stands above our resting light bid), the executable depth
        (0.25 haircut walk) and the whole all-in completion cost. It
        CROSSES only when the cost checks pass -- ACTUAL heavy average +
        walked light limit <= fallback_pair_cap, opening loss incl. every
        fee (coefficient max(venue, 0.11), rounded up) <= fallback_max_loss
        and <= the window's loss room, worst-case window risk
        (`TO.plan_light`) -- AND (moved_ticks >= fb_move_ticks OR elapsed
        >= fb_wait_s) (`MH.fallback_trigger`). Sequence: price it; cancel
        every resting light-side order of ours by exact id; only when every
        cancel is CONFIRMED terminal (a racing fill re-sizes the gap)
        re-price on the new state and send; read the leg by exact id and
        cancel any remainder. Otherwise the light side stays with maker
        completion. `hold_maker` keeps the maker set step out of this step
        while a cancel or a remainder is in flight."""
        from src import l5_btc5m_winwin_seed as WW
        TO, MH = _TO(), _MH()
        mcfg = MH.config() if MH.on() else ww_open_taker_cfg()
        tr: Dict[str, Any] = {"hold_maker": False}
        report.setdefault("maker_hybrid", {})["fallback"] = tr

        def out(outcome: str, hold: bool = False, **kw: Any) -> Dict[str, Any]:
            tr.update(kw, outcome=outcome, hold_maker=hold)
            return tr

        if mcfg in (None, MH.INVALID):
            return out("REFUSED:PARAMS_INVALID")
        rows = self._taker_open_rows(market)
        fb = [(c_, r) for c_, r in rows
              if r.get("reason") == TAKER_OPEN_COMPLETE_REASON]
        pend = [c_ for c_, r in fb if r.get("state") in OPEN]
        if pend:
            tr["remainder"] = self._taker_open_settle(pend, now, report)
            if any(self._ledger["orders"][c_].get("state") in OPEN
                   for c_ in pend):
                return out("PENDING_REMAINDER", hold=True)
        if any(r.get("state") == UNCERTAIN for _c, r in rows):
            return out("REFUSED:ORDER_UNCERTAIN", hold=True)
        if not self._winwin_two_sided_on():
            return out("REFUSED:WINWIN_TWO_SIDED_OFF")
        if not self._taker_open_granted(now):
            return out("REFUSED:ENVELOPE_NO_TAKER_GRANT")
        if not self._taker_open_probe_ok():
            return out("REFUSED:PROBE_NOT_OK")
        opening = {c_ for c_, r in rows
                   if r.get("reason") == WW.REASON and r.get("open_pair")}
        if not opening:
            if mcfg.get("seed_open_recovery"):
                #: the book of the step that places the opening: the
                #: reference its legs are priced from (in memory only)
                _pb = MH.side_bids(getattr(self, "_step_book", None))
                self._ww_preopen_bids = (market, _pb) if _pb else None
            return out("NO_OPENING")
        if mcfg.get("seed_open_recovery"):
            #: "moving away" for the seed's opening (which rests ticks under
            #: the bid by design) is measured from each side's own best bid
            #: in the step that PLACED the opening (else, e.g. after a
            #: restart, when it was first seen resting), stamped once on its
            #: durable row -- never from our resting price
            _sb = MH.side_bids(getattr(self, "_step_book", None))
            _pre = getattr(self, "_ww_preopen_bids", None)
            if _pre and _pre[0] == market and _pre[1]:
                _sb = _pre[1]
            if _sb is not None:
                _dirty = False
                for c_, r in rows:
                    if c_ in opening and r.get("ww_ref_bid") is None \
                            and r.get("side") in _sb:
                        r["ww_ref_bid"] = _s(_sb[r["side"]])
                        _dirty = True
                if _dirty:
                    self._save_or_halt()
        fbids = {c_ for c_, _r in fb}
        _ost = (self._mh_open_state(market)
                if mcfg.get("open_states") else None)
        if _ost is not None:
            tr["open_state"] = _ost
        if _ost == _MH().ST_ACCUM:
            return out("HANDED_OVER:OPENING_COMPLETE")
        if _ost is None and any((_dec(r.get("filled_qty")) or ZERO) > 0
               and c_ not in opening and c_ not in fbids for c_, r in rows):
            #: (with the opening state machine ON a ladder fill never hands
            #: the opening recovery over: recovery has absolute priority)
            return out("HANDED_OVER:LADDER_ACTIVE")
        inv = self.inventory(market)
        q = {s_: inv[s_]["qty"] for s_ in C.SIDES}
        _mq = self._mh_min_qty() if _ost is not None else MIN_QTY
        if abs(q[C.UP] - q[C.DOWN]) < _mq:
            return out("FLAT" if q[C.UP] == 0 else "BALANCED")
        h = C.UP if q[C.UP] > q[C.DOWN] else C.DOWN
        lt = C.DOWN if h == C.UP else C.UP
        _fcc = first_check_closed(rows) if first_check_active() else None
        if _fcc and not fb:
            tr["first_check_closed"] = dict(_fcc)
            return out("HANDED_OVER:FIRST_CHECK_CLOSED")
        light_rest = [(c_, r) for c_, r in rows if r.get("side") == lt
                      and r.get("state") in OPEN]
        #: OPENING PARTIAL-FILL QUEUE PRESERVATION (default off: `wd_rest`
        #: IS `light_rest`). With it on the heavy opening remainder may
        #: still rest: it is withdrawn by exact id together with the light
        #: leg and confirmed terminal before anything crosses, so the
        #: crossing is sized to a gap that can no longer move.
        wd_rest = light_rest
        if open_keep_partial_on():
            wd_rest = light_rest + [
                (c_, r) for c_, r in rows if c_ in opening
                and r.get("side") == h and r.get("state") in OPEN]
        _comb = bool(mcfg.get("seed_open_recovery")) and (
            ww_combined_on() or os.getenv(POSITION_CYCLE_ENV) == "ON")
        if _comb:
            #: COMBINED: every resting order of ours in the market (the
            #: heavy-side pre-pair bid included), never a recovery order
            wd_rest = light_rest + [
                (c_, r) for c_, r in rows if r.get("side") == h
                and r.get("state") in OPEN and c_ not in fbids]
            tr["combined"] = {"withdraw": sorted(c_ for c_, _r in wd_rest),
                              "gap": _s(q[h] - q[lt])}
        if any(r.get("cancel_requested") for _c, r in wd_rest):
            #: a withdrawal of a light-side order is in flight (ours or the
            #: set step's): read it by exact id; nothing crosses before it
            #: is terminal
            for c_, r in wd_rest:
                if r.get("cancel_requested"):
                    self._read(c_, report["fills"])
            self._refresh_halt()
            self._save_or_halt()
            if any(self._ledger["orders"][c_].get("state") in OPEN
                   for c_, _r in (wd_rest if _comb else light_rest)) or any(
                       self._ledger["orders"][c_].get("state") in OPEN
                       and self._ledger["orders"][c_].get("cancel_requested")
                       for c_, _r in wd_rest):
                return out("CANCEL_PENDING", hold=True)
            if (MH.fb_fast_confirm_on()
                    and not getattr(self, "_fb_reentered", False)
                    and self._ledger_ok and not self.halted_reason
                    and self._ledger.get("halt_kind") != HALT_WRITE):
                #: FAST CANCEL CONFIRM (L5_BTC5M_FB_FAST_CANCEL_CONFIRM=ON;
                #: default off): every light-side cancel was just CONFIRMED
                #: terminal by its exact-id read (never assumed), the ledger
                #: is saved and healthy. The step is re-entered ONCE on state
                #: re-derived from the ledger (a racing fill re-sizes or
                #: closes the gap); every gate above and in `_place` runs
                #: again, on the reservation as it now stands.
                try:
                    _sync = self.sync_reservation()
                except Exception as exc:                       # noqa: BLE001
                    _sync = {"ok": False, "reason": type(exc).__name__}
                if not (isinstance(_sync, Mapping) and _sync.get("ok")):
                    #: FAIL CLOSED: the reservation could not be brought up
                    #: to date in this step, so there is no fast re-entry;
                    #: exactly the switch-off outcome (re-evaluated by the
                    #: next step, behind every gate, as before).
                    return out("CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP",
                               hold=True, fast_cancel_confirm={
                                   "path": "REFUSED:RESERVATION_SYNC",
                                   "reservation_sync_ok": False})
                self._fb_reentered = True
                try:
                    res2 = self._mh_fallback_step(
                        market, now, t_in_window_s, report, loss_room_usd)
                finally:
                    self._fb_reentered = False
                res2["fast_cancel_confirm"] = {
                    "path": "LATER_STEP_READ", "reservation_sync_ok": bool(
                        isinstance(_sync, Mapping) and _sync.get("ok"))}
                return res2
            return out("CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP", hold=True)
        attempts = _opening_attempts(fb, mcfg)
        t = _dec(t_in_window_s)
        if t is None or t < 0:
            return out("REFUSED:WINDOW_TIME_UNREADABLE")
        if mcfg.get("open_states") and recovery_deadline_from_placement_on():
            #: the opening's DURABLE placement time (fail closed if absent)
            _t0, _why = opening_placed_t0(market, rows, opening)
            tr["deadline_source"] = "LEDGER_CREATED_AT"
            if _t0 is None:
                tr["deadline_s"] = None
                return out("HANDED_OVER:DEADLINE_UNKNOWN:%s" % _why)
            tr["placed_t_s"] = _s(_t0)
            _dl = min(_t0 + D(mcfg["fallback_deadline_s"]),
                      D(mcfg["ladder_until_s"]))
            if os.getenv(POSITION_CYCLE_ENV) == "ON":
                # The position-cycle package authorizes a crossing only
                # through absolute window second 120, not placement+120.
                _dl = min(_dl, D(mcfg["fallback_deadline_s"]))
            tr["deadline_s"] = _s(_dl)
            if t > _dl:
                return out("HANDED_OVER:PAST_DEADLINE")
        elif mcfg.get("open_states"):
            #: deadline from the opening's own placement, never past the
            #: window's add cutoff
            _pt = [_dec(r.get("mh_placed_t")) for c_, r in rows
                   if c_ in opening and r.get("mh_placed_t") is not None]
            _t0 = min([x for x in _pt if x is not None] or [ZERO])
            _dl = min(_t0 + D(mcfg["fallback_deadline_s"]),
                      D(mcfg["ladder_until_s"]))
            if os.getenv(POSITION_CYCLE_ENV) == "ON":
                # The position-cycle package authorizes a crossing only
                # through absolute window second 120, not placement+120.
                _dl = min(_dl, D(mcfg["fallback_deadline_s"]))
            tr["deadline_s"] = _s(_dl)
            if t > _dl:
                return out("HANDED_OVER:PAST_DEADLINE")
        elif t > D(mcfg["fallback_deadline_s"]):
            return out("HANDED_OVER:PAST_DEADLINE")
        #: ZERO-FILL RETRY (default off: `_zt` 0, `_zr` False and this is
        #: the original test and return). On: its own authorization for every
        #: order after the first, judged here before anything is priced.
        _zt = (ww_open_taker_retry_total()
               if mcfg.get("seed_open_recovery") else 0)
        _zr = False
        if attempts >= 1 + mcfg["fallback_retries"] or (_zt and attempts):
            if _zt:
                _zw = ("MODE" if not (
                    self.size_scaled() and resv_gross_loss_split_on()
                    and TO.partial_recovery_on() and taker_slippage_ticks() == 0)
                       else "ATTEMPT_RECORD_INCOHERENT" if attempts != len(fb)
                       else self._zero_fill_retry_why(fb, _zt, report, tr))
                tr["zero_fill_retry"] = {"total": _zt, "attempts": attempts,
                                         "why": _zw}
                _zr = _zw is None
            if not _zr:
                return out("HANDED_OVER:RETRIES_EXHAUSTED")
        try:
            res_why = self._taker_open_residual(
                market, own_expired_ok=bool(mcfg.get("seed_open_recovery")))
        except Exception as exc:                               # noqa: BLE001
            res_why = "UNREADABLE:%s" % type(exc).__name__
        if res_why:
            return out("REFUSED:UNRELATED_RESIDUAL:%s" % res_why)
        bk = getattr(self, "_step_book", None)
        bk = dict(bk) if isinstance(bk, Mapping) else None
        age = _dec((bk or {}).get("age_s"))
        tr["book_age_s"] = float(age) if age is not None and ZERO <= age <= D(str(TAKER_BOOK_MAX_AGE_S)) else None
        if tr["book_age_s"] is None:
            return out("REFUSED:BOOK_STALE")
        _b, _a = _dec(bk.get("bid")), _dec(bk.get("ask"))
        if (_b is None or _a is None or not ZERO < _b < _a < D("1")
                or _dec(bk.get("ask_shares")) is None
                or _dec(bk.get("bid_shares")) is None):
            return out("REFUSED:BOOK_UNREADABLE_ONE_SIDE")
        if first_check_active():
            # Decided BEFORE anything is withdrawn: a crossing that cannot be
            # sent must not cost the resting missing-side leg its place (and
            # a chronological send to put it back).
            bk, _cbw = first_check_crossing_book(bk)
            if _cbw:
                tr["book_age_s"] = None
                if _cbw == "BOOK_STALE_FOR_MARKET":
                    tr["first_check_closed"] = self._first_check_close(market, _cbw, t)
                return out("REFUSED:%s" % _cbw)
            age = _dec(bk.get("age_s"))
            tr["book_age_s"] = float(age)
            tr["market_book_age_s"] = str(bk.get("market_book_age_s"))
            # Named here, once. Left to the pricing loop this refusal was
            # reported as the smallest clip's PAIR_ABOVE_CEILING_ALL_IN.
            _ffw = first_check_fee_fault(bk)
            if _ffw:
                tr["first_check_closed"] = self._first_check_close(market, _ffw, t)
                return out("REFUSED:%s" % _ffw)
        self._mh_stamp(market, t)
        _ft = [_dec(r.get("mh_first_fill_t")) for _c, r in rows
               if r.get("side") == h and (_dec(r.get("filled_qty")) or ZERO) > 0
               and r.get("mh_first_fill_t") is not None]
        elapsed = (t - min(_ft)) if _ft else None
        # A first fill seen at 16.97 is stamped 17.0 for the ledger.
        # Honor a zero wait on that same observation without rounding
        # the actual clock, book age, or any deadline.
        if (first_check_active() and elapsed is not None and elapsed < ZERO
                and min(_ft) == D(t).quantize(D("0.1"))):
            elapsed = ZERO
        _rpx = [_dec(r.get("price")) for _c, r in light_rest
                if _dec(r.get("price")) is not None]
        if mcfg.get("seed_open_recovery"):
            _rpx = [x for x in (_dec(r.get("ww_ref_bid")) for c_, r in rows
                                if c_ in opening and r.get("side") == lt)
                    if x is not None]
        #: PATIENT MAKER / MOVE FROM FILL (default off: `_tcfg` is `mcfg`
        #: and `_rpx` untouched). The wait replaces fb_wait_s; the move is
        #: measured from the missing side's best bid at the first fill, or
        #: not at all. Every cost check, cap and limit below is unchanged.
        _pw, _mff = MH.open_patient_wait_s(), MH.open_move_from_fill_on()
        _tcfg = mcfg
        if _pw is not None or _mff:
            _fr = self._open_fill_ref(market) or {}
            _frb = _fr.get("bid") if _fr.get("light") == lt else None
            _tcfg, _rpx = MH.patient_trigger_inputs(
                mcfg, _rpx, wait_s=_pw, move_from_fill=_mff,
                fill_ref_bid=_frb)
            tr["patient"] = {
                "wait_s": _pw, "move_from_fill": _mff,
                "fill_ref_bid": None if _frb is None else _s(_frb),
                "fill_seen_t": (None if _fr.get("t") is None
                                else _s(_fr["t"]))}
        trig, tdoc = MH.fallback_trigger(
            cfg=_tcfg, book=bk, light=lt, elapsed_s=elapsed, resting_px=_rpx)
        if (mcfg.get("open_states") and not trig
                and _pw is None and not _mff
                and not mcfg.get("seed_open_recovery")):
            #: RAPID RECOVERY: evaluated on the confirmed opening fill itself
            trig = True
            tdoc = dict(tdoc, by_rapid=True)
        if not trig and WW.wholepos_surplus_on():
            #: FIRST-FILL TAKER (S03; WHOLEPOS_SURPLUS params `ff_taker`=1,
            #: default 0, invalid params -> off). Opens the trigger ONLY, and
            #: only inside this already-authorized open-taker fallback (its
            #: owner switch is the permission scope). WW.first_fill_taker
            #: gates it on the existing 0.08/ct fee and 0.04 allowance and
            #: the pair ceiling; every cost, loss-room, reservation and
            #: cancel check below still applies unchanged.
            _inv = self.inventory(market)
            _fq = {s_: _dec(str(_inv[s_]["qty"])) or ZERO for s_ in ("UP", "DOWN")}
            _fc = {s_: _dec(str(_inv[s_]["cost"])) or ZERO for s_ in ("UP", "DOWN")}
            _fo, _fd = WW.first_fill_taker(side=lt, qty=_fq, cost=_fc, book=bk,
                                           q=_fq["DOWN" if lt == "UP" else "UP"])
            tr["first_fill_taker"] = _fd
            if _fo is not None:
                trig = True
                tdoc = dict(tdoc, by_first_fill_taker=True)
        _er = MH.early_recovery_cfg() if _pw is None else None
        if not trig and MH.early_trigger(_er, elapsed, tdoc.get("moved_ticks")):
            #: EARLY RECOVERY (default off): opens the trigger only; every
            #: cost, risk, reservation and cancel check below is unchanged
            trig = True
            tdoc = dict(tdoc, by_early=True, early_delay_s=_er["delay_s"],
                        early_move_ticks=_er["move_ticks"])
        _pv = MH.pivot_trigger_on() and _pw is None
        if not trig and MH.pivot_trigger(_pv, tdoc.get("moved_ticks")):
            #: WIN-WIN PIVOT (default off): opens the trigger only; every
            #: cost, risk, reservation and cancel check below is unchanged
            trig = True
            tdoc = dict(tdoc, by_pivot=True)
        if _er is not None:
            #: EXECUTION PATH (log only): first fill (window s, as
            #: reconciled), this step, decision wall time; cancel stamps
            #: below; send in `attempt`; ack / venue fill by reconciliation
            tr["er_path"] = {
                "fill_t_s": _s(min(_ft)) if _ft else None,
                "step_t_s": _s(t), "elapsed_s": None if elapsed is None
                else _s(elapsed),
                "decision_unix": round(dt.datetime.now(
                    dt.timezone.utc).timestamp(), 3)}
        ev: Dict[str, Any] = dict(tdoc, heavy=h, light=lt,
                                  gap=_s(q[h] - q[lt]),
                                  heavy_avg=_s(inv[h]["cost"] / q[h]),
                                  book={k: str(bk.get(k)) for k in (
                                      "bid", "ask", "bid_shares",
                                      "ask_shares", "age_s")})
        tr["eval"] = ev
        lims = self._winwin_limits()
        bl = WW.bound_limits(lims)
        room = min(bl["window_loss_usd"], bl["unmatched_usd"])
        lr = _dec(loss_room_usd)
        if lr is not None:
            room = min(room, lr)
        coef = TO.fee_coef(bk, taker_fee_coef_floor(), mcfg["fee_coef_floor"])
        self._fee_check_coef = coef
        tr["fee_coef"] = str(coef)
        tr["fee_coef_market"] = (None if bk.get("fee_coefficient") is None
                                 else str(bk.get("fee_coefficient")))
        fcfg = MH.fallback_cfg_for(mcfg)
        skip = {c_ for c_, _r in wd_rest}
        # Preview only for the first scaled seed recovery. No new trigger
        # or grant. A smaller order still requires fresh post-cancel pricing.
        fee_preview = None
        if (os.environ.get(OPEN_FEE_FIT_ENV) == "ON" and not fb
                and mcfg.get("seed_open_recovery") and resv_gross_loss_split_on()
                and self.size_scaled() and TO.partial_recovery_on()
                and q[lt] == ZERO and ZERO < q[h] <= D("0.50")):
            fee_preview = {}

        def risk_ok(legs: List[Any]) -> Tuple[bool, Any]:
            if first_check_active():
                for _, n, px, _fee in legs:
                    why = first_check_order_fault(bk, px, n, True)
                    if why:
                        return False, why
            #: on every outstanding order EXCEPT the light-side ones this
            #: fallback withdraws (confirmed terminal before any POST)
            st2 = self._profit_lock_state(market)
            if not st2.get("ok"):
                return False, "STATE:%s" % (st2.get("detail") or {}).get("why")
            keepp = list(st2["pending"])
            for c_ in skip:
                r_ = self._ledger["orders"].get(c_) or {}
                if r_.get("state") not in OPEN:
                    continue
                k_ = (r_.get("side"), (_dec(r_.get("qty")) or ZERO)
                      - (_dec(r_.get("filled_qty")) or ZERO),
                      _dec(r_.get("price")))
                for i_, p_ in enumerate(keepp):
                    if tuple(p_[:3]) == k_:
                        del keepp[i_]
                        break
            live_after = len(self.live_orders()) - len(
                [c_ for c_ in skip if (self._ledger["orders"].get(c_) or {})
                 .get("state") in OPEN])
            if live_after + len(legs) > self.max_live_orders:
                return False, "SLOT_BOUND"
            rk = WW.subset_risk(st2["qty"], st2["cost"],
                                keepp + list(legs), lims)
            if not rk["ok"]:
                return False, {"breach": rk["breach"], "worst": rk["worst"]}
            ex_: Dict[str, Any] = {}
            cap_, why_ = self._reservation_cap(market, now, ex_)
            if why_ is not None:
                return False, "SHARED_RESERVATION:%s" % why_[0]
            if self.size_scaled():
                f_ = self._scaled_loss_fault(
                    market, [(l_[0], l_[1], l_[2]) for l_ in legs], now, ex_,
                    fee_preview=fee_preview)
                if f_ is not None:
                    return False, f_[0]
            agg = RESV.aggregate()
            if not agg.get("ok"):
                return False, "SHARED_RESERVATION_UNREADABLE"
            add = sum((l_[1] * l_[2] for l_ in legs), ZERO)
            _lf = self._resv_legs_fee(legs)
            if _lf is None:
                return False, "RESERVATION_FEE_UNREADABLE"
            if _lf:
                add += _lf
            tot_ = self._resv_replacing_total(agg["usd"], add, skip)
            if tot_ is None:
                return False, "SHARED_RESERVATION_UNREADABLE"
            if tot_ > self._recovery_gross_cap(cap_, now):
                return False, "SHARED_RESERVATION_ROOM"
            return True, None

        _vr_box: List[Dict[str, Any]] = [{}]

        def price(protect_pct: int = 0, *, fee_limit=None) -> Dict[str, Any]:
            inv_ = self.inventory(market)
            qq = {s_: inv_[s_]["qty"] for s_ in C.SIDES}
            st0 = self._profit_lock_state(market)
            if not st0.get("ok"):
                return {"ok": False, "why": "STATE"}
            gap = (qq[h] - qq[lt]).quantize(CENT, rounding=ROUND_DOWN)
            if gap < MIN_QTY:
                return {"ok": False, "why": "NO_GAP"}
            # Include every booked opening commission in the average paid,
            # including commissions newly observed during a cancellation.
            basis = st0["cost"][h] if first_check_active() else inv_[h]["cost"]
            # Never price new or prior attempts below the booked fee floor.
            _vrkw = ({"venue_rounding": True}
                     if mcfg.get("seed_open_recovery") and os.environ.get(
                         WW_OPEN_TAKER_FEE_ROUNDING_ENV) == "VENUE" else {})
            _floor = bool(_vrkw) and taker_fee_booking_floor_on()
            if _floor:
                _vrkw = {}
            _vr = bool(_vrkw)
            _vr_box[0] = _vrkw
            if self.size_scaled() and TO.partial_recovery_on():
                #: PARTIAL RECOVERY (size-scaled stage only): the largest
                #: quantity whose MARGINAL pair passes, against the opening's
                #: cumulative recovery allowance (never reset)
                _ha = basis / qq[h]
                _sp = self._recovery_spent(
                    market, lt, _ha, coef, _vr,
                    (TAKER_OPEN_COMPLETE_REASON,), skip)
                if _sp["spent_usd"] is None:
                    return {"ok": False, "why": "RECOVERY_SPENT_UNREADABLE"}
                if protect_pct:
                    # This extra decision is restricted to the original seed
                    # and the existing bounded partial planner. Never count
                    # working shares twice or enlarge an existing order.
                    allowance = TO.per_contract_loss()
                    if (not isinstance(allowance, D) or not ZERO < allowance <= D("0.08")
                            or fcfg["max_open_loss_usd"] > D("0.04")
                            or _sp["working_light_qty"] != ZERO):
                        return {"ok": False, "why": "PROTECTION_LIMITS"}
                    original_gap = gap
                    gap = (gap * protect_pct / 100).quantize(CENT, rounding=ROUND_DOWN)
                    if gap < self._mh_min_qty():
                        return {"ok": False, "why": "PROTECTION_BELOW_MIN"}
                    if original_gap - gap < self._mh_min_qty():
                        return {"ok": False, "why": "PROTECTION_REMAINDER_BELOW_MIN"}

                checked = False

                def fee_risk(legs):
                    # Scan fees in memory. A change in risk during the one
                    # fresh check must not start a loop of expensive reads.
                    nonlocal checked
                    (_, qty, px, _), = legs
                    if gap - qty < self._mh_min_qty():
                        return False, "FEE_FIT_REMAINDER_BELOW_MIN"
                    fee = self._resv_fee(qty, px, False)
                    if fee is None or fee > fee_limit:
                        return False, "RESERVATION_FEE_ROOM"
                    if checked:
                        return False, "RESERVATION_RISK_CHANGED"
                    checked = True
                    return risk_ok(legs)

                priced = TO.plan_light_partial(
                    book=bk, cfg=fcfg, light=lt, gap=gap, heavy_avg=_ha,
                    room_usd=room, coef=coef,
                    slip_ticks=taker_slippage_ticks(),
                    haircut=TAKER_DEPTH_HAIRCUT,
                    min_qty=self._mh_min_qty() if protect_pct or fee_limit is not None else MIN_QTY,
                    risk_ok=fee_risk if fee_limit is not None else risk_ok, spent_usd=_sp["spent_usd"],
                    working_light_qty=_sp["working_light_qty"],
                    clip_booking_slip=_floor and not protect_pct and fee_limit is None,
                    **_vrkw)
                if first_check_active() and priced.get("ok"):
                    # The submitted quantity can pass the fee ceiling while
                    # a smaller execution rounds to a higher cost per share.
                    # For a straight, the venue caps cumulative commission
                    # at the nearest cent on the exact fee (docs.polymarket.us/fees).
                    # That is at most twice the exact fee. Since p*(1-p)
                    # is at most 1/4, coefficient/2 bounds every fraction
                    # of the order, including price improvement and splits.
                    # Keep the conservative full-order checks above intact.
                    if _ha + D(priced["limit"]) - D(1) + coef / 2 > D(".08"):
                        return {"ok": False, "why": "FIRST_CHECK_PARTIAL_FEE",
                                "heavy_avg": str(_ha), "limit": priced["limit"],
                                "partial_fee_bound_per_contract": str(coef / 2)}
                if protect_pct and priced.get("ok"):
                    # Do not burn the sole attempt on a silently downsized
                    # clip. Recalculate after fills before comparing sizes.
                    if _dec(priced.get("qty")) != gap:
                        return {"ok": False, "why": "PROTECTION_TARGET_UNAVAILABLE",
                                "target_qty": str(gap), "available_qty": priced.get("qty")}
                    priced["maker_residual_if_filled"] = str(original_gap - gap)
                    priced["taker_attempts_after_send"] = mcfg["fallback_retries"] - attempts
                return priced
            if protect_pct:
                return {"ok": False, "why": "PROTECTION_NEEDS_PARTIAL_PLANNER"}
            return TO.plan_light(
                book=bk, cfg=fcfg, light=lt, gap=gap,
                heavy_avg=basis / qq[h],
                held_cost_usd=st0["cost"][C.UP] + st0["cost"][C.DOWN],
                matched_after=qq[h], room_usd=room, coef=coef,
                slip_ticks=taker_slippage_ticks(),
                haircut=TAKER_DEPTH_HAIRCUT, risk_ok=risk_ok,
                **_vrkw)

        def price_inv() -> Dict[str, Any]:
            #: INVENTORY RECOVERY (L5_BTC5M_INV_RECOVERY=ON; default off:
            #: exactly `price`). A per-pair loss refusal is re-sized on the
            #: WHOLE position (`TO.plan_light_wholepos`): every cap, the
            #: cumulative allowance and risk_ok still bind.
            p0 = price()
            if not inv_on or p0.get("ok") or p0.get("why") not in (
                    "LOSS_ABOVE_PER_CONTRACT", "LOSS_ABOVE_MAX"):
                return p0
            inv_ = self.inventory(market)
            qq = {s_: inv_[s_]["qty"] for s_ in C.SIDES}
            st0 = self._profit_lock_state(market)
            if not st0.get("ok") or qq[h] <= 0:
                return p0
            gap = (qq[h] - qq[lt]).quantize(CENT, rounding=ROUND_DOWN)
            _ha = inv_[h]["cost"] / qq[h]
            _vr2 = bool(_vr_box[0])
            _sp = self._recovery_spent(
                market, lt, _ha, coef, _vr2,
                (TAKER_OPEN_COMPLETE_REASON,), skip)
            if _sp["spent_usd"] is None:
                return p0
            p1 = TO.plan_light_wholepos(**_vr_box[0],
                book=bk, cfg=fcfg, light=lt, gap=gap, qty=st0["qty"],
                cost=st0["cost"], heavy_avg=_ha, room_usd=room, coef=coef,
                slip_ticks=taker_slippage_ticks(),
                haircut=TAKER_DEPTH_HAIRCUT, min_qty=MIN_QTY,
                risk_ok=risk_ok, spent_usd=_sp["spent_usd"],
                working_light_qty=_sp["working_light_qty"],
                pending=[(p_[0], p_[1], p_[2]) for p_ in st0.get("pending") or []
                         if p_[0] != lt])
            return p1 if p1.get("ok") else dict(p0, whole_position=p1.get("why"))

        inv_on = MH.inv_recovery_on()
        plan = price_inv()
        if inv_on and not trig and plan.get("ok"):
            _pcl = TO.per_contract_loss()
            _it, _idoc = MH.inventory_trigger(
                plan=plan, heavy_avg=inv[h]["cost"] / q[h],
                resting_px=[x for x in _rpx if x is not None],
                hist=self._inv_light_hist(market, lt), t_s=t,
                deadline_s=(tr.get("deadline_s")
                            or mcfg["fallback_deadline_s"]),
                kappa=MH.inv_recovery_kappa(),
                gate_ceiling=min(
                    D(str(fcfg.get("pair_ceiling_all_in") or "1.15")),
                    D("1") + (_pcl if _pcl not in (None, TO.INVALID)
                              else D("1"))))
            ev["inventory_trigger"] = _idoc
            if _it:
                trig = True
                ev["by_inventory"] = True
        _lk = MH.lockin_trigger_max_loss()
        if _lk is not None and not trig:
            #: LOCK-IN TRIGGER (L5_BTC5M_FB_LOCKIN_TRIGGER; default off):
            #: opens the trigger only, on the plan already priced and
            #: passed above; every check below is unchanged
            _lt, _ldoc = MH.lockin_trigger(_lk, plan)
            ev["lockin_trigger"] = _ldoc
            if _lt:
                trig = True
                ev["by_lockin"] = True
        # Optional B0K early completion. Retain the existing break-even
        # trigger, 30 s wait and 20-tick move trigger. No grant or cap changes.
        if (not trig and os.getenv(FB_TIMED_LOCKIN_ENV) == "ON"
                and STRATEGY == ORIGIN.BTC5M and not fb and not inv_on and not _comb
                and mcfg.get("seed_open_recovery") and _pw == mcfg["fb_wait_s"] == 30
                and _mff and ZERO < (_dec(_frb) or ZERO) < 1 and _lk == ZERO
                and mcfg["fb_move_ticks"] == 20 and taker_slippage_ticks() == 0
                and self.size_scaled() and resv_gross_loss_split_on() and TO.partial_recovery_on()
                and q[lt] == ZERO and q[h] == D("0.50")
                and not any(r.get("side") == h and r.get("state") in OPEN for _, r in rows)):
            # Exact first observed fill time, before the tenths rounding
            # used by the normal wait. Both clocks must be consistent.
            seen = _dec(_fr.get("t"))
            checked = self._now()
            if (seen is not None and elapsed is not None and ZERO <= seen <= t
                    and abs(t - seen - elapsed) <= D("0.05")
                    and now is not None and checked is not None and checked >= now
                    and age + D(str((checked - now).total_seconds())) <= D(str(TAKER_BOOK_MAX_AGE_S))
                    and _timed_lockin_ok(plan, bk, lt, t - seen)):
                trig = True
                timed_limit = _dec(plan["limit"])
                ev["by_timed_lockin"] = True
                ev["timed_elapsed_s"] = str(t - seen)
        # Additional Patient trigger only, evaluated again on fresh data
        # after withdrawal. No pre-pair adds or partially resting heavy leg.
        if (not trig and os.environ.get(REBOUND_ENV) == "ON" and not fb
                and mcfg.get("open_states") and _pw == 30 and _mff
                and _frb is not None and ZERO < _frb < 1
                and mcfg.get("seed_open_recovery") and not inv_on
                and resv_gross_loss_split_on() and self.size_scaled()
                and TO.partial_recovery_on() and q[lt] == ZERO
                and not any(r.get("side") == h and r.get("state") in OPEN
                            for _, r in rows)
                and rebound_ok(plan, elapsed, tdoc.get("moved_ticks"), bk.get("age_s"))):
            trig = True
            ev["by_rebound"] = True
        # A durable prior fallback row consumes this experiment even after
        # a no-fill or restart. Normal recovery keeps its original priority.
        protect_pct = 0
        mode = os.environ.get(FB_PROTECT_PCT_ENV)
        if (mode in ("25", "50", "75") and not trig and not inv_on and not fb
                and mcfg.get("seed_open_recovery") and self.size_scaled()
                and resv_gross_loss_split_on() and TO.partial_recovery_on()
                and q[lt] == ZERO and elapsed is not None
                # _mh_stamp rounds to tenths. A first observation at 16.97
                # stores 17.0. Do not shift any deadline or normal timer.
                and (elapsed >= ZERO or min(_ft) == D(t).quantize(D("0.1")))
                and _dec(bk.get("age_s")) is not None and plan.get("ok")):
            candidate = price(int(mode))
            ev["partial_protection"] = {"pct": mode, "why": candidate.get("why")}
            if candidate.get("ok"):
                protect_pct = int(mode)
                plan = candidate
                trig = True
                ev["by_partial_protection"] = True
        tr["plan"] = {k: v for k, v in plan.items() if k != "legs"}
        ev["cost_ok"] = bool(plan.get("ok"))
        ev["trigger"] = trig
        ev["verdict"] = ("CROSS" if plan.get("ok") and trig else
                         "WAIT_TRIGGER" if plan.get("ok") else
                         "NO_CROSS:%s" % plan.get("why"))
        if not trig:
            return out("WAITING_MAKER")
        if not plan.get("ok"):
            #: re-evaluated every step until the deadline; meanwhile the
            #: light side is left to maker completion
            return out("NO_CROSS:%s" % plan.get("why"))
        fit_seed = (fee_preview is not None and not protect_pct and not inv_on
                    and not ev.get("by_rebound") and not ev.get("by_first_fill_taker")
                    and plan.get("partial"))
        if (fit_seed and wd_rest and fee_preview.get("available") is not None
                and fee_preview["available"] < CENT):
            # No possible crossing fee fits. Leave the maker to normal management.
            return out("REFUSED:FEE_ROOM")
        #: FRESH QUOTE (default off: `_fq` False, `_ac` "AFTER_CANCEL" and
        #: everything below is unchanged). On, or for a zero-fill retry, the
        #: re-read and every re-check of the withdrawal path below also run
        #: when there is nothing to withdraw; `_place` is reached only on a
        #: plan priced on that re-read. Unsupported mode: nothing crosses.
        _fq = bool(mcfg.get("seed_open_recovery")) and (
            _zr or os.environ.get(WW_OPEN_TAKER_FRESH_ENV) == "ON")
        if _fq and not (resv_gross_loss_split_on() and self.size_scaled()
                        and taker_slippage_ticks() == 0):
            return out("REFUSED:FRESH_QUOTE:UNSUPPORTED_MODE")
        _ac = "AFTER_CANCEL" if wd_rest or not _fq else "FRESH_QUOTE"
        if _fq:
            tr["fresh_quote"] = _ac
        if wd_rest or _fq:
            #: WITHDRAW FIRST, by exact id; cross only on confirmed terminal
            n_fill = len(report["fills"])
            cs = {}
            if "er_path" in tr:
                tr["er_path"]["cancel_req_unix"] = round(dt.datetime.now(
                    dt.timezone.utc).timestamp(), 3)
            for c_, _r in wd_rest:
                res = self._cancel(c_, now, report["fills"])
                if res.get("refused"):
                    report["refused"].append(
                        {"order": {"op": "CANCEL", "id": c_},
                         "reason": res["refused"]})
                    cs[c_] = "REFUSED:%s" % res["refused"]
                else:
                    report["cancelled"].append(res)
                    cs[c_] = ("CONFIRMED_TERMINAL" if res.get("terminal")
                              else "PENDING")
                    if (cs[c_] == "PENDING" and MH.fb_fast_confirm_on()
                            and not res.get("read_error")):
                        #: FAST CANCEL CONFIRM (default off): ONE more
                        #: exact-id read of this order, no more. Only the
                        #: venue's terminal word confirms; anything else
                        #: stays PENDING and nothing crosses this step.
                        r2 = self._read(c_, report["fills"])
                        tr.setdefault("light_cancel_second_read", {})[c_] = \
                            bool(r2.get("terminal"))
                        if r2.get("ok") and r2.get("terminal"):
                            cs[c_] = "CONFIRMED_TERMINAL"
            tr["light_cancel"] = cs
            if "er_path" in tr:
                tr["er_path"]["cancel_done_unix"] = round(dt.datetime.now(
                    dt.timezone.utc).timestamp(), 3)
            self._refresh_halt()
            self._save_or_halt()
            if any(v != "CONFIRMED_TERMINAL" for v in cs.values()):
                return out("CANCEL_PENDING", hold=True)
            if len(report["fills"]) != n_fill:
                #: a fill raced the withdrawal: the gap is re-sized below
                tr["raced_fill"] = True
            rechecked_plan = None
            if resv_gross_loss_split_on() and self.size_scaled():
                #: GROSS/LOSS SPLIT: reconcile the withdrawn orders' final
                #: fills, re-sync, RE-READ the book and rerun every check
                #: on it (residual, fee coefficient, trigger; then pricing,
                #: risk and reservation in `price`, and all of `_place`)
                why_, nb_ = self._resv_after_withdraw(
                    market, [c_ for c_, _r in wd_rest], report, tr)
                if why_ is not None:
                    tr["after_withdraw_refusal"] = why_
                    return out("CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP"
                               if _ac == "AFTER_CANCEL" else
                               "REFUSED:FRESH_QUOTE:%s" % why_, hold=True)
                bk = nb_
                coef = TO.fee_coef(bk, taker_fee_coef_floor(),
                                   mcfg["fee_coef_floor"])
                self._fee_check_coef = coef
                tr["fee_coef_after_withdraw"] = str(coef)
                try:
                    res_why = self._taker_open_residual(
                        market,
                        own_expired_ok=bool(mcfg.get("seed_open_recovery")))
                except Exception as exc:                       # noqa: BLE001
                    res_why = "UNREADABLE:%s" % type(exc).__name__
                if res_why:
                    return out("REFUSED_%s:UNRELATED_RESIDUAL:%s"
                               % (_ac, res_why))
                trig2, _td2 = MH.fallback_trigger(
                    cfg=_tcfg, book=bk, light=lt, elapsed_s=elapsed,
                    resting_px=_rpx)
                if (mcfg.get("open_states") and not trig2
                        and _pw is None and not _mff
                        and not mcfg.get("seed_open_recovery")):
                    trig2 = True
                if not trig2 and MH.early_trigger(_er, elapsed,
                                                  _td2.get("moved_ticks")):
                    trig2 = True
                if not trig2 and MH.pivot_trigger(_pv, _td2.get("moved_ticks")):
                    trig2 = True
                if not trig2 and tdoc.get("by_first_fill_taker"):
                    #: FIRST-FILL TAKER: re-judged on the post-withdraw state
                    #: (a racing fill re-sizes the gap or ends the one-leg case)
                    _inv2 = self.inventory(market)
                    _q2 = {s_: _dec(str(_inv2[s_]["qty"])) or ZERO for s_ in ("UP", "DOWN")}
                    _c2 = {s_: _dec(str(_inv2[s_]["cost"])) or ZERO for s_ in ("UP", "DOWN")}
                    _fo2, _fd2 = WW.first_fill_taker(side=lt, qty=_q2, cost=_c2, book=bk,
                                                     q=_q2["DOWN" if lt == "UP" else "UP"])
                    tr["first_fill_taker_after_withdraw"] = _fd2
                    trig2 = _fo2 is not None
                if ev.get("by_timed_lockin"):
                    # A race, missing depth, or deterioration invalidates
                    # this early quote even when the ordinary move now fires.
                    rechecked_plan = price()
                    trig2 = (not tr.get("raced_fill")
                             and _timed_lockin_ok(rechecked_plan, bk, lt, t - seen,
                                                  ceiling=timed_limit))
                    tr["timed_lockin_after_withdraw"] = {
                        "ok": trig2, "limit": rechecked_plan.get("limit"),
                        "loss": rechecked_plan.get("marginal_loss_usd"),
                        "why": rechecked_plan.get("why")}
                if ev.get("by_rebound"):
                    rechecked_plan = price()
                    trig2 = rebound_ok(rechecked_plan, elapsed,
                                       _td2.get("moved_ticks"), bk.get("age_s"))
                    tr["rebound_after_withdraw"] = dict(
                        ok=trig2, why=rechecked_plan.get("why"),
                        moved_ticks=_td2.get("moved_ticks"))
                if not trig2 and ev.get("by_inventory"):
                    #: INVENTORY RECOVERY: its decision stands; the re-priced
                    #: plan below passes every check again
                    trig2 = True
                # Only revisit a lock-in that actually initiated this cancel.
                # The exact-order reconciliation above can shrink or close
                # the gap. Never carry the earlier price or quantity forward.
                if (not trig2 and ev.get("by_lockin") and not inv_on
                        and mcfg.get("seed_open_recovery") and TO.partial_recovery_on()
                        and os.environ.get(FB_LOCKIN_RECHECK_ENV) == "ON"):
                    age2 = _dec(bk.get("age_s"))
                    if age2 is None or not ZERO <= age2 <= D(str(TAKER_BOOK_MAX_AGE_S)):
                        return out("REFUSED_%s:BOOK_STALE" % _ac, hold=True)
                    rechecked_plan = price()
                    trig2, detail = MH.lockin_trigger(_lk, rechecked_plan)
                    # loss_per_contract is rounded for display. Require the
                    # exact fee-inclusive charge to meet the threshold too.
                    if trig2:
                        loss2 = _dec(rechecked_plan.get("marginal_loss_usd"))
                        qty2 = _dec(rechecked_plan.get("qty"))
                        if (loss2 is None or qty2 is None or qty2 <= ZERO
                                or _lk is None or loss2 > _lk * qty2):
                            trig2 = False
                            detail = dict(detail, why="EXACT_LOCKIN_NOT_MET")
                    tr["lockin_after_withdraw"] = dict(
                        detail, plan_reason=rechecked_plan.get("why"),
                        remaining_qty=rechecked_plan.get("qty"))
                if protect_pct:
                    # A move during cancel must never promote a fractional
                    # decision to a full cross. Recompute on actual inventory.
                    if _dec(bk.get("age_s")) is None:
                        return out("REFUSED_%s:BOOK_STALE" % _ac, hold=True)
                    rechecked_plan = price(protect_pct)
                    trig2 = bool(rechecked_plan.get("ok"))
                    tr["protection_after_withdraw"] = {
                        "qty": rechecked_plan.get("qty"),
                        "why": rechecked_plan.get("why")}
                tr["trigger_after_withdraw"] = bool(trig2)
                if not trig2:
                    return out("HANDED_OVER_%s:TRIGGER_LAPSED" % _ac)
            elif protect_pct or not self._resv_sync_after_withdraw(tr):
                return out("CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP", hold=True)
            plan = rechecked_plan if rechecked_plan is not None else price_inv()
            tr["plan"] = {k: v for k, v in plan.items() if k != "legs"}
            if not plan.get("ok"):
                return out("HANDED_OVER_%s:%s" % (_ac, plan.get("why")))
        if ev.get("by_timed_lockin") and not _timed_lockin_ok(
                plan, bk, lt, t - seen, ceiling=timed_limit):
            return out("REFUSED:TIMED_LOCKIN_CHANGED", hold=True)
        if (fit_seed and not tr.get("raced_fill") and plan.get("partial")
                and self.inventory(market)[lt]["qty"] == ZERO
                and not any(r.get("market") == market and r.get("state") in OPEN
                            for r in self._ledger["orders"].values())):
            # With no working orders and only the heavy leg filled, a buy
            # up to the gap leaves worst loss unchanged before fees. Never
            # credit a hypothetical fill. _place still checks under lock.
            (_, requested, limit, _), = plan["legs"]
            fee = self._resv_fee(requested, limit, False)
            available = fee_preview.get("available")
            if fee is None or available is None:
                return out("REFUSED:FEE_ROOM_UNREADABLE", hold=True)
            if fee > available:
                if ev.get("by_timed_lockin"):
                    return out("REFUSED:FEE_ROOM", hold=True)
                tr["fee_fit"] = {"requested": _s(requested), "required_usd": _s(fee),
                                 "available_usd": _s(available)}
                allowance = TO.per_contract_loss()
                if (available < CENT or coef > max(D("0.11"), taker_fee_coef_floor() or ZERO)
                        or not isinstance(allowance, D)
                        or not ZERO < allowance <= D("0.08")
                        or fcfg["max_open_loss_usd"] > D("0.04")):
                    return out("REFUSED:FEE_ROOM")
                smaller = price(fee_limit=available)
                if not smaller.get("ok"):
                    return out("REFUSED:FEE_FIT:%s" % smaller.get("why"))
                (sd, qty, px, _), = smaller["legs"]
                new_fee = self._resv_fee(qty, px, False)
                if (sd != lt or px > limit or not ZERO < qty < requested
                        or new_fee is None or fee_preview.get("available") is None
                        or new_fee > fee_preview["available"]):
                    return out("REFUSED:FEE_FIT_CHANGED", hold=True)
                if ev.get("by_lockin"):
                    loss = _dec(smaller.get("marginal_loss_usd"))
                    if (_lk is None or loss is None or loss > _lk * qty
                            or not MH.lockin_trigger(_lk, smaller)[0]):
                        return out("REFUSED:FEE_FIT_LOCKIN")
                plan = smaller
                tr["fee_fit"]["selected"] = _s(qty)
                tr["plan"] = {k: v for k, v in plan.items() if k != "legs"}
        # A partial maker fill during withdrawal changes the position
        # into two-sided inventory. Only makers may manage that residual.
        if (os.getenv(POSITION_CYCLE_ENV) == "ON" and os.getenv(WW_OPEN_TAKER_WAIT_ENV) == "0"
                and self.inventory(market)[lt]["qty"] != ZERO):
            return out("NO_EMPTY_LEG_TO_COVER", hold=True)
        recovery_age = _dec(bk.get("age_s"))
        if ev.get("by_rebound") or tr.get("fee_fit"):
            fresh_now = self._now()
            ws = HX.slug_window_start(market)
            if (fresh_now is None or ws is None or now is None or fresh_now < now
                    or not ZERO <= D(str((fresh_now - ws).total_seconds())) <= _dl
                    or not self._taker_open_granted(fresh_now)):
                return out("REFUSED:FEE_FIT_TIME_OR_GRANT" if tr.get("fee_fit")
                           else "REFUSED:REBOUND_TIME_OR_GRANT", hold=True)
            # Conservatively charge the entire decision delay even if a
            # withdrawal refreshed the quote. Preserve its age through the
            # reservation, ledger write and the final post-preview check.
            age_s = _dec(bk.get("age_s"))
            lag = D(str((fresh_now - now).total_seconds()))
            if age_s is None or age_s < ZERO or age_s + lag > D(str(TAKER_BOOK_MAX_AGE_S)):
                return out("REFUSED:FEE_FIT_STALE" if tr.get("fee_fit")
                           else "REFUSED:REBOUND_STALE", hold=True)
            recovery_age = age_s + lag
            now = fresh_now
        elif now is not None:
            # A confirmed withdrawal replaces the step snapshot. Only a
            # successful reread may restart the quote clock. Check before
            # claiming an attempt, then again at dispatch and after preview.
            origin = (_parse_utc(tr.get("reread_started_utc"))
                      if "book_after_withdraw" in tr else now)
            fresh_now = self._now()
            if origin is None or fresh_now is None or not now <= origin <= fresh_now:
                return out("REFUSED:RECOVERY_CLOCK", hold=True)
            lag = D(str((fresh_now - origin).total_seconds()))
            if recovery_age is None or not ZERO <= recovery_age <= D(str(TAKER_BOOK_MAX_AGE_S)) - lag:
                return out("REFUSED:RECOVERY_STALE", hold=True)
            if ev.get("by_timed_lockin"):
                decision_time = t + D(str((fresh_now - now).total_seconds()))
                if (decision_time - seen >= 30 or not self._taker_open_granted(fresh_now)):
                    return out("REFUSED:TIMED_LOCKIN_TIME_OR_GRANT", hold=True)
            recovery_age += lag
            now = fresh_now
        (s_, q_, lim, _fee), = plan["legs"]
        self._mh_fb_ctx = {"market": market,
                           "deadline_s": (_dl if mcfg.get("open_states")
                                          else mcfg["fallback_deadline_s"]),
                           "max_px": {s_: _dec(plan.get("cap_px")) or ZERO},
                           "legs": [(s_, lim, q_)],
                           "book_age_at_check_s": recovery_age}
        if ev.get("by_timed_lockin"):
            # Preserve the earlier of the existing deadline and this
            # decision's expiry through reservation and order preview.
            self._mh_fb_ctx["timed_until_s"] = seen + 30
            self._mh_fb_ctx["deadline_s"] = min(
                self._mh_fb_ctx["deadline_s"], seen + 30)
        keys0 = set(self._ledger["orders"])
        nref = len(report["refused"])
        t_send = dt.datetime.now(dt.timezone.utc).timestamp()
        try:
            self._place(market, {
                "op": "PLACE", "side": s_, "price": lim, "qty": q_,
                "post_only": False, "intent": "BUY",
                "reason": TAKER_OPEN_COMPLETE_REASON,
                "slot": 6 if s_ == C.UP else 7}, now, report)
        finally:
            self._mh_fb_ctx = None
        new = sorted(c_ for c_ in set(self._ledger["orders"]) - keys0
                     if self._ledger["orders"][c_].get("market") == market)
        if not new or not self._ledger["orders"][new[0]].get(
                "venue_order_id"):
            why = (report["refused"][nref].get("reason")
                   if len(report["refused"]) > nref else "NOT_SENT")
            for c_ in new:
                self._ledger["orders"][c_]["mh_fallback"] = {
                    "attempt": attempts + 1}
            self._save_or_halt()
            return out("REFUSED:LEG_NOT_ADMITTED:%s" % why,
                       hold=any(self._ledger["orders"][c_].get("state")
                                in OPEN for c_ in new))
        for c_ in new:
            self._ledger["orders"][c_]["mh_fallback"] = {
                "attempt": attempts + 1, "gap": _s(q_), "limit": _s(lim)}
        self._save_or_halt()
        legs = self._taker_open_settle(new, now, report)
        r = self._ledger["orders"][new[0]]
        got = _dec(r.get("filled_qty")) or ZERO
        oc = ("FILLED" if got >= q_ else "PARTIAL" if got > 0 else "NONE")
        tr["attempt"] = {"n": attempts + 1, "side": s_, "qty": _s(q_),
                         "limit": _s(lim), "t_send_unix": round(t_send, 3),
                         "legs": legs}
        return out(oc, hold=any(self._ledger["orders"][c_].get("state")
                                in OPEN for c_ in new))

    # ------------------------------------- M's subsequent-cycle taker (OFF)

    def _mh_ct_counters(self, market: str) -> Dict[str, Any]:
        """What earlier TAKER_CYCLE_COMPLETE orders were charged at
        submission (worst case: limit and worst fee, filled or not), from
        the durable rows: this window's count and notional, and the whole
        ledger's notional and order loss."""
        out = {"window_orders": 0, "window_notional_usd": ZERO,
               "campaign_notional_usd": ZERO, "campaign_loss_usd": ZERO}
        for r in self._ledger["orders"].values():
            if r.get("reason") != MH_CYCLE_TAKER_REASON:
                continue
            meta = r.get("mh_cycle_taker") or {}
            n_ = _dec(meta.get("notional_usd"))
            l_ = _dec(meta.get("order_loss_usd"))
            if n_ is None or l_ is None:
                #: an unreadable charge is charged at the code maxima
                n_, l_ = D("5.00"), D("0.50")
            out["campaign_notional_usd"] += n_
            out["campaign_loss_usd"] += l_
            if r.get("market") == market:
                out["window_orders"] += 1
                out["window_notional_usd"] += n_
        return out

    def _mh_cycle_taker_place_fault(self, market: str,
                                    order: Mapping[str, Any],
                                    now: Optional[dt.datetime]
                                    ) -> Optional[str]:
        """Why a TAKER_CYCLE_COMPLETE crossing may not be sent, or None.

        GATE (in `_place`, before `_order_fault`): M on with valid params,
        its cycle-taker switch exactly YES, the envelope grants
        taker_allowed, this step's probe verdict is ok, NO other order of
        ours is open on that side in this market, and the order is
        exactly, single use, the leg `_mh_cycle_taker_step` priced this
        step, at or under its limit."""
        MH = _MH()
        mcfg = MH.config()
        if not MH.cycle_taker_on():
            return "MH_CYCLE_TAKER_DISABLED"
        if mcfg in (None, MH.INVALID):
            return "MH_PARAMS_INVALID"
        if not self._taker_open_granted(now):
            return "MH_CYCLE_TAKER_NO_ENVELOPE_GRANT"
        if not self._taker_open_probe_ok():
            return "MH_CYCLE_TAKER_PROBE_NOT_OK"
        if any(r.get("market") == market and r.get("side") == order.get("side")
               and r.get("state") in OPEN
               for r in self._ledger["orders"].values()):
            return "MH_CYCLE_TAKER_SIDE_ORDER_OPEN"
        ctx = getattr(self, "_mh_ct_ctx", None)
        if not isinstance(ctx, dict) or ctx.get("market") != market:
            return "MH_CYCLE_TAKER_NOT_PLANNED"
        key = (order.get("side"), _dec(order.get("price")),
               _dec(order.get("qty")))
        if key not in ctx["legs"]:
            return "MH_CYCLE_TAKER_NOT_PLANNED"
        mx = ctx["max_px"].get(order.get("side"))
        if mx is None or key[1] is None or key[1] > mx:
            return "MH_CYCLE_TAKER_ABOVE_LIMIT"
        ctx["legs"].remove(key)
        return None

    def _mh_cycle_taker_step(self, market: str, now: Optional[dt.datetime],
                             t_in_window_s: Any, report: Dict[str, Any]
                             ) -> Dict[str, Any]:
        """M's SUBSEQUENT-CYCLE TAKER FALLBACK (M on +
        L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK=YES; default OFF).

        Only after the opening phase (a fill of this market came from an
        order that is neither an opening leg nor the opening fallback).
        Prices one exposure-REDUCING limit BUY of the light side
        (`MH.cycle_taker_plan`: all-in pair incl. worst taker fee <=
        min(0.98, completion_ceiling), maker dwell and off-touch, slippage
        bound, worst-case payoff improvement, per-order / window / campaign
        limits, whole-set window risk). Sequence as the opening fallback:
        withdraw every resting light-side order of ours by exact id; only
        when every cancel is CONFIRMED terminal, re-price on the new state
        and send; read the leg by exact id and cancel any remainder (IOC-
        style). Every evaluation is logged; every refusal is tagged
        CT_REFUSED:<why>. `hold_maker` keeps the maker set step out of this
        step while a cancel or a remainder is in flight."""
        from src import l5_btc5m_winwin_seed as WW
        TO, MH = _TO(), _MH()
        mcfg = MH.config()
        tr: Dict[str, Any] = {"hold_maker": False}
        report.setdefault("maker_hybrid", {})["cycle_taker"] = tr

        def out(outcome: str, hold: bool = False, **kw: Any) -> Dict[str, Any]:
            tr.update(kw, outcome=outcome, hold_maker=hold)
            return tr

        if mcfg in (None, MH.INVALID):
            return out("CT_REFUSED:PARAMS_INVALID")
        if market in (getattr(self, "_mh_ct_refused", None) or set()):
            #: an attempt this window was refused at admission (no durable
            #: row charged it): never churn the maker rungs again for it
            return out("CT_REFUSED:PRIOR_ADMISSION_REFUSED")
        rows = self._taker_open_rows(market)
        mine = [(c_, r) for c_, r in rows
                if r.get("reason") == MH_CYCLE_TAKER_REASON]
        pend = [c_ for c_, r in mine if r.get("state") in OPEN]
        if pend:
            tr["remainder"] = self._taker_open_settle(pend, now, report)
            if any(self._ledger["orders"][c_].get("state") in OPEN
                   for c_ in pend):
                return out("PENDING_REMAINDER", hold=True)
        if any(r.get("state") == UNCERTAIN for _c, r in rows):
            return out("CT_REFUSED:ORDER_UNCERTAIN", hold=True)
        if not self._winwin_two_sided_on():
            return out("CT_REFUSED:WINWIN_TWO_SIDED_OFF")
        if not self._taker_open_granted(now):
            return out("CT_REFUSED:ENVELOPE_NO_TAKER_GRANT")
        if not self._taker_open_probe_ok():
            return out("CT_REFUSED:PROBE_NOT_OK")
        opening = {c_ for c_, r in rows
                   if (r.get("reason") == WW.REASON and r.get("open_pair"))
                   or r.get("reason") == TAKER_OPEN_COMPLETE_REASON}
        if not any((_dec(r.get("filled_qty")) or ZERO) > 0
                   and c_ not in opening for c_, r in rows):
            return out("CT_REFUSED:OPENING_PHASE")
        inv = self.inventory(market)
        q = {s_: inv[s_]["qty"] for s_ in C.SIDES}
        if abs(q[C.UP] - q[C.DOWN]) < MIN_QTY:
            return out("BALANCED")
        h = C.UP if q[C.UP] > q[C.DOWN] else C.DOWN
        lt = C.DOWN if h == C.UP else C.UP
        light_rest = [(c_, r) for c_, r in rows if r.get("side") == lt
                      and r.get("state") in OPEN]
        if any(r.get("cancel_requested") for _c, r in light_rest):
            for c_, r in light_rest:
                if r.get("cancel_requested"):
                    self._read(c_, report["fills"])
            self._refresh_halt()
            self._save_or_halt()
            if any(self._ledger["orders"][c_].get("state") in OPEN
                   for c_, _r in light_rest):
                return out("CANCEL_PENDING", hold=True)
            return out("CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP", hold=True)
        t = _dec(t_in_window_s)
        if t is None or t < 0:
            return out("CT_REFUSED:WINDOW_TIME_UNREADABLE")
        try:
            res_why = self._taker_open_residual(market)
        except Exception as exc:                               # noqa: BLE001
            res_why = "UNREADABLE:%s" % type(exc).__name__
        if res_why:
            return out("CT_REFUSED:UNRELATED_RESIDUAL:%s" % res_why)
        bk = getattr(self, "_step_book", None)
        bk = dict(bk) if isinstance(bk, Mapping) else None
        try:
            age = float((bk or {}).get("age_s"))
        except (TypeError, ValueError):
            age = None
        tr["book_age_s"] = age
        if age is None or age < 0 or age > TAKER_BOOK_MAX_AGE_S:
            return out("CT_REFUSED:BOOK_STALE")
        _b, _a = _dec(bk.get("bid")), _dec(bk.get("ask"))
        if (_b is None or _a is None or not ZERO < _b < _a < D("1")
                or _dec(bk.get("ask_shares")) is None
                or _dec(bk.get("bid_shares")) is None):
            return out("CT_REFUSED:BOOK_UNREADABLE_ONE_SIDE")
        self._mh_stamp(market, t)
        lims = self._winwin_limits()
        coef = TO.fee_coef(bk, taker_fee_coef_floor(), mcfg["fee_coef_floor"])
        self._fee_check_coef = coef
        tr["fee_coef"] = str(coef)
        skip = {c_ for c_, _r in light_rest}

        def kept(st_: Mapping[str, Any]) -> List[Any]:
            """Every outstanding order EXCEPT the light-side ones this
            step withdraws (confirmed terminal before any POST)."""
            keepp = list(st_["pending"])
            for c_ in skip:
                r_ = self._ledger["orders"].get(c_) or {}
                if r_.get("state") not in OPEN:
                    continue
                k_ = (r_.get("side"), (_dec(r_.get("qty")) or ZERO)
                      - (_dec(r_.get("filled_qty")) or ZERO),
                      _dec(r_.get("price")))
                for i_, p_ in enumerate(keepp):
                    if tuple(p_[:3]) == k_:
                        del keepp[i_]
                        break
            return keepp

        def risk_ok(legs: List[Any]) -> Tuple[bool, Any]:
            st2 = self._profit_lock_state(market)
            if not st2.get("ok"):
                return False, "STATE:%s" % (st2.get("detail") or {}).get("why")
            keepp = kept(st2)
            live_after = len(self.live_orders()) - len(
                [c_ for c_ in skip if (self._ledger["orders"].get(c_) or {})
                 .get("state") in OPEN])
            if live_after + len(legs) > self.max_live_orders:
                return False, "SLOT_BOUND"
            rk = WW.subset_risk(st2["qty"], st2["cost"],
                                keepp + list(legs), lims)
            if not rk["ok"]:
                return False, {"breach": rk["breach"], "worst": rk["worst"]}
            ex_: Dict[str, Any] = {}
            cap_, why_ = self._reservation_cap(market, now, ex_)
            if why_ is not None:
                return False, "SHARED_RESERVATION:%s" % why_[0]
            if self.size_scaled():
                f_ = self._scaled_loss_fault(
                    market, [(l_[0], l_[1], l_[2]) for l_ in legs], now, ex_)
                if f_ is not None:
                    return False, f_[0]
            agg = RESV.aggregate()
            if not agg.get("ok"):
                return False, "SHARED_RESERVATION_UNREADABLE"
            add = sum((l_[1] * l_[2] for l_ in legs), ZERO)
            _lf = self._resv_legs_fee(legs)
            if _lf is None:
                return False, "RESERVATION_FEE_UNREADABLE"
            if _lf:
                add += _lf
            tot_ = self._resv_replacing_total(agg["usd"], add, skip)
            if tot_ is None:
                return False, "SHARED_RESERVATION_UNREADABLE"
            if tot_ > self._recovery_gross_cap(cap_, now):
                return False, "SHARED_RESERVATION_ROOM"
            return True, None

        def price() -> Dict[str, Any]:
            st0 = self._profit_lock_state(market)
            if not st0.get("ok"):
                return {"ok": False, "why": "STATE"}
            pl = MH.pair_ledger(self._mh_lots(market))
            hh = max(C.SIDES, key=lambda s_: pl["unmatched"][s_]["qty"])
            #: how long the CURRENT unmatched exposure has existed: since
            #: its oldest open heavy lot first filled
            open_ids = [i_ for i_, u_ in pl["lots"].items()
                        if u_["side"] == hh and u_["unpaired"] > 0]
            ft = [_dec((self._ledger["orders"].get(i_) or {}).get(
                "mh_first_fill_t")) for i_ in open_ids]
            ft = [x for x in ft if x is not None]
            exp_age = (t - min(ft)) if ft and len(ft) == len(open_ids) else None
            rest_px = [_dec(r.get("price")) for c_, r in rows
                       if c_ in skip and _dec(r.get("price")) is not None
                       and (self._ledger["orders"].get(c_) or {}).get(
                           "state") in OPEN]
            cnt = self._mh_ct_counters(market)
            tr["counters"] = {k: (v if isinstance(v, int) else _s(v))
                              for k, v in cnt.items()}
            return MH.cycle_taker_plan(
                cfg=mcfg, book=bk, qty=st0["qty"], cost=st0["cost"],
                heavy_lots=pl["open_lots"][hh], light_resting_px=rest_px,
                pending=[tuple(p_[:3]) for p_ in kept(st0)],
                exposure_age_s=exp_age, coef=coef,
                window_orders=cnt["window_orders"],
                window_notional_usd=cnt["window_notional_usd"],
                campaign_notional_usd=cnt["campaign_notional_usd"],
                campaign_loss_usd=cnt["campaign_loss_usd"],
                haircut=TAKER_DEPTH_HAIRCUT, risk_fn=risk_ok)

        def strip(p_: Mapping[str, Any]) -> Dict[str, Any]:
            return {k: (str(v) if isinstance(v, Decimal) else v)
                    for k, v in p_.items() if k != "legs"}

        plan = price()
        tr["plan"] = strip(plan)
        if not plan.get("ok"):
            #: the light side stays with maker completion
            return out("CT_REFUSED:%s" % plan.get("why"))
        if light_rest:
            #: WITHDRAW FIRST, by exact id; cross only on confirmed terminal
            n_fill = len(report["fills"])
            cs = {}
            for c_, _r in light_rest:
                res = self._cancel(c_, now, report["fills"])
                if res.get("refused"):
                    report["refused"].append(
                        {"order": {"op": "CANCEL", "id": c_},
                         "reason": res["refused"]})
                    cs[c_] = "REFUSED:%s" % res["refused"]
                else:
                    report["cancelled"].append(res)
                    cs[c_] = ("CONFIRMED_TERMINAL" if res.get("terminal")
                              else "PENDING")
            tr["light_cancel"] = cs
            self._refresh_halt()
            self._save_or_halt()
            if any(v != "CONFIRMED_TERMINAL" for v in cs.values()):
                return out("CANCEL_PENDING", hold=True)
            if len(report["fills"]) != n_fill:
                tr["raced_fill"] = True
            _wd_ids = sorted(skip)
            skip.clear()
            if resv_gross_loss_split_on() and self.size_scaled():
                #: GROSS/LOSS SPLIT: reconcile, re-sync, re-read the book
                #: and rerun the checks on it (see the fallback)
                why_, nb_ = self._resv_after_withdraw(
                    market, _wd_ids, report, tr)
                if why_ is not None:
                    tr["after_withdraw_refusal"] = why_
                    return out("CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP",
                               hold=True)
                bk = nb_
                coef = TO.fee_coef(bk, taker_fee_coef_floor(),
                                   mcfg["fee_coef_floor"])
                self._fee_check_coef = coef
                tr["fee_coef_after_withdraw"] = str(coef)
                try:
                    res_why = self._taker_open_residual(market)
                except Exception as exc:                       # noqa: BLE001
                    res_why = "UNREADABLE:%s" % type(exc).__name__
                if res_why:
                    return out("CT_REFUSED_AFTER_CANCEL:UNRELATED_RESIDUAL:%s"
                               % res_why)
            elif not self._resv_sync_after_withdraw(tr):
                return out("CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP", hold=True)
            plan = price()
            tr["plan"] = strip(plan)
            if not plan.get("ok"):
                return out("CT_REFUSED_AFTER_CANCEL:%s" % plan.get("why"))
        (s_, q_, lim, fee_), = plan["legs"]
        self._mh_ct_ctx = {"market": market, "max_px": {s_: lim},
                           "legs": [(s_, lim, q_)]}
        keys0 = set(self._ledger["orders"])
        nref = len(report["refused"])
        try:
            self._place(market, {
                "op": "PLACE", "side": s_, "price": lim, "qty": q_,
                "post_only": False, "intent": "BUY",
                "reason": MH_CYCLE_TAKER_REASON,
                "slot": 6 if s_ == C.UP else 7}, now, report)
        finally:
            self._mh_ct_ctx = None
        new = sorted(c_ for c_ in set(self._ledger["orders"]) - keys0
                     if self._ledger["orders"][c_].get("market") == market)
        meta = {"qty": _s(q_), "limit": _s(lim), "fee_worst": _s(fee_),
                "notional_usd": plan.get("notional_usd"),
                "order_loss_usd": plan.get("order_loss_usd"),
                "pair_all_in": plan.get("pair_all_in")}
        for c_ in new:
            self._ledger["orders"][c_]["mh_cycle_taker"] = dict(meta)
        self._save_or_halt()
        if not new or not self._ledger["orders"][new[0]].get(
                "venue_order_id"):
            why = (report["refused"][nref].get("reason")
                   if len(report["refused"]) > nref else "NOT_SENT")
            if not hasattr(self, "_mh_ct_refused"):
                self._mh_ct_refused = set()
            self._mh_ct_refused.add(market)
            return out("CT_REFUSED:LEG_NOT_ADMITTED:%s" % why,
                       hold=any(self._ledger["orders"][c_].get("state")
                                in OPEN for c_ in new))
        legs = self._taker_open_settle(new, now, report)
        r = self._ledger["orders"][new[0]]
        got = _dec(r.get("filled_qty")) or ZERO
        oc = ("FILLED" if got >= q_ else "PARTIAL" if got > 0 else "NONE")
        tr["attempt"] = dict(meta, side=s_, legs=legs)
        return out(oc, hold=any(self._ledger["orders"][c_].get("state")
                                in OPEN for c_ in new))

    def _mh_class_split(self, market: str) -> Dict[str, Any]:
        """Per class (COMPLETING / CREATING, as labelled at fill time), qty
        and all-in cost, and -- by the FIFO ledger NOW -- how much of the
        CREATING quantity has since been matched vs is still unmatched.
        Per order: its still-unpaired shares are charged to CREATING first."""
        MH = _MH()
        pl = MH.pair_ledger(self._mh_lots(market))
        z = lambda: {"qty": ZERO, "cost": ZERO}              # noqa: E731
        out = {MH.COMPLETING: z(), MH.CREATING: z(),
               "created_then_matched": z(), "created_still_unmatched": z(),
               "unclassified": z()}
        for c_, r in self._taker_open_rows(market):
            use = pl["lots"].get(c_)
            if use is None:
                continue
            u = use["unit"]
            fc = r.get("mh_fill_class") or {}
            comp = _dec(fc.get(MH.COMPLETING)) or ZERO
            cre = _dec(fc.get(MH.CREATING)) or ZERO
            unc = use["qty"] - comp - cre
            for k_, q_ in ((MH.COMPLETING, comp), (MH.CREATING, cre),
                           ("unclassified", unc)):
                out[k_]["qty"] += q_
                out[k_]["cost"] += q_ * u
            still = min(cre, use["unpaired"])
            out["created_still_unmatched"]["qty"] += still
            out["created_still_unmatched"]["cost"] += still * u
            out["created_then_matched"]["qty"] += cre - still
            out["created_then_matched"]["cost"] += (cre - still) * u
        return {k_: {"qty": _s(v["qty"]), "cost": _s(v["cost"].quantize(
            D("0.0001")))} for k_, v in out.items()}

    def mh_window_stats(self, market: str) -> Dict[str, Any]:
        """M's per-window counters (reporting only): opening legs (fills,
        first-fill time, cost incl. fees), time to balanced, fallback
        attempts / fills / cost / venue vs formula fee, accumulation rests
        and fills per kind and level, the FIFO pair ledger (pairs with
        costs, additional pairs, matched vs unmatched qty and cost), fill
        classes, and the largest outstanding worst case seen."""
        from src import l5_btc5m_winwin_seed as WW
        MH = _MH()
        rows = [(c_, r) for c_, r in self._taker_open_rows(market)]
        sent = [(c_, r) for c_, r in rows if r.get("venue_order_id")]
        op = [(c_, r) for c_, r in sent if r.get("reason") == WW.REASON
              and r.get("open_pair")]
        ld = [r for _c, r in sent if r.get("reason") == WW.REASON
              and not r.get("open_pair")]
        fb = [r for _c, r in rows
              if r.get("reason") == TAKER_OPEN_COMPLETE_REASON]

        def fq(r: Mapping[str, Any]) -> Decimal:
            return _dec(r.get("filled_qty")) or ZERO
        levels: Dict[str, Dict[str, Any]] = {}
        for r in ld:
            d_ = levels.setdefault("%s@%s" % (r.get("side"), r.get("price")),
                                   {"rests": 0, "filled_qty": ZERO})
            d_["rests"] += 1
            d_["filled_qty"] += fq(r)
        lots = {l_["id"]: l_ for l_ in self._mh_lots(market)}
        pl = MH.pair_ledger(list(lots.values()))
        opening_ids = {c_ for c_, _r in op} | {
            c_ for c_, r in rows if r.get("reason") == TAKER_OPEN_COMPLETE_REASON}
        first = [p_ for p_ in pl["pairs"]
                 if p_["up"] in opening_ids and p_["down"] in opening_ids]
        extra = [p_ for p_ in pl["pairs"] if p_ not in first]
        return {
            "opening": [{"side": r.get("side"), "price": r.get("price"),
                         "qty": r.get("qty"), "filled_qty": r.get("filled_qty"),
                         "first_fill_t_s": r.get("mh_first_fill_t")}
                        for _c, r in op],
            "opening_cost_incl_fees_usd": _s(sum(
                (lots[c_]["cost"] for c_ in opening_ids if c_ in lots), ZERO)),
            "time_to_balanced_s": (getattr(self, "_mh_balanced_t", None)
                                   or {}).get(market),
            "fallback": {
                "attempts": len({(r.get("mh_fallback") or {}).get("attempt")
                                 for r in fb}),
                "sent": len([r for r in fb if r.get("venue_order_id")]),
                "filled_qty": _s(sum((fq(r) for r in fb), ZERO)),
                "cost_usd": _s(sum(((_dec(r.get("filled_cost")) or ZERO)
                                    for r in fb), ZERO)),
                "venue_fee_usd": [r.get("venue_fees") for r in fb
                                  if fq(r) > 0],
                "formula_fee_usd": [self._taker_open_formula_fee(r)
                                    for r in fb if fq(r) > 0]},
            "accumulation": {k: {"rests": v["rests"],
                                 "filled_qty": _s(v["filled_qty"])}
                             for k, v in sorted(levels.items())},
            "pair_ledger": MH.ledger_doc(pl),
            "opening_pairs_qty": _s(sum((p_["qty"] for p_ in first), ZERO)),
            "additional_pairs": [{"qty": _s(p_["qty"]), "cost_per_pair": _s(
                p_["cost_per_pair"].quantize(D("0.0001")))} for p_ in extra],
            "fill_classes": self._mh_class_split(market),
            "cycles": self.mh_cycles(market),
            "max_outstanding_worst_loss_usd": (
                (getattr(self, "_mh_max_worst", None) or {}).get(market))}

    def _mh_stamp(self, market: str, t: Any) -> None:
        """Telemetry on the durable rows (M on only): each order's first
        observed fill time (window seconds) and, for every NEW filled
        quantity, its class by the FIFO ledger as it stood before it:
        COMPLETING opposite unmatched shares, or CREATING new unmatched
        inventory (`MH.classify`); processed in order-creation order."""
        MH = _MH()
        t = _dec(t)
        lots = {l_["id"]: l_ for l_ in self._mh_lots(market)}
        prior = []
        todo = []
        for c_, r in sorted(self._taker_open_rows(market),
                            key=lambda x: (str(x[1].get("created_at") or ""),
                                           x[0])):
            if c_ not in lots:
                continue
            done_q = _dec(r.get("mh_classified_qty")) or ZERO
            l_ = lots[c_]
            if done_q > 0:
                prior.append(dict(l_, qty=done_q,
                                  cost=l_["cost"] * done_q / l_["qty"]))
            if l_["qty"] > done_q:
                todo.append((c_, r, l_, done_q))
        dirty = False
        for c_, r, l_, done_q in todo:
            delta = l_["qty"] - done_q
            cls = MH.classify(prior, l_["side"], delta)
            fc = r.setdefault("mh_fill_class", {MH.COMPLETING: "0",
                                                MH.CREATING: "0"})
            for k_, v_ in cls.items():
                fc[k_] = _s(D(fc[k_]) + v_)
            r["mh_classified_qty"] = _s(l_["qty"])
            if r.get("mh_first_fill_t") is None and t is not None:
                r["mh_first_fill_t"] = _s(D(t).quantize(D("0.1")))
            prior = [p_ for p_ in prior if p_["id"] != c_] + [dict(l_)]
            dirty = True
        if dirty:
            self._save_or_halt()

    def _mh_tag(self, market: str, t: Any) -> None:
        """Telemetry tags on the durable rows (M on only): each order's kind
        (MH_OPEN / MH_INIT / MH_RUNG / MH_LADDER_DOWN / ..., FALLBACK, H1)
        and cycle id, from this step's proposal, and its placement time."""
        from src import l5_btc5m_winwin_seed as WW
        MH, TO = _MH(), _TO()
        last = list((getattr(self, "_mh_last_want", None) or {}).get(market)
                    or [])
        t = _dec(t)
        dirty = False
        for _c, r in self._taker_open_rows(market):
            if r.get("mh_kind") is not None:
                continue
            kind, cyc = None, None
            if r.get("reason") == WW.REASON and r.get("open_pair"):
                kind, cyc = MH.KIND_OPEN, 1
            elif r.get("reason") == TAKER_OPEN_COMPLETE_REASON:
                kind, cyc = "FALLBACK", 1
            elif r.get("reason") == MH_CYCLE_TAKER_REASON:
                kind = "CYCLE_TAKER"
                cyc = max([int(x.get("mh_cycle") or 0) for _x, x in
                           self._taker_open_rows(market)] or [0])
            elif r.get("reason") == TO.REASON:
                kind, cyc = "H1_LAST_RESORT", 1
            elif r.get("reason") == "STRADDLE_COMPLETION":
                kind = "TAKER_COMPLETION"
                cyc = max([int(x.get("mh_cycle") or 0) for _x, x in
                           self._taker_open_rows(market)] or [0])
            elif r.get("reason") == WW.REASON:
                hit = next((w for w in last if w[0] == r.get("side")
                            and _dec(w[1]) == _dec(r.get("price"))), None)
                if hit is not None:
                    last.remove(hit)
                    kind, cyc = hit[2], hit[3]
                else:
                    kind = "UNTAGGED"
            if kind is None:
                continue
            r["mh_kind"] = kind
            if cyc is not None:
                r["mh_cycle"] = int(cyc)
            if t is not None:
                r["mh_placed_t"] = _s(D(t).quantize(D("0.1")))
            dirty = True
        if dirty:
            self._save_or_halt()

    def _mh_dyn_state(self, market: str, mcfg: Mapping[str, Any], t: Any,
                      bk: Any, st_: Dict[str, Any], pend: List[Any],
                      lims: Dict[str, Any], f: Any) -> Dict[str, Any]:
        """F1 (ld_dynamic on only): the dynamic ladder-down's inputs. In
        memory, per market (a restart starts empty: the history gate then
        refuses until enough has been seen -- fail closed):
          book_hist  (t, book) every proposal step, within the adverse window
          fills      (t, side, qty) each NEW filled quantity on our rows of
                     this market, observed at the step it is first seen (on a
                     first look every past fill counts as new: conservative)
          inventory  the venue-confirmed held qty / all-in cost (`st_`)
          pending    every outstanding order that is not this mode's (`pend`)
          limits     the SAME effective window caps `risk_fn` binds
                     (`WW.bound_limits` of the configured ones) plus
                     account_usd = this lane's share of the account ceiling
                     minus our own exposure in other unsettled markets
                     (absent when the ceiling is unreadable -> refused).
        No reward is ever passed (credited_reward_per_share stays 0)."""
        from src import l5_btc5m_winwin_seed as WW
        t = _dec(t)
        mem = self.__dict__.setdefault("_mh_dyn_mem", {})
        m = mem.get(market)
        if m is None:
            mem.clear()                                  # one market at a time
            m = mem[market] = {"book": [], "seen": {}, "fills": []}
        keep_s = D(mcfg["ld_dynamic_adverse_window_s"]) + D("5")
        if t is not None:
            if isinstance(bk, Mapping):
                m["book"].append((t, dict(bk)))
            for c_, r in self._ledger["orders"].items():
                if r.get("market") != market or r.get("side") not in C.SIDES:
                    continue
                q = _dec(r.get("filled_qty")) or ZERO
                d_ = q - m["seen"].get(c_, ZERO)
                if d_ > 0:
                    m["fills"].append((t, r["side"], d_))
                m["seen"][c_] = q
            m["book"] = [x for x in m["book"] if t - x[0] <= keep_s]
            m["fills"] = [x for x in m["fills"] if t - x[0] <= keep_s]
        eff = WW.bound_limits(lims)
        limits: Dict[str, Any] = {k: eff[k] for k in (
            "window_loss_usd", "unmatched_usd", "side_usd", "exposure_usd")
            if k in eff}
        lcap = lane_cap()
        if lcap is not None:
            other = ZERO
            for r in self._ledger["orders"].values():
                if r.get("market") == market or r.get("market") in \
                        self._ledger["settled"]:
                    continue
                other += _dec(r.get("filled_cost")) or ZERO
                if r.get("state") in OPEN:
                    other += ((_dec(r.get("qty")) or ZERO)
                              - (_dec(r.get("filled_qty")) or ZERO)) * (
                        _dec(r.get("price")) or ZERO)
            limits["account_usd"] = lcap - other
        pending = []
        for p_ in pend:
            side, q, px, fe = p_[:4]
            q, px, fe = _dec(q) or ZERO, _dec(px) or ZERO, _dec(fe) or ZERO
            if q > 0:
                pending.append({"side": side, "price": px, "qty": q,
                                "fee_per_share": fe / q})
        return {"now_s": t, "book_hist": list(m["book"]),
                "fills": list(m["fills"]), "limits": limits,
                "inventory": {"qty": dict(st_["qty"]),
                              "cost": dict(st_["cost"])},
                "pending_orders": pending}

    def _mh_ld_adds(self, market: str) -> int:
        """LADDER-DOWN adds in the current (latest) cycle: tagged rows that
        filled (any qty) and no longer rest (param ld_max_adds)."""
        MH = _MH()
        rows = [r for _c, r in self._taker_open_rows(market)]
        cur = max([int(r.get("mh_cycle") or 0) for r in rows] or [0])
        return sum(1 for r in rows if r.get("mh_kind") == MH.KIND_LADDER_DOWN
                   and int(r.get("mh_cycle") or 0) == cur
                   and r.get("state") not in OPEN
                   and (_dec(r.get("filled_qty")) or ZERO) > 0)

    def mh_cycles(self, market: str, final: bool = False) -> List[Dict[str, Any]]:
        """Per cycle (telemetry): its legs (kind, side, price, qty, filled,
        placed and first-fill times), which sides filled, time to complete,
        all-in pair cost of its matched shares, status (COMPLETED / OPEN
        with one side / RESTING / NONE_FILLED; at settlement an open one is
        ABANDONED) and its fill classes."""
        MH = _MH()
        lots = {l_["id"]: l_ for l_ in self._mh_lots(market)}
        by: Dict[int, List[Any]] = {}
        for c_, r in self._taker_open_rows(market):
            if r.get("mh_cycle") is not None:
                by.setdefault(int(r["mh_cycle"]), []).append((c_, r))
        out = []
        for cid in sorted(by):
            rs = by[cid]
            q = {s_: ZERO for s_ in C.SIDES}
            cst = {s_: ZERO for s_ in C.SIDES}
            ft = []
            fcl = {MH.COMPLETING: ZERO, MH.CREATING: ZERO}
            for c_, r in rs:
                if c_ in lots:
                    q[r["side"]] += lots[c_]["qty"]
                    cst[r["side"]] += lots[c_]["cost"]
                    if r.get("mh_first_fill_t") is not None:
                        ft.append(D(r["mh_first_fill_t"]))
                for k_ in fcl:
                    fcl[k_] += _dec((r.get("mh_fill_class") or {}).get(k_)) or ZERO
            m = min(q[C.UP], q[C.DOWN])
            done = m > 0 and abs(q[C.UP] - q[C.DOWN]) < MIN_QTY
            any_open = any(r.get("state") in OPEN for _c, r in rs)
            st = ("COMPLETED" if done else
                  ("ABANDONED" if final else "OPEN_ONE_SIDE")
                  if (q[C.UP] > 0 or q[C.DOWN] > 0) else
                  "RESTING" if any_open and not final else "NONE_FILLED")
            pc = None
            if m > 0:
                pc = _s((cst[C.UP] / q[C.UP] + cst[C.DOWN] / q[C.DOWN])
                        .quantize(D("0.0001")))
            out.append({
                "cycle": cid, "status": st,
                "legs": [{"kind": r.get("mh_kind"), "side": r.get("side"),
                          "price": r.get("price"), "qty": r.get("qty"),
                          "filled_qty": r.get("filled_qty"),
                          "placed_t_s": r.get("mh_placed_t"),
                          "first_fill_t_s": r.get("mh_first_fill_t")}
                         for _c, r in rs],
                "filled": {s_: _s(q[s_]) for s_ in C.SIDES},
                "time_to_complete_s": (_s(max(ft) - min(ft))
                                       if done and ft else None),
                "pair_cost_all_in": pc,
                "ld_adds": sum(1 for _c, r in rs
                               if r.get("mh_kind") == MH.KIND_LADDER_DOWN
                               and (_dec(r.get("filled_qty")) or ZERO) > 0),
                "fill_classes": {k_: _s(v_) for k_, v_ in fcl.items()}})
        return out

    def _mh_report(self, market: str, t_in_window_s: Any,
                   report: Dict[str, Any]) -> None:
        """Telemetry only: stamp/classify fills, track the largest resting
        worst case and the time the window first came back to balance,
        and put the window counters in the report."""
        from src import l5_btc5m_winwin_seed as WW
        t = _dec(t_in_window_s)
        self._mh_tag(market, t)
        self._mh_stamp(market, t)
        inv = self.inventory(market)
        bal = self.__dict__.setdefault("_mh_balanced_t", {})
        if (t is not None and market not in bal and inv[C.UP]["qty"] > 0
                and abs(inv[C.UP]["qty"] - inv[C.DOWN]["qty"]) < MIN_QTY):
            bal[market] = _s(D(t).quantize(D("0.1")))
        st_ = self._profit_lock_state(market)
        mh = report.setdefault("maker_hybrid", {})
        if st_.get("ok"):
            rk = WW.subset_risk(st_["qty"], st_["cost"], st_["pending"],
                                self._winwin_limits())
            w = _dec(rk["worst"]["loss"])
            mx = self.__dict__.setdefault("_mh_max_worst", {})
            if w is not None and (mx.get(market) is None
                                  or w > D(mx[market])):
                mx[market] = _s(w)
            mh["resting_worst"] = {"ok": rk["ok"], "worst": rk["worst"]}
        #: this step's DECISION LOG (from the set step's proposal), on the
        #: STEP line: state, inventory, payoff vector, worst case incl.
        #: every resting order, action taken and refused alternatives
        ptr = (report.get("winwin") or {}).get("maker_hybrid") \
            if isinstance(report.get("winwin"), Mapping) else None
        if isinstance(ptr, Mapping):
            mh["plan"] = {k: ptr[k] for k in ("mode", "why", "decision",
                                              "cycle", "want", "opening")
                          if k in ptr}
        mh["window"] = self.mh_window_stats(market)
        if mh_leg_fill_log_on():
            #: logging only (default OFF): never raises into the step
            try:
                self._mh_leg_fill_log(market, t, mh)
            except Exception as exc:                           # noqa: BLE001
                mh["leg_fill_log_error"] = type(exc).__name__

    def _mh_leg_fill_log(self, market: str, t: Any,
                         mh: Dict[str, Any]) -> None:
        """LOGGING ONLY (L5_BTC5M_MH_LEG_FILL_LOG=ON). Per initiating pair
        (cycle id; legs of kind MH_OPEN / MH_INIT): the leg whose fill was
        seen first, its placement-to-fill delay, and the other side's best
        ask at the step that saw the fill and at the first steps >= 1 s and
        >= 5 s after it (with the actual offset: steps are wakes, not a
        clock). Times are the rows' telemetry stamps (`mh_placed_t`,
        `mh_first_fill_t`: the step that placed / first saw the fill), so
        the delay is an upper bound at step resolution, not a venue
        timestamp. Notes live in memory per market (a restart drops pending
        samples). Records touched this step go to mh["leg_fill_log"]."""
        MH = _MH()
        t = _dec(t)
        if t is None:
            return
        allm = self.__dict__.setdefault("_mh_leg_fill", {})
        for k_ in [k_ for k_ in allm if k_ != market]:
            del allm[k_]
        store = allm.setdefault(market, {})
        q = MH.quotes(getattr(self, "_step_book", None))
        by: Dict[int, List[Any]] = {}
        for _c, r in self._taker_open_rows(market):
            if (r.get("mh_kind") in (MH.KIND_OPEN, MH.KIND_INIT)
                    and r.get("mh_cycle") is not None):
                by.setdefault(int(r["mh_cycle"]), []).append(r)
        touched = []
        for cid in sorted(by):
            if cid in store:
                continue
            hit = [r for r in by[cid] if _dec(r.get("mh_first_fill_t"))
                   is not None]
            if not hit:
                continue
            ft = min(_dec(r["mh_first_fill_t"]) for r in hit)
            firsts = [r for r in hit if _dec(r["mh_first_fill_t"]) == ft]
            first = firsts[0]
            other = C.DOWN if first.get("side") == C.UP else C.UP
            pt = _dec(first.get("mh_placed_t"))
            rec = {"cycle": cid, "kind": first.get("mh_kind"),
                   "side": first.get("side"), "price": first.get("price"),
                   "placed_t_s": first.get("mh_placed_t"),
                   "first_fill_seen_t_s": first.get("mh_first_fill_t"),
                   "placed_to_fill_s": (None if pt is None else _s(ft - pt)),
                   "both_sides_same_step": len({r.get("side")
                                                for r in firsts}) > 1,
                   "other_side": other,
                   "other_ask_at_fill": (
                       _s(q[other]["ask"]) if q is not None
                       and t - ft < D("1") else None),
                   "other_ask_at_fill_dt_s": _s(t - ft)}
            for name, _off in MH_LEG_FILL_LOG_OFFSETS_S:
                rec["other_ask_%s" % name] = None
                rec["other_ask_%s_dt_s" % name] = None
            store[cid] = rec
            touched.append(rec)
        for cid in sorted(store):
            rec = store[cid]
            ft = _dec(rec.get("first_fill_seen_t_s"))
            if ft is None or q is None:
                continue
            for name, off in MH_LEG_FILL_LOG_OFFSETS_S:
                if rec["other_ask_%s" % name] is None and t - ft >= off:
                    rec["other_ask_%s" % name] = _s(q[rec["other_side"]]["ask"])
                    rec["other_ask_%s_dt_s" % name] = _s(t - ft)
                    if rec not in touched:
                        touched.append(rec)
        if touched:
            mh["leg_fill_log"] = [dict(r) for r in touched]

    def mh_settled_split(self, market: str, up_won: bool) -> Dict[str, Any]:
        """Settled P&L split for M's telemetry: matched pairs (FIFO ledger,
        each pays 1) vs residual (the unmatched shares' payoff less their
        all-in cost), plus the fill classes (COMPLETING / CREATING, and
        created-then-matched vs still-unmatched). Fees are inside the lot
        costs, counted once. Accounting only."""
        pl = _MH().pair_ledger(self._mh_lots(market))
        matched = sum(((D("1") - p_["cost_per_pair"]) * p_["qty"]
                       for p_ in pl["pairs"]), ZERO)
        win = C.UP if up_won else C.DOWN
        resid = sum(((pl["unmatched"][s_]["qty"] if s_ == win else ZERO)
                     - pl["unmatched"][s_]["cost"] for s_ in C.SIDES), ZERO)
        return {"rule": pl["rule"], "matched_pnl_usd": _s(matched.quantize(
            D("0.0001"))), "residual_pnl_usd": _s(resid.quantize(D("0.0001"))),
            "matched_qty": _s(sum((p_["qty"] for p_ in pl["pairs"]), ZERO)),
            "unmatched": {s_: {k: _s(v) for k, v in pl["unmatched"][s_].items()}
                          for s_ in C.SIDES},
            "fill_classes": self._mh_class_split(market),
            "cycles": self.mh_cycles(market, final=True),
            "residual_at_settlement": {
                s_: {k: _s(v) for k, v in pl["unmatched"][s_].items()}
                for s_ in C.SIDES}}


    def _winwin_bound_cfg(self, cfg: Dict[str, Any],
                          tr: Dict[str, Any]) -> Dict[str, Any]:
        """THE OWNER'S WINDOW LIMITS BIND THE WIN-WIN SEED TOO (fix2).

        The seed sizes every add so the any-subset reserved floor (min over
        outcomes of payoff minus all-in cost, every outstanding order
        filled or not) stays >= -seed_downside_usd before protection and
        >= -downside_usd in DOWNSIDE mode. Its module defaults (0.60 /
        0.10) were applied as-is, so with the lane's
        L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD=0.40 and
        L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD=0.50 a no-reversal window
        could reach a $0.599 worst case (found driving the production
        path). Here both downside budgets are clamped to the smaller of
        the configured unmatched and window-loss limits (each only when
        set, > 0). It can only TIGHTEN: a smaller module value is kept.
        Any-subset floor >= -L is exactly `cost - min(UP, DOWN) <= L` over
        every subset, the straddle's WINDOW_LOSS_CEILING definition."""
        lims = [x for x in (
            straddle_max_unmatched_usd(
                getattr(self.params, "straddle_max_unmatched_usd", ZERO)),
            straddle_max_window_loss_usd(
                getattr(self.params, "straddle_max_window_loss_usd", ZERO)))
            if x is not None and x > ZERO]
        if not lims:
            return cfg
        lim = min(lims)
        out = dict(cfg)
        for k in ("seed_downside_usd", "downside_usd"):
            if out.get(k) is not None and out[k] > lim:
                out[k] = lim
        tr["downside_limit_usd"] = str(lim)
        return out

    def _winwin_step(self, market: str, now: Optional[dt.datetime],
                     t_in_window_s: Any, report: Dict[str, Any]) -> None:
        """WIN-WIN SEED MODE (only with L5_BTC5M_WINWIN_SEED=ON).

        Venue-confirmed inventory, all-in cost and EVERY outstanding order of
        this market (resting, partial, cancel-pending, just submitted) come
        from the durable-ledger state reader, which fails closed on any doubt
        (UNCERTAIN order, inventory mismatch, halted ledger): then no add, but
        a cancel of our own mode order still runs. At most ONE order of this
        mode rests, and none is placed while any other order of ours is open
        in this market (one outstanding order). The proposal is post-only and
        goes through `_place`, so every existing cap and guard applies; the
        profit-lock veto also applies when that flag is on. The full state
        snapshot (payoffs, floor, reserved floor, high water, budget, max
        next size, position state) is logged in report["winwin"]."""
        if (mh_init_recovery_on() and not getattr(self, "_mh_rec_inner", False)
                and _MH().on()):
            #: MH_INIT PARTIAL RECOVERY (flag only): resume a recovering
            #: initiating pair by exact-id reads before anything else acts
            return self._mh_recovery_step(market, now, t_in_window_s, report)
        from src import l5_btc5m_winwin_seed as WW
        tr: Dict[str, Any] = {}
        report["winwin"] = tr
        mine = sorted((c_, r) for c_, r in self._ledger["orders"].items()
                      if r.get("market") == market and r.get("reason") == WW.REASON
                      and r.get("state") in OPEN)
        others = [r for r in self._ledger["orders"].values()
                  if r.get("market") == market and r.get("reason") != WW.REASON
                  and r.get("state") in OPEN]
        st_ = self._profit_lock_state(market)
        cfg = WW.config()
        if cfg != WW.INVALID:
            cfg = self._winwin_bound_cfg(cfg, tr)
        if cfg != WW.INVALID and WW.two_sided(cfg):
            #: TWO-SIDED OPEN (default off): a resting SET, one bid a side
            return self._winwin_set_step(market, now, t_in_window_s, report,
                                         tr, mine, others, st_, cfg)
        prop = None
        ptr: Dict[str, Any] = {}
        _inventory_first = inventory_first_on()
        _if_pend: List[Any] = []
        _if_rest = None
        if simple_rules_on():
            #: SIMPLE RULES needs the two-sided set step: fail closed (no
            #: proposal; an order of this mode is cancelled by exact id)
            st_ = dict(st_, ok=False, detail={
                "why": SIMPLE_RULES_INVALID + ":TWO_SIDED_SEED_OFF"})
        if not st_.get("ok"):
            tr["why"] = "STATE:%s" % (st_.get("detail") or {}).get("why")
        elif cfg == WW.INVALID:
            tr["why"] = "PARAMS_INVALID"
        else:
            _bk = getattr(self, "_step_book", None)
            _own = [(r.get("side"), (_dec(r.get("qty")) or ZERO)
                     - (_dec(r.get("filled_qty")) or ZERO), _dec(r.get("price")))
                    for _c, r in mine]
            _pend = []
            for p_ in st_["pending"]:
                if p_[:3] in _own:
                    _own.remove(p_[:3])
                    continue
                _pend.append(p_)
            cap = _dec(self._ww_cap_usd())
            if _inventory_first:
                from src import l5_btc5m_inventory_first as IF
                _if_pend = _pend
                if len(mine) == 1 and not mine[0][1].get("cancel_requested"):
                    _r0 = mine[0][1]
                    _rem0 = (_dec(_r0.get("qty")) or ZERO) - (
                        _dec(_r0.get("filled_qty")) or ZERO)
                    if _rem0 > ZERO and _dec(_r0.get("price")) is not None:
                        _if_rest = (_r0.get("side"), _rem0,
                                    _dec(_r0.get("price")))
                _lot = WW.lot_complement_ceiling()
                #: L5_BTC5M_OPEN_QTY, when set, is the clip of every order
                _oq = WW.open_qty()
                if _oq not in (None, WW.INVALID):
                    cfg = dict(cfg, add_qty=_oq, seed_qty=_oq)
                _fps, _fpo, _frt = self._inventory_first_fees(
                    st_["cfg"]["maker_fee_per_share"])
                _ind_kw: Dict[str, Any] = {}
                _ind_hold = None
                if cfg.get("independent_v1"):
                    #: INDEPENDENT V1 ONLY. What the one resting order has
                    #: already filled (its remainder is the same rung), and
                    #: how many risk-adding sends the window still admits.
                    _ind_sent = cycle_window_counts(
                        self._ledger["orders"], market)["sent"]
                    _ind_kw["risk_sends_left"] = max(0, (
                        inventory_first_window_cap(os.environ) or 0) - _ind_sent)
                    if _if_rest is not None:
                        _fq0 = _dec(mine[0][1].get("filled_qty")) or ZERO
                        if _fq0 > ZERO:
                            _own0 = [f_ for f_ in st_["fills"]
                                     if f_[0] == _if_rest[0]]
                            #: rows are in creation order and one order rests
                            #: at a time: its fill row is the last of its side
                            _ind_kw["resting_filled"] = (
                                (_own0[-1][1], _own0[-1][2])
                                if _own0 and _own0[-1][1] == _fq0
                                else (_fq0, None))
                    _ind_hold = independent_new_risk_hold(
                        self._ledger["orders"], market)
                    #: the planner is TOLD about the hold, so it forms no
                    #: risk-adding candidate and a resting cover is not given
                    #: up for an add this step would then withhold
                    _ind_kw["new_risk_hold"] = _ind_hold
                #: the book is the step's FRESH one or nothing (B1)
                prop, ptr = IF.propose(
                    qty=st_["qty"], cost=st_["cost"], pending=_pend,
                    fills=st_["fills"], book=self._inventory_first_book(now),
                    t_in_window_s=t_in_window_s, cfg=cfg, cap_usd=cap,
                    limits=self._winwin_limits(),
                    observed_peak=st_.get("ww_observed_peak", ZERO),
                    fee_per_share=_fps, fee_per_order=_fpo, fee_rate=_frt,
                    lot_ceiling=None if _lot in (None, WW.INVALID) else _lot,
                    strict_open=WW.open_qty_strict(), resting=_if_rest,
                    **_ind_kw)
                if (cfg.get("independent_v1") and prop is not None
                        and _ind_hold is not None
                        and prop["kind"] != IF.IMPROVE):
                    #: no NEW risk (and no risk-adding order kept resting)
                    #: while a filled maker order of this market has no
                    #: commission stated by the venue; a buy of the light
                    #: side is still judged as before
                    prop = None
                    ptr["why"] = _ind_hold
                    ptr.pop("kept", None)
                    if "resting" in ptr and ptr.get("resting_kind") != IF.IMPROVE:
                        ptr["resting"] = _ind_hold
                if (cfg.get("independent_v1") and prop is None
                        and _ind_hold is not None
                        and ptr.get("why") == "NO_BOUNDED_OPPORTUNITY"
                        and _ind_hold in (ptr.get("skipped") or {}).values()):
                    #: the hold is what stopped the step: named as before
                    ptr["why"] = _ind_hold
                if cfg.get("independent_v1") and prop is not None:
                    sent = cycle_window_counts(self._ledger["orders"], market)["sent"]
                    budget = inventory_first_window_cap(os.environ) or 0
                    ptr["sent"] = sent
                    # Preserve one late opportunity. An already valid resting
                    # order needs no new send. Covers cannot open a new gap.
                    if (not mine and st_["fills"] and budget > 1
                            and sent == budget - 1 and t_in_window_s < 240
                            and prop["kind"] != IF.IMPROVE):
                        prop = None
                        ptr["why"] = "INDEPENDENT_SEND_BUDGET"
            else:
                prop, ptr = WW.propose(
                qty=st_["qty"], cost=st_["cost"], pending=_pend,
                fills=st_["fills"],
                book=dict(_bk) if isinstance(_bk, Mapping) else None,
                t_in_window_s=t_in_window_s, cfg=cfg, cap_usd=cap)
            tr.update(ptr)
            tr["full_snapshot"] = WW.snapshot(
                qty=st_["qty"], cost=st_["cost"], pending=st_["pending"],
                fills=st_["fills"], t_in_window_s=t_in_window_s, cfg=cfg,
                book=dict(_bk) if isinstance(_bk, Mapping) else None)
        #: PER-SIDE CEILING (fix2): when L5_BTC5M_STRADDLE_MAX_SIDE_USD is
        #: set, a seed buy is shrunk so that side's filled cost plus every
        #: outstanding order of that side plus this one stays within it;
        #: below the minimum it is withdrawn. Only ever tightens.
        if prop is not None and st_.get("ok"):
            _sc = straddle_max_side_usd(
                getattr(self.params, "straddle_max_side_usd", ZERO))
            if _sc is not None and _sc > ZERO:
                _sd = prop["side"]
                #: INVENTORY FIRST: its own resting order is the one this
                #: proposal stands for, not a second commitment
                _com = (_dec(st_["cost"].get(_sd)) or ZERO) + sum(
                    ((_dec(p_[1]) or ZERO) * (_dec(p_[2]) or ZERO))
                    for p_ in (_if_pend if _inventory_first
                               else st_["pending"]) if p_[0] == _sd)
                _px = _dec(prop["price"]) or ZERO
                _room = _sc - _com
                if _px > ZERO and prop["qty"] * _px > _room:
                    _q = (max(ZERO, _room) / _px).quantize(
                        D("0.01"), rounding=ROUND_DOWN)
                    tr["side_cap"] = {"cap_usd": str(_sc),
                                      "committed_usd": str(_com),
                                      "qty_before": str(prop["qty"]),
                                      "qty_after": str(_q)}
                    if _q < (cfg.get("min_qty") or D("0.01")):
                        tr["why"] = "SIDE_CAP"
                        prop = None
                    else:
                        prop = dict(prop, qty=_q)
        if (prop is not None and st_.get("ok") and cfg != WW.INVALID
                and WW.reserve_breach(qty=st_["qty"], cost=st_["cost"],
                                      pending=st_["pending"],
                                      fills=st_["fills"], cfg=cfg)):
            #: the protected floor would not survive every outstanding order
            #: filling: withdraw ours, propose again on the next step
            tr["why"] = "RESERVE_BREACH_CANCEL"
            prop = None
        _mt = _LAT().reprice_min_ticks()
        _sc = {"ok": bool(mine), "fills0": len(report["fills"])}
        for coid, r in mine:
            if _inventory_first:
                #: KEEP the one resting order when the policy still admits
                #: THAT order (side, remaining, its own price: every limit,
                #: the ceiling and the phase rule, `IF._admit`) and it is
                #: what is wanted now: the same side, no more than the
                #: wanted quantity, and the wanted price or within the
                #: EXISTING re-price controls of it -- KEEP_VALID_RESTING's
                #: tick band either way, REPRICE_MIN_TICKS for a raise.
                _kv = keep_valid_resting_ticks()
                _rp = _dec(r.get("price"))
                if (prop is not None and _if_rest is not None and not others
                        and r.get("side") == prop["side"]
                        and _if_rest[1] <= prop["qty"]
                        and "resting" in ptr and ptr["resting"] is None
                        and _rp is not None):
                    _dpx = prop["price"] - _rp
                    if _dpx == ZERO:
                        tr["kept"] = coid
                        return
                    if (_kv is not None and abs(_dpx) <= D("0.01") * _kv) or (
                            _mt and _LAT().keep_instead_of_reprice(
                                _rp, _if_rest[1], prop["price"], prop["qty"],
                                _mt)):
                        tr["kept"] = coid
                        tr["reprice_suppressed"] = {
                            "side": r.get("side"), "resting_px": str(_rp),
                            "wanted_px": str(prop["price"]),
                            "band_ticks": _kv, "min_ticks": _mt}
                        return
                #: A RESTING COMPLEMENT THE POLICY STILL ADMITS IS NOT
                #: CANCELLED TO FOLLOW THE BID. The order buys the light
                #: side, the proposer ran on this step's fresh book and
                #: admits THAT order at its own price and remainder
                #: (`ptr["resting"] is None`), nothing above withdrew the
                #: proposal for a limit, and the policy wants the same
                #: side or nothing now (an order it wants on the OTHER
                #: side still takes the one slot, as before). It is given
                #: up for a new price only when the wanted price (itself
                #: admitted by the proposer on this book) differs from
                #: its own by more than the existing band AND this
                #: side's quote is fresh and stable (two consecutive
                #: fresh books agreeing within the pre-send touch
                #: tolerance). UP, to follow a rising bid, has no count:
                #: it is the order that reduces risk. DOWN, which is only
                #: cheaper for us, also needs this window to have sent
                #: fewer complements than the window order cap. Every
                #: other cancel
                #: (not admitted any more,
                #: the cutoff, a stale book, a halt) is taken as before,
                #: and a send while nothing rests is never refused here.
                _gap = ZERO
                if st_.get("ok"):
                    _os = WW.DOWN if r.get("side") == WW.UP else WW.UP
                    _gap = st_["qty"][_os] - st_["qty"][r.get("side")]
                if (_if_rest is not None and not others and _rp is not None
                        and "resting" in ptr and ptr["resting"] is None
                        and ZERO < _if_rest[1] <= _gap
                        and (prop is None or r.get("side") == prop["side"])
                        and tr.get("why") not in ("RESERVE_BREACH_CANCEL",
                                                  "SIDE_CAP")):
                    _nc = sum(1 for o_ in self._ledger["orders"].values()
                              if o_.get("market") == market
                              and o_.get("klass") == "COMPLETE")
                    _cap_n = inventory_first_window_cap(os.environ) or 0
                    _d = (prop["price"] - _rp
                          if prop is not None
                          and r.get("side") == prop["side"] else ZERO)
                    _band = D("0.01") * (_kv or 0)
                    _stb = bool(((getattr(self, "_if_quote", None) or {})
                                 .get("stable") or {}).get(r.get("side")))
                    #: UP: necessary risk reduction, no count. DOWN: only
                    #: cheaper for us, bounded by the count
                    _go = _stb and (_d > _band
                                    or (-_d > _band and _nc < _cap_n))
                    if not _go:
                        tr["kept"] = coid
                        tr["complement_kept"] = {
                            "side": r.get("side"), "resting_px": str(_rp),
                            "wanted_px": (str(prop["price"])
                                          if prop is not None else None),
                            "complement_sends": _nc, "cap": _cap_n,
                            "quote_stable": _stb}
                        return
            elif (prop is not None and r.get("side") == prop["side"]
                    and _dec(r.get("price")) == prop["price"]):
                tr["kept"] = coid
                return
            if (_mt and not _inventory_first
                    and prop is not None and r.get("side") == prop["side"]
                    and not r.get("cancel_requested")
                    and _LAT().keep_instead_of_reprice(
                        r.get("price"),
                        (_dec(r.get("qty")) or ZERO)
                        - (_dec(r.get("filled_qty")) or ZERO),
                        prop["price"], prop["qty"], _mt)):
                #: C6 REPRICE GUARD (default off): a raise of fewer than
                #: n ticks keeps the cheaper resting order
                tr["kept"] = coid
                tr["reprice_suppressed"] = {
                    "side": r.get("side"), "resting_px": r.get("price"),
                    "wanted_px": str(prop["price"]), "min_ticks": _mt}
                return
            if r.get("cancel_requested"):
                _sc["ok"] = False
                continue
            res = self._cancel(coid, now, report["fills"])
            if res.get("refused"):
                report["refused"].append({"order": {"op": "CANCEL", "id": coid},
                                          "reason": res["refused"]})
                _sc["ok"] = False
            else:
                report["cancelled"].append(res)
                if not res.get("terminal"):
                    _sc["ok"] = False
            tr["cancelled"] = coid
        if prop is None or mine:
            if (prop is not None and not _inventory_first
                    and self._same_cycle_ok(_sc, report)):
                self._winwin_same_cycle(market, now, t_in_window_s,
                                        report, tr)
            return
        if others:
            tr["why"] = "ONE_OUTSTANDING_ORDER"
            return
        if prop.get("post_only") is not True:      # structurally impossible; fail closed
            tr["why"] = "NOT_POST_ONLY"
            return
        if _inventory_first:
            #: after a stale book or a pre-send abort: nothing is sent
            #: until this side's quote is fresh AND stable
            _iq = getattr(self, "_if_quote", None) or {}
            if _iq.get("need", True):
                if not (_iq.get("stable") or {}).get(prop["side"]):
                    tr["why"] = "QUOTE_NOT_STABLE"
                    return
                _iq["need"] = False
        op = {"op": "PLACE", "side": prop["side"], "price": prop["price"],
              "qty": prop["qty"], "post_only": True, "intent": "BUY",
              "reason": WW.REASON, "slot": 8}
        if self._profit_lock_on(market):
            _pl = self._profit_lock_verdict(market, op, now)
            report.setdefault("profit_lock", []).append(_pl)
            if not _pl.get("ok"):
                report["refused"].append({"order": dict(op),
                                          "reason": _pl.get("reason")})
                return
        tr["placed_kind"] = prop["kind"]
        n = len(report["placed"])
        self._place(market, op, now, report)
        tr["placed"] = len(report["placed"]) > n

    def set_resting_hook(self, fn: Any) -> None:
        """Register the shared engine's per-event keep-or-cancel hook (see
        src/l5_btc5m_c6_timing.py, L5_BTC5M_ENGINE_HOOK). None removes it.
        It is called only with that flag ON."""
        self._c6_hook = fn

    @staticmethod
    def _winwin_own_age(mine: List[Any],
                        now: Optional[dt.datetime]) -> Dict[str, float]:
        """{side: seconds the youngest own resting order of that side has
        rested}; a side whose age cannot be read is absent (= keep)."""
        out: Dict[str, float] = {}
        for _c, r in mine:
            if r.get("cancel_requested"):
                continue
            made = _parse_utc(r.get("created_at"))
            if now is None or made is None:
                out.pop(r.get("side"), None)
                continue
            age = max(0.0, (now - made).total_seconds())
            out[r.get("side")] = min(age, out.get(r.get("side"), age))
        return out

    def _same_cycle_ok(self, sc: Mapping[str, Any],
                       report: Mapping[str, Any]) -> bool:
        """C6 SAME-CYCLE REPLACE (default off): may the replacement be
        proposed in this cycle? Only when every cancel of the pass was
        confirmed terminal by its exact-id re-read, those re-reads booked
        no fill, the ledger is healthy and this is not already a re-entry."""
        if not _LAT().same_cycle_on():
            return False
        if getattr(self, "_c6_reentered", False):
            return False
        if not sc.get("ok") or len(report["fills"]) != sc.get("fills0"):
            return False
        return bool(self._ledger_ok) and not self.halted_reason

    def _fill_reassess_ok(self, sc: Mapping[str, Any],
                          report: Mapping[str, Any], market: str,
                          tr: Any = None) -> bool:
        """FILL REASSESS (FILL_REASSESS_ENV=ON only; unset -> False before
        anything is read). The same single re-entry as the same-cycle
        replace, for the one case that rule leaves to the next step: every
        cancel of the pass was confirmed terminal by its exact-id re-read
        AND such a re-read booked a fill. The fill is then already in the
        durable ledger, so the set is re-proposed at once on that state
        (complement the new lot / re-rank the two places) through
        `_winwin_same_cycle`: halt refresh, ledger save, reservation sync,
        then the whole normal step with every check and `_place`. Only once
        the opening pair is established (the opening and its taker fallback
        keep their own timing), never on a re-entry, never with an
        unhealthy ledger or a halt."""
        _raw = (os.environ.get(FILL_REASSESS_ENV) or "").strip()
        if _raw == FILL_REASSESS_MEASURE:
            #: MEASUREMENT MODE: the decision is the switch-off one (False,
            #: always); the trace says when the rule WOULD have re-entered
            try:
                if (isinstance(tr, dict)
                        and not getattr(self, "_c6_reentered", False)
                        and sc.get("ok")
                        and len(report["fills"]) > sc.get("fills0", 0)
                        and self._ledger_ok and not self.halted_reason):
                    inv = self._ledger["inventory"].get(market) or {}
                    if min((_dec((inv.get(s_) or {}).get("qty", "0")) or ZERO)
                           for s_ in C.SIDES) > ZERO:
                        tr["fill_reassess_measure"] = {
                            "mode": FILL_REASSESS_MEASURE,
                            "would_reassess": True,
                            "fills_booked_by_cancel":
                                len(report["fills"]) - sc.get("fills0", 0),
                            "live": "NEXT_STEP"}
            except Exception as exc:                           # noqa: BLE001
                try:
                    tr["fill_reassess_measure"] = {
                        "mode": FILL_REASSESS_MEASURE,
                        "error": type(exc).__name__}
                except Exception:                              # noqa: BLE001
                    pass
            return False
        if _raw != "ON":
            return False
        if getattr(self, "_c6_reentered", False):
            return False
        if not sc.get("ok") or len(report["fills"]) <= sc.get("fills0", 0):
            return False
        if not self._ledger_ok or self.halted_reason:
            return False
        inv = self._ledger["inventory"].get(market) or {}
        q = [(_dec((inv.get(s_) or {}).get("qty", "0")) or ZERO)
             for s_ in C.SIDES]
        return min(q) > ZERO

    def _winwin_same_cycle(self, market: str, now: Optional[dt.datetime],
                           t_in_window_s: Any,
                           report: Dict[str, Any],
                           tr: Dict[str, Any]) -> None:
        """Re-run the Win-Win step ONCE, on state re-derived from the
        durable ledger after the confirmed cancels. Every check of the
        normal path runs again; `_place` is the only way out."""
        self._refresh_halt()
        if not self._save_or_halt() or self.halted_reason:
            return
        if self._ledger.get("halt_kind") == HALT_WRITE:
            return
        try:
            _sync = self.sync_reservation()
        except Exception as exc:                               # noqa: BLE001
            _sync = {"ok": False, "reason": type(exc).__name__}
        first = {k: tr.get(k) for k in ("cancelled", "completion_reprice",
                                        "why", "kept") if k in tr}
        self._c6_reentered = True
        try:
            if _LAT().measure_on():
                st = vars(self).get("_lat") or {}
                if st.get("step") is not None:
                    st["step"]["same_cycle_replace"] += 1
                _LAT().note_decision(self)
            self._winwin_step(market, now, t_in_window_s, report)
        finally:
            self._c6_reentered = False
        if isinstance(report.get("winwin"), dict):
            report["winwin"]["same_cycle_replace"] = {
                "first_pass": first, "reservation_sync_ok": bool(
                    isinstance(_sync, Mapping) and _sync.get("ok"))}

    # ------------------------------------------- MH_INIT partial recovery

    def _mh_init_recover(self, market: str, now: Optional[dt.datetime],
                         t_in_window_s: Any, report: Dict[str, Any],
                         tr: Dict[str, Any], pair: List[str],
                         accepted: List[str], rb: Mapping[str, Any],
                         legs: List[Dict[str, Any]], placed: List[Any]) -> str:
        """MH_INIT_RECOVERY_ENV=ON only: an initiating pair executed
        asymmetrically. DETECT -> CANCEL every accepted leg by exact id
        (unless this step's pre-validate rollback already did) -> RECONCILE
        -> REPLAN (`_mh_recovery_advance`). Returns the advance verdict."""
        rec: Dict[str, Any] = {"phase": "DETECT", "switch": MH_INIT_RECOVERY_ENV,
                               "pair": list(pair), "accepted": list(accepted),
                               "steps": [{"step": "DETECT",
                                          "why": "ASYMMETRIC_INIT_PAIR",
                                          "legs": [dict(l_) for l_ in legs]}]}
        report.setdefault("mh_init_recovery", []).append(rec)
        tr["mh_init_recovery"] = rec
        for coid in accepted:
            if coid in rb:
                res = rb[coid]
                via = "PREVALIDATE_ROLLBACK"
            else:
                res = self._cancel(coid, now, report["fills"])
                via = "RECOVERY_EXACT_CANCEL"
                if res.get("refused"):
                    report["refused"].append(
                        {"order": {"op": "CANCEL", "id": coid},
                         "reason": res["refused"]})
                else:
                    report["cancelled"].append(res)
                for l_ in legs:
                    if l_.get("client_order_id") == coid:
                        l_["outcome"] = (
                            "rollback_refused" if res.get("refused")
                            else "rolled_back" if res.get("terminal")
                            else "rollback_pending")
                        if not res.get("refused") and l_.get("kind") in placed:
                            placed.remove(l_["kind"])
            rec["steps"].append({
                "step": "CANCEL_SURVIVOR", "id": coid, "via": via,
                "result": ("REFUSED:%s" % res.get("refused")
                           if res.get("refused") else "CONFIRMED_TERMINAL"
                           if res.get("terminal") else
                           "PENDING_HOLD_RESERVATION"),
                "filled_at_read": _s(_dec(res.get("filled")) or ZERO)})
        tr["placed_kinds"] = placed
        tr["placed"] = bool(placed)
        for c_ in pair:
            r = self._ledger["orders"].get(c_)
            if r is not None:
                r["mh_recovery_pair"] = list(pair)
        self._save_or_halt()
        return self._mh_recovery_advance(market, now, t_in_window_s, report,
                                         rec, list(pair), set(rb) | set(
                                             accepted), replan_now=True)

    def _mh_recovery_advance(self, market: str, now: Optional[dt.datetime],
                             t_in_window_s: Any, report: Dict[str, Any],
                             rec: Dict[str, Any], pair: List[str],
                             read_this_step: Any = (),
                             replan_now: bool = False) -> str:
        """RECONCILE then (maybe) REPLAN. Every non-terminal order of the
        pair that has a venue id is withdrawn by exact id through `_cancel`
        (re-sent only when due; always re-read) unless it was already read
        this step. Returns "HOLD" (something may still fill: nothing new is
        placed, reservations stay), "DONE" (reconciled, no unmatched
        inventory) or "REPLAN" (reconciled with unmatched inventory: the
        rung-only replan ran now, or runs on this step's set pass)."""
        MH = _MH()
        rows = self._ledger["orders"]
        for c_ in pair:
            r = rows.get(c_)
            if r is None or r.get("state") in TERMINAL or c_ in read_this_step:
                continue
            if not r.get("venue_order_id"):
                rec["steps"].append({"step": "RECONCILE_READ", "id": c_,
                                     "result": "NO_VENUE_ORDER_ID_KEPT_RESERVED",
                                     "state": r.get("state")})
                continue
            res = self._cancel(c_, now, report["fills"])
            if res.get("refused"):
                report["refused"].append({"order": {"op": "CANCEL", "id": c_},
                                          "reason": res["refused"]})
            else:
                report["cancelled"].append(res)
            rec["steps"].append({
                "step": "RECONCILE_READ", "id": c_, "via": "EXACT_CANCEL_REREAD",
                "result": ("REFUSED:%s" % res.get("refused")
                           if res.get("refused") else "TERMINAL"
                           if res.get("terminal") else "STILL_OPEN"),
                "state": r.get("state")})
        v = init_recovery_verdict(pair, rows)
        rec["steps"].append(dict(v, step="RECONCILE"))
        if v["state"] != "RECONCILED":
            rec.update(state="HOLD", why="RESERVATION_RETAINED_UNTIL_RECONCILED")
            self._save_or_halt()
            return "HOLD"
        st_ = self._profit_lock_state(market)
        if not st_.get("ok"):
            rec.update(state="HOLD", why="STATE:%s" % (
                st_.get("detail") or {}).get("why"))
            return "HOLD"
        pl = MH.pair_ledger(self._mh_lots(market))
        un = pl["unmatched"]
        rec["true_inventory"] = {
            "qty": {s_: _s(st_["qty"][s_]) for s_ in C.SIDES},
            "unmatched": {s_: {k_: _s(v_) for k_, v_ in un[s_].items()}
                          for s_ in C.SIDES},
            "pending_other": len(st_["pending"])}
        residual = any(un[s_]["qty"] >= MH.MIN_QTY for s_ in C.SIDES)

        def done(result: str) -> None:
            for c_ in pair:
                r = rows.get(c_)
                if r is not None:
                    r["mh_recovery_done"] = result
            self._save_or_halt()

        if not residual:
            done("DONE_NO_RESIDUAL")
            rec.update(state="DONE", why="NO_UNMATCHED_INVENTORY")
            return "DONE"
        if not replan_now:
            #: the caller runs this step's set pass with the rung-only filter
            done("REPLAN_STEP")
            rec.update(state="REPLAN", why="UNMATCHED_INVENTORY_RUNGS_ONLY")
            return "REPLAN"
        if (getattr(self, "_c6_reentered", False) or not self._ledger_ok
                or self.halted_reason):
            #: not now: left pending, resumed (rung-only) at the next step
            rec.update(state="REPLAN_NEXT_STEP", why=(
                "ALREADY_REENTERED" if getattr(self, "_c6_reentered", False)
                else "LEDGER_HALTED"))
            return "REPLAN"
        done("REPLAN_SAME_CYCLE")
        rec.update(state="REPLAN", why="UNMATCHED_INVENTORY_RUNGS_ONLY")
        prev = getattr(self, "_mh_recovery_replan", None)
        self._mh_recovery_replan = market
        try:
            self._winwin_same_cycle(market, now, t_in_window_s, report,
                                    {"why": "MH_INIT_RECOVERY_REPLAN"})
        finally:
            self._mh_recovery_replan = prev
        w2 = report.get("winwin") if isinstance(report.get("winwin"), dict) else {}
        rec["replan"] = {
            "placed_kinds": w2.get("placed_kinds"), "why": w2.get("why"),
            "filter": (w2.get("maker_hybrid") or {}).get("recovery_filter")}
        w2["mh_init_recovery"] = rec
        return "REPLAN"

    def _mh_recovery_resume(self, market: str, now: Optional[dt.datetime],
                            t_in_window_s: Any,
                            report: Dict[str, Any]) -> Optional[str]:
        """At the start of a Win-Win step: a recovering pair (rows tagged
        `mh_recovery_pair`, not `mh_recovery_done`) is re-read by exact id
        before anything else acts. None when nothing is pending."""
        rows = self._ledger["orders"]
        phase = "RESUME"
        pair: List[str] = []
        for c_, r in sorted(rows.items()):
            if (r.get("market") == market and r.get("mh_recovery_pair")
                    and not r.get("mh_recovery_done")):
                for x in r["mh_recovery_pair"]:
                    if x not in pair:
                        pair.append(x)
        ended = None
        if not pair:
            #: DETECT (post-acceptance): an accepted initiating pair one of
            #: whose legs the venue ended unfilled without our cancel request
            #: (rejected / venue-cancelled) while its sibling is still open
            for c_, r in sorted(rows.items()):
                ids = r.get("mh_init_pair")
                if (r.get("market") != market or not ids
                        or r.get("mh_recovery_pair")):
                    continue
                mem = [rows.get(x) for x in ids]
                if any(m_ is None for m_ in mem):
                    continue
                gone = [x for x, m_ in zip(ids, mem)
                        if m_.get("state") == CANCELLED
                        and not m_.get("cancel_requested")
                        and (_dec(m_.get("filled_qty")) or ZERO) == 0]
                live = [x for x, m_ in zip(ids, mem)
                        if m_.get("state") not in TERMINAL]
                if gone and live:
                    pair, ended, phase = list(ids), gone, "DETECT_VENUE_ENDED"
                    for x in ids:
                        rows[x]["mh_recovery_pair"] = list(ids)
                    self._save_or_halt()
                    break
        if not pair:
            return None
        rec: Dict[str, Any] = {"phase": phase, "switch": MH_INIT_RECOVERY_ENV,
                               "pair": pair, "steps": []}
        if ended:
            rec["steps"].append({"step": "DETECT", "why":
                                 "SIBLING_ENDED_AT_VENUE_UNFILLED",
                                 "ended": ended})
        report.setdefault("mh_init_recovery", []).append(rec)
        return self._mh_recovery_advance(market, now, t_in_window_s, report,
                                         rec, pair, replan_now=False)

    def _mh_recovery_step(self, market: str, now: Optional[dt.datetime],
                          t_in_window_s: Any, report: Dict[str, Any]) -> None:
        """`_winwin_step` with MH_INIT recovery resumed first (flag only)."""
        self._mh_rec_inner = True
        res = None
        try:
            res = self._mh_recovery_resume(market, now, t_in_window_s, report)
            if res == "HOLD":
                self._mh_recovery_hold = market
            elif res == "REPLAN":
                self._mh_recovery_replan = market
            self._winwin_step(market, now, t_in_window_s, report)
        finally:
            self._mh_rec_inner = False
            self._mh_recovery_hold = None
            self._mh_recovery_replan = None
        if res is not None and isinstance(report.get("winwin"), dict):
            report["winwin"].setdefault("mh_init_recovery",
                                        report["mh_init_recovery"][-1])

    @staticmethod
    def _mh_recovery_filter(want: List[Dict[str, Any]], mcfg: Mapping[str, Any],
                            book: Any, flat: bool
                            ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """The recovery replan's wanted set: kept orders and exposure-
        reducing completion legs only (MH_RUNG / MH_COMPLETE), each
        post-only, at or below its side's best bid, its stated all-in pair
        cost <= completion_ceiling (>= pair_ceiling). Never an opening, an
        initiation or a ladder-down. Pure."""
        MH = _MH()
        doc: Dict[str, Any] = {"kept": [], "dropped": []}
        if flat:
            doc["why"] = "RECOVERY_FLAT_NO_REINIT"
            doc["dropped"] = [{"kind": w.get("kind"), "why": "FLAT"} for w in want]
            return [], doc
        qs = MH.quotes(book)
        ceil_ = mcfg.get("completion_ceiling", mcfg["pair_ceiling"])
        out = []
        for w in want:
            k = str(w.get("kind"))
            why = None
            if k.startswith("KEEP"):
                out.append(w)
                doc["kept"].append({"kind": k, "side": w.get("side"),
                                    "price": _s(w["price"]), "existing": True})
                continue
            pc = _dec(w.get("pair_cost"))
            if k not in MH_INIT_RECOVERY_KINDS:
                why = "NOT_EXPOSURE_REDUCING"
            elif w.get("post_only") is not True:
                why = "NOT_POST_ONLY"
            elif qs is None or w["price"] > qs[w["side"]]["bid"]:
                why = "ABOVE_BEST_BID_OR_BOOK_UNREADABLE"
            elif pc is not None and pc > ceil_:
                why = "ABOVE_CEILING"
            if why is None:
                out.append(w)
                doc["kept"].append({"kind": k, "side": w["side"],
                                    "price": _s(w["price"]), "qty": _s(w["qty"]),
                                    "pair_cost": w.get("pair_cost")})
            else:
                doc["dropped"].append({"kind": k, "side": w.get("side"),
                                       "price": _s(w["price"]), "why": why})
        doc["ceiling"] = _s(ceil_)
        return out, doc

    @staticmethod
    def _winwin_two_sided_on() -> bool:
        if (os.environ.get("L5_BTC5M_WINWIN_SEED") or "").strip() != "ON":
            return False
        from src import l5_btc5m_winwin_seed as WW
        cfg = WW.config()
        return cfg != WW.INVALID and WW.two_sided(cfg)

    def _winwin_limits(self) -> Dict[str, Any]:
        """The owner's window limits as configured on this lane (each only
        when set > 0); the module's two-sided limits are only tightened."""
        out: Dict[str, Any] = {}
        for k, v in (
                ("unmatched_usd", straddle_max_unmatched_usd(
                    getattr(self.params, "straddle_max_unmatched_usd", ZERO))),
                ("window_loss_usd", straddle_max_window_loss_usd(
                    getattr(self.params, "straddle_max_window_loss_usd", ZERO))),
                ("side_usd", straddle_max_side_usd(
                    getattr(self.params, "straddle_max_side_usd", ZERO))),
                ("exposure_usd", _dec(self.own_exposure_cap()))):
            if v is not None and v > ZERO:
                out[k] = v
        return out

    @staticmethod
    def _dyninv_cfg(tr: Dict[str, Any]) -> Any:
        """None unless L5_BTC5M_DYNAMIC_INVENTORY=ON exactly (then the
        module is not even imported); the params, or "INVALID"."""
        _eng = (os.environ.get("L5_BTC5M_C6_INTEGRATED") or "").strip() == "ON"
        if not _eng and (os.environ.get("L5_BTC5M_DYNAMIC_INVENTORY") or "").strip() != "ON":
            return None
        from src import l5_btc5m_dynamic_inventory as DI
        #: C6 INTEGRATED: one decision engine, this set step the only submitter
        dcfg = DI.engine_config() if _eng else DI.config()
        tr["dynamic_inventory"] = True
        return "INVALID" if dcfg == DI.INVALID else dcfg

    @staticmethod
    def _ww_observed_ok(st_, pending, cfg, dcfg):
        """Additional veto only. Creation-order retention still runs.
        Never treat an earlier floor as current funds, a position or a fill.
        A true reduction remains possible below the protected threshold.
        """
        peak = st_.get("ww_observed_peak")
        if peak is None:
            return True
        if dcfg is None:
            if cfg.get("mode") != "PCT":
                return True
            fraction = cfg["retain_frac"]
        else:
            if dcfg.get("retention") != "STRICT":
                return True
            fraction = dcfg["retain_frac"]
        from src import l5_btc5m_winwin_seed as WW
        qty, cost = st_["qty"], st_["cost"]
        need = min(peak * fraction, WW.floor(qty, cost))
        return min(WW.reserved(qty, cost, pending).values()) >= need

    @staticmethod
    def _winwin_reserve_ok(st_: Dict[str, Any], pending: List[Any],
                           cfg: Dict[str, Any], dcfg: Any,
                           lims: Dict[str, Any]) -> bool:
        from src import l5_btc5m_winwin_seed as WW
        if not Btc5mExecutor._ww_observed_ok(st_, pending, cfg, dcfg):
            return False
        if dcfg is None:
            return WW.set_reserve_ok(qty=st_["qty"], cost=st_["cost"],
                                     pending=pending, fills=st_["fills"],
                                     cfg=cfg)
        from src import l5_btc5m_dynamic_inventory as DI
        return DI.set_ok(st_["qty"], st_["cost"], pending, st_["fills"],
                         dcfg, lims)["ok"]
    def _keep_valid_resting(self, r: Mapping[str, Any], rem: Any,
                            left: List[Dict[str, Any]],
                            want: List[Dict[str, Any]], st_: Dict[str, Any],
                            pend: List[Any], cfg: Dict[str, Any], dcfg: Any,
                            lims: Dict[str, Any], f: Any, cap: Any,
                            tr: Dict[str, Any], ticks: int) -> Any:
        """KEEP VALID RESTING (KEEP_VALID_RESTING_ENV only). The wanted
        order `w` this resting order stands in for, or None (= the unchanged
        path: cancel by exact id, re-propose after confirmation).

        Kept only when ALL hold, judged on THIS step's state and proposal:
          * the proposer wants an order on the same side now (so its own
            cutoffs / phase / state rules admit buying that side) for at
            least the resting remainder -- never more quantity than is
            wanted now, and never in place of a restored whole complement;
          * the resting price is within `ticks` of the wanted price;
          * a resting price ABOVE the wanted one is at or under every price
            cap this step's proposal reports for that side (completion
            payoff cap, lot-complement cap, the ladder's top level); with no
            readable cap it is not kept;
          * the wanted set with `w` replaced by the resting order passes the
            same whole-set checks as the proposal: exposure cap, any-subset
            hard limits, protected floor / retention, and the extend profit
            guard for a rung.
        It only ever keeps an order already resting: it places nothing,
        raises no price and no quantity."""
        from src import l5_btc5m_winwin_seed as WW
        side, rp = r.get("side"), _dec(r.get("price"))
        if rp is None or rem is None or rem <= ZERO:
            return None
        band = WW.TICK * ticks
        cl = tr.get("cheap_ladder") if isinstance(
            tr.get("cheap_ladder"), dict) else {}
        for w in left:
            if w["side"] != side or rem > w["qty"]:
                continue
            if w.get("payoff_slot") and w["qty"] - rem >= cfg["min_qty"]:
                continue
            d = rp - w["price"]
            if abs(d) > band:
                continue
            if d > ZERO:
                caps: List[Any] = []
                cp = tr.get("completion_payoff")
                if isinstance(cp, dict) and cp.get("side") == side:
                    caps.append(_dec(cp.get("cap")))
                lc = cl.get("lot_complement")
                if isinstance(lc, dict) and lc.get("side") == side:
                    caps.append(_dec(lc.get("cap")))
                if w.get("kind") == "LADDER_RUNG":
                    lv = cl.get("levels") if cl.get("side") == side else None
                    caps.append(_dec(lv[0]) if lv else None)
                if not caps or any(c is None or rp > c for c in caps):
                    continue
            mine_ = (side, rem, rp, rem * f)
            rest_ = [(x["side"], x["qty"], x["price"], x["qty"] * f)
                     for x in want if x is not w]
            allo = list(pend) + rest_ + [mine_]
            qty, cost = st_["qty"], st_["cost"]
            if cap is not None and cost["UP"] + cost["DOWN"] + sum(
                    (q * p + fe for _, q, p, fe in allo), ZERO) > cap:
                continue
            if not WW.subset_risk(qty, cost, allo, lims)["ok"]:
                continue
            if not self._winwin_reserve_ok(st_, allo, cfg, dcfg, lims):
                continue
            if (w.get("kind") == "LADDER_RUNG" and _CPM().guard_on()
                    and not _CPM().guard_verdict(
                        qty, cost, list(pend) + rest_, [mine_],
                        _CPM().guard_retain()).get("ok")):
                continue
            tr.setdefault("kept_valid_resting", []).append({
                "side": side, "resting_px": _s(rp), "resting_rem": _s(rem),
                "wanted_px": _s(w["price"]), "wanted_qty": _s(w["qty"]),
                "wanted_kind": w.get("kind"), "band_ticks": ticks})
            return w
        return None

    def _open_fastmove(self, market: str, now: Optional[dt.datetime],
                       tr: Dict[str, Any]) -> Any:
        """OPENING FAST-MOVE FILTER (L5_BTC5M_OPEN_FASTMOVE_FILTER=ON only;
        None otherwise, with no state kept). Records the step's UP mid and
        reports skip=True when |mid now - mid at any point in the last
        lookback_s| > threshold (L5_BTC5M_OPEN_FASTMOVE_PARAMS, JSON
        {"threshold": 0.07, "lookback_s": 15}). The first observed step of a
        market is a WARMUP skip (one sample cannot show a move). Unreadable
        params, book or clock fail closed (skip). It only ever blocks a new
        initial acquisition (see `_winwin_set_step`)."""
        if (os.environ.get("L5_BTC5M_OPEN_FASTMOVE_FILTER") or "").strip() != "ON":
            return None
        out: Dict[str, Any] = {"skip": True}
        tr["open_fastmove"] = out
        try:
            raw = (os.environ.get("L5_BTC5M_OPEN_FASTMOVE_PARAMS") or "").strip()
            doc = json.loads(raw) if raw else {}
            if not isinstance(doc, dict) or set(doc) - {"threshold", "lookback_s"}:
                raise ValueError("keys")
            thr = D(str(doc.get("threshold", "0.07")))
            lb = D(str(doc.get("lookback_s", "15")))
            if not (thr.is_finite() and lb.is_finite()
                    and ZERO < thr <= D("1") and ZERO < lb <= D("300")):
                raise ValueError("bounds")
        except Exception:                                # noqa: BLE001
            out["why"] = "PARAMS_INVALID"
            return out
        out.update(threshold=_s(thr), lookback_s=_s(lb))
        bk = getattr(self, "_step_book", None)
        b = _dec(bk.get("bid")) if isinstance(bk, Mapping) else None
        a = _dec(bk.get("ask")) if isinstance(bk, Mapping) else None
        if now is None or b is None or a is None:
            out["why"] = "BOOK_OR_CLOCK_UNREADABLE"
            return out
        mid, ts = (b + a) / 2, D(str(now.timestamp()))
        hist = getattr(self, "_fastmove_hist", None)
        if hist is None:
            hist = self._fastmove_hist = {}
        prev = hist.get(market)
        h = [x for x in (prev or []) if ts - x[0] <= lb]
        h.append((ts, mid))
        hist[market] = h
        move = max(abs(mid - m) for _t, m in h)
        warm = prev is None
        if (os.environ.get("L5_BTC5M_C6_INTEGRATED") or "").strip() == "ON":
            #: C6 engine input (rest scoring): signed UP-mid change over the
            #: lookback (now - oldest sample kept); trace only otherwise
            out["signed_move"] = _s(mid - h[0][1])
        out.update(move=_s(move), samples=len(h), skip=warm or move > thr,
                   why="WARMUP" if warm else "FAST_MOVE" if move > thr else "OK")
        return out

    def _reject_retry_fault(self, market: str, withdrawn: str, st_: Mapping[str, Any],
                            report: Mapping[str, Any], proof: Dict[str, Any]) -> Optional[str]:
        """One new pair per market, never a resend. Both original IDs must
        still read terminal and unfilled. The durable ledger itself is the
        retry counter: any other attempted POST consumes the opportunity,
        including across a restart. A proven unsent abort spent no POST.
        """
        from src import l5_btc5m_winwin_seed as WW
        if (not self._ledger_ok or self.halted_reason or self.live_orders()
                or market in self._ledger["settled"] or not st_.get("ok")
                or st_["fills"] or st_["pending"]
                or any(st_[field].get(side) != ZERO
                       for field in ("qty", "cost") for side in C.SIDES)
                or any(report.get(k) for k in ("placed", "cancelled", "fills"))):
            return "NOT_FLAT"
        rows = {c: r for c, r in self._ledger["orders"].items()
                if r.get("market") == market and not (
                    r.get("presend_abort") and r.get("venue_order_id") is None
                    and r.get("state") == CANCELLED and _dec(r.get("filled_qty")) == ZERO)}
        if len(rows) != 2:
            return "PRIOR_SUBMISSIONS"
        vids = {r.get("venue_order_id") for r in rows.values()}
        if (withdrawn not in rows or {r.get("side") for r in rows.values()} != set(C.SIDES)
                or len(vids) != 2):
            return "PAIR_IDENTITY"
        for c, r in rows.items():
            vid = r.get("venue_order_id")
            canceled = c == withdrawn
            if (not self.owns(c) or r.get("client_order_id") != c
                    or not self.owns_venue_order_id(vid) or r.get("open_pair") != sorted(rows)
                    or r.get("reason") != WW.REASON or r.get("post_only") is not True
                    or r.get("state") != CANCELLED or r.get("uncertain_reason")
                    or r.get("presend_abort") or r.get("cancel_error")
                    or r.get("cancel_requested", False) is not canceled
                    or (canceled and _parse_utc(r.get("cancel_sent_at")) is None)
                    or r.get("venue_state") != ("ORDER_STATE_CANCELED" if canceled
                                                 else "ORDER_STATE_REJECTED")
                    or _dec(r.get("filled_qty")) != ZERO or _dec(r.get("filled_cost")) != ZERO):
                return "TERMINAL_PAIR_UNPROVEN"
        # Do not use the pre-decision account snapshot to certify flatness.
        # A net-zero position row may hide gross fills on both outcomes.
        started = self._now()
        try:
            for r in rows.values():
                vid = r["venue_order_id"]
                got = self.transport.order(vid)
                if (not isinstance(got, Mapping)
                        or _first(got, ("id", "orderId", "order_id")) != vid
                        or got.get("state") != r["venue_state"]
                        or _dec(got.get("cumQuantity")) != ZERO
                        or _dec(got.get("leavesQuantity")) != ZERO
                        or ("quantity" in got and _dec(got["quantity"]) != _dec(r["qty"]))
                        or _first(got, ("marketSlug", "market_slug", "market", "slug"))
                        not in (None, market)):
                    return "TERMINAL_READ_MISMATCH"
            snapshot = self.open_reject_account(market)
            if not snapshot:
                return "ACCOUNT_UNREADABLE"
            opened, positions = snapshot
            for listing in (opened, positions):
                if not isinstance(listing, (list, tuple)):
                    return "ACCOUNT_UNREADABLE"
                for row in listing:
                    slug = _first(row, ("marketSlug", "market_slug", "market", "slug"))
                    if not isinstance(slug, str) or slug.strip() in ("", market):
                        return "ACCOUNT_NOT_FLAT"
            if any(_first(r, ("id", "orderId", "order_id")) in vids
                   or _first(r, ("clientOrderId", "client_order_id")) in rows for r in opened):
                return "ACCOUNT_ORDER_MISMATCH"
        except Exception:                                      # noqa: BLE001
            return "RECONCILE_FAILED"
        fresh = self._open_redecide_full_book()
        if fresh.get("why") or fresh["sized"].get("ok") is not True:
            return "FRESH_BOOK_UNVERIFIED"
        book = fresh["book"]
        from src import l5_live_safety as _SAFE
        if (book.get("price_source") != "AUTH_WS"
                or _dec(book["age_s"]) > _SAFE.AUTH_PRICING_MAX_STREAM_AGE_S):
            return "FRESH_BOOK_UNVERIFIED"
        # The four reconciliation reads may span many depth updates. Size
        # the new proposal on this whole fresh book, never the old sizes.
        for key in ("bid", "ask"):
            if _dec(book.get("auth_" + key)) != _dec(book[key]):
                return "AUTH_PRICE_MISMATCH"
            if (getattr(self, "_open_redecide_inner", False)
                    and _dec(self._step_book.get(key)) != _dec(book[key])):
                return "QUOTE_MOVED_AGAIN"
            if (_dec(book.get(key + "_shares")) or ZERO) <= ZERO:
                return "MISSING_DEPTH"
        checked = self._now()
        if (started is None or checked is None
                or not 0 <= (checked - started).total_seconds() <= STEP_ACCOUNT_SNAPSHOT_MAX_AGE_S):
            return "RECONCILE_STALE"
        fault = self.arming_refusal(market, checked)
        if fault:
            return fault
        if self._step_acct_armed:
            self._step_acct_rows = (started.timestamp(), tuple(opened), tuple(positions))
        proof.update(book=book, checked=checked)
        return None

    def _winwin_set_step(self, market: str, now: Optional[dt.datetime],
                         t_in_window_s: Any, report: Dict[str, Any],
                         tr: Dict[str, Any], mine: List[Any],
                         others: List[Any], st_: Dict[str, Any],
                         cfg: Dict[str, Any]) -> None:
        """TWO-SIDED OPEN (only with two_sided_open in PAIR mode).

        At most ONE resting order of this mode PER SIDE (slot 8 UP, slot 9
        DOWN), never more than the executor's hard `max_live_orders`, and
        none while any other order of ours is open in this market. Before a
        set is kept or any order of it placed, the settlement payoff of
        every subset of the outstanding orders filling (each at every fill
        level on the clip grid) on top of venue-confirmed inventory must stay
        inside the unmatched, window-loss, per-side and exposure limits
        (`WW.subset_risk`); a set that fails is cancelled by exact id. Every
        placement still goes through `_place` (post-only guard, exposure cap
        reserving all resting notional, arming chain, reservation)."""
        from src import l5_btc5m_winwin_seed as WW
        queue_only = None
        tr["two_sided"] = True
        if getattr(self, "_mh_recovery_hold", None) == market:
            #: MH_INIT PARTIAL RECOVERY (flag only): an initiating pair's
            #: order is not yet reconciled terminal by exact id -- nothing new
            #: is placed or withdrawn here; its reservation stays held
            tr["why"] = "MH_INIT_RECOVERY_HOLD"
            tr["placed_kinds"] = []
            tr["placed"] = False
            return
        if isinstance(report.get("accumulation_eval"), dict):
            #: WINWIN owns placement here; the core's evaluation is a trace
            report["accumulation_eval"]["advisory"] = True
            report["accumulation_eval"]["placement_owner"] = "WINWIN"
        lims = self._winwin_limits()
        f = cfg.get("maker_fee_per_share") or ZERO
        want: List[Dict[str, Any]] = []
        dcfg = self._dyninv_cfg(tr)
        if _MH().on():
            #: MAKER-FIRST HYBRID: its own retention (SPLIT_BUDGET default)
            #: replaces the lane's for the whole outstanding set; the hard
            #: limits are unchanged and still bind every leg
            dcfg = self._mh_dcfg(tr)
        if dcfg == "INVALID":
            #: fail closed: no placement; cancels of our own orders still run
            tr["why"] = "DYNINV_PARAMS_INVALID"
            st_ = dict(st_, ok=False, detail={"why": "DYNINV_PARAMS_INVALID"})
            dcfg = None
        #: SIMPLE RULES (L5_BTC5M_SIMPLE_RULES=ON only; `_sr` False = every
        #: line below evaluates exactly as before)
        _cycle = os.getenv(POSITION_CYCLE_ENV) == "ON"
        _sr = simple_rules_on()
        if _sr and simple_rules_fault(dcfg) is not None:
            #: fail closed, as above: with another proposer on, or without
            #: the STRICT 0.5 retention, nothing is proposed or placed
            tr["why"] = simple_rules_fault(dcfg)
            st_ = dict(st_, ok=False, detail={"why": tr["why"]})
        reject_retry = False
        stops = []
        if (os.getenv("L5_BTC5M_OPEN_KEEP_BID") == "ON"
                and WW.wholepos_surplus_on() and st_.get("ok")
                and not st_["fills"] and not any(st_["qty"].values())):
            stops = [(c, r) for c, r in self._ledger["orders"].items()
                     if r.get("market") == market and r.get("open_keep_bid_stop")]
            if (len(stops) == 1 and _reject_retry_on()
                    and stops[0][1].get("open_reject_orphan") is True
                    and stops[0][1]["open_keep_bid_stop"] in (
                        "OPEN_KEEP_BID_BOOK_STALE", "OPEN_PAIR_ORPHAN_WITHDRAWN")):
                # Keep the original stop in the ledger. It cannot cancel
                # a different linked retry already resting as a pair.
                working = sorted(c for c, _ in mine)
                if (len(working) == 2 and stops[0][0] not in working
                        and all(r.get("open_pair") == working for _, r in mine)):
                    stops = []
                elif not mine and not others:
                    proof: Dict[str, Any] = {}
                    reason = self._reject_retry_fault(market, stops[0][0], st_, report, proof)
                    if reason is None:
                        checked = proof["checked"]
                        elapsed = _dec(t_in_window_s)
                        if now is None or checked < now or elapsed is None:
                            reason = "CLOCK_UNVERIFIED"
                        else:
                            # Re-evaluate every opening gate, including time,
                            # movement, sizing and reserve, AFTER reconciliation.
                            t_in_window_s = float(elapsed) + (checked - now).total_seconds()
                            now, self._step_book = checked, proof["book"]
                            gate = _MH().open_gate_config()
                            if gate is not None:
                                self._open_gate = _MH().open_gate(gate, t_in_window_s, self._step_book)
                                report["open_gate"] = self._open_gate
                            reject_retry = True
                    tr["open_reject_retry"] = reason or "VERIFIED"
        fm = self._open_fastmove(market, now, tr)
        if not st_.get("ok"):
            tr["why"] = "STATE:%s" % (st_.get("detail") or {}).get("why")
        else:
            _bk = getattr(self, "_step_book", None)
            _own = [(r.get("side"), (_dec(r.get("qty")) or ZERO)
                     - (_dec(r.get("filled_qty")) or ZERO), _dec(r.get("price")))
                    for _c, r in mine]
            _pend = []
            for p_ in st_["pending"]:
                if p_[:3] in _own:
                    _own.remove(p_[:3])
                    continue
                _pend.append(p_)
            cap = _dec(self._ww_cap_usd())
            _mine_rest = [(r.get("side"), (_dec(r.get("qty")) or ZERO)
                           - (_dec(r.get("filled_qty")) or ZERO),
                           _dec(r.get("price")))
                          for _c, r in mine if not r.get("cancel_requested")]
            #: BOUNDED LOSS-CAP COMPLETION: default OFF -> propose_set is
            #: called exactly as before; INVALID config -> OFF, traced
            _lc = WW.losscap_config()
            _lc_kw = {}
            if _lc == WW.INVALID:
                tr["losscap_config"] = "INVALID_OFF"
            elif _lc:
                _sp = getattr(self, "_step_p", None) or (None, None)
                _lc_kw = {"losscap": _lc, "p_up": _sp[0], "p_age_s": _sp[1]}
            if WW.wholepos_surplus_on():
                #: WHOLEPOS_SURPLUS (default off): the step's model p for
                #: the surplus-funded add economics (read-only input)
                _sp = getattr(self, "_step_p", None) or (None, None)
                _lc_kw.setdefault("p_up", _sp[0])
                _lc_kw.setdefault("p_age_s", _sp[1])
                #: r3: own orders whose cancel is requested but not yet
                #: confirmed can still fill -- the surplus floor counts
                #: them at their worst (read-only; nothing else sees it)
                WW.SURPLUS_STATE["inflight"] = [
                    (r.get("side"), (_dec(r.get("qty")) or ZERO)
                     - (_dec(r.get("filled_qty")) or ZERO),
                     _dec(r.get("price")),
                     ((_dec(r.get("qty")) or ZERO)
                      - (_dec(r.get("filled_qty")) or ZERO)) * (_dec(f) or ZERO))
                    for _c, r in mine if r.get("cancel_requested")
                    and _dec(r.get("price")) is not None
                    and (_dec(r.get("qty")) or ZERO)
                    > (_dec(r.get("filled_qty")) or ZERO)]
            from src import l5_btc5m_base2 as B2
            if _cycle:
                _cn = cycle_window_counts(self._ledger["orders"], market)
                sent, aborts = _cn["sent"], _cn["aborted"]
                _capn = window_order_cap()[0] or 0
                confirmed = [(r["side"], D(r["qty"]) - D(r["filled_qty"]), D(r["price"]))
                             for _, r in mine if self._prepair_confirmed(r)]
                quote = getattr(self, "_if_quote", None) or {}
                # A confirmed recovery is a state transition. Its loss
                # allowance never funds a subsequent maker order.
                recovered = any(
                    r.get("reason") == TAKER_OPEN_COMPLETE_REASON
                    and (_dec(r.get("filled_qty")) or ZERO) > 0
                    for _, r in self._taker_open_rows(market))
                _rfee = self.cycle_recovery_fee(market)
                _fee_stop = _rfee["state"] in (RECOVERY_FEE_UNVERIFIED, RECOVERY_FEE_EXCEEDED)
                _cbook = self._inventory_first_book(now)
                _cfees = self._inventory_first_fees(max(f, st_["cfg"]["maker_fee_per_share"]))
                #: WINWIN_SURPLUS_REENTRY_V1: only with its own setting, past
                #: the fourth send, from a confirmed eligible state. `_re`
                #: None = the planner is called exactly as without the rule.
                _re = _rtr = None
                _ren, _rebad = cycle_reentry_limit()
                if _rebad or _ren is not None:
                    _rst = "REENTRY_SETTING_INVALID" if _rebad else \
                        self._cycle_reentry_state(market, t_in_window_s)
                    _rtr = {"reentry_setting": os.getenv(CYCLE_REENTRY_ENV),
                            "reentry_state": _rst or "ELIGIBLE"}
                    try:
                        _rcn = cycle_reentry_counts(self._ledger["orders"], market)
                        _rtr.update(reentry_sent=_rcn["sent"],
                                    reentry_left=max(0, (_ren or 0) - _rcn["sent"]))
                        if (_rst is None and max(0, _capn - sent) == 0
                                and aborts < WINDOW_ABORT_LIMIT and not _fee_stop):
                            from src import l5_btc5m_inventory_first as IF
                            _rin = self._cycle_reentry_inputs(market)
                            _re = {"qty": CYCLE_REENTRY_QTY,
                                   "floor": _rin["qty"][C.UP] - sum(
                                       _rin["cost_incl_fees"].values()),
                                   "stake_left": CYCLE_REENTRY_WINDOW_USD - _rcn["stake_usd"],
                                   "retain": D("0.5")}
                            self._cycle_reentry_ctx = {
                                "market": market, "t": t_in_window_s, "fees": _cfees,
                                "book": _cbook, "retain_frac": cfg["retain_frac"],
                                "ceiling": IF.complement_ceiling(
                                    cfg, WW.lot_complement_ceiling())}
                    except Exception:                          # noqa: BLE001
                        _re, self._cycle_reentry_ctx = None, None
                        _rtr["reentry_state"] = "REENTRY_UNREADABLE"
                want, ptr = WW.position_cycle(
                    qty=st_["qty"], cost=st_["cost"], fills=st_["fills"],
                    pending=_pend, own=_mine_rest, confirmed=confirmed,
                    book=_cbook, t=t_in_window_s,
                    cap=cap, cfg=cfg, limits=lims, peak=st_.get("ww_observed_peak", ZERO),
                    fees=_cfees,
                    recovered=recovered, no_new_risk=_fee_stop,
                    slots=1 if _re is not None else (
                        0 if aborts >= WINDOW_ABORT_LIMIT or _fee_stop else max(
                            0, _capn - sent)),
                    **({"reentry": _re} if _re is not None else {}),
                    reduce_left=(0 if _cn["aborted_reducing"] >= WINDOW_ABORT_LIMIT else max(
                        0, _capn + CYCLE_REDUCING_SEND_BUDGET - sent)),
                    replace_left=max(0, CYCLE_UNFILLED_REPLACE_LIMIT - _cn["replaced"]),
                    replaces=tuple(s_ for s_ in C.SIDES if cycle_replaces_unfilled(
                        self._ledger["orders"], market, s_)),
                    unsettled=bool(others or _own or len(mine) != len(_mine_rest)
                                   or any(r.get("state") != LIVE for _, r in mine)),
                    stable=not quote.get("need") or all(quote.get("stable", {}).get(s)
                                                         for s in C.SIDES))
                #: LIVENESS HOLD, CONTINUED. The step(s) right after a
                #: liveness-only refusal have a fresh book that is not yet
                #: shown stable: the planner proposes nothing, and an empty
                #: proposal withdrew the cover the hold had just kept. The
                #: same cover (re-proved against the confirmed inventory)
                #: stays until the quote is stable; nothing is placed or
                #: re-priced meanwhile. Any other planner outcome ends it.
                self._cycle_lh_now = set()
                if (ptr.get("why") == "FRESH_STABLE_BOOK_REQUIRED" and not want
                        and getattr(self, "_cycle_lh", None) == market):
                    self._cycle_lh_now = cycle_cover_rows(
                        self._safe_inventory(market), mine, t_in_window_s, WW.REASON)
                    if self._cycle_lh_now:
                        ptr["cycle_liveness_hold"] = sorted(self._cycle_lh_now)
                #: THE HOLD ENDS on the first fresh AND stable quote. When the
                #: planner, deciding on that quote, leaves the same cover
                #: resting (checked after the diff below), the obligation
                #: "next send only on a stable quote" is met by that
                #: decision exactly as by the re-send it replaces. Otherwise
                #: the obligation stays.
                self._cycle_lh_end = set()
                if (not self._cycle_lh_now and getattr(self, "_cycle_lh", None) == market
                        and ptr.get("why") != "FRESH_STABLE_BOOK_REQUIRED"
                        and quote.get("need") and all(
                            quote.get("stable", {}).get(s) for s in C.SIDES)):
                    self._cycle_lh_end = cycle_cover_rows(
                        self._safe_inventory(market), mine, t_in_window_s, WW.REASON)
                if not self._cycle_lh_now:
                    self._cycle_lh = None
                ptr.update(position_cycle=True, sent=sent, local_aborts=aborts,
                           reducing_sent=_cn[CYCLE_REDUCE], replaced=_cn["replaced"],
                           taker_attempts=_cn[CYCLE_TAKER], recovery_fee=_rfee)
                if _rtr is not None:
                    ptr.update(_rtr)
            elif _sr:
                #: SIMPLE RULES: replaces only the proposal; every check
                #: below and in `_place` still runs on it unchanged
                _chk = getattr(self, "_now", None)
                want, ptr = _SR().propose(
                    qty=st_["qty"], cost=st_["cost"], fills=st_["fills"],
                    pending=_pend, own=_mine_rest,
                    book=simple_rules_book(
                        _bk, now, _chk() if callable(_chk) else None),
                    t_in_window_s=t_in_window_s, cfg=cfg, dcfg=dcfg,
                    limits=lims, cap_usd=cap, fee=f,
                    **simple_rules_inputs(
                        mine, f, cfg, getattr(self, "_ww_comb_fb", None),
                        market, now))
            elif _MH().on():
                #: MAKER-FIRST HYBRID (L5_BTC5M_MAKER_HYBRID=YES only):
                #: replaces only the proposal; every check below and in
                #: `_place` still runs on it unchanged
                want, ptr = self._mh_propose(
                    market, now, t_in_window_s, st_, _pend, mine, lims, f,
                    cfg, dcfg)
            elif B2.on() and not (dcfg is not None and dcfg.get("engine")):
                #: opening-filter history (in memory; a restart starts an
                #: empty lookback, so a filter that is ON refuses to open)
                _filt = B2.filter_config()
                _h = self.__dict__.setdefault("_b2_hist", {}).setdefault(market, [])
                _tw = _dec(t_in_window_s)
                if _h and _tw is not None and _dec(_h[-1][0]) > _tw:
                    del _h[:]                     # a new window

                #: BASE2 PAIR-FIRST SCHEDULE (default OFF): replaces only
                #: the proposal; every check below and in _place still runs
                want, ptr = B2.propose_base2(
                    qty=st_["qty"], cost=st_["cost"], pending=_pend,
                    book=dict(_bk) if isinstance(_bk, Mapping) else None,
                    t_in_window_s=t_in_window_s, own=_mine_rest,
                    limits=lims, cap_usd=cap, fee=f,
                    losscap=_lc if _lc and _lc != WW.INVALID else None,
                    hist=list(_h), filt=_filt)
                if isinstance(_bk, Mapping) and _tw is not None:
                    _h.append((_tw, _bk.get("bid"), _bk.get("ask")))
                    del _h[:-60]
            elif dcfg is not None:
                #: DYNAMIC INVENTORY (L5_BTC5M_DYNAMIC_INVENTORY=ON only)
                from src import l5_btc5m_dynamic_inventory as DI
                _ekw = ({"fast_move": fm,
                         "p_up": (getattr(self, "_step_p", None) or (None,))[0]}
                        if dcfg.get("engine") else {})
                if dcfg.get("engine") and WW.wholepos_surplus_on():
                    #: WHOLEPOS_SURPLUS (default off): the step's p age too
                    _ekw["p_age_s"] = (getattr(self, "_step_p", None)
                                       or (None, None))[1]
                if dcfg.get("engine") and WW.completion_payoff_on():
                    #: COMPLETION PAYOFF (default OFF): seconds each own
                    #: resting order has rested, for the re-price dwell
                    _ekw["own_age"] = self._winwin_own_age(mine, now)
                if (dcfg.get("engine") and os.getenv(WW.PREPAIR_ACCUM_ENV) == "ON"
                        and not _TO().on()
                        and (os.getenv(WW_OPEN_TAKER_ENV) != "ON"
                             or self._ww_combined_adds_ok(market, tr))
                        and len(_mine_rest) == len(mine)):
                    # Maker only. No extension while withdrawing a leg.
                    _ekw["prepair"] = True
                want, ptr = (DI.engine if dcfg.get("engine") else DI.propose)(
                    qty=st_["qty"], cost=st_["cost"], pending=_pend,
                    fills=st_["fills"],
                    book=dict(_bk) if isinstance(_bk, Mapping) else None,
                    t_in_window_s=t_in_window_s, cfg=cfg, dcfg=dcfg,
                    limits=lims, own=_mine_rest, cap_usd=cap, **_ekw)
            else:
                want, ptr = WW.propose_set(
                    qty=st_["qty"], cost=st_["cost"], pending=_pend,
                    fills=st_["fills"],
                    book=dict(_bk) if isinstance(_bk, Mapping) else None,
                    t_in_window_s=t_in_window_s, cfg=cfg, cap_usd=cap,
                    limits=lims, own=_mine_rest, **_lc_kw)
            tr.update(ptr)
            _cl = None if (_cycle or _MH().on() or _sr) else WW.cheap_ladder_config()
            if _cl == WW.INVALID:
                tr["cheap_ladder"] = {"on": False, "why": "PARAMS_INVALID_OFF"}
            elif _cl is not None:
                #: CHEAP-SIDE LADDER (L5_BTC5M_WW_CHEAP_LADDER, default unset):
                #: replaces only the proposal; the reserve check below, the
                #: slot bound and every per-leg check in `_place` still run
                want, tr["cheap_ladder"] = self._winwin_cheap_ladder(
                    market, want, st_, _pend, _mine_rest, mine,
                    t_in_window_s, cfg, dcfg, lims, f, cap, _cl,
                    (lambda v: None if v == WW.INVALID else v)(
                        WW.lot_complement_ceiling()), book_at=now)
            _pk = None if _sr else _PK().config()
            if _pk is not None and want:
                #: PROFIT KEEP rule 1 (default unset): cut or drop, never
                #: add; `_place` checks every surviving order again
                want, tr["profit_keep"] = _PK().shape(
                    _pk, want, pending=_pend, fee=f,
                    min_qty=max(cfg["min_qty"], _PK().MIN_QTY),
                    **self._profit_keep_state(st_))
            # Pre-pair fills change the deficit before the ordinary post-pair
            # ladder takes over. Apply the gap rule to the final proposal,
            # including late completion-only steps and restarts.
            if (dcfg and dcfg.get("engine") and dcfg.get("speculative") == "ON"
                    and os.getenv(WW.PREPAIR_ACCUM_ENV) == "ON" and WW.wholepos_sizing_on()
                    and os.getenv(WW.FINISH_GAP_ENV) in ("ON", "REPAIR")
                    and not _pend and not WW.opening_established(st_["qty"], cfg)
                    and st_["qty"]["UP"] != st_["qty"]["DOWN"]):
                # An ID in the submission response is not confirmation.
                # Use the normal exact-ID poll, including after a restart.
                confirmed = [(r["side"], D(r["qty"]) - D(r["filled_qty"]), D(r["price"]))
                             for _, r in mine if self._prepair_confirmed(r)]
                want, tr["prepair_coverage"] = WW.prepair_coverage(
                    orders=want, qty=st_["qty"], cfg=cfg, confirmed=confirmed)
                if (tr.get("prepair") or {}).get("admitted") and not any(
                        w.get("prepair_add") for w in want):
                    tr["prepair"].update(admitted=False, reason=tr["prepair_coverage"]["why"])
            #: protected floor, judged on the set the controller WANTS
            #: (every other outstanding order + the wanted set), not on the
            #: orders it is about to replace: a set that would breach is
            #: never placed (so it is not placed one step and cancelled the
            #: next), and once a residual fill has put the filled floor
            #: below the high-water threshold, a COMPLETE that cannot lower
            #: it in any fill subset is still allowed (WW.set_reserve_ok)
            if want and not self._winwin_reserve_ok(
                    st_, list(_pend) + [(w["side"], w["qty"], w["price"],
                                         w["qty"] * f) for w in want],
                    cfg, dcfg, lims):
                tr["why"] = "RESERVE_BREACH_CANCEL"
                want = []
            # At-bid opening only. The runner checked this snapshot before the
            # exact-ID polls. Count their elapsed time before keeping bids.
            if (os.getenv("L5_BTC5M_OPEN_KEEP_BID") == "ON"
                    and WW.wholepos_surplus_on() and not _pend
                    and min(st_["qty"].values()) == ZERO):
                flat = not st_["fills"] and not any(st_["qty"].values())
                if reject_retry:
                    reject_retry = (len(want) == 2 and {w.get("side") for w in want} == set(C.SIDES)
                                    and all(w.get("kind") == "OPEN_2S" and w.get("post_only") is True
                                            and ZERO < (_dec(w.get("qty")) or ZERO)
                                            <= _dec(_bk["bid_shares" if w["side"] == C.UP
                                                        else "ask_shares"]) for w in want))
                    tr["open_reject_retry"] = "ELIGIBLE" if reject_retry else "NO_SIZED_MAKER_PAIR"
                if stops and not reject_retry:
                    tr["why"] = "OPEN_KEEP_BID_REOPEN_BLOCKED"
                    want = []
                # A stale-on-arrival book that already removed the entire
                # proposal follows the ordinary cancellation/fresh retry path.
                elif want and any(r.get("open_pair") for _, r in mine):
                    from src import l5_live_safety as _SAFE
                    age = _dec(_bk.get("age_s")) if isinstance(_bk, Mapping) else None
                    checked = self._now()
                    limit = min(_SAFE.AUTH_PRICING_MAX_STREAM_AGE_S, WW.wholepos_stale_s())
                    stop = None
                    if not _sr and (
                            age is None or age < ZERO or WW.bid_of("UP", _bk) is None
                            or now is None or checked is None or checked < now
                            or age + D(str((checked - now).total_seconds())) > limit):
                        stop = "OPEN_KEEP_BID_BOOK_STALE"
                    elif (flat and len(mine) == 2
                          and not all(self._prepair_confirmed(r)
                                      and r.get("venue_state") == "ORDER_STATE_NEW"
                                      for _, r in mine)):
                        stop = "OPEN_KEEP_BID_PAIR_UNCONFIRMED"
                    if stop:
                        if (not flat and len(want) == len(mine) == 1
                                and os.getenv(OPEN_QUEUE_ENV) == "ON"
                                and stop == "OPEN_KEEP_BID_BOOK_STALE"
                                and now is not None and checked is not None and checked >= now
                                and age is not None and ZERO <= age <= limit):
                            # Never reinsert this proposal into the send set.
                            queue_only = want[0]
                        tr["why"] = stop
                        want = []
                        if flat:
                            # These orders were sent. Preserve their states and
                            # persist the flat-only stop before exact-ID cancels.
                            for _, r in mine:
                                r["open_keep_bid_stop"] = stop
                            self._save_or_halt()
        _orph = (open_pair_orphan(mine, self._ledger["orders"], st_)
                 if open_pair_or_skip_on() and open_pair_prevalidate_on()
                 else None)
        if _orph is not None:
            #: PRE-VALIDATE (5): the opening pair's sibling ended at the
            #: venue unfilled without our cancel (rejected / venue-cancelled
            #: after acceptance) while this leg still rests unfilled and the
            #: window is flat: withdraw it by exact id, place nothing now
            tr["open_pair_orphan"] = _orph
            retry_source = (_reject_retry_on() and WW.wholepos_surplus_on()
                            and _orph["sibling_venue_state"] == ["ORDER_STATE_REJECTED"])
            if retry_source:
                # The quote can age out during polling in the very step
                # that finds the rejection. Never relax a contradictory
                # leaves read, an unconfirmed pair, or another order's stop.
                orphan = self._ledger["orders"][_orph["withdraw"]]
                tr["open_reject_stop"] = orphan.get("open_keep_bid_stop")
                orphan.setdefault("open_keep_bid_stop", "OPEN_PAIR_ORPHAN_WITHDRAWN")
                if (self._prepair_confirmed(orphan)
                        and orphan.get("venue_state") == "ORDER_STATE_NEW"):
                    orphan["open_reject_orphan"] = True
            res = self._cancel(_orph["withdraw"], now, report["fills"])
            if retry_source:
                self._save_or_halt()
            if res.get("refused"):
                report["refused"].append(
                    {"order": {"op": "CANCEL", "id": _orph["withdraw"]},
                     "reason": res["refused"]})
            else:
                report["cancelled"].append(res)
            tr["why"] = "OPEN_PAIR_ORPHAN_WITHDRAWN"
            tr["placed_kinds"] = []
            tr["placed"] = False
            return
        keep: List[Any] = []
        left = list(want)
        cancelled = []
        _mt = 0 if _sr or _cycle else _LAT().reprice_min_ticks()
        _pwait = None if _sr or _cycle else _MH().open_patient_wait_s()
        _sc = {"ok": bool(mine), "fills0": len(report["fills"])}
        _kvr = None if _sr or _cycle else keep_valid_resting_ticks()
        #: OPENING SIBLING RESYNC (L5_BTC5M_OPEN_SIBLING_RESYNC=ON only)
        _rsync = None
        if want and open_sibling_resync_on():
            _rsync = open_sibling_stale(
                mine, want,
                [r_ for r_ in self._ledger["orders"].values()
                 if r_.get("market") == market
                 and r_.get("reason") == WW.REASON], st_,
                getattr(self, "_step_book", None))
            if _rsync is not None:
                tr["open_sibling_resync"] = _rsync
        #: OPENING PARTIAL-FILL QUEUE PRESERVATION
        #: (L5_BTC5M_OPEN_KEEP_PARTIAL=ON only; default: `_kp` empty and
        #: every line below unchanged)
        _kp: Dict[str, Any] = {}
        if want and st_.get("ok") and open_keep_partial_on() and not (_sr or _cycle):
            def _kp_risk(legs: List[Any]) -> Tuple[bool, Any]:
                #: the ACTUAL outstanding set: every other order + both
                #: opening remainders at their real sizes
                allo = list(_pend) + [(s_, q_, p_, q_ * f)
                                      for s_, q_, p_ in legs]
                rk = WW.subset_risk(st_["qty"], st_["cost"], allo, lims)
                if not rk["ok"]:
                    return False, {"why": "SUBSET_RISK",
                                   "breach": rk["breach"]}
                if not self._winwin_reserve_ok(st_, allo, cfg, dcfg, lims):
                    return False, {"why": "RESERVE"}
                return True, None
            _kst, _kq = self._open_keep_state(market, st_, cfg)
            _kp, _kpt = open_keep_partial(mine, want, st_["qty"], _pend,
                                          _kst, _kq, _kp_risk)
            if _kp and _rsync is not None and _rsync.get("withdraw") in _kp:
                _kp, _kpt = {}, dict(_kpt, why="SIBLING_RESYNC_WITHDRAWS")
            if _kpt is not None:
                tr["open_keep_partial"] = _kpt
        #: POSITION CYCLE, THE RESTING OPENING PAIR IS A UNIT (stricter only;
        #: no limit, price or size changes). While flat with both opening
        #: legs resting and unfilled, one leg was cancelled alone to be
        #: re-quoted a step later: the sibling then rested at the bid for a
        #: whole step with nothing on the other side, and a fill in between
        #: stranded the window by our own cancel, spending a chronological
        #: send and an unfilled-replace on the re-quote. Now: when exactly
        #: one leg would move and the move is only an upward chase of the
        #: same quantity, BOTH legs stay (the cheaper, already-checked order
        #: keeps resting; nothing is sent). In every other one-leg case
        #: BOTH legs are withdrawn together and the pair is re-proposed.
        #: SCOPE: only while the window's whole unfilled-replace allowance is
        #: unused, i.e. the planner was free to move both legs and chose to
        #: move one. Once a replace was spent the planner may be moving one
        #: leg because one replace is all that is left; that re-send is the
        #: existing bounded behaviour (tests/test_l5_btc5m_cycle_budgets.py::
        #: test_unfilled_opening_is_not_resent_past_the_bound) and is left
        #: exactly as it was.
        _unit_keep: Dict[str, Any] = {}
        _unit_withdraw = False
        if (_cycle and len(mine) == 2 and st_.get("ok") and not _pend
                and CYCLE_UNFILLED_REPLACE_LIMIT >= 2
                and cycle_window_counts(self._ledger["orders"], market)["replaced"] == 0
                and st_["qty"]["UP"] == ZERO == st_["qty"]["DOWN"] and not st_["fills"]
                and {r_.get("side") for _c, r_ in mine} == set(C.SIDES)
                and all(r_.get("state") == LIVE and not r_.get("cancel_requested")
                        and r_.get("post_only") is True and r_.get("venue_order_id")
                        and _dec(r_.get("filled_qty")) == ZERO for _c, r_ in mine)):
            _ux, _um = [], []
            for c_, r_ in mine:
                w_ = [w for w in want if w.get("side") == r_.get("side")]
                if (len(w_) == 1 and w_[0]["qty"] == _dec(r_.get("qty"))
                        and w_[0]["price"] == _dec(r_.get("price"))):
                    _ux.append(c_)
                else:
                    _um.append((c_, r_, w_))
            if len(_ux) == 1 and len(_um) == 1:
                c_, r_, w_ = _um[0]
                _rp = _dec(r_.get("price"))
                if (len(want) == 2 and len(w_) == 1 and _rp is not None
                        and w_[0]["qty"] == _dec(r_.get("qty"))
                        and w_[0].get("post_only") is True and w_[0]["price"] > _rp):
                    _unit_keep[c_] = w_[0]
                else:
                    _unit_withdraw = True
                tr["open_pair_unit"] = {
                    "action": "KEEP_BOTH" if _unit_keep else "WITHDRAW_BOTH",
                    "side": r_.get("side"), "resting_px": r_.get("price"),
                    "wanted_px": str(w_[0]["price"]) if len(w_) == 1 else None}
        for coid, r in mine:
            rem = (_dec(r.get("qty")) or ZERO) - (_dec(r.get("filled_qty")) or ZERO)
            hit = next((w for w in left if w["side"] == r.get("side")
                        and w["price"] == _dec(r.get("price"))
                        and rem <= w["qty"]
                        #: PAYOFF-RANKED SLOTS (key absent unless that
                        #: switch is on): a restored whole complement is
                        #: not stood in for by a smaller resting rung at
                        #: the same price; the rung is withdrawn by exact
                        #: id and the complement placed after confirmation
                        and not (w.get("payoff_slot")
                                 and w["qty"] - rem >= cfg["min_qty"])),
                       None)
            # Retain only the original confirmed sibling. No new order or
            # higher limit. The authorized fallback runs before this loop.
            if (hit is None and STRATEGY == ORIGIN.BTC5M and os.getenv(OPEN_QUEUE_ENV) == "ON"
                    and len(mine) == 1 and not _pend
                    and (queue_only is not None or len(left) == len(want) == 1)
                    and not _rsync and not _kp and r.get("opening_queue_verified")
                    and r.get("state") == LIVE and not r.get("cancel_requested")
                    and r.get("post_only") is True and r.get("venue_order_id")
                    and r.get("market") == market and _dec(r.get("filled_qty")) == ZERO
                    and WW.wholepos_surplus_on()):
                pair = r.get("open_pair")
                sibling = (next((self._ledger["orders"].get(k) for k in pair if k != coid), None)
                           if isinstance(pair, list) and len(pair) == 2 and coid in pair else None)
                side, w = r["side"], queue_only or left[0]
                heavy = C.DOWN if side == C.UP else C.UP
                px = _dec(r.get("price"))
                ceiling, params = WW.wholepos_ceiling(), WW.surplus_params()
                if (sibling and sibling.get("market") == market and sibling.get("open_pair") == pair
                        and sibling.get("side") == heavy and sibling.get("state") == FILLED
                        and _dec(sibling.get("filled_qty")) == st_["qty"][heavy] == rem > ZERO
                        and st_["qty"][side] == ZERO and w.get("kind") == "COMPLEMENT"
                        and w.get("side") == side and w.get("post_only") is True
                        and w["qty"] == rem and px is not None and w["price"] < px
                        and ceiling is not None and isinstance(params, dict)
                        and sum(st_["cost"].values()) + rem * (px + f)
                        <= rem * min(ceiling, params["open_pair_ceiling"])):
                    fresh = self._open_redecide_full_book()
                    book = fresh.get("book") or {}
                    bid = WW.bid_of(side, book)
                    age = _dec(book.get("age_s"))
                    actual = [(side, rem, px, rem * f)]
                    if (fresh.get("sized", {}).get("ok") is True and bid is not None and px <= bid
                            and book.get("price_source") == "AUTH_WS"
                            and all(book.get(k) == book.get("auth_"+k) == _bk.get(k)
                                    for k in ("bid", "ask"))
                            and age is not None and ZERO <= age <= WW.wholepos_stale_s()
                            and WW.subset_risk(st_["qty"], st_["cost"], actual, lims)["ok"]
                            and self._winwin_reserve_ok(st_, actual, cfg, dcfg, lims)):
                        tr["opening_queue"] = dict(side=side, bid=str(bid), resting=str(px),
                                                   proposed=str(w["price"]), behind=str(bid-px))
                        if queue_only is not None:
                            tr["why"] = "OPEN_QUEUE_REVERIFIED"
                            keep.append(coid)
                            continue
                        hit = w
            if hit is None and _mt and not r.get("cancel_requested"):
                #: C6 REPRICE GUARD (default off): a raise of fewer than n
                #: ticks keeps the cheaper, already-checked resting order
                hit = next((w for w in left if w["side"] == r.get("side")
                            and _LAT().keep_instead_of_reprice(
                                r.get("price"), rem, w["price"], w["qty"],
                                _mt)), None)
                if hit is not None:
                    tr.setdefault("reprice_suppressed", []).append({
                        "side": r.get("side"), "resting_px": r.get("price"),
                        "wanted_px": str(hit["price"]), "min_ticks": _mt})
            if (hit is None and _pwait is not None and r.get("open_pair")
                    and not r.get("cancel_requested")):
                #: PATIENT MAKER (default off): inside the patient wait the
                #: opening's missing leg keeps its ORIGINAL price and queue
                #: position instead of an UPWARD re-price. The cheaper,
                #: already-checked resting order stays; the wanted leg of
                #: that side is dropped, so the leg never has two orders.
                _pel = self._open_patient_elapsed(market, r.get("side"),
                                                  t_in_window_s)
                hit = next((w for w in left if w["side"] == r.get("side")
                            and _MH().patient_keep(
                                r.get("price"), rem, w["price"], w["qty"],
                                _pel, _pwait)), None)
                # Optional queue protection for the original, fully sized
                # sibling only. Never use its price for a new submission.
                if (hit is None and os.getenv("L5_BTC5M_OPEN_KEEP_BID") == "ON"
                        and _pel is not None and ZERO <= _pel < _pwait
                        and len(mine) == len(want) == len(left) == 1 and not _pend
                        and self._prepair_confirmed(r) and r.get("venue_state") == "ORDER_STATE_NEW"
                        and _dec(r.get("filled_qty")) == ZERO and rem > ZERO):
                    w = left[0]
                    side = r["side"]
                    other = "DOWN" if side == "UP" else "UP"
                    pair = r["open_pair"]
                    sibling = next((self._ledger["orders"].get(k) for k in pair if k != coid),
                                   None) if isinstance(pair, list) and len(pair) == 2 and coid in pair else None
                    px = _dec(r.get("price"))
                    ask = WW.ask_of(side, _bk)
                    age = _dec(_bk.get("age_s")) if ask is not None else None
                    params = WW.surplus_params()
                    ceiling = WW.wholepos_ceiling()
                    if (sibling and sibling.get("state") == FILLED
                            and sibling.get("market") == market and sibling.get("side") == other
                            and sibling.get("open_pair") == pair
                            and _dec(sibling.get("filled_qty")) == rem == st_["qty"][other]
                            and st_["qty"][side] == ZERO and w.get("side") == side
                            and w.get("kind") == "COMPLEMENT" and w.get("post_only") is True
                            and w["qty"] == rem and px is not None and w["price"] < px
                            and age is not None and ZERO <= age <= WW.wholepos_stale_s()
                            and px < ask and WW.wholepos_surplus_on() and params != WW.INVALID
                            and ceiling is not None and sum(st_["cost"].values()) + rem * (px + f)
                            <= rem * min(ceiling, params["open_pair_ceiling"])):
                        actual = [(side, rem, px, rem * f)]
                        if (WW.subset_risk(st_["qty"], st_["cost"], actual, lims)["ok"]
                                and self._winwin_reserve_ok(st_, actual, cfg, dcfg, lims)):
                            hit = w
                if hit is not None:
                    tr.setdefault("patient_kept", []).append({
                        "side": r.get("side"), "resting_px": r.get("price"),
                        "wanted_px": str(hit["price"]),
                        "elapsed_s": _s(_pel), "wait_s": _pwait})
            if (hit is None and _kvr is not None and left
                    and not r.get("cancel_requested")):
                #: KEEP VALID RESTING (default off): the proposal moved by a
                #: tick or changed its form, but this resting order is still
                #: one the current rules admit -- it keeps its queue place
                try:
                    hit = self._keep_valid_resting(
                        r, rem, left, want, st_, _pend, cfg, dcfg, lims, f,
                        cap, tr, _kvr)
                except Exception as exc:                       # noqa: BLE001
                    #: any doubt = the unchanged path (cancel by exact id)
                    hit = None
                    tr.setdefault("keep_valid_resting_error", []).append(
                        type(exc).__name__)
            # A smaller or more expensive resting substitute can miss the
            # positive target. Keep only the price and size actually checked.
            if hit is not None and hit.get("balanced_repair") and (
                    rem != hit["qty"] or _dec(r.get("price")) != hit["price"]):
                hit = None
            # A missing-leg bid earned an earlier maker reprice inside the
            # existing profit cap. Keep the usual exact-ID withdrawal barrier.
            if hit is not None and hit.get("position_bid") and (
                    rem != hit["qty"] or _dec(r.get("price")) != hit["price"]):
                hit = None
            # A smaller bid is not backing for another same-side add.
            # Apply after every queue-preservation path. A partial opening
            # protected by _kp is still retained, but cannot back an add.
            if hit is not None and hit.get("prepair_cover") and (
                    rem != hit["qty"] or r.get("state") != LIVE or r.get("cancel_requested")
                    or not r.get("venue_order_id") or r.get("post_only") is not True):
                hit = None
            if _rsync is not None and coid == _rsync.get("withdraw"):
                hit = None                   # withdrawn, re-proposed together
            if hit is not None and _cycle and (hit["qty"] != rem or hit["price"] != _dec(r.get("price"))):
                hit = None
            if (hit is None and _cycle and not r.get("cancel_requested")
                    and coid in (getattr(self, "_cycle_lh_now", None) or ())):
                keep.append(coid)            # liveness hold, continued
                continue
            if _unit_withdraw:
                hit = None                   # the pair is withdrawn together
            elif hit is None and coid in _unit_keep and _unit_keep[coid] in left:
                #: kept at its own cheaper price; the wanted leg of that side
                #: is dropped, so the side never has two orders
                left.remove(_unit_keep[coid])
                keep.append(coid)
                continue
            if hit is None and coid in _kp:
                #: kept in place at its real remainder (queue position); the
                #: wanted light leg it stands for is not placed again
                if _kp[coid] is not None and _kp[coid] in left:
                    left.remove(_kp[coid])
                keep.append(coid)
                continue
            if hit is not None:
                left.remove(hit)
                keep.append(coid)
                continue
            _cr = tr.get("completion_reprice")
            _crs = (_cr if isinstance(_cr, dict)
                    and _cr.get("side") == r.get("side") else None)
            if r.get("cancel_requested"):
                _sc["ok"] = False
                cancelled.append(coid)
                if _crs is not None:
                    #: an earlier cancel is not yet confirmed terminal: the
                    #: old order stays OPEN and reserved, nothing new placed
                    _crs["cancel_state"] = "PENDING_HOLD_RESERVATION"
                continue
            res = self._cancel(coid, now, report["fills"])
            if res.get("refused"):
                report["refused"].append({"order": {"op": "CANCEL", "id": coid},
                                          "reason": res["refused"]})
                _sc["ok"] = False
            else:
                report["cancelled"].append(res)
                if not res.get("terminal"):
                    _sc["ok"] = False
            cancelled.append(coid)
            if _crs is not None:
                #: COMPLETION REPRICE: the stale partner is withdrawn by exact
                #: id; the new price is placed only on a later step, after
                #: the cancel is confirmed (a cancel_requested order stays
                #: OPEN and reserved until then)
                _crs["cancel_state"] = (
                    "REFUSED:%s" % res["refused"] if res.get("refused")
                    else "CONFIRMED_TERMINAL" if res.get("terminal")
                    else "PENDING_HOLD_RESERVATION")
        tr["kept"] = keep
        _lhe = (getattr(self, "_cycle_lh_end", None) or set()) if _cycle else set()
        if _lhe:
            self._cycle_lh_end = set()
            _iq = getattr(self, "_if_quote", None)
            if (not cancelled and _lhe <= set(keep) and isinstance(_iq, dict)
                    and _iq.get("market") == market):
                _iq["need"] = False
                tr["cycle_liveness_hold_ended"] = sorted(_lhe)
        if cancelled:
            tr["cancelled"] = cancelled
            #: the set is re-proposed next step on the new reservation --
            #: or, with L5_BTC5M_SAME_CYCLE_REPLACE=ON and every cancel of
            #: this pass confirmed terminal by its exact-id re-read with no
            #: fill, in this same cycle on a fully re-derived state
            if want and (self._same_cycle_ok(_sc, report)
                         or self._fill_reassess_ok(_sc, report, market,
                                                   tr)):
                self._winwin_same_cycle(market, now, t_in_window_s,
                                        report, tr)
            return
        if not left:
            return
        if others:
            tr["why"] = "ONE_OUTSTANDING_ORDER"
            return
        if (vars(self).get("_open_gate") is not None
                or _MH().open_attribution_on()):
            #: OPENING CANDIDATE GATES (default off). Reached only with a
            #: wanted set, nothing of this mode resting and no other order
            #: of ours open: the opening is READY here. Held (minimum entry
            #: delay / fresh tight spread), nothing is checked, claimed,
            #: reserved or sent; it is re-evaluated on the next step, and
            #: the controller's own opening cutoff is untouched.
            _oh = self._open_gate_hold(market)
            if st_.get("ok") and not mine and not (
                    st_["qty"]["UP"] > ZERO or st_["qty"]["DOWN"] > ZERO
                    or st_["fills"] or st_["pending"]):
                tr["open_ready"] = True
            if _oh:
                tr["why"] = _oh
                tr["open_held"] = dict(self._open_gate)
                tr["placed_kinds"] = []
                tr["placed"] = False
                return
        #: L5_BTC5M_OPEN_FASTMOVE_SCOPE=SINGLE (default: ALL): the filter
        #: blocks only a single-side opening; a two-sided set is placed
        _fm_two_exempt = ((os.environ.get("L5_BTC5M_OPEN_FASTMOVE_SCOPE")
                           or "").strip().upper() == "SINGLE"
                          and len({w["side"] for w in left}) == 2)
        if fm is not None and _fm_two_exempt and fm.get("skip"):
            tr["open_fastmove_exempt"] = "TWO_SIDED_SET"
        if fm is not None and fm.get("skip") and not _fm_two_exempt and st_.get("ok") and not (
                st_["qty"]["UP"] > ZERO or st_["qty"]["DOWN"] > ZERO
                or st_["fills"] or st_["pending"]):
            #: OPENING FAST-MOVE FILTER: blocks ONLY a new initial
            #: acquisition (flat: no filled inventory, no fill this window,
            #: no outstanding order). With any inventory or order it never
            #: applies, so completion, the complement reprice, cancels and
            #: any exposure-reducing order are never blocked. Re-checked
            #: every step; the policy's own open cutoff is unchanged.
            tr["why"] = ("OPEN_FASTMOVE_WARMUP" if fm.get("why") == "WARMUP"
                         else "OPEN_FASTMOVE_SKIP")
            report.setdefault("refused", []).extend(
                {"order": dict(w), "reason": tr["why"], "detail": dict(fm)}
                for w in left)
            return
        _ops = False
        if open_pair_or_skip_on() and not mine and st_.get("ok") and not (
                st_["qty"]["UP"] > ZERO or st_["qty"]["DOWN"] > ZERO
                or st_["fills"] or st_["pending"]):
            #: OPEN PAIR OR SKIP (flag only): flat opening, both legs or none
            _ops = True
            _why = None
            if len({w["side"] for w in left}) < 2:
                _why = "LONE_LEG"
                _pre = None
            else:
                _pre = self._winwin_set_precheck(market, now, left, lims, f,
                                                 cfg, dcfg)
                if (not _pre["ok"] and _pre.get("why") == "BTC5M_ROOM_WORST_LOSS"
                        and open_room_shrink_on()):
                    #: ROOM SHRINK (default off): refused SOLELY by the
                    #: account worst-case loss room. The largest smaller
                    #: EQUAL quantity on the 0.01 grid whose worst case fits
                    #: is tried ONCE through the SAME whole-set precheck
                    #: (slots, subset risk, reserve, account share, shared
                    #: reservation, loss room, campaign room, profit lock).
                    _sh = open_room_shrink_legs(left, _pre.get("detail"))
                    tr["open_room_shrink"] = {"from": _s(max(
                        _dec(w["qty"]) for w in left)), "to": None if _sh is None
                        else _s(_sh[0]["qty"]), "detail": _pre.get("detail")}
                    if _sh is not None:
                        _pre2 = self._winwin_set_precheck(
                            market, now, _sh, lims, f, cfg, dcfg)
                        tr["open_room_shrink"]["precheck"] = _pre2.get("why")
                        if _pre2["ok"]:
                            left, _pre = _sh, _pre2
                            WW.SIZE_STATE["open_target"] = _sh[0]["qty"]
                            if WW.adaptive_open_on():
                                WW.ADAPTIVE_STATE.update(
                                    q=_sh[0]["qty"], stranded=False)
                if not _pre["ok"]:
                    _why = "SET_PRECHECK:%s" % _pre["why"]
            if _why is not None:
                tr["why"] = "%s:%s" % (OPEN_PAIR_OR_SKIP_REASON, _why)
                tr["open_pair_or_skip"] = {"why": _why, "precheck": _pre}
                report["refused"].extend(
                    {"order": dict(w), "reason": tr["why"],
                     "detail": _pre} for w in left)
                tr["placed_kinds"] = []
                tr["placed"] = False
                return
        placed = []
        #: ATOMIC SET (2026-12-13): a multi-leg set is pre-checked WHOLE
        #: (free slots, shared-reservation room, subset risk + reserve on
        #: the full set, profit lock per leg) before any leg is placed; if
        #: it would fail, no new leg is placed, except a light-side
        #: COMPLETE (kind COMPLEMENT) that is admissible on its own. Every
        #: per-leg check below still runs unchanged on each leg.
        legs: List[Dict[str, Any]] = []
        tr["set_legs"] = legs
        if len(left) > 1 and WW.atomic_set_on():
            pre = self._winwin_set_precheck(market, now, left, lims, f, cfg,
                                            dcfg)
            tr["set_precheck"] = pre
            if not pre["ok"]:
                if dcfg is None:
                    solo = [w for w in left if w.get("kind") == "COMPLEMENT"]
                else:
                    # A pre-pair add depends on the complement even if
                    # its own notional would pass the solo check.
                    solo = [w for w in left if w.get("class") != "PREPAIR"
                            and self._winwin_set_precheck(
                                market, now, [w], lims, f, cfg, dcfg)["ok"]]
                if solo and self._winwin_set_precheck(
                        market, now, solo[:1], lims, f, cfg, dcfg)["ok"]:
                    dropped = [w for w in left if w is not solo[0]]
                    left = solo[:1]
                else:
                    dropped, left = list(left), []
                for w in dropped:
                    report["refused"].append({
                        "order": dict(w),
                        "reason": ("WINWIN_SUBSET_RISK"
                                   if pre["why"] in ("SUBSET_RISK", "RESERVE")
                                   else "WINWIN_SET_PRECHECK:%s" % pre["why"]),
                        "detail": pre})
                    legs.append({"side": w["side"], "kind": w.get("kind"),
                                 "outcome": "refused",
                                 "why": "SET_PRECHECK:%s" % pre["why"]})
                if not left:
                    tr["why"] = "SET_PRECHECK:%s" % pre["why"]
                    tr["placed_kinds"] = []
                    tr["placed"] = False
                    return
        done: List[Any] = []                 # (leg, client_order_id)
        refused_after = False
        #: SIMULTANEOUS OPEN (L5_BTC5M_SIMUL_OPEN=ON, default OFF): only the
        #: OPENING set -- no order of ours in this market, flat inventory --
        #: and only where no rollback could be needed (dynamic inventory or
        #: ATOMIC_SET off). Pricing and sizing are the set above, unchanged.
        _simul: Optional[List[Any]] = None
        _simul_w: List[Any] = []
        _redecide: Optional[Dict[str, Any]] = None
        #: OPEN PAIR PRE-VALIDATE (flag; only inside a flat pair-or-skip
        #: opening): the same deferral, then all-or-nothing before any POST
        _pv = (_ops and open_pair_prevalidate_on() and len(left) > 1
               and len({w["side"] for w in left}) > 1)
        #: CYCLE INITIATING PAIR: the same all-or-nothing deferral, with
        #: inventory held (see MH_INIT_PREVALIDATE_ENV); never beside a
        #: resting order of ours in this market
        _ipv = (not _pv and mh_init_prevalidate_on() and presend_refresh_on()
                and not mine and is_mh_init_pair(left))
        if ((simul_open_on() or _pv) and len(left) > 1 and not mine
                and (dcfg is not None or not WW.atomic_set_on() or _pv)):
            _inv0 = self._ledger["inventory"].get(market) or {}
            if all((_dec((_inv0.get(s_) or {}).get("qty", "0")) or ZERO) == 0
                   for s_ in C.SIDES):
                _simul = []
                if (_pv and len(left) == 2
                        and os.environ.get(OPEN_PAIR_LINK_ENV) == "ON"):
                    if (STRATEGY == ORIGIN.BTC5M and os.getenv(OPEN_FAST_PAIR_ENV) == "ON"
                            and presend_refresh_on() and open_presend_redecide_on()
                            and {w["side"] for w in left} == {C.UP, C.DOWN}
                            and all(w.get("post_only") is True and
                                    w.get("kind") == "OPEN_2S" for w in left)):
                        _simul = _FastOpeningPair(getattr(self, "presend_quote", None))
                    else:
                        _simul = _LinkOnSecond()
        if reject_retry and not isinstance(_simul, _FastOpeningPair):
            tr.update(why="OPEN_REJECT_RETRY_NOT_SYNCHRONIZED", placed=False, placed_kinds=[])
            return
        if _ipv:
            _simul = []
            tr["mh_init_prevalidate"] = {"deferred": True}
        if _pv:
            tr["open_pair_prevalidate"] = {"deferred": _simul is not None}
        # An obsolete quote can already be visible BEFORE any per-leg
        # claims. Only a flat, post-only opening may consult the in-memory
        # feed early. Never handle a repair, hedge or the retry itself.
        if (_pv and _simul is not None and len(left) == 2
                and os.environ.get(OPEN_PRECLAIM_ENV) == "ON"
                and os.environ.get(OPEN_REDECIDE_STABLE_ENV) == "ON"
                and presend_refresh_on() and open_presend_redecide_on()
                and not getattr(self, "_open_redecide_inner", False)
                and "open_redecide" not in report
                and self.arming_refusal(market, now) is None
                and not any(report.get(k) for k in (
                    "placed", "cancelled", "fills", "presend_aborted"))
                and {w["side"] for w in left} == {C.UP, C.DOWN}
                and all(w.get("post_only") is True
                        and w.get("kind") == "OPEN_2S" for w in left)):
            early = self._open_before_claim(market, report, left)
            if early is not None:
                tr.update(placed=False, placed_kinds=[])
                if early.get("why") is None:
                    self._open_redecide(market, now, t_in_window_s, report,
                                        tr, cfg, early)
                else:
                    tr.update(why="OPEN_PRECLAIM_REFUSED",
                              open_redecide=dict(early, taken=False))
                tr["open_redecide"]["before_claim"] = True
                return
        #: MH_INIT PARTIAL RECOVERY (flag only; never inside its own replan)
        _rec = (mh_init_recovery_on() and _MH().on() and is_mh_init_pair(left)
                and getattr(self, "_mh_recovery_replan", None) is None)
        _rb: Dict[str, Any] = {}
        _keys0 = (set(self._ledger["orders"]) if (_pv or _ipv or _rec)
                  else set())
        for w in left:
            if w.get("post_only") is not True:     # structurally impossible
                tr["why"] = "NOT_POST_ONLY"
                return
            refused_after = True
            if len(self.live_orders()) >= self.max_live_orders:
                tr["why"] = "SLOT_BOUND"
                break
            #: re-check on the exact outstanding set as it now stands:
            #: venue-confirmed inventory + every open order + this one
            st2 = self._profit_lock_state(market)
            if not st2.get("ok"):
                tr["why"] = "STATE_RECHECK"
                break
            if w.get("build_clip") or w.get("prepair_add"):
                reason = self._build_clip_ready(market, now, st_, st2, w)
                if reason:
                    tr["why"] = reason
                    report["refused"].append({"order": dict(w), "reason": reason})
                    break
            if dcfg is not None:
                from src import l5_btc5m_dynamic_inventory as DI
                rk = DI.set_ok(st2["qty"], st2["cost"],
                               list(st2["pending"]) + [(w["side"], w["qty"],
                                                        w["price"],
                                                        w["qty"] * f)],
                               st2["fills"], dcfg, lims)
            else:
                rk = WW.subset_risk(st2["qty"], st2["cost"],
                                    list(st2["pending"]) + [(w["side"], w["qty"],
                                                             w["price"],
                                                             w["qty"] * f)],
                                    lims)
            if dcfg is None and rk["ok"] and not WW.set_reserve_ok(
                    qty=st2["qty"], cost=st2["cost"],
                    pending=list(st2["pending"]) + [(w["side"], w["qty"],
                                                     w["price"],
                                                     w["qty"] * f)],
                    fills=st2["fills"], cfg=cfg):
                rk = dict(rk, ok=False, breach=list(rk["breach"]) + ["RESERVE"])
            if rk["ok"] and not self._ww_observed_ok(
                    st2, list(st2["pending"]) + [(w["side"], w["qty"], w["price"], w["qty"] * f)],
                    cfg, dcfg):
                rk = dict(rk, ok=False, breach=list(rk["breach"]) + ["OBSERVED_RESERVE"])
            if not rk["ok"]:
                tr["why"] = "SUBSET_RISK_REFUSED"
                tr["recheck"] = rk
                report["refused"].append({"order": dict(w),
                                          "reason": "WINWIN_SUBSET_RISK",
                                          "detail": rk["breach"]})
                break
            op = {"op": "PLACE", "side": w["side"], "price": w["price"],
                  "qty": w["qty"], "post_only": True, "intent": "BUY",
                  "reason": WW.REASON, "slot": 8 if w["side"] == "UP" else 9}
            if self._profit_lock_on(market):
                _pl = self._profit_lock_verdict(market, op, now)
                report.setdefault("profit_lock", []).append(_pl)
                if not _pl.get("ok"):
                    report["refused"].append({"order": dict(op),
                                              "reason": _pl.get("reason")})
                    break
            n = len(report["placed"])
            if _simul is not None:
                k = len(_simul)
                with _LAT().prepare_io(self, AUTH, RESV):
                    self._place(market, op, now, report, defer=_simul)
                if len(_simul) > k:
                    #: NEW counts in the next leg's checks. The pair must
                    #: be durable before either send can be dispatched.
                    _simul_w.append(w)
                    refused_after = False
                    continue
                break
            self._place(market, op, now, report)
            if len(report["placed"]) > n:
                placed.append(w["kind"])
                leg = {"side": w["side"], "kind": w.get("kind"),
                       "outcome": "placed",
                       "client_order_id": report["placed"][-1].get(
                           "client_order_id")}
                legs.append(leg)
                done.append(leg)
                refused_after = False
            else:
                break
        if _pv and _simul and len(_simul) == len(left):
            #: PRE-VALIDATE: tag both deferred rows as one opening pair, so a
            #: sibling the venue rejects/cancels AFTER acceptance (e.g. the
            #: post-only guard on a moved book) is detected on later steps
            _new = sorted(c_ for c_ in set(self._ledger["orders"]) - _keys0
                          if self._ledger["orders"][c_].get("market") == market)
            if isinstance(_simul, _LinkOnSecond):
                if len(_new) != 2 or any(
                        self._ledger["orders"][c_].get("open_pair") != _new
                        for c_ in _new):
                    for _snd, fin in _simul:
                        getattr(fin, "presend_abort")(
                            {"why": "OPEN_PAIR_LINK_INVALID"}, "OPEN_PAIR_LINK_INVALID")
                    tr.update(why="OPEN_PAIR_LINK_INVALID", placed=False, placed_kinds=[])
                    return
            elif len(_new) == len(_simul):
                for c_ in _new:
                    self._ledger["orders"][c_]["open_pair"] = list(_new)
                self._save_or_halt()
        if (_pv or _ipv) and _simul is not None and 0 < len(_simul) < len(left):
            #: PRE-VALIDATE (1): a leg could not be claimed/reserved/deferred,
            #: so the deferred one(s) are closed unsent -- never a lone POST
            for (w_, (_snd, fin)) in zip(_simul_w, _simul):
                getattr(fin, "presend_abort")(
                    {"why": OPEN_PAIR_UNSENT_REASON},
                    "%s:%s" % (OPEN_PAIR_OR_SKIP_REASON,
                               OPEN_PAIR_UNSENT_REASON))
                legs.append({"side": w_["side"], "kind": w_.get("kind"),
                             "outcome": "refused",
                             "why": OPEN_PAIR_UNSENT_REASON})
            tr["mh_init_prevalidate" if _ipv else "open_pair_prevalidate"][
                "unsent"] = len(_simul)
            _simul = []
        if _simul and _LAT().detail_on():
            _LAT().note_prepare(self, "pair_ready")
        if _simul and (presend_refresh_on() or _sr):
            #: PRE-SEND BOOK REFRESH for the deferred opening set: every leg
            #: is re-checked on one fresh read just before the concurrent
            #: POSTs; if ANY leg is stale, NO leg is sent (sending one leg
            #: alone is the one-sided opening this guard exists to avoid)
            if isinstance(_simul, _FastOpeningPair):
                _simul.before = _simul.quote()
                tr["open_fast_pair"] = _simul.evidence()
            _pfs = [getattr(fin, "presend_fault", lambda: None)()
                    for _snd, fin in _simul]
            if any(x is not None for x in _pfs):
                tr["presend_aborted_set"] = [x for x in _pfs]
                _rd_fresh = [getattr(fin, "presend_fresh", lambda: None)()
                             for _snd, fin in _simul]
                _rd_n0 = len(report.get("presend_aborted") or ())
                _joint = (isinstance(_simul, _LinkOnSecond)
                          and os.environ.get(OPEN_PAIR_ABORT_ENV) == "ON")
                _faults = [x if x is not None else {"why": "PRESEND_SIBLING_STALE"}
                           for x in _pfs]
                if _joint and not self._save_unsent_pair_abort(market, _simul, _faults):
                    tr.update(why="OPEN_PAIR_ABORT_FAILED", placed=False, placed_kinds=[])
                    return
                for (w_, (_snd, fin), x) in zip(_simul_w, _simul, _faults):
                    getattr(fin, "report_abort" if _joint else "presend_abort")(x)
                    legs.append({"side": w_["side"], "kind": w_.get("kind"),
                                 "outcome": "refused",
                                 "why": PRESEND_ABORT_REASON})
                _simul = []
                tr["why"] = PRESEND_ABORT_REASON
                if open_presend_redecide_on():
                    _redecide = self._open_redecide_check(
                        market, report, _pfs, _rd_fresh, _rd_n0)
                    tr["open_redecide"] = dict(_redecide)
                    if _redecide.get("why") is not None:
                        _redecide = None
        if _simul:
            #: SIMULTANEOUS OPEN: every leg above is already claimed and
            #: reserved; the POSTs go out together, then each result is
            #: processed in order through the unchanged post-POST path (an
            #: ambiguous POST -> UNCERTAIN -> re-entry halts as always)
            if _LAT().detail_on():
                _LAT().note_prepare(self, "pair_dispatch")
            res = simul_send([snd for snd, _f in _simul])
            if isinstance(_simul, _FastOpeningPair):
                tr["open_fast_pair"] = _simul.evidence()
            tr["simul_open"] = {"legs": len(_simul)}
            for (w_, (_snd, fin), (ack_, exc_)) in zip(_simul_w, _simul, res):
                n = len(report["placed"])
                fin(ack_, exc_)
                if len(report["placed"]) > n:
                    placed.append(w_["kind"])
                    leg = {"side": w_["side"], "kind": w_.get("kind"),
                           "outcome": "placed",
                           "client_order_id": report["placed"][-1].get(
                               "client_order_id")}
                    done.append(leg)
                else:
                    leg = {"side": w_["side"], "kind": w_.get("kind"),
                           "outcome": "refused",
                           "why": (report["refused"][-1].get("reason")
                                   if report["refused"] else None)}
                legs.append(leg)
            if (_pv or _ipv) and done and len(done) < len(_simul_w):
                #: PRE-VALIDATE (4): asymmetric venue outcome (one accepted,
                #: the other refused or UNCERTAIN): withdraw the accepted
                #: leg(s) by exact id; the refused/UNCERTAIN row is not
                #: touched (an UNCERTAIN one keeps its reservation)
                tr["mh_init_prevalidate" if _ipv else "open_pair_or_skip"] = {
                    "why": "ASYMMETRIC_OPENING_ROLLBACK"}
                for leg in done:
                    coid = leg.get("client_order_id")
                    res = self._cancel(coid, now, report["fills"])
                    if _rec:
                        _rb[coid] = res
                    if res.get("refused"):
                        report["refused"].append(
                            {"order": {"op": "CANCEL", "id": coid},
                             "reason": res["refused"]})
                        leg["outcome"] = "rollback_refused"
                    else:
                        report["cancelled"].append(res)
                        leg["outcome"] = ("rolled_back" if res.get("terminal")
                                          else "rollback_pending")
                        if leg["kind"] in placed:
                            placed.remove(leg["kind"])
                tr["rollback"] = [l_.get("client_order_id") for l_ in done]
        if refused_after:
            w_ref = left[min(len(left) - 1,
                             len(_simul_w) if (_pv or _ipv) else len(done))]
            legs.append({"side": w_ref["side"], "kind": w_ref.get("kind"),
                         "outcome": "refused", "why": tr.get("why")
                         or (report["refused"][-1].get("reason")
                             if report["refused"] else None)})
            #: ROLLBACK: a later leg was refused after earlier new legs
            #: were placed; withdraw them by exact id now, unless the only
            #: placed leg is the light-side COMPLETE (admissible alone).
            #: DYNAMIC INVENTORY: every placed leg already passed the
            #: worst-case + retention re-check on the exact outstanding set
            #: alone, so it is kept (no rollback)
            #: L5_BTC5M_WINWIN_ATOMIC_SET=OFF (C2 behaviour): no rollback
            #: either; each placed leg passed the worst-case recheck on the
            #: exact outstanding set, so the unmatched/reserve limits bound it
            if not WW.atomic_set_on() and not _ops:
                tr["rollback_skipped"] = "ATOMIC_SET_OFF" if done else None
            if done and ((dcfg is None and WW.atomic_set_on() and not (
                    len(done) == 1 and done[0]["kind"] == "COMPLEMENT"))
                    or _ops):
                if _ops:
                    tr["open_pair_or_skip"] = {"why": "PARTIAL_OPENING_ROLLBACK"}
                for leg in done:
                    coid = leg.get("client_order_id")
                    res = self._cancel(coid, now, report["fills"])
                    if _rec:
                        _rb[coid] = res
                    if res.get("refused"):
                        report["refused"].append(
                            {"order": {"op": "CANCEL", "id": coid},
                             "reason": res["refused"]})
                        leg["outcome"] = "rollback_refused"
                    else:
                        report["cancelled"].append(res)
                        #: only a re-read terminal order is rolled back; one
                        #: whose cancel is uncertain or not yet acknowledged
                        #: stays OPEN (cancel_requested, still reserved) and
                        #: is reconciled by exact id on later steps
                        leg["outcome"] = ("rolled_back" if res.get("terminal")
                                          else "rollback_pending")
                        if leg["kind"] in placed:
                            placed.remove(leg["kind"])
                tr["rollback"] = [l_.get("client_order_id") for l_ in done]
        tr["placed_kinds"] = placed
        tr["placed"] = bool(placed)
        if _rec and len(done) == len(left) == 2:
            #: both legs accepted: tag them as one initiating pair, so a leg
            #: the venue ends unfilled AFTER acceptance (without our cancel)
            #: is detected by `_mh_recovery_resume` on later steps
            _ids = [l_.get("client_order_id") for l_ in done]
            if all(c_ in self._ledger["orders"] for c_ in _ids):
                for c_ in _ids:
                    self._ledger["orders"][c_]["mh_init_pair"] = list(_ids)
                self._save_or_halt()
        if _rec and done and len(done) < len(left):
            #: MH_INIT PARTIAL RECOVERY: one leg accepted, the other refused /
            #: rejected / UNCERTAIN / never sent -> cancel, reconcile, replan
            _pair = sorted(
                c_ for c_ in set(self._ledger["orders"]) - _keys0
                if self._ledger["orders"][c_].get("market") == market)
            _acc = [l_.get("client_order_id") for l_ in done
                    if l_.get("client_order_id")]
            for c_ in _acc:
                if c_ not in _pair:
                    _pair.append(c_)
            self._mh_init_recover(market, now, t_in_window_s, report, tr,
                                  _pair, _acc, _rb, legs, placed)
        if _redecide is not None:
            #: OPENING PRE-SEND RE-DECIDE (flag only): after the unchanged
            #: abort above, one re-decision on the fresh verified quote
            self._open_redecide(market, now, t_in_window_s, report, tr, cfg,
                                _redecide)

    def _save_unsent_pair_abort(self, market: str, pair: _LinkOnSecond,
                                faults: List[Any]) -> bool:
        """Commit two stale, never-dispatched rows in one atomic replace.
        Neither claim is refunded. No report, release or retry before save.
        """
        ids = [fin.unsent_id() for _, fin in pair]
        rows = [self._ledger["orders"].get(i) for i in ids]
        if (not isinstance(pair, _LinkOnSecond) or len(ids) != 2 or len(faults) != 2
                or not all(ids) or ids[0] == ids[1] or pair.first_id != ids[0]
                or any(not r or r.get("client_order_id") != i or r.get("market") != market
                       or r.get("state") != NEW or r.get("venue_order_id") is not None
                       or r.get("open_pair") != sorted(ids) or r.get("post_only") is not True
                       or _dec(r.get("filled_qty")) != ZERO or _dec(r.get("filled_cost")) != ZERO
                       or "presend_abort" in r for i, r in zip(ids, rows))
                or {r.get("side") for r in rows} != {"UP", "DOWN"}):
            self._fail_ledger("OPEN_PAIR_ABORT_UNVERIFIED")
            return False
        for row, fault in zip(rows, faults):
            row.update(state=CANCELLED, presend_abort=dict(fault))
        if self._save_or_halt():
            return True
        # Leave the original rows charged if persistence failed.
        for row in rows:
            row["state"] = NEW
            row.pop("presend_abort", None)
        return False

    def _open_before_claim(self, market: str, report: Dict[str, Any],
                           legs: List[Any]) -> Optional[Dict[str, Any]]:
        """None continues with the ordinary pair, including the final checks.
        No ledger row exists for a discarded proposal. Never fabricate an
        abort or give back a ticket. A reprice uses the same window budget,
        full book, stability test and complete second pass as a late abort.
        """
        reads, faults = [], []
        try:
            read = getattr(self, "presend_quote", None)
            tol = (0, 0) if simple_rules_on() else presend_touch_tol()
            for leg in legs:
                q = read()
                if not isinstance(q, Mapping) or q.get("ok") is not True:
                    return {"why": "PRECLAIM_BOOK_UNREADABLE"}
                b, a = _dec(q.get("bid")), _dec(q.get("ask"))
                if b is None or a is None or not ZERO < b < a < D("1"):
                    return {"why": "PRECLAIM_BOOK_UNREADABLE"}
                reads.append(dict(q))
                faults.append(presend_book_fault(
                    leg["side"], leg["price"], self._step_book, q, tol=tol))
        except Exception:
            return {"why": "PRECLAIM_BOOK_UNREADABLE"}
        if not any(faults):
            return None
        return self._open_redecide_check(market, report, faults, reads, 0)

    def _open_redecide_check(self, market: str, report: Dict[str, Any],
                             faults: List[Any], fresh_reads: List[Any],
                             n0: int) -> Dict[str, Any]:
        """{"why": None, "book": fresh UP-terms quote} when ONE opening
        re-decide may follow the deferred-set abort now, else {"why": ...}.
        Every doubt is a no; the window budget is taken last."""
        if getattr(self, "_open_redecide_inner", False):
            return {"why": "NESTED"}
        if "open_redecide" in report:
            return {"why": "STEP_CAP"}
        whys = {(x.get("why") if isinstance(x, Mapping) else None)
                if x is not None else "PRESEND_SIBLING_STALE"
                for x in faults}
        if not whys <= OPEN_REDECIDE_WHYS or not (
                whys & OPEN_REDECIDE_PRIMARY_WHYS):
            return {"why": "NOT_A_STALE_BOOK_REFUSAL",
                    "faults": sorted(str(w_) for w_ in whys)}
        book = None
        for q in reversed(fresh_reads):
            if not isinstance(q, Mapping) or q.get("ok") is not True:
                continue
            b, a = _dec(q.get("bid")), _dec(q.get("ask"))
            if b is not None and a is not None and ZERO < b < a < D("1"):
                book = {"bid": b, "ask": a,
                        "stream_age_s": q.get("stream_age_s")}
                break
        if book is None:
            return {"why": "NO_FRESH_BOOK"}
        if not self._ledger_ok or self.halted_reason:
            return {"why": "LEDGER_HALTED"}
        try:
            inv = self.inventory(market)
            if any((_dec((inv.get(s_) or {}).get("qty", "0")) or ZERO) != 0
                   for s_ in C.SIDES):
                return {"why": "NOT_FLAT_INVENTORY"}
            if any(r.get("market") == market
                   for r in self.live_orders().values()):
                return {"why": "NOT_FLAT_ORDERS"}
            ab = list(report.get("presend_aborted") or ())[n0:]
            for a_ in ab:
                r = self._ledger["orders"].get(a_.get("client_order_id"))
                if (not isinstance(r, Mapping) or r.get("state") != CANCELLED
                        or r.get("venue_order_id")
                        or (_dec(r.get("filled_qty")) or ZERO) != 0):
                    return {"why": "ABORT_NOT_CONFIRMED"}
        except Exception as exc:                               # noqa: BLE001
            return {"why": "LEDGER_UNREADABLE:%s" % type(exc).__name__}
        #: THE FULL FRESH BOOK (prices, depth / sizes, stream age, sequence,
        #: liveness evidence), re-read now through the runner's unchanged
        #: decision-book pipeline; refused here, before any budget is taken
        if _LAT().detail_on():
            _LAT().note_prepare(self, "repricing")
        full = self._open_redecide_full_book()
        if full.get("why") is not None:
            return {"why": full["why"]}
        if os.environ.get(OPEN_REDECIDE_STABLE_ENV) == "ON":
            motion = _opening_motion_fault(fresh_reads, full["book"], len(faults))
            if motion is not None:
                return motion
        take = getattr(self, "open_redecide_take", None)
        if not callable(take):
            return {"why": "BUDGET_NOT_WIRED"}
        try:
            why = take()
        except Exception as exc:                               # noqa: BLE001
            return {"why": "BUDGET_RAISED:%s" % type(exc).__name__}
        if why is not None:
            return {"why": "BUDGET:%s" % why}
        return {"why": None, "book": book, "n0": n0,
                "full": full,
                "aborted": [a_.get("client_order_id") for a_ in ab]}

    def _open_redecide_full_book(self) -> Dict[str, Any]:
        """{"why": None, "book": full step book, ...} from the runner-wired
        `open_redecide_book`, or {"why": ...}. The book must pass the same
        usability and staleness test `C.decide` applies to a decision book
        (readable bid / ask / age, age <= Params.stale_book_s,
        0 < bid < ask < 1). Every doubt is a no."""
        rb = getattr(self, "open_redecide_book", None)
        if not callable(rb):
            return {"why": "FRESH_BOOK_NOT_WIRED"}
        try:
            got = rb()
        except Exception as exc:                               # noqa: BLE001
            return {"why": "FRESH_BOOK_RAISED:%s" % type(exc).__name__}
        if not isinstance(got, Mapping) or got.get("ok") is not True:
            return {"why": "FRESH_BOOK:%s" % (
                got.get("why") if isinstance(got, Mapping) else "UNREADABLE")}
        nb = got.get("book")
        if not isinstance(nb, Mapping):
            return {"why": "FRESH_BOOK:UNREADABLE"}
        b, a = _dec(nb.get("bid")), _dec(nb.get("ask"))
        age = _dec(nb.get("age_s"))
        if b is None or a is None or age is None or age < ZERO:
            return {"why": "FRESH_BOOK:UNUSABLE"}
        try:
            lim = _dec(str(self.params.stale_book_s))
        except Exception:                                      # noqa: BLE001
            lim = None
        if lim is None or age > lim:
            return {"why": "FRESH_BOOK:STALE"}
        if not (ZERO < b < a < D("1")):
            return {"why": "FRESH_BOOK:UNUSABLE"}
        return {"why": None, "book": dict(nb),
                "sized": dict(got.get("sized") or {})}

    def _open_redecide(self, market: str, now: Optional[dt.datetime],
                       t_in_window_s: Any, report: Dict[str, Any],
                       tr: Dict[str, Any], cfg: Any,
                       rd: Mapping[str, Any]) -> None:
        """The one re-decision: the step's pricing book becomes the fresh
        verified quote; the whole unchanged set step runs on it."""
        from src import l5_btc5m_winwin_seed as WW
        report["open_redecide"] = True
        fb = rd["book"]
        old = getattr(self, "_step_book", None)
        #: the WHOLE step book is replaced by the full fresh read: prices,
        #: depth / sizes, age, venue constraints and freshness evidence all
        #: come from it; nothing of the decision book is carried over
        nb: Dict[str, Any] = dict(rd["full"]["book"])
        nb["price_source"] = "AUTH_WS_PRESEND_REDECIDE"
        self._step_book = nb
        #: the opening gates judge the book the set is now priced on
        _ogc = _MH().open_gate_config()
        if _ogc is not None:
            self._open_gate = _MH().open_gate(_ogc, t_in_window_s, nb)

        def _bk(b_: Any) -> Any:
            if not isinstance(b_, Mapping):
                return None
            return {k: _s(_dec(b_.get(k))) for k in (
                "bid", "ask", "bid_shares", "ask_shares", "age_s")
                if b_.get(k) is not None}
        rec = tr["open_redecide"] = {
            "why": None, "taken": True,
            "decision_book": _bk(old),
            "judging_book": {"bid": _s(fb["bid"]), "ask": _s(fb["ask"])},
            "redecide_book": {"bid": _s(_dec(nb.get("bid"))),
                              "ask": _s(_dec(nb.get("ask")))},
            "redecide_depth": _bk(nb),
            "redecide_sized": dict(rd["full"].get("sized") or {})}
        if _ogc is not None:
            rec["open_gate"] = (dict(self._open_gate)
                                if isinstance(self._open_gate, Mapping)
                                else self._open_gate)
        _nref = len(report.get("refused") or ())
        #: GIVE BACK THE ABORTED SET'S HOLDS FIRST, exactly as every step
        #: does before it asks for room (and as the C6 re-entry does): the
        #: aborted rows are durable CANCELLED, unsent, nothing filled, so
        #: the ledger-derived sync frees them; every other hold (open or
        #: uncertain orders, unsettled fills) is kept whole. Without this the
        #: re-decided set was refused SHARED_RESERVATION at five contracts
        #: (4.50 aborted + 4.50 new > 7.50) by its own aborted set. A sync
        #: that fails releases nothing and the re-decision is not made.
        if (not self._save_or_halt() or self.halted_reason
                or self._ledger.get("halt_kind") == HALT_WRITE):
            rec.update(why="LEDGER_HALTED", taken=False)
            self._step_book = old
            return
        try:
            _sync = self.sync_reservation()
        except Exception as exc:                               # noqa: BLE001
            _sync = {"ok": False, "reason": type(exc).__name__}
        rec["reservation_sync"] = (
            {k: v for k, v in _sync.items()}
            if isinstance(_sync, Mapping) else {"ok": False})
        if not isinstance(_sync, Mapping) or _sync.get("ok") is not True:
            rec.update(why="RESERVATION_SYNC_FAILED", taken=False)
            self._step_book = old
            return
        mine = sorted((c_, r) for c_, r in self._ledger["orders"].items()
                      if r.get("market") == market and r.get("reason") == WW.REASON
                      and r.get("state") in OPEN)
        others = [r for r in self._ledger["orders"].values()
                  if r.get("market") == market and r.get("reason") != WW.REASON
                  and r.get("state") in OPEN]
        st_ = self._profit_lock_state(market)
        tr2: Dict[str, Any] = {"two_sided": True}
        n_ab = len(report.get("presend_aborted") or ())
        self._open_redecide_inner = True
        try:
            self._winwin_set_step(market, now, t_in_window_s, report, tr2,
                                  mine, others, st_, cfg)
        finally:
            self._open_redecide_inner = False
        rec["trace"] = tr2
        rec["placed"] = bool(tr2.get("placed"))
        #: evidence that the whole unchanged decision ran again on the
        #: fresh book: the proposer's verdict and sizing, the fast-move
        #: filter, and every per-leg refusal `_place` made in it
        rec["rerun"] = {
            "proposer_why": tr2.get("why"),
            "size_aware": tr2.get("size_aware"),
            "open_fastmove": tr2.get("open_fastmove"),
            "subset_risk_ok": (tr2.get("subset_risk") or {}).get("ok")
            if isinstance(tr2.get("subset_risk"), Mapping) else None,
            "place_refused": list((report.get("refused") or ())[_nref:])}
        tr["placed_kinds"] = list(tr2.get("placed_kinds") or ())
        tr["placed"] = bool(tr2.get("placed"))
        if tr2.get("why") is not None:
            tr["why"] = tr2.get("why")
        if (tr["placed"] and n_ab > rd["n0"]
                and len(report.get("presend_aborted") or ()) == n_ab):
            #: the set was re-priced and sent: the first attempt's aborts
            #: are kept as evidence under their own key, so no recompute is
            #: started for refusals that were already re-decided
            pa = list(report.get("presend_aborted") or ())
            report["presend_aborted_redecided"] = pa[rd["n0"]:]
            report["presend_aborted"] = pa[:rd["n0"]]
            if not report["presend_aborted"]:
                del report["presend_aborted"]

    def own_exposure_cap(self) -> Decimal:
        """The controller's own gross exposure ceiling: `Params.max_exposure_usd`
        unless the SIZE-SCALED stage is in force (l5_btc5m_stage_limits.
        scaled_stage), then the stage's exposure_usd -- never above it, and an
        explicitly tighter (non-default) Params value stays tighter."""
        base = self.params.max_exposure_usd
        if not self.size_scaled():
            return base
        st = _STAGE().controller_exposure_usd(base)
        default = C.Params.__dataclass_fields__["max_exposure_usd"].default
        return st if base == default else min(base, st)

    def _ww_cap_usd(self) -> Decimal:
        """The gross cap the Win-Win seed proposer sizes a set against: the
        controller's own ceiling (today: `Params.max_exposure_usd`). Under the
        SIZE-SCALED stage also this lane's account share and the step's
        approved ceiling, so a two-sided set is never proposed that `_place`
        would admit one leg of and refuse the other (a one-sided opening)."""
        own = self.own_exposure_cap()
        if not self.size_scaled():
            return own
        for c in (lane_cap(), getattr(self, "_step_ceiling", None)):
            if c is not None:
                own = min(own, c)
        return own

    @staticmethod
    def size_scaled() -> bool:
        """True only while the SIZE-SCALED stage is in force (default False)."""
        return size_scaled_stage()

    def _recovery_spent(self, market: str, light: str, heavy_avg: Decimal,
                        coef: Decimal, venue_fee: bool,
                        reasons: Any, skip: Any = ()) -> Dict[str, Any]:
        """PARTIAL RECOVERY BOOKKEEPING (size-scaled stage), derived from the
        durable ledger so it never resets across partial fills, retries or a
        restart: {spent_usd, working_light_qty}.

        spent_usd: every earlier recovery order (`reasons`) on the light side
        of `market`, charged at ITS limit -- the whole quantity while it may
        still fill (NEW / LIVE / UNCERTAIN: worst case, as filled), the
        filled quantity once terminal -- via `TO.recovery_charge`.
        working_light_qty: every light-side order of ours that may still
        fill (UNCERTAIN included), except `skip` (withdrawn by exact id and
        confirmed terminal before anything crosses). An unreadable row
        charges the whole allowance (fails closed)."""
        TO = _TO()
        spent, work = ZERO, ZERO
        for c_, r in self._taker_open_rows(market):
            if r.get("side") != light:
                continue
            q_ = _dec(r.get("qty"))
            f_ = _dec(r.get("filled_qty")) or ZERO
            px = _dec(r.get("price"))
            live = r.get("state") in OPEN
            if live and c_ not in skip and q_ is not None:
                work += max(ZERO, q_ - f_)
            if r.get("reason") not in reasons:
                continue
            if r.get("reason") == TO.REASON and (
                    r.get("taker_open") or {}).get("kind") not in (None,
                                                                 "LIGHT"):
                continue                     # the taker PAIR opening itself
            if q_ is None or px is None:
                return {"spent_usd": None, "working_light_qty": work}
            qe = q_ if live else f_
            if qe > 0:
                spent += TO.recovery_charge(qe, heavy_avg, px, coef,
                                            venue_fee)
        return {"spent_usd": spent, "working_light_qty": work}

    def _resv_replacing_total(self, agg_usd: Any, add: Any,
                              withdrawn: Any) -> Optional[Decimal]:
        """Reservation aggregate after a recovery cross of `add` that
        REPLACES the light-side orders `withdrawn` (exact ids, cancelled and
        confirmed terminal before any POST).

        Off (or unscaled): agg + add, exactly as before. On: the holds of
        withdrawn orders that MAY STILL FILL count as max(their hold, add),
        never less than either -- they are not netted away. Orders already
        terminal are not special-cased (their holds are whatever the last
        sync left). None when the reservation cannot be read."""
        if not (resv_gross_loss_split_on() and self.size_scaled()):
            return agg_usd + add
        #: only a LIVE (or NEW) order the venue acknowledged, with NOTHING
        #: filled, is being replaced whole: an UNCERTAIN order keeps its
        #: full hold beside the replacement, and so does a partly filled
        #: one (its filled part is inventory, not replaceable)
        ids = [c for c in (withdrawn or ())
               if (self._ledger["orders"].get(c) or {}).get("state")
               in (NEW, LIVE)
               and (self._ledger["orders"].get(c) or {}).get(
                   "venue_order_id")
               and (_dec((self._ledger["orders"].get(c) or {}).get(
                   "filled_qty")) or ZERO) == ZERO]
        if not ids:
            return agg_usd + add
        snap = RESV.snapshot()
        if not snap.get("ok"):
            return None
        w = ZERO
        for c in ids:
            h = snap["holds"].get(c)
            if h is None or h.get("lane") != STRATEGY:
                continue
            u = _dec(h.get("usd"))
            if u is None:
                return None
            w += u
        return agg_usd - w + max(w, add)

    @staticmethod
    def _resv_fee(qty: Any, price: Any, post_only: Any) -> Decimal:
        """GROSS/LOSS SPLIT: the worst fee an order can be charged, held
        with it. A crossing order (post_only not True): coefficient
        max(owner floor, 0.11) x q x p x (1 - p), rounded UP to the cent
        once per order (the venue's rounding). Post-only: zero (booked so
        by `booked_order_fee`). Unreadable inputs: None."""
        q, p = _dec(qty), _dec(price)
        if q is None or p is None or q < 0 or not ZERO <= p <= D("1"):
            return None                                       # type: ignore
        if post_only is True:
            return ZERO
        c = max(taker_fee_coef_floor() or D("0.11"), D("0.11"))
        return (c * q * p * (D("1") - p)).quantize(
            CENT, rounding="ROUND_CEILING")

    def _resv_legs_fee(self, legs: Any) -> Optional[Decimal]:
        """Sum of `_resv_fee` over crossing legs [(side, qty, price, ...)]
        when the split is in force; ZERO otherwise (the add is unchanged)."""
        if not (resv_gross_loss_split_on() and self.size_scaled()):
            return ZERO
        f = ZERO
        for l_ in legs or ():
            x = self._resv_fee(l_[1], l_[2], False)
            if x is None:
                return None
            f += x
        return f

    def _resv_split_terms(self, market: str, side: Any, qty: Any,
                          price: Any, post_only: Any,
                          now: Optional[dt.datetime],
                          exposure: Dict[str, Any]
                          ) -> Tuple[Optional[str], Any]:
        """GROSS/LOSS SPLIT (size-scaled stage): what `_place` reserves and
        the loss terms checked UNDER THE RESERVATION LOCK.

        (why, detail) on refusal, else (None, {"usd", "kw"}). usd = notional
        + worst fee. When the order raises this market's worst-case
        settlement loss, kw carries loss_usd (that worst case + this
        order's fee), loss_cap_usd = min(account step loss room, envelope
        daily-loss room, campaign loss budget -- each when present) and
        this market's own keys, so `RESV.reserve` compares worst-case loss
        plus every other hold to the loss room atomically, exactly as the
        pre-split cap did for gross. Anything unreadable refuses."""
        # In this small profile keep cash for an unexpected commission
        # even on a resting maker. settle_to may shrink but cannot grow a
        # hold after a fill. This is headroom only. Payout accounting still
        # uses the actual fee booked on the confirmed venue row.
        fee = self._resv_fee(qty, price, False if first_check_active() else post_only)
        q, p = _dec(qty), _dec(price)
        if fee is None or q is None or p is None:
            return "RESERVATION_FEE_UNREADABLE", None
        exposure["reservation_fee_usd"] = _s(fee)
        usd = q * p + fee
        after, before = _loss_comparison(self, market, now, [(side, q, p)])
        if after is None or before is None:
            return "BTC5M_WORST_LOSS_UNREADABLE", None
        after += fee
        if after <= before:
            #: a leg that does not raise the worst case (a completion) is
            #: bounded by the gross caps alone, as `_scaled_loss_fault`
            return None, {"usd": usd, "kw": {}}
        rooms = []
        for v in (getattr(self, "_step_loss_room", None),
                  exposure.get("daily_loss_room_usd"),
                  exposure.get("scaled_campaign_loss_budget_usd")):
            if v is not None:
                d_ = _dec(v)
                if d_ is None:
                    return "BTC5M_LOSS_ROOM_UNREADABLE", None
                rooms.append(d_)
        if not rooms:
            return "BTC5M_LOSS_ROOM_UNREADABLE", None
        lc = min(rooms)
        mine = [k for k, r in self._ledger["orders"].items()
                if r.get("market") == market]
        exposure["reservation_loss_terms"] = {
            "worst_case_loss_usd": _s(after), "loss_cap_usd": _s(lc)}
        kw = {"loss_usd": after, "loss_cap_usd": lc, "loss_own_keys": mine}
        _fin = (self._finished_loss(market) if _FL().on() else None)
        if _fin:
            kw["loss_finished"] = _fin
        return None, {"usd": usd, "kw": kw}

    def _resv_after_withdraw(self, market: str, ids: Any,
                             report: Dict[str, Any], tr: Dict[str, Any]
                             ) -> Tuple[Optional[str], Any]:
        """GROSS/LOSS SPLIT: after the light-side orders `ids` were
        CONFIRMED terminal, and before the replacement is priced.

        (1) RECONCILE: each withdrawn order is read once more by exact id
        so a fill that raced the cancel is booked; it must read ok,
        terminal and with a readable filled quantity, else nothing crosses.
        (2) RE-SYNC the shared reservation to the ledger. (3) RE-READ the
        book through `book_reread_fn` (wired by the runner); it must be
        fresh and two-sided. Returns (why, None) or (None, fresh book), and
        the step book becomes the fresh one so every later check (pricing,
        fees, `_place`) runs on it."""
        rec: Dict[str, Any] = {}
        tr["withdrawn_reconciled"] = rec
        for c_ in ids:
            r2 = self._read(c_, report["fills"])
            row = self._ledger["orders"].get(c_) or {}
            fq = _dec(row.get("filled_qty"))
            rec[c_] = None if fq is None else _s(fq)
            if not (r2.get("ok") and r2.get("terminal")) \
                    or row.get("state") not in TERMINAL or fq is None:
                return "WITHDRAWN_NOT_RECONCILED", None
        self._refresh_halt()
        self._save_or_halt()
        if not self._resv_sync_after_withdraw(tr):
            return "RESERVATION_SYNC_FAILED", None
        fn = getattr(self, "book_reread_fn", None)
        if fn is None:
            return "BOOK_REREAD_UNAVAILABLE", None
        try:
            started = self._now()
            if started is not None:
                tr["reread_started_utc"] = started.isoformat()
            bk = fn(market)
        except Exception as exc:                               # noqa: BLE001
            return "BOOK_REREAD_FAILED:%s" % type(exc).__name__, None
        if not isinstance(bk, Mapping):
            return "BOOK_REREAD_FAILED:NOT_A_BOOK", None
        bk = dict(bk)
        age = _dec(bk.get("age_s"))
        _b, _a = _dec(bk.get("bid")), _dec(bk.get("ask"))
        tr["book_after_withdraw"] = {k: (None if bk.get(k) is None
                                         else str(bk.get(k)))
                                     for k in ("bid", "ask", "bid_shares",
                                               "ask_shares", "age_s")}
        if age is None or not ZERO <= age <= D(str(TAKER_BOOK_MAX_AGE_S)):
            return "BOOK_STALE_AFTER_WITHDRAW", None
        if (_b is None or _a is None or not ZERO < _b < _a < D("1")
                or _dec(bk.get("ask_shares")) is None
                or _dec(bk.get("bid_shares")) is None):
            return "BOOK_UNREADABLE_AFTER_WITHDRAW", None
        if first_check_active():
            # The re-read is held to the same rule as the decision: this
            # market's own complete book, recently received.
            bk, _cbw = first_check_crossing_book(bk)
            if _cbw:
                if _cbw == "BOOK_STALE_FOR_MARKET":
                    self._first_check_close(market, _cbw + "_AFTER_WITHDRAW", None)
                return "%s_AFTER_WITHDRAW" % _cbw, None
            tr["book_after_withdraw"]["age_s"] = str(bk.get("age_s"))
            tr["book_after_withdraw"]["market_book_age_s"] = str(
                bk.get("market_book_age_s"))
        self._step_book = bk
        return None, bk

    def _zero_fill_retry_why(self, fb: List[Any], total: int,
                             report: Dict[str, Any], tr: Dict[str, Any]
                             ) -> Optional[str]:
        """ZERO-FILL RETRY only (never called while its switch is off): why
        no further recovery taker may be evaluated this step, or None.

        (1) the durable record of every earlier attempt
        (`zero_fill_retry_fault`). (2) a NEW read of each by its exact venue
        id must echo that id and state a terminal cancel, cumQuantity 0 and
        leavesQuantity 0; a missing or unreadable field refuses. A failed
        confirmation is stamped on the row and ends the retries for the
        window. (3) the ledger is written and not halted. (4) the shared
        reservation is synced to it, so a dead attempt holds nothing."""
        why = zero_fill_retry_fault(fb, total)
        if why is not None:
            return why
        for c_, row in fb:
            vid = row["venue_order_id"]
            try:
                got = self._order_read(vid, row)
            except Exception as exc:                           # noqa: BLE001
                got, why = None, "READ_FAILED:%s" % type(exc).__name__
            else:
                why = _retry_read_fault(got, row)
            if why is not None:
                row["zero_fill_retry_refused"] = why
                # Never discard a matching cumulative fill, even if the
                # order is now FILLED rather than CANCELED. A conflicting
                # status still needs reconciliation before sending again.
                cum = _dec(got.get("cumQuantity")) if isinstance(got, Mapping) else None
                if why in ("FILL_NOT_ZERO", "LEAVES_NOT_ZERO") or (
                        why == "NOT_CANCELLED" and cum is not None and cum > ZERO):
                    self._read(c_, report["fills"], observed=got)
                    if why == "NOT_CANCELLED" and not (
                            got.get("state") == "ORDER_STATE_FILLED"
                            and cum == _dec(row.get("qty"))
                            and _dec(got.get("leavesQuantity")) == ZERO):
                        self._uncertain(c_, "ZERO_FILL_RETRY:" + why)
                    self._refresh_halt()
                elif why in ("NOT_CANCELLED", "ORDER_MARKET_MISMATCH",
                             "ORDER_QUANTITY_MISMATCH", "ORDER_SIDE_MISMATCH",
                             "ORDER_LIMIT_MISMATCH", "ZERO_FILL_CONTRADICTION"):
                    self._uncertain(c_, "ZERO_FILL_RETRY:" + why)
                elif why == "ORDER_ID_MISMATCH" and (cum != ZERO or any(
                        got.get(k) == vid for k in ("id", "orderId", "order_id"))):
                    self._uncertain(c_, "ZERO_FILL_RETRY:" + why)
                self._save_or_halt()
                return "CONFIRM:%s" % why
        if not self._save_or_halt() or self.halted_reason:
            return "LEDGER_NOT_DURABLE"
        if not self._resv_sync_after_withdraw(tr):
            return "RESERVATION_SYNC_FAILED"
        return None

    def _resv_sync_after_withdraw(self, tr: Dict[str, Any]) -> bool:
        """GROSS/LOSS SPLIT only: after light-side orders are CONFIRMED
        terminal, bring the shared reservation to the ledger before the
        cross is re-priced, so it is checked on real holds. True (no-op)
        when off; False (nothing crosses this step) on a failed sync."""
        if not (resv_gross_loss_split_on() and self.size_scaled()):
            return True
        try:
            r = self.sync_reservation()
        except Exception as exc:                               # noqa: BLE001
            r = {"ok": False, "reason": type(exc).__name__}
        ok = bool(isinstance(r, Mapping) and r.get("ok"))
        tr["resv_sync_after_withdraw"] = ok
        return ok

    def _recovery_gross_cap(self, cap: Any,
                            now: Optional[dt.datetime]) -> Any:
        """The GROSS cap the taker-recovery `risk_ok` checks compare the
        shared reservation aggregate (gross outlay) against.

        Unscaled (1x, today): `cap` exactly as `_reservation_cap` returned it
        (byte-identical behaviour).

        SIZE-SCALED STAGE: `_reservation_cap`'s cap can be lowered by LOSS
        rooms (the envelope's daily-loss room), which in that stage are
        enforced on WORST-CASE SETTLEMENT LOSS by `_scaled_loss_fault`
        (already run by the caller); comparing gross outlay to a loss room
        refused a recovery whose worst case fit (live 2026-12-17 10:25:52).
        Gross is instead bounded by the INDEPENDENT gross caps: the
        stage-aware aggregate ceiling (stage 5: exposure 7.50), the
        envelope's max_aggregate_usd and the account cap when set. Never
        above any of them; unreadable -> the original cap."""
        if not self.size_scaled():
            return cap
        try:
            g = RESV.aggregate_ceiling()
            env = PMODE.envelope(now=now)
            if env.get("ok"):
                ea = _dec(env["scope"].get("max_aggregate_usd"))
                if ea is None:
                    return cap
                g = min(g, ea)
            ac = account_cap()
            if ac is not None:
                g = min(g, ac)
            return g
        except Exception:                                      # noqa: BLE001
            return cap

    def market_worst_loss(self, market: str, now: Optional[dt.datetime],
                          legs: Any = (), *, _before: Any = None,
                          fees: bool = False) -> Optional[Decimal]:
        """WORST-CASE SETTLEMENT LOSS of `market`: filled inventory (cost
        incl. booked fees), EVERY possibly-working order (UNCERTAIN and
        cancel-pending included) and `legs` [(side, qty, price)], for the
        worst outcome and the worst fill of every outstanding order. A
        resting order never contributes payout: on the outcome its side
        wins it is assumed not to fill (filling would only lower the loss),
        on the outcome it loses it is assumed filled at its whole cost. So
        loss_o = filled cost - filled shares of o + cost of every outstanding
        order NOT on side o; worst = max_o. Always <= the gross outlay.
        None when anything is unreadable.

        `fees=True` (every LOSS LIMIT: `_loss_comparison`,
        `risk_worst_loss`): the fees the fills paid are part of the filled
        cost even when `inventory()` does not carry them
        (`fees_outside_cost`), and an outstanding order assumed filled is
        assumed to pay its worst fee (`_working_fees`). `legs` carry no
        fee here: the caller adds a candidate order's own fee once
        (`_resv_split_terms`, `_resv_legs_fee`). The default is the figure
        `_winwin_protect_fault` has always read."""
        try:
            inv = C._read_inventory(self.inventory(market))   # noqa: SLF001
            rest = C._read_resting(self._resting(market, now))  # noqa: SLF001
            if inv is None or rest is None:
                return None
            outs = [(o["side"], o["qty"], o["price"]) for o in rest]
            paid, work = ZERO, {s_: ZERO for s_ in C.SIDES}
            if fees:
                paid = Btc5mExecutor.fees_outside_cost(self, market)
                working = Btc5mExecutor._working_fees(self, market)
                if working is None:
                    return None
                work = working.get(market) or work

            def worst_loss():
                filled = inv[C.UP][1] + inv[C.DOWN][1] + paid
                worst = None
                for o in C.SIDES:
                    v = filled - inv[o][0] + sum(
                        (q * px for sd, q, px in outs if sd != o), ZERO) \
                        + sum((f for sd, f in work.items() if sd != o), ZERO)
                    worst = v if worst is None or v > worst else worst
                return worst

            if _before is not None:
                _before.append(worst_loss())
            for sd, q, px in legs or ():
                q, px = _dec(q), _dec(px)
                if sd not in C.SIDES or q is None or px is None or q < 0 \
                        or px < 0:
                    return None
                outs.append((sd, q, px))
            return worst_loss()
        except Exception:                                      # noqa: BLE001
            return None

    def finished_loss_record(self, market: str) -> Optional[Dict[str, Any]]:
        """The stored proof for `market` if it still stands, else None."""
        rec = (getattr(self, "_finished_proofs", None) or {}).get(market)
        if rec is None:
            return None
        rows = {k: r for k, r in self._ledger["orders"].items()
                if r.get("market") == market}
        if any(r.get("state") in OPEN for r in rows.values()):
            return None
        return rec if _FL().stands(rec, rows, self._now().timestamp()) \
            else None

    def prove_finished_loss(self, market: str, *, closed: bool,
                            read_order: Any, open_orders_body: Any,
                            positions_body: Any,
                            close_verified: bool) -> Dict[str, Any]:
        """Take (or fail to take) the venue proof for one closed window. The
        result replaces any earlier one, so a failed proof also withdraws."""
        rows = {k: dict(r) for k, r in self._ledger["orders"].items()
                if r.get("market") == market}
        coef = max(taker_fee_coef_floor() or D("0.11"), D("0.11"))
        if not self._ledger_ok:
            rec = {"ok": False, "reason": "LEDGER_UNREADABLE",
                   "market": market}
        else:
            rec = _FL().prove(
                market=market, closed=closed, rows=rows,
                legs=self.inventory(market), open_states=OPEN,
                read_order=read_order, open_orders_body=open_orders_body,
                positions_body=positions_body, close_verified=close_verified,
                own_avg=venue_own_avg_price,
                order_fee=lambda r, q: booked_order_fee(r, q, coef),
                at=self._now().timestamp())
        held = self.__dict__.setdefault("_finished_proofs", {})
        held.pop(market, None)
        if rec["ok"]:
            held[market] = rec
        return rec

    def _finished_loss(self, market: str) -> List[Dict[str, Any]]:
        """Standing proofs of OTHER unsettled markets, for the loss checks.
        Empty with the switch off, outside the size-scaled gross/loss split,
        or on any doubt: those holds then count at gross."""
        if not _FL().on() or not resv_gross_loss_split_on() \
                or not self.size_scaled():
            return []
        try:
            return [r for r in (self.finished_loss_record(m)
                                for m in self.pending_settlement()
                                if m != market) if r is not None]
        except Exception:                                      # noqa: BLE001
            return []

    def _scaled_loss_fault(self, market: str, legs: Any,
                           now: Optional[dt.datetime],
                           exposure: Dict[str, Any], *, fee_preview=None,
                           recovery_qty=None, leg_fee=None
                           ) -> Optional[Tuple[str, Any]]:
        """SIZE-SCALED STAGE ONLY: why `legs` may not be added, or None.

        (1) ACCOUNT LOSS ROOM: this market's worst-case settlement loss after
        the legs must fit the step's account loss room (daily halt, lifetime
        drawdown, equity room), unless the legs do not raise the worst case
        (a completion). Unreadable room or state refuses.
        (2) CAMPAIGN LOSS ROOM (under an envelope; recorded by
        `_reservation_cap`): worst-case loss after the legs PLUS every
        other shared hold at gross must fit the campaign room less the
        unsettled worst cases. The gross caps (account, envelope aggregate,
        reservation, stage exposure) are unchanged and bind separately."""
        if fee_preview is not None:
            fee_preview.clear()
        after, before = _loss_comparison(self, market, now, legs)
        if after is None or before is None:
            return "BTC5M_WORST_LOSS_UNREADABLE", None
        if leg_fee:
            #: the candidate order's own worst fee (`_place`, split off; with
            #: the split on `_resv_split_terms` adds it instead -- once)
            after += leg_fee
        exposure["worst_case_settlement_loss_usd"] = _s(after)
        room = getattr(self, "_step_loss_room", None)
        if room is None:
            return "BTC5M_LOSS_ROOM_UNREADABLE", None
        if after > room and after > before:
            return "BTC5M_ROOM_WORST_LOSS", {
                "worst_case_loss_usd": _s(after), "loss_room_usd": _s(room)}
        budget = _dec(exposure.get("scaled_campaign_loss_budget_usd"))
        if budget is None:
            if recovery_qty is not None or PMODE.envelope(now=now).get("ok"):
                return "CAMPAIGN_LOSS_BUDGET_UNREADABLE", None
            return None
        snap = RESV.snapshot()
        if not snap.get("ok"):
            return "SHARED_RESERVATION:%s" % snap.get("reason"), None
        if _fast_history_on():
            # This comparison only uses keys from this specific snapshot.
            # The separate locked reserve still gets the full set of own IDs.
            orders = self._ledger["orders"]
            mine = {k for k in snap["holds"]
                    if k in orders and orders[k].get("market") == market}
        else:
            mine = {k for k, r in self._ledger["orders"].items()
                    if r.get("market") == market}
        others = sum(((h.get("usd") or ZERO)
                      for k, h in snap["holds"].items()
                      if not (k in mine and h.get("lane") == STRATEGY)), ZERO)
        _fin = self._finished_loss(market) if _FL().on() else None
        if _fin:
            #: FINISHED-WINDOW WORST CASE (default OFF): evidence kept; an
            #: unreadable hold leaves the gross figure standing
            exposure["other_holds_gross_usd"] = _s(others)
            _oc = RESV.loss_charge(snap["holds"], lane=STRATEGY, own=mine,
                                   finished=_fin)
            others = others if _oc is None else _oc
            exposure["other_holds_loss_usd"] = _s(others)
        if after + others > budget:
            return "CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM", {
                "worst_case_loss_usd": _s(after),
                "other_holds_usd": _s(others), "budget_usd": _s(budget)}
        if recovery_qty is not None:
            # Initial at-bid pair only. The reservation lock must be able to
            # cover a single full recovery attempt EVEN IF IT DOES NOT FILL.
            # Debit the same worst fee and other holds against all three
            # rooms. This preview cannot reserve, relax a limit or grant a
            # cross. The normal fresh locked check still runs for each order.
            daily = _dec(exposure.get("daily_loss_room_usd"))
            fee = self._resv_fee(recovery_qty, D("0.50"), False)
            if daily is None or fee is None or fee <= ZERO:
                return "OPEN_RECOVERY_ROOM_UNREADABLE", None
            available = min(room, daily, budget)
            if after + others + fee > available:
                return "OPEN_RECOVERY_RESERVATION_ROOM", {
                    "worst_case_loss_usd": _s(after), "other_holds_usd": _s(others),
                    "fee_buffer_usd": _s(fee), "loss_cap_usd": _s(available)}
        if fee_preview is not None and after == before:
            daily = _dec(exposure.get("daily_loss_room_usd"))
            if daily is not None:
                fee_preview["available"] = min(room, daily, budget) - others - after
        return None

    def _reservation_cap(self, market: str, now: Optional[dt.datetime],
                         exposure: Dict[str, Any]) -> Tuple[Any, Any]:
        """The cap the shared reservation enforces for a submission in
        `market`: the aggregate ceiling, lowered under a standing envelope
        by its aggregate cap, the daily-loss room, the campaign loss halt
        and unsettled worst cases. Side-effect free apart from writing its
        evidence into `exposure`. Returns (cap, None) or (None, (why,
        detail)). The ONE computation shared by `_place` and the atomic
        Win-Win set pre-check, so the two can never disagree."""
        _cap = RESV.aggregate_ceiling()
        _env = PMODE.envelope(now=now)
        if _env.get("ok"):
            _scope = _env["scope"]
            _day = self.day_settled_pnl(now)
            if _day is None:
                return None, ("DAY_RESULT_UNREADABLE", None)
            _lost = -_day if _day < ZERO else ZERO
            _room = _scope["max_daily_loss_usd"] - _lost
            _cap = min(_scope["max_aggregate_usd"], _room)
            if resv_gross_loss_split_on() and size_scaled_stage():
                #: GROSS/LOSS SPLIT only: the daily-loss room, enforced on
                #: worst-case loss under the reservation lock by `_place`
                exposure["daily_loss_room_usd"] = _s(_room)
            if _cap <= ZERO:
                return None, ("WORST_CASE_DAILY_LOSS_EXHAUSTED",
                              {"realized_today_usd": _s(_day),
                               "halt_usd": _s(_scope["max_daily_loss_usd"])})
            #: THE CAMPAIGN LOSS HALT, required under a persistent envelope.
            #: It can only lower the cap the reservation enforces.
            _cl = campaign_loss_verdict(campaign_loss_halt_doc(),
                                        self.settled_history(), now)
            exposure["campaign_loss_halt"] = {
                k: v for k, v in _cl.items() if k != "markets"}
            if not _cl.get("ok"):
                return None, ("CAMPAIGN_LOSS_HALT:%s" % _cl.get("reason"),
                              {k: v for k, v in _cl.items()
                               if k not in ("ok", "markets")})
            if not size_scaled_stage():
                _cap = min(_cap, D(_cl["room_usd"]))
            #: WINDOWS STILL AWAITING SETTLEMENT COUNT AT THEIR WORST CASE.
            #: The campaign halt above is judged on SETTLED results, so
            #: with an earlier window unsettled it would lend the same
            #: room twice. Each unsettled market's worst case -- its whole
            #: cost less the pairs that redeem whichever side wins -- comes
            #: off the room first. It can only lower the cap.
            _pw = self.pending_worst_case_usd(exclude=market)
            exposure["pending_worst_case_usd"] = _s(_pw)
            if size_scaled_stage():
                #: SIZE-SCALED STAGE (default off): the campaign loss room
                #: bounds this market's worst-case SETTLEMENT loss plus every
                #: other shared hold at gross (`_scaled_loss_fault`), not this
                #: market's gross outlay. Exhausted room still refuses here.
                _budget = D(_cl["room_usd"]) - _pw
                exposure["scaled_campaign_loss_budget_usd"] = _s(_budget)
                if _budget <= ZERO:
                    return None, (
                        "CAMPAIGN_LOSS_HALT:UNSETTLED_WORST_CASE_EXHAUSTS_ROOM",
                        {"room_usd": _cl["room_usd"],
                         "pending_worst_case_usd": _s(_pw)})
                return _cap, None
            _cap = min(_cap, D(_cl["room_usd"]) - _pw)
            if _cap <= ZERO:
                return None, (
                    "CAMPAIGN_LOSS_HALT:UNSETTLED_WORST_CASE_EXHAUSTS_ROOM",
                    {"room_usd": _cl["room_usd"],
                     "pending_worst_case_usd": _s(_pw)})
        return _cap, None

    def _completion_priority(self, market: str, legs: List[Any],
                             base_cap: Any, now: Optional[dt.datetime]
                             ) -> Tuple[Any, Optional[str], Dict[str, Any]]:
        """(cap, refusal, evidence) for a candidate set of BUY legs
        [(side, qty, price, post_only)] under the completion-priority
        switches (src/l5_btc5m_completion_priority.py, all default OFF).

        Side-effect free. It can RAISE the cap only for an order that
        completes unmatched inventory and strictly raises the market's
        worst-case payoff (fills, fees, every outstanding order), only up
        to the envelope's gross aggregate cap, and only when this market's
        worst-case loss after it plus every other shared hold (at gross)
        fits the loss-derived cap. Every other order's cap can only fall.
        Any unreadable state: the base cap (priority) / refusal (guard)."""
        CP = _CPM()
        ev: Dict[str, Any] = {"base_cap_usd": _s(base_cap)}
        pon, gon = CP.priority_on(), CP.guard_on() and not simple_rules_on()
        if not (pon or gon):
            return base_cap, None, ev
        from src import l5_btc5m_profit_lock as PL
        st_ = self._profit_lock_state(market)
        if not st_.get("ok"):
            ev["state"] = (st_.get("detail") or {}).get("why")
            if gon:
                return None, CP.GUARD_UNREADABLE, ev
            ev["priority"] = "NO_LIFT:STATE_UNREADABLE"
            return base_cap, None, ev
        try:
            cand = [(sd, _dec(q), _dec(px),
                     PL.order_fee(_dec(q), _dec(px), po, st_["cfg"]))
                    for sd, q, px, po in legs]
            if any(c[1] is None or c[2] is None or c[3] is None
                   for c in cand):
                raise ValueError("CANDIDATE_UNREADABLE")
            c = CP.classify(st_["qty"], st_["cost"], st_["pending"], cand)
        except Exception as exc:                               # noqa: BLE001
            ev["state"] = "ERROR:%s" % type(exc).__name__
            if gon:
                return None, CP.GUARD_UNREADABLE, ev
            ev["priority"] = "NO_LIFT:STATE_UNREADABLE"
            return base_cap, None, ev
        ev.update(kind=c["kind"], worst_before=_s(c["worst_before"]),
                  worst_after=_s(c["worst_after"]),
                  worst_if_filled=_s(c["worst_if_filled"]),
                  locked_profit=_s(c["locked_profit"]))
        if gon:
            g = CP.guard_verdict(st_["qty"], st_["cost"], st_["pending"],
                                 cand, CP.guard_retain())
            ev["guard"] = g.get("detail")
            if not g.get("ok"):
                return None, g.get("reason"), ev
        if not pon:
            return base_cap, None, ev
        gross = RESV.aggregate_ceiling()
        _env = PMODE.envelope(now=now)
        if _env.get("ok"):
            _g = _dec(_env["scope"].get("max_aggregate_usd"))
            if _g is None:
                ev["priority"] = "NO_LIFT:GROSS_UNREADABLE"
                return base_cap, None, ev
            gross = min(gross, _g)
        others = None
        if c["kind"] == CP.COMPLETION:
            snap = RESV.snapshot()
            if snap.get("ok"):
                mine = {k for k, r in self._ledger["orders"].items()
                        if r.get("market") == market}
                own = sum(((h.get("usd") or ZERO)
                           for k, h in snap["holds"].items()
                           if k in mine and h.get("lane") == STRATEGY), ZERO)
                others = snap["usd"] - own
        headroom = CP.completion_headroom(st_["qty"], st_["cost"],
                                          st_["pending"])
        cap, why = CP.priority_cap(
            kind=c["kind"], base_cap=base_cap, gross_cap=gross,
            worst_after=c["worst_after"], others_held=others,
            headroom=headroom)
        ev.update(priority=why, gross_cap_usd=_s(gross),
                  headroom_usd=_s(headroom), cap_usd=_s(cap),
                  others_held_usd=None if others is None else _s(others))
        return cap, None, ev

    def _profit_keep_state(self, st_: Dict[str, Any]) -> Dict[str, Any]:
        """What the PROFIT KEEP rules need from one ledger state."""
        from src import l5_btc5m_winwin_seed as WW
        cfg = WW.config()
        hw = WW.high_water(st_["fills"])
        if "ww_observed_peak" in st_:
            hw = max(hw or ZERO, st_["ww_observed_peak"])
        return {"established": (WW.opening_established(st_["qty"], cfg)
                                if isinstance(cfg, dict)
                                else all(st_["qty"][s] > 0 for s in C.SIDES)),
                "hw": hw,
                "qty": st_["qty"], "cost": st_["cost"]}

    def _profit_keep_refusal(self, market: str, legs: List[Any],
                             evidence: Dict[str, Any]) -> Optional[str]:
        """PROFIT KEEP rule 1 on BUY legs [(side, qty, price, post_only)],
        every outstanding order counted; None = allowed or switch unset.
        Side-effect free. An unreadable state refuses."""
        PK = _PK()
        pk = PK.config()
        if pk is None:
            return None
        from src import l5_btc5m_profit_lock as PL
        st_ = self._profit_lock_state(market)
        try:
            if not st_.get("ok"):
                raise ValueError("STATE")
            cand = [(sd, _dec(q), _dec(px),
                     PL.order_fee(_dec(q), _dec(px), po, st_["cfg"]))
                    for sd, q, px, po in legs]
            if any(x is None for c in cand for x in c):
                raise ValueError("CANDIDATE")
            v = PK.verdict(pk, pending=st_["pending"], cand=cand,
                           **self._profit_keep_state(st_))
        except Exception as exc:                               # noqa: BLE001
            evidence["profit_keep"] = {"error": type(exc).__name__}
            return PK.UNREADABLE
        evidence["profit_keep"] = v["detail"]
        return v["reason"]

    def _accum_split(self, market: str, up_won: Any) -> Any:
        """ACCUMULATION SPLIT for the settlement record (ACCUM_SPLIT_ENV=ON
        only; unset -> None and the record has no such key). Reporting
        only, from the durable order rows; a failure is reported, never
        raised."""
        if (os.environ.get(ACCUM_SPLIT_ENV) or "").strip() != "ON":
            return None
        try:
            from src import l5_btc5m_accum_split as AS
            from src import l5_btc5m_winwin_seed as WW
            cfg = WW.config()
            oq = (WW.SIZE_STATE.get("open_qty")
                  or (cfg["add_qty"] if isinstance(cfg, dict) else None))
            coef = taker_fee_coef_floor() or D("0.11")
            lots = []
            for c_, r in sorted(self._ledger["orders"].items()):
                if r.get("market") != market or r.get("side") not in C.SIDES:
                    continue
                q = _dec(r.get("filled_qty")) or ZERO
                if q <= 0:
                    continue
                lots.append({"id": c_, "side": r["side"], "qty": q,
                             "cost": _dec(r.get("filled_cost")) or ZERO,
                             "fee": booked_order_fee(r, q, coef),
                             "t": str(r.get("created_at") or "")})
            return AS.split(lots, up_won, oq)
        except Exception as exc:                               # noqa: BLE001
            return {"ok": False, "reason": type(exc).__name__}

    def _first_rung_fallback(self, st, pend, own, book, t, cfg, dcfg, fee,
                             slots, pl, fits, cl, wpk, book_at):
        """A single minimum-sized maker only when the ordinary ladder was empty.
        Never resize the ordinary ladder, an unmatched leg or a loss repair.
        The usual ranking, profit-keep and per-order checks still follow.
        """
        from src import l5_btc5m_winwin_seed as WW, l5_venue_constraints as VC
        from src import l5_live_safety as SAFE
        qty, cost = st["qty"], st["cost"]
        size, pk = WW.VENUE_QTY_STEP, _PK().config()
        if (not st.get("ok") or pend or (st.get("pending") and not own)
                or slots < 1 or len(own) > 1 or fee != ZERO
                or not isinstance(book, dict) or not isinstance(dcfg, dict)
                or not dcfg.get("engine") or dcfg.get("retention") != "STRICT"
                or not isinstance(pk, dict) or pk["retain"] < D(".60")
                or not WW.wholepos_surplus_on() or not WW.wholepos_sizing_on()
                or "asym_ctx" in wpk or WW.size_lots() is not None
                or WW.open_qty() != D(".50") or WW.open_threshold(cfg) != D(".50")
                or qty["UP"] != qty["DOWN"] or qty["UP"] < D(".50")
                or WW.floor(qty, cost) <= ZERO or cfg["min_qty"] > size
                or WW.ladder_rung_qtys(cl, cfg)[1] <= size
                or any(pl["open_lots"].values())):
            return None, "INELIGIBLE"
        spec = VC.from_book(book)
        age = _dec(book.get("age_s"))
        checked = self._now()
        limit = min(SAFE.AUTH_PRICING_MAX_STREAM_AGE_S, WW.wholepos_stale_s())
        if (not spec["ok"] or spec["min_qty"] != size or spec["tick"] != CENT
                or book.get("price_source") != "AUTH_WS"
                or age is None or age < ZERO or checked is None or book_at is None
                or checked < book_at or age + D(str((checked - book_at).total_seconds())) > limit
                or any(_dec(book.get("auth_" + k)) != _dec(book.get(k))
                       or (_dec(book.get(k + "_shares")) or ZERO) < size for k in ("bid", "ask"))):
            return None, "VENUE_OR_BOOK_UNVERIFIED"
        # Try existing levels at a single lot. Do not introduce new prices.
        micro, detail = WW.cheap_ladder(
            want=[], qty=qty, cost=cost, own=own, book=book, t_in_window_s=t,
            cfg=cfg, fee=fee, slots=slots, open_lots=pl["open_lots"], fits=fits,
            cl=dict(cl, rung_qty=size, min_rung_qty=size), **wpk)
        for w in micro:
            if (w.get("kind") != "LADDER_RUNG" or w.get("post_only") is not True
                    or w["qty"] != size or VC.check_order(w["price"], size, spec)
                    or w["price"] >= (WW.ask_of(w["side"], book) or ZERO)
                    or (own and own != [(w["side"], size, w["price"])])
                    or not fits([w])):
                continue
            if _PK().verdict(pk, **self._profit_keep_state(st), pending=[],
                             cand=[(w["side"], size, w["price"], ZERO)])["ok"]:
                return [w], dict(detail, rungs=[{"price": str(w["price"]), "qty": str(size)}])
        return None, "NO_PROTECTED_RUNG"

    def _winwin_cheap_ladder(self, market: str, want: List[Dict[str, Any]],
                             st_: Dict[str, Any], pend: List[Any],
                             own: List[Any], mine: List[Any],
                             t_in_window_s: Any, cfg: Dict[str, Any],
                             dcfg: Any, lims: Dict[str, Any], f: Any,
                             cap: Any, cl: Dict[str, Any],
                             lot_ceiling: Any = None, *, book_at=None
                             ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """The step's proposal with the cheap side quoted as a ladder (see
        WW.CHEAP_LADDER_ENV). Reuses the maker-hybrid FIFO pair ledger for
        the unmatched lots; the whole outstanding set (every order that is
        not this mode's + the proposal) is judged on the SAME exposure cap,
        any-subset hard limits and retention as the controller's own
        proposal; never more orders than the hard live-order bound."""
        from src import l5_btc5m_winwin_seed as WW
        qty, cost = st_["qty"], st_["cost"]
        #: WHOLE-POSITION SIZING (WW.WHOLEPOS_SIZING_ENV, default off: no extra argument, byte-identical call)
        _wpk = ({"pending": list(pend), "stale_s": _dec(str(self.params.stale_book_s))}
                if WW.wholepos_sizing_on() else {})
        #: CONTROLLED ASYMMETRIC ACCUMULATION (L5_BTC5M_ASYM_ACCUM, default unset: no extra argument)
        from src import l5_btc5m_asym_accum as _AA
        if _AA.mode() != "OFF":
            _wpk = dict(_wpk, asym_ctx={"pending": list(pend), "limits": lims,
                                                "market": market})
        committed = cost["UP"] + cost["DOWN"] + sum(
            (q * p + fe for _, q, p, fe in pend), ZERO)

        def fits(orders: List[Dict[str, Any]]) -> bool:
            add = [(w["side"], w["qty"], w["price"], w["qty"] * f)
                   for w in orders]
            if cap is not None and committed + sum(
                    (q * p + fe for _, q, p, fe in add), ZERO) > cap:
                return False
            allo = list(pend) + add
            if not WW.subset_risk(qty, cost, allo, lims)["ok"]:
                return False
            if not self._ww_observed_ok(st_, allo, cfg, dcfg):
                return False
            if _CPM().guard_on():
                #: the existing extend profit guard `_place` applies, on
                #: each rung against everything else that would rest
                for i, w in enumerate(orders):
                    if w.get("kind") != "LADDER_RUNG":
                        continue
                    if not _CPM().guard_verdict(
                            qty, cost, list(pend) + add[:i] + add[i + 1:],
                            [add[i]], _CPM().guard_retain()).get("ok"):
                        return False
            if dcfg is not None:
                from src import l5_btc5m_dynamic_inventory as DI
                return bool(DI.set_ok(qty, cost, allo, st_["fills"], dcfg,
                                      lims)["ok"])
            return bool(WW.set_reserve_ok(qty=qty, cost=cost, pending=allo,
                                          fills=st_["fills"], cfg=cfg))
        slots = self.max_live_orders - (len(self.live_orders()) - len(mine))
        pl = _MH().pair_ledger(self._mh_lots(market))
        _bk = (dict(self._step_book) if isinstance(
            getattr(self, "_step_book", None), Mapping) else None)
        _ps = WW.payoff_slots_config()
        if _ps is not None:
            #: PAYOFF-RANKED SLOTS (WW.PAYOFF_SLOTS_ENV, default unset: this
            #: branch is not entered). The ladder's result, then the one
            #: payoff evaluation on the same ledger and whole-set check.
            out, ltr = WW.cheap_ladder(
                want=want, qty=qty, cost=cost, own=own, book=_bk,
                t_in_window_s=t_in_window_s, cfg=cfg, fee=f, slots=slots,
                open_lots=pl["open_lots"], fits=fits, cl=cl, **_wpk)
            if (not out and not want and ltr.get("why") == "NO_RUNG_FITS"
                    and STRATEGY == ORIGIN.BTC5M and _ps != WW.INVALID
                    and os.getenv(FIRST_RUNG_ENV) == "ON" and all(
                        r.get("state") == LIVE and r.get("venue_order_id")
                        and r.get("post_only") is True and not r.get("cancel_requested")
                        and r.get("venue_state") == "ORDER_STATE_NEW" for _, r in mine)):
                extra, check = self._first_rung_fallback(
                    st_, pend, own, _bk, t_in_window_s, cfg, dcfg, f,
                    slots, pl, fits, cl, _wpk, book_at)
                if extra:
                    out, ltr = extra, dict(check, first_rung="NO_RUNG_FITS_RETRY")
                else:
                    ltr["first_rung"] = check
            if lot_ceiling is not None:
                out, ctr = WW.lot_complement(
                    want=out, qty=qty, own=own, book=_bk, cfg=cfg, fee=f,
                    open_lots=pl["open_lots"], fits=fits, ceiling=lot_ceiling)
                ltr = dict(ltr, lot_complement=ctr)
            if _ps == WW.INVALID:
                return out, dict(ltr, payoff_slots={
                    "on": False, "why": "PARAMS_INVALID_OFF"})
            try:
                out2, ptr = WW.payoff_slots(
                    want=want, out=out, qty=qty, cost=cost, pending=pend,
                    own=own, book=_bk, t_in_window_s=t_in_window_s, cfg=cfg,
                    fee=f, slots=slots, open_lots=pl["open_lots"],
                    pairs=pl["pairs"], fits=fits, ps=_ps,
                    lot_ceiling=lot_ceiling)
            except Exception as exc:                           # noqa: BLE001
                #: fail to the ladder's own result, never to something new
                out2, ptr = out, {"on": True, "why": "ERROR_UNCHANGED",
                                  "error": type(exc).__name__}
            _gap_mode = os.environ.get(WW.FINISH_GAP_ENV)
            if _gap_mode in ("ON", "REPAIR"):
                try:
                    if WW.keep_valid_resting_ticks() is None:
                        # Without retention the scorer may repeatedly withdraw
                        # a valid full complement and send it again next step.
                        ptr["finish_gap"] = {"why": "INACTIVE_NEEDS_KEEP_VALID_RESTING"}
                    else:
                        out2, ptr["finish_gap"] = WW.finish_gap(
                            orders=out2, qty=qty, cost=cost, pending=pend,
                            cfg=cfg, fee=f, fits=fits)
                        if (_gap_mode == "REPAIR" and qty["UP"] == qty["DOWN"]
                                and WW.floor(qty, cost) <= ZERO and WW.opening_established(qty, cfg)):
                            if ptr.get("why") not in ("OK", "UNCHANGED"):
                                ptr["repair"] = {"why": "NO_RANKED_ORDER"}
                                return [], dict(ltr, payoff_slots=ptr)

                            def future_fits(add, comp):
                                # The conditional complement is checked AFTER the add fills.
                                # Never put its extra quantity on the current proposal.
                                side, q = add["side"], add["qty"]
                                paid = q * (add["price"] + f)
                                debt = comp["qty"] * (comp["price"] + f)
                                if cap is not None and committed + paid + debt > cap:
                                    return False
                                fq = dict(qty, **{side: qty[side] + q})
                                fc = dict(cost, **{side: cost[side] + paid})
                                state = dict(qty=fq, cost=fc, fills=list(st_["fills"]) + [(side, q, paid)])
                                future = [(comp["side"], comp["qty"], comp["price"], comp["qty"] * f)]
                                return (WW.subset_risk(fq, fc, future, lims)["ok"]
                                        and self._winwin_reserve_ok(state, future, cfg, dcfg, lims))

                            out2, ptr["repair"] = WW.repair_balanced(
                                orders=out2, qty=qty, cost=cost, pending=pend,
                                cfg=cfg, fee=f, fits=fits, book=_bk, stale_s=self.params.stale_book_s,
                                ceiling=lot_ceiling, fills=st_["fills"],
                                future_fits=future_fits, t_in_window_s=t_in_window_s)
                except Exception as exc:                       # noqa: BLE001
                    out2, ptr["finish_gap"] = [], {
                        "why": "GAP_CHECK_REFUSED", "error": type(exc).__name__}
            if (os.environ.get(RUNG_EDGE_ENV) == "ON"
                    and WW.opening_established(qty, cfg)):
                out2, ptr["rung_vetoes"] = screen_rungs(
                    out2, qty, cost, _bk, lot_ceiling, f, self.params.stale_book_s)
            return out2, dict(ltr, payoff_slots=ptr)
        _psm = WW.payoff_slots_measure_config()
        if _psm is not None:
            #: MEASUREMENT MODE (value MEASURE only; otherwise this branch is
            #: not entered): the live result is computed by the SAME calls
            #: as with the switch unset, returned untouched, and the rule is
            #: evaluated beside it for the trace only
            if lot_ceiling is not None:
                out, ltr = WW.cheap_ladder(
                    want=want, qty=qty, cost=cost, own=own, book=_bk,
                    t_in_window_s=t_in_window_s, cfg=cfg, fee=f, slots=slots,
                    open_lots=pl["open_lots"], fits=fits, cl=cl, **_wpk)
                out, ctr = WW.lot_complement(
                    want=out, qty=qty, own=own, book=_bk, cfg=cfg, fee=f,
                    open_lots=pl["open_lots"], fits=fits, ceiling=lot_ceiling)
                ltr = dict(ltr, lot_complement=ctr)
            else:
                out, ltr = WW.cheap_ladder(
                    want=want, qty=qty, cost=cost, own=own, book=_bk,
                    t_in_window_s=t_in_window_s, cfg=cfg, fee=f, slots=slots,
                    open_lots=pl["open_lots"], fits=fits, cl=cl, **_wpk)
            try:
                rec = self._payoff_slots_measure(
                    market, _psm, want, out, qty, cost, pend, own, _bk,
                    t_in_window_s, cfg, f, slots, pl, fits, lot_ceiling)
                if rec is not None:
                    ltr = dict(ltr, payoff_slots_measure=rec)
            except BaseException as exc:                       # noqa: BLE001
                if not isinstance(exc, Exception):
                    raise
                try:
                    ltr = dict(ltr, payoff_slots_measure={
                        "mode": "MEASURE", "error": type(exc).__name__})
                except Exception:                              # noqa: BLE001
                    pass
            return out, ltr
        if lot_ceiling is not None:
            #: LOT-PRICED COMPLEMENT (WW.LOT_COMPLEMENT_ENV): same whole-set
            #: check, same ledger, applied to the ladder's result
            out, ltr = WW.cheap_ladder(
                want=want, qty=qty, cost=cost, own=own, book=_bk,
                t_in_window_s=t_in_window_s, cfg=cfg, fee=f, slots=slots,
                open_lots=pl["open_lots"], fits=fits, cl=cl, **_wpk)
            #: WHOLE-POSITION REBALANCE (default off): EVERY outstanding
            #: order of this market (this mode's included, cancel-pending
            #: included) counts in the worst case
            _wk = ({"cost": cost, "pending": list(st_["pending"]),
                    "wpr": True,
                    "slots_free": slots - len(out)}
                   if WW.whole_position_rebalance_on() else {})
            out, ctr = WW.lot_complement(
                want=out, qty=qty, own=own, book=_bk, cfg=cfg, fee=f,
                open_lots=pl["open_lots"], fits=fits, ceiling=lot_ceiling,
                **_wk)
            return out, dict(ltr, lot_complement=ctr)
        return WW.cheap_ladder(
            want=want, qty=qty, cost=cost, own=own,
            book=(dict(self._step_book) if isinstance(
                getattr(self, "_step_book", None), Mapping) else None),
            t_in_window_s=t_in_window_s, cfg=cfg, fee=f, slots=slots,
            open_lots=pl["open_lots"], fits=fits, cl=cl, **_wpk)

    def _payoff_slots_measure(self, market: str, ps: Any, want: Any, out: Any,
                              qty: Any, cost: Any, pend: Any, own: Any,
                              book: Any, t_in_window_s: Any, cfg: Any, f: Any,
                              slots: int, pl: Any, fits: Any,
                              lot_ceiling: Any) -> Any:
        """MEASUREMENT MODE record, or None (nothing to say this step).
        Never changes `out`: it is given copies, and its result is only
        compared. One record per decision where the rule's set differs from
        the live one -- at once when the difference is a new one, else at
        most every PAYOFF_SLOTS_MEASURE_EVERY_S of the window (the number
        left out is in `suppressed`). Carries no order id."""
        import time
        from src import l5_btc5m_winwin_seed as WW
        st = self.__dict__.setdefault("_psm_state", {})
        if st.get("off"):
            return None
        if ps == WW.INVALID:
            if st.get("invalid_said"):
                return None
            st["invalid_said"] = True
            return {"mode": "MEASURE", "on": False,
                    "why": "PARAMS_INVALID_OFF"}
        t0 = time.perf_counter()
        live = [dict(w) for w in out]
        out2, ptr = WW.payoff_slots(
            want=[dict(w) for w in want], out=[dict(w) for w in out],
            qty=dict(qty), cost=dict(cost), pending=list(pend),
            own=list(own or []), book=None if book is None else dict(book),
            t_in_window_s=t_in_window_s, cfg=cfg, fee=f, slots=slots,
            open_lots=pl["open_lots"], pairs=pl["pairs"], fits=fits, ps=ps,
            lot_ceiling=lot_ceiling)
        took = time.perf_counter() - t0
        if took > PAYOFF_SLOTS_MEASURE_BUDGET_S:
            st["off"] = True
            return {"mode": "MEASURE", "on": False, "why": "DISABLED_SLOW",
                    "eval_s": round(took, 4)}

        def _n(d: Any) -> str:
            return format(D(str(d)).normalize(), "f")

        def key(ws: Any) -> Any:
            return sorted((w["side"], _n(w["price"]), _n(w["qty"]))
                          for w in ws)
        kl, kw = key(live), key(out2)
        if kl == kw:
            return None
        sig = (market, tuple(kl), tuple(kw))
        t = _dec(t_in_window_s)
        last = st.get("last")
        if (last is not None and last[0] == sig and t is not None
                and last[1] is not None and ZERO <= t - last[1]
                < PAYOFF_SLOTS_MEASURE_EVERY_S):
            st["suppressed"] = st.get("suppressed", 0) + 1
            return None
        st["last"] = (sig, t)

        def row(w: Any) -> Dict[str, Any]:
            r = {"side": w["side"], "price": _n(w["price"]),
                 "qty": _n(w["qty"]), "kind": w.get("kind")}
            for k in ("payoff_slot", "payoff_cut", "class"):
                if w.get(k) is not None:
                    r[k] = w.get(k)
            return r
        rec = {
            "mode": "MEASURE", "why": ptr.get("why"),
            "live": [row(w) for w in live],
            "would": [row(w) for w in out2],
            #: in the rule's set and not in the live one / the reverse
            "would_admit": [row(w) for w in out2
                            if (w["side"], _n(w["price"]), _n(w["qty"]))
                            not in kl],
            "would_refuse": [row(w) for w in live
                             if (w["side"], _n(w["price"]), _n(w["qty"]))
                             not in kw],
            "would_restore": [row(w) for w in out2 if w.get("payoff_slot")],
            "selected": ptr.get("selected"), "dropped": ptr.get("dropped"),
            "unmatched": ptr.get("unmatched"),
            "payoff_now": ptr.get("payoff_now"),
            "payoff_all_fill": ptr.get("payoff_all_fill"),
            "time_factor": ptr.get("time_factor"),
            "suppressed": st.pop("suppressed", 0),
            "eval_s": round(took, 4)}
        return rec

    def _winwin_set_precheck(self, market: str, now: Optional[dt.datetime],
                             legs: List[Dict[str, Any]], lims: Dict[str, Any],
                             f: Any, cfg: Dict[str, Any],
                             dcfg: Any = None) -> Dict[str, Any]:
        """Side-effect-free admission of a WHOLE set before any leg is
        placed: free order slots, shared-reservation room for the summed
        new notional (against exactly the cap `_place` enforces, via
        `_reservation_cap`; an unreadable reservation fails closed), subset
        risk and reserve on every open order plus the full set, and the profit lock on each leg."""
        from src import l5_btc5m_winwin_seed as WW
        if len(self.live_orders()) + len(legs) > self.max_live_orders:
            return {"ok": False, "why": "SLOT_BOUND"}
        st2 = self._profit_lock_state(market)
        if not st2.get("ok"):
            return {"ok": False, "why": "STATE_RECHECK"}
        add = [(w["side"], w["qty"], w["price"], w["qty"] * f) for w in legs]
        if not self._ww_observed_ok(st2, list(st2["pending"]) + add, cfg, dcfg):
            return {"ok": False, "why": "OBSERVED_RESERVE"}
        if dcfg is not None:
            from src import l5_btc5m_dynamic_inventory as DI
            dk = DI.set_ok(st2["qty"], st2["cost"], list(st2["pending"]) + add,
                           st2["fills"], dcfg, lims)
            if not dk["ok"]:
                return {"ok": False, "why": ("RESERVE" if dk["breach"] == ["RETENTION"]
                                             else "SUBSET_RISK"),
                        "breach": dk["breach"]}
        else:
            rk = WW.subset_risk(st2["qty"], st2["cost"],
                                list(st2["pending"]) + add, lims)
            if not rk["ok"]:
                return {"ok": False, "why": "SUBSET_RISK", "breach": rk["breach"]}
            if not WW.set_reserve_ok(qty=st2["qty"], cost=st2["cost"],
                                     pending=list(st2["pending"]) + add,
                                     fills=st2["fills"], cfg=cfg):
                return {"ok": False, "why": "RESERVE"}
        notional = sum((w["price"] * w["qty"] for w in legs), ZERO)
        if self.size_scaled():
            #: SIZE-SCALED STAGE: the whole set must fit this lane's account
            #: share (checked per order in `_place`) and the worst-case
            #: settlement loss bounds, BEFORE any leg is placed
            _lc = lane_cap()
            if _lc is None:
                return {"ok": False, "why": "ACCOUNT_LANES_UNREADABLE"}
            _oe = self._own_exposure()
            if _oe["resting"] + _oe["filled"] + notional > _lc:
                return {"ok": False, "why": "ACCOUNT_EXPOSURE_CAP",
                        "own_usd": _s(_oe["resting"] + _oe["filled"]),
                        "adding": _s(notional), "cap_usd": _s(_lc)}
        #: the SAME cap `_place` hands the reservation (envelope, daily
        #: loss, campaign loss halt, unsettled worst case), and an
        #: unreadable shared budget is not an empty one: fail closed.
        _rx: Dict[str, Any] = {}
        cap, why = self._reservation_cap(market, now, _rx)
        if why is not None:
            return {"ok": False, "why": "SHARED_RESERVATION",
                    "reason": why[0]}
        if self.size_scaled():
            # Leave slack for the same rounded-up taker fee the reservation
            # would add to the no-fill scenario. q*p*(1-p) peaks at p=0.50.
            # Tighten only this precheck, never change or credit a hold.
            _buf = None
            if (os.environ.get(FEE_ROOM_ENV) == "ON"
                    and os.environ.get(WW_OPEN_TAKER_ENV) == "ON"
                    and resv_gross_loss_split_on() and open_pair_or_skip_on()
                    and len(legs) == 2 and {w["side"] for w in legs} == {"UP", "DOWN"}
                    and all(w.get("kind") == "OPEN_2S" and w.get("post_only") is True
                            for w in legs)
                    and not st2["pending"] and not any(st2["qty"].values())):
                _budget = _dec(_rx.get("scaled_campaign_loss_budget_usd"))
                _buf = self._resv_fee(max(w["qty"] for w in legs), D("0.5"), False)
                if _budget is None or _buf is None:
                    return {"ok": False, "why": "OPEN_FEE_ROOM_UNREADABLE"}
            # Protect at-bid entries only, before either maker is sent.
            # Existing research inputs and all their refusals stay intact.
            _opening = {}
            if (_buf is None and os.getenv("L5_BTC5M_OPEN_KEEP_BID") == "ON"
                    and WW.wholepos_surplus_on() and os.getenv(WW_OPEN_TAKER_ENV) == "ON"
                    and resv_gross_loss_split_on() and open_pair_or_skip_on()
                    and not st2["pending"] and not any(st2["qty"].values())
                    and len(legs) == 2 and {w["side"] for w in legs} == {"UP", "DOWN"}
                    and all(w.get("kind") == "OPEN_2S" and w.get("post_only") is True
                            for w in legs)):
                _opening["recovery_qty"] = max(w["qty"] for w in legs)
            _f = self._scaled_loss_fault(
                market, [(w["side"], w["qty"], w["price"]) for w in legs],
                now, _rx if _buf is None else dict(
                    _rx, scaled_campaign_loss_budget_usd=_s(_budget - _buf)), **_opening)
            if _f is not None:
                if _buf is not None and _f[0] == "CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM":
                    need = D(_f[1]["worst_case_loss_usd"]) + D(_f[1]["other_holds_usd"])
                    if need <= _budget:
                        return {"ok": False, "why": "OPEN_RECOVERY_FEE_ROOM",
                                "detail": dict(_f[1], fee_buffer_usd=_s(_buf),
                                               unbuffered_budget_usd=_s(_budget))}
                    return {"ok": False, "why": _f[0],
                            "detail": dict(_f[1], budget_usd=_s(_budget))}
                return {"ok": False, "why": _f[0], "detail": _f[1]}
        _pkr = None if (simple_rules_on() or _PK().config() is None
                        ) else self._profit_keep_refusal(
            market, [(w["side"], w["qty"], w["price"], True) for w in legs],
            _rx)
        if _pkr is not None:
            return {"ok": False, "why": "PROFIT_KEEP", "reason": _pkr}
        if _CPM().priority_on() or _CPM().guard_on():
            #: completion priority (default OFF): the SAME cap `_place`
            #: would compute for this whole set
            cap, _cpr, _ = self._completion_priority(
                market, [(w["side"], w["qty"], w["price"], True)
                         for w in legs], cap, now)
            if _cpr is not None:
                return {"ok": False, "why": "PROFIT_GUARD", "reason": _cpr}
        agg = RESV.aggregate()
        if not agg.get("ok"):
            return {"ok": False, "why": "SHARED_RESERVATION",
                    "reason": agg.get("reason") or "RESERVATION_UNREADABLE"}
        if agg["usd"] + notional > cap:
            return {"ok": False, "why": "SHARED_RESERVATION",
                    "reason": "RESERVATION_WOULD_EXCEED_CAP",
                    "aggregate_usd": _s(agg["usd"]), "adding": _s(notional),
                    "cap_usd": _s(cap)}
        if self._profit_lock_on(market):
            for w in legs:
                _pl = self._profit_lock_verdict(market, {
                    "op": "PLACE", "side": w["side"], "price": w["price"],
                    "qty": w["qty"], "post_only": True, "intent": "BUY",
                    "reason": WW.REASON}, now)
                if not _pl.get("ok"):
                    return {"ok": False, "why": "PROFIT_LOCK",
                            "reason": _pl.get("reason")}
        return {"ok": True, "why": None}

    def _hard_expiry_unwind(self, now: dt.datetime,
                            report: Dict[str, Any]) -> None:
        """Past the hard expiry: cancel every resting order of ours by
        exact id (`_cancel`, which re-reads and books racing fills), latch
        the durable state once per process, report it. Sends no order."""
        why = HX.passed(now)
        cancelled, unresolved = [], []
        for coid in sorted(self.live_orders()):
            res = self._cancel(coid, now, report["fills"])
            if res.get("refused") or res.get("read_error") \
                    or not res.get("terminal"):
                unresolved.append(coid)
            else:
                cancelled.append(coid)
                report["cancelled"].append(res)
        if cancelled:
            self._refresh_halt()
            self._save_or_halt()
        latch = getattr(self, "_hard_expiry_state", None)
        if latch is None:
            latch = self._hard_expiry_state = self._hard_expiry_latch(now, why)
            try:
                print("L5_BTC5M_CAMPAIGN_HARD_EXPIRY %s" % json.dumps(
                    dict(latch, cancelled_now=cancelled,
                         still_open=unresolved),
                    sort_keys=True, default=str), flush=True)
            except Exception:                                  # noqa: BLE001
                pass
        report["hard_expiry"] = dict(latch, cancelled_now=cancelled,
                                     still_open=unresolved, can_submit=False)

    @staticmethod
    def _hard_expiry_latch(now: dt.datetime, why: str) -> Dict[str, Any]:
        """ARMED -> MONITOR, durably, at the hard expiry. A latch (HALTED /
        STOPPED) is never overwritten; MONITOR re-arms only through a new
        `enter_armed`, which itself refuses past the hard expiry."""
        eff = HX.effective()
        out: Dict[str, Any] = {
            "reason": why, "binding": eff.get("binding"),
            "expiry_utc": (eff["expiry"].isoformat()
                           if eff.get("expiry") else None),
            "state_before": None, "state_written": None}
        try:
            st = PMODE.read_state()
            out["state_before"] = st.get("state")
            if st.get("ok") and st.get("state") == PMODE.ARMED:
                w = PMODE.write_state(
                    PMODE.MONITOR, why="%s:%s" % (why, out["expiry_utc"]),
                    now=now)
                out["state_written"] = PMODE.MONITOR if w.get("ok") else (
                    "WRITE_FAILED:%s" % w.get("reason"))
        except Exception as exc:                               # noqa: BLE001
            out["state_written"] = "ERROR:%s" % type(exc).__name__
        return out

    def _campaign_terminal_unwind(self, now: Optional[dt.datetime],
                                  report: Dict[str, Any]) -> None:
        """Cancel every resting order of ours, by exact id (`_cancel`), and
        print ONE L5_BTC5M_CAMPAIGN_TERMINAL line per process. Sends no
        order; never clears the latch."""
        term = self._campaign_terminal
        cancelled, unresolved = 0, 0
        for coid in sorted(self.live_orders()):
            res = self._cancel(coid, now, report["fills"])
            if res.get("refused") or res.get("read_error") \
                    or not res.get("terminal"):
                unresolved += 1
            else:
                cancelled += 1
                report["cancelled"].append(res)
        if cancelled:
            self._refresh_halt()
            self._save_or_halt()
        report["campaign_terminal"] = {
            k: v for k, v in term.items() if k != "logged"}
        report["campaign_terminal"].update(
            cancelled_now=cancelled, still_open=unresolved, can_submit=False)
        if not term.get("logged"):
            term["logged"] = True
            try:
                print("L5_BTC5M_CAMPAIGN_TERMINAL %s" % json.dumps(dict(
                    report["campaign_terminal"],
                    note=("campaign loss halt terminal (%s); "
                          "no further submissions in this process, resting "
                          "orders cancelled by exact id, process stays up "
                          "disarmed for the watchdog registry; nothing "
                          "rearms" % term.get("reason"))),
                    sort_keys=True, default=str),
                      flush=True)
            except Exception:                                  # noqa: BLE001
                pass

    def _accum_housekeeping(self, market, now, todo, arm_on, report):
        own = [o["id"] for o in self._resting(market, now)
               if o.get("reason") == C.ACCUM_REASON
               and not o.get("cancel_pending")]
        have = {o.get("id") for o in todo if o.get("op") == "CANCEL"}
        own = [i for i in own if i not in have]
        if not own:
            return todo
        why = None
        if not arm_on:
            why = "ACCUM_ARM_NOT_ON"
        else:
            core = [o for o in todo if o.get("op") == "PLACE"
                    and o.get("reason") != C.ACCUM_REASON]
            live = set(self.live_orders())
            after = (len(live) - len(have & live) + len(core)
                     + sum(1 for o in todo if o.get("op") == "PLACE"
                           and o.get("reason") == C.ACCUM_REASON))
            if core and after > self.max_live_orders:
                why = "ACCUM_YIELD_SLOT"
                todo = [o for o in todo if not (
                    o.get("op") == "PLACE"
                    and o.get("reason") == C.ACCUM_REASON)]
        if why is None:
            return todo
        report.setdefault("accumulation_housekeeping", []).append(
            {"why": why, "n": len(own)})
        return [{"op": "CANCEL", "id": i, "reason": why}
                for i in own] + list(todo)

    # ------------------------------------------------------ window's end

    def end_of_window(self, market: str) -> Dict[str, Any]:
        """Cancel every one of OUR open orders in `market`, each by its own
        venue id, and say what each one read as afterwards."""
        now = self._now()
        report: Dict[str, Any] = {
            "market": market, "cancelled": [], "filled": [], "still_open": [],
            "unresolved": [], "fills": [], "inventory": None,
            "halted_reason": None}
        if self._ledger_ok:
            for coid, row in sorted(self.live_orders().items()):
                if row["market"] != market:
                    continue
                res = self._cancel(coid, now, report["fills"])
                if res.get("refused") or res.get("read_error"):
                    report["unresolved"].append(res)
                elif not res["terminal"]:
                    report["still_open"].append(res)
                elif res["state"] == FILLED:
                    report["filled"].append(res)
                else:
                    report["cancelled"].append(res)
            self._refresh_halt()
            self._save_or_halt()
            report["inventory"] = self.inventory(market)
        report["halted_reason"] = self.halted_reason
        return report

    # ---------------------------------------------------------- settlement

    def settlement_arithmetic(self, market: str, up_won: bool
                              ) -> Dict[str, Any]:
        """What `market` would settle to from OUR booked fills. READ-ONLY.

        Each winning share redeems $1, each losing share nothing. This is
        arithmetic, not a credit: label it realized only once the venue has
        paid. With an order still unresolved the result is provisional.
        """
        if not isinstance(up_won, bool):
            raise ValueError("up_won must be True or False")
        legs = self.inventory(market)
        up, down = legs[C.UP], legs[C.DOWN]
        matched = min(up["qty"], down["qty"])
        pair = (up["cost"] / up["qty"] + down["cost"] / down["qty"]
                if matched > 0 else None)
        if up["qty"] > down["qty"]:
            residual_side, residual = C.UP, up["qty"] - down["qty"]
        elif down["qty"] > up["qty"]:
            residual_side, residual = C.DOWN, down["qty"] - up["qty"]
        else:
            residual_side, residual = None, ZERO
        cost = up["cost"] + down["cost"]
        redemption = up["qty"] if up_won else down["qty"]
        unresolved = sorted(c for c, r in self._ledger["orders"].items()
                            if r["market"] == market and r["state"] in OPEN)
        #: WHERE THE RESULT CAME FROM. Reporting only: nothing below reads
        #: it, and a failure to build it never fails a settlement.
        try:
            attribution = ATTR.attribute(
                [{"side": r["side"], "qty": r["filled_qty"],
                  "cost": r["filled_cost"], "fee": r.get("venue_fees")}
                 for _c, r in sorted(
                     self._ledger["orders"].items(),
                     key=lambda kv: (str(kv[1].get("created_at") or ""),
                                     kv[0]))
                 if r["market"] == market], up_won)
            #: strings throughout: this record is written to the ledger
            #: and logged, and a Decimal is not JSON
            attribution = {
                k: ({kk: (_s(vv) if isinstance(vv, Decimal) else vv)
                     for kk, vv in v.items()} if isinstance(v, dict)
                    else _s(v) if isinstance(v, Decimal) else v)
                for k, v in attribution.items()}
        except Exception as exc:                               # noqa: BLE001
            attribution = {"ok": False, "reason": type(exc).__name__}
        _acc = self._accum_split(market, up_won)
        return {"market": market, "up_won": up_won, "matched_qty": matched,
                "attribution": attribution,
                **({} if _acc is None else {"accum_split": _acc}),
                "pair_cost": pair, "residual_side": residual_side,
                "residual_qty": residual, "cost_total": cost,
                "redemption_total": redemption,
                "settlement_pnl": redemption - cost,
                "unresolved_orders": unresolved,
                "provisional": bool(unresolved),
                #: whether cost_total carries the venue fees (see inventory)
                "fees_in_cost": bool(straddle_payoff_sizing()),
                "origin": STRATEGY,
                "cost_basis": ORIGIN.BASIS_AUTHENTICATED,
                "label": ("settlement arithmetic from booked fills; realized "
                          "only when the venue credits the redemption")}

    def settle(self, market: str, up_won: bool) -> Dict[str, Any]:
        """Record the settlement of `market`, ONCE. `up_won` must be the
        venue's own settlement, never a mark or a guess.

        With an order still unresolved nothing is recorded and the market
        keeps counting as exposure. Once recorded, the same outcome returns
        the same figures and writes nothing; the OTHER outcome raises --
        a settled result is not something a later call may reverse.
        """
        out = self.settlement_arithmetic(market, up_won)
        if _MH().on():
            #: M telemetry: matched vs residual, fill classes (accounting)
            try:
                out["maker_hybrid"] = self.mh_settled_split(market, up_won)
            except Exception as exc:                           # noqa: BLE001
                out["maker_hybrid"] = {"error": type(exc).__name__}
        prior = self._ledger["settled"].get(market)
        if prior is not None:
            if prior.get("up_won") is not up_won:
                raise ValueError("%s is already settled with the other "
                                 "outcome" % market)
            return dict(out, already_settled=True,
                        settled_at=prior.get("settled_at"))
        if self._ledger_ok and not out["provisional"]:
            now = self._now()
            out["settled_at"] = now.isoformat() if now is not None else None
            self._ledger["settled"][market] = {
                k: (_s(v) if isinstance(v, Decimal) else v)
                for k, v in out.items()}
            self._save_or_halt()
        return out
