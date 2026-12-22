"""Offline only. Real executor + submit and preview, injected clock and HTTP."""
from datetime import timedelta

import pytest

from src import l5_btc5m_execution as X, l5_pmus_transport as T
from tests.test_l5_btc5m_execution import (  # noqa: F401
    MARKET, W_1205, armed, clean_env, rig,
)


class Wire:
    def __init__(self):
        self.paths = []
        self.after_preview = lambda: None
        self.before_send = lambda: None

    def request(self, method, path, body, base):
        assert method == "POST"
        self.paths.append(path)
        if path == "/v1/order/preview":
            self.after_preview()
            return {"order": dict(body["request"])}
        assert path == "/v1/orders"
        self.before_send()
        return {"orderId": "v1"}


def install(rig):
    wire = Wire()
    t = T.PmusTransport(market_slug=MARKET, series="BTC5M", http=wire,
                        limiter=T.RateLimiter(), now_fn=lambda: rig.now)
    t.armed = True
    rig.venue.submit = t.submit
    return wire, t


@pytest.mark.parametrize("offset", [-0.001, 0, 0.001])
def test_preview_stalls_across_deadline(rig, armed, monkeypatch, offset):
    monkeypatch.setenv(X.HX.HARD_EXPIRY_ENV, W_1205.isoformat())
    wire, t = install(rig)
    rig.now = W_1205 - timedelta(seconds=1)
    wire.after_preview = lambda: rig.tick(1 + offset)
    rep = rig.step()
    assert wire.paths == ["/v1/order/preview"] + (["/v1/orders"] if offset < 0 else [])
    assert bool(rep["placed"]) == (offset < 0)
    if offset >= 0:
        assert not t.order_post_attempted
        assert not rig.ex.live_orders()
        assert not rig.ex.halted_reason
        assert rep["presend_aborted"]
        assert all(r["state"] == X.CANCELLED and not r["venue_order_id"]
                   for r in rig.disk()["orders"].values())
        assert not rig.restart().live_orders()
        assert rig.ex.sync_reservation()["ok"]
        assert X.RESV.aggregate()["holds"] == 0
    assert X.HX.ORDER_CHECK.get() is None


@pytest.mark.parametrize("name,value", [
    (X.HALT_ENV, "stop"), (X.LIVE_ENV, "OFF"), (X.SHADOW_ONLY_ENV, "1"),
    (X.AUTH.SUBMIT_PAUSE_ENV, "1"), (X.HX.HARD_EXPIRY_ENV, "bad"),
    (X.MARKET_ENV, "different"), (X.NOT_AFTER_ENV, ""),
])
def test_permission_changes_during_preview(rig, armed, monkeypatch, name, value):
    wire, _ = install(rig)
    wire.after_preview = lambda: monkeypatch.setenv(name, value)
    rep = rig.step()
    assert wire.paths == ["/v1/order/preview"]
    assert not rep["placed"] and not rig.ex.live_orders()
    assert rep["refused"][0]["reason"].startswith("ORDER_CHECK:")
    assert X.HX.ORDER_CHECK.get() is None


@pytest.mark.parametrize("mode", ["backward", "missing", "raised"])
def test_bad_clock_during_preview(rig, armed, mode):
    wire, _ = install(rig)

    def break_clock():
        def broken():
            if mode == "raised":
                raise ValueError("no time")
            return rig.now - timedelta(seconds=1) if mode == "backward" else None
        rig.ex._now_fn = broken

    wire.after_preview = break_clock
    rep = rig.step()
    assert wire.paths == ["/v1/order/preview"]
    assert not rep["placed"] and rep["presend_aborted"]


def test_last_check_follows_limiter(rig, armed, monkeypatch):
    wire, t = install(rig)
    before = t.limiter.before

    def delay(*, write):
        before(write=write)
        if wire.paths:
            rig.now = W_1205

    monkeypatch.setattr(t.limiter, "before", delay)
    rep = rig.step()
    assert wire.paths == ["/v1/order/preview"]
    assert not rep["placed"] and not t.order_post_attempted


def test_window_end_is_exclusive_even_with_a_later_campaign_end(rig, armed, monkeypatch):
    monkeypatch.setenv(X.NOT_AFTER_ENV, (W_1205 + timedelta(minutes=5)).isoformat())
    assert X.HX.effective()["expiry"] > W_1205
    wire, _ = install(rig)
    wire.after_preview = lambda: rig.tick(270)
    assert rig.step()["presend_aborted"]
    assert wire.paths == ["/v1/order/preview"]


def test_late_claim_no_preview_and_no_resend(rig, armed, monkeypatch):
    wire, _ = install(rig)
    orig = X.RESV.reserve

    def reserve(**kw):
        result = orig(**kw)
        assert result["ok"]
        rig.now = W_1205
        return result

    monkeypatch.setattr(X.RESV, "reserve", reserve)
    rep = rig.step()
    assert rep["presend_aborted"] and not wire.paths
    assert not rig.restart().live_orders()
    rig.tick(1)
    rig.step()
    assert not wire.paths


@pytest.mark.parametrize("err", [TimeoutError("timeout"), RuntimeError(X.HX.EXPIRED)])
def test_actual_post_error_stays_uncertain_across_restart(rig, armed, err):
    wire, _ = install(rig)

    def ambiguous():
        raise err

    wire.before_send = ambiguous
    rep = rig.step()
    assert rep["refused"][0]["reason"] == "SUBMIT_UNCERTAIN"
    assert X.HX.ORDER_CHECK.get() is None
    rig.restart()
    assert rig.ex.halted_reason
    assert [r["state"] for r in rig.ex.live_orders().values()] == [X.UNCERTAIN]
    assert rig.ex.sync_reservation()["ok"] and X.RESV.aggregate()["holds"] == 1
    rig.tick()
    rig.step()
    assert wire.paths == ["/v1/order/preview", "/v1/orders"]


def test_five_minute_transport_without_executor_cannot_initiate_order(rig, armed):
    wire, t = install(rig)
    with pytest.raises(T.NotArmed, match="BTC5M_ORDER_CHECK_MISSING"):
        t.submit(dict(side="UP", price="0.50", qty="0.5", mode="MAKER", market=MARKET))
    assert wire.paths == ["/v1/order/preview"] and not t.order_post_attempted


def test_expired_disarmed_exact_cancel_is_still_available(rig, armed, monkeypatch):
    class CancelOnly:
        def request(self, method, path, body, base):
            assert (method, path, body) == ("POST", "/v1/order/v1/cancel", {"marketSlug": MARKET})
            return {"ok": True}

    monkeypatch.setattr(T.Q1, "has_credentials", lambda: True)
    rig.now = W_1205 + timedelta(seconds=1)
    t = T.PmusTransport(market_slug=MARKET, series="BTC5M", http=CancelOnly(),
                        limiter=T.RateLimiter(), now_fn=lambda: rig.now)
    t.cancel_owner_oracle = lambda oid: oid == "v1"
    assert t.armed is False
    assert t.cancel("v1")["ok"]
    with pytest.raises(T.CancelRefused):
        t.cancel("v2")


@pytest.mark.parametrize("late_side", ["UP", "DOWN"])
def test_concurrent_preview_only_cancels_the_accepted_sibling(tmp_path, monkeypatch, late_side):
    import threading
    from decimal import Decimal
    from tests import test_l5_btc5m_open_pair_or_skip as O
    from tests import test_l5_btc5m_winwin_live_fix2 as F

    monkeypatch.setenv(X.OPEN_PAIR_PREVALIDATE_ENV, "ON")
    sim = O._sim(tmp_path, monkeypatch, on=True, cap=Decimal("2"))
    monkeypatch.setattr(F.RUN, "emit", lambda *a, **k: None)
    real_step, accept, clock = sim.ex.step, sim.venue.submit, sim.ex._now_fn
    both = threading.Barrier(2, timeout=3)
    state = threading.local()
    checked = []
    sim.ex._now_fn = lambda: getattr(state, "now", None) or clock()

    class Dual:
        def request(self, method, path, body, base):
            if path == "/v1/order/preview":
                both.wait()
                if state.intent["side"] == late_side:
                    state.now = F.T0 + timedelta(minutes=5)
                return {"order": dict(body["request"])}
            assert path == "/v1/orders"
            return accept(state.intent)

    t = T.PmusTransport(market_slug=F.M0, series="BTC5M", http=Dual(),
                        limiter=T.RateLimiter())
    t.armed = True

    def submit(intent):
        state.intent = intent
        return t.submit(intent)

    def step(**kw):
        rep = real_step(**kw)
        if not checked and sim.venue.sent:
            checked.append((list(sim.venue.sent), list(sim.venue.cancelled), rep))
            sim.venue.submit = accept
        return rep

    monkeypatch.setattr(sim.venue, "submit", submit)
    monkeypatch.setattr(sim.ex, "step", step)
    sim.session.run()
    (sent, cancelled, rep), = checked
    assert len(sent) == 1 and sent[0]["side"] != late_side
    assert cancelled == [("v1", F.M0)]
    assert [r["side"] for r in rep["presend_aborted"]] == [late_side]
    assert X.HX.ORDER_CHECK.get() is None


@pytest.mark.parametrize("case", ["recovery_deadline", "grant_revoked"])
def test_opening_recovery_rechecked_after_preview(tmp_path, monkeypatch, case):
    from tests import test_l5_btc5m_integrated_prod as IP
    from tests import test_l5_btc5m_winwin_live_fix2 as F

    monkeypatch.setattr(IP.RUN, "emit", lambda *a, **k: None)
    wire = Wire()
    def setup(sim):
        submit = sim.venue.submit
        t = T.PmusTransport(market_slug=F.M0, series="BTC5M", http=wire,
                            limiter=T.RateLimiter())
        t.armed = True

        def stall():
            if case == "grant_revoked":
                sim.ex._taker_open_granted = lambda at: False
            else:
                sim.clock.t = (F.T0 + timedelta(seconds=231)).timestamp()

        wire.after_preview = stall
        sim.venue.submit = lambda it: (t.submit(it) if not it["post_only"] else submit(it))

    sim = IP.prod_run(tmp_path, monkeypatch, IP.FLAT, IP.CAND,
                      fill_at=[(7.4, "DOWN")], setup=setup)
    assert wire.paths == ["/v1/order/preview"]
    expected = "OPEN_RECOVERY_DEADLINE" if case == "recovery_deadline" else "TAKER_GRANT_EXPIRED"
    assert any(x["why"] == expected for step in IP.steps(sim)
               for x in step.get("presend_aborted", []))
    IP.invariants(sim, takers=0)
