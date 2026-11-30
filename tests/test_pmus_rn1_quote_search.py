"""PMUS_RN1_QUOTE_SEARCH (#251, default off): the exact production
sequences of 30 Nov (aec-nba-min-sac) through the real Engine.step_market.

* 02:59:52Z (vol pause, book .85/.86, fair .855 lo .835): resting YES .83
  (edge .025) and .81 (edge .045, 0.89 left). Flag off both are cancelled
  (retention never runs in a pause). Flag on the .83 (fails its own need)
  is cancelled and the .81 (clears its own need) is kept.
* 03:04:05-18Z (book .87/.88, fair .875 lo .8644): flag off the candidate
  .86 is judged at the base size 2 (need .0406 vs edge .015) -> nothing;
  flag on the search finds the highest clearing price at the size that is
  submitted (1 lot): .84 (need .0306, edge .035), 3 ticks back, with the
  2nd ladder level at .82 kept on the next steps.
* the 2nd ladder level is not cancelled as "not competitive" right after
  placement (retain tolerance = search + ladder depth)."""
import time
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng)

P_0259 = {"p": D("0.855"), "lo": D("0.834988810300827026367"),
          "hi": D("0.875011189699172973633"), "source": "live:intl"}
P_0304 = {"p": D("0.875"), "lo": D("0.8643732292652130127"),
          "hi": D("0.8856267707347869873"), "source": "live:intl"}


@pytest.fixture
def prod(eng, monkeypatch):
    e, v = eng
    for k, val in (("RN1_TRADING_FIRST", True), ("RN1_ADAPTIVE_EDGE", True),
                   ("RN1_RETAIN", True), ("RN1_PAUSE_DEPTH", True),
                   ("RN1_NO_DOUBLE_DISCOUNT", True),
                   ("RN1_LADDER_LEVELS", 2), ("RN1_LADDER_STEP_TICKS", 2),
                   ("RN1_AE_BASE_USD", D("0.01")),
                   ("RN1_AE_INV_USD", D("0.01")), ("RN1_AE_UNC_K", D(1)),
                   ("RN1_AE_VOL_K", D(0)), ("RN1_TF_WEAKEN_USD", D(0)),
                   ("RN1_TF_FALLING_S", 0), ("RN1_LIVE_QTY", D(2))):
        monkeypatch.setattr(M, k, val)
    monkeypatch.setattr(R, "PAIR_CAP", D("0.97"))
    monkeypatch.setattr(R, "PX_MAX", D("0.95"))
    e.guard = None
    e.b.m(SLUG)
    return e, v


def _prob(monkeypatch, e, p):
    monkeypatch.setattr(type(e), "rn1_directional_prob",
                        lambda self, slug: dict(p))


def _seed(e, v, oid, px, left="1"):
    v.orders[oid] = {"slug": SLUG, "side": "YES", "px": D(px),
                     "qty": D(left), "filled": D(0), "open": True}
    e.b.m(SLUG)["orders"][oid] = {
        "side": "YES", "px": px, "qty": left, "filled": "0", "open": True,
        "stage": "rn1_open", "placed_at": time.time() - 19}


def _open_yes(v):
    return sorted((str(o["px"]), str(o["qty"])) for o in v.orders.values()
                  if o["open"] and o["side"] == "YES")


@pytest.mark.parametrize("on", [False, True])
def test_0259_resting_level_judged_at_its_own_price(prod, monkeypatch, on):
    e, v = prod
    monkeypatch.setattr(M, "RN1_QUOTE_SEARCH", on)
    _prob(monkeypatch, e, P_0259)
    v.bid, v.ask = D("0.85"), D("0.86")
    mk = e.b.m(SLUG)
    mk["vol_pause_until"] = time.time() + 60
    _seed(e, v, "a83", "0.83")
    _seed(e, v, "a81", "0.81", "0.89")
    e.step_market(SLUG)
    assert v.orders["a83"]["open"] is False       # fails its own need
    assert v.orders["a81"]["open"] is on          # .045 >= its need .0389


@pytest.mark.parametrize("on", [False, True])
def test_0304_search_finds_the_clearing_price(prod, monkeypatch, on):
    e, v = prod
    monkeypatch.setattr(M, "RN1_QUOTE_SEARCH", on)
    _prob(monkeypatch, e, P_0304)
    v.bid, v.ask = D("0.87"), D("0.88")
    e.step_market(SLUG)
    got = _open_yes(v)
    if not on:
        assert got == []
        return
    top = max(D(p) for p, _q in got)
    assert top == D("0.84")                       # highest clearing price
    # adaptive edge: mid fair - px (.035) >= base+inv*1+unc (.0306); .85
    # (.025) does not clear
    assert D("0.875") - top >= D("0.0306")
    assert D("0.875") - (top + D("0.01")) < D("0.0306")
    assert all(D(p) < D("0.88") for p, _q in got)  # never crosses
    first = {oid for oid, o in v.orders.items() if o["open"]}
    e.step_market(SLUG)                           # unchanged book
    e.step_market(SLUG)
    assert first <= {oid for oid, o in v.orders.items() if o["open"]}


def test_no_fair_still_cancels(prod, monkeypatch):
    e, v = prod
    monkeypatch.setattr(M, "RN1_QUOTE_SEARCH", True)
    _prob(monkeypatch, e, P_0304)
    v.bid, v.ask = D("0.87"), D("0.88")
    e.step_market(SLUG)
    assert _open_yes(v)
    monkeypatch.setattr(type(e), "rn1_directional_prob",
                        lambda self, slug: None)
    e.step_market(SLUG)
    assert _open_yes(v) == []


def test_jump_pause_still_cancels(prod, monkeypatch):
    e, v = prod
    monkeypatch.setattr(M, "RN1_QUOTE_SEARCH", True)
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", False)   # jump = pull
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", False)
    _prob(monkeypatch, e, P_0304)
    v.bid, v.ask = D("0.87"), D("0.88")
    e.ws = object()
    e.step_market(SLUG)
    assert _open_yes(v)
    e.b.m(SLUG)["jump_pause_until"] = time.time() + 60
    e.step_market(SLUG)
    assert _open_yes(v) == []


def test_compete_tolerance_matches_ladder(monkeypatch):
    monkeypatch.setattr(M, "RN1_QUOTE_SEARCH", False)
    assert M.rn1_retain_compete_ticks() == M.RN1_RETAIN_COMPETE_TICKS
    monkeypatch.setattr(M, "RN1_QUOTE_SEARCH", True)
    monkeypatch.setattr(M, "RN1_QS_TICKS", 5)
    monkeypatch.setattr(M, "RN1_LADDER_LEVELS", 2)
    monkeypatch.setattr(M, "RN1_LADDER_STEP_TICKS", 2)
    assert M.rn1_retain_compete_ticks() == 7


def test_default_off():
    import os, subprocess, sys
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("PMUS_RN1_Q")}
    out = subprocess.run([sys.executable, "-c", "from src import "
                          "pmus_sports_two_sided as M; "
                          "print(M.RN1_QUOTE_SEARCH)"],
                         env=env, capture_output=True, text=True, timeout=120)
    assert out.stdout.strip() == "False"


@pytest.mark.parametrize("on", [False, True])
def test_no_opening_laddered_behind_a_completion(prod, monkeypatch, on):
    """AB_STRESS_LOTS: a deeper opening behind a completion filled first and
    left the completion above the remaining gap (over-completion)."""
    e, v = prod
    monkeypatch.setattr(M, "RN1_QUOTE_SEARCH", on)
    want = {"YES": {"px": D("0.39"), "qty": D(5), "role": "complete"},
            "NO": None}
    lad = e.rn1_ladder(SLUG, e.b.m(SLUG), want, D("0.01"))
    assert (lad == []) is on
