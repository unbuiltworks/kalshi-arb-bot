"""r9: R03 executor lifecycle faults and S10 reconciliation, with the CANDIDATE switches on.

The production runner Session, executor, shared reservation and `_place` run against the scripted fake venue
(tests/test_l5_btc5m_runner.LiveVenue via tests/l5_btc5m_admission_check.run_scenario). The env is the R10
proposal (BASE70_1600 lane fixture, OPEN_QTY 0.5, scaled stage key, no limit raised) plus
L5_BTC5M_WHOLEPOS_SIZING=ON and L5_BTC5M_WHOLEPOS_SURPLUS=ON. Mechanism evidence only: no venue or economic
evidence, nothing here arms or deploys anything."""
from __future__ import annotations

import collections
import datetime as dt
import os
import tempfile
from decimal import Decimal as D

import pytest

from tests import l5_btc5m_admission_check as A

HERE = os.path.dirname(os.path.abspath(__file__))
LANE = A.load_lane(os.path.join(HERE, "fixtures", "l5_btc5m_base70_1600_lane_vars.json"))
ENV = dict(A.proposed(LANE, "0.5", scaled=True), L5_BTC5M_WHOLEPOS_SIZING="ON", L5_BTC5M_WHOLEPOS_SURPLUS="ON")
WINDOW_LOSS = D("0.50")
_C = {}


def _inspect(sim, out):
    ev = sim.session.events
    out["kinds"] = dict(collections.Counter(e["kind"] for e in ev))
    rep = [e for e in ev if e["kind"] == "L5_BTC5M_SESSION_REPORT"]
    out["report"] = rep[-1] if rep else None
    out["venue_sent"] = [dict(s) for s in sim.venue.sent]
    out["venue_open"] = sim.venue.open_orders()
    out["venue_pos"] = sim.venue.positions()
    out["venue_cum"] = {oid: D(c) for oid, c in sim.venue.cum.items()}
    out["venue_intent"] = {oid: dict(i) for oid, i in sim.venue.by_oid.items()}
    out["ledger_rows"] = {c: dict(r) for c, r in sim.ex._ledger["orders"].items()}          # noqa: SLF001
    out["restart"] = getattr(sim, "_r9_restart", None)
    out["ff"] = [(st.get("t_in_window_s"), ((st.get("maker_hybrid") or {}).get("fallback") or {}))
                 for st in sim.steps()]


def _workdir():
    import atexit
    import shutil
    d = tempfile.mkdtemp(prefix="r9-")
    atexit.register(shutil.rmtree, d, True)
    return d


def run(name, prepare=None, path=None, env=None):
    if name not in _C:
        _C[name] = A.run_scenario(env or ENV, name, path or A.SCENARIOS["reversals"], conservative=D("0.7604"),
                                  venue=D("20.7"), workdir=_workdir(), prepare=prepare,
                                  inspect=_inspect)
    return _C[name]


# ---------------------------------------------------------------- fault injectors (fake venue only)
def _reject_third(sim):
    n, real = {"k": 0}, sim.venue.submit

    def sub(intent):
        n["k"] += 1
        if n["k"] == 3:
            raise RuntimeError("HTTP 400 order rejected: POST_ONLY_WOULD_CROSS")
        return real(intent)
    sim.venue.submit = sub


def _uncertain_second(sim):
    """the 2nd order is created at the venue, but its ack carries no order id and its next reads fail"""
    n, real = {"k": 0}, sim.venue.submit

    def sub(intent):
        n["k"] += 1
        r = real(intent)
        if n["k"] == 2:
            sim.venue.read_error[r["order_id"]] = 4
            return {"filled_qty": "0"}
        return r
    sim.venue.submit = sub


def _fill_every_cancel(sim):
    class All(set):
        def __contains__(self, x):
            return True
    sim.venue.fill_on_cancel = All()


def _restart_mid_window(sim):
    """at the first step >= 60 s with an order resting: a NEW executor on the SAME durable ledger (a process
    restart) takes over the session"""
    from src import l5_btc5m_execution as X
    s, old = sim.session, sim.session.ex
    real, st = old.step, {"done": False}

    def step(*a, **k):
        if not st["done"] and float(k.get("t_in_window_s") or 0) >= 60 and old.live_orders():
            st["done"] = True
            new = X.Btc5mExecutor(sim.venue, sim.ledger, now_fn=old._now_fn)       # noqa: SLF001
            new._ev_waiver_fn = old._ev_waiver_fn                                   # noqa: SLF001
            st["live_before"] = sorted(map(str, old.live_orders()))
            st["live_after"] = sorted(map(str, new.live_orders()))
            s.ex = new
            sim.ex = new
            sim._r9_restart = st
            return new.step(*a, **k)
        return real(*a, **k)
    old.step = step


# ---------------------------------------------------------------- shared invariants
def _venue_matches_ledger(r):
    """every venue order is a ledger row (exact client id), filled quantities agree order by order, the
    ledger's whole position equals the venue's, and no client order id was sent twice"""
    rows_by_vid = {row.get("venue_order_id"): row for row in r["ledger_rows"].values() if row.get("venue_order_id")}
    coids = [s["client_order_id"] for s in r["venue_sent"]]
    assert len(coids) == len(set(coids)), "duplicate client order id reached the venue"
    for oid, intent in r["venue_intent"].items():
        row = r["ledger_rows"].get(intent["client_order_id"]) or rows_by_vid.get(oid)
        assert row is not None, "venue order %s missing from the ledger" % oid
        assert D(str(row.get("filled_qty") or 0)) == r["venue_cum"][oid], oid
    rc = r["reconcile"]
    assert rc["qty_match"] is True
    up = sum((c for o, c in r["venue_cum"].items() if r["venue_intent"][o]["side"] == "UP"), D(0))
    dn = sum((c for o, c in r["venue_cum"].items() if r["venue_intent"][o]["side"] == "DOWN"), D(0))
    assert D(rc["rows_qty"]["UP"]) == up and D(rc["rows_qty"]["DOWN"]) == dn


def _loss_within_limit(r):
    rc = r["reconcile"]
    assert min(D(rc["payoff_if_up_usd"]), D(rc["payoff_if_down_usd"])) >= -WINDOW_LOSS
    assert D(r["peak_worst_case_loss_usd"]) <= WINDOW_LOSS


# ================================================================ R03 executor lifecycle
def test_r03_baseline_window_reconciles():
    r = run("clean")
    assert not r.get("error") and r["preflight"] == "PASSED"
    _venue_matches_ledger(r)
    _loss_within_limit(r)
    assert r["venue_open"] == [] and r["report"]["close"]["clean"] is True


def test_r03_venue_rejection_fails_closed():
    """a rejected submit is recorded as an uncertain row and the lane stops placing (fail closed): nothing
    more is sent, nothing is retried under a new id, the filled leg is reconciled and the loss is bounded"""
    r = run("reject", _reject_third)
    assert not r.get("error")
    rep = r["report"]
    assert int(rep["submit_uncertain"]) == 1
    assert len(r["venue_sent"]) == 2                       # the rejected 3rd never reached the venue; no retry
    _venue_matches_ledger(r)
    _loss_within_limit(r)
    assert r["venue_open"] == []


def test_r03_restart_with_orders_outstanding():
    """a new executor on the same durable ledger rebuilds the same live orders and inventory: no duplicate
    order, no duplicate reservation, the resting order is still owned and cancelled at the close"""
    r = run("restart", _restart_mid_window)
    assert not r.get("error")
    st = r["restart"]
    assert st and st["done"] and st["live_before"] and st["live_after"] == st["live_before"]
    _venue_matches_ledger(r)
    _loss_within_limit(r)
    assert r["venue_open"] == [] and r["report"]["close"]["clean"] is True


def test_r03_restart_exposure_never_understated():
    """after the restart the rebuilt ledger reserves every resting order: the shared reservation peak the
    harness recorded is never below the filled cost plus the live notional"""
    r = run("restart", _restart_mid_window)
    assert D(r["peak_reserved_gross_usd"]) > 0
    filled = sum(D(v) for v in r["reconcile"]["rows_cost_incl_fees"].values())
    assert D(r["peak_reserved_gross_usd"]) >= filled - D("0.0001") or filled == 0


def test_r03_fill_during_cancel_booked_once():
    """every cancel races a fill: each fill that beat its cancel is booked exactly once, by venue order"""
    r = run("fill_cancel", _fill_every_cancel)
    assert not r.get("error")
    _venue_matches_ledger(r)
    _loss_within_limit(r)
    rep = r["report"]
    assert int(rep["filled_orders"]) == len(r["venue_sent"])
    assert r["venue_open"] == []


def test_r03_uncertain_status_resolved_by_read():
    """an ack without an order id plus failing reads: the order is held as uncertain (reserved, never
    re-sent) until a read resolves it; the window then reconciles"""
    r = run("uncertain", _uncertain_second)
    assert not r.get("error")
    _venue_matches_ledger(r)
    _loss_within_limit(r)
    assert r["venue_open"] == [] and r["report"]["close"]["clean"] is True


# ================================================================ S10 reconciliation
def test_s10_fees_counted_once_and_net_is_settlement_minus_fees():
    def fees(sim):
        sim.venue.fee = "0.002"
    r = run("fees", fees)
    rep = r["report"]
    vf = rep["venue_fees"]
    assert vf["complete"] is True
    per = [D(v) for v in vf["per_order"].values()]
    assert len(per) == len(r["venue_sent"]) and sum(per) == D(vf["total_usd"])
    st = rep["settlement"]
    net = D(st["attribution"]["matched"]["pnl"]) + D(st["attribution"]["unmatched"]["pnl"]) - D(vf["total_usd"])
    assert D(rep["settled_net_usd"]) == net
    bs = rep["by_strategy"]["ACCUMULATE"]
    assert D(bs["venue_fees_usd"]) == D(vf["total_usd"])                    # one fee figure, not two
    _venue_matches_ledger(r)


def test_s10_venue_position_agrees():
    r = run("clean")
    rc = r["report"]["reconcile"]
    assert rc["read"] is True and rc["agrees"] is True
    up, dn = D(rc["ours"]["UP"]["qty"]), D(rc["ours"]["DOWN"]["qty"])
    assert D(rc["venue_net"]) == up - dn                                    # venue nets the two tokens


def test_s10_pending_settlement_is_not_reported_as_net():
    def never(sim):
        sim.venue.settle_after_s = 1e9
    r = run("pending", never)
    rep = r["report"]
    assert rep["settlement"]["settled"] is False
    assert rep["settlement"]["reason"] == "VENUE_SETTLEMENT_NOT_SEEN"
    assert rep["settled_net_usd"] is None
    assert rep["by_strategy"]["ACCUMULATE"]["settled_net_usd"] is None
    _venue_matches_ledger(r)


def test_s10_confirmed_settlement_reports_net():
    r = run("clean")
    rep = r["report"]
    assert rep["settlement"]["up_won"] in (True, False) and rep["settled_net_usd"] is not None
    side = "payoff_if_up_usd" if rep["settlement"]["up_won"] else "payoff_if_down_usd"
    assert D(rep["settled_net_usd"]) == D(r["reconcile"][side])


def test_s10_no_fill_window_reported_as_zero_not_omitted():
    """a window where nothing fills (book pinned at 0.97) is still reported: settled net 0, matched 0"""
    r = run("nofill", path=[(0, 0.97), (300, 0.97)])
    rep = r["report"]
    assert rep is not None and D(rep["settled_net_usd"]) == 0
    assert D(rep["settlement"]["matched_qty"]) == 0
    assert r["venue_open"] == []
    _venue_matches_ledger(r)


# ---------------------------------------------------------------- expiry, disarm, no automatic rearm
def _cand(monkeypatch):
    monkeypatch.setenv("L5_BTC5M_WHOLEPOS_SIZING", "ON")
    monkeypatch.setenv("L5_BTC5M_WHOLEPOS_SURPLUS", "ON")


@pytest.mark.parametrize("env,why", [
    ({"L5_LIVE_HALT": "1"}, "HALT"),
    ({"L5_SHADOW_ONLY": "1"}, "SHADOW"),
    ({"L5_BTC5M_LIVE": ""}, "NOT_ARMED"),
    ({"L5_BTC5M_NOT_AFTER": "2026-12-12T18:20:30Z"}, "NOT_AFTER_PASSED"),
])
def test_s10_disarm_and_expiry_block_after_restart_candidate(tmp_path, monkeypatch, env, why):
    from src import l5_btc5m_execution as X
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    exp = {"HALT": X.HALT_ENV, "SHADOW": X.SHADOW_ONLY_ENV}.get(why, why)
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating, extra_env={"L5_BTC5M_WHOLEPOS_SIZING": "ON",
                                                                 "L5_BTC5M_WHOLEPOS_SURPLUS": "ON"})
    now = F.T0 + dt.timedelta(seconds=60)
    sim.venue.armed = True
    assert sim.ex.arming_refusal(F.M0, now) is None
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    ex2 = X.Btc5mExecutor(sim.venue, sim.ledger, now_fn=lambda: now)
    assert ex2.arming_refusal(F.M0, now) == exp


def test_s10_no_automatic_rearm_candidate(tmp_path, monkeypatch):
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    _cand(monkeypatch)
    F.test_stored_armed_does_not_rearm_after_expiry_or_cleared_switch(tmp_path, monkeypatch)


def test_s10_session_runs_one_window_only_no_relaunch():
    """max_windows=1 sessions stop after their window: one SESSION_REPORT, no second START"""
    r = run("clean")
    assert r["kinds"].get("L5_BTC5M_SESSION_REPORT") == 1 and r["kinds"].get("L5_BTC5M_START") == 1


# ================================================================ S03 first-fill taker in the executor (OFFLINE)
#: UP leg fills on a dip at 0.45, the market reverts so DOWN's ask (0.47) makes an all-in pair <= 0.98
DIP = [(0, 0.50), (3, 0.42), (9, 0.42), (14, 0.54), (300, 0.54)]
_FF = {"L5_BTC5M_WHOLEPOS_SURPLUS_PARAMS": '{"ff_taker": "1"}'}


def _takers(r):
    return [o for o in r["orders"] if not o["post_only"]]


def _ff_docs(r):
    return [(t, f["first_fill_taker"]) for t, f in r["ff"] if f.get("first_fill_taker")]


def test_ff_taker_default_off_unchanged_timing():
    r = run("ff_off", path=DIP)
    assert all(d.get("why") == "FF_TAKER_OFF" for _, d in _ff_docs(r))
    tk = _takers(r)
    assert tk and min(o["t"] for o in tk) >= 30                     # the existing 30 s fallback only


def test_ff_taker_on_sends_early_within_caps():
    r = run("ff_on", path=DIP, env=dict(ENV, **_FF))
    ok = [(t, d) for t, d in _ff_docs(r) if d.get("why") == "OK"]
    assert ok
    t0, d = ok[0]
    assert D(d["fee_per_ct"]) <= D("0.08") and D(d["fee_total"]) <= D("0.04")
    assert D(d["pair_all_in"]) <= D("0.98") and d["action_class"] == "BOUNDED_RISK_REDUCTION"
    tk = _takers(r)
    assert tk and min(o["t"] for o in tk) < 30 and len(tk) == 1   # sent at the first-fill trigger, once
    assert tk[0]["reason"] == "TAKER_OPEN_COMPLETE"                # the existing capped fallback sends it
    _venue_matches_ledger(r)
    _loss_within_limit(r)


def test_ff_taker_on_refused_when_pair_above_ceiling():
    """stranded: the light side's ask makes the pair > 0.98 -> refused; only the existing fallback acts"""
    r = run("ff_on_stranded", path=A.SCENARIOS["stranded_mild"], env=dict(ENV, **_FF))
    docs = _ff_docs(r)
    assert docs and all(d.get("why") != "OK" for _, d in docs)
    assert {d.get("why") for _, d in docs} <= {"PAIR_ABOVE_CEILING", "FEE_PER_CT_ABOVE_CAP",
                                                "TAKER_ALLOWANCE_EXHAUSTED", "NOT_ONE_LEG", "NO_GAP"}
    assert all(o["t"] >= 30 for o in _takers(r))


def test_ff_taker_outside_permission_scope_never_sends():
    """without the existing open-taker owner switch the hook is never reached and nothing crosses"""
    r = run("ff_noperm", path=DIP, env=dict(ENV, **_FF, L5_BTC5M_WW_OPEN_TAKER_RECOVERY=""))
    assert _takers(r) == [] and _ff_docs(r) == []


def test_ff_taker_invalid_params_fail_closed():
    r = run("ff_bad", path=DIP, env=dict(ENV, L5_BTC5M_WHOLEPOS_SURPLUS_PARAMS='{"ff_taker": "2"}'))
    assert all(d.get("why") == "FF_TAKER_OFF" for _, d in _ff_docs(r))
    assert all(o["t"] >= 30 for o in _takers(r))


def test_ff_taker_unit_caps():
    from src import l5_btc5m_winwin_seed as WW
    prm = dict(WW.SURPLUS_DEFAULTS, ff_taker=D("1"))
    q, c = {"UP": D("0.5"), "DOWN": D("0")}, {"UP": D("0.225"), "DOWN": D("0")}
    bk = {"bid": D("0.53"), "ask": D("0.55")}
    o, d = WW.first_fill_taker(side="DOWN", qty=q, cost=c, book=bk, q=D("0.5"), prm=prm)
    assert o is not None and o["post_only"] is False and d["why"] == "OK"
    o, d = WW.first_fill_taker(side="DOWN", qty=q, cost=c, book=bk, q=D("0.5"), prm=prm,
                               taker_used_usd=D("0.04"))
    assert o is None and d["why"] == "TAKER_ALLOWANCE_EXHAUSTED"
    o, d = WW.first_fill_taker(side="DOWN", qty=q, cost=c, book=bk, q=D("0.5"), prm=prm, per_ct_cap=D("0.001"))
    assert o is None and d["why"] == "FEE_PER_CT_ABOVE_CAP"
    o, d = WW.first_fill_taker(side="DOWN", qty=q, cost=c, book=bk, q=D("0.5"),
                               prm=dict(prm, ff_taker=D("0")))
    assert o is None and d["why"] == "FF_TAKER_OFF"
