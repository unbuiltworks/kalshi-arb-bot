"""PMUS_EDGE_TAKER (2 Dec 2026, dev, default OFF): taker entry + crossing
exit inside the best-bid brain, ONLY with PMUS_TWO_SIDED_ALLOW_TAKER=1 as
well; the final gate is not bypassed. Entry when the fresh intl CLOB fair
minus the ask minus the taker fee clears the class threshold (US 3c, tennis
singles 2c; esports / doubles never), size <= min(2, $1/px, displayed,
clip, displayed bid) AND the expected round trip on the executable bid
(catch-up 0.6 x (fair - mid) - slip - both fees) clears 0.5c; exit is a
position-reducing SELL at the bid when the remaining edge <= 0, at 30 s
unless >= +1c, at 5 min at the latest. No pair-cap exception.
No network, no orders, no money."""
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _ladder
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged)


def _prob(p, age="1", source="live:intl", half="0.01"):
    p, h = D(p), D(half)
    return {"p": p, "lo": p - h, "hi": p + h, "source": source,
            "age_s": None if age is None else str(age)}


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def _setup(bb, monkeypatch, taker=True, allow=True,  # noqa: F811
           thr="0.03", latch=False):
    e, v, box = bb
    _ladder(monkeypatch, v, n=1, clip="0.2", edge="0")
    monkeypatch.setattr(M, "EDGE_TAKER", taker)
    monkeypatch.setattr(M, "ALLOW_TAKER", allow)
    monkeypatch.setattr(R, "QTY", D("3"))
    monkeypatch.setattr(M.Engine, "_et_class",
                        staticmethod(lambda slug: None if thr is None
                                     else D(thr)))
    v.bid, v.ask = D("0.55"), D("0.56")
    box["prob"] = _prob("0.70")

    def place(slug, side, px, qty, stage, post_only=True, action="BUY"):
        v.n += 1
        oid = "o%d" % v.n
        v.orders[oid] = {"slug": slug, "side": side, "px": px, "qty": qty,
                         "filled": D(0), "open": True, "action": action}
        if not post_only:
            v.taker = getattr(v, "taker", []) + [(side, px, action)]
        return oid
    monkeypatch.setattr(v, "place", place)
    return e, v, box


def _taker_sends(v):
    return list(getattr(v, "taker", []))


def _orders(v, stage=None):
    return [o for o in v.orders.values()]


def _fill_last(v, side):
    for o in reversed(list(v.orders.values())):
        if o["side"] == side and o["open"]:
            o["filled"], o["open"] = o["qty"], False
            return o
    raise AssertionError("no open %s order" % side)


def _clock(monkeypatch, t0=1_000_000.0):
    c = {"t": t0}
    import time as _t

    class T:
        def time(self):
            return c["t"]

        def monotonic(self):
            return c["t"]

        def __getattr__(self, n):
            return getattr(_t, n)
    monkeypatch.setattr(M, "time", T())
    return c


@pytest.mark.parametrize("taker, allow", [(False, True), (True, False),
                                          (False, False)])
def test_no_non_post_only_send_unless_both_switches(bb, monkeypatch,  # noqa
                                                    taker, allow):
    e, v, box = _setup(bb, monkeypatch, taker=taker, allow=allow)
    for _ in range(4):
        e.step_market(SLUG)
    assert _taker_sends(v) == []
    if taker and not allow:
        # the final gate itself refuses a taker entry without ALLOW_TAKER
        assert e.final_gate(SLUG, "YES", D("0.56"), D("1"),
                            "edge_taker_open", post_only=False) == \
            "taker_not_authorized"


def test_entry_above_threshold_with_fresh_intl_fair_and_size(bb,  # noqa
                                                             monkeypatch,
                                                             capsys):
    e, v, box = _setup(bb, monkeypatch)
    e.step_market(SLUG)                    # clears resting maker bids
    e.step_market(SLUG)
    t = _taker_sends(v)
    assert t == [("YES", D("0.56"), "BUY")]
    o = [o for o in v.orders.values() if o["px"] == D("0.56")][0]
    # min(2, $1/0.56 = 1.78, displayed 1000, clip 3)
    assert D(str(o["qty"])) == D("1.78")
    rows = logged(capsys, "TAKER_TRADE")
    sub = [r for r in rows if r["status"] == "submitted"][0]
    # edge = 0.70 - 0.56 - fee(0.0695*.56*.44 on 1.78 = $0.03) / 1.78
    assert D(sub["edge"]) >= D("0.03") and D(sub["fee_pc"]) > 0
    st = e.b.m(SLUG)["edge_taker"]
    # exp exit bid = .55 + .6 x (.70 - .555) - .005 = .632; round trip =
    # .632 - .56 - .0169 - exit fee .0169 = +.038
    assert D(st["exp_exit_bid"]) == D("0.632")
    assert D("0.035") < D(st["round_trip_pc"]) < D("0.04")
    assert sub["fair_age_s"] == "1" and sub["fair_to_send_s"] is not None


@pytest.mark.parametrize("prob, thr", [
    (_prob("0.60"), "0.03"),               # 0.60 - .56 - .017 < .03
    (_prob("0.62"), "0.03"),               # edge 4.3c but round trip -1c
    (_prob("0.70", age="11"), "0.03"),     # stale
    (_prob("0.70", age=None), "0.03"),     # age unknown
    (_prob("0.70", half="0.03"), "0.03"),  # spread 6c > 5c
    (_prob("0.70", source="live:kalshi"), "0.03"),   # Kalshi only confirms
    (_prob("0.70", source="market:book"), "0.03"),
    (_prob("0.70"), None),                 # esports / doubles: never
])
def test_no_entry_below_threshold_or_without_fresh_intl(bb, monkeypatch,
                                                         prob, thr):  # noqa
    e, v, box = _setup(bb, monkeypatch, thr=thr)
    box["prob"] = dict(prob, p=prob["p"], lo=prob["lo"], hi=prob["hi"])
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == []


def test_class_thresholds_and_never_esports_or_doubles():
    c = M.Engine._et_class
    assert c("aec-nba-den-tor-2026-12-02") == D("0.03")
    assert c("aec-nfl-a-b-2026-12-02") == D("0.03")
    assert c("aec-atp-a-b-2026-12-02") == D("0.02")
    for s in ("aec-atpdb-a-b-2026-12-02", "aec-wtadb-a-b-2026-12-02",
              "aec-cs2-a-b-2026-12-02", "aec-dota2-a-b-2026-12-02",
              "aec-setkamecz-a-b-2026-12-02", "aec-x"):
        assert c(s) is None, s


def _enter(e, v, box):
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert _taker_sends(v) == [("YES", D("0.56"), "BUY")]
    _fill_last(v, "YES")
    e.step_market(SLUG)                    # fill read: position open
    assert e.b.m(SLUG)["edge_taker"]["state"] == "open"


def test_exit_when_edge_gone(bb, monkeypatch, capsys):  # noqa: F811
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    box["prob"] = _prob("0.54")            # fair below the 0.55 bid
    c["t"] += 5
    e.step_market(SLUG)
    t = _taker_sends(v)
    assert t[-1] == ("YES", D("0.55"), "SELL")   # SELL the held YES
    assert e.b.m(SLUG)["edge_taker"]["exit_why"] == "edge_gone"
    _fill_last(v, "YES")
    c["t"] += 1
    e.step_market(SLUG)
    rows = [r for r in logged(capsys, "TAKER_TRADE")
            if r["status"] == "exit_filled"]
    assert rows and D(rows[0]["net_usd"]) < 0     # spread + two fees
    mk = e.b.m(SLUG)
    assert mk["edge_taker"]["state"] == "done"
    assert D(str(mk["pos"]["YES"])) == 0 and D(str(mk["pos"]["NO"])) == 0
    # cost keeps the realised loss: 1.78 x (.56 - .55)
    assert D(str(mk["cost"]["YES"])) == D("0.0178")


def test_hold_while_edge_at_least_1c_then_exit_at_5_min(bb,  # noqa: F811
                                                         monkeypatch):
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    for dt in (10, 25, 60, 120, 290):
        c["t"] = 1_000_000.0 + dt
        e.step_market(SLUG)
        assert len(_taker_sends(v)) == 1, dt       # holding: rem 0.07
    c["t"] = 1_000_000.0 + 301
    e.step_market(SLUG)
    assert _taker_sends(v)[-1] == ("YES", D("0.55"), "SELL")
    assert e.b.m(SLUG)["edge_taker"]["exit_why"] == "max_hold"


def test_exit_at_30_s_when_edge_below_1c(bb, monkeypatch):  # noqa: F811
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    box["prob"] = _prob("0.555")           # remaining 0.005 < 1c, > 0
    c["t"] += 20
    e.step_market(SLUG)
    assert len(_taker_sends(v)) == 1
    c["t"] += 15
    e.step_market(SLUG)
    assert _taker_sends(v)[-1] == ("YES", D("0.55"), "SELL")
    assert e.b.m(SLUG)["edge_taker"]["exit_why"] == "exit_timer"


def test_sell_bounded_to_held_and_pair_cap_guard_unchanged(bb,  # noqa
                                                           monkeypatch):
    _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    g = e.final_gate
    # a SELL only for the flagged exit, never above the held quantity
    assert g(SLUG, "YES", D("0.55"), D("1.78"), "edge_taker_exit",
             post_only=False, action="SELL") is None
    assert str(g(SLUG, "YES", D("0.55"), D("1.79"), "edge_taker_exit",
                 post_only=False, action="SELL")).startswith(
        "sell_above_held")
    assert g(SLUG, "YES", D("0.55"), D("1"), "rn1_open", post_only=False,
             action="SELL") == "sell_not_authorized"
    assert g(SLUG, "NO", D("0.55"), D("1"), "edge_taker_exit",
             post_only=False, action="SELL").startswith("sell_above_held")
    # the 0.97 pair-cost guard is untouched for every buy
    assert str(g(SLUG, "NO", D("0.45"), D("1"), "rn1_open")).startswith(
        "pair_cost_above_cap")
    monkeypatch.setattr(M, "ALLOW_TAKER", False)
    assert g(SLUG, "YES", D("0.55"), D("1"), "edge_taker_exit",
             post_only=False, action="SELL") == "taker_not_authorized"


def test_sell_body_and_default_buy_body_unchanged():
    from src import l5_order_body as OB
    b = OB.build(slug="s", side="YES", price="0.55", qty="1",
                 post_only=False)
    assert b["action"] == "ORDER_ACTION_BUY" and "SELL" not in str(b)
    sb = OB.build(slug="s", side="YES", price="0.55", qty="1",
                  post_only=False, action="SELL")
    assert sb["action"] == "ORDER_ACTION_SELL" and \
        {k: v for k, v in sb.items() if k != "action"} == \
        {k: v for k, v in b.items() if k != "action"}
    with pytest.raises(ValueError):
        OB.build(slug="s", side="YES", price="0.5", qty="1",
                 post_only=False, action="X")


def test_max_trades_and_campaign_stop_halt_entries(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_MAX_TRADES", 0)
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == []
    monkeypatch.setattr(M, "EDGE_TAKER_MAX_TRADES", 20)
    monkeypatch.setattr(e, "pilot_block", lambda: "loss_stop_hit")
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == []
    assert e.final_gate(SLUG, "YES", D("0.56"), D("1"), "edge_taker_open",
                        post_only=False).startswith("campaign_loss_stop")


def test_emergency_halt_and_latch_prevent_entries(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(e, "shared_halt", lambda: "HALT")
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == []
    monkeypatch.setattr(e, "shared_halt", lambda: None)
    e.b.d["safety_latch"] = {"why": "drill", "id": "x"}
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == []


def test_taker_only_places_no_maker_orders(bb, monkeypatch):  # noqa: F811
    """PMUS_EDGE_TAKER_ONLY: below threshold nothing is placed at all (no
    maker bids); above threshold only the taker entry is sent."""
    e, v, box = _setup(bb, monkeypatch, thr="0.50")     # never enters
    monkeypatch.setattr(M, "EDGE_TAKER_ONLY", True)
    for _ in range(4):
        e.step_market(SLUG)
    assert [o for o in v.orders.values() if o["open"]] == []
    assert _taker_sends(v) == []
    e2, v2, box2 = _setup(bb, monkeypatch)              # enters
    e2.step_market(SLUG)          # taker-only: no maker bid to clear first
    assert [o for o in v2.orders.values() if o["open"]] and all(
        o["px"] == D("0.56") for o in v2.orders.values() if o["open"])
    assert _taker_sends(v2) == [("YES", D("0.56"), "BUY")]


def test_taker_only_off_keeps_maker_quoting(bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch, thr="0.50")
    monkeypatch.setattr(M, "EDGE_TAKER_ONLY", False)
    for _ in range(2):
        e.step_market(SLUG)
    assert [o for o in v.orders.values() if o["open"]], \
        "without the switch the maker ladder still quotes"


# ------------------------------------------- cumulative, persisted taker latch
def _tot(e):
    return e.b.d.get("edge_taker") or {}


def test_round_trip_loss_stop_halts_entries(bb, monkeypatch,  # noqa: F811
                                            capsys):
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_RT_LOSS_STOP", D("0.01"))
    _enter(e, v, box)
    box["prob"] = _prob("0.54")
    c["t"] += 5
    e.step_market(SLUG)                    # SELL submitted
    _fill_last(v, "YES")
    c["t"] += 1
    e.step_market(SLUG)                    # round trip closed at a loss
    assert _tot(e)["halt"].startswith("round_trip_loss:")
    assert logged(capsys, "TAKER_HALT")
    box["prob"] = _prob("0.70")            # edge back: still no entry
    n = len(_taker_sends(v))
    for _ in range(3):
        c["t"] += 5
        e.step_market(SLUG)
    assert len(_taker_sends(v)) == n


def test_default_round_trip_stop_is_50c_and_small_loss_does_not_halt(
        bb, monkeypatch):  # noqa: F811
    assert M.EDGE_TAKER_RT_LOSS_STOP == D("0.50")
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    box["prob"] = _prob("0.54")
    c["t"] += 5
    e.step_market(SLUG)
    _fill_last(v, "YES")
    c["t"] += 1
    e.step_market(SLUG)                    # -$0.08 round trip
    assert not _tot(e).get("halt")
    assert D(_tot(e)["net"]) < 0


def test_refused_exit_halts_new_entries_but_keeps_retrying_exit(
        bb, monkeypatch, capsys):  # noqa: F811
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    real = v.place

    def refuse_sell(slug, side, px, qty, stage, post_only=True,
                    action="BUY"):
        if action == "SELL":
            v.refused = getattr(v, "refused", 0) + 1
            raise RuntimeError("venue refused")
        return real(slug, side, px, qty, stage, post_only, action)
    monkeypatch.setattr(v, "place", refuse_sell)
    box["prob"] = _prob("0.54")
    for _ in range(3):
        c["t"] += 5
        e.step_market(SLUG)
    assert _tot(e)["halt"].startswith("exit_refused:")
    # the send got no definite answer: it may have reached the venue, so
    # no second SELL goes until it is reconciled (owner 2026-12-07: "An
    # uncertain submission must be reconciled before another potentially
    # duplicative order is authorized")
    assert v.refused == 1, "no duplicate SELL before reconciliation"
    assert [(r["action"], r["state"]) for r in e.reserved_orders(SLUG)] \
        == [("SELL", "uncertain")]
    held = D(str(e.b.m(SLUG)["pos"]["YES"]))
    assert held > 0                                # held, inside the caps
    # reconciled against the venue (no order of ours open, position equal
    # to the book's): the exit is retried
    monkeypatch.setattr(e, "_venue_net_complete", lambda slug: held)
    assert e.release_reconciled_reservations(
        c["t"] + 60, {"open_orders": []}) == 1
    c["t"] += 5
    e.step_market(SLUG)
    assert v.refused == 2, "the exit is retried once reconciled"


def test_cumulative_loss_stop_counts_the_next_trade(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch)
    e.b.d["edge_taker"] = {"trades": 3, "net": "-1.90"}
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert _taker_sends(v), "-1.90 - $1 > -3: entry allowed"
    e2, v2, box2 = _setup(bb, monkeypatch)
    e2.b.d["edge_taker"] = {"trades": 3, "net": "-2.10"}
    v2.taker = []
    for _ in range(3):
        e2.step_market(SLUG)
    assert _taker_sends(v2) == []
    assert e2.b.d["edge_taker"]["halt"].startswith("cumulative_loss:")


def test_latch_and_counters_survive_a_new_window_and_restart(
        bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    e.b.d["edge_taker"] = {"trades": 20, "net": "-0.40",
                           "halt": "exit_refused:x"}
    e.b.d["campaign_since"] = 1.0
    monkeypatch.setattr(M, "lock_window", lambda: (5.0, 9.0))
    M.adopt_campaign_marker(e.b)               # a new window: new marker
    assert e.b.d["campaign_since"] == 5.0
    assert e.b.d["edge_taker"] == {"trades": 20, "net": "-0.40",
                                   "halt": "exit_refused:x"}
    e2 = M.Engine(e.v, e.b)                    # restart on the same book
    v.taker = []
    for _ in range(3):
        e2.step_market(SLUG)
    assert _taker_sends(v) == []


def test_uncertain_entry_send_keeps_inventory_tracked(bb, monkeypatch):  # noqa
    """An entry whose send raises (refused or uncertain) stays in 'entry':
    a fill that did happen is read back and managed, never duplicated."""
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    real = v.place

    def flaky(slug, side, px, qty, stage, post_only=True, action="BUY"):
        if stage == "edge_taker_open":
            real(slug, side, px, qty, stage, post_only, action)
            raise RuntimeError("timeout after send")
        return real(slug, side, px, qty, stage, post_only, action)
    monkeypatch.setattr(v, "place", flaky)
    for _ in range(3):                          # until the entry is sent
        c["t"] += 5
        e.step_market(SLUG)
        if (e.b.m(SLUG).get("edge_taker") or {}).get("state") == "entry":
            break
    assert e.b.m(SLUG)["edge_taker"]["state"] == "entry"
    assert int(e.b.d["edge_taker"]["trades"]) == 1
    # the venue actually filled it: credit the position as a fill would
    mk = e.b.m(SLUG)
    mk["pos"]["YES"] = D(str(mk["pos"]["YES"])) + D("1.78")
    mk["cost"]["YES"] = D(str(mk["cost"]["YES"])) + D("0.9968")
    for o in v.orders.values():
        o["open"] = False
    monkeypatch.setattr(v, "place", real)
    n = len(_taker_sends(v))
    c["t"] += 5
    e.step_market(SLUG)
    assert e.b.m(SLUG)["edge_taker"]["state"] == "open"
    assert len([t for t in _taker_sends(v)[n:] if t[2] == "BUY"]) == 0


# ------------------------------------------- exits across the window boundary
def _win(monkeypatch, start, end):
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "window:%s/%s" % (
        M.datetime.fromtimestamp(start, M.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        M.datetime.fromtimestamp(end, M.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")))


def test_exit_allowed_in_grace_after_window_end_entries_not(monkeypatch):
    import time as _t
    now = _t.time()
    _win(monkeypatch, now - 3600, now - 60)            # ended 60 s ago
    assert M.submission_locked("edge_taker_exit", post_only=False) is False
    assert M.submission_locked("edge_taker_open", post_only=False) is True
    assert M.submission_locked() is True
    _win(monkeypatch, now - 3600, now - 700)           # past the grace
    assert M.submission_locked("edge_taker_exit", post_only=False) is True
    _win(monkeypatch, now + 60, now + 3600)            # not started
    assert M.submission_locked("edge_taker_exit", post_only=False) is True
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")      # plain lock
    assert M.submission_locked("edge_taker_exit", post_only=False) is True


def test_lock_blocked_exit_holds_without_latching(bb, monkeypatch,  # noqa
                                                  capsys):
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    monkeypatch.setattr(M, "submission_locked",
                        lambda stage=None, post_only=True: True)
    box["prob"] = _prob("0.54")
    for _ in range(3):
        c["t"] += 5
        e.step_market(SLUG)
    assert not (e.b.d.get("edge_taker") or {}).get("halt")
    assert [r for r in logged(capsys, "TAKER_TRADE")
            if r["status"] == "exit_held_locked"]
    assert all(t[2] != "SELL" for t in _taker_sends(v))


def _grace_engine(bb, monkeypatch):  # noqa: F811
    """A held YES position, the window ended 60 s ago (inside the grace)."""
    import time as _t
    e, v, box = _setup(bb, monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("1.78"), D("0.9968")
    now = _t.time()
    _win(monkeypatch, now - 3600, now - 60)
    sent = []
    real = v.place

    def spy(slug, side, px, qty, stage, post_only=True, action="BUY"):
        sent.append((stage, action))
        return real(slug, side, px, qty, stage, post_only, action)
    monkeypatch.setattr(v, "place", spy)
    return e, v, sent


def test_grace_permits_only_a_position_reducing_sell(bb, monkeypatch):  # noqa
    e, v, sent = _grace_engine(bb, monkeypatch)
    e.place(SLUG, "YES", D("0.55"), D("1"), "edge_taker_exit",
            post_only=False, action="SELL")
    assert sent == [("edge_taker_exit", "SELL")]
    # a BUY tagged with the exit stage is new exposure: refused by the lock
    e.place(SLUG, "YES", D("0.56"), D("1"), "edge_taker_exit",
            post_only=False)
    e.place(SLUG, "NO", D("0.44"), D("1"), "edge_taker_exit",
            post_only=False)
    # entries and maker bids: refused
    e.place(SLUG, "YES", D("0.56"), D("1"), "edge_taker_open",
            post_only=False)
    e.place(SLUG, "YES", D("0.50"), D("1"), "rn1_open")
    assert sent == [("edge_taker_exit", "SELL")]


def test_grace_sell_cannot_exceed_held(bb, monkeypatch):  # noqa: F811
    e, v, sent = _grace_engine(bb, monkeypatch)
    e.place(SLUG, "YES", D("0.55"), D("2"), "edge_taker_exit",
            post_only=False, action="SELL")            # 2 > 1.78 held
    e.place(SLUG, "NO", D("0.45"), D("1"), "edge_taker_exit",
            post_only=False, action="SELL")            # no NO held
    assert sent == []


def test_grace_does_not_override_emergency_halt_or_latch(bb,  # noqa: F811
                                                         monkeypatch):
    e, v, sent = _grace_engine(bb, monkeypatch)
    monkeypatch.setattr(M.Engine, "shared_halt", lambda self: "HALT")
    e.place(SLUG, "YES", D("0.55"), D("1"), "edge_taker_exit",
            post_only=False, action="SELL")
    assert sent == []
    monkeypatch.setattr(M.Engine, "shared_halt", lambda self: None)
    e.b.d["safety_latch"] = {"why": "watchdog", "id": "x"}
    e.place(SLUG, "YES", D("0.55"), D("1"), "edge_taker_exit",
            post_only=False, action="SELL")
    assert sent == []


def test_after_grace_position_stays_tracked_and_unlatched(bb,  # noqa: F811
                                                         monkeypatch,
                                                         capsys):
    import time as _t
    c = _clock(monkeypatch, t0=_t.time())
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    now = c["t"]
    _win(monkeypatch, now - 3600, now - 700)           # grace over
    box["prob"] = _prob("0.54")
    for _ in range(3):
        c["t"] += 5
        e.step_market(SLUG)
    mk = e.b.m(SLUG)
    assert D(str(mk["pos"]["YES"])) > 0                 # still on the book
    assert mk["edge_taker"]["state"] == "open"         # still managed
    assert not (e.b.d.get("edge_taker") or {}).get("halt")
    assert all(t[2] != "SELL" for t in _taker_sends(v))
    # the next window opens: the exit resumes on the next pass
    _win(monkeypatch, c["t"] - 10, c["t"] + 3600)
    c["t"] += 5
    e.step_market(SLUG)
    assert _taker_sends(v)[-1][2] == "SELL"


# ---------------------------------------- decline visibility, no-fill pause
def test_every_entry_decline_is_logged_with_its_gate(bb, monkeypatch,  # noqa
                                                     capsys):
    e, v, box = _setup(bb, monkeypatch)
    box["prob"] = _prob("0.70", age=None)           # no fresh intl fair
    e.step_market(SLUG)
    rows = [r for r in logged(capsys, "CANDIDATE_EVAL")
            if r["stage"] == "taker_entry"]
    assert rows and rows[-1]["decision"] == "declined" and \
        rows[-1]["reason"] == "no_fresh_intl_fair"
    assert _taker_sends(v) == []


def test_unfilled_ioc_not_retried_on_the_same_opportunity(bb,  # noqa
                                                          monkeypatch,
                                                          capsys):
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_ONLY", True)     # as deployed
    for _ in range(5):                 # enter, no fill, same book + fair
        c["t"] += 5
        e.step_market(SLUG)
    c["t"] += M.CANDIDATE_LOG_MIN_S + 1                 # past the rate limit
    e.step_market(SLUG)
    assert len([t for t in _taker_sends(v) if t[2] == "BUY"]) == 1
    assert int(e.b.d["edge_taker"]["trades"]) == 1
    assert [r for r in logged(capsys, "CANDIDATE_EVAL")
            if r.get("reason") == "same_unfilled_opportunity"]


def test_a_changed_opportunity_may_enter_at_once(bb, monkeypatch):  # noqa
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_ONLY", True)     # as deployed
    for _ in range(3):
        c["t"] += 5
        e.step_market(SLUG)
    n = len([t for t in _taker_sends(v) if t[2] == "BUY"])
    assert n == 1
    box["prob"] = _prob("0.72")        # fair moved >= 1c: a new opportunity
    c["t"] += 5
    e.step_market(SLUG)
    assert len([t for t in _taker_sends(v) if t[2] == "BUY"]) == 2
    v.ask = D("0.57")                   # touch moved (after another no-fill)
    for o in v.orders.values():
        o["open"] = False
    c["t"] += 5
    e.step_market(SLUG)
    c["t"] += 5
    e.step_market(SLUG)
    assert len([t for t in _taker_sends(v) if t[2] == "BUY"]) >= 3


# ------------------------------------- taker-specific vol/jump pause switch
def _pause_pass(e, v, box, monkeypatch, pause):  # noqa: F811
    orig = M.Engine._et_pass
    def wrapped(self, slug, mk, spec, bid, ask, prob, nb, ab, _p, now):
        return orig(self, slug, mk, spec, bid, ask, prob, nb, ab, pause, now)
    monkeypatch.setattr(M.Engine, "_et_pass", wrapped)
    monkeypatch.setattr(M, "EDGE_TAKER_ONLY", True)
    e.step_market(SLUG)


@pytest.mark.parametrize("pause", ["vol_pause", "jump_pause"])
def test_vol_and_jump_pause_block_taker_entry_by_default(bb, monkeypatch,  # noqa
                                                         pause):
    e, v, box = _setup(bb, monkeypatch)
    _pause_pass(e, v, box, monkeypatch, pause)
    assert _taker_sends(v) == []


@pytest.mark.parametrize("pause", ["vol_pause", "jump_pause"])
def test_switch_lets_only_the_taker_ignore_vol_and_jump_pause(bb,  # noqa
                                                              monkeypatch,
                                                              pause):
    monkeypatch.setattr(M, "EDGE_TAKER_IGNORE_VOL_PAUSE", True)
    e, v, box = _setup(bb, monkeypatch)
    _pause_pass(e, v, box, monkeypatch, pause)
    assert _taker_sends(v) == [("YES", D("0.56"), "BUY")]


def test_switch_does_not_bypass_other_pauses(bb, monkeypatch):  # noqa
    monkeypatch.setattr(M, "EDGE_TAKER_IGNORE_VOL_PAUSE", True)
    e, v, box = _setup(bb, monkeypatch)
    _pause_pass(e, v, box, monkeypatch, "some_other_pause")
    assert _taker_sends(v) == []


def test_switch_leaves_maker_pause_unchanged():
    import inspect
    src = inspect.getsource(M.Engine._rn1_step)
    # the vol/jump pause is still computed and handed to the best-bid pass
    assert "vol_pause" in src and "jump_pause" in src
