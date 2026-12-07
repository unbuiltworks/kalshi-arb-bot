"""The venue-cash rebase must not un-book corrections it already contains.

LIVE 2026-12-07, deployment f4e17237 (release 8b13e56f): the rebase
venue-cash-measured-20261207 applied (-74.2515). Within a minute the venue
cost attestation step called repair_round_trips_inside_cash_anchor(), which
measured "inside the cash anchor" from the NEWEST rebase time and so reversed
every VENUE_ATTESTED_ROUND_TRIP correction whose row settled before it: five
markets went back to their $1/share bounds, -457.03, total -531.2815,
lifetime basis unreconciled; counters attested 221->216, still_upper_bound
57->62, ROUND_TRIP:SETTLED_BEFORE_THE_LAST_REBASE 1->6.

Those corrections EXISTED when the rebase was applied, so the rebase's
cash-measured figure already replaced the total that held them. Only a
correction posted AFTER the newest rebase, for a row settled before it, is
reversed (the original 2026-11-26 semantics for the 2026-11-16 anchor).

Records: market keys, quantities and the duke-uconn result (469 DOWN at the
$1 bound, venue realizedPnl -20.63) and the radtur-andche result (+0.49 on
2.1 UP) are from the production L5_COST_BASIS_AUDIT lines of f4e17237 and
the heartbeat of 7026794a. The other three deltas are not on the log tape
(the heartbeat's accounting field is reduced); they are set so the five sum
to the observed -457.03. The production byte copy is the authority: see
scripts/l5_rehearse_venue_cash_rebase_v2.py.
"""
from __future__ import annotations

import copy
import datetime as dt
import os
import subprocess
import importlib.util
from decimal import Decimal as D

import pytest

from src import l5_live_execution as LX
from src import l5_pmus_live_runner as R
from src import l5_venue_cost_attestation as VCA
from tests.test_l5_venue_cash_rebase_release import _runner, _T

ID = "venue-cash-measured-20261207"
PRIOR = {"t": "2026-11-16T00:58:25.162832+00:00", "reason": "r",
         "superseded_realized_today": "19.96", "attributed": "0",
         "unattributed": "0", "cash_delta": "0",
         "id": "residual-zeroing-20261116"}
PRIOR_ANCHOR = {"at_read_utc": "2026-11-16T00:11:52Z",
                "at_read_balance": "338.3456"}

#: market, side, qty, bound pnl, venue-measured pnl, settled, posted
FIVE = [
    ("aec-cbb-duke-uconn-2026-11-25", "DOWN", "469", "-469", "-20.63",
     "2026-11-26T03:00:00+00:00", "2026-11-26T21:00:00+00:00"),
    ("aec-nhl-veg-edm-2026-11-24", "UP", "4", "-4", "-1.00",
     "2026-11-25T04:00:00+00:00", "2026-11-27T10:00:00+00:00"),
    ("aec-atp-radtur-andche-2026-11-30", "UP", "2.1", "-2.10", "0.49",
     "2026-12-01T21:30:00+00:00", "2026-12-02T10:00:00+00:00"),
    ("aec-cs2-nti-dnt-2026-12-01", "DOWN", "3", "-3", "-0.93",
     "2026-12-01T22:00:00+00:00", "2026-12-02T11:00:00+00:00"),
    ("aec-testcr-afg-zim-2026-11-13", "UP", "1", "-1", "0",
     "2026-11-17T00:00:00+00:00", "2026-11-27T12:00:00+00:00"),
]
FILLER = "aec-nba-other-results-2026-11-20"
FILLER_PNL = D("-57.3651")
DUKE_MIA = "aec-cfb-duke-mia-2026-11-14"


def _delta(f):
    return D(f[4]) - D(f[3])


def test_the_five_deltas_are_the_observed_reversal():
    assert sum((_delta(f) for f in FIVE), D(0)) == D("457.03")
    assert _delta(FIVE[0]) == D("448.37")
    assert D("-74.2515") - D("457.03") == D("-531.2815")


def _attested_row(m, side, qty, bound, new, settled, posted):
    old = {"t": settled, "settlement_pnl": bound, "yes_value": (
        "1" if side == "DOWN" else "0"),
        "up_qty": qty if side == "UP" else "0",
        "dn_qty": qty if side == "DOWN" else "0",
        "pnl_provenance": "UNKNOWN_COST_UPPER_BOUND",
        "unverified_cost_basis_keys": ["%s|%s" % (m, side)]}
    row = dict(old)
    row.update({"cost_superseded": dict(old), "settlement_pnl": new,
                "pnl_provenance": LX.InventoryStore.VENUE_ATTESTED_COST,
                "cost_provenance": LX.InventoryStore.VENUE_ATTESTED_COST,
                "cost_corrected_at": posted,
                "cost_correction_id": "venue-round-trip|" + m,
                "venue_qty_form": LX.InventoryStore.ROUND_TRIP_FORM})
    rec = {"id": "venue-round-trip|" + m, "kind": "VENUE_ATTESTED_ROUND_TRIP",
           "key": "%s|MARKET" % m, "market": m, "side": "BOTH", "t": posted,
           "settled_at": settled, "settlement_utc_day": settled[:10],
           "old_pnl": bound, "new_pnl": new, "delta": str(D(new) - D(bound)),
           "unknown_basis_keys_cleared": ["%s|%s" % (m, side)],
           "inside_cash_anchor": False,
           "lifetime_delta": str(D(new) - D(bound))}
    return row, rec


@pytest.fixture(autouse=True)
def _fresh_refusals():
    R._REBASE_CASH_REFUSALS_SEEN.clear()
    yield
    R._REBASE_CASH_REFUSALS_SEEN.clear()


@pytest.fixture
def prod(tmp_path):
    """The production shape at a9bd0f14 before the cash read: re-anchored
    2026-11-16, the five round trips corrected since, -79.4351 booked,
    lifetime basis reconciled, duke-mia's 2026-11-26 reversal on record."""
    s = LX.InventoryStore(os.path.join(str(tmp_path), "inventory.json"))
    s.state["accounting_rebase_log"] = [dict(PRIOR)]
    s.state["cash_anchor"] = dict(PRIOR_ANCHOR)
    rows, recs, book = {}, [], {}
    for f in FIVE:
        row, rec = _attested_row(*f)
        rows[f[0]] = row
        recs.append(rec)
        book[f[0]] = {"status": "CORRECTED", "t": f[6],
                      "correction_id": rec["id"], "delta": rec["delta"]}
    rows[FILLER] = {"t": "2026-11-20T03:00:00+00:00",
                    "settlement_pnl": str(FILLER_PNL)}
    # the original anchor's own repair, already done on 2026-11-26
    rows[DUKE_MIA] = {"t": "2026-11-14T23:00:00+00:00",
                      "settlement_pnl": "-5",
                      "pnl_provenance": "UNKNOWN_COST_UPPER_BOUND"}
    recs.insert(0, {"id": "venue-round-trip|" + DUKE_MIA,
                    "kind": "VENUE_ATTESTED_ROUND_TRIP", "market": DUKE_MIA,
                    "t": "2026-11-26T17:00:00+00:00",
                    "settled_at": "2026-11-14T23:00:00+00:00",
                    "delta": "5.10", "inside_cash_anchor": True,
                    "lifetime_delta": "0",
                    "reversed_inside_cash_anchor":
                        "2026-11-26T18:00:00+00:00"})
    s.state["retired_markets"] = rows
    s.state["cost_basis_corrections"] = recs
    s.state[s.VENUE_ATTEST_STATE_KEY] = {"markets": book}
    s.state["realized_attributed"] = "-79.4351"
    s.state["realized_unattributed"] = "0"
    s.state["realized_today"] = "-79.4351"
    s.save()
    assert s.realized_today() == D("-79.4351")
    assert s.lifetime_basis()["reconciled"] is True
    # at a9bd0f14 the attestation pass changes nothing here
    VCA.Attestor().step(s, None, 0.0)
    assert s.realized_today() == D("-79.4351")
    return s


def _five_intact(s):
    for f in FIVE:
        row = s.state["retired_markets"][f[0]]
        assert row["settlement_pnl"] == f[4], f[0]
        assert row["pnl_provenance"] == s.VENUE_ATTESTED_COST
        rec = [r for r in s.state["cost_basis_corrections"]
               if r.get("market") == f[0]][0]
        assert "reversed_inside_cash_anchor" not in rec
        assert "%s|%s" % (f[0], f[1]) not in (
            s.state.get("leg_cost_basis_unknown") or [])
        st = s.state[s.VENUE_ATTEST_STATE_KEY]["markets"][f[0]]
        assert st["status"] == "CORRECTED"


def _boot(path):
    s = LX.InventoryStore(path)
    R.rebase_contaminated_accounting(s)               # boot: applies nothing
    return s


def test_f4e17237_cash_read_then_attestation_keeps_the_five(prod):
    """FAILS on 8b13e56f (-531.2815, unreconciled); passes on the fix."""
    _runner(prod).refresh_available_cash(_T(293.4641), 1000.0)
    assert prod.realized_today() == D("-74.2515")
    a = VCA.Attestor()
    for i in range(5):
        a.step(prod, None, float(i))
        assert prod.realized_today() == D("-74.2515"), i
    _five_intact(prod)
    lb = prod.lifetime_basis()
    assert lb["reconciled"] is True and lb["rows"] == 0
    assert lb["lifetime_realized_usd"] == "-74.2515"
    assert prod.unresolved_bound()["count"] == 0
    assert D(prod.state["realized_unattributed"]) == 0
    assert prod.realized_current_utc_day() is not None


def test_repeated_boots_reload_and_cash_reads_apply_once(prod):
    path = prod.path
    for n in range(4):
        s = _boot(path)
        _runner(s).refresh_available_cash(_T(293.4641), 1000.0 + n)
        for i in range(3):
            VCA.Attestor().step(s, None, float(i))
        assert s.realized_today() == D("-74.2515")
        assert [r.get("id") for r in s.state["accounting_rebase_log"]] \
            == ["residual-zeroing-20261116", ID]
    s = LX.InventoryStore(path)
    assert s.repair_round_trips_inside_cash_anchor() == []
    _five_intact(s)
    assert s.lifetime_basis()["reconciled"] is True


def test_a_disagreeing_read_leaves_the_booked_figure_and_the_five(prod):
    _runner(prod).refresh_available_cash(_T(293.4541), 1000.0)
    VCA.Attestor().step(prod, None, 0.0)
    assert prod.realized_today() == D("-79.4351")
    _five_intact(prod)
    assert prod.lifetime_basis()["reconciled"] is True


def test_a_correction_posted_after_the_new_rebase_is_still_reversed(prod):
    """Genuine later corrections keep the original semantics: a round trip
    settled before the newest rebase but restated after it is reversed."""
    _runner(prod).refresh_available_cash(_T(293.4641), 1000.0)
    m = "aec-nba-late-restate-2026-12-03"
    later = (dt.datetime.now(dt.timezone.utc)
             + dt.timedelta(seconds=5)).isoformat()
    row, rec = _attested_row(m, "UP", "5", "-5", "0.10",
                             "2026-12-03T23:00:00+00:00", later)
    prod.state["retired_markets"][m] = row
    prod.state["cost_basis_corrections"].append(rec)
    prod.state["realized_attributed"] = str(
        D(prod.state["realized_attributed"]) + D("5.10"))
    prod.state["realized_today"] = str(
        D(prod.state["realized_today"]) + D("5.10"))
    prod.save()
    assert prod.lifetime_basis()["reconciled"] is False
    out = prod.repair_round_trips_inside_cash_anchor()
    assert [o["market"] for o in out] == [m]
    assert prod.realized_today() == D("-74.2515")
    assert prod.lifetime_basis()["reconciled"] is True
    _five_intact(prod)
    assert prod.repair_round_trips_inside_cash_anchor() == []


def test_a_correction_settled_after_the_newest_rebase_is_kept(prod):
    _runner(prod).refresh_available_cash(_T(293.4641), 1000.0)
    m = "aec-nba-after-2030-01-01"
    row, rec = _attested_row(m, "UP", "5", "-5", "0.10",
                             "2030-01-01T00:00:00+00:00",
                             "2030-01-02T00:00:00+00:00")
    prod.state["retired_markets"][m] = row
    prod.state["cost_basis_corrections"].append(rec)
    assert prod.repair_round_trips_inside_cash_anchor() == []


def test_an_unreadable_posting_time_reverses_nothing(prod):
    _runner(prod).refresh_available_cash(_T(293.4641), 1000.0)
    for r in prod.state["cost_basis_corrections"]:
        r["t"] = "not-a-time"
    assert prod.repair_round_trips_inside_cash_anchor() == []
    assert prod.realized_today() == D("-74.2515")


# ----------------------------------------------- both lanes' risk readers

def test_sports_ledger_figure_after_the_fix(prod):
    _runner(prod).refresh_available_cash(_T(293.4641), 1000.0)
    VCA.Attestor().step(prod, None, 0.0)
    u = prod.unresolved_bound()
    assert D(u["confirmed_realized_usd"]) == D("-74.2515")
    ceiling = D("85")
    assert ceiling + prod.realized_today() == D("10.7485")


def _canonical_module():
    """src/l5_account_canonical.py as the BTC5m lane runs it (57988e3b)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        src = subprocess.run(
            ["git", "-C", root, "show", "57988e3b:src/l5_account_canonical.py"],
            capture_output=True, check=True, timeout=20).stdout
    except Exception:                                      # noqa: BLE001
        return None
    spec = importlib.util.spec_from_loader("l5_account_canonical_57988e3b",
                                           loader=None)
    mod = importlib.util.module_from_spec(spec)
    exec(compile(src, "l5_account_canonical@57988e3b", "exec"), mod.__dict__)
    return mod


def test_btc5m_canonical_reader_sees_the_reconciled_anchor(prod):
    mod = _canonical_module()
    if mod is None:
        pytest.skip("57988e3b not in this checkout")
    _runner(prod).refresh_available_cash(_T(293.4641), 1000.0)
    VCA.Attestor().step(prod, None, 0.0)
    lb = prod.lifetime_basis()
    risk = {"readable": True,
            "lifetime_realized_usd": str(prod.realized_today()),
            "cumulative_loss_ceiling_usd": "85", "lifetime_basis": lb,
            "venue_basis": {"state": mod.VENUE_REPORT, "summary": {
                "downward_adjustment_usd": "0",
                "upward_difference_pending_usd": "0"}}}
    out = mod.canonical_lifetime(
        risk, lanes={"btc5m": {"basis": mod.BASES[0] if isinstance(
            mod.BASES, (list, tuple)) else sorted(mod.BASES)[0],
            "by_market": {}}},
        expected_anchor_utc=lb["rebased_at_utc"])
    assert out["ok"] is True, out
    assert D(out["lifetime_usd"]) == D("-74.2515")
    assert out["anchor"]["basis_reconciled"] is True
    assert D(out["room_usd"]) == D("10.7485")


# ------------------------------- every other correction kind, and scope

OTHER_KINDS = [("VENUE_ATTESTED_MARKET_COST", None),
               ("VENUE_ATTESTED_MARKET_COST",
                LX.InventoryStore.VENUE_SUPERSET_FORM),
               ("SIBLING_FEED_SETTLEMENT_VENUE_CONFIRMED", None),
               ("COST_BASIS_CORRECTION", None)]


def test_no_correction_kind_is_reversed_by_the_rebase(prod):
    """Gate-study check: the -457.03 was the five round trips only, and no
    other correction kind (market cost, superset, sibling feed, plain cost
    basis) is touched before or after the rebase."""
    for i, (kind, form) in enumerate(OTHER_KINDS):
        m = "aec-other-kind-%d-2026-11-28" % i
        row, rec = _attested_row(m, "UP", "2", "-2", "-0.50",
                                 "2026-11-28T03:00:00+00:00",
                                 "2026-11-29T03:00:00+00:00")
        rec["kind"] = kind
        if form:
            rec["qty_form"] = form
        prod.state["retired_markets"][m] = row
        prod.state["cost_basis_corrections"].append(rec)
    prod.state["retired_markets"][FILLER]["settlement_pnl"] = str(
        FILLER_PNL + D("0.50") * len(OTHER_KINDS))
    prod.save()
    assert prod.lifetime_basis()["reconciled"] is True
    before = copy.deepcopy(prod.state["cost_basis_corrections"])
    _runner(prod).refresh_available_cash(_T(293.4641), 1000.0)
    for i in range(3):
        VCA.Attestor().step(prod, None, float(i))
    assert prod.state["cost_basis_corrections"] == before
    assert prod.realized_today() == D("-74.2515")
    assert prod.lifetime_basis()["reconciled"] is True
    _five_intact(prod)


def test_venue_basis_scope_restarts_at_the_new_rebase(prod):
    """Report-only. After the rebase every pre-read row is inside the
    cash-measured figure, so the report (and the BTC5m reader's
    venue_losses_ledger_lacks term) correctly stops counting them."""
    from src import l5_venue_basis_report as VBR
    sc0 = VBR.scope(prod.state)
    assert sc0["retired"]                         # rows since 2026-11-16
    _runner(prod).refresh_available_cash(_T(293.4641), 1000.0)
    sc1 = VBR.scope(prod.state)
    assert sc1["since"] == VCA.parse_time(
        prod.state["accounting_rebase_log"][-1]["t"])
    assert sc1["retired"] == {}
