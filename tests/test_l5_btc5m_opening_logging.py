"""Opening-leg logging: structured guard refusal detail and the opening
leg's FAVOURITE / UNDERDOG / TIE classification. Reporting only: the
orders sent must be identical with and without either field."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_execution import (   # noqa: F401
    Rig, T0, W_1200, W_1205, armed, authorize_5m, clean_env, scripted)
from tests.test_l5_btc5m_open_after_reject_guard import (   # noqa: F401
    FLAT, GUARD, leg, rejected_then, rrig)

HELD = {"UP": {"qty": D("0.07"), "cost": D("0.03")},
        "DOWN": {"qty": D(0), "cost": D(0)}}


# ------------------------------------------------------------ pure parts

@pytest.mark.parametrize("side,bid,ask,cls,mine,theirs", [
    ("UP", "0.60", "0.62", "FAVOURITE", "0.60", "0.38"),
    ("DOWN", "0.60", "0.62", "UNDERDOG", "0.38", "0.60"),
    ("UP", "0.35", "0.36", "UNDERDOG", "0.35", "0.64"),
    ("DOWN", "0.35", "0.36", "FAVOURITE", "0.64", "0.35"),
    ("UP", "0.49", "0.51", "TIE", "0.49", "0.49"),
])
def test_classification(side, bid, ask, cls, mine, theirs):
    got = X.opening_leg_classification(leg(side=side), FLAT,
                                       {"bid": bid, "ask": ask})
    assert got["class"] == cls and got["basis"] == "bid"
    assert D(got["side_px"]) == D(mine) and D(got["other_px"]) == D(theirs)
    assert got["side"] == side and got["price"] == "0.42"


@pytest.mark.parametrize("order,inv,book", [
    (leg(reason="STRADDLE_COMPLETION"), FLAT, {"bid": "0.6", "ask": "0.62"}),
    (dict(leg(), op="CANCEL"), FLAT, {"bid": "0.6", "ask": "0.62"}),
    (leg(), HELD, {"bid": "0.6", "ask": "0.62"}),
    (leg(), None, {"bid": "0.6", "ask": "0.62"}),
])
def test_not_an_opening_leg(order, inv, book):
    assert X.opening_leg_classification(order, inv, book) is None


def test_unreadable_book_never_raises():
    got = X.opening_leg_classification(leg(), FLAT, None)
    assert got["class"] is None


def test_guard_detail_shape():
    blk = {"rejected_price": "0.42", "age_s": 5.5, "rejected_order": "x",
           "side": "UP", "price": "0.35", "guard_s": 15.0}
    assert X.open_after_reject_detail(leg(price="0.35"), blk) == {
        "reason": X.OPEN_AFTER_REJECT_REASON, "side": "UP",
        "our_price": "0.35", "rejected_price": "0.42",
        "rejected_age_s": 5.5, "guard_s": 15.0}


# ---------------------------------------------------- through the executor

def test_guard_refusal_carries_structured_detail(rrig, armed, monkeypatch):
    monkeypatch.setenv(GUARD, "15")
    rep = rejected_then(rrig, monkeypatch, leg(price="0.35"))
    #: the existing bare-reason entry is unchanged
    assert [r["reason"] for r in rep["refused"]] == [
        X.OPEN_AFTER_REJECT_REASON]
    (d,) = rep["refused_detail"]
    assert d["reason"] == X.OPEN_AFTER_REJECT_REASON
    assert d["side"] == "UP" and d["our_price"] == "0.35"
    assert d["rejected_price"] == "0.42" and d["guard_s"] == 15.0
    assert d["rejected_age_s"] == pytest.approx(5.5, abs=0.01)


def test_opening_leg_is_classified(rrig, armed, monkeypatch):
    scripted(monkeypatch, leg(price="0.40"), leg(side="DOWN", price="0.55"))
    rep = rrig.step(bid="0.42", ask="0.44")
    got = {o["side"]: o["class"] for o in rep["opening_legs"]}
    assert got == {"UP": "UNDERDOG", "DOWN": "FAVOURITE"}


def _run(tmp_path, monkeypatch, sub, patch, scripted_orders=None):
    if patch:
        monkeypatch.setattr(X, "opening_leg_classification",
                            lambda *a, **k: None)
        monkeypatch.setattr(X, "open_after_reject_detail",
                            lambda *a, **k: {})
    #: each run its own account-wide reservation, so neither consumes
    #: the other's budget
    monkeypatch.setenv("L5_SHARED_RESERVATION",
                       str(tmp_path / f"reservation_{sub}.json"))
    (tmp_path / sub).mkdir(exist_ok=True)
    authorize_5m(monkeypatch, tmp_path / sub, now_fn=lambda: T0,
                 starts=(W_1200, W_1205))
    rig = Rig(tmp_path / sub)
    if scripted_orders:
        scripted(monkeypatch, *scripted_orders)
    reps = [rig.step(), rig.tick(5.0).step(bid="0.58", ask="0.60"),
            rig.tick(5.0).step(bid="0.40", ask="0.42", p_up="0.40")]
    return rig.sent(), [[r["reason"] for r in rep["refused"]]
                        for rep in reps], [rep["placed"] for rep in reps]


@pytest.mark.parametrize("orders", [
    None, (leg(price="0.40"), leg(side="DOWN", price="0.55"))])
def test_orders_identical_with_and_without_logging(
        tmp_path, armed, monkeypatch, orders):
    real = _run(tmp_path, monkeypatch, "a", False, orders)
    with monkeypatch.context() as m:
        off = _run(tmp_path, m, "b", True, orders)
    assert [s for s in real[0]] == [s for s in off[0]], (real, off)
    assert real[1] == off[1]
    if orders:
        assert real[0], real          # the comparison is not vacuous
    strip = [[(p["side"], p["price"], p["qty"]) for p in ps]
             for ps in real[2]]
    assert strip == [[(p["side"], p["price"], p["qty"]) for p in ps]
                     for ps in off[2]]
