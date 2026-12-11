"""L5_BTC5M_FALLING_SELECT: default-off selective waiver of the
DACC_SIDE_FALLING guard (OFF byte-identical, SHADOW log-only, ON capped)."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_deterioration as DET
from src import l5_btc5m_dynamic_accum as DA
from tests import fixtures_btc5m_accum_golden_gen as G

REC = {"ok": True, "gate": "ON", "age_s": 2.0}
ARM = {"mode": "ALTERNATE", "arm": "ACCUMULATION", "on": True, "recorder": REC}
ROOMY = C.Params(**dict(G.STRADDLE, clip_usd=D("0.50"),
                        straddle_max_side_usd=D("3.00"),
                        straddle_max_unmatched_usd=D("2.00"),
                        straddle_max_window_loss_usd=D("2.00"),
                        max_exposure_usd=D("5.00")))
TIGHT = C.Params(**dict(G.STRADDLE, max_exposure_usd=D("0.02")))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in (DA.VALUATION_ENV, DA.GROSS_ENV, DA.CLIP_ENV, DA.PASSIVE_TICKS_ENV,
              DA.CYCLE_ENV, DA.PAYOFF_ENV, DA.SETTLE_ENV, DA.ACTION_EVAL_ENV,
              DA.POLICY_ENV, DA.MARGINAL_ENV, DA.SELECTIVE_ENV,
              DA.MARGINAL_P_ENV, DA.EDGE_ENV, DA.EDGE_SHADOW_ENV,
              DA.SHRINK_ENV, DA.ADVERSE_TICKS_ENV, DA.ADVERSE_WINDOW_ENV,
              DET.ENV, DA.DOM_ENV, DA.FS_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(DA.ENV, "ON")
    yield


def step(*, bid, ask, t, trk, inv=None, rest=(), params=ROOMY, depth=True,
         bs="300", as_="100"):
    res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": [],
           "evaluation": {}}
    book = {"bid": bid, "ask": ask, "age_s": 0.1}
    if depth:
        book.update(bid_shares=bs, ask_shares=as_)
    return DA.accumulate(res, book=book, t_in_window_s=t,
                         inventory=dict(inv or {}), resting=list(rest),
                         params=params, p_up="0.5", p_age_s=1.0,
                         loss_room_usd="5.00", accumulation=ARM,
                         valuation=None, integ=DA.IntegConfig(),
                         guard=DA.GuardConfig(), deterioration=None,
                         dominance=True, dom_tracker=trk)


def falling_up(monkeypatch, mode, *, t0=100.0, **kw):
    """UP falls 0.24 -> 0.15 (cheap) with time left; returns 2nd step."""
    if mode is None:
        monkeypatch.delenv(DA.FS_ENV, raising=False)
    else:
        monkeypatch.setenv(DA.FS_ENV, mode)
    trk = DET.Tracker()
    step(bid="0.23", ask="0.25", t=t0, trk=trk, **kw)
    return step(bid="0.14", ask="0.16", t=t0 + 10, trk=trk, **kw)


def tr(r):
    return r["evaluation"]["accumulation"]


def ups(r):
    return [o for o in r["orders"] if o["op"] == "PLACE" and o["side"] == "UP"]


def test_env_parsing():
    assert DA.fs_from_env({}) == "OFF"
    assert DA.fs_from_env({DA.FS_ENV: ""}) == "OFF"
    for m in ("OFF", "SHADOW", "ON"):
        assert DA.fs_from_env({DA.FS_ENV: m}) == m
    with pytest.raises(ValueError):
        DA.fs_from_env({DA.FS_ENV: "on"})


def test_invalid_fails_closed(monkeypatch):
    r = falling_up(monkeypatch, "yes")
    assert tr(r)["why"] == "DACC_FALLING_SELECT_CONFIG_INVALID"
    assert not ups(r)


def test_off_is_byte_identical_to_unset(monkeypatch):
    a = json.dumps(falling_up(monkeypatch, None), sort_keys=True, default=str)
    b = json.dumps(falling_up(monkeypatch, "OFF"), sort_keys=True,
                   default=str)
    assert a == b and "falling_select" not in a


def test_shadow_same_orders_only_adds_log(monkeypatch):
    off = falling_up(monkeypatch, "OFF")
    sh = falling_up(monkeypatch, "SHADOW")
    assert sh["orders"] == off["orders"] and sh["action"] == off["action"]
    fs = tr(sh).pop("falling_select")
    assert json.dumps(sh, sort_keys=True, default=str) == \
        json.dumps(off, sort_keys=True, default=str)
    assert fs["mode"] == "SHADOW"
    up = fs["sides"]["UP"]
    assert up["would_admit"] is True and up["reason"] == "FS_ADMIT"
    assert set(up["features"]) == {"own_ask", "t_left_s", "imbalance"}
    assert fs["sides"]["DOWN"]["reason"] == "FS_NOT_FALLING"
    cand = next(c for c in tr(sh)["candidates"] if c["side"] == "UP")
    assert cand["why"] == "DACC_SIDE_FALLING"


def test_shadow_reasons(monkeypatch):
    late = falling_up(monkeypatch, "SHADOW", t0=185.0)
    assert tr(late)["falling_select"]["sides"]["UP"]["reason"] == "FS_TOO_LATE"
    nod = falling_up(monkeypatch, "SHADOW", depth=False)
    assert tr(nod)["falling_select"]["sides"]["UP"]["reason"] == \
        "FS_DEPTH_UNAVAILABLE"
    bad = falling_up(monkeypatch, "SHADOW", bs="10", as_="500")
    assert tr(bad)["falling_select"]["sides"]["UP"]["reason"] == \
        "FS_BOOK_AGAINST"


def test_on_admits_and_respects_caps(monkeypatch):
    off = falling_up(monkeypatch, "OFF")
    assert not ups(off)
    on = falling_up(monkeypatch, "ON")
    cand = next(c for c in tr(on)["candidates"] if c["side"] == "UP")
    assert cand["why"] == "DACC_CANDIDATE"
    for o in ups(on):
        assert D(str(o["price"])) * D(str(o["qty"])) <= ROOMY.clip_usd
        assert D(str(o["price"])) <= D("0.20")
    for o in on["orders"]:
        if o["op"] == "PLACE":
            assert D(str(o["price"])) * D(str(o["qty"])) <= ROOMY.clip_usd
    tight = falling_up(monkeypatch, "ON", params=TIGHT)
    for o in ups(tight):
        assert D(str(o["price"])) * D(str(o["qty"])) <= D("0.02")


def test_on_not_admitted_keeps_guard(monkeypatch):
    for kw in ({"t0": 185.0}, {"bs": "10", "as_": "500"}, {"depth": False}):
        r = falling_up(monkeypatch, "ON", **kw)
        cand = next(c for c in tr(r)["candidates"] if c["side"] == "UP")
        assert cand["why"] == "DACC_SIDE_FALLING" and not ups(r)


def test_on_places_falling_side_when_it_is_the_best_candidate(monkeypatch):
    dn = [{"id": "x1", "side": "DOWN", "price": "0.80", "qty": "0.05",
           "reason": "CORE", "age_s": 1}]
    off = falling_up(monkeypatch, "OFF", rest=dn)
    assert not ups(off)
    on = falling_up(monkeypatch, "ON", rest=dn)
    up = ups(on)
    assert len(up) == 1 and D(str(up[0]["price"])) <= D("0.20")
    assert D(str(up[0]["price"])) * D(str(up[0]["qty"])) <= \
        ROOMY.clip_usd * DA.DOM_MIN_SHARE
    # repeats while conditions hold: own resting add is not cancelled
    rest = dn + [{"id": "a1", "side": "UP", "price": up[0]["price"],
                  "qty": up[0]["qty"], "reason": C.ACCUM_REASON,
                  "age_s": 1}]
    trk = DET.Tracker()
    step(bid="0.23", ask="0.25", t=100.0, trk=trk, rest=rest)
    again = step(bid="0.14", ask="0.16", t=110.0, trk=trk, rest=rest)
    assert not [o for o in again["orders"] if o["op"] == "CANCEL"
                and o["id"] == "a1"]
