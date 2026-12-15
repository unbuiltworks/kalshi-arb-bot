"""Pins the core-acquisition study (analysis/l5/btc5m/open_reliability; OFFLINE, SIMULATED): the pure helpers the
census uses and the headline numbers of the committed results. No venue, no recorded data needed."""
import importlib.util
import json
import os

import pytest

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "analysis", "l5", "btc5m", "open_reliability")


def _mod():
    spec = importlib.util.spec_from_file_location("core_acquisition_study", os.path.join(HERE, "core_acquisition.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


CA = _mod()


class _R:
    @staticmethod
    def two_sided(bk):
        return bk is not None and 0 < bk[0] < bk[1] < 1


def test_fee_rounding():
    # C103 19:10Z: 0.5 @ 0.39 was charged 0.01 (nearest cent); the controller's own check rounds up
    assert CA.fee_nearest(0.5, 0.39) == pytest.approx(0.01)
    assert CA.fee_up(0.5, 0.39) == pytest.approx(0.02)
    assert CA.fee_nearest(5.0, 0.50) == pytest.approx(0.14)


def test_breakevens():
    assert CA.breakeven_complete(0.495) == pytest.approx(1.495)
    assert CA.breakeven_method(-1.01, 71, 0.5) == pytest.approx(1.0 + 1.01 / 35.5)


def test_limits():
    core = {"UP": [0.5, 0.26], "DOWN": [0.5, 0.26]}
    assert CA.limits_ok(core, [("UP", 0.5, 0.50)]) == (True, None)
    assert CA.limits_ok(core, [("UP", 1.0, 0.50)]) == (False, "UNMATCHED")
    assert CA.limits_ok({"UP": [2.0, 1.0], "DOWN": [2.0, 0.9]}, [("UP", 0.5, 0.45)]) == (False, "PER_SIDE")
    assert CA.limits_ok({"UP": [2.0, 1.0], "DOWN": [2.0, 0.9]}, [("DOWN", 0.5, 0.25)]) == (False, "EXPOSURE")


def test_take_walks_displayed_depth_with_latency_and_slippage():
    bk = (0.49, 0.51, 10.0, 0.3, {0.49: 10.0, 0.48: 5.0}, {0.51: 0.3, 0.52: 5.0})
    w = {"book": [bk] * 300}
    r = CA.take(_R, w, 10, "UP", 0.5, False)
    assert r["px"] == pytest.approx((0.3 * 0.51 + 0.2 * 0.52) / 0.5)
    r2 = CA.take(_R, w, 10, "UP", 0.5, True)
    assert r2["px"] == pytest.approx(r["px"] + 0.01)
    assert CA.take(_R, w, 10, "DOWN", 0.5, False)["px"] == pytest.approx(0.51)
    assert CA.take(_R, w, 10, "UP", 50.0, False) is None


def test_committed_headlines():
    d = json.load(open(os.path.join(HERE, "core_results.json")))
    c = d["core"]
    a = c["q0.5|THROUGH|REAL|A_mm_cap0.98"]
    b = c["q0.5|THROUGH|REAL|B_taker_both_t0"]
    assert (a["opened"], a["two_sided"], a["one_leg"], a["net"]) == (71, 61, 10, -1.01)
    assert (b["two_sided"], b["one_leg"], b["net"], b["diff"]) == (71, 0, -2.625, -1.615)
    # the pre-registered reading rule: no method beats A by more than 1 se in both fill models (REAL)
    names = {k.split("|")[-1] for k in c}
    winners = [n for n in names if n != "A_mm_cap0.98" and all(
        c["q0.5|%s|REAL|%s" % (m, n)]["diff"] > c["q0.5|%s|REAL|%s" % (m, n)]["diff_se"]
        for m in ("THROUGH", "QUEUE"))]
    assert winners == []
    # continuous two-sided quoting census: no arm with a positive whole-window net, none positive by > 1 se
    q = d["quote"]
    assert len(q) == 288
    assert not [k for k, v in q.items() if v["net"] > 0]
    assert not [k for k, v in q.items() if v["accum"] > v["accum_se"]]
    assert max(v["max_cost"] for v in q.values()) <= 2.0 + 1e-9
