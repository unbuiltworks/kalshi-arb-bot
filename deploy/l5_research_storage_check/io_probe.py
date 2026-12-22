"""One shot. Only for the l5-exec-shadow research mount. No executor imports."""
import json
import os
from pathlib import Path
import random
import shutil
import sys
import tempfile
import time

ROOT = Path("/state/l5-research")
SERVICE = "5dced43a-b6b2-4ba9-8126-c9918072ac73"
ENVIRONMENT = "f3642d27-26dc-4e21-9170-bc76290c076f"
LEG = "TTRL"  # class ticket, order ticket, shared reservation, ledger
FAST = "W" + LEG * 2
RETRY = FAST + "LLLR" + LEG * 2 + "L"
CASES = (("early_1", FAST), ("late_retry", RETRY), ("early_2", FAST))
LABEL = "L5_RESEARCH_IO_V1"


def guard():
    if (os.getenv("RAILWAY_SERVICE_ID") != SERVICE
            or os.getenv("RAILWAY_ENVIRONMENT_ID") != ENVIRONMENT
            or ROOT.resolve(strict=True) != ROOT or not ROOT.is_mount()):
        raise RuntimeError("wrong service, environment or mount")
    if shutil.disk_usage(ROOT).free < 128 * 1024**2:
        raise RuntimeError("low space")


def measure(root):
    deadline = time.monotonic() + 120
    rng = random.Random(512)
    results = []
    with tempfile.TemporaryDirectory(prefix=".l5-io-", dir=root) as tmp:
        folder = Path(tmp)
        dfd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY)
        try:
            for name, plan in CASES:
                ms = {}
                def timed(key, fn, *args):
                    if time.monotonic() >= deadline:
                        raise TimeoutError("probe deadline")
                    start = time.perf_counter_ns()
                    out = fn(*args)
                    ms.setdefault(key, []).append(round(
                        (time.perf_counter_ns() - start) / 1e6, 3))
                    return out

                for i, op in enumerate(plan):
                    data = rng.randbytes({"W": 1024, "T": 512,
                                          "R": 2048, "L": 4_400_000}[op])
                    src = folder / (name + str(i))
                    with timed(op + ".create", open, src, "xb") as f:
                        if timed(op + ".write", f.write, data) != len(data):
                            raise OSError("short write")
                        timed(op + ".flush", f.flush)
                        timed(op + ".sync", os.fsync, f.fileno())
                    if op != "T":
                        timed(op + ".rename", os.replace, src, folder / op)
                    if op in "WL":
                        timed(op + ".dir", os.fsync, dfd)
                results.append({"case": name, "ms": ms,
                                "io_ms": round(sum(map(sum, ms.values())), 3)})
        finally:
            os.close(dfd)
    return results


def main():
    try:
        guard()
        runs = measure(ROOT)
        for row in runs:
            print(LABEL, json.dumps(row, separators=(",", ":")), flush=True)
        print(LABEL, '{"done":true,"cleaned":true}', flush=True)
    except Exception as err:
        print(LABEL, json.dumps({"done": False, "error": type(err).__name__}),
              flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
