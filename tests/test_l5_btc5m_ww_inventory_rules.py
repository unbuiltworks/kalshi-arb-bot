"""Pins analysis/l5/btc5m/winwin_inventory/RULES.md (the 0.05 candidate and the three add rules; SIMULATED / MODELED,
analysis only) and checks the candidate's bounded downside on the scripted paths. Regenerate: L5_WWR_WRITE=1."""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal as D
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "analysis" / "l5" / "btc5m" / "winwin_inventory"
sys.path.insert(0, str(HERE))
DOC = HERE / "RULES.md"


def test_every_variant_is_a_valid_existing_parameter_document():
    import rules_replay as RP
    from src import l5_btc5m_ww_inventory as WWI
    for arm, p in RP.PARAMS.items():
        cfg = WWI.config({WWI.ENV: "ON", WWI.PARAMS_ENV: json.dumps(p)})
        assert isinstance(cfg, dict), arm
    assert RP.PARAMS["C"] == {"risk_budget_usd": "0.05"} and RP.PARAMS["D"] == {}


def test_rules_document_is_pinned_and_candidate_downside_is_the_budget(tmp_path, monkeypatch):
    import rules_replay as RP
    import rules_tables as RT
    import walkthrough as W
    from src import l5_btc5m_ww_inventory as WWI
    paths, stages = {}, {}
    for name in ("C1", "C2", "D"):
        for arm in RP.ARMS:
            with monkeypatch.context() as mp:
                paths[(name, arm)] = RP.run_path(tmp_path / ("%s_%s" % (name, arm)), mp, name, arm)
        with monkeypatch.context() as mp:
            env = dict(W.LIVE, **{WWI.ENV: "ON", WWI.PARAMS_ENV: json.dumps(RP.PARAMS["C"])})
            stages[name] = W.table(W.run(tmp_path / ("st_%s" % name), mp, name, env), name)
    doc = RT.render(paths, stages)
    if os.environ.get("L5_WWR_WRITE") == "1":
        DOC.write_text(doc)
    assert DOC.read_text() == doc
    assert "SIMULATED" in doc and "Pre-registration" in doc
    for name in ("C1", "C2", "D"):
        d, c = paths[(name, "D")], paths[(name, "C")]
        #: default never goes below zero once the core is balanced; the candidate never below minus its budget
        assert D(d["min_worst_after_core"]) >= 0
        assert D("-0.05") <= D(c["min_worst_after_core"])
        for m in (d, c):
            assert D(m["max_side_cost"]) <= D("1.20") and D(m["max_cost_outstanding"]) <= D("2.00")
            assert D(m["max_unmatched_cost"]) <= D("0.40")
    r = json.loads((HERE / "rules_results.json").read_text())
    for model in ("THROUGH", "QUEUE"):
        v = r["C|%s|ALL" % model]
        assert v["min_worst_after_core"] >= -0.05 - 1e-9 and v["min_worst"] >= -0.50
        assert v["max_side_cost"] <= 1.20 and v["max_cost_outstanding"] <= 2.00 and v["max_unmatched_cost"] <= 0.40
