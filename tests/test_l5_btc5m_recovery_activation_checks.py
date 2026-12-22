"""OPT-IN RECOVERY: the six confirmations required before any activation.

The capability stays DEFAULT OFF; these tests only pin what it does when
switched on. Each section names the confirmation it proves.

1. Recovery cannot repeatedly lock in losses (campaign guards).
2. Recovery does not unnecessarily prevent later accumulation.
3. Every fill combination of outstanding orders stays within the limits
   (randomized, against an independent oracle).
4. Maker and taker recovery are attributed separately.
5. Expected trading cost and worst-case improvement are recorded
   independently.
6. The pair-cap exemption reaches authorized recovery orders only.
"""
from __future__ import annotations

import ast
import inspect
import json
import random
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as P
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R

from tests.test_l5_btc5m_execution import (          # noqa: E402,F401
    MARKET, T0, armed, clean_env,
)
from tests.test_l5_btc5m_recovery_optin import (     # noqa: E402,F401
    CAPS, CLEAN_CAMPAIGN, FALL, INV, NO_HISTORY, _o, _p, _rig, caps_hold,
    fill_side, maker, maker_then_taker, orders, plan, production,
    recovery_orders, rig, runaway, sent,
)

EPS = D("1e-9")


def hist(**campaign):
    return dict(NO_HISTORY, campaign=dict(CLEAN_CAMPAIGN, **campaign))


def go(rig_, t, bid, shares="50"):
    bk = dict(rig_.book(bid=bid, ask="%.2f" % (float(bid) + 0.01)),
              bid_shares=shares, ask_shares=shares)
    return rig_.ex.step(market=MARKET, book=bk, t_in_window_s=t,
                        p_up="0.50", p_source="TEST")


def partial_episode(rig_):
    """Open UP, run it down, fill every recovery order HALF: one maker and
    one taker recovery result (see test_partial_maker_fill_...)."""
    go(rig_, 2.0, "0.50")
    fill_side(rig_, C.UP)
    t, evals = 7.0, []
    for b in ("0.45", "0.40", "0.35") + ("0.36",) * 16:
        rig_.tick(5)
        evals.append(go(rig_, t, b).get("recovery_eval") or {})
        caps_hold(rig_)
        for o in orders(rig_):
            if o.get("reason") == C.RECOVERY_REASON \
                    and D(o.get("filled", "0") or "0") == 0:
                rig_.venue.fill(o["oid"], qty=(D(str(o["qty"])) / 2)
                                .quantize(D("0.01")))
        t += 5
    return evals


# ============================ 1. NO REPEATED LOCKING-IN OF LOSSES

def test_history_without_a_campaign_record_attempts_nothing():
    h = dict(NO_HISTORY)
    del h["campaign"]
    r = plan(history=h)
    assert r["why"] == "HISTORY_UNREADABLE" and not r["orders"]
    assert r["drop_side"] is None
    for bad in ({"locked_loss_usd": "x"}, {"episodes": -1},
                {"expected_cost_usd": None}):
        assert plan(history=hist(**bad))["why"] == "HISTORY_UNREADABLE"


def test_locked_loss_limit_stops_every_new_recovery_order():
    assert plan(history=hist(locked_loss_usd="0.1999"))["action"] \
        == "PLACE_MAKER"
    r = plan(history=hist(locked_loss_usd="0.20"))
    assert r["why"] == "CAMPAIGN_LOCKED_LOSS_LIMIT"
    assert r["action"] == "NONE" and not r["orders"]
    #: a refusal holds nothing back: the core's orders are untouched
    assert r["drop_side"] is None


def test_locked_loss_limit_still_withdraws_a_working_recovery():
    """The guard stops NEW recovery orders; one already resting is still
    managed and withdrawn at the wait."""
    mine = _o("r1", C.DOWN, "0.69", "0.07", reason=C.RECOVERY_REASON,
              age_s=31.0)
    r = plan(resting=[mine], history=hist(locked_loss_usd="0.50") | {
        "maker_sent": 1, "first_age_s": 31.0})
    assert r["action"] == "CANCEL" and r["why"] == "RECOVERY_WAIT_EXPIRED"
    assert r["orders"] == [{"op": "CANCEL", "id": "r1"}]


def test_expected_cost_limit_stops_the_taker_not_the_maker():
    p = _p(straddle_recovery_mode="MAKER_THEN_TAKER")
    #: a fresh episode: the maker (expected cost <= 0) is still allowed
    assert plan(params=p, history=hist(expected_cost_usd="0.05"))[
        "action"] == "PLACE_MAKER"
    after = hist(expected_cost_usd="0.05") | {"maker_sent": 1,
                                              "first_age_s": 31.0}
    r = plan(params=p, history=after, bid=D("0.30"), ask=D("0.32"))
    assert r["why"] == "CAMPAIGN_EXPECTED_COST_LIMIT" and not r["orders"]
    below = hist(expected_cost_usd="0.0499") | {"maker_sent": 1,
                                                "first_age_s": 31.0}
    assert plan(params=p, history=below, bid=D("0.30"), ask=D("0.32"))[
        "why"] != "CAMPAIGN_EXPECTED_COST_LIMIT"


def _row(market, side, price, qty, filled, *, kind="MAKER", mid="0.30",
         fee="0", made=T0):
    return {"client_order_id": "c-%s-%s-%s" % (market, side, kind),
            "market": market, "side": side, "price": price, "qty": qty,
            "filled_qty": filled,
            "filled_cost": X._s(D(price) * D(filled)),
            "state": X.FILLED if D(filled) > 0 else X.CANCELLED,
            "created_at": made.isoformat(), "reason": C.RECOVERY_REASON,
            "post_only": kind == "MAKER",
            "recovery": {"kind": kind, "mid": mid, "fee_per_share": fee}}


def test_campaign_record_from_the_ledger(rig, maker):
    """Settled at the outcome, unsettled at the hedge losing, rows before
    the campaign's start ignored, expected cost at mid at send."""
    led = rig.ex._ledger
    import datetime as dt
    before = dt.datetime(2026, 11, 11, 11, 0, tzinfo=dt.timezone.utc)
    rows = {
        #: settled, the hedge (DOWN) LOST: leg -0.069
        "a": _row("M-A", C.DOWN, "0.69", "0.10", "0.10", mid="0.695"),
        #: settled, the hedge WON: leg +0.031
        "b": _row("M-B", C.DOWN, "0.69", "0.10", "0.10", mid="0.695"),
        #: taker, unsettled: counted at its worst, -(0.036 + fee 0.0108)
        "c": _row("M-C", C.UP, "0.36", "0.10", "0.10", kind="TAKER",
                  mid="0.355", fee="0.108"),
        #: sent, never filled: an episode, no money
        "d": _row("M-D", C.UP, "0.40", "0.10", "0"),
        #: before this campaign: ignored entirely
        "e": _row("M-E", C.DOWN, "0.90", "0.10", "0.10", made=before),
    }
    for k, v in rows.items():
        led["orders"]["rec-" + k] = v
    led["settled"]["M-A"] = {"up_won": True}
    led["settled"]["M-B"] = {"up_won": False}
    c = rig.ex.recovery_campaign()
    assert c["episodes"] == 4
    net = D("-0.069") + D("0.031") - D("0.036") - D("0.0108")
    assert D(c["locked_loss_usd"]) == -net
    exp_cost = (D("0.069") - D("0.0695")) * 2 \
        + (D("0.036") + D("0.0108") - D("0.0355"))
    assert D(c["expected_cost_usd"]) == exp_cost


def test_campaign_record_unreadable_means_no_history(rig, maker,
                                                     monkeypatch):
    rig.ex._ledger["orders"]["x"] = dict(
        _row("M-A", C.DOWN, "0.69", "0.10", "0.10"), recovery={})
    with pytest.raises(Exception):
        rig.ex.recovery_campaign()
    assert rig.ex.recovery_history(MARKET, T0) is None
    del rig.ex._ledger["orders"]["x"]
    monkeypatch.delenv(P.LOSS_HALT_ENV)
    assert rig.ex.recovery_history(MARKET, T0) is None


def test_exhausted_campaign_runs_exactly_as_off(tmp_path, production,
                                                monkeypatch):
    """End to end: with the campaign's locked-loss limit reached, a
    runaway that would otherwise get a recovery runs EXACTLY as OFF."""
    a = _rig(tmp_path / "off")
    runaway(a, FALL)
    monkeypatch.setenv(X.STRADDLE_RECOVERY_MODE_ENV, "MAKER_THEN_TAKER")
    monkeypatch.setenv(X.RECOVERY_TAKER_ENV, "YES")
    monkeypatch.setenv(X.RECOVERY_PAIR_CAP_EXEMPT_ENV, "YES")
    b = _rig(tmp_path / "on", monkeypatch)
    monkeypatch.setattr(b.ex, "recovery_campaign", lambda: {
        "episodes": 3, "locked_loss_usd": "0.21",
        "expected_cost_usd": "0"})
    rb = runaway(b, FALL)
    assert not recovery_orders(b)
    assert sent(a) == sent(b)
    assert any((r.get("recovery_eval") or {}).get("why")
               == "CAMPAIGN_LOCKED_LOSS_LIMIT" for r in rb)


def test_one_episode_per_window_across_a_fluctuating_path(
        rig, maker_then_taker):
    """Down, up, down again: still one maker and at most one taker in the
    window, so a second deterioration cannot lock in a second loss."""
    path = FALL[:5] + ("0.45", "0.55", "0.50") + FALL[2:12]

    def fill_rec(rig_, r, t):
        for o in orders(rig_):
            if o.get("reason") == C.RECOVERY_REASON:
                rig_.venue.fill(o["oid"])
    runaway(rig, path, on_step=fill_rec)
    rows = recovery_orders(rig)
    assert len([r for r in rows if r["post_only"] is not False]) <= 1
    assert len([r for r in rows if r["post_only"] is False]) <= 1


# ======================== 2. ACCUMULATION IS NOT HELD BACK NEEDLESSLY

@pytest.mark.parametrize("blocker,kw", [
    ("PAIR_CAP", dict(params=_p(straddle_recovery_pair_cap_exempt=False))),
    ("NO_ROOM", dict(caps=dict(CAPS, cap=D("0.05")))),
    ("CAMPAIGN_LOCKED_LOSS_LIMIT",
     dict(history=hist(locked_loss_usd="0.30"))),
])
def test_a_refused_recovery_never_holds_the_side_for_a_pending_cancel(
        blocker, kw):
    """Another order's cancel in flight used to hold the hedge side even
    when no recovery could follow. Now the side is held only when a
    recovery order would actually be placed."""
    pend = _o("p1", C.UP, "0.30", "0.02", cancel_pending=True,
              reason="STRADDLE_LEG")
    r = plan(resting=[pend], **kw)
    assert r["why"].startswith(blocker), r["why"]
    assert r["drop_side"] is None and not r["orders"]
    #: while one that WOULD follow still waits for the cancel
    w = plan(resting=[pend])
    assert w["action"] == "WAIT" and w["why"] == "CANCEL_IN_FLIGHT"


def test_a_cancel_pending_cheaper_leg_is_counted_not_superseded():
    """A cheaper hedge-side leg whose cancel is already in flight can still
    fill: it stays counted (never sized as if withdrawn), and recovery
    waits for it."""
    leg = _o("c1", C.DOWN, "0.46", "0.08", reason="STRADDLE_LEG",
             cancel_pending=True)
    r = plan(resting=[leg])
    assert r["why"] in ("CANCEL_IN_FLIGHT", "NO_ROOM:deficit")
    assert not [o for o in r["orders"] if o.get("op") == "CANCEL"]


def test_the_held_side_is_never_blocked():
    """Recovery only ever withholds the HEDGE side's places, and only for
    its own episode: a core place on the held side always survives."""
    core = C._place(C.UP, D("0.29"), D("0.05"), "STRADDLE_LEG")
    r = plan(want=[core])
    assert r["action"] == "PLACE_MAKER" and r["drop_side"] == C.DOWN


# ============ 3. EVERY FILL COMBINATION STAYS WITHIN THE LIMITS (random)

def _r2(rng, a, b):
    return D(str(round(rng.uniform(a, b), 2)))


def _state(rng):
    qu, qd = _r2(rng, 0, 0.4), _r2(rng, 0, 0.4)
    if qu == qd:
        qu += D("0.10")
    inv = {C.UP: (qu, (qu * _r2(rng, 0.2, 0.8)).quantize(D("0.0001"))),
           C.DOWN: (qd, (qd * _r2(rng, 0.2, 0.8)).quantize(D("0.0001")))}
    bid = _r2(rng, 0.05, 0.93)
    resting = [_o("o%d" % i, rng.choice(C.SIDES), str(_r2(rng, 0.05, 0.9)),
                  str(_r2(rng, 0.01, 0.15)),
                  reason=rng.choice(["STRADDLE_LEG"] * 3
                                    + ["STRADDLE_COMPLETION"]),
                  cancel_pending=rng.random() < 0.15,
                  age_s=rng.uniform(0, 60))
               for i in range(rng.randint(0, 4))]
    want = [C._place(rng.choice(C.SIDES), _r2(rng, 0.05, 0.9),
                     _r2(rng, 0.01, 0.10), "STRADDLE_LEG")
            for _ in range(rng.randint(0, 2))]
    mode = rng.choice([C.RECOVERY_MAKER, C.RECOVERY_MAKER_THEN_TAKER])
    sent_maker = rng.random() < (0.7 if mode == C.RECOVERY_MAKER_THEN_TAKER
                                 else 0.3)
    h = hist(locked_loss_usd=str(rng.choice([D(0)] * 5 + [D("0.25")])),
             expected_cost_usd=str(rng.choice([D(0), D(0), D("0.06")])))
    if sent_maker:
        h.update(maker_sent=1, first_age_s=rng.uniform(0, 60),
                 filled_usd=str(_r2(rng, 0, 0.08)))
    params = _p(straddle_recovery_mode=mode,
                straddle_recovery_pair_cap_exempt=rng.random() < 0.8)
    shares = str(rng.choice([D("0"), _r2(rng, 0.0, 0.3), D("50")]))
    return dict(inv=inv, resting=resting, want=want, bid=bid,
                ask=bid + D("0.01"), t=rng.uniform(0, 300), params=params,
                history=h, book={"bid_shares": shares, "ask_shares": shares})


def _outcomes(inv, fills):
    q = {C.UP: inv[C.UP][0], C.DOWN: inv[C.DOWN][0]}
    c = inv[C.UP][1] + inv[C.DOWN][1]
    for s, px, qq in fills:
        q[s] += qq
        c += px * qq
    return q, c


def _check_place(st, r):
    inv, (o,) = st["inv"], r["orders"]
    hs, px, q = o["side"], o["price"], o["qty"]
    hv = C.DOWN if hs == C.UP else C.UP
    k = px + D(r["fee_per_share"])
    #: everything else that can still fill: every resting order (whatever
    #: its state), and this step's places the caller keeps (off `hs`)
    cf = [(x["side"], x["price"], x["qty"]) for x in st["resting"]]
    cf += [(w["side"], w["price"], w["qty"]) for w in st["want"]
           if w["side"] != hs]
    worst_with = worst_without = None
    for mask in range(1 << len(cf)):
        sub = [c for j, c in enumerate(cf) if mask >> j & 1]
        q0, c0 = _outcomes(inv, sub)
        loss0 = c0 - min(q0.values())
        worst_without = loss0 if worst_without is None \
            else max(worst_without, loss0)
        for f in (D("0.5"), D("1")):
            q1, c1 = _outcomes(inv, sub + [(hs, k, q * f)])
            loss1 = c1 - min(q1.values())
            worst_with = loss1 if worst_with is None \
                else max(worst_with, loss1)
            #: never past flat, so imbalance only ever shrinks
            assert abs(q1[C.UP] - q1[C.DOWN]) \
                <= abs(q0[C.UP] - q0[C.DOWN]) + EPS
            assert q1[hs] <= q1[hv] + EPS
    assert worst_with <= max(CAPS["wl_cap"], worst_without) + EPS
    committed = inv[hs][1] + sum((x["price"] * x["qty"]
                                  for x in st["resting"] if x["side"] == hs),
                                 D(0))
    assert committed + px * q <= CAPS["side_cap"] + EPS
    exposure = inv[C.UP][1] + inv[C.DOWN][1] \
        + sum((x["price"] * x["qty"] for x in st["resting"]), D(0)) \
        + sum((w["price"] * w["qty"] for w in st["want"]
               if w["side"] != hs), D(0))
    assert exposure + px * q <= CAPS["cap"] + EPS
    assert px * q <= D("0.10") - D(st["history"]["filled_usd"]) + EPS
    if r["action"] == "PLACE_TAKER":
        assert q <= D(st["book"]["ask_shares"]) * D("0.75") + EPS
        assert D(st["history"]["campaign"]["expected_cost_usd"]) < D("0.05")
    assert D(st["history"]["campaign"]["locked_loss_usd"]) < D("0.20")
    if not st["params"].straddle_recovery_pair_cap_exempt \
            and inv[hv][0] > 0:
        assert k <= D("0.96") - inv[hv][1] / inv[hv][0] + EPS
    assert D(r["d_worst"]) > 0


def test_random_states_every_fill_combination_within_limits():
    rng = random.Random(20261205)
    seen = {}
    for _ in range(8000):
        st = _state(rng)
        r = C.recovery_plan(caps=CAPS, **st)
        seen[r["action"]] = seen.get(r["action"], 0) + 1
        hs = r.get("hedge_side")
        if r["action"] == "NONE":
            #: a recovery that does not act holds nothing back
            assert r["drop_side"] is None and not r["orders"], r["why"]
        else:
            assert r["drop_side"] in (hs, None) or r["action"] in (
                "WORKING", "WAIT", "CANCEL")
        if r["action"].startswith("PLACE_"):
            _check_place(st, r)
        else:
            assert all(o["op"] == "CANCEL" for o in r["orders"])
    #: the generator really exercises both kinds of placement
    assert seen.get("PLACE_MAKER", 0) >= 100, seen
    assert seen.get("PLACE_TAKER", 0) >= 20, seen


@pytest.mark.parametrize("seed", range(12))
def test_random_paths_and_random_fills_end_to_end(rig, maker_then_taker,
                                                  seed):
    """Random walks with random full and partial fills of EVERY working
    order, recovery orders included, through the real executor: the caps
    hold after every step and the episode limit holds."""
    rng = random.Random(seed)
    go(rig, 2.0, "0.50")
    fill_side(rig, rng.choice(C.SIDES))
    b, t = 0.50, 7.0
    for _ in range(40):
        rig.tick(5)
        b = min(0.93, max(0.07, b + rng.choice([-0.05, -0.03, -0.01, 0,
                                                0.01, 0.03, 0.05])))
        go(rig, t, "%.2f" % b, shares=str(rng.choice([5, 50, 0.04])))
        caps_hold(rig)
        for o in orders(rig):
            if D(o.get("filled", "0") or "0") != 0:
                continue
            u = rng.random()
            if u < 0.15:
                rig.venue.fill(o["oid"])
            elif u < 0.30:
                rig.venue.fill(o["oid"], qty=max(D("0.01"), (D(str(
                    o["qty"])) / 2).quantize(D("0.01"))))
        t += 6
        if t >= 300:
            break
    rows = recovery_orders(rig)
    assert len([r for r in rows if r["post_only"] is not False]) <= 1
    assert len([r for r in rows if r["post_only"] is False]) <= 1
    caps_hold(rig)


# ========= 4 + 5. MAKER / TAKER ATTRIBUTION; COST vs WORST-CASE, APART

def test_recovery_switch_without_envelope_does_not_grant_a_cross(
        rig, maker_then_taker, monkeypatch):
    monkeypatch.delenv(X.PMODE.ENVELOPE_ENV, raising=False)
    partial_episode(rig)
    assert not [o for o in rig.venue.sent if o.get("post_only") is False]
    veto, = [r for r in recovery_orders(rig) if r["post_only"] is False]
    assert veto["presend_abort"]["why"] == "TAKER_GRANT_EXPIRED"
    assert veto["state"] == X.CANCELLED and not veto.get("venue_order_id")
    assert D(veto["filled_qty"]) == 0


def test_maker_only_envelope_still_blocks_a_recovery_cross(
        rig, maker_then_taker, monkeypatch):
    import os
    env = X.PMODE.ENVELOPE_ENV
    doc = json.loads(os.environ[env])
    monkeypatch.setenv(env, json.dumps(dict(doc, taker_allowed=False)))
    partial_episode(rig)
    assert any(r["post_only"] for r in recovery_orders(rig))
    assert not [o for o in rig.venue.sent if o.get("post_only") is False]
    assert not [r for r in recovery_orders(rig) if r["post_only"] is False]


def test_maker_and_taker_are_attributed_separately(rig, maker_then_taker):
    partial_episode(rig)
    rows = recovery_orders(rig)
    kinds = sorted(r["recovery"]["kind"] for r in rows)
    assert kinds == ["MAKER", "TAKER"]
    for r in rows:
        m = r["recovery"]
        for k in ("class", "mid", "fee_per_share", "d_ev_mid", "d_worst",
                  "worst_before", "worst_after", "qty", "price"):
            assert k in m, k
    a = rig.ex.recovery_attribution(MARKET, up_won=True)
    mk, tk = a["MAKER"], a["TAKER"]
    assert len(mk["orders"]) == 1 and len(tk["orders"]) == 1
    assert mk["orders"][0]["class"] == C.EV_ACCRETIVE
    assert tk["orders"][0]["class"] == C.LOSS_REDUCTION
    assert D(mk["recorded_fee_usd"]) == 0 and D(tk["recorded_fee_usd"]) > 0
    #: maker recovery never pays to trade; taker recovery does
    assert D(mk["expected_cost_at_mid_usd"]) <= 0
    assert D(tk["expected_cost_at_mid_usd"]) > 0
    #: the hedge was DOWN; UP won, so each leg settles at minus its cost
    for row in (mk, tk):
        assert D(row["settled_leg_usd"]) == -(D(row["filled_cost_usd"])
                                              + D(row["recorded_fee_usd"]))
    #: unknown outcome: no settled figure is invented
    assert rig.ex.recovery_attribution(MARKET)["MAKER"][
        "settled_leg_usd"] is None


def test_session_report_block_adds_each_kinds_venue_fees(rig,
                                                         maker_then_taker):
    partial_episode(rig)
    ids = {r["recovery"]["kind"]: r["client_order_id"]
           for r in recovery_orders(rig)}
    fees = {"complete": True, "per_order": {ids["TAKER"]: "0.0030"}}
    blk = R._recovery_block(rig.ex, MARKET, {"up_won": False}, fees)
    rk = blk["recovery_by_kind"]
    assert D(rk["TAKER"]["venue_fees_usd"]) == D("0.0030")
    assert D(rk["MAKER"]["venue_fees_usd"]) == 0
    tk = rk["TAKER"]
    assert D(tk["settled_leg_net_venue_fees_usd"]) == D(
        tk["settled_leg_usd"]) + D(tk["recorded_fee_usd"]) - D("0.0030")
    #: incomplete fees: no net figure
    blk2 = R._recovery_block(rig.ex, MARKET, {"up_won": False},
                             dict(fees, complete=False))
    assert blk2["recovery_by_kind"]["TAKER"][
        "settled_leg_net_venue_fees_usd"] is None


def test_off_ledger_and_report_carry_no_recovery_fields(rig, production):
    runaway(rig, FALL)
    assert all("recovery" not in r
               for r in rig.ex._ledger["orders"].values())
    assert rig.ex.recovery_attribution(MARKET) == {}
    assert R._recovery_block(rig.ex, MARKET, {"up_won": True},
                             {"complete": True, "per_order": {}}) == {}


def test_expected_cost_and_worst_case_are_independent_fields():
    """At the SAME state, a maker and a taker recovery both raise the worst
    case, while their expected cost at mid has opposite sign. Each figure
    is computed from its own definition, not from the other:
    d_ev_mid = q x (mid - price - fee) and d_worst = worst_after -
    worst_before."""
    p = _p(straddle_recovery_mode="MAKER_THEN_TAKER")
    after = dict(NO_HISTORY, maker_sent=1, first_age_s=31.0)
    bid, ask = D("0.38"), D("0.39")
    mk = plan(params=p, bid=bid, ask=ask)
    tk = plan(params=p, history=after, bid=bid, ask=ask)
    assert mk["action"] == "PLACE_MAKER" and tk["action"] == "PLACE_TAKER"
    assert D(mk["d_worst"]) > 0 and D(tk["d_worst"]) > 0
    assert D(mk["d_ev_mid"]) >= 0 > D(tk["d_ev_mid"])
    mid_down = 1 - (bid + ask) / 2
    for r in (mk, tk):
        q = r["orders"][0]["qty"]
        k = D(r["price"]) + D(r["fee_per_share"])
        assert D(r["d_ev_mid"]) == q * (mid_down - k)
        assert D(r["d_worst"]) == D(r["worst_after"]) - D(r["worst_before"])
        meta = r["orders"][0]["recovery"]
        assert (meta["d_ev_mid"], meta["d_worst"], meta["mid"]) == (
            r["d_ev_mid"], r["d_worst"], str(mid_down))


# ================ 6. THE PAIR-CAP EXEMPTION REACHES RECOVERY ONLY

def test_exemption_is_read_only_inside_recovery_plan():
    """Structural: the exemption flag is read in exactly one function."""
    tree = ast.parse(inspect.getsource(C))
    readers = set()
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef):
            for n in ast.walk(fn):
                if isinstance(n, ast.Attribute) \
                        and n.attr == "straddle_recovery_pair_cap_exempt":
                    readers.add(fn.name)
    assert readers == {"recovery_plan"}, readers
    src = inspect.getsource(X)
    assert src.count("recovery_pair_cap_exempt()") <= 2


def test_exemption_never_admits_a_core_order(tmp_path, production,
                                             monkeypatch):
    """Twin every decision: the same inputs with the exemption unset.
    Every non-recovery PLACE under the exemption is also a PLACE without
    it, so the exemption never lets an ordinary order past the pair cap."""
    real = C.decide
    n = {"steps": 0}

    def core(d):
        return sorted((o["side"], str(o["price"]), str(o["qty"]),
                       o.get("reason")) for o in d.get("orders") or []
                      if o.get("op") == "PLACE"
                      and o.get("reason") != C.RECOVERY_REASON)

    def twin(**kw):
        on = real(**kw)
        if kw["params"].straddle_recovery_pair_cap_exempt:
            n["steps"] += 1
            off = real(**dict(kw, params=C._dc_replace(
                kw["params"], straddle_recovery_pair_cap_exempt=False)))
            extra = [o for o in core(on) if o not in core(off)]
            assert not extra, extra
        return on
    monkeypatch.setattr(C, "decide", twin)
    monkeypatch.setenv(X.STRADDLE_RECOVERY_MODE_ENV, "MAKER_THEN_TAKER")
    monkeypatch.setenv(X.RECOVERY_TAKER_ENV, "YES")
    monkeypatch.setenv(X.RECOVERY_PAIR_CAP_EXEMPT_ENV, "YES")
    for i, path in enumerate((FALL, FALL[:6] + ("0.50", "0.60", "0.70"),
                              ("0.55", "0.60", "0.40", "0.30", "0.45"))):
        r = _rig(tmp_path / str(i), monkeypatch if i else None)
        runaway(r, path)
    assert n["steps"] >= 20


def test_exemption_without_a_mode_changes_nothing(tmp_path, production,
                                                  monkeypatch):
    a = _rig(tmp_path / "off")
    ra = runaway(a, FALL)
    monkeypatch.setenv(X.RECOVERY_PAIR_CAP_EXEMPT_ENV, "YES")
    monkeypatch.setenv(X.RECOVERY_TAKER_ENV, "YES")
    b = _rig(tmp_path / "exempt-only", monkeypatch)
    rb = runaway(b, FALL)
    assert sent(a) == sent(b)
    assert [r.get("why") for r in ra] == [r.get("why") for r in rb]
    assert all("recovery_eval" not in r for r in rb)
