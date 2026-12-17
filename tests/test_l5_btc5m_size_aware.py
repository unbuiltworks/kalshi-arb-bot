"""SIZE-AWARE controller (L5_BTC5M_OPEN_QTY, L5_BTC5M_SIZE_AWARE_LOTS, L5_BTC5M_SIZE_ALL_LIMITS,
L5_BTC5M_OPEN_TAKER_MAX_LOSS_PER_CONTRACT; every one default unset = nothing changes). Offline.

Pure rule tests at opening sizes 0.5 / 1 / 2 / 5 / 10 per side. Sizes above what the production limits
admit use TEST-ONLY limit fixtures that are explicitly larger (`scaled_limits`, patched into the module for
that test alone); the same sizes under the PRODUCTION limits are shown to clip or refuse. Nothing here
changes a limit, a ceiling or a permission, and nothing is venue evidence."""
from __future__ import annotations

import functools
import json
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_execution as X
from src import l5_btc5m_taker_open as TO
from src import l5_btc5m_winwin_seed as WW
from src import l5_shared_reservation as RESV
from tests import test_l5_btc5m_size_ab_integration as SI
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_ww_open_taker as T

UP, DOWN = "UP", "DOWN"
Z = {UP: D("0"), DOWN: D("0")}
SIZES = ["0.5", "1", "2", "5", "10"]
PROD = dict(WW.TWO_SIDED_LIMITS)
ENVS = (WW.OPEN_QTY_ENV, WW.SIZE_LOTS_ENV, WW.SIZE_ALL_LIMITS_ENV, WW.SIZE_ENV, WW.SIZE_QTYS_ENV,
        WW.SIZE_S1_LIMITS_ENV, WW.CHEAP_LADDER_ENV, WW.LOT_COMPLEMENT_ENV, TO.PER_CONTRACT_LOSS_ENV)


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)
    WW.set_size_arm(None)
    yield
    WW.set_size_arm(None)


def cfg(q="0.5"):
    """the lane's two-sided PAIR params; max_imbalance_shares is explicit configuration (default 2)."""
    return WW.config({WW.PARAMS_ENV: json.dumps({
        "phased": 2, "two_sided_open": True, "max_imbalance_shares": str(max(D("2"), D(q)))})})


def scaled_limits(q):
    """TEST-ONLY limits, explicitly larger: the production numbers times q / 0.5. Not a proposal."""
    k = D(q) / D("0.5")
    return {n: v * k for n, v in PROD.items()}


def book(up_bid):
    return {"bid": str(up_bid), "ask": str(D(str(up_bid)) + D("0.02"))}


def pset(qty, cost, *, q, lim, own=(), fills=(), up_bid="0.64", t=10):
    return WW.propose_set(qty=dict(qty), cost=dict(cost), pending=[], fills=list(fills), book=book(up_bid),
                          t_in_window_s=t, cfg=cfg(q), cap_usd=lim["exposure_usd"], limits=lim, own=list(own))


# ------------------------------------------------------------------ switches
def test_switches_parse_fail_closed():
    assert WW.open_qty({}) is None and not WW.size_aware({})
    for ok in ("0.01", "0.5", "1", "2.00", "10", "20"):
        assert WW.open_qty({WW.OPEN_QTY_ENV: ok}) == D(ok)
    for bad in ("0", "-1", "20.01", "0.005", "0.555", "x", "NaN", "1e2", "inf"):
        assert WW.open_qty({WW.OPEN_QTY_ENV: bad}) == WW.INVALID, bad
    #: historical A/B wins: with SIZE_ALTERNATE=ON the new switch is not read at all
    assert WW.open_qty({WW.OPEN_QTY_ENV: "2", WW.SIZE_ENV: "ON"}) is None
    assert WW.size_lots({}) is None
    assert WW.size_lots({WW.SIZE_LOTS_ENV: "ON"}) == WW.SIZE_LOTS_DEFAULT
    assert WW.size_lots({WW.SIZE_LOTS_ENV: '{"rung_frac":"0.5"}'})["rung_frac"] == D("0.5")
    for bad in ("on", "1", "[]", '{"x":1}', '{"rung_frac":"3"}', '{"rung_frac":"0.05","min_rung_frac":"0.1"}',
                '{"accum_frac":true}'):
        assert WW.size_lots({WW.SIZE_LOTS_ENV: bad}) == WW.INVALID, bad
    assert TO.per_contract_loss({}) is None
    assert TO.per_contract_loss({TO.PER_CONTRACT_LOSS_ENV: "0.16"}) == D("0.16")
    for bad in ("0", "0.21", "0.123", "x", "-0.05"):
        assert TO.per_contract_loss({TO.PER_CONTRACT_LOSS_ENV: bad}) == TO.INVALID, bad


def test_unset_helpers_are_the_old_constants(monkeypatch):
    c = cfg()
    assert WW.open_threshold(c) == c["add_qty"] == D("0.5") and WW.accum_lot(c) == D("0.5")
    cl = WW.cheap_ladder_config({WW.CHEAP_LADDER_ENV: "ON"})
    assert WW.ladder_rung_qtys(cl, c) == (D("0.12"), D("0.05"))
    assert WW.replenish_clip(D("0.05"), D("0.5"), c) == (D("0.05"), D("0.5"))
    #: the old rule, both clauses: one opening lot, or any balanced non-zero inventory
    assert WW.opening_established({UP: D("0.5"), DOWN: D("0.7")}, c)
    assert WW.opening_established({UP: D("0.2"), DOWN: D("0.2")}, c)
    assert not WW.opening_established({UP: D("0.2"), DOWN: D("0.4")}, c)
    #: lots ON at the default 0.5 opening reproduces today's quantities exactly
    monkeypatch.setenv(WW.SIZE_LOTS_ENV, "ON")
    assert WW.accum_lot(c) == D("0.5") and WW.ladder_rung_qtys(cl, c) == (D("0.12"), D("0.05"))
    assert WW.replenish_clip(D("0.05"), D("0.5"), c) == (D("0.05"), D("0.5"))


def test_invalid_open_qty_opens_nothing_when_flat(monkeypatch):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, "ten")
    out, tr = pset(Z, Z, q="0.5", lim=PROD)
    assert out == [] and tr["why"] == "OPEN_QTY_INVALID"
    #: held inventory is still managed (as if unset)
    out, tr = pset({UP: D("0.5"), DOWN: D("0")}, {UP: D("0.30"), DOWN: D("0")}, q="0.5", lim=PROD)
    assert [o["side"] for o in out] == [DOWN]


# ------------------------------------------------------------------ opening, every window, any size
@pytest.mark.parametrize("q", SIZES)
def test_opening_quotes_the_configured_quantity_under_explicit_test_limits(monkeypatch, q):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    lim = scaled_limits(q)
    monkeypatch.setattr(WW, "TWO_SIDED_LIMITS", lim)          # TEST-ONLY larger limits
    out, tr = pset(Z, Z, q=q, lim=lim)
    assert sorted((o["side"], o["qty"], o["kind"]) for o in out) == [
        (DOWN, D(q), "OPEN_2S"), (UP, D(q), "OPEN_2S")]
    assert tr["size_aware"]["intended_open_qty"] == str(D(q))
    assert tr["size_aware"]["admitted_open_qty"] == str(WW._q(D(q)))
    assert tr["subset_risk"]["ok"] and WW.open_threshold(cfg(q)) == D(q)
    #: no odd/even dependence: the window arm is never set and never read
    assert WW.SIZE_STATE["arm"] is None and WW.SIZE_STATE["open_qty"] is None


@pytest.mark.parametrize("q", SIZES)
def test_production_limits_clip_or_refuse_and_never_move(monkeypatch, q):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    out, tr = pset(Z, Z, q=q, lim=PROD)
    assert WW.TWO_SIDED_LIMITS == PROD and WW.bound_limits() == PROD
    rk = WW.subset_risk(Z, Z, [(o["side"], o["qty"], o["price"], D("0")) for o in out], PROD)
    assert rk["ok"]
    for o in out:
        #: any single leg alone stays inside min(window loss, unmatched) = 0.40
        assert o["qty"] * o["price"] <= D("0.40") and o["qty"] <= D(q)
    if D(q) == D("0.5"):
        assert {o["qty"] for o in out} == {D("0.5")} and "clips" not in tr["size_aware"]
    else:
        assert all(o["qty"] < D(q) for o in out)
        bound = {b for c in tr["size_aware"]["clips"] for b in c["bound"]}
        assert bound & {"WINDOW_LOSS", "UNMATCHED", "PER_SIDE", "EXPOSURE", "CAP_ROOM"}
        #: the established threshold follows what the limits admitted, not the request
        if len(out) == 2:
            assert WW.open_threshold(cfg(q)) == max(o["qty"] for o in out)


# ------------------------------------------------------------------ partial fills, established threshold
@pytest.mark.parametrize("q", SIZES)
def test_equal_partial_fills_are_not_an_established_opening(monkeypatch, q):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    monkeypatch.setenv(WW.SIZE_LOTS_ENV, "ON")
    lim = scaled_limits(q)
    monkeypatch.setattr(WW, "TWO_SIDED_LIMITS", lim)
    Q, h = D(q), D(q) / 2
    out, _ = pset(Z, Z, q=q, lim=lim)
    px = {o["side"]: o["price"] for o in out}
    qty = {UP: h, DOWN: h}
    #: half of each leg filled. Booked with a fee that leaves NO locked profit (pair cost 1.00), so the
    #: profit-retention reserve has nothing to protect and the limits alone decide (the profitable case is
    #: test_profitable_partial_pair_keeps_the_retention_reserve below)
    cost = {s: h * px[s] + h * (D(1) - px[UP] - px[DOWN]) / 2 for s in px}
    fills = [(s, h, cost[s]) for s in (UP, DOWN)]
    own = [(s, Q - h, px[s]) for s in (UP, DOWN)]
    c = cfg(q)
    assert not WW.opening_established(qty, c)
    out, tr = pset(qty, cost, q=q, lim=lim, own=own, fills=fills)
    assert tr["initial_pair"] == "PENDING"
    #: the opening continues for exactly the remainder at the resting prices: the executor keeps both
    #: resting orders (same side, same price, remaining <= wanted), nothing is cancelled or enlarged
    assert sorted((o["side"], o["qty"], o["price"]) for o in out) == sorted(
        (s, Q - h, px[s]) for s in (UP, DOWN))
    assert {s: D(v) for s, v in tr["size_aware"]["open_remainder"].items()} == {UP: Q - h, DOWN: Q - h}
    #: nothing that waits for the opening starts early
    cl = WW.cheap_ladder_config({WW.CHEAP_LADDER_ENV: "ON"})
    kw = dict(want=out, qty=qty, own=own, book=book("0.64"), cfg=c, fee=D("0"),
              open_lots={UP: [], DOWN: []}, fits=lambda o: True)
    assert WW.cheap_ladder(cost=cost, t_in_window_s=10, slots=2, cl=cl, **kw)[1]["why"] == \
        "OPENING_NOT_ESTABLISHED"
    assert WW.lot_complement(ceiling=D("0.97"), **kw)[1]["why"] == "OPENING_NOT_ESTABLISHED"
    #: with the switch unset the same state IS established under the old rule (history reproduces)
    monkeypatch.delenv(WW.OPEN_QTY_ENV)
    assert WW.opening_established(qty, c)
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    #: the full quantity on both sides: established, and the accumulation lot is the opening quantity
    qty2 = {UP: Q, DOWN: Q}
    cost2 = {s: Q * px[s] for s in px}
    out, tr = pset(qty2, cost2, q=q, lim=lim, fills=fills + fills)
    assert tr["initial_pair"] == "ESTABLISHED" and tr["size_aware"]["accum_lot"] == str(WW._lot(D("1"), c))
    assert all(o["qty"] <= Q for o in out)


@pytest.mark.parametrize("q", SIZES)
def test_unequal_partial_fill_holds_the_heavy_side_and_completes_the_gap(monkeypatch, q):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    lim = scaled_limits(q)
    monkeypatch.setattr(WW, "TWO_SIDED_LIMITS", lim)
    Q, h = D(q), D(q) / 2
    out, _ = pset(Z, Z, q=q, lim=lim)
    px = {o["side"]: o["price"] for o in out}
    #: half of the UP leg filled; DOWN nothing (one-sided partial opening)
    qty, cost = {UP: h, DOWN: D("0")}, {UP: h * px[UP], DOWN: D("0")}
    out, tr = pset(qty, cost, q=q, lim=lim, own=[(UP, Q - h, px[UP]), (DOWN, Q, px[DOWN])],
                   fills=[(UP, h, cost[UP])])
    assert tr["initial_pair"] == "PENDING" and tr["refused"] == {UP: "INITIAL_PAIR_FIRST"}
    assert [(o["side"], o["qty"], o["kind"]) for o in out] == [(DOWN, h, "COMPLEMENT")]


@pytest.mark.parametrize("q", SIZES)
def test_profitable_partial_pair_keeps_the_retention_reserve(monkeypatch, q):
    """h / h held at a PROFITABLE pair cost (0.90): the remaining h a side would put the locked profit at
    risk (one leg alone), which the existing retention reserve refuses at every size. The size-aware rule
    does not override it: the held quantity becomes the opening and the post-pair machinery takes over."""
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    lim = scaled_limits(q)
    monkeypatch.setattr(WW, "TWO_SIDED_LIMITS", lim)
    Q, h = D(q), D(q) / 2
    out, _ = pset(Z, Z, q=q, lim=lim)
    px = {o["side"]: o["price"] for o in out}
    qty, cost = {UP: h, DOWN: h}, {UP: h * px[UP], DOWN: h * px[DOWN]}
    fills = [(UP, h, cost[UP]), (DOWN, h, cost[DOWN])]
    c = cfg(q)
    assert WW.open_threshold(c) == Q and not WW.opening_established(qty, c)
    out, tr = pset(qty, cost, q=q, lim=lim, fills=fills)
    assert out == [] and tr["initial_pair"] == "PENDING"
    assert {b for x in tr["size_aware"]["clips"] for b in x["bound"]} == {"RESERVE"}
    assert tr["size_aware"]["open_remainder"] == "NOT_ADMISSIBLE_OPENING_ACCEPTED_AT_HELD_QTY"
    assert WW.open_threshold(c) == h and WW.opening_established(qty, c)
    out, tr = pset(qty, cost, q=q, lim=lim, fills=fills)
    assert tr["initial_pair"] == "ESTABLISHED"
    #: a new flat window starts from the request again (the remembered quantity is per opening)
    out, tr = pset(Z, Z, q=q, lim=lim)
    assert {o["qty"] for o in out} == {Q} and WW.open_threshold(c) == Q


def test_balanced_partial_with_no_admissible_remainder_becomes_the_opening(monkeypatch):
    #: PRODUCTION limits, request 1.0: 0.5 / 0.5 is held and a further 0.5 a side does not fit the limits
    monkeypatch.setenv(WW.OPEN_QTY_ENV, "1")
    qty = {UP: D("0.5"), DOWN: D("0.5")}
    cost = {UP: D("0.45"), DOWN: D("0.045")}
    fills = [(UP, D("0.5"), D("0.45")), (DOWN, D("0.5"), D("0.045"))]
    assert WW.SIZE_STATE["open_target"] is None and not WW.opening_established(qty, cfg("1"))
    out, tr = pset(qty, cost, q="1", lim=PROD, fills=fills, up_bid="0.90")
    if not out:
        assert tr["size_aware"]["open_remainder"] == "NOT_ADMISSIBLE_OPENING_ACCEPTED_AT_HELD_QTY"
        assert WW.opening_established(qty, cfg("1")) and WW.open_threshold(cfg("1")) == D("0.5")
    else:
        assert WW.subset_risk(qty, cost, [(o["side"], o["qty"], o["price"], D("0")) for o in out], PROD)["ok"]
    assert WW.bound_limits() == PROD


# ------------------------------------------------------------------ a whole window, pure, any size
def _fits(qty, cost, fills, c, lim):
    def fits(orders):
        add = [(w["side"], w["qty"], w["price"], D("0")) for w in orders]
        if cost[UP] + cost[DOWN] + sum(q * p for _, q, p, _ in add) > lim["exposure_usd"]:
            return False
        return WW.subset_risk(qty, cost, add, lim)["ok"] and WW.set_reserve_ok(
            qty=qty, cost=cost, pending=add, fills=fills, cfg=c)
    return fits


def _open_lots(hist, qty):
    """FIFO pair ledger: the heavy side's lots left after its first min(qty) contracts are matched."""
    m = min(qty[UP], qty[DOWN])
    out = {UP: [], DOWN: []}
    for s in (UP, DOWN):
        left = m
        for q_, u_ in hist[s]:
            use = min(q_, left)
            left -= use
            if q_ - use > 0:
                out[s].append((q_ - use, u_))
    return out


def drive(q, path, *, lim, partial=False, ladder=True, slots=2, until=285, step=5):
    """The pure proposer (propose_set -> cheap ladder -> lot complement, as the executor chains them) over a
    scripted book. A resting maker bid fills when that side's ask reaches it (`partial`: an opening leg
    fills half on its first touch). Invariants are asserted on EVERY step. Returns the record."""
    c = cfg(q)
    cl = WW.cheap_ladder_config({WW.CHEAP_LADDER_ENV: "ON"}) if ladder else None
    qty, cost, fills, hist = dict(Z), dict(Z), [], {UP: [], DOWN: []}
    own, rec, touched = [], {"placed": [], "kinds": set(), "est_t": None, "peak": dict.fromkeys(
        ("exposure", "side", "loss", "unmatched", "live"), D("0")), "ladder": [], "lotc": []}, set()
    for t in range(0, until, step):
        b = path(t)
        bid, ask = D(str(b["bid"])), D(str(b["ask"]))
        keep = []
        for w in own:
            s_ask = ask if w["side"] == UP else D(1) - bid
            if s_ask <= w["price"]:
                key = (w["side"], w["price"])
                f = w["qty"]
                if partial and w.get("kind") == "OPEN_2S" and key not in touched and w["qty"] >= D("0.02"):
                    f = WW._q(w["qty"] / 2)
                    touched.add(key)
                qty[w["side"]] += f
                cost[w["side"]] += f * w["price"]
                fills.append((w["side"], f, f * w["price"]))
                hist[w["side"]].append((f, w["price"]))
                if w["qty"] - f > 0:
                    keep.append(dict(w, qty=w["qty"] - f))
            else:
                keep.append(w)
        own = keep
        rest = [(w["side"], w["qty"], w["price"]) for w in own]
        bk = {"bid": str(bid), "ask": str(ask)}
        want, tr = WW.propose_set(qty=dict(qty), cost=dict(cost), pending=[], fills=list(fills), book=bk,
                                  t_in_window_s=t, cfg=c, cap_usd=lim["exposure_usd"], limits=lim, own=rest)
        est = tr.get("initial_pair") == "ESTABLISHED"
        if est and rec["est_t"] is None:
            rec["est_t"] = t
        if cl is not None:
            fits = _fits(qty, cost, fills, c, lim)
            lots = _open_lots(hist, qty)
            want, ltr = WW.cheap_ladder(want=want, qty=qty, cost=cost, own=rest, book=bk, t_in_window_s=t,
                                        cfg=c, fee=D("0"), slots=slots, open_lots=lots, fits=fits, cl=cl)
            want, ctr = WW.lot_complement(want=want, qty=qty, own=rest, book=bk, cfg=c, fee=D("0"),
                                          open_lots=lots, fits=fits, ceiling=D("0.97"))
            rec["ladder"].append((t, est, ltr.get("why"), ltr.get("rung_qty")))
            rec["lotc"].append((t, est, ctr.get("why"), ctr.get("qty")))
            if not WW.opening_established(qty, c):
                assert ltr.get("why") != "OK" and ctr.get("why") != "OK"
        want = want[:slots]
        # ---- invariants, every step
        assert len(want) <= slots <= 2
        add = [(w["side"], w["qty"], w["price"], D("0")) for w in want]
        rk = WW.subset_risk(qty, cost, add, lim)
        assert rk["ok"], (t, rk["breach"], want)
        assert all(w["post_only"] is True for w in want)          # never a taker from the proposer
        for k in ("exposure", "side", "loss", "unmatched"):
            rec["peak"][k] = max(rec["peak"][k], D(rk["worst"][k]))
        rec["peak"]["live"] = max(rec["peak"]["live"], D(len(want)))
        for w in want:
            if (w["side"], w["qty"], w["price"]) not in rest:
                rec["placed"].append((t, w["side"], w["qty"], w["price"], w.get("kind")))
                rec["kinds"].add(w.get("kind"))
        own = [dict(w) for w in want]
    rec.update(qty=qty, cost=cost, fills=fills)
    return rec


def chop(t):
    """UP mid 0.50 +- 0.12 every ~40 s: both sides trade through resting bids again and again."""
    import math
    mid = D("0.50") + D(str(round(0.12 * math.sin(t / 13.0), 2)))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01")}


PATHS = {"reversal": F.oscillating, "one_sided": F.one_way, "repeated": chop}


@pytest.mark.parametrize("q", SIZES)
@pytest.mark.parametrize("name", sorted(PATHS))
@pytest.mark.parametrize("partial", [False, True])
def test_whole_window_within_every_cap_at_every_size(monkeypatch, q, name, partial):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    monkeypatch.setenv(WW.SIZE_LOTS_ENV, "ON")
    lim = scaled_limits(q)
    monkeypatch.setattr(WW, "TWO_SIDED_LIMITS", lim)          # TEST-ONLY larger limits
    r = drive(q, PATHS[name], lim=lim, partial=partial)
    Q = D(q)
    first = [p for p in r["placed"] if p[0] == r["placed"][0][0]]
    assert sorted((s, q_, k) for _, s, q_, _, k in first) == [(DOWN, Q, "OPEN_2S"), (UP, Q, "OPEN_2S")]
    p = r["peak"]
    assert p["exposure"] <= lim["exposure_usd"] and p["side"] <= lim["side_usd"]
    assert p["unmatched"] <= lim["unmatched_usd"]
    assert p["loss"] <= min(lim["window_loss_usd"], lim["unmatched_usd"]) and p["live"] <= 2
    #: the settled result in both outcomes is inside the window-loss limit
    C = r["cost"][UP] + r["cost"][DOWN]
    assert max(C - r["qty"][UP], C - r["qty"][DOWN]) <= lim["window_loss_usd"]
    if name == "one_sided":
        #: only one leg ever fills: never established, no heavy-side add, no ladder, no lot complement
        assert r["est_t"] is None and min(r["qty"].values()) == 0
        assert r["kinds"] <= {"OPEN_2S", "COMPLEMENT", "COMPLETE"}
        assert max(r["qty"].values()) <= Q
    else:
        #: full fills: the whole opening; partial opening fills: at least the half that was matched (the
        #: retention reserve decides whether the remainder may still be bought)
        assert r["est_t"] is not None and min(r["qty"].values()) >= (Q / 2 if partial else Q)
        #: after the opening: ladder rungs scale with the opening (0.24 q, floor 0.10 q)
        rq = [D(x[3]) for x in r["ladder"] if x[2] == "OK"]
        est_q = Q / 2 if partial else Q                        # the opening quantity actually established
        assert rq and max(rq) <= WW._q(D("0.24") * Q)
        assert min(rq) >= max(D("0.01"), (D("0.10") * est_q).quantize(D("0.01"), rounding="ROUND_DOWN"))
        assert "LADDER_RUNG" in r["kinds"]


@pytest.mark.parametrize("q", SIZES)
@pytest.mark.parametrize("name", sorted(PATHS))
def test_whole_window_under_production_limits_is_clipped_never_widened(monkeypatch, q, name):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    monkeypatch.setenv(WW.SIZE_LOTS_ENV, "ON")
    r = drive(q, PATHS[name], lim=PROD, partial=True)
    p = r["peak"]
    assert WW.TWO_SIDED_LIMITS == PROD and WW.bound_limits() == PROD
    assert p["exposure"] <= D("2.00") and p["side"] <= D("1.20") and p["unmatched"] <= D("0.40")
    assert p["loss"] <= D("0.40") and p["live"] <= 2
    C = r["cost"][UP] + r["cost"][DOWN]
    assert max(C - r["qty"][UP], C - r["qty"][DOWN]) <= D("0.40")


def test_repeated_accumulation_lot_follows_the_opening(monkeypatch):
    for q in SIZES:
        monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
        monkeypatch.setenv(WW.SIZE_LOTS_ENV, "ON")
        lim = scaled_limits(q)
        monkeypatch.setattr(WW, "TWO_SIDED_LIMITS", lim)
        r = drive(q, chop, lim=lim, ladder=False)
        acc = [x for x in r["placed"] if x[4] in ("ACCUM_2S", "EXTEND")]
        assert acc and max(x[2] for x in acc) <= D(q)
        assert min(r["qty"].values()) > D(q)                  # more than the opening was accumulated
        #: lots switch unset: the accumulation lot is the old 0.5 whatever the opening was
        monkeypatch.delenv(WW.SIZE_LOTS_ENV)
        r0 = drive(q, chop, lim=lim, ladder=False)
        assert max(x[2] for x in r0["placed"] if x[4] == "ACCUM_2S") <= D("0.5")


# ------------------------------------------------------------------ taker recovery economics (pure)
TBOOK = {"bid": "0.52", "ask": "0.54", "bid_shares": "1000", "ask_shares": "1000"}   # DOWN offered at 0.48


def light(q, *, loss="0.08", held=None, gap=None, per_contract=None):
    """heavy UP q @ 0.60 held, DOWN missing: the capped top-up of `gap` (default the whole q)."""
    Q = D(q)
    g = Q if gap is None else D(gap)
    return TO.plan_light(
        book=TBOOK, cfg={"pair_cap": D("1.15"), "max_open_loss_usd": D(loss), "pair_ceiling_all_in": D("1.15")},
        light=DOWN, gap=g, heavy_avg=D("0.60"),
        held_cost_usd=Q * D("0.60") + (Q - g) * D("0.48") if held is None else D(held), matched_after=Q,
        room_usd=D("100"), coef=D("0.11"), slip_ticks=0, haircut=D("1"), risk_ok=lambda legs: (True, None),
        per_contract=per_contract)


def test_code_ceilings_on_the_taker_terms_are_unchanged():
    assert TO.MAX_OPEN_LOSS_CEILING == D("0.10") and X.WW_OPEN_TAKER_LOSS_MAX == D("0.10")
    assert X.WW_OPEN_TAKER_CAP_MAX == D("1.20") and TO.PAIR_CAP_MAX == D("1.06")
    assert X.ww_open_taker_cfg(T.terms("1.15", "0.11")) == "INVALID"


@pytest.mark.parametrize("q", SIZES)
def test_dollar_allowance_binds_at_every_size_and_is_never_scaled(monkeypatch, q):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)                    # the opening size changes nothing here
    r = light(q)
    assert "loss_per_contract" not in r                      # switch unset: the old document, unchanged
    loss = D(r["projected_loss_usd"])
    assert r["max_open_loss_usd"] == "0.08"
    #: the same 1.08 pair (+ fee): inside $0.08 at 0.5 contracts, outside it at every larger size
    assert (r["ok"], r["why"]) == ((True, None) if D(q) == D("0.5") else (False, "LOSS_ABOVE_MAX"))
    assert (loss <= D("0.08")) is r["ok"]


@pytest.mark.parametrize("q", SIZES)
def test_per_contract_bound_gives_the_same_pair_cost_rule_at_any_size(q):
    Q = D(q)
    #: an EXPLICIT, test-only dollar allowance large enough not to bind: the per-contract rule alone
    ok = light(q, loss=str(Q), per_contract=D("0.12"))
    assert ok["ok"] and D(ok["loss_per_contract"]) <= D("0.12") and ok["binding_allowance"] == "PER_CONTRACT"
    no = light(q, loss=str(Q), per_contract=D("0.05"))
    assert (no["ok"], no["why"]) == (False, "LOSS_ABOVE_PER_CONTRACT")
    #: it can only refuse: with the real $0.08 the dollar allowance still decides, exactly as configured
    r = light(q, per_contract=D("0.12"))
    assert r["ok"] is (Q == D("0.5"))
    if not r["ok"]:
        assert r["why"] == "LOSS_ABOVE_MAX" and r["binding_allowance"] == "DOLLAR"
    #: a partial opening (half of the light leg already filled at 0.48): the top-up is exactly the gap,
    #: the loss is judged on the whole opening, per matched contract
    p = light(q, loss=str(Q), gap=str(Q / 2), per_contract=D("0.12"))
    assert p["ok"] and p["legs"][0][1] == Q / 2 and D(p["loss_per_contract"]) <= D(ok["loss_per_contract"])


def test_per_contract_switch_is_read_from_the_environment(monkeypatch):
    assert "loss_per_contract" not in light("1", loss="1")
    monkeypatch.setenv(TO.PER_CONTRACT_LOSS_ENV, "0.05")
    assert light("1", loss="1")["why"] == "LOSS_ABOVE_PER_CONTRACT"
    monkeypatch.setenv(TO.PER_CONTRACT_LOSS_ENV, "garbage")   # unreadable: ignored, the dollar rule alone
    assert light("1", loss="1")["ok"] and "loss_per_contract" not in light("1", loss="1")


# ------------------------------------------------------------------ all-window limit profile + document
ALL80 = json.dumps({"unmatched_usd": "0.80", "window_loss_usd": "0.80"})


def test_all_window_limits_same_ceilings_as_s1_and_exclusive_with_ab(monkeypatch):
    assert WW.size_limit_profile() is None and WW.bound_limits() == PROD
    monkeypatch.setenv(WW.SIZE_ALL_LIMITS_ENV, json.dumps({"unmatched_usd": "5", "window_loss_usd": "0.70"}))
    assert WW.size_limit_profile() == "ALL"
    #: clamped to the EXISTING S1 code ceiling (0.80); side / exposure are not keys and never move
    assert WW.bound_limits() == dict(PROD, unmatched_usd=D("0.80"), window_loss_usd=D("0.70"))
    assert X.straddle_max_unmatched_usd() == D("0.80") and X.straddle_max_window_loss_usd() == D("0.70")
    assert WW.SIZE_S1_LIMITS_MAX == {"unmatched_usd": D("0.80"), "window_loss_usd": D("0.80")}
    for bad in ("x", "[]", '{"side_usd":"3"}', '{"exposure_usd":"9"}', '{"unmatched_usd":"-1"}'):
        monkeypatch.setenv(WW.SIZE_ALL_LIMITS_ENV, bad)
        assert WW.size_limit_profile() is None and WW.bound_limits() == PROD, bad
    #: with SIZE A/B on the historical rule stands alone: the all-window key is not read in S0 or S1
    monkeypatch.setenv(WW.SIZE_ALL_LIMITS_ENV, ALL80)
    monkeypatch.setenv(WW.SIZE_ENV, "ON")
    WW.set_size_arm("S0")
    assert WW.size_limit_profile() is None and WW.bound_limits() == PROD
    WW.set_size_arm("S1")
    assert WW.size_limit_profile() == "S1" and WW.bound_limits() == PROD      # no S1 limits configured
    #: an opening quantity alone never selects a profile or moves a limit
    WW.set_size_arm(None)
    monkeypatch.delenv(WW.SIZE_ENV)
    monkeypatch.delenv(WW.SIZE_ALL_LIMITS_ENV)
    for q in SIZES:
        monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
        assert WW.size_limit_profile() is None and WW.bound_limits() == PROD
        assert X.straddle_max_unmatched_usd(D("0.40")) == D("0.40")


def test_document_field_for_every_window_is_separate_from_the_s1_field(monkeypatch):
    g_all = {"max_window_loss_usd": D("0.50"), PROBE.ALL_WINDOW_LOSS_FIELD: D("0.80")}
    g_s1 = {"max_window_loss_usd": D("0.50"), PROBE.S1_WINDOW_LOSS_FIELD: D("0.80")}
    assert PROBE._approved_window_loss(g_all) == D("0.50")            # profile not in force
    monkeypatch.setenv(WW.SIZE_ALL_LIMITS_ENV, ALL80)
    assert PROBE._approved_window_loss(g_all) == D("0.80")
    #: a document approved for S1 windows is NOT an approval for every window
    assert PROBE._approved_window_loss(g_s1) == D("0.50")
    assert PROBE._approved_window_loss({"max_window_loss_usd": D("0.50"),
                                        PROBE.ALL_WINDOW_LOSS_FIELD: D("0.90")}) == D("0.50")
    assert PROBE.CAMPAIGN_MAX_WINDOW_LOSS_USD == D("0.50") and PROBE.CAMPAIGN_MAX_WINDOW_LOSS_USD_S1 == D("0.80")


def test_package_generator_emits_quantity_and_limits_independently():
    from tests import test_l5_btc5m_larger_package as LP
    base = LP.build()
    assert not any(k.startswith("L5_BTC5M_SIZE_") or k == WW.OPEN_QTY_ENV for k in base)
    only_q = LP.build(open_qty="1")
    assert only_q[WW.OPEN_QTY_ENV] == "1" and WW.SIZE_ALL_LIMITS_ENV not in only_q
    assert PROBE.ALL_WINDOW_LOSS_FIELD not in json.loads(only_q["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    assert only_q["L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"] == base["L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"]
    assert LP.validate(only_q) == []
    both = LP.build(open_qty="1", window_loss_usd_all="0.80")
    assert json.loads(both[WW.SIZE_ALL_LIMITS_ENV]) == {"unmatched_usd": "0.80", "window_loss_usd": "0.80"}
    assert json.loads(both["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])[PROBE.ALL_WINDOW_LOSS_FIELD] == "0.80"
    assert "L5_BTC5M_SIZE_ALTERNATE" not in both and LP.validate(both) == []
    #: lane limits without the document field (or the reverse) do not validate
    bad = dict(both)
    del bad[WW.SIZE_ALL_LIMITS_ENV]
    assert any(b[0] == "all_window_loss" for b in LP.validate(bad))
    assert any(b[0] == "all_window_loss" for b in LP.validate(dict(only_q, **{WW.SIZE_ALL_LIMITS_ENV: ALL80})))
    for kw in ({"window_loss_usd_all": "0.81"}, {"window_loss_usd_all": "0.80", "window_loss_usd_s1": "0.80"},
               {"open_qty": "21"}, {"open_qty": "1", "window_loss_usd_s1": "0.80"}):
        with pytest.raises(SystemExit):
            LP.build(**kw)


# ------------------------------------------------------------------ production runner + executor + engine
def _sim(tmp_path, mp, path, *, q=None, all80=False, settle_px="1", extra=None):
    """tests/test_l5_btc5m_size_ab_integration.py's lane (runner + controller + executor + the C6 engine on
    the simulated venue, the probe and accumulation arm wired as main() wires them), armed from a package
    generated with --open-qty (and, when `all80`, --window-loss-usd-all 0.80). SIZE A/B stays OFF."""
    kw = {}
    if q is not None:
        kw["open_qty"] = q
    if all80:
        kw["window_loss_usd_all"] = "0.80"
    if kw:
        mp.setattr(F.PKG, "build", functools.partial(F.PKG.build, **kw))
    for k, v in (extra or {}).items():
        mp.setenv(k, v)
    return SI._sim(tmp_path, mp, path, size_on=False, settle_px=settle_px)


def _watch(sim, *, loss_cap):
    """EVERY step: live orders <= the hard bound (2), the shared reservation covers what the window has
    committed, exposure / per-side / worst-case window loss inside the configured caps, no taker."""
    orig, seen = sim.ex.step, {"n": 0, "live": 0, "committed": D("0")}

    def step(**kw):
        rep = orig(**kw)
        seen["n"] += 1
        live = sim.ex.live_orders()
        seen["live"] = max(seen["live"], len(live))
        assert len(live) <= sim.ex.max_live_orders == 2
        com = SI._committed(sim)
        seen["committed"] = max(seen["committed"], com)
        agg = RESV.aggregate()
        #: reservation consistent with the ledger: readable, never below what the window has committed
        #: (a hold is released only after its cancel is confirmed), never above the exposure cap
        assert agg["ok"] and com <= agg["usd"] <= D("2.00")
        inv = sim.ex.inventory(F.M0)
        cu, cd = D(str(inv[UP]["cost"])), D(str(inv[DOWN]["cost"]))
        qu, qd = D(str(inv[UP]["qty"])), D(str(inv[DOWN]["qty"]))
        assert com <= D("2.00") and cu <= D("1.20") and cd <= D("1.20")
        assert cu + cd - min(qu, qd) <= loss_cap
        assert T.takers(sim) == []
        return rep
    sim.ex.step = step
    return seen


@pytest.mark.parametrize("q", SIZES)
@pytest.mark.parametrize("path,settle", [(F.oscillating, "1"), (F.one_way, "0")])
@pytest.mark.parametrize("all80", [False, True])
def test_real_lane_at_every_size_stays_inside_the_configured_limits(tmp_path, monkeypatch, q, path, settle,
                                                                    all80):
    sim = _sim(tmp_path, monkeypatch, path, q=q, all80=all80, settle_px=settle)
    cap = D("0.80") if all80 else D("0.50")
    assert sim.ex._winwin_limits()["window_loss_usd"] == cap
    assert WW.SIZE_STATE["arm"] is None                       # no odd/even arm anywhere
    seen = _watch(sim, loss_cap=cap)
    rep = sim.session.run()
    assert seen["n"] > 10 and seen["live"] <= 2
    #: the probe judges every window against the document field that matches the profile in force
    probe = [s_.get("behaviour_probe") for s_ in sim.steps() if s_.get("behaviour_probe")]
    assert probe and all(p_["ok"] is True for p_ in probe)
    opening = SI._opening(sim)
    assert sorted(s_ for s_, _ in opening) == [DOWN, UP]
    #: what the limits admit of the request (UP leg ~0.65): single-leg cost <= min(window loss, unmatched)
    #: = 0.40 (production) / 0.80 (all-window profile); the request itself is never exceeded
    want = min(D(q), D("1.0") if all80 else D("0.5"))
    assert {q_ for _, q_ in opening} == {want}
    assert all(q_ * D(str(o["price"])) <= (D("0.80") if all80 else D("0.40"))
               for (_, q_), o in zip(opening, F.ww_orders(sim)[:2]))
    sa = [s_["winwin_set"]["size_aware"] for s_ in sim.steps()
          if (s_.get("winwin_set") or {}).get("size_aware")]
    assert sa and sa[0]["intended_open_qty"] == str(D(q)) and D(sa[0]["admitted_open_qty"]) == want
    if want < D(q):
        assert sa[0]["clips"]                                 # why it was clipped is on the record
    assert D(str(rep["settlement"]["settlement_pnl"])) >= -cap
    assert WW.TWO_SIDED_LIMITS == PROD


@pytest.mark.parametrize("path,settle", [(F.oscillating, "1"), (F.one_way, "0")])
def test_open_qty_half_sends_exactly_what_the_unset_lane_sends(tmp_path, monkeypatch, path, settle):
    with monkeypatch.context() as mp:
        off = _sim(tmp_path / "off", mp, path, settle_px=settle)
        off.session.run()
        a = SI._strip(off.venue.sent)
    with monkeypatch.context() as mp:
        on = _sim(tmp_path / "on", mp, path, q="0.5", settle_px=settle)
        assert WW.open_qty() == D("0.5")
        on.session.run()
        b = SI._strip(on.venue.sent)
    assert a == b and len(a) > 0


# ------------------------------------------------------------------ opening taker recovery, real executor
def _recover(tmp_path, mp, name, q, **env):
    e = T.terms("1.15", "0.08", **{WW.OPEN_QTY_ENV: q, WW.SIZE_ALL_LIMITS_ENV: ALL80})
    e.update(env)
    return T.run(tmp_path, mp, name, e)


@pytest.mark.parametrize("q", SIZES)
def test_recovery_of_a_full_size_gap_SIMULATED(tmp_path, monkeypatch, q):
    """Recorded one-legged openings (books of 01:40Z and 01:15Z), the all-window 0.80 profile, the taker
    terms 1.15 / $0.08 exactly as configured. SIMULATED fills; mechanism only."""
    want = min(D(q), D("1.0"))                               # what the 0.80 limits admit of the request
    a = _recover(tmp_path, monkeypatch, "0140z", q)
    tk = T.takers(a)
    #: 01:40Z: UP filled at 0.28, DOWN offered at 0.74 -> pair 1.02 + fee: inside $0.08 at every size
    assert [(s_["side"], D(str(s_["qty"])), D(str(s_["price"]))) for s_ in tk] == [(DOWN, want, D("0.74"))]
    assert {k: D(str(v["qty"])) for k, v in a.inv.items()} == {UP: want, DOWN: want}
    b = _recover(tmp_path, monkeypatch, "0115z", q)
    outcomes = {f_.get("outcome") for f_ in T.fb(b)}
    if want == D("0.5"):
        #: 01:15Z: DOWN filled at 0.50, UP offered at 0.58 -> pair 1.08 + fee: $0.055 on half a contract
        assert len(T.takers(b)) == 1 and "FILLED" in outcomes
    else:
        #: the same pair on a whole contract is $0.11 > $0.08: refused, nothing crosses, allowance unchanged
        assert T.takers(b) == [] and "NO_CROSS:LOSS_ABOVE_MAX" in outcomes
        assert D(str(b.inv[DOWN]["qty"])) == want and b.inv[DOWN]["cost"] <= D("0.80")
    for sim in (a, b):
        assert len(T.takers(sim)) <= 1                        # one taker order per window, as configured
        assert sim.limits["window_loss_usd"] == D("0.80") and sim.limits["side_usd"] == D("1.20")
        assert all(D(str(s_["qty"])) <= want for s_ in sim.venue.sent)


def test_recovery_per_contract_bound_only_refuses(tmp_path, monkeypatch):
    #: 0.28 + 0.74 + fee is $0.05 a contract: refused at 0.02 a contract while the dollar allowance ($0.08)
    #: alone would have crossed; it crosses only once the offer is inside BOTH bounds
    sim = _recover(tmp_path, monkeypatch, "0140z", "1", **{TO.PER_CONTRACT_LOSS_ENV: "0.02"})
    assert "NO_CROSS:LOSS_ABOVE_PER_CONTRACT" in {f_.get("outcome") for f_ in T.fb(sim)}
    assert len(T.takers(sim)) <= 1 and all(D(str(s_["price"])) < D("0.74") for s_ in T.takers(sim))
    cost = sum(D(str(v["cost"])) for v in sim.inv.values())
    if T.takers(sim):
        assert cost - D("1") <= D("0.02") + D("0.03")         # limit price bound + the fee booked by the venue
    sim = _recover(tmp_path, monkeypatch, "0140z", "1", **{TO.PER_CONTRACT_LOSS_ENV: "0.10"})
    assert len(T.takers(sim)) == 1


@pytest.mark.parametrize("q", ["1", "2"])
def test_ladder_and_lot_complement_after_a_one_contract_opening_SIMULATED(tmp_path, monkeypatch, q):
    """01:40Z with `through` fills, the cheap ladder + lot complement + inventory-aware lots ON."""
    from tests import test_l5_btc5m_completion_payoff as P
    from src import l5_btc5m_maker_hybrid as MH
    env = T.terms("1.15", "0.08", **{WW.OPEN_QTY_ENV: q, WW.SIZE_ALL_LIMITS_ENV: ALL80, WW.SIZE_LOTS_ENV: "ON",
                                     WW.CHEAP_LADDER_ENV: "ON", WW.LOT_COMPLEMENT_ENV: "0.97",
                                     MH.ENV: "", MH.FALLBACK_ENV: ""})
    with monkeypatch.context() as m:
        m.setattr(F.PKG, "build", functools.partial(T._BUILD, maker_hybrid=True, mh_fallback=True))
        sim = P.IncidentSim(tmp_path, m, "0140z", env, through=True)
        sim.ex._ev_waiver_fn = lambda **k: {"ok": True}
        seen = _watch_any(sim, loss_cap=D("0.80"))
        sim.session.run()
    assert seen["n"] > 10 and len(T.takers(sim)) <= 1
    lad = [s_["winwin_dyn"]["cheap_ladder"] for s_ in sim.steps()
           if (s_.get("winwin_dyn") or {}).get("cheap_ladder")]
    assert lad
    pre = [x for x in lad if x.get("why") == "OPENING_NOT_ESTABLISHED"]
    ok = [x for x in lad if x.get("why") == "OK"]
    assert pre and ok
    #: rungs follow the established opening (1.0): at most 0.24, never the fixed 0.12 cap, never below 0.10
    assert max(D(x["rung_qty"]) for x in ok) <= D("0.24") and min(D(x["rung_qty"]) for x in ok) >= D("0.10")
    assert max(D(x["rung_qty"]) for x in ok) > D("0.12")


def _watch_any(sim, *, loss_cap):
    orig, seen = sim.ex.step, {"n": 0}

    def step(**kw):
        rep = orig(**kw)
        seen["n"] += 1
        assert len(sim.ex.live_orders()) <= sim.ex.max_live_orders == 2
        agg = RESV.aggregate()
        assert agg["ok"] and SI._committed(sim) <= agg["usd"] <= D("2.00")
        inv = sim.ex.inventory(F.M0)
        cu, cd = D(str(inv[UP]["cost"])), D(str(inv[DOWN]["cost"]))
        qu, qd = D(str(inv[UP]["qty"])), D(str(inv[DOWN]["qty"]))
        assert cu + cd <= D("2.00") and cu <= D("1.20") and cd <= D("1.20")
        assert cu + cd - min(qu, qd) <= loss_cap
        assert len(T.takers(sim)) <= 1
        return rep
    sim.ex.step = step
    return seen
