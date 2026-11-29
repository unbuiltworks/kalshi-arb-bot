"""2026-11-29: the Kalshi tennis fallback when the international refusal's
ONLY reason is a missing competition class. Kalshi must then verify, on
its own: full player identities, a unique match inside the start
tolerance, a clear Kalshi class, and compatible settlement text. Every
other doubt still fails closed."""
from decimal import Decimal as D

import pytest

from src import pmus_sports_two_sided as M
from src import pmus_sports_xv as XV
from src import pmus_tennis_kalshi as K
from tests.test_pmus_tennis_fair_path import E, Guard
from tests.test_pmus_tennis_kalshi import SEC_HALF, SLUG, US_DESC, kev, pm

MISSING = "intl_class_missing_reference"


class ResolvingReader:
    """fair() from a REAL K.resolve on the given events."""

    def __init__(self, pm_market, events):
        self.pm, self.events, self.calls, self.info = pm_market, events, 0, {}

    def fair(self, slug, ub, ua, live):
        self.calls += 1
        tk = K.resolve(slug, self.pm, self.events, self.info)
        if tk is None:
            return None, self.info.get("why")
        return {"mid": .7, "lo": .69, "hi": .71, "spread": .02}, None


def _run(monkeypatch, pm_market, events, why=MISSING):
    r = ResolvingReader(pm_market, events)
    monkeypatch.setattr(K, "reader", lambda: r)
    monkeypatch.setattr(M, "RN1_TENNIS", True)
    monkeypatch.setattr(M, "RN1_TENNIS_KALSHI", True)
    monkeypatch.setitem(XV.TENNIS_WHY, SLUG, why)
    return E(Guard(tok=None)).intl_fair(SLUG), r


def test_missing_class_only_falls_back_when_kalshi_verifies(monkeypatch):
    monkeypatch.setitem(XV.TENNIS_WHY, SLUG, MISSING)
    assert E(Guard(tok=None))._intl_refused_why(SLUG) is None
    f, r = _run(monkeypatch, pm(), [kev()])
    assert f == D("0.7") and r.calls == 1 and r.info["why"] is None


@pytest.mark.parametrize("pm_market,events,why", [
    # conflicting class: the US text says ITF, Kalshi says ATP Challenger
    (pm(desc=US_DESC.replace("ATP match", "ITF match")), [kev()],
     "kalshi_class_conflict"),
    # Kalshi class not clear (no product_metadata competition)
    (pm(), [kev(comp="")], "kalshi_class_missing_reference"),
    # Kalshi metadata disagreeing with its own series
    (pm(), [kev(comp="ATP Paris")], "kalshi_class_missing_reference"),
    # ambiguous names: a surname / initial form never matches
    (pm(yes="R. Guna"), [kev()], "kalshi_not_listed"),
    (pm(yes="Guna"), [kev()], "us_names_not_full"),
    (pm(), [kev(("R. Guna", "Cem Ilkel"))], "kalshi_not_listed"),
    # ambiguous match: two same-player events
    (pm(), [kev(), kev(day="26NOV30")], "kalshi_ambiguous_2"),
    # start mismatch
    (pm(start="2026-11-29T20:30:00Z"), [kev()], "kalshi_start_drift"),
    # incompatible settlement
    (pm(), [kev(sec=SEC_HALF)], "kalshi_walkover_pays_otherwise"),
    (pm(desc="settles to the winner"), [kev()], "us_settlement_unverified"),
])
def test_missing_class_fallback_still_fails_closed(monkeypatch, pm_market,
                                                   events, why):
    f, r = _run(monkeypatch, pm_market, events)
    assert f is None and r.info["why"] == why


@pytest.mark.parametrize("other", ["intl_class_conflict",
                                   "intl_class_mismatch",
                                   "intl_names_ambiguous", "ambiguous_2",
                                   "intl_start_mismatch",
                                   "intl_settlement_text_not_verified"])
def test_other_intl_refusals_never_reach_kalshi(monkeypatch, other):
    f, r = _run(monkeypatch, pm(), [kev()], why=other)
    assert f is None and r.calls == 0
