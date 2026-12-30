"""The BTC 5-minute live session: ONE approved window, then stop.

WHAT IT DOES, in order, for the one market named in `L5_BTC5M_MARKET`:

  1. refuses to start a market it has already run (a durable marker);
  2. reads the venue market and runs the EXISTING transport's preflight for
     the 5-minute series, then arms the transport only if the owner's arm
     token is present (`pmus_auth.armed()`) -- exactly as BTC15m arms;
  3. installs the adapter's `owns_venue_order_id` as the transport's
     cancel-ownership test, so a cancel can only name an order this ledger
     recorded;
  4. from the window start to `CANCEL_LEAD_S` before its end, every
     `STEP_S`: reads the shared halt (`L5_HALT_URL`, the same record the
     independent watchdog asserts), the operator halt, and the account-wide
     loss state the BTC15m service publishes; if any refuses or cannot be
     read it cancels its own orders and places nothing; otherwise one
     adapter step, on the public book and the venue-index probability;
  5. cancels every order of its own by exact venue id, re-reading each to a
     terminal state, and disarms the transport;
  6. waits for the venue's own settlement, records it once, reads each of
     its orders back for the venue's commission, compares its inventory
     with the venue's position rows, and emits one session report;
  7. writes the marker and idles. It never chooses another window.

EVERY ORDER STILL SPENDS `claim_btc5m_submission` inside the adapter, so the
owner's approval document for this exact window is required as well.

LABELS. The report states submitted, filled, cancelled, settled. Settlement
P&L is settlement arithmetic on the venue's confirmed fills minus the
venue's own commission; it is "realized" only once the venue has credited
the redemption, and the report says so. An order the transport refused
because it was disarmed is reported as WOULD_SUBMIT and never as a trade.
"""
from __future__ import annotations

import hashlib
import datetime as dt
import json
import os
import threading
import time
import urllib.request
from decimal import Decimal, InvalidOperation
from src import l5_origin as ORIGIN
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from src import l5_venue_constraints as VC
from src import l5_matched_verification as MV
from src import l5_btc5m_controller as C
from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WWS
from src import l5_persistent_mode as PMODE
from src import l5_btc5m_runtime_arm as RTARM
from src import l5_shared_reservation as RESV
from src import l5_account_canonical as CANON
from src import l5_account_snapshot as SNAP
from src import l5_arm_reserve_allowlist as RALLOW
from src import l5_venue_authoritative as VAUTH
from src import l5_live_safety as SAFE
from src import l5_order_registry_server as REG
from src import l5_live_authorization as AUTH
from src import l5_asset_spec as ASPEC
from src import l5_btc5m_lifecycle as LC
from src import l5_btc5m_order_stream as OSTREAM
from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_settle_retry as SRETRY
from src import l5_btc5m_boundary_stop as BSTOP
from src import l5_btc5m_stop_request as SREQ
from src import l5_btc5m_stop_reconcile as SRECON
from src import l5_btc5m_finished_loss as FL
#: THE SETTINGS FINGERPRINT (reporting only) lives in the stage-limits module,
#: which the lane image already ships: there is no module of its own for an
#: image to leave out. Even so its import is not allowed to stop the lane:
#: when it fails the boot line says so (`settings_fingerprint_line`) and
#: everything else is as it was.
try:
    from src import l5_btc5m_stage_limits as SFP
except (KeyboardInterrupt, SystemExit):
    raise
except BaseException as _sfp_exc:                              # noqa: BLE001
    SFP = None
    SFP_IMPORT_ERROR: Optional[str] = type(_sfp_exc).__name__
else:
    SFP_IMPORT_ERROR = None

D = Decimal
UTC = dt.timezone.utc
#: `L5_ASSET_SPEC` unset => btc5m => 300.0, the historical value.
ASSET_SPEC = ASPEC.selected("btc5m")
WINDOW_S = float(ASSET_SPEC.window_s)
STEP_S = 5.0

#: ---------------- STEP LOG: the executor's evaluation blocks (report only).
#: The executor puts `action_eval`, `no_avg_down_arm` and `lock_grow` at the
#: top level of its step report, and the STEP log below never carried them:
#: with L5_BTC5M_ACTION_EVAL=SHADOW the evaluator ran every step and its
#: verdict was thrown away, and a window's A/B arm could only be inferred
#: from the slug. Exact spelling YES adds the three keys to EVERY STEP line.
#: Anything else, or unset: the STEP line is built exactly as before.
#:
#: Nothing is computed here. The evaluator runs only where it always ran,
#: inside decide() and only with L5_BTC5M_ACTION_EVAL=SHADOW; this switch
#: copies what the executor already reported, after the step's orders were
#: placed. A key the executor did not report is logged as null (with YES
#: and the evaluator off, `action_eval` is null on every line), so a line
#: says whether the switch was on. It never changes a decision or an order,
#: and it never raises: a block that cannot be built is logged as
#: {"error": <exception type>}.
#:
#: `action_eval` is logged COMPACT (schema v1, ~1 KB instead of ~3 KB):
#: headline figures, then `best` (the evaluator's chosen action, with
#: chosen_for when the risk tie-break chose it), `best_guarantee` and
#: `lock_growing` with value by source and risk, and `top` (the three best
#: feasible actions by EV, value and guarantee change only). Decimal
#: strings are normalised (trailing zeros dropped, at most 8 places).
#: Candidate keys: px price, pf fill probability, src = value by source
#: {trade, reward, rebate, cont, naive}, risk = risk if filled {d_guar,
#: guar_after, exp_d_guar, d_es, d_var, capital, d_unm}, hard/static =
#: hard and static blocks, cont = the continuation cell when credited.
STEP_LOG_EVAL_ENV = "L5_BTC5M_STEP_LOG_EVAL"
STEP_LOG_EVAL_KEYS = ("action_eval", "no_avg_down_arm", "lock_grow")
STEP_LOG_EVAL_SCHEMA = 1
_SLE_Q = Decimal("0.00000001")
_SLE_VALUE = (("trade", "ev_trading"), ("reward", "ev_reward"),
              ("rebate", "ev_rebate"), ("cont", "ev_continuation"),
              ("naive", "ev_naive_at_placement_mid"))
_SLE_RISK = (("d_guar", "d_guaranteed"), ("guar_after", "guaranteed_after"),
             ("exp_d_guar", "expected_d_guaranteed"),
             ("d_es", "d_expected_shortfall"), ("d_var", "d_variance"),
             ("capital", "capital"), ("d_unm", "d_unmatched_qty"))


def step_log_eval_on() -> bool:
    return (os.environ.get(STEP_LOG_EVAL_ENV) or "").strip() == "YES"


def _sle_num(v: Any) -> Any:
    """A decimal figure as a short plain string; anything else as text."""
    if v is None or isinstance(v, bool):
        return v
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return str(v)
    if not d.is_finite():
        return str(v)
    if d.as_tuple().exponent < -8:
        d = d.quantize(_SLE_Q)
    out = format(d.normalize(), "f")
    return "0" if out in ("-0", "0") else out


def _sle_plain(v: Any, depth: int = 0) -> Any:
    """JSON-safe copy: str keys, str/int/float/bool/None leaves."""
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if depth > 6:
        return str(v)
    if isinstance(v, Mapping):
        return {str(k): _sle_plain(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_sle_plain(x, depth + 1) for x in v]
    return str(v)


def _sle_cand(c: Any, full: bool) -> Any:
    if not isinstance(c, Mapping):
        return _sle_plain(c)
    out: Dict[str, Any] = {"kind": c.get("kind"), "ev": _sle_num(c.get("ev"))}
    if c.get("kind") == "HOLD":
        return out
    out.update(side=c.get("side"), px=_sle_num(c.get("price")),
               qty=_sle_num(c.get("qty")),
               worst_after=_sle_num(c.get("worst_after")))
    val = c.get("value") if isinstance(c.get("value"), Mapping) else {}
    risk = (c.get("risk_if_filled")
            if isinstance(c.get("risk_if_filled"), Mapping) else {})
    if full:
        out["pf"] = _sle_num(c.get("fill_prob"))
        out["src"] = {k: _sle_num(val.get(f)) for k, f in _SLE_VALUE
                      if f in val}
        out["risk"] = {k: _sle_num(risk.get(f)) for k, f in _SLE_RISK
                       if f in risk}
        if isinstance(val.get("continuation"), Mapping):
            out["cont"] = _sle_plain(val["continuation"])
        if c.get("chosen_for") is not None:
            out["chosen_for"] = str(c["chosen_for"])
    else:
        out["d_guar"] = _sle_num(risk.get("d_guaranteed"))
    out["hard"] = [str(x) for x in c.get("hard_blocks") or ()]
    out["static"] = [str(x) for x in c.get("static_blocks") or ()]
    return out


def compact_action_eval(a: Any) -> Any:
    """The executor's `action_eval` summary in the compact logged form
    (schema STEP_LOG_EVAL_SCHEMA). Pure; reads `a`, never mutates it."""
    if not isinstance(a, Mapping):
        return _sle_plain(a)
    out: Dict[str, Any] = {"v": STEP_LOG_EVAL_SCHEMA}
    for k in ("why", "error"):
        if a.get(k) is not None:
            out[k] = str(a[k])
    if isinstance(a.get("fair"), Mapping):
        out["fair"] = {str(s): _sle_num(x) for s, x in a["fair"].items()}
    for k in ("worst_before",):
        if k in a:
            out[k] = _sle_num(a[k])
    for k in ("n_candidates", "n_positive", "blocked_positive",
              "hard_blocked_guarantee"):
        if k in a:
            out[k] = _sle_plain(a[k])
    for k in ("best", "best_guarantee", "lock_growing"):
        if k in a:
            out[k] = (None if a[k] is None else _sle_cand(a[k], True))
    if "top" in a:
        out["top"] = [_sle_cand(c, False) for c in list(a["top"] or ())[:3]]
    return out


def dynamic_sizing_step_fields(rep: Any) -> Dict[str, Any]:
    """`dynamic_sizing` (compact) and `fixed_counterfactual` for the STEP
    line, or {} when absent. Carries only sizing numbers, sides, prices and
    reasons (no account or credential fields). Never raises."""
    try:
        ds = rep.get("dynamic_sizing") if isinstance(rep, Mapping) else None
        if not isinstance(ds, Mapping):
            return {}
        body = {k: v for k, v in ds.items() if k != "fixed_counterfactual"}
        body["orders"] = [{k: v for k, v in (o or {}).items()
                           if k != "taker_eval"}
                          for o in ds.get("orders") or []]
        return {"dynamic_sizing": _sle_plain(body),
                "fixed_counterfactual": _sle_plain(
                    ds.get("fixed_counterfactual") or [])}
    except Exception as exc:                                   # noqa: BLE001
        return {"dynamic_sizing": {"error": type(exc).__name__}}


#: the order reason adaptive completion stamps on its own completions
#: (src/l5_btc5m_adaptive_completion.AC_REASON; pinned by a test so the
#: runner's import surface stays unchanged).
AC_ORDER_REASON = "ADAPTIVE_COMPLETION"

_AC_TRACE_KEYS = ("action", "why", "target", "price", "qty", "p_up",
                  "unmatched", "ev_inventory", "ev_hold", "ev_reprice",
                  "payoff_hold", "hold_order")
_AC_CAND_KEYS = ("price", "rung", "p_fill", "ev", "payoff_if_filled",
                 "refused")


def _ac_dec(v: Any) -> Optional[Decimal]:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def adaptive_completion_step_fields(rep: Any) -> Dict[str, Any]:
    """ADAPTIVE COMPLETION (arm A/B) on the STEP line. LOGGING ONLY.

    Present only when the executor reported `adaptive_completion_arm`
    (L5_BTC5M_ADAPTIVE_COMPLETION set), so an unset build logs
    byte-identically. The trace (arm B only) is copied field by field:
    reason, action, proposed price/qty, hold EV vs reprice EV, each
    candidate's fill probability and budget headroom, and the outcome of
    this step's AC orders. Order ids are never copied -- cancels are
    reported as reasons and counts. Never raises."""
    try:
        if not isinstance(rep, Mapping) or not isinstance(
                rep.get("adaptive_completion_arm"), Mapping):
            return {}
        arm = _sle_plain(rep["adaptive_completion_arm"])
        out: Dict[str, Any] = {"adaptive_completion_arm": arm}
        tr = rep.get("adaptive_completion")
        if not isinstance(tr, Mapping):
            return out
        t: Dict[str, Any] = {k: _sle_plain(tr.get(k)) for k in _AC_TRACE_KEYS
                             if k in tr}
        budget = _ac_dec(arm.get("budget_usd"))
        t["budget_usd"] = arm.get("budget_usd")
        cands = []
        for c in tr.get("candidates") or ():
            if not isinstance(c, Mapping):
                continue
            row = {k: _sle_plain(c.get(k)) for k in _AC_CAND_KEYS}
            pay = c.get("payoff_if_filled")
            worst = (min((d for d in (_ac_dec(v) for v in pay.values())
                          if d is not None), default=None)
                     if isinstance(pay, Mapping) else None)
            #: how much of the per-completion loss budget is left if this
            #: candidate fills: budget + worst settlement payoff
            row["budget_remaining_usd"] = (
                None if budget is None or worst is None
                else str(budget + worst))
            cands.append(row)
        t["candidates"] = cands
        cancels = [c for c in tr.get("cancels") or ()
                   if isinstance(c, Mapping)]
        t["cancels"] = [c.get("why") for c in cancels]
        sent_ids = set()
        for c in rep.get("cancelled") or ():
            if isinstance(c, Mapping):
                sent_ids.update(str(c.get(k)) for k in
                                ("id", "client_order_id", "venue_order_id")
                                if c.get(k) is not None)
        t["cancels_sent"] = sum(1 for c in cancels
                                if str(c.get("id")) in sent_ids)

        def mine(o):
            return isinstance(o, Mapping) and o.get("reason") == \
                AC_ORDER_REASON

        outcome = [{"side": o.get("side"), "price": o.get("price"),
                    "qty": o.get("qty"), "outcome": "PLACED"}
                   for o in rep.get("placed") or () if mine(o)]
        outcome += [{"side": o.get("side"), "price": o.get("price"),
                     "qty": o.get("qty"),
                     "outcome": "NOT_SENT:%s" % (o.get("blocked_by"),)}
                    for o in rep.get("would_submit") or () if mine(o)]
        for r in rep.get("refused") or ():
            o = r.get("order") if isinstance(r, Mapping) else None
            if mine(o):
                outcome.append({"side": o.get("side"),
                                "price": _sle_plain(o.get("price")),
                                "qty": _sle_plain(o.get("qty")),
                                "outcome": "REFUSED:%s" % (r.get("reason"),)})
        t["orders"] = _sle_plain(outcome)
        out["adaptive_completion"] = t
        return out
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"adaptive_completion_log_error": type(exc).__name__}


_WW_ROW_KEYS = ("side", "decision", "reason", "role", "cand_px",
                "cand_qty", "px", "qty", "fair_used", "ev_tried", "own_bid",
                "own_ask", "mid_value", "payoff_after", "pair_cost_all_in")
_WW_TOP_KEYS = ("kept", "of", "n", "p_up", "band", "payoff_before", "error")


#: markout horizons (seconds after an own fill) matured at step granularity
WW_MARKOUT_S = (10, 30, 60)
WW_ACCUM_REASON = "ACCUMULATE_EXTEND"     # == controller.ACCUM_REASON (test)
_WW_MAX_TRACKED = 64


def ww_cluster_id(market: Any, side: Any, role: Any, cand_px: Any) -> str:
    """Deterministic join key of one PROPOSAL: the same candidate (window,
    side, role, candidate price) re-proposed on later steps keeps the same
    id, so repeated proposals cluster. A hash of public values only; no
    order or account identifiers enter it."""
    raw = "%s|%s|%s|%s" % (market, side, role, cand_px)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _ww_mid(book: Any, side: Any) -> Optional[Decimal]:
    try:
        bid, ask = _ac_dec(book.get("bid")), _ac_dec(book.get("ask"))
        if bid is None or ask is None:
            return None
        m = (bid + ask) / 2
        return m if side == "UP" else Decimal(1) - m
    except Exception:                                          # noqa: BLE001
        return None


def _ww_own_ask(book: Any, side: Any) -> Optional[Decimal]:
    try:
        bid, ask = _ac_dec(book.get("bid")), _ac_dec(book.get("ask"))
        if side == "UP":
            return ask
        return None if bid is None else Decimal(1) - bid
    except Exception:                                          # noqa: BLE001
        return None


def _q4(v: Any) -> Optional[str]:
    d = _ac_dec(v)
    return None if d is None else format(
        d.quantize(Decimal("0.0001")).normalize(), "f")


WW_SET_LOG_KEYS = ("position_build", "prepair", "prepair_coverage", "combined_adds", "set_legs", "set_precheck", "rollback",
                   "completion_reprice",
                   "kept_prices", "why", "placed_kinds", "losscap",
                   "losscap_config", "size_aware", "open_room_shrink")


def winwin_set_step_fields(rep: Any) -> Dict[str, Any]:
    """ATOMIC SET + COMPLETION REPRICE trace on the STEP line. LOGGING ONLY.

    `_winwin_set_step` writes set_legs / set_precheck / rollback (and each
    leg's rolled_back / rollback_pending outcome) and the completion-reprice
    decision (side, old px, new px, reason, cancel state) into
    report["winwin"]; before 2026-12-13 none of it reached the emitted
    record. Present only when the executor wrote at least one of those keys,
    so other builds and other modes log byte-identically. Never raises."""
    try:
        tr = rep.get("winwin") if isinstance(rep, Mapping) else None
        if not isinstance(tr, Mapping) or not any(
                k in tr for k in ("position_build", "prepair", "prepair_coverage", "combined_adds", "set_legs", "set_precheck", "rollback",
                                  "completion_reprice", "losscap_config",
                                  "open_room_shrink")):
            return {}
        out = {k: _sle_plain(tr.get(k)) for k in WW_SET_LOG_KEYS if k in tr}
        out["rollback_pending"] = [
            l_.get("client_order_id") for l_ in (tr.get("set_legs") or ())
            if isinstance(l_, Mapping)
            and l_.get("outcome") == "rollback_pending"]
        return {"winwin_set": out}
    except Exception as exc:                            # noqa: BLE001
        return {"winwin_set": {"error": type(exc).__name__}}


def execution_resolution_doc(env: Optional[Mapping[str, str]] = None
                             ) -> Dict[str, Any]:
    """What the code RESOLVES for the execution corrections, from the same
    functions the step calls (not the raw variables). Reporting only; absent
    unless L5_BTC5M_RACED_FILL_RECOVERY, L5_BTC5M_OPEN_ROOM_SHRINK or
    L5_BTC5M_PROGRESSIVE_OPEN is set, so other configurations log as before."""
    from src import l5_btc5m_winwin_seed as _WS
    from src import l5_btc5m_order_stream as _OS
    from src import l5_btc5m_maker_hybrid as _MHM
    e = os.environ if env is None else env
    if not any((e.get(k) or "").strip() for k in (
            X.RACED_FILL_RECOVERY_ENV, X.OPEN_ROOM_SHRINK_ENV,
            _WS.PROGRESSIVE_OPEN_ENV, *X.OPEN_EXPERIMENTS,
            X.INVENTORY_FIRST_ENV)):
        return {}
    try:
        pg = _WS.progressive_stages(e)
        er = _MHM.early_recovery_cfg(e)
        return {"execution_resolved": {
            **{key: e.get(key) == "ON" for key in X.OPEN_EXPERIMENTS if key in e},
            # INVENTORY FIRST PROMOTION: the selector and what it resolves
            **({X.INVENTORY_FIRST_ENV: X.inventory_first_on(e),
                "inventory_first": X.inventory_first_doc(e)}
               if X.INVENTORY_FIRST_ENV in e else {}),
            "raced_fill_recovery": X.raced_fill_recovery_on(e),
            "open_room_shrink": X.open_room_shrink_on(e),
            "progressive_open": (None if pg is None else "INVALID"
                                 if pg == _WS.INVALID else [str(x) for x in pg]),
            "adaptive_open_size": _WS.adaptive_open_on(e),
            "open_qty": str(_WS.open_qty(e)),
            "open_qty_strict": _WS.open_qty_strict(e),
            "private_order_stream_mode": _OS.mode(e).get("mode"),
            "early_recovery": (None if er is None else {
                k: str(v) for k, v in dict(er).items()}),
            "loss_open_retain_budget_usd": (
                None if _WS.loss_open_retain_budget(e) is None
                else str(_WS.loss_open_retain_budget(e)))}}
    except Exception as exc:                                   # noqa: BLE001
        return {"execution_resolved": {"error": type(exc).__name__}}


def open_candidate_step_fields(rep: Any) -> Dict[str, Any]:
    """OPENING CANDIDATE trace on the STEP line (L5_BTC5M_OPEN_MIN_DELAY_S,
    L5_BTC5M_OPEN_MAX_SPREAD_TICKS, L5_BTC5M_FB_FAST_CANCEL_CONFIRM,
    L5_BTC5M_OPEN_ATTRIBUTION). LOGGING ONLY. `open_gate` is the step's gate
    verdict (hold reason, spread, book age), `open_attr` the per-window
    attribution. Each is absent unless the executor wrote it, so with the
    switches unset the STEP record is byte-identical. Never raises."""
    try:
        if not isinstance(rep, Mapping):
            return {}
        out = {k: _sle_plain(rep.get(k)) for k in ("open_gate", "open_attr")
               if isinstance(rep.get(k), Mapping)}
        ww = rep.get("winwin")
        if isinstance(ww, Mapping) and ww.get("patient_kept"):
            #: PATIENT MAKER: the missing opening leg kept at its original
            #: price instead of an upward re-price this step
            out["open_patient_kept"] = _sle_plain(ww.get("patient_kept"))
        for k in ("kept_valid_resting", "keep_valid_resting_error",
                  "fill_reassess_measure"):
            #: KEEP VALID RESTING (L5_BTC5M_KEEP_VALID_RESTING; absent unset)
            if isinstance(ww, Mapping) and ww.get(k):
                out[k] = _sle_plain(ww.get(k))
        if isinstance(ww, Mapping) and isinstance(
                ww.get("open_keep_partial"), Mapping):
            #: OPENING PARTIAL-FILL QUEUE PRESERVATION
            #: (L5_BTC5M_OPEN_KEEP_PARTIAL=ON only): the step's verdict
            out["open_keep_partial"] = _sle_plain(ww.get("open_keep_partial"))
        return out
    except Exception as exc:                            # noqa: BLE001
        return {"open_candidate": {"error": type(exc).__name__}}


def winwin_dyn_step_fields(rep: Any) -> Dict[str, Any]:
    """DYNAMIC INVENTORY trace on the STEP line. LOGGING ONLY. Present only
    when L5_BTC5M_DYNAMIC_INVENTORY is ON (the executor then writes
    `dynamic_inventory` into report["winwin"]); otherwise the STEP record is
    byte-identical. Never raises."""
    try:
        tr = rep.get("winwin") if isinstance(rep, Mapping) else None
        if not isinstance(tr, Mapping) or not any(
                k in tr for k in ("dynamic_inventory", "mo_money")):
            return {}
        out = {k: _sle_plain(tr.get(k)) for k in
               ("why", "sizing", "admission", "seed_set", "placed_kinds",
                "engine", "base", "choice", "candidates", "be_candidate",
                "rest_scoring", "would_cancel", "open_model_gap", "c7",
                "completion_payoff", "cheap_ladder", "size_aware",
                "open_reject_retry", "open_reject_stop", "open_fast_pair",
                "simple_rules", "mo_money")
               if k in tr}
        return {"winwin_dyn": out}
    except Exception as exc:                            # noqa: BLE001
        return {"winwin_dyn": {"error": type(exc).__name__}}


def asym_accum_step_fields(rep: Any) -> Dict[str, Any]:
    """CONTROLLED ASYMMETRIC ACCUMULATION trace (src/l5_btc5m_asym_accum.py) on the STEP line: reversal
    counter, asymmetry ratio, floor/best before and after, sizing decision and reason. LOGGING ONLY. Present
    only when the cheap ladder wrote `asym` (L5_BTC5M_ASYM_ACCUM set); otherwise the STEP record is
    byte-identical. Never raises."""
    try:
        tr = rep.get("winwin") if isinstance(rep, Mapping) else None
        cl = tr.get("cheap_ladder") if isinstance(tr, Mapping) else None
        if not isinstance(cl, Mapping) or not isinstance(cl.get("asym"), Mapping):
            return {}
        return {"asym_accum": _sle_plain(cl.get("asym"))}
    except Exception as exc:                            # noqa: BLE001
        return {"asym_accum": {"error": type(exc).__name__}}


def winwin_open_filter_step_fields(rep: Any) -> Dict[str, Any]:
    """OPENING FAST-MOVE FILTER trace on the STEP line. LOGGING ONLY.
    Present only when L5_BTC5M_OPEN_FASTMOVE_FILTER=ON (the executor then
    writes `open_fastmove` into report["winwin"]); otherwise the STEP record
    is byte-identical. Never raises."""
    try:
        tr = rep.get("winwin") if isinstance(rep, Mapping) else None
        if not isinstance(tr, Mapping) or "open_fastmove" not in tr:
            return {}
        return {"winwin_open_filter": {"decision": _sle_plain(tr.get("why")),
                                       **_sle_plain(tr["open_fastmove"])}}
    except Exception as exc:                            # noqa: BLE001
        return {"winwin_open_filter": {"error": type(exc).__name__}}


def exec_corrections_step_fields(rep: Any) -> Dict[str, Any]:
    """Exec corrections #1/#2 trace on the STEP line. LOGGING ONLY. Present
    only when the executor reported a pre-send abort
    (L5_BTC5M_PRESEND_BOOK_REFRESH) or an opening sibling resync
    (L5_BTC5M_OPEN_SIBLING_RESYNC); otherwise the STEP record is
    byte-identical. Never raises."""
    try:
        out: Dict[str, Any] = {}
        if not isinstance(rep, Mapping):
            return out
        if rep.get("presend_aborted"):
            out["presend_aborted"] = _sle_plain(rep.get("presend_aborted"))
        if rep.get("presend_aborted_redecided"):
            #: OPENING PRE-SEND RE-DECIDE (flag only): the first attempt's
            #: refusals, re-decided and sent in the same step
            out["presend_aborted_redecided"] = _sle_plain(
                rep.get("presend_aborted_redecided"))
        tr = rep.get("winwin")
        if isinstance(tr, Mapping):
            for k in ("open_sibling_resync", "presend_aborted_set",
                      "open_redecide"):
                if k in tr:
                    out[k] = _sle_plain(tr.get(k))
        return out
    except Exception as exc:                            # noqa: BLE001
        return {"exec_corrections": {"error": type(exc).__name__}}


def winwin_trace_step_fields(rep: Any, state: Optional[Dict[str, Any]] = None,
                             market: Any = None, now: Any = None,
                             book: Any = None) -> Dict[str, Any]:
    """WIN-WIN accumulation candidate trace on the STEP line. LOGGING ONLY.

    Present only when the executor reported `winwin_trace` (Win-Win ON and
    an accumulation add was evaluated) or an order/evidence joined to an
    earlier candidate of this window is still being followed, so other
    builds log byte-identically. Copied by an allow-list of keys (no ids,
    no account data) and capped.

    JOIN KEYS (with `state`, the session's own dict): each candidate gets
    `cluster_id` (ww_cluster_id: same proposal across steps -> same id) and
    `cand_key` = cluster_id:window-step:index. A kept candidate's resulting
    ACCUMULATE order is followed through placed / cancel / fill under its
    cluster_id (`winwin_lifecycle`, with quote age and matured markouts at
    the horizons in WW_MARKOUT_S). A DROPPED candidate whose own-side ask
    later reaches its price is recorded once under `winwin_evidence`,
    labelled EVIDENCE_NOT_FILL: executable evidence, not proof it would
    have filled, and never an own fill. Venue/client order ids are used
    only as in-memory join handles and never written. The settled side is
    never read here (it is joined offline after resolution). Never
    raises."""
    try:
        out: Dict[str, Any] = {}
        tr = rep.get("winwin_trace") if isinstance(rep, Mapping) else None
        st = None
        if isinstance(state, dict):
            st = state.get(str(market))
            if st is None and isinstance(tr, Mapping):
                state.clear()                    # one window at a time
                st = state.setdefault(str(market), {
                    "step": 0, "orders": {}, "dropped": {}, "fills": []})
        t_now = _ac_dec(now)
        bk = book if isinstance(book, Mapping) else {}
        kept_cl: Dict[Any, str] = {}
        if isinstance(tr, Mapping):
            t = {k: _sle_plain(tr.get(k)) for k in _WW_TOP_KEYS if k in tr}
            rows = []
            step = None
            if st is not None:
                st["step"] += 1
                step = st["step"]
            for i, c in enumerate(list(tr.get("candidates") or ())[:4]):
                if not isinstance(c, Mapping):
                    continue
                row = {k: _sle_plain(c.get(k)) for k in _WW_ROW_KEYS
                       if k in c}
                if st is not None:
                    cl = ww_cluster_id(market, c.get("side"), c.get("role"),
                                       c.get("cand_px"))
                    row["cluster_id"] = cl
                    row["cand_key"] = "%s:%d:%d" % (cl, step, i)
                    if c.get("decision") in ("keep", "shrink", "reprice"):
                        kept_cl[(c.get("side"), _q4(c.get("px")))] = cl
                    elif c.get("decision") == "drop" and \
                            cl not in st["dropped"] and \
                            len(st["dropped"]) < _WW_MAX_TRACKED:
                        st["dropped"][cl] = {"side": c.get("side"),
                                             "px": _ac_dec(c.get("cand_px")),
                                             "t": t_now}
                rows.append(row)
            t["candidates"] = rows
            out["winwin_trace"] = t
        if st is None:
            return out
        life: List[Dict[str, Any]] = []
        orders = st["orders"]

        def oid(o):
            for k in ("client_order_id", "id", "venue_order_id"):
                if isinstance(o, Mapping) and o.get(k) is not None:
                    return str(o.get(k))
            return None
        for o in (rep.get("placed") or ()) if isinstance(rep, Mapping) \
                else ():
            if not isinstance(o, Mapping) or \
                    o.get("reason") != WW_ACCUM_REASON:
                continue
            cl = kept_cl.get((o.get("side"), _q4(o.get("price"))))
            h = oid(o)
            if cl is None or h is None or len(orders) >= _WW_MAX_TRACKED:
                continue
            orders[h] = {"cl": cl, "t": t_now, "side": o.get("side")}
            for k2 in ("venue_order_id",):
                if o.get(k2) is not None:
                    orders[str(o.get(k2))] = orders[h]
            life.append({"cluster_id": cl, "event": "PLACED",
                         "side": o.get("side"), "price": _q4(o.get("price")),
                         "qty": _q4(o.get("qty"))})

        def age(rec):
            return (None if t_now is None or rec.get("t") is None
                    else _q4(t_now - rec["t"]))
        for c in (rep.get("cancelled") or ()) if isinstance(rep, Mapping) \
                else ():
            rec = orders.get(oid(c)) if isinstance(c, Mapping) else None
            if rec is None:
                continue
            life.append({"cluster_id": rec["cl"], "event": "CANCEL",
                         "quote_age_s": age(rec),
                         "reason": c.get("refused") or c.get("cancel_error")
                         or ("SENT" if c.get("sent") else "TERMINAL"),
                         "filled": _q4(c.get("filled"))})
        for f in (rep.get("fills") or ()) if isinstance(rep, Mapping) \
                else ():
            rec = orders.get(oid(f)) if isinstance(f, Mapping) else None
            if rec is None:
                continue
            mid = _ww_mid(bk, rec["side"])
            life.append({"cluster_id": rec["cl"], "event": "FILL",
                         "quote_age_s": age(rec), "price": _q4(f.get("price")),
                         "qty": _q4(f.get("qty")), "mid_at_fill": _q4(mid)})
            if len(st["fills"]) < _WW_MAX_TRACKED:
                st["fills"].append({"cl": rec["cl"], "side": rec["side"],
                                    "t": t_now, "px": _ac_dec(f.get("price")),
                                    "done": []})
        for fr in st["fills"]:
            if t_now is None or fr["t"] is None:
                continue
            for hz in WW_MARKOUT_S:
                el = t_now - fr["t"]
                if hz in fr["done"] or el < hz:
                    continue
                fr["done"].append(hz)
                mid = _ww_mid(bk, fr["side"])
                life.append({"cluster_id": fr["cl"], "event": "MARKOUT",
                             "horizon_s": hz, "elapsed_s": _q4(el),
                             "mid": _q4(mid),
                             "markout_per_ct": None if mid is None or
                             fr["px"] is None else _q4(mid - fr["px"])})
        if life:
            out["winwin_lifecycle"] = life
        evid = []
        for cl, d in st["dropped"].items():
            if d.get("seen") or d["px"] is None:
                continue
            ask = _ww_own_ask(bk, d["side"])
            if ask is not None and ask <= d["px"] and t_now is not None \
                    and d["t"] is not None and t_now > d["t"]:
                d["seen"] = True
                evid.append({"cluster_id": cl, "side": d["side"],
                             "cand_px": _q4(d["px"]), "own_ask": _q4(ask),
                             "after_s": _q4(t_now - d["t"]),
                             "label": "EVIDENCE_NOT_FILL"})
        if evid:
            out["winwin_evidence"] = evid
        return out
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"winwin_trace_log_error": type(exc).__name__}


def winwin_trace_window_summary(events: Iterable[Mapping[str, Any]]
                                ) -> Dict[str, Any]:
    """Per-window SESSION_REPORT summary of the STEP lines' `winwin_trace`:
    steps, candidates evaluated / kept, and counts by decision, reason and
    role. {} when no STEP line carried one. No ids. Never raises."""
    try:
        steps = [e.get("winwin_trace") for e in events
                 if e.get("kind") == "L5_BTC5M_STEP"
                 and isinstance(e.get("winwin_trace"), Mapping)]
        if not steps:
            return {}
        cnt: Dict[str, Dict[str, int]] = {"decisions": {}, "reasons": {},
                                          "roles": {}}
        n = kept = 0
        for t in steps:
            n += int(t.get("of") or 0)
            kept += int(t.get("kept") or 0)
            for c in t.get("candidates") or ():
                if not isinstance(c, Mapping):
                    continue
                for k, f in (("decisions", "decision"), ("reasons", "reason"),
                             ("roles", "role")):
                    v = str(c.get(f))
                    cnt[k][v] = cnt[k].get(v, 0) + 1
        clusters: Dict[str, Dict[str, Any]] = {}
        for t in steps:
            for c in t.get("candidates") or ():
                if isinstance(c, Mapping) and c.get("cluster_id"):
                    k = clusters.setdefault(str(c["cluster_id"]), {
                        "side": c.get("side"), "role": c.get("role"),
                        "cand_px": c.get("cand_px"), "proposals": 0,
                        "decisions": {}})
                    k["proposals"] += 1
                    v = str(c.get("decision"))
                    k["decisions"][v] = k["decisions"].get(v, 0) + 1
        life: Dict[str, int] = {}
        evid = 0
        for e in events:
            if e.get("kind") != "L5_BTC5M_STEP":
                continue
            for r in e.get("winwin_lifecycle") or ():
                if isinstance(r, Mapping):
                    v = str(r.get("event"))
                    life[v] = life.get(v, 0) + 1
            evid += len(e.get("winwin_evidence") or ())
        return {"winwin_trace": dict(
            steps=len(steps), candidates=n, kept=kept, **cnt,
            clusters=dict(list(sorted(clusters.items()))[:16]),
            n_clusters=len(clusters), lifecycle=life,
            evidence_not_fill=evid)}
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"winwin_trace": {"error": type(exc).__name__}}


def adaptive_completion_window_summary(events: Iterable[Mapping[str, Any]],
                                       mine: Mapping[str, Mapping[str, Any]]
                                       ) -> Dict[str, Any]:
    """Per-window SESSION_REPORT summary. {} unless a STEP line of this
    session carried `adaptive_completion_arm`. No ids. Never raises."""
    try:
        steps = [e for e in events if e.get("kind") == "L5_BTC5M_STEP"
                 and isinstance(e.get("adaptive_completion_arm"), Mapping)]
        if not steps:
            return {}
        actions: Dict[str, int] = {}
        whys: Dict[str, int] = {}
        for e in steps:
            tr = e.get("adaptive_completion")
            if isinstance(tr, Mapping):
                a, w = str(tr.get("action")), str(tr.get("why"))
                actions[a] = actions.get(a, 0) + 1
                whys[w] = whys.get(w, 0) + 1
        orders = [{"side": r.get("side"), "price": r.get("price"),
                   "qty": r.get("qty"), "filled_qty": r.get("filled_qty"),
                   "state": r.get("state")}
                  for _, r in sorted(mine.items())
                  if r.get("reason") == AC_ORDER_REASON]
        return {"adaptive_completion": {
            "arm": _sle_plain(steps[-1]["adaptive_completion_arm"]),
            "steps": len(steps), "actions": actions, "whys": whys,
            "orders": orders}}
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"adaptive_completion": {"error": type(exc).__name__}}


#: ---------------- PROFIT A/B/C TRACE on the STEP line. LOGGING ONLY.
#: The executor already computes, per step, the window's A/B/C arm
#: (`profit_abc_arm`), every profit-lock verdict (`profit_lock`: floor,
#: high-water, gate verdict, veto reason) and the profit-funded
#: accumulation trace (`profit_accum`: why, proposed C order, vetoes,
#: placed). The STEP line never carried them, so C activation and
#: PROFIT_ACCUM attribution were inferred. This copies them, compacted,
#: AFTER the step's orders were placed. Absent when none of the three was
#: reported (flags unset: the line is byte-identical). No ids. It never
#: raises: a failure logs {"error": <type>} and counts PROFIT_TRACE_STATS.
PROFIT_TRACE_SCHEMA = 1
PROFIT_TRACE_STATS = {"errors": 0}
_PT_LOCK_KEYS = ("hw", "floor_before", "floor_after", "required_floor",
                 "retain_frac", "locked", "justified", "ev", "why")
_PT_ORDER_KEYS = ("side", "price", "qty", "reason")


def _pt_order(o: Any) -> Any:
    if not isinstance(o, Mapping):
        return None
    return {k: _sle_plain(o.get(k)) for k in _PT_ORDER_KEYS}


def _profit_trace(rep: Mapping[str, Any]) -> Dict[str, Any]:
    arm = rep.get("profit_abc_arm")
    out: Dict[str, Any] = {
        "v": PROFIT_TRACE_SCHEMA,
        "arm": arm.get("arm") if isinstance(arm, Mapping) else None,
        "mode": arm.get("mode") if isinstance(arm, Mapping) else None}
    locks = []
    for v in rep.get("profit_lock") or ():
        if not isinstance(v, Mapping):
            continue
        det = v.get("detail") if isinstance(v.get("detail"), Mapping) else {}
        locks.append({
            "ok": v.get("ok"), "reason": v.get("reason"),
            "side": v.get("side"), "price": _sle_plain(v.get("price")),
            "qty": _sle_plain(v.get("qty")),
            **{k: _sle_plain(det[k]) for k in _PT_LOCK_KEYS if k in det}})
    out["lock"] = locks
    hws = [l["hw"] for l in locks if l.get("hw") is not None]
    out["high_water"] = hws[-1] if hws else None
    fls = [l["floor_before"] for l in locks
           if l.get("floor_before") is not None]
    out["floor"] = fls[-1] if fls else None
    out["gate"] = ("NONE" if not locks else
                   "PASS" if all(l.get("ok") for l in locks) else "VETO")
    out["vetoes"] = [l.get("reason") for l in locks if not l.get("ok")]
    pa = rep.get("profit_accum")
    if isinstance(pa, Mapping):
        acc: Dict[str, Any] = {
            k: _sle_plain(pa.get(k)) for k in (
                "why", "class", "budget", "hw", "placed_kind",
                "placed_class", "forbidden") if k in pa}
        acc["proposed"] = _sle_plain(pa.get("proposed"))
        acc["placed"] = bool(pa.get("placed"))
        acc["kept"] = "kept" in pa
        acc["cancelled"] = "cancelled" in pa
        acc["vetoed"] = [{k: _sle_plain(x.get(k)) for k in (
            "kind", "class", "side", "price", "qty", "reason")}
            for x in pa.get("vetoed") or () if isinstance(x, Mapping)]
        acc["skipped"] = [{k: _sle_plain(x.get(k)) for k in (
            "kind", "class", "side", "price", "qty", "reason")}
            for x in pa.get("skipped") or () if isinstance(x, Mapping)]
        acc["placed_order"] = [
            _pt_order(p) for p in rep.get("placed") or ()
            if isinstance(p, Mapping) and p.get("reason") == "PROFIT_ACCUM"]
        acc["refused_order"] = [
            dict(_pt_order(r.get("order")) or {}, veto=r.get("reason"))
            for r in rep.get("refused") or ()
            if isinstance(r, Mapping) and isinstance(r.get("order"), Mapping)
            and r["order"].get("reason") == "PROFIT_ACCUM"]
        out["accum"] = acc
    else:
        out["accum"] = None
    return out


def profit_trace_step_fields(rep: Any) -> Dict[str, Any]:
    """{"profit_trace": ...} when the executor reported a profit A/B/C arm,
    a profit-lock verdict or a profit-accumulation trace; {} otherwise.
    Pure; never raises; reads `rep`, never mutates it."""
    try:
        if not isinstance(rep, Mapping) or not any(
                k in rep for k in ("profit_abc_arm", "profit_lock",
                                   "profit_accum")):
            return {}
        return {"profit_trace": _profit_trace(rep)}
    except Exception as exc:                                   # noqa: BLE001
        try:
            PROFIT_TRACE_STATS["errors"] += 1
        except Exception:                                      # noqa: BLE001
            pass
        return {"profit_trace": {"error": type(exc).__name__}}


def step_log_eval_fields(rep: Any) -> Dict[str, Any]:
    """The extra STEP-log keys, or {} when the switch is off. Pure apart
    from the one environment read; never raises."""
    try:
        if not step_log_eval_on():
            return {}
        src = rep if isinstance(rep, Mapping) else {}
        out: Dict[str, Any] = {}
        for k in STEP_LOG_EVAL_KEYS:
            try:
                v = src.get(k)
                out[k] = (None if v is None else
                          compact_action_eval(v) if k == "action_eval"
                          else _sle_plain(v))
            except Exception as exc:                    # noqa: BLE001
                out[k] = {"error": type(exc).__name__}
        return out
    except Exception as exc:                            # noqa: BLE001
        #: REPORTING MUST NEVER BREAK TRADING
        return {"step_log_eval_error": type(exc).__name__}

#: SECONDS LEFT AT WHICH THE LATE-WINDOW DECISION BLOCK IS LOGGED.
#:
#: 45 because that is exactly where the two settlement-variance
#: estimators start to differ: at and above it they agree to three
#: decimals, below it the shipped linear ramp is up to 12x too wide in sd
#: (see src/l5_btc_reference and tests/test_l5_btc_reference_exact_
#: variance.py). Logging the whole window would be mostly rows in which
#: the comparison is identically zero.
#:
#: VOLUME: the loop steps every STEP_S, so this is ceil(45/5) = 9 extra
#: lines per 5-minute window, ~108/hour, ~2,600/day. It adds no venue
#: call, no file, no volume and no order-path branch.
LATE_LOG_S = 45.0

#: STAY RESIDENT AND DISARMED WHEN THE ENVELOPE WILL NOT PERMIT TRADING.
#: OFF unless exactly "YES".
#:
#: WHAT HAPPENS TODAY. `persistent_gate` returns exit=True for any
#: envelope refusal and the loop does `return 0`, so the PROCESS ENDS.
#: `serve_fills` runs on a daemon thread, so the registry dies with it.
#: Observed: l5-btc5m-live exited 2026-11-17T23:05Z on ENVELOPE_EXPIRED
#: with code 0 -- a designed dead-man, which Railway reports as CRASHED
#: -- and has been down since. Every watchdog sweep that day read
#: `l5-btc5m-live...:8090:REGISTRY_UNREACHABLE:URLError`, and because the
#: ownership oracle requires EVERY registry to be readable before it will
#: claim any id, a sports halt at 16:02Z could cancel NOTHING
#: account-wide. A lane that is merely switched off degraded the
#: protection the other lane depends on.
#:
#: THE PRECEDENT IS ALREADY HERE. `STATE_NOT_ARMED` returns exit=False
#: and waits, with the note "an operator may arm it without restarting
#: anything". This extends the same treatment to an envelope that will
#: not permit trading, and to nothing else.
#:
#: IT IS NOT PERMISSION, and three independent things make that true:
#:   1. the executor is constructed `Btc5mExecutor(None, ledger, ...)`
#:      -- transport None. There is no object in the process that can
#:      POST, so submission is impossible rather than merely refused.
#:   2. the loop `continue`s. The trading body is never reached while the
#:      gate refuses, exactly as for STATE_NOT_ARMED.
#:   3. the SAME gate is re-evaluated every 15 s. An expired envelope
#:      keeps refusing; nothing here can arm it.
#:
#: SCOPED TO ENVELOPE REASONS ONLY. A LATCHED state (HALTED, STOPPED) and
#: an unreadable state still END the process, because those are latches
#: and the existing note is explicit: "NOTHING REARMS. The loop ends; it
#: does not wait for somebody to clear a latch."
#:
#: OFF BY DEFAULT because residency is not strictly safer in every sense:
#: a process that exits cleanly is a simpler failure mode than one that
#: stays up holding a volume and a port indefinitely. Enabling it is part
#: of a deployment the owner reviews.
RESIDENT_WHEN_DISARMED_ENV = "L5_BTC5M_RESIDENT_WHEN_DISARMED"

#: THE REASONS THAT MEAN "THE OWNER HAS NOT AUTHORISED TRADING".
#:
#: THE PRINCIPLE, and it is the whole of the scoping: residency is for a
#: lane that is BENIGNLY UNAUTHORISED -- no envelope, an expired one, one
#: for another deployment, one that does not name this strategy. Those are
#: expected states, and the right response is to sit disarmed while
#: remaining readable.
#:
#: EVERYTHING ELSE EXITS, including every envelope reason that means
#: SOMETHING IS BROKEN rather than merely absent: unparseable, not an
#: object, an unreadable expiry or limits, a short nonce, an unknown
#: deployment, an unreadable clock, an unavailable strategy registry. A
#: process that cannot read its own configuration is one whose cleanest
#: failure mode is to stop.
#:
#: MY FIRST VERSION OF THIS LIST WAS WRONG, and its own test caught it: I
#: enumerated the reasons from truncated grep output and got 11 of the 22
#: `parse_envelope` can return, which would have silently treated the
#: other 11 as latches. The test below now asserts this is a SUBSET of
#: the parser's reasons and that each excluded one still exits, so a new
#: reason cannot land in either bucket by accident.
UNAUTHORISED_REASONS = frozenset({
    "ENVELOPE_ABSENT",
    "ENVELOPE_EXPIRED",
    "ENVELOPE_NOT_APPROVED",
    "ENVELOPE_NOT_PERSISTENT",
    "ENVELOPE_IS_FOR_ANOTHER_DEPLOYMENT",
    "ENVELOPE_NAMES_NO_DEPLOYMENT",
    "ENVELOPE_NAMES_NO_SERIES",
    "ENVELOPE_NAMES_NO_STRATEGIES",
    "ENVELOPE_UNKNOWN_SERIES",
    "ENVELOPE_UNKNOWN_STRATEGY",
    "ENVELOPE_TAKER_PERMISSION_UNSTATED",
    "ENVELOPE_PER_MARKET_ABOVE_AGGREGATE",
    "ENVELOPE_EXCEEDS_CODE_CEILING",
    "ENVELOPE_LIMITS_NOT_POSITIVE",
})


def resident_when_disarmed() -> bool:
    return str(os.environ.get(RESIDENT_WHEN_DISARMED_ENV, "")).strip() \
        == "YES"


def demote_stale_armed(armed: Any, now: dt.datetime
                       ) -> Optional[Dict[str, Any]]:
    """A stored ARMED must never stand in for a fresh authorization.

    THE WEAKNESS THIS CLOSES. The loop's gate asks only "is the envelope
    valid and is the stored state ARMED?". The arming ceremony is what
    proves the stored ARMED belongs to the documents now in force -- but
    when it REFUSED (another campaign's digest, a campaign already started)
    or did not run at all (no envelope, no planned market), the runner
    logged that and carried on. A valid envelope plus an ARMED left on the
    volume by an EARLIER campaign would then pass the gate.

    So after the ceremony, a stored ARMED survives only if either
      * this boot's ceremony succeeded, or
      * its digest is exactly the digest of the envelope and campaign
        documents set NOW, and that envelope is valid now (the same
        authorization, re-read after a restart).
    Anything else is written down to MONITOR. A latch is never touched:
    this reads ARMED and nothing else. Returns None when there was nothing
    to decide, else what it did; `demoted: False` means the write failed
    and the caller must not continue.
    """
    st = PMODE.read_state()
    if not st.get("ok") or st.get("state") != PMODE.ARMED:
        return None
    if isinstance(armed, Mapping) and armed.get("ok") is True:
        return None
    raw_env = os.getenv(PMODE.ENVELOPE_ENV) or ""
    raw_camp = os.getenv(AUTH.CAMPAIGN_APPROVAL_ENV) or ""
    stored = (st.get("detail") or {}).get("latch_digest")
    if raw_env.strip() and raw_camp.strip() and stored:
        env = PMODE.envelope(now=now)
        if env.get("ok") and stored == PMODE.arm_digest(raw_env, raw_camp):
            return {"kept": True, "state": PMODE.ARMED,
                    "why": "the stored ARMED carries the digest of the "
                           "documents in force"}
    why = (str(armed.get("reason")) if isinstance(armed, Mapping)
           else "NO_CEREMONY_THIS_BOOT")
    out = PMODE.write_state(PMODE.MONITOR, why="STALE_ARMED:%s" % why,
                            now=now)
    return {"demoted": bool(out.get("ok")), "from": PMODE.ARMED,
            "to": PMODE.MONITOR, "ceremony": why,
            "write": out.get("reason"),
            "note": ("a stored ARMED from an earlier authorization was "
                     "removed; trading needs a ceremony that succeeds")}


#: the ONLY ceremony refusal that the same boot may retry after the stale
#: ARMED was written down: the refusal was caused by that stored ARMED and
#: by nothing in the documents now in force.
REARM_AFTER_DEMOTION_REASONS = frozenset({"ARMED_FOR_ANOTHER_CAMPAIGN"})


def rearm_after_superseded(armed: Any, stale: Any, ceremony: Any
                           ) -> Optional[Dict[str, Any]]:
    """Run the owner ceremony ONCE more, in this boot, after a stored ARMED
    belonging to ANOTHER campaign was demoted to MONITOR.

    THE GAP THIS CLOSES (2026-12-10, windows 23:00-23:20Z lost). A new
    campaign package was set while the volume still held ARMED for the
    previous campaign. The ceremony refused ARMED_FOR_ANOTHER_CAMPAIGN,
    `demote_stale_armed` wrote MONITOR, and the lane then needed a SECOND
    restart to arm -- which came after the first window and was refused
    CAMPAIGN_ALREADY_STARTED.

    WHAT IT DOES NOT WEAKEN. It retries only after that one refusal and
    only after the demotion write succeeded. The retry is the unchanged
    `enter_armed`, so every check still applies to the new documents:
    envelope validity, approval, limits, first window still ahead, and a
    LATCH (HALTED/STOPPED) still refuses -- the demotion only ever reads
    ARMED, so a latch cannot reach here at all. Returns None when there is
    nothing to retry, else the ceremony's result.
    """
    if not isinstance(armed, Mapping) or armed.get("ok") is not False:
        return None
    if armed.get("reason") not in REARM_AFTER_DEMOTION_REASONS:
        return None
    if not isinstance(stale, Mapping) or stale.get("demoted") is not True:
        return None
    return ceremony()


def resident_state_fields() -> Dict[str, Any]:
    """The stored state, for the resident line. Never raises.

    `would_refuse_arming` is the point: while the envelope is expired this
    lane never reaches the state check, so without this a latch is silent.
    """
    try:
        rep = PMODE.stored_state_report()
        return {"stored_state": rep.get("state"),
                "latched": rep.get("latched"),
                "latch_sha256": rep.get("latch_sha256"),
                "would_refuse_arming": rep.get("would_refuse_arming")}
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"stored_state": None, "latched": None,
                "would_refuse_arming": True}


def stay_resident(gate: Mapping[str, Any]) -> bool:
    """Should this refusal keep the lane resident instead of ending it?

    True only when the switch is on AND the reason means the owner has
    not AUTHORISED trading. A latch, anything unreadable or unparseable,
    and any reason this module does not recognise end the process as
    before.
    """
    if not gate.get("exit"):
        return False                      # already staying
    if not resident_when_disarmed():
        return False
    return str(gate.get("reason") or "") in UNAUTHORISED_REASONS
#: stop placing and start cancelling this long before the window ends
CANCEL_LEAD_S = 30.0
#: how long after the window end the cancel loop may keep re-reading
CANCEL_GRACE_S = 60.0
#: how long to wait for the venue's settlement before reporting without it
#: PREFLIGHT RETRY INSIDE THE WINDOW. A 5-minute market reads CLOSED until
#: the venue flips it open, and the flip is not instantaneous at the window
#: start: the 03:45Z window of 2026-11-12 preflighted 0.6 ms after its start,
#: failed, and -- with a single attempt -- never armed. The session now
#: retries with the BTC15m runner's backoff until PREFLIGHT_UNTIL_S into the
#: window. Arming still happens only through `authorize_arming`, only after
#: a PASSED preflight, and never after the deadline.
PREFLIGHT_BACKOFF_S = (3.0, 6.0, 12.0, 24.0)
#: PRE-OPEN ARMING (L5_BTC5M_PREOPEN_ARMING=ON, default OFF; offline 2026-12-14, see
#: analysis/l5/btc5m/preopen/). Live fc64b2ea: 03:35Z preflighted at t=7.83 s -- the previous window's
#: post-close tail (close/reconcile/settle/settle-recon/after-settlement read/fees/report) runs serially before
#: the next window's start -- and 03:30Z first sent at t=5.06 s. With the flag ON:
#:   (1) preflight is retried every PREOPEN_BACKOFF_S (0.25 s) for the first PREOPEN_FAST_S seconds instead
#:       of 3/6/12/24 s (the venue's CLOSED->OPEN flip is caught within ~0.25 s); every check is unchanged and
#:       arming still needs a PASSED preflight + readiness;
#:   (2) the two NON-GATING post-close reads leave the critical path: the read-only settle/strike check runs on
#:       a background thread (logged L5_BTC5M_SETTLE_RECON as before) and the after-settlement venue read
#:       (kept "for the record", never judged) is skipped. Reconcile-before-settlement, settle, the pending
#:       reconcile and the reservation sync before the next window stay exactly where they are.
PREOPEN_ENV = "L5_BTC5M_PREOPEN_ARMING"
PREOPEN_BACKOFF_S = 0.25
PREOPEN_FAST_S = 20.0


def preopen_arming_on(env: Optional[Mapping[str, str]] = None) -> bool:
    if env is None and X.current_ab_arm() == "B" and X.ab_alternate_on():
        return True
    env = os.environ if env is None else env
    return (env.get(PREOPEN_ENV) or "").strip() == "ON"


#: L5_BTC5M_FAST_TAIL=ON (default OFF): every window's post-close tail runs
#: the PREOPEN_ARMING fast path (settle-recon in a background thread, the
#: post-settlement reconcile skipped) -- and nothing else of PREOPEN_ARMING:
#: no pre-open readiness, no prepared next-window preflight, no fast
#: preflight backoff, no SIMUL_OPEN. Tonight's (2026-12-14) arm-A windows
#: each started after the preceding arm-B window's fast tail; this flag
#: gives every window that same start with the arm-A opening.
FAST_TAIL_ENV = "L5_BTC5M_FAST_TAIL"


def fast_tail_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(FAST_TAIL_ENV) or "").strip() == "ON"


def ab_campaign_t0(now: Optional[dt.datetime] = None) -> Optional[dt.datetime]:
    """A/B T0: L5_BTC5M_AB_T0 (ISO UTC) if set, else the approval scope's
    first `window_starts` entry, else `first_open_utc`. None if unknown."""
    try:
        raw = (os.environ.get("L5_BTC5M_AB_T0") or "").strip()
        if not raw:
            from src import l5_campaign_approval as CA
            v = CA.campaign_decision(None, now=now or dt.datetime.now(UTC),
                                     reserve=False)
            scope = dict((v or {}).get("scope") or {}) if isinstance(v, Mapping) else {}
            starts = scope.get("window_starts")
            if isinstance(starts, (list, tuple)) and starts:
                raw = str(sorted(str(x) for x in starts)[0])
            else:
                raw = str(scope.get("first_open_utc") or "")
        if not raw:
            return None
        return dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:                                          # noqa: BLE001
        return None


def size_open_summary(events: Any, mine: Mapping[str, Any]) -> Dict[str, Any]:
    """SIZE A/B per-window opening record for the SESSION_REPORT: the
    intended qty, the first OPEN_2S legs actually sent (from the STEP
    `winwin_set` legs, joined to the ledger by client order id) with what
    each submitted and filled, and the sizing clips/refusals seen while
    flat (ladder steps and the limit that bound; set-precheck refusals,
    e.g. reservation/campaign room). Never raises."""
    try:
        out: Dict[str, Any] = {
            "intended_open_qty": str(WWS.SIZE_STATE.get("open_qty")),
            "open_legs": [], "open_clips": [], "open_refusals": []}
        for e in events:
            if e.get("kind") != "L5_BTC5M_STEP":
                continue
            so = e.get("size_open")
            if so and not out["open_legs"] and so.get("clips") \
                    and so not in out["open_clips"]:
                out["open_clips"].append(so)
            ws = e.get("winwin_set") or {}
            pre = ws.get("set_precheck") or {}
            if pre.get("ok") is False and not out["open_legs"]:
                out["open_refusals"].append(pre.get("why"))
            for r in e.get("refused") or ():
                if not out["open_legs"] and isinstance(r, Mapping):
                    out["open_refusals"].append(r.get("reason"))
            if out["open_legs"]:
                continue
            for leg in ws.get("set_legs") or ():
                if leg.get("kind") == "OPEN_2S" \
                        and leg.get("outcome") == "placed":
                    row = mine.get(leg.get("client_order_id")) or {}
                    out["open_legs"].append({
                        "side": leg.get("side"),
                        "submitted_qty": row.get("qty"),
                        "filled_qty": row.get("filled_qty"),
                        "price": row.get("price")})
        out["open_refusals"] = sorted({str(x) for x in out["open_refusals"]
                                       if x})
        return out
    except Exception as exc:                                   # noqa: BLE001
        return {"size_open_error": type(exc).__name__}


def size_arm_for_market(market: str) -> str:
    """'S0'/'S1' for this window under L5_BTC5M_SIZE_ALTERNATE; 'S0' if unknown."""
    from src import l5_btc5m_winwin_seed as _W
    return _W.size_arm_for(window_start(market), ab_campaign_t0())


def ab_arm_for_market(market: str) -> str:
    """'A'/'B' for this window under L5_BTC5M_AB_ALTERNATE; 'A' if unknown."""
    return X.ab_arm_for(window_start(market), ab_campaign_t0())


#: PREPARED NEXT WINDOW (PREOPEN_ARMING only). While window N trades and its
#: tail runs, a background thread builds window N+1's transport, waits for
#: its open and runs ITS preflight (bounded, backing off) -- transport-level reads
#: only, on its own transport instance. Nothing is armed and nothing is sent
#: there. The main loop still finishes N's close, reconcile-before-
#: settlement, settle, reconcile_pending and sync_reservation BEFORE it
#: builds N+1's Session; that Session then uses the prepared transport and,
#: if fresh, the prepared PASSED preflight, and runs readiness, arm and the
#: per-step gates (halt, envelope, budget, unsettled gate, reservation)
#: fresh, before any send.
PREPARED: Dict[str, Dict[str, Any]] = {}
PREPARED_MAX_AGE_S = 10.0
#: ONE OWNER AT A TIME. The background thread owns the prepared transport
#: until the Session takes it (`take_prepared`); from that moment the thread
#: must not touch it again. `taken` and `busy` on the record are read and
#: written only under this lock, which is never held across a preflight or
#: a sleep, so the main thread never waits on the network here.
PREPARED_LOCK = threading.Lock()
#: BOUNDED RETRY. A prepared preflight that keeps failing must not spend
#: the process's shared read limiter every 0.25 s for 20 s: the first two
#: retries keep the 0.25 s cadence (a book that is a moment late), then the
#: wait doubles to PREPARE_BACKOFF_MAX_S, and one window gets at most
#: PREPARE_MAX_ATTEMPTS preflights from this thread.
PREPARE_BACKOFF_MAX_S = 2.0
PREPARE_MAX_ATTEMPTS = 8


def prepare_backoff_s(failures: int) -> float:
    """The wait after the `failures`-th consecutive failed prepared
    preflight: 0.25, 0.25, 0.5, 1, 2, 2, ..."""
    return min(PREPARE_BACKOFF_MAX_S,
               PREOPEN_BACKOFF_S * (2 ** max(0, int(failures) - 2)))


def prepared_transport_factory(auth_book: Any = None,
                               build: Optional[Callable[[str], Any]] = None
                               ) -> Callable[[str], Any]:
    """`make_transport` for the prepared next window: the same transport
    `_run_one` would build, WITH the authenticated book the Session's own
    transport gets, so the prepared preflight has the same socket stand-in
    for a 404ing REST book. None leaves it unset, exactly as `_run_one`."""
    def make(market: str) -> Any:
        if build is not None:
            t = build(market)
        else:
            from src import l5_pmus_transport as T
            t = T.PmusTransport(market_slug=market, series=X.STRATEGY)
        if auth_book is not None:
            t.ws_book = auth_book
        return t
    return make


def prepare_window(market: str, make_transport: Callable[[str], Any],
                   clock: Callable[[], float] = time.time,
                   sleep: Callable[[float], None] = time.sleep,
                   until_s: float = PREOPEN_FAST_S,
                   max_attempts: int = PREPARE_MAX_ATTEMPTS) -> Dict[str, Any]:
    """Build `market`'s transport and preflight it at its open (blocking;
    run on a thread). Never raises; records into PREPARED[market]. Stops
    for good once the record is taken; at most `max_attempts` preflights,
    backing off between failures."""
    rec: Dict[str, Any] = {"market": market, "transport": None, "pf": None,
                           "t_pf": None, "attempts": 0, "taken": False,
                           "busy": False}
    with PREPARED_LOCK:
        PREPARED[market] = rec
    try:
        ws = window_start(market)
        t = make_transport(market)
        with PREPARED_LOCK:
            if rec["taken"]:
                return rec            # the Session built its own already
            rec["transport"] = t
        if ws is None:
            return rec
        while clock() < ws.timestamp():
            if rec["taken"]:
                return rec
            sleep(min(0.25, max(0.0, ws.timestamp() - clock())))
        failures = 0
        while (clock() < ws.timestamp() + until_s
               and rec["attempts"] < max_attempts):
            with PREPARED_LOCK:
                if rec["taken"]:
                    return rec        # handed over: never touch it again
                rec["busy"] = True
                rec["attempts"] += 1
            try:
                try:
                    pf = t.preflight()
                except Exception:                              # noqa: BLE001
                    pf = dict(getattr(t, "preflight_report", None) or {},
                              preflight="FAILED")
            finally:
                with PREPARED_LOCK:
                    rec["busy"] = False
            with PREPARED_LOCK:
                if rec["taken"]:
                    return rec        # taken mid-flight: result discarded
                if (pf or {}).get("preflight") == "PASSED":
                    rec["pf"], rec["t_pf"] = pf, clock()
                    return rec
            failures += 1
            sleep(prepare_backoff_s(failures))
        if rec["pf"] is None and rec["attempts"] >= max_attempts:
            rec["gave_up"] = "MAX_ATTEMPTS"
    except Exception as exc:                                   # noqa: BLE001
        rec["error"] = type(exc).__name__
    return rec


#: PREPARED PREFLIGHT ONLY (exec latency, 2026-12-16; default OFF; exact
#: spelling ON of L5_BTC5M_PREPARED_PREFLIGHT). The prepared-next-window
#: part of PREOPEN_ARMING and nothing else of it: while window N trades and
#: runs its tail, the background thread above builds N+1's transport, waits
#: for N+1's open and runs N+1's unchanged preflight; N+1's Session then
#: uses that transport and, if it PASSED recently enough (`take_prepared`),
#: that preflight instead of running the same reads again. NOT enabled by
#: this switch: the 0.25 s preflight retry cadence, the pre-open readiness
#: line, the fast tail. Still run fresh on the main thread before any send:
#: readiness (every submission gate), the arm (authorization), and each
#: step's gates, account reads, reservation and verified tradable book.
#: With L5_BTC5M_PREOPEN_ARMING=ON this switch changes nothing.
PREPARED_PREFLIGHT_ENV = "L5_BTC5M_PREPARED_PREFLIGHT"


def prepared_preflight_on() -> bool:
    return preopen_arming_on() or (
        os.environ.get(PREPARED_PREFLIGHT_ENV) or "").strip() == "ON"


def take_prepared(market: str, clock: Callable[[], float] = time.time
                  ) -> Dict[str, Any]:
    """Pop the prepared record for `market` ({} if none). The preflight is
    returned only if it PASSED within PREPARED_MAX_AGE_S."""
    with PREPARED_LOCK:
        rec = PREPARED.pop(market, None) or {}
        if rec:
            #: the handoff. From here the background thread starts no new
            #: preflight on this record's transport. If one is IN FLIGHT at
            #: this instant the transport is not handed over at all -- the
            #: Session builds its own, as it does with the switch off -- so
            #: no transport ever has two users.
            rec["taken"] = True
            if rec.get("busy"):
                rec = dict(rec, transport=None, pf=None, t_pf=None,
                           in_flight=True)
    if rec.get("t_pf") is None or clock() - rec["t_pf"] > prepared_max_age_s(
            market, rec.get("t_pf")):
        rec = dict(rec, pf=None)
    return rec


#: NEXT-WINDOW PREPARATION TIMING (exec correction #4, 2026-12-14; default
#: OFF). Live btc5m-ab-20261214-0525z: the fast post-close tail was gated by
#: `preopen_arming_on()`, which reads the CURRENT window's A/B arm, but the
#: tail runs at the END of window N and delays only window N+1. Every A
#: window therefore inherited a B (fast) tail and every B window an A (slow)
#: tail, and the prepared preflight (passed at N+1's open) was then older
#: than PREPARED_MAX_AGE_S when the main loop reached it (used once in 12 B
#: windows). With L5_BTC5M_NEXT_WINDOW_PREP=ON:
#:   * the post-close tail of window N is fast iff WINDOW N+1 is configured
#:     for pre-open arming (L5_BTC5M_PREOPEN_ARMING=ON, or N+1 is an A/B
#:     arm-B window) -- `tail_fast_for_next`;
#:   * a prepared preflight is accepted only if it PASSED inside its own
#:     window (at/after the open), and for up to
#:     L5_BTC5M_PREPARED_MAX_AGE_S seconds (default 10 = unchanged, bounded
#:     to PREPARED_MAX_AGE_HARD_S). Readiness, arming and every per-step gate
#:     still run fresh in the Session before any send.
#: OFF: exactly the previous behaviour (current-window gating, 10 s).
#: OVERLAP: a separate sizing release adds a flag making the fast tail apply
#: in EVERY window. When the two are merged, list that flag's name in
#: TAIL_ALWAYS_ENVS (value "ON"): `tail_fast_for_next` ORs it, so always-fast
#: wins and, with it off, this flag decides from the next window's arm.
#: Empty here so this branch reads no variable it does not define.
NEXT_WINDOW_PREP_ENV = "L5_BTC5M_NEXT_WINDOW_PREP"
PREPARED_MAX_AGE_ENV = "L5_BTC5M_PREPARED_MAX_AGE_S"
PREPARED_MAX_AGE_HARD_S = 30.0
TAIL_ALWAYS_ENVS: Tuple[str, ...] = ()


def next_window_prep_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get(NEXT_WINDOW_PREP_ENV) or "").strip() == "ON"


def next_window_market(market: str) -> Optional[str]:
    """The slug of the window that starts when `market`'s window ends."""
    ws = window_start(market)
    if ws is None:
        return None
    nxt = ws + dt.timedelta(seconds=WINDOW_S)
    return str(market)[:-16] + nxt.strftime("%Y-%m-%d-%H%Mz")


def preopen_for_window(market: Optional[str],
                       env: Optional[Mapping[str, str]] = None) -> bool:
    """Is `market` (not the current one) configured for pre-open arming?
    The global flag, or an A/B arm-B window. Unknown market: the flag."""
    e = os.environ if env is None else env
    if (e.get(PREOPEN_ENV) or "").strip() == "ON":
        return True
    if market and X.ab_alternate_on(e):
        return ab_arm_for_market(market) == "B"
    return False


def tail_fast_for_next(market: str,
                       env: Optional[Mapping[str, str]] = None) -> bool:
    """Should window `market`'s post-close tail take the fast path?
    Flag OFF: `preopen_arming_on()` exactly as before."""
    e = os.environ if env is None else env
    if any((e.get(k) or "").strip() == "ON" for k in TAIL_ALWAYS_ENVS):
        return True
    if not next_window_prep_on(e):
        return preopen_arming_on() if env is None else preopen_arming_on(e)
    return preopen_for_window(next_window_market(market), e)


def prepared_max_age_s(market: Optional[str] = None, t_pf: Any = None,
                       env: Optional[Mapping[str, str]] = None) -> float:
    """The prepared-preflight age bound. OFF: PREPARED_MAX_AGE_S. ON: the
    configured bound (<= PREPARED_MAX_AGE_HARD_S), and -1 (reject) for a
    preflight that did not pass inside its own window."""
    e = os.environ if env is None else env
    if not next_window_prep_on(e):
        return PREPARED_MAX_AGE_S
    ws = window_start(market) if market else None
    if ws is None or t_pf is None or float(t_pf) < ws.timestamp():
        return -1.0
    raw = (e.get(PREPARED_MAX_AGE_ENV) or "").strip()
    try:
        v = float(raw) if raw else PREPARED_MAX_AGE_S
    except ValueError:
        return PREPARED_MAX_AGE_S
    if not (v == v) or v <= 0:
        return PREPARED_MAX_AGE_S
    return min(v, PREPARED_MAX_AGE_HARD_S)
PREFLIGHT_UNTIL_S = 90.0
SETTLE_WAIT_S = 1800.0
SETTLE_POLL_S = 15.0
#: the account-wide risk document must be at most this old
RISK_MAX_AGE_S = 30.0
#: The oldest venue-basis pass the cumulative gate will read. The publisher
#: starts a pass no more often than hourly (`REFRESH_S` 3600) and a pass
#: takes about 25 minutes, so a healthy report's `as_of` (pass start) is
#: under ~1.5 h old. Older than this the figure is refused, not used.
VENUE_BASIS_MAX_AGE_S = 3 * 3600.0
GATEWAY = "https://gateway.polymarket.us"

LEDGER_ENV = "L5_BTC5M_LEDGER"
RISK_URL_ENV = "L5_ACCOUNT_RISK_URL"
HALT_URL_ENV = "L5_HALT_URL"
FILLS_PORT_ENV = "L5_BTC5M_FILLS_PORT"
SESSION_DIR = "btc5m_sessions"
#: OPT-IN to running every window the owner's approval ENUMERATES, instead
#: of the single window named in `L5_BTC5M_MARKET`. Anything but exactly
#: "ON" keeps the one-window behaviour, so a deployment changes nothing
#: until the owner asks. This GRANTS NOTHING: the list of windows comes
#: from the owner's own approval document and this runner can neither add
#: to it nor invent one.
CAMPAIGN_ENV = "L5_BTC5M_CAMPAIGN"
#: a hard ceiling on a ROLLING campaign, independent of the document. The
#: approval layer already caps `max_windows` at 8, and this refuses to plan
#: past that even if a future document were to carry more.
CA_MAX_ROLLING_WINDOWS = 8


def order_table(mine: Mapping[str, Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """One row per order of this window, from the ledger. Never raises.

    `sent_post_only` is what this lane SENT (the intent it recorded);
    `venue` is what the venue's own order row said at the last read.
    """
    rows: List[Dict[str, Any]] = []
    for coid in sorted(mine):
        r = mine[coid]
        try:
            intent = r.get("intent") if isinstance(r.get("intent"),
                                                   Mapping) else {}
            rows.append({
                "venue_order_id": r.get("venue_order_id"),
                "side": r.get("side"), "price": r.get("price"),
                "qty": r.get("qty"), "filled_qty": r.get("filled_qty"),
                "state": r.get("state"),
                "venue_state": r.get("venue_state"),
                "cancel_requested": bool(r.get("cancel_requested")),
                "cancel_sent_at": r.get("cancel_sent_at"),
                "cancel_error": r.get("cancel_error"),
                "sent_post_only": (r.get("post_only")
                                   if r.get("post_only") is not None
                                   else intent.get("post_only")),
                "venue_fees": r.get("venue_fees"),
                "venue": r.get("venue_evidence") or {}})
            if counts := X.opening_read_counts(r):
                rows[-1]["opening_reads"] = counts
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            rows.append({"client_order_id_unreadable": True,
                         "error": type(exc).__name__})
    return rows


def last_traded_orders(ex: Any) -> Dict[str, Any]:
    """The per-order table of the latest market this lane sent orders in."""
    orders = ex.orders()
    sent = {c: r for c, r in orders.items() if r.get("venue_order_id")}
    if not sent:
        return {"market": None, "orders": []}
    market = max(str(r.get("market")) for r in sent.values())
    mine = {c: r for c, r in sent.items() if str(r.get("market")) == market}
    rows = order_table(mine)
    return {"market": market, "count": len(rows),
            "cancel_requested": sum(1 for r in rows
                                    if r.get("cancel_requested")),
            "ended_without_our_cancel": [
                r.get("venue_order_id") for r in rows
                if r.get("state") == X.CANCELLED
                and not r.get("cancel_requested")],
            "orders": rows}


_STEP_LOG_SEQ_LOCK = threading.Lock()
_STEP_LOG_SEQ = [0]


def next_step_log_seq() -> int:
    """Per-process monotonic number of the next L5_BTC5M_STEP line."""
    with _STEP_LOG_SEQ_LOCK:
        _STEP_LOG_SEQ[0] += 1
        return _STEP_LOG_SEQ[0]


def emit(kind: str, doc: Mapping[str, Any]) -> None:
    print("%s %s" % (kind, json.dumps(dict(doc), sort_keys=True,
                                      default=str)), flush=True)


SETTINGS_FINGERPRINT_EVENT = "L5_BTC5M_SETTINGS_FINGERPRINT"


def settings_fingerprint_line() -> None:
    """Log L5_BTC5M_SETTINGS_FINGERPRINT once (reporting only; hashes,
    counts and names, never a value). CANNOT STOP THE LANE: whatever goes
    wrong -- the module not imported, the settings unreadable, the log line
    itself refused -- is swallowed, except KeyboardInterrupt / SystemExit.
    A line that could not be built is logged as {"ok": false, "error":
    <exception type>}, so its absence is never silent."""
    try:
        if SFP is None:
            emit(SETTINGS_FINGERPRINT_EVENT, {
                "ok": False, "error": "FINGERPRINT_MODULE_NOT_IMPORTED:%s"
                % SFP_IMPORT_ERROR})
            return
        SFP.emit_boot_line(emit)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:                               # noqa: BLE001
        try:
            emit(SETTINGS_FINGERPRINT_EVENT,
                 {"ok": False, "error": type(exc).__name__})
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException:                                  # noqa: BLE001
            pass


def _dec(v: Any) -> Optional[Decimal]:
    if isinstance(v, Mapping):
        v = v.get("value")
    if v is None or isinstance(v, bool):
        return None
    try:
        d = D(str(v).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def window_start(market: str) -> Optional[dt.datetime]:
    try:
        d = dt.datetime.strptime(str(market)[-16:], "%Y-%m-%d-%H%Mz")
    except ValueError:
        return None
    return d.replace(tzinfo=UTC)


# ------------------------------------------------------------ the inputs

def public_book(market: str, *, fetch: Optional[Callable[[str], Any]] = None
                ) -> Dict[str, Any]:
    """YES best bid/ask from the venue's public market record. GET only."""
    def get(url: str) -> Any:
        #: L5_PMUS_HTTP_KEEPALIVE=ON (default off): a kept-alive connection
        from src import pmus_auth as _Q1
        raw = _Q1.keepalive_request("GET", url, None,
                                    {"Accept": "application/json"}, 3.0)
        if raw is not None:
            return json.loads(raw.decode("utf-8"))
        req = urllib.request.Request(url, headers={"Accept":
                                                   "application/json"})
        with urllib.request.urlopen(req, timeout=3.0) as r:     # noqa: S310
            return json.loads(r.read().decode("utf-8"))
    t0 = time.time()
    doc = (fetch or get)("%s/v1/market/slug/%s" % (GATEWAY, market))
    m = doc.get("market") if isinstance(doc, Mapping) and isinstance(
        doc.get("market"), Mapping) else doc
    if not isinstance(m, Mapping) or str(m.get("slug")) != str(market):
        return {"bid": None, "ask": None, "age_s": None,
                "reason": "BOOK_FOR_ANOTHER_MARKET"}
    #: CARRY THE VENUE'S OWN ORDER CONSTRAINTS. They arrive in THIS response
    #: -- `minimumTradeQty`, `orderPriceMinTickSize`, `feeCoefficient` -- and
    #: were being discarded, which left `Params.tick` and `Params.min_qty` as
    #: unverified defaults. No extra request is made: these are three fields
    #: of a document we already fetched.
    out = {"bid": _dec(m.get("bestBidQuote")),
           "ask": _dec(m.get("bestAskQuote")),
           "age_s": max(0.0, time.time() - t0),
           "closed": bool(m.get("closed"))}
    out.update(VC.carry(m))
    return out


BOOK_READ_FAILED = "BOOK_READ_FAILED"


def read_book(book_fn: Callable[[str], Any], market: str) -> Dict[str, Any]:
    """One book read that cannot end the trading process.

    THE DEFECT THIS FIXES. Live window 2026-11-20 14:20Z: the public market
    record GET in `public_book` hit its 3 s read timeout at 14:24:27Z and
    the `TimeoutError` rose through `trade()` and out of `main`. The process
    exited 33 s before the window closed, skipping `close()`, with ARMED
    still on disk.

    WHAT A FAILED READ MEANS. This request is a GET of public data: it
    places, cancels and changes nothing, so its failure says nothing about
    any order. It means only that this step has NO BOOK. A step with no
    book is one the controller already handles, and handles closed:
    `decide` returns HOLD `BOOK_UNUSABLE` with cancel=True, so resting
    quotes are pulled rather than left priced off a book nobody can see.
    Nothing is retried here; the next step, STEP_S later, reads again, and
    the bound on each attempt stays the request's own timeout.

    The answer is never a guessed or remembered quote: bid, ask and age are
    None, which no pricing path accepts.
    """
    try:
        book = book_fn(market)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"bid": None, "ask": None, "age_s": None,
                "reason": "%s:%s" % (BOOK_READ_FAILED, type(exc).__name__)}
    if not isinstance(book, Mapping):
        return {"bid": None, "ask": None, "age_s": None,
                "reason": "%s:NOT_A_BOOK" % BOOK_READ_FAILED}
    return dict(book)


#: BOOT-TIME PRE-ARM WATCHDOG GATE (incident 2026-12-11 18:09Z).
#:
#: The lane and the watchdog were redeployed together; the lane armed,
#: read the halt record while the watchdog was restarting, got
#: HALT:halt_state_unavailable and durably latched STOPPED. The latch is
#: right once ARMED and is untouched. What changes is BEFORE arming: the
#: halt record must be readable AND clear AND fresh (`shared_halt` is
#: ok only for a present, fresh, parseable, not-halted record), retried
#: for a bounded period. If it never is, the lane does not arm and exits
#: WITHOUT writing any state -- a refusal, not a halt -- so the next
#: manual deploy can arm. Nothing here relaunches anything.
#:
#: An ASSERTED halt (or an env halt) is not waited out: it falls through
#: to the existing path unchanged, which latches it.
PREARM_WAIT_ENV = "L5_BTC5M_PREARM_WATCHDOG_WAIT_S"
PREARM_WAIT_DEFAULT_S = 120.0
PREARM_WAIT_MAX_S = 600.0
PREARM_POLL_S = 5.0
PREARM_PASSTHROUGH = frozenset({"HALT:halt_asserted", "HALT:env_halt"})


def prearm_wait_s(env: Optional[Mapping[str, str]] = None) -> float:
    e = os.environ if env is None else env
    try:
        v = float(str(e.get(PREARM_WAIT_ENV) or PREARM_WAIT_DEFAULT_S))
    except (TypeError, ValueError):
        v = PREARM_WAIT_DEFAULT_S
    if v != v or v < 0:                                        # NaN / neg
        v = PREARM_WAIT_DEFAULT_S
    return min(v, PREARM_WAIT_MAX_S)


def prearm_watchdog_gate(halt_fn: Callable[[], Mapping[str, Any]],
                         wait_s: float = PREARM_WAIT_DEFAULT_S,
                         poll_s: float = PREARM_POLL_S,
                         sleep: Callable[[float], None] = time.sleep,
                         clock: Callable[[], float] = time.monotonic
                         ) -> Dict[str, Any]:
    """{"verdict": "ARM_OK" | "REFUSE" | "PASSTHROUGH", ...}. Never writes
    state. ARM_OK: halt record readable, clear and fresh. PASSTHROUGH: a
    halt is ASSERTED -- the existing path handles (and latches) it.
    REFUSE: still unreadable/stale/unset after `wait_s` (bounded)."""
    wait_s = max(0.0, min(float(wait_s), PREARM_WAIT_MAX_S))
    t0 = clock()
    attempts = 0
    last: Optional[str] = None
    while True:
        attempts += 1
        try:
            wd = dict(halt_fn() or {})
        except Exception as exc:                               # noqa: BLE001
            wd = {"ok": False, "reason": "HALT_UNREADABLE:%s"
                  % type(exc).__name__}
        last = wd.get("reason")
        waited = clock() - t0
        if wd.get("ok") is True:
            return {"verdict": "ARM_OK", "attempts": attempts,
                    "waited_s": round(waited, 1)}
        if last in PREARM_PASSTHROUGH:
            return {"verdict": "PASSTHROUGH", "reason": last,
                    "attempts": attempts, "waited_s": round(waited, 1)}
        if waited + poll_s > wait_s:
            return {"verdict": "REFUSE", "reason": last,
                    "attempts": attempts, "waited_s": round(waited, 1),
                    "wait_bound_s": wait_s, "latch_written": False}
        sleep(poll_s)


#: PRE-ARM LIFETIME HEADROOM GATE (default ON). Arming is refused unless the
#: account service's canonical snapshot (`l5-account-risk-snapshot/1`, read
#: through the shared byte-identical reader `l5_account_snapshot`) is
#: present, fresh, RECONCILED and states positive new-exposure headroom
#: (the least of lifetime/daily/drawdown/equity headroom). Like the
#: watchdog gate it writes no state: a refusal is not a halt and not a
#: latch. It sets no limit: every figure is the snapshot's own. Only the
#: exact value "0" turns it off.
PREARM_HEADROOM_ENV = "L5_BTC5M_PREARM_HEADROOM_GATE"


def prearm_headroom_gate_on(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get(PREARM_HEADROOM_ENV, "") or "").strip() != "0"


def _fetch_json(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=3.0) as r:        # noqa: S310
        return json.loads(r.read().decode("utf-8"))


def reserve_allowlist_verdict(doc: Any, *, now: dt.datetime,
                              env: Optional[Mapping[str, str]] = None,
                              own_pending: Optional[Mapping[str, Any]] = None
                              ) -> Dict[str, Any]:
    """The owner-pinned reserve allowlist, judged on the published snapshot
    inside `doc`, for THIS lane's running campaign (`L5_EXPERIMENT_ID`).
    Read-only; returns {"ok": bool, "reason": ...} without headroom.
    `own_pending` (see `own_pending_reserve_context`) lets a row that is
    provably this campaign's own pending settlement be left out of the
    allowlist count; None is the strict behaviour."""
    e = os.environ if env is None else env
    return RALLOW.check(SNAP.find(doc), now=now,
                        campaign_id=(e.get(RALLOW.CAMPAIGN_ENV) or "").strip(),
                        env=e, own_pending=own_pending)


def campaign_covers(market: str, now: dt.datetime) -> bool:
    """Is `market` a window of the owner's CURRENT campaign approval?
    Enumerated: one of the named windows. Rolling: opens no earlier than one
    window before the approval was issued and no later than its
    `last_open_utc`. Unreadable is False."""
    try:
        from src import l5_campaign_approval as CA
        v = CA.campaign_decision(None, now=now, reserve=False)
        if not isinstance(v, Mapping) or not v.get("present"):
            return False
        scope = dict(v.get("scope") or {})
        if str(scope.get("series") or "") != X.MARKET_PREFIX:
            return False
        ws = window_start(market)
        if ws is None or not str(market).startswith(X.MARKET_PREFIX):
            return False
        starts = scope.get("window_starts")
        if isinstance(starts, (list, tuple)) and starts:
            for raw in starts:
                t = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                if t == ws:
                    return True
            return False
        lo = dt.datetime.fromisoformat(
            str(scope.get("last_open_utc")).replace("Z", "+00:00"))
        iss = dt.datetime.fromisoformat(
            str(scope.get("issued_utc")).replace("Z", "+00:00"))
        return iss - dt.timedelta(seconds=WINDOW_S) <= ws <= lo
    except Exception:                                          # noqa: BLE001
        return False


def own_pending_reserve_context(ex: Any, now: dt.datetime,
                                covers: Optional[Callable[[str, dt.datetime],
                                                          bool]] = None,
                                env: Optional[Mapping[str, str]] = None
                                ) -> Optional[Dict[str, Dict[str, str]]]:
    """{market: {"worst_case_usd": ...}} of markets that are PROVABLY this
    campaign's own inventory awaiting settlement, or None (strict).

    A market is listed only when ALL hold: a campaign document is set; the
    lane's DURABLE ledger loaded (`pending_settlement` raises otherwise);
    the ledger holds this lane's own fills in it and has not settled it;
    it is a window of the current campaign approval; the owner has not
    attested it is another lane's market; and its worst case (filled cost
    plus fees, less the matched quantity, plus any open order's unfilled
    notional at full price) reads. That worst case is exactly what
    `pending_worst_case_usd` and the window exposure already count against
    the loss room; nothing here changes a number. Anything unreadable
    returns None, which leaves the allowlist count check strict.

    OWN SETTLED, NOT YET BOOKED (`RALLOW.OWN_SETTLED_LAG_ENV`, default OFF;
    off, the result is exactly as before). On, a market this ledger has
    SETTLED (not provisionally, from the venue's own outcome) with fills of
    ours is also listed while that settlement is at or after its window
    close and no more than `RALLOW.OWN_PENDING_GRACE_S` old -- the anchor
    the campaign reconciliation uses for the same publisher lag -- marked
    `listed_by` when only this rule lists it; and every listed settled
    market carries `own_settled` (settled_at, settlement_pnl) so the
    allowlist can bound the publisher's row by the lane's own settled loss.
    """
    try:
        if not PROBE.campaign_configured():
            return None
        settled_lag = RALLOW.own_settled_lag_on(env)
        only_settled: set = set()
        cov = covers or campaign_covers
        foreign = set(not_this_lane_markets())
        out: Dict[str, Dict[str, str]] = {}
        #: fills the ledger holds and has not settled, PLUS markets with an
        #: open order of ours: the venue (and so the publisher) can report a
        #: fill before this lane's ledger books it, and the open order's
        #: full unfilled notional below bounds that fill's cost
        mkts = set(ex.pending_settlement())
        led = ex._ledger                                       # noqa: SLF001
        settled = led.get("settled") or {}
        for r in led["orders"].values():
            m = r.get("market")
            if not m:
                continue
            if r.get("state") in X.OPEN:
                mkts.add(str(m))
            #: SETTLED HERE, NOT YET BOOKED BY THE PUBLISHER: the lane can
            #: settle a window before the account journal books it, and the
            #: journal keeps the RECENT_UNBOOKED row meanwhile. Listed at the
            #: same pre-settlement worst case (fills only), and only while
            #: its window closed within the grace -- older rows are not ours
            #: to explain and fail closed.
            elif m in settled and (_dec(r.get("filled_qty")) or D(0)) > 0:
                ws = window_start(str(m))
                if ws is not None and (now - ws).total_seconds() <= (
                        WINDOW_S + RALLOW.OWN_PENDING_GRACE_S):
                    mkts.add(str(m))
                elif settled_lag and str(m) not in mkts and \
                        _own_settled_row(settled.get(m), m, now) is not None:
                    only_settled.add(str(m))
        #: a market some other rule already lists is not "only settled"
        only_settled -= mkts
        mkts |= only_settled
        for m in sorted(mkts):
            if m in foreign or not cov(m, now):
                continue
            legs = ex.inventory(m)
            cost = legs[C.UP]["cost"] + legs[C.DOWN]["cost"]
            if not X.straddle_payoff_sizing():
                cost += sum(ex.fees_paid(m).values(), D(0))
            sure = min(legs[C.UP]["qty"], legs[C.DOWN]["qty"])
            worst = max(D(0), cost - sure)
            #: every order not read terminal (NEW, LIVE, UNCERTAIN -- which
            #: includes cancel-requested rows and submits/cancels of unknown
            #: outcome) at its FULL unfilled size and limit price: a late
            #: fill cannot cost more. Stated so the allowlist can check it.
            n_open = n_unc = n_cxl = 0
            left_q = left_usd = D(0)
            for r in ex._ledger["orders"].values():            # noqa: SLF001
                if r.get("market") == m and r.get("state") in X.OPEN:
                    left = D(str(r.get("qty"))) - D(str(
                        r.get("filled_qty") or "0"))
                    n_open += 1
                    n_unc += int(r.get("state") == X.UNCERTAIN)
                    n_cxl += int(bool(r.get("cancel_requested")))
                    if left < 0:
                        return None
                    if left > 0:
                        notional = left * D(str(r.get("price")))
                        worst += notional
                        left_q += left
                        left_usd += notional
            if n_open and left_q == 0:
                #: an open row with nothing left is not a state we read
                return None
            out[str(m)] = {
                "worst_case_usd": str(worst),
                "coverage": {
                    "basis": RALLOW.POSITIONS_LAGGING_COVERAGE_BASIS,
                    "filled_qty": str(legs[C.UP]["qty"] + legs[C.DOWN]["qty"]),
                    "open_left_qty": str(left_q),
                    "open_left_usd": str(left_usd),
                    "open_orders": n_open, "uncertain_orders": n_unc,
                    "cancel_requested_orders": n_cxl}}
            if settled_lag and m in settled:
                own = _own_settled_row(settled.get(m), m, now)
                if own is not None and not n_open:
                    out[str(m)]["own_settled"] = own
                if m in only_settled:
                    if "own_settled" not in out[str(m)]:
                        del out[str(m)]
                        continue
                    out[str(m)]["listed_by"] = RALLOW.OWN_SETTLED_LISTED_BY
        return out
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None


def _own_settled_row(rec: Any, market: str, now: dt.datetime
                     ) -> Optional[Dict[str, Any]]:
    """The ledger's settled record of `market` as the allowlist reads it
    (`own_settled`), or None. Only a non-provisional row with a boolean
    venue outcome, a readable time at or after the window close and no
    later than `now`, no more than OWN_PENDING_GRACE_S old, and a readable
    result qualifies."""
    if not isinstance(rec, Mapping) or rec.get("provisional") is not False \
            or not isinstance(rec.get("up_won"), bool) \
            or rec.get("unresolved_orders"):
        return None
    try:
        at = dt.datetime.fromisoformat(
            str(rec.get("settled_at")).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    ws = window_start(str(market))
    pnl = _dec(rec.get("settlement_pnl"))
    if at.tzinfo is None or ws is None or pnl is None:
        return None
    if at < ws + dt.timedelta(seconds=WINDOW_S) or at > now or \
            (now - at).total_seconds() > RALLOW.OWN_PENDING_GRACE_S:
        return None
    return {"venue_resolved": True, "provisional": False,
            "settled_at": at.isoformat(), "settlement_pnl": str(pnl)}


def prearm_headroom_gate(*, url: str, now: dt.datetime,
                         fetch: Optional[Callable[[str], Any]] = None,
                         env: Optional[Mapping[str, str]] = None,
                         own_pending: Optional[Callable[[], Any]] = None
                         ) -> Dict[str, Any]:
    """{"verdict": "ARM_OK" | "REFUSE", "reason": ...}. Never writes state.

    REFUSE on: no URL, unreadable document, no snapshot, a snapshot the
    shared reader refuses (stale, hash, sequence, inconsistent, headroom
    <= 0), or a reconciliation status other than exactly RECONCILED (the
    reader alone also accepts RESERVED; this gate does not)."""
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, verdict="REFUSE", reason=reason,
                    latch_written=False)

    if not url:
        return no("ACCOUNT_SNAPSHOT:URL_NOT_SET", env=RISK_URL_ENV)
    try:
        doc = (fetch or _fetch_json)(url)
    except Exception as exc:                                   # noqa: BLE001
        return no("ACCOUNT_SNAPSHOT:UNREADABLE:%s" % type(exc).__name__)
    v = SNAP.evaluate(doc, now=now, max_age_s=RISK_MAX_AGE_S)
    keep = {k: v.get(k) for k in (
        "sequence", "age_s", "content_sha256", "reconciliation_status",
        "reconciliation_reasons", "binding", "headroom_usd",
        "lifetime_headroom_usd", "conservative_lifetime_usd",
        "unresolved_reserve_usd", "reported") if k in v}
    if not v.get("ok"):
        return no(str(v.get("reason")), **keep)
    if v.get("reconciliation_status") != SNAP.RECONCILED:
        #: OWNER-PINNED RESERVE ALLOWLIST (default OFF; see
        #: `l5_arm_reserve_allowlist`). Off, this is the strict RECONCILED
        #: refusal exactly as before. On, RESERVED passes only if every
        #: reserve item is the owner's pinned one; headroom is untouched and
        #: the headroom check below still runs.
        if not (v.get("reconciliation_status") == SNAP.RESERVED
                and RALLOW.on(env)):
            return no("ACCOUNT_SNAPSHOT:RECONCILIATION_%s"
                      % str(v.get("reconciliation_status"))[:24], **keep)
        #: `own_pending` is passed only under OWN_SETTLED_LAG_ENV (see
        #: `main`); None -- every caller before it -- is strict as before
        _op = None
        if own_pending is not None:
            try:
                _op = own_pending()
            except Exception:                                  # noqa: BLE001
                _op = None
        _ra = reserve_allowlist_verdict(doc, now=now, env=env,
                                        own_pending=_op)
        keep["reserve_allowlist"] = _ra
        if not _ra.get("ok"):
            return no("ACCOUNT_SNAPSHOT:%s" % _ra.get("reason"), **keep)
    try:
        if Decimal(str(v.get("lifetime_headroom_usd"))) <= 0:
            return no("ACCOUNT_SNAPSHOT:NO_HEADROOM:LIFETIME", **keep)
    except (InvalidOperation, ValueError):
        return no("ACCOUNT_SNAPSHOT:FIGURES_UNREADABLE", **keep)
    #: PRE-ARM VENUE-AUTHORITATIVE CHECK (2026-12-17): when this lane runs
    #: the venue-authoritative account check (SHADOW or ENFORCE), the very
    #: check every in-window step applies is applied here first, on the same
    #: document, so a configuration it would refuse (e.g. a published
    #: ceiling above AUTHORIZED_CEILING_USD) cannot pass arming. Read only.
    if VAUTH.lane_mode(env) != VAUTH.OFF:
        _risk = doc.get("account_risk") if isinstance(doc, Mapping) else None
        _va = VAUTH.from_risk(_risk, now=now, lane=str(X.STRATEGY))
        keep["venue_authoritative"] = {k: _va.get(k) for k in (
            "ok", "reason", "sequence", "ceiling_usd", "lane_headroom_usd",
            "headroom_usd")}
        if not _va.get("ok"):
            return no("PREARM_%s" % _va.get("reason"), **keep)
    return dict(keep, verdict="ARM_OK", reason=None)


def clear_latch_if_owner_asked(ex: Any, now: dt.datetime
                                ) -> Optional[Dict[str, Any]]:
    """Run the owner's latch reset, if a reset document is set. Else None.

    The conditions `PMODE.clear_latch` requires are established HERE, from
    this lane's own ledger, switches and the watchdog's record, and any one
    that cannot be read is simply left out -- which is a refusal there, not
    a pass. It never arms: the lane must be unable to submit (no arm token
    AND the shadow lock engaged) for a reset to be accepted at all.
    """
    raw = os.getenv(PMODE.LATCH_RESET_ENV)
    if not (raw or "").strip():
        return None
    safe: Dict[str, Any] = {}
    wd = shared_halt((os.getenv(HALT_URL_ENV) or "").strip())
    safe["watchdog_halt_clear"] = wd.get("ok") is True
    try:
        safe["own_live_orders"] = len(ex.live_orders())
        exp = account_exposure_of(ex)
        if exp is not None:
            safe["own_exposure_usd"] = exp
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
    safe["lane_can_submit"] = bool(
        os.environ.get(X.LIVE_ENV) == X.ARM_TOKEN
        or not AUTH.shadow_lock_engaged())
    out = PMODE.clear_latch(raw=raw, now=now, safe=safe)
    return dict(out, watchdog=wd.get("reason"),
                conditions={k: str(v) for k, v in safe.items()})


def account_exposure_of(ex: Any) -> Optional[Decimal]:
    """This lane's own resting plus filled, unsettled notional, or None."""
    try:
        got = _dec((ex.account_exposure() or {}).get("own_usd"))
        return got
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None


def depth_from_snapshot(snap: Mapping[str, Any]) -> Dict[str, Any]:
    """What `Session.book_depth` reports for one authenticated snapshot."""
    out: Dict[str, Any] = {"read": True}
    if X.first_check_active():
        # Local receipt of the most recent book for this slug. Heartbeats
        # and traffic for other markets refresh only the socket clock.
        out["last_update_t"] = snap.get("last_update_t")
        out["btc5m_frame_time"] = snap.get("btc5m_frame_time")
    for k in ("bid", "ask", "bid_shares", "ask_shares", "book_updates",
              "stream_age_s", "market_state", "source"):
        v = snap.get(k)
        out[k] = None if v is None else str(v)
    if X.market_book_integrity_on():
        #: POSITION CYCLE / INDEPENDENT V1 (off: no key added): the stream's own liveness
        #: evidence for THIS market, as given (booleans kept). Read by
        #: `cycle_auth_quote` on every decision and pre-send read.
        for k in X.CYCLE_BOOK_LIVENESS_KEYS:
            if k in snap:
                out[k] = snap.get(k)
    _ogc = X._MH().open_gate_config()
    if _ogc is not None and _ogc.get("max_spread_ticks") is not None:
        #: OPENING SPREAD GATE on (default off: no key added): the
        #: stream's liveness evidence, as given (booleans kept)
        for k in ("connected", "gap_suspected", "conn_age_s",
                  "slug_frame_age_s", "book_change_age_s"):
            if k in snap:
                out[k] = snap.get(k)
    return out


def cycle_auth_quote(depth: Any, **kw: Any) -> Dict[str, Any]:
    """`SAFE.verified_auth_quote`, then (POSITION CYCLE only) the market's
    own liveness evidence. With the cycle off this IS verified_auth_quote.

    The shared check's age is the socket's last frame of ANY kind. With
    the cycle on a verified quote is additionally refused when the socket
    is not connected, a reconnect backlog is draining, or this market has
    not sent a complete two-sided book within the stream's own dead-socket
    bound (`X.cycle_book_liveness_fault`). Refusals only: the caller then
    holds an unpriced book exactly as for any other refusal."""
    aq = SAFE.verified_auth_quote(depth, **kw)
    if not aq.get("ok"):
        return aq
    why = X.cycle_book_liveness_fault(depth)
    if why is None:
        return aq
    return {"ok": False, "reason": why, "bid": None, "ask": None,
            "source": "authenticated_ws",
            #: the shared check PASSED; only the cycle's own liveness rule
            #: refused (see `X.cycle_liveness_keep`)
            "cycle_liveness_only": why,
            "liveness": {k: (None if depth.get(k) is None else str(depth.get(k)))
                         for k in X.CYCLE_BOOK_LIVENESS_KEYS}}


def step_book(book: Mapping[str, Any],
              sized: Mapping[str, Any]) -> Dict[str, Any]:
    """The book the executor is stepped with: prices from the public record,
    depth from the freshness-checked sizing, and the venue's own order
    constraints carried through UNCHANGED.

    THE DEFECT THIS FIXES. `public_book` has carried the venue's minimum
    quantity and tick since the venue-constraints gate was added, and the
    gate reads them from the book it is stepped with. This dict was built
    by hand from five keys and dropped them, so with
    `L5_BTC5M_VENUE_CONSTRAINTS=REQUIRE` every production decision held on
    VENUE_CONSTRAINTS_UNVERIFIED: the gate could be switched on only by
    switching trading off. The end-to-end test stepped the executor with
    `public_book`'s output directly and so never saw it.

    Only keys the public record actually carried are passed, so "the venue
    did not say" stays distinguishable from "nobody looked", and with the
    gate off nothing reads them.
    """
    out: Dict[str, Any] = {"bid": book.get("bid"), "ask": book.get("ask"),
                           "age_s": book.get("age_s"),
                           "bid_shares": sized.get("bid_shares"),
                           "ask_shares": sized.get("ask_shares")}
    for k in (VC.BOOK_MIN_QTY, VC.BOOK_TICK, VC.BOOK_FEE,
              "auth_bid", "auth_ask", "price_source",
              "auth_book_proof",
              #: present only under independent accumulation v1
              X.INDEPENDENT_QUOTE_FRAME_KEY,
              #: present only with the position cycle on
              "market_book_age_s",
              #: present only with the position cycle on AND a refusal
              #: that came from the cycle's own liveness rule alone
              "cycle_liveness_only",
              #: present only with the opening spread gate on
              "freshness",
              #: present only under L5_BTC5M_TAKER_OPEN=YES (with_ladder)
              "ask_rungs"):
        if k in book:
            out[k] = book[k]
    return out


def auth_priced_book(public: Mapping[str, Any], auth: Mapping[str, Any],
                     aq: Mapping[str, Any]
                     ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(book to price on, sized depth) for one step.

    Verified authenticated quote: bid/ask/age come from it, the venue
    constraint keys of the public record are kept, the authenticated
    quote is carried as `auth_bid`/`auth_ask` for the executor's post-only
    guard, and depth is sized against the same book. Otherwise the book
    carries no price (the controller holds BOOK_UNUSABLE, cancelling) and
    no size, with the refusal named in `book_reason`.
    """
    out: Dict[str, Any] = dict(public or {})
    # Public data cannot supply evidence of an authenticated market update.
    out.pop("auth_book_proof", None)
    if aq.get("ok"):
        if X.first_check_active():
            out["auth_book_proof"] = (aq.get("book_updates"),
                                      auth.get("last_update_t"),
                                      auth.get("btc5m_frame_time"))
        if X.independent_v1_on():
            #: INDEPENDENT V1 ONLY: which verified frame this book is (the
            #: stream's update counter and its receipt time), so the
            #: executor's stable-quote rule can tell two frames from one
            #: frame read twice
            out[X.INDEPENDENT_QUOTE_FRAME_KEY] = (aq.get("book_updates"),
                                                  auth.get("last_update_t"))
        out.update(bid=aq["bid"], ask=aq["ask"],
                   age_s=_dec(aq.get("stream_age_s")),
                   auth_bid=aq["bid"], auth_ask=aq["ask"],
                   price_source="AUTH_WS")
        if X.market_book_integrity_on():
            #: age of THIS market's last complete two-sided book frame
            #: (`age_s` above is the socket's last frame of any kind)
            out["market_book_age_s"] = _dec(auth.get("btc5m_full_age_s"))
        _ogc = X._MH().open_gate_config()
        if _ogc is not None and _ogc.get("max_spread_ticks") is not None:
            #: OPENING SPREAD GATE on (default off: key absent, the book
            #: is byte-identical): the stream's own liveness evidence and
            #: the public record just read, for `MH.book_freshness`.
            #: Evidence only -- no price is taken from the public record.
            out["freshness"] = {
                "connected": auth.get("connected"),
                "gap_suspected": auth.get("gap_suspected"),
                "conn_age_s": auth.get("conn_age_s"),
                "slug_frame_age_s": auth.get("slug_frame_age_s"),
                "book_change_age_s": auth.get("book_change_age_s"),
                "public": {"bid": (public or {}).get("bid"),
                           "ask": (public or {}).get("ask"),
                           "age_s": (public or {}).get("age_s")}}
        sized = SAFE.depth_for_pricing(
            book=None, auth=auth,
            public={"bid": aq["bid"], "ask": aq["ask"],
                    "age_s": aq.get("stream_age_s")})
        return out, sized
    out.update(bid=None, ask=None, price_source=None,
               book_reason=aq.get("reason"))
    out.pop("cycle_liveness_only", None)
    if (X.market_book_integrity_on()
            and aq.get("cycle_liveness_only")):
        out["cycle_liveness_only"] = aq["cycle_liveness_only"]
    return out, {"ok": False, "reason": aq.get("reason"),
                 "bid_shares": None, "ask_shares": None}


def step_book_reason(book: Mapping[str, Any], rep: Any) -> Any:
    """Why the step's book was unusable. Never None on a BOOK_UNUSABLE
    step: the read failure, the authenticated-quote refusal, or the
    defect the controller's own test found in the quote. Reporting only."""
    r = book.get("reason") or book.get("book_reason")
    if r or not isinstance(rep, Mapping) or rep.get("why") != "BOOK_UNUSABLE":
        return r
    bid, ask = _dec(book.get("bid")), _dec(book.get("ask"))
    age = _dec(book.get("age_s"))
    if bid is None or ask is None:
        return "QUOTE_MISSING:%s" % ("BID" if bid is None and ask is not None
                                     else "ASK" if ask is None
                                     and bid is not None else "BOTH")
    if age is None or age < 0:
        return "BOOK_AGE_UNREADABLE"
    if bid <= 0:
        return "BID_NOT_POSITIVE"
    if ask <= bid:
        return "CROSSED_OR_LOCKED"
    if ask >= 1:
        return "ASK_AT_OR_ABOVE_ONE"
    return "BOOK_UNUSABLE_UNCLASSIFIED"


def campaign_step_fields(rep: Any) -> Dict[str, Any]:
    """The campaign loss check this step ran, when `_place` ran it, and the
    terminal latch when set. Absent otherwise. Reporting only."""
    if not isinstance(rep, Mapping):
        return {}
    out: Dict[str, Any] = {}
    cl = (rep.get("exposure") or {}).get("campaign_loss_halt")
    if isinstance(cl, Mapping):
        out["campaign_loss"] = {k: cl.get(k) for k in (
            "reason", "loss_basis", "gross_lost_usd", "gross_room_usd",
            "max_loss_usd", "campaign_id")}
    if isinstance(rep.get("campaign_terminal"), Mapping):
        out["campaign_terminal"] = dict(rep["campaign_terminal"])
    return out


#: the venue-equity blocks the account-risk record must carry, and the
#: prefix each one's refusal is reported under.
EQUITY_BLOCKS = (("portfolio_drawdown", "ACCOUNT_DRAWDOWN"),
                 ("equity_baseline", "ACCOUNT_EQUITY_BASELINE"))


def accumulation_step_fields(rep: Mapping[str, Any]) -> Dict[str, Any]:
    """The STEP line's accumulation fields: the window's arm (with its
    reason, e.g. EXPECTED_HASH_NOT_SET) and the accumulation evaluation,
    refusals included. Empty unless L5_BTC5M_ACCUMULATION is set. Never
    raises."""
    try:
        if not (os.environ.get(X.ACCUMULATION_ENV) or "").strip():
            return {}
        arm = rep.get("accumulation_arm")
        return {"accumulation_arm": dict(arm) if isinstance(arm, Mapping)
                else arm,
                "accumulation_arm_reason": (arm or {}).get("why")
                if isinstance(arm, Mapping) else None,
                "accumulation_eval": rep.get("accumulation_eval"),
                "accumulation_housekeeping":
                    rep.get("accumulation_housekeeping")}
    except Exception as exc:                                   # noqa: BLE001
        return {"accumulation_arm": {"error": type(exc).__name__}}


class OwnSettled(Decimal):
    """This strategy's settled result today, WITH the markets it came from.

    A Decimal, so every existing reader of the total is unchanged; the
    per-market breakdown rides along as `by_market` for the one reader
    that needs it.

    THE DEFECT THIS CARRIES THE FIX FOR. `account_risk` added this lane's
    settled losses to the account ledger's figures on the assumption that
    the other service never books them. It does: it adopts this lane's
    venue position, retires it at settlement and restates it from venue
    cost. Live 2026-11-20 17:08Z the first window's -0.0114 was therefore
    counted twice -- the day read -0.0228 against a true -0.0114.
    """
    by_market: Optional[Dict[str, Decimal]] = None
    #: every market ever settled: {market: {"at": datetime, "pnl": Decimal}}
    history: Optional[Dict[str, Dict[str, Any]]] = None
    #: markets this lane's DURABLE ledger holds fills in and has not yet
    #: settled (`pending_settlement()`); None when it could not be read
    pending: Optional[frozenset] = None

    @classmethod
    def of(cls, by_market: Mapping[str, Decimal],
           history: Optional[Mapping[str, Mapping[str, Any]]] = None,
           pending: Optional[Any] = None) -> "OwnSettled":
        out = cls(sum(by_market.values(), D(0)))
        out.by_market = dict(by_market)
        out.history = None if history is None else {
            str(m): dict(r) for m, r in history.items()}
        out.pending = None if pending is None else frozenset(
            str(m) for m in pending)
        return out


def _own_not_in_account_ledger(own: Any, risk: Mapping[str, Any]
                               ) -> Tuple[Decimal, List[str], Dict[str, str]]:
    """(loss to add, markets added in full, {market: shortfall added}).

    THE RULE, per market this lane settled today, with `o` its own result
    from its own authenticated fills and `b` what the account service says
    it booked that market at:

        b not published for that market   add  min(0, o)       -- all of it
        b published and readable          add  min(0, o - b)   -- the gap

    WHY THE GAP AND NOT "SKIP IF LISTED". A market being retired there does
    not mean its loss is in that service's figure. It adopts only this
    lane's NET position and first books it at a $1-a-share bound: when the
    residual side wins that books ZERO, while matched pairs bought above
    1.00 lost money here. It also retires rows at zero when an account is
    closed flat. Skipping on the name alone would have hidden those losses.

    WHAT THIS GUARANTEES. The account figure contains b. After the
    addition the market counts for  b + min(0, o - b) = min(b, o),  which
    is never better than this lane's own result -- whatever b is, and
    however stale, because b and the day figure it is part of come from the
    same record. So the correction can remove only what is provably counted
    twice. It cannot make a loss disappear.

    NOTHING PUBLISHED ADDS EVERY LOSS, MARKET BY MARKET: no
    `retired_results_utc_day`, one for another UTC day, or an unreadable
    one adds  sum of min(0, o)  over this lane's markets. An amount that
    cannot be read for ONE market adds that market in full.

    A GAIN IS NEVER ADDED AND NEVER OFFSETS ANOTHER MARKET'S LOSS. Before
    this the fallback was min(0, total), which let a gain here cancel a
    loss here -- while the account service could ALSO have booked that
    gain. A fully matched window bought above 1.00 (a loss that service
    never sees) beside a window whose winning residual it booked as a gain
    then read as no loss at all. Flooring each market closes that with or
    without the publication; it can only add loss.

    Only when this lane's result arrives with no breakdown at all is the
    total used, as `min(0, total)`.
    """
    total = min(D(0), Decimal(own))
    by = getattr(own, "by_market", None)
    if not isinstance(by, Mapping):
        return total, [], {}
    floor = sum((min(D(0), v) for v in by.values()), D(0))
    pub = risk.get("retired_results_utc_day")
    booked = pub.get("results") if isinstance(pub, Mapping) else None
    if not isinstance(booked, Mapping) \
            or str(pub.get("utc_day")) != str(risk.get("utc_day")):
        return floor, sorted(by), {}
    add, full, gaps = D(0), [], {}
    for m in sorted(by):
        o = by[m]
        b = _dec(booked.get(m)) if m in booked else None
        if b is None:
            add += min(D(0), o)
            full.append(m)
        else:
            gap = min(D(0), o - b)
            add += gap
            gaps[m] = str(gap)
    return add, full, gaps


#: A CAMPAIGN DOES NOT TRADE PAST A WINDOW THE ACCOUNT LEDGER HAS NOT
#: RECONCILED.
#:
#: With one window per arming, the owner compared the lane's settled result
#: with the account ledger's before the next window was armed. A campaign
#: document covers many windows in one arming, so that comparison has to be
#: made by the code or it is not made.
#:
#: While a campaign document is SET (valid or not), nothing may be submitted
#: unless EVERY market this lane has traded today is
#:   (a) settled in this lane's own ledger -- `Session.gates` refuses while
#:       an earlier window is still awaiting the venue's settlement; and
#:   (b) published by the account service with a result within
#:       CAMPAIGN_RECON_TOLERANCE_USD of this lane's own.
#: One that is missing, unreadable or further away refuses. THERE IS NO
#: GRACE (owner decision 2026-11-21, replacing a 40-minute allowance): a
#: reconciliation that is merely pending is a refusal too, so the lane
#: WAITS -- it does not trade through the uncertainty. The account service
#: takes 10-17 minutes to restate a window from the venue's fills, so a
#: campaign trades roughly one window in four or five. That is accepted.
#:
#: It can only ADD a refusal, and only under a campaign document: with none
#: set this returns None and nothing reads it.
CAMPAIGN_RECON_GRACE_S = 0.0

#: =================== CONSECUTIVE WINDOWS, ON VERIFIED EXPOSURE ==========
#:
#: Owner decision 2026-11-21 (after a campaign in which every second window
#: was sat out): each listed window should be ELIGIBLE to trade, provided
#: what is still open from the window before it is independently verified
#: and bounded. OFF unless the switch is exactly the token; off, everything
#: above applies unchanged (wait for settlement AND reconciliation).
#:
#: ON, a window may trade while the window before it is unsettled, when
#: ALL of these hold -- and any one failing sits the window out as before:
#:   * AT MOST ONE earlier market is unsettled;
#:   * this lane has no order still open in it;
#:   * the VENUE'S own position row for it agrees with this lane's ledger
#:     on both legs (or the venue already reports it settled), read fresh
#:     once per window;
#:   * its worst case comes off the campaign's loss room before anything
#:     is reserved (`Btc5mExecutor.pending_worst_case_usd`, always on);
#:   * every market settled more than CAMPAIGN_RECON_DEADLINE_S ago is in
#:     the account ledger within the tolerance. A younger settlement is
#:     still being restated and does not refuse; an older one that is
#:     missing or different does.
#: The earlier window is settled DURING the next one (a read every
#: MIDWINDOW_SETTLE_S), so its cost stops occupying the exposure limit as
#: soon as the venue settles it.
CAMPAIGN_OVERLAP_ENV = "L5_BTC5M_CAMPAIGN_OVERLAP"
CAMPAIGN_OVERLAP_TOKEN = "ONE_VERIFIED_UNSETTLED_WINDOW"
#: how long the account service is given to restate a settled window.
#: Measured 2026-11-21: 2 minutes in both campaign windows.
CAMPAIGN_RECON_DEADLINE_S = 600.0
MIDWINDOW_SETTLE_S = 15.0


#: WHAT THIS LANE VERIFIED AGAINST THE VENUE WHEN A WINDOW CLOSED.
#:
#: Observed 2026-11-21 18:40:30Z: the 18:35 window had closed, the venue had
#: already dropped its position row, and the venue had not yet reported the
#: market settled (it did 13 s later). The overlap check found neither a row
#: to compare nor a settlement, refused, and the 18:40 window was sat out.
#:
#: But five seconds earlier this same process had read that row for the
#: closing window's own reconciliation, and it agreed. That read is kept
#: here -- in memory only, so a restart forgets it and the strict check
#: applies again -- and the overlap check accepts it, for
#: CLOSE_VERIFIED_MAX_AGE_S, when the venue has no row to show any more.
#: It is recorded ONLY when the venue's row was read and both legs equal
#: this lane's ledger.
CLOSE_VERIFIED: Dict[str, Dict[str, Any]] = {}
CLOSE_VERIFIED_MAX_AGE_S = 300.0
#: FINISHED-WINDOW WORST CASE: seconds between failed proof attempts
FINISHED_RETRY_S = 5.0
FINISHED_RETRY_BUSY_S = 30.0


def note_close_verification(market: str, recon: Any, legs: Any,
                            at: float, matched: Any = None
                            ) -> Optional[Dict[str, Any]]:
    """Record a close-time agreement on BOTH legs, or nothing. Never raises.

    `matched` is `MV.matched_no_row_evidence` for this market: the only way
    a no-row close with non-zero legs is recorded (a matched pair the venue
    nets away). It is stored, ids and fills, and re-checked on use."""
    try:
        if not (isinstance(recon, Mapping) and recon.get("read")
                and recon.get("agrees") is True):
            return None
        rows = recon.get("venue_rows") or []
        up_q, dn_q = legs[C.UP]["qty"], legs[C.DOWN]["qty"]
        if len(rows) == 1:
            up = _dec(rows[0].get("qtyBoughtDecimal"))
            dn = _dec(rows[0].get("qtySoldDecimal"))
            if up is None or dn is None or up != up_q or dn != dn_q:
                return None
        elif rows:
            #: several rows: not verified
            return None
        elif up_q != 0 or dn_q != 0:
            #: none while we hold something: verified only as a matched
            #: pair proved from the venue's own terminal order records
            if not (isinstance(matched, Mapping) and matched.get("ok") is True
                    and matched.get("up") == str(up_q)
                    and matched.get("down") == str(dn_q)):
                return None
            rec = {"at": float(at), "up": str(up_q), "down": str(dn_q),
                   "matched": dict(matched)}
            CLOSE_VERIFIED[str(market)] = rec
            return rec
        rec = {"at": float(at), "up": str(up_q), "down": str(dn_q)}
        CLOSE_VERIFIED[str(market)] = rec
        return rec
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None


#: PREVIOUS-WINDOW VERIFICATION READ RETRY (default OFF; exactly "ON").
#: Observed 2026-12-22 (campaign btc5m-wwrepair 02:30Z): the venue read for
#: the 02:40Z window raised an HTTP error at 02:45:12Z and at 02:50:05Z,
#: `_verify_unsettled` returned CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED on the
#: first step of each next window, and two of six windows sat out. The
#: window then settled 16 s after the second refusal.
#: ON changes two things and nothing else:
#:   * each venue read in that verification is tried up to
#:     PREV_WINDOW_READ_ATTEMPTS times inside the SAME gate call;
#:   * if the SETTLEMENT read still fails, the venue's answer is treated as
#:     "not known to be terminal", so the evidence the guard already demands
#:     for an unsettled window is still demanded in full (close-verified
#:     legs, or a matched pair proved from terminal order records). A failed
#:     POSITIONS read still refuses: there is no other source for the legs.
#: It accepts no new kind of evidence, raises no limit, and does not touch
#: CAMPAIGN_WINDOW_SAT_OUT: a window that is refused is still sat out to its
#: end and is never joined part-way.
PREV_WINDOW_READ_RETRY_ENV = "L5_BTC5M_PREV_WINDOW_READ_RETRY"
PREV_WINDOW_READ_ATTEMPTS = 3
PREV_WINDOW_READ_BACKOFF_S = 0.25


def newest_switches_doc() -> Dict[str, Any]:
    """Reporting only: the finished-window charge, profit keep and the
    previous-window read retry as the code resolves them; {} when none is
    set, so an unset lane's boot line is unchanged."""
    from src import l5_btc5m_profit_keep as PK
    if not any((os.environ.get(k) or "").strip()
               for k in (FL.ENV, PK.ENV, PREV_WINDOW_READ_RETRY_ENV)):
        return {}
    pk = PK.config()
    return {"newest_switches": {
        "finished_window_worst_case": FL.on(),
        "prev_window_read_retry": prev_window_read_retry(),
        "profit_keep": ({k: v if isinstance(v, bool) else str(v)
                         for k, v in pk.items()}
                        if isinstance(pk, dict) else pk)}}


def prev_window_read_retry(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (e.get(PREV_WINDOW_READ_RETRY_ENV) or "").strip() == "ON"


class _PrevWindowReadError(Exception):
    """A previous-window venue read that failed every attempt."""

    def __init__(self, stage: str, attempts: int, cause: BaseException):
        super().__init__(stage)
        self.stage, self.attempts, self.cause = stage, attempts, cause


def _prev_window_read(owner: Any, stage: str, fn: Callable[[], Any]) -> Any:
    """One previous-window venue read. With the retry OFF this is just
    `fn()`. ON: up to PREV_WINDOW_READ_ATTEMPTS tries with a short backoff,
    then `_PrevWindowReadError` naming the stage. A plain function, not a
    method: `_verify_unsettled` is also run against stand-in objects (the
    durable stop's reconciliation) that are not a Session."""
    if not prev_window_read_retry():
        return fn()
    sleep = getattr(owner, "sleep", None) or time.sleep
    last: Optional[BaseException] = None
    for i in range(PREV_WINDOW_READ_ATTEMPTS):
        try:
            return fn()
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            last = exc
            if i + 1 < PREV_WINDOW_READ_ATTEMPTS:
                sleep(PREV_WINDOW_READ_BACKOFF_S * (i + 1))
    raise _PrevWindowReadError(stage, PREV_WINDOW_READ_ATTEMPTS, last)


def close_verified(market: str, legs: Any, now: float) -> bool:
    """Was `market` verified at its close, recently, at the SAME legs the
    ledger holds now?"""
    rec = CLOSE_VERIFIED.get(str(market))
    if not rec or rec.get("matched") is not None:
        #: a matched record is never accepted on age alone: see
        #: `Session._matched_no_row_ok`, which re-reads the venue
        return False
    try:
        age = float(now) - float(rec["at"])
        return (0 <= age <= CLOSE_VERIFIED_MAX_AGE_S
                and rec["up"] == str(legs[C.UP]["qty"])
                and rec["down"] == str(legs[C.DOWN]["qty"]))
    except (TypeError, ValueError, KeyError):
        return False


#: HOW MANY EARLIER UNSETTLED WINDOWS THE OVERLAP GATE TOLERATES (default
#: OFF = 1, the behaviour above). Observed 2026-12-13: the venue's own
#: settlement took 8-10 minutes after close, so with a 5-minute cadence two
#: earlier windows are routinely unsettled and CAMPAIGN_TOO_MANY_UNSETTLED_
#: WINDOWS sat out 4 of 12. Exactly "2" raises the count to 2; unset, "1"
#: or anything else keeps 1. Only read when CAMPAIGN_OVERLAP_ENV is on, and
#: every per-market verification still applies to EACH unsettled window.
#: It changes no limit: every unsettled window's worst case already comes
#: off the campaign room (`pending_worst_case_usd`) and every hold stays in
#: the shared reservation until the venue settles it. At 2 the gate also
#: refuses when the unsettled windows could complete the consecutive-loss
#: stop (see `Session._pending_consec_refusal`).
MAX_UNSETTLED_ENV = "L5_BTC5M_MAX_UNSETTLED_WINDOWS"
MAX_UNSETTLED_CEILING = 2


def max_unsettled_windows(env: Optional[Mapping[str, str]] = None) -> int:
    e = os.environ if env is None else env
    raw = (e.get(MAX_UNSETTLED_ENV) or "").strip()
    return MAX_UNSETTLED_CEILING if raw == str(MAX_UNSETTLED_CEILING) else 1


def campaign_overlap() -> bool:
    return (os.environ.get(CAMPAIGN_OVERLAP_ENV) or "").strip() \
        == CAMPAIGN_OVERLAP_TOKEN
CAMPAIGN_RECON_TOLERANCE_USD = D("0.005")

#: OWNER-NAMED MARKETS THE ACCOUNT LEDGER HOLDS AT A CONSERVATIVE BOUND.
#: When the account service could not attest a retired market's cost it
#: books the $1/share upper bound (UNKNOWN_COST_UPPER_BOUND) and keeps it
#: (incident 2026-12-15, 0240z: own +0.0623 from venue fills, account
#: -0.31 at the bound). That row then never reconciles, and every campaign
#: window that UTC day sits out. Exact slugs named here (comma-separated)
#: are accepted ONLY when the account's figure is the MORE conservative one
#: (account <= own + tolerance): every loss limit already reads the worse
#: number, so accepting it relaxes nothing. An account figure better than
#: our own still refuses, an unnamed market still refuses, unset = no change.
CAMPAIGN_RECON_ACCEPT_BOUND_ENV = "L5_BTC5M_CAMPAIGN_RECON_ACCEPT_BOUND"


def campaign_recon_accept_bound(env: Optional[Mapping[str, str]] = None
                                ) -> List[str]:
    e = os.environ if env is None else env
    raw = e.get(CAMPAIGN_RECON_ACCEPT_BOUND_ENV) or ""
    return sorted({x.strip() for x in raw.split(",") if x.strip()})


def campaign_reconciliation(own: Any, risk: Mapping[str, Any],
                            now: dt.datetime,
                            env: Optional[Mapping[str, str]] = None
                            ) -> Optional[Dict[str, Any]]:
    """None when no campaign document is set; else the verdict."""
    if not PROBE.campaign_configured(env):
        return None
    grace = (CAMPAIGN_RECON_DEADLINE_S if campaign_overlap()
             else CAMPAIGN_RECON_GRACE_S)
    by = getattr(own, "by_market", None)
    hist = getattr(own, "history", None)
    if not isinstance(by, Mapping) or not isinstance(hist, Mapping):
        #: without the per-market breakdown nothing can be compared, and a
        #: comparison that cannot be made is not a pass
        return {"ok": False, "why": "OWN_RESULTS_HAVE_NO_BREAKDOWN"}
    pub = risk.get("retired_results_utc_day")
    booked = pub.get("results") if isinstance(pub, Mapping) else None
    readable = isinstance(booked, Mapping) and str(pub.get("utc_day")) \
        == str(risk.get("utc_day"))
    due, waiting, bad, flat = [], [], {}, []
    accept = set(campaign_recon_accept_bound(env))
    accepted: Dict[str, Any] = {}
    for m in sorted(by):
        at = (hist.get(m) or {}).get("at") if isinstance(
            hist.get(m), Mapping) else None
        try:
            age = (now - at).total_seconds()
        except (TypeError, ValueError):
            bad[m] = "SETTLED_TIME_UNREADABLE"
            continue
        if age < grace:
            waiting.append(m)
            continue
        due.append(m)
        if not readable:
            bad[m] = "ACCOUNT_RESULTS_NOT_PUBLISHED"
            continue
        b = _dec(booked.get(m)) if m in booked else None
        #: LIKE FOR LIKE. The account service books  redemption - cost  and
        #: no fee, so what is compared with it is this lane's RECORDED
        #: figure. The loss limits read `by[m]`, which is net of fees.
        mine = _recorded(hist.get(m), by[m])
        if b is None and _flat_at_venue_not_a_loss(hist.get(m), by[m]):
            #: MATCHED AND NOT A LOSS (live 2026-12-03, 2005z). The venue
            #: nets UP (buy YES) against DOWN (sell YES), so a fully
            #: matched window is a FLAT row there; the account service
            #: retires only rows it sees drift on, so it can never book
            #: one. With no residual and a result >= 0 there is no loss
            #: for its ledger to contain, and the loss figure adds
            #: min(0, o) = 0 for it either way. Anything else missing
            #: still fails closed.
            flat.append(m)
            continue
        if b is None:
            bad[m] = "NOT_IN_THE_ACCOUNT_LEDGER"
        elif abs(b - mine) > CAMPAIGN_RECON_TOLERANCE_USD:
            if m in accept and b <= mine + CAMPAIGN_RECON_TOLERANCE_USD:
                accepted[m] = {"own": str(mine), "account": str(b),
                               "basis": "ACCOUNT_MORE_CONSERVATIVE"}
                continue
            bad[m] = "DIFFERS:own=%s,account=%s" % (mine, b)
    out = {"ok": not bad, "why": None if not bad else
            "CAMPAIGN_LEDGER_NOT_RECONCILED",
            "checked": due, "within_grace": waiting, "failed": bad,
            "matched_flat_not_booked": flat,
            "grace_s": grace,
            "tolerance_usd": str(CAMPAIGN_RECON_TOLERANCE_USD)}
    if accept:
        out["accepted_conservative_bound"] = accepted
        out["accept_bound_named"] = sorted(accept)
    return out


def _recorded(row: Any, net: Decimal) -> Decimal:
    """The figure the ledger RECORDED for a settled market: `pnl` of a
    history row that also carries `net_pnl` (the executor's own rows);
    `net` -- the figure handed in -- for any other row, as before."""
    if isinstance(row, Mapping) and row.get("net_pnl") is not None \
            and isinstance(row.get("pnl"), Decimal):
        #: restated to the venue's own commission where a fee adjustment
        #: stands (`X.history_recorded`); `pnl` as recorded otherwise
        return X.history_recorded(row)
    return net


def _flat_at_venue_not_a_loss(row: Any, own_pnl: Any) -> bool:
    """True only for a settled row that is FULLY MATCHED (residual 0), not
    provisional, with no open or uncertain order, fees in its cost, on an
    authenticated cost basis, with a result >= 0 that agrees with the lane's
    own figure. Generic: nothing names a market. Unreadable is False.
    This is RISK reconciliation only; it says nothing about cash credit."""
    if not isinstance(row, Mapping):
        return False
    r = row.get("residual_qty")
    p = X.history_recorded(row)
    o = _dec(own_pnl)
    if not isinstance(r, Decimal) or r != 0 or p is None or o is None:
        return False
    if row.get("provisional") is not False:
        return False
    if row.get("unresolved_orders") != []:
        #: no order of the window may be open or uncertain
        return False
    vf = row.get("venue_fees_usd")
    if row.get("fees_in_cost") is not True and not (
            isinstance(vf, Decimal) and vf == 0):
        #: a result that might not carry its fees is not known >= 0. A row
        #: written before `fees_in_cost` existed passes only when the
        #: venue reported zero fees on every one of its orders.
        return False
    if row.get("cost_basis") != ORIGIN.BASIS_AUTHENTICATED:
        return False
    return p >= 0 and o >= 0 and p == o


NOT_THIS_LANE_ENV = "L5_BTC5M_NOT_THIS_LANE_MARKETS"
_SLUG_OK = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-")


def not_this_lane_markets() -> Tuple[str, ...]:
    """Exact market slugs the owner attests this lane never traded.
    Comma-separated. A token that is not a plain slug is dropped, so a
    wildcard or a prefix can never be smuggled in: only whole, exact names
    are ever exempted."""
    raw = os.environ.get(NOT_THIS_LANE_ENV) or ""
    out = []
    for tok in raw.split(","):
        t = tok.strip()
        if 12 <= len(t) <= 120 and set(t) <= _SLUG_OK:
            out.append(t)
    return tuple(sorted(set(out)))


def _own_not_in_lifetime(own: Any, risk: Mapping[str, Any],
                          life: Decimal) -> Optional[Dict[str, Any]]:
    """What to add to the account's LIFETIME figure for this lane's whole
    settled history. None when the lane's history was not supplied.

    THE GAP THIS CLOSES. Only TODAY's own losses were added to the lifetime
    figure. A loss from an earlier UTC day that the account service never
    booked -- a fully matched window bought above 1.00 is invisible to it
    -- was then in neither service's cumulative total, and the cumulative
    ceiling was judged without it.

    The account service's lifetime figure is its last cash re-anchor plus
    every row it has retired since, and it publishes exactly that as
    `lifetime_basis`. For each market this lane ever settled, with `o` its
    own result:

      settled at or before the re-anchor's cash read   0. The cash that
                                                       anchor was taken
                                                       from contained it.
      retired there since, at a published amount b     min(0, o - b)
      anything else                                    min(0, o), all of it

    THE BASIS IS USED ONLY WHEN IT RECONCILES: present, marked
    `reconciled` (re-anchor plus rows equals its lifetime figure), and
    stating the SAME lifetime figure this record carries. Absent,
    unreconciled, for another figure, or malformed, NOTHING is treated as
    booked and every loss this lane has ever settled is added. An
    incomplete map is used for the markets it names and no others.

    So a market whose booking is published counts for at most
    min(booked, own); the only results left out are ones the anchor's cash
    provably held; and every failure of reconciliation errs toward a larger
    loss. A gain is never added.

    WHAT IS ASSUMED OF A BOOKING THIS LANE IS NOT SHOWN: that it is no
    better than the larger of zero and this lane's own result. Both ways
    the account service books a market satisfy it -- the $1-a-share bound
    is never above zero, and a restatement from venue cost is the result
    itself. Nothing published here can test that from this side.
    """
    hist = getattr(own, "history", None)
    if not isinstance(hist, Mapping):
        return None
    basis = risk.get("lifetime_basis")
    why = None
    booked: Mapping[str, Any] = {}
    cash_read = None
    if not isinstance(basis, Mapping):
        why = "BASIS_NOT_PUBLISHED"
    elif basis.get("reconciled") is not True:
        why = "BASIS_NOT_RECONCILED"
    elif _dec(basis.get("lifetime_realized_usd")) != life:
        why = "BASIS_FOR_ANOTHER_FIGURE"
    elif not isinstance(basis.get("results_since_rebase"), Mapping):
        why = "BASIS_UNREADABLE"
    else:
        raw = basis.get("cash_read_utc")
        if raw is not None:
            try:
                cash_read = dt.datetime.fromisoformat(
                    str(raw).replace("Z", "+00:00"))
                if cash_read.tzinfo is None:
                    raise ValueError("naive")
            except (TypeError, ValueError):
                why, cash_read = "BASIS_UNREADABLE", None
        if why is None:
            booked = basis["results_since_rebase"]
    add = D(0)
    n = {"inside_cash_anchor": 0, "gap_to_booked": 0, "in_full": 0}
    #: the same additions, by market, for the canonical account figure
    #: (`l5_account_canonical`). Their sum IS `add`; nothing reads this
    #: unless that switch is on.
    by_market: Dict[str, str] = {}
    for m in sorted(hist):
        #: net of fees where the row carries it: the account's booking has
        #: no fee in it, so the gap  o - b  then adds the fee
        o, at = hist[m]["pnl"], hist[m]["at"]
        if isinstance(hist[m].get("pnl_at_actual_fees"), Decimal):
            #: a standing fee adjustment (`X.history_recorded`)
            o = hist[m]["pnl_at_actual_fees"]
        if isinstance(hist[m].get("net_pnl"), Decimal):
            o = min(o, hist[m]["net_pnl"])
        if why is None and cash_read is not None and at <= cash_read:
            n["inside_cash_anchor"] += 1
            continue
        b = _dec(booked.get(m)) if (why is None and m in booked) else None
        if b is None:
            one = min(D(0), o)
            n["in_full"] += 1
        else:
            one = min(D(0), o - b)
            n["gap_to_booked"] += 1
        add += one
        if one < 0:
            by_market[str(m)] = str(one)
    #: IS THIS LANE'S OWN LEDGER WHOLE? The daily and cumulative figures
    #: above, and the executor's own daily-loss room, all start from the
    #: lane's durable ledger. A ledger that is unreadable refuses; one that
    #: is simply ABSENT -- a lost or replaced volume -- loads as empty and
    #: reads as "nothing ever lost". The account service's reconciled basis
    #: is an independent record of what settled on this account: a market
    #: of THIS lane's series that it lists and this lane's history does not
    #: contain means the history has a hole. Named here; refused by the
    #: caller. Only a reconciled basis can say so; without one this check
    #: is silent and every own loss is already being added in full.
    missing: List[str] = []
    if why is None:
        #: the executor refuses at import unless its strategy is in this
        #: table, so the lookup cannot miss
        prefix = str(X.ORIGIN.STRATEGY_SERIES[X.STRATEGY])
        missing = sorted(str(m) for m in booked
                         if str(m).startswith(prefix) and m not in hist)
    #: MARKETS OF THIS SERIES THAT SOMETHING ELSE TRADED. The account is
    #: shared: on 2026-11-17 and 11-18 six BTC5m windows were traded on it
    #: by something other than this lane (the account service's own alert
    #: reads "venue holds a market we never booked"; this lane logged
    #: nothing in those windows). They are in the account's ledger and its
    #: loss limits already count them, but they will never be in this
    #: lane's, and a hole and a stranger look the same from here. The
    #: OWNER names such markets, exactly, in a variable only the owner
    #: sets; a named market is reported and not refused. Anything not
    #: named still refuses, so a market lost from the ledger tomorrow is
    #: caught exactly as before.
    foreign = set(not_this_lane_markets())
    attested = [m for m in missing if m in foreign]
    missing = [m for m in missing if m not in foreign]
    #: BOOKED THERE FIRST, SETTLING HERE NEXT -- NOT A HOLE. The account
    #: service routinely books a window a few seconds before this lane's
    #: own settlement pass (at most every MIDWINDOW_SETTLE_S) moves it into
    #: `history`; a step in between read the market as lost and refused.
    #: Live 2026-12-04: five one-step OWN_LEDGER_MISSING_SETTLED_MARKETS
    #: refusals (03:15, 15:50, 16:15, 16:20, 18:10Z), each cleared by the
    #: lane's own settlement 5-10 s later; the 16:25:21 one cancelled a
    #: resting order. Such a market IS in this lane's durable ledger --
    #: with fills, awaiting settlement -- so it is reported, not refused. A
    #: lost or replaced ledger has no such entry and still refuses. Nothing
    #: is added to or removed from the loss figures: a market not yet in
    #: `history` was never added here, and the account's own figure already
    #: carries its booking. An unreadable pending set excuses nothing.
    pend = getattr(own, "pending", None)
    awaiting = [m for m in missing if pend is not None and m in pend]
    missing = [m for m in missing if m not in awaiting]
    return {"add": add, "by_market": by_market,
            "basis_used": why is None, "basis_refusal": why,
            "basis_complete": (None if why is not None
                               else basis.get("complete") is True),
            "markets": n, "own_series_markets_not_in_own_history": missing,
            "owner_attested_not_this_lane": attested,
            "awaiting_own_settlement": awaiting}


#: A ONE-TIME, CAMPAIGN-SCOPED ALLOWANCE PAST THE ACCOUNT'S CUMULATIVE LOSS
#: CEILING (owner authorization 2026-12-03). The ceiling itself, the
#: lifetime figure and every historical loss are untouched; sports reads
#: its own ceiling and is unaffected. The owner's document freezes the
#: combined lifetime figure at issuance (`anchor_lifetime_usd`) and names
#: the campaign; while it is valid, the cumulative check reads "no more than
#: `allowance_usd` lost below the frozen figure" instead of refusing. It
#: cannot replenish: the anchor never moves, a loss spent stays spent, and a
#: new campaign needs a new document from the owner.
CEILING_ALLOWANCE_ENV = "L5_BTC5M_CEILING_ALLOWANCE"
CEILING_ALLOWANCE_MAX_USD = D("0.60")
CEILING_ALLOWANCE_MAX_LIFE_S = 3 * 3600.0


def ceiling_allowance(life_all: Decimal, now: dt.datetime,
                      env: Optional[Mapping[str, str]] = None
                      ) -> Dict[str, Any]:
    """ok True with `room_usd` when the owner's allowance admits this
    moment; otherwise ok False with why. Never raises; anything unreadable
    refuses."""
    e = os.environ if env is None else env

    def no(why: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, why=why)

    raw = e.get(CEILING_ALLOWANCE_ENV)
    if raw is None or not str(raw).strip():
        return no("NOT_SET")
    try:
        doc = json.loads(raw)
        halt = json.loads(e.get(X.CAMPAIGN_LOSS_HALT_ENV) or "null")
    except (TypeError, ValueError):
        return no("UNREADABLE")
    if not isinstance(doc, Mapping) or not isinstance(halt, Mapping):
        return no("UNREADABLE")
    cid = doc.get("campaign_id")
    anchor, amt = _dec(doc.get("anchor_lifetime_usd")), \
        _dec(doc.get("allowance_usd"))
    try:
        issued = dt.datetime.fromisoformat(
            str(doc.get("issued_utc")).replace("Z", "+00:00"))
        exp = dt.datetime.fromisoformat(
            str(doc.get("expires_utc")).replace("Z", "+00:00"))
        if issued.tzinfo is None or exp.tzinfo is None:
            raise ValueError
    except (TypeError, ValueError):
        return no("UNREADABLE")
    if not isinstance(cid, str) or not cid or anchor is None or amt is None:
        return no("UNREADABLE")
    out = {"campaign_id": cid, "anchor_lifetime_usd": str(anchor),
           "allowance_usd": str(amt), "expires_utc": exp.isoformat()}
    if cid != halt.get("campaign_id"):
        return no("NOT_THIS_CAMPAIGN", **out)
    if not (D(0) < amt <= CEILING_ALLOWANCE_MAX_USD):
        return no("ALLOWANCE_OUT_OF_RANGE", **out)
    if anchor > 0:
        return no("ANCHOR_OUT_OF_RANGE", **out)
    if not (issued < exp) \
            or (exp - issued).total_seconds() > CEILING_ALLOWANCE_MAX_LIFE_S:
        return no("DATES_INCOHERENT", **out)
    if now < issued:
        return no("NOT_YET_VALID", **out)
    if now >= exp:
        return no("EXPIRED", **out)
    room = amt - (anchor - life_all)
    out["room_usd"] = str(room)
    if room <= 0:
        return no("ALLOWANCE_SPENT", **out)
    return dict(out, ok=True, why=None)


#: this lane's per-market losses the account ledger does not hold, as last
#: computed by `account_risk`, for the `account_lane` record other lanes
#: read. None until computed: a reader then refuses rather than assume none.
_PUBLISHED_LOSSES: Dict[str, Any] = {"losses": None, "at": None}


def account_lane_block(ex: Any, now: dt.datetime) -> Dict[str, Any]:
    """{} unless one of the two `l5_account_canonical` switches is on
    (the registry document is then exactly as before); else this lane's
    record for the other lanes on the account: its cap, its split, and its
    held dollars from its OWN durable ledger -- resting orders, orders
    whose outcome is unknown (NEW and UNCERTAIN), and unsettled filled
    cost. Unreadable is published as unreadable, never as zero."""
    if not (CANON.lifetime_on() or CANON.aggregate_on()):
        return {}
    try:
        own = ex._own_exposure_by_state()
        rest, unc, filled = own["resting"], own["uncertain"], own["filled"]
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        rest = unc = filled = None
    return {CANON.BLOCK_KEY: CANON.lane_block(
        lane=str(X.STRATEGY), now=now, resting_usd=rest, uncertain_usd=unc,
        inventory_usd=filled, unbooked_losses=_PUBLISHED_LOSSES["losses"])}


def account_aggregate(own: Mapping[str, Any], notional: Any,
                      now: dt.datetime) -> Dict[str, Any]:
    """The account-level aggregate verdict for one new order, handed to
    the executor as `ex.account_aggregate` (the executor reads nothing
    over the network itself). `own` is the executor's own resting /
    uncertain / filled dollars. Every other lane's record is read here,
    now; anything unreadable refuses."""
    return CANON.aggregate_gate(
        own=CANON.lane_block(
            lane=str(X.STRATEGY), now=now, resting_usd=own.get("resting"),
            uncertain_usd=own.get("uncertain"),
            inventory_usd=own.get("filled")),
        peers=CANON.fetch_peers(CANON.peer_urls()),
        need_usd=notional, now=now)


#: the last venue-authoritative sequence seen (never goes backwards)
_VA_SEQ: Dict[str, Any] = {}


#: the last reserve classification logged (process memory; a restart logs
#: the current state once, which is a transition from "unknown")
_RESERVE_CLS_LAST: Dict[str, Any] = {"sig": None}


def _reserve_cls_changed(verdict: Mapping[str, Any]) -> bool:
    """True only when the reserve classification differs from the last one
    seen: a row appearing or disappearing, or a row's class/why/reason, or
    the verdict, changing. Amounts are deliberately not part of it, so an
    identical re-check (or a fill that moves a worst case) logs nothing."""
    cls = verdict.get("classification") or []
    sig = (bool(verdict.get("ok")), verdict.get("reason"),
           tuple(sorted((str(c.get("market")), str(c.get("class")),
                         str(c.get("why")), str(c.get("reason")))
                        for c in cls if isinstance(c, Mapping))))
    if not cls:
        sig = None
    if sig == _RESERVE_CLS_LAST["sig"]:
        return False
    _RESERVE_CLS_LAST["sig"] = sig
    return True


#: default-off runtime enforcement of the conservative lifetime headroom
RUNTIME_CONSERVATIVE_LIFETIME_ENV = "L5_BTC5M_RUNTIME_CONSERVATIVE_LIFETIME"


def runtime_conservative_lifetime_on(
        env: Optional[Mapping[str, str]] = None) -> bool:
    """True only for exactly "ON"; unset or anything else is off."""
    e = os.environ if env is None else env
    return e.get(RUNTIME_CONSERVATIVE_LIFETIME_ENV) == "ON"


def account_risk(*, url: str, now: dt.datetime, own_unaccounted: Decimal,
                 fetch: Optional[Callable[[str], Any]] = None,
                 own_pending: Optional[Callable[[], Any]] = None
                 ) -> Dict[str, Any]:
    """The ACCOUNT-WIDE loss state, as the BTC15m service computes it, plus
    this strategy's settled results that service has not yet booked.

    Refuses (ok False) on: no URL, an unreadable or stale document, a
    document that says it is unreadable, either halt already tripped, the
    operator halt, or the combined figure reaching either limit. Only this
    strategy's LOSSES are added (`own_unaccounted` is <= 0 by construction),
    so the combination can only bind earlier, never later.
    """
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=reason)

    if not url:
        return no("ACCOUNT_RISK_URL_NOT_SET", env=RISK_URL_ENV)
    try:
        if fetch is not None:
            doc = fetch(url)
        else:
            with urllib.request.urlopen(url, timeout=3.0) as r:  # noqa: S310
                doc = json.loads(r.read().decode("utf-8"))
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return no("ACCOUNT_RISK_UNREADABLE:%s" % type(exc).__name__)
    risk = doc.get("account_risk") if isinstance(doc, Mapping) else None
    if not isinstance(risk, Mapping):
        return no("ACCOUNT_RISK_NOT_PUBLISHED")
    try:
        as_of = dt.datetime.fromisoformat(
            str(doc.get("as_of_utc")).replace("Z", "+00:00"))
        age = (now - as_of).total_seconds()
    except (TypeError, ValueError):
        return no("ACCOUNT_RISK_UNDATED")
    if age > RISK_MAX_AGE_S or age < -5:
        return no("ACCOUNT_RISK_STALE", age_s=round(age, 1))
    if not risk.get("readable"):
        return no("ACCOUNT_RISK_SAYS_UNREADABLE", why=risk.get("reason"))
    # THE OTHER SERVICE'S OPERATOR HALT IS ITS OWN KILL SWITCH, NOT AN
    # ACCOUNT LIMIT. `L5_LIVE_HALT` is a per-service variable: the BTC15m
    # service's says "BTC15m may not trade" and is deliberately ON while it
    # stays disarmed. Reading it here would stop BTC5m for as long as BTC15m
    # is off. What binds across services is the LOSS state below and the
    # watchdog's halt record (`shared_halt`); BTC5m's own `L5_LIVE_HALT` is
    # read by the session itself. The value is reported, never acted on.
    other_halt = bool(risk.get("operator_halt"))
    day, halt = (_dec(risk.get("utc_day_realized_usd")),
                 _dec(risk.get("daily_halt_usd")))
    life, cum = (_dec(risk.get("lifetime_realized_usd")),
                 _dec(risk.get("cumulative_loss_ceiling_usd")))
    if None in (day, halt, life, cum):
        return no("ACCOUNT_RISK_FIGURES_UNREADABLE")
    if str(risk.get("utc_day")) != now.strftime("%Y-%m-%d"):
        return no("ACCOUNT_RISK_FOR_ANOTHER_DAY", utc_day=risk.get("utc_day"))
    _recon = campaign_reconciliation(own_unaccounted, risk, now)
    if _recon is not None and not _recon.get("ok"):
        return no("CAMPAIGN_LEDGER_NOT_RECONCILED",
                  campaign_reconciliation=_recon)
    add, _added, _gaps = _own_not_in_account_ledger(own_unaccounted, risk)
    _lt = _own_not_in_lifetime(own_unaccounted, risk, life)
    #: with no history supplied the lifetime figure gets today's addition,
    #: as it always did
    life_add = add if _lt is None else _lt["add"]
    #: LOSSES THE VENUE'S EXECUTION HISTORY SHOWS AND THE ACCOUNT LEDGER
    #: LACKS. The account service builds its ledger from net-position
    #: snapshots and can miss trades entirely (2026-11-16: ten matched
    #: pairs, one booked wrongly and nine not at all). Its venue-basis
    #: report's downward figure is added to the lifetime figure here, so
    #: the cumulative ceiling binds on it. An upward difference is never
    #: applied by anyone without the owner.
    #:
    #: FAIL CLOSED (2026-12-08). This used to add 0 when the report was
    #: absent, not REPORT, or had no readable figure. After a publisher
    #: restart `summary` is null until its first pass completes (~25 min),
    #: and the gate then read -82.48 (room +2.52) instead of -90.54: open.
    #: Every case without a complete, fresh, readable figure now refuses,
    #: as the canonical module (`l5_account_canonical`) does.
    #: OPTION 1 (owner 2026-12-08): under L5_VENUE_AUTHORITATIVE=ENFORCE the
    #: venue-authoritative reader below REPLACES this legacy venue-basis gate
    #: as the account-loss gate (as the sports lane does), and refuses on
    #: every one of its reason codes. OFF and SHADOW keep this gate exactly.
    _va_mode = VAUTH.lane_mode()
    _vb = risk.get("venue_basis")
    vb_add, vb_state = D(0), "NOT_PUBLISHED"
    if _va_mode == VAUTH.ENFORCE:
        vb_state = "REPLACED_BY_VENUE_AUTHORITATIVE"
    elif not isinstance(_vb, Mapping):
        return no("VENUE_BASIS_NOT_PUBLISHED", venue_basis_state=vb_state)
    else:
        vb_state = str(_vb.get("state"))[:24]
        if vb_state != "REPORT":
            return no("VENUE_BASIS_STATE_%s" % vb_state,
                      venue_basis_state=vb_state)
        _sm = _vb.get("summary")
        _passes = _vb.get("passes_completed")
        if not isinstance(_sm, Mapping) or isinstance(_passes, bool) \
                or not isinstance(_passes, int) or _passes < 1:
            return no("VENUE_BASIS_NO_COMPLETED_PASS", venue_basis_state=vb_state,
                      venue_basis_passes_completed=_passes)
        if _sm.get("feed_complete") is not True:
            return no("VENUE_BASIS_PASS_INCOMPLETE", venue_basis_state=vb_state,
                      venue_basis_feed_complete=_sm.get("feed_complete"))
        try:
            _vb_at = dt.datetime.fromisoformat(
                str(_sm.get("as_of")).replace("Z", "+00:00"))
            _vb_age = (now - _vb_at).total_seconds()
        except (TypeError, ValueError):
            return no("VENUE_BASIS_UNDATED", venue_basis_state=vb_state)
        if _vb_age > VENUE_BASIS_MAX_AGE_S or _vb_age < -5:
            return no("VENUE_BASIS_STALE", venue_basis_state=vb_state,
                      venue_basis_age_s=round(_vb_age, 1))
        _adj = _dec(_sm.get("downward_adjustment_usd"))
        if _adj is None or _adj > 0:
            return no("VENUE_BASIS_FIGURE_UNREADABLE", venue_basis_state=vb_state)
        vb_add = _adj
    day_all, life_all = day + add, life + life_add + vb_add
    #: THE CANONICAL ACCOUNT FIGURE (owner direction 2026-12-07), OFF unless
    #: L5_CANONICAL_LIFETIME=1. With it on, the lifetime figure judged
    #: against the ceiling is the one every lane computes from the same
    #: inputs: the booked ledger, each lane's per-market losses the ledger
    #: does not hold, and the venue report's downward figure, with a market
    #: named twice counted once. It replaces `life_all` and nothing else;
    #: every check below runs as before, and anything it cannot read
    #: refuses.
    _lane_losses = (None if _lt is None else
                    {"basis": CANON.BASIS_SETTLED,
                     "by_market": dict(_lt["by_market"])})
    _PUBLISHED_LOSSES.update(losses=_lane_losses, at=now)
    #: THE VENUE-AUTHORITATIVE FIGURE (owner 2026-12-08), OFF unless
    #: L5_VENUE_AUTHORITATIVE is SHADOW (reported) or ENFORCE. ENFORCE
    #: replaces `life_all` -- and nothing else -- with the published
    #: figure: this lane's own unbooked losses and the venue-basis
    #: downward figure are already spent in venue cash and are not added
    #: again. The canonical lifetime is then not consulted.
    _va = None
    if _va_mode != VAUTH.OFF:
        _va = VAUTH.from_risk(risk, now=now,
                              last_sequence=_VA_SEQ.get("seq"),
                              lane=str(X.STRATEGY))
        if _va.get("sequence") is not None:
            _VA_SEQ["seq"] = _va["sequence"]
    if _va_mode == VAUTH.ENFORCE:
        if _va.get("lifetime_usd") is None:
            return no(str(_va.get("reason")), venue_authoritative=_va)
        life_all = D(_va["lifetime_usd"])
    _canon = None
    if _va_mode != VAUTH.ENFORCE and CANON.lifetime_on():
        if _lane_losses is None:
            return no("CANONICAL_LIFETIME:OWN_HISTORY_NOT_SUPPLIED")
        _pc = CANON.peer_components(
            CANON.fetch_peers(CANON.peer_urls(), fetch), now=now,
            own_lane=str(X.STRATEGY))
        if not _pc.get("ok"):
            return no("CANONICAL_LIFETIME:OTHER_LANE:%s" % _pc.get("reason"),
                      other_lane=_pc.get("lane"))
        _canon = CANON.canonical_lifetime(
            risk, lanes=dict(_pc["lanes"], **{str(X.STRATEGY): _lane_losses}),
            expected_anchor_utc=os.environ.get(CANON.ANCHOR_PIN_ENV))
        if not _canon.get("ok"):
            return no("CANONICAL_LIFETIME:%s" % _canon.get("reason"),
                      canonical_lifetime=_canon)
        life_all = D(_canon["lifetime_usd"])
    room = min(halt + day_all, cum + life_all)
    out = {"utc_day_realized_usd": str(day_all), "daily_halt_usd": str(halt),
           "lifetime_realized_usd": str(life_all),
           "cumulative_loss_ceiling_usd": str(cum),
           "btc5m_losses_not_yet_in_account_ledger_usd": str(add),
           "btc5m_lifetime_losses_added_usd": str(life_add),
           "venue_basis_state": vb_state,
           "venue_basis_losses_added_usd": str(vb_add),
           "btc5m_lifetime_basis": (None if _lt is None else
                                    {k: v for k, v in _lt.items()
                                     if k not in ("add", "by_market")}),
           "btc5m_markets_added_in_full": _added,
           "btc5m_shortfall_added_by_market": _gaps,
           # what may still be LOST before either account-wide limit binds
           "loss_room_usd": str(room),
           "btc15m_operator_halt": other_halt,
           "age_s": round(age, 1)}
    if _va is not None:
        out["venue_authoritative"] = dict(_va, mode=_va_mode)
    if _canon is not None:
        out["canonical_lifetime"] = {
            k: v for k, v in _canon.items()
            if k not in ("labels", "duplicates_removed_by_market")}
    if _lt is not None and _lt.get("own_series_markets_not_in_own_history"):
        return no("OWN_LEDGER_MISSING_SETTLED_MARKETS", **out)
    if day_all <= -halt:
        return no("ACCOUNT_DAILY_LOSS_HALT", **out)
    if -life_all >= cum:
        #: THE ONE CAMPAIGN-SCOPED EXCEPTION (owner authorization
        #: 2026-12-03). See `ceiling_allowance`. It replaces ONLY this
        #: check, only for the named campaign, and only down to a frozen
        #: figure: every other check above and below still runs.
        _al = ceiling_allowance(life_all, now)
        out["ceiling_allowance"] = _al
        if not _al.get("ok"):
            return no("ACCOUNT_CUMULATIVE_LOSS_CEILING", **out)
        room = min(halt + day_all, D(_al["room_usd"]))
        out["loss_room_usd"] = str(room)
    # THE VENUE-EQUITY CONTROLS, IN ADDITION TO THE TWO ABOVE (owner
    # direction 2026-11-20). The 15-minute service enforces a portfolio
    # drawdown limit measured on the venue's own balance; this lane never
    # read it, so one strategy could go on losing after the account-wide
    # limit had stopped the other. Both blocks are REQUIRED in the record:
    # a publisher that does not carry them is refused, never assumed clean.
    # `OFF` is the publisher saying the owner has configured no such limit
    # -- the same meaning it has there. Anything else must be `ON` with no
    # refusal and positive room. These can only ADD a refusal: the daily and
    # cumulative checks above have already run and are unchanged.
    for key, tag in EQUITY_BLOCKS:
        blk = risk.get(key)
        if not isinstance(blk, Mapping):
            return no("%s_NOT_PUBLISHED" % tag, **out)
        state, why = blk.get("state"), blk.get("refusal")
        out["%s_state" % key] = state
        if why:
            return no("%s:%s" % (tag, str(why)[:80]), **out)
        if state == "OFF":
            continue
        if state != "ON":
            return no("%s_STATE_%s" % (tag, str(state)[:24]), **out)
        left = _dec(blk.get("room_usd"))
        if left is None:
            return no("%s_ROOM_UNREADABLE" % tag, **out)
        if left <= 0:
            return no("%s_NO_ROOM" % tag, **out)
        out["%s_room_usd" % key] = str(left)
        room = min(room, left)
    #: RUNTIME CONSERVATIVE LIFETIME (default OFF; exactly
    #: L5_BTC5M_RUNTIME_CONSERVATIVE_LIFETIME=ON). The conservative lifetime
    #: headroom (settled losses plus unresolved worst-case reserves) that
    #: `prearm_headroom_gate` checks at arming is otherwise never enforced
    #: in-window, where ENFORCE judges the venue-authoritative figure. On,
    #: every pre-trade check reads the SAME snapshot from this document with
    #: the SAME shared reader and the room may never exceed it. It can only
    #: LOWER the room or refuse; an unreadable, stale, invalid or exhausted
    #: snapshot refuses NEW EXPOSURE (cancels never come through here). The
    #: current window's fills and resting orders are bounded by the room
    #: (session check and `_scaled_loss_fault`), so they fit inside it.
    if runtime_conservative_lifetime_on():
        _cv = SNAP.evaluate(doc, now=now, max_age_s=RISK_MAX_AGE_S)
        out["conservative_lifetime_check"] = {k: _cv.get(k) for k in (
            "ok", "reason", "sequence", "age_s", "reconciliation_status",
            "lifetime_headroom_usd", "conservative_lifetime_usd",
            "unresolved_reserve_usd") if k in _cv}
        if not _cv.get("ok"):
            return no("CONSERVATIVE_LIFETIME:%s" % _cv.get("reason"), **out)
        _ch = _dec(_cv.get("lifetime_headroom_usd"))
        if _ch is None:
            return no("CONSERVATIVE_LIFETIME:FIGURE_UNREADABLE", **out)
        #: NO EXTRA DEDUCTION (R10b). This lane's own settled losses the
        #: account ledger lacks (`life_add`) cannot be told apart, from the
        #: fields the snapshot publishes, from those its unresolved reserve
        #: already holds at their worst case (the snapshot exposes no
        #: per-market reserve rows), so deducting them here could count the
        #: same loss twice. They stay deducted from the venue figure above
        #: (the room is the min of both), they are reported, and the
        #: invariant campaign loss cap <= conservative headroom is enforced
        #: before arming (scripts/l5_btc5m_admission_preflight.py).
        if life_add < 0:
            out["conservative_lifetime_own_losses_not_in_ledger_usd"] = \
                str(life_add)
        out["conservative_lifetime_headroom_usd"] = str(_ch)
        if _ch <= 0:
            return no("CONSERVATIVE_LIFETIME:NO_HEADROOM", **out)
        room = min(room, _ch)
    out["loss_room_usd"] = str(room)
    if _recon is not None:
        out["campaign_reconciliation"] = _recon
    #: THE RESERVE ALLOWLIST, RE-CHECKED ON EVERY PRE-TRADE CHECK (default
    #: OFF: with `L5_ARM_RESERVE_ALLOWLIST` unset nothing below runs and this
    #: function is exactly as before). On, the published snapshot must pass
    #: the shared reader and be RECONCILED, or RESERVED with every reserve
    #: item the owner's pinned one. A failure refuses NEW EXPOSURE only; the
    #: room above is unchanged and cancels never come through here.
    if RALLOW.on():
        _sv = SNAP.evaluate(doc, now=now, max_age_s=RISK_MAX_AGE_S)
        if not _sv.get("ok"):
            return no(str(_sv.get("reason")), **out)
        if _sv.get("reconciliation_status") != SNAP.RECONCILED:
            #: this campaign's own pending settlement, read from the
            #: lane's durable ledger only when needed; None stays strict
            _op = None
            if own_pending is not None:
                try:
                    _op = own_pending()
                except Exception:                              # noqa: BLE001
                    _op = None
            _ra = reserve_allowlist_verdict(doc, now=now, own_pending=_op)
            out["reserve_allowlist"] = _ra
            if _reserve_cls_changed(_ra):
                emit("L5_BTC5M_RESERVE_CLASSIFICATION",
                     {"ok": bool(_ra.get("ok")), "reason": _ra.get("reason"),
                      "classification": _ra.get("classification"),
                      "own_pending_lane": _op})
            if not _ra.get("ok"):
                return no("ACCOUNT_SNAPSHOT:%s" % _ra.get("reason"), **out)
        else:
            #: a RECONCILED snapshot closes open lag episodes (never refunds)
            RALLOW.positions_lag_clean(
                now=now, campaign_id=(os.environ.get(RALLOW.CAMPAIGN_ENV)
                                      or "").strip())
        if _sv.get("reconciliation_status") == SNAP.RECONCILED and \
                _reserve_cls_changed({}):
            emit("L5_BTC5M_RESERVE_CLASSIFICATION",
                 {"ok": True, "reason": None, "classification": [],
                  "cleared": True})
    return dict(out, ok=True, reason=None)


def _winwin_reentry_report(mine, market):
    """{} unless the position cycle runs with the re-entry setting on; else
    {"winwin_reentry": ...} from this market's durable order rows."""
    setting = os.getenv(X.CYCLE_REENTRY_ENV)
    if os.getenv(X.POSITION_CYCLE_ENV) != "ON" or setting in (None, ""):
        return {}
    try:
        counts = X.cycle_reentry_counts(mine, market)
        window = X.cycle_window_counts(mine, market)
        rows = [(c, r) for c, r in sorted(mine.items())
                if r.get("market") == market and r.get(X.CYCLE_REENTRY_KEY)]
        return {"winwin_reentry": {
            "policy": X.CYCLE_REENTRY_POLICY, "setting": setting,
            "sent": counts["sent"],
            "filled": sum(1 for _, r in rows if D(str(r.get("filled_qty") or "0")) > 0),
            "stake_usd": str(counts["stake_usd"]),
            "new_risk_sent": window[X.CYCLE_RISK], "sends": window["sent"],
            "rows": [{"client_order_id": c, "side": r.get("side"), "qty": r.get("qty"),
                      "price": r.get("price"), "filled_qty": r.get("filled_qty"),
                      "stake": r.get(X.CYCLE_REENTRY_STAKE_KEY),
                      "floor_before": r.get(X.CYCLE_REENTRY_FLOOR_KEY)} for c, r in rows],
            "bounds": {"per_window": X.cycle_reentry_limit()[0],
                       "new_risk_sends": X.CYCLE_REENTRY_NEW_RISK_SENDS,
                       "sends": 4 + X.CYCLE_REDUCING_SEND_BUDGET,
                       "window_usd": str(X.CYCLE_REENTRY_WINDOW_USD)}}}
    except Exception as exc:                                   # noqa: BLE001
        return {"winwin_reentry": {"policy": X.CYCLE_REENTRY_POLICY, "setting": setting,
                                   "error": type(exc).__name__}}


def submission_budget() -> Dict[str, Any]:
    """What the owner's per-class submission budgets allow and what is
    already spent. READ-ONLY: it composes `AUTH.max_of_class` with
    `AUTH.class_spent`, both of which only read, and claims nothing.

    WHY IT EXISTS. Accumulation requotes on every tick of drift, so
    `_order_class` charges most of its orders to REPLACE rather than OPEN.
    If `L5_LIVE_AUTH_MAX_REPLACE` is sized for the one-entry pair strategy,
    a live window stalls after its first requote and the step records say
    `AUTHORIZATION:...` -- which reads like a strategy failure and is not
    one. Reporting the budget at the start of the session and again in its
    report makes that distinguishable from the outside, before a window is
    spent finding out.

    `max` None means the owner configured no budget for that class, which
    does not bind. A directory we cannot read reports `spent` None rather
    than 0: an absence we cannot see is not an absence.
    """
    out: Dict[str, Any] = {}
    try:
        exp = AUTH.experiment_id()
        path = AUTH.ledger_path()
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"readable": False, "why": type(exc).__name__}
    for k in AUTH.SUBMISSION_CLASSES:
        try:
            cap = AUTH.max_of_class(k)
        except BaseException:                                  # noqa: BLE001
            cap = None
        try:
            spent: Optional[int] = len(AUTH.class_spent(path, exp, k))
        except BaseException:                                  # noqa: BLE001
            spent = None
        out[k] = {
            "max": cap, "spent": spent,
            "remaining": (None if cap is None or spent is None
                          else max(0, cap - spent)),
            "binds": cap is not None,
        }
    out["readable"] = True
    out["experiment"] = exp
    out["note"] = ("accumulation charges most orders to REPLACE, not OPEN; "
                   "a REPLACE budget sized for the one-entry pair strategy "
                   "stalls a window after its first requote")
    return out


def shared_halt(url: str) -> Dict[str, Any]:
    """The halt record the independent watchdog asserts. Unreadable or
    unconfigured refuses: a live session needs the watchdog's hand on it."""
    if not url:
        return {"ok": False, "reason": "HALT_URL_NOT_SET", "env": HALT_URL_ENV}
    try:
        from src import l5_halt_gate as HG
        st = HG.HaltGate(HG.HttpHaltStore(url)).state()
        #: STOP-AFTER-WINDOW REQUEST carried by the watchdog's record
        #: (L5_BTC5M_BOUNDARY_STOP=ON only; unset, this line is one
        #: boolean test). `observe` never raises and never changes `st`:
        #: what this function returns about the HALT is exactly what it
        #: returned before. Only a present, fresh, not-halted record can
        #: carry a request. See src/l5_btc5m_stop_request.py.
        if BSTOP.enabled():
            SREQ.observe(st)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"ok": False, "reason": "HALT_UNREADABLE:%s" % type(exc).__name__}
    # `HaltGate.state()`: `permitted` True only for a present, fresh,
    # parseable, NOT-halted record; every other case names its `why`
    if not isinstance(st, Mapping) or st.get("permitted") is not True:
        return {"ok": False, "reason": "HALT:%s" % (
            (st or {}).get("why") if isinstance(st, Mapping) else "UNREADABLE")}
    return {"ok": True, "reason": None}


# ------------------------------------------------------- the fills feed

def _executed_price(r: Mapping[str, Any]) -> Any:
    """filled_cost / filled_qty when the fill was priced by the VENUE.

    A filled row the venue gave no average price for (or any row not yet
    venue-priced) publishes None: its booked cost is only our limit, and a
    reader that took it as a confirmed execution price would book an
    unverified cost. None makes the account ledger refuse it, which keeps
    that position at the $1 bound. An unfilled row publishes its limit."""
    try:
        q, c = D(str(r.get("filled_qty"))), D(str(r.get("filled_cost")))
    except Exception:                                          # noqa: BLE001
        return None
    if q <= 0:
        return r.get("price")
    if r.get("fill_price_source") != X.FILL_PX_VENUE:
        return None
    return str(c / q)


def fills_document(ex: "X.Btc5mExecutor") -> Dict[str, Any]:
    """This ledger's own orders and fills, for the account-wide ledger to
    check against the venue. READ-ONLY; publishes no credential."""
    try:
        rows = ex.orders()
    except BaseException:                                      # noqa: BLE001
        return {"readable": False, "orders": []}
    if not ex._ledger_ok:                                      # noqa: SLF001
        return {"readable": False, "orders": []}
    return {"readable": True, "strategy": X.STRATEGY,
            "as_of_utc": dt.datetime.now(UTC).isoformat(),
            "orders": [{"client_order_id": c, "venue_order_id":
                        r.get("venue_order_id"), "market": r.get("market"),
                        "side": r.get("side"),
                        #: the EXECUTED own-terms price the account ledger
                        #: checks against the venue; the limit beside it
                        "price": _executed_price(r),
                        "limit_price": r.get("price"),
                        "filled_qty": r.get("filled_qty"),
                        "filled_cost": r.get("filled_cost"),
                        "state": r.get("state")}
                       for c, r in sorted(rows.items())]}


def serve_fills(ex: "X.Btc5mExecutor", port: int, runtime_arm: Any = None):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self) -> None:                              # noqa: N802
            #: THE OWNERSHIP REGISTRY, at the path the watchdog reads.
            #:
            #: The watchdog cancels nothing it cannot claim: an order
            #: absent from `oracle.claimed()` is `not_ours:
            #: NOT_IN_OWNERSHIP_REGISTRY`, the halt is asserted and the
            #: order is LEFT RESTING. This lane served only
            #: `/btc5m_fills`, so its venue ids could never be claimed
            #: and the watchdog could halt for it but never cancel.
            #:
            #: `l5_order_registry_server.registry` is reused verbatim
            #: rather than shaped here, so this document is the same one
            #: the other executor publishes -- same terminal filtering
            #: (`live_orders()` is NEW/LIVE/UNCERTAIN only, because
            #: publishing a terminal id would let the watchdog act on an
            #: order that no longer exists), same `readable: false` when
            #: the ledger cannot be read, same `as_of_utc` so a wedged
            #: publisher reads as STALE rather than as a fresh empty
            #: claim, and the same `submission_disabled` lock.
            #:
            #: `risk` is deliberately NOT passed: the account-wide risk
            #: block stays the responsibility of the service that
            #: enforces those limits, and this lane is its consumer.
            #: Publishing our own would give the account two answers.
            #:
            #: It does NOT claim `manages_own_resting`, so this lane is
            #: never exempted from the watchdog's overdue/age latch. The
            #: aim is coverage, and that flag would remove it.
            if self.path.split("?", 1)[0].lstrip("/") == REG.REGISTRY_KEY:
                #: `account_lane` is added ONLY when an
                #: `l5_account_canonical` switch is on; off, the document
                #: is `REG.registry(ex)` and nothing else.
                body, code = json.dumps(
                    latched_registry_document(ex, dict(
                        REG.registry(ex), **account_lane_block(
                            ex, dt.datetime.now(dt.timezone.utc)))),
                    default=str).encode(), 200
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            _p = self.path.split("?", 1)[0].lstrip("/")
            #: LIVENESS, and nothing more. "this process is answering" is
            #: the only claim, so it cannot be mistaken for "this lane is
            #: trading" or "this lane is well".
            if _p in ("health", "healthz"):
                body, code = b'{"ok":true,"serving":true}', 200
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            #: THE LANE'S OWN STATE, read from the durable record rather
            #: than asserted. A DISARMED lane must SAY so here: reporting
            #: a fabricated healthy or armed state is the failure this
            #: endpoint exists to prevent, and `can_submit` is derived
            #: from the absence of a transport rather than from a flag.
            if _p in ("status", "l5/status.json"):
                try:
                    _st = PMODE.read_state()
                except BaseException as _e:                    # noqa: BLE001
                    if isinstance(_e, (KeyboardInterrupt, SystemExit)):
                        raise
                    _st = {"ok": False,
                           "reason": "STATE_READ_FAILED:%s"
                                     % type(_e).__name__}
                doc = {
                    "strategy": X.STRATEGY,
                    "state": _st.get("state"),
                    "state_readable": bool(_st.get("ok")),
                    "state_reason": _st.get("reason"),
                    #: TWO SEPARATE FACTS, because conflating them is
                    #: how a status endpoint overstates safety.
                    #:
                    #: `arm()` is what puts a POST-capable object in this
                    #: process, so its ABSENCE is conclusive: nothing can
                    #: be sent, whatever any gate says. Its PRESENCE is
                    #: NOT conclusive the other way -- a transport is a
                    #: capability, not a permission, and the campaign
                    #: approval, the per-order authorization claim, the
                    #: market lock, the shared halt and the account-wide
                    #: risk gate each still refuse independently and are
                    #: NOT evaluated here.
                    #:
                    #: So the endpoint reports the structural fact under
                    #: its own name and makes only the claim it can
                    #: establish. A single `can_submit` field invited
                    #: exactly the wrong inference and is gone.
                    "transport_present": bool(
                        getattr(ex, "transport", None) is not None),
                    "submission_structurally_impossible": bool(
                        getattr(ex, "transport", None) is None),
                    "armed_per_durable_state": _st.get("state") == PMODE.ARMED,
                    "authorization_evaluated_here": False,
                    "labels": ("the lane's durable state as recorded. "
                               "submission_structurally_impossible true "
                               "means nothing can be sent at all. FALSE "
                               "does NOT mean submission is authorised: a "
                               "transport is a capability, and the "
                               "campaign approval, per-order claim, "
                               "market lock, shared halt and account-wide "
                               "risk gate are each separate and are not "
                               "evaluated by this endpoint."),
                }
                #: the stop-after-window state and the ACKNOWLEDGED
                #: request's digest (switch ON only; unset, no key)
                if BSTOP.enabled():
                    doc["boundary_stop"] = SREQ.status()
                body, code = json.dumps(doc, default=str).encode(), 200
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if _p != "btc5m_fills":
                body, code = b'{"error":"no such key"}', 404
            else:
                body, code = json.dumps(fills_document(ex),
                                        default=str).encode(), 200
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a) -> None:
            return
    if runtime_arm is not None:
        #: RUNTIME ARM (L5_BTC5M_RUNTIME_ARM=ON only; see
        #: src/l5_btc5m_runtime_arm.py). Off, no POST handler exists and
        #: the server is exactly as before.
        _GET = H

        class H(_GET):                                     # type: ignore
            def do_POST(self) -> None:                         # noqa: N802
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = -1
                if n < 0 or n > RTARM.MAX_BODY:
                    code, doc = 413, {"accepted": False,
                                      "reason": "BODY_TOO_LARGE"}
                    runtime_arm.emit("L5_BTC5M_RUNTIME_ARM_REFUSED", {
                        "stage": "AUTH", "reason": "BODY_TOO_LARGE"})
                else:
                    code, doc = RTARM.http_post(
                        runtime_arm, self.path, self.rfile.read(n),
                        peer=self.client_address[0])
                body = json.dumps(doc, default=str).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
    httpd = ThreadingHTTPServer(("0.0.0.0", int(port)), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def runtime_arm_standby_reset(now: dt.datetime) -> Dict[str, Any]:
    """Entering runtime-arm standby (switch ON, staged env-disarmed). A
    stored ARMED can only be left over from a previous process (a runtime
    arm does not survive a restart: its overlay is in-process), so it is
    written back to MONITOR. Latched states are never touched; an
    unreadable state is left for persistent_gate to refuse on."""
    st = PMODE.read_state()
    if not (st.get("ok") and st.get("state") == PMODE.ARMED):
        return {"reset": False, "state": st.get("state") or st.get("reason")}
    w = PMODE.write_state(PMODE.MONITOR, why="RUNTIME_ARM_RESTART", now=now)
    emit("L5_BTC5M_DISARMED_STATE", {
        "from": PMODE.ARMED, "to": PMODE.MONITOR,
        "why": "RUNTIME_ARM_RESTART", "written": bool(w.get("ok")),
        "note": "a runtime arm never survives a restart"})
    return {"reset": True, "written": bool(w.get("ok"))}


def runtime_arm_tick(rt: Any, now: dt.datetime) -> None:
    """Main loop, every iteration (runtime arm ON only). The ONLY place a
    runtime disarm writes durable state, so the state file keeps one
    writer; and any stored state other than ARMED reverts the overlay
    (expiry, halt, stop, disarm). Never re-arms."""
    if not (rt.overlay_active or rt.disarm_requested):
        return
    st = PMODE.read_state()
    if rt.disarm_requested and st.get("ok") \
            and st.get("state") == PMODE.ARMED:
        w = PMODE.write_state(PMODE.MONITOR, why="RUNTIME_DISARM", now=now)
        emit("L5_BTC5M_DISARMED_STATE", {
            "from": PMODE.ARMED, "to": PMODE.MONITOR,
            "why": "RUNTIME_DISARM", "written": bool(w.get("ok")),
            "note": "re-arming needs a new token and every gate"})
        st = PMODE.read_state()
    if rt.overlay_active and not (st.get("ok")
                                  and st.get("state") == PMODE.ARMED):
        RTARM.disarm_overlay(os.environ)
        rt.overlay_active = False
        emit("L5_BTC5M_RUNTIME_OVERLAY_REVERTED", {
            "state": st.get("state") or st.get("reason"),
            "utc": now.isoformat()})


def runtime_arm_service(rt: Any, *, ex: Any, plan: Mapping[str, Any],
                        wait_s: float = 15.0) -> Optional[Dict[str, Any]]:
    """Run a queued, authenticated runtime arm through every boot gate,
    then wait. Called only from the main loop while the gate refuses."""
    req = rt.take()
    res = None
    if req is not None:
        from src import l5_btc5m_readiness as READY
        first = plan["markets"][0] if plan.get("markets") else None
        now_f = lambda: dt.datetime.now(UTC)                   # noqa: E731

        def _hd() -> Mapping[str, Any]:
            _pnow = now_f()
            return prearm_headroom_gate(
                url=(os.getenv(RISK_URL_ENV) or "").strip(), now=_pnow,
                **({"own_pending": (
                    lambda: own_pending_reserve_context(ex, _pnow))}
                   if RALLOW.own_settled_lag_on() else {}))
        try:
            if first is None:
                raise ValueError("NO_PLANNED_WINDOW")
            res = RTARM.run_ceremony(
                claims=req["claims"], now=now_f, env=os.environ, emit=emit,
                read_state=PMODE.read_state,
                write_monitor=lambda why: PMODE.write_state(
                    PMODE.MONITOR, why=why, now=now_f()),
                stop_requested=BSTOP.requested,
                watchdog_gate=lambda w: prearm_watchdog_gate(
                    lambda: shared_halt(
                        (os.getenv(HALT_URL_ENV) or "").strip()), wait_s=w),
                headroom_on=prearm_headroom_gate_on,
                headroom_gate=_hd,
                enter_armed=lambda: PMODE.enter_armed(
                    raw_campaign=os.getenv(AUTH.CAMPAIGN_APPROVAL_ENV),
                    first_window_utc=window_start(first),
                    not_after_utc=(os.getenv(X.NOT_AFTER_ENV) or "").strip(),
                    now=now_f()),
                readiness=lambda: READY.evaluate(
                    market=first, now=now_f(), executor=ex,
                    require_armed_state=True),
                watchdog_wait_s=prearm_wait_s(),
                disarmed=lambda: rt.disarmed_since(req.get("gen")),
                halted=lambda: (lambda h: None if h.get("ok") is True
                                else str(h.get("reason") or "HALT"))(
                    shared_halt((os.getenv(HALT_URL_ENV) or "").strip())),
                lock=rt.lock)
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            RTARM.disarm_overlay(os.environ)
            res = {"armed": False, "stage": "ERROR",
                   "reason": "ERROR:%s" % type(exc).__name__}
            emit("L5_BTC5M_RUNTIME_ARM_REFUSED", res)
        with rt.lock:
            if res.get("armed") and rt.disarmed_since(req.get("gen")):
                #: a disarm landed after the commit check: it already
                #: reverted the env; the tick writes MONITOR
                RTARM.disarm_overlay(os.environ)
            rt.overlay_active = bool(res.get("armed"))
        rt.finish(req, res)
        if res.get("armed"):
            return res
    rt.wait(wait_s)
    return res


# ----------------------------------------------- the one arming boundary

class ArmingView:
    """The 5-minute ledger as `authorize_arming` reads a store: whether any
    order's state is uncertain, what is live, what holds cost, what is
    settled. READ-ONLY; it computes nothing the ledger does not state."""

    def __init__(self, ex: "X.Btc5mExecutor") -> None:
        self.ex = ex

    def orders_uncertain(self) -> Optional[str]:
        if not self.ex._ledger_ok:                             # noqa: SLF001
            return "BTC5M_LEDGER_UNREADABLE"
        return self.ex.halted_reason

    def live_orders(self) -> Dict[str, Dict[str, Any]]:
        out = {}
        for c, r in self.ex.live_orders().items():
            out[c] = dict(r, remaining=str(D(r["qty"]) - D(r["filled_qty"])))
        return out

    def committed(self) -> Dict[str, Decimal]:
        out: Dict[str, Decimal] = {}
        for r in self.ex.orders().values():
            if D(r["filled_cost"]) > 0:
                out[r["market"]] = out.get(r["market"], D(0)) + D(
                    r["filled_cost"])
        return out

    @property
    def state(self) -> Dict[str, Any]:
        return {"retired_markets": dict(self.ex._ledger["settled"])}  # noqa


class RunningLimits:
    """The session's capital scope in the shape the boundary reads: the
    same three attributes the BTC15m service's limits object carries, and
    `as_dict()` for the record. Values are the owner-approved figures, so
    the boundary's own CAMPAIGN_LIMITS_WIDER_THAN_APPROVED check compares
    like with like."""

    def __init__(self, *, max_usd_per_market: Decimal,
                 max_total_exposure_usd: Decimal,
                 daily_realized_loss_halt_usd: Decimal) -> None:
        self.max_usd_per_market = max_usd_per_market
        self.max_total_exposure_usd = max_total_exposure_usd
        self.daily_realized_loss_halt_usd = daily_realized_loss_halt_usd

    def as_dict(self) -> Dict[str, str]:
        return {"max_usd_per_market": str(self.max_usd_per_market),
                "max_total_exposure_usd": str(self.max_total_exposure_usd),
                "daily_realized_loss_halt_usd":
                    str(self.daily_realized_loss_halt_usd)}


def venue_window_bounds(market: str, *,
                        fetch: Optional[Callable[[str], Any]] = None
                        ) -> Optional[Dict[str, Any]]:
    """This market's window AS THE VENUE STATES IT (`assetPriceTerms`),
    offered only when it confirms the slug's own start and is five minutes
    long. None otherwise; the boundary then refuses WINDOW_BOUNDS_UNKNOWN."""
    def get(url: str) -> Any:
        req = urllib.request.Request(url, headers={"Accept":
                                                   "application/json"})
        with urllib.request.urlopen(req, timeout=3.0) as r:     # noqa: S310
            return json.loads(r.read().decode("utf-8"))
    try:
        doc = (fetch or get)("%s/v1/market/slug/%s" % (GATEWAY, market))
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None
    m = doc.get("market") if isinstance(doc, Mapping) and isinstance(
        doc.get("market"), Mapping) else doc
    if not isinstance(m, Mapping) or str(m.get("slug")) != str(market):
        return None
    terms = m.get("assetPriceTerms") or {}
    try:
        st = dt.datetime.fromisoformat(
            str(terms.get("windowStart")).replace("Z", "+00:00"))
        en = dt.datetime.fromisoformat(
            str(terms.get("windowEnd")).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    ws = window_start(market)
    if ws is None or st != ws or (en - st).total_seconds() != WINDOW_S:
        return None
    return {"start": st.isoformat(), "end": en.isoformat(),
            "source": AUTH.WINDOW_SOURCE_VENUE}


def wanted_5m_slugs(now: float, lead_s: float) -> List[str]:
    """The 5-minute window trading now, plus the next once it is within
    `lead_s`. The same shape as the 15-minute `wanted_slugs` the
    authenticated book feed defaults to, for the 5-minute series.

    WHY THIS EXISTS. `PmusTransport.preflight`'s `book_readable` gate asks
    whether this market's book can be read. The venue's REST book route
    404s for the first minutes of a window -- measured on BTC5m at
    2026-11-12 15:15z, 15:45z and 16:15z, failing every attempt from t=3s
    to t=88s and costing the window. The transport already handles that:
    `_ws_book_substitute` accepts the AUTHENTICATED SOCKET's book in place
    of a 404, provided the snapshot is fresh, two-sided and the market
    reads OPEN. BTC15m supplies that socket and so recovers; BTC5m supplied
    NOTHING, so `ws_book` was None, the substitute returned None
    immediately, and every 404 failed the preflight outright.
    """
    ws = int(now // WINDOW_S) * int(WINDOW_S)
    out = [slug_for_start(ws)]
    nxt = ws + int(WINDOW_S)
    if now >= nxt - lead_s:
        out.append(slug_for_start(nxt))
    return out


#: socket health is emitted at most this often per market, and at once
#: whenever the readiness verdict changes
AUTH_HEALTH_EVERY_S = 30.0
#: a book older than this is not "ready" (the transport's own fallback age)
AUTH_READY_MAX_AGE_S = 10.0
_AUTH_HEALTH_LAST: Dict[str, Any] = {}


def maybe_emit_auth_health(book: Any, slug: str, now: float,
                           force: bool = False) -> Optional[Dict[str, Any]]:
    """RATE-LIMITED, SANITIZED socket health for the window being traded.
    Observational: never raises, never gates anything by itself."""
    if book is None or not hasattr(book, "health"):
        return None
    try:
        h = book.health(slug, AUTH_READY_MAX_AGE_S)
    except Exception as exc:                                   # noqa: BLE001
        h = {"error": type(exc).__name__}
    verdict = (h.get("readiness") or {}).get("reason", h.get("error"))
    last = _AUTH_HEALTH_LAST.get(slug)
    if (not force and last is not None and last[1] == verdict
            and now - last[0] < AUTH_HEALTH_EVERY_S):
        return None
    _AUTH_HEALTH_LAST.clear() if slug not in _AUTH_HEALTH_LAST else None
    _AUTH_HEALTH_LAST[slug] = (now, verdict)
    emit("L5_BTC5M_AUTH_BOOK_HEALTH", dict(h, market=slug))
    return h



def loop_health_tick(auth_book, now: Optional[float] = None) -> None:
    """ONCE PER LOOP ITERATION, BEFORE ANY BRANCH (paused, disarmed,
    blocked, not-armed, waiting, trading). Rate-limited
    L5_BTC5M_AUTH_BOOK_HEALTH plus one readiness sample into the
    in-process ledger, which emits L5_BTC5M_READINESS_LEDGER at each
    window close. Read-only; never raises (except KeyboardInterrupt /
    SystemExit). Observed 2026-12-06: the BLOCKED branch emitted no
    health, so an activation had no readiness evidence."""
    LC.health_tick(auth_book, time.time() if now is None else float(now),
                   ledger=LC.LEDGER, emit=emit,
                   emit_health=maybe_emit_auth_health,
                   slug_for=slug_for_start, max_age_s=AUTH_READY_MAX_AGE_S)


def _disarmed_auth_health(auth_book) -> None:
    """Kept for callers: the per-iteration tick (see loop_health_tick)."""
    loop_health_tick(auth_book)


def lifecycle_checks(ex: Any, now: dt.datetime, cid: str,
                     env: Optional[Mapping[str, str]] = None,
                     risk_fn: Optional[Callable[[], Mapping[str, Any]]]
                     = None,
                     halt_fn: Optional[Callable[[], Mapping[str, Any]]]
                     = None) -> Dict[str, Dict[str, Any]]:
    """The live gates the AUTO-START lifecycle requires before it calls a
    window, each {"ok", ...}. ADDITIONAL to every per-order gate, which
    still runs unchanged. Never raises: an unreadable gate is not ok."""
    e = os.environ if env is None else env
    out: Dict[str, Dict[str, Any]] = {}

    def guard(name: str, f: Callable[[], Mapping[str, Any]]) -> None:
        try:
            out[name] = dict(f() or {})
        except Exception as exc:                               # noqa: BLE001
            out[name] = {"ok": False, "error": type(exc).__name__}

    guard("watchdog", halt_fn or (lambda: shared_halt(
        (e.get(HALT_URL_ENV) or "").strip())))
    guard("registry", lambda: {"ok": bool((e.get(FILLS_PORT_ENV) or "")
                                          .strip())})
    guard("risk", risk_fn or (lambda: account_risk(
        url=(e.get(RISK_URL_ENV) or "").strip(), now=now,
        own_unaccounted=D(0))))

    def loss() -> Dict[str, Any]:
        raw = e.get(X.CAMPAIGN_LOSS_HALT_ENV)
        try:
            doc = json.loads(raw) if raw and raw.strip() else None
        except (TypeError, ValueError):
            doc = "UNREADABLE"
        v = X.campaign_loss_verdict(doc, ex.settled_history(), now)
        if v.get("ok") and v.get("campaign_id") != cid:
            return {"ok": False, "reason": "LOSS_HALT_FOR_ANOTHER_CAMPAIGN"}
        return {"ok": bool(v.get("ok")), "reason": v.get("reason")}
    guard("loss_halt", loss)

    def exc_() -> Dict[str, Any]:
        raw = e.get(CEILING_ALLOWANCE_ENV)
        if raw is None or not str(raw).strip():
            return {"ok": True, "reason": "NOT_SET"}
        try:
            anchor = _dec(json.loads(raw).get("anchor_lifetime_usd"))
        except (TypeError, ValueError, AttributeError):
            return {"ok": False, "reason": "UNREADABLE"}
        if anchor is None:
            return {"ok": False, "reason": "UNREADABLE"}
        v = ceiling_allowance(anchor, now, env=e)
        if v.get("campaign_id") not in (None, cid):
            return {"ok": False, "reason": "EXCEPTION_FOR_ANOTHER_CAMPAIGN"}
        return {"ok": bool(v.get("ok")), "reason": v.get("why")}
    guard("exception", exc_)
    return out


def lifecycle_step(*, ex: Any, market: str, now: dt.datetime,
                   marker_path: str, emit: Callable[[str, Any], None],
                   reconcile: Callable[[], Any],
                   checks: Optional[Callable[[str], Mapping[str, Any]]]
                   = None,
                   listed: Optional[Callable[[], Iterable[str]]] = None,
                   env: Optional[Mapping[str, str]] = None,
                   ledger: Optional["LC.ReadinessLedger"] = None,
                   expire_only: bool = False
                   ) -> Dict[str, Any]:
    """THE AUTO-START LIFECYCLE for one due window. Only called when
    `L5_BTC5M_AUTO_LIFECYCLE` is set. Returns the verdict; `run` True is
    the only thing that lets the caller call the window. Writes the
    durable marker (START / FORFEIT / EXPIRE) and, on expiry, cancels,
    reconciles and returns the stored state to MONITOR (never over a
    latch). It never writes ARMED and never extends anything."""
    e = os.environ if env is None else env
    parsed = LC.parse_doc(e.get(LC.LIFECYCLE_ENV))
    marker = LC.read_marker(marker_path)
    ws = window_start(market) or now
    cid = (parsed.get("doc") or {}).get("campaign_id") or ""
    try:
        lst = list(listed() if listed else
                   approved_markets(now).get("markets") or [])
    except Exception:                                          # noqa: BLE001
        lst = []
    live = (checks(cid) if checks else lifecycle_checks(ex, now, cid, env=e))
    v = LC.decide(parsed=parsed, market=market, window_start=ws, now=now,
                  listed=lst, ledger=ledger or LC.LEDGER, marker=marker,
                  checks=live)
    if expire_only:
        #: NOT_AFTER passed: the only action allowed is ending a running
        #: campaign. Never a start, never a forfeit-by-accident.
        _st = LC._campaign_entry(marker, cid).get("status")
        v = (dict(v, run=False, state=LC.RECONCILING, action="EXPIRE",
                  reason="NOT_AFTER_PASSED") if _st == LC.TRADING
             else dict(v, run=False, action=None))
    rep = dict(v, market=market, utc=now.isoformat(),
               campaign_id=cid or None,
               checks={k: x.get("ok") for k, x in live.items()})
    if v.get("action") == "EXPIRE":
        rep["expiry"] = LC.expire(ex, reconcile=reconcile)
        #: ECONOMICS, not trade counts: one line per window of this
        #: campaign, from the step reports and the ledger's settlement.
        try:
            hist = ex.settled_history()
        except Exception:                                      # noqa: BLE001
            hist = None
        started = (marker.get("campaigns") or {}).get(cid, {}).get(
            "started_market") or ""
        for m in sorted(LC.ECON.w):
            if m >= started:
                emit("L5_BTC5M_WINDOW_ECONOMICS",
                     dict(LC.ECON.report(m, hist), campaign_id=cid))
        try:
            st = PMODE.read_state()
            if st.get("ok") and st.get("state") not in PMODE.LATCHED \
                    and st.get("state") != PMODE.MONITOR:
                PMODE.write_state(PMODE.MONITOR,
                                  why="LIFECYCLE_EXPIRED:%s" % cid, now=now)
        except Exception as exc:                               # noqa: BLE001
            rep["state_write_error"] = type(exc).__name__
        #: recorded DONE either way (the stored MONITOR already forbids
        #: further windows); an unclean unwind is named, not hidden
        rep["unclean"] = not rep["expiry"].get("clean")
    try:
        LC.record(marker_path, marker, parsed, v, market, now)
    except Exception as exc:                                   # noqa: BLE001
        rep["marker_write_error"] = type(exc).__name__
        if v.get("action") == "START":
            #: a start that cannot be recorded is not a start
            rep["run"] = False
            rep["reason"] = "MARKER_WRITE_FAILED"
    emit("L5_BTC5M_LIFECYCLE", rep)
    return rep


def slug_for_start(ws_epoch: int) -> str:
    d = dt.datetime.fromtimestamp(ws_epoch, UTC)
    return "%s%s-%02d%02dz" % (X.MARKET_PREFIX, d.strftime("%Y-%m-%d"),
                               d.hour, d.minute)


def approved_markets(now: dt.datetime) -> Dict[str, Any]:
    """The BTC5m windows the OWNER's approval document enumerates, oldest
    first, as market slugs. READ-ONLY and it reserves nothing.

    The approval layer already carries `window_starts` and `max_windows`
    and validates both against the code ceilings, the document's own
    expiry and its last-open bound; this only reads the result. A window
    that is not in that list can never be returned, so the runner cannot
    widen what the owner authorized -- it can only consume it.
    """
    from src import l5_campaign_approval as CA
    out: Dict[str, Any] = {"markets": [], "max_windows": None,
                           "readable": False, "why": None}
    try:
        v = CA.campaign_decision(None, now=now, reserve=False)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        out["why"] = "APPROVAL_UNREADABLE:%s" % type(exc).__name__
        return out
    if not isinstance(v, Mapping) or not v.get("present"):
        out["why"] = "NO_APPROVAL_DOCUMENT"
        return out
    scope = dict(v.get("scope") or {})
    if str(scope.get("series") or "") != X.MARKET_PREFIX:
        out["why"] = "APPROVAL_IS_FOR_ANOTHER_SERIES"
        return out
    mw = scope.get("max_windows")
    cap = int(mw) if isinstance(mw, int) else None

    def to_slug(t: dt.datetime) -> str:
        t = t.astimezone(UTC)
        return "%s%s-%sz" % (X.MARKET_PREFIX, t.strftime("%Y-%m-%d"),
                             t.strftime("%H%M"))

    starts = scope.get("window_starts")
    if isinstance(starts, (list, tuple)) and starts:
        # ENUMERATED: the owner named each window.
        slugs = []
        for raw in starts:
            try:
                t = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except (TypeError, ValueError):
                out["why"] = "APPROVAL_WINDOW_START_UNREADABLE"
                return out
            slugs.append(to_slug(t))
        out.update(markets=sorted(set(slugs)), readable=True, mode="ENUMERATED",
                   max_windows=(cap if cap is not None else len(slugs)))
        return out

    # ROLLING: the owner bounded the campaign with `last_open_utc` instead
    # of naming each window -- the approval layer's own alternative, and
    # the same shape the 15-minute lane uses. We take the NEXT windows in
    # order, and the bound is whichever of `last_open_utc` and
    # `max_windows` binds first. Absent BOTH forms the approval layer has
    # already refused the document, so there is no permissive fallback here.
    last_open = scope.get("last_open_utc")
    if not last_open:
        out["why"] = "APPROVAL_ENUMERATES_NO_WINDOWS"
        return out
    try:
        lo = dt.datetime.fromisoformat(str(last_open).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        out["why"] = "APPROVAL_LAST_OPEN_UNREADABLE"
        return out
    step = dt.timedelta(seconds=WINDOW_S)
    t = now.astimezone(UTC).replace(second=0, microsecond=0)
    t -= dt.timedelta(minutes=t.minute % 5)
    if t <= now:                       # never a window already under way
        t += step
    rolled = []
    limit = cap if cap is not None else CA_MAX_ROLLING_WINDOWS
    while t <= lo and len(rolled) < min(limit, CA_MAX_ROLLING_WINDOWS):
        rolled.append(to_slug(t))
        t += step
    out.update(markets=rolled, readable=True, mode="ROLLING",
               last_open_utc=lo.isoformat(),
               max_windows=(cap if cap is not None else len(rolled)))
    if not rolled:
        out["why"] = "NO_WINDOW_OPENS_BEFORE_LAST_OPEN_UTC"
    return out


#: Backoff between recorder-gate attempts inside one window. The gate is
#: re-checked only until `PREFLIGHT_UNTIL_S` into the window (the existing
#: arming horizon) and never past the no-new-entry cutoff.
RECORDER_GATE_BACKOFF_S = (2.0, 4.0, 8.0, 15.0)


def recorder_gate_with_retry(check: Callable[[], Mapping[str, Any]], *,
                             market: str, clock: Callable[[], float],
                             sleep: Callable[[float], None],
                             log: Optional[Callable[..., None]] = None
                             ) -> Dict[str, Any]:
    """Run the recorder gate until it passes or the in-window arming horizon
    ends. Fail-closed: returns the LAST verdict, which is a refusal unless an
    attempt passed. Claims nothing; logs every attempt (why, attempt n)."""
    ws = window_start(market)
    deadline = None
    if ws is not None:
        deadline = min(ws.timestamp() + PREFLIGHT_UNTIL_S,
                       ws.timestamp() + WINDOW_S - CANCEL_LEAD_S)
    attempt = 0
    while True:
        attempt += 1
        verdict = dict(check() or {})
        verdict["attempts"] = attempt
        if log is not None:
            try:
                log("L5_BTC5M_RECORDER_GATE", {
                    "market": market, "attempt": attempt,
                    "ok": bool(verdict.get("ok")),
                    "gate": verdict.get("gate"), "why": verdict.get("why"),
                    "t_in_window_s": (round(clock() - ws.timestamp(), 2)
                                      if ws is not None else None)})
            except Exception:                                  # noqa: BLE001
                pass
        if verdict.get("ok"):
            return verdict
        wait = RECORDER_GATE_BACKOFF_S[min(attempt - 1,
                                           len(RECORDER_GATE_BACKOFF_S) - 1)]
        if deadline is None or clock() + wait > deadline:
            return verdict
        sleep(wait)


def arm_through_boundary(session: "Session") -> Dict[str, Any]:
    """ARM ONLY THROUGH `authorize_arming`, the one shared boundary every
    arming path in src/ uses. Every input is this session's own reading:
    the owner's campaign verdict for this exact window, the preflight that
    just ran, the 5-minute ledger, the watchdog's halt and this service's
    own operator halt, a reconciled book, venue-confirmed window bounds,
    the owner's arm token, the shadow lock and the approved capital scope.
    A refusal raises `ArmingRefusal` and the transport stays disarmed."""
    from src import l5_campaign_approval as CA
    from src import pmus_auth as Q1
    # Recheck before any claim even if the readiness snapshot was clean.
    blocked = X.blocked_open_experiments(os.environ)
    if blocked:
        raise AUTH.ArmingRefusal(X.EXPERIMENT_REFUSAL, {"keys": list(blocked)})
    # INVENTORY FIRST PROMOTION: the selector's own named refusal.
    _cycle = (X.position_cycle_fault(os.environ, arming=True)
              if X.position_cycle_requested(os.environ) else None)
    if _cycle:
        raise AUTH.ArmingRefusal(X.POSITION_CYCLE_INVALID, {"fault": _cycle})
    _iff = X.inventory_first_fault(os.environ, arming=True)
    if _iff:
        raise AUTH.ArmingRefusal(X.INVENTORY_FIRST_INVALID, {"fault": _iff})
    market = session.market
    h = session.halt_fn()
    scope = session.approved_scope()
    cap = session.exposure_ceiling()
    loss = _dec(scope.get("max_daily_loss_usd"))
    limits = None
    if cap is not None and loss is not None:
        limits = RunningLimits(max_usd_per_market=cap,
                               max_total_exposure_usd=cap,
                               daily_realized_loss_halt_usd=loss)
    # D1 (post-campaign 2026-12-09): recorder prerequisite. Default OFF;
    # when ON it refuses BEFORE the claim, so a refused window is not spent.
    # A transient refusal (e.g. recorder HTTP 503) is retried inside the same
    # window, bounded by the existing arming horizon; still fail-closed and
    # still before the claim, so retries never spend a window or any budget.
    from src import l5_btc5m_recorder_gate as RG
    _rg = recorder_gate_with_retry(
        lambda: RG.check(market, now=session.clock()), market=market,
        clock=session.clock, sleep=session.sleep,
        log=getattr(session, "_log", None))
    if not _rg.get("ok"):
        raise AUTH.ArmingRefusal(RG.REFUSAL, {k: v for k, v in _rg.items()
                                              if k != "ok"})
    # `now` is read AFTER the (possibly retried) gate, so the time spent
    # retrying can never make the window, its bounds or the authorization's
    # not_after look earlier/longer than they are at the moment of the claim.
    now = session._now()                                       # noqa: SLF001
    rec = session.reconcile()
    claim = AUTH.authorize_arming(
        campaign=CA.campaign_decision(market, now=now, reserve=False),
        market=market,
        preflight=session.last_preflight,
        store=ArmingView(session.ex),
        halted=bool(not h.get("ok") or AUTH.operator_halt_engaged()),
        halt_gate_present=bool((os.getenv(HALT_URL_ENV) or "").strip()),
        reconciled=bool(rec.get("read") and rec.get("agrees")),
        unresolved=(),
        transport_armable=Q1.armed(),
        limits=limits,
        window_bounds=session.bounds_fn(market),
        nominal_window_s=WINDOW_S,
        series=X.MARKET_PREFIX,
        # the owner's own figure, clamped by the approval layer against the
        # code ceiling. One when the document names one.
        max_windows=max(1, int(session.max_windows or 1)),
        now=now,
        shadow_locked=AUTH.shadow_lock_engaged())
    session.t.arm()
    return {"claim": claim}


# ------------------------------------------------------ budget reach

def budget_reach(n_windows: int, orders_per_window: int) -> Dict[str, Any]:
    """How many approved windows the OPEN budget can actually pay for.

    These two numbers are set in different places and nothing compared
    them. Tonight they disagreed in silence: an approval enumerated 8
    windows, the ladder spent 8 OPEN submissions a window, and
    `L5_LIVE_AUTH_MAX_OPEN` was 48 -- sized long ago for a one-entry pair
    strategy that spent two. Windows 1-6 traded, window 7 was refused for
    an exhausted budget, and the campaign reported 8 approved windows
    throughout. The operator had no way to see it coming.

    This WIDENS NOTHING and refuses nothing: the budget stays the binding
    control and an exhausted one still stops every submission. It only
    says, before the first window, which window will be the last -- so a
    short campaign is a stated fact rather than a surprise at window 7.
    """
    out: Dict[str, Any] = {
        "open_budget": None, "orders_per_window": int(orders_per_window),
        "windows_approved": int(n_windows), "windows_payable": None,
        "short_by": None, "last_payable_window": None, "ok": None,
        "why": None}
    try:
        cap = AUTH.max_of_class("OPEN")
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        out["why"] = "UNREADABLE:%s" % type(exc).__name__
        return out
    out["open_budget"] = cap
    if cap is None:
        #: unconfigured is not a shortfall -- the class simply does not bind
        out["why"] = "OPEN_BUDGET_NOT_CONFIGURED"
        return out
    per = max(1, int(orders_per_window))
    payable = int(cap) // per
    out["windows_payable"] = payable
    out["ok"] = payable >= int(n_windows)
    if not out["ok"]:
        out["short_by"] = int(n_windows) - payable
        out["last_payable_window"] = payable
        out["why"] = ("OPEN_BUDGET_COVERS_%d_OF_%d_WINDOWS"
                      % (payable, int(n_windows)))
    return out


# ------------------------------------------------- settlement recovery

def recover_settlements(ex, transport_for, *, limit: int = 64) -> Dict[str, Any]:
    """Record the venue's own settlement for markets a dead window left open.

    `settle()` is reached at the END of a window. A process killed in the
    middle of one -- a redeploy, a crash, an OOM -- therefore never records
    that window, and `_own_exposure` keeps charging its filled cost against
    the account cap FOREVER, because it only skips markets present in the
    ledger's `settled` block. Observed live 2026-11-12: $4.97 of exposure on
    markets the venue reported holding nothing for, which refused the two
    outermost rungs of every straddle ladder for the rest of the day.

    This is bookkeeping, not trading. It reads the venue's `settlementPx`
    with a GET, and the only thing it writes is the ledger's `settled`
    block, through the same `ex.settle()` the live path uses -- so a market
    with an unresolved order stays provisional and unrecorded, and a market
    already settled the other way still raises rather than being reversed.
    It creates no order, cancels nothing and claims no authorization.

    A market the venue has NOT finally settled is left alone: an open or
    half-expired window must keep counting as exposure.
    """
    out: Dict[str, Any] = {
        "considered": [], "recovered": [], "left": [],
        "exposure_before_usd": None, "exposure_after_usd": None,
        "freed_usd": None, "error": None}
    try:
        before = ex.account_exposure()
        out["exposure_before_usd"] = str(before.get("own_usd"))
        # unsettled markets this ledger has ever had an order in, oldest
        # first, so a long backlog recovers deterministically.
        seen = []
        for r in ex._ledger["orders"].values():          # noqa: SLF001
            m = r.get("market")
            if m and m not in ex._ledger["settled"] and m not in seen:  # noqa: SLF001
                seen.append(m)
        out["considered"] = sorted(seen)[:limit]
        for market in out["considered"]:
            if market in SRETRY.held_markets():
                out["left"].append({"market": market,
                                    "why": "SETTLE_CONFLICT_HELD"})
                continue
            try:
                t = transport_for(market)
                verdict = t.settlement(market)
            except Exception as exc:                           # noqa: BLE001
                out["left"].append({"market": market,
                                    "why": "READ_FAILED:%s" % type(exc).__name__})
                continue
            why = verdict.get("not_terminal_reason")
            if why is not None:
                out["left"].append({"market": market, "why": why,
                                    "state": verdict.get("state")})
                continue
            px = verdict.get("settlement_px")
            if px is None or px not in (D(0), D(1)):
                out["left"].append({"market": market,
                                    "why": "SETTLEMENT_NOT_BINARY"})
                continue
            try:
                rec = ex.settle(market, px == D(1))
            except Exception as exc:                           # noqa: BLE001
                out["left"].append({"market": market,
                                    "why": "SETTLE_REFUSED:%s" % type(exc).__name__})
                continue
            # `settlement_arithmetic` is PROVISIONAL while an order of
            # ours is unresolved, and `ex.settle` deliberately records
            # nothing in that case -- the market must keep counting.
            if rec.get("provisional") or market not in ex._ledger["settled"]:  # noqa: SLF001
                out["left"].append({"market": market,
                                    "why": "PROVISIONAL",
                                    "unresolved": rec.get("unresolved_orders")})
                continue
            out["recovered"].append({
                "market": market, "up_won": bool(px == D(1)),
                "settlement_px": str(px),
                "settlement_pnl": str(rec.get("settlement_pnl")),
                "already_settled": bool(rec.get("already_settled"))})
        after = ex.account_exposure()
        out["exposure_after_usd"] = str(after.get("own_usd"))
        b, a = (_dec(out["exposure_before_usd"]),
                _dec(out["exposure_after_usd"]))
        if b is not None and a is not None:
            out["freed_usd"] = str(b - a)
    except Exception as exc:                                   # noqa: BLE001
        # A bookkeeping sweep must never stop the service from trading.
        out["error"] = "%s:%s" % (type(exc).__name__, exc)
    return out


# ------------------------------------------------------------ the session

#: ======================= PERSISTENT ROLLOVER =========================
#:
#: The bounded path gets its window list from the approval, which
#: ENUMERATES every window by name -- so it cannot roll past its own list
#: and stops at NOT_AFTER. Persistent rollover takes the window from the
#: CLOCK instead, and asks before each one whether it may still trade.
#:
#: The latch is re-read EVERY window, not once at start. A STOP or a
#: HALT written while window N is running stops window N+1, and the loop
#: exits rather than idling: a process that keeps looping after a safety
#: halt is one that will resume the moment somebody clears the latch for
#: an unrelated reason.
#:
#: NOTHING HERE REARMS. The only exits are a latch, a lost envelope, or
#: the operator stopping the process, and none of them is followed by a
#: retry.
ROLLOVER_GRACE_S = 20.0


def _utc_or_none(v: Any) -> Optional[dt.datetime]:
    """An aware UTC datetime, or None. An unreadable deadline is never
    read as 'no deadline': the caller halts on None."""
    try:
        d = dt.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def persistent_next(*, now: dt.datetime, prefix: str,
                    horizon_s: float = 300.0,
                    grace_s: float = ROLLOVER_GRACE_S) -> Dict[str, Any]:
    """The window this lane should trade now, or why there is none.

    A window with less than `grace_s` left is NOT offered: entering one
    about to close buys the worst of both ends -- no time to work an
    order, and a settlement immediately after. The next one is offered
    instead, with the seconds to wait for it.
    """
    if not isinstance(now, dt.datetime) or now.tzinfo is None:
        return {"ok": False, "reason": "NOW_UNREADABLE", "market": None}
    if not isinstance(prefix, str) or not prefix:
        return {"ok": False, "reason": "PREFIX_UNREADABLE", "market": None}
    try:
        h = float(horizon_s)
        g = float(grace_s)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "HORIZON_UNREADABLE", "market": None}
    if h <= 0 or g < 0 or g >= h:
        return {"ok": False, "reason": "HORIZON_UNREADABLE", "market": None}
    epoch = now.timestamp()
    start = epoch - (epoch % h)
    left = (start + h) - epoch
    wait = 0.0
    if left < g:
        start += h
        wait = start - epoch
    at = dt.datetime.fromtimestamp(start, UTC)
    return {"ok": True, "reason": None,
            "market": "%s%s-%sz" % (prefix, at.strftime("%Y-%m-%d"),
                                     at.strftime("%H%M")),
            "window_start_utc": at.isoformat(),
            "wait_s": round(wait, 2),
            "seconds_left_now": round(left, 2)}


def persistent_gate(*, now: dt.datetime) -> Dict[str, Any]:
    """May this lane trade another window at all?

    Re-read every window. The envelope AND the durable state must both
    permit it, and a LATCHED state exits the loop rather than pausing
    it -- see the module note above.
    """
    env = PMODE.envelope(now=now)
    if not env.get("ok"):
        return {"ok": False, "exit": True, "reason": str(env.get("reason"))}
    st = PMODE.read_state()
    if not st.get("ok"):
        #: an unreadable state could be hiding a latch
        return {"ok": False, "exit": True, "reason": str(st.get("reason"))}
    if st["state"] in PMODE.LATCHED:
        return {"ok": False, "exit": True, "reason": "STATE_%s" % st["state"],
                "state": st["state"]}
    if st["state"] != PMODE.ARMED:
        #: MONITOR observes and submits nothing, so it waits rather than
        #: exiting: an operator may arm it without restarting anything.
        return {"ok": False, "exit": False, "reason": "STATE_NOT_ARMED",
                "state": st["state"]}
    return {"ok": True, "exit": False, "reason": None,
            "state": st["state"], "scope": env["scope"]}


#: HOW MUCH RECONCILIATION ONE ITERATION MAY DO.
#:
#: A backlog must never delay the next five-minute window. If the venue
#: goes quiet for an hour, four lanes accumulate twelve pending markets
#: each; attempting all of them with a slow venue would spend the gap
#: between windows on settlement and miss the next market -- the stall
#: this decoupling exists to remove, reappearing as a backlog instead of
#: a single blocking poll.
#:
#: So a pass is bounded two ways and NEW MARKET ROLLOVER TAKES PRIORITY:
#: at most RECONCILE_MAX_MARKETS attempts and at most RECONCILE_BUDGET_S
#: of wall clock, whichever runs out first. Nothing is dropped -- the
#: pending set is DERIVED from the ledger, so a market not reached this
#: pass is simply reached in a later one.
#:
#: OLDEST FIRST, which is why starvation is impossible: slugs sort
#: chronologically, a settled market leaves the set, so every pass makes
#: progress on the front of the queue and no market can be skipped
#: forever.
RECONCILE_MAX_MARKETS = 8
RECONCILE_BUDGET_S = 5.0


def reconcile_pending(ex: Any, transport: Any, *,
                      max_markets: int = RECONCILE_MAX_MARKETS,
                      budget_s: float = RECONCILE_BUDGET_S,
                      clock: Callable[[], float] = time.time
                      ) -> Dict[str, Any]:
    """ONE non-blocking settlement attempt per unsettled market.

    This is what makes rollover possible: a window closes, stays
    PENDING, and is settled here later while the loop trades the next
    one. It reuses `Btc5mExecutor.settle`, which is already idempotent --
    the same outcome twice writes nothing and the OTHER outcome raises,
    so a duplicate settlement event cannot double-count and a
    contradictory one cannot reverse a settled result.

    THE PENDING SET IS DERIVED from the durable ledger -- filled orders
    in a market absent from `settled` -- so a crash between closing and
    settling loses nothing and a restart picks the window up again.

    NOTHING IS RELEASED WITHOUT THE VENUE. A market the venue cannot
    settle, or settles to something that is not 0 or 1, stays pending
    and keeps its cost reserved. `up_won` is only ever the venue's own
    settlement price, never a mark or a guess.
    """
    out: Dict[str, Any] = {"pending": [], "settled": [],
                           "unreadable": [], "deferred": []}
    try:
        markets = list(ex.pending_settlement())
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"pending": [], "settled": [], "unreadable": [],
                "deferred": [], "error": type(exc).__name__}
    started = clock()
    out["considered"] = len(markets)
    #: OLDEST FIRST: slugs sort chronologically, so the front of the
    #: queue is the most overdue and progress is guaranteed.
    for n, m in enumerate(sorted(markets)):
        if n >= max(1, int(max_markets)):
            out["deferred"] = [{"market": x, "why": "WORKLOAD_BUDGET"}
                               for x in sorted(markets)[n:]]
            break
        if n and (clock() - started) >= float(budget_s):
            out["deferred"] = [{"market": x, "why": "TIME_BUDGET"}
                               for x in sorted(markets)[n:]]
            break
        verdict = None
        if m in SRETRY.held_markets():
            #: a settlement conflict holds the reserve (settle_retry)
            out["pending"].append({"market": m,
                                   "why": "SETTLE_CONFLICT_HELD"})
            continue
        try:
            verdict = transport.settlement(m)
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            out["pending"].append({"market": m,
                                   "why": "VENUE_ERROR:%s" % type(exc).__name__})
            continue
        if not (isinstance(verdict, Mapping) and verdict.get("terminal")):
            out["pending"].append({"market": m,
                                   "why": "VENUE_SETTLEMENT_NOT_SEEN"})
            continue
        px = _dec(verdict.get("settlement_px"))
        if px not in (D("0"), D("1")):
            #: not binary is not a settlement
            out["unreadable"].append({"market": m, "settlement_px": str(px)})
            continue
        try:
            rec = ex.settle(m, px == D("1"))
        except ValueError as exc:
            out["unreadable"].append({"market": m, "error": str(exc)[:120]})
            continue
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            out["unreadable"].append({"market": m,
                                      "error": type(exc).__name__})
            continue
        if rec.get("provisional"):
            #: an order of ours is still open in it, so it is not over
            out["pending"].append({"market": m, "why": "ORDERS_UNRESOLVED"})
            continue
        out["settled"].append({"market": m,
                               "settlement_pnl": str(rec.get("settlement_pnl")),
                               "already": bool(rec.get("already_settled"))})
    return out


#: how often the resident-after-campaign loop looks again
RESIDENT_POLL_S = 15.0
#: how often it repeats its line when nothing changed
RESIDENT_REPORT_S = 300.0


def resident_after_campaign(ex: Any, emit: Callable[[str, Any], None], *,
                            sleep: Callable[[float], None] = time.sleep,
                            clock: Callable[[], float] = time.time,
                            now: Callable[[], dt.datetime] = (
                                lambda: dt.datetime.now(UTC)),
                            halt: Optional[Callable[[], Mapping[str, Any]]]
                            = None,
                            max_passes: Optional[int] = None) -> int:
    """After a campaign's NOT_AFTER: stay up, DISARMED, and keep reading.

    WHY. Observed 2026-11-21: the 06:20Z window closed, NOT_AFTER passed,
    the loop returned 0 and the fleet stopped. For six hours the watchdog
    read this lane's registry as REGISTRY_UNREACHABLE, and the window's
    settlement (the venue settled it at 06:26:56Z) was not recorded in
    this lane's ledger until the next boot. A lane that has just traded
    is the one the watchdog most needs to see.

    WHAT THIS DOES. Nothing that can send an order: it never calls a
    window, and the transport it reads through was disarmed by the
    session close. Each pass it
      * exits on a latched or unreadable state (a latch is never idled
        over), and turns a watchdog halt into the durable latch and an
        unwind, exactly as the trading loop does;
      * makes ONE settlement attempt per pending market and releases only
        what the venue settled.
    The stored state is already MONITOR (written before this is entered)
    and this function never writes ARMED, so nothing here can resume
    trading: re-arming needs a new process and its startup ceremony.
    Returns the process exit code. `max_passes` exists for tests.
    """
    last_report = None
    last_key = None
    passes = 0
    #: GIVE UP THE ARM AGAIN, and refuse to stay if it does not go. The
    #: session close already did this; a transport that still reads armed
    #: here is one this loop must not sit next to.
    t0 = getattr(ex, "transport", None)
    if t0 is not None:
        try:
            t0.disarm("BTC5M_RESIDENT_AFTER_CAMPAIGN")
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
        if bool(getattr(t0, "armed", False)):
            emit("L5_BTC5M_RESIDENT_EXIT",
                 {"reason": "TRANSPORT_STILL_ARMED",
                  "utc": now().isoformat()})
            return 0
    while True:
        passes += 1
        now_ = now()
        st = PMODE.read_state()
        if not st.get("ok") or st.get("state") in PMODE.LATCHED:
            emit("L5_BTC5M_RESIDENT_EXIT",
                 {"reason": ("STATE_%s" % st.get("state") if st.get("ok")
                             else str(st.get("reason"))),
                  "utc": now_.isoformat()})
            if st.get("ok"):
                return latched_exit(ex, emit)
            return 0
        if st.get("state") != PMODE.MONITOR:
            #: this loop is only ever entered after MONITOR was written.
            #: Anything else means something outside wrote the state; it
            #: is not this function's to interpret, and never to trade on.
            emit("L5_BTC5M_RESIDENT_EXIT",
                 {"reason": "STATE_NOT_MONITOR:%s" % st.get("state"),
                  "utc": now_.isoformat()})
            return 0
        wd = (halt() if halt is not None
              else shared_halt((os.getenv(HALT_URL_ENV) or "").strip()))
        if not wd.get("ok"):
            PMODE.write_state(PMODE.HALTED,
                              why="WATCHDOG:%s" % wd.get("reason"), now=now_)
            unwound = ex.stop(reason="WATCHDOG:%s" % wd.get("reason"),
                              now=now_)
            emit("L5_BTC5M_PERSISTENT_HALTED",
                 {"reason": wd.get("reason"), "source": "WATCHDOG",
                  "stop": unwound, "utc": now_.isoformat()})
            return latched_exit(ex, emit)
        t = getattr(ex, "transport", None)
        recon = ({"pending": [], "settled": [], "unreadable": [],
                  "deferred": [], "error": "NO_TRANSPORT"}
                 if t is None else reconcile_pending(ex, t))
        try:
            freed = ex.sync_reservation()
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            freed = {"ok": False, "reason": type(exc).__name__}
        key = json.dumps([recon.get("pending"), recon.get("unreadable"),
                          recon.get("deferred"), recon.get("error")],
                         sort_keys=True, default=str)
        due = (last_report is None or recon.get("settled")
               or key != last_key
               or (clock() - last_report) >= RESIDENT_REPORT_S)
        if due:
            emit("L5_BTC5M_RESIDENT_AFTER_CAMPAIGN",
                 {"can_submit": False, "stored_state": st.get("state"),
                  "transport_armed": bool(getattr(t, "armed", False)),
                  "serving_registry": bool(
                      (os.getenv(FILLS_PORT_ENV) or "").strip()),
                  "settlement": recon,
                  "pending_count": len(recon.get("pending") or []),
                  "reservation": freed,
                  "why": ("the campaign is over; staying up so the shared "
                          "watchdog can read this lane's registry and so "
                          "its settlements are recorded. Nothing here can "
                          "place an order"),
                  "utc": now_.isoformat()})
            last_report = clock()
            last_key = key
        if max_passes is not None and passes >= max_passes:
            return 0
        sleep(RESIDENT_POLL_S)


# ------------------------------------- resident while LATCHED (opt-in)
#
#: WHY. A latched lane (HALTED/STOPPED) used to return from main(), and the
#: registry -- served from a daemon thread -- died with the process. The
#: owner-gated four-check halt reset needs that registry READABLE, FRESH and
#: EMPTY to clear the latch, so the latch blocked its own reset and only a
#: redeploy could produce a witness. With this switch on, a positively read
#: latch keeps the process resident, DISARMED, serving the registry and
#: nothing else.
#:
#: WHAT IT CANNOT DO. It never writes the state (so the latch and its files
#: are untouched), never calls a window, a lifecycle step or the arming
#: ceremony, and drops the transport, so nothing in the process can POST.
#: A cleared or unreadable latch EXITS the process: re-arming still needs a
#: fresh boot and the existing clear procedures. Default OFF; off, every
#: latch site returns 0 exactly as before.
RESIDENT_WHEN_LATCHED_ENV = "L5_BTC5M_RESIDENT_WHEN_LATCHED"
#: a venue read older than this cannot support a zero-order claim; kept
#: below the halt reset's own registry bound.
LATCHED_VENUE_MAX_AGE_S = 60.0

#: process-wide, read by the registry handler. Empty = not latched-resident,
#: and the served document is then exactly what it was.
_LATCHED_RESIDENT: Dict[str, Any] = {}


def resident_when_latched() -> bool:
    return str(os.environ.get(RESIDENT_WHEN_LATCHED_ENV, "")).strip() \
        == "YES"


def latched_registry_document(ex: Any, base: Mapping[str, Any],
                              *, now: Optional[dt.datetime] = None
                              ) -> Dict[str, Any]:
    """The registry document while latched-resident. Never fresh-and-empty
    on uncertain evidence.

    A zero-order claim is what lets the halt reset clear the latch, so it
    is published only when every input positively supports it. Anything
    that could be hiding a working order turns the document UNREADABLE --
    which the reset's gate 4(c) and the watchdog both refuse on:
      * the ledger unreadable, or the executor holding an order halt;
      * an UNCERTAIN row, a cancel in flight, or a live row with no venue
        id (the base document skips such rows, so it would read as empty);
      * a venue read that was configured and is missing, failed, stale,
        or shows UNCERTAIN rows or an open order this ledger owns.
    Outside latched-resident mode `base` is returned unchanged.
    """
    doc = dict(base)
    if not _LATCHED_RESIDENT.get("active"):
        return doc
    now = now or dt.datetime.now(UTC)
    why: List[str] = []
    try:
        if getattr(ex, "_ledger_ok", True) is not True:
            why.append("LEDGER_UNREADABLE")
        if getattr(ex, "halted_reason", None):
            why.append("EXECUTOR_HALTED:%s" % ex.halted_reason)
        for coid, row in sorted((ex.live_orders() or {}).items()):
            row = row or {}
            if str(row.get("state") or "") == X.UNCERTAIN:
                why.append("ORDER_UNCERTAIN")
            if row.get("cancel_requested"):
                why.append("CANCEL_IN_FLIGHT")
            if not str(row.get("venue_order_id") or "").strip():
                why.append("LIVE_ROW_WITHOUT_VENUE_ID")
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        why.append("LEDGER_READ_FAILED:%s" % type(exc).__name__)
    if _LATCHED_RESIDENT.get("venue_configured"):
        v = _LATCHED_RESIDENT.get("venue") or {}
        at = v.get("at")
        if not v:
            why.append("VENUE_NOT_YET_READ")
        elif v.get("ok") is not True:
            why.append("VENUE_UNREADABLE")
        elif (not isinstance(at, dt.datetime)
              or (now - at).total_seconds() > LATCHED_VENUE_MAX_AGE_S
              or (now - at).total_seconds() < -5):
            why.append("VENUE_STALE")
        else:
            if v.get("uncertain"):
                why.append("VENUE_UNCERTAIN_ROWS")
            if v.get("own_open"):
                why.append("VENUE_SHOWS_OWN_OPEN_ORDERS")
    if why:
        doc["readable"] = False
        doc["orders"] = list(doc.get("orders") or [])
        doc.pop("as_of_utc", None)
        doc["unreadable_reasons"] = sorted(set(why))
    #: Strict rule (owner-required): the transport is dropped on entry, but
    #: the registry still publishes the env-derived predicate, so a halt
    #: reset keeps refusing until the operator has disarmed the variables
    #: (a later restart must never come up armed after a passed reset).
    doc["submission_disabled"] = bool(REG.submission_disabled())
    doc["latched_resident"] = True
    doc["stored_state"] = _LATCHED_RESIDENT.get("state")
    return doc


def _venue_snapshot(ex: Any, venue_read: Callable[[], Any],
                    now: dt.datetime) -> Dict[str, Any]:
    """One READ-ONLY venue poll, summarised. Never raises; a failure is
    recorded as unreadable, never as an empty book."""
    try:
        got = venue_read()
        if not isinstance(got, Mapping) or got.get("ok") is not True:
            return {"ok": False, "at": now}
        rows = list(got.get("orders") or [])
        own = []
        uncertain = bool(got.get("uncertain"))
        for r in rows:
            r = r or {}
            vid = str(r.get("id") or r.get("venue_order_id") or "")
            if str(r.get("state") or "").upper() == X.UNCERTAIN:
                uncertain = True
            if vid and ex.owns_venue_order_id(vid):
                own.append(vid)
        return {"ok": True, "at": now, "own_open": len(own),
                "uncertain": uncertain}
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"ok": False, "at": now}


def resident_while_latched(ex: Any, emit: Callable[[str, Any], None], *,
                           sleep: Callable[[float], None] = time.sleep,
                           now: Callable[[], dt.datetime] = (
                               lambda: dt.datetime.now(UTC)),
                           venue_read: Optional[Callable[[], Any]] = None,
                           max_passes: Optional[int] = None) -> int:
    """Stay up, disarmed, while the durable state reads LATCHED.

    Each pass re-reads the state. Still latched: keep serving. Anything
    else (cleared, unreadable, MONITOR, ARMED written from outside): exit
    0 -- this function never resumes and never arms. Returns the exit code.
    `venue_read` is an optional READ-ONLY open-orders poll; nothing here
    cancels. `max_passes` exists for tests.
    """
    t0 = getattr(ex, "transport", None)
    if t0 is not None:
        try:
            t0.disarm("BTC5M_RESIDENT_WHILE_LATCHED")
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
        if bool(getattr(t0, "armed", False)):
            emit("L5_BTC5M_RESIDENT_EXIT",
                 {"reason": "TRANSPORT_STILL_ARMED",
                  "utc": now().isoformat()})
            return 0
        ex.transport = None
    passes = 0
    try:
        while True:
            passes += 1
            now_ = now()
            st = PMODE.read_state()
            if not st.get("ok") or st.get("state") not in PMODE.LATCHED:
                emit("L5_BTC5M_RESIDENT_EXIT",
                     {"reason": ("LATCH_GONE:%s" % st.get("state")
                                 if st.get("ok")
                                 else str(st.get("reason"))),
                      "note": "exits; re-arming needs a fresh boot",
                      "utc": now_.isoformat()})
                return 0
            if getattr(ex, "transport", None) is not None:
                emit("L5_BTC5M_RESIDENT_EXIT",
                     {"reason": "TRANSPORT_REAPPEARED",
                      "utc": now_.isoformat()})
                return 0
            _LATCHED_RESIDENT.update(
                active=True, state=st.get("state"),
                venue_configured=venue_read is not None)
            if venue_read is not None:
                _LATCHED_RESIDENT["venue"] = _venue_snapshot(
                    ex, venue_read, now_)
            emit("L5_BTC5M_RESIDENT_LATCHED",
                 dict(resident_state_fields(),
                      can_submit=False, submission_disabled=True,
                      serving_registry=bool(
                          (os.getenv(FILLS_PORT_ENV) or "").strip()),
                      utc=now_.isoformat()))
            if max_passes is not None and passes >= max_passes:
                return 0
            sleep(RESIDENT_POLL_S)
    finally:
        _LATCHED_RESIDENT.clear()


def latched_exit(ex: Any, emit: Callable[[str, Any], None]) -> int:
    """What every latch site returns: 0 as before, or resident when the
    switch is on."""
    if not resident_when_latched():
        return 0
    return resident_while_latched(ex, emit)


#: the refusal `_submit` emits when the shared hold cannot be taken
BUDGET_REFUSAL = "SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP"


def _budget_exhausted(events: Any) -> Dict[str, Any]:
    """Every order this window lost to the shared budget, with its EV.

    Read from the step records already emitted, so nothing new is
    stored and a window that refused nothing reports a plain zero.
    """
    out: Dict[str, Any] = {"count": 0, "notional_usd": "0", "orders": [],
                           "note": ("orders this lane was authorized to "
                                    "place and could not fund because a "
                                    "sibling lane held the room; the "
                                    "allocation is arrival-order, so a "
                                    "high count with high EV is the case "
                                    "for ranking by expected value")}
    total = D(0)
    for rec in (events or ()):
        if not isinstance(rec, Mapping):
            continue
        for r in (rec.get("refused") or ()):
            if not isinstance(r, Mapping):
                continue
            if str(r.get("reason")) != BUDGET_REFUSAL:
                continue
            detail = r.get("detail") or {}
            intent = r.get("order") or {}
            n = _dec(detail.get("adding"))
            if n is not None:
                total += n
            out["count"] += 1
            out["orders"].append({
                "side": intent.get("side"),
                "price": str(intent.get("price")),
                "qty": str(intent.get("qty")),
                "strategy": intent.get("strategy") or intent.get("reason"),
                "notional_usd": None if n is None else str(n),
                "aggregate_at_the_time_usd": detail.get("aggregate_usd"),
                "cap_usd": detail.get("cap_usd"),
                "t_in_window_s": rec.get("t_in_window_s"),
            })
    out["notional_usd"] = str(total)
    return out


def _settled_net(pnl: Any, fees: Mapping[str, Any],
                 settled: Mapping[str, Any]) -> Optional[str]:
    """The session report's `settled_net_usd`: the settlement figure net of
    the venue's commission, each fee counted ONCE. None unless the outcome
    and every fee are readable."""
    if pnl is None or not fees.get("complete"):
        return None
    if settled.get("fees_in_cost") is True:
        return str(pnl)
    return str(pnl - _dec(fees["total_usd"]))


def _order_fee(per_order: Mapping[str, Any], coid: Any,
               row: Any) -> Any:
    """One order's venue fee from `Session.fees()["per_order"]`, or None.

    `Session.fees` keys that map by VENUE order id; the two report blocks
    below walk the ledger by CLIENT order id. Looking the fee up by client
    id alone found nothing, so every `by_strategy` payoff and every
    recovery kind was reported with venue_fees_usd 0 -- gross of a taker
    fee the plan and the settlement ledger had already charged (live
    2026-12-15 1910z: the report read -0.205 beside a settled -0.215).
    The client id is tried first, then the row's own venue id."""
    if coid in per_order:
        return per_order[coid]
    vid = row.get("venue_order_id") if isinstance(row, Mapping) else None
    if vid and vid in per_order:
        return per_order[vid]
    return None


def _attribution_block(ex: Any, market: Any, settled: Any,
                       fees: Any) -> Dict[str, Any]:
    """`Btc5mExecutor.attribution` plus each strategy's own venue fees.

    Returns {} rather than guessing when the market, the settlement
    outcome or the fee set is unreadable: a wrong attribution is worse
    than an absent one.
    """
    try:
        won = (settled or {}).get("up_won")
        rows = ex.attribution(str(market),
                              won if isinstance(won, bool) else None)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"error": type(exc).__name__}
    per_order = (fees or {}).get("per_order") or {}
    complete = bool((fees or {}).get("complete"))
    orders = getattr(ex, "_ledger", {}).get("orders") or {}
    out: Dict[str, Any] = {}
    for who, row in rows.items():
        fee = D(0)
        unreadable = []
        for coid, r in orders.items():
            if r.get("market") != str(market):
                continue
            if str(r.get("strategy") or "") != who:
                continue
            _v = _order_fee(per_order, coid, r)
            if _v is not None:
                try:
                    fee += D(str(_v))
                except Exception:                              # noqa: BLE001
                    unreadable.append(coid)
        net = row.get("settled_net_usd")
        #: Report only: what each settlement outcome would pay this
        #: strategy, net of cost and its own venue fees. Not realized.
        if_up = D(str(row[C.UP]["qty"])) - D(str(row["cost_total"])) - fee
        if_dn = D(str(row[C.DOWN]["qty"])) - D(str(row["cost_total"])) - fee
        out[who] = {
            "payoff_if_up_usd": str(if_up),
            "payoff_if_down_usd": str(if_dn),
            "win_win": bool(if_up > 0 and if_dn > 0),
            "locked_floor_usd": str(min(if_up, if_dn)),
            "filled_qty": str(row["filled_qty"]),
            "cost_total_usd": str(row["cost_total"]),
            "up_qty": str(row[C.UP]["qty"]),
            "down_qty": str(row[C.DOWN]["qty"]),
            "redemption_total_usd": (None if row["redemption_total"] is None
                                     else str(row["redemption_total"])),
            "venue_fees_usd": str(fee),
            "fees_complete": complete and not unreadable,
            #: settled NET of this strategy's own fees, and None unless
            #: both the outcome and every fee it owes are readable.
            "settled_net_usd": (None if net is None or not complete
                                or unreadable else str(net - fee)),
        }
    return out


def _recovery_block(ex: Any, market: Any, settled: Any,
                    fees: Any) -> Dict[str, Any]:
    """{"recovery_by_kind": ...} for a window with recovery orders, else {}.

    Each kind gets its own venue fees, keyed by order id, and its leg's
    settled result net of those fees. The result is None unless both the
    outcome and every fee are readable. Report only; not realized P&L."""
    try:
        won = (settled or {}).get("up_won")
        rows = ex.recovery_attribution(
            str(market), won if isinstance(won, bool) else None)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"recovery_by_kind": {"error": type(exc).__name__}}
    if not rows:
        return {}
    per_order = (fees or {}).get("per_order") or {}
    complete = bool((fees or {}).get("complete"))
    _led = getattr(ex, "_ledger", {}).get("orders") or {}
    for row in rows.values():
        fee, unreadable = D(0), False
        for o in row["orders"]:
            v = _order_fee(per_order, o["client_order_id"],
                           _led.get(o["client_order_id"]))
            if v is None:
                continue
            try:
                fee += D(str(v))
            except Exception:                                  # noqa: BLE001
                unreadable = True
        row["venue_fees_usd"] = str(fee)
        row["fees_complete"] = complete and not unreadable
        leg = row.get("settled_leg_usd")
        #: the leg with the venue's actual fees replacing the recorded
        #: estimate, or None when either is unreadable
        row["settled_leg_net_venue_fees_usd"] = (
            None if leg is None or not row["fees_complete"] else
            str(D(leg) + D(row["recorded_fee_usd"]) - fee))
    return {"recovery_by_kind": rows}


#: ---------------- EVENT WAKEUP: local decision wakes between the signed
#: reconciliation steps. DEFAULT OFF; exact spelling ON enables it.
#:
#: WHAT IT IS FOR. The loop slept a fixed STEP_S between steps, so a book
#: change waited up to one whole cadence for the next decision (measured
#: 2026-12-04: analysis/l5/btc5m/friday_reference/LATENCY.md). With the
#: flag on, the sleep is taken in WAKE_SLICE_S pieces and an in-process
#: event can start a decision early.
#:
#: WHAT DOES NOT CHANGE.
#:   * THE RECONCILIATION STEP KEEPS ITS CADENCE. The deadline of the next
#:     full step is fixed when the previous full step ends, exactly where
#:     the old sleep ended, and no early wake moves it. It is the only step
#:     that polls our orders, and it runs the same number of times.
#:   * AN EARLY DECISION SENDS NO POLLING READ. It is taken only while the
#:     ledger holds NO open order of ours in any market (NEW, LIVE or
#:     UNCERTAIN), which is precisely the condition under which
#:     `Btc5mExecutor.poll` asks the venue nothing. With nothing resting,
#:     nothing can have filled since the last poll, so the ledger's
#:     inventory is still the reconciled one.
#:   * NO PRIVATE ORDER/FILL STREAM EXISTS IN THIS PROCESS. The
#:     authenticated socket is market data only; a fill is learnt solely by
#:     the signed order read in the reconciliation step. So an order or
#:     fill update (`Session.note_order_event`, the entry point for such a
#:     stream) is treated as EVIDENCE THAT INVENTORY IS NOT RECONCILED: it
#:     wakes the loop, the halt checks run, and nothing is decided until
#:     the next reconciliation step has polled. It never triggers a read.
#:   * EVERY GATE IS THE SAME CODE. An early decision runs the same loop
#:     body: `gates()` (shared halt, operator halt, account risk, loss
#:     room), the verified authenticated quote, `Btc5mExecutor.step` and
#:     everything `_place` enforces (approval, submission budgets, order
#:     caps, exposure, pair cost, post-only). Nothing is bypassed or tuned.
#:   * THE PUBLIC MARKET RECORD IS NOT RE-FETCHED. Prices come from the
#:     authenticated socket; the public record contributes the venue's
#:     order constraints and a comparison. An early decision reuses the
#:     record the last reconciliation step read, and is not taken when that
#:     read failed or said the market was closed.
#:
#: A wake that may not decide still reads the shared halt and the operator
#: halt; a halt found there runs the loop's existing blocked branch at once
#: (cancel our orders by exact id), once per reconciliation interval.
EVENT_WAKEUP_ENV = "L5_BTC5M_EVENT_WAKEUP"
#: least time between two wakes, and between a step and the next wake.
#: Never below WAKE_MIN_INTERVAL_FLOOR_S, whatever is configured.
WAKE_MIN_INTERVAL_ENV = "L5_BTC5M_WAKE_MIN_INTERVAL_S"
WAKE_MIN_INTERVAL_FLOOR_S = 1.0
#: an optional local wake with no event behind it (so a probability move on
#: an unchanged book is seen). Unset: none; the reconciliation step, STEP_S
#: after the last one, is the fallback, exactly as before.
WAKE_FALLBACK_ENV = "L5_BTC5M_WAKE_FALLBACK_S"
#: how many early DECISIONS one window may take. Unreadable keeps the
#: default; the ceiling is the number of reconciliation steps in a window.
WAKE_MAX_EARLY_ENV = "L5_BTC5M_WAKE_MAX_EARLY_STEPS"
WAKE_MAX_EARLY_DEFAULT = 20
WAKE_MAX_EARLY_CEILING = int(WINDOW_S // STEP_S)
#: how often the waiting loop looks at in-process state. No request is made.
WAKE_SLICE_S = 0.1

WAKE_BOOK, WAKE_ORDER, WAKE_FALLBACK, WAKE_HALT = (
    "BOOK", "ORDER_EVENT", "FALLBACK", "HALT")


def event_wakeup_on() -> bool:
    """Exact spelling ON. Anything else, or unset: the loop is unchanged."""
    return (os.getenv(EVENT_WAKEUP_ENV) or "").strip() == "ON"


def wake_config() -> Dict[str, Any]:
    """The wake bounds in force. No setting can make a wake more frequent
    than WAKE_MIN_INTERVAL_FLOOR_S: an unreadable or smaller minimum
    interval is the floor, and an unreadable fallback is no local fallback
    (the reconciliation step, STEP_S apart, as before)."""
    def num(env: str) -> Optional[float]:
        raw = (os.getenv(env) or "").strip()
        try:
            v = float(raw)
        except ValueError:
            return None
        return v if v == v else None                 # NaN is unreadable

    mi = num(WAKE_MIN_INTERVAL_ENV)
    mi = WAKE_MIN_INTERVAL_FLOOR_S if mi is None else max(
        WAKE_MIN_INTERVAL_FLOOR_S, mi)
    fb = num(WAKE_FALLBACK_ENV)
    fb = None if fb is None or fb >= STEP_S else max(
        mi, WAKE_MIN_INTERVAL_FLOOR_S, fb)
    raw = (os.getenv(WAKE_MAX_EARLY_ENV) or "").strip()
    cap = int(raw) if raw.isdigit() else WAKE_MAX_EARLY_DEFAULT
    return {"enabled": event_wakeup_on(), "min_interval_s": mi,
            "fallback_s": fb, "reconcile_step_s": STEP_S,
            "max_early_steps": min(cap, WAKE_MAX_EARLY_CEILING),
            "slice_s": WAKE_SLICE_S}


#: ---------------- OWN-FILL WAKE: a fill HINT moves the next reconciliation
#: step EARLIER. DEFAULT OFF; exact spelling ON enables it. Independent of
#: L5_BTC5M_EVENT_WAKEUP (either flag alone turns the sliced wait on; each
#: governs only its own wakes).
#:
#: WHY. EVENT WAKEUP decides early only while NO order of ours is open. While
#: one rests, a fill is learnt by the signed order read in the reconciliation
#: step, up to STEP_S later. NO AUTHENTICATED ORDER/FILL STREAM EXISTS IN
#: THIS PROCESS (the socket is market data and public trade prints only), so
#: what is used is evidence ALREADY in-process that a resting order of ours
#: MAY have traded:
#:   * a public trade print at or through its price (UP at p: print <= p;
#:     DOWN at q: print >= 1 - q), each print used once;
#:   * the authenticated top of book no longer reaching its price (UP: bid
#:     below p; DOWN: ask above 1 - q), once per order;
#:   * `Session.note_order_event` for an order the ledger owns: called
#:     only by the private order stream's hand-off, and only when
#:     L5_BTC5M_PRIVATE_ORDER_STREAM=ON (src/l5_btc5m_order_stream.py;
#:     default off, wire format unvalidated on the venue);
#:   * the feed reconnected, prints were lost from its rolling buffer, or
#:     an order-stream sequence number skipped or its connection changed:
#:     hints may have been missed, so a reconciliation is asked for.
#:
#: A HINT IS NEVER INVENTORY. It books nothing and decides nothing. All it
#: does is let the NEXT RECONCILIATION STEP -- the whole, unchanged loop
#: body: health tick, `gates()` (both halts, account risk), the public
#: record, the verified authenticated quote, `Btc5mExecutor.step` with its
#: signed poll and everything `_place` enforces -- start now instead of at
#: its deadline. Inventory changes only through that poll, as before.
#:
#: THE REQUEST BUDGET DOES NOT RISE. An early step REPLACES the step that
#: was due at deadline D: the step after it is due at D + (the early
#: step's duration) + STEP_S, exactly where it would have been had the
#: replaced step run at D. So the number of steps in a window, and with it
#: every per-step request (signed order reads, account reads, the public
#: record), is at most what it is with the flag off. The price: a step
#: taken x early is followed by a wait of STEP_S + x, up to ~2 x STEP_S
#: with an order resting and nothing reading it.
#:
#: L5_BTC5M_OWN_FILL_WAKE_REPAY (DEFAULT OFF, exact spelling ON, and only
#: with L5_BTC5M_OWN_FILL_WAKE=ON) CLOSES THAT GAP, still without one more
#: step:
#:   * the time an early step was pulled forward is a DEBT (seconds);
#:   * after EVERY step the wait is STEP_S + min(debt, OWN_FILL_REPAY_S),
#:     and the debt falls by what was added. So the wait from the end of
#:     one reconciliation step to the start of the next is NEVER more than
#:     STEP_S + OWN_FILL_REPAY_S, early step or not, and is STEP_S exactly
#:     while nothing is owed (no hints: the original cadence);
#:   * a step is taken only where the ORIGINAL loop would have taken one:
#:     each step stands for the original step at (its time + the debt then
#:     owed), and runs only while that is before the window's stop. Step
#:     for step the count is the original count, so every per-step request
#:     (signed order reads, account reads, the public record) is at most
#:     what it is with the flag off;
#:   * no early step that would owe more than OWN_FILL_MAX_DEBT_S, or that
#:     could not be repaid OWN_FILL_REPAY_MARGIN_STEPS intervals before the
#:     window's stop. (Only if steps themselves run so long that this
#:     margin is used up can a debt reach the stop; the last wait is then
#:     at most STEP_S + that remainder, and never an extra step.)
#: Further bounds, as before:
#:   * no hint is taken while the next step is more than STEP_S away;
#:   * never sooner than OWN_FILL_MIN_GAP_S after the previous step ended;
#:   * never in the window's last interval, where the original loop runs no
#:     further step (an early one would be an extra step);
#:   * at most L5_BTC5M_OWN_FILL_WAKE_MAX_STEPS per window.
#: The price of REPAY: while a debt is being repaid the cadence is STEP_S
#: + OWN_FILL_REPAY_S instead of STEP_S; a hint that would owe too much
#: waits until it would not; and the steps of a window, the same in number,
#: run up to OWN_FILL_MAX_DEBT_S EARLIER than the flag-off steps for as
#: long as something is owed. Whatever the controller does on the clock
#: (requoting an order past its age limit, say) is done at a step, so it
#: can happen at a slightly different moment than with REPAY off -- in a
#: simulated no-fill window, one more requote fitted in. Every submission
#: still goes through `_place` and the owner's per-class budgets.
#:
#: FAIL CLOSED. No early step while any open order of ours is UNCERTAIN,
#: has no venue id or has a cancel pending, the ledger is halted or
#: unreadable, an order update named an order the ledger does not own, or
#: the gates refused since the last reconciliation step. The hint is
#: dropped, the halts are read, and the step runs at its deadline.
OWN_FILL_WAKE_ENV = "L5_BTC5M_OWN_FILL_WAKE"
OWN_FILL_MAX_STEPS_ENV = "L5_BTC5M_OWN_FILL_WAKE_MAX_STEPS"
OWN_FILL_REPAY_ENV = "L5_BTC5M_OWN_FILL_WAKE_REPAY"
OWN_FILL_MAX_STEPS_DEFAULT = 20
#: least time from the end of one step to an early step. Not configurable.
OWN_FILL_MIN_GAP_S = WAKE_MIN_INTERVAL_FLOOR_S
#: what each wait is lengthened by while pulled-forward time is owed: the
#: most a reconciliation can be later than the original cadence. Not
#: configurable.
OWN_FILL_REPAY_S = 0.5
#: the most pulled-forward time that may be owed at once. Not configurable.
OWN_FILL_MAX_DEBT_S = STEP_S
#: an early step must be repayable this many intervals before the stop
OWN_FILL_REPAY_MARGIN_STEPS = 4
#: the feed keeps this many prints per market (pmus_ws_evidence_recorder.
#: apply_events trims to the last 500): a full buffer holding nothing we
#: have seen means prints were lost between two looks.
OWN_FILL_PRINT_BUFFER = 500

HINT_PRINT, HINT_BOOK, HINT_ORDER_EVENT = (
    "PRINT_AT_OWN_PRICE", "BOOK_LEFT_OWN_PRICE", "ORDER_EVENT")
HINT_FEED_RECONNECT, HINT_PRINT_GAP = "FEED_RECONNECT", "PRINT_GAP"
HINT_STREAM_GAP, HINT_STREAM_RECONNECT = (
    "ORDER_STREAM_GAP", "ORDER_STREAM_RECONNECT")


class OrderEvent(tuple):
    """(venue_order_id, kind), as before, optionally carrying the stream's
    own sequence number and connection id."""
    seq: Any = None
    conn: Any = None


def own_fill_wake_on() -> bool:
    """Exact spelling ON. Anything else, or unset: nothing changes."""
    return (os.getenv(OWN_FILL_WAKE_ENV) or "").strip() == "ON"


#: L5_BTC5M_OWN_FILL_WAKE_CANCEL_EVENT (DEFAULT OFF, exact spelling ON, and
#: only with L5_BTC5M_OWN_FILL_WAKE=ON). Measured 2026-12-18 04:40Z: a
#: CANCEL_TO_REPRICE was requested at t=20.2 s, the other opening leg filled
#: at t=27.8 s, and nothing reconciled until t=31.7 s (fill->decision
#: 4.6 s; the cancel's "confirm" of 10.3 s was only the next step's poll):
#: every own-fill hint is DROPPED while any cancel of ours is pending.
#: With this flag, and only when the private stream has delivered an order
#: update naming EVERY order whose cancel is pending, received after the
#: last reconciliation step began (so after that step's cancel request
#: could have been sent), the CANCEL_PENDING refusal no longer applies.
#: The early step it allows is the ordinary reconciliation step -- the
#: same code that already runs at the deadline with a cancel pending: its
#: poll reads the venue, books any fill and the cancel's terminal state;
#: the event itself books nothing. Every other refusal (UNCERTAIN order,
#: no venue id, foreign event, halted/unreadable ledger, last interval,
#: step cap, MIN_GAP, interval used, repayment) and every request budget
#: is unchanged. No order operation is added or made concurrent.
OWN_FILL_CANCEL_EVENT_ENV = "L5_BTC5M_OWN_FILL_WAKE_CANCEL_EVENT"


def own_fill_cancel_event_on() -> bool:
    """Exact spelling ON, with L5_BTC5M_OWN_FILL_WAKE=ON. Else nothing."""
    return (own_fill_wake_on() and
            (os.getenv(OWN_FILL_CANCEL_EVENT_ENV) or "").strip() == "ON")


def own_fill_cancel_event_ready(sess, st: Mapping[str, Any],
                                rows: List[Mapping[str, Any]]) -> bool:
    """Flag on, and an order update received since the last reconciliation
    step began names every order of ours whose cancel is pending. In-process;
    no request. Any doubt (no venue id, unreadable events): False."""
    if not own_fill_cancel_event_on():
        return False
    pend = [r for r in rows if r.get("cancel_requested")]
    vids = {r.get("venue_order_id") for r in pend}
    if not pend or None in vids or "" in vids:
        return False
    try:
        events = list(vars(sess).get("_wake_order_events") or ())
        mark = int(st.get("events_marked") or 0)
        named = {ev[0] for ev in events[mark:]}
    except (TypeError, ValueError, IndexError):
        return False
    return vids <= named


def own_fill_repay_on() -> bool:
    """Exact spelling ON, and only with own-fill wake itself ON."""
    return (own_fill_wake_on()
            and (os.getenv(OWN_FILL_REPAY_ENV) or "").strip() == "ON")


def own_fill_config() -> Dict[str, Any]:
    raw = (os.getenv(OWN_FILL_MAX_STEPS_ENV) or "").strip()
    cap = int(raw) if raw.isdigit() else OWN_FILL_MAX_STEPS_DEFAULT
    out = {"enabled": own_fill_wake_on(),
           "max_early_steps": min(cap, WAKE_MAX_EARLY_CEILING),
           "min_gap_s": OWN_FILL_MIN_GAP_S}
    if own_fill_repay_on():
        out.update(repay=True, repay_s_per_step=OWN_FILL_REPAY_S,
                   max_owed_s=OWN_FILL_MAX_DEBT_S)
    return out


def _hint_feed(sess) -> Any:
    try:
        return vars(sess.t).get("ws_book")
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None


def _hint_prints(sess) -> Optional[List[Tuple[float, Decimal]]]:
    """(receipt time, price) of the prints the feed ALREADY holds for this
    market, oldest first. None when they cannot be read. No request."""
    bk = _hint_feed(sess)
    try:
        fn = None if bk is None else getattr(bk, "trades", None)
        if not callable(fn):
            return None
        out = []
        for r in fn(sess.market) or ():
            t, px = r.get("t"), _dec(r.get("px"))
            if t is None or px is None:
                continue
            out.append((float(t), px))
        return out
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None


def _hint_feed_conn(sess) -> Tuple[Any, Any]:
    """(connected, connection count) of the feed, None where it does not
    say."""
    bk = _hint_feed(sess)
    try:
        d = vars(bk) if bk is not None else {}
        return d.get("connected"), d.get("connects")
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None, None


def _hint_print_mark(prints: Optional[List[Tuple[float, Decimal]]]
                     ) -> Tuple[Optional[float], int]:
    """(newest receipt time, prints at that time): what has been seen."""
    if not prints:
        return None, 0
    hi = prints[-1][0]
    return hi, sum(1 for t, _p in prints if t == hi)


def own_fill_state(sess, cfg: Optional[Mapping[str, Any]] = None
                   ) -> Dict[str, Any]:
    connected, connects = _hint_feed_conn(sess)
    mark_t, mark_n = _hint_print_mark(_hint_prints(sess))
    return {"cfg": own_fill_config() if cfg is None else dict(cfg),
            "pending": None, "early": None,
            "steps": 0, "ev_n": len(vars(sess).get("_wake_order_events")
                                    or ()),
            "seq": None, "conn": None, "connects": connects,
            "was_connected": connected, "mark_t": mark_t,
            "mark_n": mark_n, "book_hinted": set(), "halt_due": None,
            "debt": 0.0, "debt_max": 0.0, "max_wait_s": 0.0,
            "hints": {}, "duplicates": 0, "held": {},
            "superseded": 0, "pulled_forward_s": []}


def _own_open_rows(sess) -> Optional[List[Dict[str, Any]]]:
    """This market's own open orders from the ledger, or None when the
    ledger cannot be read. In-process; no request."""
    try:
        live = sess.ex.live_orders()
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None
    if not isinstance(live, Mapping):
        return None
    return [dict(r, _coid=c) for c, r in live.items()
            if isinstance(r, Mapping)]


def own_fill_collect(sess, st: Dict[str, Any], now: float) -> None:
    """Fold what has ALREADY arrived in-process into the pending hint.
    Every piece of evidence is consumed exactly once. No request."""
    fl = st["fill"]
    why: List[str] = []
    # ---- 1. the order stream's updates (nothing calls it today)
    events = vars(sess).get("_wake_order_events") or ()
    n = len(events)
    for ev in list(events)[fl["ev_n"]:n]:
        conn, seq = getattr(ev, "conn", None), getattr(ev, "seq", None)
        if conn is not None:
            if fl["conn"] is not None and conn != fl["conn"]:
                why.append(HINT_STREAM_RECONNECT)
                fl["seq"] = None
            fl["conn"] = conn
        if seq is not None:
            try:
                seq = int(seq)
            except (TypeError, ValueError):
                why.append(HINT_STREAM_GAP)      # unreadable: assume a gap
                fl["seq"] = None
                continue
            if fl["seq"] is not None and seq <= fl["seq"]:
                fl["duplicates"] += 1            # seen: not a hint again
                continue
            if fl["seq"] is not None and seq > fl["seq"] + 1:
                why.append(HINT_STREAM_GAP)
            fl["seq"] = seq
        why.append(HINT_ORDER_EVENT)
    fl["ev_n"] = n
    # ---- 2. the feed's connection: a new one may have missed prints
    connected, connects = _hint_feed_conn(sess)
    if (connects != fl["connects"]
            or (connected and fl["was_connected"] is False)):
        why.append(HINT_FEED_RECONNECT)
    fl["connects"], fl["was_connected"] = connects, connected
    # ---- 3. new prints, each seen once
    rows = _own_open_rows(sess)
    mine = [r for r in rows or () if r.get("market") == sess.market]
    prints = _hint_prints(sess)
    if prints:
        mt, mn = fl["mark_t"], fl["mark_n"]
        if mt is None:
            fresh = list(prints)
        else:
            at_mark = [x for x in prints if x[0] == mt]
            fresh = at_mark[mn:] + [x for x in prints if x[0] > mt]
            if (len(prints) >= OWN_FILL_PRINT_BUFFER
                    and prints[0][0] > mt):
                why.append(HINT_PRINT_GAP)
        fl["mark_t"], fl["mark_n"] = _hint_print_mark(prints)
        if fresh and rows is None:
            #: the ledger cannot say what rests: any print might be ours.
            #: `own_fill_refusal` then drops it (LEDGER_UNREADABLE).
            why.append(HINT_PRINT)
            fresh = []
        for _t, px in fresh:
            for r in mine:
                price = _dec(r.get("price"))
                if price is None:
                    continue
                if ((r.get("side") == C.UP and px <= price)
                        or (r.get("side") == C.DOWN
                            and px >= Decimal(1) - price)):
                    why.append(HINT_PRINT)
                    break
            else:
                continue
            break
    # ---- 4. the top of book no longer reaches our price, once per order
    fl["book_hinted"] &= {r["_coid"] for r in mine}
    fresh_rows = [r for r in mine if r["_coid"] not in fl["book_hinted"]]
    if fresh_rows:
        try:
            bk = _hint_feed(sess)
            snap = None if bk is None else bk.snapshot(sess.market)
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            snap = None
        if isinstance(snap, Mapping):
            bid, ask = _dec(snap.get("bid")), _dec(snap.get("ask"))
            for r in fresh_rows:
                price = _dec(r.get("price"))
                if price is None:
                    continue
                gone = ((r.get("side") == C.UP and bid is not None
                         and bid < price)
                        or (r.get("side") == C.DOWN and ask is not None
                            and ask > Decimal(1) - price))
                if gone:
                    fl["book_hinted"].add(r["_coid"])
                    why.append(HINT_BOOK)
    if not why:
        return
    for k in why:
        fl["hints"][k] = fl["hints"].get(k, 0) + 1
    if rows is not None and not rows:
        return            # nothing of ours is open: nothing can have filled
    if fl["pending"] is None:
        fl["pending"] = {"t": now, "why": []}
    for k in why:
        if k not in fl["pending"]["why"]:
            fl["pending"]["why"].append(k)


def own_fill_refusal(sess, st: Dict[str, Any], now: float
                     ) -> Tuple[Optional[str], bool]:
    """(why the pending hint may not start the step now, keep it pending?).
    (None, _) means the reconciliation step starts now."""
    fl = st["fill"]
    if st["foreign_event"]:
        return "ORDER_EVENT_FOR_UNKNOWN_ORDER", False
    if st["blocked_latch"]:
        return "BLOCKED_UNTIL_NEXT_RECONCILIATION", False
    try:
        if sess.ex.halted_reason:
            return "LEDGER_HALTED", False
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return "LEDGER_UNREADABLE", False
    rows = _own_open_rows(sess)
    if rows is None:
        return "LEDGER_UNREADABLE", False
    if not rows:
        return "NOTHING_RESTING", False
    if any(r.get("state") == X.UNCERTAIN or not r.get("venue_order_id")
           for r in rows):
        return "ORDER_STATE_UNKNOWN", False
    if any(r.get("cancel_requested") for r in rows):
        if not own_fill_cancel_event_ready(sess, st, rows):
            return "CANCEL_PENDING", False
    if not st["deadline_is_step"]:
        return "LAST_INTERVAL", False
    if fl["steps"] >= fl["cfg"]["max_early_steps"]:
        return "FILL_STEP_CAP", False
    if st["deadline"] - now > STEP_S + 1e-9:
        return "INTERVAL_ALREADY_USED", True
    if now - st["last_step_t"] < fl["cfg"]["min_gap_s"] - 1e-9:
        return "MIN_GAP", True
    if not fl["cfg"].get("repay"):
        return None, False
    #: REPAY: what would be owed if the step started now. Too much: the
    #: hint waits (the pull shrinks as the deadline nears).
    owed = fl["debt"] + max(0.0, st["deadline"] - now)
    if owed > OWN_FILL_MAX_DEBT_S + 1e-9:
        return "REPAYMENT_OWED", True
    intervals = -(-owed // OWN_FILL_REPAY_S) + OWN_FILL_REPAY_MARGIN_STEPS
    if (st["stop_at"] - st["deadline"]
            < intervals * (STEP_S + OWN_FILL_REPAY_S)):
        return "TOO_LATE_TO_REPAY", False
    return None, False


def wake_begin(sess) -> None:
    """Before the first step of a window. Flags off: nothing at all, and
    nothing is asked of `sess` (the loop's callers include duck types)."""
    if not event_wakeup_on() and not own_fill_wake_on():
        if getattr(sess, "_wake", None) is not None:
            sess._wake = None
        return None
    sess._wake = _wake_state(
        sess, own_fill_state(sess) if own_fill_wake_on() else None,
        wake_config())
    return None


def _wake_state(sess, fill: Optional[Dict[str, Any]],
                cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The wait's state at the start of a window."""
    return {
        "fill": fill,
        "deadline_is_step": False, "last_step_t": None, "stop_at": None,
        "cfg": cfg, "deadline": None, "last_wake_t": None,
        "book_seq": wake_book_seq(sess), "pending_book": 0,
        "pending_order": False, "events_seen": 0, "events_marked": 0,
        "events_reconciled": 0, "foreign_event": False,
        "blocked_latch": False, "public": None, "public_t": None,
        "early_steps": 0, "wakes": 0, "book_events": 0,
        "order_events": 0, "halt_wakes": 0, "cadence_steps": 0,
        "coalesced_max": 0, "skips": {}}


def wake_book_seq(sess) -> Any:
    """What the authenticated socket ALREADY holds for this market, as
    one comparable value. In-process only; None when there is no book."""
    try:
        bk = vars(sess.t).get("ws_book")
        snap = None if bk is None else bk.snapshot(sess.market)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None
    if not isinstance(snap, Mapping):
        return None
    return tuple(str(snap.get(k)) for k in (
        "book_updates", "bid", "ask", "bid_shares", "ask_shares"))


def wake_public_book(sess, wk: Any,
                     read: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    """The public market record for this step. A reconciliation step
    reads it (`read`, the loop's own guarded read), as always. An early
    decision reuses that read."""
    st = getattr(sess, "_wake", None)
    if wk is None or st is None:
        book = read()
        if st is not None:
            usable = (book.get("reason") is None
                      and not book.get("closed"))
            st["public"] = dict(book) if usable else None
            st["public_t"] = sess.clock() if usable else None
        return book
    return dict(st["public"] or {"bid": None, "ask": None, "age_s": None,
                                 "reason": "WAKE_NO_PUBLIC_RECORD"})


def wake_authoritative(sess) -> Tuple[bool, Optional[str]]:
    """May an early wake decide? Only on inventory nothing can have
    changed since the last poll. Any doubt is a no, with its name."""
    st = sess._wake
    if st["foreign_event"]:
        return False, "ORDER_EVENT_FOR_UNKNOWN_ORDER"
    if st["events_seen"] > st["events_reconciled"]:
        return False, "ORDER_EVENT_NOT_RECONCILED"
    try:
        if sess.ex.halted_reason:
            return False, "LEDGER_HALTED"
        live = sess.ex.live_orders()
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return False, "LEDGER_UNREADABLE"
    if not isinstance(live, Mapping):
        return False, "LEDGER_UNREADABLE"
    if live:
        rows = [r for r in live.values() if isinstance(r, Mapping)]
        if any(r.get("state") == X.UNCERTAIN for r in rows):
            return False, "ORDER_STATE_UNKNOWN"
        if any(r.get("cancel_requested") for r in rows):
            return False, "CANCEL_PENDING"
        return False, "OWN_ORDERS_OPEN"
    return True, None


def wake_orders_may_rest(sess) -> bool:
    """Could an order of ours be working? An unreadable ledger is a
    yes: the blocked branch then tries its cancels, as it always did."""
    try:
        return bool(sess.ex.live_orders())
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return True


def wake_halted(sess) -> Optional[str]:
    """The shared halt and the operator halt, read now. An unreadable
    halt record is a halt, as in `gates`."""
    try:
        h = sess.halt_fn()
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return "SHARED_HALT:UNREADABLE:%s" % type(exc).__name__
    if not isinstance(h, Mapping) or not h.get("ok"):
        return "SHARED_HALT:%s" % (
            h.get("reason") if isinstance(h, Mapping) else "UNREADABLE")
    if AUTH.operator_halt_engaged():
        return "OPERATOR_HALT"
    return None


def wake_mark_step(sess) -> None:
    """A reconciliation step is about to start: its poll covers every
    order update received up to now, and none received after."""
    st = sess._wake
    st["events_marked"] = len(vars(sess).get("_wake_order_events") or ())
    return None


#: DEADLINE-ALIGNED STEP PERIOD (latency fix, default OFF). Campaign 4
#: (2026-12-13 13:00-14:35Z, 932 loop iterations) measured the interval
#: between consecutive iterations at p50 5.28 s, p95 5.79 s, max 8.18 s:
#: a FIXED STEP_S = 5.0 s sleep taken AFTER the work (p50 0.13 s before
#: the decision, 0.16 s in the step; 2.1 s at p95 when a step sends two
#: orders; +3 s on an account-risk read timeout). The fixed sleep is 95%
#: of the interval and the only part that is pure waiting. With
#: L5_BTC5M_STEP_PERIOD_S set to a number in [STEP_PERIOD_MIN_S, STEP_S],
#: the wait is that PERIOD MINUS the time this iteration already spent,
#: so iterations start on a fixed cadence and work no longer adds to it.
#: Unset, empty or unreadable: exactly the original `STEP_S` sleep. Out of
#: range values are clamped, never extended past STEP_S. Only the reconcile
#: wait changes; every gate, the event-wakeup path and the stop are as
#: before. Each iteration spends signed reads (order polls, account
#: exposure), so a shorter period must be run with the read limiter's
#: budget in view (see L5_BTC5M_STEP_ACCOUNT_SNAPSHOT).
STEP_PERIOD_ENV = "L5_BTC5M_STEP_PERIOD_S"
STEP_PERIOD_MIN_S = 1.0


def step_period_s() -> Optional[float]:
    """The configured period, clamped, or None (the original behaviour)."""
    raw = str(os.environ.get(STEP_PERIOD_ENV, "") or "").strip()
    if not raw:
        return None
    try:
        v = float(raw)
    except ValueError:
        return None
    if v != v:                                     # NaN
        return None
    return min(STEP_S, max(STEP_PERIOD_MIN_S, v))


def step_wait_s(sess) -> float:
    """How long the reconcile wait sleeps: STEP_S with the flag off; with
    it on, the period less what this iteration has already used."""
    period = step_period_s()
    if period is None:
        return STEP_S
    t0 = getattr(sess, "_iter_t0", None)
    if t0 is None:
        return period
    return max(0.0, period - max(0.0, sess.clock() - t0))


def cancel_reconcile_due(sess, rep, g, now, due, stop_at):
    """Advance one existing full reconciliation per market, only after
    an affordable opening cross is waiting for exact-id cancellation.
    No extra order reads here. Never turn a stop into another step."""
    if (os.environ.get(X.CANCEL_RECONCILE_ENV) != "ON" or due >= stop_at
            or not isinstance(g, Mapping) or not g.get("ok")
            or not isinstance(rep, Mapping) or rep.get("halted_reason")):
        return due
    mh = rep.get("maker_hybrid")
    fb = mh.get("fallback") if isinstance(mh, Mapping) else None
    if (not isinstance(fb, Mapping) or fb.get("outcome") != "CANCEL_PENDING"
            or fb.get("open_state") != "OPENING_RECOVERY"
            or not isinstance(fb.get("eval"), Mapping)
            or fb["eval"].get("verdict") != "CROSS"
            or not isinstance(fb.get("light_cancel"), Mapping)
            or "PENDING" not in fb["light_cancel"].values()
            or set(fb["light_cancel"].values()) - {"PENDING", "CONFIRMED_TERMINAL"}
            or getattr(sess, "_cancel_reconcile_market", None) == sess.market):
        return due
    st = getattr(sess, "_wake", None)
    gap = max(1.0, float(st["cfg"]["min_interval_s"])) if st else 1.0
    if now + gap >= due:
        return due
    sess._cancel_reconcile_market = sess.market
    sess._log("L5_BTC5M_OPEN_CANCEL_RECONCILE", {
        "market": sess.market, "delay_s": gap, "saved_wait_s": due - now - gap})
    return now + gap


def independent_wait(sess, wait: float) -> None:
    """INDEPENDENT V1 ONLY: the same wait, with ONE in-memory read of the
    verified authenticated frame X.INDEPENDENT_QUOTE_OBSERVE_LEAD_S before
    it ends, handed to the executor as the earlier observation of its
    stable-quote rule. The step that follows reads its own frame as always;
    the executor sends only when the two are distinct frames, the stable
    period apart, that agree. No venue request; the step times are
    unchanged; a read that fails records nothing."""
    lead = X.INDEPENDENT_QUOTE_OBSERVE_LEAD_S
    if wait <= lead:
        sess.sleep(wait)
        return
    sess.sleep(wait - lead)
    try:
        sess.ex.independent_observe(sess.market, cycle_auth_quote(
            sess.book_depth(),
            prev_book_updates=getattr(sess, "_auth_prev_updates", None)))
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
    sess.sleep(lead)


def wake_wait(sess, stop_at: float, prev: Any = None,
               g: Any = None, rep: Any = None) -> Optional[Dict[str, Any]]:
    """Wait for the next step. Returns None when the RECONCILIATION step
    is due (always, with the flag off, after the original sleep), or a
    record naming the early wake that should run the loop body now.

    One caller, one thread: a wake is returned only between steps, so
    no decision ever overlaps another.
    """
    if LAT.event_loop_on():
        #: C6 EVENT LOOP (default off): every wake is a FULL reconciliation
        #: step (gates, signed poll, step, `_place`); a private-stream
        #: event is only a hint that starts it sooner, rate-limited.
        return LAT.event_wait(sess, stop_at, STEP_S, drain=OSTREAM.drain)
    st = getattr(sess, "_wake", None)
    if st is None:
        wait = step_wait_s(sess)
        now = sess.clock()
        wait = min(wait, stop_at - now)
        if prev is None and os.environ.get(X.CANCEL_RECONCILE_ENV) == "ON":
            due = cancel_reconcile_due(sess, rep, g, now, now + wait, stop_at)
            wait = min(wait, due - now)
        if X.independent_v1_on():
            independent_wait(sess, max(0.0, wait))
        else:
            sess.sleep(max(0.0, wait))
        return None
    cfg = st["cfg"]
    fl = st["fill"]
    now = sess.clock()
    st["last_step_t"] = now
    st["stop_at"] = stop_at
    if prev is None:
        #: a reconciliation step just ended. Its deadline is where the
        #: original sleep would have ended unless the optional exact-id
        #: pending cancellation below qualifies for an earlier poll.
        early = None if fl is None else fl["early"]
        can_advance = early is None and not (fl or {}).get("debt")
        if fl is None or not fl["cfg"].get("repay"):
            if early is None:
                st["deadline"] = now + max(0.0, min(STEP_S, stop_at - now))
                st["deadline_is_step"] = now + STEP_S < stop_at
            else:
                #: OWN-FILL WAKE: that step ran EARLY, in place of the one
                #: due at `early["deadline"]`. The next is due where it
                #: would have been had the replaced step run on time and
                #: taken as long.
                due = early["deadline"] + (now - early["t"]) + STEP_S
                st["deadline"] = max(now, min(due, stop_at))
                st["deadline_is_step"] = due < stop_at
                fl["early"] = None
        else:
            #: OWN-FILL WAKE, REPAY. A step that ran EARLY, in place of
            #: the one due at `early["deadline"]`, owes the time it was
            #: pulled forward. This step stands for the original loop's
            #: step that ended at now + debt: the next one exists only if
            #: the original's would (it + STEP_S before the stop), and is
            #: due STEP_S from now plus at most OWN_FILL_REPAY_S of the
            #: debt.
            if early is not None:
                fl["debt"] += max(0.0, early["deadline"] - early["t"])
                fl["debt_max"] = max(fl["debt_max"], fl["debt"])
                fl["early"] = None
            if now + fl["debt"] + STEP_S < stop_at:
                repay = min(fl["debt"], OWN_FILL_REPAY_S)
                fl["debt"] -= repay
                st["deadline"] = now + STEP_S + repay
                st["deadline_is_step"] = True
            else:
                st["deadline"] = max(now, stop_at)
                st["deadline_is_step"] = False
            fl["max_wait_s"] = max(fl["max_wait_s"], st["deadline"] - now)
        if fl is not None:
            if fl["pending"] is not None:
                fl["superseded"] += 1         # that step's poll covered it
            fl["pending"], fl["halt_due"] = None, None
        if can_advance and st["deadline_is_step"]:
            st["deadline"] = cancel_reconcile_due(
                sess, rep, g, now, st["deadline"], stop_at)
        st["cadence_steps"] += 1
        st["blocked_latch"] = False
        st["events_reconciled"] = st["events_marked"]
        st["last_wake_t"] = now
    else:
        st["last_wake_t"] = now
        if not (isinstance(g, Mapping) and g.get("ok")):
            #: the gates refused on an early wake: the blocked branch
            #: has run. Not again before the next reconciliation step.
            st["blocked_latch"] = True
    while True:
        now = sess.clock()
        left = st["deadline"] - now
        if left <= 0:
            return wake_mark_step(sess)
        sess.sleep(min(WAKE_SLICE_S, left))
        now = sess.clock()
        if now >= st["deadline"]:
            return wake_mark_step(sess)
        #: fold what has ALREADY arrived in-process. No request.
        if fl is not None:
            #: L5_BTC5M_PRIVATE_ORDER_STREAM: what the private stream's
            #: thread queued is handed to `note_order_event` HERE, on the
            #: loop thread, owned ids only. No stream bound: nothing.
            OSTREAM.drain(sess)
        seq = wake_book_seq(sess)
        if seq is not None and seq != st["book_seq"]:
            st["book_seq"] = seq
            st["pending_book"] += 1
            st["book_events"] += 1
        events = vars(sess).get("_wake_order_events") or ()
        n = len(events)
        if n > st["events_seen"]:
            for vid, _kind in list(events)[st["events_seen"]:n]:
                try:
                    owned = sess.ex.owns_venue_order_id(vid)
                except BaseException as exc:               # noqa: BLE001
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    owned = False
                if not owned:
                    st["foreign_event"] = True
            st["order_events"] += n - st["events_seen"]
            st["events_seen"] = n
            st["pending_order"] = True
        since = now - st["last_wake_t"]
        if fl is not None:
            # ---- OWN-FILL WAKE: a hint may start the reconciliation
            # step now. It books nothing; that step's poll does.
            own_fill_collect(sess, st, now)
            if fl["pending"] is not None:
                refused, keep = own_fill_refusal(sess, st, now)
                if refused is None:
                    hint = fl["pending"]
                    fl["pending"] = None
                    fl["steps"] += 1
                    fl["early"] = {
                        "t": now, "deadline": st["deadline"],
                        "why": list(hint["why"]),
                        "hint_age_s": round(now - hint["t"], 3),
                        "pulled_forward_s": round(
                            st["deadline"] - now, 3),
                        "n": fl["steps"]}
                    fl["pulled_forward_s"].append(
                        fl["early"]["pulled_forward_s"])
                    st["pending_order"] = False
                    return wake_mark_step(sess)
                if not keep:
                    #: dropped. Still a wake: the halts are read below.
                    fl["pending"] = None
                    fl["held"][refused] = fl["held"].get(refused, 0) + 1
                    fl["halt_due"] = refused
        trigger = (None if not cfg["enabled"] else
                   WAKE_ORDER if st["pending_order"] else
                   WAKE_BOOK if st["pending_book"] else
                   WAKE_FALLBACK if (cfg["fallback_s"] is not None
                                     and since >= cfg["fallback_s"])
                   else None)
        held_hint = None if fl is None else fl["halt_due"]
        if ((trigger is None and held_hint is None)
                or since < cfg["min_interval_s"]):
            continue                 # nothing yet, or still coalescing
        # ---- ONE WAKE, for everything that arrived since the last
        coalesced = st["pending_book"]
        st["coalesced_max"] = max(st["coalesced_max"], coalesced)
        st["pending_book"], st["pending_order"] = 0, False
        st["last_wake_t"] = now
        st["wakes"] += 1
        if fl is not None:
            fl["halt_due"] = None
        if trigger is None:
            #: a refused fill hint and nothing else: no early decision
            #: is on offer, only the halt checks below.
            trigger, ok, why = "FILL_HINT_HELD", False, held_hint
        else:
            ok, why = wake_authoritative(sess)
        if ok and st["blocked_latch"]:
            ok, why = False, "BLOCKED_UNTIL_NEXT_RECONCILIATION"
        if ok and st["early_steps"] >= cfg["max_early_steps"]:
            ok, why = False, "EARLY_STEP_CAP"
        if ok and st["public"] is None:
            ok, why = False, "NO_PUBLIC_RECORD"
        if ok:
            #: the loop body runs now. Its own `gates()` is this wake's
            #: halt check, read before anything is decided.
            st["early_steps"] += 1
            return {"kind": trigger, "decide": True,
                    "coalesced_book_updates": coalesced,
                    "n": st["early_steps"],
                    "public_record_age_s": round(
                        now - st["public_t"], 3)}
        st["skips"][why] = st["skips"].get(why, 0) + 1
        halted = wake_halted(sess)
        if halted is None or st["blocked_latch"]:
            continue
        #: HALTED. Nothing more is decided before the next
        #: reconciliation step, and if anything of ours may be resting
        #: the loop body's blocked branch cancels it NOW. `decide`
        #: False: that branch is all this wake can run.
        st["blocked_latch"] = True
        if not wake_orders_may_rest(sess):
            st["skips"]["HALTED_NOTHING_RESTING"] = st["skips"].get(
                "HALTED_NOTHING_RESTING", 0) + 1
            continue
        st["halt_wakes"] += 1
        sess._log("L5_BTC5M_WAKE", {
            "wake": WAKE_HALT, "trigger": trigger, "reason": halted,
            "held": why})
        return {"kind": WAKE_HALT, "decide": False,
                "trigger": trigger, "held": why}


def wake_log_fields(sess, wk: Any) -> Dict[str, Any]:
    """The STEP line's `wake` key. Flag off: no key, the line is built
    exactly as before."""
    st = getattr(sess, "_wake", None)
    if st is None:
        return {}
    if wk is None and st["fill"] is not None and st["fill"]["early"]:
        e = st["fill"]["early"]
        return {"wake": {"kind": "RECONCILE", "early": True,
                         "hint": list(e["why"]), "n": e["n"],
                         "hint_age_s": e["hint_age_s"],
                         "pulled_forward_s": e["pulled_forward_s"]}}
    return {"wake": {"kind": "RECONCILE"} if wk is None else dict(wk)}


def _order_stream_summary(sess) -> Dict[str, Any]:
    """The private order stream's health for the window's summary line.
    No stream bound to this session: no key."""
    try:
        b = vars(sess).get("_order_stream")
        return {} if b is None else {"private_order_stream": b.status()}
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {}


def wake_end(sess) -> None:
    """One summary per window. Flag off: nothing."""
    st = getattr(sess, "_wake", None)
    if st is None:
        return
    sess._log("L5_BTC5M_WAKE_SUMMARY", {
        "config": dict(st["cfg"]),
        "reconciliation_steps": st["cadence_steps"],
        "wakes": st["wakes"], "early_decisions": st["early_steps"],
        "halt_wakes": st["halt_wakes"],
        "book_events": st["book_events"],
        "order_events": st["order_events"],
        "max_book_events_in_one_wake": st["coalesced_max"],
        "held": dict(st["skips"]),
        **({} if st["fill"] is None else {"own_fill_wake": {
            "config": dict(st["fill"]["cfg"]),
            "early_reconciliation_steps": st["fill"]["steps"],
            "hints": dict(st["fill"]["hints"]),
            "duplicate_order_events": st["fill"]["duplicates"],
            "hints_dropped": dict(st["fill"]["held"]),
            "hints_covered_by_a_due_step": st["fill"]["superseded"],
            "pulled_forward_s": list(st["fill"]["pulled_forward_s"]),
            **({} if not st["fill"]["cfg"].get("repay") else {
                "max_owed_s": round(st["fill"]["debt_max"], 3),
                "owed_at_end_s": round(st["fill"]["debt"], 3),
                "max_wait_between_steps_s":
                    round(st["fill"]["max_wait_s"], 3)})}}),
        **_order_stream_summary(sess)})
    sess._wake = None


#: ---------------- STALE-REFUSAL RECOMPUTE (feature 2, 2026-12-15).
#: DEFAULT OFF; exact spelling ON of L5_BTC5M_STALE_REFUSAL_RECOMPUTE
#: enables it. Independent of L5_BTC5M_EVENT_WAKEUP and
#: L5_BTC5M_OWN_FILL_WAKE; meaningful only with
#: L5_BTC5M_PRESEND_BOOK_REFRESH=ON (nothing else produces the refusal).
#:
#: WHY. With the pre-send book refresh on, a post-only BUY whose own-side
#: touch moved (or that would now cross) is NOT sent: its ledger row is
#: closed CANCELLED with nothing sent (`_presend_abort`), and the order is
#: re-priced only at the NEXT step, up to one whole STEP_S later -- on
#: the very book motion that made it stale.
#:
#: WHAT IT DOES. When a step's report carries such a STALE refusal, the
#: loop body runs ONCE MORE, at once (after a short backoff), as an early
#: decision: the whole unchanged body -- `gates()` (both halts, account
#: risk, loss room), the verified authenticated quote read afresh, and
#: `Btc5mExecutor.step` with everything `_place` enforces (approval, the
#: OPEN / REPLACE / COMPLETE submission budgets, the order caps, exposure,
#: pair cost, post-only, AND the pre-send refresh itself, against the
#: recompute's own decision book). Nothing is bypassed and no price is
#: changed outside the controller's own pricing.
#:
#: BOUNDS.
#:   * COALESCED: every stale refusal in one step (both legs of a set, a
#:     sibling) makes ONE recompute.
#:   * At most MAX_PER_STEP recomputes follow one ordinary step (default 1:
#:     a stale refusal inside a recompute waits for the next step), and at
#:     most MAX_PER_WINDOW in a window (default 3).
#:   * BACKOFF before each recompute: BACKOFF_S x 2^(recomputes already
#:     taken in this window), never above STALE_RECOMPUTE_BACKOFF_MAX_S.
#:   * Never in the window's last interval (less than STEP_S before the
#:     stop, plus the backoff).
#:   * A recompute is NOT a reconciliation step and moves none: it runs
#:     inside the wait that followed the triggering step, and the next
#:     reconciliation step starts where that wait would have ended (plain
#:     loop: the same time as with the switch off). With an event wait
#:     running (EVENT WAKEUP / OWN-FILL WAKE / C6), that wait's bookkeeping
#:     for the triggering step is taken from the end of the recompute, so
#:     the next step can only be LATER. Either way a window holds at most
#:     the same number of reconciliation steps.
#:   * The public market record is NOT re-fetched: the recompute reuses
#:     the last usable record a decision read (as an EVENT WAKEUP early
#:     decision does), and is not taken when there is none.
#:
#: NO DUPLICATE ORDER. The aborted rows are terminal (CANCELLED, no venue
#: id, nothing filled), so the controller sees what really rests and the
#: coid sequence has moved: a re-proposed order has a NEW id, and a
#: replayed identical intent is still caught as DUPLICATE_INTENT. Before a
#: recompute (re-checked after the backoff) every aborted row must be
#: confirmed so, and no own open order anywhere may be UNCERTAIN, lack a
#: venue id, or have a cancel pending; the ledger must be readable and
#: unhalted; the step's gates must have passed and the executor must not
#: have reported a halt or arming refusal.
#:
#: FAIL CLOSED. A refusal that is not a stale-book refusal (an unreadable
#: refresh, an unwired reader, an unreadable decision book or price) is
#: never recomputed: if ANY refusal of the step is of that kind, nothing
#: is. Everything held is counted by name in the window summary.
#:
#: COST. Each recompute is one more loop body: one account-risk read in
#: `gates()` and, if own orders rest, the step's poll of them -- through
#: the same transport and its shared request limiter -- at most
#: MAX_PER_WINDOW times per window. Off: no state, no record, no call;
#: the loop is the original loop.
STALE_RECOMPUTE_ENV = "L5_BTC5M_STALE_REFUSAL_RECOMPUTE"
STALE_RECOMPUTE_MAX_PER_STEP_ENV = "L5_BTC5M_STALE_RECOMPUTE_MAX_PER_STEP"
STALE_RECOMPUTE_MAX_PER_WINDOW_ENV = "L5_BTC5M_STALE_RECOMPUTE_MAX_PER_WINDOW"
STALE_RECOMPUTE_BACKOFF_ENV = "L5_BTC5M_STALE_RECOMPUTE_BACKOFF_S"
STALE_RECOMPUTE_MAX_PER_STEP_DEFAULT = 1
STALE_RECOMPUTE_MAX_PER_STEP_CEILING = 2
STALE_RECOMPUTE_MAX_PER_WINDOW_DEFAULT = 3
STALE_RECOMPUTE_MAX_PER_WINDOW_CEILING = 10
STALE_RECOMPUTE_BACKOFF_DEFAULT_S = 0.25
STALE_RECOMPUTE_BACKOFF_FLOOR_S = 0.1
STALE_RECOMPUTE_BACKOFF_MAX_S = 2.0
STALE_RECOMPUTE_KIND = "STALE_REFUSAL_RECOMPUTE"
#: the pre-send refusals that mean "the book moved", and only those
STALE_RECOMPUTE_WHYS = frozenset((
    "PRESEND_TOUCH_MOVED", "PRESEND_WOULD_CROSS", "PRESEND_SIBLING_STALE",
    "OPEN_PAIR_MOVED_DURING_PREVIEW"))
STALE_RECOMPUTE_PRIMARY_WHYS = frozenset((
    "PRESEND_TOUCH_MOVED", "PRESEND_WOULD_CROSS", "OPEN_PAIR_MOVED_DURING_PREVIEW"))


def stale_recompute_on() -> bool:
    """Exact spelling ON. Anything else, or unset: nothing changes."""
    return (os.getenv(STALE_RECOMPUTE_ENV) or "").strip() == "ON"


def stale_recompute_config() -> Dict[str, Any]:
    """The bounds in force. Unreadable values keep the default; nothing can
    be configured above its ceiling or the backoff below its floor."""
    def count(env: str, dflt: int, ceil: int) -> int:
        raw = (os.getenv(env) or "").strip()
        v = int(raw) if raw.isdigit() else dflt
        return min(v, ceil)

    raw = (os.getenv(STALE_RECOMPUTE_BACKOFF_ENV) or "").strip()
    try:
        b = float(raw) if raw else STALE_RECOMPUTE_BACKOFF_DEFAULT_S
    except ValueError:
        b = STALE_RECOMPUTE_BACKOFF_DEFAULT_S
    if b != b:                                       # NaN
        b = STALE_RECOMPUTE_BACKOFF_DEFAULT_S
    b = min(STALE_RECOMPUTE_BACKOFF_MAX_S,
            max(STALE_RECOMPUTE_BACKOFF_FLOOR_S, b))
    return {"enabled": stale_recompute_on(),
            "max_per_step": count(STALE_RECOMPUTE_MAX_PER_STEP_ENV,
                                  STALE_RECOMPUTE_MAX_PER_STEP_DEFAULT,
                                  STALE_RECOMPUTE_MAX_PER_STEP_CEILING),
            "max_per_window": count(STALE_RECOMPUTE_MAX_PER_WINDOW_ENV,
                                    STALE_RECOMPUTE_MAX_PER_WINDOW_DEFAULT,
                                    STALE_RECOMPUTE_MAX_PER_WINDOW_CEILING),
            "backoff_s": b, "backoff_max_s": STALE_RECOMPUTE_BACKOFF_MAX_S}


#: ---------------- OPENING STALE FRESH RETRY (exec latency, 2026-12-16).
#: DEFAULT OFF; exact spelling ON of L5_BTC5M_OPEN_STALE_FRESH_RETRY enables
#: it. Ignored while L5_BTC5M_STALE_REFUSAL_RECOMPUTE=ON (that switch is the
#: superset and keeps its own behaviour unchanged).
#:
#: WHY. Live 2026-12-16 (17 windows): the 25-30 s openings were BOTH
#: opening legs refused PRESEND_BOOK_STALE again and again (the pair
#: pre-validate sends neither leg when either one's own-side touch moved
#: between the decision book and the pre-send read), each refusal costing a
#: whole STEP_S.
#:
#: WHAT IT DOES. It is the STALE-REFUSAL RECOMPUTE above -- the same state,
#: the same refusal rules, the same caps, the same single early loop body
#: (gates, the pre-decision account read, the verified authenticated quote
#: read afresh, `Btc5mExecutor.step`, `_place`, and the pre-send check
#: against the recompute's own decision book) -- restricted to the FLAT
#: OPENING (no inventory and no working order of ours in this market), and
#: with the blind backoff replaced by a bounded wait for the next
#: authenticated book frame: the body runs as soon as the socket's book for
#: this market changes, or after L5_BTC5M_OPEN_STALE_FRESH_WAIT_S (default
#: 0.5 s, floor 0.1, ceiling 2.0) if it does not. Nothing is sent that the
#: existing pre-send check would refuse; no price is set here.
OPEN_STALE_RETRY_ENV = "L5_BTC5M_OPEN_STALE_FRESH_RETRY"
OPEN_STALE_RETRY_WAIT_ENV = "L5_BTC5M_OPEN_STALE_FRESH_WAIT_S"
OPEN_STALE_RETRY_WAIT_DEFAULT_S = 0.5
OPEN_STALE_RETRY_WAIT_FLOOR_S = 0.1
OPEN_STALE_RETRY_WAIT_MAX_S = 2.0


def open_stale_retry_on() -> bool:
    """Exact spelling ON. Anything else, or unset: nothing changes."""
    return (os.getenv(OPEN_STALE_RETRY_ENV) or "").strip() == "ON"


def open_stale_retry_wait_s() -> float:
    raw = (os.getenv(OPEN_STALE_RETRY_WAIT_ENV) or "").strip()
    try:
        v = float(raw) if raw else OPEN_STALE_RETRY_WAIT_DEFAULT_S
    except ValueError:
        v = OPEN_STALE_RETRY_WAIT_DEFAULT_S
    if v != v:                                       # NaN
        v = OPEN_STALE_RETRY_WAIT_DEFAULT_S
    return min(OPEN_STALE_RETRY_WAIT_MAX_S,
               max(OPEN_STALE_RETRY_WAIT_FLOOR_S, v))


def open_stale_retry_not_flat(sess) -> Optional[str]:
    """Why this is not a flat opening, or None. Every doubt is a no."""
    try:
        inv = sess.ex.inventory(sess.market)
        live = sess.ex.live_orders()
        if not isinstance(inv, Mapping) or not isinstance(live, Mapping):
            return "LEDGER_UNREADABLE"
        for leg in inv.values():
            if (_dec(leg.get("qty")) or Decimal(0)) != 0:
                return "NOT_FLAT_OPENING"
        for r in live.values():
            if r.get("market") == sess.market:
                return "NOT_FLAT_OPENING"
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return "LEDGER_UNREADABLE"
    return None


def fresh_frame_wait(sess, bound_s: float) -> Tuple[float, bool]:
    """Wait until the authenticated socket's book for this market changes,
    at most `bound_s`. In-process reads only. (waited seconds, changed)."""
    seq0, t0, changed = wake_book_seq(sess), sess.clock(), False
    while True:
        left = bound_s - (sess.clock() - t0)
        if left <= 1e-9:
            break
        sess.sleep(min(WAKE_SLICE_S, left))
        seq = wake_book_seq(sess)
        if seq is not None and seq != seq0:
            changed = True
            break
    return sess.clock() - t0, changed


def stale_recompute_begin(sess) -> None:
    """Before the first step of a window. Off: nothing at all, and nothing
    is asked of `sess`."""
    if not stale_recompute_on() and open_stale_retry_on():
        sess._srr = {"cfg": dict(stale_recompute_config(), open_only=True,
                                 fresh_wait_s=open_stale_retry_wait_s()),
                     "chain": 0, "origin_prev": None, "resume_at": None,
                     "public": None, "public_t": None, "n": 0,
                     "triggers": 0, "stale_refusals": 0, "coalesced": 0,
                     "held": {}, "backoff_s": []}
        return None
    if not stale_recompute_on():
        if getattr(sess, "_srr", None) is not None:
            sess._srr = None
        return None
    sess._srr = {"cfg": stale_recompute_config(), "chain": 0,
                 "origin_prev": None, "resume_at": None, "public": None, "public_t": None,
                 "n": 0, "triggers": 0, "stale_refusals": 0,
                 "coalesced": 0, "held": {}, "backoff_s": []}
    return None


def open_redecide_take(sess, stop_at: float) -> Optional[str]:
    """OPENING PRE-SEND RE-DECIDE budget: None takes one from the window's
    existing stale-recompute cap (no cap is raised); else why not."""
    st = getattr(sess, "_srr", None)
    if st is None:
        return "NO_RECOMPUTE_STATE"
    why = None
    if st["n"] >= st["cfg"]["max_per_window"]:
        why = "WINDOW_CAP"
    elif stop_at - sess.clock() < STEP_S:
        why = "LAST_INTERVAL"
    if why is not None:
        k = "OPEN_REDECIDE_" + why
        st["held"][k] = st["held"].get(k, 0) + 1
        return why
    st["n"] += 1
    st["open_redecides"] = st.get("open_redecides", 0) + 1
    return None


def open_reject_account(sess, market: str):
    """Complete, fresh lists for the rejected-pair retry only.

    The convenience row readers can map a truncated reply to an empty
    list. A missing page is never proof that the window is flat.
    """
    if market != sess.market:
        return None
    orders, positions = sess.t.open_orders_body(), sess.t.positions_body()
    if any(not isinstance(b, Mapping) or b.get("nextCursor") not in (None, "")
           for b in (orders, positions)):
        return None
    return (MV.complete_rows(orders, ("orders", "openOrders"), need_eof=False),
            MV.complete_rows(positions, ("positions",), need_eof=True))


def open_redecide_book(sess) -> Dict[str, Any]:
    """OPENING PRE-SEND RE-DECIDE: the FULL step book the one re-decision is
    made on, built exactly as a stale recompute's decision book is.

    Authenticated socket re-read NOW (`book_depth`): prices, sizes, stream
    age, update sequence and liveness evidence are all new, verified by the
    unchanged `SAFE.verified_auth_quote` (same max stream age, same
    sequence-regression check against this session's last verified read)
    and sized by the unchanged `auth_priced_book` / `depth_for_pricing`
    (same freshness and divergence tolerances). The public record is the
    one the window's stale-recompute state already holds -- exactly the
    record a stale recompute decides on (`stale_recompute_public_book`); it
    carries the venue constraints and is never a price source here.

    Returns {"ok": True, "book": step book, "sized": {...}} or
    {"ok": False, "why": ...}. Never raises."""
    try:
        st = getattr(sess, "_srr", None)
        if st is None:
            return {"ok": False, "why": "NO_RECOMPUTE_STATE"}
        if not isinstance(st.get("public"), Mapping):
            return {"ok": False, "why": "NO_PUBLIC_RECORD"}
        public = dict(st["public"])
        depth = sess.book_depth()
        aq = cycle_auth_quote(
            depth, public=public,
            prev_book_updates=getattr(sess, "_auth_prev_updates", None))
        if not aq.get("ok"):
            return {"ok": False, "why": "AUTH_QUOTE:%s" % aq.get("reason")}
        sess._auth_prev_updates = aq.get("book_updates")
        book, sized = auth_priced_book(public, depth, aq)
        if (os.environ.get("L5_BTC5M_TAKER_OPEN") or "") == "YES":
            from src import l5_btc5m_taker_open as _TOP
            book = _TOP.with_ladder(book, depth)
        return {"ok": True, "book": step_book(book, sized),
                "sized": {"ok": sized.get("ok"),
                          "reason": sized.get("reason")},
                "book_updates": aq.get("book_updates")}
    except Exception as exc:                                   # noqa: BLE001
        return {"ok": False, "why": "READ_RAISED:%s" % type(exc).__name__}


def is_stale_recompute(wk: Any) -> bool:
    return isinstance(wk, Mapping) and wk.get("kind") == STALE_RECOMPUTE_KIND


def stale_recompute_public_book(sess, wk: Any,
                                read: Callable[[], Dict[str, Any]]
                                ) -> Dict[str, Any]:
    """The public record for this decision. Off (no state): exactly
    `wake_public_book`. On: a recompute reuses the last usable record a
    decision read; every other decision reads as before and is kept."""
    st = getattr(sess, "_srr", None)
    if st is not None and is_stale_recompute(wk):
        return dict(st["public"] or {"bid": None, "ask": None,
                                     "age_s": None,
                                     "reason": "RECOMPUTE_NO_PUBLIC_RECORD"})
    book = wake_public_book(sess, wk, read)
    if st is not None and isinstance(book, Mapping):
        if book.get("reason") is None and not book.get("closed"):
            st["public"], st["public_t"] = dict(book), sess.clock()
        elif wk is None:
            #: a reconciliation step whose read failed or found the market
            #: closed: nothing may be decided on an older record
            st["public"], st["public_t"] = None, None
    return book


def stale_refusals(rep: Any) -> List[Dict[str, Any]]:
    """The pre-send refusals in a step's report, in order."""
    if not isinstance(rep, Mapping):
        return []
    return [dict(a) for a in rep.get("presend_aborted") or ()
            if isinstance(a, Mapping)]


def stale_recompute_refusal(sess, st: Dict[str, Any], stop_at: float,
                            g: Any, rep: Any, aborts: List[Dict[str, Any]],
                            delay: float) -> Optional[str]:
    """Why no recompute may follow now, or None. Every doubt is a no."""
    cfg = st["cfg"]
    # An unstable opening must wait for an ordinary new decision. Do
    # not route the same aborted set through either immediate retry loop.
    ww = rep.get("winwin") if isinstance(rep, Mapping) else None
    rd = ww.get("open_redecide") if isinstance(ww, Mapping) else None
    if isinstance(rd, Mapping) and rd.get("why") == X.OPEN_REDECIDE_UNSTABLE:
        return X.OPEN_REDECIDE_UNSTABLE
    whys = {a.get("why") for a in aborts}
    if not whys <= STALE_RECOMPUTE_WHYS or not (
            whys & STALE_RECOMPUTE_PRIMARY_WHYS):
        return "NOT_A_STALE_BOOK_REFUSAL"
    if not (isinstance(g, Mapping) and g.get("ok")):
        return "GATES_REFUSED"
    if isinstance(rep, Mapping) and (rep.get("halted_reason")
                                     or rep.get("arming_refusal")):
        return "EXECUTOR_REFUSED"
    if st["n"] >= cfg["max_per_window"]:
        return "WINDOW_CAP"
    if st["chain"] >= cfg["max_per_step"]:
        return "STEP_CAP"
    if stop_at - sess.clock() - delay < STEP_S:
        return "LAST_INTERVAL"
    if st["public"] is None:
        return "NO_PUBLIC_RECORD"
    try:
        if sess.ex.halted_reason:
            return "LEDGER_HALTED"
        live = sess.ex.live_orders()
        rows = sess.ex.orders()
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return "LEDGER_UNREADABLE"
    if not isinstance(live, Mapping) or not isinstance(rows, Mapping):
        return "LEDGER_UNREADABLE"
    for r in live.values():
        if not isinstance(r, Mapping):
            return "LEDGER_UNREADABLE"
        if r.get("state") == X.UNCERTAIN or not r.get("venue_order_id"):
            return "ORDER_STATE_UNKNOWN"
        if r.get("cancel_requested"):
            return "CANCEL_PENDING"
    for a in aborts:
        r = rows.get(a.get("client_order_id"))
        if (not isinstance(r, Mapping) or r.get("state") != X.CANCELLED
                or r.get("venue_order_id") or not r.get("presend_abort")
                or (_dec(r.get("filled_qty")) or Decimal(0)) != 0):
            return "ABORT_NOT_CONFIRMED"
    return None


def stale_recompute_wait(sess, stop_at: float, prev: Any = None,
                         g: Any = None, rep: Any = None
                         ) -> Optional[Dict[str, Any]]:
    """Between two loop bodies. Off (no state): exactly `wake_wait`. On:
    a step whose report carries a stale pre-send refusal may be followed
    at once by ONE bounded recompute (a record with `decide` True);
    otherwise the wait is the one `wake_wait` gives."""
    st = getattr(sess, "_srr", None)
    if st is None:
        # Flag off: the original four-argument call, unchanged.
        if os.environ.get(X.CANCEL_RECONCILE_ENV) != "ON":
            return wake_wait(sess, stop_at, prev, g)
        return wake_wait(sess, stop_at, prev, g, rep)
    if not is_stale_recompute(prev):
        st["chain"], st["origin_prev"], st["resume_at"] = 0, prev, None
    aborts = stale_refusals(rep)
    if aborts:
        st["triggers"] += 1
        st["stale_refusals"] += len(aborts)
        st["coalesced"] += len(aborts) - 1
        cfg = st["cfg"]
        delay = min(cfg["backoff_max_s"], cfg["backoff_s"] * (2 ** st["n"]))
        _open = bool(cfg.get("open_only"))
        _fresh = None
        if _open:
            #: OPENING STALE FRESH RETRY: flat opening only; the wait is
            #: bounded by `fresh_wait_s` (the worst case for LAST_INTERVAL)
            delay = cfg["fresh_wait_s"]
        why = (open_stale_retry_not_flat(sess) if _open else None) or \
            stale_recompute_refusal(sess, st, stop_at, g, rep, aborts, delay)
        if why is None:
            if st["chain"] == 0 and getattr(sess, "_wake", None) is None \
                    and not LAT.event_loop_on():
                #: where the triggering step's own wait would have ended:
                #: the recompute happens INSIDE that wait, which keeps its
                #: end (the reconciliation cadence is unchanged)
                st["resume_at"] = sess.clock() + step_wait_s(sess)
            if _open:
                delay, _fresh = fresh_frame_wait(sess, delay)
            else:
                sess.sleep(delay)
            #: the ledger may not have changed underneath while waiting
            why = stale_recompute_refusal(sess, st, stop_at, g, rep, aborts,
                                          0.0)
            if why is None and _open:
                why = open_stale_retry_not_flat(sess)
        if why is None:
            st["chain"] += 1
            st["n"] += 1
            st["backoff_s"].append(round(delay, 3))
            return {"kind": STALE_RECOMPUTE_KIND, "decide": True,
                    "n": st["n"], "chain": st["chain"],
                    "coalesced_refusals": len(aborts),
                    "refused": sorted({str(a.get("why")) for a in aborts}),
                    "client_order_ids": [a.get("client_order_id")
                                         for a in aborts],
                    "backoff_s": round(delay, 3),
                    **({"open_fresh_retry": True, "fresh_frame": _fresh}
                       if _open else {}),
                    "public_record_age_s": round(
                        sess.clock() - st["public_t"], 3)}
        st["held"][why] = st["held"].get(why, 0) + 1
    if not is_stale_recompute(prev):
        # Flag off: the original four-argument call, unchanged.
        if os.environ.get(X.CANCEL_RECONCILE_ENV) != "ON":
            return wake_wait(sess, stop_at, prev, g)
        return wake_wait(sess, stop_at, prev, g, rep)
    #: after a recompute: the wait the step that started this chain would
    #: have had. A recompute is never a reconciliation step and moves none
    #: earlier. Plain loop: the original wait's end, kept. With an event
    #: wait running (EVENT WAKEUP / OWN-FILL WAKE / C6), its own bookkeeping
    #: for that step, taken from now (the next step can only be later).
    if st["resume_at"] is not None:
        sess.sleep(max(0.0, min(st["resume_at"], stop_at) - sess.clock()))
        st["resume_at"] = None
        return None
    return wake_wait(sess, stop_at, st["origin_prev"], g)


def _limiter_counts(sess) -> Optional[Dict[str, float]]:
    try:
        lim = vars(sess.t).get("limiter")
        return {"requests": float(lim.counts["requests"]),
                "throttled_waits": float(lim.counts["throttled_waits"]),
                "wait_s": float(lim.total_wait_s)}
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None


def preflight_timing_begin(sess) -> Dict[str, Any]:
    return {"t": sess.clock(), "lim": _limiter_counts(sess)}


def preflight_timing_end(sess, t0: Mapping[str, Any], ws: Any
                         ) -> Dict[str, Any]:
    """LATENCY DETAIL: the START line's `preflight_timing`. Log only."""
    now = sess.clock()
    out: Dict[str, Any] = {
        "began_t_in_window_s": round(t0["t"] - ws.timestamp(), 3),
        "ended_t_in_window_s": round(now - ws.timestamp(), 3),
        "duration_s": round(now - t0["t"], 3), "limiter": None}
    a, b = t0.get("lim"), _limiter_counts(sess)
    if a is not None and b is not None:
        out["limiter"] = {"requests": int(b["requests"] - a["requests"]),
                          "throttled_waits": int(b["throttled_waits"]
                                                 - a["throttled_waits"]),
                          "wait_s": round(b["wait_s"] - a["wait_s"], 3)}
    return out


def window_book_timing(sess) -> Dict[str, Any]:
    """`AuthBook.window_report` timing values for the session's market.
    In-memory read; never raises."""
    try:
        bk = vars(sess.t).get("ws_book")
        rep = bk.window_report(sess.market)
        return {"read": True, **{k: rep.get(k) for k in (
            "first_book_offset_s", "state_first_seen_offset_s",
            "first_trade_offset_s", "subscribed_before_open",
            "pre_book_frames", "book_resubscribes")}}
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"read": False, "reason": type(exc).__name__}


def stale_recompute_log_fields(sess, wk: Any) -> Dict[str, Any]:
    """The STEP line's `stale_recompute` key: only on a recompute."""
    if getattr(sess, "_srr", None) is None or not is_stale_recompute(wk):
        return {}
    return {"stale_recompute": dict(wk)}


def stale_recompute_end(sess) -> None:
    """One summary per window. Off: nothing."""
    st = getattr(sess, "_srr", None)
    if st is None:
        return
    sess._log("L5_BTC5M_STALE_RECOMPUTE_SUMMARY", {
        "config": dict(st["cfg"]), "recomputes": st["n"],
        "steps_with_stale_refusals": st["triggers"],
        "stale_refusals": st["stale_refusals"],
        "refusals_coalesced": st["coalesced"],
        "held": dict(st["held"]), "backoff_s": list(st["backoff_s"]),
        **({"open_redecides": st["open_redecides"]}
           if "open_redecides" in st else {})})
    sess._srr = None


#: ---------------- OWN-FILL WAKE, SHADOW COUNTERFACTUAL: REPAY ON vs OFF.
#: Runs ONLY while L5_BTC5M_PRIVATE_ORDER_STREAM_SHADOW=ON, in the loop that
#: is also the disarmed / resident loop. It sends nothing and reads nothing
#: from the venue: it looks at the public trade prints the authenticated
#: market-data socket ALREADY holds, and once per finished window logs one
#: L5_BTC5M_OWN_FILL_SHADOW line.
#:
#: WHAT IS REAL AND WHAT IS NOT IN THAT LINE.
#:   * MEASURED: the prints (price, the venue's trade time, our receipt
#:     time, the authenticated top of book at receipt), so the print lag
#:     and the print price convention; the round trip of whatever signed
#:     GETs this process made anyway.
#:   * HYPOTHETICAL: the orders. A disarmed lane has none, so the replay
#:     pretends ONE maker order rests on each side at the touch (UP at the
#:     bid, DOWN at 1 - ask), re-priced at each step. That is the densest
#:     hint stream a quoting lane could see from these prints.
#:   * SIMULATED: the schedule. The SAME `wake_wait` the trading loop runs
#:     is driven on a virtual clock over those prints, three times: flags
#:     off, own-fill wake, own-fill wake with REPAY. Steps take no time
#:     unless the process's token bucket (same rate and burst, a private
#:     copy) makes a would-be read wait.
#: No order exists, so `would_be_*` are counts of what a step WOULD have
#: asked the venue for, never of anything asked.
OWN_FILL_SHADOW_KIND = "L5_BTC5M_OWN_FILL_SHADOW"
SHADOW_ARMS = (("OFF", False, False), ("WAKE", True, False),
               ("WAKE_REPAY", True, True))
#: prints kept for one window, and how far back the replay's feed looks
SHADOW_PRINTS_MAX = 30000
_SHADOW_TAIL_S = 2.0
#: the rolling span the would-be signed reads are counted over
SHADOW_ROLLING_S = 10.0
#: a print this far outside the touch still counts as at the touch
SHADOW_PX_TOL = Decimal("0.02")


class _ShadowLedger:
    """The hypothetical orders. Nothing here is a ledger of ours."""
    halted_reason = None

    def __init__(self) -> None:
        self.rows: Dict[str, Dict[str, Any]] = {}
        self.n = 0

    def live_orders(self) -> Dict[str, Dict[str, Any]]:
        return dict(self.rows)

    def owns_venue_order_id(self, vid: Any) -> bool:
        return False


class _ShadowFeed:
    """The recorded prints as the feed would have held them at a virtual
    time. `rows`: [(receipt t, price, bid, ask)], oldest first."""

    def __init__(self, clock: Callable[[], float], rows: List[tuple]):
        import bisect
        self._bisect = bisect.bisect_right
        self.clock, self.rows = clock, rows
        self.ts = [r[0] for r in rows]
        self.connected, self.connects = True, 1

    def _n(self) -> int:
        return self._bisect(self.ts, self.clock())

    def trades(self, slug: str) -> List[dict]:
        n = self._n()
        lo = self._bisect(self.ts, self.clock() - _SHADOW_TAIL_S)
        lo = max(lo, n - OWN_FILL_PRINT_BUFFER + 1, 0)
        return [{"t": r[0], "px": r[1]} for r in self.rows[lo:n]]

    def snapshot(self, slug: str) -> Optional[Dict[str, Any]]:
        n = self._n()
        if not n:
            return None
        return {"bid": self.rows[n - 1][2], "ask": self.rows[n - 1][3],
                "book_updates": n, "bid_shares": None, "ask_shares": None}


class _ShadowSession:
    """What `wake_wait` asks of a session, on a virtual clock."""

    def __init__(self, market: str, t0: float, rows: List[tuple]) -> None:
        import types
        self.market, self.now = market, float(t0)
        self.ex = _ShadowLedger()
        self.t = types.SimpleNamespace(ws_book=_ShadowFeed(self.clock, rows))
        self._wake: Any = None

    def clock(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.now += float(s) if s > 0 else 1e-3

    def halt_fn(self) -> Dict[str, Any]:
        return {"ok": True}

    def _log(self, kind: str, doc: Mapping[str, Any]) -> None:
        return None


def _shadow_requote(sess: _ShadowSession) -> Tuple[int, int]:
    """Re-price the hypothetical orders to the touch. (placed, replaced)."""
    snap = sess.t.ws_book.snapshot(sess.market) or {}
    bid, ask = _dec(snap.get("bid")), _dec(snap.get("ask"))
    want = ((C.UP, bid), (C.DOWN, None if ask is None else Decimal(1) - ask))
    rows, placed, replaced = sess.ex.rows, 0, 0
    for side, price in want:
        if price is None or not (Decimal(0) < price < Decimal(1)):
            continue
        key = next((c for c, r in rows.items() if r["side"] == side), None)
        if key is not None and rows[key]["price"] == price:
            continue
        if key is not None:
            del rows[key]
            replaced += 1
        sess.ex.n += 1
        coid = "shadow-%d" % sess.ex.n
        rows[coid] = {"market": sess.market, "side": side, "price": price,
                      "state": "HYPOTHETICAL", "venue_order_id": coid,
                      "cancel_requested": False}
        placed += 1
    return placed, replaced


def own_fill_shadow_replay(rows: List[tuple], ws_t: float, *,
                           wake: bool, repay: bool,
                           max_early: int = OWN_FILL_MAX_STEPS_DEFAULT,
                           market: str = "shadow",
                           rps: Optional[float] = None,
                           burst: Optional[float] = None,
                           detail: bool = False) -> Dict[str, Any]:
    """ONE window's schedule over recorded prints, by the real `wake_wait`
    on a virtual clock. `rows`: [(receipt t, price, bid, ask)] oldest
    first. Sends nothing; touches no environment variable and no ledger.

    Every would-be call goes through a PRIVATE token bucket built like the
    process's (`rps`, `burst`: the shared limiter's unless given), on the
    virtual clock, so the count of would-be signed reads in any rolling
    span is the count the real door would have let through."""
    from src import l5_pmus_transport as T
    sess = _ShadowSession(market, ws_t, rows)
    #: the same two settings `T.shared_limiter` reads; the process's own
    #: limiter is neither created nor touched here
    lim = T.RateLimiter(
        rps=float(os.getenv("PMUS_RPS", "1.5")) if rps is None else rps,
        burst=float(os.getenv("PMUS_BURST", "4")) if burst is None
        else burst, now_fn=sess.clock, sleep_fn=sess.sleep)
    stop_at = ws_t + WINDOW_S - CANCEL_LEAD_S
    if wake:
        cfg: Dict[str, Any] = {
            "enabled": True, "min_gap_s": OWN_FILL_MIN_GAP_S,
            "max_early_steps": min(int(max_early), WAKE_MAX_EARLY_CEILING)}
        if repay:
            cfg.update(repay=True, repay_s_per_step=OWN_FILL_REPAY_S,
                       max_owed_s=OWN_FILL_MAX_DEBT_S)
        sess._wake = _wake_state(
            sess, own_fill_state(sess, cfg),
            #: EVENT WAKEUP is not part of this comparison
            dict(wake_config(), enabled=False, fallback_s=None))
    steps: List[float] = []
    read_t: List[float] = []
    early = submits = cancels = other_wakes = 0
    fl = None if sess._wake is None else sess._wake["fill"]
    while sess.clock() < stop_at:
        steps.append(sess.clock())
        if fl is not None and fl["early"] is not None:
            early += 1
        # ---- what the step WOULD ask the venue for. Nothing is asked.
        for _ in range(len(sess.ex.rows)):        # the poll: one per order
            lim.before(write=False)
            read_t.append(sess.clock())
        placed, replaced = _shadow_requote(sess)
        for _ in range(replaced):
            lim.before(write=True)
            cancels += 1
        for _ in range(placed):
            for _r in range(2):                   # open orders, positions
                lim.before(write=False)
                read_t.append(sess.clock())
            lim.before(write=True)
            submits += 1
        wk = wake_wait(sess, stop_at, None, {"ok": True})
        while wk is not None and sess.clock() < stop_at:
            #: a wake that is not a step (a halt found by a dropped hint).
            #: The blocked branch would run; no step, no decision.
            other_wakes += 1
            wk = wake_wait(sess, stop_at, wk, {"ok": False})
    gaps = [b - a for a, b in zip(steps, steps[1:])]
    worst_reads, lo = 0, 0
    for hi, t in enumerate(read_t):
        while read_t[lo] < t - SHADOW_ROLLING_S:
            lo += 1
        worst_reads = max(worst_reads, hi - lo + 1)
    allowed = lim.burst + lim.rps * SHADOW_ROLLING_S
    out: Dict[str, Any] = {
        "steps": len(steps), "early_steps": early,
        "would_be_signed_reads": len(read_t),
        "would_be_submits": submits, "would_be_cancels": cancels,
        "worst_gap_between_steps_s": round(max(gaps), 3) if gaps else None,
        "would_be_signed_reads_in_any_%ds" % int(SHADOW_ROLLING_S):
            worst_reads,
        "rolling_read_limit_in_%ds" % int(SHADOW_ROLLING_S):
            round(allowed, 2),
        "within_rolling_read_limit": worst_reads <= allowed + 1e-9,
        "limiter_waits": lim.counts["throttled_waits"],
        "limiter_wait_s": round(lim.total_wait_s, 3),
        "wakes_that_were_not_steps": other_wakes}
    if fl is not None:
        out.update(
            hints=dict(fl["hints"]), hints_dropped=dict(fl["held"]),
            hints_covered_by_a_due_step=fl["superseded"],
            max_owed_s=round(fl["debt_max"], 3),
            owed_at_end_s=round(fl["debt"], 3))
    if detail:
        out["step_times_s"] = [round(t - ws_t, 3) for t in steps]
    return out


def print_convention(rows: List[tuple]) -> Dict[str, Any]:
    """Are public prints priced on the UP leg whatever side traded?

    For each print with a two-sided authenticated top of book at receipt:
    is its price at that book (bid - tol .. ask + tol), or at the MIRRORED
    book (1 - ask - tol .. 1 - bid + tol), which is where a print quoted
    on the DOWN leg would sit? Prints taken while the two ranges overlap
    (a book near 0.50) cannot tell and are counted apart. MEASURED."""
    c = {"at_up_leg_book": 0, "at_mirrored_book": 0, "at_neither": 0,
         "ambiguous_book_near_half": 0, "no_two_sided_book": 0}
    one = Decimal(1)
    for _t, px, bid, ask in rows:
        px, bid, ask = _dec(px), _dec(bid), _dec(ask)
        if px is None or bid is None or ask is None or bid > ask:
            c["no_two_sided_book"] += 1
            continue
        lo, hi = bid - SHADOW_PX_TOL, ask + SHADOW_PX_TOL
        mlo, mhi = one - ask - SHADOW_PX_TOL, one - bid + SHADOW_PX_TOL
        if lo <= mhi and mlo <= hi:
            c["ambiguous_book_near_half"] += 1
        elif lo <= px <= hi:
            c["at_up_leg_book"] += 1
        elif mlo <= px <= mhi:
            c["at_mirrored_book"] += 1
        else:
            c["at_neither"] += 1
    told = c["at_up_leg_book"] + c["at_mirrored_book"] + c["at_neither"]
    reads = ("NOT_OBSERVED" if told < 20 else
             "UP_LEG_ONLY" if c["at_up_leg_book"] >= 0.98 * told
             and c["at_mirrored_book"] == 0 else
             "MIXED_OR_DOWN_LEG")
    return dict(c, prints_that_can_tell=told, reads_as=reads, note=(
        "UP_LEG_ONLY is what the hint rule assumes (a DOWN order at q is "
        "hinted by a print at or above 1 - q). MIXED_OR_DOWN_LEG means "
        "some prints sit at the mirrored price: the DOWN rule would then "
        "miss or misread them. It says nothing about whether OUR fills "
        "are printed at all: that needs an order of ours to fill."))


class RequestRtt:
    """Round trips of the signed calls this process ALREADY makes, as the
    transport's one door reports them. Adds no call. Thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by: Dict[str, List[float]] = {}
        self._failed: Dict[str, int] = {}

    @staticmethod
    def shape(method: str, path: str) -> str:
        """`GET /v1/order/*`: any path part holding a digit (an id, a
        market) is replaced; the query string is dropped."""
        parts = []
        for seg in str(path).split("?", 1)[0].split("/"):
            keep = seg in ("v1", "v2") or not any(ch.isdigit() for ch in seg)
            parts.append(seg if keep else "*")
        return "%s %s" % (method, "/".join(parts)[:80])

    def note(self, method: str, path: str, seconds: float, ok: bool) -> None:
        key = self.shape(method, path)
        with self._lock:
            if key not in self._by and len(self._by) >= 24:
                return
            xs = self._by.setdefault(key, [])
            xs.append(float(seconds))
            del xs[:-500]
            if not ok:
                self._failed[key] = self._failed.get(key, 0) + 1

    def report(self) -> Dict[str, Any]:
        with self._lock:
            by = {k: dict(OSTREAM.series_stats(v),
                          failed=self._failed.get(k, 0))
                  for k, v in self._by.items()}
        return {"label": "MEASURED", "by_call": by,
                "calls_measured": sum(v["n"] for v in by.values()),
                "note": ("wire time of signed calls this process made "
                         "anyway (after the token bucket, send to parsed "
                         "answer, local monotonic clock). No call is added "
                         "to measure it. A disarmed resident loop makes "
                         "signed GETs only at boot (settlement recovery, "
                         "when something is pending): calls_measured 0 "
                         "means it made none, not that they were fast.")}


REQUEST_RTT = RequestRtt()


class ShadowWindows:
    """Collects one window's prints from the feed, loop thread only."""

    def __init__(self) -> None:
        self.ws: Optional[int] = None
        self.rows: List[tuple] = []
        self.mark: Tuple[Optional[float], int] = (None, 0)
        self.lost = 0
        self.first_seen_t: Optional[float] = None
        self.windows = 0

    def collect(self, auth_book: Any, slug: str, now: float) -> None:
        got = auth_book.trades(slug) or ()
        prints = sorted(
            (float(r["t"]), r.get("px"), r.get("bid_at_trade"),
             r.get("ask_at_trade"), r.get("trade_time"))
            for r in got if isinstance(r, Mapping)
            and r.get("t") is not None)
        if self.first_seen_t is None:
            self.first_seen_t = now
        if not prints:
            return
        mt, mn = self.mark
        if mt is None:
            fresh = prints
        else:
            at_mark = [x for x in prints if x[0] == mt]
            fresh = at_mark[mn:] + [x for x in prints if x[0] > mt]
            if len(prints) >= OWN_FILL_PRINT_BUFFER and prints[0][0] > mt:
                self.lost += 1            # the buffer rolled past our mark
        hi = prints[-1][0]
        self.mark = (hi, sum(1 for x in prints if x[0] == hi))
        room = SHADOW_PRINTS_MAX - len(self.rows)
        self.rows.extend(fresh[:max(0, room)])


SHADOW_WINDOWS = ShadowWindows()


def own_fill_shadow_report(state: ShadowWindows, slug: str
                           ) -> Dict[str, Any]:
    """The line for one finished window. Pure: no clock, no venue."""
    ws = float(state.ws or 0)
    rows = [r for r in state.rows if ws <= r[0] < ws + WINDOW_S]
    lags = []
    for r in rows:
        src = OSTREAM.parse_venue_ts(r[4])
        if src is not None:
            lags.append(r[0] - src)
    replay_rows = [(r[0], _dec(r[1]), r[2], r[3]) for r in rows
                   if _dec(r[1]) is not None]
    cap = own_fill_config()["max_early_steps"]
    arms = {name: own_fill_shadow_replay(replay_rows, ws, wake=w, repay=rp,
                                         max_early=cap, market=slug)
            for name, w, rp in SHADOW_ARMS}
    off, base, on = (arms[n] for n, _w, _r in SHADOW_ARMS)
    return {
        "market": slug, "prints": len(rows),
        "prints_lost_from_the_feed_buffer": state.lost,
        "collected_from_window_start": bool(
            state.first_seen_t is not None
            and state.first_seen_t <= ws + 2 * RESIDENT_POLL_S),
        "print_venue_time_to_receipt_s": dict(
            OSTREAM.series_stats(lags), label="MEASURED",
            unstamped=len(rows) - len(lags),
            note="our receipt minus the venue's trade time: includes the "
                 "unmeasured offset between the two clocks"),
        "print_convention": dict(print_convention(
            [r[:4] for r in rows]), label="MEASURED"),
        "schedule": dict(arms, label=(
            "SIMULATED schedule (the real wait logic on a virtual clock) "
            "over MEASURED print times with HYPOTHETICAL orders at the "
            "touch. would_be_* are not calls: nothing was sent.")),
        "repay_vs_no_repay": {
            "steps": [base["steps"], on["steps"]],
            "steps_with_flags_off": off["steps"],
            "worst_gap_between_steps_s": [
                base["worst_gap_between_steps_s"],
                on["worst_gap_between_steps_s"]],
            "would_be_signed_reads": [base["would_be_signed_reads"],
                                      on["would_be_signed_reads"]],
            "would_be_submits": [base["would_be_submits"],
                                 on["would_be_submits"]],
            "no_arm_has_more_steps_than_flags_off": (
                base["steps"] <= off["steps"]
                and on["steps"] <= off["steps"]),
            "every_arm_within_rolling_read_limit": all(
                a["within_rolling_read_limit"] for a in arms.values()),
            "order": "[own-fill wake, own-fill wake + REPAY]"},
        "submission_budget": submission_budget(),
        "operator_halt_set_in_this_process": AUTH.operator_halt_engaged(),
        "signed_call_rtt": REQUEST_RTT.report(),
        "labels": ("SHADOW. No order exists and none was sent. Real "
                   "submissions are bounded by the owner's per-class "
                   "budgets (claimed before every POST) and real signed "
                   "reads by the process's token bucket, whatever the "
                   "step count; would_be_submits is compared with "
                   "neither here because nothing is claimed in shadow.")}


def own_fill_shadow_tick(auth_book: Any, now: Optional[float] = None,
                         state: Optional[ShadowWindows] = None
                         ) -> Optional[Dict[str, Any]]:
    """ONCE PER LOOP ITERATION, next to `OSTREAM.tick()`. Not in SHADOW
    mode, or no feed: nothing at all. Otherwise it folds the prints the
    feed already holds and, when a window has ended, emits that window's
    line. Sends nothing; never raises (except KeyboardInterrupt /
    SystemExit)."""
    try:
        b = OSTREAM.ACTIVE
        if (b is None or b.mode != OSTREAM.MODE_SHADOW
                or auth_book is None):
            return None
        state = SHADOW_WINDOWS if state is None else state
        now = time.time() if now is None else float(now)
        ws = int(now // WINDOW_S * WINDOW_S)
        doc = None
        if state.ws is not None and ws != state.ws:
            prev = slug_for_start(int(state.ws))
            state.collect(auth_book, prev, now)      # its last prints
            doc = own_fill_shadow_report(state, prev)
            state.windows += 1
            doc["window_n"] = state.windows
            emit(OWN_FILL_SHADOW_KIND, doc)
        if ws != state.ws:
            state.ws, state.rows, state.mark = ws, [], (None, 0)
            state.lost, state.first_seen_t = 0, None
        state.collect(auth_book, slug_for_start(ws), now)
        return doc
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        try:
            emit(OWN_FILL_SHADOW_KIND, {"error": type(exc).__name__})
        except Exception:                                      # noqa: BLE001
            pass
        return None


class Session:
    """One window. Every collaborator is injectable; nothing is global."""

    def __init__(self, *, market: str, executor: "X.Btc5mExecutor",
                 transport: Any, root: str,
                 book_fn: Callable[[str], Mapping[str, Any]],
                 p_fn: Callable[[str, float, float], Mapping[str, Any]],
                 risk_fn: Callable[[dt.datetime, Decimal], Mapping[str, Any]],
                 halt_fn: Callable[[], Mapping[str, Any]],
                 clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep,
                 armed_fn: Optional[Callable[[], bool]] = None,
                 arm_fn: Optional[Callable[[Any], Any]] = None,
                 bounds_fn: Optional[Callable[[str], Any]] = None,
                 max_windows: int = 1,
                 settle_wait_s: float = SETTLE_WAIT_S) -> None:
        #: HOW LONG CLOSING MAY WAIT FOR THE VENUE.
        #:
        #: The bounded campaign keeps the original 1800s: it trades a
        #: fixed list and has nothing to miss by waiting. PERSISTENT
        #: rollover passes 0, because `one_window` was SYNCHRONOUS
        #: THROUGH SETTLEMENT and that made the loop unable to advance
        #: while a prior window waited -- observed 2026-11-16: four lanes
        #: entered 1520z, closed clean, and then sat in this poll for the
        #: rest of a 23-minute run, completing 4 of 16 windows. Windows
        #: are 5 minutes apart and this wait was bounded at 30, so any
        #: settlement slower than the gap silently skipped windows.
        #:
        #: At 0 the window closes and the market stays PENDING; the loop
        #: reconciles it out of band. Its cost stays reserved until the
        #: venue settles it, so advancing never frees risk.
        self.settle_wait_s = float(settle_wait_s)
        self.market, self.ex, self.t = market, executor, transport
        self.root = root
        self.book_fn, self.p_fn = book_fn, p_fn
        self.risk_fn, self.halt_fn = risk_fn, halt_fn
        self.clock, self.sleep = clock, sleep
        self.armed_fn = armed_fn
        #: WHO MAY ARM THE TRANSPORT: `arm_through_boundary`, i.e. only
        #: through `l5_live_authorization.authorize_arming`, the one shared
        #: boundary every arming path in src/ uses (three guard tests pin
        #: it). `arm_fn` exists so a test can substitute the venue double's
        #: own arm; production never passes one.
        self.arm_fn = arm_fn if arm_fn is not None else (
            lambda t: arm_through_boundary(self))
        self.bounds_fn = bounds_fn or venue_window_bounds
        #: how many windows the OWNER's approval enumerates. It is passed
        #: to `authorize_arming` so the boundary checks this session against
        #: the figure the owner actually wrote, not a hardcoded 1. It
        #: authorizes nothing by itself.
        self.max_windows = int(max_windows or 1)
        self.last_preflight: Any = None
        self.events: List[Dict[str, Any]] = []
        self.would_submit = 0
        #: optional READ-ONLY venue settle-price check after close
        #: (src/l5_btc5m_settle_recon.py). Never affects accounting.
        self.settle_recon_fn: Optional[Callable[[str], Any]] = None

    def _settle_recon(self) -> Optional[Dict[str, Any]]:
        if self.settle_recon_fn is None:
            return None
        try:
            return dict(self.settle_recon_fn(self.market))
        except BaseException as e:                             # noqa: BLE001
            rec = {"market": self.market, "status": "UNREADABLE",
                   "agree": None, "settlement_verification": "UNVERIFIED",
                   "error": type(e).__name__}
            self._log("L5_BTC5M_SETTLE_RECON_UNVERIFIED", rec)
            return rec

    def _now(self) -> dt.datetime:
        return dt.datetime.fromtimestamp(self.clock(), UTC)

    def _log(self, kind: str, doc: Mapping[str, Any]) -> None:
        rec = dict(doc, market=self.market, utc=self._now().isoformat())
        if kind == "L5_BTC5M_STEP" and X.submit_evidence_log_on():
            #: LOG-LOSS DETECTION (logging only): a per-process monotonic
            #: STEP number, and the executor step id the submit-evidence
            #: lines of this step carry. A gap within one proc = lost line.
            try:
                rec.update(step_seq=next_step_log_seq(),
                           step_id=getattr(self.ex, "_step_id", None),
                           proc=X.EVIDENCE_PROC)
            except Exception:                                  # noqa: BLE001
                pass
        self.events.append(dict(rec, kind=kind))
        emit(kind, rec)

    def marker(self) -> str:
        return os.path.join(self.root, SESSION_DIR, "%s.done" % self.market)

    def _own_unaccounted(self) -> Decimal:
        """This strategy's settled result today, losses only. The BTC15m
        ledger books BTC5m results only if it ever adopted the position, so
        none of this is assumed to be inside its figure already."""
        got = self.ex.day_settled_pnl(self._now())
        if got is None:
            raise ValueError("own settled result unreadable")
        #: the same rows, by market, so `account_risk` can leave out a
        #: market the account service has already booked. If the breakdown
        #: cannot be read the total alone is passed and all of it is added.
        by = getattr(self.ex, "day_settled_by_market", None)
        by = by(self._now()) if callable(by) else None
        if isinstance(by, Mapping) and sum(by.values(), D(0)) == got:
            #: the WHOLE settled history too, for the lifetime figure. A
            #: history that cannot be read refuses: it is the only record
            #: of what this lane lost on earlier days.
            hist = getattr(self.ex, "settled_history", None)
            hist = hist() if callable(hist) else None
            if hist is None:
                raise ValueError("own settled history unreadable")
            #: what the durable ledger still has to settle; unreadable is
            #: None, which excuses nothing in the completeness check
            pend = getattr(self.ex, "pending_settlement", None)
            try:
                pend = pend() if callable(pend) else None
            except Exception:                              # noqa: BLE001
                pend = None
            return OwnSettled.of(by, hist, pending=pend)
        return min(D(0), got)

    def _late_fee_recheck(self, refusal: Mapping[str, Any]
                          ) -> Optional[Tuple[Any, Dict[str, Any]]]:
        """After a CAMPAIGN_LEDGER_NOT_RECONCILED refusal: have the executor
        read back the orders of each market that DIFFERS
        (`Btc5mExecutor.reconcile_settled_fees`: order reads by exact id,
        nothing submitted or cancelled), ONCE per market in this session.
        (own, verdict) of a second ask when a figure moved; None when
        nothing did, so the refusal stands exactly as it was. Never
        raises."""
        fn = getattr(self.ex, "reconcile_settled_fees", None)
        rec = refusal.get("campaign_reconciliation")
        failed = rec.get("failed") if isinstance(rec, Mapping) else None
        if not callable(fn) or not isinstance(failed, Mapping):
            return None
        tried = self.__dict__.setdefault("_late_fee_tried", set())
        want = sorted(str(m) for m, why in failed.items()
                      if str(why).startswith("DIFFERS:")
                      and str(m) not in tried)
        if not want:
            return None
        tried.update(want)
        try:
            got = fn(want)
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            got = {"ok": False, "error": type(exc).__name__}
        self._log("L5_BTC5M_LATE_FEE_RECONCILIATION",
                  dict(got, asked=want) if isinstance(got, Mapping)
                  else {"ok": False, "asked": want})
        if not isinstance(got, Mapping) or not got.get("ok") \
                or not got.get("changed"):
            return None
        try:
            own = self._own_unaccounted()
        except ValueError:
            return None
        return own, self.risk_fn(self._now(), own)

    def _overlap_refusal(self, pending: List[str]) -> Optional[Dict[str, Any]]:
        """Why an unsettled earlier window forbids trading this one, or None.
        See CAMPAIGN_OVERLAP_ENV. A market verified once in this window is
        not read again; anything unreadable is a refusal."""
        cap = max_unsettled_windows()
        if len(pending) > cap:
            return {"reason": "CAMPAIGN_TOO_MANY_UNSETTLED_WINDOWS",
                    "max_unsettled_windows": cap}
        if cap > 1:
            why = Session._pending_consec_refusal(self, pending)
            if why:
                return why
        for m in pending:
            why = Session._verify_unsettled(self, m)
            if why:
                return why
        return None

    def _pending_consec_refusal(self, pending: List[str]
                                ) -> Optional[Dict[str, Any]]:
        """With more than one window unsettled, could their results, all
        losing, complete the campaign's consecutive-loss stop before this
        window's own result? The stop is judged on SETTLED windows, so
        without this two unsettled losses would let a third (this window)
        be opened past it. Counts settled trailing run + every unsettled
        window whose worst case reaches the per-window threshold, and
        refuses when that already equals K (the window traded now could
        then be loss K+1). Anything unreadable refuses."""
        doc = X.campaign_loss_halt_doc()
        stop = X.consecutive_stop_params(doc)
        if stop is None:
            return None
        if stop == "UNREADABLE":
            return {"reason": "CAMPAIGN_PENDING_CONSEC_UNREADABLE"}
        k, usd = stop
        try:
            v = X.campaign_loss_verdict(doc, self.ex.settled_history(),
                                        self._now())
            if not v.get("ok"):
                #: the executor refuses every submission on this anyway
                return {"reason": "CAMPAIGN_PENDING_CONSEC_UNREADABLE",
                        "verdict": v.get("reason")}
            run = int(v["consecutive_losses_now"])
            could = 0
            #: the stop is judged net of fees, so the worst case is too
            paid = getattr(self.ex, "fees_outside_cost", None)
            for m in pending:
                legs = self.ex.inventory(m)
                w = (legs[C.UP]["cost"] + legs[C.DOWN]["cost"]
                     + (paid(m) if callable(paid) else D(0))
                     - min(legs[C.UP]["qty"], legs[C.DOWN]["qty"]))
                if w >= usd:
                    could += 1
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return {"reason": "CAMPAIGN_PENDING_CONSEC_UNREADABLE",
                    "error": type(exc).__name__}
        if run + could >= k:
            return {"reason": "CAMPAIGN_PENDING_COULD_COMPLETE_LOSS_STOP",
                    "settled_run": run, "pending_could_lose": could,
                    "stop_consecutive_losses": k}
        return None

    def _verify_unsettled(self, m: str) -> Optional[Dict[str, Any]]:
        """The per-market verification of one earlier unsettled window."""
        seen = getattr(self, "_overlap_verified", None)
        if seen is None:
            seen = self._overlap_verified = set()
        if m in seen:
            return None
        try:
            if any(str(r.get("market")) == m
                   for r in self.ex.live_orders().values()):
                return {"reason": "CAMPAIGN_PREVIOUS_WINDOW_HAS_OPEN_ORDERS"}
            legs = self.ex.inventory(m)
            body = _prev_window_read(self, "positions",
                                     self.t.positions_body)
            listed = MV.complete_rows(body, ("positions",), need_eof=True)
            if listed is None:
                #: a partial or unrecognised list says nothing about this
                #: market, and nothing weaker is used in its place
                return {"reason": "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE",
                        "positions": "INCOMPLETE"}
            rows = [r for r in listed
                    if MV.stated(r, MV.MARKET_KEYS) == m]
            if len(rows) == 1:
                up = _dec(rows[0].get("qtyBoughtDecimal"))
                dn = _dec(rows[0].get("qtySoldDecimal"))
                if up is None or dn is None:
                    return {"reason":
                            "CAMPAIGN_PREVIOUS_WINDOW_VENUE_ROW_UNREADABLE"}
                if up != legs[C.UP]["qty"] or dn != legs[C.DOWN]["qty"]:
                    return {"reason":
                            "CAMPAIGN_PREVIOUS_WINDOW_DISAGREES_WITH_VENUE",
                            "venue": {"up": str(up), "down": str(dn)},
                            "ours": {"up": str(legs[C.UP]["qty"]),
                                     "down": str(legs[C.DOWN]["qty"])}}
            else:
                #: no row (or more than one): only acceptable when the
                #: venue itself says the market has settled, in which case
                #: the mid-window read below records it
                try:
                    v = _prev_window_read(
                        self, "settlement", lambda: self.t.settlement(m))
                except _PrevWindowReadError as _pe:
                    #: only raised with the retry ON. The venue did not
                    #: say settled, so nothing is taken from it: the
                    #: evidence below is still required in full.
                    v = None
                    _lg = getattr(self, "_log", None) or (lambda k, d: None)
                    _lg("L5_BTC5M_PREV_WINDOW_READ", {
                        "market": m, "stage": _pe.stage,
                        "attempts": _pe.attempts,
                        "error": type(_pe.cause).__name__,
                        "status": getattr(_pe.cause, "code", None),
                        "action": "TREATED_AS_NOT_TERMINAL"})
                if not (isinstance(v, Mapping) and v.get("terminal")):
                    #: ...or when this process verified both legs against
                    #: the venue as that window closed, moments ago
                    if rows:
                        return {"reason":
                                "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE",
                                "venue_rows": len(rows)}
                    if not close_verified(m, legs, self.clock()):
                        #: ...or a MATCHED pair the venue nets to no row,
                        #: proved from its own terminal order records
                        mv = self._matched_no_row(m, legs, body)
                        if not mv.get("ok"):
                            return {"reason":
                                    "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE",
                                    "venue_rows": 0,
                                    "matched_evidence": mv.get("reason")}
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            if isinstance(exc, _PrevWindowReadError):
                return {"reason": "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED",
                        "error": type(exc.cause).__name__,
                        "stage": exc.stage, "attempts": exc.attempts,
                        "status": getattr(exc.cause, "code", None)}
            return {"reason": "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED",
                    "error": type(exc).__name__}
        seen.add(m)
        return None

    def _matched_evidence(self, m: str, legs: Any,
                          positions_body: Any = None) -> Dict[str, Any]:
        """Fresh `MV.matched_no_row_evidence` for market `m`. Never raises."""
        try:
            mine = [r for r in self.ex.orders().values()
                    if r.get("market") == m]
            return MV.matched_no_row_evidence(
                market=m, up_qty=legs[C.UP]["qty"],
                down_qty=legs[C.DOWN]["qty"], our_orders=mine,
                read_order=self.t.order,
                open_orders_body=self.t.open_orders_body(),
                positions_body=(self.t.positions_body()
                                if positions_body is None
                                else positions_body),
                open_states=X.OPEN)
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return {"ok": False,
                    "reason": "EVIDENCE_READ_FAILED:%s" % type(exc).__name__}

    def _matched_no_row(self, m: str, legs: Any,
                        positions_body: Any = None) -> Dict[str, Any]:
        """Is `m` a matched pair the venue nets to no row? Re-read every
        time it is used. A record stored at close must be reproduced
        exactly (same orders, same fills, same legs); with none stored --
        after a restart, say -- the fresh evidence alone decides and is
        then stored."""
        fresh = self._matched_evidence(m, legs, positions_body)
        if not fresh.get("ok"):
            return fresh
        rec = CLOSE_VERIFIED.get(str(m)) or {}
        stored = rec.get("matched")
        if stored is not None and not MV.same_evidence(stored, fresh):
            return {"ok": False, "reason": "MATCHED_EVIDENCE_CHANGED"}
        if stored is None:
            CLOSE_VERIFIED[str(m)] = {"at": float(self.clock()),
                                      "up": fresh["up"],
                                      "down": fresh["down"],
                                      "matched": dict(fresh)}
        return fresh

    def prove_finished_windows(self, now: float) -> None:
        """FINISHED-WINDOW WORST CASE (src/l5_btc5m_finished_loss.py, default
        OFF: one env read). For each closed, unsettled earlier window without
        a standing proof: one set of authenticated venue reads. Reads only;
        places, cancels and releases nothing. A failed proof leaves the
        window charged at gross and is tried again after FINISHED_RETRY_S
        (FINISHED_RETRY_BUSY_S while this window has an order working, so it
        never keeps holding up live order management). Never raises."""
        if not FL.on():
            return
        try:
            tried = self.__dict__.setdefault("_finished_tried", {})
            busy = any(str(r.get("market")) == self.market
                       for r in self.ex.live_orders().values())
            wait = FINISHED_RETRY_BUSY_S if busy else FINISHED_RETRY_S
            for m in self.ex.pending_settlement():
                if m == self.market \
                        or self.ex.finished_loss_record(m) is not None \
                        or now - tried.get(m, float("-inf")) < wait:
                    continue
                tried[m] = now
                t0 = time.monotonic()
                rec = self.ex.prove_finished_loss(
                    m, closed=(window_start(m).timestamp() + WINDOW_S <= now),
                    read_order=self.t.order,
                    open_orders_body=self.t.open_orders_body(),
                    positions_body=self.t.positions_body(),
                    close_verified=close_verified(
                        m, self.ex.inventory(m), now))
                #: no order ids: the counts and dollars only
                self._log("L5_BTC5M_FINISHED_WINDOW_PROOF", {
                    "earlier_market": m, "ok": rec["ok"],
                    "reason": rec["reason"],
                    "holdings_source": rec.get("holdings_source"),
                    "orders": len(rec.get("holds") or ()),
                    "gross_usd": None if not rec["ok"]
                    else str(rec["gross_usd"]),
                    "worst_loss_usd": None if not rec["ok"]
                    else str(rec["worst_loss_usd"]),
                    "read_s": round(time.monotonic() - t0, 3)})
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            self._log("L5_BTC5M_FINISHED_WINDOW_PROOF", {
                "ok": False, "reason": "READ_FAILED",
                "error": type(exc).__name__})

    def settle_earlier_windows(self, now: float) -> Optional[Dict[str, Any]]:
        """Under a campaign with overlap on: one settlement attempt for each
        earlier window, at most every MIDWINDOW_SETTLE_S. Reads only, and
        releases only what the venue settled. Never raises."""
        if not (PROBE.campaign_configured() and campaign_overlap()):
            return None
        last = getattr(self, "_midwindow_settle_at", None)
        if last is not None and now - last < MIDWINDOW_SETTLE_S:
            return None
        self._midwindow_settle_at = now
        try:
            if not [m for m in self.ex.pending_settlement()
                    if m != self.market]:
                return None
            recon = reconcile_pending(self.ex, self.t)
            freed = self.ex.sync_reservation()
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return {"error": type(exc).__name__}
        if recon.get("settled") or recon.get("unreadable"):
            self._log("L5_BTC5M_MIDWINDOW_SETTLEMENT",
                      {"settlement": recon, "reservation": freed})
        return recon

    def gates(self) -> Dict[str, Any]:
        h = self.halt_fn()
        if not h.get("ok"):
            return {"ok": False, "reason": "SHARED_HALT:%s" % h.get("reason")}
        if AUTH.operator_halt_engaged():
            return {"ok": False, "reason": "OPERATOR_HALT"}
        try:
            own = self._own_unaccounted()
        except ValueError:
            return {"ok": False, "reason": "OWN_SETTLED_RESULT_UNREADABLE"}
        #: UNDER A CAMPAIGN DOCUMENT, AN EARLIER WINDOW STILL AWAITING THE
        #: VENUE'S SETTLEMENT STOPS NEW EXPOSURE. Its result is not known,
        #: so it cannot have been reconciled. See CAMPAIGN_RECON_GRACE_S.
        #:
        #: AND A WINDOW THAT WAITED IS NOT JOINED PART-WAY (owner decision
        #: 2026-11-21). Starting a window at, say, 150 s is a different
        #: exposure and a different execution problem from starting it at
        #: the open, and it has never been tested. So once one of the
        #: campaign's own waits has refused in THIS window, the window is
        #: sat out to its end, even if the wait clears a moment later. The
        #: flag lives on this session object, which exists for one window.
        #: Only the campaign's waits set it: the brief account-risk
        #: refusals a window already rides through are unchanged.
        if PROBE.campaign_configured():
            _sat = getattr(self, "_campaign_sat_out", None)
            if _sat:
                return {"ok": False, "reason": "CAMPAIGN_WINDOW_SAT_OUT",
                        "first_refusal": _sat}
            try:
                _pend = sorted(m for m in self.ex.pending_settlement()
                               if m != self.market)
            except BaseException as exc:                       # noqa: BLE001
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                self._campaign_sat_out = \
                    "CAMPAIGN_PENDING_SETTLEMENT_UNREADABLE"
                return {"ok": False,
                        "reason": "CAMPAIGN_PENDING_SETTLEMENT_UNREADABLE"}
            if _pend and campaign_overlap():
                _why = self._overlap_refusal(_pend)
                if _why:
                    self._campaign_sat_out = _why["reason"]
                    return dict(_why, ok=False, pending=_pend)
            elif _pend:
                self._campaign_sat_out = \
                    "CAMPAIGN_PREVIOUS_WINDOW_NOT_SETTLED"
                return {"ok": False,
                        "reason": "CAMPAIGN_PREVIOUS_WINDOW_NOT_SETTLED",
                        "pending": _pend}
        r = self.risk_fn(self._now(), own)
        if not r.get("ok") \
                and r.get("reason") == "CAMPAIGN_LEDGER_NOT_RECONCILED":
            #: a settled market that DIFFERS from the account's booking may
            #: differ by a commission the venue stated after the settlement
            #: was recorded: read those orders back, once, and ask again
            #: only if the ledger recorded an adjustment. The comparison,
            #: its tolerance and every limit are the same on the second ask.
            _again = self._late_fee_recheck(r)
            if _again is not None:
                own, r = _again
        if not r.get("ok"):
            if r.get("reason") == "CAMPAIGN_LEDGER_NOT_RECONCILED" \
                    and PROBE.campaign_configured():
                self._campaign_sat_out = "CAMPAIGN_LEDGER_NOT_RECONCILED"
            return {"ok": False, "reason": "ACCOUNT_RISK:%s" % r.get("reason"),
                    "risk": dict(r)}
        # THE WORST CASE MUST FIT INSIDE WHAT THE ACCOUNT MAY STILL LOSE.
        # The account-wide halts are judged on SETTLED results, so a position
        # opened with less room than it could lose would overshoot them
        # after the fact. The bound used is this strategy's whole exposure
        # ceiling -- the most it can have at risk at once -- so nothing it
        # is allowed to open can take the account past either limit.
        room = _dec(r.get("loss_room_usd"))
        cap = self.exposure_ceiling()
        if room is None or cap is None:
            return {"ok": False, "reason": "LOSS_ROOM_UNREADABLE",
                    "risk": dict(r)}
        #: THE CEILING FOLLOWS THE ROOM (owner request 2026-12-03). The
        #: worst case of this window is bounded by its exposure (filled
        #: cost + resting notional), so it may use min(ceiling, room) --
        #: the room that actually remains -- instead of sitting out the
        #: moment room dips below the whole approved ceiling. Every order
        #: is held to that figure in `_place` (BTC5M_ROOM_CEILING). If
        #: what is ALREADY committed in this window exceeds the room, the
        #: window is refused, which cancels its resting orders.
        #: SIZE-SCALED STAGE (l5_btc5m_stage_limits.scaled_stage; default
        #: off = unchanged). Gross committed capital and worst-case
        #: settlement loss are different quantities: a matched five-contract
        #: opening commits ~$4.80 gross but can lose only its unmatched part.
        #: With the stage in force the gross ceiling stays the approved one
        #: (`cap`) and the ROOM bounds the window's worst-case SETTLEMENT
        #: loss (every outstanding order at its worst fill), checked here
        #: and per order in `_place` (BTC5M_ROOM_WORST_LOSS).
        scaled = bool(getattr(self.ex, "size_scaled", lambda: False)())
        binding = cap if scaled else min(cap, room)
        if room <= 0 or binding <= 0:
            return {"ok": False, "reason": "LOSS_ROOM_EXHAUSTED",
                    "exposure_ceiling_usd": str(cap),
                    "loss_room_usd": str(room), "risk": dict(r)}
        #: An unreadable figure skips only this cancel-on-shrink check:
        #: every order is still held to `binding` by the executor, which
        #: refuses when its own ledger cannot be read.
        committed = self._window_exposure()
        if scaled:
            worst = X.risk_worst_loss(self.ex, self.market, self._now())
            #: unreadable: skipped here like the gross check below; every
            #: order still refuses in `_place` (BTC5M_WORST_LOSS_UNREADABLE)
            if worst is not None and worst > room:
                return {"ok": False, "reason": "OPEN_EXPOSURE_EXCEEDS_LOSS_ROOM",
                        "exposure_ceiling_usd": str(cap),
                        "window_worst_case_loss_usd": str(worst),
                        "loss_room_usd": str(room), "risk": dict(r)}
        if committed is not None and committed > binding:
            return {"ok": False, "reason": "OPEN_EXPOSURE_EXCEEDS_LOSS_ROOM",
                    "exposure_ceiling_usd": str(cap),
                    "window_exposure_usd": str(committed),
                    "loss_room_usd": str(room), "risk": dict(r)}
        return {"ok": True, "risk": dict(r),
                "loss_room_usd": str(room),
                "exposure_ceiling_usd": str(cap),
                "binding_exposure_usd": str(binding)}

    def _window_exposure(self) -> Optional[Decimal]:
        """This window's committed exposure (filled cost + resting
        notional) from the executor's own ledger; None when unreadable."""
        try:
            e = C.exposure(self.ex.inventory(self.market),
                           self.ex._resting(self.market,      # noqa: SLF001
                                            self._now()))
            return None if e is None else _dec(e.get("total_exposure_usd"))
        except Exception:                                  # noqa: BLE001
            return None

    def approved_scope(self) -> Dict[str, Any]:
        """The owner's approval for THIS window as the campaign layer reads
        it (already clamped to the code ceilings), or {} when there is no
        valid approval naming it. Read-only: reserves nothing. The halts are
        NOT applied here, so a refusal downstream is named for its cause."""
        from src import l5_campaign_approval as CA
        try:
            v = CA.campaign_decision(self.market, now=self._now(),
                                     reserve=False)
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return {}
        if not (v.get("present") and v.get("ok")):
            return {}
        scope = dict(v.get("scope") or {})
        if str(scope.get("series") or "") != X.MARKET_PREFIX:
            return {}
        return scope

    def exposure_ceiling(self) -> Optional[Decimal]:
        """The smaller of the adapter's own ceiling and the owner's approved
        exposure for this window. None when the approval cannot be read."""
        scope = self.approved_scope()
        approved = _dec(scope.get("max_total_exposure_usd"))
        _oc = getattr(self.ex, "own_exposure_cap", None)
        own = _dec(_oc() if callable(_oc) else self.ex.params.max_exposure_usd)
        if own is None:
            return None
        if approved is None:
            # no readable approval: the claim refuses every order anyway;
            # the adapter's own ceiling is the bound that applies
            return own
        return min(own, approved)

    def start(self) -> Dict[str, Any]:
        """Preflight and arm, AT THE WINDOW START. Never raises.

        A 5-minute market reads MARKET_STATUS_CLOSED until its window opens
        (observed on the venue 2026-11-12), and preflight requires an open
        market, so a preflight run at launch could never pass. The session
        therefore waits for the window, then preflights and arms. A window
        already past its last trading second is refused, never chased."""
        if os.path.exists(self.marker()):
            return {"ok": False, "reason": "MARKET_ALREADY_RUN",
                    "marker": self.marker()}
        ws = window_start(self.market)
        if ws is None or not self.market.startswith(X.MARKET_PREFIX):
            return {"ok": False, "reason": "NOT_A_BTC5M_MARKET"}
        if self.clock() >= ws.timestamp() + WINDOW_S - CANCEL_LEAD_S:
            if X.independent_v1_on():
                #: INDEPENDENT V1 ONLY: a process that starts at or after
                #: 270 s still withdraws, by exact id, whatever this window
                #: left resting, BEFORE it refuses the window. No order is
                #: sent and the transport is never armed.
                out: Dict[str, Any] = {"ok": False, "reason": "WINDOW_ALREADY_PAST"}
                try:
                    self.t.cancel_owner_oracle = self.ex.owns_venue_order_id
                    #: the same bounded retry the close makes: ask and read
                    #: again every 2 s until every order reads ended, or
                    #: the window end + CANCEL_GRACE_S (`_cancel` paces the
                    #: requests and makes the deadline attempts)
                    _until = ws.timestamp() + WINDOW_S + CANCEL_GRACE_S
                    _tries = 0
                    while True:
                        rep = self.ex.end_of_window(self.market)
                        _tries += 1
                        left = (rep.get("still_open") or []) + (rep.get("unresolved") or [])
                        if not left or self.clock() >= _until:
                            break
                        self.sleep(2.0)
                    out["late_cancel"] = {
                        "reads": _tries,
                        "cancelled": [c.get("venue_order_id")
                                      for c in rep.get("cancelled") or ()],
                        "filled": [c.get("venue_order_id")
                                   for c in rep.get("filled") or ()],
                        "unresolved": [c.get("venue_order_id") for c in left]}
                except BaseException as exc:                   # noqa: BLE001
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    out["late_cancel"] = {"error": type(exc).__name__}
                self._log("L5_BTC5M_LATE_START_CANCEL", out["late_cancel"])
                return out
            return {"ok": False, "reason": "WINDOW_ALREADY_PAST"}
        if X.independent_v1_on():
            #: INDEPENDENT V1 ONLY: no window starts while an order of an
            #: earlier window is not confirmed ended by an exact read. One
            #: cancel attempt and one read are made first, so the refusal
            #: clears itself once the venue shows the order ended.
            try:
                self.t.cancel_owner_oracle = self.ex.owns_venue_order_id
                _un = self.ex.independent_resolve_earlier(self.market)
            except BaseException as exc:                       # noqa: BLE001
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                _un = {"refusal": X.UNRESOLVED_ORDER + ":ERROR:" + type(exc).__name__}
            if _un.get("refusal"):
                self._log("L5_BTC5M_UNRESOLVED_ORDER", {
                    k: _un.get(k) for k in ("refusal", "tried", "unresolved")})
                return {"ok": False, "reason": _un["refusal"],
                        "unresolved": _un.get("unresolved"),
                        "transport_armed": False}
        #: WINDOW-BOUNDARY STOP (default off: `requested()` is None). A
        #: session that has not armed yet opens nothing once a stop is
        #: requested: checked here, while waiting for the open, and again
        #: immediately before the transport would be armed.
        if BSTOP.requested() is not None:
            return self._stop_not_started("BEFORE_WAIT")
        if preopen_arming_on() and self.clock() < ws.timestamp():
            #: PRE-OPEN READINESS (read-only, informative): every gate that
            #: does not need the open market is evaluated BEFORE the open so a
            #: blocker is known in advance. It grants nothing: the full
            #: preflight + readiness below still run, fresh, at the open.
            from src import l5_btc5m_readiness as READY
            try:
                pre = READY.evaluate(market=self.market, now=self._now(),
                                     executor=self.ex,
                                     require_armed_state=False)
                pre = {"ready": not pre.get("blockers"),
                       "blockers": pre.get("blockers")}
            except Exception as exc:                           # noqa: BLE001
                pre = {"ready": False, "blockers": ["ERROR:%s"
                                                    % type(exc).__name__]}
            self.preopen_readiness = dict(
                pre, t_before_open_s=round(ws.timestamp() - self.clock(), 2))
            self._log("L5_BTC5M_PREOPEN_READINESS", self.preopen_readiness)
        while self.clock() < ws.timestamp():
            if BSTOP.requested() is not None:
                return self._stop_not_started("WAITING_FOR_OPEN")
            self.sleep(min(STEP_S, ws.timestamp() - self.clock()))
        attempts: List[Dict[str, Any]] = []
        deadline = ws.timestamp() + PREFLIGHT_UNTIL_S
        _prep = getattr(self, "prepared_preflight", None)
        #: LATENCY DETAIL (default off; log only): how long the preflight
        #: took and how much of that was the read limiter's pacing
        _pft = preflight_timing_begin(self) if LAT.detail_on() else None
        while True:
            if (_prep is not None and prepared_preflight_on() and not attempts
                    and (_prep or {}).get("preflight") == "PASSED"):
                pf = _prep                    # prepared at the open, fresh
            else:
                pf = self._preflight_once()
            attempts.append({
                **({"prepared": pf is _prep} if _prep is not None else {}),
                "t_in_window_s": round(self.clock() - ws.timestamp(), 2),
                "preflight": (pf or {}).get("preflight"),
                "failed": self._failed_checks(pf),
                "error": (pf or {}).get("error")})
            if (pf or {}).get("preflight") == "PASSED":
                break
            wait = PREFLIGHT_BACKOFF_S[min(len(attempts) - 1,
                                           len(PREFLIGHT_BACKOFF_S) - 1)]
            if (preopen_arming_on()
                    and self.clock() < ws.timestamp() + PREOPEN_FAST_S):
                wait = PREOPEN_BACKOFF_S
            if self.clock() + wait > deadline:
                break
            self.sleep(wait)
        self.t.cancel_owner_oracle = self.ex.owns_venue_order_id
        #: READINESS: EVERY SUBMISSION GATE, BEFORE THE ARM (fail closed).
        #: Live 2026-12-12 (cf7ec2d79): transport preflight PASSED and the
        #: transport armed while the executor refused every order
        #: NOT_ARMED (L5_BTC5M_LIVE absent). A blocker here makes the
        #: preflight FAILED, names every blocker, and the transport is not
        #: armed. See src/l5_btc5m_readiness.py.
        readiness = None
        if (pf or {}).get("preflight") == "PASSED":
            readiness = self._readiness()
            if not readiness.get("ready"):
                pf = dict(pf or {})
                pf["preflight"] = "FAILED"
                pf["checks"] = list(pf.get("checks") or ()) + [
                    {"check": "readiness:%s" % b, "passed": False,
                     "blocking": True}
                    for b in readiness.get("blockers") or ()]
        self.last_preflight = pf
        if BSTOP.requested() is not None:
            return self._stop_not_started("BEFORE_ARM")
        armed = False
        arm_error = None
        if (pf or {}).get("preflight") == "PASSED":
            try:
                self.arm_fn(self.t)
                armed = bool(getattr(self.t, "armed", False))
            except BaseException as exc:                       # noqa: BLE001
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                arm_error = "%s: %s" % (
                    getattr(exc, "reason", None) or type(exc).__name__,
                    str(getattr(exc, "detail", "") or exc)[:200])
        rep = {"ok": True, "preflight": (pf or {}).get("preflight"),
               "preflight_failed": self._failed_checks(pf),
               "preflight_attempts": attempts,
               "transport_armed": armed, "arm_error": arm_error,
               "readiness_blockers": (None if readiness is None
                                      else readiness.get("blockers")),
               "executor_arming_refusal": self._executor_refusal_now(),
               # the owner's per-class submission budgets, BEFORE the
               # window is spent finding out that one of them binds
               "submission_budget": submission_budget(),
               "window_start_utc": ws.isoformat()}
        if _pft is not None:
            rep["preflight_timing"] = preflight_timing_end(self, _pft, ws)
        self._log("L5_BTC5M_START", rep)
        return rep

    def _stop_not_started(self, phase: str) -> Dict[str, Any]:
        """The refusal a not-yet-armed session returns once a boundary stop
        is requested. The transport was never armed and nothing was sent."""
        return {"ok": False, "reason": BSTOP.REASON, "phase": phase,
                "stop": BSTOP.requested(), "transport_armed": False}

    #: gates the readiness check at the window start does not repeat:
    #: `pmus_arm_token` is enforced by the transport's own `arm()` (it
    #: raises unless PMUS_Q1_LIVE=YES and PMUS_Q1_ARM equals the session
    #: id), so a missing token already leaves the transport unarmed.
    READINESS_DELEGATED = frozenset({"pmus_arm_token"})

    def _readiness(self) -> Dict[str, Any]:
        """The readiness check for this window, never raising (an error is
        itself a blocker)."""
        from src import l5_btc5m_readiness as READY
        try:
            r = READY.evaluate(market=self.market, now=self._now(),
                               executor=self.ex, require_armed_state=True)
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return {"ready": False,
                    "blockers": ["readiness:ERROR:%s" % type(exc).__name__]}
        bl = [b for b in r.get("blockers") or ()
              if b.split(":", 1)[0] not in self.READINESS_DELEGATED]
        return dict(r, ready=not bl, blockers=bl)

    def _executor_refusal_now(self) -> Any:
        """The executor's own arming_refusal at the start (reported in
        L5_BTC5M_START so a lane that cannot submit says so at boot)."""
        try:
            return self.ex.arming_refusal(self.market, self._now())
        except Exception as exc:                               # noqa: BLE001
            return "ERROR:%s" % type(exc).__name__

    def _preflight_once(self) -> Dict[str, Any]:
        """One preflight. The transport RAISES on any failed gate and keeps
        the report on `preflight_report`; that report is returned so the
        failing check is named instead of lost."""
        try:
            return self.t.preflight()
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            rep = getattr(self.t, "preflight_report", None)
            out = dict(rep) if isinstance(rep, Mapping) else {}
            out["preflight"] = "FAILED"
            out["error"] = type(exc).__name__
            return out

    @staticmethod
    def _failed_checks(pf: Any) -> List[str]:
        return [str(c.get("check")) for c in (pf or {}).get("checks") or ()
                if isinstance(c, Mapping) and not c.get("passed")
                and c.get("blocking", True)]

    def trade(self) -> None:
        ws = window_start(self.market).timestamp()
        stop_at = ws + WINDOW_S - CANCEL_LEAD_S
        while self.clock() < ws:
            self.sleep(min(STEP_S, ws - self.clock()))
        #: EVENT WAKEUP (L5_BTC5M_EVENT_WAKEUP, default off). `_wk` is None
        #: on every reconciliation step; with the flag off it is None always
        #: and each `_wake_*` call below is the original statement.
        _wk = wake_begin(self)
        #: STALE-REFUSAL RECOMPUTE (L5_BTC5M_STALE_REFUSAL_RECOMPUTE, default
        #: off): off, no state is created and each `stale_recompute_*` call
        #: below is the original statement.
        stale_recompute_begin(self)
        #: PRE-SEND BOOK REFRESH (L5_BTC5M_PRESEND_BOOK_REFRESH=ON only):
        #: the executor re-reads the verified authenticated quote just
        #: before each POST through this reader. In-memory socket read; no
        #: venue request. Off: nothing is assigned.
        if X.presend_refresh_on():
            self.ex.presend_quote = lambda: cycle_auth_quote(
                self.book_depth(),
                prev_book_updates=getattr(self, "_auth_prev_updates", None))
            #: OPENING PRE-SEND RE-DECIDE (default off): each re-decide is
            #: taken from the existing per-window stale-recompute cap
            if X.open_presend_redecide_on():
                self.ex.open_redecide_take = \
                    lambda: open_redecide_take(self, stop_at)
                self.ex.open_redecide_book = \
                    lambda: open_redecide_book(self)
                if X._reject_retry_on():
                    self.ex.open_reject_account = lambda m: open_reject_account(self, m)
        while self.clock() < stop_at:
            #: WINDOW-BOUNDARY STOP (default off: `requested()` is None and
            #: nothing else is evaluated). A stop requested while this
            #: window holds no exposure ends the window here -- `close()`
            #: then cancels by exact id and disarms as always. A window
            #: that holds exposure is NOT interrupted. The executor's own
            #: gate refuses the same opening, so a request landing inside
            #: a step cannot slip an order through before this is read.
            if BSTOP.requested() is not None and BSTOP.market_opened(
                    self.ex.orders(), self.market) is not True:
                self._log("L5_BTC5M_BOUNDARY_STOP", {
                    "phase": "WINDOW_NOT_OPENED", "market": self.market,
                    "stop": BSTOP.requested(),
                    "t_in_window_s": round(self.clock() - ws, 2),
                    "action": "no order for this market; closing it"})
                break
            now = self.clock()
            #: iteration start, read only by `step_wait_s` (flag-gated)
            self._iter_t0 = now
            _srr_rep = None
            if _wk is None:
                #: HEALTH BEFORE ANY BRANCH: blocked steps emit it too
                loop_health_tick(vars(self.t).get("ws_book"), now)
                OSTREAM.tick()        # no stream: nothing at all
                self.settle_earlier_windows(now)
                #: opt-in durable retry: books cached AUTHORITATIVE
                #: verdicts read off-loop; no I/O here (settle_retry)
                if SRETRY.ACTIVE is not None:
                    SRETRY.ACTIVE.apply(self.ex)
                if FL.on():
                    self.prove_finished_windows(now)
            g = self.gates()
            if not g["ok"]:
                rep = self.ex.end_of_window(self.market)
                #: `gates()` already computed WHY it refused -- the
                #: exposure ceiling it was judged against, the account's
                #: remaining loss room, and the whole risk payload -- and
                #: this record was throwing all of it away, leaving only a
                #: reason code. Observed 2026-11-12 18:53Z: a campaign
                #: blocked on EXPOSURE_CEILING_EXCEEDS_LOSS_ROOM said
                #: nothing about which of the TWO daily-loss limits bound
                #: it (the campaign approval's max_daily_loss_usd, or the
                #: account-wide risk service's loss_room_usd), so the wrong
                #: one was raised first. The numbers cost nothing to carry.
                LC.ECON.observe_blocked(self.market, g["reason"])
                self._log("L5_BTC5M_BLOCKED", {
                    "reason": g["reason"],
                    "exposure_ceiling_usd": g.get("exposure_ceiling_usd"),
                    "loss_room_usd": g.get("loss_room_usd"),
                    "risk": dict(g.get("risk") or {}),
                    "cancelled": [c["venue_order_id"]
                                  for c in rep.get("cancelled") or ()]})
            elif _wk is None or _wk.get("decide") is True:
                #: PRE-DECISION ACCOUNT READ (flag only, default OFF): the
                #: signed account reads `_place` would make between the
                #: decision and the pre-send check are made HERE, before the
                #: book is read (see X.PREDECISION_ACCOUNT_ENV)
                _pda = (self.ex.prime_step_account()
                        if X.predecision_account_on() else None)
                #: A FAILED READ IS A STEP WITH NO BOOK, never the end of
                #: the process. See `read_book`.
                book = stale_recompute_public_book(
                    self, _wk, lambda: read_book(self.book_fn, self.market))
                est = self.p_fn(self.market, ws, now) or {}
                p_up = est.get("p_up") if est.get("ok") else None
                #: TOP-OF-BOOK SIZE, PROMOTED FROM THE LOG TO THE
                #: DECISION. The PUBLIC market endpoint publishes no size
                #: at any level -- depth is null in all 27,425 aligned
                #: rows -- so a strategy that requires executable size on
                #: the side it is buying could never be satisfied from it.
                #: `book_depth()` reads the AUTHENTICATED socket this
                #: session already runs, which does carry size, and until
                #: now nothing but the log read it.
                #:
                #: Only the SIZES are taken. bid/ask still come from the
                #: public endpoint, because replacing them would change
                #: what the straddle prices against, and that is a
                #: different change needing its own evidence. The auth
                #: book's own quotes are recorded beside them so a
                #: divergence is visible rather than silent.
                #:
                #: FAIL CLOSED: an unreadable socket yields no sizes, the
                #: late favourite refuses NO_DEPTH, and nothing is placed.
                #: Absent size is never read as unlimited size.
                #: AND THE TWO SOURCES MUST DESCRIBE THE SAME BOOK.
                #: `depth_for_pricing` compares the authenticated
                #: snapshot's OWN bid/ask -- which this call used to
                #: discard -- against the public quote we price against,
                #: and enforces the freshness of both. A complementary
                #: token, transposed sides, another market or a stale
                #: socket each size NOTHING and are named individually,
                #: so a wiring error is never reported as latency.
                depth = self.book_depth()
                if LAT.detail_on():
                    #: LATENCY DETAIL (default off; log only)
                    LAT.note_book(self.ex, depth, LAT.wall())
                #: MAKER PRICES FROM THE VERIFIED AUTHENTICATED BOOK.
                #: See `SAFE.verified_auth_quote`. When it verifies, the
                #: step prices on it (and sizes on it), whatever the public
                #: quote says; when it does not, the step is given no
                #: price and the controller holds BOOK_UNUSABLE.
                aq = cycle_auth_quote(
                    depth, public=book,
                    prev_book_updates=getattr(self, "_auth_prev_updates",
                                              None))
                if aq.get("ok"):
                    self._auth_prev_updates = aq.get("book_updates")
                book, sized = auth_priced_book(book, depth, aq)
                #: DECISION TIME, taken before `step` can send anything:
                #: the STEP line's own timestamp is taken after the sends.
                _decision_utc = dt.datetime.fromtimestamp(
                    self.clock(), UTC).isoformat()
                if (os.environ.get("L5_BTC5M_TAKER_OPEN") or "") == "YES":
                    #: TAKER OPENING (default OFF): the kept depth levels of
                    #: the SAME verified book (`ask_rungs`, carried through
                    #: `step_book`), for the opening's depth walk
                    from src import l5_btc5m_taker_open as _TOP
                    book = _TOP.with_ladder(book, depth)
                if X.resv_gross_loss_split_on():
                    #: GROSS/LOSS SPLIT (default off): how the executor
                    #: re-reads the book after withdrawing light-side
                    #: orders, before a replacement is priced (built exactly
                    #: as this step's book; unset, it refuses to cross)
                    self.ex.book_reread_fn = self._reread_step_book
                rep = self.ex.step(
                    market=self.market,
                    book=step_book(book, sized),
                    t_in_window_s=now - ws, p_up=p_up,
                    p_source=("VENUE_INDEX" if p_up is not None else None),
                    #: the index age the estimator already measured, and
                    #: the account-wide loss room `gates()` already read
                    p_age_s=est.get("index_age_s"),
                    loss_room_usd=g.get("loss_room_usd"),
                    exposure_ceiling_usd=g.get("binding_exposure_usd"),
                    #: settlement filter (default off): passed only when the
                    #: estimator produced one, i.e. only with the flag set
                    **({"settle_est": est["settle_filter"]}
                       if "settle_filter" in est else {}))
                _srr_rep = rep
                self.would_submit += len(rep.get("would_submit") or ())
                try:
                    LC.ECON.observe_step(self.market, now - ws, rep,
                                         self.ex.inventory(self.market))
                except Exception:                       # noqa: BLE001
                    pass                                # reporting only
                #: INDEPENDENT V1 ONLY: an order is listed as cancelled
                #: only once an exact read shows it ended; None elsewhere
                _ind_cancel = ([c.get("venue_order_id")
                                for c in rep.get("cancelled") or ()
                                if not c.get("terminal")]
                               if X.independent_v1_on() else None)
                #: THE LATE-WINDOW DECISION RECORD, reporting only.
                #:
                #: Everything here is already in hand: `est` is the
                #: estimate this step ALREADY made and carries the strike,
                #: the BRTI bucket and its age; `sized` is the depth the
                #: pricing path ALREADY read; `rep` is the decision that
                #: has ALREADY been taken. `corrected_p_up` is a pure
                #: function of `est`. So this costs one dict and no venue
                #: call, and it cannot alter a decision: it is built AFTER
                #: `self.ex.step` has returned.
                #:
                #: The corrected probability is REPORTED, NEVER USED. The
                #: engine priced this step on `p_up` whatever this says,
                #: and `L5_BTC_REF_LATE_VARIANCE` stays off.
                _late = None
                try:
                    #: LAZY, and inside the guard. `l5_btc_reference` is
                    #: already COPYd into deploy/l5_btc5m_live (the runner
                    #: imports it to build the poller), so this is shipped
                    #: -- test_lazy_src_imports_on_the_live_path_are_
                    #: shipped checks exactly that. If it ever were not,
                    #: the except below drops the field and trading is
                    #: untouched.
                    from src import l5_btc_reference as REF_P
                    _sl = est.get("seconds_left")
                    if _sl is not None and 0 < float(_sl) <= LATE_LOG_S:
                        _late = {
                            "seconds_left": round(float(_sl), 2),
                            "strike": est.get("strike"),
                            "index": est.get("index"),
                            "distance": est.get("distance"),
                            #: official BRTI bucket and its freshness
                            "bucket_t": est.get("bucket_t"),
                            "index_age_s": est.get("index_age_s"),
                            "receive_lag_s": est.get("receive_lag_s"),
                            "source": est.get("source"),
                            #: the two probabilities, side by side
                            "p_up": p_up,
                            "p_up_corrected": REF_P.corrected_p_up(est),
                            "sd": est.get("sd"),
                            "sigma_used": est.get("sigma_used"),
                            #: executable prices and the depth behind them
                            "yes_bid": book.get("bid"),
                            "yes_ask": book.get("ask"),
                            "bid_shares": sized.get("bid_shares"),
                            "ask_shares": sized.get("ask_shares"),
                            "book_age_s": book.get("age_s"),
                            #: every candidate opening and its verdict
                            "candidates": [
                                {"side": w.get("side"),
                                 "price": w.get("price"),
                                 "qty": w.get("qty"),
                                 "passed": False,
                                 "reason": w.get("blocked_by")}
                                for w in (rep.get("would_submit") or ())
                            ] + [
                                {"side": pl.get("side"),
                                 "price": pl.get("price"),
                                 "qty": pl.get("qty"),
                                 "passed": True, "reason": None}
                                for pl in (rep.get("placed") or ())
                            ],
                            "refusals": [r.get("reason")
                                         for r in rep.get("refused") or ()],
                        }
                except BaseException as exc:            # noqa: BLE001
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    #: REPORTING MUST NEVER BREAK TRADING. The decision is
                    #: already made and already acted on by this point; a
                    #: log field that cannot be built is named and dropped.
                    _late = {"error": type(exc).__name__}
                self._log("L5_BTC5M_STEP", {
                    "t_in_window_s": round(now - ws, 2),
                    "late": _late,
                    "bid": book.get("bid"), "ask": book.get("ask"),
                    "book_reason": step_book_reason(book, rep),
                    "decision_utc": _decision_utc,
                    **({"predecision_account": _pda}
                       if _pda is not None else {}),
                    "p_up": p_up, "p_reason": est.get("reason"),
                    "p_age_s": est.get("index_age_s"),
                    **campaign_step_fields(rep),
                    **({"size_arm": WWS.SIZE_STATE["arm"],
                        "size_open": WWS.SIZE_STATE.get("last_open")}
                       if WWS.SIZE_STATE.get("arm") is not None else {}),
                    "action": rep.get("action"), "why": rep.get("why"),
                    "placed": [(p["side"], p["price"], p["qty"],
                                p["venue_order_id"])
                               for p in rep.get("placed") or ()],
                    "cancelled": [c.get("venue_order_id")
                                  for c in rep.get("cancelled") or ()
                                  if _ind_cancel is None or c.get("terminal")],
                    **({} if _ind_cancel is None else {
                        #: asked and NOT yet read ended (independent v1)
                        "cancel_pending": _ind_cancel}),
                    "fills": [(f["side"], str(f["qty"]), str(f["price"]),
                               f["venue_order_id"])
                              for f in rep.get("fills") or ()],
                    "refused": [r.get("reason")
                                for r in rep.get("refused") or ()],
                    "would_submit_not_sent": len(rep.get("would_submit")
                                                 or ()),
                    "halted_reason": rep.get("halted_reason"),
                    "arming_refusal": rep.get("arming_refusal"),
                    #: THE PROBE'S VERDICT, which was computed every step
                    #: and never logged: a campaign refused on its own
                    #: preconditions read as "no rate set" (2026-12-03).
                    "behaviour_probe": rep.get("behaviour_probe"),
                    "hybrid_exec": rep.get("hybrid_exec"),
                    "dynamic_sizing": rep.get("dynamic_sizing"),
                    # WHAT IS CONSUMING THE ACCOUNT CEILING. `_place`
                    # computes this on every placement attempt and it was
                    # being thrown away, so a window refused
                    # ACCOUNT_EXPOSURE_CAP could not say WHY from the logs
                    # (observed live 2026-11-12 15:55Z). Foreign rows are
                    # charged $1.00 a contract and positions count GROSS on
                    # both legs, so a matched pair of 0.17+0.17 elsewhere on
                    # the account consumes $0.34 of the ceiling while
                    # carrying almost no risk. No extra venue call: this is
                    # the figure the placement already read.
                    "account": {k: (((rep.get("exposure") or {})
                                     .get("account")) or {}).get(k)
                                for k in ("total_usd", "own_usd", "other_usd",
                                          "other_open_order_contracts",
                                          "other_position_contracts",
                                          "unknown", "unknown_reason")},
                    #: top-of-book SIZE from the authenticated socket, the
                    #: only feature class the gate sweep left untested and
                    #: the one the public tape cannot carry. Observational.
                    "depth": self.book_depth(),
                    #: the snapshot the step was PRICED on. `depth` above
                    #: is re-read after the step (after placement and the
                    #: fill poll), so it can postdate the decision.
                    "depth_at_decision": depth,
                    "pricing": {k: (str(v) if isinstance(v, D) else v)
                                for k, v in aq.items()},
                    #: WHY SIZE WAS WITHHELD, when it was. Without this a
                    #: window that placed nothing for want of trustworthy
                    #: depth looks identical to one with no opportunity.
                    "depth_for_pricing": {
                        k: v for k, v in (sized or {}).items()
                        if k != "checked"},
                    "entry": {k: (rep.get("entry_eval") or {}).get(k) for k in
                              ("why", "cap_usd", "completion_reserve_usd",
                               "room_usd", "price", "qty")},
                    "hedge": {k: (rep.get("hedge_eval") or {}).get(k) for k in
                              ("why", "price", "qty", "pair_cost", "room_usd")},
                    #: WHICH SIZING PATH CHOSE EACH LEG (WIN_WIN,
                    #: TRAJECTORY_ADD, PAYOFF_ADD, or why it held), and the
                    #: ceiling it was sized under. Reporting only.
                    "sizing": rep.get("sizing_eval"),
                    "binding_exposure_usd": g.get("binding_exposure_usd"),
                    #: OPENING-OFFSET PROBE: the window's arm and the offset
                    #: applied this step. Absent unless the probe is
                    #: configured, so an unset build logs byte-identically.
                    **({"open_offset_arm": _sle_plain(
                        rep.get("open_offset_arm"))}
                       if isinstance(rep.get("open_offset_arm"), Mapping)
                       else {}),
                    #: STRUCTURED GUARD REFUSALS and OPENING-LEG
                    #: CLASSIFICATION. Reporting only; absent when empty,
                    #: so a step without them logs byte-identically.
                    **({"refused_detail": _sle_plain(
                        rep.get("refused_detail"))}
                       if rep.get("refused_detail") else {}),
                    **({"opening_legs": _sle_plain(
                        rep.get("opening_legs"))}
                       if rep.get("opening_legs") else {}),
                    #: DYNAMIC SIZING per-order component traces and the
                    #: unresized fixed PLACE orders. Absent when the
                    #: sizing layer did not run (flag off: byte-identical).
                    **dynamic_sizing_step_fields(rep),
                    #: ADAPTIVE COMPLETION arm and trace (logging only;
                    #: absent when the flag is unset: byte-identical)
                    **adaptive_completion_step_fields(rep),
                    **({"winwin_fcv_arm": _sle_plain(rep.get("winwin_fcv_arm"))}
                       if isinstance(rep, Mapping) and isinstance(
                           rep.get("winwin_fcv_arm"), Mapping) else {}),
                    **({"profit_abc_arm": _sle_plain(rep.get("profit_abc_arm"))}
                       if isinstance(rep, Mapping) and isinstance(
                           rep.get("profit_abc_arm"), Mapping) else {}),
                    #: WIN-WIN per-candidate accumulation verdicts
                    #: (logging only; absent when Win-Win did not run)
                    **winwin_trace_step_fields(
                        rep, vars(self).setdefault("_ww_join", {}),
                        self.market, self.clock(), book),
                    **step_log_eval_fields(rep),
                    #: ATOMIC SET legs / pre-check / rollback and the
                    #: COMPLETION REPRICE decision (logging only; absent
                    #: unless the two-sided Win-Win set step wrote them)
                    **({"inventory_first": _sle_plain(rep.get("winwin"))}
                       if X.inventory_first_on()
                       and isinstance(rep.get("winwin"), Mapping) else {}),
                    **winwin_set_step_fields(rep),
                    **winwin_dyn_step_fields(rep),
                    **asym_accum_step_fields(rep),
                    **winwin_open_filter_step_fields(rep),
                    **exec_corrections_step_fields(rep),
                    #: PROFIT A/B/C arm, lock and accumulation traces
                    #: (logging only; absent when unset: byte-identical)
                    **profit_trace_step_fields(rep),
                    **wake_log_fields(self, _wk),
                    **stale_recompute_log_fields(self, _wk),
                    #: C6 LATENCY (default off): MEASURED intervals and the
                    #: event-loop wake reason; absent with the flags off
                    **LAT.step_fields(rep),
                    #: OPENING CANDIDATE (default off: no key)
                    **open_candidate_step_fields(rep),
                    **(LAT.event_loop_fields(self)
                       if LAT.event_loop_on() else {}),
                    #: ACCUMULATION CAMPAIGN (logging only; present only
                    #: while L5_BTC5M_ACCUMULATION is set, so the
                    #: switch-off line is byte-identical)
                    #: TAKER OPENING (L5_BTC5M_TAKER_OPEN=YES only; absent
                    #: otherwise: byte-identical): outcome + window counters
                    **({"taker_open": _sle_plain({
                        k: rep["taker_open"].get(k) for k in (
                            "mode", "outcome", "hold_maker", "window",
                            "campaign_stop", "h2")})}
                       if isinstance(rep, Mapping) and isinstance(
                           rep.get("taker_open"), Mapping) else {}),
                    #: MAKER-FIRST HYBRID (L5_BTC5M_MAKER_HYBRID=YES only;
                    #: absent otherwise: byte-identical)
                    **({"maker_hybrid": _sle_plain(rep["maker_hybrid"])}
                       if isinstance(rep, Mapping) and isinstance(
                           rep.get("maker_hybrid"), Mapping) else {}),
                    **accumulation_step_fields(rep)})
                if isinstance(rep, Mapping) and isinstance(
                        rep.get("maker_hybrid"), Mapping) and isinstance(
                        rep["maker_hybrid"].get("fallback"), Mapping) and \
                        rep["maker_hybrid"]["fallback"].get("eval"):
                    #: ONE line per fallback EVALUATION: its inputs (elapsed
                    #: since the heavy fill, moved ticks, book, depth walk,
                    #: all-in cost) and its verdict
                    self._log("L5_BTC5M_MH_FALLBACK", _sle_plain(dict(
                        rep["maker_hybrid"]["fallback"])))
                if isinstance(rep, Mapping) and isinstance(
                        rep.get("taker_open"), Mapping) and \
                        rep["taker_open"].get("attempt"):
                    #: ONE TAKER_OPEN line per attempt: book age, depth
                    #: walked, caps, all-in, send/ack times, venue acks,
                    #: per-leg fills / avg px / venue fee vs formula,
                    #: time to both filled, outcome
                    self._log("L5_BTC5M_TAKER_OPEN",
                              _sle_plain(dict(rep["taker_open"])))
            _wk = stale_recompute_wait(self, stop_at, _wk, g, _srr_rep)
        stale_recompute_end(self)
        wake_end(self)
        if LAT.detail_on():
            #: LATENCY DETAIL (default off; log only): when the socket first
            #: held a two-sided book / each market state for this window
            self._log("L5_BTC5M_WINDOW_BOOK_TIMING",
                      window_book_timing(self))

    # ------------------------------------------------- event wakeup (opt-in)

    def note_order_event(self, venue_order_id: Any = None,
                         kind: Any = None, seq: Any = None,
                         conn: Any = None) -> None:
        """An order or fill update for one of OUR orders arrived in-process.

        The entry point for an authenticated order stream; nothing in this
        process calls it today. Safe from another thread (one list append).
        It decides nothing and reads nothing: the waiting loop wakes, runs
        the halt checks, and holds every early decision until the next
        reconciliation step has polled the venue. An update naming an order
        this ledger does not own holds early decisions for the whole window.
        """
        ev = vars(self).setdefault("_wake_order_events", [])
        item = OrderEvent((
            None if venue_order_id is None else str(venue_order_id),
            None if kind is None else str(kind)[:40]))
        #: the stream's own sequence number and connection id, when it has
        #: them. Read only by L5_BTC5M_OWN_FILL_WAKE (duplicates dropped; a
        #: skipped number or a new connection asks for a reconciliation).
        item.seq, item.conn = seq, conn
        ev.append(item)

    def close(self) -> Dict[str, Any]:
        """Cancel every own order by exact id until each reads terminal."""
        ws = window_start(self.market).timestamp()
        deadline = ws + WINDOW_S + CANCEL_GRACE_S
        while True:
            rep = self.ex.end_of_window(self.market)
            left = (rep.get("still_open") or []) + (rep.get("unresolved") or [])
            self._log("L5_BTC5M_CLOSE", {
                "cancelled": [c["venue_order_id"]
                              for c in rep.get("cancelled") or ()],
                "filled_while_cancelling": [c["venue_order_id"] for c in
                                            rep.get("filled") or ()],
                "still_open": [c.get("venue_order_id") for c in left]})
            if not left or self.clock() >= deadline:
                break
            self.sleep(2.0)
        try:
            self.t.disarm("BTC5M_SESSION_CLOSED")
        except BaseException:                                  # noqa: BLE001
            pass
        if isinstance(rep.get("independent"), dict):
            #: INDEPENDENT V1 ONLY (the executor adds the key in no other
            #: mode): the UNRESOLVED flag with its detail, and the window's
            #: deadline record (latest cancel time, orders read ended late).
            #: Reported under its own key of the window report.
            self.independent_close = dict(rep["independent"])
        return {"clean": not left,
                "unresolved": [c.get("venue_order_id") for c in left]}

    def settle(self) -> Dict[str, Any]:
        ws = window_start(self.market).timestamp()
        until = ws + WINDOW_S + self.settle_wait_s
        verdict = None
        #: ALWAYS ONE ATTEMPT, then poll until the deadline. With
        #: `settle_wait_s` 0 the deadline is already past, so a
        #: while-loop would make NO attempt at all and report the window
        #: unsettled without having asked -- which would leave every
        #: persistent window pending even when the venue was ready.
        while True:
            try:
                verdict = self.t.settlement(self.market)
            except BaseException:                              # noqa: BLE001
                verdict = None
            if verdict and verdict.get("terminal"):
                break
            if self.clock() >= until:
                break
            self.sleep(SETTLE_POLL_S)
        if not (verdict and verdict.get("terminal")):
            return {"settled": False, "reason": "VENUE_SETTLEMENT_NOT_SEEN",
                    "last": verdict}
        px = _dec(verdict.get("settlement_px"))
        if px not in (D(0), D(1)):
            return {"settled": False, "reason": "SETTLEMENT_NOT_BINARY",
                    "settlement_px": str(px)}
        return dict(self.ex.settle(self.market, px == D(1)), settled=True,
                    settlement_px=str(px),
                    #: the venue's settled side (logging only)
                    settled_side="UP" if px == D(1) else "DOWN")

    def reconcile(self) -> Dict[str, Any]:
        """Our inventory beside the venue's own position row for the
        market. Agreement is stated, never assumed."""
        inv = self.ex.inventory(self.market)
        try:
            listed = MV.complete_rows(self.t.positions_body(),
                                      ("positions",), need_eof=True)
            if listed is None:
                #: never read as "no position": see `note_close_verification`
                return {"read": False, "error": "POSITIONS_INCOMPLETE"}
            rows = [r for r in listed
                    if MV.stated(r, MV.MARKET_KEYS) == self.market]
        except BaseException as exc:                           # noqa: BLE001
            return {"read": False, "error": type(exc).__name__}
        net_ours = inv[C.UP]["qty"] - inv[C.DOWN]["qty"]
        venue_net = None
        for r in rows:
            venue_net = _dec(r.get("netPositionDecimal")
                             if r.get("netPositionDecimal") is not None
                             else r.get("netPosition"))
        return {"read": True, "venue_rows": rows,
                "ours": {k: {"qty": str(v["qty"]), "cost": str(v["cost"])}
                         for k, v in inv.items()},
                "ours_net_up_minus_down": str(net_ours),
                "venue_net": None if venue_net is None else str(venue_net),
                "agrees": (venue_net == net_ours) if venue_net is not None
                else (net_ours == 0 and not rows),
                "note": ("the venue nets the two outcome tokens; a matched "
                         "pair reads as zero there")}

    def _reread_step_book(self, market: str) -> Dict[str, Any]:
        """GROSS/LOSS SPLIT only: a FRESH step book, built as the step's own
        (public quote, verified authenticated quote and sizes, the ladder
        under the taker opening). Any failure yields an unusable book,
        which the executor refuses."""
        if market != self.market:
            return {"bid": None, "ask": None, "age_s": None,
                    "reason": "BOOK_FOR_ANOTHER_MARKET"}
        public = read_book(self.book_fn, market)
        depth = self.book_depth()
        aq = cycle_auth_quote(
            depth, public=public,
            prev_book_updates=getattr(self, "_auth_prev_updates", None))
        if aq.get("ok"):
            self._auth_prev_updates = aq.get("book_updates")
        book, sized = auth_priced_book(public, depth, aq)
        if (os.environ.get("L5_BTC5M_TAKER_OPEN") or "") == "YES":
            from src import l5_btc5m_taker_open as _TOP
            book = _TOP.with_ladder(book, depth)
        return step_book(book, sized)

    def book_depth(self) -> Dict[str, Any]:
        """SIZE at the top of the authenticated book, for the record only.

        WHY THIS EXISTS. `replay_gates.py` closed the entry-state filter
        family: across 17 gates, selectivity and per-share result are
        rank-correlated the WRONG way (rho +0.833, t +5.84) because a
        resting maker buy is only reached when the market comes down to it,
        so any state that raises the fill probability is the state in which
        the price is moving against us. The one feature class that is about
        the FILL rather than the pre-fill state -- queue ahead of us and
        order-flow imbalance -- has never been testable, because the
        PUBLIC market endpoint publishes no size at any level
        (`btc5m_aligned_recorder.DEPTH_REASON`; depth is null in all 27,425
        aligned rows). The AUTHENTICATED socket does carry it, and this
        session already runs that socket for the preflight substitute, so
        the sizes are reachable at zero extra venue cost -- they were
        simply never written down.

        STRICTLY OBSERVATIONAL. Nothing reads this but the log. It takes no
        decision, places no order and cannot fail the step: any error is
        recorded as a reason and the step proceeds.
        """
        #: the INSTANCE DICT, not getattr. The runner assigns
        #: `t.ws_book = auth_book` itself, so the instance dict is exactly
        #: where it lives, and reading it directly cannot trip a
        #: transport's guarded `__getattr__` (the execution fake asserts on
        #: unexpected attribute access, by design). An observational field
        #: must not be able to raise through a guard it has no business
        #: touching.
        try:
            bk = vars(self.t).get("ws_book")
        except BaseException:                                  # noqa: BLE001
            bk = None
        if bk is None:
            return {"read": False, "reason": "NO_AUTH_BOOK"}
        try:
            snap = bk.snapshot(self.market)
        except BaseException as exc:                           # noqa: BLE001
            return {"read": False, "reason": type(exc).__name__}
        if not isinstance(snap, Mapping):
            return {"read": False, "reason": "NO_SNAPSHOT"}
        return depth_from_snapshot(snap)

    def fees(self) -> Dict[str, Any]:
        """The venue's own commission on each of our orders, read back."""
        total, per, unread, cached, prov = D(0), {}, [], [], {}
        #: INDEPENDENT V1 ONLY (None otherwise: nothing below changes). A
        #: NEGATIVE commission is not a stated commission (it would be
        #: added to the net as a credit), and a read-back made here is
        #: offered to the executor as the order's commission evidence
        #: (`Btc5mExecutor.independent_note_fee_evidence`: no extra read).
        _ind = (getattr(self.ex, "independent_note_fee_evidence", None)
                if X.independent_v1_on() else None)
        _noted: Dict[str, Any] = {}
        for coid, r in sorted(self.ex.orders().items()):
            vid = r.get("venue_order_id")
            if not vid or r.get("market") != self.market:
                continue
            #: START LATENCY (2026-12-04, 1515z started 37.6s late). This
            #: loop made one GET per order through the shared 1.5 rps
            #: limiter, on the critical path between the window boundary
            #: and the next window's preflight: 44 orders cost ~42s. An
            #: order the executor already read to TERMINAL (FILLED or
            #: CANCELLED -- a state only a venue read can set) carries the
            #: venue's own cumulative commission from that same read, and
            #: a terminal order's commission cannot change. Reuse exactly
            #: that venue value; anything else is still read back.
            #: Only `venue_fees_terminal` qualifies: the fee stated by the
            #: very read that found the order terminal (see
            #: `Btc5mExecutor._read`). A fee from an earlier, non-terminal
            #: read, or a terminal read without a readable fee, is NOT
            #: evidence and the order is read back as before.
            _cf = _dec(r.get("venue_fees_terminal"))
            if (r.get("state") in X.TERMINAL and _cf is not None
                    and _cf >= 0):
                per[vid] = str(_cf)
                total += _cf
                cached.append(vid)
                prov[vid] = "TERMINAL_ORDER_READ"
                continue
            prov[vid] = "REPORT_ORDER_READ"
            try:
                row = self.t.order(vid) or {}
            except BaseException:                              # noqa: BLE001
                unread.append(vid); prov[vid] = "UNREADABLE"
                continue
            fee = _dec(row.get("commissionNotionalTotalCollected"))
            if fee is None or (callable(_ind) and fee < 0):
                unread.append(vid); prov[vid] = "UNREADABLE"
                continue
            if callable(_ind):
                try:
                    _noted[vid] = _ind(coid, row)
                except BaseException as exc:                   # noqa: BLE001
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    _noted[vid] = "NOT_TAKEN:%s" % type(exc).__name__
            per[vid] = str(fee)
            total += fee
        return {"total_usd": str(total), "per_order": per,
                "unreadable": unread, "complete": not unread,
                "from_terminal_read": cached, "provenance": prov,
                #: INDEPENDENT V1 ONLY (key absent otherwise): what each
                #: read-back was taken as by the executor
                **({"commission_evidence": _noted} if callable(_ind) else {})}

    def run(self) -> Dict[str, Any]:
        st = self.start()
        if not st.get("ok"):
            self._log("L5_BTC5M_NOT_STARTED", st)
            return {"started": False, **st}
        self.trade()
        closed = self.close()
        # RECONCILE BEFORE SETTLEMENT. The venue redeems a settled position
        # and then reports no row for it, while this ledger still states
        # what was held -- so a reconciliation run AFTER `settle()` compares
        # our inventory against an empty venue and can only "agree" when we
        # held NOTHING. Observed live 2026-11-12: every zero-fill window
        # reported agrees true, and both windows that actually filled
        # (16:20z holding 0.29 UP / 0.37 DOWN, 16:25z holding 0.58 DOWN)
        # reported agrees FALSE with venue_rows empty. The check could not
        # pass in exactly the case it exists for.
        recon = self.reconcile()
        _inv = self.ex.inventory(self.market)
        _mv = None
        if (isinstance(recon, Mapping) and recon.get("read")
                and not recon.get("venue_rows")
                and _inv[C.UP]["qty"] == _inv[C.DOWN]["qty"]
                and _inv[C.UP]["qty"] != 0):
            _mv = self._matched_evidence(self.market, _inv)
            recon["matched_evidence"] = _mv
        note_close_verification(self.market, recon, _inv, self.clock(),
                                matched=_mv)
        settled = self.settle()
        #: L5_BTC5M_FAST_TAIL=ON keeps a778abd9's always-fast tail; else
        #: L5_BTC5M_NEXT_WINDOW_PREP=ON judges on the NEXT window's arm, and
        #: with both OFF this is `preopen_arming_on()` exactly as before
        if fast_tail_on() or tail_fast_for_next(self.market):
            #: PRE-OPEN ARMING: non-gating reads off the critical path
            import threading
            threading.Thread(target=self._settle_recon, daemon=True,
                             name="settle-recon-" + self.market).start()
            settle_recon = {"deferred": "BACKGROUND_THREAD"}
            recon_after = {"skipped": "PREOPEN_ARMING"}
        else:
            settle_recon = self._settle_recon()
            #: the same read AFTER settlement, kept for the record. An empty
            #: venue here is expected -- the position has been redeemed -- so
            #: this one is never what `agrees` is judged on.
            recon_after = self.reconcile()
        fees = self.fees()
        orders = self.ex.orders()
        mine = {c: r for c, r in orders.items() if r["market"] == self.market}
        pnl = _dec(settled.get("settlement_pnl")) if settled.get(
            "settled") else None
        fee_total = _dec(fees["total_usd"])
        report = {
            "market": self.market,
            "transport_armed": st.get("transport_armed"),
            "submitted": sum(1 for r in mine.values()
                             if r.get("venue_order_id")),
            "submit_uncertain": sum(1 for r in mine.values()
                                    if r["state"] == X.UNCERTAIN),
            "filled_orders": sum(1 for r in mine.values()
                                 if D(r["filled_qty"]) > 0),
            "fills_qty": str(sum((D(r["filled_qty"]) for r in mine.values()),
                                 D(0))),
            "fills_cost_usd": str(sum((D(r["filled_cost"])
                                       for r in mine.values()), D(0))),
            "cancelled": sum(1 for r in mine.values()
                             if r["state"] == X.CANCELLED),
            "would_submit_not_sent": self.would_submit,
            "submission_budget": submission_budget(),
            "close": closed, "settlement": settled, "reconcile": recon,
            #: INDEPENDENT V1 ONLY (key absent otherwise): flag UNRESOLVED
            #: with the orders not read ended, and the deadline record
            **({"independent_close": self.independent_close}
               if getattr(self, "independent_close", None) is not None else {}),
            "reconcile_after_settlement": recon_after,
            "settle_recon": settle_recon,
            "venue_fees": fees,
            #: POSITION CYCLE ONLY (key absent otherwise): the terminal
            #: verification of the opening recovery's commission and loss.
            **({"recovery_fee": self.ex.cycle_recovery_fee(self.market)}
               if os.getenv(X.POSITION_CYCLE_ENV) == "ON"
               and hasattr(self.ex, "cycle_recovery_fee") else {}),
            #: WINWIN_SURPLUS_REENTRY_V1 ONLY (key absent unless its own
            #: setting is on): what the rule sent, from the durable rows.
            **_winwin_reentry_report(mine, self.market),
            #: with `fees_in_cost` (dynamic payoff sizing) the settlement
            #: figure ALREADY carries each filled order's fee in its cost
            #: (`Btc5mExecutor.inventory`); subtracting the venue's
            #: commission again counted a taker fee twice (2026-12-15)
            "settled_net_usd": _settled_net(pnl, fees, settled),
            #: PER STRATEGY, and EXACT rather than apportioned: every
            #: share was bought by one order belonging to one strategy,
            #: and a winning share redeems $1 whoever bought it. Fees are
            #: keyed by order id, so they attribute exactly too. Pairing
            #: is deliberately absent -- a matched pair can be one
            #: strategy's leg against another's, so `matched_qty` and
            #: `pair_cost` stay market-level facts above.
            "by_strategy": _attribution_block(self.ex, self.market,
                                              settled, fees),
            #: THE OPT-IN RECOVERY, MAKER AND TAKER SEPARATELY. Present
            #: only when this window had a recovery order, so OFF reports
            #: are unchanged.
            **_recovery_block(self.ex, self.market, settled, fees),
            #: EVERY ORDER, ONE ROW. Observed 2026-11-21: the report
            #: said 20 cancelled while the step lines named seven, and
            #: nothing showed how each order ended or that it went out
            #: post-only. `cancel_requested` separates the cancels this
            #: lane sent from the ones the venue ended by itself.
            "orders": order_table(mine),
            #: OPPORTUNITIES LOST TO AN EXHAUSTED SHARED BUDGET.
            #:
            #: The four lanes are separate processes competing for one
            #: reservation, so the room goes to whichever ASKS FIRST --
            #: not to the best expected value. That is first-come-first-
            #: served, and it is neither equal allocation nor EV
            #: allocation. Before changing it, measure whether it costs
            #: anything: these are the orders a lane wanted, was
            #: authorized to place, and could not fund because a sibling
            #: had the room.
            #:
            #: A high count with high rejected EV is the case for
            #: cross-lane allocation. A count near zero means arrival
            #: order never mattered and the work would be wasted.
            "budget_exhausted": _budget_exhausted(self.events),
            #: ADAPTIVE COMPLETION per-window summary; absent unless the
            #: window's STEP lines carried the arm (flag unset: unchanged).
            **adaptive_completion_window_summary(self.events, mine),
            #: WIN-WIN accumulation verdict summary (absent when unused)
            **winwin_trace_window_summary(self.events),
            **({"ab_arm": X.current_ab_arm()}
               if X.current_ab_arm() is not None else {}),
            **({"size_arm": WWS.SIZE_STATE["arm"],
                "open_qty": str(WWS.SIZE_STATE["open_qty"]),
                **size_open_summary(self.events, mine)}
               if WWS.SIZE_STATE.get("arm") is not None else {}),
            "labels": (
                "venue-confirmed orders and fills only. settled_net_usd is "
                "settlement arithmetic on confirmed fills minus the venue's "
                "own commission; it is REALIZED once the venue credits the "
                "redemption. would_submit_not_sent counts decisions a "
                "disarmed transport did not send: they are not trades."),
        }
        os.makedirs(os.path.dirname(self.marker()), exist_ok=True)
        with open(self.marker(), "w") as fh:
            json.dump(report, fh, default=str, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        self._log("L5_BTC5M_SESSION_REPORT", report)
        return report


def _settle_recon_hook(sess: "Session", ref: Any,
                       fetch: Callable[[str], Any]
                       ) -> Callable[[str], Dict[str, Any]]:
    """READ-ONLY venue settle/strike check (l5_btc5m_settle_recon) bound to
    this session's clock, log and reference series. Check only."""
    from src import l5_btc5m_settle_recon as SR

    def run(market: str) -> Dict[str, Any]:
        ws = window_start(market).timestamp()
        return SR.reconcile(market, window_start=ws,
                            window_end=ws + WINDOW_S, series=ref.series(),
                            series_fn=ref.series, now=sess.clock(),
                            fetch=fetch, sleep=sess.sleep, log=sess._log)
    return run


def _stop_inventory(ex: Any) -> Dict[str, Any]:
    """What the durable ledger holds once a stop has cancelled everything:
    orders whose state is not terminal, the executor's own halt, and the
    filled inventory still awaiting the venue's settlement. `readable`
    False when any part could not be read (never an empty answer)."""
    out: Dict[str, Any] = {"readable": False, "non_terminal_orders": None,
                           "executor_halted": None,
                           "pending_settlement": None, "inventory": {}}
    try:
        out["executor_halted"] = ex.halted_reason
        out["non_terminal_orders"] = sum(
            1 for r in ex.orders().values()
            if r.get("state") in X.OPEN)
        pend = list(ex.pending_settlement())
        out["pending_settlement"] = pend
        for m in pend:
            out["inventory"][m] = {
                side: {"qty": str(leg["qty"]), "cost": str(leg["cost"])}
                for side, leg in ex.inventory(m).items()}
        out["readable"] = True
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        out["error"] = type(exc).__name__
    return out


def boundary_stop_step(ex: Any, emit: Callable[[str, Any], None], *,
                       now: dt.datetime,
                       halt: Optional[Callable[[], Mapping[str, Any]]] = None
                       ) -> Optional[Dict[str, Any]]:
    """BETWEEN WINDOWS: act on a requested boundary stop, or return None.

    Called only where no window is being worked (the window that was
    active has already been closed by its own session, which cancels by
    exact id and re-reads every order; a close that was not clean has
    already latched HALTED before this is reached).

    It can only reduce: the durable state goes ARMED -> MONITOR (a latch
    or MONITOR is left exactly as it is), so `persistent_gate` refuses
    every later window and re-arming needs a new boot through the whole
    ceremony. Any order of ours the ledger still shows working is
    cancelled by exact id through the executor's own `end_of_window`.

    Returns {"exit": bool, ...}. `exit` is True for a SIGTERM, when the
    lane is not configured to stay resident while disarmed, and whenever
    the disarm could not be written or read back (never resident while
    possibly still ARMED)."""
    req = BSTOP.requested()
    if req is None:
        return None
    #: THE HALT FIRST, AND IT WINS. If the watchdog's record is asserted
    #: or unreadable while this lane is ARMED, this is the SAME latch and
    #: unwind the trading loop performs at this point -- not a disarm to
    #: MONITOR. The stop never stands in front of a halt.
    wd: Optional[Dict[str, Any]] = None
    if halt is not None:
        try:
            wd = dict(halt() or {})
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            wd = {"ok": False,
                  "reason": "HALT_UNREADABLE:%s" % type(exc).__name__}
        if not wd.get("ok"):
            _st0 = PMODE.read_state()
            if _st0.get("ok") and _st0.get("state") == PMODE.ARMED:
                PMODE.write_state(PMODE.HALTED,
                                  why="WATCHDOG:%s" % wd.get("reason"),
                                  now=now)
                unwound = ex.stop(reason="WATCHDOG:%s" % wd.get("reason"),
                                  now=now)
                emit("L5_BTC5M_PERSISTENT_HALTED",
                     {"reason": wd.get("reason"), "source": "WATCHDOG",
                      "stop": unwound, "during": "BOUNDARY_STOP",
                      "utc": now.isoformat()})
                SREQ.finalize(False, {"reasons": [
                    "HALT:%s" % wd.get("reason")]}, now)
                res = {"stop": req, "latched": True, "exit": True,
                       "clean": False, "halt": wd,
                       "stop_state": SREQ.STOPPED_UNCLEAN,
                       "utc": now.isoformat()}
                emit("L5_BTC5M_BOUNDARY_STOP",
                     dict(res, phase="BETWEEN_WINDOWS"))
                return res
    SREQ.transition(SREQ.STOPPING_AFTER_WINDOW,
                    {"phase": "BETWEEN_WINDOWS"}, now)
    out: Dict[str, Any] = {"stop": req, "state_before": None,
                           "state_after": None, "disarm_written": None,
                           "own_live_orders_before": None,
                           "own_live_orders_after": None,
                           "cancel_sweep": [], "can_submit": False}
    disarmed = False
    try:
        st = PMODE.read_state()
        out["state_before"] = st.get("state") if st.get("ok") \
            else "UNREADABLE:%s" % st.get("reason")
        if st.get("ok") and st.get("state") == PMODE.ARMED:
            w = PMODE.write_state(PMODE.MONITOR,
                                  why="BOUNDARY_STOP:%s" % req.get("source"),
                                  now=now)
            out["disarm_written"] = bool(w.get("ok"))
        after = PMODE.read_state()
        out["state_after"] = after.get("state") if after.get("ok") \
            else "UNREADABLE:%s" % after.get("reason")
        #: no state file configured at all is the bounded (non-persistent)
        #: campaign: there is no ARMED to remove
        disarmed = (after.get("ok") and after.get("state") != PMODE.ARMED) \
            or after.get("reason") == "STATE_PATH_UNSET"
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        out["state_error"] = type(exc).__name__
    try:
        live = ex.live_orders()
        out["own_live_orders_before"] = len(live)
        if live and getattr(ex, "transport", None) is not None:
            for m in sorted({r["market"] for r in live.values()}):
                r = ex.end_of_window(m)
                out["cancel_sweep"].append({
                    "market": m,
                    "cancelled": len(r.get("cancelled") or ()),
                    "filled": len(r.get("filled") or ()),
                    "not_confirmed": len((r.get("still_open") or [])
                                         + (r.get("unresolved") or []))})
        out["own_live_orders_after"] = len(ex.live_orders())
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        out["orders_error"] = type(exc).__name__
    out["clean"] = out["own_live_orders_after"] == 0
    out["disarmed"] = bool(disarmed)
    #: STOPPED_CLEAN NEEDS POSITIVE EVIDENCE FOR EVERY PART: disarmed (read
    #: back), every own order terminal by exact-id cancel and venue
    #: re-read, the ledger readable with no non-terminal order and no
    #: executor halt, no latch, and (where read) the watchdog's halt
    #: clear. Inventory still awaiting settlement is REPORTED, not a
    #: failure: the window just ended and settlement continues as always.
    recon = _stop_inventory(ex)
    out["reconciliation"] = recon
    not_confirmed = sum(int(c.get("not_confirmed") or 0)
                        for c in out["cancel_sweep"])
    why: List[str] = []
    if not disarmed:
        why.append("NOT_DISARMED:%s" % out["state_after"])
    if out["state_after"] in PMODE.LATCHED:
        why.append("LANE_LATCHED:%s" % out["state_after"])
    if wd is not None and not wd.get("ok"):
        why.append("HALT:%s" % wd.get("reason"))
    if out.get("orders_error") or out["own_live_orders_after"] != 0 \
            or not_confirmed:
        why.append("OWN_ORDERS_NOT_CONFIRMED_CANCELLED:%s"
                   % (out.get("orders_error")
                      or out["own_live_orders_after"]))
    if not recon["readable"]:
        why.append("INVENTORY_UNREADABLE")
    elif recon["non_terminal_orders"] or recon["executor_halted"]:
        why.append("LEDGER_NOT_RECONCILED:%s" % (
            recon["executor_halted"] or recon["non_terminal_orders"]))
    #: THE VENUE'S OWN ANSWER (owner decision 2026-12-16): STOPPED_CLEAN
    #: also needs none of our orders in the venue's open list and every
    #: held market verified against its position rows, by the campaign's
    #: existing `Session._verify_unsettled`. An own order still open AT
    #: THE VENUE is unclean (the halt path below); a venue that could not
    #: be read or does not agree is STOPPED_UNRECONCILED, reasons given.
    vrec = SRECON.venue_reconciliation(ex, Session, now=now,
                                       market_prefix=X.MARKET_PREFIX)
    out["venue_reconciliation"] = vrec
    why.extend(vrec["unclean"])
    out["unclean_reasons"] = why
    out["latched"] = False
    if why:
        #: UNCLEAN FALLS INTO THE EXISTING HALT PATH: the same latch and
        #: unwind a not-clean close gets. Never over an existing latch
        #: (its record is the owner's evidence) and never over a state
        #: that could not be read.
        try:
            _st1 = PMODE.read_state()
            if _st1.get("ok") and _st1.get("state") not in PMODE.LATCHED:
                _why = "BOUNDARY_STOP_UNCLEAN:%s" % why[0]
                PMODE.write_state(PMODE.HALTED, why=_why, now=now)
                out["latched"] = True
                try:
                    out["unwind"] = ex.stop(reason=_why, now=now)
                except BaseException as exc:                   # noqa: BLE001
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    out["unwind"] = {"ok": False,
                                     "error": type(exc).__name__}
                emit("L5_BTC5M_PERSISTENT_HALTED",
                     {"reason": _why, "source": "BOUNDARY_STOP",
                      "stop": out["unwind"], "utc": now.isoformat()})
            elif _st1.get("ok"):
                out["latched"] = True
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            out["latch_error"] = type(exc).__name__
    out["stop_state"] = SREQ.finalize(not why, {
        "reasons": why, "disarmed": bool(disarmed),
        "own_live_orders_after": out["own_live_orders_after"],
        "cancel_not_confirmed": not_confirmed,
        "pending_settlement": recon.get("pending_settlement"),
        "inventory": recon.get("inventory"),
        "venue_reconciliation": vrec}, now,
        unreconciled=vrec["unreconciled"])
    # A locally empty order ledger alone cannot certify a clean stop.
    out["ledger_orders_clear"] = out["clean"]
    out["clean"] = (out["ledger_orders_clear"] and not why and not vrec["unreconciled"]
                    and vrec["read"] is True and out["stop_state"] == SREQ.STOPPED_CLEAN)
    out["exit"] = bool(req.get("source") == BSTOP.SOURCE_SIGTERM
                       or not disarmed or not resident_when_disarmed())
    out["utc"] = now.isoformat()
    emit("L5_BTC5M_BOUNDARY_STOP", dict(out, phase="BETWEEN_WINDOWS"))
    return out


def main() -> int:            # pragma: no cover - the service entrypoint
    from src import l5_btc_reference as REF
    from src import l5_series_registry as REG
    from src import l5_pmus_transport as T
    #: SETTINGS FINGERPRINT (reporting only; hashes, counts and names, never
    #: a value): the two digests the admission preflight prints for a lane
    #: variable set, taken by the same code over this process's own
    #: settings. Logged once, FIRST, before anything below can arm. It
    #: reads the environment only and cannot stop the lane.
    settings_fingerprint_line()
    #: SHADOW MEASUREMENT ONLY: time the signed calls this process makes
    #: anyway. Unset (the default): the transport's door is untouched.
    if OSTREAM.mode()["mode"] == OSTREAM.MODE_SHADOW:
        T.REQUEST_OBSERVER = REQUEST_RTT.note
    market = (os.getenv(X.MARKET_ENV) or "").strip()
    #: WINDOW-BOUNDARY STOP (L5_BTC5M_BOUNDARY_STOP=ON only). Unset: no
    #: handler is installed, nothing is emitted, SIGTERM is as before.
    if BSTOP.enabled():
        emit("L5_BTC5M_BOUNDARY_STOP", dict(
            BSTOP.install(), phase="BOOT", stop=BSTOP.requested(),
            #: 1 means this interpreter IS the container's init process,
            #: so the platform's SIGTERM is delivered to it directly
            pid=os.getpid()))
    root = (os.getenv(AUTH.LEDGER_ENV) or "/state/btc5m/auth.jsonl")
    root = os.path.dirname(root)
    #: THE DURABLE STOP RECORD (switch ON only). Read once, before anything
    #: could arm: an acknowledged stop survives this restart whether or
    #: not the watchdog still publishes the request, and only the owner's
    #: resume token for a NEW campaign id removes it.
    if BSTOP.enabled():
        SREQ.configure(SREQ.default_path(root), emit)
        _pst = PMODE.read_state()
        SREQ.boot(dt.datetime.now(UTC), lane_latched=(
            False if (_pst.get("ok") and _pst.get("state")
                      not in PMODE.LATCHED)
            or _pst.get("reason") == "STATE_PATH_UNSET" else True))
    ledger = (os.getenv(LEDGER_ENV) or os.path.join(root, "btc5m_ledger.json"))
    # The executor's live-order bound follows the entry rule: 2 as before,
    # and in ACCUMULATE whatever `L5_BTC5M_MAX_RESTING_ENTRIES` allows, so
    # the controller's plan is not silently clipped by a smaller bound.
    #: `ev_waiver_fn` is the behaviour probe's ONLY entry into the executor.
    #: It is a read: with no `L5_BTC5M_BEHAVIOUR_PROBE` document set it
    #: returns "not present" and nothing about a step changes.
    ex = X.Btc5mExecutor(None, ledger,
                         max_live_orders=X.live_order_bound(),
                         ev_waiver_fn=PROBE.evaluate,
                         accum_arm_fn=PROBE.accumulation_arm)
    #: the account-level aggregate verdict (other lanes' records, read
    #: here). Consulted by the executor only when
    #: L5_ACCOUNT_AGGREGATE_RESERVATION=1; off, it is never called.
    ex.account_aggregate = account_aggregate
    port = (os.getenv(FILLS_PORT_ENV) or "").strip()
    #: RUNTIME ARM broker (L5_BTC5M_RUNTIME_ARM=ON only; None otherwise)
    _rt = (RTARM.Broker(ledger=RTARM.UsedLedger(
        os.path.join(root, RTARM.LEDGER_NAME)), emit=emit)
        if RTARM.enabled() else None)
    if port:
        if _rt is None:
            serve_fills(ex, int(port))
        else:
            serve_fills(ex, int(port), runtime_arm=_rt)
    #: THE FEED FOR THIS LANE'S ASSET. One Reference polls one index
    #: series; the asset and its index symbol come from the one registry
    #: table, together, because an index that did not belong to the asset
    #: would price the wrong thing while looking healthy. BTC resolves to
    #: btc/BRTI, so the existing lane is unchanged; ETH/SOL/XRP were
    #: reporting p_up null with UNEXPECTED_INDEX purely because this
    #: construction could only ever ask for Bitcoin's.
    _row = REG.BY_STRATEGY[X.STRATEGY]
    if ASPEC.is_explicit():
        #: AN EXPLICIT ASSET SPEC MUST AGREE WITH THE STRATEGY'S SERIES. The
        #: strategy (L5_5M_STRATEGY) owns the prefix/coid/origin; a spec for
        #: any other series would trade one market while pricing another.
        if ASSET_SPEC.market_prefix != X.MARKET_PREFIX or \
                float(ASSET_SPEC.window_s) != float(_row.horizon_s):
            raise SystemExit(
                "L5_ASSET_SPEC=%s does not match strategy %s (%s): refusing"
                % (ASSET_SPEC.key, X.STRATEGY, X.MARKET_PREFIX))
        ref = ASPEC.make_reference(ASSET_SPEC, btc_factory=REF.Reference)
    else:
        ref = REF.Reference(window_s=WINDOW_S, asset=_row.asset,
                            index_symbol=_row.index_symbol)
    print("L5_BTC5M_REFERENCE %s" % {
        "strategy": X.STRATEGY, "asset": _row.asset,
        "index_symbol": _row.index_symbol, "window_s": WINDOW_S}, flush=True)

    #: what the ledger load restated from recorded venue prices (once)
    emit("L5_BTC5M_FILL_COST_RESTATED", {
        "rows": list(getattr(ex, "fill_cost_restatements", []) or [])})

    # DURABLE SETTLEMENT RETRY (opt-in, L5_BTC5M_SETTLE_RETRY=ON). Built
    # before recovery so conflict holds from before a restart apply to it.
    if SRETRY.enabled():
        def _own(slug: str) -> Optional[str]:
            ws_ = window_start(slug).timestamp()
            return SRETRY.own_outcome(ref.series(), ws_, ws_ + WINDOW_S)
        SRETRY.ACTIVE = SRETRY.SettleRetry(
            ledger + ".settle_retry.json",
            read_settlement=lambda slug: T.PmusTransport(
                market_slug=slug, series=X.STRATEGY).settlement(slug),
            read_public=lambda slug: SRETRY.public_outcome(REF._http_json(
                "%s/v1/market/slug/%s" % (GATEWAY, slug)), slug),
            own_outcome=_own, log=emit)
        SRETRY.ACTIVE.start()
        emit(SRETRY.EVENT, {"phase": "STARTED",
                            "held": sorted(SRETRY.held_markets())})

    # SETTLEMENT RECOVERY, before the first window. A window whose process
    # died in the middle never recorded its settlement, and that market's
    # filled cost keeps counting against the account cap until it does --
    # which on 2026-11-12 cost the ladder its two outermost rungs on every
    # window of the evening. GET only; records the venue's own settlementPx.
    try:
        rec = recover_settlements(
            ex, lambda slug: T.PmusTransport(market_slug=slug, series=X.STRATEGY))
        emit("L5_BTC5M_SETTLEMENT_RECOVERY", rec)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        emit("L5_BTC5M_SETTLEMENT_RECOVERY", {"error": type(exc).__name__})

    # THE LAST WINDOW THAT SENT ORDERS, one row per order, from the durable
    # ledger. Read-only and local: no venue call. It is what lets an
    # earlier window's cancels be told apart (ours vs the venue's) after
    # the process that traded it has gone.
    try:
        emit("L5_BTC5M_LAST_TRADED_WINDOW_ORDERS", last_traded_orders(ex))
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        emit("L5_BTC5M_LAST_TRADED_WINDOW_ORDERS",
             {"error": type(exc).__name__})

    # THE AUTHENTICATED BOOK FEED, subscribed to the 5-minute series. It is
    # what lets `book_readable` survive the venue's early-window 404s, via
    # the transport's existing `_ws_book_substitute`. Daemon thread,
    # read-only, no order path.
    auth_book = None
    try:
        from src import l5_pmus_auth_book as AB
        auth_book = AB.AuthBook(slugs_fn=wanted_5m_slugs,
                               window_s=WINDOW_S).start()
        emit("L5_BTC5M_AUTH_BOOK", {"started": True,
                                    "series": X.MARKET_PREFIX})
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        emit("L5_BTC5M_AUTH_BOOK", {"started": False,
                                    "why": type(exc).__name__})

    # THE PRIVATE ORDER STREAM (L5_BTC5M_PRIVATE_ORDER_STREAM /
    # ..._SHADOW, both default off; see src/l5_btc5m_order_stream.py). A
    # HINT source for L5_BTC5M_OWN_FILL_WAKE, or in SHADOW a health log
    # only. Daemon thread, read-only, no order path, no REST request.
    # Started here so it also runs while the lane is resident and
    # disarmed. With neither variable set this logs and does nothing.
    try:
        OSTREAM.boot(emit)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        emit(OSTREAM.KIND_BOOT, {"started": False,
                                 "why": type(exc).__name__})

    def one_window(slug: str, max_windows: int,
                   settle_wait_s: float = SETTLE_WAIT_S
                   ) -> Dict[str, Any]:
        # THE EXECUTOR'S OWN LOCK NAMES THIS WINDOW. `arming_refusal`
        # refuses every submission unless `L5_BTC5M_MARKET` is set AND
        # equals the market being traded -- an ADDITIONAL lock in front of
        # the authorization claim. A campaign deliberately leaves that
        # variable empty so the runner can take its windows from the
        # owner's approval, which made the two incompatible: observed live
        # 2026-11-12 15:42Z, the controller chose OPEN_FAVORITE at 0.76,
        # 0.80, 0.82, 0.85 and every one was refused MARKET_NOT_CONFIGURED.
        #
        # Naming the current window here keeps the lock's meaning exactly:
        # at any instant it names ONE market, the one this session is
        # running, and it is narrowed per window rather than widened. What
        # AUTHORIZES the window is unchanged -- the owner's approval
        # enumerating it, and the per-order claim.
        #: from here until the loop has dealt with this window a SIGTERM
        #: only sets the stop flag (switch off: an unread boolean)
        BSTOP.set_active(True)
        prev = os.environ.get(X.MARKET_ENV)
        os.environ[X.MARKET_ENV] = slug
        X.set_ab_arm(ab_arm_for_market(slug) if X.ab_alternate_on() else None)
        WWS.set_size_arm(size_arm_for_market(slug) if WWS.size_alternate_on() else None)
        try:
            return _run_one(slug, max_windows, settle_wait_s)
        finally:
            X.set_ab_arm(None)
            WWS.set_size_arm(None)
            if prev is None:
                os.environ.pop(X.MARKET_ENV, None)
            else:
                os.environ[X.MARKET_ENV] = prev

    def _run_one(slug: str, max_windows: int,
                 settle_wait_s: float = SETTLE_WAIT_S) -> Dict[str, Any]:
        _prep = take_prepared(slug) if prepared_preflight_on() else {}
        t = (_prep.get("transport")
             or T.PmusTransport(market_slug=slug, series=X.STRATEGY))
        # the socket stands in for a 404ing REST book, exactly as it does
        # for BTC15m. None leaves the old behaviour: the 404 simply fails.
        if auth_book is not None:
            t.ws_book = auth_book
        ex.transport = t
        sess = Session(
            market=slug, executor=ex, transport=t, root=root,
            book_fn=public_book,
            p_fn=lambda m, ws, now: ref.estimate(m, ws, now),
            risk_fn=lambda now, own: account_risk(
                url=(os.getenv(RISK_URL_ENV) or "").strip(), now=now,
                own_unaccounted=own,
                own_pending=lambda: own_pending_reserve_context(ex, now)),
            halt_fn=lambda: shared_halt(
                (os.getenv(HALT_URL_ENV) or "").strip()),
            max_windows=max_windows,
            settle_wait_s=settle_wait_s)
        sess.settle_recon_fn = _settle_recon_hook(sess, ref, REF._http_json)
        if _prep.get("pf") is not None:
            sess.prepared_preflight = _prep["pf"]
        OSTREAM.attach(sess)          # no stream, or SHADOW: nothing
        try:
            return sess.run()
        finally:
            OSTREAM.detach(sess)

    # WHICH WINDOWS. Either the ONE the owner named, which is the original
    # behaviour and the default, or -- only when the owner opts in -- every
    # window the owner's own approval document ENUMERATES. This runner can
    # neither add to that list nor invent a window.
    plan = {"markets": [market] if market else [], "max_windows": 1,
            "source": "L5_BTC5M_MARKET"}
    if not market and (os.getenv(CAMPAIGN_ENV) or "").strip() == "ON":
        got = approved_markets(dt.datetime.now(UTC))
        plan = {"markets": got["markets"],
                "max_windows": got["max_windows"] or 1,
                "source": "OWNER_APPROVAL_WINDOW_STARTS",
                "why": got["why"]}
    # WILL THE BUDGET REACH THE LAST APPROVED WINDOW? Stated here,
    # before the first one, rather than discovered at window 7.
    reach = budget_reach(len(plan["markets"]) or 1,
                         X.live_order_bound())
    emit("L5_BTC5M_PLAN", dict(plan, budget_reach=reach,
                               utc=dt.datetime.now(UTC).isoformat()))

    #: THE EFFECTIVE CONFIGURATION, EMITTED BEFORE THE ARMING GATE.
    #:
    #: WHY IT HAD TO EXIST. On 2026-11-17 this lane exited at boot with
    #: ENVELOPE_EXPIRED -- code 0, a designed dead-man -- which Railway
    #: reports as CRASHED. It has been down since. Asking "is bounded
    #: repetition actually enabled in production?" was then unanswerable
    #: from outside: the variables are present but their VALUES are
    #: redacted to anything but a session token, and the lane exits
    #: before it writes a single step report, so no effective-parameter
    #: record ever reached the log.
    #:
    #: That is the whole point of placing it HERE, ahead of the arming
    #: ceremony: the case where the configuration most needs reading is
    #: exactly the case where the process is about to stop.
    #:
    #: IT PRINTS WHAT THE EXECUTOR WOULD RESOLVE, not what the dataclass
    #: defaults to -- `effective_params` after the env readers, so a
    #: default and a deployed value can be told apart. Probabilities are
    #: reported as SET or NOT SET rather than by value: whether the gate
    #: can run is the operational fact, and the numbers themselves are
    #: the owner's.
    #:
    #: REPORTING ONLY. It reads no venue, writes nothing, and runs before
    #: anything is armed.
    try:
        _ep = ex.effective_params()
        emit("L5_BTC5M_EFFECTIVE_CONFIG", {
            "entry_mode": X.entry_mode(),
            "straddle_repeat_enabled": X.straddle_repeat_enabled(),
            "straddle_max_side_usd": str(X.straddle_max_side_usd()),
            "straddle_max_unmatched_usd":
                str(X.straddle_max_unmatched_usd()),
            #: the book-relative / requote / loss-ceiling settings, read
            #: off the SAME effective params the controller is handed, so
            #: "is the requote actually on in production?" is answerable
            #: from the log and a clamped value shows as what it became.
            "clip_usd": str(_ep.clip_usd),
            "straddle_book_relative": bool(_ep.straddle_book_relative),
            "straddle_pair_ceiling": str(_ep.straddle_pair_ceiling),
            "straddle_join_ticks": int(_ep.straddle_join_ticks or 0),
            "straddle_reprice_ticks_per_clip":
                int(_ep.straddle_reprice_ticks_per_clip or 0),
            "straddle_requote_ticks": int(_ep.straddle_requote_ticks or 0),
            "straddle_one_sided_control":
                bool(_ep.straddle_one_sided_control),
            "straddle_max_completed_pair_cost":
                str(_ep.straddle_max_completed_pair_cost),
            "straddle_ev_basis": str(_ep.straddle_ev_basis or ""),
            "straddle_fill_edge_per_share": (
                None if _ep.straddle_fill_edge_per_share is None
                else str(_ep.straddle_fill_edge_per_share)),
            "straddle_pace_side_cap": bool(_ep.straddle_pace_side_cap),
            #: whether the owner's campaign loss halt is SET and readable,
            #: never its contents; the verdict is in every step report
            "campaign_loss_halt": (
                "NOT_SET" if X.campaign_loss_halt_doc() is None else
                "UNREADABLE" if not isinstance(X.campaign_loss_halt_doc(),
                                               dict) else "SET"),
            "straddle_stop_adding_heavy_underdog":
                bool(_ep.straddle_stop_adding_heavy_underdog),
            "straddle_heavy_underdog_margin":
                str(_ep.straddle_heavy_underdog_margin),
            "straddle_entry_bid_band": "%s:%s" % (
                _ep.straddle_entry_bid_min, _ep.straddle_entry_bid_max),
            "straddle_leg_max_age_s": float(_ep.straddle_leg_max_age_s or 0),
            #: whether a behaviour-probe document is SET, never what it
            #: says. Whether it is valid is judged per step, against the
            #: market being stepped, and reported in that step's report.
            "behaviour_probe_document_set": bool(
                (os.environ.get(PROBE.DOC_ENV) or "").strip()),
            "behaviour_probe_campaign_document_set":
                PROBE.campaign_configured(),
            "straddle_max_window_loss_usd":
                str(_ep.straddle_max_window_loss_usd),
            "straddle_completion_pair_cost":
                str(_ep.straddle_completion_pair_cost),
            "straddle_fill_model_measured":
                bool(_ep.straddle_fill_model_measured),
            "max_resting_entries": getattr(_ep, "max_resting_entries", None),
            "live_order_bound": X.live_order_bound(),
            "account_cap_usd": (None if X.account_cap() is None
                                else str(X.account_cap())),
            "account_lanes": X.account_lanes(),
            "max_exposure_usd": str(_ep.max_exposure_usd),
            "no_new_entry_after_s": _ep.no_new_entry_after_s,
            "min_complement_shares": str(_ep.min_complement_shares),
            #: set / not set, never the value
            "p_pair_natural_set": _ep.straddle_p_pair_natural is not None,
            "p_complete_set": _ep.straddle_p_complete is not None,
            "p_lone_win_set": _ep.straddle_p_lone_win is not None,
            "inventory_ranking": X.inventory_ranking_enabled(),
            "taker_completion": X.taker_completion_allowed(),
            #: OPENING CANDIDATE switches (key absent when none is set)
            **({"open_candidate": X._MH().open_candidate_doc()}
               if X._MH().open_candidate_doc() is not None else {}),
            #: EXECUTION CORRECTIONS as RESOLVED by the code (key absent
            #: unless one of the three newest switches is set)
            **execution_resolution_doc(),
            #: the newest default-off switches AS RESOLVED (absent unset)
            **newest_switches_doc(),
            #: WINWIN_SURPLUS_REENTRY_V1: its own setting, only when set
            **({"cycle_winwin_reentry": os.environ[X.CYCLE_REENTRY_ENV]}
               if os.environ.get(X.CYCLE_REENTRY_ENV) not in (None, "") else {}),
            "labels": ("what the executor WOULD resolve this window, "
                       "emitted before the arming gate so it is on the "
                       "record even when the lane exits at boot. "
                       "Reporting only."),
        })
    except BaseException as _exc:                              # noqa: BLE001
        if isinstance(_exc, (KeyboardInterrupt, SystemExit)):
            raise
        #: an observable must never stop a lane from starting -- or from
        #: refusing to
        emit("L5_BTC5M_EFFECTIVE_CONFIG",
             {"error": type(_exc).__name__})
    if reach.get("ok") is False:
        emit("L5_BTC5M_BUDGET_SHORT", reach)

    #: ============ THE OWNER'S ARMING CEREMONY, ONCE AT STARTUP ========
    #:
    #: `may_submit` has always required the durable state to be ARMED and
    #: nothing ever wrote it, so configuring an envelope made this lane
    #: unable to submit at all -- permanently, because MONITOR is the
    #: birth state and no path left it.
    #:
    #: THE AUTHORIZATION IS NOT NEW AND NOT HERE. It is the same two
    #: documents the existing ceremony already sets: the standing
    #: envelope and the campaign approval. `PMODE.arm` re-derives every
    #: limit from them rather than restating any, so this adds no second
    #: arming mechanism and no figure that could drift from the document
    #: that authorized it.
    #:
    #: It runs where the state file is -- inside this process, on the
    #: volume -- because an operator ceremony running elsewhere cannot
    #: write it. Idempotent for the identical pair, so a restart finds
    #: itself ARMED and proceeds; a latch refuses here as everywhere.
    #:
    #: With no envelope configured this is skipped entirely and the
    #: bounded campaign below is byte-for-byte what it always was.
    #: THE OWNER'S LATCH RESET, IF ONE IS SET -- before the ceremony, never
    #: instead of it. It can only move a latch to MONITOR, and only while
    #: this lane cannot submit, so a reset and an arming never share a boot.
    try:
        _reset = clear_latch_if_owner_asked(ex, dt.datetime.now(UTC))
        if _reset is not None:
            emit("L5_BTC5M_LATCH_RESET", _reset)
    except BaseException as _exc:                              # noqa: BLE001
        if isinstance(_exc, (KeyboardInterrupt, SystemExit)):
            raise
        emit("L5_BTC5M_LATCH_RESET", {"ok": False, "cleared": False,
                                      "reason": "RESET_FAILED:%s"
                                      % type(_exc).__name__})
    #: WHAT IS STORED, SAID AT EVERY BOOT WHATEVER THE ENVELOPE SAYS. A
    #: latch used to be read only once a valid envelope was presented, so
    #: a lane could rest "disarmed" for days carrying a STOPPED that would
    #: refuse the next campaign -- and did, on 2026-11-20.
    try:
        emit("L5_BTC5M_STORED_STATE", PMODE.stored_state_report())
    except BaseException as _exc:                              # noqa: BLE001
        if isinstance(_exc, (KeyboardInterrupt, SystemExit)):
            raise
        emit("L5_BTC5M_STORED_STATE", {"readable": False,
                                       "reason": type(_exc).__name__})
    _armed: Any = None
    _ceremony: Any = None
    #: PRE-ARM REFUSED, STAYING RESIDENT (L5_BTC5M_RESIDENT_WHEN_DISARMED=YES
    #: only). Before, a pre-arm refusal always ended the process, which also
    #: took down the read-only fills registry the publisher's cost
    #: attestation reads -- so the campaign's last traded window stayed at
    #: the $1 bound (SIBLING_FEED_UNREACHABLE), the snapshot stayed
    #: UNRECONCILED, and the next pre-arm refused on exactly that: a
    #: deadlock (2026-12-15, 0240Z). With the switch on, a refusal skips the
    #: arming ceremony ENTIRELY (nothing is written, nothing can arm in this
    #: boot) and the lane idles disarmed in the loop below, serving the
    #: registry. Re-arming still needs a fresh boot through every gate.
    _prearm_refused = False
    #: A BOUNDARY STOP ALREADY IN FORCE AT BOOT (the stop file is still on
    #: the volume): this boot runs NO arming ceremony, exactly like a
    #: pre-arm refusal. Default off: `requested()` is None.
    if BSTOP.requested() is not None:
        emit("L5_BTC5M_NOT_ARMED", {
            "reason": BSTOP.REASON, "stop": BSTOP.requested(),
            "stop_request": SREQ.status(),
            "latch_written": False,
            "note": ("a boundary stop is in force; no arming ceremony in "
                     "this boot. A stop file must be removed; an "
                     "acknowledged watchdog stop needs the owner's resume "
                     "token for a new campaign id. Then redeploy through "
                     "every gate"),
            "resident": resident_when_disarmed()})
        if not resident_when_disarmed():
            return 0
        _prearm_refused = True
    # Do not enter persistent ARMED or standby with research switches.
    _blocked = X.blocked_open_experiments(os.environ)
    if _blocked and not _prearm_refused:
        emit("L5_BTC5M_NOT_ARMED", {
            "reason": X.EXPERIMENT_REFUSAL, "keys": list(_blocked),
            "latch_written": False, "resident": resident_when_disarmed()})
        if not resident_when_disarmed():
            return 0
        _prearm_refused = True
    # INVENTORY FIRST PROMOTION: nor with the selector in a configuration
    # it refuses.
    _cycle = (X.position_cycle_fault(os.environ, arming=True)
              if X.position_cycle_requested(os.environ) else None)
    if _cycle and not _prearm_refused:
        emit("L5_BTC5M_NOT_ARMED", {
            "reason": X.POSITION_CYCLE_INVALID, "fault": _cycle,
            "latch_written": False, "resident": resident_when_disarmed()})
        if not resident_when_disarmed():
            return 0
        _prearm_refused = True
    _iff = X.inventory_first_fault(os.environ, arming=True)
    if _iff and not _prearm_refused:
        emit("L5_BTC5M_NOT_ARMED", {
            "reason": X.INVENTORY_FIRST_INVALID, "fault": _iff,
            "latch_written": False, "resident": resident_when_disarmed()})
        if not resident_when_disarmed():
            return 0
        _prearm_refused = True
    #: RUNTIME ARM STANDBY (switch ON and staged env-disarmed only): this
    #: boot runs no ceremony and writes no ARMED; the lane waits in
    #: MONITOR for an authenticated token, and every gate below runs then.
    _rt_standby = bool(
        _rt is not None and RTARM.env_disarmed()
        and (os.getenv(PMODE.ENVELOPE_ENV) or "").strip()
        and plan["markets"] and not _prearm_refused)
    if _rt_standby:
        runtime_arm_standby_reset(dt.datetime.now(UTC))
        _rt.standby = True
        emit("L5_BTC5M_RUNTIME_ARM_STANDBY", {
            "first_window": plan["markets"][0], "latch_written": False,
            "serving_registry": bool(port),
            "utc": dt.datetime.now(UTC).isoformat()})
        _prearm_refused = True
    if (os.getenv(PMODE.ENVELOPE_ENV) or "").strip() and plan["markets"] \
            and not _prearm_refused:
        #: PRE-ARM WATCHDOG GATE: see `prearm_watchdog_gate`. A refusal
        #: writes nothing and exits; it is not a halt and not a latch.
        _pre = prearm_watchdog_gate(
            lambda: shared_halt((os.getenv(HALT_URL_ENV) or "").strip()),
            wait_s=prearm_wait_s())
        emit("L5_BTC5M_PREARM_WATCHDOG", dict(
            _pre, utc=dt.datetime.now(UTC).isoformat()))
        if _pre["verdict"] == "REFUSE":
            emit("L5_BTC5M_NOT_ARMED", {
                "reason": "PREARM_WATCHDOG_NOT_READY:%s" % _pre.get("reason"),
                "latch_written": False,
                "note": ("refused before arming; no state written. Verify "
                         "an L5_WATCHDOG_SWEEP with halt null, then "
                         "redeploy this lane manually"),
                "resident": resident_when_disarmed()})
            if not resident_when_disarmed():
                return 0
            _prearm_refused = True

        #: PRE-ARM LIFETIME HEADROOM GATE: see `prearm_headroom_gate`.
        if _prearm_refused:
            pass
        elif prearm_headroom_gate_on():
            _pnow = dt.datetime.now(UTC)
            #: OWN SETTLED, NOT YET BOOKED (default OFF): the same own-
            #: pending classification the in-campaign re-check uses. Off,
            #: the call is exactly as before (strict, no lane context).
            _hd = prearm_headroom_gate(
                url=(os.getenv(RISK_URL_ENV) or "").strip(),
                now=_pnow,
                **({"own_pending": (
                    lambda: own_pending_reserve_context(ex, _pnow))}
                   if RALLOW.own_settled_lag_on() else {}))
            emit("L5_BTC5M_PREARM_HEADROOM", dict(
                _hd, utc=dt.datetime.now(UTC).isoformat()))
            if _hd["verdict"] != "ARM_OK":
                emit("L5_BTC5M_NOT_ARMED", {
                    "reason": "PREARM_HEADROOM_REFUSED:%s" % _hd.get("reason"),
                    "latch_written": False,
                    "note": ("refused before arming; no state written. "
                             "Needs a fresh RECONCILED account snapshot "
                             "with positive headroom, then a manual "
                             "redeploy of this lane"),
                    "resident": resident_when_disarmed()})
                if not resident_when_disarmed():
                    return 0
                _prearm_refused = True
        else:
            emit("L5_BTC5M_PREARM_HEADROOM", {
                "verdict": "DISABLED", "env": PREARM_HEADROOM_ENV})
    if (os.getenv(PMODE.ENVELOPE_ENV) or "").strip() and plan["markets"] \
            and not _prearm_refused:
        _first = window_start(plan["markets"][0])
        _ceremony_kw = dict(
            #: THE SAME VARIABLE THE AUTHORIZATION GATE READS. The fleet
            #: maps each lane's `L5_CAMPAIGN_APPROVAL_<STRATEGY>` into its
            #: child as this one, so resolving it any other way here could
            #: arm against a document the gate does not use.
            raw_campaign=os.getenv(AUTH.CAMPAIGN_APPROVAL_ENV),
            first_window_utc=_first,
            not_after_utc=(os.getenv(X.NOT_AFTER_ENV) or "").strip())
        _armed = PMODE.enter_armed(**_ceremony_kw, now=dt.datetime.now(UTC))
        #: the identical ceremony, re-run with a fresh clock -- used only by
        #: `rearm_after_superseded` below
        _ceremony = lambda: PMODE.enter_armed(                 # noqa: E731
            **_ceremony_kw, now=dt.datetime.now(UTC))
        emit("L5_BTC5M_ARM", {k: v for k, v in _armed.items()
                              if k not in ("scope", "written")})
        if not _armed.get("ok"):
            #: an unarmed lane is not an error to march past: it observes
            #: and submits nothing, exactly as MONITOR is meant to.
            emit("L5_BTC5M_NOT_ARMED", {"reason": _armed.get("reason")})
    #: A STORED ARMED THAT THIS BOOT DID NOT EARN IS REMOVED, whether the
    #: ceremony refused or never ran. See `demote_stale_armed`.
    try:
        _stale = demote_stale_armed(_armed, dt.datetime.now(UTC))
    except BaseException as _exc:                              # noqa: BLE001
        if isinstance(_exc, (KeyboardInterrupt, SystemExit)):
            raise
        _stale = {"demoted": False, "error": type(_exc).__name__}
    if _stale is not None:
        emit("L5_BTC5M_STALE_ARMED", _stale)
        if _stale.get("demoted") is False:
            #: it could not be removed, so this process must not go on to
            #: a loop that would honour it
            return 0
        #: A STORED ARMED FOR ANOTHER CAMPAIGN, NOW DEMOTED: the documents
        #: in force get their ceremony in THIS boot, not the next one.
        if _ceremony is not None:
            try:
                _re = rearm_after_superseded(_armed, _stale, _ceremony)
            except BaseException as _exc:                      # noqa: BLE001
                if isinstance(_exc, (KeyboardInterrupt, SystemExit)):
                    raise
                _re = {"ok": False, "armed": False,
                       "reason": "REARM_FAILED:%s" % type(_exc).__name__}
            if _re is not None:
                emit("L5_BTC5M_REARM_AFTER_SUPERSEDED",
                     {k: v for k, v in _re.items()
                      if k not in ("scope", "written")})
                _armed = _re

    #: ============== PERSISTENT MODE TAKES OVER THE LOOP ===============
    #:
    #: Only when an envelope is configured. With none, everything below
    #: is byte-for-byte the bounded campaign it has always been.
    #:
    #: It rolls on the CLOCK and asks `persistent_gate` before every
    #: window, so a STOP or HALT written mid-window stops the next one.
    #: A latch EXITS -- it does not idle and retry -- because a loop that
    #: survives a safety halt resumes the moment the latch is cleared for
    #: some other reason. MONITOR waits, submitting nothing, so an
    #: operator can arm without a restart.
    #:
    #: THE PRIOR WINDOW IS RECONCILED BEFORE THE NEXT ONE GETS ANY
    #: BUDGET: `sync_reservation` releases only holds the ledger shows
    #: finished, so an uncertain order or unsettled inventory still
    #: occupies the shared account cap when the next window asks for
    #: room. Rolling forward never frees money that is still at risk.
    if str(os.environ.get(PMODE.ENVELOPE_ENV) or "").strip():
        row = REG.BY_STRATEGY[X.STRATEGY]
        emit("L5_BTC5M_PERSISTENT_START",
             {"strategy": X.STRATEGY, "series": row.prefix,
              "utc": dt.datetime.now(UTC).isoformat()})
        ref.start()
        _lc_marker = os.path.join(root, LC.MARKER_NAME)
        _bstop_done = False
        while True:
            now_ = dt.datetime.now(UTC)
            if _rt is not None:
                runtime_arm_tick(_rt, now_)
            #: WINDOW-BOUNDARY STOP, read BETWEEN windows and before any
            #: gate could offer the next one. Default off: `requested()`
            #: is None and this is two no-ops. Acted on once; afterwards
            #: the state is MONITOR and `persistent_gate` refuses below.
            BSTOP.set_active(False)
            if not _bstop_done and BSTOP.requested() is not None:
                _bs = boundary_stop_step(
                    ex, emit, now=now_, halt=lambda: shared_halt(
                        (os.getenv(HALT_URL_ENV) or "").strip()))
                if _bs is not None and _bs.get("latched"):
                    return latched_exit(ex, emit)
                if _bs is None or _bs.get("exit"):
                    return 0
                _bstop_done = True
            #: HEALTH AND READINESS EVIDENCE BEFORE ANY BRANCH
            loop_health_tick(auth_book, now_.timestamp())
            OSTREAM.tick()            # disarmed and resident included
            own_fill_shadow_tick(auth_book, now_.timestamp())
            gate = persistent_gate(now=now_)
            if not gate["ok"]:
                emit("L5_BTC5M_PERSISTENT_GATE",
                     dict(gate, utc=now_.isoformat()))
                if gate.get("exit") and not stay_resident(gate):
                    #: NOTHING REARMS. The loop ends; it does not wait
                    #: for somebody to clear a latch. With the opt-in
                    #: switch a POSITIVELY READ latch stays resident,
                    #: disarmed, serving the registry (never resumes).
                    if gate.get("state") in PMODE.LATCHED:
                        return latched_exit(ex, emit)
                    return 0
                if gate.get("exit"):
                    #: THE EXPLICIT TRANSITION, through the SAME single
                    #: writer the campaign-expiry path uses:
                    #: write_state(MONITOR). Two things follow from it,
                    #: and the second is the one that matters.
                    #:
                    #: 1. the lane's state SAYS disarmed, durably, so the
                    #:    status endpoint and the next startup both read
                    #:    it rather than inferring it.
                    #: 2. NOTHING SILENTLY RESUMES. `persistent_gate`
                    #:    requires state == ARMED. Once this is MONITOR,
                    #:    a refreshed envelope is no longer sufficient:
                    #:    the gate returns STATE_NOT_ARMED and keeps
                    #:    waiting. Without this write the lane WOULD have
                    #:    resumed the moment a new envelope appeared,
                    #:    because the envelope was the only thing
                    #:    refusing. Re-arming needs the startup ceremony.
                    #:
                    #: NEVER OVER A LATCH. HALTED and STOPPED exit above
                    #: (`stay_resident` is False for them), and this
                    #: re-checks rather than trusting that: a latch must
                    #: not be downgraded to MONITOR by this path.
                    try:
                        _st_now = PMODE.read_state()
                        _cur = _st_now.get("state")
                        if _st_now.get("ok") and _cur not in PMODE.LATCHED \
                                and _cur != PMODE.MONITOR:
                            PMODE.write_state(
                                PMODE.MONITOR,
                                why="ENVELOPE:%s" % gate.get("reason"),
                                now=now_)
                            emit("L5_BTC5M_DISARMED_STATE",
                                 {"from": _cur, "to": PMODE.MONITOR,
                                  "why": "ENVELOPE:%s" % gate.get("reason"),
                                  "note": ("re-arming now requires the "
                                           "startup ceremony; a refreshed "
                                           "envelope alone will not "
                                           "resume trading")})
                    except BaseException as _se:               # noqa: BLE001
                        if isinstance(_se, (KeyboardInterrupt, SystemExit)):
                            raise
                        #: a state write we cannot make is not a licence to
                        #: carry on resident with state ARMED -- that is the
                        #: one combination that could resume. Exit instead.
                        emit("L5_BTC5M_DISARM_WRITE_FAILED",
                             {"error": type(_se).__name__,
                              "action": "exiting rather than staying "
                                        "resident while still ARMED"})
                        return 0
                    #: RESIDENT AND DISARMED. The registry keeps serving
                    #: so the watchdog can still claim and cancel this
                    #: lane's ids; the transport is None so nothing can
                    #: be sent; and this same gate refuses again in 15 s.
                    emit("L5_BTC5M_RESIDENT_DISARMED",
                         {"reason": gate.get("reason"),
                          **resident_state_fields(),
                          "serving_registry": bool(
                              (os.getenv(FILLS_PORT_ENV) or "").strip()),
                          "can_submit": False,
                          "why": ("staying up so the shared watchdog can "
                                  "read this lane's registry; an expired "
                                  "envelope is not permission to trade"),
                          "utc": now_.isoformat()})
                if _rt is None:
                    time.sleep(15.0)
                else:
                    runtime_arm_service(_rt, ex=ex, plan=plan)
                continue
            #: THE WATCHDOG'S HAND, TURNED INTO A DURABLE LATCH.
            #:
            #: The watchdog is a separate service and a Railway volume
            #: attaches to ONE service, so it cannot write this lane's
            #: state file -- its own docstring says so. What it CAN do is
            #: assert the halt record over HTTP and cancel the exact ids
            #: it observed resting, and it can never clear either.
            #:
            #: So its assertion is read here and converted into the
            #: persistent latch plus a full unwind. That makes the
            #: watchdog able to enforce the same safe halt an operator
            #: can, through the only channel the architecture allows,
            #: and the latch then outlives the HTTP record: a halt that
            #: later becomes readable-and-clear does NOT resume trading.
            wd = shared_halt((os.getenv(HALT_URL_ENV) or "").strip())
            if not wd.get("ok"):
                PMODE.write_state(
                    PMODE.HALTED,
                    why="WATCHDOG:%s" % wd.get("reason"),
                    now=now_)
                unwound = ex.stop(reason="WATCHDOG:%s" % wd.get("reason"),
                                  now=now_)
                emit("L5_BTC5M_PERSISTENT_HALTED",
                     {"reason": wd.get("reason"), "source": "WATCHDOG",
                      "stop": unwound, "utc": now_.isoformat()})
                return latched_exit(ex, emit)
            #: ============ A FINISHED CAMPAIGN IS NOT AN ARMED LANE ======
            #:
            #: Observed 2026-11-16: after NOT_AFTER 19:30Z the campaign
            #: was over -- authorization refused every window and
            #: `transport_armed` stayed false -- but the durable state
            #: still read ARMED and this loop kept rolling windows for
            #: fifty minutes, because the standing envelope was valid
            #: until 20:30Z. No order could be placed, so nothing was at
            #: risk; what was wrong is that the lane REPORTED ARMED
            #: while being structurally unable to trade, and an operator
            #: reading that state would have drawn the wrong conclusion
            #: about what the system was doing.
            #:
            #: So a passed NOT_AFTER returns the lane to MONITOR -- the
            #: existing disarmed-but-watching state -- and ends the
            #: loop. MONITOR rather than a new state because that is
            #: exactly what MONITOR means, and because ARMED must keep
            #: its single writer. The latch states are untouched: this
            #: never runs over a HALT or a STOP, which exit earlier.
            #: HARD CAMPAIGN EXPIRY: the loop ends at the EARLIEST
            #: configured deadline (src/l5_btc5m_hard_expiry.py), not only
            #: NOT_AFTER; an unreadable source reads as unreadable here.
            from src import l5_btc5m_hard_expiry as _HX
            _hxe = _HX.effective()
            _na = ((_hxe["expiry"].isoformat() if _hxe["expiry"] else
                    (os.getenv(X.NOT_AFTER_ENV) or "").strip())
                   if _hxe["ok"] else _HX.UNREADABLE)
            if _na:
                _end = _utc_or_none(_na)
                if _end is None:
                    PMODE.write_state(PMODE.HALTED, why="NOT_AFTER_UNREADABLE",
                                      now=now_)
                    emit("L5_BTC5M_PERSISTENT_HALTED",
                         {"reason": "NOT_AFTER_UNREADABLE", "raw": _na[:40]})
                    return latched_exit(ex, emit)
                if now_ >= _end:
                    if LC.configured():
                        #: lifecycle expiry first: cancel, reconcile,
                        #: economics, marker DONE
                        _nx = persistent_next(now=now_, prefix=row.prefix,
                                              horizon_s=row.horizon_s)
                        lifecycle_step(
                            ex=ex, market=str(_nx.get("market")), now=now_,
                            marker_path=_lc_marker, emit=emit, expire_only=True,
                            reconcile=lambda: (
                                reconcile_pending(ex, ex.transport)
                                if getattr(ex, "transport", None) is not None
                                else {"error": "NO_TRANSPORT"}))
                    PMODE.write_state(PMODE.MONITOR,
                                      why="CAMPAIGN_EXPIRED:%s" % _na,
                                      now=now_)
                    emit("L5_BTC5M_CAMPAIGN_ENDED",
                         {"not_after": _na, "state": PMODE.MONITOR,
                          "armed": False,
                          "note": ("the campaign window has passed; the lane "
                                   "is DISARMED and stops rolling windows"),
                          "resident": resident_when_disarmed()})
                    if not resident_when_disarmed():
                        return 0
                    #: STAY READABLE. See `resident_after_campaign`: no
                    #: window is ever called from there.
                    return resident_after_campaign(ex, emit)
            nxt = persistent_next(now=now_, prefix=row.prefix,
                                  horizon_s=row.horizon_s)
            if not nxt["ok"]:
                emit("L5_BTC5M_PERSISTENT_GATE",
                     {"reason": nxt["reason"], "utc": now_.isoformat()})
                time.sleep(5.0)
                continue
            if nxt["wait_s"] > 0:
                time.sleep(min(nxt["wait_s"], 30.0))
                continue
            #: settle_wait_s 0: close the window and move on. The market
            #: stays PENDING and is settled out of band below, which is
            #: what lets the loop reach the next five-minute window at
            #: all. Its cost stays reserved meanwhile.
            if LC.configured():
                #: AUTO-START LIFECYCLE (opt-in). Holds the window unless
                #: the authorization, readiness ledger and live gates all
                #: admit it; expires, cancels and reconciles at end_utc.
                _lc = lifecycle_step(
                    ex=ex, market=nxt["market"], now=now_,
                    marker_path=_lc_marker, emit=emit,
                    reconcile=lambda: (
                        reconcile_pending(ex, ex.transport)
                        if getattr(ex, "transport", None) is not None
                        else {"error": "NO_TRANSPORT"}))
                if not _lc.get("run"):
                    #: wait out this window, sampling readiness meanwhile
                    _until = (window_start(nxt["market"]) or now_) \
                        + dt.timedelta(seconds=WINDOW_S)
                    while dt.datetime.now(UTC) < _until:
                        time.sleep(min(15.0, max(0.5, (
                            _until - dt.datetime.now(UTC)).total_seconds())))
                        loop_health_tick(auth_book)
                    continue
            if prepared_preflight_on() or X.ab_alternate_on():
                _ws_n = window_start(nxt["market"])
                _nn = (persistent_next(
                    now=_ws_n + dt.timedelta(seconds=row.horizon_s + 1),
                    prefix=row.prefix, horizon_s=row.horizon_s)
                    if _ws_n is not None else {})
                if (_nn.get("ok") and _nn.get("market") not in PREPARED
                        and (prepared_preflight_on() or ab_arm_for_market(
                            _nn["market"]) == "B")):
                    import threading as _th
                    _th.Thread(target=prepare_window, daemon=True,
                               args=(_nn["market"],
                                     prepared_transport_factory(auth_book)),
                               name="prepare-" + str(_nn["market"])).start()
            rep = one_window(nxt["market"], 1, settle_wait_s=0.0)
            #: SETTLE WHAT THE VENUE IS READY TO SETTLE, for every window
            #: still pending -- including ones from earlier iterations
            #: and from before a restart. One attempt each, never a wait.
            #: `ex.transport` -- `_run_one` builds a transport per window
            #: and leaves it on the executor. `settlement(slug)` takes the
            #: market as an ARGUMENT, so one instance can read a previous
            #: window too, which is what reconciling a backlog needs.
            recon = ({"pending": [], "settled": [], "unreadable": [],
                      "deferred": [], "error": "NO_TRANSPORT"}
                     if getattr(ex, "transport", None) is None
                     else reconcile_pending(ex, ex.transport))
            #: RECONCILE BEFORE THE NEXT WINDOW MAY SPEND ANYTHING. Only
            #: markets the venue actually settled give their room back.
            freed = ex.sync_reservation()
            emit("L5_BTC5M_PERSISTENT_WINDOW",
                 {"market": nxt["market"], "started": rep.get("started"),
                  "reason": rep.get("reason"),
                  "settlement": recon,
                  "pending_count": len(recon.get("pending") or []),
                  "reservation": freed,
                  "reserved_usd": (RESV.aggregate() or {}).get("usd"),
                  "utc": dt.datetime.now(UTC).isoformat()})
            #: A LEDGER HALT IS A SAFETY HALT: latch it so every lane and
            #: every restart sees it, then stop. It is never walked past.
            if ex.halted_reason:
                PMODE.write_state(
                    PMODE.HALTED,
                    why="LEDGER_HALTED:%s" % ex.halted_reason,
                    now=dt.datetime.now(UTC))
                unwound = ex.stop(
                    reason="LEDGER_HALTED:%s" % ex.halted_reason,
                    now=dt.datetime.now(UTC))
                emit("L5_BTC5M_PERSISTENT_HALTED",
                     {"reason": ex.halted_reason, "source": "LEDGER",
                      "stop": unwound,
                      "utc": dt.datetime.now(UTC).isoformat()})
                return latched_exit(ex, emit)
            if not (rep.get("close") or {}).get("clean", True):
                PMODE.write_state(PMODE.HALTED, why="CLOSE_NOT_CLEAN",
                                  now=dt.datetime.now(UTC))
                unwound = ex.stop(reason="CLOSE_NOT_CLEAN",
                                  now=dt.datetime.now(UTC))
                emit("L5_BTC5M_PERSISTENT_HALTED",
                     {"reason": "CLOSE_NOT_CLEAN", "source": "CLOSE",
                      "stop": unwound,
                      "utc": dt.datetime.now(UTC).isoformat()})
                return latched_exit(ex, emit)

    if not plan["markets"]:
        emit("L5_BTC5M_IDLE", {"reason": "NO_MARKET_CONFIGURED",
                               "why": plan.get("why")})
    else:
        ref.start()
        # NEVER MORE THAN THE OWNER APPROVED, whatever the list says.
        for slug in plan["markets"][:max(1, int(plan["max_windows"]))]:
            #: WINDOW-BOUNDARY STOP (default off): no further window
            BSTOP.set_active(False)
            if BSTOP.requested() is not None:
                emit("L5_BTC5M_CAMPAIGN_STOPPED",
                     {"before": slug, "reason": BSTOP.REASON,
                      "utc": dt.datetime.now(UTC).isoformat()})
                break
            rep = one_window(slug, plan["max_windows"])
            # ALREADY RUN OR ALREADY OVER IS A SKIP, NOT A STOP. A restart
            # inside a campaign re-plans the whole approved list and so meets
            # the windows it already finished; treating that as a refusal
            # ended the campaign on its FIRST entry and never reached the
            # windows still ahead of it (observed live, 2026-11-12 15:20Z:
            # the 15:10z marker stopped a campaign that still had 15:20z and
            # 15:25z to run). The durable marker still guarantees no window
            # is traded twice -- that is exactly what lets this be a skip.
            skip = {"MARKET_ALREADY_RUN", "WINDOW_ALREADY_PAST"}
            # A halt, a refusing account-risk state or an unresolved order
            # ENDS THE CAMPAIGN. It never marches on to the next window.
            stop = None
            if not rep.get("started"):
                reason = rep.get("reason")
                if reason in skip:
                    emit("L5_BTC5M_WINDOW_SKIPPED",
                         {"market": slug, "reason": reason,
                          "utc": dt.datetime.now(UTC).isoformat()})
                    continue
                stop = reason
            elif not (rep.get("close") or {}).get("clean", True):
                stop = "CLOSE_NOT_CLEAN"
            elif ex.halted_reason:
                stop = "LEDGER_HALTED:%s" % ex.halted_reason
            if stop:
                emit("L5_BTC5M_CAMPAIGN_STOPPED",
                     {"after": slug, "reason": stop,
                      "utc": dt.datetime.now(UTC).isoformat()})
                break
    #: WINDOW-BOUNDARY STOP (default off): the bounded campaign is over;
    #: disarm/report once and, for a SIGTERM or a non-resident lane, exit.
    BSTOP.set_active(False)
    if BSTOP.requested() is not None:
        _bs = boundary_stop_step(
            ex, emit, now=dt.datetime.now(UTC), halt=lambda: shared_halt(
                (os.getenv(HALT_URL_ENV) or "").strip()))
        if _bs is not None and _bs.get("latched"):
            return latched_exit(ex, emit)
        if _bs is None or _bs.get("exit"):
            return 0
    # NEVER CHOOSES A WINDOW OF ITS OWN. It idles until the owner changes
    # the configuration; a restart finds each marker and does not re-trade.
    while True:
        loop_health_tick(auth_book)
        emit("L5_BTC5M_IDLE", {"market": market or None,
                               "planned": len(plan["markets"]),
                               "utc": dt.datetime.now(UTC).isoformat()})
        time.sleep(60.0)


if __name__ == "__main__":    # pragma: no cover
    raise SystemExit(main())
