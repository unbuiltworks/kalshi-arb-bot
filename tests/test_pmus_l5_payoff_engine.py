"""PMUS_L5_PAYOFF (default 0 = off): the engine integration of the two-
outcome payoff sizing (src/pmus_l5_payoff.py). It may only SHRINK or DROP
a quantity the engine admitted; flag off never reaches it; no fair or an
error keeps the engine's decision; every cap and gate is unchanged. No
network, no orders, no money."""
from decimal import Decimal as D

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, _fill, bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _ladder, _levels
from tests.test_pmus_best_bid_acq_simple import WIDE_YES, _committed, _simple
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged, resting)


def _on(monkeypatch, **env):
    monkeypatch.setattr(M, "L5_PAYOFF", True)
    base = {"PMUS_L5_PAYOFF_RISK": "0.25", "PMUS_L5_PAYOFF_OPEN_RISK": "0",
            "PMUS_L5_PAYOFF_HEDGE_MAX_COST": "0.02",
            "PMUS_L5_PAYOFF_KEEP": "0.5", "PMUS_L5_PAYOFF_AS_USD": "0"}
    base.update(env)
    for k, v in base.items():
        monkeypatch.setenv(k, v)


def test_default_off():
    import os
    if os.getenv("PMUS_L5_PAYOFF") is None:
        assert M.L5_PAYOFF is False


def test_flag_off_never_reaches_payoff(bb, monkeypatch):
    e, v, box = bb

    def boom(*a, **k):
        raise AssertionError("payoff reached with the flag off")
    monkeypatch.setattr(e, "_payoff_qty", boom)
    monkeypatch.setattr(e, "_payoff_note", boom)
    _ladder(monkeypatch, v, n=3)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert len(_levels(v)) == 3
    _fill(v, "YES")
    e.step_market(SLUG)


def test_ladder_concentration_limited_opening_kept(bb, monkeypatch, capsys):
    """flat market, 3-level ladder at 0.2: the opening clip stands (open
    risk 0); deeper levels would add to the same side for ~5c of edge and
    must out-earn 0.25 x price -> dropped."""
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    _on(monkeypatch)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert _levels(v) == {D("0.55"): D("0.20")}
    rows = logged(capsys, "PAYOFF_DECISION")
    assert rows and {r["bid_kind"] for r in rows} == {"ladder"}
    assert any(r["qty"] == "0" for r in rows)


def test_risk_zero_keeps_the_admitted_ladder(bb, monkeypatch):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    _on(monkeypatch, PMUS_L5_PAYOFF_RISK="0")
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert _levels(v) == {D("0.55"): D("0.20"), D("0.54"): D("0.20"),
                          D("0.53"): D("0.20")}


def test_never_more_than_admitted(bb, monkeypatch):
    """property: whatever the held position, fair, price and size, the
    payoff quantity is never above the admitted one (shrink / drop only)."""
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    mk = e.b.m(SLUG)
    for risk in ("0", "0.05", "0.25"):
        _on(monkeypatch, PMUS_L5_PAYOFF_RISK=risk)
        for pos, cost in ((("0", "0"), ("0", "0")), (("3", "0"), ("1.5", "0")),
                          (("2", "5"), ("0.9", "2.6")),
                          (("4", "4"), ("1.8", "1.8"))):
            mk["pos"] = {"YES": pos[0], "NO": pos[1]}
            mk["cost"] = {"YES": cost[0], "NO": cost[1]}
            for p in ("0.30", "0.55", "0.75"):
                prob = dict(WIDE_YES, p=D(p), lo=D(p) - D("0.03"),
                            hi=D(p) + D("0.03"))
                for side in ("YES", "NO"):
                    for px in ("0.25", "0.45", "0.60", "0.85"):
                        for q in ("0.01", "0.2", "1", "3"):
                            out, why = e._payoff_qty(
                                SLUG, mk, prob, side, D(px), D(q), "new",
                                "0.01")
                            assert D(0) <= out <= D(q)
                            assert (why is None) == (out > 0)


def test_no_fair_keeps_engine_decision(bb, monkeypatch):
    e, v, box = bb
    _on(monkeypatch)
    mk = e.b.m(SLUG)
    box["prob"] = None
    q, why = e._payoff_qty(SLUG, mk, None, "YES", D("0.40"), D("0.5"),
                           "pairing")
    assert q == D("0.5") and why is None


def test_error_keeps_engine_decision(bb, monkeypatch, capsys):
    e, v, box = bb
    _on(monkeypatch)
    from src import pmus_l5_payoff as PO

    def bad(*a, **k):
        raise ValueError("boom")
    monkeypatch.setattr(PO, "buy_plan", bad)
    mk = e.b.m(SLUG)
    q, why = e._payoff_qty(SLUG, mk, dict(WIDE_YES), "YES", D("0.40"),
                           D("0.5"), "new")
    assert q == D("0.5") and why is None
    assert logged(capsys, "PAYOFF_ERROR")


def test_hedge_sized_and_expensive_hedge_dropped(bb, monkeypatch):
    """held 2 YES @ 0.50 (heavy YES): a NO bid at 0.45 pairs inside the
    pair cap. At a fair that makes NO slightly negative it is a cheap hedge
    sized to the 2-contract gap; at a fair that makes it very negative it
    is dropped (no unnecessary hedging)."""
    e, v, box = bb
    _on(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "1.00", "NO": "0"}
    # conservative NO fair = 1 - hi; NO at 0.45: net = (1 - hi) - 0.45
    near = dict(WIDE_YES, p=D("0.555"), lo=D("0.55"), hi=D("0.56"))
    q, why = e._payoff_qty(SLUG, mk, near, "NO", D("0.45"), D("5"),
                           "pairing")
    assert q == D("2") and why is None
    far = dict(WIDE_YES, p=D("0.70"), lo=D("0.68"), hi=D("0.72"))
    q2, why2 = e._payoff_qty(SLUG, mk, far, "NO", D("0.45"), D("2"),
                             "pairing")
    assert q2 == 0 and why2 == "payoff:hedge_too_expensive"


def test_owner_example_lock_through_engine(bb, monkeypatch):
    e, v, box = bb
    _on(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "15", "NO": "18"}
    mk["cost"] = {"YES": "6.75", "NO": "9.00"}
    fair = dict(WIDE_YES, p=D("0.31"), lo=D("0.30"), hi=D("0.32"))
    q, why = e._payoff_qty(SLUG, mk, fair, "YES", D("0.30"), D("10"),
                           "pairing")
    assert q == D("3") and why is None


def test_locked_logged_on_fill(bb, monkeypatch, capsys):
    e, v, box = bb
    _on(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "1", "NO": "1"}
    mk["cost"] = {"YES": "0.45", "NO": "0.45"}
    e._payoff_note(SLUG, mk)
    rows = logged(capsys, "PAYOFF_LOCKED")
    assert rows and rows[0]["pnl_yes"] == "0.10"
    mk["pos"]["YES"] = "3"
    mk["cost"]["YES"] = "1.45"
    e._payoff_note(SLUG, mk)
    assert logged(capsys, "PAYOFF_UNLOCKED")


def test_final_gate_pair_cap_unchanged(bb, monkeypatch):
    """the pair-cost ceiling is a final_gate limit the flag does not touch:
    held NO avg 0.60 refuses a YES bid at 0.40 (1.00 > 0.97) with the flag
    on even though the payoff would lock."""
    e, v, box = bb
    _on(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "0", "NO": "3"}
    mk["cost"] = {"YES": "0", "NO": "1.80"}
    why = e.final_gate(SLUG, "YES", D("0.40"), D("1"), "rn1_open")
    assert why is not None and why.startswith("pair_cost_above_cap")


# ---- PMUS_L5_PAYOFF_ACTIVE: payoff-driven generation ----------------------

def _active(monkeypatch, **env):
    _on(monkeypatch, **env)
    monkeypatch.setattr(M, "L5_PAYOFF_ACTIVE", True)


def test_active_default_off():
    import os
    if os.getenv("PMUS_L5_PAYOFF_ACTIVE") is None:
        assert M.L5_PAYOFF_ACTIVE is False


def test_active_generates_lock_and_logs_legacy_refusal(bb, monkeypatch,
                                                       capsys):
    """owner-shaped book: heavy NO, YES cheap at the touch. The active pass
    plans a YES bid that locks both outcomes; whatever the legacy join says
    is recorded beside it."""
    e, v, box = bb
    _active(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "1", "NO": "1.2"}
    mk["cost"] = {"YES": "0.45", "NO": "0.40"}
    box["prob"] = dict(WIDE_YES, p=D("0.40"), lo=D("0.39"), hi=D("0.41"))
    v.bid, v.ask = D("0.38"), D("0.40")
    b = e._payoff_active(SLUG, mk, box["prob"], {"YES": D("0.38"),
                         "NO": D("0.60")}, {"YES": D("0.40"),
                         "NO": D("0.62")}, D("0.01"),
                         {"YES": None, "NO": None}, None, {"min_qty": "0.01"})
    assert "YES" in b and b["YES"]["qty"] > 0
    want, q = {}, {}
    e._payoff_active_want(SLUG, mk, "YES", b["YES"],
                          {"YES": {"ok": False, "why": "acq_not_favoured"}},
                          want, q, {"min_qty": "0.01"})
    rows = logged(capsys, "PAYOFF_ACTIVE")
    if want.get("YES"):
        assert rows and rows[-1]["legacy_refusal"] == "acq_not_favoured"
    else:
        assert q["why_YES"].startswith("payoff_active:")


def test_active_respects_pair_cap(bb, monkeypatch):
    e, v, box = bb
    _active(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "0", "NO": "3"}
    mk["cost"] = {"YES": "0", "NO": "1.80"}
    want, q = {}, {}
    e._payoff_active_want(SLUG, mk, "YES",
                          {"px": D("0.40"), "qty": D(3), "k": 0, "why": "x",
                           "locks": True, "dj": D(1)},
                          {"YES": {"ok": True}}, want, q, {"min_qty": "1"})
    assert "YES" not in want and q["why_YES"] == "payoff_active:bb_pair_cap"


def test_active_no_fair_nothing(bb, monkeypatch):
    e, v, box = bb
    _active(monkeypatch)
    monkeypatch.setattr(e, "_bb_admit", lambda *a, **k: {"net": None})
    mk = e.b.m(SLUG)
    assert e._payoff_active(SLUG, mk, dict(WIDE_YES),
                            {"YES": D("0.5"), "NO": D("0.49")},
                            {"YES": D("0.51"), "NO": D("0.5")}, D("0.01"),
                            {}, None, {"min_qty": "0.01"}) == {}


def test_active_flag_off_unreached(bb, monkeypatch):
    e, v, box = bb
    _on(monkeypatch)
    monkeypatch.setattr(e, "_payoff_active",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)


def test_active_step_market_runs_and_places_through_gates(bb, monkeypatch):
    e, v, box = bb
    _active(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "0", "NO": "0.4"}
    mk["cost"] = {"YES": "0", "NO": "0.20"}
    box["prob"] = dict(WIDE_YES, p=D("0.50"), lo=D("0.49"), hi=D("0.51"))
    v.bid, v.ask = D("0.44"), D("0.46")
    e.step_market(SLUG)
    for px, qty in _levels(v).items():
        assert px + D("0.50") <= D(str(R.PAIR_CAP)) or px < D("0.48")


def test_active_touch_move_keeps_queue(bb, monkeypatch, capsys):
    """an ACTIVE bid rests; the touch moves up one tick with the fair
    unchanged: no 'payoff:' cancel (queue place kept)."""
    e, v, box = bb
    _simple(monkeypatch, clip="1", min_qty="1")
    _active(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "0", "NO": "2"}
    mk["cost"] = {"YES": "0", "NO": "0.90"}
    box["prob"] = dict(WIDE_YES, p=D("0.50"), lo=D("0.49"), hi=D("0.51"))
    v.bid, v.ask = D("0.44"), D("0.47")
    e.step_market(SLUG)
    placed = [o for o in mk["orders"].values()
              if o.get("open") and o.get("payoff_active")]
    assert placed, logged(capsys, "PAYOFF_ACTIVE")
    v.bid = D("0.45")
    e.step_market(SLUG)
    cancels = [r for r in logged(capsys, "BEST_BID_CANCEL")
               if str(r.get("reason", "")).startswith("payoff:")]
    assert not cancels, [(r["reason"], r["px"]) for r in cancels]
    assert any(o.get("open") and o["px"] == placed[0]["px"]
               for o in mk["orders"].values())


def test_active_legacy_sides_only_favourite_or_pairing(bb, monkeypatch):
    e, v, box = bb
    _active(monkeypatch)
    monkeypatch.setattr(M, "L5_PAYOFF_ACTIVE_SIDES", "legacy")
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "0", "NO": "0"}
    mk["cost"] = {"YES": "0", "NO": "0"}
    mk["acq_fav"] = "YES"
    prob = dict(WIDE_YES, p=D("0.50"), lo=D("0.49"), hi=D("0.51"))
    args = ({"YES": D("0.44"), "NO": D("0.44")},
            {"YES": D("0.56"), "NO": D("0.56")}, D("0.01"),
            {"YES": None, "NO": None}, None, {"min_qty": "0.01"})
    out = e._payoff_active(SLUG, mk, prob, *args)
    assert "NO" not in out
    mk["pos"] = {"YES": "1", "NO": "0"}        # NO now pairs held YES
    mk["cost"] = {"YES": "0.44", "NO": "0"}
    out = e._payoff_active(SLUG, mk, prob, *args)
    assert "NO" in out


def test_active_same_price_rechecks_excess_inventory(bb, monkeypatch):
    """A resting hedge must shrink when its current gap shrinks, even
    when the best quote price is unchanged."""
    e, v, box = bb
    _active(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "0", "NO": "1"}
    mk["cost"] = {"YES": "0", "NO": "0.50"}
    monkeypatch.setattr(e, "_bb_admit",
                        lambda *a, **k: {"net": D("-0.01")})
    monkeypatch.setenv("PMUS_L5_PAYOFF_RISK", "0.25")
    monkeypatch.setenv("PMUS_L5_PAYOFF_HEDGE_MAX_COST", "0.02")
    monkeypatch.setenv("PMUS_L5_PAYOFF_AS_USD", "0")
    best = {"px": D("0.45"), "qty": D("1"), "score": D("0.1275")}
    order = {"side": "YES", "px": "0.45", "qty": "3", "filled": "1"}
    got = e._payoff_retain(SLUG, mk, dict(WIDE_YES), order, best,
                           {"YES": D("0.45")}, D("0.01"))
    assert got == {"keep": False, "why": "excess_qty"}


def test_active_same_price_replenishes_small_remainder(bb, monkeypatch):
    """Replenishment is a size decision, not merely a price change."""
    e, v, box = bb
    _active(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "0", "NO": "0"}
    mk["cost"] = {"YES": "0", "NO": "0"}
    monkeypatch.setattr(e, "_bb_admit",
                        lambda *a, **k: {"net": D("0.05")})
    monkeypatch.setenv("PMUS_L5_PAYOFF_OPEN_RISK", "0")
    monkeypatch.setenv("PMUS_L5_PAYOFF_AS_USD", "0")
    monkeypatch.setenv("PMUS_L5_PAYOFF_MIN_GAIN", "0")
    best = {"px": D("0.45"), "qty": D("0.3"), "score": D("0.015")}
    order = {"side": "YES", "px": "0.45", "qty": "0.2", "filled": "0.1"}
    got = e._payoff_retain(SLUG, mk, dict(WIDE_YES), order, best,
                           {"YES": D("0.45")}, D("0.01"))
    assert got == {"keep": False, "why": "replenish"}


def test_active_same_price_valid_remainder_keeps_queue(bb, monkeypatch):
    e, v, box = bb
    _active(monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "0", "NO": "0"}
    mk["cost"] = {"YES": "0", "NO": "0"}
    monkeypatch.setattr(e, "_bb_admit",
                        lambda *a, **k: {"net": D("0.05")})
    monkeypatch.setenv("PMUS_L5_PAYOFF_OPEN_RISK", "0")
    monkeypatch.setenv("PMUS_L5_PAYOFF_AS_USD", "0")
    monkeypatch.setenv("PMUS_L5_PAYOFF_MIN_GAIN", "0")
    best = {"px": D("0.45"), "qty": D("0.2"), "score": D("0.01")}
    order = {"side": "YES", "px": "0.45", "qty": "0.2", "filled": "0"}
    got = e._payoff_retain(SLUG, mk, dict(WIDE_YES), order, best,
                           {"YES": D("0.45")}, D("0.01"))
    assert got["keep"] is True


def test_fractional_brain_plan_keeps_exact_levels_and_hold():
    from src import pmus_rn1_adaptive_size as AS
    a = [("YES", D("0.44"), D("0.2")),
         ("NO", D("0.51"), D("0.13"))]
    plans = AS.act_fractional_plans(a, "0.01", "0.01")
    assert len(plans) == 3
    assert tuple(a) in plans and (a[1],) in plans
    assert AS.act_fractional_valid([], a, "0.01", "0.01")
    assert not AS.act_fractional_valid(
        [("YES", D("0.44"), D("0.1"))], a, "0.01", "0.01")
    assert not AS.act_fractional_valid(
        [("YES", D("0.43"), D("0.2"))], a, "0.01", "0.01")
    assert not AS.act_fractional_valid([a[0], a[0]], a, "0.01", "0.01")


def test_payoff_brain_bridge_uses_existing_plan_and_counts_pending(
        bb, monkeypatch):
    e, v, box = bb
    mk = e.b.m(SLUG)
    want = {"YES": {"px": D("0.44"), "qty": D("0.2")},
            "NO": {"px": D("0.51"), "qty": D("0.13")}}
    pending = [{"id": "resting", "side": "YES", "px": "0.42",
                "qty": "0.07", "action": "BUY"},
               {"id": None, "side": "NO", "px": "0.50",
                "qty": "0.04", "action": "BUY"}]
    monkeypatch.setattr(e, "_payoff_whole_orders", lambda *a: pending)
    monkeypatch.setattr(e, "rn1_campaign_exposure",
                        lambda **k: {"spend": D(0), "unmatched": D(0)})
    monkeypatch.setattr(M, "l5_act", lambda scope: scope == "plan")

    def choose(slug, mk_, spec, tick, now, prob, touch, base,
               other_x, admitted, fractional_step):
        assert fractional_step == M.BB_QTY_STEP
        assert base == [("YES", D("0.42"), D("0.07"), False),
                        ("NO", D("0.50"), D("0.04"), False)]
        assert admitted == [("YES", D("0.44"), D("0.2")),
                            ("NO", D("0.51"), D("0.13"))]
        return {"plan": [admitted[0]], "why": "sub_plan",
                "reward_in_choice": True}

    monkeypatch.setattr(e, "l5_brain_act", choose)
    args = (SLUG, mk, {"min_qty": "0.01"}, D("0.01"), 100,
            dict(WIDE_YES), {"YES": D("0.44"), "NO": D("0.51")},
            want, None, set())
    filtered, lad, forecast = e._payoff_brain_plan(*args)
    assert filtered["YES"] == want["YES"] and filtered["NO"] is None
    assert want["NO"] is not None
    assert forecast["executed"] and forecast["reward_in_choice"]
    monkeypatch.setattr(M, "l5_act", lambda scope: False)
    filtered, lad, forecast = e._payoff_brain_plan(*args)
    assert filtered == want and not forecast["executed"]


def test_payoff_brain_bridge_invalid_choice_cannot_expand(bb, monkeypatch):
    e, v, box = bb
    mk = e.b.m(SLUG)
    want = {"YES": {"px": D("0.44"), "qty": D("0.2")}, "NO": None}
    monkeypatch.setattr(e, "_payoff_whole_orders", lambda *a: [])
    monkeypatch.setattr(e, "rn1_campaign_exposure",
                        lambda **k: {"spend": D(0), "unmatched": D(0)})
    monkeypatch.setattr(M, "l5_act", lambda scope: True)
    monkeypatch.setattr(e, "l5_brain_act", lambda *a, **k: {
        "plan": [("YES", D("0.44"), D("0.21"))]})
    filtered, lad, forecast = e._payoff_brain_plan(
        SLUG, mk, {"min_qty": "0.01"}, D("0.01"), 100,
        dict(WIDE_YES), {"YES": D("0.44"), "NO": D("0.51")},
        want, None, set())
    assert filtered == want and forecast is None


def test_payoff_brain_bridge_whole_ladder_subplan(bb, monkeypatch):
    e, v, box = bb
    mk = e.b.m(SLUG)
    want = {"YES": None, "NO": {"px": D("0.51"), "qty": D("0.13")}}
    lad = {"side": "YES", "add": [(D("0.44"), D("0.2")),
                                 (D("0.43"), D("0.2"))]}
    monkeypatch.setattr(e, "_payoff_whole_orders", lambda *a: [])
    monkeypatch.setattr(e, "rn1_campaign_exposure",
                        lambda **k: {"spend": D(0), "unmatched": D(0)})
    monkeypatch.setattr(M, "l5_act", lambda scope: True)

    def choose(*args, **kw):
        admitted = args[-1]
        assert len(admitted) == 3
        return {"plan": [admitted[-1]], "why": "sub_plan"}

    monkeypatch.setattr(e, "l5_brain_act", choose)
    filtered, next_lad, forecast = e._payoff_brain_plan(
        SLUG, mk, {"min_qty": "0.01"}, D("0.01"), 100,
        dict(WIDE_YES), {"YES": D("0.44"), "NO": D("0.51")},
        want, lad, set())
    assert filtered["NO"] is None
    assert next_lad["add"] == [lad["add"][-1]]
    assert len(lad["add"]) == 2 and forecast["executed"]
