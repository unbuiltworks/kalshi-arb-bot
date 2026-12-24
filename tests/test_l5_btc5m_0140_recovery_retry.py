"""Dec 24, 01:40Z opening-recovery loss: the real controller on a fake venue.

Every row of TRACE is one step of the live window: the authenticated book
the step decided on (UP terms; sizes and stream age as recorded). The
fills, the cancel that took a later step to confirm and the taker that
did not fill are scripted from the same trace. Fresh synthetic
reduced-limit approvals; no order ids, no account data, no live I/O.

A quote that passes every cap is an ADMISSIBLE QUOTE, never a fill: each
taker outcome below is scripted explicitly and proves accounting only.
Payoffs are settlement dollars (if UP, if DOWN) net of fees, on this
scripted venue; none is a realized result.

The two research switches under test are default off and cannot be armed
(X.OPEN_EXPERIMENTS); `research_session` applies them after a clean start.
"""
import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R
from src import l5_btc5m_taker_open as TO
from tests import l5_btc5m_admission_check as A
from tests.l5_btc5m_research_session import research_session  # noqa: F401
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401
from tests.test_l5_btc5m_winwin_live_fix2 import T0

# Window seconds, UP bid, UP ask, bid size, ask size, stream age.
TRACE = [(73.59, ".37", ".38", "23.03", "1183", ".048"),
         (77.69, ".48", ".49", "165.13", "1005", ".017"),
         (84.74, ".51", ".52", "927.03", "121.47", ".035"),
         (92.74, ".47", ".48", "519", "1063.2", ".053"),
         (104.45, ".52", ".53", "1451.28", "54.62", ".043"),
         (110.79, ".51", ".52", "918.68", "476.5", ".035"),
         (116.89, ".53", ".54", "92.67", "1432.25", ".025"),
         (122.96, ".54", ".55", "1028.3", "1221", ".037"),
         (129.26, ".52", ".53", "19.96", "760.95", ".091"),
         (136.12, ".51", ".52", "512.01", "939.34", ".023"),
         (142.74, ".34", ".35", "6", "709.17", ".027"),
         (146.03, ".32", ".33", "1073.96", "123.43", ".037"),
         (161.53, ".45", ".46", "1045", "205.92", ".057"),
         (169.11, ".40", ".41", "1216.04", "869.37", ".077"),
         (172.57, ".40", ".41", "168.65", "1040.11", ".056"),
         (183.61, ".55", ".56", "1063.1", "60", ".032"),
         (189.93, ".59", ".60", "126.78", "1000", ".014"),
         (196.14, ".65", ".66", "100", "565.3", ".020"),
         (203.16, ".53", ".54", "995.32", "501", ".070"),
         (209.33, ".59", ".60", "21.1", "1164", ".024"),
         (215.66, ".56", ".57", "62.83", "1022.06", ".040"),
         (218.13, ".60", ".61", "1052.73", "14.6", ".104"),
         (230.47, ".65", ".66", "89.04", "918.88", ".084"),
         (237.79, ".91", ".92", "875.85", "1039.41", ".033"),
         (246.26, ".98", ".99", "1293.49", "47391.75", ".068"),
         (249.72, ".98", ".99", "334.24", "42222.84", ".100")]
# The book the same step recorded AFTER its decision, where the live lane
# refused a maker pre-send on it (PRESEND_TOUCH_MOVED). In-step re-reads
# of these steps see it; every other step's re-reads see its own book.
MOVED = {146.03: (".38", ".39"), 161.53: (".54", ".55"), 218.13: (".47", ".48"),
         230.47: (".71", ".72"), 237.79: (".97", ".98")}
# The lane's strategy switches beyond the shared reduced-limit profile.
# No limit, allowance, cap or authorizing document is among them.
LIVE = {"L5_BTC5M_FB_LOCKIN_TRIGGER": "0.00", "L5_BTC5M_FINISHED_WINDOW_WORST_CASE": "ON",
        "L5_BTC5M_FIRST_RUNG_FALLBACK": "ON", "L5_BTC5M_OPEN_FAST_HISTORY": "ON",
        "L5_BTC5M_WW_FINISH_GAP": "REPAIR", "L5_BTC5M_WW_PROFIT_KEEP": '{"retain": 0.60}',
        "L5_BTC5M_SIZE_AB_QTYS": "0.5,1.0", "L5_BTC5M_LATENCY_DETAIL": "ON",
        "L5_BTC5M_PREPARE_IO_DETAIL": "ON", "L5_BTC5M_ORDER_READ_RETRY": "ON",
        "L5_BTC5M_PREV_WINDOW_READ_RETRY": "ON",
        "L5_ALLOWLIST_OWN_PENDING_LAG_TOLERANT": "1",
        "L5_ALLOWLIST_OWN_SETTLED_LAG_TOLERANT": "1",
        "L5_ALLOWLIST_POSITIONS_LAGGING_TRANSIENT": "1",
        **{"L5_BTC5M_OPEN_" + k: "ON" for k in (
            "FAST_PAIR", "REJECT_RETRY", "PAIR_LINK_ON_SECOND", "PAIR_ABORT_ONCE",
            "REDECIDE_STABLE", "PRECLAIM_RECHECK")}}


def live_settings(settings):
    env = dict(settings, **LIVE)
    env.pop(X.STRADDLE_PAYOFF_SIZING_ENV, None)
    assert not A.limits_not_raised(settings, env)
    return env


def exercise(tmp_path, settings, *, extra=None, takes=(), reread=None, books=None,
             case="live", confirmation=None):
    """`takes`: filled quantity per taker order in order sent (missing or
    None = nothing fills). `reread`: {step: (bid, ask[, stream age])} seen
    by that step's in-step re-reads instead of MOVED. `books`: {step:
    (bid, ask)} replacing that step's own book. `case`: what happens to
    the FIRST taker order beyond `takes`, or (LATER cases) to the process
    and to exact-id reads of that order from the next step on."""
    env = dict(live_settings(settings), **(extra or {}))
    moved = {**MOVED, **(reread or {})}
    state = {"in_step": False, "sent": 0, "first": None, "later": False, "dropped": None}

    def record(t):
        return next((r for r in reversed(TRACE) if r[0] <= t + 1e-5), TRACE[0])

    def quote(t):
        row = record(t)
        own = (books or {}).get(row[0], row[1:3])
        return tuple(moved.get(row[0], own)) if state["in_step"] else own

    def book(t):
        q = quote(t)
        return dict(bid=D(q[0]), ask=D(q[1]), age_s=.1)

    def prepare(s):
        v = s.venue
        depth0, cancel, run, read, step = (v.ws_book.snapshot, v.cancel, s.session.trade,
                                           v.order, s.ex.step)

        def now():
            return s.clock() - T0.timestamp()

        def depth(slug):
            row, q = record(now()), quote(now())
            return dict(depth0(slug), bid_shares=row[3], ask_shares=row[4],
                        stream_age_s=q[2] if len(q) > 2 else row[5])

        def on_cancel(oid, market_slug=None):
            if round(now(), 2) == 142.74 and v.by_oid[oid]["post_only"]:
                # Requested, then two exact-id reads still NEW: confirmed
                # terminal only by the next step's read.
                v.lag[oid] = 2
            if oid == state["first"] and case == "cancel_unconfirmed":
                v.lag[oid] = 10 ** 6               # never reads back cancelled
            if oid == state["first"] and case == "cancel_slow":
                v.lag[oid] = 3                     # confirmed by a later step
            if oid == state["first"] and case == "cancel_race":
                v.fill_on_cancel.add(oid)          # the fill wins the race
            return cancel(oid, market_slug)

        def snapshot(slug):
            for oid, o in list(v.by_oid.items()):
                if (oid in ("v1", "v2") and o["side"] == "DOWN" and oid not in v.full
                        and now() + 1e-5 >= TRACE[1][0]):
                    v.fill(oid)                    # DOWN 0.50 @ 0.62, seen at 77.69 s
                if (case == "queue_bounce" and 136 < now() < 140 and o["side"] == "UP"
                        and oid not in v.retired and oid not in v.full and D(o["price"]) == D(".36")):
                    v.fill(oid)  # explicit synthetic fill, never inferred from the quote
            return book(now())

        def order(oid):
            o = v.by_oid[oid]
            if round(now(), 2) == 77.69:
                s.clock.sleep(2.2)                 # the opening legs' slow poll
            if (round(now(), 2) == 146.03 and o["post_only"] and o["side"] == "UP"
                    and not state["sent"]):
                s.clock.sleep(1.4)                 # the confirming read, as measured
            r = read(oid)
            if case == "queue_bad_id" and o["post_only"] and o["side"] == "UP":
                r["orderId"] = "other"
            if oid == state["first"] and state["later"]:
                if confirmation is not None:
                    r.update(confirmation)
                if case in ("ORDER_STATE_CANCEL_REQUESTED", "ORDER_STATE_CANCEL_REJECTED"):
                    r["state"] = case
                if case == "conflict_id":
                    r["orderId"] = "v999"
                if case == "conflict_market":
                    r["marketSlug"] = "different"
                if case == "conflict_qty":
                    r["quantity"] = "0.40"
                if case == "one_full" and not state.get("one_late"):
                    r.update(cumQuantity="0.50", state="ORDER_STATE_FILLED")
                    state["one_late"] = True
                if case in ("one_late", "one_late_fee") and not state.get("one_late"):
                    r["cumQuantity"] = "0.20" if case == "one_late" else "0.25"
                    state["one_late"] = True
                if case == "read_fails":
                    raise ConnectionError("venue read failed")
                r.update({"other_id": {"id": "v999"}, "late_fill": {"cumQuantity": "0.20"},
                          "leaves": {"leavesQuantity": "0.50"}}.get(case, {}))
                for key in {"no_cum": ["cumQuantity"], "no_leaves": ["leavesQuantity"],
                            "no_id": ["id"]}.get(case, []):
                    del r[key]
            if not o["post_only"] and D(r.get("cumQuantity", 0)) > 0:
                px = D(str(o["price"]))
                fee = TO.worst_fee(px, px, D(r["cumQuantity"]), D(".11"), True)
                r["commissionNotionalTotalCollected"] = {"value": str(fee)}
            return r

        def restart():
            """A new executor on the same durable ledger: everything the
            old one only remembered is gone; the wiring is kept."""
            new = X.Btc5mExecutor(v, s.ledger, now_fn=lambda: dt.datetime.fromtimestamp(
                s.clock(), dt.timezone.utc))
            wiring = {k: f for k, f in vars(s.ex).items() if callable(f)}
            state["dropped"] = sorted(set(vars(s.ex)) - set(vars(new)) - set(wiring))
            vars(s.ex).clear()
            vars(s.ex).update(vars(new), **wiring)

        def fail(*a, **kw):
            raise OSError("disk full")

        def one_step(**kw):
            if state["sent"] and not state["later"] and now() > 150:
                state["later"] = True
                if case == "restart":
                    restart()
                if case == "save_fails":
                    s.ex._save = fail
                if case == "resv_fails":
                    s.ex.sync_reservation = lambda *a, **kw: {"ok": False, "reason": "x"}
            state["in_step"] = True
            try:
                return step(**kw)
            finally:
                state["in_step"] = False

        def replay():
            s.clock.t = T0.timestamp() + TRACE[0][0]

            def advance(sess, *args, **kw):
                nxt = next((row[0] for row in TRACE if row[0] > now() + 1e-5), 299.)
                s.clock.t = max(s.clock.t + .25, T0.timestamp() + nxt)

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(R, "stale_recompute_wait", advance)
                return run()

        v.ws_book.snapshot, v.cancel, v.order = depth, on_cancel, order
        s.session.book_fn, s.session.trade, s.ex.step = snapshot, replay, one_step

    def arrival(s, oid, o):
        if o["post_only"]:
            return
        assert o["side"] == "UP" and o["reason"] == X.TAKER_OPEN_COMPLETE_REASON
        got = takes[state["sent"]] if state["sent"] < len(takes) else None
        state["sent"] += 1
        if state["sent"] == 1:
            state["first"] = oid
            if case == "lost_ack":
                raise TimeoutError("ack lost")
        if got is not None:
            s.venue.fill(oid, D(got))

    def inspect(s, r):
        r["fb"] = {x["t_in_window_s"]: (x.get("maker_hybrid") or {}).get("fallback", {})
                   for x in s.steps()}
        r["rows"] = [dict(row) for _, row in sorted(s.ex._ledger["orders"].items())]
        r["halted"], r["dropped"] = s.ex.halted_reason, state["dropped"]

    return A.run_scenario(env, "0140", book, conservative=D(".7604"), venue=D("20.7"),
                          workdir=str(tmp_path), prepare=prepare, post_submit=arrival,
                          inspect=inspect)


def step_of(t):
    return next(r[0] for r in reversed(TRACE) if r[0] <= t + 1e-5)


def summary(out):
    """(taker orders as (step, price, qty), payoff (if UP, if DOWN) net of
    fees, per-step recovery trace). Checks every sent order against the
    unchanged caps on the quote it was priced on."""
    assert not out.get("error") and out["preflight"] == "PASSED"
    assert D(out["peak_reserved_gross_usd"]) <= 1
    assert D(out["peak_worst_case_loss_usd"]) <= D(".50")
    takers = [(step_of(o["t"]), D(o["price"]), D(o["qty"]))
              for o in out["orders"] if not o["post_only"]]
    for t, f in out["fb"].items():
        if not f.get("attempt"):
            continue
        plan, ask = f["plan"], f.get("book_after_withdraw", {}).get("ask")
        assert D(plan["limit"]) == D(f["attempt"]["limit"]) <= D(".53")      # 1.15 - 0.62
        assert ask is None or D(ask) == D(plan["limit"])                     # zero slippage
        assert D(plan["loss_per_contract"]) <= D(".08")
        assert D(plan["marginal_loss_usd"]) + D(plan["spent_usd"]) <= D(".04")
        assert t < 194.2 and D(plan["qty"]) <= D(".50")
    r = out["reconcile"]
    assert r["qty_match"]
    return takers, (D(r["payoff_if_up_usd"]), D(r["payoff_if_down_usd"])), out["fb"]


def digest(out):
    return json.dumps([
        sorted((o["t"], o["side"], o["price"], o["qty"], o["reason"]) for o in out["orders"]),
        [(t, sorted(f), f.get("outcome"), f.get("eval", {}).get("verdict"), f.get("plan"))
         for t, f in sorted(out["fb"].items())],
        out["reconcile"], out["refusals"], out["halted"]], sort_keys=True, default=str)


def outcomes(fb, lo, hi):
    return [f.get("outcome") for t, f in sorted(fb.items()) if lo <= t <= hi]


F, Z = X.WW_OPEN_TAKER_FRESH_ENV, X.WW_OPEN_TAKER_RETRY_ENV
ALONE = (D("-.31"), D(".19"))          # DOWN 0.50 @ 0.62 unmatched: if UP, if DOWN
FIRST = (146.03, D(".33"), D(".50"))   # the one order the live lane sent
EXHAUSTED = "HANDED_OVER:RETRIES_EXHAUSTED"


def test_live_window_is_reproduced(tmp_path, settings):
    out = exercise(tmp_path, settings)
    takers, payoff, fb = summary(out)
    assert live_settings(settings)[X.TAKER_SLIPPAGE_TICKS_ENV] == "0"
    first = [(o["side"], D(o["price"]), D(o["qty"])) for o in out["orders"][:3]]
    assert sorted(first[:2]) == [("DOWN", D(".62"), D(".50")), ("UP", D(".36"), D(".50"))]
    assert first[2] == ("UP", D(".31"), D(".50")) and step_of(out["orders"][2]["t"]) == 84.74
    # No admissible crossing through 136 s: the maker bid is kept.
    quiet = [(t, f["outcome"], f["eval"]["verdict"]) for t, f in sorted(fb.items())
             if 77 < t < 140]
    assert len(quiet) == 9 and all(
        o in ("WAITING_MAKER", v) and v.startswith("NO_CROSS:") for _, o, v in quiet)
    # 142.74 s: admissible at 0.35, but the maker bid's cancel is not yet
    # confirmed, so nothing is sent.
    f = fb[142.74]
    assert (f["outcome"], f["eval"]["verdict"]) == ("CANCEL_PENDING", "CROSS")
    assert set(f["light_cancel"].values()) == {"PENDING"}
    assert (f["plan"]["limit"], f["plan"]["loss_per_contract"]) == ("0.35", "-0.0050")
    assert "attempt" not in f
    # 146.03 s: the cancel reads terminal and the one order goes out at the
    # ask of the book the step BEGAN with, never re-read: 0.33 while the
    # market was 0.38 / 0.39. It rests unfilled and is cancelled.
    f = fb[146.03]
    assert (f["outcome"], f["eval"]["verdict"]) == ("NONE", "CROSS")
    assert f["attempt"]["n"] == 1 and "book_after_withdraw" not in f
    assert (f["plan"]["limit"], f["plan"]["marginal_loss_usd"]) == ("0.33", "-0.01283950")
    assert takers == [FIRST]
    # Then no second order, whatever the book: 0.41 at 169 s and 172 s.
    assert outcomes(fb, 150, 195) == [EXHAUSTED] * 5
    assert outcomes(fb, 195, 300) == ["HANDED_OVER:PAST_DEADLINE"] * 9
    row = next(r for r in out["rows"] if r["reason"] == X.TAKER_OPEN_COMPLETE_REASON)
    assert (row["state"], D(row["filled_qty"])) == (X.CANCELLED, 0)
    assert payoff == ALONE and out["halted"] is None


@pytest.mark.parametrize("off", [{F: "OFF"}, {F: "on"}, {F: "1"}, {Z: "OFF"}, {Z: "1"},
                                 {Z: "4"}, {Z: "ON"}, {Z: " 2"}, {Z: "03"}, {F: "", Z: ""}])
def test_anything_but_the_exact_value_is_todays_behaviour(tmp_path, settings, off):
    today = digest(exercise(tmp_path / "a", settings))
    assert digest(exercise(tmp_path / "b", settings, extra=off)) == today


def test_both_switches_are_research_only():
    assert {F, Z} <= set(X.OPEN_EXPERIMENTS)
    for env in ({F: "ON"}, {Z: "2"}, {Z: "3"}):
        assert X.blocked_open_experiments(env) == tuple(env)
    assert [X.ww_open_taker_retry_total({Z: v}) for v in ("2", "3", "1", "4", "", "ON")] == [
        2, 3, 0, 0, 0, 0]
    assert X.ww_open_taker_retry_total({}) == 0


# --- fresh quote -----------------------------------------------------------

@pytest.mark.parametrize("takes,payoff", [((".50",), (D("-.015"), D("-.015"))), ((), ALONE)])
def test_fresh_quote_prices_on_the_reread_book(tmp_path, settings, takes, payoff):
    """The step's own re-read (0.38 / 0.39, as the lane recorded it after
    deciding) replaces the 0.32 / 0.33 the step began with."""
    takers, got, fb = summary(exercise(tmp_path, settings, extra={F: "ON"}, takes=takes))
    f = fb[146.03]
    assert f["fresh_quote"] == "FRESH_QUOTE" and f["book_after_withdraw"]["ask"] == "0.39"
    assert (f["plan"]["limit"], f["plan"]["loss_per_contract"],
            f["plan"]["marginal_loss_usd"]) == ("0.39", "0.0362", "0.01808450")
    assert takers == [(146.03, D(".39"), D(".50"))] and got == payoff
    # still one order only
    assert outcomes(fb, 150, 195) == [EXHAUSTED if not takes else "HANDED_OVER:OPENING_COMPLETE"] * 5


def test_fresh_quote_unchanged_book_sends_the_same_order(tmp_path, settings):
    takers, payoff, fb = summary(exercise(tmp_path, settings, extra={F: "ON"},
                                          reread={146.03: (".32", ".33")}))
    assert fb[146.03]["book_after_withdraw"]["ask"] == "0.33"
    assert takers == [FIRST] and payoff == ALONE


@pytest.mark.parametrize("quote,why", [((".43", ".44"), "LOSS_ABOVE_PER_CONTRACT"),
                                       ((".53", ".54"), "LIGHT_ABOVE_CAP")])
def test_fresh_quote_refuses_when_a_cap_fails_on_it(tmp_path, settings, quote, why):
    takers, payoff, fb = summary(exercise(tmp_path, settings, extra={F: "ON"},
                                          reread={146.03: quote}))
    f = fb[146.03]
    assert f["outcome"] == "HANDED_OVER_FRESH_QUOTE:" + why and "attempt" not in f
    # Nothing was sent, so the one permitted order is still unused: it goes
    # out at the next admissible quote (0.41 at 169.11 s), again re-read.
    assert takers == [(169.11, D(".41"), D(".50"))] and payoff == ALONE
    assert fb[169.11]["attempt"]["n"] == 1 and "book_after_withdraw" in fb[169.11]


def test_fresh_quote_refuses_an_unusable_reread(tmp_path, settings):
    takers, payoff, fb = summary(exercise(tmp_path, settings, extra={F: "ON"},
                                          reread={146.03: (".32", ".33", "3.5")}))
    f = fb[146.03]
    assert f["outcome"] == "REFUSED:FRESH_QUOTE:BOOK_UNREADABLE_AFTER_WITHDRAW"
    assert f["hold_maker"] and "attempt" not in f
    assert takers == [(169.11, D(".41"), D(".50"))] and payoff == ALONE


def test_fresh_quote_needs_zero_slippage(tmp_path, settings):
    takers, payoff, fb = summary(exercise(
        tmp_path, settings, extra={F: "ON", X.TAKER_SLIPPAGE_TICKS_ENV: "1"}))
    assert takers == [] and payoff == ALONE
    assert {fb[t]["outcome"] for t in (142.74, 146.03, 169.11, 172.57)} == {
        "REFUSED:FRESH_QUOTE:UNSUPPORTED_MODE"}


# --- bounded retry after a confirmed zero-fill cancellation -----------------

SECOND = (169.11, D(".41"), D(".50"))


def retried(fb, t, n):
    f = fb[t]
    assert f["attempt"]["n"] == n and f["zero_fill_retry"]["why"] is None
    assert f["fresh_quote"] and f["book_after_withdraw"]["ask"] == f["plan"]["limit"]
    assert f["resv_sync_after_withdraw"] is True
    return f


def test_retry_timeline_on_the_live_window(tmp_path, settings):
    """Three orders at most. Each quote below is ADMISSIBLE; none is a fill."""
    takers, payoff, fb = summary(exercise(tmp_path, settings, extra={Z: "3"}))
    assert fb[161.53]["outcome"] == "NO_CROSS:LOSS_ABOVE_PER_CONTRACT"       # ask 0.46
    assert fb[161.53]["plan"]["loss_per_contract"] == "0.1073"
    for t, n in ((169.11, 2), (172.57, 3)):                                  # ask 0.41
        f = retried(fb, t, n)
        assert (f["plan"]["loss_per_contract"], f["plan"]["marginal_loss_usd"],
                f["plan"]["spent_usd"]) == ("0.0566", "0.02830450", "0")
    assert takers == [FIRST, SECOND, (172.57, D(".41"), D(".50"))]
    assert outcomes(fb, 180, 195) == [EXHAUSTED] * 2
    assert fb[183.61]["zero_fill_retry"] == {"total": 3, "attempts": 3, "why": "ATTEMPT_BOUND"}
    assert payoff == ALONE


@pytest.mark.parametrize("takes,payoff,after", [
    ((None, ".50"), (D("-.025"), D("-.025")), "HANDED_OVER:OPENING_COMPLETE"),
    ((), ALONE, EXHAUSTED)])
def test_one_retry(tmp_path, settings, takes, payoff, after):
    out = exercise(tmp_path, settings, extra={Z: "2"}, takes=takes)
    takers, got, fb = summary(out)
    retried(fb, 169.11, 2)
    assert takers == [FIRST, SECOND] and got == payoff
    # 0.11 * 0.50 * 0.41 * 0.59 = 0.0133: one cent at the venue's rounding
    assert D(out["reconcile"]["fees_usd"]) == (D(".01") if takes else 0)
    assert outcomes(fb, 170, 195) == [after] * 3


def test_retry_with_fresh_quote_third_order_fills(tmp_path, settings):
    takers, payoff, fb = summary(exercise(tmp_path, settings, extra={Z: "3", F: "ON"},
                                          takes=(None, None, ".50")))
    assert takers == [(146.03, D(".39"), D(".50")), SECOND, (172.57, D(".41"), D(".50"))]
    assert payoff == (D("-.025"), D("-.025"))


@pytest.mark.parametrize("takes,sent,payoff", [
    ((".20",), [FIRST], (D("-.176"), D(".124"))),
    ((None, ".20"), [FIRST, SECOND], (D("-.202"), D(".098")))])
def test_partial_fill_ends_the_takers(tmp_path, settings, takes, sent, payoff):
    """Only the remainder is sought afterwards, and only by the maker bid."""
    out = exercise(tmp_path, settings, extra={Z: "3"}, takes=takes)
    takers, got, fb = summary(out)
    assert takers == sent and got == payoff
    last = sent[-1][0]
    assert all(f["outcome"] == EXHAUSTED and f["zero_fill_retry"]["why"] == "ATTEMPT_FILLED"
               for t, f in fb.items() if last < t < 194)
    later = [D(o["qty"]) for o in out["orders"] if o["post_only"] and step_of(o["t"]) > last]
    assert later and set(later) == {D(".30")}


def test_no_retry_while_the_cancel_is_unconfirmed(tmp_path, settings):
    takers, payoff, fb = summary(exercise(tmp_path, settings, extra={Z: "3"},
                                          case="cancel_unconfirmed"))
    assert takers == [FIRST] and payoff == ALONE
    assert set(outcomes(fb, 150, 300)) == {"PENDING_REMAINDER"}


def test_retry_only_after_a_later_step_confirms_the_cancel(tmp_path, settings):
    takers, payoff, fb = summary(exercise(tmp_path, settings, extra={Z: "3"},
                                          case="cancel_slow"))
    assert outcomes(fb, 150, 170) == ["PENDING_REMAINDER"] * 2
    assert "zero_fill_retry" not in fb[169.11]
    retried(fb, 172.57, 2)
    assert takers == [FIRST, (172.57, D(".41"), D(".50"))] and payoff == ALONE


def test_fill_that_races_the_cancel_is_not_retried(tmp_path, settings):
    takers, payoff, fb = summary(exercise(tmp_path, settings, extra={Z: "3"},
                                          case="cancel_race"))
    assert takers == [FIRST] and payoff == (D(".015"), D(".015"))
    assert fb[146.03]["outcome"] == "FILLED"


def test_lost_ack_is_never_retried(tmp_path, settings):
    out = exercise(tmp_path, settings, extra={Z: "3"}, case="lost_ack")
    takers, payoff, fb = summary(out)
    assert fb[146.03]["outcome"] == "REFUSED:LEG_NOT_ADMITTED:SUBMIT_UNCERTAIN"
    # Later read back cancelled and unfilled; the submit was still never
    # acknowledged, so the attempt stays spent.
    assert all(f["outcome"] == EXHAUSTED
               and f["zero_fill_retry"]["why"] == "ATTEMPT_NOT_ACKNOWLEDGED"
               for t, f in fb.items() if 150 < t < 194)
    assert takers == [FIRST] and payoff == ALONE


def test_retry_needs_zero_slippage(tmp_path, settings):
    takers, payoff, fb = summary(exercise(
        tmp_path, settings, extra={Z: "3", X.TAKER_SLIPPAGE_TICKS_ENV: "1"}))
    assert takers == [(146.03, D(".34"), D(".50"))] and payoff == ALONE
    assert all(f["outcome"] == EXHAUSTED and f["zero_fill_retry"]["why"] == "MODE"
               for t, f in fb.items() if 150 < t < 194)


def test_retry_is_priced_on_a_book_that_improved_after_the_verdict(tmp_path, settings):
    takers, payoff, fb = summary(exercise(tmp_path, settings, extra={Z: "2"},
                                          reread={169.11: (".38", ".39")}))
    assert fb[169.11]["eval"]["verdict"] == "CROSS"                          # judged at 0.41
    assert retried(fb, 169.11, 2)["plan"]["loss_per_contract"] == "0.0362"
    assert takers == [FIRST, (169.11, D(".39"), D(".50"))] and payoff == ALONE


def test_retry_refused_when_a_cap_fails_on_the_fresh_quote(tmp_path, settings):
    takers, payoff, fb = summary(exercise(tmp_path, settings, extra={Z: "2"},
                                          reread={169.11: (".43", ".44")}))
    f = fb[169.11]
    assert f["eval"]["verdict"] == "CROSS" and "attempt" not in f            # 0.41 at step start
    assert f["outcome"] == "HANDED_OVER_FRESH_QUOTE:LOSS_ABOVE_PER_CONTRACT"
    assert f["plan"]["loss_per_contract"] == "0.0871"
    retried(fb, 172.57, 2)
    assert takers == [FIRST, (172.57, D(".41"), D(".50"))] and payoff == ALONE


def test_no_retry_past_the_recovery_deadline(tmp_path, settings):
    """Order placed at 74.2 s + 120 s. An admissible 0.41 at 196 s is not taken."""
    takers, payoff, fb = summary(exercise(
        tmp_path, settings, extra={Z: "3"},
        reread={169.11: (".43", ".44"), 172.57: (".43", ".44")},
        books={196.14: (".40", ".41"), 203.16: (".40", ".41")}))
    assert takers == [FIRST] and payoff == ALONE
    assert fb[189.93]["zero_fill_retry"] == {"total": 3, "attempts": 1, "why": None}
    assert outcomes(fb, 195, 300) == ["HANDED_OVER:PAST_DEADLINE"] * 9


@pytest.mark.parametrize("ask,per_contract,usd", [
    (".40", "0.0464", "0.02320000"), (".43", "0.0770", "0.03848050"),
    (".44", "0.0871", None), (".46", "0.1073", None)])
def test_which_later_asks_are_inside_every_cap(tmp_path, settings, ask, per_contract, usd):
    bid = str(D(ask) - D(".01"))
    takers, _, fb = summary(exercise(tmp_path, settings, extra={Z: "2"},
                                     books={169.11: (bid, ask)}, reread={169.11: (bid, ask)}))
    plan = fb[169.11]["plan"]
    assert plan["loss_per_contract"] == per_contract
    if usd is None:
        assert fb[169.11]["outcome"] == "NO_CROSS:LOSS_ABOVE_PER_CONTRACT"
        assert (169.11, D(ask), D(".50")) not in takers
    else:
        assert plan["marginal_loss_usd"] == usd and takers[1] == (169.11, D(ask), D(".50"))


def test_restart_between_the_dead_order_and_the_retry(tmp_path, settings):
    """A new executor on the same ledger before the 161.53 s step: the
    count, the bound and the confirmation all come from durable rows and
    new venue reads, none from memory."""
    out = exercise(tmp_path, settings, extra={Z: "3"}, case="restart")
    takers, payoff, fb = summary(out)
    assert {"_mh_fb_ctx", "_step_book", "_step_probe"} <= set(out["dropped"])
    assert fb[161.53]["outcome"] == "NO_CROSS:LOSS_ABOVE_PER_CONTRACT"
    retried(fb, 169.11, 2), retried(fb, 172.57, 3)
    assert takers == [FIRST, SECOND, (172.57, D(".41"), D(".50"))] and payoff == ALONE
    assert fb[183.61]["zero_fill_retry"]["why"] == "ATTEMPT_BOUND"


@pytest.mark.parametrize("case,why,after,state", [
    ("other_id", "ORDER_ID_MISMATCH", "ATTEMPT_CONFIRM_FAILED", X.CANCELLED),
    ("no_id", "ORDER_ID_MISMATCH", "ATTEMPT_CONFIRM_FAILED", X.CANCELLED),
    ("no_leaves", "LEAVES_NOT_ZERO", "ATTEMPT_CONFIRM_FAILED", X.CANCELLED),
    ("read_fails", "READ_FAILED:ConnectionError", "ATTEMPT_CONFIRM_FAILED", X.CANCELLED),
    ("leaves", "LEAVES_NOT_ZERO", None, X.LIVE),            # booked live again: settled first
    ("no_cum", "FILL_NOT_ZERO", None, X.UNCERTAIN)])        # unreadable: halted
def test_no_retry_unless_the_same_order_reads_back_dead_and_empty(
        tmp_path, settings, case, why, after, state):
    """From 161.53 s the exact-id read of the dead order is wrong in one way."""
    out = exercise(tmp_path, settings, extra={Z: "3"}, case=case)
    takers, payoff, fb = summary(out)
    assert takers == [FIRST] and payoff == ALONE
    assert fb[161.53]["outcome"] == EXHAUSTED and "plan" not in fb[161.53]
    assert fb[161.53]["zero_fill_retry"]["why"] == "CONFIRM:" + why
    later = [f for t, f in sorted(fb.items()) if 162 < t < 194]
    if after:                              # stamped on the row: never asked again
        assert all(f["outcome"] == EXHAUSTED and f["zero_fill_retry"]["why"] == after
                   for f in later)
    else:
        assert {f["outcome"] for f in later} == {"PENDING_REMAINDER"}
    taker = next(r for r in out["rows"] if r["reason"] == X.TAKER_OPEN_COMPLETE_REASON)
    assert (taker["state"], taker["zero_fill_retry_refused"]) == (state, why)
    assert (out["halted"] is not None) == (state == X.UNCERTAIN)


def test_fill_reported_late_is_booked_and_ends_the_takers(tmp_path, settings):
    out = exercise(tmp_path, settings, extra={Z: "3"}, case="late_fill")
    takers, payoff, fb = summary(out)
    assert fb[161.53]["zero_fill_retry"]["why"] == "CONFIRM:FILL_NOT_ZERO"
    assert fb[169.11]["zero_fill_retry"]["why"] == "ATTEMPT_FILLED"
    assert takers == [FIRST] and payoff == (D("-.176"), D(".124"))


@pytest.mark.parametrize("case,why,halted", [
    ("save_fails", "LEDGER_NOT_DURABLE", True), ("resv_fails", "RESERVATION_SYNC_FAILED", False)])
def test_no_retry_without_durable_state_and_a_synced_reservation(
        tmp_path, settings, case, why, halted):
    out = exercise(tmp_path, settings, extra={Z: "3"}, case=case)
    takers, payoff, fb = summary(out)
    assert takers == [FIRST] and payoff == ALONE
    assert all(f["outcome"] == EXHAUSTED and f["zero_fill_retry"]["why"] == why
               and "plan" not in f for t, f in fb.items() if 150 < t < 194)
    assert (out["halted"] is not None) == halted


def test_raising_max_orders_is_not_the_retry(tmp_path, settings):
    """Negative control, switch absent: today's MAX_ORDERS=2 sends a second
    order after a partial fill. With the switch on that setting no longer
    grants one: a partial fill ends the takers."""
    two = {X.WW_OPEN_TAKER_ORDERS_ENV: "2"}
    takers, _, _ = summary(exercise(tmp_path / "a", settings, extra=two, takes=(".20",)))
    assert takers[0] == FIRST and len(takers) == 2 and takers[1][2] == D(".30")
    takers, payoff, fb = summary(exercise(tmp_path / "b", settings, extra=dict(two, **{Z: "3"}),
                                          takes=(".20",)))
    assert takers == [FIRST] and payoff == (D("-.176"), D(".124"))
    assert fb[169.11]["zero_fill_retry"]["why"] == "ATTEMPT_FILLED"


def row(n=1, **kw):
    r = dict(state=X.CANCELLED, venue_order_id="v%d" % n, venue_state="ORDER_STATE_CANCELED",
             filled_qty="0", filled_cost="0",
             mh_fallback={"attempt": n, "gap": "0.50", "limit": "0.33"})
    r.update(kw)
    return ("c%d" % n, r)


@pytest.mark.parametrize("fb,total,why", [
    ([row()], 2, None), ([row()], 3, None), ([row(1), row(2)], 3, None),
    ([], 2, "ATTEMPT_BOUND"), ([row(1), row(2)], 2, "ATTEMPT_BOUND"),
    ([row(1), row(2), row(3)], 3, "ATTEMPT_BOUND"),
    ([row()], 1, "ATTEMPT_BOUND"), ([row()], 4, "ATTEMPT_BOUND"), ([row()], 0, "ATTEMPT_BOUND"),
    ([row(mh_fallback=None)], 2, "ATTEMPT_NOT_ACKNOWLEDGED"),
    ([row(mh_fallback={"attempt": 1})], 2, "ATTEMPT_NOT_ACKNOWLEDGED"),
    ([row(mh_fallback={"attempt": "1", "limit": "0.33"})], 2, "ATTEMPT_NOT_ACKNOWLEDGED"),
    ([row(state=X.LIVE)], 2, "ATTEMPT_NOT_CONFIRMED_CANCELLED"),
    ([row(state=X.UNCERTAIN)], 2, "ATTEMPT_NOT_CONFIRMED_CANCELLED"),
    ([row(venue_state="ORDER_STATE_PENDING_CANCEL")], 2, "ATTEMPT_NOT_CONFIRMED_CANCELLED"),
    ([row(venue_state="ORDER_STATE_EXPIRED")], 2, "ATTEMPT_NOT_CONFIRMED_CANCELLED"),
    ([row(venue_state=None)], 2, "ATTEMPT_NOT_CONFIRMED_CANCELLED"),
    ([row(venue_order_id=None)], 2, "ATTEMPT_NOT_CONFIRMED_CANCELLED"),
    ([row(presend_abort={"why": "x"})], 2, "ATTEMPT_NOT_CONFIRMED_CANCELLED"),
    ([row(filled_qty="0.01")], 2, "ATTEMPT_FILLED"),
    ([row(filled_qty=None)], 2, "ATTEMPT_FILLED"),
    ([row(filled_qty="x")], 2, "ATTEMPT_FILLED"),
    ([row(filled_cost="0.01")], 2, "ATTEMPT_FILLED"),
    ([row(uncertain_reason="x")], 2, "ATTEMPT_NOT_CONFIRMED_CANCELLED"),
    ([row(zero_fill_retry_refused="ORDER_ID_MISMATCH")], 2, "ATTEMPT_CONFIRM_FAILED"),
    ([row(1), row(2, zero_fill_retry_refused="x")], 3, "ATTEMPT_CONFIRM_FAILED"),
    ([row(1), row(2, filled_qty="0.20")], 3, "ATTEMPT_FILLED"),
    ([row(1), row(1)], 3, "ATTEMPT_RECORD_INCOHERENT"),
    ([row(2)], 3, "ATTEMPT_RECORD_INCOHERENT"),
])
def test_zero_fill_retry_fault(fb, total, why):
    assert X.zero_fill_retry_fault(fb, total) == why


@pytest.mark.parametrize("case", [
    "ORDER_STATE_CANCEL_REQUESTED", "ORDER_STATE_CANCEL_REJECTED",
    "conflict_id", "conflict_market", "conflict_qty", "one_late", "one_late_fee", "one_full"])
def test_recovery_proof(tmp_path, settings, case):
    out = exercise(tmp_path, settings, extra={Z: "2"}, case=case)
    assert not out.get("error") and out["preflight"] == "PASSED"
    sent = [o for o in out["orders"] if not o["post_only"]]
    assert sent and len(sent) == 1, [o["t"] for o in sent]
    if case in ("one_late", "one_late_fee", "one_full"):
        first = next(r for r in out["rows"] if r["reason"] == X.TAKER_OPEN_COMPLETE_REASON)
        qty = D({"one_late": ".20", "one_late_fee": ".25", "one_full": ".50"}[case])
        fee = D("0" if case == "one_late" else ".01")
        assert D(first["filled_qty"]) == qty
        assert D(first["filled_cost"]) == qty * D(".33")
        assert D(first["venue_fees"]) == fee
        assert D(out["reconcile"]["fees_usd"]) == fee
        assert all(D(o["qty"]) <= D(".50") - qty for o in out["orders"]
                   if o["t"] >= 161 and o["side"] == "UP")


def test_no_duplicate_proof():
    assert X.zero_fill_retry_fault([row(1), row(2, venue_order_id="v1")], 3) is not None


@pytest.mark.parametrize("change", [
    {"venue_order_id": " "}, {"venue_order_id": True},
    {"venue_state": "ORDER_STATE_CANCEL_REQUESTED"},
    {"venue_state": "ORDER_STATE_CANCEL_REJECTED"}])
def test_no_unproven_durable_cancel(change):
    assert X.zero_fill_retry_fault([row(**change)], 2) == "ATTEMPT_NOT_CONFIRMED_CANCELLED"


@pytest.mark.parametrize("evidence", [
    {"intent": "ORDER_INTENT_BUY_SHORT"},
    {"outcomeSide": "OUTCOME_SIDE_NO"},
    {"side": "ORDER_SIDE_SELL"},
    {"action": "ORDER_ACTION_SELL"},
    {"orderId": "v999"},
    {"price": {"value": ".99"}},
    {"avgPx": {"value": ".33"}},
    {"commissionNotionalTotalCollected": {"value": ".01"}},
    {"state": "ORDER_STATE_CANCEL_REJECTED"},
    {"orderId": "v999", "cumQuantity": ".20"},
    {"marketSlug": "different", "cumQuantity": ".20"},
    {"quantity": ".40", "cumQuantity": ".20"},
    {"outcomeSide": "OUTCOME_SIDE_NO", "cumQuantity": ".20"},
])
def test_contradictory_retry_cannot_clear_on_a_repeat_poll(tmp_path, settings, evidence):
    # The session re-reads an uncertain taker on subsequent steps. Repeating
    # a contradictory response must not book a foreign fill or resume makers.
    out = exercise(tmp_path, settings, extra={Z: "2"}, confirmation=evidence)
    assert not out.get("error") and out["preflight"] == "PASSED"
    first = next(r for r in out["rows"] if r["reason"] == X.TAKER_OPEN_COMPLETE_REASON)
    assert D(first["filled_qty"]) == D(first["filled_cost"]) == 0
    assert first["state"] == X.UNCERTAIN and out["halted"]
    assert not [o for o in out["orders"] if o["t"] >= 161]


@pytest.mark.parametrize("side,intent,outcome,direction,wire", [
    ("UP", "BUY_LONG", "YES", "BUY", ".33"),
    ("DOWN", "BUY_SHORT", "NO", "SELL", ".67"),
])
def test_retry_evidence_uses_yes_denominated_price(side, intent, outcome, direction, wire):
    r = row(side=side, price=".33", market="m", qty=".50")[1]
    got = dict(id="v1", state="ORDER_STATE_CANCELED", cumQuantity="0", leavesQuantity="0",
               intent="ORDER_INTENT_" + intent, outcomeSide="OUTCOME_SIDE_" + outcome,
               side="ORDER_SIDE_" + direction, price={"value": wire}, avgPx={"value": "0"},
               commissionNotionalTotalCollected={"value": "0"})
    assert X._retry_read_fault(got, r) is None
    got["price"] = {"value": ".50"}
    assert X._retry_read_fault(got, r) is not None


def test_repeated_bad_cancel_retains_matching_fill_once(tmp_path, settings):
    evidence = {"state": "ORDER_STATE_CANCEL_REJECTED", "cumQuantity": ".25"}
    out = exercise(tmp_path, settings, extra={Z: "2"}, confirmation=evidence)
    assert not out.get("error") and out["preflight"] == "PASSED"
    first = next(r for r in out["rows"] if r["reason"] == X.TAKER_OPEN_COMPLETE_REASON)
    assert D(first["filled_qty"]) == D(".25")
    assert D(first["filled_cost"]) == D(".0825")
    assert D(out["reconcile"]["fees_usd"]) == D(".01")
    assert first["state"] == X.UNCERTAIN and out["halted"]
    assert not [o for o in out["orders"] if o["t"] >= 161]
