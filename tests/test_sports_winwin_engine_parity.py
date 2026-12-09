"""Win-Win shadow engine path: flags off/partial = identical to 39d2a822;
both flags on = real, read-only accumulation inputs."""
import json
import pathlib
import time
from datetime import datetime, timezone

import pytest
from decimal import Decimal as D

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


@pytest.fixture
def sports(eng, monkeypatch):
    """Realistic engine state, nothing synthetic about age or expiry: the
    fair band is the engine's own sportsbook (sharp) path, whose age the
    engine computes from the stored reading time; game progress comes from
    the venue live-event row through pmus_event_progress.progress_table
    (endDate stays the venue's game start + 14 d)."""
    from src import pmus_rn1_replica as R
    from src import pmus_event_progress as EVP
    e, v = eng
    monkeypatch.setattr(M, "BEST_BID_MODE", True)
    monkeypatch.setattr(M, "BEST_BID_AS_USD", D("0.01"))
    monkeypatch.setattr(M, "BEST_BID_MIN_EDGE_USD", D("0.01"))
    monkeypatch.setattr(R, "QTY", D("3"))
    monkeypatch.setattr(M, "RN1_DIR_SHARP", True)
    monkeypatch.setattr(M, "SHARP_DEVIG_BAND", True)
    e.guard = None
    start = datetime.fromtimestamp(time.time() - 1800, timezone.utc)
    v.states = {SLUG: {"gameStartTime": start.isoformat(),
                       "endDate": datetime.fromtimestamp(
                           start.timestamp() + 14 * 86400,
                           timezone.utc).isoformat()}}
    e.b.d.setdefault("sharp_shadow", {})[SLUG] = {
        "fair_yes": 0.57, "fair_yes_lo": 0.56, "fair_yes_hi": 0.58,
        "t": time.time() - 3.0, "odds_age_s": 2.0, "source": "odds"}
    rows = [{"slug": "nba-ev", "period": "Q2", "startTime": start.isoformat(),
             "eventState": {"type": "basketball"},
             "markets": [{"slug": SLUG, "feeCoefficient": "0"}]}]
    monkeypatch.setitem(EVP._CACHE, "t", (time.time(),
                                          EVP.progress_table(rows), {}))
    return e, v


def _acc(e, capsys, monkeypatch):
    monkeypatch.setenv("SPORTS_WINWIN_SHADOW", "1")
    monkeypatch.setenv("SPORTS_WINWIN_ACCUMULATION", "1")
    capsys.readouterr()
    out = []
    for _ in range(2):
        e.step_market(SLUG)
        for ln in capsys.readouterr().out.splitlines():
            if '"WINWIN_SHADOW"' in ln:
                out.append(json.loads(ln[ln.index("{"):])["accumulation"])
    assert out, "shadow line missing"
    return out


def test_engine_realistic_sports_state_runs(sports, capsys, monkeypatch):
    e, v = sports
    acc = _acc(e, capsys, monkeypatch)
    run = [a for a in acc if a["status"] == "RUN"]
    assert run, [(a["why"], a["block_reason"]) for a in acc]
    a = run[0]
    assert a["progress"] is not None and float(a["progress"]) < 0.85
    assert any(a["actions"][s] != "NONE" for s in ("YES", "NO"))
    for t in a["taker_eval"].values():
        assert t["executable"] is False and t["authorized"] is False


def test_fix1_endDate_not_used_no_progress_holds(sports, capsys,
                                                  monkeypatch):
    from src import pmus_event_progress as EVP
    e, v = sports
    monkeypatch.setitem(EVP._CACHE, "t", (time.time(), {}, {}))
    acc = _acc(e, capsys, monkeypatch)
    # endDate is 14 days away, yet without a game position: HOLD
    assert {(a["status"], a["why"]) for a in acc} == {
        ("HOLD", "no_expiry_info")}


def test_fix1_late_game_holds(sports, capsys, monkeypatch):
    from src import pmus_event_progress as EVP
    e, v = sports
    rows = [{"slug": "nba-ev", "period": "OT", "eventState": {
        "type": "basketball"}, "markets": [{"slug": SLUG}]}]
    monkeypatch.setitem(EVP._CACHE, "t", (time.time(),
                                          EVP.progress_table(rows), {}))
    acc = _acc(e, capsys, monkeypatch)
    assert all(a["why"] == "near_expiry" for a in acc), acc[0]["why"]


def test_fix2_missing_fair_age_is_stale(sports, capsys, monkeypatch):
    e, v = sports
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: {
        "p": D("0.57"), "lo": D("0.56"), "hi": D("0.58"), "source": "intl",
        "age_s": None})
    acc = _acc(e, capsys, monkeypatch)
    assert {a["why"] for a in acc} == {"stale_fair"}


def test_fix3_book_age_real_or_none(sports, capsys, monkeypatch):
    e, v = sports
    st = _stub(d={"markets": {}})
    prob = {"lo": "0.5", "hi": "0.52", "age_s": "1"}
    bbo = {"bid": "0.5", "ask": "0.52"}
    assert M.Engine._ww_accum_inputs(st, "x", prob, bbo, None, None)[
        "book_age_s"] is None                         # receipt unknown
    st.__dict__["_ww_bbo_t"] = {"x": (time.monotonic() - 1.5, bbo)}
    age = M.Engine._ww_accum_inputs(st, "x", prob, bbo, None, None)[
        "book_age_s"]
    assert 1.4 < age < 5
    # a different bbo object than the one received -> unknown
    assert M.Engine._ww_accum_inputs(st, "x", prob, dict(bbo), None, None)[
        "book_age_s"] is None
    acc = _acc(e, capsys, monkeypatch)              # engine records receipt
    assert all(a["why"] != "stale_book" for a in acc)


@pytest.mark.parametrize("blk", ["account_risk", "total_cap",
                                 "halt_new_exposure", "shared_halt",
                                 "submission_lock:x", "pilot_meter_unavailable",
                                 "audit_unreconciled"])
def test_fix4_any_new_exposure_block_stops(blk):
    st = _stub(d={"markets": {}})
    prob = {"lo": "0.5", "hi": "0.52", "age_s": "1"}
    a = M.Engine._ww_accum_inputs(st, "x", prob, None, blk, blk)
    assert a["loss_stopped"] is True and a["block_reason"] == blk
    from src import sports_winwin_maker as W
    o = W.accumulate(W.ACCUM_DEFAULT, W.PMUS, W.Book(D("0.5"), D("0.52")),
                     W.Inventory(), {}, fair=(D("0.5"), D("0.52")),
                     book_age_s=0.1, fair_age_s=1, tte_s=None, progress=0.2,
                     loss_stopped=a["loss_stopped"],
                     block_reason=a["block_reason"])
    assert o["status"] == "STOP" and o["block_reason"] == blk


def test_fix4_engine_block_logged(sports, capsys, monkeypatch):
    e, v = sports
    monkeypatch.setattr(e, "account_risk_blocks", lambda *a, **k: "x")
    acc = _acc(e, capsys, monkeypatch)
    assert all(a["status"] == "STOP" and "account_risk" in
               (a["block_reason"] or "") for a in acc)


def test_fix5_same_side_orders_aggregate():
    mk = {"orders": {
        "a": {"open": True, "side": "YES", "px": "0.40", "qty": "5",
              "filled": "1"},
        "b": {"open": True, "side": "YES", "px": "0.46", "qty": "6",
              "filled": "0"},
        "c": {"open": False, "side": "NO", "px": "0.30", "qty": "9"},
        "d": {"open": True, "side": "NO", "px": "0.30", "qty": "2",
              "filled": "2"}}}
    r = S.aggregate_resting(mk)
    assert r["NO"] is None
    px, q = r["YES"]
    assert q == D(10) and px * q == D("0.40") * 4 + D("0.46") * 6
    # the shadow's accumulation sees both orders' exposure
    calls = []
    mk.update(pos={"YES": "0", "NO": "0"}, cost={"YES": "0", "NO": "0"})
    S.shadow_pass("x", mk, {"bid": "0.50", "ask": "0.52"},
                  lambda k, **kw: calls.append(kw),
                  env={S.ENV: "1", "SPORTS_WINWIN_ACCUMULATION": "1"},
                  accum_inputs=dict(fair=("0.56", "0.58"), fair_age_s=1,
                                    book_age_s=0.1, progress=0.2,
                                    loss_stopped=False))
    e = calls[0]["accumulation"]["evals"]["NO"]
    assert D(e["usd_after"]) >= D("0.40") * 4 + D("0.46") * 6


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
    from src import pmus_event_progress as EVP
    st = _stub(d={"day": {}, "markets": {}},
               states={"x": {"endDate": "2026-12-31T00:00:00Z"}})
    prob = {"p": "0.51", "lo": "0.5", "hi": "0.52", "age_s": "2.0"}
    before = json.dumps(st.b.d, sort_keys=True)
    cache = dict(EVP._CACHE)
    try:
        EVP._CACHE.clear()
        a = M.Engine._ww_accum_inputs(st, "x", prob, None, None, None)
        assert EVP._CACHE == {}                  # never fetched here
    finally:
        EVP._CACHE.clear()
        EVP._CACHE.update(cache)
    assert json.dumps(st.b.d, sort_keys=True) == before
    assert a["fair"] == ("0.5", "0.52") and a["fair_age_s"] == 2.0
    assert a["tte_s"] is None and a["progress"] is None   # endDate unused
    assert a["loss_stopped"] is False and a["book_age_s"] is None
    st.b.d["markets"]["x"] = {"game_start": time.time() + 600}
    assert M.Engine._ww_accum_inputs(st, "x", prob, None, None, None)[
        "progress"] == 0.0                       # pregame
    st.b.d["day"] = {"date": M.Engine._today(), "stopped": True}
    b = M.Engine._ww_accum_inputs(st, "x", prob, None, None, None)
    assert b["loss_stopped"] and b["block_reason"] == "daily_loss_stop"
    st.b.d["day"] = {"date": "1999-01-01", "stopped": True}
    assert not M.Engine._ww_accum_inputs(st, "x", prob, None, None, None)[
        "loss_stopped"]
    assert "fair" not in M.Engine._ww_accum_inputs(
        st, "x", None, None, None, None)
    assert M.Engine._ww_accum_inputs(_stub(d=None), "x", prob, None, None,
                                     None)["loss_stopped"] is None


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
