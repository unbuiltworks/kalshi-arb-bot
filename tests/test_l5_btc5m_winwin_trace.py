"""Win-Win per-candidate accumulation verdicts on the STEP line, a per-window
summary in the SESSION_REPORT, and the settled side. LOGGING ONLY.

`_winwin_narrow_accumulation` kept only {kept, of, trace}; the verdict of
src/l5_winwin_decide.decide() per candidate was discarded. These tests check
the new trace from the real controller and executor, and parse the lines
exactly as production prints them (`emit` -> stdout)."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_ac_steplog as AS
from tests.test_l5_btc5m_ac_steplog import printed, run_session
from tests.test_l5_btc5m_execution import clean_env  # noqa: F401


@pytest.fixture(autouse=True)
def controller_on(clean_env, monkeypatch):  # noqa: F811
    AS._SEEN.clear()
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.delenv(RUN.STEP_LOG_EVAL_ENV, raising=False)
    monkeypatch.delenv(C.WINWIN_FAIR_BAND_ENV, raising=False)


PARAMS = C.Params()
BOOK = {"bid": "0.60", "ask": "0.62", "age_s": 0.1}
INV_UP = {"UP": {"qty": "1", "cost": "0.55"},
          "DOWN": {"qty": "0", "cost": "0"}}


def _narrow(orders, inventory=INV_UP, p_up="0.75"):
    res = {"action": "PLACE", "why": C.ACCUM_REASON, "orders": orders,
           "evaluation": {"accumulation": {"action": "PLACE"}}}
    return C._winwin_narrow_accumulation(res, inventory=inventory,
                                         resting=[], params=PARAMS,
                                         p_up=p_up, book=BOOK)


def _acc(side, px, qty="1"):
    return C._place(side, D(px), D(qty), C.ACCUM_REASON)


def test_controller_trace_values():
    out = _narrow([_acc("UP", "0.60"), _acc("DOWN", "0.38")])
    acc_ww = out["evaluation"]["accumulation"]["winwin"]
    assert set(acc_ww) == {"kept", "of", "trace"}          # unchanged
    t = out["evaluation"]["winwin_accum_trace"]
    assert t["of"] == 2 and t["n"] == 2 and t["p_up"] == "0.75"
    assert t["band"] == "0.02"
    assert t["payoff_before"] == {"UP": "0.45", "DOWN": "-0.55"}
    up, dn = t["candidates"]
    # UP: directional extend, fair = p_up - band = 0.73 > 0.60 -> keep
    assert up["side"] == "UP" and up["role"] == "directional"
    assert up["decision"] == "keep"
    assert up["reason"] == "conservative_ev_positive"
    assert up["fair_used"] == "0.73" and up["cand_px"] == "0.6"
    assert up["ev_tried"] == [["0.6", "0.13"]]
    assert up["own_bid"] == "0.6" and up["own_ask"] == "0.62"
    assert up["mid_value"] == "0.568"                       # 0.61 - 0.042
    assert up["payoff_after"] == {"UP": "0.85", "DOWN": "-1.15"}
    # DOWN: completion (lighter side) passes through
    assert dn["side"] == "DOWN" and dn["role"] == "completion"
    assert dn["decision"] == "keep"
    assert dn["reason"] == "completion_passthrough"
    assert dn["own_bid"] == "0.38" and dn["own_ask"] == "0.4"
    assert dn["mid_value"] == "0.348"
    assert t["kept"] == 2


def test_controller_trace_drop_and_open_role():
    flat = {"UP": {"qty": "0", "cost": "0"},
            "DOWN": {"qty": "0", "cost": "0"}}
    out = _narrow([_acc("DOWN", "0.38")], inventory=flat)
    c = out["evaluation"]["winwin_accum_trace"]["candidates"][0]
    # NO fair = 1 - (p_up + band) = 0.23 < 0.38 at every tick tried
    assert c["role"] == "open" and c["decision"] == "drop"
    assert c["reason"] == "no_positive_conservative_ev"
    assert c["fair_used"] == "0.77"
    assert [x[0] for x in c["ev_tried"]] == ["0.38", "0.37", "0.36"]
    assert all(D(x[1]) < 0 for x in c["ev_tried"])
    assert out["evaluation"]["winwin_accum_trace"]["kept"] == 0


def test_trace_is_capped_and_never_raises():
    many = {"decisions": [{"side": "YES", "action": "drop",
                           "ev_tried": [["0.1", "-0.1"]] * 9}] * 9,
            "vector_now": ["x", None]}
    t = C.winwin_candidate_trace(many, p_up="0.5", book=BOOK)
    assert len(t["candidates"]) == C.WINWIN_TRACE_MAX_CANDIDATES
    assert len(t["candidates"][0]["ev_tried"]) == C.WINWIN_TRACE_MAX_TRIES
    assert t["n"] == 9
    for junk in (None, 7, {"decisions": [{"ev_tried": [1]}]},
                 {"decisions": "x"}):
        t = C.winwin_candidate_trace(junk, p_up=object(), book=object())
        assert isinstance(t, dict)


# ------------------------------------------------ through the real runner
def _inject_with(trace):
    def inject(rep):
        if isinstance(rep, dict):
            rep = dict(rep, winwin_trace=trace)
        return rep
    return inject


def test_step_line_and_session_report(tmp_path, monkeypatch, capsys):
    out = _narrow([_acc("UP", "0.60"), _acc("DOWN", "0.38")])
    tr = dict(out["evaluation"]["winwin_accum_trace"],
              client_order_id="coid-SECRET-1")
    tr["candidates"] = [dict(c, id="VENUE-SECRET-2", account="acct-SECRET")
                        for c in tr["candidates"]]
    run_session(tmp_path, monkeypatch, inject=_inject_with(tr))
    steps = printed(capsys, "L5_BTC5M_STEP")
    assert steps
    for s in steps:
        w = s["winwin_trace"]
        assert w["kept"] == 2 and w["of"] == 2
        c = w["candidates"][0]
        assert c["decision"] == "keep" and c["fair_used"] == "0.73"
        assert c["mid_value"] == "0.568" and c["own_ask"] == "0.62"
        blob = json.dumps(w)
        assert "SECRET" not in blob and "account" not in blob
        assert "client_order_id" not in blob
    rep = printed(capsys, "L5_BTC5M_SESSION_REPORT")[0]
    sm = rep["winwin_trace"]
    assert sm["steps"] == len(steps)
    assert sm["candidates"] == 2 * len(steps)
    assert sm["kept"] == 2 * len(steps)
    assert sm["decisions"] == {"keep": 2 * len(steps)}
    assert sm["roles"] == {"directional": len(steps),
                           "completion": len(steps)}
    assert "SECRET" not in json.dumps(sm)
    # the settled side (fixture venue settles at 1 -> UP)
    assert rep["settlement"]["settled_side"] == "UP"
    assert rep["settlement"]["settlement_px"] == "1"


def test_absent_safe(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(C.WINWIN_ENV, raising=False)
    run_session(tmp_path, monkeypatch)
    steps = printed(capsys, "L5_BTC5M_STEP")
    assert steps and all(not any(k.startswith("winwin_trace") for k in s)
                         for s in steps)
    rep = printed(capsys, "L5_BTC5M_SESSION_REPORT")[0]
    assert "winwin_trace" not in rep
    assert RUN.winwin_trace_step_fields({}) == {}
    assert RUN.winwin_trace_step_fields(None) == {}
    assert RUN.winwin_trace_window_summary([]) == {}
    bad = RUN.winwin_trace_step_fields({"winwin_trace": {"candidates": 5}})
    assert "winwin_trace_log_error" in bad or "winwin_trace" in bad


def test_executor_reports_trace_with_winwin_and_accumulation(
        tmp_path, armed, monkeypatch):  # noqa: F811
    """Real executor, accumulation ALL + dynamic accumulation + Win-Win ON:
    the report carries `winwin_trace` whenever an add was evaluated."""
    import tests.test_l5_btc5m_accumulation_all_windows as AW
    from tests.test_l5_btc5m_execution import armed as _a  # noqa: F401
    monkeypatch.setenv(C.WINWIN_ENV, "ON")
    orig = monkeypatch.delenv

    def keep_ww(k, raising=True):
        if k == C.WINWIN_ENV:
            return None
        return orig(k, raising=raising)
    monkeypatch.delenv = keep_ww
    try:
        _r, reps, _evs, _acc_ = AW._exact_window(tmp_path, monkeypatch,
                                                 "0.75")
    finally:
        monkeypatch.delenv = orig
    tr = [x["winwin_trace"] for x in reps if "winwin_trace" in x]
    assert tr
    for t in tr:
        assert t["of"] >= 1 and t["candidates"]
        for c in t["candidates"]:
            assert c["decision"] and c["reason"] and c["role"]
            assert "own_bid" in c and "mid_value" in c
        f = RUN.winwin_trace_step_fields({"winwin_trace": t})
        json.dumps(f)


from tests.test_l5_btc5m_execution import armed  # noqa: E402,F401,F811


# --------------------------------- owner #251 04:38Z: join keys, lifecycle,
# evidence, dedup/clustering, settlement isolation

M = "cpc-btc-updown-5m-2026-11-11-1200z"
BK = {"bid": "0.60", "ask": "0.62"}


def _trace(decision_up="keep", decision_dn="drop"):
    return {"kept": 1, "of": 2, "n": 2, "candidates": [
        {"side": "UP", "decision": decision_up, "reason": "r",
         "role": "directional", "cand_px": "0.6", "px": "0.6", "qty": "1"},
        {"side": "DOWN", "decision": decision_dn, "reason": "r2",
         "role": "open", "cand_px": "0.35", "px": None, "qty": None}]}


def test_reason_constant_pinned():
    assert RUN.WW_ACCUM_REASON == C.ACCUM_REASON


def test_join_keys_dedup_and_lifecycle():
    st: dict = {}
    f1 = RUN.winwin_trace_step_fields(
        {"winwin_trace": _trace(), "placed": [
            {"side": "UP", "price": D("0.60"), "qty": D("1"),
             "reason": C.ACCUM_REASON, "client_order_id": "coid-SECRET-1",
             "venue_order_id": "VENUE-SECRET-2"}]},
        st, M, 100.0, BK)
    up, dn = f1["winwin_trace"]["candidates"]
    assert up["cluster_id"] == RUN.ww_cluster_id(M, "UP", "directional",
                                                 "0.6")
    assert up["cand_key"] == up["cluster_id"] + ":1:0"
    assert dn["cand_key"] == dn["cluster_id"] + ":1:1"
    assert f1["winwin_lifecycle"] == [{"cluster_id": up["cluster_id"],
                                       "event": "PLACED", "side": "UP",
                                       "price": "0.6", "qty": "1"}]
    # same proposal next step: same cluster, new cand_key
    f2 = RUN.winwin_trace_step_fields({"winwin_trace": _trace()}, st, M,
                                      105.0, BK)
    up2 = f2["winwin_trace"]["candidates"][0]
    assert up2["cluster_id"] == up["cluster_id"]
    assert up2["cand_key"] == up["cluster_id"] + ":2:0"
    # fill (by venue id) without a trace this step, then markouts mature
    f3 = RUN.winwin_trace_step_fields(
        {"fills": [{"client_order_id": "coid-SECRET-1", "side": "UP",
                    "price": D("0.60"), "qty": D("1")}]},
        st, M, 112.0, {"bid": "0.64", "ask": "0.66"})
    fill = f3["winwin_lifecycle"][0]
    assert fill["event"] == "FILL" and fill["quote_age_s"] == "12"
    assert fill["mid_at_fill"] == "0.65"
    f4 = RUN.winwin_trace_step_fields({}, st, M, 145.0,
                                      {"bid": "0.70", "ask": "0.72"})
    mk = [r for r in f4["winwin_lifecycle"] if r["event"] == "MARKOUT"]
    assert [r["horizon_s"] for r in mk] == [10, 30]
    assert mk[0]["markout_per_ct"] == "0.11"     # 0.71 - 0.60
    f5 = RUN.winwin_trace_step_fields(
        {"cancelled": [{"id": "coid-SECRET-1", "sent": True,
                        "filled": D("1")}]}, st, M, 175.0, BK)
    ev = [r["event"] for r in f5["winwin_lifecycle"]]
    assert ev == ["CANCEL", "MARKOUT"]
    assert f5["winwin_lifecycle"][0]["quote_age_s"] == "75"
    blob = json.dumps([f1, f2, f3, f4, f5], default=str)
    assert "SECRET" not in blob and "account" not in blob


def test_rejected_candidate_evidence_is_not_a_fill():
    st: dict = {}
    f1 = RUN.winwin_trace_step_fields({"winwin_trace": _trace()}, st, M,
                                      100.0, BK)
    assert "winwin_evidence" not in f1      # DOWN own ask 0.40 > 0.35
    f2 = RUN.winwin_trace_step_fields({}, st, M, 120.0,
                                      {"bid": "0.66", "ask": "0.68"})
    (e,) = f2["winwin_evidence"]
    assert e["label"] == "EVIDENCE_NOT_FILL" and e["side"] == "DOWN"
    assert e["own_ask"] == "0.34" and e["after_s"] == "20"
    assert "winwin_lifecycle" not in f2      # never an own fill
    f3 = RUN.winwin_trace_step_fields({}, st, M, 125.0,
                                      {"bid": "0.66", "ask": "0.68"})
    assert "winwin_evidence" not in f3       # recorded once


def test_no_state_no_keys_and_unrelated_step_unchanged():
    assert RUN.winwin_trace_step_fields({"placed": [{"reason": "X"}]}, {},
                                        M, 1.0, BK) == {}
    f = RUN.winwin_trace_step_fields({"winwin_trace": _trace()})
    assert "cluster_id" not in f["winwin_trace"]["candidates"][0]


def test_settlement_cannot_reach_decision_path():
    """The settled side is joined after resolution only: neither the
    controller nor Win-Win can be handed it, and neither reads it."""
    import inspect
    from src import l5_winwin_decide as WW
    for fn in (C.decide, C.winwin_apply, C._winwin_narrow_accumulation,
               C.winwin_candidate_trace, WW.decide):
        params = set(inspect.signature(fn).parameters)
        assert not any("settle" in p or "won" in p or "outcome" in p
                       for p in params), (fn.__name__, params)
    for mod in (C, WW):
        src = inspect.getsource(mod)
        assert "settled_side" not in src and "up_won" not in src
    t = C.winwin_candidate_trace({"decisions": [], "settled_side": "UP"},
                                 p_up="0.5", book=BK)
    assert "settled_side" not in json.dumps(t)


def test_session_clusters_in_report(tmp_path, monkeypatch, capsys):
    out = _narrow([_acc("UP", "0.60"), _acc("DOWN", "0.38")])
    tr = out["evaluation"]["winwin_accum_trace"]
    run_session(tmp_path, monkeypatch, inject=_inject_with(tr))
    steps = printed(capsys, "L5_BTC5M_STEP")
    cls = {c["cluster_id"] for s in steps
           for c in s["winwin_trace"]["candidates"]}
    assert len(cls) == 2
    keys = [c["cand_key"] for s in steps
            for c in s["winwin_trace"]["candidates"]]
    assert len(set(keys)) == len(keys)
    sm = printed(capsys, "L5_BTC5M_SESSION_REPORT")[0]["winwin_trace"]
    assert sm["n_clusters"] == 2
    assert all(v["proposals"] == len(steps) for v in sm["clusters"].values())
