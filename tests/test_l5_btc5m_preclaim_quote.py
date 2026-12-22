"""Earlier websocket-only veto on flat prevalidated openings. No live I/O."""
import json
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_btc5m_execution as X, l5_btc5m_c6_timing as L
from src import l5_btc5m_runner as R
from tests import test_l5_btc5m_open_presend_redecide as RD

DEC, NEW = RD.e2e_books()[0]
MOVED = tuple(x + D(".04") for x in NEW)


def start(tmp, mp, quotes, *, on="ON", stable="ON", full=NEW, link="ON"):
    for k, v in ((L.MEASURE_ENV, "ON"), (L.DETAIL_ENV, "ON"),
                 (X.OPEN_PRECLAIM_ENV, on), (X.OPEN_PAIR_LINK_ENV, link),
                 (X.OPEN_PAIR_ABORT_ENV, "ON"), (X.OPEN_REDECIDE_STABLE_ENV, stable)):
        if v is None:
            mp.delenv(k, raising=False)
        else:
            mp.setenv(k, v)
    sc = RD.Script([DEC], quotes, redecide=[full])
    sim = RD._sim(tmp, mp, sc.path, flag="ON")
    sc.wire(sim, mp)
    return sim, sc


class End(Exception):
    pass


def first(sim, mp):
    step = sim.ex.step
    out = {}
    def once(*a, **kw):
        out.update(step(*a, **kw))
        raise End
    mp.setattr(sim.ex, "step", once)
    with pytest.raises(End):
        sim.session.run()
    return out


def prewrites(rep):
    lat = rep["latency"]
    assert lat["prepare"][-1]["phase"] == "pair_dispatch"
    return sum(r["after"] < len(lat["prepare"]) for r in lat["ledger_us"])


def pairs(sim):
    return sorted((o["side"], str(o["price"]), str(o["qty"]), o["post_only"])
                  for o in sim.venue.sent)


@pytest.mark.parametrize("flag,stable", [(None,"ON"),("OFF","ON"),("on","ON"),
    ("ON ","ON"),("1","ON"),("ON",None),("ON","off"),("ON"," ON")])
def test_inert(tmp_path, monkeypatch, flag, stable):
    sim, sc = start(tmp_path, monkeypatch, [NEW]*4, on=flag, stable=stable)
    out = first(sim, monkeypatch)
    assert len(RD.aborted(sim)) == 2 and len(pairs(sim)) == 2
    assert "before_claim" not in out["winwin"]["open_redecide"]
    assert prewrites(out) == 5


@pytest.mark.parametrize("link,writes", [("OFF",3),("ON",2)])
def test_reprice_before_any_claim(tmp_path, monkeypatch, link, writes):
    with monkeypatch.context() as m:
        original, _ = start(tmp_path/"base", m, [NEW]*4, on=None, link=link)
        first(original, m)
        expected = pairs(original)
        assert len(expected) == 2
    sim, sc = start(tmp_path/"early", monkeypatch, [NEW]*4, link=link)
    # Existing, initialized ledger as in the history benchmark.
    sim.ex._save()
    claim, submit = X.AUTH.claim_btc5m_submission, sim.venue.submit
    stamps = []
    def audit_claim(*a, **kw):
        assert any(e[0] == "redecide_book" for e in sc.events)
        stamps.append("claim")
        return claim(*a, **kw)
    def audit_send(intent):
        rows = json.loads(Path(sim.ex.ledger_path).read_text())["orders"]
        stamps.append((len(rows), all(r["state"] == X.NEW and
            r["open_pair"] == sorted(rows) and r["claim_sid"] for r in rows.values())))
        return submit(intent)
    monkeypatch.setattr(X.AUTH, "claim_btc5m_submission", audit_claim)
    monkeypatch.setattr(sim.venue, "submit", audit_send)
    out = first(sim, monkeypatch)
    assert stamps == ["claim", "claim", (2,True), (2,True)]
    assert pairs(sim) == expected and not RD.aborted(sim)
    assert X.RESV.aggregate()["holds"] == 2
    assert prewrites(out) == writes
    rd = out["winwin"]["open_redecide"]
    assert rd["before_claim"] and rd["taken"] and rd["placed"]
    assert "presend_aborted_redecided" not in out
    assert sum(e[0] == "presend" for e in sc.events) == 4


@pytest.mark.parametrize("late", [True, False])
def test_price_moves_only_after_screen(tmp_path, monkeypatch, late):
    sim, sc = start(tmp_path, monkeypatch, [DEC]*2 + [NEW if late else DEC]*4)
    out = first(sim, monkeypatch)
    assert len(pairs(sim)) == 2
    assert len(RD.aborted(sim)) == (2 if late else 0)
    assert prewrites(out) == (5 if late else 2)
    assert not (out["winwin"].get("open_redecide") or {}).get("before_claim")


@pytest.mark.parametrize("mode", ["second_move", "back", "cap", "full", "mismatch",
                                   "read", "raised", "cross", "empty"])
def test_refuse_before_any_claim(tmp_path, monkeypatch, mode):
    sim, sc = start(tmp_path, monkeypatch, [NEW, MOVED if mode=="back" else NEW],
                    full=MOVED if mode=="second_move" else NEW)
    if mode == "cap":
        monkeypatch.setattr(R, "open_redecide_take", lambda *_: "WINDOW_CAP")
    if mode == "full":
        monkeypatch.setattr(R, "open_redecide_book", lambda *_: {"ok":False})
    if mode == "mismatch":
        monkeypatch.setattr(R, "open_redecide_book", lambda *_: {"ok":True,
            "book":{"bid":NEW[0], "ask":NEW[1], "age_s":999}})
    if mode in ("read", "raised", "cross", "empty"):
        prev = R.SAFE.verified_auth_quote
        def bad(*a, **kw):
            if kw.get("public") is not None:
                return prev(*a, **kw)
            if mode == "raised":
                raise OSError
            if mode == "read":
                return {"ok":False}
            return {"ok":True, "bid":".5","ask":".4"} if mode == "cross" else None
        monkeypatch.setattr(R.SAFE, "verified_auth_quote", bad)
    monkeypatch.setattr(X.AUTH, "claim_btc5m_submission", lambda *a,**k: pytest.fail("claim"))
    out = first(sim, monkeypatch)
    rd = out["winwin"]["open_redecide"]
    assert rd["why"] and rd["before_claim"] and not rd["taken"]
    assert not pairs(sim) and not sim.ex.orders() and not out.get("placed")
    assert not X.RESV.aggregate().get("holds")


def test_final_check_still_refuses_and_no_recursive_retry(tmp_path, monkeypatch):
    sim, sc = start(tmp_path, monkeypatch, [NEW]*2 + [MOVED]*2)
    out = first(sim, monkeypatch)
    assert not pairs(sim) and not out["placed"]
    assert len(RD.aborted(sim)) == 2
    assert sum(e[0] == "redecide_book" for e in sc.events) == 1
    assert sum(e[0] == "presend" for e in sc.events) == 4
    assert all(r["state"] == X.CANCELLED and not r.get("venue_order_id")
               for r in RD.aborted(sim))


@pytest.mark.parametrize("case", ["account", "reserve", "claim", "disk1", "disk2", "expired"])
def test_real_pair_still_gated(tmp_path, monkeypatch, case):
    sim, sc = start(tmp_path, monkeypatch, [NEW]*4)
    ex = sim.ex
    if case=="account":
        monkeypatch.setattr(ex, "account_exposure", lambda: dict(unknown=True,unknown_reason="fixture"))
    if case=="reserve":
        monkeypatch.setattr(X.RESV, "reserve", lambda **k: dict(ok=False,reason="fixture"))
    if case=="claim":
        def refuse(*a, **k):
            raise X.AUTH.Refused("fixture")
        monkeypatch.setattr(X.AUTH, "claim_btc5m_submission", refuse)
    if case.startswith("disk"):
        save = ex._save
        def failed():
            if len(ex.orders()) == int(case[-1]):
                raise OSError
            save()
        monkeypatch.setattr(ex, "_save", failed)
    if case=="expired":
        arm = ex.arming_refusal
        def expire(*a, **kw):
            if any(e[0]=="redecide_read" for e in sc.events):
                return "EXPIRED"
            return arm(*a,**kw)
        monkeypatch.setattr(ex, "arming_refusal", expire)
    out = first(sim, monkeypatch)
    assert out["winwin"]["open_redecide"]["before_claim"]
    assert not pairs(sim) and not out.get("placed")


def test_cold_start_also_persists_empty_ledger_before_sync(tmp_path, monkeypatch):
    sim, sc = start(tmp_path, monkeypatch, [NEW]*4)
    sync = sim.ex.sync_reservation
    seen = []
    def watch():
        if any(e[0] == "redecide_book" for e in sc.events):
            seen.append(json.loads(Path(sim.ex.ledger_path).read_text())["orders"])
        return sync()
    monkeypatch.setattr(sim.ex, "sync_reservation", watch)
    out = first(sim, monkeypatch)
    assert seen[0] == {} and prewrites(out) == 3 and len(pairs(sim)) == 2


@pytest.mark.parametrize("enabled,delay,reads", [
    ("OFF", 0, 0), ("ON", 0, 0),
    ("OFF", 2, 1), ("ON", 2, 0),
    ("OFF", 3, 1), ("ON", 3, 0),
    ("OFF", 4, 3), ("ON", 4, 1), ("ON", 32, 1)])
def test_slow_volume_and_fresh_account(tmp_path, monkeypatch, enabled, delay, reads):
    # Advance the simulated clock on every changed ledger save before the POST.
    # No time advances during a read. A snapshot aged exactly 3s is allowed.
    sim, sc = start(tmp_path, monkeypatch, [NEW]*4, on=enabled)
    monkeypatch.setenv(X.PREDECISION_ACCOUNT_ENV, "ON")
    sim.ex._save()
    save = sim.ex._save
    marks = []
    def stall():
        before = sim.ex._on_disk
        save()
        if sim.ex._on_disk != before and not sim.venue.sent:
            if delay:
                sim.clock.sleep(delay)
            marks.append(sim.clock())
    monkeypatch.setattr(sim.ex, "_save", stall)
    rep = first(sim, monkeypatch)
    d = next(e[1] for e in sc.events if e[0]=="decision")
    t = RD.first_submit(sc)[1]
    assert t-d == len(marks)*delay and len(pairs(sim))==2
    for op in ("open_orders","positions"):
        times = [u for name,u in sc.venue_calls if name==op and d < u < t]
        assert len(times) == reads
    assert rep["exposure"]["account"]["unknown"] is False


def test_expired_snapshot_failure_no_send(tmp_path, monkeypatch):
    sim, sc = start(tmp_path, monkeypatch, [NEW]*4)
    monkeypatch.setenv(X.PREDECISION_ACCOUNT_ENV, "ON")
    sim.ex._save()
    save, op = sim.ex._save, sim.venue.positions
    raised = []
    def stall():
        save()
        if len(sim.ex.orders()) == 1:
            sim.clock.sleep(4)
    def fail():
        if sim.ex.orders():
            raised.append(True)
            raise TimeoutError("fixture")
        return op()
    monkeypatch.setattr(sim.ex, "_save", stall)
    monkeypatch.setattr(sim.venue, "positions", fail)
    out = first(sim, monkeypatch)
    assert raised and not pairs(sim) and not out.get("placed")
    assert out["exposure"]["account"]["unknown"] is True
