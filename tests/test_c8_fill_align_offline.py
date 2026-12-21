"""Matching controls for analysis/l5/btc5m/portfolio/c8_fill_align.py (offline, synthetic orders only)."""
import importlib.util
from decimal import Decimal as D
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "c8a", Path(__file__).resolve().parents[1] / "analysis/l5/btc5m/portfolio/c8_fill_align.py")
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)


def test_repeated_same_side_same_price_orders_take_fills_in_time_order():
    placed = [[10, "UP", "0.20", "0.12"], [50, "UP", "0.20", "0.12"], [90, "UP", "0.20", "0.12"]]
    fills = [[60, "UP", "0.12", "0.20"]]
    orders = [["UP", "0.20", "0.12", "0", "CANCELED"], ["UP", "0.20", "0.12", "0.12", "FILLED"],
              ["UP", "0.20", "0.12", "0", "CANCELED"]]
    out, left = A.assign(placed, fills, orders)
    assert [o["status"] for o in out] == ["CANCELED", "FILLED", "CANCELED"] and left == 0
    assert [o["t_fill"] for o in out] == [None, 60, None] and out[1]["how"] == "EXACT"


def test_canceled_order_never_consumes_a_later_fill_at_a_lower_price():
    placed = [[10, "UP", "0.30", "0.12"], [40, "UP", "0.26", "0.12"]]
    fills = [[55, "UP", "0.12", "0.26"]]
    orders = [["UP", "0.30", "0.12", "0", "REJECTED"], ["UP", "0.26", "0.12", "0.12", "FILLED"]]
    out, left = A.assign(placed, fills, orders)
    assert out[0]["got"] == 0 and out[0]["t_fill"] is None and out[0]["how"] == "NONE"
    assert out[1]["got"] == D("0.12") and out[1]["how"] == "EXACT" and left == 0


def test_filled_order_without_a_fill_row_is_timing_unknown_not_a_cancel():
    placed = [[10, "DOWN", "0.60", "0.50"]]
    out, left = A.assign(placed, [], [["DOWN", "0.60", "0.50", "0.5", "FILLED"]])
    assert out[0]["status"] == "FILLED" and out[0]["how"] == "NO_FILL_ROW" and out[0]["t_fill"] is None


def test_better_price_fallback_is_bounded_by_the_next_same_side_placement_and_flagged():
    placed = [[10, "UP", "0.79", "0.50"], [30, "UP", "0.72", "0.50"]]
    fills = [[12, "UP", "0.50", "0.75"], [35, "UP", "0.50", "0.72"]]
    orders = [["UP", "0.79", "0.50", "0.5", "FILLED"], ["UP", "0.72", "0.50", "0.5", "FILLED"]]
    out, left = A.assign(placed, fills, orders)
    assert out[0]["how"] == "BETTER_PRICE" and out[0]["t_fill"] == 12 and out[1]["how"] == "EXACT" and left == 0
    out, left = A.assign(placed, [[35, "UP", "0.50", "0.72"]], orders)
    assert out[0]["how"] == "NO_FILL_ROW" and out[1]["t_fill"] == 35     # the later fill is not taken by the first
