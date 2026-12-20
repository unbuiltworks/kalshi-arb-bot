"""Cancel race, cancel-terminal wake and stale-book holds on the PRODUCTION path with the 15:00 wake switches,
research switches OFF and ON (#259). Simulated venue: mechanism evidence only."""
from __future__ import annotations
from decimal import Decimal as D
import pytest
from tests import test_l5_btc5m_integrated_accumulation as A
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_first_fill_trace import F_WAKE
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

RESEARCH = {"L5_BTC5M_WW_OPEN_WORSTCASE_USD": "0.20", "L5_BTC5M_WW_PROFIT_INTERVAL": "ON"}


@pytest.mark.parametrize("research", [False, True])
def test_cancel_race_and_stale_book(tmp_path, monkeypatch, research):
    env = dict(A.LADDER, **F_WAKE, **(RESEARCH if research else {}))
    sim = IP.prod_run(tmp_path, monkeypatch, A.ROWS, env,
                      setup=lambda s: A.recorder(s, partial=(42.0, "UP", "0.02"), race_after=75.0,
                                                 stale=(150.0, 175.0)))
    A.common_invariants(sim)                       # exact cancels, reservation, <=1 taker, terminal reconciliation
    assert sim.race, "the scripted fill-beats-cancel race must occur"
    assert not sim.stale_sends, sim.stale_sends    # nothing submitted on a stale book
    t_race = sim.race[0][0]
    after = [r["t"] for r in sim.trace if r["t"] > t_race]
    #: the raced fill is booked from the venue (never assumed cancelled), and no duplicate order is sent for
    #: the same leg before reconciliation
    rec = next(r for r in sim.trace if r["t"] > t_race)
    assert A._d(rec["inv"][sim.race[0][2]]["qty"]) == rec["vq"][sim.race[0][2]]
    #: the next decision after the race comes before the scheduled 5 s cadence (event wake), not later
    assert after and after[0] - t_race <= 5.0 + 1e-9
