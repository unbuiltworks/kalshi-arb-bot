"""R1 MAKER-ONLY RECOVERY CAMPAIGN. Build, and locally validate, the variable
set that arms ONE BTC5m campaign of N consecutive windows with recovery
MODE=MAKER and the recovery-only pair-cap exemption. Prints JSON; changes
nothing. Identical to arm_next.py (the 1800z campaign) except the two
recovery flags, their local checks, and their removal in disarm_after.
L5_BTC5M_RECOVERY_TAKER is never set (absent = no recovery cross).
Run from a checkout of release 7468d18663658a216b8100e83c3907f3ad875b58.

usage: arm_next.py <first_window_start_utc ISO> <n_windows> <A|B>
                   <campaign_id> <anchor_lifetime_usd> [--fixture PATH]
                   [market=venue_result ...]

OPTION (NOT APPLIED): identical to arm_0315.py except the envelope grants
taker_allowed=true SOLELY so a STRADDLE_COMPLETION may cross (envelope
taker_allowed + L5_BTC5M_TAKER_COMPLETION=YES + probe completion
PAYOFF_AWARE_BOUNDED -> per-step Params.taker_completion_only; cap 0.90), and the taker
completion variables are pinned explicitly. Taker ENTRY stays refused by
code (src/l5_btc5m_execution.py `_place`: only reason STRADDLE_COMPLETION
enters the crossing path, every other crossing order keeps TAKER_NEVER_SENT;
src/l5_behaviour_probe.py preconditions: params.taker_allowed -> PROBE_REFUSES_TAKER;
test_a_taker_entry_is_never_admitted_even_when_authorized).
--fixture writes the set with L5_SUBMIT_PAUSE=1 for the e2e tests.

  A = the controller as it runs today; B = A + heavy-underdog STOP_ADDING
  campaign_id: names the cumulative loss halt's ledger; a NEW id starts the
    $0.60 count at zero from now. market=venue_result is only needed for
    markets settled under the SAME id before this arming.

Fixed here, as the owner approved: envelope $0.60 (aggregate, per market,
daily), window loss $0.20, campaign loss $0.60, taker not allowed, at most
24 windows inside two hours. Clip, side cap and unmatched cap are the
service's own variables and are not set here. Every document is checked
with the service's own parsers before anything is printed.
"""
import datetime as dt
import json
import os
import secrets
import sys
import tempfile
from decimal import Decimal as D_

sys.path.insert(0, ".")
os.environ.setdefault("L5_BTC5M_CONTROLLER", "ON")
from src import l5_behaviour_probe as PROBE          # noqa: E402
from src import l5_btc5m_execution as X              # noqa: E402
from src import l5_persistent_mode as PMODE          # noqa: E402

SERIES = "cpc-btc-updown-5m-"
DEPLOYMENT = "btc5m-campaign-20261204"  # unchanged: the lane's existing L5_DEPLOYMENT_ID
ENVELOPE_USD, WINDOW_LOSS = "0.55", "0.20"
#: owner-approved 2026-11-21 for the two-hour test: the campaign stops at
#: 1.50 lost; the lane's daily loss allowance is 2.00. Exposure is unchanged.
CAMPAIGN_LOSS, DAILY_LOSS = "0.60", "0.60"
#: one completion may spend at most the unmatched cap
TAKER_MAX_USD = "0.10"


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def main():
    first = dt.datetime.fromisoformat(sys.argv[1].replace("Z", "+00:00"))
    n = int(sys.argv[2])
    arm, camp_id = sys.argv[3], sys.argv[4]
    anchor = sys.argv[5]
    float(anchor)
    rest = sys.argv[6:]
    fixture = None
    if "--fixture" in rest:
        i = rest.index("--fixture"); fixture = rest[i + 1]
        rest = rest[:i] + rest[i + 2:]
    venue = dict(a.split("=", 1) for a in rest)
    assert arm in ("A", "B") and first.second == 0 and first.minute % 5 == 0
    assert 1 <= n <= PROBE.MAX_CAMPAIGN_WINDOWS
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    starts = [first + dt.timedelta(minutes=5 * i) for i in range(n)]
    end = starts[-1] + dt.timedelta(minutes=5)
    slugs = [SERIES + t.strftime("%Y-%m-%d-%H%Mz") for t in starts]
    envelope = {
        "approved": True, "mode": "PERSISTENT", "deployment": DEPLOYMENT,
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
        "nonce": "probe-" + secrets.token_hex(8),
        "completion": PROBE.COMPLETION_PAYOFF_AWARE}
    halt = {
        "campaign_id": camp_id, "started_utc": iso(now),
        "issued_utc": iso(now),
        "expires_utc": iso(end + dt.timedelta(minutes=30)),
        "max_loss_usd": CAMPAIGN_LOSS, "venue_results": venue}
    v = {
        "L5_DEPLOYMENT_ID": DEPLOYMENT,
        "L5_BTC5M_MARKET": slugs[0], "L5_BTC5M_NOT_AFTER": iso(end),
        "L5_PERSISTENT_ENVELOPE": json.dumps(envelope),
        "L5_CAMPAIGN_APPROVAL_BTC5M": json.dumps(campaign),
        "L5_BTC5M_BEHAVIOUR_PROBE": "",
        "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN": json.dumps(probe),
        "L5_BTC5M_CAMPAIGN_LOSS_HALT": json.dumps(halt),
        "L5_BTC5M_STRADDLE_HEAVY_UNDERDOG": (
            "STOP_ADDING" if arm == "B" else ""),
        "L5_BTC5M_LIVE": "ARMED_BY_OWNER", "L5_SHADOW_ONLY": "0",
        "L5_SUBMIT_PAUSE": "0", "L5_LIVE_HALT": "",
        #: SAME approved anchor and allowance: no reset, losses since the
        #: anchor keep counting; only the expiry follows the new campaign
        "L5_BTC5M_CEILING_ALLOWANCE": json.dumps({
            "campaign_id": camp_id, "anchor_lifetime_usd": anchor,
            "allowance_usd": "0.60", "issued_utc": iso(now),
            "expires_utc": iso(end + dt.timedelta(minutes=1))}),
        "L5_BTC5M_STRADDLE_TRAJECTORY_DIP_USD": "0.02",
        #: limits pinned explicitly (previously left at service values)
        "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "0.30",
        "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD": "0.10",
        "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD": WINDOW_LOSS,
        #: SELECTIVE TAKER COMPLETION, completion only
        "L5_BTC5M_TAKER_COMPLETION": "YES",
        "L5_BTC5M_TAKER_COMPLETION_MAX_USD": TAKER_MAX_USD,
        "L5_BTC5M_TAKER_MIN_MARGIN": "0.01",
        "L5_BTC5M_TAKER_SLIPPAGE_TICKS": "1",
        "L5_BTC5M_TAKER_FEE_COEF_FLOOR": "0.11",
        "L5_BTC5M_COMPLETION_PAIR_COST": "0.96",
        "L5_BTC5M_STRADDLE_MAX_COMPLETED_PAIR_COST": "0.96",
        #: R1: MAKER recovery + recovery-only pair-cap exemption. TAKER unset.
        X.STRADDLE_RECOVERY_MODE_ENV: "MAKER",
        X.RECOVERY_PAIR_CAP_EXEMPT_ENV: "YES"}
    assert X.RECOVERY_TAKER_ENV not in v
    disarm = {
        X.STRADDLE_RECOVERY_MODE_ENV: "",
        X.RECOVERY_PAIR_CAP_EXEMPT_ENV: "",
        #: R1 close restores the deploy-time submission lock
        "L5_SUBMIT_PAUSE": "1",
        "L5_BTC5M_LIVE": "", "L5_SHADOW_ONLY": "1",
        "L5_BTC5M_BEHAVIOUR_PROBE": "",
        "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN": "",
        "L5_CAMPAIGN_APPROVAL_BTC5M": "",
        "L5_BTC5M_CAMPAIGN_LOSS_HALT": "",
        "L5_BTC5M_STRADDLE_HEAVY_UNDERDOG": "",
        "L5_BTC5M_TAKER_COMPLETION": "",
        "L5_PERSISTENT_ENVELOPE": json.dumps(dict(
            envelope, expires_utc="2026-01-01T00:00:00Z"))}

    checks = {}
    e = PMODE.parse_envelope(v["L5_PERSISTENT_ENVELOPE"],
                             deployment=DEPLOYMENT, now=now)
    checks["envelope"] = e.get("ok") or e.get("reason")
    with tempfile.TemporaryDirectory() as tmp:
        os.environ[PMODE.STATE_PATH_ENV] = os.path.join(tmp, "s.json")
        os.environ[PMODE.ENVELOPE_ENV] = v["L5_PERSISTENT_ENVELOPE"]
        os.environ[PMODE.DEPLOYMENT_ENV] = DEPLOYMENT
        a = PMODE.enter_armed(
            raw_campaign=v["L5_CAMPAIGN_APPROVAL_BTC5M"],
            first_window_utc=first, not_after_utc=end, now=now)
        checks["campaign_approval"] = a.get("ok") or a.get("reason")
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
    checks["probe_refuses_the_window_after_the_last"] = after.get("reason")
    for lab, t in (("first", starts[0]), ("last", starts[-1])):
        h = X.campaign_loss_verdict(halt, {}, t + dt.timedelta(seconds=5))
        checks["campaign_loss_halt_%s_window" % lab] = (
            h.get("ok") or h.get("reason"))
    #: recovery switches exactly as the release reads them
    saved = {k: os.environ.get(k) for k in (X.STRADDLE_RECOVERY_MODE_ENV,
             X.RECOVERY_PAIR_CAP_EXEMPT_ENV, X.RECOVERY_TAKER_ENV)}
    os.environ[X.STRADDLE_RECOVERY_MODE_ENV] = v[X.STRADDLE_RECOVERY_MODE_ENV]
    os.environ[X.RECOVERY_PAIR_CAP_EXEMPT_ENV] = \
        v[X.RECOVERY_PAIR_CAP_EXEMPT_ENV]
    os.environ.pop(X.RECOVERY_TAKER_ENV, None)
    checks["recovery_mode"] = X.straddle_recovery_mode()
    checks["recovery_pair_cap_exempt"] = X.recovery_pair_cap_exempt()
    checks["recovery_taker_allowed"] = X.recovery_taker_allowed()
    for k, val in disarm.items():
        if k in (X.STRADDLE_RECOVERY_MODE_ENV, X.RECOVERY_PAIR_CAP_EXEMPT_ENV):
            os.environ[k] = val
    checks["after_disarm_recovery_mode"] = X.straddle_recovery_mode()
    checks["after_disarm_pair_cap_exempt"] = X.recovery_pair_cap_exempt()
    for k, val in saved.items():
        if val is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = val
    from src import l5_btc5m_runner as R
    for lab, t in (("first", starts[0]), ("last", starts[-1])):
        al = R.ceiling_allowance(D_(anchor), t + dt.timedelta(seconds=5),
                                 env=v)
        checks["ceiling_allowance_%s_window_at_anchor" % lab] = (
            al.get("room_usd") if al.get("ok") else al.get("why"))
    if fixture:
        fx = dict(v, L5_SUBMIT_PAUSE="1", L5_BTC5M_LIVE="")
        json.dump(fx, open(fixture, "w"), indent=1)
    print(json.dumps({"now": iso(now), "first": slugs[0], "last": slugs[-1],
                      "windows": n, "ends_utc": iso(end), "arm": arm,
                      "local_checks": checks, "set": v,
                      "disarm_after": disarm}, indent=1))


if __name__ == "__main__":
    main()
