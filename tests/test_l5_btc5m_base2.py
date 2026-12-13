"""BASE2 pair-first schedule (default OFF; Campaign 6 candidate "Option 2") and the payoff break-even
completion, pure and on the REAL executor (`_winwin_step` -> `_winwin_set_step`, `_place`, `_cancel`,
durable ledger, shared reservation). Only the VENUE is a double. Offline; a quoted price is not a fill."""
from __future__ import annotations

import itertools
from decimal import Decimal as D

import pytest

from src import l5_btc5m_base2 as B2
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_completion_reprice as CR
from tests.test_l5_btc5m_execution import armed, clean_env, rig  # noqa: F401

UP, DN = WW.UP, WW.DOWN
step = CR.step
Z = D("0")


@pytest.fixture
def ww(monkeypatch, armed):                                  # noqa: F811
    monkeypatch.setenv(WW.ENV, "ON")
    monkeypatch.setenv(WW.PARAMS_ENV, CR.TWO)


@pytest.fixture
def b2(monkeypatch, ww):
    monkeypatch.setenv(B2.ENV, "ON")


def q(u, d):
    return {UP: D(u), DN: D(d)}


BK = {"bid": "0.30", "ask": "0.32"}         # UP bid 0.30, DOWN bid 0.68


# ---------------------------------------------------------------- schedule (pure)
def test_flag_parsing():
    assert not B2.on({}) and not B2.on({B2.ENV: "on"}) and B2.on({B2.ENV: "ON"})


def test_d_schedule():
    assert B2.d_of(0) == B2.d_of(120) == D("0.20")
    assert B2.d_of(165) == D("0.11")
    assert B2.d_of(210) == B2.d_of(290) == D("0.02")
    xs = [B2.d_of(t) for t in range(0, 300, 5)]
    assert all(a >= b for a, b in zip(xs, xs[1:]))


def test_seed_joins_bid_and_shades_dearer_leg_to_096():
    assert B2.seed_prices({"bid": "0.30", "ask": "0.31"}) == {UP: D("0.30"), DN: D("0.66")}
    px = B2.seed_prices({"bid": "0.30", "ask": "0.33"})       # 0.30 + 0.67 = 0.97 -> DN 0.66
    assert px == {UP: D("0.30"), DN: D("0.66")}
    px = B2.seed_prices({"bid": "0.40", "ask": "0.45"})       # 0.95 <= 0.96: join both
    assert px == {UP: D("0.40"), DN: D("0.55")}
    for b in range(1, 98):
        for spr in (1, 2, 3, 5):
            a = b + spr
            if a >= 100:
                continue
            px = B2.seed_prices({"bid": str(D(b) / 100), "ask": str(D(a) / 100)})
            assert px[UP] + px[DN] <= D("0.96")
            assert px[UP] <= D(b) / 100 and px[DN] <= 1 - D(a) / 100


def test_seed_qty_cut_by_unmatched():
    assert B2.seed_qty({UP: D("0.30"), DN: D("0.66")}) == D("0.60")
    assert B2.seed_qty({UP: D("0.46"), DN: D("0.46")}) == D("0.86")
    for p in range(1, 96):
        x = D(p) / 100
        s = B2.seed_qty({UP: x, DN: D("0.96") - x})
        assert s <= D("0.86") and s * max(x, D("0.96") - x) <= D("0.40")


def test_seed_both_sides_post_only():
    out, tr = B2.propose_base2(qty=q(0, 0), cost=q(0, 0), pending=[], book=BK, t_in_window_s=10)
    assert [(o["side"], o["price"], o["qty"], o["kind"]) for o in out] == [
        (UP, D("0.30"), D("0.60"), "OPEN_2S"), (DN, D("0.66"), D("0.60"), "OPEN_2S")]
    assert all(o["post_only"] for o in out)


def test_completion_price_and_heavy_rests_at_seed():
    # DN seed 0.66 x 0.60 rested; 0.40 filled -> heavy DN, remainder 0.20 rests at 0.66
    own = [(DN, "0.20", "0.66"), (UP, "0.60", "0.30")]
    for t, exp in ((60, D("0.14")), (165, D("0.23")), (230, D("0.30")), (290, D("0.30"))):
        out, tr = B2.propose_base2(qty=q(0, "0.40"), cost=q(0, "0.264"), pending=[], book=BK,
                                   t_in_window_s=t, own=own)
        comp = [o for o in out if o["kind"] == "COMPLEMENT"]
        assert len(comp) == 1 and comp[0]["side"] == UP
        # min(bid 0.30, 1 - d - 0.66, mid 0.31)
        assert comp[0]["price"] == min(D("0.30"), D("0.34") - B2.d_of(t), D("0.31")) == exp or \
            comp[0]["price"] == WW._cent(min(D("0.30"), D("0.34") - B2.d_of(t))), (t, comp)
        heavy = [o for o in out if o["side"] == DN]
        if t < 240:
            assert heavy == [dict(heavy[0], price=D("0.66"), qty=D("0.20"))]
            assert comp[0]["qty"] == D("0.60")          # covers the heavy remainder too
        else:
            assert heavy == []                          # new-exposure cutoff
            assert comp[0]["qty"] == D("0.40")          # filled gap only


def test_completion_never_above_bid_or_mid():
    for b, a, ha, t in itertools.product(("0.05", "0.30", "0.60", "0.90"), ("+1", "+3"),
                                         ("0.10", "0.50", "0.80"), (0, 130, 200, 260, 294)):
        ask = str(D(b) + D(a[1:]) / 100)
        bk = {"bid": b, "ask": ask}
        px = B2.completion_price(UP, bk, t, D(ha))
        if px is not None:
            assert px <= D(b) and px <= (D(b) + D(ask)) / 2
            assert px + D(ha) <= 1 - B2.d_of(t)


def test_no_adds_once_matched():
    out, tr = B2.propose_base2(qty=q("0.60", "0.60"), cost=q("0.18", "0.396"), pending=[], book=BK,
                               t_in_window_s=60, own=[])
    assert out == [] and tr["why_matched"] == "NO_ADDS"


def test_cutoffs():
    out, tr = B2.propose_base2(qty=q(0, 0), cost=q(0, 0), pending=[], book=BK, t_in_window_s=240)
    assert out == [] and tr["why"] == "NEW_EXPOSURE_CUTOFF"
    out, _ = B2.propose_base2(qty=q(0, 0), cost=q(0, 0), pending=[], book=BK, t_in_window_s="239.9")
    assert len(out) == 2
    out, _ = B2.propose_base2(qty=q(0, "0.4"), cost=q(0, "0.264"), pending=[], book=BK, t_in_window_s="294.9")
    assert [o["kind"] for o in out] == ["COMPLEMENT"]
    out, tr = B2.propose_base2(qty=q(0, "0.4"), cost=q(0, "0.264"), pending=[], book=BK, t_in_window_s=295)
    assert out == [] and tr["why"] == "COMPLETE_CUTOFF"


# ---------------------------------------------------------------- payoff break-even completion (pure)
def test_payoff_completion_holds_on_narrow_spread():
    # UP ran away: schedule price 0.14 < bid 0.40; mid 0.41 - 0.028 < 0.40 -> holding has higher EV
    px, tr = B2.payoff_completion(qty=q(0, "0.4"), cost=q(0, "0.264"), side=UP,
                                  book={"bid": "0.40", "ask": "0.42"}, base_px=D("0.14"))
    assert px is None and tr["why"] == "HOLD_PREFERRED"


def test_payoff_completion_fires_on_wide_spread_and_min_payoff_improves():
    bk = {"bid": "0.30", "ask": "0.40"}                      # mid 0.35 - 0.028 > 0.30
    px, tr = B2.payoff_completion(qty=q(0, "0.4"), cost=q(0, "0.264"), side=UP, book=bk, base_px=D("0.14"))
    assert px == D("0.30") and tr["why"] == "PAYOFF_COMPLETE"
    assert D(tr["min_payoff_after"]) > D(tr["min_payoff_before"])


def test_payoff_completion_refuses_when_min_payoff_worsens():
    # completing the filled gap moves the min payoff from -C to -C + g(1 - bid - fee): it improves unless
    # bid + fee >= 1, so condition 1 binds only on fee; condition 2 (EV) is the binding economic test
    px, tr = B2.payoff_completion(qty=q(0, "0.4"), cost=q(0, "0.01"), side=UP,
                                  book={"bid": "0.96", "ask": "0.98"}, base_px=D("0.05"), fee=D("0.05"))
    assert px is None and tr["why"] == "MIN_PAYOFF_NOT_IMPROVED"


def test_payoff_completion_not_moved_away():
    px, tr = B2.payoff_completion(qty=q(0, "0.4"), cost=q(0, "0.2"), side=UP, book=BK, base_px=D("0.30"))
    assert px is None and tr["why"] == "NOT_MOVED_AWAY"


def test_payoff_completion_grid_invariants():
    for b, spr, ha, h in itertools.product(range(5, 95, 7), (1, 2, 4, 8, 12), (10, 40, 66, 90),
                                           ("0", "0.028", "0.05")):
        bid, ask = D(b) / 100, D(b + spr) / 100
        if ask >= 1:
            continue
        qq, cc = q(0, "0.5"), q(0, str(D("0.5") * D(ha) / 100))
        px, tr = B2.payoff_completion(qty=qq, cost=cc, side=UP, book={"bid": str(bid), "ask": str(ask)},
                                      base_px=Z, haircut=D(h))
        if px is not None:
            assert px == bid
            assert (bid + ask) / 2 - D(h) > bid
            assert D(tr["min_payoff_after"]) > D(tr["min_payoff_before"])


def test_losscap_haircut_param():
    c = WW.losscap_config({WW.LOSSCAP_ENV: "BREAKEVEN", WW.LOSSCAP_PARAMS_ENV: '{"haircut": 0.05}'})
    assert c["haircut"] == D("0.05")
    assert WW.losscap_config({WW.LOSSCAP_ENV: "BREAKEVEN", WW.LOSSCAP_PARAMS_ENV: '{"haircut": 0.5}'}) \
        == WW.INVALID
    assert WW.losscap_config({WW.LOSSCAP_ENV: "EV"})["haircut"] == D("0.028")


# ---------------------------------------------------------------- executor (fake venue, real transport)
@pytest.mark.parametrize("val", [None, "OFF", "on"])
def test_exec_off_identical(rig, ww, monkeypatch, val):      # noqa: F811
    """BASE2 off (unset or any value other than ON): the existing set is sent unchanged."""
    if val is None:
        monkeypatch.delenv(B2.ENV, raising=False)
    else:
        monkeypatch.setenv(B2.ENV, val)
    rep, tr = step(rig, "0.30", "0.32", 30.0)
    assert [(s["side"], D(s["price"])) for s in rig.venue.sent] == [(UP, D("0.26")), (DN, D("0.64"))]
    assert "base2" not in tr


def test_exec_off_reprice_sequence_identical(rig, ww, monkeypatch):  # noqa: F811
    monkeypatch.setenv(B2.ENV, "OFF")
    CR.opened_and_down_filled(rig)
    step(rig, "0.30", "0.32", 60.0)
    step(rig, "0.30", "0.32", 62.0)
    assert [(s["side"], D(s["price"]), D(s["qty"])) for s in rig.venue.sent] == [
        (UP, D("0.26"), D("0.5")), (DN, D("0.64"), D("0.5")), (UP, D("0.28"), D("0.5"))]


def test_exec_base2_seed_place_calls(rig, b2):               # noqa: F811
    rep, tr = step(rig, "0.30", "0.32", 30.0)
    assert tr["base2"] is True and tr["why"] == "OK", tr
    sent = [(s["side"], D(s["price"]), D(s["qty"]), s["post_only"]) for s in rig.venue.sent]
    assert sent == [(UP, D("0.30"), D("0.60"), True), (DN, D("0.66"), D("0.60"), True)]
    # unchanged book: the set is kept, no re-send
    step(rig, "0.30", "0.32", 32.0)
    assert len(rig.venue.sent) == 2


def test_exec_base2_completion_heavy_rests(rig, b2):         # noqa: F811
    step(rig, "0.30", "0.32", 30.0)
    rig.venue.fill("v2", "0.40")                             # DN 0.40 of 0.60 at 0.66
    rep, tr = step(rig, "0.30", "0.32", 60.0)                # UP 0.30 cancelled (target 0.14)
    assert rig.venue.cancelled_ids() == ["v1"]
    rep, tr = step(rig, "0.30", "0.32", 62.0)
    s = rig.venue.sent[-1]
    assert (s["side"], D(s["price"]), D(s["qty"]), s["post_only"]) == (UP, D("0.14"), D("0.60"), True)
    live = {r["side"]: r for r in rig.ex.live_orders().values()}
    assert D(live[DN]["price"]) == D("0.66")                # heavy remainder rests at the seed price
    assert all(not x.get("taker") for x in rig.venue.sent)


def test_exec_base2_cutoffs_cancel(rig, b2):                 # noqa: F811
    step(rig, "0.30", "0.32", 30.0)
    rig.venue.fill("v2", "0.40")
    step(rig, "0.30", "0.32", 236.0)                         # reprice: cancel old UP partner
    step(rig, "0.30", "0.32", 238.0)
    # at 240 the heavy remainder (new exposure) is cancelled; completion re-quoted for the filled gap
    for t in (240.0, 242.0, 244.0):
        step(rig, "0.30", "0.32", t)
    live = list(rig.ex.live_orders().values())
    assert not any(r["side"] == DN for r in live)
    ups = [r for r in live if r["side"] == UP]
    assert len(ups) == 1 and D(ups[0]["qty"]) - D(ups[0].get("filled_qty") or 0) == D("0.40")
    step(rig, "0.30", "0.32", 295.0)
    assert rig.ex.live_orders() == {} or all(r.get("cancel_requested") for r in rig.ex.live_orders().values())
    n = len(rig.venue.sent)
    step(rig, "0.30", "0.32", 297.0)
    assert len(rig.venue.sent) == n


def test_exec_base2_no_new_seed_after_cutoff(rig, b2):       # noqa: F811
    rep, tr = step(rig, "0.30", "0.32", 241.0)
    assert rig.venue.sent == [] and tr["why"] == "NEW_EXPOSURE_CUTOFF"


def test_exec_base2_losscap_composes(rig, b2, monkeypatch):  # noqa: F811
    monkeypatch.setenv(WW.LOSSCAP_ENV, "BREAKEVEN")
    step(rig, "0.30", "0.32", 30.0)
    rig.venue.fill("v2", "0.40")
    step(rig, "0.30", "0.40", 60.0)                          # wide spread: mid 0.35 - 0.028 > 0.30
    rep, tr = step(rig, "0.30", "0.40", 62.0)
    assert tr["losscap"]["why"] == "PAYOFF_COMPLETE", tr
    # the resting seed partner at 0.30 already IS the payoff completion: kept, not repriced to 0.14
    assert rig.venue.cancelled_ids() == [] and len(rig.venue.sent) == 2
    ups = [r for r in rig.ex.live_orders().values() if r["side"] == UP]
    assert len(ups) == 1 and D(ups[0]["price"]) == D("0.30")


# ---------------------------------------------------------------- opening filters (default OFF)
def test_filter_config_default_off():
    assert B2.filter_config({}) == {"fast": None, "onesided": None}
    assert B2.filter_config({B2.FAST_ENV: "x", B2.ONESIDED_ENV: "0.9"}) == {"fast": None, "onesided": None}
    assert B2.filter_config({B2.FAST_ENV: "0.07"})["fast"] == D("0.07")


def test_opening_filter_pure():
    f = {"fast": D("0.07"), "onesided": None}
    assert B2.opening_filter([], 30, BK, None)[0] is True
    assert B2.opening_filter([], 30, BK, f)[1]["why"] == "NO_LOOKBACK"
    assert B2.opening_filter([(10, "0.30", "0.32")], 30, BK, f)[0] is True
    ok, tr = B2.opening_filter([(10, "0.20", "0.22")], 30, BK, f)
    assert not ok and tr["why"] == "FAST_MOVE"
    g = {"fast": None, "onesided": D("0.03")}
    ok, tr = B2.opening_filter([(10, "0.27", "0.32")], 30, BK, g)       # bid +0.03, ask flat
    assert not ok and tr["why"] == "ONE_SIDED_MOVE"
    assert B2.opening_filter([(10, "0.27", "0.29")], 30, BK, g)[0] is True  # both moved


def test_propose_filter_blocks_seed_only():
    f = {"fast": D("0.07"), "onesided": None}
    out, tr = B2.propose_base2(qty=q(0, 0), cost=q(0, 0), pending=[], book=BK, t_in_window_s=30,
                               hist=[(10, "0.10", "0.12")], filt=f)
    assert out == [] and tr["why"] == "OPENING_FILTER:FAST_MOVE"
    out, tr = B2.propose_base2(qty=q(0, "0.4"), cost=q(0, "0.264"), pending=[], book=BK, t_in_window_s=30,
                               hist=[(10, "0.10", "0.12")], filt=f)
    assert [o["kind"] for o in out] == ["COMPLEMENT"]                  # completion is never filtered


def test_exec_fast_filter(rig, b2, monkeypatch):            # noqa: F811
    monkeypatch.setenv(B2.FAST_ENV, "0.07")
    rep, tr = step(rig, "0.30", "0.32", 10.0)
    assert rig.venue.sent == [] and tr["why"] == "OPENING_FILTER:NO_LOOKBACK"
    for t in (12.0, 14.0, 16.0, 18.0, 20.0, 22.0, 24.0):
        step(rig, "0.30", "0.32", t)
    assert rig.venue.sent == []                               # lookback 15 s not yet available until 25
    rep, tr = step(rig, "0.45", "0.47", 26.0)                 # moved 0.15 vs t=10
    assert rig.venue.sent == [] and tr["why"] == "OPENING_FILTER:FAST_MOVE"
    rep, tr = step(rig, "0.30", "0.32", 28.0)                 # vs t=12: unchanged
    assert len(rig.venue.sent) == 2, tr
