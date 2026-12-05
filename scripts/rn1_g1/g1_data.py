"""RN1 G1 test: loaders for every committed tape that has BOTH a PMUS book with
displayed sizes AND an international (Polymarket intl CLOB) quote recorded with
its own receive time. Read-only; no network.

Each loader yields per-market lists of samples
    {"t": PMUS sample time (decision clock),
     "fair_yes": intl mid or None, "fair_t": intl receive time, "fair_spr",
     "bids": [(p, q)] best first, "asks": [(p, q)] best first}
A fair reading is attached only if it was RECEIVED at or before the PMUS
sample (fair_t <= t); the age rule is applied by the evaluator.

Sources (paths relative to the repo, or to G1_IN for files copied from other
branches; see reports/evidence/rn1_g1_taker_20261205/README.md):
  nov21   analysis/l5/sports_wallets/cross_venue_20261121_2218_0015_sizes.jsonl.gz
  nov28   analysis/l5/sports_wallets/cross_venue_20261128_1328_2255_depth.jsonl.gz
  nov29us origin/data/l5-sports-evidence:data/sports_evidence/recordings/cross_venue_20261129_1305-1605.jsonl.gz
  nov29tn origin/dev/l5-rc1:analysis/l5/sports/rc1_completion_20261203/tapes/rec_tennis/frames/tri_20261129T1{4,5}.jsonl.gz
  dec02   origin/dev/l5-rc1:.../tapes/eecap/out/ee_20261202T18_2260.jsonl.gz  (I/U rows)
Excluded: cross_venue_20261121_2027_2217 (no displayed sizes), the *_slim 28 Nov
file (same samples as _depth without levels), ee_20261202T18.jsonl.gz (corrupt
gzip), ee_..._2062 (a prefix of _2260).
"""
import glob
import gzip
import json
import os
import zlib

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IN = os.environ.get("G1_IN", "")

SOURCES = {
    "nov21": [os.path.join(REPO, "analysis/l5/sports_wallets/cross_venue_20261121_2218_0015_sizes.jsonl.gz")],
    "nov28": [os.path.join(REPO, "analysis/l5/sports_wallets/cross_venue_20261128_1328_2255_depth.jsonl.gz")],
    "nov29us": [os.path.join(IN, "cross_venue_20261129_1305-1605.jsonl.gz")],
    "nov29tn": [os.path.join(IN, "tri_20261129T14.jsonl.gz"), os.path.join(IN, "tri_20261129T15.jsonl.gz")],
    "dec02": [os.path.join(IN, "ee_ee_20261202T18_2260.jsonl.gz")],
}


def _f(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v


PREFIXES = ("aec-", "asc-", "tsc-", "atc-", "astatc-")


def norm_slug(s):
    return s if s.startswith(PREFIXES) else "aec-" + s


def family(slug):
    t = norm_slug(slug).split("-")
    if t[0] in ("atc", "asc", "tsc", "astatc"):
        return "soccer"
    lg = t[1] if len(t) > 1 else "?"
    if lg == "cbb":
        return "cbb"
    if lg == "cfb":
        return "cfb"
    if lg in ("nfl",):
        return "nfl"
    if lg in ("nhl", "ahl"):
        return "hockey"
    if lg in ("nba", "wnba"):
        return "nba"
    if lg in ("atpdb", "wtadb"):
        return "tennis_doubles"
    if lg in ("atp", "wta", "itfme", "itfwo", "utr", "atpch", "wtach"):
        return "tennis"
    if lg in ("cs2", "valorant", "lol", "dota2", "cod", "r6", "ow"):
        return "esports"
    return "other:" + lg


def _ladder(levels, best_first_desc):
    out = []
    for x in levels or []:
        try:
            p, q = float(x[0]), float(x[1] or 0)
        except (TypeError, ValueError, IndexError):
            continue
        if 0 < p < 1 and q > 0:
            out.append((p, q))
    out.sort(key=lambda z: -z[0] if best_first_desc else z[0])
    return out


def _gz_lines(fn):
    raw = open(fn, "rb").read()
    try:
        txt = gzip.decompress(raw).decode()
    except Exception:  # noqa: BLE001  tolerate a truncated final member
        txt = zlib.decompressobj(31).decompress(raw).decode(errors="ignore")
    return txt.splitlines()


def _xv(files):
    out = {}
    for fn in files:
        for line in _gz_lines(fn):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or "slug" not in d or d.get("tu") is None:
                continue
            if d.get("us") not in (None, "MARKET_STATE_OPEN"):
                continue
            t = float(d["tu"])
            ib, ia, ti = _f(d.get("ib")), _f(d.get("ia")), _f(d.get("ti"))
            fair = fair_t = spr = None
            if ib is not None and ia is not None and ti is not None and 0 < ib < ia < 1 and ti <= t:
                fair, fair_t, spr = (ib + ia) / 2, ti, ia - ib
            bids = _ladder(d.get("ub3") or ([[d.get("ub"), d.get("ubq")]] if d.get("ubq") else []), True)
            asks = _ladder(d.get("ua3") or ([[d.get("ua"), d.get("uaq")]] if d.get("uaq") else []), False)
            out.setdefault(norm_slug(d["slug"]), []).append(
                {"t": t, "fair_yes": fair, "fair_t": fair_t, "fair_spr": spr,
                 "bids": bids, "asks": asks})
    return out


def _ee(files):
    """2 Dec capture: separate intl (I) and PMUS (U) rows; the fair for a U row
    is the latest I row of the same slug received at or before it."""
    rows = []
    for fn in files:
        for line in _gz_lines(fn):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("k") in ("I", "U") and d.get("s"):
                rows.append(d)
    rows.sort(key=lambda d: float(d["t"]))
    last_i, out = {}, {}
    for d in rows:
        s = norm_slug(d["s"])
        if d["k"] == "I":
            b = _ladder(d.get("ib"), True)
            a = _ladder(d.get("ia"), False)
            if b and a and b[0][0] < a[0][0]:
                last_i[s] = ((b[0][0] + a[0][0]) / 2, float(d["t"]), a[0][0] - b[0][0])
            else:
                last_i.pop(s, None)
            continue
        if d.get("us") not in (None, "MARKET_STATE_OPEN"):
            continue
        fi = last_i.get(s)
        out.setdefault(s, []).append(
            {"t": float(d["t"]), "fair_yes": fi[0] if fi else None,
             "fair_t": fi[1] if fi else None, "fair_spr": fi[2] if fi else None,
             "bids": _ladder(d.get("ub"), True), "asks": _ladder(d.get("ua"), False)})
    return out


def load_all():
    """{source: {slug: [samples sorted by t]}}"""
    res = {}
    for src, files in SOURCES.items():
        files = [f for f in files if os.path.exists(f)]
        if not files:
            res[src] = {}
            continue
        m = _ee(files) if src == "dec02" else _xv(files)
        for v in m.values():
            v.sort(key=lambda r: r["t"])
        res[src] = m
    return res
