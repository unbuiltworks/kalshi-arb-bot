"""RETENTION AFTER A NON-PROFITABLE OPENING
(L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD; default unset = unchanged).

The fills below are the live 2026-12-16 sequences (prices and sizes only).
Offline arithmetic on the admission rule; not evidence of profit.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_winwin_seed as WW

UP, DOWN = "UP", "DOWN"
ENV = WW.LOSS_OPEN_RETAIN_ENV
CFG = dict(WW.DEFAULTS)
DCFG = dict(DI.DEFAULTS)


def inv(*fills):
    q = {UP: D(0), DOWN: D(0)}
    c = {UP: D(0), DOWN: D(0)}
    fl = []
    for s, n, px, fee in fills:
        n, cost = D(n), D(n) * D(px) + D(fee)
        q[s] += n
        c[s] += cost
        fl.append((s, n, cost))
    return q, c, fl


def o(side, q, px):
    return (side, D(q), D(px), D(0))


#: 05:25Z opening: DOWN 0.5 @ 0.39 maker, UP 0.5 @ 0.65 taker, fee 0.01
OPEN_0525 = ((DOWN, "0.5", "0.39", "0"), (UP, "0.5", "0.65", "0.01"))
SET_0525 = [o(UP, "0.5", "0.61"), o(DOWN, "0.5", "0.28")]


def both(q, c, fl, pend):
    a = WW.set_reserve_ok(qty=q, cost=c, pending=pend, fills=fl, cfg=CFG)
    b = DI.retention(q, c, pend, fl, DCFG)
    assert a == b["ok"]
    return a, b


def test_unset_is_unchanged_not_protected(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    q, c, fl = inv(*OPEN_0525)
    assert WW.high_water(fl) == D("-0.03")
    ok, d = both(q, c, fl, SET_0525)
    assert ok is True and d["why"] == "NOT_PROTECTED"


@pytest.mark.parametrize("budget", ["0", "0.03", "0.05", "0.10"])
def test_0525_full_set_refused(monkeypatch, budget):
    monkeypatch.setenv(ENV, budget)
    q, c, fl = inv(*OPEN_0525)
    ok, d = both(q, c, fl, SET_0525)
    assert ok is False and d["mode"] == "LOSS_OPEN_BUDGET"
    assert D(d["required"]) == D("-0.03") - D(budget)
    assert D(d["worst_reserved"]) == D("-0.03") - D("0.305")


def test_small_clip_inside_budget_admitted(monkeypatch):
    monkeypatch.setenv(ENV, "0.05")
    q, c, fl = inv(*OPEN_0525)
    assert both(q, c, fl, [o(DOWN, "0.12", "0.28")])[0] is True     # 0.0336
    assert both(q, c, fl, [o(UP, "0.12", "0.61")])[0] is False      # 0.0732
    #: both legs of a small set are each counted at their worst
    assert both(q, c, fl, [o(UP, "0.12", "0.30"),
                           o(DOWN, "0.12", "0.28")])[0] is True


def test_budget_spent_once_not_regranted_after_adverse_fill(monkeypatch):
    monkeypatch.setenv(ENV, "0.05")
    q, c, fl = inv(*OPEN_0525, (UP, "0.12", "0.40", "0"))   # used 0.048
    assert WW.high_water(fl) == D("-0.03")
    assert both(q, c, fl, [o(UP, "0.12", "0.20")])[0] is False
    #: 06:15Z: a second and third 0.5 UP lot after the opening
    q, c, fl = inv((DOWN, "0.5", "0.69", "0"), (UP, "0.5", "0.35", "0.01"),
                   (UP, "0.5", "0.31", "0"))
    assert both(q, c, fl, [o(UP, "0.5", "0.22")])[0] is False


def test_profitable_complement_stays_admissible_below_floor(monkeypatch):
    monkeypatch.setenv(ENV, "0.05")
    q, c, fl = inv(*OPEN_0525, (UP, "0.5", "0.61", "0"))    # live imbalance
    assert both(q, c, fl, [o(DOWN, "0.5", "0.30")])[0] is True
    assert both(q, c, fl, [o(UP, "0.12", "0.49")])[0] is False    # the EXTEND


def test_profitable_opening_keeps_existing_rule(monkeypatch):
    q, c, fl = inv((DOWN, "0.5", "0.63", "0"), (UP, "0.5", "0.26", "0"))
    pend = [o(UP, "0.12", "0.20")]
    monkeypatch.delenv(ENV, raising=False)
    a = both(q, c, fl, pend)
    monkeypatch.setenv(ENV, "0")
    assert both(q, c, fl, pend) == a and a[1]["mode"] == DI.STRICT


def test_one_sided_inventory_not_affected(monkeypatch):
    monkeypatch.setenv(ENV, "0")
    q, c, fl = inv((DOWN, "0.5", "0.48", "0"))
    ok, d = both(q, c, fl, [o(UP, "0.5", "0.62")])
    assert ok is True and d["why"] == "NOT_PROTECTED"


@pytest.mark.parametrize("raw,want", [("", None), ("0.05", D("0.05")),
                                      ("abc", D(0)), ("0.41", D(0)),
                                      ("-0.01", D(0)), ("0.055", D(0))])
def test_budget_parse_fails_closed(raw, want):
    assert WW.loss_open_retain_budget({ENV: raw}) == want


def _engine(monkeypatch, budget):
    """the live proposer chain (C6 engine over propose_set) at the 05:25Z
    decision: 25.7 s, UP 0.66 / 0.67, opening pair just completed."""
    monkeypatch.setenv("L5_BTC5M_WINWIN_SEED", "ON")
    monkeypatch.setenv("L5_BTC5M_WINWIN_SEED_PARAMS",
                       '{"phased": 2, "two_sided_open": true}')
    monkeypatch.setenv("L5_BTC5M_C6_INTEGRATED", "ON")
    monkeypatch.setenv("L5_BTC5M_C6_INTEGRATED_PARAMS",
                       '{"rest_scoring": "ON"}')
    monkeypatch.setenv("L5_BTC5M_WINWIN_POSTPAIR_SIZING", "LADDER")
    monkeypatch.setenv("L5_BTC5M_WW_COMPLETION_PAYOFF", "ON")
    if budget is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, budget)
    cfg, dcfg = WW.config(), DI.engine_config()
    assert cfg != WW.INVALID and dcfg != DI.INVALID
    q, c, fl = inv(*OPEN_0525)
    lims = {"unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"),
            "side_usd": D("1.20"), "exposure_usd": D("2.00")}
    book = {"bid": "0.66", "ask": "0.67", "bid_shares": "100",
            "ask_shares": "100"}
    return DI.engine(qty=q, cost=c, pending=[], fills=fl, book=book,
                     t_in_window_s=D("25.7"), cfg=cfg, dcfg=dcfg,
                     limits=lims, own=[], cap_usd=D("2.00"))[0]


def test_engine_reproduces_0525_set_and_refuses_it_under_the_rule(
        monkeypatch):
    live = _engine(monkeypatch, None)
    assert sorted((x["side"], str(x["price"]), str(x["qty"]))
                  for x in live) == [("DOWN", "0.28", "0.50"),
                                     ("UP", "0.61", "0.50")]
    for b in ("0", "0.05"):
        got = _engine(monkeypatch, b)
        worst = sum((D(str(x["qty"])) * D(str(x["price"])) for x in got
                     if x["side"] == "UP"), D(0))
        assert worst <= D(b), got
        assert not any(D(str(x["qty"])) >= D("0.5") for x in got)
