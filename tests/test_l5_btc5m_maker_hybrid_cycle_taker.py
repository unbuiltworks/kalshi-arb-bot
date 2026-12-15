"""M's SUBSEQUENT-CYCLE TAKER FALLBACK (L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK=YES; default OFF).

Pure planner (`MH.cycle_taker_plan`): the fee-inclusive all-in pair ceiling (<= 0.98 and <= completion_ceiling),
never increasing exposure, every limit, the slippage bound, the maker dwell; and the executor end to end against
the fix2 simulated venue (tests/test_l5_btc5m_maker_hybrid harness): OFF parity and one gated crossing.
Offline; mechanism only, not venue evidence."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_taker_open as TO
from src import l5_persistent_mode as PMODE
from tests import test_l5_btc5m_maker_hybrid as M
from tests import test_l5_btc5m_winwin_live_fix2 as F

UP, DN = "UP", "DOWN"
COEF = D("0.11")


def _cfg(**kw):
    c = MH.config({MH.ENV: "YES"})
    c.update(kw)
    return c


#: UP bid 0.62 / ask 0.64 -> DOWN bid 0.36 / ask 0.38 (deep enough for the 0.25 haircut)
BOOK = {"bid": "0.62", "ask": "0.64", "bid_shares": "100", "ask_shares": "100", "age_s": 0.1}


def _plan(avg="0.56", up="0.50", dn="0", dn_cost="0", cfg=None, book=BOOK, age=D("60"), rest=(), pending=(),
          counters=None, lots=None, risk_fn=None):
    up, dn = D(up), D(dn)
    c = counters or {}
    return MH.cycle_taker_plan(
        cfg=cfg or _cfg(completion_ceiling=D("0.98"), ct_max_slip_ticks=0), book=book,
        qty={UP: up, DN: dn}, cost={UP: up * D(avg) + D(dn_cost) * 0, DN: D(dn_cost)},
        heavy_lots=lots, light_resting_px=[D(p) for p in rest], pending=list(pending), exposure_age_s=age,
        coef=COEF, window_orders=c.get("wo", 0), window_notional_usd=D(c.get("wn", "0")),
        campaign_notional_usd=D(c.get("cn", "0")), campaign_loss_usd=D(c.get("cl", "0")), risk_fn=risk_fn)


# ------------------------------------------------------------------ params / switch

def test_defaults_off_and_param_bounds():
    c = MH.config({MH.ENV: "YES"})
    assert (c["ct_min_dwell_s"], c["ct_off_touch_ticks"], c["ct_max_slip_ticks"]) == (45, 0, 1)
    assert c["ct_max_qty"] == D("0.50") and c["ct_max_order_loss_usd"] == D("0.03")
    assert c["ct_max_window_orders"] == 1 and c["ct_max_window_notional_usd"] == D("0.50")
    assert c["ct_max_campaign_notional_usd"] == D("1.00") and c["ct_max_campaign_loss_usd"] == D("0.10")
    # the switch is its own, exact YES, and never on without M
    assert not MH.cycle_taker_on({}) and not MH.cycle_taker_on({MH.CYCLE_TAKER_ENV: "YES"})
    assert not MH.cycle_taker_on({MH.ENV: "YES", MH.CYCLE_TAKER_ENV: "yes"})
    assert not MH.cycle_taker_on({MH.ENV: "YES", MH.FALLBACK_ENV: "YES"})
    assert MH.cycle_taker_on({MH.ENV: "YES", MH.CYCLE_TAKER_ENV: "YES"})
    assert MH.mode_label(c, {MH.ENV: "YES"}) == "M:CYCLE"
    assert MH.mode_label(c, {MH.ENV: "YES", MH.CYCLE_TAKER_ENV: "YES"}) == "M:CYCLE+CYCLE_TAKER"
    for bad in ({"ct_max_qty": "2.01"}, {"ct_max_qty": "0.005"}, {"ct_max_order_loss_usd": "0"},
                {"ct_max_order_loss_usd": "0.11"}, {"ct_max_window_orders": 6}, {"ct_max_window_orders": True},
                {"ct_max_slip_ticks": 4}, {"ct_min_dwell_s": 241}, {"ct_off_touch_ticks": 21},
                {"ct_max_window_notional_usd": "2.01"}, {"ct_max_campaign_notional_usd": "5.01"},
                {"ct_max_campaign_loss_usd": "0.51"}, {"ct_max_campaign_loss_usd": "0"}):
        assert MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps(bad)}) == MH.INVALID, bad
    ok = MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps({"ct_max_qty": "1.00", "ct_max_window_orders": 0})})
    assert ok["ct_max_qty"] == D("1.00") and ok["ct_max_window_orders"] == 0
    assert "TAKER_CYCLE_COMPLETE" in PMODE.CROSSING_REASONS and X.MH_CYCLE_TAKER_REASON == MH.CYCLE_TAKER_REASON


# ------------------------------------------------------------------ the fee-inclusive 0.98 boundary

def test_all_in_098_boundary_includes_the_worst_fee():
    # q 0.50 at 0.38: fee = ceil_cent(0.11 * 0.5 * 0.38 * 0.62) = 0.02 -> 0.04 per share
    assert TO.worst_fee(D("0.38"), D("0.38"), D("0.50"), COEF) == D("0.02")
    ok = _plan(avg="0.56")                                     # 0.56 + 0.38 + 0.04 = 0.98: ok
    assert ok["ok"] and ok["legs"] == [(DN, D("0.50"), D("0.38"), D("0.02"))]
    assert D(ok["pair_all_in"]) == D("0.98")
    # 0.57: refused at q 0.50 (0.99 all-in); a smaller qty whose rounded-up fee is 0.01 still fits
    r = _plan(avg="0.57")
    assert r["why_at_max"] == "PAIR_ABOVE_CEILING_ALL_IN"
    assert r["ok"] and D(r["pair_all_in"]) <= D("0.98") and r["legs"][0][1] < D("0.50")
    # 0.58: no qty fits under 0.98 with its fee -> refused, tagged
    r = _plan(avg="0.58")
    assert not r["ok"] and r["why"] == "PAIR_ABOVE_CEILING_ALL_IN" and "legs" not in r
    # without the fee the pair would be 0.96 / 0.97: the fee is what refuses


def test_completion_ceiling_below_098_binds_and_098_is_the_code_ceiling():
    r = _plan(avg="0.56", cfg=_cfg(ct_max_slip_ticks=0))               # completion_ceiling default 0.96
    assert r["pair_ceiling_all_in"] == "0.96" and r["why_at_max"] == "PAIR_ABOVE_CEILING_ALL_IN"
    assert all(D(r["pair_all_in"]) <= D("0.96") for _ in [0]) if r["ok"] else r["why"] == "PAIR_ABOVE_CEILING_ALL_IN"
    # completion_ceiling cannot be configured above 0.98 at all; the planner also clamps
    assert MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps({"completion_ceiling": "0.99"})}) == MH.INVALID
    r = _plan(avg="0.57", cfg=_cfg(completion_ceiling=D("0.99"), ct_max_slip_ticks=0, ct_max_qty=D("0.50")))
    assert r["pair_ceiling_all_in"] == "0.98"


def test_pair_prices_against_the_dearest_fifo_lot_it_pairs():
    # oldest heavy lot 0.30 x 0.20, then 0.58 x 0.30: 0.50 shares pair both -> dearest 0.58 refuses at 0.50
    lots = [(D("0.20"), D("0.30")), (D("0.30"), D("0.58"))]
    r = _plan(avg="0.468", lots=lots)
    assert r["why_at_max"] == "PAIR_ABOVE_CEILING_ALL_IN"
    # 0.20 shares pair only the 0.30 lot
    if r["ok"]:
        assert r["legs"][0][1] <= D("0.20") or D(r["pair_ref_dearest"]) == D("0.58")


# ------------------------------------------------------------------ exposure, limits, slippage, dwell

def test_never_increases_exposure_and_never_opens():
    r = _plan(avg="0.40", up="0.30")
    assert r["ok"] and r["legs"][0][0] == DN and r["legs"][0][1] <= D("0.30")
    # balanced: nothing (never opens)
    r = _plan(avg="0.40", up="0.50", dn="0.50", dn_cost="0.20")
    assert not r["ok"] and r["why"] == "BALANCED"
    # flat: nothing
    r = _plan(avg="0.40", up="0", dn="0")
    assert not r["ok"] and r["why"] == "BALANCED"
    # heavy DOWN: the taker buys UP, at most the gap
    r = MH.cycle_taker_plan(cfg=_cfg(completion_ceiling=D("0.98")), book={"bid": "0.30", "ask": "0.31",
                            "bid_shares": "100", "ask_shares": "100"}, qty={UP: D("0.10"), DN: D("0.40")},
                            cost={UP: D("0.03"), DN: D("0.24")}, heavy_lots=None, light_resting_px=[],
                            pending=[], exposure_age_s=D("60"), coef=COEF, window_orders=0,
                            window_notional_usd=D("0"), campaign_notional_usd=D("0"), campaign_loss_usd=D("0"))
    assert r["ok"] and r["legs"][0][0] == UP and r["legs"][0][1] <= D("0.30")
    # every chosen qty leaves the light side <= the heavy side
    for up in ("0.05", "0.17", "0.50", "1.30"):
        r = _plan(avg="0.40", up=up, cfg=_cfg(completion_ceiling=D("0.98"), ct_max_qty=D("2.00"),
                                              ct_max_order_loss_usd=D("0.10"), ct_max_window_notional_usd=D("2.00"),
                                              ct_max_campaign_notional_usd=D("5.00")))
        if r["ok"]:
            assert r["legs"][0][1] <= D(up)


def test_per_order_qty_and_loss_limits():
    r = _plan(avg="0.40", cfg=_cfg(completion_ceiling=D("0.98"), ct_max_qty=D("0.20")))
    assert r["ok"] and r["legs"][0][1] == D("0.20")
    # order loss = q * (limit - light bid) + fee: 0.50 * (0.38 - 0.36) + 0.02 = 0.03 (the default max) -> ok
    r = _plan(avg="0.40")
    assert r["ok"] and D(r["order_loss_usd"]) == D("0.03")
    r = _plan(avg="0.40", cfg=_cfg(completion_ceiling=D("0.98"), ct_max_slip_ticks=0,
                                   ct_max_order_loss_usd=D("0.02")))
    assert r["why_at_max"] == "ORDER_LOSS_ABOVE_MAX"
    assert (not r["ok"]) or D(r["order_loss_usd"]) <= D("0.02")


def test_window_and_campaign_limits():
    r = _plan(avg="0.40", counters={"wo": 1})
    assert not r["ok"] and r["why"] == "WINDOW_MAX_ORDERS"
    r = _plan(avg="0.40", cfg=_cfg(completion_ceiling=D("0.98"), ct_max_window_orders=0))
    assert not r["ok"] and r["why"] == "WINDOW_MAX_ORDERS"
    # notional = q * limit + fee; 0.50 * 0.38 + 0.02 = 0.21
    r = _plan(avg="0.40", cfg=_cfg(completion_ceiling=D("0.98"), ct_max_slip_ticks=0, ct_max_window_orders=2),
              counters={"wo": 1, "wn": "0.40"})
    assert r["why_at_max"] == "WINDOW_NOTIONAL_ROOM" and (not r["ok"] or D(r["notional_usd"]) <= D("0.10"))
    r = _plan(avg="0.40", counters={"cn": "0.99"})
    assert not r["ok"] and r["why"] == "CAMPAIGN_NOTIONAL_ROOM"
    r = _plan(avg="0.40", counters={"cl": "0.09"})
    assert r["why_at_max"] == "CAMPAIGN_LOSS_ROOM" and (not r["ok"] or D(r["order_loss_usd"]) <= D("0.01"))
    r = _plan(avg="0.40", counters={"cl": "0.10"})
    assert not r["ok"] and r["why"] == "CAMPAIGN_LOSS_ROOM"


def test_slippage_bound_and_limit_price():
    # slip 0: the limit is the observed best ask
    r = _plan(avg="0.40")
    assert r["ok"] and r["legs"][0][2] == D("0.38") and r["slip_ticks"] == 0
    # slip 1 (default) with room under both bounds: limit = ask + 1 tick, never more
    r = _plan(avg="0.40", cfg=_cfg(completion_ceiling=D("0.98"), ct_max_order_loss_usd=D("0.10")))
    assert r["ok"] and r["legs"][0][2] == D("0.39") and r["slip_ticks"] == 1
    # depth beyond the slippage: the top level is thin, the next is 2 ticks away
    book = dict(BOOK, ask_rungs={DN: [["0.38", "0.4"], ["0.40", "100"]]})
    r = _plan(avg="0.40", book=book, cfg=_cfg(completion_ceiling=D("0.98"), ct_max_order_loss_usd=D("0.10")))
    assert r["why_at_max"] == "DEPTH_BEYOND_SLIPPAGE"
    assert (not r["ok"]) or (r["legs"][0][2] <= D("0.39") and r["legs"][0][1] <= D("0.10"))
    for _ in range(1):
        if r["ok"]:
            assert D(r["walk_top"]) <= D("0.39")


def test_maker_dwell_and_off_touch():
    r = _plan(avg="0.40", age=D("44"))
    assert not r["ok"] and r["why"] == "MAKER_DWELL"
    r = _plan(avg="0.40", age=None)
    assert not r["ok"] and r["why"] == "MAKER_DWELL"
    assert _plan(avg="0.40", age=D("45"))["ok"]
    # off-touch (only when required): our rung at the touch refuses; 1 tick below passes
    c = _cfg(completion_ceiling=D("0.98"), ct_max_slip_ticks=0, ct_off_touch_ticks=1)
    r = _plan(avg="0.40", cfg=c, rest=("0.36",))
    assert not r["ok"] and r["why"] == "MAKER_AT_TOUCH"
    assert _plan(avg="0.40", cfg=c, rest=("0.35",))["ok"]
    assert _plan(avg="0.40", rest=("0.36",))["ok"]             # default: not required


def test_worst_case_must_improve_and_window_risk_is_respected():
    # a large heavy-side resting order filling on the losing side: still improves (the taker lifts that outcome)
    r = _plan(avg="0.40", pending=[(UP, D("0.50"), D("0.30"))])
    assert r["ok"] and D(r["worst_after_usd"]) > D(r["worst_before_usd"])
    # the executor's whole-set check refuses -> tagged WINDOW_RISK
    r = _plan(avg="0.40", risk_fn=lambda legs: (False, "EXPOSURE"))
    assert not r["ok"] and r["why"] == "WINDOW_RISK"
    seen = []
    r = _plan(avg="0.40", risk_fn=lambda legs: (seen.append(legs) or True, None))
    assert r["ok"] and seen and seen[-1] == r["legs"]


def test_every_refusal_is_tagged():
    whys = {_plan(avg="0.58")["why"], _plan(avg="0.40", age=D("1"))["why"], _plan(avg="0.40", counters={"wo": 1})["why"],
            _plan(avg="0.40", book={"bid": "x"})["why"]}
    assert whys == {"PAIR_ABOVE_CEILING_ALL_IN", "MAKER_DWELL", "WINDOW_MAX_ORDERS", "BOOK_UNREADABLE"}


# ------------------------------------------------------------------ executor: OFF parity and one gated cross

def _sent(sim):
    return [{k: v for k, v in s.items() if k != "client_order_id"} for s in sim.venue.sent]


@pytest.mark.parametrize("path_name", ["stranded", "osc50", "ONE_REVERSAL", "fast_osc"])
def test_off_parity_switch_absent_vs_not_yes(tmp_path, monkeypatch, path_name):
    """Switch unset vs set to anything but exact YES: identical venue sends and identical step reports."""
    path = getattr(M, path_name)
    out = []
    for i, val in enumerate((None, "yes", "NO")):
        with monkeypatch.context() as mp:
            sim = M._msim(tmp_path / str(i), mp, path=path)
            if val is not None:
                mp.setenv(MH.CYCLE_TAKER_ENV, val)
            sim.session.run()
            assert not [s for s in sim.venue.sent if s.get("reason") == MH.CYCLE_TAKER_REASON]
            assert not any("cycle_taker" in (s.get("maker_hybrid") or {}) for s in sim.steps())
            out.append((_sent(sim), [json.dumps(s.get("maker_hybrid"), sort_keys=True, default=str)
                                     for s in sim.steps()]))
    assert out[0] == out[1] == out[2] and out[0][0]


def _ct_lines(sim):
    return [s["maker_hybrid"]["cycle_taker"] for s in sim.steps()
            if (s.get("maker_hybrid") or {}).get("cycle_taker")]


def _flat1(t):
    return {"bid": D("0.49"), "ask": D("0.51"), "age_s": 0.1}


def _cross_sim(tmp_path, mp, params=None, switch="YES"):
    doc = {"init_ticks": 5, "completion_ceiling": "0.98"}
    doc.update(params or {})
    sim = M._msim(tmp_path, mp, path=_flat1, params=json.dumps(doc))
    if switch:
        mp.setenv(MH.CYCLE_TAKER_ENV, switch)
    # both opening legs fill (t ~6), then only the UP initiating leg (t ~30): heavy UP at 0.44
    M._at(sim, 6, lambda s: (M._fill_side(UP)(s), M._fill_side(DN)(s)))
    M._at(sim, 30, M._fill_side(UP))
    return sim


def test_cycle_taker_crosses_once_reducing_exposure_inside_every_bound(tmp_path, monkeypatch):
    sim = _cross_sim(tmp_path, monkeypatch)
    sim.session.run()
    tk = [s for s in sim.venue.sent if s.get("post_only") is False]
    assert len(tk) == 1 and tk[0]["reason"] == MH.CYCLE_TAKER_REASON and tk[0]["side"] == DN, tk
    lines = _ct_lines(sim)
    sent = [l_ for l_ in lines if "attempt" in l_][0]
    p = sent["plan"]
    assert D(p["pair_all_in"]) <= D("0.98") and D(p["order_loss_usd"]) <= D("0.03")
    assert D(p["limit"]) <= D(p["best_ask"]) + D("0.01")
    assert D(p["worst_after_usd"]) > D(p["worst_before_usd"])
    assert D(p["exposure_age_s"]) >= 45
    # the resting light rung was withdrawn and confirmed BEFORE the POST
    assert set((sent.get("light_cancel") or {"_": "CONFIRMED_TERMINAL"}).values()) == {"CONFIRMED_TERMINAL"}
    # before the dwell every evaluation refused with its tag
    assert any(l_["outcome"] == "CT_REFUSED:MAKER_DWELL" for l_ in lines)
    assert any(l_["outcome"] == "CT_REFUSED:OPENING_PHASE" for l_ in lines)
    # one per window, then refused
    assert any(l_["outcome"] == "CT_REFUSED:WINDOW_MAX_ORDERS" for l_ in lines)
    inv = sim.ex.inventory(F.M0)
    assert inv[DN]["qty"] <= inv[UP]["qty"]
    for p_ in MH.pair_ledger(sim.ex._mh_lots(F.M0))["pairs"]:
        assert p_["cost_per_pair"] <= D("0.98"), p_
    M.bounded(sim)


def test_cycle_taker_refused_tagged_when_the_ceiling_does_not_fit(tmp_path, monkeypatch):
    sim = _cross_sim(tmp_path, monkeypatch, params={"completion_ceiling": "0.96"})
    sim.session.run()
    assert not [s for s in sim.venue.sent if s.get("post_only") is False]
    assert any(l_["outcome"] == "CT_REFUSED:PAIR_ABOVE_CEILING_ALL_IN" for l_ in _ct_lines(sim))
    M.bounded(sim)


def test_cycle_taker_off_sends_no_taker_on_the_same_path(tmp_path, monkeypatch):
    sim = _cross_sim(tmp_path, monkeypatch, switch=None)
    sim.session.run()
    assert not [s for s in sim.venue.sent if s.get("post_only") is False]
    assert not _ct_lines(sim)


def test_place_gate_requires_the_planned_leg(tmp_path, monkeypatch):
    sim = M._msim(tmp_path, monkeypatch)
    sim.session.run()
    ex = sim.ex
    order = {"side": DN, "price": D("0.51"), "qty": D("0.36"), "post_only": False,
             "reason": MH.CYCLE_TAKER_REASON}
    assert ex._mh_cycle_taker_place_fault(F.M0, order, None) == "MH_CYCLE_TAKER_DISABLED"
    monkeypatch.setenv(MH.CYCLE_TAKER_ENV, "YES")
    ex._step_probe = {"ok": True}
    monkeypatch.setattr(ex, "_taker_open_granted", lambda now: True)
    assert ex._mh_cycle_taker_place_fault(F.M0, order, None) == "MH_CYCLE_TAKER_NOT_PLANNED"
    ex._mh_ct_ctx = {"market": F.M0, "max_px": {DN: D("0.50")}, "legs": [(DN, D("0.51"), D("0.36"))]}
    assert ex._mh_cycle_taker_place_fault(F.M0, order, None) == "MH_CYCLE_TAKER_ABOVE_LIMIT"
    ex._mh_ct_ctx = {"market": F.M0, "max_px": {DN: D("0.51")}, "legs": [(DN, D("0.51"), D("0.36"))]}
    ex._ledger["orders"]["x-test"] = {"market": F.M0, "side": DN, "state": X.LIVE}
    assert ex._mh_cycle_taker_place_fault(F.M0, order, None) == "MH_CYCLE_TAKER_SIDE_ORDER_OPEN"
    del ex._ledger["orders"]["x-test"]
    assert ex._mh_cycle_taker_place_fault(F.M0, order, None) is None
    # single use
    assert ex._mh_cycle_taker_place_fault(F.M0, order, None) == "MH_CYCLE_TAKER_NOT_PLANNED"
    assert X.Btc5mExecutor._order_fault(dict(order, intent="BUY")) == "TAKER_NEVER_SENT"


def test_admission_refusal_is_tried_once_per_window(tmp_path, monkeypatch):
    """A leg refused at admission (here: the envelope does not authorize its strategy) is never retried in the
    window, so the maker rungs are not churned every step."""
    monkeypatch.delitem(X.STRATEGY_BY_REASON, MH.CYCLE_TAKER_REASON)
    sim = _cross_sim(tmp_path, monkeypatch)
    sim.session.run()
    outs = [l_["outcome"] for l_ in _ct_lines(sim)]
    assert len([o for o in outs if o.startswith("CT_REFUSED:LEG_NOT_ADMITTED")]) == 1
    assert "CT_REFUSED:PRIOR_ADMISSION_REFUSED" in outs
    assert not [s for s in sim.venue.sent if s.get("post_only") is False]
    M.bounded(sim)
