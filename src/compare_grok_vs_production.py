"""Head-to-head of the existing controller and the Grok decision step.

The synthetic comparison this file first held is replaced by the held-out
replay: identical markets, frames, fair band, caps, pauses, execution
assumptions and fill models (touch / through / queue) on the 28 Nov tape,
through the production replay harness. OFFLINE / THEORETICAL; nothing here
is realized. See analysis/l5/sports/GROK_HEAD_TO_HEAD_20261130.md.

    python3 -m src.compare_grok_vs_production
"""
from __future__ import annotations

import os
import runpy
import sys

SCRIPT = os.path.join("analysis", "l5", "sports", "grok", "head_to_head.py")


def main() -> None:
    sys.path.insert(0, os.path.dirname(SCRIPT))
    runpy.run_path(SCRIPT, run_name="__main__")


if __name__ == "__main__":
    main()
