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
                  "filled_cost": "0", "price": "0.54", "venue_order_id": "v-up1"},
            UP2: {"market": "m", "side": "UP", "state": X.LIVE, "qty": "2.20", "filled_qty": "0",
                  "filled_cost": "0", "price": "0.59", "venue_order_id": "v-up2"}}}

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


# ---------------------------------------------------------------- corrections (owner 2026-12-17)

def test_uncertain_or_partly_filled_withdrawn_order_keeps_full_hold(env):
    env.setenv(FLAG, "ON")
    ex = _Ex()
    ex._ledger["orders"][UP1]["state"] = X.UNCERTAIN
    #: UP1 uncertain: its 2.70 stays beside the replacement; only UP2 (1.298) is max-netted
    assert total(ex) == D("5.848") - D("1.298") + max(D("1.298"), ADD)
    ex._ledger["orders"][UP1]["state"] = X.LIVE
    ex._ledger["orders"][UP1]["filled_qty"] = "1"
    assert total(ex) == D("5.848") - D("1.298") + max(D("1.298"), ADD)
    ex._ledger["orders"][UP1]["filled_qty"] = "0"
    ex._ledger["orders"][UP1]["venue_order_id"] = None          # never acknowledged
    assert total(ex) == D("5.848") - D("1.298") + max(D("1.298"), ADD)


def test_replacement_fee_rounds_up_once_and_post_only_is_zero(monkeypatch):
    monkeypatch.delenv(X.TAKER_FEE_COEF_FLOOR_ENV, raising=False)
    #: 0.11 x 5 x 0.68 x 0.32 = 0.11968 -> 0.12
    assert X.Btc5mExecutor._resv_fee(D("5"), D("0.68"), False) == D("0.12")
    assert X.Btc5mExecutor._resv_fee(D("5"), D("0.68"), None) == D("0.12")
    assert X.Btc5mExecutor._resv_fee(D("5"), D("0.68"), True) == D("0")
    monkeypatch.setenv(X.TAKER_FEE_COEF_FLOOR_ENV, "0.20")
    assert X.Btc5mExecutor._resv_fee(D("5"), D("0.68"), False) == D("0.22")   # 0.2176 -> 0.22


def test_atomic_loss_check_under_the_lock(tmp_path, monkeypatch):
    """The loss room is judged on holds read under the reservation lock: a sibling hold written after
    the caller's own (unlocked) look still refuses."""
    monkeypatch.setenv(RESV.PATH_ENV, str(tmp_path / "r.json"))
    monkeypatch.setattr(RESV, "aggregate_ceiling", lambda: D("10"))
    assert RESV.reserve(lane="other", key="sib", usd="1.20", now="t", cap_usd=D("10"))["ok"]
    assert RESV.reserve(lane=X.STRATEGY, key="own-old", usd="1.85", now="t", cap_usd=D("10"))["ok"]
    kw = dict(lane=X.STRATEGY, now="t", cap_usd=D("7.50"), loss_cap_usd=D("3.00"),
              loss_own_keys=["own-old"])
    #: own market worst 1.97 + sibling 1.20 = 3.17 > 3.00: refused although gross 1.85+1.20+3.52 <= 7.50
    r = RESV.reserve(key="new", usd="3.52", loss_usd="1.97", **kw)
    assert not r["ok"] and r["reason"] == "RESERVATION_WOULD_EXCEED_LOSS_ROOM"
    assert r["other_holds_usd"] == "1.20"
    assert RESV.reserve(key="new", usd="3.52", loss_usd="1.80", **kw)["ok"]
    assert RESV.reserve(key="neg", usd="0.10", loss_usd="-0.25", **dict(kw, loss_own_keys=["own-old", "new"]))["ok"]
    #: another lane's hold under an own key name is still counted (lane must match)
    assert RESV.release(lane="other", key="sib")["ok"]
    assert RESV.reserve(lane="other", key="own-old2", usd="1.30", now="t", cap_usd=D("10"))["ok"]
    r = RESV.reserve(key="new2", usd="0.5", loss_usd="1.80", **dict(kw, loss_own_keys=["own-old", "own-old2", "new"]))
    assert not r["ok"] and r["reason"] == "RESERVATION_WOULD_EXCEED_LOSS_ROOM"
    #: unreadable loss terms fail closed; no loss terms: exactly the old call
    assert RESV.reserve(key="z", usd="0.1", loss_usd="x", **kw)["reason"] == "RESERVATION_LOSS_UNREADABLE"
    assert RESV.reserve(key="z", usd="0.1", loss_usd="0.1", **dict(kw, loss_cap_usd=None))["reason"] \
        == "RESERVATION_LOSS_CAP_UNREADABLE"
    assert RESV.reserve(lane=X.STRATEGY, key="z", usd="0.1", now="t", cap_usd=D("10"))["ok"]


def test_split_terms_fold_daily_loss_room_and_fee(monkeypatch):
    class E:
        _resv_split_terms = X.Btc5mExecutor._resv_split_terms
        _resv_fee = staticmethod(X.Btc5mExecutor._resv_fee)
        _step_loss_room = D("4")
        _ledger = {"orders": {DN: {"market": "m"}, "x": {"market": "other"}}}

        def market_worst_loss(self, m, now, legs=()):
            return D("1.85")                                   # the cross does not change the UP-wins case
    monkeypatch.delenv(X.TAKER_FEE_COEF_FLOOR_ENV, raising=False)
    exp = {"daily_loss_room_usd": "3.00", "scaled_campaign_loss_budget_usd": "3.50"}
    why, t = E()._resv_split_terms("m", "UP", D("5"), D("0.68"), False, None, exp)
    assert why is None and t["usd"] == D("3.52")
    #: worst 1.85 + fee 0.12 > 1.85 before: loss terms carried, cap = min(4, 3.00, 3.50)
    assert t["kw"]["loss_usd"] == D("1.97") and t["kw"]["loss_cap_usd"] == D("3.00")
    assert t["kw"]["loss_own_keys"] == [DN]
    why, t = E()._resv_split_terms("m", "UP", D("5"), D("0.68"), True, None, exp)
    assert why is None and t["usd"] == D("3.40") and t["kw"] == {}      # maker, non-raising
    why, _t = E()._resv_split_terms("m", "UP", D("5"), D("0.68"), False, None, {"daily_loss_room_usd": "x"})
    assert why == "BTC5M_LOSS_ROOM_UNREADABLE"


def test_reservation_cap_records_daily_room_only_when_split_on(monkeypatch):
    class E:
        _reservation_cap = X.Btc5mExecutor._reservation_cap

        def day_settled_pnl(self, now):
            return D("-0.50")

        def settled_history(self):
            return []

        def pending_worst_case_usd(self, exclude=None):
            return D("0")
    monkeypatch.setattr(X.RESV, "aggregate_ceiling", lambda: D("10"))
    monkeypatch.setattr(X.PMODE, "envelope", lambda now=None: {"ok": True, "scope": {
        "max_aggregate_usd": D("7.50"), "max_daily_loss_usd": D("3.50")}})
    monkeypatch.setattr(X, "campaign_loss_verdict", lambda d, h, n: {"ok": True, "room_usd": "5"})
    monkeypatch.setattr(X, "size_scaled_stage", lambda: True)
    monkeypatch.delenv(FLAG, raising=False)
    ex = {}
    cap, why = E()._reservation_cap("m", None, ex)
    assert why is None and cap == D("3.00") and "daily_loss_room_usd" not in ex
    monkeypatch.setenv(FLAG, "ON")
    ex = {}
    cap, why = E()._reservation_cap("m", None, ex)
    assert cap == D("3.00") and ex["daily_loss_room_usd"] == "3.00"
