"""OPENING ADMISSION v2 + OPENING STATE MACHINE (default OFF). Offline; mechanism only, not venue evidence.

Switches (src/l5_btc5m_maker_hybrid.py): L5_BTC5M_MH_OPEN_ADMISSION (BAND | PAIR_COST), L5_BTC5M_MH_OPEN_BAND_LO/_HI,
L5_BTC5M_MH_OPEN_BY_S, L5_BTC5M_MH_OPEN_STATES (+ _OPEN_RECOVERY_PAIR_CAP / _MAX_LOSS_USD).

  * parity: every switch unset -> config and every opening / cycle decision identical to the base;
  * the 16:25Z regression (owner requirement 5): with the state machine ON no same-side order after the opening
    fill, the recovery is evaluated at the fill, final UP <= 0.5;
  * a skewed opening that completes; a skewed opening left one-legged with the loss bounded; a partial opening
    that recovers after the market leaves the band; the fallback deadline counted from the opening."""
from __future__ import annotations

import json
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_maker_hybrid as MH
from tests import l5_btc5m_e2e_acceptance_harness as E

UP, DN = "UP", "DOWN"
STATES_ON = {MH.OPEN_STATES_ENV: "ON"}


def _env(**kw):
    e = {MH.ENV: "YES", MH.PARAMS_ENV: E.MH_PARAMS}
    e.update(kw)
    return e


# ------------------------------------------------------------------ config (pure)
def test_default_config_is_unchanged_and_new_keys_only_when_set():
    base = MH.config(_env())
    for k in ("open_admission", "open_states", "open_recovery_pair_cap", "open_recovery_max_loss_usd"):
        assert k not in base
    assert base["open_band"] == [D("0.40"), D("0.60")] and base["open_by_s"] == 60
    c = MH.config(_env(**{MH.OPEN_ADMISSION_ENV: "BAND"}))
    assert c == base
    c = MH.config(_env(**{MH.OPEN_BAND_LO_ENV: "0.20", MH.OPEN_BAND_HI_ENV: "0.80", MH.OPEN_BY_S_ENV: "120"}))
    assert c["open_band"] == [D("0.20"), D("0.80")] and c["open_by_s"] == 120
    c = MH.config(_env(**STATES_ON))
    assert c["open_states"] and c["open_recovery_pair_cap"] == D("0.98")
    assert c["open_recovery_max_loss_usd"] == D("0.10")


@pytest.mark.parametrize("k,v", [(MH.OPEN_ADMISSION_ENV, "WIDE"), (MH.OPEN_BAND_LO_ENV, "0.6"),
                                 (MH.OPEN_BAND_LO_ENV, "0.455"), (MH.OPEN_BAND_HI_ENV, "0.99"),
                                 (MH.OPEN_BY_S_ENV, "240"), (MH.OPEN_BY_S_ENV, "0"), (MH.OPEN_BY_S_ENV, "x"),
                                 (MH.OPEN_RECOVERY_CAP_ENV, "1.13"), (MH.OPEN_RECOVERY_LOSS_ENV, "0.11"),
                                 (MH.OPEN_RECOVERY_LOSS_ENV, "0")])
def test_unreadable_or_out_of_bound_values_fail_closed(k, v):
    e = _env(**{k: v})
    if k in (MH.OPEN_RECOVERY_CAP_ENV, MH.OPEN_RECOVERY_LOSS_ENV):
        e.update(STATES_ON)
    assert MH.config(e) == MH.INVALID


def test_recovery_allowance_is_separate_from_the_accumulation_ceilings():
    c0 = MH.config(_env())
    c = MH.config(_env(**STATES_ON))
    #: default = today's approved terms exactly
    assert MH.fallback_cfg_for(c) == MH.fallback_cfg(c0) == {
        "pair_cap": D("0.98"), "max_open_loss_usd": D("0.10"), "pair_ceiling_all_in": D("0.98")}
    #: OFF: the wrapper is the existing function
    assert MH.fallback_cfg_for(c0) == MH.fallback_cfg(c0)
    c = MH.config(_env(**STATES_ON, **{MH.OPEN_RECOVERY_CAP_ENV: "1.06"}))
    f = MH.fallback_cfg_for(c)
    #: not clamped by completion_ceiling 0.98; the loss cap never above 0.10; accumulation ceilings unchanged
    assert f["pair_cap"] == f["pair_ceiling_all_in"] == D("1.06") and f["max_open_loss_usd"] == D("0.10")
    assert c["pair_ceiling"] == D("0.96") and c["completion_ceiling"] == D("0.98")


def test_pair_cost_admission_drops_only_the_band():
    c = MH.config(_env(**{MH.OPEN_ADMISSION_ENV: "PAIR_COST", MH.OPEN_REF_BID_ENV: "ON"}))
    bk = {"bid": D("0.18"), "ask": D("0.20")}
    assert MH.opening_prices_for(MH.config(_env(**{MH.OPEN_REF_BID_ENV: "ON"})), bk)[1]["why"] == "OUTSIDE_OPEN_BAND"
    px, tr = MH.opening_prices_for(c, bk)
    assert px == {UP: D("0.16"), DN: D("0.78")}
    rf = lambda legs: (True, D("0"), None)                                              # noqa: E731
    legs, tr = MH.opening(cfg=c, book=bk, risk_fn=rf, remaining_s=D("290"))
    #: 0.94 pair: EV = P x 0.03 - (1 - P) x loss < 0 on the recorded table -> refused, with the inputs traced
    assert legs == [] and tr["why"] == "OPEN_PAIR_COST_EV" and "ev_usd" in tr["pair_cost_admission"]
    ok, doc = MH.pair_cost_admit(c, bk, {UP: D("0.10"), DN: D("0.70")}, D("0"), D("290"))
    assert ok and D(doc["ev_usd"]) > 0                                 # a cheap pair (0.80) is admitted
    assert MH.pair_cost_admit(c, bk, px, D("0"), None)[0] is False      # unknown time: refused


def test_parity_opening_and_cycle_plan_with_every_switch_unset():
    """Unset switches: `opening` and `cycle_plan` give repr-identical output with or without the new kwargs'
    defaults, on randomized books (the existing parity test covers cycle_plan vs the base commit)."""
    rng = random.Random(11)
    c = MH.config(_env())
    rf = lambda legs: (sum(l["qty"] * l["price"] for l in legs) <= D("0.4"), D("0"), None)   # noqa: E731
    for _ in range(500):
        b = D(rng.randint(3, 95)) / 100
        bk = {"bid": b, "ask": b + D(rng.choice(["0.01", "0.02", "0.03"]))}
        a = repr(MH.opening(cfg=c, book=bk, risk_fn=rf))
        assert repr(MH.opening(cfg=c, book=bk, risk_fn=rf, remaining_s=D(rng.randint(0, 300)))) == a
        un = {UP: {"qty": D("0.5"), "cost": D("0.22")}, DN: {"qty": D("0"), "cost": D("0")}}
        kw = dict(cfg=c, book=bk, unmatched=un, covered={}, fee=D("0"), initiate_ok=True, remaining_s=D("200"),
                  slots=2, risk_fn=rf, keep=[], ld_adds=0)
        assert repr(MH.cycle_plan(**kw)) == repr(MH.cycle_plan(no_same_side=None, **kw))
    legs, tr = MH.cycle_plan(no_same_side="OPENING_RECOVERY", **kw)
    assert all(l_["side"] == DN for l_ in legs)
    assert {"action": "LADDER_DOWN", "why": "OPENING_RECOVERY"} in tr["refused"]


# ------------------------------------------------------------------ e2e (harness)
def _q(bid, ask):
    return E.q(bid, ask)


def path_1625(t):
    """The live 16:25Z window (C102): the opening is priced at t=13.5 on UP 0.46/0.48 (best bid - 2: UP 0.44,
    DOWN 0.50; pair 0.94); UP fills at ~14.7; then UP falls 0.44 -> 0.30 by t=25 and 0.14 by t=55 (DOWN bid 0.85),
    and stays there. DOWN ask right after the fill: 0.59 (the live +0.2 s reading)."""
    if t < 14.5:
        return _q("0.46", "0.48")
    m = E.lin([(14.5, 0.42), (25, 0.30), (55, 0.14), (300, 0.14)])(t)
    return E.mid_book(m)


def _sc_1625():
    return dict(path=path_1625, hooks=[(14.5, E.fill_open(UP))])


def _run(tmp_path, mp, spec, env):
    return E.run(tmp_path, mp, arm="ON", extra_env=env, **spec)


def _same_side_after_open(res):
    """Every UP order sent after the opening (the opening fills UP)."""
    return [o for o in res["orders"] if o["side"] == UP and o["sent"] and o["kind"] != MH.KIND_OPEN]


def test_1625z_without_the_switch_reproduces_the_same_side_ladder(tmp_path, monkeypatch):
    res = _run(tmp_path, monkeypatch, _sc_1625(), {})
    lad = [o for o in _same_side_after_open(res) if o["kind"] == MH.KIND_LADDER_DOWN]
    assert lad, res["orders"]
    assert any(p["fb"] == "HANDED_OVER:LADDER_ACTIVE" for p in res["plans"])
    assert D(res["inventory"][UP]["qty"]) > D("0.5")                   # the doubled exposure, as live


def test_1625z_state_machine_no_same_side_order_and_recovery_evaluated_at_the_fill(tmp_path, monkeypatch):
    res = _run(tmp_path, monkeypatch, _sc_1625(), dict(STATES_ON))
    t_fill = next(s["t"] for s in res["steps"] if D(s["inv"][UP]) > 0)
    assert _same_side_after_open(res) == [], res["orders"]
    assert D(res["inventory"][UP]["qty"]) <= D("0.5")
    #: the fallback was evaluated (not handed over to a ladder) on the first step that saw the fill
    fb = [p for p in res["plans"] if p["fb"] and p["t"] >= t_fill]
    assert fb and fb[0]["t"] == t_fill, fb[:3]
    assert not any("LADDER_ACTIVE" in (p["fb"] or "") for p in res["plans"])
    #: at the approved 0.98 cap the 0.44 + ~0.59 + fee pair is refused: it STAYS in recovery (no exposure added)
    assert fb[0]["fb"].startswith("NO_CROSS")
    #: stays in recovery: the DOWN opening leg keeps resting at its price (maker completion) all window
    dn = [o for o in res["orders"] if o["side"] == DN and o["kind"] == MH.KIND_OPEN][0]
    assert all(any(sd == DN for sd, _p in s["open"]) for s in res["steps"] if t_fill <= s["t"] < 265)
    assert dn["price"] == "0.50"
    assert not res["resv_violations"]


def test_1625z_study_cap_1_12_completes_the_opening_at_once(tmp_path, monkeypatch):
    """OFFLINE study value (not approved live): cap 1.12 all-in. The recovery is evaluated on the first step that
    sees the fill (t=15), withdraws the resting DOWN opening leg by exact id first (one venue read of cancel lag)
    and crosses on the next wake (t=20). The harness wakes every 5 s, so this uses a slower fall than 16:25Z
    (UP 0.42 -> 0.30 over 60 s): on the 16:25Z path itself the DOWN ask is 0.65 by the cross and the all-in pair
    (0.44 + 0.66 limit + 0.02 fee rounded up per order on 0.5 shares = 1.14) is refused even at 1.12."""
    def slow(t):
        if t < 14.5:
            return _q("0.46", "0.48")
        return E.mid_book(E.lin([(14.5, 0.42), (75, 0.30), (300, 0.30)])(t))
    spec = dict(path=slow, hooks=[(14.5, E.fill_open(UP))])
    res = _run(tmp_path, monkeypatch, spec, dict(STATES_ON, **{MH.OPEN_RECOVERY_CAP_ENV: "1.12"}))
    tk = [o for o in res["orders"] if o["post_only"] is False and o["side"] == DN]
    assert tk and D(tk[0]["filled"] or 0) > 0, res["orders"]
    assert D(res["inventory"][UP]["qty"]) == D(res["inventory"][DN]["qty"]) == D("0.5")
    loss = -min(D(res["payoff"][UP]), D(res["payoff"][DN]))
    assert loss <= D("0.10")                                            # the per-order loss allowance
    assert tk[0]["t"] is None or D(tk[0]["t"]) <= D("20.1")


def _skewed(fill_dn_at=None):
    """UP mid 0.25 at the start (outside 40/60, inside 20/80); UP opening (0.22) fills at t=5. Then either UP
    recovers and the DOWN opening leg trades at `fill_dn_at`, or UP keeps falling so the DOWN leg runs away."""
    if fill_dn_at is not None:
        pts = [(0, 0.25), (5, 0.25), (6, 0.22), (fill_dn_at - 5, 0.22), (fill_dn_at, 0.30), (300, 0.30)]
        hooks = [(5, E.fill_open(UP)), (fill_dn_at, E.fill_open(DN))]
    else:
        pts = [(0, 0.25), (5, 0.25), (6, 0.20), (40, 0.08), (300, 0.05)]
        hooks = [(5, E.fill_open(UP))]
    return dict(path=E.path_from(pts), hooks=hooks)


BAND_20_80 = {MH.OPEN_BAND_LO_ENV: "0.20", MH.OPEN_BAND_HI_ENV: "0.80"}


def test_skewed_opening_is_refused_by_the_default_band(tmp_path, monkeypatch):
    res = _run(tmp_path, monkeypatch, _skewed(60), {})
    assert not [o for o in res["orders"] if o["kind"] == MH.KIND_OPEN and o["sent"]]


def test_skewed_opening_completes(tmp_path, monkeypatch):
    res = _run(tmp_path, monkeypatch, _skewed(60), dict(BAND_20_80, **STATES_ON))
    opens = [o for o in res["orders"] if o["kind"] == MH.KIND_OPEN and o["sent"]]
    assert {o["side"] for o in opens} == {UP, DN}
    assert D(res["inventory"][UP]["qty"]) >= D(res["inventory"][DN]["qty"]) > 0
    assert min(D(res["payoff"][UP]), D(res["payoff"][DN])) > 0         # a completed sub-$1 pair (19c + 75c style)


def test_skewed_opening_left_one_legged_loss_bounded(tmp_path, monkeypatch):
    res = _run(tmp_path, monkeypatch, _skewed(None), dict(BAND_20_80, **STATES_ON))
    assert D(res["inventory"][UP]["qty"]) <= D("0.5")                   # never extended
    worst = min(D(res["payoff"][UP]), D(res["payoff"][DN]))
    assert worst >= -D("0.5") * D("0.25") - D("0.01")                   # at most the cheap filled leg
    assert not res["resv_violations"]


def test_partial_opening_recovers_after_the_market_leaves_the_band(tmp_path, monkeypatch):
    """UP opening fills at t=5 inside 40/60; UP then rallies to 0.75 (outside the band) and comes back so the
    resting DOWN completion trades through at t~200: the band never blocks the completion."""
    pts = [(0, 0.50), (5, 0.50), (6, 0.47), (60, 0.75), (150, 0.75), (200, 0.40), (300, 0.40)]
    for env in ({}, dict(STATES_ON)):
        res = E.run(tmp_path / ("on" if env else "off"), monkeypatch, arm="ON", extra_env=env,
                    path=E.path_from(pts), hooks=[(5, E.fill_open(UP))])
        inv = res["inventory"]
        assert D(inv[DN]["qty"]) >= D("0.5") <= D(inv[UP]["qty"]), (env, inv)
        if env:
            assert D(inv[UP]["qty"]) == D("0.5") or any(
                p["kind"] != MH.KIND_LADDER_DOWN for p in res["places"] if p["side"] == UP and p["t"] > 5)


def test_fallback_deadline_counts_from_the_opening(tmp_path, monkeypatch):
    """open_by_s 150: the opening is placed at ~t=130, UP fills at t=135. Off: the window-absolute 120 s deadline
    has already passed (HANDED_OVER:PAST_DEADLINE). On: deadline = placed_t + 120 (capped at 285)."""
    pts = [(0, 0.80), (125, 0.80), (128, 0.50), (300, 0.50)]
    spec = dict(path=E.path_from(pts), hooks=[(135, E.fill_open(UP))])
    by = {MH.OPEN_BY_S_ENV: "150"}
    off = E.run(tmp_path / "off", monkeypatch, arm="ON", extra_env=dict(by), **spec)
    on = E.run(tmp_path / "on", monkeypatch, arm="ON", extra_env=dict(by, **STATES_ON), **spec)
    assert [o for o in off["orders"] if o["kind"] == MH.KIND_OPEN and o["sent"]]
    fb_off = [p["fb"] for p in off["plans"] if p["fb"] and p["t"] >= 135]
    fb_on = [p["fb"] for p in on["plans"] if p["fb"] and p["t"] >= 135]
    assert fb_off and fb_off[0] == "HANDED_OVER:PAST_DEADLINE", fb_off[:3]
    assert fb_on and fb_on[0] != "HANDED_OVER:PAST_DEADLINE", fb_on[:3]


def test_json_dump_is_stable():
    json.dumps(MH.fallback_cfg_for(MH.config(_env(**STATES_ON))), default=str)


def _sc_1650():
    """The live 16:50Z window (C102, profitable): opening UP 0.52 / DOWN 0.43 (pair 0.95) on UP 0.54/0.55
    (DOWN bid 0.45); UP fills first, DOWN ~13 s later; then the market swings so further cycles complete (live:
    DOWN 0.39 / UP 0.56 and DOWN 0.23 / UP 0.72, each a 0.95 pair)."""
    import math

    def path(t):
        if t < 25:
            return _q("0.54", "0.55")
        return E.mid_book(D("0.55") + D(str(round(0.12 * math.sin((t - 25) / 15.0), 2))))
    return dict(path=path, hooks=[(5, E.fill_open(UP)), (18, E.fill_open(DN))])


def test_1650z_profitable_sequence_still_allowed(tmp_path, monkeypatch):
    res = _run(tmp_path, monkeypatch, _sc_1650(), dict(STATES_ON))
    opens = {o["side"]: o["price"] for o in res["orders"] if o["kind"] == MH.KIND_OPEN and o["sent"]}
    assert opens == {UP: "0.52", DN: "0.43"}, opens
    t_bal = next(s["t"] for s in res["steps"] if D(s["inv"][UP]) == D(s["inv"][DN]) > 0)
    assert t_bal <= 20
    #: nothing same-side before the opening completed; accumulation (new cycles) after it
    assert not [o for o in res["orders"] if o["sent"] and o["kind"] != MH.KIND_OPEN
                and o["t"] is not None and D(str(o["t"])) < D(str(t_bal))]
    assert [o for o in res["orders"] if o["kind"] == MH.KIND_INIT and o["sent"]]
    done = [c for c in res["cycles"] if c["status"] == "COMPLETED"]
    assert len(done) >= 2 and all(D(c["pair_cost_all_in"]) <= D("0.98") for c in done), done   # completion_ceiling
    assert min(D(res["payoff"][UP]), D(res["payoff"][DN])) > 0


def test_recovery_withdraws_the_heavy_remainder_and_keeps_the_light_leg(tmp_path, monkeypatch):
    """Review Q1: UP opening fills 0.25 of 0.50 at t=5, then UP falls through the rest of its bid. OFF: the
    resting UP remainder is kept and fills (UP 0.50). ON: the heavy remainder is withdrawn by exact id (no
    same-side exposure added), the light DOWN opening leg keeps resting for the fallback."""
    pts = [(0, 0.50), (5, 0.50), (6, 0.47), (12, 0.47), (40, 0.30), (300, 0.30)]
    spec = dict(path=E.path_from(pts), hooks=[(5, E.fill_open(UP, D("0.25")))])
    off = E.run(tmp_path / "off", monkeypatch, arm="ON", **spec)
    on = E.run(tmp_path / "on", monkeypatch, arm="ON", extra_env=dict(STATES_ON), **spec)
    assert D(off["inventory"][UP]["qty"]) >= D("0.50")              # remainder filled (+ ladder)
    assert D(on["inventory"][UP]["qty"]) == D("0.25"), on["orders"]
    up_open = [o for o in on["orders"] if o["kind"] == MH.KIND_OPEN and o["side"] == UP][0]
    assert up_open["state"] == "CANCELLED" and up_open["filled"] == "0.25"
    assert any(any(sd == DN for sd, _p in s["open"]) for s in on["steps"] if 10 <= s["t"] < 30)
    assert _same_side_after_open(on) == []


def test_partial_two_sided_opening_recovers_only_the_gap(tmp_path, monkeypatch):
    """Review Q3: UP 0.50 and DOWN 0.30 of the opening filled; the recovery taker (study cap 1.12) buys exactly
    the 0.20 gap, the window balances and moves to ACCUMULATION."""
    pts = [(0, 0.50), (5, 0.50), (6, 0.49), (300, 0.49)]
    spec = dict(path=E.path_from(pts), hooks=[(5, E.fill_open(UP)), (5, E.fill_open(DN, D("0.30")))])
    res = E.run(tmp_path, monkeypatch, arm="ON", extra_env=dict(STATES_ON, **{MH.OPEN_RECOVERY_CAP_ENV: "1.12"}),
                **spec)
    tk = [o for o in res["orders"] if o["post_only"] is False]
    assert tk and all(D(o["qty"]) <= D("0.20") for o in tk), tk
    assert D(sum((D(o["filled"] or 0) for o in tk), D(0))) == D("0.20")
    assert D(res["inventory"][UP]["qty"]) <= D(res["inventory"][DN]["qty"]) + D("0.5")
    t_bal = next((s["t"] for s in res["steps"] if D(s["inv"][UP]) == D(s["inv"][DN]) > 0), None)
    assert t_bal is not None and t_bal <= 15


def _fill_kind(side, kind):
    def fn(sim):
        for oid, i in sim.venue.by_oid.items():
            row = E._row_for(sim, i["client_order_id"])
            if i["side"] == side and row and row.get("mh_kind") == kind \
                    and oid not in sim.venue.full and oid not in sim.venue.retired:
                sim.venue.fill(oid)
    return fn


def _sc_1650_exact():
    """16:50Z (C102), the POSITIVE REFERENCE, on the harness's 5 s wake grid: no valid opening before t=20; the
    opening UP 0.52 / DOWN 0.43 is priced at t=20 on UP 0.54/0.55; UP fills (+0.4 s), DOWN ~13 s later; then
    cycle 2 DOWN 0.39 / UP 0.56 on UP 0.58/0.59 and cycle 3 DOWN 0.23 / UP 0.72 on UP 0.74/0.75, each filled a
    few seconds after it is placed. Every pair 0.95; 1.5 pairs; +0.075 either way."""
    def path(t):
        if t < 20:
            return _q("0.01", "0.99")               # no valid opening price yet
        if t < 35:
            return _q("0.54", "0.55")
        if t < 40:
            return _q("0.58", "0.59")
        return _q("0.74", "0.75")
    return dict(path=path, hooks=[(20.4, E.fill_open(UP)), (33, E.fill_open(DN)),
                                  (36, _fill_kind(DN, MH.KIND_INIT)), (36, _fill_kind(UP, MH.KIND_INIT)),
                                  (41, _fill_kind(DN, MH.KIND_INIT)), (41, _fill_kind(UP, MH.KIND_INIT))])


def test_1650z_positive_reference_exact_sequence(tmp_path, monkeypatch):
    """Mandatory (owner): with the new switches ON the controller reproduces the 16:50Z order sequence and
    inventory: opening 0.52/0.43, then 0.56/0.39, then 0.72/0.23; 1.5 pairs at 0.95; +0.075 either way; and no
    order other than these (no same-side add while the opening was one-legged). (With the switches OFF the
    harness places and withdraws an UP ladder-down add at t=25 while the opening is one-legged, which shifts
    its later cycles by one 5 s wake.)"""
    res = _run(tmp_path, monkeypatch, _sc_1650_exact(), dict(STATES_ON))
    filled = [(o["kind"], o["side"], o["price"]) for o in res["orders"] if D(o["filled"] or 0) > 0]
    assert filled == [(MH.KIND_OPEN, UP, "0.52"), (MH.KIND_OPEN, DN, "0.43"),
                      (MH.KIND_INIT, UP, "0.56"), (MH.KIND_INIT, DN, "0.39"),
                      (MH.KIND_INIT, UP, "0.72"), (MH.KIND_INIT, DN, "0.23")], filled
    sent_before_t50 = [(o["kind"], o["side"], o["price"]) for o in res["orders"]
                       if o["sent"] and o["t"] is not None and D(str(o["t"])) < 45]
    assert sent_before_t50 == filled, sent_before_t50
    assert D(res["inventory"][UP]["qty"]) == D("1.5")
    assert D(res["inventory"][DN]["qty"]) == D("1.5")
    assert D(res["inventory"][UP]["cost"]) + D(res["inventory"][DN]["cost"]) == D("1.425")
    assert D(res["payoff"][UP]) == D(res["payoff"][DN]) == D("0.075")
    done = [c for c in res["cycles"] if c["status"] == "COMPLETED"]
    assert [c["pair_cost_all_in"] for c in done][:3] == ["0.9500"] * 3, done
