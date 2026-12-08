"""In-process decision-path latency: BTC5m decide() (Win-Win OFF vs ON) and the
Sports Win-Win controller decide(). OFFLINE; no venue, no network.

usage: python analysis/l5/latency_bench/bench.py [--reps 5] [--profile]
"""
from __future__ import annotations

import argparse
import cProfile
import copy
import json
import os
import pstats
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import latency_fixtures as FX  # noqa: E402
from src import l5_btc5m_controller as C  # noqa: E402
from src import l5_sports_winwin_controller as WC  # noqa: E402


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


def summary(us):
    return {"n": len(us), "p50_us": round(pct(us, .5), 1), "p95_us": round(pct(us, .95), 1),
            "p99_us": round(pct(us, .99), 1), "max_us": round(max(us), 1),
            "mean_us": round(statistics.fmean(us), 1)}


def time_calls(fn, cases, reps):
    out = []
    for _ in range(reps):
        for c in cases:
            t0 = time.perf_counter_ns()
            fn(c)
            out.append((time.perf_counter_ns() - t0) / 1e3)
    return out


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--reps", type=int, default=5)
    a.add_argument("--profile", action="store_true")
    a.add_argument("--out")
    a.add_argument("--baseline", action="store_true",
                   help="time the pre-optimization implementations (reference copies)")
    a = a.parse_args(argv)
    if a.baseline:
        import importlib.util
        from src import l5_payoff_optimizer as O
        spec = importlib.util.spec_from_file_location(
            "eq", ROOT / "tests/test_l5_latency_bench_equivalence.py")
        eq = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(eq)
        O.scenarios = eq._scenarios_original
        WC.worst_case = WC.worst_case_enumerated
    os.environ[C.CONTROLLER_ENV] = "ON"
    btc = FX.btc5m_fixtures()
    sp = FX.sports_fixtures()
    sp8 = FX.sports_fixtures(max_outstanding=8)
    runs = {}

    def btc_call(kw):
        return C.decide(**kw)

    for label, val in (("btc5m_winwin_off", None), ("btc5m_winwin_on", "ON")):
        if val:
            os.environ[C.WINWIN_ENV] = val
        else:
            os.environ.pop(C.WINWIN_ENV, None)
        btc_call(btc[0])
        runs[label] = summary(time_calls(btc_call, btc, a.reps))
    os.environ.pop(C.WINWIN_ENV, None)

    def sp_call(x):
        return WC.decide(x[0], x[1], **x[2])

    runs["sports_winwin_0to4_outstanding"] = summary(time_calls(sp_call, sp, a.reps))
    runs["sports_winwin_0to8_outstanding"] = summary(time_calls(sp_call, sp8, a.reps))
    print(json.dumps(runs, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps(runs, indent=1, sort_keys=True))
    if a.profile:
        os.environ[C.WINWIN_ENV] = "ON"
        for name, fn, cases in (("btc5m ON", btc_call, btc), ("sports", sp_call, sp8)):
            pr = cProfile.Profile()
            pr.enable()
            for c in cases:
                fn(c)
            pr.disable()
            print("==", name)
            pstats.Stats(pr).sort_stats("tottime").print_stats(12)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
