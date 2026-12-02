"""PMUS_BEST_BID_ACQ_AVGDOWN_EDGE (simple profile): a same-side bid below
the held average is admitted only on a FRESH fair that clears the minimum
edge by the extra risk allowance; everything else is judged as before.
Evidence: MIN-POR 2 Dec reconstruction (11 averaging-down fills admitted at
net 0.00-0.014, no age check below the 15 s live-fair ceiling).
No network, no orders, no money."""
from decimal import Decimal as D

from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _ladder, _levels
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged)

# favourite NO: YES fair 0.40 -> NO conservative fair 0.59 (band 0.39..0.41)
def _prob(age):
    p = {"p": D("0.40"), "lo": D("0.39"), "hi": D("0.41"), "source": "live"}
    if age is not None:
        p["age_s"] = str(age)
    return p


def _hold_no(e, qty="0.4", cost="0.24"):          # avg 0.60
    mk = e.b.m(SLUG)
    mk["pos"]["NO"], mk["cost"]["NO"] = D(qty), D(cost)


def _gate(monkeypatch, edge="0.01", age="5"):
    monkeypatch.setattr(M, "BEST_BID_ACQ_AVGDOWN_EDGE", D(edge))
    monkeypatch.setattr(M, "BEST_BID_ACQ_AVGDOWN_MAX_AGE_S", D(age))


def _setup(bb, monkeypatch):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3, edge="0")
    monkeypatch.setattr(M, "BEST_BID_ACQ_FRESH_FAIR", False)
    monkeypatch.setattr(M, "BEST_BID_AS_USD", D("0"))
    return e, v, box


def test_flag_off_admits_averaging_down_as_before(bb, monkeypatch):
    e, v, box = _setup(bb, monkeypatch)
    assert M.BEST_BID_ACQ_AVGDOWN_EDGE is None or True
    monkeypatch.setattr(M, "BEST_BID_ACQ_AVGDOWN_EDGE", None)
    _hold_no(e)
    a = e._bb_admit(SLUG, _prob(None), "NO", D("0.58"))
    assert a["ok"] and "avgdown" not in a


def test_fresh_fair_with_allowance_admits(bb, monkeypatch):
    e, v, box = _setup(bb, monkeypatch)
    _gate(monkeypatch)
    _hold_no(e)
    a = e._bb_admit(SLUG, _prob(1.2), "NO", D("0.57"))   # net 0.02 >= 0.01
    assert a["ok"] and a["avgdown"] is True


def test_thin_edge_refused(bb, monkeypatch):
    e, v, box = _setup(bb, monkeypatch)
    _gate(monkeypatch)
    _hold_no(e)
    a = e._bb_admit(SLUG, _prob(1.2), "NO", D("0.585"))  # net 0.005 < 0.01
    assert not a["ok"] and a["why"] == "acq_avgdown:edge"


def test_stale_or_unknown_fair_refused(bb, monkeypatch):
    e, v, box = _setup(bb, monkeypatch)
    _gate(monkeypatch)
    _hold_no(e)
    for age in (6, None):
        a = e._bb_admit(SLUG, _prob(age), "NO", D("0.55"))
        assert not a["ok"] and a["why"] == "acq_avgdown:stale_fair", age


def test_not_averaging_down_is_unchanged(bb, monkeypatch):
    e, v, box = _setup(bb, monkeypatch)
    _gate(monkeypatch)
    # nothing held: an opening is judged as before, even on a stale fair
    a = e._bb_admit(SLUG, _prob(None), "NO", D("0.585"))
    assert a["ok"] and "avgdown" not in a
    # at or above the held average: unchanged
    _hold_no(e, "0.4", "0.22")                       # avg 0.55
    a = e._bb_admit(SLUG, _prob(None), "NO", D("0.56"))
    assert a["ok"] and "avgdown" not in a
    # the OTHER side (a hedge candidate) is never judged by this gate
    a = e._bb_admit(SLUG, _prob(None), "YES", D("0.38"))
    assert "avgdown" not in a


def test_resting_averaging_down_bid_is_cancelled_when_gate_fails(
        bb, monkeypatch, capsys):
    """Stop replenishing: a resting averaging-down ladder bid is pulled as
    soon as the fair is stale; held inventory is untouched; only post-only
    buys are ever sent."""
    e, v, box = _setup(bb, monkeypatch)
    _gate(monkeypatch)
    v.bid, v.ask = D("0.40"), D("0.41")              # NO touch 0.59
    box["prob"] = _prob(1.0)
    e.step_market(SLUG)
    lv = _levels(v, "NO")
    assert lv, "no NO ladder placed on a fresh fair"
    # fill the top level: now holding NO at that price
    top = max(lv)
    for o in v.orders.values():
        if o["open"] and o["side"] == "NO" and D(str(o["px"])) == top:
            o["filled"], o["open"] = o["qty"], False
            break
    e.step_market(SLUG)
    pos0 = dict(e.b.m(SLUG)["pos"])
    capsys.readouterr()
    box["prob"] = _prob(9.0)                         # fair goes stale
    for _ in range(2):
        e.step_market(SLUG)
    below = {p for p in _levels(v, "NO") if p < top}
    assert not below, "averaging-down bids kept on a stale fair"
    assert e.b.m(SLUG)["pos"] == pos0
