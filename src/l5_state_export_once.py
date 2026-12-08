"""One-time, read-only export of the inventory state file to stdout.

INERT unless env L5_STATE_EXPORT_ONCE holds a nonce matching NONCE_RE.
Reads the file once (read-only), writes NOTHING to disk, never raises.
Output: JSON lines tagged kind=STATE_EXPORT_BEGIN / _CHUNK / _END (or
STATE_EXPORT_FAILED). Payload = base64(gzip(raw bytes)), split into
chunks so every emitted line stays below MAX_LINE_BYTES. Only the nonce
is read from the environment; no other env value is ever emitted.
Reassemble with scripts/l5_state_export_reassemble.py.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import re
import sys
from typing import Any, Callable, Optional

ENV_VAR = "L5_STATE_EXPORT_ONCE"
NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
CHUNK_CHARS = 30000           # base64 chars per chunk line
MAX_LINE_BYTES = 32 * 1024    # hard ceiling per emitted line

_done = False                 # once per process


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _emit(write: Callable[[str], Any], obj: dict) -> None:
    line = json.dumps(obj, separators=(",", ":"), sort_keys=True)
    if len(line.encode()) >= MAX_LINE_BYTES:
        raise ValueError("line over limit")
    write(line + "\n")


def maybe_export(path: str, environ: Optional[dict] = None,
                 write: Optional[Callable[[str], Any]] = None) -> Optional[str]:
    """Return the outcome kind, or None when inert. Never raises."""
    global _done
    try:
        env = os.environ if environ is None else environ
        nonce = env.get(ENV_VAR)
        if not nonce:
            return None
        out = write or sys.stdout.write
        try:
            if _done:
                return None
            _done = True
            if not NONCE_RE.match(nonce):
                _emit(out, {"kind": "STATE_EXPORT_FAILED",
                            "reason": "nonce must match " + NONCE_RE.pattern})
                return "STATE_EXPORT_FAILED"
            with open(path, "rb") as fh:          # read-only
                raw = fh.read()
            digest = _sha(raw)
            b64 = base64.b64encode(gzip.compress(raw, 9, mtime=0)).decode()
            chunks = [b64[i:i + CHUNK_CHARS]
                      for i in range(0, len(b64), CHUNK_CHARS)] or [""]
            _emit(out, {"kind": "STATE_EXPORT_BEGIN", "nonce": nonce,
                        "path": path, "size": len(raw), "sha256": digest,
                        "encoding": "gzip+base64", "chunks": len(chunks),
                        "chunk_chars": CHUNK_CHARS,
                        "payload_sha256": _sha(b64.encode())})
            for i, c in enumerate(chunks):
                _emit(out, {"kind": "STATE_EXPORT_CHUNK", "nonce": nonce,
                            "i": i, "n": len(chunks),
                            "sha256": _sha(c.encode()), "d": c})
            try:
                with open(path, "rb") as fh:
                    after = _sha(fh.read())
            except OSError:
                after = None
            _emit(out, {"kind": "STATE_EXPORT_END", "nonce": nonce,
                        "sha256": digest, "sha256_reread": after,
                        "unchanged": after == digest})
            if hasattr(sys.stdout, "flush") and write is None:
                sys.stdout.flush()
            return "STATE_EXPORT_END"
        except Exception as exc:  # noqa: BLE001 - must never raise
            try:
                _emit(out, {"kind": "STATE_EXPORT_FAILED",
                            "error": type(exc).__name__})
            except Exception:  # noqa: BLE001
                pass
            return "STATE_EXPORT_FAILED"
    except Exception:  # noqa: BLE001
        return "STATE_EXPORT_FAILED"
