"""Build the OPENING-OFFSET MEASUREMENT PROBE arming set (reports/l5_btc5m_open_offset_measurement_probe_20261206.md)
and run every local check with the probe build's own parsers. Prints JSON; changes nothing; arms nothing.
BEHAVIOUR / MEASUREMENT PROBE -- ENTRY EV UNPROVEN. NOT AUTHORIZED.

Base: the frozen lock-and-grow set ab_set_20261205-1500z.json (sha256 a6a9a554...), as for the 2200z guard A/B
(navd_ab_set.py). Changes:
  * window list / expiries / campaign ids rebuilt for the requested 12-window block;
  * LOCK_PRESERVE YES in every window (as 2200z);
  * STRADDLE_OPEN_OFFSET_TICKS=2, STRADDLE_OPEN_OFFSET_ARM=ALTERNATE: THE ONLY BEHAVIOURAL DIFFERENCE BETWEEN ARMS
    (odd 5-minute window = T, opening legs 2 ticks below the bid; even = C, at the bid);
  * the no-averaging-down guard is NOT set in either arm: its ALTERNATE arm has the SAME parity as this one, so
    keeping 2200z's guard A/B would alias the two treatments (declared deviation from "as the 2200z campaign");
  * ACTION_EVAL not set (as 2200z);
  * every loss ceiling tightened from 0.60 to --loss (default 0.15, never above 0.15). Exposure caps unchanged;
    per-window loss 0.20 and taker completion at max $0.10 unchanged (no taker expansion, no capital increase);
  * LATE_EXTEND_CUTOFF_S and COMPLETION_MAX_DEPTH_TICKS are NOT set (absent = off).

Run from a checkout of the PROBE build (dd840d06c), which has the option and its arm parser:
  cd <checkout of dd840d06c> && python3 /home/user/kalshi-arb-bot/scripts/l5_btc5m_eval/open_offset/oo_probe_set.py \
      2026-12-06T22:00:00Z <anchor> [--loss 0.15] [--now ISO] [--out set.json]
<anchor> is the lane's OWN combined lifetime figure at arm time (two-step anchor, as 2200z)."""
import argparse, datetime as dt, hashlib, json, os, secrets, sys, tempfile
from decimal import Decimal as D
sys.path.insert(0, ".")
os.environ.setdefault("L5_BTC5M_CONTROLLER", "ON")
from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_execution as X
from src import l5_persistent_mode as PMODE
from src import l5_btc5m_runner as R
from src import l5_btc5m_campaign_preflight as P

FROZEN = "/home/user/kalshi-arb-bot/reports/evidence/lockgrow_20261205/ab_set_20261205-1500z.json"
SHA = "a6a9a5545c7efc0c71bb00327893cd871f2269e61bbfeae648d9579df7324f38"
CLOSE = "/home/user/kalshi-arb-bot/reports/evidence/lockgrow_20261205/ab_close_set.json"

ap = argparse.ArgumentParser()
ap.add_argument("first_window")
ap.add_argument("anchor")
ap.add_argument("--loss", default="0.15")
ap.add_argument("--now")
ap.add_argument("--out")
a = ap.parse_args()
assert hashlib.sha256(open(FROZEN, "rb").read()).hexdigest() == SHA, "frozen base changed"
F = json.load(open(FROZEN))
loss = D(a.loss); D(a.anchor)
assert D("0") < loss <= D("0.15"), "probe loss ceiling is at most 0.15; it may only tighten"
assert hasattr(X, "open_offset_arm"), "run from a checkout of the probe build (dd840d06c)"
t0 = dt.datetime.fromisoformat(a.first_window.replace("Z", "+00:00"))
assert t0.minute % 5 == 0 and t0.second == 0
now = (dt.datetime.fromisoformat(a.now.replace("Z", "+00:00")) if a.now
       else dt.datetime.now(dt.timezone.utc)).replace(microsecond=0)
iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
starts = [t0 + dt.timedelta(minutes=5 * i) for i in range(12)]
slugs = ["cpc-btc-updown-5m-" + t.strftime("%Y-%m-%d-%H%Mz") for t in starts]
end = starts[-1] + dt.timedelta(minutes=5)
cid = "btc5m-open-offset-probe-" + t0.strftime("%Y%m%d-%H%Mz")
L = str(loss)

v = dict(F)
probe = json.loads(F["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
probe.update(markets=slugs, issued_utc=iso(now), expires_utc=iso(end), max_campaign_loss_usd=L,
             nonce="probe-" + secrets.token_hex(8))
v["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"] = json.dumps(probe)
halt = json.loads(F["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
halt.update(campaign_id=cid, started_utc=iso(now), issued_utc=iso(now),
            expires_utc=iso(end + dt.timedelta(minutes=30)), max_loss_usd=L, venue_results={})
v["L5_BTC5M_CAMPAIGN_LOSS_HALT"] = json.dumps(halt)
allow = json.loads(F["L5_BTC5M_CEILING_ALLOWANCE"])
allow.update(campaign_id=cid, anchor_lifetime_usd=a.anchor, allowance_usd=L, issued_utc=iso(now),
             expires_utc=iso(end))
v["L5_BTC5M_CEILING_ALLOWANCE"] = json.dumps(allow)
camp = json.loads(F["L5_CAMPAIGN_APPROVAL_BTC5M"])
camp.update(nonce="b5m-" + secrets.token_hex(12), issued_utc=iso(now), expires_utc=iso(end),
            max_daily_loss_usd=L, window_starts=[iso(t) for t in starts])
v["L5_CAMPAIGN_APPROVAL_BTC5M"] = json.dumps(camp)
env = json.loads(F["L5_PERSISTENT_ENVELOPE"])
env.update(max_daily_loss_usd=L, expires_utc=iso(end), nonce="env-" + secrets.token_hex(8))
v["L5_PERSISTENT_ENVELOPE"] = json.dumps(env)
v["L5_BTC5M_MARKET"] = slugs[0]
v["L5_BTC5M_NOT_AFTER"] = iso(end)
v["L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE"] = "YES"
v["L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS"] = "2"
v["L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM"] = "ALTERNATE"
for k in ("L5_BTC5M_STRADDLE_LATE_EXTEND_CUTOFF_S", "L5_BTC5M_STRADDLE_COMPLETION_MAX_DEPTH_TICKS",
          "L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL", "L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM", "L5_BTC5M_ACTION_EVAL",
          "L5_BTC5M_STRADDLE_BELOW_TICKS", "L5_BTC5M_STRADDLE_JOIN_TICKS"):
    assert k not in v

#: every non-time value the base had, except the declared changes, is unchanged
DECLARED = {"L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN", "L5_BTC5M_CAMPAIGN_LOSS_HALT",
            "L5_BTC5M_CEILING_ALLOWANCE", "L5_CAMPAIGN_APPROVAL_BTC5M", "L5_PERSISTENT_ENVELOPE",
            "L5_BTC5M_MARKET", "L5_BTC5M_NOT_AFTER", "L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE"}
assert all(v[k] == F[k] for k in F if k not in DECLARED)
added = sorted(set(v) - set(F))

ck = {}
DEP = v["L5_DEPLOYMENT_ID"]
e = PMODE.parse_envelope(v["L5_PERSISTENT_ENVELOPE"], deployment=DEP, now=now)
ck["envelope"] = e.get("ok") or e.get("reason")
with tempfile.TemporaryDirectory() as tmp:
    saved = dict(os.environ)
    os.environ[PMODE.STATE_PATH_ENV] = os.path.join(tmp, "s.json")
    os.environ[PMODE.ENVELOPE_ENV] = v["L5_PERSISTENT_ENVELOPE"]
    os.environ[PMODE.DEPLOYMENT_ENV] = DEP
    ar = PMODE.enter_armed(raw_campaign=v["L5_CAMPAIGN_APPROVAL_BTC5M"],
                           first_window_utc=starts[0], not_after_utc=end, now=now)
    ck["campaign_approval"] = ar.get("ok") or ar.get("reason")
    os.environ.clear(); os.environ.update(saved)
penv = {PROBE.CAMPAIGN_DOC_ENV: v["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"],
        PROBE.LOSS_HALT_ENV: v["L5_BTC5M_CAMPAIGN_LOSS_HALT"]}
bad = {s: d.get("reason") for s, t in zip(slugs, starts)
       for d in [PROBE.read_campaign_document(s, t + dt.timedelta(seconds=5), penv)] if not d.get("ok")}
ck["probe_every_window"] = True if not bad else bad
ck["probe_window_after_last"] = PROBE.read_campaign_document(
    "cpc-btc-updown-5m-" + end.strftime("%Y-%m-%d-%H%Mz"), end + dt.timedelta(seconds=5), penv).get("reason")
for lab, t in (("first", starts[0]), ("last", starts[-1])):
    h = X.campaign_loss_verdict(json.loads(v["L5_BTC5M_CAMPAIGN_LOSS_HALT"]), {}, t + dt.timedelta(seconds=5))
    ck["campaign_loss_halt_%s" % lab] = h.get("room_usd") if h.get("ok") else h.get("reason")
for lab, t in (("first", starts[0] + dt.timedelta(seconds=5)), ("last", starts[-1] + dt.timedelta(seconds=5)),
               ("at_not_after", end)):
    al = R.ceiling_allowance(D(a.anchor), t, env=v)
    ck["allowance_room_%s" % lab] = al.get("room_usd") if al.get("ok") else al.get("why")
saved = dict(os.environ)
os.environ.update({k: v[k] for k in v if k.startswith(("L5_BTC5M_STRADDLE", "L5_BTC5M_RECOVERY",
                                                       "L5_BTC5M_TAKER", "L5_BTC5M_ACTION"))
                   or k == "L5_LATE_FAVORITE"})
os.environ.pop(X.RECOVERY_TAKER_ENV, None)
ck["recovery_mode"] = X.straddle_recovery_mode()
ck["recovery_taker_allowed"] = X.recovery_taker_allowed()
ck["guard_tol"] = X.straddle_no_avg_down_tol()
ck["open_offset_ticks"] = X.straddle_open_offset_ticks()
ck["below_ticks"] = X.straddle_below_ticks()
ck["extend_cutoff_s"] = X.straddle_extend_cutoff_s()
ck["completion_max_depth_ticks"] = X.straddle_completion_max_depth_ticks()
ck["action_eval"] = X.action_eval_on()
arms = {s: X.open_offset_arm(s)["arm"] for s in slugs}
guard = {s: X.no_avg_down_arm(s)["mode"] for s in slugs}
lg = {s: X.lock_grow_arm(s)["on"] for s in slugs}
from src import l5_late_favorite as LF
ck["late_favorite_enabled"] = LF.enabled()
os.environ.clear(); os.environ.update(saved)
ck["lock_grow_on_every_window"] = all(lg.values())
ck["arms_T"] = sum(1 for x in arms.values() if x == "T")
ck["arms_C"] = sum(1 for x in arms.values() if x == "C")
ck["guard_off_every_window"] = all(m == "OFF" for m in guard.values())
sc = P.self_closing(v); sc0 = P.self_closing(v, grace_s=0)
ck["self_closing"] = sc["verdict"]; ck["self_closing_grace0"] = sc0["verdict"]
close = json.load(open(CLOSE))
for k in ("L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS", "L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM",
          "L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL", "L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM", "L5_BTC5M_ACTION_EVAL"):
    close[k] = ""
ck["close_set_clears_every_added_key"] = all(k in close for k in added)
print(json.dumps({"now": iso(now), "campaign_id": cid, "first": slugs[0], "last": slugs[-1],
                  "windows": len(slugs), "arms": "".join(arms[s] for s in slugs),
                  "not_after": v["L5_BTC5M_NOT_AFTER"], "loss_ceiling_usd": L, "anchor": a.anchor,
                  "added_keys": added, "local_checks": ck}, indent=1))
if a.out:
    json.dump({"set": v, "close": close}, open(a.out, "w"), indent=1, sort_keys=True)
