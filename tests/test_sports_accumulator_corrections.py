"""Sports accumulator corrections (dev/sports-accumulator-corrections):
every correction is off by default, pure, and has no order path."""
import pathlib
from dataclasses import replace
from decimal import Decimal as D

import pytest

from src import sports_winwin_maker as W
from src import sports_winwin_shadow as S

NONE = {"YES": None, "NO": None}
BOOK = W.Book(D("0.50"), D("0.52"), D(8000), D(8000))
ACC = replace(W.CONFIG_C, open_pair_gate=False, qty=D(2), max_qty=D(4),
              per_market_usd=D(6), max_unpaired_usd=D(1))


def _inv(y=0, n=0, py="0.48", pn="0.46"):
    inv = W.Inventory()
    if y:
        inv.add("YES", D(py), D(y))
    if n:
        inv.add("NO", D(pn), D(n))
    return inv


def test_defaults_leave_existing_configs_unchanged():
    c = W.Config()
    assert c.open_pair_gate and c.max_unpaired_usd is None
    assert c.open_min_edge_ticks is None and c.open_min_depth is None
    assert c.skew_ticks_per_clip == 0 and c.skew_withdraw_clips is None
    assert c.place_mode == "back" and c.requote_min_s == 0.0
    assert not c.taker_completion and c.taker_floor_min == 0
    assert not c.reward_select
    d = W.decide(W.CONFIG_C, W.PMUS, BOOK, W.Inventory(), NONE)
    assert d.quotes == {"YES": (D("0.48"), D(5)), "NO": (D("0.46"), D(5))}


def test_flags_off_by_default_and_envelope_not_widened():
    assert not W.acc_enabled({}) and not W.acc_enabled({W.ACC_ENV: "1"})
    c = W.accumulator_config({})
    assert c == replace(ACC, name="ACC")
    # every correction flag on: size / risk fields are still the envelope
    env = {k: "1" for k in W.ACC_FLAGS}
    c2 = W.accumulator_config(env)
    for f in ("qty", "max_qty", "per_market_usd", "max_unpaired_usd",
              "max_loss_usd", "max_imbalance"):
        assert getattr(c2, f) == getattr(c, f)
    assert c2.taker_completion and c2.reward_select


def test_env_bad_value_fails_closed():
    with pytest.raises(Exception):
        W.accumulator_config({"SPORTS_ACC_QTY": "abc"})
    with pytest.raises(ValueError):
        W.accumulator_config({"SPORTS_ACC_QTY": "NaN"})
    with pytest.raises(ValueError):
        W.accumulator_config({"SPORTS_ACC_EXEC": "1",
                              "SPORTS_ACC_PLACE_MODE": "cross"})


def test_opening_leg_not_gated_on_reachable_pair():
    # 1-tick market at a half-cent venue tick: quoted pair 0.97 > 0.96
    v = replace(W.PMUS, tick=D("0.005"))
    b = W.Book(D("0.50"), D("0.51"))
    gated = W.decide(W.CONFIG_C, v, b, W.Inventory(), NONE)
    assert gated.why == {"YES": "pair_cap", "NO": "pair_cap"}
    free = W.decide(ACC, v, b, W.Inventory(), NONE)
    assert free.quotes["YES"] is not None and free.quotes["NO"] is not None


def test_unpaired_cap_sizes_down_and_stops_surplus_side():
    d = W.decide(ACC, W.PMUS, W.Book(D("0.70"), D("0.72")), W.Inventory(), NONE)
    assert d.quotes["YES"] == (D("0.68"), D(1))      # 2 x 0.68 > $1 -> 1
    assert d.quotes["NO"] == (D("0.26"), D(2))
    d = W.decide(ACC, W.PMUS, BOOK, _inv(y=2), NONE)  # $0.96 unpaired held
    assert d.quotes["YES"] is None and d.why["YES"] in ("unpaired_cap",
                                                        "surplus_side")
    assert d.quotes["NO"] is not None                 # completion not capped


def test_open_select_overpriced_vs_fair():
    c = replace(ACC, open_min_edge_ticks=0)
    # no fair -> fail closed
    d = W.decide(c, W.PMUS, BOOK, W.Inventory(), NONE)
    assert d.why == {"YES": "open_no_fair", "NO": "open_no_fair"}
    # fair YES 0.45: the YES bid 0.48 is overpriced, the NO bid 0.46 is cheap
    b = replace(BOOK, fair_yes=D("0.45"), fair_age_s=2.0)
    d = W.decide(c, W.PMUS, b, W.Inventory(), NONE)
    assert d.why["YES"] == "open_overpriced" and d.quotes["NO"] is not None
    # stale fair -> fail closed
    b = replace(BOOK, fair_yes=D("0.45"), fair_age_s=99.0)
    assert W.decide(c, W.PMUS, b, W.Inventory(), NONE).why["NO"] == "open_no_fair"
    # the deficit (completion) side is never blocked by opening selection
    d = W.decide(c, W.PMUS, BOOK, _inv(y=2), NONE)
    assert d.quotes["NO"] is not None


def test_open_select_depth_spread_sport_time():
    thin = replace(BOOK, yes_bid_qty=D(900))
    c = replace(ACC, open_min_depth=D(5000))
    assert W.decide(c, W.PMUS, thin, W.Inventory(), NONE).why["YES"] == "open_depth"
    assert W.decide(c, W.PMUS, W.Book(D("0.50"), D("0.52")), W.Inventory(),
                    NONE).why["YES"] == "open_depth"          # unknown depth
    assert W.decide(c, W.PMUS, BOOK, W.Inventory(), NONE).quotes["YES"]
    c = replace(ACC, open_min_spread_ticks=3)
    assert W.decide(c, W.PMUS, BOOK, W.Inventory(), NONE).why["YES"] == \
        "open_spread_tight"
    c = replace(ACC, open_sports=("nba",))
    assert W.decide(c, W.PMUS, replace(BOOK, sport="cfb"), W.Inventory(),
                    NONE).why["YES"] == "open_sport"
    c = replace(ACC, open_min_to_start_s=600.0)
    assert W.decide(c, W.PMUS, replace(BOOK, to_start_s=-5.0), W.Inventory(),
                    NONE).why["YES"] == "open_time_to_start"
    assert W.decide(c, W.PMUS, replace(BOOK, to_start_s=900.0), W.Inventory(),
                    NONE).quotes["YES"]


def test_skew_shifts_prices_and_withdraws_surplus():
    big = replace(ACC, max_unpaired_usd=None, per_market_usd=D(12))
    inv = _inv(y=2)
    plain = W.decide(big, W.PMUS, BOOK, inv, NONE)
    skew = W.decide(replace(big, skew_ticks_per_clip=1), W.PMUS, BOOK, inv, NONE)
    assert skew.quotes["YES"][0] == plain.quotes["YES"][0] - D("0.01")
    assert skew.quotes["NO"][0] >= plain.quotes["NO"][0]
    assert skew.quotes["NO"][0] < W.side_ask(BOOK, "NO")       # never crosses
    wd = W.decide(replace(big, skew_withdraw_clips=1), W.PMUS, BOOK, inv, NONE)
    assert wd.quotes["YES"] is None and wd.why["YES"] == "skew_withdraw"
    # the lean never lifts the completion above the pair cap
    cap = big.pair_cap - inv.avg("YES")
    lean = W.decide(replace(big, skew_ticks_per_clip=5), W.PMUS,
                    W.Book(D("0.40"), D("0.60")), inv, NONE)
    assert lean.quotes["NO"][0] <= max(cap, D("0.38"))


def test_place_modes_never_cross():
    wide = W.Book(D("0.50"), D("0.54"), D(3000), D(3000))
    for mode, yes_px in (("back", D("0.48")), ("join", D("0.50")),
                         ("improve", D("0.51"))):
        d = W.decide(replace(ACC, place_mode=mode), W.PMUS, wide,
                     W.Inventory(), NONE)
        assert d.quotes["YES"][0] == yes_px < wide.yes_ask
    tight = W.Book(D("0.50"), D("0.51"), D(3000), D(3000))
    d = W.decide(replace(ACC, place_mode="improve"), W.PMUS, tight,
                 W.Inventory(), NONE)
    assert d.quotes["YES"][0] == D("0.50")              # cannot improve: join
    # queue-aware join: long queue -> improve when possible, else stay back
    q = replace(ACC, place_mode="join", queue_max_ahead=D(1000))
    assert W.decide(q, W.PMUS, wide, W.Inventory(), NONE).quotes["YES"][0] \
        == D("0.51")
    assert W.decide(q, W.PMUS, tight, W.Inventory(), NONE).quotes["YES"][0] \
        == D("0.48")
    with pytest.raises(ValueError):
        W.decide(replace(ACC, place_mode="cross"), W.PMUS, wide,
                 W.Inventory(), NONE)


def test_requote_cadence():
    c = replace(ACC, requote_min_s=15.0)
    cur, want = (D("0.48"), D(2)), (D("0.49"), D(2))
    assert W.keep_resting(c, cur, want, 5.0)            # too young to chase
    assert not W.keep_resting(c, cur, want, 20.0)
    assert not W.keep_resting(c, cur, None, 1.0)        # withdrawal: at once
    assert W.keep_resting(c, cur, (D("0.48"), D(3)), 99.0)   # same price
    assert not W.keep_resting(ACC, cur, want, 0.0)      # default: no dwell
    assert W.keep_resting(ACC, None, None, 0.0)


def test_taker_only_when_floor_improves_net_of_fee():
    lone = _inv(y=2, py="0.40")                         # floor -0.80
    c = replace(ACC, taker_completion=True)
    # NO ask 0.50: pair 0.90 + fee -> floor rises above 0 -> taker
    d = W.decide(c, W.PMUS, W.Book(D("0.50"), D("0.52"), D(50), D(50)), lone, NONE)
    assert d.taker == ("NO", D("0.50"), D(2))
    x = lone.copy()
    x.add("NO", D("0.50"), D(2), W.PMUS.taker_fee(D("0.50"), D(2)))
    assert x.fees == D("0.03") and x.floor() > 0 > lone.floor()
    # NO ask 0.62: pair 1.02 -> floor after < 0 -> refused at the default
    b = W.Book(D("0.38"), D("0.40"), D(50), D(50))
    assert W.decide(c, W.PMUS, b, lone, NONE).taker is None
    # a negative floor bound admits it ONLY as a bounded-loss completion
    d = W.decide(replace(c, taker_floor_min=D("-1")), W.PMUS, b, lone, NONE)
    assert d.taker == ("NO", D("0.62"), D(2))
    # off by default
    assert W.decide(ACC, W.PMUS, W.Book(D("0.50"), D("0.52"), D(50), D(50)),
                    lone, NONE).taker is None


def test_reward_selection_is_a_filter_not_money():
    c = replace(ACC, reward_select=True, reward_max_target=D(10000))
    assert W.decide(c, W.PMUS, BOOK, W.Inventory(), NONE).why["YES"] == \
        "reward_no_programme"
    big = replace(BOOK, reward_target=D(86000))
    assert W.decide(c, W.PMUS, big, W.Inventory(), NONE).why["YES"] == \
        "reward_target_unrealistic"
    ok = replace(BOOK, reward_target=D(4800))
    d = W.decide(c, W.PMUS, ok, W.Inventory(), NONE)
    assert d.quotes["YES"] is not None
    c2 = replace(c, reward_min_share=D("0.01"))
    assert W.decide(c2, W.PMUS, ok, W.Inventory(), NONE).why["YES"] == \
        "reward_share"                                  # 2 / 8002 < 1%
    # no reward figure ever enters the economics
    e = W.economics(_inv(y=2, n=2), 1)
    assert "reward" not in " ".join(e).lower()
    assert e["net"] == D(2) - D("0.96") - D("0.92")


def test_shadow_logs_acc_only_when_enabled_and_never_mutates():
    mk = {"pos": {"YES": "2", "NO": "0"}, "cost": {"YES": "0.96", "NO": "0"},
          "orders": {}}
    bbo = {"bid": "0.50", "ask": "0.52"}
    calls = []
    S.shadow_pass("aec-x", mk, bbo, lambda k, **kw: calls.append(kw),
                  env={S.ENV: "1"})
    assert "ACC" not in calls[0]["configs"]
    S.shadow_pass("aec-x", mk, bbo, lambda k, **kw: calls.append(kw),
                  env={S.ENV: "1", W.ACC_ENV: "YES",
                       "SPORTS_ACC_OPEN_SELECT": "1",
                       "SPORTS_ACC_OPEN_MIN_EDGE_TICKS": "0"})
    acc = calls[1]["configs"]["ACC"]
    assert acc["quotes"]["YES"] is None and acc["quotes"]["NO"] is not None
    assert mk["orders"] == {} and mk["pos"] == {"YES": "2", "NO": "0"}
    # a broken variable never raises into the engine
    S.shadow_pass("aec-x", mk, bbo, lambda k, **kw: calls.append(kw),
                  env={S.ENV: "1", W.ACC_ENV: "YES", "SPORTS_ACC_QTY": "x"})
    assert len(calls) == 2


def test_no_order_path_and_engine_reads_only_the_opening_gate():
    mod = pathlib.Path("src/sports_winwin_maker.py").read_text()
    for bad in ("import requests", "submit", "post_order", "cancel_order",
                "transport", "aiohttp"):
        assert bad not in mod
    # the engine reads the accumulator only through the refuse-only opening
    # gate (tests/test_sports_acc_order_gate.py) and, since
    # dev/sports-taker-completion, the pure selective taker-completion
    # decision (tests/test_sports_acc_taker_completion.py; default OFF and
    # inert without the engine's own taker authorization): never decide(),
    # never a maker quote from the controller
    import re
    eng = pathlib.Path("src/pmus_sports_two_sided.py").read_text()
    assert "accumulator_config" not in eng and "WWM.decide" not in eng
    assert "WWM._taker" not in eng
    assert set(re.findall(r"WWM\.(\w+)", eng)) == {
        "acc_order_gate_on", "order_gate_config", "order_gate_boot",
        "open_refusal", "PMUS",
        "acc_taker_complete_on", "taker_complete_config", "taker_completion",
        "TAKER_STAGE", "Inventory", "Venue"}
