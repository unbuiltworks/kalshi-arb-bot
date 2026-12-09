"""Offline measurement report: classification, sizing, rejections, missed
fills, settlement labels. Fixture is synthetic (fake order ids)."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import l5_btc5m_measurement_report as MR  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures_btc5m_measurement_report.json")


def _rep():
    return MR.build([FIX, FIX], {})          # duplicate file: dedup check


def _w(rep, suffix):
    return next(w for w in rep["windows"] if w["market"].endswith(suffix))


def test_dedup_and_windows():
    rep = _rep()
    assert len(rep["windows"]) == 3
    assert len(_w(rep, "1415z")["acquisitions"]) == 2


def test_classification():
    rep = _rep()
    assert [f["class"] for f in _w(rep, "1415z")["acquisitions"]] == [
        "FIRST", "COMPLETION"]
    acc = _w(rep, "1420z")["acquisitions"]
    assert [f["class"] for f in acc] == ["FIRST", "SUBSEQUENT"]
    assert acc[1]["accumulation"] and acc[1]["reason"] == MR.ACCUM_REASON
    assert _w(rep, "1420z")["arm"] == "ACCUMULATION"


def test_sizing_intended_submitted_filled():
    z = {r["intended_source"]: r for r in _w(_rep(), "1420z")["sizing"]}
    a = z["accumulation_eval.qty"]
    assert (a["intended_qty"], a["submitted_qty"], a["filled_qty"]) == (
        0.12, 0.10, 0.1)


def test_rejections_counted():
    c = _w(_rep(), "1420z")["rejections"]["counts"]
    assert c["accumulation:ACCUM_WORST_CASE_FLOOR"] == 1
    assert c["accumulation_candidate:DOWN:ACCUM_SEL_DEEP_UNDERDOG"] == 1
    assert _w(_rep(), "1415z")["rejections"]["counts"][
        "refused:ACCOUNT_EXPOSURE_CAP"] == 1


def test_missed_and_queue():
    w = _w(_rep(), "1420z")
    m = w["missed"]
    assert m["unfilled_orders"] == 1
    assert m["by_cancel_context"] == {"CANCEL/STRADDLE_LEG_AGED": 1}
    un = [o for o in w["orders"] if o["filled_qty"] == 0][0]
    assert un["resting_s"] == 35.0 and un["rung_ticks"] == -3


def test_adverse_and_trajectory():
    f = _w(_rep(), "1415z")["acquisitions"][0]
    assert f["adverse_mid_move_own_side"]["+5s"] == -0.02
    assert f["inventory_after"]["UP"] == {"qty": 0.09, "cost": 0.045}
    assert f["marginal_worst_case"] == -0.045


def test_settlement_labels():
    rep = _rep()
    s1 = _w(rep, "1415z")["settlement"]
    assert s1["status"] == "SETTLED_ARITHMETIC" and s1["matched_pnl"] == 0.0045
    s2 = _w(rep, "1420z")["settlement"]
    assert s2["residual_pnl"] == -0.0787 and s2["matched_qty"] == 0
    s3 = _w(rep, "1425z")["settlement"]
    assert s3["status"] == "UNSETTLED" and s3["net_arithmetic"] is None
    assert "realized" not in json.dumps(rep["windows"]).replace(
        "realized only", "")
    assert rep["aggregate"]["where_we_lose"][0]["usd"] == -0.0787


def test_operator_outcome_never_settled():
    rep = MR.build([FIX], {"cpc-btc-updown-5m-2026-12-09-1425z": "DOWN"})
    s = _w(rep, "1425z")["settlement"]
    assert s["status"] == "OPERATOR_OUTCOME_UNSETTLED" and s["outcome"] == "DOWN"


def test_no_raw_order_ids_and_cli(tmp_path):
    assert MR.main(["--logs", FIX, "--out", str(tmp_path)]) == 0
    txt = (tmp_path / "measurement_report.json").read_text()
    assert "fakeid" not in txt
    assert (tmp_path / "measurement_report.md").read_text().startswith("#")


def test_hybrid_exec_reason_used_when_logged(tmp_path):
    d = json.load(open(FIX))
    out = []
    for e in d["deploy"]:
        m = e["message"]
        if m.startswith("L5_BTC5M_STEP ") and "fakeid-6\"]]" in m \
                and '"placed": [["UP"' in m:
            b = json.loads(m.split(" ", 1)[1])
            b["hybrid_exec"] = {"on": True, "mode": "C", "orders": [
                {"side": "UP", "price": "0.49", "reason": "STRADDLE_LEG",
                 "rung": 1}]}
            m = "L5_BTC5M_STEP " + json.dumps(b)
        out.append(dict(e, message=m))
    p = tmp_path / "h.json"
    p.write_text(json.dumps({"deploy": out}))
    o = _w(MR.build([str(p)], {}), "1425z")["orders"][0]
    assert o["reason"] == "STRADDLE_LEG" and o["hybrid_rung"] == 1
