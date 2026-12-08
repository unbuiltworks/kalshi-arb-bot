"""SPORTS LIVE VALIDATION 1: the accumulator's opening-leg gate in the PMUS
sports engine order path (SPORTS_ACC_ENABLED=YES + SPORTS_ACC_ORDER_GATE=1,
default OFF). Refuse-only: flags off = unchanged orders; flags on = the same
orders or fewer, never a different price, a larger size or a taker. No
network, no venue."""
import inspect
import json
import os
from decimal import Decimal as D

import pytest

from src import pmus_sports_two_sided as M
from src import sports_winwin_maker as W
from tests.test_pmus_best_bid_20261130 import bb  # noqa: F401
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)

ON = {W.ACC_ENV: "YES", W.ACC_ORDER_GATE_ENV: "1",
      "SPORTS_ACC_REWARD_SELECT": "1", "SPORTS_ACC_REWARD_MAX_TARGET": "10000"}
PROG = {"programId": "p1", "pool": 50, "period": "live", "targetSize": 4800,
        "maxSpread": None, "period_s": 7200, "pool_rate_usd_s": 0.007}


def _env(monkeypatch, env):
    for k in list(os.environ):
        if k.startswith("SPORTS_ACC_"):
            monkeypatch.delenv(k)
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def _rows(capsys, kind):
    return [json.loads(ln.split(" ", 1)[1]) for ln in
            capsys.readouterr().out.splitlines() if kind in ln]


def _gate(e, mk, side, px="0.48"):
    return M.Engine.acc_open_gate(e, SLUG, mk, side, px)


# ------------------------------------------------------------------ pure
def test_gate_needs_both_switches_and_defaults_off():
    assert not W.acc_order_gate_on({})
    assert not W.acc_order_gate_on({W.ACC_ENV: "YES"})          # shadow use
    assert not W.acc_order_gate_on({W.ACC_ORDER_GATE_ENV: "1"})
    assert not W.acc_order_gate_on({W.ACC_ENV: "YES",
                                    W.ACC_ORDER_GATE_ENV: "YES"})
    assert W.acc_order_gate_on(ON)


@pytest.mark.parametrize("extra,why", [
    ({"SPORTS_ACC_TAKER": "1"}, "unwired_flag:SPORTS_ACC_TAKER"),
    ({"SPORTS_ACC_SKEW": "1"}, "unwired_flag:SPORTS_ACC_SKEW"),
    ({"SPORTS_ACC_EXEC": "1"}, "unwired_flag:SPORTS_ACC_EXEC"),
    ({"SPORTS_ACC_REWARD_MAX_TARGET": ""}, "reward_max_target_required"),
    ({"SPORTS_ACC_REWARD_MAX_TARGET": "0"}, "reward_max_target_required"),
    ({"SPORTS_ACC_REWARD_MIN_SHARE": "0.01"},
     "unsupported_check:reward_min_share"),
    ({"SPORTS_ACC_OPEN_SELECT": "1", "SPORTS_ACC_OPEN_MIN_DEPTH": "5000"},
     "unsupported_check:open_min_depth"),
    ({"SPORTS_ACC_REWARD_SELECT": "0"}, "no_check_configured"),
])
def test_gate_config_fails_closed(extra, why):
    with pytest.raises(ValueError, match=why):
        W.order_gate_config(dict(ON, **extra))


def test_gate_config_is_the_validation_config_and_keeps_the_envelope():
    cfg = W.order_gate_config(ON)
    assert cfg.reward_select and cfg.reward_max_target == D(10000)
    assert cfg.open_min_edge_ticks is None and not cfg.taker_completion
    assert cfg.place_mode == "back" and cfg.skew_ticks_per_clip == 0
    assert (cfg.qty, cfg.per_market_usd, cfg.max_unpaired_usd) == \
        (D(2), D(6), D(1))


def test_open_refusal_reasons():
    cfg = W.order_gate_config(ON)

    def r(deficit=D(0), **k):
        return W.open_refusal(cfg, W.PMUS, "YES", D("0.48"), D(2), deficit,
                              **k)
    assert r() == "reward_no_programme"
    assert r(reward_target=D(86000)) == "reward_target_unrealistic"
    assert r(reward_target=D(10000)) is None
    assert r(reward_target=D(4800)) is None
    assert r(deficit=D(2)) is None            # completion: never gated
    assert r(deficit=D(-2)) == "reward_no_programme"     # same-side extend
    edge = W.order_gate_config(dict(ON, SPORTS_ACC_OPEN_SELECT="1",
                                    SPORTS_ACC_OPEN_MIN_EDGE_TICKS="0"))

    def e(**k):
        return W.open_refusal(edge, W.PMUS, "NO", D("0.48"), D(2), D(0),
                              reward_target=D(4800), **k)
    assert e() == "open_no_fair"
    assert e(fair_yes=D("0.50"), fair_age_s=31.0) == "open_no_fair"
    assert e(fair_yes=D("0.55"), fair_age_s=1.0) == "open_overpriced"
    assert e(fair_yes=D("0.52"), fair_age_s=1.0) is None


# ---------------------------------------------------------------- engine
def test_flags_off_and_shadow_only_flags_leave_orders_unchanged(
        bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, {})
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]
    assert _gate(e, e.b.m(SLUG), "YES") is None
    # SPORTS_ACC_* without the order-gate switch is the log-only shadow's
    _env(monkeypatch, {k: x for k, x in ON.items()
                       if k != W.ACC_ORDER_GATE_ENV})
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]
    assert "ACC_OPEN_GATE" not in capsys.readouterr().out


def test_gate_on_no_programme_nothing_is_sent(bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, ON)
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert resting(v) == [] and not v.orders
    out = capsys.readouterr().out
    rows = [json.loads(ln.split(" ", 1)[1]) for ln in out.splitlines()
            if "ACC_OPEN_GATE" in ln]
    assert sorted((r["side"], r["reason"]) for r in rows) == [
        ("NO", "reward_no_programme"), ("YES", "reward_no_programme")]
    assert "acc_open:reward_no_programme" in out       # recorded why


def test_gate_on_eligible_programme_gives_exactly_the_ungated_order(
        bb, monkeypatch):
    e, v, _ = bb
    _env(monkeypatch, ON)
    e.b.m(SLUG)["reward"] = dict(PROG)
    e.step_market(SLUG)
    # same side, price and size as with the flags off; NO is still refused
    # by the engine's own admission (the gate admits nothing by itself)
    assert resting(v) == [("YES", "0.48", "2")]


def test_gate_on_large_target_programme_refused(bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, ON)
    e.b.m(SLUG)["reward"] = dict(PROG, targetSize=86000)
    e.step_market(SLUG)
    assert resting(v) == []
    assert "reward_target_unrealistic" in capsys.readouterr().out


def test_resting_opener_is_withdrawn_when_eligibility_ends(
        bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, ON)
    e.b.m(SLUG)["reward"] = dict(PROG)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]
    e.b.m(SLUG).pop("reward")
    e.step_market(SLUG)
    assert resting(v) == []
    rows = _rows(capsys, "BEST_BID_CANCEL")
    assert rows[-1]["reason"] == "safety:acc_open:reward_no_programme"


def test_completion_side_is_never_gated(bb, monkeypatch):
    e, _v, _ = bb
    _env(monkeypatch, ON)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.96", "NO": "0"}
    assert _gate(e, mk, "NO") is None              # pairs the held YES
    assert _gate(e, mk, "YES") == "acc_open:reward_no_programme"   # extend


def test_misconfiguration_and_errors_refuse(bb, monkeypatch):
    e, v, _ = bb
    mk = e.b.m(SLUG)
    mk["reward"] = dict(PROG)
    _env(monkeypatch, dict(ON, SPORTS_ACC_TAKER="1"))
    assert _gate(e, mk, "YES").startswith(
        "acc_open:error:ValueError:unwired_flag:SPORTS_ACC_TAKER")
    e.step_market(SLUG)
    assert resting(v) == []
    _env(monkeypatch, dict(ON, SPORTS_ACC_QTY="abc"))
    assert _gate(e, mk, "YES").startswith("acc_open:error:")
    _env(monkeypatch, ON)
    mk["reward"] = dict(PROG, targetSize="NaN")
    assert _gate(e, mk, "YES") == "acc_open:reward_no_programme"
    assert _gate(e, None, "YES").startswith("acc_open:error:")


def test_fair_edge_check_uses_fresh_fair_and_fails_closed(bb, monkeypatch):
    e, v, box = bb
    _env(monkeypatch, dict(ON, SPORTS_ACC_OPEN_SELECT="1",
                           SPORTS_ACC_OPEN_MIN_EDGE_TICKS="0"))
    e.b.m(SLUG)["reward"] = dict(PROG)
    e.step_market(SLUG)                # the fair carries no age: not fresh
    assert resting(v) == []
    box["prob"] = dict(box["prob"], age_s=2.0)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]


def test_place_backstop_refuses_openers_only(bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, ON)
    e.b.m(SLUG)
    e.place(SLUG, "YES", D("0.48"), D(2), "rn1_open")
    assert not v.orders
    rows = _rows(capsys, "place_refused_acc_open")
    assert rows and rows[-1]["reason"] == "acc_open:reward_no_programme"
    # a completion stage is not this gate's business
    e.place(SLUG, "NO", D("0.48"), D(2), sorted(M.COMPLETION_STAGES)[0])
    assert "place_refused_acc_open" not in capsys.readouterr().out
    # eligible programme: the backstop passes the opener on to every later
    # check (lock, final_gate) unchanged
    e.b.m(SLUG)["reward"] = dict(PROG)
    e.place(SLUG, "YES", D("0.48"), D(2), "rn1_open")
    assert "place_refused_acc_open" not in capsys.readouterr().out
    assert resting(v) == [("YES", "0.48", "2")]


def test_boot_log_shows_the_gate_only_when_on(monkeypatch):
    _env(monkeypatch, {})
    assert "acc_order_gate" not in M.safeguards_cfg()
    _env(monkeypatch, ON)
    assert M.safeguards_cfg()["acc_order_gate"] == {
        "on": True, "refuse_only": True, "taker": False,
        "reward_select": True, "reward_max_target": "10000",
        "open_min_edge_ticks": None, "open_max_fair_age_s": 30.0}
    _env(monkeypatch, dict(ON, SPORTS_ACC_TAKER="1"))
    boot = M.safeguards_cfg()["acc_order_gate"]
    assert boot["config_error"] == "unwired_flag:SPORTS_ACC_TAKER"


def test_gate_is_refuse_only_in_source():
    body = inspect.getsource(M.Engine.acc_open_gate).split('"""')[2]
    for bad in ("self.place", "_cancel", "micro.", "self.t.", "self.v.",
                "request(", "taker"):
        assert bad not in body, bad
    eng = open(M.__file__).read()
    assert eng.count("Engine.acc_open_gate(") == 2      # pass + backstop
    assert eng.count("WWM.acc_order_gate_on()") == 4    # + boot log
