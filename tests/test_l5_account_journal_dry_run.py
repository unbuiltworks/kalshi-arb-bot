"""The historical dry-run reconciliation, and the two snapshot fixtures every
lane's suite reads. Offline: a JSON file of logged figures in, JSON out."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
from decimal import Decimal as D
from pathlib import Path

from src import l5_account_journal as AJ
from src import l5_account_snapshot as SNAP

from tests import test_l5_account_journal as W

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "analysis/l5/account_journal/dry_run_inputs_2026-12-07.json"
OUTPUT = ROOT / "analysis/l5/account_journal/dry_run_2026-12-07.json"
FIX = ROOT / "tests/fixtures"
FIX_DRY = FIX / "l5_account_snapshot_dryrun_20261207.json"
FIX_OPEN = FIX / "l5_account_snapshot_open.json"
REGEN = os.environ.get("L5_REGENERATE_SNAPSHOT_FIXTURES") == "1"


def dry():
    spec = importlib.util.spec_from_file_location(
        "dry_run", ROOT / "scripts/l5_account_journal_dry_run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, mod.run(json.loads(INPUTS.read_text()))


def test_the_dry_run_is_the_conservative_basis_to_the_cent():
    _mod, out = dry()
    r = out["result"]
    assert D(r["realized_trading_pnl_usd"]) == D("-79.4351")
    assert D(r["unresolved_reserve_usd"]) == D("-11.1056")
    assert D(r["conservative_lifetime_usd"]) == D("-90.5407")
    assert D(r["cumulative_loss_ceiling_usd"]) == D("85")
    assert D(r["lifetime_headroom_usd"]) == D("-5.5407")
    # the upward differences are listed and are in no figure
    assert D(r["upward_pending_not_credited_usd"]) == D("6.5951")
    assert D(r["conservative_lifetime_usd"]) == D("-79.4351") \
        + D("-8.0656") + D("-3.04")


def test_every_row_has_a_source_and_the_groups_add_up():
    _mod, out = dry()
    rows = out["rows"]
    assert all(r["source"] for r in rows)

    def total(group, treatment=None):
        return sum((D(r["usd"]) for r in rows if r["group"] == group
                    and r["usd"] is not None
                    and (treatment is None or r["treatment"] == treatment)),
                   D(0))
    assert total("VENUE_DOWNWARD") == D("-8.0656")
    assert total("VENUE_UPWARD") == D("6.5951")
    assert total("LANE_ATTESTED") == D("-3.04")
    assert total("LEDGER") == D("-79.4351")
    assert total("EXTERNAL_CASH") == D("457.23")
    listed = [r for r in rows if r["group"] in ("VENUE_DOWNWARD",
                                                 "VENUE_UPWARD")
              and "group" not in r["item"]]
    assert len(listed) == 40


def test_it_does_not_pretend_to_be_reconciled():
    _mod, out = dry()
    r = out["result"]
    assert r["reconciliation_status"] == SNAP.UNRECONCILED
    assert "JOURNAL_NO_COMPLETE_PASS" in r["reconciliation_reasons"]
    assert r["reader_verdict"]["ok"] is False
    assert r["reader_verdict"]["headroom_usd"] is None
    assert r["reader_verdict"]["reported"]["lifetime_headroom_usd"] \
        == "-5.5407"
    c = out["cash_identity"]["since_anchor"]
    assert c["status"] == "OPEN" and c["residual_usd"] is None
    assert D(c["external_inflows_needed_to_close_on_booked_usd"]) \
        == D("34.5536")
    assert D(out["cash_identity"]["incentives"][
        "transfers_not_explained_by_paid_rewards_usd"]) == D("10.82")
    assert "NOT RUN" in out["missing"]["get_only_run_needed"]


def test_the_script_touches_no_network_and_no_ledger():
    src = (ROOT / "scripts/l5_account_journal_dry_run.py").read_text()
    for word in ("urllib", "requests", "http", "InventoryStore",
                 "L5_ACCOUNT_JOURNAL_DIR", "transport"):
        assert word not in src, word


def test_the_committed_output_is_what_the_script_produces():
    _mod, out = dry()
    assert json.loads(OUTPUT.read_text()) == json.loads(
        json.dumps(out, default=str))


# ---- the fixtures the lanes read (byte-identical on every branch)

def _check(path, snap):
    text = json.dumps(snap, indent=1, sort_keys=True) + "\n"
    if REGEN:
        FIX.mkdir(exist_ok=True)
        path.write_text(text)
    assert path.read_text() == text
    assert snap[SNAP.HASH_KEY] == SNAP.content_hash(snap)


def test_the_dry_run_fixture(tmp_path):
    _mod, out = dry()
    _check(FIX_DRY, out["snapshot"])


def test_the_open_fixture(tmp_path):
    """The small fixture account of the journal suite: headroom 46.90."""
    import tests.test_l5_venue_cost_attestation as VA
    from src import l5_live_execution as LX
    s = LX.InventoryStore(str(tmp_path / "inv.json"))
    s.state.update(realized_attributed="0", realized_unattributed="0",
                   realized_today="0",
                   accounting_rebase_log=[{"t": "2026-11-16T00:30:00+00:00",
                                           "attributed": "0",
                                           "unattributed": "0"}],
                   cash_anchor={"at_read_utc": "2026-11-16T00:00:00Z",
                                "at_read_balance": "100"})
    VA.retire(s, W.M1, up="2", yes="0", t=W.T_RET)
    snap = W.snap(s, W.journal(tmp_path), lifetime_booked="-2.00",
                  portfolio_drawdown={"state": "ON", "room_usd": "60",
                                      "max_drawdown_usd": "75",
                                      "refusal": None})
    assert snap["headroom"]["new_exposure_usd"] == "46.90"
    assert snap["reconciliation"]["status"] == SNAP.RESERVED
    assert SNAP.evaluate(snap, now=W.NOW)["headroom_usd"] == "46.90"
    _check(FIX_OPEN, snap)


# ---- the venue-cash rebase proposal (a file; in no code list)

PROPOSAL = ROOT / "analysis/l5/account_journal/" \
    "venue_cash_rebase_proposal_2026-12-07.json"


def test_the_rebase_proposal_is_exact_and_is_not_in_the_code():
    import hashlib
    from decimal import Decimal as D
    doc = json.loads(PROPOSAL.read_text())
    spec = doc["spec"]
    canon = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    assert hashlib.sha256(canon.encode()).hexdigest() == doc["sha256"]
    a = doc["arithmetic"]
    flows = sum(D(v) for v in spec["anchor"][
        "non_trade_flows_between_reads_usd"].values())
    assert D(a["closing_cash"]) - D(a["opening_cash"]) - flows == D(
        spec["cash_delta"]) == D(spec["attributed"]) == D("-74.2515")
    assert D("85") + D(spec["attributed"]) == D(
        doc["before_after"]["after"]["headroom_usd"])
    paid = sum(D(v) for g in doc["reward_transfer_attribution"]
               for v in g["paid_earnings_market_dates"].values())
    moved = sum(D(x[1]) for g in doc["reward_transfer_attribution"]
                for x in g["transfers"])
    assert paid == D("25.10") and moved == D("35.92")
    after = sum(D(g["sum"]) for g in doc["reward_transfer_attribution"]
                if not g["before_anchor"])
    assert after == D("18.06")
    runner = (ROOT / "src/l5_pmus_live_runner.py").read_text()
    assert spec["id"] not in runner            # proposed, never shipped


def test_the_existing_rebase_verb_carries_the_loss(tmp_path):
    """The real verb on a scratch ledger: the loss is carried, not zeroed."""
    from decimal import Decimal as D
    from src import l5_live_execution as LX
    spec = json.loads(PROPOSAL.read_text())["spec"]
    s = LX.InventoryStore(str(tmp_path / "inv.json"))
    s.state["realized_attributed"] = spec["matches_realized_total"]
    s.state["realized_unattributed"] = "0"
    assert s.realized_today() == D(spec["matches_realized_total"])
    out = s.rebase_session_accounting(
        attributed=D(spec["attributed"]), cash_delta=D(spec["cash_delta"]),
        anchor=spec["anchor"], reason=spec["reason"])
    assert D(out["realized_total"]) == D("-74.2515")
    assert D(out["realized_unattributed"]) == 0
    assert s.state["cash_anchor"]["at_read_balance"] == "293.4641"
