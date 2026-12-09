"""ILLUSTRATIVE ONLY (2 Dec 2026). Tonight's raw log rows were not available,
so this reconstructs the favoured-side decisions of aec-nba-ind-cle-2026-12-01
(favourite Cavaliers = NO) from the reported PATTERN only: about 5 hours of
passes, favoured NO touch 0.52-0.73 against a conservative NO fair
0.515-0.685 (fair minus a haircut). The path below is synthetic (a smooth
drift of the conservative fair across that range, the touch 0.5-4.5c above
it, an assumed 1c haircut between the fresh and the conservative fair). It
counts, per admission profile, the passes on which a favoured bid would REST
and how far below the touch -- decisions only: no fills, no P&L, no intl
guard (its mid was not reported). Uses the engine's own admission functions.

    python3 analysis/l5/sports/throughput/favorite_simple_nba_illustrative.py
"""
import collections
import math
import os
import sys

sys.path.insert(0, '.')
for _k in [k for k in os.environ if k.startswith("PMUS_")]:
    os.environ.pop(_k)
from decimal import Decimal as D  # noqa: E402

from src import pmus_rn1_replica as R  # noqa: E402
from src import pmus_sports_two_sided as M  # noqa: E402

TICK = D("0.01")
HAIRCUT = D("0.01")          # assumed: fresh NO fair - conservative NO fair


def path(n=600):
    """n passes (~30 s apart, 5 h): (conservative NO fair, NO touch)."""
    out = []
    for i in range(n):
        x = i / (n - 1)
        c = D("0.515") + D("0.17") * D(str(round(
            0.5 - 0.5 * math.cos(math.pi * (x * 1.6 % 1.0 + 0.0)), 4)))
        gap = D("0.005") + D("0.04") * D(str(round(
            0.5 + 0.5 * math.sin(7.3 * x * math.pi), 4)))
        t = min(D("0.73"), (c + gap).quantize(TICK))
        out.append((c.quantize(D("0.0001")), t))
    return out


def decide(cons, touch, profile, max_ticks=10):
    """The favoured NO bid one pass would rest: (price, ticks below touch)
    or None. prob in YES terms: NO conservative = 1 - hi, NO fresh = 1 - p."""
    hi = 1 - cons
    p = hi - HAIRCUT
    prob = {"p": p, "lo": p - HAIRCUT, "hi": hi, "source": "intl"}
    kind, depth = profile
    adm = (lambda px: M.Engine.best_bid_admit(prob, "NO", px)) \
        if kind == "production" else \
        (lambda px: M.Engine.best_bid_admit_simple(prob, "NO", px))
    if adm(touch)["ok"]:
        return touch, 0
    if not depth:
        return None
    for k in range(1, max_ticks + 1):
        px = touch - k * TICK
        if px < R.PX_MIN:
            break
        if adm(px)["ok"]:
            return px, k
    return None


PROFILES = collections.OrderedDict([
    ("production favorite (touch only)", (("production", False), {})),
    ("simple, gates unchanged (depth)", (("simple", True),
                                         dict(fresh=False, edge="0.01"))),
    ("relaxed fresh fair, min edge 0.01", (("simple", True),
                                           dict(fresh=True, edge="0.01"))),
    ("relaxed fresh fair, min edge 0.005", (("simple", True),
                                            dict(fresh=True, edge="0.005"))),
    ("relaxed fresh fair, min edge 0", (("simple", True),
                                        dict(fresh=True, edge="0"))),
])


def main():
    pts = path()
    print("ILLUSTRATIVE (synthetic path from the reported pattern; "
          "decisions only, no fills)\n")
    print("| Profile | Passes | Rest at touch | Rest below touch | "
          "Median ticks below | None |")
    print("|---|---|---|---|---|---|")
    for name, (prof, cfg) in PROFILES.items():
        M.BEST_BID_ACQ_FRESH_FAIR = cfg.get("fresh", False)
        M.BEST_BID_ACQ_MIN_EDGE = D(cfg.get("edge", "0.01"))
        at = below = none = 0
        ks = []
        for c, t in pts:
            r = decide(c, t, prof)
            if r is None:
                none += 1
            elif r[1] == 0:
                at += 1
            else:
                below += 1
                ks.append(r[1])
        ks.sort()
        med = ks[len(ks) // 2] if ks else "-"
        print("| %s | %d | %d | %d | %s | %d |" % (
            name, len(pts), at, below, med, none))


if __name__ == "__main__":
    main()
