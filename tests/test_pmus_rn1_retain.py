"""PMUS_RN1_RETAIN (#251, default off): a resting opening/extension bid is
kept while valid at its own price; small or more aggressive desired-quote
moves keep it; a materially cheaper quote, EV<0 at its price, no fair, the
guard, crossing, an uncompetitive price, a non-economic side refusal and a
completion are never retained."""
from decimal import Decimal as D

import pytest

from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)

BBO = {"bid": D("0.48"), "ask": D("0.50")}
PROB = {"p": D("0.60"), "lo": D("0.58"), "hi": D("0.62"), "source": "t"}


@pytest.fixture
def e(eng, monkeypatch):
    e_, _v = eng
    monkeypatch.setattr(M, "RN1_RETAIN", True)
    monkeypatch.setattr(M, "RN1_TF_WEAKEN_USD", D(0))
    monkeypatch.setattr(M, "RN1_TF_FALLING_S", 0)
    e_.guard = None
    e_.b.m(SLUG)
    return e_


def _o(px="0.47", stage="rn1_open"):
    return {"side": "YES", "px": px, "qty": "1", "filled": "0",
            "open": True, "stage": stage}


def _why(e, o=None, tg=None, why="tf_negative_ev", bbo=BBO, prob=PROB):
    return e.rn1_retain_why(SLUG, e.b.m(SLUG), o or _o(), D(1), tg, why,
                            bbo, D("0.01"), prob)


def test_valid_own_price_kept_when_desired_refused(e):
    assert _why(e) is None


@pytest.mark.parametrize("tpx", ["0.46", "0.48", "0.49"])
def test_small_or_aggressive_moves_kept(e, tpx):
    tg = {"px": D(tpx), "qty": D(2), "role": "open"}
    assert _why(e, tg=tg) is None


def test_materially_cheaper_quote_reprices(e):
    tg = {"px": D("0.44"), "qty": D(2), "role": "open"}
    assert _why(e, tg=tg) == "better_quote"


def test_ev_negative_at_own_price_cancels(e):
    p = {"p": D("0.45"), "lo": D("0.43"), "hi": D("0.47"), "source": "t"}
    assert _why(e, prob=p).startswith("own_price:")


@pytest.mark.parametrize("kw,exp", [
    ({"prob": None}, "no_fair"),
    ({"why": "intl_guard:x"}, "side_refused:intl_guard:x"),
    ({"why": "tf_weakening"}, "side_refused:tf_weakening"),
    ({"o": _o(stage="two_sided_complete")}, "completion_or_empty"),
    ({"o": _o(px="0.50")}, "crossing"),
    ({"o": _o(px="0.40")}, "not_competitive"),
    ({"tg": {"px": D("0.47"), "qty": D(1), "role": "complete"}},
     "target_completes")])
def test_never_retained(e, kw, exp):
    assert _why(e, **kw) == exp


def test_guard_conflict_cancels(e):
    class G:
        def verdict(self, *a):
            return {"ok": False}
    e.guard = G()
    assert _why(e) == "guard"



def test_default_off():
    import os, subprocess, sys
    env = {k: v for k, v in os.environ.items() if k != "PMUS_RN1_RETAIN"}
    out = subprocess.run([sys.executable, "-c", "from src import "
                          "pmus_sports_two_sided as M; print(M.RN1_RETAIN)"],
                         env=env, capture_output=True, text=True, timeout=120)
    assert out.stdout.strip() == "False"


# ------------------------------------------- the real _rn1_step reconcile
@pytest.fixture
def tf(eng, monkeypatch):
    e_, v = eng
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(M, "RN1_TF_WEAKEN_USD", D(0))
    monkeypatch.setattr(M, "RN1_TF_FALLING_S", 0)
    monkeypatch.setattr(M, "RN1_TF_EDGE_USD", D("0.01"))
    monkeypatch.setattr(type(e_), "rn1_directional_prob",
                        lambda self, slug: dict(PROB))   # the fair input
    e_.b.m(SLUG)
    return e_, v


def _ids(v):
    return sorted(oid for oid, o in v.orders.items() if o["open"])


@pytest.mark.parametrize("on", [False, True])
def test_one_tick_jitter_retains_only_with_flag(tf, monkeypatch, on):
    e, v = tf
    monkeypatch.setattr(M, "RN1_RETAIN", on)
    e.step_market(SLUG)
    first = _ids(v)
    assert first
    v.bid, v.ask = D("0.49"), D("0.51")           # touch +1 tick
    e.step_market(SLUG)
    v.bid, v.ask = D("0.48"), D("0.50")           # and back
    e.step_market(SLUG)
    kept = set(first) & set(_ids(v))
    assert (len(kept) > 0) == on
    # never two opening bids at one level on one side (no duplicates)
    sides = [(o["side"], o["px"]) for o in v.orders.values() if o["open"]]
    assert len(sides) == len(set(sides))


def test_jump_pause_still_cancels(tf, monkeypatch):
    e, v = tf
    monkeypatch.setattr(M, "RN1_RETAIN", True)
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", False)
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", False)
    e.ws = object()
    e.step_market(SLUG)
    assert _ids(v)
    e.b.m(SLUG)["jump_pause_until"] = __import__("time").time() + 60
    e.step_market(SLUG)
    assert _ids(v) == []


def test_stale_fair_cancels(tf, monkeypatch):
    e, v = tf
    monkeypatch.setattr(M, "RN1_RETAIN", True)
    e.step_market(SLUG)
    assert _ids(v)
    monkeypatch.setattr(type(e), "rn1_directional_prob",
                        lambda self, slug: None)
    e.step_market(SLUG)
    assert _ids(v) == []


def test_submission_lock_cancels(tf, monkeypatch):
    e, v = tf
    monkeypatch.setattr(M, "RN1_RETAIN", True)
    e.step_market(SLUG)
    assert _ids(v)
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    e.step_market(SLUG)
    assert _ids(v) == []


def test_partial_fill_left_size_rejudged(tf, monkeypatch):
    e, v = tf
    monkeypatch.setattr(M, "RN1_RETAIN", True)
    e.step_market(SLUG)
    oid = _ids(v)[0]
    o = v.orders[oid]
    o["filled"] = D(1)                            # a partial fill
    e.step_market(SLUG)
    e.step_market(SLUG)
    sides = [(x["side"], x["px"]) for x in v.orders.values() if x["open"]]
    assert len(sides) == len(set(sides))          # no duplicate
    assert not e.b.d.get("reservations")          # nothing left reserved
