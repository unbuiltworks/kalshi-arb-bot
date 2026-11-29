"""Controller hooks for spread / total / prop markets
(src/pmus_market_hooks.py), unit level and through the real Engine:
default off, admission only with a fresh strict verification, per-EVENT
caps, side blocks, the late cutoff on line markets, and the existing
limits (loss stops, campaign caps, watchdog registry) covering the new
market types."""
import copy
import json
import pathlib
import time
from datetime import datetime
from decimal import Decimal as D

import pytest

from src import pmus_directional_alloc as DA
from src import pmus_market_hooks as MH
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_enabled_mode_safety import en, quotes  # noqa: F401
from tests.test_pmus_sports_continuous_controller import resting

FX = json.loads((pathlib.Path(__file__).parent / "fixtures" /
                 "market_types_20261129.json").read_text())
EV = "nba-lal-mem-2026-11-29"
ML = "aec-" + EV
SPREAD = "asc-nba-lal-mem-2026-11-29-neg-1pt5"
TOTAL = "tsc-nba-lal-mem-2026-11-29-201pt5"
PROP = "astatc-nba-lal-mem-2026-11-29-pts-ausrea-gte20"
#: the fixture game's start (the venue's own gameStartTime)
START = datetime.fromisoformat(
    FX[EV]["us"][0]["gameStartTime"].replace("Z", "+00:00")).timestamp()


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class Intl:
    def __init__(self, clock):
        self.clock = clock
        self.q = {}

    def fresh(self, tok, max_age):
        it = self.q.get(tok)
        return it if it and self.clock() - it["t"] <= max_age else None


class Guard:
    """The parts of XV.IntlGuard the hooks and the engine touch."""
    require = True
    max_age = 20.0
    margin_ticks = 1

    def __init__(self, clock):
        self.resolved, self.stats = {}, {"blocked": 0}
        self.intl = Intl(clock)
        self.resolver_override = None

    def token(self, slug):
        return self.resolved.get(slug)

    def known(self, slug):
        return slug in self.resolved

    def prefetch(self, slugs):
        pass

    def track(self, slugs):
        pass

    def verdict(self, slug, prices, tick):
        return {"ok": True, "why": "intl_confirms"}

    def status(self):
        return {}


def make(monkeypatch, kinds="moneyline,spread,total,prop", t=START - 3600,
         **env):
    monkeypatch.setenv("PMUS_RN1_MARKET_TYPES", kinds)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(MH, "_SIBLING", {})
    clock = Clock(t)
    fx = copy.deepcopy(FX[EV])
    reads = []

    def pm_get(path):
        reads.append(path)
        return {"event": {"slug": EV, "markets": fx["us"]}}

    def gamma_get(path):
        reads.append(path)
        return fx["intl"]
    mt = MH.MarketTypes(pm_get, gamma_get, clock=clock,
                        kinds=MH.enabled_kinds())
    mt.fx, mt.reads, mt.clk = fx, reads, clock
    g = Guard(clock)
    mt.note_siblings([{"slug": ML, "game_start": START}])
    mt.refresh_once(sleep=lambda s: None)
    mt.feed_guard(g)
    return mt, g


# ------------------------------------------------------------- flag / config
def test_default_is_moneyline_only_and_starts_nothing(monkeypatch):
    monkeypatch.delenv("PMUS_RN1_MARKET_TYPES", raising=False)
    assert MH.enabled_kinds() == ("moneyline",)
    assert MH.start(object(), None) is None
    out = [{"slug": ML}]
    assert MH.slate(None, out) is out
    st = {"a": 1}
    monkeypatch.setattr(MH, "_SIBLING", {})
    assert MH.alias_states(st) is st and st == {"a": 1}


def test_flag_parsing_and_unknown_word_fails_closed(monkeypatch):
    assert MH.enabled_kinds("moneyline,spread,total") == (
        "moneyline", "spread", "total")
    assert MH.enabled_kinds("spread") == ("moneyline", "spread")
    assert "team_total" not in MH.enabled_kinds("total")
    monkeypatch.setenv("PMUS_RN1_MARKET_TYPES", "moneyline,spreads")
    logs = []
    assert MH.unknown_words() == ("spreads",)
    assert MH.start(object(), lambda k, **kw: logs.append(k)) is None
    assert logs == ["market_types_config_error"]


def test_engine_default_has_no_market_types(en):                # noqa: F811
    e, _v, _ = en
    assert e.mkt is None
    assert e.mkt_admit_why(SPREAD) is None
    assert e.mkt_same_event_ok(SPREAD, ML) is False
    assert e.mkt_event_full(SPREAD) is False


# ------------------------------------------------------------ verification
def test_refresh_verifies_and_offers_candidates(monkeypatch):
    mt, g = make(monkeypatch, PMUS_RN1_PROP_YES_ONLY="1")
    assert mt.verified(SPREAD)["kind"] == "spread"
    assert mt.verified(TOTAL)["sides"] == ("YES", "NO")
    assert mt.verified(PROP)["sides"] == ("YES",)
    assert g.token(SPREAD) == mt.token(SPREAD) is not None
    slugs = {t["slug"] for t in mt.targets()}
    assert SPREAD in slugs and TOTAL in slugs
    assert all(set(t) == {"slug", "game_start", "market_meta"}
               for t in mt.targets())
    # an alternate line with no exact twin is counted, never offered
    assert "asc-nba-lal-mem-2026-11-29-pos-20pt5" not in mt.res
    assert mt.why.get("spread:no_exact_line", 0) >= 1
    # reads were the two public endpoints only
    assert set(mt.reads) == {"/v1/events/slug/" + EV, "/events?slug=" + EV}


def test_props_refused_without_the_yes_only_opt_in(monkeypatch):
    mt, _g = make(monkeypatch)
    assert mt.verified(PROP) is None
    assert mt.why.get("prop:prop_dnp_void_vs_no", 0) >= 1


def test_prop_stat_allowlist(monkeypatch):
    mt, _g = make(monkeypatch, PMUS_RN1_PROP_YES_ONLY="1")
    assert not any(r["stat"] in ("threes", "blocks", "steals")
                   for r in mt.res.values())
    assert mt.why.get("prop:prop_stat_not_enabled", 0) >= 1


def test_book_fair_mode_only_widens_and_only_line_markets(monkeypatch):
    mt, g = make(monkeypatch)
    assert mt.fair_mode == "mid"
    assert mt.widen_band(TOTAL, g, D("0.50"), D("0.51"), "intl") == (
        D("0.50"), D("0.51"), "intl")
    mt, g = make(monkeypatch, PMUS_RN1_MKT_FAIR_MODE="book")
    assert mt.fair_mode == "book" and mt.max_intl_spread == 0.08
    tok = mt.token(TOTAL)
    g.intl.q[tok] = {"bid": 0.46, "ask": 0.56, "t": mt.clk()}
    lo, hi, src = mt.widen_band(TOTAL, g, D("0.50"), D("0.51"), "intl")
    assert (lo, hi, src) == (D("0.46"), D("0.56"), "intl_book")
    # never narrower than the settled band
    g.intl.q[tok] = {"bid": 0.505, "ask": 0.507, "t": mt.clk()}
    assert mt.widen_band(TOTAL, g, D("0.50"), D("0.51"), "intl")[:2] == (
        D("0.50"), D("0.51"))
    # moneylines are never touched; no quote = unchanged (bid refused by
    # side_why); the width limit is the book one
    assert mt.widen_band(ML, g, D("0.5"), D("0.51"), "intl")[2] == "intl"
    g.intl.q.pop(tok)
    assert mt.widen_band(TOTAL, g, D("0.5"), D("0.51"), "intl")[2] == "intl"
    assert mt.side_why(TOTAL, "YES", guard=g, state=None) == \
        "no_fresh_intl_quote"
    g.intl.q[tok] = {"bid": 0.40, "ask": 0.47, "t": mt.clk()}
    assert mt.side_why(TOTAL, "YES", guard=g, state=None) is None
    g.intl.q[tok] = {"bid": 0.40, "ask": 0.50, "t": mt.clk()}
    assert mt.side_why(TOTAL, "YES", guard=g, state=None).startswith(
        "intl_book_too_wide")
    mt, g = make(monkeypatch, PMUS_RN1_MKT_FAIR_MODE="junk")
    assert mt.fair_mode == "mid"


def test_family_refuse_list_and_allowlist(monkeypatch):
    """Families whose international book is not independent are never
    admitted; an allowlist narrows further; a malformed one admits
    nothing."""
    mt, _g = make(monkeypatch)
    assert mt.refuse == set() and mt.families is None
    mt, _g = make(monkeypatch, PMUS_RN1_MKT_REFUSE="nba:spread:fg")
    assert mt.verified(SPREAD) is None and mt.verified(TOTAL) is not None
    assert mt.why.get("spread:family_not_independent", 0) >= 1
    mt, _g = make(monkeypatch, PMUS_RN1_MKT_REFUSE="",
                  PMUS_RN1_MKT_FAMILIES="nba:spread:fg")
    assert mt.verified(SPREAD) is not None and mt.verified(TOTAL) is None
    assert mt.why.get("total:family_not_allowlisted", 0) >= 1
    mt, _g = make(monkeypatch, PMUS_RN1_MKT_FAMILIES="nba-spread")
    assert mt.res == {}


def test_kind_not_listed_is_never_read(monkeypatch):
    mt, _g = make(monkeypatch, kinds="moneyline,total")
    assert {r["kind"] for r in mt.res.values()} == {"total"}


def test_verification_expires_and_the_guard_loses_the_token(monkeypatch):
    mt, g = make(monkeypatch)
    tok = mt.token(SPREAD)
    assert g.token(SPREAD) == tok
    mt.clk.t += mt.max_age_s + 1
    assert mt.verified(SPREAD) is None
    mt.feed_guard(g)
    assert g.token(SPREAD) is None
    assert mt.admit_why(SPREAD, guard=g, state=None).startswith("unverified")


def test_lost_verification_on_reread_removes_the_market(monkeypatch):
    mt, g = make(monkeypatch)
    for m in mt.fx["intl"][0]["markets"]:
        if m["slug"] == "nba-lal-mem-2026-11-29-spread-away-1pt5":
            m["closed"] = True
    mt.clk.t += mt.refresh_s + 1
    mt.refresh_once(sleep=lambda s: None)
    mt.feed_guard(g)
    assert mt.verified(SPREAD) is None and g.token(SPREAD) is None
    assert mt.lost[SPREAD] == "verification_lost"
    assert SPREAD not in {t["slug"] for t in mt.targets()}
    assert mt.verified(TOTAL) is not None


def test_read_error_drops_the_whole_event(monkeypatch):
    mt, g = make(monkeypatch)

    def boom(path):
        raise OSError("down")
    mt.pm_get = boom
    mt.clk.t += mt.refresh_s + 1
    mt.refresh_once(sleep=lambda s: None)
    assert mt.res == {} and mt.lost[SPREAD] == "read_error:OSError"


def test_guard_override_owns_non_moneyline_slugs_only(monkeypatch):
    mt, _g = make(monkeypatch)
    assert mt.guard_override(ML) is None
    assert mt.guard_override(SPREAD) == (True, mt.token(SPREAD))
    assert mt.guard_override("asc-nba-lal-mem-2026-11-29-pos-20pt5") == (
        True, None)
    from src import pmus_sports_xv as XV
    g = XV.IntlGuard(lambda p: {}, lambda p: [])
    g.resolver_override = mt.guard_override
    g._resolve_one(SPREAD)
    assert g.resolved[SPREAD] == mt.token(SPREAD)
    g._resolve_one("asc-nba-lal-mem-2026-11-29-pos-20pt5")
    assert g.resolved["asc-nba-lal-mem-2026-11-29-pos-20pt5"] is None
    g.resolver_override = lambda s: 1 / 0          # an error fails closed
    g._resolve_one(TOTAL)
    assert g.resolved[TOTAL] is None


# ---------------------------------------------------------------- admission
def test_admission_needs_a_required_guard_with_the_same_token(monkeypatch):
    mt, g = make(monkeypatch)
    assert mt.admit_why(SPREAD, guard=g, state=None) is None
    assert mt.admit_why(ML, guard=None, state=None) is None   # not judged
    assert mt.admit_why(SPREAD, guard=None, state=None) == \
        "no_required_independent_fair"
    g.require = False
    assert mt.admit_why(SPREAD, guard=g, state=None) == \
        "no_required_independent_fair"
    g.require = True
    g.resolved[SPREAD] = "another-token"
    assert mt.admit_why(SPREAD, guard=g, state=None) == "guard_token_mismatch"


def test_in_play_needs_the_event_state(monkeypatch):
    mt, g = make(monkeypatch, t=START - 60)
    assert mt.admit_why(SPREAD, guard=g, state=None) is None
    mt.clk.t = START + 600
    mt._read_at.clear()
    mt.refresh_once(sleep=lambda s: None)
    mt.feed_guard(g)
    assert mt.admit_why(SPREAD, guard=g, state=None) == \
        "in_play_without_event_state"
    assert mt.admit_why(SPREAD, guard=g,
                        state={"type": "basketball", "period": "Q2"}) is None


def test_prop_guards_yes_only_pregame_only_tight_fair(monkeypatch):
    mt, g = make(monkeypatch, PMUS_RN1_PROP_YES_ONLY="1")
    tok = mt.token(PROP)
    g.intl.q[tok] = {"bid": 0.4, "ask": 0.42, "t": mt.clk() - 2}
    assert mt.side_why(PROP, "YES", guard=g, state=None) is None
    assert mt.side_why(PROP, "NO", guard=g, state=None) == \
        "side_not_priced:NO"
    g.intl.q[tok]["t"] = mt.clk() - 8          # inside the guard's 20 s,
    assert mt.side_why(PROP, "YES", guard=g, state=None) == \
        "prop_fair_stale"                      # outside the prop's 5 s
    g.intl.q.pop(tok)
    assert mt.side_why(PROP, "YES", guard=g, state=None) == "prop_fair_stale"
    g.intl.q[tok] = {"bid": 0.4, "ask": 0.42, "t": START + 600}
    mt.clk.t = START + 600
    mt._read_at.clear()
    mt.refresh_once(sleep=lambda s: None)
    mt.feed_guard(g)
    assert mt.side_why(PROP, "YES", guard=g,
                       state={"type": "basketball", "period": "Q1"}) == \
        "prop_in_play_not_enabled"
    # a spread is not subject to the prop guard (but needs a fresh quote)
    g.intl.q[mt.token(SPREAD)] = {"bid": 0.5, "ask": 0.52, "t": mt.clk() - 8}
    assert mt.side_why(SPREAD, "NO", guard=g,
                       state={"type": "basketball", "period": "Q1"}) is None


def test_a_wide_international_book_is_not_a_fair(monkeypatch):
    """Measured 29 Nov: international CFB totals averaged 15c wide. The mid
    of such a book admits no bid on either side."""
    mt, g = make(monkeypatch)
    tok = mt.token(TOTAL)
    assert mt.side_why(TOTAL, "YES", guard=g, state=None) == \
        "no_fresh_intl_quote"
    g.intl.q[tok] = {"bid": 0.50, "ask": 0.53, "t": mt.clk()}
    assert mt.side_why(TOTAL, "YES", guard=g, state=None) is None
    g.intl.q[tok] = {"bid": 0.45, "ask": 0.60, "t": mt.clk()}
    assert mt.side_why(TOTAL, "YES", guard=g, state=None).startswith(
        "intl_book_too_wide:0.150>0.030")
    assert mt.side_why(TOTAL, "NO", guard=g, state=None).startswith(
        "intl_book_too_wide")
    g.intl.q[tok] = {"bid": 0.55, "ask": 0.55, "t": mt.clk()}
    assert mt.side_why(TOTAL, "YES", guard=g, state=None) == \
        "no_fresh_intl_quote"


def test_same_event_rule_default_one_market_per_game(monkeypatch):
    mt, _g = make(monkeypatch)
    assert mt.multi is False
    assert mt.same_event_ok(SPREAD, ML) is False
    mt2, _g = make(monkeypatch, PMUS_RN1_EVENT_MULTI="1",
                   PMUS_RN1_PROP_YES_ONLY="1")
    assert mt2.same_event_ok(SPREAD, ML) and mt2.same_event_ok(ML, TOTAL)
    assert mt2.same_event_ok(SPREAD, TOTAL)
    assert not mt2.same_event_ok(ML, ML)
    assert not mt2.same_event_ok(SPREAD,
                                 "asc-nba-lal-mem-2026-11-29-pos-20pt5")
    assert not mt2.same_event_ok(PROP, PROP.replace("gte20", "gte25"))
    assert not mt2.same_event_ok("atc-epl-a-b-2026-11-29-a", SPREAD)


# ---------------------------------------------------------- alias_states
def test_line_markets_share_the_games_live_state_and_late_cutoff(monkeypatch):
    mt, _g = make(monkeypatch)
    q4 = {"type": "basketball", "period": "Q4", "elapsed": "05:00"}
    st = MH.alias_states({ML: q4})
    assert st[SPREAD] is q4 and st[TOTAL] is q4
    monkeypatch.setattr(M, "LATE_CUTOFF", True)
    assert M.late_for(SPREAD, st.get(SPREAD)) == "Q4"
    assert M.late_for(TOTAL, st.get(TOTAL)) == M.late_for(ML, st.get(ML))
    ot = MH.alias_states({ML: {"type": "basketball", "period": "OT1"}})
    assert M.late_for(SPREAD, ot[SPREAD]).startswith("overtime")
    # the game leaves the live listing: no stale state is kept
    st2 = MH.alias_states({SPREAD: q4})
    assert SPREAD not in st2


# ------------------------------------------------------------- event caps
def _committed(pos, cost, rest):
    return R.committed(pos, cost, rest)


def _book(**mk):
    return {s: {"pos": {"YES": str(p[0]), "NO": str(p[1])},
                "cost": {"YES": str(p[2]), "NO": str(p[3])}, "orders": {}}
            for s, p in mk.items()}


def _why(markets, slug, side, px, qty, per="8", res="3"):
    return MH.event_cap_why(
        markets, slug, side, px, qty, committed=_committed,
        event_key=M.event_key, resting_of=lambda s, mk: [],
        per_market_usd=per, residual_usd=res)


def test_event_caps_add_every_market_of_the_game_together():
    markets = {ML: {"pos": {"YES": "5", "NO": "0"},
                    "cost": {"YES": "2.50", "NO": "0"}, "orders": {}},
               "aec-nba-bos-sa-2026-11-29": {
                   "pos": {"YES": "5", "NO": "0"},
                   "cost": {"YES": "2.50", "NO": "0"}, "orders": {}}}
    # 2.50 unpaired on the moneyline + 0.40 on the spread: inside $3
    assert _why(markets, SPREAD, "YES", "0.40", "1") is None
    # + 0.60 more: the GAME would hold 3.10 unpaired > 3 -- refused, though
    # the spread market alone holds only 0.60
    w = _why(markets, SPREAD, "YES", "0.30", "2")
    assert w and w.startswith("event_unpaired:")
    # another game's exposure does not count
    del markets[ML]
    assert _why(markets, SPREAD, "YES", "0.30", "2") is None


def test_event_spend_cap_and_env_can_only_lower(monkeypatch):
    markets = {ML: {"pos": {"YES": "8", "NO": "8"},
                    "cost": {"YES": "3.9", "NO": "3.8"}, "orders": {}}}
    w = _why(markets, TOTAL, "NO", "0.40", "1")
    assert w and w.startswith("event_spend:")
    monkeypatch.setenv("PMUS_RN1_EVENT_SPEND_USD", "100")
    monkeypatch.setenv("PMUS_RN1_EVENT_UNPAIRED_USD", "100")
    assert MH.event_caps("8", "3") == {"spend": D("8"), "unmatched": D("3")}
    monkeypatch.setenv("PMUS_RN1_EVENT_UNPAIRED_USD", "1")
    assert MH.event_caps("8", "3")["unmatched"] == D("1")
    monkeypatch.setenv("PMUS_RN1_EVENT_UNPAIRED_USD", "junk")
    assert MH.event_caps("8", "3")["unmatched"] == D("0")
    assert _why({}, TOTAL, "NO", "0.40", "1").startswith("event_unpaired")


def test_event_cap_counts_resting_orders_and_errors_refuse():
    markets = {ML: {"pos": {"YES": "0", "NO": "0"},
                    "cost": {"YES": "0", "NO": "0"}, "orders": {}}}
    rest = {ML: [("YES", D("0.50"), D("5"), False)]}
    w = MH.event_cap_why(
        markets, SPREAD, "YES", "0.40", "2", committed=_committed,
        event_key=M.event_key, resting_of=lambda s, mk: rest.get(s, []),
        per_market_usd="8", residual_usd="3")
    assert w and w.startswith("event_unpaired:")       # 2.50 + 0.80 > 3
    bad = MH.event_cap_why(
        markets, SPREAD, "YES", "0.40", "2", committed=lambda *a: 1 / 0,
        event_key=M.event_key, resting_of=lambda s, mk: [],
        per_market_usd="8", residual_usd="3")
    assert bad == "event_cap_error:ZeroDivisionError"


# ------------------------------------------------------- through the Engine
@pytest.fixture
def eng(en, monkeypatch):                                       # noqa: F811
    e, v, feed = en
    mt, g = make(monkeypatch, t=time.time(),
                 PMUS_RN1_PROP_YES_ONLY="1")
    # the fixture game is "pre-game" relative to the wall clock used by the
    # engine: verification stamped now, game start in the future
    mt.clock = time.time
    for r in mt.res.values():
        r["t"] = time.time()
        r["game_start"] = time.time() + 3600
    e.mkt, e.guard = mt, g
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    # the trading-first production setting: the pre-reward edge against
    # the independent fair decides openings, not a reward estimate
    monkeypatch.setattr(M, "RN1_TF_BYPASS_NET", True)
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: (
        DA.probability(D("0.60"), D("0.60"), D("0.60"), source="intl")))
    for s in (SPREAD, TOTAL, PROP, ML):
        e.b.m(s)
    g.intl.clock = time.time
    for s in (SPREAD, TOTAL, PROP):       # a fresh, tight international book
        g.intl.q[mt.token(s)] = {"bid": 0.59, "ask": 0.61, "t": time.time()}
    return e, v, mt, g


def _rest(v, slug):
    return sorted((o["side"], str(o["px"])) for o in v.orders.values()
                  if o["open"] and o["slug"] == slug)


def test_engine_verified_spread_quotes_only_with_edge_vs_fair(eng):
    e, v, mt, g = eng
    e.step_market(SPREAD)
    rs = _rest(v, SPREAD)
    assert rs and {s for s, _p in rs} == {"YES"}       # NO fair .40: no edge
    assert all(D("0.60") - D(p) >= M.RN1_TF_EDGE_USD for _s, p in rs)


def test_engine_unverified_market_gets_no_new_exposure(eng, capsys):
    e, v, mt, g = eng
    mt.res.pop(SPREAD)
    mt.lost[SPREAD] = "verification_lost"
    e.step_market(SPREAD)
    assert _rest(v, SPREAD) == []
    why = quotes(capsys)[-1].get("why") or {}
    assert "market_type:unverified:verification_lost" in why.values()


def test_engine_completion_is_never_withheld_by_the_hook(eng):
    e, v, mt, g = eng
    mk = e.b.m(SPREAD)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.80", "NO": "0"}
    mt.res.pop(SPREAD)                       # verification gone
    e.step_market(SPREAD)
    od = [(o["side"], o.get("stage")) for o in mk["orders"].values()
          if o.get("open")]
    assert od and all(st == "two_sided_complete" and s == "NO"
                      for s, st in od)


def test_engine_prop_no_side_is_never_bid(eng, monkeypatch):
    e, v, mt, g = eng
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: (
        DA.probability(D("0.30"), D("0.30"), D("0.30"), source="intl")))
    e.step_market(PROP)                      # NO fair .70: edge on NO only
    assert _rest(v, PROP) == []
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: (
        DA.probability(D("0.60"), D("0.60"), D("0.60"), source="intl")))
    e.step_market(PROP)
    assert {s for s, _p in _rest(v, PROP)} == {"YES"}


def test_engine_final_gate_applies_the_event_cap(eng):
    e, v, mt, g = eng
    stage = "two_sided_open"
    assert e.final_gate(SPREAD, "YES", "0.40", "2", stage) is None
    mk = e.b.m(ML)                 # the game's moneyline already holds $2.60
    mk["pos"] = {"YES": "5", "NO": "0"}
    mk["cost"] = {"YES": "2.60", "NO": "0"}
    w = e.final_gate(SPREAD, "YES", "0.40", "2", stage)
    assert w and w.startswith("event_unpaired:")
    assert mt.stats["event_cap_blocks"] == 1
    # the moneyline itself is bounded by the same event figure
    e.b.m(TOTAL).update(pos={"YES": "0", "NO": "2"},
                        cost={"YES": "0", "NO": "0.80"})
    w = e.final_gate(ML, "YES", "0.40", "1", stage)
    assert w and (w.startswith("event_unpaired:") or
                  w.startswith("per_market_unpaired:"))
    fig = e.mkt_event_figures()[EV]
    assert D(fig["unpaired"]) == D("3.40") and set(fig["markets"]) == {
        ML, TOTAL}


def test_engine_final_gate_rechecks_verification_before_submission(eng):
    e, v, mt, g = eng
    mt.res.pop(TOTAL)
    w = e.final_gate(TOTAL, "YES", "0.40", "1", "two_sided_open")
    assert w and w.startswith("market_type:unverified")
    # a completion is not refused (its pair-cost ceiling is its limit)
    mk = e.b.m(TOTAL)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.80", "NO": "0"}
    assert e.final_gate(TOTAL, "NO", "0.50", "2",
                        "two_sided_complete") is None


def test_engine_one_market_per_game_by_default_and_multi_is_bounded(
        eng, monkeypatch):
    e, v, mt, g = eng
    acct = v.account()
    monkeypatch.setattr(e, "active", lambda: [ML])
    assert e._try_select(SPREAD, acct, None) is False
    assert e._lf_could_select(SPREAD, acct) is False
    mt.multi = True
    assert e._lf_could_select(SPREAD, acct) is True
    mt.event_max = 1
    assert e._lf_could_select(SPREAD, acct) is False
    mt.event_max = 3
    mt.res.pop(SPREAD)
    assert e._lf_could_select(SPREAD, acct) is False    # unverified


def test_engine_max_active_line_markets_bound(eng, monkeypatch):
    e, v, mt, g = eng
    acct = v.account()
    other = "tsc-nba-bos-sa-2026-11-29-213pt5"
    monkeypatch.setattr(e, "active", lambda: [other, "aec-nhl-a-b-2026-11-29"])
    assert e._lf_could_select(SPREAD, acct) is True       # no bound
    mt.max_active = 1
    assert e._lf_could_select(SPREAD, acct) is False      # one already held
    assert e._try_select(SPREAD, acct, None) is False
    mt.max_active = 2
    assert e._lf_could_select(SPREAD, acct) is True
    # moneylines are never limited by it
    mt.max_active = 1
    assert e.mkt_event_full("aec-nba-den-phx-2026-11-29") is False


def test_engine_select_drops_unverified_line_candidates(eng, monkeypatch):
    e, v, mt, g = eng
    quote = {"bestBidQuote": "0.48", "bestAskQuote": "0.50"}
    v.targets = [{"slug": "asc-nba-lal-mem-2026-11-29-pos-20pt5",
                  "market_meta": quote},
                 {"slug": TOTAL, "market_meta": quote}]
    for s in (SPREAD, TOTAL, PROP, ML, "aec-x"):
        e.b.d["markets"].pop(s, None)
    monkeypatch.setattr(M, "MAX_MARKETS", 5)
    monkeypatch.setattr(M, "RN1_TF_SELECT", "off", raising=False)
    e.select(v.account())
    act = e.active()
    assert "asc-nba-lal-mem-2026-11-29-pos-20pt5" not in act
    # exactly ONE market of the game (default: one market per game), and
    # it is a verified one
    assert len(act) == 1 and mt.verified(act[0]) is not None
    assert M.event_key(act[0]) == EV


def test_existing_limits_cover_the_new_market_types(eng, monkeypatch):
    e, v, mt, g = eng
    stage = "two_sided_open"
    # watchdog ownership registry lists a resting spread order
    e.step_market(SPREAD)
    doc = M.registry_doc(e.b)
    rows = [r for r in doc["orders"] if r.get("market") == SPREAD]
    assert rows and all(r["session_id"] == M.LANE for r in rows)
    assert {r["venue_order_id"] for r in rows} == {
        oid for oid, o in v.orders.items()
        if o["open"] and o["slug"] == SPREAD}
    # the spread's own resting ladder already uses most of the GAME's
    # unpaired room: a total of the same game is refused by the event cap
    assert e.final_gate(TOTAL, "YES", "0.40", "2", stage).startswith(
        "event_unpaired:")
    for o in e.b.m(SPREAD)["orders"].values():
        o["open"] = False
    # per-market caps
    assert e.final_gate(TOTAL, "YES", "0.40", "2", stage) is None
    mk = e.b.m(TOTAL)
    mk["pos"] = {"YES": "7", "NO": "0"}
    mk["cost"] = {"YES": "2.90", "NO": "0"}
    assert e.final_gate(TOTAL, "YES", "0.40", "1", stage).startswith(
        "per_market_unpaired:")
    mk["pos"], mk["cost"] = {"YES": "0", "NO": "0"}, {"YES": "0", "NO": "0"}
    # loss stops refuse new exposure in a line market like any other
    monkeypatch.setattr(M.Engine, "daily_stopped", lambda self: True)
    assert e.final_gate(TOTAL, "YES", "0.40", "1", stage) == \
        "daily_loss_stop"
    monkeypatch.setattr(M.Engine, "daily_stopped", lambda self: False)
    monkeypatch.setattr(M.Engine, "pilot_block", lambda self: "loss")
    assert e.final_gate(TOTAL, "YES", "0.40", "1", stage) == \
        "campaign_loss_stop:loss"
    # account-level unpaired total counts a line market's lone leg
    monkeypatch.setattr(M.Engine, "pilot_block", lambda self: None)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.80", "NO": "0"}
    assert e.b.total_unmatched() >= D("0.80")
    assert M.event_key(TOTAL) == M.event_key(ML) == EV


def test_status_reports_market_types_and_event_figures(eng):
    e, v, mt, g = eng
    st = mt.status()
    assert st["verified"].get("spread", 0) >= 1 and st["multi"] is False
    mk = e.b.m(SPREAD)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.80", "NO": "0"}
    assert e.mkt_event_figures()[EV]["markets"] == [SPREAD]
