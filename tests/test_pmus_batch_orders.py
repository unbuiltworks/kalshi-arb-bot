"""Batched order entry / cancellation (PMUS_TWO_SIDED_BATCH,
PMUS_TWO_SIDED_BATCH_CANCEL; default off). Wire shapes follow the venue's
documentation and SDK tests (POST /v1/orders/batched ->
{"createdOrderIds": [...]} in request order, at most 20; batched cancel
answers with an echo). Fake venue only: nothing here is a venue result."""
import json
import time
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from src import pmus_batch_orders as BO
from src import pmus_pilot_pnl as PP
from src import pmus_request_budget as RB
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_four_market import (  # noqa: F401
    A, B, C, E4, MK, STOP, _bounds_ok, _meter, _open, four)
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    eng)
from tests.test_pmus_slot_rotation import _rows


@pytest.fixture(autouse=True)
def _registry_rows_do_not_leak_between_tests():
    """M._REGISTRY_SEEN is process-global (the watchdog document keeps a
    cancelled order listed as "closing" for a grace period): rows left by
    an earlier test module would appear in this module's registry
    assertions (order ids o1.. are reused by every fake venue)."""
    M._REGISTRY_SEEN.clear()
    yield
    M._REGISTRY_SEEN.clear()


class T:
    """Signed transport double: records every request; batch create
    answers one id per child unless told otherwise."""

    def __init__(self, v):
        self.v, self.calls, self.mode, self.n = v, [], "ok", 0
        self.seen_before_send = None
        self.on_send = None

    def request(self, method, path, body=None, **kw):
        self.calls.append((method, path, json.loads(json.dumps(body))))
        if path == BO.CREATE_PATH:
            if self.on_send:
                self.on_send()
            if self.mode == "timeout":
                raise TimeoutError("no answer")
            if self.mode == "deferred":
                raise RB.BudgetDeferred("deferred")
            ids = []
            for b in body["orders"]:
                self.n += 1
                oid = "b%d" % self.n
                no = "NO" in b["outcomeSide"]
                px = D(b["price"]["value"])
                self.v.orders[oid] = {
                    "slug": b["marketSlug"], "side": "NO" if no else "YES",
                    "px": (1 - px) if no else px,
                    "qty": D(str(b["quantity"])), "filled": D(0),
                    "open": True}
                ids.append(oid)
            if self.mode == "swap":
                return {"createdOrderIds": ids[::-1]}
            if self.mode == "unknown":
                return {"createdOrderIds": ids[:-1] + ["zz-not-ours"]}
            if self.mode == "reject_first":
                self.v.orders[ids[0]].update(rejected=True, open=False)
            if self.mode == "read_timeout":
                self.v.orders[ids[-1]]["read_fail"] = True
            if self.mode == "short":
                return {"createdOrderIds": ids[:-1]}
            if self.mode == "dup":
                return {"createdOrderIds": [ids[0]] * len(ids)}
            if self.mode == "garbage":
                return {"ok": True}
            return {"createdOrderIds": ids}
        if path == BO.CANCEL_PATH:
            if self.mode == "cancel_fail":
                raise TimeoutError("no answer")
            for o in body["orders"]:
                if o["orderId"] in self.v.orders and \
                        self.mode != "cancel_ignored":
                    self.v.orders[o["orderId"]]["open"] = False
            return {"canceledOrderIds": [o["orderId"]
                                         for o in body["orders"]]}
        if path == "/v1/orders/open":
            return {"orders": [
                {"id": oid, "marketSlug": o["slug"],
                 "manualOrderIndicator": "MANUAL_ORDER_INDICATOR_AUTOMATIC",
                 "outcomeSide": "OUTCOME_SIDE_" + o["side"],
                 "price": str(o["px"]), "quantity": str(o["qty"])}
                for oid, o in self.v.orders.items() if o["open"]]}
        raise AssertionError("unexpected request %s %s" % (method, path))


class Rejected(Exception):
    pass


def _record(v, oid):
    """The venue's record of one order in the wire shape of the order body
    (marketSlug, outcomeSide, price.value in YES terms, quantity), plus
    the fake's own keys the fixture's status_from reads."""
    o = v.orders[oid]
    if o.get("rejected"):
        raise Rejected(oid)
    if o.get("read_fail"):
        raise TimeoutError("status read timed out")
    no = o["side"] == "NO"
    return dict(o, id=oid, marketSlug=o["slug"],
                outcomeSide="OUTCOME_SIDE_NO" if no else "OUTCOME_SIDE_YES",
                price={"value": str((1 - o["px"]) if no else o["px"]),
                       "currency": "USD"},
                quantity=float(o["qty"]),
                state="ORDER_STATE_NEW" if o["open"] else
                "ORDER_STATE_CANCELED")


@pytest.fixture
def bat(four, monkeypatch):
    e, v = four
    v.t = T(v)
    v.q1 = SimpleNamespace(
        _order_status=lambda t, oid: _record(v, oid),
        RejectedNoFill=Rejected)
    v.status_from = lambda o: {
        "qty": o["filled"], "px": o["px"] if o["filled"] else None,
        "open": o["open"], "state": ""}
    v.cancel_fast = lambda oid, slug: (
        v.orders[oid].update(open=False), v.status(oid))[1]
    monkeypatch.setattr(BO, "ON", True)
    return e, v


def _posts(v, path=BO.CREATE_PATH):
    return [c for c in v.t.calls if c[1] == path]


# ------------------------------------------------------------------ pure
def test_flags_default_off():
    import importlib
    import os
    for k in ("PMUS_TWO_SIDED_BATCH", "PMUS_TWO_SIDED_BATCH_CANCEL"):
        assert os.getenv(k) is None
    m = importlib.reload(BO)
    assert m.ON is False and m.CANCEL_ON is False and m.MAX_CHILDREN == 20


def test_child_body_is_the_proven_single_order_body_and_post_only():
    from src import l5_order_body as OB
    b = BO.child_body("aec-x", "NO", "0.45", "2")
    assert b == OB.build(slug="aec-x", side="NO", price=D("0.45"),
                         qty=D("2"), post_only=True)
    assert b["participateDontInitiate"] is True
    assert b["price"]["value"] == "0.55"          # NO at X = long at 1 - X
    with pytest.raises(BO.BatchRefused):
        BO.check_child(dict(b, participateDontInitiate=False), "aec-x")
    with pytest.raises(BO.BatchRefused):
        BO.check_child(b, "aec-other")
    with pytest.raises(BO.BatchRefused):
        BO.child_body("aec-x", "YES", "0.45", "0")


@pytest.mark.parametrize("resp,n", [
    ({"createdOrderIds": ["a"]}, 2), ({"createdOrderIds": ["a", "a"]}, 2),
    ({"createdOrderIds": ["a", ""]}, 2), ({"createdOrderIds": "a"}, 1),
    ({}, 1), (None, 1), ({"createdOrderIds": ["a", "b", "c"]}, 2)])
def test_anything_but_one_distinct_id_per_child_is_ambiguous(resp, n):
    with pytest.raises(BO.BatchAmbiguous):
        BO.parse_created(resp, n)


def test_ids_are_taken_in_request_order():
    assert BO.parse_created({"createdOrderIds": ["x", "y"]}, 2) == ["x", "y"]


def test_more_than_twenty_children_is_refused_locally():
    class Tr:
        def request(self, *a, **k):
            raise AssertionError("must not be sent")
    bodies = [BO.child_body("aec-x", "YES", "0.40", "1")] * 21
    with pytest.raises(BO.BatchRefused):
        BO.create_many(Tr(), bodies)
    with pytest.raises(BO.BatchRefused):
        BO.cancel_many(Tr(), [("o", "s")] * 21)


def test_a_failed_send_is_ambiguous_and_a_budget_refusal_is_not():
    class Tr:
        def __init__(self, exc):
            self.exc = exc

        def request(self, *a, **k):
            raise self.exc
    body = [BO.child_body("aec-x", "YES", "0.40", "1")]
    with pytest.raises(BO.BatchAmbiguous):
        BO.create_many(Tr(TimeoutError()), body)
    with pytest.raises(BO.BatchRefused):
        BO.create_many(Tr(RB.BudgetDeferred("x")), body)


# ---------------------------------------------------------------- engine
def test_flag_off_places_one_request_per_order_as_before(four, monkeypatch):
    e, v = four
    v.t = T(v)
    monkeypatch.setattr(R, "EDGE_GATE", False)
    e.guard.mids[A] = "0.50"
    v.books[A] = (D("0.46"), D("0.54"))           # both sides pass the edge
    e.b.m(A)
    e.step_market(A)
    assert len(_open(e, A)) == 2 and v.t.calls == []
    assert set(v.orders) == {"o1", "o2"}          # the single-order path


def test_one_step_two_orders_one_request_each_child_tracked(bat, capsys):
    e, v = bat
    e.guard.mids[A] = "0.50"
    v.books[A] = (D("0.46"), D("0.54"))
    e.b.m(A)
    e.step_market(A)
    posts = _posts(v)
    assert len(posts) == 1 and len(posts[0][2]["orders"]) == 2
    for child in posts[0][2]["orders"]:
        assert child["participateDontInitiate"] is True
        assert child["marketSlug"] == A
        assert child["type"] == "ORDER_TYPE_LIMIT"
    mk = e.b.m(A)
    assert set(mk["orders"]) == {"b1", "b2"}       # own id, own record
    assert {o["side"] for o in mk["orders"].values()} == {"YES", "NO"}
    assert all(o["open"] and o["batch"] for o in mk["orders"].values())
    assert e.reserved_orders() == []              # the book holds them
    assert set(e.b.d["own_order_ids"]) >= {"b1", "b2"}
    rows = M.registry_doc(e.b)
    assert {r["venue_order_id"] for r in rows["orders"]} == {"b1", "b2"}
    assert rows["pending_intents"] == []
    kinds = [r["kind"] for r in _rows(capsys)]
    assert kinds.count("ORDER") == 2 and "BATCH_SUBMIT" in kinds
    # each child is then read exactly and can be cancelled by its own id
    v.orders["b1"].update(filled=D("2"), open=False)
    e.step_market(A)
    assert D(str(mk["pos"]["YES"])) + D(str(mk["pos"]["NO"])) == 2
    _bounds_ok(e)


def test_reservations_and_registry_are_visible_before_the_request(bat):
    e, v = bat
    e.guard.mids[A] = "0.50"
    v.books[A] = (D("0.46"), D("0.54"))
    seen = {}

    def on_send():
        seen["res"] = [dict(r) for r in e.reserved_orders(A)]
        seen["reg"] = M.registry_doc(e.b)["pending_intents"]
        seen["saved"] = json.loads(e.b.path.read_text())[
            "acct_reservations"] if hasattr(e.b, "path") else None
    v.t.on_send = on_send
    e.b.m(A)
    e.step_market(A)
    assert len(seen["res"]) == 2 and all(r["batch"] for r in seen["res"])
    assert {(p["market"], p["side"]) for p in seen["reg"]} == \
        {(A, "YES"), (A, "NO")}
    if seen["saved"] is not None:
        assert len(seen["saved"]) == 2            # durable before the send


def test_every_gate_is_applied_per_child_before_batching(bat, monkeypatch,
                                                         capsys):
    e, v = bat
    BO.begin(e)
    e.place(A, "YES", D("0.48"), D("3"), "rn1_open")       # over the clip
    e.b.d["safety_latch"] = {"why": "t", "id": "x"}
    e.place(A, "YES", D("0.48"), D("2"), "rn1_open")       # latch
    e.b.d.pop("safety_latch")
    e.place(A, "YES", D("0.48"), D("2"), "rn1_open")       # passes
    e.place(A, "NO", D("0.55"), D("2"), "rn1_open")        # pair cap
    assert len(e._batch_q) == 1
    assert BO.flush(e, M.log) == 1
    out = capsys.readouterr().out
    assert "size_above_maximum" in out and "safety_latch" in out
    assert "pair_cost_above_cap" in out
    assert len(_posts(v)[0][2]["orders"]) == 1


def test_loss_stop_is_evaluated_over_the_whole_batch(bat, capsys):
    """Children are judged one after another with the earlier ones
    reserved: the batch can never hold more than the stop allows, and what
    was refused is not in the request."""
    e, v = bat
    _meter(e, net="-3.00", resid="0")
    e.b.d["markets"]["aec-cfb-old-old-2026-11-28"] = {
        "pos": {"YES": "2", "NO": "0"}, "cost": {"YES": "3.00", "NO": "0"},
        "orders": {"s": {"side": "YES", "px": "0.5", "qty": "2",
                         "filled": "2", "open": False, "stage": "rn1_open",
                         "placed_at": time.time()}}, "done": True,
        "settle_px": "0"}
    BO.begin(e)
    for s in MK:                                  # 8 x 2 x 0.48 = $7.68
        e.place(s, "YES", D("0.48"), D("2"), "rn1_open")
        worst = PP.book_worst_case(e.b.d["markets"], e.since) - \
            e.own_resting_worst()
        assert worst > -STOP
    n = len(e._batch_q)
    assert 0 < n < len(MK)
    assert "campaign_loss_stop_with_resting" in capsys.readouterr().out
    assert BO.flush(e, M.log) == n
    assert len(_posts(v)[0][2]["orders"]) == n
    worst = PP.book_worst_case(e.b.d["markets"], e.since) - \
        e.own_resting_worst()
    assert worst > -STOP
    _bounds_ok(e)


def test_per_market_and_campaign_caps_hold_inside_one_batch(bat,
                                                            monkeypatch):
    e, v = bat
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("0"))
    monkeypatch.setattr(R, "TOTAL_SPEND_USD", D("3"))
    BO.begin(e)
    for s in MK[:6]:
        e.place(s, "YES", D("0.48"), D("2"), "rn1_open")
    assert BO.flush(e, M.log) == len(e.b.d["own_order_ids"])
    assert e.rn1_campaign_exposure()["spend"] <= D("3")
    assert 0 < len(_posts(v)[0][2]["orders"]) < 6


def test_timeout_fails_closed_nothing_booked_nothing_retried(bat, capsys):
    e, v = bat
    v.t.mode = "timeout"
    e.guard.mids[A] = "0.50"
    v.books[A] = (D("0.46"), D("0.54"))
    e.b.m(A)
    with pytest.raises(BO.BatchAmbiguous):
        e._rn1_step(A, e.b.m(A), v.spec(A), v.bbo(A), D("0.01"))
    mk = e.b.m(A)
    assert not any(o.get("batch") for o in mk["orders"].values())
    res = e.reserved_orders(A)
    assert len(res) == 2 and all(r["state"] == "uncertain" for r in res)
    assert mk["batch_hold_until"] > time.time()
    kinds = [r["kind"] for r in _rows(capsys)]
    assert "BATCH_AMBIGUOUS" in kinds
    # the exposure still counts against every limit
    assert e.own_resting_worst() > 0
    # the read-back ran (GET /v1/orders/open) and nothing was re-sent
    assert [c[1] for c in v.t.calls].count("/v1/orders/open") == 1
    v.t.mode = "ok"
    n = len(_posts(v))
    for _ in range(3):
        e._rn1_step(A, mk, v.spec(A), v.bbo(A), D("0.01"))
    assert len(_posts(v)) == n                    # never a second attempt
    assert "place_refused_batch_hold" in capsys.readouterr().out


def test_ambiguous_ids_children_that_rested_are_adopted_and_cancelled(
        bat, capsys):
    """The venue accepted both children but the answer names only one: no
    id is trusted, both stay reserved, the open orders are read back and
    each resting child is adopted into the book and cancelled by its id."""
    e, v = bat
    v.t.mode = "short"
    e.guard.mids[A] = "0.50"
    v.books[A] = (D("0.46"), D("0.54"))
    mk = e.b.m(A)
    with pytest.raises(BO.BatchAmbiguous):
        e._rn1_step(A, mk, v.spec(A), v.bbo(A), D("0.01"))
    rows = _rows(capsys)
    adopted = [r for r in rows if r["kind"] == "ORPHAN_ADOPTED"]
    assert {r["order_id"] for r in adopted} == {"b1", "b2"}
    assert all(not v.orders[o]["open"] for o in ("b1", "b2"))
    assert set(mk["orders"]) == {"b1", "b2"}
    assert all(not o["open"] for o in mk["orders"].values())
    assert len(e.reserved_orders(A)) == 2         # until venue reconcile
    reg = M.registry_doc(e.b)
    assert len(reg["pending_intents"]) == 2


@pytest.mark.parametrize("mode", ["dup", "garbage"])
def test_unreadable_answers_are_ambiguous(bat, mode):
    e, v = bat
    v.t.mode = mode
    BO.begin(e)
    e.place(A, "YES", D("0.48"), D("2"), "rn1_open")
    e.place(B, "YES", D("0.48"), D("2"), "rn1_open")
    with pytest.raises(BO.BatchAmbiguous):
        BO.flush(e, M.log)
    assert len(e.reserved_orders()) == 2


def test_budget_refusal_releases_the_reservations(bat, capsys):
    e, v = bat
    v.t.mode = "deferred"
    BO.begin(e)
    e.place(A, "YES", D("0.48"), D("2"), "rn1_open")
    assert BO.flush(e, M.log) == 0
    assert e.reserved_orders() == [] and e.own_resting_worst() == 0
    assert "ORDER_NOT_SENT" in capsys.readouterr().out


def test_a_child_at_or_through_the_ask_is_dropped_locally(bat, capsys):
    e, v = bat
    BO.begin(e)
    e.place(A, "YES", D("0.48"), D("2"), "rn1_open")
    e.place(B, "YES", D("0.48"), D("2"), "rn1_open")
    v.books[B] = (D("0.46"), D("0.48"))           # the ask came down
    assert BO.flush(e, M.log) == 1
    assert [c["marketSlug"] for c in _posts(v)[0][2]["orders"]] == [A]
    assert e.reserved_orders() == []
    assert "post_only_stale" in capsys.readouterr().out


def test_completions_are_batched_and_never_refused_by_the_stop(bat):
    e, v = bat
    _meter(e, net="-7.00", resid="0")             # stop: no openings
    mk = e.b.m(A)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.90", "NO": "0"}
    BO.begin(e)
    e.place(A, "NO", D("0.50"), D("2"), "two_sided_complete")
    e.place(B, "YES", D("0.48"), D("2"), "rn1_open")
    assert [c["stage"] for c in e._batch_q] == ["two_sided_complete"]
    assert BO.flush(e, M.log) == 1


def test_placements_outside_a_step_are_not_batched(bat):
    e, v = bat
    e.place(A, "YES", D("0.48"), D("2"), "rn1_open")
    assert _posts(v) == [] and list(v.orders) == ["o1"]


# ---------------------------------------------------------------- cancel
def test_batched_cancel_reads_every_leg_back(bat, monkeypatch):
    e, v = bat
    monkeypatch.setattr(BO, "CANCEL_ON", True)
    e.guard.mids[A] = "0.50"
    v.books[A] = (D("0.46"), D("0.54"))
    mk = e.b.m(A)
    e.step_market(A)
    legs = [(oid, o) for oid, o in mk["orders"].items() if o["open"]]
    assert len(legs) == 2
    v.orders["b2"]["filled"] = D("1")             # a fill races the cancel
    e._cancel_legs(A, legs)
    assert len(_posts(v, BO.CANCEL_PATH)) == 1
    assert _posts(v, BO.CANCEL_PATH)[0][2] == {"orders": [
        {"orderId": "b1", "marketSlug": A},
        {"orderId": "b2", "marketSlug": A}]}
    assert all(not o["open"] for o in mk["orders"].values())
    assert D(str(mk["orders"]["b2"]["filled"])) == 1     # recorded


def test_cancel_echo_is_not_confirmation(bat, monkeypatch):
    e, v = bat
    monkeypatch.setattr(BO, "CANCEL_ON", True)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    e.guard.mids[A] = "0.50"
    v.books[A] = (D("0.46"), D("0.54"))
    mk = e.b.m(A)
    e.step_market(A)
    v.t.mode = "cancel_ignored"                   # echoed, nothing happened
    e._cancel_legs(A, [(oid, o) for oid, o in mk["orders"].items()])
    assert all(o["open"] for o in mk["orders"].values())   # still ours


def test_failed_batched_cancel_falls_back_to_single_cancels(bat,
                                                            monkeypatch):
    e, v = bat
    monkeypatch.setattr(BO, "CANCEL_ON", True)
    e.guard.mids[A] = "0.50"
    v.books[A] = (D("0.46"), D("0.54"))
    mk = e.b.m(A)
    e.step_market(A)
    v.t.mode = "cancel_fail"
    e._cancel_legs(A, [(oid, o) for oid, o in mk["orders"].items()])
    assert all(not o["open"] for o in mk["orders"].values())
    assert all(not v.orders[o]["open"] for o in ("b1", "b2"))


def test_single_leg_cancel_is_unchanged(bat, monkeypatch):
    e, v = bat
    monkeypatch.setattr(BO, "CANCEL_ON", True)
    e.b.m(A)
    e.step_market(A)
    mk = e.b.m(A)
    legs = [(oid, o) for oid, o in mk["orders"].items() if o["open"]]
    assert len(legs) == 1
    e._cancel_legs(A, legs)
    assert _posts(v, BO.CANCEL_PATH) == []


# ---- id order is VERIFIED per child before anything is booked ----------
def _two(bat):
    e, v = bat
    e.guard.mids[A] = "0.50"
    v.books[A] = (D("0.46"), D("0.54"))
    return e, v, e.b.m(A)


def test_record_matches_needs_every_field_and_reads_the_wire_shape():
    body = BO.child_body(A, "NO", D("0.46"), D("2"))
    rec = {"id": "x", "marketSlug": A, "outcomeSide": body["outcomeSide"],
           "price": {"value": body["price"]["value"]}, "quantity": 2}
    assert BO.record_matches(rec, body) is None
    assert BO.record_matches({"order": rec}, body) is None
    assert BO.record_matches(dict(rec, price=body["price"]["value"]),
                             body) is None           # bare-string price
    assert BO.record_matches(None, body) == "unreadable"
    for k, why in (("marketSlug", "no_market"), ("outcomeSide", "no_side"),
                   ("price", "no_price"), ("quantity", "no_quantity")):
        assert BO.record_matches({x: y for x, y in rec.items() if x != k},
                                 body) == why
    assert BO.record_matches(dict(rec, marketSlug=B), body).startswith(
        "market:")
    assert BO.record_matches(dict(rec, outcomeSide="OUTCOME_SIDE_YES"),
                             body).startswith("outcomeSide:")
    assert BO.record_matches(dict(rec, price={"value": "0.46"}),
                             body).startswith("price:")
    assert BO.record_matches(dict(rec, quantity=3), body).startswith(
        "quantity:")


def test_verified_children_are_booked_with_one_exact_read_each(bat, capsys):
    e, v, mk = _two(bat)
    reads = []
    inner = v.q1._order_status
    v.q1._order_status = lambda t, oid: (reads.append(oid), inner(t, oid))[1]
    e._rn1_step(A, mk, v.spec(A), v.bbo(A), D("0.01"))
    assert reads[:2] == ["b1", "b2"]            # before anything is booked
    assert all(o["id_verified"] and o["open"] for o in mk["orders"].values())
    assert e.batch_stats["verified"] == 2 and e.safety_latch() is None
    # the book's side for each id is the venue's side for that id
    for oid, o in mk["orders"].items():
        assert v.orders[oid]["side"] == o["side"]
        assert v.orders[oid]["px"] == D(o["px"])


@pytest.mark.parametrize("mode,why", [
    ("swap", "outcomeSide:"),          # ids returned in another order
    ("unknown", "read_failed:"),       # an id that is not our order
    ("read_timeout", "read_failed:TimeoutError"),
])
def test_unverified_id_order_cancels_latches_and_never_resends(
        bat, capsys, mode, why):
    e, v, mk = _two(bat)
    v.t.mode = mode
    cancels = []
    inner = v.cancel_fast

    def cf(oid, slug):
        cancels.append(oid)
        if oid not in v.orders:
            raise KeyError(oid)
        return inner(oid, slug)
    v.cancel_fast = cf
    with pytest.raises(BO.BatchAmbiguous) as ei:
        e._rn1_step(A, mk, v.spec(A), v.bbo(A), D("0.01"))
    assert "id_order_unverified" in str(ei.value)
    rows = _rows(capsys)
    bad = [r for r in rows if r["kind"] == "BATCH_ID_ORDER_UNVERIFIED"]
    assert len(bad) == 1 and bad[0]["failed"][0]["why"].startswith(why)
    # every id the venue returned got a cancel by id, whatever it matched
    assert len(cancels) >= 2
    # ... and every order that really rests at the venue is closed
    assert all(not o["open"] for o in v.orders.values())
    # nothing was booked from the answer (the sweep adopts by exact read)
    assert not any(o.get("id_verified") for o in mk["orders"].values())
    assert not any(o["open"] for o in mk["orders"].values())
    assert len(e.reserved_orders(A)) == 2
    assert all(r["state"] == "uncertain" for r in e.reserved_orders(A))
    latch = e.safety_latch()
    assert latch and latch["why"] == "BATCH_ID_ORDER_UNVERIFIED"
    assert e.batch_stats["unverified"] == 1
    assert not any(r["kind"] == "ORDER" for r in rows)
    # never re-sent: one create request, and the latch refuses the next
    assert len(_posts(v)) == 1
    v.t.mode = "ok"
    for _ in range(3):
        try:
            e.step_market(A)
        except Exception:                                 # noqa: BLE001
            pass
    assert len(_posts(v)) == 1


def test_a_child_the_exchange_rejected_is_verified_rejected_not_open(
        bat, capsys):
    e, v, mk = _two(bat)
    v.t.mode = "reject_first"
    e._rn1_step(A, mk, v.spec(A), v.bbo(A), D("0.01"))
    assert mk["orders"]["b1"]["open"] is False
    assert mk["orders"]["b1"]["rejected"] is True
    assert mk["orders"]["b2"]["open"] is True
    assert mk["orders"]["b2"]["id_verified"] is True
    assert e.safety_latch() is None and e.reserved_orders(A) == []
    assert D(str(mk["pos"]["YES"])) + D(str(mk["pos"]["NO"])) == 0
    assert len(_posts(v)) == 1
    _bounds_ok(e)


def test_a_missing_id_is_ambiguous_before_any_read(bat, capsys):
    e, v, mk = _two(bat)
    v.t.mode = "short"
    reads = []
    inner = v.q1._order_status
    v.q1._order_status = lambda t, oid: (reads.append(oid), inner(t, oid))[1]
    with pytest.raises(BO.BatchAmbiguous):
        e._rn1_step(A, mk, v.spec(A), v.bbo(A), D("0.01"))
    assert not any(o.get("id_verified") for o in mk["orders"].values())
    assert all(not o["open"] for o in v.orders.values())
    assert len(e.reserved_orders(A)) == 2 and len(_posts(v)) == 1
