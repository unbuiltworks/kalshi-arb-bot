"""In-memory document consistency only. No live configuration or CLI change."""
import datetime as dt
import json

from scripts import l5_btc5m_arming_package as P


def test_short_maker_stage_with_tighter_unmatched_limit(monkeypatch):
    # Stage metadata alone must confer no permission to take.
    stage = dict(stage="0.5x3", contracts="0.50", windows="3", scaling="OPEN_QTY",
                 exposure_usd="1.00", side_usd="1.00", campaign_loss_usd="0.50",
                 daily_loss_usd="4", window_loss_usd="0.50", unmatched_usd="0.40",
                 taker_allowance_usd="0.04", taker_allowance_per_contract_usd="0.08")
    assert P.STAGE.parse(stage)
    assert not P.STAGE.parse(dict(stage, side_usd="1.20"))
    monkeypatch.setattr(P, "STAGE_TABLE", stage)
    t = dt.datetime(2030, 1, 1, 12, tzinfo=dt.timezone.utc)
    kw = dict(t0=t, issued=t-dt.timedelta(minutes=10), deployment="offline", n=3,
              accumulation=True, loss_usd="0.50", maker_only=True,
              window_loss_usd="0.50", exposure_usd="1.00", daily_loss_usd="4",
              stop_k="3", stop_usd="0.15")
    pkg = P.build(campaign_id="offline", accumulation_all=True, dynamic_accum=True,
                  open_qty="0.50", window_loss_usd_all="0.50", unmatched_usd="0.40",
                  release_sha="0"*40, hard_expiry=t+dt.timedelta(minutes=15), **kw)
    assert not P.validate(pkg, **kw)
    assert not P.stage_failures(pkg)
    assert not P.daily_headroom_failures(pkg, "0")
    assert P.daily_headroom_failures(pkg, None)
    assert P.daily_headroom_failures(pkg, "-3.51")
    assert json.loads(pkg["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is False
    assert pkg.get(P.X.WW_OPEN_TAKER_ENV) != "ON"
    side = "L5_BTC5M_STRADDLE_MAX_SIDE_USD"
    assert not P.validate({**pkg, side: "1.0"}, **kw)
    for bad in ("1.20", "0.90", "", "NaN", None):
        assert ("stage", side) in [row[:2] for row in P.validate({**pkg, side: bad}, **kw)]
    key = "L5_BTC5M_SIZE_ALL_LIMITS"
    limits = json.loads(pkg[key])
    assert limits == dict(unmatched_usd="0.40", window_loss_usd="0.50")
    pkg[key] = json.dumps(dict(limits, unmatched_usd="0.50"))
    assert P.stage_failures(pkg)
    assert P.validate(pkg, **kw)
