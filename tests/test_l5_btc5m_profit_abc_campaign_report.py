"""campaign_report.py on a small sanitized fixture (no real ids, no account data)."""
from __future__ import annotations

import importlib.util
import json
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "campaign_report", ROOT / "analysis/l5/btc5m/profit_lock/campaign_report.py")
CR = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CR)

M = "cpc-btc-updown-5m-2026-12-20-%sz"


def step(mk, utc, arm, fcv, bid, ask, placed=(), fills=(), pa=None, cap=("0", "0")):
    j = {"market": mk, "utc": utc, "bid": bid, "ask": ask,
         "profit_abc_arm": {"mode": "ROTATE", "arm": arm},
         "winwin_fcv_arm": {"mode": "ALTERNATE", "arm": fcv},
         "accumulation_eval": {"ledger": {"filled_cost_usd": cap[0], "resting_cost_usd": cap[1]}},
         "placed": list(placed), "fills": list(fills)}
    if pa is not None:
        j["profit_accum"] = pa
    return "L5_BTC5M_STEP " + json.dumps(j)


def settled(mk, yes, pnl, matched, resid):
    return "L5_LIVE_SETTLED " + json.dumps({
        "market": mk, "yes_value": yes, "settlement_pnl": pnl, "matched_pnl": matched,
        "residual_pnl": resid, "resolution_source": "VENUE_SETTLEMENT_PX"})


def fixture(tmp_path, credit=False):
    mc, ma = M % "0010", M % "0000"           # slot 2 -> C, slot 0 -> A
    lines = [
        # arm C: an opening UP fill, then a PROFIT_ACCUM DOWN fill that raises the floor
        step(mc, "2026-12-20T00:10:10+00:00", "C", "A", "0.50", "0.52",
             placed=[{"client_order_id": "RAWCOID1", "reason": "STRADDLE_LEG", "side": "UP"}],
             cap=("0", "0.10")),
        step(mc, "2026-12-20T00:10:20+00:00", "C", "A", "0.55", "0.57",
             fills=[{"client_order_id": "RAWCOID1", "venue_order_id": "RAWVID1", "side": "UP",
                     "qty": "0.20", "price": "0.50", "cost": "0.10"}],
             placed=[{"client_order_id": "RAWCOID2", "reason": "PROFIT_ACCUM", "side": "DOWN"}],
             pa={"placed": True, "placed_kind": "COMPLEMENT", "placed_class": "FLOOR_RAISING"},
             cap=("0.10", "0.08")),
        step(mc, "2026-12-20T00:10:30+00:00", "C", "A", "0.58", "0.60",
             fills=[{"client_order_id": "RAWCOID2", "venue_order_id": "RAWVID2", "side": "DOWN",
                     "qty": "0.20", "price": "0.40", "cost": "0.08"}], cap=("0.18", "0")),
        step(mc, "2026-12-20T00:11:05+00:00", "C", "A", "0.70", "0.72", cap=("0.18", "0")),
        step(mc, "2026-12-20T00:11:40+00:00", "C", "A", "0.80", "0.82", cap=("0.18", "0")),
        settled(mc, "1", "0.02", "0.02", "0"),
        # arm A: one losing residual window
        step(ma, "2026-12-20T00:00:10+00:00", "A", "A", "0.50", "0.52", cap=("0.05", "0")),
        settled(ma, "0", "-0.05", "0", "-0.05"),
        "UNRELATED line",
    ]
    if credit:
        lines.append("L5_REWARD_CREDITED " + json.dumps(
            {"market": mc, "amount_usd": "0.003", "credited": True}))
        lines.append("L5_REWARD_CREDITED " + json.dumps(
            {"market": ma, "amount_usd": "9", "credited": False}))
    p = tmp_path / "logs.txt"
    p.write_text("\n".join(lines))
    return p


def test_per_arm_items_are_separate_and_correct(tmp_path):
    rep = CR.report(CR.load([str(fixture(tmp_path))]))
    a, c = rep["arms"]["A"], rep["arms"]["C"]
    assert c["settled_pnl"] == D("0.02") and c["matched_pnl"] == D("0.02") and c["residual_pnl"] == 0
    assert a["settled_pnl"] == D("-0.05") and a["residual_pnl"] == D("-0.05")
    assert c["rewards"] == "unconfirmed" and c["rebates"] == "unconfirmed"
    assert c["c_activation"] == "1/1" and a["c_activation"] == "0/1"
    # floor before the C fill: min(0.20-0.10, 0-0.10) = -0.10; after: 0.20-0.18 = +0.02
    assert c["c_floor_gain"] == D("0.12")
    # DOWN lost (yes=1): accumulation fill settled = -0.08
    assert c["accum_settled_pnl"] == D("-0.08") and c["accum_fills"] == 1
    # DOWN mid after the fill at 00:10:30: +5s -> 00:11:05 step (mid 0.71 -> DOWN 0.29)
    assert c["markout_5s"] == (D("0.29") - D("0.40")) * D("0.20")
    assert c["markout_60s"] is None or isinstance(c["markout_60s"], D)
    assert c["capital_peak"] == D("0.18")
    assert rep["arms"]["B"]["windows"] == 0


def test_ids_are_sanitized_and_labels_present(tmp_path):
    rep = CR.report(CR.load([str(fixture(tmp_path))]))
    blob = json.dumps(rep, default=str) + CR.render(rep)
    assert "RAWCOID" not in blob and "RAWVID" not in blob
    assert "NOT PROOF OF PROFITABILITY" in blob and "SMALL SAMPLE" in blob
    assert "A/FCV-A" in rep["cells"] and "C/FCV-A" in rep["cells"]


def test_rewards_only_when_credited(tmp_path):
    rep = CR.report(CR.load([str(fixture(tmp_path, credit=True))]))
    assert rep["arms"]["C"]["rewards"] == D("0.003")
    assert rep["arms"]["A"]["rewards"] == "unconfirmed"


def test_railway_json_export_is_read(tmp_path):
    p = fixture(tmp_path)
    j = tmp_path / "logs.json"
    j.write_text(json.dumps({"deploy": [{"message": l} for l in p.read_text().splitlines()]}))
    assert CR.report(CR.load([str(j)]))["arms"]["C"]["settled_pnl"] == D("0.02")
    assert CR.main([str(j)]) == 0


def test_live_tuple_format_and_fees(tmp_path):
    """The live STEP line logs placed/fills as tuples with venue ids and no
    reason; the publisher settlement carries commissions per venue order."""
    mk = M % "0010"                                        # slot 2 -> C
    s1 = {"market": mk, "utc": "2026-12-20T00:10:10+00:00", "bid": "0.50", "ask": "0.52",
          "winwin_fcv_arm": {"mode": "ALTERNATE", "arm": "A"},
          "hybrid_exec": {"orders": [{"side": "UP", "new": "0.50", "reason": "STRADDLE_LEG"}]},
          "accumulation_eval": {"action": "PLACE", "side": "DOWN", "qty": "0.02",
                                "ledger": {"filled_cost_usd": "0", "resting_cost_usd": "0"}},
          "placed": [["UP", "0.50", "0.20", "RAWVIDX1"], ["DOWN", "0.45", "0.02", "RAWVIDX2"]],
          "fills": [], "refused": ["PROFIT_LOCK_FLOOR"], "cancelled": ["RAWVIDX9"]}
    s2 = dict(s1, utc="2026-12-20T00:10:20+00:00", placed=[], refused=[],
              fills=[["UP", "0.20", "0.50", "RAWVIDX1"], ["DOWN", "0.02", "0.45", "RAWVIDX2"]])
    pub = {"market": mk, "yes_value": "1", "settlement_pnl": "0.09", "matched_pnl": "0.011",
           "residual_pnl": "0.079", "cost_total": "0.109", "resolution_source": "VENUE_SETTLEMENT_PX",
           "sibling_feed_settlement": {"venue_order_ids": ["RAWVIDX1", "RAWVIDX2"],
                                       "venue_order_reads": {"RAWVIDX1": {"commission": "0.001"},
                                                             "RAWVIDX2": {"commission": "0"}}}}
    p = tmp_path / "live.txt"
    p.write_text("\n".join(["L5_BTC5M_STEP " + json.dumps(s1), "L5_BTC5M_STEP " + json.dumps(s2),
                            "L5_LIVE_SETTLED " + json.dumps(pub)]))
    rep = CR.report(CR.load([str(p)]))
    c = rep["arms"]["C"]
    assert c["fees_usd"] == D("0.001") and c["settled_net"] == D("0.089")
    assert c["capital_deployed"] == D("0.109") and c["b_vetoes"] == 1
    assert c["accum_fills"] == 1 and c["accum_settled_pnl"] == D("-0.009")
    assert c["unattributed_orders"] == 0 and c["c_activation"] == "0/1"
    assert c["c_trace"].startswith("INFERRED")
    blob = json.dumps(rep, default=str) + CR.render(rep)
    assert "RAWVIDX" not in blob
    assert "RAWVIDX" not in json.dumps(list(CR.iter_lines([str(p)])))


def test_logged_profit_trace_is_preferred_over_inference(tmp_path):
    """A STEP line carrying `profit_trace` attributes the C order and counts vetoes directly."""
    mc = M % "0010"                              # slot 2 -> C
    pt = {"v": 1, "arm": "C", "mode": "ROTATE", "floor": "0.01", "high_water": "0.02",
          "gate": "VETO", "vetoes": ["PROFIT_LOCK_FLOOR"],
          "lock": [{"ok": False, "reason": "PROFIT_LOCK_FLOOR"}, {"ok": True, "reason": None}],
          "accum": {"why": "OK", "placed": True, "proposed": {"side": "DOWN", "price": "0.40", "qty": "0.2"},
                    "placed_order": [{"side": "DOWN", "price": "0.40", "qty": "0.2",
                                      "reason": "PROFIT_ACCUM"}]}}
    j = {"market": mc, "utc": "2026-12-20T00:10:20+00:00", "bid": "0.55", "ask": "0.57",
         # tuple rows: an UP order nobody names, and the logged C order
         "placed": [["UP", "0.5", "0.2", "K1"], ["DOWN", "0.4", "0.20", "K2"]],
         # a refused reason that, inferred, would double-count
         "refused": ["PROFIT_LOCK_FLOOR", "PROFIT_LOCK_FLOOR"],
         "profit_trace": pt}
    rows = CR._placed_rows(j)
    assert rows[1]["reason"] == "PROFIT_ACCUM" and rows[1]["inferred"] is False
    assert rows[0]["reason"] == "UNATTRIBUTED"          # no fallback to the old profit_accum inference
    p = tmp_path / "l.log"
    p.write_text("L5_BTC5M_STEP " + json.dumps(j) + "\n")
    w = CR.load([str(p)])[mc]
    assert w.abc == "C" and w.b_vetoes == 1 and w.c_placed == 1 and w.c_proposed == 1
    assert w.c_trace_logged and w.pt_logged
