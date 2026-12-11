#!/usr/bin/env python3
"""Successor-campaign transition package for the BTC5m lane (OFFLINE).

Reads the PREDECESSOR campaign's full lane variable set (a JSON object
file, as exported by the operator), re-uses the existing generator
(`scripts/l5_btc5m_arming_package.py`: build / validate /
daily_headroom_failures) with every limit taken from the predecessor, and
prints:

  1. successor_lane_variables  full lane set, DISARMED (no arming keys)
  2. arming_delta              L5_BTC5M_LIVE / L5_SHADOW_ONLY / latch reset
  3. watchdog_delta            L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC
  4. diff_vs_predecessor       only campaign id / nonce / doc sha / time
                               fields may change; anything else REFUSES
                               unless --allow-change KEY (printed)
  5. checklist                 deploy steps with latest-safe times computed
                               backwards from T0

It reads no environment variable, no credential, no venue and sets
nothing. It arms nothing: the owner sets the values for an exact SHA under
their own approval (CLAUDE.md "Authority").

Deterministic: nonces derive from (campaign id, T0, issued), so re-running
after a crash with the same inputs and --issued prints the same package.

Usage:
  python scripts/l5_btc5m_successor.py --predecessor prev_vars.json \\
      --previous-expiry 2026-12-11T23:10Z --t0 2026-12-11T23:30Z \\
      --campaign-id btc5m-integ24-20261211-2330z \\
      --issued 2026-12-11T23:00Z --day-realized-usd -0.42
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import l5_btc5m_arming_package as A                     # noqa: E402
from src import l5_btc5m_hard_expiry as HX              # noqa: E402
from src import l5_watchdog as WD                       # noqa: E402
from src import l5_btc5m_chain as CH                    # noqa: E402

ENV_KEY = "L5_PERSISTENT_ENVELOPE"
APPR_KEY = "L5_CAMPAIGN_APPROVAL_BTC5M"
PROBE_KEY = "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"
HALT_KEY = "L5_BTC5M_CAMPAIGN_LOSS_HALT"
DOC_SHA_KEY = "L5_BTC5M_ACCUMULATION_DOC_SHA256"
WATCHDOG_EXPIRY_KEY = WD.BTC5M_HARD_EXPIRY_ENV

#: set only at the arming step, never part of the staged (disarmed) set
ARMING_DELTA = {"L5_BTC5M_LIVE": "ARMED_BY_OWNER",
                "L5_SHADOW_ONLY": "0",
                "L5_PERSISTENT_LATCH_RESET": ""}

#: top-level keys allowed to differ from the predecessor
ALLOWED_TOP = {ENV_KEY, APPR_KEY, PROBE_KEY, HALT_KEY, DOC_SHA_KEY,
               "L5_BTC5M_NOT_AFTER", "L5_LIVE_AUTH_NOT_AFTER",
               HX.HARD_EXPIRY_ENV}
#: per-document fields allowed to differ (campaign id, nonces, times,
#: window lists); EVERY other field (limits, strategies, series,
#: deployment, taker grant, stop fields) must be byte-identical
ALLOWED_DOC_FIELDS = {
    ENV_KEY: {"nonce", "expires_utc"},
    APPR_KEY: {"nonce", "issued_utc", "expires_utc", "hard_expiry_utc",
               "starts_utc", "last_open_utc", "window_starts"},
    PROBE_KEY: {"nonce", "issued_utc", "expires_utc", "markets"},
    HALT_KEY: {"campaign_id", "started_utc", "issued_utc", "expires_utc"},
}
WINDOW_COUNTS = (A.N_WINDOWS, A.ACCUM_WINDOWS)

#: checklist margins (seconds), all configurable
DEFAULT_LANE_BUILD_S = 300      # lane build + boot + PREARM + ARM + PLAN
DEFAULT_WATCHDOG_BUILD_S = 240  # watchdog build + boot + first fresh sweep
DEFAULT_STAGE_S = 120           # stage + double-check variables
DEFAULT_POST_EXPIRY_S = 60      # predecessor past hard expiry + grace


#: --chain: the successor's first window is the window AFTER the
#: predecessor's hard expiry (enter_armed refuses a first window that has
#: already started, and the handoff runs only after the expiry).
CHAIN_MIN_GAP_S = 300
CHAIN_KEYS = (CH.FLAG_ENV, CH.BUNDLE_ENV, CH.CHAINED_FROM_ENV)


class Refusal(SystemExit):
    pass


def _refuse(msg):
    raise Refusal("SUCCESSOR_REFUSED: " + msg)


def _j(v):
    return json.loads(v)


def derive_flags(prev: dict) -> dict:
    """Generator inputs that reproduce the predecessor's limits exactly."""
    try:
        env, probe, halt = _j(prev[ENV_KEY]), _j(prev[PROBE_KEY]), \
            _j(prev[HALT_KEY])
    except (KeyError, ValueError) as e:
        _refuse("predecessor documents unreadable: %r" % (e,))
    accum = probe.get("accumulation")
    g = prev.get
    flags = dict(
        deployment=env["deployment"],
        completion="completion" in probe,
        accumulation=accum is not None,
        accumulation_all=accum == A.PROBE.ACCUMULATION_SCHEDULE_ALL,
        selective_taker=g("L5_BTC5M_TAKER_COMPLETION") == "YES",
        maker_only=(not env.get("taker_allowed")) and accum is None,
        loss_usd=halt["max_loss_usd"],
        window_loss_usd=probe["max_window_loss_usd"],
        exposure_usd=env["max_aggregate_usd"],
        daily_loss_usd=env["max_daily_loss_usd"],
        unmatched_usd=g("L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD"),
        orders_per_window=g("L5_BTC5M_MAX_ORDERS_PER_WINDOW"),
        max_submissions=g("L5_LIVE_AUTH_MAX_SUBMISSIONS"),
        max_replace=g("L5_LIVE_AUTH_MAX_REPLACE"),
        stop_k=halt.get(A.X.CONSEC_STOP_K_FIELD),
        stop_usd=halt.get(A.X.CONSEC_STOP_USD_FIELD),
        accum_selection=g("L5_BTC5M_ACCUM_SELECTION") is not None,
        hybrid=g("L5_BTC5M_HYBRID_EXEC") or None,
        dynamic_accum=g("L5_BTC5M_DYNAMIC_ACCUM") == "ON",
        dynamic_valuation=g("L5_BTC5M_DYNAMIC_ACCUM_VALUATION") or None,
        adaptive_completion=g("L5_BTC5M_ADAPTIVE_COMPLETION") or None,
        ac_budget_usd=g("L5_BTC5M_AC_LOSS_BUDGET_USD"),
        recorder_url=(g("L5_BTC5M_RECORDER_FRESHNESS_URL")
                      if g("L5_BTC5M_RECORDER_GATE") == "ON" else None),
    )
    if flags["daily_loss_usd"] == flags["loss_usd"]:
        flags["daily_loss_usd"] = None   # the generator's legacy default
    return flags


def _doc_diff(key, old, new):
    try:
        o, n = _j(old), _j(new)
    except ValueError:
        return [key]
    out = []
    for f in sorted(set(o) | set(n)):
        if o.get(f, KeyError) != n.get(f, KeyError) or (f in o) != (f in n):
            if f not in ALLOWED_DOC_FIELDS.get(key, ()):
                out.append("%s.%s" % (key, f))
    return out


def diff(prev: dict, succ: dict) -> dict:
    changed, disallowed = [], []
    for k in sorted(set(prev) | set(succ)):
        if prev.get(k) == succ.get(k) and (k in prev) == (k in succ):
            continue
        changed.append(k)
        if k not in ALLOWED_TOP:
            disallowed.append(k)
        elif k in ALLOWED_DOC_FIELDS and k in prev and k in succ:
            disallowed += _doc_diff(k, prev[k], succ[k])
    return {"changed_keys": changed, "disallowed": disallowed}


def _nonces(vars_: dict) -> set:
    out = set()
    for k in (ENV_KEY, APPR_KEY, PROBE_KEY):
        try:
            out.add(_j(vars_[k])["nonce"])
        except (KeyError, ValueError, TypeError):
            pass
    return out


def checklist(t0, prev_expiry, issued, *, lane_build_s, watchdog_build_s,
              stage_s, post_expiry_s, campaign_id, expiry):
    z = A._z
    lane_dl = t0 - dt.timedelta(seconds=lane_build_s)
    wd_dl = lane_dl - dt.timedelta(seconds=watchdog_build_s)
    stage_dl = wd_dl - dt.timedelta(seconds=stage_s)
    wd_earliest = prev_expiry + dt.timedelta(seconds=post_expiry_s)
    earliest_t0 = wd_earliest + dt.timedelta(
        seconds=watchdog_build_s + lane_build_s)
    # round up to the next 5-minute window start
    rem = (earliest_t0.minute % 5) * 60 + earliest_t0.second
    if rem:
        earliest_t0 += dt.timedelta(seconds=300 - rem)
    steps = [
        {"step": 1, "latest_utc": z(stage_dl), "earliest_utc": z(issued),
         "do": "Stage successor_lane_variables on the lane AND "
               "watchdog_delta on the watchdog with skipDeploys (no "
               "restart). Do NOT stage arming_delta yet."},
        {"step": 2, "latest_utc": z(wd_dl), "earliest_utc": z(wd_earliest),
         "do": "Predecessor past its hard expiry %s (+%ds): redeploy the "
               "WATCHDOG ALONE." % (z(prev_expiry), post_expiry_s)},
        {"step": 3, "latest_utc": z(lane_dl),
         "do": "Verify a fresh L5_WATCHDOG_SWEEP (after step 2): halt null, "
               "btc5m_hard_expiry == %s, open_orders 0, registries OK. "
               "Anything else: STOP." % z(expiry)},
        {"step": 4, "latest_utc": z(lane_dl),
         "do": "Owner approval for the exact SHA in hand. Set arming_delta "
               "(L5_BTC5M_LIVE=ARMED_BY_OWNER, L5_SHADOW_ONLY=0, "
               "L5_PERSISTENT_LATCH_RESET=\"\") with skipDeploys, then "
               "redeploy the LANE ALONE (build margin %ds)." % lane_build_s},
        {"step": 5, "latest_utc": z(t0),
         "do": "Verify lane logs: L5_BTC5M_STORED_STATE not latched, "
               "L5_BTC5M_PREARM_WATCHDOG ARM_OK, L5_BTC5M_ARM nonce of %s, "
               "PLAN, EFFECTIVE_CONFIG, then START preflight PASSED at %s."
               % (campaign_id, z(t0))},
    ]
    return steps, wd_earliest, wd_dl, earliest_t0


def chain_package(prev, succ, *, t0, prev_expiry, expiry, campaign_id):
    """The --chain deltas: staged WITH THE PREDECESSOR'S OWN DEPLOY.

    Self-checked with the lane's own `plan_handoff` at the predecessor's
    expiry and with the watchdog's own parser, so the tool can never emit
    a bundle the lane or the watchdog would read differently.
    """
    z = A._z
    bundle = {k: succ[k] for k in sorted(CH.ALLOWED) if k in succ}
    wd = json.dumps({"start_utc": z(t0), "hard_expiry_utc": z(expiry)},
                    separators=(",", ":"))
    lane = {CH.FLAG_ENV: "ON",
            CH.BUNDLE_ENV: json.dumps(bundle, separators=(",", ":"),
                                      sort_keys=True)}
    sim = {**prev, **ARMING_DELTA, **lane}
    v = CH.plan_handoff(sim, now=prev_expiry, armed_this_boot=True,
                        predecessor_end=prev_expiry)
    if not v.get("go"):
        _refuse("lane would refuse the successor bundle: %s %s"
                % (v.get("reason"), v.get("keys") or v.get("key") or ""))
    if WD.parse_btc5m_successor(wd, prev_expiry) != (t0, expiry):
        _refuse("watchdog would not read the successor window")
    steps = [
        {"step": 1, "latest_utc": "before the PREDECESSOR is deployed armed",
         "do": "Owner approves BOTH campaigns (each its own approval, "
               "nonces and loss halt) and the exact SHA. Stage "
               "chain.predecessor_lane_delta on the lane and "
               "chain.watchdog_delta on the watchdog together with the "
               "PREDECESSOR's own variables (skipDeploys), then follow the "
               "mandatory order for the predecessor."},
        {"step": 2, "latest_utc": z(prev_expiry),
         "do": "Verify an L5_WATCHDOG_SWEEP: btc5m_hard_expiry.expiry_utc "
               "== %s and .successor == {start %s, end %s}."
               % (z(prev_expiry), z(t0), z(expiry))},
        {"step": 3, "latest_utc": z(t0),
         "do": "After %s: lane logs L5_BTC5M_CAMPAIGN_ENDED, "
               "L5_BTC5M_CHAIN_HANDOFF go=true, then (new image) "
               "STORED_STATE MONITOR, PREARM_WATCHDOG ARM_OK, "
               "PREARM_HEADROOM ARM_OK, ARM ok with the nonce of %s, before "
               "%s. Any refusal: the successor is NOT armed; it needs the "
               "normal manual deploy (no retry happens by itself)."
               % (z(prev_expiry), campaign_id, z(t0))},
        {"step": 4, "latest_utc": z(expiry),
         "do": "Watchdog: phase SUCCESSOR_ACTIVE from %s, then "
               "SUCCESSOR_EXPIRED at %s." % (z(t0), z(expiry))},
    ]
    return {"predecessor_lane_delta": lane,
            "watchdog_delta": {WD.BTC5M_SUCCESSOR_ENV: wd},
            "gap_s": int((t0 - prev_expiry).total_seconds()),
            "checklist": steps}


def make(prev: dict, *, t0, prev_expiry, issued, campaign_id,
         day_realized_usd, windows=None, allow_change=(),
         lane_build_s=DEFAULT_LANE_BUILD_S,
         watchdog_build_s=DEFAULT_WATCHDOG_BUILD_S,
         stage_s=DEFAULT_STAGE_S, post_expiry_s=DEFAULT_POST_EXPIRY_S,
         chain=False):
    z = A._z
    allow_change = tuple(allow_change or ())
    # --- refusals that need no generator run -------------------------------
    pred_hx = prev.get(HX.HARD_EXPIRY_ENV)
    if pred_hx is None or A._parse_t(pred_hx) != prev_expiry:
        _refuse("--previous-expiry %s != predecessor %s %s"
                % (z(prev_expiry), HX.HARD_EXPIRY_ENV, pred_hx))
    if t0 <= prev_expiry:
        _refuse("T0 %s is not after the previous expiry %s (earliest "
                "feasible T0 with current margins: %s)"
                % (z(t0), z(prev_expiry), z(checklist(
                    prev_expiry, prev_expiry, issued,
                    lane_build_s=lane_build_s,
                    watchdog_build_s=watchdog_build_s, stage_s=stage_s,
                    post_expiry_s=post_expiry_s, campaign_id=campaign_id,
                    expiry=prev_expiry)[3])))
    if issued > t0:
        _refuse("issued %s is after T0 %s" % (z(issued), z(t0)))
    if issued == t0:
        _refuse("issued must precede T0 (enter_armed refuses a started "
                "first window)")
    try:
        n_prev = int(prev.get("L5_LIVE_AUTH_MAX_WINDOWS"))
    except (TypeError, ValueError):
        n_prev = None
    n = n_prev if windows is None else int(windows)
    if n not in WINDOW_COUNTS:
        _refuse("windows %s not in %s" % (n, WINDOW_COUNTS))
    tag = campaign_id.strip()
    if tag == _j(prev[HALT_KEY]).get("campaign_id"):
        _refuse("campaign id %s equals the predecessor's" % tag)
    steps, wd_earliest, wd_dl, earliest_t0 = checklist(
        t0, prev_expiry, issued, lane_build_s=lane_build_s,
        watchdog_build_s=watchdog_build_s, stage_s=stage_s,
        post_expiry_s=post_expiry_s, campaign_id=tag,
        expiry=t0 + n * A.WINDOW)
    if chain:
        if t0 < prev_expiry + dt.timedelta(seconds=CHAIN_MIN_GAP_S) or (
                t0.minute % 5 or t0.second or t0.microsecond):
            _refuse("--chain needs T0 on a window boundary at least %ds "
                    "after the previous expiry %s (earliest %s)"
                    % (CHAIN_MIN_GAP_S, z(prev_expiry), z(
                        prev_expiry + dt.timedelta(seconds=CHAIN_MIN_GAP_S))))
        from src import l5_campaign_approval as CA
        _life = (t0 + n * A.WINDOW - issued).total_seconds()
        if _life > CA.MAX_CAMPAIGN_S:
            _refuse("--chain: successor approval issued %s to hard expiry "
                    "%s exceeds the %ds approval cap; the earliest issue "
                    "time is %s, which must still precede the predecessor's "
                    "armed deploy (24+24 windows cannot be pre-approved)"
                    % (z(issued), z(t0 + n * A.WINDOW), CA.MAX_CAMPAIGN_S,
                       z(t0 + n * A.WINDOW - dt.timedelta(
                           seconds=CA.MAX_CAMPAIGN_S))))
    elif wd_earliest > wd_dl:
        _refuse("no room between previous expiry %s and T0 %s: watchdog "
                "redeploy earliest %s > latest-safe %s; earliest feasible "
                "T0 %s" % (z(prev_expiry), z(t0), z(wd_earliest), z(wd_dl),
                           z(earliest_t0)))
    # --- generator (the existing one) ---------------------------------------
    f = derive_flags(prev)
    expiry = t0 + n * A.WINDOW
    salt = "%s|%s|%s" % (tag, z(t0), z(issued))
    pkg = A.build(t0, tag, f["deployment"], issued, n=n,
                  completion=f["completion"],
                  accumulation=f["accumulation"],
                  selective_taker=f["selective_taker"],
                  loss_usd=f["loss_usd"], maker_only=f["maker_only"],
                  recorder_url=f["recorder_url"],
                  window_loss_usd=f["window_loss_usd"],
                  accum_selection=f["accum_selection"], hybrid=f["hybrid"],
                  accumulation_all=f["accumulation_all"],
                  dynamic_accum=f["dynamic_accum"],
                  dynamic_valuation=f["dynamic_valuation"],
                  exposure_usd=f["exposure_usd"],
                  daily_loss_usd=f["daily_loss_usd"],
                  unmatched_usd=f["unmatched_usd"],
                  orders_per_window=f["orders_per_window"],
                  max_submissions=f["max_submissions"],
                  max_replace=f["max_replace"],
                  stop_k=f["stop_k"], stop_usd=f["stop_usd"],
                  hard_expiry=expiry,
                  adaptive_completion=f["adaptive_completion"],
                  ac_budget_usd=f["ac_budget_usd"], nonce_salt=salt)
    bad = A.validate(pkg, t0=t0, deployment=f["deployment"], issued=issued,
                     n=n, accumulation=f["accumulation"],
                     selective_taker=f["selective_taker"],
                     loss_usd=f["loss_usd"], maker_only=f["maker_only"],
                     recorder_url=f["recorder_url"],
                     window_loss_usd=f["window_loss_usd"],
                     exposure_usd=f["exposure_usd"],
                     daily_loss_usd=f["daily_loss_usd"],
                     stop_k=f["stop_k"], stop_usd=f["stop_usd"])
    bad += A.daily_headroom_failures(
        pkg, day_realized_usd, worst_case=f["daily_loss_usd"] is not None)
    bad += A.window_count_failures(pkg, n)
    if chain:
        #: SEPARATE LOSS HALT. The documents are issued before the
        #: predecessor runs; with started_utc == issued the successor's
        #: campaign-loss halt would count the predecessor's windows. Start
        #: (and validate from) T0 instead: only markets settled at/after T0
        #: count, and the document is not valid before T0.
        h = _j(pkg[HALT_KEY])
        h["started_utc"] = h["issued_utc"] = z(t0)
        pkg[HALT_KEY] = json.dumps(h, separators=(",", ":"))
    # --- merge over the predecessor's full set ------------------------------
    #: a predecessor's own chain keys never carry into its successor
    succ = {k: v for k, v in prev.items()
            if k not in ARMING_DELTA and k not in CHAIN_KEYS}
    succ.update(pkg)
    if _nonces(succ) & _nonces(prev):
        _refuse("nonce reused from predecessor: %s"
                % sorted(_nonces(succ) & _nonces(prev)))
    if len(_nonces(succ)) != 3:
        _refuse("successor nonces not distinct")
    d = diff({k: v for k, v in prev.items()
              if k not in ARMING_DELTA and k not in CHAIN_KEYS}, succ)
    unexplained = [k for k in d["disallowed"] if k not in allow_change]
    if unexplained:
        _refuse("diff vs predecessor changes non-campaign fields %s; pass "
                "--allow-change KEY for each (owner-approved)" % unexplained)
    watchdog = {WATCHDOG_EXPIRY_KEY: succ[HX.HARD_EXPIRY_ENV]}
    assert watchdog[WATCHDOG_EXPIRY_KEY] == z(expiry)
    halt = _j(succ[HALT_KEY])
    chain_out = None
    if chain:
        chain_out = chain_package(prev, succ, t0=t0, prev_expiry=prev_expiry,
                                  expiry=expiry, campaign_id=tag)
        steps = chain_out.pop("checklist")
        earliest_t0 = prev_expiry + dt.timedelta(seconds=CHAIN_MIN_GAP_S)
    return {
        "campaign_id": tag, "t0_utc": z(t0), "windows": n,
        "issued_utc": z(issued), "previous_expiry_utc": z(prev_expiry),
        "hard_expiry_utc": z(expiry),
        "campaign_loss_started_utc": halt["started_utc"],
        "campaign_document_sha256": A.PROBE.campaign_document_sha256(
            succ[PROBE_KEY]),
        "successor_lane_variables": dict(sorted(succ.items())),
        "arming_delta": dict(ARMING_DELTA),
        "watchdog_delta": watchdog,
        "diff_vs_predecessor": {
            **d, "allowed_by_flag": [k for k in d["disallowed"]
                                     if k in allow_change]},
        "allow_change": list(allow_change),
        "checklist": steps,
        "earliest_feasible_t0_utc": z(earliest_t0),
        "validation": {"ok": not bad, "failures": bad},
        "chain": chain_out,
        "note": "generated offline; arms nothing. Owner approval for an "
                "exact SHA is required before any value is set.",
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--predecessor", required=True,
                    help="JSON object file: predecessor full lane vars")
    ap.add_argument("--previous-expiry", required=True)
    ap.add_argument("--t0", required=True)
    ap.add_argument("--campaign-id", required=True)
    ap.add_argument("--issued", required=True,
                    help="issue time (explicit, so a rerun is identical)")
    ap.add_argument("--day-realized-usd", required=True)
    ap.add_argument("--windows", type=int, default=None,
                    help="12 or 24 (default: predecessor's)")
    ap.add_argument("--allow-change", action="append", default=[],
                    metavar="KEY", help="KEY or DOC_KEY.field")
    ap.add_argument("--lane-build-s", type=int, default=DEFAULT_LANE_BUILD_S)
    ap.add_argument("--watchdog-build-s", type=int,
                    default=DEFAULT_WATCHDOG_BUILD_S)
    ap.add_argument("--stage-s", type=int, default=DEFAULT_STAGE_S)
    ap.add_argument("--post-expiry-s", type=int,
                    default=DEFAULT_POST_EXPIRY_S)
    ap.add_argument("--chain", action="store_true",
                    help="pre-approved successor, staged with the "
                         "predecessor's deploy (L5_BTC5M_CHAIN_SUCCESSOR)")
    a = ap.parse_args(argv)
    with open(a.predecessor) as fh:
        prev = json.load(fh)
    if not isinstance(prev, dict):
        _refuse("predecessor file is not a JSON object")
    out = make(prev, t0=A._parse_t(a.t0),
               prev_expiry=A._parse_t(a.previous_expiry),
               issued=A._parse_t(a.issued), campaign_id=a.campaign_id,
               day_realized_usd=a.day_realized_usd, windows=a.windows,
               allow_change=a.allow_change, lane_build_s=a.lane_build_s,
               watchdog_build_s=a.watchdog_build_s, stage_s=a.stage_s,
               post_expiry_s=a.post_expiry_s, chain=a.chain)
    for k in out["allow_change"]:
        print("ALLOW_CHANGE (owner-approved): %s" % k, file=sys.stderr)
    print(json.dumps(out, indent=2))
    return 0 if out["validation"]["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
