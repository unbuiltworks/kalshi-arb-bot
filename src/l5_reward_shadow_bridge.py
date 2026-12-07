"""Read-only diagnostic bridge. Does not alter chosen action or risk."""
from decimal import Decimal as D

def maker_plan(alt):
    """Return exact additional resting BUY legs, or None for unsupported
    actions. HOLD has no additional legs. Taker actions earn no resting
    score from the new order."""
    name = alt.get("alternative")
    if name == "HOLD":
        return []
    if name not in {"ENTER_YES", "ENTER_NO", "OPEN_PAIR",
                    "GROW_LOCKED", "GROW_ASYMMETRIC", "MAKER_COMPLETE"}:
        return None
    if alt.get("order_action") != "BUY":
        return None
    q = D(str(alt["qty"]))
    if not q.is_finite() or q <= 0:
        return None
    side, px = alt["side"], alt["price"]
    legs = list(px.items()) if side == "BOTH" else [(side, px)]
    if {s for s,p in legs} != ({"YES","NO"} if side == "BOTH" else {side}):
        return None
    out = []
    for s,p in legs:
        p = D(str(p))
        if s not in {"YES","NO"} or not p.is_finite() or not 0 < p < 1:
            return None
        out.append((s,p,q))
    return out

def annotate(record, ledger_value):
    """ledger_value(plan) is the existing cached reward_ledger_plan_value.
    Diagnostic only: horizon/calibration must be validated before ranking.
    Do not multiply projected resting reward by fill probability."""
    for alt in record.get("alternatives", ()):
        plan = maker_plan(alt)
        if plan is None:
            continue
        if not plan:
            alt["reward_plan_projection"] = {"status":"zero", "payable_usd":0}
            continue
        if not alt.get("admissible") and alt.get("rejection") != "ev_negative":
            continue
        try:
            value = dict(ledger_value(plan))
            value["status"] = ("unavailable" if value.get("why") or
                               not value.get("calibration_applied") else
                               "modeled")
            alt["reward_plan_projection"] = value
        except Exception as exc:
            alt["reward_plan_projection"] = {"status":"unavailable",
                                             "why":type(exc).__name__}
    return record
