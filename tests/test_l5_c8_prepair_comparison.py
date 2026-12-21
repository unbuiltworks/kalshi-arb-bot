"""Dec 14, 2026, 05:25-07:20 UTC. 810 valid STEP pricing observations,
not trade prints. Resolution labels are executor outcome_own. This compares
the current research settings, NOT the historical release's actual fills.
"""
from pathlib import Path

import pytest

from tests import test_l5_btc5m_queue_harness as H
from tests.test_l5_btc5m_prepair_accum import ENV, IP, W
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

OUTCOMES = {"0720":"DOWN","0715":"DOWN","0710":"DOWN","0705":"UP","0700":"DOWN","0655":"DOWN","0650":"UP","0645":"DOWN","0640":"DOWN","0635":"UP","0630":"UP","0625":"DOWN","0620":"DOWN","0615":"DOWN","0610":"UP","0605":"DOWN","0600":"UP","0555":"UP","0550":"DOWN","0545":"DOWN","0540":"DOWN","0535":"UP","0530":"DOWN","0525":"DOWN"}


@pytest.mark.parametrize("window,winner", list(OUTCOMES.items()))
def test_c8(tmp_path, monkeypatch, window, winner):
    path = Path(__file__).parent / "fixtures/l5_c8_public_quotes_20261214.json"
    monkeypatch.setattr(H, "SRC", str(path))
    for flag in ("OFF", "ON"):
        with monkeypatch.context() as mp:
            mp.setitem(H.ARMS, flag, dict(ENV, **{W.PREPAIR_ACCUM_ENV: flag}))
            sim = H.run(tmp_path, mp, window, flag, None)
            IP.invariants(sim, takers=0)
            assert all(x["post_only"] for x in sim.venue.sent)
            pay = sim.trace[-1]["pay"]
            print("C8_RESULT", window, flag, pay[winner], min(pay.values()), len(sim.venue.sent))
