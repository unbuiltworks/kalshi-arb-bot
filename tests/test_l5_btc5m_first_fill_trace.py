"""FIRST-FILL -> SUBMISSION trace (#259) through the PRODUCTION session path, approved 15:00 switch set.

Scenarios are the owner's behavioural examples (49/51 opening, then the complement at 30/25/20), plus the
mirror (held side declines) and repeated reversals. Book rows are the UP bid/ask; DOWN is the complement.
SIMULATED venue and fill model (`through`): mechanism evidence only, never fill-probability or profit evidence.
"""
from __future__ import annotations
import json, os
from decimal import Decimal as D
import pytest
from tests import test_l5_btc5m_integrated_accumulation as A
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"
OPEN = [(0.0, "0.49", "0.51"), (5.0, "0.49", "0.51")]
SCEN = {
    # UP fills first at the open, then UP rallies: DOWN (the missing leg) gets cheaper 0.30 -> 0.25 -> 0.20
    "complement_cheapens": OPEN + [(10.0, "0.53", "0.54"), (25.0, "0.69", "0.70"), (45.0, "0.74", "0.75"),
                                   (65.0, "0.79", "0.80"), (90.0, "0.79", "0.80"), (120.0, "0.75", "0.76")],
    # the held side declines (averaging-down region) and never recovers
    "held_declines": OPEN + [(10.0, "0.47", "0.48"), (25.0, "0.40", "0.41"), (45.0, "0.30", "0.31"),
                             (65.0, "0.20", "0.21"), (90.0, "0.12", "0.13"), (120.0, "0.08", "0.09")],
    # repeated reversals
    "reversals": OPEN + [(10.0, "0.60", "0.61"), (25.0, "0.40", "0.41"), (45.0, "0.70", "0.71"),
                         (65.0, "0.30", "0.31"), (90.0, "0.75", "0.76"), (120.0, "0.25", "0.26"),
                         (150.0, "0.70", "0.71"), (180.0, "0.70", "0.71")],
}
#: scripted first fills (the `through` model never fills a bid that tracks the touch)
FILLS = {"complement_cheapens": [(6.0, UP), (30.0, DOWN), (50.0, DOWN), (70.0, DOWN)],
         "held_declines": [(6.0, UP), (30.0, UP), (50.0, UP)],
         "reversals": [(6.0, UP), (14.0, DOWN), (28.0, UP), (48.0, DOWN), (68.0, UP), (95.0, DOWN)]}
OUT = os.environ.get("L5_TRACE_OUT")


def _seed(s):
    w = (s.get("winwin_dyn") or {})
    tr = w.get("trace") or w.get("seed") or {}
    return {k: tr.get(k) for k in ("initial_pair", "refused", "why", "quotes") if isinstance(tr, dict) and k in tr}


#: the actual 15:00 wake/stream switches (merged_1500): EVENT_LOOP unset, own-fill wake + cancel event ON
F_WAKE = {"L5_BTC5M_PRIVATE_ORDER_STREAM": "ON", "L5_BTC5M_OWN_FILL_WAKE": "ON",
          "L5_BTC5M_OWN_FILL_WAKE_CANCEL_EVENT": "ON", "L5_BTC5M_LATENCY_MEASURE": "ON"}


@pytest.mark.parametrize("wake", [False, True])
@pytest.mark.parametrize("name", sorted(SCEN))
def test_first_fill_trace(tmp_path, monkeypatch, name, wake):
    def setup(s):
        A.recorder(s)
        s.ww = []
        inner = s.ex.step
        def step(*a, **k):
            rep = inner(*a, **k)
            w = rep.get("winwin") if isinstance(rep, dict) else None
            s.ww.append({"t": round(s._t(), 1), **({k_: w.get(k_) for k_ in ("initial_pair", "refused", "why",
                         "quotes", "seed_set", "placed_kinds") if isinstance(w, dict) and k_ in w})})
            return rep
        s.ex.step = step
    sim = IP.prod_run(tmp_path, monkeypatch, SCEN[name], dict(A.INTEGRATED, **(F_WAKE if wake else {})), fill_at=FILLS.get(name, ()), setup=setup)
    A.common_invariants(sim) if A.W.takers(sim) else IP.invariants(sim, takers=0)
    rows = []
    for r in sim.trace:
        rows.append({"t": r["t"], "q": [str(r["inv"][UP]["qty"]), str(r["inv"][DOWN]["qty"])],
                     "pay": [str(r["pay"][UP]), str(r["pay"][DOWN])],
                     "sent": [(x["side"], str(x["price"]), str(x["qty"]), x["post_only"]) for x in r["sent"]],
                     "refused": r["refused"], "why": r["why"], "pend": [(a, str(b), str(c)) for a, b, c, _ in r["pend"]]})
    steps = sim.ww
    if OUT:
        with open(os.path.join(OUT, name + ("_wake" if wake else "") + ".json"), "w") as fh:
            json.dump({"rows": rows, "steps": steps, "events": A.fill_events(sim)}, fh, indent=1, default=str)
    for r in sim.trace:                       # never a hypothetical fill
        for s_ in (UP, DOWN):
            assert A._d(r["inv"][s_]["qty"]) <= r["vq"][s_]
