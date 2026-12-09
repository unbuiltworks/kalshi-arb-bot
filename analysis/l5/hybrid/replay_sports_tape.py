#!/usr/bin/env python3
"""Causal replay of a recorded sports tape through the shared payoff engine
(CLI). The implementation is src/l5_hybrid_tape_replay.py; see its docstring.
Offline, no network, no orders."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.l5_hybrid_tape_replay import (  # noqa: E402,F401
    ACTUAL, HYPO, level, read_records, replay)

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("tape", nargs="+")
    ap.add_argument("--settlements")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    st = json.load(open(a.settlements)) if a.settlements else None
    res = replay(read_records(a.tape), st)
    full = json.dumps(res, default=str, indent=1)
    if a.out:
        Path(a.out).write_text(full)
    res.pop("decisions")
    res.pop("markets")
    print(json.dumps(res, default=str, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
