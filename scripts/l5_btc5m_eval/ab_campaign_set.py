"""Build the lock-and-grow A/B campaign variable set from R1's applied set (reports/evidence/r1_20261205/r1_stage1_set.json,
no credentials), shifted to a new start time, with exactly two additions. Validates it with the campaign preflight's
self_closing check. Values that only exist at arming time are left as FILL_AT_ARM markers and must be replaced then.
Usage: python3 scripts/l5_btc5m_eval/ab_campaign_set.py 2026-12-06T02:30:00Z [out.json] [--r2]
--r2 builds the R2 set instead: R1's set plus ONLY L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=YES.
Prints every key whose value differs from R1 other than by the time shift, so the one-variable claim is checked."""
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
added=sorted(set(out)-set(R1))
print('added keys:',added)
#: every value that changed for a reason OTHER than the time shift
#: (campaign id, nonce and arm-time markers excepted)
def _norm(x):
    x=TS.sub('<ts>',str(x));x=SLUG.sub('-<slug>',x)
    x=re.sub(r'btc5m-[a-z0-9-]*-20\d{6}-\d{4}z','<cid>',x)
    x=re.sub(r'"(nonce|anchor_lifetime_usd|issued_utc|started_utc)": "[^"]*"',r'"\1": "<arm>"',x)
    return x
print('values changed beyond time/id/arm markers:',[k for k in R1 if _norm(R1[k])!=_norm(out[k])])
sys.path.insert(0,CAND)
from src import l5_btc5m_campaign_preflight as P
v=P.self_closing(out)
print('self_closing:',v['verdict']);[print('  BLOCKED',r) for r in v['blocking']]
print('NOT_AFTER',out['L5_BTC5M_NOT_AFTER'],'| market',out['L5_BTC5M_MARKET'])
if len(sys.argv)>2: json.dump(out,open(sys.argv[2],'w'),indent=1,sort_keys=True)
