"""Order-book lifecycle regressions for the authenticated markets socket.

Frames below follow the LIVE wire shape captured on 2026-12-06 (BTC5m and
BTC15m lanes): every MARKET_DATA frame is a full book
{marketSlug, bids, offers, state, stats, transactTime}, levels sorted
best-first as {"px": {"value", "currency"}, "qty"}. Late in a window the
venue served `offers: []` (n_asks 0) beside 89-90 bid rungs topped at 0.99;
the old fold kept the previous ask and reported 0.99/0.99 (locked) and once
0.02/0.01 (crossed) as READY.
"""
from src import pmus_ws_evidence_recorder as R
from src import l5_pmus_auth_book as AB

S = "cpc-btc-updown-5m-2026-12-06-2045z"


def lv(px, qty):
    return {"px": {"value": px, "currency": "USD"}, "qty": qty}


def frame(bids, offers, tt, slug=S, state="MARKET_STATE_OPEN"):
    return {"marketData": {"marketSlug": slug, "bids": bids, "offers": offers,
                           "state": state, "stats": {"lastTradePx": {
                               "value": "0.50", "currency": "USD"}},
                           "transactTime": tt}}


def fold(*frames):
    st = {}
    for i, f in enumerate(frames):
        R.apply_events(st, f, float(i))
    return st[S]


def test_two_sided_full_snapshot():
    s = fold(frame([lv("0.5200", "349.9"), lv("0.5100", "10")],
                   [lv("0.5300", "81"), lv("0.5400", "5")], "T1"))
    assert (s["bid"], s["ask"]) == ("0.5200", "0.5300")
    assert AB.book_invalid(s) is None


def test_empty_side_clears_instead_of_keeping_stale():
    """The 2026-12-06 failure: ask side emptied, bid ran to 0.99."""
    s = fold(frame([lv("0.9800", "10")], [lv("0.9900", "5")], "T1"),
             frame([lv("0.9900", "20272.19"), lv("0.9800", "1580")], [], "T2"))
    assert s["bid"] == "0.9900" and s["ask"] is None
    assert AB.book_invalid(s) == "ONE_SIDED"


def test_crossed_case_replayed():
    s = fold(frame([lv("0.0100", "5")], [lv("0.0200", "5")], "T1"),
             frame([lv("0.0100", "5")], [lv("0.0100", "9")], "T2"),
             frame([lv("0.0200", "5")], [], "T3"))
    assert s["ask"] is None and AB.book_invalid(s) == "ONE_SIDED"


def test_locked_or_crossed_is_invalid_even_if_served():
    assert AB.book_invalid({"bid": "0.99", "ask": "0.99"}) == "LOCKED_OR_CROSSED"
    assert AB.book_invalid({"bid": "0.02", "ask": "0.01"}) == "LOCKED_OR_CROSSED"


def test_zero_quantity_level_is_not_the_top():
    s = fold(frame([lv("0.5000", "0"), lv("0.4900", "3")],
                   [lv("0.5100", "0.0000"), lv("0.5200", "4")], "T1"))
    assert (s["bid"], s["ask"]) == ("0.4900", "0.5200")


def test_absent_side_is_left_as_is():
    st = {}
    R.apply_events(st, frame([lv("0.40", "1")], [lv("0.42", "1")], "T1"), 0)
    R.apply_events(st, {"marketData": {"marketSlug": S,
                                       "bids": [lv("0.41", "2")],
                                       "transactTime": "T2"}}, 1)
    assert (st[S]["bid"], st[S]["ask"]) == ("0.41", "0.42")


def test_out_of_order_frame_is_dropped():
    s = fold(frame([lv("0.60", "1")], [lv("0.61", "1")],
                   "2026-12-06T20:44:00.200Z"),
             frame([lv("0.30", "1")], [lv("0.31", "1")],
                   "2026-12-06T20:44:00.100Z"))
    assert (s["bid"], s["ask"]) == ("0.60", "0.61")
    assert s["out_of_order_dropped"] == 1


def test_trade_frames_do_not_touch_the_book():
    st = {}
    R.apply_events(st, frame([lv("0.40", "1")], [lv("0.42", "1")], "T1"), 0)
    R.apply_events(st, {"trade": {"id": "x", "marketSlug": S,
                                  "price": {"value": "0.41"},
                                  "quantity": {"value": "3"},
                                  "state": "TRADE_STATE_NEW",
                                  "tradeTime": "T2"}}, 1)
    assert (st[S]["bid"], st[S]["ask"]) == ("0.40", "0.42")


def _book():
    clock = [1000.0]
    b = AB.AuthBook(slugs_fn=lambda now, lead: [S], window_s=300,
                    clock=lambda: clock[0])
    b.connected = True
    b.subscribed = [S]
    b.subscribed_at_open = {S}
    b.last_frame_t = clock[0]
    return b, clock


def test_readiness_and_snapshot_share_one_rule():
    b, clock = _book()
    b.ingest(frame([lv("0.99", "5")], [lv("0.99", "5")], "T1"), clock[0])
    assert b.snapshot(S) is None
    assert b.readiness(S, 10, now=clock[0])["reason"] == "LOCKED_OR_CROSSED"
    b.ingest(frame([lv("0.99", "5")], [], "T2"), clock[0])
    assert b.snapshot(S) is None
    assert b.readiness(S, 10, now=clock[0])["reason"] == "ONE_SIDED"
    b.ingest(frame([lv("0.47", "5")], [lv("0.48", "5")], "T3"), clock[0])
    assert b.snapshot(S)["ask"] == "0.48"
    assert b.readiness(S, 10, now=clock[0])["ok"]


def test_reconnect_never_serves_the_previous_sockets_book():
    b, clock = _book()
    b.ingest(frame([lv("0.47", "5")], [lv("0.48", "5")], "T9"), clock[0])
    b.drop_books()
    assert b.snapshot(S) is None
    # the new socket's snapshot is authoritative even with an older stamp
    b.ingest(frame([lv("0.30", "5")], [lv("0.31", "5")], "T1"), clock[0])
    assert b.snapshot(S)["bid"] == "0.30"


def test_one_sided_is_sound_data_but_not_tradable():
    """Integrity vs eligibility: a correctly reconstructed one-sided book
    near settlement blocks execution but is not an integrity failure."""
    b, clock = _book()
    b.ingest(frame([lv("0.99", "20272.19")], [], "T1"), clock[0])
    r = b.readiness(S, 10, now=clock[0])
    assert r["ok"] is False and r["reason"] == "ONE_SIDED"
    assert r["integrity_ok"] is True
    assert b.snapshot(S) is None                    # execution still blocked


def test_locked_crossed_and_stale_are_integrity_failures():
    b, clock = _book()
    b.ingest(frame([lv("0.99", "5")], [lv("0.99", "5")], "T1"), clock[0])
    r = b.readiness(S, 10, now=clock[0])
    assert (r["reason"], r["integrity_ok"]) == ("LOCKED_OR_CROSSED", False)
    b.ingest(frame([lv("0.47", "5")], [lv("0.48", "5")], "T2"), clock[0])
    r = b.readiness(S, 10, now=clock[0] + 60)
    assert (r["reason"], r["integrity_ok"]) == ("STALE", False)
    r = b.readiness(S, 10, now=clock[0])
    assert r["ok"] and r["integrity_ok"]


def test_old_fold_would_have_been_an_integrity_failure():
    """The stale-ask reconstruction the old fold produced (0.99/0.99) is
    classified as an integrity failure, not as a benign one-sided book."""
    assert AB.book_invalid({"bid": "0.9900", "ask": "0.9900"}) \
        == "LOCKED_OR_CROSSED"
    assert "LOCKED_OR_CROSSED" not in AB.INTEGRITY_OK_REASONS
