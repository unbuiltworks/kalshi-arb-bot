"""SECURED-FLOOR PROTECTION and FEE-AWARE STRANDED COMPLETION (both
DEFAULT OFF), the opt-in boot line, and flags-off parity with the Friday
reference build (commit 09db3e8f4) on Friday's own decision steps."""
from __future__ import annotations

import itertools
import json
import os
import sys
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X

HERE = os.path.dirname(os.path.abspath(__file__))
CAND = os.path.join(HERE, "..", "analysis", "l5", "btc5m", "friday_candidate")
Z = D(0)
#: locked: UP 0.10 @0.40 + DOWN 0.10 @0.50 -> +0.0100 on both outcomes
LOCKED = {C.UP: (D("0.10"), D("0.040")), C.DOWN: (D("0.10"), D("0.050"))}
#: locked with slack: if UP +0.0300, if DOWN +0.0100
SLACK = {C.UP: (D("0.12"), D("0.040")), C.DOWN: (D("0.10"), D("0.050"))}
FLAT = {C.UP: (Z, Z), C.DOWN: (Z, Z)}
UNDER = {C.UP: (D("0.10"), D("0.060")), C.DOWN: (D("0.02"), D("0.008"))}


def P(**kw):
    return C.Params(straddle_floor_protect=True, **kw)


def buy(side, px, qty, post_only=True):
    return C._place(side, D(px), D(qty), "STRADDLE_LEG", post_only=post_only)


def rest(i, side, px, qty, age=1.0, **kw):
    return dict({"id": "r%d" % i, "side": side, "price": D(px),
                 "qty": D(qty), "age_s": age}, **kw)


def brute_floor(inv, orders, coef=D("0.095"), step=D("0.01")):
    """The lowest worst outcome over EVERY partial fill of every order on
    the venue quantity grid (not only all-or-nothing)."""
    grids = []
    for o in orders:
        n = int(o["qty"] / step)
        g = []
        for k in range(n + 1):
            x = step * k
            fee = (C.taker_fee_usd(coef, o["price"], x)
                   if o.get("post_only") is False else Z)
            g.append((o["side"], x, o["price"] * x + fee))
        grids.append(g)
    return min(C._fp_floor(inv, list(c)) for c in itertools.product(*grids))


# ------------------------------------------------------------ defaults

def test_both_flags_default_off(monkeypatch):
    for k in (X.FLOOR_PROTECT_ENV, X.STRANDED_COMPLETION_ENV):
        monkeypatch.delenv(k, raising=False)
    p = C.Params()
    assert p.straddle_floor_protect is False
    assert p.straddle_stranded_completion is False
    assert X.floor_protect_on() is False
    assert X.stranded_completion_on() is False


@pytest.mark.parametrize("v", ["yes", "1", "ON", "true", " Y", ""])
def test_only_the_exact_spelling_turns_a_flag_on(monkeypatch, v):
    monkeypatch.setenv(X.FLOOR_PROTECT_ENV, v)
    monkeypatch.setenv(X.STRANDED_COMPLETION_ENV, v)
    assert X.floor_protect_on() is False
    assert X.stranded_completion_on() is False
    monkeypatch.setenv(X.FLOOR_PROTECT_ENV, "YES")
    monkeypatch.setenv(X.STRANDED_COMPLETION_ENV, "YES")
    assert X.floor_protect_on() and X.stranded_completion_on()


@pytest.mark.parametrize("raw,want", [(None, "0"), ("0.01", "0.01"),
                                      ("0.02", "0.02"), ("0.03", "0"),
                                      ("-1", "0"), ("x", "0"), ("nan", "0")])
def test_allowance_is_bounded_and_fails_to_zero(monkeypatch, raw, want):
    if raw is None:
        monkeypatch.delenv(X.FLOOR_PROTECT_ALLOWANCE_ENV, raising=False)
    else:
        monkeypatch.setenv(X.FLOOR_PROTECT_ALLOWANCE_ENV, raw)
    assert X.floor_protect_allowance_usd() == D(want)


@pytest.mark.parametrize("raw,want", [(None, "0.96"), ("0.93", "0.93"),
                                      ("0.99", "0.90"), ("1.5", "0.90"),
                                      ("junk", "0.90"), ("0.4", "0.90")])
def test_stranded_pair_bound_is_never_above_096(monkeypatch, raw, want):
    if raw is None:
        monkeypatch.delenv(X.STRANDED_COMPLETION_MAX_PAIR_ENV, raising=False)
    else:
        monkeypatch.setenv(X.STRANDED_COMPLETION_MAX_PAIR_ENV, raw)
    assert X.stranded_completion_max_pair_cost() == D(want)


# ------------------------------------------------------ floor invariant

@pytest.mark.parametrize("inv", [FLAT, UNDER])
def test_inactive_without_a_positive_floor(inv):
    o = buy(C.UP, "0.40", "0.05")
    r = C.floor_protect(inv, [], [], [o], P())
    assert r["active"] is False and not r["_drop"] and not r["cancelled"]


def test_a_new_rung_from_a_lock_is_withheld_on_both_sides():
    want = [buy(C.UP, "0.40", "0.05"), buy(C.DOWN, "0.55", "0.05")]
    r = C.floor_protect(LOCKED, [], [], want, P())
    assert r["active"] and r["level"] == "0.010"
    assert len(r["_drop"]) == 2


def test_the_slack_side_is_trimmed_to_what_keeps_the_floor():
    #: buying DOWN at 0.50 spends the UP outcome's 0.02 of slack: 0.04 max
    o = buy(C.DOWN, "0.50", "0.09")
    r = C.floor_protect(SLACK, [], [], [o], P())
    assert [(x is o, q) for x, q in r["_trim"]] == [(True, D("0.04"))]
    assert brute_floor(SLACK, [dict(o, qty=D("0.04"))]) >= D("0.010")
    assert brute_floor(SLACK, [dict(o, qty=D("0.05"))]) < D("0.010")


def test_resting_orders_that_can_lower_the_floor_are_cancelled():
    r_ = [rest(1, C.UP, "0.40", "0.05", age=9.0),
          rest(2, C.DOWN, "0.50", "0.04", age=3.0)]
    r = C.floor_protect(SLACK, r_, [], [], P())
    assert r["cancelled"] == ["r1"]


def test_an_order_in_flight_is_counted_and_never_blamed_on_a_new_one():
    #: a cancel already sent on UP can still fill and take the floor under
    #: the level; a DOWN buy that only repairs that case is still admitted,
    #: one that would lower the no-fill case is not
    pend = [rest(1, C.UP, "0.60", "0.05", cancel_pending=True)]
    r = C.floor_protect(LOCKED, [], pend, [buy(C.DOWN, "0.50", "0.03")],
                        P())
    assert r["in_flight_risk"] is True
    assert len(r["_drop"]) == 1            # lowers the nothing-fills case


def test_invariant_over_every_partial_fill_combination():
    """Whatever survives, the worst outcome over EVERY partial fill of
    every surviving order (quantity grid 0.01) is >= the protected level,
    apart from what orders already in flight could do alone."""
    import random
    rnd = random.Random(7)
    sides = (C.UP, C.DOWN)
    for _ in range(250):
        qu, qd = rnd.randint(2, 12), rnd.randint(2, 12)
        inv = {C.UP: (D(qu) / 100, D(qu) / 100 * D(rnd.randint(20, 60)) / 100),
               C.DOWN: (D(qd) / 100,
                        D(qd) / 100 * D(rnd.randint(20, 60)) / 100)}
        if min(C._ww_outcomes(inv, [])) <= 0:
            continue
        resting = [rest(i, rnd.choice(sides), "0.%02d" % rnd.randint(5, 90),
                        "0.0%d" % rnd.randint(1, 5), age=float(10 - i))
                   for i in range(rnd.randint(0, 3))]
        want = [buy(rnd.choice(sides), "0.%02d" % rnd.randint(5, 90),
                    "0.0%d" % rnd.randint(1, 6),
                    post_only=rnd.random() > 0.3)
                for _ in range(rnd.randint(0, 3))]
        allow = D(rnd.choice(["0", "0", "0.005", "0.02"]))
        p = P(straddle_floor_protect_allowance_usd=allow)
        r = C.floor_protect(inv, resting, [], want, p)
        level = D(r["level"])
        assert level == max(Z, min(C._ww_outcomes(inv, [])) - allow)
        trim = {id(o): q for o, q in r["_trim"]}
        live = [o for o in resting if o["id"] not in r["cancelled"]] + [
            dict(o, qty=trim.get(id(o), o["qty"])) for o in want
            if not any(o is d for d in r["_drop"])]
        flight = [o for o in resting if o["id"] in r["cancelled"]]
        #: with nothing in flight filling, the level holds at EVERY fill
        assert brute_floor(inv, live, coef=p.taker_fee_coef) >= level
        #: and no survivor deepens what the in-flight orders can do alone
        if flight:
            assert brute_floor(inv, live + flight, coef=p.taker_fee_coef) \
                >= min(level, brute_floor(inv, flight))


def test_a_peak_stops_an_allowance_being_spent_twice():
    p = P(straddle_floor_protect_allowance_usd=D("0.005"))
    #: floor now +0.010 but it has been +0.015: the level stays 0.010
    o = buy(C.UP, "0.40", "0.01")
    r = C.floor_protect(LOCKED, [], [], [o], p, peak=D("0.015"))
    assert r["level"] == "0.010" and len(r["_drop"]) == 1
    r = C.floor_protect(LOCKED, [], [], [buy(C.UP, "0.40", "0.01")], p)
    assert r["level"] == "0.005" and not r["_drop"]


def test_too_many_orders_fails_closed():
    r_ = [rest(i, C.UP, "0.10", "0.01") for i in range(11)]
    o = buy(C.DOWN, "0.10", "0.01")
    r = C.floor_protect(LOCKED, r_, [], [o], P())
    assert r["why"] == "ORDER_COUNT_UNSUPPORTED"
    assert len(r["cancelled"]) == 11 and r["_drop"] == [o]


def test_a_taker_buy_is_judged_with_its_fee_at_every_grid_quantity():
    #: without the fee 0.04 @0.50 exactly keeps the floor; with it, it does
    #: not, and a crossing order is withheld rather than trimmed
    o = buy(C.DOWN, "0.50", "0.04", post_only=False)
    r = C.floor_protect(SLACK, [], [], [o], P())
    assert r["_drop"] == [o]


# ------------------------------------------------- stranded completion

def SP(**kw):
    base = dict(straddle_stranded_completion=True,
                completion_cross_enabled=True, taker_completion_only=True,
                straddle_stranded_max_usd=D("0.10"),
                straddle_max_completed_pair_cost=D("0.96"),
                taker_fee_coef=D("0.11"), completion_cross_slippage_ticks=1)
    base.update(kw)
    return C.Params(**base)


LONE = {C.UP: (D("0.07"), D("0.0448")), C.DOWN: (Z, Z)}      # UP @0.64


def plan(inv=LONE, bid="0.70", ask="0.71", t=60.0, rest_=(), p=None,
         shares="10", **kw):
    args = dict(inv=inv, rest=list(rest_), pend=[], bid=D(bid), ask=D(ask),
                book={"ask_shares": shares, "bid_shares": shares}, t=t,
                params=p or SP(), tick=D("0.01"), min_qty=D("0.01"),
                room=D("0.50"), side_cap=D("0.30"), wl_cap=D("0.20"))
    args.update(kw)
    return C.stranded_completion_plan(**args)


def test_fee_is_quantity_dependent_and_never_below_either_reading():
    #: 0.11 * q * 0.25: unrounded below half a cent, a whole cent above it
    assert C.taker_fee_usd(D("0.11"), D("0.5"), D("0.07")) == D("0.001925")
    assert C.taker_fee_usd(D("0.11"), D("0.5"), D("0.19")) == D("0.01")
    assert C.taker_fee_usd(D("0.11"), D("0.5"), D("0.50")) == D("0.01375")


def test_max_price_is_the_dearest_grid_price_inside_the_pair_bound():
    #: 0.64 + p + 0.11 p (1-p) <= 0.96 -> p = 0.29 (0.30 gives 0.9631)
    mx = C.stranded_max_price(D("0.64"), D("0.07"), D("0.11"), D("0.96"),
                              D("0.01"))
    assert mx == D("0.29")
    assert D("0.64") + mx + D("0.11") * mx * (1 - mx) <= D("0.96")
    nx = mx + D("0.01")
    assert D("0.64") + nx + D("0.11") * nx * (1 - nx) > D("0.96")


def test_completes_between_090_and_096_with_a_capped_marketable_limit():
    #: DOWN offered at 1 - 0.72 = 0.28: all-in pair 0.9422
    r = plan(bid="0.72", ask="0.73")
    o = r["order"]
    assert o["side"] == C.DOWN and o["post_only"] is False
    assert o["reason"] == "STRADDLE_COMPLETION"
    assert o["completion_kind"] == C.STRANDED_KIND
    assert o["qty"] == D("0.07")
    assert D("0.28") <= o["price"] <= D(r["max_price"]) == D("0.29")
    assert D("0.90") < D(r["pair_cost_all_in"]) <= D("0.96")
    assert D(r["floor_after"]) > D(r["floor_before"])
    assert D(r["floor_after"]) >= 0


def test_no_taker_when_the_offer_is_above_the_max_price():
    r = plan(bid="0.70", ask="0.71")            # DOWN offered at 0.30
    assert r["order"] is None and r["why"] == "OFFER_ABOVE_MAX_PRICE"


@pytest.mark.parametrize("kw,why", [
    (dict(p=SP(completion_cross_enabled=False)), "TAKER_NOT_GRANTED"),
    (dict(p=SP(taker_completion_only=False)), "TAKER_NOT_GRANTED"),
    (dict(p=SP(straddle_stranded_max_usd=Z)), "TAKER_NOTIONAL_UNSET"),
    (dict(t=270.0), "ENTRY_WINDOW_CLOSED"),
    (dict(shares=None), "DEPTH_UNKNOWN"),
    (dict(inv=LOCKED), "NOTHING_UNMATCHED"),
])
def test_refusals(kw, why):
    r = plan(bid="0.72", ask="0.73", **kw)
    assert r["order"] is None and r["why"] == why


def test_existing_caps_bind_and_none_is_raised():
    #: per-order taker cap: 0.07 x 0.29 = 0.0203 > 0.015 -> smaller size
    #: (a part-completion leaves the floor negative, so FLOOR_NONNEG has
    #: no order at all; LOSS_BOUND takes the smaller size)
    r = plan(bid="0.72", ask="0.73",
             p=SP(straddle_stranded_max_usd=D("0.015")))
    assert r["order"] is None
    r = plan(bid="0.72", ask="0.73",
             p=SP(straddle_stranded_max_usd=D("0.015"),
                  straddle_stranded_mode="LOSS_BOUND"))
    assert r["order"]["qty"] * r["order"]["price"] <= D("0.015")
    #: side cap already used up -> nothing
    r = plan(bid="0.72", ask="0.73", side_cap=D("0.001"))
    assert r["order"] is None
    #: exposure room
    r = plan(bid="0.72", ask="0.73", room=Z)
    assert r["order"] is None
    #: displayed depth, haircut 0.25: 0.08 shown -> 0.02 believed
    r = plan(bid="0.72", ask="0.73", shares="0.08",
             p=SP(straddle_stranded_mode="LOSS_BOUND"))
    assert r["order"]["qty"] == D("0.02")
    #: the pair bound can be lowered, never raised past 0.96
    r = plan(bid="0.72", ask="0.73",
             p=SP(straddle_stranded_max_pair_cost=D("0.99")))
    assert D(r["max_pair_cost"]) == D("0.96")
    r = plan(bid="0.72", ask="0.73",
             p=SP(straddle_stranded_max_pair_cost=D("0.93")))
    assert r["order"] is None


def test_never_exceeds_the_deficit_and_waits_for_own_orders():
    mine = [rest(1, C.DOWN, "0.20", "0.07")]
    r = plan(bid="0.72", ask="0.73", rest_=mine)
    assert r["order"] is None and r["cancel"] == ["r1"]
    assert r["why"] == "WAITING_FOR_OWN_ORDERS_TO_CLEAR"
    flight = [rest(1, C.DOWN, "0.20", "0.05", cancel_pending=True)]
    r = plan(bid="0.72", ask="0.73", rest_=flight,
             p=SP(straddle_stranded_mode="LOSS_BOUND"))
    assert r["order"]["qty"] == D("0.02")


def test_floor_nonneg_mode_refuses_what_loss_bound_mode_admits():
    #: UP 0.10 @0.64 and DOWN 0.01 @0.90: completing 0.09 at pair 0.94
    #: raises the floor but leaves it below zero
    inv = {C.UP: (D("0.10"), D("0.064")), C.DOWN: (D("0.01"), D("0.009"))}
    r = plan(inv=inv, bid="0.72", ask="0.73")
    assert r["order"] is None and r["why"] == "NO_QUANTITY_IMPROVES_FLOOR"
    r = plan(inv=inv, bid="0.72", ask="0.73",
             p=SP(straddle_stranded_mode="LOSS_BOUND"))
    assert r["order"] is not None
    assert D(r["floor_before"]) < D(r["floor_after"]) < 0


def test_executor_side_fault(monkeypatch):
    o = dict(C._place(C.DOWN, D("0.29"), D("0.07"), "STRADDLE_COMPLETION",
                      post_only=False), completion_kind=C.STRANDED_KIND)
    inv = {C.UP: {"qty": D("0.07"), "cost": D("0.0448")},
           C.DOWN: {"qty": Z, "cost": Z}}
    monkeypatch.delenv(X.STRANDED_COMPLETION_ENV, raising=False)
    f = X.stranded_completion_fault
    assert f(o, inv, D("0.64"), Z, D("0.11")) == "STRANDED_COMPLETION_DISABLED"
    monkeypatch.setenv(X.STRANDED_COMPLETION_ENV, "YES")
    assert f(o, inv, D("0.64"), Z, D("0.11")) is None
    assert f(o, inv, D("0.70"), Z, D("0.11")) == "STRANDED_PAIR_ABOVE_BOUND"
    assert f(o, inv, D("0.64"), D("0.01"), D("0.11")) \
        == "STRANDED_EXCEEDS_DEFICIT"
    assert f(dict(o, qty=D("0.08")), inv, D("0.64"), Z, D("0.11")) \
        == "STRANDED_EXCEEDS_DEFICIT"


# ------------------------------------------------ Friday steps: parity

@pytest.fixture
def replay(monkeypatch):
    saved = dict(os.environ)
    for k in [k for k in os.environ if k.startswith("L5_")]:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.syspath_prepend(os.path.abspath(CAND))
    import replay as R
    yield R
    #: the replay writes the Friday environment directly; undo the
    #: monkeypatch FIRST so it cannot restore one of those values afterwards
    monkeypatch.undo()
    for k in [k for k in os.environ if k not in saved]:
        del os.environ[k]
    os.environ.update(saved)


def test_flags_off_is_identical_to_09db3e8f4_on_all_friday_steps(replay):
    """Every one of the 866 logged Friday steps, reconstructed from the
    ledger, gets EXACTLY the decision commit 09db3e8f4 returned for it
    (orders, reasons and the whole evaluation, by digest)."""
    with open(os.path.join(CAND, "data", "golden_09db3e8f4.json")) as fh:
        gold = json.load(fh)
    assert gold["source_commit"].startswith("09db3e8f4")
    res = replay.run(C, X)
    assert len(res) == len(gold["digests"]) == 866
    bad = [s["window"] + "@" + s["t_s"] for (s, d), h
           in zip(res, gold["digests"]) if replay.digest(d) != h]
    assert bad == []
    #: and those inputs reproduce what Friday logged closely enough to be
    #: the same controller (the reconstruction is approximate; see replay)
    assert sum(1 for s, d in res if d["action"] == s["action"]) >= 850
    assert sum(1 for s, d in res
               if replay.placed_str(d) == replay.logged_placed(s)) >= 750


def test_flags_on_only_ever_remove_orders_or_add_one_completion(replay):
    off = replay.run(C, X)
    fp = replay.run(C, X, straddle_floor_protect=True)
    changed = 0
    for (s, a), (_, b) in zip(off, fp):
        pa = [(o["side"], o["price"]) for o in a["orders"]
              if o.get("op") == "PLACE"]
        pb = [(o["side"], o["price"], o["qty"]) for o in b["orders"]
              if o.get("op") == "PLACE"]
        qa = {(o["side"], o["price"]): o["qty"] for o in a["orders"]
              if o.get("op") == "PLACE"}
        for side, px, q in pb:
            assert (side, px) in pa and q <= qa[(side, px)]
        changed += pb != [(k[0], k[1], v) for k, v in qa.items()]
        rep = (b.get("evaluation") or {}).get("floor_protect")
        if rep and rep.get("active") and not rep.get("prospective") \
                and rep.get("level") is not None:
            #: nothing that survives can take the floor under the level
            inv = C._read_inventory(_inv_of(replay, s))
            live = [dict(o) for o in b["orders"] if o.get("op") == "PLACE"]
            assert brute_floor(inv, live, coef=D("0.11")) >= D(rep["level"])
    assert changed > 50


def _inv_of(replay, step):
    for s, _b, _t, inv, _r in replay.step_inputs():
        if s is step or (s["window"] == step["window"]
                         and s["t_s"] == step["t_s"]):
            return inv
    raise AssertionError


# ------------------------------------------------------- boot reporting

def test_optin_state_reports_every_optin_and_no_secret(monkeypatch, replay):
    replay.friday_params(C, X)
    st = X.optin_state()
    assert st["friday_identical"] is True
    for k in ("recovery_mode", "recovery_pair_cap_exempt", "no_avg_down_tol",
              "no_avg_down_arm", "open_offset_ticks", "open_offset_arm",
              "lock_preserve", "lock_min_usd", "action_eval",
              "taker_completion_max_usd", "taker_min_margin",
              "taker_slippage_ticks", "taker_fee_coef_floor",
              "trajectory_dip_usd", "payoff_sizing", "unified_sizing",
              "stop_adding_below_cost", "straddle_rungs", "submit_pause",
              "shadow_only", "floor_protect", "stranded_completion",
              "late_favorite_window_s"):
        assert k in st
    assert st["taker_completion_max_usd"] == "0.10"
    for env, val in ((X.STRADDLE_RECOVERY_MODE_ENV, "MAKER"),
                     (X.RECOVERY_PAIR_CAP_EXEMPT_ENV, "YES"),
                     (X.STRADDLE_NO_AVG_DOWN_TOL_ENV, "0"),
                     (X.STRADDLE_OPEN_OFFSET_TICKS_ENV, "1"),
                     (X.STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV, "ALTERNATE"),
                     (X.ACTION_EVAL_ENV, "SHADOW"),
                     (X.FLOOR_PROTECT_ENV, "YES"),
                     (X.STRANDED_COMPLETION_ENV, "YES"),
                     (X.TAKER_COMPLETION_MAX_USD_ENV, "0.20"),
                     (X.STRADDLE_TRAJECTORY_DIP_ENV, "0.03")):
        monkeypatch.setenv(env, val)
        assert X.optin_state()["friday_identical"] is False, env
        monkeypatch.delenv(env)
        os.environ.update(replay.FRIDAY_ENV)
    assert X.optin_state()["friday_identical"] is True
    monkeypatch.setenv("L5_SUBMIT_PAUSE", "deploy-token-abc")
    st = X.optin_state()
    assert st["submit_pause"] == "PAUSED"
    assert "deploy-token-abc" not in json.dumps(st, default=str)


# ------------- owner-required: stale inventory, cancel race, overshoot
#
# The lane reads fills a full step late (5 s loop; fills reach the
# controller's inventory ~6-7 s after they happen), so the guard cannot wait
# for the lock to be SEEN: it is applied to every order outstanding before
# the lock exists, and again on the first step that sees it.

#: one UP leg held, 0.10 @ 0.40; nothing on DOWN. Worst outcome -0.04.
ONE_LEG = {C.UP: (D("0.10"), D("0.040")), C.DOWN: (Z, Z)}


def path_ok(inv, orders, allowance=Z, step=D("0.01")):
    """BRUTE FORCE over every monotone fill path on the venue grid: once
    the worst outcome has been above zero, it never comes back down by more
    than the allowance. True when no path breaks that."""
    grids = [[step * k for k in range(int(o["qty"] / step) + 1)]
             for o in orders]

    def floor(x):
        return C._fp_floor(inv, [(o["side"], q, o["price"] * q)
                                 for o, q in zip(orders, x)])
    pts = list(itertools.product(*grids))
    val = {p: floor(p) for p in pts}
    for s in pts:
        if val[s] <= 0:
            continue
        for t in pts:
            if all(b >= a for a, b in zip(s, t)) \
                    and val[t] < val[s] - allowance:
                return False
    return True


def test_fill_that_creates_the_lock_is_guarded_before_it_happens():
    """(1) FILL-TRIGGERED RE-EVALUATION, done ahead of the fill because the
    loop cannot see a fill when it happens. A DOWN completion at 0.50 would
    lock the window; the UP extension resting beside it could then fill
    and take the lock back down. It is cancelled NOW, and a new one is
    withheld, while the completion itself stays."""
    comp = rest(1, C.DOWN, "0.50", "0.10", age=2.0)
    ext = rest(2, C.UP, "0.38", "0.05", age=8.0)
    assert not path_ok(ONE_LEG, [comp, ext])          # Friday's exposure
    r = C.floor_protect(ONE_LEG, [comp, ext], [], [buy(C.UP, "0.37", "0.05")],
                        P())
    assert r["active"] and r["prospective"] is True
    assert r["cancelled"] == ["r2"] and len(r["_drop"]) == 1
    assert path_ok(ONE_LEG, [comp])


def test_first_step_that_sees_the_lock_cancels_what_can_lower_it():
    """(1) the other half: on the step whose inventory first shows the
    lock, every resting order that could lower it is cancelled that step."""
    locked = {C.UP: (D("0.10"), D("0.040")), C.DOWN: (D("0.10"), D("0.050"))}
    r = C.floor_protect(locked, [rest(2, C.UP, "0.38", "0.05", age=8.0),
                                 rest(3, C.DOWN, "0.52", "0.05", age=4.0)],
                        [], [], P())
    assert r["active"] and sorted(r["cancelled"]) == ["r2", "r3"]


def test_pending_cancel_orders_count_as_fillable_worst_case():
    """(2) an order whose cancel is sent but unconfirmed can still fill.
    It is counted: with an UP extension's cancel in flight, the DOWN
    completion that would create a lock it could then lower is reported as
    in-flight risk, and nothing new that adds to that risk is admitted."""
    ext = rest(2, C.UP, "0.38", "0.05", cancel_pending=True)
    r = C.floor_protect(ONE_LEG, [], [ext],
                        [buy(C.DOWN, "0.50", "0.10")], P())
    #: not admitted at a size that could create a lock the unconfirmed
    #: cancel could then break: cut to the largest size that cannot
    assert r["active"] and not r["_drop"]
    assert [q for _, q in r["_trim"]] == [D("0.08")]
    assert path_ok(ONE_LEG, [ext, buy(C.DOWN, "0.50", "0.08")])
    assert not path_ok(ONE_LEG, [ext, buy(C.DOWN, "0.50", "0.10")])
    #: once the cancel is confirmed (order gone) the completion is admitted
    r = C.floor_protect(ONE_LEG, [], [], [buy(C.DOWN, "0.50", "0.10")], P())
    assert not r["_drop"] and not r["_trim"]
    #: and after the lock, a pending cancel is still in every combination
    locked = {C.UP: (D("0.10"), D("0.040")), C.DOWN: (D("0.10"), D("0.050"))}
    r = C.floor_protect(locked, [], [ext], [], P())
    assert r["in_flight_risk"] is True


@pytest.mark.parametrize("state", [{}, {"cancel_pending": True},
                                   {"uncertain": True}])
def test_taker_is_sized_against_all_outstanding_lighter_side_makers(state):
    """(3) TAKER OVERSHOOT. A lighter-side maker that is resting,
    unacknowledged/uncertain or has an unconfirmed cancel can fill before
    the cross lands. A cross for the whole deficit is withheld while one is
    outstanding; a working one is cancelled so the cross can follow; a
    cross no larger than the deficit net of it is admitted."""
    mk = rest(1, C.DOWN, "0.45", "0.06", **state)
    live = [] if state.get("cancel_pending") else [mk]
    pend = [mk] if state.get("cancel_pending") else []
    full = buy(C.DOWN, "0.50", "0.10", post_only=False)
    r = C.floor_protect(ONE_LEG, live, pend, [full], P())
    assert any(full is d for d in r["_drop"])
    assert r["cancelled"] == ([] if state.get("cancel_pending") else ["r1"])
    net = buy(C.DOWN, "0.50", "0.04", post_only=False)
    r = C.floor_protect(ONE_LEG, live, pend, [net], P())
    assert not any(net is d for d in r["_drop"])
    #: never a new maker beside a cross, and never a cross on the other side
    mk2 = buy(C.DOWN, "0.44", "0.05")
    r = C.floor_protect(ONE_LEG, [], [], [net, mk2], P())
    assert any(mk2 is d for d in r["_drop"]) \
        and not any(net is d for d in r["_drop"])
    wrong = buy(C.UP, "0.50", "0.02", post_only=False)
    r = C.floor_protect(ONE_LEG, [], [], [wrong], P())
    assert any(wrong is d for d in r["_drop"])


def test_stranded_cross_waits_for_confirmed_cancel_and_nets_in_flight():
    """(3) the fee-aware completion: our working lighter-side orders are
    cancelled first and no cross is sent that step; quantity in flight on
    that side is subtracted from the deficit."""
    inv = {C.UP: (D("0.10"), D("0.040")), C.DOWN: (Z, Z)}
    kw = dict(inv=inv, bid=D("0.48"), ask=D("0.50"),
              book={"ask_shares": "50", "bid_shares": "50"}, t=60.0,
              params=C.Params(completion_cross_enabled=True,
                              taker_completion_only=True,
                              straddle_stranded_completion=True,
                              straddle_stranded_mode="LOSS_BOUND",
                              straddle_stranded_max_usd=D("0.10"),
                              taker_fee_coef=D("0.11")),
              tick=D("0.01"), min_qty=D("0.01"), room=D("1"),
              side_cap=D("0.30"), wl_cap=D("0.20"))
    r = C.stranded_completion_plan(rest=[rest(1, C.DOWN, "0.45", "0.05")],
                                   pend=[], **kw)
    assert r["order"] is None and r["cancel"] == ["r1"] \
        and r["why"] == "WAITING_FOR_OWN_ORDERS_TO_CLEAR"
    r = C.stranded_completion_plan(
        rest=[rest(1, C.DOWN, "0.45", "0.05", cancel_pending=True)],
        pend=[], **kw)
    assert r["order"] is not None and r["order"]["qty"] <= D("0.05")


def test_presubmission_check_enumerates_every_partial_fill_subset():
    """(4) RANDOMISED, against brute force on the venue grid: whatever the
    guard leaves outstanding (in flight + kept resting + admitted new),
    no monotone fill path of any subset at any venue increment takes a
    reached lock back down."""
    import random
    rng = random.Random(7)
    seen = 0
    for _ in range(300):
        qu = D(rng.randint(0, 12)) / 100
        qd = D(rng.randint(0, 12)) / 100
        if qu == 0 and qd == 0:
            continue
        inv = {C.UP: (qu, qu * D(rng.randint(30, 60)) / 100),
               C.DOWN: (qd, qd * D(rng.randint(30, 60)) / 100)}
        rs = [rest(i, rng.choice(C.SIDES), "0.%02d" % rng.randint(30, 60),
                   "0.%02d" % rng.randint(1, 6), age=float(10 - i))
              for i in range(rng.randint(0, 2))]
        new = [buy(rng.choice(C.SIDES), "0.%02d" % rng.randint(30, 60),
                   "0.%02d" % rng.randint(1, 6))
               for _ in range(rng.randint(0, 2))]
        r = C.floor_protect(inv, rs, [], new, P())
        if r.get("in_flight_risk"):
            continue
        left = [o for o in rs if o["id"] not in r["cancelled"]]
        trims = {id(o): q for o, q in r["_trim"]}
        for o in new:
            if any(o is d for d in r["_drop"]):
                continue
            left.append(dict(o, qty=trims.get(id(o), o["qty"])))
        if left:
            seen += 1
        if r.get("level") is not None and not r.get("prospective"):
            #: the lock is confirmed: every partial-fill subset stays at
            #: or above the protected level
            assert brute_floor(inv, left) >= D(r["level"]), (inv, left)
        else:
            #: no confirmed lock: none that fills could create is ever
            #: taken back down
            assert path_ok(inv, left), (inv, left, r)
    assert seen > 50
