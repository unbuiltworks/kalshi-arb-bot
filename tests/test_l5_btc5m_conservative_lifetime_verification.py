"""L5_BTC5M_RUNTIME_CONSERVATIVE_LIFETIME verification: the more restrictive
headroom governs every order, with outstanding orders and open inventory,
stale / unavailable snapshots, and own losses the ledger lacks."""
import datetime as dt
import types
from decimal import Decimal as D

from src import l5_account_snapshot as SNAP
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R

import test_l5_btc5m_runner as TR
import test_l5_arm_reserve_allowlist as AR

ENV = R.RUNTIME_CONSERVATIVE_LIFETIME_ENV


def _doc(snap=True, as_of_age=None, venue_ceiling="102", **snapkw):
    d = TR.risk_doc(daily_halt_usd="50", lifetime_realized_usd="-81.30",
                    cumulative_loss_ceiling_usd=venue_ceiling)
    if snap:
        now = TR.NOW if as_of_age is None else \
            TR.NOW - dt.timedelta(seconds=as_of_age - 2)
        s = AR.snapshot(now=now, status="RECONCILED", reserve="0",
                        rows=[], by_reason={}, **snapkw)
        d["account_risk"][SNAP.BLOCK_KEY] = s["account_risk"][SNAP.BLOCK_KEY]
    return d


def _risk(monkeypatch, doc, flag="ON", own=D(0)):
    monkeypatch.delenv(ENV, raising=False)
    if flag is not None:
        monkeypatch.setenv(ENV, flag)
    return R.account_risk(url="http://15m/registry", now=TR.NOW,
                          own_unaccounted=own, fetch=lambda u: doc)


def test_stale_snapshot_refuses(monkeypatch):
    got = _risk(monkeypatch, _doc(as_of_age=R.RISK_MAX_AGE_S + 30,
                                  realized="-90", ceiling="102"))
    assert got["ok"] is False and got["reason"].startswith(
        "CONSERVATIVE_LIFETIME:"), got
    # off: the stale snapshot is not consulted
    assert _risk(monkeypatch, _doc(as_of_age=R.RISK_MAX_AGE_S + 30),
                 None)["ok"] is True


def test_unavailable_snapshot_refuses(monkeypatch):
    got = _risk(monkeypatch, _doc(snap=False))
    assert got["ok"] is False and "CONSERVATIVE_LIFETIME" in got["reason"]


def test_venue_larger_conservative_binds(monkeypatch):
    got = _risk(monkeypatch, _doc(realized="-101.5", ceiling="102"))
    assert got["ok"] and D(got["loss_room_usd"]) == D("0.5")


def test_conservative_larger_venue_binds(monkeypatch):
    # venue room: 82 - 81.3 = 0.7; conservative 102 - 50 = 52
    got = _risk(monkeypatch, _doc(venue_ceiling="82", realized="-50",
                                  ceiling="102"))
    assert got["ok"] and D(got["loss_room_usd"]) == D("0.70")


def test_own_losses_not_in_ledger_are_not_double_counted(monkeypatch):
    """R10b: the snapshot's unresolved reserve may already hold an own loss
    the ledger lacks (no per-market rows to tell): no extra deduction; the
    loss still lowers the venue figure, and is reported."""
    doc = _doc(realized="-101.0", ceiling="102")
    on = _risk(monkeypatch, doc, own=D("-0.30"))
    assert on["ok"], on
    assert "conservative_lifetime_own_losses_deducted_usd" not in on
    assert D(on["conservative_lifetime_own_losses_not_in_ledger_usd"]) \
        == D("-0.30")
    assert D(on["conservative_lifetime_headroom_usd"]) == D("1.0")
    assert D(on["loss_room_usd"]) == D("1.0")
    off = _risk(monkeypatch, doc, flag=None, own=D("-0.30"))
    assert "conservative_lifetime_own_losses_not_in_ledger_usd" not in off
    # the venue figure still carries the own loss: venue room 82-81.3-0.3
    tight = _risk(monkeypatch, _doc(venue_ceiling="82", realized="-50",
                                    ceiling="102"), own=D("-0.30"))
    assert tight["ok"] and D(tight["loss_room_usd"]) == D("0.40")
    # exhausted conservative headroom still refuses (fail closed)
    gone = _risk(monkeypatch, _doc(realized="-102.0", ceiling="102"),
                 own=D("-0.30"))
    assert gone["ok"] is False and "CONSERVATIVE_LIFETIME" in gone["reason"]


def _ex(room, inv, rest):
    ex = types.SimpleNamespace(_step_loss_room=room)
    ex.inventory = lambda m: inv
    ex._resting = lambda m, now: rest
    ex.market_worst_loss = (lambda m, now, legs=():
                            X.Btc5mExecutor.market_worst_loss(ex, m, now, legs))
    return ex


INV = {"UP": {"qty": "1.0", "cost": "0.55"}, "DOWN": {"qty": "1.0", "cost": "0.50"}}
REST = [{"id": "r1", "side": "DOWN", "price": "0.40", "qty": "1", "age_s": 3,
         "cancel_pending": True},
        {"id": "r2", "side": "UP", "price": "0.30", "qty": "1", "age_s": 3}]


def test_per_order_check_counts_inventory_and_outstanding_orders(monkeypatch):
    # worst now: filled 1.05 - 1.0 + other-side outstanding (0.40) = 0.45
    ex = _ex(D("0.60"), INV, REST)
    assert ex.market_worst_loss("m", None) == D("0.45")
    # an UP leg 1 @ 0.30 raises the DOWN-outcome worst to 0.75 > 0.60
    f = X.Btc5mExecutor._scaled_loss_fault(ex, "m", [("UP", 1, D("0.30"))],
                                           None, {})
    assert f[0] == "BTC5M_ROOM_WORST_LOSS"
    # a small leg within room passes the room check
    f2 = X.Btc5mExecutor._scaled_loss_fault(ex, "m", [("UP", D("0.1"),
                                                       D("0.30"))], None, {})
    assert f2 is None or f2[0] != "BTC5M_ROOM_WORST_LOSS"


def _session(room, worst, committed=D("0.5"), scaled=True):
    s = types.SimpleNamespace(market="m", _now=lambda: TR.NOW)
    s.halt_fn = lambda: {"ok": True}
    s._own_unaccounted = lambda: D(0)
    s.risk_fn = lambda now, own: {"ok": True, "loss_room_usd": str(room)}
    s.exposure_ceiling = lambda: D("5")
    s._window_exposure = lambda: committed
    s.ex = types.SimpleNamespace(size_scaled=lambda: scaled,
                                 market_worst_loss=lambda m, now: worst)
    return s


def test_session_refuses_open_exposure_over_conservative_room(monkeypatch):
    monkeypatch.setattr(R.PROBE, "campaign_configured", lambda: False)
    g = R.Session.gates(_session(D("0.40"), D("0.45")))
    assert g["ok"] is False and g["reason"] == "OPEN_EXPOSURE_EXCEEDS_LOSS_ROOM"
    assert R.Session.gates(_session(D("0.50"), D("0.45")))["ok"] is True
    # non-scaled stage: gross committed exposure (>= worst case) is bounded
    g = R.Session.gates(_session(D("0.40"), None, committed=D("0.45"),
                                 scaled=False))
    assert g["ok"] is False and g["reason"] == "OPEN_EXPOSURE_EXCEEDS_LOSS_ROOM"
