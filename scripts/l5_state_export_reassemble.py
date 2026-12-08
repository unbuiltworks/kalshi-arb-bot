#!/usr/bin/env python3
"""Reassemble an inventory.json exported by src/l5_state_export_once.py.

    python3 -I scripts/l5_state_export_reassemble.py LOGS.json --nonce N \
        [--out /tmp/claude-0/s/528723647497/scratchpad/inventory.json]

LOGS may be a saved Railway get-logs JSON dump (any nesting) or plain text.
Verifies every chunk sha256, the payload sha256, the size and the final
sha256 of the raw bytes; exits non-zero and writes nothing on any mismatch.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import os
import sys

DEFAULT_OUT = "/tmp/claude-0/s/528723647497/scratchpad/inventory.json"


def _strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)


def records(text: str):
    try:
        src = list(_strings(json.loads(text)))
    except ValueError:
        src = [text]
    for s in src:
        for line in s.splitlines():
            if "STATE_EXPORT_" not in line or "{" not in line:
                continue
            try:
                obj = json.loads(line[line.index("{"):])
            except ValueError:
                continue
            if isinstance(obj, dict) and str(obj.get("kind", "")).startswith(
                    "STATE_EXPORT_"):
                yield obj


def reassemble(text: str, nonce: str) -> bytes:
    recs = [r for r in records(text) if r.get("nonce") == nonce]
    begins = [r for r in recs if r["kind"] == "STATE_EXPORT_BEGIN"]
    if len(begins) < 1:
        raise SystemExit("no STATE_EXPORT_BEGIN for nonce")
    b = begins[-1]
    chunks = {}
    for r in recs:
        if r["kind"] != "STATE_EXPORT_CHUNK":
            continue
        d = r["d"]
        if hashlib.sha256(d.encode()).hexdigest() != r["sha256"]:
            raise SystemExit("chunk %s sha256 mismatch" % r["i"])
        if r["i"] in chunks and chunks[r["i"]] != d:
            raise SystemExit("conflicting duplicate chunk %s" % r["i"])
        chunks[r["i"]] = d
    missing = [i for i in range(b["chunks"]) if i not in chunks]
    if missing:
        raise SystemExit("missing chunks: %s" % missing)
    payload = "".join(chunks[i] for i in range(b["chunks"]))
    if hashlib.sha256(payload.encode()).hexdigest() != b["payload_sha256"]:
        raise SystemExit("payload sha256 mismatch")
    raw = gzip.decompress(base64.b64decode(payload, validate=True))
    if len(raw) != b["size"] or hashlib.sha256(raw).hexdigest() != b["sha256"]:
        raise SystemExit("final size/sha256 mismatch")
    ends = [r for r in recs if r["kind"] == "STATE_EXPORT_END"]
    if not ends or not ends[-1].get("unchanged"):
        print("WARNING: END missing or file changed during export",
              file=sys.stderr)
    return raw


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs")
    ap.add_argument("--nonce", required=True)
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args(argv)
    with open(a.logs, encoding="utf-8") as fh:
        raw = reassemble(fh.read(), a.nonce)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "wb") as fh:
        fh.write(raw)
    print("OK size=%d sha256=%s -> %s"
          % (len(raw), hashlib.sha256(raw).hexdigest(), a.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
