"""A matched pair the venue nets to no position row (2026-12-04)."""
import types
from decimal import Decimal as D

import pytest

from src import l5_btc5m_runner as RUN
from src import l5_matched_verification as MV
from src import l5_btc5m_controller as C

M = "cpc-btc-updown-5m-2026-12-04-0325z"


def orders():
    return {
        "c1": {"market": M, "side": "UP", "venue_order_id": "V1", "qty": "0.08", "price": "0.50",
               "state": "FILLED", "filled_qty": "0.08"},
        "c2": {"market": M, "side": "DOWN", "venue_order_id": "V2", "qty": "0.08", "price": "0.50",
               "state": "FILLED", "filled_qty": "0.08"},
        "c3": {"market": M, "side": "UP", "venue_order_id": "V3", "qty": "0.08", "price": "0.40",
               "state": "CANCELLED", "filled_qty": "0"},
        "c4": {"market": M, "side": "DOWN", "venue_order_id": None, "qty": "0.08", "price": "0.40",
               "state": "CANCELLED", "filled_qty": "0"},
        "x": {"market": "other", "side": "UP", "venue_order_id": "V9",
              "state": "FILLED", "filled_qty": "1"},
    }


BUY = {"UP": {"outcomeSide": "OUTCOME_SIDE_YES", "side": "ORDER_SIDE_BUY", "intent": "ORDER_INTENT_BUY_LONG"},
       "DOWN": {"outcomeSide": "OUTCOME_SIDE_NO", "side": "ORDER_SIDE_SELL", "intent": "ORDER_INTENT_BUY_SHORT"}}


def record(vid, side, qty="0.08", cum=None, state="ORDER_STATE_FILLED", wire="0.50"):
    return dict(BUY[side], id=vid, marketSlug=M, state=state, action="ORDER_ACTION_BUY", quantity=float(qty),
                cumQuantity=float(qty if cum is None else cum), leavesQuantity=0, price={"value": wire})


def venue():
    return {"V1": record("V1", "UP"), "V2": record("V2", "DOWN"),
            "V3": record("V3", "UP", cum="0", state="ORDER_STATE_REJECTED", wire="0.40")}


def legs(up="0.08", dn="0.08"):
    return {C.UP: {"qty": D(up), "cost": D("0.04")},
            C.DOWN: {"qty": D(dn), "cost": D("0.04")}}


class Venue:
    def __init__(self, recs=None, open_rows=(), positions=(), terminal=False):
        self.recs = venue() if recs is None else recs
        self.pos_extra, self.open_extra = {}, {}
        self.open_rows, self.rows, self.term = list(open_rows), list(positions), terminal

    def order(self, vid):
        return dict(self.recs.get(vid) or {})

    def open_orders_body(self):
        return dict({"orders": self.open_rows}, **self.open_extra)

    def positions_body(self):
        return dict({"positions": self.rows, "nextCursor": "", "eof": True}, **self.pos_extra)

    def settlement(self, m):
        return {"terminal": self.term}


class Ex:
    def __init__(self, inv, ords=None, live=None):
        self.inv, self.ords, self.live = inv, orders() if ords is None else ords, live or {}

    def orders(self):
        return {k: dict(v) for k, v in self.ords.items()}

    def live_orders(self):
        return self.live

    def inventory(self, m):
        return self.inv


def shell(ex, t, now=1000.0):
    s = types.SimpleNamespace(ex=ex, t=t, clock=lambda: now)
    for n in ("_overlap_refusal", "_matched_evidence", "_matched_no_row"):
        setattr(s, n, types.MethodType(getattr(RUN.Session, n), s))
    return s


@pytest.fixture(autouse=True)
def clean():
    RUN.CLOSE_VERIFIED.clear()
    yield
    RUN.CLOSE_VERIFIED.clear()


def ev(ex, t, lg=None):
    lg = lg or ex.inv
    mine = [r for r in ex.orders().values() if r["market"] == M]
    return MV.matched_no_row_evidence(
        market=M, up_qty=lg[C.UP]["qty"], down_qty=lg[C.DOWN]["qty"],
        our_orders=mine, read_order=t.order, open_orders_body=t.open_orders_body(),
        positions_body=t.positions_body(), open_states=RUN.X.OPEN)


def test_matched_verifies_and_records_ids_and_fills():
    t, ex = Venue(), Ex(legs())
    mv = ev(ex, t)
    assert mv["ok"] and mv["orders"] == [
        {"venue_order_id": "V1", "side": "UP", "filled": "0.08"},
        {"venue_order_id": "V2", "side": "DOWN", "filled": "0.08"},
        {"venue_order_id": "V3", "side": "UP", "filled": "0"}]
    recon = {"read": True, "agrees": True, "venue_rows": []}
    rec = RUN.note_close_verification(M, recon, legs(), 990.0, matched=mv)
    assert rec and rec["matched"]["orders"] == mv["orders"]
    assert shell(ex, t)._overlap_refusal([M]) is None


def test_no_row_without_evidence_still_refuses_at_close():
    recon = {"read": True, "agrees": True, "venue_rows": []}
    assert RUN.note_close_verification(M, recon, legs(), 990.0) is None
    assert not RUN.close_verified(M, legs(), 1000.0)


def test_unmatched_residual_with_no_row_refuses():
    t, ex = Venue(), Ex(legs("0.08", "0.06"))
    assert ev(ex, t)["reason"] == "NOT_MATCHED_RESIDUAL"
    got = shell(ex, t)._overlap_refusal([M])
    assert got["reason"] == "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE"


def test_partial_or_unknown_order_refuses():
    r = venue(); r["V2"] = dict(r["V2"], state="ORDER_STATE_PARTIALLY_FILLED")
    assert ev(Ex(legs()), Venue(r))["reason"] == "ORDER_NOT_TERMINAL"
    r = venue(); del r["V2"]
    assert ev(Ex(legs()), Venue(r))["reason"] == "ORDER_RECORD_UNREADABLE"
    r = venue(); r["V2"] = dict(r["V2"], cumQuantity=None)
    assert ev(Ex(legs()), Venue(r))["reason"] == "ORDER_FILL_UNREADABLE"
    o = orders(); o["c4"]["state"] = "UNCERTAIN"
    assert ev(Ex(legs(), o), Venue())["reason"] == "ORDER_STILL_OPEN_IN_LEDGER"
    o["c4"]["state"] = "FILLED"
    assert ev(Ex(legs(), o), Venue())["reason"] == "ORDER_ID_UNKNOWN"


def test_open_order_in_market_refuses_ours_or_foreign():
    t = Venue(open_rows=[{"id": "Z1", "marketSlug": M}])
    assert ev(Ex(legs()), t)["reason"] == "OPEN_ORDER_IN_MARKET"
    t = Venue(open_rows=[{"id": "Z1", "marketSlug": "elsewhere"}])
    assert ev(Ex(legs()), t)["ok"]
    t = Venue(open_rows=[{"id": "Z1"}])
    assert ev(Ex(legs()), t)["reason"] == "OPEN_ORDERS_INCOMPLETE"
    t = Venue(); t.open_rows = None
    assert ev(Ex(legs()), t)["reason"] == "OPEN_ORDERS_INCOMPLETE"
    ex = Ex(legs(), live={"c9": {"market": M}})
    assert shell(ex, Venue())._overlap_refusal([M])["reason"] == \
        "CAMPAIGN_PREVIOUS_WINDOW_HAS_OPEN_ORDERS"


def test_foreign_order_record_refuses():
    r = venue(); r["V2"] = dict(r["V2"], id="OTHER")
    assert ev(Ex(legs()), Venue(r))["reason"] == "ORDER_RECORD_FOREIGN"
    r = venue(); r["V2"] = dict(r["V2"], marketSlug="cpc-other")
    assert ev(Ex(legs()), Venue(r))["reason"] == "ORDER_RECORD_FOREIGN"


def test_quantity_mismatch_refuses():
    r = venue(); r["V2"] = dict(r["V2"], cumQuantity="0.07")
    assert ev(Ex(legs()), Venue(r))["reason"] == "ORDER_FILL_DISAGREES"
    r = venue(); r["V3"] = dict(r["V3"], cumQuantity="0.01",
                                state="ORDER_STATE_CANCELED")
    assert ev(Ex(legs()), Venue(r))["reason"] == "ORDER_FILL_DISAGREES"


def test_stored_evidence_is_rechecked_on_use():
    t, ex = Venue(), Ex(legs())
    RUN.note_close_verification(M, {"read": True, "agrees": True,
                                    "venue_rows": []}, legs(), 990.0,
                                matched=ev(ex, t))
    r = venue(); r["V3"] = dict(r["V3"], cumQuantity="0")
    r["V4"] = record("V4", "UP", cum="0", state="ORDER_STATE_CANCELED")
    o = orders(); o["c5"] = {"market": M, "side": "UP",
                             "venue_order_id": "V4", "state": "CANCELLED",
                             "filled_qty": "0"}
    got = shell(Ex(legs(), o), Venue(r))._overlap_refusal([M])
    assert got["matched_evidence"] == "MATCHED_EVIDENCE_CHANGED"


def test_restart_rederives_from_the_venue():
    # a restart forgets CLOSE_VERIFIED; the persisted ledger plus fresh venue
    # reads decide, and the same refusals apply
    t, ex = Venue(), Ex(legs())
    assert shell(ex, t)._overlap_refusal([M]) is None
    assert RUN.CLOSE_VERIFIED[M]["matched"]["ok"]
    RUN.CLOSE_VERIFIED.clear()
    r = venue(); r["V1"] = dict(r["V1"], state="ORDER_STATE_NEW",
                                leavesQuantity="0.02")
    got = shell(ex, Venue(r))._overlap_refusal([M])
    assert got["matched_evidence"] == "ORDER_NOT_TERMINAL"


def test_a_venue_row_still_takes_the_row_path():
    row = {"marketSlug": M, "qtyBoughtDecimal": "0.08",
           "qtySoldDecimal": "0.05"}
    got = shell(Ex(legs()), Venue(positions=[row]))._overlap_refusal([M])
    assert got["reason"] == "CAMPAIGN_PREVIOUS_WINDOW_DISAGREES_WITH_VENUE"


# ------------------------------- one venue fill must never count twice (owner review of 7b9786fe7, #251)
def rows_naming_one_order(o, r, t):
    o["c2"]["venue_order_id"] = "V1"


def two_ids_for_one_fill(o, r, t):
    r["V2"] = dict(r["V1"], id="V2")


def offsetting(o, r, t):
    """UP and DOWN totals still agree with our legs; two orders do not."""
    o["c3"].update(state="FILLED", filled_qty="0.03", qty="0.08")
    o["c1"].update(state="CANCELLED", filled_qty="0.05")
    r["V1"] = record("V1", "UP", cum="0.06", state="ORDER_STATE_CANCELED")
    r["V3"] = record("V3", "UP", cum="0.02", state="ORDER_STATE_CANCELED", wire="0.40")


def rec(k, **kw):
    return lambda o, r, t: r[k].update(kw)


def drop(k, f):
    return lambda o, r, t: r[k].pop(f)


BAD = {
    "same id on both sides": ("ORDER_ID_REPEATED", rows_naming_one_order),
    "same id, other spelling": ("ORDER_ID_REPEATED", lambda o, r, t: o["c3"].update(venue_order_id=" v2 ")),
    "one fill served for two ids": ("ORDER_SIDE_DISAGREES", two_ids_for_one_fill),
    "no id": ("ORDER_IDENTITY_UNSTATED", drop("V2", "id")),
    "no market": ("ORDER_IDENTITY_UNSTATED", drop("V2", "marketSlug")),
    "two ids stated": ("ORDER_IDENTITY_UNSTATED", rec("V2", orderId="V7")),
    "two markets stated": ("ORDER_IDENTITY_UNSTATED", rec("V2", market="other")),
    "no market on a cancelled order": ("ORDER_IDENTITY_UNSTATED", drop("V3", "marketSlug")),
    "no intent": ("ORDER_SIDE_UNPROVEN", drop("V2", "intent")),
    "no outcome": ("ORDER_SIDE_UNPROVEN", drop("V2", "outcomeSide")),
    "contradictory intent": ("ORDER_SIDE_UNPROVEN", rec("V2", intent="ORDER_INTENT_BUY_LONG")),
    "a sale": ("ORDER_SIDE_UNPROVEN", rec("V1", side="ORDER_SIDE_SELL", intent="ORDER_INTENT_SELL_LONG")),
    "order mismatch, totals agree": ("ORDER_FILL_DISAGREES", offsetting),
    "other quantity": ("ORDER_TERMS_DISAGREE", rec("V2", quantity=0.09)),
    "other limit": ("ORDER_TERMS_DISAGREE", rec("V2", price={"value": "0.51"})),
    "positions not at the end": ("POSITIONS_INCOMPLETE", lambda o, r, t: t.pos_extra.update(eof=False)),
    "positions without the end flag": ("POSITIONS_INCOMPLETE", lambda o, r, t: t.pos_extra.update(eof=None)),
    "positions with a next page": ("POSITIONS_INCOMPLETE", lambda o, r, t: t.pos_extra.update(nextCursor="n")),
    "malformed position row": ("POSITIONS_INCOMPLETE", lambda o, r, t: t.rows.append("x")),
    "position list missing": ("POSITIONS_INCOMPLETE", lambda o, r, t: t.pos_extra.update(positions=None)),
    "malformed open order": ("OPEN_ORDERS_INCOMPLETE", lambda o, r, t: t.open_rows.append(None)),
    "open orders missing": ("OPEN_ORDERS_INCOMPLETE", lambda o, r, t: t.open_extra.update(orders=None)),
    "open orders with a next page": ("OPEN_ORDERS_INCOMPLETE", lambda o, r, t: t.open_extra.update(nextCursor="n")),
}


@pytest.fixture(params=["retry_off", "retry_on"])
def retry(request, monkeypatch):
    """Always with the finished-window loss discount OFF: this check does not depend on it."""
    from src import l5_btc5m_finished_loss as FL
    monkeypatch.delenv(FL.ENV, raising=False)
    monkeypatch.setattr(RUN, "PREV_WINDOW_READ_BACKOFF_S", 0.0)
    if request.param == "retry_on":
        monkeypatch.setenv(RUN.PREV_WINDOW_READ_RETRY_ENV, "ON")
    else:
        monkeypatch.delenv(RUN.PREV_WINDOW_READ_RETRY_ENV, raising=False)


def close(ex, t, now=990.0):
    """`Session.run`'s own close: reconcile, evidence, note."""
    s = shell(ex, t, now)
    s.market = M
    recon = RUN.Session.reconcile(s)
    inv = ex.inventory(M)
    mv = s._matched_evidence(M, inv) if recon.get("read") and not recon.get("venue_rows") else None
    return RUN.note_close_verification(M, recon, inv, now, matched=mv)


@pytest.mark.parametrize("name", sorted(BAD))
@pytest.mark.parametrize("when", ["close", "next window", "restart"])
def test_bad_evidence_never_verifies_a_matched_window(retry, name, when):
    want, spoil = BAD[name]
    o, r = orders(), venue()
    t, ex = Venue(r), Ex(legs(), o)
    if when == "next window":
        assert close(ex, t)                                     # good at close, bad when used
    spoil(o, r, t)
    if when == "close":
        assert close(ex, t) is None and M not in RUN.CLOSE_VERIFIED
        assert not RUN.close_verified(M, legs(), 991.0)
    elif when == "restart":
        RUN.CLOSE_VERIFIED.clear()
    got = shell(ex, t)._overlap_refusal([M])
    assert got["reason"] == "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE"
    if want == "POSITIONS_INCOMPLETE":
        assert got["positions"] == "INCOMPLETE"
    else:
        assert got["matched_evidence"] == want
    assert ev(ex, t)["reason"] == want


def test_good_evidence_verifies_at_close_next_window_and_after_a_restart(retry):
    t, ex = Venue(), Ex(legs())
    assert close(ex, t)["matched"]["ok"]
    assert shell(ex, t)._overlap_refusal([M]) is None
    RUN.CLOSE_VERIFIED.clear()
    assert shell(ex, t, 5000.0)._overlap_refusal([M]) is None


def test_several_executions_of_one_order_count_once_at_the_cumulative_quantity(retry):
    """DOWN 0.08 filled 0.05 + 0.03 in one order; UP 0.10 filled 0.08 in two parts, the rest cancelled."""
    o, r = orders(), venue()
    o["c1"].update(qty="0.10", state="CANCELLED")
    r["V1"] = record("V1", "UP", qty="0.10", cum="0.08", state="ORDER_STATE_CANCELED")
    r["V2"]["executions"] = [{"lastShares": 0.05}, {"lastShares": 0.03}]
    t, ex = Venue(r), Ex(legs(), o)
    assert close(ex, t) and shell(ex, t)._overlap_refusal([M]) is None
    assert [x["filled"] for x in ev(ex, t)["orders"]] == ["0.08", "0.08", "0"]


def test_a_row_at_the_venue_contradicts_a_matched_no_row_claim():
    t = Venue(positions=[{"marketSlug": M, "qtyBoughtDecimal": "0.08", "qtySoldDecimal": "0"}])
    assert ev(Ex(legs()), t)["reason"] == "POSITION_ROW_PRESENT"


def test_an_incomplete_position_list_beats_close_verification_and_settlement(retry):
    """Nothing weaker stands in for it: not a recent close-time row, not `terminal`."""
    row = {"marketSlug": M, "qtyBoughtDecimal": "0.08", "qtySoldDecimal": "0.05"}
    ex = Ex(legs("0.08", "0.05"))
    t = Venue(positions=[row], terminal=True)
    s = shell(ex, t)
    s.market = M
    recon = {"read": True, "agrees": True, "venue_rows": [row]}
    assert RUN.note_close_verification(M, recon, ex.inventory(M), 990.0)
    t.rows = []
    assert shell(ex, t)._overlap_refusal([M]) is None
    t.pos_extra = {"eof": False}
    assert shell(ex, t)._overlap_refusal([M])["positions"] == "INCOMPLETE"
    assert RUN.Session.reconcile(s) == {"read": False, "error": "POSITIONS_INCOMPLETE"}


def test_the_durable_stop_uses_the_same_strict_check():
    from src import l5_btc5m_stop_reconcile as SR
    import datetime as dt
    good, bad = Ex(legs()), Ex(legs())
    rows_naming_one_order(bad.ords, None, None)
    for ex, ok in ((good, True), (bad, False)):
        RUN.CLOSE_VERIFIED.clear()
        ex.pending_settlement = lambda: [M]
        ex.owns = ex.owns_venue_order_id = lambda i: False
        t = Venue()
        ex.transport = t
        t.open_orders, t.positions = (lambda: []), (lambda: [])
        out = SR.venue_reconciliation(ex, RUN.Session, now=dt.datetime(2026, 12, 4, 3, 31, tzinfo=dt.timezone.utc))
        assert out["markets"][M]["agrees"] is ok, out
        if not ok:
            assert out["markets"][M]["matched_evidence"] == "ORDER_ID_REPEATED"
