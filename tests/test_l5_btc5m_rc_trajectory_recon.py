"""Release candidate: trajectory accumulation + flat-settlement reconciliation.

A window grown by trajectory accumulation that ends FULLY MATCHED settles to
a venue-flat row the account ledger never books; the next window must not be
refused for it. One that ends with a residual is still refused until the
ledger books it.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

from src import l5_btc5m_controller as C
from src import l5_btc5m_runner as RUN

from tests.test_l5_btc5m_execution import MARKET, armed, clean_env  # noqa
from tests.test_l5_btc5m_trajectory_accumulation import (  # noqa: F401
    SWING, drive, fill_resting, payoffs, production, rig, trajectory,
)

CAMP = {"L5_BTC5M_PROBE_CAMPAIGN": "{}"}


def _recon(rig, booked):
    h = rig.ex.settled_history()[MARKET]
    now = h["at"] + dt.timedelta(seconds=900)
    o = RUN.OwnSettled.of({MARKET: h["pnl"]}, {MARKET: h})
    day = now.date().isoformat()
    return RUN.campaign_reconciliation(o, {"utc_day": day,
        "retired_results_utc_day": {"utc_day": day, "results": booked}},
        now, {RUN.PROBE.CAMPAIGN_DOC_ENV: "{}"})


def test_a_balanced_trajectory_window_reconciles(rig, trajectory):
    path = drive(rig, SWING, fill_resting)
    inv = rig.ex.inventory(MARKET)
    assert inv[C.UP]["qty"] == inv[C.DOWN]["qty"]
    assert min(path[-1]) > D("0.02")
    rig.tick(400)
    out = rig.ex.settle(MARKET, False)
    assert out["residual_qty"] == 0 and out["settlement_pnl"] > 0
    r = _recon(rig, {})
    assert r["ok"] is True and r["matched_flat_not_booked"] == [MARKET]


def test_a_residual_window_still_waits_for_the_ledger(rig, trajectory):
    def only_up(rig_, _b):
        for oid in rig_.working():
            if rig_.venue.by_oid[oid]["side"] == C.UP:
                rig_.venue.fill(oid)
    drive(rig, SWING, only_up, t_end=40.0)
    #: with a DOWN order still open, settlement is provisional: no row
    assert rig.ex.settle(MARKET, False)["provisional"] is True
    assert MARKET not in (rig.ex.settled_history() or {})
    rig.ex.end_of_window(MARKET)
    for _ in range(5):
        rig.tick(5)
        rig.ex.end_of_window(MARKET)
    out = rig.ex.settle(MARKET, False)
    assert out["provisional"] is False, out
    assert out["residual_qty"] > 0
    r = _recon(rig, {})
    assert r["ok"] is False
    r = _recon(rig, {MARKET: str(out["settlement_pnl"])})
    assert r["ok"] is True
