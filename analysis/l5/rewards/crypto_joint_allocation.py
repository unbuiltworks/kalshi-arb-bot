"""Read-only: what a given crypto LOSS ALLOWANCE buys in the daily-crypto
reward programme, beside the sports stop, from recorded books.

  TOUCH_GATE=1 python3 analysis/l5/rewards/crypto_joint_allocation.py \\
      <tape.jsonl.gz> [...]

For each crypto cap (the loss allowance: the dearest lone leg that can be
lost, summed over the markets quoted) it sizes the largest quote that fits,
one market or all three, and reports the modelled share, the reward under
both allocation hypotheses, whether the venue's $1.00 payment floor is
cleared with a 25% buffer, the lane's conservative fill-loss cost and the
net. Resting capital (cash tied up in both bids) is reported separately
from the loss allowance. Then the smallest size that clears the buffered
floor at all, and what it needs. MODELLED from displayed books; neither
allocation hypothesis is verified.
"""
import math
import runpy
import sys
from decimal import Decimal as D
from pathlib import Path

mv = runpy.run_path(str(Path(__file__).with_name("crypto_min_viable.py")),
                    run_name="mv")
load, measure, CR = mv["load"], mv["measure"], mv["CR"]
POLICIES, HYP, POOL, LOSS = mv["POLICIES"], mv["HYP"], mv["POOL"], mv["LOSS"]

ROOM = D("7.3943")
SPORTS = D("6.50")
CAPS = (D("0.50"), D("1"), D("2"), D("3"), D("7"))
CLIP = 2
BUFFER = D("1.25")                 # the $1.00 floor with a 25% margin
MAXQ = 400


def main(paths):
    print("lifetime room $%s, sports stop $%s -> left for crypto $%s" % (
        ROOM, SPORTS, ROOM - SPORTS))
    print("a crypto cap above that needs the sports reservation cut to "
          "room - cap, or more loss allowance:")
    for c in CAPS:
        print("  cap $%-5s sports reservation would be $%6.4f%s" % (
            c, ROOM - c, "  (fits today)" if c <= ROOM - SPORTS else ""))
    for path in paths:
        by = {CR.asset_of(s): r for s, r in load(path).items()}
        assets = sorted(by)
        print("\nsample: %s" % Path(path).name)
        memo = {}

        def m(a, name, cfg, q):
            k = (a, name, q)
            if k not in memo:
                memo[k] = measure(by[a], cfg, q)
            return memo[k]
        for name, cfg in POLICIES:
            unit = {a: m(a, name, cfg, 1)["leg"] for a in assets}
            print(" policy: %s   (dearest leg per contract: %s)" % (
                name, ", ".join("%s $%.2f" % (a, unit[a]) for a in assets)))
            print("  %-5s %-10s %4s %8s %8s %14s %7s %14s %s" % (
                "cap", "layout", "qty", "capital", "share",
                "reward wh/eq", "cost", "net wh/eq", "floor+25% wh/eq"))
            for cap in CAPS:
                rows = []
                for a in assets:               # one market
                    q = int(float(cap) / unit[a]) if unit[a] else 0
                    if q >= 1:
                        rows.append((a, q, [m(a, name, cfg, q)]))
                q3 = int(float(cap) / sum(unit.values())) if all(
                    unit.values()) else 0
                if q3 >= 1:
                    rows.append(("all 3", q3, [m(a, name, cfg, q3)
                                               for a in assets]))
                if not rows:
                    print("  $%-4s nothing fits (one contract's leg is "
                          "dearer than the cap)" % cap)
                for lay, q, ms in rows:
                    sh = sum(x["share"] for x in ms)
                    cost = sum((LOSS * D(str(x["leg"])) for x in ms), D(0))
                    rew = [POOL * f * D(str(sh)) for _h, f in HYP]
                    net = [(r if r >= 1 else D(0)) - cost for r in rew]
                    print("  $%-4s %-10s %4d %8.2f %7.3f%% %6.2f /%6.2f "
                          "%7.2f %+6.2f /%+6.2f  %s / %s%s" % (
                              cap, lay, q, sum(x["capital"] for x in ms),
                              100 * sh, rew[0], rew[1], cost, net[0],
                              net[1], "yes" if rew[0] >= BUFFER else "no",
                              "yes" if rew[1] >= BUFFER else "no",
                              "   [over the %d-contract clip]" % CLIP
                              if q > CLIP else ""))
            print("  smallest size clearing the buffered floor ($%s/day):"
                  % BUFFER)
            for lay in assets + ["all 3"]:
                for hname, f in HYP:
                    hit = None
                    for q in range(1, MAXQ + 1):
                        if q > 30 and q % 5:
                            continue
                        ms = [m(a, name, cfg, q) for a in
                              (assets if lay == "all 3" else [lay])]
                        sh = sum(x["share"] for x in ms)
                        if POOL * f * D(str(sh)) >= BUFFER:
                            hit = (q, ms, sh)
                            break
                    if not hit:
                        print("    %-5s %-5s not reached up to %d" % (
                            lay, hname, MAXQ))
                        continue
                    q, ms, sh = hit
                    leg = sum(x["leg"] for x in ms)
                    rew = POOL * f * D(str(sh))
                    cost = sum((LOSS * D(str(x["leg"])) for x in ms), D(0))
                    print("    %-5s %-5s qty %3d  loss allowance $%6.2f  "
                          "capital $%7.2f  reward $%5.2f  cost $%5.2f  "
                          "net %+6.2f  fills/day <= %.0f  room beside "
                          "sports $%.2f" % (
                              lay, hname, q, leg,
                              sum(x["capital"] for x in ms), rew, cost,
                              rew - cost, sum(x["fills_day"] for x in ms),
                              float(SPORTS) + leg))


if __name__ == "__main__":
    main(sys.argv[1:])
