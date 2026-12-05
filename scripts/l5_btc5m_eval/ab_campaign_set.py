"""Build the lock-and-grow A/B campaign variable set from R1's applied set (reports/evidence/r1_20261205/r1_stage1_set.json,
no credentials), shifted to a new start time, with exactly two additions. Validates it with the campaign preflight's
self_closing check. Values that only exist at arming time are left as FILL_AT_ARM markers and must be replaced then.
Usage: python3 scripts/l5_btc5m_eval/ab_campaign_set.py 2026-12-06T02:30:00Z [out.json] [--r2]
--r2 builds the R2 set instead: R1's set plus ONLY L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=YES.
Prints every key whose value differs from R1 other than by the time shift, so the one-variable claim is checked.
A/B mode also ends ALL TRADING AUTHORITY AT THE CAMPAIGN END: every money-capable document (envelope, owner
approval, ceiling allowance, probe campaign) gets expires_utc = NOT_AFTER (R1 left the envelope and allowance
at +1 min and the approval at +5 min), and self_closing is checked with grace 0. Each validator refuses at
now >= expires_utc, so trading in the last window (it ends at NOT_AFTER) is unaffected; settlement and
reconciliation need no authorization (GET-only recover_settlements, transport-less resident monitor).
The loss halt (+30 min) is not money-capable: it can only stop trading."""
import json,re,sys,datetime as dt,os
#: self_closing lives on the candidate lineage (3e261e46e); point L5_CANDIDATE_ROOT at that checkout
CAND=os.environ.get('L5_CANDIDATE_ROOT','/home/user/wt-recovery')
R1=json.load(open('reports/evidence/r1_20261205/r1_stage1_set.json'))
R1_START=dt.datetime(2026,12,5,2,30,tzinfo=dt.timezone.utc)
R2='--r2' in sys.argv
sys.argv=[a for a in sys.argv if a!='--r2']
start=dt.datetime.fromisoformat(sys.argv[1].replace('Z','+00:00'))
assert start.minute%5==0 and start.second==0, 'start must be a 5-minute boundary'
delta=start-R1_START
TS=re.compile(r'(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})Z')
SLUG=re.compile(r'-(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})z')
def sh_ts(m):
    t=dt.datetime.fromisoformat('%sT%s:%s:%s+00:00'%m.groups())+delta;return t.strftime('%Y-%m-%dT%H:%M:%SZ')
def sh_slug(m):
    y,mo,d,h,mi=map(int,m.groups());t=dt.datetime(y,mo,d,h,mi,tzinfo=dt.timezone.utc)+delta
    return t.strftime('-%Y-%m-%d-%H%Mz')
cid=('btc5m-lockpreserve-r2-' if R2 else 'btc5m-lockgrow-ab-')+start.strftime('%Y%m%d-%H%Mz')
out={}
for k,v in R1.items():
    s=str(v)
    s=TS.sub(sh_ts,s);s=SLUG.sub(sh_slug,s)
    s=s.replace('btc5m-recovery-r1-20261205-0230z',cid)
    s=re.sub(r'"nonce": "[^"]*"','"nonce": "FILL_AT_ARM:new-nonce"',s)
    s=re.sub(r'"anchor_lifetime_usd": "[^"]*"','"anchor_lifetime_usd": "FILL_AT_ARM:account lifetime at arm"',s)
    s=re.sub(r'"(issued_utc|started_utc)": "[^"]*"',r'"\1": "FILL_AT_ARM:utc now"',s)
    out[k]=s
if R2:
    out['L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE']='YES'
else:
    out['L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE']='ALTERNATE'
    out['L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_MIN_USD']='0.01'
    #: PIN the one order path that is appended AFTER _lock_protect (so it is not floor-checked) to OFF. Its
    #: deployed value is redacted and no lane log reports the switch, so it is set rather than assumed.
    #: Removes a path, adds none (the late favourite never placed in R1).
    out['L5_LATE_FAVORITE']='OFF'
#: trading authority ends at the campaign end, not minutes after it
AUTH_DOCS=('L5_PERSISTENT_ENVELOPE','L5_CAMPAIGN_APPROVAL_BTC5M','L5_BTC5M_CEILING_ALLOWANCE',
           'L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN')
if not R2:
    for k in AUTH_DOCS:
        if k in out:
            out[k]=re.sub(r'"expires_utc": "[^"]*"','"expires_utc": "%s"'%out['L5_BTC5M_NOT_AFTER'],out[k])
added=sorted(set(out)-set(R1))
assert R2 or out.get('L5_LATE_FAVORITE')=='OFF'
print('added keys:',added)
#: every value that changed for a reason OTHER than the time shift
#: (campaign id, nonce and arm-time markers excepted)
def _norm(x):
    x=TS.sub('<ts>',str(x));x=SLUG.sub('-<slug>',x)
    x=re.sub(r'btc5m-[a-z0-9-]*-20\d{6}-\d{4}z','<cid>',x)
    x=re.sub(r'"(nonce|anchor_lifetime_usd|issued_utc|started_utc)": "[^"]*"',r'"\1": "<arm>"',x)
    return x
changed=[k for k in R1 if _norm(R1[k])!=_norm(out[k])]
print('values changed beyond time/id/arm markers:',changed)
for k in sorted(out):
    m=re.search(r'"expires_utc": "([^"]*)"',str(out[k]))
    if m: print('  expires_utc %-36s %s%s'%(k,m.group(1),'' if k in AUTH_DOCS else '  (stop-only, not money-capable)'))
sys.path.insert(0,CAND)
from src import l5_btc5m_campaign_preflight as P
v=P.self_closing(out)
print('self_closing:',v['verdict']);[print('  BLOCKED',r) for r in v['blocking']]
if not R2:
    v0=P.self_closing(out,grace_s=0)
    print('self_closing grace 0 (authority ends AT NOT_AFTER):',v0['verdict']);[print('  BLOCKED',r) for r in v0['blocking']]
print('NOT_AFTER',out['L5_BTC5M_NOT_AFTER'],'| market',out['L5_BTC5M_MARKET'])
if len(sys.argv)>2: json.dump(out,open(sys.argv[2],'w'),indent=1,sort_keys=True)
