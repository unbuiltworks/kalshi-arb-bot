"""Sports RC4 end to end through the production hooks: watch-list
subscription with refill on market close (Engine.drain_ws_events ->
TwoSidedWs.set_slugs), per-market causal freshness (TwoSidedWs.fresh_bbo /
depth_probe, Engine._hybrid_depth_probe, bounded background resnapshot),
event-driven risk cache, calibrated adverse selection, the reward funnel
and the reward shadow ranking. All RC4 flags are default OFF."""
import time
from decimal import Decimal as D

import pytest

from src import l5_hybrid_shadow as HS
from src import l5_reward_shadow_bridge as RB
from src import pmus_sports_two_sided as M
from src import pmus_two_sided_ws as W
from src.pmus_two_sided_ws import TwoSidedWs
from tests.test_l5_hybrid_shadow_e2e import eng, hold, recs  # noqa: F401
from tests.test_pmus_sports_final_gate import g, S1, S2  # noqa: F401


def test_rc4_flags_default_off():
    for f in ("RC4_WATCH_SUBSCRIBE", "RC4_RESNAPSHOT",
              "RC4_EVENT_RISK_CACHE"):
        assert getattr(M, f) is False, f
    assert W.CAUSAL_FRESHNESS is False
    assert HS.config({})["adverse_model"] == 0


# ------------------------------------------------ 2. subscription + refill

class Disc:
    def __init__(self, prog):
        self.prog = prog
        self.universe = set(prog)


def _sub_engine(e, v, monkeypatch, k=2):
    monkeypatch.setattr(M, "RC4_WATCH_SUBSCRIBE", True)
    monkeypatch.setattr(M, "RANK_WATCH_MAX", k)
    monkeypatch.setenv("PMUS_WS_MIN_HOLD_CYCLES", "3")
    ws = TwoSidedWs(clock=lambda: 100.0, log=lambda *a, **kw: None)
    v.__dict__["ws"] = ws
    e.ws = ws
    hold(e, "YES", 1, "0.30")                        # S1 active (HOT)
    names = ["aec-w-a", "aec-w-b", "aec-w-c", "aec-w-d"]
    e._rl_disc = Disc({n: {"id": n} for n in names})
    # ranked by cached reward usd_per_hour, NOT alphabetically
    e._rl_scores = {"aec-w-a": (0, {"usd_per_hour": 0.1}),
                    "aec-w-b": (0, {"usd_per_hour": 0.9}),
                    "aec-w-c": (0, {"usd_per_hour": 0.5})}
    return ws


def test_rc4_watch_subscription_ranked_and_refilled_on_close(
        eng, monkeypatch):
    e, v, got, _ = eng
    ws = _sub_engine(e, v, monkeypatch)
    e.drain_ws_events()
    assert ws.wanted() == {S1, "aec-w-b", "aec-w-c"}
    assert e._rc4_tiers == {"hot": [S1], "warm": ["aec-w-b", "aec-w-c"]}
    # a watched market closes: the freed seat is refilled on the next pass
    e.b.m("aec-w-b")["done"] = True
    e.drain_ws_events()
    assert ws.wanted() == {S1, "aec-w-c", "aec-w-a"}
    assert e._rc4_refills >= 1
    # subscribe-only: the outbound guard still only lets subscribe through
    assert W.guard_outbound(W.subscribe_frame(sorted(ws.wanted())))


def test_rc4_subscription_hysteresis_and_cap(eng, monkeypatch):
    e, v, got, _ = eng
    ws = _sub_engine(e, v, monkeypatch)
    e.drain_ws_events()
    # a better market appears: the sitting WARM seats hold for min_hold
    e._rl_disc.prog["aec-w-z"] = {"id": "z"}
    e._rl_scores["aec-w-z"] = (0, {"usd_per_hour": 5.0})
    e.drain_ws_events()
    assert "aec-w-z" not in ws.wanted()
    for _ in range(4):
        e.drain_ws_events()
    assert "aec-w-z" in ws.wanted()
    monkeypatch.setattr(M, "RC4_WS_CAP", 2)
    e.drain_ws_events()
    assert len(ws.wanted()) <= 2 and S1 in ws.wanted()


def test_rc4_subscription_off_is_sports_active(eng, monkeypatch):
    e, v, got, _ = eng
    ws = TwoSidedWs(clock=lambda: 100.0, log=lambda *a, **kw: None)
    e.ws = ws
    hold(e, "YES", 1, "0.30")
    e._rl_disc = Disc({"aec-w-a": {"id": 1}})
    e.drain_ws_events()
    assert ws.wanted() == {S1}


# --------------------------------------------------- 3. causal freshness

def _quiet_ws(monkeypatch, quiet_s):
    monkeypatch.setattr(W, "CAUSAL_FRESHNESS", True)
    monkeypatch.setenv("PMUS_TWO_SIDED_WS_MAX_QUIET_S", "8")
    now = [1000.0]
    ws = TwoSidedWs(clock=lambda: now[0], log=lambda *a, **kw: None)
    ws.connected, ws.conn_id = True, 1
    ws._want = {S1, "aec-other"}
    t0 = now[0] - quiet_s
    ws._top = {S1: {"bid": D("0.40"), "ask": D("0.45"), "t": t0,
                    "conn": 1}}
    ws._top_qty = {S1: {"bid_qty": D(10), "ask_qty": D(12), "t": t0,
                        "conn": 1}}
    # OTHER markets keep the socket busy: must not make S1 fresh
    ws.ingest({"marketSlug": "aec-other",
               "bids": [{"px": "0.40", "qty": "5"}],
               "offers": [{"px": "0.50", "qty": "5"}]})
    assert ws.last_frame_t == now[0]
    return ws


@pytest.mark.parametrize("quiet_s", [14.7, 600.0, 86400.0])
def test_rc4_quiet_book_is_not_fresh(monkeypatch, quiet_s):
    ws = _quiet_ws(monkeypatch, quiet_s)
    assert ws.fresh_bbo(S1) is None
    d, why = ws.depth_probe(S1)
    assert d is None and why.startswith("stale_quiet")


def test_rc4_quiet_book_was_fresh_before_the_fix(monkeypatch):
    ws = _quiet_ws(monkeypatch, 600.0)
    monkeypatch.setattr(W, "CAUSAL_FRESHNESS", False)
    assert ws.fresh_bbo(S1) is not None          # the RC3 defect
    assert ws.depth_probe(S1)[1] is None


def test_rc4_recent_book_is_fresh_and_venue_ts_counts(monkeypatch):
    ws = _quiet_ws(monkeypatch, 4.0)
    assert ws.fresh_bbo(S1) == {"bid": D("0.40"), "ask": D("0.45")}
    assert ws.depth_probe(S1)[0]["bid_qty"] == D(10)
    # a frame received now but stamped 30 s ago by the venue is not fresh
    ws._top[S1]["venue_lag_s"] = 30.0
    assert ws.fresh_bbo(S1) is None
    assert W.venue_age_s({"timestamp": time.time() - 30}, time.time()) \
        == pytest.approx(30, abs=1)
    assert W.venue_age_s({"bids": []}, time.time()) is None


def test_rc4_max_quiet_never_above_heartbeat(monkeypatch):
    monkeypatch.setenv("PMUS_TWO_SIDED_WS_MAX_QUIET_S", "999")
    assert W.max_quiet_s() == W.IDLE_HEARTBEAT_S


@pytest.mark.parametrize("quiet_s", [14.7, 600.0, 86400.0])
def test_rc4_production_hook_quiet_depth_is_missing_and_resnapshot_queued(
        eng, monkeypatch, quiet_s):
    e, v, got, _ = eng
    monkeypatch.setattr(M, "RC4_RESNAPSHOT", True)
    ws = _quiet_ws(monkeypatch, quiet_s)
    v.__dict__["ws"] = ws
    v.__dict__["_depth"] = {S1: (time.monotonic() - 30.0,
                                 {"bid_qty": D(1), "ask_qty": D(1)})}
    e.__dict__["_rc4_resnap_thread"] = object()      # no thread in test
    e._hybrid_shadow(S1, e.b.m(S1), bbo={"bid": D("0.40"),
                                         "ask": D("0.45")})
    r = recs(got)[-1]
    assert "depth" in r["missing_inputs"]
    assert r["missing_why"]["depth"].startswith(
        "missing_input:fresh_depth")
    assert S1 in e._rc4_resnap_want
    reads = []

    def top_depth(slug):
        reads.append(slug)
        v.__dict__["_depth"][slug] = (time.monotonic(), {
            "bid_qty": D(3), "ask_qty": D(4)})
        return v.__dict__["_depth"][slug][1]
    v.top_depth = top_depth
    assert e._rc4_resnap_once() == 1 and reads == [S1]
    d, why = M.Engine._hybrid_depth_probe(e, S1)
    assert why is None and d["source"] == "public_book_cache"
    # bounded: the same market is not re-queued inside RC4_RESNAP_MIN_S
    assert M.Engine.rc4_request_resnapshot(e, S1) is False


def test_rc4_decision_path_never_reads_the_network(eng, monkeypatch):
    e, v, got, _ = eng
    monkeypatch.setattr(M, "RC4_RESNAPSHOT", True)
    ws = _quiet_ws(monkeypatch, 600.0)
    v.__dict__["ws"] = ws
    e.__dict__["_rc4_resnap_thread"] = object()
    v.top_depth = lambda s: pytest.fail("network read in decision path")
    v.gget = lambda *a, **k: pytest.fail("network read in decision path")
    M.Engine._hybrid_depth_probe(e, S1)


# ------------------------------------------------ 4. event-driven cache

def test_rc4_event_cache_has_no_ttl_and_invalidates_on_events(
        eng, monkeypatch):
    e, v, got, _ = eng
    monkeypatch.setattr(M, "RC4_EVENT_RISK_CACHE", True)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("3"))
    monkeypatch.setattr(M, "_HS_RISK_TTL_S", 0.0)    # TTL would expire
    calls = [0]
    real_rr = type(e).risk_report

    def rr(self):
        calls[0] += 1
        return real_rr(self)
    monkeypatch.setattr(type(e), "risk_report", rr)
    mk = e.b.m(S1)
    for _ in range(5):
        M.Engine._hybrid_sizing(e, S1, mk)
    assert calls[0] == 1
    for ev in ("place", "cancel", "fill", "reserve", "release",
               "uncertain", "account_risk"):
        M.Engine._hs_risk_dirty(e, ev)
        M.Engine._hybrid_sizing(e, S1, mk)
    assert calls[0] == 8


def test_rc4_incremental_unpaired_total_matches_full_walk(eng, monkeypatch):
    e, v, got, _ = eng
    for i in range(50):
        m = e.b.m("aec-u-%d" % i)
        m["pos"] = {"YES": str(i % 7), "NO": "1"}
        m["cost"] = {"YES": str(D(i % 7) * D("0.4")), "NO": "0.5"}
        m["done"] = i % 5 == 0
    full = sum((M.RN1.unmatched_usd(m["pos"], m["cost"]) for m in
                e.b.d["markets"].values() if not m.get("done")), D(0))
    assert M.Engine._rc4_unpaired_total(e) == full
    e.b.m("aec-u-1")["pos"] = {"YES": "9", "NO": "0"}
    e.b.m("aec-u-1")["cost"] = {"YES": "4", "NO": "0"}
    full = sum((M.RN1.unmatched_usd(m["pos"], m["cost"]) for m in
                e.b.d["markets"].values() if not m.get("done")), D(0))
    assert M.Engine._rc4_unpaired_total(e) == full


def test_rc4_act_scope_reads_fresh_account_capacity(eng, monkeypatch):
    e, v, got, _ = eng
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", True)
    monkeypatch.setattr(M, "L5_BRAIN_ACT", True)
    monkeypatch.setattr(M, "L5_BRAIN_ACT_SCOPE", frozenset({"x"}))
    seen = []

    def ar(self, fresh=False):
        seen.append(fresh)
        self._acct_risk = (time.monotonic(),
                           {"ok": True, "drawdown": {"capacity_usd": "7"}})
        M.Engine._hs_risk_dirty(self, "account_risk")
        return self._acct_risk[1]
    monkeypatch.setattr(type(e), "account_risk", ar)
    sz = M.Engine._hybrid_sizing(e, S1, e.b.m(S1))
    assert seen == [True]
    cap = [c for c in sz["caps"] if c["name"] == "account_capacity"][0]
    assert cap["room"] == D("7")


def test_rc4_perf_active_path_median_below_1ms(eng, monkeypatch):
    e, v, got, _ = eng
    monkeypatch.setattr(M, "RC4_EVENT_RISK_CACHE", True)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("3"))
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", True)
    for i in range(2000):
        m = e.b.m("aec-old-%d" % i)
        m["done"] = i % 2 == 0
        m["pos"] = {"YES": "5", "NO": "3"}
        m["cost"] = {"YES": "2.5", "NO": "1.2"}
    e._acct_risk = (time.monotonic(),
                    {"ok": True, "drawdown": {"capacity_usd": "10"}})
    mk = e.b.m(S1)
    for i in range(120):
        e.__dict__.pop("_hs_trig", None)
        if i % 40 == 0:
            M.Engine._hs_risk_dirty(e, "fill")
        e._hybrid_shadow(S1, mk, forced="decision",
                         bbo={"bid": D("0.88"), "ask": D("0.89")})
    r = recs(got)[-100:]
    med = sorted(x["eval_ms"] for x in r)[50]
    inp = sorted(x["eval_inputs_ms"] for x in r)[50]
    print("RC4_PERF median_eval_ms=%s inputs_ms=%s" % (med, inp))
    assert med < 1.0, (med, inp)


# ---------------------------------------------- 5. calibrated adverse

def _book():
    return {"YES": {"bids": [(D("0.40"), D(50))], "asks": [(D("0.45"),
                                                            D(50))]},
            "NO": {"bids": [(D("0.55"), D(50))], "asks": [(D("0.60"),
                                                           D(50))]}}


def test_rc4_calibrated_adverse_sports_uses_measured_markout():
    c = HS.config({"PMUS_RC4_CALIBRATED_ADVERSE": "1"})
    r = HS.evaluate({"YES": 0, "NO": 0}, {"YES": 0, "NO": 0}, book=_book(),
                    lane="sports", grow_qty=5, cfg=c)
    ent = [a for a in r["alternatives"] if a.get("entry")]
    assert ent and all(a["adverse_source"].startswith(
        "calibration_08688e1bf:sports_opening_300s") for a in ent)
    assert all(a["adverse_ci"] == [D("0.006"), D("0.050")] for a in ent)
    assert "adverse_selection" not in r["missing_inputs"]


def test_rc4_unsupported_lane_adverse_is_missing_never_zero():
    c = HS.config({"PMUS_RC4_CALIBRATED_ADVERSE": "1"})
    r = HS.evaluate({"YES": 0, "NO": 0}, {"YES": 0, "NO": 0}, book=_book(),
                    lane="weather", grow_qty=5, cfg=c)
    assert "adverse_selection" in r["missing_inputs"]
    assert all(not a["admissible"] for a in r["alternatives"][1:])


def test_rc4_adverse_off_keeps_flat_allowance():
    r = HS.evaluate({"YES": 0, "NO": 0}, {"YES": 0, "NO": 0}, book=_book(),
                    lane="sports", grow_qty=5, cfg=HS.config({}))
    ent = [a for a in r["alternatives"] if a.get("entry")]
    assert all(a["adverse_source"] == "configured_allowance" for a in ent)


# -------------------------------------------------- 1/6. reward funnel

def test_rc4_reward_funnel_states_and_blockers(eng, monkeypatch):
    from src import pmus_sports_rewards as RW
    e, v, got, _ = eng
    monkeypatch.setattr(M, "rewards_on", lambda: True)
    monkeypatch.setattr(RW, "paying_period",
                        lambda prog, *a, **k: {"maxSpread": 3}
                        if prog.get("pay") else None)
    ws = TwoSidedWs(clock=lambda: 100.0, log=lambda *a, **kw: None)
    v.__dict__["ws"] = ws
    e._rl_disc = Disc({"aec-p1": {"pay": 1}, "aec-p2": {"pay": 1},
                       "aec-np": {"pay": 0}, "aec-none": None})
    ws._want = {"aec-p1"}
    e._rc4_rl_rank = {"paying": 2, "qualified": 0, "actionable": 0,
                      "rejected": {"no_independent_fair": 2}}
    f = M.Engine.rc4_reward_funnel(e, force=True)
    assert (f["discovered"], f["with_programme"], f["paying"],
            f["subscribed"], f["depth_complete"], f["qualified"],
            f["actionable"]) == (4, 3, 2, 1, 0, 0, 0)
    assert f["blockers"]["paying"] == {"no_programme:not_paying_now": 1}
    assert f["blockers"]["subscribed"] == {"ws:not_subscribed": 1}
    assert list(f["blockers"]["depth_complete"]) == ["ws:no_depth_seen"]
    assert f["blockers"]["qualified"] == {"no_independent_fair": 2}
    assert any(k == "L5_REWARD_FUNNEL" for k, _ in got)


def test_rc4_reward_shadow_rank_theoretical_never_changes_action():
    rec = {"chosen": "HOLD", "alternatives": [
        {"alternative": "HOLD", "admissible": True, "score": D("0"),
         "reward_plan_projection": {"status": "zero", "payable_usd": 0}},
        {"alternative": "ENTER_YES", "admissible": True, "score": D("-0.1"),
         "reward_plan_projection": {"status": "unavailable",
                                    "payable_usd": 0.0,
                                    "theoretical_usd": 2.0}}]}
    RB.shadow_rank(rec)
    assert rec["chosen"] == "HOLD"
    sr = rec["reward_shadow_rank"]
    assert sr["order"] == ["HOLD", "ENTER_YES"]
    assert sr["status"].startswith("THEORETICAL")
    assert sr["affects_action"] is False
    # calibrated (modeled): payable delta enters the SHADOW order only
    rec["alternatives"][1]["reward_plan_projection"] = {
        "status": "modeled", "payable_usd": 1.5}
    RB.shadow_rank(rec)
    assert rec["reward_shadow_rank"]["order"] == ["ENTER_YES", "HOLD"]
    assert rec["chosen"] == "HOLD"


def test_rc4_act_mode_carries_no_scalar_reward():
    r = HS.evaluate({"YES": 0, "NO": 0}, {"YES": 0, "NO": 0}, book=_book(),
                    lane="sports", grow_qty=5, reward_rate=D("5"),
                    reward_verified=False, cfg=HS.config({}))
    assert all(a.get("reward_marginal", 0) == 0 for a in r["alternatives"]
               if "reward_marginal" in a)
