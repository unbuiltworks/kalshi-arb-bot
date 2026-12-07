import sys
from decimal import Decimal as D

sys.path.insert(0, "analysis/l5/calibration")
import calib_lib as L  # noqa: E402


def test_ts_nanoseconds_and_offset():
    a = L.ts("2026-12-04T19:07:25.158401285Z")
    b = L.ts("2026-12-04T19:07:25.158401+00:00")
    assert abs(a - b) < 1e-6


def test_side_book_down_is_complement():
    assert L.side_book("0.40", "0.42", "10", "20", "DOWN") == (0.58, 0.6, 20.0, 10.0)
    assert L.side_book(None, "0.42", None, "20", "DOWN")[1] is None


def test_offset_ticks():
    assert L.offset_ticks(0.40, 0.40) == 0
    assert L.offset_ticks(0.41, 0.40) == 1
    assert L.offset_ticks(0.38, 0.40) == -2
    assert L.offset_ticks(0.4, None) is None


def test_wilson_bounds():
    lo, hi = L.wilson(3, 10)
    assert 0 < lo < 0.3 < hi < 1
    assert L.wilson(0, 0) == (None, None)


def test_value_at_forward_and_tolerance():
    t = [0.0, 7.0, 14.0]
    v = [0.5, None, 0.6]
    assert L.value_at(t, v, 5.0, 10.0) == 0.6   # skips the None
    assert L.value_at(t, v, 5.0, 3.0) is None    # beyond tolerance
    assert L.value_at(t, v, 0.0, 1.0) == 0.5


def test_fee_bankers_rounding():
    # 0.095*1*0.5*0.5 = 0.02375 -> 0.02
    assert L.fee_cents("0.095", 1, "0.5") == D("0.02")
    # 0.11*0.03*0.34*0.66 = 0.00074 -> 0.00
    assert L.fee_cents("0.11", "0.03", "0.34") == D("0.00")
    # exact half rounds to even: 0.1*1*0.5*0.5=0.025 -> 0.02
    assert L.fee_cents("0.1", 1, "0.5") == D("0.02")


def test_logistic_recovers_direction():
    import random
    rng = random.Random(1)
    X, y = [], []
    for _ in range(2000):
        x = rng.uniform(-2, 2)
        p = 1 / (1 + 2.718281828 ** (-(0.5 + 1.5 * x)))
        X.append([x])
        y.append(1 if rng.random() < p else 0)
    w = L.logistic_fit(X, y, l2=0.01)
    assert 1.2 < w[1] < 1.8 and 0.3 < w[0] < 0.7
    p = L.logistic_predict(w, X)
    assert L.brier(p, y) < L.brier([sum(y) / len(y)] * len(y), y)


def test_cluster_boot_contains_mean():
    g = {str(i): [float(i % 3)] for i in range(30)}
    lo, hi = L.cluster_boot(g, L.mean, n=500)
    assert lo <= 1.0 <= hi


def test_outcome_proxy():
    assert L.outcome_from_last_mid(0.95, 265) == "UP"
    assert L.outcome_from_last_mid(0.05, 265) == "DOWN"
    assert L.outcome_from_last_mid(0.5, 265) is None
    assert L.outcome_from_last_mid(0.99, 200) is None


def test_fill_price_down_is_yes_quoted():
    assert L.fill_price("DOWN", "0.58", "0.4200") == 0.58
    assert L.fill_price("DOWN", "0.36", "0.6900") == 0.31
    assert L.fill_price("UP", "0.45", "0.4400") == 0.44
    assert L.fill_price("UP", "0.45", "0.0000") == 0.45
