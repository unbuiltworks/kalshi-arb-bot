"""A foreign position its owner SOLD while the market was still open.

THE SEQUENCE (2026-12-25, sanitized). A position this ledger never traded
was adopted from the venue at the $1 bound. Its owner then sold it by hand.
The venue lists neither a position nor an order in that market; the account
ledger still carried the whole row, so the account journal reported
POSITION_MISMATCH for ever and settlement would have booked a result for a
position that no longer existed.

WHAT THESE PIN. The row leaves the book WITHOUT a result only when the
ledger, the runner and the journal all hold positive, authenticated
evidence; venue silence alone closes nothing; this ledger's OWN positions
the venue is silent on are kept exactly as before; and until every
condition holds the row is still in account-wide exposure.

All ids, markets and figures are synthetic.
"""
from __future__ import annotations

import collections
import copy
import datetime as dt
import importlib.util
import json
import os
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from src import l5_account_journal as AJ
from src import l5_live_execution as X
from src import l5_pmus_live_runner as R

_spec = importlib.util.spec_from_file_location(
    "_vfn", os.path.join(os.path.dirname(__file__),
                         "test_l5_venue_fill_normaliser.py"))
_vfn = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_vfn)
trade = _vfn.trade

SPORT = "aec-nfl-aaa-bbb-2026-12-27"               # never traded by the bot
M15 = "cpc-btc-updown-15m-2026-12-25-1200z"        # the bot's own series
OLD15 = "cpc-btc-updown-15m-2026-10-20-1200z"      # a stale own-series row
BL, SL = "ORDER_INTENT_BUY_LONG", "ORDER_INTENT_SELL_LONG"
NOW = dt.datetime.now(dt.timezone.utc)


def at(minutes_ago):
    return (NOW - dt.timedelta(minutes=minutes_ago)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def held(qty, market=SPORT):
    return {"marketSlug": market, "qtyBought": str(qty), "qtySold": "0",
            "netPositionDecimal": str(qty)}


def sell_order(market=SPORT):
    return {"id": "ZZSELL000001", "marketSlug": market,
            "side": "ORDER_SIDE_SELL", "state": "ORDER_STATE_NEW",
            "price": {"value": "0.50"}, "quantity": 5, "cumQuantity": 0,
            "leavesQuantity": 5}


def round_trip(market=SPORT, sell_px="0.50", realized="0.50", sold="5",
               tag=""):
    return [trade(BL, "5", "0.40", "B1" + tag, at(60), market=market),
            trade(SL, sold, sell_px, "S1" + tag, at(20), realized=realized,
                  market=market)]


def new_store(tmp_path, name="s.json"):
    return X.InventoryStore(str(tmp_path / name))


def new_journal(tmp_path, rows, name="j", complete=True, when=None):
    j = AJ.Journal(str(tmp_path / name))
    j.ingest(rows, now=when or NOW)
    j.note_pass(complete=complete, started_at=when or NOW, ended="END",
                pages=1)
    return j


class _Transport:
    armed = False
    market_slug = M15

    def __init__(self, terminal=()):
        self.terminal, self.asked = set(terminal), []

    def settlement(self, market):
        self.asked.append(market)
        if market in self.terminal:
            raise AssertionError("the terminal path is not driven here")
        return {"terminal": False, "not_terminal_reason":
                "STATE_NOT_TERMINAL"}


class _Runner:
    sweep_settlements = R.Runner.sweep_settlements

    def __init__(self, store, journal):
        self.store, self.transport = store, _Transport()
        self._account_journal = (None if journal is None
                                 else SimpleNamespace(journal=journal))
        self.reconciled = True
        self.now_t = 1000.0
        self.last_settlement_poll = {}
        self.stats = collections.Counter()
        self.win = collections.Counter()

    def discover_btc5m_settlements(self, t):
        return None

    def sweep(self):
        self.now_t += R.SETTLEMENT_POLL_S + 1
        self.sweep_settlements()


@pytest.fixture(autouse=True)
def events(monkeypatch):
    seen = []
    monkeypatch.setattr(R, "emit", lambda k, d: seen.append((k, dict(d))))
    monkeypatch.delenv("L5_SETTLEMENT_SWEEP_CAP", raising=False)
    return seen


def adopted_then_sold(tmp_path, *, silent=2, rows=None, name="s.json",
                      journal=True):
    """The real sequence up to `silent` venue-silent reconciliations."""
    st = new_store(tmp_path, name)
    st.reconcile_from_venue([held(5)], [])              # adopted at bound
    st.reconcile_from_venue([held(5)], [sell_order()])  # the sale rests
    for _ in range(silent):
        st.reconcile_from_venue([], [])                 # filled: silent
    j = (new_journal(tmp_path, round_trip() if rows is None else rows,
                     name + ".j") if journal else None)
    return st, _Runner(st, j)


def exposure(st):
    risk = st.account_wide_risk_by_market()
    assert risk["ok"] is True
    return D(risk["total_usd"])


def book(st):
    return {m: {k: str(v) for k, v in legs.items()}
            for m, legs in st.positions_by_market().items()}


def closures(st):
    return st.state.get("foreign_position_closures") or []


def reasons(st, j, when=NOW):
    snap = AJ.build_snapshot(
        now=when, sequence=1, state=st.state, journal=j, lifetime_booked="0",
        utc_day=when.strftime("%Y-%m-%d"), utc_day_realized="0",
        ceiling="20", daily_halt="5", venue_positions=book(st),
        journal_age_s=1.0, full_pass_age_s=1.0, ledger_unresolved=0)
    return snap["reconciliation"], snap["reserve"]


# ------------------------------------------------------ 1. the real sequence

def test_the_traced_defect_venue_silence_keeps_the_row(tmp_path):
    st = new_store(tmp_path)
    st.reconcile_from_venue([held(5)], [])
    for _ in range(5):
        st.reconcile_from_venue([], [])
    assert st.state["positions"] == {"%s|UP" % SPORT: "5"}
    assert st.state["leg_cost"] == {"%s|UP" % SPORT: "5"}     # the $1 bound
    assert exposure(st) == D("5")
    assert closures(st) == []
    j = new_journal(tmp_path, round_trip())
    rec, _ = reasons(st, j)
    assert "POSITION_MISMATCH:1" in rec["reasons"]
    assert rec["status"] == "UNRECONCILED"
    # and settlement would book a result for a position nobody holds
    phantom = copy.deepcopy(st)
    lost = phantom.retire_settled_market(SPORT, yes_value=D(0))
    assert lost["retired"] and D(lost["settlement_pnl"]) == D("-5")


def test_sold_to_zero_clears_after_two_reconciliations(tmp_path, events):
    st, r = adopted_then_sold(tmp_path)
    j = r._account_journal.journal
    before, _ = reasons(st, j)
    assert "POSITION_MISMATCH:1" in before["reasons"]
    assert exposure(st) == D("5")
    realized = (st.state.get("realized_today"),
                st.state.get("realized_attributed"))
    quarantine = copy.deepcopy(st.state.get("gross_quarantine"))

    r.sweep()

    assert st.state["positions"] == {} and st.state["leg_cost"] == {}
    assert exposure(st) == D("0")                 # down by exactly the row
    assert st.markets_with_exposure() == []
    assert st.state.get("leg_cost_basis_unknown") == []
    assert st.state.get("risk_floor_usd") == {}
    (entry,) = closures(st)
    assert entry["market"] == SPORT
    assert entry["basis"] == X.FOREIGN_CLOSE_BASIS == AJ.CLOSING_SALE_BASIS
    assert entry["legs"] == {"UP": {
        "qty": "5", "cost_removed_usd": "5",
        "cost_basis": "UPPER_BOUND_1USD_PER_CONTRACT"}}
    assert entry["realized_booked_usd"] == "0"
    assert entry["venue_silence"]["reconciliations"] == 2
    assert entry["evidence"]["sold"] == {"UP": "5", "DOWN": "0"}
    assert entry["evidence"]["sales"] == 1
    assert "V-S1" not in json.dumps(entry)        # trade ids are hashed
    # NO result booked, and no settlement row invented
    assert (st.state.get("realized_today"),
            st.state.get("realized_attributed")) == realized
    assert SPORT not in (st.state.get("retired_markets") or {})
    # the adoption record is not rewritten
    assert st.state.get("gross_quarantine") == quarantine
    assert [k for k, _ in events] == ["L5_FOREIGN_POSITION_CLOSED"]

    after, _ = reasons(st, j)
    assert not [x for x in after["reasons"] + after["alerts"]
                if x.startswith("POSITION")]
    assert after["positions"]["mismatch_count"] == 0
    # exactly the reconciliation a ledger that never held it would report
    never = new_store(tmp_path, "never.json")
    never.reconcile_from_venue([], [])
    clean, _ = reasons(never, j)
    assert (after["status"], after["reasons"]) == (
        clean["status"], clean["reasons"])
    assert st.state.get("orders_uncertain") is None


def test_the_round_trip_result_is_the_journals_not_the_ledgers(tmp_path):
    """EXISTING TREATMENT, pinned: a market this ledger never booked is
    stated by the journal from the venue's executions. A loss is reserved
    against the account; a gain is pending and NOT credited."""
    st, r = adopted_then_sold(tmp_path, rows=round_trip(
        sell_px="0.30", realized="-0.50"))
    r.sweep()
    assert len(closures(st)) == 1
    j = r._account_journal.journal
    _, reserve = reasons(st, j)
    assert D(reserve["unresolved_usd"]) == D("-0.50")
    st2, r2 = adopted_then_sold(tmp_path, name="g.json")
    r2.sweep()
    _, reserve = reasons(st2, r2._account_journal.journal,
                         when=NOW + dt.timedelta(days=2))
    assert D(reserve["unresolved_usd"]) == 0
    assert D(reserve["upward_pending_not_credited_usd"]) == D("0.50")


# ------------------------------------ 2. each condition failing, alone

def _unchanged(st, r, events, why):
    snap = copy.deepcopy(st.state)
    r.sweep()
    assert st.state == snap
    assert exposure(st) >= D("5")
    assert closures(st) == []
    if why is not None:
        assert events[-1] == ("L5_FOREIGN_POSITION_CLOSE_REFUSED", {
            "market": SPORT, "reason": why,
            "labels": events[-1][1]["labels"]})


def test_only_one_silent_reconciliation(tmp_path, events):
    st, r = adopted_then_sold(tmp_path, silent=1)
    _unchanged(st, r, events, "VENUE_SILENCE_SEEN_ONCE")
    st.reconcile_from_venue([], [])
    r.sweep()
    assert len(closures(st)) == 1


def test_venue_still_reports_the_position(tmp_path, events):
    st, r = adopted_then_sold(tmp_path)
    st.reconcile_from_venue([held(5)], [])
    _unchanged(st, r, events, "VENUE_SILENCE_NOT_ESTABLISHED")
    # and the count starts again: one silent read is not two
    st.reconcile_from_venue([], [])
    _unchanged(st, r, events, "VENUE_SILENCE_SEEN_ONCE")


def test_an_order_still_rests_in_that_market(tmp_path, events):
    st, r = adopted_then_sold(tmp_path)
    st.reconcile_from_venue([], [sell_order()])
    _unchanged(st, r, events, "VENUE_SILENCE_NOT_ESTABLISHED")


def test_an_order_row_that_names_no_market_is_not_silence(tmp_path, events):
    st, r = adopted_then_sold(tmp_path)
    st.reconcile_from_venue([], [{"id": "ZZNOMARKET01", "quantity": 1,
                                  "clientOrderId": "b5m-" + "7" * 24}])
    _unchanged(st, r, events, "VENUE_SILENCE_NOT_ESTABLISHED")


def test_the_positions_read_failed(tmp_path, events):
    """A failed read reaches no reconciliation: the count cannot move, and
    the runner's own flag refuses."""
    st, r = adopted_then_sold(tmp_path, silent=1)
    with pytest.raises(X.UnrecognizedVenueShape):
        st.reconcile_from_venue([{"marketSlug": SPORT}], [])
    assert st.state["foreign_position_silent"][SPORT][
        "reconciliations"] == 1
    st.reconcile_from_venue([], [])
    r.reconciled = False                        # the latest attempt raised
    _unchanged(st, r, events, "LAST_RECONCILIATION_DID_NOT_SUCCEED")


def test_stale_silence_is_not_silence(tmp_path, events):
    st, r = adopted_then_sold(tmp_path)
    rec = st.state["foreign_position_silent"][SPORT]
    rec["last_seen"] = (NOW - dt.timedelta(hours=1)).isoformat()
    _unchanged(st, r, events, "VENUE_SILENCE_STALE")


@pytest.mark.parametrize("rows, why", [
    ([], "JOURNAL:NO_JOURNAL_TRADES_IN_MARKET"),
    ([trade(BL, "5", "0.40", "B1", at(60), market=SPORT)],
     "JOURNAL:NO_CLOSING_SALE_RECORDED"),
    (round_trip(sold="3", realized="0.30"), "JOURNAL:JOURNAL_NET_NOT_ZERO"),
    ([trade(SL, "5", "0.50", "S1", at(20), realized="0.50", market=SPORT)],
     "JOURNAL:SALE_LEDGER:SOLD_MORE_THAN_BOUGHT:UP"),
    (round_trip(realized="0.90"),
     "JOURNAL:SALE_LEDGER:ROUND_TRIP_REALIZED_DISAGREES"),
])
def test_the_journal_does_not_positively_show_the_sale(
        tmp_path, events, rows, why):
    st, r = adopted_then_sold(tmp_path, rows=rows)
    _unchanged(st, r, events, why)


def test_the_journal_feed_is_not_complete_or_absent_or_stale(
        tmp_path, events):
    st, r = adopted_then_sold(tmp_path)
    r._account_journal = SimpleNamespace(journal=new_journal(
        tmp_path, round_trip(), "inc", complete=False))
    _unchanged(st, r, events, "JOURNAL:JOURNAL_NO_COMPLETE_PASS")
    r._account_journal = None
    _unchanged(st, r, events, "JOURNAL:JOURNAL_ABSENT")
    r._account_journal = SimpleNamespace(journal=new_journal(
        tmp_path, round_trip(), "old",
        when=NOW - dt.timedelta(seconds=AJ.JOURNAL_MAX_AGE_S + 60)))
    _unchanged(st, r, events, "JOURNAL:JOURNAL_STALE")


def test_the_journal_sales_do_not_cover_what_the_book_holds(tmp_path):
    st, r = adopted_then_sold(tmp_path)
    ev = AJ.closing_sale_evidence(r._account_journal.journal, SPORT,
                                  wall=NOW)
    assert ev["ok"] is True
    snap = copy.deepcopy(st.state)
    for bad, why in (
            (dict(ev, sold={"UP": "4", "DOWN": "0"}),
             "JOURNAL_SALES_DO_NOT_COVER_THE_ROW"),
            (dict(ev, remaining={"UP": "1", "DOWN": "0"}),
             "JOURNAL_NET_NOT_ZERO"),
            (dict(ev, market=M15), "JOURNAL_EVIDENCE_FOR_ANOTHER_MARKET"),
            (dict(ev, feed_complete=False), "JOURNAL_FEED_NOT_COMPLETE"),
            (dict(ev, ok=False, reason="X"), "JOURNAL_EVIDENCE_ABSENT:X"),
            ({}, "JOURNAL_EVIDENCE_ABSENT:None")):
        out = st.close_foreign_position_sold(
            SPORT, evidence=bad, market_not_terminal=True)
        assert (out["closed"], out["reason"]) == (False, why)
    assert st.close_foreign_position_sold(
        SPORT, evidence=ev, market_not_terminal=False)["reason"] \
        == "MARKET_NOT_READ_AS_OPEN"
    assert st.state == snap


def test_a_resolution_row_sends_it_to_settlement_instead(tmp_path, events):
    st, r = adopted_then_sold(tmp_path)
    j = r._account_journal.journal
    key = next(iter(j.by_key))
    j.by_key[key + "-res"] = dict(j.by_key[key], kind=AJ.RESOLUTION,
                                  seq=99)
    _unchanged(st, r, events, "JOURNAL:MARKET_HAS_A_RESOLUTION_ROW")


def test_a_terminal_market_never_reaches_the_closure(tmp_path, monkeypatch):
    """The hook sits ONLY in the not-terminal branch of the sweep."""
    st, r = adopted_then_sold(tmp_path)
    called = []
    monkeypatch.setattr(R, "close_foreign_sold_position",
                        lambda rr, m: called.append(m))
    r.transport.settlement = lambda m: (_ for _ in ()).throw(
        TimeoutError())
    r.sweep()                                   # read failed: nothing
    assert called == [] and closures(st) == []
    src = open(R.__file__).read()
    hook = src.index("                close_foreign_sold_position(self, market)")
    assert src.rindex('if not rep.get("terminal"):', 0, hook) \
        > src.rindex("rep = t.settlement(market)", 0, hook)
    assert src.count("close_foreign_sold_position(self, market)") == 1


@pytest.mark.parametrize("taint, why", [
    (lambda st: st.state["submitted"].update(
        {"l5f-" + "a" * 24: {"market": SPORT, "venue_order_id": "ZZX"}}),
     "OWN_ORDER_IN_MARKET:submitted"),
    (lambda st: st.state["live_orders"].update(
        {"l5f-" + "b" * 24: {"market": SPORT, "venue_order_id": "ZZY"}}),
     "OWN_ORDER_IN_MARKET:live_orders"),
    (lambda st: st.state["committed"].update({SPORT: "1.5"}),
     "OWN_COMMITTED_NOTIONAL"),
    (lambda st: st.state.setdefault("fill_count", {}).update(
        {"%s|UP" % SPORT: 1}), "OWN_FILLS_BOOKED"),
    (lambda st: st.state.setdefault("other_strategy_cost_attested", {}
                                    ).update({SPORT: {"origin": "SPORTS"}}),
     "COST_ATTESTED_NOT_AT_BOUND"),
])
def test_anything_of_ours_in_that_market_refuses(tmp_path, events, taint,
                                                 why):
    st, r = adopted_then_sold(tmp_path)
    taint(st)
    _unchanged(st, r, events, why)


def test_a_leg_our_own_fills_contributed_to_is_not_foreign(tmp_path, events):
    st, r = adopted_then_sold(tmp_path)
    st.state["adopted_unattributed"]["%s|UP" % SPORT] = "3"   # 2 are ours
    snap = copy.deepcopy(st.state)
    r.sweep()
    # not a candidate: said to the caller, nothing logged, nothing changed
    assert st.state == snap and events == [] and closures(st) == []
    assert R.close_foreign_sold_position(r, SPORT)["reason"] \
        == "NOT_WHOLLY_FOREIGN_AT_BOUND"


# --------------------------------------- 3. settlement before and after

def test_settlement_afterwards_books_nothing_for_that_market(tmp_path):
    st, r = adopted_then_sold(tmp_path)
    r.sweep()
    assert len(closures(st)) == 1
    asked = list(r.transport.asked)
    before = copy.deepcopy(st.state)
    for _ in range(3):
        r.sweep()                               # the market later settles
    assert r.transport.asked == asked           # never read again
    assert st.state == before
    assert SPORT not in (st.state.get("retired_markets") or {})
    assert SPORT not in st.markets_with_exposure()
    assert D(str(st.state.get("realized_today") or 0)) == 0


def test_settlement_of_a_row_that_was_not_closed_is_unchanged(tmp_path):
    """Same figures as a ledger that never ran the new code path."""
    st, r = adopted_then_sold(tmp_path, rows=[])     # journal shows nothing
    r.sweep()
    assert closures(st) == []
    plain = new_store(tmp_path, "plain.json")
    plain.reconcile_from_venue([held(5)], [])
    a = st.retire_settled_market(SPORT, yes_value=D(0))
    b = plain.retire_settled_market(SPORT, yes_value=D(0))
    keep = ("retired", "settlement_pnl", "up_qty", "cost_total",
            "redemption_total")
    assert {k: a[k] for k in keep} == {k: b[k] for k in keep}
    assert D(a["settlement_pnl"]) == D("-5")
    assert st.state["retired_markets"][SPORT]["pnl_provenance"] \
        == "UNKNOWN_COST_UPPER_BOUND"
    assert st.unresolved_bound()["count"] == 1        # still fails closed


# ----------------------------------- 4. idempotent, restart, reappearance

def test_applied_twice_and_after_a_restart_it_is_one_entry(tmp_path):
    st, r = adopted_then_sold(tmp_path)
    ev = AJ.closing_sale_evidence(r._account_journal.journal, SPORT,
                                  wall=NOW)
    # a restart BEFORE the closure re-derives it from the durable state
    fresh = X.InventoryStore(st.path)
    assert fresh.foreign_close_refusal(SPORT) is None
    r2 = _Runner(fresh, r._account_journal.journal)
    r2.sweep()
    assert len(closures(fresh)) == 1
    done = copy.deepcopy(fresh.state)
    # again, by every route
    r2.sweep()
    again = fresh.close_foreign_position_sold(
        SPORT, evidence=ev, market_not_terminal=True)
    assert (again["closed"], again["reason"]) == (False, "NOT_HELD")
    assert fresh.state == done
    # a restart AFTER it
    later = X.InventoryStore(st.path)
    assert later.state == done
    _Runner(later, r._account_journal.journal).sweep()
    later.reconcile_from_venue([], [])
    assert closures(later) == closures(fresh)
    assert later.state["positions"] == {}


def test_a_position_that_reappears_is_adopted_afresh(tmp_path):
    st, r = adopted_then_sold(tmp_path)
    r.sweep()
    st.reconcile_from_venue([held(3)], [])            # bought again
    assert st.state["positions"] == {"%s|UP" % SPORT: "3"}
    assert st.state["leg_cost"] == {"%s|UP" % SPORT: "3"}
    assert "%s|UP" % SPORT in st.state["leg_cost_basis_unknown"]
    assert exposure(st) == D("3")
    assert len(closures(st)) == 1                     # the entry stands
    # and the old evidence does not close the new holding
    st.reconcile_from_venue([held(3)], [])
    r.sweep()
    assert st.state["positions"] == {"%s|UP" % SPORT: "3"}


# ------------------------------------------- 5. the bot's own positions

def _own(st, market, qty="2", cost="1.00"):
    key = "%s|UP" % market
    st.state["positions"][key] = qty
    st.state.setdefault("leg_cost", {})[key] = cost
    st.state["committed"][market] = cost
    st.state.setdefault("fill_count", {})[key] = 1


def test_own_positions_the_venue_is_silent_on_are_still_kept(
        tmp_path, events):
    """The existing rule (a market the venue says nothing about is awaiting
    settlement) holds for everything that is not provably foreign: the
    bot's live window and its stale October rows alike, whatever the
    journal says about them."""
    st = new_store(tmp_path)
    _own(st, M15)
    _own(st, OLD15, qty="1.81", cost="0.90")
    st.reconcile_from_venue([held(5)], [])
    for _ in range(3):
        st.reconcile_from_venue([], [])
    assert set(st.state["foreign_position_silent"]) == {SPORT}
    j = new_journal(tmp_path, round_trip() + round_trip(market=OLD15,
                                                          tag="x"))
    r = _Runner(st, j)
    r.transport.market_slug = "cpc-btc-updown-15m-2026-12-25-1215z"
    own_before = {k: v for k, v in st.state["positions"].items()
                  if not k.startswith(SPORT)}
    r.sweep()
    assert [m for k, d in events for m in [d["market"]]] == [SPORT]
    assert {k: v for k, v in st.state["positions"].items()} == own_before
    assert st.state["committed"] == {M15: "1.00", OLD15: "0.90"}
    assert sorted(st.markets_with_exposure()) == sorted([M15, OLD15])
    for m in (M15, OLD15):
        assert R.close_foreign_sold_position(r, m)["reason"] \
            == "NOT_WHOLLY_FOREIGN_AT_BOUND"
    assert len(closures(st)) == 1


def test_a_stale_adopted_row_with_no_journal_sale_stays(tmp_path, events):
    """An adopted own-series row the venue dropped at expiry, with buys and
    no sale in the journal (or no rows at all): not closed."""
    for i, rows in enumerate(([], [trade(BL, "2", "0.40", "B9", at(90),
                                         market=OLD15)])):
        st = new_store(tmp_path, "o%d.json" % i)
        st.reconcile_from_venue([held(2, OLD15)], [])
        for _ in range(3):
            st.reconcile_from_venue([], [])
        r = _Runner(st, new_journal(tmp_path, rows, "oj%d" % i))
        r.transport.market_slug = M15
        snap = copy.deepcopy(st.state)
        r.sweep()
        assert st.state == snap and closures(st) == []
        assert exposure(st) == D("2")
        assert events[-1][0] == "L5_FOREIGN_POSITION_CLOSE_REFUSED"
        assert events[-1][1]["reason"].startswith("JOURNAL:")


# ------------------------------------------------------ 6. a partial sale

def test_a_partial_sale_is_already_reduced_by_the_existing_path(tmp_path):
    """EXISTING BEHAVIOUR, pinned and not rebuilt: when the venue REPORTS a
    smaller position the row is replaced by the venue's, at the bound, and
    the prior worst case stays as a risk floor while the basis is unknown
    (exposure is over-stated, never under-stated)."""
    st = new_store(tmp_path)
    st.reconcile_from_venue([held(5)], [])
    st.reconcile_from_venue([held(2)], [])
    assert st.state["positions"] == {"%s|UP" % SPORT: "2"}
    assert st.state["leg_cost"] == {"%s|UP" % SPORT: "2"}
    assert D(st.state["risk_floor_usd"][SPORT]) == D("5")
    assert exposure(st) == D("5")
    j = new_journal(tmp_path, round_trip(sold="3", realized="0.30"))
    rec, _ = reasons(st, j)
    assert rec["positions"]["mismatch_count"] == 0     # 2 == 5 - 3
    r = _Runner(st, j)
    r.sweep()
    assert closures(st) == [] and st.state["positions"] == {
        "%s|UP" % SPORT: "2"}
