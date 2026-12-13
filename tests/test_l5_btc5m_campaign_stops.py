"""CAMPAIGN STOP CONTROLS (default OFF, disarm-only): pure verdicts and the executor actuator on the REAL
executor with the fake venue (`_cancel` by exact id, durable ledger halt). Offline."""
from __future__ import annotations

import json

import pytest

from src import l5_btc5m_campaign_stops as CS
from tests.test_l5_btc5m_execution import armed, clean_env, rig  # noqa: F401

P1 = dict(CS.ONESIDED_DEFAULTS)
PL = dict(CS.LATENCY_DEFAULTS)


def W(one, res="0"):
    return {"any_fill": True, "one_sided": one, "residual_pnl_usd": res}


# ---------------------------------------------------------------- config
def test_all_default_off():
    c = CS.config({})
    assert c["onesided"] is None and c["latency"] is None and c["maker_fee"] is None
    assert CS.evaluate(c)["trigger"] is False


def test_invalid_params_keep_control_on_with_defaults():
    c = CS.config({CS.ONESIDED_ENV: "ON", CS.ONESIDED_PARAMS_ENV: '{"n_min": 2}'})
    assert c["onesided"] == P1 and c["invalid"] == ["onesided"]
    c = CS.config({CS.LATENCY_ENV: "ON", CS.LATENCY_PARAMS_ENV: json.dumps({"max_median_s": 1.5})})
    assert c["latency"]["max_median_s"] == 1.5


# ---------------------------------------------------------------- statistics
def test_cp_lower_known_values():
    assert CS.cp_lower(0, 12) == 0.0
    assert abs(CS.cp_lower(6, 12) - 0.2453) < 0.0005         # exact CP 95% one-sided
    assert CS.k_required(12) == 6 and CS.k_required(20) == 9 and CS.k_required(40) == 14


def test_false_trigger_rate_documented():
    assert abs(CS.false_trigger_rate(0.225, sequential=False) - 0.0338) < 0.001
    assert abs(CS.false_trigger_rate(0.225, n_max=40) - 0.128) < 0.002
    assert CS.false_trigger_rate(0.35, n_max=40) > 0.6


# ---------------------------------------------------------------- (a) one-sided
def test_onesided_needs_min_sample():
    v = CS.onesided_verdict([W(True, "-0.4")] * 11, P1)
    assert v["trigger"] is False and v["why"] == "BELOW_MIN_SAMPLE"


def test_onesided_needs_both_components():
    freq_only = [W(True, "0.10")] * 6 + [W(False)] * 6       # 50% but residual P&L positive
    v = CS.onesided_verdict(freq_only, P1)
    assert v["frequency_component"] and not v["economic_component"] and not v["trigger"]
    econ_only = [W(True, "-0.40")] * 3 + [W(False)] * 9      # 25%: not credibly above
    v = CS.onesided_verdict(econ_only, P1)
    assert not v["frequency_component"] and v["economic_component"] and not v["trigger"]
    both = [W(True, "-0.20")] * 6 + [W(False)] * 6
    v = CS.onesided_verdict(both, P1)
    assert v["trigger"] and v["why"] == "ONE_SIDED_STOP"


def test_onesided_counts_only_windows_with_fills():
    ws = [W(True, "-0.2")] * 6 + [W(False)] * 6 + [{"any_fill": False, "one_sided": False}] * 30
    v = CS.onesided_verdict(ws, P1)
    assert v["n"] == 12 and v["trigger"]


def test_onesided_unreadable_fails_closed():
    v = CS.onesided_verdict([W(False)] * 11 + [W(True, None)], P1)
    assert v["trigger"] and v["why"] == "RESIDUAL_PNL_UNREADABLE"


# ---------------------------------------------------------------- (b) latency
def _lat(xs):
    return [{"sent_s": 100.0 + i, "insert_s": 100.0 + i + x} for i, x in enumerate(xs)]


def test_latency_hook():
    assert CS.latency_verdict(_lat([5.0] * 9), PL)["why"] == "BELOW_MIN_SAMPLE"
    assert CS.latency_verdict(_lat([0.3] * 10), PL)["trigger"] is False
    assert CS.latency_verdict(_lat([2.5] * 6 + [0.1] * 4), PL)["trigger"] is True
    # rolling: only the last 10 count
    assert CS.latency_verdict(_lat([9.0] * 20 + [0.2] * 10), PL)["trigger"] is False
    v = CS.latency_verdict(_lat([0.2] * 10) + [{"sent_s": 1.0, "insert_s": None}], PL)
    assert v["skipped"] == 1 and v["n"] == 10


# ---------------------------------------------------------------- (c) maker fee
def R(**kw):
    r = {"client_order_id": "c1", "venue_order_id": "v1", "filled_qty": "0.5", "venue_fees": "0.0000",
         "venue_evidence": {"makerCommissionsBasisPoints": "0"}}
    r.update(kw)
    return r


def test_maker_fee_sources():
    assert CS.maker_fee_verdict([R()])["trigger"] is False
    v = CS.maker_fee_verdict([R(venue_evidence={"makerCommissionsBasisPoints": "10"})])
    assert v["trigger"] and v["hits"][0]["source"].endswith("makerCommissionsBasisPoints")
    assert CS.maker_fee_verdict([R(venue_fees="0.0030")])["trigger"]
    j = [{"category": "TRADING_FEE", "usd": "-0.01", "order_id": "v1"}]
    assert CS.maker_fee_verdict([R()], j)["trigger"]
    # a fee row for an order that is not ours, or a zero fee, does not trigger
    assert not CS.maker_fee_verdict([R()], [{"category": "FEE", "usd": "-0.01", "order_id": "x"}])["trigger"]
    assert not CS.maker_fee_verdict([R()], [{"category": "FEE", "usd": "0", "order_id": "v1"}])["trigger"]
    # an unfilled order is not a fill
    assert not CS.maker_fee_verdict([R(filled_qty="0", venue_fees="0.01")])["trigger"]


def test_maker_fee_output_carries_no_ids():
    v = CS.maker_fee_verdict([R(venue_fees="0.01")])
    assert "v1" not in json.dumps(v) and "c1" not in json.dumps(v)


# ---------------------------------------------------------------- executor: disarm-only
def _rest_one(rig):                                          # noqa: F811
    rig.step(bid="0.60", ask="0.62", p_up="0.75", t=30.0)
    return len(rig.venue.sent)


def test_exec_all_off_touches_nothing(rig, armed):           # noqa: F811
    n = _rest_one(rig)
    rep = {}
    v = rig.ex.apply_campaign_stops(rig.now, rep, windows=[W(True, "-1")] * 20)
    assert v["trigger"] is False and rep == {} and rig.venue.cancelled_ids() == []
    assert rig.ex.halted_reason is None and len(rig.venue.sent) == n


def test_exec_stop_cancels_own_and_latches_never_places(rig, armed, monkeypatch):  # noqa: F811
    monkeypatch.setenv(CS.MAKER_FEE_ENV, "ON")
    n = _rest_one(rig)
    live = rig.ex.live_orders()
    assert len(live) >= 1
    rows = sorted(live.items())
    rig.venue.fill(rows[0][1]["venue_order_id"], "0.01")      # a partial maker fill
    rig.ex.poll()
    rig.ex._ledger["orders"][rows[0][0]]["venue_fees"] = "0.0010"   # as _read records the venue's commission
    rig.ex._save_or_halt()
    rep = {}
    v = rig.ex.apply_campaign_stops(rig.now, rep)
    assert v["trigger"] and v["fired"] == ["maker_fee"]
    assert len(rig.venue.sent) == n                           # nothing placed
    assert rig.venue.cancelled_ids()                          # exact-id cancel of ours
    assert rig.ex.halted_reason.startswith(CS.HALT_KIND)
    # latched: durable across restart; later steps submit nothing
    rig.restart()
    assert rig.ex.halted_reason.startswith(CS.HALT_KIND)
    for t in (40.0, 50.0):
        rig.step(bid="0.60", ask="0.62", p_up="0.75", t=t)
    assert len(rig.venue.sent) == n


def test_exec_latch_survives_write_halt_clear(rig, armed, monkeypatch):  # noqa: F811
    from src import l5_btc5m_execution as X
    monkeypatch.setenv(CS.LATENCY_ENV, "ON")
    rig.ex.apply_campaign_stops(rig.now, {}, latency_samples=_lat([3.0] * 10))
    rig.ex._halt(X.HALT_WRITE, "x")
    rig.ex._save_or_halt()
    assert rig.ex.halted_reason.startswith(CS.HALT_KIND)
