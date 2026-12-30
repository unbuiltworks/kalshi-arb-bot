"""BTC5m MO MONEY through the real controller on the scripted venue (issue #260).

OFFLINE MECHANISM TEST. The production Session, executor, Win-Win set step,
`_place`, shared reservation, exact-id cancel and the pre-send re-read run
unchanged; only the selector L5_BTC5M_MO_MONEY is added after a clean start
(it is research-only and cannot be armed: tests/test_l5_btc5m_mo_money_policy).
Fresh synthetic reduced-limit approvals; no order ids, no account data, no
live I/O. The lane's reduced limits (unmatched 0.40, exposure 1.00, window
loss 0.50) bind through the guard, so the research sizes of the module are
cut to what the lane allows.

EVERY FILL BELOW IS SCRIPTED by the touch rule: a resting maker bid fills in
full at the first later step whose recorded own-side ask is at or below its
price. A quote an order could have traded at is not a fill, and no number
here is a trading result.
"""
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_mo_money as MM
from src import l5_btc5m_runner as R
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_0140_recovery_retry as T
from tests import test_l5_btc5m_execution as TX
from tests.l5_btc5m_research_session import research_session  # noqa: F401
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401
from tests.test_l5_btc5m_winwin_live_fix2 import T0

#: REPORTED CONFLICT with the lane profile: its flat "both opening legs or none" flag would refuse every
#: single-side entry this proposer makes, and the selector fails closed while the flag is on (policy
#: test). The research replay therefore runs with the flag unset; nothing else of the profile changes.
ON = {X.MO_MONEY_ENV: "ON", X.OPEN_PAIR_OR_SKIP_ENV: ""}
#: UP mid rises 0.305 -> 0.405 between 5 s and 16 s (the BOOK signal: a 10 s causal window), the UP ask
#: touches 0.40 at 20 s (scripted fill), the book then climbs to 0.70/0.71 (DOWN at 0.29 completes the
#: 0.40 lot at 0.69 <= 0.73) and the DOWN ask touches 0.29 at 50 s (UP bid 0.72).
PATH = [(5, ".30", ".31"), (8, ".31", ".32"), (12, ".34", ".35"), (16, ".40", ".41"), (20, ".39", ".40"),
        (26, ".45", ".46"), (33, ".55", ".56"), (40, ".70", ".71"), (45, ".70", ".71"), (50, ".72", ".73"),
        (60, ".72", ".73"), (120, ".72", ".73"), (200, ".72", ".73"), (280, ".72", ".73"), (296, ".72", ".73")]
#: the same path with nothing to enter: the mid never moves three cents in ten seconds
QUIET = [(5, ".50", ".51"), (16, ".50", ".51"), (30, ".51", ".52"), (60, ".50", ".51"), (120, ".50", ".51"),
         (200, ".50", ".51"), (280, ".50", ".51"), (296, ".50", ".51")]
LEGACY_KEYS = ("cheap_ladder", "profit_keep", "open_keep_partial", "patient_kept", "keep_valid_resting",
               "reprice_suppressed", "opening_queue", "prepair_coverage", "simple_rules")


def rows_of(path):
    return [tuple(r) + ("1000", "1000", ".05")[len(r) - 3:] for r in path]


def replay(tmp_path, settings, path, *, extra=None, touch=True, name="mo-money"):
    """One window of the production Session on `path` with the selector on."""
    env = dict(T.live_settings(settings), **ON)
    env.update(extra or {})
    env = {k: v for k, v in env.items() if v is not None}
    rows = rows_of(path)
    state = {"in_step": False}
    log, cancels = [], []

    def record(t):
        return next((r for r in reversed(rows) if r[0] <= t + 1e-5), rows[0])

    def book(t):
        row = record(t)
        return dict(bid=D(row[1]), ask=D(row[2]), age_s=.1)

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
            cancels.append((record(now())[0], o["side"], str(o["price"]), bool(o["post_only"])))
            return cancel(oid, market_slug)

        def snapshot(slug):
            row = record(now())
            bid, ask = D(row[1]), D(row[2])
            for oid, o in list(v.by_oid.items()):
                if not o["post_only"] or oid in v.full or oid in v.retired:
                    continue
                side_ask = ask if o["side"] == "UP" else 1 - bid
                if touch and side_ask <= D(str(o["price"])):
                    v.fill(oid)                                # scripted: the touch rule
            return book(now())

        def one_step(**kw):
            state["in_step"] = True
            try:
                rep = step(**kw)
            finally:
                state["in_step"] = False
            open_rows = [r for r in s.ex._ledger["orders"].values() if r.get("state") in X.OPEN]
            ww = dict(rep.get("winwin") or {})
            log.append({"t": record(now())[0], "book": record(now())[1:3], "winwin": ww, "mm": ww.get(MM.KEY),
                        "refused": [str(r.get("reason")) for r in rep.get("refused") or ()],
                        "resting": sorted((r["side"], str(r["price"]), str(D(r["qty"]) - D(r["filled_qty"])),
                                           bool(r.get("cancel_requested"))) for r in open_rows)})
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
        s.session.book_fn, s.session.trade, s.ex.step = snapshot, trade, one_step

    def inspect(s, r):
        r["rows"] = [dict(row) for _, row in sorted(s.ex._ledger["orders"].items(),
                                                   key=lambda kv: str(kv[1].get("created_at")))]
        r["halted"] = s.ex.halted_reason

    out = A.run_scenario(env, name, book, conservative=D(".7604"), venue=D("20.7"),
                         workdir=str(tmp_path), prepare=prepare, inspect=inspect)
    out["log"], out["cancels"] = log, cancels
    return out


def payoff(out):
    r = out["reconcile"]
    return D(r["payoff_if_up_usd"]), D(r["payoff_if_down_usd"])


def sent(out):
    return [(o["t"], o["side"], D(o["price"]), D(o["qty"]), "maker" if o["post_only"] else "taker")
            for o in out["orders"]]


def check(out):
    """the invariants of every selector-on replay; returns the per-step policy traces."""
    assert not out.get("error") and out["preflight"] == "PASSED" and out["halted"] is None
    assert out["reconcile"]["qty_match"]
    assert D(out["peak_reserved_gross_usd"]) <= 1 and D(out["peak_worst_case_loss_usd"]) <= D(".50")
    traces = []
    for st in out["log"]:
        ww, tr = st["winwin"], st["mm"]
        for side in ("UP", "DOWN"):
            assert sum(1 for r in st["resting"] if r[0] == side) <= 1, (st["t"], st["resting"])
        assert not [k for k in LEGACY_KEYS if k in ww], (st["t"], sorted(ww))
        assert not [r for r in st["refused"] if r.startswith(("PROFIT_KEEP", "PROFIT_GUARD"))]
        assert set(ww.get("placed_kinds") or ()) <= MM.KINDS
        if tr is None:
            continue
        traces.append(tr)
        assert tr["on"] is True and set(tr["sides"]) == {"UP", "DOWN"}
        book = {"UP": D(st["book"][0]), "DOWN": 1 - D(st["book"][1])}
        for leg in tr["legs"]:
            assert leg["decision"] in MM.DECISIONS and leg["kind"] in MM.KINDS
            if leg["action"] != "KEPT":
                assert D(leg["price"]) == book[leg["side"]], (st["t"], leg)     # AT_BID: joins the bid
        for s_, d in tr["sides"].items():
            assert d["decision"] in MM.DECISIONS, (st["t"], s_, d)
    # every maker order the venue was SENT stands at or under the bid of its side on its step's book
    books = {st["t"]: st["book"] for st in out["log"]}
    for o in out["orders"]:
        assert o["post_only"], o
        up_bid, up_ask = books[o["t"]]
        assert D(str(o["price"])) <= (D(up_bid) if o["side"] == "UP" else 1 - D(up_ask)), o
    return traces


def decisions(traces):
    got = {}
    for tr in traces:
        for s_, d in tr["sides"].items():
            got[d["decision"]] = got.get(d["decision"], 0) + 1
    return got


def test_entry_then_lock_through_the_real_executor(tmp_path, settings):
    """UP is entered at its bid on the book signal. The module is asked for a 3-contract entry and the
    lane's exposure and downside caps cut it to 1.00 contract at 0.40 (the module's scale-free check, fed the lane's caps), by
    name. It fills under the scripted touch rule, and once the book has climbed the DOWN bid at 0.29
    completes the lot within the 0.73 ceiling and fills too. The trace classifies both; the settlement
    payoffs are those of the modelled fills, not results."""
    out = replay(tmp_path, settings, PATH, extra={X.MO_MONEY_PARAMS_ENV: '{"entry_qty": "3"}'})
    traces = check(out)
    orders = sent(out)
    assert orders[0][1:] == ("UP", D(".40"), D("1.00"), "maker"), orders
    assert any(o[1:] == ("DOWN", D(".29"), D("1.00"), "maker") for o in orders), orders
    got = decisions(traces)
    assert got.get(MM.ENTRY, 0) >= 1 and got.get(MM.LOCK_PAIR, 0) >= 1
    assert got.get(MM.REDUCE_GAP, 0) == 0 and got.get(MM.REVERSE, 0) == 0
    assert payoff(out) == (D(".31"), D(".31"))
    # the lane's limits reached the proposer by name: the research clip was sized down by the guard
    cut = [c for x in traces for c in (x.get("sized_down") or ())]
    assert cut and cut[0]["from"] == "3.00" and cut[0]["to"] == "1.00" and cut[0]["breach"], cut
    # the step log carries the policy trace
    assert all(st["mm"] is not None for st in out["log"] if st["winwin"])


def test_quiet_book_enters_nothing(tmp_path, settings):
    """No three-cent move in ten seconds: every side is SKIP with its reason, nothing is sent, and the
    window settles flat. Skips are what count as zero in the campaign arithmetic."""
    out = replay(tmp_path, settings, QUIET)
    traces = check(out)
    assert out["orders"] == [] and payoff(out) == (D("0"), D("0"))
    got = decisions(traces)
    assert set(got) <= {MM.SKIP} and got[MM.SKIP] >= 2
    reasons = {tr["sides"][s]["why"] for tr in traces for s in ("UP", "DOWN")}
    assert reasons <= {"NO_SIGNAL:NO_MOMENTUM", "NO_SIGNAL:HISTORY_SHORT", "PRICE_ABOVE_ENTRY_MAX",
                       "BEFORE_OPEN_FROM", "COMPLETE_ONLY_PHASE"}, reasons


def test_params_drive_the_executor_path(tmp_path, settings):
    """A 0.60 ceiling refuses the 0.29 completion of a 0.40 lot (0.69 > 0.60): the entry fills, nothing
    completes it, and the window carries the one-sided lot to settlement."""
    out = replay(tmp_path, settings, PATH, extra={X.MO_MONEY_PARAMS_ENV: '{"pair_ceiling": "0.60"}'})
    traces = check(out)
    assert [o[1] for o in sent(out)] == ["UP"]
    assert decisions(traces).get(MM.LOCK_PAIR, 0) == 0
    assert payoff(out) == (D(".60"), D("-.40"))
    assert any(tr["sides"]["DOWN"].get("why") == "ABOVE_CEILING" for tr in traces)


def test_invalid_params_fail_closed(tmp_path, settings):
    out = replay(tmp_path, settings, PATH, extra={X.MO_MONEY_PARAMS_ENV: '{"entry_max_px": 2}'})
    assert out["preflight"] == "PASSED" and out["orders"] == []
    assert any(str((st["winwin"] or {}).get("why")).endswith(X.MO_MONEY_INVALID + ":PARAMS_INVALID")
               for st in out["log"])


def test_two_selectors_fail_closed(tmp_path, settings):
    out = replay(tmp_path, settings, PATH, extra={X.SIMPLE_RULES_ENV: "ON"})
    assert out["orders"] == []
    whys = {(st["winwin"] or {}).get("why") for st in out["log"]}
    assert any(str(w).endswith(X.MO_MONEY_INVALID + ":SIMPLE_RULES_ON") or "SIMPLE_RULES_INVALID" in str(w)
               for w in whys), whys
