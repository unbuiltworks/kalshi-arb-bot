"""POSITIONS_LAGGING classified as transient (opt-in, default OFF)."""
import datetime as dt

import pytest

from src import l5_arm_reserve_allowlist as RA

import test_l5_arm_reserve_allowlist as T

OWN = "cpc-btc-updown-5m-2026-12-12-1155z"
OTHER = "cpc-btc-updown-5m-2026-12-12-1150z"
NOW = T.NOW


@pytest.fixture(autouse=True)
def _reset():
    RA._LAG_STATE = None
    yield
    RA._LAG_STATE = None


def warm(e, now=NOW):
    """Start the budget a full lookback before `now` (strict warm-up)."""
    RA.positions_lag_clean(
        now=now - dt.timedelta(seconds=RA.POSITIONS_LAGGING_LOOKBACK_S),
        campaign_id=T.CID, env=e)


def snap(alerts=("POSITIONS_LAGGING:1",), mism=None, count=None,
         evaluated=True):
    mism = [{"market": OWN, "venue_net": "5", "journal_net": "0"}] \
        if mism is None else mism
    s = T.snapshot(alerts=alerts)
    blk = s["account_risk"][T.SNAP.BLOCK_KEY]
    blk = dict(blk)
    blk["reconciliation"] = dict(
        blk["reconciliation"],
        positions={"evaluated": evaluated, "mismatches": mism,
                   "mismatch_count": len(mism) if count is None else count})
    return blk


def env(on=True, **kw):
    e = T.env()
    if on:
        e[RA.POSITIONS_LAGGING_ENV] = "1"
    e.update(kw)
    return e


def cov(filled="5", left="0", left_usd="0", n_open=0, unc=0, cxl=0,
        basis=RA.POSITIONS_LAGGING_COVERAGE_BASIS):
    return {"basis": basis, "filled_qty": filled, "open_left_qty": left,
            "open_left_usd": left_usd, "open_orders": n_open,
            "uncertain_orders": unc, "cancel_requested_orders": cxl}


OWN_P = {OWN: {"worst_case_usd": "1.20", "coverage": cov()}}


def chk(s, e, now=NOW, own=OWN_P):
    return RA.check(s, now=now, campaign_id=T.CID, env=e, own_pending=own)


def sec(n):
    return NOW + dt.timedelta(seconds=n)


CLEAN = dict(alerts=(), mism=[])


# ------------------------------------------------------------ basic pass

def test_transient_own_fill_lag_passes_within_grace():
    e = env()
    warm(e)
    out = chk(snap(), e)
    assert out["ok"] is True, out
    # an episode is charged at least MIN_EPISODE_S from its start
    assert out["positions_lagging"]["markets"] == {OWN: 30.0}
    assert chk(snap(), e, now=sec(50))["ok"] is True
    assert chk(snap(), e, now=sec(100))["ok"] is True
    assert chk(snap(), e, now=sec(150))["ok"] is True
    assert chk(snap(), e, now=sec(175))["ok"] is True


def test_lag_past_grace_refuses_and_keeps_refusing():
    e = env()
    warm(e)
    for t in range(0, 181, 30):
        assert chk(snap(), e, now=sec(t))["ok"] is True
    out = chk(snap(), e, now=sec(200))
    assert out["ok"] is False and out["reason"].endswith("ALERTS_PRESENT")
    assert out["positions_lagging"]["why"] == "PAST_GRACE"
    assert not chk(snap(), e, now=sec(230))["ok"]


def test_grace_env_is_capped():
    e = env(**{RA.POSITIONS_LAGGING_GRACE_ENV: "99999"})
    warm(e)
    for t in range(0, 600, 50):
        assert chk(snap(), e, now=sec(t))["ok"], t
    assert chk(snap(), e, now=sec(599))["ok"]
    assert not chk(snap(), e, now=sec(601))["ok"]
    RA._LAG_STATE = None
    e2 = env(**{RA.POSITIONS_LAGGING_GRACE_ENV: "x"})
    warm(e2)
    assert not chk(snap(), e2)["ok"]


# ------------------------------------------------- grace cannot restart

def test_one_clean_snapshot_does_not_reset_the_budget():
    e = env()
    warm(e)
    for t in (0, 50, 100):
        assert chk(snap(), e, now=sec(t))["ok"]
    chk(snap(**CLEAN), e, now=sec(110))          # one clean snapshot
    out = chk(snap(), e, now=sec(120))
    assert out["ok"], out                          # 110 s used + new episode
    assert out["positions_lagging"]["markets"] == {OWN: 140.0}
    assert chk(snap(), e, now=sec(170))["ok"]      # 110 + 50
    assert not chk(snap(), e, now=sec(200))["ok"]  # budget, not timer
    assert chk(snap(), e, now=sec(200))["positions_lagging"]["why"] == \
        "PAST_GRACE"


def test_flicker_cannot_extend_grace():
    e = env()
    warm(e)
    t, passed = 0, 0
    while t < 900:
        r = chk(snap(), e, now=sec(t))
        passed += int(r["ok"])
        chk(snap(**CLEAN), e, now=sec(t + 5))
        t += 10
    # each episode is charged at least MIN_EPISODE_S; the cap also binds
    assert passed <= RA.POSITIONS_LAGGING_EPISODES
    assert passed * RA.POSITIONS_LAGGING_MIN_EPISODE_S <= 180 + 30


def test_episode_cap_per_campaign():
    e = env(**{RA.POSITIONS_LAGGING_EPISODES_ENV: "2"})
    warm(e)
    assert chk(snap(), e, now=sec(0))["ok"]
    chk(snap(**CLEAN), e, now=sec(1))
    assert chk(snap(), e, now=sec(1000))["ok"]
    chk(snap(**CLEAN), e, now=sec(1001))
    out = chk(snap(), e, now=sec(3000))
    assert not out["ok"]
    assert out["positions_lagging"]["why"] == "EPISODE_CAP"


def test_budget_refills_only_after_lookback():
    e = env()
    warm(e)
    for t in range(0, 181, 30):
        chk(snap(), e, now=sec(t))
    assert not chk(snap(), e, now=sec(200))["ok"]
    chk(snap(**CLEAN), e, now=sec(210))
    assert not chk(snap(), e, now=sec(500))["ok"]      # still in lookback
    chk(snap(**CLEAN), e, now=sec(510))
    assert chk(snap(), e, now=sec(1200))["ok"]          # old episodes aged out


# -------------------------------------------------------------- restarts

def test_fresh_process_starts_strict_without_state_file():
    e = env()
    out = chk(snap(), e)          # no warm-up: a fresh budget refuses
    assert not out["ok"]
    assert out["positions_lagging"]["why"] == "BUDGET_WARMING_UP"


def test_restart_with_state_file_keeps_used_budget(tmp_path):
    e = env(**{RA.POSITIONS_LAGGING_STATE_ENV: str(tmp_path / "lag.json")})
    warm(e)
    for t in range(0, 151, 50):
        assert chk(snap(), e, now=sec(t))["ok"]
    RA._LAG_STATE = None                        # process restart
    assert chk(snap(), e, now=sec(170))["ok"]  # same episode continues
    RA._LAG_STATE = None
    assert not chk(snap(), e, now=sec(200))["ok"]


def test_restart_without_state_file_is_strict_again():
    e = env()
    warm(e)
    assert chk(snap(), e)["ok"]
    RA._LAG_STATE = None                         # restart: nothing persisted
    out = chk(snap(), e, now=sec(10))
    assert out["positions_lagging"]["why"] == "BUDGET_WARMING_UP"


def test_unreadable_state_file_refuses(tmp_path):
    p = tmp_path / "lag.json"
    p.write_text("{not json")
    e = env(**{RA.POSITIONS_LAGGING_STATE_ENV: str(p)})
    out = chk(snap(), e)
    assert out["positions_lagging"]["why"] == "STATE_UNREADABLE"


def test_unwritable_state_path_refuses(tmp_path):
    e = env(**{RA.POSITIONS_LAGGING_STATE_ENV:
               str(tmp_path / "missing_dir" / "lag.json")})
    out = chk(snap(), e)
    assert out["ok"] is False
    assert out["positions_lagging"]["why"] == "STATE_WRITE_FAILED"


def test_other_campaign_state_starts_strict(tmp_path):
    p = str(tmp_path / "lag.json")
    e = env(**{RA.POSITIONS_LAGGING_STATE_ENV: p})
    RA.positions_lag_clean(now=NOW - dt.timedelta(hours=2),
                           campaign_id="other-campaign", env=e)
    RA._LAG_STATE = None
    out = chk(snap(), e)
    assert out["positions_lagging"]["why"] == "BUDGET_WARMING_UP"


def test_clock_regression_refuses():
    e = env()
    warm(e)
    assert chk(snap(), e, now=sec(100))["ok"]
    assert chk(snap(), e, now=sec(50))["positions_lagging"]["why"] == \
        "CLOCK_REGRESSED"


# ------------------------------------------------------ worst-case coverage

def _own(**kw):
    w = kw.pop("worst", "1.20")
    return {OWN: {"worst_case_usd": w, "coverage": cov(**kw)}}


def test_resting_order_covered_passes():
    e = env()
    warm(e)
    assert chk(snap(), e, own=_own(filled="0", left="5", left_usd="2.00",
                                   n_open=1, worst="2.00"))["ok"]


def test_partial_fill_plus_rest_covered_passes():
    e = env()
    warm(e)
    assert chk(snap(), e, own=_own(filled="2", left="3", left_usd="1.20",
                                   n_open=1, worst="2.00"))["ok"]


def test_cancel_requested_late_fill_covered_passes():
    e = env()
    warm(e)
    assert chk(snap(), e, own=_own(filled="0", left="5", left_usd="2.00",
                                   n_open=1, cxl=1, worst="2.00"))["ok"]


def test_uncertain_cancel_counted_at_full_size_passes():
    e = env()
    warm(e)
    assert chk(snap(), e, own=_own(filled="0", left="5", left_usd="2.00",
                                   n_open=1, unc=1, cxl=1,
                                   worst="2.00"))["ok"]


def test_worst_case_below_open_notional_refuses():
    e = env()
    warm(e)
    out = chk(snap(), e, own=_own(filled="0", left="5", left_usd="2.00",
                                  n_open=1, worst="1.00"))
    assert out["positions_lagging"]["why"] == "WORST_CASE_BELOW_OPEN_NOTIONAL"


def test_lag_larger_than_own_quantity_refuses():
    # venue 5 vs journal 0, but the lane holds/rests only 3 contracts
    e = env()
    warm(e)
    out = chk(snap(), e, own=_own(filled="1", left="2", left_usd="0.80",
                                  n_open=1))
    assert out["positions_lagging"]["why"] == "LAG_EXCEEDS_OWN_QUANTITY"


@pytest.mark.parametrize("own,why", [
    ({OWN: {"worst_case_usd": "1.20"}}, "COVERAGE_NOT_STATED"),
    (_own(basis="OTHER"), "COVERAGE_NOT_STATED"),
    (_own(left=None), "COVERAGE_UNREADABLE"),
    (_own(left="-1"), "COVERAGE_UNREADABLE"),
    (_own(n_open=1, left="0"), "COVERAGE_INCONSISTENT"),
    (_own(n_open=0, left="2", left_usd="0.8"), "COVERAGE_INCONSISTENT"),
])
def test_missing_or_bad_coverage_refuses(own, why):
    e = env()
    warm(e)
    out = chk(snap(), e, own=own)
    assert out["ok"] is False
    assert out["positions_lagging"]["why"] == why


# -------------------------------------------- everything else refuses

def test_unexplained_market_refuses():
    e = env()
    warm(e)
    m = [{"market": OTHER, "venue_net": "3", "journal_net": "0"}]
    out = chk(snap(mism=m), e)
    assert out["ok"] is False
    assert out["positions_lagging"]["why"] == "NOT_OWN_RECENT_MARKET"
    m2 = m + [{"market": OWN, "venue_net": "5", "journal_net": "0"}]
    assert not chk(snap(alerts=("POSITIONS_LAGGING:2",), mism=m2), e)["ok"]
    assert not chk(snap(), e, own=None)["ok"]
    assert not chk(snap(), e, own={OWN: {"worst_case_usd": None,
                                         "coverage": cov()}})["ok"]


@pytest.mark.parametrize("kw", [
    {"count": 2}, {"evaluated": False},
    {"mism": [{"market": OWN, "venue_net": "5", "journal_net": None}]},
    {"mism": [{"market": OWN, "venue_net": "x", "journal_net": "0"}]},
    {"alerts": ("POSITIONS_LAGGING:2",)},
])
def test_incomplete_or_unreadable_refuses(kw):
    e = env()
    warm(e)
    assert not chk(snap(**kw), e)["ok"]


@pytest.mark.parametrize("alerts", [
    ("CASH_SURPLUS_NOT_CREDITED:0.10",),
    ("POSITIONS_LAGGING:1", "CASH_SHORTFALL_RESERVED:0.10"),
    ("POSITIONS_LAGGING:0",), ("POSITIONS_LAGGING:x",),
    ("POSITION_MISMATCH:1",),
])
def test_any_other_alert_still_refuses(alerts):
    e = env()
    warm(e)
    out = chk(snap(alerts=alerts), e)
    assert out["ok"] is False and out["reason"].endswith("ALERTS_PRESENT")
    assert "positions_lagging" not in out


def test_position_mismatch_reason_refuses():
    e = env()
    warm(e)
    s = snap()
    s["reconciliation"] = dict(s["reconciliation"],
                               reasons=["POSITION_MISMATCH:1"])
    out = chk(s, e)
    assert out["ok"] is False and out["reason"].endswith("REASONS_PRESENT")


def test_unquantified_markets_refuse_even_with_lag_ok():
    e = env()
    warm(e)
    s = snap()
    s["reserve"] = dict(s["reserve"], unquantified_markets=1)
    out = chk(s, e)
    assert out["ok"] is False
    assert out["reason"].endswith("UNQUANTIFIED_PRESENT")


def test_flag_off_identical_to_strict():
    for v in (None, "0", "true"):
        e = env(on=False)
        if v is not None:
            e[RA.POSITIONS_LAGGING_ENV] = v
        out = chk(snap(), e)
        strict = RA.check(snap(), now=NOW, campaign_id=T.CID, env=T.env(),
                          own_pending=OWN_P)
        assert out == strict and out["ok"] is False
        assert "positions_lagging" not in out
    assert RA._LAG_STATE is None


# ----------------------------------------------- the lane's own context

def test_runner_context_states_full_coverage(monkeypatch):
    from src import l5_btc5m_runner as R
    from src import l5_btc5m_execution as X
    from src import l5_btc5m_controller as C
    from src import l5_behaviour_probe as PROBE
    from decimal import Decimal as D

    class Ex:
        _ledger = {"orders": {
            "a": {"market": OWN, "state": X.LIVE, "qty": "5",
                  "filled_qty": "2", "price": "0.40"},
            "b": {"market": OWN, "state": X.LIVE, "qty": "3",
                  "filled_qty": "0", "price": "0.50",
                  "cancel_requested": True},
            "c": {"market": OWN, "state": X.UNCERTAIN, "qty": "4",
                  "filled_qty": "0", "price": "0.30",
                  "cancel_requested": True},
            "d": {"market": OWN, "state": X.CANCELLED, "qty": "9",
                  "filled_qty": "0", "price": "0.90"}}}

        def pending_settlement(self):
            return [OWN]

        def inventory(self, m):
            return {C.UP: {"qty": D("2"), "cost": D("0.80")},
                    C.DOWN: {"qty": D("0"), "cost": D("0")}}

        def fees_paid(self, m):
            return {C.UP: D("0")}

    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    monkeypatch.setenv(R.NOT_THIS_LANE_ENV, "")
    got = R.own_pending_reserve_context(Ex(), NOW, covers=lambda m, n: True)
    c = got[OWN]["coverage"]
    assert c["basis"] == RA.POSITIONS_LAGGING_COVERAGE_BASIS
    assert (c["open_orders"], c["uncertain_orders"],
            c["cancel_requested_orders"]) == (3, 1, 2)
    assert D(c["open_left_qty"]) == 3 + 3 + 4
    assert D(c["open_left_usd"]) == D("1.20") + D("1.50") + D("1.20")
    assert D(got[OWN]["worst_case_usd"]) == D("0.80") + D("3.90")
    assert D(c["filled_qty"]) == 2

    # an open row with an unreadable price or overfill is strict (None)
    Ex._ledger["orders"]["a"]["filled_qty"] = "6"
    assert R.own_pending_reserve_context(Ex(), NOW,
                                         covers=lambda m, n: True) is None
