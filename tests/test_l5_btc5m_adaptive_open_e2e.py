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
    monkeypatch.delenv(WW.ADAPTIVE_OPEN_ENV, raising=False)              # the test's premise: flag OFF
    sim = _run(tmp_path, monkeypatch, {WW.OPEN_QTY_STRICT_ENV: "ON"})
    assert sim.venue.sent == []


# ------------------------------------------------------------------ full lifecycle (flag on)
import math  # noqa: E402

LIM_GROSS, LIM_SIDE, LIM_LOSS = D("7.50"), D("4"), D("3")


def lifecycle(swing):
    """0.74 (adaptive 4.34 opening) -> 0.82 (DOWN leg fills) -> 0.60 (UP leg fills: paired, expansion
    quoted) -> oscillation of amplitude `swing` around 0.50 (expansion legs / complements / completion)."""
    def path(t):
        if t < 15:
            mid = D("0.74")
        elif t < 40:
            mid = D("0.82")
        elif t < 70:
            mid = D("0.60")
        else:
            mid = D("0.50") + D(str(round(swing * math.sin((t - 70) / 20.0), 2)))
        return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}
    return path


def adaptive_traces(sim):
    out = []
    for e in sim.steps():
        a = e.get("size_aware") or (e.get("winwin_set") or {}).get("size_aware")
        if a:
            out.append((e["t_in_window_s"], a.get("adaptive"), a.get("accum_lot")))
    return out


def assert_bounded(sim, vmin=D("0.01")):
    for s in sim.venue.sent:
        x = D(str(s["qty"]))
        assert x >= vmin and x % D("0.01") == 0, s
        assert s["post_only"] is True
    inv = sim.ex.inventory(E.M0)
    cu, cd = D(str(inv["UP"]["cost"])), D(str(inv["DOWN"]["cost"]))
    assert cu + cd <= LIM_GROSS and max(cu, cd) <= LIM_SIDE
    assert E.worst_loss(inv) <= LIM_LOSS
    return inv


def test_lifecycle_open_pair_expand_strand_and_residual(tmp_path, monkeypatch):
    sim = _run(tmp_path, monkeypatch, ENV, path=lifecycle(0.12))
    pl = E.placed(sim)
    kinds = [(p["kind"], p["side"], p["qty"]) for p in pl]
    assert kinds[:2] == [("OPEN_2S", "UP", D("4.34")), ("OPEN_2S", "DOWN", D("4.34"))]
    assert ("COMPLEMENT", "UP", D("4.34")) in kinds                    # stranded opening leg completed
    tr = adaptive_traces(sim)
    exp = [a for _, a, _ in tr if a and isinstance(a.get("expand"), dict)]
    assert exp and exp[0]["expand"] == {"UP": "0.66", "DOWN": "0.66"}     # remainder toward 5 only
    #: the expansion actually sent is clipped by the existing whole-set limits (largest admissible)
    ex = [p for p in pl if p["kind"] == "ACCUM_2S"]
    assert ex and all(p["qty"] <= D("0.66") for p in ex)
    #: accumulation lot scales from the five-contract target (0.5 x 5), not from 4.34 (2.17)
    assert {lot for _, _, lot in tr} == {"2.50"}
    #: a one-sided fill of the expansion latches expansion off for the window
    assert any(a and a.get("expand") == "STOPPED_AFTER_STRAND" for _, a, _ in tr)
    inv = assert_bounded(sim)
    #: window end: the unpaired expansion fill remains as residual (no forced loss-making completion)
    assert D(str(inv["UP"]["qty"])) - D(str(inv["DOWN"]["qty"])) == D("0.35")
    assert D(str(inv["UP"]["qty"])) <= D("5") and D(str(inv["DOWN"]["qty"])) <= D("5")


def test_lifecycle_reversal_completes_the_residual(tmp_path, monkeypatch):
    sim = _run(tmp_path, monkeypatch, ENV, path=lifecycle(0.22))
    kinds = [p["kind"] for p in E.placed(sim)]
    assert "COMPLETE" in kinds or kinds.count("COMPLEMENT") >= 2
    inv = assert_bounded(sim)
    up, dn = D(str(inv["UP"]["qty"])), D(str(inv["DOWN"]["qty"]))
    assert up == dn > D("4.34")                                       # balanced above the opening
    assert D(str(inv["UP"]["cost"])) / up + D(str(inv["DOWN"]["cost"])) / dn < D("1")


def test_lifecycle_partial_fills_and_cheap_ladder_stay_on_grid_and_bounded(tmp_path, monkeypatch):
    WW.adaptive_reset()
    WW.set_size_arm(None)
    sim = E.PartialSim(tmp_path, monkeypatch, lifecycle(0.22),
                       extra_env={**ENV, WW.CHEAP_LADDER_ENV: "ON"})
    sim.session.run()
    pl = E.placed(sim)
    assert pl and pl[0]["qty"] < D("5")
    assert_bounded(sim)


# ------------------------------------------------------------------ venue minimum wiring
def _with_min(minq, path=flat_073):
    def p(t):
        return {**path(t), "min_trade_qty": minq}
    return p


def test_book_min_trade_qty_reaches_the_proposer_and_refuses_below_it(tmp_path, monkeypatch):
    """runner.step_book carries min_trade_qty -> executor._step_book -> WW.propose_set(book=...)."""
    sim = _run(tmp_path, monkeypatch, ENV, path=_with_min(D("4.50")))
    assert sim.venue.sent == []                                       # 4.34 < venue minimum 4.50


def test_book_min_trade_qty_at_the_chosen_quantity_admits_it(tmp_path, monkeypatch):
    sim = _run(tmp_path, monkeypatch, ENV, path=_with_min(D("4.34")))
    assert [D(str(s["qty"])) for s in sim.venue.sent[:2]] == [D("4.34"), D("4.34")]
    assert_bounded(sim, vmin=D("4.34"))


def test_flag_off_ignores_book_min_trade_qty(tmp_path, monkeypatch):
    sim = _run(tmp_path, monkeypatch, {}, path=_with_min(D("4.50"), E.oscillating))
    first = sim.venue.sent[:2]
    assert sorted(D(str(s["qty"])) for s in first) == [D("5.00"), D("5.00")]
