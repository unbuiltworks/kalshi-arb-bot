#!/usr/bin/env python3
"""Verify the lane's L5_RUNTIME_ATTEST line against an arming package.

OFFLINE / READ-ONLY. Inputs:
  --logs   a text file holding read-only Railway get-logs output (the
           LAST L5_RUNTIME_ATTEST line in it is used)
  --package  the JSON printed by scripts/l5_btc5m_arming_package.py
  --sha    expected git SHA (RAILWAY_GIT_COMMIT_SHA)
  --expect KEY=VALUE (repeatable; VALUE "<unset>" means must be absent)

Prints PASS/FAIL per key and exits 0 only when every check passes. It
never reads environment variables or credentials: documents are compared
by sha256 only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from typing import Any, Dict, List, Optional, Tuple

KIND = "L5_RUNTIME_ATTEST"
UNSET = "<unset>"
#: generator variable -> attested key(s); the fleet maps the BTC5M
#: approval into the child as L5_CAMPAIGN_APPROVAL, so either may carry it.
HASHED = {
    "L5_PERSISTENT_ENVELOPE": ("L5_PERSISTENT_ENVELOPE",),
    "L5_CAMPAIGN_APPROVAL_BTC5M": ("L5_CAMPAIGN_APPROVAL",
                                   "L5_CAMPAIGN_APPROVAL_BTC5M"),
    "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN": ("L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN",),
    "L5_BTC5M_CAMPAIGN_LOSS_HALT": ("L5_BTC5M_CAMPAIGN_LOSS_HALT",),
}
VALUED = ("L5_BTC5M_NOT_AFTER", "L5_LIVE_AUTH_NOT_AFTER")


def last_attest(text: str) -> Optional[Dict[str, Any]]:
    found = None
    for ln in text.splitlines():
        i = ln.find(KIND + " {")
        if i < 0:
            continue
        try:
            d = json.loads(ln[i + len(KIND) + 1:])
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("keys"), dict):
            found = d
    return found


def _canon(m: Any) -> str:
    return json.dumps(m, sort_keys=True, separators=(",", ":"))


def _val(keys: Dict[str, Any], k: str) -> Optional[str]:
    e = keys.get(k)
    return e.get("value") if isinstance(e, dict) else None


def verify(att: Dict[str, Any], package: Optional[Dict[str, Any]],
           sha: Optional[str], expect: Dict[str, str]
           ) -> List[Tuple[str, bool, str]]:
    keys = att["keys"]
    rows: List[Tuple[str, bool, str]] = []
    h = hashlib.sha256(_canon(keys).encode()).hexdigest()
    rows.append(("map_sha256", h == att.get("map_sha256"),
                 "recomputed" if h == att.get("map_sha256") else "MISMATCH"))
    if sha:
        got = _val(keys, "RAILWAY_GIT_COMMIT_SHA") or ""
        ok = bool(got) and (got.startswith(sha) or sha.startswith(got))
        rows.append(("RAILWAY_GIT_COMMIT_SHA", ok, "got %s" % (got or UNSET)))
    if package:
        var = package.get("variables", package)
        for gk, aks in HASHED.items():
            if gk not in var:
                continue
            want = hashlib.sha256(var[gk].encode()).hexdigest()
            hits = [a for a in aks if isinstance(keys.get(a), dict)
                    and keys[a].get("sha256") == want]
            rows.append((gk, bool(hits),
                         ("match via %s" % hits[0]) if hits
                         else "hash differs or unset"))
        for k in VALUED:
            if k in var:
                got = _val(keys, k)
                rows.append((k, got == var[k], "got %s want %s"
                             % (got or UNSET, var[k])))
        for k, v in (package.get("also") or {}).items():
            if k.startswith("L5_") and k not in expect:
                expect = dict(expect, **{k: v})
    for k, v in expect.items():
        if k not in keys:
            rows.append((k, False, "not in the attested allowlist"))
            continue
        got = _val(keys, k)
        ok = (keys[k] is None) if v == UNSET else (got == v)
        rows.append((k, ok, "got %s want %s" % (
            UNSET if keys[k] is None else got, v)))
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--logs", required=True)
    ap.add_argument("--package")
    ap.add_argument("--sha")
    ap.add_argument("--expect", action="append", default=[])
    a = ap.parse_args(argv)
    with open(a.logs, encoding="utf-8", errors="replace") as f:
        att = last_attest(f.read())
    if att is None:
        print("FAIL  attestation  no L5_RUNTIME_ATTEST line in logs")
        return 2
    pkg = None
    if a.package:
        with open(a.package, encoding="utf-8") as f:
            pkg = json.load(f)
    exp = {}
    for e in a.expect:
        k, _, v = e.partition("=")
        exp[k.strip()] = v
    rows = verify(att, pkg, a.sha, exp)
    for k, ok, why in rows:
        print("%s  %s  %s" % ("PASS" if ok else "FAIL", k, why))
    allok = all(ok for _, ok, _ in rows)
    print("OVERALL %s (%d checks, attest reason=%s)"
          % ("PASS" if allok else "FAIL", len(rows), att.get("reason")))
    return 0 if allok else 1


if __name__ == "__main__":
    raise SystemExit(main())
