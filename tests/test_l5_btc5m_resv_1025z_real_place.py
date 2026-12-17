"""2026-12-17 10:25:52 reservation state through the executor's fallback AND cycle-taker paths with the REAL
`_place` (authorization claim, arming, account and lane caps, envelope scope via `may_submit`, the shared
reservation) -- the gates that tests/test_l5_btc5m_resv_1025z_e2e.py stubs. OFFLINE.

Environment: the stage-5 arming package (tests/test_l5_btc5m_stage5_scaled_e2e.Sim: envelope max_aggregate 7.50,
daily loss 10.50, account cap 7.50, size-scaled stage) built with the maker-hybrid fallback (taker granted, not
maker-only), against the scripted venue. Fixtures that are NOT the real path: the fallback trigger (forced), the
behaviour probe (ok), the fallback pricing cfg (the 1025z partial-recovery cfg), taker slippage 0 ticks (as the
1025z partial-recovery regression), the step's account loss room (10.50 = the package's daily loss, or 3.00), and
for the cycle taker a reduced `MH.cycle_taker_plan`. Synthetic ids; no venue evidence."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_winwin_seed as WW
from src import l5_shared_reservation as RESV
from tests import test_l5_btc5m_stage5_scaled_e2e as S5
from tests.test_l5_btc5m_resv_1025z_e2e import CFG5, book

P = X.COID_PREFIX
DN, UP1, UP2, OUP, ODN = P + "rp-dn", P + "rp-up1", P + "rp-up2", P + "rp-oup", P + "rp-odn"
M = S5.M0


def report():
    return {"market": M, "action": None, "why": None, "placed": [], "cancelled": [], "refused": [],
            "would_submit": [], "fills": [], "inventory": None, "exposure": {}, "halted_reason": None,
            "arming_refusal": None}


class Real:
    def __init__(self, tmp_path, mp, *, split=True, room="10.50", cycle=False, reread=book):
        orig = S5.package
        mp.setattr(S5, "package", lambda stage="5", **o: orig(stage, maker_hybrid=True, mh_fallback=True,
                                                               maker_only=False, **o))
        self.sim = S5.Sim(tmp_path, mp, S5.oscillating)
        if cycle:
            mp.setenv(MH.CYCLE_TAKER_ENV, "YES")                 # the cycle taker's own owner switch
        if split:
            mp.setenv(X.RESV_GROSS_LOSS_SPLIT_ENV, "ON")
        else:
            mp.delenv(X.RESV_GROSS_LOSS_SPLIT_ENV, raising=False)
        mp.setenv(X.TAKER_SLIPPAGE_TICKS_ENV, "0")
        mp.delenv(X.TAKER_FEE_COEF_FLOOR_ENV, raising=False)
        mp.setattr(MH, "fallback_trigger", lambda **k: (True, {"by_move": True}))
        mp.setattr(MH, "fallback_cfg_for", lambda cfg: dict(CFG5))
        ex, v = self.ex, self.v = self.sim.ex, self.sim.venue
        self.sim.clock.t = S5.T0.timestamp() + 60
        self.now = dt.datetime.fromtimestamp(self.sim.clock(), dt.timezone.utc)
        v.cancel_owner_oracle = lambda oid: True
        v.armed = True
        ex._step_book = book()
        ex.book_reread_fn = (lambda m: reread()) if callable(reread) else (lambda m: reread)
        ex._step_loss_room = D(room)
        ex._taker_open_probe_ok = lambda: True
        oids = {}
        for c, q, px in ((UP1, "5", "0.54"), (UP2, "2.20", "0.59")):
            oids[c] = v.submit({"client_order_id": c, "market": M, "side": "UP", "qty": q, "price": px,
                                "post_only": True, "intent": "BUY"})["order_id"]
        self.oids = oids
        base = {"market": M, "filled_cost": "0", "filled_qty": "0", "created_at": self.now.isoformat(),
                "post_only": True}
        rows = {UP1: dict(base, client_order_id=UP1, side="UP", qty="5", price="0.54", state=X.LIVE,
                          venue_order_id=oids[UP1], reason=WW.REASON, open_pair=not cycle),
                UP2: dict(base, client_order_id=UP2, side="UP", qty="2.20", price="0.59", state=X.LIVE,
                          venue_order_id=oids[UP2], reason=WW.REASON)}
        if cycle:
            #: a balanced 1/1 opening, then a LADDER DOWN 5 @0.37 fill: the subsequent-cycle taker's state
            #: (same light-side makers and DOWN 5 @0.37 as 1025z; the opening is 1/1 so the holds fit 7.50)
            rows.update({
                ODN: dict(base, client_order_id=ODN, side="DOWN", qty="1", price="0.45", state=X.FILLED,
                          filled_qty="1", filled_cost="0.45", venue_order_id="v-odn", reason=WW.REASON,
                          open_pair=True),
                OUP: dict(base, client_order_id=OUP, side="UP", qty="1", price="0.47", state=X.FILLED,
                          filled_qty="1", filled_cost="0.47", venue_order_id="v-oup", reason=WW.REASON,
                          open_pair=True),
                DN: dict(base, client_order_id=DN, side="DOWN", qty="5", price="0.37", state=X.FILLED,
                         filled_qty="5", filled_cost="1.85", venue_order_id="v-dn", reason=WW.REASON,
                         mh_first_fill_t="10")})
            ex._ledger["inventory"][M] = {"DOWN": {"qty": "6", "cost": "2.30"}, "UP": {"qty": "1", "cost": "0.47"}}
            holds = ((ODN, "0.45"), (OUP, "0.47"), (DN, "1.85"), (UP1, "2.70"), (UP2, "1.298"))
        else:
            rows[DN] = dict(base, client_order_id=DN, side="DOWN", qty="5", price="0.37", state=X.FILLED,
                            filled_qty="5", filled_cost="1.85", venue_order_id="v-dn", reason=WW.REASON,
                            open_pair=True, mh_first_fill_t="10")
            ex._ledger["inventory"][M] = {"DOWN": {"qty": "5", "cost": "1.85"}, "UP": {"qty": "0", "cost": "0"}}
            holds = ((DN, "1.85"), (UP1, "2.70"), (UP2, "1.298"))
        ex._ledger["orders"].update(rows)
        for k, u in holds:
            assert RESV.reserve(lane=X.STRATEGY, key=k, usd=u, now="t", cap_usd=D("7.50"))["ok"]

    def crosses(self):
        return [s for s in self.v.sent if s.get("post_only") is False]

    def fallback(self):
        rep = report()
        return self.ex._mh_fallback_step(M, self.now, D("60"), rep), rep

    def cycle(self):
        rep = report()
        return self.ex._mh_cycle_taker_step(M, self.now, D("120"), rep), rep


def test_fallback_real_place_split_on_crosses_with_fee_inclusive_atomic_hold(tmp_path, monkeypatch):
    r = Real(tmp_path, monkeypatch)
    assert RESV.aggregate()["usd"] == D("5.848")
    out, rep = r.fallback()
    assert out["light_cancel"] == {UP1: "CONFIRMED_TERMINAL", UP2: "CONFIRMED_TERMINAL"}
    assert out["withdrawn_reconciled"] == {UP1: "0", UP2: "0"} and out["resv_sync_after_withdraw"] is True
    (tk,) = r.crosses()
    assert tk["side"] == "UP" and D(tk["qty"]) == D("5") and D(tk["price"]) == D("0.68")
    assert tk["mode"] == "TAKER" and tk["reason"] == X.TAKER_OPEN_COMPLETE_REASON
    e = rep["exposure"]
    #: the real `_place` evidence: every gate passed, the hold is 3.40 + fee 0.12 on the re-synced 1.85
    assert D(e["reservation"]["usd"]) == D("3.52") and D(e["reservation"]["aggregate_usd"]) == D("5.37")
    assert D(e["reservation_gross_cap_usd"]) == D("7.50") and D(e["reservation_fee_usd"]) == D("0.12")
    assert D(e["daily_loss_room_usd"]) == D("10.50")
    lt = e["reservation_loss_terms"]
    #: loss cap = min(step room 10.50, daily room 10.50, campaign loss budget 3)
    assert D(lt["worst_case_loss_usd"]) == D("1.97") and D(lt["loss_cap_usd"]) == D("3")
    assert e["envelope"]                                               # the real may_submit ran and passed
    assert not rep["refused"]


def test_fallback_real_place_split_off_unchanged_refuses(tmp_path, monkeypatch):
    """d42b1a57 alone with the real gates: risk_ok's gross 5.848 + 3.40 > 7.50 shrinks the cross; it is sent
    only if the real `_place` admits it. Either way no reservation is ever above its cap."""
    r = Real(tmp_path, monkeypatch, split=False)
    out, rep = r.fallback()
    assert "daily_loss_room_usd" not in rep["exposure"] and "reservation_fee_usd" not in rep["exposure"]
    assert RESV.aggregate()["usd"] <= D("7.50")
    for tk in r.crosses():
        assert D(tk["qty"]) < D("5")                                  # never the full cross on 5.848


def test_fallback_real_place_atomic_loss_refusal_when_sibling_takes_room(tmp_path, monkeypatch):
    r = Real(tmp_path, monkeypatch, room="3.00")
    #: pre-cancel risk passes only on the room the makers leave; force the precheck past it, then a sibling
    #: lane reserves 1.20 just before the lock: 1.97 + 1.20 > 3.00 under the lock
    monkeypatch.setattr(X.Btc5mExecutor, "_scaled_loss_fault", lambda self, *a, **k: None)
    real = X.Btc5mExecutor._resv_split_terms

    def late(self, *a, **k):
        t = real(self, *a, **k)
        assert RESV.reserve(lane="sibling", key="sib", usd="1.20", now="t", cap_usd=D("7.50"))["ok"]
        return t
    monkeypatch.setattr(X.Btc5mExecutor, "_resv_split_terms", late)
    out, rep = r.fallback()
    assert not r.crosses()
    assert any("RESERVATION_WOULD_EXCEED_LOSS_ROOM" in str(x.get("reason")) for x in rep["refused"]), rep["refused"]


def test_fallback_real_place_with_a_3_dollar_account_room(tmp_path, monkeypatch):
    """With a 3.00 account loss room the pre-cancel check still counts the UP makers being replaced in the worst
    case (DOWN wins: 1.85 - 5 + 3.998 + 0.68q), so the pre-cancel plan is a SHRUNK partial; after the confirmed
    withdrawal the re-price sees worst case 1.85 + fee and the full 5 crosses."""
    r = Real(tmp_path, monkeypatch, room="3.00")
    out, rep = r.fallback()
    (tk,) = r.crosses()
    assert D(tk["qty"]) == D("5")
    assert D(rep["exposure"]["reservation_loss_terms"]["loss_cap_usd"]) == D("3.00")


def test_cycle_taker_real_place_split_on_reconcile_resync_reread(tmp_path, monkeypatch):
    seen = {}

    def plan(**k):
        """the cycle-taker pricing (MH.cycle_taker_plan) reduced to: buy the light gap at the touch of the book
        it is GIVEN, subject to the executor's own risk_fn (fixture; the real plan's cfg limits are not under
        test here)"""
        bk = k["book"]
        seen.setdefault("asks", []).append(str(bk["ask"]))
        lim = D(str(bk["ask"]))
        q, why = k["qty"]["DOWN"] - k["qty"]["UP"], None
        while q > 0:                              # the largest whole quantity the executor's risk_fn admits
            fee = X.Btc5mExecutor._resv_fee(q, lim, False)
            ok, why = k["risk_fn"]([("UP", q, lim, fee)])
            if ok:
                return {"ok": True, "legs": [("UP", q, lim, fee)], "notional_usd": str(q * lim),
                        "order_loss_usd": "0.10", "pair_all_in": "0.95"}
            q -= 1
        return {"ok": False, "why": "RISK:%s" % why}
    monkeypatch.setattr(MH, "cycle_taker_plan", plan)
    r = Real(tmp_path, monkeypatch, cycle=True, reread=lambda: book(ask="0.60"))
    r.v.fill(r.oids[UP1], "1")                    # a fill races the withdrawal
    out, rep = r.cycle()
    assert out["light_cancel"] == {UP1: "CONFIRMED_TERMINAL", UP2: "CONFIRMED_TERMINAL"}
    assert out["withdrawn_reconciled"] == {UP1: "1", UP2: "0"} and out["resv_sync_after_withdraw"] is True
    assert out["book_after_withdraw"]["ask"] == "0.60" and seen["asks"] == ["0.68", "0.60"]   # re-priced on the re-read
    (tk,) = r.crosses()
    assert tk["reason"] == X.MH_CYCLE_TAKER_REASON and D(tk["qty"]) == D("4") and D(tk["price"]) == D("0.60")
    e = rep["exposure"]
    assert e["reservation"]["usd"] == str(D("4") * D("0.60") + X.Btc5mExecutor._resv_fee(D("4"), D("0.60"), False))
    snap = RESV.snapshot()["holds"]
    assert D(snap[UP1]["usd"]) == D("0.54") and UP2 not in snap        # raced fill keeps its cost; UP2 released


@pytest.mark.parametrize("bad,why", [(book(age=99), "BOOK_STALE_AFTER_WITHDRAW"),
                                     (dict(book(), bid=None), "BOOK_UNREADABLE_AFTER_WITHDRAW")])
def test_cycle_taker_bad_reread_refuses(tmp_path, monkeypatch, bad, why):
    monkeypatch.setattr(MH, "cycle_taker_plan", lambda **k: {
        "ok": True, "legs": [("UP", D("5"), D("0.68"), D("0.12"))], "notional_usd": "3.40",
        "order_loss_usd": "0.1", "pair_all_in": "0.95"})
    r = Real(tmp_path, monkeypatch, cycle=True, reread=bad)
    out, _rep = r.cycle()
    assert out["outcome"] == "CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP" and out["after_withdraw_refusal"] == why
    assert not r.crosses()
