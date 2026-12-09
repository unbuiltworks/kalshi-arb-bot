from decimal import Decimal as D
from src.l5_reward_shadow_bridge import annotate, maker_plan

def test_pair_scored_once_and_hold_unchanged():
    hold = {"alternative":"HOLD", "score":0}
    pair = {"alternative":"OPEN_PAIR", "side":"BOTH",
            "price":{"YES":".45","NO":".50"}, "qty":2,
            "order_action":"BUY", "admissible":False,
            "rejection":"ev_negative", "score":-1}
    rec = {"chosen":"HOLD", "alternatives":[hold,pair]}
    calls = []
    def ledger(plan):
        calls.append(plan)
        return {"payable_usd":1.1,"calibration_applied":True}
    annotate(rec,ledger)
    assert calls == [[("YES",D(".45"),D(2)),("NO",D(".50"),D(2))]]
    assert rec["chosen"] == "HOLD" and pair["score"] == -1
    assert pair["reward_plan_projection"]["status"] == "modeled"
    assert hold["reward_plan_projection"]["payable_usd"] == 0

def test_risk_rejected_not_scored():
    alt = {"alternative":"ENTER_YES","side":"YES","price":".5",
           "qty":1,"order_action":"BUY","admissible":False,
           "rejection":"worst_case_below_entry_limit"}
    annotate({"alternatives":[alt]}, lambda p: pytest.fail("risk rejection"))
    assert "reward_plan_projection" not in alt

def test_unknown_and_taker():
    assert maker_plan({"alternative":"TAKER_COMPLETE"}) is None
    alt = {"alternative":"ENTER_YES","side":"YES","price":".5",
           "qty":1,"order_action":"BUY","admissible":True}
    annotate({"alternatives":[alt]},lambda p: {"why":"no_cached_book","payable_usd":0})
    assert alt["reward_plan_projection"]["status"] == "unavailable"

import pytest
