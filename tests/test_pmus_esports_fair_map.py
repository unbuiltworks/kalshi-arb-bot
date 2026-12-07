"""PMUS_ESPORTS_FAIR_MAP (2 Dec 2026): CS2 / Dota 2 / Valorant match-winner
mapping to the international venue and Kalshi, a LOGGED live fair, and the
explicit esports order block. Owner scope: "development and read-only
validation ... This is not authorization for live esports trading."

Fixture: tests/fixtures/esports_mapping_20261202.json (real public reads,
trimmed). Analysis: analysis/l5/sports/ESPORTS_DOUBLES_TT_COVERAGE_20261202.md
"""
import copy
import json
import os
import pathlib
import tempfile
from decimal import Decimal as D

import pytest

os.environ["PMUS_TWO_SIDED_ENABLED"] = "YES"
from src import pmus_sports_kalshi as KS  # noqa: E402
from src import pmus_sports_live_fair as LF  # noqa: E402
from src import pmus_sports_two_sided as M  # noqa: E402
from src import pmus_sports_xv as XV  # noqa: E402

FX = json.loads((pathlib.Path(__file__).parent / "fixtures" /
                 "esports_mapping_20261202.json").read_text())
KRX = "aec-valorant-krx-tgo-2026-12-03"
ENVY = "aec-cs2-envy-nxs-2026-12-02"
GRE = "aec-cs2-ger-mibrf-2026-12-02"
AUR = "aec-cs2-aur-nip-2026-12-03"


def pm(slug):
    return copy.deepcopy(FX["pmus"][slug])


def gamma_from(search):
    def g(path):
        if path.startswith("/public-search"):
            return copy.deepcopy(search.get(path, {"events": []}))
        return []                      # exact-slug lookups find nothing
    return g


def intl_event(slug_prefix):
    for v in FX["search"].values():
        for e in v["events"]:
            if e["slug"].startswith(slug_prefix):
                return e
    raise KeyError(slug_prefix)


def moneyline(ev):
    return next(m for m in ev["markets"] if m["slug"] == ev["slug"])


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("PMUS_ESPORTS_FAIR_MAP", "1")
    XV.ESPORTS_META.clear()
    yield
    XV.ESPORTS_META.clear()


# ------------------------------------------------------------- mapping
def test_flag_off_esports_is_never_mapped(monkeypatch):
    monkeypatch.delenv("PMUS_ESPORTS_FAIR_MAP", raising=False)
    g = gamma_from(FX["search"])
    for s in (KRX, ENVY, GRE, AUR):
        assert XV.resolve_market(g, s, pm(s)) is None
    assert XV.ESPORTS_META == {}


def test_maps_by_pandascore_id_across_names(on):
    """PMUS 'Kiwoom DRX' is intl 'DRX': the same PandaScore team id."""
    ev = intl_event("val-drx1-tobega")
    tok = XV.resolve_market(gamma_from(FX["search"]), KRX, pm(KRX))
    assert tok == json.loads(moneyline(ev)["clobTokenIds"])[0]
    meta = XV.ESPORTS_META[KRX]
    assert meta["how"] == "pandascore_id" and meta["bo"] == 3
    assert meta["intl_slug"] == "val-drx1-tobega-2026-12-03"


def test_match_winner_never_a_map_market_and_start_drift_ok(on):
    """intl cs2-envy-nxs1 starts 10 min after PMUS; its map winners
    (-game1, -game2: child_moneyline) carry the same team outcomes."""
    ev = intl_event("cs2-envy-nxs1")
    maps = {t for m in ev["markets"] if m["sportsMarketType"] ==
            "child_moneyline" for t in json.loads(m["clobTokenIds"])}
    assert maps
    got = XV.resolve_esports(gamma_from(FX["search"]), ENVY, pm(ENVY))
    assert got["token"] == json.loads(moneyline(ev)["clobTokenIds"])[0]
    assert got["token"] not in maps
    assert got["start_diff_s"] == 600 and got["bo"] == 3


def test_bo1_format_read(on):
    got = XV.resolve_esports(gamma_from(FX["search"]), GRE, pm(GRE))
    assert got is not None and got["bo"] == 1


def _swap(search, prefix):
    s = copy.deepcopy(search)
    for v in s.values():
        for e in v["events"]:
            if e["slug"].startswith(prefix):
                m = moneyline(e)
                m["outcomes"] = json.dumps(json.loads(m["outcomes"])[::-1])
                m["clobTokenIds"] = json.dumps(
                    json.loads(m["clobTokenIds"])[::-1])
    return s


def test_swapped_intl_order_takes_the_token_that_pays_pmus_yes(on):
    ev = intl_event("cs2-aur1-nip")
    yes_tok = json.loads(moneyline(ev)["clobTokenIds"])[0]   # Aurora
    got = XV.resolve_esports(gamma_from(_swap(FX["search"], "cs2-aur1-nip")),
                             AUR, pm(AUR))
    assert got["token"] == yes_tok and got["swapped"] is True


def test_id_disagreement_refuses_without_trying_names(on):
    s = copy.deepcopy(FX["search"])
    for v in s.values():
        for e in v["events"]:
            if e["slug"].startswith("cs2-envy-nxs1"):
                e["teams"][1]["providerId"] = 999999999
    assert XV.resolve_esports(gamma_from(s), ENVY, pm(ENVY)) is None


def test_names_only_when_ids_missing_and_then_exact(on):
    for s_ in (ENVY, KRX):
        m = pm(s_)
        for sd in m["marketSides"]:
            sd["team"]["providerIds"] = []
        got = XV.resolve_esports(gamma_from(FX["search"]), s_, m)
        if s_ == ENVY:                       # "Envy" == "Envy"
            assert got is not None and got["how"] == "name"
        else:                                # "Kiwoom DRX" != "DRX"
            assert got is None


def test_two_candidates_refuse(on):
    s = copy.deepcopy(FX["search"])
    for v in s.values():
        evs = v["events"]
        for e in list(evs):
            if e["slug"].startswith("cs2-envy-nxs1"):
                twin = copy.deepcopy(e)
                twin["slug"] = "cs2-envy-nxs2-2026-12-02"
                for m in twin["markets"]:
                    m["slug"] = m["slug"].replace("nxs1", "nxs2")
                    m["clobTokenIds"] = json.dumps(["111", "222"])
                evs.append(twin)
    assert XV.resolve_esports(gamma_from(s), ENVY, pm(ENVY)) is None


def test_start_outside_tolerance_refuses(on, monkeypatch):
    monkeypatch.setenv("PMUS_ESPORTS_START_TOL_S", "300")   # drift is 600
    assert XV.resolve_esports(gamma_from(FX["search"]), ENVY, pm(ENVY)) \
        is None


@pytest.mark.parametrize("field,value", [
    ("sportsMarketType", "esports_series_map_handicap"),
    ("closed", True),
    ("gameStartTime", None)])
def test_pmus_market_shape_refusals(on, field, value):
    m = pm(ENVY)
    m[field] = value
    assert XV.resolve_esports(gamma_from(FX["search"]), ENVY, m) is None


def test_league_allowlist(on, monkeypatch):
    monkeypatch.setenv("PMUS_ESPORTS_FAIR_LEAGUES", "valorant")
    assert XV.resolve_esports(gamma_from(FX["search"]), ENVY, pm(ENVY)) \
        is None
    assert XV.resolve_esports(gamma_from(FX["search"]), KRX, pm(KRX))


def test_exact_slug_token_cross_checked(on):
    """Some intl esports slugs equal PMUS's (aec-cs2-btf-mouzn-... =
    cs2-btf-mouzn-...); with the flag on the esports matcher must agree."""
    good = XV.resolve_esports(gamma_from(FX["search"]), ENVY, pm(ENVY))
    XV.ESPORTS_META.clear()

    def g(path):
        if path.startswith("/markets?slug="):
            return [{"outcomes": json.dumps(["Envy", "Nexus"]),
                     "clobTokenIds": json.dumps(["WRONG", "x"])}]
        return gamma_from(FX["search"])(path)
    assert XV.resolve_market(g, ENVY, pm(ENVY)) is None
    assert ENVY not in XV.ESPORTS_META
    assert good["token"] != "WRONG"


@pytest.mark.parametrize("text,bo", [
    ("Counter-Strike: Envy vs Nexus (BO3) - ROG Journey", 3),
    ("x (BO1) - y", 1), ("x (bo5)", 5), ("no format", None),
    ("a (BO3) b (BO5)", None), ("x (BO9)", None)])
def test_esports_format(text, bo):
    assert XV.esports_format(text) == bo


# --------------------------------------------------------------- kalshi
def kl(series):
    return copy.deepcopy(FX["kalshi"][series])


def test_kalshi_flag_off_no_esports_series(monkeypatch):
    monkeypatch.delenv("PMUS_ESPORTS_FAIR_MAP", raising=False)
    assert KS.series_of("cs2") is None
    assert KS.match(AUR, pm(AUR), kl("KXCS2GAME")) is None


def test_kalshi_long_side_when_kalshi_lists_the_other_team_first(on):
    """KXCS2GAME-26DEC030630NIPAUR (06:30 US Eastern = 11:30Z) lists NIP
    first; PMUS YES is Aurora Gaming."""
    assert KS.series_of("cs2") == "KXCS2GAME"
    got = LF.kalshi_resolve(AUR, pm(AUR), kl("KXCS2GAME"))
    assert got == {"ticker": "KXCS2GAME-26DEC030630NIPAUR-AUR"}


def test_kalshi_accents_folded(on):
    assert KS.match(GRE, pm(GRE), kl("KXCS2GAME")) == \
        "KXCS2GAME-26DEC021400MIBRGRE-GRE"


def test_kalshi_no_prefix_or_subset_names(on):
    """Kalshi 'DRX' / code DRX vs PMUS 'Kiwoom DRX' / code KRX: refused."""
    assert KS.match(KRX, pm(KRX), kl("KXVALORANTGAME")) is None


def test_kalshi_time_tolerance(on, monkeypatch):
    monkeypatch.setenv("PMUS_ESPORTS_START_TOL_S", "60")
    m = pm(AUR)
    m["gameStartTime"] = "2026-12-03T12:30:00Z"
    assert KS.match(AUR, m, kl("KXCS2GAME")) is None


def test_kalshi_settlement_rules():
    ok = {"market_type": "binary", "rules_primary":
          "If NIP wins the PGL Major Singapore 2026: NIP vs. Aurora Gaming "
          "CS2 match originally scheduled for Dec 3, 2026 at 6:30 AM EST, "
          "then the market resolves to Yes."}
    assert KS.esports_settlement_why(ok, "cs2") is None
    assert KS.esports_settlement_why(ok, "dota2") == "rule_other_game"
    mp = dict(ok, rules_primary="If NIP wins the NIP vs. Aurora Gaming CS2 "
              "match map 1 originally scheduled for Dec 3, 2026")
    assert KS.esports_settlement_why(mp, "cs2") == "rule_not_full_match"
    assert KS.esports_settlement_why(dict(ok, market_type="scalar"),
                                     "cs2") == "not_binary"


# ------------------------------------------------------ fair (logged)
def rd(ib, ia, kb=None, ka=None):
    out = {"intl": {"bid": ib, "ask": ia, "age_s": 1.0}}
    out["kalshi"] = None if kb is None else \
        {"bid": kb, "ask": ka, "age_s": 1.0}
    return out


def test_esports_combine_format_rules():
    assert LF.esports_combine(rd(0.50, 0.52), None)["why"] == \
        "esports_format_unknown"
    got = LF.esports_combine(rd(0.50, 0.52, 0.40, 0.42), 3)
    assert got["ok"] is False and got["why"] == "live_fair_disagree"
    got = LF.esports_combine(rd(0.50, 0.52, 0.40, 0.42), 2)
    assert got["ok"] and got["dropped"] == "kalshi_bo_even"
    got = LF.esports_combine(rd(0.50, 0.52, 0.50, 0.53), 3)
    assert got["ok"] and got["confirmed_by"] == ["kalshi"]


class _Guard:
    def __init__(self, tok, bid, ask, t):
        self.tokens = {"s": tok}
        self.intl = type("B", (), {})()
        self.intl.top = {tok: {"bid": bid, "ask": ask, "t": t}}
        self.intl.clock = lambda: t

    def token(self, slug):
        return self.tokens["s"]


def test_livefair_never_returns_an_esports_fair(on, monkeypatch):
    import time
    monkeypatch.setenv("PMUS_LIVE_FAIR_SOURCES", "intl")
    XV.ESPORTS_META[AUR] = {"bo": 3, "intl_slug": "cs2-aur1-nip-2026-12-03",
                            "how": "pandascore_id"}
    logs = []
    lf = LF.LiveFair(_Guard("T", 0.50, 0.51, time.time()),
                     log=lambda ev, **kw: logs.append((ev, kw)))
    assert lf.band(AUR) is None
    assert lf.last[AUR]["ok"] is True          # the fair exists ...
    ev, kw = logs[-1]                          # ... and is only logged
    assert ev == "LIVE_FAIR" and kw["trading"] == "blocked"
    assert kw["esports_format"] == 3 and kw["ok"] is True


def test_livefair_unchanged_for_esports_with_flag_off(monkeypatch):
    import time
    monkeypatch.delenv("PMUS_ESPORTS_FAIR_MAP", raising=False)
    monkeypatch.setenv("PMUS_LIVE_FAIR_SOURCES", "intl")
    lf = LF.LiveFair(_Guard("T", 0.50, 0.51, time.time()))
    assert LF.esports_slug(AUR) is False
    assert lf.band(AUR) is not None            # exactly the old path


# ------------------------------------------------------ trading block
class _Venue:
    def __init__(self):
        from src import pmus_spring_gateway_candidates as gw
        from src import pmus_q1_executor_v4 as q1
        self.gw, self.q1 = gw, q1
        self.orders = {}
        self.states = {}
        self.acct = {"positions": {}, "open_orders": []}

    def live_sports(self):
        return []

    def bbo(self, slug):
        return {"bid": D("0.44"), "ask": D("0.46")}

    def spec(self, slug):
        return {"tick": D("0.01"), "min_qty": D("1")}

    def top_depth(self, slug):
        return {"bid": D("0.44"), "bid_qty": D("1000"),
                "ask": D("0.46"), "ask_qty": D("1000")}

    def account(self):
        return self.acct

    def place(self, slug, side, px, qty, stage, post_only=True):
        oid = "o%d" % (len(self.orders) + 1)
        self.orders[oid] = {"slug": slug, "side": side, "stage": stage}
        return oid


@pytest.fixture
def eng(monkeypatch):
    logs = []
    monkeypatch.setattr(M, "log", lambda ev, **kw: logs.append((ev, kw)))
    v = _Venue()
    e = M.Engine(v, M.Book(pathlib.Path(tempfile.mkdtemp()) / "s.json"))
    return e, v, logs


def _clean_fair(e, monkeypatch, slug):
    """A legacy opening needs an independent fair that checks clean
    (unconditional, owner 2026-12-07): wire one that agrees with the
    venue's 0.44 / 0.46 book, and the book the market's step read."""
    import time
    monkeypatch.setattr(
        e, "_rn1_directional_prob_ext",
        lambda s: {"p": D("0.45"), "lo": D("0.44"), "hi": D("0.46"),
                   "source": "sportsbook:test"})
    e.__dict__.setdefault("_fq_bbo", {})[slug] = (
        time.monotonic(), D("0.44"), D("0.46"))


STAGES = ("two_sided_open", "two_sided_extend", "two_sided_complete",
          "two_sided_exit", "rn1_extend")


def test_without_the_flag_engine_place_has_no_esports_check(eng, monkeypatch):
    """Control: the gate is what stops the order (the engine's own
    esports rule lives in the decision paths, not in place())."""
    monkeypatch.delenv("PMUS_ESPORTS_FAIR_MAP", raising=False)
    e, v, logs = eng
    _clean_fair(e, monkeypatch, AUR)
    e.place(AUR, "YES", D("0.40"), D("5"), "two_sided_open")
    assert len(v.orders) == 1


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("slug", [AUR, KRX, "aec-dota2-navi-yes-2026-12-02",
                                  "aec-lol-t1-geng-2026-12-02"])
def test_no_esports_order_is_admitted_with_the_mapping_flag_on(
        eng, monkeypatch, slug, stage):
    monkeypatch.setenv("PMUS_ESPORTS_FAIR_MAP", "1")
    # even with the owner-only first-map setting forced on
    monkeypatch.setattr(M, "ESPORTS_UNKNOWN_FIRST_MAP", True)
    e, v, logs = eng
    v.states[slug] = {"type": "esports", "score": "0-0", "period": "Map 1",
                      "bestOf": 3}
    e.place(slug, "YES", D("0.40"), D("5"), stage)
    e.place(slug, "NO", D("0.50"), D("5"), stage, post_only=False)
    assert v.orders == {}
    assert [ev for ev, _ in logs].count("place_refused_esports") == 2
    assert all(kw["why"] == "esports_trading_blocked"
               for ev, kw in logs if ev == "place_refused_esports")


def test_state_type_esports_blocked_whatever_the_league(eng, monkeypatch):
    monkeypatch.setenv("PMUS_ESPORTS_FAIR_MAP", "1")
    e, v, logs = eng
    v.states["aec-xyz-a-b-2026-12-02"] = {"type": "esports"}
    e.place("aec-xyz-a-b-2026-12-02", "YES", D("0.40"), D("5"),
            "two_sided_open")
    assert v.orders == {}


def test_non_esports_orders_unaffected_by_the_flag(eng, monkeypatch):
    monkeypatch.setenv("PMUS_ESPORTS_FAIR_MAP", "1")
    e, v, logs = eng
    _clean_fair(e, monkeypatch, "aec-nba-bos-nyk-2026-12-02")
    e.place("aec-nba-bos-nyk-2026-12-02", "YES", D("0.40"), D("5"),
            "two_sided_open")
    assert len(v.orders) == 1
    assert "place_refused_esports" not in [ev for ev, _ in logs]


def test_mapping_never_feeds_the_format_to_the_phase_rule(on):
    """The esports fail-closed rule still sees no best-of after mapping."""
    XV.resolve_market(gamma_from(FX["search"]), KRX, pm(KRX))
    assert XV.ESPORTS_META[KRX]["bo"] == 3
    assert M.late_for(KRX, {"type": "esports", "score": "0-0",
                            "period": "Map 1"}) == "esports_format_unknown"
    assert M.late_for(KRX, None) == "esports_format_unknown"


def test_gate_off_without_flag(monkeypatch):
    monkeypatch.delenv("PMUS_ESPORTS_FAIR_MAP", raising=False)
    assert XV.esports_order_block(AUR, True) is None
    monkeypatch.setenv("PMUS_ESPORTS_FAIR_MAP", "1")
    assert XV.esports_order_block(AUR) == "esports_trading_blocked"
    assert XV.esports_order_block("aec-nba-a-b-2026-12-02") is None
