"""PARTIAL-PAIR GATE for the two-sided Win-Win PAIR mode ({"phased": 2, "two_sided_open": true}).

Problem (6af47922): the initial pair was ESTABLISHED only when min(qty) >= add_qty or
(min(qty) > 0 and |qtyUP - qtyDOWN| < min_qty). Partial maker fills leave matched qty at
0.36-0.48 with an imbalance, so post-pair accumulation never started.

Rule (src/l5_btc5m_winwin_seed.py, propose_set, two-sided path only), recomputed statelessly from
FILLED inventory every step:
    ESTABLISHED iff (legacy shape OR matched >= min_qty)
                and filled floor = min(qty) - (cost_UP + cost_DOWN) > 0   (all-in costs incl. fees)
                and subset_risk(filled, every outstanding non-own order) is within limits.
An unprofitable pair (full or partial) and a profitable matched lot whose residual makes the floor
<= 0 stay PENDING (heavy side suppressed, light side completes the gap). One-sided, late-phase and
executor guards unchanged; every proposed set still passes subset_risk and set_reserve_ok.

Driven through the production runner + executor on the simulated venue of
tests/test_l5_btc5m_winwin_live_fix2.py. Offline and deterministic; not evidence about the
real venue or economics."""
from __future__ import annotations

import json
import math
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_pairfirst as P
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_winwin_twosided as T

UP, DN = WW.UP, WW.DOWN
CFG = P.CFG
LIM = P.LIM
BASE_SHA = "6af479227505580dd2013929d360269bf83114b2"
_OLD = {}
BOOK = {"bid": "0.55", "ask": "0.57"}


def old_module():
    if "m" not in _OLD:
        import importlib.util
        import os
        import subprocess
        import sys
        import tempfile
        try:
            src = subprocess.run(["git", "show", BASE_SHA + ":src/l5_btc5m_winwin_seed.py"],
                                 cwd=os.path.dirname(__file__), capture_output=True, check=True).stdout
            fn = os.path.join(tempfile.mkdtemp(), "ww_base_6af47922.py")
            with open(fn, "wb") as fh:
                fh.write(src)
            spec = importlib.util.spec_from_file_location("ww_base_6af47922", fn)
            mod = importlib.util.module_from_spec(spec)
            sys.modules["ww_base_6af47922"] = mod
            spec.loader.exec_module(mod)
            _OLD["m"] = mod
        except Exception:                                      # noqa: BLE001
            _OLD["m"] = None
    return _OLD["m"]


def gate(q, c, pending=(), limits=LIM, t=30):
    out, tr = WW.propose_set(qty=q, cost=c, pending=list(pending), fills=[], book=BOOK,
                             t_in_window_s=t, cfg=CFG, cap_usd=D("2"), limits=limits)
    return out, tr


# ------------------------------------------------------------------ unit
def test_unit_profitable_partial_pair_unlocks():
    # 0.48 / 0.36 filled, all-in 0.20 + 0.12 = 0.32 < matched 0.36: floor +0.04
    q, c = {UP: D("0.48"), DN: D("0.36")}, {UP: D("0.20"), DN: D("0.12")}
    out, tr = gate(q, c)
    assert tr["initial_pair"] == "ESTABLISHED" and "refused" not in tr
    assert D(tr["initial_pair_gate"]["filled_floor"]) == D("0.04")
    old = old_module()
    if old is not None:
        _, otr = old.propose_set(qty=q, cost=c, pending=[], fills=[], book=BOOK, t_in_window_s=30,
                                 cfg=CFG, cap_usd=D("2"), limits=LIM)
        assert otr["initial_pair"] == "PENDING"                 # the bug


def test_unit_positive_matched_margin_but_residual_floor_negative_stays_pending():
    # matched lot 0.36 at pair cost 0.50 + 0.40 = 0.90 < 1 (positive matched margin +0.036), but the
    # residual 0.12 UP at 0.50 makes the filled floor 0.36 - (0.24 + 0.144) = -0.024
    q, c = {UP: D("0.48"), DN: D("0.36")}, {UP: D("0.24"), DN: D("0.144")}   # floor -0.024
    out, tr = gate(q, c)
    assert tr["initial_pair"] == "PENDING" and tr["refused"] == {UP: "INITIAL_PAIR_FIRST"}
    assert all(o["side"] == DN for o in out)


def test_unit_unprofitable_full_pair_stays_pending():
    q, c = {UP: D("0.5"), DN: D("0.5")}, {UP: D("0.30"), DN: D("0.25")}      # pair cost 1.10
    _, tr = gate(q, c)
    assert tr["initial_pair"] == "PENDING"
    q, c = {UP: D("0.5"), DN: D("0.5")}, {UP: D("0.25"), DN: D("0.25")}      # floor exactly 0
    _, tr = gate(q, c)
    assert tr["initial_pair"] == "PENDING"
    q, c = {UP: D("0.5"), DN: D("0.5")}, {UP: D("0.24"), DN: D("0.24")}      # floor +0.02
    _, tr = gate(q, c)
    assert tr["initial_pair"] == "ESTABLISHED"


def test_unit_outstanding_order_worst_subset_breach_blocks():
    q, c = {UP: D("0.48"), DN: D("0.36")}, {UP: D("0.20"), DN: D("0.12")}
    big = [(UP, D("3"), D("0.40"), D("0"))]                    # an outstanding order that could breach
    _, tr = gate(q, c, pending=big)
    assert tr["initial_pair"] == "PENDING" and tr["initial_pair_gate"]["risk_ok"] is False


def test_unit_nothing_matched_or_flat_pending():
    _, tr = gate({UP: D("0.5"), DN: D("0")}, {UP: D("0.2"), DN: D("0")})
    assert tr["initial_pair"] == "PENDING"
    _, tr = gate(dict(T.Z), dict(T.Z), t=5)
    assert tr["initial_pair"] == "PENDING"


def test_unit_one_sided_and_late_unchanged():
    one = WW.config({WW.PARAMS_ENV: T.ONE_SIDED})
    out, tr = WW.propose_set(qty=dict(T.Z), cost=dict(T.Z), pending=[], fills=[], book=BOOK,
                             t_in_window_s=5, cfg=one)
    assert tr == {"why": "TWO_SIDED_OFF"}
    old = old_module()
    q, c = {UP: D("0.48"), DN: D("0.36")}, {UP: D("0.20"), DN: D("0.12")}
    kw = dict(qty=q, cost=c, pending=[], fills=[], book=BOOK, t_in_window_s=CFG["last_add_s"],
              cfg=CFG, cap_usd=D("2"), limits=LIM)
    out, tr = WW.propose_set(**kw)
    assert "initial_pair" not in tr
    if old is not None:
        assert old.propose_set(**kw)[0] == out


# ------------------------------------------------------------------ simulated venue
def _partial_once(sim, frac):
    """Every order fills only `frac` of its size on its first crossing and never more (the stuck
    partial-fill regime seen live: matched stops below add_qty with an imbalance)."""
    seen = set()

    def book(market):
        q = sim.path(sim.clock() - F.T0.timestamp())
        bid, ask = D(q["bid"]), D(q["ask"])
        v = sim.venue
        for oid, intent in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired or oid in seen:
                continue
            px = D(str(intent["price"]))
            sa = ask if intent["side"] == "UP" else D(1) - bid
            sb = bid if intent["side"] == "UP" else D(1) - ask
            if sa <= px or sb < px:
                seen.add(oid)
                got = (D(str(intent["qty"])) * frac).quantize(D("0.01"))
                if got > 0:
                    v.fill(oid, got)
        return q

    sim.session.book_fn = book
    sim._book = book


def _hook_partial(frac):
    return lambda sim: _partial_once(sim, frac)


def run(tmp_path, mp, name, *, frac=None, mode="partial_once", base=False, hook=None):
    path, px = P.TABLE[name] if name in P.TABLE else EXTRA[name]
    if base:
        old = old_module()
        if old is None:
            pytest.skip("base commit unavailable")
        mp.setattr(WW, "propose_set", old.propose_set)
    hooks = []
    if frac is not None and mode == "partial_once":
        hooks.append(_hook_partial(frac))
    if hook is not None:
        hooks.append(hook)

    def h(sim):
        for x in hooks:
            x(sim)
    partial = frac if (frac is not None and mode == "partial_then_full") else None
    sim, rep, r, calls = P.run(tmp_path, mp, path, px, partial=partial, hook=h if hooks else None)
    return sim, rep, r, calls


def metrics(sim, rep, r, calls):
    s = P.summary(r, rep)
    up, dn, cu, cd = r["up"], r["dn"], r["cu"], r["cd"]
    m = min(up, dn)
    hi = UP if up >= dn else DN
    avg_hi = (cu / up if hi == UP else cd / dn) if max(up, dn) > 0 else D(0)
    matched_cost = (cu / up * m if up else D(0)) + (cd / dn * m if dn else D(0))
    worst_floor = None
    for c in calls:
        snap = c["tr"].get("snapshot") or {}
        q = c["qty"]
        cc = {k: D(v) for k, v in (snap.get("cost") or {}).items()} if snap.get("cost") else None
        if cc:
            f_ = min(q[UP], q[DN]) - cc[UP] - cc[DN]
            worst_floor = f_ if worst_floor is None else min(worst_floor, f_)
    est = [c for c in calls if c["tr"].get("initial_pair") == "ESTABLISHED"]
    return {"pairs": m, "matched_profit": m - matched_cost,
            "residual": abs(up - dn), "residual_cost": (max(up, dn) - m) * avg_hi,
            "net": s["settled_pnl"], "end_floor": m - cu - cd,
            "worst_floor_seen": worst_floor, "orders": len(F.ww_orders(sim)),
            "cancels": len(sim.venue.cancelled), "established_steps": len(est),
            "first_established_t": est[0]["t"] if est else None}


def _show(capsys, tag, d):
    with capsys.disabled():
        print("\nPARTIALPAIR", tag, json.dumps({k: (str(round(v, 4)) if isinstance(v, D) else v)
                                                for k, v in d.items()}, default=str))


def _gate_invariants(calls):
    """Every ESTABLISHED step had positive filled floor and risk_ok; every proposal is within limits."""
    for c in calls:
        tr = c["tr"]
        if tr.get("initial_pair") == "ESTABLISHED":
            g = tr["initial_pair_gate"]
            assert D(g["filled_floor"]) > 0 and g["risk_ok"] is True, (c["t"], g)
        if c["out"] and tr.get("subset_risk"):
            assert tr["subset_risk"]["ok"]
        if tr.get("initial_pair") == "PENDING":
            q = c["qty"]
            tot = {s: q[s] + sum(ql for sd, ql, _, _ in c["kw"]["pending"] if sd == s) for s in (UP, DN)}
            hv = [s for s in (UP, DN) if tot[s] > tot[DN if s == UP else UP]]
            assert all(o["side"] not in hv for o in c["out"]), c


def trend_after_fill(t):
    """chop briefly (one side fills), then UP rallies hard and never returns."""
    if t < 25:
        return P._q(D("0.50") + D(str(round(0.03 * math.sin(t / 4.0), 2))))
    return P._q(D("0.50") + D("0.004") * D(int(t - 25)))


EXTRA = {"trend_after_fill": (trend_after_fill, "1")}


@pytest.mark.parametrize("frac", [D("0.72"), D("0.9")])
@pytest.mark.parametrize("name", ["reversals", "chop_fast", "oscillating"])
def test_sim_partial_fills_unlock_and_accumulate(tmp_path, monkeypatch, capsys, name, frac):
    sim, rep, r, calls = run(tmp_path, monkeypatch, name, frac=frac)
    m = metrics(sim, rep, r, calls)
    _show(capsys, f"{name}_f{frac}", m)
    _gate_invariants(calls)
    P.assert_limits(r, rep)
    # a partial pair below add_qty with an imbalance reached ESTABLISHED (impossible at 6af47922)
    partial_est = [c for c in calls if c["tr"].get("initial_pair") == "ESTABLISHED"
                   and 0 < min(c["qty"][UP], c["qty"][DN]) < CFG["add_qty"]
                   and abs(c["qty"][UP] - c["qty"][DN]) >= CFG["min_qty"]]
    if frac == D("0.9"):
        assert partial_est                                  # profitable partial pair unlocked
    if frac == D("0.72") and name != "oscillating":
        assert not partial_est                              # floor <= 0 partial: stays pending


@pytest.mark.parametrize("name", ["one_way", "trend_after_fill", "up_trend", "lock_then_trend"])
def test_sim_trend_after_one_fill_bounded(tmp_path, monkeypatch, capsys, name):
    sim, rep, r, calls = run(tmp_path, monkeypatch, name, frac=D("0.72"))
    m = metrics(sim, rep, r, calls)
    _show(capsys, f"trend_{name}", m)
    _gate_invariants(calls)
    P.assert_limits(r, rep)


def test_sim_repeated_reversals_full_fills(tmp_path, monkeypatch, capsys):
    sim, rep, r, calls = run(tmp_path, monkeypatch, "reversals")
    m = metrics(sim, rep, r, calls)
    _show(capsys, "reversals_full", m)
    _gate_invariants(calls)
    P.assert_limits(r, rep)
    assert m["pairs"] > CFG["add_qty"]


def test_restart_stateless_gate(tmp_path, monkeypatch):
    """A fresh executor on the same ledger rebuilds the same filled inventory; the stateless gate
    on it gives the answer the last in-run step gave for that inventory."""
    sim, rep, r, calls = run(tmp_path, monkeypatch, "reversals", frac=D("0.72"))
    import datetime as dt
    ex2 = X.Btc5mExecutor(sim.venue, sim.ledger,
                          now_fn=lambda: dt.datetime.fromtimestamp(sim.clock(), dt.timezone.utc))
    inv = ex2.inventory(F.M0)
    q = {s: D(str(inv[s]["qty"])) for s in (UP, DN)}
    c = {s: D(str(inv[s]["cost"])) for s in (UP, DN)}
    assert q == {UP: r["up"], DN: r["dn"]} and c == {UP: r["cu"], DN: r["cd"]}
    # every recorded in-run step re-evaluated (pure function of its inputs) gives the same gate
    for k in calls[:: max(1, len(calls) // 25)]:
        _, tr2 = WW.propose_set(**k["kw"])
        assert tr2.get("initial_pair") == k["tr"].get("initial_pair")
    _, trn = gate(q, c)
    exp = "ESTABLISHED" if (min(q[UP], q[DN]) - c[UP] - c[DN] > 0) else "PENDING"
    assert trn["initial_pair"] == exp


def test_uncertain_order_still_blocks(tmp_path, monkeypatch):
    def hook(sim):
        v = sim.venue
        real = v.submit
        n = {"k": 0}

        def submit(intent):
            if intent.get("reason") == WW.REASON:
                n["k"] += 1
                if n["k"] == 1:
                    v.sent.append(dict(intent))
                    return {"status": "REJECTED", "rejectReason": "POST_ONLY_WOULD_CROSS"}
            return real(intent)
        v.submit = submit
    sim, rep, r, calls = run(tmp_path, monkeypatch, "chop_fast", frac=D("0.72"), hook=hook)
    unc = [row for row in sim.ex.orders().values() if row["state"] == X.UNCERTAIN]
    halted = [s.get("halted_reason") for s in sim.steps() if s.get("halted_reason")]
    assert unc and unc[0]["uncertain_reason"] == "SUBMIT_RETURNED_NO_ORDER_ID"
    assert halted


# ------------------------------------------------------------------ comparison vs 6af47922
COMPARE = [("reversals", None, None), ("reversals", D("0.72"), "partial_once"),
           ("reversals", D("0.9"), "partial_once"), ("reversals", D("0.5"), "partial_then_full"),
           ("chop_fast", D("0.72"), "partial_once"), ("chop_fast", D("0.5"), "partial_then_full"),
           ("oscillating", D("0.72"), "partial_once"), ("oscillating", None, None),
           ("one_way", D("0.72"), "partial_once"), ("lock_then_trend", D("0.72"), "partial_once"),
           ("lock_then_trend", None, None), ("trend_after_fill", D("0.72"), "partial_once")]


_CMP = {}


@pytest.mark.parametrize("which", ["NEW", "OLD"])
@pytest.mark.parametrize("name,frac,mode", COMPARE)
def test_compare_against_base(tmp_path, monkeypatch, capsys, name, frac, mode, which):
    sim, rep, r, calls = run(tmp_path, monkeypatch, name, frac=frac, mode=mode or "partial_once",
                             base=(which == "OLD"))
    m = metrics(sim, rep, r, calls)
    _CMP[(name, str(frac), mode, which)] = m
    _show(capsys, f"CMP {name} {frac} {mode} {which}", m)
    P.assert_limits(r, rep)
    if which == "NEW":
        _gate_invariants(calls)
    else:
        assert m["established_steps"] == 0 or all(
            c["tr"].get("initial_pair") != "ESTABLISHED" or min(c["qty"][UP], c["qty"][DN]) >= CFG["add_qty"]
            or abs(c["qty"][UP] - c["qty"][DN]) < CFG["min_qty"] for c in calls)

