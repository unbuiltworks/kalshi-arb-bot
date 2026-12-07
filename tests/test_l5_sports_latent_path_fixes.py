"""Four latent order-path defects (read-only review, 2026-12-07). Each fix
tightens only; the sports RN1 maker paths are unchanged.

D1  PMUS_SUBMIT_SPEC_CHECK judged a crypto-lane order on Venue._spec (never
    written for a crypto market), so it made a gateway read on the engine
    loop. It is now judged on the crypto feed's own spec cache; no fetch.
D2  A crypto completion counted same-side resting orders but not
    reservations: after a send with no definite answer a second completion
    could over-complete.
D3  A lead-side SELL exit and a lag-side BUY completion were bounded
    separately (and reservations carried no action), so together they
    could flip or over-reduce the inventory. A SELL with no definite
    answer blocks every further SELL in its market until the venue's
    orders and positions reconcile it (owner 2026-12-07).
D4  With PMUS_TWO_SIDED_RN1 off, `two_sided_open*` / `two_sided_extend`
    could be placed with no independent fair at all. The requirement is
    unconditional: no flag disables it (owner 2026-12-07).

Real engine, fake venue. Nothing here reaches a venue."""
import time
from decimal import Decimal as D

import pytest

from src import pmus_crypto_rewards as CR
from src import pmus_rn1_replica as RN1
from src import pmus_sports_two_sided as M
from tests.test_pmus_crypto_rewards import (  # noqa: F401
    ETH, fresh_meter, lane, select, wire)
from tests.test_pmus_sports_two_sided import FakeVenue

SPORT = "aec-nba-latent-fix-2026-12-07"
C = "two_sided_complete"
X = "edge_taker_exit"


@pytest.fixture(autouse=True)
def _clean():
    yield
    M._REGISTRY_SEEN.clear()


@pytest.fixture
def logs(monkeypatch):
    out = []
    monkeypatch.setattr(M, "log", lambda kind, **kw: out.append((kind, kw)))
    return out


def ev(logs, name):
    return [kw for k, kw in logs if k == name]


# ======================================================================
# D1: submit-spec check for crypto-lane orders
# ======================================================================
def _no_loop_spec(v):
    """Any Venue.spec() from now on is a gateway read on the engine loop.
    (The feed captured the venue's reader when it was wired.)"""
    calls = []

    def spec(slug):
        calls.append(slug)
        raise AssertionError("Venue.spec on the engine loop: " + slug)
    v.spec = spec
    return calls


def test_d1_crypto_orders_never_call_venue_spec(lane, monkeypatch, logs):
    e, v = lane
    monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", True)
    calls = _no_loop_spec(v)
    assert select(e, v)
    e.step_market(ETH)
    live = v.live(ETH)
    assert sorted(o["side"] for o in live.values()) == ["NO", "YES"]
    assert calls == []
    assert not ev(logs, "place_refused_submit_spec")
    # judged, not skipped: the feed's spec and its age
    why, age = e.submit_spec_block(ETH, D("0.47"), D("100"), "crypto_open")
    assert why is None and age is not None and age < 5
    assert e.submit_spec_block(ETH, D("0.475"), D("100"),
                               "crypto_open")[0].startswith("price_off_tick")
    assert calls == []


def test_d1_stale_cached_spec_refuses_without_a_read(lane, monkeypatch,
                                                    logs):
    e, v = lane
    monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", True)
    select(e, v)
    e.feed_sync()
    calls = _no_loop_spec(v)
    at, sp = e._cfeed._spec[ETH]
    # older than the submit bound, still inside the lane's own (300 s)
    e._cfeed._spec[ETH] = (at - M.SUBMIT_SPEC_MAX_AGE_S - 1.0, sp)
    assert e._cfeed.fresh(ETH) is None
    n = len(v.orders)
    e.place(ETH, "YES", D("0.47"), D("100"), "crypto_open")
    assert len(v.orders) == n and e.reserved_orders() == []
    ref = ev(logs, "place_refused_submit_spec")
    assert [(k["slug"], k["stage"]) for k in ref] == [(ETH, "crypto_open")]
    assert ref[0]["reason"].startswith("spec_stale")
    assert calls == []


@pytest.mark.parametrize("held", ["missing", "closed", "unreadable"])
def test_d1_missing_cached_spec_refuses_without_a_read(lane, monkeypatch,
                                                      held):
    e, v = lane
    monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", True)
    select(e, v)
    e.feed_sync()
    calls = _no_loop_spec(v)
    if held == "missing":
        e._cfeed._spec.pop(ETH)
    elif held == "closed":
        e._cfeed._spec[ETH] = (e._cfeed._spec[ETH][0], None)
    else:
        monkeypatch.setattr(e._cfeed, "spec", lambda s: 1 / 0)
    for stage in CR.STAGES:
        why, _age = e.submit_spec_block(ETH, D("0.47"), D("100"), stage)
        assert why and (why == "spec_unknown" or
                        why.startswith("crypto_feed_unreadable")), why
    assert calls == []


def test_d1_the_bound_is_the_tighter_of_the_two(lane, monkeypatch):
    e, v = lane
    monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", True)
    select(e, v)
    e.feed_sync()
    _no_loop_spec(v)
    at, sp = e._cfeed._spec[ETH]
    monkeypatch.setattr(CR, "SPEC_MAX_AGE_S", 10.0)
    e._cfeed._spec[ETH] = (at - 11.0, sp)
    assert e.submit_spec_block(ETH, D("0.47"), D("100"),
                               "crypto_open")[0].startswith("spec_stale")
    monkeypatch.setattr(CR, "SPEC_MAX_AGE_S", 300.0)
    assert e.submit_spec_block(ETH, D("0.47"), D("100"),
                               "crypto_open")[0] is None


def test_d1_sports_orders_keep_the_venue_path(tmp_path, monkeypatch):
    """Unchanged for every non-crypto order: the Venue's held spec, and
    Venue.spec() once when that is missing."""
    v = FakeVenue()
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    reads = []
    sp = {"tick": D("0.01"), "min_qty": D("1")}

    def spec(slug):
        reads.append(slug)
        v._spec[slug] = (M.time.monotonic(), sp)
        return sp
    v._spec, v.spec = {}, spec
    for stage in ("rn1_open", "two_sided_complete", None):
        v._spec.clear()
        del reads[:]
        assert e.submit_spec_block(SPORT, D("0.47"), D("2"), stage)[0] \
            is None
        assert reads == [SPORT]
        assert e.submit_spec_block(SPORT, D("0.47"), D("2"), stage)[0] \
            is None
        assert reads == [SPORT]                 # held and fresh: no read
    # a crypto stage on a sports market is not a crypto-lane order
    v._spec.clear()
    del reads[:]
    e.submit_spec_block(SPORT, D("0.47"), D("2"), "crypto_open")
    assert reads == [SPORT]


# ======================================================================
# D2: crypto completion counts reservations
# ======================================================================
def _lone_yes(e, v, qty="100"):
    select(e, v)
    e.feed_sync()
    mk = e.b.m(ETH)
    mk["pos"] = {"YES": qty, "NO": "0"}
    mk["cost"] = {"YES": str(D(qty) * D("0.47")), "NO": "0"}
    return mk


def _timeout_once(v, monkeypatch):
    real = v.place
    box = {"n": 0}

    def place(*a, **k):
        box["n"] += 1
        if box["n"] == 1:
            raise TimeoutError("no answer")
        return real(*a, **k)
    monkeypatch.setattr(v, "place", place)
    return box


def test_d2_second_completion_after_a_timed_out_send_is_refused(
        lane, monkeypatch, logs, tmp_path):
    e, v = lane
    _lone_yes(e, v)
    _timeout_once(v, monkeypatch)
    n = len(v.orders)
    with pytest.raises(TimeoutError):
        e.place(ETH, "NO", D("0.49"), D("100"), "crypto_complete")
    held = e.reserved_orders(ETH)
    assert [(r["side"], r["qty"], r["state"], r["action"]) for r in held] \
        == [("NO", "100", "uncertain", "BUY")]
    # the first may be resting at the venue: no second one on top of it
    for q in ("100", "1"):
        e.place(ETH, "NO", D("0.49"), D(q), "crypto_complete")
    assert len(v.orders) == n
    assert e.crypto_place_block(ETH, "NO", D("0.49"), D("100"),
                                "crypto_complete", True) == \
        "completion_would_not_reduce"
    assert [k["reason"] for k in ev(logs, "place_refused_crypto")] == [
        "completion_would_not_reduce"] * 2
    # the same after a restart (the reservation is restored)
    e.b.save()
    e2 = wire(M.Engine(v, M.Book(tmp_path / "s.json")), v)
    fresh_meter(e2)
    e2.feed_sync()
    assert e2.reserved_orders(ETH)[0]["restored"]
    assert e2.crypto_place_block(ETH, "NO", D("0.49"), D("100"),
                                 "crypto_complete", True) == \
        "completion_would_not_reduce"
    e2.place(ETH, "NO", D("0.49"), D("100"), "crypto_complete")
    assert len(v.orders) == n


def test_d2_only_the_remainder_after_the_reservation_is_allowed(
        lane, monkeypatch):
    e, v = lane
    _lone_yes(e, v)
    _timeout_once(v, monkeypatch)
    with pytest.raises(TimeoutError):
        e.place(ETH, "NO", D("0.49"), D("60"), "crypto_complete")
    n = len(v.orders)
    e.place(ETH, "NO", D("0.49"), D("41"), "crypto_complete")
    assert len(v.orders) == n                    # 60 + 41 > 100
    e.place(ETH, "NO", D("0.49"), D("40"), "crypto_complete")
    new = list(v.orders.values())[n:]
    assert [(o["side"], o["qty"]) for o in new] == [("NO", D("40"))]
    e.place(ETH, "NO", D("0.49"), D("1"), "crypto_complete")
    assert len(v.orders) == n + 1                # 60 held + 40 resting


def test_d2_no_reservation_no_change(lane):
    e, v = lane
    _lone_yes(e, v)
    n = len(v.orders)
    e.place(ETH, "NO", D("0.49"), D("100"), "crypto_complete")
    assert [(o["side"], o["qty"]) for o in list(v.orders.values())[n:]] \
        == [("NO", D("100"))]
    assert e.reserved_orders() == []


def test_d2_unreadable_reservation_refuses(lane):
    e, v = lane
    _lone_yes(e, v)
    e._reservations()["res-x"] = {"slug": ETH, "side": "NO", "px": "0.49",
                                  "qty": "?", "stage": "crypto_complete",
                                  "state": "uncertain"}
    assert e.crypto_place_block(
        ETH, "NO", D("0.49"), D("1"), "crypto_complete",
        True).startswith("completion_reservation_unreadable")


# ======================================================================
# D3: SELL exits and BUY completions judged jointly
# ======================================================================
class SV(FakeVenue):
    """FakeVenue whose place() takes the SELL action."""

    def place(self, slug, side, px, qty, stage, post_only=True,
              action="BUY"):
        oid = super().place(slug, side, px, qty, stage, post_only)
        self.orders[oid]["action"] = action
        self.orders[oid]["stage"] = stage
        return oid


@pytest.fixture
def joint(tmp_path, monkeypatch, logs):
    """RN1 mode with the edge taker's exit authorized: the only path that
    sells. YES 10 held (the lead), NO 4."""
    monkeypatch.setattr(RN1, "ON", True)
    monkeypatch.setattr(M, "EDGE_TAKER", True)
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    monkeypatch.setattr(M, "submission_locked", lambda *a, **k: False)
    v = SV()
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    monkeypatch.setattr(e, "order_clip", lambda slug, stage: D("100"))
    mk = e.b.m(SPORT)
    mk["pos"] = {"YES": "10", "NO": "4"}
    mk["cost"] = {"YES": "4.0", "NO": "1.6"}
    return e, v, logs


def gate_sell(e, q, side="YES"):
    return e.final_gate(SPORT, side, D("0.40"), D(str(q)), X,
                        post_only=False, action="SELL")


def sell(e, q, side="YES"):
    e.place(SPORT, side, D("0.40"), D(str(q)), X, post_only=False,
            action="SELL")


def complete(e, q, side="NO"):
    e.place(SPORT, side, D("0.40"), D(str(q)), C)


def sent(v, n0=0):
    return [(o["side"], o.get("action"), D(str(o["qty"])))
            for o in list(v.orders.values())[n0:]]


def test_d3_baseline_bounds_unchanged_without_the_other_side(joint):
    e, v, _ = joint
    assert gate_sell(e, 10) is None                 # all that is held
    assert gate_sell(e, "10.01").startswith("sell_above_held")
    assert e.completion_room(SPORT, "NO") == D(6)
    sell(e, 3)
    assert sent(v) == [("YES", "SELL", D(3))]
    assert gate_sell(e, 7) is None
    assert gate_sell(e, 8) == "sell_above_held:8+3>10"


def test_d3_completion_resting_then_sell(joint):
    e, v, logs = joint
    complete(e, 6)                                  # NO 6 rests
    assert sent(v) == [("NO", "BUY", D(6))]
    assert gate_sell(e, 4) is None                  # 4 + 6 = 10 held
    assert gate_sell(e, 5).startswith("sell_above_held:5+0+completing:6>10")
    sell(e, 5)
    assert len(v.orders) == 1
    assert ev(logs, "place_refused_final_gate")[-1]["reason"].startswith(
        "sell_above_held")
    sell(e, 4)
    assert sent(v, 1) == [("YES", "SELL", D(4))]
    assert gate_sell(e, 1).startswith("sell_above_held")


def test_d3_sell_resting_then_completion_is_clamped(joint):
    e, v, logs = joint
    sell(e, 3)                                      # YES 3 being sold
    assert e.completion_room(SPORT, "NO") == D(3)   # 10 - 3 - 4
    complete(e, 6)
    assert sent(v, 1) == [("NO", "BUY", D(3))]
    assert ev(logs, "completion_clamped")[-1]["to"] == "3"
    complete(e, 1)
    assert len(v.orders) == 2                       # no room left
    assert ev(logs, "place_refused_completion_oversized")
    # both fill in full: YES 7, NO 7 -- never flipped
    assert D(10) - 3 >= D(4) + 3


def test_d3_partial_fills_on_both_sides(joint):
    e, v, _ = joint
    complete(e, 6)
    sell(e, 4)
    mk = e.b.m(SPORT)
    by = {o["side"]: o for o in mk["orders"].values()}
    # the completion filled 2 (NO 6 held, 4 still resting); the sell 1
    by["NO"]["filled"] = "2"
    by["YES"]["filled"] = "1"
    mk["pos"] = {"YES": "9", "NO": "6"}
    # sell: 9 held - 3 selling - 4 completing = 2 free
    assert gate_sell(e, 2) is None
    assert gate_sell(e, "2.01").startswith("sell_above_held")
    # completion: 9 - 6 - 4 resting - 3 selling < 0
    assert e.completion_room(SPORT, "NO") == D(-4)
    n = len(v.orders)
    complete(e, 1)
    assert len(v.orders) == n
    # the sell's remainder is pulled: its 3 are completable again? no --
    # the resting completion already covers 4 of the 3 unpaired
    by["YES"]["open"] = False
    assert e.completion_room(SPORT, "NO") == D(-1)
    # the completion's remainder is pulled as well
    by["NO"]["open"] = False
    assert e.completion_room(SPORT, "NO") == D(3)
    assert gate_sell(e, 9) is None


def test_d3_uncertain_completion_counts_against_the_sell(joint,
                                                        monkeypatch):
    e, v, _ = joint
    _timeout_once(v, monkeypatch)
    with pytest.raises(TimeoutError):
        complete(e, 6)
    r = e.reserved_orders(SPORT)
    assert [(x["side"], x["action"], x["state"]) for x in r] == [
        ("NO", "BUY", "uncertain")]
    assert gate_sell(e, 4) is None
    assert gate_sell(e, 5).startswith("sell_above_held:5+0+completing:6>10")
    sell(e, 5)
    assert v.orders == {}
    # an opening bid reserved on the other side is not a completion
    e.release_reservation(next(iter(e._reservations())))
    e.reserve_order(SPORT, "NO", "0.40", "6", "rn1_open")
    assert gate_sell(e, 10) is None


def test_d3_uncertain_sell_counts_against_the_completion(joint,
                                                        monkeypatch):
    e, v, logs = joint
    _timeout_once(v, monkeypatch)
    with pytest.raises(TimeoutError):
        sell(e, 5)
    r = e.reserved_orders(SPORT)
    assert [(x["side"], x["action"], x["state"]) for x in r] == [
        ("YES", "SELL", "uncertain")]
    assert e.completion_room(SPORT, "NO") == D(1)   # 10 - 5 - 4
    complete(e, 6)
    assert sent(v) == [("NO", "BUY", D(1))]
    complete(e, 1)
    assert len(v.orders) == 1


def test_d3_restored_sell_reservation_counts_against_a_new_sell(
        joint, tmp_path, monkeypatch):
    """A SELL in flight when the process died: nothing is known about it,
    so it is as good as resting until it reconciles."""
    e, v, _ = joint
    e.reserve_order(SPORT, "YES", "0.40", "6", X, action="SELL")
    assert gate_sell(e, 4) is None                  # in flight: counted
    assert gate_sell(e, 5) == "sell_above_held:5+6>10"
    e.b.save()
    e2 = M.Engine(v, M.Book(tmp_path / "s.json"))
    monkeypatch.setattr(e2, "order_clip", lambda slug, stage: D("100"))
    r = e2.reserved_orders(SPORT)[0]
    assert r["restored"] and r["action"] == "SELL"
    # restored = uncertain: no further SELL of any size until reconciled
    assert gate_sell(e2, 4) == "sell_unreconciled_submission:YES:6"
    assert gate_sell(e2, 5) == "sell_unreconciled_submission:YES:6"
    assert e2.completion_room(SPORT, "NO") == D(0)  # 10 - 6 - 4


def test_d3_legacy_reservation_without_action_counts_on_both_sides(
        joint, tmp_path, monkeypatch):
    """Persisted before reservations carried `action`: unknown, so it is
    both a possible SELL and a possible BUY of its side."""
    e, v, _ = joint
    for side in ("YES", "NO"):
        e._reservations().clear()
        e._reservations()["res-old"] = {
            "slug": SPORT, "side": side, "px": "0.40", "qty": "2",
            "stage": "rn1_open", "state": "in_flight", "at": time.time(),
            "mono": time.monotonic()}
        e.b.save()
        e2 = M.Engine(v, M.Book(tmp_path / "s.json"))
        monkeypatch.setattr(e2, "order_clip", lambda slug, stage: D("100"))
        r = e2.reserved_orders(SPORT)[0]
        assert "action" not in r and r["restored"]
        assert M.Engine._res_action(r) is None
        # restored = uncertain, and it may be a SELL: no further SELL in
        # this market until it reconciles
        assert gate_sell(e2, 8) == "sell_unreconciled_submission:%s:2" % side
        # the same record while still in flight (this process's own,
        # definite answer pending): counted, not a block -- against the
        # SELL of YES a YES one as a sell, a NO one as a completion, 2
        # either way
        r["state"] = "in_flight"
        assert gate_sell(e2, 8) is None
        assert gate_sell(e2, "8.01").startswith("sell_above_held")
        # against the completion on NO: a NO one as a same-side bid, a
        # YES one as a lead-side sell -- 2 either way
        assert e2.completion_room(SPORT, "NO") == D(4)
        # and on the other side as before
        assert e2.completion_room(SPORT, "YES") == D(-8)


def _uncertain_sell(e, v, monkeypatch, q=5):
    _timeout_once(v, monkeypatch)
    with pytest.raises(TimeoutError):
        sell(e, q)
    r = e.reserved_orders(SPORT)
    assert [(x["side"], x["action"], x["state"]) for x in r] == [
        ("YES", "SELL", "uncertain")]
    return r[0]


def _reconcile(e, monkeypatch, net, open_orders=()):
    """One reconciliation pass over an account read newer than the send
    by more than the hold: the venue's open orders and its |position|."""
    monkeypatch.setattr(e, "_venue_net_complete", lambda slug: net)
    return e.release_reconciled_reservations(
        time.monotonic() + M.RESERVATION_HOLD_S + 1,
        {"open_orders": list(open_orders)})


def test_d3_uncertain_sell_blocks_every_further_sell(joint, monkeypatch):
    """Owner 2026-12-07: "An uncertain submission must be reconciled
    before another potentially duplicative order is authorized"."""
    e, v, logs = joint
    _uncertain_sell(e, v, monkeypatch)
    for q in ("0.01", 1, 5, 10):                    # any size, even one
        assert gate_sell(e, q) == \
            "sell_unreconciled_submission:YES:5"    # that would "fit"
    assert gate_sell(e, 1, side="NO") == \
        "sell_unreconciled_submission:YES:5"        # either side
    for _ in range(3):
        sell(e, 5)
    assert v.orders == {}
    ref = ev(logs, "place_refused_final_gate")
    assert len(ref) == 3 and {k["reason"] for k in ref} == {
        "sell_unreconciled_submission:YES:5"}
    # another market is not touched by it
    other = e.b.m(SPORT + "-b")
    other["pos"] = {"YES": "3", "NO": "0"}
    assert e.final_gate(SPORT + "-b", "YES", D("0.40"), D("3"), X,
                        post_only=False, action="SELL") is None


def test_d3_uncertain_sell_is_never_released_by_time(joint, monkeypatch,
                                                    tmp_path):
    """Reconciliation that never answers: no account read, an incomplete
    positions walk, an error -- the SELL stays blocked, through any wait
    and a restart."""
    e, v, _ = joint
    r = _uncertain_sell(e, v, monkeypatch)
    late = time.monotonic() + 10 ** 6
    assert e.release_reconciled_reservations(None, {"open_orders": []}) == 0
    assert e.release_reconciled_reservations(late, None) == 0
    monkeypatch.setattr(e, "_venue_net_complete", lambda slug: None)
    assert e.release_reconciled_reservations(late, {"open_orders": []}) == 0
    assert r["held_why"] == "venue_positions_not_complete"
    monkeypatch.setattr(e, "_venue_net_complete", lambda slug: 1 / 0)
    assert e.release_reconciled_reservations(late, {"open_orders": []}) == 0
    r["mono"] = time.monotonic() - 10 ** 6          # a very old send
    assert gate_sell(e, 1) == "sell_unreconciled_submission:YES:5"
    e.b.save()
    e2 = M.Engine(v, M.Book(tmp_path / "s.json"))
    monkeypatch.setattr(e2, "order_clip", lambda slug, stage: D("100"))
    assert gate_sell(e2, 1) == "sell_unreconciled_submission:YES:5"
    sell(e2, 5)
    assert v.orders == {}


def test_d3_reconciled_not_present_allows_the_retry(joint, monkeypatch):
    """The venue shows no order of ours and a position equal to the
    book's: the SELL was rejected / never arrived. The retry goes."""
    e, v, _ = joint
    _uncertain_sell(e, v, monkeypatch)
    # an account read no newer than the send proves nothing
    monkeypatch.setattr(e, "_venue_net_complete", lambda slug: D(6))
    assert e.release_reconciled_reservations(
        time.monotonic(), {"open_orders": []}) == 0
    assert gate_sell(e, 5).startswith("sell_unreconciled_submission")
    assert _reconcile(e, monkeypatch, D(6)) == 1    # |10 - 4| at the venue
    assert e.reserved_orders(SPORT) == []
    assert gate_sell(e, 5) is None
    sell(e, 5)
    assert sent(v) == [("YES", "SELL", D(5))]
    assert gate_sell(e, 5) is None                  # 5 + 5 resting <= 10
    assert gate_sell(e, 6) == "sell_above_held:6+5>10"


def test_d3_reconciled_filled_is_not_duplicated(joint, monkeypatch):
    """The unanswered SELL filled: the venue's position (10 - 5 - 4 = 1)
    differs from the book's (6). The reservation stays; no second SELL."""
    e, v, _ = joint
    r = _uncertain_sell(e, v, monkeypatch)
    for _ in range(3):
        assert _reconcile(e, monkeypatch, D(1)) == 0
    assert r["held_why"] == "venue_position_differs_from_book"
    assert gate_sell(e, 5) == "sell_unreconciled_submission:YES:5"
    sell(e, 5)
    assert v.orders == {}


def test_d3_reconciled_resting_is_not_duplicated(joint, monkeypatch):
    """The unanswered SELL rests at the venue. While the book does not
    hold that order the reservation stays. Once the orphan sweep has
    adopted it (and until its cancel is confirmed) the reservation may
    go, but the adopted order -- action unknown -- counts as a SELL of its
    side, so the two together can never exceed what is held."""
    e, v, _ = joint
    r = _uncertain_sell(e, v, monkeypatch, q=6)
    venue = [{"marketSlug": SPORT, "id": "venue-1"}]
    assert _reconcile(e, monkeypatch, D(6), venue) == 0
    assert r["held_why"] == "venue_order_not_in_book"
    assert gate_sell(e, 4) == "sell_unreconciled_submission:YES:6"
    # adopted by the orphan sweep (as it records one), cancel not yet done
    e.b.m(SPORT)["orders"]["venue-1"] = {
        "side": "YES", "px": "0.40", "qty": "6", "filled": "0",
        "open": True, "stage": "orphan", "placed_at": time.time()}
    assert _reconcile(e, monkeypatch, D(6), venue) == 1
    assert gate_sell(e, 5) == "sell_above_held:5+6>10"
    assert gate_sell(e, 4) is None
    sell(e, 6)
    assert v.orders == {}                           # no duplicate
    # the cancel is confirmed: the whole holding may be sold again
    e.b.m(SPORT)["orders"]["venue-1"]["open"] = False
    assert gate_sell(e, 10) is None


def test_d3_uncertain_buy_does_not_block_the_exit(joint, monkeypatch):
    """Only a possible SELL blocks a SELL. An unanswered BUY cannot be a
    duplicate of an exit; it is counted (a completion against the held
    lead side), never a block."""
    e, v, _ = joint
    e.reserve_order(SPORT, "YES", "0.40", "2", "rn1_open")
    e.reservation_uncertain(next(iter(e._reservations())),
                            TimeoutError("no answer"))
    assert [(x["action"], x["state"]) for x in e.reserved_orders(SPORT)] \
        == [("BUY", "uncertain")]
    assert gate_sell(e, 10) is None


def test_d3_reservations_record_the_action(joint):
    e, v, _ = joint
    rid = e.reserve_order(SPORT, "NO", "0.4", "1", "rn1_open")
    assert e._reservations()[rid]["action"] == "BUY"
    rid = e.reserve_order(SPORT, "YES", "0.4", "1", X, action="SELL")
    assert e._reservations()[rid]["action"] == "SELL"
    # a known BUY on the lead side is not a sell
    e._reservations().clear()
    e.reserve_order(SPORT, "YES", "0.4", "3", "rn1_extend")
    assert e.completion_room(SPORT, "NO") == D(6)
    assert gate_sell(e, 10) is None


def test_d3_unreadable_reservation_refuses_the_sell(joint):
    e, v, _ = joint
    e._reservations()["res-x"] = {"slug": SPORT, "side": "NO", "px": "0.4",
                                  "qty": "NaN", "stage": C}
    assert gate_sell(e, 1) == "sell_reservation_unreadable"
    assert e.completion_room(SPORT, "YES") is None


# ======================================================================
# D4: legacy openings / extends need a clean independent fair
# ======================================================================
LEG = "aec-x"                                        # FakeVenue's market


def _fair(p, source="sportsbook:test"):
    return {"p": D(str(p)), "lo": D(str(p)) - D("0.01"),
            "hi": D(str(p)) + D("0.01"), "source": source}


@pytest.fixture
def legacy(tmp_path, monkeypatch, logs):
    """The older two-sided path: PMUS_TWO_SIDED_RN1 off (the default)."""
    assert RN1.ON is False
    v = FakeVenue()
    v.acct["positions"] = {"aec-owner": D("5")}      # the owner's: skipped
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    e.select(v.account())
    assert e.active() == [LEG]
    box = {"prob": None}
    monkeypatch.setattr(e, "_rn1_directional_prob_ext",
                        lambda slug: box["prob"])
    return e, v, box, logs


@pytest.mark.parametrize("flag", [False, True])
def test_d4_unconditional_no_flag_disables_it(legacy, monkeypatch, flag):
    """Owner 2026-12-07: "Make the independent fair requirement
    unconditional for legacy openings". PMUS_FAIR_QUARANTINE off or on:
    no fair -> no opening; a fair that fails the check -> no opening; a
    clean one -> the pair opens."""
    e, v, box, logs = legacy
    monkeypatch.setattr(M, "FAIR_QUARANTINE", flag)
    assert M.legacy_fair_required()
    for _ in range(3):
        e.step_market(LEG)
    assert v.orders == {} and e.reserved_orders() == []
    assert {(k["stage"], k["reason"]) for k in
            ev(logs, "place_refused_legacy_no_fair")} == {
        ("two_sided_open", "no_independent_fair")}
    box["prob"] = _fair("0.80")                      # book 0.44 / 0.46
    e.step_market(LEG)
    assert v.orders == {}
    assert e.legacy_fair_block(LEG).startswith("fq_disagrees_pmus_mid")
    box["prob"] = _fair("0.45", source="intl")       # no source book held
    e.__dict__.pop("_fq", None)
    e.__dict__.pop("_fq_seen", None)
    e.step_market(LEG)
    assert v.orders == {}
    assert e.legacy_fair_block(LEG) == "fq_source_book_missing"
    box["prob"] = _fair("0.45")
    e.__dict__.pop("_fq", None)
    e.__dict__.pop("_fq_seen", None)
    e.step_market(LEG)
    assert sorted(o["side"] for o in v.orders.values()) == ["NO", "YES"]


def test_d4_flag_off_stale_book_refuses_at_place(legacy, monkeypatch):
    """Flag off: the executable book the fair is checked against must be
    the one a recent step read; unknown or stale -> nothing sent."""
    e, v, box, logs = legacy
    assert M.FAIR_QUARANTINE is False
    box["prob"] = _fair("0.45")
    e.place(LEG, "YES", D("0.44"), D("1"), "two_sided_open")
    assert v.orders == {}
    assert ev(logs, "place_refused_legacy_no_fair")[-1]["reason"] == \
        "fq_pmus_book_unknown"
    e.__dict__["_fq_bbo"] = {LEG: (
        time.monotonic() - M.FAIR_QUARANTINE_CFG["bbo_max_age_s"] - 1,
        D("0.44"), D("0.46"))}
    e.place(LEG, "YES", D("0.44"), D("1"), "two_sided_open")
    assert v.orders == {}
    e.__dict__["_fq_bbo"] = {LEG: (time.monotonic(), D("0.44"), D("0.46"))}
    e.place(LEG, "YES", D("0.44"), D("1"), "two_sided_open")
    assert len(v.orders) == 1


def test_d4_flag_off_completion_is_never_blocked(legacy, monkeypatch):
    e, v, box, logs = legacy
    assert M.FAIR_QUARANTINE is False and box["prob"] is None
    mk = e.b.m(LEG)
    mk["pos"], mk["cost"] = {"YES": "1", "NO": "0"}, \
        {"YES": "0.45", "NO": "0"}
    e.place(LEG, "NO", D("0.50"), D("1"), "two_sided_complete")
    assert [(o["side"], o["qty"]) for o in v.orders.values()] == [
        ("NO", D("1"))]
    assert not ev(logs, "place_refused_legacy_no_fair")


def test_d4_legacy_open_refused_without_a_fair(legacy, monkeypatch):
    e, v, box, logs = legacy
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    assert M.legacy_fair_required()
    for _ in range(3):
        e.step_market(LEG)
    assert v.orders == {} and e.reserved_orders() == []
    ref = ev(logs, "place_refused_legacy_no_fair")
    assert ref and {(k["slug"], k["reason"]) for k in ref} == {
        (LEG, "no_independent_fair")}
    assert {k["stage"] for k in ref} == {"two_sided_open"}


def test_d4_legacy_open_allowed_with_a_clean_fair(legacy, monkeypatch):
    e, v, box, logs = legacy
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    box["prob"] = _fair("0.45")                      # book 0.44 / 0.46
    e.step_market(LEG)
    assert sorted(o["side"] for o in v.orders.values()) == ["NO", "YES"]
    assert {o["stage"] for o in e.b.m(LEG)["orders"].values()} == {
        "two_sided_open"}
    assert not ev(logs, "place_refused_legacy_no_fair")


def test_d4_legacy_open_refused_when_the_fair_fails_the_check(
        legacy, monkeypatch):
    e, v, box, logs = legacy
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    box["prob"] = _fair("0.80")                      # far from the mid
    e.step_market(LEG)
    assert v.orders == {}
    # a fair that exists and fails is the quarantine gate's (it runs
    # first); the legacy rule gives the same answer on its own
    assert ev(logs, "place_refused_fair_quarantine")[-1]["reason"] \
        .startswith("fq_disagrees_pmus_mid")
    e.__dict__.pop("_fq", None)
    assert e.legacy_fair_block(LEG).startswith("fq_disagrees_pmus_mid")
    # an intl-sourced fair with no source book held; an error
    box["prob"] = _fair("0.45", source="intl")
    e.__dict__.pop("_fq", None)
    assert e.legacy_fair_block(LEG).startswith("fq_")
    monkeypatch.setattr(e, "_rn1_directional_prob_raw", lambda s: 1 / 0)
    assert e.legacy_fair_block(LEG) == "legacy_fair_error:ZeroDivisionError"


@pytest.mark.parametrize("stage", [
    "two_sided_open", "two_sided_open_rewarded", "two_sided_open_cheap_first",
    "two_sided_open_rewarded_cheap_first", "two_sided_extend"])
def test_d4_every_legacy_new_exposure_stage_at_place(legacy, monkeypatch,
                                                    stage):
    e, v, box, logs = legacy
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    assert M.is_legacy_open_stage(stage)
    mk = e.b.m(LEG)
    if stage == "two_sided_extend":
        mk["pos"], mk["cost"] = {"YES": "1", "NO": "0"}, \
            {"YES": "0.45", "NO": "0"}
    # the executable book this market's step read (as step_market records)
    e.__dict__.setdefault("_fq_bbo", {})[LEG] = (
        time.monotonic(), D("0.44"), D("0.46"))
    e.place(LEG, "YES", D("0.44"), D("1"), stage)
    assert v.orders == {}
    assert [(k["stage"], k["reason"]) for k in
            ev(logs, "place_refused_legacy_no_fair")] == [
        (stage, "no_independent_fair")]
    box["prob"] = _fair("0.45")
    e.place(LEG, "YES", D("0.44"), D("1"), stage)
    assert [(o["side"], o["px"]) for o in v.orders.values()] == [
        ("YES", D("0.44"))]
    # the PMUS book is not known: a fair that cannot be checked refuses
    e.__dict__["_fq_bbo"].pop(LEG)
    e.__dict__.pop("_fq", None)
    e.place(LEG, "YES", D("0.44"), D("1"), stage)
    assert len(v.orders) == 1
    # (the fair was seen a moment ago, so the quarantine gate, which
    # runs first, is the one that refuses it)
    assert ev(logs, "place_refused_fair_quarantine")[-1]["reason"] == \
        "fq_pmus_book_unknown"
    assert e.legacy_fair_block(LEG) == "fq_pmus_book_unknown"


def test_d4_completions_and_other_stages_never_consult_it(legacy,
                                                         monkeypatch):
    e, v, box, logs = legacy
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    mk = e.b.m(LEG)
    mk["pos"], mk["cost"] = {"YES": "1", "NO": "0"}, \
        {"YES": "0.45", "NO": "0"}
    monkeypatch.setattr(e, "legacy_fair_block",
                        lambda s: pytest.fail("consulted"))
    for stage in ("two_sided_complete", "two_sided_complete_taker",
                  "two_sided_exit", "rn1_open", "rn1_extend",
                  "edge_taker_open", "crypto_open"):
        assert not M.is_legacy_open_stage(stage)
    e.place(LEG, "NO", D("0.50"), D("1"), "two_sided_complete")
    assert [(o["side"], o["qty"]) for o in v.orders.values()] == [
        ("NO", D("1"))]


def test_d4_rn1_mode_never_consults_it(legacy, monkeypatch):
    """PMUS_TWO_SIDED_RN1 on (production): not active for any stage, with
    or without the quarantine flag."""
    e, v, box, logs = legacy
    monkeypatch.setattr(RN1, "ON", True)
    monkeypatch.setattr(e, "legacy_fair_block",
                        lambda s: pytest.fail("consulted in RN1 mode"))
    for flag in (False, True):
        monkeypatch.setattr(M, "FAIR_QUARANTINE", flag)
        assert not M.legacy_fair_required()
        for stage in ("two_sided_open", "two_sided_extend", "rn1_open"):
            e.place(LEG, "YES", D("0.44"), D("1"), stage)
    assert not ev(logs, "place_refused_legacy_no_fair")
