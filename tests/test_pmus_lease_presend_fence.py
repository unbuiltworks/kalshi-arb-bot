"""Pre-send writer-lease fencing (29 Nov). Right before every venue send
(Engine.place and the batch flush) the lease file is reread: our own
boot_id and a fresh heartbeat, or nothing is sent. A taker waits TTL plus
at least 2 x heartbeat. Cancels are never gated. No network."""
import json
from decimal import Decimal as D

import pytest

from src import pmus_batch_orders as BO
from src import pmus_sports_two_sided as M
from src.pmus_state_lease import WriterLease
from tests.test_pmus_batch_orders import (  # noqa: F401
    A, _posts, bat, four)
from tests.test_pmus_completion_size_safety import (
    SPORT, Clock, spy)
from tests.test_pmus_completion_size_safety import eng as mk_eng
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    eng)


@pytest.fixture(autouse=True)
def _clean():
    M._REGISTRY_SEEN.clear()
    yield
    M._REGISTRY_SEEN.clear()


def _pair(tmp_path, clk):
    """a holds; a then stalls; b (another host: no shared flock) takes
    over after TTL + margin."""
    a = WriterLease(tmp_path, ttl_s=60, clock=clk, heartbeat_s=10)
    assert a.try_acquire()
    a._unflock()
    b = WriterLease(tmp_path, ttl_s=60, clock=clk, heartbeat_s=10)
    return a, b


def test_takeover_margin_is_at_least_two_heartbeats(tmp_path):
    ls = WriterLease(tmp_path, ttl_s=60, heartbeat_s=10,
                     takeover_margin_s=1)
    assert ls.takeover_margin_s == 20
    assert WriterLease(tmp_path, heartbeat_s=10,
                       takeover_margin_s=45).takeover_margin_s == 45


def test_taker_waits_ttl_plus_margin(tmp_path):
    clk = Clock()
    a, b = _pair(tmp_path, clk)
    clk.t += 60 + 19.9
    assert not b.try_acquire() and b.why == "lease_fresh_other_holder"
    clk.t += 0.2
    assert b.try_acquire() and b.held()


def test_stalled_process_resumes_after_transfer_sends_nothing(tmp_path):
    clk = Clock()
    a, b = _pair(tmp_path, clk)
    e, v = mk_eng(tmp_path)
    e.lease = a
    calls = spy(v)
    clk.t += 81                         # a stalled; b takes over
    assert b.try_acquire()
    before = (tmp_path / "writer.lease").read_text()
    # a resumes: its in-memory flag still says held until it rereads
    a._wrote_at = clk.t                 # worst case: own clock looks fresh
    assert a._held
    e.place(SPORT, "YES", D("0.4"), D("1"), "open")
    assert calls == []                  # nothing sent
    assert e.reserved_orders() == []    # nothing left reserved
    assert not a.held()
    assert not a.heartbeat()            # and it never rewrites the lease
    assert (tmp_path / "writer.lease").read_text() == before
    assert json.loads(before)["boot_id"] == b.boot_id
    assert b.confirm_for_send()


def test_stale_file_heartbeat_blocks_send_without_rewrite(tmp_path):
    clk = Clock()
    ls = WriterLease(tmp_path, ttl_s=60, clock=clk)
    assert ls.try_acquire()
    doc = json.loads((tmp_path / "writer.lease").read_text())
    doc["heartbeat"] = clk.t - 61       # file says stale, memory says fresh
    (tmp_path / "writer.lease").write_text(json.dumps(doc))
    before = (tmp_path / "writer.lease").read_text()
    e, v = mk_eng(tmp_path)
    e.lease = ls
    calls = spy(v)
    e.place(SPORT, "YES", D("0.4"), D("1"), "open")
    assert calls == [] and ls.why == "lease_heartbeat_not_fresh"
    assert (tmp_path / "writer.lease").read_text() == before


def test_own_fresh_lease_sends_as_before(tmp_path):
    ls = WriterLease(tmp_path)
    assert ls.try_acquire() and ls.confirm_for_send()
    e, v = mk_eng(tmp_path)
    e.lease = ls
    calls = spy(v)
    e.place(SPORT, "YES", D("0.4"), D("1"), "open")
    assert len(calls) == 1


def test_batch_flush_fenced_right_before_the_post(bat, tmp_path):
    e, v = bat
    clk = Clock()
    a, b = _pair(tmp_path, clk)
    e.lease = a
    BO.begin(e)
    e.place(A, "YES", D("0.48"), D("2"), "rn1_open")   # queued while held
    clk.t += 81
    assert b.try_acquire()
    a._wrote_at = clk.t                 # stalled flusher thinks it is fresh
    before = (tmp_path / "writer.lease").read_text()
    assert BO.flush(e, M.log) == 0
    assert _posts(v) == [] and e.reserved_orders() == []
    assert (tmp_path / "writer.lease").read_text() == before


def test_cancels_stay_ungated(tmp_path):
    clk = Clock()
    a, b = _pair(tmp_path, clk)
    e, v = mk_eng(tmp_path)
    e.lease = a
    spy(v)
    e.place(SPORT, "YES", D("0.4"), D("1"), "open")
    oid = next(iter(e.b.m(SPORT)["orders"]))
    clk.t += 81
    assert b.try_acquire()
    cancelled = []
    real = v.cancel
    v.cancel = lambda o, *x, **k: (cancelled.append(o), real(o, *x, **k))
    e._cancel_legs(SPORT, [(oid, e.b.m(SPORT)["orders"][oid])])
    assert cancelled == [oid]
