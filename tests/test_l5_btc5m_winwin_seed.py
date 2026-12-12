"""BTC5m two-sided Win-Win seed + protected accumulation (L5_BTC5M_WINWIN_SEED, default OFF).

Pure: the #251 deterministic regressions (53/43 seed -> $4 floor; +40 DOWN @10c -> $0; +40 UP @20c -> $32), no
reversal, missing seed leg, unequal quantities, fees, concurrent reservations, caps, asymmetric open, ladder of
repeated accumulation through reversals, one-directional window, partial fills, failed pairing, insufficient
liquidity, and the ANY-SUBSET floor bound as a property test over random order sets, random fill subsets and
partial quantities (one-sided, adverse, interleaved, late-after-cancel sequences).
Executor: flag-OFF parity, core PLACEs suppressed, one post-only order through `_place`, restart without
duplicates, stale inventory fails closed (own cancel still runs), late fill after cancel booked once, cap refusal.
Everything here is synthetic; nothing is evidence of profitability.
"""
from __future__ import annotations

import json
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    MARKET, armed, clean_env, place, rig, scripted)
from tests.test_l5_btc5m_profit_lock import _fresh_rig, _norm

Z = D(0)
UP, DN = "UP", "DOWN"


def inv(*fills, fee_ps=Z):
    qty = {UP: Z, DN: Z}; cost = {UP: Z, DN: Z}; fl = []
    for s, q, px in fills:
        q, px = D(str(q)), D(str(px))
        c = q * px + q * fee_ps
        qty[s] += q; cost[s] += c; fl.append((s, q, c))
    return qty, cost, fl


def cfg(**kw):
    c = dict(WW.DEFAULTS)
    for k, v in kw.items():
        c[k] = v if k == "mode" else D(str(v))
    return c


BOOK = {"bid": "0.53", "ask": "0.57"}       # UP bid 0.53, DOWN bid 0.43


# ------------------------------------------------------------------ #251 regressions
def test_regression_53_43_seed_then_adds():
    q, c, _ = inv((UP, 100, "0.53"), (DN, 100, "0.43"))
    assert WW.floor(q, c) == D("4")
    q, c, _ = inv((UP, 100, "0.53"), (DN, 100, "0.43"), (DN, 40, "0.10"))
    assert WW.floor(q, c) == Z
    q, c, _ = inv((UP, 100, "0.53"), (DN, 100, "0.43"), (DN, 40, "0.10"), (UP, 40, "0.20"))
    assert WW.floor(q, c) == D("32")
    assert WW.payoffs(q, c) == {UP: D("32"), DN: D("32")}


def test_regression_modes_on_the_40_down_add():
    q, c, fl = inv((UP, 100, "0.53"), (DN, 100, "0.43"))
    res = WW.reserved(q, c, [])
    # FLOOR0 admits exactly the 40 @ 0.10 (floor -> 0), PCT 0.5 admits 20, PCT 1.0 admits none
    assert WW.max_qty(DN, D("0.10"), Z, res, WW.threshold(cfg(mode="FLOOR0"), WW.high_water(fl))) == D("40")
    assert WW.max_qty(DN, D("0.10"), Z, res, WW.threshold(cfg(mode="PCT", retain_frac="0.5"), D(4))) == D("20")
    assert WW.max_qty(DN, D("0.10"), Z, res, WW.threshold(cfg(mode="PCT", retain_frac="1"), D(4))) == Z
    assert WW.max_qty(DN, D("0.10"), Z, res, WW.threshold(cfg(mode="DOWNSIDE", downside_usd="1"), None)) == D("50")


def test_fees_lower_the_floor_and_the_admissible_size():
    q, c, _ = inv((UP, 100, "0.53"), (DN, 100, "0.43"), fee_ps=D("0.01"))
    assert WW.floor(q, c) == D("2")
    res = WW.reserved(q, c, [])
    assert WW.max_qty(DN, D("0.10"), D("0.01"), res, Z) == D("18.18")


def test_no_reversal_no_add():
    q, c, fl = inv((UP, 1, "0.53"), (DN, 1, "0.43"))
    o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book={"bid": "0.60", "ask": "0.62"},
                       t_in_window_s=120, cfg=cfg(mode="FLOOR0"))
    assert o is None and tr["why"] == "NO_OPPORTUNITY"


def test_one_directional_window_keeps_floor():
    q, c, fl = inv((UP, 1, "0.53"), (DN, 1, "0.43"))
    for bid in ("0.70", "0.80", "0.90", "0.97"):        # UP runs away; DOWN only gets cheaper
        o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book={"bid": bid, "ask": str(D(bid) + D("0.02"))},
                           t_in_window_s=150, cfg=cfg(mode="FLOOR0", add_qty="5"))
        if o is not None:
            assert o["side"] == DN and o["post_only"] is True
            after = WW.reserved(q, c, [(o["side"], o["qty"], o["price"], Z)])
            assert min(after.values()) >= Z


def test_seed_asymmetric_open_and_missing_leg():
    q, c, fl = inv()
    book = {"bid": "0.78", "ask": "0.80"}                # 80/20 split: no 50/50 requirement
    o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book=book, t_in_window_s=5, cfg=cfg())
    assert tr["snapshot"]["state"] == WW.SEEDING and o["side"] == DN and o["kind"] == "SEED"
    assert o["price"] == D("0.14")                       # 0.20 - 6 ticks below the prevailing bid
    q, c, fl = inv((DN, 1, "0.14"))                     # leg 1 filled; leg 2 capped so the pair <= 0.98
    o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book=book, t_in_window_s=20, cfg=cfg())
    assert tr["snapshot"]["state"] == WW.SEED_PARTIAL and o["side"] == UP and o["price"] == D("0.72")
    # missing leg after the seed window: only a discounted completion
    o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book=book, t_in_window_s=200, cfg=cfg())
    assert o is None and tr["why"] == "NO_DISCOUNTED_COMPLETION"
    o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book={"bid": "0.60", "ask": "0.62"},
                       t_in_window_s=200, cfg=cfg())
    assert o["side"] == UP and o["kind"] == "COMPLETE" and o["price"] == D("0.60")


def test_failed_initial_pairing_and_late():
    q, c, fl = inv()
    o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book=BOOK, t_in_window_s=120, cfg=cfg())
    assert o is None and tr["snapshot"]["state"] == WW.SEED_FAILED
    o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book=BOOK, t_in_window_s=290, cfg=cfg())
    assert o is None and tr["why"] == WW.LATE


def test_unequal_quantities_payoff_vector():
    q, c, fl = inv((UP, 3, "0.40"), (DN, 1, "0.30"))
    assert WW.payoffs(q, c) == {UP: D("1.50"), DN: D("-0.50")} and WW.floor(q, c) == D("-0.50")
    o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book=BOOK, t_in_window_s=150, cfg=cfg())
    assert tr["snapshot"]["state"] == WW.SEED_PARTIAL


def test_concurrent_reservations_consume_budget():
    q, c, fl = inv((UP, 100, "0.53"), (DN, 100, "0.43"))
    pend = [(DN, D("20"), D("0.10"), Z)]                 # already resting / just submitted
    res = WW.reserved(q, c, pend)
    assert res == {UP: D("2"), DN: D("4")}
    assert WW.max_qty(DN, D("0.10"), Z, res, Z) == D("20")   # only the other 20 remain


def test_cap_enforcement():
    q, c, fl = inv((UP, 1, "0.53"), (DN, 1, "0.43"))
    o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book={"bid": "0.80", "ask": "0.82"},
                       t_in_window_s=150, cfg=cfg(mode="DOWNSIDE", downside_usd="2", add_qty="5"),
                       cap_usd=D("1.00"))
    assert o is not None and o["qty"] * o["price"] <= D("1.00") - D("0.96") + D("0.0001")
    o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book={"bid": "0.80", "ask": "0.82"},
                       t_in_window_s=150, cfg=cfg(mode="DOWNSIDE", downside_usd="2"), cap_usd=D("0.96"))
    assert o is None and tr["why"] == "CAP_OR_BUDGET"


def test_insufficient_liquidity_partial_seed_keeps_reservation():
    q, c, fl = inv((DN, "0.4", "0.37"))                 # leg 1 partially filled, 0.6 still resting
    pend = [(DN, D("0.6"), D("0.37"), Z)]
    o, tr = WW.propose(qty=q, cost=c, pending=pend, fills=fl, book=BOOK, t_in_window_s=20, cfg=cfg())
    assert o["side"] == UP and o["kind"] == "SEED"
    snap = tr["snapshot"]
    assert snap["n_reserved"] == 1 and D(snap["reserved_payoff"][UP]) == D("-0.37")


def test_repeated_accumulation_through_reversals_never_breaches_threshold():
    c_ = cfg(mode="PCT", retain_frac="0.5", add_qty="1", swing="0.10")
    q, c, fl = inv((UP, 2, "0.50"), (DN, 2, "0.40"))
    path = ["0.30", "0.70", "0.25", "0.80", "0.20", "0.75"]     # UP bid swings both ways
    adds = []
    for bid in path:
        book = {"bid": bid, "ask": str(D(bid) + D("0.02"))}
        o, tr = WW.propose(qty=q, cost=c, pending=[], fills=fl, book=book, t_in_window_s=150, cfg=c_)
        if o is None:
            continue
        hw = WW.high_water(fl)
        thr = WW.threshold(c_, hw)
        after = WW.all_fill(q, c, [(o["side"], o["qty"], o["price"], Z)])
        assert min(after.values()) >= thr
        q[o["side"]] += o["qty"]; c[o["side"]] += o["qty"] * o["price"]
        fl.append((o["side"], o["qty"], o["qty"] * o["price"]))
        adds.append(o["side"])
        assert WW.floor(q, c) >= thr
    assert UP in adds and DN in adds                    # both directions were accumulated


def test_every_proposal_is_post_only_maker():
    rnd = random.Random(3)
    for _ in range(300):
        q, c, fl = inv(*[(rnd.choice((UP, DN)), rnd.randint(1, 5), "0.%02d" % rnd.randint(5, 90))
                         for _ in range(rnd.randint(0, 4))])
        b = D(rnd.randint(2, 96)) / 100
        o, _ = WW.propose(qty=q, cost=c, pending=[], fills=fl, book={"bid": str(b), "ask": str(b + D("0.02"))},
                          t_in_window_s=rnd.randint(0, 299), cfg=cfg(mode=rnd.choice(WW.MODES)))
        if o is not None:
            assert o["post_only"] is True and o["price"] <= WW.bid_of(o["side"], {"bid": str(b), "ask": str(b + D("0.02"))})


# ------------------------------------------------------------------ any-subset floor bound
def _random_pending(rnd, n):
    return [(rnd.choice((UP, DN)), D(rnd.randint(1, 50)) / 10, D(rnd.randint(1, 99)) / 100,
             D(rnd.choice((0, 0, 1, 2))) / 100) for _ in range(n)]


def _payoff_after(q, c, fills):
    q = dict(q); c = dict(c)
    for s, x, px, fee in fills:
        q[s] += x; c[s] += x * px + fee
    return WW.payoffs(q, c)


@pytest.mark.parametrize("seed", range(40))
def test_property_reserved_floor_bounds_every_subset_and_partial(seed):
    rnd = random.Random(seed)
    q, c, _ = inv(*[(rnd.choice((UP, DN)), rnd.randint(0, 9), "0.%02d" % rnd.randint(5, 95)) for _ in range(3)])
    pend = _random_pending(rnd, rnd.randint(1, 5))
    bound = WW.reserved(q, c, pend)
    for _ in range(200):
        fills = []
        for s, x, px, fee in pend:
            frac = rnd.choice((Z, Z, D(1), D(rnd.randint(1, 99)) / 100))    # none / full / partial
            fills.append((s, x * frac, px, fee * frac))
        p = _payoff_after(q, c, fills)
        for o in (UP, DN):
            assert p[o] >= bound[o] - D("1e-9"), (o, p, bound)
    # tight: filling exactly the orders that do not pay in o reaches the bound for o
    for o in (UP, DN):
        worst = _payoff_after(q, c, [(s, x, px, f) for s, x, px, f in pend
                                     if s != o or px * x + f > x])
        assert worst[o] == bound[o]


@pytest.mark.parametrize("seed", range(25))
def test_property_protected_invariant_under_adverse_interleaved_partial_and_late_fills(seed):
    rnd = random.Random(1000 + seed)
    c_ = cfg(mode=rnd.choice(WW.MODES), retain_frac="0.5", add_qty="3", swing="0.05", downside_usd="0.5")
    q, c, fl = inv((UP, 5, "0.45"), (DN, 5, "0.45"))     # floor 0.5 > 0: win-win established
    pend = []
    admitted = []
    for step in range(30):
        b = D(rnd.randint(3, 95)) / 100
        book = {"bid": str(b), "ask": str(b + D("0.02"))}
        o, tr = WW.propose(qty=q, cost=c, pending=pend, fills=fl, book=book, t_in_window_s=100 + step, cfg=c_)
        hw = WW.high_water(fl)
        thr = WW.threshold(c_, hw)
        if o is not None:
            assert tr["snapshot"]["state"] == WW.PROTECTED_ACCUMULATION
            pend.append((o["side"], o["qty"], o["price"], Z))
            admitted.append(thr)
            # invariant: any subset / partial of ALL outstanding orders keeps every outcome >= threshold
            for _ in range(50):
                sub = [(s, x * (D(rnd.randint(0, 100)) / 100), px, f) for s, x, px, f in pend]
                assert min(_payoff_after(q, c, sub).values()) >= thr - D("1e-9")
            assert min(_payoff_after(q, c, [p for p in pend if True]).values()) >= thr - D("1e-9")
        # adverse / interleaved partial fills (cheap side fills first, in pieces); late fills after "cancel"
        nxt = []
        for s, x, px, f in pend:
            part = x * D(rnd.choice((0, 25, 50, 100))) / 100
            if part > 0:
                q[s] += part; c[s] += part * px; fl.append((s, part, part * px))
            left = x - part
            if left > 0 and rnd.random() < 0.7:
                nxt.append((s, left, px, f))      # still outstanding (or cancel-pending: still reserved)
            elif left > 0 and rnd.random() < 0.5:
                q[s] += left; c[s] += left * px; fl.append((s, left, left * px))   # late fill after cancel
        pend = nxt
        # every fill sequence keeps the floor >= the lowest threshold any outstanding order was admitted under
        # (PCT thresholds rise with the high water; the executor cancels orders whose reservation breaches the
        # current threshold -- see WW.reserve_breach and the executor test)
        if admitted:
            assert WW.floor(q, c) >= min(admitted) - D("1e-9")


# ------------------------------------------------------------------ executor
def _on(monkeypatch, **params):
    monkeypatch.setenv(WW.ENV, "ON")
    p = {"seed_qty": 0.17, "seed_offset_ticks": 0}
    p.update(params)
    monkeypatch.setenv(WW.PARAMS_ENV, json.dumps(p))


def _ww_rows(rig):
    return [(c_, r) for c_, r in rig.ex._ledger["orders"].items() if r.get("reason") == WW.REASON]


def test_flags_and_params_fail_closed():
    assert not WW.on({}) and WW.on({WW.ENV: "ON"}) and not WW.on({WW.ENV: "on"})
    for bad in ("{", '{"mode": "X"}', '{"nope": 1}', '{"swing": true}', '{"swing": 9}'):
        assert WW.config({WW.PARAMS_ENV: bad}) == WW.INVALID
    o, tr = WW.propose(qty={UP: Z, DN: Z}, cost={UP: Z, DN: Z}, pending=[], fills=[], book=BOOK,
                       t_in_window_s=5, cfg=WW.INVALID)
    assert o is None and tr["why"] == "PARAMS_INVALID"


def test_flag_off_parity(tmp_path, monkeypatch):
    out = {}
    for mode in (None, "OFF"):
        if mode is None:
            monkeypatch.delenv(WW.ENV, raising=False)
        else:
            monkeypatch.setenv(WW.ENV, mode)
        r = _fresh_rig(tmp_path, monkeypatch, "w" + str(mode))
        reps = [r.step()]
        r.venue.fill("v1"); r.tick(2)
        reps.append(r.step(bid="0.55", ask="0.57", t=60.0))
        assert all("winwin" not in x for x in reps)
        out[mode] = (_norm(reps, tmp_path), r.sent())
    assert out[None] == out["OFF"]


def test_seed_places_one_post_only_order_core_suppressed(rig, armed, monkeypatch):
    _on(monkeypatch)
    scripted(monkeypatch, place("UP", "0.58", "0.17"))        # the core wants a place: suppressed
    rep = rig.step(bid="0.60", ask="0.62", t=5.0)
    assert any(x["reason"] == "WINWIN_MODE_OWNS_PLACEMENT" for x in rep["refused"])
    assert rep["winwin"].get("placed"), rep
    assert rig.sent() == [(DN, D("0.38"), D("0.17"))]
    assert all(s["post_only"] is True for s in rig.venue.sent)
    rig.tick(1)
    rep2 = rig.step(bid="0.60", ask="0.62", t=6.0)            # same proposal: kept, not re-sent
    assert len(rig.venue.sent) == 1 and rep2["winwin"].get("kept")
    snap = rep2["winwin"]["full_snapshot"]
    for k in ("qty", "total_cost", "payoff", "floor", "reserved_floor", "high_water", "budget", "max_qty",
              "n_reserved", "state"):
        assert k in snap
    assert snap["n_reserved"] == 1


def test_restart_and_duplicate_no_double_send(rig, armed, monkeypatch):
    _on(monkeypatch)
    scripted(monkeypatch)
    rig.step(bid="0.60", ask="0.62", t=5.0)
    n = len(rig.venue.sent)
    rig.restart(); rig.tick(1)
    rep = rig.step(bid="0.60", ask="0.62", t=6.0)
    assert len(rig.venue.sent) == n and rep["winwin"].get("kept")


def test_second_leg_after_fill_and_late_fill_after_cancel_booked_once(rig, armed, monkeypatch):
    _on(monkeypatch)
    scripted(monkeypatch)
    rig.step(bid="0.60", ask="0.62", t=5.0)                   # DOWN 0.17 @ 0.38
    rig.venue.fill("v1"); rig.tick(1); rig.ex.poll()
    rep = rig.step(bid="0.60", ask="0.62", t=7.0)             # UP leg, pair capped at 0.98
    assert rep["winwin"].get("placed"), rep["winwin"]
    assert rig.sent()[-1] == (UP, D("0.60"), D("0.17"))
    vid = "v2"
    rig.venue.fill_on_cancel.add(vid)
    rig.tick(1)
    rig.step(bid="0.50", ask="0.52", t=9.0)                   # new proposal (UP 0.50) -> cancel; fill wins
    assert vid in rig.venue.cancelled_ids()
    rig.tick(1); rig.ex.poll()
    st = rig.ex._profit_lock_state(MARKET)
    assert st["ok"] and st["qty"][UP] == D("0.17") and len(st["fills"]) == 2


def test_stale_inventory_fails_closed_own_cancel_runs(rig, armed, monkeypatch):
    _on(monkeypatch)
    scripted(monkeypatch)
    rig.step(bid="0.60", ask="0.62", t=5.0)
    (coid, row), = _ww_rows(rig)
    rig.venue.fill(row["venue_order_id"], "0.05"); rig.tick(1); rig.ex.poll()
    rig.ex._ledger["inventory"][MARKET]["DOWN"]["qty"] = "0.99"
    n = len(rig.venue.sent)
    rig.tick(1)
    rep = rig.step(bid="0.60", ask="0.62", t=8.0)
    assert rep["winwin"]["why"].startswith("STATE:INVENTORY_MISMATCH")
    assert row["venue_order_id"] in rig.venue.cancelled_ids() and len(rig.venue.sent) == n


def test_reserve_breach_detects_risen_high_water():
    c_ = cfg(mode="PCT", retain_frac="0.5")
    q, c, fl = inv((UP, 10, "0.45"), (DN, 10, "0.45"))         # hw 1.0, threshold 0.5
    assert not WW.reserve_breach(qty=q, cost=c, pending=[(DN, D("1"), D("0.30"), Z)], fills=fl, cfg=c_)
    assert WW.reserve_breach(qty=q, cost=c, pending=[(DN, D("4"), D("0.30"), Z)], fills=fl, cfg=c_)


def test_executor_cap_still_refuses(rig, armed, monkeypatch):
    _on(monkeypatch, seed_qty=9, seed_downside_usd=2)
    scripted(monkeypatch)
    rep = rig.step(bid="0.60", ask="0.62", t=5.0)
    # the mode proposes 9 shares; the executor's own exposure caps refuse or the cap clips it
    assert not rep["winwin"].get("placed") or all(D(s["qty"]) * D(s["price"]) <= D("2.00")
                                                  for s in rig.venue.sent)
