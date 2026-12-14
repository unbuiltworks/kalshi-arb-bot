"""L5_BTC5M_AB_ALTERNATE (default OFF): even windows from campaign T0 run arm A (existing D opening), odd windows
arm B (PREOPEN_ARMING + SIMUL_OPEN). Same pricing/sizing code in both; arm logged. Mechanism only (MODELED)."""
from __future__ import annotations

import datetime as dt
import json

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_simul_open as SO

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC)


def test_default_off():
    assert X.ab_alternate_on({}) is False and X.ab_alternate_on({X.AB_ENV: "ON"}) is True


def test_arm_alternates_from_t0_and_unknown_is_a():
    arms = [X.ab_arm_for(T0 + dt.timedelta(seconds=300 * k), T0) for k in range(6)]
    assert arms == ["A", "B", "A", "B", "A", "B"]
    assert X.ab_arm_for(T0 - dt.timedelta(seconds=300), T0) == "A"
    assert X.ab_arm_for(T0, None) == "A" and X.ab_arm_for(None, T0) == "A"


def test_arm_b_turns_on_preopen_and_simul_only_with_flag(monkeypatch):
    monkeypatch.delenv(X.SIMUL_OPEN_ENV, raising=False)
    monkeypatch.delenv(RUN.PREOPEN_ENV, raising=False)
    try:
        X.set_ab_arm("B")
        monkeypatch.delenv(X.AB_ENV, raising=False)
        assert not X.simul_open_on() and not RUN.preopen_arming_on()
        monkeypatch.setenv(X.AB_ENV, "ON")
        assert X.simul_open_on() and RUN.preopen_arming_on()
        X.set_ab_arm("A")
        assert not X.simul_open_on() and not RUN.preopen_arming_on()
    finally:
        X.set_ab_arm(None)


def test_market_arm_uses_t0_env(monkeypatch):
    monkeypatch.setenv("L5_BTC5M_AB_T0", T0.isoformat())
    ws = T0 + dt.timedelta(seconds=300)
    monkeypatch.setattr(RUN, "window_start", lambda m: ws if m == "odd" else T0)
    assert RUN.ab_arm_for_market("odd") == "B" and RUN.ab_arm_for_market("even") == "A"
    monkeypatch.delenv("L5_BTC5M_AB_T0")
    monkeypatch.setattr(RUN, "ab_campaign_t0", lambda now=None: None)
    assert RUN.ab_arm_for_market("odd") == "A"                   # T0 unknown -> never B


def _run(tmp_path, mp, arm, capsys):
    mp.setenv(X.AB_ENV, "ON")
    mp.setenv(X.SUBMIT_EVIDENCE_LOG_ENV, "YES")
    sim, calls = SO._sim(tmp_path, mp, False)
    X.set_ab_arm(arm)
    try:
        rep = sim.session.run()
    finally:
        X.set_ab_arm(None)
    ev = [json.loads(l.split(" ", 1)[1]) for l in capsys.readouterr().out.splitlines()
          if l.startswith("L5_BTC5M_SUBMIT_EVIDENCE ")]
    reps = [e for e in sim.session.events if e["kind"] == "L5_BTC5M_SESSION_REPORT"]
    return sim, calls, ev, reps


def test_arms_identical_pricing_and_arm_logged(tmp_path, monkeypatch, capsys):
    _, ca, eva, ra = _run(tmp_path / "a", monkeypatch, "A", capsys)
    _, cb, evb, rb = _run(tmp_path / "b", monkeypatch, "B", capsys)
    assert SO._first_two(ca) == SO._first_two(cb)                  # same prices/sizes/post_only
    assert len({c["thread"] for c in ca[:2]}) == 1                  # A: sequential (main thread)
    assert all(c["intent"]["client_order_id"] in cb[0]["ledger"] for c in cb[:2])   # B: both reserved first
    assert eva and {e.get("ab_arm") for e in eva} == {"A"}
    assert evb and {e.get("ab_arm") for e in evb} == {"B"}
    assert ra and ra[-1]["ab_arm"] == "A" and rb and rb[-1]["ab_arm"] == "B"


def test_post_open_accumulation_identical_between_arms(tmp_path, monkeypatch, capsys):
    """Same post-open state -> arms A and B propose the same accumulation (side, price, qty, why)."""
    sa, ca, _, _ = _run(tmp_path / "a", monkeypatch, "A", capsys)
    sb, cb, _, _ = _run(tmp_path / "b", monkeypatch, "B", capsys)
    seq = lambda calls: [(c["intent"]["side"], str(c["intent"]["price"]), str(c["intent"]["qty"]))
                         for c in calls]
    assert len(ca) > 2 and seq(ca) == seq(cb)

    def props(sim):
        return [(json.dumps(s.get("action")), json.dumps(s.get("winwin_trace"), sort_keys=True, default=str))
                for s in sim.steps()]
    assert props(sa) == props(sb)
