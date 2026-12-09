"""A small multi-market world for the brain's market-allocation tests: the
REAL Engine (select -> _try_select -> step_market -> _rn1_step ->
_rn1_best_bid_ladder -> place -> final_gate) on a fake venue with one book
per market and a clock the test moves. No network, no orders, no money."""
import json
from decimal import Decimal as D

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_two_sided import FakeVenue


class Clock:
    """time.time() / monotonic() the test controls (they do not advance on
    their own); everything else is the real module."""

    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def time(self):
        return self.t

    def monotonic(self):
        return self.t - 1_700_000_000.0

    # The engine's wall-clock BUDGETS (L5_BRAIN_BUDGET_MS = 25 ms in
    # _l5_brain_resolve and the plan reward, REWARD_LEDGER_BUDGET_MS) read
    # perf_counter(). Left on the real clock, a slow or loaded machine
    # crossed them, the brain resolved fewer decisions in that pass, and
    # the scenario's outcome depended on CPU load (flaky
    # test_live_event_counts_one_observation_and_is_inventory_aware).
    # Frozen here: a pass takes 0 ms of test time, so every budget is met
    # deterministically. The budgets themselves are unchanged.
    def perf_counter(self):
        return self.t - 1_700_000_000.0

    def thread_time(self):
        return 0.0

    def sleep(self, s):
        self.t += s

    def __getattr__(self, n):
        import time as _t
        return getattr(_t, n)


class Venue(FakeVenue):
    def __init__(self, books):
        super().__init__()
        self.books = dict(books)
        self.states = {}
        self.cancels = []

    def bbo(self, slug):
        b = self.books.get(slug)
        return None if b is None else {"bid": b[0], "ask": b[1]}

    def cancel(self, oid):
        self.cancels.append(oid)
        return super().cancel(oid)


def prob(p, half="0.01"):
    p, h = D(str(p)), D(str(half))
    return {"p": p, "lo": p - h, "hi": p + h, "source": "intl"}


def build(monkeypatch, tmp_path, books, fairs, slots=3, flags=(),
          stop=None):
    """(engine, venue, clock, world). `books` {slug: (bid, ask)}, `fairs`
    {slug: YES probability}; `flags` any of "brain", "act", "alloc"."""
    cl = Clock()
    monkeypatch.setattr(M, "time", cl)
    monkeypatch.setenv(M.ENABLED_ENV, "YES")
    monkeypatch.delenv(M.SUBMISSION_LOCK_ENV, raising=False)
    for k, v_ in (("TOTAL_CAP", D("200")), ("SLATE", "both"),
                  ("MAX_MARKETS", slots), ("MAX_TRACKED", 2 * slots + 2),
                  ("BEST_BID_MODE", True), ("BEST_BID_LEVELS", (0, 1, 2, 3)),
                  ("BEST_BID_AS_USD", D("0.01")),
                  ("BEST_BID_MIN_EDGE_USD", D("0.01")),
                  ("BEST_BID_MAX_QTY", 2), ("RN1_RESELECT", True),
                  ("RN1_SLOTS_COUNT_INVENTORY", False),
                  ("RN1_SELECT_NO_CHURN", True),     # as in production
                  ("RN1_OPEN_PACE_PER_MIN", 0), ("REWARD_LEDGER", False),
                  ("RN1_JOINT_EXPOSURE", True),
                  ("L5_BRAIN_ACT", "act" in flags),
                  ("L5_BRAIN_ALLOC", "alloc" in flags),
                  ("L5_BRAIN_ALLOC_OBSERVE_SELECT", True),
                  ("L5_BRAIN_ALLOC_OBSERVE_S", 0.0),   # every pass
                  # the scenarios were written at the ASSUMED request
                  # price; the measured default is tested on its own
                  ("L5_BRAIN_ALLOC_REQ_COST_USD", 0.0005),
                  ("L5_BRAIN_ALLOC_S", 0.0), ("L5_BRAIN_LOG_S", 0.0)):
        monkeypatch.setattr(M, k, v_, raising=False)
    for k, v_ in (("ON", True), ("EDGE_GATE", False), ("QTY", D("2")),
                  ("PAIR_CAP", D("0.97")), ("PER_MARKET_USD", D("12")),
                  ("RESIDUAL_CAP_USD", D("10")),
                  ("TOTAL_SPEND_USD", D("150")),
                  ("TOTAL_UNMATCHED_USD", D("20"))):
        monkeypatch.setattr(R, k, v_)
    if stop is not None:
        monkeypatch.setattr(M, "PILOT_LOSS_USD", D(str(stop)))
        monkeypatch.setattr(M, "RN1_LOSS_STOP_COUNTS_RESTING", True)
        monkeypatch.setattr(M, "PILOT_METER_MAX_AGE_S", 1e12,
                            raising=False)
    if "brain" in flags:
        monkeypatch.setenv("PMUS_L5_BRAIN", "1")
    else:
        monkeypatch.delenv("PMUS_L5_BRAIN", raising=False)
    v = Venue(books)
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    e.guard = None
    e.since = None
    if stop is not None:
        e._pilot = {"realized_net_usd": "0", "open_residual_worst_usd": "0",
                    "unconfirmed": []}
        e._pilot_at = cl.monotonic() + 10 ** 9
    w = {"fairs": {s: prob(p) for s, p in fairs.items()}}
    monkeypatch.setattr(e, "rn1_directional_prob",
                        lambda slug: w["fairs"].get(slug))
    monkeypatch.setattr(e, "rn1_tf_peek_fair", lambda slug: (
        w["fairs"][slug]["p"] if w["fairs"].get(slug) else None))
    monkeypatch.setattr(e, "intl_fair", lambda slug: (
        w["fairs"][slug]["p"] if w["fairs"].get(slug) else None))
    e.slate_targets = lambda: [
        {"slug": s, "market_meta": {"bestBidQuote": str(b),
                                    "bestAskQuote": str(a)}}
        for s, (b, a) in v.books.items()]
    e.reward_programs = lambda slugs: {}
    return e, v, cl, w


def tick(e, v, cl, n=1, dt=10.0):
    """n loop passes: select, then one pass of every active market."""
    for _ in range(n):
        e.select(v.account())
        for s in list(e.active()):
            e.step_market(s)
        cl.t += dt


def resting(v, slug=None):
    return sorted((o["slug"], o["side"], str(o["px"]), str(o["qty"]))
                  for o in v.orders.values()
                  if o["open"] and slug in (None, o["slug"]))


def stream(v):
    """Every order sent and every cancel, in order."""
    return [(oid, o["slug"], o["side"], str(o["px"]), str(o["qty"]))
            for oid, o in v.orders.items()], list(v.cancels)


def lines(capsys, kind):
    return [json.loads(ln.split(" ", 1)[1]) for ln in
            capsys.readouterr().out.splitlines()
            if ('"kind":"%s"' % kind) in ln]


def fill(e, v, oid, qty=None):
    """The venue fills (part of) a resting order; the next pass sees it."""
    o = v.orders[oid]
    q = D(str(o["qty"])) if qty is None else D(str(qty))
    o["filled"] = q
    if q >= D(str(o["qty"])):
        o["open"] = False


def hold(e, v, slug, side, qty, px, t, brain=True, settle=None, done=False):
    """A position the book already holds (bought earlier by this bot),
    with the order that bought it. `brain`: the order carries the brain's
    tag (current strategy); otherwise it is an earlier controller's."""
    mk = e.b.m(slug)
    oid = "h-%s-%d" % (slug, len(mk["orders"]))
    o = {"side": side, "px": str(px), "qty": str(qty), "filled": str(qty),
         "open": False, "stage": "rn1_open", "placed_at": t}
    if brain:
        o.update(brain="d0000000", brain_ticks=0)
    mk["orders"][oid] = o
    e.b.d.setdefault("own_order_ids", []).append(oid)
    mk["pos"][side] = str(D(mk["pos"][side]) + D(str(qty)))
    mk["cost"][side] = str(D(mk["cost"][side]) + D(str(qty)) * D(str(px)))
    v.orders[oid] = {"slug": slug, "side": side, "px": D(str(px)),
                     "qty": D(str(qty)), "filled": D(str(qty)),
                     "open": False}
    if settle is not None:
        mk["settle_px"] = str(settle)
    mk["done"] = bool(done or settle is not None)
    return mk
