"""Regenerates the `golden` block of prod_parity_golden.json. OFFLINE; synthetic books and scripted fills only.

Run from a checkout of the base commit named in the fixture (`base_sha`), with this file copied to
tests/test_zz_gen_golden.py:

    GOLD_FIXTURE=<path to prod_parity_golden.json> GOLD_OUT=<out.json> \
        python -m pytest tests/test_zz_gen_golden.py -q -p no:cacheprovider

It uses only modules the base commit already has (the completion-payoff incident rig, the fix2 simulated venue
and the opening-taker arming package), so the events are the BASE's, not this branch's.
"""
import functools
import json
import os

from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_ww_open_taker as W


def run_shape(tmp_path, mp, name, shape, prod_env):
    """The simulated session for one shape (None = a recorded incident of that name) under `prod_env`."""
    with mp.context() as m:
        m.setattr(F.PKG, "build", functools.partial(W._BUILD, maker_hybrid=True, mh_fallback=True))
        if shape is not None:
            m.setitem(P.FX["incidents"], name, {"steps": [[t, b, a, 0.5, t] for t, b, a in shape["rows"]],
                                                "fills": shape["fills"]})
        e = {MH.ENV: "", MH.FALLBACK_ENV: ""}
        e.update(prod_env)
        sim = P.IncidentSim(tmp_path / name, m, name, e)
        sim.ex._ev_waiver_fn = lambda **k: {"ok": True}
        sim.session.run()
        return sim


def test_gen(tmp_path, monkeypatch):
    fx = json.load(open(os.environ["GOLD_FIXTURE"]))
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    out = {name: run_shape(tmp_path, monkeypatch, name, sh, fx["prod_behavioural_env"]).ev
           for name, sh in sorted(fx["shapes"].items())}
    json.dump(out, open(os.environ["GOLD_OUT"], "w"), indent=0, sort_keys=True)
