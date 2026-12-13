"""Two-sided opening for the Win-Win PAIR mode ({"phased": 2,
"two_sided_open": true}; default off). Driven END TO END through the
production runner + controller + executor against the simulated venue of
tests/test_l5_btc5m_winwin_live_fix2.py. Offline and deterministic; nothing
here is evidence about the real venue or about economics."""
from __future__ import annotations

import json
import math
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_winwin_live_fix2 as F

TWO = json.dumps({"phased": 2, "two_sided_open": True})
ONE_SIDED = json.dumps({"phased": 2})
Z = {"UP": D("0"), "DOWN": D("0")}
LIM = {"unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"),
       "side_usd": D("1.20"), "exposure_usd": D("2.00")}


def chop_fast(t):
    mid = D("0.50") + D(str(round(0.06 * math.sin(t / 12.0), 2)))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def up_trend(t):
    mid = min(D("0.79"), D("0.50") + D("0.002") * D(int(t)))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


BOOKS = {"oscillating": (F.oscillating, "1"), "one_way": (F.one_way, "0"),
         "chop_fast": (chop_fast, "1"), "up_trend": (up_trend, "1")}


def run(tmp_path, mp, path, settle_px, params):
    sim = F.Sim(tmp_path, mp, path, settle_px=settle_px, extra_env={
        "L5_BTC5M_WINWIN_SEED_PARAMS": params,
        "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20"})
    rep = sim.session.run()
    inv = sim.ex.inventory(F.M0)
    up, dn = D(str(inv["UP"]["qty"])), D(str(inv["DOWN"]["qty"]))
    cu, cd = D(str(inv["UP"]["cost"])), D(str(inv["DOWN"]["cost"]))
    fills = [f for s in sim.steps() for f in s["fills"]]
    return sim, rep, {"up": up, "dn": dn, "cu": cu, "cd": cd,
                      "worst": cu + cd - min(up, dn), "fills": fills}


def metrics(r, rep):
    m = min(r["up"], r["dn"])
    pc = (r["cu"] / r["up"] + r["cd"] / r["dn"]) if m > 0 else None
    return {"matched": m, "pair_cost": pc,
            "matched_profit": None if pc is None else m * (1 - pc),
            "residual": abs(r["up"] - r["dn"]), "worst": r["worst"],
            "settled_pnl": D(str(rep["settlement"]["settlement_pnl"]))}


# ---------------------------------------------------------------- config
def test_default_off_and_param_validation():
    assert WW.config({})["two_sided_open"] == 0
    assert not WW.two_sided(WW.config({WW.PARAMS_ENV: ONE_SIDED}))
    assert WW.two_sided(WW.config({WW.PARAMS_ENV: TWO}))
    # only valid in PAIR mode
    assert WW.config({WW.PARAMS_ENV: json.dumps(
        {"phased": 1, "two_sided_open": True})}) == WW.INVALID
    assert WW.config({WW.PARAMS_ENV: json.dumps(
        {"phased": 2, "two_sided_open": 2})}) == WW.INVALID


def test_opening_quotes_both_sides_within_pair_target():
    cfg = WW.config({WW.PARAMS_ENV: TWO})
    out, tr = WW.propose_set(qty=dict(Z), cost=dict(Z), pending=[], fills=[],
                             book={"bid": "0.64", "ask": "0.66"},
                             t_in_window_s=10, cfg=cfg, cap_usd=D("2"),
                             limits=LIM)
    assert {o["side"] for o in out} == {"UP", "DOWN"}
    assert all(o["post_only"] and o["kind"] == "OPEN_2S" for o in out)
    assert sum(o["price"] for o in out) <= D(tr["pair_target"])
    assert tr["subset_risk"]["ok"] and tr["subset_risk"]["n_vertices"] == 4


# ---------------------------------------------------------------- risk
def test_subset_risk_enumerates_every_subset_and_refuses_breach():
    # filled: 0.5 UP @ 0.60. Resting: UP 0.5 @ 0.55 (extend) + DOWN 0.5 @ 0.30.
    q = {"UP": D("0.5"), "DOWN": D("0")}
    c = {"UP": D("0.30"), "DOWN": D("0")}
    ok = WW.subset_risk(q, c, [("DOWN", D("0.5"), D("0.30"), D("0"))], LIM)
    assert ok["ok"] and ok["n_vertices"] == 2
    bad = WW.subset_risk(q, c, [("UP", D("0.5"), D("0.55"), D("0")),
                               ("DOWN", D("0.5"), D("0.30"), D("0"))], LIM)
    # worst subset: only the UP extension fills and DOWN wins: loss 0.575
    assert not bad["ok"] and "WINDOW_LOSS" in bad["breach"]
    assert D(bad["worst"]["loss"]) == D("0.575")
    assert bad["n_vertices"] == 4 and bad["n_states"] >= 4
    # per-side and exposure limits
    side = WW.subset_risk(dict(Z), dict(Z), [("UP", D("3"), D("0.45"), D("0")),
                                            ("DOWN", D("3"), D("0.45"), D("0"))],
                          dict(LIM, unmatched_usd=D("2"), window_loss_usd=D("2")))
    assert {"PER_SIDE", "EXPOSURE"} <= set(side["breach"])
    # limits can only be tightened by the executor
    assert WW.bound_limits({"side_usd": "5"})["side_usd"] == D("1.20")
    assert WW.bound_limits({"side_usd": "0.5"})["side_usd"] == D("0.5")


def test_propose_set_shrinks_or_drops_a_set_that_would_breach():
    cfg = WW.config({WW.PARAMS_ENV: TWO})
    # an ESTABLISHED, imbalanced inventory (pre-pair, the heavy side is not quoted at all:
    # tests/test_l5_btc5m_pairfirst.py)
    # (partial-pair gate 2026-12-13: established also needs filled floor > 0, so costs 0.45 / 0.04)
    q = {"UP": D("1.0"), "DOWN": D("0.5")}
    c = {"UP": D("0.45"), "DOWN": D("0.04")}
    out, tr = WW.propose_set(qty=q, cost=c, pending=[], fills=[],
                             book={"bid": "0.55", "ask": "0.57"},
                             t_in_window_s=30, cfg=cfg, cap_usd=D("2"),
                             limits=LIM)
    rk = WW.subset_risk(q, c, [(o["side"], o["qty"], o["price"], D("0")) for o in out], LIM)
    assert rk["ok"]
    assert any(x["why"] == "SUBSET_RISK" for x in tr["tries"])


def test_executor_recheck_refuses_a_breaching_set(tmp_path, monkeypatch):
    """Even if the policy proposed a breaching set, the executor's own
    re-check on the exact outstanding set refuses it: nothing is sent."""
    def bad(**kw):
        return ([{"side": "UP", "price": D("0.60"), "qty": D("1.0"),
                  "post_only": True, "kind": "OPEN_2S"},
                 {"side": "DOWN", "price": D("0.30"), "qty": D("1.0"),
                  "post_only": True, "kind": "OPEN_2S"}], {"why": "OK"})
    monkeypatch.setattr(WW, "propose_set", bad)
    sim, rep, r = run(tmp_path, monkeypatch, F.oscillating, "1", TWO)
    assert F.ww_orders(sim) == []
    refused = [x for s in sim.steps() for x in s.get("refused") or []
               if "WINWIN_SUBSET_RISK" in json.dumps(x, default=str)]
    assert refused, [s.get("refused") for s in sim.steps()][:3]


# ---------------------------------------------------------------- lifecycle
def test_chop_both_opening_bids_fill_and_lock_a_pair(tmp_path, monkeypatch):
    sim, rep, r = run(tmp_path, monkeypatch, chop_fast, "1", TWO)
    sent = F.ww_orders(sim)
    assert all(s["post_only"] is True for s in sent)
    first2 = sent[:2]
    assert {s["side"] for s in first2} == {"UP", "DOWN"}       # simultaneous
    assert {f[0] for f in r["fills"][:2]} == {"UP", "DOWN"}
    m = metrics(r, rep)
    assert m["matched"] > 0 and m["pair_cost"] < D("0.96")
    assert m["matched_profit"] > 0
    assert r["worst"] <= D("0.40")


def test_trend_one_side_fills_loss_bounded(tmp_path, monkeypatch):
    for name in ("one_way", "up_trend"):
        path, px = BOOKS[name]
        sub = tmp_path / name
        sub.mkdir()
        sim, rep, r = run(sub, monkeypatch, path, px, TWO)
        assert min(r["up"], r["dn"]) == 0 and max(r["up"], r["dn"]) > 0
        assert r["worst"] <= D("0.40")
        assert max(r["cu"], r["cd"]) <= D("1.20")
        assert r["cu"] + r["cd"] <= D("2.00")
        assert D(str(rep["settlement"]["settlement_pnl"])) >= D("-0.40")


def test_repeated_and_continued_accumulation_after_pair(tmp_path, monkeypatch):
    sim, rep, r = run(tmp_path, monkeypatch, F.oscillating, "1", TWO)
    # INITIAL PAIR FIRST: the pre-pair same-side averaging-down lots of the
    # 858921a0 run (DOWN 0.50 + 0.50 + 0.25 before any UP) are gone; the pair
    # forms on the opening lots and accumulation continues after it
    assert len(r["fills"]) >= 3                         # repeated lots
    seen, after = set(), 0
    for f in r["fills"]:
        if seen == {"UP", "DOWN"}:
            after += 1
        seen.add(f[0])
    assert after >= 1                                   # after the first pair
    m = metrics(r, rep)
    assert m["matched"] >= D("0.5") and m["pair_cost"] < D("0.96")
    assert r["worst"] <= D("0.40")
    assert max(r["cu"], r["cd"]) <= D("1.20") and r["cu"] + r["cd"] <= D("2")


def test_live_default_is_unchanged_one_sided(tmp_path, monkeypatch):
    """Without the new param the core still owns cancels and only one WW
    order rests at a time."""
    assert not X.Btc5mExecutor._winwin_two_sided_on()
    sim, rep, r = run(tmp_path, monkeypatch, F.oscillating, "1", ONE_SIDED)
    assert not any(s.get("winwin_core_cancel_skipped") for s in sim.steps())


@pytest.mark.parametrize("name", list(BOOKS))
def test_comparison_one_sided_vs_two_sided(tmp_path, monkeypatch, name, capsys):
    path, px = BOOKS[name]
    rows = {}
    for label, params in (("one_sided", ONE_SIDED), ("two_sided", TWO)):
        sub = tmp_path / label
        sub.mkdir()
        sim, rep, r = run(sub, monkeypatch, path, px, params)
        m = metrics(r, rep)
        m["orders"] = len(F.ww_orders(sim))
        assert m["worst"] <= D("0.40")
        rows[label] = m
    with capsys.disabled():
        for k, m in rows.items():
            print("\nCMP", name, k, json.dumps({a: (None if b is None else str(
                round(b, 4)) if isinstance(b, D) else b) for a, b in m.items()}))
