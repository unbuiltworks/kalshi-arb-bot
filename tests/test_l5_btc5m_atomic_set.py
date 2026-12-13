"""ATOMIC TWO-SIDED SET for the Win-Win PAIR mode (`_winwin_set_step`).

Defect (live): the set from WW.propose_set was placed leg by leg (UP then
DOWN) and a later-leg refusal `break`-ed, leaving the cheap UP leg resting
alone. Fix: the whole multi-leg set is pre-checked (slots, shared
reservation, subset risk/reserve, profit lock) before any leg is placed; a
later refusal rolls back earlier new legs by exact id, except a light-side
COMPLETE (COMPLEMENT) that is admissible alone. Offline unit tests on a
stubbed executor; limits, prices and propose_set economics are untouched."""
from __future__ import annotations

from decimal import Decimal as D

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW

UP, DN = WW.UP, WW.DOWN
ZERO = D(0)


def _leg(side, px, q, kind):
    return {"side": side, "price": D(px), "qty": D(q), "post_only": True,
            "kind": kind}



def _make(mp, want, *, refuse_side=None, refuse_reason=None, max_live=2,
          agg=None, reserve=None):
    ex = object.__new__(X.Btc5mExecutor)
    live = {}
    sent = {"placed": [], "cancelled": []}
    ex.max_live_orders = max_live
    ex._step_book = None
    ex.params = type("P", (), {"max_exposure_usd": None})()
    mp.setattr(X.Btc5mExecutor, "live_orders", lambda self: dict(live))
    mp.setattr(X.Btc5mExecutor, "_winwin_limits", lambda self: {})
    mp.setattr(X.Btc5mExecutor, "_profit_lock_on", lambda self, m: False)
    mp.setattr(X.Btc5mExecutor, "_profit_lock_state", lambda self, m: {
        "ok": True, "qty": {UP: ZERO, DN: ZERO}, "cost": {UP: ZERO, DN: ZERO},
        "pending": [], "fills": []})

    def place(self, market, op, now, report):
        if op["side"] == refuse_side:
            report["refused"].append({"order": dict(op), "reason": refuse_reason})
            return
        coid = "c-%s-%d" % (op["side"], len(sent["placed"]))
        live[coid] = dict(op)
        sent["placed"].append(coid)
        report["placed"].append(dict(op, client_order_id=coid))

    def cancel(self, coid, now, fills):
        live.pop(coid, None)
        sent["cancelled"].append(coid)
        return {"id": coid, "refused": None, "sent": True, "terminal": True}
    mp.setattr(X.Btc5mExecutor, "_place", place)
    mp.setattr(X.Btc5mExecutor, "_cancel", cancel)
    mp.setattr(WW, "propose_set", lambda **k: ([dict(w) for w in want], {"why": "OK"}))
    mp.setattr(WW, "subset_risk", lambda q, c, p, l: {"ok": True, "breach": []})
    mp.setattr(WW, "set_reserve_ok", reserve or (lambda **k: True))
    mp.setattr(X.RESV, "aggregate", lambda file_path=None: (
        {"ok": False, "reason": "RESERVATION_PATH_UNSET", "usd": None}
        if agg is None else {"ok": True, "usd": D(agg)}))
    return ex, live, sent


def _step(ex):
    report = {"placed": [], "refused": [], "cancelled": [], "fills": [],
              "accumulation_eval": {"x": 1}}
    tr = {}
    st_ = {"ok": True, "qty": {UP: ZERO, DN: ZERO}, "cost": {UP: ZERO, DN: ZERO},
           "pending": [], "fills": []}
    ex._winwin_set_step("M", None, 30, report, tr, [], [], st_,
                        {"maker_fee_per_share": ZERO})
    return report, tr


SET = [_leg(UP, "0.30", "0.5", "OPEN_2S"), _leg(DN, "0.60", "0.5", "OPEN_2S")]
RESV_REASON = "SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP"


def test_second_leg_reservation_room_short_nothing_placed(monkeypatch):
    ex, live, sent = _make(monkeypatch, SET, refuse_side=DN,
                           refuse_reason=RESV_REASON, agg="9.70")
    report, tr = _step(ex)
    assert live == {} and sent["placed"] == []
    assert tr["why"] == "SET_PRECHECK:SHARED_RESERVATION"
    assert report["accumulation_eval"]["advisory"] is True


def test_second_leg_refused_at_place_first_rolled_back(monkeypatch):
    ex, live, sent = _make(monkeypatch, SET, refuse_side=DN,
                           refuse_reason=RESV_REASON, agg="0")   # precheck cannot see it
    report, tr = _step(ex)
    assert live == {}
    assert sent["cancelled"] == sent["placed"] == ["c-UP-0"]
    assert [l_["outcome"] for l_ in tr["set_legs"]] == ["rolled_back", "refused"]
    assert tr["placed"] is False


def test_slot_bound_nothing_placed(monkeypatch):
    ex, live, sent = _make(monkeypatch, SET, max_live=1)
    report, tr = _step(ex)
    assert live == {} and sent["placed"] == []
    assert tr["why"] == "SET_PRECHECK:SLOT_BOUND"


def test_reserve_recheck_failure_nothing_placed(monkeypatch):
    calls = []

    def reserve(**k):          # admissible when proposed; the state then moved
        calls.append(1)
        return len(calls) == 1 or not any(p[0] == DN for p in k["pending"])
    ex, live, sent = _make(monkeypatch, SET, reserve=reserve)
    report, tr = _step(ex)
    assert live == {} and sent["placed"] == []


def test_light_side_complete_alone_still_placed(monkeypatch):
    want = [_leg(UP, "0.30", "0.4", "COMPLEMENT"), _leg(DN, "0.50", "0.5", "EXTEND")]
    ex, live, sent = _make(monkeypatch, want, refuse_side=DN,
                           refuse_reason=RESV_REASON, agg="9.80")
    report, tr = _step(ex)
    assert list(live) == ["c-UP-0"] and sent["cancelled"] == []
    assert tr["placed_kinds"] == ["COMPLEMENT"]
    outs = {l_["side"]: l_["outcome"] for l_ in tr["set_legs"]}
    assert outs == {UP: "placed", DN: "refused"}


def test_light_side_complete_kept_when_later_leg_refused_at_place(monkeypatch):
    want = [_leg(UP, "0.30", "0.4", "COMPLEMENT"), _leg(DN, "0.50", "0.5", "EXTEND")]
    ex, live, sent = _make(monkeypatch, want, refuse_side=DN,
                           refuse_reason=RESV_REASON, agg="0")
    report, tr = _step(ex)
    assert list(live) == ["c-UP-0"] and sent["cancelled"] == []


def test_both_legs_ok_both_placed(monkeypatch):
    ex, live, sent = _make(monkeypatch, SET, agg="1.00")
    report, tr = _step(ex)
    assert sorted(live) == ["c-DOWN-1", "c-UP-0"] and sent["cancelled"] == []
    assert tr["placed_kinds"] == ["OPEN_2S", "OPEN_2S"]
    assert [l_["outcome"] for l_ in tr["set_legs"]] == ["placed", "placed"]


def test_unreadable_reservation_fails_closed_nothing_placed(monkeypatch):
    ex, live, sent = _make(monkeypatch, SET, agg=None)
    report, tr = _step(ex)
    assert live == {} and sent["placed"] == []
    assert tr["why"] == "SET_PRECHECK:SHARED_RESERVATION"
    assert tr["set_precheck"]["reason"] == "RESERVATION_PATH_UNSET"
