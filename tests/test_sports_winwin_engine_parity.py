"""Win-Win shadow engine path: flags off/partial = identical to 39d2a822;
both flags on = real, read-only accumulation inputs."""
import json
import pathlib
import time
from datetime import datetime, timezone

import pytest

from src import pmus_sports_two_sided as M
from src import sports_winwin_shadow as S
from tests.test_pmus_best_bid_20261130 import bb, PROB  # noqa: F401
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng)
from tests import sports_winwin_engine_parity as P

GOLD = pathlib.Path("tests/fixtures/sports_winwin_engine_parity_39d2a822.json")
ENVS = {"off": {}, "shadow_only": {"SPORTS_WINWIN_SHADOW": "1"},
        "shadow_accum0": {"SPORTS_WINWIN_SHADOW": "1",
                          "SPORTS_WINWIN_ACCUMULATION": "0"},
        "accum_only": {"SPORTS_WINWIN_ACCUMULATION": "1"}}


@pytest.mark.parametrize("name", sorted(ENVS))
def test_engine_path_identical_to_39d2a822_unless_both_flags(
        name, bb, capsys, monkeypatch):
    gold = json.loads(GOLD.read_text())
    assert P.trace(bb, capsys, monkeypatch, ENVS[name]) == gold[name]


def test_engine_both_flags_emit_run_decisions(bb, capsys, monkeypatch):
    e, v, box = bb
    end = datetime.fromtimestamp(time.time() + 7200, timezone.utc)
    e.v.states = {SLUG: {"endDate": end.isoformat()}}
    out = P.trace(bb, capsys, monkeypatch, {
        "SPORTS_WINWIN_SHADOW": "1", "SPORTS_WINWIN_ACCUMULATION": "1"})
    acc = [ln["accumulation"] for s in out for ln in s["log"]
           if isinstance(ln, dict) and ln.get("kind") == "WINWIN_SHADOW"]
    assert acc, "shadow line missing"
    assert all(a["why"] != "loss_state_unknown" for a in acc)
    # the fair band is recorded by the engine itself on its own pass; once
    # it is there the shadow runs and proposes at least one maker action
    run = [a for a in acc if a["status"] == "RUN"]
    assert run, [a["why"] for a in acc]
    assert any(a["actions"][s] != "NONE" for a in run for s in ("YES", "NO"))
    for a in run:
        for t in a["taker_eval"].values():
            assert t["executable"] is False and t["authorized"] is False


def _stub(**kw):
    class V:
        states = kw.get("states", {})

    class B:
        d = kw.get("d", {})

    class E:
        v, b = V(), B()
        _today = staticmethod(M.Engine._today)
    return E()


def test_inputs_read_only_and_fail_closed():
    end = datetime.fromtimestamp(time.time() + 3600, timezone.utc)
    st = _stub(d={"day": {}}, states={"x": {"endDate": end.isoformat()}})
    prob = {"p": "0.51", "lo": "0.5", "hi": "0.52", "age_s": 2.0}
    before = json.dumps(st.b.d, sort_keys=True)
    a = M.Engine._ww_accum_inputs(st, "x", prob, None, None)
    assert json.dumps(st.b.d, sort_keys=True) == before
    assert a["fair"] == ("0.5", "0.52") and a["fair_age_s"] == 2.0
    assert 3500 < a["tte_s"] <= 3600 and a["loss_stopped"] is False
    assert a["book_age_s"] == 0.0
    # loss tracker: the day's halt and any loss block both stop
    st.b.d["day"] = {"date": M.Engine._today(), "stopped": True}
    assert M.Engine._ww_accum_inputs(st, "x", prob, None, None)[
        "loss_stopped"]
    st.b.d["day"] = {"date": "1999-01-01", "stopped": True}
    assert not M.Engine._ww_accum_inputs(st, "x", prob, None, None)[
        "loss_stopped"]
    assert M.Engine._ww_accum_inputs(st, "x", prob, "pilot_loss_stop",
                                     None)["loss_stopped"]
    # no fair (withheld / quarantined) and no endDate: fail closed
    b = M.Engine._ww_accum_inputs(_stub(d={}), "x", None, None, None)
    assert "fair" not in b and "tte_s" not in b
    # broken tracker -> unknown loss state (shadow STOPs)
    assert M.Engine._ww_accum_inputs(_stub(d=None), "x", prob, None, None)[
        "loss_stopped"] is None


def test_accum_inputs_only_with_both_flags():
    src = pathlib.Path("src/pmus_sports_two_sided.py").read_text()
    assert src.count("self._ww_accum_inputs(") == 1
    i = src.index("self._ww_accum_inputs(")
    assert "if WWS.accum_on() else {}" in src[i:i + 200]
    assert S.accum_on({"SPORTS_WINWIN_SHADOW": "1",
                       "SPORTS_WINWIN_ACCUMULATION": "1"})
    for env in ({}, {"SPORTS_WINWIN_SHADOW": "1"},
                {"SPORTS_WINWIN_ACCUMULATION": "1"},
                {"SPORTS_WINWIN_SHADOW": "1",
                 "SPORTS_WINWIN_ACCUMULATION": "0"}):
        assert not S.accum_on(env)
