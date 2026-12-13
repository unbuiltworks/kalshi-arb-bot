from src import l5_seed_clip_sim as sc
from src import l5_pair_ceiling_sim as pc


def test_retention_blocks_10pct_clip_at_096_pair():
    # seed 0.5/leg completed at 0.48+0.48: floor = hw = 0.02; 50% retention leaves 0.01
    Q, C = {"UP": 0.5, "DOWN": 0.5}, {"UP": 0.24, "DOWN": 0.24}
    a = sc.Arm("x", 0.5, 0.10)
    ok, why = sc.risk_ok(Q, C, [("UP", 0.05, 0.48), ("DOWN", 0.05, 0.48)], a, 0.02, True)
    assert not ok and why == "RETENTION"
    ok, _ = sc.risk_ok(Q, C, [("UP", 0.02, 0.48), ("DOWN", 0.02, 0.48)], a, 0.02, True)
    assert ok  # 0.02*0.48 = 0.0096 <= 0.01


def test_unmatched_cap_cuts_seed():
    a = sc.Arm("x", 1.0, None)
    ok, why = sc.risk_ok({"UP": 0, "DOWN": 0}, {"UP": 0, "DOWN": 0},
                         [("UP", 0.6, 0.79), ("DOWN", 0.6, 0.17)], a, None, False)
    assert not ok and "UNMATCHED" in why
    ok, _ = sc.risk_ok({"UP": 0, "DOWN": 0}, {"UP": 0, "DOWN": 0},
                       [("UP", 0.5, 0.79), ("DOWN", 0.5, 0.17)], a, None, False)
    assert ok


def test_seed_through_fill_and_completion():
    bk = [{"t": 0, "b": [[0.50, 100]], "a": [[0.52, 100]], "full": False}]
    tr = [{"t": 10, "px": 0.47, "qty": 5, "agg": "sell"},
          {"t": 20, "px": 0.54, "qty": 5, "agg": "buy"},
          {"t": 299, "px": 0.99, "qty": 1, "agg": "buy"}]
    w = pc.Window("cpc-btc-updown-5m-2026-12-12-1935z", 300.0, tr, bk)
    r = sc.simulate(w, sc.Arm("x", 0.5, 0.0, mode="join"))
    assert r["seed_complete"] and abs(r["matched_qty"] - 0.5) < 1e-9
    assert abs(r["pay_up"] - r["pay_dn"]) < 1e-9 and r["net"] > 0
