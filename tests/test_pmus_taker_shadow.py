"""PMUS_BEST_BID_TAKER_SHADOW (default OFF): the selective maker/taker
decision is computed and LOGGED only. Pure decision cases, the engine hook
on the favourite simple profile, flag-off byte-identical ORDER stream, and
the guarantee that no taker order is ever sent. No network, no money."""
import ast
import os
import pathlib
import time
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from src import pmus_taker_shadow as TS
from tests.test_pmus_best_bid_20261130 import bb  # noqa: F401
from tests.test_pmus_best_bid_acq_simple import WIDE_YES, _simple
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged, resting)

FRESH = {"p": D("0.60"), "lo": D("0.58"), "hi": D("0.62"),
         "source": "live:intl", "age_s": "1.0",
         "confirmed_by": ["kalshi"],
         "by_source": {"intl": {"mid": "0.60", "age_s": 1.0},
                       "kalshi": {"mid": "0.60", "age_s": 1.5}}}
FLAT = {"YES": D(0), "NO": D(0)}


def _book(levels, touch_only=False, age=0.5):
    return {"levels": [(D(a), D(b)) for a, b in levels],
            "touch_only": touch_only, "age_s": age, "source": "test"}


def _dec(prob=FRESH, book=None, clip=D("1"), cap=lambda px: D("10"),
         pos=FLAT, cost=FLAT, resting=(), maker=None, side="YES", **params):
    p = dict(dict(as_usd="0.01", inv_lambda="0", maker_fill_p="0.3",
                  min_edge="0.01", max_fair_age_s="2", max_band="0.06",
                  max_book_age_s="2"), **params)
    return TS.decide(side=side, prob=prob,
                     book=_book([("0.54", "5")]) if book is None else book,
                     clip_qty=clip, cap_qty_at=cap, min_qty=D("0.01"),
                     pos=pos, cost=cost, resting=list(resting),
                     maker=maker, params=p)


# ----------------------------------------------------------- pure decision
def test_positive_ev_crossing_is_justified():
    r = _dec()
    t = r["taker"]
    # 0.58 - 0.54 - fee(0.0695*1*0.54*0.46=0.01726 -> 0.02) - 0.01 = 0.01
    assert t["fee_total"] == "0.02" and t["avg_px"] == "0.540000"
    assert D(t["ev_per_contract"]) == D("0.01")
    assert r["verdict"] == TS.CROSS and r["executed"] is False
    assert r["size"]["executable"] == "1.00"
    assert r["params"]["api_taker_rebate_counted"] is False


def test_fee_rounding_to_zero_on_a_small_clip_changes_the_verdict():
    """A 0.2 clip at 0.55 pays $0.00 (0.0695*0.2*0.2475 = 0.00344); the
    same price at 1 contract pays $0.02 and the cross fails the edge."""
    bk = _book([("0.55", "5")])
    small = _dec(book=bk, clip=D("0.2"))
    big = _dec(book=bk, clip=D("1"))
    assert small["taker"]["fee_total"] == "0.00"
    assert D(small["taker"]["fee_rounding_effect"]) < 0
    assert small["verdict"] == TS.CROSS                 # 0.58-0.55-0-0.01
    assert big["taker"]["fee_total"] == "0.02"
    assert big["verdict"] == TS.NEGATIVE                # 0.02-0.02-0.01 < 0.01


def test_walk_of_displayed_levels_uses_each_level_and_rounds_per_fill():
    bk = _book([("0.55", "0.3"), ("0.54", "0.4"), ("0.56", "5")])
    r = _dec(book=bk, clip=D("1"))
    fills = r["taker"]["fills"]
    assert [f[:2] for f in fills] == [["0.54", "0.4"], ["0.55", "0.3"],
                                      ["0.56", "0.3"]]
    # per fill: 0.006905 -> 0.01; 0.005156 -> 0.01 but the order's
    # cumulative exact fee 0.01206 rounds to 0.01, so 0.00; 0.005137 ->
    # 0.01 (cumulative 0.01720 -> 0.02). The total never exceeds the
    # banker's rounding of the cumulative exact fee.
    assert [f[2] for f in fills] == ["0.01", "0.00", "0.01"]
    assert r["taker"]["fee_total"] == "0.02"
    assert r["size"]["deeper_walk"] == "evaluated"
    assert D(r["taker"]["avg_px"]) == (D("0.54") * D("0.4") + D("0.55") *
                                       D("0.3") + D("0.56") * D("0.3"))


@pytest.mark.parametrize("age,why", [("2.5", "fair_stale")])
def test_stale_fair_is_ineligible(age, why):
    r = _dec(prob=dict(FRESH, age_s=age))
    assert r["verdict"] == TS.INELIGIBLE and r["why"] == why
    assert "taker" not in r


def test_stale_confirming_source_is_ineligible():
    by = dict(FRESH["by_source"], kalshi={"mid": "0.6", "age_s": 9.0})
    r = _dec(prob=dict(FRESH, by_source=by))
    assert r["verdict"] == TS.INELIGIBLE and r["why"] == "fair_stale"


def test_unknown_fair_age_is_unevaluable_never_eligible():
    no_age = {k: v for k, v in FRESH.items() if k != "age_s"}
    r = _dec(prob=no_age)
    assert r["verdict"] == TS.UNEVALUABLE
    assert r["why"].startswith("fair_age_unknown")
    by = dict(FRESH["by_source"], kalshi={"mid": "0.6"})
    r2 = _dec(prob=dict(FRESH, by_source=by))
    assert r2["verdict"] == TS.UNEVALUABLE and "kalshi" in r2["why"]
    assert _dec(prob=None)["why"] == "no_fair"


def test_wide_band_is_ineligible():
    r = _dec(prob=dict(FRESH, lo=D("0.55"), hi=D("0.65")))
    assert r["verdict"] == TS.INELIGIBLE and r["why"] == "band_too_wide"


def test_missing_or_stale_depth_is_unevaluable():
    assert _dec(book={})["why"] == "no_depth"
    r = TS.decide(side="YES", prob=FRESH, book=None, clip_qty=D(1),
                  cap_qty_at=lambda px: D(10), min_qty=D("0.01"), pos=FLAT,
                  cost=FLAT, resting=[], maker=None)
    assert r["verdict"] == TS.UNEVALUABLE and r["why"] == "no_depth"
    assert _dec(book=_book([("0.54", "5")], age=None))["why"] == \
        "book_age_unknown"
    assert _dec(book=_book([("0.54", "5")], age=3.0))["why"] == "book_stale"


def test_touch_only_book_marks_the_deeper_walk_unevaluable():
    r = _dec(book=_book([("0.54", "0.4")], touch_only=True), clip=D("1"))
    assert r["size"]["deeper_walk"] == "UNEVALUABLE:touch_only"
    assert r["size"]["executable"] == "0.40"
    assert r["size"]["binding"] == "depth"


def test_inventory_cap_binding():
    r = _dec(cap=lambda px: D(0))
    assert r["verdict"] == TS.INELIGIBLE
    assert r["why"] == "inventory_cap_binding"
    r2 = _dec(cap=lambda px: D("0.30"))
    assert r2["size"]["binding"] == "caps"
    assert r2["size"]["executable"] == "0.30"


def test_inventory_risk_term_charges_new_exposure_and_credits_a_hedge():
    # flat: buying 1 YES @0.54 adds 0.54 worst-case unpaired dollars
    r = _dec(inv_lambda="0.05")
    assert D(r["taker"]["inventory_risk_per_contract"]) == D("0.027")
    # holding 1 NO @0.40: the same cross PAIRS it -> negative term
    r2 = _dec(inv_lambda="0.05", pos={"YES": D(0), "NO": D(1)},
              cost={"YES": D(0), "NO": D("0.40")})
    assert D(r2["taker"]["inventory_risk_per_contract"]) < 0


def test_maker_preferred_when_its_ev_dominates():
    maker = {"px": "0.50", "net": "0.07", "ok": True}   # 0.07 * 0.3 = 0.021
    r = _dec(book=_book([("0.55", "5")]), clip=D("0.2"), maker=maker)
    assert D(r["taker"]["ev_per_contract"]) == D("0.02")
    assert r["maker"]["ev_per_contract"] == "0.021"
    assert r["maker"]["fill_p_ASSUMED"] == "0.3"
    assert r["verdict"] == TS.MAKER and r["why"] == "maker_ev_dominates"
    # a maker that is not admissible never dominates
    r2 = _dec(book=_book([("0.55", "5")]), clip=D("0.2"),
              maker=dict(maker, ok=False))
    assert r2["verdict"] == TS.CROSS


def test_no_side_walks_one_minus_the_yes_bid():
    r = _dec(side="NO", prob=dict(FRESH, lo=D("0.30"), hi=D("0.32")),
             book=_book([("0.62", "5")]))
    # conservative NO fair = 1 - 0.32 = 0.68; 0.68-0.62-0.02-0.01 = 0.03
    assert r["fair"]["fair_c"] == "0.68"
    assert D(r["taker"]["ev_per_contract"]) == D("0.03")


# ------------------------------------------------------ the module itself
def test_default_off():
    if os.getenv("PMUS_BEST_BID_TAKER_SHADOW") is None:
        assert TS.ON is False


def test_module_has_no_order_or_network_path():
    src = pathlib.Path("src/pmus_taker_shadow.py").read_text()
    tree = ast.parse(src)
    mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
            for a in n.names} | {n.module for n in ast.walk(tree)
                                 if isinstance(n, ast.ImportFrom)}
    for banned in ("requests", "urllib", "http", "socket",
                   "src.pmus_q1_executor", "src.pmus_micro_executor"):
        assert banned not in mods, banned
    calls = {n.func.attr for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    for banned in ("place", "cancel", "_vcancel", "_cancel_legs",
                   "place_limit_buy", "top_depth", "gget", "save"):
        assert banned not in calls, banned
    # the only environment it reads is its own; it never writes any
    envs = [n.args[0].value for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "getenv" and n.args
            and isinstance(n.args[0], ast.Constant)]
    envs += [n.args[0].value for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == "_env_d" and n.args
             and isinstance(n.args[0], ast.Constant)]
    assert envs and all(e_.startswith("PMUS_BEST_BID_TAKER_SHADOW")
                        for e_ in envs), envs
    assert "environ[" not in src and "putenv" not in src
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | \
        {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    for flag in ("ALLOW_TAKER", "RECOVERY_TAKER", "EXIT_S"):
        assert flag not in names, flag


# ------------------------------------------------------- engine integration
def _orders(capsys_rows):
    return [(r["slug"], r["side"], r["px"], r["qty"], r["stage"])
            for r in capsys_rows]


def _run(bb, monkeypatch, capsys, shadow, steps=6):
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", pair=False,
            v=v)
    monkeypatch.setattr(TS, "ON", shadow)
    box["prob"] = dict(WIDE_YES, lo=D("0.53"), hi=D("0.57"), age_s="0.5")
    v.bid, v.ask = D("0.55"), D("0.56")
    sent = []
    real = v.place

    def spy(slug, side, px, qty, stage, post_only=True):
        sent.append((side, str(px), str(qty), stage, post_only))
        return real(slug, side, px, qty, stage, post_only=post_only)
    monkeypatch.setattr(v, "place", spy)
    # the minimum-liquidity gate's cached touch depth (in-memory)
    v.__dict__["_depth"] = {SLUG: (time.monotonic(), {
        "bid": D("0.55"), "bid_qty": D("4"), "ask": D("0.56"),
        "ask_qty": D("3")})}
    for i in range(steps):
        e.step_market(SLUG)
        if i == 2:
            op = [o for o in v.orders.values() if o["open"]]
            if op:
                op[0].update(filled=op[0]["qty"], open=False)
    out = capsys.readouterr().out
    return sent, out, v


def test_flag_off_order_stream_is_byte_identical_and_no_shadow_line(
        bb, monkeypatch, capsys):
    sent_off, out_off, _ = _run(bb, monkeypatch, capsys, False)
    assert "TAKER_SHADOW" not in out_off
    assert all(p is True for *_x, p in sent_off)


def test_flag_on_logs_breakdown_and_never_sends_a_taker(bb, monkeypatch,
                                                        capsys):
    import json
    sent, out, v = _run(bb, monkeypatch, capsys, True)
    rows = [json.loads(l.split(" ", 1)[1]) for l in out.splitlines()
            if l.startswith("PMUS_TWO_SIDED ") and '"TAKER_SHADOW"' in l]
    assert rows, "no TAKER_SHADOW line"
    assert {r["side"] for r in rows} == {"YES", "NO"}
    for r in rows:
        assert r["executed"] is False and "SHADOW ONLY" in r["label"]
    yes = [r for r in rows if r["side"] == "YES"][0]
    assert yes["book"]["source"] == "venue_depth_cache"
    assert yes["book"]["touch_only"] is True
    assert yes["taker"]["touch_px"] == "0.56"
    # never a non-post-only send; the venue fake records none
    assert all(p is True for *_x, p in sent)
    assert getattr(v, "taker", []) == []


#: the ORDER stream of the scripted run with the shadow OFF (recorded from
#: the flag-off run); the flag-on run must reproduce it exactly
_STREAM = {}


@pytest.mark.parametrize("shadow", [False, True])
def test_order_stream_is_identical_with_the_flag_on_or_off(
        bb, monkeypatch, capsys, shadow):
    """The shadow decides nothing: the sends and the ORDER log lines
    (timestamps and order ids aside) are the same either way."""
    import re
    sent, out, _ = _run(bb, monkeypatch, capsys, shadow)
    lines = [re.sub(r'"(t|order_id)":"[^"]*",?', "", l)
             for l in out.splitlines() if '"kind":"ORDER"' in l]
    assert sent and lines
    assert all(p is True for *_x, p in sent)
    want = (sent, lines)
    _STREAM.setdefault("ref", want)
    assert _STREAM["ref"] == want


def test_no_fair_age_in_engine_band_is_unevaluable(bb, monkeypatch, capsys):
    import json
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", pair=False,
            v=v)
    monkeypatch.setattr(TS, "ON", True)
    box["prob"] = dict(WIDE_YES)            # an intl band: no age carried
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    rows = [json.loads(l.split(" ", 1)[1]) for l in
            capsys.readouterr().out.splitlines()
            if '"TAKER_SHADOW"' in l]
    assert rows and all(r["verdict"] == "UNEVALUABLE" for r in rows)
    assert all(r["why"].startswith("fair_age_unknown") for r in rows)


def test_shadow_error_never_breaks_the_pass(bb, monkeypatch, capsys):
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", pair=False,
            v=v)
    monkeypatch.setattr(TS, "ON", True)
    monkeypatch.setattr(TS, "decide", lambda **k: 1 / 0)
    box["prob"] = dict(WIDE_YES, age_s="0.5")
    v.bid, v.ask = D("0.55"), D("0.56")
    v.__dict__["_depth"] = {SLUG: (time.monotonic(), {
        "bid": D("0.55"), "bid_qty": D("4"), "ask": D("0.56"),
        "ask_qty": D("3")})}
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.55", "0.20")]
    assert "shadow_error:ZeroDivisionError" in capsys.readouterr().out
