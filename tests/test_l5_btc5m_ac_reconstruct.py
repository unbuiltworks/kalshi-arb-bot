"""scripts/l5_btc5m_ac_reconstruct.py on a synthetic Railway dump."""
import importlib.util
import json
import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / "scripts" / \
    "l5_btc5m_ac_reconstruct.py"
spec = importlib.util.spec_from_file_location("ac_recon", P)
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)


def step(m, utc, bid, ask, placed=(), fills=(), cancelled=()):
    return {"timestamp": utc, "message": "L5_BTC5M_STEP " + json.dumps({
        "market": m, "utc": utc, "t_in_window_s": 1.0, "bid": bid,
        "ask": ask, "placed": list(placed), "fills": list(fills),
        "cancelled": list(cancelled), "action": "X", "why": "Y"})}


def test_labels_and_arm_rule(tmp_path):
    b = "cpc-btc-updown-5m-2026-12-11-0315z"      # idx 39 -> B
    a = "cpc-btc-updown-5m-2026-12-11-0320z"      # idx 40 -> A
    rows = [
        step(b, "2026-12-11T03:15:10Z", "0.60", "0.62",
             placed=[["DOWN", "0.38", "0.08", "V1"]]),
        step(b, "2026-12-11T03:15:20Z", "0.70", "0.72",
             fills=[["DOWN", "0.08", "0.38", "V1"]],
             # UP light side, unmatched 0.08, UP bid 0.70: AC pattern
             placed=[["UP", "0.70", "0.08", "V2"],
                     ["UP", "0.50", "0.08", "V3"]]),
        step(a, "2026-12-11T03:20:10Z", "0.60", "0.62",
             placed=[["UP", "0.60", "0.05", "V4"]]),
        {"timestamp": "x", "message": "L5_BTC5M_SESSION_REPORT " + json.dumps(
            {"market": b, "fills_qty": "0.08", "orders": [
                {"venue_order_id": "V2", "state": "CANCELLED",
                 "filled_qty": "0", "sent_post_only": True}]})},
    ]
    f = tmp_path / "d.json"
    f.write_text(json.dumps({"deploy": rows}))
    ws = {w["market"]: w for w in R.reconstruct(R.read_lines([str(f)]))}
    wb, wa = ws[b], ws[a]
    assert wb["arm"] == "B" and wb["window_index"] == 39
    assert wa["arm"] == "A" and wa["window_index"] == 40
    lab = {o["price"]: o["label"] for o in wb["orders"]}
    assert lab["0.38"] == "CORE_NOT_AC_PATTERN"
    assert lab["0.70"] == "AC_PATTERN_UNOBSERVABLE"
    assert lab["0.50"] == "CORE_NOT_AC_PATTERN"
    assert wa["orders"][0]["label"] == "CORE"
    assert wb["inventory_check"] == "OK"
    assert "UNOBSERVABLE" in wb["non_placing_ac_decisions"]
    st = {o["price"]: o["state"] for o in wb["orders"]}
    assert st["0.38"] == "FILLED" and st["0.70"] == "CANCELLED"
    # no raw venue ids in the output
    assert "V1" not in json.dumps(ws) and "V2" not in json.dumps(ws)
    # arm modes
    assert R.arm_of(b, "OFF") == "A" and R.arm_of(a, "ON") == "B"
