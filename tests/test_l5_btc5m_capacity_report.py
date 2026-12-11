"""Tests for the offline L5 BTC5m capacity report (no network, no orders)."""
import json
import os
import sys
from decimal import Decimal as D

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
import l5_btc5m_capacity_report as cr  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "l5_btc5m_capacity_sample.log")


def _rep(outcomes=None):
    with open(FIX) as fh:
        recs = list(cr.iter_records(fh.read().splitlines()))
    return cr.report(cr.build_windows(recs), outcomes or {})


def _row(rep, suffix):
    return next(r for r in rep["windows"] if r["market"].endswith(suffix))


def test_fixture_has_no_order_ids_or_account():
    txt = open(FIX).read()
    assert "E8Z" not in txt and "b5m-" not in txt and '"account"' not in txt


def test_settled_arithmetic_matches_logged_venue_settlement():
    rep = _rep()
    for suf in ("2125z", "2130z"):
        r = _row(rep, suf)
        assert r["outcome_source"] == "LOGGED_UNVERIFIED"
        assert r["settled"]["net"] == r["venue_settlement_pnl"]


def test_matched_residual_split_and_roles():
    r = _row(_rep(), "2125z")
    assert r["matched"] == D("0.08") and r["residual"] == D("0.12") and r["residual_side"] == "DOWN"
    assert r["settled"]["matched"] + r["settled"]["residual"] == r["settled"]["net"]
    assert {f[3] for f in r["fills"]} <= {"OPEN", "EXTEND", "COMPLETE"}
    assert r["seg_class"] and r["binding"]


def test_supplied_outcome_overrides_and_unknown_is_not_settled():
    rep = _rep({"cpc-btc-updown-5m-2026-12-11-2130z": "DOWN"})
    assert _row(rep, "2130z")["outcome_source"] == "SUPPLIED"
    w = cr.Window(market="m", closed=True)
    w.fills = [cr.Fill("UP", D("1"), D("0.4"), "OPEN", None, None)]
    rep2 = cr.report({"m": w})
    assert "settled" not in rep2["windows"][0]
    assert rep2["windows"][0]["worst_modelled"] == D("-0.4")


def test_scenario_display_only_quantity_is_labelled_and_charged():
    w = cr.Window(market="m", closed=True, limits={"max_window_loss_usd": "0.50"})
    w.fills = [cr.Fill("UP", D("0.1"), D("0.50"), "OPEN", None, None),
               cr.Fill("DOWN", D("0.1"), D("0.45"), "COMPLETE", None, None)]
    w.placements = [("UP", D("0.50"), D("0.1"), "OPEN", D("100")),
                    ("DOWN", D("0.45"), D("0.1"), "COMPLETE", D("100"))]
    s5 = cr.scenario(w, D("5"), "UP", D("0.02"))
    # 10 ct target, 0.1 proven, display cap 10% of 100 = 10 -> 9.9 display-only
    assert s5["proven_qty"] == D("0.2")
    assert s5["label"] == "NOT EXECUTABLE-PROVEN"
    assert s5["display_qty"] > 0
    # no depth -> no extrapolation beyond observed fills; liquidity binds
    w.placements = []
    s = cr.scenario(w, D("5"), "UP", D("0.02"))
    assert s["display_qty"] == 0 and s["label"] == "MODELLED" and "liquidity" in s["binding"]
    assert s["net"] == D("0.1") - D("0.095")


def test_render_and_cli(tmp_path, capsys):
    out = tmp_path / "o.json"
    import runpy
    sys.argv = ["x", FIX, "--json", str(out), "--group-by", "ALL", "cell:OPEN.A"]
    try:
        runpy.run_path(os.path.join(ROOT, "scripts", "l5_btc5m_capacity_report.py"), run_name="__main__")
    except SystemExit as e:
        assert e.code == 0
    md = capsys.readouterr().out
    assert "SETTLED" in md and "NOT EXECUTABLE-PROVEN" in md and "Per arm: cell:OPEN.A" in md
    assert json.loads(out.read_text())["windows"]
