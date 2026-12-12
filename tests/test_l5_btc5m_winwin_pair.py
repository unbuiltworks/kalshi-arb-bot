"""PAIR mode (L5_BTC5M_WINWIN_SEED_PARAMS phased=2; default off; phased=1 unchanged). Synthetic only."""
from __future__ import annotations

import json
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests.test_l5_btc5m_winwin_seed import inv, cfg, _payoff_after

Z = D(0)
UP, DN = "UP", "DOWN"


def c2(**kw):
    base = dict(phased=2, mode="FLOOR0")
    base.update(kw)
    return cfg(**base)


def bk(up_bid, spread="0.02"):
    b = D(str(up_bid))
    return {"bid": str(b), "ask": str(b + D(spread))}


def prop(q, c, fl, book, t, c_, pend=()):
    return WW.propose(qty=q, cost=c, pending=list(pend), fills=fl, book=book, t_in_window_s=t, cfg=c_)


def _fill(q, c, fl, o):
    x = o["qty"]
    q[o["side"]] += x; c[o["side"]] += x * o["price"]; fl.append((o["side"], x, x * o["price"]))


def test_validation_and_default_off():
    assert WW.DEFAULTS["phased"] == Z and not WW.pair_mode(WW.config({}))
    ok = WW.config({WW.PARAMS_ENV: json.dumps({"phased": 2})})
    assert ok != WW.INVALID and WW.pair_mode(ok) and WW.phased(ok)
    assert not WW.pair_mode(WW.config({WW.PARAMS_ENV: json.dumps({"phased": 1})}))
    for bad in ({"phased": 2, "pair_q": 0.4}, {"phased": 2, "pair_margin_early": 0.01, "pair_margin_late": 0.05},
                {"phased": 2, "max_imbalance_shares": 11}, {"phased": 3}):
        assert WW.config({WW.PARAMS_ENV: json.dumps(bad)}) == WW.INVALID, bad


def test_c_target_from_simulated_fill_table_symmetric_and_time_decaying():
    c_ = c2()
    book = bk("0.50")                                  # UP bid 0.50, DOWN bid 0.48
    early = WW.c_target(DN, book, D(10), c_)           # 290 s remaining -> deepest achievable offset
    mid = WW.c_target(DN, book, D(150), c_)
    assert early < mid < D("0.48") + D("0.001")
    assert WW.c_target(DN, book, D(280), c_) is None   # too little time: fill probability < pair_q at any price
    # symmetric: a mirrored book gives the same target for the mirrored side
    assert WW.c_target(UP, bk("0.48"), D(10), c_) == WW.c_target(DN, bk("0.50"), D(10), c_)


def test_multi_lot_early_accumulation_without_directional_gate():
    """bid + fee > mid would refuse phased=1 ACQUIRE; PAIR accumulates several lots on a wide book."""
    c_ = c2(seed_downside_usd="2", add_qty="0.5")
    q, c, fl = inv()
    book = bk("0.40", spread="0.04")
    kinds = []
    for t in (5, 10, 15, 20):
        o, tr = prop(q, c, fl, book, D(t), c_)
        assert o is not None, tr
        assert o["post_only"] is True and o["price"] <= WW.bid_of(o["side"], book)
        kinds.append(o["kind"]); _fill(q, c, fl, o)
    assert q[UP] > 0 and q[DN] > 0 and q[UP] + q[DN] >= D("1.2") and len(kinds) == 4
    assert {"COMPLEMENT", "COMPLETE"} & set(kinds)


def test_admission_refuses_when_achievable_complement_makes_pair_unprofitable():
    c_ = c2(seed_downside_usd="2")
    q, c, fl = inv((UP, 1, "0.80"))                    # heavy UP at 0.80; DOWN bid ~0.18
    o, tr = prop(q, c, fl, bk("0.80"), D(250), c_)      # late phase delegates; check MIDDLE below
    o, tr = prop(q, c, fl, bk("0.80"), D(200), c_)      # 100 s remaining: complement ~0.18-0.09 -> fine
    assert o is None or o["side"] == DN
    q, c, fl = inv((UP, 1, "0.95"))
    o, tr = prop(q, c, fl, bk("0.60"), D(200), c_, )     # UP avg 0.95, DOWN achievable ~0.38-offset: > 1
    assert o is None or o["side"] == DN
    assert tr.get("refused", {}).get(UP) == "NO_PROFITABLE_COMPLETION_PATH"
    q, c, fl = inv()
    o, tr = prop(q, c, fl, bk("0.60"), D(200), c2(seed_downside_usd="2", pair_margin_early="0.5",
                                                   pair_margin_late="0.5"))
    assert o is None and tr["why"] == "NO_ADMISSIBLE_LOT"


def test_imbalance_cap():
    c_ = c2(seed_downside_usd="2", max_imbalance_shares="1", add_qty="0.5")
    q, c, fl = inv((UP, 1, "0.20"))
    o, tr = prop(q, c, fl, bk("0.30"), D(10), c_)
    assert o is not None and o["side"] == DN            # light side preferred
    assert tr["refused"].get(UP) == "IMBALANCE_CAP"


def test_accumulation_continues_after_first_profitable_pair():
    c_ = c2(seed_downside_usd="2", mode="DOWNSIDE", downside_usd="1")
    q, c, fl = inv((UP, 1, "0.40"), (DN, 1, "0.45"))   # profitable pair established
    o, tr = prop(q, c, fl, bk("0.40"), D(30), c_)
    assert o is not None and o["kind"] in ("EXTEND", "ACQUIRE"), tr


def test_late_completion_reuses_floor_improving_complete_and_holds_residual():
    c_ = c2(seed_downside_usd="2")
    q, c, fl = inv((UP, 2, "0.40"))
    o, tr = prop(q, c, fl, bk("0.40"), D(250), c_)      # DOWN bid 0.58: 0.40+0.58 < 1 floor improves
    assert o is not None and o["kind"] == "COMPLETE" and o["side"] == DN and o["qty"] <= D(2)
    q, c, fl = inv((UP, 2, "0.40"), (DN, 2, "0.45"))
    o, tr = prop(q, c, fl, bk("0.20", spread="0.02"), D(250), c_)   # balanced: no floor-improving buy, hold
    assert o is None and tr["why"] == "NO_IMPROVING_ACTION_HOLD_RESIDUAL"
    o, tr = prop(q, c, fl, bk("0.40"), D(296), c_)
    assert o is None and tr["why"] == "LATE"


@pytest.mark.parametrize("seed", range(30))
def test_property_floor_any_subset_of_fills(seed):
    rnd = random.Random(900 + seed)
    c_ = c2(mode=rnd.choice(WW.MODES), add_qty="2", downside_usd="0.5", seed_downside_usd="1",
            maker_fee_per_share=rnd.choice(("0", "0.01")), pair_q=rnd.choice(("0.25", "0.5", "0.75")))
    fee = c_["maker_fee_per_share"]
    q, c, fl = inv()
    pend = []
    b = D(rnd.randint(20, 80)) / 100
    for step in range(90):
        b = min(D("0.95"), max(D("0.03"), b + D(rnd.randint(-5, 5)) / 100))
        t = D(step * 3 + 1)
        res_before = WW.reserved(q, c, pend)
        o, tr = prop(q, c, fl, bk(b), t, c_, pend)
        if o is not None:
            assert o["post_only"] is True and o["price"] <= WW.bid_of(o["side"], bk(b))
            new = pend + [(o["side"], o["qty"], o["price"], o["qty"] * fee)]
            hw = WW.high_water(fl)
            prot = hw is not None and hw > 0 and all(q[s] > 0 for s in (UP, DN))
            thr = WW.threshold(c_, hw) if prot else -c_["seed_downside_usd"]
            if o["kind"] == "COMPLETE":
                thr = min(thr, min(res_before.values()))
            for _ in range(40):
                sub = [(s, x * (D(rnd.randint(0, 100)) / 100), px) for s, x, px, f in new]
                sub = [(s, x, px, x * fee) for s, x, px in sub]
                assert min(_payoff_after(q, c, sub).values()) >= thr - D("1e-9")
            pend = new
        nxt = []
        for s, x, px, f in pend:
            part = x * D(rnd.choice((0, 25, 50, 100))) / 100
            if part > 0:
                q[s] += part; c[s] += part * (px + fee); fl.append((s, part, part * (px + fee)))
            if x - part > 0 and rnd.random() < 0.7:
                nxt.append((s, x - part, px, (x - part) * fee))
        pend = nxt


def test_pending_counted_once_and_matched_excluded():
    c_ = c2()
    q, c, fl = inv((UP, 1, "0.40"), (DN, 1, "0.50"))
    pc, n, un = WW.projected(q, c, [], bk("0.40"), D(10), c_)
    assert un == 0 and n == 1 and pc == D("0.90")       # matched shares need no completion
    pc2, n2, un2 = WW.projected(q, c, [(UP, D(1), D("0.40"), Z)], bk("0.40"), D(10), c_)
    assert un2 == 1 and n2 == 2
    assert pc2 == D("1.30") + WW.c_target(DN, bk("0.40"), D(10), c_)


def test_flag_off_and_phased1_identity():
    rnd = random.Random(11)
    base, p1 = cfg(), cfg(phased=1)
    p1x = dict(p1, pair_q=D("0.25"), pair_margin_early=D("0.3"), max_imbalance_shares=D("0.5"))
    basex = dict(base, pair_q=D("0.75"), pair_margin_early=D("0.3"))
    for _ in range(300):
        q, c, fl = inv(*[(rnd.choice((UP, DN)), rnd.randint(0, 5), "0.%02d" % rnd.randint(5, 90))
                         for _ in range(rnd.randint(0, 3))])
        book, t = bk("0.%02d" % rnd.randint(5, 90)), D(rnd.randint(0, 299))
        assert prop(q, c, fl, book, t, base) == prop(q, c, fl, book, t, basex)
        assert prop(q, c, fl, book, t, p1) == prop(q, c, fl, book, t, p1x)


# ---------------------------------------------------------------- owner option B fix: scripted sequence regressions
def _demo():
    import importlib.util, pathlib
    p = pathlib.Path(__file__).resolve().parents[1] / "analysis/l5/btc5m/divergence/tools/pair_fix_demo.py"
    spec = importlib.util.spec_from_file_location("pair_fix_demo", p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def test_owner_sequence_step3_floor_improving_complete_sized_to_imbalance():
    d, steps = _demo().sequence()
    first = steps["3"][0]
    assert first[0] == "FILL" and first[2]["kind"] == "COMPLETE" and first[2]["side"] == DN
    assert first[2]["qty"] == D("0.20") and first[2]["price"] == D("0.20")       # sized to the 0.2 imbalance
    assert first[1]["floor"] == D("0.04") and first[1]["unmatched"] == 0


def test_owner_sequence_lock_reinvest_complete_again_and_caps():
    d, steps = _demo().sequence()
    kinds3 = [x[2]["kind"] for x in steps["3"] if x[0] == "FILL"]
    assert kinds3[:2] == ["COMPLETE", "EXTEND"]                                 # locked profit reinvested
    f4 = [x for x in steps["4"] if x[0] == "FILL"]
    assert f4 and f4[0][2]["kind"] == "COMPLETE" and f4[0][2]["side"] == UP     # completes again
    assert f4[-1][2]["kind"] == "COMPLETE" and f4[-1][1]["unmatched"] == 0
    # step 5: inventory already balanced; an extra DOWN lot has no achievable UP complement -> no buy, no loss
    assert all(x[0] != "FILL" for x in steps["5"])
    assert d.rows[-1]["floor"] > D("0.07")
    for r in d.rows[2:]:                                                         # every cap respected
        assert r["cost"] <= D("2.00") and r["floor"] >= D("-0.50") and r["unmatched_usd"] <= D("0.40")
        assert r["floor"] > 0                                                    # never below the lock
    assert d.c[UP] <= D("1.20") and d.c[DN] <= D("1.20")


def test_owner_cycle_trace_caps_bind_and_floor_stays_positive():
    d, steps = _demo().owner_cycle()
    assert any(x[0] == "CAP" and x[1] == "SIDE_1.20" for x in steps["UP 0.65"])
    assert d.c[UP] <= D("1.20") and d.c[DN] <= D("1.20") and d.c[UP] + d.c[DN] <= D("2.00")
    assert min(r["floor"] for r in d.rows[1:]) > 0


def test_no_reversal_never_forces_a_loss_making_pair_residual_in_net():
    demo = _demo()
    d, steps = demo.no_reversal()
    assert not any(r["side"] == DN for r in d.rows)                              # no loss-making completion
    m = demo.metrics(d.q, d.c)
    assert m["pnl_dn"] == D("-0.50") and m["pnl_up"] == D("0.50")               # residual loss stays in the net
    late = steps["0.10"]
    assert late and late[0][0] == "REST" and late[0][2]["price"] + D("0.50") <= 1


def test_late_completion_pair_mode_never_loss_making_but_phased1_unchanged():
    q, c, fl = inv((UP, 1, "0.50"))
    book = {"bid": "0.10", "ask": "0.12"}                                         # DOWN bid 0.88
    o, tr = prop(q, c, fl, book, D(240), c2())
    assert o is None or o["price"] + D("0.50") <= 1 - WW.pair_margin(D(240), c2())
    o1, _ = prop(q, c, fl, book, D(240), cfg(phased=1, mode="FLOOR0"))          # phased=1 logic untouched
    assert o1 is not None and o1["kind"] == "COMPLETE"


def test_late_completion_profitable_light_side_completed():
    q, c, fl = inv((UP, 1, "0.50"), (DN, "0.6", "0.30"))
    o, tr = prop(q, c, fl, {"bid": "0.60", "ask": "0.62"}, D(240), c2())       # DOWN bid 0.38: 0.50+0.38 < 0.98
    assert o is not None and o["kind"] == "COMPLETE" and o["side"] == DN and o["qty"] == D("0.40")


def test_completion_needs_no_c_target_and_ignores_sunk_pair_cost():
    c_ = c2()
    q, c, fl = inv((UP, "1.2", "0.60"), (DN, 1, "0.40"))
    book = {"bid": "0.88", "ask": "0.90"}                                        # DOWN bid 0.10
    t = D(180)
    assert WW.c_target(UP, book, t, c_) is None and WW.c_target(DN, book, t, c_) is None
    assert not WW.pair_admits(q, c, [], book, t, c_)
    o, tr = prop(q, c, fl, book, t, c_)
    assert o is not None and o["kind"] == "COMPLETE" and o["side"] == DN and o["qty"] == D("0.20")
    assert o["price"] == D("0.10") and o["phase"] == "MIDDLE"


def test_accumulation_continues_after_profit_lock_within_threshold():
    c_ = c2()
    q, c, fl = inv((UP, "1.2", "0.60"), (DN, 1, "0.40"), (DN, "0.2", "0.20"))  # floor +0.04 locked
    o, tr = prop(q, c, fl, {"bid": "0.78", "ask": "0.80"}, D(60), c_)
    assert o is not None and o["kind"] in ("EXTEND", "COMPLEMENT", "ACQUIRE")
    after = WW.reserved(q, c, [(o["side"], o["qty"], o["price"], Z)])
    hw = WW.high_water(fl)
    assert min(after.values()) >= WW.threshold(c_, hw) - D("1e-9")             # never below the PCT threshold


def test_unprofitable_completion_rests_below_the_bid():
    c_ = c2()
    q, c, fl = inv((UP, 1, "0.60"))
    o, tr = prop(q, c, fl, {"bid": "0.30", "ask": "0.32"}, D(60), c_)            # DOWN bid 0.68: 0.60+0.68 > 1
    assert o is None or o["kind"] != "COMPLETE" or o["price"] + D("0.60") <= 1 - WW.pair_margin(D(60), c_)
