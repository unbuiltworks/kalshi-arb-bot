"""Priority token-bucket scheduler (PMUS_TWO_SIDED_REQ_SCHED, default off):
hard for every class that can wait, cancels and safety reads first, then
completions, openings, status; per-market fairness; no starvation."""
import threading

import pytest

from src import pmus_request_budget as RB
from src import pmus_request_scheduler as RS


class Clock:
    def __init__(self):
        self.t = 0.0
        self._l = threading.Lock()

    def clock(self):
        return self.t

    def sleep(self, d):
        with self._l:
            self.t += d


def mk(**kw):
    c = Clock()
    return RS.PriorityBudget(clock=c.clock, sleep=c.sleep, **kw), c


def test_default_off_and_the_plain_budget_is_what_from_env_gives(
        monkeypatch):
    monkeypatch.delenv("PMUS_TWO_SIDED_REQ_SCHED", raising=False)
    assert RS.enabled() is False
    assert type(RB.from_env()) is RB.RequestBudget
    monkeypatch.setenv("PMUS_TWO_SIDED_REQ_SCHED", "1")
    assert RS.enabled() and isinstance(RS.from_env(), RS.PriorityBudget)
    # the signed rate itself is the unchanged env limit
    assert RS.from_env().rps == RB.from_env().rps == 1.0


@pytest.mark.parametrize("method,path,prio", [
    ("POST", "/v1/order/abc/cancel", RS.CANCEL),
    ("POST", "/v1/orders/open/cancel", RS.CANCEL),
    ("POST", "/v1/orders/batched/cancel", RS.CANCEL),
    ("POST", "/v1/orders", RS.OPENING),
    ("POST", "/v1/orders/batched", RS.OPENING),
    ("POST", "/v1/order/preview", RS.OPENING),
    ("GET", "/v1/order/abc", RS.STATUS),
    ("GET", "/v1/orders/open", RS.STATUS),
    ("GET", "/v1/portfolio/positions?cursor=x", RS.STATUS),
    ("GET", "/v1/rfqs?status=OPEN", RS.RESEARCH),
])
def test_route_priorities(method, path, prio):
    assert RS.priority_of(method, path) == prio


def test_bucket_is_hard_for_openings_and_status():
    b, c = mk(rps=1.0, burst=4.0)
    sent = 0
    for _ in range(40):
        try:
            b.acquire_route("normal", "POST", "/v1/orders")
            sent += 1
        except RB.BudgetDeferred:
            c.sleep(0.25)
    # over ~10 s at 1/s with a burst of 4 (one token held for cancels)
    assert sent <= 4 + c.t * 1.0 + 1e-6
    assert b.stats["overdraft"] == {"cancel": 0, "status": 0}
    assert b.report()["tokens"] >= 0


def test_one_token_is_held_back_so_a_cancel_never_waits():
    b, c = mk()
    for _ in range(3):
        b.acquire_route("normal", "POST", "/v1/orders")
    with pytest.raises(RB.BudgetDeferred):
        b.acquire_route("normal", "POST", "/v1/orders")   # reserve kept
    t0 = c.t
    b.acquire_route("critical", "POST", "/v1/order/x/cancel")
    assert c.t == t0 and b.stats["overdraft"]["cancel"] == 0


def test_a_cancel_is_never_refused_and_waits_at_most_its_cap():
    b, c = mk(cancel_wait_s=0.5)
    for _ in range(3):
        b.acquire_route("normal", "POST", "/v1/orders")
    waits = []
    for _ in range(6):                       # a burst of six cancels
        t0 = c.t
        b.acquire_route("critical", "POST", "/v1/order/x/cancel")
        waits.append(c.t - t0)
    assert max(waits) <= 0.5 + 0.11
    assert b.stats["by_priority"]["cancel"] == 6
    assert b.stats["overdraft"]["cancel"] >= 1
    # the debt is repaid before any opening is sent
    with pytest.raises(RB.BudgetDeferred):
        b.acquire_route("normal", "POST", "/v1/orders")


def test_status_read_is_never_refused():
    b, c = mk(status_wait_s=2.0)
    for _ in range(40):
        b.acquire_route("critical", "GET", "/v1/order/abc")
    assert b.stats["by_priority"]["status"] == 40
    assert b.stats["deferred_by_priority"]["status"] == 0
    # it waited for tokens instead of overdrawing (rate about 1/s)
    assert c.t >= 30


def test_lane_raises_a_request_but_never_lowers_it():
    b, _c = mk()
    with b.lane("completion", "m1"):
        b.acquire_route("normal", "POST", "/v1/orders")
    with b.lane("cancel", "m1"):
        b.acquire_route("critical", "GET", "/v1/order/abc")
    with b.lane("status", "m1"):
        b.acquire_route("critical", "POST", "/v1/order/abc/cancel")
    assert b.stats["by_priority"]["completion"] == 1
    assert b.stats["by_priority"]["cancel"] == 2
    assert b.stats["by_priority"]["status"] == 0


def _threads(b, c, jobs):
    """Run blocking acquires concurrently on a real clock; returns the
    order in which they were granted."""
    order, lk = [], threading.Lock()

    def run(name, cls, method, path, lane, market):
        try:
            if lane:
                with b.lane(lane, market):
                    b.acquire_route(cls, method, path)
            else:
                b.acquire_route(cls, method, path)
            with lk:
                order.append(name)
        except RB.BudgetDeferred:
            with lk:
                order.append("deferred:" + name)
    ts = [threading.Thread(target=run, args=j) for j in jobs]
    for t in ts:
        t.start()
        import time as _t
        _t.sleep(0.02)                       # arrival order = list order
    for t in ts:
        t.join(10)
    return order


def test_waiting_requests_are_served_by_priority_not_arrival():
    b = RS.PriorityBudget(rps=20.0, burst=1.0, cancel_reserve=0.0,
                          normal_wait_s=5.0, status_wait_s=5.0,
                          opening_wait_s=5.0, cancel_wait_s=5.0,
                          age_step_s=60.0)
    b._tokens = -0.6                         # everyone has to queue
    got = _threads(b, None, [
        ("status", "critical", "GET", "/v1/order/a", None, None),
        ("opening", "normal", "POST", "/v1/orders", "opening", "m1"),
        ("completion", "normal", "POST", "/v1/orders", "completion", "m2"),
        ("cancel", "critical", "POST", "/v1/order/a/cancel", None, None)])
    assert got == ["cancel", "completion", "opening", "status"]


def test_per_market_fairness_among_waiting_openings():
    b = RS.PriorityBudget(rps=20.0, burst=1.0, cancel_reserve=0.0,
                          opening_wait_s=5.0, age_step_s=60.0,
                          fair_min_share=1e9)
    for _ in range(5):                       # market A has used the bucket
        b._used.append((b.clock(), "A", RS.OPENING))
    b._tokens = -0.4
    got = _threads(b, None, [
        ("A", "normal", "POST", "/v1/orders", "opening", "A"),
        ("B", "normal", "POST", "/v1/orders", "opening", "B")])
    assert got == ["B", "A"]


def test_a_market_over_its_share_is_refused_when_the_bucket_is_contended():
    b, c = mk(rps=1.0, burst=4.0, fair_window_s=60.0, fair_min_share=2.0)
    for m in ("B", "C", "D"):                # four markets active
        b._used.append((c.t, m, RS.STATUS))
    for _ in range(16):                      # A is over 60 s x 1/s / 4
        b._used.append((c.t, "A", RS.OPENING))
    b._tokens = 1.9                          # contended (under half full)
    t0 = c.t
    with pytest.raises(RB.BudgetDeferred):
        with b.lane("opening", "A"):
            b.acquire_route("normal", "POST", "/v1/orders")
    assert c.t == t0 and b.stats["fair_deferred"] == 1   # refused at once
    with b.lane("opening", "B"):             # another market: not refused
        b.acquire_route("normal", "POST", "/v1/orders")
    # A's completion and cancel are never subject to the share
    c.sleep(2.0)
    with b.lane("completion", "A"):
        b.acquire_route("normal", "POST", "/v1/orders")
    b.acquire_route("critical", "POST", "/v1/order/x/cancel")
    # with a full bucket nobody is waiting for A: it is not refused
    c.sleep(10.0)
    with b.lane("opening", "A"):
        b.acquire_route("normal", "POST", "/v1/orders")


def test_opening_flood_cannot_starve_completions_cancels_or_status():
    """One market floods openings; over two simulated minutes every cancel
    is sent at once, every completion within its wait, every status read
    within its bound."""
    b, c = mk(rps=1.0, burst=4.0)
    worst = {"cancel": 0.0, "completion": 0.0, "status": 0.0}
    n = {"cancel": 0, "completion": 0, "status": 0, "opening": 0}
    step = 0
    while c.t < 120.0:
        step += 1
        for _ in range(3):
            try:
                with b.lane("opening", "FLOOD"):
                    b.acquire_route("normal", "POST", "/v1/orders")
                n["opening"] += 1
            except RB.BudgetDeferred:
                pass
        t0 = c.t
        if step % 8 == 0:
            b.acquire_route("critical", "POST", "/v1/order/x/cancel")
            worst["cancel"] = max(worst["cancel"], c.t - t0)
            n["cancel"] += 1
        elif step % 8 == 4:
            with b.lane("completion", "OTHER"):
                b.acquire_route("normal", "POST", "/v1/orders")
            worst["completion"] = max(worst["completion"], c.t - t0)
            n["completion"] += 1
        elif step % 2 == 1:
            b.acquire_route("critical", "GET", "/v1/order/y")
            worst["status"] = max(worst["status"], c.t - t0)
            n["status"] += 1
        c.sleep(0.4)
    assert n["cancel"] >= 5 and n["completion"] >= 5 and n["status"] >= 20
    assert worst["cancel"] <= b.cancel_wait_s + 0.11
    assert worst["completion"] <= b.normal_wait_s + 0.11
    assert worst["status"] <= b.status_wait_s + 0.11
    assert b.stats["deferred_by_priority"]["completion"] == 0
    assert b.stats["deferred_by_priority"]["status"] == 0
    assert n["opening"] > 0                  # openings are not starved either
    total = sum(b.stats["by_priority"].values())
    assert total <= 4 + 120.0 * 1.0 + 12     # the bucket held (small debt)


def test_ageing_lifts_a_waiting_status_read_above_newer_openings():
    b = RS.PriorityBudget(rps=20.0, burst=1.0, cancel_reserve=0.0,
                          status_wait_s=5.0, opening_wait_s=5.0,
                          age_step_s=0.05)
    b._tokens = -4.0                         # 0.2 s before anything is sent
    got = _threads(b, None, [
        ("status", "critical", "GET", "/v1/order/a", None, None),
        ("o1", "normal", "POST", "/v1/orders", "opening", "m1"),
        ("o2", "normal", "POST", "/v1/orders", "opening", "m2")])
    assert got[0] == "status" and b.stats["aged"] >= 1


def test_safety_reads_come_first_and_are_deferred_not_overdrawn():
    b, c = mk(safety_wait_s=3.0)
    for _ in range(4):
        b.acquire_route("critical", "POST", "/v1/order/x/cancel")
    t0 = c.t
    with b.safety():
        b.acquire_route("normal", "GET", "/v1/portfolio/activities")
    assert 0.5 <= c.t - t0 <= 3.0
    assert b.stats["by_priority"]["cancel"] == 5      # counted in class 0


def test_research_only_from_spare_budget():
    b, c = mk()
    b.acquire_route("research", "GET", "/v1/rfqs")
    b.acquire_route("research", "GET", "/v1/rfqs")
    with pytest.raises(RB.BudgetDeferred):
        b.acquire_route("research", "GET", "/v1/rfqs")   # reserve reached


def test_cooldown_after_429_lets_only_cancels_and_status_through():
    b, c = mk(cooldown_s=15.0)
    b.note_429()
    b.acquire_route("critical", "POST", "/v1/order/x/cancel")
    b.acquire_route("critical", "GET", "/v1/order/x")
    with pytest.raises(RB.BudgetDeferred):
        b.acquire_route("normal", "POST", "/v1/orders")
    assert b.stats["critical_in_cooldown"] == 2


def test_governed_transport_tells_the_scheduler_the_route():
    class T:
        def __init__(self):
            self.calls = []

        def request(self, method, path, *a, **k):
            self.calls.append((method, path))
            return {}
    b, _c = mk()
    g = RB.GovernedTransport(T(), b)
    g.request("POST", "/v1/order/abc/cancel", {"marketSlug": "m"})
    with RS.lane(g, "completion", "m"):
        g.request("POST", "/v1/orders", {})
    g.request("GET", "/v1/orders/open", budget_class="critical")
    assert b.stats["by_priority"] == {"cancel": 1, "completion": 1,
                                      "opening": 0, "status": 1,
                                      "research": 0}
    # the plain budget is driven exactly as before (no route argument)
    seen = []

    class Plain(RB.RequestBudget):
        def acquire(self, cls):
            seen.append(cls)
    RB.GovernedTransport(T(), Plain()).request("GET", "/v1/order/abc")
    assert seen == ["critical"]
    with RS.lane(RB.GovernedTransport(T(), Plain()), "cancel", "m"):
        pass                                 # a no-op context


# ---- raising the rate safely (29 Nov): every setting neutral by default --
def test_new_settings_are_neutral_by_default(monkeypatch):
    for k in ("PMUS_REQ_SCHED_EMERGENCY_RPS", "PMUS_REQ_SCHED_BACKOFF_RPS",
              "PMUS_REQ_SCHED_ROUTE_CAPS", "PMUS_REQ_SCHED_IP_RPS",
              "PMUS_REQ_SCHED_SHARED_URL", "PMUS_TWO_SIDED_SIGNED_RPS"):
        monkeypatch.delenv(k, raising=False)
    b = RS.from_env()
    assert b.rps == 1.0 and b.rate() == 1.0 and b.slow() is None
    assert b.emergency_rps == 0 and b.backoff_rps is None
    assert b.route_caps == {} and b.ip_rps == 0 and not b.shared_required
    import inspect
    assert 'f("PMUS_TWO_SIDED_SIGNED_RPS", "1.0")' in inspect.getsource(RS)
    assert 'f("PMUS_TWO_SIDED_SIGNED_RPS", "1.0")' in inspect.getsource(RB)


@pytest.mark.parametrize("rps", [2.0, 5.0, 10.0])
def test_openings_can_never_consume_the_emergency_bucket(rps):
    """Whatever the main rate, a flood of openings, completions and status
    reads leaves the reserved bucket full, and a burst of cancels larger
    than the main bucket is sent at once from it."""
    b, c = mk(rps=rps, burst=2 * rps, emergency_rps=2.0, emergency_burst=8.0)
    for _ in range(400):
        for cls, m, p, ln in (("normal", "POST", "/v1/orders", "opening"),
                              ("normal", "POST", "/v1/orders", "completion"),
                              ("critical", "GET", "/v1/order/a", None)):
            try:
                if ln:
                    with b.lane(ln, "M"):
                        b.acquire_route(cls, m, p)
                else:
                    b.acquire_route(cls, m, p)
            except RB.BudgetDeferred:
                pass
        c.sleep(0.01)
    assert b.report()["emergency_tokens"] == 8.0      # untouched
    assert b.stats["emergency_used"] == 0
    b._tokens = 0.0                                   # main bucket empty
    t0 = c.t
    for _ in range(8):
        b.acquire_route("critical", "POST", "/v1/order/x/cancel")
    assert c.t == t0 and b.stats["emergency_used"] == 8
    assert b.stats["overdraft"]["cancel"] == 0
    with b.safety():                                  # safety reads too
        c.sleep(0.5)
        b.acquire_route("normal", "GET", "/v1/portfolio/activities")
    assert b.stats["emergency_used"] == 9


def test_a_429_backs_the_main_bucket_off_to_one_a_second():
    b, c = mk(rps=5.0, burst=10.0, cooldown_s=15.0, backoff_rps=1.0,
              backoff_s=900.0, emergency_rps=2.0)
    assert b.rate() == 5.0
    b.note_429()
    assert b.slow() == "http_429" and b.rate() == 1.0
    assert b.report()["tokens"] <= 1.0                # nothing saved up
    with pytest.raises(RB.BudgetDeferred):            # cool-down: no opening
        b.acquire_route("normal", "POST", "/v1/orders")
    b.acquire_route("critical", "POST", "/v1/order/x/cancel")   # still sent
    c.sleep(20.0)                                     # cool-down over
    sent, t0 = 0, c.t
    while c.t - t0 < 60.0:
        try:
            b.acquire_route("normal", "POST", "/v1/orders")
            sent += 1
        except RB.BudgetDeferred:
            c.sleep(0.2)
    assert sent <= 60 * 1.0 + 10 + 1                  # ~1/s, not 5/s
    c.sleep(400.0)
    b.note_429()                                      # another: clock restarts
    c.sleep(600.0)
    assert b.rate() == 1.0
    c.sleep(400.0)
    assert b.slow() is None and b.rate() == 5.0       # 915 s after the last
    assert b.stats["backoffs"] == 1                   # one episode, extended


def test_without_the_backoff_setting_a_429_only_cools_down_as_before():
    b, c = mk(rps=5.0, burst=10.0, cooldown_s=15.0)
    b.note_429()
    assert b.rate() == 5.0 and b.cooling()
    c.sleep(16.0)
    assert not b.cooling()


def test_route_caps_hold_openings_but_never_a_cancel():
    b, c = mk(rps=10.0, burst=20.0,
              route_caps={"POST /v1/orders": 1.0, "GET /v1/order/:id": 2.0,
                          "POST /v1/order/:id/cancel": 0.5})
    sent, t0 = 0, c.t
    while c.t - t0 < 30.0:
        try:
            b.acquire_route("normal", "POST", "/v1/orders")
            sent += 1
        except RB.BudgetDeferred:
            pass
        c.sleep(0.05)
    assert sent <= 2 + 30 * 1.0 + 1                   # capped at 1/s of 10/s
    assert b.stats["route_capped"]["POST /v1/orders"] > 0
    t1 = c.t
    for _ in range(15):                               # cancels: no cap
        b.acquire_route("critical", "POST", "/v1/order/x/cancel")
    assert c.t == t1
    # a status read waits inside its cap but is never refused
    n0 = b.stats["by_priority"]["status"]
    for _ in range(12):
        b.acquire_route("critical", "GET", "/v1/order/abc")
    assert b.stats["by_priority"]["status"] == n0 + 12
    assert b.stats["deferred_by_priority"]["status"] == 0


def test_route_caps_parse_and_ignore_garbage():
    assert RS.parse_route_caps(
        "POST /v1/orders=1, GET /v1/order/:id=2.5,bad,x=0,y=abc") == {
        "POST /v1/orders": 1.0, "GET /v1/order/:id": 2.5}
    assert RS.parse_route_caps("") == {}


def test_ip_budget_counts_public_reads_and_withholds_only_openings():
    b, c = mk(rps=10.0, burst=20.0, ip_rps=15.0, ip_burst=30.0,
              ip_reserve=0.2)
    b.note_public(60)                                 # a burst of book reads
    assert b.report()["ip_tokens"] == -30.0           # floored at -burst
    with pytest.raises(RB.BudgetDeferred):
        b.acquire_route("normal", "POST", "/v1/orders")
    assert b.stats["ip_withheld"] == 1
    t0 = c.t
    b.acquire_route("critical", "POST", "/v1/order/x/cancel")   # never held
    b.acquire_route("critical", "GET", "/v1/order/x")
    assert c.t == t0
    c.sleep(3.0)                                      # 45 tokens back
    b.acquire_route("normal", "POST", "/v1/orders")
    assert b.stats["ip_public"] == 60
    off, _c = mk()
    off.note_public(1000)                             # off: a no-op
    off.acquire_route("normal", "POST", "/v1/orders")


def test_shared_state_slows_this_lane_and_stale_state_fails_to_slow_rate():
    b, c = mk(rps=5.0, burst=10.0, backoff_rps=1.0, shared_required=True,
              shared_max_age_s=30.0)
    assert b.slow() == "shared_state_stale" and b.rate() == 1.0
    b.set_shared({"cooling": False, "rps_cap": None})
    assert b.slow() is None and b.rate() == 5.0
    b.set_shared({"cooling": False, "rps_cap": 2.0})  # this lane's share
    assert b.rate() == 2.0
    b.set_shared({"cooling": True, "rps_cap": 2.0})   # another service's 429
    assert b.slow() == "shared_429" and b.rate() == 1.0
    b.set_shared({"cooling": False, "rps_cap": None})
    c.sleep(31.0)                                     # the reader died
    assert b.slow() == "shared_state_stale" and b.rate() == 1.0
    b.set_shared(None)                                # unreadable
    assert b.rate() == 1.0
    # not configured: no shared document is needed
    free, _c = mk(rps=5.0, burst=10.0)
    assert free.rate() == 5.0


def test_shared_document_shape():
    now = 1000.0
    assert RS.shared_state({"cooling_until_utc": 1010, "rps_cap":
                            {"sports": 2}}, "sports", now) == \
        {"cooling": True, "rps_cap": 2.0}
    assert RS.shared_state({"cooling_until_utc": 990}, "sports", now) == \
        {"cooling": False, "rps_cap": None}
    assert RS.shared_state("nope") is None
    assert RS.shared_state({"cooling_until_utc": "x"}) is None


@pytest.mark.parametrize("rps", [1.0, 2.0, 5.0, 10.0])
def test_bucket_is_still_hard_at_every_rate(rps):
    b, c = mk(rps=rps, burst=4.0)
    sent, t0 = 0, c.t
    while c.t - t0 < 20.0:
        try:
            b.acquire_route("normal", "POST", "/v1/orders")
            sent += 1
        except RB.BudgetDeferred:
            c.sleep(0.02)
    assert sent <= 4 + (c.t - t0) * rps + 1
    assert b.report()["tokens"] >= 0


# ---- atomic placement reservation (review finding: opening starvation) ---
def test_atomic_place_is_off_by_default_and_placement_is_then_a_lane(
        monkeypatch):
    monkeypatch.delenv("PMUS_REQ_SCHED_ATOMIC_PLACE", raising=False)
    assert RS.atomic_place() is False
    b, _c = mk()

    class T:
        budget = b
    with RS.placement(T, "opening", "m", n=2):
        assert getattr(b._tl, "seq_left", 0) == 0     # nothing reserved
        b.acquire_route("normal", "POST", "/v1/order/preview")
    assert b.stats["sequences"] == 0
    monkeypatch.setenv("PMUS_REQ_SCHED_ATOMIC_PLACE", "1")
    with RS.placement(T, "opening", "m", n=2):
        assert b._tl.seq_left == 2
    assert b.stats["sequences"] == 1 and b.stats["sequence_returned"] == 2
    # a plain budget (or no budget) is untouched either way
    with RS.placement(type("P", (), {"budget": RB.RequestBudget()}),
                      "opening", "m"):
        pass
    with RS.placement(None, "opening", "m"):
        pass


def test_sequence_takes_all_tokens_at_once_or_sends_nothing():
    b, c = mk(rps=1.0, burst=4.0)
    with b.sequence(2, "opening", "m"):
        assert b.report()["tokens"] == 2.0            # both taken up front
        b.acquire_route("normal", "POST", "/v1/order/preview")
        b.acquire_route("normal", "POST", "/v1/orders")
        assert b.report()["tokens"] == 2.0            # no further draw
    assert b.stats["by_priority"]["opening"] == 2
    # 2 tokens left, 1 reserved for cancels: a second sequence needs 3
    t0 = c.t
    with b.sequence(2, "opening", "m"):
        waited = c.t - t0
        b.acquire_route("normal", "POST", "/v1/order/preview")
        b.acquire_route("normal", "POST", "/v1/orders")
    assert 0.9 <= waited <= 1.2                       # one bounded wait
    assert b.stats["sequence_deferred"] == 0
    # when it cannot be had inside the bound: refused BEFORE any request
    b._tokens = 0.0
    sent0 = dict(b.stats["by_priority"])
    with pytest.raises(RB.BudgetDeferred):
        with b.sequence(2, "opening", "m"):
            raise AssertionError("must not enter")
    assert b.stats["by_priority"] == sent0            # no preview went out
    assert b.stats["sequence_deferred"] == 1


def test_no_preview_is_ever_sent_without_the_order_being_budgeted():
    """The starvation case, request by request: other traffic leaves the
    bucket two tokens (one is the cancel reserve). One token at a time the
    preview goes out and its order is refused 0.5 s later; with the
    sequence the pair is sent together or not at all."""
    def run(atomic):
        b, c = mk(rps=1.0, burst=4.0)
        wasted = placed = previews = 0
        for _ in range(50):
            b._tokens = 2.0
            b._last = c.t
            try:
                if atomic:
                    with b.sequence(2, "opening", "m"):
                        b.acquire_route("normal", "POST",
                                        "/v1/order/preview")
                        previews += 1
                        b.acquire_route("normal", "POST", "/v1/orders")
                    placed += 1
                else:
                    with b.lane("opening", "m"):
                        b.acquire_route("normal", "POST",
                                        "/v1/order/preview")
                        previews += 1
                        try:
                            b.acquire_route("normal", "POST", "/v1/orders")
                            placed += 1
                        except RB.BudgetDeferred:
                            wasted += 1
            except RB.BudgetDeferred:
                pass
        return placed, wasted, previews
    assert run(False) == (0, 50, 50)          # every preview wasted
    assert run(True) == (50, 0, 50)           # every preview has its order


def test_cancels_and_safety_reads_still_preempt_a_reserved_sequence():
    b, c = mk(rps=1.0, burst=4.0)
    with b.sequence(2, "opening", "m"):
        assert b.report()["tokens"] == 2.0
        t0 = c.t
        b.acquire_route("critical", "POST", "/v1/order/x/cancel")
        assert c.t == t0                              # the reserve token
        with b.lane("cancel", "m"):
            b.acquire_route("critical", "GET", "/v1/order/x")
        b.acquire_route("normal", "POST", "/v1/order/preview")
        b.acquire_route("normal", "POST", "/v1/orders")
    assert b.stats["by_priority"]["cancel"] == 2
    assert b.stats["overdraft"]["cancel"] == 0
    # a sequence never takes the reserve: with 2 tokens it must wait
    b._tokens = 2.0
    t1 = c.t
    with b.sequence(2, "completion", "m"):
        assert c.t - t1 >= 0.9
    # a request that is not a placement does not use the reservation
    b._tokens = 4.0
    with b.sequence(2, "opening", "m"):
        b.acquire_route("critical", "GET", "/v1/order/x")
        assert b._tl.seq_left == 2


def test_unused_sequence_tokens_are_returned_and_nesting_is_one_reservation():
    b, _c = mk()
    with b.sequence(2, "opening", "m"):
        b.acquire_route("normal", "POST", "/v1/order/preview")
        # the venue refused the preview: the order is never sent
    assert b.report()["tokens"] == 3.0 and b.stats["sequence_returned"] == 1
    with b.sequence(2, "opening", "m"):
        with b.sequence(2, "opening", "m"):           # nested: no new take
            b.acquire_route("normal", "POST", "/v1/order/preview")
        b.acquire_route("normal", "POST", "/v1/orders")
    assert b.stats["sequences"] == 2


def test_waiting_completion_sequence_is_served_before_an_opening_sequence():
    b = RS.PriorityBudget(rps=20.0, burst=4.0, cancel_reserve=1.0,
                          sequence_wait_s=5.0, age_step_s=60.0)
    b._tokens = -1.0
    order, lk = [], threading.Lock()

    def run(kind):
        with b.sequence(2, kind, kind):
            with lk:
                order.append(kind)
            b.acquire_route("normal", "POST", "/v1/order/preview")
            b.acquire_route("normal", "POST", "/v1/orders")
    ts = [threading.Thread(target=run, args=(k,))
          for k in ("opening", "completion")]
    import time as _t
    for t in ts:
        t.start()
        _t.sleep(0.02)
    for t in ts:
        t.join(10)
    assert order == ["completion", "opening"]


def test_sequence_respects_cooldown_fairness_and_the_ip_reserve():
    b, c = mk(cooldown_s=15.0)
    b.note_429()
    with pytest.raises(RB.BudgetDeferred):
        with b.sequence(2, "opening", "m"):
            pass
    b2, c2 = mk(rps=10.0, burst=20.0, ip_rps=15.0, ip_burst=30.0)
    b2.note_public(60)
    with pytest.raises(RB.BudgetDeferred):
        with b2.sequence(2, "opening", "m"):
            pass
    with b2.sequence(2, "completion", "m"):           # never held by the IP
        pass


def test_simulation_reproduces_the_starvation_and_the_fix():
    """The review's finding on the loop's own traffic at four markets
    (analysis/l5/sports/throughput/scheduler_sim.py; budget only, fake
    clock): scheduler defaults starve placements and waste previews; the
    atomic reservation restores the plain budget's placement rate with no
    wasted preview, cancels still unwaited."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "scheduler_sim", "analysis/l5/sports/throughput/scheduler_sim.py")
    sim = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sim)
    plain = sim.simulate("plain", {}, 4, hours=0.5)
    dflt = sim.simulate("sched", {}, 4, hours=0.5)
    atom = sim.simulate("atomic", {}, 4, hours=0.5)
    assert plain["placements_per_pass"] > 0.9
    assert dflt["placements_per_pass"] < 0.4          # the finding
    assert dflt["wasted_previews_per_100_passes"] > 100
    assert atom["wasted_previews_per_100_passes"] == 0
    assert atom["placements_per_pass"] >= 0.9 * plain["placements_per_pass"]
    assert atom["cancel_wait_s_max"] == 0
    assert atom["completion_latency_s_p90"] <= 3.5
    assert atom["sent_rps"] <= 1.01


# ---- adaptive ceiling (PMUS_REQ_SCHED_ADAPTIVE, default off): a source
# address that may be shared with unknown tenants
def test_adaptive_is_off_by_default_and_a_429_then_changes_no_rate(
        monkeypatch):
    for k in ("PMUS_REQ_SCHED_ADAPTIVE", "PMUS_REQ_SCHED_BACKOFF_RPS"):
        monkeypatch.delenv(k, raising=False)
    b = RS.from_env()
    assert b.adaptive is False
    b.note_429()
    assert b.rate() == b.rps == 1.0 and b.stats["adaptive_cuts"] == 0
    assert "adaptive_ceiling_rps" not in b.report()
    monkeypatch.setenv("PMUS_REQ_SCHED_ADAPTIVE", "1")
    assert RS.from_env().adaptive is True


def test_adaptive_halves_on_a_429_once_per_cooldown_down_to_the_floor():
    b, c = mk(rps=2.0, adaptive=True, cooldown_s=15.0)
    b.note_429()
    b.note_429()                      # same burst of refusals: one cut
    assert b.rate() == 1.0 and b.stats["adaptive_cuts"] == 1
    c.t += 15
    b.note_429()
    assert b.rate() == 0.5
    for _ in range(6):
        c.t += 15
        b.note_429()
    assert b.rate() == 0.25 == b.adaptive_floor_rps
    assert b.report()["adaptive_ceiling_rps"] == 0.25


def test_adaptive_steps_back_up_only_after_quiet_and_never_above_the_rate():
    b, c = mk(rps=1.0, adaptive=True, cooldown_s=15.0,
              adaptive_recover_s=300.0, adaptive_step_rps=0.25)
    b.note_429()
    assert b.rate() == 0.5
    c.t += 299
    assert b.rate() == 0.5
    c.t += 1
    assert b.rate() == 0.75
    c.t += 200
    b.note_429()                      # a refusal restarts the quiet clock
    assert b.rate() == 0.375
    c.t += 299
    assert b.rate() == 0.375
    c.t += 10_000
    assert b.rate() == 1.0 and b.ceiling() is None
    assert b.stats["adaptive_steps_up"] >= 3


def test_adaptive_never_slows_a_cancel_and_drops_saved_tokens():
    b, c = mk(rps=2.0, burst=8.0, adaptive=True, emergency_rps=1.0,
              emergency_burst=4.0, cooldown_s=15.0)
    c.t += 60
    b.note_429()
    assert b.report()["tokens"] <= 1.0
    t0 = c.t
    for _ in range(4):
        b.acquire_route("normal", "POST", "/v1/order/abc/cancel")
    assert c.t - t0 <= 0.5 * 4        # each within its own wait cap
    assert b.stats["by_priority"]["cancel"] == 4


def test_adaptive_with_a_floor_above_the_rate_never_raises_it():
    b, c = mk(rps=0.2, adaptive=True, adaptive_floor_rps=0.25)
    b.note_429()
    assert b.rate() <= 0.2
