"""Loaders for the 29 Nov scaling study (OFFLINE, THEORETICAL): the same
two recorded slates as the throughput study, the 28 Nov tape WITH displayed
levels and traded volume (fill model "queue"), and each game's kick-off."""
import datetime as dt
import gzip
import json
import sys
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
import common as C  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402

W = "analysis/l5/sports_wallets/"
SETS = {
    "IS_21nov": ([W + "cross_venue_20261121_2027_2217.jsonl.gz",
                  W + "cross_venue_20261121_2218_0015_sizes.jsonl.gz"],
                 "analysis/l5/sports/directional/market_meta_20261121.json"),
    "OOS_28nov": ([W + "cross_venue_20261128_1328_2255_depth.jsonl.gz"],
                  "analysis/l5/sports/directional/market_meta_20261128.json"),
}
FILLS = ("touch", "through", "queue")


def starts(paths):
    out = {}
    for p in paths:
        with gzip.open(p, "rt") as fh:
            for line in fh:
                if not line.startswith('{"games"'):
                    continue
                r = json.loads(line)
                out.update({"aec-" + k: v
                            for k, v in (r.get("starts") or {}).items()})
                for g in r.get("games") or []:
                    try:
                        out["aec-" + g["slug"]] = dt.datetime.fromisoformat(
                            str(g["start"]).replace(" ", "T").replace(
                                "+00", "+00:00")).timestamp()
                    except Exception:
                        pass
    return out


def load(name):
    paths, mp = SETS[name]
    fr = B.load_cross_venue(paths)
    fr = {s: f for s, f in fr.items() if C.sport(s) in C.SPORTS}
    meta = json.loads(open(mp).read())
    st = starts(paths)
    for s, f in fr.items():
        al = B.align_intl(f)
        meta.setdefault(s, {})['flip'] = None if al is None else (not al)
        if s in st:
            meta[s]['start_t'] = st[s]
    return fr, meta


GAP_S = 60.0


def hours(data):
    """RECORDED hours: the time some market was being recorded, holes
    longer than GAP_S excluded (28 Nov: 13:28-14:13Z and 17:58-22:55Z,
    5.7 h, not the 9.46 h between first and last frame)."""
    fr, _m = data
    ts = sorted({round(f["t"]) for v in fr.values() for f in v})
    return sum(min(b - a, GAP_S) for a, b in zip(ts, ts[1:])
               if b - a <= GAP_S) / 3600.0


run, summary, paired = C.run, C.summary, C.paired
LIVE_POL = C.LIVE_POL
# every run of the scaling study cancels resting bids at a recording hole
LIVE_SIM = dict(C.LIVE_SIM, max_gap_s=GAP_S)
UNL = dict(LIVE_SIM, max_markets=None)
