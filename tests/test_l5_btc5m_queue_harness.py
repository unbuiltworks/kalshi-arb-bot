"""QUEUE-AWARE TOUCH FILL MODEL for the production-path replay harness (#251/#259). Test-only; no src change.

The `through` model fills a resting maker bid only when the recorded price trades THROUGH it. This adds a
conservative touch-fill rule from the recorder's own per-step touch depth (STEP `book.bid_shares` /
`ask_shares`; a DOWN bid is 1 - UP ask, so its displayed size is `ask_shares`):
  * an order joining AT the touch is placed BEHIND alpha x the displayed size at that price (alpha 1 = back
    of the queue; alpha 2 = assume hidden/earlier size twice the display; alpha 0.5 = optimistic);
  * an order one tick INSIDE the touch is alone at its price: queue 0, fills on the next sell print, which
    this data cannot see, so it is treated like the touch with the old touch's displayed size (conservative);
  * while the touch stays at the order's price, each DECREASE of the displayed size counts as queue ahead
    consumed (cancels included -- the optimistic part, offset by alpha >= 1);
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
    st, v, orig = {}, sim.venue, sim._book
    sim.qlog = []

    def touch(t):
        r = depth[max(0, bisect.bisect_right(ts, t) - 1)]
        b, a = D(r[1]), D(r[2])
        return {UP: (b, D(r[3] or 0)), DOWN: (1 - a, D(r[4] or 0))}

    def book(market):
        q = orig(market)
        if alpha is None:
            return q
        t = sim._t()
        tc = touch(t)
        for oid, it in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired or it.get("post_only") is not True:
                st.pop(oid, None)
                continue
            px, (bp, sz) = D(str(it["price"])), tc[it["side"]]
            s = st.get(oid)
            if px > bp:                                    # inside the touch: alone at its price
                ahead = D(0) if s is None or s["px"] != px else s["ahead"]
                st[oid] = {"px": px, "ahead": ahead, "last": sz, "lvl": "INSIDE"}
            elif px == bp:
                if s is None or s.get("lvl") != "TOUCH":
                    st[oid] = {"px": px, "ahead": D(str(alpha)) * sz, "last": sz, "lvl": "TOUCH"}
                else:
                    s["ahead"] -= max(D(0), s["last"] - sz)
                    s["last"] = sz
            else:
                st[oid] = {"px": px, "ahead": None, "last": sz, "lvl": "BELOW"}
            s = st[oid]
            if s["lvl"] in ("TOUCH", "INSIDE") and s["ahead"] is not None and s["ahead"] <= 0 \
                    and oid not in v.full:
                v.fill(oid)
                sim.qlog.append((round(t, 1), it["side"], str(px), s["lvl"]))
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


def run(tmp_path, mp, w, arm, alpha):
    depth = [tuple(r) for r in json.load(open(SRC))[w]]
    rows = [(0.0, depth[0][1], depth[0][2])] + [(r[0], r[1], r[2]) for r in depth if r[0] > 0]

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
        def __init__(s): s.by_oid, s.full, s.retired, s.filled = {"o": {"side": UP, "price": "0.40", "post_only": True}}, set(), set(), []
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
    assert s.venue.filled == ["o"]                   # 80 consumed
