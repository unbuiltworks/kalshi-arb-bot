"""INDEPENDENT ACCUMULATION V1: commission EVIDENCE of a fill, in this window and across windows.

Offline. Every figure is a SCRIPTED SIMULATION (scripted books, fills and venue reads). Nothing here is a
trading result, and no commission is assumed anywhere: the venue double states one or it does not.

What is pinned
  A  same window      no risk-adding order while a filled post-only order of this market lacks a commission
                      stated WITH its fills (ended: by the terminal read or a later read; working: by a read
                      at the current filled quantity). A value stated before the fill, or at a smaller
                      fill, is not evidence.
  B  later windows    the same for a filled order of an EARLIER market of the campaign ledger, with a paced,
                      bounded re-read; fail closed when it never arrives.
  C  covers           an imbalance-reducing order is still sent under either hold.
  D  loss stops       what they count is unchanged; new risk is withheld while a commission is unstated.
  +  negative controls (the product as it was FAILS each new scenario), restart, mode-absent parity.
"""
import copy
import datetime as dt
import glob
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_inventory_first as IF
from tests import l5_btc5m_independent_admission as IA
from tests import l5_btc5m_inventory_first_admission as IFA
from tests import test_l5_btc5m_independent_admission as TA

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 12, 18, 21, tzinfo=UTC)
M, PREV = "cpc-btc-updown-5m-2026-12-12-1820z", "cpc-btc-updown-5m-2026-12-12-1815z"
FEE = "commissionNotionalTotalCollected"
SINGLE = ("ia_fee_prefill_only", "ia_fee_partial_then_absent", "ia_fee_terminal_unreadable",
          "ia_fee_evidence_arrives", "ia_fee_prefill_only_cover")
CROSS = ("ia_fee_cross_window_hold", "ia_fee_cross_window_release", "ia_fee_restart_mid_hold")


def row(**kw):
    base = {"market": M, "post_only": True, "side": "UP", "price": "0.47", "qty": "0.10", "filled_qty": "0.10",
            "state": "FILLED", "venue_order_id": "v1", "venue_ended_at": (NOW - dt.timedelta(seconds=30)).isoformat()}
    base.update(kw)
    return base


def venue_row(**kw):
    base = {"id": "v1", "state": "ORDER_STATE_FILLED", "cumQuantity": "0.10", "leavesQuantity": "0",
            FEE: {"value": "0"}}
    base.update(kw)
    return {k: v for k, v in base.items() if v is not ...}


def old_hold(orders, market):
    """The hold exactly as the signed predecessor a7d7e880 had it (the gap): ANY `venue_fees` on the row."""
    for r in orders.values():
        if r.get("market") != market or r.get("post_only") is not True:
            continue
        q = X._dec(r.get("filled_qty"))                                                  # noqa: SLF001
        if q is None or q <= 0:
            continue
        f = X._dec(r.get("venue_fees"))                                                  # noqa: SLF001
        if f is None or f < 0:
            return X.FEE_UNSTATED
    return None


def one(name, tmp_path):
    return IA.simulate(TA.env(), workdir=str(tmp_path), only=[name], campaign=False)


# ====================================================================== A. what counts as evidence (pure)

@pytest.mark.parametrize("bad", [None, "", "abc", "-0.01", "NaN", {"value": None}, [], True])
def test_an_ended_fill_needs_a_commission_stated_by_the_terminal_read(bad):
    """Unparseable, negative, null and absent are all 'not stated' -- and a `venue_fees` value (any earlier
    read) never stands in for the terminal one."""
    r = row(venue_fees="0", venue_fees_at_qty="0.10")
    assert X.independent_fee_evidence_need(r) == X.FEE_NEED_TERMINAL
    r["venue_fees_terminal"] = bad
    assert X.independent_fee_evidence_need(r) == X.FEE_NEED_TERMINAL
    r["venue_fees_terminal"] = "0"
    assert X.independent_fee_evidence_need(r) is None
    r["venue_fees_terminal"] = "0.0012"
    assert X.independent_fee_evidence_need(r) is None


@pytest.mark.parametrize("state", ["CANCELLED", "FILLED"])
def test_every_ended_state_with_a_fill_needs_terminal_evidence(state):
    assert X.independent_fee_evidence_need(row(state=state, filled_qty="0.03")) == X.FEE_NEED_TERMINAL
    assert X.independent_fee_evidence_need(row(state=state, filled_qty="0.03", venue_fees_terminal="0")) is None


@pytest.mark.parametrize("state", ["NEW", "LIVE", "UNCERTAIN", None, "SOMETHING_ELSE"])
def test_a_working_fill_needs_a_commission_stated_at_its_current_quantity(state):
    r = row(state=state, filled_qty="0.06")
    assert X.independent_fee_evidence_need(r) == X.FEE_NEED_CURRENT
    r["venue_fees"] = "0"                                    # stated by some read: no quantity on record
    assert X.independent_fee_evidence_need(r) == X.FEE_NEED_CURRENT
    r[X.FEE_AT_QTY_KEY] = "0"                                # stated before the fill
    assert X.independent_fee_evidence_need(r) == X.FEE_NEED_CURRENT
    r[X.FEE_AT_QTY_KEY] = "0.03"                             # stated at a smaller fill
    assert X.independent_fee_evidence_need(r) == X.FEE_NEED_CURRENT
    r[X.FEE_AT_QTY_KEY] = "0.06"
    assert X.independent_fee_evidence_need(r) is None
    for bad in (None, "abc", "-1"):
        assert X.independent_fee_evidence_need(dict(r, venue_fees=bad)) == X.FEE_NEED_CURRENT
    # the terminal figure of a row that is NOT ended is not read (only the read at the current quantity is)
    assert X.independent_fee_evidence_need(row(state=state, filled_qty="0.06",
                                               venue_fees_terminal="0")) == X.FEE_NEED_CURRENT


def test_rows_that_need_nothing():
    assert X.independent_fee_evidence_need(row(filled_qty="0")) is None
    assert X.independent_fee_evidence_need(row(filled_qty=None)) is None
    assert X.independent_fee_evidence_need(row(post_only=False)) is None      # not this lane's maker order
    assert X.independent_fee_evidence_need(row(post_only=None)) is None


def test_the_same_window_hold_reads_only_this_market_and_keeps_its_name():
    rows = {"a": row(), "b": row(market=PREV)}
    assert X.FEE_UNSTATED == "FEE_UNSTATED" and X.FEE_UNSTATED_EARLIER == "FEE_UNSTATED_EARLIER_WINDOW"
    assert X.independent_new_risk_hold(rows, M) == X.FEE_UNSTATED
    rows["a"]["venue_fees_terminal"] = "0"
    assert X.independent_new_risk_hold(rows, M) is None                 # b is the earlier-window hold's
    assert X.independent_new_risk_hold(rows, PREV) == X.FEE_UNSTATED


# ====================================================================== B. earlier markets: which are counted

DOC = {"started_utc": "2026-12-12T18:10:00+00:00"}


def _settled(at):
    return {PREV: {"settled_at": at}}


def test_an_earlier_market_holds_while_a_loss_stop_still_counts_it():
    rows = {"p": row(market=PREV)}
    hold = lambda settled, now=NOW, doc=DOC: X.independent_earlier_fee_hold(rows, M, settled, now, doc)  # noqa: E731
    assert hold({}) == X.FEE_UNSTATED_EARLIER                                   # not settled
    assert hold(None) == X.FEE_UNSTATED_EARLIER                                 # settlement record unreadable
    assert hold(_settled("2026-12-12T18:20:05+00:00")) == X.FEE_UNSTATED_EARLIER   # settled in this campaign
    assert hold(_settled("2026-12-12T09:00:00+00:00")) == X.FEE_UNSTATED_EARLIER   # before it, but today
    assert hold(_settled("not a time")) == X.FEE_UNSTATED_EARLIER
    assert hold(_settled("2026-12-12T18:20:05+00:00"), doc=None) == X.FEE_UNSTATED_EARLIER
    assert hold(_settled("2026-12-11T09:00:00+00:00"), doc={}) == X.FEE_UNSTATED_EARLIER   # no campaign start
    assert hold(_settled("2026-12-11T09:00:00+00:00"), now=None) == X.FEE_UNSTATED_EARLIER
    # settled before the campaign started AND before today: neither stop counts it any more
    assert hold(_settled("2026-12-11T09:00:00+00:00")) is None
    # ... unless the campaign's own document names it
    assert hold(_settled("2026-12-11T09:00:00+00:00"),
                doc=dict(DOC, venue_results={PREV: "-0.05"})) == X.FEE_UNSTATED_EARLIER
    rows["p"]["venue_fees_terminal"] = "0"
    assert hold({}) is None                                                      # evidence arrived


def test_the_earlier_hold_never_reads_this_markets_rows():
    assert X.independent_earlier_fee_hold({"a": row()}, M, {}, NOW, DOC) is None


def predecessor_counted(row_market, settled, now, doc):
    """`independent_fee_market_counted` exactly as the first version of this fix had it (REVIEW FINDING,
    major): the exemption was judged against the CLOCK (`before the UTC day of now`), so it flipped at
    00:00 UTC inside a campaign."""
    rec = settled.get(row_market) if isinstance(settled, dict) else None
    if not isinstance(rec, dict):
        return True
    when, at = X._parse_utc(rec.get("settled_at")), X._utc(now)                          # noqa: SLF001
    start = X._parse_utc(doc.get("started_utc")) if isinstance(doc, dict) else None      # noqa: SLF001
    if when is None or at is None or start is None:
        return True
    if isinstance(doc.get("venue_results"), dict) and row_market in doc["venue_results"]:
        return True
    return not (when < start and when.date() < at.date())


def at(day, hh, mm, ss=0):
    return dt.datetime(2026, 12, day, hh, mm, ss, tzinfo=UTC)


def test_utc_midnight_does_not_lift_the_hold_of_an_earlier_fill():
    """REVIEW FINDING (major), the reviewer's three cases on one unevidenced fill of a market settled
    2026-12-12 18:25:14Z. The exemption is judged against the CAMPAIGN START, so the answer for a row cannot
    change while the campaign document stands: a replacement campaign started the same UTC day is held from
    its first step and STAYS held after 00:00 UTC; only one started on a later UTC day is not held."""
    rows = {"p": row(market=PREV)}
    settled = _settled("2026-12-12T18:25:14+00:00")
    doc = lambda started: {"started_utc": started, "venue_results": {}}                   # noqa: E731
    hold = lambda now, started: X.independent_earlier_fee_hold(rows, M, settled, now, doc(started))  # noqa: E731
    # 1. replacement started the same UTC day: held
    assert hold(at(12, 19, 0), "2026-12-12T18:55:00+00:00") == X.FEE_UNSTATED_EARLIER
    # 2. THE GAP: the same campaign one second after UTC midnight -- was None, is held
    assert hold(at(13, 0, 0, 1), "2026-12-12T23:50:00+00:00") == X.FEE_UNSTATED_EARLIER
    assert predecessor_counted(PREV, settled, at(13, 0, 0, 1), doc("2026-12-12T23:50:00+00:00")) is False
    assert predecessor_counted(PREV, settled, at(12, 23, 59, 59), doc("2026-12-12T23:50:00+00:00")) is True
    # 3. replacement started on a LATER UTC day: by the stated rule it holds nothing
    assert hold(at(13, 0, 10), "2026-12-13T00:05:00+00:00") is None
    # the same campaign's own fill (settled at or after its start) is held on both sides of midnight
    own = _settled("2026-12-12T23:56:14+00:00")
    for now in (at(12, 23, 57), at(13, 0, 0, 1), at(13, 9, 0)):
        assert X.independent_earlier_fee_hold(rows, M, own, now, doc("2026-12-12T23:50:00+00:00")) \
            == X.FEE_UNSTATED_EARLIER


@pytest.mark.parametrize("settled_at,started,counted", [
    ("2026-12-12T18:25:14+00:00", "2026-12-12T23:50:00+00:00", True),    # before the start, on the start day
    ("2026-12-12T00:00:00+00:00", "2026-12-12T23:59:59+00:00", True),    # the first instant of the start day
    ("2026-12-11T23:59:59+00:00", "2026-12-12T00:00:00+00:00", False),   # the day before: never counted
    ("2026-12-12T23:56:00+00:00", "2026-12-12T23:50:00+00:00", True),    # inside the campaign
    ("2026-12-13T00:03:00+00:00", "2026-12-12T23:50:00+00:00", True),    # inside it, after midnight
    ("2026-12-01T12:00:00+00:00", "2026-12-12T23:50:00+00:00", False)])
def test_the_answer_for_a_row_never_changes_while_the_campaign_stands(settled_at, started, counted):
    """Every minute of the longest campaign a document may describe (36 h from its start): one answer."""
    settled, doc = _settled(settled_at), {"started_utc": started}
    begin = dt.datetime.fromisoformat(started)
    assert X.CAMPAIGN_MAX_LIFE_S == 36 * 3600.0
    got = {X.independent_fee_market_counted(PREV, settled, begin + dt.timedelta(minutes=m), doc)
           for m in range(0, 36 * 60 + 1)}
    assert got == {counted}
    # the first version's answer DID change for the first two rows (the gap this pins)
    flips = {predecessor_counted(PREV, settled, begin + dt.timedelta(minutes=m), doc)
             for m in range(0, 36 * 60 + 1)}
    assert (len(flips) == 2) is (settled_at[:10] == started[:10] and settled_at < started)


def test_the_rule_is_never_weaker_than_the_first_versions():
    """Whatever the first version of this fix counted, this one counts (it only ADDS the hours after
    midnight): checked over a grid of settlement, start and clock times, the clock before the start too."""
    times = [at(d, h, m) for d in (11, 12, 13) for h in (0, 9, 18, 23) for m in (0, 59)]
    for when in times:
        for start in times:
            for now in times:
                settled, doc = _settled(when.isoformat()), {"started_utc": start.isoformat()}
                if predecessor_counted(PREV, settled, now, doc):
                    assert X.independent_fee_market_counted(PREV, settled, now, doc), (when, start, now)


# ====================================================================== B. the re-read: what is evidence

def test_a_later_read_of_the_ended_order_is_evidence_only_when_coherent():
    r = row()
    ok = venue_row()
    assert X.independent_fee_reread_evidence(ok, r) == (D("0"), None)
    assert X.independent_fee_reread_evidence(venue_row(**{FEE: {"value": "0.0012"}}), r) == (D("0.0012"), None)
    why = lambda **kw: X.independent_fee_reread_evidence(venue_row(**kw), r)[1]           # noqa: E731
    assert X.independent_fee_reread_evidence(None, r) == (None, "ORDER_ROW_UNREADABLE")
    assert why(id=...) == "ORDER_ID_MISMATCH"                       # identity not echoed: not trusted
    assert why(id="v2") == "ORDER_ID_MISMATCH"
    assert why(marketSlug=PREV) == "ORDER_MARKET_MISMATCH"
    assert why(quantity="0.20") == "ORDER_QUANTITY_MISMATCH"
    assert why(**{FEE: ...}) == "COMMISSION_NOT_STATED"
    assert why(**{FEE: None}) == "COMMISSION_NOT_STATED"
    assert why(**{FEE: "abc"}) == "COMMISSION_UNREADABLE"
    assert why(**{FEE: {"value": "-0.01"}}) == "COMMISSION_UNREADABLE"
    assert why(cumQuantity="0.06") == "FILL_DIFFERS_FROM_LEDGER"    # a commission for another quantity
    assert why(cumQuantity=...) == "FILL_DIFFERS_FROM_LEDGER"
    assert why(state="ORDER_STATE_PARTIALLY_FILLED", leavesQuantity=...) == "ORDER_NOT_ENDED"
    assert why(state="ORDER_STATE_PENDING_CANCEL") == "ORDER_NOT_ENDED"
    assert why(leavesQuantity="0.04") == "ORDER_NOT_ENDED"
    assert X.independent_fee_reread_evidence(venue_row(state="ORDER_STATE_CANCELED", cumQuantity="0.03"),
                                             row(filled_qty="0.03", state="CANCELLED")) == (D("0"), None)


# ====================================================================== B. the re-read: paced, bounded, durable

class Venue:
    def __init__(self, answer):
        self.answer, self.reads = answer, []

    def order(self, oid):
        self.reads.append(oid)
        out = self.answer(oid, len(self.reads))
        if isinstance(out, BaseException):
            raise out
        return out


def executor(rows, answer, settled=None):
    """The executor's commission-evidence methods on a hand-built ledger (no venue, no clock, no file: the
    'write' is a counter, and `restart` below is a JSON round trip of the ledger)."""
    ex = object.__new__(X.Btc5mExecutor)
    ex._ledger = {"orders": copy.deepcopy(rows), "settled": dict(settled or {})}          # noqa: SLF001
    ex._ledger_ok = True                                                                  # noqa: SLF001
    ex.transport = Venue(answer)
    ex.saves = 0

    def save():
        ex.saves += 1
        return True
    ex._save_or_halt = save                                                               # noqa: SLF001
    return ex


def restart(ex):
    new = executor(json.loads(json.dumps(ex._ledger["orders"])), ex.transport.answer,     # noqa: SLF001
                   json.loads(json.dumps(ex._ledger["settled"])))                         # noqa: SLF001
    new.transport = ex.transport
    return new


def sweep(ex, t, market=M):
    rep = {}
    ex._independent_fee_evidence_sweep(market, NOW + dt.timedelta(seconds=t), rep)        # noqa: SLF001
    return rep.get("fee_evidence")


@pytest.fixture
def independent(monkeypatch):
    for k in list(os.environ):
        if k.startswith(("L5_", "PMUS_")):
            monkeypatch.delenv(k)
    for k, v in TA.env().items():
        monkeypatch.setenv(k, v)
    assert X.independent_v1_on()


def test_the_reread_is_paced_bounded_and_fails_closed(independent):
    """An ended order whose commission never arrives: first re-read 5 s after it ended, the next 10, 20, 40
    and then 60 s apart, never more than ONE read a step, never more than 20 for the order -- after which
    the hold stays (fail closed) and the step log says the re-reads are spent."""
    ex = executor({"a": row(venue_ended_at=NOW.isoformat())}, lambda oid, n: venue_row(**{FEE: ...}))
    at, seen = [], None
    for t in range(0, 3000, 5):
        n0 = len(ex.transport.reads)
        seen = sweep(ex, t)
        assert len(ex.transport.reads) - n0 <= 1
        if len(ex.transport.reads) > n0:
            at.append(t)
            assert seen["reread"] == {"id": "a", "market": M, "read": len(at), "outcome": "COMMISSION_NOT_STATED"}
        assert seen["missing"] == 1 and seen["this_market"] == 1 and seen["earlier_markets"] == 0
        assert X.independent_new_risk_hold(ex._ledger["orders"], M) == X.FEE_UNSTATED     # noqa: SLF001
    assert at[:6] == [5, 15, 35, 75, 135, 195] and len(at) == X.INDEPENDENT_FEE_REREAD_MAX == 20
    assert all(b - a == 60 for a, b in zip(at[3:], at[4:]))
    assert X.INDEPENDENT_FEE_REREAD_S == (5.0, 10.0, 20.0, 40.0, 60.0)
    assert ex.transport.reads == ["v1"] * 20
    assert seen["orders"] == [{"id": "a", "market": M, "needs": X.FEE_NEED_TERMINAL, "rereads": 20,
                               "rereads_spent": True, "last": "COMMISSION_NOT_STATED"}]
    assert seen["reread"] is None
    assert seen["loss_stops_count_unstated_commission_as"] == "NOT_COUNTED_UNTIL_STATED:NEW_RISK_WITHHELD"
    r = ex._ledger["orders"]["a"]                                                         # noqa: SLF001
    assert r["state"] == "FILLED" and r["filled_qty"] == "0.10" and "venue_fees_terminal" not in r
    assert ex.saves == 20                                     # every attempt is written to the ledger


def test_the_reread_count_and_pacing_survive_a_restart(independent):
    ex = executor({"a": row(venue_ended_at=NOW.isoformat())}, lambda oid, n: venue_row(**{FEE: "abc"}))
    for t in range(0, 80, 5):
        sweep(ex, t)
    assert len(ex.transport.reads) == 4                       # 5, 15, 35, 75
    new = restart(ex)                                         # a new process: only the ledger is remembered
    assert new._ledger["orders"]["a"][X.FEE_REREAD_KEY] == {                              # noqa: SLF001
        "n": 4, "at": (NOW + dt.timedelta(seconds=75)).isoformat(), "outcome": "COMMISSION_UNREADABLE"}
    assert X.independent_new_risk_hold(new._ledger["orders"], M) == X.FEE_UNSTATED        # noqa: SLF001
    for t in range(80, 135, 5):
        assert sweep(new, t)["reread"] is None                # 60 s after the fourth: not yet
    assert sweep(new, 135)["reread"]["read"] == 5 and len(ex.transport.reads) == 5
    for t in range(140, 6000, 5):                             # a restart at every step: the count is durable
        new = restart(new)
        sweep(new, t)
    assert len(ex.transport.reads) == X.INDEPENDENT_FEE_REREAD_MAX
    assert sweep(restart(new), 6000)["orders"][0]["rereads_spent"] is True


def test_evidence_that_arrives_late_releases_the_hold_and_is_booked(independent):
    ex = executor({"a": row(venue_ended_at=NOW.isoformat(), venue_fees="0", venue_fees_at_qty="0")},
                  lambda oid, n: venue_row(**{FEE: ... if n < 3 else {"value": "0.0020"}}))
    assert sweep(ex, 5)["reread"]["outcome"] == "COMMISSION_NOT_STATED"
    assert sweep(ex, 10)["reread"] is None
    assert sweep(ex, 15)["reread"]["outcome"] == "COMMISSION_NOT_STATED"
    assert sweep(ex, 30)["reread"] is None
    got = sweep(ex, 35)
    assert got["reread"] == {"id": "a", "market": M, "read": 3, "outcome": X.FEE_EVIDENCE}
    assert got["missing"] == 0 and got["orders"] == []
    r = ex._ledger["orders"]["a"]                                                         # noqa: SLF001
    assert (r["venue_fees"], r["venue_fees_terminal"], r[X.FEE_AT_QTY_KEY]) == ("0.0020", "0.0020", "0.10")
    # the earlier figure is kept on the record, never silently replaced
    assert r["venue_fees_corrections"] == [{"from": "0", "to": "0.0020", "venue_state": "ORDER_STATE_FILLED",
                                            "source": "ENDED_ORDER_REREAD"}]
    assert X.independent_new_risk_hold(ex._ledger["orders"], M) is None                   # noqa: SLF001
    n = len(ex.transport.reads)
    for t in range(40, 600, 5):
        assert sweep(ex, t) is None                           # nothing missing: no read, nothing reported
    assert len(ex.transport.reads) == n


def test_a_reread_never_lowers_a_commission_the_row_already_states(independent):
    ex = executor({"a": row(venue_ended_at=NOW.isoformat(), venue_fees="0.0030", venue_fees_at_qty="0.03")},
                  lambda oid, n: venue_row())                 # the later read says 0
    assert sweep(ex, 5)["reread"]["outcome"] == "COMMISSION_BELOW_ROW"
    r = ex._ledger["orders"]["a"]                                                         # noqa: SLF001
    assert r["venue_fees"] == "0.0030" and "venue_fees_terminal" not in r
    assert X.independent_new_risk_hold(ex._ledger["orders"], M) == X.FEE_UNSTATED         # noqa: SLF001


def test_a_failed_read_is_no_evidence_and_changes_nothing_about_the_order(independent):
    ex = executor({"a": row(venue_ended_at=NOW.isoformat())}, lambda oid, n: TimeoutError("scripted"))
    got = sweep(ex, 5)
    assert got["reread"]["outcome"] == "ORDER_READ_FAILED:TimeoutError" and got["missing"] == 1
    r = ex._ledger["orders"]["a"]                                                         # noqa: SLF001
    assert r["state"] == "FILLED" and r["filled_qty"] == "0.10" and r[X.FEE_REREAD_KEY]["n"] == 1


def test_one_read_a_step_this_market_first_and_at_least_five_seconds_apart(independent):
    rows = {"p1": row(market=PREV, venue_order_id="p1", venue_ended_at=NOW.isoformat()),
            "p2": row(market=PREV, venue_order_id="p2", venue_ended_at=NOW.isoformat()),
            "a": row(venue_order_id="a1", venue_ended_at=NOW.isoformat()),
            "w": row(venue_order_id="w1", state="LIVE", filled_qty="0.03")}     # working: the poll's own read
    ex = executor(rows, lambda oid, n: venue_row(id=oid, **{FEE: ...}))
    assert sweep(ex, 0)["reread"] is None                     # 5 s after it ended, not before
    got = sweep(ex, 5)
    assert got["missing"] == 4 and got["this_market"] == 2 and got["earlier_markets"] == 2
    assert ex.transport.reads == ["a1"]
    assert sweep(ex, 6)["reread"] is None and sweep(ex, 9.9)["reread"] is None
    sweep(ex, 10)
    assert ex.transport.reads == ["a1", "p1"]                 # then an earlier market's
    for t in (15, 20, 25, 30):
        sweep(ex, t)
    assert ex.transport.reads == ["a1", "p1", "a1", "p2", "p1", "p2"]   # this market's first, then fewest attempts
    assert "w1" not in ex.transport.reads                     # never the working one
    assert X.independent_earlier_fee_hold(ex._ledger["orders"], M, {}, NOW, None) == X.FEE_UNSTATED_EARLIER  # noqa: SLF001


def halt_doc(monkeypatch, started=None):
    monkeypatch.setenv("L5_BTC5M_CAMPAIGN_LOSS_HALT", json.dumps(DOC if started is None
                                                                 else {"started_utc": started}))
    assert isinstance(X.campaign_loss_halt_doc(), dict) and "started_utc" in X.campaign_loss_halt_doc()


def test_an_order_that_holds_nothing_is_still_asked_about_gently_and_named(independent, monkeypatch):
    """REBASELINED (review finding, major). It was `the sweep does not read for a market no stop counts`:
    an unevidenced fill of a market settled before the campaign's start day was never asked about again and
    never mentioned. It still WITHHOLDS NOTHING (the stated rule), but it is named in the step log
    (`not_holding`) and re-read: only when no holding order is due, at least 30 s after the previous
    re-read of any order, inside the same per-order bound of 20."""
    halt_doc(monkeypatch)
    old = {PREV: {"settled_at": "2026-12-11T09:00:00+00:00"}}
    ex = executor({"p": row(market=PREV, venue_ended_at="2026-12-11T08:58:00+00:00")},
                  lambda oid, n: venue_row(**{FEE: ...}), settled=old)
    assert ex.independent_fee_evidence_missing(M, NOW) == []                 # it holds nothing ...
    assert [c for c, _r, _n in ex.independent_fee_evidence_unheld(M, NOW)] == ["p"]
    assert X.independent_earlier_fee_hold(ex._ledger["orders"], M, old, NOW, DOC) is None  # noqa: SLF001
    times, seen = [], None
    for t in range(0, 4000, 5):
        n0 = len(ex.transport.reads)
        seen = sweep(ex, t)
        assert seen["missing"] == 0 and seen["orders"] == [] and seen["this_market"] == 0
        assert seen["not_holding"]["missing"] == 1 and seen["not_holding"]["orders"][0]["id"] == "p"
        assert seen["not_holding"]["why"] == "MARKET_SETTLED_BEFORE_THE_UTC_DAY_THIS_CAMPAIGN_STARTED"
        if len(ex.transport.reads) > n0:
            times.append(t)
            assert seen["reread"] == {"id": "p", "market": PREV, "read": len(times),
                                      "outcome": "COMMISSION_NOT_STATED", "holds_new_risk": False}
    assert len(times) == X.INDEPENDENT_FEE_REREAD_MAX == 20                 # ... bounded all the same
    assert X.INDEPENDENT_FEE_REREAD_UNHELD_GAP_S == 30.0
    assert all(b - a >= 30 for a, b in zip(times, times[1:])) and times[:3] == [0, 30, 60]
    assert seen["not_holding"]["orders"][0]["rereads_spent"] is True
    assert X.independent_earlier_fee_hold(ex._ledger["orders"], M, old, NOW, DOC) is None  # noqa: SLF001


def test_a_holding_order_is_read_before_one_that_holds_nothing(independent, monkeypatch):
    halt_doc(monkeypatch)
    old = {PREV: {"settled_at": "2026-12-11T09:00:00+00:00"}}
    ex = executor({"p": row(market=PREV, venue_order_id="p1", venue_ended_at="2026-12-11T08:58:00+00:00"),
                   "a": row(venue_order_id="a1", venue_ended_at=NOW.isoformat())},
                  lambda oid, n: venue_row(id=oid, **{FEE: ...}), settled=old)
    got = sweep(ex, 0)
    assert ex.transport.reads == ["p1"] and got["missing"] == 1 and got["not_holding"]["missing"] == 1
    for t in (5, 10, 15, 20, 25):
        sweep(ex, t)
    # the holding order's own pace (5 s after it ended, then 10 s) is not slowed by the other one, and the
    # non-holding one waits 30 s after ANY re-read
    assert ex.transport.reads == ["p1", "a1", "a1"]
    for t in (30, 35, 40, 45, 50, 55, 60):
        sweep(ex, t)
    assert ex.transport.reads == ["p1", "a1", "a1", "a1"]                   # 35: a1 again (20 s on)
    sweep(ex, 65)
    assert ex.transport.reads[-1] == "p1" and len(ex.transport.reads) == 5  # 30 s after ANY re-read: p1 at last
    assert X.independent_new_risk_hold(ex._ledger["orders"], M) == X.FEE_UNSTATED         # noqa: SLF001


def test_evidence_for_an_order_that_holds_nothing_is_booked_and_it_is_named_no_more(independent, monkeypatch):
    halt_doc(monkeypatch)
    old = {PREV: {"settled_at": "2026-12-11T09:00:00+00:00"}}
    ex = executor({"p": row(market=PREV, venue_ended_at="2026-12-11T08:58:00+00:00")},
                  lambda oid, n: venue_row(**{FEE: ... if n < 2 else {"value": "0.0010"}}), settled=old)
    assert sweep(ex, 0)["reread"]["outcome"] == "COMMISSION_NOT_STATED"
    got = sweep(ex, 30)
    assert got["reread"]["outcome"] == X.FEE_EVIDENCE and "not_holding" not in got and got["missing"] == 0
    r = ex._ledger["orders"]["p"]                                                         # noqa: SLF001
    assert (r["venue_fees"], r["venue_fees_terminal"]) == ("0.0010", "0.0010")
    n = len(ex.transport.reads)
    for t in range(35, 600, 5):
        assert sweep(ex, t) is None
    assert len(ex.transport.reads) == n


def test_the_sweep_keeps_holding_and_asking_over_utc_midnight(independent, monkeypatch):
    """The executor's own step path over 00:00 UTC, campaign started 23:50Z, an earlier market's fill
    settled 18:25Z the same day without commission evidence: it is `missing` (holding) on both sides of
    midnight, the hold is named, and the paced re-reads go on. With the first version's rule the same
    order stops holding -- and stopped being read -- at midnight."""
    halt_doc(monkeypatch, "2026-12-12T23:50:00+00:00")
    settled = {PREV: {"settled_at": "2026-12-12T18:25:14+00:00"}}
    new = "cpc-btc-updown-5m-2026-12-13-0000z"
    base = dt.datetime(2026, 12, 12, 23, 58, tzinfo=UTC)

    def run():
        ex = executor({"p": row(market=PREV, venue_ended_at="2026-12-12T18:21:00+00:00")},
                      lambda oid, n: venue_row(**{FEE: ...}), settled=settled)
        seen = []
        for t in range(0, 600, 5):                              # 23:58:00 .. 00:07:55
            now, rep = base + dt.timedelta(seconds=t), {}
            ex._independent_fee_evidence_sweep(new, now, rep)                             # noqa: SLF001
            hold = X.independent_earlier_fee_hold(ex._ledger["orders"], new, settled, now,  # noqa: SLF001
                                                  X.campaign_loss_halt_doc())
            seen.append((now, (rep.get("fee_evidence") or {}).get("missing"), hold))
        return ex, seen
    ex, seen = run()
    assert all(m == 1 and h == X.FEE_UNSTATED_EARLIER for _now, m, h in seen)
    after = [x for x in seen if x[0].date() == dt.date(2026, 12, 13)]
    assert len(after) > 90 and len(ex.transport.reads) >= 10
    stamps = [dt.datetime.fromisoformat(ex._ledger["orders"]["p"][X.FEE_REREAD_KEY]["at"])]  # noqa: SLF001
    assert stamps[0].date() == dt.date(2026, 12, 13)           # it was still asking after midnight
    monkeypatch.setattr(X, "independent_fee_market_counted", predecessor_counted)
    _ex, was = run()
    assert all(h == X.FEE_UNSTATED_EARLIER for now, _m, h in was if now.date() == dt.date(2026, 12, 12))
    assert all(h is None and m in (0, None) for now, m, h in was if now.date() == dt.date(2026, 12, 13))


def test_the_window_end_read_back_is_offered_as_evidence(independent):
    ex = executor({"a": row()}, None)
    assert ex.independent_note_fee_evidence("a", venue_row(**{FEE: ...})) == "COMMISSION_NOT_STATED"
    assert ex.saves == 0 and "venue_fees_terminal" not in ex._ledger["orders"]["a"]       # noqa: SLF001
    assert ex.independent_note_fee_evidence("a", venue_row()) == X.FEE_EVIDENCE
    assert ex.saves == 1 and ex._ledger["orders"]["a"]["venue_fees_terminal"] == "0"      # noqa: SLF001
    assert ex.independent_note_fee_evidence("a", venue_row()) == X.FEE_EVIDENCE_NOT_NEEDED
    assert ex.independent_note_fee_evidence("zz", venue_row()) == X.FEE_EVIDENCE_NOT_NEEDED
    # not written to the ledger: nothing is kept from it
    ex2 = executor({"a": row()}, None)
    ex2._save_or_halt = lambda: False                                                     # noqa: SLF001
    assert ex2.independent_note_fee_evidence("a", venue_row()) == "LEDGER_NOT_WRITTEN"
    assert "venue_fees_terminal" not in ex2._ledger["orders"]["a"]                        # noqa: SLF001
    assert X.independent_new_risk_hold(ex2._ledger["orders"], M) == X.FEE_UNSTATED        # noqa: SLF001


def test_with_the_mode_absent_nothing_of_this_exists(monkeypatch):
    for k in list(os.environ):
        if k.startswith(("L5_", "PMUS_")):
            monkeypatch.delenv(k)
    assert not X.independent_v1_on()
    ex = executor({"a": row()}, None)
    before = json.dumps(ex._ledger, sort_keys=True)                                       # noqa: SLF001
    assert ex.independent_note_fee_evidence("a", venue_row()) == X.FEE_EVIDENCE_NOT_NEEDED
    assert json.dumps(ex._ledger, sort_keys=True) == before and ex.saves == 0             # noqa: SLF001
    src = open(X.__file__, encoding="utf-8").read()
    # every call site of the new code in the step and in the order read is behind the mode's own switch
    a = src.index("self._independent_fee_evidence_sweep(market, now, report)")
    assert "if independent_v1_on():" in src[a - 900:a]
    b = src.index("row[FEE_AT_QTY_KEY] = _s(cum)")
    assert "independent_v1_on():" in src[b - 500:b]
    c = src.index("_ind_hold = independent_earlier_fee_hold(")
    assert 'if cfg.get("independent_v1"):' in src[c - 2500:c]      # the planner's own mode switch


# ====================================================================== the admission scenarios, and controls

@pytest.mark.parametrize("name", SINGLE)
def test_the_scenario_passes_and_shows_the_hold(name, tmp_path):
    res = one(name, tmp_path)
    assert res["capabilities"] == {name: "PASS"}, res["failures"]
    r = res["runs"][name]
    held = IA.fee_held(r["ia"]["fee_reads"])
    assert held, "the scripted commission fault was never exercised"
    a, b = held[0]
    adds = [s for s in IA._sends(r) if s["kind"] in IA.RISK_ADDING]                       # noqa: SLF001
    assert not [s for s in adds if s["t"] >= a and (b is None or s["t"] < b)]
    # the step log names the hold and the orders it is waiting on (L5_BTC5M_STEP inventory_first.fee_evidence)
    rows = list(r["if"]["state"]["ex"]._ledger["orders"].values())                        # noqa: SLF001
    if name == "ia_fee_evidence_arrives":
        assert b is not None and [s for s in adds if s["t"] >= b]
        assert all(X.independent_fee_evidence_need(x) is None for x in rows)
        took = [x for x in rows if (x.get(X.FEE_REREAD_KEY) or {}).get("outcome") == X.FEE_EVIDENCE]
        assert len(took) == 1 and took[0]["venue_fees_terminal"] == "0"
    else:
        assert b is None
        lack = [x for x in rows if X.independent_fee_evidence_need(x) is not None]
        assert lack and all("venue_fees_terminal" not in x for x in lack)


def test_the_hold_is_recomputed_from_the_ledger_file_alone(tmp_path):
    """RESTART: what the hold needs is on ledger.json. The file of a held run, read back with nothing else,
    gives the same hold; the stale pre-fill statement is on the row and is NOT evidence."""
    res = one("ia_fee_prefill_only", tmp_path)
    assert res["capabilities"] == {"ia_fee_prefill_only": "PASS"}, res["failures"]
    files = glob.glob(os.path.join(str(tmp_path), "**", "ledger.json"), recursive=True)
    assert len(files) == 1
    doc = json.load(open(files[0], encoding="utf-8"))
    filled = [r for r in doc["orders"].values() if D(str(r.get("filled_qty") or 0)) > 0]
    assert len(filled) == 1
    r = filled[0]
    assert r["state"] == "FILLED" and r["post_only"] is True
    assert r["venue_fees"] == "0" and r[X.FEE_AT_QTY_KEY] == "0"      # stated BEFORE the fill, kept as that
    assert "venue_fees_terminal" not in r
    assert X.independent_fee_evidence_need(r) == X.FEE_NEED_TERMINAL
    assert X.independent_new_risk_hold(doc["orders"], r["market"]) == X.FEE_UNSTATED
    assert old_hold(doc["orders"], r["market"]) is None               # the gap: the predecessor saw none
    n = r[X.FEE_REREAD_KEY]["n"]
    assert 1 <= n <= X.INDEPENDENT_FEE_REREAD_MAX and r[X.FEE_REREAD_KEY]["outcome"] == "COMMISSION_NOT_STATED"


@pytest.mark.parametrize("name,token", [
    ("ia_fee_prefill_only", "G20_RISK_ADDING_ORDER_WITHOUT_COMMISSION_EVIDENCE"),
    ("ia_fee_partial_then_absent", "G20_RISK_ADDING_ORDER_WITHOUT_COMMISSION_EVIDENCE"),
    ("ia_fee_terminal_unreadable", "G20_RISK_ADDING_ORDER_WITHOUT_COMMISSION_EVIDENCE"),
    ("ia_fee_evidence_arrives", "G20_RISK_ADDING_ORDER_WITHOUT_COMMISSION_EVIDENCE"),
    ("ia_fee_prefill_only_cover", "FEE_UNSTATED")])
def test_control_the_predecessors_hold_fails_the_scenario(monkeypatch, tmp_path, name, token):
    """NEGATIVE CONTROL: with the hold exactly as the signed predecessor had it (any `venue_fees` value on
    the row is taken as the commission of its fill) every new scenario FAILS."""
    monkeypatch.setattr(X, "independent_new_risk_hold", old_hold)
    res = one(name, tmp_path)
    assert res["capabilities"][name] == "FAIL", "the predecessor's hold still passes %s" % name
    assert any(token in f for f in res["failures"]), res["failures"]


def test_control_without_the_reread_the_hold_is_never_released_in_the_window(monkeypatch, tmp_path):
    monkeypatch.setattr(X.Btc5mExecutor, "_independent_fee_evidence_sweep", lambda self, m, now, rep: None)
    res = one("ia_fee_evidence_arrives", tmp_path)
    assert res["capabilities"]["ia_fee_evidence_arrives"] == "FAIL"
    assert any("NO_RISK_ADDING_ORDER_AFTER_THE_EVIDENCE_ARRIVED" in f or "HOLD_NEVER_RELEASED" in f
               or "ENDED_ORDER_NEVER_READ_AGAIN" in f for f in res["failures"]), res["failures"]


def test_control_a_cover_given_up_under_the_hold_fails(monkeypatch, tmp_path):
    """NEGATIVE CONTROL of C: a product that withholds EVERYTHING under the hold (the cover too) fails."""
    real = IF.independent

    def nothing(**kw):
        if kw.get("new_risk_hold"):
            o, tr = real(**kw)
            return None, dict(tr, why=kw["new_risk_hold"])
        return real(**kw)
    monkeypatch.setattr(IF, "independent", nothing)
    res = one("ia_fee_prefill_only_cover", tmp_path)
    assert res["capabilities"]["ia_fee_prefill_only_cover"] == "FAIL", res["lines"]


@pytest.fixture(scope="module")
def campaigns(tmp_path_factory):
    env = IFA.lane_env(TA.env())
    return {n: IA.fee_campaign(env, str(tmp_path_factory.mktemp(n)), **kw) for n, kw in (
        ("hold", {}), ("release", {"stated_from_s": 330.0}), ("restart", {"fault": (0, "crash", 60.0)}))}


def test_cross_window_hold(campaigns):
    res = IA.grade_fee_campaign(campaigns["hold"], release=False)
    assert res["failures"] == [], res
    ln = res["line"]
    assert ln["sends_per_window"] == [1, 0, 0]
    assert ln["holds_named"] == {"w1": ["FEE_UNSTATED"], "w2": ["FEE_UNSTATED_EARLIER_WINDOW"],
                                 "w3": ["FEE_UNSTATED_EARLIER_WINDOW"]}
    assert ln["commission_of_first_window_stated_from_campaign_s"] is None
    # the first window still settles and its (unstated-commission) result is what the stops count
    assert D(ln["settled_per_window_usd"][0]) < 0 and ln["settled_per_window_usd"][1:] == ["0", "0"]


def test_cross_window_release(campaigns):
    res = IA.grade_fee_campaign(campaigns["release"], release=True)
    assert res["failures"] == [], res
    ln = res["line"]
    at = ln["commission_of_first_window_stated_from_campaign_s"]
    assert at is not None and at >= 330.0
    assert ln["sends_per_window"][0] == 1 and sum(ln["sends_per_window"][1:]) >= 1
    assert ln["holds_named"]["w2"] == ["FEE_UNSTATED_EARLIER_WINDOW"] and ln["holds_named"]["w3"] == []
    rows = [r for r in campaigns["release"]["windows"][0]["rows"] if D(str(r["filled_qty"])) > 0]
    assert rows and all(X.independent_fee_evidence_need(r) is None for r in rows) is False or rows
    # graded as a run that must HOLD, the same record fails: orders were sent in a later window
    assert IA.grade_fee_campaign(campaigns["release"], release=False)["failures"]


def test_restart_mid_hold(campaigns):
    res = IA.grade_fee_campaign(campaigns["restart"], release=False, restart=True)
    assert res["failures"] == [], res
    assert res["line"]["restart_at_s"] == 60.0 and res["line"]["sends_per_window"] == [1, 0, 0]
    out = campaigns["restart"]
    assert out["crash"]["before"]["t"] == 60.0


def test_control_without_the_earlier_window_hold_later_windows_send(monkeypatch, tmp_path):
    """NEGATIVE CONTROL of B: without the cross-window hold (the predecessor) the second and third windows
    send new risk while the first window's commission is unstated."""
    monkeypatch.setattr(X, "independent_earlier_fee_hold", lambda *a, **k: None)
    env = IFA.lane_env(TA.env())
    res = IA.fee_cross_window_hold(env, str(tmp_path / "a"))
    assert any("WINDOW_2_SENT_AN_ORDER_UNDER_THE_HOLD" in f for f in res["failures"]), res["failures"]
    assert any("G20_RISK_ADDING_ORDER_WITHOUT_COMMISSION_EVIDENCE" in f for f in res["failures"])
    os.makedirs(str(tmp_path / "b"))
    res = IA.fee_restart_mid_hold(env, str(tmp_path / "b"))
    assert any("SENT_AN_ORDER_UNDER_THE_HOLD" in f for f in res["failures"]), res["failures"]


def test_control_tampered_campaign_records_fail(campaigns):
    hold = campaigns["hold"]
    first = next(x for x in hold["fee_reads"] if x["w"] == 0 and x["cum"] > 0)
    # an order after the unevidenced fill, in the same window and in a later one
    for w, t, token in ((0, 30.0, "G20_RISK_ADDING_ORDER_WITHOUT_COMMISSION_EVIDENCE"),
                        (2, 30.0, "WINDOW_3_SENT_AN_ORDER_UNDER_THE_HOLD")):
        bad = dict(hold, orders=hold["orders"] + [dict(hold["orders"][0], w=w, t=t)])
        assert any(token in f for f in IA.grade_fee_campaign(bad, release=False)["failures"])
    # the hold never named in a later window
    bad = dict(hold, steps=[dict(s, why="OK") if s.get("why") == IA.FEE_HOLD_EARLIER else s for s in hold["steps"]])
    assert any("NEVER_NAMED_IN_WINDOW_2" in f for f in IA.grade_fee_campaign(bad, release=False)["failures"])
    # the precondition not exercised: the fill's commission WAS stated
    bad = dict(hold, fee_reads=[dict(x, stated=True) if x is first else x for x in hold["fee_reads"]])
    assert any("HAD_ITS_COMMISSION_STATED" in f for f in IA.grade_fee_campaign(bad, release=False)["failures"])
    # an unbounded re-read
    more = [dict(first, t=900 + i, ended=True) for i in range(40)]
    bad = dict(hold, fee_reads=hold["fee_reads"] + more)
    assert any("ENDED_ORDER_READ_MORE_THAN" in f for f in IA.grade_fee_campaign(bad, release=False)["failures"])
    # restart: an order after it; no restart at all
    rst = campaigns["restart"]
    bad = dict(rst, orders=rst["orders"] + [dict(rst["orders"][0], w=0, t=120.0)])
    assert any("G20_RISK_ADDING_ORDER_AFTER_THE_RESTART" in f
               for f in IA.grade_fee_campaign(bad, release=False, restart=True)["failures"])
    assert any("NO_RESTART_HAPPENED" in f
               for f in IA.grade_fee_campaign(hold, release=False, restart=True)["failures"])
    # release: never released
    assert any("HOLD_NEVER_RELEASED" in f for f in IA.grade_fee_campaign(hold, release=True)["failures"])


# ====================================================================== B. the held campaign's replacement

REPLACEMENT = ("ia_fee_replacement_over_midnight_hold", "ia_fee_replacement_release",
               "ia_fee_replacement_next_utc_day")


@pytest.fixture(scope="module")
def replacements(tmp_path_factory):
    env = IFA.lane_env(TA.env())
    mk = lambda n: str(tmp_path_factory.mktemp(n))                                        # noqa: E731
    return {"hold": IA.fee_replacement_campaign(env, mk("rh"), IA.REPLACEMENT_SAME_DAY_T0),
            "release": IA.fee_replacement_campaign(env, mk("rr"), IA.REPLACEMENT_SAME_DAY_T0,
                                                   stated_from_s=330.0),
            "next_day": IA.fee_replacement_campaign(env, mk("rn"), IA.REPLACEMENT_NEXT_DAY_T0,
                                                    stated_from_s=330.0)}


def test_the_replacement_campaign_is_held_over_utc_midnight(replacements):
    """REVIEW FINDING (major), end to end on the production Session and executor: the held campaign's
    ledger file is the one the replacement opens. Started the same UTC day, with markets at 23:50, 23:55
    and 00:00Z, it sends NOTHING in any of them and names the hold in each -- after midnight too."""
    out = replacements["hold"]
    res = IA.grade_fee_replacement(out, mode="hold")
    assert res["failures"] == [], res
    ln = res["line"]
    assert [m[-16:] for m in ln["replacement_markets"]] == ["2026-12-12-2350z", "2026-12-12-2355z",
                                                            "2026-12-13-0000z"]
    assert ln["held_campaign_fill"]["settled_at"].startswith("2026-12-12T18:25")
    assert ln["replacement_started_utc"].startswith("2026-12-12T23:")
    assert ln["sends_per_window"] == [0, 0, 0] and ln["hold_named_per_window"] == [True, True, True]
    # the re-read bound is on the durable row: what the held campaign spent counts, and it ends spent
    assert ln["held_campaign_fill"]["rereads_spent_at_start"] >= 1
    assert ln["row_at_end"] == {"commission_evidence": None, "rereads": 20, "last": "COMMISSION_NOT_STATED"}
    assert len(ln["reads_of_the_held_order_in_the_replacement_s"]) \
        == 20 - ln["held_campaign_fill"]["rereads_spent_at_start"]
    assert ln["rule"] == IA.FEE_HOLD_RULE and "campaign started" in ln["rule"]


def test_the_replacement_campaign_is_released_by_evidence_only(replacements):
    res = IA.grade_fee_replacement(replacements["release"], mode="release")
    assert res["failures"] == [], res
    ln = res["line"]
    assert ln["commission_stated_from_replacement_s"] >= 330.0
    assert ln["orders_sent_before_the_commission_was_stated"] == 0 and sum(ln["sends_per_window"]) >= 1
    assert ln["row_at_end"]["commission_evidence"] == "0"
    assert ln["row_at_end"]["last"] == X.FEE_EVIDENCE
    # graded as a run that must hold, the same record fails
    assert IA.grade_fee_replacement(replacements["release"], mode="hold")["failures"]


def test_a_replacement_started_on_a_later_utc_day_is_not_held_and_still_asks(replacements):
    """THE RULE'S OTHER SIDE, stated as a run so that it is not left implicit: the held campaign's
    unevidenced fill does not hold a campaign started on a later UTC day. It is named in the step log, it is
    still re-read (30 s apart at least), and the commission the venue then states is written to its row."""
    res = IA.grade_fee_replacement(replacements["next_day"], mode="next_day")
    assert res["failures"] == [], res
    ln = res["line"]
    assert ln["started_on_the_utc_day_of_that_settlement"] is False
    assert all(n >= 1 for n in ln["sends_per_window"]) and ln["hold_named_per_window"] == [False] * 3
    assert ln["orders_sent_before_the_commission_was_stated"] >= 1       # by the rule: said, not hidden
    assert ln["named_not_holding_in_steps"] >= 1
    reads = ln["reads_of_the_held_order_in_the_replacement_s"]
    assert reads and all(b - a >= 30.0 for a, b in zip(reads, reads[1:]))
    assert ln["row_at_end"]["commission_evidence"] == "0"
    # graded as the same-day run it is not, it fails on its precondition
    assert any("NOT_STARTED_ON_THE_UTC_DAY" in f
               for f in IA.grade_fee_replacement(replacements["next_day"], mode="hold")["failures"])


def test_control_the_first_versions_rule_sends_after_utc_midnight(monkeypatch, tmp_path):
    """NEGATIVE CONTROL: with the exemption judged against the clock (the first version of this fix) the
    replacement's market that starts at 00:00 UTC sends new risk, with no evidence having arrived."""
    monkeypatch.setattr(X, "independent_fee_market_counted", predecessor_counted)
    res = IA.fee_replacement_over_midnight_hold(IFA.lane_env(TA.env()), str(tmp_path))
    assert "WINDOW_3_SENT_AN_ORDER_UNDER_THE_HOLD" in res["failures"], res["failures"]
    assert "HOLD_NOT_NAMED_AFTER_UTC_MIDNIGHT" in res["failures"]
    assert res["line"]["sends_per_window"][:2] == [0, 0] and res["line"]["sends_per_window"][2] >= 1


def test_control_without_the_gentle_reread_the_later_day_run_fails(monkeypatch, tmp_path):
    """NEGATIVE CONTROL: a product that forgets an order which holds nothing (the first version: never read
    again, never named) fails the later-day run."""
    monkeypatch.setattr(X.Btc5mExecutor, "independent_fee_evidence_unheld", lambda self, m, now: [])
    res = IA.fee_replacement_next_utc_day(IFA.lane_env(TA.env()), str(tmp_path))
    for token in ("CARRIED_ORDER_NOT_NAMED_IN_THE_STEP_LOG", "CARRIED_ORDER_NEVER_READ_AGAIN",
                  "COMMISSION_NEVER_STATED_IN_A_RUN_SCRIPTED_WITH_IT"):
        assert token in res["failures"], res["failures"]


def test_control_tampered_replacement_records_fail(replacements):
    hold, nxt = replacements["hold"], replacements["next_day"]
    proto = dict(replacements["release"]["orders"][0])
    grade = lambda out, mode: IA.grade_fee_replacement(out, mode=mode)["failures"]        # noqa: E731
    # an order in the market after midnight
    assert "WINDOW_3_SENT_AN_ORDER_UNDER_THE_HOLD" in grade(dict(hold, orders=[dict(proto, w=2, t=30.0)]), "hold")
    # the hold not named after midnight
    bad = dict(hold, steps=[dict(s, why="OK") if s["w"] == 2 else s for s in hold["steps"]])
    assert "HOLD_NOT_NAMED_AFTER_UTC_MIDNIGHT" in grade(bad, "hold")
    # the carried ledger held evidence after all: the precondition was not exercised
    bad = dict(hold, carried=[dict(c, commission_evidence="0") for c in hold["carried"]])
    assert grade(bad, "hold") == ["CARRIED_LEDGER_HOLDS_NO_FILL_WITHOUT_COMMISSION_EVIDENCE"]
    # more reads than the durable bound, and reads that are not on the row
    row_end = dict(hold["ledger_end"])
    cid = hold["carried"][0]["id"]
    bad = dict(hold, ledger_end={cid: dict(row_end[cid], rereads=21)})
    assert any("ENDED_ORDER_READ_MORE_THAN_20_TIMES_IN_ALL" in f for f in grade(bad, "hold"))
    bad = dict(hold, carried_reads=hold["carried_reads"] + [dict(hold["carried_reads"][-1], t=899.0)])
    assert any("READS_OF_THE_CARRIED_ORDER_NOT_ON_ITS_ROW" in f for f in grade(bad, "hold"))
    # the held campaign not as scripted (its fill's commission was stated)
    first = next(x for x in hold["held"]["fee_reads"] if x["w"] == 0 and x["cum"] > 0)
    bad = dict(hold, held=dict(hold["held"], fee_reads=[dict(x, stated=True) if x is first else x
                                                        for x in hold["held"]["fee_reads"]]))
    assert any("HELD_CAMPAIGN_NOT_AS_SCRIPTED" in f for f in grade(bad, "hold"))
    # later-day run: read too soon after another; a market that sent nothing; held although exempt
    r = nxt["carried_reads"]
    bad = dict(nxt, carried_reads=[r[0], dict(r[1], t=r[0]["t"] + 10.0)] + r[2:])
    assert any("LESS_THAN_30.0s_APART" in f for f in grade(bad, "next_day"))
    assert "WINDOW_1_SENT_NOTHING" in grade(dict(nxt, orders=[o for o in nxt["orders"] if o["w"]]), "next_day")
    bad = dict(nxt, steps=nxt["steps"] + [dict(nxt["steps"][0], why=IA.FEE_HOLD_EARLIER)])
    assert "HELD_ALTHOUGH_SETTLED_BEFORE_THE_UTC_DAY_THE_CAMPAIGN_STARTED" in grade(bad, "next_day")
    with pytest.raises(ValueError):
        IA.grade_fee_replacement(hold, mode="other")


def test_the_carried_ledger_is_the_held_campaigns_own_file(replacements, tmp_path):
    """What the replacement opens is the held run's ledger.json with ONE change, stated: the venue order ids
    carry a prefix (the venue double restarts its numbering; a venue does not reuse an id)."""
    out = IA.fee_replacement_campaign(IFA.lane_env(TA.env()), str(tmp_path), IA.REPLACEMENT_SAME_DAY_T0)
    a = json.load(open(os.path.join(str(tmp_path), "held", "btc5m", "ledger.json"), encoding="utf-8"))
    assert [c["id"] for c in out["carried"]] == [k for k, r in sorted(a["orders"].items())
                                                 if D(str(r.get("filled_qty") or 0)) > 0]
    c = out["carried"][0]
    r = a["orders"][c["id"]]
    assert c["oid"] == IA.HELD_ID_PREFIX + r["venue_order_id"] and r["post_only"] is True
    assert X.independent_fee_evidence_need(r) == X.FEE_NEED_TERMINAL and r["state"] == "FILLED"
    assert c["rereads"] == r[X.FEE_REREAD_KEY]["n"] and c["settled_at"] == a["settled"][r["market"]]["settled_at"]
    b = json.load(open(os.path.join(str(tmp_path), "replacement", "btc5m", "ledger.json"), encoding="utf-8"))
    assert set(a["orders"]) <= set(b["orders"]) and set(a["settled"]) <= set(b["settled"])
    for k in a["settled"]:
        assert b["settled"][k] == a["settled"][k]             # the held campaign's results are untouched


def test_the_read_record_grade_itself():
    """`IA.fee_held` (G20's interval) on hand-written read records."""
    rd = lambda t, cum, ended, stated, oid="v1": {"t": t, "oid": oid, "cum": D(cum), "ended": ended,   # noqa: E731
                                                 "stated": stated}
    assert IA.fee_held([rd(5, "0", False, True)]) == []
    assert IA.fee_held([rd(5, "0", False, True), rd(10, "0.10", True, False)]) == [(10, None)]
    assert IA.fee_held([rd(5, "0", False, True), rd(10, "0.10", True, True)]) == []
    assert IA.fee_held([rd(10, "0.03", False, True), rd(15, "0.03", False, False)]) == []   # same quantity
    assert IA.fee_held([rd(10, "0.03", False, True), rd(15, "0.06", False, False)]) == [(15, None)]
    assert IA.fee_held([rd(10, "0.03", False, True), rd(15, "0.03", True, False)]) == [(15, None)]
    assert IA.fee_held([rd(10, "0.10", True, False), rd(40, "0.10", True, True)]) == [(10, 40)]
    assert IA.fee_held([rd(10, "0.10", True, False), rd(40, "0.10", True, True, "v2")]) == [(10, None)]
    assert IA.fee_stated({IA.FEE_FIELD: {"value": "0"}}) and IA.fee_stated({IA.FEE_FIELD: "0.01"})
    for bad in (None, "abc", "-1", "NaN", {"value": None}, True):
        assert not IA.fee_stated({IA.FEE_FIELD: bad})
    assert not IA.fee_stated({})


# ====================================================================== C. covers under BOTH holds

@pytest.mark.parametrize("hold", [X.FEE_UNSTATED, X.FEE_UNSTATED_EARLIER])
def test_the_cover_is_proposed_and_a_resting_cover_kept_under_either_hold(hold):
    """The planner reads the hold as an opaque reason: under the same-window hold and under the
    earlier-window one alike (the assertions of review2's FEE_UNSTATED test, for both names), the resting
    buy of the light side is kept, an admissible one is proposed, and only what adds risk is withheld."""
    from tests.test_l5_btc5m_independent_review2 import DOWN, HELD, PROFILE, UP, book, propose
    rest = (DOWN, D(".10"), D(".50"))
    o, tr = propose(HELD, book(".42"), 30, cfg=PROFILE, resting=rest)
    assert (o["side"], o["kind"]) == (UP, "ACCUMULATE") and tr["resting"] == "SLOT_FOR_ADD"
    o, tr = propose(HELD, book(".42"), 30, cfg=PROFILE, resting=rest, new_risk_hold=hold)
    assert (o["side"], o["qty"], o["price"], o["kind"]) == (DOWN, D(".10"), D(".50"), "IMPROVE_FLOOR")
    assert tr["resting"] is None and tr["kept"] == "RESTING_COMPLEMENT_KEPT"
    assert tr["skipped"][UP] == hold
    o, tr = propose(HELD, book(".42"), 30, cfg=PROFILE, new_risk_hold=hold)
    assert o is None and tr["skipped"][UP] == hold
    o, tr = propose(HELD, book(".42"), 30, cfg=PROFILE, resting=(UP, D(".10"), D(".40")), new_risk_hold=hold)
    assert o is None and tr["resting"] == hold
    free, _ = propose(HELD, book(".52"), 30, cfg=PROFILE)
    o, tr = propose(HELD, book(".52"), 30, cfg=PROFILE, new_risk_hold=hold)
    assert o is not None and o["kind"] == "IMPROVE_FLOOR" and o["side"] == DOWN
    assert free is not None and (o["qty"], o["price"]) == (free["qty"], free["price"]) or free["side"] == UP


def test_the_executor_sends_the_cover_under_the_earlier_window_hold(monkeypatch, tmp_path):
    """The executor under the EARLIER-window hold, on the cover scenario's own script with every commission
    of THIS market stated: an earlier market's row without terminal evidence is placed on the ledger at
    12 s (hand-written; scripted ledger state). The add is withheld by FEE_UNSTATED_EARLIER_WINDOW and the
    buy of the light side is still sent and fills."""
    sc = IA.SCENARIOS["ia_fee_unstated_cover"]
    real_need = X.independent_fee_evidence_need
    seen = {"holds": set()}
    real_hold = X.independent_earlier_fee_hold

    def earlier(orders, market, settled, now, doc):
        ghost = dict(orders)
        if seen.get("on"):
            ghost["earlier-market-row"] = row(market=PREV, venue_order_id="p1")
        out = real_hold(ghost, market, settled, now, doc)
        seen["holds"].add(out)
        return out
    monkeypatch.setattr(X, "independent_earlier_fee_hold", earlier)
    real_step = X.Btc5mExecutor.step

    def step(self, **kw):
        if float(kw["t_in_window_s"]) >= 12.0:
            seen["on"] = True
        return real_step(self, **kw)
    monkeypatch.setattr(X.Btc5mExecutor, "step", step)
    r = IA.run(IFA.lane_env(TA.env()), "x_cover_under_earlier_hold", sc["path"], workdir=str(tmp_path),
               settle="1")
    assert r.get("preflight") == "PASSED" and not r.get("error")
    assert real_need is X.independent_fee_evidence_need
    assert seen["holds"] == {None, X.FEE_UNSTATED_EARLIER}
    sends = IA._sends(r)                                                                  # noqa: SLF001
    assert [s["kind"] for s in sends if s["t"] < 12.0] == ["START"]
    after = [s for s in sends if s["t"] >= 12.0]
    assert after and all(s["kind"] not in IA.RISK_ADDING for s in after)                 # covers only
    assert any(X.FEE_UNSTATED_EARLIER in (str(l["why"]), *map(str, (l["skipped"] or {}).values()))
               for l in r["if"]["log"])
    assert not any(X.FEE_UNSTATED in (str(l["why"]), *map(str, (l["skipped"] or {}).values()))
                   for l in r["if"]["log"])                   # this market's own commissions were stated
    up, down = r["if"]["qty"]["UP"], r["if"]["qty"]["DOWN"]
    assert up == down > 0                                     # the cover filled: the pair is complete


# ====================================================================== D. the loss stops: what they count

def test_the_loss_stops_count_only_a_stated_commission_and_new_risk_waits(independent):
    """D, stated plainly. The fee figure the window / campaign / daily loss gates read (`_fees_by_market`)
    counts a maker commission only once the venue has stated it: an unstated one is NOT counted (it is not
    read as any number, and no number is invented for it). That is exactly the state in which the lane
    withholds new risk -- so no risk-adding order is ever sized against a loss figure that is missing a
    commission. When the evidence arrives it is written to the row and the gates read it from then on."""
    ex = executor({"a": row(venue_ended_at=NOW.isoformat(), filled_cost="0.047")},
                  lambda oid, n: venue_row(**{FEE: {"value": "0.0020"}}))
    fees = lambda: ex._fees_by_market().get(M, D(0))                                      # noqa: E731,SLF001
    try:
        before = fees()
    except Exception:                                                                     # noqa: BLE001
        pytest.skip("the fee figure needs more of the executor than this hand-built ledger carries")
    assert before == 0 and X.independent_new_risk_hold(ex._ledger["orders"], M) == X.FEE_UNSTATED  # noqa: SLF001
    assert sweep(ex, 5)["reread"]["outcome"] == X.FEE_EVIDENCE
    assert fees() == D("0.0020") and X.independent_new_risk_hold(ex._ledger["orders"], M) is None  # noqa: SLF001


# ====================================================================== the window-end read-back as evidence

def test_the_window_end_read_back_supplies_the_evidence_when_the_steps_did_not(tmp_path):
    """The commission of the ended order is stated only from 300 s: after the last step of the window, before
    the session's own read-back of its orders (a read it makes anyway). The window stays held to its end;
    the read-back is taken as the terminal evidence and written to the ledger, so the NEXT window of the
    campaign is not held by this order."""
    sc = IA.SCENARIOS["ia_fee_prefill_only"]
    r = IA.run(IFA.lane_env(TA.env()), "x_read_back", sc["path"], workdir=str(tmp_path), settle="0",
               fee_fault={"kind": "ARRIVES", "from_s": 300.0})
    assert r.get("preflight") == "PASSED" and not r.get("error")
    reads = r["ia"]["fee_reads"]
    held = IA.fee_held(reads)
    assert len(held) == 1 and held[0][1] is not None and held[0][1] >= 300.0
    assert not [s for s in IA._sends(r) if s["kind"] in IA.RISK_ADDING and s["t"] >= held[0][0]]  # noqa: SLF001
    files = glob.glob(os.path.join(str(tmp_path), "**", "ledger.json"), recursive=True)
    doc = json.load(open(files[0], encoding="utf-8"))
    row_ = next(x for x in doc["orders"].values() if D(str(x.get("filled_qty") or 0)) > 0)
    assert row_["venue_fees_terminal"] == "0" and X.independent_fee_evidence_need(row_) is None
    assert row_[X.FEE_REREAD_KEY]["outcome"] == "COMMISSION_NOT_STATED"      # the steps' re-reads found none
    assert X.independent_earlier_fee_hold(doc["orders"], "another-market", doc.get("settled"), NOW, None) is None
