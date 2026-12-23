"""EARLY RECOVERY of a stranded opening (L5_BTC5M_EARLY_RECOVERY, exactly
"ON"; default OFF; L5_BTC5M_EARLY_RECOVERY_DELAY_S 0..10, unset = 0).

Once one opening leg has filled and the other has not, the opening taker
recovery's trigger (30 s wait / 20-tick move live) is ALSO met while the time
since the first fill is in [delay, delay + 10 s) AND the light side has moved
against us by >= L5_BTC5M_EARLY_RECOVERY_MOVE_TICKS (default 6; the trigger's
own moved_ticks basis). Time alone never fires it. Only the trigger changes:
the cross still needs the unchanged plan (fresh book, haircut depth, venue
fee rounding, $1.15 all-in pair ceiling, $0.08/ct, $0.40 cumulative
allowance, window risk, shared reservation) and the exact-id withdrawal of
the resting light leg confirmed terminal first.

The 15:15Z and 19:20Z cases use LOG values (redacted lane logs, not
committed; RECOVERY_1515Z.md on dev/l5-btc5m-progressive-study-v2), priced
through the production planner `TO.plan_light_partial`. The sim runs are
SIMULATED over recorded books (fills = recorded live fills only)."""
from __future__ import annotations

import copy
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_taker_open as TO
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_integration_5fix as I5
from tests import test_l5_btc5m_ww_open_taker as W
from tests.btc5m_opening_trace import opening_trace

ON, DELAY = MH.EARLY_RECOVERY_ENV, MH.EARLY_RECOVERY_DELAY_ENV
MOVE = MH.EARLY_RECOVERY_MOVE_ENV
UP, DOWN = "UP", "DOWN"
#: the live recovery limits (unchanged by this switch)
CFG = {"pair_cap": D("1.15"), "max_open_loss_usd": D("0.40"),
       "pair_ceiling_all_in": D("1.15")}
PER_CT = D("0.08")


def early(delay=None, move=None):
    e = {ON: "ON"}
    if delay is not None:
        e[DELAY] = str(delay)
    if move is not None:
        e[MOVE] = str(move)
    return e


# ------------------------------------------------------------ the switch
def test_switch_exactly_on_and_delay_strict():
    assert MH.early_recovery_cfg({}) is None
    for v in ("on", "1", " ON", "ON ", "YES"):
        assert MH.early_recovery_cfg({ON: v}) is None
    #: the delay alone does nothing
    assert MH.early_recovery_cfg({DELAY: "0"}) is None
    assert MH.early_recovery_cfg({ON: "ON"}) == {"delay_s": 0, "window_s": 10,
                                                 "move_ticks": 6}
    assert MH.early_recovery_cfg(early(5, 3)) == {"delay_s": 5, "window_s": 10,
                                                  "move_ticks": 3}
    for bad in ("-1", "11", "5.0", "x", "٥"):
        assert MH.early_recovery_cfg(early(bad)) is None
    for bad in ("0", "21", "x", "6.0"):
        assert MH.early_recovery_cfg(early(0, bad)) is None


def test_trigger_window():
    c0, c5 = MH.early_recovery_cfg(early(0)), MH.early_recovery_cfg(early(5))
    assert not MH.early_trigger(None, D("0"), 9)
    assert not MH.early_trigger(c0, None, 9)                # unknown fill time
    assert not MH.early_trigger(c0, D("0"), None)           # unknown move
    #: TIME ALONE NEVER FIRES: below the move threshold nothing happens
    for mv in (-3, 0, 1, 5):
        assert not MH.early_trigger(c0, D("0"), mv)
    #: -0.02 s (15:15Z: step clock vs fill stamp) counts as 0
    assert MH.early_trigger(c0, D("-0.02"), 6)
    assert MH.early_trigger(c0, D("9.99"), 8) and not MH.early_trigger(c0, D("10"), 8)
    assert not MH.early_trigger(c5, D("4.99"), 8)
    assert MH.early_trigger(c5, D("6.4"), 19) and not MH.early_trigger(c5, D("15"), 19)


# --------------------------------------------- incident replays (log values)
def _plan(heavy_avg, up_bid, up_ask, bid_shares="46"):
    """DOWN light: buying DOWN takes 1 - UP bid, depth = UP bid_shares.
    Live: venue fee rounding, slippage 0 ticks (logged limit == ask)."""
    bk = {"bid": D(up_bid), "ask": D(up_ask), "bid_shares": D(bid_shares),
          "ask_shares": D("600")}
    return TO.plan_light_partial(
        book=bk, cfg=CFG, light=DOWN, gap=D("5"), heavy_avg=D(heavy_avg),
        room_usd=D("3"), coef=D("0.11"), slip_ticks=0,
        haircut=X.TAKER_DEPTH_HAIRCUT, min_qty=X.MIN_QTY,
        risk_ok=lambda legs: (True, None), venue_rounding=True,
        per_contract=PER_CT)


def _replay(evals, heavy_avg, cfg):
    """First (elapsed, plan) where the trigger is open AND the plan passes."""
    for el, up_bid, up_ask, sh, mv in evals:
        p = _plan(heavy_avg, up_bid, up_ask, sh)
        if MH.early_trigger(cfg, D(el), mv) and p["ok"]:
            return D(el), p
    return None, None


def _payoff(heavy_qty, heavy_cost, plan):
    """Both settlement outcomes of the whole opening (heavy UP, light DOWN)."""
    q, lim, fee = plan["legs"][0][1:]
    dn_cost = q * lim + fee
    tot = heavy_cost + dn_cost
    return {"UP": heavy_qty - tot, "DOWN": q - tot}


#: 19:20Z: UP 5 @0.44 filled (2.20); evaluations (elapsed, UP bid, UP ask,
#: UP bid_shares). Depth beyond the 19:20:50 step is not in the log; every
#: later step fails on price, not depth.
E1920 = [("0.03", "0.40", "0.41", "46.22", 8), ("6.4", "0.29", "0.30", "46", 19),
         ("13.0", "0.23", "0.24", "46", 25), ("19.1", "0.24", "0.25", "46", 24),
         ("25.0", "0.29", "0.30", "46", 19), ("30.9", "0.21", "0.22", "46", 27)]
#: 15:15Z: UP 5 @0.43 filled (2.15); evaluations from the log
#: moved_ticks on the seed basis (light reference bid 0.55): 0, 9, 18
E1515 = [("-0.02", "0.44", "0.45", "713.17", 0), ("6.4", "0.34", "0.36", "10", 9),
         ("12.2", "0.26", "0.27", "10", 18)]


def test_1920z_the_production_planner_reproduces_the_log():
    p = _plan("0.44", "0.40", "0.41", "46.22")
    assert p["ok"] and p["qty"] == "5.00" and p["limit"] == "0.60"
    assert p["fee"] == "0.13" and p["pair_all_in"] == "1.0664"
    assert D(p["charge_usd"]) == D("0.332")
    #: 6.4 s later: pair 1.1726 > 1.15, then LIGHT_ABOVE_CAP for good
    p6 = _plan("0.44", "0.29", "0.30")
    assert not p6["ok"] and p6["why"] == "PAIR_ABOVE_CEILING_ALL_IN"
    assert p6["pair_all_in"] == "1.1726"
    assert all(_plan("0.44", b, a)["why"] in (
        "LIGHT_ABOVE_CAP", "PAIR_ABOVE_CEILING_ALL_IN")
        for _e, b, a, _s, _m in E1920[1:])


def test_1515z_the_production_planner_reproduces_the_log():
    p = _plan("0.43", "0.44", "0.45", "713.17")
    assert p["ok"] and p["limit"] == "0.56" and p["fee"] == "0.14"
    assert p["pair_all_in"] == "1.0180" and D(p["charge_usd"]) == D("0.09")
    assert _plan("0.43", "0.34", "0.36", "10")["why"] == \
        "LOSS_ABOVE_PER_CONTRACT"
    assert _plan("0.43", "0.26", "0.27", "10")["why"] == "LIGHT_ABOVE_CAP"


@pytest.mark.parametrize("case,evals,heavy,cost,actual", [
    ("1920z", E1920, "0.44", D("2.20"), D("-2.20")),
    ("1515z", E1515, "0.43", D("2.15"), D("-2.15"))])
def test_incident_verdicts_immediate_vs_5s_vs_patient(case, evals, heavy,
                                                      cost, actual):
    #: the cross every arm could make at the first evaluation (log plan)
    _e, b, a, sh, _m = evals[0]
    pay = _payoff(D("5"), cost, _plan(heavy, b, a, sh))
    want = {"1920z": D("-0.33"), "1515z": D("-0.09")}[case]
    assert pay["UP"] == pay["DOWN"] == want and -want <= D("0.40")
    assert want > actual
    #: IMMEDIATE, adverse move >= 6 ticks (default): 19:20Z fires (8 ticks
    #: at +0.03 s); 15:15Z does NOT (0 ticks on the seed basis) -- its loss
    #: is kept; a 0-tick threshold is not allowed (time alone)
    el, p = _replay(evals, heavy, MH.early_recovery_cfg(early(0)))
    assert (el is not None) == (case == "1920z")
    #: 5 s: the next evaluation (~6 s) is already outside the limits
    assert _replay(evals, heavy, MH.early_recovery_cfg(early(5)))[0] is None
    #: PATIENT (today, 30 s / 20 ticks): never ok when the trigger is met
    pat = dict(MH.DEFAULTS, fb_wait_s=30, fb_move_ticks=20)
    for e, b, a, s, _m in evals:
        trig, _d = MH.fallback_trigger(
            cfg=pat, book={"bid": D(b), "ask": D(a), "bid_shares": D(s),
                           "ask_shares": D("600")},
            light=DOWN, resting_px=[D("0.55")], elapsed_s=D(e))
        assert not (trig and _plan(heavy, b, a, s)["ok"])


def test_1920z_threshold_range():
    """19:20Z fires for any threshold 1..8 and not above (8 ticks at fill)."""
    for n in range(1, 21):
        el, _p = _replay(E1920, "0.44", MH.early_recovery_cfg(early(0, n)))
        assert (el is not None) == (n <= 8)


# ------------------------------------------- the production path (SIM)
def _run(tmp_path, mp, name, extra=None, cap="1.15"):
    return W.run(tmp_path, mp, name, W.terms(cap, **(extra or {})))


def _fb(sim):
    """fallback traces without the wall-clock send stamp"""
    out = []
    for f in W.fb(sim):
        f = dict(f)
        if isinstance(f.get("attempt"), dict):
            f["attempt"] = {k: v for k, v in f["attempt"].items()
                            if k != "t_send_unix"}
        out.append(f)
    return out


def _sig(sim):
    return [(s["side"], s["price"], s["qty"]) for s in W.takers(sim)]


@pytest.mark.parametrize("name", ["0115z", "0140z", "0050z"])
def test_flag_off_and_invalid_are_byte_identical_SIMULATED(tmp_path,
                                                           monkeypatch, name):
    base = _run(tmp_path, monkeypatch, name)
    for extra in ({DELAY: "0"}, {ON: "on"}, {ON: "ON", DELAY: "11"}):
        sim = _run(tmp_path, monkeypatch, name, extra)
        assert opening_trace(sim.ev) == opening_trace(base.ev)
        assert _fb(sim) == _fb(base)
    if name in P.FX["golden_switch_unset_a6ab5825"]:
        events = W.run(tmp_path, monkeypatch, name).ev
        assert opening_trace(events) == opening_trace(
            P.FX["golden_switch_unset_a6ab5825"][name])


@pytest.mark.parametrize("name", ["0115z", "0140z"])
@pytest.mark.parametrize("delay", ["0", "5"])
def test_already_recovered_openings_unchanged_SIMULATED(tmp_path, monkeypatch,
                                                        name, delay):
    off = _run(tmp_path, monkeypatch, name)
    on = _run(tmp_path, monkeypatch, name, early(delay))
    assert on.ev == off.ev and _sig(on) == _sig(off)


@pytest.mark.parametrize("delay", ["0", "5"])
def test_late_maker_completion_is_preserved_SIMULATED(tmp_path, monkeypatch,
                                                      delay):
    """00:50Z: the second maker leg filled 10 s after the first (pair 0.90,
    +0.05 locked at 0.5). The light side moved 1 tick: below the default
    threshold, so the maker completion is kept, byte-identical."""
    off = _run(tmp_path, monkeypatch, "0050z")
    on = _run(tmp_path, monkeypatch, "0050z", early(delay))
    assert W.takers(on) == [] and on.ev == off.ev
    assert {(f.get("eval") or {}).get("moved_ticks") for f in W.fb(on)} \
        <= {None, 1}


@pytest.mark.parametrize("delay,px,profit", [("0", "0.49", D("0.01")),
                                             ("5", "0.48", D("0.015"))])
def test_a_one_tick_threshold_would_convert_it_SIMULATED(
        tmp_path, monkeypatch, delay, px, profit):
    """What the threshold protects: at 1 tick the early trigger crosses
    00:50Z and gives up 0.05 - profit of maker surplus."""
    on = _run(tmp_path, monkeypatch, "0050z", early(delay, 1))
    (side, p, q), = _sig(on)
    assert (side, D(p), D(q)) == (UP, D(px), D("0.5"))
    f, = W.crossed(on)
    assert f["eval"]["by_early"] is True
    assert D(f["plan"]["pair_all_in"]) <= D("1.15")
    assert D("0.5") - (on.inv[UP]["cost"] + on.inv[DOWN]["cost"]) == profit
    i = [k for k, e in enumerate(on.ev) if e[0] == "SEND" and e[5] is False][0]
    assert on.ev[i - 1][0] == "CANCEL" and on.ev[i - 1][2] == UP


@pytest.mark.parametrize("delay", ["0", "5"])
def test_healthy_maker_maker_opening_never_takes_SIMULATED(tmp_path,
                                                           monkeypatch, delay):
    """Both opening legs fill in the same step: there is never a one-legged
    state, so the early trigger never fires and no taker is sent."""
    fx = copy.deepcopy(P.FX["incidents"]["0050z"])
    fx["fills"][1][0] = fx["fills"][0][0]                # UP fills with DOWN
    monkeypatch.setitem(P.FX["incidents"], "0050z_both", fx)
    off = _run(tmp_path, monkeypatch, "0050z_both")
    on = _run(tmp_path, monkeypatch, "0050z_both", early(delay))
    assert W.takers(on) == [] and on.ev == off.ev
    assert not any((f.get("eval") or {}).get("by_early") for f in W.fb(on))


def test_patient_wait_switch_keeps_early_off_SIMULATED(tmp_path, monkeypatch):
    pw = {MH.OPEN_PATIENT_WAIT_ENV: "30"}
    a = _run(tmp_path, monkeypatch, "0050z", pw)
    b = _run(tmp_path, monkeypatch, "0050z", dict(pw, **early(0, 1)))
    assert a.ev == b.ev and W.takers(b) == []


def test_limits_unchanged_by_the_switch(tmp_path, monkeypatch):
    a = _run(tmp_path, monkeypatch, "0050z")
    b = _run(tmp_path, monkeypatch, "0050z", early(0, 1))
    assert a.limits == b.limits


@pytest.mark.parametrize("name", ["0115z", "0140z", "0050z"])
def test_all_six_corrections_on_SIMULATED(tmp_path, monkeypatch, name):
    five = _run(tmp_path, monkeypatch, name, dict(I5.ALL_ON))
    six = _run(tmp_path, monkeypatch, name, dict(I5.ALL_ON, **early(0)))
    assert six.limits == five.limits
    assert _sig(six) == _sig(five) and six.ev == five.ev
    #: and with a 1-tick threshold the 00:50Z cross is the only change
    one = _run(tmp_path, monkeypatch, name, dict(I5.ALL_ON, **early(0, 1)))
    assert one.limits == five.limits
    if name == "0050z":
        assert len(W.takers(one)) == 1 and W.crossed(one)[0]["eval"]["by_early"]
    else:
        assert one.ev == five.ev


# ------------------- accumulation after a LOSS-MAKING completion (SIM)
def test_accumulation_continues_after_a_loss_making_completion_SIMULATED(
        tmp_path, monkeypatch):
    """01:40Z: UP 0.5 @0.28 maker + DOWN 0.5 @0.74 taker + fee -> all-in
    0.51 for 0.5 pairs (worst case -0.01 both outcomes). The controller then
    keeps working BOTH sides with two-sided maker sets admitted on their own
    pair economics (sum + fees < 1, any-subset limits), not on recovering the
    opening deficit, and never with another taker."""
    sim = _run(tmp_path, monkeypatch, "0140z")
    assert sim.inv[UP]["qty"] == sim.inv[DOWN]["qty"] == D("0.5")
    worst = min(sim.inv[s]["qty"] for s in (UP, DOWN)) - (
        sim.inv[UP]["cost"] + sim.inv[DOWN]["cost"])
    assert worst == D("-0.01")
    k = [i for i, e in enumerate(sim.ev) if e[0] == "SEND" and e[5] is False]
    assert len(k) == 1
    after = [e for e in sim.ev[k[0] + 1:] if e[0] == "SEND"]
    assert after and all(e[5] is True for e in after)      # maker only
    sides = {e[2] for e in after}
    assert sides == {UP, DOWN}                              # both sides worked
    #: the first post-completion set: UP 0.22 + DOWN 0.67 = 0.89 < 1, i.e. a
    #: profitable PAIR on its own; it does not have to cover the -0.01
    first = after[:2]
    assert {e[2] for e in first} == {UP, DOWN}
    assert sum(D(e[3]) for e in first) < 1
    #: every add was admitted by the engine on its candidate economics
    kinds = set()
    for s in sim.steps():
        for c in ((s.get("winwin_dyn") or {}).get("candidates") or []):
            if (s.get("t_in_window_s") or 0) >= 5:
                kinds.add(c.get("kind"))
    assert "ACCUM_2S" in kinds


# ------------------------------- maker sacrifice table (2026-12-17 seeds)
def _sac():
    import importlib.util
    import os
    p = os.path.join(os.path.dirname(__file__), "..", "analysis", "l5", "btc5m",
                     "early_recovery", "sacrifice.py")
    spec = importlib.util.spec_from_file_location("er_sacrifice", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_sacrifice_table_time_rule_vs_move_rule():
    S = _sac()
    ev = {r["window"]: S.evaluate(r) for r in S.rows_from()}
    paired = [w for w, e in ev.items() if e["kind"] == "PAIRED"]
    assert len(paired) == 7
    #: a pure time rule fires on all 7 paired openings: lower bound of the
    #: maker surplus it would give up (light ask bounded by 1 - heavy px)
    lb = sum(D(ev[w]["sacrifice_usd"]) for w in paired)
    assert lb == D("4.14")
    #: recorded strands: 19:20Z saves 1.87, 15:15Z 2.06 (-2.15 -> -0.09)
    assert ev["1920z"]["saving_usd"] == "1.8700"
    assert ev["1515z"]["saving_usd"] == "2.0600"
    #: the move rule (6 ticks) fires where the move is recorded: 19:20Z yes,
    #: 15:15Z no; paired windows: unknown without their books
    assert ev["1920z"]["fires_move"] is True and ev["1515z"]["fires_move"] is False
    assert all(ev[w]["fires_move"] is None for w in paired)


def test_accumulation_can_restore_both_outcomes_SIMULATED(tmp_path,
                                                          monkeypatch):
    """CONSTRUCTED book path (01:40Z with a 60-70 s reversal: UP 0.34/0.35)
    and trade-through maker fills (SIMULATED what-if, never a claim). After
    the loss-making completion (-0.01 both ways) the controller's ordinary
    maker adds, each admitted on the portfolio's limits and its own pair
    economics, bring BOTH settlement payoffs positive. Nothing requires an
    add to repay the opening deficit by itself."""
    import functools
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    fx = copy.deepcopy(P.FX["incidents"]["0140z"])
    for st in fx["steps"]:
        if D("60") <= D(str(st[0])) <= D("70"):
            st[1], st[2] = "0.3400", "0.3500"
    monkeypatch.setitem(P.FX["incidents"], "0140z_rev", fx)
    with monkeypatch.context() as m:
        m.setattr(F.PKG, "build", functools.partial(
            W._BUILD, maker_hybrid=True, mh_fallback=True))
        e = {MH.ENV: "", MH.FALLBACK_ENV: ""}
        e.update(W.terms("1.15"))
        sim = P.IncidentSim(tmp_path / "rev", m, "0140z_rev", e, through=True)
        sim.ex._ev_waiver_fn = lambda **k: {"ok": True}
        sim.session.run()
        inv = sim.ex.inventory(F.M0)
    tk = [x for x in sim.venue.sent if x.get("post_only") is not True]
    assert len(tk) == 1                                  # the completion only
    c = inv[UP]["cost"] + inv[DOWN]["cost"]
    pay = {s: inv[s]["qty"] - c for s in (UP, DOWN)}
    assert pay == {UP: D("0.2825"), DOWN: D("0.0325")}
    assert min(pay.values()) > 0


def test_execution_path_record_SIMULATED(tmp_path, monkeypatch):
    on = _run(tmp_path, monkeypatch, "0050z", early(0, 1))
    f, = W.crossed(on)
    p = f["er_path"]
    assert p["fill_t_s"] is not None and p["elapsed_s"] is not None
    assert p["decision_unix"] <= p["cancel_req_unix"] <= p["cancel_done_unix"]
    assert p["cancel_done_unix"] <= f["attempt"]["t_send_unix"] + 1
    off = _run(tmp_path, monkeypatch, "0050z")
    assert not any("er_path" in x for x in W.fb(off))
