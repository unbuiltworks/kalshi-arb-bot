"""Runtime-path test: the REAL Engine.run() main loop with every flag of
29 Nov 2026 on, in the production-like environment (set before import, so a
subprocess). Fails on any *_error log kind, any AttributeError / TypeError /
NameError raised in src/ (caught or not), or an exception escaping run().
Caught the reward-allocation advisory's ``self.total_unmatched_all()`` on
2400c6cdc. Fake venue and feeds only: no network, no orders, no money."""
import json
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


@pytest.mark.parametrize("flags", ["1", "0"])
def test_real_main_loop_has_no_runtime_errors(flags):
    r = _run(flags, 250)          # slate "both" (production): pregame too
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "PASS" in r.stdout
    # the loop really traded: batched orders, fills, completions, advisory
    for kind in ('"BATCH_SUBMIT"', '"FILL"', '"SELECTED"', '"RN1_QUOTE"'):
        assert kind in r.stdout, kind
    if flags == "1":
        assert '"RN1_REWARD_ALLOC_ADVISORY"' in r.stdout
        assert '"LIVE_FAIR"' in r.stdout


@pytest.mark.parametrize("adaptive", ["0", "1"])
def test_stress_campaign_stop_holds_in_the_real_loop(adaptive):
    """$6.50 stop counting resting bids, $10 unpaired, $10 daily; every
    resting bid fills and the price moves against it. The engine's own
    worst case never passes the stop by more than one opening, nothing
    opens while it is breached, and the stop's refusal is logged."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PMUS_")}
    env.update(AB_STRESS="1", AB_ADAPTIVE_SIZE=adaptive, AB_STEPS="250",
               AB_INCOMPLETE_ACTIVITIES="0")
    r = subprocess.run([sys.executable, str(HARNESS)], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert '"stress"' in r.stdout and '"stop_refusal_lines": 0' not in r.stdout
    summary, _ = json.JSONDecoder().raw_decode(r.stdout.lstrip())
    assert summary["orders"] > 0 and summary["filled"] > 0
    assert summary["incomplete_activity_reads"] == 0
    assert summary["stress"]["stop_refusal_lines"] > 0
    assert summary["stress"]["openings_after_breach"] == 0


@pytest.mark.parametrize("adaptive", ["0", "1"])
def test_incomplete_history_blocks_stress_openings(adaptive):
    """Keep incomplete evidence separate from a genuine campaign loss stop."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PMUS_")}
    env.update(AB_STRESS="1", AB_ADAPTIVE_SIZE=adaptive, AB_STEPS="35",
               AB_INCOMPLETE_ACTIVITIES="1")
    r = subprocess.run([sys.executable, str(HARNESS)], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    summary, _ = json.JSONDecoder().raw_decode(r.stdout.lstrip())
    assert summary["incomplete_activity_reads"] > 0
    assert summary["orders"] == summary["filled"] == 0
    assert summary["stress"]["stop_refusal_lines"] == 0
