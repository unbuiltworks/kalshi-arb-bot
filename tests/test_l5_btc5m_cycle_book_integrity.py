"""Position cycle / first-check IOC: the book a decision or a send is taken on must be THIS market's own
complete two-sided book, recently received. Before these checks "fresh" was the age of the last frame of ANY
kind on the socket (a heartbeat, another market, a trade print), the reconnect-backlog flag was never read
on this path, a frame serving one side refreshed the proof for the whole book, a bare best-bid moved the
price and kept the previous level's size, and the out-of-order guard compared venue timestamps as text.

Offline. The REAL AuthBook, recorder fold, runner book builders and executor checks; hand-made frames."""
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_taker_open as TO
from src import l5_pmus_auth_book as AB
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_first_check import first_check_env
from tests.test_l5_btc5m_winwin_live_fix2 import T0

SLUG, OTHER = "cpc-btc-updown-5m-2026-12-27-0000z", "cpc-btc-updown-5m-2026-12-27-0005z"
T = 1798300810.0


@pytest.fixture
def cycle(monkeypatch):
    for k, v in ((X.POSITION_CYCLE_ENV, "ON"), (X.WW_OPEN_TAKER_ENV, "ON"), (X.WW_OPEN_TAKER_WAIT_ENV, "0")):
        monkeypatch.setenv(k, v)
    assert X.first_check_active()


@pytest.fixture
def cycle_off(monkeypatch):
    for k in (X.POSITION_CYCLE_ENV, X.WW_OPEN_TAKER_ENV, X.WW_OPEN_TAKER_WAIT_ENV):
        monkeypatch.delenv(k, raising=False)


class Feed:
    def __init__(self):
        self.now = T
        self.book = AB.AuthBook(clock=lambda: self.now)
        self.book.connected, self.book.conn_t = True, T - 100

    def frame(self, slug=SLUG, bids=None, offers=None, tt=None, dt_s=0.0, **kw):
        self.now += dt_s
        m = {"marketSlug": slug}
        if bids is not None:
            m["bids"] = [{"px": {"value": p}, "qty": q} for p, q in bids]
        if offers is not None:
            m["offers"] = [{"px": {"value": p}, "qty": q} for p, q in offers]
        if tt:
            m["transactTime"] = tt
        m.update(kw)
        self.book.ingest({"marketData": m}, self.now)

    def full(self, bid="0.49", ask="0.51", tt="2026-12-27T00:00:10.000Z", dt_s=0.0, size="500"):
        self.frame(bids=[(bid, size)], offers=[(ask, size)], tt=tt, dt_s=dt_s)

    def step(self):
        """(step book, verified quote) exactly as Session.step_book builds them."""
        depth = RUN.depth_from_snapshot(self.book.snapshot(SLUG))
        aq = RUN.cycle_auth_quote(depth)
        book, sized = RUN.auth_priced_book({"fee_coefficient": D("0.11")}, depth, aq)
        return RUN.step_book(book, sized), aq


def test_fresh_complete_book_is_accepted(cycle):
    f = Feed()
    f.full()
    f.now += 0.05
    sb, aq = f.step()
    assert aq["ok"] and sb["bid"] == D("0.49") and sb["ask"] == D("0.51")
    assert D(str(sb["market_book_age_s"])) == D("0.05")
    bk, why = X.first_check_crossing_book(sb)
    assert why is None and TO.offers("DOWN", bk) == [(D("0.51"), D("500"))]


def test_other_markets_and_heartbeats_do_not_refresh_this_market(cycle):
    f = Feed()
    f.full()
    for i in range(1, 5):                      # 4 s of socket traffic that is not this market's book
        f.now += 1.0
        f.book.ingest({"heartbeat": {}}, f.now) if i % 2 else f.frame(
            OTHER, bids=[("0.30", "5")], offers=[("0.32", "5")])
    f.now += 0.05
    sb, aq = f.step()
    # a maker decision is still allowed inside the socket's own dead-stream bound ...
    assert aq["ok"] and D(str(sb["age_s"])) < 1
    assert D(str(sb["market_book_age_s"])) == D("4.05")
    # ... but nothing may CROSS on a book this market last sent more than TAKER_BOOK_MAX_AGE_S ago
    assert X.first_check_crossing_book(sb) == (None, "BOOK_STALE_FOR_MARKET")
    for _ in range(7):
        f.now += 1.0
        f.book.ingest({"heartbeat": {}}, f.now)
    sb, aq = f.step()
    assert not aq["ok"] and aq["reason"] == "AUTH_BOOK_MARKET_STALE"
    assert sb["bid"] is None and sb["ask"] is None and sb["bid_shares"] is None


def test_reconnect_backlog_refuses_every_decision(cycle):
    f = Feed()
    f.full()
    f.book.state[SLUG]["trades"].append({"t": f.now, "px": "0.50", "qty": "1",
                                         "trade_time": "2026-12-01T00:00:00Z"})
    assert f.book.snapshot(SLUG)["gap_suspected"] is True
    sb, aq = f.step()
    assert not aq["ok"] and aq["reason"] == "AUTH_BOOK_GAP_SUSPECTED" and sb["bid"] is None


@pytest.mark.parametrize("drop,reason", [("connected", "AUTH_BOOK_DISCONNECTED"),
                                          ("gap_suspected", "AUTH_BOOK_GAP_SUSPECTED"),
                                          ("btc5m_full_age_s", "AUTH_BOOK_MARKET_STALE")])
def test_absent_liveness_evidence_refuses(cycle, drop, reason):
    f = Feed()
    f.full()
    depth = RUN.depth_from_snapshot(f.book.snapshot(SLUG))
    assert RUN.cycle_auth_quote(depth)["ok"]
    depth.pop(drop)
    aq = RUN.cycle_auth_quote(depth)
    assert not aq["ok"] and aq["reason"] == reason


def test_one_sided_frame_does_not_refresh_the_book(cycle):
    f = Feed()
    f.full()
    f.frame(bids=[("0.40", "300")], tt="2026-12-27T00:00:14.000Z", dt_s=4.0)
    snap = f.book.snapshot(SLUG)
    assert snap["bid"] == "0.40" and snap["ask"] == "0.51"
    # the ask was last served 4 s ago: the market's complete book is 4 s old and its proof is unusable
    assert snap["btc5m_full_age_s"] == 4.0 and snap["btc5m_frame_time"] is None
    sb, aq = f.step()
    assert X.first_check_crossing_book(sb) == (None, "BOOK_STALE_FOR_MARKET")
    f.frame(bids=[("0.40", "300")], tt="2026-12-27T00:00:21.000Z", dt_s=7.0)
    sb, aq = f.step()
    assert not aq["ok"] and aq["reason"] == "AUTH_BOOK_MARKET_STALE"
    f.full("0.40", "0.42", "2026-12-27T00:00:22.000Z", dt_s=1.0)
    sb, aq = f.step()
    assert aq["ok"] and X.first_check_crossing_book(sb)[1] is None


def test_bare_best_bid_never_keeps_another_levels_size(cycle):
    f = Feed()
    f.full()
    f.frame(tt="2026-12-27T00:00:11.000Z", dt_s=1.0, bestBid={"value": "0.44"})
    snap = f.book.snapshot(SLUG)
    assert snap["bid"] == "0.44" and snap["bid_shares"] is None and snap["ask_shares"] == "500"
    sb, aq = f.step()
    # no size is known at 0.44: the DOWN crossing has nothing to be sized on
    assert TO.offers("DOWN", sb) is None
    assert X.first_check_crossing_book(sb)[1] in ("BOOK_STALE_FOR_MARKET", "BOOK_UNREADABLE_ONE_SIDE")
    # a best bid that restates the served level keeps that level's size
    g = Feed()
    g.frame(bids=[("0.49", "500")], offers=[("0.51", "500")], tt="2026-12-27T00:00:10.000Z",
            bestBid={"value": "0.49"}, bestAsk={"value": "0.51"})
    snap = g.book.snapshot(SLUG)
    assert snap["bid_shares"] == snap["ask_shares"] == "500" and snap["btc5m_full_age_s"] == 0.0


@pytest.mark.parametrize("best,best_ask,kept", [
    ("0.480", "0.520", True), ("0.48", "0.52", True), ("4.8E-1", "5.2E-1", True), (".48", ".52", True),
    ("0.47", "0.53", False), ("0.4800001", "0.5200001", False), ("n/a", "n/a", False),
    ("NaN", "NaN", False)])
def test_a_best_bid_restating_the_served_level_in_another_spelling_keeps_its_size(cycle, best, best_ask,
                                                                                  kept):
    """Prices are compared as numbers. Compared as text, a complete frame whose best bid spelled the served
    level differently cleared the size that same frame had just served: the book still counted as complete
    and fresh, every crossing refused BOOK_UNREADABLE_ONE_SIDE, and no IOC could ever be sent on that
    format. A different or unreadable price still clears the size."""
    f = Feed()
    f.frame(bids=[("0.48", "100")], offers=[("0.52", "50")], tt="2026-12-27T00:00:10.000Z",
            bestBid={"value": best})
    st = f.book.state[SLUG]
    assert st["bid"] == best and st["ask_qty"] == "50" and st["btc5m_full_t"] == f.now
    assert st["bid_qty"] == ("100" if kept else None)
    g = Feed()
    g.frame(bids=[("0.48", "100")], offers=[("0.52", "50")], tt="2026-12-27T00:00:10.000Z",
            bestAsk={"value": best_ask})
    assert g.book.state[SLUG]["ask_qty"] == ("50" if kept else None)
    assert g.book.state[SLUG]["bid_qty"] == "100"


def test_out_of_order_guard_compares_times_not_text(cycle):
    f = Feed()
    f.full(tt="2026-12-27T00:00:10Z")
    for k, (bid, ask) in enumerate([("0.45", "0.47"), ("0.42", "0.44"), ("0.40", "0.42")], 1):
        f.full(bid, ask, "2026-12-27T00:00:10.%d00Z" % (2 * k), dt_s=0.2)
    st = f.book.state[SLUG]
    assert not st.get("out_of_order_dropped") and (st["bid"], st["ask"]) == ("0.40", "0.42")
    # a frame that really is older is still dropped
    f.full("0.60", "0.62", "2026-12-27T00:00:10.100Z", dt_s=0.1)
    assert st["out_of_order_dropped"] == 1 and (st["bid"], st["ask"]) == ("0.40", "0.42")
    # and so is one whose stamp is equal in time but written differently and older in arrival? no: equal
    # times are accepted, exactly as equal text was
    f.full("0.41", "0.43", "2026-12-27T00:00:10.600000Z", dt_s=0.1)
    assert (st["bid"], st["ask"]) == ("0.41", "0.43")


def test_reconnect_drops_the_complete_book_mark(cycle):
    f = Feed()
    f.full()
    f.book.drop_books()
    assert "btc5m_full_t" not in f.book.state[SLUG]
    f.frame(bids=[("0.40", "300")], tt="2026-12-27T00:01:00.000Z", dt_s=1.0)
    assert f.book.snapshot(SLUG) is None


def test_with_the_cycle_off_nothing_changes(cycle_off):
    f = Feed()
    f.full(tt="2026-12-27T00:00:10Z")
    f.full("0.45", "0.47", "2026-12-27T00:00:10.200Z", dt_s=0.2)          # text comparison, as before
    st = f.book.state[SLUG]
    assert st["out_of_order_dropped"] == 1 and st["bid"] == "0.49"
    f.frame(tt="2026-12-27T00:00:11Z", dt_s=1.0, bestBid={"value": "0.44"})
    assert st["bid"] == "0.44" and st["bid_qty"] == "500"
    assert "btc5m_full_t" not in st and "btc5m_frame_time" not in st
    snap = f.book.snapshot(SLUG)
    assert "btc5m_full_age_s" not in snap
    depth = RUN.depth_from_snapshot(snap)
    assert sorted(depth) == sorted(["read", "bid", "ask", "bid_shares", "ask_shares", "book_updates",
                                    "stream_age_s", "market_state", "source"])
    for i in range(30):
        f.now += 1.0
        f.book.ingest({"heartbeat": {}}, f.now)
    f.book.state[SLUG]["trades"].append({"t": f.now, "px": "0.50", "qty": "1",
                                         "trade_time": "2026-12-01T00:00:00Z"})
    sb, aq = f.step()
    assert aq["ok"] and "market_book_age_s" not in sb
    assert X.first_check_crossing_book(sb) == (sb, None)


# ----------------------------------------------------------------- through the real Session and executor

def _scenario(tmp_path, tamper, path=None):
    name = "stranded_mild"
    cancels = []

    def prepare(sim):
        snap, cancel = sim.venue.ws_book.snapshot, sim.venue.cancel

        def snapshot(slug):
            got = snap(slug)
            if sim.clock() - T0.timestamp() >= 6:
                got = tamper(dict(got))
            return got

        def cancel_(order_id, market_slug=None):
            cancels.append((round(sim.clock() - T0.timestamp(), 2), order_id))
            return cancel(order_id, market_slug)
        sim.venue.ws_book.snapshot, sim.venue.cancel = snapshot, cancel_

    def inspect(sim, out):
        out["book_reasons"] = {}
        for e in sim.session.events:
            if e.get("kind") == "L5_BTC5M_STEP" and e.get("book_reason"):
                out["book_reasons"][e["book_reason"]] = out["book_reasons"].get(e["book_reason"], 0) + 1
        out["step_events"] = len([e for e in sim.session.events if e.get("kind") == "L5_BTC5M_STEP"])
        out["first_check_closed"] = [r["first_check_closed"] for r in sim.ex._ledger["orders"].values()
                                     if r.get("first_check_closed")]

    run = A.run_scenario(first_check_env(), name, path or A.SCENARIOS[name], workdir=str(tmp_path),
                         conservative=D(1), venue=D("20.7"), prepare=prepare, inspect=inspect,
                         ioc_fill_model=A.IOC_FILL_MODEL)
    assert not run.get("error") and run["preflight"] == "PASSED", run.get("error")
    return run, cancels


def test_executor_baseline_sends_the_ioc(tmp_path):
    run, _ = _scenario(tmp_path, lambda s: s)
    assert len([o for o in run["orders"] if not o["post_only"]]) == 1 and run["recovery_check"]["ok"]


def test_executor_never_crosses_on_a_book_the_market_stopped_sending(tmp_path):
    run, cancels = _scenario(tmp_path, lambda s: dict(s, btc5m_full_age_s=4.0))
    assert not [o for o in run["orders"] if not o["post_only"]], run["orders"]
    assert "REFUSED:BOOK_STALE_FOR_MARKET" in run["recovery_outcomes"]
    # refused at the decision, BEFORE the crossing path withdraws the resting missing-side leg: no
    # after-withdrawal outcome is ever recorded (the maker planner manages the leg as usual)
    assert not [k for k in run["recovery_outcomes"] if "AFTER_WITHDRAW" in k or "CANCEL" in k
                or "HANDED_OVER" in k], run["recovery_outcomes"]
    assert all(o["post_only"] for o in run["orders"])


@pytest.mark.parametrize("tamper,reason", [
    (lambda s: dict(s, gap_suspected=True), "AUTH_BOOK_GAP_SUSPECTED"),
    (lambda s: dict(s, connected=False), "AUTH_BOOK_DISCONNECTED"),
    (lambda s: dict(s, btc5m_full_age_s=45.0), "AUTH_BOOK_MARKET_STALE"),
    (lambda s: {k: v for k, v in s.items() if k != "btc5m_full_age_s"}, "AUTH_BOOK_MARKET_STALE"),
])
def test_executor_sends_nothing_on_a_suspect_book(tmp_path, tamper, reason):
    """From t=6 to the end of the window the stream says the book cannot be trusted. Nothing is sent after
    the opening pair, for the NAMED reason and no other. THE COST OF FAILING CLOSED IS PART OF THE RESULT:
    the UP opening leg still fills at the venue (t=10 poll) and, with nothing allowed to be sent, the
    window ends one-sided, UP 0.50 / DOWN 0: +0.26 if UP, -0.24 if DOWN (inside the $0.40 unmatched limit).
    The crossing order is never sent, then or later."""
    run, cancels = _scenario(tmp_path, tamper)
    assert run["sent"] == 2 and all(o["t"] == 0 and o["post_only"] for o in run["orders"]), run["orders"]
    # every refused step names this reason; no other book refusal appears
    assert set(run["book_reasons"]) == {reason}, run["book_reasons"]
    assert run["book_reasons"][reason] >= 50
    assert run["ioc_audit"] == [] and not run["recovery_outcomes"]
    assert [c["why"] for c in run["first_check_closed"]] == [reason]
    rec = run["reconcile"]
    assert rec["qty_match"] and rec["rows_qty"] == {"UP": "0.50", "DOWN": "0"}
    assert (D(rec["payoff_if_up_usd"]), D(rec["payoff_if_down_usd"])) == (D("0.26"), D("-0.24"))
    assert D(rec["rows_cost_incl_fees"]["UP"]) == D("0.24") <= D("0.40")
    assert run["recovery_check"]["ok"] is False


def test_absent_fee_coefficient_is_named_and_refused_before_any_withdrawal(tmp_path):
    plain = A._lin(A.SCENARIOS["stranded_mild"])

    def path(t):
        return dict(plain(t), fee_coefficient=None)
    run, cancels = _scenario(tmp_path, lambda s: s, path=path)
    assert not [o for o in run["orders"] if not o["post_only"]]
    assert "REFUSED:FIRST_CHECK_UNRESERVED_FEE" in run["recovery_outcomes"], run["recovery_outcomes"]
    assert not any(k.startswith("NO_CROSS:PAIR_ABOVE_CEILING") for k in run["recovery_outcomes"])
