from src.pmus_rn1_adaptive_size import supervise

def healthy(**updates):
    s = dict.fromkeys(("authorized", "reconciled", "watchdog_ok",
        "risk_ok", "ownership_ok", "market_allowed", "settlement_valid",
        "fair_fresh", "marginal_positive", "inventory_room",
        "eligible_candidates"), True)
    s.update(updates)
    return s

def test_safety_precedes_aggression():
    for gate in ("authorized", "reconciled", "watchdog_ok", "risk_ok",
                 "ownership_ok", "market_allowed", "settlement_valid"):
        s = healthy(strong_edge_verified=True)
        s.pop(gate)
        assert supervise(s)["action"] == "block_new"

def test_stale_and_pressure():
    assert supervise(healthy(fair_fresh=False))["action"] == "refresh_or_rotate"
    assert supervise(healthy(request_pressure=True))["action"] == "retain_valid"
    assert supervise(healthy(jump_pause=True))["qty_cap"] == 0

def test_economics_and_inventory():
    assert supervise(healthy(marginal_positive=False,
        reward_increment_verified=True))["action"] == "stop_add"
    assert supervise(healthy(inventory_room=False))["action"] == "rotate"

def test_adapt_and_recover():
    assert supervise(healthy(negative_markouts=True))["qty_cap"] == 1
    assert supervise(healthy(churn=True))["action"] == "retain_valid"
    assert supervise(healthy(eligible_candidates=False))["action"] == "discover"
    assert supervise(healthy(reward_increment_verified=True))["action"] == "prioritize_reward"
    assert supervise(healthy(strong_edge_verified=True))["action"] == "accumulate"
    assert supervise(healthy(low_fill_flow=True))["levels"] == (0, 1)
    assert supervise(healthy())["action"] == "baseline"
