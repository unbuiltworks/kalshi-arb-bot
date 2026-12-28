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
        "c1": {"market": M, "side": "UP", "venue_order_id": "V1",
               "state": "FILLED", "filled_qty": "0.08"},
        "c2": {"market": M, "side": "DOWN", "venue_order_id": "V2",
               "state": "FILLED", "filled_qty": "0.08"},
        "c3": {"market": M, "side": "UP", "venue_order_id": "V3",
               "state": "CANCELLED", "filled_qty": "0"},
        "c4": {"market": M, "side": "DOWN", "venue_order_id": None,
               "state": "CANCELLED", "filled_qty": "0"},
        "x": {"market": "other", "side": "UP", "venue_order_id": "V9",
              "state": "FILLED", "filled_qty": "1"},
    }


def venue():
    return {
        "V1": {"id": "V1", "marketSlug": M, "state": "ORDER_STATE_FILLED",
               "cumQuantity": "0.08", "leavesQuantity": "0"},
        "V2": {"id": "V2", "marketSlug": M, "state": "ORDER_STATE_FILLED",
               "cumQuantity": "0.08", "leavesQuantity": "0"},
        "V3": {"id": "V3", "marketSlug": M, "state": "ORDER_STATE_REJECTED",
               "cumQuantity": "0", "leavesQuantity": "0"},
    }


def legs(up="0.08", dn="0.08"):
    return {C.UP: {"qty": D(up), "cost": D("0.04")},
            C.DOWN: {"qty": D(dn), "cost": D("0.04")}}


class Venue:
    def __init__(self, recs=None, open_rows=(), positions=(), terminal=False):
        self.recs = venue() if recs is None else recs
        self.open_rows, self.rows, self.term = list(open_rows), list(positions), terminal

    def order(self, vid):
        return dict(self.recs.get(vid) or {})

    def open_orders(self):
        return self.open_rows

    def positions(self):
        return self.rows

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
        our_orders=mine, read_order=t.order, open_order_rows=t.open_orders())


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
    assert ev(Ex(legs(), o), Venue())["reason"] == "ORDER_ID_UNKNOWN"


def test_open_order_in_market_refuses_ours_or_foreign():
    t = Venue(open_rows=[{"id": "Z1", "marketSlug": M}])
    assert ev(Ex(legs()), t)["reason"] == "OPEN_ORDER_IN_MARKET"
    t = Venue(open_rows=[{"id": "Z1", "marketSlug": "elsewhere"}])
    assert ev(Ex(legs()), t)["ok"]
    t = Venue(open_rows=[{"id": "Z1"}])
    assert ev(Ex(legs()), t)["reason"] == "OPEN_ORDER_MARKET_UNREADABLE"
    t = Venue(); t.open_rows = None
    assert ev(Ex(legs()), t)["reason"] == "OPEN_ORDERS_UNREADABLE"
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
    assert ev(Ex(legs()), Venue(r))["reason"] == "FILLS_DO_NOT_EQUAL_LEGS"
    r = venue(); r["V3"] = dict(r["V3"], cumQuantity="0.01",
                                state="ORDER_STATE_CANCELED")
    assert ev(Ex(legs()), Venue(r))["reason"] == "FILLS_DO_NOT_EQUAL_LEGS"


def test_stored_evidence_is_rechecked_on_use():
    t, ex = Venue(), Ex(legs())
    RUN.note_close_verification(M, {"read": True, "agrees": True,
                                    "venue_rows": []}, legs(), 990.0,
                                matched=ev(ex, t))
    r = venue(); r["V3"] = dict(r["V3"], cumQuantity="0")
    r["V4"] = {"id": "V4", "marketSlug": M, "state": "ORDER_STATE_CANCELED",
               "cumQuantity": "0", "leavesQuantity": "0"}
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
