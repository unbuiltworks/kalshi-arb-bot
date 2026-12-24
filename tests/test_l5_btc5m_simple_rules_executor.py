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
from tests.l5_btc5m_research_session import research_session  # noqa: F401
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401
from tests.test_l5_btc5m_winwin_live_fix2 import T0

SR = X.SIMPLE_RULES_ENV
ON = {SR: "ON"}
LIVE_0140 = (D("-.31"), D(".19"))       # the live window's settlement payoffs (if UP, if DOWN)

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

    `script`: {step seconds: [(side, cumulative filled quantity)]} applied to
    the resting maker bid of that side when that step's book is read.
    `reread`: {step seconds: (bid, ask)} seen by that step's in-step re-reads.
    `case`: "cancel_unconfirmed" / "cancel_race" (first maker cancel),
    "lost_ack" (first completion bid), "restart" (new executor on the same
    ledger before the step at or after 100 s).
    `grant`: seconds into the window from which the standing envelope grants
    the taker order of the opening recovery (None: from the start, as the
    profile has it; False: never)."""
    env = dict(T.live_settings(settings), **ON)
    env.update(extra or {})
    env = {k: v for k, v in env.items() if v is not None}
    rows = rows_of(path)
    state = {"in_step": False, "first_cancel": None, "acks": 0, "restarted": False}
    log = []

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
            if v.by_oid[oid]["post_only"] and state["first_cancel"] is None:
                state["first_cancel"] = oid
                if case == "cancel_unconfirmed":
                    v.lag[oid] = 10 ** 6
                if case == "cancel_race":
                    v.fill_on_cancel.add(oid)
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
                if touch and oid not in v.full and side_ask <= D(str(o["price"])):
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
            state["in_step"] = True
            try:
                rep = step(**kw)
            finally:
                state["in_step"] = False
            open_rows = [r for r in s.ex._ledger["orders"].values() if r.get("state") in X.OPEN]
            ww = dict(rep.get("winwin") or {})
            log.append({
                "t": record(now())[0], "winwin": ww, "simple": ww.get(SRM.KEY),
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
    out["log"] = log
    return out


# ------------------------------------------------------------------------------ what every replay must show

LEGACY_KEYS = ("cheap_ladder", "profit_keep", "open_keep_partial", "patient_kept", "keep_valid_resting",
               "keep_valid_resting_error", "reprice_suppressed", "opening_queue", "prepair_coverage")
KINDS = {"OPEN_2S", "ACCUM_2S", "COMPLEMENT", "LADDER_RUNG"}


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
        for leg in tr["legs"]:
            assert leg["rule"] in ("R1_OPEN", "R1_HOLD", "R2_COMPLETE", "R2_KEEP", "R3_RUNG", "R3_HOLD",
                                   "HOLD_OTHER_ORDER")
            if leg["rule"] in ("R2_COMPLETE", "R2_KEEP"):          # per lot, never above break-even
                top = SRM.COMPLETE_PAIR_MAX if leg["rule"] == "R2_COMPLETE" else SRM.OPEN_PAIR_MAX
                assert D(leg["price"]) + D(tr["u_min"]) <= top, (st["t"], leg, tr["u_min"])
        if tr["legs"] and tr["legs"][0]["rule"] == "R1_OPEN":
            a, b = tr["legs"]
            assert D(a["price"]) + D(b["price"]) <= SRM.OPEN_PAIR_MAX and a["qty"] == b["qty"]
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
KEPT_UP = ("UP", "0.36", "0.50", False, True)                     # resting, no cancel asked, post-only


def leg_view(st):
    return [(x["side"], x["price"], x["qty"], x["rule"]) for x in st["simple"]["legs"]]


@pytest.mark.parametrize("switches", [{}, {T.F: "ON"}, {T.Z: "ON"}, {T.F: "ON", T.Z: "ON"}])
def test_0140_as_live_fills(tmp_path, settings, switches):
    """SCRIPTED as-live: only the first DOWN leg fills (77.69 s); the taker order does not fill, as live.
    The live window settled (-0.31, +0.19) on DOWN 0.50 @ 0.62 alone; here the opening leg rests one
    tick lower (0.61), so the same scripted fill settles half a cent better each way. The UP leg stays
    where it was sent (0.36): the only thing that withdraws it is the existing recovery, for its one
    taker order. After that the policy bids the completion again at 0.99 less the lot (0.38)."""
    out = T.exercise(tmp_path, settings, extra=dict(switches, **ON))
    takers, pay, fb = T.summary(out)                              # every existing recovery cap, unchanged
    orders = sent(out)
    assert sorted(orders[:2]) == [(73.59, "DOWN", D(".61"), D(".50"), "maker"),
                                  (73.59, "UP", D(".36"), D(".50"), "maker")]
    assert pay == (D("-.305"), D(".195")) == (T.ALONE[0] + D(".005"), T.ALONE[1] + D(".005"))
    assert LIVE_0140 == T.ALONE
    assert len(orders) == 7 and len(takers) == 1                  # 6 maker bids, 1 recovery order
    filled = [(r["side"], D(r["price"]), D(r["filled_qty"])) for r in out["rows"] if D(r["filled_qty"]) > 0]
    assert filled == [("DOWN", D(".61"), D(".50"))]               # kept to a fill: 1; every other: cancelled
    assert all(r["state"] == "CANCELLED" for r in out["rows"] if D(r["filled_qty"]) == 0)
    fresh = T.F in switches
    withdrawn = min(t for t, f in fb.items() if f.get("outcome") == "CANCEL_PENDING")
    assert withdrawn == 142.74                                    # the recovery, not the policy
    assert [fb[t].get("outcome").split(":")[0] for t in sorted(fb) if 77.69 <= t < withdrawn] == (
        ["WAITING_MAKER"] * 4 + ["NO_CROSS"] * 5)
    assert [o for o in orders if o[4] == "taker"] == [
        (147.43, "UP", D(".39") if fresh else D(".33"), D(".50"), "taker")]
    ups = [o for o in orders if o[1] == "UP" and o[4] == "maker"]
    assert ups == [(73.59, "UP", D(".36"), D(".50"), "maker"),    # one order until the recovery withdrew it
                   (147.43 if fresh else 169.11, "UP", D(".38"), D(".50"), "maker")]
    assert all(D(".61") + o[2] <= SRM.COMPLETE_PAIR_MAX for o in ups)
    rungs = [o for o in orders if o[1] == "DOWN" and o[0] > 100]
    assert rungs == [(183.61, "DOWN", D(".43"), D(".22"), "maker"), (196.14, "DOWN", D(".33"), D(".28"), "maker"),
                     (209.33, "DOWN", D(".39"), D(".24"), "maker")]
    assert all(D(".305") + o[2] * o[3] <= D(".40") and o[2] <= D(".61") - SRM.LADDER_STEP for o in rungs)
    # no rung before the recovery handed the window over
    handed = min(t for t, f in fb.items() if str(f.get("outcome")).startswith("HANDED_OVER:"))
    assert handed == 161.53 and fb[handed]["outcome"] == "HANDED_OVER:RETRIES_EXHAUSTED"
    assert all(o[0] > handed for o in rungs)
    assert D(out["peak_worst_case_loss_usd"]) <= D(".40")


def test_0140_quotes_with_touch_fills(tmp_path, settings):
    """SCRIPTED touch rule on the same 01:40Z quotes: DOWN 0.61 at 77.69 s, then the ORIGINAL UP 0.36
    when the recorded UP ask reaches it (142.74 s). A quote that was touchable is not a fill the lane
    had."""
    out = replay(tmp_path, settings, T.TRACE, reread=T.MOVED)
    traces = check(out)
    assert sorted(sent(out)) == [
        (73.59, "DOWN", D(".61"), D(".50"), "maker"), (73.59, "UP", D(".36"), D(".50"), "maker")]
    by_t = {st["t"]: st for st in out["log"]}
    assert by_t[73.59]["winwin"]["placed_kinds"] == ["OPEN_2S", "OPEN_2S"]
    # the UP leg: never cancelled, never re-priced, kept step after step until it fills
    assert not any(st["winwin"].get("cancelled") for st in out["log"])
    assert all("requote" not in st["simple"] for st in out["log"])
    waiting = [st for st in out["log"] if 77.69 <= st["t"] <= 136.12]
    assert len(waiting) == 9
    assert all(st["resting"] == [KEPT_UP] and leg_view(st) == [("UP", "0.36", "0.50", "R2_KEEP")] for st in waiting)
    assert by_t[142.74]["resting"] == []
    rows = [(r["side"], D(r["price"]), D(r["filled_qty"]), r["state"]) for r in out["rows"]]
    assert sorted(rows) == [("DOWN", D(".61"), D(".50"), "FILLED"), ("UP", D(".36"), D(".50"), "FILLED")]
    held = SRM.lots([(side, q, q * px) for side, px, q, _ in rows])
    assert held["pairs"] == [{"qty": D(".50"), "cost": D(".97")}] and held["open"] == []
    assert payoff(out) == (D(".015"), D(".015"))                  # 0.50 x (1 - 0.97), either way
    assert "R3_RUNG" not in rules(traces) and "R2_COMPLETE" not in rules(traces)
    # after the pair the unchanged 0.5 retention keeps 0.0075: a 0.01 pair is proposed each step and
    # the venue-minimum check refuses it. Nothing else is sent.
    later = [st for st in out["log"] if 142.74 <= st["t"] < 210]
    assert later and all([x[2] for x in leg_view(st)] == ["0.01", "0.01"] for st in later)
    assert all(st["refused"] == ["VENUE_CONSTRAINTS_UNVERIFIED"] for st in later)


def test_0140_the_second_leg_is_left_alone_until_the_recovery_withdraws_it(tmp_path, settings):
    """The as-live script on this file's harness, step by step. After the DOWN fill the UP leg's pair
    cost is 0.97: the policy neither cancels nor re-prices it. The existing recovery withdraws it at
    142.74 s and sends its one taker order, which does not fill in this script."""
    out = replay(tmp_path, settings, T.TRACE, reread=T.MOVED, **AS_LIVE)
    traces = check(out)
    assert payoff(out) == (D("-.305"), D(".195"))
    steps, orders = out["log"], sent(out)
    by_t = {st["t"]: st for st in steps}
    waiting = [st for st in steps if 77.69 <= st["t"] < 142]
    assert len(waiting) == 9
    for st in waiting:
        assert st["resting"] == [KEPT_UP] and leg_view(st) == [("UP", "0.36", "0.50", "R2_KEEP")]
        assert not st["winwin"].get("cancelled") and not st["winwin"].get("placed_kinds")
        assert "requote" not in st["simple"] and st["simple"]["why"] == {"R3": "OPENING_RECOVERY_OPEN"}
        assert st["recovery"].startswith(("WAITING_MAKER", "NO_CROSS:"))
    assert not [o for o in orders if 73.59 < o[0] < 142]          # nothing sent while it waited
    # the recovery's step: its withdrawal, its taker order, and only then a new completion bid
    assert sum(len(st["winwin"].get("cancelled") or ()) for st in steps if st["t"] <= 146.03) == 0
    first = next(r for r in out["rows"] if r["side"] == "UP" and D(r["price"]) == D(".36"))
    assert first["state"] == "CANCELLED" and D(first["filled_qty"]) == 0 and first["cancel_requested"]
    assert [o for o in orders if o[4] == "taker"] == [(142.74, "UP", D(".35"), D(".50"), "taker")]
    assert by_t[142.74]["recovery"] == "NONE" and by_t[146.03]["recovery"] == "HANDED_OVER:RETRIES_EXHAUSTED"
    assert leg_view(by_t[142.74]) == [("UP", "0.34", "0.50", "R2_COMPLETE")]    # one tick under the ask
    assert (142.74, "UP", D(".34"), D(".50"), "maker") in orders
    # rungs only after the hand-over
    first_rung = next(st["t"] for st in steps if any(x["rule"] == "R3_RUNG" for x in st["simple"]["legs"]))
    assert first_rung == 161.53 and by_t[161.53]["refused"] == ["PRESEND_BOOK_STALE"]
    assert [o for o in orders if o[1] == "DOWN" and o[0] > 100] == [
        (183.61, "DOWN", D(".43"), D(".22"), "maker"), (196.14, "DOWN", D(".33"), D(".28"), "maker"),
        (209.33, "DOWN", D(".39"), D(".24"), "maker")]
    got = rules(traces)
    assert got["R1_OPEN"] == 2 and got["R2_COMPLETE"] == 1 and got["R2_KEEP"] >= 20 and got["R3_RUNG"] == 4


def test_without_the_taker_grant_no_rung_while_one_sided(tmp_path, settings):
    """The standing envelope does not grant the recovery's taker order. A refused recovery still counts
    as open (a grant can appear later in the window, and the recovery would then cross for the opening
    against whatever lots exist), so rule 3 waits. Same as-live script: no taker order, the UP leg rests
    all window, no rung while the recovery reports the missing grant."""
    out = replay(tmp_path, settings, T.TRACE, reread=T.MOVED, grant=False, **AS_LIVE)
    check(out)
    steps, orders = out["log"], sent(out)
    assert {st["recovery"] for st in steps if st["t"] < 190} == {"REFUSED:ENVELOPE_NO_TAKER_GRANT"}
    assert all(o[4] == "maker" for o in orders)
    assert all(KEPT_UP in st["resting"] for st in steps[1:])      # never withdrawn, never re-priced
    assert [o for o in orders if o[1] == "UP"] == [(73.59, "UP", D(".36"), D(".50"), "maker")]
    waiting = [st for st in steps if st["recovery"] == "REFUSED:ENVELOPE_NO_TAKER_GRANT"]
    assert waiting and all(not any(x["rule"] == "R3_RUNG" for x in st["simple"]["legs"]) for st in waiting)
    assert not [o for o in orders if o[1] == "DOWN" and 74 < o[0] < 190]


def test_0135_never_bids_a_pair_above_break_even(tmp_path, settings):
    """Live 01:35Z completed a UP 0.20 lot with DOWN 0.92 (1.12) at 210.1 s. On the same quotes, with
    SCRIPTED touch fills, no completion BID is ever priced above 0.99 against its lot, at any step
    (`check`). The one order above break-even is the existing recovery's taker order for the opening
    (0.32 + 0.72 = 1.04), not a bid of the policy."""
    out = replay(tmp_path, settings, QUOTES["0135"])
    check(out)
    assert sorted(sent(out)) == [
        (5.3, "DOWN", D(".65"), D(".50"), "maker"), (5.3, "UP", D(".32"), D(".50"), "maker"),
        (84.6, "DOWN", D(".69"), D(".07"), "maker"), (84.6, "DOWN", D(".72"), D(".50"), "taker"),
        (84.6, "UP", D(".27"), D(".07"), "maker"), (93.0, "UP", D(".17"), D(".18"), "maker"),
        (115.9, "DOWN", D(".58"), D(".08"), "maker"), (115.9, "UP", D(".39"), D(".08"), "maker"),
        (128.7, "UP", D(".33"), D(".05"), "maker"), (147.5, "DOWN", D(".66"), D(".05"), "maker"),
        (175.9, "DOWN", D(".57"), D(".08"), "maker"), (181.6, "UP", D(".27"), D(".07"), "maker"),
        (202.4, "DOWN", D(".72"), D(".07"), "maker")]
    assert payoff(out) == (D(".0732"), D("-.0768"))
    by_t = {st["t"]: st for st in out["log"]}
    # the opening's DOWN leg kept its price (0.65) from the UP fill to the recovery's order
    assert all(leg_view(by_t[t]) == [("DOWN", "0.65", "0.50", "R2_KEEP")] for t in (19.0, 23.9, 31.9, 47.1, 80.3))
    # a filled rung (UP 0.05 at 0.33, under the 0.39 lot) moves the completion bid up to the new lot's
    # price, sized to the new lot; the fill pairs with that lot at 0.99
    assert leg_view(by_t[128.7]) == [("DOWN", "0.58", "0.08", "R2_KEEP"), ("UP", "0.33", "0.05", "R3_RUNG")]
    assert by_t[132.8]["simple"]["requote"] == {"side": "DOWN", "from": "0.58", "to": "0.66"}
    assert leg_view(by_t[132.8]) == [("DOWN", "0.66", "0.05", "R2_COMPLETE")]
    assert len(by_t[132.8]["winwin"]["cancelled"]) == 1 and by_t[147.5]["winwin"]["placed_kinds"] == ["COMPLEMENT"]
    makers = [(r["side"], D(r["filled_qty"]), D(r["filled_qty"]) * D(r["price"])) for r in out["rows"]
              if r.get("post_only") is True and D(r["filled_qty"]) > 0]
    held = SRM.lots(makers[1:])                                   # the maker fills after the opening leg
    assert [(p["qty"], p["cost"]) for p in held["pairs"]] == [(D(".07"), D(".96")), (D(".05"), D(".99"))]
    assert held["open"] == [(D(".08"), D(".39")), (D(".07"), D(".27"))]
    late = [st for st in out["log"] if st["t"] >= 210]
    assert late and all(leg_view(st) == [("DOWN", "0.72", "0.07", "R2_KEEP")] for st in late)   # 0.27 + 0.72
    # the same quotes with the opening leg alone (SCRIPTED: nothing after it fills, the taker order included)
    alone = replay(tmp_path / "alone", settings, QUOTES["0135"], touch=False, script={19.0: [("UP", ".50")]},
                   name="alone")
    check(alone)
    completions = [(st["t"], D(leg["price"])) for st in alone["log"] for leg in st["simple"]["legs"]
                   if leg["rule"].startswith("R2")]
    assert len(completions) >= 15 and {px for _, px in completions} == {D(".65"), D(".67")}   # <= 0.99 - 0.32
    assert {px for t, px in completions if t < 84.6} == {D(".65")}             # its own price until withdrawn
    assert any(t >= 210 for t, _ in completions)                  # still bid in the completion-only phase
    assert all(o[2] <= D(".67") for o in sent(alone) if o[1] == "DOWN" and o[4] == "maker")
    # rungs under the lot are bid (and requoted) once the recovery has handed over; none fills here
    assert [o for o in sent(alone) if o[1] == "UP" and o[0] > 90][0][:3] == (93.0, "UP", D(".17"))


def test_0115_cycles_and_stops_at_the_existing_limits(tmp_path, settings):
    """01:15Z quotes, SCRIPTED touch fills: two rungs fill and are completed under 0.99. The second rung
    is sized (0.06) so that the opening lot's completion still fits the gross limit: the last
    completion bid is for the whole 0.50 lot."""
    out = replay(tmp_path, settings, QUOTES["0115"])
    traces = check(out)
    fills = [(r["side"], D(r["price"]), D(r["filled_qty"])) for r in out["rows"] if D(r["filled_qty"]) > 0]
    assert fills == [("DOWN", D(".43"), D(".50")), ("DOWN", D(".23"), D(".50")), ("UP", D(".65"), D(".50")),
                     ("DOWN", D(".37"), D(".06")), ("UP", D(".62"), D(".06"))]
    pairs = SRM.lots([(s, q, q * p) for s, p, q in fills])
    assert [p["cost"] for p in pairs["pairs"]] == [D(".88"), D(".99")] and pairs["open"] == [(D(".50"), D(".43"))]
    by_t = {st["t"]: st for st in out["log"]}
    # the first rung filled: the bid moves from the opening lot's 0.54 to the new lot (cap 0.76, ask 0.66)
    assert by_t[143.4]["simple"]["requote"] == {"side": "UP", "from": "0.54", "to": "0.76"}
    assert leg_view(by_t[148.2]) == [("UP", "0.65", "0.50", "R2_COMPLETE")]
    # the second rung: 0.655 spent + 0.28 for the opening lot + 0.99 a contract -> 0.06
    assert leg_view(by_t[164.4]) == [("UP", "0.56", "0.50", "R2_KEEP"), ("DOWN", "0.37", "0.06", "R3_RUNG")]
    assert {st["simple"]["why"].get("R3") for st in out["log"] if 184 < st["t"] < 210} == {
        "LIMIT:EXPOSURE_CAP_AFTER_COMPLETION"}
    assert D(out["peak_reserved_gross_usd"]) == D(".9744")
    last = [o for o in sent(out) if o[0] > 230]
    assert last == [(237.3, "UP", D(".52"), D(".50"), "maker")]   # the whole lot, one tick under the ask
    assert payoff(out) == (D("-.1544"), D(".3456"))
    assert rules(traces)["R3_RUNG"] == 2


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
        "0525": (".02", ".02"), "0545": (".015", ".015"), "0610": ("-.335", ".665"),
        "0620": ("-.019", "-.019"), "0710": (".635", "-.365")}[window]))


# ------------------------------------------------------------------------------ partial fills and faults

def test_partial_fills(tmp_path, settings):
    """SCRIPTED: DOWN 0.20 of the opening at the second step, UP 0.10 at the fourth, then touch fills."""
    path = QUOTES["0115"]
    out = replay(tmp_path, settings, path, script={path[1][0]: [("DOWN", ".20")], path[3][0]: [("UP", ".10")]})
    check(out)
    rows = [(r["side"], D(r["price"]), D(r["qty"]), D(r["filled_qty"])) for r in out["rows"]]
    assert ("DOWN", D(".46"), D(".50"), D(".20")) in rows          # the partial opening leg
    assert ("UP", D(".53"), D(".20"), D(".10")) in rows            # completion sized to the lot: 0.20
    assert all(D(".46") + px <= SRM.COMPLETE_PAIR_MAX for side, px, q, f in rows[2:3])
    assert payoff(out) == (D("-.0186"), D(".0814"))


@pytest.mark.parametrize("path", ["T", "0115"])
@pytest.mark.parametrize("case", ["cancel_unconfirmed", "cancel_race", "lost_ack", "restart"])
def test_faults_never_leave_two_orders_on_a_side(tmp_path, settings, case, path):
    """First maker cancel never confirmed / filled while cancelling; first order after the opening
    pair: acknowledgement lost; a new executor on the same ledger at 100 s. 01:15Z with SCRIPTED touch
    fills (the first cancel is the policy's). 01:40Z ("T") with the as-live script: the policy cancels
    nothing there before the recovery does, so the first maker cancel is the recovery's withdrawal of
    the UP leg at 142.74 s."""
    quotes = T.TRACE if path == "T" else QUOTES[path]
    how = dict(AS_LIVE, reread=T.MOVED) if path == "T" else {}
    out = replay(tmp_path, settings, quotes, case=case, **how)
    if case == "lost_ack" and out["halted"] is not None:
        # 01:15Z only: the lost acknowledgement is that of the first leg of the re-sent opening pair, and
        # the existing fast pair sends its two legs in either order. When it is the DOWN leg's, the
        # executor's existing uncertain-order rule halts the window: nothing more is sent.
        assert path == "0115" and out["halted"].startswith("ORDER_UNCERTAIN:")
        assert out["refusals"] == {"SUBMIT_UNCERTAIN": 1} and len(out["orders"]) == 4
        assert all(o["t"] <= 31.9 for o in out["orders"])
        for st in out["log"]:
            assert all(sum(1 for r in st["resting"] if r[0] == side) <= 1 for side in ("UP", "DOWN"))
            assert st["t"] <= 31.9 or (st["simple"] is None and not st["winwin"].get("placed_kinds"))
        return
    check(out)
    if case == "cancel_unconfirmed":
        # nothing new is proposed while a cancel of ours is unconfirmed
        stuck = [r for r in out["rows"] if r["state"] not in ("CANCELLED", "FILLED")]
        assert len(stuck) == 1 and len(out["orders"]) <= 3
        after = [st for st in out["log"] if any(r[3] for r in st["resting"])]
        assert after and all(not st["winwin"].get("placed_kinds") for st in after[1:])
        if path == "T":
            assert after[0]["t"] == 142.74 and {st["recovery"] for st in after} == {"CANCEL_PENDING"}
            assert all(st["simple"] is None for st in after) and len(out["orders"]) == 2
    if case == "cancel_race" and path == "T":
        # the UP leg filled while the recovery was withdrawing it: the pair is complete at 0.97
        assert payoff(out) == (D(".015"), D(".015")) and all(o["post_only"] for o in out["orders"])
        assert next(st["recovery"] for st in out["log"] if st["t"] == 142.74) == "HANDED_OVER_AFTER_CANCEL:NO_GAP"
    if case == "restart":
        clean = replay(tmp_path / "clean", settings, quotes, name="clean", **how)
        assert sorted(sent(out)) == sorted(sent(clean)) and payoff(out) == payoff(clean)   # no memory needed
    if case == "lost_ack":
        assert out["refusals"].get("SUBMIT_UNCERTAIN", 0) <= 1
        if path == "T":
            assert out["refusals"]["SUBMIT_UNCERTAIN"] == 1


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
