"""BTC5m END-TO-END ACCEPTANCE (offline; mechanism only). See tests/l5_btc5m_e2e_acceptance_harness.py.

Runs every scenario (a)-(i) through the integrated controller on both arms (OFF = every new switch unset, which
is 64a31756 behaviour; ON = the release arm) and writes the traces, inventories, payoff vectors and requirement
verdicts to $L5_E2E_OUT (JSON) when set. The hard invariants asserted here hold on BOTH arms; the requirement
verdicts are reported, and the ON-arm ones the release depends on are asserted."""
from __future__ import annotations

import json
import os
from decimal import Decimal as D

import pytest

from tests import l5_btc5m_e2e_acceptance_harness as E
from tests import test_l5_btc5m_predecision_account_read as PD

RESULTS: dict = {}


def _book_at_open(res):
    return res["first_book"]


@pytest.mark.parametrize("arm", ["OFF", "ON"])
@pytest.mark.parametrize("name", list(E.SCENARIOS))
def test_scenario(tmp_path, monkeypatch, name, arm):
    spec = E.SCENARIOS[name]()
    res = E.run(tmp_path, monkeypatch, arm=arm, **spec)
    res["verdicts"] = E.check(res)
    RESULTS.setdefault(name, {})[arm] = res
    _dump()
    assert not res["resv_unset"]
    assert not res["resv_violations"], res["resv_violations"][:2]        # R6 (release only after confirmation)
    if arm == "ON":
        assert res["verdicts"]["R1"]["verdict"] == "PASS", res["verdicts"]["R1"]


def _pda_run(tmp_path, mp, arm, pda, jump_s):
    """(i) the 1405z pre-send touch move: the decision book 0.45/0.47 jumps to 0.57/0.58 `jump_s` after the
    window's first decision; every signed venue call paced by the real RateLimiter (drained at window start)."""
    from src.l5_pmus_transport import RateLimiter
    path = PD.Jump(PD.W1405, jump_s)
    holder = {}

    def pace(sim):
        PD._pace(sim, RateLimiter(rps=1.5, burst=4.0, now_fn=sim.clock, sleep_fn=sim.clock.sleep))
        sim.reads = []
        real = sim.ex.step

        def step(**k):
            if path.t_dec is None:
                path.t_dec = sim.clock() - E.F.T0.timestamp()
            return real(**k)
        sim.ex.step = step
        holder["sim"] = sim
    extra = {} if pda else None
    drop = () if pda else ("L5_BTC5M_PREDECISION_ACCOUNT_READ",)
    return E.run(tmp_path, mp, path=path, arm=arm, pace=pace, extra_env=extra, drop_env=drop)


@pytest.mark.parametrize("arm", ["OFF", "ON"])
@pytest.mark.parametrize("pda", [False, True], ids=["pda_off", "pda_on"])
@pytest.mark.parametrize("jump_s", [1.0, 0.0], ids=["moves_during_gap", "moved_before_decision_read"])
def test_presend_touch_moved(tmp_path, monkeypatch, arm, pda, jump_s):
    res = _pda_run(tmp_path, monkeypatch, arm, pda, jump_s)
    res["verdicts"] = E.check(res, book_at_open={"bid": PD.W1405[0][0], "ask": PD.W1405[0][1]})
    name = "i_presend_%s_%s" % ("pda_on" if pda else "pda_off", "gap" if jump_s else "before")
    RESULTS.setdefault(name, {})[arm] = res
    _dump()
    assert not res["resv_violations"]
    #: never a crossing or stale opening: an opening is either sent post-only under the decision touch, or withheld
    for o in res["orders"][:2]:
        if o["kind"] == "MH_OPEN":
            assert o["post_only"] is True


def _dump():
    p = os.environ.get("L5_E2E_OUT")
    if p:
        with open(p, "w") as fh:
            json.dump(RESULTS, fh, default=str, sort_keys=True, indent=1)
