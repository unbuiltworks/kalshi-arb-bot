"""OPT-IN WHOLE-POSITION LOSS RECOVERY (default OFF).

WHY (escape-hatch study, 2026-12-04, 46 reproducible windows). When a
position first deteriorates (whole-position mark <= -0.01), one buy of the
side whose settlement outcome is lower, sized to maximise the worst
outcome, was realized-positive in both campaigns but not significant. The
hypothesis is FROZEN (reports/l5_btc5m_recovery_preregistration_20261204.md)
and is measured on future normal campaign logs; this capability exists so
it can be probed only after separate authorization. It is OFF unless
L5_BTC5M_STRADDLE_RECOVERY_MODE says otherwise, and even ON it stays
bound by the live 0.96 pair rule unless L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT
is YES, and it crosses only with L5_BTC5M_RECOVERY_TAKER=YES.

These tests pin: OFF is unchanged; runaway losses get ONE bounded maker
recovery; temporary reversals and recovering winners get no taker and no
repeat; partial fills, pending cancellations and uncertain orders are
counted; repeated attempts are refused; every existing cap still binds;
accumulation continues afterwards.
"""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as P
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X

from tests.test_l5_btc5m_execution import (          # noqa: E402
    MARKET, T0, W_1200, W_1205, armed, authorize_5m,  # noqa: F401
    clean_env,                                       # noqa: F401
)
from tests.test_l5_btc5m_continuous_participation import Rig6  # noqa: E402
from tests.test_l5_btc5m_bonereaper_mode import (    # noqa: E402
    potential_worst, realized_worst,
)
from tests.test_l5_btc5m_probe_completion_e2e import (  # noqa: E402
    PRODUCTION, RATES, WINDOW_CAP, campaign, halt,
)

ENVS = (X.STRADDLE_RECOVERY_MODE_ENV, X.RECOVERY_TAKER_ENV,
        X.RECOVERY_PAIR_CAP_EXEMPT_ENV)
CLEAN_CAMPAIGN = {"episodes": 0, "locked_loss_usd": "0",
                  "expected_cost_usd": "0"}
NO_HISTORY = {"maker_sent": 0, "taker_sent": 0, "filled_qty": "0",
              "filled_usd": "0", "first_age_s": None,
              "campaign": CLEAN_CAMPAIGN}


# ------------------------------------------------------------ fixtures

@pytest.fixture
def production(monkeypatch, armed):
    for k in RATES + (P.DOC_ENV,) + ENVS:
        monkeypatch.delenv(k, raising=False)
    for k, v in PRODUCTION.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(P.LOSS_HALT_ENV, json.dumps(halt()))
    monkeypatch.setenv(P.CAMPAIGN_DOC_ENV, json.dumps(
        campaign(completion=P.COMPLETION_PAYOFF_AWARE)))
    monkeypatch.setenv(X.STRADDLE_TRAJECTORY_DIP_ENV, "0.02")


@pytest.fixture
def maker(production, monkeypatch):
    """Recovery MAKER, with the pair-cap exemption (the configuration the
    frozen hypothesis describes; NOT authorized live)."""
    monkeypatch.setenv(X.STRADDLE_RECOVERY_MODE_ENV, "MAKER")
    monkeypatch.setenv(X.RECOVERY_PAIR_CAP_EXEMPT_ENV, "YES")


@pytest.fixture
def maker_then_taker(maker, tmp_path, monkeypatch):
    monkeypatch.setenv(X.STRADDLE_RECOVERY_MODE_ENV, "MAKER_THEN_TAKER")
    monkeypatch.setenv(X.RECOVERY_TAKER_ENV, "YES")
    # The recovery flag requests the path. Exercise its actual standing
    # permission separately, including paths that decline a permitted cross.
    pm = X.PMODE
    monkeypatch.setenv(pm.DEPLOYMENT_ENV, "unit-test-recovery")
    monkeypatch.setenv(pm.ENVELOPE_ENV, json.dumps({
        "approved": True, "mode": "PERSISTENT", "deployment": "unit-test-recovery",
        "series": ["cpc-btc-updown-5m-"], "strategies": ["STRADDLE"],
        "expires_utc": W_1205.isoformat(), "nonce": "unit-test-recovery-1",
        "taker_allowed": True, "max_aggregate_usd": "5",
        "max_per_market_usd": "5", "max_daily_loss_usd": "5"}))
    monkeypatch.setenv(pm.STATE_PATH_ENV, str(tmp_path / "recovery-state.json"))
    pm.write_state(pm.ARMED, why="unit-test", now=T0)


def _rig(tmp_path, monkeypatch=None):
    """A rig. A SECOND rig in the same test needs `monkeypatch`: an owner
    authorization is single-use per session (a lock file), so the second
    rig is authorized afresh in its own directory."""
    if monkeypatch is not None:
        authorize_5m(monkeypatch, tmp_path / "auth", now_fn=lambda: T0,
                     starts=(W_1200, W_1205))
    return Rig6(tmp_path, max_live_orders=X.live_order_bound(),
                ev_waiver_fn=P.evaluate)


@pytest.fixture
def rig(tmp_path):
    return _rig(tmp_path)


def orders(rig):
    return [dict(rig.venue.by_oid[o], oid=o) for o in rig.working()]


def recovery_orders(rig):
    return [r for r in rig.ex._ledger["orders"].values()
            if r.get("reason") == C.RECOVERY_REASON]


def sent(rig):
    """What reached the venue, comparable across runs."""
    return [(s["action"], s.get("side"), str(s.get("price")),
             str(s.get("qty")), bool(s.get("post_only")))
            for s in rig.venue.sent]


def held_payoffs(rig):
    inv = rig.ex.inventory(MARKET)
    q = {s: D(str(inv[s]["qty"])) for s in C.SIDES}
    c = sum(D(str(inv[s]["cost"])) for s in C.SIDES)
    return q[C.UP] - c, q[C.DOWN] - c


def caps_hold(rig):
    assert potential_worst(rig) <= WINDOW_CAP + D("0.0001")
    assert realized_worst(rig) <= WINDOW_CAP + D("0.0001")
    inv = rig.ex.inventory(MARKET)
    for s in C.SIDES:
        assert D(str(inv[s]["cost"])) <= D("0.30") + D("0.01")
    assert len(rig.working()) <= X.live_order_bound()


def fill_side(rig, side, qty=None):
    for o in orders(rig):
        if o["side"] == side:
            rig.venue.fill(o["oid"], qty=qty)


def runaway(rig, bids, *, t0=7.0, on_step=None):
    """Open, fill UP only, then walk the UP bid down through `bids`."""
    reports = [rig.go(t=2.0, bid="0.50", ask="0.51")]
    fill_side(rig, C.UP)
    t = t0
    for b in bids:
        rig.tick(5)
        r = rig.go(t=t, bid=b, ask="%.2f" % (float(b) + 0.01))
        reports.append(r)
        caps_hold(rig)
        if on_step:
            on_step(rig, r, t)
        t += 5
    return reports


FALL = ("0.45", "0.40", "0.35", "0.30", "0.28", "0.26", "0.25", "0.25",
        "0.24", "0.24", "0.23", "0.23", "0.22", "0.22")


# ======================================== 1. OFF IS THE DEFAULT, UNCHANGED

def test_env_parsing_is_default_off(monkeypatch):
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)
    assert X.straddle_recovery_mode() == "OFF"
    for v, want in (("", "OFF"), ("ON", "OFF"), ("maker", "OFF"),
                    ("YES", "OFF"), ("MAKER", "MAKER"),
                    ("MAKER_THEN_TAKER", "MAKER")):
        monkeypatch.setenv(X.STRADDLE_RECOVERY_MODE_ENV, v)
        assert X.straddle_recovery_mode() == want, v
    monkeypatch.setenv(X.RECOVERY_TAKER_ENV, "YES")
    assert X.straddle_recovery_mode() == "MAKER_THEN_TAKER"
    monkeypatch.setenv(X.RECOVERY_TAKER_ENV, "yes")
    assert X.straddle_recovery_mode() == "MAKER"
    assert X.recovery_pair_cap_exempt() is False
    monkeypatch.setenv(X.RECOVERY_PAIR_CAP_EXEMPT_ENV, "YES")
    assert X.recovery_pair_cap_exempt() is True
    assert C.Params().straddle_recovery_mode == "OFF"
    assert C.Params().straddle_recovery_pair_cap_exempt is False


def test_unknown_mode_is_refused_not_guessed():
    r = C.decide(book={"bid": "0.5", "ask": "0.51", "age_s": 0},
                 t_in_window_s=10, inventory={}, resting=[],
                 params=C.Params(straddle_recovery_mode="ON"))
    assert r["action"] in (C.DISABLED, C.HOLD_OR_SKIP)


def test_off_runaway_is_identical_to_garbage_env(tmp_path, production,
                                                monkeypatch):
    a = _rig(tmp_path / "a")
    ra = runaway(a, FALL)
    monkeypatch.setenv(X.STRADDLE_RECOVERY_MODE_ENV, "on")
    monkeypatch.setenv(X.RECOVERY_PAIR_CAP_EXEMPT_ENV, "YES")
    b = _rig(tmp_path / "b", monkeypatch)
    rb = runaway(b, FALL)
    assert sent(a) == sent(b)
    assert [r.get("why") for r in ra] == [r.get("why") for r in rb]
    assert all("recovery_eval" not in r for r in ra + rb)
    assert not recovery_orders(a) and not recovery_orders(b)


def test_off_ignores_history_and_adds_no_evaluation():
    p = C.Params(entry_mode=C.STRADDLE)
    kw = dict(book={"bid": D("0.40"), "ask": D("0.41"), "age_s": 0.5},
              t_in_window_s=30.0,
              inventory={C.UP: {"qty": "0.10", "cost": "0.05"},
                         C.DOWN: {"qty": "0", "cost": "0"}},
              resting=[], params=p)
    import os
    os.environ[C.CONTROLLER_ENV] = "ON"
    try:
        a = C.decide(**kw)
        b = C.decide(recovery_history={"maker_sent": "junk"}, **kw)
    finally:
        del os.environ[C.CONTROLLER_ENV]
    assert a == b
    assert "recovery" not in (a.get("evaluation") or {})


# ============================================ 2. RUNAWAY LOSS, MAKER MODE

def test_runaway_gets_one_bounded_maker_recovery(rig, maker):
    seen = []

    def watch(rig_, r, t):
        rec = r.get("recovery_eval") or {}
        seen.append((t, rec.get("action"), rec.get("why")))
        recs = [o for o in orders(rig_) if o.get("reason") ==
                C.RECOVERY_REASON]
        assert len(recs) <= 1
        if recs:
            #: nothing else rests on the recovery's side beside it
            assert not [o for o in orders(rig_)
                        if o["side"] == recs[0]["side"]
                        and o.get("reason") != C.RECOVERY_REASON]
    runaway(rig, FALL, on_step=watch)
    rows = recovery_orders(rig)
    assert len(rows) == 1, seen
    r = rows[0]
    assert r["side"] == C.DOWN                       # the lower outcome
    assert r["post_only"] is True                    # maker
    q, px = D(r["qty"]), D(r["price"])
    assert q <= D("0.10")                            # never past flat
    assert px * q <= D("0.10")                       # recovery budget
    #: it was cancelled at the frozen 30 s maker wait and NEVER repeated
    whys = [w for _, _, w in seen]
    assert "RECOVERY_WAIT_EXPIRED" in whys
    assert whys[-1] == "EPISODE_DONE"
    assert not [s for s in rig.venue.sent if not s.get("post_only")]


def test_runaway_maker_fill_improves_the_worst_outcome(rig, maker):
    def fill_recovery(rig_, r, t):
        for o in orders(rig_):
            if o.get("reason") == C.RECOVERY_REASON:
                rig_.venue.fill(o["oid"])
    before = {}

    def snap(rig_, r, t):
        if not before:
            before["w"] = min(held_payoffs(rig_))
        fill_recovery(rig_, r, t)
    runaway(rig, FALL, on_step=snap)
    rows = recovery_orders(rig)
    assert len(rows) == 1 and rows[0]["filled_qty"] == rows[0]["qty"]
    assert min(held_payoffs(rig)) > before["w"]


def test_the_live_pair_rule_still_binds_without_the_exemption(
        tmp_path, production, monkeypatch):
    a = _rig(tmp_path / "off")
    runaway(a, FALL)
    monkeypatch.setenv(X.STRADDLE_RECOVERY_MODE_ENV, "MAKER")
    b = _rig(tmp_path / "on", monkeypatch)
    rb = runaway(b, FALL)
    #: 0.96 - 0.50 = 0.46: no recovery price above it is ever sent
    assert not recovery_orders(b)
    assert any((r.get("recovery_eval") or {}).get("why") == "PAIR_CAP"
               for r in rb)
    assert sent(a) == sent(b)


# ======================================== 3. TEMPORARY REVERSAL, WINNERS

def test_temporary_reversal_gets_no_taker_and_no_repeat(rig,
                                                        maker_then_taker):
    path = ("0.45", "0.40", "0.35", "0.30", "0.42", "0.50", "0.55", "0.55",
            "0.56", "0.57", "0.58", "0.58", "0.58", "0.58")
    runaway(rig, path)
    rows = recovery_orders(rig)
    assert len(rows) == 1 and rows[0]["post_only"] is True
    assert not [s for s in rig.venue.sent if not s.get("post_only")]


def test_recovering_winner_never_triggers(tmp_path, production,
                                          monkeypatch):
    up = ("0.52", "0.55", "0.58", "0.60", "0.62", "0.65", "0.66", "0.70")
    a = _rig(tmp_path / "off")
    runaway(a, up)
    monkeypatch.setenv(X.STRADDLE_RECOVERY_MODE_ENV, "MAKER")
    monkeypatch.setenv(X.RECOVERY_PAIR_CAP_EXEMPT_ENV, "YES")
    b = _rig(tmp_path / "on", monkeypatch)
    rb = runaway(b, up)
    assert not recovery_orders(b)
    assert sent(a) == sent(b)
    assert {(r.get("recovery_eval") or {}).get("why") for r in rb[1:]} \
        <= {"NOT_TRIGGERED", None}


# ================================================ 4. PARTIAL FILLS, TAKER

def test_partial_maker_fill_then_one_taker_for_the_rest(rig,
                                                        maker_then_taker):
    """Every recovery order fills HALF. The maker is withdrawn at the
    wait; ONE cross then buys what is still uncovered, inside what is
    left of the budget, classified LOSS_REDUCTION, through every executor
    and envelope gate. Its unfilled remainder is withdrawn and nothing is
    ever sent again."""
    def go(t, bid):
        bk = dict(rig.book(bid=bid, ask="%.2f" % (float(bid) + 0.01)),
                  bid_shares="50", ask_shares="50")
        return rig.ex.step(market=MARKET, book=bk, t_in_window_s=t,
                           p_up="0.50", p_source="TEST")
    go(2.0, "0.50")
    fill_side(rig, C.UP)
    t, evals = 7.0, []
    for b in ("0.45", "0.40", "0.35") + ("0.36",) * 16:
        rig.tick(5)
        evals.append(go(t, b).get("recovery_eval") or {})
        caps_hold(rig)
        for o in orders(rig):
            if o.get("reason") == C.RECOVERY_REASON \
                    and D(o.get("filled", "0") or "0") == 0:
                rig.venue.fill(o["oid"], qty=(D(str(o["qty"])) / 2)
                               .quantize(D("0.01")))
        t += 5
    rows = recovery_orders(rig)
    makers = [r for r in rows if r["post_only"] is not False]
    takers = [r for r in rows if r["post_only"] is False]
    assert len(makers) == 1 and len(takers) == 1, rows
    mk, tk = makers[0], takers[0]
    assert D(mk["filled_qty"]) == D(mk["qty"]) / 2
    #: the cross covers only what the maker left uncovered, within budget
    assert D(tk["qty"]) <= D("0.10") - D(mk["filled_qty"])
    assert D(tk["price"]) * D(tk["qty"]) \
        <= D("0.10") - D(mk["filled_cost"]) + D("1e-9")
    acts = [(e.get("action"), e.get("why"), e.get("class")) for e in evals]
    assert ("PLACE_TAKER", "RECOVERY_TAKER", C.LOSS_REDUCTION) in acts
    assert acts[-1][1] == "EPISODE_DONE"
    crosses = [s for s in rig.venue.sent if not s.get("post_only")]
    assert len(crosses) == 1 and crosses[0]["reason"] == C.RECOVERY_REASON
    inv = rig.ex.inventory(MARKET)
    assert D(str(inv[C.DOWN]["qty"])) <= D(str(inv[C.UP]["qty"]))


def test_runaway_into_an_expensive_favourite_is_not_chased(
        rig, maker_then_taker):
    """The same partial maker, but the light side has become an expensive
    favourite (~0.77): half-spread plus fee is more than 10% of the
    protection a cross would buy, so no cross is sent."""
    def go(t, bid):
        bk = dict(rig.book(bid=bid, ask="%.2f" % (float(bid) + 0.01)),
                  bid_shares="50", ask_shares="50")
        return rig.ex.step(market=MARKET, book=bk, t_in_window_s=t,
                           p_up="0.50", p_source="TEST")
    go(2.0, "0.50")
    fill_side(rig, C.UP)
    t, whys = 7.0, []
    for b in FALL:
        rig.tick(5)
        whys.append((go(t, b).get("recovery_eval") or {}).get("why"))
        for o in orders(rig):
            if o.get("reason") == C.RECOVERY_REASON \
                    and D(o.get("filled", "0") or "0") == 0:
                rig.venue.fill(o["oid"], qty=(D(str(o["qty"])) / 2)
                               .quantize(D("0.01")))
        t += 5
    assert "TAKER_COST_RATIO" in whys, whys
    assert not [s for s in rig.venue.sent if not s.get("post_only")]
    assert len(recovery_orders(rig)) == 1


# ============================= 5. PURE PLAN: PENDING, UNCERTAIN, REPEATS

def _p(**kw):
    base = dict(entry_mode=C.STRADDLE, straddle_recovery_mode="MAKER",
                straddle_recovery_pair_cap_exempt=True,
                straddle_max_side_usd=D("0.30"),
                straddle_max_unmatched_usd=D("0.10"),
                straddle_max_window_loss_usd=D("0.20"),
                straddle_max_completed_pair_cost=D("0.96"),
                max_exposure_usd=D("0.55"))
    base.update(kw)
    return C.Params(**base)


INV = {C.UP: (D("0.10"), D("0.0500")), C.DOWN: (D("0"), D("0"))}
CAPS = {"cap": D("0.55"), "side_cap": D("0.30"), "unm_cap": D("0.10"),
        "wl_cap": D("0.20")}


def plan(*, inv=INV, resting=(), want=(), bid=D("0.30"), ask=D("0.31"),
         t=40.0, params=None, history=None, book=None, caps=CAPS):
    return C.recovery_plan(
        inv=inv, resting=list(resting), want=list(want), bid=bid, ask=ask,
        book=book or {"bid_shares": "100", "ask_shares": "100"}, t=t,
        params=params or _p(),
        history=NO_HISTORY if history is None else history, caps=caps)


def _o(oid, side, px, qty, **kw):
    return dict({"id": oid, "side": side, "price": D(px), "qty": D(qty),
                 "age_s": 1.0}, **kw)


def test_plan_runaway_maker_at_own_bid_is_ev_accretive():
    r = plan()
    assert r["action"] == "PLACE_MAKER" and r["hedge_side"] == C.DOWN
    o = r["orders"][0]
    assert o["post_only"] is True and o["price"] == D("0.69")
    assert o["reason"] == C.RECOVERY_REASON
    assert r["class"] == C.EV_ACCRETIVE
    assert D(r["d_worst"]) > 0 and D(r["d_ev_mid"]) >= 0


def test_plan_hedges_the_lower_outcome_even_when_it_is_the_underdog():
    #: UP heavy AND favourite, but overpaid: DOWN's outcome is lower, so
    #: DOWN (the underdog) is bought. Never the favourite as such.
    inv = {C.UP: (D("0.30"), D("0.2400")), C.DOWN: (D("0.10"), D("0.0800"))}
    r = plan(inv=inv, bid=D("0.70"), ask=D("0.71"))
    assert r["triggered"] and r["hedge_side"] == C.DOWN
    assert r["action"] == "PLACE_MAKER"
    assert r["orders"][0]["side"] == C.DOWN


def test_plan_pending_cancellation_waits_and_blocks_the_side():
    pend = _o("p1", C.DOWN, "0.40", "0.06", cancel_pending=True)
    r = plan(resting=[pend])
    assert r["action"] == "WAIT" and r["why"] == "CANCEL_IN_FLIGHT"
    assert not r["orders"] and r["drop_side"] == C.DOWN


def test_plan_own_pending_cancel_is_never_replaced_early():
    mine = _o("r1", C.DOWN, "0.69", "0.10", reason=C.RECOVERY_REASON,
              cancel_pending=True)
    r = plan(resting=[mine], history=dict(NO_HISTORY, maker_sent=1,
                                          first_age_s=31.0))
    assert r["action"] == "WAIT" and not r["orders"]


def test_plan_uncertain_light_order_is_counted_not_doubled():
    #: an order of unknown state at or above our price can still fill
    unc = _o("u1", C.DOWN, "0.69", "0.06", reason="STRADDLE_LEG")
    r = plan(resting=[unc])
    assert r["action"] == "PLACE_MAKER"
    assert r["orders"][0]["qty"] <= D("0.04")
    assert D(r["bounds"]["deficit"]) == D("0.04")


def test_plan_a_cheaper_core_leg_is_superseded_only_if_recovery_follows():
    cheap = _o("c1", C.DOWN, "0.46", "0.10", reason="STRADDLE_LEG")
    r = plan(resting=[cheap])
    assert r["action"] == "CANCEL" and r["drop_side"] == C.DOWN
    assert r["orders"] == [{"op": "CANCEL", "id": "c1"}]
    #: with the pair rule binding no recovery follows, so it stays
    r2 = plan(resting=[cheap], params=_p(
        straddle_recovery_pair_cap_exempt=False))
    assert r2["why"] == "PAIR_CAP" and not r2["orders"]


def test_plan_heavy_side_orders_count_in_every_fill_state():
    heavy = _o("h1", C.UP, "0.30", "0.20", reason="STRADDLE_LEG")
    r0, r1 = plan(), plan(resting=[heavy])
    assert r1["action"] == "PLACE_MAKER"
    #: the heavy order filling makes the worst case worse: judged with it
    assert D(r1["worst_before"]) < D(r0["worst_before"])


def test_plan_repeated_attempts_are_refused():
    for h, mode, want in (
            (dict(NO_HISTORY, maker_sent=1, first_age_s=40.0), "MAKER",
             "EPISODE_DONE"),
            (dict(NO_HISTORY, maker_sent=1, taker_sent=1,
                  first_age_s=60.0), "MAKER_THEN_TAKER", "EPISODE_DONE"),
            (dict(NO_HISTORY, maker_sent=1, first_age_s=10.0),
             "MAKER_THEN_TAKER", "MAKER_WAIT")):
        r = plan(history=h, params=_p(straddle_recovery_mode=mode))
        assert r["why"] == want and not r["orders"], (h, r)


def test_plan_unreadable_history_does_nothing():
    for h in (None, "x", {"maker_sent": "a"}, {"maker_sent": -1},
              {"maker_sent": 1, "first_age_s": None},
              {"filled_usd": "-1"}):
        r = C.recovery_plan(inv=INV, resting=[], want=[], bid=D("0.30"),
                            ask=D("0.31"), book={}, t=40.0, params=_p(),
                            history=h, caps=CAPS)
        assert r["why"] == "HISTORY_UNREADABLE" and not r["orders"], h


def test_plan_two_recovery_orders_resting_are_both_withdrawn():
    a = _o("r1", C.DOWN, "0.69", "0.05", reason=C.RECOVERY_REASON)
    b = _o("r2", C.DOWN, "0.68", "0.05", reason=C.RECOVERY_REASON)
    r = plan(resting=[a, b], history=dict(NO_HISTORY, maker_sent=2,
                                          first_age_s=5.0))
    assert r["why"] == "MULTIPLE_RECOVERY_ORDERS"
    assert {o["id"] for o in r["orders"]} == {"r1", "r2"}


def test_plan_working_maker_kept_then_withdrawn_at_the_wait():
    mine = _o("r1", C.DOWN, "0.69", "0.10", reason=C.RECOVERY_REASON)
    h = dict(NO_HISTORY, maker_sent=1, first_age_s=5.0)
    assert plan(resting=[mine], history=h)["action"] == "WORKING"
    old = dict(mine, age_s=30.0)
    r = plan(resting=[old], history=h)
    assert r["why"] == "RECOVERY_WAIT_EXPIRED"
    assert r["orders"] == [{"op": "CANCEL", "id": "r1"}]
    late = plan(resting=[mine], history=h, t=271.0)
    assert late["why"] == "RECOVERY_HORIZON_PASSED"


def test_plan_temporary_reversal_withdraws_nothing_new_and_no_taker():
    #: reverted: mark above the trigger, the maker has had its wait
    h = dict(NO_HISTORY, maker_sent=1, first_age_s=31.0)
    r = plan(bid=D("0.55"), ask=D("0.56"), history=h,
             params=_p(straddle_recovery_mode="MAKER_THEN_TAKER"))
    assert r["why"] == "NOT_TRIGGERED" and not r["orders"]


def test_plan_recovering_winner_not_triggered():
    r = plan(bid=D("0.60"), ask=D("0.61"))
    assert r["why"] == "NOT_TRIGGERED" and not r["orders"]


def test_plan_after_the_horizon_nothing_new():
    r = plan(t=270.0)
    assert r["why"] == "NOT_TRIGGERED" and not r["orders"]


def test_plan_completion_in_flight_stands_recovery_down():
    comp = {"op": "PLACE", "side": C.DOWN, "price": D("0.46"),
            "qty": D("0.10"), "reason": "STRADDLE_COMPLETION",
            "post_only": True, "intent": "BUY"}
    r = plan(want=[comp])
    assert r["why"] == "COMPLETION_IN_FLIGHT" and not r["orders"]


# ===================================================== 6. CAPS AND BUDGET

def test_plan_budget_side_and_exposure_caps_bound_the_quantity():
    big = {C.UP: (D("0.60"), D("0.3000")), C.DOWN: (D("0"), D("0"))}
    r = plan(inv=big)
    q = r["orders"][0]["qty"]
    assert q * D("0.69") <= D("0.10")                 # budget, not deficit
    assert r["bounds"]["budget"] < r["bounds"]["deficit"]
    spent = plan(inv=big, history=dict(
        NO_HISTORY, maker_sent=1, first_age_s=40.0, filled_usd="0.09"),
        params=_p(straddle_recovery_mode="MAKER_THEN_TAKER",
                  straddle_recovery_taker_cost_ratio=D("1")))
    if spent["orders"]:
        o = spent["orders"][0]
        assert o["price"] * o["qty"] <= D("0.01") + D("1e-9")
    else:
        assert spent["why"].startswith("NO_ROOM")
    full = plan(caps=dict(CAPS, cap=D("0.05")))
    assert full["why"] == "NO_ROOM:exposure_cap"
    side = plan(caps=dict(CAPS, side_cap=D("0.005")))
    assert side["why"] == "NO_ROOM:side_cap"


def test_plan_taker_is_loss_reduction_with_depth_and_cost_ratio():
    p = _p(straddle_recovery_mode="MAKER_THEN_TAKER")
    h = dict(NO_HISTORY, maker_sent=1, first_age_s=31.0)
    bk = dict(bid=D("0.38"), ask=D("0.39"))
    r = plan(params=p, history=h, book={"bid_shares": "100",
                                        "ask_shares": "100"}, **bk)
    assert r["triggered"] and r["action"] == "PLACE_TAKER", r
    o = r["orders"][0]
    assert o["post_only"] is False and o["price"] == D("0.62")
    assert r["class"] == C.LOSS_REDUCTION
    assert D(r["fee_per_share"]) == (D("0.11") * D("0.62") * D("0.38"))
    thin = plan(params=p, history=h, book={"bid_shares": "0.04"}, **bk)
    assert thin["orders"][0]["qty"] <= D("0.03")      # 0.75 x depth
    none = plan(params=p, history=h, book={"bid_shares": None}, **bk)
    assert none["why"] == "DEPTH_UNREADABLE"
    #: an expensive favourite: half-spread + fee is > 10% of what it buys
    dear = plan(params=p, history=h, bid=D("0.20"), ask=D("0.21"))
    assert dear["why"] == "TAKER_COST_RATIO" and not dear["orders"]
    strict = plan(params=_p(straddle_recovery_mode="MAKER_THEN_TAKER",
                            straddle_recovery_taker_cost_ratio=D("0.0001")),
                  history=h, **bk)
    assert strict["why"] == "TAKER_COST_RATIO" and not strict["orders"]


def test_plan_no_improvement_no_order():
    flat = {C.UP: (D("0.10"), D("0.0500")), C.DOWN: (D("0.10"),
                                                     D("0.0600"))}
    r = plan(inv=flat)
    assert r["why"] in ("BALANCED", "NOT_TRIGGERED") and not r["orders"]


# ================================================= 7. THE CROSSING GATES

def test_controller_suppresses_a_recovery_cross_outside_its_mode():
    o = {"op": "PLACE", "reason": C.RECOVERY_REASON, "intent": "BUY",
         "post_only": False}
    assert not C._crossing_admitted(o, C.Params())
    assert not C._crossing_admitted(o, C.Params(
        straddle_recovery_mode="MAKER"))
    assert C._crossing_admitted(o, C.Params(
        straddle_recovery_mode="MAKER_THEN_TAKER"))
    other = dict(o, reason="STRADDLE_LEG")
    assert not C._crossing_admitted(other, C.Params(
        straddle_recovery_mode="MAKER_THEN_TAKER"))


def _fault(**kw):
    a = dict(order={"reason": C.RECOVERY_REASON, "side": C.DOWN,
                    "price": "0.70", "qty": "0.10"},
             inv={C.UP: {"qty": D("0.10"), "cost": D("0.05")},
                  C.DOWN: {"qty": D("0"), "cost": D("0")}},
             working_same_side_qty=D("0"),
             book={"ask": "0.70", "ask_shares": "1", "age_s": 0.5},
             max_usd=D("0.10"), fee_coef=D("0.11"),
             depth_haircut=D("0.75"))
    a.update(kw)
    return X.recovery_taker_fault(**a)


def test_executor_recovery_taker_fault(monkeypatch):
    monkeypatch.setenv(X.TAKER_SLIPPAGE_TICKS_ENV, "0")
    assert _fault() is None
    assert _fault(order={"reason": "STRADDLE_LEG", "side": C.DOWN,
                         "price": "0.70", "qty": "0.10"}) \
        == "RECOVERY_REASON_REQUIRED"
    assert _fault(book={"ask": "0.70", "ask_shares": "1", "age_s": 9}) \
        == "TAKER_BOOK_STALE"
    assert _fault(book={"ask": "0.70", "ask_shares": "0.12",
                        "age_s": 0.5}) == "TAKER_DEPTH_SHORT"
    assert _fault(max_usd=D("0.05")) == "RECOVERY_NOTIONAL_CAP"
    assert _fault(max_usd=D("5")) is None           # clamped to $0.10
    assert _fault(order={"reason": C.RECOVERY_REASON, "side": C.DOWN,
                         "price": "0.70", "qty": "0.15"},
                  inv={C.UP: {"qty": D("0.20"), "cost": D("0.10")},
                       C.DOWN: {"qty": D("0"), "cost": D("0")}},
                  max_usd=D("5")) == "RECOVERY_NOTIONAL_CAP"
    assert _fault(working_same_side_qty=D("0.05")) \
        == "RECOVERY_EXCEEDS_DEFICIT"
    assert _fault(order={"reason": C.RECOVERY_REASON, "side": C.UP,
                         "price": "0.30", "qty": "0.10"}) \
        == "RECOVERY_EXCEEDS_DEFICIT"
    #: within the deficit a buy raises the worst outcome whenever its
    #: all-in price is below 1; at or above 1 (here through the fee) it
    #: cannot, and is refused
    dear = dict(order={"reason": C.RECOVERY_REASON, "side": C.DOWN,
                       "price": "0.99", "qty": "0.05"},
                book={"ask": "0.99", "ask_shares": "1", "age_s": 0.5})
    assert _fault(**dear) is None
    assert _fault(fee_coef=D("2"), **dear) \
        == "RECOVERY_DOES_NOT_IMPROVE_WORST"


def test_executor_refuses_a_recovery_cross_without_its_switch(
        rig, maker, monkeypatch):
    """Even if a crossing recovery reached the executor, it is refused
    unless L5_BTC5M_RECOVERY_TAKER=YES."""
    rig.go(t=2.0, bid="0.50", ask="0.51")
    fill_side(rig, C.UP)
    rep = {"refused": [], "would_submit": [], "exposure": {}}
    rig.ex._place(MARKET, {"op": "PLACE", "side": C.DOWN,
                           "price": D("0.70"), "qty": D("0.05"),
                           "post_only": False, "intent": "BUY",
                           "reason": C.RECOVERY_REASON, "slot": 0},
                  rig.now if hasattr(rig, "now") else None, rep)
    assert rep["refused"] and rep["refused"][0]["reason"] \
        == "RECOVERY_TAKER_DISABLED"
    assert not [s for s in rig.venue.sent if not s.get("post_only")]


# ======================================== 8. ACCUMULATION CONTINUES AFTER

def test_no_action_steps_are_identical_to_off_and_legs_resume(
        rig, maker, monkeypatch):
    """Whenever recovery takes no action, the step's orders and reason are
    EXACTLY what OFF decides on the same inputs -- before, between and
    after the episode -- and after the episode ends the straddle's own
    legs are quoted again. Recovery never stops accumulation the core
    would otherwise do."""
    real = C.decide
    checked = {"none": 0, "acted": 0}

    def twin(**kw):
        on = real(**kw)
        rec = (on.get("evaluation") or {}).get("recovery") or {}
        off_kw = dict(kw, params=C._dc_replace(
            kw["params"], straddle_recovery_mode="OFF"),
            recovery_history=None)
        off = real(**off_kw)
        if rec.get("action") == "NONE":
            checked["none"] += 1
            assert on["orders"] == off["orders"], rec
            assert on["why"] == off["why"]
        else:
            checked["acted"] += 1
        return on
    monkeypatch.setattr(C, "decide", twin)
    #: down, hold low past the 30 s maker wait (never filled), then swing
    path = FALL[:5] + ("0.28",) * 8 + ("0.40", "0.50", "0.55", "0.45",
                                       "0.35", "0.50", "0.60", "0.45")
    marks = {}

    def step(rig_, r, t):
        if (r.get("recovery_eval") or {}).get("why") == "EPISODE_DONE" \
                and "n" not in marks:
            marks["n"] = len(rig_.venue.sent)
        if "n" in marks:
            for o in orders(rig_):
                if o.get("reason") == "STRADDLE_LEG":
                    rig_.venue.fill(o["oid"])
    runaway(rig, path, on_step=step)
    assert len(recovery_orders(rig)) == 1
    assert recovery_orders(rig)[0]["filled_qty"] in ("0", "0.00")
    assert checked["none"] >= 5 and checked["acted"] >= 2, checked
    later = [s for s in rig.venue.sent[marks["n"]:] if s["action"] == "BUY"]
    assert later, "the straddle stopped quoting after the recovery episode"
    caps_hold(rig)
