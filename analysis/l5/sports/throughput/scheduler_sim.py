"""Signed-request scheduler under the trading loop's own traffic: placements
per pass, wasted previews, deferrals, completion and cancel latency, for the
plain budget and each scheduler configuration, at 4 and 8 markets.

A SIMULATION OF THE BUDGET ONLY (fake clock, no venue, no orders, no
money). The loop: one pass every LOOP_S = 5 s (later if the pass before
ran long); per market per pass an exact status read of its resting order
with probability P_READ, a reprice with probability P_REPRICE (cancel +
its final-state read, then the market wants a new opening), a completion
with probability P_COMPLETE; a market that wants a placement keeps wanting
it until one is sent. The open-order list is read every 4 s and the account
(two reads) every 20 s. Every signed request takes RT seconds on the wire.
A placement is preview then order; "wasted preview" = the preview was sent
and the order was then refused by the budget. P_REPRICE is set so the plain
budget makes about 1.2 placements a pass at four markets (the review's
figure for it).

    python3 analysis/l5/sports/throughput/scheduler_sim.py
"""
import random
import statistics
import sys
sys.path.insert(0, '.')
from src import pmus_request_budget as RB  # noqa: E402
from src import pmus_request_scheduler as RS  # noqa: E402

LOOP_S, RT = 5.0, 0.15
P_READ, P_REPRICE, P_COMPLETE = 0.5, 0.33, 0.04
MODES = {
    "plain budget 1/s": ("plain", {}),
    "scheduler 1/s, defaults": ("sched", {}),
    "scheduler 1/s + atomic reservation": ("atomic", {}),
    "scheduler 1/s + OPENING_WAIT_S=1.5": ("sched", {"opening_wait_s": 1.5}),
    "scheduler 2/s + emergency 1/s + back-off 1/s": (
        "sched", {"rps": 2.0, "emergency_rps": 1.0, "emergency_burst": 4.0,
                  "backoff_rps": 1.0}),
    "scheduler 2/s + emergency + back-off + atomic": (
        "atomic", {"rps": 2.0, "emergency_rps": 1.0, "emergency_burst": 4.0,
                   "backoff_rps": 1.0}),
    "scheduler 1/s + atomic, no preview (1 token)": ("atomic1", {}),
}


class Clock:
    def __init__(self):
        self.t = 0.0

    def clock(self):
        return self.t

    def sleep(self, d):
        self.t += d


def simulate(mode, kw, markets, hours=2.0, seed=11):
    c = Clock()
    rnd = random.Random(seed)
    if mode == "plain":
        b = RB.RequestBudget(clock=c.clock, sleep=c.sleep)
    else:
        b = RS.PriorityBudget(clock=c.clock, sleep=c.sleep, **kw)
    plain = mode == "plain"
    st = {"passes": 0, "placed": 0, "wasted_previews": 0, "deferrals": 0,
          "completions": 0, "cancels": 0}
    comp_lat, cancel_lat, pass_len, cancel_path = [], [], [], []

    def send(cls, method, path, lane=None, mkt=None):
        """One signed request through the budget; returns seconds waited.
        Raises BudgetDeferred when refused."""
        t0 = c.t
        if plain:
            b.acquire(cls)
        elif lane:
            with b.lane(lane, mkt):
                b.acquire_route(cls, method, path)
        else:
            b.acquire_route(cls, method, path)
        w = c.t - t0
        c.t += RT
        return w

    def place(kind, mkt):
        n = 1 if mode == "atomic1" else 2
        try:
            if mode in ("atomic", "atomic1"):
                with b.sequence(n, kind, mkt):
                    if n == 2:
                        b.acquire_route("normal", "POST", "/v1/order/preview")
                        c.t += RT
                    b.acquire_route("normal", "POST", "/v1/orders")
                    c.t += RT
                return True
            send("normal", "POST", "/v1/order/preview", kind, mkt)
        except RB.BudgetDeferred:
            st["deferrals"] += 1
            return False
        try:
            send("normal", "POST", "/v1/orders", kind, mkt)
            return True
        except RB.BudgetDeferred:
            st["deferrals"] += 1
            st["wasted_previews"] += 1
            return False

    want_open = {m: 0.0 for m in range(markets)}       # wanted since
    want_comp = {}
    resting = set()
    new_orders = []
    tick, last_list, last_acct = 0.0, -1e9, -1e9
    while c.t < hours * 3600:
        c.t = max(c.t, tick)
        tick += LOOP_S
        p0 = c.t
        st["passes"] += 1
        if c.t - last_acct >= 20.0:
            last_acct = c.t
            for path in ("/v1/portfolio/positions", "/v1/orders/open"):
                try:
                    send("normal", "GET", path)
                except RB.BudgetDeferred:
                    pass
        for _ in range(len(new_orders)):                # read new orders
            send("critical", "GET", "/v1/order/x", None, new_orders.pop())
        for m in range(markets):
            if c.t - last_list >= 4.0:
                last_list = c.t
                send("critical", "GET", "/v1/orders/open")
            if m in resting and rnd.random() < P_READ:
                send("critical", "GET", "/v1/order/x", None, m)
            if m in resting and rnd.random() < P_REPRICE:
                w1 = send("critical", "POST", "/v1/order/x/cancel",
                          "cancel", m)
                w2 = send("critical", "GET", "/v1/order/x", "cancel", m)
                cancel_lat.append(w1)
                cancel_path.append(w1 + w2)
                st["cancels"] += 1
                resting.discard(m)
                want_open[m] = c.t
            if m not in want_comp and rnd.random() < P_COMPLETE:
                want_comp[m] = c.t
            if m in want_comp and place("completion", m):
                comp_lat.append(c.t - want_comp.pop(m))
                st["completions"] += 1
                st["placed"] += 1
                new_orders.append(m)
            if m in want_open and place("opening", m):
                want_open.pop(m)
                resting.add(m)
                st["placed"] += 1
                new_orders.append(m)
        pass_len.append(c.t - p0)
    rep = b.report()
    od = rep.get("overdraft") or {}
    return {
        "placements_per_pass": round(st["placed"] / st["passes"], 2),
        "wasted_previews_per_100_passes":
            round(100.0 * st["wasted_previews"] / st["passes"], 1),
        "deferrals_per_100_passes":
            round(100.0 * st["deferrals"] / st["passes"], 1),
        "completion_latency_s_median": round(statistics.median(comp_lat), 2)
        if comp_lat else None,
        "completion_latency_s_p90": round(sorted(comp_lat)[
            int(0.9 * (len(comp_lat) - 1))], 2) if comp_lat else None,
        "cancel_wait_s_max": round(max(cancel_lat), 2) if cancel_lat
        else None,
        "cancel_wait_s_mean": round(statistics.mean(cancel_lat), 3)
        if cancel_lat else None,
        "cancel_plus_read_wait_s_mean":
            round(statistics.mean(cancel_path), 3) if cancel_path else None,
        "cancel_plus_read_wait_s_max": round(max(cancel_path), 2)
        if cancel_path else None,
        "pass_s_mean": round(statistics.mean(pass_len), 2),
        "sent_rps": rep["sent_rps"],
        "cancel_overdrafts": od.get("cancel", 0),
        "status_overdrafts": od.get("status", 0),
        "passes": st["passes"]}


def main():
    out = {}
    for n in (4, 8):
        print("\n%d markets (2 simulated hours)" % n)
        print("| configuration | placements / pass | wasted previews / 100 "
              "passes | deferrals / 100 passes | completion latency s "
              "median / p90 | cancel wait s max; cancel + final read wait s "
              "mean / max | pass s | sent "
              "req/s | cancel / status overdrafts |")
        print("|---|---|---|---|---|---|---|---|---|")
        for name, (mode, kw) in MODES.items():
            r = simulate(mode, kw, n)
            out["%d|%s" % (n, name)] = r
            print("| %s | %.2f | %.1f | %.1f | %s / %s | %.2f; %.2f / %.2f "
                  "| %.2f | %.2f | %d / %d |" % (
                      name, r["placements_per_pass"],
                      r["wasted_previews_per_100_passes"],
                      r["deferrals_per_100_passes"],
                      r["completion_latency_s_median"],
                      r["completion_latency_s_p90"],
                      r["cancel_wait_s_max"] or 0.0,
                      r["cancel_plus_read_wait_s_mean"] or 0.0,
                      r["cancel_plus_read_wait_s_max"] or 0.0,
                      r["pass_s_mean"], r["sent_rps"],
                      r["cancel_overdrafts"], r["status_overdrafts"]))
    return out


if __name__ == "__main__":
    main()
