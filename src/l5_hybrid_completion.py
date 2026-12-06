"""Offline payoff primitives; no transport, authorization or assumed rebates."""
from decimal import Decimal as D, ROUND_HALF_EVEN
from src.l5_order_plan_value import num

ZERO, ONE = D(0), D(1)

def fee(qty, price, theta):
    q,p,t = map(num,(qty,price,theta))
    if q < ZERO or not ZERO <= p <= ONE or t < ZERO:
        raise ValueError("invalid fee inputs")
    # single fee source shared by sports and crypto: src/pmus_fees
    from src import pmus_fees
    return pmus_fees.taker_fee_charge(p, q, theta=t)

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
    # One implementation: the shared payoff engine (src/pmus_l5_payoff)
    # enumerates the tick grid exactly with the shared banker's-rounded fee.
    from src import pmus_l5_payoff as PO
    r=PO.max_completion_price({"YES":y,"NO":n},{"YES":c,"NO":ZERO},f,
                              qty=q,theta=k,tick=t)
    return r.get("max_price_gross")
