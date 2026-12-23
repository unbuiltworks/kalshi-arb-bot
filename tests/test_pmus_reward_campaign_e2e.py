"""END-TO-END decision-path validation with every campaign feature ON
(analysis/l5/sports/throughput/reward_campaign_e2e.py). Each scenario runs
the REAL Engine in a fresh interpreter so the campaign environment is read
at import exactly as in production; only the venue, the fair feed and the
clock are fake. The harness checks the caps EVERY tick (residual + resting
<= $1 per market, $12 per market, campaign worst incl. resting >= -$3) and
fails on any *_error log kind. No network, no orders, no money."""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HARNESS = os.path.join(ROOT, "analysis", "l5", "sports", "throughput",
                       "reward_campaign_e2e.py")
_CACHE = {}


def run(scenario="base", flags="1", edge="1", taker="1", overlap="0"):
    key = (scenario, flags, edge, taker, overlap)
    if key not in _CACHE:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("PMUS_", "E2E_", "L5_ACCOUNT"))}
        env.update(E2E_FLAGS=flags, E2E_SCENARIO=scenario, E2E_EDGE=edge,
                   E2E_TAKER=taker, E2E_OVERLAP=overlap)
        r = subprocess.run([sys.executable, HARNESS], cwd=ROOT, env=env,
                           capture_output=True, text=True, timeout=900)
        assert r.stdout, r.stderr[-2000:]
        _CACHE[key] = (r.returncode, json.loads(r.stdout))
    rc, rep = _CACHE[key]
    assert rc == 0 and rep["failures"] == [], rep["failures"]
    return rep


def test_full_path_discovery_rank_quote_fill_settle_reports():
    rep = run()
    assert rep["flags_on"] is True
    assert rep["sends_by_market"][rep["nofair"]] == 0     # no fair: no quote
    assert rep["rank_rounds_with_2plus_candidates"] >= 1
    assert rep["max_sends_per_60s"] <= 12                 # open pace
    assert rep["error_kinds"] == []
    assert len(rep["payout_days"]) == 2                   # 00:00Z split
    assert rep["capital_recycle_last"]["markets_released"] >= 4
    sp = rep["realized_split"]
    assert sp["rewards_credited_usd"] == "0.57"           # PAID row only
    assert sp["rewards_pending_usd_not_realized"] == "0.30"
    assert "modelled_rewards_NOT_REALIZED" in sp


def test_asymmetric_same_side_accumulation_within_the_1usd_residual_cap():
    rep = run()
    held = [r for r in rep["one_sided_residuals"] if r[1] > 0.5]
    assert held and all(r[1] <= 1.0 for r in rep["one_sided_residuals"])
    assert rep["discount_yes_sends"] >= 1


def test_replenishment_after_fills():
    rep = run()
    assert rep["replenished_after_fill_s"] is not None
    assert rep["replenished_after_fill_s"] <= 30


def test_trend_deterioration_cancels_resting_adds_never_sells():
    rep = run()
    assert rep["det_resting_yes_at_turn"] >= 1 and rep["det_filled_qty"]
    assert any(str(x).startswith("acq_trend:") for x in
               rep["det_yes_cancels"])
    assert rep["deteriorating_yes_sends"] == 0


def test_genuine_discount_is_accepted():
    rep = run()
    assert rep["discount_yes_sends"] >= 1


def test_threshold_chase_guard_annotates_and_refuses_in_the_engine():
    rep = run()
    ex = rep["chase_guard_example"]
    assert ex and ex["chase_ok"] is False
    assert ex["marginal_payable_usd"] < ex["risk_horizon_usd"]


def test_capital_reallocation_between_successive_short_markets():
    rep = run("alloc")
    assert len(rep["markets_given_budget_in_order"]) >= 2
    assert rep["alloc_lines"] > 0


def test_emergency_submission_lock_cancels_resting_and_drains_settlement():
    rep = run("lock")
    assert rep["resting_at_halt"] >= 1
    assert rep["sends_after_halt"] == 0 and rep["open_at_end"] == 0
    assert rep["settlements_recorded_after_halt"] >= 1


def test_watchdog_style_safety_latch_cancels_resting_and_drains():
    rep = run("latch")
    assert rep["resting_at_halt"] >= 1
    assert rep["sends_after_halt"] == 0 and rep["open_at_end"] == 0
    assert rep["settlements_recorded_after_halt"] >= 1


def test_account_risk_unreadable_fails_closed():
    rep = run("acctrisk")
    assert rep["sends"] == 0 and rep["account_risk_mentions"] > 0


def test_campaign_loss_stop_counts_resting_orders():
    rep = run("stop")
    assert rep["sends"] == 0 and rep["stop_refusals"] > 0
    assert rep["stop_refusal_example"].startswith(
        "campaign_loss_stop_with_resting:")


def test_new_flags_off_same_orders_and_no_new_lines():
    on = run()
    off = run("base", "0")
    assert off["reward_day_lines"] == 0 and off["capital_recycle_lines"] == 0
    assert off["sends_digest"] == on["sends_digest"]


def test_latch_without_the_drain_flag_shows_the_preexisting_gap():
    """Documented: with PMUS_TWO_SIDED_SETTLE_WHILE_LATCHED off (the
    default) a latched bot never marks a closed market done, so the
    settlement drain records nothing; cancels and refusals are unchanged."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PMUS_", "E2E_", "L5_ACCOUNT"))}
    env.update(E2E_FLAGS="0", E2E_SCENARIO="latch")
    r = subprocess.run([sys.executable, HARNESS], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=900)
    rep = json.loads(r.stdout)
    assert rep["failures"] == [
        "the settlement drain did not run after the halt"]
    assert rep["sends_after_halt"] == 0 and rep["open_at_end"] == 0


# ------------------------------------------- edge-driven accumulation
@pytest.mark.parametrize("scenario", ["edge", "edge_np"])
def test_edge_accumulation_full_path_successive_markets(scenario):
    """Successive markets: a fresh external edge appears (a discount, NO
    the favourite) -> repeated same-side YES adds -> the edge fades (no
    more adds) -> the fair reverses (held side blocked; HOLD / MAKER /
    TAKER compared; maker exit rested inside the pair cap, never
    crossing; taker in shadow only) -> settlement. Caps every tick; maker
    only; and MORE trading than the same world with the edge flags off."""
    on = run(scenario)
    off = run(scenario, edge="0")
    assert on["edge_flags_on"] is True and off["edge_flags_on"] is False
    assert on["edge_yes_fills_total"] >= 2 * len(on["per_market"])
    assert on["edge_yes_fills_total"] > off["edge_yes_fills_total"] == 0
    for p in on["per_market"].values():
        assert p["fade_window_yes_sends"] == 0
        assert p["reverse_window_yes_sends"] == 0
        assert p["reduce_no_sends"] and p["edge_reduce_lines"] >= 1
        assert all(float(px) < 0.66 for px, _q in p["reduce_no_sends"])
        assert p["settle_px"] is not None
    assert on["taker_shadow_reduce_lines"] >= 1
    assert {"admit", "rank", "exit"} <= set(on["candidate_eval_stages"])
    ex = on["candidate_eval_example"]
    assert ex["edge"]["source"] == "live:intl" and "reward" in ex
    assert on["error_kinds"] == [] and off["error_kinds"] == []
    assert off["candidate_eval_lines"] == 0


# ------------------------------------------------------- edge taker
def test_edge_taker_full_path_entry_and_three_exit_rules():
    """PMUS_EDGE_TAKER + ALLOW_TAKER on, four US-sports markets: entry
    above 3c only (market 3 never); exits: hold to 5 min while >= 1c,
    edge gone at once, 30 s when < 1c; every non-post-only send is the
    taker's; caps every tick; nothing taker with the switch off."""
    on = run("taker")
    off = run("taker", taker="0")
    assert on["taker_sends"] == 6 and off["taker_sends"] == 0
    st = on["taker_trade_status"]
    assert [x[1] for x in st["t00"] if x[0] == "exit_submitted"] == \
        ["max_hold"]
    assert [x[1] for x in st["t01"] if x[0] == "exit_submitted"] == \
        ["edge_gone"]
    assert [x[1] for x in st["t02"] if x[0] == "exit_submitted"] == \
        ["exit_timer"]
    assert "t03" not in st
    assert on["error_kinds"] == [] and off["error_kinds"] == []


def test_unresolved_sale_blocks_overlapping_entry_then_releases():
    r = run("taker", overlap="1")
    assert r["unconfirmed_at_second_start"] == [r["markets"][0]]
    assert r["unconfirmed_at_end"] == []
    assert r["taker_sends"] == 4
    assert set(r["taker_trade_status"]) == {"t00", "t02"}
