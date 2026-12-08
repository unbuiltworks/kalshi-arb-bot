"""L5 HYBRID REPLAY ON BOOT (PMUS_L5_HYBRID_REPLAY_ON_BOOT=1, default OFF).

One-shot, in-process, READ-ONLY causal replay of the lane's own recorded
sports tape (src/pmus_sports_tape.py, STATE_DIR/tape/tape_YYYYMMDD.jsonl)
through src/l5_hybrid_tape_replay.replay, logged as ONE
L5_HYBRID_REPLAY_SUMMARY line. ACTUAL (recorded fills) and
HYPOTHETICAL_EXECUTABLE (a taker alternative capped by visible depth) are
reported separately; a hypothetical is never realised.

Safety: runs in a daemon thread (never blocks the loop), reads files only
(opens them read-only, no venue call, no order, no cancel, no engine state),
bounded by newest-N files, a byte cap, a record cap and a wall-clock cap
(records are streamed; the walk simply stops at the first cap hit and the
summary says which). Never raises.
"""
from __future__ import annotations

import json
import os
import threading
import time
from decimal import Decimal as D
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional

KIND = "L5_HYBRID_REPLAY_SUMMARY"


def enabled(env: Mapping[str, str] = os.environ) -> bool:
    return str(env.get("PMUS_L5_HYBRID_REPLAY_ON_BOOT", "0")).strip() \
        .lower() in ("1", "true", "on")


def limits(env: Mapping[str, str] = os.environ) -> Dict[str, float]:
    def num(k, d):
        try:
            return float(env.get(k, d))
        except (TypeError, ValueError):
            return float(d)
    return {"max_files": int(num("PMUS_L5_HYBRID_REPLAY_MAX_FILES", 2)),
            "max_bytes": int(num("PMUS_L5_HYBRID_REPLAY_MAX_BYTES",
                                 200_000_000)),
            "max_records": int(num("PMUS_L5_HYBRID_REPLAY_MAX_RECORDS",
                                   300_000)),
            "max_s": num("PMUS_L5_HYBRID_REPLAY_MAX_S", 90)}


def _load_replay():
    from src import l5_hybrid_tape_replay as R
    return R


def stream(tape_dir: Path, lim: Mapping[str, float], stop: Dict[str, Any]
           ) -> Iterator[Dict[str, Any]]:
    """Records of the newest `max_files` tape files, oldest first, file by
    file (each file is append-ordered in time). Stops at the first cap and
    records which one in `stop`."""
    from src import pmus_sports_tape as _TP   # file listing + gzip reader
    tape_files, iter_lines = _TP.tape_files, _TP.iter_lines
    files = tape_files(Path(tape_dir))[-lim["max_files"]:] \
        if lim["max_files"] > 0 else []
    stop.update(files=[f.name for f in files], bytes=0, records=0,
                stopped=None)
    deadline = time.monotonic() + lim["max_s"]
    for f in files:
        last: Dict[str, Any] = {}        # delta-encoded tapes ("bd" rows)
        for line in iter_lines(f):
            if line:
                stop["bytes"] += len(line)
                if stop["bytes"] > lim["max_bytes"]:
                    stop["stopped"] = "max_bytes"
                    return
                if stop["records"] >= lim["max_records"]:
                    stop["stopped"] = "max_records"
                    return
                if time.monotonic() > deadline:
                    stop["stopped"] = "max_s"
                    return
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(r, dict) or r.get("t") is None:
                    continue
                if r.get("k") == "book":
                    last[r.get("slug")] = (r.get("bids"), r.get("asks"))
                elif r.get("k") == "bd":
                    pb, pa = last.get(r.get("slug"), ([], []))
                    b, a = r.pop("b", pb), r.pop("a", pa)
                    last[r.get("slug")] = (b, a)
                    r.update(k="book", bids=b, asks=a)
                stop["records"] += 1
                if stop["records"] % 500 == 0:
                    time.sleep(0.001)          # yield the GIL to the loop
                yield r


def run(tape_dir: Path, env: Mapping[str, str] = os.environ
        ) -> Dict[str, Any]:
    """Synchronous replay -> the summary dict (no logging)."""
    t0 = time.perf_counter()
    lim = limits(env)
    stop: Dict[str, Any] = {}
    R = _load_replay()
    res = R.replay(stream(Path(tape_dir), lim, stop))
    per = res.get("markets") or {}
    act_floor = sum((D(v["actual"]["floor"]) for v in per.values()),
                    D(0))
    hyp = [v["hypothetical"] for v in per.values() if "hypothetical" in v]
    return {
        "tape_dir": str(tape_dir), "files": stop.get("files"),
        "bytes_read": stop.get("bytes"), "stopped_by": stop.get("stopped"),
        "limits": lim, "records": res["records"],
        "evaluations": res["evaluations"],
        "suppressed_by_debounce": res["suppressed_by_debounce"],
        "causes": res["causes"], "chosen": res["chosen"],
        "latency_ms": res["latency_ms"],
        "ACTUAL": {"label": R.ACTUAL, "fills": res["actual_fills"],
                   "markets_seen": res["markets_seen"],
                   "markets_with_nonzero_position":
                       res["markets_with_nonzero_position"],
                   "settlement_floor_total": str(act_floor),
                   **res["ACTUAL"]},
        R.HYPO: {"label": R.HYPO, "markets": len(hyp),
                 "settlement_floor_total_if_executed": str(sum(
                     (D(h["floor"]) for h in hyp), D(0))),
                 "fee_gross_total": str(sum((D(str(h["fee"])) for h in hyp),
                                            D(0))),
                 **res[R.HYPO]},
        "wall_ms": round((time.perf_counter() - t0) * 1000, 1),
        "label": "shadow replay of recorded tape; no order path; "
                 "HYPOTHETICAL never realised, not added to ACTUAL",
    }


def start(tape_dir: Path, log: Callable[..., None],
          env: Mapping[str, str] = os.environ
          ) -> Optional[threading.Thread]:
    """Start the one-shot replay in a daemon thread when the flag is on.
    Returns the thread (None when off). Never raises."""
    if not enabled(env):
        return None

    def body():
        try:
            log(KIND, **run(tape_dir, env))
        except Exception as exc:                          # noqa: BLE001
            log(KIND, error=repr(exc)[:200], tape_dir=str(tape_dir))
    try:
        th = threading.Thread(target=body, name="l5-hybrid-replay",
                              daemon=True)
        th.start()
        return th
    except Exception as exc:                              # noqa: BLE001
        log(KIND, error=repr(exc)[:200])
        return None
