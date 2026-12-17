"""ADAPTIVE OPENING SIZE through the production runner + controller + EXECUTOR (simulated venue, offline).

The quantity the proposer chooses must reach the venue exactly (the executor refuses, never rounds:
src/l5_btc5m_execution.py MIN_QTY / `_order_fault` QTY_BELOW_MIN / QTY_OFF_GRID). Nothing here is venue
evidence."""
from __future__ import annotations

from decimal import Decimal as D

from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_stage5_scaled_e2e as E


def flat_073(t):
    return {"bid": D("0.73"), "ask": D("0.75"), "age_s": 0.1}


ENV = {WW.OPEN_QTY_STRICT_ENV: "ON", WW.ADAPTIVE_OPEN_ENV: "ON"}


def _run(tmp_path, monkeypatch, env, path=flat_073):
    WW.adaptive_reset()
    WW.set_size_arm(None)
    sim = E.Sim(tmp_path, monkeypatch, path, extra_env=env)
    sim.session.run()
    return sim


def test_submitted_quantity_equals_the_chosen_adaptive_quantity(tmp_path, monkeypatch):
    sim = _run(tmp_path, monkeypatch, ENV)
    pl = E.placed(sim)
    assert pl, E.refusals(sim)
    first = [p for p in pl if p["t"] == pl[0]["t"]]
    assert {p["kind"] for p in first} == {"OPEN_2S"} and len(first) == 2
    q = {p["qty"] for p in first}
    assert len(q) == 1
    q = q.pop()
    assert D("0.01") <= q < D("5") and q % D("0.01") == 0
    #: what the venue received is exactly the chosen quantity: no rounding in the executor path
    sent_open = sim.venue.sent[:2]
    assert sorted(D(str(s["qty"])) for s in sent_open) == [q, q]
    assert all(s["post_only"] is True for s in sim.venue.sent)
    for s in sim.venue.sent:
        x = D(str(s["qty"]))
        assert x >= D("0.01") and x % D("0.01") == 0
    inv = sim.ex.inventory(E.M0)
    assert E.worst_loss(inv) <= D("3")
    assert D(str(inv["UP"]["cost"])) + D(str(inv["DOWN"]["cost"])) <= D("7.50")


def test_flag_off_same_path_sends_nothing(tmp_path, monkeypatch):
    sim = _run(tmp_path, monkeypatch, {WW.OPEN_QTY_STRICT_ENV: "ON"})
    assert sim.venue.sent == []
