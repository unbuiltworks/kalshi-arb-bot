"""Review 30 Nov: ATP Challenger tennis probe (release 1681d4f10).

The probe's limits at production values, checked at the final gate on a
tennis slug; the tennis phase rule repeated at the final gate; the Kalshi
freshness guard (a quote unchanged while the US book moved is refused);
the `atp` allowlist token; international-first precedence.
"""
import time
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from src import pmus_tennis as TN
from src import pmus_tennis_kalshi as K
from tests.test_pmus_sports_final_gate import g, refusals, sent  # noqa: F401
from tests.test_pmus_tennis_kalshi import SLUG, kev, pm

T1, T2 = "aec-atp-a-b-2026-11-30", "aec-atp-c-d-2026-11-30"
LIVE = {"type": "tennis", "live": True, "period": "S1"}


@pytest.fixture
def probe(g, monkeypatch):                                # noqa: F811
    """Production values of the probe (packet section 4c)."""
    e, v = g
    for mod, name, val in (
            (R, "QTY", D("2")), (R, "PAIR_CAP", D("0.97")),
            (R, "PER_MARKET_USD", D("12")), (R, "RESIDUAL_CAP_USD", D("3")),
            (R, "TOTAL_SPEND_USD", D("60")),
            (R, "TOTAL_UNMATCHED_USD", D("10"))):
        monkeypatch.setattr(mod, name, val)
    return e, v


def test_clip_two_at_the_gate_and_the_latch_above_it(probe, capsys):
    e, v = probe
    e.place(T1, "YES", D("0.40"), D("3"), "rn1_open")
    assert sent(v) == [] and refusals(capsys)[-1] == "size_above_maximum:3>2"
    e.place(T1, "YES", D("0.40"), D("2"), "rn1_open")
    assert len(sent(v)) == 1
    oid = next(iter(e.b.m(T1)["orders"]))
    e.b.m(T1)["orders"][oid]["qty"] = "3"        # a clip-3 order in the book
    e.safety_check(None)
    assert e.b.d["safety_latch"]["why"] == "order_qty_exceeds_clip"


def test_no_taker_path_for_tennis(probe, capsys):
    e, v = probe
    e.place(T1, "YES", D("0.50"), D("1"), "rn1_open", post_only=False)
    e.place(T1, "NO", D("0.52"), D("1"), "two_sided_complete",
            post_only=False)
    assert sent(v) == []
    assert set(refusals(capsys)) == {"taker_not_authorized"}


def test_pair_cap_097_on_a_tennis_slug(probe, capsys):
    e, v = probe
    mk = e.b.m(T1)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("1"), D("0.60")
    e.place(T1, "NO", D("0.38"), D("1"), "two_sided_complete")
    assert refusals(capsys)[-1].startswith("pair_cost_above_cap")
    e.place(T1, "NO", D("0.37"), D("1"), "two_sided_complete")
    assert len(sent(v)) == 1


def test_per_market_12_and_residual_3(probe, capsys):
    e, v = probe
    mk = e.b.m(T1)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("10"), D("5.60")
    mk["pos"]["NO"], mk["cost"]["NO"] = D("10"), D("5.60")
    e.place(T1, "YES", D("0.48"), D("2"), "rn1_extend")   # 12.16 > 12
    assert refusals(capsys)[-1].startswith("per_market_spend")
    mk["pos"]["YES"], mk["cost"]["YES"] = D("6"), D("2.80")
    mk["pos"]["NO"], mk["cost"]["NO"] = D("0"), D("0")
    e.place(T1, "YES", D("0.48"), D("2"), "rn1_extend")   # 3.76 unpaired
    assert refusals(capsys)[-1].startswith("per_market_unpaired")


def test_campaign_60_and_unpaired_10_span_markets(probe, capsys,
                                                  monkeypatch):
    e, v = probe
    mk = e.b.m(T2)
    mk["orders"]["seed"] = {"side": "YES", "px": "0.5", "qty": "1",
                            "filled": "1", "open": False,
                            "stage": "rn1_open", "placed_at": time.time()}
    mk["pos"]["YES"], mk["cost"]["YES"] = D("20"), D("9.80")
    e.place(T1, "YES", D("0.47"), D("1"), "rn1_open")
    assert refusals(capsys)[-1].startswith("campaign_unpaired")
    mk["pos"]["YES"], mk["cost"]["YES"] = D("120"), D("59.80")
    mk["pos"]["NO"], mk["cost"]["NO"] = D("120"), D("0.10")
    monkeypatch.setattr(R, "PER_MARKET_USD", D("100"))
    e.place(T1, "YES", D("0.47"), D("1"), "rn1_open")
    assert refusals(capsys)[-1].startswith("campaign_spend")
    assert sent(v) == []


def test_daily_stop_10_refuses_an_opening(probe, capsys, monkeypatch):
    e, v = probe
    monkeypatch.setattr(M, "DAILY_LOSS_USD", D("10"))
    monkeypatch.setattr(e, "day_change", lambda: D("-10.01"))
    e.place(T1, "YES", D("0.47"), D("1"), "rn1_open")
    assert refusals(capsys)[-1] == "daily_loss_stop"
    assert sent(v) == []


# ------------------------------------------------ tennis phase at the gate
def test_tennis_phase_repeated_at_the_final_gate(probe, capsys,
                                                 monkeypatch):
    e, v = probe
    monkeypatch.setattr(M, "RN1_TENNIS", True)
    monkeypatch.setenv("PMUS_RN1_TENNIS_LEAGUES", "atp")
    fresh = {TN.SEEN_KEY: time.time()}
    for st, why in ((None, "tennis:tennis_state_unknown"),
                    ({**LIVE, "period": "NS", "live": False, **fresh},
                     "tennis:tennis_prematch_walkover_rule_differs"),
                    ({**LIVE, "period": "S3", **fresh}, "tennis:tennis_set_S3"),
                    ({**LIVE, "period": "TB1", **fresh},
                     "tennis:tennis_tiebreak"),
                    ({**LIVE, TN.SEEN_KEY: time.time() - 121},
                     "tennis:tennis_state_stale")):
        v.states = {T1: st} if st else {}
        e.place(T1, "YES", D("0.47"), D("1"), "rn1_open")
        assert refusals(capsys)[-1] == why
    assert sent(v) == []
    v.states = {T1: {**LIVE, **fresh}}
    e.place(T1, "YES", D("0.47"), D("1"), "rn1_open")
    assert len(sent(v)) == 1
    # a completion is never refused by the phase rule
    v.states = {}
    mk = e.b.m(T2)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("1"), D("0.60")
    e.place(T2, "NO", D("0.37"), D("1"), "two_sided_complete")
    assert len(sent(v)) == 2


def test_tennis_phase_gate_absent_with_the_flag_off(probe, monkeypatch):
    e, v = probe
    monkeypatch.setattr(M, "RN1_TENNIS", False)
    v.states = {}
    e.place(T1, "YES", D("0.47"), D("1"), "rn1_open")
    assert len(sent(v)) == 1


# ---------------------------------------------------- Kalshi freshness
def _reader(state):
    def get(path):
        if path.startswith("/events?series_ticker=KXATPCHALLENGERMATCH"):
            return {"events": [kev()]}
        if path.startswith("/events"):
            return {"events": []}
        return {"markets": [{"ticker": "KXATPCHALLENGERMATCH-26NOV29GUNILK-GUN",
                             "status": "active",
                             "yes_bid_dollars": state["bid"],
                             "yes_ask_dollars": state["ask"],
                             "yes_bid_size_fp": "900",
                             "yes_ask_size_fp": "800"}]}
    r = K.Reader(get, clock=lambda: state["t"])
    r.note(SLUG, pm())
    return r


def test_age_is_receipt_time_and_the_cap_cannot_be_raised(monkeypatch):
    monkeypatch.setenv("PMUS_RN1_TENNIS_KALSHI_MAX_AGE_S", "60")
    monkeypatch.setenv("PMUS_RN1_TENNIS_KALSHI_FROZEN_S", "999")
    monkeypatch.setenv("PMUS_RN1_TENNIS_KALSHI_UNCHANGED_MAX_S", "9999")
    assert (K.max_age_s(), K.frozen_s(), K.unchanged_max_s()) == \
        (5.0, 30.0, 300.0)
    st = {"t": 50.0, "bid": "0.78", "ask": "0.79"}
    r = _reader(st)
    r.poll_once()
    assert r.fair(SLUG, .78, .79, live=True)[1] is None
    st["t"] = 55.5                                   # reader thread dead
    assert r.fair(SLUG, .78, .79, live=True) == (None, "kalshi_stale")
    st["t"] = 49.0 - 0.5                             # clock went back
    assert r.fair(SLUG, .78, .79, live=True) == (None, "kalshi_stale")


def test_unchanged_payload_refused_once_the_us_book_moved():
    st = {"t": 50.0, "bid": "0.78", "ask": "0.79"}
    r = _reader(st)
    r.poll_once()
    assert r.fair(SLUG, .78, .79, live=True)[1] is None
    st["t"] = 75.0
    r.poll_once()                                    # same payload re-read
    assert r.fair(SLUG, .79, .80, live=True)[1] is None   # within 30 s
    st["t"] = 81.0
    r.poll_once()
    assert r.fair(SLUG, .78, .79, live=True)[1] is None   # US not moved
    assert r.fair(SLUG, .79, .80, live=True) == \
        (None, "kalshi_book_frozen_while_us_moved")
    st.update(bid="0.79", ask="0.80", t=82.0)       # Kalshi changes: ok again
    r.poll_once()
    assert r.fair(SLUG, .79, .80, live=True)[1] is None


def test_unchanged_for_five_minutes_refused_whatever_the_us_did():
    st = {"t": 50.0, "bid": "0.78", "ask": "0.79"}
    r = _reader(st)
    r.poll_once()
    st["t"] = 351.0
    r.poll_once()
    assert r.fair(SLUG, .78, .79, live=True) == \
        (None, "kalshi_book_unchanged")


def test_a_payload_that_reappears_unchanged_after_an_outage_is_not_new():
    st = {"t": 50.0, "bid": "0.78", "ask": "0.79", "up": True}
    r = _reader(st)
    r.poll_once()
    assert r.fair(SLUG, .78, .79, live=True)[1] is None
    real = r.get
    r.get = lambda p: (_ for _ in ()).throw(OSError("down")) \
        if p.startswith("/markets") else real(p)
    st["t"] = 70.0
    r.poll_once()
    assert r.fair(SLUG, .78, .79, live=True) == (None, "kalshi_no_quote")
    r.get = real
    st["t"] = 85.0
    r.poll_once()
    assert r.fair(SLUG, .80, .81, live=True) == \
        (None, "kalshi_book_frozen_while_us_moved")


def test_partial_response_drops_the_missing_ticker():
    st = {"t": 50.0, "bid": "0.78", "ask": "0.79"}
    r = _reader(st)
    r.poll_once()
    r.get = lambda p: {"markets": []} if p.startswith("/markets") else \
        {"events": [kev()]}
    r.poll_once()
    assert r.fair(SLUG, .78, .79, live=True) == (None, "kalshi_no_quote")


def test_requests_ask_for_no_cached_copy(monkeypatch):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"
    import urllib.request

    def fake(req, timeout):
        seen.update(req.headers)
        return Resp()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    K._get("/markets?tickers=X")
    assert seen.get("Cache-control") == "no-cache"


# ------------------------------------------------------- mapping extras
def test_doubles_surname_only_and_two_hits_refused():
    info = {}
    assert K.resolve(SLUG, pm("Guna", "Ilkel"), [kev()], info) is None
    assert info["why"] == "us_names_not_full"
    assert K.resolve(SLUG, pm("Robert Guna / A B", "Cem Ilkel / C D"),
                     [kev()], info) is None
    assert K.resolve(SLUG, pm(), [kev(), kev(day="26NOV30")], info) is None
    assert info["why"] == "kalshi_ambiguous_2"
    assert K.resolve(SLUG, pm(), [kev(day="26DEC02")], info) is None
    assert info["why"] == "kalshi_not_listed"


def test_best_of_five_refused():
    st = {**LIVE, TN.SEEN_KEY: time.time(),
          "tennisState": {"tournamentName": "Davis Cup Finals"}}
    import os
    os.environ["PMUS_RN1_TENNIS_LEAGUES"] = "atp"
    try:
        assert TN.open_why(T1, st) == "tennis_best_of_five_unverified"
    finally:
        del os.environ["PMUS_RN1_TENNIS_LEAGUES"]


# ----------------------------------------------------- allowlist token
def test_atp_token_admits_only_atp(monkeypatch):
    class E:
        scope_block = M.Engine.scope_block
    monkeypatch.setattr(M, "STRICT_SPORTS", True)
    monkeypatch.setattr(M, "OPEN_GATE_ALLOW_SPORTS", frozenset(
        "nba,nhl,cbb,cfb,nfl,atp".split(",")))
    assert E().scope_block("aec-atp-a-b-2026-11-30") is None
    for lg in ("wta", "itfme", "itfwo", "atpdb", "wtadb", "utr", "atpcq",
               "setka", "wtt", "daviscup"):
        assert E().scope_block(f"aec-{lg}-a-b-2026-11-30") == \
            "competition_not_permitted"
    monkeypatch.setenv("PMUS_RN1_TENNIS_LEAGUES", "atp,wta,itfme,bogus")
    assert TN.leagues() == ("atp", "wta", "itfme")
