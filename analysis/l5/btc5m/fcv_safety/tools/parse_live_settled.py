import json,sys,glob,re
out={}
for f in sys.argv[2:]:
    d=json.load(open(f))
    for e in d['deploy']:
        m=e['message']
        if not m.startswith('L5_LIVE_SETTLED '): continue
        j=json.loads(m.split(' ',1)[1])
        if not j.get('market','').startswith('cpc-btc-updown-5m'): continue
        out[j['market']]=(j.get('yes_value'),j.get('settlement_pnl'),j.get('matched_pnl'),j.get('residual_pnl'),j.get('resolution_source'),j.get('venue_state'),j.get('retired'))
with open(sys.argv[1],'a') as fh:
    for k,v in sorted(out.items()): fh.write('\t'.join([k]+[str(x) for x in v])+'\n')
print(len(out), sorted(out)[:1], sorted(out)[-1:])
