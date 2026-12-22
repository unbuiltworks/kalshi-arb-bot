"""Stale pre-send abort of an unsent linked pair. Simulated venue only."""
import json
from pathlib import Path

import pytest

from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_open_presend_redecide as RD


def rig(tmp_path, mp, link="ON", abort="ON", retry=True):
    mp.setenv(LAT.MEASURE_ENV, "ON")
    mp.setenv(LAT.DETAIL_ENV, "ON")
    mp.setenv(X.OPEN_PAIR_LINK_ENV, link)
    if abort is None:
        mp.delenv(X.OPEN_PAIR_ABORT_ENV, raising=False)
    else:
        mp.setenv(X.OPEN_PAIR_ABORT_ENV, abort)
    dec, fr = RD.e2e_books()[0]
    sc = RD.Script([dec], [fr if retry else dec] * 4)
    sim = RD._sim(tmp_path, mp, sc.path, flag="ON")
    sc.wire(sim, mp)
    return sim


@pytest.mark.parametrize("link,abort,retry,writes", [
    ("OFF", "OFF", True, 8), ("OFF", "ON", True, 8),
    ("ON", None, True, 6), ("ON", "on", True, 6),
    ("ON", " ON", True, 6), ("ON", "OFF", True, 6),
    ("ON", "ON", True, 5), ("ON", "ON", False, 2)])
def test_writes_and_orders(tmp_path, monkeypatch, link, abort, retry, writes):
    sim = rig(tmp_path, monkeypatch, link, abort, retry)
    save = sim.ex._save
    snapshots = []

    def audit():
        before = sim.ex._on_disk
        save()
        if before != sim.ex._on_disk and not sim.venue.sent:
            rows = json.loads(Path(sim.ex.ledger_path).read_text())["orders"]
            snapshots.append([r for r in rows.values() if r.get("presend_abort")])

    monkeypatch.setattr(sim.ex, "_save", audit)
    sim.session.run()
    step = sim.steps()[0]
    rec = step["latency"]
    assert rec["prepare"][-1]["phase"] == "pair_dispatch"
    assert sum(r["after"] < len(rec["prepare"]) for r in rec["ledger_us"]) == writes
    bad = RD.aborted(sim)
    assert len(bad) == (2 if retry else 0)
    assert not any(r.get("venue_order_id") or r["state"] != X.CANCELLED for r in bad)
    sent = sim.venue.sent[:2]
    assert len(sent) == 2
    if retry:
        assert step["open_redecide"]["taken"] is True
        assert len(step["presend_aborted_redecided"]) == 2
        assert sorted((r["side"], str(r["price"])) for r in sent) == [
            ("DOWN", "0.47"), ("UP", "0.43")]
        assert len({r["claim_sid"] for r in sim.ex.orders().values()}) >= 4
        assert not {r["client_order_id"] for r in bad} & {
            r["client_order_id"] for r in sim.venue.sent}
        counts = [len(s) for s in snapshots if s]
        assert counts[0] == (2 if writes == 5 else 1)
        if writes == 5:
            assert set(counts) == {2}


class Crash(BaseException):
    pass


@pytest.mark.parametrize("where", ["before", "after", "failure"])
def test_restart_and_write_failure(tmp_path, monkeypatch, where):
    sim = rig(tmp_path, monkeypatch)
    ex = sim.ex
    save = ex._save
    commit = ex._save_unsent_pair_abort
    path = Path(ex.ledger_path)

    def fault():
        if len(RD.aborted(sim)) == 2:
            if where == "before":
                raise Crash()
            if where == "failure":
                raise OSError("injected")
            save()
            raise Crash()
        save()

    def stop_on_failure(*a):
        assert commit(*a) is False and ex.halted_reason
        assert {r["state"] for r in ex.orders().values()} == {X.NEW}
        raise Crash()

    with monkeypatch.context() as m:
        m.setattr(ex, "_save", fault)
        m.setattr(ex, "_save_unsent_pair_abort", stop_on_failure)
        with pytest.raises(Crash):
            sim.session.run()
    assert not sim.venue.sent and X.RESV.aggregate()["holds"] == 2
    rows = list(json.loads(path.read_text())["orders"].values())
    assert len(rows) == 2
    assert {r["state"] for r in rows} == ({X.CANCELLED} if where == "after" else {X.NEW})
    restarted = X.Btc5mExecutor(sim.venue, str(path), now_fn=ex._now_fn)
    assert restarted.sync_reservation()["ok"]
    if where == "after":
        assert not restarted.halted_reason and X.RESV.aggregate()["holds"] == 0
    else:
        assert restarted.halted_reason and X.RESV.aggregate()["holds"] == 2
        assert {r["state"] for r in restarted.orders().values()} == {X.UNCERTAIN}
    assert not sim.venue.sent


@pytest.mark.parametrize("bad", ["link", "duplicate", "unknown", "market", "ack",
                                 "state", "filled", "cost", "side", "maker"])
def test_bad_pair_never_closed_by_shortcut(tmp_path, monkeypatch, bad):
    sim = rig(tmp_path, monkeypatch)
    ex = sim.ex
    commit = ex._save_unsent_pair_abort

    def corrupt(market, pair, faults):
        a, b = [fin.unsent_id() for _, fin in pair]
        left = ex._ledger["orders"][a]
        right = ex._ledger["orders"][b]
        if bad == "link":
            right["open_pair"] = [a]
        elif bad in ("duplicate", "unknown"):
            pair[1][1].unsent_id = lambda: a if bad == "duplicate" else None
        else:
            right.update({"market": dict(market="other"), "ack": dict(venue_order_id="v1"),
                          "state": dict(state=X.UNCERTAIN), "filled": dict(filled_qty=".01"),
                          "cost": dict(filled_cost=".01"), "side": dict(side=left["side"]),
                          "maker": dict(post_only=False)}[bad])
        assert not commit(market, pair, faults)
        assert ex.halted_reason == "OPEN_PAIR_ABORT_UNVERIFIED"
        assert not RD.aborted(sim)
        raise Crash()

    monkeypatch.setattr(ex, "_save_unsent_pair_abort", corrupt)
    with pytest.raises(Crash):
        sim.session.run()
    assert not sim.venue.sent and X.RESV.aggregate()["holds"] == 2
