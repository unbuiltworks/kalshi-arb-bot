"""Previous-window verification read retry (L5_BTC5M_PREV_WINDOW_READ_RETRY).

Observed 2026-12-22: a venue read error on the previous window's
verification sat out two of six campaign windows. ON retries the reads
inside the same gate call and, when the settlement read still fails, demands
the evidence already required for an unsettled window. Fail-closed
throughout; a refused window is still sat out to its end.
"""
import urllib.error

import pytest

from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_campaign_overlap as O
from tests.test_l5_btc5m_campaign_overlap import overlap  # noqa: F401

M1, M2 = O.M1, O.M2


@pytest.fixture(autouse=True)
def _clean():
    RUN.CLOSE_VERIFIED.clear()
    yield
    RUN.CLOSE_VERIFIED.clear()


@pytest.fixture
def on(monkeypatch, overlap):  # noqa: F811
    monkeypatch.setenv(RUN.PREV_WINDOW_READ_RETRY_ENV, "ON")


def http(code=503):
    return urllib.error.HTTPError("u", code, "x", None, None)


class T(O._T):
    """Venue double: the first `pos_fail` positions reads and the first
    `set_fail` settlement reads raise."""

    def __init__(self, rows=None, terminal=False, pos_fail=0, set_fail=0):
        super().__init__(rows, terminal)
        self.pos_fail, self.set_fail, self.set_reads = pos_fail, set_fail, 0

    def positions(self):
        self.reads += 1
        if self.reads <= self.pos_fail:
            raise http()
        return list(self.rows or [])

    def settlement(self, m):
        self.set_reads += 1
        if self.set_reads <= self.set_fail:
            raise http()
        return {"terminal": self.terminal, "settlement_px": "1"}


def session(ex, t):
    s = O.session(ex, t)
    s.slept, s.logs = [], []
    s.sleep = s.slept.append
    s._log = lambda k, d: s.logs.append((k, d))
    return s


def sat_out(s, ex, reason):
    ex._pending, ex._live = [], ()           # it clears a moment later
    assert s.gates() == {"ok": False, "reason": "CAMPAIGN_WINDOW_SAT_OUT",
                         "first_refusal": reason}


# ------------------------------------------------------------ the switch

@pytest.mark.parametrize("raw,want", [
    (None, False), ("", False), ("on", False), ("1", False), ("YES", False),
    ("ON", True), (" ON ", True)])
def test_only_exactly_on_enables_it(raw, want):
    env = {} if raw is None else {RUN.PREV_WINDOW_READ_RETRY_ENV: raw}
    assert RUN.prev_window_read_retry(env) is want


# ------------------------------------------------------ OFF is unchanged

def test_off_one_failed_positions_read_still_refuses(overlap):  # noqa: F811
    ex, t = O._Ex([M1]), T([O.row(M1)], pos_fail=1)
    s = session(ex, t)
    g = s.gates()
    assert g["reason"] == "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED"
    assert t.reads == 1 and s.slept == []
    sat_out(s, ex, "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED")
    #: and the refusal carries exactly the fields it always did
    fresh = session(O._Ex([M1]), T([O.row(M1)], pos_fail=1))
    assert fresh._verify_unsettled(M1) == {
        "reason": "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED",
        "error": "HTTPError"}


def test_off_a_failed_settlement_read_still_refuses(overlap):  # noqa: F811
    RUN.CLOSE_VERIFIED[M1] = {"at": 1000.0, "up": "0.31", "down": "0.31"}
    ex, t = O._Ex([M1]), T([], set_fail=1)
    s = session(ex, t)
    assert s.gates()["reason"] == "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED"
    assert t.set_reads == 1
    sat_out(s, ex, "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED")


# ----------------------------------------------------------- ON: retries

def test_on_a_transient_positions_error_is_retried_in_the_same_call(on):
    t = T([O.row(M1)], pos_fail=2)
    s = session(O._Ex([M1]), t)
    assert s.gates()["ok"] is True
    assert t.reads == 3
    assert s.slept == [RUN.PREV_WINDOW_READ_BACKOFF_S,
                       RUN.PREV_WINDOW_READ_BACKOFF_S * 2]


def test_on_the_retry_is_bounded_and_then_refuses(on):
    ex, t = O._Ex([M1]), T([O.row(M1)], pos_fail=99)
    s = session(ex, t)
    assert s.gates()["reason"] == "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED"
    assert t.reads == RUN.PREV_WINDOW_READ_ATTEMPTS
    assert len(s.slept) == RUN.PREV_WINDOW_READ_ATTEMPTS - 1
    assert sum(s.slept) < 1.0
    sat_out(s, ex, "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED")


def test_on_the_refusal_names_the_stage_and_http_status(on):
    s = session(O._Ex([M1]), T([O.row(M1)], pos_fail=99))
    assert s._verify_unsettled(M1) == {
        "reason": "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED",
        "error": "HTTPError", "stage": "positions",
        "attempts": RUN.PREV_WINDOW_READ_ATTEMPTS, "status": 503}


def test_on_a_transient_settlement_error_is_retried(on):
    t = T([], terminal=True, set_fail=1)
    s = session(O._Ex([M1]), t)
    assert s.gates()["ok"] is True
    assert t.set_reads == 2


# ------------------------------- ON: a dead settlement read proves nothing

def test_on_a_dead_settlement_read_without_evidence_still_refuses(on):
    ex, t = O._Ex([M1]), T([], terminal=True, set_fail=99)
    s = session(ex, t)
    g = s.gates()
    assert g["reason"] == "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE"
    assert t.set_reads == RUN.PREV_WINDOW_READ_ATTEMPTS
    sat_out(s, ex, "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE")


def test_on_a_dead_settlement_read_with_close_verified_legs_passes(on):
    RUN.CLOSE_VERIFIED[M1] = {"at": 1000.0, "up": "0.31", "down": "0.31"}
    s = session(O._Ex([M1]), T([], set_fail=99))
    assert s.gates()["ok"] is True
    k, d = s.logs[-1]
    assert k == "L5_BTC5M_PREV_WINDOW_READ"
    assert d == {"market": M1, "stage": "settlement",
                 "attempts": RUN.PREV_WINDOW_READ_ATTEMPTS,
                 "error": "HTTPError", "status": 503,
                 "action": "TREATED_AS_NOT_TERMINAL"}


@pytest.mark.parametrize("rec", [
    {"at": 1000.0, "up": "0.30", "down": "0.31"},          # other legs
    {"at": 1000.0 - RUN.CLOSE_VERIFIED_MAX_AGE_S - 1,
     "up": "0.31", "down": "0.31"},                        # too old
])
def test_on_stale_or_different_close_evidence_does_not_pass(on, rec):
    RUN.CLOSE_VERIFIED[M1] = rec
    ex = O._Ex([M1])
    s = session(ex, T([], set_fail=99))
    assert s.gates()["reason"] == "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE"
    sat_out(s, ex, "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE")


# ------------------------------------ ON: every other refusal is unchanged

@pytest.mark.parametrize("ex,t,reason", [
    (O._Ex([M1], live=[M1]), T([O.row(M1)]),
     "CAMPAIGN_PREVIOUS_WINDOW_HAS_OPEN_ORDERS"),
    (O._Ex([M1]), T([O.row(M1, up="0.3000")]),
     "CAMPAIGN_PREVIOUS_WINDOW_DISAGREES_WITH_VENUE"),
    (O._Ex([M1]), T([{"marketSlug": M1}]),
     "CAMPAIGN_PREVIOUS_WINDOW_VENUE_ROW_UNREADABLE"),
    (O._Ex([M1]), T([]), "CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE"),
])
def test_on_a_readable_but_wrong_answer_is_not_retried(on, ex, t, reason):
    s = session(ex, t)
    assert s.gates()["reason"] == reason
    assert t.reads <= 1 and s.slept == []
    sat_out(s, ex, reason)


def test_on_a_refused_window_is_never_joined_late(on):
    """The venue recovers a moment after the refusal: still sat out."""
    ex, t = O._Ex([M1]), T([O.row(M1)], pos_fail=RUN.PREV_WINDOW_READ_ATTEMPTS)
    s = session(ex, t)
    assert s.gates()["reason"] == "CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED"
    for _ in range(3):                       # reads would now succeed
        assert s.gates()["reason"] == "CAMPAIGN_WINDOW_SAT_OUT"
    assert t.reads == RUN.PREV_WINDOW_READ_ATTEMPTS
