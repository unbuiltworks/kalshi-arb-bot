"""TAKER OPENING PAIR (L5_BTC5M_TAKER_OPEN=YES + L5_BTC5M_TAKER_OPEN_PARAMS; default OFF): maker/taker hybrid Win-Win.

Production runner + controller + executor + Win-Win PAIR (C6 integrated, C7 PAIR replenishment) against the fix2
simulated venue, armed from a package generated with --taker-open-pair-cap / --taker-open-max-loss-usd. The venue
fills a crossing (non-post-only) BUY on submit when its limit reaches the offer (fully unless a test says
otherwise); maker bids fill when the scripted book trades through them. Offline; mechanism only, not venue
evidence."""
from __future__ import annotations

import datetime as dt
import functools
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_taker_open as TO
from src import l5_btc5m_winwin_seed as WW
from src import l5_persistent_mode as PMODE
from tests import test_l5_btc5m_open_pair_or_skip as OPS
from tests import test_l5_btc5m_size_ab_integration as S
from tests import test_l5_btc5m_winwin_live_fix2 as F

UP, DN = "UP", "DOWN"
C7_PAIR = json.dumps({"replenish": "PAIR"})
_ORIG_BUILD = F.PKG.build


def flat(t):
    return {"bid": D("0.49"), "ask": D("0.51"), "age_s": 0.1}


def wide(t):
    """3-tick spread: asks 0.52 + 0.52 = 1.04 > cap 1.02."""
    return {"bid": D("0.48"), "ask": D("0.52"), "age_s": 0.1}


class Taker:
    """Crossing-order fill policy of the simulated venue: per side, the quantity filled at once on submit
    (None = all), or 'never'. Records submit order."""

    def __init__(self, sim, fills=None):
        self.sim, self.fills, self.log = sim, dict(fills or {}), []
        orig = sim.venue.submit

        def submit(intent):
            self.log.append(("post", intent["side"], intent.get("post_only"), intent.get("reason")))
            ack = orig(intent)
            if intent.get("post_only") is False:
                pol = self.fills.get(intent["side"])
                if isinstance(pol, list):
                    pol = pol.pop(0) if pol else None
                if pol != "never":
                    sim.venue.fill(ack["order_id"], None if pol is None else D(str(pol)))
            return ack
        sim.venue.submit = submit


def _sim(tmp_path, mp, *, path=flat, on=True, cap="1.02", loss="0.10", h2=False, params=None, c7=True,
         prevalidate=True, fills=None):
    for k, v in OPS.LIVE.items():
        mp.setenv(k, v)
    mp.setenv(X.OPEN_PAIR_OR_SKIP_ENV, "ON")
    if prevalidate:
        mp.setenv(X.OPEN_PAIR_PREVALIDATE_ENV, "ON")
    if c7:
        mp.setenv("L5_BTC5M_C7_PARAMS", C7_PAIR)
        mp.setenv("L5_BTC5M_C6_INTEGRATED_PARAMS", json.dumps({"rest_scoring": "ON"}))
    if on:
        mp.setattr(F.PKG, "build", functools.partial(_ORIG_BUILD, taker_open_pair_cap=cap,
                                                     taker_open_max_loss_usd=loss, taker_open_h2=h2))
    sim = S._sim(tmp_path, mp, path, size_on=False)
    if params is not None:
        mp.setenv(TO.PARAMS_ENV, params)
    sim.taker = Taker(sim, fills)
    #: the worst case of every state the executor leaves behind stays inside the window limits
    sim.worst = []
    real = sim.ex.step

    def step(**kw):
        rep = real(**kw)
        st = sim.ex._profit_lock_state(F.M0)
        if st.get("ok"):
            sim.worst.append(WW.subset_risk(st["qty"], st["cost"], st["pending"], sim.ex._winwin_limits()))
        return rep
    sim.ex.step = step
    return sim


def taker_sent(sim):
    return [s for s in sim.venue.sent if s.get("post_only") is False]


def to_traces(sim):
    return [s.get("taker_open") for s in sim.steps() if s.get("taker_open")]


def to_lines(sim):
    return [e for e in sim.session.events if e["kind"] == "L5_BTC5M_TAKER_OPEN"]


def assert_bounded(sim):
    assert sim.worst and all(r["ok"] for r in sim.worst), [r for r in sim.worst if not r["ok"]][:1]


# ------------------------------------------------------------------ params (pure)

def test_flag_and_params_parsing():
    ok = json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.05"})
    assert TO.config({}) is None
    assert TO.config({TO.ENV: "yes", TO.PARAMS_ENV: ok}) is None          # only exact YES
    assert TO.config({TO.ENV: "ON", TO.PARAMS_ENV: ok}) is None
    c = TO.config({TO.ENV: "YES", TO.PARAMS_ENV: ok})
    assert c["pair_cap"] == D("1.02") and c["deadline_s"] == 20 and c["retries"] == 2
    assert c["max_qty"] == D("0.50") and c["h2_completion"] is False
    for bad in ("", "x", "[]", json.dumps({"pair_cap": "1.02"}),
                json.dumps({"pair_cap": "1.07", "max_open_loss_usd": "0.05"}),
                json.dumps({"pair_cap": "0.89", "max_open_loss_usd": "0.05"}),
                json.dumps({"pair_cap": "1.015", "max_open_loss_usd": "0.05"}),
                json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.11"}),
                json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0"}),
                json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.05", "deadline_s": 61}),
                json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.05", "retries": 4}),
                json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.05", "retries": True}),
                json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.05", "max_qty": "3"}),
                json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.05", "h2_completion": "yes"}),
                json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.05", "other": 1})):
        assert TO.config({TO.ENV: "YES", TO.PARAMS_ENV: bad}) == TO.INVALID, bad


def _risk_ok(legs):
    return True, None


def _plan(book, **kw):
    cfg = dict(TO.config({TO.ENV: "YES", TO.PARAMS_ENV: json.dumps(
        {"pair_cap": kw.pop("cap", "1.02"), "max_open_loss_usd": kw.pop("loss", "0.10")})}))
    return TO.plan_pair(book=book, cfg=cfg, room_usd=kw.pop("room", D("0.50")), coef=D("0.11"),
                        slip_ticks=kw.pop("slip", 1), haircut=D("0.25"), min_qty=D("0.01"),
                        risk_ok=kw.pop("risk_ok", _risk_ok))


BOOK = {"bid": "0.49", "ask": "0.51", "bid_shares": "1000", "ask_shares": "1000", "age_s": 0.1}


def test_cost_check_refusals():
    p = _plan(BOOK)
    assert p["ok"] and D(p["qty"]) == D("0.50")
    assert D(p["limits"][UP]) + D(p["limits"][DN]) <= D("1.02")
    assert D(p["projected_loss_usd"]) <= D("0.10")
    # sum of asks > cap
    assert _plan(dict(BOOK, bid="0.48", ask="0.52"))["why"] == "PAIR_ABOVE_CAP"
    # loss > max: fees round UP to the cent per leg, so a 0.01 max loss cannot carry even one lot
    assert _plan(BOOK, loss="0.01")["why"] == "LOSS_ABOVE_MAX"
    p = _plan(BOOK, loss="0.03")                                             # qty reduced until it fits
    assert p["ok"] and D(p["projected_loss_usd"]) <= D("0.03") and D(p["qty"]) == D("0.36")
    # loss > room
    p = _plan(BOOK, room=D("0.001"))
    assert not p["ok"] and p["why"] in ("LOSS_ABOVE_ROOM",)
    # insufficient haircut depth: 1 share displayed -> 0.25 believed; 0.50 cannot clear, qty is reduced
    p = _plan(dict(BOOK, ask_shares="1", bid_shares="1"))
    assert p["ok"] and D(p["qty"]) == D("0.25")
    assert _plan(dict(BOOK, ask_shares="0", bid_shares="0"))["why"] == "INSUFFICIENT_HAIRCUT_DEPTH"
    # window risk refusal at every qty
    assert _plan(BOOK, risk_ok=lambda legs: (False, "X"))["why"] == "WINDOW_RISK"


def test_depth_walk_prices_the_walked_level_not_the_top():
    book = dict(BOOK, ask_rungs={UP: [["0.51", "0.4"], ["0.52", "4"]], DN: [["0.50", "4"]]})
    p = _plan(book, slip=0)
    # 0.4 displayed at 0.51 is 0.1 believed: 0.50 shares walk to 0.52, and the limit is the WALKED level
    assert p["ok"] and D(p["qty"]) == D("0.50")
    assert p["limits"] == {UP: "0.52", DN: "0.50"}
    # deeper levels whose walked sum exceeds the cap: the quantity is reduced to what the touch carries
    book = dict(BOOK, ask_rungs={UP: [["0.51", "0.4"], ["0.52", "4"]], DN: [["0.50", "0.4"], ["0.51", "4"]]})
    p = _plan(book, slip=0)
    assert p["ok"] and D(p["qty"]) == D("0.10") and p["limits"] == {UP: "0.51", DN: "0.50"}


def test_ladder_attached_only_for_the_same_book():
    depth = {"bid_levels": [["0.49", "1"], ["0.48", "5"]], "ask_levels": [["0.51", "1"], ["0.52", "5"]]}
    b = TO.with_ladder({"bid": D("0.49"), "ask": D("0.51")}, depth)
    assert b["ask_rungs"][UP][0] == ["0.51", "1"] and b["ask_rungs"][DN][0] == ["0.51", "1"]
    assert "ask_rungs" not in TO.with_ladder({"bid": D("0.48"), "ask": D("0.51")}, depth)


def test_fee_coefficient_is_conservative():
    assert TO.fee_coef({}) == D("0.11")
    assert TO.fee_coef({"fee_coefficient": "0.095"}) == D("0.11")
    assert TO.fee_coef({"fee_coefficient": "0.12"}) == D("0.12")
    assert TO.fee_coef({}, D("0.15")) == D("0.15")
    assert TO.leg_fee(D("0.51"), D("0.5"), D("0.11")) == D("0.02")          # 0.0137 rounded UP to the cent


# ------------------------------------------------------------------ gates (pure)

def test_order_fault_and_may_submit_admit_only_the_opening():
    taker = {"post_only": False, "intent": "BUY", "side": UP, "price": "0.51", "qty": "0.5"}
    assert X.Btc5mExecutor._order_fault(dict(taker, reason="WINWIN_SEED")) == "TAKER_NEVER_SENT"
    assert X.Btc5mExecutor._order_fault(dict(taker, reason=TO.REASON)) == "TAKER_NEVER_SENT"
    kw = dict(market="m", strategy="ACCUMULATE", post_only=False, notional_usd="0.1", market_exposure_usd="0",
              aggregate_exposure_usd="0", day_realized_usd="0", now=dt.datetime(2026, 12, 14, tzinfo=dt.timezone.utc))
    # the reason allowlist (only checked when a reason is given, after taker_allowed)
    assert set(PMODE.CROSSING_REASONS) == {"STRADDLE_COMPLETION", "STRADDLE_RECOVERY", TO.REASON,
                                           "TAKER_OPEN_COMPLETE", "TAKER_CYCLE_COMPLETE"}


# ------------------------------------------------------------------ end to end

def test_flags_off_send_exactly_what_the_release_candidate_sends(tmp_path, monkeypatch):
    out = []
    for i, setup in enumerate(("off", "yes_lower")):
        with monkeypatch.context() as mp:
            sim = _sim(tmp_path / str(i), mp, on=False)
            if setup == "yes_lower":
                mp.setenv(TO.ENV, "yes")                                  # not exact YES: OFF
                mp.setenv(TO.PARAMS_ENV, json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.10"}))
            # Only the first two submissions within ONE simultaneous opening
            # may trade places. Observe the real dispatch and compare every
            # later submission in its original order.
            dispatch = X.simul_send
            opening = []

            def observe(sends):
                if opening or sim.venue.sent:
                    return dispatch(sends)
                assert len(sends) == 2 and sim.clock() == F.T0.timestamp()
                result = dispatch(sends)
                assert len(sim.venue.sent) == 2
                opening.extend(sim.venue.sent)
                return result

            mp.setattr(X, "simul_send", observe)
            sim.session.run()
            assert not taker_sent(sim)
            assert not to_traces(sim) and not to_lines(sim)
            assert {s["side"] for s in opening} == {UP, DN}
            assert all(s["post_only"] is True and s["mode"] == "MAKER"
                       and s["reason"] == WW.REASON and s["market"] == F.M0
                       for s in opening)
            ordered = sorted(opening, key=lambda s: s["side"]) + sim.venue.sent[2:]
            out.append([{k: v for k, v in s.items() if k != "client_order_id"} for s in ordered])
    assert out[0] == out[1] and len(out[0]) >= 2


def test_both_legs_filled_balanced_then_maker_rests_on_both_sides(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch)
    sim.session.run()
    tk = taker_sent(sim)
    assert [s["reason"] for s in tk[:2]] == [TO.REASON, TO.REASON]
    assert sorted(s["side"] for s in tk[:2]) == [DN, UP]
    assert D(str(tk[0]["price"])) + D(str(tk[1]["price"])) <= D("1.02")
    assert all(s["mode"] == "TAKER" for s in tk[:2])
    # both legs POSTed before anything else, and no third taker order: BOTH needs no retry
    assert sim.taker.log[0][2] is False and sim.taker.log[1][2] is False
    assert len(tk) == 2
    first = to_lines(sim)[0]
    assert first["outcome"] == TO.BOTH and first["attempt"]["time_to_both_filled_s"] is not None
    assert first["fee_coef"] == "0.11"
    inv = sim.ex.inventory(F.M0)
    # the maker layer rests on BOTH sides immediately after (C7 PAIR at both bids, same or next step)
    mk = [s for s in sim.venue.sent if s.get("post_only") is True]
    assert {s["side"] for s in mk} == {UP, DN}
    first_maker_idx = sim.venue.sent.index(mk[0])
    assert first_maker_idx == 2
    assert D(str(inv[UP]["qty"])) >= D("0.5") and D(str(inv[DN]["qty"])) >= D("0.5")
    assert_bounded(sim)


def test_unfilled_remainder_is_cancelled_by_exact_id(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, fills={UP: "0.30", DN: "0.30"})
    sim.session.run()
    tk = taker_sent(sim)
    oids = ["v%d" % (sim.venue.sent.index(s) + 1) for s in tk[:2]]
    cancelled = [c[0] for c in sim.venue.cancelled]
    assert all(o in cancelled for o in oids)                         # exact venue ids
    for o in oids:
        assert D(sim.venue.cum[o]) == D("0.30")
    line = to_lines(sim)[0]
    assert line["outcome"] == "BOTH_PARTIAL"                         # balanced 0.30 / 0.30, remainder withdrawn
    legs = line["attempt"]["legs"]
    assert all(v.get("remainder_cancel") == "CONFIRMED_TERMINAL" for v in legs.values())
    # nothing non-post-only is ever left resting
    for oid, intent in sim.venue.by_oid.items():
        if intent.get("post_only") is False:
            assert oid in sim.venue.full or oid in sim.venue.retired
    assert_bounded(sim)


def test_asymmetric_fill_light_retry_within_cap_of_actual_heavy_fill(tmp_path, monkeypatch):
    # UP fills fully, DOWN not at all on the first attempt; the retry fills
    sim = _sim(tmp_path, monkeypatch, fills={DN: ["never", None]})
    sim.session.run()
    tk = taker_sent(sim)
    assert len(tk) == 3
    retry = tk[2]
    assert retry["side"] == DN and retry["reason"] == TO.REASON
    up_avg = D(str(tk[0]["price"])) if tk[0]["side"] == UP else D(str(tk[1]["price"]))
    assert D(str(retry["price"])) <= D("1.02") - up_avg
    assert D(str(retry["qty"])) == D(str(tk[0]["qty"]))               # exactly the gap, no duplicate
    lines = to_lines(sim)
    assert lines[0]["outcome"] == TO.ASYM and lines[1]["outcome"] == "LIGHT_FILLED"
    inv = sim.ex.inventory(F.M0)
    assert abs(inv[UP]["qty"] - inv[DN]["qty"]) < D("0.01") or any(
        s.get("post_only") is True for s in sim.venue.sent)
    assert_bounded(sim)


def test_asymmetric_fill_retry_refused_by_cap_hands_over_to_maker(tmp_path, monkeypatch):
    # after the opening, DOWN's offer moves above pair_cap - UP avg: no taker retry, maker completion instead
    def moving(t):
        return flat(t) if t < 2 else {"bid": D("0.46"), "ask": D("0.48"), "age_s": 0.1}
    sim = _sim(tmp_path, monkeypatch, path=moving, fills={DN: ["never"]})
    sim.session.run()
    tk = taker_sent(sim)
    assert len(tk) == 2                                               # no retry sent
    outs = [t["outcome"] for t in to_traces(sim)]
    assert any(o.startswith("HANDED_OVER:LIGHT_ABOVE_CAP") for o in outs), outs
    mk = [s for s in sim.venue.sent if s.get("post_only") is True]
    assert mk and mk[0]["side"] == DN                                # the maker completes the light side
    ids = [s["client_order_id"] for s in sim.venue.sent]
    assert len(ids) == len(set(ids))
    assert_bounded(sim)


def test_uncertain_post_keeps_reservation_and_is_never_duplicated(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch)
    k = {"n": 0}

    def before(intent):
        if intent.get("reason") == TO.REASON:
            k["n"] += 1
            if k["n"] == 2:
                raise ConnectionError("ack lost")
    sim.venue.before_submit = before
    sim.session.run()
    rows = [r for r in sim.ex._ledger["orders"].values() if r.get("reason") == TO.REASON]
    unc = [r for r in rows if r.get("state") == X.UNCERTAIN]
    assert len(unc) == 1                                              # never released, never re-sent
    assert len([r for r in rows if r.get("side") == unc[0]["side"]]) == 1
    ids = [s["client_order_id"] for s in sim.venue.sent]
    assert len(ids) == len(set(ids))
    assert len(taker_sent(sim)) == 1


def test_both_legs_prevalidated_before_any_post_and_sent_concurrently(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch)
    order = []
    real_place = X.Btc5mExecutor._place

    def place(self, market, op, now, report, **kw):
        if op.get("reason") == TO.REASON:
            order.append(("place", op["side"], "defer" in kw and kw["defer"] is not None))
        return real_place(self, market, op, now, report, **kw)
    monkeypatch.setattr(X.Btc5mExecutor, "_place", place)
    calls = []
    real_simul = X.simul_send

    def simul(sends):
        calls.append(len(sends))
        order.append(("simul_send", len(sends)))
        return real_simul(sends)
    monkeypatch.setattr(X, "simul_send", simul)
    sim.session.run()
    assert order[:3] == [("place", UP, True), ("place", DN, True), ("simul_send", 2)]


def test_second_leg_not_admitted_sends_neither(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch)
    real = X.Btc5mExecutor._place
    n = {"k": 0}

    def place(self, market, op, now, report, **kw):
        if op.get("reason") == TO.REASON:
            n["k"] += 1
            if n["k"] == 2:
                report["refused"].append({"order": dict(op), "reason": "TEST_LEG_REFUSED"})
                return None
        return real(self, market, op, now, report, **kw)
    monkeypatch.setattr(X.Btc5mExecutor, "_place", place)
    sim.session.run()
    rows = sim.ex._ledger["orders"]
    unsent = [c for c, r in rows.items() if r.get("reason") == TO.REASON and r.get("presend_abort")]
    assert unsent and not (set(unsent) & {s["client_order_id"] for s in sim.venue.sent})
    first = to_traces(sim)[0]
    assert first["outcome"] == "REFUSED:LEG_NOT_ADMITTED:TEST_LEG_REFUSED"


@pytest.mark.parametrize("case", ["params_invalid", "no_envelope_grant"])
def test_readiness_blocks_the_window_start_when_misconfigured(tmp_path, monkeypatch, case):
    """D: at the window start the runner's readiness check refuses READY -- the transport is never armed."""
    sim = _sim(tmp_path, monkeypatch, **({"params": "{bad"} if case == "params_invalid" else {"on": False}))
    if case == "no_envelope_grant":
        monkeypatch.setenv(TO.ENV, "YES")
        monkeypatch.setenv(TO.PARAMS_ENV, json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.10"}))
    sim.session.run()
    start = [e for e in sim.session.events if e["kind"] == "L5_BTC5M_START"][0]
    want = "PARAMS_INVALID" if case == "params_invalid" else "ENVELOPE_LACKS_TAKER_ALLOWED"
    assert start["readiness_blockers"] == ["taker_open_pair:%s" % want]
    assert start["transport_armed"] is False and not sim.venue.sent


def _mid(sim, mp, fn):
    """Apply `fn` just before the executor's first step (after the window-start readiness check)."""
    real = sim.ex.step
    done = {"x": False}

    def step(**kw):
        if not done["x"]:
            done["x"] = True
            fn()
        return real(**kw)
    sim.ex.step = step


@pytest.mark.parametrize("case", ["params_invalid", "no_envelope_grant", "probe", "past_deadline",
                                  "stale_book", "sum_above_cap", "loss_above_max"])
def test_gates_refuse(tmp_path, monkeypatch, case):
    kw = {}
    if case == "sum_above_cap":
        kw["path"] = wide
    if case == "loss_above_max":
        kw["params"] = json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.10", "max_qty": "2.00"})
    sim = _sim(tmp_path, monkeypatch, **kw)
    if case == "params_invalid":
        _mid(sim, monkeypatch, lambda: monkeypatch.setenv(TO.PARAMS_ENV, "{bad"))
    if case == "no_envelope_grant":
        real_env = PMODE.envelope

        def env(**k):
            e = real_env(**k)
            if e.get("ok"):
                e = dict(e, scope=dict(e["scope"], taker_allowed=False))
            return e
        _mid(sim, monkeypatch, lambda: monkeypatch.setattr(PMODE, "envelope", env))
    if case == "probe":
        sim.ex._ev_waiver_fn = lambda **k: {"present": True, "ok": False, "reason": "TEST"}
    if case == "past_deadline":
        real_to = X.Btc5mExecutor._taker_open_step
        monkeypatch.setattr(X.Btc5mExecutor, "_taker_open_step",
                            lambda self, m, now, t, rep, lr=None: real_to(self, m, now, D(str(t)) + 21, rep, lr))
    if case == "stale_book":
        real = sim.ex.step

        def step(**k):
            k["book"] = dict(k["book"], age_s=9.0)
            return real(**k)
        sim.ex.step = step
    sim.session.run()
    traces = to_traces(sim)
    want = {"params_invalid": "REFUSED:PARAMS_INVALID", "no_envelope_grant": "REFUSED:ENVELOPE_NO_TAKER_GRANT",
            "probe": "REFUSED:PROBE_NOT_OK", "past_deadline": "REFUSED:PAST_DEADLINE",
            "stale_book": "REFUSED:BOOK_STALE", "sum_above_cap": "REFUSED:PAIR_ABOVE_CAP"}
    if case == "loss_above_max":
        # max_qty 2.00 is reduced to what fits the loss and window limits
        tk = taker_sent(sim)
        assert tk and D(str(tk[0]["qty"])) < D("2.00")
        for s in to_lines(sim):
            assert D(s["plan"]["projected_loss_usd"]) <= D("0.10")
        assert_bounded(sim)
        return
    assert traces and traces[0]["outcome"] == want[case], traces[:2]
    assert not taker_sent(sim)
    if case in ("params_invalid", "no_envelope_grant", "past_deadline"):
        # a static gate never holds the maker path: the maker opening is placed in the same step
        assert traces[0]["hold_maker"] is False
        assert any(s.get("post_only") is True for s in sim.venue.sent)
    if case in ("stale_book", "sum_above_cap"):
        # a flat window inside the deadline is held for the opening, then handed to the maker
        assert traces[0]["hold_maker"] is True
        assert any(s.get("post_only") is True for s in sim.venue.sent)
    assert_bounded(sim)


def test_not_flat_or_residual_refuses(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch)
    monkeypatch.setattr(X.Btc5mExecutor, "_taker_open_residual", lambda self, m: "OPEN_ORDER_ELSEWHERE")
    sim.session.run()
    assert to_traces(sim)[0]["outcome"] == "REFUSED:UNRELATED_RESIDUAL:OPEN_ORDER_ELSEWHERE"
    assert not taker_sent(sim)


def test_not_flat_window_refuses(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch)
    real = X.Btc5mExecutor._taker_open_step

    def late(self, market, now, t, report, loss_room_usd=None):
        if not self._ledger["inventory"].get(market):
            self._ledger["inventory"][market] = {UP: {"qty": "0.1", "cost": "0.05"}}
        return real(self, market, now, t, report, loss_room_usd)
    monkeypatch.setattr(X.Btc5mExecutor, "_taker_open_step", late)
    sim.session.run()
    assert to_traces(sim)[0]["outcome"] == "REFUSED:NOT_FLAT"
    assert not taker_sent(sim)


def test_no_other_non_post_only_order_passes(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch)
    sim.session.run()
    rep = {"refused": [], "placed": [], "would_submit": [], "exposure": {}, "fills": []}
    for reason in ("WINWIN_SEED", "STRADDLE_LEG", "LATE_FAVORITE", TO.REASON):
        op = {"op": "PLACE", "side": UP, "price": D("0.51"), "qty": D("0.1"), "post_only": False,
              "intent": "BUY", "reason": reason}
        n = len(sim.venue.sent)
        sim.ex._place(F.M0, op, sim.ex._now(), rep)
        assert len(sim.venue.sent) == n
    reasons = [r["reason"] for r in rep["refused"]]
    assert reasons[:3] == ["TAKER_NEVER_SENT"] * 3
    assert reasons[3] == "TAKER_OPEN_NOT_PLANNED"                    # not a leg the planner priced this step


def test_h2_completion_still_gated_by_its_three_switches(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, h2=True, fills={DN: ["never"]},
               params=json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.10", "retries": 0,
                                  "h2_completion": True}))
    monkeypatch.setenv(X.TAKER_COMPLETION_ENV, "NO")                  # one switch off
    sim.session.run()
    assert not [s for s in sim.venue.sent if s.get("reason") == "STRADDLE_COMPLETION"]
    h2 = [t.get("h2") for t in to_traces(sim) if t.get("h2")]
    assert h2 and h2[0]["why"] == "COMPLETION_SWITCHES_NOT_GRANTED"


def test_h2_completion_with_switches_uses_the_existing_completion_gate(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, h2=True, fills={DN: ["never"]},
               params=json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.10", "retries": 0,
                                  "h2_completion": True}))
    sim.session.run()
    h2 = [t.get("h2") for t in to_traces(sim) if t.get("h2")]
    assert h2
    # at 0.51 + 0.51 + fee the pair cannot lock 2c: completion_taker_fault refuses, nothing crosses
    sent = [h for h in h2 if h.get("outcome")]
    assert sent and all(h["outcome"].startswith("REFUSED:TAKER_PAIR_NOT_PROFITABLE") for h in sent), sent[:2]
    assert not [s for s in sim.venue.sent if s.get("reason") == "STRADDLE_COMPLETION"]


def test_h2_completion_crosses_when_it_locks_margin(tmp_path, monkeypatch):
    def falling(t):
        return flat(t) if t < 2 else {"bid": D("0.59"), "ask": D("0.61"), "age_s": 0.1}
    sim = _sim(tmp_path, monkeypatch, path=falling, h2=True, fills={DN: ["never"]},
               params=json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.10", "retries": 0,
                                  "h2_completion": True}))
    sim.session.run()
    comp = [s for s in sim.venue.sent if s.get("reason") == "STRADDLE_COMPLETION"]
    assert comp and comp[0]["side"] == DN and comp[0]["mode"] == "TAKER"
    # 0.51 (UP) + 0.41 (DOWN) + fee + slippage locks >= 2c; sized to the $0.05 completion notional cap
    assert D(str(comp[0]["price"])) * D(str(comp[0]["qty"])) <= D("0.05")
    for oid, intent in sim.venue.by_oid.items():
        if intent.get("post_only") is False:
            assert oid in sim.venue.full or oid in sim.venue.retired
    assert_bounded(sim)


def test_campaign_stop_after_leg_two_failures(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch)
    cfg = TO.config()
    led = sim.ex._ledger["orders"]
    for i in range(8):
        for side, full in ((UP, True), (DN, False)):
            led["m%d-%s" % (i, side)] = {
                "market": "m%d" % i, "side": side, "reason": TO.REASON, "qty": "0.5",
                "filled_qty": "0.5" if full else "0", "filled_cost": "0.255" if full else "0",
                "price": "0.51", "venue_order_id": "x%d%s" % (i, side), "state": X.CANCELLED,
                "created_at": "2026-12-14T00:%02d:00+00:00" % i, "post_only": False,
                "taker_open": {"attempt": 1, "kind": "PAIR"}}
    assert sim.ex.taker_open_campaign_stop(cfg)["why"] == "LEG2_FAILURES"
    for k in [k for k in led if k.startswith("m")]:
        del led[k]
    led["f"] = {"market": "mf", "side": UP, "reason": TO.REASON, "qty": "0.5", "filled_qty": "0.5",
                "filled_cost": "0.255", "price": "0.51", "venue_order_id": "y", "state": X.FILLED,
                "venue_fees": "0.03", "post_only": False, "taker_open": {"attempt": 1, "kind": "PAIR"}}
    assert sim.ex.taker_open_campaign_stop(cfg)["why"] == "FEE_ABOVE_FORMULA"


def test_readiness_shows_mode_and_refuses_without_grant(tmp_path, monkeypatch):
    from src import l5_btc5m_readiness as READY
    pkg, arm = F.package()
    env = dict(arm, **{"L5_BTC5M_C6_INTEGRATED": "ON", "L5_DEPLOYMENT_ID": F.CID})
    now = F.T0 - dt.timedelta(minutes=1)

    def row(e):
        r = READY.evaluate(market=F.M0, now=now, env=e)
        return r, [g for g in r["gates"] if g["gate"] == "taker_open_pair"][0]
    _r, g = row(env)
    assert g["ok"] is None and g["mode"] == "OFF"
    e2 = dict(env, **{TO.ENV: "YES", TO.PARAMS_ENV: json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.05"})})
    r, g = row(e2)
    assert g["ok"] is False and g["why"] == "ENVELOPE_LACKS_TAKER_ALLOWED"
    assert any(b.startswith("taker_open_pair") for b in r["blockers"])
    r, g = row(dict(e2, **{TO.PARAMS_ENV: "{}"}))
    assert g["ok"] is False and g["why"] == "PARAMS_INVALID"
    pkg2 = _ORIG_BUILD(F.T0, F.CID, F.CID, F.ISSUED, n=24, accumulation=True, accumulation_all=True,
                       loss_usd="2.00", window_loss_usd="0.50", exposure_usd="2.00", daily_loss_usd="5.00",
                       unmatched_usd="0.40", stop_k="3", stop_usd="0.15", dynamic_accum=True,
                       adaptive_completion="ON", ac_budget_usd="0.05",
                       hard_expiry=dt.datetime(2026, 12, 12, 20, 20, tzinfo=dt.timezone.utc),
                       taker_open_pair_cap="1.02", taker_open_max_loss_usd="0.05")
    env3 = dict(env, **{k: v for k, v in pkg2.items()})
    r, g = row(env3)
    assert g["ok"] is True and g["mode"] == "H1" and g["pair_cap"] == "1.02", g


def test_package_emits_taker_grant_only_with_the_explicit_switch():
    kw = dict(n=24, accumulation=True, accumulation_all=True, loss_usd="2.00", window_loss_usd="0.50",
              exposure_usd="2.00", daily_loss_usd="5.00", unmatched_usd="0.40", stop_k="3", stop_usd="0.15",
              hard_expiry=dt.datetime(2026, 12, 12, 20, 20, tzinfo=dt.timezone.utc))
    base = _ORIG_BUILD(F.T0, F.CID, F.CID, F.ISSUED, **kw)
    assert json.loads(base["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is False
    assert TO.ENV not in base
    pk = _ORIG_BUILD(F.T0, F.CID, F.CID, F.ISSUED, taker_open_pair_cap="1.02",
                     taker_open_max_loss_usd="0.05", **kw)
    assert json.loads(pk["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is True
    assert pk[TO.ENV] == "YES" and pk["L5_BTC5M_TAKER_COMPLETION"] == "NO"
    for k in ("L5_PERSISTENT_ENVELOPE",):
        a, b = json.loads(base[k]), json.loads(pk[k])
        for f in ("max_aggregate_usd", "max_per_market_usd", "max_daily_loss_usd"):
            assert a[f] == b[f]                                       # dollar limits unchanged
    for k in ("L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD", "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD",
              "L5_BTC5M_CAMPAIGN_LOSS_HALT"):
        assert json.loads(base[k]).get("max_loss_usd") == json.loads(pk[k]).get("max_loss_usd") \
            if k.endswith("HALT") else base[k] == pk[k]
    assert F.PKG.validate(pk, t0=F.T0, deployment=F.CID, issued=F.ISSUED, n=24, accumulation=True,
                          loss_usd="2.00", window_loss_usd="0.50", exposure_usd="2.00",
                          daily_loss_usd="5.00", stop_k="3", stop_usd="0.15") == []
    h2 = _ORIG_BUILD(F.T0, F.CID, F.CID, F.ISSUED, taker_open_pair_cap="1.02",
                     taker_open_max_loss_usd="0.05", taker_open_h2=True, **kw)
    assert h2["L5_BTC5M_TAKER_COMPLETION"] == "YES" and json.loads(h2[TO.PARAMS_ENV])["h2_completion"] is True
    for bad in (dict(taker_open_pair_cap="1.07", taker_open_max_loss_usd="0.05"),
                dict(taker_open_pair_cap="1.02", taker_open_max_loss_usd="0.11"),
                dict(taker_open_pair_cap="1.02")):
        with pytest.raises(SystemExit):
            _ORIG_BUILD(F.T0, F.CID, F.CID, F.ISSUED, **bad, **kw)
