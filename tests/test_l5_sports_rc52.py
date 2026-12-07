"""RC5.2 (all default OFF): scope- and fair-aware watch seats
(PMUS_RC5_SEAT_POLICY), a token bucket over public keyless reads
(PMUS_RC5_PUBLIC_RPS) and pool-split reporting (PMUS_RC5_POOL_REPORT).
Subscription, read pacing and reporting only."""
import threading
import types
from decimal import Decimal as D

from src import pmus_sports_two_sided as M
from src import pmus_sports_rewards as R
from src import pmus_sports_live_fair as LF
from src.pmus_two_sided_ws import TwoSidedWs
from tests.test_l5_hybrid_shadow_e2e import eng, hold, recs  # noqa: F401
from tests.test_pmus_sports_final_gate import g, S1, S2  # noqa: F401
from tests.test_l5_sports_rc4 import Disc
from tests.test_l5_sports_rc5_fv_rank import KR

ATP = ["aec-atp-a%d-2026-12-07" % i for i in range(8)]
NBA = ["aec-nba-x%d-y-2026-12-07" % i for i in range(3)]
NHL = ["aec-nhl-p-q-2026-12-07"]


def _setup(e, v, monkeypatch, on=True, cap=6, disc=2, mapped=(), okk=(),
           strict=True, allow=("nba", "atp")):
    monkeypatch.setattr(M, "RC4_WATCH_SUBSCRIBE", True)
    monkeypatch.setattr(M, "RC4_FUNNEL_FIX", True)
    monkeypatch.setattr(M, "RC4_FV_RANK", False)
    monkeypatch.setattr(M, "RC5_SEAT_POLICY", on)
    monkeypatch.setattr(M, "RC5_DISCOVERY_SEATS", disc)
    monkeypatch.setattr(M, "RC4_WS_CAP", cap)
    monkeypatch.setattr(M, "STRICT_SPORTS", strict)
    monkeypatch.setattr(M, "OPEN_GATE_ALLOW_SPORTS", frozenset(allow))
    ws = TwoSidedWs(clock=lambda: 100.0, log=lambda *a, **kw: None)
    v.__dict__["ws"] = ws
    e.ws = ws
    allm = ATP + NBA + NHL
    e._rl_disc = Disc({s: {"id": s} for s in allm})
    e._rl_scores = {s: (0, {"usd_per_hour": 9.0 - i})
                    for i, s in enumerate(ATP)}
    e._rl_scores.update({s: (0, {"usd_per_hour": 0.1}) for s in NBA + NHL})
    kr = KR(set(mapped))
    kr.prio = None
    kr.set_priority = lambda q: setattr(kr, "prio", list(q))
    e._live_fair = types.SimpleNamespace(
        kalshi=kr, last={s: {"ok": True} for s in okk})
    return ws, kr


def _sport(monkeypatch):
    from src import pmus_sports_open_gate as G
    monkeypatch.setattr(G, "sport_of", lambda s: str(s).split("-")[1])


def test_flags_default_off():
    import importlib
    import os
    for k in ("PMUS_RC5_SEAT_POLICY", "PMUS_RC5_PUBLIC_RPS",
              "PMUS_RC5_POOL_REPORT"):
        assert not os.getenv(k)
    assert importlib  # module already imported with a clean environment
    assert M.RC5_SEAT_POLICY is False and M.RC5_PUBLIC_RPS == 0
    assert M.RC5_POOL_REPORT is False and M.RC5_DISCOVERY_SEATS == 4


def test_off_is_reward_order(eng, monkeypatch):
    e, v, got, _ = eng
    _sport(monkeypatch)
    ws, kr = _setup(e, v, monkeypatch, on=False, mapped=NBA)
    e.drain_ws_events()
    assert e._rc4_tiers["warm"] == ATP[:6]
    assert kr.noted == [] and "_rc5_seat_fill" not in e.__dict__


def test_primary_first_discovery_bounded(eng, monkeypatch):
    e, v, got, _ = eng
    _sport(monkeypatch)
    # NHL is priced (tier 2) but out of scope -> discovery, not primary
    ws, kr = _setup(e, v, monkeypatch, mapped=NBA[1:], okk=[NBA[0]] + NHL)
    e.drain_ws_events()
    warm = e._rc4_tiers["warm"]
    assert warm[:3] == [NBA[0], NBA[1], NBA[2]]       # tier 2 then tier 1
    assert len(warm) == 5                             # 3 + 2 discovery
    assert warm[3] == NHL[0] and warm[4] == ATP[0]    # tier, then reward
    f = e._rc5_seat_fill
    assert f["primary_seats"] == 3 and f["discovery_seats_used"] == 2
    assert f["empty_seats"] == 1


def test_discovery_never_displaces_primary(eng, monkeypatch):
    e, v, got, _ = eng
    _sport(monkeypatch)
    ws, kr = _setup(e, v, monkeypatch, cap=3, disc=2)
    e.drain_ws_events()
    assert e._rc4_tiers["warm"] == ATP[:2]            # nothing priced yet
    # the tiers are learned: primaries take every seat, at once, even
    # though the discovery seats are still inside their hold
    kr.mapped = set(NBA)
    e.drain_ws_events()
    assert sorted(e._rc4_tiers["warm"]) == sorted(NBA)
    assert e._rc5_seat_fill["discovery_seats_used"] == 0


def test_zero_discovery_seats_leaves_seats_empty(eng, monkeypatch):
    e, v, got, _ = eng
    _sport(monkeypatch)
    ws, kr = _setup(e, v, monkeypatch, disc=0, mapped=NBA[:1])
    e.drain_ws_events()
    assert e._rc4_tiers["warm"] == NBA[:1]
    assert ws.wanted() == set(NBA[:1])


def test_strict_off_everything_is_in_scope(eng, monkeypatch):
    e, v, got, _ = eng
    _sport(monkeypatch)
    ws, kr = _setup(e, v, monkeypatch, strict=False, mapped=NHL, disc=1)
    e.drain_ws_events()
    assert e._rc4_tiers["warm"] == [NHL[0], ATP[0]]


def test_mapper_queue_in_scope_reward_led_first(eng, monkeypatch):
    e, v, got, _ = eng
    _sport(monkeypatch)
    from src import pmus_reward_led as RL
    monkeypatch.setattr(RL, "LEAGUES", frozenset(["nba"]))
    monkeypatch.setattr(M, "RC4_FV_NOTE_MAX", 5)
    ws, kr = _setup(e, v, monkeypatch)
    e.drain_ws_events()
    assert kr.prio[:3] == sorted(NBA)                 # reward-led league
    assert kr.prio[3:] == ATP[:2] and len(kr.prio) == 5      # bounded
    assert NHL[0] not in kr.noted                     # out of scope


def test_kalshi_ref_resolves_priority_first():
    seen = []
    kr = LF.KalshiRef(get_json=lambda p: {}, clock=lambda: 1000.0,
                      pm_get=lambda p: seen.append(p.rsplit("/", 1)[1]))
    for s in ("a", "b", "c"):
        kr.note(s)
    kr.resolve_once()
    assert seen == ["a", "b", "c"]                    # unset: as before
    del seen[:]
    kr = LF.KalshiRef(get_json=lambda p: {}, clock=lambda: 1000.0,
                      pm_get=lambda p: seen.append(p.rsplit("/", 1)[1]))
    for s in ("a", "b", "c"):
        kr.note(s)
    kr.set_priority(["c", "b"])
    kr.resolve_once()
    assert seen == ["c", "b", "a"]


def test_funnel_seat_counts(eng, monkeypatch):
    e, v, got, _ = eng
    _sport(monkeypatch)
    ws, kr = _setup(e, v, monkeypatch, mapped=NBA[1:], okk=[NBA[0]] + NHL)
    e.drain_ws_events()
    out = M.Engine.rc4_reward_funnel(e, force=True)
    s = out["rc5_seats"]
    assert s["seats_by_tier"] == {"2": 2, "1": 2, "0": 1}
    assert s["in_scope"] == 4 and s["out_of_scope"] == 1
    assert s["discovery_seats_used"] == 2 and s["policy"] is True
    monkeypatch.setattr(M, "RC5_SEAT_POLICY", False)
    assert "rc5_seats" not in M.Engine.rc4_reward_funnel(e, force=True)


# ------------------------------------------------- PMUS_RC5_PUBLIC_RPS

class Gw:
    def __init__(self):
        self.paths = []

    def http_get_json(self, path, timeout=None):
        self.paths.append(path)
        if path.endswith("/bbo"):
            return {"marketData": {"bestBid": "0.40", "bestAsk": "0.42"}}
        if path.endswith("/book"):
            return {"marketData": {"bids": [{"px": "0.40", "qty": "5"}],
                                   "offers": [{"px": "0.42", "qty": "7"}]}}
        return {"market": {"active": True, "closed": False,
                           "archived": False,
                           "orderPriceMinTickSize": "0.01"}}


def _venue(monkeypatch, rps=2.0, burst=4.0, cls=None):
    monkeypatch.setattr(M, "RC5_PUBLIC_RPS", rps)
    monkeypatch.setattr(M, "RC5_PUBLIC_BURST", burst)
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    now = [1000.0]
    monkeypatch.setattr(M.time, "monotonic", lambda: now[0])
    v = object.__new__(M.Venue)
    v.gw = Gw()
    v.q1 = types.SimpleNamespace(
        _d=lambda x: None if x is None else D(str(x)))
    v._spec = {}
    if cls is not None:
        v.__dict__["_rc5_classify"] = lambda s: cls[s]
    return v, now


def test_rps_unset_changes_nothing(monkeypatch):
    v, now = _venue(monkeypatch, rps=0.0, cls={"d": 2})
    for _ in range(50):
        assert v.bbo("d") == {"bid": D("0.40"), "ask": D("0.42")}
    assert len(v.gw.paths) == 50
    assert "rc5_public" not in v.gateway_report()
    assert "_rc5_pub" not in v.__dict__


def test_discovery_deferred_before_priority_and_tracked(monkeypatch):
    v, now = _venue(monkeypatch, cls={"held": 0, "seat": 1, "disc": 2})
    # burst 4: discovery only from the upper half (needs >= 3 tokens)
    assert v.bbo("disc") and v.bbo("disc")            # 4 -> 3 -> 2
    assert v.bbo("disc") is None                      # deferred, no read
    assert v.bbo("seat") and v.bbo("seat")            # 2 -> 0
    assert v.bbo("seat") is None
    n = len(v.gw.paths)
    for _ in range(10):                               # tracked: never
        assert v.bbo("held") is not None
    assert len(v.gw.paths) == n + 10
    r = v.gateway_report()["rc5_public"]
    assert r["deferred_by_route"] == {"GET /v1/markets/:slug/bbo": 2}
    assert r["deferred_by_class"] == {"discovery": 1, "priority": 1}
    assert r["sent_without_token"] == 10 and r["tokens"] == -4.0
    # the overdraw is bounded: one burst later the seats read again
    now[0] += 2.5                                     # +5 tokens -> 1
    assert v.bbo("seat") is not None
    assert v.bbo("disc") is None


def test_sustained_rate_is_capped(monkeypatch):
    v, now = _venue(monkeypatch, rps=2.5, burst=5.0,
                    cls={"seat": 1, "disc": 2})
    for _ in range(600):                              # 60 s, 20 asks/s
        v.bbo("seat")
        v.bbo("disc")
        now[0] += 0.1
    assert len(v.gw.paths) <= 2.5 * 60 + 5
    seat = sum(1 for p in v.gw.paths if "/seat/" in p)
    assert seat > 0.9 * len(v.gw.paths)               # priority wins


def test_no_classifier_never_defers(monkeypatch):
    v, now = _venue(monkeypatch)
    for _ in range(30):
        assert v.bbo("x") is not None
    assert v.gateway_report()["rc5_public"]["deferred"] == 0


def test_spec_cached_for_untracked_reread_for_tracked(monkeypatch):
    v, now = _venue(monkeypatch, rps=50.0, burst=100.0,
                    cls={"held": 0, "disc": 2})
    monkeypatch.setattr(M, "RC5_SPEC_TTL_S", 300.0)
    a = v.spec("disc")
    v.spec("held")
    now[0] += 120.0
    assert v.spec("disc") == a and v.spec("held")
    sp = [p for p in v.gw.paths if "/market/slug/" in p]
    assert sp == ["/v1/market/slug/disc", "/v1/market/slug/held",
                  "/v1/market/slug/held"]
    now[0] += 200.0                                   # past the 300 s
    v.spec("disc")
    assert v.gw.paths.count("/v1/market/slug/disc") == 2
    assert v.gateway_report()["rc5_public"]["spec_cache_served"] == 1


def test_deferred_spec_and_book_serve_memory(monkeypatch):
    v, now = _venue(monkeypatch, rps=0.001, burst=2.0, cls={"disc": 2})
    v.gget("/v1/events?active=true")                  # 2 -> 1 token
    del v.gw.paths[:]
    assert v.spec("disc") is None and v.gw.paths == []      # below reserve
    assert v.top_depth("disc") is None and "disc" not in v.__dict__.get(
        "_depth", {})                                 # not cached as None
    r = v.gateway_report()["rc5_public"]
    assert r["deferred_by_route"] == {"GET /v1/market/slug/:slug": 1,
                                      "GET /v1/markets/:slug/book": 1}


def test_direct_gget_is_counted_never_deferred(monkeypatch):
    v, now = _venue(monkeypatch, rps=1.0, burst=2.0, cls={"disc": 2})
    for _ in range(9):
        v.gget("/v1/events?active=true")
        v.gget_quiet("/v1/markets/disc/book", 1.0)
    assert len(v.gw.paths) == 18
    assert v.gateway_report()["rc5_public"]["sent_without_token"] == 16


def test_engine_read_class(eng, monkeypatch):
    e, v, got, _ = eng
    e.b.d["markets"]["m-open"] = {"done": False}
    e.b.d["markets"]["m-res"] = {"done": True, "pos": {"YES": "3", "NO": "0"},
                                 "orders": {}}
    e.b.d["markets"]["m-flat"] = {"done": True,
                                  "pos": {"YES": "0", "NO": "0"},
                                  "orders": {}}
    e.__dict__["_rc5_prio"] = frozenset(["seat"])
    rc = M.Engine.rc5_read_class
    assert rc(e, "m-open") == 0 and rc(e, "m-res") == 0
    assert rc(e, "m-flat") == 2 and rc(e, "seat") == 1 and rc(e, "z") == 2
    e.b.d["markets"]["bad"] = {"done": True, "pos": {"YES": "x"}}
    assert rc(e, "bad") == 0                          # unsure: never defer


def test_bucket_is_thread_safe(monkeypatch):
    v, now = _venue(monkeypatch, cls={"d": 2})
    ths = [threading.Thread(target=lambda: [v.bbo("d") for _ in range(50)])
           for _ in range(4)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    r = v.gateway_report()["rc5_public"]
    assert len(v.gw.paths) + r["deferred"] == 200 and len(v.gw.paths) == 2


# ------------------------------------------------ PMUS_RC5_POOL_REPORT

def test_pool_class_and_counts():
    assert R.pool_class(5) == "positive" and R.pool_class("0") == "zero"
    for x in (None, "x", -1, float("nan")):
        assert R.pool_class(x) == "unknown"
    assert R.pool_counts([{"pool": 3}, {"pool": 0}, {"pool": 0.0}, {},
                          None]) == {"paying_positive_pool": 1,
                                     "paying_zero_pool": 2,
                                     "paying_unknown_pool": 2}
    assert R.programme_pool_counts([
        {"periods": [{"pool": 0}, {"pool": 2}]}, {"periods": [{"pool": 0}]},
        {"periods": []}, {"id": 1}, None]) == {
            "positive": 1, "zero": 1, "unknown": 3}


def test_paying_period_still_ignores_pool():
    """Reporting only: a zero-pool period is still 'paying' (unchanged)."""
    prog = {"periods": [{"programId": 1, "pool": 0.0, "period": "daily",
                         "df": 1.0, "target": 10.0, "maxSpread": 0.03,
                         "status": "active", "start": None, "end": None}]}
    assert R.paying_period(prog, now=1.7e9) is not None


def test_funnel_pool_split(eng, monkeypatch):
    e, v, got, _ = eng
    _sport(monkeypatch)
    _setup(e, v, monkeypatch, on=False)
    pools = {ATP[0]: 10.0, ATP[1]: 0.0, ATP[2]: None}
    monkeypatch.setattr(
        M.Engine, "_hybrid_reward",
        lambda self, s, mk: ("programme_discovered_not_applied",
                             {"pool": pools[s]}, "x") if s in pools
        else ("no_programme:not_paying_now", {}, "x"))
    base = M.Engine.rc4_reward_funnel(e, force=True)
    assert "paying_positive_pool" not in base
    monkeypatch.setattr(M, "RC5_POOL_REPORT", True)
    out = M.Engine.rc4_reward_funnel(e, force=True)
    assert (out["paying_positive_pool"], out["paying_zero_pool"],
            out["paying_unknown_pool"]) == (1, 1, 1)
    assert out["paying"] == 3 and out["with_programme_pool"]["unknown"] == 12
    assert {k: out[k] for k in base} == base          # nothing else moved
