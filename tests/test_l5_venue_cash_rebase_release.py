"""The venue-cash rebase (owner direction 2026-12-07, issue #251).

One entry in ACCOUNTING_REBASES replaces the lifetime figure this ledger
BOOKED since the 2026-11-16 anchor (-79.4351, part of it $1/share bounds)
with the figure the venue's cash MEASURED between two flat reads, net of
every non-trade cash row (-74.2515). The loss is carried, not zeroed, and
the entry is held until a live cash read still equals its anchor balance.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import types
from decimal import Decimal as D

import pytest

from src import l5_live_execution as LX
from src import l5_pmus_live_runner as R

ID = "venue-cash-measured-20261207"
SHA = "1c7664d6aa135c7b1f94f3f5fc08fb65e74ac89dcd3b0bf3a37974a62e11cfb5"
PRIOR = {"t": "2026-11-16T00:58:25.000000+00:00", "reason": "r",
         "superseded_realized_today": "19.96", "attributed": "0",
         "unattributed": "0", "cash_delta": "0",
         "id": "residual-zeroing-20261116"}
PRIOR_ANCHOR = {"at_read_utc": "2026-11-16T00:11:52Z",
                "at_read_balance": "338.3456"}
BOUND = "aec-cs2-old-bound-2026-11-20"
MEASURED = "aec-nba-old-measured-2026-11-21"
PHANTOM = "aec-testcr-afg-zim-2026-11-13|UP"


def _spec():
    return [s for s in R.ACCOUNTING_REBASES if s["id"] == ID][0]


@pytest.fixture(autouse=True)
def _fresh_refusals():
    R._REBASE_CASH_REFUSALS_SEEN.clear()
    yield
    R._REBASE_CASH_REFUSALS_SEEN.clear()


@pytest.fixture
def store(tmp_path):
    """The shape production publishes: re-anchored 2026-11-16 at zero, rows
    retired since summing to -79.4351, one of them at the $1 bound, and a
    phantom leg still in the exposure book."""
    s = LX.InventoryStore(os.path.join(str(tmp_path), "inventory.json"))
    s.state["realized_attributed"] = "-79.4351"
    s.state["realized_unattributed"] = "0"
    s.state["cash_anchor"] = dict(PRIOR_ANCHOR)
    s.state["accounting_rebase_log"] = [dict(PRIOR)]
    s.state["retired_markets"] = {
        BOUND: {"t": "2026-11-20T03:00:00+00:00", "settlement_pnl": "-9.4351",
                "pnl_provenance": "UNKNOWN_COST_UPPER_BOUND"},
        MEASURED: {"t": "2026-11-21T03:00:00+00:00",
                   "settlement_pnl": "-70"},
    }
    s.state.setdefault("positions", {})[PHANTOM] = "1.0000"
    s.save()
    assert s.realized_today() == D("-79.4351")
    return s


# ------------------------------------------------------------ the entry

def test_the_entry_is_the_proposal_the_owner_was_shown():
    spec = _spec()
    plain = {k: (str(v) if isinstance(v, D) else v) for k, v in spec.items()}
    blob = json.dumps(plain, sort_keys=True, separators=(",", ":"))
    assert hashlib.sha256(blob.encode()).hexdigest() == SHA


def test_the_figure_is_the_balance_change_less_every_non_trade_row():
    a = _spec()["anchor"]
    flows = {k: D(v) for k, v in
             a["non_trade_flows_between_reads_usd"].items()}
    change = D(a["at_read_balance"]) - D(a["prior_anchor_balance"])
    assert change == D("-44.8815")
    assert sum(flows.values()) == D("29.37")
    assert change - sum(flows.values()) == D("-74.2515") \
        == _spec()["cash_delta"] == _spec()["attributed"]
    # the six transfers after the anchor and the one rebate row
    assert flows["INTERNAL_TRANSFER"] == sum(map(D, (
        "2.76", "3.20", "1.13", "8.66", "1.30", "1.01")))
    assert flows["STRATEGY_INCENTIVE"] == D("1.31")
    # the two referral bonuses are promotional: out of trading, and not an
    # incentive either
    assert flows["PROMOTIONAL_BONUS"] == D("5") + D("5")
    assert flows["EXTERNAL_CAPITAL"] == 0


def test_net_strategy_is_trading_plus_incentives_and_excludes_the_bonus():
    flows = {k: D(v) for k, v in
             _spec()["anchor"]["non_trade_flows_between_reads_usd"].items()}
    trading = _spec()["cash_delta"]
    incentives = flows["INTERNAL_TRANSFER"] + flows["STRATEGY_INCENTIVE"]
    assert incentives == D("19.37")
    assert trading + incentives == D("-54.8815")
    # the same figure from the balance: the change, less capital and bonus
    assert (D("293.4641") - D("338.3456") - flows["EXTERNAL_CAPITAL"]
            - flows["PROMOTIONAL_BONUS"]) == D("-54.8815")


def test_it_carries_the_loss_and_names_the_prior_anchor():
    spec = _spec()
    assert spec["attributed"] < 0
    assert spec["anchor"]["loss_carried_from_prior_anchor_usd"] == "-74.2515"
    assert spec["anchor"]["prior_anchor_utc"] == PRIOR_ANCHOR["at_read_utc"]
    assert "flat_account" not in spec          # the exposure book is kept
    assert R.REBASE_REQUIRES_CASH_READ[ID] \
        == D(spec["anchor"]["at_read_balance"])


def test_it_is_the_last_entry_and_no_earlier_entry_changed():
    assert R.ACCOUNTING_REBASES[-1]["id"] == ID
    assert [s["id"] for s in R.ACCOUNTING_REBASES].count(ID) == 1
    assert list(R.REBASE_REQUIRES_CASH_READ) == [ID]


# ----------------------------------------------------- when it may apply

def test_boot_applies_nothing_without_a_cash_read(store):
    before = copy.deepcopy(store.state)
    assert R.rebase_contaminated_accounting(store) is None
    assert store.state == before


@pytest.mark.parametrize("cash", ["293.4640", "293.4642", "292.4641",
                                  "338.3456", "0", "nan", "x", ""])
def test_a_cash_read_that_differs_changes_nothing(store, cash, capsys):
    before = copy.deepcopy(store.state)
    assert R.rebase_contaminated_accounting(store, cash=cash) is None
    assert R.rebase_contaminated_accounting(store, cash=cash) is None
    assert store.state == before
    out = capsys.readouterr().out
    assert out.count("L5_LIVE_ACCOUNTING_REBASE_REFUSED") == 1   # not a flood
    assert "CASH_READ_DIFFERS_FROM_THE_ANCHOR" in out
    assert "L5_LIVE_ACCOUNTING_REBASED" not in out


def test_a_ledger_that_moved_since_the_read_is_left_alone(store):
    store.state["realized_attributed"] = "-79.9351"       # one more result
    store.save()
    before = copy.deepcopy(store.state)
    assert R.rebase_contaminated_accounting(store, cash=D("293.4641")) is None
    assert store.state == before


def test_a_cash_read_applies_no_other_entry(tmp_path):
    s = LX.InventoryStore(os.path.join(str(tmp_path), "i.json"))
    s.state["realized_today"] = "4.766200"        # wire-priced-down-legs
    s.save()
    assert R.rebase_contaminated_accounting(s, cash=D("293.4641")) is None
    assert s.realized_today() == D("4.766200")
    assert R.rebase_contaminated_accounting(s) is not None   # boot, as before


# ------------------------------------------------------- what it changes

@pytest.fixture
def applied(store, capsys):
    out = R.rebase_contaminated_accounting(store, cash=D("293.4641"))
    assert out is not None
    store.printed = capsys.readouterr().out
    return store


def test_the_lifetime_figure_is_the_measured_one(applied):
    assert applied.realized_today() == D("-74.2515")
    lines = applied.realized_lines()
    assert D(lines["realized_attributed"]) == D("-74.2515")
    assert D(lines["realized_unattributed"]) == 0
    assert applied.state["cash_anchor"] == _spec()["anchor"]
    assert "L5_LIVE_ACCOUNTING_REBASED" in applied.printed
    assert "L5_LIVE_FLAT_ACCOUNT_ADOPTED" not in applied.printed


def test_the_history_is_appended_to_never_rewritten(applied):
    log = applied.state["accounting_rebase_log"]
    assert log[0] == PRIOR and len(log) == 2
    last = log[-1]
    assert last["id"] == ID
    assert last["superseded_realized_today"] is not None
    assert (last["attributed"], last["unattributed"], last["cash_delta"]) \
        == ("-74.2515", "0.0000", "-74.2515")
    assert last["reason"] == _spec()["reason"]
    # every row it supersedes is still on the ledger, unchanged
    rows = applied.state["retired_markets"]
    assert rows[BOUND]["settlement_pnl"] == "-9.4351"
    assert rows[BOUND]["pnl_provenance"] == "UNKNOWN_COST_UPPER_BOUND"
    assert rows[MEASURED]["settlement_pnl"] == "-70"


def test_it_applies_once_and_survives_a_reload(applied):
    assert R.rebase_contaminated_accounting(applied,
                                            cash=D("293.4641")) is None
    again = LX.InventoryStore(applied.path)
    assert R.rebase_contaminated_accounting(again) is None
    assert R.rebase_contaminated_accounting(again,
                                            cash=D("293.4641")) is None
    assert again.realized_today() == D("-74.2515")
    assert len(again.state["accounting_rebase_log"]) == 2


def test_the_exposure_book_is_not_touched(applied):
    assert applied.state["positions"][PHANTOM] == "1.0000"


def test_the_daily_figure_stays_computable(applied):
    # no undated residual was created, so the day's loss is still a number
    assert applied.realized_current_utc_day() is not None


def test_rows_inside_the_cash_read_stop_being_unresolved(applied):
    u = applied.unresolved_bound()
    assert u["count"] == 0
    assert D(u["confirmed_realized_usd"]) == D("-74.2515")


def test_a_result_after_it_counts_in_full_and_a_bound_is_unresolved(applied):
    applied.state["retired_markets"]["aec-nba-new-2030-01-01"] = {
        "t": "2030-01-01T00:00:00+00:00", "settlement_pnl": "-2",
        "pnl_provenance": "UNKNOWN_COST_UPPER_BOUND"}
    u = applied.unresolved_bound()
    assert u["count"] == 1 and D(u["booked_bound_usd"]) == D("-2")
    basis = applied.lifetime_basis()
    assert basis["results_since_rebase"] == {"aec-nba-new-2030-01-01": "-2"}
    assert basis["cash_read_utc"] == "2026-12-07T21:26:00+00:00"


def test_the_lifetime_basis_reconciles(applied):
    basis = applied.lifetime_basis()
    assert basis["reconciled"] is True and basis["rows"] == 0
    assert basis["lifetime_realized_usd"] == "-74.2515"
    assert basis["cash_read_utc"] < basis["rebased_at_utc"]


def test_the_cumulative_room_is_the_same_ceiling_less_the_carried_loss():
    ceiling = D("85")
    assert ceiling + D("-79.4351") == D("5.5649")          # ledger, before
    assert ceiling + D("-90.5407") == D("-5.5407")         # conservative
    assert ceiling + _spec()["cash_delta"] == D("10.7485")  # after, both


# --------------------------------------------------------- the call site

def _runner(store):
    class Shell:
        available_cash_usd = None
        available_cash_t = None
        executor = None
    r = Shell()
    r.store = store
    for name in ("refresh_available_cash", "recycle_wants_fresh_cash",
                 "confirm_recycled_cash"):
        setattr(r, name, types.MethodType(getattr(R.Runner, name), r))
    return r


class _T:
    def __init__(self, power):
        self.power = power

    def account(self):
        if isinstance(self.power, BaseException):
            raise self.power
        return {"balances": [{"currentBalance": self.power,
                              "buyingPower": self.power}]}


def test_the_cash_refresh_applies_it_on_an_agreeing_read(store):
    _runner(store).refresh_available_cash(_T(293.4641), 1000.0)
    assert store.realized_today() == D("-74.2515")


def test_the_cash_refresh_leaves_it_on_any_other_read(store):
    r = _runner(store)
    r.refresh_available_cash(_T(293.4541), 1000.0)
    r.available_cash_t = None
    r.refresh_available_cash(_T(RuntimeError("down")), 2000.0)
    assert store.realized_today() == D("-79.4351")
    assert len(store.state["accounting_rebase_log"]) == 1
