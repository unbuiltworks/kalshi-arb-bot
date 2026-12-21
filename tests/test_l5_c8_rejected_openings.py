"""Historical fault injection only. Outcome labels never enter the planner.
An initial transport ACK can precede a terminal rejection. Match only
the exact opening pair. No inferred rejection rule for future orders.
"""
from decimal import Decimal as D

import pytest

from tests.test_l5_c8_action_audit import ACTIONS, DEPTH, key
from tests.test_l5_c8_prepair_comparison import H, IP, ENV, W, clean


def opening_rejections(record):
    rejected = set()
    for _, *row in record["placed"][:2]:
        labels = [o[4] for o in record["orders"] if key(o) == key(row)]
        assert len(set(labels)) == 1
        if labels == ["REJECTED"]:
            rejected.add(key(row))
    return rejected


def test_coverage():
    assert sum(len(opening_rejections(r)) for r in ACTIONS.values()) == 6


@pytest.mark.parametrize("window", sorted(ACTIONS))
def test_historical_rejection(window, tmp_path, monkeypatch):
    record = ACTIONS[window]
    rejected = opening_rejections(record)
    opening = [key(o[1:]) for o in record["placed"][:2]]
    install = H.install_queue
    blocked, observed = set(), set()

    def setup(sim, depth, alpha):
        install(sim, depth, alpha)
        v = sim.venue
        send, read = v.submit, v.order
        seen = []

        def submit(intent):
            item = key((intent["side"], str(intent["price"]), str(intent["qty"])))
            ack = send(intent)
            if len(seen) < 2:
                assert item == opening[len(seen)]
                seen.append(item)
                if item in rejected:
                    oid = ack["order_id"]
                    blocked.add(oid)
                    v.retired.add(oid)
            return ack

        def order(oid):
            row = read(oid)
            if oid in blocked:
                observed.add(oid)
                return dict(row, state="ORDER_STATE_REJECTED", leavesQuantity="0")
            return row

        v.submit, v.order = submit, order

    monkeypatch.setattr(H, "install_queue", setup)
    monkeypatch.setattr(H, "SRC", str(DEPTH))
    monkeypatch.setitem(H.ARMS, "control", dict(ENV, **{W.PREPAIR_ACCUM_ENV: "OFF"}))
    sim = H.run(tmp_path, monkeypatch, window, "control", None)
    IP.invariants(sim, takers=0)
    assert len(blocked) == len(rejected)
    assert observed == blocked
    for oid in blocked:
        assert D(str(sim.venue.cum[oid])) == 0
        row = sim.ex._ledger["orders"][sim.venue.by_oid[oid]["client_order_id"]]
        assert row["state"] == "CANCELLED"
        assert row["venue_state"] == "ORDER_STATE_REJECTED"
    if rejected:
        print(window, sim.ev[:5])
