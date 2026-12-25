"""The remaining quantity of an order that is NOT ours, on the account service.

THE DEFECT (owner's source check, 2026-12-24). The foreign branch of
`InventoryStore.reconcile_from_venue` read `remaining_qty`,
`remainingQuantity`, `qty`. A real venue row carries `quantity`,
`cumQuantity`, `leavesQuantity`, so the owner's hand-placed order in a
sports market was stored with remaining "" and
`account_wide_risk_by_market` answered FOREIGN_ORDER_UNREADABLE.

WHAT THESE PIN. The quantity now comes from the venue's own fields with its
provenance; unknown is still unreadable and never zero; the order is counted
ONCE in account-wide exposure, exactly as a readable foreign order always
was ($1 a remaining contract); and nothing about OWNERSHIP moves: it is
never in the bot's order ledger, never a working order of any lane, never
cancellable, and never in what the watchdog reads.

All ids, markets and figures here are synthetic.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import l5_live_execution as X             # noqa: E402
from src import l5_order_registry_server as REG    # noqa: E402
from src import l5_origin as OG                    # noqa: E402
from src import l5_pmus_live_runner as R           # noqa: E402

M15 = "cpc-btc-updown-15m-2026-12-25-1200z"        # the bot's own series
SPORT = "aec-nfl-aaa-bbb-2026-12-25"               # not a registered series
FVID = "ZZFOREIGN001"                              # the hand-placed order
OUR_VID = "ZZOURS000001"
OUR_COID = "l5f-" + "a" * 24


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(OG.MANUAL_ATTESTED_ENV, raising=False)
    monkeypatch.delenv(X.FOREIGN_COID_PREFIXES_ENV, raising=False)


def venue_row(quantity=None, cum=None, leaves=None, state="ORDER_STATE_NEW",
              vid=FVID, market=SPORT, **extra):
    """An order row in the venue's own shape: no client id, numeric
    quantity / cumQuantity / leavesQuantity, wrapped price."""
    row = {"id": vid, "marketSlug": market, "side": "ORDER_SIDE_BUY",
           "state": state, "price": {"value": "0.40", "currency": "USD"},
           "avgPx": {"value": "0"}, "manualOrderIndicator":
           "MANUAL_ORDER_INDICATOR_MANUAL"}
    for k, v in (("quantity", quantity), ("cumQuantity", cum),
                 ("leavesQuantity", leaves)):
        if v is not None:
            row[k] = v
    row.update(extra)
    return row


def new_store(tmp_path, name="s.json"):
    return X.InventoryStore(str(tmp_path / name))


def with_own_order(st, qty="2", price="0.50"):
    """One order the bot itself submitted and still tracks."""
    row = {"venue_order_id": OUR_VID, "client_order_id": OUR_COID,
           "market": M15, "side": "UP", "price": price, "qty": qty,
           "remaining": qty, "t": 1.0, "session_id": "s1"}
    st.state["live_orders"] = {OUR_COID: dict(row)}
    st.state["submitted"] = {OUR_COID: dict(row)}
    return {"id": OUR_VID, "marketSlug": M15, "side": "ORDER_SIDE_BUY",
            "state": "ORDER_STATE_NEW", "price": {"value": price},
            "quantity": float(qty), "cumQuantity": 0,
            "leavesQuantity": float(qty)}


def foreign(st):
    (row,) = st.state["foreign_orders"].values()
    return row


def reconcile(st, rows):
    return st.reconcile_from_venue([], rows)


# ------------------------------------------------------- 0. the defect

def test_the_defect_the_old_read_saw_nothing_in_a_real_venue_row():
    """The expression the foreign branch used, against the venue's shape."""
    o = venue_row(quantity=5, cum=0, leaves=5)
    assert str(o.get("remaining_qty", o.get(
        "remainingQuantity", o.get("qty", "")))) == ""
    assert X.venue_decimal("") is None            # -> FOREIGN_ORDER_UNREADABLE


# ------------------------------------------------------- 1. the pure helper

@pytest.mark.parametrize("row, want, basis", [
    # the venue's shape: unfilled, partially filled, filled
    (venue_row(5, 0, 5), "5", X.FOREIGN_QTY_LEAVES),
    (venue_row(5.0, 2.0, 3.0, state="ORDER_STATE_PARTIALLY_FILLED"), "3.0",
     X.FOREIGN_QTY_LEAVES),
    (venue_row(5, 5, 0, state="ORDER_STATE_FILLED"), "0",
     X.FOREIGN_QTY_TERMINAL),
    (venue_row(5, 0, 0, state="ORDER_STATE_CANCELED"), "0",
     X.FOREIGN_QTY_TERMINAL),
    (venue_row(5, 1, None, state="ORDER_STATE_EXPIRED"), "0",
     X.FOREIGN_QTY_TERMINAL),
    # filled by the numbers although the state has not caught up
    (venue_row(5, 5, 0), "0", X.FOREIGN_QTY_LEAVES),
    # wrapped numbers, as the venue wraps money
    (venue_row({"value": "5"}, {"value": "1"}, {"value": "4"}), "4",
     X.FOREIGN_QTY_LEAVES),
    # leaves absent: quantity - cumQuantity
    (venue_row(5, 2), "3", X.FOREIGN_QTY_DERIVED),
    # only the original quantity: a conservative UPPER BOUND
    (venue_row(5), "5", X.FOREIGN_QTY_ORIGINAL_BOUND),
    # a pending cancel has ended nothing
    (venue_row(5, 0, 5, state="ORDER_STATE_PENDING_CANCEL"), "5",
     X.FOREIGN_QTY_LEAVES),
    # legacy keys, exactly as before
    ({"remaining_qty": "0.17"}, "0.17", X.FOREIGN_QTY_LEGACY),
    ({"remainingQuantity": 4}, "4", X.FOREIGN_QTY_LEGACY),
    ({"remaining_qty": "2", "qty": "5"}, "2", X.FOREIGN_QTY_LEGACY),
    ({"remaining_qty": "0"}, "0", X.FOREIGN_QTY_LEGACY),
    ({"qty": "5"}, "5", X.FOREIGN_QTY_ORIGINAL_BOUND),
])
def test_what_the_row_states_is_read_with_its_provenance(row, want, basis):
    got = X.foreign_order_remaining(row)
    assert got["remaining"] == D(want) and got["basis"] == basis
    assert got["remaining"] >= 0


@pytest.mark.parametrize("row, want", [
    # THE DOCUMENTED CONTRADICTION: NEW, nothing filled, nothing left
    (venue_row(0.9, 0, 0), "0.9"),
    # leaves + cum far from quantity, both directions
    (venue_row(5, 1, 2, state="ORDER_STATE_PARTIALLY_FILLED"), "4"),
    (venue_row(5, 0, 7), "7"),
    # "PARTIALLY_FILLED" contains "FILLED": it is not an ended order
    (venue_row(5, 2, 0, state="ORDER_STATE_PARTIALLY_FILLED"), "3"),
    # FILLED, but the numbers say 3 are not
    (venue_row(5, 2, None, state="ORDER_STATE_FILLED"), "3"),
    # an ended state beside a stated positive remainder
    ({"remaining_qty": "5", "state": "ORDER_STATE_CANCELED"}, "5"),
    # more filled than the order's size: the original quantity bounds it
    (venue_row(5, 6), "5"),
    # nothing left, original 5, fills unstated
    (venue_row(5, None, 0, state="ORDER_STATE_PARTIALLY_FILLED"), "5"),
    # a field that is stated and cannot be read: the larger stated bound
    (venue_row(5, 1, "x"), "5"),
])
def test_contradictory_fields_take_the_larger_bound_never_the_smaller(
        row, want):
    got = X.foreign_order_remaining(row)
    assert got["basis"] == X.FOREIGN_QTY_CONTRADICTORY
    assert got["remaining"] == D(want)
    stated = [X.venue_decimal(row.get(k)) for k in X.FOREIGN_REMAINING_KEYS]
    assert all(got["remaining"] >= s for s in stated if s is not None)


@pytest.mark.parametrize("row", [
    {}, {"id": FVID, "marketSlug": SPORT, "state": "ORDER_STATE_NEW"},
    venue_row(None, 0, None),                      # only cumQuantity
    venue_row(None, None, 0),                      # leaves 0, uncorroborated
    venue_row(None, 3, 0),
    {"state": "ORDER_STATE_CANCELED"},             # a word, no number
    {"remaining_qty": ""}, {"remaining_qty": "x"}, {"remaining_qty": "-1"},
    {"remaining_qty": "NaN"}, {"leavesQuantity": "Infinity"},
    {"quantity": True}, {"quantity": -5}, None, "row", 5,
])
def test_nothing_usable_is_still_unreadable_and_never_zero(row):
    got = X.foreign_order_remaining(row)
    assert got["remaining"] is None
    assert got["basis"] == X.FOREIGN_QTY_UNREADABLE and got["why"]


def test_the_tolerance_is_the_one_the_module_already_defines():
    tol = X.QUANTITY_COHERENCE_TOLERANCE
    ok = X.foreign_order_remaining(venue_row(D("5"), D("2"), D("3") + tol))
    assert ok["basis"] == X.FOREIGN_QTY_LEAVES
    far = X.foreign_order_remaining(
        venue_row(D("5"), D("2"), D("3") + 3 * tol))
    assert far["basis"] == X.FOREIGN_QTY_CONTRADICTORY


# ------------------------------------- 2. reconcile + the exposure reader

def test_the_real_shape_is_readable_and_counted_once(tmp_path):
    st = new_store(tmp_path)
    reconcile(st, [venue_row(5, 0, 5)])
    f = foreign(st)
    assert f["remaining"] == "5"
    assert f["remaining_basis"] == X.FOREIGN_QTY_LEAVES
    assert f["remaining_from"] == X.FOREIGN_QTY_FROM_LIST
    assert f["foreign_because"] == "MARKET_SERIES"
    risk = st.account_wide_risk_by_market()
    assert risk["ok"] is True
    # as a readable foreign order was always charged: $1 a contract
    assert risk["foreign_orders_usd"] == "5"
    assert risk["risk_by_market"] == {SPORT: D("5")}
    assert risk["foreign_orders_usd_by_remaining_basis"] == {
        X.FOREIGN_QTY_LEAVES: "5"}
    assert D(risk["total_usd"]) == D("5")


@pytest.mark.parametrize("row, remaining", [
    (venue_row(5, 0, 5), "5"),
    (venue_row(5, 2, 3, state="ORDER_STATE_PARTIALLY_FILLED"), "3"),
    (venue_row(5, 5, 0, state="ORDER_STATE_FILLED"), "0"),
    (venue_row(5), "5"),
    (venue_row(0.9, 0, 0), "0.9"),
    (dict(venue_row(), remaining_qty="1.5"), "1.5"),
])
def test_account_wide_risk_is_conserved(tmp_path, row, remaining):
    """total == the bot's own exposure + the foreign order's charge, once."""
    alone = new_store(tmp_path, "a.json")
    mine = with_own_order(alone)
    reconcile(alone, [mine])
    bot = alone.account_wide_risk_by_market()
    assert bot["ok"] and bot["foreign_orders_usd"] == "0"

    st = new_store(tmp_path, "b.json")
    mine = with_own_order(st)
    reconcile(st, [mine, row])
    risk = st.account_wide_risk_by_market()
    charge = D(remaining) * X.UNKNOWN_PRICE_WORST_CASE
    assert risk["ok"] is True
    assert D(risk["foreign_orders_usd"]) == charge
    assert D(risk["total_usd"]) == D(bot["total_usd"]) + charge
    assert risk["risk_by_market"][M15] == bot["risk_by_market"][M15]
    # never LOWER than the row's own explicit statement of what is left
    if row.get("leavesQuantity") is not None:
        assert D(risk["foreign_orders_usd"]) >= D(str(row["leavesQuantity"]))


def test_missing_quantity_is_still_foreign_order_unreadable(tmp_path):
    st = new_store(tmp_path)
    reconcile(st, [venue_row()])
    f = foreign(st)
    assert f["remaining"] == "" and f["remaining_why"]
    assert f["remaining_basis"] == X.FOREIGN_QTY_UNREADABLE
    risk = st.account_wide_risk_by_market()
    assert risk["ok"] is False
    assert risk["reason"].startswith("FOREIGN_ORDER_UNREADABLE:")


def test_legacy_rows_store_exactly_what_they_did(tmp_path):
    st = new_store(tmp_path)
    reconcile(st, [{"id": FVID, "market": SPORT, "side": "UP",
                    "price": "0.4", "qty": "0.17", "remaining_qty": "0.17"}])
    assert foreign(st)["remaining"] == "0.17"
    risk = st.account_wide_risk_by_market()
    assert risk["foreign_orders_usd"] == "0.17"
    assert risk["foreign_orders_usd_by_origin"] == {"UNKNOWN": "0.17"}


def test_cancel_race_the_list_still_shows_an_order_that_has_ended(tmp_path):
    """No detail read is made for a row that states its quantity, so a
    stale list row is charged in full until the list drops it."""
    st = new_store(tmp_path)
    reads = []
    st.foreign_order_reader = lambda vid: reads.append(vid) or venue_row(
        5, 0, 0, state="ORDER_STATE_CANCELED")
    reconcile(st, [venue_row(5, 0, 5)])
    assert reads == []
    assert st.account_wide_risk_by_market()["foreign_orders_usd"] == "5"
    reconcile(st, [])
    assert st.state["foreign_orders"] == {}
    assert st.account_wide_risk_by_market()["foreign_orders_usd"] == "0"


def test_restart_gives_the_same_answer(tmp_path):
    rows = [venue_row(5, 2, 3, state="ORDER_STATE_PARTIALLY_FILLED")]
    a = new_store(tmp_path, "a.json")
    reconcile(a, rows)
    a.save()
    first = a.account_wide_risk_by_market()
    # the same file, loaded by a fresh process
    b = X.InventoryStore(a.path)
    assert b.account_wide_risk_by_market() == first
    # and a fresh store shown the same venue rows
    c = new_store(tmp_path, "c.json")
    reconcile(c, copy.deepcopy(rows))
    assert c.account_wide_risk_by_market() == first
    assert c.state["foreign_orders"] == a.state["foreign_orders"]


# --------------------------------------------- 3. the bounded detail read

def test_detail_read_only_when_the_list_row_states_nothing(tmp_path):
    st = new_store(tmp_path)
    reads = []

    def reader(vid):
        reads.append(vid)
        return venue_row(5, 1, 4, state="ORDER_STATE_PARTIALLY_FILLED")
    st.foreign_order_reader = reader
    reconcile(st, [venue_row()])
    assert reads == [FVID]
    f = foreign(st)
    assert f["remaining"] == "4"
    assert f["remaining_from"] == X.FOREIGN_QTY_FROM_DETAIL
    assert f["remaining_basis"] == X.FOREIGN_QTY_LEAVES
    assert st.account_wide_risk_by_market()["foreign_orders_usd"] == "4"


def test_terminal_detail_against_a_stale_list_row(tmp_path):
    st = new_store(tmp_path)
    st.foreign_order_reader = lambda vid: venue_row(
        5, 0, 0, state="ORDER_STATE_CANCELED")
    reconcile(st, [venue_row()])
    f = foreign(st)
    assert f["remaining"] == "0"
    assert f["remaining_basis"] == X.FOREIGN_QTY_TERMINAL
    assert f["remaining_from"] == X.FOREIGN_QTY_FROM_DETAIL
    risk = st.account_wide_risk_by_market()
    assert risk["ok"] and risk["foreign_orders_usd"] == "0"


def _raises(vid):
    raise TimeoutError("venue")


@pytest.mark.parametrize("reader, why", [
    (_raises, "ORDER_READ_FAILED:TimeoutError"),
    (lambda vid: None, "ORDER_READ_NOT_A_ROW"),
    (lambda vid: {}, "ORDER_READ_NOT_A_ROW"),
    (lambda vid: venue_row(5, 0, 5, vid="ZZOTHER00001"),
     "ORDER_READ_ID_MISMATCH"),
    (lambda vid: {"quantity": 5, "leavesQuantity": 5},
     "ORDER_READ_ID_UNSTATED"),
    (lambda vid: venue_row(5, 0, 5, market=M15),
     "ORDER_READ_MARKET_MISMATCH"),
    (lambda vid: venue_row(), "NO_QUANTITY_FIELD_STATED"),
    (lambda vid: venue_row(None, None, 0), "LEAVES_ZERO_NOT_CORROBORATED"),
])
def test_a_detail_read_that_fails_leaves_it_unreadable(tmp_path, reader, why):
    st = new_store(tmp_path)
    st.foreign_order_reader = reader
    out = reconcile(st, [venue_row()])
    assert isinstance(out, dict)                   # the reconcile survived
    f = foreign(st)
    assert f["remaining"] == "" and f["remaining_lookup"] == why
    assert st.account_wide_risk_by_market()["reason"].startswith(
        "FOREIGN_ORDER_UNREADABLE:")


def test_detail_reads_are_bounded_and_never_made_for_our_own_orders(tmp_path):
    st = new_store(tmp_path)
    mine = with_own_order(st)
    for k in ("quantity", "cumQuantity", "leavesQuantity"):
        mine.pop(k)                                # ours, and unreadable too
    reads = []
    st.foreign_order_reader = lambda vid: reads.append(vid) or venue_row(
        1, 0, 1, vid=vid)
    n = X.FOREIGN_QTY_LOOKUP_MAX + 3
    rows = [venue_row(vid="ZZF%09d" % i) for i in range(n)]
    reconcile(st, [mine] + rows)
    assert len(reads) == X.FOREIGN_QTY_LOOKUP_MAX
    assert OUR_VID not in reads
    left = [f for f in st.state["foreign_orders"].values()
            if f["remaining"] == ""]
    assert len(left) == 3 and all(
        f["remaining_lookup"] == "LOOKUP_BUDGET_EXHAUSTED" for f in left)
    assert st.account_wide_risk_by_market()["ok"] is False


def test_no_reader_means_no_read_and_the_store_defaults_to_none(tmp_path):
    st = new_store(tmp_path)
    assert st.foreign_order_reader is None
    reconcile(st, [venue_row()])
    assert foreign(st)["remaining_lookup"] is None


class _Transport:
    armed = False
    market_slug = M15
    limiter = None

    def __init__(self, rows, detail=None):
        self.rows, self.detail = rows, detail or {}
        self.calls = []

    def positions(self):
        self.calls.append("positions")
        return []

    def open_orders(self):
        self.calls.append("open_orders")
        return list(self.rows)

    def order(self, vid):
        self.calls.append("order:%s" % vid)
        return self.detail[vid]

    def cancel(self, vid, **kw):
        self.calls.append("cancel:%s" % vid)

    def submit(self, *a, **kw):
        self.calls.append("submit")


class _Runner:
    reconcile_if_needed = R.Runner.reconcile_if_needed
    account_exposure_lines = R.Runner.account_exposure_lines
    origin_line = R.Runner.origin_line

    def __init__(self, store, transport, cap="3.00"):
        self.store, self.transport = store, transport
        self.reconciled, self.last_reconcile_t = False, 0.0
        self.last_progress_t = 0.0
        self.limits = SimpleNamespace(max_total_exposure_usd=D(cap),
                                      max_usd_per_market=D("5"))

    def orders_stalled_for_s(self, now):
        return 0.0


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(R, "emit", lambda k, d: None)
    monkeypatch.setattr(R, "journal_mismatch_reconcile_due",
                        lambda *a, **k: False)


def test_the_runner_wires_the_transports_read_only_get(tmp_path, quiet):
    st = new_store(tmp_path)
    t = _Transport([venue_row()], {FVID: venue_row(5, 0, 5)})
    r = _Runner(st, t)
    r.reconcile_if_needed(1000.0)
    assert r.reconciled is True
    assert t.calls == ["positions", "open_orders", "order:%s" % FVID]
    assert foreign(st)["remaining"] == "5"
    # and a row the list already states costs no extra request
    t2 = _Transport([venue_row(5, 0, 5)])
    r2 = _Runner(new_store(tmp_path, "b.json"), t2)
    r2.reconcile_if_needed(1000.0)
    assert t2.calls == ["positions", "open_orders"]


# ------------------------------------------------- 4. manual isolation

def _both(tmp_path, frow, name="s.json"):
    st = new_store(tmp_path, name)
    mine = with_own_order(st)
    reconcile(st, [mine, frow])
    return st


@pytest.mark.parametrize("frow", [venue_row(5, 0, 5), venue_row()],
                         ids=["readable", "unreadable"])
def test_a_foreign_order_is_never_in_the_bots_books(tmp_path, frow):
    st = _both(tmp_path, frow)
    assert list(st.live_orders()) == [OUR_COID]
    assert st.live_order_count() == 1
    assert st.still_fillable_order_count() == 1
    assert st.owns_venue_order_id(FVID) is False
    assert st.owns_venue_order_id(OUR_VID) is True
    assert st.adopted_not_ours(FVID) is False      # not even adopted
    assert X.tracked_coid_for_venue_order(FVID, st.state) is None
    for book in ("live_orders", "submitted", "pending_terminal",
                 "quarantine", X.VENUE_ORDER_LINK):
        assert FVID not in json.dumps(st.state.get(book) or {}, default=str)
    assert SPORT not in st.outstanding_by_market()


@pytest.mark.parametrize("frow", [venue_row(5, 0, 5), venue_row()],
                         ids=["readable", "unreadable"])
def test_the_real_cancel_path_never_names_it(tmp_path, frow):
    st = _both(tmp_path, frow)
    t = _Transport([], {OUR_VID: {
        "id": OUR_VID, "state": "ORDER_STATE_CANCELED", "quantity": 2,
        "cumQuantity": 0, "leavesQuantity": 0, "avgPx": {"value": "0"}}})
    out = X.deadman(st, t, reason="test", verify_sleeper=lambda s: None)
    assert "cancel:%s" % OUR_VID in t.calls
    assert not [c for c in t.calls if FVID in c]
    assert FVID not in json.dumps(out, default=str)
    # and asked for by name, it is still not cancelled
    t2 = _Transport([], {})
    X.deadman(st, t2, reason="test", only=[FVID],
              verify_sleeper=lambda s: None)
    assert t2.calls == []


def _owned(doc):
    return {k: v for k, v in doc.items() if k != "as_of_utc"}


def test_what_the_watchdog_reads_is_identical_with_and_without_it(tmp_path):
    """The registry is the claim the watchdog cancels on. A foreign order,
    readable or not, changes not one byte of it."""
    none = new_store(tmp_path, "n.json")
    reconcile(none, [with_own_order(none)])
    want = _owned(REG.registry(none))
    assert [o["venue_order_id"] for o in want["orders"]] == [OUR_VID]
    assert want["adopted_not_ours"] == []
    for i, frow in enumerate([venue_row(5, 0, 5), venue_row(),
                              venue_row(0.9, 0, 0), venue_row(5)]):
        st = _both(tmp_path, frow, "f%d.json" % i)
        got = _owned(REG.registry(st))
        assert got == want
        assert FVID not in json.dumps(got, default=str)
        # every owned-order book is byte-identical too
        for book in ("live_orders", "submitted", "pending_terminal",
                     "quarantine", X.VENUE_ORDER_LINK):
            assert st.state.get(book) == none.state.get(book)


def test_before_and_after_the_fix_the_ownership_output_is_the_same(tmp_path):
    """`foreign_orders` is the only thing the fix writes. With that entry
    put back to what the old read stored (""), every ownership answer and
    the registry are unchanged."""
    st = _both(tmp_path, venue_row(5, 0, 5))
    after = (_owned(REG.registry(st)), st.live_orders(),
             st.still_fillable_order_count(), st.owns_venue_order_id(FVID))
    old = copy.deepcopy(st.state)
    for f in old["foreign_orders"].values():
        f["remaining"] = ""
        for k in [k for k in f if k.startswith("remaining_")] \
                + ["origin_evidence"]:
            f.pop(k)
    st.state = old
    before = (_owned(REG.registry(st)), st.live_orders(),
              st.still_fillable_order_count(), st.owns_venue_order_id(FVID))
    assert before == after


# ------------------------------------------------- 5. origin and attestation

def test_origin_is_unknown_until_the_owner_attests_the_market(
        tmp_path, monkeypatch):
    st = new_store(tmp_path)
    reconcile(st, [venue_row(5, 0, 5)])
    assert foreign(st)["origin"] == OG.UNKNOWN
    assert foreign(st)["origin_evidence"] == "NOT_TRACKED_BY_THIS_LEDGER"
    unlabelled = st.account_wide_risk_by_market()

    monkeypatch.setenv(OG.MANUAL_ATTESTED_ENV, SPORT)
    reconcile(st, [venue_row(5, 0, 5)])
    assert foreign(st)["origin"] == OG.MANUAL
    assert foreign(st)["origin_evidence"] == "OWNER_ATTESTED_MARKET"
    labelled = st.account_wide_risk_by_market()
    # a label: the same dollars, under another name
    assert labelled["foreign_orders_usd_by_origin"] == {"MANUAL": "5"}
    assert unlabelled["foreign_orders_usd_by_origin"] == {"UNKNOWN": "5"}
    for k in ("total_usd", "foreign_orders_usd", "risk_by_market"):
        assert labelled[k] == unlabelled[k]


def test_attestation_supplies_no_quantity_and_no_cost(tmp_path, monkeypatch):
    monkeypatch.setenv(OG.MANUAL_ATTESTED_ENV, SPORT)
    st = new_store(tmp_path)
    reconcile(st, [venue_row()])
    f = foreign(st)
    assert f["origin"] == OG.MANUAL and f["remaining"] == ""
    assert st.account_wide_risk_by_market()["ok"] is False
    assert "price" not in f and "cost" not in f


def test_attestation_never_overrides_a_registered_strategys_id(
        tmp_path, monkeypatch):
    m5 = "cpc-btc-updown-5m-2026-12-25-1200z"
    monkeypatch.setenv(OG.MANUAL_ATTESTED_ENV, m5)
    st = new_store(tmp_path)
    reconcile(st, [dict(venue_row(1, 0, 1, market=m5),
                        clientOrderId="b5m-" + "9" * 24)])
    assert foreign(st)["origin"] == OG.BTC5M
    assert foreign(st)["origin_evidence"] == "CLIENT_ID_PREFIX"


def test_a_tracked_bot_order_in_an_attested_market_stays_the_bots(
        tmp_path, monkeypatch):
    monkeypatch.setenv(OG.MANUAL_ATTESTED_ENV, "%s,%s" % (M15, SPORT))
    st = _both(tmp_path, venue_row(5, 0, 5))
    assert list(st.live_orders()) == [OUR_COID]
    assert st.live_orders()[OUR_COID]["adopted"] is False
    assert st.owns_venue_order_id(OUR_VID) is True
    assert [f["market"] for f in st.state["foreign_orders"].values()] \
        == [SPORT]
    assert [o["venue_order_id"] for o in REG.registry(st)["orders"]] \
        == [OUR_VID]


# --------------------------- 6. what the readers answer once it is readable

@pytest.mark.parametrize("resting, total, capacity", [
    (1, "6", "-3.00"), (3, "8", "-5.00"), (5, "10", "-7.00")])
def test_a_5_contract_position_plus_a_resting_order_against_a_3_usd_ceiling(
        tmp_path, quiet, resting, total, capacity):
    """REPORTED, NOT CHANGED. A foreign position is adopted at $1 a
    contract and the resting order is charged $1 a remaining contract, so
    the reader answers with a NUMBER -- and that number is over a $3
    ceiling before the order is counted at all. The service's own
    submission check then refuses MAX_TOTAL_EXPOSURE."""
    st = new_store(tmp_path)
    r = _Runner(st, _Transport([venue_row(resting, 0, resting)]), cap="3.00")
    st.adopt_venue_position(SPORT, {"%s|UP" % SPORT: "5"}, why="test")
    st.reconcile_from_venue(
        [], [venue_row(resting, 0, resting)])
    risk = st.account_wide_risk_by_market()
    assert risk["ok"] is True and D(risk["total_usd"]) == D(total)
    assert D(risk["foreign_orders_usd"]) == D(resting)
    lines = r.account_exposure_lines()
    assert lines["ok"] is True
    assert D(lines["capacity_usd"]) == D(capacity)
    limits = X.SafetyLimits(max_total_exposure_usd=D("3.00"),
                            max_usd_per_market=D("100"))
    more = st.account_wide_risk_by_market(
        extra_market=M15, extra_side="UP", extra_qty=D("0.5"),
        extra_price=D("0.50"))
    assert limits.refuse(
        market=M15, price=D("0.50"), qty=D("0.5"), open_markets=[],
        committed_by_market={}, outstanding_by_market={},
        live_order_count=0, realized_today=D(0), residual_after=D(0),
        orders_uncertain=None,
        risk_by_market=more["risk_by_market"]) == "MAX_TOTAL_EXPOSURE"
    # the order alone, with no position, is inside the ceiling up to 3
    alone = new_store(tmp_path, "o.json")
    reconcile(alone, [venue_row(resting, 0, resting)])
    assert (D(alone.account_wide_risk_by_market()["total_usd"])
            <= D("3.00")) is (resting <= 3)


def test_the_published_origin_view_still_names_it_foreign(tmp_path, quiet):
    st = new_store(tmp_path)
    r = _Runner(st, _Transport([]))
    reconcile(st, [venue_row(5, 0, 5)])
    line = r.origin_line()
    assert line["ok"] is True
    (row,) = line["foreign_orders"].values()
    assert row == {"origin": OG.UNKNOWN, "market": SPORT, "remaining": "5"}
