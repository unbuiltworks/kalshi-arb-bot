from decimal import Decimal as D
from src import l5_hybrid_shadow as H

def test_hold_does_not_receive_incremental_order_reward():
    r = H.evaluate({"YES": 0, "NO": 0}, {"YES": 0, "NO": 0},
                   book=H.book_from_yes([("0.48", 100)], [("0.52", 100)]),
                   grow_qty=1, reward_rate="0.10", reward_verified=True)
    hold = next(a for a in r["alternatives"] if a["alternative"] == "HOLD")
    assert hold["reward_marginal"] == D(0)
    assert hold["ev_net"] == D(0)
    assert hold["score"] == D(0)
