"""Crash after saving the recovery acknowledgement, before attempt tagging."""
import pytest

from tests.l5_btc5m_research_session import research_session  # noqa: F401
from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401


@pytest.mark.parametrize("fill", ["0", "0.2", "0.5"])
def test_one_recovery_including_untagged_ack(tmp_path, monkeypatch, fill):
    crashed = []
    def setup(sim):
        save, venue_fill = sim.ex._save_or_halt, sim.venue.fill

        def control_fill(oid, qty=None):
            if sim.venue.by_oid[oid].get("reason") == X.TAKER_OPEN_COMPLETE_REASON:
                qty = fill
            return venue_fill(oid, qty)

        def save_then_crash():
            ok = save()
            for row in sim.ex.orders().values():
                if (row["reason"] == X.TAKER_OPEN_COMPLETE_REASON and
                        row.get("venue_order_id") and not row.get("mh_fallback")):
                    assert ok
                    crashed.append(row["venue_order_id"])
                    raise IP.Crash()
            return ok

        sim.ex._save_or_halt = save_then_crash
        sim.venue.fill = control_fill

    env = {**IP.CAND, X.WW_OPEN_TAKER_ORDERS_ENV: "1",
           X.FB_LOCKIN_RECHECK_ENV: "OFF", X.FB_PROTECT_PCT_ENV: "",
           X.REBOUND_ENV: "ON", X.CANCEL_RECONCILE_ENV: "ON"}
    sim = IP.prod_run(tmp_path, monkeypatch, IP.FLAT, env,
                      fill_at=[(7.4, "DOWN")], setup=setup)
    assert len(crashed) == 1
    assert len(IP.W.takers(sim)) == 1
    IP.invariants(sim)


@pytest.mark.parametrize("tag,count", [
    (None, 1), ({"attempt": 1}, 1), ({"attempt": 2}, 2),
    ({"attempt": 0}, 2), ({"attempt": True}, 2), ({"attempt": 1.9}, 2),
    ({"attempt": "bad"}, 2), ("bad", 2), ({}, 2),
])
def test_unreadable_attempt_never_grants_a_retry(tag, count):
    cfg = {"seed_open_recovery": True, "fallback_retries": 1}
    row = dict(reason=X.TAKER_OPEN_COMPLETE_REASON, mh_fallback=tag)
    assert X._opening_attempts([("a", row), ("b", {"reason": "OTHER"})], cfg) == count
    assert X._opening_attempts([("a", row), ("b", row.copy())], cfg) == 2
