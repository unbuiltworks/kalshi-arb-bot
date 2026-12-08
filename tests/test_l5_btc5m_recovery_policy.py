"""BOUNDED RECOVERY POLICY (default OFF), L5_BTC5M_RECOVERY_POLICY=COMPLETE.

It is the existing opt-in recovery (`recovery_plan`, reason
STRADDLE_RECOVERY, the executor's own gates and campaign guards) with
explicit bounds added: minimum seconds unmatched, minimum seconds left,
maximum locked loss per share and per window, and a bounded slippage
allowance for the cross. It buys the OTHER side of existing unmatched
inventory, which on this single-instrument venue is the same wire order as
selling the held leg; there is no separate SELL. It never acts while a
positive-floor completion is executable: that is the completion's job.

Evidence: analysis/l5/btc5m/recovery_policy_20261208/README.md. No trigger
is shown to beat holding; this file pins the mechanism, not a claim.

Pinned here: unset or incompletely set, nothing changes; each bound
refuses by name; the verdict (candidates, chosen action, expected locked
result) is in the step report; every existing cap and gate still binds.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X

from tests.test_l5_btc5m_execution import (          # noqa: F401
    armed, clean_env)
from tests.test_l5_btc5m_recovery_optin import (     # noqa: F401
    CAPS, FALL, INV, MARKET, NO_HISTORY, _o, _p, _rig, caps_hold,
    fill_side, orders, production, recovery_orders, runaway, sent)

POLICY_ENVS = (X.RECOVERY_POLICY_ENV, X.RECOVERY_MIN_UNMATCHED_S_ENV,
               X.RECOVERY_MIN_REMAINING_S_ENV,
               X.RECOVERY_MAX_LOSS_PER_SHARE_ENV,
               X.RECOVERY_MAX_LOSS_WINDOW_USD_ENV,
               X.RECOVERY_TAKER_SLIPPAGE_TICKS_ENV)
FULL = {X.RECOVERY_POLICY_ENV: "COMPLETE",
        X.RECOVERY_MIN_UNMATCHED_S_ENV: "20",
        X.RECOVERY_MIN_REMAINING_S_ENV: "60",
        X.RECOVERY_MAX_LOSS_PER_SHARE_ENV: "0.25",
        X.RECOVERY_MAX_LOSS_WINDOW_USD_ENV: "0.03"}


@pytest.fixture
def clean(monkeypatch):
    for k in POLICY_ENVS + (X.STRADDLE_RECOVERY_MODE_ENV,
                            X.RECOVERY_TAKER_ENV,
                            X.RECOVERY_PAIR_CAP_EXEMPT_ENV):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def policy(production, clean, monkeypatch):
    for k, v in FULL.items():
        monkeypatch.setenv(k, v)


# ------------------------------------------------------------ switches

def test_unset_is_off_and_overrides_nothing(clean):
    assert X.recovery_policy() == {"on": False, "why": None, "raw": None}
    assert X.recovery_policy_params() == {}
    p = C.Params()
    assert p.straddle_recovery_policy is False
    assert p.straddle_recovery_mode == C.RECOVERY_OFF
    assert p.straddle_recovery_max_loss_per_share is None
    assert p.straddle_recovery_max_loss_window_usd is None


def test_every_bound_is_required_and_ranged(clean, monkeypatch):
    for k, v in FULL.items():
        monkeypatch.setenv(k, v)
    assert X.recovery_policy()["on"] is True
    for env, bad, why in (
            (X.RECOVERY_MIN_UNMATCHED_S_ENV, None, "MIN_UNMATCHED_S"),
            (X.RECOVERY_MIN_UNMATCHED_S_ENV, "0", "MIN_UNMATCHED_S"),
            (X.RECOVERY_MIN_REMAINING_S_ENV, None, "MIN_REMAINING_S"),
            (X.RECOVERY_MIN_REMAINING_S_ENV, "10", "MIN_REMAINING_S"),
            (X.RECOVERY_MAX_LOSS_PER_SHARE_ENV, None, "MAX_LOSS_PER_SHARE"),
            (X.RECOVERY_MAX_LOSS_PER_SHARE_ENV, "0.31", "MAX_LOSS_PER_SHARE"),
            (X.RECOVERY_MAX_LOSS_PER_SHARE_ENV, "nan", "MAX_LOSS_PER_SHARE"),
            (X.RECOVERY_MAX_LOSS_WINDOW_USD_ENV, None, "MAX_LOSS_WINDOW_USD"),
            (X.RECOVERY_MAX_LOSS_WINDOW_USD_ENV, "0.06",
             "MAX_LOSS_WINDOW_USD"),
            (X.RECOVERY_MAX_LOSS_WINDOW_USD_ENV, "-1", "MAX_LOSS_WINDOW_USD"),
            (X.RECOVERY_TAKER_SLIPPAGE_TICKS_ENV, "3", "TAKER_SLIPPAGE"),
            (X.RECOVERY_TAKER_SLIPPAGE_TICKS_ENV, "x", "TAKER_SLIPPAGE")):
        with monkeypatch.context() as m:
            if bad is None:
                m.delenv(env)
            else:
                m.setenv(env, bad)
            got = X.recovery_policy()
            assert got["on"] is False and got["why"].startswith(why), got
            assert X.recovery_policy_params() == {}


def test_spellings(clean, monkeypatch):
    for k, v in FULL.items():
        monkeypatch.setenv(k, v)
    for raw, why in (("complete", "POLICY_UNREADABLE"),
                     ("YES", "POLICY_UNREADABLE"),
                     ("SELL", "SELL_IS_THE_SAME_WIRE_ORDER_AS_COMPLETE"),
                     ("OFF", None)):
        monkeypatch.setenv(X.RECOVERY_POLICY_ENV, raw)
        assert X.recovery_policy()["on"] is False
        assert X.recovery_policy()["why"] == why
    monkeypatch.setenv(X.RECOVERY_POLICY_ENV, "COMPLETE")
    monkeypatch.setenv(X.STRADDLE_RECOVERY_MODE_ENV, "MAKER")
    assert X.recovery_policy()["why"] == "LEGACY_RECOVERY_MODE_ALSO_SET"


def test_cross_needs_the_existing_taker_switch(clean, monkeypatch):
    for k, v in FULL.items():
        monkeypatch.setenv(k, v)
    got = X.recovery_policy_params()
    assert got["straddle_recovery_mode"] == C.RECOVERY_MAKER
    assert got["straddle_recovery_policy"] is True
    assert got["straddle_recovery_max_loss_per_share"] == D("0.25")
    monkeypatch.setenv(X.RECOVERY_TAKER_ENV, "YES")
    assert X.recovery_policy_params()["straddle_recovery_mode"] \
        == C.RECOVERY_MAKER_THEN_TAKER


# ------------------------------------------------- the plan (pure)

def pp(**kw):
    base = dict(straddle_recovery_policy=True,
                straddle_recovery_min_unmatched_s=20.0,
                straddle_recovery_min_remaining_s=60.0,
                straddle_recovery_max_loss_per_share=D("0.25"),
                straddle_recovery_max_loss_window_usd=D("0.03"))
    base.update(kw)
    return _p(**base)


def hist(age=30.0, **kw):
    return dict(NO_HISTORY, unmatched_age_s=age, **kw)


def plan(*, inv=INV, bid=D("0.30"), ask=D("0.31"), t=40.0, params=None,
         history=None, resting=(), want=()):
    return C.recovery_plan(
        inv=inv, resting=list(resting), want=list(want), bid=bid, ask=ask,
        book={"bid_shares": "100", "ask_shares": "100"}, t=t,
        params=params or pp(),
        history=hist() if history is None else history, caps=CAPS)


def test_plan_places_one_bounded_maker_and_reports_the_candidates():
    out = plan()
    assert out["action"] == "PLACE_MAKER", out
    (o,) = out["orders"]
    assert o["side"] == C.DOWN and o["intent"] == "BUY"
    assert o["post_only"] is True and o["reason"] == C.RECOVERY_REASON
    assert o["price"] == D("0.69") and o["qty"] == D("0.10")
    c = out["candidates"]
    assert set(c) == {"HOLD", "COMPLETE_MAKER", "COMPLETE_TAKER", "SELL"}
    assert c["SELL"] == "SAME_WIRE_ORDER_AS_COMPLETE"
    assert D(c["COMPLETE_MAKER"]["pair_cost"]) == D("1.19")
    assert D(c["COMPLETE_TAKER"]["pair_cost_all_in"]) > D("1.20")
    assert D(c["HOLD"]["worst"]) == D("-0.05")
    #: 0.10 shares at a locked loss of 0.19 each
    assert D(out["locked_loss_per_share"]) == D("0.19")
    assert D(out["expected_locked_result_usd"]) == D("-0.019")
    assert D(out["locked_loss_window_usd"]) == D("0.019")
    #: it never buys the held side and never exceeds the deficit
    assert D(out["worst_after"]) > D(out["worst_before"])


def test_plan_each_bound_refuses_by_name():
    assert plan(params=pp(straddle_recovery_max_loss_per_share=D("0.10"))
                )["why"] == "LOCKED_LOSS_PER_SHARE"
    assert plan(params=pp(straddle_recovery_max_loss_window_usd=D("0.01"))
                )["why"] == "LOCKED_LOSS_WINDOW"
    assert plan(history=hist(age=None))["why"] == "UNMATCHED_AGE_UNREADABLE"
    assert plan(history=dict(NO_HISTORY))["why"] == "UNMATCHED_AGE_UNREADABLE"
    assert plan(history=hist(age=19.9))["why"] == "UNMATCHED_TOO_YOUNG"
    assert plan(t=241.0)["why"] == "TOO_LATE_IN_WINDOW"
    assert plan(t=240.0)["action"] == "PLACE_MAKER"
    #: a bound left unset under the policy is a refusal, never "unbounded"
    assert plan(params=pp(straddle_recovery_max_loss_per_share=None)
                )["why"] == "LOSS_PER_SHARE_BOUND_UNSET"
    assert plan(params=pp(straddle_recovery_max_loss_window_usd=None)
                )["why"] == "LOSS_WINDOW_BOUND_UNSET"
    for o in (plan(params=pp(straddle_recovery_max_loss_per_share=D("0.10"))),
              plan(history=hist(age=1.0)), plan(t=241.0)):
        assert o["orders"] == [] and o["action"] == "NONE"
        assert o["drop_side"] is None


def test_plan_window_bound_counts_what_recovery_already_locked():
    #: an earlier recovery fill of 0.05 @ 0.69 against the 0.50 leg locked
    #: 0.0095; the rest (0.05 more) would lock 0.0095 again
    inv = {C.UP: (D("0.10"), D("0.05")), C.DOWN: (D("0.05"), D("0.0345"))}
    h = hist(maker_sent=1, first_age_s=40.0, filled_qty="0.05",
             filled_usd="0.0345")
    par = pp(straddle_recovery_mode="MAKER_THEN_TAKER",
             straddle_recovery_taker_cost_ratio=D("1"),
             straddle_recovery_max_loss_window_usd=D("0.015"))
    out = plan(inv=inv, history=h, params=par)
    assert out["why"] == "LOCKED_LOSS_WINDOW", out
    out = plan(inv=inv, history=h, params=C._dc_replace(
        par, straddle_recovery_max_loss_window_usd=D("0.03")))
    assert out["action"] == "PLACE_TAKER", out
    assert D(out["locked_loss_window_usd"]) > D("0.019")


def test_plan_never_fires_while_a_positive_floor_completion_exists():
    #: UP 0.20 @ 0.50 against DOWN 0.10 @ 0.90: deteriorated, DOWN is the
    #: lower outcome, and DOWN is on offer at 0.41 -> pair 0.94 all-in
    inv = {C.UP: (D("0.20"), D("0.10")), C.DOWN: (D("0.10"), D("0.09"))}
    out = plan(inv=inv, bid=D("0.59"), ask=D("0.61"))
    assert out["triggered"] is True and out["hedge_side"] == C.DOWN
    assert out["why"] == "POSITIVE_FLOOR_COMPLETION_AVAILABLE", out
    assert out["orders"] == []
    #: a wide book: the cross would lock a loss, the maker a profit. A
    #: profit-locking order is a completion and is left to that logic.
    out = plan(inv=inv, bid=D("0.45"), ask=D("0.55"))
    assert out["why"] == "POSITIVE_FLOOR_IS_COMPLETION", out
    assert out["orders"] == []


def test_plan_stands_down_for_a_completion_in_flight():
    want = [dict(C._place(C.DOWN, D("0.46"), D("0.10"),
                          "STRADDLE_COMPLETION"))]
    assert plan(want=want)["why"] == "COMPLETION_IN_FLIGHT"


def test_plan_cross_slippage_is_bounded_and_costed_at_the_limit():
    h = hist(maker_sent=1, first_age_s=40.0)
    par = pp(straddle_recovery_mode="MAKER_THEN_TAKER",
             straddle_recovery_taker_cost_ratio=D("1"))
    base = plan(history=h, params=par)
    assert base["action"] == "PLACE_TAKER" and base["price"] == "0.70"
    assert "offer" not in base
    one = plan(history=h, params=C._dc_replace(
        par, straddle_recovery_taker_slippage_ticks=1))
    assert one["price"] == "0.71" and one["offer"] == "0.70"
    assert one["orders"][0]["post_only"] is False
    #: the fee is the worst over the range, so the limit costs more
    assert D(one["locked_loss_per_share"]) > D(base["locked_loss_per_share"])
    many = plan(history=h, params=C._dc_replace(
        par, straddle_recovery_taker_slippage_ticks=9))
    assert many["price"] == "0.72"          # never more than two ticks


def test_plan_existing_caps_still_bind_under_the_policy():
    #: exposure cap, side cap and the per-window recovery budget
    out = plan(params=pp(straddle_recovery_max_usd=D("0.03")))
    assert out["orders"][0]["qty"] == D("0.04")      # 0.03 / 0.69
    assert plan(params=pp(straddle_recovery_max_usd=D("0.005"))
                )["why"] == "NO_ROOM:budget"
    caps = dict(CAPS, cap=D("0.05"))
    out = C.recovery_plan(
        inv=INV, resting=[], want=[], bid=D("0.30"), ask=D("0.31"),
        book={"bid_shares": "100", "ask_shares": "100"}, t=40.0,
        params=pp(), history=hist(), caps=caps)
    assert out["orders"] == [] and out["why"].startswith("NO_ROOM")
    #: the campaign guard
    h = hist(campaign={"episodes": 3, "locked_loss_usd": "0.20",
                       "expected_cost_usd": "0"})
    assert plan(history=h)["why"] == "CAMPAIGN_LOCKED_LOSS_LIMIT"
    #: not triggered -> nothing, whatever the bounds
    assert plan(bid=D("0.49"), ask=D("0.50"))["why"] == "NOT_TRIGGERED"
    assert plan(inv={C.UP: (D("0"), D("0")), C.DOWN: (D("0"), D("0"))}
                )["why"] == "NO_INVENTORY"


def test_legacy_recovery_plan_is_untouched_by_the_new_fields():
    """The frozen opt-in recovery, with every new field at its default,
    reports exactly the keys it always did."""
    out = C.recovery_plan(
        inv=INV, resting=[], want=[], bid=D("0.30"), ask=D("0.31"),
        book={"bid_shares": "100", "ask_shares": "100"}, t=40.0,
        params=_p(), history=NO_HISTORY, caps=CAPS)
    assert out["action"] == "PLACE_MAKER"
    for k in ("candidates", "locked_loss_per_share", "offer",
              "locked_loss_window_usd", "expected_locked_result_usd"):
        assert k not in out
    assert "unmatched_age_s" not in out["history"]


# ------------------------------------------------- end to end (executor)

def test_incomplete_policy_env_is_identical_to_off(tmp_path, production,
                                                   clean, monkeypatch):
    off = _rig(tmp_path / "a")
    r_off = runaway(off, FALL)
    for k, v in FULL.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv(X.RECOVERY_MAX_LOSS_WINDOW_USD_ENV)
    bad = _rig(tmp_path / "b", monkeypatch)
    r_bad = runaway(bad, FALL)
    assert sent(bad) == sent(off)
    assert [r.get("action") for r in r_bad] == [r.get("action") for r in r_off]
    assert [r.get("why") for r in r_bad] == [r.get("why") for r in r_off]
    assert not any("recovery_eval" in r for r in r_bad)
    assert recovery_orders(bad) == []


def test_runaway_under_the_policy_waits_then_sends_one_bounded_maker(
        tmp_path, policy):
    rig = _rig(tmp_path)
    reports = runaway(rig, FALL)
    evals = [r.get("recovery_eval") or {} for r in reports]
    whys = [e.get("why") for e in evals]
    assert "UNMATCHED_TOO_YOUNG" in whys
    first = whys.index("RECOVERY_MAKER")
    assert "UNMATCHED_TOO_YOUNG" in whys[:first]
    e = evals[first]
    assert e["candidates"]["SELL"] == "SAME_WIRE_ORDER_AS_COMPLETE"
    assert D(e["locked_loss_per_share"]) <= D("0.25")
    assert D(e["locked_loss_window_usd"]) <= D("0.03")
    assert D(e["expected_locked_result_usd"]) < 0
    rows = recovery_orders(rig)
    assert len(rows) == 1 and rows[0]["post_only"] is not False
    inv = rig.ex.inventory(MARKET)
    assert rows[0]["side"] == C.DOWN
    assert D(rows[0]["qty"]) <= D(str(inv[C.UP]["qty"]))
    #: no cross without the existing taker switch
    assert all(s.get("post_only") for s in rig.venue.sent
               if s["action"] == "BUY")
    caps_hold(rig)


def test_a_tight_loss_bound_sends_nothing_and_equals_off(
        tmp_path, production, clean, monkeypatch):
    off = _rig(tmp_path / "a")
    runaway(off, FALL)
    for k, v in FULL.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(X.RECOVERY_MAX_LOSS_PER_SHARE_ENV, "0.01")
    on = _rig(tmp_path / "b", monkeypatch)
    reports = runaway(on, FALL)
    assert recovery_orders(on) == []
    assert sent(on) == sent(off)
    whys = {(r.get("recovery_eval") or {}).get("why") for r in reports}
    assert "LOCKED_LOSS_PER_SHARE" in whys


def test_unmatched_age_clock(tmp_path, policy):
    rig = _rig(tmp_path)
    now = rig.ex._now()
    assert rig.ex.unmatched_age_s(MARKET, now) is None       # flat
    rig.go(t=2.0, bid="0.50", ask="0.51")
    fill_side(rig, C.UP)
    rig.tick(5)
    rig.go(t=7.0, bid="0.50", ask="0.51")
    t1 = rig.ex._now()
    a1 = rig.ex.unmatched_age_s(MARKET, t1)
    assert a1 is not None and a1 >= 0.0
    rig.tick(5)
    assert rig.ex.unmatched_age_s(MARKET, rig.ex._now()) == pytest.approx(
        a1 + 5.0)
    #: unreadable clock -> no age, and the plan then refuses
    assert rig.ex.unmatched_age_s(MARKET, None) is None
