"""C6 integrated decision engine (L5_BTC5M_C6_INTEGRATED, default OFF). Offline, simulated venue only."""
from __future__ import annotations

import json
import sys
from decimal import Decimal as D

import pytest

from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_dyninv as T
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_winwin_twosided as TS

Z = {"UP": D("0"), "DOWN": D("0")}
LIM = T.LIM
CFG = dict(WW.config({WW.PARAMS_ENV: TS.TWO}))
Z0 = D("0")


def ecfg(**kw):
    c = DI.engine_config({})
    c.update({k: (v if isinstance(v, str) else D(str(v))) for k, v in kw.items()})
    return c


def test_engine_default_off_and_params():
    assert not DI.engine_on({}) and DI.engine_on({DI.ENGINE_ENV: "ON"})
    c = DI.engine_config({})
    assert c["replenish"] == "OFF" and c["hysteresis_ticks"] == D("1") and c["engine"] is True
    assert DI.engine_config({DI.ENGINE_ENV + "_PARAMS": '{"replenish": "MAYBE"}'}) == DI.INVALID


def test_fill_prob_from_training_table():
    assert DI.fill_prob(D("0"), D("200")) == D("0.75")
    assert DI.fill_prob(D("0.05"), D("200")) == D("0.5")
    assert DI.fill_prob(D("0"), D("20")) == D("0")        # too late for even an at-bid maker fill


# ------------------------------------------------------------------ objective: EV, not the floor
def test_floor_raising_completion_with_negative_ev_loses_to_hold_or_extend():
    c = ecfg()
    comp = {"side": "DOWN", "price": D("0.70"), "qty": D("0.5"), "kind": "BE_COMPLETE", "src": "BE",
            "ev": D("-0.010")}                     # raises the floor, negative expected value
    ext = {"side": "UP", "price": D("0.30"), "qty": D("0.1"), "kind": "REPLENISH_SPECULATIVE",
           "src": "REPLENISH", "ev": D("0.004")}
    picks, tr = DI.choose([comp, ext], {}, c)
    assert "DOWN" not in picks and tr["DOWN"] == "HOLD"          # asymmetric hold kept
    assert picks["UP"]["kind"] == "REPLENISH_SPECULATIVE"        # extend chosen on EV
    picks, tr = DI.choose([comp], {}, c)
    assert picks == {} and tr == {"UP": "HOLD", "DOWN": "HOLD"}


def test_engine_does_not_force_break_even_completion(monkeypatch):
    """one-sided UP inventory after DOWN rallied: the break-even quote would raise the floor, but under the
    estimator (+haircut, fill-adverse tick) its expected value is negative, so the engine holds the asymmetric
    inventory rather than completing just to raise the floor."""
    monkeypatch.setenv("L5_BTC5M_BE_COMPLETION", "ON")
    qty, cost = {"UP": D("0.5"), "DOWN": Z0}, {"UP": D("0.125"), "DOWN": Z0}
    book = {"bid": D("0.22"), "ask": D("0.24")}             # DOWN mid 0.77; BE quote 0.75
    out, tr = DI.engine(qty=qty, cost=cost, pending=[], fills=[], book=book, t_in_window_s=150, cfg=CFG,
                        dcfg=ecfg(), limits=LIM)
    be = [c for c in tr["candidates"] if c["kind"] == "BE_COMPLETE"]
    assert be and D(be[0]["ev"]) < 0
    assert all(o["kind"] != "BE_COMPLETE" for o in out)


def test_hysteresis_keeps_resting_order_within_one_tick():
    c = ecfg()
    cand = {"side": "UP", "price": D("0.45"), "qty": D("0.5"), "kind": "COMPLEMENT", "src": "BASE",
            "ev": D("0.01"), "ev_loss_keep": D("0.001")}
    picks, tr = DI.choose([cand], {"UP": (D("0.5"), D("0.44"))}, c)
    assert picks["UP"]["price"] == D("0.44") and tr["UP"].endswith(":KEPT")
    cand["ev_loss_keep"] = D("0.01")                          # worth a confirmed-cancel step
    picks, _ = DI.choose([cand], {"UP": (D("0.5"), D("0.44"))}, c)
    assert picks["UP"]["price"] == D("0.45")


# ------------------------------------------------------------------ limits over every fill combination
@pytest.mark.parametrize("bid", ["0.25", "0.45", "0.62", "0.80"])
@pytest.mark.parametrize("inv", [((0, 0), (0, 0)), (("0.5", "0.5"), ("0.22", "0.24")),
                                 (("0.5", "0"), ("0.25", "0")), (("0.3", "0.8"), ("0.10", "0.36"))])
@pytest.mark.parametrize("t", [5, 150, 250])
def test_every_engine_action_within_limits_over_all_fill_combinations(bid, inv, t, monkeypatch):
    monkeypatch.setenv("L5_BTC5M_BE_COMPLETION", "ON")
    qty = {"UP": D(str(inv[0][0])), "DOWN": D(str(inv[0][1]))}
    cost = {"UP": D(str(inv[1][0])), "DOWN": D(str(inv[1][1]))}
    book = {"bid": D(bid), "ask": D(bid) + D("0.02")}
    pend = [("UP", D("0.05"), D(bid) - D("0.03"), Z0)] if qty["DOWN"] > qty["UP"] else []
    out, tr = DI.engine(qty=qty, cost=cost, pending=pend, fills=[], book=book, t_in_window_s=t, cfg=CFG,
                        dcfg=ecfg(replenish="ON", speculative="ON", ev_margin=0, adverse_haircut=0),
                        limits=LIM, cap_usd=D("2.00"), prob_fn=lambda s, b: D("0.95"))
    allo = pend + [(o["side"], o["qty"], o["price"], Z0) for o in out]
    fl, un, sd, ex = T.brute(qty, cost, allo, levels=5)
    if out:
        assert fl >= -D("0.40") and un <= D("0.40") and sd <= D("1.20") and ex <= D("2.00")
    for o in out:
        assert o["post_only"] is True and o["price"] < DI.ask_of(o["side"], book)


# ------------------------------------------------------------------ executor: one submitter
def run_engine(tmp_path, mp, path, extra=None, **inst):
    mp.setenv("L5_BTC5M_C6_INTEGRATED", "ON")
    for k, v in (extra or {}).items():
        mp.setenv(k, v)
    sim = F.Sim(tmp_path, mp, path, settle_px="1", extra_env={
        "L5_BTC5M_WINWIN_SEED_PARAMS": TS.TWO, "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20"})
    #: model p_up = the book mid 5 s earlier (the information audit: p_up is a delayed copy of the book)
    sim.session.p_fn = (lambda m, ws, now, _s=sim: {"ok": True, "p_up": str(
        (D(_s.path(_s.clock() - F.T0.timestamp() - 5)["bid"]) + D(_s.path(_s.clock() - F.T0.timestamp() - 5)["ask"])) / 2)})
    log = T.instrument(sim, **inst)
    callers = []
    v = sim.venue
    cls = v.__class__
    sub, can = cls.submit, cls.cancel

    def who():
        f, names = sys._getframe(2), []
        while f is not None:
            names.append(f.f_code.co_name)
            f = f.f_back
        return names
    cls.submit = lambda self, i: (callers.append(("submit", who())), sub(self, i))[1]
    cls.cancel = lambda self, o, market_slug=None: (callers.append(("cancel", who())), can(self, o, market_slug))[1]
    rep = sim.session.run()
    return sim, rep, log, callers


UNWINDS = {"end_of_window", "stop", "_hard_expiry_unwind", "_campaign_terminal_unwind"}


@pytest.mark.parametrize("name", ["oscillating", "one_way", "chop_fast"])
def test_exactly_one_code_path_submits_or_cancels_in_integrated_mode(tmp_path, monkeypatch, name):
    path, _ = TS.BOOKS[name]
    sim, rep, log, callers = run_engine(tmp_path, monkeypatch, path, extra={
        "L5_BTC5M_BE_COMPLETION": "ON", "L5_BTC5M_ADAPTIVE_COMPLETION": "ON",
        "L5_BTC5M_C6_INTEGRATED_PARAMS": json.dumps({"replenish": "ON"})})
    assert any(k == "submit" for k, _ in callers)
    for kind, stack in callers:
        if UNWINDS & set(stack):
            continue                                   # window-close / expiry unwinds (cancel only)
        assert kind == "cancel" or "_winwin_set_step" in stack, (kind, stack[:8])
        owners = {"_winwin_set_step", "_profit_accum_step"} & set(stack)
        assert owners == {"_winwin_set_step"}, (kind, stack[:8])
        assert "_place" in stack or "_cancel" in stack
    T.assert_cancel_confirmed_before_replace(log)


def test_flags_off_unchanged_and_engine_traced_when_on(tmp_path, monkeypatch):
    sim, rep, log, callers = run_engine(tmp_path, monkeypatch, F.oscillating)
    steps = sim.steps()
    assert any((s.get("winwin_dyn") or {}).get("engine") for s in steps)
    assert all(e[5] is True for e in log if e[0] == "submit")


@pytest.mark.parametrize("name", sorted(T.GOLDEN))
def test_engine_off_byte_identical_to_base(tmp_path, monkeypatch, name):
    monkeypatch.delenv("L5_BTC5M_C6_INTEGRATED", raising=False)
    path, px = TS.BOOKS[name]
    sim, rep, r = TS.run(tmp_path, monkeypatch, path, px, TS.TWO)
    assert T.fingerprint(sim, rep, r) == T.GOLDEN[name]


# ------------------------------------------------------------------ rest scoring (hold / cancel / reprice)
def test_rest_value_depends_on_move_direction():
    c = ecfg(rest_scoring="ON")
    book = {"bid": D("0.53"), "ask": D("0.55")}            # UP mid 0.54, DOWN mid 0.46
    # DOWN bid resting at 0.45; UP just rose 0.08 -> DOWN fell toward our bid
    hv_t, d_t = DI.rest_value("DOWN", D("0.45"), D("0.5"), book, D("30"), Z0, c, {"signed_move": "0.08"})
    hv_0, _ = DI.rest_value("DOWN", D("0.45"), D("0.5"), book, D("30"), Z0, c, {"signed_move": "0"})
    assert D(d_t["toward"]) == D("0.08") and hv_t < hv_0 and hv_t < 0
    # UP bid resting at 0.45: the same move is AWAY from it -> no extra haircut, value unchanged by the move
    hv_a, d_a = DI.rest_value("UP", D("0.45"), D("0.5"), book, D("30"), Z0, c, {"signed_move": "0.08"})
    hv_a0, _ = DI.rest_value("UP", D("0.45"), D("0.5"), book, D("30"), Z0, c, {"signed_move": "0"})
    assert D(d_a["toward"]) == 0 and hv_a == hv_a0


def test_rest_scoring_off_by_default_and_no_blanket_cancel():
    c = ecfg()
    assert c["rest_scoring"] == "OFF"
    # a fast move AWAY from both? (only one side can be away) -> the away side is held, not cancelled
    kw = dict(qty=dict(Z), cost=dict(Z), pending=[], fills=[], book={"bid": D("0.53"), "ask": D("0.55")},
              t_in_window_s=30, cfg=CFG, limits=LIM, own=[("UP", D("0.5"), D("0.45")), ("DOWN", D("0.5"), D("0.45"))],
              fast_move={"skip": True, "why": "FAST_MOVE", "signed_move": "0.08"})
    out, tr = DI.engine(dcfg=ecfg(rest_scoring="ON"), **kw)
    rs = tr["rest_scoring"]
    assert rs["DOWN"]["decision"] in ("CANCEL", "CANCEL_NO_CANDIDATE", "REPRICE")
    assert rs["UP"]["decision"] != "CANCEL"


def drift_up(t):
    mid = D("0.50") if t < 20 else min(D("0.62"), D("0.50") + D("0.004") * D(int(t - 20)))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def test_rest_scoring_withdraws_the_side_the_move_runs_toward(tmp_path, monkeypatch):
    extra = {"L5_BTC5M_OPEN_FASTMOVE_FILTER": "ON",
             "L5_BTC5M_OPEN_FASTMOVE_PARAMS": json.dumps({"threshold": 0.03, "lookback_s": 15})}
    a = tmp_path / "off"
    a.mkdir()
    sim0, _, log0, _ = run_engine(a, monkeypatch, drift_up, extra=extra)
    b = tmp_path / "on"
    b.mkdir()
    sim1, _, log1, _ = run_engine(b, monkeypatch, drift_up, extra=dict(
        extra, L5_BTC5M_C6_INTEGRATED_PARAMS=json.dumps({"rest_scoring": "ON"})))
    fills0 = [e for e in log0 if e[0] == "fill"]
    assert fills0                                            # without scoring the DOWN open is picked off
    side = {e[1]: e[2] for e in log1 if e[0] == "submit"}
    scored = [s for s in sim1.steps() if "CANCEL_REST_SCORED" in json.dumps(s.get("winwin_dyn") or {})]
    assert scored
    cx = [e for e in log1 if e[0] == "cancel"]
    assert cx and side[cx[0][1]] == "DOWN"                    # the side the move runs toward
    first = next((i for i, e in enumerate(log1) if e[0] == "fill" and side.get(e[1]) == "DOWN"), None)
    assert first is None or first > log1.index(cx[0])
    T.assert_cancel_confirmed_before_replace(log1)


def test_shadow_would_cancel_logged_when_rest_scoring_off():
    kw = dict(qty=dict(Z), cost=dict(Z), pending=[], fills=[], book={"bid": D("0.53"), "ask": D("0.55")},
              t_in_window_s=30, cfg=CFG, limits=LIM,
              own=[("UP", D("0.5"), D("0.45")), ("DOWN", D("0.5"), D("0.45"))],
              fast_move={"skip": True, "why": "FAST_MOVE", "signed_move": "0.08"})
    out_off, tr_off = DI.engine(dcfg=ecfg(), **kw)
    assert "rest_scoring" not in tr_off and "would_cancel" in tr_off
    out_on, tr_on = DI.engine(dcfg=ecfg(rest_scoring="ON"), **kw)
    # the shadow verdict equals the live one; only the live mode acts on it
    for s_ in ("UP", "DOWN"):
        assert tr_off["would_cancel"][s_].get("would_cancel") == tr_on["rest_scoring"][s_].get("would_cancel")


def test_model_gap_never_blocks_two_sided_set_or_completion():
    """owner 2026-12-13: the p_up/mid gap gates only single-side speculative admission; default OFF."""
    book = {"bid": D("0.49"), "ask": D("0.51")}
    kw = dict(pending=[], fills=[], book=book, t_in_window_s=20, cfg=CFG, limits=LIM)
    out0, _ = DI.engine(qty=dict(Z), cost=dict(Z), p_up=D("0.63"), dcfg=ecfg(), **kw)    # gate OFF (default)
    out, tr = DI.engine(qty=dict(Z), cost=dict(Z), p_up=D("0.63"), dcfg=ecfg(model_gap_gate="ON"), **kw)
    assert len(out) == 2 and out == out0 and "open_model_gap" not in tr      # two-sided set still opens
    qty, cost = {"UP": D("0.5"), "DOWN": Z0}, {"UP": D("0.22"), "DOWN": Z0}
    out, tr = DI.engine(qty=qty, cost=cost, p_up=D("0.90"), dcfg=ecfg(model_gap_gate="ON"), **kw)
    assert "open_model_gap" not in tr and any(o["side"] == "DOWN" for o in out)   # completion not blocked
