#!/usr/bin/env python3
"""Offline continuity check for BTC5m logs (L5_BTC5M_SUBMIT_EVIDENCE_LOG=YES).

Reads exported log text (any prefix before the tag is ignored, e.g. a
platform timestamp) and reports:

  * gaps, repeats and reordering in the per-process STEP sequence
    (`step_seq` on L5_BTC5M_STEP lines);
  * the same for the submit-evidence sequence (`seq` on
    L5_BTC5M_SUBMIT_EVIDENCE lines);
  * evidence lines whose step has no surviving STEP line;
  * orders with no evidence line: venue order ids a STEP line placed with
    no ACCEPTED evidence, STEP refusals not matched by an evidence line,
    and (with --orders) venue-exported order ids / client order ids that
    no evidence line names.

Sequences restart with each process; lines are grouped by `proc`.
Read-only; prints a JSON report; exit status 1 when anything is missing.

    python tools/check_btc5m_log_continuity.py LOG [LOG ...] [--orders FILE]
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from typing import Any, Dict, Iterable, List, Tuple

STEP_TAG = "L5_BTC5M_STEP"
EVIDENCE_TAG = "L5_BTC5M_SUBMIT_EVIDENCE"
_DEC = json.JSONDecoder()


def _parse(line: str) -> Tuple[str, Dict[str, Any]] | None:
    for tag in (EVIDENCE_TAG, STEP_TAG):
        i = line.find(tag + " {")
        if i < 0:
            continue
        try:
            doc, _ = _DEC.raw_decode(line, i + len(tag) + 1)
        except ValueError:
            return ("UNPARSEABLE:" + tag, {"text": line.strip()[:200]})
        return (tag, doc) if isinstance(doc, dict) else None
    return None


def _gaps(seqs: List[int]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"count": len(seqs), "missing": [],
                           "repeated": [], "out_of_order": 0}
    if not seqs:
        return out
    seen = collections.Counter(seqs)
    out["repeated"] = sorted(k for k, n in seen.items() if n > 1)
    out["out_of_order"] = sum(1 for a, b in zip(seqs, seqs[1:]) if b < a)
    lo, hi = min(seen), max(seen)
    out["first"], out["last"] = lo, hi
    out["missing"] = [n for n in range(1, hi + 1) if n not in seen]
    return out


def check(lines: Iterable[str], orders: Iterable[str] = ()) -> Dict[str, Any]:
    steps: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    evid: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    unparseable: List[str] = []
    unnumbered = {"step": 0, "evidence": 0}
    for line in lines:
        got = _parse(line)
        if got is None:
            continue
        tag, doc = got
        if tag.startswith("UNPARSEABLE"):
            unparseable.append(doc["text"])
            continue
        proc = str(doc.get("proc"))
        if tag == STEP_TAG:
            if not isinstance(doc.get("step_seq"), int):
                unnumbered["step"] += 1
                continue
            steps[proc].append(doc)
        else:
            if not isinstance(doc.get("seq"), int):
                unnumbered["evidence"] += 1
                continue
            evid[proc].append(doc)

    rep: Dict[str, Any] = {"procs": {}, "unparseable_lines": unparseable,
                           "unnumbered_lines": unnumbered}
    accepted_vids, named = set(), set()
    problems = bool(unparseable)
    for proc in sorted(set(steps) | set(evid)):
        st, ev = steps.get(proc, []), evid.get(proc, [])
        p: Dict[str, Any] = {
            "step_seq": _gaps([d["step_seq"] for d in st]),
            "evidence_seq": _gaps([d["seq"] for d in ev])}
        step_ids = {d.get("step_id") for d in st}
        by_step = collections.defaultdict(list)
        for d in ev:
            by_step[d.get("step_id")].append(d)
            if d.get("venue_order_id"):
                named.add(str(d["venue_order_id"]))
            if d.get("client_order_id"):
                named.add(str(d["client_order_id"]))
            if d.get("outcome") == "ACCEPTED" and d.get("venue_order_id"):
                accepted_vids.add(str(d["venue_order_id"]))
        p["outcomes"] = dict(collections.Counter(
            str(d.get("outcome")) for d in ev))
        p["evidence_without_step_line"] = sorted(
            {d.get("step_id") for d in ev} - step_ids, key=str)
        placed_missing, refusal_mismatch = [], []
        for d in st:
            sid = d.get("step_id")
            mine = by_step.get(sid, [])
            mine_vids = {str(e.get("venue_order_id")) for e in mine
                         if e.get("outcome") == "ACCEPTED"}
            for pl in d.get("placed") or ():
                vid = pl[3] if isinstance(pl, (list, tuple)) and len(pl) > 3 \
                    else (pl.get("venue_order_id") if isinstance(pl, dict) else None)
                if vid is not None and str(vid) not in mine_vids:
                    placed_missing.append({"step_seq": d["step_seq"],
                                           "step_id": sid, "venue_order_id": vid})
            refused = list(d.get("refused") or ())
            want_guard = sum(1 for r in refused if r != "SUBMIT_UNCERTAIN")
            want_fail = sum(1 for r in refused if r == "SUBMIT_UNCERTAIN")
            got_guard = sum(1 for e in mine if e.get("outcome") == "GUARD_REFUSED")
            got_fail = sum(1 for e in mine if e.get("outcome") in (
                "EXCEPTION", "TIMEOUT", "VENUE_REJECTED"))
            if (want_guard, want_fail) != (got_guard, got_fail):
                refusal_mismatch.append({
                    "step_seq": d["step_seq"], "step_id": sid,
                    "refused": refused, "evidence_guard": got_guard,
                    "evidence_submit_failure": got_fail})
        p["placed_without_evidence"] = placed_missing
        p["refusals_without_evidence"] = refusal_mismatch
        rep["procs"][proc] = p
        if (p["step_seq"]["missing"] or p["step_seq"]["repeated"]
                or p["evidence_seq"]["missing"] or p["evidence_seq"]["repeated"]
                or p["step_seq"]["out_of_order"] or p["evidence_seq"]["out_of_order"]
                or p["evidence_without_step_line"] or placed_missing
                or refusal_mismatch):
            problems = True
    ext = [o for o in (x.strip() for x in orders) if o]
    rep["exported_orders_without_evidence"] = [o for o in ext if o not in named]
    if rep["exported_orders_without_evidence"]:
        problems = True
    rep["accepted_venue_order_ids"] = len(accepted_vids)
    rep["ok"] = not problems
    return rep


def _read_orders(path: str) -> List[str]:
    """One id per line, or a JSON list of ids / of rows with an id key."""
    text = open(path, encoding="utf-8").read()
    try:
        doc = json.loads(text)
    except ValueError:
        return [ln.split(",")[0] for ln in text.splitlines()]
    out = []
    for r in doc if isinstance(doc, list) else []:
        if isinstance(r, dict):
            for k in ("venue_order_id", "order_id", "id", "client_order_id"):
                if r.get(k):
                    out.append(str(r[k]))
                    break
        else:
            out.append(str(r))
    return out


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--orders", help="venue order ids / client order ids")
    a = ap.parse_args(argv)
    lines: List[str] = []
    for path in a.logs:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines.extend(fh)
    rep = check(lines, _read_orders(a.orders) if a.orders else ())
    print(json.dumps(rep, indent=2, sort_keys=True, default=str))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
