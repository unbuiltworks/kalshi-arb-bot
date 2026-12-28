#!/usr/bin/env python3
"""Generate (and self-validate) the BTC5m bounded-campaign arming package.

OFFLINE. Reads no environment variable, no credential, no venue; prints
JSON documents only. It arms nothing: the owner sets the printed values
by hand, for an exact SHA, under their own approval.

Prints, for N consecutive 5-minute windows from T0 (or, with
--window-starts, for exactly the listed window starts, which need not be
consecutive; the package then ends at the end of the last listed window):
  L5_PERSISTENT_ENVELOPE              (l5_persistent_mode.parse_envelope)
  L5_CAMPAIGN_APPROVAL_BTC5M          (l5_campaign_approval.ApprovalGate;
                                       the fleet maps it into the child as
                                       L5_CAMPAIGN_APPROVAL, also mirrored
                                       for a direct first-check runner)
  L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN   (l5_behaviour_probe.read_campaign_document)
  L5_BTC5M_CAMPAIGN_LOSS_HALT         (l5_btc5m_execution.campaign_loss_verdict)
  L5_BTC5M_NOT_AFTER / L5_LIVE_AUTH_NOT_AFTER (last window end)

and then validates every document through the release's OWN parsers at
each window's start, plus `PMODE.enter_armed` (against a throwaway state
file in a temp dir) and the preflight's `self_closing_rows`.

The first-check arm set describes the effective BTC5m child. Never replace
an existing approval in a shared service. Its static closeout only disarms.
Retiring documents requires an exact, reconciled BTC5m-only readback via
first_check_retirement after disarm.

NOT PRINTED, NOT NEEDED: PMUS_Q1_ARM. The owner sets it equal to the
existing PMUS_Q1_SESSION_ID value; this script never reads either.

Usage:
  python scripts/l5_btc5m_arming_package.py --t0 2026-12-08T07:15Z \
      --campaign-id btc5m-campaign-20261208-0715z --deployment <L5_DEPLOYMENT_ID>
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import secrets
import sys
import tempfile
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import l5_behaviour_probe as PROBE            # noqa: E402
from src import l5_btc5m_campaign_preflight as PRE     # noqa: E402
from src import l5_btc5m_execution as X                # noqa: E402
from src import l5_btc5m_hard_expiry as HX             # noqa: E402
from src import l5_campaign_approval as CA             # noqa: E402
from src import l5_persistent_mode as PMODE            # noqa: E402
from src import l5_btc5m_stage_limits as STAGE         # noqa: E402

UTC = dt.timezone.utc
SERIES = "cpc-btc-updown-5m-"
STRATEGY = "STRADDLE"
N_WINDOWS = 12
#: NO DEFAULT (owner #251 16:37Z): the campaign loss cap is sized to the
#: FRESH remaining room the owner supplies (--campaign-loss-usd). It may
#: never exceed the previously approved ceiling below.
#:
#: LARGER PACKAGE (2026-12-10, LARGER_PACKAGE.md): the HARD upper ceilings
#: are raised to the owner's package (campaign loss 2.00, exposure 2.00,
#: window loss 0.50). They are ceilings, not defaults: every value is still
#: the owner's explicit flag, and the legacy defaults below are unchanged.
CAMPAIGN_LOSS_CEILING_USD = "2.00"
#: hard ceiling for --exposure-usd (envelope aggregate/per-market and the
#: approval's max_total_exposure_usd)
CAMPAIGN_EXPOSURE_CEILING_USD = "2.00"
#: legacy default exposure when --exposure-usd is not given
CAMPAIGN_EXPOSURE_USD = "0.60"
#: hard ceiling for an EXPLICIT --window-loss-usd
MAX_WINDOW_LOSS_CEILING_USD = "0.50"
#: the per-window cap derived when --window-loss-usd is not given (legacy)
DEFAULT_WINDOW_LOSS_USD = "0.20"
#: hard ceiling for --daily-loss-usd: the envelope's own code ceiling (and
#: never above the approval gate's)
DAILY_LOSS_CEILING_USD = str(min(PMODE.MAX_DAILY_LOSS_USD,
                                 CA.MAX_DAILY_LOSS_USD))
#: hard ceilings for the per-window unmatched cap (never above the window
#: loss cap; the lane clamps to its own ceiling as well)
MAX_UNMATCHED_CEILING_USD = "0.40"
#: the per-side cost ceiling the PAIR mode's subset-risk check reads
SIDE_CAP_USD = "1.20"

#: SIZE-AWARE STAGE (default None: every ceiling above exactly as it is).
#: `set_stage("5")` selects a LIMITS_BY_SIZE.md section-9 stage table
#: (src/l5_btc5m_stage_limits.STAGES): every ceiling of this script becomes
#: the stage's stated value, the package carries L5_BTC5M_STAGE_LIMITS and
#: every document carries the same table under `size_stage_limits`, and the
#: package is refused unless every document's limits EQUAL the table.
STAGE_TABLE = None

#: THE SMALL TEST STAGE (tooling only; no lane behaviour reads this name).
#: `--stage 0.5`: 0.50 contracts per side over 1 to 3 windows, with the
#: limits the 23 Dec "0.5x3" packages and the last live "0.5x12" package
#: carried (values copied from those packages, none derived here). The
#: table is named "0.5x<windows>" and states its own window count, exactly
#: as those packages did, and must pass the stage module's own `parse()`.
#: It lives here, not in STAGE.STAGES, because its window count is chosen
#: per package (1..3) and that module is read by the lane.
SMALL_STAGE = "0.5"
SMALL_STAGE_MAX_WINDOWS = 3
SMALL_STAGE_LIMITS = {
    "contracts": "0.50", STAGE.SCALING_KEY: STAGE.SCALING_OPEN_QTY,
    "exposure_usd": "1.00", "side_usd": "1.00",
    "campaign_loss_usd": "0.50", "daily_loss_usd": "4",
    "window_loss_usd": "0.50", "unmatched_usd": "0.40",
    "taker_allowance_usd": "0.04",
    "taker_allowance_per_contract_usd": "0.08"}
INDEPENDENT_STAGE = "0.1"
STAGE_CHOICES = list(STAGE.STAGES) + [SMALL_STAGE, INDEPENDENT_STAGE]
#: the lane's consecutive-window overlap switch (l5_btc5m_runner
#: CAMPAIGN_OVERLAP_ENV). The small stage is approved with overlap
#: DISABLED: a variable set that carries this key at all is refused.
CAMPAIGN_OVERLAP_ENV = "L5_BTC5M_CAMPAIGN_OVERLAP"
OVERLAP_NOTE = (
    "overlap DISABLED for this stage: the package carries no %s and is "
    "refused if a set adds it. NOT CHECKED HERE: the same variable must "
    "also be unset on the lane service itself; this tool reads no service."
    % CAMPAIGN_OVERLAP_ENV)


def small_stage_table(windows, taker_allowance=True) -> dict:
    """The small stage's table for `windows` (1..SMALL_STAGE_MAX_WINDOWS).
    `taker_allowance=False` (inventory-first or maker-only position-cycle): the same
    limits WITHOUT the two taker-allowance keys."""
    try:
        n = int(windows)
    except (TypeError, ValueError):
        n = 0
    if n > SMALL_STAGE_MAX_WINDOWS:
        raise SystemExit(
            "TOO_MANY_WINDOWS_FOR_STAGE: stage %s allows at most %d windows, "
            "got %d" % (SMALL_STAGE, SMALL_STAGE_MAX_WINDOWS, n))
    if n < 1:
        raise SystemExit("stage %s needs 1 to %d windows"
                         % (SMALL_STAGE, SMALL_STAGE_MAX_WINDOWS))
    table = dict(SMALL_STAGE_LIMITS, stage="%sx%d" % (SMALL_STAGE, n),
                 windows=str(n))
    if not taker_allowance:
        for k in STAGE.ALLOWANCE_KEYS:
            table.pop(k)
    if STAGE.parse(table) is None:
        raise SystemExit("SMALL_STAGE_TABLE_REFUSED_BY_STAGE_PARSER")
    return table


def small_stage_selected() -> bool:
    """True when the selected stage table IS the small stage's (also when
    a caller set the same table directly)."""
    st = STAGE_TABLE
    if st is None or str(st.get("windows")) not in tuple(
            str(i) for i in range(1, SMALL_STAGE_MAX_WINDOWS + 1)):
        return False
    full = dict(SMALL_STAGE_LIMITS, windows=str(st["windows"]),
                stage="%sx%s" % (SMALL_STAGE, st["windows"]))
    if st.get("stage") == "0.1x3":
        return dict(st) == dict(small_stage_table(3, False), stage="0.1x3", contracts="0.10")
    return dict(st) in (full, {k: v for k, v in full.items()
                               if k not in STAGE.ALLOWANCE_KEYS})


def set_stage(stage, windows=None, taker_allowance=True) -> None:
    """Select a stage (a key of STAGE.STAGES, the small stage with its
    window count, or None for today's ceilings)."""
    global STAGE_TABLE
    if stage is None:
        STAGE_TABLE = None
        return
    if str(stage) == INDEPENDENT_STAGE:
        if taker_allowance or str(windows) != "3":
            raise SystemExit("independent stage needs three maker-only windows")
        STAGE_TABLE = dict(small_stage_table(3, False), stage="0.1x3", contracts="0.10")
        return
    if str(stage) == SMALL_STAGE:
        STAGE_TABLE = small_stage_table(windows, taker_allowance)
        return
    if str(stage) not in STAGE.STAGES:
        raise SystemExit("--stage is one of %s" % "/".join(STAGE.STAGES))
    STAGE_TABLE = dict(STAGE.STAGES[str(stage)])


def _ceil(name: str, default: str) -> str:
    """A ceiling: today's constant, or the selected stage's stated value."""
    if STAGE_TABLE is None:
        return default
    return {"campaign_loss": STAGE_TABLE["campaign_loss_usd"],
            "exposure": STAGE_TABLE["exposure_usd"],
            "window_loss": STAGE_TABLE["window_loss_usd"],
            "daily_loss": STAGE_TABLE["daily_loss_usd"],
            "unmatched": STAGE_TABLE["unmatched_usd"],
            "side": STAGE_TABLE["side_usd"],
            "taker_allowance": STAGE_TABLE.get("taker_allowance_usd")}[name]
#: consecutive-loss stop (X.CONSEC_STOP_*): K and the per-window loss
STOP_K_RANGE = (2, 6)
TAKER_ALLOWED = True
WINDOW = dt.timedelta(seconds=300)


def _z(t: dt.datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_t(s: str) -> dt.datetime:
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    t = dt.datetime.fromisoformat(s)
    if t.tzinfo is None:
        raise SystemExit("time must carry a zone (use ...Z)")
    return t.astimezone(UTC)


def slug(t: dt.datetime) -> str:
    return "%s%s-%sz" % (SERIES, t.strftime("%Y-%m-%d"), t.strftime("%H%M"))


def window_list(raw, issued: dt.datetime) -> list:
    """AN EXPLICIT WINDOW LIST (`--window-starts`): the exact window starts
    the owner authorizes, which need not be consecutive. Returned as UTC
    datetimes, or a NAMED refusal. Every start is on the five-minute grid,
    the list is strictly increasing with no duplicate, every start is after
    the build clock (`issued`), and it stays inside the campaign document's
    own maxima (window count and span)."""
    if isinstance(raw, str):
        raw = [s for s in raw.split(",") if s.strip()]
    out = []
    for item in list(raw or ()):
        try:
            t = item if isinstance(item, dt.datetime) \
                else _parse_t(str(item))
            if t.tzinfo is None:
                raise ValueError("no zone")
            t = t.astimezone(UTC)
        except (SystemExit, ValueError, TypeError):
            raise SystemExit("WINDOW_LIST_UNREADABLE: %s (use "
                             "YYYY-MM-DDTHH:MM:SSZ)" % str(item)[:40])
        out.append(t)
    if not out:
        raise SystemExit("WINDOW_LIST_EMPTY")
    for t in out:
        if t.minute % 5 or t.second or t.microsecond:
            raise SystemExit("WINDOW_LIST_OFF_GRID: %s is not a 5-minute "
                             "window start" % t.isoformat())
    if len(set(out)) != len(out):
        raise SystemExit("WINDOW_LIST_DUPLICATE: a window start is listed "
                         "more than once")
    if any(b <= a for a, b in zip(out, out[1:])):
        raise SystemExit("WINDOW_LIST_NOT_INCREASING: list the window "
                         "starts oldest first")
    for t in out:
        if t <= issued:
            raise SystemExit(
                "WINDOW_LIST_START_NOT_IN_THE_FUTURE: %s is not after the "
                "build clock %s" % (_z(t), _z(issued)))
    if len(out) > PROBE.MAX_CAMPAIGN_WINDOWS:
        raise SystemExit("WINDOW_LIST_ABOVE_MAX_WINDOWS: %d listed, at most "
                         "%d" % (len(out), PROBE.MAX_CAMPAIGN_WINDOWS))
    if (out[-1] + WINDOW - out[0]).total_seconds() \
            > PROBE.MAX_CAMPAIGN_SPAN_S:
        raise SystemExit("WINDOW_LIST_SPAN_ABOVE_MAX: first start to last "
                         "end is longer than %d s"
                         % PROBE.MAX_CAMPAIGN_SPAN_S)
    return out


#: ACCUMULATION CAMPAIGN (owner #251 7541577569): 24 windows alternating
#: baseline / accumulation, maker-only (envelope taker_allowed false), the
#: same loss and exposure limits as above.
ACCUM_WINDOWS = 24

#: ALL-WINDOWS ACCUMULATION (owner #251: 24 CONSECUTIVE windows with
#: dynamic accumulation ON): document `accumulation: ALL_WINDOWS`, env
#: L5_BTC5M_ACCUMULATION=ALL, maker-only. Same limits as above.
ACCUM_MODE_ENV = {PROBE.ACCUMULATION_SCHEDULE: "ALTERNATE",
                  PROBE.ACCUMULATION_SCHEDULE_ALL: PROBE.ACCUMULATION_MODE_ALL}
#: L5_BTC5M_DYNAMIC_ACCUM_VALUATION values the package may print
DYNAMIC_VALUATIONS = ("CONSERVATIVE", "MODEL", "MID")


#: SELECTIVE TAKER COMPLETION (owner #251 15:53Z): capability only. The
#: envelope grants taker_allowed so the EXISTING completion-only grant can
#: apply; nothing but a STRADDLE_COMPLETION BUY may cross, under the
#: dynamic sizing layer's economics and the executor's own fault check.
TAKER_COMPLETION_VARS = {
    "L5_BTC5M_TAKER_COMPLETION": "YES",
    "L5_BTC5M_TAKER_COMPLETION_MAX_USD": "0.05",
    "L5_BTC5M_TAKER_MIN_MARGIN": "0.02",
    "L5_BTC5M_TAKER_SLIPPAGE_TICKS": "1",
}


def loss_limits(loss_usd, window_loss_usd=None):
    """(campaign loss cap, per-window loss cap) from the owner's FRESH
    remaining room. Required; positive; never above the approved ceiling;
    the per-window cap never exceeds the campaign cap."""
    if loss_usd is None or str(loss_usd).strip() == "":
        raise SystemExit("--campaign-loss-usd is required (fresh remaining "
                         "room); there is no default")
    try:
        v = D(str(loss_usd).strip())
    except Exception:                                      # noqa: BLE001
        raise SystemExit("--campaign-loss-usd unreadable")
    if v <= 0:
        raise SystemExit("--campaign-loss-usd must be positive")
    if v > D(_ceil("campaign_loss", CAMPAIGN_LOSS_CEILING_USD)):
        raise SystemExit("--campaign-loss-usd above the approved ceiling "
                         "%s; a higher limit needs owner approval"
                         % _ceil("campaign_loss", CAMPAIGN_LOSS_CEILING_USD))
    w = min(v, D(DEFAULT_WINDOW_LOSS_USD))
    if window_loss_usd is not None and str(window_loss_usd).strip():
        #: an explicit per-window cap: never above min(campaign, the hard
        #: window ceiling); it is the owner's figure, never a default
        w = min(v, D(_ceil("window_loss", MAX_WINDOW_LOSS_CEILING_USD)))
        try:
            wv = D(str(window_loss_usd).strip())
        except Exception:                                  # noqa: BLE001
            raise SystemExit("--window-loss-usd unreadable")
        if wv <= 0 or wv > w or wv != wv.quantize(D("0.0001")):
            raise SystemExit("--window-loss-usd must be positive, at most "
                             "%s and at most 4 decimals" % w)
        w = wv
    if v != v.quantize(D("0.0001")):
        raise SystemExit("--campaign-loss-usd: at most 4 decimals")
    return str(v), str(w)


def _usd(name, raw, ceiling, default=None):
    """A positive dollar flag, at most 4 decimals, never above `ceiling`."""
    if raw is None or str(raw).strip() == "":
        if default is None:
            raise SystemExit("%s is required" % name)
        raw = default
    try:
        v = D(str(raw).strip())
    except Exception:                                      # noqa: BLE001
        raise SystemExit("%s unreadable" % name)
    if not v.is_finite() or v <= 0 or v != v.quantize(D("0.0001")):
        raise SystemExit("%s must be positive with at most 4 decimals"
                         % name)
    if v > D(ceiling):
        raise SystemExit("%s above the code ceiling %s" % (name, ceiling))
    return v


def exposure_limit(exposure_usd=None) -> str:
    """Envelope aggregate/per-market and approval exposure. Legacy default
    0.60; never above CAMPAIGN_EXPOSURE_CEILING_USD."""
    return str(_usd("--exposure-usd", exposure_usd,
                    _ceil("exposure", CAMPAIGN_EXPOSURE_CEILING_USD),
                    CAMPAIGN_EXPOSURE_USD))


def daily_limit(daily_usd, loss: str, exposure: str) -> str:
    """The daily ceiling (envelope and approval max_daily_loss_usd).

    Not given: the campaign loss (legacy). Given: at most the code ceiling
    and AT LEAST campaign loss + exposure -- the envelope's
    WORST_CASE_DAILY_LOSS is realized-today loss + at-risk exposure + the
    order, so on a fresh day (realized 0) the campaign can lose its whole
    allowance while still holding its whole exposure."""
    if daily_usd is None or str(daily_usd).strip() == "":
        return loss
    v = _usd("--daily-loss-usd", daily_usd,
             _ceil("daily_loss", DAILY_LOSS_CEILING_USD))
    need = D(loss) + D(exposure) - D("0")
    if v < need:
        raise SystemExit("--daily-loss-usd %s below campaign loss %s + "
                         "exposure %s = %s (envelope worst case)"
                         % (v, loss, exposure, need))
    return str(v)


def _pos_int(name, raw, lo=1, hi=None):
    try:
        v = int(str(raw).strip())
    except (TypeError, ValueError):
        raise SystemExit("%s must be an integer" % name)
    if v < lo or (hi is not None and v > hi):
        raise SystemExit("%s out of range [%s, %s]" % (name, lo, hi))
    return v


def stop_fields(stop_k=None, stop_usd=None, wloss=None) -> dict:
    """Consecutive-loss stop fields for the halt document, or {}."""
    if stop_k is None and stop_usd is None:
        return {}
    if stop_k is None or stop_usd is None:
        raise SystemExit("--stop-consecutive-losses and "
                         "--stop-loss-per-window-usd go together")
    k = _pos_int("--stop-consecutive-losses", stop_k, *STOP_K_RANGE)
    u = _usd("--stop-loss-per-window-usd", stop_usd,
             wloss if wloss is not None
             else _ceil("window_loss", MAX_WINDOW_LOSS_CEILING_USD))
    return {X.CONSEC_STOP_K_FIELD: k, X.CONSEC_STOP_USD_FIELD: str(u)}


def _taker_allowed(accumulation: bool, selective_taker: bool,
                   maker_only: bool = False, taker_open: bool = False) -> bool:
    """Envelope taker grant. MAKER-ONLY (accumulation, or --maker-only for
    the baseline campaign) never grants it; --selective-taker is its own,
    separately approved config and cannot be combined with --maker-only.
    --taker-open-pair-cap (the taker opening pair, its own owner approval)
    grants it explicitly, and only it can grant it to an accumulation
    campaign."""
    if maker_only and (selective_taker or taker_open):
        raise SystemExit("--maker-only and --selective-taker / "
                         "--taker-open-pair-cap are exclusive")
    return bool(selective_taker or taker_open
                or (TAKER_ALLOWED and not accumulation and not maker_only))


def taker_open_vars(pair_cap=None, max_loss_usd=None, h2=False) -> dict:
    """{} unless --taker-open-pair-cap. Emits L5_BTC5M_TAKER_OPEN=YES and its
    params (both values required, validated by the lane's own parser); H2
    adds h2_completion and the EXISTING completion-only taker variables.
    Dollar limits of the package are unchanged."""
    if pair_cap is None and max_loss_usd is None:
        if h2:
            raise SystemExit("--taker-open-h2 needs --taker-open-pair-cap")
        return {}
    if pair_cap is None or max_loss_usd is None:
        raise SystemExit("--taker-open-pair-cap and "
                         "--taker-open-max-loss-usd go together")
    from src import l5_btc5m_taker_open as TO
    params = {"pair_cap": str(D(str(pair_cap))),
              "max_open_loss_usd": str(D(str(max_loss_usd)))}
    if h2:
        params["h2_completion"] = True
    raw = json.dumps(params, sort_keys=True)
    if TO.config({TO.ENV: "YES", TO.PARAMS_ENV: raw}) in (None, TO.INVALID):
        raise SystemExit("taker opening params out of range: pair_cap "
                         "0.90..1.06, max_open_loss_usd (0, 0.10]")
    out = {TO.ENV: "YES", TO.PARAMS_ENV: raw}
    if h2:
        out.update(TAKER_COMPLETION_VARS)
        #: the behaviour probe admits the completion cross only with the
        #: completion pair-cost limits in force and inside spring
        #: discipline (<= 0.96); without them it refuses the whole lane
        out.update(TAKER_OPEN_H2_PAIR_COST_VARS)
    return out


def ww_open_taker_vars(pair_cap=None, max_loss_usd=None, wait_s=None,
                       move_ticks=None) -> dict:
    """{} unless --ww-open-taker-pair-cap. The SEED controller's opening
    taker recovery (its own owner approval): L5_BTC5M_WW_OPEN_TAKER_RECOVERY=
    ON + pair cap and loss allowance (both required, validated by the lane's
    own parser), optional wait / move trigger. Dollar limits unchanged."""
    if pair_cap is None and max_loss_usd is None:
        if wait_s is not None or move_ticks is not None:
            raise SystemExit("--ww-open-taker-wait-s / -move-ticks need "
                             "--ww-open-taker-pair-cap")
        return {}
    if pair_cap is None or max_loss_usd is None:
        raise SystemExit("--ww-open-taker-pair-cap and "
                         "--ww-open-taker-max-loss-usd go together")
    out = {X.WW_OPEN_TAKER_ENV: "ON",
           X.WW_OPEN_TAKER_CAP_ENV: str(D(str(pair_cap))),
           X.WW_OPEN_TAKER_LOSS_ENV: str(D(str(max_loss_usd)))}
    if wait_s is not None:
        out[X.WW_OPEN_TAKER_WAIT_ENV] = str(int(wait_s))
    if move_ticks is not None:
        out[X.WW_OPEN_TAKER_MOVE_ENV] = str(int(move_ticks))
    if STAGE_TABLE is not None and D(str(max_loss_usd)) != D(
            STAGE_TABLE["taker_allowance_usd"]):
        #: NEVER SCALED SILENTLY: under a stage the allowance is the one the
        #: stage table states, in dollars, and nothing else
        raise SystemExit("--ww-open-taker-max-loss-usd must equal the "
                         "stage's taker_allowance_usd %s"
                         % STAGE_TABLE["taker_allowance_usd"])
    with _stage_env():
        if X.ww_open_taker_cfg(_with_stage(out)) in (None, "INVALID"):
            raise SystemExit("seed opening taker recovery params out of "
                             "range: pair_cap 0.80..1.20, max_loss_usd (0, "
                             "%s]" % _ceil("taker_allowance",
                                           str(X.WW_OPEN_TAKER_LOSS_MAX)))
    return out


def _with_stage(env: dict) -> dict:
    """`env` plus the stage variable and a campaign document stating it,
    so the lane's own parsers judge the package under the stage."""
    if STAGE_TABLE is None:
        return env
    out = dict(env)
    out[STAGE.ENV] = json.dumps(STAGE_TABLE, sort_keys=True)
    out.setdefault(STAGE.CAMPAIGN_DOC_ENV, json.dumps(
        {STAGE.DOC_FIELD: STAGE_TABLE}))
    return out


class _stage_env:
    """While validating, the parsers that read the process environment
    (envelope, approval, loss halt, reservation) see the stage variable and
    the probe document the package carries; restored on exit. Offline: no
    other variable is read or written."""

    def __init__(self, pkg=None):
        self.pkg = pkg
        self.saved = {}

    def __enter__(self):
        if STAGE_TABLE is None:
            return self
        vals = {STAGE.ENV: json.dumps(STAGE_TABLE, sort_keys=True)}
        if self.pkg is not None:
            vals[STAGE.CAMPAIGN_DOC_ENV] = \
                self.pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"]
        for k, v in vals.items():
            self.saved[k] = os.environ.get(k)
            os.environ[k] = v
        return self

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return False


def maker_hybrid_vars(on=False, ladder_mode=None, fallback=False,
                      completion=False, last_resort=False,
                      ld_max_adds=None) -> dict:
    """{} unless --maker-hybrid. M (maker-first hybrid): L5_BTC5M_MAKER_HYBRID=
    YES + its params (defaults unless --mh-ladder-mode; D adds completion);
    --mh-fallback adds its own owner switch L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK
    =YES; D (--mh-completion) adds the EXISTING completion-only taker
    variables and the completion pair-cost limits. Dollar limits unchanged."""
    if not on:
        if (ladder_mode or fallback or completion or last_resort
                or ld_max_adds is not None):
            raise SystemExit("--mh-* switches need --maker-hybrid")
        return {}
    from src import l5_btc5m_maker_hybrid as MH
    params = {}
    if ladder_mode:
        params["ladder_mode"] = ladder_mode
    if completion:
        params["completion"] = True
    if last_resort:
        params["taker_pair_last_resort"] = True
    if ld_max_adds is not None:
        params["ld_max_adds"] = int(ld_max_adds)
    raw = json.dumps(params, sort_keys=True)
    if MH.config({MH.ENV: "YES", MH.PARAMS_ENV: raw}) in (None, MH.INVALID):
        raise SystemExit("maker hybrid params invalid")
    out = {MH.ENV: "YES", MH.PARAMS_ENV: raw,
           "L5_BTC5M_OPEN_PAIR_OR_SKIP": "ON",
           "L5_BTC5M_OPEN_PAIR_PREVALIDATE": "ON"}
    if fallback:
        out[MH.FALLBACK_ENV] = "YES"
    if completion:
        out.update(TAKER_COMPLETION_VARS)
        out.update(TAKER_OPEN_H2_PAIR_COST_VARS)
    return out


TAKER_OPEN_H2_PAIR_COST_VARS = {
    "L5_BTC5M_COMPLETION_PAIR_COST": "0.96",
    "L5_BTC5M_STRADDLE_MAX_COMPLETED_PAIR_COST": "0.96"}


PROFIT_LOCK_RETAINS = ("0.5", "0.75", "0.9", "1.0")


def profit_lock_vars(retain):
    """{} when `retain` is None (feature OFF: neither variable emitted).
    Otherwise the two profit-lock variables for ONE tested retain fraction;
    anything else refuses the package (SystemExit)."""
    if retain is None:
        return {}
    r = str(retain).strip()
    if r not in PROFIT_LOCK_RETAINS:
        raise SystemExit("--profit-lock-retain must be one of %s"
                         % "/".join(PROFIT_LOCK_RETAINS))
    return {"L5_BTC5M_PROFIT_LOCK": "ON",
            "L5_BTC5M_PROFIT_LOCK_PARAMS": json.dumps(
                {"retain_frac": float(r)}, sort_keys=True)}


def profit_accum_vars(enabled, retain, upside_spend="1"):
    """{} unless enabled. The active component is never emitted without
    the profit-lock veto (refuses the package otherwise)."""
    if not enabled:
        return {}
    if retain is None:
        raise SystemExit("--profit-accum needs --profit-lock-retain (veto)")
    if str(upside_spend) not in ("0", "1"):
        raise SystemExit("--profit-accum-upside-spend must be 0 or 1")
    return {"L5_BTC5M_PROFIT_ACCUM": "ON",
            "L5_BTC5M_PROFIT_ACCUM_PARAMS": json.dumps(
                {"upside_spend": int(upside_spend)}, sort_keys=True)}


def profit_abc_vars(enabled, retain=None, accum=False, upside_spend="1"):
    """{} unless enabled. The live A/B/C rotation (L5_BTC5M_PROFIT_ABC=
    ROTATE; arm per window slot: A baseline, B veto retain 1.0, C veto
    retain 1.0 + accumulation upside_spend 0). The lock/accum variables are
    emitted consistently with arms B/C (the executor also forces retain 1.0
    and refuses UPSIDE_SPEND in code under ROTATE). Exclusive with the
    single-arm flags (refuses the package otherwise)."""
    if not enabled:
        return {}
    if retain is not None or accum or str(upside_spend) != "1":
        raise SystemExit("--profit-abc is exclusive with --profit-lock-retain"
                         " / --profit-accum / --profit-accum-upside-spend")
    return {"L5_BTC5M_PROFIT_ABC": "ROTATE",
            "L5_BTC5M_PROFIT_LOCK": "ON",
            "L5_BTC5M_PROFIT_LOCK_PARAMS": json.dumps(
                {"retain_frac": 1.0}, sort_keys=True),
            "L5_BTC5M_PROFIT_ACCUM": "ON",
            "L5_BTC5M_PROFIT_ACCUM_PARAMS": json.dumps(
                {"upside_spend": 0}, sort_keys=True)}


def winwin_phased_vars(enabled, *, profit_abc=False, profit_accum=False,
                       selective_taker=False, hybrid=None, mode=1,
                       two_sided_open=False):
    """{} unless enabled. The phased Win-Win mode (src/l5_btc5m_winwin_seed.py,
    phased=`mode`: 1 PHASED, 2 PAIR aggregate pair acquisition; every other
    parameter at its module default): maker-only, it
    owns every new PLACE of the market. Exclusive with the other placing
    modes and with any taker path (refuses the package otherwise)."""
    if not enabled:
        return {}
    if int(mode) not in (1, 2):
        raise SystemExit("--winwin-phased takes mode 1 or 2")
    if profit_abc or profit_accum or selective_taker or hybrid:
        raise SystemExit("--winwin-phased is maker-only and exclusive with "
                         "--profit-abc / --profit-accum / --selective-taker"
                         " / --hybrid")
    params = {"phased": int(mode)}
    if two_sided_open:
        #: DEFAULT OFF: the PAIR mode's two-sided resting open
        #: (src/l5_btc5m_winwin_seed.py `propose_set`); PAIR mode only
        if int(mode) != 2:
            raise SystemExit("--two-sided-open needs --winwin-phased 2")
        params["two_sided_open"] = True
    if STAGE_TABLE is not None:
        #: the stage's contracts must be admissible as imbalance: EXPLICIT
        #: configuration, printed, never implied by the opening quantity
        params["max_imbalance_shares"] = STAGE_TABLE["contracts"]
    return {"L5_BTC5M_WINWIN_SEED": "ON",
            "L5_BTC5M_WINWIN_SEED_PARAMS": json.dumps(params,
                                                       sort_keys=True)}


#: THE EXECUTOR'S OWN ARM (fix2, live 2026-12-12 cf7ec2d79): without it
#: `Btc5mExecutor.arming_refusal` returns NOT_ARMED on every order while
#: the transport preflight passes. Owner-set, listed in every arm set.
EXECUTOR_ARM_VARS = {"L5_BTC5M_LIVE": "ARMED_BY_OWNER"}

#: the per-side cost ceiling the PAIR mode's subset-risk check reads
#: (L5_BTC5M_STRADDLE_MAX_SIDE_USD; only tightens, capped in the executor)
SIDE_CAP_VARS = {"L5_BTC5M_STRADDLE_MAX_SIDE_USD": SIDE_CAP_USD}


def side_cap_vars() -> dict:
    return {"L5_BTC5M_STRADDLE_MAX_SIDE_USD": _ceil("side", SIDE_CAP_USD)}

#: the controller switch (every step is DISABLED without it)
CONTROLLER_VARS = {"L5_BTC5M_CONTROLLER": "ON"}

#: the shared live locks, released for the campaign by the arm set and
#: restored by the close-out set
LOCK_RELEASE_VARS = {"L5_SHADOW_ONLY": "0", "L5_SUBMIT_PAUSE": ""}

#: the owner's PMUS arm token, as a Railway REFERENCE to the session id
#: (the value is never printed by this script)
PMUS_ARM_REFERENCE = {"PMUS_Q1_ARM": "${{PMUS_Q1_SESSION_ID}}",
                      "PMUS_Q1_LIVE": "YES"}

#: CLOSE-OUT (DISARM): clears the executor arm and the PMUS arm token
#: (reference removed), restores the shadow lock and the deploy pause, so
#: no later boot can rearm from left-over variables.
CLOSEOUT_VARS = {"L5_BTC5M_LIVE": "", "PMUS_Q1_ARM": "",
                 "L5_SHADOW_ONLY": "1", "L5_SUBMIT_PAUSE": "1"}


#: ---------------------------------------------------------------------
#: INVENTORY FIRST (`--inventory-first`, default absent: nothing below is
#: reached and every other package is built exactly as before).
#: The narrowest package for the maker-only inventory-first mode: the
#: small stage (0.50 x 1..3, explicit window list) with the SAME limits,
#: the selector ON, no two-sided opening, no taker of any kind (envelope
#: taker_allowed false, no allowance in the stage table, no taker
#: variable), accumulation ON, retention stated at 0.5.
INVENTORY_FIRST_OPTION = "--inventory-first"
INVENTORY_FIRST_REFUSAL = "INVENTORY_FIRST_PACKAGE_REFUSED"
INVENTORY_FIRST_RETAIN = 0.5
PRESEND_REREAD_ENV = "L5_BTC5M_PRESEND_BOOK_REFRESH"
#: the per-window ceiling on risk-adding orders the mode's package always
#: carries (the executor never refuses a risk-reducing order with it)
INVENTORY_FIRST_ORDERS_PER_WINDOW = X.INVENTORY_FIRST_MAX_WINDOW_ORDERS
#: keys the mode's package may never carry (absent, not merely "OFF")
INVENTORY_FIRST_ABSENT = (CAMPAIGN_OVERLAP_ENV, X.SIMPLE_RULES_ENV,
                          "L5_BTC5M_WW_PREPAIR_ACCUM", X.WW_OPEN_TAKER_ENV)
POSITION_CYCLE_RECOVERY = (
    ("ww_open_taker_pair_cap", "1.15"),
    ("ww_open_taker_max_loss_usd", "0.04"),
    ("ww_open_taker_wait_s", "0"),
    ("ww_open_taker_move_ticks", "8"),
)


def inventory_first_option_conflicts(a, *, position_cycle=False) -> list:
    """A position cycle can separately request the bounded opening recovery."""
    g = lambda k: getattr(a, k, None)                        # noqa: E731
    recovery = position_cycle and any(g(key) is not None for key, _ in POSITION_CYCLE_RECOVERY)
    stage = INDEPENDENT_STAGE if g("independent_v1") else SMALL_STAGE
    need = [("NEEDS:--stage %s" % stage, g("stage") == stage),
            ("NEEDS:--window-starts", g("window_starts") is not None),
            ("NEEDS:--maker-only", bool(g("maker_only")) or recovery),
            ("NEEDS:--accumulation-all", bool(g("accumulation_all")))]
    if position_cycle:
        need.extend([("NEEDS:--two-sided-open", g("two_sided_open")),
                     ("NEEDS:--winwin-phased 2", g("winwin_phased") == "2"),
                     ("NEEDS:--orders-per-window 4", g("orders_per_window") == "4"),
                     ("NEEDS:--windows 3", g("windows") == 3),
                     ("NEEDS:--live-max-windows 3", g("live_max_windows") == "3"),
                     ("NEEDS:--hard-expiry", bool(g("hard_expiry"))),
                     ("NEEDS:--release-sha", bool(g("release_sha")))])
        given = [("--inventory-first", g("inventory_first")),
                 ("--no-completion", g("no_completion"))]
    else:
        given = [("--two-sided-open", g("two_sided_open")),
                 ("--winwin-phased", g("winwin_phased") is not None)]
    if recovery:
        given.append(("--maker-only", g("maker_only")))
    for key, value in POSITION_CYCLE_RECOVERY:
        flag = "--" + key.replace("_", "-")
        if recovery and not g("maker_only"):
            if key == "ww_open_taker_wait_s":
                # immediate IOC only: no other wait is packaged
                need.append(("NEEDS:%s 0" % flag, g(key) == "0"))
            else:
                need.append(("NEEDS:%s %s" % (flag, value),
                             g(key) in (value, value.removeprefix("0"))))
        else:
            given.append((flag, g(key) is not None))
    if position_cycle and g("cycle_winwin_reentry") is not None:
        # The re-entry rule exists only on the immediate-IOC profile, whose
        # grant documents pin it. Never implied by another flag, never alone.
        named = {n for n, _ in need}
        for key, value in POSITION_CYCLE_RECOVERY:
            name = "NEEDS:--%s %s" % (key.replace("_", "-"),
                                      "0" if key == "ww_open_taker_wait_s" else value)
            if name not in named:
                need.append((name, g(key) in (value, value.removeprefix("0"))
                             and not g("maker_only")))
    given += [("--ww-completion-payoff", g("ww_completion_payoff")),
             ("--selective-taker", g("selective_taker")),
             ("--taker-open-pair-cap", g("taker_open_pair_cap") is not None),
             ("--taker-open-max-loss-usd",
              g("taker_open_max_loss_usd") is not None),
             ("--taker-open-h2", g("taker_open_h2")),
             ("--maker-hybrid", g("maker_hybrid")),
             ("--mh-ladder-mode", g("mh_ladder_mode")),
             ("--mh-fallback", g("mh_fallback")),
             ("--mh-completion", g("mh_completion")),
             ("--mh-taker-pair-last-resort", g("mh_taker_pair_last_resort")),
             ("--mh-ld-max-adds", g("mh_ld_max_adds") is not None),
             ("--hybrid", g("hybrid")),
             ("--profit-accum", g("profit_accum")),
             ("--profit-abc", g("profit_abc")),
             ("--profit-lock-retain", g("profit_lock_retain") is not None),
             ("--adaptive-completion", g("adaptive_completion")),
             ("--ac-budget-usd", g("ac_budget_usd") is not None),
             ("--dynamic-accum", g("dynamic_accum")),
             ("--dynamic-valuation", g("dynamic_valuation")),
             ("--accum-selection", g("accum_selection")),
             ("--accumulation", g("accumulation")
              and not g("accumulation_all")),
             ("--window-loss-usd-s1", g("window_loss_usd_s1") is not None),
             ("--short-maker-review", g("short_maker_review"))]
    return [n for n, ok in need if not ok] + [n for n, on in given if on]


#: INDEPENDENT V1 RESEARCH FLAGS (owner direction 2026-12-27: compare order
#: caps and retention activations OFFLINE). Absent, the package is exactly
#: the default one: 4 risk-adding sends, retention from any positive floor.
#: Each flag takes one value of a closed set and is refused by name
#: otherwise. A flag changes the send count or the point the retention rule
#: starts from, the pin stated in both grant documents, and nothing else:
#: no dollar limit, no clip, no cutoff.
INDEPENDENT_RESEARCH_REFUSAL = "INDEPENDENT_RESEARCH_REFUSED"
RESEARCH_CAP_OPTION = "--research-orders-per-window"
RESEARCH_RETAIN_OPTION = "--research-retention-from"
#: the transport's request budget for one window's sending time: the
#: limiter's burst plus its rate over the seconds a window may send in
TRANSPORT_RPS, TRANSPORT_BURST = D("1.5"), D("4")


def independent_research(cap_raw, retain_raw, *, independent, orders_per_window=None):
    """(cap, retain_from) of the configuration the flags select: (4, "0")
    when both are absent. Raises SystemExit naming the flag for a value
    outside its closed set, for a flag without --independent-v1, and for
    --orders-per-window stated beside a research cap."""
    caps = [c for c in X.INDEPENDENT_WINDOW_CAPS if c != X.INDEPENDENT_WINDOW_CAPS[0]]
    acts = list(X.INDEPENDENT_RETAIN_FROM[1:])
    cap, act = X.INDEPENDENT_WINDOW_CAPS[0], X.INDEPENDENT_RETAIN_FROM[0]
    if cap_raw is None and retain_raw is None:
        return cap, act
    if not independent:
        raise SystemExit("%s:NEEDS:--independent-v1" % INDEPENDENT_RESEARCH_REFUSAL)
    if cap_raw is not None:
        if type(cap_raw) is not str or cap_raw not in [str(c) for c in caps]:
            raise SystemExit("%s:%s must be one of %s (absent: %d)" % (
                INDEPENDENT_RESEARCH_REFUSAL, RESEARCH_CAP_OPTION,
                ", ".join(str(c) for c in caps), cap))
        if orders_per_window is not None:
            raise SystemExit("%s:%s excludes --orders-per-window" % (
                INDEPENDENT_RESEARCH_REFUSAL, RESEARCH_CAP_OPTION))
        cap = int(cap_raw)
    if retain_raw is not None:
        if type(retain_raw) is not str or retain_raw not in acts:
            raise SystemExit("%s:%s must be one of %s (absent: the rule applies from any "
                             "positive locked floor)" % (
                                 INDEPENDENT_RESEARCH_REFUSAL, RESEARCH_RETAIN_OPTION,
                                 ", ".join(acts)))
        act = retain_raw
    return cap, act


def independent_request_budget(cap: int) -> dict:
    """The derived per-window counts of a cap beside the transport's request
    budget for one window (arithmetic of the pinned bounds and the limiter's
    constants; no measurement of the venue).

    Sends, order records and previews are enforced bounds. CANCEL REQUESTS
    ARE NOT: `clean_window_cancels` and `clean_window_write_calls` describe
    a window in which every cancel succeeds at once. A cancel the venue does
    not acknowledge is requested again on every later step, so the figure
    below is a clean-window comparison, not a limit, and `ok` says only that
    the clean-window arithmetic fits."""
    d = X.independent_derived(cap)
    send_s = X.INDEPENDENT_BOUNDS["stop_s"]
    budget = int(TRANSPORT_BURST + TRANSPORT_RPS * send_s)
    return {**d, "transport_rps": str(TRANSPORT_RPS), "transport_burst": str(TRANSPORT_BURST),
            "send_seconds": send_s, "transport_calls_per_window": budget,
            "clean_window_left_for_reads": budget - d["clean_window_write_calls"],
            "cancel_requests": "NOT BOUNDED BY A COUNTER (a failing cancel is requested again, "
                               "paced 5 s then 10 s then every 20 s, once at once after a "
                               "transport error and once at each deadline, until an exact-id "
                               "read shows the order ended; an exact-id cancel is never withheld)",
            "ok": d["clean_window_write_calls"] < budget}


def independent_pin(pkg: dict) -> dict:
    """The pin a package states (both grant documents carry the same one);
    the default pin when a document is silent."""
    try:
        got = json.loads(pkg["L5_CAMPAIGN_APPROVAL_BTC5M"]).get(X.INDEPENDENT_FIELD)
    except (KeyError, TypeError, ValueError):
        got = None
    return got if isinstance(got, dict) else dict(X.INDEPENDENT_BOUNDS)


def inventory_first_vars(independent=False, retain_from=None) -> dict:
    """The mode's own variables (the stage must be selected first)."""
    if STAGE_TABLE is None or not small_stage_selected() \
            or any(k in STAGE_TABLE for k in STAGE.ALLOWANCE_KEYS):
        raise SystemExit(INVENTORY_FIRST_REFUSAL
                         + ":NEEDS:--stage %s without a taker allowance"
                         % SMALL_STAGE)
    params = {"phased": 2, "retain_frac": INVENTORY_FIRST_RETAIN,
              "max_imbalance_shares": STAGE_TABLE["contracts"]}
    if independent:
        params.update(independent_v1=True, max_imbalance_shares=.20, seed_until_s=260, late_from_s=260,
                      last_add_s=260, complete_until_s=270, swing=.05,
                      seed_downside_usd=.10, seed_qty=.10, add_qty=.10)
        if retain_from not in (None, X.INDEPENDENT_RETAIN_FROM[0]):
            # research variant only: the default seed has no such key
            params["retain_from_usd"] = float(retain_from)
    return {X.INVENTORY_FIRST_ENV: "ON",
            "L5_BTC5M_WINWIN_SEED": "ON",
            "L5_BTC5M_WINWIN_SEED_PARAMS": json.dumps(params, sort_keys=True),
            PRESEND_REREAD_ENV: "ON"}


INVENTORY_FIRST_TOTAL_ENV = "L5_LIVE_AUTH_MAX_SUBMISSIONS"
INVENTORY_FIRST_WINDOWS_ENV = "L5_LIVE_AUTH_MAX_WINDOWS"
def inventory_first_order_cap(raw) -> str:
    """`--orders-per-window` for the mode: absent -> the mode's 4; given ->
    a whole number 1..4, anything else refused by name."""
    if raw is None:
        return str(INVENTORY_FIRST_ORDERS_PER_WINDOW)
    _raw = str(raw).strip()
    v = int(_raw) if _raw.isascii() and _raw.isdecimal() else 0
    if not 1 <= v <= INVENTORY_FIRST_ORDERS_PER_WINDOW:
        raise SystemExit("%s:--orders-per-window must be 1..%d for this mode"
                         % (INVENTORY_FIRST_REFUSAL,
                            INVENTORY_FIRST_ORDERS_PER_WINDOW))
    return str(v)


def inventory_first_failures(arm: dict) -> list:
    """Why a complete arm set is NOT the inventory-first package. Empty for
    a set that does not carry the selector."""
    if not str(arm.get(X.INVENTORY_FIRST_ENV) or ""):
        return []
    bad = []
    fault = X.inventory_first_fault(arm, arming=True)
    if fault:
        bad.append(("inventory_first", X.INVENTORY_FIRST_ENV, fault))
    for k in INVENTORY_FIRST_ABSENT:
        if k in arm:
            bad.append(("inventory_first", k, "PRESENT_IN_PACKAGE"))
    for k in sorted(arm):
        if "TAKER" in k and str(arm[k] or "").strip() not in ("", "NO", "OFF"):
            bad.append(("inventory_first", k, "TAKER_VARIABLE_SET"))
    _cap = (X.independent_window_cap(arm) if X.independent_v1_on(arm)
            else X.inventory_first_window_cap(arm))
    if _cap is None:
        bad.append(("inventory_first", X.WINDOW_ORDER_CAP_ENV,
                    "NOT_1_TO_%d" % INVENTORY_FIRST_ORDERS_PER_WINDOW))
    # COUNT BUDGETS. The completing order's class budget can only strand
    # inventory: accepted absent, or at least the most complements the
    # campaign can send (X.inventory_first_complement_bound); otherwise
    # refused by name. The flat total is NOT refused:
    # the 5-minute authorization claim requires it to be configured
    # (src/l5_live_authorization: BTC5M_SUBMISSION_BUDGET_NOT_SET), it never
    # refuses a complement (`total_backstop_binds`), and what it can run
    # out for is a later OPENING, which adds no risk.
    _bf = X.inventory_first_budget_fault(arm)
    if _bf is not None:
        _k = next(k for k in X.INVENTORY_FIRST_NO_BUDGET if _bf.startswith(k))
        bad.append(("inventory_first", _k, _bf[len(_k) + 1:]))
    try:
        env_doc = json.loads(arm.get("L5_PERSISTENT_ENVELOPE") or "")
        table = json.loads(arm.get(STAGE.ENV) or "")
        cfg = json.loads(arm.get("L5_BTC5M_WINWIN_SEED_PARAMS") or "")
    except ValueError:
        return bad + [("inventory_first", "documents", "UNREADABLE")]
    if env_doc.get("taker_allowed") is not False:
        bad.append(("inventory_first", "L5_PERSISTENT_ENVELOPE",
                    "TAKER_ALLOWED_NOT_FALSE"))
    if any(k in table for k in STAGE.ALLOWANCE_KEYS):
        bad.append(("inventory_first", STAGE.ENV, "TAKER_ALLOWANCE_IN_STAGE"))
    if cfg.get("two_sided_open"):
        bad.append(("inventory_first", "L5_BTC5M_WINWIN_SEED_PARAMS",
                    "TWO_SIDED_OPEN"))
    if not D(str(cfg.get("retain_frac", "0"))) >= D("0.5"):
        bad.append(("inventory_first", "L5_BTC5M_WINWIN_SEED_PARAMS",
                    "RETENTION_BELOW_HALF"))
    if cfg.get("independent_v1") is not None:
        # the package states the mode with its stage and both pins, or nothing
        from src import l5_btc5m_winwin_seed as _WW
        _cfg = _WW.config(arm)
        _ig = ("SEED_PARAMS_INVALID" if not isinstance(_cfg, dict)
               else X.independent_grant_fault(arm, _cfg, require=True))
        if _ig is not None:
            bad.append(("inventory_first", X.INDEPENDENT_FIELD, _ig))
    if arm.get("L5_BTC5M_ACCUMULATION") != "ALL":
        bad.append(("inventory_first", "L5_BTC5M_ACCUMULATION", "NOT_ON"))
    return bad


def arm_set(pkg: dict, also: dict, *, research_offline_listed: bool = False) -> dict:
    """ONE complete arm variable set: the package, its mode variables, the
    executor arm, the lock release and the PMUS arm reference.

    `research_offline_listed` (the one call in `main`, which then records
    the same refusal as a validation failure): a research variant's set is
    still PRINTED, for the offline comparison, although the service refuses
    it -- the package is reported not ok and the tool exits non-zero."""
    # INVENTORY FIRST PROMOTION: a set that carries the selector is
    # refused by the name of its conflict (checked on the merged set,
    # before the research-only list, so the reason names THIS mode).
    _merged = dict(pkg)
    _merged.update(also)
    if any(source.get(X.POSITION_CYCLE_ENV) == "ON" and
           source.get(X.WW_OPEN_TAKER_WAIT_ENV) == "0" for source in (pkg, also, _merged)):
        # Neither source can mask a multi-asset or foreign target.
        for source in (pkg, also):
            _require_btc5m_scope(source)
        for key in (*STAGE.AUTHORIZING_DOCS, CA.APPROVAL_ENV, PROBE.ACCUMULATION_DOC_SHA256_ENV):
            if key in pkg and key in also and pkg[key] != also[key]:
                raise ValueError("FIRST_CHECK_GRANT_CONFLICT:" + key)
    if str(_merged.get(X.INVENTORY_FIRST_ENV) or ""):
        fault = X.inventory_first_fault(_merged, arming=True)
        if fault and not (research_offline_listed and fault.endswith(
                ":" + X.INDEPENDENT_RESEARCH_OFFLINE_ONLY)):
            raise ValueError(fault)
    # Neither input may introduce or mask an experimental setting.
    for source in (pkg, also):
        blocked = X.blocked_open_experiments(source)
        if blocked:
            raise ValueError(X.EXPERIMENT_REFUSAL + ":" + ",".join(blocked))
    out = dict(pkg)
    out.update({k: v for k, v in also.items() if k not in ("note",
                                                           "PMUS_Q1_ARM")})
    out.update(EXECUTOR_ARM_VARS)
    out.update(side_cap_vars())
    out.update(CONTROLLER_VARS)
    out.update(LOCK_RELEASE_VARS)
    out.update(PMUS_ARM_REFERENCE)
    # The executor sees the merged set. Check the exact same controls here,
    # including the envelope, stage, submission limits and placement owner.
    if X.POSITION_CYCLE_ENV in out or X.first_check_pinned(out):
        if (X.POSITION_CYCLE_ENV in pkg and X.POSITION_CYCLE_ENV in also
                and pkg[X.POSITION_CYCLE_ENV] != also[X.POSITION_CYCLE_ENV]):
            raise ValueError("POSITION_CYCLE_SELECTOR_CONFLICT")
        if (out.get(X.POSITION_CYCLE_ENV) == "ON" and X.WINDOW_ORDER_CAP_ENV in pkg
                and pkg[X.WINDOW_ORDER_CAP_ENV] != out[X.WINDOW_ORDER_CAP_ENV]):
            raise ValueError("POSITION_CYCLE_ORDER_CAP_CONFLICT")
        fault = X.position_cycle_fault(out, arming=True)
        if fault:
            raise ValueError(fault)
        if out[X.POSITION_CYCLE_ENV] == "ON":
            expected = small_stage_table(3, taker_allowance=out.get(X.WW_OPEN_TAKER_ENV) == "ON")
            if (STAGE.parse(out.get(STAGE.ENV)) != STAGE.parse(expected)
                    or stage_failures(out, complete=True)):
                raise ValueError("POSITION_CYCLE_STAGE_INVALID")
    return out


def closeout_set() -> dict:
    return dict(CLOSEOUT_VARS)


def _require_btc5m_scope(env):
    # The supervisor defaults to BTC5M alone. It sets the strategy on
    # the child and removes L5_5M_FLEET. Never touch another child's grant.
    if (env.get("L5_5M_FLEET", "") not in ("", "BTC5M")
            or env.get("L5_5M_STRATEGY", "") not in ("", "BTC5M")
            or any(k.startswith("L5_CAMPAIGN_APPROVAL_") and k != "L5_CAMPAIGN_APPROVAL_BTC5M"
                   and v for k, v in env.items())):
        raise ValueError("FIRST_CHECK_SHARED_SERVICE")


OWNERSHIP_SCHEMA = "l5-btc5m-first-check-ownership/1"


def _retire_keys(arm=None):
    """The settings a first-check package owns and its retirement blanks. A
    package that set the re-entry rule's setting owns that one as well; for
    every other package the keys are exactly what they were."""
    return (*STAGE.AUTHORIZING_DOCS, CA.APPROVAL_ENV, PROBE.ACCUMULATION_DOC_SHA256_ENV,
            "L5_BTC5M_CAMPAIGN", "L5_BTC5M_ACCUMULATION", X.POSITION_CYCLE_ENV,
            X.RESV_GROSS_LOSS_SPLIT_ENV, X.WW_OPEN_TAKER_ENV, X.WW_OPEN_TAKER_CAP_ENV,
            X.WW_OPEN_TAKER_LOSS_ENV, X.WW_OPEN_TAKER_WAIT_ENV, X.WW_OPEN_TAKER_MOVE_ENV,
            X.TAKER_SLIPPAGE_TICKS_ENV,
            *((X.CYCLE_REENTRY_ENV,) if (arm or {}).get(X.CYCLE_REENTRY_ENV) else ()))


def _digest(value) -> str:
    import hashlib
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def ownership_record(campaign_id, arm) -> dict:
    """What THIS package set, written at build time: its campaign id and the
    digest of every setting its retirement may later blank. Keep it with the
    record of what was applied to the service: retirement needs it back."""
    body = {"schema": OWNERSHIP_SCHEMA, "campaign_id": str(campaign_id),
            "keys": {k: _digest(arm[k]) for k in _retire_keys(arm) if arm.get(k)}}
    return dict(body, sha256=_digest(json.dumps(body, sort_keys=True, separators=(",", ":"))))


def first_check_retirement(package, current, *, reconciled, provenance=None):
    """Offline retirement delta after disarm. Supply a fresh service-local readback.

    The caller must confirm reconciliation and compare the source revision
    again before applying. No service reads or writes are performed here.

    OWNERSHIP. Equal values are never enough: a setting is blanked only when
    `provenance` -- the ownership record kept when the service's current
    settings were applied -- is this package's own record (same campaign id,
    same digests) and the current value still has that digest. One setting
    that fails refuses the whole retirement; nothing is blanked in part.
    """
    if reconciled is not True or any(current.get(k) != v for k, v in CLOSEOUT_VARS.items()):
        raise ValueError("FIRST_CHECK_DISARM_AND_RECONCILE")
    _require_btc5m_scope(current)
    arm = package["arm_set"]
    if (current.get("RAILWAY_SERVICE_NAME") != "l5-btc5m-live"
            or package.get("validation") != {"ok": True, "failures": []}
            or arm.get(X.POSITION_CYCLE_ENV) != "ON" or arm.get(X.WW_OPEN_TAKER_WAIT_ENV) != "0"
            or X.position_cycle_fault(arm, arming=True)):
        raise ValueError("FIRST_CHECK_SCOPE")
    envelope = json.loads(arm["L5_PERSISTENT_ENVELOPE"])
    grant = json.loads(arm["L5_CAMPAIGN_APPROVAL_BTC5M"])
    if (envelope.get("series") != [SERIES] or grant.get("series") != SERIES
            or not envelope.get("deployment") or not grant.get("release_sha")
            or current.get("L5_DEPLOYMENT_ID") != envelope["deployment"]
            or current.get("RAILWAY_GIT_COMMIT_SHA") != grant["release_sha"]):
        raise ValueError("FIRST_CHECK_IDENTITY")
    retire = _retire_keys(arm)
    # The package's own closeout_set already blanks the re-entry setting;
    # the static disarm alone does not. Blank is accepted, any other value
    # must be this package's, owned like every other key.
    blanked = {X.CYCLE_REENTRY_ENV} if current.get(X.CYCLE_REENTRY_ENV) in (None, "") else set()
    for key in retire:
        if key in blanked:
            continue
        if not arm.get(key) or current.get(key) != arm[key]:
            raise ValueError("FIRST_CHECK_GRANT_CONFLICT:" + key)
    own = package.get("ownership")
    if (not isinstance(own, dict) or not package.get("campaign_id")
            or own != ownership_record(package["campaign_id"], arm)
            or set(own["keys"]) != set(retire)):
        raise ValueError("FIRST_CHECK_OWNERSHIP_RECORD")
    if not isinstance(provenance, dict) or not isinstance(provenance.get("keys"), dict):
        raise ValueError("FIRST_CHECK_PROVENANCE_REQUIRED")
    # Every check before any key is returned: no partial retirement.
    for key in retire:
        if (provenance.get("schema") != OWNERSHIP_SCHEMA
                or provenance.get("campaign_id") != own["campaign_id"]
                or provenance["keys"].get(key) != own["keys"][key]
                or (key not in blanked and _digest(current[key]) != own["keys"][key])):
            raise ValueError("FIRST_CHECK_NOT_OWNER:" + key)
    if provenance != own:
        raise ValueError("FIRST_CHECK_NOT_OWNER:RECORD")
    for key in (*STAGE.AUTHORIZING_DOCS, CA.APPROVAL_ENV):
        # A document that names a campaign must name this one.
        try:
            named = json.loads(current[key]).get("campaign_id")
        except (AttributeError, TypeError, ValueError):
            raise ValueError("FIRST_CHECK_FOREIGN_DOCUMENT:" + key)
        if named is not None and named != own["campaign_id"]:
            raise ValueError("FIRST_CHECK_FOREIGN_DOCUMENT:" + key)
    return {key: "" for key in retire}


INDEPENDENT_OWNERSHIP_SCHEMA = "l5-btc5m-independent-ownership/1"
#: what an INDEPENDENT ACCUMULATION V1 package sets that its retirement
#: blanks: every authorizing document, the mode's selectors and parameters,
#: its quantities, its send cap and its stage table. NOT blanked, on
#: purpose: the dollar limits (L5_BTC5M_STRADDLE_MAX_*, SIZE_ALL_LIMITS),
#: the expiry settings and the pre-send re-read -- each only restricts, and
#: a blank there would mean a module default that is no tighter.
INDEPENDENT_RETIRE_KEYS = (
    *STAGE.AUTHORIZING_DOCS, PROBE.ACCUMULATION_DOC_SHA256_ENV,
    "L5_BTC5M_CAMPAIGN", "L5_BTC5M_ACCUMULATION", X.INVENTORY_FIRST_ENV,
    "L5_BTC5M_WINWIN_SEED", "L5_BTC5M_WINWIN_SEED_PARAMS",
    "L5_BTC5M_OPEN_QTY", "L5_BTC5M_OPEN_QTY_STRICT",
    X.WINDOW_ORDER_CAP_ENV, STAGE.ENV)


def independent_ownership_record(campaign_id, arm) -> dict:
    """What THIS independent-accumulation package set, written at build
    time: its campaign id and the digest of every setting its retirement
    may later blank. Keep it with the record of what was applied to the
    service: `independent_retirement` needs it back."""
    body = {"schema": INDEPENDENT_OWNERSHIP_SCHEMA, "campaign_id": str(campaign_id),
            "keys": {k: _digest(arm[k]) for k in INDEPENDENT_RETIRE_KEYS if arm.get(k)}}
    return dict(body, sha256=_digest(json.dumps(body, sort_keys=True, separators=(",", ":"))))


def independent_retirement(package, current, *, reconciled, provenance=None):
    """Offline retirement delta of an INDEPENDENT ACCUMULATION V1 package,
    AFTER the static disarm (`closeout_set`) and reconciliation. `current`
    is a fresh readback of the service's own settings. Reads and writes no
    service; returns the settings to blank, or raises and returns nothing.

    OWNERSHIP, as for `first_check_retirement`: equal values are never
    enough. A setting is blanked only when `provenance` -- the ownership
    record kept when this package was applied -- is this package's own
    record and the current value still has that digest. One setting that
    fails refuses the whole retirement; nothing is blanked in part, so the
    service is never left with a selector on and its parameters gone."""
    if reconciled is not True or any(current.get(k) != v for k, v in CLOSEOUT_VARS.items()):
        raise ValueError("INDEPENDENT_DISARM_AND_RECONCILE")
    _require_btc5m_scope(current)
    arm = package.get("arm_set") if isinstance(package, dict) else None
    from src import l5_btc5m_winwin_seed as _WW
    _cfg = _WW.config(arm) if isinstance(arm, dict) else None
    if (not isinstance(arm, dict)
            or current.get("RAILWAY_SERVICE_NAME") != "l5-btc5m-live"
            or package.get("validation") != {"ok": True, "failures": []}
            or arm.get(X.INVENTORY_FIRST_ENV) != "ON"
            or not isinstance(_cfg, dict) or _cfg.get("independent_v1") is not True
            or X.inventory_first_fault(arm, arming=True)):
        raise ValueError("INDEPENDENT_SCOPE")
    try:
        envelope = json.loads(arm["L5_PERSISTENT_ENVELOPE"])
        grant = json.loads(arm["L5_CAMPAIGN_APPROVAL_BTC5M"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("INDEPENDENT_SCOPE")
    if (envelope.get("series") != [SERIES] or grant.get("series") != SERIES
            or not envelope.get("deployment") or not grant.get("release_sha")
            or current.get("L5_DEPLOYMENT_ID") != envelope["deployment"]
            or current.get("RAILWAY_GIT_COMMIT_SHA") != grant["release_sha"]):
        raise ValueError("INDEPENDENT_IDENTITY")
    retire = tuple(k for k in INDEPENDENT_RETIRE_KEYS if arm.get(k))
    for key in retire:
        if current.get(key) != arm[key]:
            raise ValueError("INDEPENDENT_GRANT_CONFLICT:" + key)
    own = package.get("ownership")
    if (not isinstance(own, dict) or not package.get("campaign_id")
            or own != independent_ownership_record(package["campaign_id"], arm)
            or set(own["keys"]) != set(retire)):
        raise ValueError("INDEPENDENT_OWNERSHIP_RECORD")
    if not isinstance(provenance, dict) or not isinstance(provenance.get("keys"), dict):
        raise ValueError("INDEPENDENT_PROVENANCE_REQUIRED")
    # Every check before any key is returned: no partial retirement.
    for key in retire:
        if (provenance.get("schema") != INDEPENDENT_OWNERSHIP_SCHEMA
                or provenance.get("campaign_id") != own["campaign_id"]
                or provenance["keys"].get(key) != own["keys"][key]
                or _digest(current[key]) != own["keys"][key]):
            raise ValueError("INDEPENDENT_NOT_OWNER:" + key)
    if provenance != own:
        raise ValueError("INDEPENDENT_NOT_OWNER:RECORD")
    for key in STAGE.AUTHORIZING_DOCS:
        # A document that names a campaign must name this one.
        try:
            named = json.loads(current[key]).get("campaign_id")
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError("INDEPENDENT_FOREIGN_DOCUMENT:" + key)
        if named is not None and named != own["campaign_id"]:
            raise ValueError("INDEPENDENT_FOREIGN_DOCUMENT:" + key)
    return {key: "" for key in retire}


def build(t0: dt.datetime, campaign_id: str, deployment: str,
          issued: dt.datetime, n: int = N_WINDOWS,
          completion: bool = True, accumulation: bool = False,
          selective_taker: bool = False, loss_usd=None,
          maker_only: bool = False, recorder_url: str = None,
          window_loss_usd=None, accum_selection: bool = False,
          hybrid: str = None, accumulation_all: bool = False,
          dynamic_accum: bool = False, dynamic_valuation: str = None,
          exposure_usd=None, daily_loss_usd=None, unmatched_usd=None,
          orders_per_window=None, max_submissions=None, max_replace=None,
          stop_k=None, stop_usd=None, hard_expiry=None,
          adaptive_completion=None, ac_budget_usd=None,
          release_sha=None, window_loss_usd_s1=None,
          window_loss_usd_all=None, open_qty=None,
          taker_open_pair_cap=None, taker_open_max_loss_usd=None,
          taker_open_h2: bool = False, maker_hybrid: bool = False,
          mh_ladder_mode=None, mh_fallback: bool = False,
          mh_completion: bool = False,
          mh_last_resort: bool = False, mh_ld_max_adds=None,
          ww_open_taker_pair_cap=None, ww_open_taker_max_loss_usd=None,
          ww_open_taker_wait_s=None, ww_open_taker_move_ticks=None,
          ww_completion_payoff=None, window_starts=None) -> dict:
    #: EXPLICIT WINDOW LIST (default None: N consecutive windows from T0,
    #: exactly as before). Given, every window field below is written from
    #: the list and the package ends at the end of the LAST listed window.
    listed = None
    if window_starts is not None:
        listed = window_list(window_starts, issued)
        if STAGE_TABLE is not None \
                and len(listed) > int(STAGE_TABLE["windows"]):
            raise SystemExit(
                "TOO_MANY_WINDOWS_FOR_STAGE: %d listed, stage %s allows %s"
                % (len(listed), STAGE_TABLE["stage"], STAGE_TABLE["windows"]))
        if t0 != listed[0]:
            raise SystemExit("WINDOW_LIST_FIRST_DIFFERS_FROM_T0: T0 %s, "
                             "first listed %s" % (_z(t0), _z(listed[0])))
        if n != len(listed):
            raise SystemExit("WINDOW_LIST_COUNT_DIFFERS_FROM_WINDOWS: %d "
                             "listed, windows %d" % (len(listed), n))
    if ww_completion_payoff not in (None, "ON", "ACCUMULATION"):
        raise SystemExit("--ww-completion-payoff is ON or ACCUMULATION")
    _wwt_vars = ww_open_taker_vars(ww_open_taker_pair_cap,
                                   ww_open_taker_max_loss_usd,
                                   ww_open_taker_wait_s,
                                   ww_open_taker_move_ticks)
    if _wwt_vars and (selective_taker or maker_hybrid
                      or taker_open_pair_cap is not None):
        raise SystemExit("--ww-open-taker-* is the SEED controller's "
                         "opening recovery: exclusive with --maker-hybrid, "
                         "--taker-open-* and --selective-taker")
    if adaptive_completion not in (None, "ALTERNATE", "ON"):
        raise SystemExit("--adaptive-completion is ALTERNATE or ON")
    if adaptive_completion and ac_budget_usd is None:
        raise SystemExit("--adaptive-completion needs an explicit "
                         "--ac-budget-usd (the owner's approved value)")
    loss, wloss = loss_limits(loss_usd, window_loss_usd)
    expo = exposure_limit(exposure_usd)
    daily = daily_limit(daily_loss_usd, loss, expo)
    stop = stop_fields(stop_k, stop_usd, wloss)
    _to_vars = taker_open_vars(taker_open_pair_cap, taker_open_max_loss_usd,
                               taker_open_h2)
    if _to_vars and selective_taker:
        raise SystemExit("--taker-open-* and --selective-taker are "
                         "exclusive (H2 is --taker-open-h2)")
    _mh_vars = maker_hybrid_vars(maker_hybrid, mh_ladder_mode, mh_fallback,
                                 mh_completion, mh_last_resort,
                                 mh_ld_max_adds)
    if _mh_vars and (selective_taker or (_to_vars and not mh_last_resort)):
        raise SystemExit("--maker-hybrid is exclusive with --taker-open-* "
                         "(except as --mh-taker-pair-last-resort) and "
                         "--selective-taker (D is --mh-completion)")
    if mh_last_resort and not _to_vars:
        raise SystemExit("--mh-taker-pair-last-resort needs "
                         "--taker-open-pair-cap / --taker-open-max-loss-usd")
    #: the envelope taker grant: the taker opening, or M's fallback / D
    _new_taker = (bool(_to_vars) or mh_fallback or mh_completion
                  or bool(_wwt_vars))
    unm = None
    if unmatched_usd is not None:
        unm = _usd("--unmatched-usd", unmatched_usd,
                   min(D(_ceil("unmatched", MAX_UNMATCHED_CEILING_USD)),
                       D(wloss)))
    budgets = {}
    for env, raw in (("L5_BTC5M_MAX_ORDERS_PER_WINDOW", orders_per_window),
                     ("L5_LIVE_AUTH_MAX_SUBMISSIONS", max_submissions),
                     ("L5_LIVE_AUTH_MAX_REPLACE", max_replace)):
        if raw is not None:
            budgets[env] = str(_pos_int(env, raw, 1, 4000))
    if accumulation_all and not accumulation:
        raise SystemExit("accumulation_all needs accumulation")
    if dynamic_accum and not accumulation:
        raise SystemExit("--dynamic-accum needs an accumulation campaign")
    if dynamic_valuation is not None and (
            not dynamic_accum or dynamic_valuation not in DYNAMIC_VALUATIONS):
        raise SystemExit("--dynamic-valuation needs --dynamic-accum and is "
                         "one of %s" % ", ".join(DYNAMIC_VALUATIONS))
    if accum_selection and not accumulation:
        raise SystemExit("--accum-selection needs --accumulation")
    if hybrid not in (None, "A", "C"):
        raise SystemExit("--hybrid is A or C (B is not packaged)")
    if t0.minute % 5 or t0.second or t0.microsecond:
        raise SystemExit("T0 must be a 5-minute window start")
    starts = (listed if listed is not None
              else [t0 + i * WINDOW for i in range(n)])
    end = starts[-1] + WINDOW
    #: HARD EXPIRY (incident 2026-12-11: owner end 01:00Z, package
    #: regenerated for a later T0 printed 01:25Z everywhere). The owner's
    #: authorized end, when given, must be EXACTLY the package end: a
    #: package that outlives it is refused, never silently truncated.
    if hard_expiry is not None:
        hx = hard_expiry if isinstance(hard_expiry, dt.datetime) \
            else _parse_t(str(hard_expiry))
        if hx != end:
            raise SystemExit(
                "OWNER_HARD_EXPIRY_DIFFERS_FROM_PACKAGE_END: owner %s, last "
                "window ends %s; get a new owner approval for the new start"
                % (_z(hx), _z(end)))
    tag = campaign_id.strip()
    nonce = lambda k: "%s-%s-%s" % (tag, k, secrets.token_hex(4))  # noqa: E731
    envelope = {
        "approved": True, "mode": "PERSISTENT", "deployment": deployment,
        "strategies": [STRATEGY] + (["ACCUMULATE"] if accumulation else []),
        "series": [SERIES],
        "taker_allowed": _taker_allowed(accumulation, selective_taker,
                                        maker_only, _new_taker),
        "max_aggregate_usd": expo,
        "max_per_market_usd": expo,
        "max_daily_loss_usd": daily,
        "expires_utc": _z(end), "nonce": nonce("env")}
    approval = {
        "approved": True, "nonce": nonce("appr"), "series": SERIES,
        "issued_utc": _z(issued), "expires_utc": _z(end),
        "hard_expiry_utc": _z(end),
        "starts_utc": _z(t0), "last_open_utc": _z(starts[-1]),
        "window_starts": [_z(t) for t in starts],
        "max_windows": n,
        "max_total_exposure_usd": expo,
        "max_daily_loss_usd": daily}
    if release_sha is not None:
        #: RELEASE PIN: the exact commit the owner authorises; the lane
        #: refuses to arm on any other build when L5_BTC5M_RELEASE_PIN=ON
        rs = str(release_sha).strip().lower()
        if len(rs) < 7 or any(c not in "0123456789abcdef" for c in rs):
            raise SystemExit("--release-sha must be a commit SHA (>= 7 hex)")
        approval["release_sha"] = rs
    probe = {
        "class": PROBE.CAMPAIGN_CLASS,
        "acknowledgement": PROBE.CAMPAIGN_ACKNOWLEDGEMENT,
        "entry_ev": "UNPROVEN", "markets": [slug(t) for t in starts],
        "issued_utc": _z(issued), "expires_utc": _z(end),
        "max_window_loss_usd": wloss,
        "max_campaign_loss_usd": loss, "nonce": nonce("probe")}
    if completion:
        probe["completion"] = PROBE.COMPLETION_PAYOFF_AWARE
    s1 = None
    if window_loss_usd_s1 is not None:
        #: SIZE A/B S1 windows only (owner option (b)): <= 0.80 and >= the
        #: S0 window ceiling; the lane's S1 limits are set EQUAL to it.
        s1 = str(_usd("--window-loss-usd-s1", window_loss_usd_s1,
                      PROBE.CAMPAIGN_MAX_WINDOW_LOSS_USD_S1))
        if D(s1) < D(wloss):
            raise SystemExit("--window-loss-usd-s1 below --window-loss-usd")
        probe[PROBE.S1_WINDOW_LOSS_FIELD] = s1
    wall = None
    if window_loss_usd_all is not None:
        #: SIZE-AWARE, every window (not with SIZE A/B): the SAME ceiling as
        #: the S1 field; the lane's all-window limits are set EQUAL to it.
        if s1 is not None:
            raise SystemExit("--window-loss-usd-all excludes --window-loss-usd-s1")
        wall = str(_usd("--window-loss-usd-all", window_loss_usd_all,
                        _ceil("window_loss",
                              str(PROBE.CAMPAIGN_MAX_WINDOW_LOSS_USD_S1))))
        if D(wall) < D(wloss):
            raise SystemExit("--window-loss-usd-all below --window-loss-usd")
        probe[PROBE.ALL_WINDOW_LOSS_FIELD] = wall
    if open_qty is not None:
        from src import l5_btc5m_winwin_seed as _WWS
        if s1 is not None or _WWS.open_qty(
                {_WWS.OPEN_QTY_ENV: str(open_qty)}) in (None, _WWS.INVALID):
            raise SystemExit("--open-qty unreadable (0.01..20, cent grid) "
                             "or combined with --window-loss-usd-s1")
    if accumulation:
        probe["accumulation"] = (PROBE.ACCUMULATION_SCHEDULE_ALL
                                 if accumulation_all else
                                 PROBE.ACCUMULATION_SCHEDULE)
    halt = {"campaign_id": tag, "started_utc": _z(issued),
            "issued_utc": _z(issued), "expires_utc": _z(end),
            "max_loss_usd": loss, "venue_results": {}, **stop}
    c = lambda d: json.dumps(d, separators=(",", ":"))  # noqa: E731
    if STAGE_TABLE is not None:
        probe[STAGE.DOC_FIELD] = dict(STAGE_TABLE)
    #: hashed AFTER the stage table is placed in the probe document, so the
    #: lane's accumulation arm sees the same document it is pinned to
    extra = ({"L5_BTC5M_ACCUMULATION_DOC_SHA256":
              PROBE.campaign_document_sha256(c(probe))}
             if accumulation else {})
    if STAGE_TABLE is not None:
        #: SIZE-AWARE STAGE: every owner document carries the stage table
        #: itself, the environment carries the same table, the opening is
        #: strict (exactly the stage's contracts or nothing), and every
        #: stated limit EQUALS the table (asserted by `stage_failures`).
        st = dict(STAGE_TABLE)
        for d in (envelope, approval, probe, halt):
            d[STAGE.DOC_FIELD] = st
        if open_qty is None or D(str(open_qty)) != D(st["contracts"]):
            raise SystemExit("--open-qty must equal the stage's contracts "
                             "%s (the quantity never implies a limit; the "
                             "stage names the quantity it is for)"
                             % st["contracts"])
        if s1 is not None:
            raise SystemExit("a stage excludes --window-loss-usd-s1")
        if wall is None or D(wall) != D(st["window_loss_usd"]) \
                or D(wloss) != D(st["window_loss_usd"]):
            raise SystemExit("--window-loss-usd and --window-loss-usd-all "
                             "must equal the stage's window_loss_usd %s"
                             % st["window_loss_usd"])
        if unm is None or unm != D(st["unmatched_usd"]):
            raise SystemExit("--unmatched-usd must equal the stage's "
                             "unmatched_usd %s" % st["unmatched_usd"])
        if D(loss) != D(st["campaign_loss_usd"]) \
                or D(expo) != D(st["exposure_usd"]) \
                or D(daily) != D(st["daily_loss_usd"]):
            raise SystemExit("--campaign-loss-usd / --exposure-usd / "
                             "--daily-loss-usd must equal the stage's %s / "
                             "%s / %s" % (st["campaign_loss_usd"],
                                          st["exposure_usd"],
                                          st["daily_loss_usd"]))
        if n != int(st["windows"]):
            raise SystemExit("--windows must equal the stage's %s"
                             % st["windows"])
        extra[STAGE.ENV] = json.dumps(st, sort_keys=True)
        extra["L5_BTC5M_OPEN_QTY_STRICT"] = "ON"
    if s1 is not None:
        extra["L5_BTC5M_SIZE_ALTERNATE"] = "ON"
        extra["L5_BTC5M_SIZE_AB_QTYS"] = "0.5,1.0"
        extra["L5_BTC5M_SIZE_S1_LIMITS"] = c({"unmatched_usd": s1,
                                              "window_loss_usd": s1})
    #: explicit and independent: a quantity sets no limit, a limit no quantity
    if wall is not None:
        unmatched = STAGE_TABLE["unmatched_usd"] if STAGE_TABLE is not None else wall
        extra["L5_BTC5M_SIZE_ALL_LIMITS"] = c({"unmatched_usd": unmatched,
                                               "window_loss_usd": wall})
    if open_qty is not None:
        extra["L5_BTC5M_OPEN_QTY"] = str(open_qty)
    return {
        **extra,
        "L5_PERSISTENT_ENVELOPE": c(envelope),
        "L5_CAMPAIGN_APPROVAL_BTC5M": c(approval),
        "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN": c(probe),
        "L5_BTC5M_CAMPAIGN_LOSS_HALT": c(halt),
        "L5_BTC5M_NOT_AFTER": _z(end),
        "L5_LIVE_AUTH_NOT_AFTER": _z(end),
        HX.HARD_EXPIRY_ENV: _z(end),
        # D2: printed so the env budget can never silently differ from the
        # approved count (2026-12-09: a stale 12 bound a 24-window approval)
        "L5_LIVE_AUTH_MAX_WINDOWS": str(n),
        # 2026-12-09 21:00Z block A defect: the lane ceiling (0.20) was
        # looser than the document's (0.0807) and the probe refused every
        # step. The package now sets the lane ceiling EQUAL to the document.
        "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD": wloss,
        "L5_WINDOW_BUDGET_EXACT": "ON",
        # dynamic sizing is ON in every package this script now prints
        # (owner #251 15:53Z); it fails closed if sizing is unavailable
        # ... except the accum-selection package (owner #251 2026-12-09):
        # the sizer zeroed every order at 19:00Z and re-enabling it was not
        # asked; CORRECTED/ON there needs a separate owner approval
        "L5_BTC5M_DYNAMIC_SIZING": "OFF" if (accum_selection or dynamic_accum) else "ON",
        **(TAKER_COMPLETION_VARS if selective_taker else
           {"L5_BTC5M_TAKER_COMPLETION": "NO"}),
        #: the taker opening pair (absent unless --taker-open-pair-cap)
        **_to_vars,
        #: the maker-first hybrid (absent unless --maker-hybrid)
        **_mh_vars,
        #: seed opening taker recovery (absent unless --ww-open-taker-*)
        **_wwt_vars,
        **({"L5_BTC5M_WW_COMPLETION_PAYOFF": ww_completion_payoff}
           if ww_completion_payoff else {}),
        # the mechanical recorder prerequisite (owner #251 15:31Z)
        **({"L5_BTC5M_ACCUM_SELECTION": "FLOOR_NO_UNDERDOG_HEAVY"}
           if accum_selection else {}),
        **({"L5_BTC5M_HYBRID_EXEC": hybrid,
            "L5_BTC5M_HYBRID_TAKER_POLICY": "LOCK"} if hybrid else {}),
        **({"L5_BTC5M_DYNAMIC_ACCUM": "ON"} if dynamic_accum else {}),
        # arm B (release candidate adaptive completion); default absent = A
        **({"L5_BTC5M_ADAPTIVE_COMPLETION": adaptive_completion,
            "L5_BTC5M_AC_LOSS_BUDGET_USD": str(D(str(ac_budget_usd)))}
           if adaptive_completion else {}),
        **({"L5_BTC5M_DYNAMIC_ACCUM_VALUATION": dynamic_valuation}
           if dynamic_valuation else {}),
        **({"L5_BTC5M_RECORDER_GATE": "ON",
            "L5_BTC5M_RECORDER_FRESHNESS_URL": recorder_url}
           if recorder_url else {}),
        **({"L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD": str(unm)}
           if unm is not None else {}),
        **budgets,
    }


def window_count_failures(pkg: dict, n: int,
                          live_env_max_windows=None) -> list:
    """Every window count in the package must equal the approved count n.

    `live_env_max_windows` is the value the operator reports is currently
    set for L5_LIVE_AUTH_MAX_WINDOWS (this script never reads it); when
    given it must also equal n.
    """
    bad = []
    appr = json.loads(pkg["L5_CAMPAIGN_APPROVAL_BTC5M"])
    probe = json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    counts = {"approval.max_windows": appr.get("max_windows"),
              "approval.window_starts": len(appr.get("window_starts") or []),
              "probe.markets": len(probe.get("markets") or []),
              "L5_LIVE_AUTH_MAX_WINDOWS": pkg.get("L5_LIVE_AUTH_MAX_WINDOWS")}
    if live_env_max_windows is not None:
        counts["live_env"] = live_env_max_windows
    for k, v in counts.items():
        try:
            ok = int(v) == int(n)
        except (TypeError, ValueError):
            ok = False
        if not ok:
            bad.append(("window_count", k, "%s != approved %d" % (v, n)))
    return bad


def _instant(raw):
    try:
        return X._parse_utc(raw)
    except Exception:                                      # noqa: BLE001
        return None


def window_list_failures(pkg: dict, window_starts, *, t0: dt.datetime,
                         n: int, issued: dt.datetime, env: dict) -> tuple:
    """(starts, failures): the package against its own STATED window list.

    Every listed window is present and no other window is: the approval's
    `window_starts`, `starts_utc`, `last_open_utc` and `max_windows`, the
    campaign document's `markets` and L5_LIVE_AUTH_MAX_WINDOWS all state
    exactly the list; every deadline is the end of the LAST listed window;
    and each five-minute slot between two listed windows is refused by the
    release's own approval rule and campaign-document parser."""
    try:
        starts = window_list(window_starts, issued)
    except SystemExit as exc:
        #: an unusable list cannot be walked; say so and let the remaining
        #: checks run against consecutive starts (they then fail as well)
        return ([t0 + i * WINDOW for i in range(n)],
                [("window_list", None, str(exc).split(":")[0])])
    bad = []
    if starts[0] != t0:
        bad.append(("window_list", "t0", "FIRST_LISTED_WINDOW_DIFFERS_FROM_T0"))
    if len(starts) != n:
        bad.append(("window_list", "n", "LISTED_COUNT_DIFFERS_FROM_WINDOWS"))
    end = starts[-1] + WINDOW
    appr = json.loads(pkg["L5_CAMPAIGN_APPROVAL_BTC5M"])
    probe = json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    envl = json.loads(pkg["L5_PERSISTENT_ENVELOPE"])
    halt = json.loads(pkg["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    _ws = appr.get("window_starts")
    stated = {
        "approval.window_starts": (
            [_instant(x) for x in _ws] if isinstance(_ws, list) else None,
            starts),
        "approval.starts_utc": (_instant(appr.get("starts_utc")), starts[0]),
        "approval.last_open_utc": (_instant(appr.get("last_open_utc")),
                                   starts[-1]),
        "approval.max_windows": (appr.get("max_windows"), len(starts)),
        "probe.markets": (probe.get("markets"), [slug(t) for t in starts]),
        "L5_LIVE_AUTH_MAX_WINDOWS": (pkg.get("L5_LIVE_AUTH_MAX_WINDOWS"),
                                     str(len(starts))),
    }
    for k, (got, exp) in stated.items():
        if got != exp or isinstance(got, bool):
            bad.append(("window_list", k, "DIFFERS_FROM_THE_STATED_LIST"))
    ends = {
        HX.HARD_EXPIRY_ENV: pkg.get(HX.HARD_EXPIRY_ENV),
        "L5_BTC5M_NOT_AFTER": pkg.get("L5_BTC5M_NOT_AFTER"),
        "L5_LIVE_AUTH_NOT_AFTER": pkg.get("L5_LIVE_AUTH_NOT_AFTER"),
        "approval.hard_expiry_utc": appr.get("hard_expiry_utc"),
        "approval.expires_utc": appr.get("expires_utc"),
        "envelope.expires_utc": envl.get("expires_utc"),
        "probe.expires_utc": probe.get("expires_utc"),
        "halt.expires_utc": halt.get("expires_utc"),
    }
    for k, got in ends.items():
        if _instant(got) != end:
            bad.append(("window_list", k, "NOT_THE_LAST_LISTED_WINDOW_END"))

    class _Store:
        def get(self, key):
            return (pkg["L5_CAMPAIGN_APPROVAL_BTC5M"].encode()
                    if key == CA.APPROVAL_KEY else None)

    listed = set(starts)
    with _stage_env(pkg):
        t = starts[0] + WINDOW
        while t < starts[-1]:
            if t not in listed:
                at = t + dt.timedelta(seconds=1)
                a = CA.ApprovalGate(_Store(), max_age_s=CA.MAX_CAMPAIGN_S,
                                    now_fn=lambda at=at: at).state()
                if a.get("approved") and (CA.opening_refusal(
                        a["scope"], slug(t)) or {}).get("reason") \
                        != "WINDOW_NOT_IN_AUTHORIZED_SET":
                    bad.append(("window_list", _z(t),
                                "APPROVAL_DOES_NOT_REFUSE_UNLISTED_WINDOW"))
                p = PROBE.read_campaign_document(slug(t), at, env=env)
                if p.get("ok") or p.get("reason") != "PROBE_OTHER_MARKET":
                    bad.append(("window_list", _z(t),
                                "DOCUMENT_DOES_NOT_REFUSE_UNLISTED_WINDOW"))
            t += WINDOW
    return starts, bad


def validate(pkg: dict, *, t0: dt.datetime, deployment: str,
             issued: dt.datetime, n: int = N_WINDOWS,
             accumulation: bool = False,
             selective_taker: bool = False, loss_usd=None,
             maker_only: bool = False, recorder_url: str = None,
             window_loss_usd=None, exposure_usd=None, daily_loss_usd=None,
             stop_k=None, stop_usd=None, window_starts=None) -> list:
    loss, wloss = loss_limits(loss_usd, window_loss_usd)
    expo = exposure_limit(exposure_usd)
    daily = daily_limit(daily_loss_usd, loss, expo)
    stop = stop_fields(stop_k, stop_usd, wloss)
    """Every document through the release's own parsers. Returns a list of
    failures (empty = valid)."""
    bad = []
    taker_open = pkg.get("L5_BTC5M_TAKER_OPEN") == "YES"
    mh_on = pkg.get("L5_BTC5M_MAKER_HYBRID") == "YES"
    mh_completion = False
    if mh_on:
        from src import l5_btc5m_maker_hybrid as MH
        _mc = MH.config({MH.ENV: "YES",
                         MH.PARAMS_ENV: pkg.get(MH.PARAMS_ENV) or ""})
        if _mc in (None, MH.INVALID):
            bad.append(("maker_hybrid", None, "PARAMS_INVALID"))
        else:
            mh_completion = bool(_mc.get("completion"))
            if mh_completion and any(pkg.get(k) != v for k, v in
                                     TAKER_COMPLETION_VARS.items()):
                bad.append(("maker_hybrid_d", None, "COMPLETION_VARS_DIFFER"))
        if taker_open and not (_mc not in (None, MH.INVALID)
                               and _mc.get("taker_pair_last_resort")):
            bad.append(("maker_hybrid", None, "EXCLUSIVE_WITH_TAKER_OPEN"))
        if (pkg.get("L5_BTC5M_OPEN_PAIR_OR_SKIP") != "ON"
                or pkg.get("L5_BTC5M_OPEN_PAIR_PREVALIDATE") != "ON"):
            bad.append(("maker_hybrid", None, "OPEN_PAIR_PREVALIDATE_OFF"))
    _mh_taker = mh_on and (
        pkg.get("L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK") == "YES" or mh_completion)
    _completion_new = mh_completion
    #: below, `taker_open` means "a separately approved new taker grant"
    _to_only = taker_open
    _wwt = pkg.get(X.WW_OPEN_TAKER_ENV) == "ON"
    if _wwt:
        #: the seed controller's opening taker recovery: its own grant
        if mh_on or _to_only:
            bad.append(("ww_open_taker", None, "EXCLUSIVE_WITH_M_OR_TAKER_OPEN"))
        elif X.ww_open_taker_cfg(pkg) in (None, "INVALID"):
            bad.append(("ww_open_taker", None, "PARAMS_INVALID"))
        if pkg.get("L5_BTC5M_WINWIN_SEED") not in (None, "ON"):
            bad.append(("ww_open_taker", None, "WINWIN_SEED_NOT_ON"))
    elif any(pkg.get(k) for k in (X.WW_OPEN_TAKER_CAP_ENV,
                                  X.WW_OPEN_TAKER_LOSS_ENV)):
        bad.append(("ww_open_taker", None, "PARAMS_WITHOUT_SWITCH"))
    if pkg.get("L5_BTC5M_WW_COMPLETION_PAYOFF") not in (
            None, "ON", "ACCUMULATION"):
        bad.append(("ww_completion_payoff", None, "VALUE_INVALID"))
    taker_open = taker_open or _mh_taker or _wwt
    if _to_only:
        from src import l5_btc5m_taker_open as TO
        _tc = TO.config({TO.ENV: "YES",
                         TO.PARAMS_ENV: pkg.get(TO.PARAMS_ENV) or ""})
        if _tc in (None, TO.INVALID):
            bad.append(("taker_open", None, "PARAMS_INVALID"))
        elif _tc.get("h2_completion") and any(
                pkg.get(k) != v for k, v in TAKER_COMPLETION_VARS.items()):
            bad.append(("taker_open_h2", None, "COMPLETION_VARS_DIFFER"))
    starts = [t0 + i * WINDOW for i in range(n)]
    env = {PROBE.CAMPAIGN_DOC_ENV: pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"],
           PROBE.LOSS_HALT_ENV: pkg["L5_BTC5M_CAMPAIGN_LOSS_HALT"]}
    if pkg.get(STAGE.ENV):
        env[STAGE.ENV] = pkg[STAGE.ENV]
    if window_starts is not None:
        #: THE PACKAGE AGAINST ITS OWN STATED LIST, not against consecutive
        #: starts recomputed from T0: every check below that walks the
        #: windows walks the list, and the list checks are added.
        starts, _wl = window_list_failures(pkg, window_starts, t0=t0, n=n,
                                           issued=issued, env=env)
        bad += _wl
    halt = json.loads(pkg["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    env_doc = json.loads(pkg["L5_PERSISTENT_ENVELOPE"])
    with _stage_env(pkg):
        bad += _validate_documents(pkg, starts=starts, env=env, halt=halt,
                                   deployment=deployment, accumulation=accumulation,
                                   selective_taker=selective_taker, maker_only=maker_only,
                                   taker_open=taker_open, expo=expo, daily=daily, n=n,
                                   wloss=wloss, loss=loss, stop=stop)
    bad += window_count_failures(pkg, n)
    if not stop and (X.CONSEC_STOP_K_FIELD in halt
                     or X.CONSEC_STOP_USD_FIELD in halt):
        bad.append(("loss_halt_stop", None, "UNEXPECTED_STOP_FIELDS"))
    #: the envelope worst case and the code ceilings, re-checked on output
    if D(env_doc["max_daily_loss_usd"]) > D(_ceil("daily_loss", DAILY_LOSS_CEILING_USD)) \
            or D(env_doc["max_aggregate_usd"]) \
            > D(_ceil("exposure", CAMPAIGN_EXPOSURE_CEILING_USD)) \
            or D(str(halt["max_loss_usd"])) > D(_ceil("campaign_loss", CAMPAIGN_LOSS_CEILING_USD)):
        bad.append(("ceilings", None, "ABOVE_CODE_CEILING"))
    if daily_loss_usd is not None and D(env_doc["max_daily_loss_usd"]) < \
            D(str(halt["max_loss_usd"])) + D(env_doc["max_aggregate_usd"]):
        bad.append(("envelope_worst_case", None, "DAILY_BELOW_LOSS_PLUS_EXPOSURE"))
    unm = pkg.get("L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD")
    if unm is not None and (D(unm) > D(wloss)
                            or D(unm) > D(_ceil("unmatched", str(X.STRADDLE_MAX_UNMATCHED_USD_CEILING)))):
        bad.append(("unmatched", unm, "ABOVE_WINDOW_LOSS_OR_CEILING"))
    # lane ceiling == document ceiling; halt max <= document campaign cap
    pdoc = json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    lane = pkg.get("L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD")
    if lane is None or D(lane) != D(str(pdoc["max_window_loss_usd"])) \
            or D(lane) > D(_ceil("window_loss", str(X.STRADDLE_MAX_WINDOW_LOSS_USD_CEILING))):
        bad.append(("lane_window_loss", lane, "NOT_EQUAL_TO_DOCUMENT"))
    _s1_max = D(_ceil("window_loss", str(PROBE.CAMPAIGN_MAX_WINDOW_LOSS_USD_S1)))
    if PROBE.S1_WINDOW_LOSS_FIELD in pdoc:
        _s1 = D(str(pdoc[PROBE.S1_WINDOW_LOSS_FIELD]))
        _lim = json.loads(pkg.get("L5_BTC5M_SIZE_S1_LIMITS") or "null")
        if _s1 > _s1_max \
                or _s1 < D(str(pdoc["max_window_loss_usd"])):
            bad.append(("s1_window_loss", str(_s1), "OUT_OF_RANGE"))
        elif not isinstance(_lim, dict) \
                or D(str(_lim.get("window_loss_usd"))) != _s1 \
                or D(str(_lim.get("unmatched_usd"))) > _s1 \
                or pkg.get("L5_BTC5M_SIZE_ALTERNATE") != "ON":
            bad.append(("s1_window_loss", str(_s1), "LANE_S1_LIMITS_DIFFER"))
    elif pkg.get("L5_BTC5M_SIZE_S1_LIMITS") is not None:
        bad.append(("s1_window_loss", None, "S1_LIMITS_WITHOUT_DOCUMENT_FIELD"))
    if PROBE.ALL_WINDOW_LOSS_FIELD in pdoc:
        _wa = D(str(pdoc[PROBE.ALL_WINDOW_LOSS_FIELD]))
        _lim = json.loads(pkg.get("L5_BTC5M_SIZE_ALL_LIMITS") or "null")
        if _wa > _s1_max \
                or _wa < D(str(pdoc["max_window_loss_usd"])):
            bad.append(("all_window_loss", str(_wa), "OUT_OF_RANGE"))
        elif not isinstance(_lim, dict) \
                or D(str(_lim.get("window_loss_usd"))) != _wa \
                or D(str(_lim.get("unmatched_usd"))) > _wa \
                or pkg.get("L5_BTC5M_SIZE_ALTERNATE") == "ON":
            bad.append(("all_window_loss", str(_wa), "LANE_ALL_LIMITS_DIFFER"))
    elif pkg.get("L5_BTC5M_SIZE_ALL_LIMITS") is not None:
        bad.append(("all_window_loss", None,
                    "ALL_LIMITS_WITHOUT_DOCUMENT_FIELD"))
    if D(str(halt["max_loss_usd"])) > D(str(pdoc["max_campaign_loss_usd"])):
        bad.append(("loss_halt", None, "LOOSER_THAN_DOCUMENT"))
    if pkg.get("L5_BTC5M_ACCUM_SELECTION") not in (
            None, "FLOOR_NO_UNDERDOG_HEAVY"):
        bad.append(("accum_selection", None, "INVALID"))
    if pkg.get("L5_BTC5M_HYBRID_EXEC") not in (None, "A", "C"):
        bad.append(("hybrid_exec", None, "INVALID"))
    if pkg.get("L5_BTC5M_ADAPTIVE_COMPLETION") is not None:
        _acb = D(str(pkg.get("L5_BTC5M_AC_LOSS_BUDGET_USD")))
        if pkg["L5_BTC5M_ADAPTIVE_COMPLETION"] not in ("ALTERNATE", "ON"):
            bad.append(("adaptive_completion", None, "INVALID"))
        if not (D("0") <= _acb <= D(_ceil("window_loss", MAX_WINDOW_LOSS_CEILING_USD))):
            bad.append(("ac_budget", None, "OUTSIDE_WINDOW_LOSS"))
    na = X._parse_utc(pkg["L5_BTC5M_NOT_AFTER"])
    if na != starts[-1] + WINDOW:
        bad.append(("not_after", None, "NOT_THE_LAST_WINDOW_END"))
    #: one campaign, one end: every document's deadline, the owner's hard
    #: expiry and the last window end must agree
    bad += HX.package_failures(pkg)
    # the durable arming transition, against a throwaway state file
    with tempfile.TemporaryDirectory() as d, _stage_env(pkg):
        r = PMODE.enter_armed(
            raw_campaign=pkg["L5_CAMPAIGN_APPROVAL_BTC5M"],
            first_window_utc=t0, not_after_utc=pkg["L5_BTC5M_NOT_AFTER"],
            now=issued, raw_envelope=pkg["L5_PERSISTENT_ENVELOPE"],
            deployment=deployment, path=os.path.join(d, "state.json"))
        if not r.get("ok"):
            bad.append(("enter_armed", _z(issued), r.get("reason")))
    for row in PRE.self_closing_rows(pkg):
        if not PRE._is_pass(row):
            bad.append(("self_closing", row.get("name"), row.get("why")))
    bad += stage_failures(pkg)
    return bad + _validate_rest(pkg, env_doc=env_doc, pdoc=pdoc, starts=starts, n=n,
                                accumulation=accumulation, selective_taker=selective_taker,
                                maker_only=maker_only, taker_open=taker_open,
                                recorder_url=recorder_url, _completion_new=_completion_new)


def _validate_documents(pkg, *, starts, env, halt, deployment, accumulation, selective_taker,
                        maker_only, taker_open, expo, daily, n, wloss, loss, stop) -> list:
    bad = []

    class _Store:
        def get(self, key):
            return (pkg["L5_CAMPAIGN_APPROVAL_BTC5M"].encode()
                    if key == CA.APPROVAL_KEY else None)

    for t in starts:
        at = t + dt.timedelta(seconds=1)
        e = PMODE.parse_envelope(pkg["L5_PERSISTENT_ENVELOPE"],
                                 deployment=deployment, now=at)
        if not e.get("ok"):
            bad.append(("envelope", _z(t), e.get("reason")))
        else:
            s = e["scope"]
            if not (s["taker_allowed"] is _taker_allowed(accumulation,
                                                         selective_taker,
                                                         maker_only,
                                                         taker_open)
                    and s["strategies"] == ((STRATEGY, "ACCUMULATE")
                                            if accumulation else (STRATEGY,))
                    and s["series"] == (SERIES,)
                    and s["max_aggregate_usd"] == D(expo)
                    and s["max_per_market_usd"] == D(expo)
                    and s["max_daily_loss_usd"] == D(daily)):
                bad.append(("envelope_scope", _z(t), "LIMITS_DIFFER"))
        a = CA.ApprovalGate(_Store(), max_age_s=CA.MAX_CAMPAIGN_S,
                            now_fn=lambda at=at: at).state()
        if not a.get("approved"):
            bad.append(("approval", _z(t), a.get("why")))
        else:
            sc = a["scope"]
            if any(sc["clamped"].values()) or sc["max_windows"] != n \
                    or sc["series"] != X.MARKET_PREFIX \
                    or D(sc["max_total_exposure_usd"]) != D(expo) \
                    or D(sc["max_daily_loss_usd"]) != D(daily):
                bad.append(("approval_scope", _z(t), "CLAMPED_OR_DIFFERS"))
        p = PROBE.read_campaign_document(slug(t), at, env=env)
        if not p.get("ok"):
            bad.append(("probe_campaign", _z(t), p.get("reason")))
        elif p["max_window_loss_usd"] != D(wloss) \
                or p["campaign_windows"] != n:
            bad.append(("probe_campaign", _z(t), "LIMITS_DIFFER"))
        h = X.campaign_loss_verdict(halt, {}, at)
        if not h.get("ok") or D(h["max_loss_usd"]) != D(loss):
            bad.append(("loss_halt", _z(t), h.get("reason")))
        elif stop and (h.get("stop_consecutive_losses")
                       != stop[X.CONSEC_STOP_K_FIELD]
                       or D(h["stop_loss_per_window_usd"])
                       != D(stop[X.CONSEC_STOP_USD_FIELD])):
            bad.append(("loss_halt_stop", _z(t), "STOP_NOT_READ"))
    return bad


def _validate_rest(pkg, *, env_doc, pdoc, starts, n, accumulation, selective_taker, maker_only,
                   taker_open, recorder_url, _completion_new) -> list:
    bad = []
    if env_doc["taker_allowed"] is not _taker_allowed(accumulation,
                                                      selective_taker,
                                                      maker_only, taker_open):
        bad.append(("envelope_taker", None, "TAKER_FLAG_DIFFERS"))
    if pkg.get("L5_BTC5M_DYNAMIC_SIZING") != (
            "OFF" if (pkg.get("L5_BTC5M_ACCUM_SELECTION")
                      or pkg.get("L5_BTC5M_DYNAMIC_ACCUM") == "ON") else "ON"):
        bad.append(("dynamic_sizing", None, "NOT_ON"))
    if selective_taker and any(pkg.get(k) != v
                               for k, v in TAKER_COMPLETION_VARS.items()):
        bad.append(("taker_completion", None, "VARS_DIFFER"))
    if (not selective_taker and pkg.get("L5_BTC5M_TAKER_COMPLETION") != "NO"
            and not (taker_open and pkg.get("L5_BTC5M_TAKER_COMPLETION")
                     == TAKER_COMPLETION_VARS["L5_BTC5M_TAKER_COMPLETION"]
                     and ("h2_completion" in str(pkg.get(
                         "L5_BTC5M_TAKER_OPEN_PARAMS")) or _completion_new))):
        bad.append(("taker_completion", None, "NOT_NO_IN_MAKER_ONLY"))
    if maker_only and env_doc["taker_allowed"] is not False:
        bad.append(("maker_only", None, "ENVELOPE_GRANTS_TAKER"))
    if recorder_url and (pkg.get("L5_BTC5M_RECORDER_GATE") != "ON"
                         or pkg.get("L5_BTC5M_RECORDER_FRESHNESS_URL")
                         != recorder_url):
        bad.append(("recorder_gate", None, "VARS_DIFFER"))
    if accumulation and pdoc.get("accumulation") \
            == PROBE.ACCUMULATION_SCHEDULE_ALL:
        def _arms(mode):
            return [PROBE.accumulation_arm(
                slug(t), {"ok": True, "market": slug(t)},
                env={PROBE.ACCUMULATION_ENV: mode,
                     PROBE.ACCUMULATION_DOC_SHA256_ENV:
                         pkg["L5_BTC5M_ACCUMULATION_DOC_SHA256"],
                     PROBE.CAMPAIGN_DOC_ENV:
                         pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"]})["arm"]
                for t in starts]
        if _arms(PROBE.ACCUMULATION_MODE_ALL) != ["ACCUMULATION"] * n:
            bad.append(("accumulation_schedule", None, "NOT_ALL_WINDOWS"))
        if _arms("ALTERNATE") != ["BASELINE"] * n:
            bad.append(("accumulation_schedule", None,
                        "MODE_MISMATCH_NOT_FAIL_CLOSED"))
        if env_doc["taker_allowed"] is not False and not taker_open:
            bad.append(("maker_only", None, "ENVELOPE_GRANTS_TAKER"))
    elif accumulation:
        arms = [PROBE.accumulation_arm(
            slug(t), {"ok": True, "market": slug(t)},
            env={PROBE.ACCUMULATION_ENV: "ALTERNATE",
                 PROBE.ACCUMULATION_DOC_SHA256_ENV:
                     pkg["L5_BTC5M_ACCUMULATION_DOC_SHA256"],
                 PROBE.CAMPAIGN_DOC_ENV:
                     pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"]})["arm"]
            for t in starts]
        want = ["BASELINE" if i % 2 == 0 else "ACCUMULATION"
                for i in range(n)]
        if arms != want:
            bad.append(("accumulation_schedule", None, "NOT_ALTERNATING"))
    if pkg.get("L5_BTC5M_DYNAMIC_ACCUM") not in (None, "ON") \
            or (pkg.get("L5_BTC5M_DYNAMIC_ACCUM") and not accumulation):
        bad.append(("dynamic_accum", None, "INVALID"))
    if pkg.get("L5_BTC5M_DYNAMIC_ACCUM_VALUATION") not in (
            (None,) + DYNAMIC_VALUATIONS) or (
            pkg.get("L5_BTC5M_DYNAMIC_ACCUM_VALUATION")
            and pkg.get("L5_BTC5M_DYNAMIC_ACCUM") != "ON"):
        bad.append(("dynamic_accum_valuation", None, "INVALID"))
    return bad


def stage_failures(pkg: dict, *, complete=False) -> list:
    """THE HARD STAGE ASSERTION. With a stage selected, every limit in every
    generated document and lane variable must EQUAL the requested stage
    table, each document must carry the table, and the readiness rows
    (campaign preflight `stage_rows`) must pass. Without a stage: no
    document may carry one and no stage variable may be printed."""
    # validate() always calls this check, including for unstaged sets.
    bad = [("open_experiment", key, X.EXPERIMENT_REFUSAL)
           for key in X.blocked_open_experiments(pkg)]
    # INVENTORY FIRST PROMOTION: named refusal of a conflicting set
    _iff = (X.inventory_first_fault(pkg)
            if str(pkg.get(X.INVENTORY_FIRST_ENV) or "") else None)
    if _iff:
        bad.append(("inventory_first", X.INVENTORY_FIRST_ENV, _iff))
    docs = {k: json.loads(pkg[k]) for k in STAGE.AUTHORIZING_DOCS}
    if STAGE_TABLE is None:
        if pkg.get(STAGE.ENV) is not None:
            bad.append(("stage", STAGE.ENV, "PRINTED_WITHOUT_STAGE"))
        for k, d in docs.items():
            if STAGE.DOC_FIELD in d:
                bad.append(("stage", k, "DOCUMENT_CARRIES_STAGE_WITHOUT_STAGE"))
        return bad
    st = STAGE_TABLE
    if small_stage_selected() and CAMPAIGN_OVERLAP_ENV in pkg:
        #: approved with overlap DISABLED: the key may not be carried at
        #: all (see OVERLAP_NOTE for what this tool cannot check)
        bad.append(("overlap", CAMPAIGN_OVERLAP_ENV,
                    "CAMPAIGN_OVERLAP_PRESENT_IN_PACKAGE"))
    if STAGE.parse(pkg.get(STAGE.ENV)) is None \
            or STAGE.parse(pkg.get(STAGE.ENV)) != STAGE.parse(st):
        bad.append(("stage", STAGE.ENV, "NOT_THE_STAGE_TABLE"))
    for k, d in docs.items():
        if STAGE.parse(d.get(STAGE.DOC_FIELD)) != STAGE.parse(st):
            bad.append(("stage", k, "DOCUMENT_LACKS_OR_DIFFERS"))
    env_doc, appr, pdoc, halt = (docs[k] for k in STAGE.AUTHORIZING_DOCS)
    want = {
        "envelope.max_aggregate_usd": (env_doc["max_aggregate_usd"], st["exposure_usd"]),
        "envelope.max_per_market_usd": (env_doc["max_per_market_usd"], st["exposure_usd"]),
        "envelope.max_daily_loss_usd": (env_doc["max_daily_loss_usd"], st["daily_loss_usd"]),
        "approval.max_total_exposure_usd": (appr["max_total_exposure_usd"], st["exposure_usd"]),
        "approval.max_daily_loss_usd": (appr["max_daily_loss_usd"], st["daily_loss_usd"]),
        "approval.max_windows": (appr["max_windows"], st["windows"]),
        "probe.max_window_loss_usd": (pdoc["max_window_loss_usd"], st["window_loss_usd"]),
        "probe.max_window_loss_usd_all": (pdoc.get(PROBE.ALL_WINDOW_LOSS_FIELD), st["window_loss_usd"]),
        "probe.max_campaign_loss_usd": (pdoc["max_campaign_loss_usd"], st["campaign_loss_usd"]),
        "probe.markets": (len(pdoc["markets"]), st["windows"]),
        "halt.max_loss_usd": (halt["max_loss_usd"], st["campaign_loss_usd"]),
        "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD": (pkg.get("L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"),
                                                  st["window_loss_usd"]),
        "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD": (pkg.get("L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD"),
                                                st["unmatched_usd"]),
        "L5_BTC5M_OPEN_QTY": (pkg.get("L5_BTC5M_OPEN_QTY"), st["contracts"]),
        "L5_LIVE_AUTH_MAX_WINDOWS": (pkg.get("L5_LIVE_AUTH_MAX_WINDOWS"), st["windows"]),
    }
    # Check explicit lane overrides after merging the strategy environment.
    # A raw package is completed by arm_set. Never repair a missing limit
    # on a final executor set before validating what was actually supplied.
    if "L5_BTC5M_LIVE" in pkg and X.STRADDLE_MAX_SIDE_USD_ENV not in pkg:
        bad.append(("stage", X.STRADDLE_MAX_SIDE_USD_ENV, "MISSING_EXECUTOR_SIDE_LIMIT"))
    if X.STRADDLE_MAX_SIDE_USD_ENV in pkg:
        want[X.STRADDLE_MAX_SIDE_USD_ENV] = (pkg[X.STRADDLE_MAX_SIDE_USD_ENV], st["side_usd"])
    _all = json.loads(pkg.get("L5_BTC5M_SIZE_ALL_LIMITS") or "{}")
    want["L5_BTC5M_SIZE_ALL_LIMITS.unmatched_usd"] = (_all.get("unmatched_usd"), st["unmatched_usd"])
    want["L5_BTC5M_SIZE_ALL_LIMITS.window_loss_usd"] = (_all.get("window_loss_usd"), st["window_loss_usd"])
    for k, (got, exp) in want.items():
        try:
            ok = D(str(got)) == D(str(exp))
        except Exception:                                      # noqa: BLE001
            ok = False
        if not ok:
            bad.append(("stage", k, "%s != stage %s" % (got, exp)))
    if pkg.get("L5_BTC5M_OPEN_QTY_STRICT") != "ON":
        bad.append(("stage", "L5_BTC5M_OPEN_QTY_STRICT", "NOT_ON"))
    if pkg.get(X.WW_OPEN_TAKER_ENV) == "ON" and "taker_allowance_usd" not in st:
        #: a stage table that states no taker allowance (the inventory-first package) grants none
        bad.append(("stage", X.WW_OPEN_TAKER_LOSS_ENV, "NO_TAKER_ALLOWANCE_IN_STAGE"))
    elif pkg.get(X.WW_OPEN_TAKER_ENV) == "ON" and D(str(pkg.get(X.WW_OPEN_TAKER_LOSS_ENV))) \
            != D(st["taker_allowance_usd"]):
        bad.append(("stage", X.WW_OPEN_TAKER_LOSS_ENV, "NOT_THE_STAGE_ALLOWANCE"))
    if pkg.get("L5_BTC5M_WINWIN_SEED") == "ON":
        from src import l5_btc5m_winwin_seed as _WWS
        _c = _WWS.config({_WWS.PARAMS_ENV: pkg.get(_WWS.PARAMS_ENV) or "",
                          _WWS.OPEN_QTY_ENV: pkg.get(_WWS.OPEN_QTY_ENV) or ""})
        if not isinstance(_c, dict) or D(str(_c.get("max_imbalance_shares"))) < D(st["contracts"]):
            bad.append(("stage", "L5_BTC5M_WINWIN_SEED_PARAMS", "MAX_IMBALANCE_BELOW_STAGE_CONTRACTS"))
    if X.blocked_open_experiments(pkg) or _iff:
        return bad  # never construct an arm set from rejected inputs
    # A completed position-cycle arm is checked here directly by arm_set().
    # Rebuilding it would both recurse and mask inconsistent executor keys.
    arm = pkg if complete else arm_set(pkg, {})
    if D(arm["L5_BTC5M_STRADDLE_MAX_SIDE_USD"]) != D(st["side_usd"]):
        bad.append(("stage", "L5_BTC5M_STRADDLE_MAX_SIDE_USD", "NOT_THE_STAGE_SIDE"))
    bad += [("stage_readiness", key, why) for _, key, why in STAGE.readiness_failures(arm)]
    return bad


def independent_summary(pkg: dict) -> list:
    """The owner-facing lines of the INDEPENDENT ACCUMULATION V1 package:
    the pinned parameters and the unchanged hard limits. Arithmetic of the
    stage table and X.INDEPENDENT_BOUNDS only; no forecast, no fill rate,
    no venue evidence."""
    st, b = STAGE_TABLE, independent_pin(pkg)
    n = int(st["windows"])
    down = D(b["modeled_downside_usd"])
    _ws = json.loads(pkg["L5_CAMPAIGN_APPROVAL_BTC5M"]).get("window_starts") or []
    return [
        "INDEPENDENT ACCUMULATION V1, stage %s: maker-only, %s windows (each window one BTC5m market)"
        % (st["stage"], st["windows"]),
        "NOT APPROVED, NOT ARMED: engineering package for owner review; every value below needs the "
        "owner's approval in their own words for an exact SHA.",
        "Strategy: no opening pair and no taker. ONE post-only bid at a time, one tick under that "
        "side's best bid, on UP or DOWN independently; a pair forms only if the market fills both.",
        "  clip %s contracts (%s from %s s); at most %s contracts one-sided (share imbalance)"
        % (b["clip"], b["late_clip"], b["late_clip_from_s"], b["max_imbalance_shares"]),
        "  same-side add only %s or more below the last fill and the average; opening only on the "
        "side that is not the dearer one, while both sides can be quoted" % b["swing"],
        "  modeled downside per window: %s USD (worst settlement over what is held and the one order "
        "outstanding, commission stated by the venue included); whole campaign %s USD"
        % (b["modeled_downside_usd"], down * n),
        ("  after a positive worst case is held: every later order keeps at least %s of the best one"
         % b["retain_frac"]) if "retention_from_usd" not in b or b["retention_from_usd"] == "0" else
        ("  RESEARCH VARIANT, retention from %s USD: every later order keeps at least %s of the best "
         "worst case held ONLY once that best one has reached %s USD. A smaller positive worst case "
         "is NOT protected: later orders may take it back down to the modeled downside of -%s USD"
         % (b["retention_from_usd"], b["retain_frac"], b["retention_from_usd"],
            b["modeled_downside_usd"])),
        "  sends per window: new risk only while fewer than %s orders were sent; at most %s of any kind "
        "(the rest only reduce the unmatched quantity)"
        % (b["risk_sends_per_window"], b["total_sends_per_window"]),
        "  attempts given up before the order is posted (nothing at the venue): at most %s per window "
        "for orders that add risk and %s for orders that reduce the unmatched quantity; at most %s "
        "order records per window in all"
        % (b["presend_aborts_per_class_per_window"], b["presend_aborts_per_class_per_window"],
           b["total_sends_per_window"] + 2 * b["presend_aborts_per_class_per_window"]),
        *(["  RESEARCH VARIANT %s (not the default package): %s risk-adding sends per window instead "
           "of %s; dollar limits, modeled downside, clips, the one-sided cap and the cutoffs are the "
           "default's. Enforced per window: at most %s order records and %s previews. Cancel "
           "requests are NOT bounded by a counter (one per sent order when every cancel succeeds at "
           "once; a failing cancel is requested again, paced 5/10/20 s and at each deadline, until "
           "read ended). Clean-window arithmetic only, "
           "not a limit: %s write requests of the transport's %s. A venue that rejects every order "
           "is sent at most %s consecutive rejected orders in a window, at least %s s apart (the "
           "rejection backoff, whatever the cap: %s here, the default %s); then no new risk is sent "
           "in that window"
           % (b["research_variant"], b["risk_sends_per_window"],
              X.INDEPENDENT_BOUNDS["risk_sends_per_window"], b["ledger_rows_per_window"],
              b["previews_per_window"],
              independent_request_budget(b["risk_sends_per_window"])["clean_window_write_calls"],
              independent_request_budget(b["risk_sends_per_window"])["transport_calls_per_window"],
              X.INDEPENDENT_REJECT_LIMIT[X.CYCLE_RISK], int(X.INDEPENDENT_REJECT_DELAYS_S[0]),
              b["risk_sends_per_window"], X.INDEPENDENT_BOUNDS["risk_sends_per_window"]),
           "  NOT ARMABLE -- OFFLINE COMPARISON ONLY: the service refuses this variant at arming and "
           "on every step (%s), and the transport refuses its orders. This package is not an "
           "approval request" % X.INDEPENDENT_RESEARCH_OFFLINE_ONLY]
          if "research_variant" in b else []),
        "  time: no order that adds risk from %s s; nothing sent from %s s; hard expiry unchanged"
        % (b["last_new_risk_s"], b["stop_s"]),
        "  no new risk while a filled order of the window has no commission stated by the venue "
        "(a stated 0 is expected; the modeled downside EXCLUDES a commission not yet stated: a first "
        "or larger commission on an order filled at the bound takes that window below %s USD by that "
        "amount; the window-loss limit below still applies)" % b["modeled_downside_usd"],
        "  book: this market's own complete two-sided frame within %s s, stream connected, no gap "
        "suspected, on every decision and on the read made just before each send"
        % X.CYCLE_BOOK_MAX_MARKET_AGE_S,
        "Hard limits, UNCHANGED (the SAME table is in L5_BTC5M_STAGE_LIMITS and in every document's "
        "size_stage_limits):",
        "  gross exposure (envelope aggregate = per market = approval total): %s USD" % st["exposure_usd"],
        "  per side (L5_BTC5M_STRADDLE_MAX_SIDE_USD, module side_usd):       %s USD" % st["side_usd"],
        "  unmatched (lane + SIZE_ALL_LIMITS):                              %s USD" % st["unmatched_usd"],
        "  window loss (document, lane, SIZE_ALL_LIMITS):                   %s USD" % st["window_loss_usd"],
        "  campaign loss (document + loss halt):                            %s USD" % st["campaign_loss_usd"],
        "  daily loss (envelope + approval) = campaign loss + exposure:     %s USD" % st["daily_loss_usd"],
        "Taker: NONE. Envelope taker_allowed=%s; every order post-only; no IOC, no crossing price, "
        "no forced recovery." % json.loads(pkg["L5_PERSISTENT_ENVELOPE"])["taker_allowed"],
        "Pinned: the mode and the values above are stated under %s in the envelope and the campaign "
        "approval; arming is refused on any difference in them, and on any seed parameter other than "
        "the ones this package writes." % X.INDEPENDENT_FIELD,
        "Retirement: the close-out set only disarms (it is safe on any service). After disarm and "
        "reconciliation, independent_retirement blanks what this package set -- every authorizing "
        "document, the mode's selectors, parameters, quantities, send cap and stage table -- only with "
        "this package's ownership record and a fresh matching readback, all of it or nothing. Dollar "
        "limits and expiry settings are left in place.",
        "  L5_ACCOUNT_MAX_EXPOSURE_USD and the shared reservation must cover %s USD across all lanes"
        % st["exposure_usd"],
        "NOT EVIDENCED: fill rate and queue position of a bid one tick under the bid, adverse "
        "selection, the venue's maker commission at this size, and any positive expectation. The "
        "offline scenarios are SCRIPTED SIMULATION; a one-way market ends one-sided at a loss inside "
        "the modeled downside.",
        "Windows (exactly these, no other): %s; campaign ends %s"
        % (", ".join(_ws), pkg.get(HX.HARD_EXPIRY_ENV)),
        "Overlap: " + OVERLAP_NOTE,
    ]


def approval_summary(pkg: dict, *, position_cycle=False, independent=False) -> list:
    """Human-readable lines the owner approves against (arithmetic of the
    stage table and the lane's own fee function; no forecast, no venue
    evidence). Empty without a stage."""
    if STAGE_TABLE is None:
        return []
    if independent:
        return independent_summary(pkg)
    from src import l5_btc5m_taker_open as TO
    st = STAGE_TABLE
    q = D(st["contracts"])
    wc = STAGE.worst_cases(st)
    env_doc = json.loads(pkg["L5_PERSISTENT_ENVELOPE"])
    lines = [
        "SIZE-AWARE STAGE %s: %s contracts per side x %s windows (each window one BTC5m market)"
        % (st["stage"], st["contracts"], st["windows"]),
        "NOT APPROVED, NOT ARMED: engineering package for owner review; every value below needs the "
        "owner's approval in their own words for an exact SHA.",
        "Limits (the SAME table is in L5_BTC5M_STAGE_LIMITS and in every document's size_stage_limits):",
        "  gross exposure (envelope aggregate = per market = approval total): %s USD" % st["exposure_usd"],
        "  per side (L5_BTC5M_STRADDLE_MAX_SIDE_USD, module side_usd):       %s USD" % st["side_usd"],
        "  unmatched (lane + SIZE_ALL_LIMITS):                              %s USD" % st["unmatched_usd"],
        "  window loss (document, lane, SIZE_ALL_LIMITS):                   %s USD" % st["window_loss_usd"],
        "  campaign loss (document + loss halt):                            %s USD" % st["campaign_loss_usd"],
        ("  daily loss (envelope and approval)                              %s USD"
         if position_cycle else
         "  daily loss (envelope + approval) = campaign loss + exposure:     %s USD")
        % st["daily_loss_usd"],
        "Worst cases (reference opening B: dearer leg 0.80, other 0.16; LIMITS_BY_SIZE.md):",
        "  one-sided loss per window (dearer leg fills alone, settles 0):  %s USD"
        % wc["worst_one_sided_loss_per_window_usd"],
        "  one-sided loss, whole stage (every window):                     %s USD"
        % wc["worst_one_sided_loss_whole_stage_usd"],
        "  in-flight cancel race, one side (2c re-price, both fill):       %s USD"
        % wc["in_flight_cancel_race_one_sided_usd"],
        "  in-flight cancel race, gross:                                   %s USD"
        % wc["in_flight_cancel_race_gross_usd"],
        "  (a cancel race above the stated unmatched / window loss limit is REFUSED by the whole-set "
        "risk check; the stated limits bind)",
        ("Taker recovery allowance: %s USD per window (= %s USD per contract x %s), a DOLLAR cap that "
         "binds; per-contract bound %s USD (L5_BTC5M_OPEN_TAKER_MAX_LOSS_PER_CONTRACT or the stage)"
         % (st["taker_allowance_usd"], st["taker_allowance_per_contract_usd"], st["contracts"],
            st["taker_allowance_per_contract_usd"]))
        if "taker_allowance_usd" in st else
        "Taker recovery allowance: NONE (the stage table states no taker allowance; maker-only)",
        "  recovery grant in THIS package: %s" % (
            "ON (L5_BTC5M_WW_OPEN_TAKER_RECOVERY, allowance %s)" % pkg.get(X.WW_OPEN_TAKER_LOSS_ENV)
            if pkg.get(X.WW_OPEN_TAKER_ENV) == "ON" else
            "NOT GRANTED (envelope taker_allowed=%s; maker completion only)" % env_doc["taker_allowed"]),
    ]
    for pair in ("1.00", "1.02", "1.08") if "taker_allowance_usd" in st else ():
        need = TO.allowance_needed(q, STAGE.REF_P_HI, D(pair) - STAGE.REF_P_HI)
        fee = TO.recovery_fee(q, D(pair) - STAGE.REF_P_HI)
        lines.append("  whole-leg recovery at pair %s: fee %s, allowance needed %s -> %s"
                     % (pair, fee, need,
                        "within" if need <= D(st["taker_allowance_usd"]) else "REFUSED (LOSS_ABOVE_MAX)"))
    lines += [
        ("Illustrative opening cost plus campaign loss and allowance: %s USD"
         if position_cycle else
         "Funding / headroom needed (one window's gross exposure + whole campaign loss + allowance): %s USD")
        % wc["funding_headroom_needed_usd"],
        "  L5_ACCOUNT_MAX_EXPOSURE_USD and the shared reservation must cover %s USD across all lanes"
        % st["exposure_usd"],
        "  free cash must also cover every earlier unsettled window still open (x (1 + overlap))",
        "Opening: L5_BTC5M_OPEN_QTY=%s with L5_BTC5M_OPEN_QTY_STRICT=ON (exactly the stage or nothing); "
        "max_imbalance_shares must be >= %s in L5_BTC5M_WINWIN_SEED_PARAMS" % (st["contracts"], st["contracts"]),
        "NOT EVIDENCED: book depth, queue position, partial fills and price impact at this size.",
    ]
    if st.get(STAGE.SCALING_KEY) == STAGE.SCALING_OPEN_QTY:
        lines += [
            "Size-scaled controller (stage field %s=%s): controller gross ceiling = stage exposure %s USD "
            "(was Params 5.00); dynamic-accumulation clip x %s; the account loss room and the campaign loss "
            "room bound the window's WORST-CASE SETTLEMENT LOSS (every outstanding order, uncertain included, "
            "at its worst fill), not its gross outlay. Every gross cap still binds."
            % (STAGE.SCALING_KEY, STAGE.SCALING_OPEN_QTY, st["exposure_usd"], st["contracts"]),
        ]
    if small_stage_selected():
        _ws = json.loads(pkg["L5_CAMPAIGN_APPROVAL_BTC5M"]).get("window_starts") or []
        lines += ["Windows (exactly these, no other): %s; campaign ends %s"
                  % (", ".join(_ws), pkg.get(HX.HARD_EXPIRY_ENV)),
                  "Overlap: " + OVERLAP_NOTE]
    return lines


def daily_headroom_failures(pkg: dict, day_realized_usd,
                            worst_case: bool = False) -> list:
    """The daily ceiling must leave the WHOLE campaign allowance after the
    losses already realized today (UTC). 2026-12-10 18:10Z: a package with
    daily ceiling 0.087 was armed after -0.1757 had settled that day; every
    order was refused ENVELOPE:WORST_CASE_DAILY_LOSS. `day_realized_usd` is
    the account publisher's `day_realized.utc_day_realized_usd` for the
    campaign's UTC day (the same figure the execution guard sums). Absent
    or unreadable FAILS; it is never read as zero."""
    day = None
    try:
        day = D(str(day_realized_usd)) if day_realized_usd is not None \
            else None
    except Exception:
        day = None
    if day is None or not day.is_finite():
        return [("daily_headroom", day_realized_usd,
                 "DAY_REALIZED_NOT_SUPPLIED")]
    lost = -day if day < 0 else D("0")
    halt = D(str(json.loads(pkg["L5_BTC5M_CAMPAIGN_LOSS_HALT"])["max_loss_usd"]))
    bad = []
    for key in ("L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL_BTC5M"):
        cap = D(str(json.loads(pkg[key])["max_daily_loss_usd"]))
        room = cap - lost
        need = halt
        if worst_case and key == "L5_PERSISTENT_ENVELOPE":
            #: the envelope's WORST_CASE_DAILY_LOSS also holds the at-risk
            #: exposure against the daily ceiling
            need = halt + D(str(json.loads(pkg[key])["max_aggregate_usd"]))
        if room < need:
            bad.append(("daily_headroom", key,
                        "DAILY_CEILING_EXHAUSTED: ceiling %s - realized "
                        "today %s = room %s < required %s; needs "
                        "ceiling >= %s (owner approval)"
                        % (cap, lost, room, need, lost + need)))
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    #: --t0 stays REQUIRED exactly as before unless a list is given
    _argv = sys.argv[1:] if argv is None else list(argv)
    _has_list = any(str(x).split("=")[0] == "--window-starts" for x in _argv)
    ap.add_argument("--t0", required=not _has_list, default=None,
                    help="first window start, UTC (required unless "
                         "--window-starts is given)")
    ap.add_argument("--window-starts", default=None,
                    help="EXPLICIT WINDOW LIST: the exact window starts, UTC, "
                         "comma-separated, oldest first (five-minute grid, "
                         "strictly increasing, not necessarily consecutive, "
                         "all after the issue time). Every window field is "
                         "written from the list and the package ends at the "
                         "end of the LAST listed window. 1 to %d windows "
                         "only with --stage %s"
                         % (SMALL_STAGE_MAX_WINDOWS, SMALL_STAGE))
    ap.add_argument("--campaign-id", required=True)
    ap.add_argument("--deployment", default="<L5_DEPLOYMENT_ID>",
                    help="the lane's L5_DEPLOYMENT_ID (not a secret)")
    ap.add_argument("--issued", default=None,
                    help="issue time (default now); must precede T0")
    ap.add_argument("--windows", type=int, default=None,
                    help="window count (default %d; with --window-starts "
                         "the number listed)" % N_WINDOWS)
    ap.add_argument("--no-completion", action="store_true",
                    help="omit the probe's PAYOFF_AWARE_BOUNDED completion")
    ap.add_argument("--accumulation", action="store_true",
                    help="24-window maker-only campaign alternating "
                         "BASELINE / ACCUMULATION, baseline first")
    ap.add_argument("--hard-expiry", default=None,
                    help="the OWNER-AUTHORIZED campaign end, UTC; the "
                         "package is refused unless the last window ends "
                         "exactly then")
    ap.add_argument("--live-max-windows", default=None,
                    help="the L5_LIVE_AUTH_MAX_WINDOWS value currently set "
                         "on the lane, as the operator reports it; the "
                         "package fails unless it equals the window count "
                         "(or pass 'unset')")
    ap.add_argument("--campaign-loss-usd", default=None,
                    help="REQUIRED: campaign loss cap = fresh remaining "
                         "loss room (e.g. 0.2566); no default")
    ap.add_argument("--day-realized-usd", default=None,
                    help="REQUIRED: today's (UTC) realized result from the "
                         "account publisher, day_realized."
                         "utc_day_realized_usd; the package fails if the "
                         "daily ceiling cannot hold the campaign loss on "
                         "top of it")
    ap.add_argument("--maker-only", action="store_true",
                    help="baseline campaign with the envelope taker grant "
                         "OFF (accumulation is always maker-only)")
    ap.add_argument("--recorder-url", default=None,
                    help="recorder /freshness URL; emits "
                         "L5_BTC5M_RECORDER_GATE=ON with it")
    ap.add_argument("--window-loss-usd-all", default=None,
                    help="SIZE-AWARE: every-window loss ceiling (<= 0.80); "
                         "sets L5_BTC5M_SIZE_ALL_LIMITS. Not with -s1")
    ap.add_argument("--open-qty", default=None,
                    help="SIZE-AWARE: opening qty per side in every window "
                         "(L5_BTC5M_OPEN_QTY). Sets NO limit")
    ap.add_argument("--window-loss-usd-s1", default=None,
                    help="SIZE A/B: S1-window loss ceiling (<= 0.80); also "
                         "sets L5_BTC5M_SIZE_ALTERNATE and _S1_LIMITS")
    ap.add_argument("--window-loss-usd", default=None,
                    help="explicit per-window loss cap, at most the derived "
                         "min(campaign, %s); the lane ceiling is set equal" % MAX_WINDOW_LOSS_CEILING_USD)
    ap.add_argument("--accum-selection", action="store_true",
                    help="L5_BTC5M_ACCUM_SELECTION=FLOOR_NO_UNDERDOG_HEAVY")
    ap.add_argument("--hybrid", default=None, choices=["A", "C"],
                    help="L5_BTC5M_HYBRID_EXEC for every window")
    ap.add_argument("--accumulation-all", action="store_true",
                    help="maker-only campaign, EVERY window ACCUMULATION: "
                         "document accumulation ALL_WINDOWS, "
                         "L5_BTC5M_ACCUMULATION=ALL")
    ap.add_argument("--release-sha", default=None,
                    help="the exact commit SHA the owner authorises; written "
                         "into the approval as release_sha (enforced by the "
                         "lane when L5_BTC5M_RELEASE_PIN=ON)")
    ap.add_argument("--dynamic-accum", action="store_true",
                    help="L5_BTC5M_DYNAMIC_ACCUM=ON (accumulation only)")
    ap.add_argument("--dynamic-valuation", default=None,
                    choices=list(DYNAMIC_VALUATIONS),
                    help="L5_BTC5M_DYNAMIC_ACCUM_VALUATION")
    ap.add_argument("--exposure-usd", default=None,
                    help="envelope aggregate/per-market + approval exposure "
                         "(default %s, ceiling %s)"
                         % (CAMPAIGN_EXPOSURE_USD,
                            CAMPAIGN_EXPOSURE_CEILING_USD))
    ap.add_argument("--daily-loss-usd", default=None,
                    help="envelope + approval daily ceiling (default = "
                         "campaign loss); must be >= campaign loss + "
                         "exposure and <= %s" % DAILY_LOSS_CEILING_USD)
    ap.add_argument("--unmatched-usd", default=None,
                    help="L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD (<= window "
                         "loss and <= %s)" % MAX_UNMATCHED_CEILING_USD)
    ap.add_argument("--orders-per-window", default=None,
                    help="L5_BTC5M_MAX_ORDERS_PER_WINDOW")
    ap.add_argument("--max-submissions", default=None,
                    help="L5_LIVE_AUTH_MAX_SUBMISSIONS")
    ap.add_argument("--max-replace", default=None,
                    help="L5_LIVE_AUTH_MAX_REPLACE")
    ap.add_argument("--stop-consecutive-losses", default=None,
                    help="halt doc: stop after K consecutive settled "
                         "windows each <= -stop-loss-per-window-usd")
    ap.add_argument("--stop-loss-per-window-usd", default=None)
    ap.add_argument("--selective-taker", action="store_true",
                    help="separately-authorized config: envelope "
                         "taker_allowed + completion-only taker vars")
    ap.add_argument("--taker-open-pair-cap", default=None,
                    help="TAKER OPENING PAIR (owner-approved separately): "
                         "emit L5_BTC5M_TAKER_OPEN=YES with this pair_cap "
                         "(0.90..1.06) and the envelope taker_allowed=true; "
                         "needs --taker-open-max-loss-usd")
    ap.add_argument("--taker-open-max-loss-usd", default=None,
                    help="max_open_loss_usd of the taker opening (<= 0.10)")
    ap.add_argument("--taker-open-h2", action="store_true",
                    help="H2: + h2_completion and the existing "
                         "completion-only taker variables")
    ap.add_argument("--maker-hybrid", action="store_true",
                    help="M: maker-first hybrid (L5_BTC5M_MAKER_HYBRID=YES, "
                         "default params); maker-only unless --mh-fallback "
                         "or --mh-completion")
    ap.add_argument("--mh-ladder-mode", default=None,
                    choices=["CYCLE", "INVENTORY", "FIXED", "BOTH", "OFF"],
                    help="M accumulation mode (default INVENTORY; OFF = B)")
    ap.add_argument("--mh-fallback", action="store_true",
                    help="M's taker fallback (own owner switch) + the "
                         "envelope taker_allowed=true")
    ap.add_argument("--mh-completion", action="store_true",
                    help="D: + the existing completion-only taker "
                         "(STRADDLE_COMPLETION) + envelope taker_allowed")
    ap.add_argument("--mh-taker-pair-last-resort", action="store_true",
                    help="M: opt-in H1 taker pair as LAST RESORT (needs "
                         "--taker-open-pair-cap / --taker-open-max-loss-usd)")
    ap.add_argument("--mh-ld-max-adds", type=int, default=None,
                    help="M CYCLE: most ladder-down adds per incomplete "
                         "cycle (0..10; 0 = none; unset = no count limit)")
    ap.add_argument("--adaptive-completion", default=None,
                    choices=["ALTERNATE", "ON"],
                    help="arm B: L5_BTC5M_ADAPTIVE_COMPLETION (ALTERNATE = "
                         "odd windows B, even windows A)")
    ap.add_argument("--ac-budget-usd", default=None,
                    help="L5_BTC5M_AC_LOSS_BUDGET_USD (inside window loss)")
    ap.add_argument("--profit-lock-retain", default=None,
                    help="emit L5_BTC5M_PROFIT_LOCK=ON with "
                         "L5_BTC5M_PROFIT_LOCK_PARAMS retain_frac (one of "
                         "0.5/0.75/0.9/1.0); absent -> neither variable is "
                         "emitted (feature OFF)")
    ap.add_argument("--profit-accum", action="store_true",
                    help="emit L5_BTC5M_PROFIT_ACCUM=ON (+ _PARAMS); needs "
                         "--profit-lock-retain (the veto); absent -> OFF")
    ap.add_argument("--profit-accum-upside-spend", default="1",
                    choices=["0", "1"],
                    help="0 disables UPSIDE_SPEND (FLOOR_RAISING only)")
    ap.add_argument("--profit-abc", action="store_true",
                    help="emit L5_BTC5M_PROFIT_ABC=ROTATE (per-window A/B/C; "
                         "exclusive with the single-arm profit flags)")
    ap.add_argument("--winwin-phased", nargs="?", const="1", default=None,
                    choices=["1", "2"],
                    help="emit L5_BTC5M_WINWIN_SEED=ON with phased=MODE "
                         "(1 PHASED, default when no value; 2 PAIR) "
                         "(maker-only; exclusive with the other placing "
                         "modes and any taker path)")
    ap.add_argument("--ww-open-taker-pair-cap", default=None,
                    help="SEED OPENING TAKER RECOVERY (owner-approved "
                         "separately): L5_BTC5M_WW_OPEN_TAKER_RECOVERY=ON "
                         "with this all-in pair cap (0.80..1.20) and the "
                         "envelope taker_allowed=true; needs "
                         "--ww-open-taker-max-loss-usd")
    ap.add_argument("--ww-open-taker-max-loss-usd", default=None,
                    help="opening recovery loss allowance (<= 0.10)")
    ap.add_argument("--ww-open-taker-wait-s", default=None)
    ap.add_argument("--ww-open-taker-move-ticks", default=None)
    ap.add_argument("--ww-completion-payoff", default=None,
                    choices=["ON", "ACCUMULATION"],
                    help="L5_BTC5M_WW_COMPLETION_PAYOFF (maker-only)")
    ap.add_argument("--stage", default=None, choices=STAGE_CHOICES,
                    help="SIZE-AWARE STAGE (engineering; not approved): "
                         "every ceiling of this script becomes the "
                         "LIMITS_BY_SIZE.md section-9 table for this many "
                         "contracts per side; the package carries "
                         "L5_BTC5M_STAGE_LIMITS and every document the same "
                         "table; the limit flags must EQUAL the table")
    ap.add_argument("--out-dir", default=None,
                    help="also write package.json and SUMMARY.md here")
    ap.add_argument("--two-sided-open", action="store_true",
                    help="with --winwin-phased 2: add two_sided_open=true "
                         "to L5_BTC5M_WINWIN_SEED_PARAMS (default off)")
    ap.add_argument("--short-maker-review", action="store_true",
                    help="offline validation only, never emits arming variables")
    ap.add_argument("--position-cycle", action="store_true",
                    help="three listed windows using --stage 0.5, "
                         "--winwin-phased 2, --two-sided-open, --accumulation-all "
                         "and --orders-per-window 4. Existing cutoffs: no new risk "
                         "from 210s, runner stop at 270s. Require --maker-only or all four "
                         "--ww-open-taker options at pair cap 1.15, loss 0.04, "
                         "wait 0s only (immediate IOC on the first eligible check), move 8 ticks")
    ap.add_argument("--cycle-winwin-reentry", default=None, choices=("1", "2"),
                    help="with --position-cycle and the four --ww-open-taker options "
                         "(wait 0) only: the separate opt-in rule %s. Up to this many "
                         "of the six sends after the fourth may be one new-risk maker order "
                         "of 0.01 from confirmed balanced inventory with a positive "
                         "fee-inclusive floor. Never implied by another flag; absent = "
                         "the chronological limit of four exactly" % X.CYCLE_REENTRY_POLICY)
    ap.add_argument("--independent-v1", action="store_true",
                    help="Inventory-first maker ladder, one pending order at a time")
    ap.add_argument(RESEARCH_CAP_OPTION, default=None,
                    help="RESEARCH VARIANT of --independent-v1: risk-adding sends per "
                         "window, exactly one of 12, 20, 30 (absent: the mode's 4). "
                         "Pinned in both grant documents; changes no dollar limit")
    ap.add_argument(RESEARCH_RETAIN_OPTION, default=None,
                    help="RESEARCH VARIANT of --independent-v1: the 50%% retention rule "
                         "applies only once the best locked worst case has reached this "
                         "many USD, exactly one of 0.05, 0.10 (absent: from any positive "
                         "one). Pinned in both grant documents; the modeled downside is "
                         "unchanged")
    ap.add_argument(INVENTORY_FIRST_OPTION, action="store_true",
                    help="the maker-only inventory-first package: needs "
                         "--stage %s, --window-starts, --maker-only and "
                         "--accumulation-all; excludes the two-sided "
                         "opening and every taker / other-mode option "
                         "(refused by name)" % SMALL_STAGE)
    a = ap.parse_args(argv)
    #: EXPLICIT WINDOW LIST. Absent: --t0 and --windows exactly as before.
    def _issued():
        return (_parse_t(a.issued) if a.issued
                else dt.datetime.now(UTC).replace(microsecond=0))

    listed = issued = None
    if a.window_starts is not None:
        if a.short_maker_review:
            raise SystemExit("--window-starts excludes --short-maker-review")
        issued = _issued()
        listed = window_list(a.window_starts, issued)
        if a.t0 is not None and _parse_t(a.t0) != listed[0]:
            raise SystemExit("WINDOW_LIST_FIRST_DIFFERS_FROM_T0: --t0 %s, "
                             "first listed %s" % (a.t0, _z(listed[0])))
        if a.windows is not None and a.windows != len(listed):
            raise SystemExit("WINDOW_LIST_COUNT_DIFFERS_FROM_WINDOWS: %d "
                             "listed, --windows %d"
                             % (len(listed), a.windows))
        a.t0, a.windows = _z(listed[0]), len(listed)
    if a.windows is None:
        a.windows = N_WINDOWS
    if a.short_maker_review and (
            a.windows != 3 or a.live_max_windows != "3" or not a.hard_expiry
            or not a.maker_only or a.selective_taker or a.stage or a.out_dir
            or a.accumulation or a.accumulation_all or a.winwin_phased != "2"
            or not a.two_sided_open or a.ww_open_taker_pair_cap is not None
            or a.mh_taker_pair_last_resort or a.taker_open_pair_cap is not None
            or a.maker_hybrid or a.mh_fallback or a.mh_completion or a.taker_open_h2):
        raise SystemExit("short review requires exactly three maker-only windows")
    if a.stage == INDEPENDENT_STAGE and not a.independent_v1:
        raise SystemExit("--stage 0.1 needs --independent-v1")
    if a.independent_v1 and not a.inventory_first:
        raise SystemExit("--independent-v1 needs --inventory-first")
    _r_cap, _r_act = independent_research(
        a.research_orders_per_window, a.research_retention_from,
        independent=a.independent_v1, orders_per_window=a.orders_per_window)
    if a.cycle_winwin_reentry is not None and not a.position_cycle:
        raise SystemExit("POSITION_CYCLE_PACKAGE_REFUSED:NEEDS:--position-cycle")
    if a.position_cycle:
        conflicts = inventory_first_option_conflicts(a, position_cycle=True)
        if conflicts:
            raise SystemExit("POSITION_CYCLE_PACKAGE_REFUSED:" + ",".join(conflicts))
    if a.inventory_first:
        _ifc = inventory_first_option_conflicts(a)
        if _ifc:
            raise SystemExit(INVENTORY_FIRST_REFUSAL + ":" + ",".join(_ifc))
        a.orders_per_window = inventory_first_order_cap(a.orders_per_window)
        if a.independent_v1 and a.orders_per_window != str(
                X.INDEPENDENT_BOUNDS["risk_sends_per_window"]):
            raise SystemExit("%s:--orders-per-window must be %d with --independent-v1 "
                             "(the mode is pinned with that value)"
                             % (INVENTORY_FIRST_REFUSAL,
                                X.INDEPENDENT_BOUNDS["risk_sends_per_window"]))
        if a.independent_v1 and _r_cap != X.INDEPENDENT_BOUNDS["risk_sends_per_window"]:
            # the explicit research cap, from its closed set only
            a.orders_per_window = str(_r_cap)
    set_stage(a.stage, a.windows, taker_allowance=not (
        a.inventory_first or (a.position_cycle and a.maker_only)))
    if a.two_sided_open and a.winwin_phased != "2":
        raise SystemExit("--two-sided-open needs --winwin-phased 2")
    _ww_vars = winwin_phased_vars(a.winwin_phased is not None,
                                  mode=int(a.winwin_phased or 1),
                                  profit_abc=a.profit_abc,
                                  profit_accum=a.profit_accum,
                                  selective_taker=a.selective_taker,
                                  hybrid=a.hybrid,
                                  two_sided_open=a.two_sided_open)
    _abc_vars = profit_abc_vars(a.profit_abc, a.profit_lock_retain,
                                a.profit_accum, a.profit_accum_upside_spend)
    _pl_vars = profit_lock_vars(a.profit_lock_retain)
    _pl_vars.update(profit_accum_vars(a.profit_accum, a.profit_lock_retain,
                                      a.profit_accum_upside_spend))
    _pl_vars.update(_abc_vars)
    _pl_vars.update(_ww_vars)
    if a.inventory_first:
        _pl_vars.update(inventory_first_vars(a.independent_v1, _r_act)
                        if _r_act != X.INDEPENDENT_RETAIN_FROM[0]
                        else inventory_first_vars(a.independent_v1))
    if a.position_cycle:
        seed = "L5_BTC5M_WINWIN_SEED_PARAMS"
        params = json.loads(_pl_vars[seed])
        # The existing cutoffs, stated: no new risk from 210 s, completion
        # parameter 295 s. The runner itself stops stepping at 270 s.
        params.update(retain_frac=0.5, last_add_s=X.CYCLE_ADD_STOP_S,
                      late_from_s=X.CYCLE_ADD_STOP_S,
                      complete_until_s=X.CYCLE_COMPLETE_UNTIL_S)
        _pl_vars.update({seed: json.dumps(params, sort_keys=True),
                         X.POSITION_CYCLE_ENV: "ON",
                         X.OPEN_PAIR_OR_SKIP_ENV: "ON",
                         X.OPEN_PAIR_PREVALIDATE_ENV: "ON",
                         X.PRESEND_REFRESH_ENV: "ON"})
        if a.cycle_winwin_reentry is not None:
            _pl_vars[X.CYCLE_REENTRY_ENV] = str(a.cycle_winwin_reentry)
    if a.accumulation_all:
        if a.accumulation:
            raise SystemExit("--accumulation and --accumulation-all are "
                             "exclusive")
        if a.selective_taker or a.accum_selection:
            raise SystemExit("--accumulation-all is maker-only and takes "
                             "no --selective-taker / --accum-selection")
        a.accumulation = True
    if a.accumulation:
        #: a size-aware stage states its own window count; the accumulation
        #: schedule then covers exactly the stage's windows (the lane's arm
        #: reads any schedule length)
        stage_n = (int(STAGE_TABLE["windows"]) if STAGE_TABLE is not None
                   else None)
        if a.windows not in (N_WINDOWS, ACCUM_WINDOWS) \
                and a.windows != stage_n:
            raise SystemExit("the accumulation package is %d or %d "
                             "windows" % (N_WINDOWS, ACCUM_WINDOWS))
        if not a.accum_selection and a.windows != stage_n:
            a.windows = ACCUM_WINDOWS
    elif STAGE_TABLE is not None:
        if a.windows != int(STAGE_TABLE["windows"]):
            raise SystemExit("--windows must equal the stage's %s"
                             % STAGE_TABLE["windows"])
    elif a.windows != N_WINDOWS and not a.short_maker_review:
        raise SystemExit("this package is fixed at %d windows" % N_WINDOWS)
    t0 = _parse_t(a.t0)
    if issued is None:
        issued = _issued()
    if issued >= t0:
        raise SystemExit("issue time must precede T0 (enter_armed refuses a "
                         "campaign whose first window has started)")
    pkg = build(t0, a.campaign_id, a.deployment, issued,
                n=a.windows, completion=not a.no_completion,
                accumulation=a.accumulation,
                selective_taker=a.selective_taker,
                loss_usd=a.campaign_loss_usd,
                maker_only=a.maker_only, recorder_url=a.recorder_url,
                window_loss_usd=a.window_loss_usd,
                accum_selection=a.accum_selection, hybrid=a.hybrid,
                accumulation_all=a.accumulation_all,
                dynamic_accum=a.dynamic_accum,
                dynamic_valuation=a.dynamic_valuation,
                exposure_usd=a.exposure_usd, daily_loss_usd=a.daily_loss_usd,
                unmatched_usd=a.unmatched_usd,
                orders_per_window=a.orders_per_window,
                max_submissions=a.max_submissions, max_replace=a.max_replace,
                stop_k=a.stop_consecutive_losses,
                stop_usd=a.stop_loss_per_window_usd,
                hard_expiry=a.hard_expiry,
                adaptive_completion=a.adaptive_completion,
                ac_budget_usd=a.ac_budget_usd,
                release_sha=a.release_sha,
                window_loss_usd_s1=a.window_loss_usd_s1,
                window_loss_usd_all=a.window_loss_usd_all,
                open_qty=a.open_qty,
                taker_open_pair_cap=a.taker_open_pair_cap,
                taker_open_max_loss_usd=a.taker_open_max_loss_usd,
                taker_open_h2=a.taker_open_h2,
                maker_hybrid=a.maker_hybrid, mh_ladder_mode=a.mh_ladder_mode,
                mh_fallback=a.mh_fallback, mh_completion=a.mh_completion,
                mh_last_resort=a.mh_taker_pair_last_resort,
                mh_ld_max_adds=a.mh_ld_max_adds,
                ww_open_taker_pair_cap=a.ww_open_taker_pair_cap,
                ww_open_taker_max_loss_usd=a.ww_open_taker_max_loss_usd,
                ww_open_taker_wait_s=a.ww_open_taker_wait_s,
                ww_open_taker_move_ticks=a.ww_open_taker_move_ticks,
                ww_completion_payoff=a.ww_completion_payoff,
                window_starts=listed)
    if a.position_cycle and pkg.get(X.WW_OPEN_TAKER_ENV) == "ON":
        pkg[X.TAKER_SLIPPAGE_TICKS_ENV] = "0"
        if pkg.get(X.WW_OPEN_TAKER_WAIT_ENV) == "0":
            pkg[X.RESV_GROSS_LOSS_SPLIT_ENV] = "ON"
            # Validate the entire first-check profile, including the owner
            # of placement, on the initial and merged stage checks.
            pkg.update(_pl_vars)
            pkg["L5_BTC5M_ACCUMULATION"] = "ALL"
            for key in X.FIRST_CHECK_DOCS:
                grant = json.loads(pkg[key])
                grant[X.FIRST_CHECK_FIELD] = X.FIRST_CHECK_POLICY
                grant[X.CYCLE_BOUNDS_FIELD] = dict(X.CYCLE_BOUNDS)
                if a.cycle_winwin_reentry is not None:
                    # the setting's own pin: N and the rule version, in both
                    grant[X.CYCLE_BOUNDS_FIELD].update({
                        X.CYCLE_REENTRY_BOUND_KEY: int(a.cycle_winwin_reentry),
                        X.CYCLE_REENTRY_RULE_KEY: X.CYCLE_REENTRY_RULE_VERSION})
                pkg[key] = json.dumps(grant, separators=(",", ":"))
            # The fleet already mirrors this value into its child. Direct
            # runners read CA.APPROVAL_ENV for their ceremony and orders.
            # One approval, including the same nonce, under both names.
            pkg[CA.APPROVAL_ENV] = pkg["L5_CAMPAIGN_APPROVAL_BTC5M"]
    if a.independent_v1:
        # The mode and its exact parameters, pinned in BOTH grant documents:
        # the approval is of INDEPENDENT_V1 with these values and of nothing
        # else (X.independent_grant_fault refuses any difference at arming).
        for key in X.FIRST_CHECK_DOCS:
            grant = json.loads(pkg[key])
            grant[X.INDEPENDENT_FIELD] = dict(X.independent_bounds(_r_cap, _r_act))
            pkg[key] = json.dumps(grant, separators=(",", ":"))
    bad = validate(pkg, t0=t0, deployment=a.deployment, issued=issued,
                   n=a.windows, accumulation=a.accumulation,
                   selective_taker=a.selective_taker,
                   loss_usd=a.campaign_loss_usd,
                   maker_only=a.maker_only, recorder_url=a.recorder_url,
                   window_loss_usd=a.window_loss_usd,
                   exposure_usd=a.exposure_usd,
                   daily_loss_usd=a.daily_loss_usd,
                   stop_k=a.stop_consecutive_losses,
                   stop_usd=a.stop_loss_per_window_usd,
                   window_starts=listed)
    bad += daily_headroom_failures(pkg, a.day_realized_usd,
                                   worst_case=a.daily_loss_usd is not None)
    if a.live_max_windows not in (None, "unset"):
        bad += window_count_failures(pkg, a.windows,
                                     live_env_max_windows=a.live_max_windows)
    _arm = arm_set(pkg, {
        "L5_BTC5M_CAMPAIGN": "ON",
        **({"L5_BTC5M_ACCUMULATION": "ALL" if a.accumulation_all
            else "ALTERNATE"} if a.accumulation else {}),
        **_pl_vars}, research_offline_listed=True)
    if X.INDEPENDENT_RESEARCH_OFFLINE_ENV in _arm:
        # the tool never writes the offline-simulation mark
        bad.append(("independent_research", X.INDEPENDENT_RESEARCH_OFFLINE_ENV,
                    "OFFLINE_MARK_IN_AN_ARM_SET"))
    if a.inventory_first:
        bad += inventory_first_failures(_arm)
    if a.independent_v1 and not independent_request_budget(_r_cap)["ok"]:
        bad.append(("independent_research", RESEARCH_CAP_OPTION,
                    "CLEAN_WINDOW_WRITE_REQUESTS_ABOVE_THE_TRANSPORT_BUDGET"))
    if a.position_cycle and _arm.get(X.POSITION_CYCLE_ENV) != "ON":
        bad.append(("position_cycle", X.POSITION_CYCLE_ENV, "MISSING_SELECTOR"))
    closeout = closeout_set()
    if a.position_cycle and _arm.get(X.WW_OPEN_TAKER_WAIT_ENV) != "0":
        closeout[X.POSITION_CYCLE_ENV] = ""
        if _arm.get(X.WW_OPEN_TAKER_ENV) == "ON":
            for key in (X.WW_OPEN_TAKER_ENV, X.WW_OPEN_TAKER_CAP_ENV, X.WW_OPEN_TAKER_LOSS_ENV,
                        X.WW_OPEN_TAKER_WAIT_ENV, X.WW_OPEN_TAKER_MOVE_ENV, X.TAKER_SLIPPAGE_TICKS_ENV):
                closeout[key] = ""
    if a.cycle_winwin_reentry is not None:
        # Otherwise a later package without the rule is refused on its bounds.
        closeout[X.CYCLE_REENTRY_ENV] = ""
    #: INDEPENDENT ACCUMULATION V1: the close-out set stays the static disarm
    #: (it is applied without any readback, so it must be safe on a service
    #: whose documents belong to another campaign). What this package set is
    #: retired afterwards by `independent_retirement`, which checks ownership
    #: and blanks all of it or nothing.
    _own_rec = (independent_ownership_record(a.campaign_id, _arm)
                if a.independent_v1 else None)
    out_doc = {
        "campaign_id": a.campaign_id, "t0_utc": _z(t0), "windows": a.windows,
        **({"window_starts_utc": [_z(t) for t in listed],
            "windows_not_listed_utc": [
                _z(t0 + i * WINDOW) for i in range(
                    int((listed[-1] - t0) / WINDOW) + 1)
                if t0 + i * WINDOW not in listed]}
           if listed is not None else {}),
        **({"overlap": {"package_carries_%s" % CAMPAIGN_OVERLAP_ENV: False,
                        "note": OVERLAP_NOTE}}
           if small_stage_selected() else {}),
        **({"stage": STAGE_TABLE, "approval_summary": approval_summary(
            pkg, position_cycle=a.position_cycle,
            **({"independent": True} if a.independent_v1 else {}))}
           if STAGE_TABLE is not None else {}),
        **({"independent_accumulation": {
            "pinned_in": list(X.FIRST_CHECK_DOCS), "field": X.INDEPENDENT_FIELD,
            "bounds": dict(X.independent_bounds(_r_cap, _r_act)),
            **({"research": {
                "variant": X.independent_bounds(_r_cap, _r_act)["research_variant"],
                "label": "RESEARCH VARIANT -- not the default package; offline comparison only",
                "armable": False,
                "runtime_refusal": X.INDEPENDENT_RESEARCH_OFFLINE_ONLY,
                "orders_per_window": _r_cap, "retention_from_usd": _r_act,
                "unchanged": "dollar limits (stage table), modeled downside, clips, one-sided "
                             "cap, cutoffs",
                "derived_per_window": independent_request_budget(_r_cap)}}
               if (_r_cap, _r_act) != (X.INDEPENDENT_WINDOW_CAPS[0],
                                       X.INDEPENDENT_RETAIN_FROM[0]) else {}),
            "retirement": {
                "function": "scripts.l5_btc5m_arming_package.independent_retirement",
                "blanks": [k for k in INDEPENDENT_RETIRE_KEYS if _arm.get(k)],
                "left_in_place": "dollar limits, expiry settings and the pre-send re-read "
                                 "(each only restricts)"}},
            "ownership": _own_rec}
           if a.independent_v1 else {}),
        "hard_expiry_utc": pkg[HX.HARD_EXPIRY_ENV],
        "hard_expiry_source": ("OWNER (--hard-expiry)" if a.hard_expiry
                               else "DERIVED FROM T0 -- NOT OWNER-CONFIRMED; "
                                    "pass --hard-expiry"),
        "campaign_document_sha256": PROBE.campaign_document_sha256(
            pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"]),
        "variables": pkg,
        "also": {
            "L5_BTC5M_CAMPAIGN": "ON",
            **({"L5_BTC5M_ACCUMULATION": "ALL" if a.accumulation_all
                else "ALTERNATE"}
               if a.accumulation else {}),
            **_pl_vars,
            **EXECUTOR_ARM_VARS,
            "PMUS_Q1_ARM": ("owner sets it equal to the existing "
                            "PMUS_Q1_SESSION_ID; never printed here"),
            "note": ("generated offline; arms nothing. Owner approval for "
                     "an exact SHA is required before any value is set."),
        },
        "arm_set": _arm,
        **({"inventory_first": {
            "effective": X.inventory_first_doc(_arm),
            "note": ("maker-only; the lane refuses at readiness, BY NAME, "
                     "any other-mode control still set on the service "
                     "(see `effective.not_honoured`): this tool reads no "
                     "service. Arming needs the owner's approval for an "
                     "exact SHA.")}} if a.inventory_first else {}),
        "closeout_set": closeout,
        "validation": {"ok": not bad, "failures": bad},
    }
    if a.position_cycle:
        out_doc["approval_summary"].extend([
            "Position cycle adds new risk until %d seconds, then only reduces inventory "
            "until the runner stops at %d seconds." % (X.CYCLE_ADD_STOP_S, X.CYCLE_RUNNER_STOP_S),
            "At most %s orders of any kind are sent per window, counted in time order; after "
            "them no order that adds new risk. Beyond them only verified gap-reducing orders, "
            "at most %d per window; at most %d re-sends after an unfilled cancellation; at most "
            "%d crossing order, which counts among them. Worst case %d orders sent per window."
            % (_arm[X.WINDOW_ORDER_CAP_ENV], X.CYCLE_REDUCING_SEND_BUDGET,
               X.CYCLE_UNFILLED_REPLACE_LIMIT,
               X.CYCLE_TAKER_SEND_LIMIT if _arm.get(X.WW_OPEN_TAKER_ENV) == "ON" else 0,
               int(_arm[X.WINDOW_ORDER_CAP_ENV]) + X.CYCLE_REDUCING_SEND_BUDGET),
            ("One opening recovery may cross on the first eligible check with no wait, "
             "including a fill discovered during cancellation. "
             "The deadline is 120 seconds. Slippage is fixed at zero ticks. "
             "The all-in pair cap is 1.15 and the loss limit is $0.04.")
            if _arm.get(X.WW_OPEN_TAKER_ENV) == "ON" else
            "All orders must be maker orders. Opening recovery cannot cross.",
        ])
        if _arm.get(X.WW_OPEN_TAKER_WAIT_ENV) == "0":
            out_doc["ownership"] = ownership_record(a.campaign_id, _arm)
            out_doc["approval_summary"].append(
                "Use only the stage limit of $0.08 per contract. No planner or numeric overrides. "
                "The partial-fill fee check can refuse a cross even when the whole order fits. "
                "The $0.04 limit applies to matched recovery. Unmatched inventory can lose more. "
                "Only the BTC5m service may use these grants. Disarm first. After reconciliation, "
                "use first_check_retirement with fresh matching settings and this package's "
                "ownership record to retire the exact grants.")
        if a.cycle_winwin_reentry is not None:
            out_doc["approval_summary"].extend([
                "SEPARATE OPT-IN RULE %s (%s=%s), rule version %d, pinned in both grant "
                "documents." % (X.CYCLE_REENTRY_POLICY, X.CYCLE_REENTRY_ENV,
                                a.cycle_winwin_reentry, X.CYCLE_REENTRY_RULE_VERSION),
                "Re-entries are new-risk orders sent after the fourth send: at most %s per "
                "window, each one maker order of %s contract, only from confirmed balanced "
                "inventory with nothing working and a fee-inclusive settlement floor above zero."
                % (a.cycle_winwin_reentry, X.CYCLE_REENTRY_QTY),
                "Each re-entry stakes at most half the confirmed fee-inclusive surplus and all "
                "re-entries at most $%s per window. No uncredited reward or rebate is counted."
                % X.CYCLE_REENTRY_WINDOW_USD,
                "Re-entries are taken from the %d sends after the fourth, not added: still at "
                "most %d orders per window, and at most %d new-risk maker orders per window. "
                "A filled re-entry is covered only by the existing maker complement of exactly "
                "its gap. No re-entry after a filled crossing order."
                % (X.CYCLE_REDUCING_SEND_BUDGET,
                   int(_arm[X.WINDOW_ORDER_CAP_ENV]) + X.CYCLE_REDUCING_SEND_BUDGET,
                   X.CYCLE_REENTRY_NEW_RISK_SENDS),
                "Scripted gain about $0.001 per paired window (simulated fills, zero maker "
                "fee). This is no evidence of profit; stranded openings are not changed.",
                "WHAT THE ADMISSION RESULT DOES NOT SHOW. The six admission grades count "
                "orders, not size: they are met with orders of %s contract, at most %s "
                "contract added per side to a 0.50 position in a window. They are not evidence "
                "that accumulation works and not evidence of profit."
                % (X.CYCLE_REENTRY_QTY, 2 * X.CYCLE_REENTRY_QTY),
                "The rule can send only when both opening maker orders fill, or when the "
                "crossing order does not fill and a maker re-send does. After a filled crossing "
                "order the rule sends nothing (scripted: that window ends near -$0.025). The "
                "scripted run in which it follows a recovery relies on a crossing order priced "
                "at the ask that the simulated venue did not fill.",
                "Break-even pairing rate about 96% with or without the rule (scripted: "
                "+$0.0100 paired without it, at best +$0.0111 with it, -$0.24 to -$0.34 "
                "when one side strands).",
                "The floor counts the commission of every filled maker order of the window as "
                "stated by a terminal venue read. While one is not stated no re-entry is sent "
                "(REENTRY_FEE_UNVERIFIED); if the venue never states one, the rule never "
                "sends. A commission stated or raised after a re-entry is not covered beyond "
                "the retained half of the floor. Confirm the venue's maker commission, when it "
                "is stated and its minimum order size before any live use.",
                "A re-entry is sent only while one re-send of an unfilled cancelled order "
                "is left for its cover (limit %d per window)." % X.CYCLE_UNFILLED_REPLACE_LIMIT,
                "AFTER THIS PACKAGE: apply closeout_set or first_check_retirement (both blank "
                "%s) before any later package. Left set, a later package without this rule "
                "refuses to arm with %s:FIRST_CHECK_BOUNDS."
                % (X.CYCLE_REENTRY_ENV, X.POSITION_CYCLE_INVALID),
            ])
    if a.short_maker_review:
        print(json.dumps({k: out_doc[k] for k in (
            "t0_utc", "windows", "hard_expiry_utc", "validation")}))
        return 0 if not bad else 2
    print(json.dumps(out_doc, indent=2))
    if a.out_dir:
        os.makedirs(a.out_dir, exist_ok=True)
        with open(os.path.join(a.out_dir, "package.json"), "w") as fh:
            json.dump(out_doc, fh, indent=2)
            fh.write("\n")
        if STAGE_TABLE is not None:
            with open(os.path.join(a.out_dir, "SUMMARY.md"), "w") as fh:
                fh.write("# BTC5m size-aware stage %s: approval summary\n\n"
                         % STAGE_TABLE["stage"])
                fh.write("Generated offline by scripts/l5_btc5m_arming_package.py "
                         "--stage %s. Synthetic campaign id; no account data; "
                         "nothing approved or armed.\n\n```\n" % a.stage)
                fh.write("\n".join(out_doc["approval_summary"]) + "\n```\n\n")
                fh.write("Validation: %s\n" % ("OK" if not bad else bad))
    return 0 if not bad else 2


if __name__ == "__main__":
    raise SystemExit(main())
