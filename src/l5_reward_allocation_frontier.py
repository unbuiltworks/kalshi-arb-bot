"""Offline allocation research; no order submission or authorization."""
from dataclasses import dataclass
from decimal import Decimal as D

@dataclass(frozen=True)
class Candidate:
    program_period: str
    capital: D
    worst_loss: D
    pool: D
    own_score_lower: D
    competing_score_upper: D
    trading_net_lower: D
    verified: bool

def reward_lower(c: Candidate, floor=D("1"), buffer=D("0.25")):
    """Scores must cover the entire program period, not just current snapshots."""
    values = (c.capital,c.worst_loss,c.pool,c.own_score_lower,c.competing_score_upper,
              c.trading_net_lower,floor,buffer)
    if any(not v.is_finite() for v in values):
        raise ValueError("nonfinite input")
    if min(c.capital,c.worst_loss,c.pool,c.own_score_lower,c.competing_score_upper,floor,buffer)<0:
        raise ValueError("negative input")
    if not c.verified or not c.program_period or c.own_score_lower == 0:
        return D(0)
    payout = c.pool*c.own_score_lower/(c.own_score_lower+c.competing_score_upper)
    return payout if payout >= floor+buffer else D(0)

def frontier(candidates, capital_limit, loss_limit):
    """One alternative per verified program-period; exact small-universe search.
    Caller must supply additive worst-loss bounds and disjoint reward pools.
    Results are modeled lower estimates, never realized earnings.
    """
    if any(not v.is_finite() or v<0 for v in (capital_limit,loss_limit)):
        raise ValueError("invalid limits")
    groups = {}
    for c in candidates:
        net = reward_lower(c)+c.trading_net_lower
        if c.verified and c.program_period and net>0:
            groups.setdefault(c.program_period,[]).append((c,net))
    states = [(D(0),D(0),D(0),())]
    for group in groups.values():
        expanded = list(states)
        for cap,risk,net,chosen in states:
            for c,value in group:
                if cap+c.capital<=capital_limit and risk+c.worst_loss<=loss_limit:
                    expanded.append((cap+c.capital,risk+c.worst_loss,net+value,chosen+(c,)))
        if len(expanded)>10000:
            raise ValueError("frontier too large for offline exact search")
        # Deduplicate equal resource usage before dominance pruning.
        unique = {}
        for s in expanded:
            k=s[:2]
            if k not in unique or s[2]>unique[k][2]:
                unique[k]=s
        states=list(unique.values())
    return max(states,key=lambda s:(s[2],-s[1],-s[0]))
