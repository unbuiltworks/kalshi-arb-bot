"""SPORTS LIVE VALIDATION 2 (proposal): the selective, price-capped TAKER
COMPLETION of the Sports accumulator (SPORTS_ACC_ENABLED=YES +
SPORTS_ACC_ORDER_GATE=1 + SPORTS_ACC_TAKER_COMPLETE=1, default OFF, and
inert without the existing PMUS_TWO_SIDED_ALLOW_TAKER=1).

Pure decision: only the side that reduces held unpaired inventory, completed
pair cost + taker fee <= cap - margin, whole-inventory worst-case floor must
rise, marginal locked payoff > 0, nothing uncredited counted, no forced
pairing. Engine: flags off = unchanged orders and log; flag on without the
taker authorization = nothing crosses; every existing gate still refuses.
No network, no venue."""
import inspect
import json
import os
from dataclasses import replace
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from src import sports_winwin_maker as W
from tests.test_pmus_best_bid_20261130 import bb  # noqa: F401
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)
from tests.test_sports_winwin_maker import JEONG_LEE

GATE = {W.ACC_ENV: "YES", W.ACC_ORDER_GATE_ENV: "1"}
TAKER = dict(GATE, **{W.ACC_TAKER_COMPLETE_ENV: "1",
                      "SPORTS_ACC_TAKER_PAIR_CAP": "1.00",
                      "SPORTS_ACC_TAKER_MAX_USD": "1.00",
                      "SPORTS_ACC_TAKER_MAX_COUNT": "3"})
TC = W.TakerCap(pair_cap=D("1.00"), min_margin=D("0.01"), max_usd=D("1.00"))
STG = W.TAKER_STAGE


def _env(monkeypatch, env):
    for k in list(os.environ):
        if k.startswith("SPORTS_ACC_"):
            monkeypatch.delenv(k)
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def _inv(legs):
    inv = W.Inventory()
    for s, p, q in legs:
        inv.add(s, D(p), D(q))
    return inv


def _dec(inv, ask, qty="100", tc=TC, side=None, resting=()):
    s = side or ("NO" if inv.qty["YES"] > inv.qty["NO"] else "YES")
    return W.taker_completion(tc, W.PMUS, inv, {s: D(ask)}, {s: D(qty)},
                              resting)


# ------------------------------------------------------------------ pure
def test_jeong_lee_fixture_still_exact_and_taker_reaches_it():
    """40 YES $26.90 + 40 NO $11.10 = $38.00, $40 either way, +$2.00."""
    full = _inv(JEONG_LEE)
    assert full.total_cost() == D("38.00")
    assert full.payoff_vector() == {"YES": D("2.00"), "NO": D("2.00")}
    assert _dec(full, "0.27", side="NO") == (None, "no_unpaired_inventory")
    # the same position two NO contracts short: the taker buys exactly the
    # missing two at the fixture's own price and the floor rises to
    # $2.00 - $0.03 fee; settled net is the same on either outcome
    short = _inv(JEONG_LEE[:3] + [("NO", D("0.27"), D(8))])
    assert short.payoff_vector() == {"YES": D("2.54"), "NO": D("0.54")}
    dec, why = _dec(short, "0.27")
    assert why == "taker_complete"
    assert (dec["side"], dec["px"], dec["qty"]) == ("NO", D("0.27"), D(2))
    assert dec["fee"] == D("0.03")                 # 0.0695*2*0.27*0.73
    assert dec["payoff_after"] == {"YES": D("1.97"), "NO": D("1.97")}
    assert dec["floor_before"] == D("0.54")
    assert dec["floor_after"] == D("1.97")
    assert dec["locked_margin_usd"] == D("0.0850")     # 2*(1-.6725-.27)-.03
    short.add("NO", dec["px"], dec["qty"], dec["fee"])
    for outcome in (0, 1):
        e = W.economics(short, outcome)
        assert e["net"] == D("1.97") and e["residual_contracts"] == 0


def test_only_the_side_that_reduces_unpaired_inventory():
    inv = _inv([("YES", "0.48", 4), ("NO", "0.46", 1)])
    dec, _ = _dec(inv, "0.46")
    assert dec["side"] == "NO" and dec["qty"] == D(2)    # max_usd bound
    # the heavier side is never bought, whatever its price
    assert W.taker_completion(TC, W.PMUS, inv, {"YES": D("0.01")},
                              {"YES": D(100)})[1] == "ask_unknown"
    big = replace(TC, max_usd=D("100"))
    assert _dec(inv, "0.46", tc=big)[0]["qty"] == D(3)   # never > deficit
    assert _dec(inv, "0.46", qty="2", tc=big)[0]["qty"] == D(2)   # displayed
    assert _dec(inv, "0.46", tc=replace(big, clip=D(1)))[0]["qty"] == D(1)
    assert _dec(_inv([]), "0.46", side="NO") == (None,
                                                 "no_unpaired_inventory")


def test_price_cap_includes_the_fee_and_the_margin():
    inv = _inv([("YES", "0.48", 1)])
    # 0.48 + 0.49 + fee 0.02 = 0.99 <= 1.00 - 0.01
    dec, _ = _dec(inv, "0.49")
    assert dec["pair_cost_all_in"] == D("0.99")
    assert dec["locked_margin_usd"] == D("0.01")
    # one tick dearer: 1.00 > 0.99
    assert _dec(inv, "0.50") == (None, "pair_cost_above_cap")
    assert _dec(inv, "0.49", tc=replace(TC, min_margin=D("0.02"))) == \
        (None, "pair_cost_above_cap")
    assert _dec(inv, "0.49", tc=replace(TC, pair_cap=D("0.99"))) == \
        (None, "pair_cost_above_cap")
    # the limit, not the quote, is judged: one tick of slippage refuses
    assert _dec(inv, "0.49", tc=replace(TC, slippage_ticks=1)) == \
        (None, "pair_cost_above_cap")
    d2, _ = _dec(inv, "0.45", tc=replace(TC, slippage_ticks=1))
    assert d2["px"] == D("0.46")
    # the engine's own pair cap (ex fee) binds as well
    assert _dec(inv, "0.49", tc=replace(TC, gate_pair_cap=D("0.96"))) == \
        (None, "gate_pair_cap")
    assert _dec(inv, "0.48", tc=replace(TC, gate_pair_cap=D("0.96")))[0]


def test_a_loss_locking_completion_is_never_taken():
    """pair_cap may not exceed 1: a completion above par is refused even
    though it would raise the worst-case floor (the old floor-only rule
    with a negative floor bound admitted these)."""
    inv = _inv([("YES", "0.60", 2)])
    assert inv.floor() == D("-1.20")
    old = replace(W.CONFIG_D, per_market_usd=D(6), taker_floor_min=D(-1))
    book = W.Book(D("0.53"), D("0.55"), D(100), D(100))
    assert W._taker(old, W.PMUS, book, inv) == ("NO", D("0.47"), D(2))
    assert _dec(inv, "0.47") == (None, "pair_cost_above_cap")
    assert _dec(inv, "0.47", tc=replace(TC, pair_cap=D("1.10"))) == \
        (None, "config")
    assert _dec(inv, "0.47", tc=replace(TC, min_margin=D(0),
                                        pair_cap=D(1))) == \
        (None, "pair_cost_above_cap")


def test_floor_is_the_whole_inventory_with_resting_orders():
    inv = _inv([("YES", "0.48", 2), ("NO", "0.46", 1)])
    dec, _ = _dec(inv, "0.47")
    assert dec["floor_before"] == inv.floor() == D("-0.42")
    assert dec["floor_after"] == D("0.09")
    # a resting YES opener is assumed filled in the worst case, before and
    # after: the completion still has to raise that worst case
    rest = (("YES", D("0.47"), D(2)),)
    d2, _ = _dec(inv, "0.47", resting=rest)
    assert d2["floor_before"] == W.worst_floor(inv, list(rest), W.PMUS) \
        == D("-1.36")
    assert d2["floor_after"] == D("-0.85")
    assert _dec(inv, "0.47", tc=replace(TC, min_gain_usd=D("0.60"))) == \
        (None, "floor_gain_below_min")
    assert _dec(inv, "0.47", tc=replace(TC, per_market_usd=D("1.80"))) == \
        (None, "market_cap")


def test_unknown_inputs_refuse():
    inv = _inv([("YES", "0.48", 2)])
    f = W.taker_completion
    assert f(TC, W.PMUS, inv, {"NO": None}, {"NO": D(5)})[1] == "ask_unknown"
    assert f(TC, W.PMUS, inv, {"NO": D("0.40")}, {"NO": None})[1] == \
        "depth_unknown"
    assert f(TC, W.PMUS, inv, {"NO": D("0.40")}, {"NO": D(0)})[1] == "no_size"
    assert f(replace(TC, max_usd=None), W.PMUS, inv, {"NO": D("0.40")},
             {"NO": D(5)})[1] == "config"
    assert f(replace(TC, max_usd=D("0.30")), W.PMUS, inv, {"NO": D("0.40")},
             {"NO": D(5)})[1] == "no_size"
    assert f(TC, W.PMUS, inv, {"NO": D("0.995")}, {"NO": D(5)})[1] == \
        "px_bounds"


def test_no_reward_or_rebate_enters_the_decision():
    src = inspect.getsource(W.taker_completion).split('"""')[2]
    for bad in ("reward", "rebate", "os.environ", "getenv"):
        assert bad not in src, bad
    # the fee is the gross published one
    assert W.PMUS.taker_fee(D("0.27"), D(2)) == D("0.03")


def test_not_forcing_a_pair_the_maker_completion_keeps_resting():
    """Price-capped config in the replayed controller: when the taker is
    refused the deficit side still gets its patient maker completion, and
    an opener is never made conditional on a pair."""
    cfg = replace(W.CONFIG_C, open_pair_gate=False, qty=D(1), max_qty=D(1),
                  per_market_usd=D(5), max_unpaired_usd=D(1),
                  pair_cap=D("0.97"), taker_completion=True,
                  taker_pair_cap=D("1.00"), taker_min_margin=D("0.01"),
                  taker_max_usd=D("1.00"), taker_clip=D(1),
                  taker_gate_pair_cap=D("0.97"))
    none = {"YES": None, "NO": None}
    inv = _inv([("YES", "0.48", 1)])
    dear = W.Book(D("0.48"), D("0.50"), D(100), D(100))   # NO ask 0.52
    d = W.decide(cfg, W.PMUS, dear, inv, none)
    assert d.taker is None and d.quotes["NO"] is not None
    cheap = W.Book(D("0.52"), D("0.54"), D(100), D(100))  # NO ask 0.48
    d = W.decide(cfg, W.PMUS, cheap, inv, none)
    assert d.taker == ("NO", D("0.48"), D(1))
    # flat: both sides open, no taker, no pair requirement
    d = W.decide(cfg, W.PMUS, dear, _inv([]), none)
    assert d.taker is None and d.quotes["YES"] and d.quotes["NO"]
    # the price-capped fields default off: the published arm is unchanged
    assert W.Config().taker_pair_cap is None


# ---------------------------------------------------------------- config
def test_switches_default_off_and_need_the_order_gate():
    assert not W.acc_taker_complete_on({})
    assert not W.acc_taker_complete_on({W.ACC_TAKER_COMPLETE_ENV: "1"})
    assert not W.acc_taker_complete_on(
        {W.ACC_ENV: "YES", W.ACC_TAKER_COMPLETE_ENV: "1"})
    assert not W.acc_taker_complete_on(dict(GATE, **{
        W.ACC_TAKER_COMPLETE_ENV: "YES"}))
    assert W.acc_taker_complete_on(TAKER)
    assert W.TAKER_STAGE in M.COMPLETION_STAGES


@pytest.mark.parametrize("extra,why", [
    ({"SPORTS_ACC_TAKER_PAIR_CAP": ""}, "required:SPORTS_ACC_TAKER_PAIR_CAP"),
    ({"SPORTS_ACC_TAKER_MAX_USD": ""}, "required:SPORTS_ACC_TAKER_MAX_USD"),
    ({"SPORTS_ACC_TAKER_MAX_COUNT": ""},
     "required:SPORTS_ACC_TAKER_MAX_COUNT"),
    ({"SPORTS_ACC_TAKER_PAIR_CAP": "1.01"},
     "range:SPORTS_ACC_TAKER_PAIR_CAP"),
    ({"SPORTS_ACC_TAKER_PAIR_CAP": "0"}, "range:SPORTS_ACC_TAKER_PAIR_CAP"),
    ({"SPORTS_ACC_TAKER_MAX_USD": "1.01"}, "range:SPORTS_ACC_TAKER_MAX_USD"),
    ({"SPORTS_ACC_TAKER_MAX_COUNT": "21"},
     "range:SPORTS_ACC_TAKER_MAX_COUNT"),
    ({"SPORTS_ACC_TAKER_MAX_COUNT": "0"},
     "range:SPORTS_ACC_TAKER_MAX_COUNT"),
    ({"SPORTS_ACC_TAKER_MIN_MARGIN": "0"},
     "range:SPORTS_ACC_TAKER_MIN_MARGIN"),
    ({"SPORTS_ACC_TAKER_MIN_MARGIN": "0.5"},
     "range:SPORTS_ACC_TAKER_MIN_MARGIN"),
    ({"SPORTS_ACC_TAKER_MIN_GAIN_USD": "0"},
     "range:SPORTS_ACC_TAKER_MIN_GAIN_USD"),
    ({"SPORTS_ACC_TAKER_SLIPPAGE_TICKS": "3"},
     "range:SPORTS_ACC_TAKER_SLIPPAGE_TICKS"),
    ({"SPORTS_ACC_TAKER_MIN_MARGIN": "none"}, "taker_value_none"),
    ({"SPORTS_ACC_TAKER": "1"}, "unwired_flag:SPORTS_ACC_TAKER"),
])
def test_taker_config_fails_closed(extra, why):
    with pytest.raises(ValueError, match=why):
        W.order_gate_config(dict(TAKER, **extra))


def test_taker_config_values_and_bad_switch_value():
    tc = W.taker_complete_config(TAKER)
    assert (tc.pair_cap, tc.min_margin, tc.max_usd, tc.max_count,
            tc.min_gain_usd, tc.slippage_ticks) == \
        (D("1.00"), D("0.01"), D("1.00"), 3, D("0.01"), 0)
    with pytest.raises(Exception):
        W.taker_complete_config(dict(TAKER, SPORTS_ACC_TAKER_MAX_USD="abc"))
    # the taker flag alone is a valid order-gate config (no opening check)
    cfg = W.order_gate_config(TAKER)
    assert not cfg.reward_select and not cfg.taker_completion
    with pytest.raises(ValueError, match="bad_value"):
        W.order_gate_config(dict(GATE, SPORTS_ACC_REWARD_SELECT="1",
                                 SPORTS_ACC_REWARD_MAX_TARGET="10000",
                                 **{W.ACC_TAKER_COMPLETE_ENV: "YES"}))
    # without the taker flag the gate still needs an opening check
    with pytest.raises(ValueError, match="no_check_configured"):
        W.order_gate_config(GATE)


# ---------------------------------------------------------------- engine
def _held(e, v, bid="0.52", ask="0.54"):
    """2 YES held at 0.48; NO ask = 1 - bid."""
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.96", "NO": "0"}
    v.bid, v.ask = D(bid), D(ask)
    return mk


def _taker_orders(e):
    return [(o["side"], str(o["px"]), str(o["qty"]))
            for o in e.b.m(SLUG)["orders"].values() if o.get("stage") == STG]


def _norm(out):
    rows = []
    for ln in out.splitlines():
        if not ln.startswith("PMUS_TWO_SIDED "):
            rows.append(ln)
            continue
        r = json.loads(ln.split(" ", 1)[1])
        for k in ("t", "ms", "age_s", "placed_at"):
            r.pop(k, None)
        rows.append(json.dumps(r, sort_keys=True, default=str))
    return rows


def _run_script(e, v, capsys):
    """The same scripted sequence in every configuration: open, a fill on
    YES, the book moves so NO is cheap, more passes."""
    capsys.readouterr()
    e.step_market(SLUG)
    oid = next(k for k, o in v.orders.items() if o["open"])
    v.orders[oid].update(filled=D(2), open=False)
    e.step_market(SLUG)
    v.bid, v.ask = D("0.52"), D("0.54")
    for _ in range(3):
        e.step_market(SLUG)
    orders = [(o["side"], str(o["px"]), str(o["qty"]), o["open"])
              for o in v.orders.values()]
    book = json.dumps(e.b.m(SLUG), sort_keys=True, default=str)
    return orders, getattr(v, "taker", []), _norm(capsys.readouterr().out), \
        book


@pytest.fixture
def frozen(monkeypatch):
    """Deterministic clock so two runs log the same figures."""
    t = [1_800_000_000.0]

    def now():
        t[0] += 0.001
        return t[0]
    monkeypatch.setattr(M.time, "time", now)
    monkeypatch.setattr(M.time, "monotonic", now)
    monkeypatch.setattr(M, "now_iso", lambda: "T")
    return lambda: t.__setitem__(0, 1_800_000_000.0)


def test_flags_off_orders_and_log_are_identical(bb, monkeypatch, capsys,
                                                tmp_path, frozen):
    """Regression: with the flags off, and with every SPORTS_ACC_TAKER_*
    value set but a switch missing, the engine sends the same orders, books
    the same state and prints the same log, with the taker authorization
    on or off."""
    e, v, _ = bb

    def fresh():
        from tests.test_pmus_sports_two_sided import FakeVenue
        v2 = FakeVenue()
        v2.states = {}
        v2.bid, v2.ask = D("0.48"), D("0.50")
        n = len(list(tmp_path.iterdir()))
        e2 = M.Engine(v2, M.Book(tmp_path / ("b%d.json" % n)))
        e2.guard = None
        monkeypatch.setattr(e2, "rn1_directional_prob",
                            lambda slug: dict(e.rn1_directional_prob(slug)))
        return e2, v2
    runs = []
    for env, allow in (({}, False), ({}, True),
                       ({k: x for k, x in TAKER.items()
                         if k != W.ACC_ORDER_GATE_ENV}, True),
                       ({k: x for k, x in TAKER.items()
                         if k != W.ACC_ENV}, True),
                       ({k: x for k, x in TAKER.items()
                         if k != W.ACC_TAKER_COMPLETE_ENV and
                         k != W.ACC_ORDER_GATE_ENV}, True)):
        _env(monkeypatch, env)
        monkeypatch.setattr(M, "ALLOW_TAKER", allow)
        frozen()                                # same clock for every run
        e2, v2 = fresh()
        runs.append(_run_script(e2, v2, capsys))
    base = runs[0]
    assert base[0] and not base[1]              # it traded; nothing crossed
    assert "ACC_TAKER" not in "\n".join(base[2])
    for r in runs[1:]:
        assert r == base
    # the script does reach a state the taker acts on when fully switched on
    _env(monkeypatch, TAKER)
    frozen()
    e2, v2 = fresh()
    on = _run_script(e2, v2, capsys)
    assert on[1] == [("NO", D("0.48"))] and on != base


def test_flag_on_without_the_taker_authorization_nothing_crosses(
        bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, TAKER)
    monkeypatch.setattr(M, "ALLOW_TAKER", False)
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    _held(e, v)
    for _ in range(3):
        e.step_market(SLUG)
    assert not getattr(v, "taker", []) and not _taker_orders(e)
    out = capsys.readouterr().out
    assert '"reason":"taker_not_authorized"' in out
    # the maker completion is still quoted (not forced, not blocked)
    assert any(s == "NO" for s, _p, _q in resting(v))
    # the stage itself is refused at place() (here by the completion sizing
    # check, the maker bid already covers the imbalance) and by the final gate
    e.place(SLUG, "NO", D("0.48"), D(2), STG, post_only=False)
    assert "place_refused_" in capsys.readouterr().out
    assert e.final_gate(SLUG, "NO", D("0.48"), D(2), STG,
                        post_only=False) == "taker_not_authorized"
    assert not getattr(v, "taker", [])


def test_taker_authorization_without_the_flag_nothing_crosses(
        bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, GATE)                 # order gate on, taker flag off
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    _held(e, v)
    for _ in range(3):
        e.step_market(SLUG)
    assert not getattr(v, "taker", []) and not _taker_orders(e)
    e.place(SLUG, "NO", D("0.48"), D(2), STG, post_only=False)
    assert "place_refused_acc_taker" in capsys.readouterr().out
    assert not getattr(v, "taker", [])


def test_both_switches_the_completion_crosses_once_inside_the_cap(
        bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, TAKER)
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    _held(e, v)                              # NO ask 0.48
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert v.taker == [("NO", D("0.48"))]
    assert _taker_orders(e) == [("NO", "0.48", "2")]
    rows = [json.loads(ln.split(" ", 1)[1]) for ln in
            capsys.readouterr().out.splitlines()
            if '"kind":"ACC_TAKER_COMPLETE"' in ln]
    sub = [r for r in rows if r["decision"] == "submit"]
    assert len(sub) == 1
    r = sub[0]
    # 0.48 + 0.48 + fee 0.03 / 2 = 0.975 <= 0.99; floor -0.96 -> +0.05
    assert (r["side"], r["px"], r["qty"], r["fee_est_usd"]) == \
        ("NO", "0.48", "2", "0.03")
    assert D(r["pair_cost_all_in"]) == D("0.975")
    assert D(r["floor_before"]) == D("-0.96")
    assert D(r["floor_after"]) == D("0.05")
    assert D(r["locked_margin_usd"]) == D("0.05")
    assert "reward" not in json.dumps({k: x for k, x in r.items()
                                       if k != "label"})
    # IOC emulation: the unfilled remainder is cancelled by its exact id on
    # the next pass and the same opportunity is not retried
    oid = next(k for k, o in e.b.m(SLUG)["orders"].items()
               if o.get("stage") == STG)
    assert not v.orders[oid]["open"]
    for _ in range(3):
        e.step_market(SLUG)
    assert v.taker == [("NO", D("0.48"))]
    out = capsys.readouterr().out
    assert '"decision":"no_fill"' in out
    assert "same_unfilled_opportunity" in out


def test_a_filled_completion_pairs_the_inventory_and_stops(
        bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, TAKER)
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    mk = _held(e, v)
    e.step_market(SLUG)
    oid = next(k for k, o in mk["orders"].items() if o.get("stage") == STG)
    v.orders[oid].update(filled=D(2), open=False)
    for _ in range(4):
        e.step_market(SLUG)
    assert mk["pos"] == {"YES": "2", "NO": "2"}
    assert v.taker == [("NO", D("0.48"))]


def test_dear_completion_is_refused_and_the_maker_bid_stays(
        bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, TAKER)
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    _held(e, v, bid="0.48", ask="0.50")      # NO ask 0.52: pair 1.00 + fee
    for _ in range(3):
        e.step_market(SLUG)
    assert not getattr(v, "taker", []) and not _taker_orders(e)
    out = capsys.readouterr().out
    assert '"reason":"gate_pair_cap"' in out or \
        '"reason":"pair_cost_above_cap"' in out


def test_every_existing_gate_still_refuses(bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, TAKER)
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    mk = _held(e, v)
    # 1. submission lock
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    e.step_market(SLUG)
    assert not getattr(v, "taker", [])
    e.place(SLUG, "NO", D("0.48"), D(2), STG, post_only=False)
    assert "place_refused_submission_lock" in capsys.readouterr().out
    monkeypatch.delenv(M.SUBMISSION_LOCK_ENV)
    # 2. safety latch
    e.b.d["safety_latch"] = {"why": "test", "id": 1}
    e.step_market(SLUG)
    e.place(SLUG, "NO", D("0.48"), D(2), STG, post_only=False)
    assert "place_refused_safety_latch" in capsys.readouterr().out
    e.b.d.pop("safety_latch")
    # 3. final gate: the engine's own pair cap and clip
    dear = D(str(R.PAIR_CAP)) - D("0.48") + D("0.01")
    assert e.final_gate(SLUG, "NO", dear, D(2), STG,
                        post_only=False).startswith("pair_cost_above_cap")
    assert e.final_gate(SLUG, "NO", D("0.48"), D(50), STG,
                        post_only=False).startswith("size_above_maximum")
    # 4. completion sizing: never more than the unpaired quantity
    e.place(SLUG, "NO", D("0.48"), D(5), STG, post_only=False)
    assert _taker_orders(e) == [("NO", "0.48", "2")]
    assert not getattr(v, "taker", [])[1:]
    # 5. a volatility pause declines the taker
    for o in v.orders.values():
        o["open"] = False
    for o in mk["orders"].values():
        o["open"] = False
    assert M.Engine._acc_taker_pass(e, SLUG, mk, {"min_qty": D(1)},
                                    D("0.52"), D("0.54"), D("0.01"),
                                    "vol_pause", 1.0) is False


def test_campaign_count_and_per_order_notional_bound(bb, monkeypatch,
                                                     capsys):
    e, v, _ = bb
    _env(monkeypatch, dict(TAKER, SPORTS_ACC_TAKER_MAX_COUNT="1"))
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    mk = _held(e, v)
    mk["pos"]["YES"], mk["cost"]["YES"] = "5", "2.40"
    e.step_market(SLUG)
    # $1.00 per taker order, fee included: 2 contracts, not 5
    assert _taker_orders(e) == [("NO", "0.48", "2")]
    e.step_market(SLUG)
    v.bid, v.ask = D("0.53"), D("0.55")      # a new, cheaper opportunity
    for _ in range(3):
        e.step_market(SLUG)
    assert len(v.taker) == 1
    assert '"reason":"max_count"' in capsys.readouterr().out


def test_misconfigured_taker_is_inert_and_refuses_new_exposure(
        bb, monkeypatch, capsys):
    e, v, _ = bb
    _env(monkeypatch, dict(TAKER, SPORTS_ACC_TAKER_MAX_USD=""))
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    assert M.Engine.acc_open_gate(e, SLUG, e.b.m(SLUG), "YES",
                                  "0.48").startswith("acc_open:error:")
    _held(e, v)
    for _ in range(2):
        e.step_market(SLUG)
    assert not getattr(v, "taker", []) and not _taker_orders(e)
    boot = M.safeguards_cfg()
    assert boot["acc_order_gate"]["config_error"].startswith("required:")
    assert boot["acc_taker_complete"]["armed"] is False


def test_boot_read_back(monkeypatch):
    _env(monkeypatch, {})
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    assert "acc_taker_complete" not in M.safeguards_cfg()
    _env(monkeypatch, TAKER)
    b = M.safeguards_cfg()
    assert b["acc_taker_complete"]["armed"] is True
    assert b["acc_order_gate"]["taker"] == "completion_only"
    assert b["acc_order_gate"]["taker_complete"] == {
        "pair_cap": "1.00", "min_margin": "0.01", "max_usd": "1.00",
        "max_count": 3, "min_gain_usd": "0.01", "slippage_ticks": 0,
        "stage": STG,
        "needs": "PMUS_TWO_SIDED_ALLOW_TAKER=1 (separate authorization)"}
    monkeypatch.setattr(M, "ALLOW_TAKER", False)
    b = M.safeguards_cfg()["acc_taker_complete"]
    assert b["armed"] is False and b["allow_taker"] is False


def test_wiring_adds_no_transport_and_no_new_authority():
    body = inspect.getsource(M.Engine._acc_taker_pass).split('"""')[2]
    # the only way out is Engine.place and the exact-id cancel
    for bad in ("micro.", "self.t.", "self.v.place", "request(", "RN1.QTY",
                "PILOT_LOSS", "TOTAL_SPEND", "os.environ", "setenv"):
        assert bad not in body, bad
    assert body.count("self.place(") == 1
    assert "post_only=False" in body and "ALLOW_TAKER" in body
    src = open(M.__file__).read()
    assert src.count("Engine._acc_taker_pass(") == 1
    assert src.count("WWM.acc_taker_complete_on()") == 4
    assert R.PAIR_CAP <= 1
