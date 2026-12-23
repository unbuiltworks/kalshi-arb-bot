"""B0K 19:10Z rejection and withdrawal. Fake venue, real Session and ledger."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401
from tests.test_l5_btc5m_winwin_live_fix2 import M0


def scenario(tmp_path, settings, *, side="DOWN", fault=None, retry="ON", fast="ON"):
    env = dict(settings, L5_BTC5M_OPEN_FAST_PAIR=fast, L5_BTC5M_OPEN_REJECT_RETRY=retry,
               L5_BTC5M_OPEN_PAIR_LINK_ON_SECOND="ON", L5_BTC5M_OPEN_PAIR_ABORT_ONCE="ON",
               L5_BTC5M_OPEN_REDECIDE_STABLE="ON", L5_BTC5M_OPEN_PRECLAIM_RECHECK="ON")
    trace, delayed, rejected, restarted, stops = [], [], set(), [], []
    moved = []

    def after_submit(sim, oid, intent):
        if intent["side"] == side and (oid in ("v1", "v2") or fault == "reject_again"):
            sim.venue.retired.add(oid)
            rejected.add(oid)

    def prepare(sim):
        venue = sim.venue
        order, step = venue.order, sim.ex.step

        def read(oid):
            row = order(oid)
            if oid in rejected:
                row["state"] = "ORDER_STATE_REJECTED"
            elif oid in ("v1", "v2") and row["state"] == "ORDER_STATE_NEW":
                if not delayed and fault != "no_delay":
                    delayed.append(oid)
                    sim.clock.sleep(4)  # the step book aged out while polling
                if fault == "race":
                    venue.fill_on_cancel.add(oid)
                if fault == "bad_new":
                    row["id"] = "wrong"
                if fault == "pending":
                    if oid not in venue.retired:
                        venue.lag[oid] = 3
                    else:
                        row["state"] = "ORDER_STATE_PENDING_CANCEL"
            if venue.cancelled and oid in rejected:
                if fault == "move_during_proof" and stops and not moved:
                    # Move while verifying the rejected ID, after the runner
                    # has already read its original decision book.
                    moved.append(len(trace))
                if fault == "timeout":
                    raise TimeoutError
                if fault == "slow_evidence":
                    sim.clock.sleep(4)
                row.update({"wrong_id": {"id": "foreign"},
                            "wrong_state": {"state": "ORDER_STATE_PENDING_CANCEL"},
                            "partial": {"cumQuantity": ".01"},
                            "leaves": {"leavesQuantity": "0.1"},
                            "missing": {"cumQuantity": None},
                            "wrong_market": {"marketSlug": "other"}}.get(fault, {}))
            return row

        def observe(**kw):
            nonlocal step
            if (not restarted and ((fault == "restart" and venue.cancelled)
                                   or (fault == "restart_used" and len(venue.sent) == 4))):
                if fault == "restart_used":
                    venue.retired.update(venue.by_oid)
                old = sim.ex
                new = X.Btc5mExecutor(venue, old.ledger_path, old.params, old._now_fn,
                                      old.max_live_orders, old._ev_waiver_fn, old._accum_arm_fn)
                for attr in ("presend_quote", "open_redecide_take", "open_redecide_book",
                             "book_reread_fn", "open_reject_account"):
                    if hasattr(old, attr):
                        setattr(new, attr, getattr(old, attr))
                sim.ex = sim.session.ex = new
                venue.cancel_owner_oracle = new.owns_venue_order_id
                step, new.step = new.step, observe
                restarted.append(True)
            rep = step(**kw)
            t = rep.get("winwin") or {}
            trace.append((t.get("why"), t.get("open_reject_retry"), len(venue.sent)))
            if t.get("why") == "OPEN_PAIR_ORPHAN_WITHDRAWN":
                stops.append(t.get("open_reject_stop"))
                if fault == "open":
                    venue.extra_open.append(dict(marketSlug=M0, id="other", qty=".1"))
                if fault == "conflicting_open":
                    venue.extra_open.append(dict(marketSlug="other", id=next(iter(rejected)), qty=".1"))
                if fault == "position":
                    venue.extra_positions.append(dict(marketSlug=M0, netPositionDecimal="0",
                                                      qtyBoughtDecimal=".1", qtySoldDecimal=".1"))
                if fault == "stale":
                    sim.ex.open_redecide_book = lambda: {"ok": False, "why": "STALE"}
                if fault in ("depth_changed", "price_changed", "expired_book", "depth_refreshed",
                             "missing_depth", "ask_thin"):
                    original = sim.ex.open_redecide_book

                    def changed():
                        got = original()
                        key, value = {"depth_changed": ("bid_shares", ".01"),
                                      "ask_thin": ("ask_shares", ".01"),
                                      "missing_depth": ("ask_shares", None),
                                      "depth_refreshed": ("bid_shares", "92.35"),
                                      "price_changed": ("bid", ".31"),
                                      "expired_book": ("age_s", "2.1")}[fault]
                        got["book"][key] = value
                        return got
                    sim.ex.open_redecide_book = changed
                if fault == "unwired":
                    sim.ex.open_reject_account = None
                if fault == "partial_orders":
                    venue.open_orders_body = lambda: dict(orders=[], nextCursor="more")
                if fault == "partial_positions":
                    venue.positions_body = lambda: dict(positions=[], eof=False)
                if fault == "malformed":
                    venue.open_orders_body = lambda: dict(orders=[], openOrders=[])
                if fault in ("bad_stop", "unconfirmed_stop"):
                    for r in sim.ex._ledger["orders"].values():
                        if r.get("open_keep_bid_stop"):
                            r["open_keep_bid_stop"] = (X.BAD_OPEN_LEAVES if fault == "bad_stop"
                                                       else "OPEN_KEEP_BID_PAIR_UNCONFIRMED")
                if fault == "duplicate_id":
                    for row in sim.ex._ledger["orders"].values():
                        row["venue_order_id"] = next(iter(rejected))
                if fault == "unlinked":
                    for row in sim.ex._ledger["orders"].values():
                        row.pop("open_pair", None)
            return rep

        venue.order, sim.ex.step = read, observe

    def inspect(sim, out):
        out["ledger"] = sim.ex.orders()
        out["trace"] = trace
        out["stops"] = stops
        out["restarted"] = bool(restarted)
        out["end_live"] = sim.ex.live_orders()

    start, later = (.53, .59) if side == "DOWN" else (.47, .41)
    original_book = A._lin([(0, start), (3, start), (5, later), (300, later)])
    def book(t):
        if fault == "move_during_proof" and not moved:
            return original_book(0)
        return original_book(t)
    result = A.run_scenario(env, "reject", book,
                            conservative=D(".7604"), venue=D("20.7"), workdir=str(tmp_path),
                            prepare=prepare, post_submit=after_submit, inspect=inspect)
    assert not result.get("error") and result["preflight"] == "PASSED", result
    assert result["reconcile"]["qty_match"] and not result["end_live"]
    assert trace[1][0] == "OPEN_PAIR_ORPHAN_WITHDRAWN", trace[:5]
    assert trace[1][-1] == 2  # cancellation never sends a retry on its own step
    if fault == "move_during_proof":
        assert len(moved) == 1 and trace[moved[0]][2] == 4
    return result


@pytest.mark.parametrize("side", ["DOWN", "UP"])
@pytest.mark.parametrize("fault", [None, "restart", "restart_used", "pending", "no_delay",
                                    "reject_again", "depth_refreshed", "move_during_proof"])
def test_retry_sends_both_or_neither_once(tmp_path, settings, side, fault):
    r = scenario(tmp_path, settings, side=side, fault=fault)
    assert r["sent"] == 4, (r["trace"][:8], r["refusals"])
    assert r["restarted"] == (fault in ("restart", "restart_used"))
    assert any(reason == "ELIGIBLE" for _, reason, _ in r["trace"])
    assert r["stops"][0] == (None if fault == "no_delay" else "OPEN_KEEP_BID_BOOK_STALE")
    if fault == "pending":
        assert all(count == 2 for _, _, count in r["trace"][:4])
    if fault == "restart_used":
        assert any(reason == "PRIOR_SUBMISSIONS" for _, reason, _ in r["trace"])
    assert all(o["post_only"] and D(o["qty"]) == D(".50") for o in r["orders"])
    for offset, px in ((0, ".46"), (2, ".40")):
        pair = r["orders"][offset:offset+2]
        assert {o["side"] for o in pair} == {"UP", "DOWN"}
        assert {D(o["price"]) for o in pair} == {D(px), D(".98") - D(px)}
        assert len({o["t"] for o in pair}) == 1
    assert len({o["venue_order_id"] for o in r["ledger"].values()}) == 4
    assert not r["first_reservation_refusal"]
    assert D(r["peak_reserved_gross_usd"]) <= D("1")
    assert D(r["peak_worst_case_loss_usd"]) <= D(".50")


@pytest.mark.parametrize("retry,fast", [("OFF", "ON"), ("on", "ON"), ("ON", "OFF")])
def test_stale_orphan_stop_remains_by_default(tmp_path, settings, retry, fast):
    r = scenario(tmp_path, settings, retry=retry, fast=fast)
    assert r["sent"] == 2 and any(t[0] == "OPEN_KEEP_BID_REOPEN_BLOCKED" for t in r["trace"])
    assert not any("open_reject_orphan" in row for row in r["ledger"].values())


@pytest.mark.parametrize("fault", ["wrong_id", "wrong_state", "wrong_market", "partial", "leaves",
                                    "missing", "timeout", "bad_new", "open", "position", "stale",
                                    "bad_stop", "unconfirmed_stop", "slow_evidence",
                                    "conflicting_open", "duplicate_id", "unlinked", "partial_orders",
                                    "partial_positions", "malformed", "unwired", "depth_changed",
                                    "price_changed", "expired_book", "missing_depth", "ask_thin"])
def test_no_retry_without_consistent_proof(tmp_path, settings, fault):
    r = scenario(tmp_path, settings, fault=fault)
    assert r["sent"] == 2
    assert not any(t[1] == "ELIGIBLE" for t in r["trace"])


def test_fill_during_cancel_is_managed_and_never_reopened(tmp_path, settings):
    r = scenario(tmp_path, settings, fault="race")
    assert D(r["final_inventory"]["UP"]["qty"]) == D(".50")
    assert not any(t[1] == "ELIGIBLE" for t in r["trace"])
