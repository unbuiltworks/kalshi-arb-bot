"""Position cycle / first-check IOC: review of the book-integrity change (offline; simulated venue; mechanism
only, never venue, fill or economic evidence).

1. LIVENESS HOLD. A refusal that comes from the cycle's own liveness rule alone (reconnect backlog, not
   connected, no complete frame for this market) fed the fail-closed withdrawal of everything resting,
   including the resting cover of a one-sided position. Three episodes in one window spent both
   unfilled-replaces and left the position unhedged with nothing resting. Now the cover stays; nothing is
   placed or re-priced on such a book; orders that could add exposure are withdrawn as before.
2. FIRST CHECK OR NEVER for those refusals: the crossing order is not sent later in the window.
3. The withdraw-both branch of the opening-pair rule, with its send and replace counts.
4. One maker preview refusal per window is a pre-send abort; the second is booked as before the rule.
5. Grade b on the legacy venue says "submitted", not "filled"."""
import json
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from src import l5_pmus_transport as T
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_first_check import first_check_env
from tests.test_l5_btc5m_winwin_live_fix2 import M0, T0

#: UP fills at ~t=10, DOWN runs away five ticks, comes back through the cover's price at ~t=130
COVER = [(0, .50), (8, .50), (14, .45), (120, .45), (140, .56), (300, .56)]
FLAT = [(0, .50), (300, .50)]
EPISODES = {3: ((20, 26), (40, 46), (60, 66)),
            5: ((20, 26), (40, 46), (60, 66), (80, 86), (100, 106))}


def _run(tmp_path, pts, *, tamper=None, model=None, name="x", prepare_more=None):
    seen = {"cancels": [], "holds": []}

    def prepare(sim):
        snap, cancel, step = sim.venue.ws_book.snapshot, sim.venue.cancel, sim.ex.step

        def step_(**k):
            rep = step(**k)
            if rep.get("cycle_liveness_hold"):
                seen["holds"].append(rep["cycle_liveness_hold"])
            return rep
        sim.ex.step = step_

        def snapshot(slug):
            got = snap(slug)
            if tamper is not None and isinstance(got, dict):
                got = tamper(dict(got), sim.clock() - T0.timestamp())
            return got

        def cancel_(order_id, market_slug=None):
            seen["cancels"].append((round(sim.clock() - T0.timestamp(), 2), order_id))
            return cancel(order_id, market_slug)
        sim.venue.ws_book.snapshot, sim.venue.cancel = snapshot, cancel_
        if prepare_more is not None:
            prepare_more(sim)

    def inspect(sim, out):
        out["counts"] = X.cycle_window_counts(sim.ex._ledger["orders"], M0)
        out["rows"] = [dict(r) for r in sim.ex._ledger["orders"].values()]
        out["halted"] = getattr(sim.ex, "halted_reason", None)
        out["venue_saw"] = len(sim.venue.sent)
        out["book_reasons"], out["holds"], out["fallback"] = {}, list(seen["holds"]), []
        for e in sim.session.events:
            if e.get("kind") != "L5_BTC5M_STEP":
                continue
            r = e.get("book_reason")
            if r:
                out["book_reasons"][r] = out["book_reasons"].get(r, 0) + 1
        for st in sim.steps():
            oc = ((st.get("maker_hybrid") or {}).get("fallback") or {}).get("outcome")
            if oc:
                out["fallback"].append(oc)

    run = A.run_scenario(first_check_env(), name, pts, workdir=str(tmp_path), conservative=D(1),
                         venue=D("20.7"), prepare=prepare, inspect=inspect, ioc_fill_model=model)
    assert not run.get("error") and run["preflight"] == "PASSED", run.get("error")
    return run, seen


def _gap(episodes):
    def tamper(snap, t):
        if any(a <= t < b for a, b in episodes):
            snap["gap_suspected"] = True
        return snap
    return tamper


# ------------------------------------------------------------------------------------ 1. liveness hold

def test_baseline_without_an_episode_ends_paired(tmp_path):
    run, seen = _run(tmp_path, COVER)
    assert run["reconcile"]["rows_qty"] == {"UP": "0.50", "DOWN": "0.50"} and run["sent"] == 4


@pytest.mark.parametrize("n", sorted(EPISODES))
def test_liveness_episodes_do_not_strand_a_covered_position(tmp_path, n):
    """Before: the cover was cancelled at the start of every episode and re-sent after it; the third
    episode found both unfilled-replaces spent and the window ended UP 0.50 / DOWN 0 with nothing resting."""
    run, seen = _run(tmp_path, COVER, tamper=_gap(EPISODES[n]))
    assert run["book_reasons"].get("AUTH_BOOK_GAP_SUSPECTED", 0) >= n
    # the same four sends as without any episode: opening pair, the one crossing order, the cover
    assert sorted((o["t"], o["side"], o["price"], o["post_only"]) for o in run["orders"]) == sorted([
        (0.0, "UP", "0.48", True), (0.0, "DOWN", "0.48", True),
        (10.0, "DOWN", "0.53", False), (15.0, "DOWN", "0.50", True)])
    # nothing is cancelled after the crossing step: the cover rests through every episode
    assert all(t <= 10 for t, _oid in seen["cancels"]), seen["cancels"]
    assert run["counts"]["replaced"] == 0 and run["counts"]["sent"] == 4
    assert run["holds"] and all(h["why"] == "AUTH_BOOK_GAP_SUSPECTED" and len(h["kept"]) == 1
                                for h in run["holds"])
    rec = run["reconcile"]
    assert rec["rows_qty"] == {"UP": "0.50", "DOWN": "0.50"} and rec["qty_match"]
    assert D(rec["payoff_if_up_usd"]) == D(rec["payoff_if_down_usd"]) == D("0.01")


@pytest.mark.parametrize("key,value,reason", [("connected", False, "AUTH_BOOK_DISCONNECTED"),
                                              ("btc5m_full_age_s", 45.0, "AUTH_BOOK_MARKET_STALE")])
def test_the_other_liveness_refusals_keep_the_cover_too(tmp_path, key, value, reason):
    def tamper(snap, t):
        if any(a <= t < b for a, b in EPISODES[3]):
            snap[key] = value
        return snap
    run, seen = _run(tmp_path, COVER, tamper=tamper)
    assert run["book_reasons"].get(reason, 0) >= 3
    assert all(t <= 10 for t, _oid in seen["cancels"]), seen["cancels"]
    assert run["reconcile"]["rows_qty"] == {"UP": "0.50", "DOWN": "0.50"} and run["sent"] == 4


def test_a_stale_socket_still_withdraws_everything(tmp_path):
    """The existing fail-closed withdrawal is untouched: only the cycle's own liveness refusals hold."""
    def tamper(snap, t):
        if 20 <= t < 26:
            snap["stream_age_s"] = 30.0
        return snap
    run, seen = _run(tmp_path, COVER, tamper=tamper)
    assert not run["holds"]
    assert [t for t, _oid in seen["cancels"] if 20 <= t < 30], seen["cancels"]
    assert not any(r in run["book_reasons"] for r in X.CYCLE_LIVENESS_ONLY), run["book_reasons"]


def test_a_flat_window_withdraws_both_opening_legs_on_a_liveness_refusal(tmp_path):
    """Orders that could ADD exposure never rest on a book the liveness rule refuses. The cost is stated:
    all four chronological sends are spent before any fill."""
    run, seen = _run(tmp_path, FLAT, tamper=_gap(((6, 40),)))
    assert not run["holds"]
    first = sorted(t for t, _oid in seen["cancels"])[:2]
    assert len(first) == 2 and first[0] == first[1] and 6 <= first[0] <= 10, seen["cancels"]
    assert run["counts"]["sent"] == 4 and run["counts"]["replaced"] == 2
    assert all(o["post_only"] for o in run["orders"])
    assert run["reconcile"]["rows_qty"] == {"UP": "0", "DOWN": "0"}


def _row(side, qty="0.50", **kw):
    r = {"market": M0, "side": side, "qty": qty, "filled_qty": "0", "state": X.LIVE, "post_only": True,
         "venue_order_id": "v9", "reason": WW.REASON, "price": "0.50"}
    r.update(kw)
    return r


def _inv(up, down):
    return {"UP": {"qty": D(up), "cost": D("0")}, "DOWN": {"qty": D(down), "cost": D("0")}}


HOLD_BOOK = {"bid": None, "ask": None, "cycle_liveness_only": "AUTH_BOOK_GAP_SUSPECTED"}


def test_only_a_confirmed_gap_reducing_cover_is_kept(monkeypatch):
    monkeypatch.setenv(X.POSITION_CYCLE_ENV, "ON")
    keep = X.cycle_liveness_keep
    cover = [("c1", _row("DOWN"))]
    assert keep(HOLD_BOOK, _inv(".50", "0"), cover, 20, WW.REASON) == {"c1"}
    # flat: both opening legs add exposure
    assert keep(HOLD_BOOK, _inv("0", "0"), [("a", _row("UP")), ("b", _row("DOWN"))], 20, WW.REASON) == set()
    # the held side is never kept; only the short side's order is
    assert keep(HOLD_BOOK, _inv(".50", "0"), [("a", _row("UP")), ("b", _row("DOWN"))], 20,
                WW.REASON) == {"b"}
    # more working on the short side than the confirmed gap: it could over-fill, keep nothing
    assert keep(HOLD_BOOK, _inv(".50", "0"), [("c1", _row("DOWN", qty="0.51"))], 20, WW.REASON) == set()
    assert keep(HOLD_BOOK, _inv(".50", "0"), cover + [("c2", _row("DOWN", qty="0.01"))], 20,
                WW.REASON) == set()
    assert keep(HOLD_BOOK, _inv(".50", ".20"), [("c1", _row("DOWN", qty="0.30"))], 20, WW.REASON) == {"c1"}
    # anything not plainly a live resting maker order of this mode: keep nothing
    for bad in (dict(post_only=False), dict(state="NEW"), dict(venue_order_id=None),
                dict(cancel_requested=True), dict(reason="TAKER_OPEN_COMPLETE"),
                dict(uncertain_reason="X"), dict(filled_qty="0.50")):
        assert keep(HOLD_BOOK, _inv(".50", "0"), [("c1", _row("DOWN", **bad))], 20, WW.REASON) == set(), bad
    # never on any other unusable book, never past the runner's stop, never with the cycle off
    for book in ({"bid": None, "ask": None}, dict(HOLD_BOOK, cycle_liveness_only="STREAM_STALE"),
                 dict(HOLD_BOOK, bid=D(".49")), None):
        assert keep(book, _inv(".50", "0"), cover, 20, WW.REASON) == set(), book
    assert keep(HOLD_BOOK, _inv(".50", "0"), cover, 270, WW.REASON) == set()
    assert keep(HOLD_BOOK, _inv(".50", "0"), cover, None, WW.REASON) == set()
    assert keep(HOLD_BOOK, None, cover, 20, WW.REASON) == set()
    monkeypatch.delenv(X.POSITION_CYCLE_ENV)
    assert keep(HOLD_BOOK, _inv(".50", "0"), cover, 20, WW.REASON) == set()


# ------------------------------------------------------------------------------ 2. first check or never

def test_a_fill_met_by_a_liveness_refusal_never_crosses_later(tmp_path):
    """Before: the first evaluation could not be made during the episode, did not spend the attempt, and
    the crossing order went out when the book came back (t=75 in this path)."""
    run, seen = _run(tmp_path, A.SCENARIOS["reversals"], tamper=_gap(((2, 70),)), model=A.IOC_FILL_MODEL)
    assert all(o["post_only"] for o in run["orders"]), run["orders"]
    assert run["ioc_audit"] == [] and run["counts"][X.CYCLE_TAKER] == 0
    closed = [r[X.FIRST_CHECK_CLOSED_KEY] for r in run["rows"] if r.get(X.FIRST_CHECK_CLOSED_KEY)]
    assert len(closed) == 1 and closed[0]["why"] == "AUTH_BOOK_GAP_SUSPECTED"
    assert "HANDED_OVER:FIRST_CHECK_CLOSED" in run["fallback"]
    # the missing leg was the cover all along: kept through the episode
    assert run["holds"]


def test_a_first_check_refused_on_a_stale_market_book_never_crosses_later(tmp_path):
    """This market's complete book is 4 s old at the first check (limit 3.0 s) and fresh again one step
    later. Before: REFUSED once, then the crossing order was sent on the later book."""
    def tamper(snap, t):
        if 6 <= t < 12:
            snap["btc5m_full_age_s"] = 4.0
        return snap
    run, seen = _run(tmp_path, A.SCENARIOS["stranded_mild"], tamper=tamper, model=A.IOC_FILL_MODEL)
    assert all(o["post_only"] for o in run["orders"]), run["orders"]
    assert run["fallback"].count("REFUSED:BOOK_STALE_FOR_MARKET") == 1
    assert "HANDED_OVER:FIRST_CHECK_CLOSED" in run["fallback"]
    closed = [r[X.FIRST_CHECK_CLOSED_KEY] for r in run["rows"] if r.get(X.FIRST_CHECK_CLOSED_KEY)]
    assert len(closed) == 1 and closed[0]["why"] == "BOOK_STALE_FOR_MARKET"
    # one crossing per window is unchanged: the attempt is simply never made
    assert run["counts"][X.CYCLE_TAKER] == 0


def test_a_cost_refusal_is_re_evaluated_exactly_as_before(tmp_path):
    """Not changed: a first check refused on COST (existing behaviour) is evaluated again on later steps."""
    run, seen = _run(tmp_path, A.SCENARIOS["oscillating_fast"], model=A.IOC_FILL_MODEL)
    assert len([o for o in run["fallback"] if o.startswith("NO_CROSS")]) > 1
    assert not [r for r in run["rows"] if r.get(X.FIRST_CHECK_CLOSED_KEY)]
    assert "HANDED_OVER:FIRST_CHECK_CLOSED" not in run["fallback"]


# ------------------------------------------------------------------- 3. opening pair: withdraw-both branch

def test_withdraw_both_spends_two_sends_and_both_replaces_while_flat(tmp_path, monkeypatch):
    """The planner moves ONE resting opening leg DOWN a tick while flat (not an upward chase). The pair is
    withdrawn together and re-proposed: sends 3 and 4 and BOTH unfilled-replaces are spent before any fill
    (the signed predecessor spent one send and one replace, and left the sibling resting alone for a step).
    The planner's output is altered at one step to reach the branch; everything after it is production."""
    real = WW.position_cycle

    def altered(**k):
        want, tr = real(**k)
        if float(k["t"]) == 5.0 and len(want) == 2:
            want = [dict(w, price=w["price"] - D("0.01")) if w["side"] == "UP" else w for w in want]
        return want, tr
    monkeypatch.setattr(WW, "position_cycle", altered)
    run, seen = _run(tmp_path, FLAT)
    at5 = [oid for t, oid in seen["cancels"] if t == 5.0]
    assert len(at5) == 2, seen["cancels"]                       # never one leg alone
    assert [(o["t"], o["post_only"]) for o in run["orders"]] == [(0.0, True)] * 2 + [(10.0, True)] * 2
    assert {o["side"] for o in run["orders"][2:]} == {"UP", "DOWN"}
    assert run["counts"]["sent"] == 4 and run["counts"]["replaced"] == X.CYCLE_UNFILLED_REPLACE_LIMIT == 2
    assert run["counts"][X.CYCLE_RISK] == 4 and run["reconcile"]["rows_qty"] == {"UP": "0", "DOWN": "0"}


# ------------------------------------------------------------------------- 4. maker preview refusals

def _preview_run(tmp_path, refuse):
    seen = {"n": 0, "previews": 0, "posted": 0}

    def more(sim):
        venue = sim.venue
        fake_submit = venue.submit

        def submit(intent):
            seen["n"] += 1
            if seen["n"] not in refuse:
                return fake_submit(intent)
            assert intent["post_only"] is True

            def send(method, path, body, base):
                if path == "/v1/order/preview":
                    seen["previews"] += 1
                    return {}                              # no order echoed: PG.require_echo refuses
                seen["posted"] += 1
                return fake_submit(intent)
            venue.series, venue.market_slug = "BTC5M", intent["market"]
            venue._require_armed = lambda: None
            venue.limiter = SimpleNamespace(before=lambda **kw: None, on_success=lambda: None,
                                            on_429=lambda: None)
            venue.http = SimpleNamespace(request=send)
            venue._request = lambda *a, **k: T.PmusTransport._request(venue, *a, **k)
            return T.PmusTransport.submit(venue, intent)
        venue.submit = submit
    run, _ = _run(tmp_path, FLAT, prepare_more=more)
    return run, seen


def test_a_second_refused_maker_preview_in_a_window_halts_as_before(tmp_path):
    """A venue that reads every post-only order differently must not be previewed again and again."""
    run, seen = _preview_run(tmp_path, refuse=set(range(1, 50)))
    assert seen["posted"] == 0 and seen["previews"] == 2
    aborted = [r for r in run["rows"] if X._confirmed_abort(r)]
    assert len(aborted) == X.CYCLE_MAKER_PREVIEW_ABORT_LIMIT == 1
    assert aborted[0]["presend_abort"]["why"] == X.CYCLE_MAKER_PREVIEW_REFUSED
    bad = [r for r in run["rows"] if r.get("uncertain_reason")]
    assert len(bad) == 1 and run["halted"]
    # the second one is counted as a send although the venue never had it (fail closed, as before)
    assert run["venue_saw"] == 0 and run["counts"]["sent"] == 1


def test_one_refused_maker_preview_is_still_only_an_abort(tmp_path):
    run, seen = _preview_run(tmp_path, refuse={1})
    assert seen["previews"] == 1 and not run["halted"]
    assert len([r for r in run["rows"] if X._confirmed_abort(r)]) == 1
    assert not [r for r in run["rows"] if r.get("uncertain_reason")]
    assert run["counts"]["sent"] == run["venue_saw"]


# ------------------------------------------------------------- 5. grade b is "submitted", not "filled"

@pytest.mark.parametrize("model,filled", [(None, False), (A.IOC_FILL_MODEL, True)])
def test_grade_b_does_not_mean_the_recovery_filled(tmp_path, model, filled):
    """Unchanged grader. On the legacy venue b is PASS on a crossing order that filled nothing and a
    window that ends one-sided; `recovery_check` is where the fill is judged."""
    run, _ = _run(tmp_path, A.SCENARIOS["stranded_mild"], model=model, name="stranded_mild")
    assert run["capabilities"]["b_stranded_recovery"] == 1
    assert run["recovery_check"]["matched_full_fill"] is filled and run["recovery_check"]["ok"] is filled
    rec = run["reconcile"]
    if not filled:
        assert rec["rows_qty"] == {"UP": "0.50", "DOWN": "0"}
        assert (D(rec["payoff_if_up_usd"]), D(rec["payoff_if_down_usd"])) == (D("0.26"), D("-0.24"))
