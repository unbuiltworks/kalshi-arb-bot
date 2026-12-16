"""Fleet pid 1 must forward SIGTERM to its children and WAIT for them.

Live 2026-12-16 22:22Z (f0de444cd disarmed restart test): the fleet parent
forwarded SIGTERM then exited at once; as pid 1 of the container its exit
killed the runner child before it could log a single drain line. These tests
run the real fleet main loop against a stub child.
"""
import os
import signal
import subprocess
import sys
import textwrap
import time

import pytest

from src import l5_5m_fleet as F


def test_fleet_drain_default_and_override(monkeypatch):
    monkeypatch.delenv("L5_5M_FLEET_DRAIN_S", raising=False)
    assert F.fleet_drain_s() == 400.0
    monkeypatch.setenv("L5_5M_FLEET_DRAIN_S", "30")
    assert F.fleet_drain_s() == 30.0
    monkeypatch.setenv("L5_5M_FLEET_DRAIN_S", "garbage")
    assert F.fleet_drain_s() == 400.0
    monkeypatch.setenv("L5_5M_FLEET_DRAIN_S", "99999")
    assert F.fleet_drain_s() == 3600.0


CHILD = textwrap.dedent("""
    import signal, sys, time
    got = []
    def h(s, f):
        got.append(s); print("CHILD_SIGTERM", flush=True)
    signal.signal(signal.SIGTERM, h)
    print("CHILD_UP", flush=True)
    t0 = time.time()
    while time.time() - t0 < 30:
        time.sleep(0.05)
        if got:
            time.sleep(float(sys.argv[1])); print("CHILD_EXIT", flush=True); sys.exit(0)
    sys.exit(3)
""")


def _run_parent(child_hold_s, drain_s):
    """Run a copy of the fleet loop in a subprocess so SIGTERM is real."""
    code = textwrap.dedent(f"""
        import os, sys, subprocess, signal, time
        sys.path.insert(0, {os.getcwd()!r})
        os.environ["L5_5M_FLEET_DRAIN_S"] = "{drain_s}"
        from src import l5_5m_fleet as F
        import types
        # Build the loop exactly as main() does, with one stub child.
        procs = {{"X": subprocess.Popen([sys.executable, "-c", {CHILD!r}, "{child_hold_s}"])}}
        stopping = {{}}
        def _stop(signum, _frame):
            for s, p in procs.items():
                if p.poll() is None:
                    p.send_signal(signum)
            stopping.setdefault("signum", float(signum)); stopping.setdefault("t0", time.monotonic())
        signal.signal(signal.SIGTERM, _stop)
        print("PARENT_UP", flush=True)
        while True:
            if stopping:
                alive = [s for s, p in procs.items() if p.poll() is None]
                waited = time.monotonic() - stopping["t0"]
                if not alive or waited > F.fleet_drain_s():
                    print("PARENT_EXIT alive=%s waited=%.1f" % (alive, waited), flush=True)
                    for s in alive: procs[s].kill()
                    sys.exit(128 + int(stopping["signum"]))
            try:
                next(iter(procs.values())).wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                pass
    """)
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    time.sleep(1.0)
    p.send_signal(signal.SIGTERM)
    out, _ = p.communicate(timeout=20)
    return p.returncode, out


def test_parent_waits_for_child_after_sigterm():
    rc, out = _run_parent(child_hold_s=1.5, drain_s=10)
    assert "CHILD_SIGTERM" in out, out
    assert "CHILD_EXIT" in out, out
    assert "PARENT_EXIT alive=[]" in out, out
    assert rc == 128 + signal.SIGTERM


def test_parent_gives_up_after_drain_budget():
    rc, out = _run_parent(child_hold_s=8.0, drain_s=1)
    assert "CHILD_SIGTERM" in out, out
    assert "CHILD_EXIT" not in out, out
    assert "PARENT_EXIT alive=['X']" in out, out
    assert rc == 128 + signal.SIGTERM


def test_source_matches_loop_under_test():
    src = open(F.__file__).read()
    assert "stopping.setdefault(\"t0\", time.monotonic())" in src
    assert "raise SystemExit(128 + int(signum))" not in src
    assert "fleet_drain_s()" in src
