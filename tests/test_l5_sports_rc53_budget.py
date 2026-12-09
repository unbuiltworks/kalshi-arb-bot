"""RC5.3 PMUS_RC5_BUDGET_V2 (default OFF): a real budget over the public
keyless gateway reads. Read pacing and reporting only.

The simulation reproduces the LIVE 2026-12-07 RC5.2 mix on a simulated
clock: 16 seats (13 without a socket book, polled through the gateway
every 5 s loop pass), 43 priced primary candidates whose spec the
qualifier reads every 20 s, discovery asks, the depth resnapshot, the
cross-venue paper scorer's own /bbo poll (one every 0.35 s, a direct
Venue.gget read that never passes the socket) and the events /
incentives / price-history background."""
import threading
import types
from decimal import Decimal as D

import pytest

from src import pmus_request_budget as BV
from src import pmus_sports_two_sided as M
from tests.test_l5_hybrid_shadow_e2e import eng, hold, recs  # noqa: F401
from tests.test_pmus_sports_final_gate import g, S1, S2  # noqa: F401

RPS = 2.5
SEATS = ["aec-nba-s%02d-2026-12-07" % i for i in range(16)]
WS_LIVE = SEATS[:3]                     # a socket book: no gateway poll
FALLBACK = SEATS[3:]                    # 13 on the gateway fallback
PRICED = ["aec-atp-p%02d-2026-12-07" % i for i in range(27)]   # 16+27=43
XV = ["aec-nhl-x%02d-2026-12-07" % i for i in range(20)]
DISC = ["aec-xxx-d%02d-2026-12-07" % i for i in range(10)]
HELD = ["aec-nba-held%d-2026-12-07" % i for i in range(2)]
BBO = "GET /v1/markets/:slug/bbo"
SPEC = "GET /v1/market/slug/:slug"


class Gw:
    def __init__(self, now):
        self.now, self.sent = now, []

    def http_get_json(self, path, timeout=None):
        self.sent.append((self.now[0], path))
        self.now[0] += 0.05                  # a read takes time
        if path.endswith("/bbo"):
            return {"marketData": {"bestBid": "0.40", "bestAsk": "0.42"}}
        if path.endswith("/book"):
            return {"marketData": {"bids": [{"px": "0.40", "qty": "5"}],
                                   "offers": [{"px": "0.42", "qty": "7"}]}}
        if path.startswith("/v1/market/slug/"):
            return {"market": {"active": True, "closed": False,
                               "archived": False,
                               "orderPriceMinTickSize": "0.01"}}
        return {}


class Ws:
    """16 subscribed markets, 13 of them with no usable socket book."""

    def __init__(self):
        self.why = {}

    def fresh_bbo(self, slug):
        if slug in WS_LIVE:
            return {"bid": D("0.40"), "ask": D("0.42")}
        k = "no_book" if slug not in SEATS or SEATS.index(slug) < 13 \
            else "stale_quiet"
        self.why[k] = self.why.get(k, 0) + 1
        return None


def _venue(monkeypatch, v2=True, cls=None, rps=RPS, ttl=60.0, ws=True):
    monkeypatch.setattr(M, "RC5_PUBLIC_RPS", rps)
    monkeypatch.setattr(M, "RC5_PUBLIC_BURST", 0.0)
    monkeypatch.setattr(M, "RC5_BUDGET_V2", v2)
    monkeypatch.setattr(M, "RC5_SPEC_TTL_S", ttl)
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    now = [1000.0]
    monkeypatch.setattr(M.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(M.time, "sleep",
                        lambda s_: now.__setitem__(0, now[0] + s_))
    v = object.__new__(M.Venue)
    v.gw = Gw(now)
    v.q1 = types.SimpleNamespace(
        _d=lambda x: None if x is None else D(str(x)))
    v._spec = {}
    if ws:
        v.__dict__["ws"] = Ws()
    if cls is not None:
        v.__dict__["_rc5_classify_v2" if v2 else "_rc5_classify"] = cls
    return v, now


def _cls_v2(s):
    # the live seats were SELECTED markets: in the book, flat, no order
    return ("held" if s in HELD else "selected" if s in SEATS else
            "priced" if s in PRICED else "discovery")


def _cls_rc52(s):
    # RC5.2 as deployed: a selected (not done) market is "tracked" (one
    # here), a seated priced one is priority, the rest discovery
    return 0 if s == SEATS[0] or s in HELD else 1 if s in SEATS else 2


def _simulate(v, now, seconds=900, held=(), held_hz=0.0, xv=True):
    """The live request mix. Returns the counters the asserts need."""
    out = {"no_spec": 0, "no_spec_seat": 0, "held_none": 0,
           "max_window": 0, "bbo_none": 0, "polls": {}, "xv_data": 0,
           "xv_none": 0}
    t0 = now[0]
    xv_next, xv_k = t0, 0
    steps = int(seconds * 2)
    k_depth = 0
    for i in range(steps):
        t = i * 0.5
        now[0] = max(now[0], t0 + t)
        while xv and xv_next <= t0 + t + 0.5:   # XvPaper.run: 0.35 s gap
            d = v.gget_study("/v1/markets/%s/bbo" % XV[xv_k % 20])
            out["xv_data" if d else "xv_none"] += 1
            xv_k += 1
            xv_next = max(xv_next, now[0] - 0.05) + 0.4
        if i % 10 == 0:                      # the 5 s loop pass
            for s in SEATS:                  # step_market: spec + bbo
                if v.spec(s) is None:
                    out["no_spec_seat"] += 1
                n = len(v.gw.sent)
                if v.bbo(s) is None:
                    out["bbo_none"] += 1
                if len(v.gw.sent) > n:
                    out["polls"].setdefault(s, []).append(now[0])
            for s in held:
                if v.spec(s) is None or v.bbo(s) is None:
                    out["held_none"] += 1
        if held and held_hz and i % max(1, int(2 / held_hz)) == 0:
            for s in held:                   # fast reads on held markets
                if v.bbo(s) is None:
                    out["held_none"] += 1
        if i % 40 == 0:                      # the 20 s selection pass
            for s in SEATS + PRICED:         # the qualifier's spec read
                if v.spec(s) is None:
                    out["no_spec"] += 1
            for j in range(3):               # its book read (direct)
                v.gget("/v1/markets/%s/book" % PRICED[(i + j) % 27])
            for s in DISC:                   # candidates being looked at
                if v.spec(s) is not None:
                    v.bbo(s)
        for _ in range(1):                   # depth resnapshot, 2 / s
            v.top_depth(SEATS[k_depth % 16])
            k_depth += 1
        if i % 22 == 0:
            v.gget("/v1/events?active=true&closed=false")
        if i % 24 == 0:
            v.gget("/v1/asset-prices/history?symbol=x")
        if i % 60 == 0:
            v.gget("/v1/incentives?symbols=x")
        if i % 2 == 0:                       # trailing 60 s, every second
            n = sum(1 for ts, _p in v.gw.sent[-600:] if ts > now[0] - 60.0)
            out["max_window"] = max(out["max_window"], n)
    return out


# ------------------------------------------------------------- flags

def test_flag_default_off():
    import os
    assert not os.getenv("PMUS_RC5_BUDGET_V2")
    assert M.RC5_BUDGET_V2 is False
    assert M.RC5_SPEC_SHARE == 0.15 and M.RC5_FALLBACK_MIN_S == 5.0


def test_v2_needs_public_rps(monkeypatch):
    v, now = _venue(monkeypatch, rps=0.0, cls=_cls_v2)
    for _ in range(40):
        assert v.bbo(DISC[0]) is not None and v.spec(DISC[0])
    assert "_rc5_v2" not in v.__dict__
    assert "rc5_public" not in v.gateway_report()


# -------------------------------------------- the live mix, simulated

def test_rc52_reproduces_the_live_failure(monkeypatch):
    """V2 off: the deployed RC5.2 bucket. The paper scorer's direct /bbo
    poll (~2.5 req/s) is debited but cannot be deferred: with the
    background it runs above the cap, the bucket sits at its negative
    floor, every deferrable read (the seats' fallback polls, the spec
    reads) is refused and the qualifier gets `no_spec`."""
    v, now = _venue(monkeypatch, v2=False, cls=_cls_rc52)
    r = _simulate(v, now)
    assert r["max_window"] > RPS * 60 * 1.1            # ~3 req/s
    assert r["no_spec"] > 100                          # every cycle
    rep = v.gateway_report()["rc5_public"]
    assert rep["tokens"] < 0
    assert rep["sent_without_token"] > 0.9 * len(v.gw.sent)
    bbo = sum(1 for _t, p in v.gw.sent if p.endswith("/bbo"))
    assert bbo / 900.0 == pytest.approx(2.6, rel=0.08)
    xv_bbo = sum(1 for _t, p in v.gw.sent if "-nhl-x" in p)
    assert xv_bbo > 0.9 * bbo                # not the socket fallbacks
    assert rep["deferred_by_class"]["priority"] > 0
    assert rep["deferred_by_class"]["discovery"] > 0
    assert rep["deferred_by_route"][BBO] > 0
    assert v.ws.why["no_book"] > v.ws.why["stale_quiet"] > 0


def test_v2_live_mix_stays_inside_the_budget(monkeypatch):
    v, now = _venue(monkeypatch, cls=_cls_v2)
    r = _simulate(v, now)
    # rolling 60 s <= 2.5 req/s at every second of the 15 minutes
    assert r["max_window"] <= RPS * 60
    # no priced candidate (43 = 16 seats + 27) ever lacks a spec
    assert r["no_spec"] == 0 and r["no_spec_seat"] == 0
    rep = v.gateway_report()["rc5_public"]
    assert rep["budget_v2"] is True
    assert rep["rolling_rps"] <= RPS and rep["rolling_sent"] <= 150
    assert rep["rolling_excess_reads"] == 0
    assert rep["excess_attributable_to"] is None
    assert rep["tokens"] >= 0
    assert rep["held_reads"] == 0 and rep["held_reads_rolling"] == 0
    assert sum(rep["rolling_by_route"].values()) == rep["rolling_sent"]
    assert sum(rep["rolling_by_class"].values()) == rep["rolling_sent"]
    assert set(rep["rolling_by_class"]) <= {
        "seat", "priced", "discovery", "background", "study"}
    # the paper scorer keeps reading, inside its share of the budget
    assert 0 < rep["rolling_by_class"]["study"] <= 0.2 * 150
    assert r["xv_data"] > 100 and r["xv_none"] > 0
    assert rep["rolling_by_class"]["background"] > 0
    # the budget is used, not wasted
    assert rep["rolling_rps"] > 0.6 * RPS
    # every fallback seat keeps being polled, none starves, none floods
    fb = rep["fallback"]
    assert fb["markets"] >= 13 and fb["interval_s"] >= 5.0
    pm = fb["polls_per_market_per_min"]
    for s in FALLBACK:
        assert 1.0 <= pm[s] <= 12.0, (s, pm.get(s))
        ts = r["polls"][s]
        gaps = [(b - a, a - 1000.0) for a, b in zip(ts, ts[1:])]
        assert max(g_ for g_, _a in gaps) <= 90.0     # the start transient
        # after the start (every spec is read once), steadily
        assert max(g_ for g_, a in gaps if a > 90.0) <= 45.0
    # a market with a socket book never costs a gateway poll
    assert not any(s in p for _t, p in v.gw.sent for s in WS_LIVE
                   if p.endswith("/bbo"))
    assert rep["deferred_by_route"][BBO] > 0
    assert rep["deferred_by_reason"]["fallback_interval"] > 0
    assert set(rep["deferred_by_class"]) <= {"seat", "priced", "discovery",
                                             "study"}
    sc = rep["spec_cache"]
    assert sc["served"] > 0 and sc["max_age_s"] <= 900.0
    assert sc["last_age_s"] is not None


def test_v2_held_markets_are_never_deferred(monkeypatch):
    """Held inventory reads at 4 req/s on top of the live mix: none is
    deferred, every excess read is a never-deferred one, and the priced
    candidates still have a spec."""
    v, now = _venue(monkeypatch, cls=_cls_v2)
    r = _simulate(v, now, seconds=600, held=HELD, held_hz=2.0)
    assert r["held_none"] == 0
    assert r["no_spec"] == 0 and r["no_spec_seat"] == 0
    rep = v.gateway_report()["rc5_public"]
    held_bbo = sum(1 for _t, p in v.gw.sent
                   if any(h in p for h in HELD) and p.endswith("/bbo"))
    assert held_bbo == 2 * (600 * 2 + 120)             # every ask was sent
    assert rep["held_reads"] >= held_bbo
    assert rep["rolling_rps"] > RPS                    # above the cap ...
    att = rep["excess_attributable_to"]
    assert att and att["held"] >= rep["rolling_excess_reads"]
    assert "held" not in rep["deferred_by_class"]
    # ... and nothing deferrable was added on top of it, except the spec
    # reads a priced market cannot do without
    assert rep["rolling_rps_deferrable"] * 60 <= \
        rep["spec_cache"]["forced_reads"] + 1
    assert rep["tokens"] >= 0


def test_v2_held_reads_within_budget_leave_room(monkeypatch):
    v, now = _venue(monkeypatch, cls=_cls_v2)
    r = _simulate(v, now, seconds=600, held=HELD)      # 0.4 req/s held
    assert r["held_none"] == 0 and r["no_spec"] == 0
    assert r["max_window"] <= RPS * 60
    rep = v.gateway_report()["rc5_public"]
    assert rep["held_reads_rolling"] >= 24
    assert rep["rolling_by_class"]["seat"] > 30


# -------------------------------------------------------- spec reads

def test_spec_memory_ages_and_forced_read(monkeypatch):
    v, now = _venue(monkeypatch, cls=_cls_v2, ttl=60.0, ws=False)
    a = v.spec(PRICED[0])
    assert a and len(v.gw.sent) == 1
    now[0] += 30.0
    assert v.spec(PRICED[0]) == a and len(v.gw.sent) == 1   # 60 s memory
    bud = v._rc5v2_budget()
    for _ in range(150):                         # the window is spent
        bud.note_sent("GET /v1/events", "background")
    now[0] += 40.0                               # 70 s old, no budget
    assert v.spec(PRICED[0]) == a and len(v.gw.sent) == 1
    rep = v.rc5_report()
    assert rep["spec_cache"]["served_stale"] == 1
    assert rep["spec_cache"]["last_age_s"] == 70.0
    assert rep["deferred_by_route"] == {SPEC: 1}
    # a priced market with nothing in memory is read regardless
    assert v.spec(PRICED[1]) and len(v.gw.sent) == 2
    # a discovery market is not
    assert v.spec(DISC[0]) is None and len(v.gw.sent) == 2
    # past the stale bound the priced market is re-read regardless
    for _ in range(40):
        now[0] += 25.0
        for _j in range(70):
            bud.note_sent("GET /v1/events", "background")
    assert v.spec(PRICED[0]) == a and len(v.gw.sent) == 3
    assert v.rc5_report()["spec_cache"]["forced_reads"] == 2


def test_spec_tracked_keeps_60s(monkeypatch):
    v, now = _venue(monkeypatch, cls=_cls_v2, ttl=300.0, ws=False)
    v.spec(HELD[0])
    v.spec(PRICED[0])
    now[0] += 61.0
    v.spec(HELD[0])
    v.spec(PRICED[0])
    sp = [p for _t, p in v.gw.sent]
    assert sp.count("/v1/market/slug/" + HELD[0]) == 2
    assert sp.count("/v1/market/slug/" + PRICED[0]) == 1
    now[0] += 300.0
    v.spec(PRICED[0])
    assert [p for _t, p in v.gw.sent].count(
        "/v1/market/slug/" + PRICED[0]) == 2


def test_selected_market_spec_keeps_60s_even_without_budget(monkeypatch):
    v, now = _venue(monkeypatch, cls=_cls_v2, ttl=300.0, ws=False)
    v.spec(SEATS[0])
    bud = v._rc5v2_budget()
    for k in range(5):
        for _ in range(200):
            bud.note_sent("GET /v1/events", "background")
        now[0] += 61.0
        assert v.spec(SEATS[0])
    assert [p for _t, p in v.gw.sent].count(
        "/v1/market/slug/" + SEATS[0]) == 6
    assert v.rc5_report()["spec_cache"]["served"] == 0


def test_inactive_priced_spec_is_not_served_stale(monkeypatch):
    v, now = _venue(monkeypatch, cls=_cls_v2, ws=False)
    v._spec[PRICED[0]] = (now[0] - 100.0, None)   # was inactive 100 s ago
    bud = v._rc5v2_budget()
    for _ in range(150):
        bud.note_sent("GET /v1/events", "background")
    assert v.spec(PRICED[0]) is not None          # re-read, not "no spec"


def test_no_classifier_never_defers(monkeypatch):
    v, now = _venue(monkeypatch, ws=False)
    for _ in range(400):
        assert v.bbo("x") is not None
    rep = v.rc5_report()
    assert rep["deferred"] == 0 and rep["held_reads"] == 400
    assert rep["rolling_by_class"] == {"unclassified": 400}


def test_classifier_failure_never_defers(monkeypatch):
    def boom(s):
        raise RuntimeError("x")
    v, now = _venue(monkeypatch, cls=boom, ws=False)
    for _ in range(400):
        assert v.bbo("x") is not None and v.top_depth("x") is not None
    assert v.rc5_report()["deferred"] == 0


def test_direct_reads_counted_once_by_class(monkeypatch):
    v, now = _venue(monkeypatch, cls=_cls_v2, ws=False)
    v.gget("/v1/events?active=true")
    v.gget_quiet("/v1/markets/%s/book" % PRICED[0], 1.0)
    v.gget("/v1/markets/%s/bbo" % HELD[0])        # a settlement lookup
    assert v.bbo(SEATS[5]) and v.bbo(HELD[1])
    rep = v.rc5_report()
    assert rep["rolling_sent"] == len(v.gw.sent) == 5
    assert rep["rolling_by_class"] == {"background": 2, "held": 2,
                                       "seat": 1}
    assert rep["rolling_by_route"][BBO] == 3


def test_deferred_book_is_unknown_not_stale(monkeypatch):
    v, now = _venue(monkeypatch, cls=_cls_v2, ws=False)
    a = v.top_depth(SEATS[0])
    assert a
    bud = v._rc5v2_budget()
    for _ in range(150):
        bud.note_sent("GET /v1/events", "background")
    now[0] += 11.0
    n = len(v.gw.sent)
    # expired depth is never served: the liquidity gate sees "unknown"
    assert v.top_depth(SEATS[0]) is None and len(v.gw.sent) == n
    assert v.top_depth(SEATS[1]) is None
    assert SEATS[1] not in v.__dict__["_depth"]   # not cached as None
    assert v.top_depth(HELD[0]) is not None       # held: sent


def test_thread_safe(monkeypatch):
    v, now = _venue(monkeypatch, cls=_cls_v2, ws=False)
    ths = [threading.Thread(
        target=lambda k=k: [v.bbo(DISC[k]) for _ in range(50)])
        for k in range(4)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    rep = v.rc5_report()
    assert len(v.gw.sent) + rep["deferred"] == 200
    assert len(v.gw.sent) == 4 and rep["rolling_sent"] == 4


# ---------------------------------------------- the budget on its own

def _bud(**kw):
    now = [0.0]
    b = BV.PublicBudget(kw.pop("rps", 2.0), clock=lambda: now[0], **kw)
    return b, now


def test_window_is_hard_for_every_deferrable_class():
    b, now = _bud(burst=1000.0)
    sent = 0
    for i in range(3000):
        now[0] = i * 0.1
        for cls, kind in (("seat", "book"), ("priced", "spec"),
                          ("discovery", "bbo")):
            sent += b.admit("r", cls, kind, "m%d" % (i % 7))
        assert b.rolling_count() <= 120
    assert sent > 500


def test_never_deferred_does_not_go_negative_or_starve_forever():
    b, now = _bud()
    for _ in range(500):
        b.note_sent("r", "held", "bbo", "h")
    rep = b.report()
    assert rep["tokens"] == 0 and rep["rolling_sent"] == 500
    assert not b.admit("r", "seat", "book", "s")
    now[0] += 66.0                                # the flood has passed
    assert b.admit("r", "seat", "book", "s")
    assert b.admit("r", "priced", "spec", "p")


def test_spec_reserve_is_kept_from_seats_and_discovery():
    b, now = _bud(burst=1000.0, spec_share=0.25,   # W = 120, reserve 30
                  disc_floor=0.0)
    n = sum(b.admit("r", "seat", "book", "s%d" % i) for i in range(300))
    assert n == 88                                 # 120 - 2 headroom - 30
    assert not b.admit("r", "discovery", "book", "d")
    m = sum(b.admit("r", "priced", "spec", "p%d" % i) for i in range(300))
    assert m == 30 and b.rolling_count() == 118


def test_discovery_cannot_take_the_seat_share():
    b, now = _bud(burst=1000.0, spec_share=0.0, seat_share=0.5,
                  disc_share=0.15, disc_floor=0.05)
    n = sum(b.admit("r", "discovery", "book", "d%d" % i)
            for i in range(300))
    assert n == 17                                 # 0.15 x 118
    assert sum(b.admit("r", "seat", "book", "s%d" % i)
               for i in range(300)) == 101
    # ... and seats cannot take discovery's floor while it is asking
    b, now = _bud(burst=1000.0, spec_share=0.0, disc_floor=0.05)
    assert b.admit("r", "discovery", "book", "d")
    n = sum(b.admit("r", "seat", "book", "s%d" % i) for i in range(300))
    assert n == 118 - 6                            # floor 6, one used
    assert sum(b.admit("r", "discovery", "book", "d%d" % i)
               for i in range(300)) >= 5


def test_fallback_interval_is_shared_from_what_is_left():
    b, now = _bud(rps=2.5, spec_share=0.0, base_s=5.0)
    assert b.admit("r", "seat", "bbo", "a", fallback=True)
    assert not b.admit("r", "seat", "bbo", "a", fallback=True)
    now[0] += 5.0
    assert b.admit("r", "seat", "bbo", "a", fallback=True)   # base 5 s
    # 30 markets on 2.5 req/s, 1 req/s of it used by other reads
    for i in range(600):
        now[0] += 0.5
        if i % 2 == 0:
            b.note_sent("x", "background")
        for k in range(30):
            b.admit("r", "seat", "bbo", "m%d" % k, fallback=True)
    rep = b.report()
    assert rep["fallback"]["markets"] == 30
    # (2.5 - 1.0 other - 0.1 headroom) x 0.8 share = 1.12 req/s
    assert rep["fallback"]["interval_s"] == pytest.approx(30 / 1.12, rel=0.1)
    assert rep["rolling_sent"] <= 150
    pm = rep["fallback"]["polls_per_market_per_min"]
    assert max(pm.values()) - min(pm.values()) <= 1.0     # shared evenly
    # discovery waits twice as long
    b2, now2 = _bud(rps=2.5, base_s=5.0)
    assert b2.admit("r", "discovery", "bbo", "d", fallback=True)
    now2[0] += 6.0
    assert not b2.admit("r", "discovery", "bbo", "d", fallback=True)
    now2[0] += 5.0
    assert b2.admit("r", "discovery", "bbo", "d", fallback=True)


# --------------------------------------------------- engine classifier

def test_engine_read_class_v2(eng, monkeypatch):
    e, v, got, _ = eng
    mk = e.b.d["markets"]
    mk["flat-open"] = {"done": False, "pos": {"YES": "0", "NO": "0"},
                       "orders": {"o1": {"open": False}}}
    mk["resting"] = {"done": False, "pos": {"YES": "0", "NO": "0"},
                     "orders": {"o1": {"open": True}}}
    mk["pos"] = {"done": False, "pos": {"YES": "3", "NO": "0"},
                 "orders": {}}
    mk["riding"] = {"done": True, "pos": {"YES": "0", "NO": "2"},
                    "orders": {}}
    mk["released"] = {"done": True, "pos": {"YES": "0", "NO": "0"},
                      "orders": {}}
    mk["bad"] = {"done": True, "pos": {"YES": "x"}}
    e.__dict__["_rc5_prio"] = frozenset(["seated"])
    monkeypatch.setattr(M.Engine, "rc5_primary",
                        lambda self, s: s in ("cand", "released"))
    rc = M.Engine.rc5_read_class_v2
    assert rc(e, "resting") == "held" and rc(e, "pos") == "held"
    assert rc(e, "riding") == "held" and rc(e, "bad") == "held"
    assert rc(e, "flat-open") == "selected" and rc(e, "seated") == "seat"
    assert rc(e, "cand") == "priced" and rc(e, "released") == "priced"
    assert rc(e, "zzz") == "discovery"


def test_engine_installs_v2_classifier_only_with_the_flag(monkeypatch):
    class V:
        ws = None
    for on in (False, True):
        monkeypatch.setattr(M, "RC5_PUBLIC_RPS", 2.5)
        monkeypatch.setattr(M, "RC5_BUDGET_V2", on)
        v = V()
        M.Engine(v, types.SimpleNamespace(d={"markets": {}}))
        assert "_rc5_classify" in v.__dict__
        assert ("_rc5_classify_v2" in v.__dict__) is on


# ------------------------------------------------- study / paper reads

def test_gget_study_is_gget_with_the_flag_off(monkeypatch):
    v, now = _venue(monkeypatch, v2=False, cls=_cls_rc52, ws=False)
    for _ in range(300):
        assert v.gget_study("/v1/markets/%s/bbo" % XV[0])
    assert len(v.gw.sent) == 300              # never waits, never drops
    assert now[0] == pytest.approx(1000.0 + 300 * 0.05)


def test_gget_study_waits_then_gives_no_data(monkeypatch):
    v, now = _venue(monkeypatch, cls=_cls_v2, ws=False)
    got = [bool(v.gget_study("/v1/markets/%s/bbo" % XV[i % 20]))
           for i in range(200)]
    assert got[0] and not all(got)
    rep = v.rc5_report()
    assert set(rep["rolling_by_class"]) == {"study"}
    assert 20 <= rep["rolling_by_class"]["study"] <= 0.2 * 150
    assert rep["deferred_by_class"]["study"] > 0
    # a held market's read is never held back, whoever asks
    n = len(v.gw.sent)
    for _ in range(50):
        assert v.gget_study("/v1/markets/%s/bbo" % HELD[0])
    assert len(v.gw.sent) == n + 50
    # a study read without a market (a listing) is paced the same way
    assert v.rc5_report()["rolling_sent"] == len(
        [1 for t_, _p in v.gw.sent if t_ > now[0] - 60.0])
