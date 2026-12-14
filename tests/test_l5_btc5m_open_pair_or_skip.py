"""OPEN PAIR OR SKIP (L5_BTC5M_OPEN_PAIR_OR_SKIP, default OFF). Reproduces the live 16:20-16:35Z cascade:
pending worst cases of unsettled one-sided windows shrink the campaign room so the shared reservation admits
only ONE opening leg (SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP on the other) and the lane posts a lone
first leg. Production runner + controller + executor + Win-Win against the fix2 simulated venue. Offline."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_size_ab_integration as S
from tests import test_l5_btc5m_winwin_live_fix2 as F

LIVE = {"L5_BTC5M_WINWIN_COMPLETION_REPRICE": "OFF", "L5_BTC5M_WINWIN_POSTPAIR_SIZING": "LADDER",
        "L5_BTC5M_WINWIN_ATOMIC_SET": "OFF"}


def flat(t):
    return {"bid": D("0.49"), "ask": D("0.51"), "age_s": 0.1}


def _sim(tmp_path, mp, *, on, cap):
    for k, v in LIVE.items():
        mp.setenv(k, v)
    if on:
        mp.setenv(X.OPEN_PAIR_OR_SKIP_ENV, "ON")
    else:
        mp.delenv(X.OPEN_PAIR_OR_SKIP_ENV, raising=False)
    sim = S._sim(tmp_path, mp, flat, size_on=False)
    real = X.Btc5mExecutor._reservation_cap

    def tight(self, market, now, exposure):
        c, why = real(self, market, now, exposure)
        #: the campaign room after unsettled one-sided windows' pending worst case: one 0.5 leg fits, two do not
        return (min(c, cap), why) if c is not None else (c, why)
    mp.setattr(X.Btc5mExecutor, "_reservation_cap", tight)
    return sim


def ww(sim):
    return [s for s in sim.venue.sent if s.get("reason") == WW.REASON]


def test_flag_off_reproduces_the_lone_first_leg(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, on=False, cap=D("0.30"))
    sim.session.run()
    sides = {s["side"] for s in ww(sim)}
    assert len(sides) == 1, ww(sim)          # the lone opening leg (live 16:20-16:35Z)


def test_flag_on_never_posts_a_lone_opening_leg(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, on=True, cap=D("0.30"))
    sim.session.run()
    assert ww(sim) == []
    whys = [str(e.get("why")) for e in sim.steps()]
    assert any("OPEN_PAIR_OR_SKIP" in w for w in whys) or any(
        "OPEN_PAIR_OR_SKIP" in str(e.get("refused")) for e in sim.steps())


def test_flag_on_with_room_opens_both_legs(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, on=True, cap=D("2.00"))
    sim.session.run()
    first = ww(sim)[:2]
    assert sorted(s["side"] for s in first) == ["DOWN", "UP"]


def test_partial_opening_is_withdrawn_by_exact_id(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, on=True, cap=D("2.00"))
    real = X.Btc5mExecutor._place
    n = {"k": 0}

    def place(self, market, op, now, report, **kw):
        if op.get("reason") == WW.REASON:
            n["k"] += 1
            if n["k"] == 2:          # the second opening leg is refused after the first was sent
                report["refused"].append({"order": dict(op), "reason": "TEST_SECOND_LEG_REFUSED"})
                return None
        return real(self, market, op, now, report, **kw)
    monkeypatch.setattr(X.Btc5mExecutor, "_place", place)
    sim.session.run()
    steps = sim.steps()
    # step 1: UP sent, DOWN refused -> the lone UP leg is withdrawn by exact id in the same step
    assert steps[0]["cancelled"], steps[0].get("cancelled")
    sent = ww(sim)
    assert sent[0]["side"] == "UP" and sorted(x["side"] for x in sent[1:3]) == ["DOWN", "UP"]
    # flag off: the same refusal leaves the lone leg resting (live behaviour)


def test_partial_opening_flag_off_keeps_lone_leg(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, on=False, cap=D("2.00"))
    real = X.Btc5mExecutor._place
    n = {"k": 0}

    def place(self, market, op, now, report, **kw):
        if op.get("reason") == WW.REASON:
            n["k"] += 1
            if n["k"] == 2:
                report["refused"].append({"order": dict(op), "reason": "TEST_SECOND_LEG_REFUSED"})
                return None
        return real(self, market, op, now, report, **kw)
    monkeypatch.setattr(X.Btc5mExecutor, "_place", place)
    sim.session.run()
    assert sim.steps()[0]["cancelled"] == []
