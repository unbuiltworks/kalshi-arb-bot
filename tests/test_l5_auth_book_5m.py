"""BTC5m use of the shared authenticated book: window length, stall
detection, rollover, control frames and read-only readiness."""
import datetime as dt

from src import l5_pmus_auth_book as AB
from src import l5_btc5m_runner as RUN

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 6, 18, 15, 0, tzinfo=UTC).timestamp()


def book_frame(slug, bid="0.55", ask="0.56", state="MARKET_STATE_OPEN"):
    return {"marketData": {"marketSlug": slug, "state": state,
                           "bids": [{"px": bid, "qty": "10"}],
                           "offers": [{"px": ask, "qty": "12"}]}}


def mk(clock):
    b = AB.AuthBook(slugs_fn=RUN.wanted_5m_slugs, window_s=RUN.WINDOW_S,
                    clock=lambda: clock[0])
    b.connected = True
    return b


def subscribe(b, now):
    for s in b.slugs_fn(now, b.lead_s):
        if s not in b.subscribed:
            b.subscribed.append(s)
            st = AB.slug_start(s)
            if st is not None and now < st:
                b.subscribed_at_open.add(s)


def test_default_is_unchanged_15m():
    assert AB.AuthBook().window_s == 900


def test_runner_passes_the_5m_window():
    import inspect
    src = inspect.getsource(RUN.main)
    assert "window_s=WINDOW_S" in src


def test_resub_window_is_the_series_window():
    clock = [T0 - 60]
    b = mk(clock)
    subscribe(b, clock[0])                     # 1815z subscribed pre-open
    s = "cpc-btc-updown-5m-2026-12-06-1815z"
    assert s in b.subscribed
    assert b.resub_due(T0 + 10) == [s]          # open, no book
    # after the 5-minute market has closed it no longer forces reconnects
    assert b.resub_due(T0 + 301) == []


def test_stall_detects_a_silent_5m_socket():
    clock = [T0 - 60]
    b = mk(clock)
    subscribe(b, clock[0])
    s = "cpc-btc-updown-5m-2026-12-06-1815z"
    b.ingest(book_frame(s), T0 + 5)
    assert s in b.first_book
    assert not b.stall_due(T0 + 6)
    assert b.stall_due(T0 + 5 + AB.STALL_S + 0.1)   # silent -> replace


def test_rollover_across_consecutive_5m_windows():
    clock = [T0 - 130]
    b = mk(clock)
    seen = []
    for i in range(4):                          # 1815..1830z
        ws = T0 + i * 300
        for t in (ws - 119, ws - 1, ws + 2, ws + 150):
            clock[0] = t
            subscribe(b, t)
        slug = RUN.slug_for_start(int(ws))
        assert slug in b.subscribed_at_open, slug
        clock[0] = ws + 3
        b.ingest(book_frame(slug), ws + 3)
        r = b.readiness(slug, RUN.AUTH_READY_MAX_AGE_S, now=ws + 4)
        assert r["ok"], r
        seen.append(slug)
    assert seen[-1] == "cpc-btc-updown-5m-2026-12-06-1830z"


def test_readiness_fails_closed_in_order():
    clock = [T0 - 60]
    b = mk(clock)
    s = "cpc-btc-updown-5m-2026-12-06-1815z"
    b.connected = False
    assert b.readiness(s, 10, now=T0)["reason"] == "NOT_CONNECTED"
    b.connected = True
    assert b.readiness(s, 10, now=T0)["reason"] == "NOT_SUBSCRIBED"
    b.subscribed.append(s)
    assert b.readiness(s, 10, now=T0)["reason"] == \
        "NOT_SUBSCRIBED_BEFORE_OPEN"
    b.subscribed_at_open.add(s)
    assert b.readiness(s, 10, now=T0)["reason"] == "NO_BOOK_FRAMES"
    b.ingest({"marketData": {"marketSlug": s, "bids": [{"px": "0.5",
                                                         "qty": "1"}],
                             "offers": []}}, T0 + 1)
    assert b.readiness(s, 10, now=T0 + 1)["reason"] == "ONE_SIDED"
    b.ingest(book_frame(s), T0 + 2)
    assert b.readiness(s, 10, now=T0 + 30)["reason"] == "STALE"
    assert b.readiness(s, 10, now=T0 + 3)["ok"]
    b.ingest(book_frame(s, state="MARKET_STATE_CLOSED"), T0 + 4)
    assert b.readiness(s, 10, now=T0 + 5)["reason"] == "MARKET_NOT_OPEN"


def test_other_market_book_does_not_make_this_one_ready():
    clock = [T0 - 60]
    b = mk(clock)
    subscribe(b, clock[0])
    s = "cpc-btc-updown-5m-2026-12-06-1815z"
    b.ingest(book_frame("cpc-btc-updown-15m-2026-12-06-1815z"), T0 + 2)
    assert not b.readiness(s, 10, now=T0 + 3)["ok"]


def test_control_frames_are_kept_sanitized_and_bounded():
    clock = [T0]
    b = mk(clock)
    b.ingest({"heartbeat": {}}, T0)
    assert b.control_frames_n == 0
    for i in range(15):
        b.ingest({"error": {"code": "403", "message": "x" * 500,
                            "secret": "never"}, "request_id": "mkt0-%d" % i},
                 T0 + i)
    assert b.control_frames_n == 15
    assert len(b.control_frames) == 10
    f = b.control_frames[-1]
    assert f["error"]["code"] == "403"
    assert len(f["error"]["message"]) == 160
    assert "never" not in str(f)


def test_health_emission_is_rate_limited_and_never_raises():
    clock = [T0 - 60]
    b = mk(clock)
    subscribe(b, clock[0])
    s = "cpc-btc-updown-5m-2026-12-06-1815z"
    RUN._AUTH_HEALTH_LAST.clear()
    out = []
    orig = RUN.emit
    RUN.emit = lambda k, d: out.append((k, d))
    try:
        assert RUN.maybe_emit_auth_health(b, s, T0) is not None
        assert RUN.maybe_emit_auth_health(b, s, T0 + 5) is None
        b.ingest(book_frame(s), T0 + 6)
        clock[0] = T0 + 6
        assert RUN.maybe_emit_auth_health(b, s, T0 + 7) is not None  # changed
        assert RUN.maybe_emit_auth_health(b, s, T0 + 40) is not None # 30s
        assert RUN.maybe_emit_auth_health(None, s, T0) is None

        class Bad:
            def health(self, *a):
                raise RuntimeError("boom")
        assert RUN.maybe_emit_auth_health(Bad(), s, T0 + 100)["error"]
    finally:
        RUN.emit = orig
    assert all(k == "L5_BTC5M_AUTH_BOOK_HEALTH" for k, _ in out)


def test_disarmed_loop_emits_socket_health_read_only():
    import inspect
    src = inspect.getsource(RUN.main)
    i = src.index("_disarmed_auth_health(auth_book)")
    j = src.index('emit("L5_BTC5M_RESIDENT_DISARMED"')
    assert j < i                      # after the disarmed record, same loop
    helper = inspect.getsource(RUN._disarmed_auth_health)
    assert "maybe_emit_auth_health(" in helper
    assert "submit" not in helper and "place" not in helper


def test_subscribe_format_default_unchanged_and_documented_opt_in(monkeypatch):
    from src import pmus_ws_evidence_recorder as R
    monkeypatch.delenv(R.SUB_FORMAT_ENV, raising=False)
    f = R.subscribe_frames(["b", "a"])
    assert [x["subscribe"]["subscription_type"] for x in f] == [1, 3]
    assert f[0]["subscribe"]["market_slugs"] == ["a", "b"]
    monkeypatch.setenv(R.SUB_FORMAT_ENV, "documented")
    f = R.subscribe_frames(["b", "a"])
    assert [x["subscribe"]["subscriptionType"] for x in f] == [
        "SUBSCRIPTION_TYPE_MARKET_DATA", "SUBSCRIPTION_TYPE_TRADE"]
    assert f[0]["subscribe"]["marketSlugs"] == ["a", "b"]
    assert all(R.guard_outbound(x) for x in f)        # still read-only


def test_documented_book_response_parses():
    clock = [T0 - 60]
    b = mk(clock)
    subscribe(b, clock[0])
    s = "cpc-btc-updown-5m-2026-12-06-1815z"
    b.ingest({"requestId": "mkt0-x",
              "subscriptionType": "SUBSCRIPTION_TYPE_MARKET_DATA",
              "marketData": {"marketSlug": s, "state": "MARKET_STATE_OPEN",
                             "bids": [{"px": {"value": "0.55",
                                              "currency": "USD"},
                                       "qty": "10.5"}],
                             "offers": [{"px": {"value": "0.57",
                                                "currency": "USD"},
                                         "qty": "3"}]}}, T0 + 2)
    r = b.readiness(s, 10, now=T0 + 3)
    assert r["ok"] and r["bid"] == "0.55" and r["ask"] == "0.57", r
