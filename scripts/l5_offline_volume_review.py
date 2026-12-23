"""Review only. Never install in the image or use as a service entry point.

Requires separate owner approval for a single supervised execution. An operator
must independently verify fresh resident disarm, zero pending and open orders,
healthy watchdog, and no concurrent arming or rollout for the entire probe.
The deployment check is not an arming interlock. No app imports or state reads.
"""
import json
import os
from pathlib import Path
import random
import shutil
import sys
import tempfile
import time

ROOT = Path("/state")
TARGET = {
    "RAILWAY_PROJECT_ID": "50fb7357-e2bc-4d04-a49e-71eb5d73b0d1",
    "RAILWAY_SERVICE_ID": "09271601-9e58-4add-8343-fdabede5679d",
    "RAILWAY_ENVIRONMENT_ID": "f3642d27-26dc-4e21-9170-bc76290c076f",
    "RAILWAY_DEPLOYMENT_ID": "4df38391-c20c-4cab-be1e-68ebe8a80865",
    "RAILWAY_GIT_COMMIT_SHA": "cccd666620f31c641f82be6f417abce5ca827802",
    "RAILWAY_VOLUME_MOUNT_PATH": "/state",
}
SIZES = (4096, 4_400_000, 4_400_000)
LABEL = "L5_VOLUME_SAMPLE_V1"


def mounted():
    # Bind mounts may share the device of their parent.
    with open("/proc/self/mountinfo", "rb") as f:
        return any(line.split()[4] == b"/state" for line in f)


def check():
    if any(os.getenv(k) != v for k, v in TARGET.items()):
        raise RuntimeError("wrong target")
    if ROOT.resolve(strict=True) != ROOT or not mounted():
        raise RuntimeError("wrong mount")
    if shutil.disk_usage(ROOT).free < 128 * 1024**2:
        raise RuntimeError("low space")


def run():
    check()
    start = time.monotonic()
    rng = random.Random(512)
    rows = []
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".latency-") as name:
        folder = Path(name)
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for size in SIZES:
                check()
                data = rng.randbytes(size)
                if time.monotonic() - start >= 30:
                    raise TimeoutError("between samples")
                a = time.perf_counter_ns()
                with open(folder / "new", "xb") as out:
                    if out.write(data) != size:
                        raise OSError("short write")
                    out.flush()
                    b = time.perf_counter_ns()
                    os.fsync(out.fileno())
                    c = time.perf_counter_ns()
                os.replace(folder / "new", folder / "sample")
                d = time.perf_counter_ns()
                os.fsync(fd)
                e = time.perf_counter_ns()
                row = dict(size=size, create_write_flush=b-a, file_sync=c-b,
                           close_replace=d-c, directory_sync=e-d, total=e-a)
                rows.append(row)
                print(LABEL, json.dumps({"ns": row}), flush=True)
        finally:
            os.close(fd)
    print(LABEL, json.dumps({"samples": len(rows), "cleaned": True}), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] != ["--supervised-disarmed-sample"]:
        sys.exit(2)
    try:
        run()
    except Exception as exc:
        print(LABEL, json.dumps({"failed": type(exc).__name__}), flush=True)
        sys.exit(1)
