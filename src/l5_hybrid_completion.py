"""Offline payoff primitives; no transport, authorization or assumed rebates."""
from decimal import Decimal as D, ROUND_HALF_EVEN
from src.l5_order_plan_value import num

ZERO, ONE = D(0), D(1)

def fee(qty, price, theta):
    q,p,t = map(num,(qty,price,theta))
    if q < ZERO or not ZERO <= p <= ONE or t < ZERO:
        raise ValueError("invalid fee inputs")
    return (t*q*p*(ONE-p)).quantize(D("0.01"), rounding=ROUND_HALF_EVEN)

def payoff(yes, no, cost):
    y,n,c = map(num,(yes,no,cost))
    if min(y,n)<ZERO:
        raise ValueError("negative inventory")
    return y-c,n-c

def action_payoff(yes,no,cost,side,action,fills,theta):
    """Each fill is (quantity, price); caller supplies actual fee grouping.
    No rebate credit. SELL cannot exceed held inventory.
    """
    y,n,c = map(num,(yes,no,cost))
    if min(y,n)<ZERO or side not in ("YES","NO") or action not in ("BUY","SELL"):
        raise ValueError("invalid action")
    sign = ONE if action=="BUY" else -ONE
    for qty,price in fills:
        q,p = map(num,(qty,price))
        if q<=ZERO or not ZERO<p<ONE:
            raise ValueError("invalid fill")
        c += sign*q*p + fee(q,p,theta)
        if side=="YES": y+=sign*q
        else: n+=sign*q
        if min(y,n)<ZERO: raise ValueError("oversell")
    return payoff(y,n,c)

def max_completion_price(yes,no,cost,qty,target,tick,theta):
    """Highest valid tick for a full deficit-side fill meeting target.
    None if infeasible. Not an order recommendation or partial-fill guarantee.
    """
    y,n,c,q,f,t,k=map(num,(yes,no,cost,qty,target,tick,theta))
    if min(y,n)<ZERO or not ZERO<q<=abs(y-n) or not ZERO<t<ONE or k<ZERO:
        raise ValueError("invalid completion inputs")
    # Exact enumeration handles fee rounding without assuming monotonicity.
    count=int(ONE/t)
    if count>10000: raise ValueError("tick grid too large")
    side="NO" if y>n else "YES"
    for i in range(count,0,-1):
        p=i*t
        if p<ONE and min(action_payoff(y,n,c,side,"BUY",[(q,p)],k))>=f:
            return p
    return None
