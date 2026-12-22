"""Exercise the real fallback decision, fresh-book reconciliation and planner.
The venue boundary is a spy. No claims about actual counterfactual fills.
"""
import os
import unittest
from decimal import Decimal as D
from unittest.mock import Mock, patch

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_taker_open as TO


def exercise(*, switch="ON", threshold="0.00", first=".66", fresh=".66",
             heavy=".29", race="0", age="0", terminal=True, read_ok=True,
             sync=True, depth="400", spent="0", grant=True, reverse=False,
             pct=None, prior=False, minimum=".01", working="0",
             per_contract=".08", risk_fault=None, split=True, wait=30,
             recorded=None, attempts=1, simulated_fill=None, setup=None):
    env = {X.WW_OPEN_TAKER_ENV: "ON", X.WW_OPEN_TAKER_CAP_ENV: "1.15",
           X.WW_OPEN_TAKER_LOSS_ENV: "0.04", X.WW_OPEN_TAKER_WAIT_ENV: str(wait),
           X.WW_OPEN_TAKER_MOVE_ENV: "20", X.WW_OPEN_TAKER_DEADLINE_ENV: "170",
           X.WW_OPEN_TAKER_ORDERS_ENV: str(attempts), "L5_BTC5M_WINWIN_SEED": "ON",
           X.RESV_GROSS_LOSS_SPLIT_ENV: "ON" if split else "OFF", X.TAKER_SLIPPAGE_TICKS_ENV: "0",
           X.WW_OPEN_TAKER_FEE_ROUNDING_ENV: "VENUE",
           TO.PER_CONTRACT_LOSS_ENV: per_contract, MH.FB_LOCKIN_TRIGGER_ENV: threshold}
    if pct is not None:
        env["L5_BTC5M_FB_PROTECT_PCT"] = pct
    if switch is not None:
        env["L5_BTC5M_FB_LOCKIN_RECHECK"] = switch

    def book(offer, size, seconds):
        ask = 1 - D(offer) + D(".01") if reverse else D(offer)
        return dict(bid=ask-D(".01"), ask=ask, age_s=seconds,
                    bid_shares=D(size), ask_shares=D(size))

    ex = Mock()
    ex._ww_preopen_bids = None
    ex.max_live_orders = 2
    ex._mh_min_qty.return_value = D(minimum)
    ex._mh_open_state = X.Btc5mExecutor._mh_open_state.__get__(ex)
    ex._step_book = book(first, "400", "0")
    ex.book_reread_fn.return_value = book(fresh, depth, age)
    ex._winwin_limits.return_value = {}
    ex._taker_open_granted.return_value = grant
    ex._taker_open_probe_ok.return_value = True
    ex._taker_open_residual.return_value = None
    ex.size_scaled.return_value = True
    ex._resv_after_withdraw = X.Btc5mExecutor._resv_after_withdraw.__get__(ex)
    ex._resv_sync_after_withdraw = X.Btc5mExecutor._resv_sync_after_withdraw.__get__(ex)
    ex.sync_reservation.return_value = {"ok": sync}
    ex._recovery_spent.return_value = dict(spent_usd=D(spent), working_light_qty=D(working))
    ex._reservation_cap.return_value = (D(2), None)
    ex._scaled_loss_fault.return_value = risk_fault
    ex._resv_legs_fee.return_value = D(".01")
    ex._resv_replacing_total.side_effect = lambda usd, add, skip: usd+add
    ex._recovery_gross_cap.return_value = D(2)
    h, light = ("UP", "DOWN") if reverse else ("DOWN", "UP")
    rows = {"a": dict(side=h, state=X.FILLED, reason=WW.REASON, open_pair=True,
                      filled_qty=".5", mh_first_fill_t="27"),
            "b": dict(side=light, state=X.LIVE, reason=WW.REASON, open_pair=True,
                      qty=".5", price=".60", filled_qty="0")}
    if prior:
        rows["attempt"] = dict(reason=X.TAKER_OPEN_COMPLETE_REASON, side=light,
                               state=X.CANCELLED, filled_qty="0", mh_fallback={"attempt": 1})
    if prior == "untagged":
        rows["attempt"].pop("mh_fallback")
    when = "28"
    if recorded:
        when, initial, refreshed, *timing = recorded
        ex._step_book = dict(initial)
        ex.book_reread_fn.return_value = dict(refreshed)
        fill_time, ref = timing or ("15.9", ".59")
        rows["a"]["mh_first_fill_t"] = fill_time
        rows["b"].update(price=".54", ww_ref_bid=ref)
    ex._ledger = {"orders": rows}
    ex._taker_open_rows.side_effect = lambda market: list(rows.items())
    ex.live_orders.side_effect = lambda: [r for r in rows.values() if r["state"] in X.OPEN]

    def inventory(market):
        q = D(rows["b"]["filled_qty"])
        extra = rows.get("hedge", {})
        got = D(extra.get("filled_qty", "0"))
        px = D(extra.get("price", "0"))
        fee = TO.recovery_fee(got, px, D(".11"), True)
        return {h: dict(qty=D(".5"), cost=D(heavy)*D(".5")),
                light: dict(qty=q+got, cost=q*D(rows["b"]["price"])+got*px+fee)}

    def state(market):
        inv = inventory(market)
        return dict(ok=True, qty={k: v["qty"] for k,v in inv.items()},
                    cost={k: v["cost"] for k,v in inv.items()}, pending=[])

    def read(key, fills):
        assert key == "b"
        rows[key].update(state=X.CANCELLED, filled_qty=race)
        return dict(ok=read_ok, terminal=True)

    if simulated_fill is not None:
        def place(market, order, now, report):
            fault = X.Btc5mExecutor._mh_fallback_place_fault(ex, market, order, now)
            assert fault is None, fault
            got = D(simulated_fill)
            assert D(0) <= got <= order["qty"]
            rows["hedge"] = dict(order, market=market, venue_order_id="synthetic",
                                 state=X.FILLED if got == order["qty"] else X.CANCELLED,
                                 filled_qty=str(got))
        ex._place.side_effect = place
        ex._taker_open_settle.return_value = []
    ex.inventory.side_effect = inventory
    ex._profit_lock_state.side_effect = state
    ex._cancel.return_value = {"terminal": terminal}
    ex._read.side_effect = read
    report = dict(fills=[], cancelled=[], refused=[])
    now = setup(ex, env) if setup else None
    with patch.dict(os.environ, env, clear=True), patch.object(
            X.RESV, "aggregate", return_value=dict(ok=True, usd=D("0"))):
        ex.recovery_pending = X.Btc5mExecutor._open_recovery_pending(ex, "fixture", D(when))
        trace = X.Btc5mExecutor._mh_fallback_step(ex, "fixture", now, when, report)
        if simulated_fill is not None:
            ex.followup = X.Btc5mExecutor._mh_fallback_step(
                ex, "fixture", None, "65", dict(fills=[], cancelled=[], refused=[]))
    return trace, ex


class TestRecheck(unittest.TestCase):
    def test_baseline_and_disabled(self):
        for switch in (None, "OFF", "yes"):
            trace, ex = exercise(switch=switch)
            self.assertEqual(trace["outcome"], "HANDED_OVER_AFTER_CANCEL:TRIGGER_LAPSED", trace)
            ex._place.assert_not_called()

    def test_recheck_uses_new_book(self):
        trace, ex = exercise(fresh=".65")
        self.assertTrue(trace["trigger_after_withdraw"], trace)
        ex._place.assert_called_once()
        self.assertEqual(ex._place.call_args.args[1]["price"], D(".65"))

    def test_race(self):
        trace, ex = exercise(race=".20", fresh=".63")
        self.assertTrue(trace.get("trigger_after_withdraw"), trace)
        self.assertEqual(ex._place.call_args.args[1]["qty"], D(".30"))

    def test_no_cross(self):
        for case in (dict(fresh=".72"), dict(race=".5"), dict(age="99"),
                     dict(age="NaN"), dict(terminal=False), dict(read_ok=False),
                     dict(sync=False), dict(depth="0"), dict(grant=False),
                     dict(threshold=""), dict(threshold=".08", fresh=".80")):
            with self.subTest(case=case):
                trace, ex = exercise(**case)
                self.assertFalse(ex._place.called, trace)

    def test_affordable_is_distinct_from_break_even(self):
        for heavy, offer, reverse in [(".25", ".79", False), (".29", ".72", True)]:
            args = dict(heavy=heavy, first=offer, fresh=offer, reverse=reverse)
            trace, ex = exercise(**args)
            self.assertEqual(trace["outcome"], "WAITING_MAKER", trace)
            ex._cancel.assert_not_called()
            trace, ex = exercise(**args, threshold=".08")
            self.assertTrue(ex._place.called, trace)
            self.assertEqual(ex._place.call_args.args[1]["side"], "DOWN" if reverse else "UP")
            trace, ex = exercise(**args, threshold=".08", spent=".04")
            self.assertFalse(ex._place.called, trace)

    def test_wait_preserved_for_profitable_maker_example(self):
        trace, ex = exercise(heavy=".35", first=".67", fresh=".67")
        self.assertEqual(trace["outcome"], "WAITING_MAKER")
        ex._cancel.assert_not_called()
        trace, ex = exercise(heavy=".35", first=".67", fresh=".67", threshold=".08")
        self.assertTrue(ex._place.called, trace)

    def test_post_cancel_move_cannot_use_old_affordable_price(self):
        trace, ex = exercise(heavy=".29", first=".72", fresh=".80",
                             reverse=True, threshold=".08")
        self.assertEqual(trace["lockin_after_withdraw"]["plan_reason"],
                         "LOSS_ABOVE_PER_CONTRACT")
        ex._place.assert_not_called()

    def test_display_rounding_must_not_enable_cross(self):
        # .29 + .71 - 1 + .11*.71*.29 = .022649, displayed as .0226.
        trace, ex = exercise(first=".70", fresh=".71", threshold=".0226")
        self.assertEqual(trace["lockin_after_withdraw"]["why"], "EXACT_LOCKIN_NOT_MET")
        ex._place.assert_not_called()


class TestPartialProtection(unittest.TestCase):
    def test_residual_maker_on_both_sides(self):
        for heavy, first, rev in [(".25", ".79", False), (".29", ".72", True)]:
            for pct, size in [("25", ".12"), ("50", ".25"), ("75", ".37")]:
                with self.subTest(heavy=heavy, pct=pct):
                    trace, ex = exercise(heavy=heavy, first=first, fresh=first,
                                         reverse=rev, pct=pct)
                    self.assertTrue(trace["eval"].get("by_partial_protection"), trace)
                    ex._place.assert_called_once()
                    order = ex._place.call_args.args[1]
                    h, light = ("UP", "DOWN") if rev else ("DOWN", "UP")
                    self.assertEqual((order["side"], order["qty"]), (light, D(size)))
                    self.assertFalse(trace["hold_maker"])
                    # Conditional on that taker filling. The seed may propose a
                    # residual maker, which is not assumed to have filled.
                    fee = D(trace["plan"]["fee"])
                    cfg = dict(WW.DEFAULTS, phased=D(2), two_sided_open=D(1), seed_qty=D(".5"))
                    orders, _ = WW.propose_set(
                        qty={h: D(".5"), light: D(size)},
                        cost={h: D(heavy)/2, light: D(size)*D(first)+fee},
                        pending=[], fills=[], book=ex._step_book, t_in_window_s=32, cfg=cfg)
                    self.assertEqual(len(orders), 1)
                    self.assertTrue(orders[0]["post_only"])
                    self.assertEqual(orders[0]["side"], light)
                    self.assertEqual(orders[0]["qty"], D(".5")-D(size))

    def test_zero_fill_ledger_row_suppresses_repeat(self):
        trace, ex = exercise(pct="50", first=".72", prior=True, attempts=2)
        self.assertEqual(trace["outcome"], "WAITING_MAKER")
        ex._cancel.assert_not_called()
        ex._place.assert_not_called()

    def test_partial_race_recomputes_fraction(self):
        trace, ex = exercise(pct="50", first=".72", fresh=".71", race=".20")
        self.assertEqual(ex._place.call_args.args[1]["qty"], D(".15"))
        self.assertEqual(trace["protection_after_withdraw"]["qty"], "0.15")

    def test_full_recovery_still_has_priority(self):
        for args in (dict(threshold=".08"), dict(wait=0)):
            trace, ex = exercise(pct="25", first=".72", fresh=".72", **args)
            self.assertNotIn("by_partial_protection", trace["eval"])
            self.assertEqual(ex._place.call_args.args[1]["qty"], D(".5"))

    def test_invalid_mode_and_ineligible_never_cancel(self):
        for args in (dict(pct="1"), dict(pct="100"), dict(pct="50.0"),
                     dict(pct="25", minimum=".15"), dict(pct="50", working=".10"),
                     dict(pct="75", risk_fault=("LIMIT",)), dict(pct="50", split=False),
                     dict(pct="50", per_contract="bad"), dict(pct="50", spent=".04")):
            with self.subTest(args=args):
                _, ex = exercise(first=".72", **args)
                ex._cancel.assert_not_called()
                ex._place.assert_not_called()

    def test_refuse_after_cancel(self):
        for args in (dict(race=".50"), dict(fresh=".80"), dict(depth="0"),
                     dict(age="NaN"), dict(age="99"), dict(read_ok=False),
                     dict(sync=False), dict(terminal=False)):
            with self.subTest(args=args):
                trace, ex = exercise(first=".72", pct="50", **args)
                ex._cancel.assert_called_once()
                self.assertFalse(ex._place.called, trace)

    def test_restart_cannot_restore_last_attempt(self):
        for prior in (True, "untagged"):
            with self.subTest(prior=prior):
                tr, ex = exercise(pct="50", prior=prior, wait=0)
                self.assertFalse(ex.recovery_pending)
                self.assertEqual(tr["outcome"], "HANDED_OVER:RETRIES_EXHAUSTED")
                self.assertFalse(tr["hold_maker"])
                ex._place.assert_not_called()

    def test_no_untradeable_residual(self):
        # 75% of .50 rounds to .37. A .20 minimum would strand .13.
        tr, ex = exercise(pct="75", first=".72", minimum=".20")
        self.assertEqual(tr["eval"]["partial_protection"]["why"],
                         "PROTECTION_REMAINDER_BELOW_MIN")
        ex._cancel.assert_not_called()

    def test_no_silent_shrink_on_thin_refresh(self):
        # 0.04 displayed at a 25% haircut only supports .01, not .25.
        tr, ex = exercise(pct="50", first=".72", fresh=".72", depth=".04")
        self.assertEqual(tr["protection_after_withdraw"]["why"],
                         "PROTECTION_TARGET_UNAVAILABLE")
        ex._place.assert_not_called()

    def test_single_attempt_hands_actual_remainder_back_to_maker(self):
        for got, outcome in ((".25", "FILLED"), (".10", "PARTIAL"), ("0", "NONE")):
            with self.subTest(got=got):
                tr, ex = exercise(pct="50", heavy=".25", first=".79", fresh=".79",
                                  simulated_fill=got)
                self.assertEqual(tr["outcome"], outcome)
                self.assertEqual(tr["plan"]["taker_attempts_after_send"], 0)
                self.assertEqual(D(tr["plan"]["maker_residual_if_filled"]), D(".25"))
                ex._place.assert_called_once()
                self.assertEqual(ex.followup["outcome"], "HANDED_OVER:RETRIES_EXHAUSTED")
                self.assertFalse(ex.followup["hold_maker"])
                st = ex._profit_lock_state("fixture")
                orders, _ = WW.propose_set(
                    qty=st["qty"], cost=st["cost"], pending=[], fills=[],
                    book=ex._step_book, t_in_window_s=65,
                    cfg=dict(WW.DEFAULTS, phased=D(2), two_sided_open=D(1), seed_qty=D(".5")))
                self.assertEqual(len(orders), 1)
                self.assertEqual(orders[0]["side"], "UP")
                self.assertTrue(orders[0]["post_only"])
                self.assertEqual(orders[0]["qty"], D(".50")-D(got))
