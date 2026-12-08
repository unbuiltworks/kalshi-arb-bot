import pickle,random,statistics,collections
allr=pickle.load(open('synth.pkl','rb'))
V=['T1a','T1b','T2a','T2b','T4a','T4b','T5a','T5b']
def boot(per_w,B=4000,seed=5):
    ks=list(per_w);rng=random.Random(seed);xs=[]
    for _ in range(B):
        s=[per_w[rng.choice(ks)] for _ in ks];xs.append(sum(s)/len(s))
    xs.sort();return round(statistics.mean(per_w.values()),4),round(xs[int(.025*B)],4),round(xs[int(.975*B)],4)
for lat,R in sorted(allr.items()):
    for part in (False,True):
        P=[r for r in R if r['test']==part];W=sorted(set(r['slug'] for r in P))
        base_w={w:sum(r['val'] for r in P if r['slug']==w) for w in W}
        print(f"lat={lat:.2f} {'TEST' if part else 'TRAIN'} windows={len(W)} fills/w={len(P)/len(W):.1f} pairable={sum(r['pair'] for r in P)/len(P):.0%} base val/w={boot(base_w)[0]}")
        for v in V:
            gain={w:-sum(r['val'] for r in P if r['slug']==w and r[v]) for w in W}
            k=sum(r[v] for r in P); pl=sum(1 for r in P if r[v] and r['pair']); 
            plp=0.04*pl; sa=-sum(r['settle'] for r in P if r[v] and not r['pair'])
            # placebo: random k fills
            rng=random.Random(9);vals=[r['val'] for r in P];g=sum(gain.values());ge=0
            for _ in range(2000):
                if -sum(rng.sample(vals,k))>=g-1e-12: ge+=1
            mo=[r['mo5'] for r in P if r[v] and r['mo5'] is not None]
            print(f"  {v}: avoided {k} ({k/len(P):.0%}), pairs lost {pl}, pair$ lost {plp:.3f}, stranded$ avoided {sa:+.3f}, gain/w (per share) {boot(gain)}, placebo p={ge/2000:.3f}, mo5 avoided {statistics.mean(mo) if mo else float('nan'):+.4f}")
