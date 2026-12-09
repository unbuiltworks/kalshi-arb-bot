import json,sys
SLACK=float(sys.argv[2])
sys.path.insert(0,'combo/analysis/l5/crypto_combo');sys.path.insert(0,'combo')
import sequential_replay as sr
from fractions import Fraction as Fr
st=json.load(open('rec/store.json'))
d=json.load(open(sys.argv[1]))
res={"TT":[0,0,0,0],"AT":[0,0,0,0]}  # [live_fill&rule_fill, live_fill&rule_no, live_no&rule_fill, live_no&rule_no]
delays={"TT":[],"AT":[]};n=0;mk=set()
for e in d['deploy']:
    j=json.loads(e['message'].split(' ',1)[1])
    for o in j.get('orders',[]):
        s=j['market'];tr=st['trades'].get(s)
        if not tr: continue
        mk.add(s)
        trades=sorted((sr.ts(t[1]),Fr(t[2]),Fr(t[3])) for t in tr)
        t0=sr.ts(o['venue']['createTime']);t1=sr.ts(o['venue']['lastTransactTime'])
        if trades[0][0]>t0: continue
        p=Fr(o['price']);qty=Fr(o['qty']);live=Fr(o['filled_qty'])>0
        side=o['side']
        for rule in ("TT","AT"):
            v=Fr(0);tf=None
            for t,px,q in trades:
                if t<t0+sr.LATENCY_S or t>t1+(SLACK if live else 0): continue
                hit=(px<p if rule=="TT" else px<=p) if side=="UP" else (px>1-p if rule=="TT" else px>=1-p)
                if hit:
                    v+=q
                    if v>=qty and tf is None: tf=t
            rf=v>=qty
            k=(0 if rf else 1) if live else (2 if rf else 3)
            res[rule][k]+=1
            if live and rf: delays[rule].append(round(tf-t1,2))
        n+=1
print("orders",n,"windows",len(mk))
for r,v in res.items(): print(r,"live&rule",v[0],"live&!rule",v[1],"!live&rule",v[2],"!live&!rule",v[3],"median(rule_t - live_t)",sorted(delays[r])[len(delays[r])//2] if delays[r] else None)
