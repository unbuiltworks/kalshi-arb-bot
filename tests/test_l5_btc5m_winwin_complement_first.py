"""WIN-WIN COMPLEMENT FIRST (L5_BTC5M_WW_WINWIN_COMPLEMENT, default unset). Offline only; the states are taken
from the venue-settled fills of campaign btc5m-p5g-20261218-0230z with the recorded public quote at that time
(quote cadence ~2 s). This is not replay parity with live execution."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_winwin_seed as WW

U, N = WW.UP, WW.DOWN
SW = WW.WINWIN_COMPLEMENT_ENV
#: the decision-relevant runtime settings of release e71d0ec8 package P5G (no approval / campaign blobs)
LIVE = {
    "L5_BTC5M_ACCUMULATION": "ALL", "L5_BTC5M_AC_LOSS_BUDGET_USD": "0.05", "L5_BTC5M_ADAPTIVE_COMPLETION": "ON",
    "L5_BTC5M_ADAPTIVE_OPEN_SIZE": "ON", "L5_BTC5M_C6_INTEGRATED": "ON",
    "L5_BTC5M_C6_INTEGRATED_PARAMS": '{"rest_scoring": "ON"}', "L5_BTC5M_COMPLETION_BUDGET_PRIORITY": "ON",
    "L5_BTC5M_CYCLE_PROFIT_GUARD": "ON", "L5_BTC5M_CYCLE_PROFIT_GUARD_LATE_S": "150",
    "L5_BTC5M_CYCLE_PROFIT_GUARD_MODE": "LATE", "L5_BTC5M_DYNAMIC_ACCUM": "ON", "L5_BTC5M_DYNAMIC_SIZING": "OFF",
    "L5_BTC5M_EARLY_RECOVERY": "ON", "L5_BTC5M_EXTEND_PROFIT_GUARD": "ON", "L5_BTC5M_LADDER_RUNG_SCALE": "ON",
    "L5_BTC5M_OPEN_QTY": "5", "L5_BTC5M_OPEN_QTY_STRICT": "ON", "L5_BTC5M_OPEN_ROOM_SHRINK": "ON",
    "L5_BTC5M_PROGRESSIVE_OPEN": "1,3", "L5_BTC5M_TAKER_COMPLETION": "NO", "L5_BTC5M_WINWIN_ATOMIC_SET": "OFF",
    "L5_BTC5M_WINWIN_COMPLETION_REPRICE": "OFF", "L5_BTC5M_WINWIN_POSTPAIR_SIZING": "LADDER",
    "L5_BTC5M_WINWIN_SEED": "ON",
    "L5_BTC5M_WINWIN_SEED_PARAMS": '{"max_imbalance_shares": "5", "phased": 2, "two_sided_open": true}',
    "L5_BTC5M_WW_CHEAP_LADDER": "ON", "L5_BTC5M_WW_COMPLETION_PAYOFF": "ACCUMULATION",
    "L5_BTC5M_WW_INVENTORY_PARAMS": '{"risk_budget_usd":"0.05"}', "L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD": "0.40",
    "L5_BTC5M_WW_LOT_COMPLEMENT_CEILING": "0.98",
}
@pytest.fixture(autouse=True)
def _module_state():
    """the module-level opening state is restored, so no other test sees this file's steps"""
    import copy
    saved = {n: copy.deepcopy(getattr(WW, n)) for n in ("SIZE_STATE", "ADAPTIVE_STATE")}
    yield
    for n, v in saved.items():
        getattr(WW, n).clear()
        getattr(WW, n).update(v)


LIM = {"unmatched_usd": D("3"), "window_loss_usd": D("3"), "side_usd": D("4"), "exposure_usd": D("7.50")}


def _state(fills):
    qty, cost = {U: D(0), N: D(0)}, {U: D(0), N: D(0)}
    out = []
    for s, q, p in fills:
        q, p = D(q), D(p)
        qty[s] += q
        cost[s] += q * p
        out.append((s, q, q * p))
    return qty, cost, out


#: (fills, UP bid, UP ask, t, own resting) per state
S0230 = ([(N, "1", "0.64"), (U, "1", "0.38"), (U, "0.6", "0.19"), (N, "0.3", "0.76")], "0.22", "0.23", 46,
         [(U, D("0.6"), D("0.14"))])
#: 0240 after the free tail adds: both outcomes already >= 0
S0240 = ([(N, "1", "0.42"), (U, "1", "0.35"), (U, "0.3", "0.34"), (N, "0.3", "0.66"), (U, "0.38", "0.16"),
          (U, "0.38", "0.11")], "0.09", "0.10", 104, [])
#: 0255 after the first DOWN add: UP ask 0.62 > p* 0.61 (complement unaffordable)
S0255 = ([(U, "1", "0.24"), (N, "1", "0.79"), (N, "0.6", "0.34")], "0.60", "0.62", 199.6, [])
#: 0255 one-way collapse in progress: UP ask 0.74 > p* 0.66 after the second add
S0255b = ([(U, "1", "0.24"), (N, "1", "0.79"), (N, "0.6", "0.34"), (N, "0.6", "0.29")], "0.73", "0.74", 200.3, [])
#: 0240 opening: one-sided, the light side holds nothing (opening recovery decides, not this rule)
S0240o = ([(N, "1", "0.42")], "0.56", "0.57", 40, [])
#: 0255 after the crossed recovery: balanced pair at -0.03 (no light side)
S0255p = ([(U, "1", "0.24"), (N, "1", "0.79")], "0.30", "0.31", 60, [])


def _run(monkeypatch, st, on, lim=LIM, cap_usd=None):
    for k, v in LIVE.items():
        monkeypatch.setenv(k, v)
    if on:
        monkeypatch.setenv(SW, "ON")
    else:
        monkeypatch.delenv(SW, raising=False)
    WW.adaptive_reset()
    fills, bid, ask, t, own = st
    qty, cost, fl = _state(fills)
    out, tr = DI.engine(qty=qty, cost=cost, pending=[], fills=fl, book={"bid": D(bid), "ask": D(ask)},
                        t_in_window_s=t, cfg=WW.config(), dcfg=DI.engine_config(), limits=lim, own=own,
                        cap_usd=cap_usd)
    return out, tr, qty, cost


def test_default_off_exact_value(monkeypatch):
    monkeypatch.delenv(SW, raising=False)
    assert not WW.winwin_complement_on()
    for v in ("", "on", "1", "TRUE", "ON2"):
        monkeypatch.setenv(SW, v)
        assert not WW.winwin_complement_on()
    monkeypatch.setenv(SW, "ON")
    assert WW.winwin_complement_on()


def test_0230_complement_first_with_switch_on(monkeypatch):
    off, _, qty, cost = _run(monkeypatch, S0230, False)
    assert [(o["side"], o["qty"], o["price"]) for o in off] == [(N, D("0.30"), D("0.60"))]
    on, tr, qty, cost = _run(monkeypatch, S0230, True)
    assert [(o["side"], o["qty"], o["price"], o["kind"]) for o in on] == [(N, D("0.30"), D("0.77"), "COMPLEMENT")]
    assert all(o["side"] != U for o in on)                    # no add to the overweight side this step
    ww = tr["completion_payoff"]
    assert ww["class"] == "WINWIN" and ww["winwin_complement"]["why"] == "ENGAGED"
    assert D(ww["winwin_complement"]["pstar"]) >= D("0.78")   # the ask is inside p*
    tot = cost[U] + cost[N] + D("0.30") * D("0.77")
    assert qty[U] - tot >= 0 and qty[N] + D("0.30") - tot >= 0   # both settlement outcomes >= 0 if filled
    assert tr["rest_scoring"][U]["decision"] == "CANCEL_NO_CANDIDATE"   # the resting heavy-side rung goes


@pytest.mark.parametrize("st", [S0240, S0255, S0255b, S0240o, S0255p], ids=["0240_both_pos", "0255_ask_gt_pstar",
                                                                          "0255_collapse", "0240_opening",
                                                                          "0255_balanced"])
def test_states_not_engaging_are_byte_identical(monkeypatch, st):
    off, troff, _, _ = _run(monkeypatch, st, False)
    on, tron, _, _ = _run(monkeypatch, st, True)
    assert json.dumps(off, default=str, sort_keys=True) == json.dumps(on, default=str, sort_keys=True)
    assert json.dumps(troff, default=str, sort_keys=True) == json.dumps(tron, default=str, sort_keys=True)


def test_cap_unit():
    qty, cost = {U: D("1.6"), N: D("1.3")}, {U: D("0.494"), N: D("0.868")}
    c, tr = WW.winwin_complement_cap(side=N, qty=qty, cost=cost, g=D("0.3"), fee=D(0), ask=D("0.78"))
    assert c == D("0.79") and tr["why"] == "ENGAGED"
    c, tr = WW.winwin_complement_cap(side=N, qty=qty, cost=cost, g=D("0.3"), fee=D(0), ask=D("0.80"))
    assert c is None and tr["why"] == "ASK_ABOVE_PSTAR"
    c, _ = WW.winwin_complement_cap(side=N, qty=qty, cost=cost, g=D("0.3"), fee=D("0.02"), ask=D("0.78"))
    assert c is None                                           # the fee is counted: 0.78 + 0.02 > p*
    c, _ = WW.winwin_complement_cap(side=N, qty=qty, cost=cost, g=D("0.3"), fee=D(0), ask=D("0.78"),
                                    locked=D("0.05"))
    assert c is None                                           # a locked high water is never surrendered
    assert WW.winwin_complement_cap(side=N, qty={U: D("2"), N: D("1.6")}, cost={U: D("0.6"), N: D("0.9")},
                                    g=D("0.4"), fee=D(0), ask=D("0.10"))[0] is None   # both outcomes >= 0


def test_limits_still_bind(monkeypatch):
    #: side cap below what the complement needs: nothing that breaches is placed
    tight = dict(LIM, side_usd=D("1.00"))
    on, tr, qty, cost = _run(monkeypatch, S0230, True, lim=tight)
    for o in on:
        allo = [(x["side"], x["qty"], x["price"], D(0)) for x in on]
        assert WW.subset_risk(qty, cost, allo, tight)["ok"]
    assert not any(o["side"] == N and o["price"] == D("0.77") and o["qty"] == D("0.30") for o in on)
    assert on == [] or all(o["qty"] < D("0.30") for o in on)
    #: exposure cap room
    on, tr, _, _ = _run(monkeypatch, S0230, True, cap_usd=D("1.40"))
    assert not any(o["side"] == N and o["price"] == D("0.77") for o in on)
