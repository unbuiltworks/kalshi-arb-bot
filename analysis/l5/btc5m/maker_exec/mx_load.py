import json,glob,sys
def load(d):
  out={}
  for f in sorted(glob.glob(d+'/s*.json')):
    for e in json.load(open(f))['deploy']:
      m=e['message']
      if not m.startswith('L5_BTC5M_STEP '): continue
      r=json.loads(m[len('L5_BTC5M_STEP '):]); out[(r['proc'],r['step_seq'])]=r
  R=sorted(out.values(),key=lambda r:r['utc']); return R
if __name__=='__main__':
  R=load(sys.argv[1]); json.dump(R,open(sys.argv[1]+'/steps.json','w'))
  import collections;print(len(R),collections.Counter(r['market'][-5:] for r in R))
  print(sum(len(r.get('placed') or []) for r in R),'placed',sum(len(r.get('fills') or []) for r in R),'fills')
