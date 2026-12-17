"""Session._reread_step_book (L5_BTC5M_RESV_GROSS_LOSS_SPLIT, default OFF): wired into the executor only with the
flag on; builds the book exactly as the step's own (public quote, verified authenticated quote and sizes); a
raising read, or one with no age or no two-sided price, is refused by the executor after a withdrawal. Production runner + executor on
the stage-5 simulated venue (tests/test_l5_btc5m_stage5_scaled_e2e.Sim). OFFLINE."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_stage5_scaled_e2e as S5

FLAG = X.RESV_GROSS_LOSS_SPLIT_ENV
KEYS = ("bid", "ask", "bid_shares", "ask_shares")


def _sim(tmp_path, mp, on):
    if on:
        mp.setenv(FLAG, "ON")
    else:
        mp.delenv(FLAG, raising=False)
    sim = S5.Sim(tmp_path, mp, S5.oscillating)
    seen = []
    real = sim.ex.step

    def step(**k):
        #: the step's own book, and a re-read made at the same instant
        seen.append((dict(k["book"]), getattr(sim.ex, "book_reread_fn", None)))
        return real(**k)
    sim.ex.step = step
    return sim, seen


def test_wired_only_with_the_flag(tmp_path, monkeypatch):
    sim, seen = _sim(tmp_path, monkeypatch, on=False)
    sim.session.run()
    assert seen and all(fn is None for _b, fn in seen)
    assert not hasattr(sim.ex, "book_reread_fn")


def test_flag_on_rereads_build_the_steps_own_book(tmp_path, monkeypatch):
    sim, seen = _sim(tmp_path, monkeypatch, on=True)
    got = []
    real = sim.ex.step

    def step(**k):
        rep = real(**k)
        fn = sim.ex.book_reread_fn
        assert fn.__self__ is sim.session and fn.__func__ is type(sim.session)._reread_step_book
        got.append((dict(k["book"]), fn(S5.M0)))
        return rep
    sim.ex.step = step
    sim.session.run()
    assert got
    for own, again in got:
        #: the scripted book does not move within one instant: the re-read is the same book, same keys
        assert {k: own.get(k) for k in KEYS} == {k: again.get(k) for k in KEYS}
        assert set(own) == set(again)
    assert sim.session._reread_step_book("another-market")["reason"] == "BOOK_FOR_ANOTHER_MARKET"


def test_public_read_failure_reprices_on_the_verified_auth_quote_like_the_step(tmp_path, monkeypatch):
    """As the step itself: a failed PUBLIC read is replaced by the verified authenticated quote, so the re-read
    is still usable (the step's own rule, unchanged)."""
    sim, _seen = _sim(tmp_path, monkeypatch, on=True)
    sim.session.run()

    def boom(m):
        raise TimeoutError("read timed out")
    monkeypatch.setattr(sim.session, "book_fn", boom)
    why, bk = sim.ex._resv_after_withdraw(S5.M0, [], {"fills": []}, {})
    assert why is None and bk["bid"] is not None and bk["ask"] is not None


@pytest.mark.parametrize("kind,why", [("raise", "BOOK_REREAD_FAILED:RuntimeError"),
                                      ("unreadable_socket", "BOOK_UNREADABLE_AFTER_WITHDRAW"),
                                      ("both_fail", "BOOK_STALE_AFTER_WITHDRAW")])
def test_bad_reread_is_refused_by_the_executor(tmp_path, monkeypatch, kind, why):
    sim, _seen = _sim(tmp_path, monkeypatch, on=True)
    sim.session.run()
    if kind == "raise":
        def depth():
            raise RuntimeError("socket gone")
        monkeypatch.setattr(sim.session, "book_depth", depth)
    else:
        #: the authenticated book cannot be read: no verified quote, no sizes
        monkeypatch.setattr(sim.session, "book_depth", lambda: {"ok": False, "reason": "WS_UNREADABLE"})
        if kind == "both_fail":
            def boom(m):
                raise TimeoutError("read timed out")
            monkeypatch.setattr(sim.session, "book_fn", boom)
    tr = {}
    r = sim.ex._resv_after_withdraw(S5.M0, [], {"fills": []}, tr)
    assert r == (why, None), (r, tr)
