"""Offline stdlib model: full-5 vs 1->3->5 vs 2->5 opening schedules.
Per increment of size n: pair w.p. (1-sig_i) earns n*m; strand w.p. sig_i loses n*s and stops expansion.
sig_1 = sig; later increments (reached only after a pair) use sig_after = sig*(1-rho)  [rho = strand
'regime' persistence: 0 = independent, 1 = a window that paired never strands later].
f_late = probability a later increment fills at all (both legs or one) given less time left; unfilled
increments earn 0 and do not strand. ALL of f_late, rho are UNMEASURED assumptions."""
import itertools
def ev(sched, m, s, sig, rho, f_late):
    out=0.0; reach=1.0; strand_ct=0.0; pairs=0.0
    for i,n in enumerate(sched):
        sg = sig if i==0 else sig*(1-rho)
        f = 1.0 if i==0 else f_late
        out += reach*f*n*((1-sg)*m - sg*s); strand_ct += reach*f*sg*n; pairs += reach*f*(1-sg)*n
        reach *= (1 - f*sg) if i==0 else (1-f*sg)
        # an unfilled later increment ends the window (no more time)
        if i>0: reach *= 1.0  # keep simple: unfilled does not stop, but contributes 0
    return out, pairs, strand_ct
S={'full5':[5],'1-3-5':[1,2,2],'2-5':[2,3]}
m,s=0.09,0.37
print('m=%.2f s=%.2f  break-even sigma (any schedule, rho=0) = m/(m+s) = %.3f'%(m,s,m/(m+s)))
print('%-5s %-4s %-6s | '%('sig','rho','fLate')+' | '.join('%-24s'%k for k in S))
for sig,rho,fl in itertools.product([0.15,0.20,0.25],[0.0,0.5],[1.0,0.6]):
    row=[]
    for k,v in S.items():
        e,p,sc=ev(v,m,s,sig,rho,fl); row.append('EV%+.3f pr%.2f st%.2f'%(e,p,sc))
    print('%-5.2f %-4.1f %-6.1f | '%(sig,rho,fl)+' | '.join('%-24s'%r for r in row))
print('\nRegression: 1025z stranded on first increment (5 @ s=0.37): loss full5 %.2f, 1-3-5 %.2f, 2-5 %.2f'%(5*s,1*s,2*s))
print('Matched 1000z/1010z/1015z (+0.50,+0.35,+0.51 at 5): 1-3-5 keeps all only if later increments fill and pair (unmeasured).')
