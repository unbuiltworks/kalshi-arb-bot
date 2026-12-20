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
             sync=True, depth="400", spent="0", grant=True, reverse=False):
    cfg = dict(seed_open_recovery=True, pair_ceiling=D("1.15"),
               fallback_pair_cap=D("1.15"), fallback_max_loss_usd=D(".04"),
               fee_coef_floor=D(".11"), fb_move_ticks=20, fb_wait_s=30,
               fallback_deadline_s=210, fallback_retries=1)
    env = {X.RESV_GROSS_LOSS_SPLIT_ENV: "ON", X.TAKER_SLIPPAGE_TICKS_ENV: "0",
           X.WW_OPEN_TAKER_FEE_ROUNDING_ENV: "VENUE",
           TO.PER_CONTRACT_LOSS_ENV: "0.08", MH.FB_LOCKIN_TRIGGER_ENV: threshold}
    if switch is not None:
        env["L5_BTC5M_FB_LOCKIN_RECHECK"] = switch

    def book(offer, size, seconds):
        ask = 1 - D(offer) + D(".01") if reverse else D(offer)
        return dict(bid=ask-D(".01"), ask=ask, age_s=seconds,
                    bid_shares=D(size), ask_shares=D(size))

    ex = Mock()
    ex._ww_preopen_bids = None
    ex.max_live_orders = 2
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
    ex._recovery_spent.return_value = dict(spent_usd=D(spent), working_light_qty=D(0))
    ex._reservation_cap.return_value = (D(2), None)
    ex._scaled_loss_fault.return_value = None
    ex._resv_legs_fee.return_value = D(".01")
    ex._resv_replacing_total.side_effect = lambda usd, add, skip: usd+add
    ex._recovery_gross_cap.return_value = D(2)
    h, light = ("UP", "DOWN") if reverse else ("DOWN", "UP")
    rows = {"a": dict(side=h, state=X.FILLED, reason=WW.REASON, open_pair=True,
                      filled_qty=".5", mh_first_fill_t="27"),
            "b": dict(side=light, state=X.LIVE, reason=WW.REASON, open_pair=True,
                      qty=".5", price=".60", filled_qty="0")}
    ex._ledger = {"orders": rows}
    ex._taker_open_rows.return_value = list(rows.items())
    ex.live_orders.side_effect = lambda: [r for r in rows.values() if r["state"] in X.OPEN]

    def inventory(market):
        q = D(rows["b"]["filled_qty"])
        return {h: dict(qty=D(".5"), cost=D(heavy)*D(".5")),
                light: dict(qty=q, cost=q*D(".60"))}

    def state(market):
        inv = inventory(market)
        return dict(ok=True, qty={k: v["qty"] for k,v in inv.items()},
                    cost={k: v["cost"] for k,v in inv.items()}, pending=[])

    def read(key, fills):
        assert key == "b"
        rows[key].update(state=X.CANCELLED, filled_qty=race)
        return dict(ok=read_ok, terminal=True)

    ex.inventory.side_effect = inventory
    ex._profit_lock_state.side_effect = state
    ex._cancel.return_value = {"terminal": terminal}
    ex._read.side_effect = read
    report = dict(fills=[], cancelled=[], refused=[])
    with patch.dict(os.environ, env, clear=True), patch.object(
            X, "ww_open_taker_cfg", return_value=cfg), patch.object(
            X.RESV, "aggregate", return_value=dict(ok=True, usd=D("0"))):
        trace = X.Btc5mExecutor._mh_fallback_step(ex, "fixture", None, "28", report)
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
