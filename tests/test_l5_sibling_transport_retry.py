"""A sibling feed that cannot be reached is not evidence about a market.

THE CASE (2026-12-15). A BTC5m market held at the $1/share bound was read
under the sibling form while the BTC5m lane was down. The publisher logged
SIBLING_FEED_UNREACHABLE three times, spent all three sibling attempts and
booked the market at the bound for good (UPPER_BOUND_KEPT). The activity
walk already treats a transport fault as no attempt; the sibling path now
does too, bounded on its own by MAX_SIBLING_TRANSPORT_FAILURES.
"""
from __future__ import annotations

import copy
import datetime as dt
import urllib.error
from decimal import Decimal as D

import pytest

from src import l5_live_execution as LX
from src import l5_venue_cost_attestation as VCA

from tests.test_l5_venue_cost_attestation import (
    Feed, _no_retry_spacing, retire, run_until_idle,  # noqa: F401
)
from tests.test_l5_sibling_ledger_attestation import (
    M, URL, WINDOW, lane_doc, venue_fills,
)

UNREACHABLE = "%s:SIBLING:SIBLING_FEED_UNREACHABLE:URLError" % VCA.QTY_REASON
EVIDENCE = "%s:SIBLING:ORDER_SETS_DIFFER:venue_only=1,sibling_only=0" % (
    VCA.QTY_REASON)


@pytest.fixture
def store(tmp_path):
    s = LX.InventoryStore(str(tmp_path / "inv.json"))
    for k in ("realized_unattributed", "realized_attributed",
              "realized_today"):
        s.state[k] = "0"
    retire(s, M, dn="0.10", yes="0", t="2026-11-21T06:26:56+00:00")
    return s


@pytest.fixture
def lane(monkeypatch):
    """The lane's feed. `fail` transport faults are raised first (each an
    instance of `exc`), then the document is served."""
    box = {"doc": lane_doc(), "calls": 0, "fail": 0,
           "exc": lambda: urllib.error.URLError("connection refused")}

    def fake(market, *, fetch=None):
        def f(url):
            box["calls"] += 1
            assert url == URL
            if box["fail"]:
                box["fail"] -= 1
                raise box["exc"]()
            return copy.deepcopy(box["doc"])
        return REAL(market, fetch=f)
    REAL = VCA.sibling_evidence
    monkeypatch.setattr(VCA, "sibling_evidence", fake)
    monkeypatch.setenv("L5_BTC5M_FILLS_URL", URL)
    monkeypatch.setenv(VCA.SIBLING_ENV, VCA.SIBLING_TOKEN)
    return box


def book(store, m=M):
    return store.state[VCA.STATE_KEY]["markets"][m]


def attested(store):
    row = store.state["retired_markets"][M]
    return (book(store)["status"] == "CORRECTED"
            and row["venue_qty_form"] == store.SIBLING_LEDGER_FORM
            and store.realized_today() == D("0.0195"))


def at_bound(store):
    return (store.realized_today() == D("0")
            and not store.state.get("cost_basis_corrections"))


def exhaust_exact_forms(store, monkeypatch):
    """The exact forms refuse VENUE_QTY_NE_LEDGER_QTY three times."""
    monkeypatch.delenv(VCA.SIBLING_ENV)
    run_until_idle(store, Feed([venue_fills()]))
    monkeypatch.setenv(VCA.SIBLING_ENV, VCA.SIBLING_TOKEN)
    assert book(store)["status"] == "UPPER_BOUND_KEPT"
    assert book(store)["last_reason"] == VCA.QTY_REASON


# ------------------------------------------------------- classification

@pytest.mark.parametrize("exc,transport", [
    (urllib.error.URLError("refused"), True),
    (TimeoutError("timed out"), True),
    (ConnectionResetError("reset"), True),
    (OSError("down"), True),
    (ValueError("Expecting value"), False),
    (urllib.error.HTTPError(URL, 503, "unavailable", {}, None), True),
    (urllib.error.HTTPError(URL, 502, "bad gateway", {}, None), True),
    (urllib.error.HTTPError(URL, 429, "slow down", {}, None), True),
    (urllib.error.HTTPError(URL, 404, "not found", {}, None), False),
    (urllib.error.HTTPError(URL, 403, "forbidden", {}, None), False),
    (TypeError("bug"), False),
])
def test_what_is_a_transport_fault(exc, transport):
    def f(_url):
        raise exc
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(VCA.SIBLING_ENV, VCA.SIBLING_TOKEN)
        mp.setenv("L5_BTC5M_FILLS_URL", URL)
        ev = VCA.sibling_evidence(M, fetch=f)
    assert ev["ok"] is False
    assert ev["reason"].startswith("SIBLING_FEED_UNREACHABLE:")
    assert ev["transport"] is transport


def test_a_truncated_body_is_a_transport_fault():
    import json
    try:
        json.loads('{"readable": tr')
    except json.JSONDecodeError as e:
        exc = e
    assert VCA.is_sibling_transport_reason(
        VCA.sibling_unreachable_reason(exc))


@pytest.mark.parametrize("reason,transport", [
    (UNREACHABLE, True),
    ("SIBLING_FEED_UNREACHABLE:TimeoutError", True),
    ("%s:SIBLING:SIBLING_FEED_UNREACHABLE:HTTPError:503" % VCA.QTY_REASON,
     True),
    #: a legacy record has no status code: not provably a transport fault
    ("%s:SIBLING:SIBLING_FEED_UNREACHABLE:HTTPError" % VCA.QTY_REASON,
     False),
    ("%s:SIBLING:SIBLING_FEED_UNREACHABLE:TypeError" % VCA.QTY_REASON,
     False),
    ("%s:SIBLING:SIBLING_FEED_NOT_READABLE" % VCA.QTY_REASON, False),
    (EVIDENCE, False),
    (VCA.QTY_REASON, False),
    ("ORDER_QTY_DIFFERS:SIBLING_FEED_UNREACHABLE:URLError", False),
    (None, False),
])
def test_recorded_reasons(reason, transport):
    assert VCA.is_sibling_transport_reason(reason) is transport


# ------------------------------------------------ no attempt is spent

def test_a_transport_fault_spends_no_attempt_and_is_retried_after_backoff(
        store, lane, monkeypatch):
    monkeypatch.setattr(VCA, "RETRY_S", 600.0)
    lane["fail"] = 1
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == 1
    rec = book(store)
    assert rec.get("sibling_attempts", 0) == 0
    assert rec["sibling_transport_failures"] == 1
    assert rec["status"] == "PENDING"
    assert rec["last_reason"] == UNREACHABLE
    assert at_bound(store)
    #: still a candidate, but not before the back-off
    assert VCA.candidates(store) == []
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=601)
    assert [m for _t, m in VCA.candidates(store, now=later)] == [M]
    rec["t"] = (dt.datetime.now(dt.timezone.utc)
                - dt.timedelta(seconds=601)).isoformat()
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == 2
    assert attested(store)


def test_three_transport_faults_then_a_reachable_feed_attests(store, lane):
    lane["fail"] = 3
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == 4
    assert attested(store)
    row = store.state["retired_markets"][M]
    assert D(row["cost_superseded"]["settlement_pnl"]) == D("0")


def test_http_503_is_retried(store, lane):
    lane["fail"] = 2
    lane["exc"] = lambda: urllib.error.HTTPError(URL, 503, "x", {}, None)
    run_until_idle(store, Feed([venue_fills()]))
    assert attested(store)


def test_http_404_is_evidence_and_goes_final(store, lane):
    lane["fail"] = 99
    lane["exc"] = lambda: urllib.error.HTTPError(URL, 404, "x", {}, None)
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == VCA.MAX_SIBLING_ATTEMPTS
    rec = book(store)
    assert rec["status"] == "UPPER_BOUND_KEPT"
    assert rec["sibling_attempts"] == VCA.MAX_SIBLING_ATTEMPTS
    assert at_bound(store)


# --------------------------------------- evidence still spends attempts

def test_an_evidence_refusal_spends_an_attempt_and_goes_final(store, lane):
    lane["doc"] = lane_doc(WINDOW[:-1])
    before = copy.deepcopy(store.state["retired_markets"][M])
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == VCA.MAX_SIBLING_ATTEMPTS
    rec = book(store)
    assert rec["status"] == "UPPER_BOUND_KEPT"
    assert rec["sibling_attempts"] == VCA.MAX_SIBLING_ATTEMPTS
    assert rec["sibling_attempt_reasons"] == [EVIDENCE] * 3
    assert "sibling_transport_failures" not in rec
    assert store.state["retired_markets"][M] == before
    assert at_bound(store)
    #: and it is never read again
    assert not VCA.sibling_retry(M, rec, settled_t=before["t"])
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == VCA.MAX_SIBLING_ATTEMPTS


def test_transport_faults_between_evidence_refusals_are_not_counted(
        store, lane):
    """fault, refusal, fault, refusal, refusal -> final after three
    refusals, five reads."""
    seq = "TETEE"
    lane["doc"] = lane_doc(WINDOW[:-1])
    feed = Feed([venue_fills()])
    att = VCA.Attestor()
    now = 1_000.0
    for _ in range(200):
        i = lane["calls"]
        lane["fail"] = 1 if i < len(seq) and seq[i] == "T" else 0
        now += VCA.STEP_INTERVAL_S + 1
        if att.step(store, feed, now).get("idle") == "NO_CANDIDATES":
            break
    rec = book(store)
    assert lane["calls"] == 5
    assert rec["status"] == "UPPER_BOUND_KEPT"
    assert rec["sibling_attempts"] == 3
    assert rec["sibling_attempt_reasons"] == [EVIDENCE] * 3
    assert rec["sibling_transport_failures"] == 2
    assert at_bound(store)


# ------------------------------------------------ the transport cap

def test_the_transport_cap_is_honoured(store, lane):
    lane["fail"] = 10_000
    run_until_idle(store, Feed([venue_fills()]), steps=1_000)
    assert lane["calls"] == VCA.MAX_SIBLING_TRANSPORT_FAILURES
    rec = book(store)
    assert rec["status"] == "UPPER_BOUND_KEPT"
    assert rec["sibling_transport_failures"] == \
        VCA.MAX_SIBLING_TRANSPORT_FAILURES
    assert rec.get("sibling_attempts", 0) == 0
    assert at_bound(store)
    #: a later reachable feed does not reopen it
    lane["fail"] = 0
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == VCA.MAX_SIBLING_TRANSPORT_FAILURES
    assert at_bound(store)


def test_one_below_the_cap_is_still_read(store, lane, monkeypatch):
    exhaust_exact_forms(store, monkeypatch)
    book(store)["sibling_transport_failures"] = \
        VCA.MAX_SIBLING_TRANSPORT_FAILURES - 1
    store.save()
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == 1 and attested(store)


# --------------------------- recovery of records exhausted by faults

def test_a_record_exhausted_only_by_transport_faults_is_reopened(
        store, lane, monkeypatch):
    exhaust_exact_forms(store, monkeypatch)
    rec = book(store)
    rec.update(sibling_attempts=3, last_reason=UNREACHABLE,
               sibling_attempt_reasons=[UNREACHABLE] * 3)
    store.save()
    assert VCA.sibling_evidence_attempts(rec) == 0
    assert VCA.sibling_retry(M, rec, settled_t="2026-11-21T06:26:56+00:00")
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == 1
    assert attested(store)


def test_a_reopened_record_gets_three_evidence_reads(store, lane,
                                                     monkeypatch):
    exhaust_exact_forms(store, monkeypatch)
    book(store).update(sibling_attempts=3, last_reason=UNREACHABLE,
                       sibling_attempt_reasons=[UNREACHABLE] * 3)
    store.save()
    lane["doc"] = lane_doc(WINDOW[:-1])
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == VCA.MAX_SIBLING_ATTEMPTS
    rec = book(store)
    assert rec["status"] == "UPPER_BOUND_KEPT"
    assert rec["sibling_attempt_reasons"] == [UNREACHABLE] * 3 + \
        [EVIDENCE] * 3
    assert at_bound(store)


@pytest.mark.parametrize("reasons", [
    [UNREACHABLE, EVIDENCE, UNREACHABLE],
    [EVIDENCE, UNREACHABLE, UNREACHABLE],
    [UNREACHABLE, UNREACHABLE,
     "%s:SIBLING:SIBLING_FEED_UNREACHABLE:HTTPError" % VCA.QTY_REASON],
])
def test_a_record_with_any_evidence_refusal_is_not_reopened(
        store, lane, monkeypatch, reasons):
    exhaust_exact_forms(store, monkeypatch)
    book(store).update(sibling_attempts=3, last_reason=reasons[-1],
                       sibling_attempt_reasons=reasons)
    store.save()
    assert not VCA.sibling_retry(M, book(store),
                                 settled_t="2026-11-21T06:26:56+00:00")
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == 0
    assert at_bound(store)


def test_a_legacy_record_without_per_attempt_reasons_is_not_reopened(
        store, lane, monkeypatch):
    """THE 0240z SHAPE: three sibling attempts, final, and only the LAST
    reason stored. Attempts one and two cannot be proven transport faults
    from durable state, so the record stays closed."""
    exhaust_exact_forms(store, monkeypatch)
    book(store).update(sibling_attempts=3, last_reason=UNREACHABLE)
    store.save()
    assert VCA.sibling_evidence_attempts(book(store)) == 3
    assert not VCA.sibling_retry(M, book(store),
                                 settled_t="2026-11-21T06:26:56+00:00")
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == 0
    assert at_bound(store)


def test_a_history_that_does_not_match_the_counter_proves_nothing(
        store, lane, monkeypatch):
    exhaust_exact_forms(store, monkeypatch)
    book(store).update(sibling_attempts=3, last_reason=UNREACHABLE,
                       sibling_attempt_reasons=[UNREACHABLE] * 2)
    store.save()
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == 0
    assert at_bound(store)


def test_a_legacy_partial_record_keeps_raw_counting(store, lane,
                                                    monkeypatch):
    """Two legacy attempts (no reasons) plus one evidence refusal now is
    three counted attempts: final, and the history stays unprovable."""
    exhaust_exact_forms(store, monkeypatch)
    book(store).update(sibling_attempts=2, last_reason=UNREACHABLE)
    store.save()
    lane["doc"] = lane_doc(WINDOW[:-1])
    run_until_idle(store, Feed([venue_fills()]))
    assert lane["calls"] == 1
    rec = book(store)
    assert rec["status"] == "UPPER_BOUND_KEPT"
    assert rec["sibling_attempts"] == 3
    assert "sibling_attempt_reasons" not in rec


# ---------------------------------------------- owner acceptance list

def test_an_accepted_market_can_still_be_attested(store, lane, monkeypatch):
    """L5_ACCEPT_BOUND_MARKETS only stops a row counting as unresolved; the
    venue's fills may still restate it, through transport faults too."""
    monkeypatch.setenv(store.ACCEPT_BOUND_ENV, M)
    lane["fail"] = 2
    run_until_idle(store, Feed([venue_fills()]))
    assert attested(store)
