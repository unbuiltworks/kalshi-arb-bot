"""PMUS_RN1_REWARD_LED (default off): reward-led lane in the existing
controller.

Unit tests for src/pmus_reward_led.py and a REAL-engine runtime test with
the flags on: the real Engine (select, step_market, place, final_gate,
safety checks) runs against a fake VENUE (public gateway reads, order
book, orders) and a fake international FEED. No engine method is
replaced. The run fails on any *_error log line or caught exception.
"""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_reward_led as RL
from src import pmus_rn1_replica as R
from src import pmus_sports_rewards as SR
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_two_sided import FakeVenue

TT = "aec-setkamecz-vanmir-plyole-2026-11-30"
ITF = "aec-itfwo-chapot-aisjad-2026-11-30"
NBA = "aec-nba-bos-sa-2026-11-29"
DOTA = "aec-dota2-tdr-lge-2026-11-30"


# ------------------------------------------------------------- pure units
def test_categories_and_major_sports_stay_trading_led():
    assert RL.category(TT) == "table_tennis"
    assert RL.category(ITF) == "itf_tennis"
    assert RL.category(DOTA) == "esports"
    assert RL.category("aec-atpdb-a-b-2026-11-30") == "atp_doubles"
    for s in (NBA, "aec-nfl-a-b-2026-11-30", "aec-atp-a-b-2026-11-30",
              "aec-wta-a-b-2026-11-30", "aec-cfb-a-b-2026-11-30"):
        assert RL.category(s) == "trading_led"
        assert not RL.is_reward_led_league(s)


def test_flags_default_off(monkeypatch):
    import importlib
    for k in list(__import__("os").environ):
        if k.startswith("PMUS_RN1_REWARD_LED"):
            monkeypatch.delenv(k)
    m = importlib.reload(RL)
    assert m.ON is False and m.QTY == D("5") and m.MARKETS == 1
    assert m.PREGAME_FACTOR == 0.0
    assert m.resolve_intl(lambda p: 1 / 0, TT, ["A B", "C D"]) is None
    assert m.kalshi_series("itfwo") is None


def book(bids, asks):
    return {"bids": [{"px": {"value": str(p)}, "qty": str(q)}
                     for p, q in bids],
            "offers": [{"px": {"value": str(p)}, "qty": str(q)}
                       for p, q in asks]}


PER = {"df": 0.5, "targetSize": 4800.0, "maxSpread": None,
       "pool_rate_usd_s": 17 / (3 * 3600.0), "programId": "tt_live",
       "period": "live", "pool": 17, "start": "2026-11-25T00:00:00Z"}


def test_score_uses_live_competing_depth_and_skips_pregame():
    thin = book([(0.37, 14), (0.30, 5000)], [(0.60, 12), (0.67, 5000)])
    deep = book([(0.37, 5000)], [(0.60, 5000)])
    a = RL.score(thin, PER, 5, 0.01, live=True)
    b = RL.score(deep, PER, 5, 0.01, live=True)
    assert a["score"] > b["score"] > 0
    assert a["capital_usd"] == round(5 * (0.37 + 0.40), 4)
    assert a["worst_one_leg_usd"] == round(5 * 0.40, 4)
    assert a["cons_share"] == pytest.approx(a["raw_share"] * RL.CONS_FACTOR, abs=1e-5)
    # pre-game-only estimate: skipped by default (thin pre-game books)
    assert RL.score(thin, PER, 5, 0.01, live=False)["why"] == \
        "pregame_estimate_skipped"


def test_side_ev_is_conservative_and_reward_free():
    band = {"p": D("0.50"), "lo": D("0.48"), "hi": D("0.52")}
    assert RL.side_ev(band, "YES", D("0.47"), 5) == D("0.05")
    assert RL.side_ev(band, "YES", D("0.49"), 5) < 0
    assert RL.side_ev(band, "NO", D("0.47"), 5) == D("0.05")
    assert RL.side_ev(None, "YES", D("0.1"), 5) is None


def test_discovery_pages_whole_universe_within_budget():
    calls = []

    def get(path):
        calls.append(path)
        syms = [x.split("=", 1)[1] for x in path.split("?", 1)[1].split("&")]
        return {"programs": [{"marketSlug": s, "timePeriods": [{
            "programId": "p", "programType": "liquidityProgram",
            "start": "2026-11-25T00:00:00Z", "rewardPool": 17,
            "status": "active", "discountFactor": 0.5,
            "targetSize": 4800, "period": "live"}]} for s in syms
            if "setka" in s]}
    clk = [1000.0]
    d = RL.Discovery(get, clock=lambda: clk[0], reqs=2, refresh_s=900)
    uni = ["aec-setkamecz-a%03d-b-2026-11-30" % i for i in range(150)] + \
        ["aec-nba-a%03d-b-2026-11-30" % i for i in range(150)]
    d.feed(uni)
    d.step()
    assert len(calls) == 2                       # budget per cycle
    d.step()
    d.step()
    assert d.coverage()["fresh"] == 300          # whole slate, 5 requests
    assert d.coverage()["with_programme"] == 150
    assert len(d.periods) == 1                   # cached per programme
    n = len(calls)
    d.step()
    assert len(calls) == n                       # cached until refresh
    clk[0] += 901
    d.step()
    assert len(calls) == n + 2


def test_intl_table_tennis_and_doubles_unique_match(monkeypatch):
    monkeypatch.setenv("PMUS_RN1_REWARD_LED_FAIR", "1")

    def ev(slug, outs, toks=("t1", "t2"), closed=False):
        return {"slug": slug, "closed": closed, "markets": [{
            "slug": slug, "sportsMarketType": "moneyline",
            "outcomes": json.dumps(outs), "clobTokenIds": json.dumps(toks)}]}

    res = {"events": [ev("setkamecz-alan-mirosla-2026-11-30",
                         ["Plyska Oleh", "Vana Miroslav"])]}
    g = lambda p: res                                         # noqa: E731
    # swapped order: intl's SECOND token is PMUS YES
    assert RL.resolve_intl(g, TT, ["Vana Miroslav", "Plyska Oleh"]) == "t2"
    # a different opponent: no match
    assert RL.resolve_intl(g, TT, ["Vana Miroslav", "Sys Alan"]) is None
    # two candidates: ambiguous -> None
    res["events"].append(ev("setkamecz-x-y-2026-11-30",
                            ["Vana Miroslav", "Plyska Oleh"], ("u1", "u2")))
    assert RL.resolve_intl(g, TT, ["Vana Miroslav", "Plyska Oleh"]) is None
    res2 = {"events": [ev("atp-doubles-browkuh-penaper-2026-11-29",
                          ["Brown/Kuhar", "Pena/Perez"])]}
    assert RL.resolve_intl(lambda p: res2, "aec-atpdb-brownkuhar-depenperez-"
                           "2026-11-29", ["Brown A / Kuhar B",
                                          "De Pena C / Perez D"]) == "t1"
    # singles events never match a doubles market
    res3 = {"events": [ev("atp-brown-kuhar-2026-11-29",
                          ["Brown/Kuhar", "Pena/Perez"])]}
    assert RL.resolve_intl(lambda p: res3, "aec-atpdb-brownkuhar-depenperez-"
                           "2026-11-29", ["Brown A / Kuhar B",
                                          "De Pena C / Perez D"]) is None


def test_kalshi_itf_series_and_match_rule(monkeypatch):
    from src import pmus_sports_kalshi as KS
    from src import pmus_sports_live_fair as LF
    assert KS.series_of("itfwo") is None            # flag off: unchanged
    monkeypatch.setenv("PMUS_RN1_REWARD_LED_FAIR", "1")
    assert KS.series_of("itfwo") == "KXITFWMATCH"
    assert KS.series_of("nba") == "KXNBAGAME"
    pm = {"gameStartTime": "2026-11-30T06:30:00Z", "marketSides": [
        {"long": True, "description": "Chandana Potugari",
         "team": {"name": "Chandana Potugari"}},
        {"long": False, "description": "Aishwarya Jadhav",
         "team": {"name": "Aishwarya Jadhav"}}]}
    rule = "If %s wins the Potugari vs Jadhav professional tennis match " \
        "in the 2026 W15 Round of 16 after a ball has been played"
    ks = [{"ticker": "KXITFWMATCH-26NOV30POTJAD-POT",
           "event_ticker": "KXITFWMATCH-26NOV30POTJAD",
           "yes_sub_title": "Chandana Potugari", "market_type": "binary",
           "rules_primary": rule % "Chandana Potugari"},
          {"ticker": "KXITFWMATCH-26NOV30POTJAD-JAD",
           "event_ticker": "KXITFWMATCH-26NOV30POTJAD",
           "yes_sub_title": "Aishwarya Jadhav", "market_type": "binary",
           "rules_primary": rule % "Aishwarya Jadhav"}]
    assert LF.kalshi_resolve(ITF, pm, ks) == {
        "ticker": "KXITFWMATCH-26NOV30POTJAD-POT"}
    ks[0]["rules_primary"] = "If X wins set 1 of the match"
    assert LF.kalshi_resolve(ITF, pm, ks)["why"]


def test_esports_format_parser_and_esports_stay_fail_closed():
    assert RL.esports_format({"title": "A vs B (BO3) - X",
                              "score": "000-000|0-2|Bo3"}) == 3
    assert RL.esports_format({"title": "A vs B (BO3)",
                              "score": "1-0|Bo5"}) is None   # disagree
    assert RL.esports_format({"title": "A vs B"}) is None
    assert not RL.fair_mapped(DOTA)
    assert M.late_for(DOTA, {"type": "esports", "score": "0-0"}) == \
        "esports_format_unknown"


def test_reconcile_labels_only_paid_as_realized():
    now = 1_800_000_000.0
    tags = {TT: [{"programId": "p", "day": "2026-11-29",
                  "tagged_at": now - 5 * 86400, "category": "table_tennis"}],
            ITF: [{"programId": "q", "day": "2026-11-29",
                   "tagged_at": now - 1 * 86400, "category": "itf_tennis"}],
            DOTA: [{"programId": "r", "day": "2026-11-29",
                    "tagged_at": now - 5 * 86400, "category": "esports"}]}
    rows = [{"marketSlug": TT, "reward": "0.40", "status": "PAID"},
            {"marketSlug": ITF, "reward": "0.20", "status": "PENDING"},
            {"marketSlug": NBA, "reward": "9", "status": "PAID"}]
    r = RL.reconcile(tags, rows, now)
    m = r["markets"]
    assert m[TT]["status"] == "credited" and m[TT]["paid_usd"] == "0.40"
    assert m[ITF]["status"] == "awaiting" and m[ITF]["paid_usd"] == "0"
    assert m[DOTA]["status"] == "not_credited"
    assert NBA not in m


# ---------------------------------------------------- real-engine runtime
PM_MARKETS = {
    TT: {"slug": TT, "outcomes": json.dumps(["Vana Miroslav", "Plyska Oleh"]),
         "marketSides": [{"long": True, "description": "Vana Miroslav",
                          "team": {"name": "Vana Miroslav"}},
                         {"long": False, "description": "Plyska Oleh",
                          "team": {"name": "Plyska Oleh"}}]}}
INTL_EVENTS = {"events": [{
    "slug": "setkamecz-vana-plyska-2026-11-30", "closed": False,
    "markets": [{"slug": "setkamecz-vana-plyska-2026-11-30",
                 "sportsMarketType": "moneyline",
                 "outcomes": json.dumps(["Vana Miroslav", "Plyska Oleh"]),
                 "clobTokenIds": json.dumps(["tok-tt", "tok-tt-no"])}]}]}


def gamma_get(path):
    """Fake international PUBLIC API (external data source)."""
    if path.startswith("/public-search?"):
        return INTL_EVENTS
    return []


def make_guard():
    """The REAL international guard (no socket thread): its real resolver
    maps the market (incl. the new table-tennis name match) and its real
    book is fed one socket 'book' message."""
    from src import pmus_sports_xv as XV
    g = XV.IntlGuard(lambda p: {"market": PM_MARKETS.get(
        p.rsplit("/", 1)[-1], {})}, gamma_get, require=False)
    return g


def intl_quote(g, tok, bid, ask):
    g.intl.ingest({"event_type": "book", "asset_id": tok,
                   "bids": [{"price": str(bid), "size": "100"}],
                   "asks": [{"price": str(ask), "size": "100"}]})


class RLVenue(FakeVenue):
    """Fake VENUE: per-market BBO/books, the incentives listing and the
    order path. Everything the engine decides runs for real."""

    def __init__(self):
        super().__init__()
        self.targets = []
        self.bbos = {}
        self.books = {}
        self.programs = {}
        self.states = {}
        self.inc_calls = 0
        self.guard = make_guard()

    def live_sports(self):
        return list(self.targets)

    def pregame_sports(self):
        return []

    def bbo(self, slug):
        b, a = self.bbos.get(slug, (self.bid, self.ask))
        return {"bid": b, "ask": a}

    def top_depth(self, slug):
        b, a = self.bbos.get(slug, (self.bid, self.ask))
        return {"bid": b, "bid_qty": D("1000"), "ask": a,
                "ask_qty": D("1000")}

    def gget(self, path):
        if path.startswith("/v1/incentives?"):
            self.inc_calls += 1
            syms = [x.split("=", 1)[1] for x in
                    path.split("?", 1)[1].split("&")]
            return {"programs": [dict(self.programs[s], marketSlug=s)
                                 for s in syms if s in self.programs]}
        if path.endswith("/book"):
            slug = path.split("/")[3]
            return {"marketData": self.books.get(slug, {})}
        return {}


def tt_program():
    return {"timePeriods": [{
        "programId": "table_tennis_moneyline_live_20261018",
        "programType": "liquidityProgram",
        "start": "2026-11-18T00:00:00Z", "rewardPool": 17,
        "status": "active", "discountFactor": 0.5, "targetSize": 4800,
        "period": "live"}], "instrumentState": "INSTRUMENT_STATE_OPEN",
        "eventStartTime": "2026-11-29 08:00:00+00"}


def tgt(slug, b, a):
    return {"slug": slug, "market_meta": {"bestBidQuote": str(b),
                                          "bestAskQuote": str(a)}}


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.setenv("PMUS_RN1_REWARD_LED_FAIR", "1")
    monkeypatch.setattr(R, "ON", True)
    monkeypatch.setenv(M.ENABLED_ENV, "YES")
    for mod, name, val in (
            (M, "TOTAL_CAP", D("50")), (M, "MAX_MARKETS", 2),
            (M, "MAX_TRACKED", 4), (M, "SLATE", "live"),
            (M, "STRICT_SPORTS", True),
            (M, "OPEN_GATE_ALLOW_SPORTS",
             frozenset({"nba", "setkamecz", "itfwo", "dota2"})),
            (M, "RN1_FAIR_STABLE_S", 0.0), (M, "PILOT_LOSS_USD", D("6.50")),
            (M, "RN1_PREGAME_QTY", None), (M, "RN1_LIVE_QTY", None),
            (R, "QTY", D("1")), (R, "TOTAL_SPEND_USD", D("60")),
            (R, "TOTAL_UNMATCHED_USD", D("10")),
            (R, "PER_MARKET_USD", D("12")),
            (R, "RESIDUAL_CAP_USD", D("10")),
            (RL, "ON", True), (RL, "QTY", D("5")), (RL, "MARKETS", 1),
            (RL, "RESERVE", 1), (RL, "DISC_EVERY_S", 0.0),
            (RL, "SCORE_TTL_S", 0.0)):
        monkeypatch.setattr(mod, name, val)
    monkeypatch.setattr(M, "_CEIL", {})
    logs = []
    real_log = M.log

    def rec(event, **kw):
        logs.append((event, kw))
        return real_log(event, **kw)
    monkeypatch.setattr(M, "log", rec)       # recorder only; forwards
    v = RLVenue()
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    e._rget = SR.SpacedGet(v.gget, gap_s=0.0)  # no 0.5 s spacing in tests
    yield {"e": e, "v": v, "logs": logs}
    bad = [(ev, kw) for ev, kw in logs if ev.endswith("_error") or
           "exception" in json.dumps(kw, default=str).lower() or
           "traceback" in json.dumps(kw, default=str).lower()]
    assert bad == [], bad


def opened(v, slug=None):
    return [o for o in v.orders.values() if o["open"] and
            (slug is None or o["slug"] == slug)]


def setup_markets(v, tt_fair=True):
    v.targets = [tgt(NBA, "0.47", "0.49"), tgt("aec-nba-den-tor-2026-11-29",
                                              "0.46", "0.48"),
                 tgt(TT, "0.45", "0.47")]
    v.bbos = {NBA: (D("0.47"), D("0.49")),
              "aec-nba-den-tor-2026-11-29": (D("0.46"), D("0.48")),
              TT: (D("0.45"), D("0.47"))}
    v.programs = {TT: tt_program()}
    v.books = {TT: book([(0.45, 10), (0.38, 5000)], [(0.47, 12), (0.54, 5000)])}
    v.guard._resolve_one(TT)
    assert v.guard.token(TT) == "tok-tt"
    if tt_fair:
        intl_quote(v.guard, "tok-tt", "0.455", "0.465")


def check_limits(e, v):
    """Every existing limit holds over all open orders + positions."""
    for s, mk in e.b.d["markets"].items():
        for o in mk["orders"].values():
            if o.get("open"):
                assert D(str(o["qty"])) <= e.order_clip(s, o.get("stage"))
    assert e.b.total_unmatched() <= R.TOTAL_UNMATCHED_USD
    assert len(e.sports_active()) <= M.MAX_TRACKED
    assert e.slots_used() <= M.MAX_MARKETS


def run_cycle(e, v):
    # a clean, current pilot-meter result (what the audit round stores
    # after reconciling venue fills); the stop checks themselves run real
    e._pilot = {"realized_net_usd": "0", "open_residual_worst_usd": "0",
                "unconfirmed": False}
    e._pilot_at = time.monotonic()
    e.select(v.account())
    for s in list(e.active()):
        e.step_market(s)


def test_runtime_a_qualifying_reward_led_market_gets_capital(rt):
    e, v = rt["e"], rt["v"]
    setup_markets(v, tt_fair=True)
    run_cycle(e, v)
    act = set(e.active())
    assert TT in act, rt["logs"][-20:]
    assert e.b.d["markets"][TT]["reward_led"]["programId"] == \
        "table_tennis_moneyline_live_20261018"
    assert e.b.d["reward_led_tags"][TT][0]["category"] == "table_tennis"
    # trading-led keeps the remaining slot alongside it
    assert len(act - {TT}) == 1
    tt = opened(v, TT)
    assert tt, [x for x in rt["logs"] if x[0] in ("REWARD_LED_RANK",)]
    assert {str(o["qty"]) for o in tt} == {"5"}
    # trading EV >= 0 at the final quantity vs the conservative band
    band = e.rl_band(TT)
    for o in tt:
        assert RL.side_ev(band, o["side"], o["px"], o["qty"]) >= 0
    # trading-led orders keep the account clip
    for o in opened(v):
        if o["slug"] != TT:
            assert o["qty"] == D("1")
    check_limits(e, v)
    # the final gate refuses an EV-negative reward-led bid of any size
    intl_quote(v.guard, "tok-tt", "0.40", "0.41")     # fair drops
    assert e.final_gate(TT, "YES", D("0.44"), D("5"), "rn1_open") \
        .startswith("reward_led_trading_ev_negative")
    assert e.final_gate(TT, "YES", D("0.44"), D("1"), "rn1_open") \
        .startswith("reward_led_trading_ev_negative")
    intl_quote(v.guard, "tok-tt", "0.455", "0.465")
    # and a size above the reward-led clip
    assert e.final_gate(TT, "YES", D("0.40"), D("6"), "rn1_open") \
        .startswith("size_above_maximum")
    # replenish after a fill while EV stays >= 0
    o = tt[0]
    o.update(filled=o["qty"], open=False)
    run_cycle(e, v)
    assert opened(v, TT)
    check_limits(e, v)


def test_runtime_b_no_qualifying_reward_led_capacity_goes_trading_led(rt):
    e, v = rt["e"], rt["v"]
    setup_markets(v, tt_fair=False)          # no independent fair for TT
    run_cycle(e, v)
    act = set(e.active())
    # every slot is used by the ordinary trading-led path (which may pick
    # any market, as before); nothing is reward-led, nothing is sized up
    assert len(act) == 2
    assert e.rl_active() == []
    assert not e.b.d.get("reward_led_tags")
    assert opened(v) and all(o["qty"] == D("1") for o in opened(v))
    rank = [kw for ev, kw in rt["logs"] if ev == "REWARD_LED_RANK"]
    assert rank and rank[-1]["qualifying"] == 0
    check_limits(e, v)


def test_runtime_soft_reserve_rotates_in_and_out(rt):
    e, v = rt["e"], rt["v"]
    setup_markets(v, tt_fair=False)
    full_slate = list(v.targets)
    v.targets = [t for t in full_slate if t["slug"] != TT]
    run_cycle(e, v)
    assert TT not in e.active()               # slots went to trading-led
    assert e.full()
    v.targets = full_slate                    # the TT match comes on
    # fair appears: a FLAT trading-led market with nothing resting yields
    for s in list(e.active()):
        mk = e.b.m(s)
        for oid, o in mk["orders"].items():
            if o.get("open"):
                v.cancel(oid)
                o["open"] = False
    intl_quote(v.guard, "tok-tt", "0.455", "0.465")
    run_cycle(e, v)
    assert TT in e.active()
    assert any(kw.get("why") == "reward_led_soft_reserve"
               for ev, kw in rt["logs"] if ev == "released_flat_market")
    check_limits(e, v)
    # estimate deteriorates (fair gone): orders pulled, market released
    RL_ROT = RL.ROTATE_S
    try:
        RL.ROTATE_S = 0.0
        v.guard.intl.top.pop("tok-tt")
        run_cycle(e, v)
        run_cycle(e, v)
    finally:
        RL.ROTATE_S = RL_ROT
    assert not opened(v, TT)
    assert TT not in e.active()
    check_limits(e, v)


def test_runtime_risk_allowance_refuses_and_falls_back(rt, monkeypatch):
    """Every 5-contract bid must fit the remaining campaign stop counting
    resting and reserved orders: a candidate that cannot fit is not
    reward-led at all; a held one whose room shrank quotes the account
    clip instead."""
    e, v = rt["e"], rt["v"]
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("2.00"))
    setup_markets(v, tt_fair=True)
    run_cycle(e, v)
    assert e.rl_active() == []
    rank = [kw for ev, kw in rt["logs"] if ev == "REWARD_LED_RANK"]
    assert rank[-1]["rejected"].get("no_side_with_ev_and_room") == 1
    assert all(o["qty"] <= D("1") for o in opened(v))
    check_limits(e, v)


def test_runtime_held_market_falls_back_when_room_shrinks(rt, monkeypatch):
    e, v = rt["e"], rt["v"]
    setup_markets(v, tt_fair=True)
    run_cycle(e, v)
    assert e.rl_active() == [TT]
    assert {o["qty"] for o in opened(v, TT)} == {D("5")}
    for oid, o in list(v.orders.items()):          # venue cancels all
        o["open"] = False
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("2.00"))
    for s_ in list(e.active()):
        e.step_market(s_)
    assert all(o["qty"] <= D("1") for o in opened(v))
    check_limits(e, v)


def test_runtime_discovery_runs_24_7_across_simulated_hours(rt, monkeypatch):
    """Overnight table tennis / ITF between US events: every hour's slate
    is discovered, including while every slot is full."""
    e, v = rt["e"], rt["v"]
    clk = [time.time()]
    monkeypatch.setattr(RL.time, "time", lambda: clk[0])
    disc = e.rl_disc()
    disc.clock = lambda: clk[0]
    seen_by_hour = []
    for h in range(24):
        us = 0 <= (h + 5) % 24 < 6 or (h + 5) % 24 >= 23  # 18-24 ET
        slate = [tgt("aec-setkamecz-p%02da-p%02db-2026-11-30" % (h, h),
                     "0.45", "0.47"),
                 tgt("aec-itfwo-q%02da-q%02db-2026-11-30" % (h, h),
                     "0.40", "0.44")]
        if us:
            slate.append(tgt("aec-nba-t%02da-t%02db-2026-11-29" % (h, h),
                             "0.47", "0.49"))
        v.targets = slate
        for t in slate:
            v.programs[t["slug"]] = tt_program()
            v.bbos[t["slug"]] = (D(t["market_meta"]["bestBidQuote"]),
                                 D(t["market_meta"]["bestAskQuote"]))
        run_cycle(e, v)
        now = clk[0]
        fresh = [t["slug"] for t in slate
                 if now - disc.seen.get(t["slug"], -1e18) <=
                 disc.refresh_s]
        seen_by_hour.append(len(fresh) == len(slate))
        check_limits(e, v)
        clk[0] += 3600.0
    assert all(seen_by_hour), seen_by_hour
    assert disc.coverage()["with_programme"] >= 48


def test_league_order_default_off_and_on(monkeypatch):
    from src import pmus_reward_led as RL_
    assert RL_.league_rank("aec-itfwo-a-b-2026-11-29") == 0
    monkeypatch.setattr(RL_, "LEAGUE_ORDER", True)
    monkeypatch.setattr(RL_, "LEAGUE_LIST", ("setkamecz", "itfwo"))
    monkeypatch.setattr(RL_, "LEAGUES", frozenset(("setkamecz", "itfwo")))
    assert RL_.league_rank("aec-setkamecz-a-b-2026-11-29") == 0
    assert RL_.league_rank("aec-itfwo-a-b-2026-11-29") == 1
    assert RL_.league_rank("aec-nba-a-b-2026-11-29") == 2


def test_qualifying_two_sided_within_max_spread():
    from src import pmus_reward_led as RL_
    bbo = {"bid": "0.46", "ask": "0.52"}
    yes = {"side": "YES", "px": "0.46", "open": True}
    no = {"side": "NO", "px": "0.48", "open": True}
    assert RL_.qualifying({"a": yes, "b": no}, bbo, 0.045)
    assert not RL_.qualifying({"a": yes}, bbo, 0.045)          # one-sided
    assert not RL_.qualifying({"a": yes, "b": no}, bbo, 0.02)  # too wide
    assert not RL_.qualifying({"a": dict(yes, open=False), "b": no}, bbo,
                              None)
