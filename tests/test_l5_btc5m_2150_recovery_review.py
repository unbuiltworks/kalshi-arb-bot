"""Dec 23, 21:50Z sensitivity using the real controller and a fake venue.

The five recovery snapshots come from the scrubbed trace. The opening
book, stale sibling poll, counterfactual rereads, arrivals and controls are
reconstructed. Use fresh synthetic reduced-limit approvals. No live I/O.
Displayed depth does not establish an executable fill.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_runner as R
from src import l5_btc5m_taker_open as TO
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401
from tests.test_l5_btc5m_winwin_live_fix2 import T0

# Window seconds, held-side bid, ask, bid size, ask size, stream age.
PATH = [(91.81, ".78", ".79", "51.77", "2456.54", ".091"),
        (96.15364837646484, ".76", ".77", "176.30", "2512.01", ".065"),
        (103.19421029090881, ".78", ".79", "1118.66", "76.30", ".102"),
        (111.2832498550415, ".78", ".79", "98.16", "1080", ".072"),
        (118.68079900741577, ".73", ".74", "1142.88", "80", ".030"),
        (131.15727186203003, ".75", ".76", "129.79", "1512", ".050")]


def exercise(tmp_path, settings, *, wait=30, patient=None, lock="0.00",
             heavy="UP", case="base", switch=None):
    light = "DOWN" if heavy == "UP" else "UP"
    env = dict(settings, L5_BTC5M_OPEN_FAST_PAIR="ON", L5_BTC5M_OPEN_REJECT_RETRY="ON",
               L5_BTC5M_OPEN_PAIR_LINK_ON_SECOND="ON", L5_BTC5M_OPEN_PAIR_ABORT_ONCE="ON",
               L5_BTC5M_OPEN_REDECIDE_STABLE="ON", L5_BTC5M_OPEN_PRECLAIM_RECHECK="ON",
               L5_BTC5M_WW_PROFIT_KEEP='{"retain":0.60}', L5_BTC5M_WW_FINISH_GAP="REPAIR",
               L5_BTC5M_FB_FAST_CANCEL_CONFIRM="ON", L5_BTC5M_FINISHED_WINDOW_WORST_CASE="ON")
    env[X.WW_OPEN_TAKER_WAIT_ENV] = str(wait)
    env[MH.OPEN_PATIENT_WAIT_ENV] = str(patient if patient is not None else wait)
    env[MH.FB_LOCKIN_TRIGGER_ENV] = lock
    env[X.FB_LOCKIN_RECHECK_ENV] = "ON"
    env.pop(X.FB_TIMED_LOCKIN_ENV, None)
    if switch is not None:
        env[X.FB_TIMED_LOCKIN_ENV] = switch
    points = list(PATH)
    if heavy == "DOWN":
        # Reverse the exposure, preserving the 0.77/0.21 opening quotes
        # despite the controller's asymmetric one-tick improvement.
        points[0] = (points[0][0], ".77", ".78", *points[0][3:])
    if case == "early_bounce":
        points[3] = (points[3][0], ".85", ".86", *points[3][3:])
    if case == "costly_bounce":
        points[3] = (points[3][0], ".77", ".78", *points[3][3:])
    if case in ("costly_bounce", "late_bounce"):
        points[4] = (points[4][0], ".85", ".86", *points[4][3:])
    if case == "late_cancel":
        points[4] = (points[4][0], ".78", ".79", *points[4][3:])
    cancels = []

    def record(t):
        return next((r for r in reversed(points) if r[0] <= t + 1e-5), points[0])

    def after_cancel(t, when):
        return cancels and round(t, 2) == cancels[-1] == when

    def book(t):
        _, b, a, *_ = record(t)
        if after_cancel(t, 131.16) or (case == "reprice" and after_cancel(t, 111.28)):
            b, a = ".74", ".75"
        b, a = D(b), D(a)
        if heavy == "DOWN":
            b, a = 1 - a, 1 - b
        return dict(bid=b, ask=a, age_s=.1)

    def prepare(s):
        v = s.venue
        orig, cancel, run, read = v.ws_book.snapshot, v.cancel, s.session.trade, v.order

        def now():
            return s.clock() - T0.timestamp()

        def depth(slug):
            r = orig(slug)
            _, _, _, b, a, age = record(now())
            if after_cancel(now(), 131.16):
                b, a, age = "1127.80", "1296", ".056"
            if after_cancel(now(), 111.28):
                if case == "stale_reread":
                    age = "4.5"
                if case == "slow_reread":
                    s.clock.sleep(4)
                if case == "thin_reread":
                    b = "1.99"
                if case == "missing_depth":
                    b = None
            if case == "missing_before" and round(now(), 2) == 111.28:
                b = None
            if heavy == "DOWN":
                b, a = a, b
            return dict(r, bid_shares=b, ask_shares=a, stream_age_s=age)

        def on_cancel(oid, market_slug=None):
            cancels.append(round(now(), 2))
            if cancels[-1] == 111.28:
                if case == "cancel_race":
                    v.fill_on_cancel.add(oid)
                if case == "late_cancel":
                    s.clock.sleep(16)
            return cancel(oid, market_slug)

        def snapshot(slug):
            # Fill the heavy opening leg and explicitly model a maker
            # reversal only in the indicated control cases.
            bounce = ((case == "early_bounce" and round(now(), 2) == 111.28)
                      or (case in ("costly_bounce", "late_bounce")
                          and round(now(), 2) == 118.68))
            for oid, o in list(v.by_oid.items()):
                if oid in v.retired or oid in v.full:
                    continue
                if (now() + 1e-5 >= points[1][0] and o["side"] == heavy
                        and oid in ("v1", "v2")):
                    v.fill(oid)
                if (bounce and o["post_only"] and o["side"] == light
                        and D(str(o["price"])) >= D(".15")):
                    v.fill(oid)
            return book(now())

        def replay():
            s.clock.t = T0.timestamp() + points[0][0]

            def advance(sess, *args, **kw):
                nxt = next((row[0] for row in points if row[0] > now() + 1e-5), 299.)
                s.clock.t = max(s.clock.t + .25, T0.timestamp() + nxt)

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(R, "stale_recompute_wait", advance)
                return run()

        def order(oid):
            if round(now(), 2) == 96.15:
                s.clock.sleep(2.2)
            r = read(oid)
            o = v.by_oid[oid]
            if not o["post_only"] and D(r["cumQuantity"]) > 0:
                px = D(str(o["price"]))
                fee = TO.worst_fee(px, px, D(r["cumQuantity"]), D(".11"), True)
                r["commissionNotionalTotalCollected"] = {"value": str(fee)}
            return r

        v.ws_book.snapshot, v.cancel, v.order = depth, on_cancel, order
        s.session.book_fn, s.session.trade = snapshot, replay

    def arrival(s, oid, o):
        if not o["post_only"]:
            assert o["side"] == light and o["reason"] == X.TAKER_OPEN_COMPLETE_REASON
            if case != "miss":
                s.venue.fill(oid, D(".25") if case == "partial" else None)

    def inspect(s, r):
        r["fb"] = {x["t_in_window_s"]: (x.get("maker_hybrid") or {}).get("fallback", {})
                   for x in s.steps()}
        r["live"] = s.ex.live_orders()

    out = A.run_scenario(env, "2150", book, conservative=D(".7604"), venue=D("20.7"),
                         workdir=str(tmp_path), prepare=prepare, post_submit=arrival, inspect=inspect)
    assert not out.get("error") and out["preflight"] == "PASSED"
    assert not out["live"] and out["reconcile"]["qty_match"]
    assert D(out["peak_reserved_gross_usd"]) <= 1
    assert D(out["peak_worst_case_loss_usd"]) <= D(".50")
    assert {(o["side"], D(o["price"]), o["post_only"]) for o in out["orders"][:2]} == {
        (heavy, D(".77"), True), (light, D(".21"), True)}
    takes = [(o["t"], D(o["price"])) for o in out["orders"] if not o["post_only"]]
    payoffs = [D(out["reconcile"]["payoff_if_" + x + "_usd"]) for x in ("up", "down")]
    return takes, sorted(payoffs), out["fb"]


@pytest.mark.parametrize("heavy", ["UP", "DOWN"])
@pytest.mark.parametrize("wait,patient,lock,switch,at", [
    (30, 30, "0.00", None, 131.16), (30, 30, "0.00", "OFF", 131.16),
    (30, 30, "0.00", "on", 131.16), (30, 5, "0.00", None, 131.16),
    (5, 30, "0.00", None, 131.16), (15, 15, "0.00", None, 111.28),
    (7, 7, "0.00", None, 111.28), (5, 5, "0.00", None, 103.19),
    (30, 30, ".01", None, 103.19), (30, 30, "0.00", "ON", 111.28)])
def test_wait_comparison(tmp_path, settings, heavy, wait, patient, lock, switch, at):
    takes, payoff, fb = exercise(tmp_path, settings, heavy=heavy, wait=wait,
                                 patient=patient, lock=lock, switch=switch)
    assert takes == [(at, D(".26" if at == 131.16 else ".22"))]
    assert payoff == [D("-.025" if at == 131.16 else "-.005")] * 2
    if switch == "ON":
        assert fb[103.19]["outcome"] == "WAITING_MAKER"
        assert fb[111.28]["eval"]["by_timed_lockin"]
        assert fb[111.28]["timed_lockin_after_withdraw"]["ok"]


@pytest.mark.parametrize("case,wait,switch,at,price,result", [
    ("early_bounce", 5, None, 103.19, ".22", "-.005"),
    ("early_bounce", 30, "ON", None, None, ".035"),
    ("costly_bounce", 15, None, 111.28, ".23", "-.010"),
    ("costly_bounce", 30, "ON", None, None, ".035"),
    ("late_bounce", 30, None, None, None, ".035"),
    ("late_bounce", 30, "ON", 111.28, ".22", "-.005")])
def test_maker_reversal(tmp_path, settings, case, wait, switch, at, price, result):
    takes, payoff, _ = exercise(tmp_path, settings, case=case, wait=wait, switch=switch)
    assert takes == ([] if at is None else [(at, D(price))])
    assert payoff == [D(result)] * 2


@pytest.mark.parametrize("heavy", ["UP", "DOWN"])
@pytest.mark.parametrize("case,outcome", [
    ("reprice", "HANDED_OVER_AFTER_CANCEL:TRIGGER_LAPSED"),
    ("thin_reread", "HANDED_OVER_AFTER_CANCEL:TRIGGER_LAPSED"),
    ("cancel_race", "HANDED_OVER_AFTER_CANCEL:TRIGGER_LAPSED"),
    ("missing_before", "REFUSED:BOOK_UNREADABLE_ONE_SIDE"),
    ("stale_reread", "CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP"),
    ("missing_depth", "CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP"),
    ("slow_reread", "REFUSED:RECOVERY_STALE"),
    ("late_cancel", "REFUSED:TIMED_LOCKIN_TIME_OR_GRANT")])
def test_cancel_and_reprice(tmp_path, settings, heavy, case, outcome):
    takes, payoff, fb = exercise(tmp_path, settings, heavy=heavy, switch="ON", case=case)
    assert fb[111.28]["outcome"] == outcome
    if case == "cancel_race":
        assert fb[111.28]["raced_fill"] and takes == [] and payoff == [D(".035")] * 2
    elif case == "late_cancel":
        assert all(t >= 126.2 for t, px in takes)
    else:
        assert takes == [(131.16, D(".26"))] and payoff == [D("-.025")] * 2


@pytest.mark.parametrize("case,worst", [("miss", "-.385"), ("partial", "-.190")])
def test_recovery_can_still_leave_exposure(tmp_path, settings, case, worst):
    takes, payoff, _ = exercise(tmp_path, settings, case=case, switch="ON")
    assert takes == [(111.28, D(".22"))] and payoff[0] == D(worst)


def test_exact_boundaries():
    book = dict(bid=".78", ask=".79", auth_bid=".78", auth_ask=".79",
                bid_shares="2", ask_shares="2", age_s=".1", price_source="AUTH_WS")
    plan = dict(ok=True, side="DOWN", qty=".50", gap=".50", heavy_avg=".77", limit=".22",
                fee=".010", fee_exact=".009438", marginal_loss_usd=".005")
    assert X._timed_lockin_ok(plan, book, "DOWN", 12)
    for elapsed in (None, "NaN", "11.999", "30", "30.001"):
        assert not X._timed_lockin_ok(plan, book, "DOWN", elapsed)
    for change in (dict(price_source=None), dict(age_s=None), dict(auth_bid=".79"),
                   dict(bid_shares="-1"), dict(age_s="-1"), dict(ask_shares="NaN")):
        assert not X._timed_lockin_ok(plan, dict(book, **change), "DOWN", 12)
    for change in (dict(qty=".49"), dict(fee=None), dict(heavy_avg="NaN"),
                   dict(fee_exact=".010001", marginal_loss_usd=".005001")):
        assert not X._timed_lockin_ok(dict(plan, **change), book, "DOWN", 12)


def test_rounded_fee_drop_cannot_buy_a_worse_limit():
    # A 1-cent quote change can lower the rounded fee by a full cent.
    # Recheck the original limit separately from the all-in cost.
    book = dict(bid=".10", ask=".11", auth_bid=".10", auth_ask=".11",
                bid_shares="2", ask_shares="2", age_s=".1", price_source="AUTH_WS")
    plan = dict(ok=True, side="DOWN", qty=".50", gap=".50", heavy_avg=".10", limit=".90",
                fee="0", fee_exact=".00495", marginal_loss_usd=".00495")
    assert X._timed_lockin_ok(plan, book, "DOWN", 15, ceiling=D(".90"))
    assert not X._timed_lockin_ok(plan, book, "DOWN", 15, ceiling=D(".89"))
