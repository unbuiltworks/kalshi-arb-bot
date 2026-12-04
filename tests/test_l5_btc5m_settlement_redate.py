"""The one-time correction of 2026-12-04: rows BTC5m discovery booked with
no date floor move to their settlement day; P&L and lifetime unchanged."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_live_execution as LX
from src import l5_pmus_live_runner as R

from tests.test_l5_btc5m_ledger_discovery import (  # noqa: F401
    M, UP_HEAVY, MATCHED, go, go_m, store, _env)

BOOKED = "2026-12-04T02:06:07.944368+00:00"
OLD = "cpc-btc-updown-5m-2026-11-16-0505z"


def as_booked_live(s, *markets):
    """What the live ledger holds: rows stamped with the processing time."""
    for m in markets:
        s.state["retired_markets"][m]["t"] = BOOKED
        s.state["retired_markets"][m].pop("booked_at", None)
    s.save()


@pytest.fixture
def two(tmp_path, monkeypatch):
    monkeypatch.setenv(LX.BTC5M_SETTLE_FLOOR_ENV, "2026-11-16")
    s = store(tmp_path)
    assert go(s, UP_HEAVY, "0")["retired"]                     # -0.0220
    assert go_m(s, OLD, [("D1", "NO", "2", "0.08")], "0")["retired"]
    as_booked_live(s, M, OLD)
    return s


def spec(**over):
    rows = [{"market": M, "settlement_pnl": "-0.0220",
             "settled_at": "2026-12-03T22:50:00+00:00",
             "booked_day": "2026-12-04"},
            {"market": OLD, "settlement_pnl": "1.84",
             "settled_at": "2026-11-16T05:10:00+00:00",
             "booked_day": "2026-12-04"}]
    for k, v in over.items():
        rows[0][k] = v
    return rows


DEC4 = dt.datetime(2026, 12, 4, 12, tzinfo=dt.timezone.utc).timestamp()
DEC3 = dt.datetime(2026, 12, 3, 23, tzinfo=dt.timezone.utc).timestamp()
NOV16 = dt.datetime(2026, 11, 16, 12, tzinfo=dt.timezone.utc).timestamp()


def test_moves_rows_off_the_processing_day_keeping_pnl(two):
    s = two
    life = s.realized_today()
    assert s.realized_current_utc_day(now=DEC4) == D("1.8180")  # the bug
    out = s.redate_settlement_rows(correction_id="X", rows=spec())
    assert out["applied"] and out["rows"] == 2
    assert D(out["settlement_pnl_moved_usd"]) == D("1.8180")
    assert s.realized_today() == life                       # lifetime kept
    assert s.realized_current_utc_day(now=DEC4) == D(0)     # room restored
    assert s.retired_results_current_utc_day(now=DEC4) == {}
    assert s.realized_current_utc_day(now=DEC3) == D("-0.0220")
    assert s.realized_current_utc_day(now=NOV16) == D("1.84")
    row = s.state["retired_markets"][M]
    assert row["booked_at"] == BOOKED and row["redated_by"] == "X"
    assert row["settlement_pnl"] == "-0.0220"


def test_applies_once_and_survives_restart(two, tmp_path):
    assert two.redate_settlement_rows(correction_id="X", rows=spec())[
        "applied"]
    s2 = LX.InventoryStore(str(tmp_path / "inv.json"))
    again = s2.redate_settlement_rows(correction_id="X", rows=spec())
    assert again["reason"] == "ALREADY_APPLIED"
    assert s2.realized_current_utc_day(now=DEC4) == D(0)
    assert len(s2.state["settlement_redate_log"]) == 1


@pytest.mark.parametrize("over,reason", [
    ({"settlement_pnl": "-0.0221"}, "PNL_DIFFERS"),
    ({"settled_at": "2026-12-03T22:45:00+00:00"},
     "SETTLED_AT_NOT_THE_WINDOW_END"),
    ({"booked_day": "2026-12-05"}, "NOT_STAMPED_ON_THE_BOOKED_DAY"),
    ({"market": "cpc-btc-updown-5m-2026-12-03-2355z",
      "settled_at": "2026-12-04T00:00:00+00:00"}, "ROW_ABSENT"),
])
def test_any_mismatch_refuses_the_whole_batch(two, over, reason):
    before = {m: dict(r) for m, r in two.state["retired_markets"].items()}
    out = two.redate_settlement_rows(correction_id="X", rows=spec(**over))
    assert not out["applied"] and out["reason"] == reason
    assert two.state["retired_markets"] == before            # nothing moved
    assert not two.state.get("settlement_redate_log")


def test_refuses_a_row_that_is_not_a_btc5m_feed_row(two):
    two.state["retired_markets"][M]["pnl_provenance"] = "VERIFIED_L5"
    out = two.redate_settlement_rows(correction_id="X", rows=spec())
    assert out["reason"] == "NOT_A_BTC5M_FEED_ROW"


def test_startup_hook_needs_the_exact_approval(two, monkeypatch):
    monkeypatch.setattr(R, "BTC5M_REDATE_ROWS",
                        [{k: v for k, v in r.items() if k != "booked_day"}
                         for r in spec()])
    monkeypatch.delenv(R.BTC5M_REDATE_APPROVED_ENV, raising=False)
    assert R.redate_btc5m_discovery_rows(two) is None
    monkeypatch.setenv(R.BTC5M_REDATE_APPROVED_ENV, "yes")
    assert R.redate_btc5m_discovery_rows(two) is None
    monkeypatch.setenv(R.BTC5M_REDATE_APPROVED_ENV, R.BTC5M_REDATE_ID)
    assert R.redate_btc5m_discovery_rows(two)["applied"]


def test_the_shipped_manifest_is_exactly_the_live_booking():
    rows = R.BTC5M_REDATE_ROWS
    assert len(rows) == 18 and len({r["market"] for r in rows}) == 18
    assert sum(D(r["settlement_pnl"]) for r in rows) == D("2.3549")
    for r in rows:
        assert LX.btc5m_window_end_utc(r["market"]).isoformat() == \
            r["settled_at"]
        assert r["settled_at"] > "2026-11-16T00:58:25"  # after the re-anchor
