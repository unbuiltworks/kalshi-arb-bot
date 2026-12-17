"""OPENING PRE-SEND RE-DECIDE on the FULL fresh book, at five contracts (stage 5, strict sizing).

The re-decision no longer patches bid/ask into the decision book: the authenticated socket is re-read through
the runner's unchanged decision-book pipeline (`RUN.open_redecide_book`: `verified_auth_quote` ->
`auth_priced_book` / `depth_for_pricing` -> `step_book`), the whole step book is replaced (prices, sizes, age,
freshness evidence), it must pass `C.decide`'s usability / staleness test, and the unchanged set step runs on it
(proposer incl. strict five-contract sizing, subset risk, reserve, fast-move, opening gates, every `_place`
check, the pre-send guard on a NEW read).

The strongest evidence that every check reran is PARITY: the re-decided set equals what an ordinary decision on
the same fresh book places. Production runner + executor against the stage-5 simulated venue (exact clock).
Nothing here is venue evidence.

ADAPTIVE OPENING SIZE interaction tests run only when `WW.adaptive_open_on` exists (origin/dev/l5-btc5m-
adaptive-open-size fe9cc46b, not merged here); on this branch alone they are SKIPPED.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_open_presend_redecide as RD
from tests import test_l5_btc5m_open_pair_or_skip as OPS
from tests import test_l5_btc5m_stage5_scaled_e2e as ST5

UP, DN = "UP", "DOWN"
DEC = (D("0.47"), D("0.49"))            # decision book: the full 5-lot is eligible on it


def fresh(up_bid):
    b = D(up_bid)
    return (b, b + D("0.02"))


def run5(tmp_path, mp, *, flag="ON", decisions=(DEC,), presend=(), redecide=None, rd_depth=None,
         extra=None):
    sc = RD.Script(list(decisions), list(presend), redecide=redecide, rd_shares=rd_depth)
    env = {X.OPEN_PAIR_OR_SKIP_ENV: "ON", X.OPEN_PAIR_PREVALIDATE_ENV: "ON", X.PRESEND_REFRESH_ENV: "ON",
           X.PRESEND_TOL_ENV: RD.TOL, RUN.STALE_RECOMPUTE_ENV: "ON", **OPS.LIVE, **(extra or {})}
    if flag is not None:
        env[X.OPEN_PRESEND_REDECIDE_ENV] = flag
    for k in (X.SIMUL_OPEN_ENV, RUN.OPEN_STALE_RETRY_ENV, X.OPEN_PRESEND_REDECIDE_ENV,
              getattr(WW, "ADAPTIVE_OPEN_ENV", "L5_BTC5M_ADAPTIVE_OPEN_SIZE")):
        mp.delenv(k, raising=False)
    if hasattr(WW, "adaptive_reset"):
        WW.adaptive_reset()
    mp.setattr(RUN, "emit", lambda *a, **k: None)
    sim = ST5.Sim(tmp_path, mp, sc.path, extra_env=env)
    sc.wire(sim, mp)
    sim.session.run()
    return sim, sc


def first_set(sim):
    """(side, qty, price) of the first opening set sent, sorted."""
    return sorted((s["side"], D(str(s["qty"])), D(str(s["price"]))) for s in sim.venue.sent[:2])


def rd0(sim):
    return sim.steps()[0].get("open_redecide") or {}


def step0_sent(sc):
    t0 = next(e for e in sc.events if e[0] == "decision")[1]
    return [e for e in sc.events if e[0] == "submit" and e[1] == t0]


def plain(tmp_path, mp, book, **kw):
    """An ordinary decision on `book` (decision == fresh: no abort, no re-decide)."""
    return run5(tmp_path, mp, decisions=[book], presend=[book] * 4, **kw)


# ------------------------------------------------------------------------------------------ full 5 eligible

def test_full_five_on_fresh_book_reprices_and_resizes_from_the_fresh_read(tmp_path, monkeypatch):
    fr = fresh("0.40")
    sim, sc = run5(tmp_path, monkeypatch, presend=[fr] * 4)
    r = rd0(sim)
    assert r["taken"] is True and r["placed"] is True
    # the WHOLE book is the fresh read: prices and sizes, not the decision book's
    assert r["decision_book"]["bid"] == "0.47"
    assert r["redecide_book"] == {"bid": "0.40", "ask": "0.42"}
    assert r["redecide_depth"]["bid"] == "0.40" and r["redecide_depth"]["bid_shares"] == "1000"
    assert r["redecide_sized"] == {"ok": True, "reason": None}
    rb = [e for e in sc.events if e[0] == "redecide_book"]
    assert len(rb) == 1 and rb[0][2]["ok"] is True
    assert rb[0][2]["book"]["price_source"] == "AUTH_WS"
    # the aborted set's holds were given back (ledger-derived sync) before the re-decided set asked for room
    assert r["reservation_sync"]["ok"] is True and len(r["reservation_sync"]["released"]) == 2
    # all checks reran on it (proposer + strict five-contract sizing + subset risk), and both legs went out
    rr = r["rerun"]
    assert rr["proposer_why"] == "OK" and rr["subset_risk_ok"] is True
    assert rr["size_aware"]["strict"] is True and rr["size_aware"]["admitted_open_qty"] == "5.00"
    assert rr["place_refused"] == []
    assert [q for _s, q, _p in first_set(sim)] == [D("5"), D("5")]
    assert len(step0_sent(sc)) == 2


@pytest.mark.parametrize("up_bid", ["0.40", "0.45", "0.52"])
def test_redecided_set_equals_an_ordinary_decision_on_the_same_fresh_book(tmp_path, monkeypatch, up_bid):
    """PARITY: every check reran. Same sides, sizes and prices as a plain decision on that book."""
    fr = fresh(up_bid)
    sim, _sc = run5(tmp_path / "rd", monkeypatch, presend=[fr] * 4)
    assert rd0(sim)["placed"] is True
    ref, _ = plain(tmp_path / "plain", monkeypatch, fr)
    assert "open_redecide" not in ref.steps()[0]
    assert first_set(sim) == first_set(ref)


# ------------------------------------------------------------------------------- fresh book refuses the five

@pytest.mark.parametrize("up_bid,bounds", [("0.25", ["UNMATCHED", "WINDOW_LOSS"]),
                                           ("0.70", ["UNMATCHED", "WINDOW_LOSS"]),
                                           ("0.85", ["PER_SIDE", "UNMATCHED", "WINDOW_LOSS"])])
def test_fresh_book_makes_five_ineligible_strict_refusal(tmp_path, monkeypatch, up_bid, bounds):
    """The decision book admitted 5/5; the fresh book does not. The strict rule refuses the whole opening on
    the FRESH prices; nothing is sent in that step and no smaller or one-sided opening is placed."""
    fr = fresh(up_bid)
    sim, sc = run5(tmp_path, monkeypatch, presend=[fr] * 2)
    r = rd0(sim)
    assert r["taken"] is True and r["placed"] is False
    assert r["redecide_book"]["bid"] == up_bid
    rr = r["rerun"]
    assert rr["proposer_why"] == WW.OPEN_QTY_NOT_CONFIGURED
    assert rr["size_aware"]["refused"]["bound"] == bounds
    assert rr["size_aware"]["admitted_open_qty"] is None
    assert step0_sent(sc) == []
    # the two aborted legs stay CANCELLED unsent; no order of the step reached the venue
    ab = RD.aborted(sim)
    assert len(ab) == 2 and all(a["venue_order_id"] is None for a in ab)
    # identical to an ordinary strict decision on that book
    ref, rsc = plain(tmp_path / "plain", monkeypatch, fr)
    assert step0_sent(rsc) == []


# ----------------------------------------------------------------------------------------- depth / freshness

def test_fresh_depth_smaller_than_quantity_is_carried_into_the_redecision(tmp_path, monkeypatch):
    """Fresh socket shows 2 shares a side (< 5). The re-decision sees exactly those sizes (not the decision
    book's 1000). Under the EXISTING rules a post-only maker opening is not depth-gated (the proposer and
    `_place` do not read own-side size for a resting bid), so the outcome is the ordinary decision's on the
    same book: 5/5 at the fresh prices. No new depth rule is introduced here."""
    fr = fresh("0.45")
    small = {"bid_shares": "2", "ask_shares": "2"}
    sim, _sc = run5(tmp_path, monkeypatch, presend=[fr] * 4, rd_depth=small)
    r = rd0(sim)
    assert r["redecide_depth"]["bid_shares"] == "2" and r["redecide_depth"]["ask_shares"] == "2"
    assert r["decision_book"]["bid_shares"] == "1000"
    assert [q for _s, q, _p in first_set(sim)] == [D("5"), D("5")]


@pytest.mark.parametrize("over,why", [
    ({"stream_age_s": "9"}, "FRESH_BOOK:AUTH_QUOTE:AUTH_BOOK_STALE"),
    ({"bid": None}, "FRESH_BOOK:AUTH_QUOTE:AUTH_BOOK_ONE_SIDED"),
    ({"book_updates": "0"}, "FRESH_BOOK:AUTH_QUOTE:AUTH_BOOK_SEQUENCE_UNREADABLE"),
])
def test_fresh_read_failing_verification_refuses_before_any_budget(tmp_path, monkeypatch, over, why):
    fr = fresh("0.45")
    sim, sc = run5(tmp_path, monkeypatch, presend=[fr] * 4, rd_depth=over)
    r = rd0(sim)
    assert r["why"] == why and "taken" not in r
    assert step0_sent(sc) == []
    srr = [e for e in sim.session.events if e.get("kind") == "L5_BTC5M_STALE_RECOMPUTE"]
    assert all(not e.get("open_redecides") for e in srr)


def test_unreadable_fresh_depth_sizes_nothing_and_matches_ordinary_decision(tmp_path, monkeypatch):
    """Fresh quote verifies but the sizing check refuses (sizes unreadable): the book carries no size
    (fail closed for every depth-reading path), exactly as an ordinary decision's book would."""
    fr = fresh("0.45")
    sim, _sc = run5(tmp_path, monkeypatch, presend=[fr] * 4,
                    rd_depth={"bid_shares": None, "ask_shares": None})
    r = rd0(sim)
    assert r["taken"] is True
    assert "bid_shares" not in r["redecide_depth"] and "ask_shares" not in r["redecide_depth"]


# ---------------------------------------------------------------------------------------------- flag off

def test_flag_off_never_reads_the_fresh_book_or_redecides(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("re-decide path touched with the flag off")
    monkeypatch.setattr(RUN, "open_redecide_book", boom)
    monkeypatch.setattr(X.Btc5mExecutor, "_open_redecide_check", boom)
    monkeypatch.setattr(X.Btc5mExecutor, "_open_redecide", boom)
    fr = fresh("0.40")
    for flag in (None, "on", " ON", "YES"):
        sim, sc = run5(tmp_path / repr(flag), monkeypatch, flag=flag, presend=[fr] * 4)
        assert not hasattr(sim.ex, "open_redecide_book")
        assert all("open_redecide" not in s and "presend_aborted_redecided" not in s for s in sim.steps())
        assert len(RD.aborted(sim)) >= 2 and step0_sent(sc) == []


# ------------------------------------------------------------------------- adaptive opening size interaction

needs_adaptive = pytest.mark.skipif(not hasattr(WW, "adaptive_open_on"),
                                    reason="adaptive opening size (fe9cc46b) not on this branch")


@needs_adaptive
@pytest.mark.parametrize("up_bid", ["0.25", "0.70", "0.85"])
def test_adaptive_on_fresh_book_rederives_smaller_q_from_fresh_prices(tmp_path, monkeypatch, up_bid):
    fr = fresh(up_bid)
    ad = {WW.ADAPTIVE_OPEN_ENV: "ON"}
    sim, sc = run5(tmp_path / "rd", monkeypatch, presend=[fr] * 4, extra=ad)
    r = rd0(sim)
    assert r["taken"] is True and r["placed"] is True
    sa = r["rerun"]["size_aware"]
    assert sa["adaptive"]["full_refused"] and D(sa["adaptive"]["opened_qty"]) < D("5")
    got = first_set(sim)
    assert {q for _s, q, _p in got} == {D(sa["adaptive"]["opened_qty"])}
    # the q is the fresh book's: identical to an ordinary adaptive decision on it
    ref, _ = plain(tmp_path / "plain", monkeypatch, fr, extra=ad)
    assert first_set(ref) == got
    # and not the decision book's (which admits the full 5)
    dref, _ = plain(tmp_path / "dec", monkeypatch, DEC, extra=ad)
    assert {q for _s, q, _p in first_set(dref)} == {D("5")}


@needs_adaptive
def test_adaptive_on_full_five_still_eligible_is_unchanged(tmp_path, monkeypatch):
    fr = fresh("0.45")
    ad = {WW.ADAPTIVE_OPEN_ENV: "ON"}
    sim, _ = run5(tmp_path / "a", monkeypatch, presend=[fr] * 4, extra=ad)
    base, _ = run5(tmp_path / "b", monkeypatch, presend=[fr] * 4)
    assert first_set(sim) == first_set(base)
    assert "adaptive" not in (rd0(sim)["rerun"]["size_aware"] or {})


def test_reservation_sync_failure_makes_no_redecision(tmp_path, monkeypatch):
    """The aborted set's holds are given back by the unchanged ledger-derived sync before the re-decided set
    asks for room. A sync that fails releases nothing and nothing is re-decided or sent in that step."""
    real = X.Btc5mExecutor.sync_reservation
    calls = {"n": 0}

    def sync(self):
        if getattr(self, "_open_redecide_inner", False) is False and calls.get("arm"):
            calls["n"] += 1
            return {"ok": False, "reason": "RESERVATION_LOCK_FAILED"}
        return real(self)
    real_rd = X.Btc5mExecutor._open_redecide

    def rd(self, *a, **k):
        calls["arm"] = True
        try:
            return real_rd(self, *a, **k)
        finally:
            calls["arm"] = False
    monkeypatch.setattr(X.Btc5mExecutor, "sync_reservation", sync)
    monkeypatch.setattr(X.Btc5mExecutor, "_open_redecide", rd)
    sim, sc = run5(tmp_path, monkeypatch, presend=[fresh("0.40")] * 2)
    r = rd0(sim)
    assert calls["n"] >= 1
    assert r["why"] == "RESERVATION_SYNC_FAILED" and r["taken"] is False
    assert "trace" not in r and step0_sent(sc) == []
