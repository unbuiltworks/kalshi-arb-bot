from decimal import Decimal as D, ROUND_HALF_EVEN
def fee(q,p): return (D('0.11')*q*p*(1-p)).quantize(D('0.01'),ROUND_HALF_EVEN)
cases={
 '0145z (1x) heavy UP 1@0.32, DOWN won':(1,D('0.32'),'light',[('01:45:49','0.78'),('01:46:01','0.84'),('01:46:13','0.90'),('01:46:36','0.92')]),
 '0315z (1x) heavy UP 1@0.26, DOWN won':(1,D('0.26'),'light',[('03:16:15','0.81'),('03:16:21','0.85'),('03:16:27','0.86'),('03:16:32','0.91'),('03:16:38','0.94')]),
 '1025z (5x) heavy DOWN 5@0.37, UP won':(5,D('0.37'),'light',[('10:25:52','0.68'),('10:25:58','0.71'),('10:26:04','0.80'),('10:26:09','0.84'),('10:26:15','0.81'),('10:26:27','0.79'),('10:26:34','0.75'),('10:26:39','0.83'),('10:26:51','0.82')]),
}
for name,(N,h,winner,ticks) in cases.items():
    N=D(N); print('\n'+name, ' HOLD settled =', (-N*h) if winner=='light' else N*(1-h))
    print(' time      ask  | q: worst-case / if-heavy-wins / if-light-wins (settled-outcome in *) | marg pair loss/ct')
    for t,a in ticks:
        p=D(a); row=[]
        for q in range(1,int(N)+1):
            q=D(q); f=fee(q,p); cost=N*h+q*p+f
            ifh=N-cost; ifl=q-cost
            row.append(f'q{q}:{min(ifh,ifl):+.2f}/{ifh:+.2f}/*{ifl:+.2f}')
        mp=(h+p-1)+fee(N,p)/N
        print(f' {t} {a} | '+'  '.join(row)+f' | {mp:.3f} {"PASS" if mp<=D("0.08") else "fail"}')
