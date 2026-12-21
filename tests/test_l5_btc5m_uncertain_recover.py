"""Lost-ACK recovery (L5_BTC5M_UNCERTAIN_RECOVER, default OFF). Simulated venue only.

The double here behaves like the venue on the points that matter: it takes and echoes NO client order id
(open-order rows and order reads carry the exchange id only), a filled order leaves the open list, and trade
activity names the order by exchange id inside the per-party execution object.
"""
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_execution as T
from tests.test_l5_btc5m_execution import armed, clean_env  # noqa: F401

UP, DOWN = "UP", "DOWN"
ENV = X.UNCERTAIN_RECOVER_ENV


class RealVenue(T.Venue):
    def __init__(self):
        super().__init__()
        self.clock = None
        self.lose_ack = False          # the order EXISTS, the answer is lost
        self.t, self.rows, self.acts_calls, self.acts_error = {}, {}, 0, None
        self.hide = set()              # fields a read omits
        self.foreign = {}

    def submit(self, intent):
        ack = super().submit(intent)
        self.t[ack["order_id"]] = self.clock() + dt.timedelta(milliseconds=200)
        if self.lose_ack:
            raise TimeoutError("no answer")
        return ack

    def _row(self, oid):
        if oid in self.foreign:
            return dict(self.foreign[oid])
        i = self.by_oid[oid]
        wire = D(str(i["price"])) if i["side"] == UP else D(1) - D(str(i["price"]))
        return {"marketSlug": i["market"], "price": {"value": str(wire), "currency": "USD"},
                "outcomeSide": "OUTCOME_SIDE_YES" if i["side"] == UP else "OUTCOME_SIDE_NO",
                "action": "ORDER_ACTION_BUY", "participateDontInitiate": i.get("post_only") is True,
                "insertTime": self.t[oid].isoformat(), "avgPx": {"value": str(wire)}}

    def order(self, oid):
        if oid in self.foreign:
            base = {"id": oid, "state": "ORDER_STATE_NEW", "cumQuantity": "0"}
        else:
            base = super().order(oid)
        got = dict(base, **self._row(oid))
        return {k: v for k, v in got.items() if k not in self.hide}

    def open_orders(self):
        rows = [{"id": oid, "marketSlug": i["market"], "qty": str(i["qty"]),
                 "remainingQuantity": str(D(str(i["qty"])) - D(self.cum[oid]))}
                for oid, i in self.by_oid.items() if oid not in self.full and oid not in self.retired]
        return rows + [{"id": oid, "marketSlug": r["marketSlug"], "qty": str(r["quantity"])}
                       for oid, r in self.foreign.items()]

    def recent_activities(self, slug):
        self.acts_calls += 1
        if self.acts_error is not None:
            raise self.acts_error
        out = []
        for oid, i in self.by_oid.items():
            if D(self.cum[oid]) > 0 and i["market"] == slug:
                maker = i.get("post_only") is True
                out.append({"type": "ACTIVITY_TYPE_TRADE", "trade": {
                    "id": "t-" + oid, "marketSlug": slug, "isAggressor": not maker,
                    "aggressorExecution": {"order": {"id": "theirs" if maker else oid}},
                    "passiveExecution": {"order": {"id": oid if maker else "theirs"}}}})
        return out


@pytest.fixture
def rig(tmp_path):
    r = T.Rig(tmp_path, venue=RealVenue())
    r.venue.clock = lambda: r.now
    return r


def lost(rig, fill=None):
    """One real decision whose order reaches the venue while its answer is lost."""
    rig.venue.lose_ack = True
    rep = rig.step()
    rig.venue.lose_ack = False
    assert T.reasons(rep) == ["SUBMIT_UNCERTAIN"] and rig.sent() == [T.FIRST]
    if fill is not None:
        rig.venue.fill("v1", fill)
    (coid, row), = rig.ex.orders().items()
    assert row["state"] == X.UNCERTAIN and row["venue_order_id"] is None
    return coid


def only(rig):
    (row,) = rig.ex.orders().values()
    return row


def test_default_off_the_gap_stands_and_nothing_new_is_read(rig, armed, monkeypatch):
    """Without the flag: a filled order whose ACK was lost is never booked (the documented gap), the halt
    and the reservation stay, and the activity feed is never asked."""
    for val in (None, "on", "1", "OFF"):
        if val is not None:
            monkeypatch.setenv(ENV, val)
        assert X.uncertain_recover_on() is False
    lost(rig, fill="0.17")
    for _ in range(3):
        rep = rig.tick().step()
        assert rep["placed"] == []
    row = only(rig)
    assert row["state"] == X.UNCERTAIN and D(row["filled_qty"]) == 0
    assert rig.venue.acts_calls == 0 and "recover_note" not in row
    assert rig.ex.halted_reason.startswith("ORDER_UNCERTAIN") and len(rig.venue.sent) == 1


@pytest.mark.parametrize("fill", ["0.17", "0.05", None])
def test_recovered_and_booked_exactly_once_across_polls_and_restart(rig, armed, monkeypatch, fill):
    """Filled, partly filled or resting: the exchange id is found by attributes, the ordinary exact-id read
    books the fill once, the halt lifts, nothing is resent."""
    monkeypatch.setenv(ENV, "ON")
    lost(rig, fill=fill)
    rig.tick().ex.poll()
    row = only(rig)
    want = D(fill or "0")
    assert row["venue_order_id"] == "v1" and row["recovered_by"] == "ATTRIBUTE_MATCH"
    assert row["state"] == (X.FILLED if fill == "0.17" else X.LIVE)
    assert D(row["filled_qty"]) == want and D(row["filled_cost"]) == want * D("0.58")
    assert rig.ex.halted_reason is None
    for _ in range(3):                                   # more polls, a restart, more polls
        rig.tick().ex.poll()
    rig.restart()
    rig.tick().ex.poll()
    row = only(rig)
    assert D(row["filled_qty"]) == want and D(row["filled_cost"]) == want * D("0.58")
    assert D(str(rig.ex.inventory(T.MARKET)[UP]["qty"])) == want
    if fill == "0.05":                                   # the rest fills later: only the difference is added
        rig.venue.fill("v1")
        rig.tick().ex.poll()
        assert D(only(rig)["filled_qty"]) == D("0.17")
        assert D(str(rig.ex.inventory(T.MARKET)[UP]["qty"])) == D("0.17")
    assert len(rig.venue.sent) == 1 and rig.venue.cancelled == []


def test_restart_before_the_first_poll(rig, armed, monkeypatch):
    monkeypatch.setenv(ENV, "ON")
    lost(rig, fill="0.17")
    assert rig.restart().halted_reason.startswith("ORDER_UNCERTAIN")
    rig.tick().ex.poll()
    assert only(rig)["state"] == X.FILLED and D(only(rig)["filled_qty"]) == D("0.17")
    assert rig.ex.halted_reason is None and len(rig.venue.sent) == 1


def test_an_order_that_never_reached_the_venue_stays_uncertain(rig, armed, monkeypatch):
    monkeypatch.setenv(ENV, "ON")
    rig.venue.submit_error = TimeoutError("no answer")
    assert T.reasons(rig.step()) == ["SUBMIT_UNCERTAIN"]
    rig.venue.submit_error = None
    for _ in range(3):
        rep = rig.tick().step()
        assert rep["placed"] == [] and rep["arming_refusal"].startswith("LEDGER_HALTED:")
    row = only(rig)
    assert row["state"] == X.UNCERTAIN and row["venue_order_id"] is None
    assert row["recover_note"] == {"candidates": 0, "matched": 0, "why": "NO_MATCH"}
    assert rig.venue.sent == []                                          # never resent
    assert rig.ex.account_exposure()["own_usd"] == T.FIRST_COST          # reservation basis kept
    assert rig.restart().halted_reason.startswith("ORDER_UNCERTAIN")


def foreign(rig, **over):
    row = {"id": "F1", "marketSlug": T.MARKET, "price": {"value": "0.58"}, "quantity": "0.17",
           "outcomeSide": "OUTCOME_SIDE_YES", "action": "ORDER_ACTION_BUY",
           "participateDontInitiate": True,
           "insertTime": (rig.now + dt.timedelta(milliseconds=300)).isoformat()}
    row.update(over)
    rig.venue.foreign["F1"] = row
    return row


def test_two_orders_with_our_attributes_are_ambiguous(rig, armed, monkeypatch):
    """Ours reached the venue AND an identical order that is not ours rests in the market: no adoption."""
    monkeypatch.setenv(ENV, "ON")
    lost(rig)
    foreign(rig)
    rig.tick().ex.poll()
    row = only(rig)
    assert row["venue_order_id"] is None and row["state"] == X.UNCERTAIN
    assert row["recover_note"] == {"candidates": 2, "matched": 2, "why": "AMBIGUOUS"}
    assert rig.ex.halted_reason.startswith("ORDER_UNCERTAIN") and len(rig.venue.sent) == 1


@pytest.mark.parametrize("over", [
    {"quantity": "0.18"}, {"price": {"value": "0.57"}}, {"outcomeSide": "OUTCOME_SIDE_NO"},
    {"outcomeSide": None}, {"participateDontInitiate": False}, {"participateDontInitiate": None},
    {"marketSlug": "another-market"}, {"action": "ORDER_ACTION_SELL"}, {"insertTime": None},
    {"insertTime": "2026-11-11T12:00:10+00:00"}, {"insertTime": "2026-11-11T12:02:00+00:00"},
    {"insertTime": "2026-11-11T12:00:30"}, {"price": None}, {"quantity": None}])
def test_a_near_miss_that_is_not_ours_is_never_adopted(rig, armed, monkeypatch, over):
    """Ours never reached the venue; one other order differs in a single field (or lacks it)."""
    monkeypatch.setenv(ENV, "ON")
    rig.venue.submit_error = TimeoutError("no answer")
    rig.step()
    rig.venue.submit_error = None
    foreign(rig, **over)
    rig.tick().ex.poll()
    row = only(rig)
    assert row["venue_order_id"] is None and row["state"] == X.UNCERTAIN
    assert row["recover_note"]["matched"] == 0
    assert rig.ex.halted_reason.startswith("ORDER_UNCERTAIN") and rig.venue.sent == []


@pytest.mark.parametrize("fault", ["activities", "order_read", "hidden_time", "no_method"])
def test_an_unreadable_source_fails_closed(rig, armed, monkeypatch, fault):
    monkeypatch.setenv(ENV, "ON")
    lost(rig, fill="0.17")
    if fault == "activities":
        rig.venue.acts_error = ConnectionError("down")
    elif fault == "order_read":
        rig.venue.read_error["v1"] = 10 ** 6
    elif fault == "hidden_time":
        rig.venue.hide = {"insertTime"}
    else:
        monkeypatch.setattr(RealVenue, "recent_activities", None)
    rig.tick().ex.poll()
    row = only(rig)
    assert row["venue_order_id"] is None and row["state"] == X.UNCERTAIN and D(row["filled_qty"]) == 0
    assert row["recover_note"]["why"] in ("ERROR:ConnectionError", "NO_MATCH", "NO_ACTIVITY_READ")
    assert rig.ex.halted_reason.startswith("ORDER_UNCERTAIN") and len(rig.venue.sent) == 1
    if fault in ("activities", "order_read", "hidden_time"):             # the source heals: recovered then
        rig.venue.acts_error, rig.venue.hide = None, set()
        rig.venue.read_error["v1"] = 0
        rig.tick().ex.poll()
        assert only(rig)["state"] == X.FILLED and rig.ex.halted_reason is None


def test_an_id_the_ledger_already_owns_is_never_a_candidate(rig, armed, monkeypatch):
    """A second id-less row with the same attributes blocks adoption for both (TWIN_ROW)."""
    monkeypatch.setenv(ENV, "ON")
    coid = lost(rig, fill="0.17")
    twin = dict(rig.ex._ledger["orders"][coid], client_order_id="twin")
    rig.ex._ledger["orders"]["twin"] = twin
    rig.tick().ex.poll()
    for r in rig.ex.orders().values():
        assert r["venue_order_id"] is None and r["recover_note"]["why"] == "TWIN_ROW"
    assert rig.ex.halted_reason.startswith("ORDER_UNCERTAIN")


def test_residual_risk_an_identical_foreign_order_alone_is_adopted(rig, armed, monkeypatch):
    """KNOWN LIMIT, pinned so it cannot be forgotten: ours never reached the venue and ONE order that is not
    ours matches on every attribute including the insert-time window. Without a client id on the venue it
    is indistinguishable, and it is adopted."""
    monkeypatch.setenv(ENV, "ON")
    rig.venue.submit_error = TimeoutError("no answer")
    rig.step()
    rig.venue.submit_error = None
    foreign(rig)
    rig.tick().ex._locate(next(iter(rig.ex.orders())))
    assert only(rig)["venue_order_id"] == "F1" and only(rig)["recovered_by"] == "ATTRIBUTE_MATCH"
