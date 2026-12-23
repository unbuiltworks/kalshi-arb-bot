"""Scheduled last window with a synthetic clock, no live credentials or traffic."""
import datetime as dt
from decimal import Decimal as D

from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_r10_admission import LANE


def test_scheduled_close(tmp_path, monkeypatch):
    p = F.PKG
    stage = dict(stage="0.5x3", contracts="0.50", windows="3", scaling="OPEN_QTY",
                 exposure_usd="1.00", side_usd="1.00", campaign_loss_usd="0.50",
                 daily_loss_usd="4", window_loss_usd="0.50", unmatched_usd="0.40",
                 taker_allowance_usd="0.04", taker_allowance_per_contract_usd="0.08")
    monkeypatch.setattr(p, "STAGE_TABLE", stage)
    end = F.T0 + dt.timedelta(minutes=5)
    pkg = p.build(t0=end-dt.timedelta(minutes=15), issued=F.ISSUED, deployment=F.CID,
                  campaign_id=F.CID, n=3, accumulation=True, loss_usd="0.50",
                  maker_only=True, window_loss_usd="0.50", exposure_usd="1.00",
                  daily_loss_usd="4", stop_k="3", stop_usd="0.15", accumulation_all=True,
                  dynamic_accum=True, open_qty="0.50", window_loss_usd_all="0.50",
                  unmatched_usd="0.40", release_sha="0"*40, hard_expiry=end)
    side = "L5_BTC5M_STRADDLE_MAX_SIDE_USD"
    also = {"L5_BTC5M_CAMPAIGN": "ON", "L5_BTC5M_ACCUMULATION": "ALL",
            **p.winwin_phased_vars(True, mode=2)}
    also["L5_BTC5M_WINWIN_SEED_PARAMS"] = LANE["L5_BTC5M_WINWIN_SEED_PARAMS"]
    arm = p.arm_set(pkg, also)
    assert D(arm[side]) == D("1")
    assert not p.stage_failures(arm)
    incomplete = dict(arm)
    del incomplete[side]
    assert ("stage", side, "MISSING_EXECUTOR_SIDE_LIMIT") in p.stage_failures(incomplete)
    monkeypatch.setattr(F, "package", lambda: (pkg, arm))
    sim = F.Sim(tmp_path, monkeypatch, A._lin(A.SCENARIOS["stranded_mild"]))
    assert F.X.straddle_max_side_usd() == D("1")
    with monkeypatch.context() as missing:
        missing.delenv(side)
        assert F.X.straddle_max_side_usd(sim.ex.params.straddle_max_side_usd) == 0
    times = []
    cancel = sim.venue.cancel

    def record(*args, **kwargs):
        times.append(sim.clock() - F.T0.timestamp())
        return cancel(*args, **kwargs)

    monkeypatch.setattr(sim.venue, "cancel", record)
    rep = sim.session.run()
    assert sim.venue.sent and times
    assert max(times) <= 300 - F.RUN.CANCEL_LEAD_S
    assert all(o["post_only"] and D(str(o["qty"])) <= D("0.50") for o in sim.venue.sent)
    assert not set(sim.venue.by_oid).difference(sim.venue.full, sim.venue.retired)
    assert rep["settlement"]["settled"] is True
    assert sim.clock() >= end.timestamp() + 60
