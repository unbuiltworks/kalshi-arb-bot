"""Committed analysis/evidence data must not carry raw venue order ids or
unlisted wallet addresses. See docs/security/ORDER_ID_EXPOSURE.md."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "check_no_raw_ids", ROOT / "scripts" / "check_no_raw_ids.py")
G = importlib.util.module_from_spec(_spec)
sys.modules["check_no_raw_ids"] = G
_spec.loader.exec_module(G)

# Synthetic values built at runtime so this file never holds a matching token.
FAKE_OID = "DV" + "QZ9" * 3 + "X"          # DV + 10 chars
FAKE_WALLET = "0x" + "ab" * 20


def test_tracked_analysis_and_data_are_clean():
    findings = G.scan(ROOT)
    assert findings == [], "\n".join(f"{r}:{n}: {k} {m}" for r, n, k, m in findings)


def test_raw_order_id_is_flagged_and_masked():
    out = G.scan_bytes("analysis/x.json", f'{{"id": "{FAKE_OID}"}}'.encode())
    assert [k for _, _, k, _ in out] == ["raw_venue_order_id"]
    assert FAKE_OID not in out[0][3]


def test_hashed_token_and_near_misses_pass():
    ok = [
        '{"id": "oid-1a2b3c4d"}',
        "DVQZ9QZ9QZ9",            # DV + 9
        "DVQZ9QZ9QZ9QZ",          # DV + 11
        "XDVQZ9QZ9QZ9X",          # embedded in a longer token
        "DVqz9qz9qz9x",           # lower case is not the venue form
        "0x" + "ab" * 32,         # 64-hex condition id / tx hash
        "0x" + "ab" * 19,         # too short
    ]
    for s in ok:
        assert G.scan_bytes("analysis/x.txt", s.encode()) == [], s


def test_unlisted_wallet_flagged_but_allowlisted_and_public_tapes_pass():
    line = f'{{"wallet": "{FAKE_WALLET}"}}'.encode()
    assert [k for *_, k, _ in G.scan_bytes("data/l5/x.json", line)] == [
        "unlisted_wallet_address"]
    assert G.scan_bytes("data/traders/someone/raw/x.json", line) == []
    pub = next(iter(G.PUBLIC_WALLETS)).upper().replace("0X", "0x")
    assert G.scan_bytes("analysis/x.md", pub.encode()) == []


def test_raw_order_id_flagged_even_in_public_tapes():
    assert G.scan_bytes("data/traders/x/raw.json", FAKE_OID.encode())
