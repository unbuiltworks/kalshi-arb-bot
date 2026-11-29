"""L5 read-only recorder service: one supervisor, four keyless recorders.

  sports   two-venue moneylines            rec_pairs.py sports
  soccer   two-venue three-way legs        rec_pairs.py soccer
  mkts     spread/total/prop pairs         rec_mkts.py
  crypto   up/down books, programme rows,  rec_crypto.py
           reference index

The supervisor
  * runs each recorder as a child process and restarts any that exits or
    whose heartbeat goes stale (L5_REC_STALL_S);
  * rebuilds the slates from the public event listing every L5_REC_SLATE_S;
  * bounds the data directory (L5_REC_RETENTION_DAYS, L5_REC_MAX_GB; oldest
    closed files are deleted first);
  * serves GET /healthz, and - only when L5_REC_TOKEN is set - a read-only
    token-protected file listing/download (GET /files, GET /files/<path>);
  * logs one status line per minute.

READ-ONLY AND KEYLESS: standard library only, public unauthenticated GETs,
no credential is read, nothing here can sign or place an order. The one
optional secret-like variable, L5_REC_TOKEN, only guards downloads of the
recordings this service itself wrote.

Environment (defaults): L5_REC_DIR=/data  PORT=8080  L5_REC_ENABLE=sports,
soccer,mkts,crypto  L5_REC_RPS=3  L5_REC_SLATE_S=1800  L5_REC_SLICE_S=1800
L5_REC_RETENTION_DAYS=7  L5_REC_MAX_GB=5  L5_REC_STALL_S=600
L5_REC_SPORTS_MAX=20  L5_REC_SOCCER_MAX=12  L5_REC_MKTS_MAX=16
L5_REC_BACKOFF_S=10  L5_REC_BACKOFF_MAX_S=300  L5_REC_RUN_UID=10001
L5_REC_TOKEN=(unset: downloads disabled)."""
import hmac
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import rec_common as C  # noqa: E402

PY = [sys.executable, "-I"]
SPECS = {
    "sports": PY + [os.path.join(HERE, "rec_pairs.py"), "sports"],
    "soccer": PY + [os.path.join(HERE, "rec_pairs.py"), "soccer"],
    "mkts": PY + [os.path.join(HERE, "rec_mkts.py")],
    "crypto": PY + [os.path.join(HERE, "rec_crypto.py")],
}
SLATE_CMD = PY + [os.path.join(HERE, "rec_slates.py")]


def data_files(root):
    """[(relpath, size, mtime)] of recordings: only `*.jsonl.gz[.part]`
    outside _state. Nothing else is ever listed, served or deleted."""
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in ("_state", "lost+found")]
        for n in files:
            if not n.endswith((".jsonl.gz", ".jsonl.gz.part")):
                continue
            p = os.path.join(d, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append((os.path.relpath(p, root), st.st_size, st.st_mtime))
    return out


def enforce_retention(root, max_age_s, max_bytes, now=None):
    """Deletes closed recordings older than max_age_s, then the oldest
    closed ones until the directory is within max_bytes. A `.part` file is
    in use and is only removed once it is 2 h stale. -> deleted relpaths."""
    now = now or time.time()
    files = sorted(data_files(root), key=lambda f: f[2])
    total = sum(f[1] for f in files)
    gone = []

    def closed(f):
        return not f[0].endswith(".part") or now - f[2] > 7200
    for f in files:
        if not closed(f):
            continue
        if now - f[2] > max_age_s or total > max_bytes:
            try:
                os.remove(os.path.join(root, f[0]))
            except OSError:
                continue
            total -= f[1]
            gone.append(f[0])
    return gone


class Child:
    def __init__(self, name, cmd):
        self.name, self.cmd = name, cmd
        self.proc = None
        self.starts = self.restarts = 0
        self.started = self.next_start = 0.0
        self.delay = 1.0
        self.last_exit = None


class Supervisor:
    def __init__(self, root=None, specs=None, slate_cmd=None, env=None,
                 clock=time.time):
        self.root = root or C.data_dir()
        os.makedirs(os.path.join(self.root, "_state"), exist_ok=True)
        self.clock = clock
        self.env = dict(os.environ if env is None else env,
                        L5_REC_DIR=self.root)
        self.env.pop("L5_REC_TOKEN", None)       # children never see it
        enabled = [x.strip() for x in os.environ.get(
            "L5_REC_ENABLE", "sports,soccer,mkts,crypto").split(",")]
        specs = SPECS if specs is None else specs
        self.children = {n: Child(n, c) for n, c in specs.items()
                         if specs is not SPECS or n in enabled}
        self.slate_cmd = SLATE_CMD if slate_cmd is None else slate_cmd
        self.slate_every = C.env_f("L5_REC_SLATE_S", 1800)
        self.slate_proc = None
        self.slate_runs = self.slate_fail = 0
        self.slate_next = 0.0
        self.stall_s = C.env_f("L5_REC_STALL_S", 600)
        self.max_age = C.env_f("L5_REC_RETENTION_DAYS", 7) * 86400
        self.max_bytes = C.env_f("L5_REC_MAX_GB", 5) * 1e9
        self.started = clock()
        self.deleted = 0
        self.last_tick = self._next_min = 0.0
        self._req = (clock(), 0)
        self.rps_1m = 0.0
        self.pacer = C.Pacer(os.path.join(self.root, "_state", "pacer.json"))

    # ---------------------------------------------------------- children
    def _spawn(self, c):
        c.proc = subprocess.Popen(c.cmd, env=self.env)
        c.started = self.clock()
        c.starts += 1
        try:                                     # fresh heartbeat window
            os.utime(self._hb(c.name), None)
        except OSError:
            open(self._hb(c.name), "a").close()

    def _hb(self, name):
        return os.path.join(self.root, "_state", name + ".hb")

    def _hb_age(self, name):
        try:
            return self.clock() - os.stat(self._hb(name)).st_mtime
        except OSError:
            return None

    def tick(self):
        """One supervision pass (call about once a second)."""
        now = self.clock()
        self.last_tick = now
        for c in self.children.values():
            if c.proc is not None:
                rc = c.proc.poll()
                if rc is None:
                    age = self._hb_age(c.name)
                    if self.stall_s and age is not None and \
                            age > self.stall_s and \
                            now - c.started > self.stall_s:
                        print("supervisor: %s stalled %.0fs, killing"
                              % (c.name, age), flush=True)
                        c.proc.kill()
                    continue
                # exited: back off 1,2,4..60 s; reset after 10 min healthy
                c.last_exit = rc
                c.restarts += 1
                c.delay = 1.0 if now - c.started > 600 else \
                    min(60.0, c.delay * 2)
                c.next_start = now + c.delay
                c.proc = None
                print("supervisor: %s exited rc=%s, restart in %.0fs"
                      % (c.name, rc, c.delay), flush=True)
            if c.proc is None and now >= c.next_start:
                self._spawn(c)
        self._slates(now)
        if now >= self._next_min:
            self._next_min = now + 60
            self.deleted += len(enforce_retention(
                self.root, self.max_age, self.max_bytes, now))
            n = int(self.pacer.snapshot().get("n", 0))
            t0, n0 = self._req
            if now > t0:
                self.rps_1m = round(max(0, n - n0) / (now - t0), 3)
            self._req = (now, n)
            print("status " + json.dumps(self.health(brief=True)), flush=True)

    def _slates(self, now):
        if not self.slate_cmd:
            return
        p = self.slate_proc
        if p is not None:
            rc = p.poll()
            if rc is None:
                return
            self.slate_proc = None
            self.slate_runs += 1
            if rc != 0:                          # keep old slates, retry soon
                self.slate_fail += 1
                self.slate_next = now + min(300.0, self.slate_every)
        if now >= self.slate_next:
            self.slate_proc = subprocess.Popen(self.slate_cmd, env=self.env)
            self.slate_next = now + self.slate_every

    def stop(self):
        procs = [c.proc for c in self.children.values() if c.proc] + \
            ([self.slate_proc] if self.slate_proc else [])
        for p in procs:
            if p.poll() is None:
                p.terminate()
        end = time.time() + 8
        for p in procs:
            try:
                p.wait(max(0.1, end - time.time()))
            except subprocess.TimeoutExpired:
                p.kill()

    # ------------------------------------------------------------ health
    def health(self, brief=False):
        now = self.clock()
        files = data_files(self.root)
        recs = {}
        for name, c in self.children.items():
            mine = [f for f in files if f[0].split(os.sep)[0] == name]
            last = max((f[2] for f in mine), default=None)
            hb = self._hb_age(name)
            recs[name] = {
                "alive": bool(c.proc and c.proc.poll() is None),
                "restarts": c.restarts,
                "last_write_age_s": None if last is None
                else round(now - last, 1),
                "heartbeat_age_s": None if hb is None else round(hb, 1),
                "files": len(mine), "bytes": sum(f[1] for f in mine)}
            if not brief:
                recs[name].update(pid=c.proc.pid if c.proc else None,
                                  last_exit=c.last_exit)
        ps = self.pacer.snapshot()
        try:
            sm = json.load(open(os.path.join(self.root, "_state",
                                             "slate_meta.json")))
        except (OSError, ValueError):
            sm = {}
        out = {
            "ok": now - self.last_tick < 30 if self.last_tick else True,
            "uptime_s": round(now - self.started),
            "recorders": recs,
            "bytes_total": sum(f[1] for f in files),
            "files_total": len(files), "deleted_files": self.deleted,
            "requests": {"total": int(ps.get("n", 0)), "rps_1m": self.rps_1m,
                         "rps_cap": self.pacer.rps,
                         "n429": int(ps.get("n429", 0)),
                         "backoff_s": ps.get("backoff", 0.0),
                         "backoff_remaining_s": round(max(
                             0.0, float(ps.get("until", 0.0)) - now), 1)},
            "slates": {"age_s": round(now - sm["built_at"])
                       if sm.get("built_at") else None,
                       "sports": sm.get("sports"), "soccer": sm.get("soccer"),
                       "mkts": sm.get("mkts"), "runs": self.slate_runs,
                       "failures": self.slate_fail},
        }
        if not brief:
            out["requests"]["hosts"] = ps.get("hosts", {})
            out["limits"] = {"retention_days": self.max_age / 86400,
                             "max_gb": self.max_bytes / 1e9}
        return out


# ------------------------------------------------------------------ http
def make_handler(sup, token):
    root = os.path.realpath(sup.root)

    class H(BaseHTTPRequestHandler):
        server_version = "l5rec"

        def log_message(self, *a):               # quiet
            pass

        def _send(self, code, body, ctype="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _authed(self, q):
            if not token:
                return False
            got = self.headers.get("Authorization", "")
            got = got[7:] if got.startswith("Bearer ") else \
                (q.get("token") or [""])[0]
            return hmac.compare_digest(got.encode(), token.encode())

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q = urllib.parse.parse_qs(u.query)
            path = urllib.parse.unquote(u.path)
            if path in ("/healthz", "/"):
                h = sup.health()
                return self._send(200 if h["ok"] else 503, h)
            if path == "/files" or path.startswith("/files/"):
                if not token:
                    return self._send(404, {"error": "downloads disabled"})
                if not self._authed(q):
                    return self._send(401, {"error": "unauthorized"})
                if path == "/files":
                    return self._send(200, {"files": [
                        {"path": p.replace(os.sep, "/"), "size": s,
                         "mtime": round(m, 1)}
                        for p, s, m in sorted(data_files(root))]})
                full = os.path.realpath(os.path.join(root, path[7:]))
                if not full.startswith(root + os.sep) or \
                        os.sep + "_state" in full[len(root):] or \
                        not full.endswith((".jsonl.gz", ".jsonl.gz.part")) \
                        or not os.path.isfile(full):
                    return self._send(404, {"error": "not found"})
                try:
                    with open(full, "rb") as fh:
                        size = os.fstat(fh.fileno()).st_size
                        self.send_response(200)
                        self.send_header("Content-Type",
                                         "application/octet-stream")
                        self.send_header("Content-Length", str(size))
                        self.end_headers()
                        left = size                 # a .part may still grow
                        while left > 0:
                            b = fh.read(min(1 << 16, left))
                            if not b:
                                break
                            self.wfile.write(b)
                            left -= len(b)
                except OSError:
                    pass
                return None
            return self._send(404, {"error": "not found"})

        do_HEAD = do_GET
    return H


def serve(sup, port, token):
    srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(sup, token))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def drop_privileges(root):
    """Started as root (a Railway volume is mounted root-owned): give the
    data directory to the unprivileged user and become it."""
    uid = int(C.env_f("L5_REC_RUN_UID", 10001))
    if os.getuid() != 0 or uid == 0:
        return
    try:
        os.makedirs(root, exist_ok=True)
        for d, dirs, files in os.walk(root):
            for n in [""] + files:
                try:
                    os.chown(os.path.join(d, n) if n else d, uid, uid)
                except OSError:
                    pass
        os.setgroups([])
        os.setgid(uid)
        os.setuid(uid)
    except OSError as e:
        print("supervisor: staying root (%s)" % e, flush=True)


def main():
    root = C.data_dir()
    drop_privileges(root)
    token = os.environ.get("L5_REC_TOKEN", "").strip()
    if token and len(token) < 24:
        print("supervisor: L5_REC_TOKEN shorter than 24 chars - downloads "
              "stay DISABLED", flush=True)
        token = ""
    sup = Supervisor(root)
    srv = serve(sup, int(os.environ.get("PORT", "8080")), token)
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    print("supervisor: up uid=%d dir=%s recorders=%s rps_cap=%s downloads=%s"
          % (os.getuid(), root, ",".join(sup.children), sup.pacer.rps,
             "on" if token else "off"), flush=True)
    while not stop.is_set():
        try:
            sup.tick()
        except Exception as e:  # noqa: BLE001  never die on a bad pass
            print("supervisor: tick error %r" % (e,), flush=True)
        stop.wait(1.0)
    sup.stop()
    srv.shutdown()


if __name__ == "__main__":
    main()
