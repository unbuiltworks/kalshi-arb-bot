"""Synthetic-log tests for tools/sports_shadow_slate_report.py."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "sports_shadow_slate_report", ROOT / "tools" / "sports_shadow_slate_report.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)

SLUG = "aec-nhl-edm-min-2026-12-08"


def line(kind, t, **kw):
    return {"timestamp": t, "message": "PMUS_TWO_SIDED " + json.dumps(
        {"kind": kind, "t": t, "slug": SLUG, **kw})}


def dump(tmp_path, settle=True):
    ev = [
        # t0 - 300 s: mid 0.50
        line("L5_HYBRID_SHADOW", "2026-12-08T20:00:00+00:00",
             inputs={"bid": "0.49", "ask": "0.51", "depth_bid_qty": 100,
                     "depth_ask_qty": 300},
             alternatives=[{"admissible": False, "rejection": "floor:below", "ev_net": "-0.01"}],
             pos={"YES": "0", "NO": "0"}, cost={"YES": "0", "NO": "0"}),
        # t0: mid 0.47, imbalance (100-300)/400 = -0.5
        line("L5_HYBRID_SHADOW", "2026-12-08T20:05:00+00:00",
             inputs={"bid": "0.46", "ask": "0.48", "depth_bid_qty": 100,
                     "depth_ask_qty": 300},
             alternatives=[{"admissible": True, "ev_net": "0.02"}],
             winwin_controller={"action": "HOLD", "floor_now": "-1.5",
                                "alternatives": [{"decision": "REFUSE",
                                                  "reason": "extend:extend:negative_ev"}]},
             pos={"YES": "10", "NO": "4"}, cost={"YES": "4.6", "NO": "2.0"}),
        line("WINWIN_SHADOW", "2026-12-08T20:05:01+00:00", bid="0.46", ask="0.48",
             floor="-1", configs={"B": {"quotes": {"YES": ["0.46", "5"], "NO": None}}}),
        # later ask 0.45 < 0.46: strict touch
        line("WINWIN_SHADOW", "2026-12-08T20:06:00+00:00", bid="0.44", ask="0.45",
             floor="-1", configs={"B": {"quotes": {"YES": ["0.44", "5"], "NO": None}}}),
    ]
    if settle:
        ev.append(line("SETTLEMENT_RECORDED", "2026-12-09T01:00:00+00:00", px="1"))
    ev.append({"timestamp": "x", "message": "unrelated line"})
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"deploy": ev}))
    return str(p)


def test_report_fields(tmp_path):
    r = R.report([dump(tmp_path)])
    m = r["2026-12-08"]["markets"][SLUG]
    leg = m["first_legs"]["B"]
    assert leg["bucket"] == "41-50" and leg["side"] == "YES"
    assert leg["touch_strict"] and leg["touch"]
    assert leg["settle_value_per_contract"] == 0.54
    ft = leg["features"]
    assert ft["imb"] == -0.5 and ft["flag_imb"]
    assert ft["drift300_c"] == -3.0 and ft["flag_drift"]
    assert ft["spread_c"] == 2.0 and ft["flow300"] == "missing"
    assert m["winwin_controller"]["actions"] == {"HOLD": 1}
    assert m["winwin_controller"]["floor_now_min"] == -1.5
    assert m["hybrid_shadow"]["alternatives"] == {"admissible": 1, "rejected": 1}
    inv = m["engine_inventory"]
    assert inv["unpaired_qty"] == 6 and inv["side"] == "YES"
    assert inv["engine_settlement_value_usd"] == round(10 - 6.6, 4)
    s = r["2026-12-08"]["summary"]
    assert s["settled_markets"] == 1 and s["rewards_usd"] == 0
    assert s["pre_registered_filters"]["flag_imb"]["flagged_n"] == 1


def test_settlement_file_and_dedupe(tmp_path, capsys):
    p = dump(tmp_path, settle=False)
    st = tmp_path / "st.json"
    st.write_text(json.dumps({SLUG: 0}))
    assert R.main([p, p, "--settlements", str(st)]) == 0
    out = json.loads(capsys.readouterr().out)
    m = out["2026-12-08"]["markets"][SLUG]
    assert m["records"]["WINWIN_SHADOW"] == 2          # duplicates dropped
    assert m["first_legs"]["B"]["settle_value_per_contract"] == -0.46


def test_flow_from_recorder_trades(tmp_path):
    rec = tmp_path / "r.json"
    rec.write_text(json.dumps({"deploy": [{"timestamp": "x", "message": "PMUS_TRADE_ROWS " + json.dumps(
        {"markets": {SLUG: [{"trade_time": "2026-12-08T20:04:00Z", "qty": "7", "dir": "BUY"},
                            {"trade_time": "2026-12-08T20:03:00Z", "qty": "2", "dir": "SELL"}]}})}]}))
    r = R.report([dump(tmp_path)], None, [str(rec)])
    assert r["2026-12-08"]["markets"][SLUG]["first_legs"]["B"]["features"]["flow300"] == 5.0
