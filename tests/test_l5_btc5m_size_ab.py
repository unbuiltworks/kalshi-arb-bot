"""SIZE A/B (L5_BTC5M_SIZE_ALTERNATE=ON, default OFF): per-window opening
(flat OPEN_2S) qty per side, even k -> first qty (0.5), odd k -> second (1.0).
Offline, deterministic; not evidence about the venue or economics."""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_winwin_twosided as T

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 14, 5, 25, tzinfo=UTC)
CFG = WW.config({WW.PARAMS_ENV: T.TWO})
LIM = T.LIM
BIG = {"unmatched_usd": D("10"), "window_loss_usd": D("10"), "side_usd": D("10"), "exposure_usd": D("10")}


@pytest.fixture(autouse=True)
def _reset():
    WW.set_size_arm(None)
    X.set_ab_arm(None)
    yield
    WW.set_size_arm(None)
    X.set_ab_arm(None)


def _open(book, limits=LIM, t=10):
    return WW.propose_set(qty=dict(T.Z), cost=dict(T.Z), pending=[], fills=[], book=book,
                          t_in_window_s=t, cfg=CFG, cap_usd=D("2"), limits=limits)


def test_flag_default_off():
    assert not WW.size_alternate_on({})
    assert WW.size_alternate_on({WW.SIZE_ENV: "ON"})
    assert not WW.size_alternate_on({WW.SIZE_ENV: "1"})


def test_flag_off_identical_decisions():
    for bid in ("0.30", "0.45", "0.55", "0.70"):
        book = {"bid": bid, "ask": str(D(bid) + D("0.02"))}
        a, ta = _open(book)
        WW.set_size_arm(None)
        b, tb = _open(book)
        assert a == b and json.dumps(ta, default=str) == json.dumps(tb, default=str)
        assert all(o["qty"] == CFG["add_qty"] for o in a)


def test_even_odd_window_and_unknown_t0():
    for k, arm in ((0, "S0"), (1, "S1"), (2, "S0"), (23, "S1"), (-1, "S0")):
        assert WW.size_arm_for(T0 + dt.timedelta(seconds=300 * k), T0) == arm
    assert WW.size_arm_for(T0, None) == "S0"
    WW.set_size_arm("S0", env={})
    assert WW.SIZE_STATE["open_qty"] == D("0.5")
    WW.set_size_arm("S1", env={})
    assert WW.SIZE_STATE["open_qty"] == D("1.0")
    WW.set_size_arm("S1", env={WW.SIZE_QTYS_ENV: "0.5,0.75"})
    assert WW.SIZE_STATE["open_qty"] == D("0.75")
    WW.set_size_arm("S1", env={WW.SIZE_QTYS_ENV: "junk"})
    assert WW.SIZE_STATE["open_qty"] == D("1.0")


def test_s0_equals_tonight_control():
    book = {"bid": "0.55", "ask": "0.57"}
    off, _ = _open(book)
    WW.set_size_arm("S0", env={})
    s0, _ = _open(book)
    assert off == s0 and all(o["qty"] == D("0.5") and o["kind"] == "OPEN_2S" for o in s0)


def test_s1_opening_qty_with_room(monkeypatch):
    """only when the MODULE limits have room (they can only be tightened by env) is 1.0 admitted."""
    monkeypatch.setattr(WW, "TWO_SIDED_LIMITS", dict(BIG))
    WW.set_size_arm("S1", env={})
    out, _ = _open({"bid": "0.45", "ask": "0.47"}, limits=BIG)
    assert len(out) == 2 and all(o["qty"] == D("1.0") and o["kind"] == "OPEN_2S" for o in out)


def test_s1_clipped_by_existing_limits_at_realistic_prices():
    """With today's limits (unmatched 0.40) a single 1.0 leg above 0.40 breaches UNMATCHED/WINDOW_LOSS
    in the any-subset check, and the pre-pair ladder falls back to the 0.5 scale."""
    WW.set_size_arm("S1", env={})
    out, tr = _open({"bid": "0.55", "ask": "0.57"})
    assert [o["qty"] for o in out] == [D("0.50"), D("0.50")]
    first = tr["tries"][0]
    assert first["scale"] == "1" and "UNMATCHED" in first["breach"]


def test_accumulation_unchanged_after_opening():
    WW.set_size_arm("S1", env={})
    q, c = {"UP": D("1"), "DOWN": D("1")}, {"UP": D("0.5"), "DOWN": D("0.4")}
    a, _ = WW.propose_set(qty=q, cost=c, pending=[], fills=[], book={"bid": "0.50", "ask": "0.52"},
                          t_in_window_s=60, cfg=CFG, cap_usd=D("2"), limits=BIG)
    WW.set_size_arm(None)
    b, _ = WW.propose_set(qty=q, cost=c, pending=[], fills=[], book={"bid": "0.50", "ask": "0.52"},
                          t_in_window_s=60, cfg=CFG, cap_usd=D("2"), limits=BIG)
    assert a == b


def test_does_not_toggle_preopen_or_simul(monkeypatch):
    monkeypatch.delenv(X.AB_ENV, raising=False)
    monkeypatch.delenv("L5_BTC5M_PREOPEN_ARMING", raising=False)
    monkeypatch.delenv(X.SIMUL_OPEN_ENV, raising=False)
    monkeypatch.setenv(WW.SIZE_ENV, "ON")
    WW.set_size_arm("S1")
    assert X.current_ab_arm() is None
    assert not X.ab_alternate_on()
    assert not X.simul_open_on()
    from src import l5_btc5m_runner as R
    assert not R.preopen_arming_on()
