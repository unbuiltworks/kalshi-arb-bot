"""Shared plumbing for the L5 read-only recorder service.

KEYLESS BY CONSTRUCTION: standard library only, public unauthenticated GETs
only. Nothing in this package can sign a request or place an order, and it
reads no credential from the environment.

* Pacer        - one token bucket shared by every recorder PROCESS through an
                 flock'd state file: a global cap on public requests per
                 second, and a shared exponential back-off on any HTTP 429.
* get_json     - paced GET.
* RotatingWriter - hourly-rotated gzip JSONL; the open file is `*.part`.
"""
import fcntl
import gzip
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

UA = "research-client/1.0"


def data_dir():
    return os.environ.get("L5_REC_DIR", "/data")


def state_dir():
    d = os.path.join(data_dir(), "_state")
    os.makedirs(d, exist_ok=True)
    return d


def env_f(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


def heartbeat(name):
    p = os.path.join(state_dir(), name + ".hb")
    with open(p, "a"):
        os.utime(p, None)


def atomic_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh)
    os.replace(tmp, path)


class Pacer:
    """Cross-process request pacer. Every request reserves the next free
    slot (slots are 1/rps apart), so the TOTAL over all recorders never
    exceeds rps. A 429 pushes the next slot out by an exponentially growing
    back-off (or the server's Retry-After if longer) for everyone."""

    def __init__(self, path=None, rps=None, backoff_base=None,
                 backoff_max=None, clock=time.time, sleep=time.sleep):
        self.path = path or os.path.join(state_dir(), "pacer.json")
        self.rps = max(0.01, rps if rps is not None
                       else env_f("L5_REC_RPS", 3.0))
        self.base = (backoff_base if backoff_base is not None
                     else env_f("L5_REC_BACKOFF_S", 10.0))
        self.max = (backoff_max if backoff_max is not None
                    else env_f("L5_REC_BACKOFF_MAX_S", 300.0))
        self.clock, self.sleep = clock, sleep

    def _txn(self, fn):
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            raw = os.read(fd, 65536)
            try:
                st = json.loads(raw) if raw else {}
            except ValueError:
                st = {}
            out = fn(st)
            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
            os.write(fd, json.dumps(st).encode())
            return out
        finally:
            os.close(fd)

    def acquire(self, host=""):
        def reserve(st):
            now = self.clock()
            slot = max(now, float(st.get("next", 0.0)))
            st["next"] = slot + 1.0 / self.rps
            st["n"] = int(st.get("n", 0)) + 1
            h = st.setdefault("hosts", {})
            h[host] = int(h.get(host, 0)) + 1
            return slot - now
        wait = self._txn(reserve)
        if wait > 0:
            self.sleep(wait)
        return wait

    def penalize(self, retry_after=None):
        def pen(st):
            now = self.clock()
            prev = float(st.get("backoff", 0.0))
            # a burst of 429s inside one back-off counts once
            if now < float(st.get("until", 0.0)):
                st["n429"] = int(st.get("n429", 0)) + 1
                return prev
            b = min(self.max, max(self.base, prev * 2.0))
            if retry_after:
                b = min(self.max, max(b, float(retry_after)))
            st.update(backoff=b, until=now + b, last429=now,
                      n429=int(st.get("n429", 0)) + 1,
                      next=max(float(st.get("next", 0.0)), now + b))
            return b
        return self._txn(pen)

    def ok(self):
        """Forget the back-off level after a quiet period twice its size."""
        def dec(st):
            b = float(st.get("backoff", 0.0))
            if b and self.clock() > float(st.get("until", 0.0)) + 2 * b:
                st["backoff"] = 0.0
        # cheap shared-lock peek first: almost always nothing to do
        if self.snapshot().get("backoff"):
            self._txn(dec)

    def snapshot(self):
        """Read under a shared lock: a writer truncates before it writes."""
        try:
            with open(self.path) as fh:
                fcntl.flock(fh, fcntl.LOCK_SH)
                return json.load(fh)
        except (OSError, ValueError):
            return {}


_PACER = None
_PL = threading.Lock()


def pacer():
    global _PACER
    with _PL:
        if _PACER is None:
            _PACER = Pacer()
        return _PACER


def get_json(url, timeout=15, _pacer=None, _open=urllib.request.urlopen):
    """Paced public GET. Raises on any failure; a 429 additionally backs
    every recorder off."""
    p = _pacer or pacer()
    p.acquire(urllib.parse.urlsplit(url).netloc)
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with _open(req, timeout=timeout) as r:
            out = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            ra = None
            try:
                ra = float(e.headers.get("Retry-After"))
            except (TypeError, ValueError, AttributeError):
                pass
            p.penalize(ra)
        raise
    p.ok()
    return out


class RotatingWriter:
    """Hourly-rotated gzip JSONL. The file being written is
    `<prefix>_YYYYMMDD_HHMM.jsonl.gz.part`; it is renamed to `.jsonl.gz`
    when the hour changes or on close(). flush() ends a deflate block, so a
    `.part` cut off by a crash is readable up to the last flush. A header
    object (e.g. {"games": [...]}) is repeated at the top of every file."""

    def __init__(self, directory, prefix, clock=time.time):
        self.dir, self.prefix, self.clock = directory, prefix, clock
        os.makedirs(directory, exist_ok=True)
        self.header = None
        self._fh = self._part = self._bucket = None
        self._lock = threading.Lock()
        self.rows = 0
        for n in os.listdir(directory):          # leftovers of a crash
            if n.startswith(prefix + "_") and n.endswith(".part"):
                self._finalize(os.path.join(directory, n))

    @staticmethod
    def _finalize(part):
        final = part[:-len(".part")]
        if os.path.getsize(part) == 0:
            os.remove(part)
            return
        k = 0
        while os.path.exists(final):
            k += 1
            final = part[:-len(".jsonl.gz.part")] + "_%d.jsonl.gz" % k
        os.rename(part, final)

    def _open(self, now):
        stem = "%s_%s" % (self.prefix,
                          time.strftime("%Y%m%d_%H%M", time.gmtime(now)))
        path, k = os.path.join(self.dir, stem + ".jsonl.gz"), 0
        while os.path.exists(path) or os.path.exists(path + ".part"):
            k += 1
            path = os.path.join(self.dir, "%s_%d.jsonl.gz" % (stem, k))
        self._part = path + ".part"
        self._fh = gzip.open(self._part, "wt")
        self._bucket = int(now // 3600)
        if self.header is not None:
            self._fh.write(json.dumps(self.header) + "\n")

    def _close(self):
        if self._fh is not None:
            self._fh.close()
            self._finalize(self._part)
            self._fh = self._part = None

    def set_header(self, obj):
        """New header; written now (if a file is open) and at the top of
        every later file."""
        with self._lock:
            self.header = obj
            if self._fh is not None:
                self._fh.write(json.dumps(obj) + "\n")

    def write(self, obj):
        with self._lock:
            now = self.clock()
            if self._fh is None or int(now // 3600) != self._bucket:
                self._close()
                self._open(now)
            self._fh.write(json.dumps(obj) + "\n")
            self.rows += 1

    def flush(self):
        with self._lock:
            if self._fh is not None:
                self._fh.flush()      # GzipFile.flush = Z_SYNC_FLUSH

    def close(self):
        with self._lock:
            self._close()


def read_jsonl(path):
    """Rows of a (possibly crash-truncated) .jsonl / .jsonl.gz[.part]."""
    gz = ".gz" in os.path.basename(path)
    try:
        with (gzip.open(path, "rt") if gz else open(path)) as fh:
            for line in fh:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except (EOFError, OSError, zlib.error):
        return


class Stop:
    """SIGTERM/SIGINT -> .set; sleeps are interruptible."""

    def __init__(self):
        import signal
        self.ev = threading.Event()
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *_: self.ev.set())

    def __bool__(self):
        return self.ev.is_set()

    def wait(self, s):
        return self.ev.wait(max(0.0, s))
