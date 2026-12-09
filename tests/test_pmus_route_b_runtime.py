"""Route B (PMUS_BEST_BID_LEVELS=0, residual cap $1.00,
PMUS_BEST_BID_PAIR_ADMIT=1, campaign stop $3, 3 slots) in the REAL
Engine.run() loop (analysis/l5/sports/throughput/flags_on_runtime.py,
AB_STRESS_ROUTE_B=1): the harness's own coverage and invariants must pass
with the brain off, observing and acting, and brain off / observing must
send, cancel and fill exactly the same orders. Fake venue and feeds only:
no network, no orders, no money."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "analysis/l5/sports/throughput/flags_on_runtime.py"


def _run(tmp_path, brain, value=None):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PMUS_", "AB_"))}
    st = tmp_path / ("stream_%s.txt" % brain)
    env.update(AB_STRESS_ROUTE_B="1", AB_STEPS="400", AB_BRAIN=brain,
               AB_STREAM=str(st))
    if value is not None:
        env["AB_BRAIN_VALUE"] = value
    r = subprocess.run([sys.executable, str(HARNESS)], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=900)
    return r, st


def test_route_b_brain_off_and_observing_pass_with_identical_streams(
        tmp_path):
    out = {}
    for brain in ("off", "observe"):
        r, st = _run(tmp_path, brain)
        assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
        assert "PASS" in r.stdout and '"violations_n": 0' in r.stdout
        out[brain] = st.read_text()
    assert out["off"] and out["off"] == out["observe"]


@pytest.mark.parametrize("value", [None, "-0.32"])
def test_route_b_acting_brain_passes_the_same_checks(tmp_path, value):
    """A safety check only: with the brain ACTING (no value of an unpaired
    contract: pairing bids pass through; operator value: evaluated) every
    Route B coverage item and invariant still holds."""
    r, _st = _run(tmp_path, "act", value)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "PASS" in r.stdout and '"violations_n": 0' in r.stdout
    assert '"brain_act": true' in r.stdout
