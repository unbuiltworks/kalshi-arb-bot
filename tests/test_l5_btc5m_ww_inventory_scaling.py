"""WIN-WIN INVENTORY PLANNER, scaling analysis (OFFLINE; MODELED): (1) the planner is homogeneous in quantity (core,
clip, budget x k -> every admitted quantity x k, same prices and refusals, up to the 0.01 grid), which is what
analysis/l5/btc5m/winwin_inventory/SCALING.md uses for cores above the approved 0.50; (2) SCALING.md is pinned.

  L5_WWS_WRITE=1 python -m pytest -q tests/test_l5_btc5m_ww_inventory_scaling.py     # regenerate SCALING.md"""
from __future__ import annotations

import os
import pathlib
import sys
from decimal import Decimal as D

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis" / "l5" / "btc5m" / "winwin_inventory"))
from src import l5_btc5m_ww_inventory as WWI  # noqa: E402

DOC = ROOT / "analysis" / "l5" / "btc5m" / "winwin_inventory" / "SCALING.md"
UP, DN = "UP", "DOWN"


def _plan(k, up_bid, budget, extra_up, clip="0.25"):
    """A balanced 0.5k core bought at 0.47 / 0.48 plus `extra_up` x k matched pairs' worth of history, UP bid at
    `up_bid`; clip and budget x k. No dollar limit binds (risk_fn always passes): limits are scaled separately."""
    k = D(k)
    q = (D("0.5") + D(extra_up)) * k
    qty = {UP: q, DN: q}
    cost = {UP: q * D("0.47"), DN: q * D("0.48")}
    cfg = dict(WWI.DEFAULTS, clip_max_qty=D(clip) * k, risk_budget_usd=D(budget) * k, max_adds=20)
    bid = D(up_bid)
    book = {"bid": bid, "ask": bid + D("0.01"), "age_s": 0.1}
    legs, tr = WWI.plan(cfg=cfg, book=book, qty=qty, cost=cost, stay=(), open_lots={UP: (), DN: ()}, fee=D(0),
                        pair_ceiling=D("0.96"), remaining_s=D("250"), before_cutoff=True, slots=2, n_adds=0,
                        risk_fn=lambda legs_: (True, None, None))
    return legs, tr


@pytest.mark.parametrize("k", ["2", "4", "10"])
def test_planner_is_homogeneous_in_quantity(k):
    n = 0
    for up_bid in ("0.44", "0.40", "0.37", "0.30", "0.20", "0.10", "0.55", "0.62", "0.70"):
        for budget in ("0", "0.05", "0.15", "0.40"):
            for extra in ("0", "0.1", "0.5"):
                for clip in ("0.25", "0.50"):
                    a, ta = _plan("1", up_bid, budget, extra, clip)
                    b, tb = _plan(k, up_bid, budget, extra, clip)
                    #: same candidates, same prices and the same refusal reasons ...
                    ca = [(c["side"], c.get("price"), c.get("why")) for c in ta["candidates"]]
                    cb = [(c["side"], c.get("price"), c.get("why")) for c in tb["candidates"]]
                    if ca != cb:
                        #: ... except where the 0.01 venue minimum refused the small size and the larger one fits
                        assert [x[:2] for x in ca] == [x[:2] for x in cb]
                        assert all(x[2] == y[2] or (x[2] == "FLOOR" and y[2] is None) for x, y in zip(ca, cb))
                    for la in a:
                        lb = [x for x in b if x["side"] == la["side"]][0]
                        assert lb["price"] == la["price"]
                        #: quantity x k, within the cent grid of the scaled order
                        assert D(k) * la["qty"] <= lb["qty"] < D(k) * (la["qty"] + D("0.01"))
                        n += 1
    assert n > 40


def test_floor_room_scales_with_the_core_lock_so_the_ratio_does_not_change_at_budget_zero():
    """At budget 0 the room is the matched lock (0.05 x core quantity at a 0.95 pair): add quantity / core quantity
    is the same at every core size."""
    for k in ("1", "2", "4", "10"):
        legs, tr = _plan(k, "0.30", "0", "0", clip="0.50")
        assert D(tr["floor"]) == 0 and D(tr["matched_locked"]) == D("0.025") * D(k)
        (leg,) = legs
        ratio = leg["qty"] / (D("0.5") * D(k))
        assert D("0.18") <= ratio <= D("0.186"), (k, ratio)         # 0.025 / 0.27 / 0.5 = 0.185


def test_scaling_document_is_pinned(tmp_path, monkeypatch):
    import scaling_replay as SR
    import scaling_tables as ST
    paths = {}
    for name in ("C1", "C2", "D"):
        for arm in ST.ARMS:
            with monkeypatch.context() as mp:
                paths[(name, arm)] = SR.run_path(tmp_path / ("%s_%s" % (name, arm)), mp, name, arm)
    doc = ST.render(paths)
    if os.environ.get("L5_WWS_WRITE") == "1":
        DOC.write_text(doc)
    assert DOC.read_text() == doc
    assert "HYPOTHETICAL" in doc and "SIMULATED" in doc
    d0, d40 = paths[("D", "B0_DEFAULT")], paths[("D", "B40")]
    assert D(d0["incremental_qty"]) < D(d0["core_qty"]) < D(d40["incremental_qty"])
