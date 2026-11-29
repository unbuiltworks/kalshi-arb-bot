"""Durable campaign chain + authorization schedule (2026-11-29, default OFF).

Two independent, default-off pieces used by src/pmus_sports_two_sided.py:

1. CAMPAIGN CHAIN (PMUS_CAMPAIGN_CHAIN=<id>, PMUS_CAMPAIGN_CHAIN_ALLOWANCE_USD
   =<total>, optional PMUS_CAMPAIGN_CHAIN_SINCE=<ISO/epoch>). One campaign
   marker and one loss allowance for a whole chain of windows: the marker is
   the chain start and never moves at a window change, so the pilot meter,
   the campaign caps, the allocator and the loss stops keep counting the
   markets and the carried inventory of earlier windows of the same chain.
   A ledger on the volume (atomic write + fsync) records the chain identity
   and its last audited figures. Fail closed: an unreadable/corrupt ledger,
   another chain id, another allowance or start, an invalid configuration
   or a wall clock that went backwards -> no new exposure (completions are
   never refused by it).

2. SCHEDULE (lock value `schedule` + PMUS_TWO_SIDED_SUBMISSION_SCHEDULE=
   window:A/B,window:B/C,...). A finite list of authorized windows the
   running bot walks through by itself, no redeploy at a boundary. Each
   window 0 < len <= WINDOW_MAX_S, strictly ordered, non-overlapping
   (contiguous or gapped). Before the first: fully locked. Inside one: open.
   In a gap: completions only (held legs keep their maker completion bids).
   After the last end: completions only for the grace, then fully locked
   for good (no repeat). Malformed: fully locked. Requires a chain.
"""
from __future__ import annotations

import json
import os
import time
from decimal import Decimal as D
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

CHAIN_ENV = "PMUS_CAMPAIGN_CHAIN"
ALLOWANCE_ENV = "PMUS_CAMPAIGN_CHAIN_ALLOWANCE_USD"
SINCE_ENV = "PMUS_CAMPAIGN_CHAIN_SINCE"
SCHEDULE_ENV = "PMUS_TWO_SIDED_SUBMISSION_SCHEDULE"
SCHEDULE_LOCK = "schedule"
LEDGER_NAME = "campaign_chain.json"
#: a wall clock this far behind the last ledger write is a regression
CLOCK_TOL_S = float(os.getenv("PMUS_CAMPAIGN_CHAIN_CLOCK_TOL_S", "120"))
MAX_WINDOWS = 48
LEDGER_VERSION = 1


def _instant(raw: str) -> float:
    from datetime import datetime
    raw = raw.strip()
    try:
        return float(raw)
    except ValueError:
        pass
    d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("no timezone")
    return d.timestamp()


def iso(ts: float) -> str:
    from datetime import datetime, timezone
    return datetime.fromtimestamp(float(ts), timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------ schedule

def parse_schedule(raw: str, max_s: float) -> List[Tuple[float, float]]:
    """[(start, end), ...] or ValueError. Strict: every entry valid, in
    order, non-overlapping, each no longer than max_s."""
    raw = (raw or "").strip()
    if not raw:
        raise ValueError("schedule_empty")
    out: List[Tuple[float, float]] = []
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) > MAX_WINDOWS:
        raise ValueError("schedule_too_many_windows")
    for p in parts:
        if not p.lower().startswith("window:"):
            raise ValueError("schedule_entry_not_window")
        a, b = p[len("window:"):].split("/")
        s, e = _instant(a), _instant(b)
        if not (0 < e - s <= max_s):
            raise ValueError("schedule_window_length")
        if out and s < out[-1][1]:
            raise ValueError("schedule_overlapping_or_unordered")
        out.append((s, e))
    return out


def schedule_state(windows: List[Tuple[float, float]], now: float,
                   grace_s: float) -> Dict[str, Any]:
    """Same shape as lock_state: `new` / `all` / `why`, plus the current
    (or next / last) window as start/end and its index."""
    first, last = windows[0], windows[-1]
    base = {"schedule_n": len(windows)}
    if now < first[0]:
        return {"new": True, "all": True, "why": "schedule_not_started",
                "start": first[0], "end": first[1], "schedule_i": 0, **base}
    for i, (s, e) in enumerate(windows):
        if s <= now < e:
            return {"new": False, "all": False, "why": None, "start": s,
                    "end": e, "schedule_i": i, **base}
        if i + 1 < len(windows) and e <= now < windows[i + 1][0]:
            # a gap inside the chain: no new exposure, completions rest
            return {"new": True, "all": False, "why": "schedule_gap",
                    "start": s, "end": e, "schedule_i": i,
                    "next_start": windows[i + 1][0], **base}
    if now < last[1] + max(0.0, grace_s):
        return {"new": True, "all": False,
                "why": "schedule_completions_only", "start": last[0],
                "end": last[1], "schedule_i": len(windows) - 1, **base}
    return {"new": True, "all": True, "why": "schedule_ended",
            "start": last[0], "end": last[1],
            "schedule_i": len(windows) - 1, **base}


# ------------------------------------------------------------ chain config

def chain_on() -> bool:
    return bool((os.getenv(CHAIN_ENV) or "").strip())


def chain_config() -> Optional[Dict[str, Any]]:
    """None = the chain is off. Otherwise {id, allowance, since, error}:
    `error` set = configured but invalid (fail closed)."""
    cid = (os.getenv(CHAIN_ENV) or "").strip()
    if not cid:
        return None
    cfg: Dict[str, Any] = {"id": cid, "allowance": None, "since": None,
                           "error": None}
    try:
        a = D((os.getenv(ALLOWANCE_ENV) or "").strip())
        if not a.is_finite() or a <= 0:
            raise ValueError
        cfg["allowance"] = a
    except Exception:                                     # noqa: BLE001
        cfg["error"] = "chain_allowance_invalid"
        return cfg
    raw = (os.getenv(SINCE_ENV) or "").strip()
    if raw:
        try:
            cfg["since"] = _instant(raw)
        except Exception:                                 # noqa: BLE001
            cfg["error"] = "chain_since_invalid"
    return cfg


# ------------------------------------------------------------ ledger

def ledger_path(state_dir: Path) -> Path:
    return Path(state_dir) / LEDGER_NAME


def write_ledger(path: Path, doc: Mapping[str, Any]) -> None:
    """Atomic: write tmp, fsync, rename, fsync the directory."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # per-process tmp name (review 2026-11-29): two writers never share
    # one tmp file; a failed write/fsync leaves the old ledger untouched
    tmp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
    data = json.dumps(doc, default=str, sort_keys=True).encode()
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(str(tmp), str(path))
    except BaseException:
        try:
            os.unlink(str(tmp))
        except OSError:
            pass
        raise
    try:
        dfd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def read_ledger(path: Path) -> Tuple[Optional[Dict[str, Any]],
                                     Optional[str]]:
    """(doc, None), (None, None) when absent, (None, why) when unusable."""
    path = Path(path)
    if not path.exists():
        return None, None
    try:
        doc = json.loads(path.read_text())
        if not isinstance(doc, dict) or doc.get("v") != LEDGER_VERSION:
            return None, "chain_ledger_corrupt"
        float(doc["since"]), D(str(doc["allowance_usd"]))
        float(doc["last_wall"])
        str(doc["chain_id"])
        return doc, None
    except Exception:                                     # noqa: BLE001
        return None, "chain_ledger_unreadable"


def check_ledger(doc: Optional[Mapping[str, Any]], err: Optional[str],
                 cfg: Mapping[str, Any], now: float) -> Optional[str]:
    """Why the chain forbids new exposure, or None."""
    if cfg.get("error"):
        return str(cfg["error"])
    if err:
        return err
    if doc is None:
        return "chain_ledger_missing"
    if str(doc["chain_id"]) != str(cfg["id"]):
        return "chain_id_mismatch"
    if D(str(doc["allowance_usd"])) != cfg["allowance"]:
        return "chain_allowance_mismatch"
    if cfg.get("since") is not None and \
            abs(float(doc["since"]) - float(cfg["since"])) > 1e-6:
        return "chain_since_mismatch"
    if now < float(doc["last_wall"]) - CLOCK_TOL_S:
        return "chain_clock_regression"
    return None


def open_ledger(path: Path, cfg: Mapping[str, Any], now: float,
                default_since: Optional[float]) -> Tuple[
                    Optional[Dict[str, Any]], Optional[str]]:
    """Read the ledger, creating it for a NEW chain only when no ledger
    exists at all. A ledger of another chain is never overwritten (an
    operator removes it on purpose to start a new chain)."""
    doc, err = read_ledger(path)
    if doc is None and err is None and not cfg.get("error"):
        since = cfg.get("since")
        if since is None:
            since = default_since if default_since is not None else now
        doc = {"v": LEDGER_VERSION, "chain_id": cfg["id"],
               "since": float(since),
               "allowance_usd": str(cfg["allowance"]),
               "created_utc": iso(now), "last_wall": float(now),
               "updated_utc": iso(now), "realized_net_usd": None,
               "chain_worst_usd": None, "carried": [],
               "label": "chain ledger: identity + last audited figures; "
                        "realized = venue-reconciled settled only"}
        try:
            write_ledger(path, doc)
        except Exception:                                 # noqa: BLE001
            return None, "chain_ledger_write_failed"
    return doc, check_ledger(doc, err, cfg, now)


def chain_worst(markets: Mapping[str, Mapping[str, Any]],
                slugs: List[str]) -> D:
    """The chain's worst case from the book with gains NOT counted against
    losses beyond realized: settled markets net (realized), floored at 0
    in total (a gain never raises the room above the allowance); every
    unsettled market min(0, min(y, n) - cost) (unpaired contracts
    worthless, a locked pair edge not yet realized is not counted)."""
    settled, open_ = D(0), D(0)
    for s_ in slugs:
        mk = markets[s_]
        y, n = D(str(mk["pos"]["YES"])), D(str(mk["pos"]["NO"]))
        c = D(str(mk["cost"]["YES"])) + D(str(mk["cost"]["NO"]))
        px = mk.get("settle_px")
        if px is not None:
            settled += y * D(str(px)) + n * (1 - D(str(px))) - c
        else:
            open_ += min(D(0), min(y, n) - c)
    return min(D(0), settled) + open_


def carried(markets: Mapping[str, Mapping[str, Any]],
            slugs: List[str]) -> List[Dict[str, Any]]:
    out = []
    for s_ in slugs:
        mk = markets[s_]
        if mk.get("settle_px") is not None:
            continue
        y, n = D(str(mk["pos"]["YES"])), D(str(mk["pos"]["NO"]))
        rest = [o for o in (mk.get("orders") or {}).values() if o.get("open")]
        if y != n or rest:
            out.append({"market": s_, "yes": str(y), "no": str(n),
                        "resting": len(rest)})
    return out


# ------------------------------------------------------------ writer lease
LEASE_NAME = "writer.lease"
#: a lease not renewed for this long may be taken over by another process
LEASE_TTL_S = float(os.getenv("PMUS_STATE_LEASE_TTL_S", "90"))
LEASE_RENEW_S = 5.0
#: one owner per PROCESS (a restart is a new process with a new owner)
_PROCESS_OWNER: Dict[str, str] = {}


def process_owner() -> str:
    pid = os.getpid()
    if _PROCESS_OWNER.get("pid") != str(pid):
        import uuid
        _PROCESS_OWNER.update(pid=str(pid), owner="%s-%d" % (
            uuid.uuid4().hex[:12], pid))
    return _PROCESS_OWNER["owner"]


class Lease:
    """Single writer per state directory (review 2026-11-29; in force
    whenever the campaign chain is on). During an overlapping redeploy the
    new process waits until the old one has stopped renewing for TTL
    seconds; until then it may not trade (completions included) nor write
    the chain ledger. Acquisition is serialized with flock where the
    filesystem supports it; the content (owner + time) decides."""

    def __init__(self, state_dir: Path, owner: Optional[str] = None):
        self.path = Path(state_dir) / LEASE_NAME
        self.owner = owner or process_owner()
        self._ok_at: Optional[float] = None

    def _read(self) -> Optional[Dict[str, Any]]:
        try:
            d = json.loads(self.path.read_text())
            return d if isinstance(d, dict) and "owner" in d and \
                "t" in d else {"owner": None, "t": float("inf")}
        except FileNotFoundError:
            return None
        except Exception:                                 # noqa: BLE001
            # unreadable: nobody holds it knowably; treated as fresh for
            # LEASE_TTL_S from its mtime (never an instant takeover)
            try:
                return {"owner": None, "t": self.path.stat().st_mtime}
            except OSError:
                return None

    def held(self, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else float(now)
        if self._ok_at is not None and 0 <= now - self._ok_at < \
                LEASE_RENEW_S:
            return True
        self._ok_at = None
        lockf = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                import fcntl
                lockf = open(str(self.path) + ".lock", "a")
                fcntl.flock(lockf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (ImportError, OSError):
                if lockf is not None:
                    lockf.close()
                    return False          # another process is acquiring
            cur = self._read()
            if cur is not None and cur.get("owner") != self.owner:
                t = float(cur.get("t") or 0)
                if now < t + LEASE_TTL_S and now >= t - LEASE_TTL_S:
                    return False          # someone else's fresh lease
                if now < t - LEASE_TTL_S:
                    return False          # lease from the future: refuse
            write_ledger(self.path, {"owner": self.owner,
                                     "pid": os.getpid(), "t": now,
                                     "utc": iso(now)})
            if (self._read() or {}).get("owner") != self.owner:
                return False
            self._ok_at = now
            return True
        except Exception:                                 # noqa: BLE001
            return False
        finally:
            if lockf is not None:
                try:
                    lockf.close()
                except OSError:
                    pass
