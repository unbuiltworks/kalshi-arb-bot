"""PMUS_LIVE_FAIR: in-play independent fair band (src/pmus_sports_live_fair.py)."""
import os
from decimal import Decimal as D

os.environ.setdefault("PMUS_TWO_SIDED_ENABLED", "YES")
from src import pmus_sports_live_fair as LF  # noqa: E402
from src import pmus_sports_two_sided as M  # noqa: E402
from src import pmus_sports_phase as PH  # noqa: E402

C = {"max_age_s": 15.0, "max_spread": D("0.06"), "max_disagree": D("0.04"),
     "base_half": D("0.005"), "drift_per_s": D("0.001"),
     "require_confirm": False}


def r(b, a, age=1.0):
    return {"bid": b, "ask": a, "age_s": age}


def test_primary_sets_point_secondary_only_widens():
    got = LF.combine({"intl": r(0.60, 0.61), "kalshi": r(0.62, 0.63)},
                     ["intl", "kalshi"], C)
    assert got["ok"] and got["p"] == D("0.605")
    assert got["source"] == "live:intl" and got["confirmed_by"] == ["kalshi"]
    # half = 0.005 spread/2 + 0.005 base + 0.001 age + 0.02 disagreement
    assert got["lo"] == D("0.605") - D("0.031")
    assert got["hi"] == D("0.605") + D("0.031")
    alone = LF.combine({"intl": r(0.60, 0.61)}, ["intl", "kalshi"], C)
    assert alone["p"] == got["p"] and alone["hi"] - alone["lo"] < \
        got["hi"] - got["lo"]


def test_fallback_to_kalshi_when_intl_stale_and_attribution():
    got = LF.combine({"intl": r(0.60, 0.61, age=30), "kalshi": r(0.5, 0.51)},
                     ["intl", "kalshi"], C)
    assert got["ok"] and got["source"] == "live:kalshi"
    assert got["by_source"]["intl"] is None
    assert got["by_source"]["kalshi"]["mid"] == "0.505"


def test_fail_closed_cases():
    assert LF.combine({}, ["intl", "kalshi"], C)["why"] == \
        "live_fair_no_fresh_source"
    assert not LF.combine({"intl": r(0.40, 0.50)}, ["intl"], C)["ok"]   # wide
    assert not LF.combine({"intl": r(0.50, 0.50)}, ["intl"], C)["ok"]   # crossed
    assert LF.combine({"intl": r(0.60, 0.61), "kalshi": r(0.50, 0.51)},
                      ["intl", "kalshi"], C)["why"] == "live_fair_disagree"
    assert LF.combine({"intl": r(0.60, 0.61)}, ["intl", "kalshi"],
                      dict(C, require_confirm=True))["why"] == \
        "live_fair_unconfirmed"


def test_band_widens_with_age():
    a = LF.combine({"intl": r(0.6, 0.61, age=0)}, ["intl"], C)
    b = LF.combine({"intl": r(0.6, 0.61, age=10)}, ["intl"], C)
    assert b["hi"] - b["lo"] == a["hi"] - a["lo"] + D("0.02")


def _pm(ya, yname, na, nname):
    return {"marketSides": [
        {"long": True, "team": {"name": yname, "abbreviation": ya}},
        {"long": False, "team": {"name": nname, "abbreviation": na}}]}


def _km(ev, suf, sub):
    return {"event_ticker": ev, "ticker": ev + "-" + suf,
            "yes_sub_title": sub, "market_type": "binary",
            "rules_primary": "If %s wins the A vs B Pro Football game "
                             "originally scheduled for Nov 29, 2026" % sub}


KM = [_km("KXNFLGAME-26NOV29TENJAC", "TEN", "Tennessee"),
      _km("KXNFLGAME-26NOV29TENJAC", "JAC", "Jacksonville"),
      _km("KXNFLGAME-26NOV29NYGIND", "NYG", "New York G"),
      _km("KXNFLGAME-26NOV29NYGIND", "IND", "Indianapolis"),
      _km("KXNFLGAME-26NOV29NYJMIA", "NYJ", "New York J"),
      _km("KXNFLGAME-26NOV29NYJMIA", "MIA", "Miami")]


def test_kalshi_resolve_reuses_unique_matcher():
    pm = _pm("TEN", "Tennessee Titans", "JAX", "Jacksonville Jaguars")
    assert LF.kalshi_resolve("aec-nfl-ten-jax-2026-11-29", pm, KM) == \
        {"ticker": "KXNFLGAME-26NOV29TENJAC-TEN"}
    pm = _pm("NYG", "New York Giants", "IND", "Indianapolis Colts")
    assert LF.kalshi_resolve("aec-nfl-nyg-ind-2026-11-29", pm, KM)[
        "ticker"].endswith("-NYG")


def test_kalshi_resolve_refuses_wrong_date_and_bad_rule():
    pm = _pm("TEN", "Tennessee Titans", "JAX", "Jacksonville Jaguars")
    assert "why" in LF.kalshi_resolve("aec-nfl-ten-jax-2026-11-30", pm, KM)
    bad = [dict(k, rules_primary="If Tennessee wins the first half")
           if k["ticker"].endswith("TEN") else k for k in KM]
    assert LF.kalshi_resolve("aec-nfl-ten-jax-2026-11-29", pm, bad)[
        "why"] in ("rule_not_game_winner", "rule_not_full_game")


def test_kalshi_ref_reading_and_age():
    clock = [1000.0]
    pm = _pm("TEN", "Tennessee Titans", "JAX", "Jacksonville Jaguars")

    def get(path):
        if "series_ticker" in path:
            return {"markets": KM}
        return {"markets": [{"ticker": "KXNFLGAME-26NOV29TENJAC-TEN",
                             "status": "active", "yes_bid_dollars": "0.10",
                             "yes_ask_dollars": "0.11"}]}
    kr = LF.KalshiRef(get_json=get, clock=lambda: clock[0])
    kr.poll_s = 0
    kr.note("aec-nfl-ten-jax-2026-11-29", pm)
    kr.resolve_once()
    kr.poll_once()
    clock[0] += 4
    rd = kr.reading("aec-nfl-ten-jax-2026-11-29")
    # chg_age_s: since the Kalshi price last changed (2 Dec freshness)
    assert rd == {"bid": 0.10, "ask": 0.11, "age_s": 4.0, "chg_age_s": 4.0}


def test_flag_off_builds_nothing(monkeypatch):
    monkeypatch.delenv("PMUS_LIVE_FAIR", raising=False)
    assert LF.build(None, None) is None


class _Guard:
    def __init__(self, top):
        self.intl = type("B", (), {})()
        self.intl.top = top
        self.intl.clock = lambda: 100.0

    def token(self, slug):
        return "tok"


def test_engine_live_phase_uses_live_fair(monkeypatch):
    monkeypatch.setattr(M, "LIVE_FAIR", True)
    monkeypatch.setenv("PMUS_LIVE_FAIR", "1")
    monkeypatch.setenv("PMUS_LIVE_FAIR_SOURCES", "intl")
    e = M.Engine.__new__(M.Engine)
    e.guard = _Guard({"tok": {"bid": 0.60, "ask": 0.61, "t": 99.0}})
    e.v = None
    e.rn1_soccer_ok = lambda slug: False
    e._lf_phase = {"aec-nfl-a-b-2026-11-29": PH.LIVE}
    pr = e.rn1_directional_prob("aec-nfl-a-b-2026-11-29")
    assert pr is not None and pr["source"] == "live:intl"
    assert pr["lo"] < D("0.605") < pr["hi"]
    # stale intl -> fail closed (None), never the stale sportsbook
    e.guard.intl.top["tok"]["t"] = 0.0
    assert e.rn1_directional_prob("aec-nfl-a-b-2026-11-29") is None
