"""BTC5m PRODUCTION-READINESS CHECK: every submission gate, evaluated
together, ALL blockers reported at once (never stops at the first).

WHY (live 2026-12-12, release cf7ec2d79). The lane booted, the transport
preflight PASSED and the transport armed, and every step was refused
``arming_refusal: NOT_ARMED`` because ``L5_BTC5M_LIVE`` was not in the
campaign variable set. Nothing evaluated the executor's own arming chain
before the window, so a lane that could never submit reported ready.

This module is READ-ONLY. It arms nothing, submits nothing, makes no
network call, and never prints the value of a token or session id (only
presence and match). It is used by:

  * the runner's window start (``Session.start``): a blocker makes the
    preflight FAILED and the transport is NOT armed (fail closed);
  * ``scripts/l5_btc5m_readiness.py``: the same check over a given
    environment (e.g. a generated arm variable set) for the owner.

``evaluate(env=..., market=..., now=...)`` returns
``{"ready": bool, "blockers": [...], "gates": [...]}``. A gate row is
``{"gate", "env", "ok": True|False|None, "why", ...}``; ``ok`` None is
INFORMATIONAL / NOT EVALUATED offline and never a blocker.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
from typing import Any, Dict, Iterator, List, Mapping, Optional

UTC = dt.timezone.utc

#: the executor's arming token variable and the value it needs
LIVE_ENV = "L5_BTC5M_LIVE"
ARM_TOKEN = "ARMED_BY_OWNER"

#: placing modes that are exclusive with the Win-Win seed mode (the
#: arming-package generator refuses them together; see
#: scripts/l5_btc5m_arming_package.py::winwin_phased_vars)
WINWIN_EXCLUSIVE = ("L5_BTC5M_PROFIT_ACCUM", "L5_BTC5M_PROFIT_LOCK",
                    "L5_BTC5M_PROFIT_ABC", "L5_BTC5M_HYBRID_EXEC")


@contextlib.contextmanager
def _environ(env: Optional[Mapping[str, str]]) -> Iterator[None]:
    """Evaluate against `env` (exactly; nothing inherited) when given.
    Restores the process environment afterwards, whatever happens."""
    if env is None:
        yield
        return
    saved = dict(os.environ)
    try:
        os.environ.clear()
        os.environ.update({str(k): str(v) for k, v in env.items()
                           if v is not None})
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


RELEASE_PIN_ENV = "L5_BTC5M_RELEASE_PIN"
RUNNING_SHA_ENV = "RAILWAY_GIT_COMMIT_SHA"
LIVE_ENV_NAME = "L5_BTC5M_LIVE"


def _hex(v: Any) -> Optional[str]:
    v = str(v or "").strip().lower()
    return v if v and all(c in "0123456789abcdef" for c in v) else None


def release_pin_row(e: Mapping[str, str]) -> Dict[str, Any]:
    """The release-pin gate row (see readiness item 9b)."""
    running = _hex(e.get(RUNNING_SHA_ENV))
    want = None
    for k in ("L5_CAMPAIGN_APPROVAL_BTC5M", "L5_CAMPAIGN_APPROVAL"):
        raw = (e.get(k) or "").strip()
        if raw:
            try:
                doc = json.loads(raw)
                want = _hex(doc.get("release_sha")) if isinstance(doc, dict) else None
            except ValueError:
                want = None
            break
    #: FAIL CLOSED WHENEVER LIVE IS ARMED: L5_BTC5M_LIVE=ARMED_BY_OWNER (or YES) enforces the pin
    #: (running RAILWAY_GIT_COMMIT_SHA must match the approval's release_sha;
    #: unknown/absent/mismatch refuse). L5_BTC5M_RELEASE_PIN=ON also enforces
    #: it while disarmed (shadow verification).
    live = (e.get(LIVE_ENV_NAME) or "").strip().upper() in ("YES", "ARMED_BY_OWNER")
    on = live or (e.get(RELEASE_PIN_ENV) or "").strip() == "ON"
    if not on:
        return _row("release_pin", None, [RELEASE_PIN_ENV, RUNNING_SHA_ENV],
                    running_sha=running, release_sha=want,
                    note="not configured")
    if running is None:
        why = "RUNNING_SHA_UNKNOWN"
    elif want is None or len(want) < 7:
        why = "RELEASE_SHA_ABSENT"
    elif not running.startswith(want):
        why = "RELEASE_SHA_MISMATCH"
    else:
        why = None
    return _row("release_pin", why is None,
                [RELEASE_PIN_ENV, RUNNING_SHA_ENV, "release_sha"], why,
                running_sha=running, release_sha=want)


def _row(gate: str, ok: Optional[bool], env: Any = None,
         why: Optional[str] = None, **kw: Any) -> Dict[str, Any]:
    r = {"gate": gate, "env": env, "ok": ok,
         "why": None if ok else why}
    r.update(kw)
    return r


def _utc(raw: Any) -> Optional[dt.datetime]:
    if raw is None or not str(raw).strip():
        return None
    try:
        t = dt.datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


class _ArmedTransport:
    armed = True


class _StubExecutor:
    """Just what `Btc5mExecutor.arming_refusal` reads off `self`."""

    def __init__(self, halted_reason: Any = None, transport: Any = None):
        self.halted_reason = halted_reason
        self.transport = transport


def executor_refusal(market: str, now: dt.datetime, *,
                     executor: Any = None,
                     assume_transport_armed: bool = True) -> Optional[str]:
    """The executor's real `arming_refusal` for `market` at `now`, with the
    runner's per-window `L5_BTC5M_MARKET` naming exactly this market (as
    `one_window` does in production). With `assume_transport_armed` the
    transport leg is taken as armed, so the answer is about everything the
    ENVIRONMENT controls; the transport is a separate gate."""
    from src import l5_btc5m_execution as X
    prev = os.environ.get(X.MARKET_ENV)
    if not prev:
        os.environ[X.MARKET_ENV] = market
    try:
        if executor is None:
            stub = _StubExecutor(None, _ArmedTransport()
                                 if assume_transport_armed else None)
        else:
            stub = _StubExecutor(getattr(executor, "halted_reason", None),
                                 _ArmedTransport() if assume_transport_armed
                                 else getattr(executor, "transport", None))
        return X.Btc5mExecutor.arming_refusal(stub, market, now)
    finally:
        if not prev:
            os.environ.pop(X.MARKET_ENV, None)


def _gates(market: str, now: dt.datetime, *, executor: Any,
           transport: Any, halt_fn: Any,
           require_armed_state: bool = False) -> List[Dict[str, Any]]:
    from src import l5_btc5m_execution as X
    from src import l5_btc5m_hard_expiry as HX
    from src import l5_live_authorization as AUTH
    from src import pmus_auth as Q1
    rows: List[Dict[str, Any]] = []

    def guard(name: str, env: Any, fn) -> None:
        try:
            fn()
        except Exception as exc:                           # noqa: BLE001
            rows.append(_row(name, False, env,
                             "ERROR:%s" % type(exc).__name__))

    e = os.environ
    # Check the effective environment, including settings inherited at boot.
    for key in X.blocked_open_experiments(e):
        rows.append(_row("open_experiment", False, key, X.EXPERIMENT_REFUSAL + ":" + key))
    # INVENTORY FIRST PROMOTION: an exact-value selector, refused by name on
    # any other value and on every configuration it cannot run under.
    _cycle = (X.position_cycle_fault(e, arming=True)
              if X.position_cycle_requested(e) else None)
    if _cycle:
        rows.append(_row("position_cycle", False, X.POSITION_CYCLE_ENV, _cycle))
    _iff = X.inventory_first_fault(e, arming=True)
    if _iff:
        rows.append(_row("inventory_first", False, X.INVENTORY_FIRST_ENV, _iff))
    # 1. deploy pause
    pause = (e.get(AUTH.SUBMIT_PAUSE_ENV) or "").strip()
    rows.append(_row("submit_pause", not pause, AUTH.SUBMIT_PAUSE_ENV,
                     "SUBMISSION_PAUSED_FOR_DEPLOY", need="empty/unset"))
    # 2. shadow lock (unset means shadow)
    rows.append(_row("shadow_only", not X.shadow_only_engaged(),
                     X.SHADOW_ONLY_ENV, "L5_SHADOW_ONLY", need="0"))
    # 3. operator halt
    rows.append(_row("operator_halt", not X.live_halt_engaged(), X.HALT_ENV,
                     "L5_LIVE_HALT", need="empty/unset"))
    # 4. watchdog / shared halt (runtime, URL-fed): only when given
    if halt_fn is None:
        rows.append(_row("watchdog_halt", None, "L5_BTC5M_HALT_URL",
                         note="runtime; checked every step by the session "
                              "(not evaluated offline)"))
    else:
        def _h():
            h = halt_fn() or {}
            rows.append(_row("watchdog_halt", h.get("ok") is True,
                             "L5_BTC5M_HALT_URL",
                             "WATCHDOG_HALT:%s" % h.get("reason")))
        guard("watchdog_halt", "L5_BTC5M_HALT_URL", _h)
    # 5. hard expiry (min of every configured deadline)
    def _hx():
        r = HX.refusal(market, now)
        rows.append(_row("hard_expiry", r is None, HX.HARD_EXPIRY_ENV, r,
                         need="window ends at/before expiry, now before it"))
    guard("hard_expiry", HX.HARD_EXPIRY_ENV, _hx)
    # 6. role
    def _role():
        r = AUTH.role_refusal()
        rows.append(_row("role", r is None,
                         [AUTH.OWNER_ROLE_ENV, AUTH.SERVICE_ROLE_ENV],
                         (r or {}).get("reason"), need="equal, non-empty"))
    guard("role", AUTH.OWNER_ROLE_ENV, _role)
    # 7. PMUS owner arm token (presence and match ONLY; never values)
    sid = (e.get(Q1.SID_ENV) or "").strip()
    arm = (e.get(Q1.ARM_ENV) or "").strip()
    live = (e.get(Q1.LIVE_ENV) or "").strip().upper() == "YES"
    match = bool(sid) and arm == sid
    why = None
    if not live:
        why = "PMUS_Q1_LIVE_NOT_YES"
    elif not sid:
        why = "SESSION_ID_ABSENT"
    elif not arm:
        why = "ARM_TOKEN_ABSENT"
    elif not match:
        why = "ARM_TOKEN_DOES_NOT_MATCH_SESSION_ID"
    rows.append(_row("pmus_arm_token", why is None,
                     [Q1.LIVE_ENV, Q1.SID_ENV, Q1.ARM_ENV], why,
                     session_id_present=bool(sid), arm_present=bool(arm),
                     arm_matches_session=match,
                     need="PMUS_Q1_LIVE=YES, PMUS_Q1_ARM=${{PMUS_Q1_SESSION_ID}}"))
    # 8. persistent envelope
    def _env():
        from src import l5_persistent_mode as PMODE
        raw = (e.get("L5_PERSISTENT_ENVELOPE") or "").strip()
        if not raw:
            rows.append(_row("persistent_envelope", None,
                             "L5_PERSISTENT_ENVELOPE",
                             note="not configured (bounded campaign mode)"))
            return
        v = PMODE.envelope(now=now)
        rows.append(_row("persistent_envelope", bool(v.get("ok")),
                         "L5_PERSISTENT_ENVELOPE", v.get("reason")))
    guard("persistent_envelope", "L5_PERSISTENT_ENVELOPE", _env)
    # 8b. the durable persistent-mode state (ARMED only via the boot
    #     ceremony `enter_armed`; a stale ARMED is demoted at boot)
    def _st():
        from src import l5_persistent_mode as PMODE
        if not (e.get("L5_PERSISTENT_ENVELOPE") or "").strip():
            return
        st = PMODE.read_state()
        armed_ = bool(st.get("ok")) and st.get("state") == PMODE.ARMED
        rows.append(_row("persistent_state_armed",
                         True if armed_ else (False if require_armed_state
                                              else None),
                         PMODE.STATE_PATH_ENV,
                         "STATE_%s" % (st.get("state") or st.get("reason")),
                         state=st.get("state"),
                         note=None if armed_ or require_armed_state else
                         "pre-boot: the boot ceremony writes ARMED"))
    guard("persistent_state_armed", "L5_PERSISTENT_STATE", _st)
    # 9. owner campaign approval naming this window
    def _appr():
        from src import l5_campaign_approval as CA
        v = CA.campaign_decision(market, now=now, reserve=False)
        ok = bool(v.get("present") and v.get("ok"))
        rows.append(_row("campaign_approval", ok, "L5_CAMPAIGN_APPROVAL_BTC5M",
                         v.get("reason") or ("ABSENT" if not v.get("present")
                                             else "REFUSED")))
    guard("campaign_approval", "L5_CAMPAIGN_APPROVAL_BTC5M", _appr)
    #: the gate reads L5_CAMPAIGN_APPROVAL; the package prints the document
    #: as L5_CAMPAIGN_APPROVAL_BTC5M (hard expiry reads that one). Both
    #: present and different means two authorities: blocker.
    a1 = (e.get("L5_CAMPAIGN_APPROVAL") or "").strip()
    a2 = (e.get("L5_CAMPAIGN_APPROVAL_BTC5M") or "").strip()
    rows.append(_row("approval_documents_agree", (not a1 or not a2
                                                   or a1 == a2),
                     ["L5_CAMPAIGN_APPROVAL", "L5_CAMPAIGN_APPROVAL_BTC5M"],
                     "APPROVAL_DOCUMENTS_DIFFER",
                     present=[bool(a1), bool(a2)]))
    # 9b. RELEASE PIN (L5_BTC5M_RELEASE_PIN=ON, default OFF): the running
    #     build's commit (RAILWAY_GIT_COMMIT_SHA, set by Railway on every
    #     deployment) must equal the approval document's `release_sha`
    #     (full SHA, or a prefix of >= 7 hex chars). Unknown running SHA,
    #     absent/short release_sha or a mismatch is a BLOCKER: preflight
    #     fails and the transport is never armed, so nothing is submitted.
    #     The running SHA is reported whether or not the pin is on.
    rows.append(release_pin_row(e))
    # 10. behaviour-probe campaign document and its pinned sha
    def _doc():
        from src import l5_behaviour_probe as PROBE
        raw = (e.get(PROBE.CAMPAIGN_DOC_ENV) or "").strip()
        if not raw:
            rows.append(_row("campaign_document", None, PROBE.CAMPAIGN_DOC_ENV,
                             note="not configured"))
            return
        v = PROBE.read_campaign_document(market, now)
        rows.append(_row("campaign_document", bool(v.get("ok")),
                         PROBE.CAMPAIGN_DOC_ENV, v.get("reason")))
        pinned = (e.get(PROBE.ACCUMULATION_DOC_SHA256_ENV) or "").strip()
        if pinned or (e.get("L5_BTC5M_ACCUMULATION") or "").strip():
            got = PROBE.campaign_document_sha256(raw)
            rows.append(_row("campaign_document_sha256", got == pinned,
                             PROBE.ACCUMULATION_DOC_SHA256_ENV,
                             "DOC_SHA256_MISMATCH" if pinned
                             else "DOC_SHA256_NOT_PINNED"))
    guard("campaign_document", "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", _doc)
    # 11. reserve allowlist (optional) and its expiry
    def _ra():
        from src import l5_arm_reserve_allowlist as RA
        if not RA.on():
            rows.append(_row("reserve_allowlist", None, RA.ALLOWLIST_ENV,
                             note="not configured"))
            return
        cid = (e.get("L5_EXPERIMENT_ID") or e.get("L5_DEPLOYMENT_ID") or "")
        v = RA.load(now=now, campaign_id=cid.strip() or None)
        rows.append(_row("reserve_allowlist", bool(v.get("ok")),
                         RA.ALLOWLIST_ENV, v.get("reason")))
    guard("reserve_allowlist", "L5_ARM_RESERVE_ALLOWLIST", _ra)
    # 12. live-auth deadline and window count
    #: as the authorization claim reads it: unset does not bind (the
    #: campaign's own expiry is the deadline), unreadable or past blocks
    raw_na = (e.get(AUTH.NOT_AFTER_ENV) or "").strip()
    na = _utc(raw_na)
    if not raw_na:
        rows.append(_row("live_auth_not_after", None, AUTH.NOT_AFTER_ENV,
                         note="unset: the campaign expiry binds"))
    else:
        rows.append(_row("live_auth_not_after",
                         na is not None and now <= na, AUTH.NOT_AFTER_ENV,
                         "UNREADABLE" if na is None else "PASSED"))
    mw = (e.get(AUTH.MAX_WINDOWS_ENV) or "").strip()
    ok_mw, why_mw = True, None
    try:
        appr = json.loads(e.get("L5_CAMPAIGN_APPROVAL_BTC5M") or "{}")
        want = int(appr.get("max_windows") or 0)
    except (ValueError, TypeError, AttributeError):
        want = 0
    if mw:
        try:
            ok_mw = int(mw) >= max(want, 1)
            why_mw = None if ok_mw else "MAX_WINDOWS_BELOW_APPROVAL"
        except ValueError:
            ok_mw, why_mw = False, "MAX_WINDOWS_UNREADABLE"
    rows.append(_row("live_auth_max_windows", ok_mw, AUTH.MAX_WINDOWS_ENV,
                     why_mw, approved_windows=want or None))
    # 13. the executor's own arming chain (L5_BTC5M_LIVE, MARKET, NOT_AFTER,
    #     hard expiry, halt, shadow, ledger halt)
    def _ex():
        r = executor_refusal(market, now, executor=executor)
        rows.append(_row("executor_arming_refusal", r is None,
                         [X.LIVE_ENV, X.MARKET_ENV, X.NOT_AFTER_ENV], r,
                         need="%s=%s; NOT_AFTER in the future"
                              % (X.LIVE_ENV, X.ARM_TOKEN)))
    guard("executor_arming_refusal", X.LIVE_ENV, _ex)
    # 14. transport armed (only meaningful once armed)
    if transport is None:
        rows.append(_row("transport_armed", None, None,
                         note="pre-arm: arms only after preflight PASSED and "
                              "the pmus_arm_token gate"))
    else:
        rows.append(_row("transport_armed",
                         getattr(transport, "armed", None) is True, None,
                         "TRANSPORT_NOT_ARMED"))
    # 15. submission budgets (unset does not bind; 0 or unreadable blocks)
    budgets: Dict[str, Any] = {}
    zero: List[str] = []
    try:
        for k in AUTH.SUBMISSION_CLASSES:
            cap = AUTH.max_of_class(k)
            budgets[k] = cap
            if cap == 0:
                zero.append(k)
    except Exception as exc:                               # noqa: BLE001
        zero.append("ERROR:%s" % type(exc).__name__)
    raw_tot = (e.get(AUTH.MAX_SUBMISSIONS_ENV) or "").strip()
    if raw_tot:
        try:
            if int(raw_tot) <= 0:
                zero.append("TOTAL")
        except ValueError:
            zero.append("TOTAL_UNREADABLE")
    rows.append(_row("submission_budgets", not zero,
                     [AUTH.MAX_SUBMISSIONS_ENV, "L5_LIVE_AUTH_MAX_<CLASS>"],
                     "ZERO_BUDGET:%s" % ",".join(zero), budgets=budgets))
    # 16. Win-Win wiring: PAIR (phased=2) actually selected, no rival placer
    seed = (e.get("L5_BTC5M_WINWIN_SEED") or "").strip()
    if seed == "ON":
        from src import l5_btc5m_winwin_seed as WW
        cfg = WW.config()
        if cfg == WW.INVALID:
            rows.append(_row("winwin_pair_mode", False,
                             "L5_BTC5M_WINWIN_SEED_PARAMS", "PARAMS_INVALID"))
        else:
            rival = [k for k in WINWIN_EXCLUSIVE if (e.get(k) or "").strip()]
            #: the seed's orders are envelope strategy ACCUMULATE
            from src import l5_btc5m_execution as X_
            strat = X_._strategy_of({"reason": WW.REASON})
            try:
                envd = json.loads(e.get("L5_PERSISTENT_ENVELOPE") or "null")
            except ValueError:
                envd = None
            if isinstance(envd, dict) and strat not in [
                    str(x).upper() for x in envd.get("strategies") or ()]:
                rival.append("ENVELOPE_LACKS_%s" % strat)
            ok = WW.pair_mode(cfg) and not rival
            rows.append(_row(
                "winwin_pair_mode", ok,
                ["L5_BTC5M_WINWIN_SEED", "L5_BTC5M_WINWIN_SEED_PARAMS"],
                ("RIVAL_PLACING_MODE:%s" % ",".join(rival)) if rival
                else "NOT_PAIR_MODE(phased=%s)" % cfg.get("phased"),
                phased=str(cfg.get("phased"))))
    else:
        rows.append(_row("winwin_pair_mode", None, "L5_BTC5M_WINWIN_SEED",
                         note="Win-Win seed mode not selected"))
    # 16b. the controller must be ON: with it off every step is DISABLED
    #      and the Win-Win step never runs
    from src import l5_btc5m_controller as C
    rows.append(_row("controller_on",
                     (e.get(C.CONTROLLER_ENV) or "").strip() == "ON",
                     C.CONTROLLER_ENV, "CONTROLLER_OFF", need="ON"))
    # 16c. TAKER OPENING PAIR (L5_BTC5M_TAKER_OPEN, default OFF): the mode
    #      is always shown; YES with INVALID params, or without an envelope
    #      in force that grants taker_allowed, is a BLOCKER
    def _to():
        from src import l5_btc5m_taker_open as TO
        from src import l5_persistent_mode as PMODE
        cfg = TO.config()
        envs = [TO.ENV, TO.PARAMS_ENV, "L5_PERSISTENT_ENVELOPE"]
        if cfg is None:
            raw = (e.get(TO.ENV) or "")
            rows.append(_row("taker_open_pair", None, envs, mode="OFF",
                             note=("not enabled (only exact YES enables; "
                                   "value set: %r)" % raw[:8]) if raw
                             else "not enabled"))
            return
        why = None
        if cfg == TO.INVALID:
            why = "PARAMS_INVALID"
        else:
            ev = PMODE.envelope(now=now)
            if not (e.get("L5_PERSISTENT_ENVELOPE") or "").strip():
                why = "ENVELOPE_ABSENT"
            elif not ev.get("ok"):
                why = "ENVELOPE_NOT_IN_FORCE:%s" % ev.get("reason")
            elif (ev.get("scope") or {}).get("taker_allowed") is not True:
                why = "ENVELOPE_LACKS_TAKER_ALLOWED"
            elif (e.get("L5_BTC5M_WINWIN_SEED") or "").strip() != "ON":
                why = "WINWIN_SEED_OFF"
        extra = {} if cfg == TO.INVALID else {
            "pair_cap": str(cfg["pair_cap"]),
            "max_open_loss_usd": str(cfg["max_open_loss_usd"]),
            "deadline_s": cfg["deadline_s"], "retries": cfg["retries"],
            "max_qty": str(cfg["max_qty"]),
            "h2_taker_completion_switch": (e.get(
                "L5_BTC5M_TAKER_COMPLETION") or "").strip() == "YES"}
        rows.append(_row("taker_open_pair", why is None, envs, why,
                         mode=TO.mode_label(cfg), **extra))
    guard("taker_open_pair", "L5_BTC5M_TAKER_OPEN", _to)
    # 16d. MAKER-FIRST HYBRID "M" (L5_BTC5M_MAKER_HYBRID, default OFF): the
    #      mode is always shown; YES is a BLOCKER with INVALID params, without
    #      the two-sided Win-Win seed or the v3 pre-validated opening, with
    #      the taker opening pair also on, and -- for its taker fallback or
    #      the D completion -- without an envelope granting taker_allowed
    #      (D also needs the existing completion switch)
    def _mh():
        from src import l5_btc5m_maker_hybrid as MH
        from src import l5_btc5m_winwin_seed as WW
        from src import l5_persistent_mode as PMODE
        cfg = MH.config(e)
        envs = [MH.ENV, MH.PARAMS_ENV, MH.FALLBACK_ENV]
        if cfg is None:
            raw = (e.get(MH.ENV) or "")
            rows.append(_row("maker_hybrid", None, envs, mode="OFF",
                             fallback_switch=(e.get(MH.FALLBACK_ENV) or "")[:8]
                             or None,
                             note=("not enabled (only exact YES enables; "
                                   "value set: %r)" % raw[:8]) if raw
                             else "not enabled"))
            return
        why = None
        if cfg == MH.INVALID:
            why = "PARAMS_INVALID"
        elif (e.get("L5_BTC5M_WINWIN_SEED") or "").strip() != "ON":
            why = "WINWIN_SEED_OFF"
        elif ((e.get("L5_BTC5M_TAKER_OPEN") or "") == "YES"
              and not cfg.get("taker_pair_last_resort")):
            #: H1 runs inside M only as its opt-in last resort
            why = "EXCLUSIVE_WITH_TAKER_OPEN"
        elif (cfg.get("taker_pair_last_resort")
              and (e.get("L5_BTC5M_TAKER_OPEN") or "") != "YES"):
            why = "LAST_RESORT_NEEDS_TAKER_OPEN"
        elif ((e.get("L5_BTC5M_OPEN_PAIR_OR_SKIP") or "").strip() != "ON"
              or (e.get("L5_BTC5M_OPEN_PAIR_PREVALIDATE") or "").strip()
              != "ON"):
            why = "OPEN_PAIR_PREVALIDATE_OFF"
        else:
            _wc = WW.config()
            if _wc == WW.INVALID or not WW.two_sided(_wc):
                why = "WINWIN_TWO_SIDED_OFF"
            elif (MH.fallback_on(e) or cfg.get("completion")
                  or getattr(MH, "cycle_taker_on", lambda _e: False)(e)):
                ev = PMODE.envelope(now=now)
                if not ev.get("ok"):
                    why = "ENVELOPE_NOT_IN_FORCE:%s" % ev.get("reason")
                elif (ev.get("scope") or {}).get("taker_allowed") is not True:
                    why = "ENVELOPE_LACKS_TAKER_ALLOWED"
                elif cfg.get("completion") and (e.get(
                        "L5_BTC5M_TAKER_COMPLETION") or "").strip() != "YES":
                    why = "COMPLETION_SWITCH_OFF"
        extra = {} if cfg == MH.INVALID else {
            k: (str(v) if not isinstance(v, (bool, int, str, list)) else
                [str(x) for x in v] if isinstance(v, list) else v)
            for k, v in cfg.items()}
        rows.append(_row("maker_hybrid", why is None, envs, why,
                         mode=MH.mode_label(cfg, e), **extra))
    guard("maker_hybrid", "L5_BTC5M_MAKER_HYBRID", _mh)
    # 17. private order stream (informational: hints / health log only)
    try:
        from src import l5_btc5m_order_stream as OS
        m = OS.mode()
        rows.append(_row("order_stream_mode", None,
                         ["L5_BTC5M_PRIVATE_ORDER_STREAM",
                          "L5_BTC5M_PRIVATE_ORDER_STREAM_SHADOW"],
                         mode=m.get("mode"),
                         note="informational; never gates submission or "
                              "fill accounting (fills are read by REST)"))
    except Exception as exc:                               # noqa: BLE001
        rows.append(_row("order_stream_mode", None, None,
                         note="ERROR:%s" % type(exc).__name__))
    return rows


def evaluate(*, market: str, now: dt.datetime,
             env: Optional[Mapping[str, str]] = None,
             executor: Any = None, transport: Any = None,
             halt_fn: Any = None,
             require_armed_state: bool = False) -> Dict[str, Any]:
    """Every gate for `market` at `now`, all at once. `env` None reads the
    process environment; a mapping is evaluated EXACTLY (nothing
    inherited)."""
    with _environ(env):
        rows = _gates(market, now, executor=executor, transport=transport,
                      halt_fn=halt_fn,
                      require_armed_state=require_armed_state)
    blockers = [r["gate"] + ":" + str(r["why"]) for r in rows
                if r["ok"] is False]
    return {"ready": not blockers, "market": market,
            "now_utc": now.astimezone(UTC).isoformat(),
            "blockers": blockers, "gates": rows}
