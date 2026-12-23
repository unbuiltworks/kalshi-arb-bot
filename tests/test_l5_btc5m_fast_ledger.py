"""Offline equivalence and crash checks for cached BTC5m order encoding."""
import json

import pytest

from src import l5_btc5m_execution as X

FLAG = "L5_BTC5M_OPEN_FAST_PAIR"
MARKET = "cpc-btc-updown-5m-2026-12-23-1910z"
FIRST, SECOND = X.COID_PREFIX + 'b"☃', X.COID_PREFIX + "a"


def order(coid, state=X.CANCELLED, side="UP"):
    return dict(client_order_id=coid, market=MARKET, state=state, side=side,
                slot=8, post_only=True, filled_qty="0", filled_cost="0",
                price="0.52", qty="0.50", venue_order_id=None, open_pair=[FIRST, SECOND],
                meta={"s": "x\n☃", "observations": [0.0, False, {"n": 1}]})


def load(tmp_path, monkeypatch, flag="ON"):
    path = tmp_path / "ledger.json"
    monkeypatch.delenv(FLAG, raising=False)
    seed = X.Btc5mExecutor(None, path)
    seed._ledger["orders"] = {FIRST: order(FIRST), SECOND: order(SECOND, side="DOWN")}
    seed._save()
    if flag is not None:
        monkeypatch.setenv(FLAG, flag)
    return X.Btc5mExecutor(None, path), path


def check(ex, path):
    expected = json.dumps(ex._ledger, sort_keys=True)
    assert ex._ledger_text() == expected
    assert ex._save_or_halt()
    assert path.read_bytes() == expected.encode("ascii")


@pytest.mark.parametrize("flag", [None, "off", "on", "ON ", "ON"])
def test_strict_switch_and_noop(tmp_path, monkeypatch, flag):
    ex, path = load(tmp_path, monkeypatch, flag)
    assert bool(ex._order_json) is (flag == "ON")
    check(ex, path)
    monkeypatch.setattr(X.os, "replace", lambda *a: pytest.fail("rewrote unchanged ledger"))
    check(ex, path)


def test_nested_edits_deletion_insertion_replacement_and_switch_off(tmp_path, monkeypatch):
    ex, path = load(tmp_path, monkeypatch)
    rows = ex._ledger["orders"]
    check(ex, path)
    rows[FIRST]["meta"]["observations"][0] = -0.0
    check(ex, path)
    rows[SECOND]["meta"]["observations"][2]["n"] = True
    check(ex, path)
    rows[FIRST]["meta"]["observations"][2]["n"] = 1.0
    rows[SECOND]["open_pair"].reverse()
    check(ex, path)
    rows[SECOND] = order(SECOND)
    rows[SECOND]["post_only"] = 1
    check(ex, path)
    rows.pop(FIRST)
    check(ex, path)
    rows[FIRST] = order(FIRST, state=X.FILLED)
    rows[FIRST].update(filled_qty="0.50", filled_cost="0.2600")
    ex._ledger["inventory"][MARKET] = {"UP": {"qty": "0.50", "cost": "0.2600"}}
    ex._ledger["settled"][MARKET] = {"settlement_pnl": "-0.2600"}
    check(ex, path)
    monkeypatch.delenv(FLAG)
    check(ex, path)
    again = X.Btc5mExecutor(None, path)
    assert again._ledger_ok and again._ledger == ex._ledger


def test_unmodified_history_reuses_fragment(tmp_path, monkeypatch):
    ex, path = load(tmp_path, monkeypatch)
    orig = json.dumps

    def traced(obj, **kwargs):
        if isinstance(obj, dict):
            assert FIRST not in obj and "orders" not in obj
        return orig(obj, **kwargs)

    ex._ledger["orders"][SECOND]["meta"]["s"] = "changed"
    with monkeypatch.context() as m:
        m.setattr(X.json, "dumps", traced)
        ex._save()
    check(ex, path)


def test_crash_after_pair_commit_preserves_uncertainty_and_history(tmp_path, monkeypatch):
    ex, path = load(tmp_path, monkeypatch)
    new = [X.COID_PREFIX + "01", X.COID_PREFIX + "02"]
    for coid, side in zip(new, ("UP", "DOWN")):
        ex._ledger["orders"][coid] = dict(order(coid, X.NEW, side), open_pair=new)
    check(ex, path)
    again = X.Btc5mExecutor(None, path)
    assert set(again._order_json) == {FIRST, SECOND}
    assert again._ledger["halt_kind"] == X.HALT_ORDER
    assert set(again.live_orders()) == set(new)
    assert all(r["state"] == X.UNCERTAIN and r["open_pair"] == new
               for r in again.live_orders().values())
    check(again, path)


@pytest.mark.parametrize("failure", ["fsync", "replace"])
def test_write_failure_keeps_last_commit_and_halts(tmp_path, monkeypatch, failure):
    ex, path = load(tmp_path, monkeypatch)
    before = path.read_bytes()
    ex._ledger["orders"][FIRST]["meta"]["s"] = "changed"

    def fail(*args):
        raise OSError("simulated ledger failure")

    with monkeypatch.context() as m:
        m.setattr(X.os, failure, fail)
        assert not ex._save_or_halt()
    assert ex._ledger["halt_kind"] == X.HALT_WRITE
    assert path.read_bytes() == before
    assert ex._save_or_halt()
    assert ex.halted_reason is None
    check(ex, path)


@pytest.mark.parametrize("bad", ["missing", "malformed", "mismatch"])
def test_corrupt_history_never_uses_cache(tmp_path, monkeypatch, bad):
    ex, path = load(tmp_path, monkeypatch)
    if bad == "missing":
        path.unlink()
    elif bad == "mismatch":
        ex._ledger["orders"][SECOND].update(filled_qty="0.1", filled_cost="0.052")
        path.write_text(json.dumps(ex._ledger))
    else:
        path.write_text("{")
    again = X.Btc5mExecutor(None, path)
    assert not again._order_json and not again._ledger_ok
    assert not again._save_or_halt()
    assert again._ledger["halt_kind"] == X.HALT_LEDGER


@pytest.mark.parametrize("flag", ["ON", "OFF"])
def test_directory_sync_failure_cannot_skip_a_rollback(tmp_path, monkeypatch, flag):
    ex, path = load(tmp_path, monkeypatch, flag)
    check(ex, path)
    before = path.read_bytes()
    ex._ledger["orders"][FIRST]["meta"]["s"] = "changed"
    fsync, calls = X.os.fsync, []

    def fail_dir(fd):
        calls.append(fd)
        if len(calls) == 2:
            raise OSError("directory not synced")
        fsync(fd)

    with monkeypatch.context() as m:
        m.setattr(X.os, "fsync", fail_dir)
        assert ex._save_or_halt() is (flag != "ON")
    assert len(calls) == 2 and path.read_bytes() != before
    if flag == "ON":
        assert ex._ledger["halt_kind"] == X.HALT_WRITE and ex._on_disk is None
    ex._ledger["orders"] = json.loads(before)["orders"]
    assert ex._save_or_halt() and path.read_bytes() == before
    assert ex.halted_reason is None


def test_directory_sync_error_on_linked_pair_never_sends(tmp_path, monkeypatch):
    from tests import test_l5_btc5m_preclaim_quote as P

    monkeypatch.setenv(FLAG, "ON")
    sim, sc = P.start(tmp_path, monkeypatch, [P.DEC] * 6)
    sim.ex._save()
    parent = (tmp_path / "btc5m").stat()
    fsync, failures = X.os.fsync, []

    def fail_ledger_dir(fd):
        if X.os.path.samestat(parent, X.os.fstat(fd)):
            failures.append(True)
            raise OSError("simulated ledger directory failure")
        fsync(fd)

    monkeypatch.setattr(X.os, "fsync", fail_ledger_dir)
    report = P.first(sim, monkeypatch)
    assert failures and not report.get("placed") and not sim.venue.sent
    assert not any(e[0] == "submit" for e in sc.events)
    assert sim.ex._ledger["halt_kind"] == X.HALT_WRITE


@pytest.mark.parametrize("state", [X.NEW, X.LIVE, X.UNCERTAIN])
def test_open_order_keeps_full_hold_even_if_marked_settled(tmp_path, monkeypatch, state):
    ex, _ = load(tmp_path, monkeypatch)
    ex._ledger["settled"][MARKET] = {"settlement_pnl": "0"}
    ex._ledger["orders"][FIRST]["state"] = state
    ex._ledger["orders"][SECOND].update(state=X.FILLED, filled_qty=".50", filled_cost=".26")
    monkeypatch.setattr(X.RESV, "settle_to", lambda **kw: kw)
    assert ex.sync_reservation()["keep"] == {FIRST: None}
