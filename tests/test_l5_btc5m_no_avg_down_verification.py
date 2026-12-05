"""NO AVERAGING DOWN: release verification (outstanding orders, cancels in
flight, partial fills, restarts, recovery, completion, lock-and-grow).

What these pin, beyond tests/test_l5_btc5m_no_avg_down.py:

1. COLLECTIVE BOUND. Everything below a side's threshold that the guard
   keeps (resting and new), plus everything on that side the guard does not
   judge but that can fill (cancels in flight, recovery, at/above-threshold
   orders), never exceeds the side's deficit -- unless the unjudged part
   alone already does, in which case the guard keeps nothing below the
   threshold. Checked by property over random books of orders.
2. CANCELS IN FLIGHT COUNT. An order cancelled by this step's plan, or
   resting with `cancel_pending`, can still fill until the venue confirms,
   whatever its price: it consumes the budget and is never cancelled twice.
3. RECOVERY IS NEVER TOUCHED. STRADDLE_RECOVERY orders are never trimmed,
   withheld or cancelled by the guard; what they can buy is counted. End to
   end, the recovery a runaway produces is identical with the guard on.
4. COMPLETION IS NEVER TOUCHED. A completion up to the deficit is kept at
   any price; through decide(), a pure completion step is identical.
5. ONLY REMOVES. Through decide() with lock-and-grow on, the guard never
   adds or enlarges an order and never removes a cancel.
6. ANCHOR DURABILITY. Partial fills update the anchor; it is persisted with
   the ledger and identical after restart; when absent for a held side it is
   reconstructed from our filled orders as the HIGHEST fill price (never
   looser than the true last fill), and a held side with no anchor at all is
   completion-only (fail closed), never unguarded.
"""
from __future__ import annotations

import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_one_sided_control import (     # noqa: F401
    _controller_on, inv, live_params)

STEP, MINQ = D("0.01"), D("0.01")


def _inv(uq="0", uc="0", dq="0", dc="0"):
    return {C.UP: (D(uq), D(uc)), C.DOWN: (D(dq), D(dc))}


def _buy(side, price, qty, reason="STRADDLE_LEG"):
    return C._place(side, D(price), D(qty), reason)


def _rest(oid, side, price, qty, age=5.0, **kw):
    o = {"id": oid, "side": side, "price": D(price), "qty": D(qty),
         "age_s": age}
    o.update(kw)
    return o


def run(i, want, last, tol="0", rest=(), pend=()):
    want = list(want)
    out = C._no_avg_down(i, list(rest), list(pend), want, last, D(tol),
                         STEP, MINQ)
    for o in out["_drop"]:
        want.remove(o)
    for o, q in out["_trim"]:
        o["qty"] = q
    return out, want


# ----------------------------------------------------- 2. cancels in flight

def test_an_order_cancelled_this_step_still_consumes_the_budget():
    i = _inv("0.10", "0.05", "0.07", "0.035")               # DOWN deficit 0.03
    #: the plan cancels r1 (0.03 @ 0.40) and places its replacement: until
    #: the venue confirms the cancel both could fill, which would extend
    want = [{"op": "CANCEL", "id": "r1"}, _buy(C.DOWN, "0.41", "0.03")]
    out, after = run(i, want, {C.DOWN: D("0.50")},
                     rest=[_rest("r1", C.DOWN, "0.40", "0.03")])
    assert [o for o in after if o.get("op") == "PLACE"] == []
    assert out["withheld"] == ["DOWN@0.41"] and out["cancelled"] == []


def test_a_resting_cancel_pending_order_counts_and_is_not_recancelled():
    #: outside unified sizing the executor's cancel_pending orders arrive in
    #: `rest` itself, not in `pend`
    i = _inv("0.10", "0.05", "0.07", "0.035")
    rest = [_rest("p", C.DOWN, "0.30", "0.02", cancel_pending=True),
            _rest("k", C.DOWN, "0.40", "0.02", age=9.0)]
    out, _ = run(i, [], {C.DOWN: D("0.50")}, rest=rest)
    #: 0.03 - 0.02 in flight = 0.01 left: 'k' (0.02) no longer fits
    assert out["cancelled"] == ["k"]


# ------------------------------------------------------------ 3. recovery

def test_recovery_is_never_trimmed_withheld_or_cancelled_but_is_counted():
    i = _inv("0.10", "0.05")                                 # UP deficit 0
    rec_new = _buy(C.UP, "0.20", "0.05", C.RECOVERY_REASON)
    rec_rest = _rest("rr", C.UP, "0.25", "0.04", reason=C.RECOVERY_REASON)
    out, after = run(i, [rec_new], {C.UP: D("0.50")}, rest=[rec_rest])
    assert after == [rec_new] and out["cancelled"] == []
    #: on the light side, recovery consumes the deficit first
    i = _inv("0.10", "0.05", "0.05", "0.02")                 # DOWN deficit 0.05
    want = [_buy(C.DOWN, "0.30", "0.04", C.RECOVERY_REASON),
            _buy(C.DOWN, "0.30", "0.04")]
    out, after = run(i, want, {C.DOWN: D("0.40")})
    assert [(o["reason"], o["qty"]) for o in after] == \
        [(C.RECOVERY_REASON, D("0.04")), ("STRADDLE_LEG", D("0.01"))]


# ---------------------------------------------------------- 4. completion

def test_completion_up_to_the_deficit_is_kept_at_any_price():
    i = _inv("0.10", "0.06", "0.02", "0.012")                # DOWN deficit 0.08
    for px in ("0.02", "0.30", "0.59", "0.61", "0.95"):
        w = [_buy(C.DOWN, px, "0.08", "STRADDLE_COMPLETION")]
        out, after = run(i, w, {C.DOWN: D("0.60")})
        assert after == w and not out["withheld"] and not out["trimmed"]


# ------------------------------------------------------ 6. missing anchors

def test_a_held_side_without_an_anchor_is_completion_only():
    i = _inv("0.10", "0.05", "0.04", "0.02")
    w = [_buy(C.UP, "0.70", "0.05"), _buy(C.DOWN, "0.30", "0.10")]
    out, after = run(i, w, {})
    #: UP heavy: nothing; DOWN light (deficit 0.06): trimmed to 0.06
    assert [(o["side"], o["qty"]) for o in after] == [(C.DOWN, D("0.06"))]
    assert sorted(out["anchor_missing"]) == [C.DOWN, C.UP]
    #: a side we do not hold has nothing to average down
    out, after = run(_inv("0.10", "0.05"), [_buy(C.DOWN, "0.30", "0.03")], {})
    assert len(after) == 1 and out["anchor_missing"] == [C.UP]


# --------------------------------------------- 1. the collective bound

def test_property_kept_below_threshold_never_extends_collectively():
    rng = random.Random(20261205)
    reasons = ("STRADDLE_LEG", "STRADDLE_LEG", "STRADDLE_COMPLETION",
               C.RECOVERY_REASON)
    for n in range(3000):
        q = {s: D(rng.randint(0, 30)) / 100 for s in C.SIDES}
        i = _inv(q[C.UP], q[C.UP] / 2, q[C.DOWN], q[C.DOWN] / 2)
        last = {s: D(rng.randint(5, 95)) / 100 for s in C.SIDES
                if rng.random() < 0.85}
        rest = [_rest("r%d" % k, rng.choice(C.SIDES),
                      D(rng.randint(1, 99)) / 100,
                      D(rng.randint(1, 8)) / 100, age=rng.random() * 60,
                      reason=rng.choice(reasons),
                      **({"cancel_pending": True} if rng.random() < 0.15
                         else {}))
                for k in range(rng.randint(0, 5))]
        pend = [_rest("p%d" % k, rng.choice(C.SIDES),
                      D(rng.randint(1, 99)) / 100,
                      D(rng.randint(1, 8)) / 100)
                for k in range(rng.randint(0, 2))]
        want = [{"op": "CANCEL", "id": o["id"]} for o in rest
                if rng.random() < 0.2]
        want += [_buy(rng.choice(C.SIDES), D(rng.randint(1, 99)) / 100,
                      D(rng.randint(1, 10)) / 100, rng.choice(reasons))
                 for _ in range(rng.randint(0, 4))]
        tol = rng.choice(["0", "0.01", "0.02"])
        out, after = run(i, want, last, tol=tol, rest=rest, pend=pend)
        #: not kept: cancelled by the plan, or by the guard itself
        cx = {o["id"] for o in after if o.get("op") == "CANCEL"} | \
            set(out["cancelled"])
        placed = [o for o in after if o.get("op", "PLACE") == "PLACE"]
        for s in C.SIDES:
            if s not in out["threshold"]:
                assert s not in last and q[s] == 0
                continue
            thr = D(out["threshold"][s])
            deficit = q[C.DOWN if s == C.UP else C.UP] - q[s]

            def judged(o):
                return (o.get("reason") != C.RECOVERY_REASON
                        and o["price"] < thr)
            fixed = sum((o["qty"] for o in pend if o["side"] == s), D(0))
            fixed += sum((o["qty"] for o in rest if o["side"] == s
                          and (o["id"] in {w["id"] for w in want
                                           if w.get("op") == "CANCEL"}
                               or o.get("cancel_pending")
                               or not judged(o))), D(0))
            fixed += sum((o["qty"] for o in placed if o["side"] == s
                          and not judged(o)), D(0))
            kept = sum((o["qty"] for o in rest if o["side"] == s
                        and judged(o) and not o.get("cancel_pending")
                        and o["id"] not in cx), D(0))
            kept += sum((o["qty"] for o in placed if o["side"] == s
                         and judged(o)), D(0))
            assert kept <= max(D(0), deficit - fixed), (n, s, i, last, rest,
                                                        pend, want, out)
            #: AN ORDER THE GUARD CANCELS IS STILL IN FLIGHT THIS STEP: it
            #: can fill until the venue confirms. So NEW below-threshold
            #: buys get only what is left after every resting judged order
            #: that can still fill, kept or just cancelled. (Defect found
            #: 2026-12-05 by the late-cutoff property test: a step that
            #: cancelled an old leg and trimmed a new one could extend.)
            pc = {w["id"] for w in want if w.get("op") == "CANCEL"}
            live_rest = sum((o["qty"] for o in rest if o["side"] == s
                             and judged(o) and not o.get("cancel_pending")
                             and o["id"] not in pc), D(0))
            new_judged = sum((o["qty"] for o in placed if o["side"] == s
                              and judged(o)), D(0))
            assert new_judged <= max(D(0), deficit - fixed - live_rest), (
                n, s, i, last, rest, pend, want, out)
        #: never cancels an order already being cancelled
        assert not set(out["cancelled"]) & {o["id"] for o in rest
                                            if o.get("cancel_pending")}
        assert not set(out["cancelled"]) & {w["id"] for w in want
                                            if w.get("op") == "CANCEL"}


# ------------------------------------- 5. through decide(): only removes

def _sig(r):
    places = sorted((o["side"], str(o["price"]), o.get("reason"))
                    for o in r["orders"] if o.get("op", "PLACE") == "PLACE")
    qty = {}
    for o in r["orders"]:
        if o.get("op", "PLACE") == "PLACE":
            k = (o["side"], str(o["price"]), o.get("reason"))
            qty[k] = qty.get(k, D(0)) + D(str(o["qty"]))
    cancels = {o["id"] for o in r["orders"] if o.get("op") == "CANCEL"}
    return places, qty, cancels


def test_decide_with_lock_and_grow_only_ever_removes(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    rng = random.Random(7)
    lock = dict(straddle_unified_sizing=True,
                straddle_trajectory_dip_usd=D("0.02"),
                straddle_trajectory_lock_preserve=True,
                straddle_trajectory_lock_min_usd=D("0.01"))
    changed = 0
    for n in range(300):
        bid = D(rng.randint(5, 93)) / 100
        ask = bid + D(rng.choice([1, 1, 2, 3])) / 100
        uq, dq = (D(rng.randint(0, 20)) / 100 for _ in range(2))
        held = inv(str(uq), str(uq * bid), str(dq), str(dq * (1 - ask)))
        resting = [{"id": "o%d" % k, "side": rng.choice(C.SIDES),
                    "price": str(D(rng.randint(5, 90)) / 100),
                    "qty": str(D(rng.randint(1, 6)) / 100),
                    "age_s": rng.random() * 40,
                    "reason": rng.choice(["STRADDLE_LEG",
                                          "STRADDLE_COMPLETION"])}
                   for k in range(rng.randint(0, 3))]
        last = {s: D(rng.randint(10, 90)) / 100 for s in C.SIDES
                if (uq if s == C.UP else dq) > 0}
        kw = dict(book={"bid": str(bid), "ask": str(ask), "age_s": 0.1},
                  t_in_window_s=float(rng.randint(5, 200)), inventory=held,
                  resting=resting, p_up=None, p_source="VENUE_INDEX",
                  p_age_s=1.0, last_fill_px=last)
        off = C.decide(params=live_params(**lock), **kw)
        on = C.decide(params=live_params(straddle_no_avg_down_tol=D("0"),
                                         **lock), **kw)
        p0, q0, c0 = _sig(off)
        p1, q1, c1 = _sig(on)
        assert set(p1) <= set(p0), n
        assert all(q1[k] <= q0[k] for k in q1), n
        assert c0 <= c1, n
        changed += (p0, q0, c0) != (p1, q1, c1)
    assert changed > 0          # non-vacuous


def test_decide_pure_completion_step_is_identical(monkeypatch):
    """UP held, DOWN light: whatever decide() places on DOWN up to the
    deficit is unchanged by an anchor ABOVE every DOWN price."""
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    held = inv("0.10", "0.050", "0.02", "0.009")
    for bid, ask in (("0.50", "0.51"), ("0.60", "0.61"), ("0.40", "0.41")):
        kw = dict(book={"bid": bid, "ask": ask, "age_s": 0.1},
                  t_in_window_s=60.0, inventory=held, resting=[],
                  p_up=None, p_source="VENUE_INDEX", p_age_s=1.0,
                  last_fill_px={C.UP: D("0.50"), C.DOWN: D("0.99")})
        off = C.decide(params=live_params(), **kw)
        on = C.decide(params=live_params(straddle_no_avg_down_tol=D("0")),
                      **kw)
        down0 = sum((D(str(o["qty"])) for o in off["orders"]
                     if o.get("op", "PLACE") == "PLACE"
                     and o["side"] == C.DOWN), D(0))
        down1 = sum((D(str(o["qty"])) for o in on["orders"]
                     if o.get("op", "PLACE") == "PLACE"
                     and o["side"] == C.DOWN), D(0))
        assert down1 == min(down0, D("0.08")), (bid, down0, down1)


# ----------------------------------- 6. the anchor through the executor

from tests.test_l5_btc5m_execution import (          # noqa: E402,F401
    FIRST, MARKET, Rig, armed, clean_env, opened)


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def test_partial_fills_update_the_anchor_and_leave_the_rest_resting(
        rig, armed, monkeypatch):
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_TOL_ENV, "0")
    opened(rig)
    rig.venue.fill("v1", "0.05")                    # partial: 0.05 of 0.17
    rig.tick().step()
    assert rig.ex.last_fill_px(MARKET) == {"UP": FIRST[1]}
    left = [o for o in rig.ex._resting(MARKET, None) if o["side"] == "UP"]
    assert left and left[0]["qty"] == FIRST[2] - D("0.05")
    rig.restart()
    assert rig.ex.last_fill_px(MARKET) == {"UP": FIRST[1]}
    rig.venue.fill("v1")                            # cumulative: the rest
    rig.tick().step()
    leg = rig.disk()["inventory"][MARKET]["UP"]
    assert D(leg["qty"]) == FIRST[2] and leg["last_px"] == str(FIRST[1])
    rig.restart()
    assert rig.ex.last_fill_px(MARKET) == {"UP": FIRST[1]}


def test_anchor_is_reconstructed_when_fills_predate_the_guard(
        rig, armed, monkeypatch):
    opened(rig)
    rig.venue.fill("v1", "0.05")
    rig.tick().step()                               # guard unset: no last_px
    assert "last_px" not in rig.disk()["inventory"][MARKET]["UP"]
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_TOL_ENV, "0")
    assert rig.ex.last_fill_px(MARKET) == {"UP": FIRST[1]}
    rig.restart()
    assert rig.ex.last_fill_px(MARKET) == {"UP": FIRST[1]}


def test_reconstruction_takes_the_highest_fill_price(rig, armed):
    """Two filled orders on one side, no recorded anchor: the stricter
    (higher) price is used, never the cheaper one."""
    led = rig.ex._ledger
    led["inventory"][MARKET] = {"DOWN": {"qty": "0.10", "cost": "0.035"}}
    led["orders"]["a"] = {"market": MARKET, "side": "DOWN", "qty": "0.05",
                          "filled_qty": "0.05", "filled_cost": "0.020"}
    led["orders"]["b"] = {"market": MARKET, "side": "DOWN", "qty": "0.05",
                          "filled_qty": "0.05", "filled_cost": "0.015"}
    led["orders"]["c"] = {"market": MARKET, "side": "DOWN", "qty": "0.05",
                          "filled_qty": "0", "filled_cost": "0"}
    assert rig.ex.last_fill_px(MARKET) == {"DOWN": D("0.4")}


# ---------------------------------- 3. recovery end to end, guard on/off

from tests.test_l5_btc5m_recovery_optin import (     # noqa: E402,F401
    FALL, _rig, maker, production, recovery_orders, runaway)


def test_runaway_recovery_is_identical_with_the_guard_on(tmp_path, maker,
                                                         monkeypatch):
    a = _rig(tmp_path / "off")
    runaway(a, FALL)
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_TOL_ENV, "0")
    b = _rig(tmp_path / "on", monkeypatch)
    runaway(b, FALL)

    def rec(r):
        return [(o["side"], o["price"], o["qty"], o.get("post_only"))
                for o in recovery_orders(r)]
    assert rec(a) and rec(a) == rec(b)


# ------------------------------------------- 7. pre-registered A/B arms

def test_arm_is_off_unless_the_guard_is_configured(monkeypatch):
    monkeypatch.delenv(X.STRADDLE_NO_AVG_DOWN_TOL_ENV, raising=False)
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_ARM_ENV, "ALTERNATE")
    assert X.no_avg_down_arm(MARKET) == {"mode": "OFF", "arm": None,
                                         "on": False}


def test_arm_alternates_by_window_and_falls_back_to_control(monkeypatch):
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_TOL_ENV, "0")
    monkeypatch.delenv(X.STRADDLE_NO_AVG_DOWN_ARM_ENV, raising=False)
    assert X.no_avg_down_arm(MARKET)["on"] is True          # no ALTERNATE
    for v in ("alternate", "YES", "ALTERNATE "):
        monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_ARM_ENV, v)
        exp = v.strip() == "ALTERNATE"
        assert (X.no_avg_down_arm(MARKET)["mode"] == "ALTERNATE") is exp
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_ARM_ENV, "ALTERNATE")
    base = "cpc-btc-updown-5m-2026-12-05-"
    got = [X.no_avg_down_arm(base + hhmm + "z")["arm"]
           for hhmm in ("1500", "1505", "1510", "1515")]
    assert got == ["C", "G", "C", "G"]
    assert X.no_avg_down_arm("not-a-slug")["arm"] == "C"
    #: the lock-and-grow arm uses the same parity: G windows are B windows
    monkeypatch.setenv(X.STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV, "ALTERNATE")
    for hhmm in ("1500", "1505"):
        m = base + hhmm + "z"
        assert X.no_avg_down_arm(m)["on"] == X.lock_grow_arm(m)["on"]


def test_control_window_runs_without_the_guard_and_reports_its_arm(
        rig, armed, monkeypatch):
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_TOL_ENV, "0")
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_ARM_ENV, "ALTERNATE")
    rep = rig.step()                      # 12:00Z: window index 144 -> C
    assert rep["no_avg_down_arm"]["arm"] == "C"
    assert "no_avg_down" not in (rep.get("sizing_eval") or {})
