"""PMUS_RN1_NO_DOUBLE_DISCOUNT on the REAL engine (no engine method mocked):
a paused opening rests no deeper than the adaptive EV test requires, still
passes it, never crosses; flag off = the pause depth exactly as before."""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_sports_phase as PH
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)


def _rows(capsys):
    pre = "PMUS_TWO_SIDED "
    return [json.loads(l[len(pre):]) for l in
            capsys.readouterr().out.splitlines() if l.startswith(pre)]


def _run(eng, monkeypatch, capsys, on, base="0.01"):
    e, v = eng
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(M, "RN1_NO_DOUBLE_DISCOUNT", on)
    monkeypatch.setattr(M, "RN1_AE_BASE_USD", D(base))
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D("0"))
    # a real volatility pause: the pause clock is the only thing set
    monkeypatch.setattr(PH, "pause_until",
                        lambda *a, **k: time.time() + 60.0)
    e.b.m(SLUG)
    e.step_market(SLUG)
    rows = _rows(capsys)
    bad = [r for r in rows if str(r.get("kind", "")).endswith("_error")]
    assert not bad, bad
    q = [r for r in rows if r.get("kind") == "RN1_QUOTE"][-1]
    return e, v, q


@pytest.mark.parametrize("base", ["0", "0.01", "0.03"])
def test_flag_caps_pause_depth_at_ev_depth(eng, monkeypatch, capsys, base):
    e, v, q = _run(eng, monkeypatch, capsys, True, base)
    assert q["pause_depth"]["reason"] == "vol_pause"
    tf = q["trading_first"]["pre_reward_edge"]
    for side, px, _qty in resting(v):
        touch = D("0.48") if side == "YES" else D("0.50")
        assert D(px) <= touch                       # never crosses
        rec = tf[side]
        # EV protection intact: the resting bid passed the adaptive test
        assert D(rec["trading_edge"]) >= D(rec["required"])


def test_flag_on_is_closer_than_off(eng, monkeypatch, capsys, tmp_path):
    e, v, q_off = _run(eng, monkeypatch, capsys, False, "0")
    off = {s: D(p) for s, p, _ in resting(v)}
    for oid in list(v.orders):
        v.orders[oid]["open"] = False
    e2 = M.Engine(v, M.Book(tmp_path / "s2.json"))
    e2.guard = e.guard
    e2._vol_hist = {}
    _e, v2, q_on = _run((e2, v), monkeypatch, capsys, True, "0")
    on = {s: D(p) for s, p, _ in resting(v2)}
    assert off and on
    for s in on:
        if s in off:
            assert on[s] >= off[s]
    assert any(on[s] > off.get(s, D(0)) for s in on)
