"""L5_BTC5M_STEP_ACCOUNT_SNAPSHOT (default OFF): within one executor step,
the venue's open-order and position lists read by the first
`account_exposure` are reused by later calls, so a second order in the
same step does not spend two more signed reads (and the read limiter's
wait). Offline; a counting fake venue. Nothing here is venue evidence."""
from __future__ import annotations

import collections
from decimal import Decimal as D

from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    M15, MARKET, Rig, Venue, armed, clean_env, rig)


class Counting(Venue):
    def __init__(self):
        super().__init__()
        self.calls = collections.Counter()

    def open_orders(self):
        self.calls["open_orders"] += 1
        return super().open_orders()

    def positions(self):
        self.calls["positions"] += 1
        return super().positions()


def _rig(tmp_path):
    return Rig(tmp_path, venue=Counting())


def test_flag_is_off_by_default(monkeypatch):
    monkeypatch.delenv(X.STEP_ACCOUNT_SNAPSHOT_ENV, raising=False)
    assert X.step_account_snapshot_on() is False
    for v in ("0", "yes", "true", " 2"):
        monkeypatch.setenv(X.STEP_ACCOUNT_SNAPSHOT_ENV, v)
        assert X.step_account_snapshot_on() is False
    monkeypatch.setenv(X.STEP_ACCOUNT_SNAPSHOT_ENV, "1")
    assert X.step_account_snapshot_on() is True


def test_off_every_call_reads_the_venue(tmp_path, armed, monkeypatch):
    monkeypatch.delenv(X.STEP_ACCOUNT_SNAPSHOT_ENV, raising=False)
    r = _rig(tmp_path)
    r.ex._step_acct_armed = True          # even if armed, the flag rules
    r.ex.account_exposure()
    r.ex.account_exposure()
    assert r.venue.calls == {"open_orders": 2, "positions": 2}


def test_on_reuses_rows_within_a_step_and_recomputes_own(
        tmp_path, armed, monkeypatch):
    monkeypatch.setenv(X.STEP_ACCOUNT_SNAPSHOT_ENV, "1")
    r = _rig(tmp_path)
    r.venue.extra_open = [{"id": "f1", "clientOrderId": "l5f-" + "c" * 24,
                           "marketSlug": M15, "qty": "0.6",
                           "remainingQuantity": "0.4"}]
    r.ex._step_acct_armed, r.ex._step_acct_rows = True, None
    a = r.ex.account_exposure()
    b = r.ex.account_exposure()
    assert r.venue.calls == {"open_orders": 1, "positions": 1}
    assert "rows_source" not in a and b["rows_source"] == "STEP_SNAPSHOT"
    assert a["other_usd"] == b["other_usd"] == D("0.40")
    assert a["unknown"] is b["unknown"] is False


def test_not_armed_outside_a_step(tmp_path, armed, monkeypatch):
    monkeypatch.setenv(X.STEP_ACCOUNT_SNAPSHOT_ENV, "1")
    r = _rig(tmp_path)
    r.ex.account_exposure()
    r.ex.account_exposure()
    assert r.venue.calls == {"open_orders": 2, "positions": 2}


def test_snapshot_expires(tmp_path, armed, monkeypatch):
    monkeypatch.setenv(X.STEP_ACCOUNT_SNAPSHOT_ENV, "1")
    r = _rig(tmp_path)
    r.ex._step_acct_armed = True
    r.ex.account_exposure()
    r.tick(X.STEP_ACCOUNT_SNAPSHOT_MAX_AGE_S + 0.01)
    r.ex.account_exposure()
    assert r.venue.calls == {"open_orders": 2, "positions": 2}


def test_a_failed_read_is_never_cached(tmp_path, armed, monkeypatch):
    monkeypatch.setenv(X.STEP_ACCOUNT_SNAPSHOT_ENV, "1")
    r = _rig(tmp_path)
    r.ex._step_acct_armed = True
    r.venue.account_error = ConnectionError("down")
    assert r.ex.account_exposure()["unknown"] is True
    assert getattr(r.ex, "_step_acct_rows", None) is None
    r.venue.account_error = None
    assert r.ex.account_exposure()["unknown"] is False


def test_step_starts_and_ends_without_a_snapshot(tmp_path, armed,
                                                 monkeypatch):
    monkeypatch.setenv(X.STEP_ACCOUNT_SNAPSHOT_ENV, "1")
    r = _rig(tmp_path)
    r.ex._step_acct_rows = (0.0, (), ())   # stale leftover
    r.step()
    assert r.ex._step_acct_rows is None
    assert r.ex._step_acct_armed is False


import pytest  # noqa: E402


@pytest.mark.parametrize("flag", ["", "1"])
def test_step_places_the_same_order_on_and_off(tmp_path, armed, monkeypatch,
                                               flag):
    """Same scripted step, flag off and on: the same order is sent."""
    monkeypatch.setenv(X.STEP_ACCOUNT_SNAPSHOT_ENV, flag)
    r = _rig(tmp_path)
    rep = r.step()
    assert rep["action"] == "OPEN_FAVORITE"
    assert r.sent() == [("UP", D("0.58"), D("0.17"))]
