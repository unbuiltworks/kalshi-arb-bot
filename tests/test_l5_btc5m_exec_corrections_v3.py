"""Exec corrections v3 (btc5m-size-20261214-1900z review), each behind its own default-OFF switch:

  L5_BTC5M_OPEN_PAIR_PREVALIDATE=ON (with OPEN_PAIR_OR_SKIP=ON): at a flat opening both legs are claimed,
      reserved and written WITHOUT a POST, every leg's pre-send book check runs before either POST, and only
      a fully valid pair is sent. Live 19:05Z/19:10Z: leg 1 passed its check and was POSTed, leg 2 then failed
      PRESEND_BOOK_STALE, and the rollback cancel of leg 1 came after it had already filled.
  L5_BTC5M_PRESEND_TOUCH_TOL_TICKS="D,U": the pre-send touch rule tolerates small own-side bid moves
      (35 of 36 unique live refusals were TOUCH_MOVED, 18 upward, 19 a single tick). WOULD_CROSS and every
      unreadable case still refuse.

Production runner + executor + Win-Win against the fix2 simulated venue. Mechanism only; not venue evidence."""
from decimal import Decimal as D

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_open_pair_or_skip as OPS
from tests import test_l5_btc5m_size_ab_integration as S
from tests import test_l5_btc5m_winwin_live_fix2 as F

UP, DN = "UP", "DOWN"


def _q(bid, ask):
    return {"ok": True, "bid": D(bid), "ask": D(ask), "reason": None}


# ------------------------------------------------------------------ tolerance (pure)

def test_tolerance_default_and_malformed_mean_exact():
    assert X.presend_touch_tol({}) == (0, 0)
    for bad in ("1", "a,b", "1,2,3", "-1,2", "6,0", "1;2"):
        assert X.presend_touch_tol({X.PRESEND_TOL_ENV: bad}) == (0, 0), bad
    assert X.presend_touch_tol({X.PRESEND_TOL_ENV: "1,2"}) == (1, 2)
    assert X.presend_touch_tol({X.PRESEND_TOL_ENV: " 0 , 3 "}) == (0, 3)


def test_exact_rule_unchanged_without_tolerance():
    book = {"bid": "0.53", "ask": "0.55"}
    for tol in (None, (0, 0)):
        f = X.presend_book_fault(UP, "0.49", book, _q("0.52", "0.55"), tol=tol)
        assert f["why"] == "PRESEND_TOUCH_MOVED"
        f = X.presend_book_fault(UP, "0.49", book, _q("0.54", "0.55"), tol=tol)
        assert f["why"] == "PRESEND_TOUCH_MOVED"


def test_tolerance_accepts_small_moves_that_keep_the_order_under_the_touch():
    book = {"bid": "0.53", "ask": "0.55"}
    t = (1, 2)
    # live 19:10Z sample: UP 0.49, own bid 0.53 -> 0.52 (1 tick down, still 3c under)
    assert X.presend_book_fault(UP, "0.49", book, _q("0.52", "0.55"), tol=t) is None
    # own bid up 1 and 2 ticks: only further under the touch
    assert X.presend_book_fault(UP, "0.49", book, _q("0.54", "0.56"), tol=t) is None
    assert X.presend_book_fault(UP, "0.49", book, _q("0.55", "0.57"), tol=t) is None
    # DOWN own bid = 1 - UP ask: decision 0.45, now 0.44 (UP ask 0.55 -> 0.56)
    assert X.presend_book_fault(DN, "0.41", book, _q("0.53", "0.56"), tol=t) is None


def test_tolerance_still_refuses_large_adverse_and_touch_joining_moves():
    t = (1, 2)
    # 0710z: touch fell 5 ticks to our price
    f = X.presend_book_fault(UP, "0.53", {"bid": "0.58", "ask": "0.59"}, _q("0.53", "0.54"), tol=t)
    assert f["why"] == "PRESEND_TOUCH_MOVED"
    # 2 ticks down with D=1
    f = X.presend_book_fault(UP, "0.49", {"bid": "0.53", "ask": "0.55"}, _q("0.51", "0.55"), tol=t)
    assert f["why"] == "PRESEND_TOUCH_MOVED"
    # 1 tick down but the order would now JOIN the bid (offset 1c -> 0): refused
    f = X.presend_book_fault(UP, "0.24", {"bid": "0.25", "ask": "0.27"}, _q("0.24", "0.27"), tol=t)
    assert f["why"] == "PRESEND_TOUCH_MOVED"
    # 3 ticks up with U=2
    f = X.presend_book_fault(UP, "0.49", {"bid": "0.53", "ask": "0.55"}, _q("0.56", "0.58"), tol=t)
    assert f["why"] == "PRESEND_TOUCH_MOVED"
    # crossing and unreadable are never tolerated
    f = X.presend_book_fault(UP, "0.55", {"bid": "0.54", "ask": "0.56"}, _q("0.54", "0.55"), tol=(5, 5))
    assert f["why"] == "PRESEND_WOULD_CROSS"
    assert X.presend_book_fault(UP, "0.49", {"bid": "0.53", "ask": "0.55"}, None,
                                tol=(5, 5))["why"] == "PRESEND_BOOK_UNREADABLE"
    assert X.presend_book_fault(UP, "0.49", None, _q("0.53", "0.55"),
                                tol=(5, 5))["why"] == "PRESEND_DECISION_BOOK_UNREADABLE"


#: the 35 live TOUCH_MOVED refusals (unique orders), 19:00-19:15Z (side, price, own bid at decision, own bid at send)
LIVE_TOUCH_MOVED = "tests/data/btc5m_20261214_1900z_presend_touch_moved.json"


def test_live_refusals_under_tolerance_1_2():
    import json
    rows = json.load(open(LIVE_TOUCH_MOVED))
    assert len(rows) == 35
    kept, passed = [], []
    for r in rows:
        db, fb, px = D(r["own_bid_at_decision"]), D(r["own_bid_now"]), D(r["price"])
        # rebuild UP-terms books whose own-side bid is the recorded one (ask far above: no cross)
        if r["side"] == UP:
            dbook, fresh = {"bid": db, "ask": D("0.99")}, _q(fb, "0.99")
        else:
            dbook, fresh = {"bid": D("0.01"), "ask": 1 - db}, _q("0.01", 1 - fb)
        assert X.presend_book_fault(r["side"], px, dbook, fresh)["why"] == "PRESEND_TOUCH_MOVED"
        f = X.presend_book_fault(r["side"], px, dbook, fresh, tol=(1, 2))
        (kept if f else passed).append(r)
    # the tolerance clears most single-tick and small upward moves but keeps every large adverse move
    assert len(passed) >= 20
    assert all(D(r["own_bid_now"]) - D(r["own_bid_at_decision"]) >= D("-0.01") for r in passed)


# ------------------------------------------------------------------ pre-validated opening (end to end)

def _sim(tmp_path, mp, *, prevalidate, presend=True, tol=None):
    for k, v in OPS.LIVE.items():
        mp.setenv(k, v)
    mp.setenv(X.OPEN_PAIR_OR_SKIP_ENV, "ON")
    mp.delenv(X.SIMUL_OPEN_ENV, raising=False)
    for env, val in ((X.PRESEND_REFRESH_ENV, "ON" if presend else None),
                     (X.OPEN_PAIR_PREVALIDATE_ENV, "ON" if prevalidate else None),
                     (X.PRESEND_TOL_ENV, tol)):
        if val is None:
            mp.delenv(env, raising=False)
        else:
            mp.setenv(env, val)
    return S._sim(tmp_path, mp, OPS.flat, size_on=False)


def ww(sim):
    return [s for s in sim.venue.sent if s.get("reason") == WW.REASON]


def _stale_nth(monkeypatch, nths):
    """The pre-send check reports the n-th call(s) stale (1-based); the rest use the real rule."""
    seen = {"n": 0}
    real = X.presend_book_fault

    def fake(side, price, book, fresh, tol=None):
        seen["n"] += 1
        if seen["n"] in nths:
            return {"why": "PRESEND_TOUCH_MOVED", "test": True}
        return real(side, price, book, fresh) if tol is None else real(side, price, book, fresh, tol=tol)
    monkeypatch.setattr(X, "presend_book_fault", fake)
    return seen


def test_live_1905z_v2_posts_a_lone_first_leg_when_leg_two_is_stale(tmp_path, monkeypatch):
    """Reproduction (flag OFF = the deployed 0ef7bd3d path): leg 1 passes its own check and is POSTed, leg 2's
    check fails, and leg 1 has already been sent alone before the rollback."""
    sim = _sim(tmp_path, monkeypatch, prevalidate=False)
    _stale_nth(monkeypatch, {2})
    sim.session.run()
    first = ww(sim)[0]
    rows = sim.ex._ledger["orders"]
    stale = [r for r in rows.values() if r.get("presend_abort")]
    assert len(stale) == 1 and stale[0]["side"] != first["side"]     # leg 2 refused AFTER leg 1 was POSTed


def test_prevalidate_stale_second_leg_sends_neither(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, prevalidate=True)
    _stale_nth(monkeypatch, {2})
    sim.session.run()
    rows = sim.ex._ledger["orders"]
    aborted = [c for c, r in rows.items() if r.get("presend_abort")]
    assert {rows[c]["side"] for c in aborted} == {UP, DN}             # the whole pair, never one leg
    sent_ids = {s["client_order_id"] for s in sim.venue.sent}
    assert not (set(aborted) & sent_ids)
    for c in aborted:
        assert rows[c]["state"] == X.CANCELLED and rows[c]["venue_order_id"] is None
        assert D(str(rows[c]["filled_qty"])) == 0
    first_two = ww(sim)[:2]
    assert sorted(s["side"] for s in first_two) == [DN, UP]          # a later step sent the pair together
    assert sim.venue.cancelled == [] or ww(sim)[0]["side"] != ww(sim)[1]["side"]


def test_prevalidate_stale_first_leg_sends_neither(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, prevalidate=True)
    _stale_nth(monkeypatch, {1})
    sim.session.run()
    rows = sim.ex._ledger["orders"]
    aborted = [r for r in rows.values() if r.get("presend_abort")]
    assert {r["side"] for r in aborted} == {UP, DN}
    assert sorted(s["side"] for s in ww(sim)[:2]) == [DN, UP]


def test_prevalidate_pair_is_posted_with_no_check_between_the_two_posts(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, prevalidate=True)
    order = []
    real = X.presend_book_fault

    def spy(*a, **k):
        order.append(("check", a[0]))
        return real(*a, **k)
    monkeypatch.setattr(X, "presend_book_fault", spy)
    orig = sim.venue.submit

    def submit(intent):
        order.append(("post", intent["side"]))
        return orig(intent)
    sim.venue.submit = submit
    sim.session.run()
    head = order[:4]
    assert [k for k, _ in head] == ["check", "check", "post", "post"], head


def test_prevalidate_leg_two_not_reservable_leg_one_is_never_posted(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, prevalidate=True)
    real = X.Btc5mExecutor._place
    n = {"k": 0}

    def place(self, market, op, now, report, **kw):
        if op.get("reason") == WW.REASON:
            n["k"] += 1
            if n["k"] == 2:
                report["refused"].append({"order": dict(op), "reason": "TEST_SECOND_LEG_REFUSED"})
                return None
        return real(self, market, op, now, report, **kw)
    monkeypatch.setattr(X.Btc5mExecutor, "_place", place)
    sim.session.run()
    rows = sim.ex._ledger["orders"]
    unsent = [c for c, r in rows.items()
              if (r.get("presend_abort") or {}).get("why") == X.OPEN_PAIR_UNSENT_REASON]
    assert len(unsent) == 1
    assert unsent[0] not in {s["client_order_id"] for s in sim.venue.sent}
    assert rows[unsent[0]]["state"] == X.CANCELLED                    # reservation released, nothing sent
    assert sim.steps()[0]["cancelled"] == []                          # nothing to cancel: nothing was POSTed
    first_two = ww(sim)[:2]
    assert sorted(s["side"] for s in first_two) == [DN, UP]


def test_prevalidate_uncertain_second_post_keeps_reservation_withdraws_leg_one_no_duplicate(
        tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, prevalidate=True)
    k = {"n": 0}

    def before(intent):
        if intent.get("reason") == WW.REASON:
            k["n"] += 1
            if k["n"] == 2:
                raise ConnectionError("ack lost")
    sim.venue.before_submit = before
    sim.session.run()
    rows = [r for r in sim.ex._ledger["orders"].values() if r.get("reason") == WW.REASON]
    unc = [r for r in rows if r.get("state") == X.UNCERTAIN]
    assert unc                                                       # never released while unresolved
    assert any(c[0] == "v1" for c in sim.venue.cancelled)             # the accepted leg withdrawn by exact id
    ids = [s["client_order_id"] for s in sim.venue.sent]
    assert len(ids) == len(set(ids))                                  # nothing re-sent
    assert unc[0]["client_order_id"] not in ids if "client_order_id" in unc[0] else True


def test_prevalidate_leg_one_filled_before_withdrawal_stays_in_inventory(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, prevalidate=True)
    sim.venue.fill_on_cancel.add("v1")
    k = {"n": 0}

    def before(intent):
        if intent.get("reason") == WW.REASON:
            k["n"] += 1
            if k["n"] == 2:
                raise ConnectionError("ack lost")
    sim.venue.before_submit = before
    sim.session.run()
    inv = sim.ex.inventory(F.M0)
    side = sim.venue.by_oid["v1"]["side"]
    assert D(str(inv[side]["qty"])) == D(str(sim.venue.by_oid["v1"]["qty"]))


def test_prevalidate_without_staleness_sends_the_same_orders_as_v2(tmp_path, monkeypatch):
    out = []
    for on in (False, True):
        with monkeypatch.context() as mp:
            sim = _sim(tmp_path / str(on), mp, prevalidate=on)
            sim.session.run()
            out.append([{k: v for k, v in s.items() if k != "client_order_id"} for s in sim.venue.sent])
    assert out[0] == out[1] and len(out[0]) >= 2


def test_after_the_opening_accumulation_is_unchanged(tmp_path, monkeypatch):
    out = []
    for on in (False, True):
        with monkeypatch.context() as mp:
            for k, v in OPS.LIVE.items():
                mp.setenv(k, v)
            mp.setenv(X.OPEN_PAIR_OR_SKIP_ENV, "ON")
            mp.setenv(X.PRESEND_REFRESH_ENV, "ON")
            if on:
                mp.setenv(X.OPEN_PAIR_PREVALIDATE_ENV, "ON")
            sim = S._sim(tmp_path / ("o%s" % on), mp, F.oscillating, size_on=False)
            sim.session.run()
            out.append([{k: v for k, v in s.items() if k != "client_order_id"} for s in sim.venue.sent])
    assert out[0] == out[1] and len(out[0]) >= 2


def test_flags_default_off():
    assert X.open_pair_prevalidate_on({}) is False
    assert X.open_pair_prevalidate_on({X.OPEN_PAIR_PREVALIDATE_ENV: "ON"}) is True
    assert X.open_pair_prevalidate_on({X.OPEN_PAIR_PREVALIDATE_ENV: "on"}) is False


# ------------------------------------------------------------------ hardening: after validation

def _flat_st(**kw):
    st = {"ok": True, "qty": {"UP": D(0), "DOWN": D(0)}, "fills": []}
    st.update(kw)
    return st


def _rows(**over):
    a = {"side": UP, "state": X.LIVE, "filled_qty": "0", "open_pair": ["a", "b"], "venue_order_id": "v1"}
    b = {"side": DN, "state": X.CANCELLED, "filled_qty": "0", "open_pair": ["a", "b"], "venue_order_id": "v2",
         "venue_state": "ORDER_STATE_REJECTED"}
    b.update(over)
    return a, b


def test_orphan_pure_rules():
    a, b = _rows()
    assert X.open_pair_orphan([("a", a)], {"a": a, "b": b}, _flat_st())["withdraw"] == "a"
    # our own rollback cancel, a pre-send abort, a fill, an unsent row, an open (UNCERTAIN) sibling: no
    for over in ({"cancel_requested": True}, {"presend_abort": {"why": "X"}}, {"filled_qty": "0.1"},
                 {"venue_order_id": None}, {"state": X.UNCERTAIN}, {"state": X.LIVE}):
        a, b = _rows(**over)
        assert X.open_pair_orphan([("a", a)], {"a": a, "b": b}, _flat_st()) is None, over
    a, b = _rows()
    # not flat (inventory or a fill), unreadable state, untagged leg, two resting legs: no
    assert X.open_pair_orphan([("a", a)], {"a": a, "b": b}, _flat_st(qty={"UP": D("0.5"), "DOWN": D(0)})) is None
    assert X.open_pair_orphan([("a", a)], {"a": a, "b": b}, _flat_st(fills=[1])) is None
    assert X.open_pair_orphan([("a", a)], {"a": a, "b": b}, {"ok": False}) is None
    assert X.open_pair_orphan([("a", dict(a, open_pair=None))], {"a": a, "b": b}, _flat_st()) is None
    assert X.open_pair_orphan([("a", a), ("b", b)], {"a": a, "b": b}, _flat_st()) is None
    assert X.open_pair_orphan([("a", dict(a, filled_qty="0.2"))], {"a": a, "b": b}, _flat_st()) is None


def _venue_drops_second_leg(sim, fill_first=False):
    """The venue accepts both POSTs, then the second leg ends REJECTED/CANCELED unfilled without our cancel (a
    post-only guard on a book that moved between validation and arrival). Optionally leg 1 fills at once."""
    orig = sim.venue.submit
    n = {"k": 0}

    def submit(intent):
        ack = orig(intent)
        if intent.get("reason") == WW.REASON:
            n["k"] += 1
            oid = ack["order_id"]
            if n["k"] == 1 and fill_first:
                sim.venue.fill(oid)
            if n["k"] == 2:
                sim.venue.retired.add(oid)
        return ack
    sim.venue.submit = submit


def test_sibling_rejected_after_acceptance_resting_leg_withdrawn_by_exact_id(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, prevalidate=True)
    _venue_drops_second_leg(sim)
    sim.session.run()
    rows = sim.ex._ledger["orders"]
    tagged = [r for r in rows.values() if r.get("open_pair")]
    assert len(tagged) >= 2
    first = ww(sim)[0]
    v1 = "v%d" % (sim.venue.sent.index(first) + 1)
    assert any(c[0] == v1 for c in sim.venue.cancelled), sim.venue.cancelled   # withdrawn by exact id
    assert D(sim.venue.cum[v1]) == 0
    orph = [s for s in sim.steps() if "OPEN_PAIR_ORPHAN_WITHDRAWN" in str(s)]
    assert orph
    ids = [s["client_order_id"] for s in sim.venue.sent]
    assert len(ids) == len(set(ids))


def test_sibling_rejected_after_leg_one_filled_at_once_fill_is_kept_and_managed(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, prevalidate=True)
    _venue_drops_second_leg(sim, fill_first=True)
    sim.session.run()
    first = ww(sim)[0]
    v1 = "v%d" % (sim.venue.sent.index(first) + 1)
    inv = sim.ex.inventory(F.M0)
    assert D(str(inv[first["side"]]["qty"])) == D(str(first["qty"]))          # immediate fill kept
    assert not any("OPEN_PAIR_ORPHAN_WITHDRAWN" in str(s) for s in sim.steps())  # not flat: no orphan rule
    assert not any(c[0] == v1 for c in sim.venue.cancelled)                     # a filled order is not cancelled


def test_immediate_fill_of_leg_one_with_uncertain_leg_two(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, prevalidate=True)
    orig = sim.venue.submit
    k = {"n": 0}

    def submit(intent):
        if intent.get("reason") == WW.REASON:
            k["n"] += 1
            if k["n"] == 2:
                raise ConnectionError("ack lost")
        ack = orig(intent)
        if k["n"] == 1 and intent.get("reason") == WW.REASON:
            sim.venue.fill(ack["order_id"])
        return ack
    sim.venue.submit = submit
    sim.session.run()
    first = ww(sim)[0]
    inv = sim.ex.inventory(F.M0)
    assert D(str(inv[first["side"]]["qty"])) == D(str(first["qty"]))
    rows = [r for r in sim.ex._ledger["orders"].values() if r.get("reason") == WW.REASON]
    assert any(r.get("state") == X.UNCERTAIN for r in rows)
    ids = [s["client_order_id"] for s in sim.venue.sent]
    assert len(ids) == len(set(ids))


def test_orphan_rule_is_off_without_prevalidate(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, prevalidate=False)
    _venue_drops_second_leg(sim)
    sim.session.run()
    assert not any("OPEN_PAIR_ORPHAN_WITHDRAWN" in str(s) for s in sim.steps())
    assert not any(r.get("open_pair") for r in sim.ex._ledger["orders"].values())
