"""Offline parity, crash and fail-closed checks for the opening path."""
import json
import re
from pathlib import Path

import pytest

from src import l5_btc5m_execution as X
from src import l5_live_authorization as A
from tests import test_l5_btc5m_exec_corrections_v3 as V3
from tests import test_l5_btc5m_open_presend_redecide as RD


@pytest.mark.parametrize("exp", ["", "a", "a.camp.x", "a.b", "A?", "z"*125])
def test_same_names_as_legacy_globs(tmp_path, exp):
    ledger = str(tmp_path / "auth.jsonl")
    for key in ["a", "a.camp.x", "a.camp.y", "a.b", "ab", "A_", "z"*120]:
        for kind in ["b5m1", "acc1", "sub1", "cls1", "other"]:
            for tail in [".OPEN.0.lock", ".COMPLETE.9.lock", ".OPEN.lock", ".lock.bak"]:
                (tmp_path / ("l5_auth_claim_%s.%s%s" % (kind, key, tail))).touch()
    (tmp_path / "l5_auth_claim_cls1.a.OPEN.1.lock").mkdir()
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", exp)[:120]
    names = sorted(p.name for p in tmp_path.glob("l5_auth_claim_*.lock")
                   if any(p.name.startswith("l5_auth_claim_" + k + safe)
                          for k in ("sub1.", "acc1.", "b5m1.")))
    assert A.submissions_spent(ledger, exp) == names
    for kind in ("open", "complete", "REPLACE"):
        head = "l5_auth_claim_cls1." + safe + "."
        expected = []
        for p in tmp_path.glob("l5_auth_claim_cls1.*.lock"):
            if p.name.startswith(head):
                bits = p.name[len(head):-5].split(".")
                if len(bits) >= 2 and bits[-2] == kind.upper():
                    expected.append(p.name)
        assert A.class_spent(ledger, exp, kind) == sorted(expected)


def test_no_budget_cache_between_legs(tmp_path, monkeypatch):
    path = str(tmp_path / "new" / "journal")
    monkeypatch.setenv(A.MAX_SUBMISSIONS_ENV, "1")
    monkeypatch.setenv(A.CLASS_BUDGET_ENV["OPEN"], "1")
    assert A.submission_budget_refusal(path, "a") is None
    assert A.class_spent(path, "a", "OPEN") == []
    Path(path).parent.mkdir()
    (Path(path).parent / "l5_auth_claim_b5m1.a.id.lock").touch()
    (Path(path).parent / "l5_auth_claim_cls1.a.OPEN.0.lock").touch()
    assert A.submission_budget_refusal(path, "a")["reason"] == "SUBMISSION_BUDGET_EXHAUSTED"
    with pytest.raises(A.Refused, match="OPEN_BUDGET_EXHAUSTED"):
        A.claim_class_ticket(path, "a", "OPEN")


def test_unreadable_cannot_look_empty(tmp_path, monkeypatch):
    path = str(tmp_path / "journal")
    monkeypatch.setenv(A.MAX_SUBMISSIONS_ENV, "10")
    monkeypatch.setenv(A.CLASS_BUDGET_ENV["OPEN"], "10")
    def unreadable(_):
        raise PermissionError
    with monkeypatch.context() as m:
        m.setattr(A.os, "listdir", unreadable)
        assert A.submission_budget_refusal(path, "a")["reason"] == "SUBMISSION_BUDGET_UNREADABLE"
        with pytest.raises(A.Refused, match="OPEN_BUDGET_UNREADABLE"):
            A.claim_class_ticket(path, "a", "OPEN")
    assert not list(tmp_path.iterdir())


def test_only_settled_markets_skipped(tmp_path, monkeypatch):
    ex = V3._sim(tmp_path, monkeypatch, prevalidate=True).ex
    ex._ledger["orders"] = {k: dict(market=k, filled_qty=q) for k, q in
                            (("closed", "2"), ("flat", "0"), ("live", ".15"))}
    ex._ledger["settled"] = {"closed": {}}
    assert ex.pending_settlement() == ["live"]
    del ex._ledger["settled"]["closed"]
    assert ex.pending_settlement() == ["closed", "live"]
    ex._ledger_ok = False
    with pytest.raises(X.PendingSettlementUnreadable):
        ex.pending_settlement()


@pytest.mark.parametrize("flag", [None, "OFF", "on", " ON", "ON"])
def test_durable_order_of_operations(tmp_path, monkeypatch, flag):
    if flag is not None:
        monkeypatch.setenv(X.OPEN_PAIR_LINK_ENV, flag)
    else:
        monkeypatch.delenv(X.OPEN_PAIR_LINK_ENV, raising=False)
    sim = V3._sim(tmp_path, monkeypatch, prevalidate=True)
    ledger = Path(sim.ex.ledger_path)
    snapshots, at_send = [], []
    save = sim.ex._save
    submit = sim.venue.submit

    def snapshot():
        before = sim.ex._on_disk
        save()
        if before != sim.ex._on_disk and not at_send:
            rows = json.loads(ledger.read_text())["orders"]
            if rows:
                snapshots.append(rows)

    def record(intent):
        at_send.append(json.loads(ledger.read_text())["orders"])
        return submit(intent)

    monkeypatch.setattr(sim.ex, "_save", snapshot)
    monkeypatch.setattr(sim.venue, "submit", record)
    sim.session.run()
    assert [len(r) for r in snapshots] == ([1, 2] if flag == "ON" else [1, 2, 2])
    assert all("open_pair" not in r for r in snapshots[0].values())
    assert len(at_send) >= 2 and at_send[0] == at_send[1] == snapshots[-1]
    pair = sorted(at_send[0])
    assert len(pair) == 2
    for row in at_send[0].values():
        assert row["state"] == X.NEW and row["open_pair"] == pair
        assert not row["venue_order_id"] and row["claim_sid"]


@pytest.mark.parametrize("fail_at", [1, 2])
def test_write_failure_neither_leg_sent(tmp_path, monkeypatch, fail_at):
    monkeypatch.setenv(X.OPEN_PAIR_LINK_ENV, "ON")
    sim = V3._sim(tmp_path, monkeypatch, prevalidate=True)
    save = sim.ex._save
    failed = []

    def fail():
        rows = sim.ex._ledger["orders"]
        if len(rows) == fail_at and all(r["state"] == X.NEW for r in rows.values()):
            failed.append(sorted(rows))
            raise OSError("injected ledger failure")
        save()

    monkeypatch.setattr(sim.ex, "_save", fail)
    sim.session.run()
    assert failed and not sim.steps()[0].get("placed")
    ids = set(failed[0])
    # A later ordinary attempt may legally use different tickets.
    assert not any(s["client_order_id"] in ids for s in sim.venue.sent)
    for cid in ids:
        r = sim.ex._ledger["orders"].get(cid)
        assert not r or (r["state"] == X.CANCELLED and not r.get("open_pair"))


def test_reprice_cannot_keep_the_aborted_sibling(tmp_path, monkeypatch):
    monkeypatch.setenv(X.OPEN_PAIR_LINK_ENV, "ON")
    monkeypatch.setenv(X.OPEN_REDECIDE_STABLE_ENV, "ON")
    old, fresh = RD.e2e_books()[0]
    sim, sc, _ = RD.run(tmp_path, monkeypatch, flag="ON", decisions=[old],
                        presend=[fresh]*4)
    assert sim.steps()[0]["open_redecide"]["placed"]
    aborted = sorted(r["client_order_id"] for r in RD.aborted(sim))
    sent = sorted(s["client_order_id"] for s in sim.venue.sent[:2])
    assert len(aborted) == len(sent) == 2 and set(sent).isdisjoint(aborted)
    for pair in (aborted, sent):
        assert all(sim.ex._ledger["orders"][c]["open_pair"] == pair for c in pair)
