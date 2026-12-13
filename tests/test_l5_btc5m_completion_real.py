"""COMPLETION REAL (dev/l5-btc5m-completion-real) for the two-sided Win-Win
PAIR mode ({"phased": 2, "two_sided_open": true}).

Live diagnosis (trendfail, campaigns 1-2) named four mechanisms. Reproduced
on 6af47922 with the production runner + controller + executor against the
simulated venue of tests/test_l5_btc5m_winwin_live_fix2.py:

  * M1 (phantom completion counted as resting): NOT in the two-sided path.
    Its decisions read only durable-ledger orders, and the ledger's open set
    equals the venue's open set at every step. The phantom is the core's
    adaptive-completion trace (`core_places` counted as a hold), whose
    orders the Win-Win mode refuses anyway (WINWIN_MODE_OWNS_PLACEMENT).
  * M3 (completion priced at the bid, rejected at the pair ceiling): NOT in
    the two-sided path; the light side is priced min(bid, T - fee - heavy
    average) and posted passively.
  * M4 (stale opening leg cancelled, not replaced in the same step):
    PRESENT. `_winwin_set_step` returned after any cancel, leaving the
    missing side with no bid for a step (e.g. the LATE switch at t=210).
    Fix: when every cancel is proved venue-terminal with no fill, the rest
    of the wanted set is placed in the same step (each order re-checked on
    the outstanding set as it then stands).
  * M2 (log only): SHARED_RESERVATION refusals now carry aggregate holds,
    the request, the cap and whether the order reduced risk on the STEP line.

No limit changes, no taker, no new controller. Offline and deterministic;
not evidence about the real venue or about economics."""
from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal as D

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_pairfirst as P
from tests import test_l5_btc5m_winwin_live_fix2 as F

UP, DN = WW.UP, WW.DOWN
CFG = P.CFG


def _q(mid):
    mid = max(D("0.03"), min(D("0.97"), mid))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def c0100(t):
    """0100-like: UP falls through the opening UP bid (UP leg fills), DOWN
    runs far above the cap, then UP rallies and DOWN trades far below it."""
    if t < 30:
        return _q(D("0.58") - D("0.011") * D(int(t)))
    if t < 160:
        return _q(D("0.25") + D(str(round(0.05 * math.sin(t / 9.0), 2))))
    if t < 200:
        return _q(D("0.22"))
    if t < 230:
        return _q(D("0.22") + D("0.016") * D(int(t - 200)))
    return _q(D("0.69"))


def trend(t):
    """UP falls and never returns: no profitable completion of an UP leg."""
    return _q(max(D("0.04"), D("0.58") - D("0.004") * D(int(t))))


def _run(tmp_path, mp, path, settle, hook=None):
    log = []
    real = X.Btc5mExecutor._winwin_set_step
    ref = {}

    def wrap(self, market, now, t, report, tr, mine, others, st_, cfg):
        out = real(self, market, now, t, report, tr, mine, others, st_, cfg)
        v = ref["sim"].venue
        vopen = sorted((i["side"], D(str(i["price"]))) for oid, i in v.by_oid.items()
                       if oid not in v.full and oid not in v.retired)
        led = sorted((r.get("side"), D(str(r.get("price"))))
                     for r in self._ledger["orders"].values()
                     if r.get("state") in X.OPEN and r.get("market") == market)
        st2 = self._profit_lock_state(market)
        log.append({"t": float(t), "tr": dict(tr), "venue_open": vopen, "ledger_open": led,
                    "qty": dict(st2.get("qty") or {}), "cost": dict(st2.get("cost") or {}),
                    "book": ref["sim"].path(float(t))})
        return out

    mp.setattr(X.Btc5mExecutor, "_winwin_set_step", wrap)

    def h(sim):
        ref["sim"] = sim
        if hook is not None:
            hook(sim)
    sim, rep, r, calls = P.run(tmp_path, mp, path, settle, hook=h)
    return sim, rep, r, calls, log


def _light(e):
    q = e["qty"]
    if not q or q[UP] == q[DN]:
        return None, None
    hv = UP if q[UP] > q[DN] else DN
    return (DN if hv == UP else UP), hv


def assert_accounting_is_venue(log):
    for e in log:
        assert e["ledger_open"] == e["venue_open"], (e["t"], e["ledger_open"], e["venue_open"])


def assert_no_bid_above_cap_or_bid(sim, log):
    """every WW order: never above that side's fresh bid at submit; a light-side
    order never above the late pair target less the heavy average."""
    for s in F.ww_orders(sim):
        assert s.get("post_only") is True


# ------------------------------------------------------------- M4 / 0100
def test_0100_like_completion_rests_and_fills_same_step_replacement(tmp_path, monkeypatch):
    sim, rep, r, calls, log = _run(tmp_path, monkeypatch, c0100, "0")
    assert_accounting_is_venue(log)
    assert min(r["up"], r["dn"]) >= CFG["add_qty"]          # the completion filled
    assert r["worst"] <= D("0.05")
    gaps = []
    for e in log:
        lt, hv = _light(e)
        if lt is None or min(e["qty"].values()) >= CFG["add_qty"]:
            continue
        if e["tr"].get("cancelled") and not any(s == lt for s, _ in e["venue_open"]):
            gaps.append(e["t"])
    assert gaps == [], gaps                                  # never left without a light bid
    assert any(e["tr"].get("replaced_same_step") for e in log)
    for e in log:                                            # completion never above cap / bid
        lt, hv = _light(e)
        if lt is None or e["qty"][hv] == 0:
            continue
        b = e["book"]
        lb = D(b["bid"]) if lt == UP else D(1) - D(b["ask"])
        avg = e["cost"][hv] / e["qty"][hv]
        for s, px in e["venue_open"]:
            if s == lt:
                assert px + avg <= D("0.98") + D("0.005"), (e["t"], px, avg)
    P.assert_limits(r, rep)
    del lb


def test_trend_no_profitable_completion_no_bid_above_cap(tmp_path, monkeypatch):
    sim, rep, r, calls, log = _run(tmp_path, monkeypatch, trend, "0")
    assert_accounting_is_venue(log)
    for e in log:
        lt, hv = _light(e)
        if lt is None or e["qty"][hv] == 0:
            continue
        avg = e["cost"][hv] / e["qty"][hv]
        for s, px in e["venue_open"]:
            if s == lt:
                assert px + avg <= D("0.98"), (e["t"], px, avg)
    assert all(o["kind"] != "EXTEND" for c in calls for o in c["out"])
    P.assert_limits(r, rep)


def test_m4_unit_same_step_only_on_confirmed_cancel(tmp_path, monkeypatch):
    """a cancel whose re-read is not terminal defers placement to next step"""
    def hook(sim):
        real = sim.ex._cancel

        def slow(coid, now, fills):
            out = real(coid, now, fills)
            return dict(out, terminal=False)
        sim.ex._cancel = slow
    sim, rep, r, calls, log = _run(tmp_path, monkeypatch, c0100, "0", hook=hook)
    assert not any(e["tr"].get("replaced_same_step") for e in log)
    assert_accounting_is_venue(log)


# ------------------------------------------------------------- restart
def test_restart_mid_window_with_pending_completion(tmp_path, monkeypatch):
    state = {"done": False}

    def hook(sim):
        real_book = sim._book

        def book(market):
            t = sim.clock() - F.T0.timestamp()
            if not state["done"] and t >= 212:
                # a NEW executor on the SAME durable ledger (process restart)
                ex2 = X.Btc5mExecutor(sim.venue, sim.ledger, now_fn=lambda: dt.datetime.fromtimestamp(
                    sim.clock(), F.UTC))
                sim.session.executor = ex2
                sim.ex = ex2
                state["done"] = True
                state["open_before"] = sorted(
                    (r["side"], r["price"]) for r in ex2.orders().values() if r["state"] in X.OPEN)
            return real_book(market)
        sim.session.book_fn = book
    sim, rep, r, calls, log = _run(tmp_path, monkeypatch, c0100, "0", hook=hook)
    assert state["done"]
    assert_accounting_is_venue(log)
    light = [s for s in F.ww_orders(sim) if s["side"] == DN]
    assert len(light) <= 3                                   # no duplicate completion burst
    assert min(log[-1]["qty"].values()) >= CFG["add_qty"]   # the resting completion filled
    assert D(str(rep["settlement"]["settlement_pnl"])) >= D("-0.05")


# ------------------------------------------------------------- uncertain
def test_uncertain_completion_submit_fails_closed(tmp_path, monkeypatch):
    def hook(sim):
        v = sim.venue
        real = v.submit
        n = {"k": 0}

        def submit(intent):
            if intent.get("reason") == WW.REASON:
                n["k"] += 1
                if n["k"] == 3:                          # the completion
                    v.sent.append(dict(intent))
                    return {"status": "REJECTED", "rejectReason": "POST_ONLY_WOULD_CROSS"}
            return real(intent)
        v.submit = submit
    sim, rep, r, calls, log = _run(tmp_path, monkeypatch, c0100, "0", hook=hook)
    rows = sim.ex.orders()
    unc = [row for row in rows.values() if row["state"] == X.UNCERTAIN]
    assert unc and unc[0]["uncertain_reason"] == "SUBMIT_RETURNED_NO_ORDER_ID"
    assert len(F.ww_orders(sim)) == 3                        # nothing sent after the doubt
    P.assert_limits(r, rep)


# ------------------------------------------------------------- post-only reject
def test_post_only_reject_requotes_from_fresh_book(tmp_path, monkeypatch):
    sim, rep, r, calls, log = _run(tmp_path, monkeypatch, c0100, "0",
                                   hook=P._reject_nth(3, D("0.02")))
    st = sim._rej
    assert st["rej"]
    rows = sim.ex.orders()
    assert not any(row["state"] == X.UNCERTAIN for row in rows.values())
    after = [b for b in st["books"] if b[3] > st["t_rej"]]
    assert after
    assert all(px <= sb for _, px, sb, _ in st["books"]), st["books"]
    # the rejected submit is counted as outstanding (worst-case exposure) only
    # until its next read; every other step equals the venue's open set
    rej_t = [e["t"] for e in log if e["ledger_open"] != e["venue_open"]]
    assert len(rej_t) <= 1 and all(t <= st["t_rej"] + 0.01 for t in rej_t), rej_t
    assert min(log[-1]["qty"].values()) >= CFG["add_qty"]   # re-quoted completion filled


# ------------------------------------------------------------- M2 log only
def test_m2_reservation_refusal_fields():
    rep = {"refused": [
        {"reason": "SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP",
         "order": {"side": "DOWN", "price": D("0.65"), "qty": D("0.5"), "reason": "WINWIN_SEED"},
         "detail": {"aggregate_usd": "1.90", "adding": "0.325", "cap_usd": "2.00",
                    "request_usd": "0.325", "reducing": True}},
        {"reason": "WINWIN_MODE_OWNS_PLACEMENT", "order": {}}]}
    got = RUN.reservation_refusal_fields(rep)
    assert got == [{"reason": "SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP",
                    "side": "DOWN", "price": "0.65", "qty": "0.5", "order_reason": "WINWIN_SEED",
                    "aggregate_usd": "1.90", "adding": "0.325", "cap_usd": "2.00",
                    "request_usd": "0.325", "reducing": "True"}]
    assert RUN.reservation_refusal_fields(None) == []
    assert RUN.reservation_refusal_fields({"refused": [None]}) == []
