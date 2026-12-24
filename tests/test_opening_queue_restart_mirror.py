"""L5_BTC5M_OPEN_PROTECT_QUEUE=ON: a restart with the flag on disk, and the mirrored legs.

Offline. Every fill is scripted on a fake venue and proves accounting only; nothing
here is a real fill, a realized result or a statement about profitability.

Built on the scripted 01:40Z session in tests/test_l5_btc5m_0140_recovery_retry.py
(`T.exercise`), which is not edited: `exercise` below layers one more `prepare` over
the harness's own (same production Session, executor and fake venue).

A. RESTART. `opening_queue_verified` is written on the ledger row, so it is on disk
   when the process stops. After a new executor loads that ledger, the order may be
   kept only on an identity-checked read made by the new process in that step.
   The restart step is 122.96 s: the first step after the 30 s patient wait that
   began with the fill at 77.69 s. Inside that wait the older L5_BTC5M_OPEN_KEEP_BID
   patient path can keep the same order on its own evidence, so a step there cannot
   tell this switch's keep from that one (see the test on 92.74 s).

B. MIRROR. The same window reflected through UP <-> DOWN: every recorded quote
   (bid, ask) becomes (1 - ask, 1 - bid) with the two sizes exchanged, the UP leg is
   the one scripted to fill at 77.69 s and the DOWN order is the resting complement.
   Mirrored: the 26 recorded books and stream ages, the in-step re-read books, the
   slow opening poll, the cancel that takes a later step to confirm, the measured
   confirming read, the scripted taker outcomes, the model probability (0.63 -> 0.37).
   NOT mirrored, because the controller itself is not symmetric here: both
   orientations rest the UP leg one tick under its bid and the DOWN leg at its bid,
   so the mirror opens UP 0.61 / DOWN 0.37 where the recorded window opened
   UP 0.36 / DOWN 0.62. Prices in the mirror are therefore one tick away from an
   exact reflection (pair cost 0.98 in both). The harness's later-order cases
   (restart, lost ack, cancel race, read conflicts of the taker) are not mirrored.
"""
import datetime as dt
import json
from decimal import Decimal as D

import pytest

from tests import test_l5_btc5m_0140_recovery_retry as T
from tests.l5_btc5m_research_session import research_session  # noqa: F401
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401

X, K = T.X, T.X.OPEN_QUEUE_ENV
FLAG = "opening_queue_verified"
ON = {K: "ON", T.F: "ON", T.Z: "2"}            # as tests/test_opening_queue.py runs it
R = 122.96                                     # see A above
OTHER = {"UP": "DOWN", "DOWN": "UP"}


def flip(q):
    """An UP quote (bid, ask[, stream age]) seen from the other side."""
    return (str(1 - D(q[1])), str(1 - D(q[0]))) + tuple(q[2:])


def wire(side, own):
    """What the venue echoes for a resting buy of `side` at own price `own`:
    YES-denominated on both legs (a DOWN buy at p is a SELL at 1 - p)."""
    up = side == "UP"
    return {"action": "ORDER_ACTION_BUY",
            "intent": "ORDER_INTENT_BUY_LONG" if up else "ORDER_INTENT_BUY_SHORT",
            "outcomeSide": "OUTCOME_SIDE_YES" if up else "OUTCOME_SIDE_NO",
            "side": "ORDER_SIDE_BUY" if up else "ORDER_SIDE_SELL",
            "price": {"value": str(D(own) if up else 1 - D(own))}}


def exercise(tmp_path, settings, *, extra=None, mirror=False, restart_at=None, fault=None,
             fault_at=None, slow_at=None, echo=None, no_transport_at=None, takes=(),
             bounce=False, **kw):
    """`T.exercise`, observed step by step, with:

    `mirror`: the reflected window (B above); `reread` / `books` are given in the
    recorded window's terms and reflected here. `restart_at`: a new executor on the
    same ledger file before that step. `fault`: what the exact-id read of the
    resting complement says while it rests, at step `fault_at` (None: every step):
    "raise", "partial" (a scripted 0.20 fill), or fields laid over the venue's
    answer. `slow_at`: that step's read of the complement takes 2.2 s, as the
    opening poll did. `echo`: fields added to every read of the complement.
    `no_transport_at`: the executor has no transport during that one step.
    `bounce`: the complement is scripted to fill between 136 and 140 s."""
    rest = "DOWN" if mirror else "UP"
    log = {"steps": [], "restart": None, "cancels": [], "sent": 0, "slow": 0, "asked": 0}
    real = T.A.run_scenario
    assert not mirror or kw.get("case", "live") == "live"

    def layered(env, name, book, **k):
        inner_prepare, inner_inspect = k["prepare"], k["inspect"]

        def prepare(s):
            inner_prepare(s)
            v = s.venue
            step, read, cancel = s.ex.step, v.order, v.cancel
            at = {"t": None}

            def now():
                return s.clock() - T.T0.timestamp()

            def complement():
                return next(((c, r) for c, r in sorted(s.ex._ledger["orders"].items())
                             if r.get("open_pair") and r["side"] == rest), (None, {}))

            def restart():
                """As the harness's own restart: everything the old executor only
                remembered is gone; the session's wiring is kept."""
                with open(s.ledger, encoding="utf-8") as fh:
                    disk = json.load(fh)["orders"]
                coid = complement()[0]
                new = X.Btc5mExecutor(v, s.ledger, now_fn=lambda: dt.datetime.fromtimestamp(
                    s.clock(), dt.timezone.utc))
                wiring = {k_: f for k_, f in vars(s.ex).items() if callable(f)}
                dropped = sorted(set(vars(s.ex)) - set(vars(new)) - set(wiring))
                vars(s.ex).clear()
                vars(s.ex).update(vars(new), **wiring)
                log["restart"] = dict(t=at["t"], dropped=dropped, disk=disk[coid].get(FLAG),
                                      loaded=s.ex._ledger["orders"][coid].get(FLAG),
                                      reads=log["asked"])

            def one_step(**a):
                at["t"] = t = round(float(a["t_in_window_s"]), 2)
                if restart_at == t and log["restart"] is None:
                    restart()
                n, held = len(v.sent), s.ex.transport
                if no_transport_at == t:
                    s.ex.transport = None
                try:
                    rep = step(**a)
                finally:
                    s.ex.transport = held
                ww = rep.get("winwin") or {}
                coid, row = complement()
                log["steps"].append(dict(
                    t=t, why=ww.get("why"), queue=ww.get("opening_queue"),
                    kept=coid in (ww.get("kept") or ()), cancelled=coid in (ww.get("cancelled") or ()),
                    patient=bool(ww.get("patient_kept")), halted=rep.get("halted_reason"),
                    sent=[(o["side"], D(str(o["price"])), o["post_only"]) for o in v.sent[n:]],
                    flag=row.get(FLAG), state=row.get("state"), reads=log["asked"],
                    refused=[r.get("reason") for r in rep.get("refused") or []]))
                log["coid"], log["vid"], log["price"] = coid, row.get("venue_order_id"), row.get("price")
                return rep

            def order(oid):
                o = v.by_oid[oid]
                mine = o["post_only"] and o["side"] == rest and oid in ("v1", "v2")
                resting = mine and oid not in v.retired and oid not in v.full
                log["asked"] += bool(mine)         # exact-id reads of the complement
                if resting and slow_at == at["t"] and not log["slow"]:
                    log["slow"] += 1
                    s.clock.sleep(2.2)
                if (mirror and round(now(), 2) == 146.03 and o["post_only"] and o["side"] == rest
                        and not log["sent"]):
                    s.clock.sleep(1.4)             # the confirming read, as measured
                active = resting and fault is not None and fault_at in (None, at["t"])
                if active and fault == "raise":
                    raise ConnectionError("venue read failed")
                if active and fault == "partial":
                    v.fill(oid, D(".20"))          # explicit synthetic fill
                r = read(oid)
                if mine and echo:
                    r.update(echo)
                if active and isinstance(fault, dict):
                    r.update(fault)
                return r

            def on_cancel(oid, market_slug=None):
                log["cancels"].append((at["t"], oid))
                return cancel(oid, market_slug)

            def snapshot(slug):
                for oid, o in list(v.by_oid.items()):
                    if (oid in ("v1", "v2") and o["side"] == OTHER[rest] and oid not in v.full
                            and now() + 1e-5 >= T.TRACE[1][0]):
                        v.fill(oid)                # UP 0.50 @ 0.61, seen at 77.69 s
                    if (bounce and 136 < now() < 140 and o["side"] == rest and oid in ("v1", "v2")
                            and oid not in v.retired and oid not in v.full):
                        v.fill(oid)                # explicit synthetic fill, never inferred
                return s.path(now())

            v.order, v.cancel, s.ex.step = order, on_cancel, one_step
            if mirror:
                s.session.book_fn = snapshot
                s.session.p_fn = lambda m, ws, t: {"ok": True, "p_up": "0.37"}

        def arrival(s, oid, o):
            if o["post_only"]:
                return
            assert o["side"] == rest and o["reason"] == X.TAKER_OPEN_COMPLETE_REASON
            got = takes[log["sent"]] if log["sent"] < len(takes) else None
            log["sent"] += 1
            if got is not None:
                s.venue.fill(oid, D(got))

        def inspect(s, out):
            inner_inspect(s, out)
            out["log"] = log

        if mirror:
            k = dict(k, post_submit=arrival)
        return real(env, name, book, **dict(k, prepare=prepare, inspect=inspect))

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(T.A, "run_scenario", layered)
        if mirror:
            mp.setattr(T, "TRACE", [(r[0],) + flip(r[1:3]) + (r[4], r[3], r[5]) for r in T.TRACE])
            mp.setattr(T, "MOVED", {t: flip(q) for t, q in T.MOVED.items()})
            kw.update({n: {t: flip(q) for t, q in kw[n].items()} for n in ("reread", "books")
                       if kw.get(n)})
        elif bounce:
            kw["case"] = "queue_bounce"
        out = T.exercise(tmp_path, settings, extra=extra, takes=() if mirror else takes, **kw)
    out["at"] = {s["t"]: s for s in out["log"]["steps"]}
    return out


def summary(out, mirror=False):
    """(taker orders, payoff (if the resting complement's side wins, if the filled
    leg's), recovery trace), every sent order re-checked against the unchanged
    caps: `T.summary`, and for the mirror the same checks read from the DOWN side
    (its ask is 1 - the UP bid; the heavy leg cost 0.61, not 0.62)."""
    if not mirror:
        return T.summary(out)
    assert not out.get("error") and out["preflight"] == "PASSED"
    assert D(out["peak_reserved_gross_usd"]) <= 1
    assert D(out["peak_worst_case_loss_usd"]) <= D(".50")
    takers = [(T.step_of(o["t"]), D(o["price"]), D(o["qty"]))
              for o in out["orders"] if not o["post_only"]]
    for t, f in out["fb"].items():
        if not f.get("attempt"):
            continue
        plan, bid = f["plan"], f.get("book_after_withdraw", {}).get("bid")
        assert plan["side"] == f["attempt"]["side"] == "DOWN"
        assert D(plan["limit"]) == D(f["attempt"]["limit"]) <= D(".54")      # 1.15 - 0.61
        assert bid is None or 1 - D(bid) == D(plan["limit"])                 # zero slippage
        assert D(plan["loss_per_contract"]) <= D(".08")
        assert D(plan["marginal_loss_usd"]) + D(plan["spent_usd"]) <= D(".04")
        assert t < 194.2 and D(plan["qty"]) <= D(".50")
    r = out["reconcile"]
    assert r["qty_match"]
    return takers, (D(r["payoff_if_down_usd"]), D(r["payoff_if_up_usd"])), out["fb"]


def between(out, lo, hi):
    """(orders sent, cancels requested) by the steps that began between lo and hi."""
    return ([o for s in out["log"]["steps"] if lo < s["t"] < hi for o in s["sent"]],
            [c for c in out["log"]["cancels"] if lo < c[0] < hi])


def queue_keeps(out, lo, hi):
    return [s for s in out["log"]["steps"] if lo < s["t"] < hi and s["queue"] and s["kept"]]


ALONE_M = (D("-.305"), D(".195"))      # UP 0.50 @ 0.61 unmatched: if DOWN, if UP
# What one exact-id read of the resting complement can say that is not "this very
# order, NEW, nothing filled". After all but the first and the last the row still
# reads LIVE and unfilled, so only the flag's absence stands between it and a keep.
DOUBT = {
    "read_fails": "raise",
    "second_id_differs": {"orderId": "other"},
    "other_id": {"id": "v999"},
    "not_new": {"state": "ORDER_STATE_PENDING_NEW"},
    "other_market": {"marketSlug": "different"},
    "other_quantity": {"quantity": "0.40"},
    "other_side": {"side": "ORDER_SIDE_SELL"},
    "other_limit": {"price": {"value": ".64"}},
    "partly_filled": "partial",
}


# --- A. restart with the flag on disk -------------------------------------------

def persisted(out):
    """The restart happened with the flag on disk and loaded, before any read by
    the new executor."""
    r = out["log"]["restart"]
    assert r and r["t"] == R and r["disk"] is True and r["loaded"] is True
    assert {"_step_book", "_step_p"} <= set(r["dropped"])
    return r


@pytest.mark.parametrize("doubt", list(DOUBT))
def test_restart_then_a_read_that_does_not_verify_is_not_kept(tmp_path, settings, doubt):
    """The flag is on disk and loaded; the new process's first read of the order
    fails, names another order, or shows it not NEW / partly filled. The order is
    then handled exactly as the same read is handled without a restart."""
    fault = DOUBT[doubt]
    out = exercise(tmp_path / "a", settings, extra=ON, restart_at=R, fault=fault, fault_at=R)
    summary(out)
    before = persisted(out)["reads"]
    step, log = out["at"][R], out["log"]
    assert step["reads"] > before                         # it did ask the venue again
    assert step["queue"] is None and not step["kept"], step["queue"]
    assert step["flag"] is None
    assert step["why"] != "OPEN_QUEUE_REVERIFIED" and not step["sent"]
    assert len(queue_keeps(out, 77, R)) == 6              # kept on every step until then
    if doubt == "read_fails":
        assert step["state"] == X.UNCERTAIN and "ORDER_READ_FAILED" in step["halted"]
        assert between(out, R - .01, R + .01) == ([], [])
        # the next step reads it again, cleanly: only then is it kept again
        after = out["at"][129.26]
        assert after["flag"] is True and after["queue"] and after["kept"]
    else:
        # the existing path: the original is withdrawn by its exact id, and what
        # follows is a new, cheaper post-only order on a later step
        assert step["cancelled"] and (R, log["vid"]) in log["cancels"]
        assert step["state"] == X.CANCELLED
        nxt = next(s for s in log["steps"] if s["t"] > R and s["sent"])
        assert (nxt["t"], nxt["sent"]) == (129.26, [("UP", D(".32"), True)])
        assert log["price"] == "0.36" and not queue_keeps(out, R, 300)
    same = exercise(tmp_path / "b", settings, extra=ON, fault=fault, fault_at=R)
    assert same["log"]["restart"] is None and T.digest(same) == T.digest(out)


@pytest.mark.parametrize("mirror", [False, True])
def test_restart_then_a_verifying_read_keeps_as_without_a_restart(tmp_path, settings, mirror):
    out = exercise(tmp_path / "a", settings, extra=ON, restart_at=R, mirror=mirror)
    takers, payoff, _ = summary(out, mirror)
    before = persisted(out)["reads"]
    step = out["at"][R]
    assert step["reads"] > before and step["flag"] is True and step["kept"]
    assert step["queue"]["resting"] == out["log"]["price"] == ("0.37" if mirror else "0.36")
    assert D(step["queue"]["proposed"]) < D(step["queue"]["resting"]) <= D(step["queue"]["bid"])
    assert between(out, 77, 140) == ([], []) and len(queue_keeps(out, 77, 140)) == 9
    assert out["log"]["cancels"][0] == (142.74, out["log"]["vid"])   # the fallback's withdrawal
    plain = exercise(tmp_path / "b", settings, extra=ON, mirror=mirror)
    assert T.digest(plain) == T.digest(out)
    assert takers == [(146.03, D(".39"), D(".50")), T.SECOND]
    assert payoff == (ALONE_M if mirror else T.ALONE)


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("fault", [None, {"orderId": "other"}])
def test_restart_then_a_slow_first_poll(tmp_path, settings, fault, mirror):
    """The new process's first poll ages the decision quote, as the opening poll
    did at 77.69 s: the keep then rests on the re-verified book alone."""
    out = exercise(tmp_path, settings, extra=ON, restart_at=R, slow_at=R, fault=fault, fault_at=R,
                   mirror=mirror)
    summary(out, mirror)
    persisted(out)
    step, log = out["at"][R], out["log"]
    assert log["slow"] == 1 and not step["sent"]
    if fault is None:
        assert step["why"] == "OPEN_QUEUE_REVERIFIED" and step["kept"] and step["flag"] is True
        assert step["queue"]["resting"] == log["price"] and between(out, 77, 140) == ([], [])
    else:
        assert step["why"] == "OPEN_KEEP_BID_BOOK_STALE" and step["queue"] is None
        assert step["cancelled"] and step["flag"] is None and (R, log["vid"]) in log["cancels"]


def test_doubt_inside_the_patient_wait_is_not_this_switchs_keep(tmp_path, settings):
    """Why A uses 122.96 s. At 92.74 s (15 s after the fill) the same contradictory
    read leaves no flag and no `opening_queue` record; the order still rests
    because the older OPEN_KEEP_BID patient path keeps it."""
    out = exercise(tmp_path, settings, extra=ON, fault=DOUBT["second_id_differs"], fault_at=92.74)
    step = out["at"][92.74]
    assert step["flag"] is None and step["queue"] is None
    assert step["kept"] and step["patient"]
    assert not out["at"][R]["patient"] and out["at"][R]["queue"]


def ledger_with_flag(tmp_path, side):
    """A ledger file as a stopped process leaves it: the opening complement LIVE
    with the flag set, its sibling filled."""
    market, ids = "cpc-btc-updown-5m-unit", [X.COID_PREFIX + "done", X.COID_PREFIX + "rest"]
    px, done = {"UP": (".36", ".62"), "DOWN": (".37", ".61")}[side]
    row = dict(market=market, qty="0.50", post_only=True, open_pair=ids, reason="WINWIN_SEED")
    doc = {"version": X.LEDGER_VERSION, "settled": {}, "halted_reason": None, "halt_kind": None,
           "inventory": {market: {OTHER[side]: {"qty": "0.50", "cost": str(D(done) / 2)}}},
           "orders": {
               ids[0]: dict(row, side=OTHER[side], price=done, state=X.FILLED, venue_order_id="v2",
                            filled_qty="0.50", filled_cost=str(D(done) / 2)),
               ids[1]: dict(row, side=side, price=px, state=X.LIVE, venue_order_id="v1",
                            filled_qty="0", filled_cost="0", venue_state="ORDER_STATE_NEW",
                            **{FLAG: True})}}
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    good = dict(wire(side, px), id="v1", state="ORDER_STATE_NEW", quantity="0.50",
                cumQuantity="0", leavesQuantity="0.50", marketSlug=market)
    return str(path), ids[1], good


class Reads:
    def __init__(self, answer):
        self.answer, self.n = answer, 0

    def order(self, vid):
        self.n += 1
        assert vid == "v1"
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


def polled(tmp_path, monkeypatch, side, answer, value="ON"):
    path, coid, good = ledger_with_flag(tmp_path, side)
    if value is not None:
        monkeypatch.setenv(K, value)
    venue = Reads(answer(good) if callable(answer) else answer)
    ex = X.Btc5mExecutor(venue, path)
    assert ex.halted_reason is None and ex._ledger["orders"][coid][FLAG] is True   # loaded as saved
    ex.poll()
    with open(path, encoding="utf-8") as fh:
        saved = json.load(fh)["orders"][coid]
    row = ex._ledger["orders"][coid]
    assert venue.n == 1 and saved.get(FLAG) == row.get(FLAG)
    return row


UNREAD = {
    "transport_raises": ConnectionError("venue read failed"),
    "not_a_row": ["v1"],
    "no_id": lambda g: {k: v for k, v in g.items() if k != "id"},
    "other_id": lambda g: dict(g, id="v9"),
    "second_id_differs": lambda g: dict(g, orderId="other"),
    "other_market": lambda g: dict(g, marketSlug="different"),
    "other_quantity": lambda g: dict(g, quantity="0.40", leavesQuantity="0.40"),
    "not_new": lambda g: dict(g, state="ORDER_STATE_PENDING_NEW"),
    "partly_filled": lambda g: dict(g, state="ORDER_STATE_PARTIALLY_FILLED", cumQuantity="0.20",
                                    leavesQuantity="0.30"),
    "leaves_short": lambda g: dict(g, leavesQuantity="0.40"),
    "cancelled": lambda g: dict(g, state="ORDER_STATE_CANCELED", leavesQuantity="0"),
    "other_outcome": lambda g: dict(g, outcomeSide={"OUTCOME_SIDE_YES": "OUTCOME_SIDE_NO",
                                                    "OUTCOME_SIDE_NO": "OUTCOME_SIDE_YES"}[g["outcomeSide"]]),
    "other_direction": lambda g: dict(g, side={"ORDER_SIDE_BUY": "ORDER_SIDE_SELL",
                                               "ORDER_SIDE_SELL": "ORDER_SIDE_BUY"}[g["side"]]),
    # the limit echoed in the wrong denomination: the other leg's price
    "limit_not_yes_denominated": lambda g: dict(g, price={"value": str(1 - D(g["price"]["value"]))}),
    "fee_without_a_fill": lambda g: dict(g, commissionNotionalTotalCollected={"value": ".01"}),
}


@pytest.mark.parametrize("side", ["UP", "DOWN"])
@pytest.mark.parametrize("answer", list(UNREAD))
def test_a_flag_loaded_from_disk_does_not_outlive_a_poll_that_cannot_verify(
        tmp_path, monkeypatch, side, answer):
    row = polled(tmp_path, monkeypatch, side, UNREAD[answer])
    assert FLAG not in row
    if answer in ("transport_raises", "not_a_row"):
        assert row["state"] == X.UNCERTAIN


@pytest.mark.parametrize("side", ["UP", "DOWN"])
@pytest.mark.parametrize("value,flag", [("ON", True), ("on", None), ("OFF", None), ("1", None),
                                        (None, None)])
def test_only_a_verifying_read_with_the_switch_on_sets_the_flag(
        tmp_path, monkeypatch, side, value, flag):
    """The wire echo of the DOWN leg is SELL at 1 - p; that is this order.
    With the switch anything but ON the read removes the stale flag and sets none."""
    row = polled(tmp_path, monkeypatch, side, lambda g: g, value)
    assert row.get(FLAG) is flag and row["state"] == X.LIVE


def test_restart_step_that_cannot_read_must_not_record_a_verified_keep(tmp_path, settings):
    """DEFECT DEMONSTRATION (fails on fdc3da07f; not xfail on purpose).

    `poll()` returns TRANSPORT_MISSING before it reaches `_read` when the executor
    has no transport, so the flag loaded from disk is never removed, and the keep
    loop then keeps the order and records `opening_queue` although this process
    never read it. No production session steps without a transport (the runner
    sets it before the Session exists) and nothing can be cancelled or sent in
    such a step; what is wrong is the keep decision and its evidence record."""
    out = exercise(tmp_path, settings, extra=ON, restart_at=R, no_transport_at=R)
    before = persisted(out)["reads"]
    step = out["at"][R]
    assert step["reads"] == before                        # the venue was not asked
    assert step["queue"] is None and not step["kept"], step["queue"]
    assert step["flag"] is None


# --- B. the mirror: UP fills first, the DOWN order is the resting complement ----

def test_mirror_is_the_reflected_window(tmp_path, settings):
    """With the switch absent the mirror does what the recorded window did, on
    the other side: the DOWN complement is withdrawn in the 77.69 s step and a
    cheaper DOWN bid goes out at 84.74 s."""
    out = exercise(tmp_path / "m", settings, mirror=True)
    takers, payoff, fb = summary(out, mirror=True)
    was = exercise(tmp_path / "o", settings)
    first = sorted((o["side"], D(o["price"]), D(o["qty"]), o["post_only"]) for o in out["orders"][:2])
    assert first == [("DOWN", D(".37"), D(".50"), True), ("UP", D(".61"), D(".50"), True)]
    assert out["reconcile"]["ledger_qty"] == {"UP": "0.50", "DOWN": "0"}
    assert payoff == ALONE_M and summary(was)[1] == T.ALONE
    for a, b in ((out, "DOWN"), (was, "UP")):
        assert a["log"]["cancels"][0] == (77.69, a["log"]["vid"]) and not queue_keeps(a, 0, 300)
        assert {o["side"] for o in a["orders"][2:]} == {b}
    # the same steps and order kinds; prices one tick apart
    assert [(o["t"], o["post_only"], o["qty"]) for o in out["orders"]] == [
        (o["t"], o["post_only"], o["qty"]) for o in was["orders"]]
    assert [D(o["price"]) - D(w["price"]) for o, w in zip(out["orders"][2:], was["orders"][2:])] == [
        D(".01"), 0, D(".01"), D(".01")]
    # the same recovery verdict on every step; the one-tick difference moves one
    # refusal's reason (116.89 s: the cap is 1.15 - 0.61 here, 1.15 - 0.62 there)
    assert {t: str(f.get("outcome")).split(":")[0] for t, f in fb.items()} == {
        t: str(f.get("outcome")).split(":")[0] for t, f in was["fb"].items()}
    assert {t for t in fb if fb[t].get("outcome") != was["fb"][t].get("outcome")} == {116.89}
    assert takers == [(146.03, D(".33"), D(".50"))]


@pytest.mark.parametrize("takes", [(), (None, ".50")])
@pytest.mark.parametrize("echo", [False, True])
def test_mirror_no_retreat(tmp_path, settings, takes, echo):
    """The original DOWN complement stays resting; nothing is sent or withdrawn
    in the interval. `echo`: its reads also carry the venue's own description of
    a DOWN buy at 0.37 (SELL, NO, limit 0.63)."""
    out = exercise(tmp_path, settings, extra=ON, mirror=True, takes=takes,
                   echo=wire("DOWN", ".37") if echo else None)
    takers, payoff, _ = summary(out, mirror=True)
    assert between(out, 77, 140) == ([], [])
    kept = queue_keeps(out, 77, 140)
    assert [s["t"] for s in kept] == [r[0] for r in T.TRACE[1:10]]
    assert kept[0]["why"] == "OPEN_QUEUE_REVERIFIED"
    assert all(s["flag"] is True and s["queue"]["side"] == "DOWN" and s["queue"]["resting"] == "0.37"
               and D(s["queue"]["proposed"]) < D(".37") <= D(s["queue"]["bid"]) for s in kept)
    assert out["log"]["cancels"][0] == (142.74, out["log"]["vid"])
    assert [o["side"] for o in out["orders"] if not o["post_only"]] == ["DOWN", "DOWN"]
    assert takers == [(146.03, D(".39"), D(".50")), T.SECOND]
    assert payoff == ((D("-.02"),) * 2 if takes else ALONE_M)


@pytest.mark.parametrize("flag,doubt,quote", [
    ("off", None, None), ("on", None, None),
    ("ON", {"orderId": "other"}, None),
    ("ON", {"side": "ORDER_SIDE_BUY"}, None),             # a DOWN buy is a SELL on the wire
    ("ON", {"price": {"value": ".37"}}, None),            # own price, not YES-denominated
    ("ON", None, (".47", ".48")), ("ON", None, (".48", ".49", "30"))])
def test_mirror_no_keep_on_doubt(tmp_path, settings, flag, doubt, quote):
    out = exercise(tmp_path, settings, extra={K: flag}, mirror=True, fault=doubt,
                   echo=wire("DOWN", ".37") if doubt else None,
                   reread={77.69: quote} if quote else None)
    assert summary(out, mirror=True)[1] == ALONE_M
    assert out["log"]["cancels"][0] == (77.69, out["log"]["vid"]) and not queue_keeps(out, 0, 300)
    assert any(o["t"] == 84.74 and o["side"] == "DOWN" and D(o["price"]) == D(".32")
               for o in out["orders"])


@pytest.mark.parametrize("flag", ["off", "on", "OFF", "1", ""])
def test_mirror_anything_but_the_exact_value_is_the_switch_absent(tmp_path, settings, flag):
    absent = exercise(tmp_path / "a", settings, mirror=True)
    out = exercise(tmp_path / "b", settings, extra={K: flag}, mirror=True)
    assert T.digest(out) == T.digest(absent)
    assert [s["flag"] for s in out["log"]["steps"]] == [None] * len(T.TRACE)


def test_mirror_bounce_on_original_order(tmp_path, settings):
    """A scripted fill of the kept DOWN order: both legs are then held from the
    two original orders alone (accounting only)."""
    out = exercise(tmp_path, settings, extra=ON, mirror=True, bounce=True,
                   books={136.12: (".35", ".36")})
    takers, payoff, _ = summary(out, mirror=True)
    assert not takers and len(out["orders"]) == 2
    assert payoff == (D(".01"),) * 2
    assert out["reconcile"]["ledger_qty"] == {"UP": "0.50", "DOWN": "0.50"}
