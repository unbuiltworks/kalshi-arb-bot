"""Offline Session regressions for an opening fill first seen during cancellation.

The venue, clock and grants are simulated. The real cancel, inventory, pricing,
reservation and transport gates still run. No book movement fabricates fills.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_shared_reservation as RESV
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_first_check import first_check_env
from tests.test_l5_btc5m_winwin_live_fix2 import T0


def _race(tmp_path, heavy="UP", fault=None):
    light = "DOWN" if heavy == "UP" else "UP"
    seen = {"cancel": {}, "reads": [], "books": [], "ioc": []}

    def path(t):
        # Reprice both bids at second 5. The new ask on the empty side is
        # .54 before cancellation and .53 after it. The submitted limit
        # must reflect the second book, with no extra tick of slippage.
        bid = D(".49") if t < 5 else D(".46")
        if seen["cancel"]:
            bid = {"over_cap": D(".32"), "partial_fee": D(".43")}.get(fault, D(".47"))
        ask = bid + D(".02")
        if heavy == "DOWN":
            bid, ask = 1 - ask, 1 - bid
        # The venue states its fee coefficient: a crossing is refused without it.
        return {"bid": bid, "ask": ask, "age_s": .1, "fee_coefficient": D(".11")}

    def prepare(sim):
        v, ex = sim.venue, sim.ex
        # Bypass only Sim._book's auto-fill rule. The simulated venue
        # itself reports a fill on the cancel of the exact opening order.
        sim.session.book_fn = lambda m: path(sim.clock() - T0.timestamp())
        cancel, read, step = v.cancel, v.order, ex.step
        fresh = sim.session._reread_step_book
        sync = ex._resv_sync_after_withdraw

        def cancel_open(oid, market_slug=None):
            if seen.get("t") == 5 and v.by_oid[oid]["post_only"]:
                side = v.by_oid[oid]["side"]
                seen["cancel"][side] = oid
                if side == heavy or fault == "both_fill":
                    v.fill_on_cancel.add(oid)
                elif fault == "sibling":
                    v.fill(oid, D(".10"))
                elif fault == "pending":
                    v.lag[oid] = 1
                elif fault == "read_error":
                    v.read_error[oid] = 1
                elif isinstance(fault, tuple):
                    # This maker remains live even if the cancel response
                    # and subsequent reads appear to indicate otherwise.
                    return {"accepted": False}
                if side == heavy and fault == "revoked":
                    ex._taker_open_granted = lambda now: False
                if side == heavy and fault == "deadline":
                    sim.clock.sleep(116)
            return cancel(oid, market_slug)

        def order(oid):
            if seen.get("t") == 5 and oid in seen["cancel"].values():
                seen["reads"].append(oid)
                if oid == seen["cancel"].get(light) and seen["reads"].count(oid) == 2:
                    if fault == "reconcile_error":
                        v.read_error[oid] = 1
                    if fault == "late_fill":
                        v.fill(oid, D(".10"))
            row = read(oid)
            if (isinstance(fault, tuple) and seen.get("t") == 5
                    and oid == seen["cancel"].get(light)):
                row["state"] = fault[0]
                if fault[1] is None:
                    row.pop("leavesQuantity")
                else:
                    row["leavesQuantity"] = fault[1]
            if not v.by_oid[oid]["post_only"] and D(row["cumQuantity"]):
                fee = ".01" if fault in ("smaller", "partial") else ".02"
                row["commissionNotionalTotalCollected"] = {"value": fee}
            return row

        def sync_after_withdraw(tr):
            if seen.get("t") == 5 and fault == "sync_failed":
                seen["sync_failed"] = True
                return False
            return sync(tr)

        def reread(market):
            book = fresh(market)
            if seen.get("t") == 5:
                seen["books"].append(list(seen["reads"]))
                seen["held_at_refresh"] = RESV.snapshot()
                if fault == "stale":
                    book["age_s"] = X.TAKER_BOOK_MAX_AGE_S + 1
                if fault == "slow":
                    sim.clock.sleep(X.TAKER_BOOK_MAX_AGE_S + 1)
                if fault == "smaller":
                    book["bid_shares"] = book["ask_shares"] = "1.48"
                if fault == "no_depth":
                    book["bid_shares"] = book["ask_shares"] = "0"
            return book

        def traced_step(**kw):
            seen["t"] = kw["t_in_window_s"]
            if seen["t"] == 5 and fault == "sibling":
                # The normal recovery path sees the first fill before it
                # decides to withdraw the opposite resting maker.
                oid, = (k for k, o in v.by_oid.items() if o["side"] == heavy)
                v.fill(oid)
            report = step(**kw)
            if seen["t"] == 5:
                seen["report"] = report
                seen["sent"] = list(v.sent[2:])
            seen["t"] = None
            return report

        v.cancel, v.order = cancel_open, order
        ex.step, ex._resv_sync_after_withdraw = traced_step, sync_after_withdraw
        sim.session._reread_step_book = reread

    def arrival(sim, oid, intent):
        from src import l5_order_body as OB
        wire = OB.from_intent(intent, intent["market"])
        assert wire["tif"] == (OB.TIF_GTC if intent["post_only"] else OB.TIF_IOC)
        assert wire["participateDontInitiate"] is intent["post_only"]
        if intent["post_only"]:
            return
        v = sim.venue
        working = [k for k in v.by_oid if k != oid and k not in v.full and k not in v.retired]
        seen["ioc"].append((seen["t"], len(seen["books"]), working))
        if fault != "miss":
            v.fill(oid, D(".25") if fault == "partial" else None)

    env = first_check_env()
    assert X.resv_gross_loss_split_on(env)
    r = A.run_scenario(env, "opening_cancel_fill", path, workdir=str(tmp_path),
                       conservative=D(1), venue=D(10), prepare=prepare, post_submit=arrival)
    assert not r.get("error") and r["preflight"] == "PASSED", r.get("error")
    assert r["reconcile"]["qty_match"] and len(seen["ioc"]) <= 1
    assert {o["side"] for o in r["orders"][:2] if o["post_only"] and o["t"] == 0} == {heavy, light}
    assert set(seen["cancel"]) == ({light} if fault == "sibling" else {heavy, light})
    report = seen["report"]
    side, qty = (light, ".10") if fault == "sibling" else (heavy, ".50")
    assert any(c["venue_order_id"] == seen["cancel"][side] and c["filled"] == D(qty)
               and c["terminal"] for c in report["cancelled"])
    assert not (report.get("winwin") or {}).get("why", "").startswith("INVENTORY_FIRST_ERROR")
    return r, seen


@pytest.mark.parametrize("heavy", ["UP", "DOWN"])
def test_ordinary_recovery_stops_if_the_empty_side_fills_on_withdrawal(tmp_path, heavy):
    _, seen = _race(tmp_path, heavy, fault="sibling")
    assert seen["sent"] == [] and not seen["ioc"]
    report = seen["report"]
    assert {f["side"]: f["qty"] for f in report["fills"]} == {
        heavy: D(".50"), ("DOWN" if heavy == "UP" else "UP"): D(".10")}
    fallback = report["maker_hybrid"]["fallback"]
    assert fallback["raced_fill"] is True and fallback["outcome"] == "NO_EMPTY_LEG_TO_COVER"


@pytest.mark.parametrize("heavy", ["UP", "DOWN"])
def test_recovery_in_the_cancel_step_reconciles_both_ids_and_reprices(tmp_path, heavy):
    r, seen = _race(tmp_path, heavy)
    assert seen["ioc"] == [(5, 1, [])]
    trace = seen["report"]["opening_cancel_fill"]
    assert trace["first_evaluation"]["outcome"] == "FLAT" and trace["outcome"] == "FILLED"
    assert trace["resv_sync_after_withdraw"] is True
    held = seen["held_at_refresh"]
    assert held["ok"] and held["usd"] == D(".24")
    cid, = held["holds"]
    assert cid == next(c["id"] for c in seen["report"]["cancelled"] if c["side"] == heavy)
    assert D(trace["withdrawn_reconciled"][cid]) == D(".50")
    for oid in seen["cancel"].values():
        assert seen["books"][0].count(oid) >= 2  # cancel confirmation and terminal reconciliation
    order, = seen["sent"]
    assert order["reason"] == X.TAKER_OPEN_COMPLETE_REASON and order["post_only"] is False
    assert order["side"] != heavy and D(order["qty"]) == D(".50") and D(order["price"]) == D(".53")
    assert r["recovery_check"]["ok"]
    assert D(r["reconcile"]["fees_usd"]) == D(".02")
    assert all(D(r["reconcile"]["payoff_if_" + side + "_usd"]) == D("-.025")
               for side in ("up", "down"))


@pytest.mark.parametrize("fault", [
    "pending", "read_error", "reconcile_error", "sync_failed", "stale", "slow",
    "no_depth", "over_cap", "both_fill", "late_fill", "revoked", "deadline",
])
def test_no_recovery_from_an_unproven_or_ineligible_cancel_state(tmp_path, fault):
    _, seen = _race(tmp_path, fault=fault)
    assert seen["sent"] == [], (fault, seen["sent"])
    outcome = seen["report"]["opening_cancel_fill"]["outcome"]
    expected = {"pending": "OPENING_NOT_CONFIRMED", "read_error": "OPENING_NOT_CONFIRMED",
                "reconcile_error": "WITHDRAWN_NOT_RECONCILED", "sync_failed": "RESERVATION_SYNC_FAILED",
                "stale": "BOOK_STALE_AFTER_WITHDRAW", "slow": "CLOCK_OR_AGE", "deadline": "CLOCK_OR_AGE",
                "both_fill": "NO_EMPTY_LEG_TO_COVER", "late_fill": "NO_EMPTY_LEG_TO_COVER",
                "revoked": "HELD", "no_depth": "NO_CROSS:INSUFFICIENT_HAIRCUT_DEPTH",
                "over_cap": "NO_CROSS:LIGHT_ABOVE_CAP"}
    assert outcome == expected[fault]
    if fault == "pending":
        assert any(not c["terminal"] for c in seen["report"]["cancelled"])
    if fault == "read_error":
        assert any(c.get("read_error") for c in seen["report"]["cancelled"])
    if fault in ("reconcile_error", "late_fill"):
        assert seen["reads"].count(seen["cancel"]["DOWN"]) >= 2
    if fault == "sync_failed":
        assert seen.get("sync_failed") and not seen["books"]
    if fault in ("stale", "slow", "no_depth", "over_cap"):
        assert seen["books"]
    if fault in ("both_fill", "late_fill", "deadline", "revoked", "over_cap"):
        assert not seen["ioc"]
    if fault == "late_fill":
        assert any(f["side"] == "DOWN" and f["qty"] == D(".10") for f in seen["report"]["fills"])


@pytest.mark.parametrize("state,leaves", [
    ("ORDER_STATE_CANCEL_REQUESTED", None),
    ("ORDER_STATE_CANCEL_REJECTED", None),
    ("ORDER_STATE_CANCEL_REJECTED", "0"),
    ("ORDER_STATE_CANCELED", None),
    ("ORDER_STATE_FILLED", "0"),  # contradictory zero cumulative fill
])
def test_ambiguous_cancel_never_frees_a_working_maker(tmp_path, state, leaves):
    _, seen = _race(tmp_path, fault=(state, leaves))
    assert not seen["sent"]
    assert all(not working for _, _, working in seen["ioc"])
    light, = [c for c in seen["report"]["cancelled"] if c["side"] == "DOWN"]
    assert not light["terminal"] and light["state"] == X.UNCERTAIN
    assert light["read_error"] == "FIRST_CHECK:TERMINAL_UNCONFIRMED"


@pytest.mark.parametrize("fault,requested,filled,net", [
    ("miss", ".50", "0", "-.24"),
    ("partial", ".50", ".25", "-.1325"),
    ("smaller", ".37", ".37", "-.0761"),
])
def test_incomplete_recovery_consumes_the_only_attempt(tmp_path, fault, requested, filled, net):
    # At .53 the haircut leaves depth to buy .37 x .53, paying .01
    # in commission. Even a full fill of this smaller IOC leaves .13 open.
    r, seen = _race(tmp_path, fault=fault)
    assert seen["ioc"] == [(5, 1, [])]
    order, = seen["sent"]
    assert D(order["qty"]) == D(requested)
    assert r["recovery_check"]["attempts"] == 1 and not r["recovery_check"]["ok"]
    assert D(r["reconcile"]["rows_qty"]["DOWN"]) == D(filled)
    assert D(r["reconcile"]["payoff_if_down_usd"]) == D(net)

def test_partial_execution_can_break_the_per_contract_bound(tmp_path):
    # .37 at .57 would pass (.48 + .57 - 1 + .01/.37 < .08).
    # A .20 fill charged .01 under nearest-cent rounding loses .10 per share.
    _, seen = _race(tmp_path, fault="partial_fee")
    assert not seen["sent"]
    assert seen["report"]["opening_cancel_fill"]["outcome"] == "NO_CROSS:FIRST_CHECK_PARTIAL_FEE"
