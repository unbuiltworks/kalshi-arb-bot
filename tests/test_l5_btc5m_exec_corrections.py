"""Exec corrections #1, #2 (btc5m-ab-20261214-0525z review), each behind its own
default-OFF flag:

  #1 L5_BTC5M_PRESEND_BOOK_REFRESH: re-read the verified book just before POST;
     abort (never re-price) a post-only BUY whose own-side touch moved or that
     would cross. A deferred SIMUL_OPEN set is aborted whole.
  #2 L5_BTC5M_OPEN_SIBLING_RESYNC: when one opening leg ended unfilled
     (rejected/cancelled) and is re-proposed at a new price while flat, the
     resting sibling is withdrawn so both are priced on one book.

Driven through the production runner + executor against the simulated venue.
Mechanism only; not venue evidence."""
from __future__ import annotations

from decimal import Decimal as D

from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_winwin_twosided as TS

UP, DN = "UP", "DOWN"


# ------------------------------------------------------------ #1 pure

def _q(bid, ask, ok=True):
    return {"ok": ok, "bid": D(bid), "ask": D(ask), "reason": None if ok else "X"}


def test_presend_flag_default_off():
    assert X.presend_refresh_on({}) is False
    assert X.presend_refresh_on({X.PRESEND_REFRESH_ENV: "ON"}) is True
    assert X.presend_refresh_on({X.PRESEND_REFRESH_ENV: "on"}) is False


def test_presend_unchanged_book_sends():
    book = {"bid": "0.58", "ask": "0.59"}
    assert X.presend_book_fault(UP, "0.53", book, _q("0.58", "0.59")) is None
    # DOWN own bid = 1 - 0.59 = 0.41
    assert X.presend_book_fault(DN, "0.36", book, _q("0.58", "0.59")) is None


def test_presend_0710z_touch_fell_to_our_price_aborts():
    # decision on UP 0.58/0.59, UP 0.53 priced 5c under; sent when book 0.53/0.54
    f = X.presend_book_fault(UP, "0.53", {"bid": "0.58", "ask": "0.59"},
                             _q("0.53", "0.54"))
    assert f["why"] == "PRESEND_TOUCH_MOVED"
    assert f["offset_at_decision"] == "0.05" and f["offset_now"] == "0.00"


def test_presend_would_cross_and_moved_up_both_abort():
    # DOWN 0.45 vs fresh DOWN ask = 1 - 0.56 = 0.44 -> cross
    f = X.presend_book_fault(DN, "0.45", {"bid": "0.41", "ask": "0.42"},
                             _q("0.56", "0.58"))
    assert f["why"] == "PRESEND_WOULD_CROSS"
    # UP bid rose 0.41 -> 0.54 (0610z): the UP 0.36 is now 18c under -> abort
    f = X.presend_book_fault(UP, "0.36", {"bid": "0.41", "ask": "0.42"},
                             _q("0.54", "0.56"))
    assert f["why"] == "PRESEND_TOUCH_MOVED"


def test_presend_unreadable_fails_closed():
    book = {"bid": "0.58", "ask": "0.59"}
    assert X.presend_book_fault(UP, "0.53", book, None)["why"] == \
        "PRESEND_BOOK_UNREADABLE"
    assert X.presend_book_fault(UP, "0.53", book, _q("0.5", "0.6", ok=False)
                                )["why"] == "PRESEND_BOOK_UNREADABLE"
    assert X.presend_book_fault(UP, "0.53", None, _q("0.58", "0.59")
                                )["why"] == "PRESEND_DECISION_BOOK_UNREADABLE"
    assert X.presend_book_fault(UP, None, book, _q("0.58", "0.59")
                                )["why"] == "PRESEND_PRICE_UNREADABLE"


# ------------------------------------------------------------ #1 end to end

def _sim(tmp_path, mp, *, presend, simul, path=TS.up_trend):
    for env, on in ((X.PRESEND_REFRESH_ENV, presend), (X.SIMUL_OPEN_ENV, simul)):
        if on:
            mp.setenv(env, "ON")
        else:
            mp.delenv(env, raising=False)
    mp.delenv(X.OPEN_SIBLING_RESYNC_ENV, raising=False)
    sim = F.Sim(tmp_path, mp, path, settle_px="1", extra_env={
        "L5_BTC5M_WINWIN_SEED_PARAMS": TS.TWO, "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20",
        "L5_BTC5M_WINWIN_ATOMIC_SET": "OFF"})
    calls = []
    orig = sim.venue.submit

    def submit(intent):
        calls.append({"t": sim.clock(), "intent": dict(intent)})
        return orig(intent)
    sim.venue.submit = submit
    return sim, calls


def _sig(calls, n=4):
    return [(c["intent"]["side"], str(c["intent"]["price"]), str(c["intent"]["qty"]))
            for c in calls[:n]]


def test_presend_on_with_unmoved_book_sends_exactly_what_off_sends(tmp_path, monkeypatch):
    s0, c0 = _sim(tmp_path / "off", monkeypatch, presend=False, simul=True)
    s0.session.run()
    assert not hasattr(s0.ex, "presend_quote")              # OFF: nothing wired
    s1, c1 = _sim(tmp_path / "on", monkeypatch, presend=True, simul=True)
    s1.session.run()
    assert callable(getattr(s1.ex, "presend_quote", None))  # the runner wired the reader
    assert c0 and _sig(c1) == _sig(c0)
    assert not any(r.get("presend_abort") for r in s1.ex._ledger["orders"].values())


def _stale_first(monkeypatch, n_stale):
    seen = {"n": 0}
    real = X.presend_book_fault

    def fake(side, price, book, fresh):
        seen["n"] += 1
        if seen["n"] <= n_stale:
            return {"why": "PRESEND_TOUCH_MOVED", "test": True}
        return real(side, price, book, fresh)
    monkeypatch.setattr(X, "presend_book_fault", fake)
    return seen


def test_presend_stale_simul_set_aborts_both_legs_nothing_posted(tmp_path, monkeypatch):
    sim, calls = _sim(tmp_path, monkeypatch, presend=True, simul=True)
    _stale_first(monkeypatch, 1)                 # only the FIRST leg is stale
    sim.session.run()
    rows = sim.ex._ledger["orders"]
    aborted = [c for c, r in rows.items() if r.get("presend_abort")]
    assert len(aborted) == 2                     # the whole opening set
    assert {rows[c]["side"] for c in aborted} == {UP, DN}
    sent = {c["intent"]["client_order_id"] for c in calls}
    assert not (set(aborted) & sent)             # never POSTed
    for c in aborted:
        r = rows[c]
        assert r["state"] == X.CANCELLED and r["venue_order_id"] is None
        assert D(str(r["filled_qty"])) == 0
    whys = {rows[c]["presend_abort"]["why"] for c in aborted}
    assert whys == {"PRESEND_TOUCH_MOVED", "PRESEND_SIBLING_STALE"}
    assert calls                                 # a later step re-proposed and sent


def test_presend_stale_single_order_path_aborts_that_order(tmp_path, monkeypatch):
    sim, calls = _sim(tmp_path, monkeypatch, presend=True, simul=False)
    _stale_first(monkeypatch, 1)
    sim.session.run()
    rows = sim.ex._ledger["orders"]
    aborted = [c for c, r in rows.items() if r.get("presend_abort")]
    assert len(aborted) == 1
    assert aborted[0] not in {c["intent"]["client_order_id"] for c in calls}
    assert rows[aborted[0]]["state"] == X.CANCELLED


def test_presend_reader_unwired_fails_closed(tmp_path, monkeypatch):
    sim, calls = _sim(tmp_path, monkeypatch, presend=True, simul=False)
    # an executor with the flag on but no reader sends nothing
    n = {"k": 0}

    def flag(env=None):                 # the runner's wiring call is the first
        n["k"] += 1
        return n["k"] > 1
    monkeypatch.setattr(X, "presend_refresh_on", flag)
    sim.session.run()
    assert calls == []
    assert any(r.get("presend_abort", {}).get("why") == "PRESEND_BOOK_UNREADABLE"
               for r in sim.ex._ledger["orders"].values())


# ------------------------------------------------------------ #2 pure

def _row(side, price, state, vstate=None, filled="0", t="2026-12-14T06:10:19",
         priced_on=None):
    r = {"side": side, "price": price, "state": state, "venue_state": vstate,
         "filled_qty": filled, "created_at": t}
    if priced_on is not None:
        r["priced_on"] = priced_on
    return r


FLAT = {"ok": True, "qty": {UP: D(0), DN: D(0)}, "fills": []}
OLD = {"bid": "0.41", "ask": "0.42"}          # 0610z decision book
NOW = {"bid": "0.54", "ask": "0.56"}          # t=25 book


def test_sibling_flag_default_off():
    assert X.open_sibling_resync_on({}) is False
    assert X.open_sibling_resync_on({X.OPEN_SIBLING_RESYNC_ENV: "ON"}) is True


def test_sibling_0610z_rejected_down_replaced_withdraws_stale_up():
    up = _row(UP, "0.36", X.LIVE, priced_on=OLD)
    rej = _row(DN, "0.53", X.CANCELLED, "ORDER_STATE_REJECTED")
    want = [{"side": DN, "price": D("0.44"), "qty": D("0.5")}]
    v = X.open_sibling_stale([("c-up", up)], want, [up, rej], FLAT, NOW)
    assert v["withdraw"] == "c-up" and v["sibling_new_px"] == "0.44"
    assert v["own_bid_when_priced"] == "0.41" and v["own_bid_now"] == "0.54"


def test_sibling_kept_when_book_unmoved_not_flat_filled_or_no_reject():
    up = _row(UP, "0.36", X.LIVE, priced_on=OLD)
    rej = _row(DN, "0.53", X.CANCELLED, "ORDER_STATE_REJECTED")
    want = [{"side": DN, "price": D("0.44"), "qty": D("0.5")}]
    stale = X.open_sibling_stale
    assert stale([("c", up)], want, [up, rej], FLAT, OLD) is None   # unmoved
    assert stale([("c", up)], want, [up, rej], FLAT, None) is None  # no book
    nopo = _row(UP, "0.36", X.LIVE)                                  # no record
    assert stale([("c", nopo)], want, [nopo, rej], FLAT, NOW) is None
    held = dict(FLAT, qty={UP: D(0), DN: D("0.5")})
    assert stale([("c", up)], want, [up, rej], held, NOW) is None
    assert stale([("c", up)], want, [up, rej], dict(FLAT, fills=[1]), NOW) is None
    part = _row(UP, "0.36", X.LIVE, filled="0.1", priced_on=OLD)
    assert stale([("c", part)], want, [part, rej], FLAT, NOW) is None
    live_dn = _row(DN, "0.53", X.LIVE)
    assert stale([("c", up)], want, [up, live_dn], FLAT, NOW) is None
    assert stale([("c", up)], want, [up], FLAT, NOW) is None
    assert stale([("c", up)], [], [up, rej], FLAT, NOW) is None
    assert stale([("c", up)], want, [up, rej], dict(FLAT, ok=False), NOW) is None
    cxl = dict(up, cancel_requested=True)
    assert stale([("c", cxl)], want, [cxl, rej], FLAT, NOW) is None


# ------------------------------------------------------------ #2 end to end

def _reject_first_down(sim):
    """The venue rejects the first DOWN order at insert (0610z)."""
    st = {"oid": None}
    orig_submit, orig_order = sim.venue.submit, sim.venue.order

    def submit(intent):
        ack = orig_submit(intent)
        if intent["side"] == DN and st["oid"] is None:
            st["oid"] = list(sim.venue.by_oid)[-1]
            sim.venue.retired.add(st["oid"])
        return ack

    def order(oid):
        row = orig_order(oid)
        if oid == st["oid"]:
            row["state"] = "ORDER_STATE_REJECTED"
        return row
    sim.venue.submit, sim.venue.order = submit, order
    return st


def jump(t):
    """0610z shape: the book moves 10c right after the opening is sent."""
    mid = D("0.50") if t < 3 else D("0.53")
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def _run_reject(tmp_path, mp, on):
    sim, calls = _sim(tmp_path, mp, presend=False, simul=False, path=jump)
    # the C6 reprice guard keeps the resting UP (a raise of < 5 ticks): the
    # live 0610z shape, where the UP leg was left at its stale price
    from src import l5_btc5m_c6_timing as C6
    mp.setenv(C6.REPRICE_MIN_TICKS_ENV, "5")
    if on:
        mp.setenv(X.OPEN_SIBLING_RESYNC_ENV, "ON")
    st = _reject_first_down(sim)
    sim.session.run()
    return sim, calls, st


def test_sibling_resync_e2e(tmp_path, monkeypatch):
    s0, c0, st0 = _run_reject(tmp_path / "off", monkeypatch, False)
    s1, c1, st1 = _run_reject(tmp_path / "on", monkeypatch, True)
    assert st0["oid"] and st1["oid"]
    up0 = [c for c in c1[:2] if c["intent"]["side"] == UP]
    assert up0 and _sig(c1, 2) == _sig(c0, 2)          # identical opening
    first_up = next(o for o, i in s1.venue.by_oid.items() if i["side"] == UP)
    rs = [e for e in s1.steps() if "open_sibling_resync" in str(e)]
    assert rs                                          # ON: traced
    assert first_up in s1.venue.cancelled_ids()        # stale UP withdrawn by id
    # ON: after the withdrawal the next placements are BOTH legs on one step
    after = [c for c in c1[2:]]
    t_pair = [c["t"] for c in after[:2]]
    assert {c["intent"]["side"] for c in after[:2]} == {UP, DN}
    assert t_pair[0] == t_pair[1]
    # OFF: never traced; the re-placed DOWN goes out alone while UP rests
    assert not any("open_sibling_resync" in str(e) for e in s0.steps())
    assert c0[2]["intent"]["side"] == DN
    assert sum(1 for c in c0 if c["t"] == c0[2]["t"]) == 1


# ------------------------------------------------------------ #3 reserve allowlist
#: 0555z shape: 05:55:19 the lane's worst case is 0.45 (an order resting) and
#: the publisher's RECENT_UNBOOKED row -0.18 passes; 05:55:24 the lane has
#: booked the completing fill (worst 0) while the journal still reserves
#: -0.18 -> RESERVE_EXCEEDS_OWN_WORST_CASE -> ITEM_COUNT_MISMATCH (strict).

import datetime as dt  # noqa: E402

import pytest  # noqa: E402

from src import l5_arm_reserve_allowlist as RA  # noqa: E402
from tests import test_l5_arm_reserve_allowlist as TA  # noqa: E402
from tests import test_l5_btc5m_pending_settlement_reserve as PS  # noqa: E402

UTC = dt.timezone.utc
T1 = dt.datetime(2026, 12, 12, 19, 44, 1, tzinfo=UTC)     # inside OWN's window
ROW = PS.own_row(usd="-0.18", reason="RECENT_UNBOOKED_WORST_CASE")


@pytest.fixture
def lag_env():
    RA._OWN_PEAK.clear()
    e = dict(TA.env())
    yield e
    RA._OWN_PEAK.clear()


def _chk(lane, now, e):
    return PS.check([PS.HIST, ROW], lane, now=now, e=e)


def _cls(out):
    return {c["market"]: c for c in out.get("classification") or ()}


def test_lag_flag_off_reproduces_the_false_block(lag_env):
    assert _chk({PS.OWN: {"worst_case_usd": "0.45"}}, T1, lag_env)["ok"] is True
    out = _chk({PS.OWN: {"worst_case_usd": "0"}}, T1 + dt.timedelta(seconds=5),
               lag_env)
    assert out["reason"] == "RESERVE_ALLOWLIST:ITEM_COUNT_MISMATCH"
    assert _cls(out)[PS.OWN]["why"] == "RESERVE_EXCEEDS_OWN_WORST_CASE"


def test_lag_flag_on_accepts_reserve_within_recent_own_peak(lag_env):
    lag_env[RA.OWN_PENDING_LAG_ENV] = "1"
    assert _chk({PS.OWN: {"worst_case_usd": "0.45"}}, T1, lag_env)["ok"] is True
    out = _chk({PS.OWN: {"worst_case_usd": "0"}}, T1 + dt.timedelta(seconds=5),
               lag_env)
    assert out["ok"] is True, out
    c = _cls(out)[PS.OWN]
    assert c["class"] == "OWN_PENDING_SETTLEMENT"
    assert c["basis"] == "RECENT_OWN_PEAK_WORST_CASE"
    assert c["own_recent_peak_usd"] == "0.45"
    assert out["own_pending_usd"] == "-0.18"            # amount unchanged
    assert out["total_usd"] == "-0.16"                  # allowlist not widened


def test_lag_flag_on_still_fails_closed_on_genuine_mismatch(lag_env):
    lag_env[RA.OWN_PENDING_LAG_ENV] = "1"
    # (a) reserve above the recent peak
    _chk({PS.OWN: {"worst_case_usd": "0.10"}}, T1, lag_env)
    out = _chk({PS.OWN: {"worst_case_usd": "0"}}, T1 + dt.timedelta(seconds=5),
               lag_env)
    assert out["ok"] is False
    assert _cls(out)[PS.OWN]["why"] == "RESERVE_EXCEEDS_OWN_WORST_CASE"
    # (b) no recent observation (fresh process): strict
    RA._OWN_PEAK.clear()
    out = _chk({PS.OWN: {"worst_case_usd": "0"}}, T1, lag_env)
    assert out["ok"] is False
    # (c) the peak has aged out of the lookback
    RA._OWN_PEAK.clear()
    _chk({PS.OWN: {"worst_case_usd": "0.45"}}, T1, lag_env)
    out = _chk({PS.OWN: {"worst_case_usd": "0"}},
               T1 + dt.timedelta(seconds=RA.OWN_PENDING_LAG_S + 1), lag_env)
    assert out["ok"] is False
    # (d) not the lane's own market: never helped by any peak
    RA._OWN_PEAK.clear()
    _chk({PS.OWN: {"worst_case_usd": "0.45"}}, T1, lag_env)
    assert _chk({}, T1 + dt.timedelta(seconds=5), lag_env)["ok"] is False
    # (e) the own window's grace still applies
    RA._OWN_PEAK.clear()
    late = dt.datetime(2026, 12, 12, 19, 45, tzinfo=UTC) + dt.timedelta(
        seconds=RA.OWN_PENDING_GRACE_S + 1)
    _chk({PS.OWN: {"worst_case_usd": "0.45"}}, late - dt.timedelta(seconds=5),
         lag_env)
    out = _chk({PS.OWN: {"worst_case_usd": "0"}}, late, lag_env)
    assert out["ok"] is False and _cls(out)[PS.OWN]["why"] == "PAST_GRACE"


def test_lag_lookback_bounds():
    assert RA._own_lag_s({}) == 0.0
    assert RA._own_lag_s({RA.OWN_PENDING_LAG_ENV: "1"}) == 180.0
    assert RA._own_lag_s({RA.OWN_PENDING_LAG_ENV: "1",
                          RA.OWN_PENDING_LAG_S_ENV: "9999"}) == 300.0
    assert RA._own_lag_s({RA.OWN_PENDING_LAG_ENV: "1",
                          RA.OWN_PENDING_LAG_S_ENV: "x"}) == 0.0
    assert RA._own_lag_s({RA.OWN_PENDING_LAG_ENV: "ON"}) == 0.0


# ------------------------------------------------------------ #4 next-window timing

from src import l5_btc5m_runner as RUN  # noqa: E402

T0AB = dt.datetime(2026, 12, 14, 5, 25, tzinfo=UTC)
A_MKT = "cpc-btc-updown-5m-2026-12-14-0525z"      # k=0 -> A
B_MKT = "cpc-btc-updown-5m-2026-12-14-0530z"      # k=1 -> B


@pytest.fixture
def ab(monkeypatch):
    monkeypatch.setenv(X.AB_ENV, "ON")
    monkeypatch.delenv(RUN.PREOPEN_ENV, raising=False)
    monkeypatch.delenv(RUN.NEXT_WINDOW_PREP_ENV, raising=False)
    monkeypatch.delenv(RUN.PREPARED_MAX_AGE_ENV, raising=False)
    monkeypatch.setattr(RUN, "ab_campaign_t0", lambda now=None: T0AB)
    yield monkeypatch
    X.set_ab_arm(None)


def test_next_window_market():
    assert RUN.next_window_market(A_MKT) == B_MKT
    assert RUN.next_window_market("cpc-btc-updown-5m-2026-12-14-2355z") == \
        "cpc-btc-updown-5m-2026-12-15-0000z"
    assert RUN.next_window_market("nope") is None


def test_tail_flag_off_is_current_window_arm(ab):
    X.set_ab_arm("A")
    assert RUN.tail_fast_for_next(A_MKT) is False     # old: A window -> slow
    X.set_ab_arm("B")
    assert RUN.tail_fast_for_next(B_MKT) is True      # old: B window -> fast


def test_tail_flag_on_uses_next_window_arm(ab):
    ab.setenv(RUN.NEXT_WINDOW_PREP_ENV, "ON")
    X.set_ab_arm("A")
    assert RUN.tail_fast_for_next(A_MKT) is True      # next (0530z) is B
    X.set_ab_arm("B")
    assert RUN.tail_fast_for_next(B_MKT) is False     # next (0535z) is A
    ab.setenv(RUN.PREOPEN_ENV, "ON")                  # global pre-open: always
    assert RUN.tail_fast_for_next(B_MKT) is True


def test_tail_always_switch_composes(ab, monkeypatch):
    monkeypatch.setattr(RUN, "TAIL_ALWAYS_ENVS", ("L5_TEST_FAST_TAIL",))
    monkeypatch.setenv("L5_TEST_FAST_TAIL", "ON")
    X.set_ab_arm("B")
    assert RUN.tail_fast_for_next(B_MKT) is True      # flag OFF, always wins
    ab.setenv(RUN.NEXT_WINDOW_PREP_ENV, "ON")
    assert RUN.tail_fast_for_next(B_MKT) is True


def test_prepared_age_off_unchanged_and_on_bounded(ab):
    ws = RUN.window_start(B_MKT).timestamp()
    RUN.PREPARED[B_MKT] = {"transport": "t", "pf": {"preflight": "PASSED"},
                           "t_pf": ws + 0.3}
    assert RUN.take_prepared(B_MKT, clock=lambda: ws + 12)["pf"] is None
    ab.setenv(RUN.NEXT_WINDOW_PREP_ENV, "ON")
    ab.setenv(RUN.PREPARED_MAX_AGE_ENV, "20")
    RUN.PREPARED[B_MKT] = {"transport": "t", "pf": {"preflight": "PASSED"},
                           "t_pf": ws + 0.3}
    assert RUN.take_prepared(B_MKT, clock=lambda: ws + 12)["pf"] is not None
    ab.setenv(RUN.PREPARED_MAX_AGE_ENV, "999")         # hard bound 30 s
    assert RUN.prepared_max_age_s(B_MKT, ws + 1) == RUN.PREPARED_MAX_AGE_HARD_S
    # a preflight that passed BEFORE its own window opened is never used
    RUN.PREPARED[B_MKT] = {"transport": "t", "pf": {"preflight": "PASSED"},
                           "t_pf": ws - 0.5}
    assert RUN.take_prepared(B_MKT, clock=lambda: ws + 1)["pf"] is None
    ab.delenv(RUN.PREPARED_MAX_AGE_ENV)
    assert RUN.prepared_max_age_s(B_MKT, ws + 1) == RUN.PREPARED_MAX_AGE_S
