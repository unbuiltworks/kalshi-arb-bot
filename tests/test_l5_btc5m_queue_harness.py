"""QUEUE-AWARE TOUCH FILL MODEL for the production-path replay harness (#251/#259). Test-only; no src change.

The `through` model fills a resting maker bid only when the recorded price trades THROUGH it. This adds a
sensitivity-only touch-fill rule from the recorder's own per-step touch depth (STEP `book.bid_shares` /
`ask_shares`; a DOWN bid is 1 - UP ask, so its displayed size is `ask_shares`):
  * an order joining AT the touch is placed BEHIND alpha x the displayed size at that price (alpha 1 = back
    of the queue; alpha 2 = assume hidden/earlier size twice the display; alpha 0.5 = optimistic);
  * inside quotes have no observable sell prints; only the existing through rule can fill them.
  * while the touch stays at the order's price, each DECREASE of the displayed size counts as queue ahead
    consumed (cancels included -- the optimistic part, not verified trade flow);
  * if the touch moves away and later returns, the order re-joins at the BACK (alpha x size then);
  * below the touch: only the `through` rule fills it. Fills are full-size (partial queue splits unknown).
Recorder trade prints for these windows do not exist (PMUS_BTC5M_CALIB hit its 2 GiB cap before 2026-12-20),
so trades cannot be used. Rows are ~5 s apart: sub-step timing is not modelled. SIMULATED fills only.
"""
from __future__ import annotations
import bisect, json, os
from decimal import Decimal as D
import pytest
from tests import test_l5_btc5m_integrated_accumulation as A
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_first_fill_trace import F_WAKE
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"
SRC = os.environ.get("L5_DEPTH_ROWS")
OUT = os.environ.get("L5_TRACE_OUT")
INF = None


def install_queue(sim, depth, alpha):
    """Wrap the simulator's per-step book read with the touch-queue rule. alpha None = through only."""
    ts = [r[0] for r in depth]
    if ts != sorted(ts):
        raise ValueError("depth must be chronological")
    st, v, orig = {}, sim.venue, sim._book
    sim.qlog = []
    previous = -1

    def book(market):
        nonlocal previous
        q = orig(market)
        if alpha is None:
            return q
        t = sim._t()
        idx = bisect.bisect_right(ts, t) - 1
        if idx < 0 or idx == previous:
            return q
        if idx != previous + 1:
            st.clear()  # missed observations cannot establish uninterrupted priority
        previous = idx
        r = depth[idx]
        grouped = {}
        for oid, it in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired or it.get("post_only") is not True:
                continue
            key = (it["side"], D(str(it["price"])))
            grouped.setdefault(key, []).append((oid, it))
        old = st.copy()
        st.clear()
        for (side, px), orders in grouped.items():
            # No print data to allocate a depth decrease across multiple orders.
            if len(orders) != 1:
                continue
            oid, it = orders[0]
            price, size = (r[1], r[3]) if side == UP else (r[2], r[4])
            if any(x in (None, "") for x in (price, size, it.get("qty"))):
                continue
            bp = D(str(price)) if side == UP else 1 - D(str(price))
            sz, qty = D(str(size)), D(str(it["qty"]))
            if px != bp or sz < 0 or qty <= 0:
                continue
            key = (oid, side, px, qty)
            if key not in old:
                if sz > 0:
                    st[key] = (sz, D(str(alpha)) * sz + qty)
                continue
            last, needed = old[key]
            needed -= max(D(0), last - sz)
            if needed <= 0 and oid not in v.full and oid not in v.retired:
                v.fill(oid)
                sim.qlog.append((round(t, 1), side, str(px), "TOUCH"))
            elif sz > 0:
                st[key] = (sz, needed)
        return q
    sim._book = book
    if hasattr(sim, "session"):
        sim.session.book_fn = book                      # the session captured the bound method at init


ARMS = {
    "off": {},
    "extend": {"L5_BTC5M_WW_PROFIT_INTERVAL": "ON", "L5_BTC5M_WW_PROFIT_INTERVAL_EXTEND": "ON"},
    "atbid_extend": {"L5_BTC5M_WHOLEPOS_SURPLUS_PARAMS": json.dumps({"open_pair_ceiling": "0.98"}),
                     "L5_BTC5M_WW_PROFIT_INTERVAL": "ON", "L5_BTC5M_WW_PROFIT_INTERVAL_EXTEND": "ON"},
}
ALPHAS = {"through": None, "a0.5": 0.5, "a1": 1, "a2": 2}


def observed_rows(depth):
    """Bound replay to observed quotes. Never invent an opening or forward-fill to expiry."""
    if not depth or any(b[0] <= a[0] for a,b in zip(depth, depth[1:])):
        raise ValueError("need strictly increasing observations")
    rows = [(0., None, None)] if depth[0][0] > 0 else []
    for i, (t, bid, ask, *_) in enumerate(depth):
        rows.append((t, bid, ask))
        expiry = t + IP.RUN.AUTH_READY_MAX_AGE_S
        if i+1 == len(depth) or depth[i+1][0] > expiry:
            rows.append((expiry, None, None))
    return rows


def test_unobserved_quotes():
    assert observed_rows([(4, ".4", ".5"), (25, ".5", ".6")]) == [
        (0, None, None), (4, ".4", ".5"), (14, None, None),
        (25, ".5", ".6"), (35, None, None)]
    with pytest.raises(ValueError):
        observed_rows([(1, ".4", ".5")]*2)


def replay_simul_send(sends):
    """Zero request time, deterministic proposal-order mock acceptance.

    Production simul_send posts concurrently on threads; the replay's
    zero-latency fake venue and positional matchers assume proposal order,
    so the replay runs the batch sequentially. Test-only: no concurrency or
    latency claims follow from this replay."""
    result = []
    for send in sends:
        try:
            result.append(send())
        except BaseException as exc:
            result.append((None, exc))
    return result


def run(tmp_path, mp, w, arm, alpha):
    mp.setattr(IP.X, "simul_send", replay_simul_send)
    depth = [tuple(r) for r in json.load(open(SRC))[w]]
    rows = observed_rows(depth)

    def setup(s):
        A.recorder(s)
        install_queue(s, depth, alpha)
    return IP.prod_run(tmp_path, mp, rows, dict(A.INTEGRATED, **F_WAKE, **ARMS[arm]), setup=setup)


@pytest.mark.skipif(not SRC, reason="recorded depth rows are local evidence, not committed")
@pytest.mark.parametrize("alpha", sorted(ALPHAS))
@pytest.mark.parametrize("arm", sorted(ARMS))
@pytest.mark.parametrize("w", ["1500", "1505", "1510", "1515", "1520", "1525"])
def test_queue_arms(tmp_path, monkeypatch, w, arm, alpha):
    sim = run(tmp_path, monkeypatch, w, arm, ALPHAS[alpha])
    assert all(sim._row(r["t"])[1] is not None for r in sim.trace if r["sent"])
    for r in sim.trace:                                   # never a hypothetical fill
        for s_ in (UP, DOWN):
            assert A._d(r["inv"][s_]["qty"]) <= r["vq"][s_]
    IP.invariants(sim, takers=len(A.W.takers(sim)))
    end = sim.trace[-1]
    if OUT:
        json.dump({"final": [str(end["pay"][UP]), str(end["pay"][DOWN])], "events": A.fill_events(sim),
                   "sent": [(r["t"], x["side"], str(x["price"]), str(x["qty"]), x["post_only"])
                            for r in sim.trace for x in r["sent"]], "qfills": sim.qlog},
                  open(os.path.join(OUT, "q_%s_%s_%s.json" % (w, arm, alpha)), "w"))


def test_queue_rule_unit():
    """Back of the queue at the touch; depletion consumes it; leaving the touch resets priority."""
    class V:
        def __init__(s): s.by_oid, s.full, s.retired, s.filled = {"o": {"side": UP, "price": "0.40", "qty": "1", "post_only": True}}, set(), set(), []
        def fill(s, oid): s.full.add(oid); s.filled.append(oid)

    class S:
        pass
    s = S(); s.venue = V(); s._book = lambda m: {}; s.now = 0.0; s._t = lambda: s.now
    depth = [(0.0, "0.40", "0.41", "100", "50"), (5.0, "0.40", "0.41", "60", "50"), (10.0, "0.41", "0.42", "70", "50"),
             (15.0, "0.40", "0.41", "80", "50"), (20.0, "0.40", "0.41", "0", "50")]
    install_queue(s, depth, 1)
    for t in (0.0, 5.0, 10.0, 15.0):
        s.now = t; s._book("m")
    assert not s.venue.filled                        # 100 ahead, 40 consumed, then reset to 80 at re-join
    s.now = 20.0; s._book("m")
    assert not s.venue.filled  # depletion reached our order but did not cover it


def test_no_phantom_queue_fills():
    from types import SimpleNamespace
    def observe(rows, side=UP, count=1, retired=False):
        fills = []
        orders = {i: dict(side=side, price="0.40", qty="1", post_only=True) for i in range(count)}
        v = SimpleNamespace(by_oid=orders, full=set(), retired=set(), fill=fills.append)
        s = SimpleNamespace(venue=v, _book=lambda m: {}, _t=lambda: s.now)
        install_queue(s, rows, 1)
        for t in (-1, 0, 1, 1, 2, 3):
            s.now = t
            if retired and t == 2:
                v.retired.add(0)
            s._book("m")
        return fills

    for side in (UP, DOWN):
        def samples(sizes, bid="0.40", ask="0.60"):
            return [(t, bid, ask, sz, sz) for t, sz in enumerate(sizes)]
        drain = samples([10, 15, 4])
        assert observe(drain, side) == [0]
        assert observe(drain, side, count=2) == []
        assert observe(drain, side, retired=True) == []
        assert observe(samples([10, 15, 5]), side) == []
        assert observe(samples([10, None, 0]), side) == []
        assert observe(samples([0, 0]), side) == []
        assert observe(samples([10, 15, 4], "0.39", "0.61"), side) == []
        assert observe([], side) == []
