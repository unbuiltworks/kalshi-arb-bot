"""MH_INIT PARTIAL-EXECUTION RECOVERY (L5_BTC5M_MH_INIT_PARTIAL_RECOVERY=ON; default OFF = byte-identical).

An initiating pair (MH_INIT) is planned both-or-none, but at execution one leg can be accepted while the other is
refused / rejected / UNCERTAIN, and the accepted leg can fill (wholly or partly) before it is withdrawn. With the
switch on: the surviving leg is cancelled by exact id, every order of the pair is reconciled by exact-id re-read
before anything else acts (an order whose state is unknown keeps its reservation), then the true filled inventory
is re-planned at once with completion rungs only (<= the pair / completion ceilings, post-only, no taker).

Production runner + controller + executor + Win-Win set step against the fix2 simulated venue (the maker-hybrid
harness). Offline; mechanism only, not venue evidence."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_maker_hybrid as H
from tests import test_l5_btc5m_winwin_live_fix2 as F

UP, DN = "UP", "DOWN"
EX = X.Btc5mExecutor


# ------------------------------------------------------------------ pure

def test_switch_is_exact_on_only():
    assert not X.mh_init_recovery_on({})
    for v in ("", "on", "YES", "1", "true", "OFF"):
        assert not X.mh_init_recovery_on({X.MH_INIT_RECOVERY_ENV: v}), v
    assert X.mh_init_recovery_on({X.MH_INIT_RECOVERY_ENV: "ON"})
    assert X.mh_init_recovery_on({X.MH_INIT_RECOVERY_ENV: " ON "})


def _row(side, state, qty="0.5", filled="0", **kw):
    return dict({"side": side, "state": state, "qty": qty, "filled_qty": filled,
                 "venue_order_id": "v1"}, **kw)


def test_verdict_reconciled_only_when_every_order_is_terminal():
    rows = {"a": _row(UP, X.CANCELLED, filled="0.2"), "b": _row(DN, X.CANCELLED)}
    v = X.init_recovery_verdict(["a", "b"], rows)
    assert v["state"] == "RECONCILED" and not v["hold"]
    assert v["filled"] == {UP: "0.2", DN: "0"}
    rows["b"] = _row(DN, X.FILLED, filled="0.5")
    assert X.init_recovery_verdict(["a", "b"], rows)["state"] == "RECONCILED"


@pytest.mark.parametrize("row,why", [
    (_row(UP, X.LIVE, cancel_requested=True), "CANCEL_UNCONFIRMED"),
    (_row(UP, X.LIVE), "OPEN_NOT_WITHDRAWN"),
    (_row(UP, X.UNCERTAIN, venue_order_id=None), "UNCERTAIN_ASSUME_MAY_FILL"),
    (_row(UP, X.NEW), "OPEN_NOT_WITHDRAWN"),
    ({"side": UP, "state": X.LIVE, "qty": None, "filled_qty": "0"}, "ROW_UNREADABLE"),
    (None, "ROW_MISSING")])
def test_verdict_holds_on_any_order_that_may_still_fill(row, why):
    rows = {"b": _row(DN, X.CANCELLED)}
    if row is not None:
        rows["a"] = row
    v = X.init_recovery_verdict(["a", "b"], rows)
    assert v["state"] == "HOLD"
    assert v["hold"][0]["id"] == "a" and v["hold"][0]["why"] == why
    if why not in ("ROW_MISSING", "ROW_UNREADABLE"):
        assert D(v["hold"][0]["reserved_qty"]) == D("0.5")     # the whole remainder stays reserved


def _cfg(**kw):
    c = dict(MH.DEFAULTS)
    c.update(kw)
    return c


BOOK = {"bid": D("0.49"), "ask": D("0.51")}        # UP bid 0.49, DOWN bid 0.49


def _w(kind, side, px, qty="0.2", pc=None, post_only=True):
    d = {"kind": kind, "side": side, "price": D(px), "qty": D(qty), "post_only": post_only}
    if pc is not None:
        d["pair_cost"] = pc
    return d


def test_recovery_filter_keeps_only_exposure_reducing_rungs_under_the_ceiling():
    want = [_w("KEEP", UP, "0.40"),
            _w(MH.KIND_RUNG, DN, "0.45", pc="0.95"),
            _w(MH.KIND_RUNG, DN, "0.44", pc="0.97"),               # above 0.96
            _w(MH.KIND_RUNG, DN, "0.50", pc="0.95"),               # above the DOWN best bid
            _w(MH.KIND_RUNG, DN, "0.43", pc="0.93", post_only=False),
            _w(MH.KIND_LADDER_DOWN, UP, "0.40"),
            _w(MH.KIND_INIT, UP, "0.47"), _w(MH.KIND_OPEN, DN, "0.47")]
    out, doc = EX._mh_recovery_filter(want, _cfg(), BOOK, flat=False)
    assert [(w["kind"], str(w["price"])) for w in out] == [("KEEP", "0.40"), (MH.KIND_RUNG, "0.45")]
    why = {(d["kind"], d["price"]): d["why"] for d in doc["dropped"]}
    assert why[(MH.KIND_RUNG, "0.44")] == "ABOVE_CEILING"
    assert why[(MH.KIND_RUNG, "0.50")] == "ABOVE_BEST_BID_OR_BOOK_UNREADABLE"
    assert why[(MH.KIND_RUNG, "0.43")] == "NOT_POST_ONLY"
    assert why[(MH.KIND_LADDER_DOWN, "0.40")] == why[(MH.KIND_INIT, "0.47")] == "NOT_EXPOSURE_REDUCING"
    assert why[(MH.KIND_OPEN, "0.47")] == "NOT_EXPOSURE_REDUCING"
    # the configured exposure-reducing completion ceiling (<= 0.98) is the bound, never more
    out, _ = EX._mh_recovery_filter(want, _cfg(completion_ceiling=D("0.98")), BOOK, flat=False)
    assert (MH.KIND_RUNG, D("0.44")) in [(w["kind"], w["price"]) for w in out]
    # flat: nothing (never an immediate re-initiation); unreadable book: no new leg
    assert EX._mh_recovery_filter(want, _cfg(), BOOK, flat=True)[0] == []
    out, _ = EX._mh_recovery_filter(want, _cfg(), None, flat=False)
    assert [w["kind"] for w in out] == ["KEEP"]


# ------------------------------------------------------------------ in the production loop

def _env(mp, *, recovery=True, prevalidate=False):
    mp.setenv(X.PRESEND_REFRESH_ENV, "ON")
    if prevalidate:
        mp.setenv(X.MH_INIT_PREVALIDATE_ENV, "ON")
    else:
        mp.delenv(X.MH_INIT_PREVALIDATE_ENV, raising=False)
    if recovery:
        mp.setenv(X.MH_INIT_RECOVERY_ENV, "ON")
    else:
        mp.delenv(X.MH_INIT_RECOVERY_ENV, raising=False)


def _record(sim):
    """Collect (t, rec) for every recovery trace, and (t, sent-before, sent-after) per step."""
    sim.recs, sim.sent_at = [], []
    real = sim.ex.step

    def step(**k):
        n = len(sim.venue.sent)
        rep = real(**k)
        for r in rep.get("mh_init_recovery") or []:
            sim.recs.append((float(k.get("t_in_window_s") or 0), r))
        sim.sent_at.append((float(k.get("t_in_window_s") or 0), n, len(sim.venue.sent)))
        return rep
    sim.ex.step = step


def _stale_down_init(monkeypatch, sim, *, times=None):
    """DOWN's pre-send check is stale (TOUCH_MOVED) for the next `times` DOWN MH_INIT legs (None: all) between
    t=40 and t=200 -- leg A (UP) is POSTed, leg B (DOWN) refused: the 0230Z shape."""
    real = X.presend_book_fault
    st = {"on": False, "hits": 0, "left": times}

    def fake(side, price, book, fresh, tol=None):
        if st["on"] and side == DN and (st["left"] is None or st["left"] > 0):
            want = (getattr(sim.ex, "_mh_last_want", {}) or {}).get(F.M0) or []
            if any(w[0] == DN and w[2] == MH.KIND_INIT for w in want):
                st["hits"] += 1
                if st["left"] is not None:
                    st["left"] -= 1
                return {"why": "PRESEND_TOUCH_MOVED", "test": True}
        return real(side, price, book, fresh, tol) if tol is not None else real(side, price, book, fresh)
    monkeypatch.setattr(X, "presend_book_fault", fake)
    real_step = sim.ex.step

    def step(**k):
        st["on"] = 40 <= float(k.get("t_in_window_s") or 0) <= 200
        return real_step(**k)
    sim.ex.step = step
    return st


def _init_rows(sim):
    return {c_: r for c_, r in sim.ex._ledger["orders"].items() if r.get("mh_kind") == MH.KIND_INIT}


def _lone(sim):
    return {t: s for t, s in H._init_sends(sim).items() if len(s) < 2}


def _no_duplicates(sim):
    ids = [s["client_order_id"] for s in sim.venue.sent]
    assert len(ids) == len(set(ids))
    for t, open_ in sim.open_sets:
        assert len(open_) == len(set(open_)), (t, open_)


def test_leg_a_accepted_leg_b_refused_survivor_cancelled_by_exact_id_same_step(tmp_path, monkeypatch):
    _env(monkeypatch)
    sim = H._msim(tmp_path, monkeypatch, path=H.fast_osc, fallback=False)
    st = _stale_down_init(monkeypatch, sim)
    _record(sim)
    sim.session.run()
    assert st["hits"] > 0
    lone = _lone(sim)
    assert lone                                                    # the asymmetric outcome did happen
    det = [r for _t, r in sim.recs if r["phase"] == "DETECT"]
    assert len(det) == len(lone)
    vids = {r["venue_order_id"]: c_ for c_, r in _init_rows(sim).items()}
    cancelled = set(sim.venue.cancelled_ids())
    for r in det:
        assert r["steps"][0]["why"] == "ASYMMETRIC_INIT_PAIR"
        (acc,) = r["accepted"]
        cs = [s_ for s_ in r["steps"] if s_["step"] == "CANCEL_SURVIVOR"]
        assert [s_["id"] for s_ in cs] == [acc] and cs[0]["via"] == "RECOVERY_EXACT_CANCEL"
        row = sim.ex._ledger["orders"][acc]
        assert row["venue_order_id"] in cancelled and vids[row["venue_order_id"]] == acc   # exact id
        rc = [s_ for s_ in r["steps"] if s_["step"] == "RECONCILE"][-1]
        assert rc["state"] == "RECONCILED"
        assert r["state"] in ("DONE", "REPLAN")
    # no lone initiating leg is left resting after the step that sent it: each survivor's exact-id cancel was
    # confirmed terminal by its re-read in that same step
    assert all([s_ for s_ in r["steps"] if s_["step"] == "CANCEL_SURVIVOR"][0]["result"] == "CONFIRMED_TERMINAL"
               for r in det)
    assert all(r["state"] in X.TERMINAL for c_, r in _init_rows(sim).items()
               if any(c_ in d["accepted"] for d in det))
    _no_duplicates(sim)
    H._cycle_invariants(sim)


def test_off_the_lone_leg_rests_and_nothing_is_recovered(tmp_path, monkeypatch):
    _env(monkeypatch, recovery=False)
    sim = H._msim(tmp_path, monkeypatch, path=H.fast_osc, fallback=False)
    _stale_down_init(monkeypatch, sim)
    _record(sim)
    sim.session.run()
    assert _lone(sim) and not sim.recs
    assert not any(r.get("mh_recovery_pair") or r.get("mh_init_pair")
                   for r in sim.ex._ledger["orders"].values())


def _partial_on_cancel(sim, qty, *, only_first=True):
    """The first cancel of an UP MH_INIT order: `qty` fills just before the cancel lands."""
    real = sim.venue.cancel
    st = {"done": 0}

    def cancel(order_id, market_slug=None):
        i = sim.venue.by_oid.get(order_id) or {}
        row = next((r for r in sim.ex._ledger["orders"].values()
                    if r.get("venue_order_id") == order_id), {})
        if (i.get("side") == UP and row.get("mh_kind") in (None, MH.KIND_INIT)
                and row.get("reason") == WW.REASON and not (only_first and st["done"])
                and order_id not in sim.venue.full and D(sim.venue.cum[order_id]) == 0):
            st["done"] += 1
            sim.venue.fill(order_id, qty)
        return real(order_id, market_slug)
    sim.venue.cancel = cancel
    return st


def test_partial_fill_then_cancel_replans_rungs_at_once_under_the_ceiling(tmp_path, monkeypatch):
    _env(monkeypatch)
    sim = H._msim(tmp_path, monkeypatch, path=H.fast_osc, fallback=False)
    _stale_down_init(monkeypatch, sim, times=1)
    _record(sim)
    pc = _partial_on_cancel(sim, "0.2")
    sim.session.run()
    assert pc["done"] == 1
    (t0, r) = next((t, r) for t, r in sim.recs if r["phase"] == "DETECT")
    assert r["state"] == "REPLAN" and r["why"] == "UNMATCHED_INVENTORY_RUNGS_ONLY"
    assert D([s_ for s_ in r["steps"] if s_["step"] == "CANCEL_SURVIVOR"][0]["filled_at_read"]) == D("0.2")
    assert D(r["true_inventory"]["unmatched"][UP]["qty"]) == D("0.2")
    assert r["replan"]["placed_kinds"] and set(r["replan"]["placed_kinds"]) <= {MH.KIND_RUNG}
    flt = r["replan"]["filter"]
    assert flt["kept"] and all(k["kind"] == MH.KIND_RUNG and k["side"] == DN for k in flt["kept"])
    assert all(D(k["pair_cost"]) <= D("0.96") for k in flt["kept"])
    assert sum(D(k["qty"]) for k in flt["kept"]) <= D("0.2")       # never more than the unmatched shares
    # the rungs went out in THE SAME step as the failed pair, post-only, at or below DOWN's best bid
    n0, n1 = next((a, b) for t, a, b in sim.sent_at if t == t0)
    same = sim.venue.sent[n0:n1]
    rungs = [s for s in same if s["side"] == DN]
    assert rungs and all(s["post_only"] is True for s in rungs)
    book = H.fast_osc(t0)
    assert all(D(str(s["price"])) <= D(1) - book["ask"] for s in rungs)
    assert not [s for s in sim.venue.sent if s.get("post_only") is False]          # never a taker
    _no_duplicates(sim)
    H._cycle_invariants(sim)


def test_partial_fill_replan_respects_the_configured_completion_ceiling(tmp_path, monkeypatch):
    _env(monkeypatch)
    sim = H._msim(tmp_path, monkeypatch, path=H.fast_osc, fallback=False,
                  params='{"completion_ceiling": "0.98"}')
    _stale_down_init(monkeypatch, sim, times=1)
    _record(sim)
    _partial_on_cancel(sim, "0.3")
    sim.session.run()
    r = next(r for _t, r in sim.recs if r["phase"] == "DETECT")
    assert r["state"] == "REPLAN"
    for k in r["replan"]["filter"]["kept"]:
        assert D(k["pair_cost"]) <= D("0.98")
    H._cycle_invariants(sim, ceiling=D("0.98"))


def test_cancel_unconfirmed_holds_keeps_reservation_and_places_nothing(tmp_path, monkeypatch):
    _env(monkeypatch)
    sim = H._msim(tmp_path, monkeypatch, path=H.fast_osc, fallback=False)
    stale = _stale_down_init(monkeypatch, sim, times=1)
    _record(sim)
    real = sim.venue.cancel
    lagged = {}

    def cancel(order_id, market_slug=None):
        #: the recovery's cancel of the surviving UP initiating leg (right after the one stale DOWN leg)
        if not lagged and stale["hits"] == 1 and sim.venue.by_oid[order_id]["side"] == UP:
            lagged[order_id] = True
            sim.venue.lag[order_id] = 4                       # the venue keeps reporting it NEW for 4 reads
        return real(order_id, market_slug)
    sim.venue.cancel = cancel
    reserved = []
    real_step = sim.ex.step

    def step(**k):
        rep = real_step(**k)
        st_ = sim.ex._profit_lock_state(F.M0)
        if st_.get("ok"):
            reserved.append((float(k.get("t_in_window_s") or 0), list(st_["pending"])))
        return rep
    sim.ex.step = step
    sim.session.run()
    assert lagged
    recs = [(t, r) for t, r in sim.recs]
    t0, first = recs[0]
    assert first["phase"] == "DETECT" and first["state"] == "HOLD"
    assert first["why"] == "RESERVATION_RETAINED_UNTIL_RECONCILED"
    rc = [s_ for s_ in first["steps"] if s_["step"] == "RECONCILE"][-1]
    assert rc["hold"][0]["why"] == "CANCEL_UNCONFIRMED" and D(rc["hold"][0]["reserved_qty"]) == D("0.5")
    holds = [t for t, r in recs if r.get("state") == "HOLD"]
    assert len(holds) >= 2 and all(r["phase"] == "RESUME" for t, r in recs[1:len(holds)])
    end = max(holds)
    # while held: nothing new sent in the market, and the unconfirmed leg's whole remainder stays reserved
    for t, a, b in sim.sent_at:
        if t0 < t <= end:
            assert a == b, t
    for t, pend in reserved:
        if t0 <= t <= end:
            assert any(p[0] == UP and p[1] == D("0.5") for p in pend), (t, pend)
    after = [r for t, r in recs if t > end]
    assert after and after[0]["phase"] == "RESUME" and after[0]["state"] in ("DONE", "REPLAN")
    _no_duplicates(sim)
    H._cycle_invariants(sim)


def test_uncertain_sibling_keeps_its_reservation_and_nothing_is_resent(tmp_path, monkeypatch):
    """Pre-validated concurrent path: UP accepted, DOWN's POST raises (UNCERTAIN: it may exist and fill). UP is
    withdrawn by exact id; DOWN is never re-sent, stays OPEN (UNCERTAIN) and reserved; the recovery holds."""
    _env(monkeypatch, prevalidate=True)
    sim = H._msim(tmp_path, monkeypatch, path=H.fast_osc, fallback=False)
    _record(sim)
    st = {"armed": False, "hit": 0}
    real_step = sim.ex.step

    def step(**k):
        st["armed"] = float(k.get("t_in_window_s") or 0) >= 40
        return real_step(**k)
    sim.ex.step = step

    def before(intent):
        want = (getattr(sim.ex, "_mh_last_want", {}) or {}).get(F.M0) or []
        if (st["armed"] and not st["hit"] and intent["side"] == DN
                and any(w[0] == DN and w[2] == MH.KIND_INIT for w in want)):
            st["hit"] += 1
            raise ConnectionError("ack lost")
    sim.venue.before_submit = before
    sim.session.run()
    assert st["hit"] == 1
    r = next(r for _t, r in sim.recs if r["phase"] == "DETECT")
    assert r["state"] == "HOLD"
    rc = [s_ for s_ in r["steps"] if s_["step"] == "RECONCILE"][-1]
    assert any(h["why"] == "UNCERTAIN_ASSUME_MAY_FILL" and D(h["reserved_qty"]) == D("0.5") for h in rc["hold"])
    cs = [s_ for s_ in r["steps"] if s_["step"] == "CANCEL_SURVIVOR"]
    assert cs and cs[0]["via"] == "PREVALIDATE_ROLLBACK"
    unc = [x for x in sim.ex._ledger["orders"].values() if x["state"] == X.UNCERTAIN]
    assert len(unc) == 1 and unc[0]["side"] == DN and unc[0].get("mh_recovery_pair")
    assert not unc[0].get("mh_recovery_done")
    # never re-sent: one DOWN submit attempt for it, no duplicate client ids
    _no_duplicates(sim)
    assert not [s for s in sim.venue.sent if s.get("post_only") is False]


def test_venue_ends_a_leg_after_acceptance_survivor_withdrawn(tmp_path, monkeypatch):
    """Both legs accepted; the venue then cancels DOWN unfilled on its own (e.g. a post-only reject after
    acceptance). The next step detects it and withdraws UP by exact id before anything else acts."""
    _env(monkeypatch, prevalidate=True)
    sim = H._msim(tmp_path, monkeypatch, path=H.osc50, fallback=False)       # slow: the pair rests a while
    _record(sim)
    st = {"done": None}
    real_step = sim.ex.step

    def step(**k):
        if st["done"] is None and float(k.get("t_in_window_s") or 0) >= 40:
            pairs = [r for r in sim.ex._ledger["orders"].values()
                     if r.get("mh_init_pair") and r["state"] in X.OPEN]
            dn = [r for r in pairs if r["side"] == DN]
            if len(pairs) == 2 and dn and D(sim.venue.cum[dn[0]["venue_order_id"]]) == 0 \
                    and D(sim.venue.cum[[r for r in pairs if r["side"] == UP][0]["venue_order_id"]]) == 0:
                sim.venue.retired.add(dn[0]["venue_order_id"])      # venue-side end, not our cancel
                st["done"] = dn[0]["venue_order_id"]
        return real_step(**k)
    sim.ex.step = step
    sim.session.run()
    assert st["done"]
    r = next((r for _t, r in sim.recs if r["phase"] == "DETECT_VENUE_ENDED"), None)
    assert r is not None, [x["phase"] for _t, x in sim.recs]
    assert r["steps"][0]["why"] == "SIBLING_ENDED_AT_VENUE_UNFILLED"
    reads = [s_ for s_ in r["steps"] if s_["step"] == "RECONCILE_READ"]
    assert reads and reads[0]["via"] == "EXACT_CANCEL_REREAD"
    assert r["state"] in ("DONE", "REPLAN", "HOLD")
    _no_duplicates(sim)
    H._cycle_invariants(sim)


# ------------------------------------------------------------------ OFF parity

def _sends(sim):
    return [{k: v for k, v in s.items() if k != "client_order_id"} for s in sim.venue.sent]


@pytest.mark.parametrize("fault", [False, True])
def test_off_parity_unset_and_non_exact_values_send_identically(tmp_path, monkeypatch, fault):
    out = []
    for i, val in enumerate((None, "on", "YES")):
        with monkeypatch.context() as mp:
            _env(mp, recovery=False)
            if val is not None:
                mp.setenv(X.MH_INIT_RECOVERY_ENV, val)
            sim = H._msim(tmp_path / str(i), mp, path=H.fast_osc, fallback=False)
            if fault:
                _stale_down_init(mp, sim)
            sim.session.run()
            out.append((_sends(sim), sorted(sim.venue.cancelled_ids())))
    assert out[0] == out[1] == out[2] and len(out[0][0]) >= 4


def test_on_without_any_asymmetric_outcome_sends_identically(tmp_path, monkeypatch):
    out = []
    for i, val in enumerate((None, "ON")):
        with monkeypatch.context() as mp:
            _env(mp, recovery=val == "ON", prevalidate=True)
            sim = H._msim(tmp_path / str(i), mp, path=H.fast_osc, fallback=False)
            sim.session.run()
            out.append((_sends(sim), sorted(sim.venue.cancelled_ids())))
    assert out[0] == out[1] and len(out[0][0]) >= 4
