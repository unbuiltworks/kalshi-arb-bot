"""Variant D' (COMPLETION_REPLAN): whole-position completion with
cancel-confirm-reconcile-replan of a conflicting light-side resting order.

Recorded states: the 21 ACTIONABLE completion steps of 2026-12-04 (0335z,
0415z, 1505z, 1525z) from the first-fill study, section 9 (controller view:
venue fills before the step, light-side resting orders live at the step,
decision book and depth_at_decision). Prices are YES-quoted.
"""
from decimal import Decimal as D

import pytest

from src import l5_whole_position as WP
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as E

UP, DN = WP.UP, WP.DOWN
MARGIN = D("0.0005")

#: (window, t_s, up_qty, up_cost, dn_qty, dn_cost, yes_bid, yes_ask,
#:  bid_shares, ask_shares, light-side resting [(side, px, qty)])
ROWS = [
    ("0335z", 110.02, "0.21", "0.1133", "0.17", "0.0692", "0.3800", "0.3900", "1098.1000", "10.0000", [["DOWN", "0.42", "0.04"]]),
    ("0415z", 96.47, "0.15", "0.0575", "0.11", "0.0614", "0.2900", "0.3000", "1050.0000", "186.0000", [["DOWN", "0.57", "0.04"]]),
    ("0415z", 112.15, "0.15", "0.0575", "0.11", "0.0614", "0.2900", "0.3000", "38.0200", "1243.8900", [["DOWN", "0.57", "0.04"]]),
    ("1505z", 90.11, "0.2", "0.0499", "0.22", "0.1635", "0.2100", "0.2200", "1525.6900", "0.5700", [["UP", "0.21", "0.02"]]),
    ("1505z", 95.26, "0.2", "0.0499", "0.22", "0.1635", "0.2700", "0.2800", "98.2100", "1074.1800", [["UP", "0.21", "0.02"]]),
    ("1505z", 100.41, "0.2", "0.0499", "0.22", "0.1635", "0.2500", "0.2600", "440.8600", "133.0600", [["UP", "0.21", "0.02"]]),
    ("1505z", 130.18, "0.3", "0.0733", "0.24", "0.1785", "0.2800", "0.2900", "1130.0000", "11.1300", [["DOWN", "0.71", "0.06"]]),
    ("1505z", 158.07, "0.3", "0.0733", "0.32", "0.2357", "0.1800", "0.1900", "173.3400", "1086.0000", []),
    ("1525z", 85.74, "0.18", "0.063", "0.14", "0.0853", "0.3000", "0.3100", "93.4100", "350.0000", [["DOWN", "0.61", "0.04"]]),
    ("1525z", 90.91, "0.18", "0.063", "0.14", "0.0853", "0.3000", "0.3100", "1188.1500", "88.0000", [["DOWN", "0.61", "0.04"]]),
    ("1525z", 108.4, "0.18", "0.063", "0.21", "0.1277", "0.4500", "0.4600", "10.0100", "388.3500", [["UP", "0.35", "0.03"]]),
    ("1525z", 113.54, "0.18", "0.063", "0.21", "0.1277", "0.4300", "0.4400", "10.7900", "1166.2600", [["UP", "0.35", "0.03"]]),
    ("1525z", 118.69, "0.18", "0.063", "0.21", "0.1277", "0.5400", "0.5500", "7.0100", "1187.0000", [["UP", "0.35", "0.03"]]),
    ("1525z", 128.95, "0.18", "0.063", "0.21", "0.1277", "0.5600", "0.5700", "6.6300", "1171.3700", [["UP", "0.35", "0.03"]]),
    ("1525z", 134.08, "0.18", "0.063", "0.21", "0.1277", "0.5100", "0.5200", "865.6300", "80.0000", [["UP", "0.35", "0.03"]]),
    ("1525z", 139.21, "0.18", "0.063", "0.21", "0.1277", "0.4400", "0.4500", "137.0000", "1023.8800", [["UP", "0.35", "0.03"]]),
    ("1525z", 154.66, "0.18", "0.063", "0.21", "0.1277", "0.4400", "0.4500", "10.0000", "407.6100", [["UP", "0.35", "0.03"]]),
    ("1525z", 159.8, "0.18", "0.063", "0.21", "0.1277", "0.5700", "0.5800", "1028.8800", "943.8300", [["UP", "0.35", "0.03"]]),
    ("1525z", 231.96, "0.18", "0.063", "0.21", "0.1277", "0.4700", "0.5000", "350.0000", "1138.4900", [["UP", "0.35", "0.03"]]),
    ("1525z", 237.1, "0.18", "0.063", "0.21", "0.1277", "0.5400", "0.5700", "1050.0000", "95.0000", [["UP", "0.35", "0.03"]]),
    ("1525z", 242.24, "0.18", "0.063", "0.21", "0.1277", "0.6000", "0.6200", "51.8400", "350.0000", [["UP", "0.35", "0.03"]]),
]


#: recorded steps D' does NOT act on: 1525z 15:29:02 (not win/win at any
#: coefficient) and 1505z 15:06:35 (+0.0006 at 0.095 and the touch, but
#: below the margin at the executor's 0.11 floor plus 1 tick). 1505z is
#: still captured at 15:06:30, 15:06:40 and 15:07:10.
NOT_ADMITTED = {("1525z", 242.24), ("1505z", 95.26)}


def _state(row):
    w, t, u, cu, d, cd, b, a, bs, as_, rest = row
    inv = {UP: (D(u), D(cu)), DN: (D(d), D(cd))}
    book = {"bid": D(b), "ask": D(a), "bid_shares": D(bs),
            "ask_shares": D(as_), "age_s": 0.05}
    resting = [{"id": "R%d" % i, "side": s, "price": D(p), "qty": D(q),
                "reason": "STRADDLE_COMPLETION"}
               for i, (s, p, q) in enumerate(rest)]
    return w, float(t), inv, book, resting


P = C.Params(taker_completion_only=True)


def _apply(inv, resting, book, t, md=WP.COMPLETION_REPLAN, pend=(),
           orders=()):
    legacy = {"action": "X", "why": "LEGACY", "orders": list(orders)}
    return WP.apply(legacy, md=md, inv=inv, resting=list(resting),
                    pend=list(pend), book=book, t_s=t, params=P)


def _places(out):
    return [o for o in out["orders"] if o.get("op") == "PLACE"]


def _pos(inv):
    return {s: {"qty": str(inv[s][0]), "cost": str(inv[s][1])} for s in WP.SIDES}


def _exec_fault(o, inv):
    """The executor's crossing check, with the held leg read as its ledger
    would give it (opposite side's qty, its average as the basis)."""
    opp = DN if o["side"] == UP else UP
    q, c = inv[opp]
    return E.completion_taker_fault(o, q, c / q, D("0"), position=_pos(inv))


def _after(inv, side, px, qty, coef=D("0.11")):
    k = px + WP.taker_fee(px, coef)
    return WP.payoffs(inv, [(side, k, qty)])


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(WP.EXEC_FEE_FLOOR_ENV, raising=False)
    monkeypatch.delenv(WP.MIN_MARGIN_ENV, raising=False)
    monkeypatch.setenv(WP.MODE_ENV, WP.COMPLETION_REPLAN)
    monkeypatch.setenv(E.TAKER_FEE_COEF_FLOOR_ENV, "0.11")
    monkeypatch.setenv(E.TAKER_COMPLETION_MAX_USD_ENV, "0.10")
    monkeypatch.delenv(E.TAKER_SLIPPAGE_TICKS_ENV, raising=False)


def test_mode_parses_and_default_is_off(monkeypatch):
    assert WP.mode() == WP.COMPLETION_REPLAN
    monkeypatch.delenv(WP.MODE_ENV)
    assert WP.mode() == WP.OFF


def test_d_as_written_misses_the_resting_blocked_steps():
    """The defect being corrected: D counts the light side's own resting
    legacy maker as possibly filling together with the taker."""
    missed = 0
    for row in ROWS:
        _, t, inv, book, rest = _state(row)
        if not rest:
            continue
        out = _apply(inv, rest, book, t, md=WP.COMPLETION_ONLY)
        if not any(not o["post_only"] for o in _places(out)):
            missed += 1
    assert missed == sum(1 for r in ROWS if r[-1])


@pytest.mark.parametrize("row", ROWS, ids=lambda r: "%s-t%s" % (r[0], r[1]))
def test_recorded_actionable_step_cancel_then_complete(row):
    w, t, inv, book, rest = _state(row)
    s1 = _apply(inv, rest, book, t)
    if not rest:
        # nothing conflicting: the taker goes straight away (1505z 15:07:38)
        tk = [o for o in _places(s1) if not o["post_only"]]
        assert len(tk) == 1
        return
    if (w, t) in NOT_ADMITTED:
        # not win/win even with the resting order gone, at the executor's
        # 0.11 fee floor and 1-tick slippage: no cancel, no taker
        assert not any(o.get("op") == "CANCEL" for o in s1["orders"])
        assert not any(not o["post_only"] for o in _places(s1))
        return
    # STEP 1: cancel the conflicting light-side order, place nothing
    assert s1["why"] == "WHOLE_POSITION_REPLAN_CANCEL_SENT"
    assert _places(s1) == []
    assert [o["id"] for o in s1["orders"] if o["op"] == "CANCEL"] == \
        [o["id"] for o in rest]
    # STEP 2: venue confirmed the cancel with no fill -> replan on fresh book
    s2 = _apply(inv, [], book, t + 5)
    tk = [o for o in _places(s2) if not o["post_only"]]
    assert len(tk) == 1, s2
    o = tk[0]
    assert o["reason"] == "STRADDLE_COMPLETION" and o["price"] * o["qty"] <= D("0.10")
    up, dn = _after(inv, o["side"], o["price"], o["qty"])
    assert up >= MARGIN and dn >= MARGIN           # at the 0.11 executor floor
    assert C._crossing_admitted(o, P)
    # the executor's own whole-position re-check admits it too
    f = _exec_fault(o, inv)
    assert f is None, f


def test_cancellation_latency_holds_without_resending_or_placing():
    _, t, inv, book, rest = _state(ROWS[0])                 # 0335z t110
    s1 = _apply(inv, rest, book, t)
    assert [o["op"] for o in s1["orders"]] == ["CANCEL"]
    legacy = [C._place(UP, D("0.37"), D("0.05"), "STRADDLE_LEG"),
              C._place(DN, D("0.42"), D("0.04"), "STRADDLE_COMPLETION")]
    for n in range(1, 5):     # cancel unconfirmed for 4 steps
        pend = [dict(rest[0], cancel_pending=True)]
        s = _apply(inv, [], book, t + 5 * n, pend=pend, orders=legacy)
        assert s["why"] == "WHOLE_POSITION_REPLAN_AWAIT_CANCEL_CONFIRM"
        assert _places(s) == []                 # nothing while it may fill
        assert not any(o["op"] == "CANCEL" for o in s["orders"])  # no resend
        assert len(s["whole_position"]["replan"]["withheld"]) == 2
    s = _apply(inv, [], book, t + 25, orders=legacy)
    tk = [o for o in _places(s) if not o["post_only"]]
    assert len(tk) == 1 and tk[0]["side"] == DN
    # accumulation resumes exactly as legacy on the other side
    assert legacy[0] in s["orders"]
    assert legacy[1] not in s["orders"]           # replaced by the taker


def test_liquidity_gone_before_the_cross_places_no_taker():
    _, t, inv, book, rest = _state(ROWS[0])                 # buys DOWN
    thin = dict(book, bid_shares=D("0.04"))     # DOWN offer = YES bid size
    s1 = _apply(inv, rest, book, t)
    assert s1["why"] == "WHOLE_POSITION_REPLAN_CANCEL_SENT"
    s2 = _apply(inv, [], thin, t + 5)
    assert not any(not o["post_only"] for o in _places(s2))
    assert s2["whole_position"]["taker"]["why"] in (
        "NO_QTY_UNDER_CAP_OR_DEPTH", "DEPTH_SHORT", "WORST_BELOW_MARGIN")
    # and the hold does not re-arm on a book it could not use
    assert "replan" not in s2["whole_position"]


def test_partial_fill_of_cancelled_order_is_reconciled_before_replan():
    _, t, inv, book, rest = _state(ROWS[0])     # DOWN 0.42 x 0.04 resting
    _apply(inv, rest, book, t)
    part = dict(inv)
    part[DN] = (inv[DN][0] + D("0.02"), inv[DN][1] + D("0.42") * D("0.02"))
    s2 = _apply(part, [], book, t + 5)
    tk = [o for o in _places(s2) if not o["post_only"]]
    full = [o for o in _places(_apply(inv, [], book, t + 5)) if not o["post_only"]]
    assert len(tk) == 1 and tk[0]["qty"] < full[0]["qty"]
    up, dn = _after(part, tk[0]["side"], tk[0]["price"], tk[0]["qty"])
    assert min(up, dn) >= MARGIN


def test_late_full_fill_of_cancelled_order_no_double_completion():
    _, t, inv, book, rest = _state(ROWS[0])
    _apply(inv, rest, book, t)
    done = dict(inv)
    done[DN] = (inv[DN][0] + D("0.04"), inv[DN][1] + D("0.42") * D("0.04"))
    assert min(WP.payoffs(done)) >= MARGIN       # the maker completed it
    leg = C._place(UP, D("0.37"), D("0.05"), "STRADDLE_LEG")
    s2 = _apply(done, [], book, t + 5, orders=[leg])
    assert not any(not o["post_only"] for o in _places(s2))
    assert s2["whole_position"]["completion"] is None
    assert _places(s2) == [leg]                  # accumulation continues


def test_fee_floor_borderline_1525z_t91():
    row = next(r for r in ROWS if r[0] == "1525z" and r[1] == 90.91)
    _, t, inv, book, rest = _state(row)
    _apply(inv, rest, book, t)
    s2 = _apply(inv, [], book, t + 5)
    o = [o for o in _places(s2) if not o["post_only"]][0]
    # DOWN offer 0.70 (1 - YES bid 0.30) + the executor's 1-tick slippage
    assert o["side"] == DN and o["price"] == D("0.71")
    assert min(_after(inv, DN, o["price"], o["qty"], D("0.11"))) >= MARGIN
    # one tick worse (YES bid 0.24 -> DOWN offer 0.76): clears 0.095 but not
    # the 0.11 floor. D' does not plan it; D plans one the executor refuses.
    edge = dict(book, bid=D("0.24"), ask=D("0.25"))
    dp = _apply(inv, [], edge, t + 10)
    assert not any(not o["post_only"] for o in _places(dp))
    d = _apply(inv, [], edge, t + 10, md=WP.COMPLETION_ONLY)
    od = [o for o in _places(d) if not o["post_only"]][0]
    assert _exec_fault(od, inv) == "WHOLE_POSITION_NOT_PROFITABLE"


def test_taker_not_granted_means_no_cancel_and_no_taker():
    _, t, inv, book, rest = _state(ROWS[0])
    legacy = {"action": "X", "why": "LEGACY", "orders": []}
    out = WP.apply(legacy, md=WP.COMPLETION_REPLAN, inv=inv, resting=rest,
                   pend=[], book=book, t_s=t, params=C.Params())
    assert not any(o.get("op") == "CANCEL" for o in out["orders"])
    assert not any(not o["post_only"] for o in _places(out))


def test_win_win_position_is_left_to_legacy_accumulation():
    win = {UP: (D("0.32"), D("0.0761")), DN: (D("0.32"), D("0.2357"))}
    book = {"bid": D("0.24"), "ask": D("0.25"), "bid_shares": D("162"),
            "ask_shares": D("1050"), "age_s": 0.01}
    leg = C._place(UP, D("0.23"), D("0.06"), "STRADDLE_LEG")
    rest = [{"id": "R0", "side": UP, "price": D("0.20"), "qty": D("0.05"),
             "reason": "STRADDLE_LEG"}]
    out = _apply(win, rest, book, 120.0, orders=[leg])
    assert out["orders"] == [leg]
    assert out["whole_position"]["completion"] is None


def test_decide_integration_cancel_pending_is_counted(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    _, t, inv, book, rest = _state(ROWS[0])
    kw = dict(book={"bid": str(book["bid"]), "ask": str(book["ask"]),
                    "age_s": 0.1, "bid_shares": str(book["bid_shares"]),
                    "ask_shares": str(book["ask_shares"])},
              t_in_window_s=t,
              inventory={s: {"qty": str(inv[s][0]), "cost": str(inv[s][1])}
                         for s in WP.SIDES},
              params=C.Params(taker_completion_only=True))
    r0 = [{"id": "R0", "side": DN, "price": "0.42", "qty": "0.04",
           "age_s": 5.0, "reason": "STRADDLE_COMPLETION",
           "cancel_pending": True}]
    out = C.decide(resting=r0, **kw)
    assert not any(o.get("op") == "PLACE" and o.get("post_only") is False
                   for o in out.get("orders", []))


def test_executor_mirrors_do_not_drift():
    assert WP.EXEC_FEE_FLOOR_ENV == E.TAKER_FEE_COEF_FLOOR_ENV
    assert WP.EXEC_SLIPPAGE_ENV == E.TAKER_SLIPPAGE_TICKS_ENV
    assert WP.EXEC_SLIPPAGE_DEFAULT == E.TAKER_SLIPPAGE_TICKS_DEFAULT
    assert WP.EXEC_SLIPPAGE_CEILING == E.TAKER_SLIPPAGE_TICKS_CEILING
