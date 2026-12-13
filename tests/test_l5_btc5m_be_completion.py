"""BREAK-EVEN COMPLETION (C6, default OFF): pure pricing, the Win-Win set path, the BASE2 path and adaptive
completion's HOLD_BETTER override; executor tests drive the REAL `_winwin_step` -> `_place` / `_cancel`
against the fake venue. Offline; a quoted price is not a fill."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_adaptive_completion as AC
from src import l5_btc5m_base2 as B2
from src import l5_btc5m_be_completion as BE
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_adaptive_completion as TAC
from tests import test_l5_btc5m_completion_reprice as CR
from tests.test_l5_btc5m_execution import armed, clean_env, rig  # noqa: F401

UP, DN = WW.UP, WW.DOWN
step = CR.step


@pytest.fixture
def ww(monkeypatch, armed):                                  # noqa: F811
    monkeypatch.setenv(WW.ENV, "ON")
    monkeypatch.setenv(WW.PARAMS_ENV, CR.TWO)
    monkeypatch.delenv(BE.ENV, raising=False)
    monkeypatch.delenv(BE.MARGIN_ENV, raising=False)


@pytest.fixture
def be(monkeypatch, ww):
    monkeypatch.setenv(BE.ENV, "ON")


@pytest.fixture
def b2(monkeypatch, ww):
    monkeypatch.setenv(B2.ENV, "ON")


def sent(rig):                                               # noqa: F811
    return [(s["side"], D(s["price"]), D(s["qty"]), s["post_only"]) for s in rig.venue.sent]


# ---------------------------------------------------------------- pure
def test_flag_and_margin_parsing():
    assert not BE.on({}) and not BE.on({BE.ENV: "on"}) and BE.on({BE.ENV: "ON"})
    assert BE.margin({}) == D("0.00")
    assert BE.margin({BE.MARGIN_ENV: "0.02"}) == D("0.02")
    for bad in ("x", "-0.01", "0.5", "nan"):
        assert BE.margin({BE.MARGIN_ENV: bad}) == D("0.00")


def test_price_rule_grid():
    for hb in range(5, 95, 3):
        h = D(hb) / 100
        for b in range(1, 98):
            for spr in (1, 2, 3, 7, 12):
                a = b + spr
                if a >= 100:
                    continue
                bk = {"bid": str(D(b) / 100), "ask": str(D(a) / 100)}
                for side in (UP, DN):
                    for m in (D("0"), D("0.02")):
                        px, tr = BE.price(side=side, book=bk, heavy_avg=h, m=m)
                        sb, sa = BE.side_quote(side, bk)
                        cap = BE.be_cap(h, 0, m)
                        if px is None:
                            assert cap < D("0.01") or sa - D("0.01") < D("0.01")
                            continue
                        assert px < sa                                  # never crosses
                        assert px <= cap and px + h + m <= 1            # never above BE_cap
                        if sb <= cap:
                            assert px >= sb                             # joins (or improves) the bid
                        assert px == min(cap, sa - D("0.01"))


def test_price_examples():
    bk = {"bid": "0.30", "ask": "0.40"}                       # UP 0.30/0.40
    assert BE.price(side=UP, book=bk, heavy_avg=D("0.64"))[0] == D("0.36")     # rests at cap, above bid
    assert BE.price(side=UP, book=bk, heavy_avg=D("0.55"))[0] == D("0.39")     # ask - 1 tick
    assert BE.price(side=UP, book=bk, heavy_avg=D("0.75"))[0] == D("0.25")     # bid > cap: cap, below bid
    assert BE.price(side=DN, book=bk, heavy_avg=D("0.25"))[0] == D("0.69")     # DN ask 0.70
    assert BE.price(side=UP, book=bk, heavy_avg=D("0.64"), fee=D("0.01"), m=D("0.02"))[0] == D("0.33")


# ---------------------------------------------------------------- Win-Win set (pure)
def test_propose_set_first_step_jump_and_off_identical(monkeypatch):
    kw = dict(qty={UP: D("0"), DN: D("0.5")}, cost={UP: D("0"), DN: D("0.32")}, pending=[], fills=[],
              book={"bid": "0.30", "ask": "0.34"}, t_in_window_s=60, cfg=CR.CFG, own=[(UP, D("0.5"), D("0.26"))])
    monkeypatch.delenv(BE.ENV, raising=False)
    off, tro = WW.propose_set(**kw)
    monkeypatch.setenv(BE.ENV, "OFF")
    off2, _ = WW.propose_set(**kw)
    assert off == off2 and "be_completion" not in tro
    up_off = [o for o in off if o["side"] == UP][0]["price"]
    monkeypatch.setenv(BE.ENV, "ON")
    on, tr = WW.propose_set(**kw)
    o = [o for o in on if o["side"] == UP][0]
    assert o["price"] == D("0.33") > up_off and o["post_only"]           # min(0.36, 0.34 - 0.01)
    assert tr["be_completion"]["be_cap"] == "0.36"
    assert not any(x["side"] == DN for x in on)                          # heavy never added


def test_propose_set_late_completion_path(monkeypatch):
    monkeypatch.setenv(BE.ENV, "ON")
    kw = dict(qty={UP: D("0"), DN: D("0.5")}, cost={UP: D("0"), DN: D("0.32")}, pending=[], fills=[],
              book={"bid": "0.30", "ask": "0.40"}, cfg=CR.CFG)
    on, tr = WW.propose_set(t_in_window_s=250, **kw)
    assert [(o["side"], o["price"], o["qty"]) for o in on] == [(UP, D("0.36"), D("0.5"))], tr
    on, tr = WW.propose_set(t_in_window_s=296, **kw)                    # past the completion cutoff
    assert "be_completion" not in tr


# ---------------------------------------------------------------- executor, Win-Win path (fake venue)
def test_exec_off_identical(rig, ww):                        # noqa: F811
    CR.opened_and_down_filled(rig)
    step(rig, "0.30", "0.32", 60.0)
    step(rig, "0.30", "0.32", 62.0)
    assert [(s, p, q) for s, p, q, _ in sent(rig)] == [
        (UP, D("0.26"), D("0.5")), (DN, D("0.64"), D("0.5")), (UP, D("0.28"), D("0.5"))]


def test_exec_jump_track_and_cap(rig, be):                   # noqa: F811
    CR.opened_and_down_filled(rig)                           # DN 0.5 @ 0.64 -> BE_cap 0.36
    rep, tr = step(rig, "0.30", "0.32", 60.0)                # stale 0.26 cancelled by exact id first
    assert rig.venue.cancelled_ids() == ["v1"] and len(rig.venue.sent) == 2
    assert tr["completion_reprice"]["cancel_state"] == "CONFIRMED_TERMINAL"
    step(rig, "0.30", "0.32", 62.0)
    assert sent(rig)[-1] == (UP, D("0.31"), D("0.5"), True)   # straight to ask - 1 tick, no ladder
    step(rig, "0.30", "0.32", 64.0)
    assert len(rig.venue.sent) == 3                          # at target: kept
    step(rig, "0.30", "0.40", 66.0)                          # ask moved up: track to the cap
    step(rig, "0.30", "0.40", 68.0)
    assert sent(rig)[-1] == (UP, D("0.36"), D("0.5"), True)
    step(rig, "0.45", "0.50", 70.0)                          # bid above cap: stay at the cap
    assert sent(rig)[-1][1] == D("0.36") and len(rig.venue.sent) == 4
    for s, p, _, po in sent(rig):
        assert po is True
        if s == UP and p > D("0.26"):
            assert p <= D("0.36")
    assert all(not x.get("taker") for x in rig.venue.sent)


def test_exec_never_crosses(rig, be):                        # noqa: F811
    CR.opened_and_down_filled(rig)
    step(rig, "0.30", "0.31", 60.0)
    step(rig, "0.30", "0.31", 62.0)
    assert sent(rig)[-1][:2] == (UP, D("0.30"))              # joins the bid: ask - 1 tick = bid


def test_exec_losscap_composes(rig, be, monkeypatch):        # noqa: F811
    monkeypatch.setenv(WW.LOSSCAP_ENV, "BREAKEVEN")
    CR.opened_and_down_filled(rig)
    step(rig, "0.30", "0.34", 60.0)
    step(rig, "0.30", "0.34", 62.0)
    assert sent(rig)[-1][:2] == (UP, D("0.33"))


# ---------------------------------------------------------------- executor, BASE2 path
def test_exec_base2_off_identical(rig, b2):                  # noqa: F811
    step(rig, "0.30", "0.32", 30.0)
    rig.venue.fill("v2", "0.40")
    step(rig, "0.30", "0.32", 60.0)
    step(rig, "0.30", "0.32", 62.0)
    assert sent(rig)[-1] == (UP, D("0.14"), D("0.60"), True)


def test_exec_base2_be(rig, b2, monkeypatch):                # noqa: F811
    monkeypatch.setenv(BE.ENV, "ON")
    step(rig, "0.30", "0.32", 30.0)                          # seed UP 0.30 / DN 0.66 (equal: BE idle)
    assert [p for _, p, _, _ in sent(rig)] == [D("0.30"), D("0.66")]
    rig.venue.fill("v2", "0.40")                             # DN 0.40 @ 0.66 -> BE_cap 0.34
    step(rig, "0.30", "0.32", 60.0)
    assert rig.venue.cancelled_ids() == ["v1"]
    rep, tr = step(rig, "0.30", "0.32", 62.0)
    assert sent(rig)[-1] == (UP, D("0.31"), D("0.60"), True), tr
    assert tr["be_completion"]["why"] == "OK"
    step(rig, "0.30", "0.40", 64.0)
    step(rig, "0.30", "0.40", 66.0)
    assert sent(rig)[-1][:2] == (UP, D("0.34"))
    assert all(not x.get("taker") for x in rig.venue.sent)


def test_exec_base2_be_losscap_composes(rig, b2, monkeypatch):  # noqa: F811
    monkeypatch.setenv(BE.ENV, "ON")
    monkeypatch.setenv(WW.LOSSCAP_ENV, "BREAKEVEN")
    step(rig, "0.30", "0.32", 30.0)
    rig.venue.fill("v2", "0.40")
    step(rig, "0.30", "0.40", 60.0)
    rep, tr = step(rig, "0.30", "0.40", 62.0)
    assert tr["losscap"]["why"] == "NOT_MOVED_AWAY"         # BE price is above the bid already
    assert sent(rig)[-1][:2] == (UP, D("0.34"))


# ---------------------------------------------------------------- adaptive completion override
def test_adaptive_hold_better_overridden(monkeypatch):
    monkeypatch.delenv(BE.ENV, raising=False)
    off = TAC.run(TAC.DOWN_HELD, [], "0.40", "0.43", 0.30, ac_loss_budget_usd=D("0.05"))
    assert off["adaptive_completion"]["action"] == "HOLD"
    monkeypatch.setenv(BE.ENV, "ON")
    on = TAC.run(TAC.DOWN_HELD, [], "0.40", "0.43", 0.30, ac_loss_budget_usd=D("0.05"))
    tr = on["adaptive_completion"]
    assert tr["action"] == "REPRICE" and tr["price"] == "0.42"      # min(0.44, 0.43 - 0.01)
    pl = [o for o in on["orders"] if o.get("op") == "PLACE"]
    assert len(pl) == 1 and D(str(pl[0]["price"])) == D("0.42")


def test_adaptive_be_cancel_first_and_track(monkeypatch):
    monkeypatch.setenv(BE.ENV, "ON")
    out = TAC.run(TAC.DOWN_HELD, [TAC.CORE_LEG], "0.45", "0.47", 0.30, ac_loss_budget_usd=D("0.05"))
    tr = out["adaptive_completion"]
    assert tr["action"] == "CANCEL_TO_REPRICE" and tr["target"] == "0.44"  # bid > cap: rest at cap
    ours = {"id": "a1", "side": "UP", "price": "0.42", "qty": "0.08", "age_s": 1, "reason": AC.AC_REASON}
    out = TAC.run(TAC.DOWN_HELD, [ours], "0.40", "0.44", 0.30, ac_loss_budget_usd=D("0.05"))
    assert out["adaptive_completion"]["why"] == "BE_TRACK"
    out = TAC.run(TAC.DOWN_HELD, [ours], "0.40", "0.43", 0.30, ac_loss_budget_usd=D("0.05"))
    assert out["adaptive_completion"]["why"] == "BE_AT_TARGET"


def test_adaptive_be_respects_admissibility(monkeypatch):
    monkeypatch.setenv(BE.ENV, "ON")
    out = TAC.run(TAC.DOWN_HELD, [], "0.40", "0.43", 0.30, ac_loss_budget_usd=D("0.05"), room="0.00")
    tr = out["adaptive_completion"]
    assert tr["action"] == "HOLD" and tr["be_completion"]["refused"] == "CAMPAIGN_LOSS_ROOM"


# ---------------------------------------------------------------- pure candidate action (integration API)
def test_candidate_action_pure_and_payoff():
    bk = {"bid": "0.30", "ask": "0.40"}
    a, tr = BE.candidate(qty={UP: "0", DN: "0.5"}, cost={UP: "0", DN: "0.32"}, book=bk,
                         t_in_window_s=60, complete_until_s=295, m=D("0"), p_up="0.4")
    assert (a["side"], a["price"], a["qty"], a["post_only"]) == (UP, D("0.36"), D("0.50"), True)
    assert D(a["payoff_after"][UP]) == D(a["payoff_after"][DN]) == D("0")    # pair cost exactly 1.00
    assert a["min_payoff_improvement"] == D("0.32")              # floor -0.32 -> 0.00
    assert a["ev_improvement"] == D("0.02")                      # EV -0.02 -> 0.00 at p_up 0.4
    assert BE.candidate(qty={UP: "0", DN: "0.5"}, cost={UP: "0", DN: "0.32"}, book=bk,
                        t_in_window_s=295, complete_until_s=295)[0] is None
    assert BE.candidate(qty={UP: "0.5", DN: "0.5"}, cost={UP: "0.2", DN: "0.32"}, book=bk,
                        t_in_window_s=60, complete_until_s=295)[0] is None
