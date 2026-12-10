"""Default-OFF model-minus-mid edge guard on DACC OPEN/EXTEND candidates.

Config parsing is fail-closed: a present but garbage / negative / non-finite
edge value (or a shadow value other than ON) stops accumulation with
DACC_EDGE_CONFIG_INVALID. Unset, empty or 0 = OFF.
"""
from __future__ import annotations

import json

import pytest

from src import l5_btc5m_dynamic_accum as DA
from tests.test_l5_btc5m_dynamic_accum import (  # noqa: F401
    _env, run, places, tr, UPV, NEG)

STATES = [
    dict(), dict(p="0.80"), dict(p="0.30"), dict(val=NEG),
    dict(inv={"DOWN": {"qty": "1", "cost": "0.38"}}, p="0.80"),
    dict(inv={"UP": {"qty": "1", "cost": "0.60"}}, p="0.90"),
    dict(book={"bid": "0.20", "ask": "0.25", "age_s": 0.1}, p="0.50",
         val=DA.FixedValuation({"UP": "0.40", "DOWN": "0.70"})),
]


@pytest.fixture(autouse=True)
def _edge_env(monkeypatch):
    monkeypatch.delenv(DA.EDGE_ENV, raising=False)
    monkeypatch.delenv(DA.EDGE_SHADOW_ENV, raising=False)
    monkeypatch.delenv(DA.SHRINK_ENV, raising=False)
    monkeypatch.delenv(DA.ADVERSE_TICKS_ENV, raising=False)
    monkeypatch.delenv(DA.ADVERSE_WINDOW_ENV, raising=False)
    DA.TRACKER.reset()
    yield


def _dump(r):
    return json.dumps(r, sort_keys=True, default=str)


@pytest.mark.parametrize("st", STATES)
@pytest.mark.parametrize("off", [None, "", "0", "0.00"])
def test_off_parity(monkeypatch, st, off):
    base = _dump(run(**st))
    if off is not None:
        monkeypatch.setenv(DA.EDGE_ENV, off)
    assert _dump(run(**st)) == base
    monkeypatch.delenv(DA.EDGE_ENV, raising=False)
    monkeypatch.setenv(DA.EDGE_SHADOW_ENV, "ON")   # shadow alone: no-op
    assert _dump(run(**st)) == base


def _up(r):
    return [c for c in tr(r)["candidates"] if c["side"] == "UP"][0]


def test_on_blocks_high_edge_extend(monkeypatch):
    monkeypatch.setenv(DA.EDGE_ENV, "0.05")
    r = run(inv={"UP": {"qty": "1", "cost": "0.60"}}, p="0.80")
    assert not places(r)
    c = _up(r)
    assert c["why"] == "DACC_MODEL_MID_EDGE"
    assert c["model_mid_edge"] == "0.19"


def test_on_blocks_high_edge_open(monkeypatch):
    monkeypatch.setenv(DA.EDGE_ENV, "0.05")
    assert not places(run(p="0.80"))


def test_on_allows_low_edge_extend(monkeypatch):
    st = dict(inv={"UP": {"qty": "1", "cost": "0.60"}}, p="0.63")
    base = places(run(**st))
    monkeypatch.setenv(DA.EDGE_ENV, "0.05")
    r = run(**st)
    assert places(r) == base and base
    assert _up(r)["model_mid_edge"] == "0.02"


def test_on_never_blocks_completion(monkeypatch):
    st = dict(inv={"DOWN": {"qty": "2", "cost": "0.76"}}, p="0.95")
    base = places(run(**st))
    monkeypatch.setenv(DA.EDGE_ENV, "0.01")
    r = run(**st)
    assert base and places(r) == base and base[0]["side"] == "UP"
    assert tr(r)["role"] == "COMPLETE"
    assert "model_mid_edge" not in _up(r)


def test_on_unreadable_mid_fails_closed(monkeypatch):
    monkeypatch.setattr(DA, "_side_mid", lambda a, b: None)
    base = places(run())
    assert base
    monkeypatch.setenv(DA.EDGE_ENV, "0.05")
    r = run()
    assert not places(r)
    assert _up(r)["why"] == "DACC_MID_UNREADABLE"


def test_shadow_logs_would_block_but_places(monkeypatch):
    st = dict(inv={"UP": {"qty": "1", "cost": "0.60"}}, p="0.80")
    base = places(run(**st))
    monkeypatch.setenv(DA.EDGE_ENV, "0.05")
    monkeypatch.setenv(DA.EDGE_SHADOW_ENV, "ON")
    r = run(**st)
    assert base and places(r) == base
    assert _up(r)["would_block"] == "DACC_MODEL_MID_EDGE"


@pytest.mark.parametrize("env,val", [
    (DA.EDGE_ENV, "-0.05"), (DA.EDGE_ENV, "abc"), (DA.EDGE_ENV, "NaN"),
    (DA.EDGE_ENV, "Infinity"), (DA.EDGE_SHADOW_ENV, "on"),
    (DA.EDGE_SHADOW_ENV, "1")])
def test_bad_values_fail_closed(monkeypatch, env, val):
    if env == DA.EDGE_SHADOW_ENV:
        monkeypatch.setenv(DA.EDGE_ENV, "0.05")
    monkeypatch.setenv(env, val)
    r = run()
    assert not places(r)
    assert tr(r)["why"] == "DACC_EDGE_CONFIG_INVALID"


# ------------------------------------------------ model-mid shrink option
from decimal import Decimal as D  # noqa: E402

from tests.test_l5_btc5m_dynamic_accum import fill  # noqa: E402


class PVal(DA.Valuation):
    """Value = the side's p from ctx (so the shrink is observable)."""
    name = "PFIX"

    def value(self, side, price, ctx):
        return ctx["p_up"] if side == "UP" else 1 - ctx["p_up"]


PV = PVal()


def test_shrink_repeated_adds_while_ev_positive(monkeypatch):
    monkeypatch.setenv(DA.SHRINK_ENV, "0.5")
    inv, sides = {}, []
    for _ in range(3):              # p'=.705 vs bid .60: EV +.105
        r = run(inv=inv, val=PV, p="0.80")
        (o,) = places(r)
        sides.append(o["side"])
        assert D(_up(r)["shrunk_p_up"]) == D("0.705")
        inv = fill(inv, o)
    assert sides == ["UP"] * 3 and tr(r)["role"] == "EXTEND"


def test_shrink_stops_then_resumes(monkeypatch):
    inv = {"UP": {"qty": "1", "cost": "0.60"}}
    assert places(run(inv=inv, val=PV, p="0.66"))       # OFF: EV .06
    monkeypatch.setenv(DA.SHRINK_ENV, "0.9")            # p'=.615 EV .015
    assert places(run(inv=inv, val=PV, p="0.66"))
    r = run(inv=inv, val=PV, p="0.62")                  # p'=.611 EV .011
    assert places(r)
    r = run(inv=inv, val=PV, p="0.60")                  # p'=.609 EV .009
    assert all(o["side"] == "DOWN" for o in places(r))  # completion only
    assert _up(r)["why"] == "DACC_EV_NOT_POSITIVE"
    assert places(run(inv=inv, val=PV, p="0.90"))       # p'=.639 resumes


def test_shrink_w1_pure_mid(monkeypatch):
    monkeypatch.setenv(DA.SHRINK_ENV, "1")
    r = run(val=PV, p="0.99")
    assert D(_up(r)["shrunk_p_up"]) == D("0.61")


def test_shrink_never_touches_completion(monkeypatch):
    st = dict(inv={"DOWN": {"qty": "2", "cost": "0.76"}}, val=PV, p="0.95")
    base = places(run(**st))
    monkeypatch.setenv(DA.SHRINK_ENV, "1")
    r = run(**st)
    assert base and places(r) == base and tr(r)["role"] == "COMPLETE"
    assert "shrunk_p_up" not in _up(r)


def test_shrink_unreadable_mid_fails_closed(monkeypatch):
    monkeypatch.setattr(DA, "_side_mid", lambda a, b: None)
    monkeypatch.setenv(DA.SHRINK_ENV, "0.5")
    r = run(val=PV, p="0.80")
    assert not places(r) and _up(r)["why"] == "DACC_MID_UNREADABLE"


def test_shrink_stale_p_unchanged(monkeypatch):
    base = _dump(run(val=PV, p="0.80", age=999.0))
    monkeypatch.setenv(DA.SHRINK_ENV, "0.5")
    assert _dump(run(val=PV, p="0.80", age=999.0)) == base
    assert tr(run(val=PV, p="0.80", age=999.0))["why"] == "DACC_P_STALE"


def test_both_options_refuse_open_extend_allow_completion(monkeypatch):
    monkeypatch.setenv(DA.SHRINK_ENV, "0.5")
    monkeypatch.setenv(DA.EDGE_ENV, "0.05")
    r = run(val=PV, p="0.63")
    assert not places(r)
    assert _up(r)["why"] == "DACC_GUARD_CONFIG_CONFLICT"
    st = dict(inv={"DOWN": {"qty": "2", "cost": "0.76"}}, val=PV, p="0.95")
    assert tr(run(**st))["role"] == "COMPLETE"


@pytest.mark.parametrize("val", ["-0.1", "1.5", "x", "NaN"])
def test_shrink_bad_values_fail_closed(monkeypatch, val):
    monkeypatch.setenv(DA.SHRINK_ENV, val)
    r = run(val=PV, p="0.80")
    assert not places(r) and tr(r)["why"] == "DACC_EDGE_CONFIG_INVALID"


def test_decide_logged_state_matches_live(monkeypatch):
    from tests.test_l5_btc5m_dynamic_accum import BOOK, ROOMY, ARM
    st = dict(book=BOOK, t_in_window_s=60.0,
              inventory={"UP": {"qty": "1", "cost": "0.60"}}, resting=[],
              params=ROOMY, p_up="0.80", p_age_s=1.0, loss_room_usd="5.00",
              accumulation=ARM, valuation=PV, cfg=None)
    env = {DA.SHRINK_ENV: "0.5"}
    monkeypatch.setenv(DA.SHRINK_ENV, "0.5")
    live = run(inv=st["inventory"], val=PV, p="0.80")
    off = DA.decide_logged_state(st, env)
    assert off["orders"] == live["orders"]
    assert tr(off) == tr(live)
    bad = DA.decide_logged_state(st, {DA.EDGE_ENV: "junk"})
    assert tr(bad)["why"] == "DACC_EDGE_CONFIG_INVALID"


# ------------------------------------------------ adverse-move cancel
from src import l5_btc5m_controller as C  # noqa: E402


def bk(bid, ask):
    return {"bid": bid, "ask": ask, "age_s": 0.1}


def mine_on(o, oid="a1"):
    return {"id": oid, "side": o["side"], "price": str(o["price"]),
            "qty": str(o["qty"]), "age_s": 1, "reason": C.ACCUM_REASON}


def _adv(monkeypatch, k="2", w="20"):
    monkeypatch.setenv(DA.ADVERSE_TICKS_ENV, k)
    monkeypatch.setenv(DA.ADVERSE_WINDOW_ENV, w)


def test_adverse_cancel_fires(monkeypatch):
    _adv(monkeypatch)
    (o,) = places(DA.accumulate(**_args(book=bk("0.60", "0.62")), now_s=0))
    assert o["side"] == "UP"
    r = DA.accumulate(**_args(book=bk("0.57", "0.59"), rest=[mine_on(o)]),
                      now_s=5)
    cancels = [x for x in r["orders"] if x["op"] == "CANCEL"]
    assert cancels == [{"op": "CANCEL", "id": "a1",
                        "reason": "ACCUM_ADVERSE"}]
    assert _up(r)["why"] == "DACC_ADVERSE_CANCEL"
    assert tr(r)["dacc_variant"] == "ADV2T20S"
    r = DA.accumulate(**_args(book=bk("0.57", "0.59")), now_s=6)
    assert _up(r)["why"] == "DACC_ADVERSE_MOVE"
    assert not [x for x in places(r) if x["side"] == "UP"]


def test_no_cancel_on_favourable_move(monkeypatch):
    _adv(monkeypatch)
    (o,) = places(DA.accumulate(**_args(book=bk("0.60", "0.62")), now_s=0))
    r = DA.accumulate(**_args(book=bk("0.63", "0.65"), rest=[mine_on(o)]),
                      now_s=5)
    assert not [x for x in r["orders"] if x.get("reason") ==
                "ACCUM_ADVERSE"]


def test_recovery_after_stability(monkeypatch):
    _adv(monkeypatch)
    DA.accumulate(**_args(book=bk("0.60", "0.62")), now_s=0)
    r = DA.accumulate(**_args(book=bk("0.57", "0.59")), now_s=5)
    assert _up(r)["why"] == "DACC_ADVERSE_MOVE"
    r = DA.accumulate(**_args(book=bk("0.57", "0.59")), now_s=20)
    assert _up(r)["why"] == "DACC_ADVERSE_MOVE"
    r = DA.accumulate(**_args(book=bk("0.57", "0.59")), now_s=41)
    assert _up(r)["why"] != "DACC_ADVERSE_MOVE"
    assert [x for x in places(r) if x["side"] == "UP"]


def test_adverse_completion_untouched(monkeypatch):
    _adv(monkeypatch)
    inv = {"DOWN": {"qty": "2", "cost": "0.76"}}
    DA.accumulate(**_args(book=bk("0.60", "0.62"), inv=inv, p="0.95"),
                  now_s=0)
    o = {"side": "UP", "price": D("0.57"), "qty": D("1")}
    r = DA.accumulate(**_args(book=bk("0.57", "0.59"), inv=inv, p="0.95",
                             rest=[mine_on(o)]), now_s=5)
    assert not [x for x in r["orders"] if x.get("reason") ==
                "ACCUM_ADVERSE"]
    r = DA.accumulate(**_args(book=bk("0.57", "0.59"), inv=inv, p="0.95"),
                      now_s=6)
    assert [x for x in places(r) if x["side"] == "UP"]


def test_adverse_composes_with_shrink_and_edge(monkeypatch):
    _adv(monkeypatch)
    monkeypatch.setenv(DA.SHRINK_ENV, "0.5")
    r = DA.accumulate(**_args(book=bk("0.60", "0.62"), val=PV, p="0.80"),
                      now_s=0)
    assert places(r) and tr(r)["dacc_variant"] == "SHRINK0.5+ADV2T20S"
    monkeypatch.delenv(DA.SHRINK_ENV)
    monkeypatch.setenv(DA.EDGE_ENV, "0.05")
    r = DA.accumulate(**_args(book=bk("0.60", "0.62"), p="0.63"), now_s=1)
    assert tr(r)["dacc_variant"] == "EDGE0.05+ADV2T20S" and places(r)


@pytest.mark.parametrize("st", STATES)
def test_adverse_off_parity(monkeypatch, st):
    base = _dump(run(**st))
    monkeypatch.setenv(DA.ADVERSE_TICKS_ENV, "0")
    monkeypatch.setenv(DA.ADVERSE_WINDOW_ENV, "20")
    assert _dump(run(**st)) == base
    assert "dacc_variant" not in tr(run(**st))


@pytest.mark.parametrize("k,w", [("-1", ""), ("x", ""), ("1.5", ""),
                                 ("2", "0"), ("2", "abc")])
def test_adverse_bad_values_fail_closed(monkeypatch, k, w):
    monkeypatch.setenv(DA.ADVERSE_TICKS_ENV, k)
    monkeypatch.setenv(DA.ADVERSE_WINDOW_ENV, w)
    assert tr(run())["why"] == "DACC_EDGE_CONFIG_INVALID"


def _args(book, inv=None, rest=(), val=UPV, p="0.60"):
    from tests.test_l5_btc5m_dynamic_accum import ROOMY, ARM
    return dict(res={"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": [],
                     "evaluation": {}},
                book=book, t_in_window_s=60.0, inventory=dict(inv or {}),
                resting=list(rest), params=ROOMY, p_up=p, p_age_s=1.0,
                loss_room_usd="5.00", accumulation=ARM, valuation=val)
