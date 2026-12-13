"""ATOMIC Win-Win SET on the REAL executor (`_place`, `_cancel`, `_read`,
`poll`, durable ledger, shared reservation, restart). Only the VENUE is a
double (tests/test_l5_btc5m_execution.py `Venue`); the set is handed in by
replacing `WW.propose_set` so the legs are exact. Limits, prices and
propose_set economics are untouched. Offline; not venue evidence."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from src import l5_shared_reservation as RESV
from tests import test_l5_btc5m_execution as T5
from tests.test_l5_btc5m_execution import armed, clean_env, rig  # noqa: F401

M = T5.MARKET
UP, DN = WW.UP, WW.DOWN
TWO = json.dumps({"phased": 2, "two_sided_open": True})


def _leg(side, px, q, kind):
    return {"side": side, "price": D(px), "qty": D(q), "post_only": True,
            "kind": kind}


SET = [_leg(UP, "0.30", "0.5", "OPEN_2S"), _leg(DN, "0.60", "0.5", "OPEN_2S")]


@pytest.fixture
def ww(monkeypatch, armed):                                  # noqa: F811
    monkeypatch.setenv(WW.PARAMS_ENV, TWO)
    box = {"want": []}
    monkeypatch.setattr(WW, "propose_set", lambda **k: (
        [dict(w) for w in box["want"]], {"why": "TEST"}))
    return box


def step(rig):                                               # noqa: F811
    report = {"placed": [], "refused": [], "cancelled": [], "fills": [],
              "exposure": {}}
    ex = rig.ex
    # the order `Btc5mExecutor.step` runs it in: poll, sync holds, decide,
    # then persist
    report["fills"].extend(ex.poll()["fills"])
    ex._save_or_halt()
    ex.sync_reservation()
    ex._winwin_step(M, rig.now, 30.0, report)
    ex._save_or_halt()
    ex.sync_reservation()
    return report, report["winwin"]


def held(lane=X.STRATEGY):
    agg = RESV.aggregate()
    assert agg["ok"], agg
    return D(agg["by_lane"].get(lane, "0"))


def steal_room_on_first_submit(rig, usd):                    # noqa: F811
    """Another lane reserves `usd` the moment our first leg is submitted:
    the second leg is then refused by the REAL reservation in `_place`."""
    def hook(intent):
        if len(rig.venue.sent) == 0:
            assert RESV.reserve(lane="OTHER", key="other-1", usd=usd,
                                now=rig.now)["ok"]
    rig.venue.before_submit = hook


def low_envelope(mp, cap="0.40"):
    mp.setattr(X.PMODE, "envelope", lambda now=None: {
        "ok": True, "scope": {"max_aggregate_usd": D(cap),
                              "max_daily_loss_usd": D("5")}})
    mp.setattr(X, "campaign_loss_verdict",
               lambda doc, hist, now: {"ok": True, "room_usd": "5"})


# ---------------------------------------------------- 1. shared-capital cap
def test_set_over_envelope_cap_below_ceiling_places_nothing(
        rig, ww, monkeypatch):                               # noqa: F811
    low_envelope(monkeypatch, "0.40")       # set = 0.15 + 0.30 = 0.45 < $10
    ww["want"] = SET
    rep, tr = step(rig)
    assert rig.venue.sent == [] and rep["placed"] == []
    assert tr["why"] == "SET_PRECHECK:SHARED_RESERVATION"
    assert tr["set_precheck"]["cap_usd"] == "0.40"
    assert held() == 0
    # same cap object as _place: the cheap leg alone fits and _place agrees
    cap, why = rig.ex._reservation_cap(M, rig.now, {})
    assert why is None and cap == D("0.40")


def test_unreadable_reservation_file_places_nothing(rig, ww):  # noqa: F811
    with open(RESV.path(), "w", encoding="utf-8") as fh:
        fh.write("{not json")
    ww["want"] = SET
    rep, tr = step(rig)
    assert rig.venue.sent == []
    assert tr["set_precheck"]["reason"] == "RESERVATION_FILE_UNREADABLE"


def test_both_legs_fit_both_placed(rig, ww):                 # noqa: F811
    ww["want"] = SET
    rep, tr = step(rig)
    assert [s["side"] for s in rig.venue.sent] == [UP, DN]
    assert held() == D("0.45")


# ------------------------------------- 2/4. rollback after a (partial) fill
@pytest.mark.parametrize("filled", ["0.2", "0.5"])
def test_rollback_after_fill_keeps_inventory_and_reservation(
        rig, ww, filled):                                    # noqa: F811
    ww["want"] = SET
    steal_room_on_first_submit(rig, "9.80")
    orig = rig.venue.cancel

    def cancel(oid, market_slug=None):     # the fill lands before the cancel
        rig.venue.fill(oid, filled)
        return orig(oid, market_slug)
    rig.venue.cancel = cancel
    rep, tr = step(rig)
    assert [s["side"] for s in rig.venue.sent] == [UP]        # DN never sent
    assert rig.venue.cancelled_ids() == ["v1"]                # exact id
    assert any("SHARED_RESERVATION" in r["reason"] for r in rep["refused"])
    q = D(filled)
    inv = rig.ex.inventory(M)
    assert inv[UP] == {"qty": q, "cost": q * D("0.30")}
    assert inv[DN]["qty"] == 0
    (coid,) = rig.ex.orders()
    row = rig.ex.orders()[coid]
    assert row["state"] in X.TERMINAL and D(row["filled_qty"]) == q
    assert rig.ex.live_orders() == {}
    # filled cost stays reserved (residual inventory), the resting rest freed
    assert held() == q * D("0.30")
    # no double count: a further poll and a restart book nothing new
    assert rig.ex.poll()["fills"] == []
    again = rig.restart()
    assert again.inventory(M) == inv and held() == q * D("0.30")
    st = again._profit_lock_state(M)
    assert st["ok"] and st["qty"][UP] == q and st["pending"] == []
    # the outcome label is honest
    assert [l_["outcome"] for l_ in tr["set_legs"]] == ["rolled_back",
                                                        "refused"]
    # normal completion can complete it: a light-side COMPLEMENT places
    RESV.release(lane="OTHER", key="other-1")
    ww["want"] = [_leg(DN, "0.60", filled, "COMPLEMENT")]
    rig.tick()
    rep2, tr2 = step(rig)
    assert [s["side"] for s in rig.venue.sent] == [UP, DN]
    assert tr2["placed_kinds"] == ["COMPLEMENT"]


# ------------------------------- 3. uncertain cancel / delayed ack / restart
def test_uncertain_cancel_keeps_leg_live_reserved_and_blocks_new_set(
        rig, ww):                                            # noqa: F811
    ww["want"] = SET
    steal_room_on_first_submit(rig, "9.80")

    def boom(oid, market_slug=None):
        rig.venue.cancelled.append((oid, market_slug))
        raise TimeoutError("cancel timed out")
    rig.venue.cancel = boom
    rep, tr = step(rig)
    assert [l_["outcome"] for l_ in tr["set_legs"]] == ["rollback_pending",
                                                        "refused"]
    (coid,) = rig.ex.live_orders()
    row = rig.ex.orders()[coid]
    assert row["cancel_requested"] and row["cancel_error"] == "TimeoutError"
    assert held() == D("0.15")                 # still reserved in full
    # next step: possibly live -> nothing new placed on that slot
    RESV.release(lane="OTHER", key="other-1")
    rig.tick()
    rep2, tr2 = step(rig)
    assert len(rig.venue.sent) == 1 and rep2["placed"] == []
    # the venue retires it later; the exact-id read releases the reservation
    rig.venue.retired.add("v1")
    rig.tick(10)
    rig.ex.poll()
    rig.ex._save_or_halt()
    rig.ex.sync_reservation()
    assert rig.ex.live_orders() == {} and held() == 0


def test_cancel_acknowledged_late_stays_pending_then_reconciles(
        rig, ww):                                            # noqa: F811
    ww["want"] = SET
    steal_room_on_first_submit(rig, "9.80")
    rig.venue.lag["v1"] = 3                 # venue still shows NEW for a while
    rep, tr = step(rig)
    assert tr["set_legs"][0]["outcome"] == "rollback_pending"
    assert list(rig.ex.live_orders()) and held() == D("0.15")
    RESV.release(lane="OTHER", key="other-1")
    (coid,) = rig.ex.live_orders()
    n = 0
    while coid in rig.ex.live_orders():      # the set is still wanted
        assert len(rig.venue.sent) == 1       # never a new leg while pending
        rig.tick(10)
        step(rig)
        n += 1
        assert n < 10
    assert rig.ex.orders()[coid]["state"] in X.TERMINAL
    assert rig.venue.cancelled_ids().count("v1") >= 1


def test_delayed_submit_ack_first_leg_is_uncertain_and_nothing_follows(
        rig, ww):                                            # noqa: F811
    ww["want"] = SET
    rig.venue.ack = {}                      # submit answered without an id
    rep, tr = step(rig)
    assert len(rig.venue.sent) == 1         # the second leg is not sent
    (coid,) = rig.ex.orders()
    assert rig.ex.orders()[coid]["state"] == X.UNCERTAIN
    assert held() == D("0.15")              # the uncertain leg stays reserved
    # while its fate cannot be read: nothing new on any slot
    rig.venue.ack = None
    rig.venue.account_error = ConnectionError("venue down")
    rig.tick()
    step(rig)
    assert len(rig.venue.sent) == 1 and held() == D("0.15")
    assert rig.ex.orders()[coid]["state"] == X.UNCERTAIN
    # the late ack arrives (the order is visible): the existing exact-order
    # reconciliation adopts it as v1; the UP leg is never sent twice
    rig.venue.account_error = None
    rig.tick()
    rep3, tr3 = step(rig)
    row = rig.ex.orders()[coid]
    assert row["venue_order_id"] == "v1" and row["state"] in X.OPEN
    assert [s["side"] for s in rig.venue.sent].count(UP) == 1
    assert tr3["kept"] == [coid]


def test_restart_between_placement_and_rollback_recovers_leg(
        rig, ww, monkeypatch):                               # noqa: F811
    ww["want"] = SET
    steal_room_on_first_submit(rig, "9.80")
    real = X.Btc5mExecutor._cancel
    crashed = []

    def crash_once(self, coid, now, fills):
        if not crashed:
            crashed.append(coid)
            raise SystemExit("process died before the rollback cancel")
        return real(self, coid, now, fills)
    monkeypatch.setattr(X.Btc5mExecutor, "_cancel", crash_once)
    with pytest.raises(SystemExit):
        step(rig)
    again = rig.restart()                    # a fresh process, same disk
    (coid,) = again.live_orders()            # the resting leg is recovered
    assert coid == crashed[0]
    assert again.orders()[coid]["venue_order_id"] == "v1"
    assert held() == D("0.15")               # with its reservation
    # the next step reconciles it by exact id: the policy no longer wants
    # a lone UP leg, so it is cancelled as v1 and nothing new is sent
    ww["want"] = []
    rig.tick()
    rep, tr = step(rig)
    assert len(rig.venue.sent) == 1 and rig.venue.cancelled_ids() == ["v1"]
    assert rig.ex.live_orders() == {} and held() == 0


# ------------------------------------- 5. standalone light-side COMPLETE
def test_complement_alone_places_when_extend_leg_would_not_fit(
        rig, ww, monkeypatch):                               # noqa: F811
    low_envelope(monkeypatch, "0.40")
    ww["want"] = [_leg(UP, "0.30", "0.5", "COMPLEMENT"),
                  _leg(DN, "0.60", "0.5", "EXTEND")]
    rep, tr = step(rig)
    assert [(s["side"], D(s["price"])) for s in rig.venue.sent] == [
        (UP, D("0.30"))]
    assert tr["placed_kinds"] == ["COMPLEMENT"]
    assert rig.venue.cancelled == [] and held() == D("0.15")


def test_complement_kept_when_extend_refused_at_place(rig, ww):  # noqa: F811
    ww["want"] = [_leg(UP, "0.30", "0.5", "COMPLEMENT"),
                  _leg(DN, "0.60", "0.5", "EXTEND")]
    steal_room_on_first_submit(rig, "9.80")
    rep, tr = step(rig)
    assert len(rig.venue.sent) == 1 and rig.venue.cancelled == []
    assert tr["placed_kinds"] == ["COMPLEMENT"] and held() == D("0.15")
