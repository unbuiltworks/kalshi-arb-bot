#!/usr/bin/env python3
"""Regression guard against committing private data to this (public) repository.

Scans git-TRACKED files (``git ls-files``) for:

  LEAKED_ID        a venue order id that is on the hashed denylist of ids known
                   to have been published by mistake (never baselineable);
  PRIVATE_KEY_PEM  a PEM private-key block (never baselineable);
  CREDENTIAL       API-key / token shapes, or a long secret literal assigned to
                   a name containing KEY / SECRET / TOKEN / PASSWORD;
  PRIVKEY_HEX      a 64-hex value assigned to a private-key-like name;
  WALLET           a 0x-prefixed 40-hex address outside the test-vector
                   allowlist;
  KEYED_ID         a real-looking value under an order/account identifier key
                   (venue_order_id, order_id, orderId, client_order_id,
                   account, account_id, wallet, address, ...);
  VENUE_ID_TOKEN   a bare token with the venue order-id shape (12 upper-case
                   alphanumerics, mixed and interleaved), keyed or not;
  PROD_EXPORT      a file that looks like a raw production account/fill export:
                   a provenance marker saying Production (``_source`` /
                   ``source`` / ``environment``) together with at least one
                   non-synthetic identifier in the same file; or a data file
                   (json/jsonl/ndjson/csv/tsv/txt/log) whose path says
                   production / prod / account_export / fills_export and that
                   holds a non-synthetic identifier.

The values themselves are NEVER printed: findings carry path, rule, count and
line numbers only.

Pre-existing findings are pinned in ``private_data_guard_baseline.json`` (path,
git blob sha, per-rule counts -- no values).  The guard is a ratchet: a file
fails when it has more findings of a rule than its baseline entry, or has
findings and no entry.  A baselined file whose blob is unchanged is not
re-scanned.  That is also how large recordings are handled: nothing is exempt
by size or directory, but a large or gzipped file is only (re)scanned when its
content differs from the blob recorded in the baseline.

What is skipped, exactly:
  * files whose first 4 KiB contain a NUL byte (binary) -- reported as skipped;
  * the guard's own denylist and baseline files;
  * baselined files whose git blob sha is unchanged (already scanned in full
    when the baseline was written).  Clean files >= 256 KiB are pinned this
    way as well, with an empty findings map.

Usage:
  python3 tools/private_data_guard.py                  # check tracked tree
  python3 tools/private_data_guard.py --staged         # check staged files (pre-commit)
  python3 tools/private_data_guard.py --full           # ignore blob shortcut, rescan all
  python3 tools/private_data_guard.py --write-baseline # re-pin (review the diff!)
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = "tools/private_data_guard_baseline.json"
DENYLIST_PATH = "tools/private_data_guard_denylist.json"
SELF_SKIP = {BASELINE_PATH, DENYLIST_PATH}

NEVER_BASELINE = ("LEAKED_ID", "PRIVATE_KEY_PEM")
RULES = (
    "LEAKED_ID",
    "PRIVATE_KEY_PEM",
    "CREDENTIAL",
    "PRIVKEY_HEX",
    "WALLET",
    "KEYED_ID",
    "VENUE_ID_TOKEN",
    "PROD_EXPORT",
)

CHUNK_BYTES = 4 * 1024 * 1024
# Clean files at least this big are pinned in the baseline too (blob sha, no
# findings) so that the routine run does not re-read ~1.4 GB of recordings.
LARGE_BYTES = 256 * 1024
MAX_LINES_REPORTED = 5

# --------------------------------------------------------------------------
# Allowlists of synthetic / test forms
# --------------------------------------------------------------------------

SYNTHETIC_PREFIX = re.compile(
    r"^(syn|synthetic|test|fake|dummy|mock|example|sample|demo|fixture|placeholder|"
    r"redacted|xxx|your|changeme|todo|none|null|order|venue|acct|account|wallet|addr|"
    r"owner|maker|taker|user|buy|sell|bid|ask|yes|no|oid|vid|cid|id)[-_:.0-9a-z]*$",
    re.IGNORECASE,
)

# 0x addresses that are public constants or classic test vectors.  Stored as
# SHA-256 of the lower-cased address so that the list itself carries no address.
WALLET_ALLOW_SHA256: frozenset = frozenset()


def _low_entropy(value: str) -> bool:
    """True for obviously hand-written ids: few distinct characters, runs,
    or simple ascending/descending sequences."""
    v = value.lower()
    if v.startswith("0x"):
        v = v[2:]
    core = re.sub(r"[^0-9a-z]", "", v)
    if len(core) < 10:
        return True
    if len(set(core)) <= max(4, len(core) // 6):
        return True
    # repeated short motif ("abcabcabc", "1212121212", "deadbeefdeadbeef")
    for n in range(1, 9):
        if len(core) >= 2 * n and core == (core[:n] * (len(core) // n + 1))[: len(core)]:
            return True
    # monotone sequences ("0123456789ab", "1234567890123456", "abcdef0123456789")
    steps = 0
    for a, b in zip(core, core[1:]):
        if a.isdigit() and b.isdigit():
            d = (int(b) - int(a)) % 10
        else:
            d = ord(b) - ord(a)
        if d in (1, -1, 9) or (a in "9z" and b in "0a") or (a == "f" and b == "0") or (a == "9" and b == "a"):
            steps += 1
    if steps >= (len(core) - 1) * 0.8:
        return True
    return False


@lru_cache(maxsize=65536)
def is_synthetic(value: str) -> bool:
    v = value.strip()
    if not v:
        return True
    if SYNTHETIC_PREFIX.match(v):
        return True
    return _low_entropy(v)


# --------------------------------------------------------------------------
# Shapes
# --------------------------------------------------------------------------

TOKEN12 = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{12}(?![A-Za-z0-9])")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
HEX_LONG = re.compile(r"^(0x)?[0-9a-fA-F]{24,}$")
NUM_LONG = re.compile(r"^\d{15,}$")
WALLET_FULL = re.compile(r"^0x[0-9a-fA-F]{40}$")
WALLET_RE = re.compile(r"(?<![0-9A-Za-z])0x[0-9a-fA-F]{40}(?![0-9A-Fa-f])")


@lru_cache(maxsize=65536)
def venue_id_shaped(tok: str) -> bool:
    """12 upper-case alphanumerics that look machine-generated: starts with a
    letter, >=3 digits, >=3 letters, >=3 letter/digit alternations."""
    if len(tok) != 12 or not tok.isupper() or not tok[0].isalpha():
        return False
    digits = sum(c.isdigit() for c in tok)
    if digits < 3 or 12 - digits < 3:
        return False
    trans = sum(1 for a, b in zip(tok, tok[1:]) if a.isdigit() != b.isdigit())
    if trans < 3:
        return False
    return not is_synthetic(tok)


@lru_cache(maxsize=65536)
def real_looking_id(value: str) -> bool:
    """A value under an identifier key that looks issued by a venue/chain
    rather than written by hand."""
    v = value.strip()
    if len(v) < 10 or is_synthetic(v):
        return False
    if venue_id_shaped(v):
        return True
    if NUM_LONG.match(v) or UUID_RE.match(v) or HEX_LONG.match(v):
        return True
    # long opaque single token (no separators), mixed letters and digits
    if len(v) >= 20 and re.match(r"^[A-Za-z0-9+/=]+$", v) and re.search(r"\d", v) and re.search(r"[A-Za-z]", v):
        return len(set(v)) >= 12
    return False


ID_KEYS = (
    r"venue_order_id|venueOrderId|order_id|orderId|orderID|client_order_id|clientOrderId|"
    r"exchange_order_id|account|account_id|accountId|account_number|accountNumber|"
    r"wallet|wallet_address|walletAddress|address|funder|proxy_wallet"
)
KEYED_RE = re.compile(
    r"""(?<![A-Za-z0-9_])["']?(?:%s)["']?\s*[:=]\s*(?:[rbfu]?["']([^"'\n]{1,160})["']|(\d{15,})(?![\d.eE]))""" % ID_KEYS
)

PEM_RE = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")
TOKEN_SHAPES = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    r"AKIA[0-9A-Z]{16}"
    r"|gh[pousr]_[A-Za-z0-9]{36,}"
    r"|github_pat_[A-Za-z0-9_]{40,}"
    r"|sk-ant-[A-Za-z0-9_\-]{20,}"
    r"|sk-(?:proj-|live-)?[A-Za-z0-9]{32,}"
    r"|xox[baprs]-[A-Za-z0-9\-]{20,}"
    r"|AIza[0-9A-Za-z_\-]{35}"
    r"|eyJ[A-Za-z0-9_\-]{12,}\.eyJ[A-Za-z0-9_\-]{12,}\.[A-Za-z0-9_\-]{12,}"
    r")(?![A-Za-z0-9_])"
)
# NAME = "literal" where NAME contains a secret-ish word.  Covers Railway
# tokens (UUIDs assigned to *_TOKEN), venue API secrets, passwords.
# Matched from the secret-ish word forward (the name's prefix is recovered by
# walking backwards) so that the scan stays linear on large data files.
SECRET_ASSIGN = re.compile(
    r"""((?:SECRET|TOKEN|PASSWORD|PASSWD|API[_\-]?KEY|PRIVATE[_\-]?KEY|PRIV[_\-]?KEY|ACCESS[_\-]?KEY|SIGNING[_\-]?KEY|MNEMONIC|SEED_PHRASE)[A-Za-z0-9_\-]*)["']?\s*[:=]\s*[rbfu]?["']?([A-Za-z0-9+/=_\-]{20,})["']?""",
    re.IGNORECASE,
)
_NAME_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")
# names that contain a secret-ish word but denote a reference, not the secret
NOT_SECRET_NAME = re.compile(
    r"(?:_|-)?(?:ids?|sha(?:256)?|hash|digest|fingerprint|name|path|file|dir|env|var|url|uri|type|kind|count|"
    r"len|length|limit|budget|ttl|expiry|expires|version|field|header|label|source|status|state|public)s?$"
    r"|token_?id|public_?key|max_?tokens|tokens?_(?:in|out|used|per)",
    re.IGNORECASE,
)
HEX64 = re.compile(r"^(0x)?[0-9a-fA-F]{64}$")
PROD_MARKER = re.compile(
    r"""["'](?:_source|source|_provenance|environment|env)["']\s*:\s*["'][^"'\n]{0,200}?\b(?:[Pp]roduction|PRODUCTION|prod account|live account)\b"""
)
# ... or a data file whose NAME says it is a production/account export
PROD_PATH = re.compile(r"(?i)(?:^|[/_\-.])(?:production|prod|live_account|account_export|fills?_export|account_statement)(?:[/_\-.]|$)")
DATA_EXT = re.compile(r"(?i)\.(?:json|jsonl|ndjson|csv|tsv|txt|log)(?:\.gz)?$")
# identifier-ish words that are not secrets even when assigned to *_KEY names
_NOT_SECRET_VALUE = re.compile(r"^[A-Za-z_]+$|^[a-z0-9]+(?:[_\-][a-z0-9]+)+$|^[A-Z0-9]+(?:_[A-Z0-9]+)+$")


def secret_looking(value: str) -> bool:
    if value.isdigit() or is_synthetic(value):
        return False
    if UUID_RE.match(value) or re.match(r"^[0-9a-fA-F]{32,}$", value):
        return True
    if _NOT_SECRET_VALUE.match(value):
        return False
    classes = sum(bool(re.search(p, value)) for p in (r"[a-z]", r"[A-Z]", r"\d"))
    return classes >= 2 and len(set(value)) >= 10 and bool(re.search(r"\d", value))


# --------------------------------------------------------------------------
# Denylist of known-leaked ids (hashes only)
# --------------------------------------------------------------------------


def load_denylist(root: Path = REPO_ROOT) -> Tuple[bytes, frozenset]:
    p = root / DENYLIST_PATH
    if not p.exists():
        return b"", frozenset()
    d = json.loads(p.read_text())
    return d.get("salt", "").encode(), frozenset(d.get("sha256", []))


def hash_token(salt: bytes, tok: str) -> str:
    return hashlib.sha256(salt + tok.upper().encode()).hexdigest()


# --------------------------------------------------------------------------
# Scanner
# --------------------------------------------------------------------------


@dataclass
class FileResult:
    path: str
    counts: Counter = field(default_factory=Counter)
    lines: Dict[str, List[int]] = field(default_factory=dict)
    skipped: Optional[str] = None

    def add(self, rule: str, line) -> None:
        """``line`` is an int or a zero-argument callable (evaluated only for
        the first few findings of a rule, to keep big files linear)."""
        self.counts[rule] += 1
        ls = self.lines.setdefault(rule, [])
        if len(ls) < MAX_LINES_REPORTED:
            ls.append(line() if callable(line) else line)


class TextScanner:
    """Feed text chunks (split on line boundaries); collects findings."""

    def __init__(self, path: str, salt: bytes = b"", deny: frozenset = frozenset()):
        self.res = FileResult(path)
        self.salt, self.deny = salt, deny
        self._line0 = 1
        self._prod_marker_line: Optional[int] = None
        self._nonsynthetic_ids = 0
        self._seen_tokens: Dict[str, bool] = {}

    def _ln(self, text: str, pos: int):
        line0 = self._line0
        return lambda: line0 + text.count("\n", 0, pos)

    def feed(self, text: str) -> None:
        res = self.res
        # 12-char tokens: denylist + venue shape
        if True:
            for m in TOKEN12.finditer(text):
                tok = m.group(0)
                if tok.isdigit() or tok.isalpha():
                    continue
                if self.deny:
                    leaked = self._seen_tokens.get(tok)
                    if leaked is None:
                        leaked = hash_token(self.salt, tok) in self.deny
                        self._seen_tokens[tok] = leaked
                    if leaked:
                        res.add("LEAKED_ID", self._ln(text, m.start()))
                        self._nonsynthetic_ids += 1
                        continue
                if venue_id_shaped(tok):
                    res.add("VENUE_ID_TOKEN", self._ln(text, m.start()))
                    self._nonsynthetic_ids += 1
        for m in KEYED_RE.finditer(text):
            val = m.group(1) if m.group(1) is not None else m.group(2)
            if venue_id_shaped(val) or WALLET_FULL.match(val):
                continue  # already counted as VENUE_ID_TOKEN / WALLET
            if real_looking_id(val):
                res.add("KEYED_ID", self._ln(text, m.start()))
                self._nonsynthetic_ids += 1
        if "0x" in text:
            for m in WALLET_RE.finditer(text):
                addr = m.group(0)
                if is_synthetic(addr):
                    continue
                if hashlib.sha256(addr.lower().encode()).hexdigest() in WALLET_ALLOW_SHA256:
                    continue
                res.add("WALLET", self._ln(text, m.start()))
        if "PRIVATE KEY" in text:
            for m in PEM_RE.finditer(text):
                # a real block has base64 body on the following line
                tail = text[m.end(): m.end() + 200].lstrip("\\n\r\n \"'")
                if re.match(r"[A-Za-z0-9+/=]{40,}", tail):
                    res.add("PRIVATE_KEY_PEM", self._ln(text, m.start()))
        for m in TOKEN_SHAPES.finditer(text):
            if not is_synthetic(m.group(0).split("-")[-1].split("_")[-1]):
                res.add("CREDENTIAL", self._ln(text, m.start()))
        for m in SECRET_ASSIGN.finditer(text):
            name, val = m.group(1), m.group(2)
            i = m.start()
            while i > 0 and text[i - 1] in _NAME_CHARS and m.start() - i < 64:
                i -= 1
            name = text[i: m.start()] + name
            if HEX64.match(val) and re.search(r"PRIV|SECRET|SIGNING|SEED", name, re.I):
                if not is_synthetic(val):
                    res.add("PRIVKEY_HEX", self._ln(text, m.start()))
                continue
            if NOT_SECRET_NAME.search(name):
                continue
            if secret_looking(val):
                res.add("CREDENTIAL", self._ln(text, m.start()))
        if self._prod_marker_line is None:
            m = PROD_MARKER.search(text)
            if m:
                self._prod_marker_line = self._ln(text, m.start())()
        self._line0 += text.count("\n")

    def finish(self) -> FileResult:
        if self._nonsynthetic_ids > 0:
            if self._prod_marker_line is not None:
                self.res.add("PROD_EXPORT", self._prod_marker_line)
            elif PROD_PATH.search(self.res.path) and DATA_EXT.search(self.res.path):
                self.res.add("PROD_EXPORT", 0)
        return self.res


def scan_text(path: str, text: str, salt: bytes = b"", deny: frozenset = frozenset()) -> FileResult:
    s = TextScanner(path, salt, deny)
    s.feed(text)
    return s.finish()


def _chunks(fh: io.BufferedIOBase) -> Iterator[str]:
    carry = b""
    while True:
        buf = fh.read(CHUNK_BYTES)
        if not buf:
            break
        buf = carry + buf
        cut = buf.rfind(b"\n")
        if cut == -1 or len(buf) < CHUNK_BYTES:
            # no newline in a whole chunk (minified json): cut at a comma/space
            if len(buf) >= CHUNK_BYTES:
                cut = max(buf.rfind(b","), buf.rfind(b" "))
        if cut == -1 or len(buf) < CHUNK_BYTES:
            carry = buf
            continue
        carry = buf[cut + 1:]
        yield buf[: cut + 1].decode("latin-1")
    if carry:
        yield carry.decode("latin-1")


def scan_stream(path: str, fh, salt: bytes, deny: frozenset) -> FileResult:
    head = fh.read(4096)
    if b"\0" in head:
        return FileResult(path, skipped="binary")
    s = TextScanner(path, salt, deny)
    first = True

    class _Prefixed(io.RawIOBase):
        def __init__(self):
            self._head = head

        def read(self, n=-1):
            if self._head:
                h, self._head = self._head, b""
                return h + (fh.read(n - len(h)) if n > len(h) else b"")
            return fh.read(n)

    for chunk in _chunks(_Prefixed()):
        s.feed(chunk)
    return s.finish()


def scan_path(path: str, root: str, salt: bytes, deny: frozenset, staged: bool = False) -> FileResult:
    try:
        if staged:
            data = subprocess.run(["git", "show", ":" + path], cwd=root, capture_output=True, check=True).stdout
            if path.endswith(".gz"):
                data = gzip.decompress(data)
            return scan_stream(path, io.BytesIO(data), salt, deny)
        full = os.path.join(root, path)
        if os.path.islink(full) or not os.path.isfile(full):
            return FileResult(path, skipped="not a regular file")
        if path.endswith(".gz"):
            with gzip.open(full, "rb") as fh:
                return scan_stream(path, fh, salt, deny)
        with open(full, "rb") as fh:
            return scan_stream(path, fh, salt, deny)
    except Exception as exc:  # unreadable file must fail loudly, not pass silently
        return FileResult(path, skipped="error: %s" % type(exc).__name__)


def _scan_batch(args) -> List[Tuple[str, Dict[str, int], Dict[str, List[int]], Optional[str]]]:
    paths, root, staged = args
    salt, deny = load_denylist(Path(root))
    out = []
    for p in paths:
        r = scan_path(p, root, salt, deny, staged)
        out.append((r.path, dict(r.counts), r.lines, r.skipped))
    return out


# --------------------------------------------------------------------------
# Tree / baseline
# --------------------------------------------------------------------------


def tracked_files(root: Path = REPO_ROOT) -> Dict[str, str]:
    """path -> git blob sha of the index entry."""
    out = subprocess.run(["git", "ls-files", "-s", "-z"], cwd=root, capture_output=True, check=True).stdout
    files: Dict[str, str] = {}
    for rec in out.decode("utf-8", "surrogateescape").split("\0"):
        if not rec:
            continue
        meta, path = rec.split("\t", 1)
        mode, sha, _stage = meta.split()
        if mode == "160000":  # submodule
            continue
        files[path] = sha
    return files


def worktree_blob(root: Path, paths: List[str]) -> Dict[str, str]:
    """Blob sha of the working-tree content for paths git reports as modified."""
    if not paths:
        return {}
    out = subprocess.run(
        ["git", "hash-object", "--stdin-paths"], cwd=root, input="\n".join(paths).encode(), capture_output=True, check=True
    ).stdout.decode().split()
    return dict(zip(paths, out))


def modified_paths(root: Path) -> List[str]:
    out = subprocess.run(["git", "ls-files", "-m", "-z"], cwd=root, capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def staged_paths(root: Path) -> List[str]:
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"], cwd=root, capture_output=True, check=True
    ).stdout
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def load_baseline(root: Path = REPO_ROOT) -> Dict[str, dict]:
    p = root / BASELINE_PATH
    if not p.exists():
        return {}
    return json.loads(p.read_text()).get("files", {})


def scan_paths(paths: List[str], root: Path, staged: bool = False, jobs: Optional[int] = None) -> List[FileResult]:
    jobs = jobs or min(8, os.cpu_count() or 1)
    if not paths:
        return []
    sizes = []
    for p in paths:
        try:
            sizes.append((os.path.getsize(root / p), p))
        except OSError:
            sizes.append((0, p))
    sizes.sort(reverse=True)
    nb = max(1, min(len(paths), jobs * 8))
    batches: List[List[str]] = [[] for _ in range(nb)]
    load = [0] * nb
    for sz, p in sizes:  # greedy balance by size
        i = load.index(min(load))
        batches[i].append(p)
        load[i] += sz + 2000
    work = [(b, str(root), staged) for b in batches if b]
    results: List[FileResult] = []
    if jobs == 1 or len(paths) < 50:
        raw = [_scan_batch(w) for w in work]
    else:
        with ProcessPoolExecutor(max_workers=jobs) as ex:
            raw = list(ex.map(_scan_batch, work))
    for batch in raw:
        for path, counts, lines, skipped in batch:
            results.append(FileResult(path, Counter(counts), lines, skipped))
    results.sort(key=lambda r: r.path)
    return results


@dataclass
class Report:
    violations: List[Tuple[str, str, int, int, List[int]]]  # path, rule, found, allowed, lines
    scanned: int
    reused: int
    skipped: List[Tuple[str, str]]
    results: List[FileResult]


def check_tree(root: Path = REPO_ROOT, full: bool = False, staged: bool = False, jobs: Optional[int] = None) -> Report:
    baseline = load_baseline(root)
    if staged:
        todo = [p for p in staged_paths(root) if p not in SELF_SKIP]
        reused = 0
    else:
        files = tracked_files(root)
        mod = modified_paths(root)
        wt = worktree_blob(root, [p for p in mod if p in baseline and (root / p).is_file()])
        todo, reused = [], 0
        for path, sha in files.items():
            if path in SELF_SKIP:
                continue
            entry = baseline.get(path)
            if entry is not None and not full and wt.get(path, sha) == entry.get("blob"):
                reused += 1
                continue
            todo.append(path)
    results = scan_paths(todo, root, staged=staged, jobs=jobs)
    violations, skipped = [], []
    for r in results:
        if r.skipped:
            skipped.append((r.path, r.skipped))
            if r.skipped.startswith("error"):
                violations.append((r.path, "UNREADABLE", 1, 0, []))
            continue
        allowed = baseline.get(r.path, {}).get("findings", {})
        for rule, n in sorted(r.counts.items()):
            cap = 0 if rule in NEVER_BASELINE else int(allowed.get(rule, 0))
            if n > cap:
                violations.append((r.path, rule, n, cap, r.lines.get(rule, [])))
    return Report(violations, len(results), reused, skipped, results)


def write_baseline(root: Path = REPO_ROOT, jobs: Optional[int] = None) -> dict:
    files = tracked_files(root)
    todo = [p for p in files if p not in SELF_SKIP]
    results = scan_paths(todo, root, jobs=jobs)
    wt = worktree_blob(root, [p for p in modified_paths(root) if (root / p).is_file()])
    entries: Dict[str, dict] = {}
    hard = []
    for r in results:
        if r.skipped:
            continue
        if not r.counts:
            try:
                big = os.path.getsize(root / r.path) >= LARGE_BYTES
            except OSError:
                big = False
            if not big:
                continue
        for rule in NEVER_BASELINE:
            if r.counts.get(rule):
                hard.append((r.path, rule, r.counts[rule]))
        entries[r.path] = {
            "blob": wt.get(r.path, files[r.path]),
            "findings": {k: v for k, v in sorted(r.counts.items()) if k not in NEVER_BASELINE},
        }
    if hard:
        raise SystemExit("refusing to baseline never-baselineable findings: %r" % hard)
    totals: Counter = Counter()
    for e in entries.values():
        totals.update(e["findings"])
    doc = {
        "_comment": (
            "Pre-existing findings of tools/private_data_guard.py, pinned as path + git blob sha + "
            "per-rule counts (no values). A ratchet, not an approval: entries are legacy exposure to "
            "be reviewed. Regenerate with --write-baseline only after reviewing what changed."
        ),
        "version": 1,
        "totals": dict(sorted(totals.items())),
        "files": dict(sorted(entries.items())),
    }
    (root / BASELINE_PATH).write_text(json.dumps(doc, indent=0, sort_keys=False) + "\n")
    return doc


def format_report(rep: Report) -> str:
    out = []
    for path, rule, n, cap, lines in rep.violations:
        where = (" lines " + ",".join(map(str, lines)) + ("..." if n > len(lines) else "")) if lines else ""
        out.append("%s: %s x%d (baseline allows %d)%s" % (path, rule, n, cap, where))
    out.append(
        "private-data guard: %d violation(s); scanned %d file(s), %d unchanged baselined file(s) reused, %d skipped"
        % (len(rep.violations), rep.scanned, rep.reused, len(rep.skipped))
    )
    return "\n".join(out)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--staged", action="store_true", help="scan staged content only (pre-commit)")
    ap.add_argument("--full", action="store_true", help="rescan baselined files even if unchanged")
    ap.add_argument("--write-baseline", action="store_true")
    ap.add_argument("--jobs", type=int, default=None)
    ap.add_argument("--root", default=str(REPO_ROOT))
    a = ap.parse_args(argv)
    root = Path(a.root)
    if a.write_baseline:
        doc = write_baseline(root, a.jobs)
        print("baseline written: %d files, totals %s" % (len(doc["files"]), doc["totals"]))
        return 0
    rep = check_tree(root, full=a.full, staged=a.staged, jobs=a.jobs)
    print(format_report(rep))
    for path, why in rep.skipped:
        print("skipped: %s (%s)" % (path, why))
    return 1 if rep.violations else 0


if __name__ == "__main__":
    sys.exit(main())
