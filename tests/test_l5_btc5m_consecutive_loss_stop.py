"""Automatic consecutive-loss stop (larger BTC5m package, 2026-12-10).

Halt-document fields `stop_consecutive_losses` / `stop_loss_per_window_usd`:
K consecutive settled campaign windows each <= -usd refuse
CONSECUTIVE_LOSS_STOP, latch the campaign terminal (no submissions, own
resting orders cancelled by exact id), hold across a restart (durable
ledger) and never clear on a later result.
"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_campaign_loss_halt import (     # noqa: F401
    NOW, START, A, B, C_, doc, hist)
from tests.test_l5_btc5m_hold_release import (          # noqa: F401
    T0, armed, live, rig, wander)

STOP = {"stop_consecutive_losses": 3, "stop_loss_per_window_usd": "0.15",
        "max_loss_usd": "2.00"}
CONSEC = X.CAMPAIGN_CONSEC_TERMINAL_REFUSAL


def v(d, h):
    return X.campaign_loss_verdict(d, h, NOW)


def test_absent_fields_change_nothing():
    r = v(doc({A: "-0.20", B: "-0.20"}), hist(**{A: "-0.20", B: "-0.20"}))
    assert r["ok"] and "stop_consecutive_losses" not in r


def test_three_consecutive_losses_stop():
    r = v(doc({A: "-0.15", B: "-0.30"}, **STOP),
          hist(**{A: "-0.15", B: "-0.30", C_: "-0.16"}))
    assert not r["ok"] and r["reason"] == X.CONSEC_STOP_REASON
    assert r["stop_markets"] == [A, B, C_]
    assert D(r["room_usd"]) > 0                  # not the budget: the streak


def test_two_losses_do_not_stop_and_report_the_run():
    r = v(doc({A: "-0.20", B: "-0.20"}, **STOP),
          hist(**{A: "-0.20", B: "-0.20"}))
    assert r["ok"] and r["consecutive_losses_now"] == 2


@pytest.mark.parametrize("mid", ["-0.1499", "0.02"])
def test_a_smaller_loss_or_a_win_breaks_the_run(mid):
    r = v(doc({A: "-0.20", B: mid}, **STOP),
          hist(**{A: "-0.20", B: mid, C_: "-0.20"}))
    assert r["ok"] and r["consecutive_losses_now"] == 1


def test_worse_of_ledger_and_venue_counts():
    r = v(doc({A: "-0.20", B: "-0.148"}, **STOP),
          hist(**{A: "-0.20", B: "-0.152", C_: "-0.20"}))
    assert not r["ok"] and r["reason"] == X.CONSEC_STOP_REASON


def test_a_later_win_never_clears_it():
    h = hist(**{A: "-0.20", B: "-0.20", C_: "-0.20"})
    later = "cpc-btc-updown-5m-2026-11-21-2340z"
    h[later] = {"at": NOW - dt.timedelta(minutes=1), "pnl": D("0.50")}
    r = v(doc({A: "-0.20", B: "-0.20"}, **STOP), h)
    assert not r["ok"] and r["reason"] == X.CONSEC_STOP_REASON


@pytest.mark.parametrize("over", [
    {"stop_consecutive_losses": 3},
    {"stop_loss_per_window_usd": "0.15"},
    {"stop_consecutive_losses": 1, "stop_loss_per_window_usd": "0.15"},
    {"stop_consecutive_losses": True, "stop_loss_per_window_usd": "0.15"},
    {"stop_consecutive_losses": 3, "stop_loss_per_window_usd": "0"},
    {"stop_consecutive_losses": 3, "stop_loss_per_window_usd": 0.15},
    {"stop_consecutive_losses": 3, "stop_loss_per_window_usd": "9"}])
def test_incomplete_or_out_of_range_refuses(over):
    r = v(doc(**over), {})
    assert not r["ok"]
    assert r["reason"] == "CAMPAIGN_LOSS_HALT_STOP_UNREADABLE"


# ------------------------------------------- through the real executor

def _losing_rows(rig, monkeypatch, n=3, pnl="-0.16"):
    d = X.campaign_loss_halt_doc()
    d.update(stop_consecutive_losses=3, stop_loss_per_window_usd="0.15",
             max_loss_usd="2.00")
    for i in range(n):
        m = "cpc-btc-updown-5m-2026-01-0%dz" % (i + 1)
        rig.ex._ledger["settled"][m] = {
            "settled_at": (T0 + dt.timedelta(seconds=i + 1)).isoformat(),
            "settlement_pnl": pnl}
    assert rig.ex._save_or_halt()
    monkeypatch.setenv(X.CAMPAIGN_LOSS_HALT_ENV, json.dumps(d))


def test_stop_pauses_and_cancels_own_orders(rig, monkeypatch):
    wander(rig, 2)
    resting = set(rig.working())
    assert resting, "precondition: something rests"
    n_sent = len(rig.venue.sent)
    _losing_rows(rig, monkeypatch)
    reps = [rig.tick(5).go(t=20.0 + 5 * i, bid="0.50", ask="0.51")
            for i in range(3)]
    assert len(rig.venue.sent) == n_sent
    assert resting <= set(rig.venue.cancelled_ids())
    assert rig.ex.live_orders() == {}
    for r in reps:
        assert r["action"] == "CAMPAIGN_TERMINAL"
        assert r["campaign_terminal"]["reason"] == CONSEC
        assert r["campaign_terminal"]["can_submit"] is False


def test_two_losses_keep_quoting(rig, monkeypatch):
    _losing_rows(rig, monkeypatch, n=2)
    steps = wander(rig, 4, start=2)
    assert sum(s["placed"] for s in steps) > 0
    assert rig.ex._campaign_terminal is None


def test_stop_holds_after_restart_with_resting_orders(rig, monkeypatch):
    wander(rig, 2)
    resting = set(rig.working())
    assert resting
    #: the losses land on disk, then the process dies before any step
    _losing_rows(rig, monkeypatch)
    n_sent = len(rig.venue.sent)
    rig.restart()
    assert rig.ex._campaign_terminal is None       # nothing in memory
    rep = rig.tick(5).go(t=40.0, bid="0.50", ask="0.51")
    assert rep["action"] == "CAMPAIGN_TERMINAL"
    assert rep["campaign_terminal"]["reason"] == CONSEC
    assert resting <= set(rig.venue.cancelled_ids())
    assert len(rig.venue.sent) == n_sent
    #: and never auto-resumes, even if a later window wins
    rig.ex._ledger["settled"]["cpc-btc-updown-5m-2026-01-09z"] = {
        "settled_at": (T0 + dt.timedelta(seconds=30)).isoformat(),
        "settlement_pnl": "0.40"}
    assert rig.ex._save_or_halt()
    rig.restart()
    steps = wander(rig, 3, start=10)
    assert sum(s["placed"] for s in steps) == 0
    assert len(rig.venue.sent) == n_sent
