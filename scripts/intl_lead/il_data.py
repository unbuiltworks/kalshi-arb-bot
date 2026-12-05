"""Intl-lead short-duration study: tape loaders (read-only, no network).

Reuses scripts/rn1_g1/g1_data.py (sources, gzip reader, ladder parser, slug and
family rules) and adds what a round-trip study needs and G1 dropped:
  * every sample is kept with its venue state ("us"), so a hold can see a market
    suspend / close / expire mid-hold (G1 kept OPEN rows only);
  * cumulative PMUS shares traded ("ush"), used by the maker fill model;
  * the recorder layout written by `deploy/l5_recorder/rec_fetch.py --unpack
    <data_dir> <legacy_dir>` (commit f7a4ad573): rec/cross_venue_*.jsonl,
    rec_soccer/cross_venue_*.jsonl, rec_mkts/mkts_*.jsonl (.jsonl or .jsonl.gz).

Sample dict: {"t": PMUS sample time (decision clock), "state",
  "fair_yes": intl mid or None, "fair_t": intl receive time (<= t), "fair_spr",
  "bids": [(p, q)] best first, "asks": [(p, q)] best first, "vol": cum shares or None}
"""
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "rn1_g1"))
import g1_data as G  # noqa: E402

OPEN = "MARKET_STATE_OPEN"


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _row_xv(d, slug):
    t = _f(d.get("tu"))
    if t is None:
        return None
    ib, ia, ti = _f(d.get("ib")), _f(d.get("ia")), _f(d.get("ti"))
    fair = fair_t = spr = None
    if ib is not None and ia is not None and ti is not None and 0 < ib < ia < 1 and ti <= t:
        fair, fair_t, spr = (ib + ia) / 2, ti, ia - ib
    bids = G._ladder(d.get("ub3") or ([[d.get("ub"), d.get("ubq")]] if d.get("ubq") else []), True)
    asks = G._ladder(d.get("ua3") or ([[d.get("ua"), d.get("uaq")]] if d.get("uaq") else []), False)
    kb, ka, tk = _f(d.get("kb")), _f(d.get("ka")), _f(d.get("tk"))
    kal = None
    if kb is not None and ka is not None and tk is not None and 0 < kb < ka < 1 and tk <= t:
        kal = (tk, (kb + ka) / 2, ka - kb)   # Kalshi YES quote (tri tapes only), receive time <= t
    return {"t": t, "state": d.get("us"), "fair_yes": fair, "fair_t": fair_t, "fair_spr": spr,
            "bids": bids, "asks": asks, "vol": _f(d.get("ush")), "kal": kal}


def _xv_lines(lines, slugfn):
    out = {}
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or "slug" not in d or d.get("tu") is None:
            continue
        r = _row_xv(d, d["slug"])
        if r is not None:
            out.setdefault(slugfn(d["slug"]), []).append(r)
    return out


def _ee(files):
    rows = []
    for fn in files:
        for line in G._gz_lines(fn):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("k") in ("I", "U") and d.get("s"):
                rows.append(d)
    rows.sort(key=lambda d: float(d["t"]))
    last_i, out = {}, {}
    for d in rows:
        s = G.norm_slug(d["s"])
        if d["k"] == "I":
            b = G._ladder(d.get("ib"), True)
            a = G._ladder(d.get("ia"), False)
            if b and a and b[0][0] < a[0][0]:
                last_i[s] = ((b[0][0] + a[0][0]) / 2, float(d["t"]), a[0][0] - b[0][0])
            else:
                last_i.pop(s, None)
            continue
        fi = last_i.get(s)
        out.setdefault(s, []).append(
            {"t": float(d["t"]), "state": d.get("us"),
             "fair_yes": fi[0] if fi else None, "fair_t": fi[1] if fi else None,
             "fair_spr": fi[2] if fi else None,
             "bids": G._ladder(d.get("ub"), True), "asks": G._ladder(d.get("ua"), False),
             "vol": _f(d.get("ush"))})
    return out


def _merge(dst, src):
    for k, v in src.items():
        dst.setdefault(k, []).extend(v)


def _finish(m):
    for k in list(m):
        v = sorted(m[k], key=lambda r: r["t"])
        # drop exact duplicate sample times (the same PMUS read written twice)
        out, last = [], None
        for r in v:
            if last is not None and r["t"] == last:
                continue
            out.append(r)
            last = r["t"]
        m[k] = out
    return m


def load_tapes():
    """The five committed paired tapes of the G1 study: {tag: {slug: [samples]}}."""
    res = {}
    for src, files in G.SOURCES.items():
        files = [f for f in files if os.path.exists(f)]
        m = {}
        if files:
            if src == "dec02":
                m = _ee(files)
            else:
                for fn in files:
                    _merge(m, _xv_lines(G._gz_lines(fn), G.norm_slug))
        res[src] = _finish(m)
    return res


# ---------------------------------------------------------------- recorder layout
REC_DIRS = {
    # sub-directory: (tag, file glob, slug -> US slug)
    "rec": ("rec_sports", "cross_venue_*.jsonl*", lambda s: s if s.startswith(G.PREFIXES) else "aec-" + s),
    "rec_soccer": ("rec_soccer", "cross_venue_*.jsonl*", lambda s: s if s.startswith(G.PREFIXES) else "atc-" + s),
    "rec_mkts": ("rec_mkts", "mkts_*.jsonl*", lambda s: s),
}


def _lines(fn):
    if fn.endswith(".gz"):
        return G._gz_lines(fn)
    with open(fn, errors="ignore") as fh:
        return fh.read().splitlines()


def load_rec(legacy_dir):
    """Layout of `rec_fetch.py --unpack <data_dir> <legacy_dir>`: {tag: {slug: [samples]}}."""
    res = {}
    for sub, (tag, pat, slugfn) in REC_DIRS.items():
        m = {}
        for fn in sorted(glob.glob(os.path.join(legacy_dir, sub, pat))):
            _merge(m, _xv_lines(_lines(fn), slugfn))
        res[tag] = _finish(m)
    return res
