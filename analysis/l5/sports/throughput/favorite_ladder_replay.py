"""Favoured-side ladder / offset (PMUS_BEST_BID_ACQ_LADDER, _OFFSET_TICKS,
_RECENTRE, PMUS_BEST_BID_ACQ_HYST) against Route B and production favorite
(2 Dec 2026). OFFLINE, SIMULATED -- same tapes, fill model, caps, $3 stop
counting resting bids and economics columns as favorite_simple_replay.py
(which it drives). Rewards THEORETICAL; no PAID rows exist for these
markets.

"live" = the owner's live settings of 1-2 Dec: PMUS_BEST_BID_MIN_EDGE_USD=-1,
PMUS_BEST_BID_AS_USD=0, intl guard margin -100 (modelled as the guard's
not-cheap leg off). "gates" = the production defaults.

    python3 analysis/l5/sports/throughput/favorite_ladder_replay.py OUT.json
"""
import collections
import sys

sys.path.insert(0, 'analysis/l5/sports/throughput')
import favorite_simple_replay as F  # noqa: E402

LIVE = {"bb_min_edge_usd": "-1", "bb_as_usd": "0",
        "bb_acq_skip_not_cheap": True}


def lad(n, clip="0.2", usd=None, live=False, off=0, mode="move",
        hyst="0.02"):
    p = dict(F.simple(clip, usd), bb_acq_ladder=n, bb_acq_offset_ticks=off,
             bb_acq_recentre=mode, bb_acq_hyst=hyst)
    return dict(p, **LIVE) if live else p


V = collections.OrderedDict([
    ("Route B", F.BB),
    ("favorite (production)", F.FAV),
    ("favorite (production), single-level model",
     {k: v for k, v in F.FAV.items() if k != "bb_levels"}),
])
for live in (False, True):
    for n in (1, 3, 5):
        for sz, kw in (("clip 0.2", {}), ("$0.20", {"usd": "0.20"})):
            V["N=%d %s, %s" % (n, sz, "live" if live else "gates")] = \
                lad(n, live=live, **kw)
for n in (1, 3, 5):
    V["N=%d clip 0.2, live, offset 1" % n] = lad(n, live=True, off=1)
V["N=1 clip 0.2, live, offset 1, re-centre on fill"] = \
    lad(1, live=True, off=1, mode="fill")
V["N=5 clip 0.2, live, hyst 0.06"] = lad(5, live=True, hyst="0.06")
V["N=1 clip 0.2, live, offset 1, hyst 0.06"] = \
    lad(1, live=True, off=1, hyst="0.06")
F.VARIANTS.clear()
F.VARIANTS.update(V)

if __name__ == "__main__":
    F.main()
