"""Protected-profit invariant on the PRODUCTION path (#259): after every executor step, with every live order
reserved at its worst (so every fill subset), the reserved worst outcome is >= min(retain_frac x high water,
current filled floor) -- the existing PCT retention (DEFAULTS mode PCT, retain_frac 0.5) that set_reserve_ok
applies at every admission point. Also records any step where a RESTING order admitted under an earlier, lower
high water breaches the CURRENT threshold. Simulated venue: mechanism evidence only."""
from __future__ import annotations
import json, os
from decimal import Decimal as D
import pytest
from src import l5_btc5m_winwin_seed as W
from tests import test_l5_btc5m_integrated_accumulation as A
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_first_fill_trace import F_WAKE, SCEN, FILLS
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"


def _fills(sim):
    """[(side, q, cost)] in fill order, from the venue's own fills (cost at the limit, zero fee)."""
    out, seen = [], {}
    for r in sim.trace:
        for s in (UP, DOWN):
            q, c = r["vq"][s], r["vc"][s]
            dq, dc = q - seen.get((s, "q"), D(0)), c - seen.get((s, "c"), D(0))
            if dq > 0:
                out.append((r["t"], s, dq, dc))
            seen[(s, "q")], seen[(s, "c")] = q, c
    return out


def check(sim):
    fills, viol = [], []
    fl = _fills(sim)
    for r in sim.trace:
        fs = [(s, q, c) for t, s, q, c in fl if t <= r["t"]]
        q = {s: A._d(r["inv"][s]["qty"]) for s in (UP, DOWN)}
        c = {s: A._d(r["inv"][s]["cost"]) for s in (UP, DOWN)}
        hw = W.high_water(fs)
        if hw is None or hw <= 0 or not all(q[s] > 0 for s in (UP, DOWN)):
            continue
        need = min(D("0.5") * hw, W.floor(q, c))
        got = min(W.reserved(q, c, r["pend"]).values())
        if got < need:
            viol.append((r["t"], str(hw), str(need), str(got), [(a, str(b), str(p)) for a, b, p, _ in r["pend"]]))
    return viol


CASES = dict(SCEN)


@pytest.mark.parametrize("name", sorted(CASES))
def test_reserve_invariant_every_step(tmp_path, monkeypatch, name):
    sim = IP.prod_run(tmp_path, monkeypatch, CASES[name], dict(A.INTEGRATED, **F_WAKE),
                      fill_at=FILLS.get(name, ()), setup=lambda s: A.recorder(s))
    v = check(sim)
    out = os.environ.get("L5_TRACE_OUT")
    if out:
        json.dump(v, open(os.path.join(out, "reserve_%s.json" % name), "w"))
    assert not v, v[:3]


@pytest.mark.skipif(not os.environ.get("L5_BENCH_ROWS"), reason="recorded rows are local evidence")
@pytest.mark.parametrize("w", ["1500", "1515", "1520"])
def test_reserve_invariant_benchmark_windows(tmp_path, monkeypatch, w):
    rows = json.load(open(os.environ["L5_BENCH_ROWS"]))[w][0]
    rows = [(0.0, rows[0][1], rows[0][2])] + [tuple(r) for r in rows if r[0] > 0]
    sim = IP.prod_run(tmp_path, monkeypatch, rows, dict(A.INTEGRATED, **F_WAKE), setup=lambda s: A.recorder(s))
    assert not check(sim)
