"""ww3 2026-12-20 (btc5m-ww3-20261220-0030z) offline corrections, both DEFAULT OFF.

1. L5_BTC5M_ORDER_READ_RETRY=ON: a post-submit exact-id order read that RAISES is retried (same venue id,
   GET only) after 0.25 / 0.5 / 1.0 s before the order is declared UNCERTAIN. Live: 4 of 5 opening-fallback
   crossings filled within ~2 ms and the single read right after the ack raised (ORDER_READ_FAILED:HTTPError),
   halting the ledger for one step; the next read booked the fill. R03 (uncertain order status), R04.
2. L5_BTC5M_FB_LOCKIN_TRIGGER=<loss/ct>: the opening taker recovery's trigger also opens when the existing,
   unchanged plan is ok at an all-in loss per contract <= the value. Live 00:50Z: plan ok at -0.0165/ct at
   t 103.5 s, trigger waited, the window stranded (-0.325). S02/S03, R01/R02.

Book values are the live STEP `pricing` books (redacted Railway export, not committed), priced through the
production planner `TO.plan_light_partial` with the live terms (pair cap 1.15, all-in ceiling 1.15,
0.08/ct, 0.04 cumulative, venue fee rounding, 0 slippage ticks). Quotes only: nothing here claims a fill.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_taker_open as TO
from tests.test_l5_btc5m_execution import (  # noqa: F401  (pytest fixtures)
    FIRST, MARKET, armed, clean_env, opened, rig)

UP, DOWN = "UP", "DOWN"
LIVE_CFG = {"pair_cap": D("1.15"), "max_open_loss_usd": D("0.04"), "pair_ceiling_all_in": D("1.15")}
LIVE_TRIGGER = {"fb_move_ticks": 20, "fb_wait_s": 30}
LK = MH.FB_LOCKIN_TRIGGER_ENV


def plan(heavy_side, heavy_avg, up_bid, up_ask, gap="0.5", spent="0"):
    light = DOWN if heavy_side == UP else UP
    bk = {"bid": D(up_bid), "ask": D(up_ask), "bid_shares": D("400"), "ask_shares": D("400")}
    return TO.plan_light_partial(
        book=bk, cfg=LIVE_CFG, light=light, gap=D(gap), heavy_avg=D(heavy_avg), room_usd=D("0.80"),
        coef=D("0.11"), slip_ticks=0, haircut=X.TAKER_DEPTH_HAIRCUT, min_qty=X.MIN_QTY,
        risk_ok=lambda legs: (True, None), spent_usd=D(spent), venue_rounding=True, per_contract=D("0.08"))


# ------------------------------------------------------------------ lock-in trigger: parsing
def test_lockin_switch_parses_fail_closed():
    assert MH.lockin_trigger_max_loss({}) is None
    assert MH.lockin_trigger_max_loss({LK: ""}) is None
    for bad in ("x", "ON", "0.09", "-0.06", "NaN", "Infinity", "٠"):
        assert MH.lockin_trigger_max_loss({LK: bad}) is None, bad
    assert MH.lockin_trigger_max_loss({LK: "0.00"}) == D("0")
    assert MH.lockin_trigger_max_loss({LK: " 0.08 "}) == D("0.08")
    assert MH.lockin_trigger_max_loss({LK: "-0.05"}) == D("-0.05")


def test_lockin_refusal_reasons():
    ok = {"ok": True, "loss_per_contract": "-0.0165"}
    assert MH.lockin_trigger(None, ok)[1]["why"] == "LOCKIN_OFF"
    assert MH.lockin_trigger(D("0"), {"ok": False, "loss_per_contract": "-0.5"})[1]["why"] == "PLAN_NOT_OK"
    assert MH.lockin_trigger(D("0"), {"ok": True})[1]["why"] == "LOSS_PER_CONTRACT_UNREADABLE"
    assert MH.lockin_trigger(D("0"), {"ok": True, "loss_per_contract": "x"})[1]["why"] == \
        "LOSS_PER_CONTRACT_UNREADABLE"
    assert MH.lockin_trigger(D("0"), {"ok": True, "loss_per_contract": "0.0001"})[1]["why"] == "ABOVE_LOCKIN"
    hit, doc = MH.lockin_trigger(D("0"), ok)
    assert hit and doc["why"] is None and doc["loss_per_contract"] == "-0.0165"
    assert MH.lockin_trigger(D("0"), {"ok": True, "loss_per_contract": "0"})[0]   # break-even counts


# ------------------------------------------------------------------ 00:50Z reconstruction (production planner)
def test_0050z_planner_reproduces_the_live_plans():
    # t 75.7 (first fill UP 0.5 @0.65 seen): DOWN 0.41 -> 0.0866/ct > 0.08
    p = plan(UP, "0.65", "0.59", "0.60")
    assert not p["ok"] and p["why"] == "LOSS_ABOVE_PER_CONTRACT" and p["loss_per_contract"] == "0.0866"
    # t 84.5 / 90.7: pair ceiling then light above cap (1.15 - 0.65 = 0.50)
    assert plan(UP, "0.65", "0.50", "0.51")["why"] == "PAIR_ABOVE_CEILING_ALL_IN"
    assert plan(UP, "0.65", "0.49", "0.50")["why"] == "LIGHT_ABOVE_CAP"
    # t 103.5: DOWN 0.31 -> ok at -0.0165/ct (all-in 0.9835: a locked gain); live: WAIT_TRIGGER
    p = plan(UP, "0.65", "0.69", "0.70")
    assert p["ok"] and p["limit"] == "0.31" and p["loss_per_contract"] == "-0.0165"
    assert p["pair_all_in"] == "0.9835"
    # t 109.7: DOWN 0.32 -> ok at -0.0061/ct; live CROSS -> cancel first -> sent at 0.32, unfilled
    p = plan(UP, "0.65", "0.68", "0.69")
    assert p["ok"] and p["limit"] == "0.32" and p["loss_per_contract"] == "-0.0061"
    # t 120.9 (after RETRIES_EXHAUSTED): DOWN 0.39 still ok at 0.0662/ct -- a retry the live config (1) forbade
    p = plan(UP, "0.65", "0.61", "0.62")
    assert p["ok"] and p["loss_per_contract"] == "0.0662"


def test_0050z_existing_trigger_waited_and_lockin_opens():
    trig, doc = MH.fallback_trigger(cfg=LIVE_TRIGGER, book={"bid": D("0.69"), "ask": D("0.70")}, light=DOWN,
                                    resting_px=[D("0.30")], elapsed_s=D("27.8"))
    assert not trig and doc["moved_ticks"] == 0          # live verdict WAIT_TRIGGER
    p = plan(UP, "0.65", "0.69", "0.70")
    assert MH.lockin_trigger(MH.lockin_trigger_max_loss({LK: "0.00"}), p)[0]
    # the r9 first-fill taker hook (pair all-in <= 0.98) would NOT have opened it: 0.9835 > 0.98
    from src import l5_btc5m_winwin_seed as WW
    prm = dict(WW.surplus_params(), ff_taker=WW.ONE) if WW.surplus_params() != WW.INVALID else None
    if prm is not None:
        o, d = WW.first_fill_taker(side=DOWN, qty={UP: D("0.5"), DOWN: D(0)}, cost={UP: D("0.325"), DOWN: D(0)},
                                   book={"bid": D("0.69"), "ask": D("0.70")}, q=D("0.5"), prm=prm)
        assert o is None and d["why"] == "PAIR_ABOVE_CEILING"


@pytest.mark.parametrize("window,heavy,avg,bid,ask,lpc", [
    # every other feasible WAIT_TRIGGER of the campaign: waiting then gave a cheaper completion
    ("0035z t37.7", UP, "0.78", "0.77", "0.78", "0.0295"),
    ("0040z t87.8", UP, "0.84", "0.84", "0.85", "0.0148"),
    ("0055z t53.4", UP, "0.19", "0.13", "0.14", "0.0724"),
])
def test_lockin_at_zero_leaves_the_other_waits_alone(window, heavy, avg, bid, ask, lpc):
    p = plan(heavy, avg, bid, ask)
    #: `lpc` is the exact-fee reconstruction (REPORT); the planner's venue fee rounding only raises it
    assert p["ok"] and D(p["loss_per_contract"]) >= D(lpc) > 0, window
    hit, doc = MH.lockin_trigger(D("0"), p)
    assert not hit and doc["why"] == "ABOVE_LOCKIN"


def test_lockin_never_widens_a_gate():
    # the trigger reads the plan; a refused plan stays refused whatever the threshold
    for bid, ask in (("0.59", "0.60"), ("0.49", "0.50"), ("0.50", "0.51")):
        p = plan(UP, "0.65", bid, ask)
        assert not p["ok"] and not MH.lockin_trigger(D("0.08"), p)[0]
    # cumulative allowance: an earlier attempt charged at its limit still binds (pending exposure)
    p = plan(UP, "0.65", "0.61", "0.62", spent="0.04")
    assert not p["ok"] and p["why"] == "LOSS_ABOVE_MAX"
    assert not MH.lockin_trigger(D("0.08"), p)[0]


# ------------------------------------------------------------------ order-read retry (executor path)
def test_read_retry_off_is_unchanged(rig, armed, monkeypatch):
    monkeypatch.delenv(X.ORDER_READ_RETRY_ENV, raising=False)
    opened(rig)
    rig.venue.read_error["v1"] = 1
    rep = rig.tick().step(bid="0.61", ask="0.63")
    (coid, row), = rig.ex.orders().items()
    assert row["state"] == X.UNCERTAIN and "read_retries" not in row
    assert rep["halted_reason"] == "ORDER_UNCERTAIN:%s:ORDER_READ_FAILED:ConnectionError" % coid
    assert len(rig.venue.sent) == 1


def test_read_retry_recovers_without_halt_or_resend(rig, armed, monkeypatch):
    monkeypatch.setenv(X.ORDER_READ_RETRY_ENV, "ON")
    waits = []
    rig.ex._read_retry_sleep = waits.append                     # noqa: SLF001
    opened(rig)
    rig.venue.read_error["v1"] = 2
    rig.venue.fill("v1")                                        # filled at the venue meanwhile
    before = rig.venue.reads["v1"]
    rep = rig.tick().step(bid="0.61", ask="0.63")
    (coid, row), = [(c, r) for c, r in rig.ex.orders().items() if r.get("venue_order_id") == "v1"]
    assert rep["halted_reason"] is None and row["state"] != X.UNCERTAIN
    assert row["read_retries"][0] == {"failed": ["ConnectionError", "ConnectionError"], "recovered": True}
    assert waits[:2] == [0.25, 0.5]
    assert rig.venue.reads["v1"] - before >= 3
    # the fill is booked exactly once and nothing was re-submitted
    assert rig.ex.inventory(MARKET)["UP"]["qty"] == FIRST[2]
    coids = [s["client_order_id"] for s in rig.venue.sent]
    assert coids.count(coid) == 1
    rig.tick().step(bid="0.61", ask="0.63")
    assert rig.ex.inventory(MARKET)["UP"]["qty"] == FIRST[2]


def test_read_retry_exhausted_still_fails_closed(rig, armed, monkeypatch):
    monkeypatch.setenv(X.ORDER_READ_RETRY_ENV, "ON")
    waits = []
    rig.ex._read_retry_sleep = waits.append                     # noqa: SLF001
    opened(rig)
    rig.venue.read_error["v1"] = 1 + len(X.ORDER_READ_RETRY_BACKOFF_S)
    rep = rig.tick().step(bid="0.61", ask="0.63")
    (coid, row), = rig.ex.orders().items()
    assert row["state"] == X.UNCERTAIN
    assert rep["halted_reason"] == "ORDER_UNCERTAIN:%s:ORDER_READ_FAILED:ConnectionError" % coid
    assert rep["placed"] == [] and len(rig.venue.sent) == 1
    assert row["read_retries"][-1]["recovered"] is False
    assert waits == list(X.ORDER_READ_RETRY_BACKOFF_S)
    # the halt lifts only on a clean read, as before
    rep = rig.tick().step()
    assert rep["halted_reason"] is None and rig.ex.orders()[coid]["state"] == X.LIVE


def test_read_retry_never_retries_an_incoherent_answer(rig, armed, monkeypatch):
    monkeypatch.setenv(X.ORDER_READ_RETRY_ENV, "ON")
    rig.ex._read_retry_sleep = lambda s: (_ for _ in ()).throw(AssertionError("slept"))  # noqa: SLF001
    opened(rig)
    calls = []

    def bad(oid):
        calls.append(oid)
        return {"state": "ORDER_STATE_NEW", "cumQuantity": "0.50"}   # > qty
    monkeypatch.setattr(rig.venue, "order", bad)
    got = rig.ex.poll()
    assert len(got["uncertain"]) == 1 and calls == ["v1"]
    assert rig.ex.halted_reason.startswith("ORDER_UNCERTAIN")


def test_read_error_tag_carries_status():
    class E(Exception):
        code = 404
    assert X.read_error_tag(E()) == "E:404"
    assert X.read_error_tag(ConnectionError()) == "ConnectionError"
    assert not X.order_read_retry_on({X.ORDER_READ_RETRY_ENV: "on"})
    assert X.order_read_retry_on({X.ORDER_READ_RETRY_ENV: "ON"})


# ------------------------------------------------------------------ lock-in trigger on the production path (SIM)
#: Production runner + executor over a SYNTHETIC book shaped like ww3 00:50Z (UP leg fills, the DOWN offer
#: briefly drops to a break-even lock, then runs away). Harness: tests/test_l5_btc5m_ww_open_taker.py
#: (WW open-taker recovery terms, cap 1.15; per-contract 0.08). SIMULATED: a marketable limit fills only when
#: that step's recorded offer is at or under its limit. Mechanism evidence only.
LK_STEPS = [[0.0, "0.4300", "0.4400", 0.5, 0], [20.0, "0.4300", "0.4400", 0.5, 0],
            [25.0, "0.4000", "0.4100", 0.48, 0], [30.0, "0.5200", "0.5300", 0.55, 0],
            [40.0, "0.3000", "0.3100", 0.4, 0], [250.0, "0.0100", "0.0200", 0.1, 0]]
PCL_ENV = {"L5_BTC5M_OPEN_TAKER_MAX_LOSS_PER_CONTRACT": "0.08"}


def _lk_run(tmp_path, monkeypatch, lk=None, nofill_taker=False):
    from tests import test_l5_btc5m_completion_payoff as P
    from tests import test_l5_btc5m_early_recovery as E
    from tests import test_l5_btc5m_execution as T5
    monkeypatch.setitem(P.FX["incidents"], "ww3_lockin_synthetic",
                        {"steps": LK_STEPS, "fills": [[20.0, UP, "0.38", "0.5"]]})
    if nofill_taker:
        real = T5.Venue.fill

        def fill(self, oid, qty=None):
            if self.by_oid[oid].get("post_only") is False:
                return None          # the crossing order never fills
            return real(self, oid, qty)
        monkeypatch.setattr(T5.Venue, "fill", fill)
    e = dict(PCL_ENV)
    if lk is not None:
        e[LK] = lk
    return E._run(tmp_path, monkeypatch, "ww3_lockin_synthetic", e)


def _takers(sim):
    from tests import test_l5_btc5m_ww_open_taker as W
    return [(s["side"], str(D(str(s["price"])).normalize()), str(s["qty"])) for s in W.takers(sim)]


def _fbs(sim):
    from tests import test_l5_btc5m_ww_open_taker as W
    return W.fb(sim)


def test_sim_lockin_off_and_invalid_are_identical(tmp_path, monkeypatch):
    off = _lk_run(tmp_path, monkeypatch)
    for bad in ("x", "0.09", ""):
        sim = _lk_run(tmp_path, monkeypatch, bad)
        assert sim.ev == off.ev
        assert not any("lockin_trigger" in (f.get("eval") or {}) for f in _fbs(sim))
    #: OFF: the first feasible step waits (moved 0, elapsed 0 < 20) and the cross comes by move, dearer
    assert _takers(off) == [(DOWN, "0.61", "0.50")]


def test_sim_lockin_crosses_on_the_break_even_step(tmp_path, monkeypatch):
    on = _lk_run(tmp_path, monkeypatch, "0.00")
    assert _takers(on) == [(DOWN, "0.58", "0.50")]
    f, = [f for f in _fbs(on) if f.get("attempt")]
    assert f["eval"]["by_lockin"] is True and f["eval"]["verdict"] == "CROSS"
    assert D(f["plan"]["loss_per_contract"]) <= 0
    assert D(f["plan"]["pair_all_in"]) <= D("1.00")
    assert on.limits == _lk_run(tmp_path, monkeypatch).limits         # no limit changed
    #: the cross followed the exact-id withdrawal of the resting DOWN maker
    i = [k for k, e in enumerate(on.ev) if e[0] == "SEND" and e[5] is False][0]
    assert on.ev[i - 1][0] == "CANCEL" and on.ev[i - 1][2] == DOWN


def test_sim_lockin_taker_never_fills_is_bounded(tmp_path, monkeypatch):
    sim = _lk_run(tmp_path, monkeypatch, "0.00", nofill_taker=True)
    #: one crossing, unfilled; remainder cancelled; no second taker (live retries = 0 in this harness)
    assert _takers(sim) == [(DOWN, "0.58", "0.50")]
    assert sim.inv[DOWN]["qty"] == 0 and sim.inv[UP]["qty"] == D("0.5")
    outs = [f.get("outcome") for f in _fbs(sim)]
    assert "NONE" in outs and any(str(o).startswith("HANDED_OVER") for o in outs)
    assert not sim.venue.open_orders() or all(
        o.get("clientOrderId") for o in sim.venue.open_orders())
    #: the unfilled taker is terminal at the venue (cancelled), never left resting at a crossing price
    cr = [oid for oid, it in sim.venue.by_oid.items() if it.get("post_only") is False]
    assert cr and all(oid in sim.venue.retired for oid in cr)


def test_sim_lockin_preserves_earlier_incidents(tmp_path, monkeypatch):
    """R05: the recorded 01:15Z / 01:40Z / 00:50Z (2026-12-12) incident paths are byte-identical with the
    lock-in at 0.00; the 00:50Z late maker completion (pair 0.90) is kept (its feasible waits were at
    +0.02 and +0.01/ct: ABOVE_LOCKIN)."""
    from tests import test_l5_btc5m_early_recovery as E
    for name in ("0115z", "0140z", "0050z"):
        off = E._run(tmp_path, monkeypatch, name, dict(PCL_ENV))
        on = E._run(tmp_path, monkeypatch, name, dict(PCL_ENV, **{LK: "0.00"}))
        assert on.ev == off.ev and E._sig(on) == E._sig(off), name
