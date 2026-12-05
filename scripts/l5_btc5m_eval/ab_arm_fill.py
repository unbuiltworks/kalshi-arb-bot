"""Fill the FROZEN lock-and-grow A/B set (ab_set_20261205-1500z.json, sha256 a6a9a554...) with the arm-time
values ONLY (fresh nonces, issued/started = now, the allowance anchor) and run every local check with the
release's own parsers. Prints JSON; changes nothing. Run from a checkout of 3e261e46e:
  cd /home/user/wt-recovery && python3 /home/user/kalshi-arb-bot/scripts/l5_btc5m_eval/ab_arm_fill.py <anchor> [out.json]
The anchor is the lane's OWN combined lifetime figure (account_risk(): lifetime + btc5m lifetime losses added
+ venue-basis losses added), not the account service's lifetime alone."""
import datetime as dt, hashlib, json, os, re, secrets, sys, tempfile
from decimal import Decimal as D
sys.path.insert(0, ".")
os.environ.setdefault("L5_BTC5M_CONTROLLER", "ON")
from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_execution as X
from src import l5_persistent_mode as PMODE
from src import l5_btc5m_runner as R
from src import l5_btc5m_campaign_preflight as P
from src import l5_btc5m_controller as C
FROZEN = "/home/user/kalshi-arb-bot/reports/evidence/lockgrow_20261205/ab_set_20261205-1500z.json"
SHA = "a6a9a5545c7efc0c71bb00327893cd871f2269e61bbfeae648d9579df7324f38"
assert hashlib.sha256(open(FROZEN, "rb").read()).hexdigest() == SHA, "frozen set changed"
F = json.load(open(FROZEN))
anchor = sys.argv[1]; D(anchor)
now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
v = {}
for k, s in F.items():
    s = s.replace('"FILL_AT_ARM:utc now"', '"%s"' % iso(now))
    s = s.replace('"FILL_AT_ARM:account lifetime at arm"', '"%s"' % anchor)
    if "FILL_AT_ARM:new-nonce" in s:
        pre = {"L5_PERSISTENT_ENVELOPE": "env-" + secrets.token_hex(8),
               "L5_CAMPAIGN_APPROVAL_BTC5M": "b5m-" + secrets.token_hex(12),
               "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN": "probe-" + secrets.token_hex(8)}[k]
        s = s.replace('"FILL_AT_ARM:new-nonce"', '"%s"' % pre)
    assert "FILL_AT_ARM" not in s, k
    v[k] = s
#: identical to the frozen set except the arm-time fields
def norm(x):
    return re.sub(r'"(nonce|anchor_lifetime_usd|issued_utc|started_utc)": "[^"]*"', r'"\1": "<arm>"', x)
assert set(v) == set(F) and all(norm(v[k]) == norm(F[k]) for k in F)
DEP = v["L5_DEPLOYMENT_ID"]
end = dt.datetime.fromisoformat(v["L5_BTC5M_NOT_AFTER"].replace("Z", "+00:00"))
camp = json.loads(v["L5_CAMPAIGN_APPROVAL_BTC5M"])
starts = [dt.datetime.fromisoformat(t.replace("Z", "+00:00")) for t in camp["window_starts"]]
slugs = ["cpc-btc-updown-5m-" + t.strftime("%Y-%m-%d-%H%Mz") for t in starts]
ck = {}
e = PMODE.parse_envelope(v["L5_PERSISTENT_ENVELOPE"], deployment=DEP, now=now)
ck["envelope"] = e.get("ok") or e.get("reason")
e2 = PMODE.parse_envelope(v["L5_PERSISTENT_ENVELOPE"], deployment=DEP, now=end)
ck["envelope_at_17:00:00Z"] = e2.get("ok") or e2.get("reason")
with tempfile.TemporaryDirectory() as tmp:
    os.environ[PMODE.STATE_PATH_ENV] = os.path.join(tmp, "s.json")
    os.environ[PMODE.ENVELOPE_ENV] = v["L5_PERSISTENT_ENVELOPE"]
    os.environ[PMODE.DEPLOYMENT_ENV] = DEP
    a = PMODE.enter_armed(raw_campaign=v["L5_CAMPAIGN_APPROVAL_BTC5M"],
                          first_window_utc=starts[0], not_after_utc=end, now=now)
    ck["campaign_approval"] = a.get("ok") or a.get("reason")
penv = {PROBE.CAMPAIGN_DOC_ENV: v["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"],
        PROBE.LOSS_HALT_ENV: v["L5_BTC5M_CAMPAIGN_LOSS_HALT"]}
bad = {s: d.get("reason") for s, t in zip(slugs, starts)
       for d in [PROBE.read_campaign_document(s, t + dt.timedelta(seconds=5), penv)] if not d.get("ok")}
ck["probe_every_window"] = True if not bad else bad
ck["probe_window_after_last"] = PROBE.read_campaign_document(
    "cpc-btc-updown-5m-" + end.strftime("%Y-%m-%d-%H%Mz"), end + dt.timedelta(seconds=5), penv).get("reason")
halt = json.loads(v["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
for lab, t in (("first", starts[0]), ("last", starts[-1])):
    h = X.campaign_loss_verdict(halt, {}, t + dt.timedelta(seconds=5))
    ck["campaign_loss_halt_%s" % lab] = h.get("ok") or h.get("reason")
for lab, t in (("first", starts[0]), ("last", starts[-1]), ("at_17:00:00Z", end)):
    al = R.ceiling_allowance(D(anchor), t + dt.timedelta(seconds=5) if lab != "at_17:00:00Z" else end, env=v)
    ck["allowance_room_%s_at_anchor" % lab] = al.get("room_usd") if al.get("ok") else al.get("why")
saved = dict(os.environ)
os.environ.update({k: v[k] for k in v if k.startswith("L5_BTC5M_STRADDLE") or k.startswith("L5_BTC5M_RECOVERY")
                   or k.startswith("L5_BTC5M_TAKER") or k == "L5_LATE_FAVORITE"})
os.environ.pop(X.RECOVERY_TAKER_ENV, None)
ck["recovery_mode"] = X.straddle_recovery_mode()
ck["recovery_pair_cap_exempt"] = X.recovery_pair_cap_exempt()
ck["recovery_taker_allowed"] = X.recovery_taker_allowed()
from src import l5_late_favorite as LF
ck["late_favorite_enabled"] = LF.enabled()
os.environ.clear(); os.environ.update(saved)
sc = P.self_closing(v); sc0 = P.self_closing(v, grace_s=0)
ck["self_closing"] = sc["verdict"]; ck["self_closing_grace0"] = sc0["verdict"]
exp = {k: m.group(1) for k in v for m in [re.search(r'"expires_utc": "([^"]*)"', v[k])] if m}
print(json.dumps({"now": iso(now), "first": slugs[0], "last": slugs[-1], "windows": len(slugs),
                  "arms": "".join("B" if ((t.hour*60+t.minute)//5) % 2 else "A" for t in starts),
                  "not_after": v["L5_BTC5M_NOT_AFTER"], "expires": exp, "anchor": anchor,
                  "local_checks": ck}, indent=1))
if len(sys.argv) > 2:
    json.dump(v, open(sys.argv[2], "w"), indent=1, sort_keys=True)
