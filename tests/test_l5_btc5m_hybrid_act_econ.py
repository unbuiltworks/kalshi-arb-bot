"""Unit checks for the offline hybrid economics engine (analysis only)."""
import random
import sys

sys.path[:0] = [".", "analysis/l5/btc5m_hybrid_act", "analysis/l5/calibration",
                "analysis/l5/btc5m_hybrid"]
import econ  # noqa: E402


def test_fee_is_gross_rounded_to_cent():
    assert econ.fee(0.5, 0.05) == 0.0          # 0.095*0.05*0.25 = 0.0012 -> 0.00
    assert econ.fee(0.5, 1.0) == 0.02          # 0.02375 -> 0.02
    assert econ.fee(0.5, 10.0) == 0.24


def test_down_side_is_complement_of_up_book():
    s = econ.sides({"bid": "0.40", "ask": "0.42", "bid_shares": "5", "ask_shares": "7"})
    assert s["UP"] == (0.40, 0.42, 7.0)
    assert s["DOWN"] == (0.58, 0.60, 5.0)


def _rows():
    return [{"t": t, "bid": "0.48", "ask": "0.50", "bid_shares": "100", "ask_shares": "100",
             "_mid": 0.49, "p_up": 0.49} for t in range(0, 200, 10)]


P = {"beta": 0.0, "p_UP": 1.0, "p_DOWN": 1.0, "joint": 1.0, "adv": 0.0}


def test_hold_is_exact_zero_and_skips_count():
    r = econ.run("HOLD", _rows(), 1.0, P, 0.05, random.Random(0))
    assert r["net"] == 0.0 and r["fills"] == 0


def test_straddle_pairs_lock_and_respect_cap():
    r = econ.run("STRADDLE", _rows(), 1.0, P, 0.05, random.Random(0))
    assert r["fills"] == 2 * econ.CAP_CLIPS
    # each pair costs 0.48 + 0.50 = 0.98 -> +0.02 per share-pair, maker fee 0
    assert abs(r["net"] - econ.CAP_CLIPS * 0.05 * 0.02) < 1e-9


def test_adverse_charge_applied_once_per_maker_fill():
    p = dict(P, adv=0.01)
    r = econ.run("STRADDLE", _rows(), 1.0, p, 0.05, random.Random(0))
    assert abs(r["net"] - econ.CAP_CLIPS * 0.05 * (0.02 - 0.02)) < 1e-9


def test_maker_hybrid_abstains_without_edge():
    p = dict(P, adv=0.02)
    r = econ.run("MAKER_HYBRID", _rows(), 1.0, p, 0.05, random.Random(0))
    assert r["fills"] == 0 and r["net"] == 0.0
