"""Offline. Runner, executor, both previews and the production HTTP boundary."""
import json
import threading
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import l5_btc5m_execution as X, l5_pmus_transport as T
from tests import test_l5_btc5m_preclaim_quote as P


def run_pair(tmp_path, mp, quotes, *, flag="ON", full=P.NEW, inject=None):
    mp.setenv(X.OPEN_FAST_PAIR_ENV, flag)
    sim, script = P.start(tmp_path, mp, quotes, full=full)
    sim.ex._save()
    audit = SimpleNamespace(writes=[], previews=[], orders=[], events=[], sim=sim, script=script)
    ledger = Path(sim.ex.ledger_path)
    save = sim.ex._save

    def persist():
        before = sim.ex._on_disk
        save()
        if before != sim.ex._on_disk and not audit.previews:
            audit.writes.append(json.loads(ledger.read_text())["orders"])

    mp.setattr(sim.ex, "_save", persist)
    lock = threading.Lock()

    def request(method, path, body, base):
        assert method == "POST"
        with lock:
            if path == "/v1/order/preview":
                audit.previews.append(body["request"])
                audit.events.append("preview")
                return {"order": dict(body["request"], cumQuantity="0")}
            assert path == "/v1/orders"
            audit.events.append("post")
            audit.orders.append(body)
            return {"orderId": "fixture-%d" % len(audit.orders)}

    transport = T.PmusTransport(market_slug=sim.session.market, series="BTC5M",
                                http=SimpleNamespace(request=request),
                                limiter=T.RateLimiter(rps=100, burst=100))
    transport.armed = True  # fixture with injected in-memory HTTP only
    sim.venue.submit = transport.submit
    if inject:
        inject(sim, transport, audit)
    audit.report = P.first(sim, mp)
    return audit


@pytest.mark.parametrize("flag", ["OFF", "ON", "on", "ON ", "1"])
def test_claims_reservations_and_linkage_are_durable_before_either_preview(tmp_path, monkeypatch, flag):
    a = run_pair(tmp_path, monkeypatch, [P.DEC]*6, flag=flag)
    assert [len(r) for r in a.writes] == ([2] if flag == "ON" else [1, 2])
    rows = a.writes[-1]
    assert all(r["open_pair"] == sorted(rows) and r["state"] == X.NEW
               and r["claim_sid"] and r["post_only"] for r in rows.values())
    assert X.RESV.aggregate()["holds"] == 2
    assert len(a.orders) == len(a.previews) == 2
    assert all(b in a.previews and b["participateDontInitiate"] for b in a.orders)
    if flag == "ON":
        assert a.events == ["preview", "preview", "post", "post"]
        assert sum(e[0] == "presend" for e in a.script.events) == 4
    assert len(a.report["placed"]) == 2


@pytest.mark.parametrize("kind", ["post_preview_up", "post_preview_down", "sequence", "unreadable",
                                  "stale", "halt", "pause", "expiry", "preview_error"])
def test_both_previews_must_clear_the_same_last_quote_and_deadline(tmp_path, monkeypatch, kind):
    quotes = [P.DEC]*4
    if kind.startswith("post_preview"):
        d = D(".01") if kind.endswith("up") else D("-.01")
        quotes[-1] = tuple(x + d for x in P.DEC)

    def inject(sim, t, a):
        prior = t.http.request
        def request(method, path, body, base):
            if path.endswith("preview"):
                if kind == "preview_error" and body["request"]["outcomeSide"].endswith("YES"):
                    raise TimeoutError("fixture")
                if kind == "pause":
                    monkeypatch.setenv(X.AUTH.SUBMIT_PAUSE_ENV, "1")
                if kind == "halt":
                    monkeypatch.setenv(X.HALT_ENV, "1")
                if kind == "expiry" and not a.previews:
                    sim.clock.sleep(301)
            return prior(method, path, body, base)
        t.http.request = request
        prev = P.R.SAFE.verified_auth_quote
        def read(*args, **kw):
            q = prev(*args, **kw)
            if kw.get("public") is None:
                if not a.previews and kind == "sequence":
                    return dict(q, book_updates="10000")
                if a.previews:
                    if kind == "unreadable":
                        raise RuntimeError("fixture")
                    if kind == "stale":
                        return dict(q, ok=False, reason="AUTH_BOOK_STALE")
            return q
        monkeypatch.setattr(P.R.SAFE, "verified_auth_quote", read)
    a = run_pair(tmp_path, monkeypatch, quotes, inject=inject)
    assert a.previews and not a.orders and not a.report["placed"]
    rows = list(a.sim.ex.orders().values())
    assert not any(r.get("venue_order_id") for r in rows)
    if kind == "preview_error":
        assert any(r["state"] == X.UNCERTAIN for r in rows)
    else:
        assert len(rows) == 2 and all(r["state"] == X.CANCELLED for r in rows)


@pytest.mark.parametrize("mode", ["first_claim", "second_claim", "second_reserve", "save"])
def test_partial_preparation_fails_closed(tmp_path, monkeypatch, mode):
    def inject(sim, t, a):
        claim, reserve, save = X.AUTH.claim_btc5m_submission, X.RESV.reserve, sim.ex._save
        def checked(*args, **kw):
            if (mode == "first_claim" or (mode == "second_claim" and sim.ex.orders())):
                raise X.AUTH.Refused("INJECTED")
            return claim(*args, **kw)
        def hold(**kw):
            if mode == "second_reserve" and sim.ex.orders():
                return {"ok": False, "reason": "INJECTED"}
            return reserve(**kw)
        def disk():
            if len(sim.ex.orders()) == 2 and mode == "save":
                raise OSError("INJECTED")
            save()
        monkeypatch.setattr(X.AUTH, "claim_btc5m_submission", checked)
        monkeypatch.setattr(X.RESV, "reserve", hold)
        monkeypatch.setattr(sim.ex, "_save", disk)
    a = run_pair(tmp_path, monkeypatch, [P.DEC]*6, inject=inject)
    assert not a.previews and not a.orders and not a.report["placed"]
    assert a.report["refused"]
    assert all(r["state"] == X.CANCELLED and not r.get("venue_order_id")
               for r in a.sim.ex.orders().values())


def test_late_move_reprices_both_with_new_claims_before_preview(tmp_path, monkeypatch):
    a = run_pair(tmp_path, monkeypatch, [P.DEC, P.DEC, P.NEW, P.NEW, P.NEW])
    assert len(a.orders) == 2
    assert a.report["winwin"]["open_redecide"]["placed"]
    rows = a.sim.ex.orders()
    assert len(rows) == 4
    assert len({r["claim_sid"] for r in rows.values()}) == 4
    assert sum(r["state"] == X.CANCELLED for r in rows.values()) == 2
    assert sum(r["state"] == X.LIVE for r in rows.values()) == 2
    assert X.RESV.aggregate()["holds"] == 2


def test_second_move_never_uses_another_retry(tmp_path, monkeypatch):
    a = run_pair(tmp_path, monkeypatch, [P.DEC, P.DEC, P.NEW, P.MOVED, P.MOVED])
    assert not a.orders and not a.previews
    assert len(a.sim.ex.orders()) == 4
    assert all(r["state"] == X.CANCELLED for r in a.sim.ex.orders().values())
    assert sum(e[0] == "redecide_book" for e in a.script.events) == 1


def test_missing_sibling_at_final_check_never_sends(tmp_path, monkeypatch):
    # Force the first arrival to time out before the second can join it.
    init = X._FastOpeningPair.__init__
    def no_wait(pair, read):
        init(pair, read)
        pair.barrier = threading.Barrier(2, action=pair._last_quote, timeout=0)
    monkeypatch.setattr(X._FastOpeningPair, "__init__", no_wait)
    a = run_pair(tmp_path, monkeypatch, [P.DEC] * 6)
    assert not a.orders and len(a.previews) == 2
    assert [r["why"] for r in a.report["presend_aborted"]] == [
        "OPEN_PAIR_PREVIEW_INCOMPLETE"] * 2


def test_preview_move_consumes_only_existing_recompute_budget(tmp_path, monkeypatch):
    a = run_pair(tmp_path, monkeypatch, [P.DEC] * 3 + [P.NEW])
    assert not a.orders and len(a.previews) == 2
    report = a.report
    assert report["winwin"]["open_fast_pair"]["veto"] == "OPEN_PAIR_MOVED_DURING_PREVIEW"
    aborts = P.R.stale_refusals(report)
    assert len(aborts) == 2
    sess = a.sim.session
    st = dict(cfg={"max_per_window": 3, "max_per_step": 1}, public={}, n=2, chain=0)
    def refusal():
        return P.R.stale_recompute_refusal(sess, st, sess.clock()+60,
                                           {"ok": True}, report, aborts, 0)
    assert refusal() is None
    st["n"] += 1
    assert refusal() == "WINDOW_CAP"
    st.update(n=1, chain=1)
    assert refusal() == "STEP_CAP"
