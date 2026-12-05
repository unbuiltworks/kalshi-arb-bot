"""LATE-EXTENSION CUTOFF (`Params.straddle_late_extend_cutoff_s`).

From t >= cutoff every BUY is completion-only on both sides. It is the
no-averaging-down rule with both anchors at 1, so it inherits that rule's
accounting. What these pin:

1. OFF IS IDENTICAL. Unset (None), decide() is byte-identical, with no report
   key. Before the cutoff it is identical to the same params without it.
2. ONLY REMOVES. At/after the cutoff, with lock-and-grow and the guard on,
   it never adds or enlarges an order and never removes a cancel.
3. NEVER EXTENDS, COLLECTIVELY. At/after the cutoff, everything on a side
   that can still fill and is not recovery or a cancel in flight never
   exceeds that side's deficit net of what recovery and cancels in flight
   can buy.
4. COMPLETION AND RECOVERY ARE UNTOUCHED. A completion up to the deficit is
   kept at any price; a recovery order is never trimmed, withheld or
   cancelled.
5. FLAT LATE MEANS NO NEW FIRST LEG.
6. ENV: unset is off; bad values are the strictest reading (0 s).
"""
from __future__ import annotations

import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_one_sided_control import (     # noqa: F401
    _controller_on, inv, live_params, tup)

LOCK = dict(straddle_unified_sizing=True,
            straddle_trajectory_dip_usd=D("0.02"),
            straddle_trajectory_lock_preserve=True,
            straddle_trajectory_lock_min_usd=D("0.01"))


def _sig(r):
    qty = {}
    for o in r["orders"]:
        if o.get("op", "PLACE") == "PLACE":
            k = (o["side"], str(o["price"]), o.get("reason"))
            qty[k] = qty.get(k, D(0)) + D(str(o["qty"]))
    cancels = {o["id"] for o in r["orders"] if o.get("op") == "CANCEL"}
    return qty, cancels


def _state(rng):
    bid = D(rng.randint(5, 93)) / 100
    ask = bid + D(rng.choice([1, 1, 2, 3])) / 100
    uq, dq = (D(rng.randint(0, 20)) / 100 for _ in range(2))
    held = inv(str(uq), str(uq * bid), str(dq), str(dq * (1 - ask)))
    resting = [{"id": "o%d" % k, "side": rng.choice(C.SIDES),
                "price": str(D(rng.randint(5, 90)) / 100),
                "qty": str(D(rng.randint(1, 6)) / 100),
                "age_s": rng.random() * 40,
                "reason": rng.choice(["STRADDLE_LEG", "STRADDLE_COMPLETION",
                                      "STRADDLE_LEG", C.RECOVERY_REASON]),
                **({"cancel_pending": True} if rng.random() < 0.15 else {})}
               for k in range(rng.randint(0, 3))]
    last = {s: D(rng.randint(10, 90)) / 100 for s in C.SIDES
            if (uq if s == C.UP else dq) > 0}
    return dict(book={"bid": str(bid), "ask": str(ask), "age_s": 0.1},
                inventory=held, resting=resting, p_up=None,
                p_source="VENUE_INDEX", p_age_s=1.0, last_fill_px=last)


# ------------------------------------------------------------ 1. off

@pytest.mark.parametrize("t", [10.0, 179.9, 180.0, 250.0])
def test_unset_is_identical_and_reports_nothing(t, monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    rng = random.Random(int(t))
    for _ in range(40):
        kw = _state(rng)
        a = C.decide(params=live_params(**LOCK), t_in_window_s=t, **kw)
        b = C.decide(params=live_params(straddle_late_extend_cutoff_s=None,
                                        **LOCK), t_in_window_s=t, **kw)
        assert a == b
        assert "late_extend_cutoff" not in (a.get("evaluation") or {})


def test_before_the_cutoff_decisions_are_identical(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    rng = random.Random(11)
    for n in range(200):
        kw = _state(rng)
        t = float(rng.randint(1, 179))
        a = C.decide(params=live_params(straddle_no_avg_down_tol=D("0"),
                                        **LOCK), t_in_window_s=t, **kw)
        b = C.decide(params=live_params(straddle_no_avg_down_tol=D("0"),
                                        straddle_late_extend_cutoff_s=180.0,
                                        **LOCK), t_in_window_s=t, **kw)
        assert _sig(a) == _sig(b), n
        assert (b["evaluation"].get("late_extend_cutoff") or {}).get(
            "why", "BEFORE_CUTOFF") == "BEFORE_CUTOFF"


# ------------------------------------- 2 + 3. only removes, never extends

def test_after_the_cutoff_only_removes_and_never_extends(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    rng = random.Random(5)
    changed = 0
    for n in range(400):
        kw = _state(rng)
        t = float(rng.randint(180, 268))
        base = dict(LOCK)
        if rng.random() < 0.5:
            base["straddle_no_avg_down_tol"] = D("0")
        off = C.decide(params=live_params(**base), t_in_window_s=t, **kw)
        on = C.decide(params=live_params(straddle_late_extend_cutoff_s=180.0,
                                         **base), t_in_window_s=t, **kw)
        q0, c0 = _sig(off)
        q1, c1 = _sig(on)
        assert set(q1) <= set(q0), n
        assert all(q1[k] <= q0[k] for k in q1), n
        assert c0 <= c1, n
        changed += (q0, c0) != (q1, c1)
        #: the collective bound, per side. Cancels the CUTOFF sends are told
        #: apart from cancels already in the plan (requote, guard), which
        #: it must treat as in flight.
        held = tup(kw["inventory"])
        rest = kw["resting"]
        mine_cx = set((on["evaluation"].get("late_extend_cutoff") or {})
                      .get("cancelled", []))
        plan_cx = c1 - mine_cx
        placed = [o for o in on["orders"] if o.get("op", "PLACE") == "PLACE"
                  and o.get("intent", "BUY") == "BUY"]

        def rec(o):
            return o.get("reason") == C.RECOVERY_REASON

        def flight(o):
            return bool(o.get("cancel_pending")) or o["id"] in plan_cx
        for s in C.SIDES:
            o_ = C.DOWN if s == C.UP else C.UP
            deficit = held[o_][0] - held[s][0]
            fixed = sum((D(o["qty"]) for o in rest if o["side"] == s
                         and (rec(o) or flight(o))), D(0))
            fixed += sum((D(str(o["qty"])) for o in placed
                          if o["side"] == s and rec(o)), D(0))
            live = [o for o in rest if o["side"] == s and not rec(o)
                    and not flight(o)]
            kept = sum((D(o["qty"]) for o in live
                        if o["id"] not in mine_cx), D(0))
            #: resting legs kept never exceed what the deficit leaves
            assert kept <= max(D(0), deficit - fixed), (n, s, kw, on)
            #: new legs only from what is left after EVERY live resting leg,
            #: kept or just cancelled (a cancel in flight can still fill)
            new = sum((D(str(o["qty"])) for o in placed
                       if o["side"] == s and not rec(o)), D(0))
            live_q = sum((D(o["qty"]) for o in live), D(0))
            assert new <= max(D(0), deficit - fixed - live_q), (n, s, kw, on)
    assert changed > 0          # non-vacuous


# ------------------------------------- 4. completion and recovery untouched

def test_completion_up_to_the_deficit_is_kept_at_any_price():
    i = tup(inv("0.10", "0.05", "0.02", "0.01"))        # DOWN deficit 0.08
    for px in ("0.02", "0.40", "0.95"):
        want = [C._place(C.DOWN, D(px), D("0.08"), "STRADDLE_COMPLETION")]
        out = C._no_avg_down(i, [], [], want, {C.UP: C.ONE, C.DOWN: C.ONE},
                             D("0"), D("0.01"), D("0.01"))
        assert out["_drop"] == [] and out["_trim"] == [] and \
            out["cancelled"] == [], px


def test_recovery_is_never_touched_but_is_counted():
    i = tup(inv("0.10", "0.05", "0.02", "0.01"))        # DOWN deficit 0.08
    rec = {"id": "r", "side": C.DOWN, "price": D("0.70"), "qty": D("0.05"),
           "age_s": 3.0, "reason": C.RECOVERY_REASON}
    want = [C._place(C.DOWN, D("0.30"), D("0.08"), "STRADDLE_COMPLETION")]
    out = C._no_avg_down(i, [rec], [], want, {C.UP: C.ONE, C.DOWN: C.ONE},
                         D("0"), D("0.01"), D("0.01"))
    assert out["cancelled"] == []
    assert [(o["side"], q) for o, q in out["_trim"]] == [(C.DOWN, D("0.03"))]


# ------------------------------------- 5. flat late: no new first leg

@pytest.mark.parametrize("bid,ask", [("0.30", "0.31"), ("0.50", "0.51"),
                                     ("0.70", "0.71")])
def test_flat_after_the_cutoff_places_nothing(bid, ask, monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    kw = dict(book={"bid": bid, "ask": ask, "age_s": 0.1},
              t_in_window_s=200.0, inventory=inv(), resting=[], p_up=None,
              p_source="VENUE_INDEX", p_age_s=1.0)
    on = C.decide(params=live_params(straddle_late_extend_cutoff_s=180.0,
                                     **LOCK), **kw)
    assert [o for o in on["orders"] if o.get("op", "PLACE") == "PLACE"] == []
    assert on["evaluation"]["late_extend_cutoff"]["cutoff_s"] == 180.0


def test_completion_step_after_the_cutoff_keeps_the_deficit_only(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    held = inv("0.10", "0.050", "0.02", "0.009")
    for bid, ask in (("0.50", "0.51"), ("0.60", "0.61"), ("0.40", "0.41")):
        kw = dict(book={"bid": bid, "ask": ask, "age_s": 0.1},
                  t_in_window_s=200.0, inventory=held, resting=[],
                  p_up=None, p_source="VENUE_INDEX", p_age_s=1.0)
        off = C.decide(params=live_params(), **kw)
        on = C.decide(params=live_params(straddle_late_extend_cutoff_s=180.0),
                      **kw)
        down0 = [o for o in off["orders"] if o.get("side") == C.DOWN]
        down1 = [o for o in on["orders"] if o.get("side") == C.DOWN]
        #: the same DOWN orders at the same prices; only the part beyond
        #: the 0.08 deficit is trimmed (the completion itself is kept)
        assert [(o["price"], o.get("reason")) for o in down0] == \
            [(o["price"], o.get("reason")) for o in down1]
        assert sum(D(str(o["qty"])) for o in down1) == min(
            D("0.08"), sum(D(str(o["qty"])) for o in down0))
        #: nothing at all on the heavy UP side
        assert [o for o in on["orders"] if o.get("side") == C.UP
                and o.get("op", "PLACE") == "PLACE"] == []


# ------------------------------------------------------------- 6. env

def test_env_unset_is_off_and_bad_values_are_strictest(monkeypatch):
    monkeypatch.delenv(X.STRADDLE_LATE_EXTEND_CUTOFF_ENV, raising=False)
    assert X.straddle_late_extend_cutoff_s() is None
    for v, want in (("", None), (" ", None), ("180", 180.0), ("0", 0.0),
                    ("300", 300.0), ("301", 0.0), ("-1", 0.0), ("x", 0.0),
                    ("nan", 0.0), ("inf", 0.0)):
        monkeypatch.setenv(X.STRADDLE_LATE_EXTEND_CUTOFF_ENV, v)
        assert X.straddle_late_extend_cutoff_s() == want, v


def test_unreadable_param_is_strictest(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    kw = dict(book={"bid": "0.50", "ask": "0.51", "age_s": 0.1},
              t_in_window_s=5.0, inventory=inv(), resting=[], p_up=None,
              p_source="VENUE_INDEX", p_age_s=1.0)
    on = C.decide(params=live_params(straddle_late_extend_cutoff_s="x"), **kw)
    assert [o for o in on["orders"] if o.get("op", "PLACE") == "PLACE"] == []


# ------------------------------------------------ executor: the report

from tests.test_l5_btc5m_execution import (          # noqa: E402,F401
    FIRST, MARKET, Rig, armed, clean_env, opened)


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def test_step_reports_the_cutoff_only_when_configured(rig, armed,
                                                      monkeypatch):
    rep = rig.step()
    assert "late_extend_cutoff" not in (rep.get("sizing_eval") or {})
    monkeypatch.setenv(X.STRADDLE_LATE_EXTEND_CUTOFF_ENV, "0")
    rep = rig.tick().step()
    if "sizing_eval" in rep:
        assert rep["sizing_eval"]["late_extend_cutoff"]["cutoff_s"] == 0.0
