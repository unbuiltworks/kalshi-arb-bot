"""PMUS_RC4_FUNNEL_FIX (default OFF): the three funnel defects of the live
RC4 05:11Z validation (subscribed 8 of 293, quiet-book depth never fresh,
missing_venue_tick on watched markets), through the production hooks."""
import time
from decimal import Decimal as D

from src import pmus_sports_two_sided as M
from src.pmus_two_sided_ws import TwoSidedWs
from tests.test_l5_hybrid_shadow_e2e import eng, hold, recs  # noqa: F401
from tests.test_pmus_sports_final_gate import g, S1, S2  # noqa: F401
from tests.test_l5_sports_rc4 import Disc, _quiet_ws


def test_funnel_fix_default_off():
    assert M.RC4_FUNNEL_FIX is False


def _many(e, v, monkeypatch, n=30, k=8, fix=True):
    monkeypatch.setattr(M, "RC4_WATCH_SUBSCRIBE", True)
    monkeypatch.setattr(M, "RC4_FUNNEL_FIX", fix)
    monkeypatch.setattr(M, "RANK_WATCH_MAX", k)
    monkeypatch.setattr(M, "RC4_WS_CAP", 24)
    ws = TwoSidedWs(clock=lambda: 100.0, log=lambda *a, **kw: None)
    v.__dict__["ws"] = ws
    e.ws = ws
    names = ["aec-w-%02d" % i for i in range(n)]
    e._rl_disc = Disc({s: {"id": s} for s in names})
    e._rl_scores = {s: (0, {"usd_per_hour": float(i)})
                    for i, s in enumerate(names)}
    return ws, names


def test_empty_hot_tier_left_16_of_24_seats_unused_before_fix(
        eng, monkeypatch):
    e, v, got, _ = eng
    ws, _ = _many(e, v, monkeypatch, fix=False)
    e.drain_ws_events()
    assert e._rc4_tiers["hot"] == [] and len(ws.wanted()) == 8


def test_fix_fills_the_venue_cap_in_reward_order(eng, monkeypatch):
    e, v, got, _ = eng
    ws, names = _many(e, v, monkeypatch)
    e.drain_ws_events()
    assert len(ws.wanted()) == 24
    assert set(ws.wanted()) == set(names[-24:])       # best usd_per_hour
    hold(e, "YES", 1, "0.30")                         # HOT pinned, cap kept
    for _ in range(5):
        e.drain_ws_events()
    assert S1 in ws.wanted() and len(ws.wanted()) == 24


def test_fix_evaluates_every_subscribed_warm_market(eng, monkeypatch):
    e, v, got, _ = eng
    monkeypatch.setattr(M, "L5_HYBRID_SHADOW", True)
    ws, names = _many(e, v, monkeypatch)
    e.drain_ws_events()
    seen = []
    monkeypatch.setattr(M.Engine, "_hybrid_shadow",
                        lambda self, s, *a, **k: seen.append(s))
    e._hybrid_shadow_watched()
    assert len(seen) == 24 and set(seen) <= set(ws.wanted())


def test_resnapshot_interval_bounded_by_freshness(monkeypatch):
    monkeypatch.setenv("PMUS_TWO_SIDED_WS_MAX_QUIET_S", "8")
    assert M.Engine.rc4_resnap_min_s() == M.RC4_RESNAP_MIN_S == 10.0
    monkeypatch.setattr(M, "RC4_FUNNEL_FIX", True)
    assert M.Engine.rc4_resnap_min_s() == 4.0


def test_quiet_book_becomes_fresh_after_resnapshot(eng, monkeypatch):
    e, v, got, _ = eng
    monkeypatch.setattr(M, "RC4_RESNAPSHOT", True)
    monkeypatch.setattr(M, "RC4_FUNNEL_FIX", True)
    ws = _quiet_ws(monkeypatch, 600.0)
    v.__dict__["ws"] = ws
    v.__dict__["_depth"] = {}
    e.__dict__["_rc4_resnap_thread"] = object()
    d, why = M.Engine._hybrid_depth_probe(e, S1)
    assert d is None and "resnapshot_queued" in why

    def top_depth(slug):
        v.__dict__["_depth"][slug] = (time.monotonic(), {
            "bid_qty": D(3), "ask_qty": D(4)})
        return v.__dict__["_depth"][slug][1]
    v.top_depth = top_depth
    assert e._rc4_resnap_once() == 1
    d, why = M.Engine._hybrid_depth_probe(e, S1)
    assert why is None and d["source"] == "public_book_cache"
    # re-queue allowed after max_quiet/2, not 10 s
    e._rc4_resnap_last[S1] = time.monotonic() - 5.0
    assert M.Engine.rc4_request_resnapshot(e, S1) is True


def test_venue_tick_read_in_background_never_invented(eng, monkeypatch):
    e, v, got, _ = eng
    monkeypatch.setattr(M, "RC4_FUNNEL_FIX", True)
    e.__dict__["_rc4_resnap_thread"] = object()
    assert M.Engine.rc4_request_spec(e, S2) is True
    v._spec = {}
    reads = []

    def gget(path):
        reads.append(path)
        tick = None if "nt" in path else "0.001"
        return {"market": {"active": True, "closed": False,
                           "archived": False,
                           "orderPriceMinTickSize": tick}}
    import types
    v.gget = gget
    v.q1 = types.SimpleNamespace(
        _d=lambda x: None if x in (None, "") else D(str(x)))
    # the REAL Venue.spec / _spec_fetch on the fake transport
    v.spec = types.MethodType(M.Venue.spec, v)
    v._spec_fetch = types.MethodType(M.Venue._spec_fetch, v)
    assert e._rc4_spec_once() == 1
    assert reads == ["/v1/market/slug/%s" % S2]
    assert M.spec_tick_known(v._spec[S2][1])
    assert v._spec[S2][1]["tick"] == D("0.001")
    # the venue gives no tick: the default is kept and still not "known"
    M.Engine.rc4_request_spec(e, "aec-nt-x")
    e._rc4_spec_once()
    assert not M.spec_tick_known(v._spec["aec-nt-x"][1])


def test_spec_request_off_without_flag(eng):
    e, v, got, _ = eng
    assert M.Engine.rc4_request_spec(e, S1) is False
    assert "_rc4_spec_want" not in e.__dict__
