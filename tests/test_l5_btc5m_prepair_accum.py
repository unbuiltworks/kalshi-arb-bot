"""Simulated venue only. No reward or counterfactual fill credit."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as W
from tests import test_l5_btc5m_integrated_accumulation as A
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401
from tests.test_l5_btc5m_pairfirst import CFG, LIM

ENV = dict(A.INTEGRATED, L5_BTC5M_WW_PREPAIR_ACCUM="ON",
           L5_BTC5M_WW_OPEN_TAKER_RECOVERY="OFF", L5_BTC5M_DYNAMIC_INVENTORY_PARAMS='{"speculative":"ON"}')


def inputs(mp, side="UP"):
    for key, val in ENV.items():
        mp.setenv(key, val)
    light = "DOWN" if side == "UP" else "UP"
    book = dict(bid=".25" if side == "UP" else ".74",
                ask=".26" if side == "UP" else ".75",
                age_s="0.1", bid_shares="10", ask_shares="10")
    state = dict(qty={side:D(".50"), light:D(0)}, cost={side:D(".245"), light:D(0)},
                 fills=[(side,D(".50"),D(".245"))], pending=[], own=[], book=book,
                 cfg=CFG, limits=LIM, cap_usd=D("2"))
    want, _ = W.propose_set(**state, t_in_window_s=40)
    return dict(state, want=want, t=40)


@pytest.mark.parametrize("side", ["UP", "DOWN"])
def test_discounted_maker_preserves_complement(monkeypatch, side):
    state = inputs(monkeypatch, side)
    add, why = W.prepair_add(**state)
    assert add, why
    assert add["side"] == side and add["post_only"] is True
    assert add["price"] == D(".19") and add["qty"] == D(".12")
    assert state["want"][0]["side"] != side
    assert state["want"][0]["qty"] == D(".50")


def test_decline_without_reversal_has_cumulative_limit(monkeypatch):
    s = inputs(monkeypatch)
    for price in [".25",".20",".15",".10",".05"]:
        s["book"].update(bid=price, ask=str(D(price)+D(".01")))
        s["want"][0]["qty"] = s["qty"]["UP"]
        add, why = W.prepair_add(**s)
        if not add:
            assert why == "BUDGET_EXHAUSTED"
            break
        n = add["qty"]
        c = n * add["price"]
        s["fills"].append(("UP", n, c))
        s["cost"]["UP"] += c
        s["qty"]["UP"] += n
    assert len(s["fills"]) >= 3
    assert D(".245") < s["cost"]["UP"] <= D(".285")


@pytest.mark.parametrize("case", ["off","stale","depth","late","budget","pending",
                                  "cap","inconsistent","risk","missing","duplicate"])
def test_refusals(monkeypatch, case):
    s = inputs(monkeypatch)
    if case == "off":
        monkeypatch.setenv(W.PREPAIR_ACCUM_ENV, "on")
    elif case == "stale":
        s["book"]["age_s"] = "999"
    elif case == "depth":
        s["book"]["bid_shares"] = "0"
    elif case == "late":
        s["t"] = 290
    elif case == "budget":
        monkeypatch.setenv(W.OPEN_WORSTCASE_ENV, "0.20")
    elif case == "pending":
        s["pending"] = [("UP",D(".01"),D(".2"),D(0))]
    elif case == "cap":
        s["cap_usd"] = D(".25")
    elif case == "inconsistent":
        s["fills"] = []
    elif case == "risk":
        s["limits"] = dict(LIM, unmatched_usd=D(".25"))
    elif case == "missing":
        s["want"] = []
    elif case == "duplicate":
        s["own"] = [("UP",D(".01"),D(".19"))]*2
    assert W.prepair_add(**s)[0] is None


ROWS = [(0., ".50", ".51"), (12., ".25", ".26"), (35., ".16", ".17")]


@pytest.mark.parametrize("reverse", [True, False])
def test_executor_path(tmp_path, monkeypatch, reverse):
    rows = ROWS + ([(65., ".55", ".56"), (95., ".70", ".71")] if reverse else
                   [(65., ".08", ".09"), (95., ".02", ".03")])
    sim = IP.prod_run(tmp_path, monkeypatch, rows, ENV, setup=A.recorder)
    IP.invariants(sim, takers=0)
    assert any(r["inv"]["UP"]["qty"] > D(".5") and r["inv"]["DOWN"]["qty"] == 0
               for r in sim.trace)
    assert any((s.get("winwin_set") or {}).get("prepair", {}).get("admitted")
               for s in IP.steps(sim))
    end = sim.trace[-1]
    if reverse:
        assert end["vq"]["DOWN"] == end["vq"]["UP"] == D(".62")
        assert min(end["pay"].values()) > 0
    else:
        assert end["vq"]["DOWN"] == 0
        assert end["vc"]["UP"] <= D(".225") + D(".04")


@pytest.mark.parametrize("override", [
    {"L5_BTC5M_WW_PREPAIR_ACCUM": "OFF"},
    {"L5_BTC5M_DYNAMIC_INVENTORY_PARAMS": '{"speculative":"OFF"}'},
    {"L5_BTC5M_WW_OPEN_TAKER_RECOVERY": "ON"},
    {"L5_BTC5M_WW_OPEN_WORSTCASE_USD": "0.225"},
])
def test_existing_permissions(tmp_path, monkeypatch, override):
    sim = IP.prod_run(tmp_path, monkeypatch, ROWS, dict(ENV, **override), setup=A.recorder)
    assert all(r["inv"]["UP"]["qty"] <= D(".5") for r in sim.trace
               if r["inv"]["DOWN"]["qty"] == 0)


@pytest.mark.parametrize("window, winner", list(zip(
    ("1500", "1505", "1510", "1515", "1520", "1525"),
    ("UP", "DOWN", "DOWN", "UP", "DOWN", "UP"))))
def test_recorded_openings(tmp_path, monkeypatch, window, winner):
    from pathlib import Path
    from tests import test_l5_btc5m_queue_harness as H
    depth = Path(__file__).parent / "fixtures/l5_campaign_f_20261220_depth.json"
    monkeypatch.setattr(H, "SRC", str(depth))
    for flag in ("OFF", "ON"):
        with monkeypatch.context() as m:
            m.setitem(H.ARMS, flag, dict(ENV, **{W.PREPAIR_ACCUM_ENV: flag}))
            sim = H.run(tmp_path, m, window, flag, None)
            IP.invariants(sim, takers=0)
            tr = [(s.get("winwin_set") or {}).get("prepair") for s in IP.steps(sim)]
            print("F_RESULT", window, flag, sim.trace[-1]["pay"][winner],
                  sum(bool(x and x["admitted"]) for x in tr))
            assert all(x["post_only"] for x in sim.venue.sent)
            if flag == "OFF":
                assert not any(tr)


@pytest.mark.parametrize("lag", [0, 3])
def test_partial_then_cancel_race(tmp_path, monkeypatch, lag):
    rows = ROWS[:2] + [(30., ".23", ".24"), (60., ".07", ".08")]
    sim = IP.prod_run(tmp_path, monkeypatch, rows, ENV, cancel_lag=lag,
                      setup=lambda s: A.recorder(s, partial=(22., "UP", ".02"),
                                                 race_after=28., stale=(80., 95.)))
    if lag:
        control = IP.prod_run(tmp_path, monkeypatch, rows,
                              dict(ENV, L5_BTC5M_WW_PREPAIR_ACCUM="OFF"),
                              cancel_lag=lag, setup=A.recorder)
        for item in (control, sim):
            before = len(item.venue.sent)
            for _ in range(lag):
                if not item.ex.live_orders():
                    break
                assert all(r["cancel_requested"] for r in item.ex.live_orders().values())
                item.ex.poll()
            assert not item.ex.live_orders() and len(item.venue.sent) == before
            # Synthetic DOWN resolution only after every cancel is terminal.
            assert item.ex.settle(IP.F.M0, False)["provisional"] is False
            assert item.ex.sync_reservation()["ok"]
    IP.invariants(sim, takers=0)
    assert sim.partial and sim.race and not sim.stale_sends
    assert sim.race[0][2] == "UP"
    assert not sim.open_dupes and not sim.resv_short
    assert sim.trace[-1]["vc"]["UP"] <= D(".265")
