exec(open(__import__('os').path.join(__import__('os').path.dirname(__file__),'arms.py')).read().split("ARMS={")[0])
for st in (False,True):
  for lab,ws in (('<18:00',[w for w in WS if w<'1800z']),('>=18:00',[w for w in WS if w>='1800z'])):
    R={w:accum(w,st) for w in ws}; B={w:baseline(w,st) for w in ws}
    n=[i.settle(y) for i,y in R.values()]; b=[i.settle(y) for i,y in B.values()]
    fills=sum(round((i.q['UP']+i.q['DOWN'])/Q) for i,y in R.values())
    print('optim' if not st else 'strict',lab,len(ws),'d fills',fills,'d net %+.4f base %+.4f d-base %+.4f worst %+.4f'%(sum(n),sum(b),sum(n)-sum(b),min(n)))
