"""Offline A/B reconciliation tool (tools/btc5m_ab_reconcile.py): synthetic log dumps."""
import json
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal as D

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "analysis", "l5", "btc5m", "next_improvement"))
import btc5m_ab_reconcile as R  # noqa: E402
import cheap_extend_block as CX  # noqa: E402

M = "cpc-btc-updown-5m-2026-12-11-%sz"


def order(oid, side, px, qty, filled, t):
    ap = px if side == "UP" else str(D(1) - D(px))
    return {"venue_order_id": oid, "side": side, "price": px, "qty": qty,
            "filled_qty": filled, "venue_fees": "0.0000",
            "venue": {"avgPx": ap if D(filled) > 0 else "0.0000",
                      "lastTransactTime": "2026-12-11T%s:%s.000Z" % (t[:5], t[5:])}}


def line(tag, body, ts):
    return {"timestamp": ts, "message": "%s %s" % (tag, json.dumps(body))}


def dump(tmp_path):
    # 0245z (slug idx 33, odd -> B): UP 0.10@0.60, DOWN 0.10@0.35 (pair), cheap UP 0.05@0.08
    # extends; DOWN wins -> net = 0.10 - (0.06+0.035+0.004) = +0.001
    r1 = {"market": M % "0245", "settled_net_usd": None, "orders": [
        order("E8D0AAAAAAAA", "UP", "0.60", "0.10", "0.10", "02:45:10"),
        order("E8D0BBBBBBBB", "DOWN", "0.35", "0.10", "0.10", "02:46:00"),
        order("E8D0CCCCCCCC", "UP", "0.08", "0.05", "0.05", "02:47:00"),
        order("E8D0DDDDDDDD", "DOWN", "0.20", "0.05", "0", "02:48:00")],
        "settle_recon": {"outcome_own": "DOWN", "outcome_venue": None},
        "adaptive_completion_arm": {"arm": "B", "mode": "ALTERNATE", "on": True}}
    steps = [line("L5_BTC5M_STEP", {"market": M % "0245", "placed": [["DOWN", "0.20", "0.05", "E8D0DDDDDDDD"]],
                                    "fills": [], "adaptive_completion": {"on": True, "action": "REPRICE",
                                    "price": "0.20", "qty": "0.05"},
                                    "accumulation_arm": {"index": 0}}, "2026-12-11T02:47:30Z"),
             line("L5_BTC5M_STEP", {"market": M % "0245", "placed": [], "fills": [],
                                    "adaptive_completion": {"on": True, "action": "KEEP", "why": "QUEUE_KEPT"}},
                  "2026-12-11T02:47:40Z")]
    # 0250z (idx 34 -> A): no trade
    r2 = {"market": M % "0250", "orders": [], "settled_net_usd": None}
    # 0255z (idx 35 -> B): fills, never settled
    r3 = {"market": M % "0255", "orders": [order("E8D0EEEEEEEE", "UP", "0.50", "0.10", "0.10", "02:56:00")]}
    mid = {"settlement": {"settled": [{"market": M % "0245", "settlement_pnl": "0.001000"}]}}
    recs = [line("L5_BTC5M_SESSION_REPORT", r1, "2026-12-11T02:50:05Z"),
            line("L5_BTC5M_SESSION_REPORT", r2, "2026-12-11T02:55:05Z"),
            line("L5_BTC5M_SESSION_REPORT", r3, "2026-12-11T03:00:05Z"),
            line("L5_BTC5M_MIDWINDOW_SETTLEMENT", mid, "2026-12-11T02:51:00Z")] + steps
    a = tmp_path / "a.json"
    a.write_text(json.dumps(recs))
    b = tmp_path / "b.json"                      # overlapping Railway wrapper dump
    b.write_text(json.dumps({"deploy": recs[:2]}))
    return [str(a), str(b)]


def build(tmp_path, **kw):
    kw.setdefault("start", datetime(2026, 12, 11, 2, 45, tzinfo=timezone.utc))
    kw.setdefault("windows", 4)
    return R.build(R.load_lines(dump(tmp_path)), **kw)


def test_dedupe_and_formats(tmp_path):
    L = R.load_lines(dump(tmp_path))
    assert len(L["L5_BTC5M_SESSION_REPORT"]) == 3


def test_window_economics(tmp_path):
    rows = {r["window"]: r for r in build(tmp_path)["rows"]}
    w = rows["0245z"]
    assert w["arm"] == "B" and w["arm_source"] == "LOGGED" and not w["arm_disagrees"]
    assert w["status"] == "SETTLED" and w["settled_net"] == D("0.001")
    assert w["winner"] == "DOWN"
    assert w["matched"] == D("0.10") and w["unmatched"] == D("0.05")
    # pair at avg cost: UP avg (0.06+0.004)/0.15
    assert w["arith_net"] == D("0.001")
    assert w["pair_profit"] + w["residual"] - w["fees"] == w["arith_net"]
    assert w["cheap"] == {"n": 1, "won": 0, "ct": D("0.05"), "settled_value": D("-0.004")}
    assert w["ac"]["actions"] == {"REPRICE": 1, "KEEP": 1}
    assert w["ac"]["reprice_orders"] == 1 and w["ac"]["reprice_filled"] == 0
    assert rows["0250z"]["status"] == "NO_TRADE" and rows["0250z"]["settled_net"] == 0
    assert rows["0250z"]["arm"] == "A" and rows["0250z"]["arm_source"] == "RULE_SLUG"
    assert rows["0255z"]["status"] == "UNSETTLED"
    assert rows["0300z"]["status"] == "NO_LOGS"


def test_arm_summary_excludes_unsettled(tmp_path):
    arms = build(tmp_path)["arms"]
    assert arms["B"]["settled_net"] == D("0.001") and arms["B"]["unsettled"] == ["0255z"]
    assert arms["A"]["scheduled"] == 2 and arms["A"]["settled_net"] == 0
    assert arms["A"]["no_logs"] == ["0300z"]


def test_accumulation_rule_flags_disagreement(tmp_path):
    rows = {r["window"]: r for r in build(tmp_path, arm_rule="accumulation")["rows"]}
    assert rows["0245z"]["arm"] == "B" and rows["0245z"]["arm_rule"] == "A"
    assert rows["0245z"]["arm_disagrees"]


def test_no_order_ids_in_outputs(tmp_path):
    res = build(tmp_path)
    for s in (R.to_json(res), R.to_markdown(res)):
        assert "E8D0" not in s


def test_cli(tmp_path, capsys):
    j = tmp_path / "o.json"
    assert R.main(dump(tmp_path) + ["--start", "2026-12-11T02:45Z", "--windows", "2",
                                    "--json", str(j)]) == 0
    assert "0245z" in capsys.readouterr().out and json.loads(j.read_text())["arms"]


def test_cheap_extend_bounds():
    f = [(1, "UP", D("0.1"), D("0.6"), D(0)), (2, "UP", D("0.1"), D("0.1"), D(0)),
         (3, "DOWN", D("0.2"), D("0.5"), D(0))]
    n, opt, pes = CX.evaluate(f, "DOWN")
    assert n == 1 and opt == D("0.01")            # cheap UP lost 0.1*0.1
    assert pes == D("0.01") - D("0.05")           # also loses 0.1 of winning DOWN @0.5
