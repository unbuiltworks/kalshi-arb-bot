"""S1-only risk limits (L5_BTC5M_SIZE_S1_LIMITS; only with L5_BTC5M_SIZE_ALTERNATE=ON in an S1 window).
S0 windows keep tonight's limits exactly. Offline; mechanism and arithmetic only, not venue evidence."""
from __future__ import annotations

import json
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW

S1 = json.dumps({"unmatched_usd": "0.80", "window_loss_usd": "0.80"})
LANE = {"L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD": "0.40", "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD": "0.50"}
UP, DN = WW.UP, WW.DOWN
Z = {UP: D("0"), DN: D("0")}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k, v in LANE.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(WW.SIZE_ENV, "ON")
    monkeypatch.setenv(WW.SIZE_S1_LIMITS_ENV, S1)
    WW.set_size_arm(None)
    yield
    WW.set_size_arm(None)


def _lane_limits():
    """what the executor passes (`_winwin_limits`): env readers + side 1.20 + exposure 2.00"""
    return {"unmatched_usd": X.straddle_max_unmatched_usd(D("0")),
            "window_loss_usd": X.straddle_max_window_loss_usd(D("0")),
            "side_usd": D("1.20"), "exposure_usd": D("2.00")}


def _opening(pu, pd, limits):
    """the pre-pair ladder of `propose_set` (`_check` k = 1, 0.5, 0.25) on a flat opening at these prices"""
    for k in (D("1"), D("0.5"), D("0.25")):
        rk = WW.subset_risk(dict(Z), dict(Z), [(UP, k, pu, D("0")), (DN, k, pd, D("0"))], limits)
        if rk["ok"] and k * (pu + pd) <= D("2.00"):
            return k, rk
    return None, rk


def test_s0_limits_identical_to_lane():
    WW.set_size_arm("S0")
    assert X.straddle_max_unmatched_usd(D("0")) == D("0.40")
    assert X.straddle_max_window_loss_usd(D("0")) == D("0.50")
    assert WW.bound_limits(_lane_limits()) == {"unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"),
                                               "side_usd": D("1.20"), "exposure_usd": D("2.00")}
    ex = SimpleNamespace(params=SimpleNamespace(straddle_max_unmatched_usd=D("0.40")))
    assert X.Btc5mExecutor._unmatched_cap(ex) == D("0.40")


def test_s1_limits_apply_only_in_s1():
    WW.set_size_arm("S1")
    assert X.straddle_max_unmatched_usd(D("0")) == D("0.80")
    assert X.straddle_max_window_loss_usd(D("0")) == D("0.80")
    lim = WW.bound_limits(_lane_limits())
    assert lim["unmatched_usd"] == D("0.80") and lim["window_loss_usd"] == D("0.80")
    assert lim["side_usd"] == D("1.20") and lim["exposure_usd"] == D("2.00")
    ex = SimpleNamespace(params=SimpleNamespace(straddle_max_unmatched_usd=D("0.40")))
    assert X.Btc5mExecutor._unmatched_cap(ex) == D("0.80")
    WW.set_size_arm(None)
    assert X.straddle_max_unmatched_usd(D("0")) == D("0.40")


@pytest.mark.parametrize("raw", ["", "junk", "[]", "{}", '{"unmatched_usd": "-1"}', '{"side_usd": "5"}',
                                 '{"unmatched_usd": true}', '{"unmatched_usd": "NaN"}'])
def test_s1_malformed_fails_closed(monkeypatch, raw):
    monkeypatch.setenv(WW.SIZE_S1_LIMITS_ENV, raw)
    WW.set_size_arm("S1")
    assert X.straddle_max_unmatched_usd(D("0")) == D("0.40")
    assert X.straddle_max_window_loss_usd(D("0")) == D("0.50")


def test_s1_env_cannot_exceed_code_maximum(monkeypatch):
    monkeypatch.setenv(WW.SIZE_S1_LIMITS_ENV, json.dumps({"unmatched_usd": "5", "window_loss_usd": "2"}))
    WW.set_size_arm("S1")
    assert X.straddle_max_unmatched_usd(D("0")) == D("0.80")
    assert X.straddle_max_window_loss_usd(D("0")) == D("0.80")


def test_flag_off_no_override(monkeypatch):
    monkeypatch.delenv(WW.SIZE_ENV)
    WW.SIZE_STATE.update(arm="S1", open_qty=D("1.0"))
    assert X.straddle_max_unmatched_usd(D("0")) == D("0.40")


#: (UP price, DOWN price) -> expected opening scale under S1 limits / under S0 limits
ADMISSION = [
    ((D("0.45"), D("0.45")), D("1"), D("0.5")),
    ((D("0.48"), D("0.48")), D("1"), D("0.5")),
    ((D("0.20"), D("0.72")), D("1"), D("0.5")),
    ((D("0.30"), D("0.62")), D("1"), D("0.5")),
    ((D("0.70"), D("0.25")), D("1"), D("0.5")),
    ((D("0.80"), D("0.15")), D("1"), D("0.5")),
    ((D("0.85"), D("0.12")), D("0.5"), D("0.25")),
]


@pytest.mark.parametrize("px,s1,s0", ADMISSION)
def test_opening_admission_table(px, s1, s0):
    WW.set_size_arm("S1")
    k1, _ = _opening(*px, WW.bound_limits(_lane_limits()))
    WW.set_size_arm("S0")
    k0, _ = _opening(*px, WW.bound_limits(_lane_limits()))
    assert (k1, k0) == (s1, s0)


def test_propose_set_s1_places_one_contract_per_side():
    from tests import test_l5_btc5m_winwin_twosided as T
    cfg = WW.config({WW.PARAMS_ENV: T.TWO})
    WW.set_size_arm("S1")
    out, _ = WW.propose_set(qty=dict(Z), cost=dict(Z), pending=[], fills=[], book={"bid": "0.55", "ask": "0.57"},
                            t_in_window_s=10, cfg=cfg, cap_usd=D("2"), limits=_lane_limits())
    assert [o["qty"] for o in out] == [D("1.0"), D("1.0")]
    WW.set_size_arm("S0")
    out0, _ = WW.propose_set(qty=dict(Z), cost=dict(Z), pending=[], fills=[], book={"bid": "0.55", "ask": "0.57"},
                             t_in_window_s=10, cfg=cfg, cap_usd=D("2"), limits=_lane_limits())
    assert [o["qty"] for o in out0] == [D("0.50"), D("0.50")]


# ---------------------------------------------------------------- campaign room with two unsettled S1 windows
def _resv_cap(monkeypatch, *, settled_losses, pending_worst):
    """`_reservation_cap` (the cap the shared reservation enforces on every submission) under a persistent
    envelope (aggregate 2.00, daily 5.00) and a campaign document (max_loss 2.00)."""
    monkeypatch.setattr(X.PMODE, "envelope", lambda now=None: {
        "ok": True, "scope": {"max_daily_loss_usd": D("5.00"), "max_aggregate_usd": D("2.00")}})
    room = D("2.00") - settled_losses
    monkeypatch.setattr(X, "campaign_loss_verdict", lambda d, h, n: {"ok": room > 0, "room_usd": str(room),
                                                                      "reason": None})
    ex = SimpleNamespace(day_settled_pnl=lambda now: -settled_losses, settled_history=lambda: [],
                         pending_worst_case_usd=lambda exclude=None: pending_worst)
    return X.Btc5mExecutor._reservation_cap(ex, "m3", None, {})


def test_two_unsettled_one_legged_s1_windows_bound_the_third(monkeypatch):
    """worst case: two unsettled S1 windows each holding one filled 1.0 leg at 0.80 (worst 0.80 each, the S1
    window-loss bound). The room left for a new window is 2.00 - 1.60 = 0.40 < a 1.0 pair (~0.90), so the
    campaign cannot exceed 2.00 even if all three windows lose their whole worst case."""
    cap, why = _resv_cap(monkeypatch, settled_losses=D("0"), pending_worst=D("1.60"))
    assert why is None and cap == D("0.40")
    assert D("1.60") + cap <= D("2.00")
    cap, why = _resv_cap(monkeypatch, settled_losses=D("0.40"), pending_worst=D("1.60"))
    assert cap is None and why[0] == "CAMPAIGN_LOSS_HALT:UNSETTLED_WORST_CASE_EXHAUSTS_ROOM"


def test_new_s1_opening_with_two_pending_never_exceeds_room(monkeypatch):
    for settled in (D("0"), D("0.30"), D("0.90")):
        for pend in (D("0"), D("0.80"), D("1.60")):
            cap, why = _resv_cap(monkeypatch, settled_losses=settled, pending_worst=pend)
            if cap is not None:
                assert settled + pend + cap <= D("2.00")
                assert cap <= D("2.00")


def test_s1_window_loss_above_probe_grant_is_refused_by_the_probe():
    """DOCUMENTED CONSTRAINT: the behaviour probe requires the window-loss ceiling in force to sit inside the
    campaign document's max_window_loss_usd, whose code maximum is CAMPAIGN_MAX_WINDOW_LOSS_USD (0.50). An S1
    window at 0.80 is therefore refused by the probe (no EV waiver, accumulation arm BASELINE) unless that
    code maximum and the document are raised -- an owner decision, not made here."""
    from dataclasses import replace
    from src import l5_behaviour_probe as P
    from src import l5_btc5m_controller as C
    assert P.CAMPAIGN_MAX_WINDOW_LOSS_USD == D("0.50")
    p = replace(C.Params(), entry_mode="STRADDLE", straddle_book_relative=True, straddle_requote_ticks=1,
                straddle_max_window_loss_usd=D("0.80"))
    assert P.preconditions(p, {"max_window_loss_usd": "0.50"}) == "PROBE_LOSS_CEILING_LOOSER_THAN_APPROVED"
