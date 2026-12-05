"""Diagnostic: P2 (payoff-engine taker hedge) under the engine default hedge_max_cost 0.02. usage: python3 -I p2_default_hedge_cost.py"""
import sys,collections
from decimal import Decimal as D
sys.argv=['wpm_sim.py','--quick']
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wpm_sim as S
S.PAYOFF_CFG=dict(S.PAYOFF_CFG,hedge_max_cost=D('0.02'))
why=collections.Counter();cost=[]
for s in S.WIN:
    m=S.simulate(s,pol=S.pol_P2);why.update(m['mem'].get('why',{}))
print('P2 with engine default hedge_max_cost 0.02:',dict(why))
