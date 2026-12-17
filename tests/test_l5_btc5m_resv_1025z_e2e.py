"""2026-12-17 10:25:52 MH_FALLBACK reservation refusal, END TO END through the executor fallback path. OFFLINE.

Reconstructed reservation state at the refusal (synthetic ids, no venue data):
  DOWN 5 @0.37 filled (opening)             hold 1.85
  UP 5 @0.54 resting (opening maker leg)     hold 2.70  } the $3.998 existing maker reservation
  UP 2.20 @0.59 resting (maker)              hold 1.298 }
  aggregate 5.848; recovery cross UP 5 @0.68 = 3.40 (+ worst fee 0.12); envelope gross cap 7.50,
  daily-loss room 3.00.

The executor itself runs `_mh_fallback_step`: price -> risk_ok (reservation) -> withdraw the two UP makers by
exact id -> confirm terminal -> reconcile their final fills -> re-sync the shared reservation -> re-read the
book -> rerun the checks -> re-price -> `_place`. The venue is the scripted tests/test_l5_btc5m_execution.Venue.

WHAT IS STUBBED: the opening-phase preconditions that are not under test (two-sided switch, taker grant,
probe, unrelated residual, the fallback trigger, the Win-Win subset risk) and `_place`'s gates that precede
the shared reservation (authorization claim, account/lane caps, envelope scope). `_place`'s reservation
segment -- the gross cap, the split terms and the atomic `RESV.reserve` -- is run by calling the executor's own
helpers in `_place`'s order (`_reservation_cap`, `_scaled_loss_fault`, `_recovery_gross_cap`,
`_resv_split_terms`, `RESV.reserve`); nothing about venue depth or economics is evidenced here."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_winwin_seed as WW
from src import l5_shared_reservation as RESV
from tests import test_l5_btc5m_execution as T5

UTC = dt.timezone.utc
M = "cpc-btc-updown-5m-2026-12-17-1025z"
NOW = dt.datetime(2026, 12, 17, 10, 25, 52, tzinfo=UTC)
FLAG = X.RESV_GROSS_LOSS_SPLIT_ENV
P = X.COID_PREFIX
DN, UP1, UP2 = P + "e2e-dn", P + "e2e-up1", P + "e2e-up2"
CFG5 = {"pair_cap": D("1.15"), "max_open_loss_usd": D("0.40"), "pair_ceiling_all_in": D("1.15")}


def book(ask="0.68", depth="393.74", age=0.2):
    a = D(ask)
    return {"bid": a - D("0.01"), "ask": a, "bid_shares": "50", "ask_shares": depth, "age_s": age,
            "ask_rungs": {"UP": [[str(a), depth]], "DOWN": [[str(D("1") - a + D("0.02")), "100"]]}}


class Rig:
    def __init__(self, tmp_path, mp, *, split=True, reread=book):
        self.mp = mp
        mp.setenv(RESV.PATH_ENV, str(tmp_path / "resv.json"))
        for mod in (RESV, X.RESV):
            mp.setattr(mod, "aggregate_ceiling", lambda: D("10"))
        mp.setattr(X.PMODE, "envelope", lambda now=None: {"ok": True, "scope": {
            "max_aggregate_usd": D("7.50"), "max_daily_loss_usd": D("3.00")}})
        mp.setattr(X, "campaign_loss_verdict", lambda d, h, n: {"ok": True, "room_usd": "5"})
        mp.setattr(X, "size_scaled_stage", lambda: True)
        mp.delenv(X.ACCOUNT_CAP_ENV, raising=False)
        mp.delenv(X.TAKER_FEE_COEF_FLOOR_ENV, raising=False)
        mp.setenv(MH.ENV, "YES")
        if split:
            mp.setenv(FLAG, "ON")
        else:
            mp.delenv(FLAG, raising=False)
        mp.setattr(MH, "fallback_trigger", lambda **k: (True, {"by_move": True}))
        mp.setattr(MH, "fallback_cfg_for", lambda cfg: dict(CFG5))
        mp.setattr(WW, "subset_risk", lambda *a, **k: {"ok": True, "worst": None, "breach": None})
        mp.setattr(WW, "bound_limits", lambda lims=None: {"window_loss_usd": D("3"), "unmatched_usd": D("3")})
        self.venue = T5.Venue()
        ex = self.ex = X.Btc5mExecutor(self.venue, str(tmp_path / "ledger.json"), now_fn=lambda: NOW)
        ex._winwin_two_sided_on = lambda: True
        ex._taker_open_granted = lambda now: True
        ex._taker_open_probe_ok = lambda: True
        ex._taker_open_residual = lambda m, **k: None
        ex._winwin_limits = lambda: {}
        ex._step_loss_room = D("3.00")
        ex._step_book = book()
        self.rereads = []

        def rr(m):
            self.rereads.append(m)
            return reread() if callable(reread) else reread
        ex.book_reread_fn = rr
        ex._profit_lock_state = self._pls
        self.sent_resv = []
        ex._place = self._place
        # the reconstructed 10:25:52 state
        oids = {}
        for c, sd, q, px in ((UP1, "UP", "5", "0.54"), (UP2, "UP", "2.20", "0.59")):
            r = self.venue.submit({"client_order_id": c, "market": M, "side": sd, "qty": q, "price": px,
                                   "post_only": True})
            oids[c] = r["order_id"]
        self.oids = oids
        base = {"market": M, "filled_cost": "0", "filled_qty": "0", "created_at": NOW.isoformat()}
        ex._ledger["orders"].update({
            DN: dict(base, client_order_id=DN, side="DOWN", qty="5", price="0.37", state=X.FILLED,
                     filled_qty="5", filled_cost="1.85", venue_order_id="v-dn", reason=WW.REASON,
                     open_pair=True, post_only=True, mh_first_fill_t="10"),
            UP1: dict(base, client_order_id=UP1, side="UP", qty="5", price="0.54", state=X.LIVE,
                      venue_order_id=oids[UP1], reason=WW.REASON, open_pair=True, post_only=True),
            UP2: dict(base, client_order_id=UP2, side="UP", qty="2.20", price="0.59", state=X.LIVE,
                      venue_order_id=oids[UP2], reason=WW.REASON, post_only=True)})
        ex._ledger["inventory"][M] = {"DOWN": {"qty": "5", "cost": "1.85"}, "UP": {"qty": "0", "cost": "0"}}
        for k, u in ((DN, "1.85"), (UP1, "2.70"), (UP2, "1.298")):
            assert RESV.reserve(lane=X.STRATEGY, key=k, usd=u, now="t", cap_usd=D("10"))["ok"]
        assert RESV.aggregate()["usd"] == D("5.848")

    def _pls(self, market):
        inv = self.ex.inventory(market)
        pend = [(r["side"], D(r["qty"]) - D(r["filled_qty"]), D(r["price"]), D("0"))
                for r in self.ex._ledger["orders"].values()
                if r.get("market") == market and r.get("state") in X.OPEN]
        return {"ok": True, "qty": {s: inv[s]["qty"] for s in C.SIDES},
                "cost": {s: inv[s]["cost"] for s in C.SIDES}, "pending": pend}

    def _place(self, market, order, now, report, **kw):
        """`_place`'s reservation segment, in `_place`'s order, with the executor's own helpers; then the POST."""
        ex = self.ex
        side, qty, price = order["side"], D(str(order["qty"])), D(str(order["price"]))
        exp = {}
        coid = P + "e2e-x%d" % len(self.sent_resv)
        cap, why = ex._reservation_cap(market, now, exp)
        assert why is None
        f = ex._scaled_loss_fault(market, [(side, qty, price)], now, exp)
        if f is not None:
            report["refused"].append({"reason": f[0]})
            return
        usd, kw_ = price * qty, {}
        if X.resv_gross_loss_split_on():
            cap = ex._recovery_gross_cap(cap, now)
            why, t = ex._resv_split_terms(market, side, qty, price, order.get("post_only"), now, exp)
            assert why is None
            usd, kw_ = t["usd"], t["kw"]
        r = RESV.reserve(lane=X.STRATEGY, key=coid, usd=usd, now=now, cap_usd=cap, **kw_)
        self.sent_resv.append(dict(r, cap=cap, kw=kw_, usd_held=usd))
        if not r["ok"]:
            report["refused"].append({"reason": "SHARED_RESERVATION:%s" % r["reason"]})
            return
        a = self.venue.submit({"client_order_id": coid, "market": market, "side": side, "qty": str(qty),
                               "price": str(price), "post_only": False})
        ex._ledger["orders"][coid] = {"client_order_id": coid, "market": market, "side": side,
                                      "price": str(price), "qty": str(qty), "venue_order_id": a["order_id"],
                                      "state": X.LIVE, "filled_qty": "0", "filled_cost": "0",
                                      "reason": order.get("reason"), "post_only": False}

    def run(self):
        rep = {"fills": [], "refused": [], "cancelled": [], "placed": []}
        out = self.ex._mh_fallback_step(M, NOW, D("60"), rep)
        return out, rep


def crosses(rig):
    return [s for s in rig.venue.sent if s.get("post_only") is False]


def test_1025z_split_on_withdraw_confirm_resync_reprice_submit(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    out, rep = rig.run()
    #: both makers withdrawn by exact id and confirmed terminal BEFORE the cross
    assert out["light_cancel"] == {UP1: "CONFIRMED_TERMINAL", UP2: "CONFIRMED_TERMINAL"}
    #: (the unfilled cross remainder is then cancelled by the existing settle step: the venue does not fill it)
    assert set(rig.venue.cancelled_ids()[:2]) == {rig.oids[UP1], rig.oids[UP2]}
    assert out["withdrawn_reconciled"] == {UP1: "0", UP2: "0"}
    assert out["resv_sync_after_withdraw"] is True and rig.rereads == [M]
    assert out["trigger_after_withdraw"] is True
    #: the cross, as the executor's own partial planner prices it at the 0.68 touch: limit 0.69 (one slip
    #: tick), 4.66 of the 5 gap (bounded by max_open_loss 0.40), held with its worst fee on the RE-SYNCED
    #: aggregate. fee = 0.11 x 4.66 x 0.69 x 0.31 = 0.1096... -> 0.11
    (tk,) = crosses(rig)
    assert tk["side"] == "UP" and D(tk["qty"]) == D("4.66") and D(tk["price"]) == D("0.69")
    (rv,) = rig.sent_resv
    held = D("4.66") * D("0.69") + D("0.11")
    assert rv["ok"] and rv["usd_held"] == held and rv["cap"] == D("7.50")
    assert D(rv["aggregate_usd"]) == D("1.85") + held
    #: the daily-loss room was checked under the lock: worst case 1.85 + fee 0.11 <= 3.00
    assert rv["kw"]["loss_usd"] == D("1.96") and rv["kw"]["loss_cap_usd"] == D("3.00")
    assert out["outcome"] != "SHARED_RESERVATION_ROOM"


def test_1025z_flag_off_d42b_alone_refuses(tmp_path, monkeypatch):
    """Without the split (= d42b1a57 alone, scaled stage): risk_ok sees agg 5.848 + the cross, so the partial
    planner shrinks the cross to what fits 7.50 gross while the makers still count; the makers are withdrawn;
    then the reservation cap `_place` enforces still folds the daily-loss room (3.00): 1.85 + cross > 3.00 and
    the cross is REFUSED. No crossing order is sent. (Live 10:25:52 ran before d42b and refused earlier, at
    risk_ok, SHARED_RESERVATION_ROOM.)"""
    rig = Rig(tmp_path, monkeypatch, split=False)
    out, rep = rig.run()
    assert out["outcome"] == "REFUSED:LEG_NOT_ADMITTED:SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP"
    assert D(out["plan"]["qty"]) < D("5") and out["plan"].get("partial_of_gap")
    assert not crosses(rig)
    assert rig.sent_resv[0]["cap"] == D("3.00")


def test_1025z_fill_raced_the_cancel_is_reconciled_before_resizing(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    rig.venue.fill(rig.oids[UP1], "2")                     # UP1 2 @0.54 filled before the cancel landed
    out, _rep = rig.run()
    assert out["withdrawn_reconciled"][UP1] == "2"
    inv = rig.ex.inventory(M)
    assert inv["UP"]["qty"] == D("2")
    (tk,) = crosses(rig)
    #: the replacement covers only the remaining gap 5 - 2 = 3
    assert D(tk["qty"]) == D("3")
    #: the raced fill keeps its cost hold (1.08); UP2's hold released
    snap = RESV.snapshot()
    assert D(snap["holds"][UP1]["usd"]) == D("1.08") and UP2 not in snap["holds"]


def test_1025z_cancel_not_confirmed_never_crosses_and_holds_stay(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    rig.venue.lag[rig.oids[UP2]] = 5
    out, _rep = rig.run()
    assert out["outcome"] == "CANCEL_PENDING" and not crosses(rig)
    assert D(RESV.snapshot()["holds"][UP2]["usd"]) == D("1.298")


@pytest.mark.parametrize("bad,why", [(None, "BOOK_REREAD_FAILED:NOT_A_BOOK"),
                                     (book(age=99), "BOOK_STALE_AFTER_WITHDRAW"),
                                     (dict(book(), ask=None), "BOOK_UNREADABLE_AFTER_WITHDRAW")])
def test_1025z_book_reread_failure_refuses_after_withdraw(tmp_path, monkeypatch, bad, why):
    rig = Rig(tmp_path, monkeypatch, reread=bad)
    if bad is None:
        rig.ex.book_reread_fn = lambda m: None
    out, _rep = rig.run()
    assert out["outcome"] == "CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP" and out["after_withdraw_refusal"] == why
    assert not crosses(rig)


def test_1025z_unwired_reread_refuses(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    del rig.ex.book_reread_fn
    out, _rep = rig.run()
    assert out["after_withdraw_refusal"] == "BOOK_REREAD_UNAVAILABLE" and not crosses(rig)


def test_1025z_reprice_on_the_fresh_book_refuses_when_it_moved(tmp_path, monkeypatch):
    #: the re-read book has UP at 0.80: above the pair cap -> no cross after the withdrawal
    rig = Rig(tmp_path, monkeypatch, reread=lambda: book(ask="0.80"))
    out, _rep = rig.run()
    assert out["outcome"].startswith("HANDED_OVER_AFTER_CANCEL:"), out["outcome"]
    assert not crosses(rig)


def test_1025z_atomic_daily_loss_room_refuses_when_a_sibling_took_it(tmp_path, monkeypatch):
    """A sibling lane reserves 1.20 after this lane's unlocked pre-checks ran: under the lock the worst case
    1.97 + 1.20 > 3.00 daily-loss room refuses, although gross 1.85 + 1.20 + 3.52 <= 7.50."""
    rig = Rig(tmp_path, monkeypatch)
    real = rig.ex._resv_split_terms

    def late_sibling(*a, **k):
        r = real(*a, **k)
        assert RESV.reserve(lane="sibling", key="sib", usd="1.20", now="t", cap_usd=D("10"))["ok"]
        return r
    rig.ex._resv_split_terms = late_sibling
    out, rep = rig.run()
    assert not crosses(rig)
    assert rep["refused"][-1]["reason"] == "SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_LOSS_ROOM"
    assert out["outcome"].startswith("REFUSED:LEG_NOT_ADMITTED")
