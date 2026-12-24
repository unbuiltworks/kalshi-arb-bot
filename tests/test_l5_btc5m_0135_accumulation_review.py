"""Dec 24, 01:35Z third accumulation lot: the real controller on a fake venue.

The live lot: add UP 0.20 x 0.09 posted at 175.86 s and filled; its
completion DOWN 0.80 withheld at 188.91 s (DOWN offered at 0.80) and at
202.41 s (bid moved); completed at 0.92 at 210.14 s -- a pair at 1.12.

TRACE is the live window from 175.86 s: the authenticated book each step
decided on (UP terms; sizes and stream age as recorded). HELD is what the
window had filled before that step, in order. The fills and the in-step
book moves are scripted from the same trace; three more stretches of the
same campaign (W0115, W0135_EARLY, W0135_LOT1) are replayed the same way.
Fresh synthetic reduced-limit approvals; no order ids, no account data, no
live I/O.

Two default-off research inputs are exercised on it:
  A. X.COMPLETION_REPRICE_ENV (exact "ON"): a light-side completion the
     pre-send check withheld for crossing is proposed once more, in the
     same step, at min(its price, fresh offer - one tick).
  B. WW.CHEAP_LADDER_LAST_RUNG_ENV (window seconds): no NEW ladder rung
     from that time on. 150 is the value these tests use; nothing here
     chooses a default.
Neither can be armed (X.OPEN_EXPERIMENTS); `research_session` applies them
after a clean start.

An order that rests is NOT a fill: every fill below is scripted explicitly
and proves accounting only. Payoffs are settlement dollars (if UP, if
DOWN) on this scripted venue; none is a realized result, and none shows
that either input is profitable.
"""
import datetime as dt
import json
import re
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_profit_keep as PK
from src import l5_btc5m_runner as R
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_0140_recovery_retry as W0140
from tests import test_l5_btc5m_cheap_ladder as CLT
from tests import test_l5_btc5m_runtime_arm as RT
from tests.l5_btc5m_research_session import research_session  # noqa: F401
from tests.test_l5_btc5m_0140_recovery_retry import live_settings
from tests.test_l5_btc5m_experiment_policy import package
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401
from tests.test_l5_btc5m_winwin_live_fix2 import M0, T0

# Window seconds, UP bid, UP ask, bid size, ask size, stream age.
TRACE = [(175.86, ".42", ".43", "357.62", "50.76", ".046"),
         (181.64, ".28", ".29", "983.99", "1355.77", ".059"),
         (188.91, ".19", ".20", "248.99", "39.41", ".010"),
         (202.41, ".14", ".16", "345.05", "86.4", ".015"),
         (210.14, ".07", ".08", "36.04", "3215.96", ".003"),
         (213.79, ".09", ".10", "613.81", "1", ".011"),
         (224.37, ".02", ".03", "5043.73", "2499.12", ".027"),
         (230.75, ".01", ".02", "53547.41", "1760.62", ".018"),
         (237.07, ".02", ".03", "1585.68", "3469.66", ".027"),
         (243.04, ".01", ".02", "45912.74", "2634.05", ".005")]
# The book the same step recorded AFTER its decision, where the live lane
# withheld a maker order on it. At 175.86 s the first rung was sent on the
# decision book and the second was withheld: the move is seen from the
# second in-step read on.
MOVED = {175.86: (".34", ".35"), 181.64: (".22", ".23"), 188.91: (".20", ".21"),
         202.41: (".17", ".18")}
AFTER_FIRST_SEND = {175.86}
# Filled before 175.86 s, in order: side, quantity, price. The opening
# taker's 0.01 fee is carried in its price (0.57 + 0.01 / 0.50).
HELD = [("UP", ".50", ".28"), ("DOWN", ".50", ".59"), ("UP", ".07", ".24"),
        ("DOWN", ".07", ".76"), ("UP", ".08", ".21"), ("DOWN", ".08", ".75")]
FILLS = {("UP", D(".20")): 188.91, ("DOWN", D(".92")): 213.79}
W0135 = dict(trace=TRACE, moved=MOVED, after_first_send=AFTER_FIRST_SEND, held=HELD, fills=FILLS)

# 01:15Z from 160.92 s: the last 0.01 first-rung add (DOWN 0.32) and its
# completion (UP 0.66, a pair at 0.98). At 184.90 s the pre-send read saw
# UP offered at 0.66 (the withheld order's own record).
W0115 = dict(
    trace=[(160.92, ".59", ".60", "969.23", "634.47", ".066"),
           (164.40, ".61", ".62", "1020", "77.61", ".020"),
           (175.43, ".58", ".59", "43.71", "1088.62", ".024"),
           (181.38, ".58", ".59", "1064.84", "72.79", ".085"),
           (184.90, ".73", ".75", "1018.19", "10", ".087"),
           (197.64, ".73", ".74", "1", "37.03", ".012"),
           (205.28, ".80", ".82", "1040", "37.03", ".064"),
           (208.52, ".85", ".87", "2457.34", "715.74", ".059"),
           (217.56, ".66", ".67", "5.5", "334", ".053"),
           (220.20, ".71", ".72", "995", "141", ".010"),
           (231.43, ".78", ".81", "674.53", "1216", ".034"),
           (237.29, ".52", ".53", "801.73", "127", ".048"),
           (243.06, ".54", ".56", "414.54", "500", ".087"),
           (249.29, ".53", ".54", "214", "1029.56", ".011"),
           (255.53, ".67", ".68", "367.26", "467.44", ".034"),
           (261.54, ".88", ".89", "49.34", "39.85", ".007"),
           (267.47, ".92", ".93", "1067.15", "133.45", ".011")],
    moved={184.90: (".65", ".66"), 197.64: (".71", ".72")}, after_first_send=set(),
    held=[("UP", ".50", ".50"), ("DOWN", ".50", ".48"), ("DOWN", ".01", ".33"),
          ("UP", ".01", ".65"), ("DOWN", ".01", ".32"), ("UP", ".01", ".66")],
    fills={("DOWN", D(".32")): 184.90, ("UP", D(".66")): 220.20})
# 01:35Z from 124.34 s: the second add (UP 0.21 x 0.08, before 150 s) and
# its completion (DOWN 0.75, posted at 154.44 s).
W0135_EARLY = dict(
    trace=[(124.34, ".36", ".37", "1000.62", "837.47", ".093"),
           (128.70, ".34", ".35", "20", "1769", ".011"),
           (132.76, ".27", ".28", "1052.96", "1020", ".009"),
           (139.52, ".23", ".24", "121.04", "2086.17", ".044"),
           (147.47, ".22", ".23", "319.03", "1145", ".049"),
           (154.44, ".24", ".25", "1163", "208.3", ".054"),
           (162.62, ".30", ".31", "2", "1024.36", ".025")],
    moved={124.34: (".33", ".35"), 128.70: (".28", ".29"), 162.62: (".38", ".40")},
    after_first_send={124.34}, held=HELD[:4],
    fills={("UP", D(".21")): 147.47, ("DOWN", D(".75")): 162.62})
# 01:35Z from 80.28 s: the first lot (UP 0.24 x 0.07 filled) and its
# completion: withheld at 80.28 s (DOWN offered at 0.74) and at 84.59 s,
# posted at 0.76 at 92.95 s.
W0135_LOT1 = dict(
    trace=[(80.28, ".25", ".26", "1022.96", "197.7", ".081"),
           (84.59, ".28", ".30", "24", "2", ".007"),
           (92.95, ".18", ".19", "1963.15", "34.83", ".079"),
           (96.42, ".19", ".20", "65.9", "1678", ".003"),
           (107.10, ".17", ".18", "6", "845.12", ".052"),
           (112.38, ".34", ".35", "26", "43.78", ".003")],
    moved={80.28: (".26", ".27"), 84.59: (".24", ".25"), 112.38: (".41", ".42")},
    after_first_send=set(), held=HELD[:3],
    fills={("DOWN", D(".76")): 112.38})
C, B = X.COMPLETION_REPRICE_ENV, WW.CHEAP_LADDER_LAST_RUNG_ENV


def exercise(tmp_path, settings, *, extra=None, window=W0135, fills=None, fresh=None,
             probe=None):
    """`fills`: {(side, price): step from which that resting order is
    filled}, replacing the window's own; nothing else ever fills.
    `fresh`: {step: (book the re-price re-read sees, [book every read
    after it sees])}, in place of that step's MOVED book. `probe(sim)`
    runs after the window; its result is returned under "probe"."""
    env = dict(live_settings(settings), **(extra or {}))
    trace, MOVED, AFTER_FIRST_SEND, held = (window[k] for k in (
        "trace", "moved", "after_first_send", "held"))
    fills = window["fills"] if fills is None else fills
    fresh = fresh or {}
    state = {"in_step": False, "sends": 0, "reread": 0}
    # In-memory window state a flat start would have cleared: the wait of
    # the uneven position and the surplus anchor (re-noted at the first
    # step from the held position, as the live window had it by then).
    PK._SEEN.update(key=None, t=None)
    WW.surplus_reset()
    WW.SURPLUS_STATE["inflight"] = []

    def record(t):
        return next((r for r in reversed(trace) if r[0] <= t + 1e-5), trace[0])

    def quote(t):
        row = record(t)
        if state["in_step"] and state["reread"] and row[0] in fresh:
            return fresh[row[0]][min(state["reread"], len(fresh[row[0]])) - 1]
        if state["in_step"] and row[0] in MOVED and (
                row[0] not in AFTER_FIRST_SEND or state["sends"]):
            return MOVED[row[0]]
        return row[1:3]

    def book(t):
        q = quote(t)
        return dict(bid=D(q[0]), ask=D(q[1]), age_s=.1, venue_tick=D(".01"),
                    min_trade_qty=D(".01"), fee_coefficient=D(".11"))

    def prepare(s):
        v, L = s.venue, s.ex._ledger
        depth0, run, step = v.ws_book.snapshot, s.session.trade, s.ex.step
        reread0 = s.ex._open_redecide_full_book

        def reread():
            state["reread"] = 1
            try:
                return reread0()
            finally:
                state["reread"] = 2
        qty = {"UP": D(0), "DOWN": D(0)}
        cost = {"UP": D(0), "DOWN": D(0)}
        for i, (side, q, px) in enumerate(held):
            c, q, px = "held-%d" % i, D(q), D(px)
            L["orders"][c] = {
                "client_order_id": c, "market": M0, "side": side, "price": str(px), "qty": str(q),
                "venue_order_id": "v" + c, "state": "FILLED", "filled_qty": str(q),
                "filled_cost": str(q * px), "reason": "WINWIN_SEED", "slot": 0,
                "created_at": (T0 + dt.timedelta(seconds=i)).isoformat(),
                "klass": "OPEN" if i < 2 else "COMPLETE", "strategy": "ACCUMULATE",
                "post_only": True, "mode": "MAKER", "venue_fees": "0", "venue_fees_terminal": "0"}
            v.by_oid["v" + c] = {"client_order_id": c, "market": M0, "side": side, "price": str(px),
                                 "qty": str(q), "mode": "MAKER", "post_only": True, "action": "BUY",
                                 "reason": "WINWIN_SEED"}
            v.cum["v" + c] = str(q)
            v.full.add("v" + c)
            qty[side] += q
            cost[side] += q * px
        L.setdefault("inventory", {})[M0] = {k: {"qty": str(qty[k]), "cost": str(cost[k])}
                                             for k in qty}

        def now():
            return s.clock() - T0.timestamp()

        def depth(slug):
            row, q = record(now()), quote(now())
            return dict(depth0(slug), bid_shares=row[3], ask_shares=row[4], stream_age_s=row[5])

        def snapshot(slug):
            for oid, o in list(v.by_oid.items()):
                at = fills.get((o["side"], D(str(o["price"]))))
                if (at is not None and oid not in v.full and oid not in v.retired
                        and not oid.startswith("vheld") and now() + 1e-5 >= at):
                    v.fill(oid)
            return book(now())

        def one_step(**kw):
            state.update(in_step=True, sends=0, reread=0)
            try:
                return step(**kw)
            finally:
                state["in_step"] = False

        def replay():
            s.clock.t = T0.timestamp() + trace[0][0]

            def advance(sess, *args, **kw):
                nxt = next((row[0] for row in trace if row[0] > now() + 1e-5), 299.)
                s.clock.t = max(s.clock.t + .25, T0.timestamp() + nxt)

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(R, "stale_recompute_wait", advance)
                return run()

        v.ws_book.snapshot = depth
        s.session.book_fn, s.session.trade, s.ex.step = snapshot, replay, one_step
        s.ex._open_redecide_full_book = reread

    def arrival(s, oid, o):
        assert o["post_only"] is True and o["reason"] == WW.REASON
        state["sends"] += 1

    def inspect(s, r):
        r["steps"] = {x["t_in_window_s"]: x for x in s.steps()}
        r["rows"] = [dict(row) for _, row in sorted(s.ex._ledger["orders"].items())
                     if not row["client_order_id"].startswith("held-")]
        r["halted"] = s.ex.halted_reason
        r["open"] = [(o["side"], D(str(o["price"])), D(str(o["qty"])))
                     for o in s.venue.open_orders()]
        r["probe"] = probe(s) if probe else None

    return A.run_scenario(env, "0135", book, conservative=D(".7604"), venue=D("20.7"),
                          workdir=str(tmp_path), prepare=prepare, post_submit=arrival,
                          inspect=inspect)


def orders(out):
    return [(o["t"], o["side"], D(o["price"]), D(o["qty"])) for o in out["orders"]]


def payoff(out):
    r = out["reconcile"]
    assert r["qty_match"] and out["halted"] is None and out.get("error") is None
    return D(r["payoff_if_up_usd"]), D(r["payoff_if_down_usd"])


def withheld(out, t):
    return [(a["why"], a["side"], D(str(a["price"])))
            for a in out["steps"][t].get("presend_aborted") or ()]


def reprice(out, t):
    return (out["steps"][t].get("winwin_set") or {}).get("completion_reprice")


def ladder(out, t):
    return (out["steps"][t].get("winwin_dyn") or {}).get("cheap_ladder") or {}


def unsent(out, side):
    """Prices of this side's rows the pre-send check closed without sending."""
    return [D(r["price"]) for r in out["rows"]
            if r["side"] == side and r.get("presend_abort") and r["state"] == "CANCELLED"
            and not r.get("venue_order_id") and D(r.get("filled_qty") or "0") == 0]


def digest(out):
    """Everything the window did and recorded (ids included, never shown)."""
    steps = {t: {k: v for k, v in x.items() if k != "latency"}     # wall-clock timings
             for t, x in out["steps"].items()}
    return re.sub(r"camp\.[0-9a-f]+", "camp", json.dumps(         # the run's own campaign tag
        [out["orders"], out["rows"], steps, out["reconcile"], out["refusals"], out["halted"],
         out["open"]], sort_keys=True, default=str))


def acts(out):
    """What reached the venue and what it left behind."""
    return json.dumps([orders(out), out["reconcile"], out["halted"], out["open"]],
                      sort_keys=True, default=str)


def held_payoff(lots):
    cost = sum(D(q) * D(px) for _, q, px in lots)
    return tuple(sum(D(q) for side, q, _ in lots if side == k) - cost for k in ("UP", "DOWN"))


LOT = [("UP", ".09", ".20")]                          # the third lot's add
FLAT, OPEN_LOT = held_payoff(HELD), held_payoff(HELD + LOT)
LIVE_END = held_payoff(HELD + LOT + [("DOWN", ".09", ".92")])
ADD, LATE = (175.86, "UP", D(".20"), D(".09")), (210.14, "DOWN", D(".92"), D(".09"))


def test_arithmetic_of_the_third_lot():
    assert FLAT == (D(".0682"), D(".0682"))
    assert OPEN_LOT == (D(".1402"), D(".0502"))       # the add left this
    assert LIVE_END == (D(".0574"), D(".0574"))       # the 0.92 exit: floor +0.0072
    assert D(".20") + D(".92") == D("1.12")
    assert held_payoff(HELD + LOT + [("DOWN", ".09", ".79")]) == (D(".0691"), D(".0691"))


def test_live_third_lot_is_reproduced_with_both_changes_off(tmp_path, settings):
    env = live_settings(settings)
    assert C not in env and B not in env
    assert A.limits_not_raised(settings, env) == []
    out = exercise(tmp_path, settings)
    assert orders(out) == [ADD, LATE]
    # 175.86 s: the 0.20 rung is sent, the 0.15 rung withheld; 188.91 s:
    # the add is seen filled and its completion (DOWN 0.80, a pair at 1.00)
    # is withheld because DOWN is by then offered at 0.80
    assert withheld(out, 175.86) == withheld(out, 181.64) == [
        ("PRESEND_TOUCH_MOVED", "UP", D(".15"))]
    assert [(f[0], D(str(f[1])), D(str(f[2]))) for f in out["steps"][188.91]["fills"]] == [
        ("UP", D(".09"), D(".20"))]
    assert withheld(out, 188.91) == [("PRESEND_WOULD_CROSS", "DOWN", D(".80"))]
    assert withheld(out, 202.41) == [("PRESEND_TOUCH_MOVED", "DOWN", D(".80"))]
    assert unsent(out, "DOWN") == [D(".80"), D(".80")]
    # 210.14 s: the late risk-reducing completion, at the bid under its cap
    cp = out["steps"][210.14]["winwin_dyn"]["completion_payoff"]
    assert (cp["why"], D(cp["cap"]), D(cp["price"])) == ("PLACE", D(".97"), D(".92"))
    assert not withheld(out, 210.14) and payoff(out) == LIVE_END
    assert all(reprice(out, t) is None and "last_rung" not in ladder(out, t)
               for t in out["steps"])


# --------------------------------------------------------------------------
# A. COMPLETION RE-PRICE ON CROSS
# --------------------------------------------------------------------------
ON = {C: "ON"}
NO_LATE_FILL = {("UP", D(".20")): 188.91}
REPRICED = (188.91, "DOWN", D(".79"), D(".09"))


def test_reprice_sends_one_tick_inside_the_fresh_offer_and_the_scripted_fill_pairs_at_099(
        tmp_path, settings):
    out = exercise(tmp_path, settings, extra=ON,
                   fills={**NO_LATE_FILL, ("DOWN", D(".79")): 202.41})
    assert orders(out) == [ADD, REPRICED]             # and no 0.92 order
    rec = reprice(out, 188.91)
    assert rec["taken"] and rec["placed"] and rec["why"] is None
    assert [D(rec[k]) for k in ("price_refused", "own_bid", "own_ask", "price", "qty")] == [
        D(".80"), D(".79"), D(".80"), D(".79"), D(".09")]
    # the withheld 0.80 order is still closed unsent in the ledger; the
    # 0.79 order is a second row with its own claim and reservation
    assert unsent(out, "DOWN") == [D(".80")]
    assert [(r["state"], D(r["price"]), D(r["filled_qty"])) for r in out["rows"]
            if r["side"] == "DOWN" and not r.get("presend_abort")] == [
                ("FILLED", D(".79"), D(".09"))]
    # every row, sent or withheld, spent its own single-use claim
    assert len({r["claim_sid"] for r in out["rows"]}) == len(out["rows"]) == len(
        {r["client_order_id"] for r in out["rows"]}) and all(r["claim_sid"] for r in out["rows"])
    assert all(r["post_only"] is True and r["mode"] == "MAKER" for r in out["rows"])
    # SCRIPTED fill: pair cost 0.99 instead of 1.12
    assert D(".20") + D(".79") == D(".99")
    assert payoff(out) == (D(".0691"), D(".0691")) and payoff(out)[1] - LIVE_END[1] == D(".0117")


def test_reprice_unfilled_still_gets_the_late_completion_one_step_later(tmp_path, settings):
    out = exercise(tmp_path, settings, extra=ON, fills=NO_LATE_FILL)
    assert orders(out)[:3] == [ADD, REPRICED, (213.79, "DOWN", D(".90"), D(".09"))]
    # 210.14 s: the same late decision as the live window (0.92 under the
    # 0.97 cap); the resting 0.79 order is cancelled first, so the late
    # order goes out at the NEXT step, at the bid of that step. THE COST:
    # 3.65 s later than the live 0.92 order, which had filled by then.
    cp = out["steps"][210.14]["winwin_dyn"]["completion_payoff"]
    assert (D(cp["cap"]), D(cp["price"])) == (D(".97"), D(".92"))
    assert len(out["steps"][210.14]["cancelled"]) == 1 and not out["steps"][210.14]["placed"]
    assert all(px <= D(".97") for _, side, px, _ in orders(out) if side == "DOWN")
    assert payoff(out) == OPEN_LOT                    # nothing filled: floor +0.0502
    # SCRIPTED fill of that later order: the floor still rises
    out = exercise(tmp_path / "f", settings, extra=ON,
                   fills={**NO_LATE_FILL, ("DOWN", D(".90")): 224.37})
    assert orders(out) == [ADD, REPRICED, (213.79, "DOWN", D(".90"), D(".09"))]
    assert payoff(out) == (D(".0592"), D(".0592")) and payoff(out)[1] > OPEN_LOT[1]


@pytest.mark.parametrize("fresh, sent", [
    ([(".20", ".21")], D(".79")),                     # DOWN 0.79 / 0.80, as recorded
    ([(".22", ".23")], D(".77")),                     # offer fell further: 0.78 - 0.01
    ([(".25", ".27")], D(".74")),                     # wide: still ask - one tick
    ([(".14", ".15")], D(".80")),                     # offer back above: the admitted price
    ([(".05", ".06")], D(".80")),                     # far above: never raised
])
def test_reprice_never_raises_a_price(tmp_path, settings, fresh, sent):
    out = exercise(tmp_path, settings, extra=ON, fresh={188.91: fresh}, fills=NO_LATE_FILL)
    assert orders(out)[:2] == [ADD, (188.91, "DOWN", sent, D(".09"))]
    assert sent <= D(".80") and sent < 1 - D(fresh[0][0])       # passive on the fresh book
    assert D(reprice(out, 188.91)["price"]) == sent


def test_reprice_that_cannot_be_reverified_keeps_the_refusal(tmp_path, settings):
    base = exercise(tmp_path / "base", settings)
    # the book moves again between the re-read and the new order's own
    # pre-send check: withheld a second time, and never a third attempt
    out = exercise(tmp_path / "again", settings, extra=ON,
                   fresh={188.91: [(".20", ".21"), (".22", ".23")]})
    assert orders(out) == orders(base) == [ADD, LATE] and payoff(out) == LIVE_END
    rec = reprice(out, 188.91)
    assert rec["taken"] and rec["placed"] is False and unsent(out, "DOWN")[:2] == [
        D(".80"), D(".79")]
    assert withheld(out, 188.91) == [("PRESEND_WOULD_CROSS", "DOWN", D(".80")),
                                     ("PRESEND_WOULD_CROSS", "DOWN", D(".79"))]
    # the fresh book is one-sided, or the runner's fresh-book pipeline is
    # not wired (opening re-decide off): no second order at all
    for name, kw in [("onesided", dict(fresh={188.91: [("0", ".21")]})),
                     ("unwired", dict(extra_off=X.OPEN_PRESEND_REDECIDE_ENV))]:
        off = kw.pop("extra_off", None)
        extra = dict(ON, **({off: ""} if off else {}))
        ref = exercise(tmp_path / (name + "0"), settings, extra={off: ""}) if off else base
        out = exercise(tmp_path / name, settings, extra=extra, **kw)
        rec = reprice(out, 188.91)
        assert rec["taken"] is False and rec["why"].startswith(
            {"onesided": "FRESH_BOOK:", "unwired": "FRESH_BOOK_NOT_WIRED"}[name]), name
        assert acts(out) == acts(ref) and unsent(out, "DOWN") == unsent(ref, "DOWN"), name


KINDS = ("OPEN", "OPEN_2S", "ACCUM_2S", "LADDER_RUNG", "SURPLUS_ADD", "EXTEND",
         "FIRST_FILL_TAKER", "WHOLEPOS_ADD_PROBE", "WHOLEPOS_COMPLETION_PROBE", None)


def test_reprice_leaves_openings_rungs_and_takers_alone(tmp_path, settings):
    def probe(sim):
        seen = []
        for kind, post_only in [(k, True) for k in KINDS] + [("COMPLETE", False),
                                                             ("COMPLEMENT", False)]:
            tr, report = {}, {"placed": [], "refused": [], "presend_aborted": [
                {"why": "PRESEND_WOULD_CROSS", "side": "DOWN", "price": "0.80"}]}
            w = {"kind": kind, "side": "DOWN", "price": D(".80"), "qty": D(".09"),
                 "post_only": post_only}
            got = sim.ex._completion_reprice(M0, report, tr, w, 0, None)
            seen.append((got, tr["completion_reprice"]["why"], sorted(report)))
        return seen

    out = exercise(tmp_path, settings, extra=ON, probe=probe)
    assert out["probe"] == [(None, "NOT_A_COMPLETION", ["placed", "presend_aborted", "refused"])
                            ] * (len(KINDS) + 2)
    assert X.COMPLETION_REPRICE_KINDS == ("COMPLEMENT", "COMPLETE")
    # the withheld RUNGS of the same window are not re-priced
    for t in (175.86, 181.64):
        assert reprice(out, t) == {"why": "NOT_A_COMPLETION", "taken": False}
        assert withheld(out, t) == [("PRESEND_TOUCH_MOVED", "UP", D(".15"))]
    assert orders(out)[0] == ADD and [o for o in orders(out) if o[1] == "UP"] == [ADD]
    # 01:40Z, an OPENING with its taker recovery (the real trace of the
    # recovery review): switch on, nothing differs
    off = W0140.exercise(tmp_path / "o0", settings)
    on = W0140.exercise(tmp_path / "o1", settings, extra=ON)
    assert W0140.digest(on) == W0140.digest(off)
    assert [o for o in on["orders"] if not o["post_only"]]         # it did send takers


def test_first_lot_of_the_same_window_was_withheld_the_same_way(tmp_path, settings):
    """80.28 s: completion DOWN 0.74 withheld with DOWN offered at 0.74;
    live it was posted at 0.76 at 92.95 s (a pair at 1.00)."""
    out = exercise(tmp_path / "off", settings, window=W0135_LOT1)
    assert orders(out) == [(92.95, "DOWN", D(".76"), D(".07"))]
    assert withheld(out, 80.28) == [("PRESEND_WOULD_CROSS", "DOWN", D(".74"))]
    assert payoff(out) == held_payoff(HELD[:4]) == (D(".0650"), D(".0650"))
    out = exercise(tmp_path / "on", settings, window=W0135_LOT1, extra=ON, fills={})
    assert orders(out)[0] == (80.28, "DOWN", D(".73"), D(".07"))
    assert [o for o in orders(out) if o[0] < 112] == [orders(out)[0]]          # rests, kept
    # SCRIPTED fill at 0.73 (a pair at 0.97). The controller is then free
    # to add again 20 s earlier than it was live: more adds, not fewer.
    out = exercise(tmp_path / "fill", settings, window=W0135_LOT1, extra=ON,
                   fills={("DOWN", D(".73")): 84.59})
    assert payoff(out) == (D(".0671"), D(".0671"))
    assert [o[:2] for o in orders(out)[1:]] == [(92.95, "UP"), (92.95, "UP")]


@pytest.mark.parametrize("v", ["", "OFF", "on", "On", "1", "TRUE", " ON", "ON ", "YES"])
def test_reprice_is_off_unless_exactly_on(tmp_path, settings, v):
    assert digest(exercise(tmp_path / "v", settings, extra={C: v})) == digest(
        exercise(tmp_path / "base", settings))


# --------------------------------------------------------------------------
# B. LATEST TIME FOR NEW LADDER RUNGS
# --------------------------------------------------------------------------
def test_last_rung_150_does_not_post_the_176s_add(tmp_path, settings):
    out = exercise(tmp_path, settings, extra={B: "150"})
    assert orders(out) == [] and out["refusals"] == {}
    assert payoff(out) == FLAT                        # +0.0682 both ways, held to the end
    assert FLAT[1] - LIVE_END[1] == D(".0108")        # what the third lot cost live
    for t in (175.86, 181.64, 188.91, 202.41):
        cl = ladder(out, t)
        assert (cl["why"], cl["why_without_cut"]) == ("LAST_RUNG_S", "OK")
        assert cl["last_rung"]["in_force"] and cl["last_rung"]["last_rung_s"] == "150"
    # what today's ladder wanted at 175.86 s and the cut took away
    assert ladder(out, 175.86)["last_rung"]["removed"] == [
        {"kind": "LADDER_RUNG", "price": "0.20", "qty": "0.09"},
        {"kind": "LADDER_RUNG", "price": "0.15", "qty": "0.09"}]
    assert ladder(out, 210.14)["why"] == "LATE_PHASE"            # as today from 210 s


def test_last_rung_150_leaves_earlier_adds_and_every_completion_alone(tmp_path, settings):
    # 124.34 - 162.62 s: two adds before 150 s, a completion after it
    base = exercise(tmp_path / "e0", settings, window=W0135_EARLY)
    out = exercise(tmp_path / "e1", settings, window=W0135_EARLY, extra={B: "150"})
    assert orders(out) == orders(base) == [(124.34, "UP", D(".21"), D(".08")),
                                           (132.76, "UP", D(".16"), D(".05")),
                                           (154.44, "DOWN", D(".75"), D(".08"))]
    assert payoff(out) == payoff(base) == FLAT
    assert [ladder(out, t)["last_rung"]["in_force"] for t in sorted(out["steps"])] == [
        False] * 5 + [True] * 2
    # the only difference: the rung the live step withheld at 162.62 s is
    # not proposed
    assert withheld(base, 162.62) == [("PRESEND_TOUCH_MOVED", "UP", D(".20"))]
    assert withheld(out, 162.62) == []
    assert all(withheld(out, t) == withheld(base, t) for t in out["steps"] if t < 150)
    # a cut AFTER the add was posted: the add keeps resting (not cancelled,
    # not re-sized) and fills; only the NEW 0.15 rung is taken away; both
    # withheld completions and the late 0.92 completion are the live window
    base = exercise(tmp_path / "l0", settings)
    out = exercise(tmp_path / "l1", settings, extra={B: "180"})
    assert acts(out) == acts(base) and orders(out) == [ADD, LATE]
    assert not out["steps"][181.64]["cancelled"] and withheld(out, 181.64) == []
    assert ladder(out, 181.64)["last_rung"]["removed"] == [
        {"kind": "LADDER_RUNG", "price": "0.15", "qty": "0.09"}]
    assert [(f[0], D(str(f[1])), D(str(f[2]))) for f in out["steps"][188.91]["fills"]] == [
        ("UP", D(".09"), D(".20"))]
    assert [withheld(out, t) for t in (188.91, 202.41)] == [
        withheld(base, t) for t in (188.91, 202.41)]
    assert payoff(out) == LIVE_END


def test_last_rung_150_also_blocks_the_0115_add_that_became_a_098_pair(tmp_path, settings):
    """THE COST of 150: the 01:15Z first-rung add at 160.92 s completed at
    0.98 (+0.0002). It is not posted either."""
    base = exercise(tmp_path / "a", settings, window=W0115)
    assert orders(base) == [(160.92, "DOWN", D(".32"), D(".01")),
                            (205.28, "UP", D(".66"), D(".01"))]
    assert ladder(base, 160.92)["first_rung"] == "NO_RUNG_FITS_RETRY"     # the fallback lot
    assert withheld(base, 184.9) == [("PRESEND_WOULD_CROSS", "UP", D(".66"))]
    assert D(".32") + D(".66") == D(".98")
    before = held_payoff(W0115["held"])
    assert before == (D(".0104"), D(".0104")) and payoff(base) == (D(".0106"), D(".0106"))
    out = exercise(tmp_path / "b", settings, window=W0115, extra={B: "150"})
    assert orders(out) == [] and payoff(out) == before
    assert payoff(base)[0] - payoff(out)[0] == D(".0002")
    # the fallback's own 0.01 rung is a new rung: it inherits the cut
    assert all(ladder(out, t)["last_rung"]["in_force"]
               and ladder(out, t)["first_rung"] == "NO_PROTECTED_RUNG"
               for t in out["steps"] if t < 210)


def test_last_rung_can_only_stop_adds_earlier(tmp_path, settings):
    for window, name in ((W0135, "35"), (W0115, "15")):
        base = exercise(tmp_path / (name + "base"), settings, window=window)
        # at the existing late-phase start: nothing changes
        assert acts(exercise(tmp_path / (name + "210"), settings, window=window,
                             extra={B: "210"})) == acts(base)
        # beyond it: out of range, and then NO rung at all (never more)
        out = exercise(tmp_path / (name + "250"), settings, window=window, extra={B: "250"})
        assert orders(out) == [] and all(
            ladder(out, t)["last_rung"]["why"] == "OUT_OF_RANGE_NO_RUNG"
            for t in out["steps"] if t < 210)
        for v in ("0", "100", "150", "170", "180", "200"):
            out = exercise(tmp_path / (name + v), settings, window=window, extra={B: v})
            assert set(o for o in orders(out) if o[1] == base["orders"][0]["side"]) <= set(
                orders(base)), v


@pytest.mark.parametrize("v", ["", "OFF"])
def test_last_rung_unset_or_off_is_todays_window(tmp_path, settings, v):
    for window, name in ((W0135, "35"), (W0115, "15")):
        assert digest(exercise(tmp_path / (name + "v"), settings, window=window,
                               extra={B: v})) == digest(
            exercise(tmp_path / (name + "base"), settings, window=window))


def test_last_rung_value_is_validated(settings):
    env = live_settings(settings)
    plain = WW.cheap_ladder_config(env)
    assert plain is not WW.INVALID and plain and "last_rung_s" not in plain
    assert plain == WW._cheap_ladder_config(env)
    for v in ("", "OFF"):
        assert WW.cheap_ladder_last_rung_s({B: v}) is None
        assert WW.cheap_ladder_config(dict(env, **{B: v})) == plain
    assert WW.cheap_ladder_last_rung_s({}) is None
    for v in ("0", "150", "210", "300"):
        assert WW.cheap_ladder_last_rung_s({B: v}) == D(v)
        assert WW.cheap_ladder_config(dict(env, **{B: v})) == dict(plain, last_rung_s=D(v))
    for v in ("301", "1000", "-1", "150.5", " 150", "150 ", "1e2", "+15", "ON", "on", "None",
              "\u0661\u0665\u0660", 150, None.__class__, False):
        assert WW.cheap_ladder_last_rung_s({B: v}) is WW.INVALID, v
        assert WW.cheap_ladder_config(dict(env, **{B: v})) is WW.INVALID, v
    # no default: the ladder's own defaults carry no cut
    assert "last_rung_s" not in WW.CHEAP_LADDER_DEFAULT
    off = {k: v for k, v in env.items() if k != WW.CHEAP_LADDER_ENV}
    assert WW.cheap_ladder_config(dict(off, **{B: "150"})) == WW.cheap_ladder_config(off)


def test_both_together_on_the_third_lot(tmp_path, settings):
    """A alone: once the re-priced completion has (SCRIPTED) filled, today's
    ladder proposes new rungs again at 202.41 s -- later than the add that
    caused the trouble. With a cut in force they are not proposed."""
    fills = {**NO_LATE_FILL, ("DOWN", D(".79")): 202.41}
    a = exercise(tmp_path / "a", settings, extra=ON, fills=fills)
    assert withheld(a, 202.41) and all(side == "UP" for _, side, _ in withheld(a, 202.41))
    both = exercise(tmp_path / "ab", settings, extra={**ON, B: "180"}, fills=fills)
    assert orders(both) == orders(a) == [ADD, REPRICED] and withheld(both, 202.41) == []
    assert payoff(both) == payoff(a) == (D(".0691"), D(".0691"))
    # with 150 the add is never posted, so there is nothing to re-price
    none = exercise(tmp_path / "150", settings, extra={**ON, B: "150"}, fills=fills)
    assert orders(none) == [] and payoff(none) == FLAT
    assert all(reprice(none, t) is None for t in none["steps"])


def test_last_rung_only_ever_removes_from_todays_ladder():
    """The pure rule over a grid of states: every order returned with the
    cut is an order today's ladder returns, same side / price / kind and
    no larger; no completion is ever removed; before the cut, and with no
    `last_rung_s`, the result is today's own."""
    cl = dict(CLT.CL, last_rung_s=D("150"))
    comp = {"side": "UP", "price": D(".55"), "qty": D(".1"), "post_only": True, "kind": "COMPLEMENT"}
    add = {"side": "DOWN", "price": D(".30"), "qty": D(".1"), "post_only": True, "kind": "ACCUM_2S"}
    own_comp = {"side": "DOWN", "price": D(".33"), "qty": D(".05"), "post_only": True,
                "kind": "COMPLETE"}
    n = cut_states = 0
    for up_bid in ("0.59", "0.66", "0.71", "0.45", "0.30"):
        for own in ((), (("DOWN", D(".12"), D(".35")),), (("DOWN", D(".05"), D(".30")),),
                    (("UP", D(".12"), D(".2")),)):
            for lots in (None, {"UP": [(D(".07"), D(".5"))], "DOWN": []},
                         {"UP": [], "DOWN": [(D(".2"), D(".3"))]}):
                for want in ((), (comp,), (add,), (comp, add, own_comp)):
                    for fits in (None, lambda o: len(o) <= 2,
                                 lambda o: sum(w["qty"] for w in o) <= D(".2")):
                        for t in (30, 149, 150, 176, 209, 210, 250):
                            kw = dict(up_bid=up_bid, own=own, lots=lots, want=want, fits=fits, t=t)
                            base, btr = CLT.ladder(**kw)
                            out, tr = CLT.ladder(cl=cl, **kw)
                            n += 1
                            if t < 150 or t >= 210 or "side" not in btr:
                                assert out == base and (t >= 210 or "side" not in btr or
                                                        tr["last_rung"]["in_force"] is False)
                                continue
                            cut_states += out != base
                            c, left = btr["side"], list(base)
                            for w in out:
                                hit = next(x for x in left if (x["side"], x["price"], x.get(
                                    "kind")) == (w["side"], w["price"], w.get("kind"))
                                    and w["qty"] <= x["qty"])
                                left.remove(hit)
                            assert not [x for x in left if x["side"] != c or x.get("kind") in (
                                "COMPLEMENT", "COMPLETE")]
                            rest = {px: q for sd, q, px in own if sd == c}
                            un = D(btr["unmatched_other_side"])
                            new = [w for w in out if w["side"] == c and w.get(
                                "kind") not in ("COMPLEMENT", "COMPLETE") and w["price"] not in rest]
                            assert all(w["kind"] == "LADDER_RUNG" for w in new) and (un > 0 or not new)
                            assert all(w["qty"] <= rest[w["price"]] for w in out
                                       if w["side"] == c and w["price"] in rest
                                       and w.get("kind") == "LADDER_RUNG")
    assert n == 5040 and cut_states > 500               # the grid does exercise the cut


# --------------------------------------------------------------------------
# RESEARCH ONLY: neither can be armed
# --------------------------------------------------------------------------
def test_both_are_research_only_and_refused_in_live_packages():
    assert C == "L5_BTC5M_COMPLETION_REPRICE_ON_CROSS"
    assert B == "L5_BTC5M_WW_CHEAP_LADDER_LAST_RUNG_S"
    assert C in X.OPEN_EXPERIMENTS and B in X.OPEN_EXPERIMENTS
    assert X.blocked_open_experiments({C: "", B: "OFF"}) == ()
    for key, v in ((C, "ON"), (B, "150"), (B, "0"), (B, "210"), (C, "on")):
        assert X.blocked_open_experiments({key: v}) == (key,)
        for maker in (True, False):
            pkg, kw = package(maker)
            bad = dict(pkg, **{key: v})
            assert ("open_experiment", key, X.EXPERIMENT_REFUSAL) in P.validate(bad, **kw)
            assert ("open_experiment", key, X.EXPERIMENT_REFUSAL) in P.stage_failures(bad)
            for raw, extra in [(bad, {}), (pkg, {key: v})]:
                with pytest.raises(ValueError, match=key):
                    P.arm_set(raw, extra)
        h = RT.Harness(RT.base_env(**{key: v}))
        res = h.run()
        assert not res["armed"] and res["reason"] == X.EXPERIMENT_REFUSAL
        assert res["keys"] == [key] and not h.calls and not h.writes



