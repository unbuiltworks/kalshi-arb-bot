"""PMUS_FAIR_SPREAD_AWARE (dev/sports-candidate-breadth, 8 Dec).

LIVE funnel 2026-12-07: 65% of intl fair snapshots refused as wide_spread,
28% usable, 0 qualified. The fix is NOT a wider mid: a wide intl book is
used only through its executable bounds (YES valued at the intl BID, NO at
1 - the intl ASK), so it can only lower a bid. Default off = unchanged.
Nothing here reaches a venue."""
from decimal import Decimal as D

from src import pmus_reward_led as RL
from src import pmus_sports_two_sided as M
from src import pmus_sports_xv as XV
from tests.test_l5_sports_fair_quarantine_paths import slate
from tests.test_pmus_reward_led import (  # noqa: F401
    PER, TT, intl_quote, rt)

CFG = dict(M.FAIR_QUARANTINE_CFG, book_max_width=0.15)


# ----------------------------------------------------------- pure band
def test_band_is_the_book_and_never_narrower_than_settled():
    settled = {"settled": True, "mid": D("0.46"), "lo": D("0.455"),
               "hi": D("0.47")}
    b = M.spread_aware_band(settled, {"bid": 0.45, "ask": 0.47},
                            "0.01", 0.10)
    assert b["lo"] == D("0.44") and b["hi"] == D("0.48")
    assert b["book_bounded"] and "intl" in b["source"]
    # a settled range outside the book widens the band, never narrows it
    wide_hist = dict(settled, lo=D("0.40"), hi=D("0.50"))
    b2 = M.spread_aware_band(wide_hist, {"bid": 0.45, "ask": 0.47},
                             "0.01", 0.10)
    assert b2["lo"] == D("0.39") and b2["hi"] == D("0.51")


def test_wide_book_lowers_bids_instead_of_supplying_a_mid():
    b = M.spread_aware_band(None, {"bid": 0.30, "ask": 0.42}, "0.01", 0.15)
    assert b["lo"] == D("0.29") and b["hi"] == D("0.43")
    # the old mid (0.36) would value YES at 0.36; the band values it at 0.29
    assert RL.side_ev(b, "YES", "0.30") < 0
    assert RL.side_ev(b, "YES", "0.27") > 0
    assert RL.side_ev(b, "NO", "0.55") > 0          # 1 - 0.43 = 0.57
    assert RL.side_ev(b, "NO", "0.58") < 0


def test_refusals():
    assert M.spread_aware_band(None, None, "0.01", 0.15) is None
    # wider than the allowed width (the 12-07 0.01 / 0.43 incident book)
    assert M.spread_aware_band(None, {"bid": 0.01, "ask": 0.43},
                               "0.01", 0.15) is None
    assert M.spread_aware_band(None, {"bid": 0.47, "ask": 0.45},
                               "0.01", 0.15) is None
    # no informative edge
    assert M.spread_aware_band(None, {"bid": 0.005, "ask": 0.10},
                               "0.01", 0.15) is None


def test_default_width_is_the_existing_snapshot_bound():
    assert M.FAIR_SPREAD_AWARE is False
    assert M.FAIR_SPREAD_AWARE_MAX_WIDTH == 0.10
    assert M.FAIR_QUARANTINE_CFG["book_max_width"] == 0.0


# ------------------------------------------------------- quarantine rule
def _band(bid, ask):
    return M.spread_aware_band(None, {"bid": bid, "ask": ask}, "0.01", 0.15)


def test_quarantine_admits_book_bounded_wide_book_only():
    src = {"bid": 0.30, "ask": 0.42, "age_s": 1.0,
           "reject": (5.0, "wide_spread")}
    band = _band(0.30, 0.42)
    assert M.fair_quarantine_why(band, src, (0.33, 0.39), CFG) is None
    # flag off (width 0): unchanged refusal
    off = dict(CFG, book_max_width=0.0)
    assert M.fair_quarantine_why(band, src, (0.33, 0.39), off).startswith(
        "fq_source_wide_spread")
    # a plain mid fair from the same book: unchanged refusal
    mid = {"p": D("0.36"), "lo": D("0.35"), "hi": D("0.37"),
           "source": "intl"}
    assert M.fair_quarantine_why(mid, src, (0.33, 0.39), CFG).startswith(
        "fq_source_wide_spread")
    # the book moved outside the band: withheld
    moved = dict(src, bid=0.25, ask=0.37)
    assert M.fair_quarantine_why(band, moved, None, CFG).startswith(
        "fq_source_wide_spread")
    # other snapshot refusals still hold
    assert M.fair_quarantine_why(band, dict(src, reject=(5.0, "one_sided")),
                                 None, CFG).startswith("fq_snapshot_rejected")
    # far from the executable PMUS mid: still refused
    assert M.fair_quarantine_why(band, src, (0.55, 0.57), CFG).startswith(
        "fq_disagrees_pmus_mid")


# ---------------------------------------------------- snapshot validator
def _snap(bid, ask, tok="tok-w"):
    return {"asset_id": tok, "timestamp": 1000.0,
            "bids": [{"price": str(bid), "size": "5"}],
            "asks": [{"price": str(ask), "size": "5"}]}


def test_snapshot_refusal_unchanged_bounds_kept_only_when_configured():
    g = XV.IntlGuard(lambda p: {}, lambda p: {}, max_age_s=20.0)
    assert g.snapshot_check("tok-w", _snap(0.30, 0.42), 1000.0) == \
        (None, "wide_spread")
    assert not getattr(g, "wide_top", None)
    g.snap_cfg = dict(g.snap_cfg, wide_book_max_spread=0.15)
    assert g.snapshot_check("tok-w", _snap(0.30, 0.42), 1000.0) == \
        (None, "wide_spread")
    assert g.wide_top["tok-w"] == {"bid": 0.30, "ask": 0.42, "t": 1000.0}
    assert "tok-w" not in g.intl.top                 # no mid is served
    g.snapshot_check("tok-x", _snap(0.01, 0.43, "tok-x"), 1000.0)
    assert "tok-x" not in g.wide_top                 # wider than allowed


# ------------------------------------------------------ engine, end to end
def test_flag_on_wide_book_qualifies_on_its_bounds(rt, monkeypatch):  # noqa
    e, v = slate(rt, monkeypatch, tt=("0.40", "0.52"))
    monkeypatch.setattr(M, "FAIR_SPREAD_AWARE", True)
    monkeypatch.setattr(M, "FAIR_SPREAD_AWARE_MAX_WIDTH", 0.15)
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    monkeypatch.setitem(M.FAIR_QUARANTINE_CFG, "book_max_width", 0.15)
    assert e.intl_fair(TT) is None                   # mid of a wide book
    band = e.rl_band(TT)
    assert band["lo"] == D("0.39") and band["hi"] == D("0.53")
    q = e.rl_qualify(TT, PER)
    # PMUS 0.45 / 0.47: YES at 0.45 > intl bid; NO at 0.53 > 1 - intl ask
    assert q["why"] == "no_side_with_ev_and_room"


def test_flag_on_incident_book_still_withheld(rt, monkeypatch):  # noqa
    e, v = slate(rt, monkeypatch, tt=("0.01", "0.43"))
    monkeypatch.setattr(M, "FAIR_SPREAD_AWARE", True)
    monkeypatch.setattr(M, "FAIR_SPREAD_AWARE_MAX_WIDTH", 0.15)
    assert e.rl_band(TT) is None
    assert e.rl_qualify(TT, PER)["why"] == "no_independent_fair"


# --------------------------------------------------------- funnel by kind
def test_funnel_kind_breakdown_names_the_line_market_reason():
    slugs = ["aec-atp-a-b-2026-12-07", "asc-nba-bos-sa-2026-12-07-pos-5pt5",
             "tsc-nba-bos-sa-2026-12-07-220pt5",
             "astatc-nba-bos-sa-2026-12-07-x-points-20"]
    fair = {"aec-atp-a-b-2026-12-07": {"p": 0.5}}
    out = M.funnel_kind_breakdown(slugs, fair.get, False)
    assert out["moneyline"] == {"discovered": 1, "fair": 1, "why": {}}
    for k in ("spread_or_line", "total", "prop"):
        assert out[k]["why"] == {"market_types_off": 1}
    on = M.funnel_kind_breakdown(slugs, fair.get, True)
    assert on["total"]["why"] == {"no_independent_fair": 1}
