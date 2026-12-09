"""Reward campaign instrumentation and the threshold-chase guard
(src/pmus_reward_campaign.py and its engine hooks). Every flag defaults
OFF. Every reward figure is MODELLED; nothing here is realized."""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_reward_adjusted as RWA
from src import pmus_reward_campaign as RC
from src import pmus_sports_two_sided as M
from tests.test_pmus_reward_adjusted import PER, book, row as rwa_row
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged)


def test_flags_default_off():
    import os
    for k in ("PMUS_REWARD_DAY", "PMUS_REWARD_DAY_GUARD",
              "PMUS_CAPITAL_RECYCLE", "PMUS_CAMPAIGN_ECON_SPLIT"):
        if os.getenv(k) is None:
            assert not RC.any_on()
    assert RC.CAL <= 0.43 + 1e-12


# ------------------------------------------------------------- day law
def test_credited_at_or_above_the_floor_clears_for_certain():
    d = RC.day_dist([(0.2, 1.5)], credited=1.0)
    assert d["p_clear"] == 1.0 and d["e_payable_usd"] == pytest.approx(1.2)


def test_nothing_modelled_nothing_payable():
    d = RC.day_dist([], credited=0.4)
    assert d["p_clear"] == 0.0 and d["e_payable_usd"] == 0.0


def test_deterministic_and_monotone():
    assert RC.day_dist([(1.2, 0.0)])["p_clear"] == 1.0
    assert RC.day_dist([(0.8, 0.0)])["p_clear"] == 0.0
    ps = [RC.day_dist([(m, 1.0)])["p_clear"] for m in (0.5, 1, 2, 4, 8)]
    assert ps == sorted(ps) and ps[0] < 0.5 < ps[-1]


def test_conservative_expectation_is_below_the_lognormal_tail():
    d = RC.day_dist([(2.0, 2.63)])
    assert d["e_payable_usd"] <= d["e_payable_lognormal_usd"]
    assert d["e_payable_usd"] == pytest.approx(d["p_clear"] * 2.0, abs=1e-6)


def test_sigma_from_the_calibration_spread():
    s, b = RC.sigma_for("aec-setkameua-a-b-2026-12-02", "live")
    assert b == "calibration_iqr" and s == pytest.approx(2.628, abs=0.01)
    assert RC.sigma_for("aec-atpdb-a-b-2026-12-02", "live")[0] == \
        pytest.approx(1.918, abs=0.01)
    assert RC.sigma_for("aec-nba-a-b-2026-12-02", "live")[1] == "default"


# ------------------------------------------------ calibration applied ONCE
def test_calibration_is_applied_exactly_once():
    """The row's own calibration is divided out; only CAL is applied."""
    r = {"reward_model_usd_h": 0.5, "reward_model_event_usd_h": 0.25,
         "projected_usd": 1.5, "projected_event_usd": 0.75,
         "calibration": 0.5}
    # raw event-split rate = 0.25 / 0.5 = 0.5; x CAL once
    assert RC.cons_rate(r) == pytest.approx(0.5 * RC.CAL)
    assert RC.cons_projection(r) == pytest.approx(1.5 * RC.CAL)
    assert RC.cons_rate(dict(r, calibration=1.0)) == \
        pytest.approx(0.25 * RC.CAL)
    assert RC.cons_rate(dict(r, calibration=0.0)) == 0.0    # fail closed
    assert RC.CAL_METHOD == "raw_estimator_event_split_x_cal_once"


def test_tracker_and_guard_use_the_once_calibrated_figure():
    tr = RC.RewardDay()
    r = {"status": "ok", "group": "account|2026-12-02", "period": "live",
         "reward_model_usd_h": 1.0, "calibration": 0.5, "projection_h": 1}
    tr.note_held("aec-setkamecz-a-b-2026-12-02", r, 0.0, 3600.0)
    rec = tr.days["2026-12-02"]["aec-setkamecz-a-b-2026-12-02"]
    assert rec["rate_usd_h"] == pytest.approx(2.0 * RC.CAL)


# --------------------------------------------------------- day tracker
def test_tracker_accrues_projects_and_rekeys_a_live_release():
    tr = RC.RewardDay()
    s = "aec-setkamecz-a-b-2026-12-02"
    r = {"status": "ok", "group": "account|2026-12-03", "period": "live",
         "reward_model_usd_h": 1.0 / RC.CAL, "calibration": 1.0,
         "projection_h": 3}
    t0 = 1796252400.0                               # 2 Dec 23:00Z
    tr.note_held(s, r, t0, t0 + 3 * 3600)
    tr.note_held(s, r, t0 + 1800, t0 + 3 * 3600)    # 0.5 h at $1/h
    assert tr.days["2026-12-03"][s]["accrued_usd"] == pytest.approx(0.5)
    tr.release(s, t0 + 1800)                         # settles 23:30Z
    assert "2026-12-02" in tr.days and s in tr.days["2026-12-02"]
    assert tr.summary("2026-12-02")["modelled_usd"] == pytest.approx(0.5)
    tr.credit("2026-12-02", s, 0.9)
    sm = tr.summary("2026-12-02")
    assert sm["credited_usd"] == 0.9 and sm["modelled_usd"] == 0.0


# ------------------------------------------------ threshold-chase guard
def _rows(proj, risk_h, hours=1.0, te=None, slug="aec-setkamecz-c-d-x"):
    r = {"slug": slug, "status": "ok", "floor_ok": False,
         "group": "account|2026-12-02", "period": "live",
         "projected_usd": proj / RC.CAL, "projection_h": hours,
         "reward_model_usd_h": proj / RC.CAL / hours, "calibration": 1.0,
         "risk_usd_h": risk_h, "capital_usd": 1.0,
         "trade_edge_usd_per_contract": te,
         "levels": {"YES": [{"k": 1, "reward_model_usd_h": 0.3,
                             "risk_usd_h": 0.01}]}}
    return {slug: r}


def _tracker(credited=0.0, other=0.0, sigma_slug="aec-nba-x-y-z"):
    tr = RC.RewardDay()
    if other:
        tr.days["2026-12-02"] = {sigma_slug: {
            "accrued_usd": other, "rate_usd_h": 0.0, "remaining_h": 0.0,
            "t": 0.0, "held": False, "period": "live"}}
    if credited:
        tr.credit("2026-12-02", "aec-paid-p-q-x", credited)
    return tr


def test_guard_refuses_when_inventory_cost_exceeds_the_marginal_payout():
    rows = _rows(proj=0.10, risk_h=0.05)          # alone: far under $1
    RC.chase_guard(rows, [], _tracker())
    r = next(iter(rows.values()))
    assert r["chase_ok"] is False
    assert r["marginal_payable_usd"] < r["risk_horizon_usd"]
    assert not RWA.promotable(r)
    assert RWA.level_count(r, "YES", 3) == 1      # deeper level dropped


def test_guard_near_the_threshold_refuses_a_cost_above_the_jump():
    # $0.95 credited: the $0.10 quote may lift the day over $1 (the jump
    # pays the whole day, weighted by P(clear) under the wide table-tennis
    # log-sd), so its marginal value exceeds its own projection; an
    # inventory cost above that marginal value still refuses
    rows = _rows(proj=0.10, risk_h=1.2)
    RC.chase_guard(rows, [], _tracker(credited=0.95))
    r = next(iter(rows.values()))
    assert r["marginal_payable_usd"] > 0.10
    assert r["chase_ok"] is False
    alone = _rows(proj=0.10, risk_h=1.2)
    RC.chase_guard(alone, [], _tracker())
    assert next(iter(alone.values()))["marginal_payable_usd"] < \
        r["marginal_payable_usd"]


def test_guard_allows_when_the_marginal_payout_exceeds_the_cost():
    rows = _rows(proj=0.10, risk_h=0.05)
    RC.chase_guard(rows, [], _tracker(credited=0.95))
    r = next(iter(rows.values()))
    assert r["chase_ok"] is True and r["ev_per_capital_h"] > 0
    assert RWA.promotable(r)
    assert RWA.level_count(r, "YES", 3) == 2


def test_guard_allocation_is_reduce_only():
    rows = _rows(proj=0.10, risk_h=0.05)
    s = next(iter(rows))
    RC.chase_guard(rows, [s], _tracker())
    b = RWA.allocate([s], rows, {s: D("2")}, D("12"), D("60"))
    assert b[s] == D("2")                         # nothing new, nothing cut
    # a market whose trading edge is known non-negative is left to the
    # trading rule
    rows = _rows(proj=0.10, risk_h=0.05, te=0.01)
    s = next(iter(rows))
    RC.chase_guard(rows, [s], _tracker())
    assert RWA.allocate([s], rows, {s: D("2")}, D("12"), D("60"))[s] == \
        D("12")


def test_guard_never_raises_a_cap_under_adversarial_rows():
    import random
    rnd = random.Random(7)
    for _ in range(300):
        held = ["m%d" % i for i in range(rnd.randint(1, 4))]
        rows = {}
        for s in held:
            rows.update(_rows(proj=rnd.random() * 3, risk_h=rnd.random(),
                              slug=s))
        RC.chase_guard(rows, held, _tracker(credited=rnd.random()))
        com = {s: D(str(round(rnd.random() * 12, 2))) for s in held}
        b = RWA.allocate(held, rows, com, D("12"), D("20"))
        assert all(v <= D("12") for v in b.values())
        assert sum(max(D(0), b[s] - com[s]) for s in held) <= \
            max(D(0), D("20") - sum(com.values()))


# ---------------------------------------------------- capital recycling
def test_capital_recycle_cycles_and_turnover():
    c = RC.CapitalRecycle()
    c.observe(0, {"a": 1.0}, ["a"])
    c.observe(1800, {"a": 1.0}, ["a"])
    assert c.observe(3600, {"a": 0.0}, []) == ["a"]
    c.observe(3600, {"b": 1.0}, ["b"])
    c.observe(5400, {"b": 0.0}, [])
    sm = c.summary()
    assert sm["markets_released"] == 2
    assert sm["released"][0]["capital_h_usd"] == pytest.approx(1.0)
    assert sm["released"][0]["time_to_release_s"] == 3600
    assert sm["recycle_ratio"] == pytest.approx(2.0)


def test_committed_is_resting_plus_unpaired_cost():
    mk = {"orders": {"o1": {"open": True, "qty": "2", "filled": "0.5",
                            "px": "0.4"}},
          "pos": {"YES": "2", "NO": "1"}, "cost": {"YES": "1.0",
                                                    "NO": "0.45"}}
    assert RC.committed_usd(mk, ["o1"]) == pytest.approx(0.6 + 0.5)
    mk["pos"]["NO"] = "2"
    mk["orders"]["o1"]["open"] = False
    assert RC.committed_usd(mk, ["o1"]) == 0.0   # a pair is cash


# ---------------------------------------------------- economics split
def test_realized_split_adds_up_and_keeps_models_apart():
    pilot = {"by_market": {
        "a": {"status": "settled", "net": "-0.40", "fees_charged": "0.02",
              "rebates_credited": "0.01"},
        "b": {"status": "open", "net": None, "fees_charged": "0.03",
              "rebates_credited": "0"},
        "c": {"status": "fills_unconfirmed", "net": "5",
              "fees_charged": "1"}}}
    econ = {"campaign": {"rewards_paid_usd": "0.57",
                         "rewards_pending_usd": "0.30"}}
    sp = RC.realized_split(pilot, econ, {"2026-12-02": {
        "modelled_usd": 3.0, "p_clear": 0.4, "e_payable_usd": 1.2}})
    assert sp["trading_settled_gross_usd"] == "-0.38"
    assert sp["fees_settled_usd"] == "0.02"
    assert sp["fees_unsettled_usd"] == "0.03"
    assert D(sp["total_realized_net_usd"]) == \
        D("-0.38") + D("0.57") + D("0.01") - D("0.02")
    assert sp["modelled_rewards_NOT_REALIZED"]["2026-12-02"][
        "e_payable_usd"] == 1.2
    assert "0.30" == sp["rewards_pending_usd_not_realized"]


# ------------------------------------------------------- engine hooks
def test_reward_scoring_fails_closed_on_an_assumed_tick(eng, monkeypatch):
    e, v = eng
    assert not M.spec_tick_known(None)
    assert not M.spec_tick_known({"tick": D("0.01"),
                                  "tick_source": "default"})
    assert M.spec_tick_known({"tick": D("0.01")})
    e._prog["cand-a"] = (time.monotonic(), {"periods": []})
    v.__dict__["_depth_md"] = {"cand-a": book(comp=5.0, depth=40)}
    v.__dict__["_depth_md_t"] = {"cand-a": time.monotonic()}
    monkeypatch.setattr(M.Engine, "_event_live", lambda self, s: True)
    from src import pmus_sports_rewards as SR
    monkeypatch.setattr(SR, "paying_period", lambda *a, **k: dict(PER))
    v.__dict__["_spec"] = {"cand-a": (time.monotonic(), {
        "tick": D("0.01"), "min_qty": D(1), "tick_source": "default"})}
    r = e.rwadj_row("cand-a", time.monotonic(), time.time())
    assert r["status"] == "no_spec_or_clip"         # no reward credit
    v.__dict__["_spec"] = {"cand-a": (time.monotonic(), {
        "tick": D("0.01"), "min_qty": D(1)})}
    assert e.rwadj_row("cand-a", time.monotonic(),
                       time.time())["status"] == "ok"
    monkeypatch.setattr(v, "spec", lambda s: {
        "tick": D("0.01"), "min_qty": D(1), "tick_source": "default"},
        raising=False)
    assert e._reward_share_score("cand-a", PER) == {"why": "tick_unknown"}


def test_venue_spec_marks_a_defaulted_tick():
    class _V:
        q1 = __import__("src.pmus_q1_executor_v4",
                        fromlist=["x"])
        _spec_fetch = M.Venue._spec_fetch

        def gget(self, path):
            return {"market": {"active": True, "closed": False,
                               "archived": False}}
    sp = _V()._spec_fetch("x")
    assert sp["tick"] == D("0.01") and sp["tick_source"] == "default"


def test_no_taker_order_can_be_sent_on_the_campaign_path(eng, capsys):
    e, v = eng
    e.place(SLUG, "YES", D("0.40"), D("1"), "rn1_open", post_only=False)
    assert getattr(v, "taker", []) == [] and not v.orders
    rows = logged(capsys, "place_refused_final_gate")
    assert rows and rows[0]["reason"] == "taker_not_authorized"


def test_rc_tick_logs_both_lines_without_error(eng, monkeypatch, capsys):
    e, v = eng
    monkeypatch.setattr(RC, "DAY_ON", True)
    monkeypatch.setattr(RC, "RECYCLE_ON", True)
    e.b.m(SLUG)["orders"]["o9"] = {"side": "YES", "px": "0.4", "qty": "2",
                                   "filled": "0", "open": True}
    e.b.d.setdefault("own_order_ids", []).append("o9")
    e.rc_tick(force=True)
    out = capsys.readouterr().out
    assert '"kind":"CAPITAL_RECYCLE"' in out
    assert "reward_campaign_tick_error" not in out


def test_economics_split_only_with_its_flag(eng, monkeypatch, capsys):
    e, v = eng
    e.b.m(SLUG)
    e._reward_rows = (time.monotonic(), True, [
        {"marketSlug": SLUG, "date": "2026-12-02", "reward": "0.5",
         "status": "PAID"}], 1)
    e._pilot, e._pilot_at = {"by_market": {}}, time.monotonic()
    e.economics_report(True, True, force=True)
    r = logged(capsys, "CAMPAIGN_ECONOMICS")
    assert r and "realized_split" not in r[-1]
    monkeypatch.setattr(RC, "ECON_SPLIT_ON", True)
    e.economics_report(True, True, force=True)
    r = logged(capsys, "CAMPAIGN_ECONOMICS")
    assert r[-1]["realized_split"]["rewards_credited_usd"] == "0.5"
