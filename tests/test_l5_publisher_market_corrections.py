"""APPROVED PER-MARKET RESULT CORRECTIONS IN THE PUBLISHED MARKET RESULTS.

Incident 2026-12-15 23:15Z. The 19:10Z row is stored at -0.20500 (written
before commissions were booked); the owner's RESULT correction states
-0.21500 and is counted once, in `corrections_booked_usd`. The per-market
map `retired_results_utc_day` still published the bare row, so the BTC5m
lane (own -0.215, tolerance 0.005) refused every campaign window that day
with CAMPAIGN_LEDGER_NOT_RECONCILED.

What is pinned here:
  * the published per-market result = row + the APPLIED correction naming
    that market (= the correction's stated result);
  * NO TOTAL MOVES: the ledger's day and lifetime figures, the record's
    top-level figures, `lifetime_basis` and the snapshot's figures are what
    they were -- the correction is in the snapshot once and nowhere twice;
  * idempotent across a restart and across a repeated reflection;
  * the correction takes the ROW's UTC day; a market retired on an earlier
    day never enters today's map;
  * pending (unapproved upward) and VOIDed corrections are not reflected;
  * with no correction, or the journal off, the record is byte-for-byte the
    old shape.

Synthetic ids only.
"""
from __future__ import annotations

import collections
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_account_journal as AJ
from src import l5_pmus_live_runner as R

from tests.test_l5_publisher_commission_accounting import (  # noqa: F401
    M1840, M1910, W1840, W1910, activity, book, legacy_row, result, store)

#: the store's day test reads the wall clock, so rows are stamped today
TODAY = dt.datetime.now(dt.timezone.utc)
DAY = TODAY.strftime("%Y-%m-%d")
YESTERDAY = (TODAY - dt.timedelta(days=1)).strftime("%Y-%m-%d")
TOL = D("0.005")           # the lane's CAMPAIGN_RECON_TOLERANCE_USD
OWN_1910 = D("-0.215")     # the lane's own settled result for 19:10Z


class _Runner:
    _retired_results_line = R.Runner._retired_results_line
    _lifetime_basis_line = R.Runner._lifetime_basis_line

    def __init__(self, s):
        self.store = s
        self.stats = collections.Counter()


def stamp(s, market, day=DAY, hhmm="00:10"):
    s.state["retired_markets"][market]["t"] = "%sT%s:00+00:00" % (day, hhmm)
    s.save()


def publisher(s, directory, rows=None):
    """A Publisher over `directory` with one built snapshot, as the service
    has after its first tick."""
    pub = AJ.Publisher(str(directory))
    if rows is not None:
        pub.journal.ingest(rows, now=TODAY)
        pub.journal.note_pass(complete=True, started_at=TODAY, ended="eof",
                              pages=1)
    life = s.realized_today()
    pub.rebuild(
        mono=1000.0, now=TODAY, state=s.state, lifetime_booked=life,
        utc_day=DAY, utc_day_realized=s.realized_current_utc_day(),
        ceiling="85", daily_halt="50", portfolio_drawdown={"state": "OFF"},
        equity_baseline={"state": "OFF"}, closing_cash="99.785",
        cash_age_s=5.0, order_holds="0", venue_positions={},
        ledger_unresolved=0)
    return pub


@pytest.fixture()
def on(monkeypatch):
    monkeypatch.setenv(AJ.MODE_ENV, AJ.MODE_PUBLISH)
    monkeypatch.delenv(AJ.APPROVED_ENV, raising=False)


@pytest.fixture()
def incident(store, tmp_path, on):
    """19:10Z stored fee-exclusive at -0.20500, 18:40Z beside it, and the
    owner's RESULT correction for 19:10Z booked."""
    book(store, M1840, W1840, "0")
    r1840 = store.state["retired_markets"][M1840]["settlement_pnl"]
    book(store, M1910, W1910, "0")
    legacy_row(store, M1910, "-0.20500")
    for k in ("realized_attributed", "realized_today"):
        store.state[k] = str(D("-0.20500") + D(str(r1840)))
    stamp(store, M1910, hhmm="19:15")
    stamp(store, M1840, hhmm="18:45")
    rn = _Runner(store)
    rn._account_journal = publisher(
        store, tmp_path / "j", activity(M1910, W1910) + activity(M1840, W1840))
    rn._account_journal.journal.append_correction(
        result(M1910, "-0.21500", cid="synthetic-1910z-taker-commission"))
    rn._account_journal.rebuild(
        mono=2000.0, now=TODAY, state=store.state,
        lifetime_booked=store.realized_today(), utc_day=DAY,
        utc_day_realized=store.realized_current_utc_day(), ceiling="85",
        daily_halt="50", portfolio_drawdown={"state": "OFF"},
        equity_baseline={"state": "OFF"}, closing_cash="99.785",
        cash_age_s=5.0, order_holds="0", venue_positions={},
        ledger_unresolved=0)
    return rn


# ------------------------------------------------------------ the incident

def test_before_the_fix_the_map_was_the_bare_row(incident):
    """What the lane compared against on 2026-12-15: -0.205 vs own -0.215."""
    bare = incident.store.retired_results_current_utc_day()
    assert D(bare[M1910]) == D("-0.205")
    assert abs(D(bare[M1910]) - OWN_1910) > TOL


def test_the_published_market_result_reflects_the_applied_correction(
        incident):
    line = incident._retired_results_line(DAY)
    assert line["utc_day"] == DAY
    assert D(line["results"][M1910]) == D("-0.215")
    #: the lane's campaign check: |account - own| <= 0.005
    assert abs(D(line["results"][M1910]) - OWN_1910) <= TOL
    assert line["corrections_reflected"] == {M1910: {
        "id": "synthetic-1910z-taker-commission",
        "row_usd": "-0.20500", "correction_usd": "-0.01000"}}


def test_no_total_moves_and_the_correction_is_counted_once(incident):
    s = incident.store
    r1840 = D(str(s.state["retired_markets"][M1840]["settlement_pnl"]))
    rows = D("-0.205") + r1840
    before = (s.realized_today(), s.realized_current_utc_day(),
              dict(s.retired_results_current_utc_day()), s.lifetime_basis())
    line = incident._retired_results_line(DAY)
    after = (s.realized_today(), s.realized_current_utc_day(),
             dict(s.retired_results_current_utc_day()), s.lifetime_basis())
    assert before == after                      # the ledger is only read
    #: the stored row is never rewritten
    assert s.state["retired_markets"][M1910]["settlement_pnl"] == "-0.20500"
    #: the ledger's own figures: rows only, as before
    assert s.realized_current_utc_day() == rows
    assert s.realized_today() == rows
    #: lifetime basis: bare rows, still reconciled against the bare figure
    lb = incident._lifetime_basis_line()
    assert D(lb["results_since_rebase"][M1910]) == D("-0.205")
    assert lb["reconciled"] is True
    assert D(lb["lifetime_realized_usd"]) == rows
    #: the snapshot: rows + the correction, once
    t = incident._account_journal.last["trading"]
    assert D(t["ledger_booked_lifetime_usd"]) == rows
    assert D(t["corrections_booked_usd"]) == D("-0.01")
    assert D(t["realized_trading_pnl_usd"]) == rows - D("0.01")
    assert D(t["utc_day_realized_usd"]) == rows - D("0.01")
    #: and the per-market map now adds up to exactly that corrected day
    #: figure: rows + corrections, each market once
    assert sum(D(v) for v in line["results"].values()) \
        == D(t["utc_day_realized_usd"])
    assert sum(D(c["row_usd"]) for c in
               line["corrections_reflected"].values()) + r1840 == rows


def test_unrelated_markets_are_published_exactly_as_stored(incident):
    bare = incident.store.retired_results_current_utc_day()
    line = incident._retired_results_line(DAY)
    assert set(line["results"]) == set(bare)
    assert line["results"][M1840] == bare[M1840]          # the same string
    assert M1840 not in line["corrections_reflected"]


def test_reflecting_twice_and_after_a_restart_gives_the_same_figure(
        incident, tmp_path):
    first = incident._retired_results_line(DAY)
    assert incident._retired_results_line(DAY) == first
    #: restart: a new process opens the same durable journal and ledger
    s2 = type(incident.store)(incident.store.path)
    rn2 = _Runner(s2)
    #: before the first snapshot of the new process: the bare row (a reader
    #: comparing it refuses -- fail closed, never a guessed figure)
    assert "corrections_reflected" not in rn2._retired_results_line(DAY)
    rn2._account_journal = publisher(s2, tmp_path / "j")
    again = rn2._retired_results_line(DAY)
    assert again == first
    assert D(rn2._account_journal.last["trading"]
             ["corrections_booked_usd"]) == D("-0.01")


def test_a_correction_cannot_be_booked_twice_by_id(incident):
    j = incident._account_journal.journal
    with pytest.raises(ValueError, match="CORRECTION_ID_REPEATED"):
        j.append_correction(
            result(M1910, "-0.21500", cid="synthetic-1910z-taker-commission"))
    assert D(incident._retired_results_line(DAY)["results"][M1910]) \
        == D("-0.215")


def test_an_applied_entry_listed_twice_is_reflected_once():
    """The pure rule: the published figure is the stated result, so a list
    that names the market twice cannot lower it twice."""
    a = {"id": "synthetic-a", "market": M1910, "usd": D("-0.01"),
         "result_usd": D("-0.215"), "booked_usd": D("-0.205")}
    res, shown = AJ.published_market_results(
        {M1910: "-0.20500", M1840: "0.04500"}, {"applied": [a, dict(a)]})
    assert res == {M1910: "-0.215", M1840: "0.04500"}
    assert shown[M1910]["correction_usd"] == "-0.01000"
    #: and feeding the output back in is a fixed point
    res2, _ = AJ.published_market_results(res, {"applied": [a]})
    assert res2 == res


def test_a_row_the_ledger_restated_itself_is_not_lowered_again(
        incident, tmp_path):
    """The ledger later restates the row to -0.215 on its own: the
    correction's delta becomes 0 and the market still reads -0.215."""
    s = incident.store
    r1840 = D(str(s.state["retired_markets"][M1840]["settlement_pnl"]))
    s.state["retired_markets"][M1910]["settlement_pnl"] = "-0.21500"
    for k in ("realized_attributed", "realized_today"):
        s.state[k] = str(D("-0.21500") + r1840)
    s.save()
    #: even before the journal rebuilds (stale delta -0.01 in memory)
    assert D(incident._retired_results_line(DAY)["results"][M1910]) \
        == D("-0.215")
    incident._account_journal = publisher(s, tmp_path / "j")
    line = incident._retired_results_line(DAY)
    assert D(line["results"][M1910]) == D("-0.215")
    assert D(incident._account_journal.last["trading"]
             ["corrections_booked_usd"]) == 0
    assert D(incident._account_journal.last["trading"]
             ["realized_trading_pnl_usd"]) == D("-0.215") + r1840


# ---------------------------------------------------------- day attribution

def test_a_market_retired_on_an_earlier_day_never_enters_todays_map(
        incident, tmp_path):
    """The correction takes the ROW's day. 19:10Z retired yesterday: it is
    not in today's map with or without its correction, and today's other
    market is untouched."""
    s = incident.store
    stamp(s, M1910, day=YESTERDAY, hhmm="19:15")
    incident._account_journal = publisher(s, tmp_path / "j")
    ml = incident._account_journal.last_ledger
    assert [(a["market"], a["utc_day"]) for a in ml["applied"]] == [
        (M1910, YESTERDAY)]
    line = incident._retired_results_line(DAY)
    assert M1910 not in line["results"]
    assert line == {"utc_day": DAY,
                    "results": s.retired_results_current_utc_day()}
    #: the snapshot's day figure agrees: the correction is not on today
    t = incident._account_journal.last["trading"]
    assert D(t["utc_day_realized_usd"]) == s.realized_current_utc_day()
    assert D(t["corrections_booked_usd"]) == D("-0.01")   # lifetime: once


# ---------------------------------------- what is NOT reflected, and rollback

def test_a_pending_upward_correction_is_not_reflected(store, tmp_path, on):
    """An unapproved correction that would RAISE the market is not applied
    by the snapshot and is not published either."""
    book(store, M1910, W1910, "0")
    stamp(store, M1910, hhmm="19:15")
    rn = _Runner(store)
    rn._account_journal = publisher(store, tmp_path / "j",
                                    activity(M1910, W1910))
    rn._account_journal.journal.append_correction(
        result(M1910, "0.50000", cid="synthetic-upward"))
    rn._account_journal = publisher(store, tmp_path / "j")
    ml = rn._account_journal.last_ledger
    assert ml["applied"] == [] and len(ml["corrections_pending"]) == 1
    assert rn._retired_results_line(DAY) == {
        "utc_day": DAY, "results": store.retired_results_current_utc_day()}


def test_a_voided_correction_is_withdrawn_from_the_map(incident, tmp_path):
    j = incident._account_journal.journal
    j.append_correction({
        "id": "synthetic-void", "kind": AJ.VOID,
        "voids": "synthetic-1910z-taker-commission", "who": "owner",
        "why": "test", "when_utc": "2026-12-15T21:00:00Z",
        "evidence": ["test"]})
    incident._account_journal = publisher(incident.store, tmp_path / "j")
    assert incident._account_journal.last_ledger["applied"] == []
    line = incident._retired_results_line(DAY)
    assert D(line["results"][M1910]) == D("-0.205")
    assert "corrections_reflected" not in line


def test_journal_off_or_no_correction_is_the_old_record_exactly(
        incident, monkeypatch, store):
    bare = {"utc_day": DAY,
            "results": incident.store.retired_results_current_utc_day()}
    monkeypatch.delenv(AJ.MODE_ENV, raising=False)
    assert incident._retired_results_line(DAY) == bare      # journal OFF
    monkeypatch.setenv(AJ.MODE_ENV, AJ.MODE_PUBLISH)
    incident._account_journal.last_ledger = {"applied": []}
    assert incident._retired_results_line(DAY) == bare      # no correction
    incident._account_journal = None
    assert incident._retired_results_line(DAY) == bare      # nothing built
    assert incident._retired_results_line(None) is None


def test_an_unreadable_applied_list_publishes_the_bare_rows(incident):
    """Never raises, never guesses: the bare row goes out and a reader
    comparing it refuses."""
    incident._account_journal.last_ledger = {"applied": [
        "x", {"market": M1910}, {"market": M1910, "result_usd": "-0.215"},
        {"market": M1910, "result_usd": D("NaN")}]}
    assert incident._retired_results_line(DAY) == {
        "utc_day": DAY,
        "results": incident.store.retired_results_current_utc_day()}


# -------------------------------------------- how the lane's readers use it

def test_the_lanes_two_readers_of_the_map(incident):
    """The BTC5m lane reads this map in exactly two places
    (`campaign_reconciliation`, `_own_not_in_account_ledger`); the lifetime
    reader (`_own_not_in_lifetime`) reads `lifetime_basis`, which is
    unchanged. Restated here because the lane is not on this branch.

      campaign check   |b - o| <= 0.005            now passes (b == o)
      day addition     min(0, o - b) per market    now 0 for 19:10Z
      lifetime add     min(0, o - b_basis)         still -0.01 (bare row)

    So the lane adds the correction to NEITHER map-derived figure a second
    time. NOTE the day addition: it was -0.01 against the bare row and is 0
    against the corrected one, while the record's top-level
    `utc_day_realized_usd` remains the sum of the bare rows -- pinned here
    so the difference is explicit and not discovered later."""
    s = incident.store
    line = incident._retired_results_line(DAY)
    b_bare = D(s.retired_results_current_utc_day()[M1910])
    b_pub = D(line["results"][M1910])
    assert abs(b_pub - OWN_1910) <= TOL
    assert min(D(0), OWN_1910 - b_bare) == D("-0.01")     # before
    assert min(D(0), OWN_1910 - b_pub) == 0               # now
    b_life = D(incident._lifetime_basis_line()
               ["results_since_rebase"][M1910])
    assert min(D(0), OWN_1910 - b_life) == D("-0.01")     # unchanged
    #: the bare-row figure the record's top level still carries is stated
    #: beside the corrected one
    assert D(line["corrections_reflected"][M1910]["row_usd"]) == b_bare
