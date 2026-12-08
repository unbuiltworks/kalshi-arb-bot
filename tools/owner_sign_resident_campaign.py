#!/usr/bin/env python3
"""OWNER-SIDE ONLY: sign a BTC5m resident campaign document.

Run on the owner's own machine, never in a container the executor can read.
Uses the SAME raw 32-byte Ed25519 seed file `tools/owner_setup.sh` creates
(~/.l5/mandate_ed25519.key, key_id `owner-2026-11`) and the SAME canonical
bytes as the executor. The private key is never printed, copied or sent.

    python3 tools/owner_sign_resident_campaign.py \\
        --key ~/.l5/mandate_ed25519.key --key-id owner-2026-11 \\
        --payload resident_payload.json --out resident_campaign.json

Writes --out atomically (temp file + rename) and verifies the result with
the executor's own verifier before keeping it. Delivery: see
analysis/l5/btc5m/resident_arming/DESIGN.md ("Delivery").
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import stat
import sys


def _die(msg: str) -> None:
    print("refusing: " + msg, file=sys.stderr)
    sys.exit(2)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", required=True)
    ap.add_argument("--key-id", required=True)
    ap.add_argument("--payload", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    repo = os.path.realpath(os.path.join(os.path.dirname(__file__), ".."))
    kp = os.path.realpath(os.path.expanduser(a.key))
    if kp.startswith(repo + os.sep):
        _die("the key is inside the repository working tree")
    if os.stat(kp).st_mode & (stat.S_IRGRP | stat.S_IROTH):
        _die("key file is group- or world-readable; chmod 600 it")
    with open(kp, "rb") as fh:
        seed = fh.read().strip()
    if len(seed) == 64:
        try:
            seed = bytes.fromhex(seed.decode())
        except (ValueError, UnicodeDecodeError):
            pass
    if len(seed) != 32:
        _die("key must be 32 raw bytes (or 64 hex chars)")
    sys.path.insert(0, repo)
    from src import l5_mandate_signature as MS
    from src import l5_btc5m_resident_arming as RA
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from cryptography.hazmat.primitives import serialization as S
    priv = ed25519.Ed25519PrivateKey.from_private_bytes(seed)
    pub = priv.public_key().public_bytes(S.Encoding.Raw,
                                         S.PublicFormat.Raw).hex()
    with open(a.payload, "r") as fh:
        payload = json.load(fh)
    doc = {"key_id": a.key_id, "payload": payload,
           "sig": priv.sign(MS.canonical_bytes(payload)).hex()}
    v = RA.verify(json.dumps(doc), now=dt.datetime.now(dt.timezone.utc),
                  deployment=str(payload.get("deployment") or ""),
                  keys={a.key_id: pub})
    if not v.get("ok"):
        _die("the executor would refuse this document: %s" % v.get("reason"))
    tmp = a.out + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(doc, fh, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, a.out)
    print("signed: %s  key_id: %s  public key: %s" % (a.out, a.key_id, pub))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
