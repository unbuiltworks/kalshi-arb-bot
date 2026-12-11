"""L5_BTC5M_WINWIN_RESID_STOP_QTY (default off): refuse a Win-Win same-side
accumulation add while that side's unmatched qty (inventory + resting) is
>= the threshold. Completions are never touched; unset is byte-identical."""

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from tests.test_l5_btc5m_execution import clean_env  # noqa: F401

ENV = C.RESID_STOP_ENV
PARAMS = C.Params()
BOOK = {"bid": "0.60", "ask": "0.62", "age_s": 0.1}


def _inv(up, dn):
    return {"UP": {"qty": str(up), "cost": str(D(str(up)) * D("0.55"))},
            "DOWN": {"qty": str(dn), "cost": str(D(str(dn)) * D("0.40"))}}


def _acc(side, px, qty="0.05"):
    return C._place(side, D(px), D(qty), C.ACCUM_REASON)


def _narrow(orders, inventory, resting=(), p_up="0.75"):
    res = {"action": "PLACE", "why": C.ACCUM_REASON, "orders": orders,
           "evaluation": {"accumulation": {"action": "PLACE"}}}
    return C._winwin_narrow_accumulation(res, inventory=inventory,
                                         resting=list(resting), params=PARAMS,
                                         p_up=p_up, book=BOOK)


def _sides(out):
    return [o["side"] for o in out["orders"] if o.get("op") == "PLACE"]


@pytest.fixture(autouse=True)
def env(clean_env, monkeypatch):  # noqa: F811
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.delenv(C.WINWIN_FAIR_BAND_ENV, raising=False)


CASES = [
    (_inv("0.30", "0"), [_acc("UP", "0.60"), _acc("DOWN", "0.38")]),
    (_inv("0.10", "0.10"), [_acc("UP", "0.60")]),
    (_inv("0.25", "0.05"), [_acc("UP", "0.55"), _acc("DOWN", "0.30")]),
    (_inv("0", "0"), [_acc("UP", "0.60")]),
]


@pytest.mark.parametrize("inv,orders", CASES)
def test_unset_and_empty_are_byte_identical(monkeypatch, inv, orders):
    base = json.dumps(_narrow(orders, inv), sort_keys=True, default=str)
    monkeypatch.setenv(ENV, "")
    assert json.dumps(_narrow(orders, inv), sort_keys=True,
                      default=str) == base
    assert "resid_stop" not in base


def test_unset_reads_off(monkeypatch):
    assert C.resid_stop_qty() is None
    monkeypatch.setenv(ENV, "  ")
    assert C.resid_stop_qty() is None


@pytest.mark.parametrize("raw", ["abc", "0", "-1", "nan", "inf"])
def test_garbage_fails_closed(monkeypatch, raw):
    monkeypatch.setenv(ENV, raw)
    assert C.resid_stop_qty() == 0
    out = _narrow([_acc("UP", "0.60"), _acc("DOWN", "0.38")],
                  _inv("0.10", "0.10"))
    assert "UP" not in _sides(out)          # level side: no add


def test_blocks_extend_at_or_above_threshold(monkeypatch):
    inv = _inv("0.30", "0")
    assert "UP" in _sides(_narrow([_acc("UP", "0.60")], inv))   # off: kept
    monkeypatch.setenv(ENV, "0.30")
    out = _narrow([_acc("UP", "0.60")], inv)
    assert _sides(out) == []
    rs = out["evaluation"]["accumulation"]["resid_stop"]
    assert rs["why"] == "WINWIN_RESID_STOP"
    assert rs["blocked"] == [{"side": "UP", "unmatched": "0.3"}]


def test_below_threshold_passes(monkeypatch):
    monkeypatch.setenv(ENV, "0.31")
    out = _narrow([_acc("UP", "0.60")], _inv("0.30", "0"))
    assert "UP" in _sides(out)
    assert out["evaluation"]["accumulation"]["resid_stop"]["blocked"] == []


def test_resting_orders_count(monkeypatch):
    monkeypatch.setenv(ENV, "0.20")
    inv = _inv("0.10", "0")
    assert "UP" in _sides(_narrow([_acc("UP", "0.60")], inv))
    rest = [{"id": "r1", "side": "UP", "price": "0.50", "qty": "0.10",
             "age_s": 3}]
    assert _sides(_narrow([_acc("UP", "0.60")], inv, rest)) == []
    # a resting opposite-side completion offsets it
    rest2 = rest + [{"id": "r2", "side": "DOWN", "price": "0.30",
                     "qty": "0.10", "age_s": 3}]
    assert "UP" in _sides(_narrow([_acc("UP", "0.60")], inv, rest2))


def test_completions_unaffected(monkeypatch):
    inv = _inv("0.30", "0")
    orders = [_acc("UP", "0.60"), _acc("DOWN", "0.38")]
    off = _narrow(orders, inv)
    assert "DOWN" in _sides(off)
    for thr in ("0.01", "0.10", "0.30", "abc"):
        monkeypatch.setenv(ENV, thr)
        on = _narrow(orders, inv)
        assert "DOWN" in _sides(on)
        d_off = [o for o in off["orders"] if o["side"] == "DOWN"]
        d_on = [o for o in on["orders"] if o["side"] == "DOWN"]
        assert d_on == d_off


def test_core_orders_untouched(monkeypatch):
    monkeypatch.setenv(ENV, "0.10")
    core = C._place("DOWN", D("0.30"), D("0.10"), "CORE_COMPLETE")
    out = _narrow([core, _acc("UP", "0.60")], _inv("0.30", "0"))
    assert core in out["orders"]
    assert "UP" not in _sides(out)
