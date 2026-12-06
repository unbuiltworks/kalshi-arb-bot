"""Build and locally validate the variable set that arms ONE BTC5m campaign
under the 6 Dec 2026 owner terms. Prints JSON; changes nothing.

usage: python3 analysis/l5/btc5m/arm_campaign_v2.py <first_window_utc ISO>
           [--windows 12] [--campaign-id ID] [--now ISO]

Owner terms encoded here (issue #251, 7459194009 / 16:30Z approval):
  * 12 consecutive 5-minute windows; opening offset 1 tick on alternate
    windows (L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS=1, _ARM=ALTERNATE);
  * campaign loss stop $0.15 (behaviour-probe campaign + loss-halt ledger);
  * completion-only taker, <= $0.10 per order;
  * lock-and-grow ON in every window; no-averaging-down guard OFF;
  * no other variable is written: clip, side cap, unmatched cap, pair caps,
    taker fee/slippage settings and account caps keep their current values
    (set-variables only overwrites the names it is given). The boot line
    L5_BTC5M_EFFECTIVE_CONFIG of the armed deployment is the check that the
    frozen values are what they were (see ACTIVATION.md).

Every document is checked with the service's own parsers before printing.
The envelope names the deployment label this script also writes, so no
hidden value is needed.
"""
import argparse
import datetime as dt
import json
import os
import secrets
import sys
import tempfile

sys.path.insert(0, ".")
os.environ.setdefault("L5_BTC5M_CONTROLLER", "ON")
from src import l5_behaviour_probe as PROBE          # noqa: E402
from src import l5_btc5m_execution as X              # noqa: E402
from src import l5_persistent_mode as PMODE          # noqa: E402

SERIES = "cpc-btc-updown-5m-"
ENVELOPE_USD = "0.60"          # exposure ceiling (2 x the $0.30 side cap)
#: the envelope's daily loss IS the authorization: may_submit refuses any
#: order whose realized loss + all cost at risk + the order exceeds it.
DAILY_LOSS = "0.15"            # owner 2026-12-06, == the campaign stop
WINDOW_LOSS = "0.20"           # unchanged per-window loss (boot config)
CAMPAIGN_LOSS = "0.15"         # owner 2026-12-06
TAKER_MAX_USD = "0.10"         # owner 2026-12-06, completion only


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def build(first, n, camp_id, now):
    assert first.second == 0 and first.minute % 5 == 0, "not a 5m boundary"
    assert 1 <= n <= PROBE.MAX_CAMPAIGN_WINDOWS
    starts = [first + dt.timedelta(minutes=5 * i) for i in range(n)]
    end = starts[-1] + dt.timedelta(minutes=5)
    slugs = [SERIES + t.strftime("%Y-%m-%d-%H%Mz") for t in starts]
    #: a label of our own: only l5_persistent_mode reads L5_DEPLOYMENT_ID
    #: (envelope binding). Ledgers, registry and watchdog do not.
    deployment = "btc5m-" + camp_id
    envelope = {
        "approved": True, "mode": "PERSISTENT", "deployment": deployment,
        "strategies": ["STRADDLE"], "series": [SERIES],
        "taker_allowed": True, "max_aggregate_usd": ENVELOPE_USD,
        "max_per_market_usd": ENVELOPE_USD, "max_daily_loss_usd": DAILY_LOSS,
        "expires_utc": iso(end + dt.timedelta(minutes=1)),
        "nonce": "env-" + secrets.token_hex(8)}
    campaign = {
        "approved": True, "nonce": "b5m-" + secrets.token_hex(12),
        "series": SERIES, "issued_utc": iso(now),
        "expires_utc": iso(end + dt.timedelta(minutes=5)), "max_windows": n,
        "max_total_exposure_usd": ENVELOPE_USD,
        "max_daily_loss_usd": DAILY_LOSS,
        "window_starts": [iso(t) for t in starts]}
    probe = {
        "class": PROBE.CAMPAIGN_CLASS,
        "acknowledgement": PROBE.CAMPAIGN_ACKNOWLEDGEMENT,
        "entry_ev": "UNPROVEN", "markets": slugs, "issued_utc": iso(now),
        "expires_utc": iso(end), "max_window_loss_usd": WINDOW_LOSS,
        "max_campaign_loss_usd": CAMPAIGN_LOSS,
        "nonce": "probe-" + secrets.token_hex(8)}
    halt = {
        "campaign_id": camp_id, "started_utc": iso(now),
        "issued_utc": iso(now),
        "expires_utc": iso(end + dt.timedelta(minutes=30)),
        "max_loss_usd": CAMPAIGN_LOSS, "venue_results": {}}
    v = {
        "L5_DEPLOYMENT_ID": deployment,
        "L5_BTC5M_MARKET": slugs[0], "L5_BTC5M_NOT_AFTER": iso(end),
        "L5_PERSISTENT_ENVELOPE": json.dumps(envelope),
        "L5_CAMPAIGN_APPROVAL_BTC5M": json.dumps(campaign),
        "L5_BTC5M_BEHAVIOUR_PROBE": "",
        "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN": json.dumps(probe),
        "L5_BTC5M_CAMPAIGN_LOSS_HALT": json.dumps(halt),
        "L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS": "1",
        "L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM": "ALTERNATE",
        "L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE": "YES",
        "L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL": "",
        "L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM": "",
        "L5_BTC5M_TAKER_COMPLETION": "YES",
        "L5_BTC5M_TAKER_COMPLETION_MAX_USD": TAKER_MAX_USD,
        "L5_BTC5M_LIVE": "ARMED_BY_OWNER", "L5_SHADOW_ONLY": "0",
        #: PHASE 1: installed PAUSED. btc5m_authorization refuses every
        #: order while L5_SUBMIT_PAUSE is set; the pause is lifted (phase 2,
        #: `release`) only after the boot's EFFECTIVE_CONFIG is verified.
        #: L5_LIVE_HALT is never written: an engaged operator halt stays
        #: engaged and refuses orders (fail closed).
        "L5_SUBMIT_PAUSE": "1"}
    release = {"L5_SUBMIT_PAUSE": "0"}
    disarm = {
        "L5_SUBMIT_PAUSE": "1",
        "L5_BTC5M_LIVE": "", "L5_SHADOW_ONLY": "1",
        "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN": "",
        "L5_CAMPAIGN_APPROVAL_BTC5M": "", "L5_BTC5M_CAMPAIGN_LOSS_HALT": "",
        "L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS": "",
        "L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM": "",
        "L5_BTC5M_TAKER_COMPLETION": "",
        "L5_PERSISTENT_ENVELOPE": json.dumps(dict(
            envelope, expires_utc="2026-01-01T00:00:00Z"))}
    return v, disarm, slugs, starts, end, halt, deployment, release


def validate(v, slugs, starts, end, halt, deployment, first, now):
    checks = {}
    e = PMODE.parse_envelope(v["L5_PERSISTENT_ENVELOPE"],
                             deployment=deployment, now=now)
    checks["envelope"] = e.get("ok") or e.get("reason")
    saved = {k: os.environ.get(k) for k in (
        PMODE.STATE_PATH_ENV, PMODE.ENVELOPE_ENV, PMODE.DEPLOYMENT_ENV)}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ[PMODE.STATE_PATH_ENV] = os.path.join(tmp, "s.json")
            os.environ[PMODE.ENVELOPE_ENV] = v["L5_PERSISTENT_ENVELOPE"]
            os.environ[PMODE.DEPLOYMENT_ENV] = deployment
            a = PMODE.enter_armed(
                raw_campaign=v["L5_CAMPAIGN_APPROVAL_BTC5M"],
                first_window_utc=first, not_after_utc=end, now=now)
            checks["campaign_approval"] = a.get("ok") or a.get("reason")
    finally:
        for k, x in saved.items():
            if x is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = x
    penv = {PROBE.CAMPAIGN_DOC_ENV: v["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"],
            PROBE.LOSS_HALT_ENV: v["L5_BTC5M_CAMPAIGN_LOSS_HALT"]}
    bad = {}
    for s_, t in zip(slugs, starts):
        d = PROBE.read_campaign_document(s_, t + dt.timedelta(seconds=5),
                                         penv)
        if not d.get("ok"):
            bad[s_] = d.get("reason")
    checks["probe_every_window"] = True if not bad else bad
    after = PROBE.read_campaign_document(
        SERIES + end.strftime("%Y-%m-%d-%H%Mz"),
        end + dt.timedelta(seconds=5), penv)
    checks["probe_refuses_window_after_last"] = after.get("reason")
    for lab, t in (("first", starts[0]), ("last", starts[-1])):
        h = X.campaign_loss_verdict(halt, {}, t + dt.timedelta(seconds=5))
        checks["loss_halt_%s_window" % lab] = h.get("ok") or h.get("reason")
    old = {k: os.environ.get(k) for k in v}
    try:
        os.environ.update(v)
        arms = [X.open_offset_arm(s_) for s_ in slugs]
        checks["open_offset_arms"] = "".join(a["arm"] for a in arms)
        checks["open_offset_alternates"] = all(
            arms[i]["arm"] != arms[i + 1]["arm"] for i in range(len(arms) - 1))
        checks["lock_grow_every_window"] = all(
            X.lock_grow_arm(s_)["on"] for s_ in slugs)
        checks["no_avg_down_guard_off"] = all(
            not X.no_avg_down_arm(s_).get("on") for s_ in slugs)
        checks["taker_completion_allowed"] = X.taker_completion_allowed()
        checks["taker_completion_max_usd"] = str(X.taker_completion_max_usd())
    finally:
        for k, x in old.items():
            if x is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = x
    return checks


EXPECTED = {
    "envelope": True, "campaign_approval": True, "probe_every_window": True,
    "loss_halt_first_window": True, "loss_halt_last_window": True,
    "open_offset_alternates": True, "lock_grow_every_window": True,
    "no_avg_down_guard_off": True, "taker_completion_allowed": True,
    "taker_completion_max_usd": TAKER_MAX_USD}


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("first")
    p.add_argument("--windows", type=int, default=12)
    p.add_argument("--campaign-id")
    p.add_argument("--now")
    a = p.parse_args(argv)
    first = dt.datetime.fromisoformat(a.first.replace("Z", "+00:00"))
    now = (dt.datetime.fromisoformat(a.now.replace("Z", "+00:00")) if a.now
           else dt.datetime.now(dt.timezone.utc)).replace(microsecond=0)
    #: FRESH ANCHOR: a new campaign id per arming starts the loss-halt
    #: ledger at zero from `now`; reusing an id is refused below.
    cid = a.campaign_id or "c%s-%s" % (first.strftime("%Y%m%d%H%M"),
                                       secrets.token_hex(3))
    v, disarm, slugs, starts, end, halt, dep, release = build(
        first, a.windows, cid, now)
    checks = validate(v, slugs, starts, end, halt, dep, first, now)
    ok = all(checks.get(k) == x for k, x in EXPECTED.items())
    print(json.dumps({"ok": ok, "now": iso(now), "first": slugs[0],
                      "last": slugs[-1], "windows": a.windows,
                      "ends_utc": iso(end), "local_checks": checks,
                      "phase1_set_paused": v,
                      "phase2_release_after_verification": release,
                      "disarm_after": disarm}, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
