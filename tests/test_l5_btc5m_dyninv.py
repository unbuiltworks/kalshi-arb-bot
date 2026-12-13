"""Dynamic-inventory mode (L5_BTC5M_DYNAMIC_INVENTORY, default OFF) and the opening fast-move filter
(L5_BTC5M_OPEN_FASTMOVE_FILTER, default OFF). Offline and deterministic; simulated fills only, nothing here is
evidence about the real venue or about economics."""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_winwin_twosided as TS

Z = {"UP": D("0"), "DOWN": D("0")}
LIM = {"unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"), "side_usd": D("1.20"), "exposure_usd": D("2.00")}
BOOK = {"bid": D("0.49"), "ask": D("0.51")}
CFG = dict(WW.DEFAULTS)


def dcfg(**kw):
    c = DI.config({})
    c.update({k: (v if k in DI.ENUMS else D(str(v))) for k, v in kw.items()})
    return c


def brute(qty, cost, orders, levels=6):
    """independent check: every combination of fill fractions on a fine grid (incl. all vertices)."""
    worst_floor, worst_un, worst_side, worst_exp = None, ZERO_, ZERO_, ZERO_
    fr = [D(i) / (levels - 1) for i in range(levels)]
    for combo in itertools.product(fr, repeat=len(orders)):
        Q, C = dict(qty), dict(cost)
        for (s, q, px, fe), x in zip(orders, combo):
            Q[s] += q * x
            C[s] += q * x * px + fe * x
        tot = C["UP"] + C["DOWN"]
        fl = min(Q["UP"], Q["DOWN"]) - tot
        h, l_ = ("UP", "DOWN") if Q["UP"] >= Q["DOWN"] else ("DOWN", "UP")
        un = (Q[h] - Q[l_]) * C[h] / Q[h] if Q[h] > 0 else ZERO_
        worst_floor = fl if worst_floor is None or fl < worst_floor else worst_floor
        worst_un, worst_side = max(worst_un, un), max(worst_side, C["UP"], C["DOWN"])
        worst_exp = max(worst_exp, tot)
    return worst_floor, worst_un, worst_side, worst_exp


ZERO_ = D("0")


# ------------------------------------------------------------------ config
def test_default_off_and_params():
    assert not DI.on({}) and not DI.on({DI.ENV: "on"}) and DI.on({DI.ENV: "ON"})
    c = DI.config({})
    assert c["retention"] == "STRICT" and c["speculative"] == "OFF" and c["estimator"] == "mid"
    assert c["add_cutoff_s"] == D("285") and c["seed_max"] == D("0.86") and c["clip_max"] == D("0.15")
    for bad in ('{"retention": "LOOSE"}', '{"clip_min": 0.2, "clip_max": 0.1}', '{"nope": 1}',
                '{"estimator": "oracle"}', '{"speculative": true}', '[1]', '{"ev_margin": 9}'):
        assert DI.config({DI.PARAMS_ENV: bad}) == DI.INVALID, bad
    assert DI.config({DI.PARAMS_ENV: '{"retention": "SPLIT_BUDGET", "speculative": "ON"}'})["retention"] \
        == "SPLIT_BUDGET"


# ------------------------------------------------------------------ worst case
def test_worst_case_floor_holds_under_all_partial_fills_of_multiple_resting_orders():
    qty, cost = {"UP": D("0.6"), "DOWN": D("0.4")}, {"UP": D("0.27"), "DOWN": D("0.20")}
    cands = [("UP", D("0.10"), D("0.45"), ZERO_), ("DOWN", D("0.15"), D("0.50"), ZERO_),
             ("DOWN", D("0.12"), D("0.48"), ZERO_), ("UP", D("0.30"), D("0.60"), ZERO_)]
    checked = 0
    for n in (1, 2, 3):
        for orders in itertools.combinations(cands, n):
            ok = DI.set_ok(qty, cost, list(orders), [], dcfg(), LIM)
            fl, un, sd, ex = brute(qty, cost, list(orders))
            if ok["ok"]:
                checked += 1
                assert fl >= -D("0.50") and un <= D("0.40") and sd <= D("1.20") and ex <= D("2.00")
            else:   # a refusal is always backed by a real breach somewhere in the fill box
                assert fl < -D("0.50") or un > D("0.40") or sd > D("1.20") or ex > D("2.00") \
                    or "RETENTION" in ok["breach"]
    assert checked >= 3


def test_unmatched_checked_separately_from_window_loss():
    # one leg 0.9 @ 0.49 alone: floor -0.441 is inside window loss 0.50, unmatched 0.441 > 0.40
    r = DI.risk(dict(Z), dict(Z), [("UP", D("0.9"), D("0.49"), ZERO_)], LIM)
    assert r["breach"] == ["UNMATCHED"]


@pytest.mark.parametrize("bid", ["0.20", "0.35", "0.49", "0.62", "0.78"])
@pytest.mark.parametrize("inv", [((0, 0), (0, 0)), (("0.6", "0.62"), ("0.27", "0.21")),
                                 (("0.8", "0.2"), ("0.40", "0.06")), (("0.2", "0.7"), ("0.05", "0.31"))])
@pytest.mark.parametrize("spec", ["OFF", "ON"])
def test_proposals_never_exceed_unmatched_or_exposure_caps(bid, inv, spec):
    qty = {"UP": D(str(inv[0][0])), "DOWN": D(str(inv[0][1]))}
    cost = {"UP": D(str(inv[1][0])), "DOWN": D(str(inv[1][1]))}
    book = {"bid": D(bid), "ask": D(bid) + D("0.02")}
    pend = [("DOWN", D("0.05"), D(1) - book["ask"] - D("0.02"), ZERO_)] if qty["UP"] > 0 else []
    out, tr = DI.propose(qty=qty, cost=cost, pending=pend, fills=[], book=book, t_in_window_s=100, cfg=CFG,
                         dcfg=dcfg(speculative=spec, ev_margin="0"), limits=LIM, cap_usd=D("2.00"),
                         prob_fn=lambda s, b: D("0.99"))
    allo = pend + [(o["side"], o["qty"], o["price"], ZERO_) for o in out]
    fl, un, sd, ex = brute(qty, cost, allo, levels=5)
    assert fl >= -D("0.50") and un <= D("0.40") and sd <= D("1.20") and ex <= D("2.00")
    for o in out:
        assert o["post_only"] is True and o["price"] < DI.ask_of(o["side"], book)     # never crosses
        assert o["price"] == WW.bid_of(o["side"], book)                                # at the current bid


# ------------------------------------------------------------------ admission classes
def test_ev_negative_speculative_buy_refused_even_with_capacity():
    qty, cost = {"UP": D("0.3"), "DOWN": D("0.3")}, {"UP": D("0.13"), "DOWN": D("0.13")}
    kw = dict(qty=qty, cost=cost, pending=[], fills=[], side="UP", price=D("0.49"), q=D("0.05"), book=BOOK,
              fee=ZERO_, limits=LIM)
    v = DI.admit(dcfg=dcfg(speculative="ON", adverse_haircut="0.05"), **kw)
    assert v["class"] == "SPECULATIVE" and "EV" in v["why"] and not v["ok"]
    assert v["why"] == ["EV"]                          # capacity, retention and caps all had room
    assert D(v["risk"]["room"]["window_loss"]) > 0 and D(v["risk"]["room"]["unmatched"]) > 0
    v = DI.admit(dcfg=dcfg(speculative="OFF", adverse_haircut="0"), **kw)
    assert "SPECULATIVE_OFF" in v["why"]
    v = DI.admit(dcfg=dcfg(speculative="ON", adverse_haircut="0", ev_margin="0"),
                 prob_fn=lambda s, b: D("0.60"), **kw)
    assert v["ok"] and v["class"] == "SPECULATIVE"


def test_risk_reducing_buy_admitted_on_payoff_alone():
    qty, cost = {"UP": D("0.6"), "DOWN": D("0.3")}, {"UP": D("0.27"), "DOWN": D("0.14")}
    v = DI.admit(qty=qty, cost=cost, pending=[], fills=[], side="DOWN", price=D("0.49"), q=D("0.15"),
                 book=BOOK, fee=ZERO_, limits=LIM, dcfg=dcfg(adverse_haircut="0.5"))
    assert v["class"] == "RISK_REDUCING" and v["ok"], v["why"]
    assert D(v["edge_per_share"]) < 0                   # no directional EV needed
    assert min(map(D, v["payoff_after"].values())) > min(map(D, v["payoff_before"].values()))


def test_either_side_accumulation():
    qty, cost = {"UP": D("0.6"), "DOWN": D("0.6")}, {"UP": D("0.27"), "DOWN": D("0.27")}
    for fav in ("UP", "DOWN"):
        out, tr = DI.propose(qty=qty, cost=cost, pending=[], fills=[], book=BOOK, t_in_window_s=150, cfg=CFG,
                             dcfg=dcfg(speculative="ON"), limits=LIM,
                             prob_fn=lambda s, b, fav=fav: D("0.70") if s == fav else D("0.30"))
        assert [o["side"] for o in out] == [fav] and out[0]["kind"] == "ACCUM_DYN"
        assert D("0.05") <= out[0]["qty"] <= D("0.15")
    # heavy side too (pair-first would only average down below its own average)
    qty2 = {"UP": D("0.8"), "DOWN": D("0.6")}
    cost2 = {"UP": D("0.30"), "DOWN": D("0.27")}
    out, _ = DI.propose(qty=qty2, cost=cost2, pending=[], fills=[], book=BOOK, t_in_window_s=250, cfg=CFG,
                        dcfg=dcfg(speculative="ON"), limits=LIM,
                        prob_fn=lambda s, b: D("0.70") if s == "UP" else D("0.20"))
    ups = [o for o in out if o["side"] == "UP"]
    assert ups and ups[0]["price"] > cost2["UP"] / qty2["UP"] and ups[0]["class"] == "SPECULATIVE"


def test_seed_bisection_and_cutoff():
    out, tr = DI.propose(qty=dict(Z), cost=dict(Z), pending=[], fills=[], book=BOOK, t_in_window_s=1, cfg=CFG,
                         dcfg=dcfg(), limits=LIM)
    assert [o["side"] for o in out] == ["UP", "DOWN"] and out[0]["qty"] == D("0.81")   # 0.40 / 0.49
    assert all(o["class"] == "RISK_REDUCING_SET" for o in out)
    out, tr = DI.propose(qty=dict(Z), cost=dict(Z), pending=[], fills=[], book=BOOK, t_in_window_s=285, cfg=CFG,
                         dcfg=dcfg(), limits=LIM)
    assert out == [] and tr["why"] == "ADD_CUTOFF"
    out, _ = DI.propose(qty={"UP": D("0.6"), "DOWN": D("0.3")}, cost={"UP": D("0.27"), "DOWN": D("0.14")},
                        pending=[], fills=[], book=BOOK, t_in_window_s=280, cfg=CFG, dcfg=dcfg(), limits=LIM)
    assert out and out[0]["side"] == "DOWN"            # adds allowed past 210 s, up to the cutoff


def test_admit_refuses_a_crossing_price():
    v = DI.admit(qty=dict(Z), cost=dict(Z), pending=[], fills=[], side="UP", price=D("0.51"), q=D("0.05"),
                 book=BOOK, fee=ZERO_, limits=LIM, dcfg=dcfg(speculative="ON"), prob_fn=lambda s, b: D("0.9"))
    assert "WOULD_CROSS" in v["why"]


# ------------------------------------------------------------------ retention
def test_retention_modes(monkeypatch):
    monkeypatch.setattr(WW, "high_water", lambda fills: D("0.10"))
    qty, cost = {"UP": D("0.5"), "DOWN": D("0.6")}, {"UP": D("0.20"), "DOWN": D("0.24")}
    # payoffs: UP 0.5-0.44=0.06, DOWN 0.16; floor 0.06; protected = min(0.05, 0.06) = 0.05
    heavy = [("DOWN", D("0.10"), D("0.50"), ZERO_)]       # lowers UP: 0.06-0.05 = 0.01 < 0.05
    def r(mode, orders, budget="0.10"):
        return DI.retention(qty, cost, orders, ["x"], dcfg(retention=mode, inventory_risk_budget=budget), LIM)
    assert r("STRICT", heavy)["ok"] is False
    assert r("EXEMPT_MIN_RAISING", heavy)["ok"] is False              # does not raise the minimum
    sp = r("SPLIT_BUDGET", heavy)
    assert sp["ok"] is True and D(sp["inventory_risk_used"]) == D("0.04")
    assert r("SPLIT_BUDGET", heavy, budget="0.03")["ok"] is False      # beyond the separate budget
    # a min-raising buy: UP 0.10 @ 0.45 -> payoffs 0.115 / 0.115 (min 0.06 -> 0.115). It is exempt under
    # EXEMPT_MIN_RAISING; note STRICT already admits it, because a buy that raises the minimum can never take
    # the reserved floor below min(threshold, filled floor) on its own (finding, see the commit message)
    up = [("UP", D("0.10"), D("0.45"), ZERO_)]
    ex = r("EXEMPT_MIN_RAISING", up)
    assert ex["ok"] is True and ex["exempt"] == [0]
    assert r("STRICT", up)["ok"] is True
    # the exemption never covers a buy that overshoots and lowers the minimum
    over = [("UP", D("0.30"), D("0.45"), ZERO_)]                       # payoffs 0.225 / 0.025: min falls
    assert r("EXEMPT_MIN_RAISING", over)["exempt"] == [] and r("EXEMPT_MIN_RAISING", over)["ok"] is False
    # min-raising + heavy together: the heavy add is still counted (refused), the min-raising one exempt
    both = r("EXEMPT_MIN_RAISING", up + heavy)
    assert both["exempt"] == [0]
    # unprotected (no profitable pair): retention never binds
    monkeypatch.setattr(WW, "high_water", lambda fills: None)
    assert r("STRICT", heavy)["ok"] is True


def test_split_budget_capped_so_hard_limits_bind(monkeypatch):
    monkeypatch.setattr(WW, "high_water", lambda fills: D("0.10"))
    qty, cost = {"UP": D("0.5"), "DOWN": D("0.6")}, {"UP": D("0.20"), "DOWN": D("0.24")}
    v = DI.set_ok(qty, cost, [("DOWN", D("1.5"), D("0.50"), ZERO_)], ["x"],
                  dcfg(retention="SPLIT_BUDGET", inventory_risk_budget="0.5"), LIM)
    assert not v["ok"] and "WINDOW_LOSS" in v["breach"]


# ------------------------------------------------------------------ executor: flag off is byte-identical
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
def test_flags_off_byte_identical_to_base(tmp_path, monkeypatch, name, flag):
    for env in ("L5_BTC5M_DYNAMIC_INVENTORY", "L5_BTC5M_OPEN_FASTMOVE_FILTER"):
        if flag is None:
            monkeypatch.delenv(env, raising=False)
        else:
            monkeypatch.setenv(env, flag)
    path, px = TS.BOOKS[name]
    sim, rep, r = TS.run(tmp_path, monkeypatch, path, px, TS.TWO)
    assert fingerprint(sim, rep, r) == GOLDEN[name]
    for st in sim.steps():
        assert "winwin_dyn" not in st


# ------------------------------------------------------------------ executor: real transport calls
def instrument(sim, *, partial_first=False, cancel_lag=0):
    """log every transport call in order; optionally fill the first order partially, and make every cancel
    UNCERTAIN (the order keeps reading OPEN for `cancel_lag` reads after the cancel)."""
    v, log = sim.venue, []
    sub, can, rd, fill = v.submit, v.cancel, v.order, v.fill      # bound to the original class
    state = {"partial": partial_first}

    def submit(intent):
        r = sub(intent)
        log.append(("submit", r["order_id"], intent["side"], str(intent["price"]), str(intent["qty"]),
                    intent.get("post_only")))
        return r

    def cancel(oid, slug=None):
        log.append(("cancel", oid))
        if cancel_lag:
            v.lag[oid] = cancel_lag
        return can(oid, slug)

    def order(oid):
        row = rd(oid)
        log.append(("read", oid, row["state"]))
        return row

    def fill_(oid, qty=None):
        if state["partial"] and qty is None:
            state["partial"] = False
            q = D(str(v.by_oid[oid]["qty"])) / 2
            log.append(("fill", oid, str(q)))
            return fill(oid, q)
        if oid in v.full:
            return None
        log.append(("fill", oid, "FULL"))
        return fill(oid, qty)

    v.__class__ = type("Instrumented", (v.__class__,), {
        "submit": lambda self, intent: submit(intent),
        "cancel": lambda self, oid, market_slug=None: cancel(oid, market_slug),
        "order": lambda self, oid: order(oid),
        "fill": lambda self, oid, qty=None: fill_(oid, qty)})
    return log


TERMINAL = ("ORDER_STATE_CANCELED", "ORDER_STATE_FILLED")


def assert_cancel_confirmed_before_replace(log):
    side = {e[1]: e[2] for e in log if e[0] == "submit"}
    pending = {}                                      # side -> oid cancelled, not yet read terminal
    for e in log:
        if e[0] == "cancel":
            pending[side[e[1]]] = e[1]
        elif e[0] == "read" and e[2] in TERMINAL:
            for s, oid in list(pending.items()):
                if oid == e[1]:
                    del pending[s]
        elif e[0] == "submit":
            assert e[2] not in pending, ("replace before cancel confirmed", e, pending)


def run_on(tmp_path, mp, path, settle="1", extra=None, **inst):
    mp.setenv("L5_BTC5M_DYNAMIC_INVENTORY", "ON")
    for k, v in (extra or {}).items():
        mp.setenv(k, v)
    sim = F.Sim(tmp_path, mp, path, settle_px=settle, extra_env={
        "L5_BTC5M_WINWIN_SEED_PARAMS": TS.TWO, "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20"})
    log = instrument(sim, **inst)
    rep = sim.session.run()
    return sim, rep, log


def test_integration_submits_reprices_and_replenishes(tmp_path, monkeypatch):
    sim, rep, log = run_on(tmp_path, monkeypatch, F.oscillating, partial_first=True,
                           extra={"L5_BTC5M_DYNAMIC_INVENTORY_PARAMS": json.dumps(
                               {"speculative": "ON", "adverse_haircut": 0, "ev_margin": 0})})
    subs = [e for e in log if e[0] == "submit"]
    assert all(e[5] is True for e in subs)                                    # post-only only
    assert {subs[0][2], subs[1][2]} == {"UP", "DOWN"}                         # two-sided seed
    assert D(subs[0][4]) > D("0.5")                                           # bisected seed
    assert any(e[0] == "fill" and e[2] != "FULL" for e in log)               # a partial fill happened
    cancels = [e for e in log if e[0] == "cancel"]
    assert cancels                                                            # repricing withdraws by id
    first_fill = next(i for i, e in enumerate(log) if e[0] == "fill")
    after = [e for e in log[first_fill:] if e[0] == "submit"]
    assert len(after) >= 3                                                    # replenished after fills
    assert len({e[3] for e in after}) >= 2                                    # at moving prices
    assert {e[2] for e in after} == {"UP", "DOWN"}                            # either side added
    assert_cancel_confirmed_before_replace(log)
    inv = sim.ex.inventory(F.M0)
    up, dn = D(str(inv["UP"]["qty"])), D(str(inv["DOWN"]["qty"]))
    cu, cd = D(str(inv["UP"]["cost"])), D(str(inv["DOWN"]["cost"]))
    assert cu + cd - min(up, dn) <= D("0.50") and max(cu, cd) <= D("1.20") and cu + cd <= D("2.00")
    classes = {c for st in sim.steps() for c in
               [v.get("class") for v in ((st.get("winwin_dyn") or {}).get("admission") or {}).values()
                if isinstance(v, dict)]}
    assert classes and classes <= {"RISK_REDUCING", "SPECULATIVE"}            # every decision classed


def test_uncertain_cancels_stay_reserved(tmp_path, monkeypatch):
    sim, rep, log = run_on(tmp_path, monkeypatch, F.oscillating, cancel_lag=3)
    assert any(e[0] == "cancel" for e in log)
    # a cancelled order kept reading OPEN for a while; nothing was placed on that side meanwhile
    assert any(e[0] == "read" and e[2] not in TERMINAL and any(
        c[0] == "cancel" and c[1] == e[1] for c in log[:i]) for i, e in enumerate(log))
    assert_cancel_confirmed_before_replace(log)


def test_flag_off_places_nothing_through_the_dynamic_path(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(DI, "propose", lambda **kw: calls.append(1) or ([], {}))
    monkeypatch.delenv("L5_BTC5M_DYNAMIC_INVENTORY", raising=False)
    TS.run(tmp_path, monkeypatch, F.oscillating, "1", TS.TWO)
    assert calls == []


def test_flag_on_without_dynamic_proposals_sends_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(DI, "propose", lambda **kw: ([], {"why": "STUB"}))
    sim, rep, log = run_on(tmp_path, monkeypatch, F.oscillating)
    assert [e for e in log if e[0] == "submit"] == []


def test_invalid_params_fail_closed(tmp_path, monkeypatch):
    sim, rep, log = run_on(tmp_path, monkeypatch, F.oscillating,
                           extra={"L5_BTC5M_DYNAMIC_INVENTORY_PARAMS": '{"retention": "NONE"}'})
    assert [e for e in log if e[0] == "submit"] == []


# ------------------------------------------------------------------ opening fast-move filter
def fast_then_calm(t):
    """UP mid jumps 0.10 two seconds into the window, then sits still."""
    mid = D("0.40") if t < 2 else D("0.50")
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


@pytest.mark.parametrize("dynamic", [False, True])
def test_fastmove_skip_blocks_transport_then_seeds_when_calm(tmp_path, monkeypatch, dynamic):
    monkeypatch.setenv("L5_BTC5M_OPEN_FASTMOVE_FILTER", "ON")
    if dynamic:
        monkeypatch.setenv("L5_BTC5M_DYNAMIC_INVENTORY", "ON")
    sim = F.Sim(tmp_path, monkeypatch, fast_then_calm, settle_px="1", extra_env={
        "L5_BTC5M_WINWIN_SEED_PARAMS": TS.TWO, "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20"})
    log = instrument(sim)
    sim.session.run()
    steps = sim.steps()
    skips = [i for i, s in enumerate(steps) if (s.get("winwin_dyn") or {}).get("why") == "OPEN_FASTMOVE_SKIP"]
    assert skips, [(s.get("winwin_dyn") or {}).get("open_fastmove") for s in steps[:6]]
    for i in skips:
        fm = steps[i]["winwin_dyn"]["open_fastmove"]
        assert fm["why"] == "FAST_MOVE" and D(fm["move"]) > D("0.08")
        assert "OPEN_FASTMOVE_SKIP" in json.dumps(steps[i].get("refused"), default=str)
    subs = [e for e in log if e[0] == "submit"]
    assert subs, "the seed is placed once the move subsides"
    first_sub_step = next(i for i, s in enumerate(steps) if s.get("placed"))
    assert first_sub_step > max(skips)
    assert steps[first_sub_step]["winwin_dyn"]["open_fastmove"]["why"] == "OK"


def test_fastmove_threshold_and_lookback_from_params(tmp_path, monkeypatch):
    monkeypatch.setenv("L5_BTC5M_OPEN_FASTMOVE_FILTER", "ON")
    monkeypatch.setenv("L5_BTC5M_OPEN_FASTMOVE_PARAMS", json.dumps({"threshold": 0.2, "lookback_s": 15}))
    sim = F.Sim(tmp_path, monkeypatch, fast_then_calm, settle_px="1", extra_env={
        "L5_BTC5M_WINWIN_SEED_PARAMS": TS.TWO, "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20"})
    sim.session.run()
    assert not any((s.get("winwin_dyn") or {}).get("why") == "OPEN_FASTMOVE_SKIP" for s in sim.steps())
    assert F.ww_orders(sim)


# ------------------------------------------------------------------ shadow replay harness
def test_shadow_replay_harness(tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import l5_btc5m_dyninv_shadow as SH
    SH._ctx.update(tmp=tmp_path, mp=monkeypatch)
    win = os.environ.get("L5_DYNINV_SHADOW_WINDOW")
    flags = json.loads(os.environ.get("L5_DYNINV_SHADOW_FLAGS") or '{"dynamic": true, "fastmove": false}')
    if win:
        rows = SH.load_window(win)
    else:
        rows = [{"t": float(t), **{k: D(str(v)) for k, v in F.oscillating(t).items() if k != "age_s"}}
                for t in range(-40, 330)]
    out = SH.replay(rows, dynamic=flags.get("dynamic"), fastmove=flags.get("fastmove"),
                    settle=flags.get("settle", "1"))
    if os.environ.get("L5_DYNINV_SHADOW_OUT"):
        Path(os.environ["L5_DYNINV_SHADOW_OUT"]).write_text(json.dumps(out))
    assert out["label"] == "HISTORICAL_REPLAY_SIMULATED_FILLS"
    if not win:
        assert out["would_submit"] and all(o["post_only"] is True for o in out["would_submit"])
