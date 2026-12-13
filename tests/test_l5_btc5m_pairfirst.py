"""INITIAL PAIR FIRST for the two-sided Win-Win PAIR mode ({"phased": 2,
"two_sided_open": true}).

Before the initial pair is established from FILLED inventory (since 2026-12-13 also
filled floor > 0 and worst-subset risk ok: tests/test_l5_btc5m_partialpair_gate.py)
(min(qty) >= add_qty, or min(qty) > 0 with |qty[UP] - qty[DOWN]| < min_qty)
the heavy side (more filled + pending) is never quoted: no averaging down
before the pair is locked. Only the light side quotes the gap at the
profitable-completion price. Once established, accumulation is unchanged.

Driven END TO END through the production runner + controller + executor
against the simulated venue of tests/test_l5_btc5m_winwin_live_fix2.py
(policy calls are observed through a pass-through wrapper, never altered).
Offline and deterministic; nothing here is evidence about the real venue or
about economics."""
from __future__ import annotations

import json
import math
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_winwin_twosided as T

TWO = T.TWO
LIM = {"unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"),
       "side_usd": D("1.20"), "exposure_usd": D("2.00")}
CFG = WW.config({WW.PARAMS_ENV: TWO})
ADD = CFG["add_qty"]
BASE_SHA = "858921a0e4d162bba5dd79811842b682cf368f85"
_OLD = {}


def _old_module():
    """src/l5_btc5m_winwin_seed.py as released at BASE_SHA (pre-change), or
    None when git / that commit is unavailable (the equivalence checks skip)."""
    if "m" not in _OLD:
        import importlib.util
        import os
        import subprocess
        import sys
        import tempfile
        try:
            src = subprocess.run(["git", "show", BASE_SHA + ":src/l5_btc5m_winwin_seed.py"],
                                 cwd=os.path.dirname(__file__), capture_output=True,
                                 check=True).stdout
        except Exception:                                      # noqa: BLE001
            _OLD["m"] = None
            return None
        d = tempfile.mkdtemp()
        fn = os.path.join(d, "ww_old_858921a0.py")
        with open(fn, "wb") as fh:
            fh.write(src)
        spec = importlib.util.spec_from_file_location("ww_old_858921a0", fn)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["ww_old_858921a0"] = mod
        spec.loader.exec_module(mod)
        _OLD["m"] = mod
    return _OLD["m"]


PAIRFIRST_SHA = "97eec3294049351003f7ac371767dd8ed8edc677"


def assert_pending_equals_pairfirst(calls):
    """POST-PAIR ACCUMULATION (dev/l5-btc5m-postpair-accum) changes only the
    ESTABLISHED path; every PENDING (initial-pair) proposal of the run equals
    what the released pair-first policy at 97eec329 returns on the same
    inputs. Skips when that commit is unavailable."""
    import importlib.util
    import os
    import subprocess
    import sys
    import tempfile
    if "pf" not in _OLD:
        try:
            src = subprocess.run(["git", "show", PAIRFIRST_SHA + ":src/l5_btc5m_winwin_seed.py"],
                                 cwd=os.path.dirname(__file__), capture_output=True,
                                 check=True).stdout
            fn = os.path.join(tempfile.mkdtemp(), "ww_pf_97eec329.py")
            with open(fn, "wb") as fh:
                fh.write(src)
            spec = importlib.util.spec_from_file_location("ww_pf_97eec329", fn)
            mod = importlib.util.module_from_spec(spec)
            sys.modules["ww_pf_97eec329"] = mod
            spec.loader.exec_module(mod)
            _OLD["pf"] = mod
        except Exception:                                      # noqa: BLE001
            _OLD["pf"] = None
    old = _OLD["pf"]
    if old is None:
        pytest.skip("pair-first commit unavailable")
    n = 0
    for c in calls:
        if c["tr"].get("initial_pair") != "PENDING":
            continue
        kw = dict(c["kw"])
        kw["cfg"] = old.config({old.PARAMS_ENV: TWO})
        o_out, _ = old.propose_set(**kw)
        assert o_out == c["out"], (c["t"], o_out, c["out"])
        n += 1
    return n


def assert_established_equals_pre_change(calls):
    """Every ESTABLISHED proposal of the run equals what the 858921a0 policy
    returns on the exact same inputs (orders; trace minus the new fields)."""
    old = _old_module()
    if old is None:
        pytest.skip("base commit unavailable")
    n = 0
    for c in calls:
        if c["tr"].get("initial_pair") != "ESTABLISHED":
            continue
        kw = dict(c["kw"])
        kw["cfg"] = old.config({old.PARAMS_ENV: TWO})
        o_out, o_tr = old.propose_set(**kw)
        assert o_out == c["out"], (c["t"], o_out, c["out"])
        n += 1
    return n


def _q(mid):
    mid = max(D("0.03"), min(D("0.97"), mid))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def reversals(t):
    """Large repeated swings: UP mid 0.50 +- 0.15, period ~75 s."""
    return _q(D("0.50") + D(str(round(0.15 * math.sin(t / 12.0), 2))))


def lock_then_trend(t):
    """Chop for 70 s (pair forms), then UP falls hard and never returns."""
    if t < 70:
        return _q(D("0.50") + D(str(round(0.06 * math.sin(t / 6.0), 2))))
    return _q(D("0.50") - D("0.004") * D(int(t - 70)))


def run(tmp_path, mp, path, settle_px, *, partial=None, hook=None):
    calls = []
    real = WW.propose_set

    def spy(**kw):
        out, tr = real(**kw)
        calls.append({"t": kw["t_in_window_s"], "qty": dict(kw["qty"]), "kw": dict(kw),
                      "out": [dict(o) for o in out], "tr": tr})
        return out, tr

    mp.setattr(WW, "propose_set", spy)
    sim = F.Sim(tmp_path, mp, path, settle_px=settle_px, extra_env={
        "L5_BTC5M_WINWIN_SEED_PARAMS": TWO,
        "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20"})
    if partial is not None:
        _partial_fills(sim, partial)
    if hook is not None:
        hook(sim)
    rep = sim.session.run()
    inv = sim.ex.inventory(F.M0)
    r = {"up": D(str(inv["UP"]["qty"])), "dn": D(str(inv["DOWN"]["qty"])),
         "cu": D(str(inv["UP"]["cost"])), "cd": D(str(inv["DOWN"]["cost"])),
         "fills": [f for s in sim.steps() for f in s["fills"]]}
    r["worst"] = r["cu"] + r["cd"] - min(r["up"], r["dn"])
    return sim, rep, r, calls


def _partial_fills(sim, frac):
    """First crossing of an order fills `frac` of it; the next fills it all."""
    seen = set()

    def book(market):
        q = sim.path(sim.clock() - F.T0.timestamp())
        bid, ask = D(q["bid"]), D(q["ask"])
        v = sim.venue
        for oid, intent in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired:
                continue
            px = D(str(intent["price"]))
            sa = ask if intent["side"] == "UP" else D(1) - bid
            sb = bid if intent["side"] == "UP" else D(1) - ask
            if sa <= px or sb < px:
                if oid in seen:
                    v.fill(oid)
                else:
                    seen.add(oid)
                    v.fill(oid, (D(str(intent["qty"])) * frac).quantize(D("0.01")))
        return q

    sim.session.book_fn = book
    sim._book = book


def first_est_orders(calls):
    """orders proposed (distinct side/price/qty) before the pair was established"""
    seen = set()
    for c in calls:
        if c["tr"].get("initial_pair") == "ESTABLISHED":
            break
        for o in c["out"]:
            seen.add((o["side"], o["price"], o["qty"]))
    return len(seen)


def pending_phase(calls):
    return [c for c in calls if c["tr"].get("initial_pair") == "PENDING"]


def summary(r, rep):
    m = min(r["up"], r["dn"])
    pc = (r["cu"] / r["up"] + r["cd"] / r["dn"]) if m > 0 else None
    return {"matched": m, "pair_cost": pc, "residual": abs(r["up"] - r["dn"]),
            "worst": r["worst"], "up": r["up"], "dn": r["dn"], "cu": r["cu"], "cd": r["cd"],
            "settled_pnl": D(str(rep["settlement"]["settlement_pnl"]))}


def show(capsys, tag, d):
    with capsys.disabled():
        print("\nPAIRFIRST", tag, json.dumps({k: (str(round(v, 4)) if isinstance(v, D) else v)
                                             for k, v in d.items()}, default=str))


def assert_limits(r, rep):
    assert r["worst"] <= D("0.40")
    assert max(r["cu"], r["cd"]) <= D("1.20")
    assert r["cu"] + r["cd"] <= D("2.00")
    assert D(str(rep["settlement"]["settlement_pnl"])) >= D("-0.50")


# ------------------------------------------------------------------ unit
def test_unit_heavy_side_suppressed_until_established():
    book = {"bid": "0.55", "ask": "0.57"}
    # one opening lot filled on UP only, price below UP's average (pre-change: EXTEND UP)
    q, c = {"UP": D("0.5"), "DOWN": D("0")}, {"UP": D("0.35"), "DOWN": D("0")}
    out, tr = WW.propose_set(qty=q, cost=c, pending=[], fills=[("UP", D("0.5"), D("0.35"))],
                             book=book, t_in_window_s=30, cfg=CFG, cap_usd=D("2"), limits=LIM)
    assert tr["initial_pair"] == "PENDING"
    assert tr["refused"] == {"UP": "INITIAL_PAIR_FIRST"}
    assert [o["side"] for o in out] == ["DOWN"] and out[0]["qty"] == D("0.5")
    assert out[0]["kind"] == "COMPLEMENT"
    # flat book: both sides, OPEN_2S
    out, tr = WW.propose_set(qty=dict(T.Z), cost=dict(T.Z), pending=[], fills=[], book=book,
                             t_in_window_s=5, cfg=CFG, cap_usd=D("2"), limits=LIM)
    assert tr["initial_pair"] == "PENDING" and "refused" not in tr
    assert sorted(o["side"] for o in out) == ["DOWN", "UP"]
    assert {o["kind"] for o in out} == {"OPEN_2S"}
    # balanced partials (0.2 / 0.2): established -> both sides quote
    q, c = {"UP": D("0.2"), "DOWN": D("0.2")}, {"UP": D("0.1"), "DOWN": D("0.08")}
    out, tr = WW.propose_set(qty=q, cost=c, pending=[], fills=[], book=book,
                             t_in_window_s=30, cfg=CFG, cap_usd=D("2"), limits=LIM)
    assert tr["initial_pair"] == "ESTABLISHED" and "refused" not in tr
    # unbalanced partials (0.3 / 0.1): pending, only DOWN completes 0.2
    q, c = {"UP": D("0.3"), "DOWN": D("0.1")}, {"UP": D("0.15"), "DOWN": D("0.04")}
    out, tr = WW.propose_set(qty=q, cost=c, pending=[], fills=[], book=book,
                             t_in_window_s=30, cfg=CFG, cap_usd=D("2"), limits=LIM)
    assert tr["initial_pair"] == "PENDING" and tr["refused"] == {"UP": "INITIAL_PAIR_FIRST"}
    assert all(o["side"] == "DOWN" for o in out) and all(o["qty"] <= D("0.2") for o in out)
    # established (one full lot matched) and imbalanced: identical to the pre-change policy
    old = _old_module()
    if old is not None:
        # partial-pair gate (2026-12-13): this full-lot state has filled floor 0.5 - 0.85 < 0, so it
        # no longer unlocks; a profitable full-lot state (floor 0.5 - 0.45 > 0) is identical to pre-change
        q, c = {"UP": D("1.0"), "DOWN": D("0.5")}, {"UP": D("0.70"), "DOWN": D("0.15")}
        _o, _t = WW.propose_set(qty=q, cost=c, pending=[], fills=[], book=book, t_in_window_s=30, cfg=CFG,
                                cap_usd=D("2"), limits=dict(LIM, unmatched_usd=D("2"), window_loss_usd=D("2")))
        assert _t["initial_pair"] == "PENDING"
        q, c = {"UP": D("1.0"), "DOWN": D("0.5")}, {"UP": D("0.30"), "DOWN": D("0.15")}
        kw = dict(qty=q, cost=c, pending=[], fills=[], book=book, t_in_window_s=30,
                  cap_usd=D("2"), limits=dict(LIM, unmatched_usd=D("2"), window_loss_usd=D("2")))
        new_out, new_tr = WW.propose_set(cfg=CFG, **kw)
        old_out, _ = old.propose_set(cfg=old.config({old.PARAMS_ENV: TWO}), **kw)
        assert new_tr["initial_pair"] == "ESTABLISHED" and new_out == old_out


def test_one_sided_and_late_paths_carry_no_pairfirst_field():
    one = WW.config({WW.PARAMS_ENV: T.ONE_SIDED})
    out, tr = WW.propose_set(qty=dict(T.Z), cost=dict(T.Z), pending=[], fills=[],
                             book={"bid": "0.55", "ask": "0.57"}, t_in_window_s=5, cfg=one)
    assert tr == {"why": "TWO_SIDED_OFF"}
    out, tr = WW.propose_set(qty={"UP": D("0.5"), "DOWN": D("0")},
                             cost={"UP": D("0.35"), "DOWN": D("0")}, pending=[],
                             fills=[("UP", D("0.5"), D("0.35"))],
                             book={"bid": "0.55", "ask": "0.57"}, t_in_window_s=290, cfg=CFG,
                             cap_usd=D("2"), limits=LIM)
    assert tr["two_sided"] == "LATE_SINGLE" and "initial_pair" not in tr


# ------------------------------------------------------- 1 both sides fill
def test_1_both_initial_sides_fill_then_accumulation_continues(tmp_path, monkeypatch, capsys):
    sim, rep, r, calls = run(tmp_path, monkeypatch, T.chop_fast, "1")
    s = summary(r, rep)
    est = [c for c in calls if c["tr"].get("initial_pair") == "ESTABLISHED"]
    after = [o for c in est for o in c["out"]]
    first_est = next(i for i, c in enumerate(calls) if c["tr"].get("initial_pair") == "ESTABLISHED")
    show(capsys, "S1_chop_fast", dict(s, orders=len(F.ww_orders(sim)), fills=len(r["fills"]),
                                      proposals_after_pair=len(after)))
    assert s["matched"] >= ADD and s["pair_cost"] < D("0.96")
    assert len(after) > 0 and {o["side"] for o in after} == {"UP", "DOWN"}
    # post-pair accumulation (postpair-accum): orders are sent after the pair
    assert len(r["fills"]) > 2 and len(F.ww_orders(sim)) > first_est_orders(calls)
    assert assert_pending_equals_pairfirst(calls) > 0
    assert_limits(r, rep)


# ----------------------------------------------- 2 one side fills + trend
@pytest.mark.parametrize("name", ["one_way", "up_trend"])
def test_2_one_side_fills_then_trend_no_heavy_orders(tmp_path, monkeypatch, capsys, name):
    path, px = T.BOOKS[name]
    sim, rep, r, calls = run(tmp_path, monkeypatch, path, px)
    s = summary(r, rep)
    pend = pending_phase(calls)
    for c in pend:
        q = c["qty"]
        if q["UP"] != q["DOWN"]:
            hv = "UP" if q["UP"] > q["DOWN"] else "DOWN"
            assert all(o["side"] != hv for o in c["out"]), c
            for o in c["out"]:                  # light side: profitable completion only
                assert o["kind"] == "COMPLEMENT"
                assert o["qty"] <= abs(q["UP"] - q["DOWN"])
    heavy_qty = max(r["up"], r["dn"])
    show(capsys, "S2_" + name, dict(s, orders=len(F.ww_orders(sim)), fills=len(r["fills"]),
                                    heavy_qty=heavy_qty,
                                    refused_heavy_steps=sum(1 for c in pend if c["tr"].get("refused"))))
    assert heavy_qty <= ADD             # never more than the single opening lot
    assert_limits(r, rep)


def test_2b_light_completion_price_is_profitable(tmp_path, monkeypatch):
    sim, rep, r, calls = run(tmp_path, monkeypatch, F.one_way, "0")
    T_ = {c["t"]: D(c["tr"]["pair_target"]) for c in calls if "pair_target" in c["tr"]}
    for c in pending_phase(calls):
        q = c["qty"]
        for o in c["out"]:
            if q["UP"] == q["DOWN"]:
                continue
            hv = "UP" if q["UP"] > q["DOWN"] else "DOWN"
            avg = D(c["tr"]["snapshot"]["cost"][hv]) / q[hv]
            assert o["price"] + avg <= T_[c["t"]]


# ----------------------------------------------- 3 multiple reversals
def test_3_reversals_complete_additional_pairs(tmp_path, monkeypatch, capsys):
    sim, rep, r, calls = run(tmp_path, monkeypatch, reversals, "1")
    s = summary(r, rep)
    m_prev, increments = D(0), 0
    for c in calls:
        m = min(c["qty"]["UP"], c["qty"]["DOWN"])
        if m > m_prev:
            increments += 1
        m_prev = m
    est_sides = {o["side"] for c in calls if c["tr"].get("initial_pair") == "ESTABLISHED"
                 for o in c["out"]}
    kinds = sorted({o["kind"] for c in calls for o in c["out"]})
    show(capsys, "S3_reversals", dict(s, orders=len(F.ww_orders(sim)), fills=len(r["fills"]),
                                      matched_increments=increments, kinds=kinds))
    eq = assert_pending_equals_pairfirst(calls)
    show(capsys, "S3_equivalence", {"pending_proposals_equal_to_97eec329": eq})
    assert eq > 0 and increments >= 2 and s["pair_cost"] <= D("0.96")
    # postpair-accum: the residual is completed, no unmatched shares remain
    assert s["residual"] < CFG["min_qty"] * 2
    assert est_sides == {"UP", "DOWN"}
    assert_limits(r, rep)


# ----------------------------------------------- 4 partial fills
@pytest.mark.parametrize("name", ["chop_fast", "one_way"])
def test_4_partial_fills(tmp_path, monkeypatch, capsys, name):
    path, px = T.BOOKS[name]
    sim, rep, r, calls = run(tmp_path, monkeypatch, path, px, partial=D("0.4"))
    s = summary(r, rep)
    partial_pending = both_quoted_pending = 0
    for c in pending_phase(calls):
        q = c["qty"]
        if 0 < max(q["UP"], q["DOWN"]) < ADD:
            partial_pending += 1
        if q["UP"] != q["DOWN"] and abs(q["UP"] - q["DOWN"]) >= CFG["min_qty"]:
            hv = "UP" if q["UP"] > q["DOWN"] else "DOWN"
            assert all(o["side"] != hv for o in c["out"]), c
        if len(c["out"]) == 2:
            both_quoted_pending += 1
    balanced_partial_est = [c for c in calls if c["tr"].get("initial_pair") == "ESTABLISHED"
                            and 0 < c["qty"]["UP"] == c["qty"]["DOWN"] < ADD]
    show(capsys, "S4_partial_" + name, dict(s, orders=len(F.ww_orders(sim)), fills=len(r["fills"]),
                                             partial_pending_steps=partial_pending,
                                             both_quoted_pending=both_quoted_pending,
                                             balanced_partial_established=len(balanced_partial_est)))
    assert partial_pending > 0
    assert_limits(r, rep)


# ----------------------------------------------- 5 no reversal after lock
def test_5_no_reversal_after_lock_adds_within_limits(tmp_path, monkeypatch, capsys):
    sim, rep, r, calls = run(tmp_path, monkeypatch, lock_then_trend, "0")
    s = summary(r, rep)
    for c in calls:
        rk = c["tr"].get("subset_risk")
        if c["out"]:
            assert rk is None or rk["ok"]
            # the proposal itself plus the filled inventory stays within the limits
            if "snapshot" in c["tr"]:
                cost = {k: D(v) for k, v in c["tr"]["snapshot"]["cost"].items()}
                chk = WW.subset_risk(c["qty"], cost, [(o["side"], o["qty"], o["price"], D(0))
                                                      for o in c["out"]], LIM)
                assert chk["ok"], chk
    floor_best = D(0)
    for c in calls:
        snap = c["tr"].get("snapshot") or {}
        if "floor" in snap and snap["floor"] is not None:
            floor_best = max(floor_best, D(str(snap["floor"])))
    show(capsys, "S5_lock_then_trend", dict(s, orders=len(F.ww_orders(sim)), fills=len(r["fills"]),
                                            best_floor_seen=floor_best,
                                            given_back=floor_best - s["settled_pnl"]))
    assert_limits(r, rep)


# ----------------------------------------------- 6 post-only rejection
def _reject_nth(n, side_shift):
    """The n-th WW submit is accepted with an id, then READ as REJECTED
    (post-only would cross a stale price). The book moves `side_shift`
    at the same moment so the fresh bid differs from the stale one."""
    def hook(sim):
        v = sim.venue
        state = {"n": 0, "rej": set(), "books": []}
        real_submit, real_order, path0 = v.submit, v.order, sim.path

        def submit(intent):
            ack = real_submit(intent)
            if intent.get("reason") == WW.REASON:
                t = sim.clock() - F.T0.timestamp()
                q = sim.path(t)
                sb = D(q["bid"]) if intent["side"] == "UP" else D(1) - D(q["ask"])
                state["books"].append((intent["side"], D(str(intent["price"])), sb, t))
                state["n"] += 1
                if state["n"] == n:
                    state["rej"].add(ack["order_id"])
                    state["t_rej"] = t
                    v.retired.add(ack["order_id"])
            return ack

        def order(oid):
            got = real_order(oid)
            if oid in state["rej"]:
                got = dict(got, state="ORDER_STATE_REJECTED", cumQuantity="0",
                           leavesQuantity="0")
            return got

        def path(t):
            q = path0(t)
            if "t_rej" in state and t >= state["t_rej"]:
                return {"bid": D(q["bid"]) + side_shift, "ask": D(q["ask"]) + side_shift,
                        "age_s": 0.1}
            return q

        v.submit, v.order, sim.path = submit, order, path
        v.ws_book = F.TR.MirrorAuthBook(lambda: sim.path(sim.clock() - F.T0.timestamp()))
        sim._rej = state
    return hook


def test_6_post_only_reject_requotes_from_fresh_book(tmp_path, monkeypatch, capsys):
    sim, rep, r, calls = run(tmp_path, monkeypatch, T.chop_fast, "1",
                             hook=_reject_nth(1, D("-0.03")))
    st = sim._rej
    assert st["rej"], "no reject injected"
    rows = sim.ex.orders()
    assert not any(row["state"] == X.UNCERTAIN for row in rows.values())
    rej_rows = [row for row in rows.values() if row.get("venue_order_id") in st["rej"]]
    assert rej_rows and rej_rows[0]["state"] in X.TERMINAL
    after = [b for b in st["books"] if b[3] > st["t_rej"]]
    assert after, "nothing re-quoted after the reject"
    # never crossing the fresh spread: every WW price <= that side's fresh bid
    assert all(px <= sb for _, px, sb, _ in st["books"]), st["books"]
    rej_side = rej_rows[0]["side"]
    requote = [b for b in after if b[0] == rej_side]
    halted = [s.get("halted_reason") for s in sim.steps() if s.get("halted_reason")]
    show(capsys, "S6_reject_with_id", {"rejected_side": rej_side,
                                       "requotes_same_side": len(requote),
                                       "first_requote": [str(x) for x in requote[0][:3]] if requote else None,
                                       "rej_row_state": rej_rows[0]["state"], "halted": halted[:1],
                                       "orders": len(F.ww_orders(sim))})
    assert requote and not halted


def test_6b_no_order_id_reject_fails_closed(tmp_path, monkeypatch, capsys):
    """A submit answered with NO order id (e.g. a synchronous POST_ONLY
    reject body) leaves that row UNCERTAIN under an ORDER halt. It is
    cleared only when a read finds the order by client id in the venue's
    open list (`_locate`); a rejected order is never listed, so in this
    simulation it stays fail-closed for the rest of the window."""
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
    sim, rep, r, calls = run(tmp_path, monkeypatch, T.chop_fast, "1", hook=hook)
    rows = sim.ex.orders()
    unc = [row for row in rows.values() if row["state"] == X.UNCERTAIN]
    halted = [s.get("halted_reason") for s in sim.steps() if s.get("halted_reason")]
    show(capsys, "S6b_reject_no_id", {"uncertain_rows": len(unc),
                                      "uncertain_reason": unc[0].get("uncertain_reason") if unc else None,
                                      "steps_halted": len(halted), "steps": len(sim.steps()),
                                      "ww_sent": len(F.ww_orders(sim)), "fills": len(r["fills"])})
    assert unc and unc[0]["uncertain_reason"] == "SUBMIT_RETURNED_NO_ORDER_ID"
    assert halted                                    # fail closed, never silently cleared


# ----------------------------------------------- per-window sim table
TABLE = dict(T.BOOKS, reversals=(reversals, "1"), lock_then_trend=(lock_then_trend, "0"))


@pytest.mark.parametrize("name", list(TABLE))
def test_sim_table(tmp_path, monkeypatch, capsys, name):
    path, px = TABLE[name]
    sim, rep, r, calls = run(tmp_path, monkeypatch, path, px)
    s = summary(r, rep)
    show(capsys, "TABLE_" + name, dict(s, orders=len(F.ww_orders(sim)),
                                       cancels=len(sim.venue.cancelled), fills=len(r["fills"])))
    assert_limits(r, rep)
