"""Losses the venue's fills show and the account ledger lacks count
against the cumulative ceiling. Only ever downward. Any report that is
absent, not a REPORT, incomplete, zero-pass, stale or unreadable refuses
new exposure (fail closed, 2026-12-08)."""
from decimal import Decimal as D

import pytest

from tests.test_l5_btc5m_lifetime_own_losses import (   # noqa: F401
    life_of, own, read)
from tests.test_l5_btc5m_runner import venue_basis_block as vb


def test_a_normal_zero_report_changes_nothing():
    r = read(own({}), venue_basis=vb("0"))
    assert r["ok"] and life_of(r) == D("-40")
    assert r["venue_basis_state"] == "REPORT"
    assert D(r["venue_basis_losses_added_usd"]) == 0


def test_a_missing_loss_is_added_to_the_lifetime_figure():
    r = read(own({}), venue_basis=vb("-1.25"))
    assert r["ok"]
    assert life_of(r) == D("-41.25")
    assert D(r["venue_basis_losses_added_usd"]) == D("-1.25")
    assert r["venue_basis_state"] == "REPORT"
    # unchanged arithmetic: room = min(50 + 0, 75 + -41.25)
    assert D(r["loss_room_usd"]) == D("33.75")


def test_it_can_bind_the_cumulative_ceiling():
    r = read(own({}), life="-74.50", venue_basis=vb("-0.60"))
    assert r["ok"] is False
    assert r["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"


def test_the_restart_case_of_2026_12_07_refuses():
    """-82.48 booked, -8.06 venue basis, ceiling 85: before the fix a null
    summary read as room +2.52. It must refuse."""
    r = read(own({}), life="-82.48", cumulative_loss_ceiling_usd="85",
             venue_basis={"state": "REPORT", "applied": False,
                          "passes_completed": 0, "summary": None})
    assert r["ok"] is False
    assert r["reason"] == "VENUE_BASIS_NO_COMPLETED_PASS"
    ok = read(own({}), life="-82.48", cumulative_loss_ceiling_usd="85",
              venue_basis=vb("-8.06"))
    assert ok["ok"] is False
    assert ok["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert life_of(ok) == D("-90.54")


def test_a_null_summary_refuses():
    r = read(own({}), venue_basis={"state": "REPORT", "applied": False,
                                   "passes_completed": 3, "summary": None})
    assert r["ok"] is False and r["reason"] == "VENUE_BASIS_NO_COMPLETED_PASS"


@pytest.mark.parametrize("passes", [0, None, -1, "1", True])
def test_zero_or_unreadable_passes_completed_refuses(passes):
    r = read(own({}), venue_basis=vb("-1.00", passes=passes))
    assert r["ok"] is False and r["reason"] == "VENUE_BASIS_NO_COMPLETED_PASS"


@pytest.mark.parametrize("age_s", [3 * 3600 + 1, 86400])
def test_a_stale_report_refuses(age_s):
    r = read(own({}), venue_basis=vb("-1.00", age_s=age_s))
    assert r["ok"] is False and r["reason"] == "VENUE_BASIS_STALE"


def test_a_report_from_the_future_refuses():
    r = read(own({}), venue_basis=vb("-1.00", age_s=-60))
    assert r["ok"] is False and r["reason"] == "VENUE_BASIS_STALE"


@pytest.mark.parametrize("at", [None, "", "yesterday", "2026-11-12T00:00:00"])
def test_an_undated_report_refuses(at):
    r = read(own({}), venue_basis=vb("-1.00", as_of=at))
    assert r["ok"] is False and r["reason"] == "VENUE_BASIS_UNDATED"


@pytest.mark.parametrize("fc", [False, None, "true"])
def test_an_incomplete_pass_refuses(fc):
    r = read(own({}), venue_basis=vb("-1.00", feed_complete=fc))
    assert r["ok"] is False and r["reason"] == "VENUE_BASIS_PASS_INCOMPLETE"


@pytest.mark.parametrize("adj", [None, "n/a", "2.34", "100"])
def test_an_unreadable_or_upward_figure_refuses(adj):
    r = read(own({}), venue_basis=vb(adj))
    assert r["ok"] is False and r["reason"] == "VENUE_BASIS_FIGURE_UNREADABLE"


def test_the_pending_upward_total_is_never_read():
    r = read(own({}), venue_basis=vb(
        "0", upward_difference_pending_usd="97.31"))
    assert r["ok"] and life_of(r) == D("-40")


def test_nothing_published_refuses():
    r = read(own({}), venue_basis=None)
    assert r["ok"] is False and r["reason"] == "VENUE_BASIS_NOT_PUBLISHED"


@pytest.mark.parametrize("state", ["OFF", "UNAVAILABLE", "APPLY", ""])
def test_any_state_but_report_refuses(state):
    blk = vb("-5")
    blk["state"] = state
    r = read(own({}), venue_basis=blk)
    assert r["ok"] is False
    assert r["reason"] == "VENUE_BASIS_STATE_%s" % state
