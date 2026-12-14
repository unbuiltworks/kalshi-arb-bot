"""Up to two unsettled earlier windows under the campaign overlap gate
(L5_BTC5M_MAX_UNSETTLED_WINDOWS, default OFF = 1).

2026-12-13: the venue's settlement took 8-10 minutes after close, so
CAMPAIGN_TOO_MANY_UNSETTLED_WINDOWS sat out 4 of 12 windows.
"""
import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_settle_retry as SR
from tests.test_l5_btc5m_campaign_overlap import (      # noqa: F401
    _Ex, _T, _reasons, overlap, row, session, worst)
from tests.test_l5_btc5m_hold_release import (          # noqa: F401
    armed, live, rig, wander)
from tests.test_l5_btc5m_probe_campaign import M1, M2, M3, NOW

CUR = "btc-updown-5m-current"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    RUN.CLOSE_VERIFIED.clear()
    monkeypatch.delenv(X.CAMPAIGN_LOSS_HALT_ENV, raising=False)
    monkeypatch.setattr(SR, "ACTIVE", None)
    yield
    RUN.CLOSE_VERIFIED.clear()


@pytest.fixture
def two(monkeypatch, overlap):
    monkeypatch.setenv(RUN.MAX_UNSETTLED_ENV, "2")


# ---------------------------------------------------------------- the flag

@pytest.mark.parametrize("raw", [None, "", "1", "0", "3", "ON", " two", "2.0"])
def test_anything_but_exactly_2_keeps_one(monkeypatch, raw):
    if raw is None:
        monkeypatch.delenv(RUN.MAX_UNSETTLED_ENV, raising=False)
    else:
        monkeypatch.setenv(RUN.MAX_UNSETTLED_ENV, raw)
    assert RUN.max_unsettled_windows() == 1


def test_exactly_2_allows_two(monkeypatch):
    monkeypatch.setenv(RUN.MAX_UNSETTLED_ENV, " 2 ")
    assert RUN.max_unsettled_windows() == 2


# ------------------------------------------------------ flag OFF: unchanged

def test_off_two_unsettled_still_sit_out(overlap, monkeypatch):
    monkeypatch.delenv(RUN.MAX_UNSETTLED_ENV, raising=False)
    t = _T([row(M1), row(M3)])
    s = session(_Ex([M1, M3]), t, market=CUR)
    g = s.gates()
    assert g["reason"] == "CAMPAIGN_TOO_MANY_UNSETTLED_WINDOWS"
    assert t.reads == 0                      # refused before any read
    assert s.gates()["reason"] == "CAMPAIGN_WINDOW_SAT_OUT"


def test_off_one_unsettled_still_passes(overlap, monkeypatch):
    monkeypatch.delenv(RUN.MAX_UNSETTLED_ENV, raising=False)
    assert session(_Ex([M1]), _T([row(M1)]), market=CUR).gates()["ok"]


def test_the_flag_without_the_overlap_switch_does_nothing(monkeypatch):
    from src import l5_behaviour_probe as P
    monkeypatch.setenv(P.CAMPAIGN_DOC_ENV, "{}")
    monkeypatch.delenv(RUN.CAMPAIGN_OVERLAP_ENV, raising=False)
    monkeypatch.setenv(RUN.MAX_UNSETTLED_ENV, "2")
    g = session(_Ex([M1]), _T([row(M1)]), market=CUR).gates()
    assert g["reason"] == "CAMPAIGN_PREVIOUS_WINDOW_NOT_SETTLED"


# ---------------------------------------------------------- flag ON at 2

def test_on_two_verified_unsettled_windows_pass(two):
    t = _T([row(M1), row(M3)])
    s = session(_Ex([M1, M3]), t, market=CUR)
    assert s.gates()["ok"] is True
    assert s.gates()["ok"] is True
    assert t.reads == 2                      # each verified once per window


def test_on_a_third_unsettled_window_is_still_blocked(two):
    t = _T([row(M1), row(M2), row(M3)])
    s = session(_Ex([M1, M2, M3]), t, market=CUR)
    g = s.gates()
    assert g["reason"] == "CAMPAIGN_TOO_MANY_UNSETTLED_WINDOWS"
    assert g["max_unsettled_windows"] == 2 and t.reads == 0
    assert s.gates()["reason"] == "CAMPAIGN_WINDOW_SAT_OUT"


@pytest.mark.parametrize("ex,t,reason", [
    (_Ex([M1, M3], live=[M3]), _T([row(M1), row(M3)]),
     "CAMPAIGN_PREVIOUS_WINDOW_HAS_OPEN_ORDERS"),
    (_Ex([M1, M3]), _T([row(M1), row(M3, up="0.3000")]),
     "CAMPAIGN_PREVIOUS_WINDOW_DISAGREES_WITH_VENUE"),
    (_Ex([M1, M3]), _T([row(M1)]), "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE"),
    (_Ex([M1, M3]), _T(fail=True), "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED"),
])
def test_on_every_unsettled_window_is_verified(two, ex, t, reason):
    s = session(ex, t, market=CUR)
    assert s.gates()["reason"] == reason
    ex._pending, ex._live = [], ()
    assert s.gates()["reason"] == "CAMPAIGN_WINDOW_SAT_OUT"


def test_on_restart_with_two_pending_reverifies_strictly(two):
    """A restart forgets CLOSE_VERIFIED and the per-window cache; the pending
    set is derived from the durable ledger, so both are verified afresh."""
    lg = {C.UP: {"qty": D("0.31")}, C.DOWN: {"qty": D("0.31")}}
    RUN.CLOSE_VERIFIED[M1] = {"at": 1000.0, "up": "0.31", "down": "0.31"}
    RUN.CLOSE_VERIFIED[M3] = {"at": 1000.0, "up": "0.31", "down": "0.31"}
    assert RUN.close_verified(M1, lg, 1000.0)
    assert session(_Ex([M1, M3]), _T([]), market=CUR).gates()["ok"] is True
    RUN.CLOSE_VERIFIED.clear()              # the restart
    s = session(_Ex([M1, M3]), _T([]), market=CUR)
    assert s.gates()["reason"] == "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE"
    #: venue rows back (or venue settled): passes again on fresh reads
    assert session(_Ex([M1, M3]), _T([row(M1), row(M3)]),
                   market=CUR).gates()["ok"] is True


def test_on_delayed_settlement_of_10_minutes(two):
    """Windows close every 300 s, settlement lands ~600 s after close: at the
    open of window n, n-1 and n-2 are unsettled, n-3 has just settled."""
    pend = [M1, M3]
    for k in range(4):
        s = session(_Ex(pend), _T([row(m) for m in pend]),
                    market="w%d" % k)
        assert s.gates()["ok"] is True
    #: at 15 minutes (a slower settlement) three are pending: still blocked
    s = session(_Ex([M1, M2, M3]), _T([row(M1), row(M2), row(M3)]),
                market=CUR)
    assert s.gates()["reason"] == "CAMPAIGN_TOO_MANY_UNSETTLED_WINDOWS"


def test_on_a_settle_conflict_hold_stays_pending_and_counts(two, tmp_path,
                                                          monkeypatch):
    """6eafa644's retry holds a conflicting market: it is never settled, so
    it stays in pending_settlement, keeps its reserve and fills a slot."""
    class _W:
        def held(self):
            return frozenset({M1})
    monkeypatch.setattr(SR, "ACTIVE", _W())
    assert M1 in SR.held_markets()

    class _Tv(_T):
        def settlement(self, m):
            return {"terminal": True, "settlement_px": "1"}
    ex = _Ex([M1, M3])
    rec = RUN.reconcile_pending(ex, _Tv([]))
    assert rec["pending"][0]["why"] == "SETTLE_CONFLICT_HELD"
    assert M1 in ex.pending_settlement()
    #: held + one more + current: a third pending is still refused
    s = session(_Ex([M1, M2, M3]), _T([row(M1), row(M2), row(M3)]),
                market=CUR)
    assert s.gates()["reason"] == "CAMPAIGN_TOO_MANY_UNSETTLED_WINDOWS"


# --------------------------------- loss stops with results still pending

def _halt(monkeypatch, k=3, usd="0.15"):
    monkeypatch.setenv(X.CAMPAIGN_LOSS_HALT_ENV, json.dumps({
        "campaign_id": "two-unsettled",
        "started_utc": (NOW - dt.timedelta(hours=2)).isoformat(),
        "issued_utc": (NOW - dt.timedelta(hours=2)).isoformat(),
        "expires_utc": (NOW + dt.timedelta(hours=2)).isoformat(),
        "max_loss_usd": "2.00", "venue_results": {},
        X.CONSEC_STOP_K_FIELD: k, X.CONSEC_STOP_USD_FIELD: usd}))


class _HEx(_Ex):
    def __init__(self, pending, hist, books):
        super().__init__(pending)
        self.hist, self.books = hist, books

    def settled_history(self):
        return self.hist

    def inventory(self, m):
        u, uc, d, dc = (D(x) for x in self.books[m])
        return {C.UP: {"qty": u, "cost": uc}, C.DOWN: {"qty": d, "cost": dc}}


def _h(*pnls):
    return {"h%d" % i: {"at": NOW - dt.timedelta(minutes=60 - i),
                        "pnl": D(p)} for i, p in enumerate(pnls)}


LOSER = ("0.31", "0.31", "0", "0")          # one-sided: worst case 0.31
PAIR = ("0.31", "0.14", "0.31", "0.15")     # matched under 1: worst case 0


def _rows():
    return _T([row(M1, "0.3100", "0"), row(M3, "0.3100", "0")])


def test_one_settled_loss_plus_two_pending_losers_blocks(two, monkeypatch):
    _halt(monkeypatch)
    ex = _HEx([M1, M3], _h("0.05", "-0.20"), {M1: LOSER, M3: LOSER})
    ex._legs = ("0.31", "0")
    g = session(ex, _rows(), market=CUR).gates()
    assert g["reason"] == "CAMPAIGN_PENDING_COULD_COMPLETE_LOSS_STOP"
    assert (g["settled_run"], g["pending_could_lose"]) == (1, 2)


def test_two_pending_losers_alone_leave_room_for_one_more(two, monkeypatch):
    """0 settled + 2 pending possible losses: this window could be loss 3,
    which is exactly what K=3 allows when results arrive in order."""
    _halt(monkeypatch)
    ex = _HEx([M1, M3], _h("0.05"), {M1: LOSER, M3: LOSER})
    ex._legs = ("0.31", "0")
    assert session(ex, _rows(), market=CUR).gates()["ok"] is True


def test_a_pending_window_that_cannot_lose_the_threshold_is_not_counted(
        two, monkeypatch):
    _halt(monkeypatch)
    ex = _HEx([M1, M3], _h("-0.20", "-0.20"), {M1: PAIR, M3: PAIR})
    assert session(ex, _T([row(M1), row(M3)]), market=CUR).gates()["ok"]


def test_settled_stop_still_refuses_on_its_own(two, monkeypatch):
    _halt(monkeypatch)
    ex = _HEx([M1, M3], _h("-0.20", "-0.20", "-0.20"),
              {M1: PAIR, M3: PAIR})
    g = session(ex, _T([row(M1), row(M3)]), market=CUR).gates()
    assert g["reason"] == "CAMPAIGN_PENDING_CONSEC_UNREADABLE"
    assert g["verdict"] == X.CONSEC_STOP_REASON


def test_unreadable_history_refuses(two, monkeypatch):
    _halt(monkeypatch)
    ex = _HEx([M1, M3], None, {M1: PAIR, M3: PAIR})
    g = session(ex, _T([row(M1), row(M3)]), market=CUR).gates()
    assert g["reason"] == "CAMPAIGN_PENDING_CONSEC_UNREADABLE"


def test_flag_off_the_pending_stop_check_is_not_applied(overlap, monkeypatch):
    monkeypatch.delenv(RUN.MAX_UNSETTLED_ENV, raising=False)
    _halt(monkeypatch)
    ex = _HEx([M1], _h("-0.20", "-0.20"), {M1: LOSER})
    ex._legs = ("0.31", "0")
    t = _T([row(M1, "0.3100", "0")])
    assert session(ex, t, market=CUR).gates()["ok"] is True


# -------------------------- aggregate exposure and the campaign loss room

BOOK2 = {M1: ("0.35", "0.35", "0", "0"), M3: ("0", "0", "0.35", "0.35")}


def test_two_pending_worst_cases_add_up():
    assert worst(BOOK2) == D("0.70")
    assert worst({M1: BOOK2[M1]}) == D("0.35")


def test_one_pending_worst_case_fits_the_060_room(rig, monkeypatch):
    w = worst({M1: BOOK2[M1]})
    monkeypatch.setattr(type(rig.ex), "pending_worst_case_usd",
                        lambda self, exclude=None: w)
    assert sum(s["placed"] for s in wander(rig, 3)) > 0


def test_two_pending_worst_cases_together_bind_the_room(rig, monkeypatch):
    w = worst(BOOK2)
    monkeypatch.setattr(type(rig.ex), "pending_worst_case_usd",
                        lambda self, exclude=None: w)
    steps = wander(rig, 3)
    assert rig.venue.sent == []
    assert ("CAMPAIGN_LOSS_HALT:UNSETTLED_WORST_CASE_EXHAUSTS_ROOM"
            in _reasons(steps))
