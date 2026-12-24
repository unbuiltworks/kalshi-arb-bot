"""BTC5m SIMPLE RULES through the real controller on the scripted venue.

The production Session, executor, Win-Win set step, `_place`, reservation,
exact-id cancel and opening taker recovery run unchanged; only the selector
L5_BTC5M_SIMPLE_RULES is added (after a clean start: it is research-only
and cannot be armed). Fresh synthetic reduced-limit approvals; no order
ids, no account data, no live I/O.

QUOTE PATHS are the step books of the 2026-12-24 01:00Z campaign windows
(window seconds, UP bid, UP ask): times and quotes only, depth and stream
age synthetic. A quote that an order could have traded at is NOT a fill.
EVERY FILL BELOW IS SCRIPTED, by one of two stated rules:

  touch     a resting maker bid fills in full at the first later step whose
            recorded own-side ask is at or below its price; a taker order
            fills in full when sent (its limit is the ask it was priced on)
  as-live   the 01:40Z harness of tests/test_l5_btc5m_0140_recovery_retry:
            the first DOWN leg fills at 77.69 s, nothing else does

Payoffs are settlement dollars (if UP, if DOWN) net of fees on this
scripted venue. None is a realized or expected result, and no number here
is a profit claim.
"""
import datetime as dt
import json
import os
import pathlib
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R
from src import l5_btc5m_simple_rules as SRM
from src import l5_btc5m_taker_open as TO
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_0140_recovery_retry as T
from tests import test_l5_btc5m_execution as TX
from tests.l5_btc5m_research_session import research_session  # noqa: F401
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401
from tests.test_l5_btc5m_winwin_live_fix2 import T0

SR = X.SIMPLE_RULES_ENV
ON = {SR: "ON"}
LIVE_0140 = (D("-.31"), D(".19"))       # the live window's settlement payoffs (if UP, if DOWN)

# VENUE TIME. The live venue's order row states when the order entered its book (`insertTime`); the
# scripted venue states no time. The resting rule reads only that time, so here every read of an order
# carries the scripted clock at its submit plus `ack_s`. "on": False = a venue that states no time.
STAMP = {"on": True, "ack_s": 0.0}


@pytest.fixture(autouse=True)
def venue_times(monkeypatch):
    born = {}
    submit, order = TX.Venue.submit, TX.Venue.order

    def stamped_submit(self, intent):
        got = submit(self, intent)
        clock = vars(self).get("clock")
        if clock is not None and isinstance(got, dict) and got.get("order_id"):
            born[(id(self), got["order_id"])] = clock() + STAMP["ack_s"]
        return got

    def stamped_order(self, oid):
        r = order(self, oid)
        at = born.get((id(self), oid))
        if STAMP["on"] and at is not None:
            r["insertTime"] = dt.datetime.fromtimestamp(at, dt.timezone.utc).isoformat()
        return r

    monkeypatch.setattr(TX.Venue, "submit", stamped_submit)
    monkeypatch.setattr(TX.Venue, "order", stamped_order)
    monkeypatch.setitem(STAMP, "on", True)
    monkeypatch.setitem(STAMP, "ack_s", 0.0)

# Window -> [(seconds, UP bid, UP ask)] as the lane's step trace recorded them.
QUOTES = {
    "0100": [
        (6.5, ".4", ".41"), (11.1, ".27", ".28"), (19.7, ".29", ".3"), (27.4, ".31", ".32"), (36.0, ".34",
        ".35"), (42.6, ".37", ".39"), (51.8, ".38", ".39"), (77.4, ".48", ".49"), (84.8, ".36", ".37"),
        (97.8, ".16", ".17"), (103.9, ".23", ".24"), (109.8, ".18", ".19"), (116.0, ".19", ".2"), (123.4,
        ".08", ".09"), (156.9, ".03", ".04"), (162.9, ".01", ".02"), (168.8, ".01", ".02"), (193.1, ".01",
        ".02")],
    "0105": [
        (5.6, ".49", ".5"), (14.8, ".69", ".7"), (24.8, ".7", ".71"), (33.2, ".73", ".74"), (40.3, ".75",
        ".77"), (48.5, ".78", ".79"), (55.7, ".96", ".97"), (86.9, ".98", ".99")],
    "0110": [
        (3.6, ".56", ".57"), (12.0, ".5", ".51"), (24.1, ".56", ".57"), (28.9, ".56", ".57"), (36.8,
        ".62", ".63"), (57.7, ".69", ".7"), (66.5, ".72", ".73"), (105.7, ".76", ".77"), (118.5, ".82",
        ".83"), (158.8, ".85", ".86"), (165.2, ".9", ".91")],
    "0115": [
        (5.5, ".52", ".53"), (18.1, ".5", ".53"), (31.9, ".55", ".56"), (42.1, ".73", ".74"), (50.1,
        ".62", ".63"), (103.8, ".66", ".67"), (108.1, ".75", ".76"), (112.7, ".77", ".78"), (136.7, ".75",
        ".76"), (143.4, ".78", ".79"), (148.2, ".65", ".66"), (152.0, ".65", ".66"), (160.9, ".59", ".6"),
        (164.4, ".61", ".62"), (184.9, ".73", ".75"), (197.6, ".73", ".74"), (205.3, ".8", ".82"), (208.5,
        ".85", ".87"), (217.6, ".66", ".67"), (220.2, ".71", ".72"), (237.3, ".52", ".53"), (243.1, ".54",
        ".56"), (249.3, ".53", ".54"), (255.5, ".67", ".68")],
    "0120": [
        (10.5, ".51", ".52"), (31.1, ".49", ".5"), (35.6, ".43", ".45"), (43.7, ".47", ".48"), (52.9,
        ".41", ".42"), (59.8, ".31", ".32"), (67.6, ".25", ".26"), (76.3, ".32", ".33"), (83.5, ".4",
        ".41"), (91.2, ".38", ".39"), (98.9, ".44", ".45"), (107.5, ".45", ".46"), (115.5, ".48", ".49"),
        (136.2, ".62", ".63"), (144.2, ".57", ".59"), (153.0, ".65", ".67"), (178.4, ".64", ".65"),
        (183.1, ".61", ".63"), (191.0, ".67", ".68"), (206.4, ".49", ".5"), (214.0, ".13", ".16"), (226.3,
        ".13", ".15"), (232.3, ".08", ".09"), (238.8, ".03", ".04"), (245.2, ".03", ".04"), (257.4, ".09",
        ".1")],
    "0130": [
        (5.2, ".36", ".37"), (20.2, ".41", ".42"), (26.5, ".37", ".38"), (34.2, ".29", ".3"), (48.2,
        ".26", ".27"), (54.8, ".26", ".27"), (68.5, ".32", ".33"), (89.3, ".33", ".34"), (95.5, ".41",
        ".42"), (101.4, ".4", ".41"), (107.3, ".44", ".46"), (113.2, ".37", ".38"), (119.3, ".5", ".51"),
        (125.3, ".55", ".56"), (137.3, ".63", ".66"), (144.1, ".76", ".77"), (152.1, ".71", ".72"),
        (159.4, ".73", ".74"), (167.1, ".71", ".72"), (174.3, ".87", ".88"), (182.0, ".91", ".92"),
        (189.2, ".89", ".9"), (195.4, ".96", ".97"), (199.6, ".97", ".98"), (207.6, ".98", ".99")],
    "0135": [
        (5.3, ".33", ".34"), (19.0, ".29", ".3"), (23.9, ".28", ".29"), (31.9, ".33", ".34"), (47.1, ".3",
        ".31"), (80.3, ".25", ".26"), (84.6, ".28", ".3"), (93.0, ".18", ".19"), (112.4, ".34", ".35"),
        (115.9, ".4", ".41"), (124.3, ".36", ".37"), (128.7, ".34", ".35"), (132.8, ".27", ".28"), (147.5,
        ".22", ".23"), (154.4, ".24", ".25"), (162.6, ".3", ".31"), (175.9, ".42", ".43"), (181.6, ".28",
        ".29"), (188.9, ".19", ".2"), (202.4, ".14", ".16"), (210.1, ".07", ".08"), (213.8, ".09", ".1")],
    "0140": [
        (12.1, ".43", ".44"), (34.8, ".36", ".37"), (43.1, ".45", ".46"), (51.8, ".51", ".53"), (60.4,
        ".42", ".44"), (73.6, ".37", ".38"), (77.7, ".48", ".49"), (84.7, ".51", ".52"), (92.7, ".47",
        ".48"), (104.5, ".52", ".53"), (110.8, ".51", ".52"), (116.9, ".53", ".54"), (129.3, ".52",
        ".53"), (142.7, ".34", ".35"), (146.0, ".32", ".33"), (161.5, ".45", ".46"), (169.1, ".4", ".41"),
        (196.1, ".65", ".66"), (215.7, ".56", ".57"), (218.1, ".6", ".61"), (230.5, ".65", ".66"), (237.8,
        ".91", ".92"), (246.3, ".98", ".99"), (249.7, ".98", ".99")],
    "0145": [
        (5.6, ".5", ".51"), (19.1, ".58", ".59"), (195.4, ".13", ".14"), (257.9, ".01", ".02")],
    "0150": [
        (5.5, ".6", ".61"), (11.6, ".57", ".58"), (173.8, ".84", ".85"), (204.6, ".81", ".82"), (210.7,
        ".84", ".85")],
    "0155": [
        (5.4, ".54", ".55"), (11.5, ".6", ".61"), (57.2, ".83", ".84"), (63.2, ".79", ".8"), (75.3, ".87",
        ".88"), (88.0, ".81", ".82"), (105.4, ".83", ".84"), (159.2, ".8", ".81"), (214.1, ".31", ".32"),
        (232.4, ".01", ".02")],
}


def rows_of(path):
    return [tuple(r) + ("1000", "1000", ".05")[len(r) - 3:] for r in path]


def replay(tmp_path, settings, path, *, extra=None, touch=True, script=None, reread=None,
           case=None, name="simple", grant=None):
    """One window of the production Session on `path` with the selector on.

    `touch`: the SCRIPTED fill rule. True: a resting bid fills when its side's
    ask is at or under its price at a step; "through": only when the ask is
    at least one tick under its price; False: only `script` fills.
    `script`: {step seconds: [(side, cumulative filled quantity)]} applied to
    the resting maker bid of that side when that step's book is read.
    `reread`: {step seconds: (bid, ask)} seen by that step's in-step re-reads.
    `case`: "cancel_unconfirmed" / "cancel_race" / "cancel_partial" (first
    maker cancel: never confirmed / the order fills in full / 0.20 of it
    fills, as the cancel arrives), "lost_ack" (third maker order), "restart"
    (new executor on the same ledger before the step at or after 100 s).
    A row of `path` may carry (bid size, ask size, stream age in seconds) after its quote.
    `grant`: seconds into the window from which the standing envelope grants
    the taker order of the opening recovery (None: from the start, as the
    profile has it; False: never)."""
    env = dict(T.live_settings(settings), **ON)
    env.update(extra or {})
    env = {k: v for k, v in env.items() if v is not None}
    rows = rows_of(path)
    state = {"in_step": False, "first_cancel": None, "acks": 0, "restarted": False}
    log, cancels = [], []

    def record(t):
        return next((r for r in reversed(rows) if r[0] <= t + 1e-5), rows[0])

    def quote(t):
        row = record(t)
        return tuple((reread or {}).get(row[0], row[1:3])) if state["in_step"] else row[1:3]

    def book(t):
        q = quote(t)
        return dict(bid=D(q[0]), ask=D(q[1]), age_s=.1)

    def prepare(s):
        v = s.venue
        depth0, cancel, run, step = v.ws_book.snapshot, v.cancel, s.session.trade, s.ex.step

        def now():
            return s.clock() - T0.timestamp()

        def depth(slug):
            row = record(now())
            return dict(depth0(slug), bid_shares=row[3], ask_shares=row[4], stream_age_s=row[5])

        def on_cancel(oid, market_slug=None):
            o = v.by_oid[oid]
            cancels.append((record(now())[0], list(v.by_oid).index(oid), o["side"], str(o["price"]),
                            bool(o["post_only"])))
            if o["post_only"] and state["first_cancel"] is None:
                state["first_cancel"] = oid
                if case == "cancel_unconfirmed":
                    v.lag[oid] = 10 ** 6
                if case == "cancel_race":
                    v.fill_on_cancel.add(oid)
                if case == "cancel_partial":
                    v.fill(oid, D(".20"))                      # scripted: lands as the cancel arrives
            return cancel(oid, market_slug)

        def snapshot(slug):
            row = record(now())
            bid, ask = D(row[1]), D(row[2])
            for oid, o in list(v.by_oid.items()):
                if not o["post_only"] or oid in v.full or oid in v.retired:
                    continue
                for side, cum in (script or {}).get(row[0], ()):
                    if o["side"] == side and D(v.cum[oid]) < D(cum):
                        v.fill(oid, D(cum))                    # scripted
                side_ask = ask if o["side"] == "UP" else 1 - bid
                through = SRM.TICK if touch == "through" else 0
                if touch and oid not in v.full and side_ask <= D(str(o["price"])) - through:
                    v.fill(oid)                                # scripted: the touch rule
            return book(now())

        def restart():
            new = X.Btc5mExecutor(v, s.ledger, now_fn=lambda: dt.datetime.fromtimestamp(
                s.clock(), dt.timezone.utc))
            wiring = {k: f for k, f in vars(s.ex).items() if callable(f)}
            vars(s.ex).clear()
            vars(s.ex).update(vars(new), **wiring)

        def one_step(**kw):
            if case == "restart" and not state["restarted"] and now() >= 100:
                state["restarted"] = True
                restart()
            before = sorted((r["side"], str(r["price"])) for r in s.ex._ledger["orders"].values()
                            if r.get("state") in X.OPEN and not r.get("cancel_requested")
                            and r.get("post_only") is True)
            state["in_step"] = True
            try:
                rep = step(**kw)
            finally:
                state["in_step"] = False
            open_rows = [r for r in s.ex._ledger["orders"].values() if r.get("state") in X.OPEN]
            ww = dict(rep.get("winwin") or {})
            log.append({
                "t": record(now())[0], "at": round(now(), 2), "book": record(now())[1:3], "before": before,
                "winwin": ww, "simple": ww.get(SRM.KEY),
                "recovery": ((rep.get("maker_hybrid") or {}).get("fallback") or {}).get("outcome"),
                "refused": [str(r.get("reason")) for r in rep.get("refused") or ()],
                "resting": sorted((r["side"], str(r["price"]), str(D(r["qty"]) - D(r["filled_qty"])),
                                   bool(r.get("cancel_requested")), r.get("post_only") is True)
                                  for r in open_rows)})
            return rep

        def trade():
            s.clock.t = T0.timestamp() + rows[0][0]

            def advance(sess, *args, **kw):
                nxt = next((r[0] for r in rows if r[0] > now() + 1e-5), 299.)
                s.clock.t = max(s.clock.t + .25, T0.timestamp() + nxt)

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(R, "stale_recompute_wait", advance)
                return run()

        v.ws_book.snapshot, v.cancel = depth, on_cancel
        if grant is not None:
            granted = s.ex._taker_open_granted
            s.ex._taker_open_granted = lambda at: grant is not False and now() >= grant and granted(at)
        s.session.book_fn, s.session.trade, s.ex.step = snapshot, trade, one_step

    def arrival(s, oid, o):
        if o["post_only"]:
            state["acks"] += 1
            if case == "lost_ack" and state["acks"] == 3:      # the first order after the opening pair
                raise TimeoutError("ack lost")
            return
        if touch:
            s.venue.fill(oid)                                  # scripted: the touch rule
            px = D(str(o["price"]))
            fee = TO.worst_fee(px, px, D(str(o["qty"])), D(".11"), True)
            real = s.venue.order

            def order(x):
                r = real(x)
                if x == oid:
                    r["commissionNotionalTotalCollected"] = {"value": str(fee)}
                return r
            s.venue.order = order

    def inspect(s, r):
        r["rows"] = [dict(row) for _, row in sorted(s.ex._ledger["orders"].items(),
                                                   key=lambda kv: str(kv[1].get("created_at")))]
        r["halted"] = s.ex.halted_reason
        r["events"] = [dict(e) for e in s.steps()]

    out = A.run_scenario(env, name, book, conservative=D(".7604"), venue=D("20.7"),
                         workdir=str(tmp_path), prepare=prepare, post_submit=arrival, inspect=inspect)
    out["log"], out["cancels"] = log, cancels
    return out


# ------------------------------------------------------------------------------ what every replay must show

LEGACY_KEYS = ("cheap_ladder", "profit_keep", "open_keep_partial", "patient_kept", "keep_valid_resting",
               "keep_valid_resting_error", "reprice_suppressed", "opening_queue", "prepair_coverage")
KINDS = {"OPEN_2S", "ACCUM_2S", "COMPLEMENT", "LADDER_RUNG"}
RULES = {"R1_OPEN", "R1_HOLD", "R2_COMPLETE", "R2_KEEP", "R3_RUNG", "R3_HOLD", "HOLD_OTHER_ORDER"}


def payoff(out):
    r = out["reconcile"]
    return D(r["payoff_if_up_usd"]), D(r["payoff_if_down_usd"])


def sent(out):
    return [(o["t"], o["side"], D(o["price"]), D(o["qty"]), "maker" if o["post_only"] else "taker")
            for o in out["orders"]]


def check(out, halted=None):
    """The invariants of every selector-on replay; returns the per-step policy traces."""
    assert not out.get("error") and out["preflight"] == "PASSED" and out["halted"] == halted
    assert out["reconcile"]["qty_match"]
    assert D(out["peak_reserved_gross_usd"]) <= 1 and D(out["peak_worst_case_loss_usd"]) <= D(".50")
    traces = []
    for st in out["log"]:
        ww, tr = st["winwin"], st["simple"]
        for side in ("UP", "DOWN"):                                # never two orders of ours on one side
            assert sum(1 for r in st["resting"] if r[0] == side) <= 1, (st["t"], st["resting"])
        assert not [k for k in LEGACY_KEYS if k in ww], (st["t"], sorted(ww))
        assert not str(ww.get("why") or "").startswith(("OPEN_KEEP_BID_BOOK_STALE", "RESERVE_BREACH"))
        assert not [r for r in st["refused"] if r.startswith(("PROFIT_KEEP", "PROFIT_GUARD"))]
        assert set(ww.get("placed_kinds") or ()) <= KINDS
        if tr is None:
            continue
        traces.append(tr)
        assert tr["on"] is True
        was = {r[0]: D(r[1]) for r in st["before"]}
        book = {"UP": D(st["book"][0]), "DOWN": 1 - D(st["book"][1])}
        for leg in tr["legs"]:
            assert leg["rule"] in RULES and leg["action"] in ("NEW", "KEPT", "REPLACEMENT")
            if leg["rule"].startswith("R2_"):                      # per lot, never above break-even
                top = SRM.COMPLETE_PAIR_MAX if leg["rule"] == "R2_COMPLETE" else SRM.OPEN_PAIR_MAX
                assert D(leg["price"]) + D(tr["u_min"]) <= top, (st["t"], leg, tr["u_min"])
            # THE PRICE RULE, on every step of every replay: an order that is not already resting at
            # that price is exactly one tick under the bid of its side on this step's book
            if leg["action"] == "KEPT":
                assert was.get(leg["side"]) == D(leg["price"]), (st["t"], leg, st["before"])
            else:
                assert D(leg["price"]) == book[leg["side"]] - SRM.TICK and leg["behind_ticks"] == 1, (st["t"], leg)
        # THE DISTANCE BOUND: a resting order further behind its bid than BEHIND_TICKS stays only for a
        # named reason; one confirmed resting for REST_S is never wanted again at its price
        for r in tr["resting"]:
            assert r["verdict"] in ("INSIDE", "OUTSIDE", "WITHIN_REST", "UNCONFIRMED", "BOOK_STALE",
                                    "CANCEL_IN_FLIGHT")
            if r["verdict"] in ("CANCEL_IN_FLIGHT", "BOOK_STALE"):
                assert r["verdict"] != "BOOK_STALE" or (r["behind_ticks"] is None and r["then"] == "KEPT")
                continue
            assert r["behind_ticks"] == int((book[r["side"]] - D(r["price"])) / SRM.TICK), (st["t"], r)
            assert (r["behind_ticks"] <= SRM.BEHIND_TICKS) == (r["verdict"] == "INSIDE")
            if r["verdict"] == "OUTSIDE":
                assert r["rested_s"] >= SRM.REST_S and r["then"] in ("REPLACED", "WITHDRAWN"), (st["t"], r)
            if r["verdict"] == "WITHIN_REST":
                assert r["rested_s"] < SRM.REST_S
            if r["verdict"] == "UNCONFIRMED":
                assert r["rested_s"] is None
        if len(tr["legs"]) == 2 and tr["legs"][0]["kind"] in ("OPEN_2S", "ACCUM_2S"):
            a, b = tr["legs"]
            assert D(a["price"]) + D(b["price"]) <= SRM.OPEN_PAIR_MAX and a["qty"] == b["qty"]
    # every maker order the venue was SENT: exactly one tick under the bid of its side on its step's book
    books = {st["t"]: st["book"] for st in out["log"]}
    for o in out["orders"]:
        if o["post_only"]:
            up_bid, up_ask = books[o["t"]]
            assert D(str(o["price"])) == (D(up_bid) if o["side"] == "UP" else 1 - D(up_ask)) - SRM.TICK, o
    nth = [c[1] for c in out["cancels"]]                           # the venue's count of our orders
    assert len(nth) == len(set(nth)) or any(r["state"] not in ("CANCELLED", "FILLED") for r in out["rows"]), (
        "an order was sent two cancels", out["cancels"])
    makers = [(r["side"], D(r["filled_qty"]), D(r["filled_qty"]) * D(r["price"])) for r in out["rows"]
              if r.get("post_only") is True and D(r["filled_qty"]) > 0]
    if all(o["post_only"] for o in out["orders"]):                 # maker-only window: every pair <= 1.00
        assert all(p["cost"] <= SRM.OPEN_PAIR_MAX for p in SRM.lots(makers)["pairs"])
    return traces


def rules(traces):
    got = {}
    for tr in traces:
        for leg in tr["legs"]:
            got[leg["rule"]] = got.get(leg["rule"], 0) + 1
    return got


# ------------------------------------------------------------------------------ 01:40Z

AS_LIVE = dict(touch=False, script={77.69: [("DOWN", ".50")]})    # 01:40Z: only the DOWN leg fills
#: the same window with the UP leg resting where the earlier lane had it (0.31): UP bid 0.32 at the opening
LEG_31 = [(73.59, ".32", ".38")] + [r[:3] for r in T.TRACE[1:]]
GONE = {"R2": "ABOVE_COMPLETION_CAP", "R3": "OPENING_RECOVERY_OPEN"}    # no bid rests, no rung beside the recovery


def leg_view(st):
    return [(x["side"], x["price"], x["qty"], x["rule"]) for x in st["simple"]["legs"]]


def resting_view(st):
    return [(x["side"], x["price"], x["behind_ticks"], x["verdict"], x["then"]) for x in st["simple"]["resting"]]


def cancel_view(out):
    return [(t, side, px, "maker" if post_only else "taker") for t, _nth, side, px, post_only in out["cancels"]]


@pytest.mark.parametrize("switches", [{}, {T.F: "ON"}, {T.Z: "ON"}, {T.F: "ON", T.Z: "ON"}])
def test_0140_as_live_fills(tmp_path, settings, switches):
    """SCRIPTED as-live, on the recovery's own harness: only the first DOWN leg fills (77.69 s); the taker
    order does not fill, as live. The live window settled (-0.31, +0.19) on DOWN 0.50 @ 0.62 alone; here
    the opening leg rests one tick lower (0.61), so the same scripted fill settles half a cent better.

    At the first step after the fill the UP leg (0.36) is 12 ticks under a 0.48 bid and 0.47 does not
    complete a 0.61 lot at 0.99: the POLICY withdraws it, and no UP bid rests while the UP bid is above
    0.39. The existing recovery still sees the stranded opening: it waits its own time, has nothing of
    ours to withdraw, and sends its one taker order under its own caps (it never reports the opening
    gone, and never waits on a cancel)."""
    out = T.exercise(tmp_path, settings, extra=dict(switches, **ON))
    takers, pay, fb = T.summary(out)                              # every existing recovery cap, unchanged
    orders = sent(out)
    assert sorted(orders[:2]) == [(73.59, "DOWN", D(".61"), D(".50"), "maker"),
                                  (73.59, "UP", D(".36"), D(".50"), "maker")]
    assert pay == (D("-.305"), D(".195")) == (T.ALONE[0] + D(".005"), T.ALONE[1] + D(".005"))
    assert LIVE_0140 == T.ALONE
    assert len(orders) == 6 and len(takers) == 1                  # 5 maker bids, 1 recovery order
    filled = [(r["side"], D(r["price"]), D(r["filled_qty"])) for r in out["rows"] if D(r["filled_qty"]) > 0]
    assert filled == [("DOWN", D(".61"), D(".50"))]               # kept to a fill: 1; every other: cancelled
    assert all(r["state"] == "CANCELLED" for r in out["rows"] if D(r["filled_qty"]) == 0)
    outcome = {t: str(fb[t].get("outcome")) for t in sorted(fb)}
    assert [outcome[t].split(":")[0] for t in sorted(outcome) if 77.69 <= t < 142.74] == (
        ["WAITING_MAKER"] * 4 + ["NO_CROSS"] * 5)
    assert not [o for t, o in outcome.items() if t > 73.59 and o.startswith(("NO_OPENING", "FLAT", "CANCEL_PENDING"))]
    assert outcome[142.74] == "NONE" and outcome[146.03] == "HANDED_OVER:RETRIES_EXHAUSTED"
    assert [o for o in orders if o[4] == "taker"] == [(142.74, "UP", D(".35"), D(".50"), "taker")]
    ups = [o for o in orders if o[1] == "UP" and o[4] == "maker"]
    assert ups == [(73.59, "UP", D(".36"), D(".50"), "maker"),    # nothing between the two: no deeper bid
                   (142.74, "UP", D(".33"), D(".50"), "maker")]   # one tick under a 0.34 bid
    assert all(D(".61") + o[2] <= SRM.COMPLETE_PAIR_MAX for o in ups)
    stamped = sorted((r["side"], str(r["price"]), r["state"]) for r in out["rows"] if r.get("open_pair"))
    assert stamped == [("DOWN", "0.61", "FILLED"), ("UP", "0.36", "CANCELLED")]   # what the recovery reads
    rungs = [o for o in orders if o[1] == "DOWN" and o[0] > 100]
    assert rungs == [(183.61, "DOWN", D(".43"), D(".22"), "maker"), (209.33, "DOWN", D(".39"), D(".24"), "maker")]
    assert all(D(".305") + o[2] * o[3] <= D(".40") and o[2] <= D(".61") - SRM.LADDER_STEP for o in rungs)
    handed = min(t for t, o in outcome.items() if o.startswith("HANDED_OVER:"))
    assert handed == 146.03 and all(o[0] > handed for o in rungs)  # no rung before the hand-over
    assert D(out["peak_worst_case_loss_usd"]) <= D(".40")


def test_0140_quotes_with_touch_fills(tmp_path, settings):
    """SCRIPTED touch rule on the same 01:40Z quotes: DOWN 0.61 at 77.69 s. The UP leg is withdrawn at
    that step (12 ticks behind), so when the recorded UP ask comes down to 0.35 (142.74 s) no bid of
    ours is there for it to reach. The existing recovery crosses instead, inside its caps, and the pair
    costs 0.96 and the taker fee. A quote that was touchable is not a fill the lane had."""
    out = replay(tmp_path, settings, T.TRACE, reread=T.MOVED)
    traces = check(out)
    assert sorted(sent(out)) == [
        (73.59, "DOWN", D(".61"), D(".50"), "maker"), (73.59, "UP", D(".36"), D(".50"), "maker"),
        (142.74, "UP", D(".35"), D(".50"), "taker")]
    by_t = {st["t"]: st for st in out["log"]}
    assert by_t[73.59]["winwin"]["placed_kinds"] == ["OPEN_2S", "OPEN_2S"]
    assert resting_view(by_t[77.69]) == [("UP", "0.36", 12, "OUTSIDE", "WITHDRAWN")]
    assert by_t[77.69]["simple"]["why"] == {"R2": "WITHDRAWN:ABOVE_COMPLETION_CAP", "R3": "OPENING_RECOVERY_OPEN"}
    assert cancel_view(out) == [(77.69, "UP", "0.36", "maker")]   # the one cancel of the window
    waiting = [st for st in out["log"] if 84.74 <= st["t"] <= 136.12]
    assert len(waiting) == 8                                      # UP bid 0.47 to 0.54: 0.39 or less never
    assert all(st["resting"] == [] and leg_view(st) == [] and st["simple"]["why"] == GONE for st in waiting)
    assert by_t[142.74]["recovery"] == "FILLED" and by_t[146.03]["recovery"] == "HANDED_OVER:OPENING_COMPLETE"
    rows = [(r["side"], D(r["price"]), D(r["filled_qty"]), r["state"], r.get("post_only") is True)
            for r in out["rows"]]
    assert sorted(rows) == [("DOWN", D(".61"), D(".50"), "FILLED", True), ("UP", D(".35"), D(".50"), "FILLED", False),
                            ("UP", D(".36"), D("0"), "CANCELLED", True)]
    assert payoff(out) == (D(".01"), D(".01"))                    # 0.50 x (1 - 0.96), less the taker fee
    assert "R3_RUNG" not in rules(traces) and "R2_COMPLETE" not in rules(traces)
    # after the pair the unchanged 0.5 retention keeps half of +0.01: no pair fits, nothing is sent
    later = [st for st in out["log"] if 142.74 <= st["t"] < 210]
    assert later and all(leg_view(st) == [] and st["simple"]["why"] == {"R1": "LIMIT:RETENTION"} for st in later)


def test_0140_the_second_leg_goes_at_the_bound_and_the_recovery_still_acts(tmp_path, settings):
    """The as-live script on this file's harness, step by step."""
    out = replay(tmp_path, settings, T.TRACE, reread=T.MOVED, **AS_LIVE)
    traces = check(out)
    assert payoff(out) == (D("-.305"), D(".195"))
    steps, orders = out["log"], sent(out)
    by_t = {st["t"]: st for st in steps}
    # 77.69 s: the DOWN leg has filled; UP 0.36 has rested 4.1 s and is 12 ticks behind
    assert resting_view(by_t[77.69]) == [("UP", "0.36", 12, "OUTSIDE", "WITHDRAWN")]
    assert by_t[77.69]["simple"]["resting"][0]["rested_s"] == 4.1
    assert len(by_t[77.69]["winwin"]["cancelled"]) == 1 and not by_t[77.69]["winwin"].get("placed_kinds")
    assert by_t[77.69]["recovery"] == "WAITING_MAKER"             # the recovery knows the opening
    first = next(r for r in out["rows"] if r["side"] == "UP" and D(r["price"]) == D(".36"))
    assert first["state"] == "CANCELLED" and D(first["filled_qty"]) == 0 and first["open_pair"]
    # until 136.12 s: nothing of ours rests, nothing is sent, the recovery keeps its own time
    waiting = [st for st in steps if 84.74 <= st["t"] < 142]
    assert len(waiting) == 8
    for st in waiting:
        assert st["resting"] == [] and leg_view(st) == [] and st["simple"]["why"] == GONE
        assert not st["winwin"].get("cancelled") and not st["winwin"].get("placed_kinds")
        assert st["recovery"].startswith(("WAITING_MAKER", "NO_CROSS:"))
    assert not [o for o in orders if 73.59 < o[0] < 142]
    # 142.74 s: the recovery's one taker order (nothing to withdraw first), then the policy's bid, one
    # tick under the 0.34 bid; the taker order does not fill in this script
    assert [o for o in orders if o[4] == "taker"] == [(142.74, "UP", D(".35"), D(".50"), "taker")]
    assert by_t[142.74]["recovery"] == "NONE" and by_t[146.03]["recovery"] == "HANDED_OVER:RETRIES_EXHAUSTED"
    assert leg_view(by_t[142.74]) == [("UP", "0.33", "0.50", "R2_COMPLETE")]
    assert (142.74, "UP", D(".33"), D(".50"), "maker") in orders
    # every cancel of the window, in order: each order once; the UP leg's by the policy, never again
    assert cancel_view(out) == [
        (77.69, "UP", "0.36", "maker"), (142.74, "UP", "0.35", "taker"), (161.53, "UP", "0.33", "maker"),
        (203.16, "DOWN", "0.43", "maker"), (215.66, "DOWN", "0.39", "maker")]
    # the bid falls through the 0.33 bid (146.03 s): it stays. 12 ticks above it (161.53 s): it goes
    assert resting_view(by_t[146.03]) == [("UP", "0.33", -1, "INSIDE", "KEPT")]
    assert resting_view(by_t[161.53]) == [("UP", "0.33", 12, "OUTSIDE", "WITHDRAWN")]
    assert leg_view(by_t[161.53]) == [("DOWN", "0.53", "0.17", "R3_RUNG")]      # wanted; a cancelling step sends nothing
    assert not by_t[161.53]["winwin"].get("placed_kinds")
    # rungs only after the hand-over, each one tick under the DOWN bid of its step
    assert [o for o in orders if o[1] == "DOWN" and o[0] > 100] == [
        (183.61, "DOWN", D(".43"), D(".22"), "maker"), (209.33, "DOWN", D(".39"), D(".24"), "maker")]
    assert [resting_view(by_t[t]) for t in (189.93, 196.14, 203.16)] == [
        [("DOWN", "0.43", -3, "INSIDE", "KEPT")], [("DOWN", "0.43", -9, "INSIDE", "KEPT")],
        [("DOWN", "0.43", 3, "OUTSIDE", "REPLACED")]]
    got = rules(traces)
    assert (got["R1_OPEN"], got["R2_COMPLETE"], got["R2_KEEP"], got["R3_RUNG"], got["R3_HOLD"]) == (2, 1, 1, 4, 2)


@pytest.mark.parametrize("ack_s,at,bid", [(0.0, 77.69, ".48"), (1.79, 84.74, ".51")])
@pytest.mark.parametrize("leg", [".36", ".31"])
def test_0140_shapes_036_and_031_against_the_bid(tmp_path, settings, leg, ack_s, at, bid):
    """The 01:40Z shape: DOWN 0.61 filled, the UP leg at 0.36 (this mode) or 0.31 (the earlier lane's
    price) against a bid of 0.48 and then 0.51. Confirmed at once it goes at 77.69 s (12 / 17 ticks
    under 0.48); confirmed 1.79 s after the send (the median the lane measured) it has rested 2.31 s
    there and goes at 84.74 s (15 / 20 ticks under 0.51). No UP bid is sent while bid - TICK is above
    0.38, and the existing recovery sends the same one order either way."""
    STAMP["ack_s"] = ack_s
    out = replay(tmp_path, settings, T.TRACE if leg == ".36" else LEG_31, reread=T.MOVED, **AS_LIVE)
    check(out)
    by_t = {st["t"]: st for st in out["log"]}
    ticks = int((D(bid) - D(leg)) / SRM.TICK)
    assert ticks == {(".36", ".48"): 12, (".31", ".48"): 17, (".36", ".51"): 15, (".31", ".51"): 20}[leg, bid]
    assert resting_view(by_t[at]) == [("UP", "0" + leg, ticks, "OUTSIDE", "WITHDRAWN")]
    assert by_t[at]["simple"]["why"]["R2"] == "WITHDRAWN:ABOVE_COMPLETION_CAP"
    if at > 77.69:
        assert resting_view(by_t[77.69]) == [("UP", "0" + leg, int((D(".48") - D(leg)) / SRM.TICK), "WITHIN_REST", "KEPT")]
        assert by_t[77.69]["simple"]["resting"][0]["rested_s"] == 2.31
    assert cancel_view(out)[0] == (at, "UP", "0" + leg, "maker")
    ups = [o for o in sent(out) if o[1] == "UP"]
    assert ups == [(73.59, "UP", D(leg), D(".50"), "maker"), (142.74, "UP", D(".35"), D(".50"), "taker"),
                   (142.74, "UP", D(".33"), D(".50"), "maker")]
    assert all(st["resting"] == [] and st["simple"]["why"] == GONE for st in out["log"] if at < st["t"] < 142)
    assert payoff(out) == (D("-.305"), D(".195"))


def test_without_the_taker_grant_no_rung_while_one_sided(tmp_path, settings):
    """The standing envelope does not grant the recovery's taker order. A refused recovery still counts
    as open (a grant can appear later in the window, and the recovery would then cross for the opening
    against whatever lots exist), so rule 3 waits. Same as-live script. Stated as it is: the UP leg is
    withdrawn at the bound, the recovery cannot act, and nothing bids for the UP side until its bid
    comes back to 0.39 or less (142.74 s)."""
    out = replay(tmp_path, settings, T.TRACE, reread=T.MOVED, grant=False, **AS_LIVE)
    check(out)
    steps, orders = out["log"], sent(out)
    assert {st["recovery"] for st in steps} == {"REFUSED:ENVELOPE_NO_TAKER_GRANT"}
    assert sorted(orders) == [(73.59, "DOWN", D(".61"), D(".50"), "maker"), (73.59, "UP", D(".36"), D(".50"), "maker"),
                              (142.74, "UP", D(".33"), D(".50"), "maker")]
    assert cancel_view(out) == [(77.69, "UP", "0.36", "maker"), (161.53, "UP", "0.33", "maker")]
    assert all(st["resting"] == [] for st in steps if 77.69 <= st["t"] < 142 or st["t"] >= 161.53)
    assert not any(x["rule"] == "R3_RUNG" for st in steps for x in st["simple"]["legs"])
    assert {st["simple"]["why"].get("R3") for st in steps[1:] if st["t"] < 210} == {"OPENING_RECOVERY_OPEN"}


# ------------------------------------------------------------------------------ the other campaign windows

#: settlement payoffs (if UP, if DOWN) of each selector-on replay under the SCRIPTED touch rule.
#: Not results: the live lane's own fills in these windows were different orders at different prices.
SCRIPTED = {
    "0100": (".0396", "-.0104"), "0105": ("-.2450", ".2550"), "0110": (".0150", ".0150"),
    "0115": ("-.1923", ".3777"), "0120": ("-.0035", "-.0035"), "0130": (".0100", ".0100"),
    "0135": (".0586", "-.0714"), "0140": (".0050", ".0050"), "0145": (".2000", ".2000"),
    "0150": (".2050", "-.2950"), "0155": ("-.2200", ".2800")}
#: windows whose opening is still one-sided at the end of the replay (no completion ever filled)
ONE_SIDED = {"0105", "0150", "0155"}


@pytest.mark.parametrize("window", sorted(QUOTES))
def test_campaign_window_quotes(tmp_path, settings, window):
    """Each 01:00Z campaign window's step quotes through the controller (SCRIPTED touch fills)."""
    out = replay(tmp_path, settings, QUOTES[window])
    traces = check(out)
    t0, bid, ask_ = QUOTES[window][0]
    first = sent(out)[:2]
    assert sorted(first) == sorted([(t0, "UP", D(bid) - D(".01"), D(".50"), "maker"),
                                    (t0, "DOWN", 1 - D(ask_) - D(".01"), D(".50"), "maker")])
    assert payoff(out) == tuple(map(D, SCRIPTED[window]))
    assert rules(traces)["R1_OPEN"] >= 2
    fills = [(r["side"], D(r["filled_qty"]), D(r["filled_qty"]) * D(r["price"])) for r in out["rows"]
             if D(r["filled_qty"]) > 0]
    assert ({s for s, _q, _c in fills} != {"UP", "DOWN"}) == (window in ONE_SIDED)
    # in every window the opening's second leg was outside the bound at the step that saw the first filled
    one_sided = next(st for st in out["log"] if st["simple"].get("heavy") is not None)
    assert [(r["verdict"], r["then"] in ("WITHDRAWN", "REPLACED")) for r in one_sided["simple"]["resting"]] == [
        ("OUTSIDE", True)]


def test_0135_never_bids_a_pair_above_break_even(tmp_path, settings):
    """Live 01:35Z completed a UP 0.20 lot with DOWN 0.92 (1.12) at 210.1 s. On the same quotes, with
    SCRIPTED touch fills, no completion BID is ever priced above 0.99 against its lot, at any step
    (`check`). The one order above break-even is the existing recovery's taker order for the opening
    (0.32 + 0.72 = 1.04), not a bid of the policy."""
    out = replay(tmp_path, settings, QUOTES["0135"])
    check(out)
    assert sorted(sent(out)) == [
        (5.3, "DOWN", D(".65"), D(".50"), "maker"), (5.3, "UP", D(".32"), D(".50"), "maker"),
        (31.9, "DOWN", D(".65"), D(".50"), "maker"),
        (84.6, "DOWN", D(".69"), D(".07"), "maker"), (84.6, "DOWN", D(".72"), D(".50"), "taker"),
        (84.6, "UP", D(".27"), D(".07"), "maker"), (112.4, "DOWN", D(".64"), D(".07"), "maker"),
        (115.9, "DOWN", D(".58"), D(".08"), "maker"), (115.9, "UP", D(".39"), D(".08"), "maker"),
        (128.7, "UP", D(".33"), D(".05"), "maker"), (175.9, "DOWN", D(".56"), D(".13"), "maker")]
    assert payoff(out) == (D(".0586"), D("-.0714"))
    by_t = {st["t"]: st for st in out["log"]}
    # the opening's DOWN leg: 5 ticks under its bid once UP had filled, and 0.69 is above 0.67: gone.
    # It is bid again, one tick under the bid, when that price is 0.67 or less (31.9 s), and goes again
    assert resting_view(by_t[19.0]) == [("DOWN", "0.65", 5, "OUTSIDE", "WITHDRAWN")]
    assert leg_view(by_t[23.9]) == [] and leg_view(by_t[31.9]) == [("DOWN", "0.65", "0.50", "R2_COMPLETE")]
    assert resting_view(by_t[47.1]) == [("DOWN", "0.65", 4, "OUTSIDE", "WITHDRAWN")]
    # a completion bid covers every lot its price completes at 0.99: 0.56 against the 0.39 and 0.33 lots
    assert leg_view(by_t[175.9]) == [("DOWN", "0.56", "0.13", "R2_COMPLETE")]
    makers = [(r["side"], D(r["filled_qty"]), D(r["filled_qty"]) * D(r["price"])) for r in out["rows"]
              if r.get("post_only") is True and D(r["filled_qty"]) > 0]
    held = SRM.lots(makers[1:])                                   # the maker fills after the opening leg
    assert [(p["qty"], p["cost"]) for p in held["pairs"]] == [(D(".07"), D(".91"))]
    assert sorted(held["open"]) == [(D(".05"), D(".33")), (D(".08"), D(".39"))]
    late = [st for st in out["log"] if st["t"] >= 210]            # DOWN bid 0.92 / 0.90: nothing is bid
    assert late and all(leg_view(st) == [] and st["simple"]["why"]["R2"] == "ABOVE_COMPLETION_CAP" for st in late)
    # the same quotes with the opening leg alone (SCRIPTED: nothing after it fills, the taker order included)
    alone = replay(tmp_path / "alone", settings, QUOTES["0135"], touch=False, script={19.0: [("UP", ".50")]},
                   name="alone")
    check(alone)
    completions = [(st["t"], D(leg["price"])) for st in alone["log"] for leg in st["simple"]["legs"]
                   if leg["rule"].startswith("R2")]
    assert {px for _, px in completions} == {D(".65"), D(".64"), D(".62"), D(".58"), D(".56")}   # <= 0.99 - 0.32
    assert not [t for t, _ in completions if t >= 210]            # the DOWN bid is 0.92 by then
    downs = [o for o in sent(alone) if o[1] == "DOWN" and o[4] == "maker"]
    assert len(downs) == 5 and all(o[2] <= D(".67") for o in downs)
    # rungs under the lot are bid (and replaced) once the recovery has handed over; none fills here
    assert [o for o in sent(alone) if o[1] == "UP" and o[0] > 90][0][:3] == (93.0, "UP", D(".17"))


def test_0115_cycles_and_stops_at_the_existing_limits(tmp_path, settings):
    """01:15Z quotes, SCRIPTED touch fills: a rung fills and is completed at 0.87; a second rung fills
    and its completion bid goes when the bid runs away from it. No further rung: the room the open
    lots' completions need is kept."""
    out = replay(tmp_path, settings, QUOTES["0115"])
    traces = check(out)
    fills = [(r["side"], D(r["price"]), D(r["filled_qty"])) for r in out["rows"] if D(r["filled_qty"]) > 0]
    assert fills == [("DOWN", D(".46"), D(".50")), ("DOWN", D(".23"), D(".50")), ("UP", D(".64"), D(".50")),
                     ("DOWN", D(".39"), D(".07"))]
    pairs = SRM.lots([(s, q, q * p) for s, p, q in fills])
    assert [p["cost"] for p in pairs["pairs"]] == [D(".87")]
    assert sorted(pairs["open"]) == [(D(".07"), D(".39")), (D(".50"), D(".46"))]
    by_t = {st["t"]: st for st in out["log"]}
    assert resting_view(by_t[31.9]) == [("UP", "0.51", 4, "OUTSIDE", "WITHDRAWN")]   # the opening's UP leg
    assert leg_view(by_t[136.7]) == [("DOWN", "0.23", "0.50", "R3_RUNG")]             # after the hand-over
    # the rung filled: the completion bid is one tick under the 0.65 bid, for the lot that price completes
    assert leg_view(by_t[148.2]) == [("UP", "0.64", "0.50", "R2_COMPLETE")]
    assert leg_view(by_t[160.9]) == [("DOWN", "0.39", "0.07", "R3_RUNG")]
    assert leg_view(by_t[164.4]) == [("UP", "0.60", "0.07", "R2_COMPLETE")]
    assert resting_view(by_t[184.9]) == [("UP", "0.60", 13, "OUTSIDE", "WITHDRAWN")]
    assert {st["simple"]["why"].get("R3") for st in out["log"] if 184 < st["t"] < 210} == {
        "LIMIT:EXPOSURE_CAP_AFTER_COMPLETION"}
    last = [o for o in sent(out) if o[0] > 230]                   # both open lots, one tick under the bid
    assert last == [(237.3, "UP", D(".51"), D(".57"), "maker"), (249.3, "UP", D(".52"), D(".57"), "maker")]
    assert payoff(out) == (D("-.1923"), D(".3777"))
    assert rules(traces)["R3_RUNG"] == 2


# ------------------------------------------------------------------------------ the distance bound

def cents(c, spread=1):
    return ("%.2f" % (c / 100), "%.2f" % ((c + spread) / 100))


def after_a_fill(side, *books):
    """the opening on 0.50 / 0.51 (UP 0.49, DOWN 0.48), `side` filled at 11 s (SCRIPTED), then `books`."""
    path = [(5.0,) + cents(50), (11.0,) + cents(50)] + [(17.0 + 6 * i,) + tuple(b) for i, b in enumerate(books)]
    return dict(path=path, touch=False, script={11.0: [(side, ".50")]})


@pytest.mark.parametrize("ticks", [12, 24])
@pytest.mark.parametrize("filled", ["DOWN", "UP"])
def test_a_12_and_a_24_tick_move_against_the_second_leg(tmp_path, settings, filled, ticks):
    """One leg of the opening has filled (SCRIPTED); the other rests one tick under its bid. Its bid
    runs 12 / 24 ticks away: it is cancelled, once, and nothing is sent in its place (bid - TICK does
    not complete the lot at 0.99). The same on either side."""
    move = ticks if filled == "DOWN" else -ticks                  # the UP-terms book that moves its bid up
    kw = after_a_fill(filled, *[cents(50 + move)] * 4)
    out = replay(tmp_path, settings, kw.pop("path"), **kw)
    check(out)
    leg = ("UP", "0.49") if filled == "DOWN" else ("DOWN", "0.48")
    by_t = {st["t"]: st for st in out["log"]}
    assert resting_view(by_t[11.0]) == [leg + (1, "INSIDE", "KEPT")]
    assert resting_view(by_t[17.0]) == [leg + (1 + ticks, "OUTSIDE", "WITHDRAWN")]
    assert by_t[17.0]["simple"]["why"]["R2"] == "WITHDRAWN:ABOVE_COMPLETION_CAP"
    assert cancel_view(out) == [(17.0,) + leg + ("maker",)] and len(out["orders"]) == 2
    assert all(st["resting"] == [] and leg_view(st) == [] for st in out["log"] if st["t"] > 17)
    assert all(str(st["recovery"]).startswith(("WAITING_MAKER", "NO_CROSS:")) for st in out["log"][1:])


@pytest.mark.parametrize("ticks", [12, 24])
@pytest.mark.parametrize("filled", ["DOWN", "UP"])
def test_a_12_and_a_24_tick_fall_of_its_own_bid_keeps_the_second_leg(tmp_path, settings, filled, ticks):
    """Its own side's bid falls 12 / 24 ticks away below it (the other side's bid stays): the leg keeps
    its price and its place, however long."""
    book = (cents(50 - ticks, ticks + 3) if filled == "DOWN" else cents(48, ticks + 3))
    kw = after_a_fill(filled, *[book] * 4)
    out = replay(tmp_path, settings, kw.pop("path"), **kw)
    check(out)
    leg = ("UP", "0.49") if filled == "DOWN" else ("DOWN", "0.48")
    for st in out["log"][2:]:
        assert resting_view(st) == [leg + (1 - ticks, "INSIDE", "KEPT")]
        assert st["resting"] == [leg + ("0.50", False, True)] and not st["winwin"].get("cancelled")
    assert out["log"][-1]["simple"]["resting"][0]["rested_s"] == 30.0
    assert len(out["orders"]) == 2 and [c[0] for c in out["cancels"]] == [35.0]   # the closing sweep only


@pytest.mark.parametrize("filled,book,new", [("DOWN", cents(52), ("UP", "0.51")), ("UP", cents(48), ("DOWN", "0.50"))])
def test_a_second_leg_two_ticks_further_behind_is_replaced_one_tick_under_the_bid(tmp_path, settings, filled, book, new):
    """Three ticks behind, and bid - TICK still completes the lot at 0.99: cancelled in one step, sent
    again one tick under the bid in the next (never both in one step), then kept."""
    kw = after_a_fill(filled, *[book] * 4)
    out = replay(tmp_path, settings, kw.pop("path"), **kw)
    check(out)
    old = ("UP", "0.49") if filled == "DOWN" else ("DOWN", "0.48")
    by_t = {st["t"]: st for st in out["log"]}
    assert resting_view(by_t[17.0]) == [old + (3, "OUTSIDE", "REPLACED")]
    assert leg_view(by_t[17.0]) == [new + ("0.50", "R2_COMPLETE")] and not by_t[17.0]["winwin"].get("placed_kinds")
    assert by_t[17.0]["resting"] == [] and by_t[23.0]["winwin"]["placed_kinds"] == ["COMPLEMENT"]
    assert [resting_view(by_t[t]) for t in (29.0, 35.0)] == [[new + (1, "INSIDE", "KEPT")]] * 2
    assert sent(out)[2:] == [(23.0, new[0], D(new[1]), D(".50"), "maker")]
    pair = D(".48") + D(new[1]) if filled == "DOWN" else D(".49") + D(new[1])
    assert pair == SRM.COMPLETE_PAIR_MAX


def test_an_unfilled_pair_keeps_the_sibling_inside_the_bound_when_the_sum_allows(tmp_path, settings):
    """Nothing fills (SCRIPTED). The UP bid moves two ticks up: the UP leg goes and is sent again one
    tick under its bid beside the DOWN leg, which keeps its price and its place (0.51 + 0.48)."""
    out = replay(tmp_path, settings, [(5.0,) + cents(50)] + [(t,) + cents(52) for t in (11.0, 17.0, 23.0)], touch=False)
    check(out)
    by_t = {st["t"]: st for st in out["log"]}
    assert resting_view(by_t[11.0]) == [("UP", "0.49", 3, "OUTSIDE", "REPLACED"), ("DOWN", "0.48", -1, "INSIDE", "KEPT")]
    assert by_t[11.0]["simple"]["pair"] == "SIBLING_KEPT" and len(by_t[11.0]["winwin"]["cancelled"]) == 1
    assert by_t[17.0]["winwin"]["placed_kinds"] == ["OPEN_2S"]     # the one leg, beside its sibling
    assert leg_view(by_t[23.0]) == [("UP", "0.51", "0.50", "R1_HOLD"), ("DOWN", "0.48", "0.50", "R1_HOLD")]
    assert sent(out)[2:] == [(17.0, "UP", D(".51"), D(".50"), "maker")]
    assert cancel_view(out)[0] == (11.0, "UP", "0.49", "maker") and payoff(out) == (0, 0)
    assert [st["recovery"] for st in out["log"]] == ["NO_OPENING", "FLAT", "FLAT", "FLAT"]


@pytest.mark.parametrize("to", [56, 44])
def test_an_unfilled_pair_is_withdrawn_whole_when_it_cannot_be_had_inside_the_bound(tmp_path, settings, to):
    """Nothing fills (SCRIPTED). The book moves six ticks: one leg is outside the bound, and its
    replacement beside the other leg at its resting price would be above 1.00. Both legs are
    withdrawn in one step; the next step opens again, one tick under each bid."""
    out = replay(tmp_path, settings, [(5.0,) + cents(50)] + [(t,) + cents(to) for t in (11.0, 17.0, 23.0)], touch=False)
    check(out)
    by_t = {st["t"]: st for st in out["log"]}
    assert by_t[11.0]["simple"]["pair"] == "WITHDRAWN" and by_t[11.0]["simple"]["why"] == {"R1": "NO_PAIR_WITHIN_BOUND"}
    assert sorted(x[2:] for x in resting_view(by_t[11.0])) == [(-5, "INSIDE", "WITHDRAWN"), (7, "OUTSIDE", "WITHDRAWN")]
    assert by_t[11.0]["resting"] == [] and len(by_t[11.0]["winwin"]["cancelled"]) == 2
    assert sorted(cancel_view(out)[:2]) == [(11.0, "DOWN", "0.48", "maker"), (11.0, "UP", "0.49", "maker")]
    up, down = D(to - 1) / 100, D(100 - to - 2) / 100
    assert sorted(sent(out)[2:]) == [(17.0, "DOWN", down, D(".50"), "maker"), (17.0, "UP", up, D(".50"), "maker")]
    assert by_t[17.0]["winwin"]["placed_kinds"] == ["OPEN_2S", "OPEN_2S"] and payoff(out) == (0, 0)


@pytest.mark.parametrize("rest_s,ack_s,at", [(2, 0.0, 77.69), (3, 0.0, 77.69), (4, 0.0, 77.69), (5, 0.0, 84.74),
                                             (2, 1.79, 77.69), (3, 1.79, 84.74), (5, 1.79, 84.74)])
def test_the_rest_time_runs_from_the_venues_confirmation(tmp_path, settings, monkeypatch, rest_s, ack_s, at):
    """01:40Z as-live script. The UP leg was sent at 73.59 s and the next step is 4.1 s later: with the
    venue's confirmation at the send it has rested 4.1 s there, with a confirmation 1.79 s after the
    send 2.31 s. It is looked at only once it has rested REST_S; until then it is kept and the trace
    says why. Nothing else in the window changes."""
    monkeypatch.setattr(SRM, "REST_S", rest_s)
    STAMP["ack_s"] = ack_s
    out = replay(tmp_path, settings, T.TRACE, reread=T.MOVED, **AS_LIVE)
    check(out)
    by_t = {st["t"]: st for st in out["log"]}
    rested = round(4.1 - ack_s, 2)
    assert by_t[77.69]["simple"]["resting"][0]["rested_s"] == rested
    assert resting_view(by_t[77.69]) == [("UP", "0.36", 12) + (("OUTSIDE", "WITHDRAWN") if at == 77.69
                                                                else ("WITHIN_REST", "KEPT"))]
    assert (rested >= rest_s) == (at == 77.69)
    assert cancel_view(out)[0] == (at, "UP", "0.36", "maker")
    assert sent(out)[2:4] == [(142.74, "UP", D(".35"), D(".50"), "taker"), (142.74, "UP", D(".33"), D(".50"), "maker")]
    assert payoff(out) == (D("-.305"), D(".195"))


def test_a_venue_that_states_no_time_still_gets_the_distance_rule(tmp_path, settings):
    """A venue whose order rows state no time (the scripted venue as it is): the rest falls back to
    the row's own creation time, which can only overstate it, so the working order is still examined.
    The UP leg, 12 ticks behind at the first step after the fill, is withdrawn there and not left
    resting until the recovery's own withdrawal."""
    STAMP["on"] = False
    out = replay(tmp_path, settings, T.TRACE, reread=T.MOVED, **AS_LIVE)
    check(out)
    first = next(st for st in out["log"] if st["t"] == 77.69)["simple"]["resting"][0]
    assert first["verdict"] == "OUTSIDE" and first["then"] != "KEPT" and first["rested_s"] is not None
    assert not any(r["verdict"] == "UNCONFIRMED" and r["behind_ticks"] > 1 and st["t"] > 77.69
                   for st in out["log"] for r in st["simple"]["resting"])
    assert cancel_view(out)[0][:3] == (77.69, "UP", "0.36")
    assert payoff(out) == (D("-.305"), D(".195"))


def test_a_stale_book_sends_nothing_and_cancels_nothing(tmp_path, settings):
    """A step whose book is 5 s old (the step's existing freshness test allows 2 s): flat, nothing is
    opened on it; with a second leg 13 ticks behind, the leg is NOT cancelled on it (the distance is
    unknown and the trace says so) and goes at the next fresh step."""
    old = ("1000", "1000", "5.0")
    flat = replay(tmp_path / "flat", settings, [(5.0,) + cents(50) + old, (11.0,) + cents(50), (17.0,) + cents(50)],
                  touch=False, name="flat")
    check(flat)
    assert flat["log"][0]["simple"]["why"] == {"R1": "BOOK_UNREADABLE"} and flat["log"][0]["resting"] == []
    assert sorted(o[0] for o in sent(flat)) == [11.0, 11.0]
    kw = after_a_fill("DOWN", cents(62) + old, cents(62) + ("1000", "1000", "1.9"), cents(62), cents(62))
    out = replay(tmp_path / "leg", settings, kw.pop("path"), **kw)
    by_t = {st["t"]: st for st in out["log"]}
    assert resting_view(by_t[17.0]) == [("UP", "0.49", None, "BOOK_STALE", "KEPT")]
    assert by_t[17.0]["resting"] == [("UP", "0.49", "0.50", False, True)] and not by_t[17.0]["winwin"].get("cancelled")
    assert resting_view(by_t[23.0]) == [("UP", "0.49", 13, "OUTSIDE", "WITHDRAWN")]
    assert cancel_view(out) == [(23.0, "UP", "0.49", "maker")] and len(out["orders"]) == 2
    check(out)


def test_the_recoverys_own_withdrawals_never_leave_two_orders_or_a_second_cancel(tmp_path, settings):
    """The existing recovery, unchanged, withdraws a resting completion bid before it will cross. In its
    first 30 s, when a cross would pay (its lock-in test), it withdraws the bid and then does not cross
    (its trigger is read again without that test). The policy sends the bid again the next step, one
    tick under the bid, and the recovery withdraws it again: one order at a time, each cancelled once,
    until the recovery's own wait is over and it sends its one order. SCRIPTED, and not a path a venue
    could show (the first bid here would have filled): it pins the order safety of the two together,
    not a result."""
    kw = after_a_fill("DOWN", *[cents(45)] * 6)
    out = replay(tmp_path, settings, kw.pop("path"), **kw)
    check(out)
    lapsed = [st["t"] for st in out["log"] if st["recovery"] == "HANDED_OVER_AFTER_CANCEL:TRIGGER_LAPSED"]
    assert lapsed == [17.0, 23.0, 29.0, 35.0]
    assert sent(out)[2:] == [(t, "UP", D(".44"), D(".50"), "maker") for t in lapsed] + [
        (41.0, "UP", D(".46"), D(".50"), "taker"), (41.0, "UP", D(".44"), D(".50"), "maker")]
    # (step, which of our orders in the order sent): the opening's UP leg is the first or the second
    assert [(c[0], max(c[1], 1)) for c in out["cancels"]] == [(17.0, 1), (23.0, 2), (29.0, 3), (35.0, 4), (41.0, 5),
                                                              (41.0, 6), (47.0, 7)]
    assert all(len(st["resting"]) <= 1 for st in out["log"][1:])


# ------------------------------------------------------------------------------ Campaign 8 controls

C8_ROOT = pathlib.Path(__file__).parent / "fixtures"
C8_QUOTES = json.loads((C8_ROOT / "l5_c8_public_quotes_20261214.json").read_text())
C8_ACTIONS = json.loads((C8_ROOT / "l5_c8_actions_20261214.json").read_text())


def test_c8_openings_are_opened_by_rule_one(monkeypatch):
    """First pricing observation of each Dec 14 window, fed to the pure rule from flat (limits of the
    reduced profile, opening 0.50). Comparison with the recorded opening is made after the decision."""
    from tests import test_l5_btc5m_simple_rules_pure as P
    for name in list(os.environ):
        if name.startswith("L5_"):
            monkeypatch.delenv(name)
    opened, refused = [], {}
    for window in sorted(C8_QUOTES):
        t, bid, ask_, *_ = C8_QUOTES[window][0]
        want, tr = P.ask(book=(bid, ask_), t=t)
        if not want:
            refused[window] = tr["why"]["R1"]
            continue
        opened.append(window)
        assert [(w["side"], w["price"], w["kind"]) for w in want] == [
            ("UP", D(bid) - D(".01"), "OPEN_2S"), ("DOWN", 1 - D(ask_) - D(".01"), "OPEN_2S")]
        recorded = {side: D(px) for _, side, px, _ in C8_ACTIONS[window]["placed"][:2]}
        # one tick under each bid is at or above the price the recorded opening rested at
        assert all(w["price"] >= recorded[w["side"]] for w in want), window
        assert sum(w["price"] for w in want) <= SRM.OPEN_PAIR_MAX
    profitable = {w for w, r in C8_ACTIONS.items() if D(r["final"]) > 0}
    assert len(C8_QUOTES) == 24 and len(profitable) == 22
    # Stated as it is: 20 of the 22 profitable openings are opened. Two are not, both by the unchanged
    # 0.40 unmatched limit on an all-or-nothing 0.50 opening: 06:00Z (UP 0.84 bid: 0.50 x 0.83 = 0.415;
    # the recorded opening rested lower, 0.79) and 07:00Z (DOWN 0.90; the recorded lane opened 0.25).
    assert refused == {"0600": "LIMIT:UNMATCHED", "0700": "LIMIT:UNMATCHED"}
    assert profitable - set(opened) == {"0600", "0700"} and len(profitable & set(opened)) == 20


@pytest.mark.parametrize("window", ["0525", "0545", "0610", "0620", "0710"])
def test_c8_quotes_through_the_controller(tmp_path, settings, window):
    """Dec 14 public quotes through the real controller with the selector on (SCRIPTED touch fills,
    today's reduced profile: not the Campaign 8 release, not its fills)."""
    rows = [tuple(r) for r in C8_QUOTES[window]]
    out = replay(tmp_path, settings, rows)
    check(out)
    t0, bid, ask_ = rows[0][:3]
    assert sorted(sent(out)[:2]) == sorted([(t0, "UP", D(bid) - D(".01"), D(".50"), "maker"),
                                            (t0, "DOWN", 1 - D(ask_) - D(".01"), D(".50"), "maker")])
    assert payoff(out) == tuple(map(D, {
        "0525": (".0532", ".0132"), "0545": (".005", ".005"), "0610": ("-.355", ".645"),
        "0620": (".005", ".005"), "0710": (".635", "-.365")}[window]))


# ------------------------------------------------------------------------------ partial fills and faults

#: the opening on 0.50 / 0.51, the book two ticks up at 29 s and at 0.45 / 0.46 from 41 s
PART = ([(t,) + cents(50) for t in (5.0, 11.0, 17.0, 23.0)] + [(t,) + cents(52) for t in (29.0, 35.0)]
        + [(t,) + cents(45) for t in (41.0, 47.0, 60.0)])


def test_partial_fills(tmp_path, settings):
    """SCRIPTED: DOWN 0.20 of the opening at 11 s, UP 0.10 at 17 s, nothing after. 0.10 is paired at
    0.97 and a DOWN lot of 0.10 is open. The opening's two remainders (UP 0.40, DOWN 0.30) are inside
    the bound but are not orders the rules hold: the UP one is larger than the lot it would complete
    and the DOWN one would add to the heavy side without its partner. Both are withdrawn and the
    completion is sent again for the lot's 0.10, one tick under the bid of its step, and follows the
    distance bound from there. The existing recovery sizes its own order to the same 0.10."""
    out = replay(tmp_path, settings, PART, touch=False, script={11.0: [("DOWN", ".20")], 17.0: [("UP", ".10")]})
    check(out)
    by_t = {st["t"]: st for st in out["log"]}
    assert [x[3:] for x in resting_view(by_t[11.0])] == [("INSIDE", "KEPT")] * 2
    assert sorted(resting_view(by_t[17.0])) == [("DOWN", "0.48", 1, "INSIDE", "WITHDRAWN"),
                                                ("UP", "0.49", 1, "INSIDE", "WITHDRAWN")]
    assert by_t[17.0]["simple"]["why"] == {"R3": "PAIR_REMAINDER_DROPPED", "R2": "RESTING_LARGER_THAN_LOTS"}
    assert leg_view(by_t[23.0]) == [("UP", "0.49", "0.10", "R2_COMPLETE")]
    assert resting_view(by_t[29.0]) == [("UP", "0.49", 3, "OUTSIDE", "REPLACED")]
    assert leg_view(by_t[35.0]) == [("UP", "0.51", "0.10", "R2_COMPLETE")]
    assert sent(out)[2:] == [(23.0, "UP", D(".49"), D(".10"), "maker"), (35.0, "UP", D(".51"), D(".10"), "maker"),
                             (41.0, "UP", D(".46"), D(".10"), "taker"), (41.0, "UP", D(".44"), D(".10"), "maker")]
    rows = sorted((r["side"], D(r["price"]), D(r["qty"]), D(r["filled_qty"])) for r in out["rows"]
                  if D(r["filled_qty"]) > 0)
    assert rows == [("DOWN", D(".48"), D(".50"), D(".20")), ("UP", D(".49"), D(".50"), D(".10"))]
    assert payoff(out) == (D("-.045"), D(".055"))


CASES = ["cancel_unconfirmed", "cancel_race", "cancel_partial", "lost_ack", "restart"]


@pytest.mark.parametrize("path", ["T", "0115"])
@pytest.mark.parametrize("case", CASES)
def test_faults_never_leave_two_orders_on_a_side(tmp_path, settings, case, path):
    """First maker cancel: never confirmed / the order fills in full as the cancel arrives / 0.20 of it
    fills as the cancel arrives. First order after the opening pair: acknowledgement lost. A new
    executor on the same ledger at 100 s. 01:40Z ("T") with the as-live script, 01:15Z with SCRIPTED
    touch fills. In both the first maker cancel is the POLICY's, of the opening's second leg, at the
    first step after the other leg filled (77.69 s / 31.9 s)."""
    quotes = T.TRACE if path == "T" else QUOTES[path]
    how = dict(AS_LIVE, reread=T.MOVED) if path == "T" else {}
    out = replay(tmp_path, settings, quotes, case=case, **how)
    first, leg = (77.69, ("UP", "0.36")) if path == "T" else (31.9, ("UP", "0.51"))
    assert cancel_view(out)[0] == (first,) + leg + ("maker",)
    if case == "lost_ack" and path == "0115":
        # the lost acknowledgement is the rung's (136.7 s): the executor's existing uncertain-order rule
        # halts the window, and nothing more is sent
        assert out["halted"].startswith("ORDER_UNCERTAIN:") and out["refusals"] == {"SUBMIT_UNCERTAIN": 1}
        assert [o[:3] for o in sent(out)[2:]] == [(136.7, "DOWN", D(".23"))] and len(out["cancels"]) == 1
        for st in out["log"]:
            assert all(sum(1 for r in st["resting"] if r[0] == side) <= 1 for side in ("UP", "DOWN"))
            assert st["t"] <= 136.7 or (st["simple"] is None and not st["winwin"].get("placed_kinds"))
        return
    assert out["halted"] is None
    check(out)
    if case == "cancel_unconfirmed":
        # nothing is proposed or sent while the cancel is unconfirmed, by the policy or by the recovery
        stuck = [r for r in out["rows"] if r["state"] not in ("CANCELLED", "FILLED")]
        assert len(stuck) == 1 and (stuck[0]["side"], str(stuck[0]["price"])) == leg and len(out["orders"]) == 2
        after = [st for st in out["log"] if st["t"] > first]
        assert after and {st["recovery"] for st in after} == {"CANCEL_PENDING"}
        assert all(st["simple"] is None and not st["winwin"].get("placed_kinds") for st in after)
        assert all(st["resting"] == [leg + ("0.50", True, True)] for st in after)
    if case == "cancel_race":
        # the leg filled in full while the policy was withdrawing it: the pair is complete at 0.97, and
        # the recovery reports the opening complete (it sends nothing)
        assert payoff(out) == (D(".015"), D(".015")) and all(o["post_only"] for o in out["orders"])
        assert len(out["orders"]) == 2 and len(out["cancels"]) == 1
        assert [st["recovery"] for st in out["log"] if st["t"] > first][0] == "HANDED_OVER:OPENING_COMPLETE"
        assert all(r["state"] == "FILLED" and D(r["filled_qty"]) == D(".50") for r in out["rows"])
    if case == "cancel_partial":
        # 0.20 of the leg filled as the cancel arrived: the row is cancelled with 0.20 filled, once, and
        # every later order for that side is for the 0.30 that is left or less (no second 0.50)
        row = next(r for r in out["rows"] if (r["side"], str(r["price"])) == leg and r.get("open_pair"))
        assert row["state"] == "CANCELLED" and D(row["filled_qty"]) == D(".20")
        assert [c for c in cancel_view(out) if c[1:3] == leg and c[0] == first] == [(first,) + leg + ("maker",)]
        if path == "T":
            assert sent(out)[2:] == [(142.74, "UP", D(".35"), D(".30"), "taker"), (142.74, "UP", D(".33"), D(".30"), "maker")]
            assert payoff(out) == (D("-.177"), D(".123"))         # DOWN 0.50 @ 0.61 and UP 0.20 @ 0.36
        else:
            assert payoff(out) == (D("-.1489"), D(".2211"))
            ups = [o for o in sent(out)[2:] if o[1] == "UP"]
            assert ups and all(o[3] <= D(".37") for o in ups)      # never more than the lots left open
    if case == "restart":
        clean = replay(tmp_path / "clean", settings, quotes, name="clean", **how)
        assert sorted(sent(out)) == sorted(sent(clean)) and payoff(out) == payoff(clean)   # no memory needed
        assert cancel_view(out) == cancel_view(clean)
    if case == "lost_ack":
        # 01:40Z: the lost acknowledgement is the completion bid's (142.74 s); the order is found on the
        # venue by its own id, kept, and withdrawn like any other when it leaves the bound
        assert out["refusals"] == {"SUBMIT_UNCERTAIN": 1}
        assert sorted(sent(out)) == sorted(sent(replay(tmp_path / "clean", settings, quotes, name="clean", **how)))


# ------------------------------------------------------------------------------ the legacy deciders

def test_legacy_deciders_act_only_with_the_selector_off(tmp_path, settings):
    on = replay(tmp_path / "on", settings, QUOTES["0115"], name="on")
    check(on)                                                     # none of LEGACY_KEYS in any step
    off = replay(tmp_path / "off", settings, QUOTES["0115"], extra={SR: "OFF"}, name="off")
    seen = {k for st in off["log"] for k in st["winwin"]}
    assert {"cheap_ladder", "profit_keep"} <= seen                # the same package runs them today
    assert all(st["simple"] is None for st in off["log"])
    assert all(st["simple"] is not None and st["simple"]["on"] is True for st in on["log"])
    step = next(e for e in on["events"] if (e.get("winwin_dyn") or {}).get(SRM.KEY))
    assert step["winwin_dyn"][SRM.KEY]["legs"][0]["rule"] == "R1_OPEN"      # the STEP line carries it
    assert not any(SRM.KEY in (e.get("winwin_dyn") or {}) for e in off["events"])


# ------------------------------------------------------------------------------ selector off

@pytest.mark.parametrize("value", ["", "OFF", "on", "On", "1", "YES", "TRUE", " ON", "ON ", "ON\n", "0"])
def test_anything_but_the_exact_value_is_todays_behaviour(tmp_path, settings, value):
    base = T.exercise(tmp_path / "base", settings)
    same = T.exercise(tmp_path / "same", settings, extra={SR: value})
    assert T.digest(same) == T.digest(base)
    assert T.summary(base)[1] == T.ALONE
    assert T.digest(T.exercise(tmp_path / "on", settings, extra=ON)) != T.digest(base)


def test_selector_off_step_reports_are_identical(tmp_path, settings):
    absent = replay(tmp_path / "a", settings, QUOTES["0115"], extra={SR: None}, name="a")
    off = replay(tmp_path / "b", settings, QUOTES["0115"], extra={SR: "OFF"}, name="b")
    assert sorted(sent(absent)) == sorted(sent(off)) and payoff(absent) == payoff(off)
    assert json.dumps(absent["log"], sort_keys=True, default=str) == json.dumps(off["log"], sort_keys=True,
                                                                               default=str)


# ------------------------------------------------------------------------------ one placement owner

@pytest.mark.parametrize("extra,why", [
    ({"L5_BTC5M_MAKER_HYBRID": "YES"}, "MAKER_HYBRID_ON"),
    ({"L5_BTC5M_BASE2": "ON"}, "BASE2_ON"),
    ({"L5_BTC5M_C6_INTEGRATED": ""}, "NO_RETENTION_CONFIG"),
    ({"L5_BTC5M_WINWIN_SEED_PARAMS": '{"phased": 2}'}, "TWO_SIDED_SEED_OFF"),
    ({"L5_BTC5M_WINWIN_SEED": "OFF"}, None)])
def test_fails_closed_beside_another_proposer_or_without_retention(tmp_path, settings, extra, why):
    out = replay(tmp_path, settings, T.TRACE, extra=extra)
    assert not out.get("error") and out["preflight"] == "PASSED"
    assert out["orders"] == [] and out["rows"] == [] and payoff(out) == (0, 0)
    whys = {st["winwin"].get("why") for st in out["log"]}
    assert whys == ({"STATE:%s:%s" % (X.SIMPLE_RULES_INVALID, why)} if why else {None})
    assert all(st["simple"] is None for st in out["log"])


# ------------------------------------------------------------------------------ independent review 8042368962

NO_RECOVERY = {X.WW_OPEN_TAKER_ENV: None}


def mirror(path):
    """the same path with UP and DOWN exchanged."""
    return [(r[0], str(1 - D(r[2])), str(1 - D(r[1]))) for r in path]


def one_tick_at_send(out, path, reread=None):
    """every maker order that reached the scripted venue was priced exactly one tick under the bid of
    its own side as the re-read of its step gave it; returns how many."""
    books = {float(r[0]): tuple((reread or {}).get(r[0], r[1:3])) for r in path}
    n = 0
    for t, side, price, _q, how in sent(out):
        if how == "maker":
            bid, ask_ = map(D, books[t])
            assert price == (bid if side == "UP" else 1 - ask_) - D(".01"), (t, side, price, books[t])
            n += 1
    return n


REVIEW_1 = [(5, ".37", ".38"), (15, ".46", ".49"), (25, ".46", ".47")]


@pytest.mark.parametrize("tol", ["1,2", "0,0", None])
def test_review_case_1_as_written(tmp_path, settings, tol):
    """Review finding 1, the case as written (against the build before the strict rule it sent DOWN
    0.19 at 0.50 at 15 s, three ticks under the re-read bid 0.53). Now the 15 s step withdraws the
    opening's UP leg and so sends nothing; the rung goes at 25 s, 0.52 under a 0.53 bid. The same with
    the tolerance of the last package ("1,2"), with "0,0" and with none."""
    out = replay(tmp_path, settings, REVIEW_1, touch=False, script={15: [("DOWN", ".5")]},
                 reread={15: (".46", ".47")}, extra=dict(NO_RECOVERY, **{X.PRESEND_TOL_ENV: tol}))
    check(out)
    assert sent(out)[2:] == [(25.0, "DOWN", D(".52"), D(".18"), "maker")]
    assert one_tick_at_send(out, REVIEW_1, {15: (".46", ".47")}) == 3 and out["refusals"] == {}


@pytest.mark.parametrize("side", ["DOWN", "UP"])
@pytest.mark.parametrize("tol", ["1,2", None])
@pytest.mark.parametrize("ask_now,why", [(".47", "rose two ticks"), (".48", "rose one"), (".50", "fell one"),
                                         (".51", "fell two")])
def test_review_a_bid_that_moved_before_the_send_aborts_the_send(tmp_path, settings, side, tol, ask_now, why):
    """Review finding 1, on the step where it does happen: one step later the rung (0.19 at 0.50, one
    tick under a 0.51 bid) is claimed and reserved, and the re-read made before its POST shows the bid
    at 0.53 / 0.52 / 0.50 / 0.49. With the last package's tolerance the signed build sent it for the
    first two (three and two ticks back). Now none is sent, whatever the tolerance: the row is closed
    unsent, the claimed order is not re-priced, and the next step prices one tick under the new bid.
    Both sides."""
    path = [(5, ".37", ".38"), (15, ".46", ".49"), (25, ".46", ".49"), (35, ".46", ask_now), (45, ".46", ask_now)]
    moved = {25: (".46", ask_now)}
    if side == "UP":
        path, moved = mirror(path), {25: mirror([(25, ".46", ask_now)])[0][1:]}
    out = replay(tmp_path, settings, path, touch=False, script={15: [(side, ".5")]}, reread=moved,
                 extra=dict(NO_RECOVERY, **{X.PRESEND_TOL_ENV: tol}))
    check(out)
    unsent = [r for r in out["rows"] if r.get("presend_abort")]
    assert [(r["side"], str(r["price"]), r["state"], D(r["filled_qty"]), r["presend_abort"]["why"],
             r["presend_abort"]["bound"]) for r in unsent] == [
        (side, "0.50", "CANCELLED", 0, "PRESEND_TOUCH_MOVED", X.SIMPLE_RULES_SEND_BOUND)]
    assert out["refusals"] == {"PRESEND_BOOK_STALE": 1}
    assert not [o for o in sent(out) if o[0] == 25.0]              # nothing reached the venue in that step
    assert sent(out)[2][:3] == (35.0, side, D("1") - D(ask_now) - D(".01"))
    assert one_tick_at_send(out, path, moved) == 3
    assert [c for c in cancel_view(out) if c[0] == 25] == []       # nothing to cancel: it was never sent


def test_review_the_reprice_guard_cannot_keep_an_order_two_ticks_behind(tmp_path, settings):
    """Review finding 1: L5_BTC5M_REPRICE_MIN_TICKS=2 keeps a resting order instead of a one-tick raise
    (UP 0.36 under a 0.38 bid would stay, two ticks behind, for as long as the bid stood). With the
    selector on the guard is not consulted: the order is cancelled and replaced at 0.37."""
    from src import l5_btc5m_c6_timing as LAT
    path = [(5, ".37", ".38"), (15, ".38", ".39"), (25, ".38", ".39"), (35, ".38", ".39")]
    out = replay(tmp_path, settings, path, touch=False, extra=dict(NO_RECOVERY, **{LAT.REPRICE_MIN_TICKS_ENV: "2"}))
    check(out)
    assert LAT.reprice_min_ticks() == 0                            # (the replay's environment is gone)
    assert cancel_view(out)[0] == (15, "UP", "0.36", "maker")
    assert sent(out)[2:] == [(25.0, "UP", D(".37"), D(".50"), "maker")]
    assert all("reprice_suppressed" not in st["winwin"] for st in out["log"])
    assert one_tick_at_send(out, path) == 3


def test_review_without_the_presend_reread_nothing_is_proposed_or_claimed(tmp_path, settings):
    """Review finding 1, fail closed: with the pre-send re-read switched off there is no fresh bid at
    the send, so the selector names a fault and nothing is proposed, claimed or sent."""
    out = replay(tmp_path, settings, REVIEW_1, touch=False, extra={X.PRESEND_REFRESH_ENV: None})
    assert out["orders"] == [] and out["rows"] == [] and out["cancels"] == []
    assert {st["winwin"].get("why") for st in out["log"]} == {"STATE:SIMPLE_RULES_INVALID:NO_PRESEND_REREAD"}


RACE_PATH = [(5, ".37", ".38"), (7, ".48", ".49"), (17, ".48", ".49"), (27, ".49", ".50"), (37, ".49", ".50")]


@pytest.mark.parametrize("case", ["cancel_race", "cancel_partial", "cancel_unconfirmed"])
def test_review_cancel_race_through_the_executor(tmp_path, settings, case):
    """Review finding 2 through the executor, stated as it is. The rung (DOWN 0.19 at 0.50) is sent at
    7 s, inside the rest window of the opening's UP leg (0.36, twelve ticks behind, confirmed 2 s
    before), and fills at 17 s; the UP leg's cancel is sent in that step.

    cancel_unconfirmed: while the cancel is not confirmed nothing is priced or sent
    (`CANCEL_IN_FLIGHT`), on either side.
    cancel_race / cancel_partial: the leg filled in full / 0.20 of it as the cancel arrived, and the
    cancel is confirmed. The ledger books that fill at the leg's own row (creation order), so it
    pairs with the opening's DOWN leg: 0.19 DOWN is left open at 0.50 (cap 0.49), not at 0.61, and UP
    is bid at 0.47 and 0.48, one tick under its bid. The same rows read again give the same lots."""
    out = replay(tmp_path, settings, RACE_PATH, touch=False, extra=NO_RECOVERY, case=case,
                 script={7: [("DOWN", ".50")], 17: [("DOWN", ".19")]})
    assert sent(out)[2] == (7.0, "DOWN", D(".50"), D(".19"), "maker")
    if case == "cancel_unconfirmed":
        assert out["halted"] is None and len(out["orders"]) == 3
        for st in out["log"][3:]:
            assert st["simple"]["why"] == {"R2": "CANCEL_IN_FLIGHT", "R3": "CANCEL_IN_FLIGHT"}
            assert st["simple"]["legs"] == [] and not st["winwin"].get("placed_kinds")
            assert [(r["verdict"], r["then"]) for r in st["simple"]["resting"]] == [("CANCEL_IN_FLIGHT",) * 2]
        return
    check(out)
    assert sent(out)[3:] == [(17.0, "UP", D(".47"), D(".19"), "maker"), (37.0, "UP", D(".48"), D(".19"), "maker")]
    assert one_tick_at_send(out, RACE_PATH) == 5
    for st in out["log"][2:]:
        assert st["simple"]["lots"][-1] == ["0.19", "0.50"] and st["simple"]["completion_cap"] == "0.49"
    assert [st["simple"]["lots"] for st in out["log"][2:3]] == (
        [[["0.19", "0.50"]]] if case == "cancel_race" else [[["0.30", "0.61"], ["0.19", "0.50"]]])
    rows = [(r["side"], D(r["filled_qty"]), D(r["filled_qty"]) * D(r["price"])) for r in out["rows"]
            if D(r["filled_qty"]) > 0]
    assert [r[0] for r in rows] == ["UP", "DOWN", "DOWN"]           # creation order: the UP leg first
    held = SRM.lots(rows)
    assert held == SRM.lots(list(rows)) and held["open"][-1] == (D("0.19"), D("0.5"))
    assert SRM.lots(rows[1:] + rows[:1])["open"][0][1] == D("0.61")   # (in the order they happened: not the ledger's)
    assert payoff(out) == ((D("-.08"), D(".11")) if case == "cancel_race" else (D("-.272"), D(".218")))


def test_review_case_2_as_written(tmp_path, settings):
    """Review finding 2, the case as written: the 15 s step withdraws the opening's UP leg and sends
    no rung, the leg fills as its cancel arrives, and the window is balanced at 0.97."""
    path = [(5, ".37", ".38"), (15, ".48", ".49"), (25, ".48", ".49"), (35, ".49", ".50")]
    out = replay(tmp_path, settings, path, touch=False, extra=NO_RECOVERY, case="cancel_race",
                 script={15: [("DOWN", ".50")], 25: [("DOWN", ".19")]})
    check(out)
    assert len(out["orders"]) == 2 and payoff(out) == (D(".015"), D(".015"))
    assert all(st["simple"]["lots"] == [] for st in out["log"][1:])


@pytest.mark.parametrize("tol", ["1,2", None])
def test_review_an_opening_pair_whose_bids_moved_is_not_sent_one_legged_or_off_the_rule(tmp_path, settings, tol):
    """Review finding 1, the reserved pair. The opening (UP 0.36, DOWN 0.61) is claimed and reserved on
    0.37 / 0.38; the re-read before the POSTs shows 0.39 / 0.40 (UP bid two ticks up, inside the last
    package's tolerance; DOWN bid one tick down). Neither leg goes out at its claimed price, no leg is
    sent alone, and what is sent is one tick under the bid it was re-read against. Here the existing
    pre-claim check (no tolerance with the selector on) sees the move BEFORE any claim, and the
    profile's existing same-step re-decide proposes the pair afresh on the re-read book: UP 0.38 and
    DOWN 0.59 go out together in the same step, on new claims. No claimed order is re-priced."""
    path = [(5, ".37", ".38"), (15, ".39", ".40"), (25, ".39", ".40")]
    moved = {5: (".39", ".40")}
    out = replay(tmp_path, settings, path, touch=False, reread=moved,
                 extra=dict(NO_RECOVERY, **{X.PRESEND_TOL_ENV: tol}))
    # (`check` compares a step's orders with the step's own book; here they follow the re-read)
    assert not out.get("error") and out["halted"] is None and out["reconcile"]["qty_match"]
    assert not [o for o in sent(out) if o[2] in (D(".36"), D(".61"))]
    assert sorted(o[1:4] for o in sent(out)) == [("DOWN", D(".59"), D(".50")), ("UP", D(".38"), D(".50"))]
    assert len({o[0] for o in sent(out)}) == 1                     # both legs in one step
    assert one_tick_at_send(out, path, moved) == 2
    assert not [r for r in out["rows"] if r.get("presend_abort")] and len(out["rows"]) == 2
    redo = out["log"][0]["winwin"]["open_redecide"]
    assert redo["why"] is None and redo["taken"] is True and redo["redecide_book"] == {"bid": "0.39", "ask": "0.40"}
    assert out["refusals"] == {}
