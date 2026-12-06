"""Re-entry for the frozen op_sim.py: identical code path, except that run_arm tolerates a policy without reset()
(the frozen file called reset() on the bare controller module in the CLS secondary branch and crashed AFTER the
primary result had printed; `heldout_result_run1_crash_out.txt`). The primary arms are deterministic (hash-keyed
rejects, seeded RAND), so the re-run must reproduce run 1's primary lines exactly. Not a change to any decision.
usage: same arguments as op_sim.py
"""
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import op_sim  # noqa: E402

_orig = op_sim.run_arm


class _R:
    def __init__(self, p):
        self.p = p

    def reset(self, key):
        if hasattr(self.p, 'reset'):
            self.p.reset(key)

    def decide(self, **kw):
        return self.p.decide(**kw)


def run_arm(W, mk, Pm, **kw):
    return _orig(W, lambda: _R(mk()), Pm, **kw)


op_sim.run_arm = run_arm
if __name__ == '__main__':
    op_sim.main()
