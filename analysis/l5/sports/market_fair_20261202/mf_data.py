"""Loaders for the market-derived fair evaluation (read-only).

Tapes (scratch recordings; paths passed via MF_S = scratch root):
  TRAIN  tp_data/cross_venue_20261128_*.jsonl   28 Nov, US 3 levels + sizes,
         cumulative shares traded (ush), intl best bid/ask
  TEST   rec_mkts/mkts_20261129_*.jsonl          29 Nov, spreads/totals/props,
         US + intl 3 levels, outcomes in rec_mkts/market_meta.json
  TEST   rec_tennis/frames/tri_20261129T*.jsonl  29 Nov, tennis, US 3 levels,
         intl top, Kalshi top, score / ended flag
  TEST   book_samples_1505-1638Z.jsonl.gz        2 Dec, table tennis / ITF
         (committed under reward_scoring_20261202), full levels, traded
Outcome of a tape market: venue meta when present, else RESOLVED-IN-TAPE
(last US mid >= 0.97 -> 1, <= 0.03 -> 0, else unknown). Labelled as such.
"""
import glob
import gzip
import json
import os

S = os.environ.get("MF_S", "")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))))


def _f(x):
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def _rows(pattern, op=open):
    for fn in sorted(glob.glob(pattern)):
        with op(fn, "rt") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    yield d


def _xv(pattern):
    """{slug: [obs]} for the cross-venue style recordings."""
    out = {}
    for d in _rows(pattern):
        if "slug" not in d or d.get("tu") is None:
            continue
        if d.get("us") not in (None, "MARKET_STATE_OPEN"):
            continue
        ib, ia = _f(d.get("ib")), _f(d.get("ia"))
        ext = None
        if ib is not None and ia is not None and 0 < ib < ia < 1 and \
                ia - ib <= 0.10 and d.get("ti") is not None:
            ext = {"p": (ib + ia) / 2, "lo": ib, "hi": ia,
                   "age": max(0.0, float(d["tu"]) - float(d["ti"]))}
        k = None
        kb, ka = _f(d.get("kb")), _f(d.get("ka"))
        if kb is not None and ka is not None and 0 < kb < ka < 1 and \
                ka - kb <= 0.10 and d.get("tk") is not None:
            k = {"p": (kb + ka) / 2, "lo": kb, "hi": ka,
                 "age": max(0.0, float(d["tu"]) - float(d["tk"]))}
        out.setdefault(d["slug"], []).append({
            "t": float(d["tu"]), "bids": d.get("ub3") or [],
            "asks": d.get("ua3") or [], "vol": _f(d.get("ush")),
            "last": None, "intl": ext, "kalshi": k,
            "ended": d.get("en"), "kind": d.get("kind")})
    for v in out.values():
        v.sort(key=lambda r: r["t"])
    return out


def _mid(r):
    try:
        b = max(float(x[0]) for x in r["bids"])
        a = min(float(x[0]) for x in r["asks"])
        return (a + b) / 2
    except (ValueError, TypeError, IndexError):
        return None


def tape_outcome(obs):
    for r in reversed(obs):
        m = _mid(r)
        if m is not None:
            return 1 if m >= 0.97 else 0 if m <= 0.03 else None
    return None


def train():
    return _xv(os.path.join(S, "tp_data/cross_venue_20261128_*.jsonl")), {}


def test_mkts():
    obs = _xv(os.path.join(S, "rec_mkts/mkts_20261129_*.jsonl"))
    meta = json.load(open(os.path.join(S, "rec_mkts/market_meta.json")))
    out = {k: (v.get("outcome_yes") if v.get("closed") else None)
           for k, v in meta.items()}
    return obs, out


def test_tennis():
    obs = _xv(os.path.join(S, "rec_tennis/frames/tri_20261129T*.jsonl"))
    return obs, {k: tape_outcome(v) for k, v in obs.items()}


def test_tt():
    p = os.path.join(REPO, "analysis/l5/sports/reward_scoring_20261202/"
                     "book_samples_1505-1638Z.jsonl.gz")
    out = {}
    for d in _rows(p, gzip.open):
        if d.get("kind") != "book" or d.get("bids") is None:
            continue
        s = d["slug"]
        if not s.startswith("aec-"):
            continue
        out.setdefault(s, []).append({
            "t": float(d["t"]), "bids": d["bids"], "asks": d["asks"],
            "vol": _f(d.get("traded")), "last": _f(d.get("last")),
            "intl": None, "kalshi": None, "ended": None, "kind": "moneyline"})
    return out, {}


def fills():
    return json.load(open(os.path.join(S, "asel/fills_unified.json")))
