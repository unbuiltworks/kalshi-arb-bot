"""INVENTORY-SENSITIVE OPENING RECOVERY (L5_BTC5M_INV_RECOVERY, exactly "ON"; default OFF).

Unit tests for the trigger (hedge cost vs hazard x stranded exposure), the past-only first-passage hazard,
the whole-position partial sizing q* (TO.plan_light_wholepos), and switch-off parity on the SIMULATED
production path. Numbers come from the R10b 2026-12-18 21:30Z / 21:45Z strands (STEP logs)."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_taker_open as TO
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_ww_open_taker as W

ON = {MH.INV_RECOVERY_ENV: "ON"}


def test_switch_exact_and_kappa_fail_closed():
    assert not MH.inv_recovery_on({})
    assert not MH.inv_recovery_on({MH.INV_RECOVERY_ENV: "on"})
    assert MH.inv_recovery_on(ON)
    assert MH.inv_recovery_kappa({}) == D("0.10")
    assert MH.inv_recovery_kappa({MH.INV_RECOVERY_KAPPA_ENV: "0.5"}) == D("0.5")
    for bad in ("0", "-1", "5", "x", "1e400"):
        assert MH.inv_recovery_kappa({MH.INV_RECOVERY_KAPPA_ENV: bad}) is None


def test_light_ask_of_down_is_one_minus_up_bid():
    assert MH.light_ask_of("UP", "0.65", "0.66") == 0.66
    assert MH.light_ask_of("DOWN", "0.80", "0.81") == pytest.approx(0.20)
    assert MH.light_ask_of("UP", None, "0.5") is None


# 21:30Z, light = UP: asks at t 21, 27, 31, 38 (past steps only)
H2130 = [(21.0, 0.53), (27.0, 0.62), (31.0, 0.63), (38.0, 0.66)]


def test_hazard_properties():
    assert MH.first_passage_hazard(H2130, 0.0, 100) == 1.0
    assert MH.first_passage_hazard(H2130[:2], 0.05, 100) is None
    assert MH.first_passage_hazard(H2130, 0.05, 0) is None
    up = MH.first_passage_hazard(H2130, 0.04, 109)
    down = MH.first_passage_hazard([(t, 1.2 - a) for t, a in H2130], 0.04, 109)
    assert 0 <= down < up <= 1
    #: more time or less room: never less hazard
    assert MH.first_passage_hazard(H2130, 0.04, 20) <= up
    assert MH.first_passage_hazard(H2130, 0.10, 109) <= up


def _plan(qty="0.50", pair="1.0400", limit="0.66", ok=True):
    return {"ok": ok, "qty": qty, "pair_all_in": pair, "limit": limit}


def test_trigger_2130_fires_on_cheap_hedge_against_rising_light_side():
    fire, doc = MH.inventory_trigger(plan=_plan(), heavy_avg=D("0.34"), resting_px=[D("0.62")],
                                     hist=H2130, t_s="38", deadline_s="147.4", kappa=D("0.25"),
                                     gate_ceiling=D("1.08"))
    #: H = 0.5 x (1.04 - 0.34 - 0.62) = 0.04; R = 0.17; hazard ~1
    assert doc["H_usd"] == "0.0400" and doc["R_usd"] == "0.1700"
    assert fire and doc["hazard"] > 0.9


def test_trigger_waits_when_hedge_cost_large_vs_risk():
    fire, doc = MH.inventory_trigger(plan=_plan(), heavy_avg=D("0.34"), resting_px=[D("0.57")],
                                     hist=H2130, t_s="38", deadline_s="147.4", kappa=D("0.10"),
                                     gate_ceiling=D("1.08"))
    #: H = 0.065 > 0.1 x h x 0.17
    assert not fire and doc["why"] == "HEDGE_COST_ABOVE_RISK"


def test_trigger_fails_closed():
    base = dict(heavy_avg=D("0.34"), resting_px=[], hist=H2130, t_s="38", deadline_s="147",
                gate_ceiling=D("1.08"))
    assert not MH.inventory_trigger(plan=_plan(), kappa=None, **base)[0]
    assert not MH.inventory_trigger(plan=_plan(ok=False), kappa=D("1"), **base)[0]
    assert not MH.inventory_trigger(plan=_plan(pair=None), kappa=D("1"), **base)[0]
    f, d = MH.inventory_trigger(plan=_plan(), kappa=D("1"), **dict(base, hist=H2130[:2]))
    assert not f and d["why"] == "HAZARD_UNKNOWN"


# ------------------------------------------------------------ whole-position q*
CFG = {"pair_cap": D("1.15"), "max_open_loss_usd": D("0.04"), "pair_ceiling_all_in": D("1.15")}


def book_up_ask(ask, shares="500"):
    a = D(ask)
    return {"bid": str(a - D("0.01")), "ask": ask, "bid_shares": shares, "ask_shares": shares, "age_s": "0.1"}


def _wp(ask, cfg=CFG, spent=D("0"), risk=lambda legs: (True, None), heavy_avg=D("0.34"), vr=True):
    return TO.plan_light_wholepos(
        book=book_up_ask(ask), cfg=cfg, light="UP", gap=D("0.50"),
        qty={"UP": D("0"), "DOWN": D("0.50")}, cost={"UP": D("0"), "DOWN": D("0.50") * heavy_avg},
        heavy_avg=heavy_avg, room_usd=D("0.53"), coef=D("0.11"), slip_ticks=0, haircut=D("0.25"),
        min_qty=D("0.01"), risk_ok=risk, spent_usd=spent, venue_rounding=vr)


def test_qstar_2130_t49_raises_worst_case_within_allowance():
    #: per-pair plan: UP 0.78 vs heavy 0.34 -> 0.12+/contract > 0.08: LOSS_ABOVE_PER_CONTRACT
    r = _wp("0.78")
    assert r["ok"] and r["whole_position"]
    q = D(r["qty"])
    assert D("0.01") <= q < D("0.50")
    assert D(r["worst_after_usd"]) > D(r["worst_before_usd"]) == D("-0.17")
    assert D(r["cumulative_usd"]) <= D("0.04")
    assert D(r["pair_all_in"]) <= D("1.15")
    (side, qq, lim, fee), = r["legs"]
    assert side == "UP" and qq == q and lim == D("0.78")


def test_qstar_full_gap_when_cheap_and_argmax():
    r = _wp("0.60")
    #: pair 0.94 + fee: the full gap maximises the worst case
    assert r["ok"] and D(r["qty"]) == D("0.50")


def test_qstar_refusals():
    assert _wp("0.90")["ok"] is False                       # above cap 1.15 - 0.34 = 0.81
    assert _wp("0.78", spent=D("0.04"))["why"] == "NO_WORST_CASE_GAIN"
    assert _wp("0.60", risk=lambda legs: (False, "X"))["why"] == "WINDOW_RISK"
    #: cent-ceiling fees at 0.78: no quantity fits both the pair ceiling and the allowance
    assert _wp("0.78", vr=False)["ok"] is False


# ------------------------------------------------- production path (SIMULATED)
def test_switch_off_golden_unchanged_SIMULATED(tmp_path, monkeypatch):
    for name in ("0115z", "0140z", "0050z"):
        if name not in P.FX["golden_switch_unset_a6ab5825"]:
            continue
        sim = W.run(tmp_path, monkeypatch, name, {MH.INV_RECOVERY_ENV: ""})
        assert sim.ev == P.FX["golden_switch_unset_a6ab5825"][name]
        assert all("inventory_trigger" not in (f.get("eval") or {}) for f in W.fb(sim))


@pytest.mark.parametrize("name", ["0115z", "0140z", "0050z"])
def test_switch_on_runs_and_logs_decision_SIMULATED(tmp_path, monkeypatch, name):
    sim = W.run(tmp_path, monkeypatch, name, W.terms("1.20", **ON))
    docs = [(f.get("eval") or {}).get("inventory_trigger") for f in W.fb(sim)]
    for d in [d for d in docs if d]:
        assert d["on"] is True and "why" in d


# ------------------------------------------------- owner directive coverage (issue #251, 02:12Z)
def _wp2(ask, qty, cost, gap="0.50", working=D("0"), pending=None, spent=D("0"), light="UP", heavy_avg=D("0.34"),
         maxloss="0.04", room="0.53"):
    cfg = dict(CFG, max_open_loss_usd=D(maxloss))
    bk = book_up_ask(ask) if light == "UP" else {"bid": str(D(1) - D(ask)), "ask": str(D(1) - D(ask) + D("0.01")),
                                                 "bid_shares": "500", "ask_shares": "500", "age_s": "0.1"}
    return TO.plan_light_wholepos(book=bk, cfg=cfg, light=light, gap=D(gap), qty=qty, cost=cost,
                                  heavy_avg=heavy_avg, room_usd=D(room), coef=D("0.11"), slip_ticks=0,
                                  haircut=D("0.25"), min_qty=D("0.01"), risk_ok=lambda legs: (True, None),
                                  spent_usd=spent, working_light_qty=working, venue_rounding=True,
                                  pending=pending)


def test_2130_replay_steps():
    """21:30Z DOWN 0.5@0.34; light UP ask 0.66 at t 38 (plan ok, pair 1.04): trigger fires at kappa 0.25;
    t 49 UP 0.78 (per-contract refusal): q* raises the worst case from -0.17; t 61+ UP 0.89 > cap 0.81."""
    assert MH.inventory_trigger(plan=_plan(), heavy_avg=D("0.34"), resting_px=[D("0.62")], hist=H2130,
                                t_s="38", deadline_s="147.4", kappa=D("0.25"), gate_ceiling=D("1.08"))[0]
    r = _wp2("0.78", {"UP": D(0), "DOWN": D("0.5")}, {"UP": D(0), "DOWN": D("0.17")})
    assert r["ok"] and D(r["worst_after_usd"]) > D("-0.17")
    assert _wp2("0.89", {"UP": D(0), "DOWN": D("0.5")}, {"UP": D(0), "DOWN": D("0.17")})["ok"] is False


def test_2145_replay_steps():
    """21:45Z UP 0.5@0.78; DOWN ask 0.20 at t 55 (pair 1.00, H 0.025, R 0.39): fires; t 61 DOWN 0.28: q*."""
    hist = [(37.8, 0.18), (43.6, 0.18), (48.8, 0.18), (54.8, 0.20)]
    fire, doc = MH.inventory_trigger(plan=_plan(pair="1.0000", limit="0.20"), heavy_avg=D("0.78"),
                                     resting_px=[D("0.17")], hist=hist, t_s="54.8", deadline_s="164.3",
                                     kappa=D("0.10"), gate_ceiling=D("1.08"))
    assert doc["H_usd"] == "0.0250" and doc["R_usd"] == "0.3900" and fire
    r = _wp2("0.28", {"UP": D("0.5"), "DOWN": D(0)}, {"UP": D("0.39"), "DOWN": D(0)}, light="DOWN",
             heavy_avg=D("0.78"))
    assert r["ok"] and D(r["worst_after_usd"]) > D(r["worst_before_usd"]) == D("-0.39")


def test_partial_fill_and_cancel_race_shrink_remaining_gap():
    q, c = {"UP": D("0.20"), "DOWN": D("0.5")}, {"UP": D("0.13"), "DOWN": D("0.17")}
    r = _wp2("0.70", q, c, gap="0.30")
    assert r["ok"] and D(r["qty"]) <= D("0.30")
    #: a light order still possibly working (fill racing its cancel) counts as filled: never over-complete
    r2 = _wp2("0.70", q, c, gap="0.30", working=D("0.30"))
    assert r2["ok"] is False and r2["why"] == "NO_REMAINING_GAP"
    r3 = _wp2("0.70", q, c, gap="0.30", working=D("0.25"))
    assert D(r3["qty"]) <= D("0.05")


def test_repeated_reversal_recomputed_from_current_inventory():
    #: after a reversal the heavy side is the other one; q* is recomputed on the whole inventory each call
    a = _wp2("0.60", {"UP": D(0), "DOWN": D("0.5")}, {"UP": D(0), "DOWN": D("0.17")})
    b = _wp2("0.40", {"UP": D("0.5"), "DOWN": D(0)}, {"UP": D("0.30"), "DOWN": D(0)}, light="DOWN",
             heavy_avg=D("0.60"))
    assert a["ok"] and b["ok"] and a["side"] == "UP" and b["side"] == "DOWN"


def test_fees_charged_in_pair_and_worst_case():
    r = _wp2("0.60", {"UP": D(0), "DOWN": D("0.5")}, {"UP": D(0), "DOWN": D("0.17")})
    (_, q, lim, fee), = r["legs"]
    assert fee > 0
    assert D(r["worst_after_usd"]) == min(q, D("0.5")) - (D("0.17") + q * lim + fee)


def test_resting_orders_count_in_whole_position_payoff():
    q, c = {"UP": D(0), "DOWN": D("0.5")}, {"UP": D(0), "DOWN": D("0.17")}
    base = _wp2("0.78", q, c)
    #: a resting heavy-side add that may fill makes the light-wins worst case deeper
    pend = _wp2("0.78", q, c, pending=[("DOWN", D("0.30"), D("0.20"))])
    assert D(pend["worst_before_usd"]) < D(base["worst_before_usd"])


def test_existing_limits_still_bind():
    q, c = {"UP": D(0), "DOWN": D("0.5")}, {"UP": D(0), "DOWN": D("0.17")}
    assert _wp2("0.78", q, c, maxloss="0")["ok"] is False               # max_open_loss_usd
    assert _wp2("0.78", q, c, room="0")["ok"] is False                  # window loss room
    assert _wp2("0.82", q, c)["ok"] is False                            # LIGHT_ABOVE_CAP 1.15-0.34
    r = _wp2("0.78", q, c)
    assert D(r["pair_all_in"]) <= D("1.15") and D(r["cumulative_usd"]) <= D("0.04")


def test_stale_book_refused_before_trigger_in_executor_path():
    import inspect
    from src import l5_btc5m_execution as X
    src = inspect.getsource(X.Btc5mExecutor._mh_fallback_step)
    assert src.index('"REFUSED:BOOK_STALE"') < src.index("MH.inventory_trigger(")
    assert src.index("plan = price_inv()") < src.index("MH.inventory_trigger(")
