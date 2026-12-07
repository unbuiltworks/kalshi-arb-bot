"""Reconnect churn: backoff ladder, no resubscribe of a live slug,
heartbeat suppressed once the venue rejects it, readiness unchanged."""
import asyncio
import datetime as dt

from src import l5_pmus_auth_book as A
from src import l5_btc5m_runner as RUN

T0 = dt.datetime(2026, 12, 6, 18, 15, 0, tzinfo=dt.timezone.utc).timestamp()
SLUG = RUN.wanted_5m_slugs(T0, 0.0)[0]


def mk(t0):
    clk = {"t": t0}
    b = A.AuthBook(clock=lambda: clk["t"], slugs_fn=RUN.wanted_5m_slugs,
                   window_s=RUN.WINDOW_S)
    return b, clk


def halted(slug):
    return {"marketData": {"marketSlug": slug,
                           "state": "MARKET_STATE_HALTED",
                           "bids": [], "offers": []}}


def test_backoff_climbs_on_quick_closes_and_caps():
    b, _ = mk(1000.0)
    got = []
    for i in range(8):
        b.note_connected(100.0 * i)
        got.append(b.next_backoff(100.0 * i + 30.0, rand=lambda: 0.5))
    assert got == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0]
    assert b.quick_closes == 8


def test_backoff_jitter_bounded():
    b, _ = mk(0.0)
    b.backoff_i = 3
    lo = b.next_backoff(5.0, rand=lambda: 0.0)
    b.backoff_i = 3
    hi = b.next_backoff(5.0, rand=lambda: 1.0)
    assert lo == 8.0 * 0.8 and hi == 8.0 * 1.2
    b.backoff_i = 5
    assert b.next_backoff(5.0, rand=lambda: 1.0) == 30.0   # cap holds


def test_backoff_resets_after_survival():
    b, _ = mk(0.0)
    b.backoff_i = 5
    b.note_connected(0.0)
    assert b.next_backoff(A.BACKOFF_RESET_S + 1, rand=lambda: 0.5) == 1.0


def test_backoff_resets_after_open_book_but_not_halted():
    b, _ = mk(0.0)
    slug = SLUG
    b.backoff_i = 4
    b.note_connected(0.0)
    b.ingest(halted(slug), 1.0)
    assert b.next_backoff(5.0, rand=lambda: 0.5) == 16.0
    b.backoff_i = 4
    b.note_connected(10.0)
    b.ingest({"marketData": {"marketSlug": slug,
                             "state": "MARKET_STATE_OPEN",
                             "bids": [{"px": "0.40", "qty": "10"}],
                             "offers": [{"px": "0.45", "qty": "10"}]}}, 11.0)
    assert b.state[slug].get("bid") is not None
    assert b.next_backoff(15.0, rand=lambda: 0.5) == 1.0


def test_no_resubscribe_while_halted_frames_arrive():
    t0 = T0
    b, _ = mk(t0)
    slug = SLUG
    b.subscribed = [slug]
    assert b.resub_due(t0 + 5) == [slug]         # silent: still resubbed
    b.ingest(halted(slug), t0 + 6)
    for k in range(20):
        now = t0 + 7 + 10 * k
        b.ingest(halted(slug), now)
        assert b.resub_due(now + 1) == []
    # receiving stops -> the original silent-subscription rule applies again
    assert b.resub_due(t0 + 200 + A.SLUG_LIVE_S + 1) == [slug]


def test_drop_books_clears_liveness_marks():
    b, _ = mk(T0)
    slug = SLUG
    b.subscribed = [slug]
    b.ingest(halted(slug), T0 + 10)
    b.drop_books()
    assert b.slug_frame_t == {}
    assert b.resub_due(T0 + 11) == [slug]


def test_readiness_halted_unchanged():
    t0 = T0
    b, _ = mk(t0)
    slug = SLUG
    b.connected = True
    b.subscribed = [slug]
    b.subscribed_at_open.add(slug)
    b.ingest(halted(slug), t0 + 1)
    r = b.readiness(slug, 5.0, now=t0 + 2)
    assert r["ok"] is False and r["reason"] in ("NO_BOOK_YET",
                                                "MARKET_NOT_OPEN")
    assert r["market_state"] == "MARKET_STATE_HALTED"


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send(self, s):
        self.sent.append(s)


def test_heartbeat_stops_after_invalid_message():
    b, clk = mk(100.0)
    ws = FakeWS()
    assert asyncio.run(b._send_heartbeat(ws)) is True
    clk["t"] = 100.5
    b.ingest({"error": "invalid_message"}, 100.5)
    assert b.invalid_after_heartbeat == 1 and not b.heartbeats_enabled
    assert asyncio.run(b._send_heartbeat(ws)) is False
    assert len(ws.sent) == 1
    st = b.status()
    assert st["invalid_messages"] == 1 and st["heartbeats_enabled"] is False


def test_unrelated_invalid_message_keeps_heartbeat():
    b, _ = mk(100.0)
    b.ingest({"error": "invalid_message"}, 100.0)
    assert b.invalid_messages == 1 and b.heartbeats_enabled


def test_empty_subscribe_not_sent():
    b, _ = mk(100.0)
    ws = FakeWS()
    asyncio.run(b._subscribe(ws, []))
    assert ws.sent == [] and b.empty_subscribes_skipped == 1
