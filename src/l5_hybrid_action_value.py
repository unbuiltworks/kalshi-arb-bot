"""Research-only action comparison. No authorization or execution path.
Scenario rows share pending fills and conditional settlement probabilities.
Candidate fills must be supplied by a causal execution model.
"""
from decimal import Decimal as D
from src.l5_hybrid_completion import fee, payoff
from src.l5_order_plan_value import num, unit

def compare_action(*, inventory, pending, candidate, scenarios):
    """inventory=(YES qty, NO qty, net cash cost).
    pending and candidate: sequences of (side, BUY/SELL, qty, price, theta).
    scenarios: weight, p_up, fills (pending then candidate fractions).
    Returns incremental EV and minimum floor on supplied paths ONLY.
    Not a hard risk check; existing order-plan stress and venue gates required.
    """
    orders=list(pending)+list(candidate)
    n=len(pending)
    def state(fractions):
        y,no,c=map(num,inventory)
        for (side,action,qty,price,theta),fraction in zip(orders,fractions):
            q,p=num(qty)*unit(fraction),num(price)
            if side not in ("YES","NO") or action not in ("BUY","SELL") or num(qty)<=0 or not 0<p<1:
                raise ValueError("invalid order")
            sign=1 if action=="BUY" else -1
            c+=sign*q*p+fee(q,p,theta)
            if side=="YES": y+=sign*q
            else: no+=sign*q
            if min(y,no)<0: raise ValueError("oversell")
        return payoff(y,no,c)
    mass=delta=D(0)
    floor=None
    for row in scenarios:
        w,p=unit(row["weight"]),unit(row["p_up"])
        fs=list(row["fills"])
        if len(fs)!=len(orders): raise ValueError("fill vector length")
        a,b=state(fs)
        x,z=state(fs[:n]+[0]*len(candidate))
        mass+=w
        delta+=w*(p*(a-x)+(1-p)*(b-z))
        floor=min(a,b) if floor is None else min(floor,a,b)
    if mass!=1: raise ValueError("scenario weights must sum to one")
    return {"incremental_ev":delta,"sampled_floor":floor}
