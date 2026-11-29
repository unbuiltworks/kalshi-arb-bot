"""UNIQUE-MATCH GATE (review 30 Nov): a tennis fair (Kalshi or
international) only when player identities, competition class, scheduled
start (+/- 90 min of a US start field) and settlement establish exactly ONE
candidate match among every same-player match within +/- 2 days."""
from datetime import timedelta

import pytest

from src import pmus_tennis as T
from src import pmus_tennis_kalshi as K
from tests import test_pmus_tennis as TT
from tests.test_pmus_tennis_kalshi import PRIM, SLUG, US_DESC, kev, pm

CH_DESC = US_DESC.replace("ATP match", "ATP Challenger match")


def kr(events, m=None):
    info = {}
    return K.resolve(SLUG, m or pm(), events, info), info.get("why")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PMUS_RN1_TENNIS", "1")
    monkeypatch.setenv("PMUS_RN1_TENNIS_LEAGUES", "atp")


# ------------------------------------------------------------------ Kalshi
def test_kalshi_one_candidate_maps_with_us_class_missing():
    assert T.us_class(SLUG, pm()) is None          # US says only "ATP"
    assert kr([kev()])[0] == "KXATPCHALLENGERMATCH-26NOV29GUNILK-GUN"
    assert kr([kev()], pm(desc=CH_DESC))[0]        # US says Challenger


@pytest.mark.parametrize("events", [
    [kev(), kev(suffix="ILKGUN")],                 # same day, two events
    [kev(), kev(day="26NOV28")],                   # the day before
    [kev(), kev(day="26NOV30", occ="2026-11-29T16:30:00Z")],  # both fit
])
def test_kalshi_two_same_player_matches_in_window_refused(events):
    assert kr(events) == (None, "kalshi_ambiguous_2")


def test_kalshi_class_missing_on_one_side_refused():
    # reference class missing: no product_metadata, or one that disagrees
    # with the series
    assert kr([kev(comp="")]) == (None, "kalshi_class_missing_reference")
    assert kr([kev(comp="ATP Paris")]) == (None,
                                           "kalshi_class_missing_reference")


def test_kalshi_class_mismatch_refused(monkeypatch):
    monkeypatch.setitem(K.START_OFFSET, "KXATPMATCH", timedelta(hours=3))
    main = kev(ser="KXATPMATCH", prim=PRIM.replace("ATP Challenger",
                                                   "ATP Paris"))
    assert kr([main])[0]                            # US unknown: main ok
    assert kr([main], pm(desc=CH_DESC)) == (None, "kalshi_class_mismatch")
    itf = pm(desc=US_DESC.replace("ATP match", "ITF match"))
    assert kr([kev()], itf) == (None, "kalshi_class_conflict")


@pytest.mark.parametrize("occ,ok", [
    ("2026-11-29T16:30:00Z", True), ("2026-11-29T17:59:00Z", True),
    ("2026-11-29T18:01:00Z", False), ("2026-11-29T14:59:00Z", False),
    ("2026-11-29T20:30:00Z", False)])
def test_kalshi_start_drift(occ, ok):
    tk, why = kr([kev(occ=occ)])
    assert bool(tk) is ok and (ok or why == "kalshi_start_drift")


def test_kalshi_start_uses_the_us_question_time_too_and_refuses_unknown():
    m = pm(start="2026-11-29T16:00:00Z")
    assert kr([kev()], m) == (None, "kalshi_start_drift")
    m["question"] = ("Who will win ... scheduled for November 29, 2026 at "
                     "1:30 PM UTC?")
    assert kr([kev()], m)[0]
    e = kev()
    for x in e["markets"]:
        x.pop("occurrence_datetime")
    assert kr([e]) == (None, "kalshi_start_unknown")
    assert kr([kev(ser="KXATPMATCH",
                   prim=PRIM.replace("ATP Challenger", "ATP Paris"))]) == \
        (None, "kalshi_start_rule_unverified")


def test_start_tolerance_is_tighten_only(monkeypatch):
    monkeypatch.setenv("PMUS_RN1_TENNIS_START_MATCH_TOL_S", "99999")
    assert T.start_match_tol_s() == 5400
    monkeypatch.setenv("PMUS_RN1_TENNIS_START_MATCH_TOL_S", "600")
    assert kr([kev(occ="2026-11-29T16:45:00Z")]) == (None,
                                                     "kalshi_start_drift")


@pytest.mark.parametrize("ev,m,why", [
    (dict(sec=""), None, "kalshi_walkover_clause_missing"),
    (dict(prim=""), None, "kalshi_win_clause_missing"),
    ({}, pm(desc=""), "us_settlement_unverified"),
])
def test_settlement_text_missing_refused(ev, m, why):
    assert kr([kev(**ev)], m) == (None, why)


# ----------------------------------------------------------- international
def ir(*events, m=None):
    info = {}
    return T.resolve_strict(TT.gamma(*events), TT.SLUG, m or TT.pm(),
                            info), info.get("why")


def test_intl_one_candidate_with_class_maps():
    assert ir(TT.ev()) == ("TY", None)


def test_intl_two_same_player_matches_in_window_refused():
    assert ir(TT.ev(), TT.ev(slug="atp-guna-ilkel-2026-11-30",
                             start="2026-11-30 13:00:00+00")) == \
        (None, "ambiguous_2")
    assert ir(TT.ev(), TT.ev(slug="atp-guna-ilkel-2026-11-27",
                             start="2026-11-27 13:00:00+00")) == \
        (None, "ambiguous_2")


def test_intl_class_missing_or_mismatched_refused():
    plain = TT.INTL_DESC.replace(" in the ATP Challenger Chisinau", "")
    assert ir(TT.ev(desc=plain)) == (None, "intl_class_missing_reference")
    ch = TT.pm(desc=TT.US_DESC.replace("ATP match", "ATP Challenger match"))
    main = TT.INTL_DESC.replace("ATP Challenger", "ATP 500")
    assert ir(TT.ev(desc=main), m=ch) == (None, "intl_class_mismatch")
    assert ir(TT.ev(), m=ch) == ("TY", None)


def test_intl_start_drift_and_settlement_missing_refused():
    assert ir(TT.ev(start="2026-11-29 15:01:00+00")) == \
        (None, "intl_start_mismatch")
    assert ir(TT.ev(start="2026-11-29 14:59:00+00"))[0] == "TY"
    assert ir(TT.ev(desc="ATP Challenger match.")) == \
        (None, "intl_settlement_text_not_verified")


def test_intl_resolution_source_sentence_is_not_a_main_tour_class():
    t = ("...in the Trnava, Slovakia, Qualifying... The primary resolution "
         "source will be official information from the ATP Tour.")
    assert T.intl_class("atp-a-b-2026-11-29", t) is None
    assert T.intl_class("atp-a-b-2026-11-29", t + " ATP Challenger") == \
        T.CHALLENGER
    assert T.intl_class("atp-a-b-2026-11-29", "ATP 500 Basel") == T.MAIN
