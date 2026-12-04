"""Session.fees reuses the commission from a terminal venue read instead of
re-reading every order on the critical path to the next window."""
from types import SimpleNamespace

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R

M = "cpc-btc-updown-5m-2026-12-04-1510z"


class _T:
    def __init__(self):
        self.calls = []

    def order(self, vid):
        self.calls.append(vid)
        return {"commissionNotionalTotalCollected": "0.0100"}


def _sess(rows):
    t = _T()
    s = SimpleNamespace(market=M, t=t,
                        ex=SimpleNamespace(orders=lambda: rows))
    return s, t


def test_terminal_rows_with_venue_fee_are_not_reread():
    rows = {
        "a": {"venue_order_id": "A", "market": M, "state": X.FILLED,
              "venue_fees": "0.03"},
        "b": {"venue_order_id": "B", "market": M, "state": X.CANCELLED,
              "venue_fees": "0"},
        # terminal but the venue stated no commission: still read back
        "c": {"venue_order_id": "C", "market": M, "state": X.CANCELLED},
        # not terminal: always read back, cached value ignored
        "d": {"venue_order_id": "D", "market": M, "state": X.LIVE,
              "venue_fees": "0.50"},
        "e": {"venue_order_id": "E", "market": "other", "state": X.FILLED,
              "venue_fees": "9"},
    }
    s, t = _sess(rows)
    out = R.Session.fees(s)
    assert sorted(t.calls) == ["C", "D"]
    assert out["per_order"] == {"A": "0.03", "B": "0", "C": "0.0100",
                                "D": "0.0100"}
    assert out["total_usd"] == "0.0500"
    assert out["complete"] is True
    assert sorted(out["from_terminal_read"]) == ["A", "B"]


def test_unreadable_cached_fee_falls_back_to_venue_read():
    rows = {"a": {"venue_order_id": "A", "market": M, "state": X.FILLED,
                  "venue_fees": "garbage"}}
    s, t = _sess(rows)
    out = R.Session.fees(s)
    assert t.calls == ["A"]
    assert out["per_order"] == {"A": "0.0100"}
