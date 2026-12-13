"""Opening fast-move filter (L5_BTC5M_OPEN_FASTMOVE_FILTER, default OFF) on the two-sided Win-Win controller.
Offline and deterministic against the simulated venue; nothing here is evidence about the real venue."""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal as D

import pytest

from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_winwin_twosided as TS

#: sha256 of (sent orders, fills, settlement) per book, captured at base 9cc8cdf2 before any change
GOLDEN = {"chop_fast": "df5aed4ad64972c83e0342c7a335d7ef14210bc931ee5a79aacb147ad934d7b6",
          "one_way": "536b41b091e194ed50840600fbf0f12e9729d2a6f8fa47ba148949658432f634",
          "oscillating": "277e35cac7aebdab5d3e9006bfe88f1789953f7de938219570bdd40501e58dca",
          "up_trend": "100635496b3d3812933c846b762a3c19909c20957dc6d0052077100866f1f982"}


def fingerprint(sim, rep, r):
    sent = [(s["side"], str(s["price"]), str(s["qty"])) for s in F.ww_orders(sim)]
    doc = json.dumps({"sent": sent, "fills": [list(map(str, f)) for f in r["fills"]],
                      "pnl": str(rep["settlement"]["settlement_pnl"])}, sort_keys=True)
    return hashlib.sha256(doc.encode()).hexdigest()


@pytest.mark.parametrize("flag", [None, "OFF", "on", ""])
@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_filter_off_byte_identical_to_base(tmp_path, monkeypatch, name, flag):
    if flag is None:
        monkeypatch.delenv("L5_BTC5M_OPEN_FASTMOVE_FILTER", raising=False)
    else:
        monkeypatch.setenv("L5_BTC5M_OPEN_FASTMOVE_FILTER", flag)
    path, px = TS.BOOKS[name]
    sim, rep, r = TS.run(tmp_path, monkeypatch, path, px, TS.TWO)
    assert fingerprint(sim, rep, r) == GOLDEN[name]
    assert all("winwin_open_filter" not in st for st in sim.steps())


def run_on(tmp_path, mp, path, params=None):
    mp.setenv("L5_BTC5M_OPEN_FASTMOVE_FILTER", "ON")
    if params is not None:
        mp.setenv("L5_BTC5M_OPEN_FASTMOVE_PARAMS", json.dumps(params))
    sim = F.Sim(tmp_path, mp, path, settle_px="1", extra_env={
        "L5_BTC5M_WINWIN_SEED_PARAMS": TS.TWO, "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20"})
    v, log = sim.venue, []
    sub, can = v.submit, v.cancel
    clock = sim.clock

    def submit(intent):
        r = sub(intent)
        log.append(("submit", clock() - F.T0.timestamp(), intent["side"], str(intent["price"])))
        return r

    def cancel(oid, slug=None):
        log.append(("cancel", clock() - F.T0.timestamp(), oid))
        return can(oid, slug)
    v.__class__ = type("Instrumented", (v.__class__,), {
        "submit": lambda self, i: submit(i), "cancel": lambda self, o, market_slug=None: cancel(o, market_slug)})
    rep = sim.session.run()
    return sim, rep, log


def ff(st):
    return st.get("winwin_open_filter") or {}


def fast_then_calm(t):
    """UP mid jumps 0.10 two seconds into the window, then sits still."""
    mid = D("0.40") if t < 2 else D("0.50")
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def test_skip_blocks_seed_at_transport_then_seeds_when_calm(tmp_path, monkeypatch):
    sim, rep, log = run_on(tmp_path, monkeypatch, fast_then_calm)
    steps = sim.steps()
    skips = [i for i, s in enumerate(steps) if ff(s).get("decision") == "OPEN_FASTMOVE_SKIP"]
    assert skips, [ff(s) for s in steps[:5]]
    for i in skips:
        assert ff(steps[i])["threshold"] == "0.07" and D(ff(steps[i])["move"]) > D("0.07")
        assert "OPEN_FASTMOVE_SKIP" in json.dumps(steps[i].get("refused"), default=str)
        assert not steps[i].get("placed")
    last_skip_t = D(str(steps[max(skips)]["t_in_window_s"]))
    subs = [e for e in log if e[0] == "submit"]
    assert subs, "the seed is placed once the move subsides"
    assert all(D(str(e[1])) > last_skip_t for e in subs)                   # nothing reached the transport
    assert {e[2] for e in subs[:2]} == {"UP", "DOWN"}
    assert D(str(subs[0][1])) < 120                                        # before the open cutoff


def calm_then_drop(t):
    """calm at 0.50 while the seed rests; at t=30 UP drops 0.12 (the UP seed fills), then stays."""
    mid = D("0.50") if t < 30 else D("0.38")
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def test_completion_proceeds_during_a_fast_move(tmp_path, monkeypatch):
    sim, rep, log = run_on(tmp_path, monkeypatch, calm_then_drop)
    steps = sim.steps()
    fast = [s for s in steps if ff(s).get("why") == "FAST_MOVE"]
    assert fast                                                            # the move was detected
    # with inventory the filter never applies: no skip is ever recorded after the first fill
    assert not any(s.get("winwin_open_filter", {}).get("decision") == "OPEN_FASTMOVE_SKIP"
                   and D(str(s["t_in_window_s"])) >= 30 for s in steps)
    placed_fast = [s for s in fast if s.get("placed")]
    assert placed_fast, "a completion/reprice order was placed while the fast move was active"
    sides = {p[0] for s in placed_fast for p in s["placed"]}
    assert "DOWN" in sides                                                 # the light side completes
    inv = sim.ex.inventory(F.M0)
    assert D(str(inv["UP"]["qty"])) > 0


def always_moving(t):
    mid = D("0.40") if int(t // 4) % 2 == 0 else D("0.50")
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def moving_until(t):
    return always_moving(t) if t < 220 else {"bid": D("0.49"), "ask": D("0.51"), "age_s": 0.1}


def test_no_placement_after_the_cutoff(tmp_path, monkeypatch):
    sim, rep, log = run_on(tmp_path, monkeypatch, moving_until)
    assert [e for e in log if e[0] == "submit"] == []
    assert any(ff(s).get("decision") == "OPEN_FASTMOVE_SKIP" for s in sim.steps())


def test_threshold_and_lookback_from_params(tmp_path, monkeypatch):
    sim, rep, log = run_on(tmp_path, monkeypatch, fast_then_calm, {"threshold": 0.2, "lookback_s": 15})
    assert not any(ff(s).get("decision") == "OPEN_FASTMOVE_SKIP" for s in sim.steps())
    assert [e for e in log if e[0] == "submit"]


def test_invalid_params_fail_closed(tmp_path, monkeypatch):
    sim, rep, log = run_on(tmp_path, monkeypatch, fast_then_calm, {"threshold": "x"})
    assert [e for e in log if e[0] == "submit"] == []
