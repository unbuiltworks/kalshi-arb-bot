"""Pending settlements survive a restart, are booked once, and an unreadable
ledger is never read as "nothing pending".

Context (2026-12-09 campaign, 12 traded windows 1415z-1510z): every
SESSION_REPORT closed with VENUE_SETTLEMENT_NOT_SEEN and the post-restart
process logged pending_count 0, which looked like a dropped pending set.
The logs showed otherwise -- each window was booked by the mid-window
settlement pass in the following window, before the restart -- but the
property is pinned here so a restart can never drop one:

  * windows with fills, process restarts before settlement -> the pending
    set is rebuilt from the durable ledger alone;
  * the venue then settles -> booked exactly once; another restart and
    another pass book nothing twice;
  * a corrupt or truncated ledger fails closed: pending is UNREADABLE
    (raises / reported as an error), never an empty list.
"""
from __future__ import annotations

import datetime as dt
import os

import pytest

from decimal import Decimal as D

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R

T0 = dt.datetime(2026, 12, 9, 15, 40, tzinfo=dt.timezone.utc)
W = ["cpc-btc-updown-5m-2026-12-09-%sz" % t
     for t in ("1415", "1420", "1425")]


class Venue:
    def open_orders(self):
        return []

    def positions(self):
        return []


class Settles:
    def __init__(self, table):
        self.table = dict(table)

    def settlement(self, slug):
        px = self.table.get(slug)
        if px is None:
            return {"market": slug, "state": "MARKET_STATE_OPEN",
                    "settlement_px": None, "terminal": False,
                    "not_terminal_reason": "STATE_NOT_TERMINAL"}
        return {"market": slug, "state": "MARKET_STATE_EXPIRED",
                "settlement_px": D(px), "terminal": True,
                "not_terminal_reason": None}


def path(tmp_path):
    return str(tmp_path / "btc5m" / "btc5m_ledger.json")


def boot(tmp_path):
    """A fresh process on the same volume."""
    return X.Btc5mExecutor(Venue(), path(tmp_path), now_fn=lambda: T0)


def fill(ex, market, side, qty, price):
    coid = "%st-%s-%s" % (X.COID_PREFIX, market[-5:], side)
    ex._ledger["orders"][coid] = {
        "client_order_id": coid, "market": market, "side": side,
        "price": price, "qty": qty, "venue_order_id": "V" + coid,
        "state": X.FILLED, "filled_qty": qty,
        "filled_cost": str(D(price) * D(qty)),
        "created_at": T0.isoformat(), "reason": "STRADDLE_LEG",
        "slot": 0, "klass": "OPEN", "claim_sid": "s1"}
    leg = ex._ledger["inventory"].setdefault(market, {}).setdefault(
        side, {"qty": "0", "cost": "0"})
    leg["qty"] = str(D(leg["qty"]) + D(qty))
    leg["cost"] = str(D(leg["cost"]) + D(price) * D(qty))
    ex._save_or_halt()


def trade_windows(tmp_path):
    ex = boot(tmp_path)
    for m in W:
        fill(ex, m, X.C.UP, "0.09", "0.53")
        fill(ex, m, X.C.DOWN, "0.09", "0.43")
    return ex


class TestRestartKeepsPending:

    def test_windows_with_fills_are_pending_before_restart(self, tmp_path):
        assert trade_windows(tmp_path).pending_settlement() == sorted(W)

    def test_restart_restores_every_pending_window(self, tmp_path):
        trade_windows(tmp_path)
        again = boot(tmp_path)
        assert again._ledger_ok
        assert again.pending_settlement() == sorted(W)

    def test_reconcile_after_restart_considers_them(self, tmp_path):
        trade_windows(tmp_path)
        out = R.reconcile_pending(boot(tmp_path), Settles({}))
        assert out["considered"] == len(W)
        assert sorted(p["market"] for p in out["pending"]) == sorted(W)

    def test_partial_settlement_then_restart_keeps_the_rest(self, tmp_path):
        ex = trade_windows(tmp_path)
        R.reconcile_pending(ex, Settles({W[0]: 0}))
        assert boot(tmp_path).pending_settlement() == sorted(W[1:])


class TestBookedOnce:

    def test_settled_once_across_restarts(self, tmp_path):
        trade_windows(tmp_path)
        venue = Settles({W[0]: 0, W[1]: 1, W[2]: 1})
        first = R.reconcile_pending(boot(tmp_path), venue)
        assert sorted(s["market"] for s in first["settled"]) == sorted(W)
        assert not any(s["already"] for s in first["settled"])
        booked = dict(boot(tmp_path)._ledger["settled"])
        assert sorted(booked) == sorted(W)
        # pairs of 0.09 at 0.53 + 0.43 = 0.0864 cost, redeem 0.09
        for m in W:
            assert D(str(booked[m]["settlement_pnl"])) == D("0.0036")

        second_ex = boot(tmp_path)
        assert second_ex.pending_settlement() == []
        second = R.reconcile_pending(second_ex, venue)
        assert second["considered"] == 0 and second["settled"] == []
        assert boot(tmp_path)._ledger["settled"] == booked

    def test_a_duplicate_settle_call_writes_nothing(self, tmp_path):
        ex = trade_windows(tmp_path)
        ex.settle(W[0], False)
        before = dict(boot(tmp_path)._ledger["settled"])
        again = boot(tmp_path)
        rec = again.settle(W[0], False)
        assert rec.get("already_settled")
        assert boot(tmp_path)._ledger["settled"] == before

    def test_contradictory_settlement_is_refused(self, tmp_path):
        ex = trade_windows(tmp_path)
        ex.settle(W[0], False)
        with pytest.raises(ValueError):
            boot(tmp_path).settle(W[0], True)


class TestUnreadableLedgerFailsClosed:

    def _corrupt(self, tmp_path, text):
        trade_windows(tmp_path)
        with open(path(tmp_path), "w", encoding="utf-8") as fh:
            fh.write(text)
        return boot(tmp_path)

    @pytest.mark.parametrize("text", ['{"version": ', "not json", "[]", ""])
    def test_pending_is_unreadable_not_empty(self, tmp_path, text):
        ex = self._corrupt(tmp_path, text)
        assert not ex._ledger_ok
        with pytest.raises(X.PendingSettlementUnreadable):
            ex.pending_settlement()

    def test_reconcile_reports_an_error_not_zero(self, tmp_path):
        ex = self._corrupt(tmp_path, '{"version": ')
        out = R.reconcile_pending(ex, Settles({m: 1 for m in W}))
        assert out.get("error") == "PendingSettlementUnreadable"
        assert out["settled"] == []

    def test_the_corrupt_file_is_never_overwritten(self, tmp_path):
        ex = self._corrupt(tmp_path, '{"version": ')
        R.reconcile_pending(ex, Settles({m: 1 for m in W}))
        with open(path(tmp_path), encoding="utf-8") as fh:
            assert fh.read() == '{"version": '

    def test_truncated_real_ledger(self, tmp_path):
        trade_windows(tmp_path)
        with open(path(tmp_path), encoding="utf-8") as fh:
            whole = fh.read()
        with open(path(tmp_path), "w", encoding="utf-8") as fh:
            fh.write(whole[: len(whole) // 2])
        with pytest.raises(X.PendingSettlementUnreadable):
            boot(tmp_path).pending_settlement()

    def test_no_temp_file_left_after_atomic_writes(self, tmp_path):
        trade_windows(tmp_path)
        left = [f for f in os.listdir(os.path.dirname(path(tmp_path)))
                if ".tmp." in f]
        assert left == []
