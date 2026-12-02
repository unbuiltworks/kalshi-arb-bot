"""Adversarial review of the incremental (index) attestation path."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_activity_index as AIX
from src import l5_venue_cost_attestation as VCA
from tests.test_l5_incremental_attestation import (
    MA, Clock, LogFeed, attested, base_rows, build_index, drive, new_store,
    settle, _pace, on)  # noqa: F401
from tests.test_l5_venue_cost_attestation import fill


def _rec(s, m):
    return [r for r in s.state.get("cost_basis_corrections") or []
            if r.get("market") == m]


def test_duplicate_trade_under_another_kind_is_not_double_counted(
        tmp_path, on):
    """Same trade id re-served under a different `type`: a different index
    key. Must refuse (TRADE_ID_REPEATED), never attest 2x."""
    s = new_store(tmp_path)
    feed = LogFeed(base_rows())
    att, clock = VCA.Attestor(), Clock()
    build_index(att, s, feed, clock)
    a = fill(MA, "UP", "5", "0.08", "T-A", "V-A", t="2026-11-13T16:06:00Z")
    a2 = json.loads(json.dumps(a))
    a2["type"] = "trade"
    feed.push(a2, a)
    settle(s, MA, qty="10")
    out = drive(att, s, feed, clock, until=lambda o: "evaluated" in o)[-1]
    assert not attested(s, MA)
    assert out["evaluated"][0].get("deferred_to_full_walk") is True


def test_index_save_failure_must_not_wedge_the_full_walk(tmp_path, on,
                                                         monkeypatch):
    """Any doubt => full walk. If the index cannot be saved (disk full,
    read-only volume) after a head walk closes, the attestor must still
    reach the full walk. At da006acdd the closed FeedWalk stays in
    `self.walk`; every later tick re-merges it (now latching a false
    KNOWN_ROW_REORDERED anomaly in memory) and raises again: the bound
    market is never attested by anything."""
    s = new_store(tmp_path)
    feed = LogFeed(base_rows())
    att, clock = VCA.Attestor(), Clock()
    build_index(att, s, feed, clock)

    def boom(self):
        raise OSError("ENOSPC")
    monkeypatch.setattr(AIX.ActivityIndex, "save", boom)
    feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                   t="2026-11-13T16:06:00Z"))
    settle(s, MA)
    for _ in range(200):
        try:
            att.step(s, feed, clock.tick())
        except OSError:
            pass                      # the runner swallows every fault
        if attested(s, MA):
            break
    assert attested(s, MA), (type(att.walk).__name__,
                             att._idx.data.get("anomaly"))


RESIDUAL = pytest.mark.xfail(strict=True, reason=(
    "RESIDUAL RISK (review of da006acdd, not fixed here): between "
    "verification walks the index trusts that no row changes or is "
    "inserted BELOW its boundary; the exact-quantity rule is not a "
    "complete backstop for that, and a correction written from the index "
    "is durable before the next verification can latch. Live mode now "
    "needs L5_INCREMENTAL_ATTESTATION_SHADOW_CLEARED; shadow mode measures "
    "this on the real feed (test_l5_incremental_attestation_shadow)."))


@RESIDUAL
def test_pair_inserted_below_boundary_lets_a_short_index_attest(
        tmp_path, monkeypatch):
    """The docstring's backstop ("a fill the index missed makes the venue
    quantity differ from the held quantity") is not true under VENUE_NET:
    the ledger holds UP 5 (the venue's netted position); the venue's fills
    are UP 5 (at the head) plus a completed pair UP 3 / DOWN 3 inserted
    BELOW the boundary. The full walk attests VENUE_NET with all 11
    shares' cost; the index, missing both pair rows, attests GROSS with a
    different cost -- a short index passing the exact-quantity check."""
    rows = base_rows()

    def run(incremental, tmp):
        s = new_store(tmp)
        feed = LogFeed(rows)
        att, clock = VCA.Attestor(), Clock()
        if incremental:
            build_index(att, s, feed, clock)
        feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"))
        feed.rows.insert(20, fill(MA, "UP", "3", "0.40", "T-P1", "V-P1",
                                  t="2026-11-13T16:05:00Z"))
        feed.rows.insert(21, fill(MA, "DOWN", "3", "0.40", "T-P2", "V-P2",
                                  t="2026-11-13T16:05:00Z"))
        settle(s, MA, qty="5")
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        return s

    a, b = tmp_path / "full", tmp_path / "idx"
    a.mkdir()
    b.mkdir()
    monkeypatch.delenv(AIX.ENV, raising=False)
    s_full = run(False, a)
    monkeypatch.setenv(AIX.ENV, AIX.TOKEN)
    monkeypatch.setenv(AIX.CLEARED_ENV, "1")
    s_idx = run(True, b)
    full_pnl = s_full.state["retired_markets"][MA]["settlement_pnl"]
    idx_pnl = s_idx.state["retired_markets"][MA]["settlement_pnl"]
    # the index must never write a figure the full walk would not
    assert not attested(s_idx, MA) or D(idx_pnl) == D(full_pnl), (
        full_pnl, idx_pnl,
        _rec(s_idx, MA)[0]["activity_walk"]["by"] if _rec(s_idx, MA)
        else None)


@RESIDUAL
def test_trade_corrected_in_place_below_boundary(tmp_path, on):
    """Same trade id, same quantity, corrected price, changed in place
    below the boundary (not re-served at the head). The index attests the
    stale price; verification latches only afterwards."""
    s = new_store(tmp_path)
    rows = base_rows()
    rows.insert(15, fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                         t="2026-11-13T16:06:00Z"))
    feed = LogFeed(rows)
    att, clock = VCA.Attestor(), Clock()
    build_index(att, s, feed, clock)
    i = next(i for i, r in enumerate(feed.rows)
             if r.get("trade", {}).get("id") == "T-A")
    feed.rows[i] = fill(MA, "UP", "5", "0.30", "T-A", "V-A",
                        t="2026-11-13T16:06:00Z")
    settle(s, MA)
    drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
    if attested(s, MA):
        # the venue now says 5 x 0.30 = 1.50; the full walk would write -1.50
        assert D(s.state["retired_markets"][MA]["settlement_pnl"]) == \
            D("-1.50")
