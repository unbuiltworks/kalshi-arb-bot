"""Mechanics of the offline backtest harness (synthetic books only)."""
from decimal import Decimal as D

import pytest

from src import pmus_directional_backtest as B


def fr(t, bid, ask, ib=None, ia=None, bq=100, aq=100):
    return {"t": float(t), "yes_bid": D(bid), "yes_ask": D(ask),
            "bid_q": bq, "ask_q": aq, "state": "MARKET_STATE_OPEN",
            "ib": None if ib is None else D(ib),
            "ia": None if ia is None else D(ia), "ti": float(t)}


SIM = {"ladder_levels": 1, "latency_s": 3.0}


def mk(policy=None, fill="touch", outcome=1):
    s = dict(B.SIM_DEFAULTS)
    s.update(SIM, fill=fill)
    return B.Market("aec-x-a-b", D("0.01"), outcome,
                    policy or {"directional": False}, s)


def test_new_order_not_fillable_before_latency_and_touch_fills():
    m = mk()
    m.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
    yes = m.orders[("YES", 0)]
    assert yes["px"] == D("0.47") and yes["active_t"] == 3.0
    m.fills_at(fr(1, "0.46", "0.47"))          # before active: no fill
    assert m.pos["YES"] == 0
    m.fills_at(fr(3, "0.46", "0.47"))          # ask touches 0.47
    assert m.pos["YES"] == D(2)


def test_through_needs_the_ask_strictly_below_the_bid():
    m = mk(fill="through")
    m.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
    m.fills_at(fr(3, "0.46", "0.47"))
    assert m.pos["YES"] == 0
    m.fills_at(fr(6, "0.45", "0.46"))
    assert m.pos["YES"] == D(2)


def test_a_cancelled_order_stays_fillable_until_the_cancel_lands():
    m = mk()
    m.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
    m.fills_at(fr(3, "0.48", "0.50"))
    m._replace({}, 3.0)                        # cancel at t=3, lands t=6
    m.fills_at(fr(4, "0.45", "0.46"))          # runs over the stale bid
    assert m.pos["YES"] == D(2)


def test_guard_withholds_an_opening_above_the_international_fair():
    m = mk()
    m.decide(fr(0, "0.48", "0.50", "0.40", "0.42"), flip=False)
    assert ("YES", 0) not in m.orders          # YES 0.47 > 0.41 - 0.01
    assert ("NO", 0) in m.orders


def test_size_cap_and_settlement_accounting():
    m = mk(outcome=0)
    m.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
    m.fills_at(fr(3, "0.46", "0.47", aq=1))    # only 1 displayed
    assert m.pos["YES"] == D(1)
    m.pos.update(YES=D(3), NO=D(2))
    m.cost.update(YES=D("1.41"), NO=D("0.98"))
    r = m.result()
    assert D(r["matched_qty"]) == D(2)
    assert D(r["matched_pnl"]) == D(2) - D(2) * (D("0.47") + D("0.49"))
    assert r["residual_side"] == "YES" and D(r["residual_pnl"]) == -D("0.47")


def test_align_intl_detects_flip():
    same = [fr(i, "0.60", "0.62", "0.60", "0.62") for i in range(20)]
    flip = [fr(i, "0.60", "0.62", "0.38", "0.40") for i in range(20)]
    bad = [fr(i, "0.60", "0.62", "0.10", "0.12") for i in range(20)]
    assert B.align_intl(same) is True
    assert B.align_intl(flip) is False
    assert B.align_intl(bad) is None


def test_run_reports_components_separately_and_labels_theoretical():
    frames = {"aec-x-a-b": [fr(i * 3, "0.48", "0.50", "0.49", "0.51")
                            for i in range(10)]}
    meta = {"aec-x-a-b": {"tick": "0.01", "outcome_yes": 1, "flip": False}}
    for pol in ({"directional": False},
                {"directional": True, "cfg": {"judge_openings": False}}):
        r = B.run(frames, meta, pol, SIM)
        assert r["label"].startswith("THEORETICAL")
        for k in ("1_settled_trading_pnl_after_fees_usd",
                  "2_confirmed_maker_rebates_usd",
                  "3_confirmed_liquidity_rewards_usd",
                  "4_total_realized_net_usd", "5_modelled_incentives_usd",
                  "6_matched_pnl_usd", "6_residual_pnl_usd",
                  "7_peak_capital_usd"):
            assert k in r


# ---- 29 Nov throughput levers (offline keys; all default off)
TF = {"directional": False, "require_fair": True, "edge_min": "0",
      "ev_fill_loss": "0.02"}


def test_conservative_fair_needs_a_settled_band():
    m = mk(dict(TF, tf_conservative=True))
    m.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    assert not m.orders                         # band not settled yet
    for t in range(1, 12):
        m.decide(fr(t, "0.40", "0.42", "0.49", "0.51"), flip=False)
    assert ("YES", 0) in m.orders               # 0.50 - 0.39 >= 0.02


def test_join_rests_at_the_touch_only_when_the_edge_holds_there():
    m = mk(dict(TF, price_mode="join"))
    m.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    assert m.orders[("YES", 0)]["px"] == D("0.40")
    m2 = mk(dict(TF, price_mode="join"))
    m2.decide(fr(0, "0.48", "0.50", "0.51", "0.52"), flip=False)
    # touch 0.48 has 0.035 edge vs mid .515 -> joined; 0.47 default not used
    assert m2.orders[("YES", 0)]["px"] == D("0.48")


def test_pause_side_keeps_the_side_the_move_runs_away_from():
    pol = dict(TF, pause_side=True)
    m = mk(pol)
    m.sim["pauses"] = True
    m.decide(fr(0, "0.50", "0.52", "0.60", "0.62"), flip=False)
    m.decide(fr(1, "0.46", "0.48", "0.60", "0.62"), flip=False)  # YES fell
    assert m.move_dir == -1
    assert ("YES", 0) not in m.orders
    m0 = mk(TF)
    m0.sim["pauses"] = True
    m0.decide(fr(0, "0.50", "0.52", "0.40", "0.42"), flip=False)
    m0.decide(fr(1, "0.54", "0.56", "0.40", "0.42"), flip=False)  # YES rose
    assert not m0.orders                       # default: both pulled
    m1 = mk(pol)
    m1.sim["pauses"] = True
    m1.decide(fr(0, "0.50", "0.52", "0.40", "0.42"), flip=False)
    m1.decide(fr(1, "0.54", "0.56", "0.40", "0.42"), flip=False)
    assert ("NO", 0) not in m1.orders          # NO threatened when YES rises


def test_slot_limit_and_campaign_room():
    f1 = [fr(t, "0.40", "0.42", "0.49", "0.51") for t in range(0, 40)]
    frames = {"aec-x-a-b": f1, "aec-x-c-d": [dict(f, t=f["t"] + 0.1)
                                             for f in f1]}
    meta = {s: {"tick": "0.01", "outcome_yes": 1, "flip": False}
            for s in frames}
    one = B.run(frames, meta, TF, {"max_markets": 1, "ladder_levels": 1})
    both = B.run(frames, meta, TF, {"ladder_levels": 1})
    d1 = {x["slug"]: x["decisions"] for x in one["rows"]}
    assert d1["aec-x-a-b"].get("placed") and d1["aec-x-c-d"].get("no_slot")
    assert not any(x["decisions"].get("no_slot") for x in both["rows"])
    assert one["capital"]["slot_occupancy"] > 0
    none = B.run(frames, meta, TF, {"campaign_usd": "0.5",
                                    "ladder_levels": 1})
    assert all(not int(x["decisions"].get("placed", 0)) or
               x["decisions"].get("campaign_cap") for x in none["rows"])


# ---- four-market release candidate (offline keys, default off) -----------
def _two(edge_b="0.49", edge_b_hi="0.51", n=400):
    """Market a: fair 0.43 vs book 0.40/0.42 (its bid rests behind the
    touch); market b: fair mid `edge_b`.."""
    fa = [fr(t, "0.40", "0.42", "0.42", "0.44") for t in range(0, n)]
    fb = [dict(fr(t, "0.40", "0.42", edge_b, edge_b_hi), t=t + 0.1)
          for t in range(0, n)]
    frames = {"aec-x-a-b": fa, "aec-x-c-d": fb}
    meta = {s: {"tick": "0.01", "outcome_yes": 1, "flip": False}
            for s in frames}
    return frames, meta


def test_econ_rotation_default_off_reproduces_the_slot_model():
    frames, meta = _two()
    base = B.run(frames, meta, TF, {"max_markets": 1, "ladder_levels": 1})
    assert base["capital"]["rotations"] == 0
    assert "econ_rotations" not in base["capital"]
    d = {x["slug"]: x["decisions"] for x in base["rows"]}
    # the second market waits for the whole recording (it gets the slot
    # only on its last frame, after the first market's recording ends)
    assert d["aec-x-a-b"].get("placed") == 1
    assert d["aec-x-c-d"].get("no_slot") >= 790


def test_econ_rotation_moves_the_slot_to_the_better_edge_after_the_hold():
    frames, meta = _two()
    sim = {"max_markets": 1, "ladder_levels": 1, "econ_rotate": True,
           "rot_min_hold_s": 120.0, "rot_margin": "0.01"}
    r = B.run(frames, meta, TF, sim)
    ev = r["capital"]["econ_rotations"]
    assert len(ev) == 1 and r["capital"]["rotations"] == 1
    assert ev[0]["out"] == "aec-x-a-b" and ev[0]["into"] == "aec-x-c-d"
    assert ev[0]["t"] >= 120.0                       # minimum hold
    assert D(ev[0]["in_edge"]) - D(ev[0]["out_edge"]) >= D("0.01")
    d = {x["slug"]: x["decisions"] for x in r["rows"]}
    assert d["aec-x-c-d"].get("placed")              # it got the slot


def test_econ_rotation_respects_margin_min_edge_and_backoff():
    frames, meta = _two()
    base = {"max_markets": 1, "ladder_levels": 1, "econ_rotate": True}
    r = B.run(frames, meta, TF, dict(base, rot_margin="0.20"))
    assert r["capital"]["rotations"] == 0            # hysteresis
    r = B.run(frames, meta, TF, dict(base, rot_min_edge="0.20"))
    assert r["capital"]["rotations"] == 0            # candidate minimum
    r = B.run(frames, meta, TF, dict(base, rot_min_hold_s=1000.0))
    assert r["capital"]["rotations"] == 0            # minimum hold
    # the two swap edges half way: only the backoff stops a swap back
    fa = [fr(t, "0.40", "0.42", "0.42", "0.44") if t < 200 else
          fr(t, "0.40", "0.42", "0.55", "0.57") for t in range(0, 600)]
    fb = [dict(fr(t, "0.40", "0.42", "0.49", "0.51") if t < 200 else
               fr(t, "0.40", "0.42", "0.42", "0.44"), t=t + 0.1)
          for t in range(0, 600)]
    frames = {"aec-x-a-b": fa, "aec-x-c-d": fb}
    r = B.run(frames, meta, TF, dict(base, rot_backoff_s=5000.0))
    assert r["capital"]["rotations"] == 1
    r = B.run(frames, meta, TF, dict(base, rot_backoff_s=60.0))
    assert r["capital"]["rotations"] == 2


def test_econ_rotation_never_releases_a_market_with_inventory():
    frames, meta = _two()
    # market a's bid fills at t=50 (the ask comes down onto it)
    fa = frames["aec-x-a-b"]
    for i in range(50, 60):
        fa[i] = fr(i, "0.36", "0.38", "0.42", "0.44")
    r = B.run(frames, meta, TF, {"max_markets": 1, "ladder_levels": 1,
                                 "econ_rotate": True})
    rows = {x["slug"]: x for x in r["rows"]}
    assert int(rows["aec-x-a-b"]["fills"]) >= 1
    assert rows["aec-x-a-b"]["pos"]["YES"] != rows["aec-x-a-b"]["pos"]["NO"]
    assert r["capital"]["rotations"] == 0


def test_open_pace_limits_new_opening_orders():
    f1 = [fr(t, "0.40", "0.42", "0.49", "0.51") for t in range(0, 30)]
    frames = {"aec-x-%s-z" % k: [dict(f, t=f["t"] + i * 0.01) for f in f1]
              for i, k in enumerate("abcdef")}
    meta = {s: {"tick": "0.01", "outcome_yes": 1, "flip": False}
            for s in frames}
    free = B.run(frames, meta, TF, {"ladder_levels": 1})
    paced = B.run(frames, meta, TF, {"ladder_levels": 1,
                                     "open_pace_per_min": 2})
    n = lambda r: sum(int(x["decisions"].get("placed", 0))  # noqa: E731
                      for x in r["rows"])
    assert n(free) >= 6 and n(paced) == 2
    assert sum(int(x["decisions"].get("paced", 0))
               for x in paced["rows"]) > 0


def test_pause_completions_normal_keeps_the_completion_price_and_size():
    def run(extra):
        m = mk(dict(TF, pause_depth=True, pause_min_size=True, **extra))
        m.sim["pauses"] = True
        m.pos["YES"], m.cost["YES"] = D("2"), D("0.80")
        m.decide(fr(0, "0.50", "0.52", "0.50", "0.52"), flip=False)
        m.decide(fr(1, "0.44", "0.46", "0.50", "0.52"), flip=False)  # jump
        return m.orders.get(("NO", 0))
    deep, norm = run({}), run({"pause_completions_normal": True})
    assert norm is not None and norm["role"] == "complete"
    assert norm["left"] == D("2")                    # full completion size
    if deep is not None:
        assert norm["px"] >= deep["px"] and deep["left"] <= norm["left"]


def test_econ_rotation_needs_a_persistent_candidate_edge():
    frames, meta = _two()
    base = {"max_markets": 1, "ladder_levels": 1, "econ_rotate": True}
    r = B.run(frames, meta, TF, dict(base, rot_persist_s=60.0))
    assert r["capital"]["rotations"] == 1
    assert r["capital"]["econ_rotations"][0]["t"] >= 120.0
    # an edge that flickers every 30 s never persists for 60 s
    fb = frames["aec-x-c-d"]
    for i, f in enumerate(fb):
        if (i // 30) % 2:
            fb[i] = dict(fr(i, "0.40", "0.42", "0.40", "0.42"), t=f["t"])
    r = B.run(frames, meta, TF, dict(base, rot_persist_s=60.0))
    assert r["capital"]["rotations"] == 0


# ---- scaling study (29 Nov): queue fill model, inside quote, re-open,
# ---- shared risk / allocator. All offline keys, default off. -------------
def frq(t, bid, ask, bl, al, vol, ib="0.49", ia="0.51"):
    f = fr(t, bid, ask, ib, ia)
    f.update(bl=bl, al=al, vol=float(vol))
    return f


def _rest(m, side="YES", px="0.47", t0=0):
    m.orders[(side, 0)] = {"side": side, "px": D(px), "left": D(2),
                           "role": "open", "level": 0, "active_t": float(t0),
                           "dies_t": None, "placed_t": float(t0)}
    return m.orders[(side, 0)]


def test_new_sim_keys_default_off_and_old_models_unchanged():
    d = B.SIM_DEFAULTS
    assert d["scale"] is None and d["keep_deeper_ticks"] == 0
    assert d["fill"] == "touch"
    m = mk()
    m.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
    m.fills_at(fr(3, "0.46", "0.47"))
    assert m.pos["YES"] == D(2) and m.risk is None


def test_queue_order_joins_behind_the_displayed_size_and_needs_volume():
    m = mk(fill="queue")
    _rest(m)
    bl = [["0.47", 1000], ["0.46", 500]]
    al = [["0.49", 800]]
    m.fills_at(frq(1, "0.47", "0.49", bl, al, 0))       # joins: 1000 ahead
    assert m.orders[("YES", 0)]["front"] == 1000.0
    m.fills_at(frq(2, "0.47", "0.49", bl, al, 600))     # 300 trade at bid
    assert m.pos["YES"] == 0
    assert m.orders[("YES", 0)]["front"] == 700.0
    m.fills_at(frq(3, "0.47", "0.49", [["0.47", 700]], al, 1200))
    assert m.pos["YES"] == 0                            # 400 still ahead
    m.fills_at(frq(4, "0.47", "0.49", [["0.47", 400]], al, 2100))
    assert m.pos["YES"] == D(2)                         # volume passed us
    assert m.fills[-1]["px"] == D("0.47")


def test_queue_a_bid_behind_the_touch_does_not_fill_on_volume():
    m = mk(fill="queue")
    _rest(m, px="0.46")
    bl = [["0.47", 1000], ["0.46", 50]]
    m.fills_at(frq(1, "0.47", "0.49", bl, [["0.49", 9]], 0))
    m.fills_at(frq(2, "0.47", "0.49", bl, [["0.49", 9]], 1e6))
    assert m.pos["YES"] == 0                            # not at the touch
    m.fills_at(frq(3, "0.44", "0.45", [["0.44", 5]], [["0.45", 9]], 1e6))
    assert m.pos["YES"] == D(2)                         # traded through


def test_queue_a_bid_inside_the_spread_is_first_and_fills_on_any_sell():
    m = mk(fill="queue")
    _rest(m, px="0.48")
    bl = [["0.47", 1000]]
    al = [["0.50", 800]]
    m.fills_at(frq(1, "0.47", "0.50", bl, al, 100))
    assert m.orders[("YES", 0)]["front"] == 0.0
    m.fills_at(frq(2, "0.47", "0.50", bl, al, 100))     # no volume
    assert m.pos["YES"] == 0
    m.fills_at(frq(3, "0.47", "0.50", bl, al, 103))     # 1.5 hits the bid
    assert m.pos["YES"] == D(1)
    m.fills_at(frq(4, "0.47", "0.50", bl, al, 200))
    assert m.pos["YES"] == D(2)


def test_queue_cancels_ahead_advance_the_order_and_no_side_is_no_ask_level():
    m = mk(fill="queue")
    _rest(m)
    al = [["0.49", 800]]
    m.fills_at(frq(1, "0.47", "0.49", [["0.47", 1000]], al, 0))
    m.fills_at(frq(2, "0.47", "0.49", [["0.47", 400]], al, 0))   # cancels
    f = m.orders[("YES", 0)]["front"]
    assert 0 <= f <= 400                       # never more than displayed
    n = mk(fill="queue")
    _rest(n, side="NO", px="0.51")             # = YES ask level 0.49
    n.fills_at(frq(1, "0.47", "0.49", [["0.47", 1]], [["0.49", 800]], 0))
    assert n.orders[("NO", 0)]["front"] == 800.0


def test_queue_without_levels_or_volume_only_fills_through():
    m = mk(fill="queue")
    _rest(m, px="0.46")
    m.fills_at(fr(1, "0.47", "0.49"))
    m.fills_at(fr(2, "0.47", "0.49"))
    assert m.pos["YES"] == 0
    m.fills_at(fr(3, "0.44", "0.45"))
    assert m.pos["YES"] == D(2)


TFC = dict(TF, tf_conservative=True)


def _settle(m, bid, ask, ib, ia, t0=0, n=12):
    for t in range(t0, t0 + n):
        m.decide(fr(t, bid, ask, ib, ia), flip=False)
    return t0 + n


def test_inside_quotes_fair_minus_edge_when_it_is_at_or_inside_the_touch():
    off = mk(TFC)
    _settle(off, "0.40", "0.46", "0.495", "0.505")
    assert off.orders[("YES", 0)]["px"] == D("0.39")    # touch - 1 tick
    on = mk(dict(TFC, inside=True))
    _settle(on, "0.40", "0.46", "0.495", "0.505")
    o = on.orders[("YES", 0)]
    assert o["px"] == D("0.44") and o["inside"]         # 4-tick cap
    assert D("0.50") - o["px"] >= D("0.02")
    one = mk(dict(TFC, inside=True, inside_max_ticks=1))
    _settle(one, "0.40", "0.46", "0.495", "0.505")
    assert one.orders[("YES", 0)]["px"] == D("0.41")
    # behind the touch: nothing changes
    b = mk(dict(TFC, inside=True))
    _settle(b, "0.48", "0.50", "0.485", "0.495")
    assert b.orders[("YES", 0)]["px"] == D("0.47")      # behind: as before
    assert not b.orders[("YES", 0)]["inside"]
    at = mk(dict(TFC, inside=True))
    _settle(at, "0.48", "0.50", "0.495", "0.505")
    assert at.orders[("YES", 0)]["px"] == D("0.48")     # AT the touch


def test_inside_never_reaches_the_ask_and_keeps_the_pair_cap():
    m = mk(dict(TFC, inside=True))
    _settle(m, "0.44", "0.46", "0.545", "0.555")
    assert m.orders[("YES", 0)]["px"] == D("0.45")      # ask - 1 tick
    w = mk(dict(TFC, inside=True, inside_max_ticks=9))
    _settle(w, "0.40", "0.60", "0.495", "0.505")
    px = {k[0]: o["px"] for k, o in w.orders.items()}
    assert sum(px.values()) <= D("0.97")
    # 0.48 + 0.48 fits; fair 0.50 +- 2c on both sides
    assert px == {"YES": D("0.48"), "NO": D("0.48")}


def test_pair_reopen_skips_the_cooldown_only_once_the_pair_is_locked():
    def after_fill(pol, pos):
        m = mk(dict(TFC, **pol))
        m.pos = {"YES": D(pos[0]), "NO": D(pos[1])}
        m.cost = {"YES": D(pos[0]) * D("0.45"), "NO": D(pos[1]) * D("0.45")}
        m.last_fill_t = {"YES": 0.0, "NO": 11.0}
        _settle(m, "0.40", "0.46", "0.425", "0.435", t0=0, n=14)
        return {k[0]: o["role"] for k, o in m.orders.items()}
    # NO filled at t=11; cooldown 10 s -> NO may not open again at t=13
    assert "NO" not in after_fill({}, (2, 2))
    assert "NO" in after_fill({"pair_reopen": 0.0}, (2, 2))
    # unbalanced: the cooldown stays whatever the flag
    got = after_fill({"pair_reopen": 0.0}, (0, 2))
    assert got.get("NO") is None and got.get("YES") == "complete"


def test_keep_deeper_keeps_a_bid_below_its_target():
    m = mk(TF)
    m.sim["keep_deeper_ticks"] = 1
    m.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    m.decide(fr(1, "0.41", "0.43", "0.49", "0.51"), flip=False)
    assert m.orders[("YES", 0)]["px"] == D("0.39")      # target 0.40: kept
    assert m.decisions["kept_deeper"] == 1 and m.cancels == 0
    m.decide(fr(2, "0.43", "0.45", "0.49", "0.51"), flip=False)
    assert m.orders[("YES", 0)]["px"] == D("0.42")      # 3 ticks: replaced


def _many(n, k=60, fairs=None):
    frames, meta = {}, {}
    for i in range(n):
        s = "aec-x-m%02d-z" % i
        ib, ia = (fairs or {}).get(i, ("0.49", "0.51"))
        frames[s] = [fr(t, "0.40", "0.46", ib, ia) for t in range(0, k)]
        meta[s] = {"tick": "0.01", "outcome_yes": 0, "flip": False}
    return frames, meta


def test_scale_risk_loss_stop_counts_resting_bids_across_markets():
    frames, meta = _many(12)
    free = B.run(frames, meta, TFC, {"ladder_levels": 1})
    n_free = sum(1 for x in free["rows"] if x["decisions"].get("placed"))
    assert n_free == 12
    r = B.run(frames, meta, TFC, {"ladder_levels": 1, "scale": {
        "slots": 12, "stop": "3.0", "unpaired": "10", "alloc": False}})
    sc = r["capital"]["scale"]
    # each market wants 2 x 0.39 on both sides: worst case $0.78 a market
    assert D(sc["peak_worst_usd"]) < D("3.0")
    assert sc["gate_refused"] > 0
    assert r["capital"]["peak_resting_opening_orders"] == 3


def test_scale_risk_unpaired_ceiling_binds_with_the_stop_off():
    frames, meta = _many(12)
    r = B.run(frames, meta, TFC, {"ladder_levels": 1, "scale": {
        "slots": 12, "stop": "0", "unpaired": "2.0", "alloc": False}})
    assert D(r["capital"]["scale"]["peak_worst_usd"]) <= D("2.0")
    assert r["capital"]["scale"]["gate_refused"] > 0


def test_scale_allocator_rests_the_best_scoring_markets():
    # market 11 has the widest edge (fair 0.56): it must be among the
    # markets that rest, though eleven others reach the gate first
    frames, meta = _many(12, fairs={11: ("0.555", "0.565")})
    cfg = {"slots": 12, "stop": "1.7", "unpaired": "10"}
    fifo = B.run(frames, meta, TFC, {"ladder_levels": 1,
                                     "scale": dict(cfg, alloc=False)})
    alloc = B.run(frames, meta, TFC, {"ladder_levels": 1,
                                      "scale": dict(cfg, alloc=True)})
    pf = {x["slug"]: x["decisions"].get("placed", 0) for x in fifo["rows"]}
    pa = {x["slug"]: x["decisions"].get("placed", 0) for x in alloc["rows"]}
    assert not pf["aec-x-m11-z"] and pa["aec-x-m11-z"]
    assert alloc["capital"]["scale"]["alloc_denied"] > 0
    assert D(alloc["capital"]["scale"]["peak_worst_usd"]) < D("1.7")


def test_scale_slots_bound_how_many_markets_are_tracked():
    frames, meta = _many(12)
    r = B.run(frames, meta, TFC, {"ladder_levels": 1, "scale": {
        "slots": 4, "stop": "0", "unpaired": "1e9", "alloc": True}})
    assert sum(1 for x in r["rows"] if x["decisions"].get("placed")) == 4
    assert sum(1 for x in r["rows"]
               if not x["decisions"].get("placed")) == 8


def test_loader_carries_levels_and_volume_when_recorded(tmp_path):
    import gzip
    import json
    p = tmp_path / "t.jsonl.gz"
    with gzip.open(p, "wt") as fh:
        fh.write(json.dumps({"games": [], "starts": {"x-a-b": 5}}) + "\n")
        fh.write(json.dumps({"slug": "x-a-b", "tu": 1, "ub": 0.4,
                             "ua": 0.42, "ub3": [[0.4, 10]],
                             "ua3": [[0.42, 7]], "ush": 12}) + "\n")
        fh.write(json.dumps({"slug": "x-a-b", "tu": 2, "ub": 0.4,
                             "ua": 0.42}) + "\n")
    got = B.load_cross_venue([str(p)])["aec-x-a-b"]
    assert got[0]["bl"] == [[0.4, 10]] and got[0]["vol"] == 12.0
    assert "bl" not in got[1] and "vol" not in got[1]


def test_missing_data_never_generates_a_fill():
    """Owner 2026-11-29. The gap guard is ON BY DEFAULT: an order placed
    before a hole in the recording is void at the hole, under every fill
    model, whether the replay goes through run() or drives a Market
    directly, and for a cancelled-but-not-yet-dead order too."""
    assert B.SIM_DEFAULTS["max_gap_s"] == 60.0
    f1 = [fr(t, "0.40", "0.42", "0.49", "0.51") for t in range(0, 20)]
    after = [fr(t, "0.30", "0.32", "0.49", "0.51")
             for t in range(9000, 9003)]
    frames = {"aec-x-a-b": f1 + after}
    meta = {"aec-x-a-b": {"tick": "0.01", "outcome_yes": 1, "flip": False}}
    for fill in ("touch", "through", "queue"):
        new = B.run(frames, meta, TF, {"ladder_levels": 1, "fill": fill})
        assert new["fills"] == 0, fill
        d = new["rows"][0]["decisions"]
        assert d["gap_cancel"] == 1 and d["gap_voided_orders"] >= 1
    # the old behaviour is reachable only by asking for it
    old = B.run(frames, meta, TF, {"ladder_levels": 1, "max_gap_s": None})
    assert old["fills"] == 1
    # a Market driven directly is guarded as well
    m = mk()
    m.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
    m.fills_at(fr(3, "0.48", "0.50"))
    m._replace({}, 3.0)                       # dying until t = 6
    m.decide(fr(4, "0.48", "0.50", "0.49", "0.51"), flip=False)
    assert m.orders and m.dying
    m.fills_at(fr(500, "0.30", "0.31"))       # first frame after a hole
    assert m.pos == {"YES": 0, "NO": 0} and not m.orders and not m.dying
    assert m.gaps == [(3.0, 500.0)]
    # exactly at the threshold is not a hole; just over it is
    for dt, n in ((60.0, 2), (60.5, 0)):
        k = mk()
        k.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
        k.fills_at(fr(3, "0.48", "0.50"))
        k.fills_at(fr(3 + dt, "0.40", "0.41"))
        assert k.pos["YES"] == n, dt


def test_no_fill_on_any_frame_after_a_hole_until_a_new_order_is_live():
    """Property: across random books with one hole, no fill is ever made
    by an order placed before the hole."""
    import random
    rnd = random.Random(7)
    for _case in range(40):
        hole = rnd.randint(61, 20000)
        pre = [fr(t, "0.40", "0.42", "0.49", "0.51")
               for t in range(0, rnd.randint(12, 40))]
        t0 = pre[-1]["t"] + hole
        b = rnd.choice(["0.20", "0.30", "0.36", "0.39"])
        post = [fr(t0 + i, b, str(D(b) + D("0.02")), "0.49", "0.51")
                for i in range(0, 30)]
        m = mk(TF, fill=rnd.choice(["touch", "through", "queue"]))
        for f in pre + post:
            m.fills_at(f)
            m.decide(f, flip=False)
        for fl in m.fills:
            assert fl["placed_t"] is not None and fl["placed_t"] >= t0, \
                (hole, fl)


# ------------------------------------------------------------------
# INVENTORY / QUEUE STUDY (29 Nov): refresh tolerance, inventory skew,
# completion-first under a request budget, calibrated latencies, queue
# cancel attribution. Every key default off.
def test_inventory_queue_keys_default_off():
    d = B.SIM_DEFAULTS
    assert d["refresh_tol_ticks"] == 0 and d["req_budget"] is None
    assert d["place_latency_s"] is None and d["cancel_latency_s"] is None
    assert d["step_s"] is None and d["queue_cancel"] == "prob"


def test_refresh_tol_keeps_deeper_and_dearer_only_with_the_edge():
    m = mk(TF)
    m.sim.update(refresh_tol_ticks=1, ladder_levels=3, ladder_step_ticks=2)
    m.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    px0 = {k: o["px"] for k, o in m.orders.items()}
    assert px0 == {("YES", 0): D("0.39"), ("YES", 1): D("0.37"),
                   ("YES", 2): D("0.35")}
    # touch up a tick: every level is one tick deeper than target -> kept
    m.decide(fr(1, "0.41", "0.43", "0.49", "0.51"), flip=False)
    assert {k: o["px"] for k, o in m.orders.items()} == px0
    assert m.cancels == 0 and m.decisions["kept_tol"] == 3
    # touch down two ticks from there (0.39/0.41): level 0 would sit AT
    # the touch (not allowed) -> replaced; deeper levels dearer by a tick,
    # full edge -> kept
    m.decide(fr(2, "0.39", "0.41", "0.49", "0.51"), flip=False)
    assert m.orders[("YES", 0)]["px"] == D("0.38")
    assert m.orders[("YES", 1)]["px"] == D("0.37")
    assert m.orders[("YES", 2)]["px"] == D("0.35")
    assert m.cancels == 1
    # without the tolerance the same move replaces all three
    n = mk(TF)
    n.sim.update(ladder_levels=3, ladder_step_ticks=2)
    for f in (fr(0, "0.40", "0.42", "0.49", "0.51"),
              fr(1, "0.41", "0.43", "0.49", "0.51")):
        n.decide(f, flip=False)
    assert n.cancels == 3


def test_refresh_tol_never_keeps_without_a_target_or_without_the_edge():
    m = mk(TF)
    m.sim.update(refresh_tol_ticks=3)
    m.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    assert ("YES", 0) in m.orders
    # the fair is gone: the target is gone: cancelled whatever the tolerance
    m.decide(fr(1, "0.40", "0.42"), flip=False)
    assert not m.orders and m.cancels == 1
    # dearer than target and short of the edge at its own price
    k = mk(TF)
    k.sim.update(refresh_tol_ticks=2)
    k.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    o = k.orders[("YES", 0)]
    tg = {"side": "YES", "px": D("0.38"), "qty": D(2), "role": "open",
          "level": 0}
    k._ctx.update(touch={"YES": D("0.41"), "NO": D("0.57")})
    assert k._refresh_ok(("YES", 0), o, tg, {("YES", 0): tg}) is True
    k.fair_now = D("0.405")            # 1.5c at 0.39, 2.5c at 0.38
    k._ctx["mid"] = D("0.405")
    assert k._refresh_ok(("YES", 0), o, tg, {("YES", 0): tg}) is False
    k.fair_now = k._ctx["mid"] = D("0.50")
    k._ctx["depth"] = {"YES": 5, "NO": 5}            # pause depth
    assert k._refresh_ok(("YES", 0), o, tg, {("YES", 0): tg}) is False


def test_same_price_replacements_are_counted():
    m = mk(TF)
    m.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    m.decide(fr(1, "0.40", "0.42"), flip=False)          # fair flickers
    m.decide(fr(2, "0.40", "0.42", "0.49", "0.51"), flip=False)
    assert m.decisions["replace_same_px_30s"] == 1
    assert m.decisions["placed_open"] == 2


def test_queue_cancel_attribution_optimistic_and_pessimistic():
    def front(mode):
        m = mk(fill="queue")
        m.sim["queue_cancel"] = mode
        _rest(m)
        al = [["0.49", 800]]
        m.fills_at(frq(1, "0.47", "0.49", [["0.47", 1000]], al, 0))
        # 2000 more join behind us, then 600 leave with no trade
        m.fills_at(frq(2, "0.47", "0.49", [["0.47", 3000]], al, 0))
        m.fills_at(frq(3, "0.47", "0.49", [["0.47", 2400]], al, 0))
        return m.orders[("YES", 0)]["front"]
    a, p, b = front("ahead"), front("prob"), front("behind")
    assert a == 400.0 and b == 1000.0 and a <= p <= b


def test_place_and_cancel_latency_are_separate_and_sequential():
    m = mk(TF)
    m.sim.update(place_latency_s=0.9, cancel_latency_s=0.55,
                 ladder_levels=3, ladder_step_ticks=2)
    m.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    acts = sorted(o["active_t"] for o in m.orders.values())
    assert acts == pytest.approx([0.9, 1.8, 2.7])
    m.decide(fr(10, "0.44", "0.46", "0.49", "0.51"), flip=False)
    dies = sorted(o["dies_t"] for o in m.dying)
    assert dies == pytest.approx([10.55, 11.1, 11.65])
    # the new orders go out after the three cancels
    assert min(o["active_t"] for o in m.orders.values()) == \
        pytest.approx(10 + 3 * 0.55 + 0.9)


def test_step_s_holds_orders_between_loop_passes():
    m = mk(TF)
    m.sim["step_s"] = 5.0
    m.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    m.decide(fr(3, "0.43", "0.45", "0.49", "0.51"), flip=False)
    assert m.orders[("YES", 0)]["px"] == D("0.39")       # not yet
    m.decide(fr(6, "0.43", "0.45", "0.49", "0.51"), flip=False)
    assert m.orders[("YES", 0)]["px"] == D("0.42")


def test_request_budget_defers_placements_never_cancels():
    f1 = [fr(t, "0.40", "0.42", "0.49", "0.51") for t in range(0, 4)]
    frames = {"aec-x-%s-z" % k: [dict(f, t=f["t"] + i * 0.01) for f in f1]
              for i, k in enumerate("abcd")}
    meta = {s: {"tick": "0.01", "outcome_yes": 1, "flip": False}
            for s in frames}
    free = B.run(frames, meta, TF, {"ladder_levels": 1})
    tight = B.run(frames, meta, TF, {
        "ladder_levels": 1,
        "req_budget": {"rps": 0.0, "burst": 4, "place": 2, "cancel": 2}})
    n = lambda r, k: sum(int(x["decisions"].get(k, 0))  # noqa: E731
                         for x in r["rows"])
    assert n(free, "placed") == 4 and n(tight, "placed") == 2
    assert n(tight, "deferred_open") > 0
    assert sum(x["requests"] for x in tight["rows"]) == 4
    # a cancel always goes, even with an empty bucket
    m = mk(TF)
    m.req = {"rps": 0.0, "burst": 2.0, "tok": 2.0, "t": 0.0}
    m.sim["req_budget"] = {"place": 2, "cancel": 2}
    m.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    assert m.orders and m.req["tok"] == 0.0
    m.decide(fr(1, "0.40", "0.42"), flip=False)
    assert not m.orders and m.cancels == 1 and m.req["tok"] == -2.0


def test_completion_first_under_a_request_budget():
    def run(first):
        m = mk(dict(TF, hedge_give="0.01", hedge_mode="reprice",
                    completion_first=first))
        m.sim.update(ladder_levels=3, ladder_step_ticks=2)
        m.req = {"rps": 0.0, "burst": 2.0, "tok": 2.0, "t": 0.0}
        m.sim["req_budget"] = {"place": 2, "cancel": 2}
        m.pos["NO"], m.cost["NO"] = D("2"), D("1.00")
        m.decide(fr(0, "0.40", "0.42", "0.39", "0.41"), flip=False)
        return m
    a, b = run(False), run(True)
    # one order's worth of budget: without the flag it can go to an
    # extension or a ladder level; with it the completion always gets it
    assert [o["role"] for o in b.orders.values()] == ["complete"]
    assert b.decisions["placed_complete"] == 1
    assert a.decisions["placed"] == 1


def test_conc_held_spares_the_first_clip_conc_does_not():
    f = fr(0, "0.40", "0.42", "0.415", "0.425")        # edge 3c at 0.39
    a = mk(dict(TF, conc="0.01"))
    a.decide(f, flip=False)
    assert ("YES", 0) not in a.orders                  # 2c + 2 x 1c > 3c
    b = mk(dict(TF, conc_held="0.01"))
    b.decide(f, flip=False)
    assert ("YES", 0) in b.orders                      # nothing in front
    c = mk(dict(TF, conc_held="0.01"))
    c.pos["YES"], c.cost["YES"] = D("2"), D("0.78")
    c.decide(f, flip=False)
    assert ("YES", 0) not in c.orders                  # 2 held: needs 4c


def test_inv_ladder_drops_levels_far_behind_a_pair_cap_completion():
    def run(on):
        m = mk(dict(TF, inv_ladder=on))
        m.sim.update(ladder_levels=3, ladder_step_ticks=2)
        m.pos["NO"], m.cost["NO"] = D("2"), D("1.30")   # YES <= 0.32
        m.decide(fr(0, "0.40", "0.42", "0.44", "0.46"), flip=False)
        return m
    off, on = run(False), run(True)
    assert off.orders[("YES", 0)]["role"] == "complete"
    assert off.orders[("YES", 0)]["px"] == D("0.32")
    assert ("YES", 1) in off.orders                     # 0.30: an opening
    assert on.orders[("YES", 0)]["px"] == D("0.32")
    assert ("YES", 1) not in on.orders and ("YES", 2) not in on.orders


def test_inv_pause_heavy_withholds_the_unpaired_side_only():
    def run(on, held):
        m = mk(dict(TF, pause_depth=True, inv_pause_heavy=on))
        m.sim["pauses"] = True
        if held:
            m.pos["YES"], m.cost["YES"] = D("2"), D("0.80")
        m.decide(fr(0, "0.40", "0.42", "0.60", "0.62"), flip=False)
        m.decide(fr(1, "0.34", "0.36", "0.60", "0.62"), flip=False)  # jump
        return m
    assert ("YES", 0) in run(False, True).orders        # deeper extension
    on = run(True, True)
    assert ("YES", 0) not in on.orders
    assert on.orders[("NO", 0)]["role"] == "complete"
    assert ("YES", 0) in run(True, False).orders        # flat: unchanged


def test_adapt_size_and_complete_exact():
    m = mk(dict(TF, adapt_size={"edge": "0.02"}))
    m.decide(fr(0, "0.40", "0.42", "0.415", "0.425"), flip=False)
    assert m.orders[("YES", 0)]["left"] == D(1)         # 1c to spare
    n = mk(dict(TF, adapt_size={"edge": "0.02"}))
    n.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    assert n.orders[("YES", 0)]["left"] == D(2)

    def comp(extra):
        k = mk(dict(TF, pause_depth=True, pause_min_size=True, **extra))
        k.sim["pauses"] = True
        k.pos["YES"], k.cost["YES"] = D("2"), D("0.80")
        k.decide(fr(0, "0.50", "0.52", "0.50", "0.52"), flip=False)
        k.decide(fr(1, "0.44", "0.46", "0.50", "0.52"), flip=False)
        return k.orders[("NO", 0)]
    assert comp({})["left"] == D(1)
    assert comp({"complete_exact": True})["left"] == D(2)


def test_pair_time_is_recorded():
    m = mk(TF)
    m.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
    m.pos["YES"] = D(0)
    _rest(m, "YES", "0.47", 0)
    m.fills_at(fr(5, "0.45", "0.46"))
    assert m.unbal_t == 5.0
    _rest(m, "NO", "0.50", 0)
    m.orders[("NO", 0)]["role"] = "complete"
    m.fills_at(fr(65, "0.51", "0.52"))
    assert m.pair_s == [60.0] and m.result()["pair_s"] == [60.0]


def test_no_fill_across_a_hole_with_every_new_key_on():
    """The gap guard holds with the calibrated latencies, the loop step,
    the refresh tolerance, the request budget and each queue variant."""
    import random
    rnd = random.Random(11)
    for _case in range(40):
        hole = rnd.randint(61, 20000)
        pre = [fr(t, "0.40", "0.42", "0.49", "0.51")
               for t in range(0, rnd.randint(12, 40))]
        t0 = pre[-1]["t"] + hole
        b = rnd.choice(["0.20", "0.30", "0.36", "0.39"])
        post = [fr(t0 + i, b, str(D(b) + D("0.02")), "0.49", "0.51")
                for i in range(0, 30)]
        m = mk(dict(TF, completion_first=True, conc_held="0.005",
                    inv_ladder=True, complete_exact=True),
               fill=rnd.choice(["touch", "through", "queue"]))
        m.sim.update(place_latency_s=0.9, cancel_latency_s=0.55,
                     step_s=rnd.choice([None, 5.0]),
                     refresh_tol_ticks=rnd.choice([1, 2, 3]),
                     queue_cancel=rnd.choice(["prob", "ahead", "behind"]),
                     ladder_levels=3,
                     req_budget={"place": 2, "cancel": 2})
        m.req = {"rps": 0.6, "burst": 6.0, "tok": 6.0, "t": -1e18}
        for f in pre + post:
            m.fills_at(f)
            m.decide(f, flip=False)
        for fl in m.fills:
            assert fl["placed_t"] is not None and fl["placed_t"] >= t0, \
                (hole, fl)
