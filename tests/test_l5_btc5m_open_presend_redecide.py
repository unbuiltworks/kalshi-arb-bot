"""L5_BTC5M_OPEN_PRESEND_REDECIDE (default OFF): after a flat deferred OPEN_2S
set is aborted PRESEND_BOOK_STALE (unchanged), ONE immediate re-decision is
made on the verified fresh quote that judged the set stale; the unchanged
proposer prices it and both legs go through `_place` and the unchanged
pre-send check on a NEW read before any POST.

Reproduces the live btc5m-p5x6-20261217-1500z 15:00Z refusal sequence
(decision book vs moved pre-send book). Production runner + executor +
Win-Win against the fix2 simulated venue (exact clock). Times are SIMULATED
mechanism figures, not venue latency evidence.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_exec_corrections_v3 as V3
from tests import test_l5_btc5m_open_pair_or_skip as OPS
from tests import test_l5_btc5m_size_ab_integration as S

UP, DN = "UP", "DOWN"
TOL = "1,2"


def book(up_bid, dn_bid):
    """UP-terms book from the two own-side bids (DOWN bid = 1 - UP ask)."""
    return D(up_bid), D("1") - D(dn_bid)


#: live 15:00Z presend_aborted rows: (t, UP px, UP why, UP bid dec->now,
#: DOWN px, DOWN why, DOWN bid dec->now); None = not in the live record
LIVE = [
    ("15:00:10", "0.35", "PRESEND_TOUCH_MOVED", ("0.39", "0.45"),
     "0.55", "PRESEND_WOULD_CROSS", (None, None)),
    ("15:00:11", "0.43", "PRESEND_TOUCH_MOVED", ("0.48", "0.51"),
     "0.46", "PRESEND_TOUCH_MOVED", ("0.51", "0.47")),
    ("15:00:15", "0.36", "PRESEND_TOUCH_MOVED", ("0.41", "0.44"),
     "0.53", "PRESEND_TOUCH_MOVED", ("0.58", "0.55")),
    ("15:00:18", "0.43", "PRESEND_TOUCH_MOVED", ("0.48", "0.43"),
     "0.46", "PRESEND_TOUCH_MOVED", ("0.51", "0.55")),
    ("15:00:22", "0.39", "PRESEND_TOUCH_MOVED", ("0.44", "0.48"),
     "0.50", "PRESEND_TOUCH_MOVED", ("0.55", "0.51")),
    ("15:00:25", "0.42", "PRESEND_TOUCH_MOVED", ("0.47", "0.41"),
     "0.47", "PRESEND_TOUCH_MOVED", ("0.52", "0.57")),
    ("15:00:29", "0.36", "PRESEND_TOUCH_MOVED", ("0.40", "0.38"),
     "0.55", "PRESEND_SIBLING_STALE", (None, None)),
    ("15:00:36", "0.37", "PRESEND_TOUCH_MOVED", ("0.41", "0.37"),
     "0.53", "PRESEND_TOUCH_MOVED", ("0.57", "0.62")),
    ("15:00:43", "0.35", "PRESEND_WOULD_CROSS", (None, None),
     "0.56", "PRESEND_TOUCH_MOVED", ("0.60", "0.65")),
]
#: values the live record does not carry, chosen consistent with its whys
#: (DOWN 0.55 crossing at 15:00:10 => DOWN ask <= 0.55 => UP bid >= 0.45;
#: UP 0.35 crossing at 15:00:43 => UP ask <= 0.35 => DOWN bid >= 0.65)
FILL = {0: {"dn": ("0.59", "0.51")}, 6: {"dn": ("0.59", "0.59")},
        8: {"up": ("0.39", "0.33")}}


def live_books():
    """[(decision book, fresh book)] in UP terms, one per live attempt."""
    out = []
    for i, r in enumerate(LIVE):
        u = r[3] if r[3][0] else FILL[i]["up"]
        d = r[6] if r[6][0] else FILL[i]["dn"]
        out.append((book(u[0], d[0]), book(u[1], d[1])))
    return out


def e2e_books():
    """The live UP own-bid motion of each attempt on a 6-tick spread: the
    simulated proposer (2 ticks under each own-side bid, pair-cost gated)
    opens on it, and the moves give the live refusal kinds (row 15:00:29:
    UP -2 ticks refused, DOWN +2 within tolerance -> SIBLING_STALE)."""
    out = []
    for i, r in enumerate(LIVE):
        u = r[3] if r[3][0] else FILL[i]["up"]
        sp = D("0.06")
        out.append(((D(u[0]), D(u[0]) + sp), (D(u[1]), D(u[1]) + sp)))
    return out


# ------------------------------------------------------------ pure reproduction

def test_live_1500z_refusals_reproduce_exactly_under_the_deployed_rule(
        monkeypatch):
    """Every live leg's refusal follows from the unchanged guard on
    (decision book, fresh book) at the live order price, TOL 1,2."""
    monkeypatch.setenv(X.PRESEND_TOL_ENV, TOL)
    tol = X.presend_touch_tol()
    assert tol == (1, 2)
    for (r, (dec, fr)) in zip(LIVE, live_books()):
        dbook = {"bid": dec[0], "ask": dec[1]}
        fresh = {"ok": True, "bid": fr[0], "ask": fr[1]}
        for side, px, why in ((UP, r[1], r[2]), (DN, r[4], r[5])):
            f = X.presend_book_fault(side, D(px), dbook, fresh, tol=tol)
            if why == "PRESEND_SIBLING_STALE":
                assert f is None, (r[0], side)    # only the sibling was stale
            else:
                assert f is not None and f["why"] == why, (r[0], side, f)
            if why == "PRESEND_TOUCH_MOVED":
                live = r[3] if side == UP else r[6]
                assert (f["own_bid_at_decision"], f["own_bid_now"]) == live


def test_the_same_prices_redecided_on_each_fresh_book_pass_when_it_holds(
        monkeypatch):
    """Priced on the fresh book with the decision offsets, every live set
    passes the UNCHANGED guard when the book holds through the re-decide,
    and is refused again when it moves like the live book did."""
    monkeypatch.setenv(X.PRESEND_TOL_ENV, TOL)
    tol = X.presend_touch_tol()
    bks = live_books()
    for i, (r, (dec, fr)) in enumerate(zip(LIVE, bks)):
        fbook = {"bid": fr[0], "ask": fr[1]}
        for side, px in ((UP, D(r[1])), (DN, D(r[4]))):
            dbid = X._own_side_bid_ask(side, dec[0], dec[1])[0]
            fbid, fask = X._own_side_bid_ask(side, fr[0], fr[1])
            npx = fbid - (dbid - px)                     # same offset
            assert npx < fask
            assert X.presend_book_fault(side, npx, fbook,
                                        {"ok": True, **fbook}, tol=tol) is None
        if i + 1 < len(bks):
            nxt = bks[i + 1][1]
            moved = [X.presend_book_fault(
                s, X._own_side_bid_ask(s, fr[0], fr[1])[0] - D("0.02"),
                fbook, {"ok": True, "bid": nxt[0], "ask": nxt[1]}, tol=tol)
                for s in (UP, DN)]
            if any(m is not None for m in moved):
                assert all(m is None or m["why"] in X.OPEN_REDECIDE_WHYS
                           for m in moved)


def test_switch_spelling():
    assert X.open_presend_redecide_on({}) is False
    for v in ("", "on", "1", "true", " ON", "ON "):
        assert X.open_presend_redecide_on({X.OPEN_PRESEND_REDECIDE_ENV: v}) \
            is False
    assert X.open_presend_redecide_on({X.OPEN_PRESEND_REDECIDE_ENV: "ON"})


# ------------------------------------------------------------ end to end

class Script:
    """The book the session decides on is the current scripted decision
    book (public record and authenticated socket agree on it). Pre-send
    reads (`verified_auth_quote` without `public`) take the scripted fresh
    books in order, then the current decision book. After the two pre-send
    reads of a decision, the next scripted decision book becomes current."""

    def __init__(self, decisions, presend, redecide=None, rd_shares=None):
        self.decisions, self.presend = list(decisions), list(presend)
        self.cur = self.decisions.pop(0)
        self.events = []
        self.venue_calls = []
        self._since = 0
        #: the FULL re-decide read (socket snapshot): by default the last
        #: fresh pre-send book; `redecide` scripts it explicitly, and
        #: `rd_shares` = {snapshot key: value} overrides its socket fields
        #: (sizes, stream age, ...)
        self.redecide = list(redecide or ())
        self.rd_shares = rd_shares
        self._last_presend = None
        self._rd = None

    def path(self, t):
        q = self._rd if self._rd is not None else self.cur
        return {"bid": q[0], "ask": q[1], "age_s": 0.1}

    def wire(self, sim, mp):
        real = RUN.SAFE.verified_auth_quote

        def vq(depth, public=None, **kw):
            if public is not None and self._rd is not None:
                r = real(depth, public=public, **kw)
                self.events.append(("redecide_read", sim.clock(),
                                    r.get("bid"), r.get("ask")))
                return r
            if public is not None:
                r = real(depth, public=public, **kw)
                self._since = 0
                self.events.append(("decision", sim.clock(), r.get("bid"),
                                    r.get("ask")))
                return r
            r = dict(real(depth, **kw))
            q = self.presend.pop(0) if self.presend else self.cur
            self._last_presend = q
            if r.get("ok"):
                r["bid"], r["ask"] = q
            self.events.append(("presend", sim.clock(), r.get("bid"),
                                r.get("ask")))
            self._since += 1
            if self._since == 2 and self.decisions:
                self.cur = self.decisions.pop(0)
            return r
        mp.setattr(RUN.SAFE, "verified_auth_quote", vq)
        real_rb = RUN.open_redecide_book

        def rb(sess):
            self._rd = (self.redecide.pop(0) if self.redecide
                        else self._last_presend)
            real_bd = sess.book_depth
            ov = dict(self.rd_shares or {})
            if ov:
                def bd():
                    d = dict(real_bd())
                    d.update(ov)
                    return d
                sess.book_depth = bd
            try:
                got = real_rb(sess)
                self.events.append(("redecide_book", sim.clock(), got))
                return got
            finally:
                self._rd = None
                if ov:
                    del sess.book_depth
        mp.setattr(RUN, "open_redecide_book", rb)
        sub = sim.venue.submit

        def submit(intent):
            self.events.append(("submit", sim.clock(), intent.get("side"),
                                intent.get("price")))
            return sub(intent)
        sim.venue.submit = submit
        for name in ("open_orders", "positions", "order", "cancel"):
            fn = getattr(sim.venue, name)

            def wrap(*a, _fn=fn, _n=name, **k):
                self.venue_calls.append((_n, sim.clock()))
                return _fn(*a, **k)
            setattr(sim.venue, name, wrap)


def _sim(tmp_path, mp, path, *, flag, recompute="ON", window_s=None):
    for k, v in OPS.LIVE.items():
        mp.setenv(k, v)
    mp.setenv(X.OPEN_PAIR_OR_SKIP_ENV, "ON")
    mp.setenv(X.OPEN_PAIR_PREVALIDATE_ENV, "ON")
    mp.setenv(X.PRESEND_REFRESH_ENV, "ON")
    mp.setenv(X.PRESEND_TOL_ENV, TOL)
    mp.delenv(X.SIMUL_OPEN_ENV, raising=False)
    mp.delenv(RUN.OPEN_STALE_RETRY_ENV, raising=False)
    for env, val in ((RUN.STALE_RECOMPUTE_ENV, recompute),
                     (X.OPEN_PRESEND_REDECIDE_ENV, flag)):
        if val is None:
            mp.delenv(env, raising=False)
        else:
            mp.setenv(env, val)
    if window_s is not None:
        mp.setattr(RUN, "WINDOW_S", window_s)
    mp.setattr(RUN, "emit", lambda *a, **k: None)
    return S._sim(tmp_path, mp, path, size_on=False)


def aborted(sim):
    return [r for r in sim.ex._ledger["orders"].values()
            if r.get("presend_abort")]


def first_submit(sc):
    return next(e for e in sc.events if e[0] == "submit")


def summary(sim):
    out = [s for s in getattr(sim, "logged", ())]
    return out


def run(tmp_path, mp, *, flag, decisions, presend, redecide=None,
        rd_shares=None, **kw):
    sc = Script(decisions, presend, redecide=redecide, rd_shares=rd_shares)
    sim = _sim(tmp_path, mp, sc.path, flag=flag, **kw)
    sc.wire(sim, mp)
    srr = {}
    real_end = RUN.stale_recompute_end

    def end(sess):
        st = getattr(sess, "_srr", None)
        if st is not None:
            srr.update(n=st["n"], held=dict(st["held"]),
                       open_redecides=st.get("open_redecides"))
        return real_end(sess)
    mp.setattr(RUN, "stale_recompute_end", end)
    sim.session.run()
    return sim, sc, srr


def test_flag_off_all_nine_live_sets_are_refused_as_live(tmp_path,
                                                          monkeypatch):
    """OFF = deployed d42b1a5: each live decision book, met by its live
    fresh book at pre-send, is refused PRESEND_BOOK_STALE as a whole set;
    no re-decide happens and the recompute cap (3) is what it was."""
    bks = e2e_books()
    sim, sc, srr = run(tmp_path, monkeypatch, flag=None,
                       decisions=[d for d, _f in bks],
                       presend=[f for _d, f in bks for _leg in (0, 1)])
    # REWRITTEN (owner requirement 2026-12-26: attempts aborted before
    # sending are bounded per window in EVERY mode, X.WINDOW_ABORT_LIMIT = 6).
    # This replay used to pin eighteen aborted legs (all nine live sets) and
    # then a first POST. Now the first three sets are refused exactly as
    # before, and after six aborted legs no further opening is attempted in
    # the window: nothing is sent at all.
    ab = aborted(sim)
    assert len(ab) == X.WINDOW_ABORT_LIMIT == 6 < 2 * len(LIVE)
    assert all(r["state"] == X.CANCELLED and r["venue_order_id"] is None
               for r in ab)
    sides = [r["side"] for r in ab]
    assert sides.count(UP) == sides.count(DN) == 3
    whys = {r["presend_abort"]["why"] for r in ab}
    assert whys <= X.OPEN_REDECIDE_WHYS
    assert srr["n"] <= RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_DEFAULT
    assert srr["open_redecides"] is None
    assert sim.venue.sent == []
    assert len(sim.ex._ledger["orders"]) == X.WINDOW_ABORT_LIMIT
    # the later live books were still decided on, and refused by the bound
    dec_n = len([e for e in sc.events if e[0] == "decision"])
    assert dec_n >= 3 + 1


def test_flag_on_stable_fresh_book_is_priced_and_sent_at_once(tmp_path,
                                                              monkeypatch):
    """15:00:10: decision UP bid .39 -> fresh UP bid .45 (DOWN .55 -> .49).
    ON: the set is aborted exactly as before, then re-priced on the fresh
    book and passes the unchanged guard on a NEW read (book held)."""
    dec, fr = e2e_books()[0]
    sim, sc, srr = run(tmp_path, monkeypatch, flag="ON", decisions=[dec],
                       presend=[fr, fr, fr, fr])
    ab = aborted(sim)
    assert len(ab) == 2 and {r["side"] for r in ab} == {UP, DN}
    assert all(r["state"] == X.CANCELLED and r["venue_order_id"] is None
               for r in ab)
    subs = [e for e in sc.events if e[0] == "submit"][:2]
    # priced by the unchanged proposer off the FRESH book (2 ticks under
    # its own-side bid), never off the decision book
    assert sorted((s[2], D(str(s[3]))) for s in subs) == [
        (DN, D("0.47")), (UP, D("0.43"))]
    pres = [e for e in sc.events if e[0] == "presend"]
    assert len([p for p in pres if p[1] <= subs[0][1]]) == 4  # 2 + 2 NEW
    assert srr["open_redecides"] == 1 and srr["n"] == 1
    # the redecided set leaves no stale refusal for the recompute to chase
    assert "OPEN_REDECIDE_WINDOW_CAP" not in srr["held"]
    t_dec = next(e for e in sc.events if e[0] == "decision")[1]
    assert subs[0][1] - t_dec == 0.0
    st0 = sim.steps()[0]
    assert st0["open_redecide"]["taken"] is True
    assert st0["open_redecide"]["redecide_book"] == {"bid": "0.45",
                                                     "ask": "0.51"}
    assert len(st0["presend_aborted_redecided"]) == 2
    assert "presend_aborted" not in st0
    sent = {s["client_order_id"] for s in sim.venue.sent}
    assert not sent & {c for c, r in sim.ex._ledger["orders"].items()
                       if r.get("presend_abort")}


def test_flag_on_book_moves_again_is_refused_no_relaxation(tmp_path,
                                                          monkeypatch):
    """15:00:11 -> 15:00:15: the fresh book moves again before the
    re-decide's own pre-send read: refused by the unchanged guard."""
    bks = e2e_books()
    dec, fr = bks[1]
    _d2, fr2 = bks[2]
    sim, sc, srr = run(tmp_path, monkeypatch, flag="ON", decisions=[dec],
                       presend=[fr, fr, fr2, fr2])
    ab = aborted(sim)
    assert len(ab) == 4                         # both sets, both legs
    second = ab[2:]
    assert {r["presend_abort"]["why"] for r in second} <= \
        X.OPEN_REDECIDE_WHYS
    first_sub = first_submit(sc)
    pres_before = [p for p in sc.events if p[0] == "presend"
                   and p[1] <= first_sub[1]]
    assert len(pres_before) >= 4
    # one re-decide (step cap), then the existing recompute; both counted
    # against the same per-window cap (3), which is not raised
    assert srr["open_redecides"] >= 1
    assert srr["n"] <= RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_DEFAULT


def test_flag_on_full_live_sequence_cap_is_unchanged(tmp_path, monkeypatch):
    """All nine live books with the book moving every read: the re-decides
    are refused like everything else and never exceed the window cap."""
    bks = e2e_books()
    fresh = []
    for i, (_d, f) in enumerate(bks):
        nxt = bks[(i + 1) % len(bks)][1]
        fresh += [f, f, nxt, nxt]
    sim, sc, srr = run(tmp_path, monkeypatch, flag="ON",
                       decisions=[d for d, _f in bks], presend=fresh)
    assert srr["n"] <= RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_DEFAULT
    assert srr["open_redecides"] <= RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_DEFAULT
    for r in aborted(sim):
        assert r["state"] == X.CANCELLED and r["venue_order_id"] is None


def test_flag_on_without_recompute_state_is_never_taken(tmp_path,
                                                        monkeypatch):
    """No stale-recompute state (switch off): there is no window budget to
    count against, so no re-decide is made (fail closed)."""
    dec, fr = e2e_books()[0]
    sim, sc, srr = run(tmp_path, monkeypatch, flag="ON", decisions=[dec],
                       presend=[fr, fr], recompute=None)
    ab = aborted(sim)
    assert len(ab) == 2
    rd = [s_["open_redecide"] for s_ in sim.steps() if "open_redecide" in s_]
    #: the full fresh book is read (and refused) before the budget is
    #: taken; with no recompute state there is neither
    assert rd and rd[0]["why"] == "FRESH_BOOK:NO_RECOMPUTE_STATE"
    t_dec = next(e for e in sc.events if e[0] == "decision")[1]
    assert first_submit(sc)[1] - t_dec >= RUN.STEP_S


def test_latency_before_after(tmp_path, monkeypatch):
    """MEASURED on the simulated clock: decision book -> first opening POST
    after one stale refusal, and venue calls made in between."""
    import time
    dec, fr = e2e_books()[0]
    out = {}
    wall = []
    real = X.Btc5mExecutor._open_redecide

    def timed(self, *a, **k):
        t0 = time.perf_counter()
        try:
            return real(self, *a, **k)
        finally:
            wall.append(time.perf_counter() - t0)
    for flag in (None, "ON"):
        with monkeypatch.context() as mp:
            mp.setattr(X.Btc5mExecutor, "_open_redecide", timed)
            sim, sc, srr = run(tmp_path / str(flag), mp, flag=flag,
                               decisions=[dec], presend=[fr, fr, fr, fr])
            t_dec = next(e for e in sc.events if e[0] == "decision")[1]
            t_sub = first_submit(sc)[1]
            calls = [c for c in sc.venue_calls if t_dec <= c[1] <= t_sub]
            decs = [e for e in sc.events if e[0] == "decision"
                    and t_dec < e[1] <= t_sub]
            out[flag] = (t_sub - t_dec, len(calls), len(decs))
    print("SIMULATED decision->POST after one stale set: OFF %.3f s, %d "
          "venue reads, %d extra decision reads; ON %.3f s, %d venue reads,"
          " %d extra decision reads; re-decide in-process wall %.1f ms "
          "(abort -> re-priced set through _place + NEW pre-send read)"
          % (out[None] + out["ON"] + (1000 * wall[0],)))
    assert len(wall) == 1
    assert out["ON"][0] == 0.0 and out[None][0] >= 0.25
    assert out["ON"][2] == 0 and out[None][2] >= 1
    assert out["ON"][1] <= out[None][1]


# ------------------------------------------------------------ eligibility (unit)

class FakeEx:
    _ledger_ok = True
    halted_reason = None
    _open_redecide_inner = False

    def __init__(self, inv=None, live=None, take=lambda: None, rows=None):
        self._inv = inv or {UP: {"qty": D("0")}, DN: {"qty": D("0")}}
        self._live = live or {}
        self.open_redecide_take = take
        self.open_redecide_book = lambda: {
            "ok": True, "book": {"bid": D("0.45"), "ask": D("0.51"),
                                 "age_s": D("0.05"), "bid_shares": "9",
                                 "ask_shares": "9"},
            "sized": {"ok": True, "reason": None}}
        self.params = X.C.Params()
        self._ledger = {"orders": rows or {
            "a": {"state": X.CANCELLED, "venue_order_id": None,
                  "filled_qty": "0"},
            "b": {"state": X.CANCELLED, "venue_order_id": None,
                  "filled_qty": "0"}}}
        self.taken = 0

    _open_redecide_full_book = X.Btc5mExecutor._open_redecide_full_book

    def inventory(self, market):
        return self._inv

    def live_orders(self):
        return self._live


STALE = [{"why": "PRESEND_TOUCH_MOVED"}, None]
FRESH = [{"ok": True, "bid": D("0.45"), "ask": D("0.51")},
         {"ok": True, "bid": D("0.45"), "ask": D("0.51")}]
REP = {"presend_aborted": [{"client_order_id": "a"},
                           {"client_order_id": "b"}]}


def check(ex, faults=STALE, fresh=FRESH, rep=None):
    return X.Btc5mExecutor._open_redecide_check(
        ex, "m", dict(rep or REP), faults, fresh, 0)


class TestEligibility:

    def test_flat_stale_set_is_eligible(self):
        r = check(FakeEx())
        assert r["why"] is None and r["book"]["bid"] == D("0.45")

    @pytest.mark.parametrize("ex,why", [
        (FakeEx(inv={UP: {"qty": D("5")}, DN: {"qty": D("0")}}),
         "NOT_FLAT_INVENTORY"),
        (FakeEx(live={"c": {"market": "m"}}), "NOT_FLAT_ORDERS"),
        (FakeEx(take=lambda: "WINDOW_CAP"), "BUDGET:WINDOW_CAP"),
        (FakeEx(take=None), "BUDGET_NOT_WIRED"),
        (FakeEx(rows={"a": {"state": X.CANCELLED, "venue_order_id": "v",
                            "filled_qty": "0"}}), "ABORT_NOT_CONFIRMED"),
    ])
    def test_non_flat_or_unbudgeted_is_refused(self, ex, why):
        assert check(ex)["why"] == why

    def test_budget_is_taken_only_when_everything_else_passes(self):
        seen = []
        ex = FakeEx(inv={UP: {"qty": D("1")}, DN: {"qty": D("0")}},
                    take=lambda: seen.append(1))
        assert check(ex)["why"] == "NOT_FLAT_INVENTORY" and seen == []

    @pytest.mark.parametrize("faults", [
        [{"why": "PRESEND_BOOK_UNREADABLE"}, None],
        [{"why": "PRESEND_TOUCH_MOVED"}, {"why": "PRESEND_READER_NOT_WIRED"}],
        [{"why": "PRESEND_SIBLING_STALE"}, None],
        [{}, None]])
    def test_only_moved_book_refusals(self, faults):
        assert check(FakeEx(), faults=faults)["why"] == \
            "NOT_A_STALE_BOOK_REFUSAL"

    @pytest.mark.parametrize("fresh", [
        [None, None], [{"ok": False}, {"ok": False}],
        [{"ok": True, "bid": D("0.5"), "ask": D("0.5")}, None]])
    def test_no_usable_fresh_book(self, fresh):
        assert check(FakeEx(), fresh=fresh)["why"] == "NO_FRESH_BOOK"

    def test_never_nested_and_once_per_step(self):
        ex = FakeEx()
        ex._open_redecide_inner = True
        assert check(ex)["why"] == "NESTED"
        assert check(FakeEx(), rep=dict(REP, open_redecide=True))["why"] == \
            "STEP_CAP"

    def test_halted_ledger(self):
        ex = FakeEx()
        ex.halted_reason = "ORDER_UNCERTAIN"
        assert check(ex)["why"] == "LEDGER_HALTED"


class Sess:
    def __init__(self, n, t=0.0):
        self._srr = {"n": n, "cfg": {"max_per_window": 3}, "held": {}}
        self.t = t

    def clock(self):
        return self.t


def test_budget_counts_against_the_existing_window_cap():
    s = Sess(2)
    assert RUN.open_redecide_take(s, 100.0) is None
    assert s._srr["n"] == 3 and s._srr["open_redecides"] == 1
    assert RUN.open_redecide_take(s, 100.0) == "WINDOW_CAP"
    assert s._srr["n"] == 3
    assert RUN.open_redecide_take(Sess(0, t=99.0), 100.0) == "LAST_INTERVAL"
    s0 = Sess(0)
    s0._srr = None
    assert RUN.open_redecide_take(s0, 100.0) == "NO_RECOMPUTE_STATE"
