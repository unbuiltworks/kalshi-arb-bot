"""ADAPTIVE OPENING SIZE (L5_BTC5M_ADAPTIVE_OPEN_SIZE, default off) under the stage-5 strict opening. Offline.

Stage 5 limits as configured live (unmatched 3, window loss 3, per side 4, exposure 7.50) via the stage table +
campaign document; the quoted prices are the proposer's own (bid - 0.04 on UP, pair target on DOWN) for the
UP bids seen in the 2026-12-17 15:00Z campaign refusals. Nothing here is venue evidence."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_stage_limits as S
from src import l5_btc5m_winwin_seed as WW

UP, DOWN = "UP", "DOWN"
Z = {UP: D("0"), DOWN: D("0")}
LIM = {"unmatched_usd": D("3"), "window_loss_usd": D("3"), "side_usd": D("4"), "exposure_usd": D("7.50")}
QTY_BOUNDS = {"UNMATCHED", "WINDOW_LOSS", "PER_SIDE"}


@pytest.fixture(autouse=True)
def stage5(monkeypatch):
    for k in (WW.ADAPTIVE_OPEN_ENV, WW.SIZE_LOTS_ENV, WW.SIZE_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(S.ENV, json.dumps(S.STAGES["5"]))
    monkeypatch.setenv(S.CAMPAIGN_DOC_ENV, json.dumps({S.DOC_FIELD: S.STAGES["5"]}))
    monkeypatch.setenv(WW.OPEN_QTY_ENV, "5")
    monkeypatch.setenv(WW.OPEN_QTY_STRICT_ENV, "ON")
    WW.set_size_arm(None)
    WW.adaptive_reset()
    yield
    WW.set_size_arm(None)
    WW.adaptive_reset()


def cfg():
    return WW.config({WW.PARAMS_ENV: json.dumps({"phased": 2, "two_sided_open": True,
                                                 "max_imbalance_shares": "5"}), WW.OPEN_QTY_ENV: "5"})


def step(up_bid, qty=Z, cost=Z, pending=(), fills=(), own=()):
    b = D(str(up_bid))
    return WW.propose_set(qty=dict(qty), cost=dict(cost), pending=list(pending), fills=list(fills),
                          book={"bid": str(b), "ask": str(b + D("0.02"))}, t_in_window_s=10, cfg=cfg(),
                          cap_usd=LIM["exposure_usd"], limits=LIM, own=list(own))


def qtys(o):
    return {x["side"]: x["qty"] for x in o}


def strip(tr):
    return json.dumps(tr, sort_keys=True, default=str)


# UP bid -> (chosen q, refusing bounds of the full 5-lot). 15:00:50-15:04:15 (0.29..0.98), 15:05:10-15:06:23
# (0.11..0.31), 15:10:05-15:10:11 (0.73..0.78), 0.85 as a PER_SIDE example.
TABLE = [("0.29", "4.61", ["UNMATCHED", "WINDOW_LOSS"]), ("0.31", "4.76", ["UNMATCHED", "WINDOW_LOSS"]),
         ("0.11", "3.61", ["PER_SIDE", "UNMATCHED", "WINDOW_LOSS"]),
         ("0.65", "4.91", ["UNMATCHED", "WINDOW_LOSS"]), ("0.73", "4.34", ["UNMATCHED", "WINDOW_LOSS"]),
         ("0.78", "4.05", ["UNMATCHED", "WINDOW_LOSS"]), ("0.85", "3.70", ["PER_SIDE", "UNMATCHED", "WINDOW_LOSS"])]


@pytest.mark.parametrize("bid,q,bounds", TABLE)
def test_flag_off_is_identical_strict_refusal(monkeypatch, bid, q, bounds):
    o, tr = step(bid)
    assert o == [] and tr["why"] == WW.OPEN_QTY_NOT_CONFIGURED
    assert tr["size_aware"]["refused"]["bound"] == bounds
    for v in ("", "on", "1", "YES"):
        monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, v)
        WW.adaptive_reset()
        o2, tr2 = step(bid)
        assert o2 == [] and strip(tr2) == strip(tr)


@pytest.mark.parametrize("bid,q,bounds", TABLE)
def test_examples_open_the_largest_admissible_smaller_quantity(monkeypatch, bid, q, bounds):
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    o, tr = step(bid)
    assert tr["why"] == "OK" and qtys(o) == {UP: D(q), DOWN: D(q)}
    assert all(x["kind"] == "OPEN_2S" and x["post_only"] for x in o)
    assert tr["size_aware"]["adaptive"] == {"requested": "5.00", "full_refused": bounds, "opened_qty": q}
    assert set(bounds) <= QTY_BOUNDS
    px = {x["side"]: x["price"] for x in o}
    assert px == {s: D(tr["quotes"][s]["price"]) for s in (UP, DOWN)}      # same proposer prices
    assert tr["subset_risk"]["ok"]
    # one more cent on both sides is refused by the same checks -> it is the largest
    allo = [(s, D(q) + D("0.01"), px[s], (D(q) + D("0.01")) * cfg()["maker_fee_per_share"]) for s in (UP, DOWN)]
    assert not WW.subset_risk(Z, Z, allo, LIM)["ok"]
    assert WW.SIZE_STATE["open_target"] == D(q)


def test_full_five_when_eligible_is_byte_identical(monkeypatch):
    o_off, tr_off = step("0.59")
    WW.set_size_arm(None)
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    o_on, tr_on = step("0.59")
    assert qtys(o_on) == {UP: D("5.00"), DOWN: D("5.00")}
    assert strip(o_on) == strip(o_off) and strip(tr_on) == strip(tr_off)
    assert {x["side"]: str(x["price"]) for x in o_on} == {UP: "0.55", DOWN: "0.35"}
    assert WW.ADAPTIVE_STATE["q"] is None


def test_non_quantity_refusals_do_not_downsize(monkeypatch):
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    o, tr = step("0.95")                                     # no two-sided quote (economics)
    assert o == [] and tr["why"] == "OPEN_QTY_STRICT_NO_TWO_SIDED_QUOTE"
    o, tr = WW.propose_set(qty=dict(Z), cost=dict(Z), pending=[], fills=[], book={}, t_in_window_s=10,
                           cfg=cfg(), cap_usd=LIM["exposure_usd"], limits=LIM, own=[])
    assert o == [] and tr["why"] == "BOOK_UNREADABLE"        # stale / unreadable book
    # exposure-only (cap room) refusal: a tight cap does not downsize
    o, tr = WW.propose_set(qty=dict(Z), cost=dict(Z), pending=[], fills=[], book={"bid": "0.59", "ask": "0.61"},
                           t_in_window_s=10, cfg=cfg(), cap_usd=D("2"), limits=LIM, own=[])
    assert o == [] and tr["why"] == WW.OPEN_QTY_NOT_CONFIGURED and "adaptive" not in tr["size_aware"]
    # mixed: quantity bounds plus a CAP_ROOM refusal -> no downsize
    o, tr = WW.propose_set(qty=dict(Z), cost=dict(Z), pending=[], fills=[], book={"bid": "0.73", "ask": "0.75"},
                           t_in_window_s=10, cfg=cfg(), cap_usd=D("2"), limits=LIM, own=[])
    assert o == [] and "adaptive" not in tr["size_aware"]


def _open_then_fill(monkeypatch, bid):
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    o, tr = step(bid)
    px = {x["side"]: x["price"] for x in o}
    q = qtys(o)[UP]
    return q, px


def test_expansion_only_after_pairing_and_never_above_five(monkeypatch):
    q, px = _open_then_fill(monkeypatch, "0.73")
    # one leg filled, other pending as own: not established -> no expansion, heavy side held
    o, tr = step("0.73", qty={UP: q, DOWN: D("0")}, cost={UP: q * px[UP], DOWN: D("0")},
                 own=[(DOWN, q, px[DOWN])])
    assert tr["size_aware"]["adaptive"].get("expand") is None
    assert all(x["side"] == DOWN for x in o)
    # paired: expansion of the remainder toward 5
    cost = {s: q * px[s] for s in (UP, DOWN)}
    o, tr = step("0.73", qty={UP: q, DOWN: q}, cost=cost)
    assert tr["size_aware"]["adaptive"]["expand"] == {UP: str(D("5") - q), DOWN: str(D("5") - q)}
    assert o and all(x["qty"] <= D("5") - q for x in o) and len(o) == 2
    assert tr["subset_risk"]["ok"]
    for x in o:
        assert x["price"] == D(tr["quotes"][x["side"]]["price"])
    # fully at 5: no further expansion
    full = {UP: D("5"), DOWN: D("5")}
    o, tr = step("0.73", qty=full, cost={s: D("5") * px[s] for s in (UP, DOWN)})
    assert "expand" not in tr["size_aware"]["adaptive"]


def test_no_expansion_after_a_strand(monkeypatch):
    q, px = _open_then_fill(monkeypatch, "0.73")
    cost = {s: q * px[s] for s in (UP, DOWN)}
    step("0.73", qty={UP: q, DOWN: q}, cost=cost)
    # expansion: only UP filled (+0.3) -> strand
    q2 = {UP: q + D("0.3"), DOWN: q}
    c2 = {UP: cost[UP] + D("0.3") * px[UP], DOWN: cost[DOWN]}
    o, tr = step("0.73", qty=q2, cost=c2)
    assert tr["size_aware"]["adaptive"]["expand"] == "STOPPED_AFTER_STRAND"
    # even after the gap is completed, the latch holds for the window
    q3 = {UP: q + D("0.3"), DOWN: q + D("0.3")}
    c3 = {UP: c2[UP], DOWN: cost[DOWN] + D("0.3") * px[DOWN]}
    o, tr = step("0.73", qty=q3, cost=c3)
    assert tr["size_aware"]["adaptive"]["expand"] == "STOPPED_AFTER_STRAND"
    # a new flat window resets
    step("0.73")
    assert WW.ADAPTIVE_STATE["stranded"] is False


@pytest.mark.parametrize("bid", [t[0] for t in TABLE] + ["0.59"])
def test_limits_never_exceeded(monkeypatch, bid):
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    o, tr = step(bid)
    f = cfg()["maker_fee_per_share"]
    allo = [(x["side"], x["qty"], x["price"], x["qty"] * f) for x in o]
    rk = WW.subset_risk(Z, Z, allo, LIM)
    assert rk["ok"] and D(rk["worst"]["exposure"]) <= LIM["exposure_usd"]
    assert all(x["qty"] <= D("5") for x in o)


# ------------------------------------------------------------------ venue precision / minimum
def test_venue_min_qty_reads_book_and_rounds_up_to_grid():
    c = cfg()
    assert WW.venue_min_qty(c, {}) == D("0.01")
    assert WW.venue_min_qty(c, {"min_trade_qty": "0.01"}) == D("0.01")
    assert WW.venue_min_qty(c, {"min_trade_qty": "4.5"}) == D("4.50")
    assert WW.venue_min_qty(c, {"min_trade_qty": "0.015"}) == D("0.02")
    assert WW.venue_min_qty(c, {"min_trade_qty": "junk"}) == D("0.01")


def _step_book(bid, extra):
    b = D(bid)
    return WW.propose_set(qty=dict(Z), cost=dict(Z), pending=[], fills=[],
                          book={"bid": str(b), "ask": str(b + D("0.02")), **extra}, t_in_window_s=10, cfg=cfg(),
                          cap_usd=LIM["exposure_usd"], limits=LIM, own=[])


def test_adaptive_q_below_venue_minimum_is_refused(monkeypatch):
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    o, tr = _step_book("0.73", {"min_trade_qty": "4.50"})     # chosen 4.34 < venue minimum 4.50
    assert o == [] and WW.ADAPTIVE_STATE["q"] is None
    WW.set_size_arm(None)
    WW.adaptive_reset()
    o, tr = _step_book("0.73", {"min_trade_qty": "4.34"})
    assert qtys(o) == {UP: D("4.34"), DOWN: D("4.34")}


@pytest.mark.parametrize("bid,q,bounds", TABLE)
def test_adaptive_q_is_on_the_executor_grid(monkeypatch, bid, q, bounds):
    from src import l5_btc5m_execution as X
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    o, _ = step(bid)
    for x in o:
        assert X.Btc5mExecutor._order_fault({"intent": "BUY", "side": x["side"], "price": str(x["price"]),
                                             "qty": str(x["qty"]), "post_only": True}) is None


def test_expansion_remainder_below_venue_minimum_is_not_quoted(monkeypatch):
    q, px = _open_then_fill(monkeypatch, "0.73")
    cost = {s: q * px[s] for s in (UP, DOWN)}
    b = D("0.73")
    o, tr = WW.propose_set(qty={UP: q, DOWN: q}, cost=cost, pending=[], fills=[],
                           book={"bid": str(b), "ask": str(b + D("0.02")), "min_trade_qty": "1"},
                           t_in_window_s=10, cfg=cfg(), cap_usd=LIM["exposure_usd"], limits=LIM, own=[])
    assert tr["size_aware"]["adaptive"]["expand"] == "REMAINDER_BELOW_VENUE_MIN"     # 5 - 4.34 = 0.66 < 1


# ------------------------------------------------------------------ five stays the scaling target
def test_lots_scale_from_the_requested_five_not_the_smaller_opening(monkeypatch):
    c = cfg()
    lots_on = {WW.SIZE_LOTS_ENV: "ON"}
    for k, v in lots_on.items():
        monkeypatch.setenv(k, v)
    # reference: a full five-contract opening established
    WW.SIZE_STATE["open_target"] = D("5")
    ref = (WW.accum_lot(c), WW.replenish_clip(D("0.1"), D("0.5"), c), WW.ladder_rung_qtys(
        {"rung_qty": D("0.12"), "min_rung_qty": D("0.05")}, c))
    # flag off, smaller opening (4.34): lots shrink (unchanged legacy behaviour)
    WW.SIZE_STATE["open_target"] = D("4.34")
    assert WW.accum_lot(c) == D("4.34")
    # adaptive on with a 4.34 adaptive opening: lots stay at the five-contract target
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    WW.ADAPTIVE_STATE["q"] = D("4.34")
    got = (WW.accum_lot(c), WW.replenish_clip(D("0.1"), D("0.5"), c), WW.ladder_rung_qtys(
        {"rung_qty": D("0.12"), "min_rung_qty": D("0.05")}, c))
    assert got == ref
    # the opening threshold itself is still the opening actually established
    assert WW.open_threshold(c) == D("4.34")
    WW.SIZE_STATE["open_target"] = None


def test_scaled_stage_factor_is_five_after_an_adaptive_opening(monkeypatch):
    c = cfg()
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    WW.SIZE_STATE["open_target"] = D("4.34")
    WW.ADAPTIVE_STATE["q"] = D("4.34")
    if WW.scaled_factor(c) is not None:          # only when the scaled stage is in force
        assert WW.scaled_factor(c) == D("5")
    assert WW.scaling_target(c) == D("5")
    WW.ADAPTIVE_STATE["q"] = None
    assert WW.scaling_target(c) == D("4.34")
    WW.SIZE_STATE["open_target"] = None


def test_accumulation_after_adaptive_opening_still_bound_by_limits(monkeypatch):
    q, px = _open_then_fill(monkeypatch, "0.73")
    full = {UP: D("5"), DOWN: D("5")}
    cost = {s: D("5") * px[s] for s in (UP, DOWN)}
    o, tr = step("0.73", qty=full, cost=cost)
    f = cfg()["maker_fee_per_share"]
    allo = [(x["side"], x["qty"], x["price"], x["qty"] * f) for x in o]
    assert WW.subset_risk(full, cost, allo, LIM)["ok"]
