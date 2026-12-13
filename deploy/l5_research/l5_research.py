"""l5-research: one-shot, read-mostly research job over a recorder export. RESEARCH ONLY.

Runs once, then exits. No orders, no venue sockets, no polling, no retries of the job itself.

  1. download   recorder export <EXPORT_PREFIX>/ (written by src/l5_recorder_calib_upload.py):
                MANIFEST.json + COMPLETE.json (manifest sha256), calib/*.jsonl, md/*.jsonl.gz.
  2. verify     COMPLETE.json -> MANIFEST.json sha256; every manifest object present with the
                manifest byte size (HEAD); every downloaded object sha256 == manifest sha256 (ETags
                are never trusted); every line decodes; ANALYSIS_WINDOW inside the export; per
                BTC5m market stream no gap > MAX_GAP_S (and no recorder gap marker) inside the
                window. Any failure: exit 2 before analysis.
  3. analyse    with analysis/recorder/c123/tools/sim.py (105cd4fd): per Campaign window, the
                maker fill probability of a completion quote (opposite side of the first leg) at
                the break-even price (1 - p1) and the cheap-completion price (0.96 - p1), using
                traded-through volume after arrival, queue ahead = displayed size at our price,
                arrival = first-leg fill + DELAY_S + RTT. Paired and one-sided (loss) windows.
  4. tapes      per window C6-ablation tape (ABLATION_TAPE_FORMAT.md, extra keys bids/asks/trades)
                built in the temp dir only (nothing is uploaded: the service is read-only), then
                the pinned C6 ablation harness (c6_harness/, commit in c6_harness/PIN) runs on them
                in a child process without bucket credentials; only its summary tables are printed.

stdout: summary tables, per-window numbers, checksums. Never credentials, env values, ids,
wallets, balances or positions. Exit codes: 0 ok, 2 verification failed, 3 timeout,
4 resource bound, 1 any other error.
"""
from __future__ import annotations

import bisect
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import re
import resource
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
_REPO_TOOLS = HERE.parent.parent / "analysis" / "recorder" / "c123" / "tools"
TOOLS = Path(os.environ.get("L5_RESEARCH_TOOLS_DIR")
             or (HERE / "tools" if (HERE / "tools" / "sim.py").is_file() else _REPO_TOOLS))
sys.path.insert(0, str(TOOLS))
HARNESS = Path(os.environ.get("L5_RESEARCH_HARNESS_DIR") or HERE / "c6_harness")
import sim  # noqa: E402  analysis/recorder/c123/tools/sim.py at 105cd4fd

UTC = dt.timezone.utc
MAX_GAP_S = 60.0
DELAY_S = 5.0
RTTS = (0.5, 1.0, 2.0)
QMS = (0.5, 1.0, 2.0)
CENTRAL = (1.0, 1.0)           # (RTT, queue multiplier)
CHEAP_TARGET = 0.96
WINDOW_S = 300
PRE_S = 40
TAPE_DEPTH = 5
DISK_LIMIT = int(float(os.environ.get("L5_RESEARCH_DISK_LIMIT_GB", "10")) * 2**30)
MEM_LIMIT_MB = int(os.environ.get("L5_RESEARCH_MEM_LIMIT_MB", "2048"))
HARD_TIMEOUT_S = int(os.environ.get("L5_RESEARCH_TIMEOUT_S", "2700"))
SLUG_RE = re.compile(r"btc-updown-5m-(\d{4}-\d{2}-\d{2}-\d{4})z$")


class VerifyError(Exception):
    pass


class ResourceError(Exception):
    pass


def out(s: str = "") -> None:
    print(s, flush=True)


# ---------------------------------------------------------------- storage backends
class S3Store:
    def __init__(self) -> None:
        import boto3
        from botocore.config import Config
        env = os.environ

        def pick(*names: str) -> str:
            for n in names:
                if env.get(n):
                    return env[n].strip()
            return ""
        cfg = {"endpoint": pick("ENDPOINT", "AWS_ENDPOINT_URL", "L5_UPLOAD_S3_ENDPOINT"),
               "bucket": pick("BUCKET", "L5_UPLOAD_S3_BUCKET"),
               "ak": pick("AWS_ACCESS_KEY_ID", "L5_UPLOAD_S3_ACCESS_KEY_ID"),
               "sk": pick("AWS_SECRET_ACCESS_KEY", "L5_UPLOAD_S3_SECRET_ACCESS_KEY")}
        missing = [k for k, v in cfg.items() if not v]
        if missing:   # names of roles only, never values
            raise VerifyError("missing bucket settings: " + ",".join(missing))
        region = pick("AWS_DEFAULT_REGION", "AWS_REGION", "REGION", "L5_UPLOAD_S3_REGION") or "auto"
        style = (pick("S3_URL_STYLE", "L5_UPLOAD_S3_URL_STYLE") or "virtual").lower()
        self.bucket = cfg["bucket"]
        self.c = boto3.client(
            "s3", endpoint_url=cfg["endpoint"], aws_access_key_id=cfg["ak"],
            aws_secret_access_key=cfg["sk"], region_name=region,
            config=Config(s3={"addressing_style": style}, retries={"max_attempts": 3},
                          connect_timeout=20, read_timeout=120))
        # READ-ONLY GUARD: the bucket credential can write, so refuse every
        # S3 operation except reads, before any request is signed or sent.
        allowed = {"HeadObject", "GetObject", "ListObjectsV2"}

        def _guard(model, **_kw):
            if model.name not in allowed:
                raise PermissionError("l5-research is read-only; refused S3 " + model.name)
        self.c.meta.events.register("before-call.s3", _guard)

    def head(self, key: str) -> Optional[int]:
        from botocore.exceptions import ClientError
        try:
            return int(self.c.head_object(Bucket=self.bucket, Key=key)["ContentLength"])
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def list(self, prefix: str) -> List[Tuple[str, int]]:
        res = []
        for page in self.c.get_paginator("list_objects_v2").paginate(Bucket=self.bucket,
                                                                     Prefix=prefix):
            res += [(o["Key"], int(o["Size"])) for o in page.get("Contents", [])]
        return res

    def download(self, key: str, dest: Path) -> None:
        body = self.c.get_object(Bucket=self.bucket, Key=key)["Body"]
        with open(dest, "wb") as fh:
            for chunk in iter(lambda: body.read(1 << 20), b""):
                fh.write(chunk)

    def put(self, key: str, data: bytes, ctype: str) -> None:
        raise PermissionError("l5-research is read-only; bucket writes are disabled")


class DirStore:
    """Test-only backend: L5_RESEARCH_LOCAL_DIR=<dir>, keys are paths below it."""

    def __init__(self, root: str) -> None:
        self.root = Path(root)

    def _p(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root.resolve() not in p.parents:
            raise VerifyError("bad key")
        return p

    def head(self, key: str) -> Optional[int]:
        p = self._p(key)
        return p.stat().st_size if p.is_file() else None

    def list(self, prefix: str) -> List[Tuple[str, int]]:
        return sorted((str(p.relative_to(self.root)), p.stat().st_size)
                      for p in self.root.rglob("*") if p.is_file()
                      and str(p.relative_to(self.root)).startswith(prefix))

    def download(self, key: str, dest: Path) -> None:
        shutil.copyfile(self._p(key), dest)

    def put(self, key: str, data: bytes, ctype: str) -> None:
        raise PermissionError("l5-research is read-only; bucket writes are disabled")


# ---------------------------------------------------------------- helpers
def parse_window(raw: str) -> Tuple[float, float]:
    try:
        a, b = raw.strip().split("/")
        f = lambda s: dt.datetime.fromisoformat(s.strip().replace("Z", "+00:00")).astimezone(UTC)
        lo, hi = f(a).timestamp(), f(b).timestamp()
    except Exception:
        raise VerifyError("ANALYSIS_WINDOW must be <iso>/<iso>")
    if hi <= lo or hi - lo > 24 * 3600:
        raise VerifyError("ANALYSIS_WINDOW empty or longer than 24 h")
    return lo, hi


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_resources(tmp: Path) -> None:
    rss_mb = max(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                 resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss) / 1024
    if rss_mb > MEM_LIMIT_MB:
        raise ResourceError(f"memory {rss_mb:.0f} MB > {MEM_LIMIT_MB} MB")
    used = sum(f.stat().st_size for f in tmp.rglob("*") if f.is_file())
    if used > DISK_LIMIT:
        raise ResourceError(f"temp disk {used} B > {DISK_LIMIT} B")


def slot_name(t0: float) -> str:
    return dt.datetime.fromtimestamp(t0, UTC).strftime("%H%Mz")


def slug_t0(m: str) -> Optional[float]:
    g = SLUG_RE.search(m)
    if not g:
        return None
    return dt.datetime.strptime(g.group(1), "%Y-%m-%d-%H%M").replace(tzinfo=UTC).timestamp()


# ---------------------------------------------------------------- 1+2 download & verify
def load_manifest(st, prefix: str, tmp: Path) -> Tuple[Optional[dict], Optional[str]]:
    if st.head(f"{prefix}/MANIFEST.json") is None:
        return None, None
    mp = tmp / "MANIFEST.json"
    st.download(f"{prefix}/MANIFEST.json", mp)
    msha = sha256_file(mp)
    if st.head(f"{prefix}/COMPLETE.json") is None:
        raise VerifyError("COMPLETE.json missing: export not finished")
    cp = tmp / "COMPLETE.json"
    st.download(f"{prefix}/COMPLETE.json", cp)
    done = json.loads(cp.read_text())
    if done.get("manifest_sha256") != msha:
        raise VerifyError("MANIFEST.json sha256 != COMPLETE.json manifest_sha256")
    man = json.loads(mp.read_text())
    if done.get("objects") != len(man.get("files", [])):
        raise VerifyError("COMPLETE.json object count != manifest file count")
    return man, msha


def file_touches(ent: dict, lo: float, hi: float) -> bool:
    for h in (ent.get("hours") or {}).values():
        a, b = h.get("first_recv"), h.get("last_recv")
        if a is not None and b is not None and a < hi and b >= lo:
            return True
    return False


class Collector:
    """Streams decoded records; keeps BTC5m books/trades for windows inside [lo, hi)."""

    def __init__(self, lo: float, hi: float) -> None:
        self.lo, self.hi = lo, hi
        self.per: Dict[str, Dict[str, list]] = {}
        self.rw: Dict[str, List[float]] = {}
        self.marks: List[Tuple[str, str, float, float]] = []
        self.outc: Dict[str, dict] = {}
        self.lines = 0
        self.bad = 0

    def want(self, m: str) -> Optional[float]:
        t0 = slug_t0(m)
        if t0 is None or t0 + WINDOW_S <= self.lo or t0 >= self.hi:
            return None
        return t0

    def md_line(self, ln: bytes) -> None:
        self.lines += 1
        try:
            r = json.loads(ln)
        except ValueError:
            self.bad += 1
            return
        m, k = r.get("m", ""), r.get("k")
        if k == "gap" and r.get("reason") != "out_of_order" and (m == "*" or "btc-updown-5m" in m):
            try:
                self.marks.append((m, str(r.get("reason")), r["start_rw"] / 1e9, r["end_rw"] / 1e9))
            except (KeyError, TypeError):
                self.bad += 1
            return
        t0 = self.want(m)
        if t0 is None:
            return
        t = r["rw"] / 1e9
        if not (t0 - PRE_S - 60 <= t <= t0 + WINDOW_S + 30):
            return
        d = self.per.setdefault(m, {"books": [], "trades": []})
        self.rw.setdefault(m, []).append(t)
        if k in ("book", "resnap") and not r.get("ooo") and r.get("b") is not None:
            b = tuple((float(p), float(q)) for p, q in r["b"][:10])
            a = tuple((float(p), float(q)) for p, q in (r.get("a") or [])[:10])
            d["books"].append((t, b, a))
        elif k == "trade":
            s = r.get("side") or ""
            agg = "buy" if "BUY" in s else "sell" if "SELL" in s else None
            d["trades"].append((t, float(r["px"]), float(r["qty"]), agg))

    def calib_line(self, ln: bytes) -> None:
        self.lines += 1
        try:
            r = json.loads(ln)
        except ValueError:
            self.bad += 1
            return
        if r.get("kind") == "settle" and "btc-updown-5m" in str(r.get("slug", "")):
            try:
                sp, pb = float(r["settlement_price"]), float(r["price_to_beat"])
                self.outc[r["slug"]] = {"up": sp >= pb}
            except (KeyError, TypeError, ValueError):
                self.bad += 1


def download_verify(st, prefix: str, lo: float, hi: float, tmp: Path, verify_all: bool
                    ) -> Tuple[Collector, List[dict]]:
    man, msha = load_manifest(st, prefix, tmp)
    listing = {k: s for k, s in st.list(prefix + "/")}
    rows: List[dict] = []
    col = Collector(lo, hi)
    if man is not None:
        out(f"manifest: schema={man.get('schema')} files={len(man['files'])} "
            f"export={man.get('start')}..{man.get('end')} sha256={msha}")
        e0 = dt.datetime.fromisoformat(man["start"]).timestamp()
        e1 = dt.datetime.fromisoformat(man["end"]).timestamp()
        if not (e0 <= lo - PRE_S and hi <= e1):
            raise VerifyError("ANALYSIS_WINDOW (with pre-open) not inside the export span")
        entries = [(f"{prefix}/{e['key']}", e) for e in man["files"]]
        extra = sorted(set(listing) - {k for k, _ in entries} - {
            f"{prefix}/MANIFEST.json", f"{prefix}/COMPLETE.json"}
            - {k + ".stats.json" for k, _ in entries})
        if extra:
            out(f"note: {len(extra)} bucket objects not in manifest (ignored)")
    else:
        out("manifest: NONE - computing sha256 of every object (compare with L5_RECORDER_UPLOAD)")
        entries = [(k, None) for k in sorted(listing)
                   if k.endswith(".jsonl") or k.endswith(".jsonl.gz")]
        if not entries:
            raise VerifyError("no export objects under prefix")
        verify_all = True
    missing = []
    for key, e in entries:
        size = listing.get(key)
        if size is None:
            missing.append(key)
        elif e is not None and size != e["bytes"]:
            raise VerifyError(f"size mismatch {key[len(prefix)+1:]}: {size} != {e['bytes']}")
    if missing:
        raise VerifyError(f"{len(missing)} of {len(entries)} manifest objects missing: "
                          + ", ".join(k[len(prefix) + 1:] for k in missing[:10]))
    out(f"presence: {len(entries)}/{len(entries)} objects present, sizes match")
    for key, e in entries:
        rel = key[len(prefix) + 1:]
        need = verify_all or e is None or e.get("source") == "calib" or \
            file_touches(e, lo - PRE_S - 120, hi + 60)
        if not need:
            rows.append({"key": rel, "sha256": e["sha256"], "status": "present (not downloaded)"})
            continue
        dest = tmp / "obj"
        st.download(key, dest)
        got = sha256_file(dest)
        if e is not None and got != e["sha256"]:
            dest.unlink()
            raise VerifyError(f"sha256 mismatch {rel}: got {got} manifest {e['sha256']}")
        check_resources(tmp)
        n0, b0 = col.lines, col.bad
        opener = gzip.open if key.endswith(".gz") else open
        handler = col.md_line if "/md/" in "/" + rel else col.calib_line
        try:
            with opener(dest, "rb") as fh:
                for ln in fh:
                    if ln.strip():
                        handler(ln)
        except (OSError, EOFError) as ex:
            raise VerifyError(f"decode failed {rel}: {type(ex).__name__}")
        dest.unlink()
        n = col.lines - n0
        if e is not None and e.get("records") is not None and n != e["records"]:
            raise VerifyError(f"record count {rel}: {n} != manifest {e['records']}")
        rows.append({"key": rel, "sha256": got, "lines": n, "bad": col.bad - b0,
                     "status": "sha256 OK" if e is not None else "computed"})
    if col.bad:
        raise VerifyError(f"{col.bad} records failed to decode")
    return col, rows


def coverage(col: Collector, lo: float, hi: float) -> List[dict]:
    """Per BTC5m market stream inside the window: max inter-record gap and gap markers."""
    res = []
    slots = []
    t = lo - (lo % WINDOW_S) if lo % WINDOW_S else lo
    while t < hi:
        slots.append(t)
        t += WINDOW_S
    by_t0 = {slug_t0(m): m for m in col.per}
    for t0 in slots:
        m = by_t0.get(t0)
        a, b = max(t0, lo), min(t0 + WINDOW_S, hi)
        row = {"slot": slot_name(t0), "market": m, "records": 0, "max_gap_s": None,
               "gaps": [], "info": [], "ok": False}
        if m is None:
            row["gaps"].append((a, b))
            res.append(row)
            continue
        ts = sorted(x for x in col.rw[m] if a - MAX_GAP_S <= x <= b + MAX_GAP_S)
        row["records"] = len(ts)
        pts = [a] + [x for x in ts if a <= x <= b] + [b]
        before = [x for x in ts if x < a]
        after = [x for x in ts if x > b]
        if before:
            pts[0] = before[-1]
        if after:
            pts[-1] = after[0]
        g = [(pts[i], pts[i + 1]) for i in range(len(pts) - 1) if pts[i + 1] - pts[i] > MAX_GAP_S]
        info = []
        for mm, reason, s, e in col.marks:
            if (mm == "*" or mm == m) and s < b and e > a:
                # fatal only when the marked gap itself lasts longer than MAX_GAP_S
                (g if e - s > MAX_GAP_S else info).append((s, e))
        row["max_gap_s"] = round(max(pts[i + 1] - pts[i] for i in range(len(pts) - 1)), 2)
        row["gaps"] = g
        row["info"] = info
        row["ok"] = not g
        res.append(row)
    return res


# ---------------------------------------------------------------- 3 analysis
def parse_fill_t(t0: float, hms: str) -> float:
    day = dt.datetime.fromtimestamp(t0, UTC).date()
    t = dt.datetime.combine(day, dt.time.fromisoformat(hms), UTC).timestamp()
    if t < t0 - 3600:
        t += 86400
    return t


def quote_fill(w: "sim.W", side: str, q: float, size: float, arrive: float, qm: float
               ) -> Tuple[float, Optional[float], float, float]:
    """sim2 fill rule for one resting maker bid at q on `side` (t relative to window start).
    Returns (filled fraction, time of full fill, queue ahead, through-volume after arrival)."""
    bk = w.book(arrive)
    ahead = sim.ahead_at(bk, side, q, qm) if bk else 0.0
    ahead0 = ahead
    u = q if side == "UP" else round(1 - q, 6)
    filled, t_full, vol = 0.0, None, 0.0
    for (t, px, qty, agg) in w.trades:
        if t < arrive:
            continue
        if side == "UP":
            how = "through" if px < u - 1e-9 else "at" if abs(px - u) < 1e-9 and agg != "buy" else None
        else:
            how = "through" if px > u + 1e-9 else "at" if abs(px - u) < 1e-9 and agg != "sell" else None
        if how is None:
            continue
        vol += qty
        if how == "through":
            f = size - filled
        else:
            use = min(ahead, qty)
            ahead -= use
            f = min(size - filled, qty - use)
        if f > 1e-9:
            filled += f
            if size - filled < 1e-9:
                t_full = t
                break
    return min(filled / size, 1.0), t_full, ahead0, vol


def analyse(col: Collector, fills: dict, lo: float, hi: float) -> List[dict]:
    res = []
    for m, d in sorted(col.per.items(), key=lambda kv: slug_t0(kv[0])):
        t0 = slug_t0(m)
        if t0 < lo or t0 + WINDOW_S > hi:
            continue
        d["books"].sort(key=lambda x: x[0])
        d["trades"].sort(key=lambda x: x[0])
        d["t0"] = t0
        o = col.outc.get(m)
        w = sim.W(m, d, o["up"] if o else None)
        name = slot_name(t0)
        fw = fills.get(name)
        row = {"slot": name, "market": m, "w": w, "settle": None if o is None else ("UP" if o["up"] else "DOWN")}
        res.append(row)
        if not fw or not fw.get("fills"):
            row["kind"] = "no-first-leg-data"
            continue
        sides = {f["side"] for f in fw["fills"]}
        row["kind"] = "paired" if len(sides) == 2 else "one-sided"
        f1 = fw["fills"][0]
        p1 = float(f1["px"])
        comp = sim.other(f1["side"])
        tf = parse_fill_t(t0, f1["fill_t"]) - t0
        row.update(first_side=f1["side"], p1=p1, comp_side=comp, t_first=round(tf, 2),
                   loss=fw.get("net_own_oracle") if row["kind"] == "one-sided" else None)
        prices = {"BE": sim.fl2(1 - p1 + 1e-9), "CHEAP": sim.fl2(CHEAP_TARGET - p1 + 1e-9)}
        row["prices"] = prices
        grid = {}
        for lbl, q in prices.items():
            for rtt in RTTS:
                for qm in QMS:
                    arrive = tf + DELAY_S + rtt
                    if q < sim.TICK or arrive >= WINDOW_S:
                        grid[(lbl, rtt, qm)] = (0.0, None, 0.0, 0.0)
                    else:
                        grid[(lbl, rtt, qm)] = quote_fill(w, comp, q, float(f1["qty"]), arrive, qm)
        row["grid"] = grid
    return res


# ---------------------------------------------------------------- 4 tapes
def tape_for(row: dict) -> dict:
    w = row["w"]
    rows, last = [], None
    for (t, b, a) in w.books:
        if not b or not a:
            continue
        bid, ask = b[0][0], a[0][0]
        if not (0 < bid < ask < 1):
            continue
        key = (bid, ask, b[:TAPE_DEPTH], a[:TAPE_DEPTH])
        if key == last:
            continue
        last = key
        rows.append({"t": round(t, 3), "bid": f"{bid:.4f}", "ask": f"{ask:.4f}",
                     "bids": [[p, q] for p, q in b[:TAPE_DEPTH]],
                     "asks": [[p, q] for p, q in a[:TAPE_DEPTH]]})
    return {"window": f"{dt.datetime.fromtimestamp(w.t0, UTC):%Y%m%d}-{row['slot']}",
            "settle_px": "1" if row["settle"] == "UP" else "0",
            "settle_note": "venue settle" if row["settle"] else "UNKNOWN (no settle row; default 0)",
            "source": "recorder md export via l5-research; MEASURED public book/trades",
            "market": row["market"], "t0": w.t0, "rows": rows,
            "trades": [[round(t, 3), px, q, agg] for (t, px, q, agg) in w.trades]}


def build_tapes(tdir: Path, res: List[dict]) -> List[Tuple[str, str, int, int]]:
    """C6 ablation tapes as <tdir>/<window>.json (local temp only; never uploaded)."""
    tdir.mkdir(parents=True, exist_ok=True)
    sums = []
    for row in res:
        tp = tape_for(row)
        if not tp["rows"]:
            continue
        raw = json.dumps(tp, separators=(",", ":"), sort_keys=True).encode()
        (tdir / f"{tp['window']}.json").write_bytes(raw)
        sums.append((f"{tp['window']}.json", hashlib.sha256(raw).hexdigest(), len(tp["rows"]),
                     len(tp["trades"])))
    return sums


ARMS_FILE = "analysis/l5/btc5m/c7_acquisition/arms_c7_research.json"
ABL_REF = "D"
PARITY_ARM = "C4_parity"


class AblationError(RuntimeError):
    """Harness child failed; its env carries no credentials, so the tail is safe to print."""


def run_ablation(tdir: Path, work: Path, budget_s: float, parity_json: Path) -> str:
    """Runs the pinned C6 ablation entry point (c6_harness/, commit in c6_harness/PIN):
    `python scripts/l5_btc5m_c6_ablation.py <TAPE_DIR> --arms-file arms_c2_restore.json --ref B
    --parity c4_window_fills.json --parity-arm C4_parity --json <tmp>`; _code_ref arms (C2 97eec329,
    C4 9cc8cdf2) run on vendored trees c6_harness/refs/<sha> (see refs/PINS). Child env has no bucket credentials.
    Returns its stdout (the summary tables)."""
    import subprocess
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(work), "LANG": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0", "TMPDIR": str(work)}
    cmd = [sys.executable, "scripts/l5_btc5m_c6_ablation.py", str(tdir),
           "--arms-file", ARMS_FILE, "--ref", ABL_REF,
           "--parity", str(parity_json), "--parity-arm", PARITY_ARM,
           "--json", str(work / "ablation_out.json")]
    try:
        p = subprocess.run(cmd, cwd=str(HARNESS), env=env, capture_output=True, text=True,
                           timeout=max(budget_s, 1))
    except subprocess.TimeoutExpired:
        raise ResourceError("ablation harness exceeded the remaining time budget")
    if p.returncode != 0:
        tail = [l for l in (p.stdout + "\n" + p.stderr).splitlines() if l.strip()][-3:]
        raise AblationError("ablation harness failed: " + " | ".join(tail)[:600])
    # the entry point prints pytest progress first; keep from the first table on
    txt = p.stdout
    k = txt.find("## fill model")
    txt = txt[k:] if k >= 0 else txt
    sp = HARNESS / "analysis/l5/btc5m/c7_acquisition/split_report.py"
    if sp.is_file():  # pre-registered even(train)/odd(test) split vs ABL_REF
        q = subprocess.run([sys.executable, str(sp), str(work / "ablation_out.json"), "--ref", ABL_REF],
                           cwd=str(HARNESS), env=env, capture_output=True, text=True, timeout=120)
        txt += "\n## HELD-OUT SPLIT (even=train, odd=test)\n" + (q.stdout if q.returncode == 0
                                                                  else "split_report failed: " + q.stderr[-300:])
    return txt


# ---------------------------------------------------------------- report
def report(res: List[dict]) -> None:
    out("\n== per-window completion fill (central: RTT 1.0 s, queue x1.0, arrival = first fill + 5 s + RTT)")
    out("slot   kind       settle 1st  p1    comp BE    fill  t_fill  ahead   thruVol CHEAP fill  t_fill")
    for r in res:
        if "grid" not in r:
            out(f"{r['slot']:6} {r['kind']}")
            continue
        g1 = r["grid"][("BE",) + CENTRAL]
        g2 = r["grid"][("CHEAP",) + CENTRAL]
        ft = lambda g: "-" if g[1] is None else f"{g[1]:.1f}"
        out(f"{r['slot']:6} {r['kind']:10} {str(r['settle']):6} {r['first_side']:4} {r['p1']:.2f}  "
            f"{r['comp_side']:4} {r['prices']['BE']:.2f}  {g1[0]:.2f}  {ft(g1):7} {g1[2]:7.1f} {g1[3]:7.1f} "
            f"{r['prices']['CHEAP']:.2f}  {g2[0]:.2f}  {ft(g2)}")
    for kind in ("paired", "one-sided"):
        rs = [r for r in res if r.get("kind") == kind]
        if not rs:
            continue
        out(f"\n== {kind} windows (n={len(rs)}): share of windows fully filled before close")
        out("price  RTT   q=0.5  q=1.0  q=2.0")
        for lbl in ("BE", "CHEAP"):
            for rtt in RTTS:
                cells = []
                for qm in QMS:
                    n = sum(1 for r in rs if r["grid"][(lbl, rtt, qm)][0] >= 1 - 1e-9)
                    cells.append(f"{n / len(rs):.2f}")
                out(f"{lbl:6} {rtt:<4}  " + "  ".join(cells))
        for lbl in ("BE", "CHEAP"):
            ts = [r["grid"][(lbl,) + CENTRAL][1] - r["t_first"] for r in rs
                  if r["grid"][(lbl,) + CENTRAL][1] is not None]
            if ts:
                ts.sort()
                out(f"{lbl} central: filled {len(ts)}/{len(rs)}, median wait after first leg "
                    f"{ts[len(ts) // 2]:.1f} s, max {ts[-1]:.1f} s")
    one = [r for r in res if r.get("kind") == "one-sided"]
    if one:
        out("\n== one-sided (loss) reconstruction: would a BE completion have filled? (central)")
        tot = 0.0
        for r in one:
            g = r["grid"][("BE",) + CENTRAL]
            rec = r["loss"] if (g[0] >= 1 - 1e-9 and r["loss"] is not None) else 0.0
            tot += -rec if rec else 0.0
            out(f"{r['slot']} first {r['first_side']}@{r['p1']:.2f} settle {r['settle']} loss "
                f"{r['loss']} BE {r['prices']['BE']:.2f} fill {g[0]:.2f} -> recovered {-rec if rec else 0:.4f}")
        out(f"total recoverable (central, at BE, before fees): {tot:.4f}")


# ---------------------------------------------------------------- main
def run() -> int:
    t_start = time.monotonic()
    prefix = os.environ.get("EXPORT_PREFIX", "").strip().strip("/")
    if not prefix:
        raise VerifyError("EXPORT_PREFIX not set")
    lo, hi = parse_window(os.environ.get("ANALYSIS_WINDOW", ""))
    verify_all = os.environ.get("L5_RESEARCH_VERIFY_ALL", "") == "1"
    fills_path = Path(os.environ.get("L5_RESEARCH_FILLS_JSON", HERE / "c4_window_fills.json"))
    fills = json.loads(fills_path.read_text()).get("windows", {}) if fills_path.is_file() else {}
    local = os.environ.get("L5_RESEARCH_LOCAL_DIR")
    st = DirStore(local) if local else S3Store()
    out(f"l5-research start: prefix={prefix} window={dt.datetime.fromtimestamp(lo, UTC):%Y-%m-%dT%H:%MZ}"
        f"/{dt.datetime.fromtimestamp(hi, UTC):%Y-%m-%dT%H:%MZ} backend={'local' if local else 's3'} "
        f"tools_sim_sha256={sha256_file(TOOLS / 'sim.py')[:16]} first_leg_windows={len(fills)}")
    with tempfile.TemporaryDirectory(prefix="l5r_") as td:
        tmp = Path(td)
        col, rows = download_verify(st, prefix, lo, hi, tmp, verify_all)
        out("\n== object checksums (sha256)")
        for r in rows:
            out(f"{r['sha256']}  {r['key']}  {r['status']}" + (f" lines={r['lines']}" if 'lines' in r else ""))
        cov = coverage(col, lo, hi)
        out(f"\n== coverage per BTC5m market stream (max gap allowed {MAX_GAP_S:.0f} s)")
        fmt = lambda gl: "; ".join(
            f"{dt.datetime.fromtimestamp(a, UTC):%H:%M:%S}-{dt.datetime.fromtimestamp(b, UTC):%H:%M:%S}"
            f" ({b - a:.1f}s)" for a, b in gl)
        for c in cov:
            out(f"{c['slot']} records={c['records']} max_gap_s={c['max_gap_s']} "
                f"{'OK' if c['ok'] else 'GAP ' + fmt(c['gaps'])}"
                + (f" INFO markers<={MAX_GAP_S:.0f}s: {fmt(c['info'])}" if c["info"] else ""))
        bad = [c for c in cov if not c["ok"]]
        if bad:
            raise VerifyError(f"{len(bad)} market streams with gaps > {MAX_GAP_S:.0f} s or missing")
        out("verification: PASS")
        check_resources(tmp)
        res = analyse(col, fills, lo, hi)
        report(res)
        sums = build_tapes(tmp / "tapes", res)
        out(f"\n== tapes (local temp only, not uploaded; sha256 of the JSON fed to the harness)")
        for k, sh, n, nt in sums:
            out(f"{sh}  {k}  rows={n} trades={nt}")
        check_resources(tmp)
        if os.environ.get("L5_RESEARCH_SKIP_ABLATION") == "1":
            out("\n== C6 ablation: skipped (L5_RESEARCH_SKIP_ABLATION=1)")
        else:
            pin = (HARNESS / "PIN").read_text().strip() if (HARNESS / "PIN").is_file() else "unknown"
            out(f"\n== C6 ablation harness pinned at {pin}")
            budget = HARD_TIMEOUT_S - (time.monotonic() - t_start) - 30
            out("(SIMULATED fills on recorder tapes; diagnostic only, no parameter tuned)")
            out(run_ablation(tmp / "tapes", tmp, budget, fills_path).rstrip())
        check_resources(tmp)
    out(f"\nl5-research done in {time.monotonic() - t_start:.1f} s, "
        f"peak rss {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MB")
    return 0


def _timeout(signum, frame):
    out(f"FAIL: hard timeout {HARD_TIMEOUT_S} s exceeded")
    os._exit(3)


def main() -> int:
    signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(HARD_TIMEOUT_S)
    try:
        return run()
    except VerifyError as e:
        out(f"FAIL verification: {e}")
        return 2
    except ResourceError as e:
        out(f"FAIL resource bound: {e}")
        return 4
    except AblationError as e:
        out(f"FAIL ablation: {e}")
        return 5
    except Exception as e:  # message type only: botocore messages can echo endpoints
        out(f"FAIL: {type(e).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
