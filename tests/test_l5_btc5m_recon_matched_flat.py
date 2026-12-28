"""A FULLY MATCHED window is invisible to the account ledger (live 2026-12-03).

2005z bought UP 0.08 and DOWN 0.08. The venue books DOWN as selling YES, so
its position row nets to flat (bought 0.08, sold 0.08); the account service
retires only rows it sees drift on, so 2005z was never booked and every
later campaign window was refused CAMPAIGN_LEDGER_NOT_RECONCILED. 2015z
(one-sided, -0.0462) was booked within ten minutes.

The correction is narrow: a due market missing from the ledger passes only
when the lane's durable settled row is fully matched (residual 0), not
provisional, on the authenticated cost basis, with a result >= 0 equal to
the lane's own figure. Every other missing row still fails closed, and the
loss figure is untouched (it adds min(0, o) = 0 for such a row anyway).
"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_runner as RUN
from src import l5_origin as ORIGIN

from tests.test_l5_btc5m_probe_campaign import NOW, M1, M2, CAMP, risk, recon
from tests.test_l5_btc5m_execution import MARKET, armed, clean_env  # noqa
from tests.test_l5_btc5m_continuous_participation import Rig6  # noqa: E402


def row(pnl, residual="0", basis=ORIGIN.BASIS_AUTHENTICATED, prov=False,
        age=2500, fees=True, unresolved=(), venue_fees=None):
    return {"at": NOW - dt.timedelta(seconds=age), "pnl": D(pnl),
            "residual_qty": None if residual is None else D(residual),
            "cost_basis": basis, "provisional": prov, "fees_in_cost": fees,
            "unresolved_orders": list(unresolved),
            "venue_fees_usd": None if venue_fees is None else D(venue_fees)}


def own(rows, pnls=None):
    pnls = pnls or {m: r["pnl"] for m, r in rows.items()}
    return RUN.OwnSettled.of({m: D(str(v)) for m, v in pnls.items()}, rows)


def test_the_live_2005z_case_passes():
    r = recon(own({M1: row("0.0024")}), risk({}))
    assert r["ok"] is True, r
    assert r["matched_flat_not_booked"] == [M1]


def test_beside_a_booked_one_sided_loss_both_reconcile():
    r = recon(own({M1: row("0.0024"), M2: row("-0.0462", residual="0.07")}),
              risk({M2: "-0.04620000"}))
    assert r["ok"] is True and r["failed"] == {}


@pytest.mark.parametrize("bad", [
    row("0.0024", residual="0.01"),                 # not fully matched
    row("-0.0100"),                                  # matched above $1
    row("0.0024", residual=None),                    # unreadable
    row("0.0024", basis="ESTIMATED"),                # not authenticated
    row("0.0024", prov=True),                        # provisional
    row("0.0024", prov=None),                        # unknown
    row("0.0024", fees=False),                       # fees not in cost
    row("0.0024", fees=None),                        # old row, unknown
    row("0.0024", unresolved=["c1"]),                # open/uncertain order
    row("0", residual="0.00000001"),                 # fractional residual
])
def test_anything_else_missing_still_fails_closed(bad):
    r = recon(own({M1: bad}), risk({}))
    assert r["ok"] is False
    assert r["failed"] == {M1: "NOT_IN_THE_ACCOUNT_LEDGER"}


def test_own_figure_must_agree_with_the_durable_row():
    r = recon(own({M1: row("0.0024")}, pnls={M1: "0.0500"}), risk({}))
    assert r["ok"] is False


def test_a_one_sided_loss_the_ledger_has_not_booked_still_stops():
    r = recon(own({M2: row("-0.0462", residual="0.07")}), risk({}))
    assert r["failed"] == {M2: "NOT_IN_THE_ACCOUNT_LEDGER"}


def test_a_booked_matched_row_is_still_compared():
    r = recon(own({M1: row("0.0024")}), risk({M1: "-0.0500"}))
    assert r["ok"] is False and r["failed"][M1].startswith("DIFFERS:")


def test_unpublished_ledger_still_stops():
    assert recon(own({M1: row("0.0024")}), risk(None))["ok"] is False


def test_loss_figure_is_unchanged_for_a_flat_row():
    """The account-risk loss addition never credits the gain: with nothing
    booked it adds exactly the one-sided loss, the flat row adds 0."""
    o = own({M1: row("0.0024"), M2: row("-0.0462", residual="0.07")})
    add, full, _g = RUN._own_not_in_account_ledger(o, risk({}))
    assert add == D("-0.0462") and sorted(full) == sorted([M1, M2])


from tests.test_l5_btc5m_probe_completion_e2e import (  # noqa: E402
    production, put,                                     # noqa: F401
)
from src import l5_behaviour_probe as P                  # noqa: E402
from src import l5_btc5m_execution as X                  # noqa: E402


def test_end_to_end_matched_window_through_the_durable_ledger(
        tmp_path, production, monkeypatch):
    put(monkeypatch, completion=P.COMPLETION_PAYOFF_AWARE)
    rig = Rig6(tmp_path, max_live_orders=X.live_order_bound(),
               ev_waiver_fn=P.evaluate)
    rig.go(t=2.0, bid="0.45", ask="0.46")
    assert rig.fill_all() == 2
    rig.go(t=7.0, bid="0.45", ask="0.46")
    inv = rig.ex.inventory(MARKET)
    assert inv[C.UP]["qty"] == inv[C.DOWN]["qty"] > 0
    rig.tick(400)
    out = rig.ex.settle(MARKET, True)
    h = rig.ex.settled_history()[MARKET]
    assert h["residual_qty"] == 0 and h["provisional"] is False
    assert h["cost_basis"] == ORIGIN.BASIS_AUTHENTICATED
    assert h["fees_in_cost"] is True and h["unresolved_orders"] == []
    assert h["pnl"] == D(str(out["settlement_pnl"]))
    #: duplicate settlement writes nothing new and the row is unchanged
    again = rig.ex.settle(MARKET, True)
    assert again.get("already_settled") is True
    assert rig.ex.settled_history()[MARKET] == h
    #: restart: a fresh executor on the same durable ledger reads the same
    rig2 = Rig6(tmp_path, max_live_orders=X.live_order_bound(),
                ev_waiver_fn=P.evaluate)
    assert rig2.ex.settled_history()[MARKET] == h
    #: and the reconciliation verdict follows the result's sign
    o = RUN.OwnSettled.of({MARKET: h["pnl"]},
                          {MARKET: dict(h, at=NOW - dt.timedelta(seconds=900))})
    r = RUN.campaign_reconciliation(o, {"utc_day": NOW.date().isoformat(),
        "retired_results_utc_day": {"utc_day": NOW.date().isoformat(),
                                    "results": {}}}, NOW, CAMP)
    assert r["ok"] is (h["pnl"] >= 0), (h, r)


@pytest.mark.parametrize("m", ["cpc-btc-updown-5m-2026-12-04-0000z",
                               "cpc-btc-updown-5m-2026-12-03-2355z",
                               "cpc-eth-updown-5m-2026-12-04-1200z"])
def test_generic_any_balanced_market(m):
    r = recon(own({m: row("0.00000001")}), risk({}))
    assert r["ok"] is True and r["matched_flat_not_booked"] == [m]
    assert recon(own({m: row("0")}), risk({}))["ok"] is True   # exactly 0


def test_eventual_ledger_arrival_is_compared_not_exempted():
    o = own({M1: row("0.0024")})
    assert recon(o, risk({M1: "0.0024"}))["ok"] is True
    assert recon(o, risk({M1: "0.0024"}))["matched_flat_not_booked"] == []
    r = recon(o, risk({M1: "-0.0300"}))
    assert r["ok"] is False and r["failed"][M1].startswith("DIFFERS:")


def test_within_grace_still_waits(monkeypatch):
    monkeypatch.setenv(RUN.CAMPAIGN_OVERLAP_ENV, RUN.CAMPAIGN_OVERLAP_TOKEN)
    r = recon(own({M1: row("0.0024", age=5)}), risk({}))
    assert r["grace_s"] > 0
    assert M1 in r["within_grace"] and r["matched_flat_not_booked"] == []
    monkeypatch.delenv(RUN.CAMPAIGN_OVERLAP_ENV)
    r = recon(own({M1: row("0.0024", age=5)}), risk({}))
    assert r["within_grace"] == [] and r["matched_flat_not_booked"] == [M1]


def test_legacy_row_passes_only_on_zero_venue_fees():
    """2005z's row predates `fees_in_cost`; the venue reported $0 fees."""
    assert recon(own({M1: row("0.0024", fees=None, venue_fees="0")}),
                 risk({}))["ok"] is True
    for vf in ("0.0001", None):
        assert recon(own({M1: row("0.0024", fees=None, venue_fees=vf)}),
                     risk({}))["ok"] is False
