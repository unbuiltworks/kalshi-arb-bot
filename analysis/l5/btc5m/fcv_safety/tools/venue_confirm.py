import json,sys
S=sys.argv[1]
v={}
for l in open(S+'/venue_full.tsv'):
    p=l.rstrip('\n').split('\t'); v[p[0]]=p[1:]
tot=[0,0,0,0.0,0]
for f in ['btc5m-larger24-20261210-2325z','btc5m-acab24-20261211-0315z','btc5m-fcvab24-20261211-0550z']:
    own={}
    for l in open(f'{S}/sanitized/{f}.txt'):
        k,_,j=l.partition(' ')
        d=json.loads(j)
        if k=='L5_BTC5M_SETTLE_RECON': own[d['market']]=(d['outcome_own'],d['verified'])
    ms=sorted(own)
    unver=[m for m in ms if not own[m][1]]
    hit=[m for m in ms if m in v and v[m][4]=='VENUE_SETTLEMENT_PX']
    uh=[m for m in unver if m in hit]
    agree=sum(1 for m in hit if own[m][0]==('UP' if v[m][0].startswith('1') else 'DOWN'))
    net=sum(float(v[m][1]) for m in hit); mp=sum(float(v[m][2]) for m in hit); rp=sum(float(v[m][3]) for m in hit)
    print(f"{f}: windows {len(ms)} unverified {len(unver)} venue-confirmed {len(hit)} (of unverified {len(uh)}) outcome agree {agree}/{len(hit)} net {net:+.4f} matched {mp:+.4f} residual {rp:+.4f}")
    tot[0]+=len(ms);tot[1]+=len(unver);tot[2]+=len(uh);tot[3]+=net;tot[4]+=len(hit)
print('total windows',tot[0],'unverified',tot[1],'confirmed-of-unverified',tot[2],'confirmed',tot[4],'net %+.4f'%tot[3])
