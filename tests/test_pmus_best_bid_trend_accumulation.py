"""PMUS_BEST_BID_ACQ_TREND (favorite simple profile): trend-aware
accumulation. A falling book with a STABLE (or rising) independent fair is a
genuine discount and is ACCEPTED; a fair falling WITH the book
(deteriorating fundamentals) stops new same-side exposure until the fair
has stabilised; optional edge-driven size / depth and selective hedging,
always inside the clip, the ladder N and every cap.
Evidence: MIN-POR 2 Dec reconstruction. No network, no orders, no money."""
import time
from decimal import Decimal as D

import pytest

from src import pmus_directional_alloc as DA
from src import pmus_sports_two_sided as M
from src import pmus_rn1_replica as R
from tests.test_pmus_best_bid_20261130 import bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _ladder, _levels
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged)

CFG = dict(DA.TREND_DEFAULTS)


# ------------------------------------------------------------ pure classifier
def _hist(fair, book, n=37, dt=5.0, t0=0.0):
    """[(t, fair_yes, book_yes)] from two functions of the step index."""
    return [(t0 + i * dt, fair(i), book(i)) for i in range(n)]


def test_state_rising_falling_discount_and_deteriorating():
    up = _hist(lambda i: 0.33 + 0.002 * i, lambda i: 0.33 + 0.002 * i)
    now = 180.0
    # YES fair and book both up -> rising, nothing blocked
    s = DA.trend_state(up, "YES", now)
    assert s["state"] == "rising" and not s["block"]
    # the same path seen from NO: book down AND fair down -> blocked
    s = DA.trend_state(up, "NO", now)
    assert s["state"] == "falling_deteriorating" and s["block"]
    # book down, fair flat -> genuine discount: accepted, deeper allowed
    disc = _hist(lambda i: 0.40, lambda i: 0.33 + 0.002 * i)
    s = DA.trend_state(disc, "NO", now)
    assert s["state"] == "falling_discount" and not s["block"] and s["deep"]
    # book down, fair RISING for the side -> also a discount
    s = DA.trend_state(_hist(lambda i: 0.42 - 0.001 * i,
                             lambda i: 0.33 + 0.002 * i), "NO", now)
    assert s["state"] == "falling_discount" and not s["block"]


def test_state_fair_alone_deteriorating_and_unknown_never_blocks():
    s = DA.trend_state(_hist(lambda i: 0.33 + 0.002 * i, lambda i: 0.40),
                       "NO", 180.0)
    assert s["state"] == "fair_deteriorating" and s["block"]
    short = _hist(lambda i: 0.33 + 0.01 * i, lambda i: 0.33 + 0.01 * i, n=6)
    s = DA.trend_state(short, "NO", 25.0)
    assert s["state"] == "unknown" and not s["block"]
    assert DA.trend_state((), "NO", 0.0)["state"] == "unknown"


def test_state_recovers_once_the_fair_is_stable():
    # fair falls for NO over the first 110 s, then is flat for 70 s
    f = lambda i: 0.33 + 0.004 * min(i, 22)                # noqa: E731
    h = _hist(f, f)
    assert DA.trend_state(h, "NO", 120.0)["block"]
    s = DA.trend_state(h, "NO", 180.0)
    assert not s["block"] and s["stable"]
    assert s["state"] in ("falling_stabilised", "flat")


def test_edge_scaled_qty_bounds():
    for ex in ("-1", "0", "0.001", "0.005", "0.01", "0.02", "0.5"):
        q = DA.edge_scaled_qty("0.2", ex, "0.02", "0.05")
        assert D("0.05") <= q <= D("0.2")
    assert DA.edge_scaled_qty("0.2", "0.01", "0.02", "0.01") == D("0.10")
    assert DA.edge_scaled_qty("0.2", "1", "0.02", "0.01") == D("0.2")
    assert DA.edge_scaled_qty("0.2", "0.01", "0", "0.01") == D("0.2")


# ------------------------------------------------------------------ engine
# favourite NO: YES fair 0.40 (band 0.39..0.41) -> NO conservative fair 0.59
def _prob(p="0.40", age="1"):
    p = D(p)
    out = {"p": p, "lo": p - D("0.01"), "hi": p + D("0.01"),
           "source": "live"}
    if age is not None:
        out["age_s"] = str(age)
    return out


def _setup(bb, monkeypatch, trend=True, **kw):  # noqa: F811
    e, v, box = bb
    _ladder(monkeypatch, v, n=kw.pop("n", 3), edge="0")
    monkeypatch.setattr(M, "BEST_BID_ACQ_FRESH_FAIR", False)
    monkeypatch.setattr(M, "BEST_BID_AS_USD", D("0"))
    monkeypatch.setattr(M, "BEST_BID_ACQ_TREND", trend)
    for k, val in kw.items():
        monkeypatch.setattr(M, k, val)
    v.bid, v.ask = D("0.40"), D("0.41")              # NO touch 0.59
    box["prob"] = _prob()
    return e, v, box


def _prime(e, fair, book, secs=180, dt=5.0):
    """History ending just before the next pass (relative to wall time)."""
    now = time.time()
    n = int(secs / dt) + 1
    for i in range(n):
        t = now - secs + i * dt
        e._bb_trend_note(SLUG, t, {"p": D(str(fair(i)))},
                         D(str(book(i))) - D("0.005"),
                         D(str(book(i))) + D("0.005"))


def _hold_no(e, qty="0.4", cost="0.20"):            # avg 0.50
    mk = e.b.m(SLUG)
    mk["pos"]["NO"], mk["cost"]["NO"] = D(qty), D(cost)


DETER = (lambda i: 0.33 + 0.002 * i, lambda i: 0.33 + 0.002 * i)
DISC = (lambda i: 0.40, lambda i: 0.33 + 0.002 * i)


def test_flag_off_is_unchanged_even_on_a_deteriorating_history(
        bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch, trend=False)
    _prime(e, *DETER)
    _hold_no(e)
    a = e._bb_admit(SLUG, _prob(), "NO", D("0.58"))
    assert a["ok"] and "trend" not in a
    e.step_market(SLUG)
    assert _levels(v, "NO"), "flag off must quote as before"
    assert "_bb_trend_ctx" not in e.__dict__


def test_falling_book_with_stable_fair_is_accepted(bb, monkeypatch):  # noqa
    """Owner clarification: NOT a ban on buying falling prices."""
    e, v, box = _setup(bb, monkeypatch)
    _prime(e, *DISC)
    _hold_no(e, "0.4", "0.252")                      # avg 0.63: avg DOWN
    a = e._bb_admit(SLUG, _prob(), "NO", D("0.58"))
    assert a["ok"] and a["trend"] == "falling_discount"
    e.step_market(SLUG)
    lv = _levels(v, "NO")
    assert len(lv) == 3 and max(lv) <= D("0.59"), lv


def test_falling_book_with_deteriorating_fair_blocks_adds(
        bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    _prime(e, *DETER)
    _hold_no(e, "0.4", "0.252")
    a = e._bb_admit(SLUG, _prob(), "NO", D("0.58"))
    assert not a["ok"] and a["why"] == "acq_trend:falling_deteriorating"
    # an opening on a flat market is an add too
    e2 = e.b.m(SLUG)
    e.step_market(SLUG)
    assert not _levels(v, "NO")
    assert e2["pos"]["NO"] == D("0.4")               # nothing sold


def test_resting_adds_cancelled_then_resume_when_fair_stabilises(
        bb, monkeypatch, capsys):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    _prime(e, *DISC)
    e.step_market(SLUG)
    assert len(_levels(v, "NO")) == 3
    capsys.readouterr()
    # the fair now falls with the book: a fresh deteriorating history
    e.__dict__.pop("_bb_trend", None)
    _prime(e, *DETER)
    e.step_market(SLUG)
    assert not _levels(v, "NO"), "resting same-side adds kept"
    out = capsys.readouterr().out
    assert "acq_trend:falling_deteriorating" in out
    # the fair stops falling for > stable_s: accumulation resumes
    e.__dict__.pop("_bb_trend", None)
    f = lambda i: 0.33 + 0.006 * min(i, 12)          # noqa: E731
    _prime(e, f, f)
    s = e._bb_trend_state(SLUG, "NO")
    assert not s["block"] and s["stable"], s
    e.step_market(SLUG)
    assert _levels(v, "NO")


def test_unknown_history_does_not_block(bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    _hold_no(e, "0.4", "0.252")
    e.step_market(SLUG)
    assert _levels(v, "NO")
    assert e._bb_trend_state(SLUG, "NO")["state"] == "unknown"


def test_hedge_still_allowed_on_a_blocked_side(bb, monkeypatch):  # noqa
    """The block is on new exposure; a bid pairing held inventory inside
    the pair cap is still admitted by the unchanged pairing rule."""
    e, v, box = _setup(bb, monkeypatch)
    # YES held (0.4 @ 0.30); the NO side is the lighter side
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("0.4"), D("0.12")
    _prime(e, *DETER)
    assert e._bb_trend_state(SLUG, "NO")["block"]
    e.step_market(SLUG)
    lv = _levels(v, "NO")
    assert lv and sum(lv.values()) <= D("0.4"), lv
    assert all(p + D("0.30") <= D("0.97") for p in lv)


@pytest.mark.parametrize("hist,levels", [(DISC, 3), (
    (lambda i: 0.40, lambda i: 0.40), 1)])
def test_depth_full_ladder_only_in_a_genuine_discount(
        bb, monkeypatch, hist, levels):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch, BEST_BID_ACQ_TREND_BASE_LEVELS=1)
    _prime(e, *hist)
    e.step_market(SLUG)
    lv = _levels(v, "NO")
    assert len(lv) == levels, lv
    assert len(lv) <= M.BEST_BID_ACQ_LADDER


def test_adaptive_size_by_marginal_edge_never_above_clip(
        bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch,
                       BEST_BID_ACQ_TREND_FULL_EDGE=D("0.02"))
    _prime(e, *DISC)
    e.step_market(SLUG)
    lv = _levels(v, "NO")
    # net at 0.59 / 0.58 / 0.57 = 0 / 0.01 / 0.02 -> min, half, full clip
    assert lv == {D("0.59"): D("0.01"), D("0.58"): D("0.10"),
                  D("0.57"): D("0.2")}, lv
    assert all(q <= D("0.2") for q in lv.values())


def test_adaptive_size_stale_fair_gets_minimum(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch,
                       BEST_BID_ACQ_TREND_FULL_EDGE=D("0.02"))
    box["prob"] = _prob(age="9")
    _prime(e, *DISC)
    e.step_market(SLUG)
    lv = _levels(v, "NO")
    assert lv and all(q == D("0.01") for q in lv.values()), lv


def _hedge_setup(bb, monkeypatch, hedge=True):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch, BEST_BID_ACQ_TREND_HEDGE=hedge)
    _hold_no(e, "1", "0.50")                         # NO avg 0.50, fair .59
    return e, v, box


def test_selective_hedge_holds_justified_asymmetric_inventory(
        bb, monkeypatch):  # noqa: F811
    # flag off: the YES hedge rests at the touch 0.40 (0.40 + 0.50 <= 0.97)
    e, v, box = _hedge_setup(bb, monkeypatch, hedge=False)
    _prime(e, lambda i: 0.40, lambda i: 0.40)
    e.step_market(SLUG)
    assert D("0.40") in _levels(v, "YES")
    # selective: NO still justified (0.59 - 0.50 > 0, trend flat) -> no
    # forced completion; a YES bid only where it has its own economics
    # (YES conservative fair 0.39 -> nothing above 0.39)
    for k in list(v.orders):
        v.orders[k]["open"] = False
    e.b.m(SLUG)["orders"].clear()
    monkeypatch.setattr(M, "BEST_BID_ACQ_TREND_HEDGE", True)
    e.step_market(SLUG)
    yl = _levels(v, "YES")
    assert D("0.40") not in yl and all(p <= D("0.39") for p in yl), yl
    for p in yl:
        assert e._bb_admit(SLUG, box["prob"], "YES", p)["ok"]


def test_selective_hedge_hedges_when_held_side_deteriorates(
        bb, monkeypatch):  # noqa: F811
    e, v, box = _hedge_setup(bb, monkeypatch)
    _prime(e, *DETER)                                # NO fair falling
    e.step_market(SLUG)
    yl = _levels(v, "YES")
    assert D("0.40") in yl and sum(yl.values()) <= D("1"), yl


def test_selective_hedge_when_held_side_no_longer_justified(
        bb, monkeypatch):  # noqa: F811
    e, v, box = _hedge_setup(bb, monkeypatch)
    _hold_no(e, "1", "0.62")                         # avg above fair .59
    _prime(e, lambda i: 0.40, lambda i: 0.40)
    e.step_market(SLUG)
    yl = _levels(v, "YES")
    # pair 0.40 + 0.62 > 0.97: the pairing rule prices it deeper, never
    # above the cap (never a forced completion)
    assert all(p + D("0.62") <= D("0.97") for p in yl), yl


def test_caps_never_exceeded_over_many_fills(bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch, BEST_BID_ACQ_TREND_BASE_LEVELS=1,
                       BEST_BID_ACQ_TREND_FULL_EDGE=D("0.02"))
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("1"))
    monkeypatch.setattr(R, "PER_MARKET_USD", D("12"))
    _prime(e, *DISC)
    for _ in range(40):
        e.step_market(SLUG)
        for o in v.orders.values():
            if o["open"] and o["side"] == "NO":
                o["filled"], o["open"] = o["qty"], False
                break
        e.step_market(SLUG)
        mk = e.b.m(SLUG)
        rest = [(o["side"], D(str(o["px"])),
                 D(str(o["qty"])) - D(str(o["filled"])), False)
                for o in v.orders.values() if o["open"]]
        c = R.committed(mk["pos"], mk["cost"], rest)
        assert c["spend"] <= D("12") and c["unmatched"] <= D("1") + \
            D("0.000001"), c
        assert len(_levels(v, "NO")) <= M.BEST_BID_ACQ_LADDER
        assert all(q <= D("0.2") for q in _levels(v, "NO").values())
    # it did accumulate up to the binding $1 residual cap, not past it
    assert D(str(e.b.m(SLUG)["pos"]["NO"])) > D("1")


# ------------------------------------------------------- replay mirror
def _replay_market(**pol):
    from src import pmus_directional_backtest as B
    p = dict(bb_simple=True, bb_acq="favorite", bb_min_edge_usd="0",
             bb_as_usd="0", tf_conservative=True, **pol)
    m = B.Market("aec-x-a-b", D("0.01"), 1, p, dict(B.SIM_DEFAULTS))
    m.band_now = {"mid": D("0.40"), "lo": D("0.39"), "hi": D("0.41"),
                  "settled": True}
    m.fair_now = D("0.40")
    m.trend_h = [(float(t), f, b) for t, f, b in _hist(*DETER)]
    m.trend_now = 180.0
    return m


def test_replay_mirror_blocks_only_with_the_policy_key():
    assert _replay_market()._bb_admit("NO", D("0.58"))
    m = _replay_market(bb_acq_trend=True)
    assert not m._bb_admit("NO", D("0.58"))
    assert m.decisions["bb_acq_trend_block"] == 1
    m.trend_h = [(float(t), f, b) for t, f, b in _hist(*DISC)]
    assert m._bb_admit("NO", D("0.58"))          # genuine discount
