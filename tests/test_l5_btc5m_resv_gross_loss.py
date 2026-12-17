"""RESERVATION GROSS/LOSS SPLIT (L5_BTC5M_RESV_GROSS_LOSS_SPLIT, default OFF). OFFLINE.

Reproduces the live 2026-12-17 10:25:52 MH_FALLBACK refusal (SHARED_RESERVATION_ROOM) numerically:
filled DOWN 5 @0.37 (hold 1.85) + light-side UP makers still resting (UP 5 @0.54 = 2.70, UP 2.20 @0.59 =
1.298; 3.998) in the shared reservation, recovery cross UP 5 @0.68 = 3.40. agg + add = 9.248 > 7.50 gross cap
(and > 3), so d42b1a57's gross cap alone still refuses: the withdrawn resting orders are counted together with
the cross that replaces them. Synthetic ids; no venue data."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_shared_reservation as RESV

FLAG = X.RESV_GROSS_LOSS_SPLIT_ENV
P = X.COID_PREFIX
DN, UP1, UP2 = P + "t-dn", P + "t-up1", P + "t-up2"
ADD = D("5") * D("0.68")


class _Ex:
    _recovery_gross_cap = X.Btc5mExecutor._recovery_gross_cap
    _resv_replacing_total = X.Btc5mExecutor._resv_replacing_total
    _resv_sync_after_withdraw = X.Btc5mExecutor._resv_sync_after_withdraw
    sync_reservation = X.Btc5mExecutor.sync_reservation

    def __init__(self, scaled=True):
        self._scaled = scaled
        self._ledger = {"settled": {}, "orders": {
            DN: {"market": "m", "side": "DOWN", "state": X.FILLED if hasattr(X, "FILLED") else "FILLED",
                 "qty": "5", "filled_qty": "5", "filled_cost": "1.85", "price": "0.37"},
            UP1: {"market": "m", "side": "UP", "state": X.LIVE, "qty": "5", "filled_qty": "0",
                  "filled_cost": "0", "price": "0.54"},
            UP2: {"market": "m", "side": "UP", "state": X.LIVE, "qty": "2.20", "filled_qty": "0",
                  "filled_cost": "0", "price": "0.59"}}}

    def size_scaled(self):
        return self._scaled


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv(RESV.PATH_ENV, str(tmp_path / "resv.json"))
    monkeypatch.setattr(RESV, "aggregate_ceiling", lambda: D("10"))
    monkeypatch.setattr(X.RESV, "aggregate_ceiling", lambda: D("10"))
    monkeypatch.setattr(X.PMODE, "envelope",
                        lambda now=None: {"ok": True, "scope": {"max_aggregate_usd": D("7.50")}})
    monkeypatch.delenv(X.ACCOUNT_CAP_ENV, raising=False)
    monkeypatch.delenv(FLAG, raising=False)
    for k, u in ((DN, "1.85"), (UP1, "2.70"), (UP2, "1.298")):
        assert RESV.reserve(lane=X.STRATEGY, key=k, usd=u, now="t", cap_usd=D("10"))["ok"]
    return monkeypatch


def total(ex):
    return ex._resv_replacing_total(RESV.aggregate()["usd"], ADD, {UP1, UP2})


def test_1025z_reconstructed_aggregate_refused_before(env):
    ex = _Ex()
    assert RESV.aggregate()["usd"] == D("5.848")
    assert total(ex) == D("9.248")
    gc = ex._recovery_gross_cap(D("3"), None)
    assert gc == D("7.50")
    assert total(ex) > gc and total(ex) > D("3")      # refused at 3 (pre-d42b) and at 7.50 (d42b)


def test_flag_on_counts_max_not_sum_while_resting_may_fill(env):
    env.setenv(FLAG, "ON")
    ex = _Ex()
    #: 5.848 - 3.998 + max(3.998, 3.40): the resting holds are NOT netted away
    assert total(ex) == D("5.848")
    assert total(ex) <= ex._recovery_gross_cap(D("3"), None)
    #: a replacement larger than the resting holds counts in full
    assert ex._resv_replacing_total(D("5.848"), D("5"), {UP1, UP2}) == D("6.85")


def test_flag_on_real_aggregate_after_confirmed_terminal_and_sync(env):
    env.setenv(FLAG, "ON")
    ex = _Ex()
    for c in (UP1, UP2):
        ex._ledger["orders"][c]["state"] = X.CANCELLED if hasattr(X, "CANCELLED") else "CANCELLED"
    tr = {}
    assert ex._resv_sync_after_withdraw(tr) and tr["resv_sync_after_withdraw"]
    agg = RESV.aggregate()["usd"]
    assert agg == D("1.85")
    assert total(ex) == D("5.25") <= ex._recovery_gross_cap(D("3"), None)


def test_flag_on_still_refused_when_uncertain_order_keeps_hold(env):
    env.setenv(FLAG, "ON")
    ex = _Ex()
    ex._ledger["orders"][UP1]["state"] = X.UNCERTAIN
    ex._ledger["orders"][UP2]["state"] = "CANCELLED"
    ex._resv_sync_after_withdraw({})
    assert RESV.aggregate()["usd"] == D("4.55")          # 1.85 + the whole UNCERTAIN hold
    #: UP1 is no longer being replaced once the step treats it as terminal-only; its hold stays in full
    assert ex._resv_replacing_total(RESV.aggregate()["usd"], ADD, set()) == D("7.95") > D("7.50")


def test_gross_cap_still_binds_at_750(env):
    env.setenv(FLAG, "ON")
    ex = _Ex()
    big = D("5") * D("0.95") + D("2")
    assert ex._resv_replacing_total(D("5.848"), big, {UP1, UP2}) > ex._recovery_gross_cap(D("3"), None)


def test_off_and_unscaled_unchanged(env):
    assert total(_Ex()) == D("9.248")
    env.setenv(FLAG, "on")                                  # only exactly "ON"
    assert total(_Ex()) == D("9.248")
    env.setenv(FLAG, "ON")
    assert total(_Ex(scaled=False)) == D("9.248")
    assert _Ex(scaled=False)._recovery_gross_cap(D("3"), None) == D("3")
    assert _Ex(scaled=False)._resv_sync_after_withdraw({}) is True


def test_unreadable_reservation_fails_closed(env):
    env.setenv(FLAG, "ON")
    env.setattr(X.RESV, "snapshot", lambda: {"ok": False, "reason": "X"})
    assert total(_Ex()) is None


def test_daily_loss_room_still_binds_via_loss_check():
    """Under the split the daily-loss room is enforced on worst-case settlement loss by
    `_scaled_loss_fault` (unchanged): a leg raising the worst case above the room is refused."""
    class E:
        _scaled_loss_fault = X.Btc5mExecutor._scaled_loss_fault
        _step_loss_room = D("2")

        def market_worst_loss(self, m, now, legs=()):
            return D("1.85") + (D("3.40") if legs else D("0"))
    why, det = E()._scaled_loss_fault("m", [("UP", D("5"), D("0.68"))], None, {})
    assert why == "BTC5M_ROOM_WORST_LOSS" and det["loss_room_usd"] == "2"


def test_flag_parse():
    assert X.resv_gross_loss_split_on({FLAG: "ON"})
    for v in ("", "on", "1", "ON ", "TRUE"):
        assert not X.resv_gross_loss_split_on({FLAG: v})
