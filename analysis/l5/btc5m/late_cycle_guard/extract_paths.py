"""Extract BOOK-ONLY per-window paths from saved Railway log exports (read-only).

Input: JSON exports with a top-level `deploy` list (or `rows`) of {timestamp, message}, or a log-query result
`rows: {columns: [{name}], rows: [[timestamp, message], ...]}`. Lines used:
  L5_BTC5M_STEP {...}            -> market, t_in_window_s, UP bid/ask, touch depth (shares)
  L5_BTC5M_STEP .fills           -> own live fills (side, qty, price, t) for the fill-model diagnostic only
  L5_BTC5M_SESSION_REPORT {...}  -> settlement outcome when the export carries it (UP wins iff yes_value 1)

Output (one JSON document): {market: {"steps": [[t, bid, ask, bid_shares, ask_shares], ...],
"own_fills": [[t, side, price, qty], ...], "outcome": "UP"|"DOWN"|null, "sources": [...]}}.

Nothing else is copied: no order ids, client ids, fill ids, account or balance fields, session ids or
deployment ids. Usage: python3 extract_paths.py OUT.json EXPORT.json [EXPORT.json ...]"""
from __future__ import annotations

import json
import os
import sys
from collections import defaultdict


def _rows(doc):
    """{deploy: [...]}, {rows: [...]} or a query result {rows: {columns: [{name}], rows: [[...], ...]}}."""
    if isinstance(doc, dict):
        r = doc.get("deploy") or doc.get("rows") or []
        if isinstance(r, dict):
            cols = [c.get("name") for c in r.get("columns") or []]
            return [dict(zip(cols, x)) for x in r.get("rows") or [] if isinstance(x, list)]
        return r
    return doc if isinstance(doc, list) else []


def _json_after(msg, tag):
    if not msg.startswith(tag + " "):
        return None
    try:
        return json.loads(msg[len(tag) + 1:])
    except ValueError:
        return None


def _f(x):
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def _outcome(rep):
    """UP / DOWN from a session report's settlement block, if terminal."""
    st = rep.get("settlement") or {}
    for blk in (st.get("last") or {}, st):
        res = (blk or {}).get("resolution") or {}
        yv = res.get("yes_value")
        if yv is None:
            yv = (blk or {}).get("settlement_px")
        v = _f(yv)
        if v is not None and v in (0.0, 1.0):
            return "UP" if v == 1.0 else "DOWN"
    return None


def extract(paths):
    out = defaultdict(lambda: {"steps": {}, "own_fills": set(), "outcome": None, "sources": set()})
    for p in paths:
        with open(p) as fh:
            doc = json.load(fh)
        for r in _rows(doc):
            msg = (r.get("message") if isinstance(r, dict) else str(r)) or ""
            j = _json_after(msg, "L5_BTC5M_STEP")
            if j is not None:
                mk, t = j.get("market"), _f(j.get("t_in_window_s"))
                if not mk or t is None:
                    continue
                w = out[mk]
                w["sources"].add(os.path.basename(p))
                dep = j.get("depth_at_decision") or j.get("depth") or {}
                w["steps"][round(t, 2)] = [round(t, 2), _f(j.get("bid")), _f(j.get("ask")),
                                           _f(dep.get("bid_shares")), _f(dep.get("ask_shares"))]
                for fl in j.get("fills") or []:
                    if isinstance(fl, list) and len(fl) >= 3:
                        w["own_fills"].add((round(t, 2), str(fl[0]), _f(fl[2]), _f(fl[1])))
                continue
            j = _json_after(msg, "L5_BTC5M_SESSION_REPORT")
            if j is not None and j.get("market"):
                oc = _outcome(j)
                if oc:
                    out[j["market"]]["outcome"] = oc
    res = {}
    for mk, w in sorted(out.items()):
        res[mk] = {"steps": [w["steps"][k] for k in sorted(w["steps"])],
                   "own_fills": sorted(w["own_fills"]), "outcome": w["outcome"],
                   "sources": sorted(w["sources"])}
    return res


if __name__ == "__main__":
    doc = extract(sys.argv[2:])
    with open(sys.argv[1], "w") as fh:
        json.dump(doc, fh, indent=0, sort_keys=True)
    for mk, w in doc.items():
        ts = [s[0] for s in w["steps"]]
        print(mk, len(ts), (ts[0], ts[-1]) if ts else None, "fills", len(w["own_fills"]), "outcome", w["outcome"])
