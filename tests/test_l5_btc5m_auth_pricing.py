"""Maker quotes priced on the verified authenticated book (2026-12-04)."""
from decimal import Decimal as D

from src import l5_live_safety as SAFE
from src import l5_btc5m_runner as R
from src import l5_btc5m_execution as X


def auth(bid="0.56", ask="0.57", age="0.08", upd="120", state="MARKET_STATE_OPEN"):
    return {"read": True, "bid": bid, "ask": ask, "bid_shares": "100",
            "ask_shares": "200", "book_updates": upd, "stream_age_s": age,
            "market_state": state, "source": "authenticated_ws"}


PUB = {"bid": D("0.51"), "ask": D("0.52"), "age_s": 0.5, "venue_tick": "0.01"}


def priced(a, public=PUB, prev=None):
    aq = SAFE.verified_auth_quote(a, public=public, prev_book_updates=prev)
    return aq, R.auth_priced_book(public, a, aq)


def test_divergence_with_fresh_auth_prices_on_auth():
    aq, (book, sized) = priced(auth())
    assert aq["ok"] and aq["public_agrees"] is False
    assert book["bid"] == D("0.56") and book["ask"] == D("0.57")
    assert book["price_source"] == "AUTH_WS"
    assert book["venue_tick"] == "0.01"           # constraints kept
    assert sized["ok"] and sized["bid_shares"] == "100"
    sb = R.step_book(book, sized)
    assert sb["auth_bid"] == D("0.56") and sb["price_source"] == "AUTH_WS"


def test_observed_rejection_down_never_priced_at_public_complement():
    # public 0.51/0.52, auth 0.56/0.57: DOWN at 1-0.52=0.48 crosses the
    # authenticated DOWN offer (1-0.56 = 0.44): refused, never repriced
    # (sizing was validated at the controller's price only).
    _, (book, _) = priced(auth())
    o, ref, note = X.auth_post_only_guard(
        {"side": "DOWN", "price": D("0.48"), "post_only": True}, book)
    assert ref == "AUTH_POST_ONLY_WOULD_CROSS" and o["price"] == D("0.48")
    # and the book the controller prices on is the auth one: its DOWN bid
    # (1 - auth ask = 0.43) passes
    assert X.auth_post_only_guard(
        {"side": "DOWN", "price": D("0.43"), "post_only": True}, book)[1] \
        is None


def test_join_auth_bid_allowed_unchanged():
    _, (book, _) = priced(auth())
    o, ref, note = X.auth_post_only_guard(
        {"side": "UP", "price": D("0.56"), "post_only": True}, book)
    assert ref is None and note is None and o["price"] == D("0.56")
    # DOWN joins its own best bid: 1 - auth ask = 0.43
    o, ref, note = X.auth_post_only_guard(
        {"side": "DOWN", "price": D("0.43"), "post_only": True}, book)
    assert ref is None and note is None


def test_ask_guard_at_and_above_ask():
    _, (book, _) = priced(auth())
    for px in ("0.57", "0.60"):
        o, ref, note = X.auth_post_only_guard(
            {"side": "UP", "price": D(px), "post_only": True}, book)
        assert ref == "AUTH_POST_ONLY_WOULD_CROSS" and o["price"] == D(px)


def test_guard_inactive_without_auth_pricing_or_for_takers():
    o = {"side": "UP", "price": D("0.90"), "post_only": True}
    assert X.auth_post_only_guard(o, dict(PUB))[0] is o
    t = {"side": "UP", "price": D("0.90"), "post_only": False}
    _, (book, _) = priced(auth())
    assert X.auth_post_only_guard(t, book)[0] is t


def test_stale_auth_refuses_and_quotes_nothing():
    aq, (book, sized) = priced(auth(age="2.5"))
    assert not aq["ok"] and aq["reason"] == "AUTH_BOOK_STALE"
    assert book["bid"] is None and book["ask"] is None
    assert book["book_reason"] == "AUTH_BOOK_STALE"
    assert sized["bid_shares"] is None


def test_unverified_auth_variants_refuse():
    cases = {
        "AUTH_BOOK_NOT_READ": {"read": False},
        "AUTH_BOOK_LOCKED": auth(bid="0.56", ask="0.56"),
        "AUTH_BOOK_CROSSED": auth(bid="0.58", ask="0.56"),
        "AUTH_BOOK_ONE_SIDED": auth(ask=None),
        "AUTH_BOOK_SEQUENCE_UNREADABLE": auth(upd=None),
        "MARKET_NOT_TRADABLE": auth(state="MARKET_STATE_CLOSED"),
        "AUTH_BOOK_OUT_OF_RANGE": auth(bid="0", ask="0.02"),
    }
    for want, a in cases.items():
        aq = SAFE.verified_auth_quote(a, public=PUB)
        assert not aq["ok"] and aq["reason"] == want, (want, aq)
    assert SAFE.verified_auth_quote(None)["reason"] == "AUTH_BOOK_UNREADABLE"


def test_sequence_regression_refuses():
    aq = SAFE.verified_auth_quote(auth(upd="100"), prev_book_updates="120")
    assert aq["reason"] == "AUTH_BOOK_SEQUENCE_REGRESSED"
    assert SAFE.verified_auth_quote(auth(upd="120"),
                                    prev_book_updates="120")["ok"]


def test_controller_holds_on_unpriced_book(monkeypatch):
    from src import l5_btc5m_controller as C
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    _, (book, _) = priced(auth(age="9"))
    d = C.decide(book=R.step_book(book, {}), t_in_window_s=10,
                 inventory={}, resting=[])
    assert d["why"] == "BOOK_UNUSABLE"


def test_executor_refuses_and_never_sends_a_crossing_maker(tmp_path, monkeypatch):
    """End to end through `_place`: the guard refuses before any cap, coid
    or wire, so nothing is sent at a price sizing did not validate."""
    sent = []

    class T:
        def __getattr__(self, n):
            def f(*a, **k):
                sent.append(n)
                raise AssertionError("transport touched: %s" % n)
            return f
    ex = X.Btc5mExecutor.__new__(X.Btc5mExecutor)
    _, (book, _) = priced(auth())
    ex._step_book = book
    ex._order_fault = lambda order, taker_ok: None
    rep = {"refused": []}
    ex.transport = T()
    ex._place("m", {"side": "UP", "price": D("0.57"), "qty": D("0.05"),
                    "post_only": True, "reason": "OPEN"}, None, rep)
    assert rep["refused"][0]["reason"] == "AUTH_POST_ONLY_WOULD_CROSS"
    assert sent == []
