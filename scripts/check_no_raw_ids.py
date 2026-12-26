#!/usr/bin/env python3
"""Fail if raw venue order ids or unlisted wallet addresses are committed.

Guard for docs/security/ORDER_ID_EXPOSURE.md. Scans committed analysis and
evidence data (tracked files under ``analysis/`` and ``data/``) for:

* raw venue order ids: ``DV`` followed by exactly 10 upper-case
  alphanumerics, as a standalone token (the form the venue returns and that
  was once committed under analysis/l5/btc5m/evidence/). Committed data must
  carry ``order_token()`` hashes instead ("oid-" + sha256[:8], see
  src/l5_btc5m_capacity_report.py);
* wallet-address-like tokens: ``0x`` + exactly 40 hex digits, as a
  standalone token (so 64-hex condition ids / tx hashes are not matched),
  unless the address is in PUBLIC_WALLETS below or the file sits under a
  path in PUBLIC_TAPE_DIRS (public third-party trade tapes whose
  counterparty addresses are arbitrary public wallets).

Our own account identifiers never belong in either list. Add an address to
PUBLIC_WALLETS only when it is verifiably public third-party or contract
data, with a label saying what it is.

Usage:
  python3 scripts/check_no_raw_ids.py            # scan tracked analysis/ data/
  python3 scripts/check_no_raw_ids.py FILE...    # scan given files (pre-commit)

Gzip files (.gz) are scanned decompressed; other binaries are skipped.

Exit status 0 when clean, 1 when anything is flagged. Findings print as
``path:line: kind`` with the matched value masked, so the output itself does
not re-expose ids.

Pre-commit install (manual, opt-in; nothing installs this for you):
  create "$(git rev-parse --git-path hooks)/pre-commit" containing

      #!/bin/sh
      git diff --cached --name-only --diff-filter=ACM -z -- analysis data |
        xargs -0 -r python3 scripts/check_no_raw_ids.py

  and make it executable (chmod +x). Note this scans the working-tree copy
  of each staged file.
"""
from __future__ import annotations

import gzip
import re
import subprocess
import sys
from pathlib import Path

SCAN_ROOTS = ("analysis", "data")

RAW_ORDER_ID = re.compile(rb"(?<![A-Za-z0-9])DV[A-Z0-9]{10}(?![A-Za-z0-9])")
WALLET = re.compile(rb"(?<![A-Za-z0-9])0x[0-9a-fA-F]{40}(?![A-Za-z0-9])")

# Known public third-party wallets / contracts (lower-case) -> what they are.
PUBLIC_WALLETS = {
    "0xb945945d5bcaf7b56834d4da8cdf8f8f94b2db68":
        "L5 reference trader, public Polymarket data-api activity",
    "0xeebde7a0e019a63e6b476eb425505b7b3e6eba30":
        "Bonereaper reference trader (public)",
    "0xf705fa045201391d9632b7f3cde06a5e24453ca7":
        "public reference trader (data/traders/0xf705fa04)",
    "0x63ce342161250d705dc0b16df89036c8e5f9ba9a":
        "competitor 0x8dxd (public)",
    "0x2791bca1f2de4661ed88a30c99a7a9449aa84174":
        "USDC.e token contract (Polygon), CLOB rewards asset",
    "0xc011a7e12a19f7b1f670d46f03b03f3342e82dfb":
        "Polymarket CLOB rewards asset contract (public market metadata)",
    "0xc5d563a36ae78145c45a50134d48a1215220f80a":
        "Polymarket neg-risk CTF exchange contract",
    "0xe111180000d2663c0091e4f400237545b87b996b":
        "Polymarket exchange contract (public on-chain)",
    "0xada100874d00e3331d00f2007a9c336a65009718":
        "PositionSplit stakeholder contract (public on-chain)",
    "0x3a9418b2651c8164db5ebc56f12008137865e0f7":
        "possible reward distributor (public on-chain)",
}
# Bosona / almach (analysis/l5/btc5m/bosona/) are public third-party wallets
# (issue #251). They are committed only in abbreviated form (0xc2ad...40ed,
# 0x3725...ad88), which the pattern does not match; add the full addresses
# here with a label if they are ever committed in full.

# Public third-party trade tapes: every counterparty there is a public wallet.
PUBLIC_TAPE_DIRS = (
    "data/traders/",
    # public Polymarket sports trade prints; proxyWallet = public counterparty
    "data/transfer_backtest/sports_trades.jsonl.gz",
)


def _mask(b: bytes) -> str:
    s = b.decode("ascii", "replace")
    return s[:4] + "..." + s[-2:]


def scan_bytes(rel: str, data: bytes) -> list[tuple[str, int, str, str]]:
    out = []
    public_tape = rel.replace("\\", "/").startswith(PUBLIC_TAPE_DIRS)
    hits = [(m.start(), "raw_venue_order_id", m.group())
            for m in RAW_ORDER_ID.finditer(data)]
    if not public_tape and b"0x" in data:
        hits += [(m.start(), "unlisted_wallet_address", m.group())
                 for m in WALLET.finditer(data)
                 if m.group().decode().lower() not in PUBLIC_WALLETS]
    line, last = 1, 0
    for pos, kind, val in sorted(hits):
        line += data.count(b"\n", last, pos)
        last = pos
        out.append((rel, line, kind, _mask(val)))
    return sorted(out)


def tracked_files(root: Path) -> list[str]:
    res = subprocess.run(["git", "ls-files", "-z", "--", *SCAN_ROOTS],
                         cwd=root, capture_output=True, check=True)
    return [p for p in res.stdout.decode().split("\0") if p]


def scan(root: Path, files: list[str] | None = None):
    findings = []
    for rel in files if files is not None else tracked_files(root):
        p = root / rel
        if not p.is_file():
            continue
        data = p.read_bytes()
        if rel.endswith(".gz"):
            try:
                data = gzip.decompress(data)
            except (OSError, EOFError):
                pass
        if b"\0" in data[:8192]:  # binary
            continue
        findings += scan_bytes(rel, data)
    return findings


def main(argv: list[str]) -> int:
    root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"],
                               capture_output=True, text=True,
                               check=True).stdout.strip())
    files = None
    if argv:
        files = [str(Path(a).resolve().relative_to(root)) for a in argv]
    findings = scan(root, files)
    for rel, n, kind, masked in findings:
        print(f"{rel}:{n}: {kind} {masked}")
    if findings:
        print(f"{len(findings)} finding(s); hash order ids with "
              "l5_btc5m_capacity_report.order_token() and see "
              "docs/security/ORDER_ID_EXPOSURE.md", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
