"""Boundary-latency harness: the post-boundary report reads of a window,
paced by the REAL `RateLimiter` (1.5 rps, burst 4) on a virtual clock,
against a fake venue with a fixed round-trip. Before = every order read
back by `fees()`; after = terminal-read evidence reused.

Run `python -m tests.test_l5_btc5m_start_latency_harness` for the table.
"""
from __future__ import annotations

from types import SimpleNamespace

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R
from src.l5_pmus_transport import RateLimiter

M = "cpc-btc-updown-5m-2026-12-04-1510z"
RTT_S = 0.25
#: today's windows and their order counts (from L5_BTC5M_SESSION_REPORT)
WINDOWS = (("1405z", 30), ("1505z", 28), ("1510z", 44), ("1515z", 9),
           ("1520z", 21))
#: non-fee venue GETs after the boundary in `Session.run` + the loop:
#: reconcile positions, settle (one attempt), recon_after positions,
#: reconcile_pending settlement for the window.
OTHER_GETS = 4


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, s)


class PacedVenue:
    def __init__(self, clock):
        self.clock = clock
        self.lim = RateLimiter(rps=1.5, burst=4.0, now_fn=clock.now,
                               sleep_fn=clock.sleep)
        self.order_gets = 0
        self.gets = 0

    def _get(self):
        self.lim.before(write=False)
        self.clock.sleep(RTT_S)
        self.lim.on_success()
        self.gets += 1

    def order(self, vid):
        self._get()
        self.order_gets += 1
        return {"commissionNotionalTotalCollected": {"value": "0.0100"}}


def rows(n, evidence):
    out = {}
    for i in range(n):
        r = {"venue_order_id": "V%03d" % i, "market": M,
             "state": X.FILLED if i % 2 else X.CANCELLED,
             "venue_fees": "0.0100"}
        if evidence:
            r["venue_fees_terminal"] = "0.0100"
        out["c%03d" % i] = r
    return out


def measure(n, evidence):
    clock = Clock()
    v = PacedVenue(clock)
    for _ in range(OTHER_GETS - 1):     # reconcile, settle, recon_after
        v._get()
    fees = R.Session.fees(SimpleNamespace(
        market=M, t=v, ex=SimpleNamespace(orders=lambda: rows(n, evidence))))
    v._get()                            # reconcile_pending
    assert fees["complete"]
    return clock.t, v.order_gets, v.gets


def table():
    out = []
    for w, n in WINDOWS:
        tb, ob, gb = measure(n, evidence=False)
        ta, oa, ga = measure(n, evidence=True)
        out.append((w, n, tb, ob, gb, ta, oa, ga))
    return out


def test_after_is_independent_of_order_count_and_saves_every_order_get():
    for w, n, tb, ob, gb, ta, oa, ga in table():
        assert ob == n and oa == 0
        assert gb - ga == n
        assert ta < 2.0 < tb or n == 0


if __name__ == "__main__":       # pragma: no cover
    print("| window | orders | before s | before /v1/order | before GETs "
          "| after s | after /v1/order | after GETs |")
    print("|---|---|---|---|---|---|---|---|")
    for w, n, tb, ob, gb, ta, oa, ga in table():
        print("| %s | %d | %.1f | %d | %d | %.1f | %d | %d |"
              % (w, n, tb, ob, gb, ta, oa, ga))
