"""Fail-closed single-writer lease on the sports bot's state volume.

2026-11-29 safety correction. Production restarts ON_FAILURE with a 30 s
drain and one replica, so an old and a new process can briefly share
STATE_DIR. Only the process holding this lease may send orders; every other
process is cancel-only until the lease is free.

Two locks, both required:
  * fcntl.flock(LOCK_EX) on STATE_DIR/writer.lock, held for the process
    lifetime (same host / same kernel);
  * STATE_DIR/writer.lease, JSON {pid, host, boot_id, heartbeat}, rewritten
    every HEARTBEAT_S. Another holder whose heartbeat is younger than TTL_S
    keeps the lease (covers a volume shared across hosts, where flock may
    not be enforced). A stale lease (heartbeat older than TTL_S) is taken
    over.

held() is False unless this process wrote the lease file, still finds its
own boot_id in it, and wrote it less than TTL_S ago: a stalled heartbeat,
a takeover or an unreadable file all mean "not held". Never blocks cancels:
callers check held() only before PLACING.
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Optional

try:
    import fcntl
except ImportError:                                       # pragma: no cover
    fcntl = None  # type: ignore

TTL_S = float(os.getenv("PMUS_WRITER_LEASE_TTL_S", "60"))
HEARTBEAT_S = float(os.getenv("PMUS_WRITER_LEASE_HEARTBEAT_S", "10"))
#: PRE-SEND FENCING (29 Nov). A taker waits TTL_S PLUS this margin, and the
#: margin is never below two heartbeat periods: a holder whose own
#: heartbeat is younger than TTL_S may still be about to send, so the gap
#: between "the holder stops sending" (TTL_S) and "a taker may start"
#: (TTL_S + margin) is at least 2 x HEARTBEAT_S.
TAKEOVER_MARGIN_S = float(os.getenv("PMUS_WRITER_LEASE_TAKEOVER_MARGIN_S",
                                    "0") or 0)
#: a lease heartbeat this far in the future is clock skew, not freshness
CLOCK_SKEW_S = 5.0


class WriterLease:
    def __init__(self, state_dir: Path, ttl_s: float = TTL_S,
                 clock: Callable[[], float] = time.time,
                 log: Optional[Callable[..., None]] = None,
                 heartbeat_s: float = HEARTBEAT_S,
                 takeover_margin_s: Optional[float] = None) -> None:
        self.heartbeat_s = float(heartbeat_s)
        self.takeover_margin_s = max(
            2.0 * self.heartbeat_s,
            float(TAKEOVER_MARGIN_S if takeover_margin_s is None
                  else takeover_margin_s))
        self.dir = Path(state_dir)
        self.lock_path = self.dir / "writer.lock"
        self.lease_path = self.dir / "writer.lease"
        self.ttl_s = float(ttl_s)
        self.clock = clock
        self.log = log or (lambda *a, **k: None)
        self.boot_id = uuid.uuid4().hex
        self._fd: Optional[int] = None
        self._held = False
        self._wrote_at: Optional[float] = None
        self._mu = threading.RLock()
        self._stop = threading.Event()
        self.why: Optional[str] = "not_acquired"

    # ----------------------------------------------------------- internals
    def _read(self) -> Optional[Dict[str, Any]]:
        try:
            doc = json.loads(self.lease_path.read_text())
            return doc if isinstance(doc, dict) else {}
        except FileNotFoundError:
            return None
        except Exception:                                 # noqa: BLE001
            return {}                       # unreadable: treat as foreign

    def _write(self) -> None:
        now = self.clock()
        tmp = self.lease_path.with_name(
            "writer.lease.%d.%s.tmp" % (os.getpid(), self.boot_id[:8]))
        tmp.write_text(json.dumps({
            "pid": os.getpid(), "host": socket.gethostname(),
            "boot_id": self.boot_id, "heartbeat": now}))
        os.replace(tmp, self.lease_path)
        self._wrote_at = now

    def _flock(self) -> bool:
        if self._fd is not None:
            return True
        if fcntl is None:
            return False                    # fail closed: no lock primitive
        self.dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.lock_path), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        return True

    def _unflock(self) -> None:
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            except Exception:                             # noqa: BLE001
                pass
            os.close(self._fd)
            self._fd = None

    def _lose(self, why: str) -> None:
        if self._held:
            self.log("WRITER_LEASE_LOST", why=why, boot_id=self.boot_id,
                     label="cancel-only: no new orders until the lease "
                           "is held again")
        self._held = False
        self.why = why

    # -------------------------------------------------------------- public
    def try_acquire(self) -> bool:
        with self._mu:
            try:
                if not self._flock():
                    self._lose("flock_held_by_other_process")
                    return False
                doc = self._read()
                if doc is not None and doc.get("boot_id") != self.boot_id:
                    try:
                        hb = float(doc.get("heartbeat"))
                    except Exception:                     # noqa: BLE001
                        hb = None
                    age = None if hb is None else self.clock() - hb
                    wait = self.ttl_s + self.takeover_margin_s
                    if age is None or age < wait:         # future = fresh
                        # an unreadable lease could be a live holder's
                        # torn write: it is left alone until it is stale
                        # by its file time
                        why = "lease_fresh_other_holder"
                        if age is None:
                            why = "lease_unreadable"
                            try:
                                mt = self.lease_path.stat().st_mtime
                                if self.clock() - mt >= wait:
                                    why = None
                            except Exception:             # noqa: BLE001
                                pass
                        if why is not None:
                            self._unflock()
                            self._lose(why)
                            return False
                    if age is not None:
                        self.log("WRITER_LEASE_TAKEOVER",
                                 stale_s=round(age, 1), prev=doc,
                                 boot_id=self.boot_id)
                self._write()
                if not self._held:
                    self.log("WRITER_LEASE_ACQUIRED", boot_id=self.boot_id,
                             pid=os.getpid())
                self._held = True
                self.why = None
                return True
            except Exception as exc:                      # noqa: BLE001
                self._lose("lease_error:%s" % type(exc).__name__)
                return False

    def heartbeat(self) -> bool:
        """Refresh the lease (or try to take it when free). False = not
        held after this call."""
        with self._mu:
            if not self._held:
                return self.try_acquire()
            try:
                doc = self._read()
                if not doc or doc.get("boot_id") != self.boot_id:
                    self._lose("lease_taken_over" if doc else "lease_missing")
                    self._unflock()
                    return False
                self._write()
                return True
            except Exception as exc:                      # noqa: BLE001
                self._lose("heartbeat_error:%s" % type(exc).__name__)
                return False

    def held(self) -> bool:
        with self._mu:
            if not self._held or self._wrote_at is None:
                return False
            if self.clock() - self._wrote_at >= self.ttl_s:
                self._lose("own_heartbeat_stale")
                return False
            return True

    def confirm_for_send(self) -> bool:
        """Called RIGHT BEFORE every venue send (never before a cancel).
        True only if held() AND the lease file, reread now, still names our
        own boot_id with a heartbeat younger than TTL_S. Never writes the
        lease: a stalled process that resumes after a takeover finds the
        other holder's boot_id here and sends nothing."""
        with self._mu:
            if not self.held():
                return False
            doc = self._read()
            if not doc or doc.get("boot_id") != self.boot_id:
                self._lose("lease_taken_over" if doc else "lease_missing")
                return False
            try:
                age = self.clock() - float(doc.get("heartbeat"))
            except Exception:                             # noqa: BLE001
                self._lose("lease_heartbeat_unreadable")
                return False
            if not (-CLOCK_SKEW_S <= age < self.ttl_s):
                self._lose("lease_heartbeat_not_fresh")
                return False
            return True

    def release(self) -> None:
        with self._mu:
            self._stop.set()
            try:
                doc = self._read()
                if doc and doc.get("boot_id") == self.boot_id:
                    self.lease_path.unlink()
            except Exception:                             # noqa: BLE001
                pass
            self._held = False
            self.why = "released"
            self._unflock()

    def start(self, every_s: float = HEARTBEAT_S) -> threading.Thread:
        def run() -> None:
            while not self._stop.wait(every_s):
                self.heartbeat()
        th = threading.Thread(target=run, name="writer-lease", daemon=True)
        th.start()
        return th
