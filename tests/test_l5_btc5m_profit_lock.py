"""BTC5m profit lock (L5_BTC5M_PROFIT_LOCK, default OFF).

Pure gate: floor/reservation/fees, high-water, reversal and monotonic paths, partial fills, cancel race, the four
retain fractions, no-lock parity, fail-closed params. Executor: flag OFF/unset byte-identical, flag ON without a
lock identical placements, locked refusal, restart rebuild from the durable ledger, fail closed on UNCERTAIN /
inventory mismatch while cancels still run, the image ships the module.
"""
from __future__ import annotations

import copy
import json
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_profit_lock as PL
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    MARKET, armed, clean_env, place, reasons, rig, scripted)

Z = D(0)
CFG = dict(PL.DEFAULTS)


def cfg(r):
    return dict(CFG, retain_frac=D(str(r)))


def inv(up_q="0", up_c="0", dn_q="0", dn_c="0"):
    return {"UP": D(up_q), "DOWN": D(dn_q)}, {"UP": D(up_c), "DOWN": D(dn_c)}


BOOK = {"bid": "0.48", "ask": "0.52"}


# ------------------------------------------------------------------ pure
def test_flag_and_params_fail_closed():
    assert not PL.on({}) and not PL.on({PL.ENV: "on"}) and PL.on({PL.ENV: "ON"})
    assert PL.config({})["retain_frac"] == D("1.0")
    assert PL.config({PL.PARAMS_ENV: '{"retain_frac": 0.75}'})["retain_frac"] == D("0.75")
    for bad in ("{", "[1]", '{"retain_frac": 1.5}', '{"x": 1}', '{"retain_frac": true}',
                '{"retain_frac": "nan"}'):
        assert PL.config({PL.PARAMS_ENV: bad}) == PL.INVALID
    q, c = inv()
    ok, why, _ = PL.gate(qty=q, cost=c, fills=[], pending=[], candidate=("UP", D(1), D("0.5"), Z),
                         book=BOOK, cfg=PL.INVALID)
    assert not ok and why == PL.R_PARAMS


def test_floor_reservation_and_fees():
    q, c = inv("1", "0.40", "1", "0.45")
    assert PL.floor(q, c) == D("0.15")
    # a resting UP bid: worst for DOWN outcome is that it fills; for UP that it does not
    assert PL.floor(q, c, [("UP", D(1), D("0.30"), Z)]) == D("-0.15")
    # fee lowers both outcomes
    assert PL.floor(q, c, [("UP", D(1), D("0.30"), D("0.01"))]) == D("-0.16")
    assert PL.order_fee(D(1), D("0.5"), False, CFG) == D("0.0275")
    assert PL.order_fee(D(1), D("0.5"), True, CFG) == Z


def test_high_water_is_max_prefix_and_never_negative():
    assert PL.high_water([]) == Z
    assert PL.high_water([("UP", D(1), D("0.6"))]) == Z
    fills = [("UP", D(1), D("0.4")), ("DOWN", D(1), D("0.4")), ("UP", D(1), D("0.7"))]
    assert PL.high_water(fills) == D("0.2")


def test_reversal_add_on_heavy_side_refused_at_full_retain_allowed_lower():
    """Locked +0.20; market reverses toward UP; an extra UP buy at 0.30 (mid 0.50) costs the DOWN outcome."""
    fills = [("UP", D(1), D("0.4")), ("DOWN", D(1), D("0.4"))]
    q, c = inv("1", "0.4", "1", "0.4")
    cand = ("UP", D("0.5"), D("0.30"), Z)                # floor_after = 0.20 - 0.15 = 0.05
    res = {r: PL.gate(qty=q, cost=c, fills=fills, pending=[], candidate=cand, book=BOOK, cfg=cfg(r))
           for r in PL.TEST_RETAIN_FRACS}
    assert [res[r][0] for r in PL.TEST_RETAIN_FRACS] == [False, False, False, False]
    small = ("UP", D("0.2"), D("0.30"), Z)               # floor_after 0.14
    got = [PL.gate(qty=q, cost=c, fills=fills, pending=[], candidate=small, book=BOOK, cfg=cfg(r))[0]
           for r in PL.TEST_RETAIN_FRACS]
    assert got == [True, False, False, False]            # 0.14 >= 0.10 only
    assert PL.gate(qty=q, cost=c, fills=fills, pending=[], candidate=small, book=BOOK,
                   cfg=cfg("0.5"))[2]["justified"] == "POSITIVE_EV"


def test_monotonic_market_complementary_add_that_raises_floor_is_allowed():
    """Heavy UP, market keeps rising: a cheap DOWN completion raises the floor and needs no EV."""
    fills = [("UP", D(1), D("0.30")), ("DOWN", D("0.5"), D("0.10"))]
    q, c = inv("1", "0.30", "0.5", "0.10")
    hw = PL.high_water(fills)
    assert hw == D("0.10")
    book = {"bid": "0.90", "ask": "0.92"}                 # DOWN mid 0.09 < 0.15: negative EV
    ok, why, det = PL.gate(qty=q, cost=c, fills=fills, pending=[],
                           candidate=("DOWN", D("0.5"), D("0.15"), Z), book=book, cfg=cfg(1))
    assert ok and det["justified"] == "RAISES_FLOOR"
    # a same-side add with negative EV is refused even though it keeps the floor
    ok, why, _ = PL.gate(qty=q, cost=c, fills=fills, pending=[],
                         candidate=("UP", D("0.05"), D("0.95"), Z), book=book, cfg=cfg("0.5"))
    assert not ok and why == PL.R_EDGE


def test_partial_fill_reserves_only_the_remaining_quantity_and_never_double_spends():
    fills = [("UP", D(1), D("0.40")), ("DOWN", D(1), D("0.40"))]
    q, c = inv("1", "0.40", "1", "0.40")
    pend = [("UP", D("0.3"), D("0.30"), Z)]               # 0.2 of 0.5 already filled -> booked in fills
    ok, _, det = PL.gate(qty=q, cost=c, fills=fills, pending=pend,
                         candidate=("UP", D("0.1"), D("0.30"), Z), book=BOOK, cfg=cfg("0.3"))
    assert ok and D(det["floor_before"]) == D("0.11") and D(det["floor_after"]) == D("0.08")
    # the same budget is not available twice: a second identical add is refused once reserved
    pend2 = pend + [("UP", D("0.1"), D("0.30"), Z)]
    ok, why, _ = PL.gate(qty=q, cost=c, fills=fills, pending=pend2,
                         candidate=("UP", D("0.1"), D("0.30"), Z), book=BOOK, cfg=cfg("0.3"))
    assert not ok and why == PL.R_FLOOR                  # 0.05 < 0.06


def test_cancel_race_order_with_cancel_in_flight_stays_reserved_and_late_fill_rebuilds_hw():
    """A cancel was sent but the fill arrived after it: until terminal the order is reserved; once the fill is
    booked the high-water is rebuilt from the fills alone."""
    fills = [("UP", D(1), D("0.40")), ("DOWN", D(1), D("0.40"))]
    q, c = inv("1", "0.40", "1", "0.40")
    in_flight = [("DOWN", D("0.5"), D("0.45"), Z)]
    f_res = PL.floor(q, c, in_flight)
    assert f_res == D("-0.025")                         # UP outcome reserved
    ok, why, _ = PL.gate(qty=q, cost=c, fills=fills, pending=in_flight,
                         candidate=("UP", D("0.1"), D("0.30"), Z), book=BOOK, cfg=cfg("0.5"))
    assert not ok and why == PL.R_FLOOR
    fills2 = fills + [("DOWN", D("0.5"), D("0.225"))]
    q2, c2 = inv("1", "0.40", "1.5", "0.625")
    assert PL.high_water(fills2) == D("0.20") and PL.floor(q2, c2) == D("-0.025")


def test_fees_count_in_payoff_and_candidate():
    fills = [("UP", D(1), D("0.40") + D("0.02")), ("DOWN", D(1), D("0.40") + D("0.02"))]
    assert PL.high_water(fills) == D("0.16")
    q, c = inv("1", "0.42", "1", "0.42")
    cand_fee = PL.order_fee(D("0.2"), D("0.30"), False, CFG)
    ok, why, det = PL.gate(qty=q, cost=c, fills=fills, pending=[],
                           candidate=("UP", D("0.2"), D("0.30"), cand_fee), book=BOOK, cfg=cfg("0.5"))
    assert D(det["floor_after"]) == D("0.16") - D("0.06") - cand_fee and ok


@pytest.mark.parametrize("seed", range(5))
def test_no_lock_window_always_passes_like_baseline(seed):
    rnd = random.Random(seed)
    for _ in range(300):
        fills, q, c = [], {"UP": Z, "DOWN": Z}, {"UP": Z, "DOWN": Z}
        for _k in range(rnd.randint(0, 4)):
            s = rnd.choice(PL.SIDES); qq = D(rnd.randint(1, 20)) / 10
            px = D(rnd.randint(45, 99)) / 100              # pairs never below 0.90 -> never lock
            fills.append((s, qq, qq * px)); q[s] += qq; c[s] += qq * px
        if PL.high_water(fills) > 0:
            continue
        cand = (rnd.choice(PL.SIDES), D(rnd.randint(1, 20)) / 10, D(rnd.randint(1, 99)) / 100, Z)
        for r in PL.TEST_RETAIN_FRACS:
            ok, why, det = PL.gate(qty=q, cost=c, fills=fills, pending=[], candidate=cand, book=None, cfg=cfg(r))
            assert ok and why is None and det["locked"] is False


def test_unreadable_candidate_fails_closed():
    q, c = inv()
    for cand in (("X", D(1), D("0.5"), Z), ("UP", None, D("0.5"), Z), ("UP", D(1), D("1.2"), Z)):
        assert PL.gate(qty=q, cost=c, fills=[], pending=[], candidate=cand, book=BOOK,
                       cfg=CFG)[1] == PL.R_STATE


def test_locked_and_mid_unreadable_refuses_non_floor_raising_add():
    fills = [("UP", D(1), D("0.40")), ("DOWN", D(1), D("0.40"))]
    q, c = inv("1", "0.40", "1", "0.40")
    ok, why, det = PL.gate(qty=q, cost=c, fills=fills, pending=[],
                           candidate=("UP", D("0.1"), D("0.30"), Z), book={"bid": "x"}, cfg=cfg("0.5"))
    assert not ok and why == PL.R_EDGE and det["why"] == "MID_UNREADABLE"


# -------------------------------------------------------------- executor
BOOK_KW = dict(bid="0.60", ask="0.62")


def _fresh_rig(tmp_path, monkeypatch, name):
    """A rig with its OWN authorization store, so several runs fit in one test."""
    from tests import test_l5_btc5m_execution as TX
    d = tmp_path / name
    d.mkdir()
    TX.authorize_5m(monkeypatch, d, now_fn=lambda: TX.T0, starts=(TX.W_1200, TX.W_1205))
    for k, v in TX.ARMED.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("L5_SHARED_RESERVATION", str(d / "shared_reservation.json"))
    return TX.Rig(d)


def _norm(x, tmp_path):
    import re
    t = json.dumps(x, default=str, sort_keys=True).replace(str(tmp_path), "X")
    return re.sub(r"X/[A-Za-z]+", "X/R", t)


def _strip(rep):
    rep = copy.deepcopy(rep)
    rep.pop("profit_lock", None)
    return json.loads(json.dumps(rep, default=str, sort_keys=True))


def _lock(rig, monkeypatch):
    """UP 0.17 @ 0.30 then DOWN 0.17 @ 0.30, both filled: locked floor 0.068."""
    scripted(monkeypatch, place("UP", "0.30", "0.17"))
    rig.step(**BOOK_KW)
    rig.venue.fill("v1")
    rig.tick(1)
    scripted(monkeypatch, place("DOWN", "0.30", "0.17"))
    rig.step(**BOOK_KW)
    rig.venue.fill("v2")
    rig.tick(1)
    rig.ex.poll()
    inv_ = rig.ex.inventory(MARKET)
    assert inv_["UP"]["qty"] == D("0.17") and inv_["DOWN"]["qty"] == D("0.17")


def test_flag_off_and_unset_reports_are_byte_identical(tmp_path, monkeypatch):
    out = {}
    for mode in (None, "OFF", "on"):
        if mode is None:
            monkeypatch.delenv(PL.ENV, raising=False)
        else:
            monkeypatch.setenv(PL.ENV, mode)
        r = _fresh_rig(tmp_path, monkeypatch, "m" + str(mode))
        reps = [r.step()]
        r.venue.fill("v1"); r.tick(2)
        reps.append(r.step(bid="0.55", ask="0.57", t=60.0))
        out[mode] = (_norm(reps, tmp_path), r.sent())
        assert all("profit_lock" not in x for x in reps)
    assert out[None] == out["OFF"] == out["on"]


def test_flag_on_without_lock_places_exactly_as_off(tmp_path, monkeypatch):
    got = {}
    for mode in ("OFF", "ON"):
        monkeypatch.setenv(PL.ENV, mode)
        r = _fresh_rig(tmp_path, monkeypatch, "m" + mode)
        reps = [r.step()]
        r.venue.fill("v1"); r.tick(2)
        reps.append(r.step(bid="0.55", ask="0.57", t=60.0))
        r.tick(2)
        reps.append(r.step(bid="0.40", ask="0.42", t=90.0))
        assert r.sent()
        got[mode] = ([_norm(_strip(x), tmp_path) for x in reps], r.sent())
        if mode == "ON":
            assert all(v["ok"] and v["detail"]["locked"] is False
                       for x in reps for v in x.get("profit_lock", []))
    assert got["OFF"] == got["ON"]


def test_locked_window_refuses_floor_breaking_add_and_allows_floor_raising(rig, armed, monkeypatch):
    monkeypatch.setenv(PL.ENV, "ON")
    _lock(rig, monkeypatch)
    n = len(rig.venue.sent)
    scripted(monkeypatch, place("UP", "0.58", "0.17"))
    rep = rig.step(**BOOK_KW)
    assert reasons(rep) == [PL.R_FLOOR] and len(rig.venue.sent) == n
    assert D(rep["profit_lock"][0]["detail"]["hw"]) == D("0.068")
    rig.tick(1)
    # a small DOWN add still lowers the UP outcome (0.058 < 0.068): refused at the default retain 1.0
    scripted(monkeypatch, place("DOWN", "0.20", "0.05"))
    rep = rig.step(**BOOK_KW)
    assert reasons(rep) == [PL.R_FLOOR] and len(rig.venue.sent) == n
    assert D(rep["profit_lock"][0]["detail"]["floor_after"]) == D("0.058")


def test_restart_rebuilds_the_same_verdict_from_the_durable_ledger(rig, armed, monkeypatch):
    monkeypatch.setenv(PL.ENV, "ON")
    _lock(rig, monkeypatch)
    op = place("UP", "0.58", "0.17")
    before = rig.ex._profit_lock_verdict(MARKET, op, rig.now)
    rig.restart()
    after = rig.ex._profit_lock_verdict(MARKET, op, rig.now)
    assert before == after and before["reason"] == PL.R_FLOOR


@pytest.mark.parametrize("r,ok", [("0.5", True), ("0.75", True), ("0.9", False), ("1.0", False)])
def test_retain_frac_param_on_executor(rig, armed, monkeypatch, r, ok):
    monkeypatch.setenv(PL.ENV, "ON")
    monkeypatch.setenv(PL.PARAMS_ENV, json.dumps({"retain_frac": float(r)}))
    _lock(rig, monkeypatch)
    # UP 0.02 @ 0.55 (mid 0.61): DOWN outcome 0.068 - 0.011 = 0.057 -> 0.84 of hw
    v = rig.ex._profit_lock_verdict(MARKET, place("UP", "0.55", "0.02"), rig.now)
    assert v["ok"] is ok


def test_uncertain_or_mismatched_state_refuses_adds_but_cancels_still_run(rig, armed, monkeypatch):
    monkeypatch.setenv(PL.ENV, "ON")
    monkeypatch.setenv(PL.PARAMS_ENV, '{"retain_frac": 0.5}')
    _lock(rig, monkeypatch)
    led = rig.ex._ledger
    led["inventory"][MARKET]["UP"]["qty"] = "0.20"            # stale inventory vs fills
    v = rig.ex._profit_lock_verdict(MARKET, place("DOWN", "0.10", "0.02"), rig.now)
    assert v["reason"] == PL.R_STATE and v["detail"]["why"] == "INVENTORY_MISMATCH"
    led["inventory"][MARKET]["UP"]["qty"] = "0.17"
    scripted(monkeypatch, place("DOWN", "0.10", "0.02"))
    rep = rig.step(**BOOK_KW)                                  # v3 resting
    assert rep["placed"], rep["refused"]
    coid = next(k for k, r in led["orders"].items() if r.get("state") in ("NEW", "LIVE"))
    led["orders"][coid]["state"] = "UNCERTAIN"
    v = rig.ex._profit_lock_verdict(MARKET, place("DOWN", "0.10", "0.02"), rig.now)
    assert v["reason"] == PL.R_STATE
    led["orders"][coid]["state"] = "LIVE"
    rig.tick(1)
    scripted(monkeypatch, {"op": "CANCEL", "id": coid}, place("UP", "0.58", "0.17"))
    rep = rig.step(**BOOK_KW)
    assert rig.venue.cancelled and PL.R_FLOOR in reasons(rep)


def test_params_invalid_refuses_every_add(rig, armed, monkeypatch):
    monkeypatch.setenv(PL.ENV, "ON")
    monkeypatch.setenv(PL.PARAMS_ENV, "{bad")
    scripted(monkeypatch, place("UP", "0.30", "0.17"))
    rep = rig.step(**BOOK_KW)
    assert reasons(rep) == [PL.R_PARAMS] and rig.venue.sent == []


def test_lane_image_copies_the_module():
    text = open("deploy/l5_btc5m_live/Dockerfile", encoding="utf-8").read()
    assert "COPY src/l5_btc5m_profit_lock.py src/l5_btc5m_profit_lock.py" in text


# ------------------------------------------------- asymmetric openings (owner 03:51Z)
STARTS = [("0.20", "UP"), ("0.30", "UP"), ("0.40", "UP"), ("0.60", "UP"), ("0.70", "UP"), ("0.80", "UP"),
          ("0.20", "DOWN"), ("0.30", "DOWN"), ("0.40", "DOWN"), ("0.60", "DOWN"), ("0.70", "DOWN"),
          ("0.80", "DOWN")]


def _book_for(side, side_px, spread="0.02"):
    """A book in UP terms where `side` trades around side_px."""
    up = D(side_px) if side == "UP" else 1 - D(side_px)
    return {"bid": str(up - D(spread) / 2), "ask": str(up + D(spread) / 2)}


def _one(side, px, q="1"):
    qty = {"UP": Z, "DOWN": Z}; cost = {"UP": Z, "DOWN": Z}
    qty[side] = D(q); cost[side] = D(q) * D(px)
    return qty, cost


@pytest.mark.parametrize("px,side", STARTS)
def test_asymmetric_open_complement_target_from_actual_lot_cost(px, side):
    """20/80, 30/70, 40/60 and mirrors: the target is derived from the lot cost, never from 0.50."""
    qty, cost = _one(side, px)
    other = "DOWN" if side == "UP" else "UP"
    # market has NOT moved: complement trades at 1 - px - spread/2 on its bid
    bk = _book_for(side, px)
    t = PL.complement_target(qty=qty, cost=cost, pending=[], book=bk, cfg=CFG)
    assert t["light"] == other and D(t["gap_shares"]) == 1
    assert D(t["px_max"]) == 1 - D(px)                     # pair cost < 1 from the ACTUAL lot cost
    bid = PL.bid_of(other, bk)
    assert D(t["price"]) == min(bid, 1 - D(px) - D("0.01"))  # maker, never above bid, strictly locking
    assert D(t["floor_after"]) > 0
    # floor is outcome-symmetric: identical result if we relabel sides
    qm, cm = _one(other, px)
    tm = PL.complement_target(qty=qm, cost=cm, pending=[], book=_book_for(other, px), cfg=CFG)
    assert tm["light"] == side and tm["price"] == t["price"] and tm["floor_after"] == t["floor_after"]


@pytest.mark.parametrize("px,side", STARTS)
def test_asymmetric_open_gate_before_lock_is_baseline_and_after_lock_refuses_floor_break(px, side):
    qty, cost = _one(side, px)
    other = "DOWN" if side == "UP" else "UP"
    fills = [(side, D(1), D(px))]
    bk = _book_for(side, px)
    # before any lock: every add passes (baseline control)
    for cand in ((side, D(1), D(px), Z), (other, D(1), D("0.99"), Z)):
        assert PL.gate(qty=qty, cost=cost, fills=fills, pending=[], candidate=cand, book=bk, cfg=CFG)[0]
    # complement at the derived target fills -> locked, floor = min over BOTH outcomes > 0
    t = PL.complement_target(qty=qty, cost=cost, pending=[], book=bk, cfg=CFG)
    cpx = D(t["price"])
    fills2 = fills + [(other, D(1), cpx)]
    qty[other] += 1; cost[other] += cpx
    hw = PL.high_water(fills2)
    assert hw == min(qty["UP"], qty["DOWN"]) - cost["UP"] - cost["DOWN"] > 0
    # a further same-side add at the original price would expose the other outcome: refused at 1.0
    ok, why, _ = PL.gate(qty=qty, cost=cost, fills=fills2, pending=[], candidate=(side, D(1), D(px), Z),
                         book=bk, cfg=cfg(1))
    assert not ok and why == PL.R_FLOOR


@pytest.mark.parametrize("px", ["0.01", "0.02", "0.98", "0.99"])
def test_extreme_prices(px):
    for side in PL.SIDES:
        qty, cost = _one(side, px)
        bk = _book_for(side, px if D(px) < D("0.5") else px, spread="0.01") \
            if D("0.02") <= D(px) <= D("0.98") else {"bid": "0.01", "ask": "0.02"} if (
                (side == "UP") == (D(px) < D("0.5"))) else {"bid": "0.98", "ask": "0.99"}
        t = PL.complement_target(qty=qty, cost=cost, pending=[], book=bk, cfg=CFG)
        if t["why"] == "OK":
            assert D(t["price"]) + D(px) < 1 and D("0.01") <= D(t["price"]) <= D("0.99")
            assert D(t["floor_after"]) > 0
        else:
            assert t["why"] in ("NO_PROFITABLE_COMPLEMENT", "BOOK_UNREADABLE")


def test_no_profitable_complement_available():
    # UP bought at 0.99 with a 0.01 maker fee: any complement leaves floor <= 0
    c = dict(CFG, maker_fee_per_share=D("0.01"))
    qty, cost = _one("UP", "0.99")
    cost["UP"] += D("0.01")
    t = PL.complement_target(qty=qty, cost=cost, pending=[], book={"bid": "0.97", "ask": "0.99"}, cfg=c)
    assert t["why"] == "NO_PROFITABLE_COMPLEMENT" and "price" not in t
    # and the gate (never locked) still behaves like the baseline
    assert PL.gate(qty=qty, cost=cost, fills=[("UP", D(1), D("1.00"))], pending=[],
                   candidate=("DOWN", D(1), D("0.02"), D("0.01")), book=None, cfg=c)[0]


def test_monotonic_move_away_complement_price_follows_book_not_a_ladder():
    """UP opened at 0.30, market runs to UP 0.90: the DOWN bid (0.09) is the executable target."""
    qty, cost = _one("UP", "0.30")
    t = PL.complement_target(qty=qty, cost=cost, pending=[], book={"bid": "0.90", "ask": "0.92"}, cfg=CFG)
    assert t["light"] == "DOWN" and D(t["price"]) == D("0.08")
    assert D(t["floor_after"]) == 1 - D("0.30") - D("0.08")


def test_reversal_against_the_lot_caps_price_at_lot_derived_max():
    """UP opened at 0.70, market reverses to UP 0.20: DOWN bid 0.78 > px_max 0.30 -> rest at 0.29."""
    qty, cost = _one("UP", "0.70")
    t = PL.complement_target(qty=qty, cost=cost, pending=[], book={"bid": "0.20", "ask": "0.22"}, cfg=CFG)
    assert D(t["px_max"]) == D("0.30") and D(t["price"]) == D("0.29")
    assert D(t["ev"]) == D("0.50")                     # DOWN mid 0.79 - 0.29: complement is +EV


def test_partial_fill_and_pending_shrink_the_complement():
    qty, cost = inv("1", "0.40", "0.4", "0.24")        # DOWN partially filled 0.4 of 1 @0.60
    pend = [("DOWN", D("0.6"), D("0.60"), Z)]
    t = PL.complement_target(qty=qty, cost=cost, pending=pend, book={"bid": "0.38", "ask": "0.40"}, cfg=CFG)
    # pending DOWN reserved at its worst case (UP outcome pays for it): light side is still DOWN
    p = PL.outcome_payoffs(qty, cost, pend)
    assert p["UP"] == D("1") - D("0.64") - D("0.36") and p["DOWN"] == D("0.4") - D("0.64")
    assert t["light"] == "DOWN" and D(t["gap_shares"]) == p["UP"] - p["DOWN"]


def test_size_by_dollar_downside():
    qty, cost = _one("UP", "0.40", q="2")
    t = PL.complement_target(qty=qty, cost=cost, pending=[], book={"bid": "0.40", "ask": "0.42"}, cfg=CFG,
                             max_downside_usd="0.30")
    assert D(t["qty"]) * D(t["price"]) <= D("0.30") and D(t["qty"]) < 2
