from decimal import Decimal as D
from dataclasses import replace
from src.l5_reward_allocation_frontier import Candidate, reward_lower, frontier

A=Candidate("sports:1",D(2),D(1),D(10),D(2),D(8),D("-.5"),True)
B=replace(A,program_period="crypto:1")

def test_floor():
    assert reward_lower(A)==D(2)
    assert reward_lower(replace(A,own_score_lower=D(1)))==0
    assert reward_lower(replace(A,verified=False))==0

def test_concurrent():
    cap,risk,net,chosen=frontier([A,B],D(4),D(2))
    assert (cap,risk,net)==(D(4),D(2),D(3))
    assert len(chosen)==2

def test_shared_program():
    assert len(frontier([A,replace(A,capital=D(3))],D(10),D(10))[3])==1

def test_risk():
    assert len(frontier([A,B],D(10),D(1))[3])==1

def test_capital():
    assert len(frontier([A,B],D(2),D(10))[3])==1

def test_negative_net():
    assert not frontier([replace(A,trading_net_lower=D(-3))],D(10),D(10))[3]
