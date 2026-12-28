"""BTC5m SIZE-AWARE STAGE LIMITS: configurable code ceilings, stated in the owner documents.

DEFAULT UNSET: NOTHING CHANGES. Every code ceiling this module is consulted for keeps today's constant
unless (a) `L5_BTC5M_STAGE_LIMITS` carries a complete, well-formed stage table AND (b) the owner document
the ceiling guards (behaviour-probe campaign document, campaign approval, persistent envelope, campaign
loss halt) itself carries the SAME table under the field `size_stage_limits`. Either half alone is inert:
an environment variable cannot widen a limit the approval does not state, and a document cannot widen a
limit the deployment does not configure. Malformed input on either side fails CLOSED to today's ceilings.

An opening quantity (L5_BTC5M_OPEN_QTY) never implies a limit: the stage names the contracts it is for and
the readiness rows refuse a quantity the stage does not name.

The stage table (STAGES) is the one in analysis/l5/btc5m/size_aware/LIMITS_BY_SIZE.md section 9: reference
opening B (dearer leg 0.80), i.e. unmatched = window loss = q x 0.80, gross exposure q x 0.96 (never below
today's module values 1.20 per side / 2.00 exposure), campaign loss = the whole stage's worst case,
daily = campaign loss + exposure, taker allowance 0.08 per contract stated as a DOLLAR figure. Nothing here
is approved, armed or applied: it is arithmetic the owner may approve, edit or refuse per stage.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, Optional

D = Decimal
ZERO = D("0")
CENT = D("0.01")

ENV = "L5_BTC5M_STAGE_LIMITS"
#: the field each owner document must carry (a copy of the stage table) before a ceiling moves
DOC_FIELD = "size_stage_limits"
#: the env var the behaviour-probe campaign document lives in (named here: this module imports no lane)
CAMPAIGN_DOC_ENV = "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"
#: the ceilings a stage states (all required, USD, decimal strings)
LIMIT_KEYS = ("unmatched_usd", "window_loss_usd", "side_usd", "exposure_usd",
              "campaign_loss_usd", "daily_loss_usd")
#: the recovery allowance (optional; both or neither): a DOLLAR cap, and the per-contract allowance it was
#: derived from. The dollar cap is what binds in code; the per-contract figure is an additional bound.
ALLOWANCE_KEYS = ("taker_allowance_usd", "taker_allowance_per_contract_usd")
META_KEYS = ("stage", "contracts", "windows")
#: SIZE-SCALED CONTROLLER (optional; absent = today's behaviour for that stage). Only the exact value
#: SCALING_OPEN_QTY is accepted. A stage carrying it, configured AND stated in the owner documents, with
#: L5_BTC5M_OPEN_QTY equal to its contracts, (a) gives the controller the stage's gross exposure ceiling in
#: place of Params.max_exposure_usd (never above the stage value), (b) scales the dynamic-accumulation clip
#: by the stage's contracts, and (c) holds the account loss room against the worst-case SETTLEMENT loss of
#: the window rather than its gross committed capital (see `scaled_stage`). Stages without it: unchanged.
SCALING_KEY = "scaling"
SCALING_OPEN_QTY = "OPEN_QTY"
OPTIONAL_KEYS = (SCALING_KEY,)
ALL_KEYS = META_KEYS + LIMIT_KEYS + ALLOWANCE_KEYS + OPTIONAL_KEYS
#: the opening quantity range the controller admits (l5_btc5m_winwin_seed.open_qty)
CONTRACTS_RANGE = (D("0.01"), D("20"))

#: reference opening B of LIMITS_BY_SIZE.md: dearer leg 0.80, other leg 0.16
REF_P_HI = D("0.80")
REF_P_LO = D("0.16")
#: today's module values the per-side / exposure stage figures never go below
TODAY_SIDE_USD = D("1.20")
TODAY_EXPOSURE_USD = D("2.00")
#: today's configured recovery allowance, per contract
ALLOWANCE_PER_CONTRACT_USD = D("0.08")


def _dec(x: Any) -> Optional[D]:
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = D(str(x).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return v if v.is_finite() else None


def _s(v: D) -> str:
    q = v.quantize(CENT) if v == v.quantize(CENT) else v
    s = str(q)
    return s[:-3] if s.endswith(".00") else s


def stage_table(contracts: Any, windows: int) -> Dict[str, str]:
    """The LIMITS_BY_SIZE.md section-9 table for `contracts` per side over `windows` windows (strings)."""
    q = _dec(contracts)
    if q is None or not CONTRACTS_RANGE[0] <= q <= CONTRACTS_RANGE[1] or q % CENT:
        raise ValueError("contracts out of range")
    if not isinstance(windows, int) or isinstance(windows, bool) or windows < 1:
        raise ValueError("windows must be a positive integer")
    unm = q * REF_P_HI
    side = max(q * REF_P_HI, TODAY_SIDE_USD)
    expo = max(q * (REF_P_HI + REF_P_LO), TODAY_EXPOSURE_USD)
    camp = unm * windows
    allow = q * ALLOWANCE_PER_CONTRACT_USD
    return {
        "stage": "%sx%d" % (_s(q), windows), "contracts": _s(q), "windows": str(windows),
        "unmatched_usd": _s(unm), "window_loss_usd": _s(unm), "side_usd": _s(side),
        "exposure_usd": _s(expo), "campaign_loss_usd": _s(camp), "daily_loss_usd": _s(camp + expo),
        "taker_allowance_usd": _s(allow),
        "taker_allowance_per_contract_usd": _s(ALLOWANCE_PER_CONTRACT_USD),
    }


#: the proposed stages (each its own owner approval): 1 x 6 windows, 5 x 6, 10 x 6, 20 x 2
def _capped(table: Dict[str, str], campaign_loss_usd: str) -> Dict[str, str]:
    """`table` with the campaign loss lowered to an owner-set cap (never raised) and the daily loss kept
    at campaign loss + exposure."""
    cap = D(campaign_loss_usd)
    if cap < D(table["window_loss_usd"]) or cap > D(table["campaign_loss_usd"]):
        raise ValueError("campaign cap outside [window loss, stage campaign loss]")
    out = dict(table)
    out["campaign_loss_usd"] = _s(cap)
    out["daily_loss_usd"] = _s(cap + D(table["exposure_usd"]))
    return out


#: stage 1 keeps the owner's $2 campaign loss limit (owner, 2026-12-17): the automatic campaign loss stop
#: ends the stage before 6 worst-case windows could add up to 4.80
def _sized(table: Dict[str, str], unmatched_usd: str, side_usd: str, exposure_usd: str,
           campaign_loss_usd: str) -> Dict[str, str]:
    """`table` with owner-set limits (LIMITS ONLY; no behaviour change): unmatched = window loss
    `unmatched_usd`, side cap `side_usd`, gross exposure `exposure_usd`, campaign loss `campaign_loss_usd`,
    daily kept at campaign loss + exposure. Contracts, windows and the per-contract taker allowance unchanged.
    The validator's invariants are enforced here too: window loss >= unmatched, exposure >= side >= unmatched,
    window loss <= campaign loss."""
    u, sd, e, c = D(unmatched_usd), D(side_usd), D(exposure_usd), D(campaign_loss_usd)
    if not (ZERO < u <= sd <= e and u <= c):
        raise ValueError("limits violate unmatched <= side <= exposure, window loss <= campaign loss")
    out = dict(table)
    out.update(unmatched_usd=_s(u), window_loss_usd=_s(u), side_usd=_s(sd), exposure_usd=_s(e),
               campaign_loss_usd=_s(c), daily_loss_usd=_s(c + e))
    return out


#: stage 5 sized to five contracts plus accumulation (owner, 2026-12-17: preserve existing limits where
#: feasible; no $24 / $28.80): unmatched = window loss 3.00 (= the unchanged account-wide worst-case
#: exposure ceiling; a five-contract leg up to 0.60), side 4.00 and gross exposure 7.50 (5 x the largest
#: one-contract accumulated outlay, 1.41, rounded up), campaign loss 3.00 (one worst-case window). The
#: account-wide limits (exposure 3.00, daily halt 5) are unchanged and bind independently.
def _scaled(table: Dict[str, str]) -> Dict[str, str]:
    """`table` with the size-scaled controller (SCALING_KEY) enabled; limits unchanged."""
    out = dict(table)
    out[SCALING_KEY] = SCALING_OPEN_QTY
    return out


#: stage 5 also carries the size-scaled controller (owner option 2, 2026-12-17: five contracts with
#: meaningful accumulation); stages 1, 10 and 20 do not, and behave exactly as before
STAGES: Dict[str, Dict[str, str]] = {
    "1": _capped(stage_table("1", 6), "2.00"),
    "5": _scaled(_sized(stage_table("5", 6), "3.00", "4.00", "7.50", "3.00")),
    "10": stage_table("10", 6), "20": stage_table("20", 2)}


def parse(raw: Any) -> Optional[Dict[str, Any]]:
    """The stage table as {key: Decimal | str}, or None (FAIL CLOSED) for anything incomplete, unknown,
    non-positive, off the cent grid, or internally inconsistent (window loss >= unmatched, side >= unmatched,
    exposure >= side, campaign loss >= window loss, daily >= campaign loss + exposure)."""
    if isinstance(raw, Mapping):
        doc: Any = raw
    else:
        if raw is None or not str(raw).strip():
            return None
        try:
            doc = json.loads(str(raw))
        except (TypeError, ValueError):
            return None
    if not isinstance(doc, Mapping) or set(doc) - set(ALL_KEYS):
        return None
    if any(k not in doc for k in META_KEYS + LIMIT_KEYS):
        return None
    if sum(k in doc for k in ALLOWANCE_KEYS) == 1:
        return None
    out: Dict[str, Any] = {}
    stage = doc.get("stage")
    if not isinstance(stage, str) or not stage.strip() or len(stage) > 32:
        return None
    out["stage"] = stage.strip()
    q = _dec(doc.get("contracts")) if isinstance(doc.get("contracts"), str) else None
    if q is None or not CONTRACTS_RANGE[0] <= q <= CONTRACTS_RANGE[1] or q % CENT:
        return None
    out["contracts"] = q
    w = doc.get("windows")
    if not isinstance(w, str) or not w.isdigit() or int(w) < 1 or int(w) > 288:
        return None
    out["windows"] = int(w)
    if SCALING_KEY in doc:
        if doc.get(SCALING_KEY) != SCALING_OPEN_QTY:
            return None
        out[SCALING_KEY] = SCALING_OPEN_QTY
    for k in LIMIT_KEYS + tuple(k for k in ALLOWANCE_KEYS if k in doc):
        v = _dec(doc.get(k)) if isinstance(doc.get(k), str) else None
        if v is None or v <= ZERO or v != v.quantize(D("0.0001")):
            return None
        out[k] = v
    if out["window_loss_usd"] < out["unmatched_usd"] or out["side_usd"] < out["unmatched_usd"] \
            or out["exposure_usd"] < out["side_usd"] or out["campaign_loss_usd"] < out["window_loss_usd"] \
            or out["daily_loss_usd"] < out["campaign_loss_usd"] + out["exposure_usd"]:
        return None
    if "taker_allowance_usd" in out:
        #: the dollar cap is at most the per-contract allowance times the stage's contracts: it can never
        #: exceed what the per-contract figure states for this size, and both are on the half-cent grid
        if out["taker_allowance_usd"] % D("0.005") or out["taker_allowance_per_contract_usd"] % D("0.005") \
                or out["taker_allowance_usd"] > out["taker_allowance_per_contract_usd"] * q:
            return None
    return out


def configured(env: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, Any]]:
    """The stage table configured in `env` (default the process environment), or None."""
    env = os.environ if env is None else env
    return parse(env.get(ENV))


def _same(a: Optional[Mapping[str, Any]], b: Optional[Mapping[str, Any]]) -> bool:
    if a is None or b is None or set(a) != set(b):
        return False
    for k in a:
        if k in LIMIT_KEYS + ALLOWANCE_KEYS + ("contracts",):
            if D(str(a[k])) != D(str(b[k])):
                return False
        elif a[k] != b[k]:
            return False
    return True


def stated_in(doc: Any, env: Optional[Mapping[str, str]] = None) -> bool:
    """True only when `doc` (an owner document, mapping) carries DOC_FIELD equal to the configured stage."""
    cfg = configured(env)
    if cfg is None or not isinstance(doc, Mapping) or DOC_FIELD not in doc:
        return False
    return _same(cfg, parse(doc.get(DOC_FIELD)))


def campaign_document(env: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, Any]]:
    env = os.environ if env is None else env
    raw = env.get(CAMPAIGN_DOC_ENV)
    if raw is None or not str(raw).strip():
        return None
    try:
        doc = json.loads(str(raw))
    except (TypeError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def ceiling(key: str, default: D, doc: Any = None, env: Optional[Mapping[str, str]] = None) -> D:
    """The ceiling for `key`: `default` (today's constant) unless the stage is configured AND stated in
    `doc` (when given) or, with no `doc`, in the behaviour-probe campaign document of `env`. Then the
    stage's own value for `key` (a value the documents state explicitly, whether wider or tighter)."""
    cfg = configured(env)
    if cfg is None or key not in cfg:
        return default
    target = doc if doc is not None else campaign_document(env)
    if not stated_in(target, env):
        return default
    return cfg[key]


def _open_qty(env: Mapping[str, str]) -> Optional[D]:
    """L5_BTC5M_OPEN_QTY as the lane reads it (None when unset, unreadable or SIZE A/B is on)."""
    if (env.get("L5_BTC5M_SIZE_ALTERNATE") or "").strip() == "ON":
        return None
    raw = (env.get("L5_BTC5M_OPEN_QTY") or "").strip()
    v = _dec(raw) if raw else None
    if v is None or not CONTRACTS_RANGE[0] <= v <= CONTRACTS_RANGE[1] or v % CENT:
        return None
    return v


def scaled_stage(env: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, Any]]:
    """The configured stage when the SIZE-SCALED CONTROLLER is in force, else None (today's behaviour).

    In force only when ALL hold: the stage table parses and carries SCALING_KEY = SCALING_OPEN_QTY; the
    behaviour-probe campaign document states the SAME table; and L5_BTC5M_OPEN_QTY equals the stage's
    contracts. Anything else (unset, malformed, a stage without the key, a differing quantity) is None."""
    env = os.environ if env is None else env
    cfg = configured(env)
    if cfg is None or cfg.get(SCALING_KEY) != SCALING_OPEN_QTY:
        return None
    if not stated_in(campaign_document(env), env):
        return None
    q = _open_qty(env)
    if q is None or q != cfg["contracts"]:
        return None
    return cfg


def controller_exposure_usd(default: D, env: Optional[Mapping[str, str]] = None) -> D:
    """The controller's own gross exposure ceiling: `default` (Params.max_exposure_usd) unless the size-scaled
    stage is in force, then the stage's exposure_usd (the caller keeps an explicitly tighter value)."""
    cfg = scaled_stage(env)
    if cfg is None:
        return default
    return cfg["exposure_usd"]


def accumulation_clip_scale(env: Optional[Mapping[str, str]] = None) -> D:
    """The factor the dynamic-accumulation clip is multiplied by: 1 unless the size-scaled stage is in
    force, then the stage's contracts (= L5_BTC5M_OPEN_QTY). Every inventory, imbalance, payoff, loss-room
    and reservation check still applies to the scaled clip."""
    cfg = scaled_stage(env)
    return D("1") if cfg is None else cfg["contracts"]


def readiness_failures(variables: Optional[Mapping[str, Any]],
                       documents: Mapping[str, str] = None) -> List[tuple]:
    """Why a variable set may NOT be armed for its size. Empty when the set names no opening quantity, no
    stage and no document states one (today's sets: byte-identical). Otherwise every one of these holds:
    the stage parses; L5_BTC5M_OPEN_QTY equals the stage's contracts; every authorizing document present
    carries DOC_FIELD equal to the stage; a quantity above 1 contract never runs without a stage; a document
    never states a stage the environment does not configure."""
    if not variables:
        return []
    documents = documents if documents is not None else AUTHORIZING_DOCS
    raw = variables.get(ENV)
    cfg = parse(raw)
    qraw = variables.get("L5_BTC5M_OPEN_QTY")
    q = _dec(qraw) if qraw is not None and str(qraw).strip() else None
    docs = {}
    for name in documents:
        r = variables.get(name)
        if r is None or not str(r).strip():
            continue
        try:
            d = json.loads(str(r))
        except (TypeError, ValueError):
            d = None
        docs[name] = d
    carried = [n for n, d in docs.items() if isinstance(d, Mapping) and DOC_FIELD in d]
    if raw in (None, "") and q is None and not carried:
        return []
    bad: List[tuple] = []
    if raw not in (None, "") and cfg is None:
        bad.append(("stage_limits", ENV, "STAGE_LIMITS_UNREADABLE"))
    if cfg is None:
        if q is not None and q > D("1"):
            bad.append(("stage_limits", "L5_BTC5M_OPEN_QTY", "OPEN_QTY_ABOVE_ONE_WITHOUT_STAGE_LIMITS"))
        for n in carried:
            bad.append(("stage_limits", n, "DOCUMENT_STATES_STAGE_NOT_CONFIGURED"))
        return bad
    if q is None:
        bad.append(("stage_limits", "L5_BTC5M_OPEN_QTY", "STAGE_WITHOUT_OPEN_QTY"))
    elif q != cfg["contracts"]:
        bad.append(("stage_limits", "L5_BTC5M_OPEN_QTY",
                    "OPEN_QTY_%s_DIFFERS_FROM_STAGE_CONTRACTS_%s" % (q, cfg["contracts"])))
    if (variables.get("L5_BTC5M_OPEN_QTY_STRICT") or "") != "ON":
        bad.append(("stage_limits", "L5_BTC5M_OPEN_QTY_STRICT", "STRICT_OPENING_NOT_ON"))
    for name, d in docs.items():
        if not isinstance(d, Mapping):
            bad.append(("stage_limits", name, "DOCUMENT_UNREADABLE"))
        elif DOC_FIELD not in d:
            bad.append(("stage_limits", name, "DOCUMENT_LACKS_STAGE_LIMITS"))
        elif not _same(cfg, parse(d.get(DOC_FIELD))):
            bad.append(("stage_limits", name, "DOCUMENT_STAGE_LIMITS_DIFFER"))
    return bad


#: the owner documents a variable set may carry (same names the campaign preflight checks for self-closing)
AUTHORIZING_DOCS = ("L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL_BTC5M",
                    "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", "L5_BTC5M_CAMPAIGN_LOSS_HALT")


def worst_cases(table: Mapping[str, Any]) -> Dict[str, str]:
    """Human-readable worst cases of a stage table (arithmetic only, reference opening B)."""
    q = D(str(table["contracts"]))
    w = int(table["windows"])
    one_sided = q * REF_P_HI
    gross = q * (REF_P_HI + REF_P_LO)
    reprice = D("0.02")
    return {
        "worst_one_sided_loss_per_window_usd": _s(one_sided),
        "worst_one_sided_loss_whole_stage_usd": _s(one_sided * w),
        "gross_exposure_per_window_usd": _s(gross),
        "in_flight_cancel_race_one_sided_usd": _s(q * (REF_P_HI + REF_P_HI + reprice)),
        "in_flight_cancel_race_gross_usd": _s(q * (REF_P_HI + REF_P_HI + reprice) + q * REF_P_LO),
        "funding_headroom_needed_usd": _s(gross + D(str(table["campaign_loss_usd"]))
                                          + D(str(table.get("taker_allowance_usd", "0")))),
    }


# Fleet and executor must recognize the same pinned authorization documents.
FIRST_CHECK_DOCS = ("L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL_BTC5M")
FIRST_CHECK_FIELD = "btc5m_opening_recovery"
CYCLE_BOUNDS_FIELD = "btc5m_position_cycle"


def first_check_pinned(e):
    """A cycle grant cannot silently fall through to a different policy.

    Legacy authorization documents are validated by their existing parsers.
    A Unicode escape or malformed unrelated grant is not a cycle selector.
    """
    for key in FIRST_CHECK_DOCS + ("L5_CAMPAIGN_APPROVAL",):
        raw = e.get(key)
        if not isinstance(raw, str):
            continue
        explicit = FIRST_CHECK_FIELD in raw or CYCLE_BOUNDS_FIELD in raw
        if not explicit and r"\u" not in raw:
            continue
        try:
            doc = json.loads(raw)
        except (TypeError, ValueError, RecursionError):
            if explicit:
                return True
            continue
        if isinstance(doc, dict) and (FIRST_CHECK_FIELD in doc or CYCLE_BOUNDS_FIELD in doc):
            return True
    return False


#: ===========================================================================
#: BTC5m SETTINGS FINGERPRINT: the two digests the admission preflight prints
#: for a lane variable set, and the same two computed by the lane at boot.
#:
#: WHY IT LIVES IN THIS MODULE. The lane image copies src files one by one
#: (deploy/l5_btc5m_live/Dockerfile) and this module is one of them. The
#: fingerprint reads the stage table named here and imports nothing of the
#: lane, so it ships with the image as it stands: a module of its own would
#: be one more COPY line, and an image built without that line would not
#: start (the runner imports the fingerprint at module level).
#:
#: REPORTING ONLY. Nothing below is read by a decision, a gate, a ceiling or
#: an arming rule, and nothing above reads it. HASHES, COUNTS AND VARIABLE
#: NAMES ONLY: no variable value is ever returned, printed or logged.
#:
#: ONE ALGORITHM, TWO CALLERS. `lane_digest` is what
#: `scripts/l5_btc5m_admission_preflight.py` prints as
#:
#:     INVENTORY_FIRST_LANE_SHA256      sha256 of the canonical JSON (sorted
#:                                      keys, compact) of {"variables": every
#:                                      variable handed in except DOC_KEYS and
#:                                      any name containing ORDER_ID,
#:                                      "limits": the judged limits}
#:     INVENTORY_FIRST_LANE_ALL_SHA256  the same over EVERY variable handed in
#:
#: (both after `lane_env`, which states the three HARNESS_ONLY names as empty
#: where the set is silent on them). The admission module
#: (tests/l5_btc5m_inventory_first_admission.py) calls THIS function; the lane
#: (`boot_line`, logged once as L5_BTC5M_SETTINGS_FINGERPRINT before anything
#: can arm) calls the same function on its own process environment.
#:
#: WHAT THE LANE CAN AND CANNOT KNOW. The preflight digests are over the
#: variables of the FILE handed to it. A running lane has no such file: it has
#: its process environment, which also carries the interpreter's and the
#: platform's variables, credentials, and service variables that are not part
#: of a lane package (state paths, URLs, session ids). The lane therefore
#: takes the variables of ITS SCOPE (`in_scope`):
#:
#:     every name beginning L5_ or PMUS_Q1_, except secret-named ones
#:     (KEY, SECRET, TOKEN, PASSWORD, PASSPHRASE, CREDENTIAL)
#:
#: and the judged limits are recomputed from those same variables, so nothing
#: the preflight judged is missing from the lane's line.
#:
#: WHAT AN OPERATOR COMPARES. The boot line's `sha256` / `all_sha256` EQUAL the
#: preflight's two digests exactly when the lane's in-scope variables are the
#: set the preflight was handed: same names, same values (test-pinned). They
#: differ, by construction, whenever the process holds an in-scope variable
#: the file does not (or the reverse), or any value differs -- including a
#: variable the platform resolves from a reference (the file states the
#: reference, the process the resolved value) and the arming switches while
#: the lane is staged disarmed. `names_sha256` and the counts tell a different
#: NAME set from a different VALUE; `empty` counts in-scope variables whose
#: value is the empty string, and the `empty_absent` block is the same line
#: with those variables treated as absent (a platform that does not pass an
#: empty variable). `names` lists the in-scope NAMES (never a value).
#:
#: THE COMPARISON, STEP BY STEP (scripts/l5_btc5m_settings_fingerprint.py):
#:   1. `... PACKAGE [--service-vars FILE]` prints the preflight's two digests
#:      for that file and the line the lane logs when its in-scope variables
#:      are exactly that file (`lane_will_log`, with its `empty_absent` block).
#:      If the boot line's sha256 / all_sha256 (or, on a platform that drops
#:      empty variables, the `empty_absent` pair) equal these: the lane runs
#:      the set the preflight passed. Done.
#:   2. Otherwise the process holds in-scope variables the package does not
#:      (state paths, URLs, session ids, the arming switch). Diff the boot
#:      line's `names` against the script's `names`; hand the script the
#:      service's resolved variables (`--deployed FILE`, a flat JSON object as
#:      the platform exports it). It then prints, NAMES ONLY, every package
#:      variable the service lacks or holds with another value and every
#:      in-scope variable the package does not carry, and the line the lane
#:      logs for THAT set. The boot line equal to it proves the process holds
#:      the export; `package_carried_verbatim: true` proves the export holds
#:      the package.
#: ===========================================================================
FINGERPRINT_EVENT = "L5_BTC5M_SETTINGS_FINGERPRINT"

#: lane keys the admission simulation never copies: identities, dates and
#: authorizing documents (the harness supplies its own, consistent ones,
#: with the lane's loss halt figures), and live-only plumbing the simulation
#: cannot serve. Their LIMITS are read into the judged limits.
DOC_KEYS = ("L5_CAMPAIGN_APPROVAL_BTC5M", "L5_PERSISTENT_ENVELOPE", "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN",
            "L5_BTC5M_CAMPAIGN_LOSS_HALT", "L5_ARM_RESERVE_ALLOWLIST", "L5_ARM_RESERVE_ALLOWLIST_SHA256",
            "L5_BTC5M_ACCUMULATION_DOC_SHA256", "L5_DEPLOYMENT_ID", "L5_EXPERIMENT_ID", "L5_BTC5M_HARD_EXPIRY_UTC",
            "L5_BTC5M_NOT_AFTER", "L5_LIVE_AUTH_NOT_AFTER", "L5_LIVE_AUTH_MAX_WINDOWS", "PMUS_Q1_ARM",
            "L5_BTC5M_LIVE", "L5_BTC5M_CAMPAIGN_RECON_ACCEPT_BOUND", "L5_BTC5M_AB_T0",
            #: venue-published figure and the private order socket: not served by the simulated venue
            "L5_VENUE_AUTHORITATIVE", "L5_BTC5M_PRIVATE_ORDER_STREAM")
#: controls of other deciders that the admission harness's own arm set
#: carries and the inventory-first mode refuses by name. A lane that does
#: not state them has them stated EMPTY before the digest is taken.
HARNESS_ONLY = ("L5_BTC5M_DYNAMIC_ACCUM", "L5_BTC5M_ADAPTIVE_COMPLETION", "L5_BTC5M_AC_LOSS_BUDGET_USD")
WINDOW_ORDER_CAP_ENV = "L5_BTC5M_MAX_ORDERS_PER_WINDOW"
CAMPAIGN_LOSS_HALT_ENV = "L5_BTC5M_CAMPAIGN_LOSS_HALT"

#: THE LANE'S SCOPE (see the section text above)
FINGERPRINT_PREFIXES = ("L5_", "PMUS_Q1_")
_SECRET_NAMED = re.compile(r"(KEY|SECRET|TOKEN|PASSWORD|PASSPHRASE|CREDENTIAL)", re.I)
FINGERPRINT_SCOPE = ("process environment: names beginning %s; secret-named (%s) excluded"
         % (" or ".join(FINGERPRINT_PREFIXES), "KEY|SECRET|TOKEN|PASSWORD|PASSPHRASE|CREDENTIAL"))


def lane_env(env: Mapping[str, str]) -> Dict[str, str]:
    out = dict(env)
    for k in HARNESS_ONLY:
        out.setdefault(k, "")
    return out


def campaign_cap(env: Mapping[str, str]) -> Optional[D]:
    try:
        return D(str(json.loads(env.get(CAMPAIGN_LOSS_HALT_ENV) or "")["max_loss_usd"]))
    except Exception:                                          # noqa: BLE001
        return None


def judged_limits(env: Mapping[str, str]) -> Dict[str, Any]:
    """The lane's OWN limits (never raised here). `exposure` is the stage table's; `cap` the per-window
    ceiling on risk-adding orders (None when the lane does not carry one: the set then fails)."""
    try:
        table = json.loads(env.get(ENV) or "{}")
    except ValueError:
        table = {}
    side = D(env.get("L5_BTC5M_STRADDLE_MAX_SIDE_USD") or "0")
    raw = str(env.get(WINDOW_ORDER_CAP_ENV) or "").strip()
    return {"unmatched": D(env.get("L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD") or "0"),
            "window_loss": D(env.get("L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD") or "0"),
            "side": side,
            "exposure": D(str(table.get("exposure_usd"))) if table.get("exposure_usd") else None,
            "cap": int(raw) if raw.isdigit() and int(raw) > 0 else None,
            "campaign": campaign_cap(env) or ZERO}


def _h(doc: Any) -> str:
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def lane_digest(env: Mapping[str, str]) -> Dict[str, Any]:
    """What a PASS of the admission set is a PASS OF. `sha256`: the canonical (sorted keys, compact) JSON of
    the lane variables the simulation takes verbatim (every variable but the authorizing documents and
    identities of DOC_KEYS, whose LIMITS are read into `limits`) together with the judged limits.
    `all_sha256`: the same over every variable handed in, documents included, to compare with the set that
    is staged."""
    full = {str(k): str(v) for k, v in lane_env(env).items()}
    sim = {k: v for k, v in full.items() if k not in DOC_KEYS and "ORDER_ID" not in k}
    lim = {k: (None if v is None else str(v)) for k, v in judged_limits(full).items()}
    return {"sha256": _h({"variables": sim, "limits": lim}), "variables": len(sim), "limits": lim,
            "all_sha256": _h(full), "all_variables": len(full)}


def in_scope(name: Any) -> bool:
    """Is `name` one of the variables the lane's boot line covers?"""
    return (isinstance(name, str) and name.startswith(FINGERPRINT_PREFIXES)
            and not _SECRET_NAMED.search(name))


def scoped(env: Mapping[str, str]) -> Dict[str, str]:
    """The in-scope variables of `env` (values kept in memory only)."""
    return {str(k): ("" if v is None else str(v)) for k, v in env.items() if in_scope(k)}


def _figures(env: Mapping[str, str]) -> Dict[str, Any]:
    """`lane_digest` of one set WITHOUT the judged limit figures (those are
    values), plus the digest of its sorted names."""
    dg = lane_digest(env)
    return {"sha256": dg["sha256"], "variables": dg["variables"],
            "all_sha256": dg["all_sha256"], "all_variables": dg["all_variables"],
            "names_sha256": _h(sorted(str(k) for k in lane_env(env)))}


def fingerprint(env: Mapping[str, str]) -> Dict[str, Any]:
    """What the boot line carries for the variable set `env` AS GIVEN (the
    caller applies the scope): the two preflight digests, the counts, the
    digest of the names, how many values are empty, and the same block with
    the empty-valued variables absent. No value is returned."""
    have = {str(k): ("" if v is None else str(v)) for k, v in env.items()}
    out = _figures(have)
    out["empty"] = sum(1 for v in have.values() if v == "")
    out["empty_absent"] = _figures({k: v for k, v in have.items() if v != ""})
    return out


def boot_line(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """The payload of L5_BTC5M_SETTINGS_FINGERPRINT for this process (or
    for `env`). NEVER RAISES anything but KeyboardInterrupt / SystemExit:
    an unreadable set is reported as {"ok": False, "error": type name}."""
    try:
        e = os.environ if env is None else env
        names = [k for k in e if isinstance(k, str) and k.startswith(FINGERPRINT_PREFIXES)]
        out: Dict[str, Any] = {"ok": True}
        out.update(fingerprint(scoped(e)))
        #: NAMES ONLY (never a value), so that an in-scope variable the process holds and a package does
        #: not can be told apart by name: the secret-named ones are counted, not listed
        out.update(names=sorted(scoped(e)))
        out.update(scope=FINGERPRINT_SCOPE, secret_named_excluded=sum(1 for k in names if not in_scope(k)),
                   compare_with=("INVENTORY_FIRST_LANE_SHA256 (sha256) and INVENTORY_FIRST_LANE_ALL_SHA256 "
                                 "(all_sha256) of the admission preflight on the same variable set; "
                                 "scripts/l5_btc5m_settings_fingerprint.py prints this line for a package"))
        return out
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:                               # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__}


def fingerprint_compare(package: Mapping[str, str], deployed: Mapping[str, str]) -> Dict[str, Any]:
    """NAMES ONLY. How the variable set a service really holds (`deployed`: its resolved variables, by
    name) relates to the set the preflight was handed (`package`): which package variables it lacks or
    holds with another value, and which in-scope variables it holds that the package does not. `empty` /
    absent are told apart from a different value, because a platform may not pass an empty variable on."""
    pk = {str(k): ("" if v is None else str(v)) for k, v in package.items()}
    dp = {str(k): ("" if v is None else str(v)) for k, v in deployed.items()}
    missing = sorted(k for k in pk if k not in dp and pk[k] != "")
    return {"package_names_absent": missing,
            "package_names_absent_and_empty_in_package": sorted(k for k in pk if k not in dp and pk[k] == ""),
            "package_names_with_another_value": sorted(k for k in pk if k in dp and dp[k] != pk[k]),
            "in_scope_names_not_in_package": sorted(k for k in dp if in_scope(k) and k not in pk),
            "package_names_out_of_scope": sorted(k for k in pk if not in_scope(k)),
            "package_carried_verbatim": not missing and not any(k in dp and dp[k] != pk[k] for k in pk)}


def emit_boot_line(emit: Any, env: Optional[Mapping[str, str]] = None) -> None:
    """Log the boot line through `emit(kind, payload)`. Cannot stop the
    lane: every failure but KeyboardInterrupt / SystemExit is swallowed."""
    try:
        emit(FINGERPRINT_EVENT, boot_line(env))
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:                                      # noqa: BLE001
        pass
