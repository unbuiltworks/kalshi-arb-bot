"""Arming package: the seed controller's opening taker recovery and the
completion-payoff switch (both absent by default; taker needs its own flag)."""
import datetime as dt
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import l5_btc5m_arming_package as PKG  # noqa: E402

UTC = dt.timezone.utc
T0 = dt.datetime(2030, 1, 2, 19, 0, tzinfo=UTC)
ISS = T0 - dt.timedelta(hours=1)
DEP = "btc5m-test-dep"
KW = dict(accumulation=True, accumulation_all=True, loss_usd="2.00",
          window_loss_usd="0.50", dynamic_accum=True)
VKW = dict(t0=T0, deployment=DEP, issued=ISS, n=PKG.ACCUM_WINDOWS,
           accumulation=True, loss_usd="2.00", window_loss_usd="0.50")


def _pkg(**kw):
    return PKG.build(T0, "c", DEP, ISS, n=PKG.ACCUM_WINDOWS, **KW, **kw)


def _env(p):
    return json.loads(p["L5_PERSISTENT_ENVELOPE"])


def test_default_package_has_no_taker_and_no_new_keys():
    p = _pkg()
    assert _env(p)["taker_allowed"] is False
    assert not [k for k in p if "WW_OPEN_TAKER" in k
                or k == "L5_BTC5M_WW_COMPLETION_PAYOFF"]
    assert PKG.validate(p, **VKW) == []


def test_recovery_flags_emit_switch_and_grant_and_validate():
    p = _pkg(ww_open_taker_pair_cap="1.15", ww_open_taker_max_loss_usd="0.08",
             ww_open_taker_wait_s="20", ww_open_taker_move_ticks="3",
             ww_completion_payoff="ON")
    assert p["L5_BTC5M_WW_OPEN_TAKER_RECOVERY"] == "ON"
    assert p["L5_BTC5M_WW_OPEN_TAKER_PAIR_CAP"] == "1.15"
    assert p["L5_BTC5M_WW_OPEN_TAKER_MAX_LOSS_USD"] == "0.08"
    assert p["L5_BTC5M_WW_OPEN_TAKER_WAIT_S"] == "20"
    assert p["L5_BTC5M_WW_OPEN_TAKER_MOVE_TICKS"] == "3"
    assert p["L5_BTC5M_WW_COMPLETION_PAYOFF"] == "ON"
    assert p["L5_BTC5M_TAKER_COMPLETION"] == "NO"
    assert "L5_BTC5M_MAKER_HYBRID" not in p and "L5_BTC5M_TAKER_OPEN" not in p
    assert _env(p)["taker_allowed"] is True
    assert PKG.validate(p, **VKW) == []
    base = _pkg()
    for k in ("max_aggregate_usd", "max_per_market_usd", "max_daily_loss_usd"):
        assert _env(p)[k] == _env(base)[k]


def test_half_cent_allowance_accepted():
    p = _pkg(ww_open_taker_pair_cap="1.15", ww_open_taker_max_loss_usd="0.075")
    assert p["L5_BTC5M_WW_OPEN_TAKER_MAX_LOSS_USD"] == "0.075"
    assert PKG.validate(p, **VKW) == []
    cfg = PKG.X.ww_open_taker_cfg(p)
    assert str(cfg["open_recovery_max_loss_usd"]) == "0.075"
    assert str(cfg["fallback_max_loss_usd"]) == "0.075"


def test_completion_payoff_alone_stays_maker_only():
    p = _pkg(ww_completion_payoff="ACCUMULATION")
    assert _env(p)["taker_allowed"] is False
    assert PKG.validate(p, **VKW) == []


@pytest.mark.parametrize("kw", [
    dict(ww_open_taker_pair_cap="1.15"),
    dict(ww_open_taker_max_loss_usd="0.08"),
    dict(ww_open_taker_pair_cap="1.21", ww_open_taker_max_loss_usd="0.08"),
    dict(ww_open_taker_pair_cap="1.15", ww_open_taker_max_loss_usd="0.11"),
    dict(ww_open_taker_pair_cap="1.15", ww_open_taker_max_loss_usd="0.073"),
    dict(ww_open_taker_wait_s="20"),
    dict(ww_open_taker_pair_cap="1.15", ww_open_taker_max_loss_usd="0.08",
         maker_hybrid=True),
    dict(ww_open_taker_pair_cap="1.15", ww_open_taker_max_loss_usd="0.08",
         maker_only=True),
    dict(ww_completion_payoff="YES"),
])
def test_bad_or_exclusive_flags_refused(kw):
    with pytest.raises(SystemExit):
        _pkg(**kw)


def test_validate_refuses_tampering():
    p = _pkg(ww_open_taker_pair_cap="1.15", ww_open_taker_max_loss_usd="0.08")
    q = dict(p, L5_BTC5M_WW_OPEN_TAKER_PAIR_CAP="1.30")
    assert ("ww_open_taker", None, "PARAMS_INVALID") in PKG.validate(q, **VKW)
    q = dict(p)
    q.pop("L5_BTC5M_WW_OPEN_TAKER_RECOVERY")      # grant without the switch
    bad = PKG.validate(q, **VKW)
    assert ("ww_open_taker", None, "PARAMS_WITHOUT_SWITCH") in bad
    assert any(b[0] in ("envelope_taker", "maker_only", "envelope")
               for b in bad)
    e = _env(p)
    e["taker_allowed"] = False                    # switch without the grant
    q = dict(p, L5_PERSISTENT_ENVELOPE=json.dumps(e))
    assert PKG.validate(q, **VKW) != []
    q = dict(p, L5_BTC5M_WW_COMPLETION_PAYOFF="1")
    assert ("ww_completion_payoff", None, "VALUE_INVALID") in PKG.validate(q, **VKW)
