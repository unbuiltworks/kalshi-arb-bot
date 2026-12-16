"""BEHAVIOUR PROBE, EV UNPROVEN -- one named BTC5m window, by its own approval.

WHAT THIS IS. The Bonereaper-style two-sided mode (issue #247) cannot place
an order through the normal economic gate: the entry-EV gate needs a
conditional-on-fill pair rate of at least 0.751, the best figure anyone has
measured is 0.697, and it belongs to a wallet that lost money. That refusal
is the gate working. The owner nevertheless wants venue-confirmed evidence of
how the mode EXECUTES on PMUS -- fills, requotes, reconciliation -- and has
asked for a way to buy that evidence with a small, bounded, expected loss,
WITHOUT inventing a rate to get through the gate.

This module is that way, and only that. For ONE named window it lets a leg be
admitted when the entry-EV gate refused it SOLELY because no rate is set, and
it substitutes the hard worst-case window-loss ceiling
(`Params.straddle_max_window_loss_usd`) for the missing economics.

WHAT IT IS NOT.

  * NOT an authorization to trade. It does not arm anything. The owner's arm
    token, the campaign approval document, both shared halts, the account
    loss state, the watchdog, the cash and exposure caps, the order limit,
    post-only, exact-id cancellation and reconciliation are all the existing
    ones, all still required, and none is read or changed here.
  * NOT a way round a NEGATIVE verdict. If ANY entry-EV rate is set the probe
    refuses outright. A gate that was given numbers and said no stays no;
    this covers only "nobody has measured this", stated as such.
  * NOT reusable. The document names one market slug and one five-minute
    window and expires at that window's end by construction -- a longer
    expiry is refused, not shortened.
  * NOT part of the profitable-trading path. The controller carries one inert
    field for it; with no document in the environment nothing here runs and
    behaviour is byte-identical.

EVERYTHING HERE IS A READ. No transport, no writes, no variables set.

FAIL CLOSED. Every check must pass. An absent field, an unknown field, an
unreadable value and a contradiction are all refusals with a name. There is
no override argument and no severity ladder.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from decimal import Decimal as D, InvalidOperation
from typing import Any, Dict, Mapping, Optional

#: the campaign class, and the token the controller looks for. It reads as
#: what it is so it cannot be set by someone who thinks it is a feature flag.
CLASS = "BEHAVIOUR_PROBE_EV_UNPROVEN"

#: the owner's document, as JSON. Absent means the probe does not exist.
DOC_ENV = "L5_BTC5M_BEHAVIOUR_PROBE"

#: must appear VERBATIM in the document. The owner states the economics in
#: their own approval; the code does not state it for them.
ACKNOWLEDGEMENT = ("ENTRY EV IS UNPROVEN. NO PAIRING RATE HAS BEEN MEASURED "
                   "OR IS ASSERTED. THIS WINDOW IS EXPECTED TO LOSE MONEY, "
                   "UP TO max_window_loss_usd.")

#: CODE CEILINGS. A document may ask for less, never more.
MAX_WINDOW_LOSS_USD = D("0.45")
WINDOW_S = 300
#: a document issued longer ago than this is stale even if its window is
#: still ahead, so a forgotten variable cannot authorize a later day.
MAX_DOC_AGE_S = 6 * 3600
#: the watchdog latches the ACCOUNT-WIDE halt on any order older than 300s
#: (`l5_watchdog.DEFAULT_MAX_ORDER_AGE_S`). The runner steps every 5s, so a
#: leg withdrawn at this age is gone by about 245s -- a 55s margin instead of
#: the ~2s a leg resting from the open to the close would have.
MAX_LEG_AGE_S = 240.0

#: the entry-EV gate's three rate variables, by NAME. Spelled here because
#: this module may not import the executor; a test holds them equal to
#: `l5_btc5m_execution`'s. See `evaluate`.
RATE_ENVS = ("L5_BTC5M_STRADDLE_P_PAIR_NATURAL",
             "L5_BTC5M_STRADDLE_P_COMPLETE",
             "L5_BTC5M_STRADDLE_P_LONE_WIN")

#: The 5-minute runner's series; `L5_ASSET_SPEC` unset => btc5m, i.e. the
#: historical "cpc-btc-updown-5m-" pattern exactly.
from src import l5_asset_spec as ASPEC  # noqa: E402
SPEC = ASPEC.selected("btc5m")
SERIES_PREFIX = SPEC.market_prefix
_SLUG = re.compile("^" + re.escape(SERIES_PREFIX)
                   + r"(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})z$")
_WINDOW_MIN = int(SPEC.window_s) // 60

FIELDS = ("class", "acknowledgement", "entry_ev", "market",
          "window_start_utc", "expires_utc", "issued_utc",
          "max_window_loss_usd", "nonce")

UTC = dt.timezone.utc


def _no(reason: str, **kw: Any) -> Dict[str, Any]:
    return dict(kw, ok=False, reason=reason, present=True)


def _dec(v: Any) -> Optional[D]:
    try:
        d = None if v is None or isinstance(v, bool) else D(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d is not None and d.is_finite() else None


def _when(raw: Any) -> Optional[dt.datetime]:
    """ISO-8601 with an explicit offset or Z. A naive time is unreadable."""
    try:
        got = dt.datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if got.tzinfo is None:
        return None
    return got.astimezone(UTC)


def slug_window_start(market: Any) -> Optional[dt.datetime]:
    """The five-minute window a BTC5m slug names, or None."""
    m = _SLUG.match(str(market or ""))
    if not m:
        return None
    y, mo, d, h, mi = (int(x) for x in m.groups())
    try:
        got = dt.datetime(y, mo, d, h, mi, tzinfo=UTC)
    except ValueError:
        return None
    return got if mi % _WINDOW_MIN == 0 else None


def read_document(market: Any, now: dt.datetime,
                  env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Is there a valid probe document for THIS market at THIS instant?

    `{"present": False}` when the variable is absent or empty -- the normal
    case, and the only one in which nothing about a step changes.
    """
    env = os.environ if env is None else env
    raw = (env.get(DOC_ENV) or "").strip()
    if not raw:
        return {"ok": False, "present": False, "reason": None}
    try:
        doc = json.loads(raw)
    except (ValueError, TypeError):
        return _no("PROBE_DOCUMENT_UNREADABLE")
    if not isinstance(doc, dict):
        return _no("PROBE_DOCUMENT_UNREADABLE")
    missing = [k for k in FIELDS if k not in doc]
    if missing:
        return _no("PROBE_FIELD_MISSING", fields=missing)
    extra = sorted(k for k in doc if k not in FIELDS)
    if extra:
        #: an unknown field is a field somebody expected to mean something
        return _no("PROBE_FIELD_UNKNOWN", fields=extra)
    if doc["class"] != CLASS:
        return _no("PROBE_CLASS_MISMATCH")
    if doc["acknowledgement"] != ACKNOWLEDGEMENT:
        return _no("PROBE_NOT_ACKNOWLEDGED")
    if doc["entry_ev"] != "UNPROVEN":
        return _no("PROBE_EV_NOT_STATED_UNPROVEN")
    if not isinstance(doc["nonce"], str) or len(doc["nonce"].strip()) < 8:
        return _no("PROBE_NONCE_UNREADABLE")

    slug = doc["market"]
    start = slug_window_start(slug)
    if start is None:
        return _no("PROBE_MARKET_NOT_A_BTC5M_WINDOW")
    if str(market or "") != slug:
        #: ONE NAMED WINDOW. Any other market is simply not covered.
        return _no("PROBE_OTHER_MARKET", covers=slug)
    w0, exp, iss = (_when(doc["window_start_utc"]), _when(doc["expires_utc"]),
                    _when(doc["issued_utc"]))
    if w0 is None or exp is None or iss is None:
        return _no("PROBE_TIME_UNREADABLE")
    if w0 != start:
        return _no("PROBE_WINDOW_DOES_NOT_MATCH_MARKET")
    if exp != start + dt.timedelta(seconds=WINDOW_S):
        #: refused, not clamped: a longer expiry is a different approval
        return _no("PROBE_EXPIRY_NOT_THE_WINDOW_END")
    if now.tzinfo is None:
        return _no("PROBE_CLOCK_UNREADABLE")
    now = now.astimezone(UTC)
    if iss > now:
        return _no("PROBE_ISSUED_IN_THE_FUTURE")
    if (now - iss).total_seconds() > MAX_DOC_AGE_S:
        return _no("PROBE_DOCUMENT_STALE")
    if iss >= exp:
        return _no("PROBE_ISSUED_AFTER_ITS_WINDOW")
    if now < start:
        return _no("PROBE_WINDOW_NOT_OPEN")
    if now >= exp:
        return _no("PROBE_EXPIRED")

    cap = _dec(doc["max_window_loss_usd"])
    if cap is None or cap <= 0:
        return _no("PROBE_LOSS_CEILING_UNREADABLE")
    if cap > MAX_WINDOW_LOSS_USD:
        #: refused, not clamped: the owner approved a number, and silently
        #: running a different one is not honouring the approval
        return _no("PROBE_LOSS_CEILING_ABOVE_CODE_MAXIMUM",
                   asked=str(cap), maximum=str(MAX_WINDOW_LOSS_USD))
    return {"ok": True, "present": True, "reason": None, "class": CLASS,
            "market": slug, "max_window_loss_usd": cap,
            "expires_utc": exp.isoformat()}


# ------------------------------------------------- the campaign document
#
# WHY IT EXISTS (owner decision 2026-11-21). The one-window document needs
# a redeploy before every window, so consecutive windows cannot be measured
# at all: the fastest it allows is every other market. The owner asked for a
# bounded two-hour measurement of the SAME behaviour.
#
# WHAT IT IS. A SECOND document, in its own variable, that names EVERY
# window it covers by its exact slug. It is not a duration and not a series:
# a window that is not in the list is not covered, exactly as before.
#
# WHAT STAYS TRUE.
#   * It grants nothing. Arming, the campaign approval (which must itself
#     enumerate the same windows), the envelope, both halts, the account
#     loss state, the caps, post-only and reconciliation are the existing
#     ones and are not read or changed here.
#   * Every rule of the one-window document that is not about there being
#     one window still applies: the class, a verbatim acknowledgement, EV
#     stated UNPROVEN, no rate set, the per-window loss ceiling under the
#     code maximum, a document no older than six hours.
#   * Bounded in code: at most MAX_CAMPAIGN_WINDOWS windows, all inside
#     MAX_CAMPAIGN_SPAN_S from the first one's start, expiring at the last
#     one's end -- a longer expiry is refused, not shortened.
#   * It REQUIRES the code-enforced cumulative loss halt
#     (L5_BTC5M_CAMPAIGN_LOSS_HALT) to be set, readable, and no looser than
#     this document's own `max_campaign_loss_usd`, which is itself capped.
#   * With both documents set, NEITHER is honoured.
CAMPAIGN_CLASS = "BEHAVIOUR_PROBE_CAMPAIGN_EV_UNPROVEN"
CAMPAIGN_DOC_ENV = "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"
CAMPAIGN_ACKNOWLEDGEMENT = (
    "ENTRY EV IS UNPROVEN. NO PAIRING RATE HAS BEEN MEASURED OR IS "
    "ASSERTED. EVERY LISTED WINDOW IS EXPECTED TO LOSE MONEY, UP TO "
    "max_window_loss_usd EACH AND max_campaign_loss_usd IN TOTAL.")
MAX_CAMPAIGN_WINDOWS = 24
MAX_CAMPAIGN_SPAN_S = 2 * 3600
#: owner decision 2026-11-21: raised from 0.60 so a 24-window campaign is not
#: stopped by its own ceiling part-way (observed loss 0.02-0.03 a window)
#: LARGER PACKAGE (owner #251, 2026-12-10, LARGER_PACKAGE.md): raised
#: 1.50 -> 2.00 for the $2 campaign-loss development package. Still a hard
#: ceiling; the document, the code-enforced loss halt (<= this document)
#: and the arming package's own ceiling (2.00) all bind as before.
MAX_CAMPAIGN_LOSS_USD = D("2.00")
#: the CAMPAIGN document's per-window ceiling (the single-window document
#: keeps MAX_WINDOW_LOSS_USD = 0.45). 0.50 for the larger package; the lane
#: ceiling (L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD) must equal the document.
CAMPAIGN_MAX_WINDOW_LOSS_USD = D("0.50")
#: named here because this module may not import the executor; a test holds
#: it equal to `l5_btc5m_execution.CAMPAIGN_LOSS_HALT_ENV`.
LOSS_HALT_ENV = "L5_BTC5M_CAMPAIGN_LOSS_HALT"
CAMPAIGN_FIELDS = ("class", "acknowledgement", "entry_ev", "markets",
                   "issued_utc", "expires_utc", "max_window_loss_usd",
                   "max_campaign_loss_usd", "nonce")
#: THE ONE OPTIONAL CAMPAIGN FIELD: a research authorization, by the owner,
#: for the EXISTING payoff-aware completion logic to run inside the probe.
#: Absent, the probe is exactly what it was: one behaviour, no completion,
#: no crossing. Present, it must be spelled exactly, and `preconditions`
#: then admits completion ONLY on a pair-cost limit in force at or under
#: COMPLETION_MAX_PAIR_COST, and a completion-only cross ONLY because the
#: adapter's own three taker gates stay in force. A taker ENTRY, the late
#: favourite, inventory ranking, inventory repricing and every EV rate are
#: refused exactly as before. It moves no limit: the window and campaign
#: loss ceilings, the side, unmatched, exposure and account caps all bind
#: unchanged, and it arms nothing.
CAMPAIGN_OPTIONAL_FIELDS = ("completion", "accumulation", "max_window_loss_usd_s1",
                            "max_window_loss_usd_all", "size_stage_limits")
#: THE FIFTH OPTIONAL CAMPAIGN FIELD (`size_stage_limits`, l5_btc5m_stage_limits.DOC_FIELD): the owner's
#: stage table. Present and EQUAL to L5_BTC5M_STAGE_LIMITS, the window / campaign loss ceilings of THIS
#: document are the stage's values; absent, or differing, or with the env unset: today's constants exactly.
#: THE FOURTH OPTIONAL CAMPAIGN FIELD: the per-window loss ceiling approved for EVERY window while the
#: all-window limit profile is in force (SIZE A/B off, valid L5_BTC5M_SIZE_ALL_LIMITS). Same rule and the
#: SAME code ceiling as the S1 field (CAMPAIGN_MAX_WINDOW_LOSS_USD_S1); it is its own field so a document
#: approved for S1 windows is never read as approving every window. Absent: max_window_loss_usd, as before.
ALL_WINDOW_LOSS_FIELD = "max_window_loss_usd_all"
#: THE THIRD OPTIONAL CAMPAIGN FIELD (owner option (b), 2026-12-14): the
#: per-window loss ceiling approved for SIZE A/B arm-S1 windows only
#: (L5_BTC5M_SIZE_ALTERNATE=ON, S1 arm, valid L5_BTC5M_SIZE_S1_LIMITS). A
#: decimal string, >= max_window_loss_usd and <= CAMPAIGN_MAX_WINDOW_LOSS_USD_S1.
#: Absent: every window is judged against max_window_loss_usd, exactly as
#: before. S0 windows and flag-off lanes always use max_window_loss_usd.
S1_WINDOW_LOSS_FIELD = "max_window_loss_usd_s1"
CAMPAIGN_MAX_WINDOW_LOSS_USD_S1 = D("0.80")
#: THE SECOND OPTIONAL CAMPAIGN FIELD (owner #251 7541577569): the
#: campaign's listed windows alternate, in list order, BASELINE (index 0,
#: 2, ...) and ACCUMULATION (index 1, 3, ...). It moves no limit and arms
#: nothing; it only selects, per window, whether the executor runs the
#: controller's accumulation step (`accumulation_arm`). It is read only
#: while L5_BTC5M_ACCUMULATION is exactly ALTERNATE.
ACCUMULATION_SCHEDULE = "ALTERNATE_BASELINE_FIRST"
ACCUMULATION_ENV = "L5_BTC5M_ACCUMULATION"
#: THE SECOND EXACT MODE (owner #251, 24 consecutive windows with dynamic
#: accumulation ON): L5_BTC5M_ACCUMULATION exactly ALL with the document
#: carrying `accumulation: ALL_WINDOWS` -> every listed market (probe ok,
#: document hash matches) is ACCUMULATION. Any mode/document mismatch ->
#: BASELINE (fail closed). Moves no limit and arms nothing.
ACCUMULATION_SCHEDULE_ALL = "ALL_WINDOWS"
ACCUMULATION_MODE_ALL = "ALL"
#: env mode -> the only document schedule it accepts
ACCUMULATION_MODES = {"ALTERNATE": ACCUMULATION_SCHEDULE,
                      ACCUMULATION_MODE_ALL: ACCUMULATION_SCHEDULE_ALL}
#: the sha256 the owner approved, of `campaign_document_sha256(doc)`. Set by
#: name from the generated package; unset or different -> BASELINE.
ACCUMULATION_DOC_SHA256_ENV = "L5_BTC5M_ACCUMULATION_DOC_SHA256"


def campaign_document_sha256(raw: str) -> str:
    """ONE canonical hash for the campaign document, used by the generator
    and by `accumulation_arm`: sha256 of the parsed JSON re-serialised with
    sorted keys and no whitespace. Raises on unreadable JSON."""
    import hashlib
    canon = json.dumps(json.loads(raw), sort_keys=True,
                       separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canon.encode("ascii")).hexdigest()
COMPLETION_PAYOFF_AWARE = "PAYOFF_AWARE_BOUNDED"
#: spring discipline: a completed pair costs no more than this
COMPLETION_MAX_PAIR_COST = D("0.96")


def campaign_configured(env: Optional[Mapping[str, str]] = None) -> bool:
    """Is a campaign document SET (valid or not)? Callers that tighten a
    check for a campaign key on this, so an invalid document still gets the
    tighter check rather than none."""
    env = os.environ if env is None else env
    return bool((env.get(CAMPAIGN_DOC_ENV) or "").strip())


def read_campaign_document(market: Any, now: dt.datetime,
                           env: Optional[Mapping[str, str]] = None
                           ) -> Dict[str, Any]:
    """Is there a valid CAMPAIGN document covering THIS market NOW?"""
    env = os.environ if env is None else env
    raw = (env.get(CAMPAIGN_DOC_ENV) or "").strip()
    if not raw:
        return {"ok": False, "present": False, "reason": None}
    try:
        doc = json.loads(raw)
    except (ValueError, TypeError):
        return _no("PROBE_DOCUMENT_UNREADABLE")
    if not isinstance(doc, dict):
        return _no("PROBE_DOCUMENT_UNREADABLE")
    missing = [k for k in CAMPAIGN_FIELDS if k not in doc]
    if missing:
        return _no("PROBE_FIELD_MISSING", fields=missing)
    extra = sorted(k for k in doc if k not in CAMPAIGN_FIELDS
                   and k not in CAMPAIGN_OPTIONAL_FIELDS)
    if extra:
        return _no("PROBE_FIELD_UNKNOWN", fields=extra)
    completion = doc.get("completion")
    if "completion" in doc and completion != COMPLETION_PAYOFF_AWARE:
        return _no("PROBE_COMPLETION_SCOPE_UNKNOWN")
    if "accumulation" in doc and doc["accumulation"] not in (
            ACCUMULATION_SCHEDULE, ACCUMULATION_SCHEDULE_ALL):
        return _no("PROBE_ACCUMULATION_SCHEDULE_UNKNOWN")
    if doc["class"] != CAMPAIGN_CLASS:
        return _no("PROBE_CLASS_MISMATCH")
    if doc["acknowledgement"] != CAMPAIGN_ACKNOWLEDGEMENT:
        return _no("PROBE_NOT_ACKNOWLEDGED")
    if doc["entry_ev"] != "UNPROVEN":
        return _no("PROBE_EV_NOT_STATED_UNPROVEN")
    if not isinstance(doc["nonce"], str) or len(doc["nonce"].strip()) < 8:
        return _no("PROBE_NONCE_UNREADABLE")
    slugs = doc["markets"]
    if not isinstance(slugs, list) or not slugs \
            or not all(isinstance(x, str) for x in slugs):
        return _no("PROBE_MARKETS_UNREADABLE")
    if len(slugs) > MAX_CAMPAIGN_WINDOWS:
        return _no("PROBE_TOO_MANY_WINDOWS", count=len(slugs),
                   maximum=MAX_CAMPAIGN_WINDOWS)
    starts = [slug_window_start(x) for x in slugs]
    if any(x is None for x in starts):
        return _no("PROBE_MARKET_NOT_A_BTC5M_WINDOW")
    if any(b <= a for a, b in zip(starts, starts[1:])):
        #: strictly ascending: no repeat, and the list reads as a schedule
        return _no("PROBE_MARKETS_NOT_ASCENDING")
    first, last_end = starts[0], starts[-1] + dt.timedelta(seconds=WINDOW_S)
    if (last_end - first).total_seconds() > MAX_CAMPAIGN_SPAN_S:
        return _no("PROBE_CAMPAIGN_TOO_LONG",
                   span_s=(last_end - first).total_seconds(),
                   maximum=MAX_CAMPAIGN_SPAN_S)
    exp, iss = _when(doc["expires_utc"]), _when(doc["issued_utc"])
    if exp is None or iss is None:
        return _no("PROBE_TIME_UNREADABLE")
    if exp != last_end:
        return _no("PROBE_EXPIRY_NOT_THE_LAST_WINDOW_END")
    if now.tzinfo is None:
        return _no("PROBE_CLOCK_UNREADABLE")
    now = now.astimezone(UTC)
    if iss > now:
        return _no("PROBE_ISSUED_IN_THE_FUTURE")
    if (now - iss).total_seconds() > MAX_DOC_AGE_S:
        return _no("PROBE_DOCUMENT_STALE")
    if iss >= first + dt.timedelta(seconds=WINDOW_S):
        #: issued before the campaign's first window has ended: a document
        #: cannot be written to cover windows after the fact
        return _no("PROBE_ISSUED_AFTER_ITS_FIRST_WINDOW")
    from src import l5_btc5m_stage_limits as _STAGE
    if _STAGE.DOC_FIELD in doc and _STAGE.parse(doc[_STAGE.DOC_FIELD]) is None:
        return _no("PROBE_STAGE_LIMITS_UNREADABLE")
    _wl_max = _STAGE.ceiling("window_loss_usd", CAMPAIGN_MAX_WINDOW_LOSS_USD, doc=doc, env=env)
    _wl_max_s1 = _STAGE.ceiling("window_loss_usd", CAMPAIGN_MAX_WINDOW_LOSS_USD_S1, doc=doc, env=env)
    _cl_max = _STAGE.ceiling("campaign_loss_usd", MAX_CAMPAIGN_LOSS_USD, doc=doc, env=env)
    cap = _dec(doc["max_window_loss_usd"])
    if cap is None or cap <= 0:
        return _no("PROBE_LOSS_CEILING_UNREADABLE")
    if cap > _wl_max:
        return _no("PROBE_LOSS_CEILING_ABOVE_CODE_MAXIMUM",
                   asked=str(cap), maximum=str(_wl_max))
    cap_s1 = None
    if S1_WINDOW_LOSS_FIELD in doc:
        _r = doc[S1_WINDOW_LOSS_FIELD]
        cap_s1 = _dec(_r) if isinstance(_r, str) else None
        if cap_s1 is None or not cap_s1.is_finite() or cap_s1 < cap \
                or cap_s1 > _wl_max_s1:
            return _no("PROBE_S1_LOSS_CEILING_INVALID",
                       maximum=str(_wl_max_s1))
    cap_all = None
    if ALL_WINDOW_LOSS_FIELD in doc:
        _r = doc[ALL_WINDOW_LOSS_FIELD]
        cap_all = _dec(_r) if isinstance(_r, str) else None
        if cap_all is None or not cap_all.is_finite() or cap_all < cap \
                or cap_all > _wl_max_s1 or cap_s1 is not None:
            return _no("PROBE_ALL_LOSS_CEILING_INVALID",
                       maximum=str(_wl_max_s1))
    total = _dec(doc["max_campaign_loss_usd"])
    if total is None or total <= 0:
        return _no("PROBE_CAMPAIGN_LOSS_CEILING_UNREADABLE")
    if total > _cl_max:
        return _no("PROBE_CAMPAIGN_LOSS_CEILING_ABOVE_CODE_MAXIMUM",
                   asked=str(total), maximum=str(_cl_max))
    #: THE CUMULATIVE STOP MUST EXIST IN CODE, not only in this document.
    try:
        halt = json.loads((env.get(LOSS_HALT_ENV) or "").strip() or "null")
    except (ValueError, TypeError):
        halt = None
    hmax = _dec(halt.get("max_loss_usd")) if isinstance(halt, dict) else None
    if hmax is None or hmax <= 0:
        return _no("PROBE_CAMPAIGN_NEEDS_THE_LOSS_HALT", env=LOSS_HALT_ENV)
    if hmax > total:
        return _no("PROBE_CAMPAIGN_LOSS_HALT_LOOSER_THAN_APPROVED",
                   halt=str(hmax), approved=str(total))
    if str(market or "") not in slugs:
        return _no("PROBE_OTHER_MARKET", covers="%d listed windows"
                   % len(slugs))
    start = slug_window_start(market)
    end = start + dt.timedelta(seconds=WINDOW_S)
    if now < start:
        return _no("PROBE_WINDOW_NOT_OPEN")
    if now >= end:
        return _no("PROBE_EXPIRED")
    return {"ok": True, "present": True, "reason": None,
            "class": CAMPAIGN_CLASS, "market": str(market),
            "max_window_loss_usd": cap, "expires_utc": end.isoformat(),
            "campaign_windows": len(slugs),
            "campaign_expires_utc": last_end.isoformat(),
            "max_campaign_loss_usd": str(total),
            **({S1_WINDOW_LOSS_FIELD: cap_s1} if cap_s1 is not None else {}),
            **({ALL_WINDOW_LOSS_FIELD: cap_all} if cap_all is not None else {}),
            **({_STAGE.DOC_FIELD: doc[_STAGE.DOC_FIELD]} if _STAGE.DOC_FIELD in doc else {}),
            **({"completion": completion} if "completion" in doc else {})}


def _approved_window_loss(grant: Mapping[str, Any]) -> Any:
    """The document's window-loss ceiling for THIS window: the S1 field only
    in an S1 size-arm window whose S1 window-loss override is in force
    (flag ON, S1 arm, valid L5_BTC5M_SIZE_S1_LIMITS); otherwise, and on any
    doubt, max_window_loss_usd."""
    base = _dec(grant.get("max_window_loss_usd"))
    s1 = grant.get(S1_WINDOW_LOSS_FIELD)
    try:
        #: the ALL-WINDOW profile reads ONLY its own document field; the S1 field only an S1 window
        from src import l5_btc5m_winwin_seed as _WWS
        _prof = _WWS.size_limit_profile()
    except Exception:                                          # noqa: BLE001
        return base
    if _prof == "ALL":
        s1 = grant.get(ALL_WINDOW_LOSS_FIELD)
    elif _prof != "S1":
        return base
    if s1 is None:
        return base
    try:
        if _WWS.size_limit_override("window_loss_usd") is None:
            return base
        v = _dec(s1)
    except Exception:                                          # noqa: BLE001
        return base
    try:
        from src import l5_btc5m_stage_limits as _STAGE
        _mx = _STAGE.ceiling("window_loss_usd", CAMPAIGN_MAX_WINDOW_LOSS_USD_S1, doc=grant)
    except Exception:                                          # noqa: BLE001
        _mx = CAMPAIGN_MAX_WINDOW_LOSS_USD_S1
    if v is None or base is None or v < base or v > _mx:
        return base
    return v


def preconditions(params: Any, grant: Mapping[str, Any]) -> Optional[str]:
    """Why the effective configuration cannot run a probe, or None.

    Read off the SAME effective params the controller will be handed, so a
    clamped or defaulted value is judged as what it became.
    """
    def g(name: str, default: Any = None) -> Any:
        return getattr(params, name, default)

    if g("entry_mode") != "STRADDLE":
        return "PROBE_NEEDS_STRADDLE_MODE"
    if not g("straddle_book_relative", False):
        return "PROBE_NEEDS_BOOK_RELATIVE"
    if int(g("straddle_requote_ticks", 0) or 0) <= 0:
        return "PROBE_NEEDS_REQUOTE"
    #: THE LOSS CEILING IS MANDATORY, and it is the one in force that must
    #: sit inside the document's -- not merely one that was typed somewhere.
    cap = _dec(g("straddle_max_window_loss_usd"))
    if cap is None or cap <= 0:
        return "PROBE_NEEDS_WINDOW_LOSS_CEILING"
    if cap > _approved_window_loss(grant):
        return "PROBE_LOSS_CEILING_LOOSER_THAN_APPROVED"
    age = g("straddle_leg_max_age_s", 0) or 0
    try:
        age = float(age)
    except (TypeError, ValueError):
        return "PROBE_NEEDS_LEG_MAX_AGE"
    if not (0 < age <= MAX_LEG_AGE_S):
        return "PROBE_NEEDS_LEG_MAX_AGE"
    #: NO INVENTED RATES. A rate that is set means the gate was given a
    #: number; then the gate's answer stands and there is nothing to probe.
    for name in ("straddle_p_pair_natural", "straddle_p_complete",
                 "straddle_p_lone_win"):
        if g(name) is not None:
            return "PROBE_REFUSES_WHILE_AN_EV_RATE_IS_SET"
    #: ONE BEHAVIOUR. Nothing that takes liquidity, pays up to complete, or
    #: opens a second strategy inside the window.
    #: A taker ENTRY is never admitted, authorization or not.
    completion_ok = grant.get("completion") == COMPLETION_PAYOFF_AWARE
    if g("taker_allowed", False):
        return "PROBE_REFUSES_TAKER"
    #: the completion-only crossing grant needs the completion grant
    if g("taker_completion_only", False) and not completion_ok:
        return "PROBE_REFUSES_TAKER"
    if g("completion_cross_enabled", False) and not completion_ok:
        return "PROBE_REFUSES_TAKER"
    cpc = _dec(g("straddle_completion_pair_cost", 0))
    if cpc is None:
        return "PROBE_REFUSES_COMPLETION"
    if cpc != 0 or g("completion_cross_enabled", False):
        if not completion_ok:
            return "PROBE_REFUSES_COMPLETION"
        #: the pair-cost limits IN FORCE must sit inside spring discipline
        mcpc = _dec(g("straddle_max_completed_pair_cost"))
        if (cpc < 0 or mcpc is None or mcpc <= 0
                or mcpc > COMPLETION_MAX_PAIR_COST
                or cpc > COMPLETION_MAX_PAIR_COST):
            return "PROBE_COMPLETION_PAIR_COST_OUTSIDE_SCOPE"
    lf = _dec(g("late_favorite_window_s", 0))
    if lf is None or lf != 0:
        return "PROBE_REFUSES_LATE_FAVORITE"
    if g("inventory_ranking_enabled", False):
        return "PROBE_REFUSES_INVENTORY_RANKING"
    if int(g("straddle_reprice_ticks_per_clip", 0) or 0) != 0:
        return "PROBE_REFUSES_INVENTORY_REPRICING"
    return None


def evaluate(*, market: Any, now: dt.datetime, params: Any,
             env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """The one question the executor asks each step: may this step's legs be
    admitted under the probe? `ok` is True only when the document is valid
    for this market now AND the effective configuration satisfies every
    precondition. Never raises: an error here is a refusal."""
    try:
        doc = read_document(market, now, env)
        camp = read_campaign_document(market, now, env)
        if doc.get("present") and camp.get("present"):
            #: two approvals for one step is not an approval
            return _no("PROBE_TWO_DOCUMENTS_SET")
        if camp.get("present"):
            doc = camp
        if not doc.get("present"):
            return doc
        if not doc.get("ok"):
            return doc
        #: A RATE VARIABLE THAT IS SET AT ALL REFUSES, even one the gate is
        #: ignoring. Since the conditional-basis attestation was added, a
        #: rate without it reads as None in the effective params -- so a
        #: leftover number from an earlier campaign would pass the check in
        #: `preconditions` while still sitting in the environment. "No
        #: invented rates" is then a statement about the configuration the
        #: owner can see, not only about what the gate happened to read.
        _env = os.environ if env is None else env
        _set = [k for k in RATE_ENVS if (_env.get(k) or "").strip()]
        if _set:
            return _no("PROBE_REFUSES_WHILE_AN_EV_RATE_IS_SET",
                       market=doc["market"], variables=_set)
        why = preconditions(params, doc)
        if why is not None:
            return _no(why, market=doc["market"])
        return {"ok": True, "present": True, "reason": None,
                "class": doc.get("class", CLASS),
                "market": doc["market"],
                "max_window_loss_usd": str(doc["max_window_loss_usd"]),
                "expires_utc": doc["expires_utc"],
                **{k: doc[k] for k in ("campaign_windows",
                                       "campaign_expires_utc",
                                       "max_campaign_loss_usd",
                                       "completion") if k in doc},
                "label": ("entry EV unproven; legs are admitted on the "
                          "window loss ceiling, not on expected value. Not "
                          "an authorization: arming is unchanged.")}
    except Exception as exc:                                   # noqa: BLE001
        return _no("PROBE_EVALUATION_ERROR", error=type(exc).__name__)


def summary(state: Mapping[str, Any]) -> Dict[str, Any]:
    """Safe to log: never the nonce, never the document."""
    return {k: state.get(k) for k in ("present", "ok", "reason", "class",
                                      "market", "max_window_loss_usd",
                                      "expires_utc", "campaign_windows",
                                      "campaign_expires_utc",
                                      "max_campaign_loss_usd", "completion")
            if k in state}


def accumulation_arm(market: Any, probe: Any,
                     env: Optional[Mapping[str, str]] = None
                     ) -> Dict[str, Any]:
    """PRE-REGISTERED PER-WINDOW ARM for the accumulation campaign.

    OFF (no report, no change) unless L5_BTC5M_ACCUMULATION is exactly
    ALTERNATE. Then the arm is a pure function of the campaign document and
    the market: the market's index in the document's `markets` list, even
    -> BASELINE, odd -> ACCUMULATION, so the schedule alternates strictly
    and starts with baseline whatever the clock. `on` is True only when the
    document carries `accumulation: ALTERNATE_BASELINE_FIRST`, this step's
    probe verdict is ok for this market, and the index is odd. Anything
    else is BASELINE (fail closed: the experiment can only fall back to the
    unchanged lane). `document_sha256` is `campaign_document_sha256` of the
    document; it must equal L5_BTC5M_ACCUMULATION_DOC_SHA256, else
    BASELINE. The document is never logged. Never raises.

    L5_BTC5M_ACCUMULATION exactly ALL is the second mode: the document must
    carry `accumulation: ALL_WINDOWS` and every listed market (probe ok)
    is ACCUMULATION. A mode/document mismatch (ALL with ALTERNATE's
    schedule, or the reverse) is BASELINE."""
    env = os.environ if env is None else env
    mode = (env.get(ACCUMULATION_ENV) or "").strip()
    if mode not in ACCUMULATION_MODES:
        return {"mode": "OFF", "arm": None, "on": False}
    out: Dict[str, Any] = {"mode": mode, "arm": "BASELINE",
                           "on": False, "index": None,
                           "document_sha256": None, "why": None}
    try:
        raw = (env.get(CAMPAIGN_DOC_ENV) or "").strip()
        if not raw:
            out["why"] = "NO_CAMPAIGN_DOCUMENT"
            return out
        out["document_sha256"] = campaign_document_sha256(raw)
        want = (env.get(ACCUMULATION_DOC_SHA256_ENV) or "").strip().lower()
        if not want:
            out["why"] = "EXPECTED_HASH_NOT_SET"
            return out
        if want != out["document_sha256"]:
            out["why"] = "DOCUMENT_HASH_MISMATCH"
            return out
        doc = json.loads(raw)
        if not isinstance(doc, dict) \
                or doc.get("accumulation") != ACCUMULATION_MODES[mode]:
            out["why"] = "DOCUMENT_HAS_NO_ACCUMULATION_SCHEDULE"
            return out
        slugs = doc.get("markets")
        if not isinstance(slugs, list) or str(market) not in slugs:
            out["why"] = "MARKET_NOT_IN_CAMPAIGN"
            return out
        idx = slugs.index(str(market))
        out["index"] = idx
        out["windows"] = len(slugs)
        if not (isinstance(probe, Mapping) and probe.get("ok") is True
                and probe.get("market") == str(market)):
            out["why"] = "PROBE_NOT_OK"
            return out
        if mode == ACCUMULATION_MODE_ALL or idx % 2 == 1:
            out.update(arm="ACCUMULATION", on=True)
        return out
    except Exception as exc:                                   # noqa: BLE001
        out.update(arm="BASELINE", on=False,
                   why="ARM_ERROR:%s" % type(exc).__name__)
        return out
