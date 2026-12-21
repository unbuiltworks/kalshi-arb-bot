"""Lost-ACK DIAGNOSTIC (L5_BTC5M_UNCERTAIN_RECOVER, default OFF). Simulated venue only.

DIAGNOSTIC ONLY (owner review of 8a3994e32): attributes are not ownership. Whatever the comparison finds,
no venue id is recorded, no fill is booked, nothing is cancelled or resent, and the halt and reservation stay.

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
        return rows + [{"id": oid, "marketSlug": r["marketSlug"], "qty": str(r.get("quantity"))}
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


def foreign(rig, oid="F1", **over):
    row = {"id": oid, "marketSlug": T.MARKET, "price": {"value": "0.58"}, "quantity": "0.17",
           "outcomeSide": "OUTCOME_SIDE_YES", "action": "ORDER_ACTION_BUY",
           "participateDontInitiate": True,
           "insertTime": (rig.now + dt.timedelta(milliseconds=300)).isoformat()}
    row.update(over)
    rig.venue.foreign[oid] = {k: v for k, v in row.items() if v is not None}
    return row


def held(rig, sent, why=None, **note):
    """THE SAFETY ASSERTION, through poll, step, restart and cleanup: no adopted id, no booked fill, no
    cancel of anything, no resend, reservation basis and halt retained."""
    def check():
        row = only(rig)
        assert row["state"] == X.UNCERTAIN and row["venue_order_id"] is None
        assert "recovered_by" not in row and row.get("recover_note", {}).get("adopted") is not True
        assert D(row["filled_qty"]) == 0 and D(row["filled_cost"]) == 0
        assert D(str(rig.ex.inventory(T.MARKET)[UP]["qty"])) == 0
        assert rig.ex.halted_reason.startswith("ORDER_UNCERTAIN")
        assert rig.ex.account_exposure()["own_usd"] == T.FIRST_COST
        assert len(rig.venue.sent) == sent and rig.venue.cancelled == []
        assert not any(rig.ex.owns_venue_order_id(v) for v in list(rig.venue.by_oid) + list(rig.venue.foreign))
    rig.tick().ex.poll()
    check()
    if why is not None:
        got = only(rig)["recover_note"]
        assert got["why"] == why and got["adopted"] is False, got
        for k, v in note.items():
            assert got[k] == v, got
    for _ in range(2):
        rep = rig.tick().step()
        assert rep["placed"] == [] and rep["cancelled"] == []
        check()
    rig.restart()
    rig.tick().ex.poll()
    check()
    rig.ex.stop(reason="TEST_CLEANUP", now=rig.now)        # cleanup: cancels every order it can address
    check()
    rig.ex.end_of_window(T.MARKET)
    check()


def never_sent(rig):
    rig.venue.submit_error = TimeoutError("no answer")
    assert T.reasons(rig.step()) == ["SUBMIT_UNCERTAIN"]
    rig.venue.submit_error = None


def test_default_off_nothing_new_is_read(rig, armed, monkeypatch):
    for val in (None, "on", "1", "OFF"):
        if val is not None:
            monkeypatch.setenv(ENV, val)
        assert X.uncertain_recover_on() is False
    lost(rig, fill="0.17")
    held(rig, 1)
    assert rig.venue.acts_calls == 0 and "recover_note" not in only(rig)


def test_the_collision_is_never_adopted_booked_or_cancelled(rig, armed, monkeypatch):
    """Was the pinned 'known limit' of 8a3994e32, now a safety assertion. Ours never reached the venue; ONE
    order that is not ours (another strategy's, or hand-placed) equals it on every attribute. It is reported
    as a unique attribute match and nothing else happens to it."""
    monkeypatch.setenv(ENV, "ON")
    never_sent(rig)
    foreign(rig)
    held(rig, 0, "UNIQUE_ATTRIBUTE_MATCH_NOT_PROOF", candidates=1, matched=1, incomplete=0)


@pytest.mark.parametrize("fill", ["0.17", "0.05", None])
def test_our_own_lost_order_is_reported_not_adopted(rig, armed, monkeypatch, fill):
    """Even when the unique match really is ours (filled, partly filled or resting), it stays a note: the
    row needs a resolution with independent proof of ownership."""
    monkeypatch.setenv(ENV, "ON")
    lost(rig, fill=fill)
    held(rig, 1, "UNIQUE_ATTRIBUTE_MATCH_NOT_PROOF", candidates=1, matched=1)


def test_one_complete_match_and_a_second_incomplete_candidate(rig, armed, monkeypatch):
    """Ours is at the venue and matches completely; a second unowned order in the market cannot be read
    fully (no insert time), so it can be neither matched nor ruled out."""
    monkeypatch.setenv(ENV, "ON")
    lost(rig, fill="0.17")
    foreign(rig, "F2", insertTime=None)
    held(rig, 1, "INCOMPLETE", candidates=2, matched=1, incomplete=1)


def test_two_complete_matches_are_ambiguous(rig, armed, monkeypatch):
    monkeypatch.setenv(ENV, "ON")
    lost(rig)
    foreign(rig)
    held(rig, 1, "AMBIGUOUS", candidates=2, matched=2)


def test_an_order_that_never_reached_the_venue(rig, armed, monkeypatch):
    monkeypatch.setenv(ENV, "ON")
    never_sent(rig)
    held(rig, 0, "NO_MATCH", candidates=0, matched=0)


@pytest.mark.parametrize("over,why", [
    ({"quantity": "0.18"}, "NO_MATCH"), ({"price": {"value": "0.57"}}, "NO_MATCH"),
    ({"outcomeSide": "OUTCOME_SIDE_NO"}, "NO_MATCH"), ({"participateDontInitiate": False}, "NO_MATCH"),
    ({"marketSlug": "another-market"}, "NO_MATCH"), ({"action": "ORDER_ACTION_SELL"}, "NO_MATCH"),
    ({"insertTime": "2026-11-11T12:00:10+00:00"}, "NO_MATCH"),
    ({"insertTime": "2026-11-11T12:02:00+00:00"}, "NO_MATCH"),
    ({"outcomeSide": None}, "INCOMPLETE"), ({"participateDontInitiate": None}, "INCOMPLETE"),
    ({"insertTime": None}, "INCOMPLETE"), ({"insertTime": "2026-11-11T12:00:30"}, "INCOMPLETE"),
    ({"price": None}, "INCOMPLETE"), ({"quantity": None}, "INCOMPLETE")])
def test_near_misses_and_unreadable_fields(rig, armed, monkeypatch, over, why):
    monkeypatch.setenv(ENV, "ON")
    never_sent(rig)
    foreign(rig, **over)
    held(rig, 0, "NO_MATCH" if over.get("marketSlug") else why)


def test_the_venue_intent_field_is_read(rig, armed, monkeypatch):
    """Order rows observed in production name the side as `intent` (ORDER_INTENT_BUY_LONG / _SHORT)."""
    monkeypatch.setenv(ENV, "ON")
    never_sent(rig)
    foreign(rig, outcomeSide=None, intent="ORDER_INTENT_BUY_SHORT")
    held(rig, 0, "NO_MATCH")
    rig.venue.foreign["F1"]["intent"] = "ORDER_INTENT_BUY_LONG"
    rig.tick().ex.poll()
    assert only(rig)["recover_note"]["why"] == "UNIQUE_ATTRIBUTE_MATCH_NOT_PROOF"
    assert only(rig)["venue_order_id"] is None


@pytest.mark.parametrize("fault", ["activities", "order_read", "no_method"])
def test_an_unreadable_source(rig, armed, monkeypatch, fault):
    monkeypatch.setenv(ENV, "ON")
    lost(rig, fill="0.17")
    if fault == "activities":
        rig.venue.acts_error = ConnectionError("down")
    elif fault == "order_read":
        rig.venue.read_error["v1"] = 10 ** 6
    else:
        monkeypatch.setattr(RealVenue, "recent_activities", None)
    held(rig, 1, "NO_ACTIVITY_READ" if fault == "no_method" else "ERROR:ConnectionError")


def test_the_diagnostic_never_writes_an_id(monkeypatch):
    """Structural: the only writes in `_recover_uncertain` are the note."""
    import inspect
    import re
    src = inspect.getsource(X.Btc5mExecutor._recover_uncertain)
    assert re.findall(r'row\[("[a-z_]+")\]\s*=', src) == ['"recover_note"']
    assert "submit" not in src.replace("Never submits", "") and "cancel(" not in src and "_read(" not in src
    assert "recovered_by" not in inspect.getsource(X)
