"""Runtime-path test: the REAL Engine.run() main loop with every flag of
29 Nov 2026 on, in the production-like environment (set before import, so a
subprocess). Fails on any *_error log kind, any AttributeError / TypeError /
NameError raised in src/ (caught or not), or an exception escaping run().
Caught the reward-allocation advisory's ``self.total_unmatched_all()`` on
2400c6cdc. Fake venue and feeds only: no network, no orders, no money."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "analysis/l5/sports/throughput/flags_on_runtime.py"


def _run(flags: str, steps: int):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PMUS_")}
    env.update(AB_FLAGS=flags, AB_STEPS=str(steps))
    return subprocess.run([sys.executable, str(HARNESS)], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=600)


@pytest.mark.skipif(sys.version_info < (3, 12), reason="sys.monitoring")
@pytest.mark.parametrize("flags", ["1", "0"])
def test_real_main_loop_has_no_runtime_errors(flags):
    r = _run(flags, 250)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "PASS" in r.stdout
    # the loop really traded: batched orders, fills, completions, advisory
    for kind in ('"BATCH_SUBMIT"', '"FILL"', '"SELECTED"', '"RN1_QUOTE"'):
        assert kind in r.stdout, kind
    if flags == "1":
        assert '"RN1_REWARD_ALLOC_ADVISORY"' in r.stdout
        assert '"LIVE_FAIR"' in r.stdout
