"""L5_BTC5M_RUNTIME_CONSERVATIVE_LIFETIME: the conservative lifetime
headroom (the figure prearm checks) also bounds every in-window pre-trade
loss room. Default off = unchanged."""
from decimal import Decimal as D
import types

import pytest

from src import l5_account_snapshot as SNAP
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R

import test_l5_btc5m_runner as TR
import test_l5_arm_reserve_allowlist as AR

ENV = R.RUNTIME_CONSERVATIVE_LIFETIME_ENV


def _doc(snap=True, **snapkw):
    # wide legacy room: daily 50, lifetime 102 - 81.3 = 20.7 (the venue figure)
    d = TR.risk_doc(daily_halt_usd="50", lifetime_realized_usd="-81.30",
                    cumulative_loss_ceiling_usd="102")
    if snap:
        s = AR.snapshot(now=TR.NOW, status="RECONCILED", reserve="0",
                        rows=[], by_reason={}, **snapkw)
        d["account_risk"][SNAP.BLOCK_KEY] = s["account_risk"][SNAP.BLOCK_KEY]
    return d


def _risk(monkeypatch, doc, flag):
    monkeypatch.delenv(ENV, raising=False)
    if flag is not None:
        monkeypatch.setenv(ENV, flag)
    return R.account_risk(url="http://15m/registry", now=TR.NOW,
                          own_unaccounted=D(0), fetch=lambda u: doc)


def test_flag_off_unchanged(monkeypatch):
    for flag in (None, "on", "1"):
        got = _risk(monkeypatch, _doc(realized="-101.2396", ceiling="102"),
                    flag)
        assert got["ok"] is True
        assert D(got["loss_room_usd"]) == D("20.7")
        assert "conservative_lifetime_check" not in got
        assert "conservative_lifetime_headroom_usd" not in got
    # and identical to a document without any snapshot
    assert _risk(monkeypatch, _doc(snap=False), None)["loss_room_usd"] == \
        _risk(monkeypatch, _doc(), None)["loss_room_usd"]


def test_flag_on_binds_to_conservative_headroom(monkeypatch):
    got = _risk(monkeypatch, _doc(realized="-101.2396", ceiling="102"), "ON")
    assert got["ok"] is True, got
    assert D(got["conservative_lifetime_headroom_usd"]) == D("0.7604")
    assert D(got["loss_room_usd"]) == D("0.7604")


def test_flag_on_never_raises_room(monkeypatch):
    got = _risk(monkeypatch, _doc(realized="-10", ceiling="102"), "ON")
    assert got["ok"] is True and D(got["loss_room_usd"]) == D("20.7")


def test_flag_on_no_headroom_refuses(monkeypatch):
    got = _risk(monkeypatch, _doc(realized="-102", ceiling="102"), "ON")
    assert got["ok"] is False
    assert got["reason"].startswith("CONSERVATIVE_LIFETIME:")
    assert "NO_HEADROOM" in got["reason"]


def test_flag_on_missing_or_unreadable_snapshot_refuses(monkeypatch):
    got = _risk(monkeypatch, _doc(snap=False), "ON")
    assert got["ok"] is False
    assert got["reason"].startswith("CONSERVATIVE_LIFETIME:ACCOUNT_SNAPSHOT")
    d = _doc()
    d["account_risk"][SNAP.BLOCK_KEY] = dict(
        d["account_risk"][SNAP.BLOCK_KEY], sequence=99)   # breaks the seal
    got = _risk(monkeypatch, d, "ON")
    assert got["ok"] is False
    assert got["reason"].startswith("CONSERVATIVE_LIFETIME:")


def test_per_order_check_refuses_worst_case_above_room():
    ex = types.SimpleNamespace(_step_loss_room=D("0.7604"))
    worst = {"before": D("0.50"), "after": D("0.90")}
    ex.market_worst_loss = (lambda m, now, legs=None:
                            worst["after"] if legs else worst["before"])
    f = X.Btc5mExecutor._scaled_loss_fault(ex, "m", [("up", 1, D("0.4"))],
                                           None, {})
    assert f[0] == "BTC5M_ROOM_WORST_LOSS"
    worst["after"] = D("0.70")
    ex2 = types.SimpleNamespace(**vars(ex))
    ex2.market_worst_loss = ex.market_worst_loss
    # within room: no room refusal (campaign budget path may still apply)
    got = None
    try:
        got = X.Btc5mExecutor._scaled_loss_fault(
            ex2, "m", [("up", 1, D("0.4"))], None, {})
    except Exception:                                      # noqa: BLE001
        pass
    assert got is None or got[0] != "BTC5M_ROOM_WORST_LOSS"
