"""Unit checks for the offline win/loss study (analysis only)."""
import random
import sys

sys.path[:0] = [".", "analysis/l5/btc5m_hybrid_act", "analysis/l5/calibration",
                "analysis/l5/btc5m_hybrid"]
import econ  # noqa: E402
import winloss as W  # noqa: E402


def _rows(mid=0.49):
    return [{"t": t, "bid": "%.2f" % (mid - .01), "ask": "%.2f" % (mid + .01), "bid_shares": "100",
             "ask_shares": "100", "_mid": mid, "p_up": mid + 0.3} for t in range(0, 280, 10)]


P = {"beta": 0.5, "p_UP": 0.4, "p_DOWN": 0.4, "joint": 1.1, "adv": 0.01}


def test_ungated_trace_run_reproduces_econ_run():
    for seed in range(20):
        a = econ.run("MAKER_HYBRID", _rows(), 1.0, P, 0.05, random.Random(seed))
        b, tr = W.trace_run(_rows(), 1.0, P, 0.05, random.Random(seed))
        assert abs(a["net"] - b["net"]) < 1e-12 and a["fills"] == b["fills"]
        assert len(tr["fills"]) == b["fills"]


def test_open_time_gate_blocks_late_first_leg_only():
    _, tr = W.trace_run(_rows(), 1.0, dict(P, p_UP=1, p_DOWN=1), 0.05, random.Random(0),
                        {"t_open_max": 100})
    assert tr["fills"] and tr["fills"][0]["t"] <= 100


def test_open_gate_past_window_means_skip():
    r, tr = W.trace_run(_rows(), 1.0, P, 0.05, random.Random(0), {"t_open_max": -1})
    assert r["fills"] == 0 and r["net"] == 0.0 and tr["gated"] > 0


def test_completion_taker_respects_notional_cap():
    # q=1 -> notional ~0.5 > 0.10: completion taker must never fire
    for seed in range(10):
        r, _ = W.trace_run(_rows(), 1.0, P, 1.0, random.Random(seed), tc=True)
        assert r["taker"] == 0


def test_pnl_decomposition_adds_up():
    r, tr = W.trace_run(_rows(), 1.0, dict(P, p_UP=1, p_DOWN=1), 0.05, random.Random(1))
    assert abs(tr["matched"] + tr["residual"] - r["net"]) < 1e-12


def test_bootstrap_ci_brackets_mean():
    v = [0.01, -0.02, 0.0, 0.03, -0.01] * 4
    lo, hi = W.boot(v)
    assert lo <= sum(v) / len(v) <= hi
