"""Completion sizing safety + single-writer lease (2026-11-29, always on).

A completion is exempt from the loss gates only because it reduces risk;
that holds only up to the TRUE remaining imbalance (opposite held - same
held - same-side resting - same-side reserved/uncertain). No network, no
orders."""
import random
import time
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as RN1
from src import pmus_sports_two_sided as M
from src.pmus_state_lease import WriterLease
from tests.test_pmus_integrated_sports_crypto_review import (  # noqa: F401
    PX, Sim, ZERO, stops)
from tests.test_pmus_sports_two_sided import FakeVenue

SPORT = "aec-nba-cmp-fix-2026-11-29"
C = "two_sided_complete"


@pytest.fixture(autouse=True)
def _clean():
    yield
    M._REGISTRY_SEEN.clear()


def eng(tmp_path, v=None, name="s.json"):
    v = v or FakeVenue()
    return M.Engine(v, M.Book(tmp_path / name)), v


def hold(e, slug, y, n, cy, cn):
    mk = e.b.m(slug)
    mk["pos"] = {"YES": str(y), "NO": str(n)}
    mk["cost"] = {"YES": str(cy), "NO": str(cn)}


def rest(e, slug, side, qty, px="0.40", filled="0", stage="rn1_open",
         oid=None):
    mk = e.b.m(slug)
    oid = oid or "r%d" % (len(mk["orders"]) + 1)
    mk["orders"][oid] = {"side": side, "px": px, "qty": str(qty),
                         "filled": filled, "open": True, "stage": stage,
                         "placed_at": time.time()}
    return oid


def sent(v):
    return [o for o in getattr(v, "placed", [])] if hasattr(v, "placed") \
        else None


def spy(v):
    calls = []
    real = v.place

    def place(slug, side, px, qty, stage, post_only=True):
        calls.append((slug, side, D(str(px)), D(str(qty)), stage))
        return real(slug, side, px, qty, stage, post_only)
    v.place = place
    return calls


# ============================================================ sizing
def test_flag_defaults_on():
    assert M.COMPLETION_SIZE_FIX is True


def test_room_subtracts_resting_and_reserved_any_state(tmp_path):
    e, _ = eng(tmp_path)
    hold(e, SPORT, 10, 0, "4", "0")
    assert e.completion_room(SPORT, "NO") == D(10)
    rest(e, SPORT, "NO", 3)
    assert e.completion_room(SPORT, "NO") == D(7)
    rid = e.reserve_order(SPORT, "NO", "0.5", "2", "rn1_open")
    assert e.completion_room(SPORT, "NO") == D(5)
    e.reservation_uncertain(rid, TimeoutError("t"))
    assert e.completion_room(SPORT, "NO") == D(5)
    # opposite-side bids do not reduce room; the leading side has none
    rest(e, SPORT, "YES", 4)
    assert e.completion_room(SPORT, "NO") == D(5)
    assert e.completion_room(SPORT, "YES") <= 0


def test_room_unreadable_is_none(tmp_path):
    e, _ = eng(tmp_path)
    hold(e, SPORT, 10, 0, "4", "0")
    e.b.m(SPORT)["orders"]["bad"] = {"side": "NO", "open": True,
                                     "qty": "x", "px": "0.4"}
    assert e.completion_room(SPORT, "NO") is None
    e2, v2 = eng(tmp_path, name="t.json")
    hold(e2, SPORT, 10, 0, "4", "0")
    e2.reserved_orders = lambda slug=None: 1 / 0
    calls = spy(v2)
    e2.place(SPORT, "NO", D("0.5"), D("1"), C)
    assert calls == []                       # unknown -> nothing sent


def test_place_clamps_oversized_completion_to_true_room(tmp_path):
    e, v = eng(tmp_path)
    calls = spy(v)
    hold(e, SPORT, 10, 0, "4", "0")
    rest(e, SPORT, "NO", 3)                  # same-side resting
    e.reserve_order(SPORT, "NO", "0.5", "2", "rn1_open")   # in flight
    e.place(SPORT, "NO", D("0.5"), D("10"), C)
    assert calls and calls[-1][3] == D(5)


def test_place_refuses_completion_with_no_room(tmp_path):
    e, v = eng(tmp_path)
    calls = spy(v)
    hold(e, SPORT, 4, 0, "2", "0")
    rest(e, SPORT, "NO", 4)
    e.place(SPORT, "NO", D("0.5"), D("4"), C)
    assert calls == []


def test_exactly_sized_completion_unchanged(tmp_path):
    e, v = eng(tmp_path)
    calls = spy(v)
    hold(e, SPORT, 6, 2, "3", "1")
    e.place(SPORT, "NO", D("0.5"), D("4"), C)
    assert calls[-1][3] == D(4)


def test_escape_flag_off_restores_old_sizing(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "COMPLETION_SIZE_FIX", False)
    e, v = eng(tmp_path)
    calls = spy(v)
    hold(e, SPORT, 10, 0, "4", "0")
    rest(e, SPORT, "NO", 3)
    e.place(SPORT, "NO", D("0.5"), D("10"), C)
    assert calls[-1][3] == D(10)


def test_partial_fill_of_completion_and_of_opposite_side(tmp_path):
    e, v = eng(tmp_path)
    calls = spy(v)
    hold(e, SPORT, 10, 0, "4", "0")
    oid = rest(e, SPORT, "NO", 6, stage=C)
    # completion partly filled: 4 of 6 -> position 10/4, 2 still resting
    e.b.m(SPORT)["orders"][oid]["filled"] = "4"
    hold(e, SPORT, 10, 4, "4", "2")
    assert e.completion_room(SPORT, "NO") == D(4)
    # opposite (leading) side partly fills a further 3 -> 13/4
    rest(e, SPORT, "YES", 5, filled="3")
    hold(e, SPORT, 13, 4, "5.2", "2")
    assert e.completion_room(SPORT, "NO") == D(7)
    e.place(SPORT, "NO", D("0.5"), D("9"), C)
    assert calls[-1][3] == D(7)


def test_timeout_restored_after_restart_counts(tmp_path):
    e, v = eng(tmp_path)
    hold(e, SPORT, 10, 0, "4", "0")
    e.b.save()

    def boom(*a, **k):
        raise TimeoutError("no answer")
    v.place = boom
    with pytest.raises(TimeoutError):
        e.place(SPORT, "NO", D("0.5"), D("6"), C)
    e2, v2 = eng(tmp_path)                   # restart on the same book
    assert e2.reserved_orders()[0]["restored"] is True
    assert e2.completion_room(SPORT, "NO") == D(4)
    calls = spy(v2)
    e2.place(SPORT, "NO", D("0.5"), D("10"), C)
    assert calls[-1][3] == D(4)


def test_stale_inventory_no_completion_and_no_opening(tmp_path,
                                                      monkeypatch):
    e, v = eng(tmp_path)
    calls = spy(v)
    hold(e, SPORT, 10, 0, "4", "0")
    monkeypatch.setattr(e, "account_fresh", lambda: False)
    monkeypatch.setattr(e, "stale_completion_block",
                        lambda slug, side, qty: "position_unreconciled")
    e.place(SPORT, "NO", D("0.5"), D("10"), C)
    e.place(SPORT, "YES", D("0.4"), D("1"), "open")
    assert calls == []


def test_interrupted_cancellation_order_still_resting(tmp_path):
    """Cancel failed: the book keeps the order open (as the code does on
    a failed/unapplied cancel) and it still counts."""
    e, v = eng(tmp_path)
    calls = spy(v)
    hold(e, SPORT, 8, 0, "3", "0")
    rest(e, SPORT, "NO", 5, stage=C)         # cancel attempted, not applied
    e.place(SPORT, "NO", D("0.55"), D("8"), C)
    assert calls[-1][3] == D(3)


def test_late_reconciliation_fill_seen_after_next_step(tmp_path):
    """The completion filled at the venue, but the book still lists it
    resting (fill seen one step later): the new completion is sized
    against it, and after the late fill the room is the same."""
    e, v = eng(tmp_path)
    calls = spy(v)
    hold(e, SPORT, 8, 0, "3", "0")
    oid = rest(e, SPORT, "NO", 5, stage=C)
    e.place(SPORT, "NO", D("0.55"), D("8"), C)
    assert calls[-1][3] == D(3)
    # late: the first completion is reported filled in full next step
    mk = e.b.m(SPORT)
    mk["orders"][oid].update(filled="5", open=False)
    hold(e, SPORT, 8, 5, "3", "2.75")
    # the 3 just sent is resting; nothing more may be added
    assert e.completion_room(SPORT, "NO") == D(0)


# ======================================================= final gate
@pytest.fixture
def gate(tmp_path, monkeypatch):
    monkeypatch.setattr(RN1, "ON", True)
    for k in ("PER_MARKET_USD", "RESIDUAL_CAP_USD", "TOTAL_SPEND_USD",
              "TOTAL_UNMATCHED_USD"):
        monkeypatch.setattr(RN1, k, D("100000"))
    monkeypatch.setattr(M, "rn1_max_clip", lambda: D("10"))
    e, v = eng(tmp_path)
    e.since = None
    e.daily_stopped = lambda: False
    return e


def test_oversized_completion_refused_while_stop_hit_exact_accepted(gate):
    e = gate
    hold(e, SPORT, 2, 0, "0.40", "0")
    e.pilot_block = lambda: "campaign_loss_stop_hit"     # stop is hit
    assert e.final_gate(SPORT, "NO", D("0.55"), D("2"), C) is None
    rid = e.reserve_order(SPORT, "NO", D("0.30"), D("1"), "rn1_open")
    got = e.final_gate(SPORT, "NO", D("0.55"), D("2"), C)
    assert got and got.startswith("campaign_loss_stop")
    assert e.final_gate(SPORT, "NO", D("0.55"), D("1"), C) is None
    e.release_reservation(rid)
    rest(e, SPORT, "NO", 1)
    assert e.final_gate(SPORT, "NO", D("0.55"), D("2"), C)
    assert e.final_gate(SPORT, "NO", D("0.55"), D("1"), C) is None


def test_oversized_completion_meets_daily_stop(gate):
    e = gate
    e.pilot_block = lambda: None
    e.daily_stopped = lambda: True
    hold(e, SPORT, 2, 0, "0.40", "0")
    assert e.final_gate(SPORT, "NO", D("0.55"), D("2"), C) is None
    assert e.final_gate(SPORT, "NO", D("0.55"), D("3"), C) == \
        "daily_loss_stop"


# ===================================================== simulation
class NaiveSim(Sim):
    """The integrated review's interleaving with the DEFECTIVE completion
    sizer: abs(yes - no), ignoring same-side resting and reserved bids."""

    def step(self):
        e, rng = self.e, self.rng
        if rng.random() < 0.25:
            slug = rng.choice(self.sports)
            mk = e.b.d["markets"].get(slug)
            if mk is None:
                return
            y, n = D(mk["pos"]["YES"]), D(mk["pos"]["NO"])
            if y == n:
                return
            side = "NO" if y > n else "YES"
            qty = min(abs(y - n), D(10))
            px = rng.choice(PX)
            if self.allowed("sports", slug, side, px, qty, C):
                self.sent["sports"] += 1
                if rng.random() < 0.3:
                    rid = e.reserve_order(slug, side, px, qty, C)
                    e.reservation_uncertain(rid, TimeoutError("t"))
                    self.res.append((rid, slug, side, px, qty, C))
                else:
                    self.book(slug, side, px, qty, C)
            return
        super().step()


@pytest.mark.parametrize("fix", [True, False])
def test_true_worst_case_never_passes_stop_with_completions(
        stops, monkeypatch, fix):
    monkeypatch.setattr(M, "COMPLETION_SIZE_FIX", fix)
    pil = D("6.5")
    low = ZERO
    for seed in range(1, 7):
        e = stops(None, 6.5, 7, 1000)
        sim = NaiveSim(e, random.Random(seed), 1000, ["sports"])
        for _ in range(1500):
            sim.step()
            low = min(low, sim.worst("sports"))
            if fix:
                assert low > -pil, low
    if fix:
        assert low < -D("3")                 # not vacuous
    else:
        assert low <= -pil                   # the defect, reproduced


# ========================================================= lease
class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_lease_two_engines_one_dir_second_cannot_place(tmp_path):
    a = WriterLease(tmp_path)
    b = WriterLease(tmp_path)
    assert a.try_acquire() and a.held()
    assert not b.try_acquire() and not b.held()
    e1, v1 = eng(tmp_path)
    e2, v2 = eng(tmp_path)
    e1.lease, e2.lease = a, b
    c1, c2 = spy(v1), spy(v2)
    e1.place(SPORT, "YES", D("0.4"), D("1"), "open")
    e2.place(SPORT, "NO", D("0.4"), D("1"), "open")
    hold(e2, SPORT, 3, 0, "1", "0")
    e2.place(SPORT, "NO", D("0.4"), D("1"), C)        # completions too
    assert len(c1) == 1 and c2 == []
    a.release()
    assert b.try_acquire() and b.held()


def test_lease_cross_host_fresh_heartbeat_blocks_stale_taken_over(
        tmp_path):
    clk = Clock()
    a = WriterLease(tmp_path, ttl_s=60, clock=clk)
    assert a.try_acquire()
    a._unflock()                    # another host: flock not shared
    b = WriterLease(tmp_path, ttl_s=60, clock=clk)
    clk.t += 30
    assert not b.try_acquire()
    assert b.why == "lease_fresh_other_holder"
    clk.t += 31                     # a's heartbeat now 61 s old
    # asymmetric TTL (fencing): a stops itself at 60 s, but b may only
    # take over after TTL + margin (>= 2 heartbeats)
    assert not a.held()
    assert not b.try_acquire()
    clk.t += b.margin_s
    assert b.try_acquire() and b.held()
    # a finds it taken over at its next heartbeat and stops placing
    assert not a.heartbeat() and not a.held()


def test_lease_lost_mid_run_stops_placing_never_blocks_cancel(tmp_path):
    clk = Clock()
    ls = WriterLease(tmp_path, ttl_s=60, clock=clk)
    assert ls.try_acquire()
    e, v = eng(tmp_path)
    e.lease = ls
    c = spy(v)
    e.place(SPORT, "YES", D("0.4"), D("1"), "open")
    assert len(c) == 1
    clk.t += 61                     # heartbeat thread stalled
    assert not ls.held()
    e.place(SPORT, "YES", D("0.4"), D("1"), "open")
    assert len(c) == 1
    oid = next(iter(e.b.m(SPORT)["orders"]))
    cancelled = []
    real = v.cancel
    v.cancel = lambda o, *a, **k: (cancelled.append(o), real(o, *a, **k))
    e._cancel_legs(SPORT, [(oid, e.b.m(SPORT)["orders"][oid])])
    assert cancelled == [oid]


def test_lease_released_on_exit_removes_file(tmp_path):
    ls = WriterLease(tmp_path)
    assert ls.try_acquire()
    assert (tmp_path / "writer.lease").exists()
    ls.release()
    assert not (tmp_path / "writer.lease").exists() and not ls.held()


def test_unreadable_lease_is_not_taken_until_stale(tmp_path):
    (tmp_path / "writer.lease").write_text("{torn")
    ls = WriterLease(tmp_path, ttl_s=60)
    assert not ls.try_acquire() and ls.why == "lease_unreadable"
