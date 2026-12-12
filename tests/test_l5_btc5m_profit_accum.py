"""BTC5m profit-funded accumulation (L5_BTC5M_PROFIT_ACCUM, default OFF) and the accepted high-water conditions.

Pure: asymmetric starts, reversals, monotonic moves, partial fills, no opportunity, budget exhaustion, the two
classes (FLOOR_RAISING / UPSIDE_SPEND) with UPSIDE_SPEND switchable, veto always applied. Executor: flag-OFF parity,
placement through `_place`, one resting order (no double spend), cancel race, restart, fail closed with cancels,
reservation applied on every admission decision, high-water preserved exactly across restart.
"""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_profit_accum as PA
from src import l5_btc5m_profit_lock as PL
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    MARKET, armed, clean_env, place, reasons, rig, scripted)
from tests.test_l5_btc5m_profit_lock import _fresh_rig, _lock, _norm

Z = D(0)
LK = dict(PL.DEFAULTS)
AC = dict(PA.DEFAULTS)


def lk(r):
    return dict(LK, retain_frac=D(str(r)))


def state(*fills):
    qty = {"UP": Z, "DOWN": Z}; cost = {"UP": Z, "DOWN": Z}; fl = []
    for s, q, px in fills:
        q, px = D(q), D(px)
        qty[s] += q; cost[s] += q * px; fl.append((s, q, q * px))
    return qty, cost, fl


def prop(fills, book, r="0.5", pending=(), t=60, cfg=None, cap=None):
    qty, cost, fl = state(*fills)
    return PA.propose(qty=qty, cost=cost, fills=fl, pending=list(pending), book=book, t_in_window_s=t,
                      lock_cfg=lk(r), cfg=cfg or AC, cap_usd=cap)


# ------------------------------------------------------------------ pure
def test_flag_params_fail_closed():
    assert not PA.on({}) and PA.on({PA.ENV: "ON"}) and not PA.on({PA.ENV: "OFF"})
    for bad in ("{", '{"upside_spend": 2}', '{"nope": 1}', '{"upside_spend": true}'):
        assert PA.config({PA.PARAMS_ENV: bad}) == PA.INVALID
    o, tr = prop([("UP", "1", "0.4"), ("DOWN", "1", "0.4")], {"bid": "0.4", "ask": "0.6"}, cfg=PA.INVALID)
    assert o is None and tr["why"] == "PARAMS_INVALID"


def test_no_lock_no_accumulation():
    o, tr = prop([("UP", "1", "0.30")], {"bid": "0.20", "ask": "0.40"})
    assert o is None and tr["why"] == "NO_LOCK"


@pytest.mark.parametrize("px,side", [("0.20", "UP"), ("0.30", "UP"), ("0.40", "UP"),
                                     ("0.20", "DOWN"), ("0.30", "DOWN"), ("0.40", "DOWN"),
                                     ("0.80", "UP"), ("0.70", "UP"), ("0.60", "UP"),
                                     ("0.80", "DOWN"), ("0.70", "DOWN"), ("0.60", "DOWN")])
def test_asymmetric_start_complement_is_floor_raising_and_lot_derived(px, side):
    """Opened 1 @ px, partly completed 0.9 @ (1-px-0.10): locked and still light on the other side."""
    o_ = "DOWN" if side == "UP" else "UP"
    cpx = str(1 - D(px) - D("0.10"))
    fills = [(side, "1", px), (o_, "0.9", cpx)]
    qty, cost, fl = state(*fills)
    assert PL.high_water(fl) > 0
    # book: the other side's bid at its original level (cheap vs the lot)
    up_bid = (1 - D(cpx) - D("0.02")) if o_ == "DOWN" else D(cpx)
    book = {"bid": str(up_bid), "ask": str(up_bid + D("0.02"))}
    o, tr = prop(fills, book, r="1.0")
    assert o is not None and o["class"] == PA.FLOOR_RAISING and o["side"] == o_
    assert D(o["floor_after"]) > D(o["floor_before"])
    assert o["price"] <= PL.bid_of(o_, book)               # maker, never crosses


def test_reversal_upside_spend_on_cheap_side_within_budget():
    """Locked 0.20 balanced; market reverses: UP bid 0.20 vs DOWN lot 0.40 -> swing capture on UP."""
    fills = [("UP", "1", "0.40"), ("DOWN", "1", "0.40")]
    o, tr = prop(fills, {"bid": "0.20", "ask": "0.26"}, r="0.5")
    assert o["class"] == PA.UPSIDE_SPEND and o["side"] == "UP" and o["kind"] == "SWING"
    assert D(o["deployed_usd"]) <= D(tr["budget"]) == D("0.10")
    assert D(o["floor_after"]) >= D("0.10")                # >= retain * hw


def test_upside_spend_switch_off_leaves_only_floor_raising():
    fills = [("UP", "1", "0.40"), ("DOWN", "1", "0.40")]
    o, tr = prop(fills, {"bid": "0.20", "ask": "0.26"}, r="0.5", cfg=dict(AC, upside_spend=Z))
    assert o is None and any(x["reason"] == "UPSIDE_SPEND_DISABLED" for x in tr["skipped"])


def test_monotonic_move_complement_price_follows_executable_bid():
    fills = [("UP", "1", "0.30"), ("DOWN", "0.6", "0.20")]   # UP 0.58, DOWN 0.08 -> hw 0.08
    o, tr = prop(fills, {"bid": "0.90", "ask": "0.92"}, r="1.0")
    assert o["class"] == PA.FLOOR_RAISING and o["side"] == "DOWN" and o["price"] == D("0.08")


def test_partial_fill_pending_consumes_budget_no_double_spend():
    fills = [("UP", "1", "0.40"), ("DOWN", "1", "0.40")]
    book = {"bid": "0.20", "ask": "0.26"}
    o1, _ = prop(fills, book, r="0.5")
    # the first order rests (partially filled: 40% filled already booked, 60% pending)
    q = o1["qty"]; done = (q * D("0.4")).quantize(D("0.01"))
    fills2 = fills + [("UP", str(done), str(o1["price"]))]
    pend = [("UP", q - done, o1["price"], Z)]
    o2, tr2 = prop(fills2, book, r="0.5", pending=pend)
    assert D(tr2["budget"]) < D("0.10") - (q * o1["price"]) + D("0.01")
    if o2 is not None and o2["class"] == PA.UPSIDE_SPEND:
        assert D(o2["deployed_usd"]) <= D(tr2["budget"])


def test_budget_exhaustion():
    fills = [("UP", "1", "0.40"), ("DOWN", "1", "0.40")]
    pend = [("UP", D("0.5"), D("0.20"), Z)]                 # reserves 0.10 of the DOWN outcome
    o, tr = prop(fills, {"bid": "0.20", "ask": "0.26"}, r="0.5", pending=pend)
    # secured budget is gone: no UPSIDE_SPEND; a FLOOR_RAISING complement needs none and may still appear
    assert D(tr["budget"]) == Z and (o is None or o["class"] == PA.FLOOR_RAISING)


def test_no_profitable_opportunity():
    fills = [("UP", "1", "0.40"), ("DOWN", "1", "0.40")]
    o, tr = prop(fills, {"bid": "0.495", "ask": "0.505"}, r="0.5")   # no edge at mid, nothing light
    assert o is None and tr["why"] == "NO_OPPORTUNITY"
    o, tr = prop(fills, {"bid": "0.20", "ask": "0.26"}, r="0.5", t=280)
    assert o is None and tr["why"] == "LATE"


def test_every_candidate_passes_the_veto():
    rng = __import__("random").Random(7)
    for _ in range(400):
        a, b = D(rng.randint(10, 60)) / 100, D(rng.randint(10, 60)) / 100
        fills = [("UP", "1", str(a)), ("DOWN", str(D(rng.randint(5, 15)) / 10), str(b))]
        ub = D(rng.randint(5, 90)) / 100
        book = {"bid": str(ub), "ask": str(ub + D("0.03"))}
        r = rng.choice(["0.5", "0.75", "0.9", "1.0"])
        o, tr = prop(fills, book, r=r)
        if o is None:
            continue
        qty, cost, fl = state(*fills)
        ok, _, det = PL.gate(qty=qty, cost=cost, fills=fl, pending=[], candidate=(o["side"], o["qty"], o["price"], Z),
                             book=book, cfg=lk(r))
        assert ok and D(det["floor_after"]) >= D(r) * PL.high_water(fl)
        if o["class"] == PA.UPSIDE_SPEND:
            assert D(o["deployed_usd"]) <= D(tr["budget"])
        else:
            assert D(o["floor_after"]) > D(o["floor_before"])


# -------------------------------------------------------------- executor
WIDE = dict(bid="0.50", ask="0.60")


def _accum_on(monkeypatch, r="0.5"):
    monkeypatch.setenv(PL.ENV, "ON")
    monkeypatch.setenv(PL.PARAMS_ENV, json.dumps({"retain_frac": float(r)}))
    monkeypatch.setenv(PA.ENV, "ON")


def _accum_rows(rig):
    return [(c, r) for c, r in rig.ex._ledger["orders"].items() if r.get("reason") == PA.REASON]


def test_flag_off_parity(tmp_path, monkeypatch):
    out = {}
    for mode in (None, "OFF"):
        if mode is None:
            monkeypatch.delenv(PA.ENV, raising=False)
        else:
            monkeypatch.setenv(PA.ENV, mode)
        r = _fresh_rig(tmp_path, monkeypatch, "a" + str(mode))
        reps = [r.step()]
        r.venue.fill("v1"); r.tick(2)
        reps.append(r.step(bid="0.55", ask="0.57", t=60.0))
        assert all("profit_accum" not in x for x in reps)
        out[mode] = (_norm(reps, tmp_path), r.sent())
    assert out[None] == out["OFF"]


def test_places_one_upside_order_through_place_and_never_doubles(rig, armed, monkeypatch):
    _accum_on(monkeypatch)
    _lock(rig, monkeypatch)
    scripted(monkeypatch)                                     # baseline wants nothing
    rep = rig.step(**WIDE)
    tr = rep["profit_accum"]
    assert tr["placed_class"] in (PA.UPSIDE_SPEND, PA.FLOOR_RAISING) and tr["placed"], (tr, rep["refused"])
    assert len(_accum_rows(rig)) == 1
    rig.tick(1)
    rep2 = rig.step(**WIDE)                                   # same proposal -> kept, not re-sent
    assert len(_accum_rows(rig)) == 1 and rep2["profit_accum"].get("kept")


def test_cancel_race_fill_after_cancel_is_booked_once(rig, armed, monkeypatch):
    _accum_on(monkeypatch)
    _lock(rig, monkeypatch)
    scripted(monkeypatch)
    rig.step(**WIDE)
    (coid, row), = _accum_rows(rig)
    vid = row["venue_order_id"]
    rig.venue.fill_on_cancel.add(vid)
    rig.tick(1)
    rep = rig.step(bid="0.70", ask="0.72")                    # proposal changes -> cancel sent, fill wins
    assert vid in rig.venue.cancelled_ids()
    rig.tick(1)
    rig.ex.poll()
    st = rig.ex._profit_lock_state(MARKET)
    assert st["ok"] and sum(1 for f in st["fills"]) == 3     # booked exactly once
    assert len([1 for _, r in _accum_rows(rig) if r["state"] in ("NEW", "LIVE")]) <= 1


def test_restart_keeps_state_and_does_not_double(rig, armed, monkeypatch):
    _accum_on(monkeypatch)
    _lock(rig, monkeypatch)
    scripted(monkeypatch)
    rig.step(**WIDE)
    n = len(rig.venue.sent)
    rig.restart(); rig.tick(1)
    rep = rig.step(**WIDE)
    assert len(rig.venue.sent) == n and rep["profit_accum"].get("kept")


def test_fail_closed_uncertain_no_add_but_own_cancel_runs(rig, armed, monkeypatch):
    _accum_on(monkeypatch)
    _lock(rig, monkeypatch)
    scripted(monkeypatch)
    rig.step(**WIDE)
    (coid, row), = _accum_rows(rig)
    led = rig.ex._ledger
    led["inventory"][MARKET]["UP"]["qty"] = "0.99"            # stale inventory
    n = len(rig.venue.sent)
    rig.tick(1)
    rep = rig.step(**WIDE)
    assert rep["profit_accum"]["why"].startswith("STATE:INVENTORY_MISMATCH")
    assert row["venue_order_id"] in rig.venue.cancelled_ids() and len(rig.venue.sent) == n


# ---------------------------------------------- high-water conditions (owner)
def test_reservation_applied_on_every_admission_decision(rig, armed, monkeypatch):
    monkeypatch.setenv(PL.ENV, "ON")
    monkeypatch.setenv(PL.PARAMS_ENV, '{"retain_frac": 0.5}')
    _lock(rig, monkeypatch)
    scripted(monkeypatch, place("DOWN", "0.10", "0.02"))
    rig.step(bid="0.60", ask="0.62")                         # resting DOWN 0.02 @ 0.10
    for coid, r in rig.ex._ledger["orders"].items():         # and one cancel in flight
        if r["state"] in ("NEW", "LIVE"):
            r["cancel_requested"] = True
    st = rig.ex._profit_lock_state(MARKET)
    assert len(st["pending"]) == 1
    v = rig.ex._profit_lock_verdict(MARKET, place("UP", "0.55", "0.01"), rig.now)
    assert v["detail"]["n_reserved"] == 1
    assert D(v["detail"]["floor_before"]) == PL.floor(st["qty"], st["cost"], st["pending"]) < D("0.068")


def test_high_water_after_restart_equals_before_even_below_current_floor(rig, armed, monkeypatch):
    monkeypatch.setenv(PL.ENV, "ON")
    monkeypatch.setenv(PL.PARAMS_ENV, '{"retain_frac": 0.5}')
    _lock(rig, monkeypatch)                                   # hw 0.068
    scripted(monkeypatch, place("UP", "0.55", "0.05"))       # allowed at 0.5: DOWN outcome 0.0405
    rep = rig.step(bid="0.60", ask="0.62")
    assert rep["placed"], rep["refused"]
    vid = rep["placed"][0]["venue_order_id"]
    rig.venue.fill(vid); rig.tick(1); rig.ex.poll()
    st = rig.ex._profit_lock_state(MARKET)
    cur = PL.floor(st["qty"], st["cost"], st["pending"])
    hw_before = PL.high_water(st["fills"])
    assert hw_before == D("0.068") and cur < hw_before
    op = place("DOWN", "0.30", "0.05")
    v_before = rig.ex._profit_lock_verdict(MARKET, op, rig.now)
    rig.restart()
    st2 = rig.ex._profit_lock_state(MARKET)
    assert PL.high_water(st2["fills"]) == hw_before
    v_after = rig.ex._profit_lock_verdict(MARKET, op, rig.now)
    strip = lambda v: dict(v, detail={k: x for k, x in v["detail"].items() if k != "complement"})
    assert strip(v_after) == strip(v_before)                  # (the trace's book-dependent part is dropped)
