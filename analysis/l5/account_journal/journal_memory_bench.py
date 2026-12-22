"""Peak and steady memory of opening the account journal and publishing,
previous loader against the streaming one, on one synthetic input.

    python3 analysis/l5/account_journal/journal_memory_bench.py \
        --work DIR --old-src FILE [--markets N --revisions R --pad BYTES]

`--old-src` is src/l5_account_journal.py as of the commit being compared
against (`git show <sha>:src/l5_account_journal.py > FILE`). Each loader
runs in its own process on its own copy of the same journal directory.
Offline: no network, no venue, no production file. The input is synthetic,
so the figures show how memory scales, not what production will use.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, ROOT)
NOW = dt.datetime(2026, 11, 16, 12, 0, tzinfo=dt.timezone.utc)


def _rss():
    cur = peak = None
    with open("/proc/self/status") as fh:
        for ln in fh:
            if ln.startswith("VmRSS:"):
                cur = int(ln.split()[1]) / 1024.0
            if ln.startswith("VmHWM:"):
                peak = int(ln.split()[1]) / 1024.0
    return round(cur, 1), round(peak, 1)


def _sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for buf in iter(lambda: fh.read(1 << 20), b""):
            h.update(buf)
    return h.hexdigest()


def _market(i):
    return "cpc-btc-updown-5m-2026-11-%02d-%02d%02dz" % (
        1 + i // 288 % 28, i % 288 // 12, i % 12 * 5)


def _rows(markets, rev, pad, only=None):
    from tests.test_l5_venue_cost_attestation import fill
    out = []
    for i in (range(markets) if only is None else only):
        m = _market(i)
        for side, px in (("DOWN", "0.55"), ("UP", "0.40")):
            row = fill(m, side, "2", px, "T-%s%d" % (side[0], i),
                       "V-%s%d" % (side[0], i), t="2026-11-16T03:36:00Z")
            #: a restated row: same key, different content
            row["trade"]["restated"] = "%d:%s" % (rev, "r" * pad)
            out.append(row)
    return out


def generate(d, markets, revisions, pad):
    from src import l5_account_journal as AJ
    j = AJ.Journal(d)
    for rev in range(revisions):
        j.ingest(_rows(markets, rev, pad), now=NOW)
    j.note_pass(complete=True, started_at=NOW, ended="eof", pages=1)
    path = os.path.join(d, AJ.EVENTS_FILE)
    return {"events": len(j.events), "keys": len(j.by_key),
            "bytes": os.path.getsize(path), "head": j.head}


def child(impl, d, old_src, markets, revisions, pad, cycles):
    if impl == "old":
        spec = importlib.util.spec_from_file_location("old_aj", old_src)
        AJ = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(AJ)
    else:
        from src import l5_account_journal as AJ
    from src import l5_live_execution as LX
    path = os.path.join(d, AJ.EVENTS_FILE)
    out = {"impl": impl, "phases": [], "file_before": _sha_file(path)}

    def mark(name, **more):
        cur, peak = _rss()
        out["phases"].append(dict(more, phase=name, rss_mb=cur, peak_mb=peak))

    store = LX.InventoryStore(os.path.join(d, "inv.json"))
    store.state.update(
        realized_attributed="0", realized_unattributed="0",
        realized_today="0",
        accounting_rebase_log=[{"t": "2026-11-16T00:30:00+00:00",
                                "attributed": "0", "unattributed": "0"}],
        cash_anchor={"at_read_utc": "2026-11-16T00:00:00Z",
                     "at_read_balance": "100"})
    mark("imports")
    j = AJ.Journal(d)
    out["file_after_open"] = _sha_file(path)
    mark("open", events=len(j.events), keys=len(j.by_key), head=j.head,
         corrupt=j.corrupt, torn=j.torn_tail)

    def snap(seq):
        return AJ.build_snapshot(
            now=NOW, sequence=seq, state=store.state, journal=j,
            lifetime_booked=store.realized_today(), utc_day="2026-11-16",
            utc_day_realized="0", ceiling="85", daily_halt="50",
            portfolio_drawdown={"state": "OFF"},
            equity_baseline={"state": "OFF"}, closing_cash="99.24",
            cash_age_s=5.0, order_holds="0", venue_positions={},
            ledger_unresolved=0, journal_age_s=10.0, full_pass_age_s=10.0)

    s = snap(1)
    mark("first_snapshot", content_sha256=s.get("content_sha256"),
         snapshot_sha256=hashlib.sha256(json.dumps(
             s, sort_keys=True, default=str).encode()).hexdigest())
    for c in range(cycles):
        r = j.ingest(_rows(markets, revisions + c, pad, only=range(10)),
                     now=NOW)
        s = snap(2 + c)
        mark("cycle_%d" % (c + 1), ingested=r, head=j.head,
             events=len(j.events), content_sha256=s.get("content_sha256"),
             snapshot_sha256=hashlib.sha256(json.dumps(
                 s, sort_keys=True, default=str).encode()).hexdigest())
    out["file_final"] = _sha_file(path)
    print(json.dumps(out))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--old-src", required=True)
    ap.add_argument("--markets", type=int, default=1500)
    ap.add_argument("--revisions", type=int, default=20)
    ap.add_argument("--pad", type=int, default=2500)
    ap.add_argument("--cycles", type=int, default=3)
    ap.add_argument("--child")
    ap.add_argument("--dir")
    a = ap.parse_args()
    if a.child:
        return child(a.child, a.dir, a.old_src, a.markets, a.revisions,
                     a.pad, a.cycles)
    src = os.path.join(a.work, "input")
    shutil.rmtree(a.work, ignore_errors=True)
    os.makedirs(a.work)
    res = {"input": generate(src, a.markets, a.revisions, a.pad),
           "params": {"markets": a.markets, "revisions": a.revisions,
                      "pad_bytes": a.pad, "cycles": a.cycles}}
    for impl in ("old", "new"):
        d = os.path.join(a.work, impl)
        shutil.copytree(src, d)
        p = subprocess.run(
            [sys.executable, os.path.abspath(__file__), "--work", a.work,
             "--old-src", a.old_src, "--markets", str(a.markets),
             "--revisions", str(a.revisions), "--pad", str(a.pad),
             "--cycles", str(a.cycles), "--child", impl, "--dir", d],
            capture_output=True, text=True, cwd=ROOT)
        if p.returncode:
            res[impl] = {"error": p.stderr[-2000:]}
        else:
            res[impl] = json.loads(p.stdout.strip().splitlines()[-1])
        shutil.rmtree(d, ignore_errors=True)
    o, n = res.get("old", {}), res.get("new", {})
    if "phases" in o and "phases" in n:
        same = lambda k: [p.get(k) for p in o["phases"]] == \
            [p.get(k) for p in n["phases"]]                      # noqa: E731
        res["equal"] = {
            "heads": same("head"), "event_counts": same("events"),
            "key_counts": same("keys"),
            "snapshot_content_sha256": same("content_sha256"),
            "whole_snapshot_sha256": same("snapshot_sha256"),
            "file_unchanged_by_open_old":
                o["file_before"] == o["file_after_open"],
            "file_unchanged_by_open_new":
                n["file_before"] == n["file_after_open"],
            "final_file_identical": o["file_final"] == n["file_final"]}
    shutil.rmtree(a.work, ignore_errors=True)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
