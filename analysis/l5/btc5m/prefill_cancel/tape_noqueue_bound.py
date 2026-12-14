"""MODELED upper bound: same as tape_cancel_study but re-entry keeps its queue (no back-of-queue penalty)."""
import json,collections,sys,importlib.util
spec=importlib.util.spec_from_file_location('t',__file__.replace('tape_noqueue_bound','tape_cancel_study')); t=importlib.util.module_from_spec(spec); spec.loader.exec_module(t)
src=open(__file__.replace('tape_noqueue_bound','tape_cancel_study')).read().replace("S['back']=True","S['back']=False")
ns={}; exec(compile(src,'nq','exec'),ns)
rows=json.load(open(sys.argv[1])); W=collections.defaultdict(list)
for r in rows:
  if 0<r['bid']<r['ask']<1: W[r['slug']].append(r)
for v in W.values(): v.sort(key=lambda r:r['t'])
for name,tag in (('TRAIN',('-11-17-','-11-18-')),('TEST',('-11-19-','-11-20-'))):
  sl=[s for s in W if any(x in s for x in tag)]
  for cad in (5.3,1.5):
    b={s:ns['run'](W[s],None,0,cad,False) for s in sl}; sl2=[s for s in sl if b[s]]
    for rule in ('R1','R2'):
      for k in (1,2):
        d=sum(ns['run'](W[s],rule,k,cad,False)[0]-b[s][0] for s in sl2)
        print(f'MODELED no-queue-loss bound {name} cad {cad} {rule} k{k}: diff ${d:+.3f}')
