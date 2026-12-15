"""LATE-CYCLE PROFIT GUARD, MODE=ADAPTIVE (default OFF): unit and parity tests. SIMULATED; mechanism only.

Rule (src/l5_btc5m_cycle_profit_guard.py (c)): while LOCKED > 0, a new initiation pair is refused when
P x EDGE < (1 - P) x LOSS (or EDGE <= 0); P from the PCOMPLETE table at the remaining window time.

Parity: ADAPTIVE with P = 1 everywhere never refuses a pair with positive edge -> identical to the unguarded
release arm on every harness scenario; ADAPTIVE with P = 0 refuses every post-lock initiation -> identical to
LATE with LATE_S = 300 (which also refuses every post-lock initiation)."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_cycle_profit_guard as CG
from tests import l5_btc5m_e2e_acceptance_harness as E

QTY = {"UP": D("1.50"), "DOWN": D("1.50")}
COST = {"UP": D("0.745"), "DOWN": D("0.705")}          # floor +0.05
INIT = [("UP", D("0.50"), D("0.52"), D("0")), ("DOWN", D("0.50"), D("0.42"), D("0"))]


def _cfg(table, mode="ADAPTIVE"):
    return {"mode": mode, "retain": D("0"), "late_s": D("90"), "pcomplete": table}


def _v(table, rem="200", legs=INIT, qty=QTY, cost=COST):
    return CG.verdict(qty=qty, cost=cost, pending=[], legs=legs, remaining_s=D(rem), cfg=_cfg(table))


def T(*rows):
    return tuple((D(str(a)), D(str(b))) for a, b in rows)


# ------------------------------------------------------------------ parsing
def test_mode_adaptive_and_default_table():
    env = {CG.GUARD_ENV: "ON", CG.MODE_ENV: "ADAPTIVE"}
    s = CG.settings(env)
    assert s["mode"] == "ADAPTIVE" and s["pcomplete"] == CG.DEFAULT_PCOMPLETE
    #: the other modes' settings are unchanged (no pcomplete key)
    assert "pcomplete" not in CG.settings({CG.GUARD_ENV: "ON"})
    #: the default table is non-decreasing in remaining time and inside [0, 1]
    ps = [p for _lo, p in CG.DEFAULT_PCOMPLETE]
    assert ps == sorted(ps) and all(D(0) <= p <= 1 for p in ps)


@pytest.mark.parametrize("raw,ok", [
    ("[[0, 0.5]]", True), ("[[0, 0], [120, 0.9]]", True), ("[[0, 1], [300, 1]]", True),
    ("[]", False), ("{}", False), ("[[0, 1.1]]", False), ("[[0, -0.1]]", False), ("[[301, 0.5]]", False),
    ("[[60, 0.5], [60, 0.6]]", False), ("[[90, 0.5], [60, 0.6]]", False), ("[[0, true]]", False),
    ("[[0]]", False), ("x", False), ("[[0, \"NaN\"]]", False), (json.dumps([[i, 0.5] for i in range(21)]), False)])
def test_pcomplete_parsing_fails_closed(raw, ok):
    got = CG.pcomplete({CG.PCOMPLETE_ENV: raw})
    assert (got is not None) is ok


def test_lookup_is_the_largest_row_at_or_below_remaining():
    t = T((60, "0.3"), (120, "0.8"))
    assert CG.p_complete(t, D("59.9")) == 0
    assert CG.p_complete(t, D("60")) == D("0.3")
    assert CG.p_complete(t, D("119")) == D("0.3")
    assert CG.p_complete(t, D("200")) == D("0.8")


# ------------------------------------------------------------------ the rule
def test_rule_arithmetic_and_report():
    #: EDGE = 0.5 x (1 - 0.52 - 0.42) = 0.03; LOSS = 0.05 - (-0.21) = 0.26 (UP alone, worst if DOWN)
    v = _v(T((0, "0.9")))
    a = v["detail"]["adaptive"]
    assert D(a["edge"]) == D("0.03") and D(a["one_leg_loss"]) == D("0.26")
    #: 0.9 x 0.03 = 0.027 < 0.1 x 0.26 = 0.026? no: 0.027 >= 0.026 -> allowed
    assert v["ok"] is True and a["would_refuse"] is False
    v = _v(T((0, "0.89")))
    #: 0.89 x 0.03 = 0.0267 < 0.11 x 0.26 = 0.0286 -> refused
    assert v["ok"] is False and v["reason"] == CG.REFUSE_ADAPTIVE
    #: the other two tests are still evaluated and reported
    assert "single_leg" in v["detail"] and "late" in v["detail"]


def test_remaining_time_moves_the_verdict():
    t = T((0, "0"), (150, "0.95"))
    assert _v(t, rem="200")["ok"] is True
    assert _v(t, rem="149")["ok"] is False


def test_no_edge_is_refused_even_with_p_one():
    legs = [("UP", D("0.50"), D("0.52"), D("0")), ("DOWN", D("0.50"), D("0.48"), D("0"))]
    v = _v(T((0, "1")), legs=legs)
    assert v["ok"] is False and v["reason"] == CG.REFUSE_ADAPTIVE


def test_no_locked_profit_never_refuses():
    v = _v(T((0, "0")), qty={"UP": D("0"), "DOWN": D("0")}, cost={"UP": D("0"), "DOWN": D("0")})
    assert v["ok"] is True and v["detail"]["locked"] is False


def test_missing_table_or_time_fails_closed():
    v = CG.verdict(qty=QTY, cost=COST, pending=[], legs=INIT, remaining_s=D("100"), cfg=_cfg(None))
    assert v["ok"] is False and v["reason"] == CG.REFUSE_CONFIG
    v = CG.verdict(qty=QTY, cost=COST, pending=[], legs=INIT, remaining_s=None, cfg=_cfg(T((0, "1"))))
    assert v["ok"] is False and v["reason"] == CG.REFUSE_STATE


def test_invalid_table_env_fails_closed_through_settings():
    s = CG.settings({CG.GUARD_ENV: "ON", CG.MODE_ENV: "ADAPTIVE", CG.PCOMPLETE_ENV: "[[0, 2]]"})
    v = CG.verdict(qty=QTY, cost=COST, pending=[], legs=INIT, remaining_s=D("100"), cfg=s)
    assert v["ok"] is False and v["reason"] == CG.REFUSE_CONFIG


# ------------------------------------------------------------------ parity through the e2e harness
def _run(tmp_path, mp, name, env):
    for k in CG.ALL_ENVS:
        mp.delenv(k, raising=False)
    return E.run(tmp_path, mp, arm="ON", extra_env=env, **E.SCENARIOS[name]())


def _same(a, b):
    return a["orders"] == b["orders"] and a["payoff"] == b["payoff"] and a["steps"] == b["steps"] \
        and a["cancels"] == b["cancels"]


@pytest.mark.parametrize("name", list(E.SCENARIOS))
def test_adaptive_p_one_equals_unguarded_and_p_zero_equals_late_300(tmp_path, monkeypatch, name):
    with monkeypatch.context() as mp:
        off = _run(tmp_path / "off", mp, name, {})
    with monkeypatch.context() as mp:
        p1 = _run(tmp_path / "p1", mp, name, {CG.GUARD_ENV: "ON", CG.MODE_ENV: "ADAPTIVE",
                                              CG.PCOMPLETE_ENV: "[[0, 1]]"})
    with monkeypatch.context() as mp:
        p0 = _run(tmp_path / "p0", mp, name, {CG.GUARD_ENV: "ON", CG.MODE_ENV: "ADAPTIVE",
                                              CG.PCOMPLETE_ENV: "[[0, 0]]"})
    with monkeypatch.context() as mp:
        l300 = _run(tmp_path / "l3", mp, name, {CG.GUARD_ENV: "ON", CG.MODE_ENV: "LATE", CG.LATE_ENV: "300"})
    assert _same(off, p1), name
    assert _same(p0, l300), name
