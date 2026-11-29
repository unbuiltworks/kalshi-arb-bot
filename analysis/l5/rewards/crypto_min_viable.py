"""Read-only: minimum viable quote size and capital for the daily-crypto
reward programme, by allocation hypothesis.

  python3 analysis/l5/rewards/crypto_min_viable.py <tape.jsonl.gz> [...]

For each recorded sample it replays the lane's own quotes() at a grid of
sizes, one tick back and at the best price, and reports per market:

  share      our fraction of the market's paying seconds, averaged over ALL
             snapshots (so time not quotable counts as zero)
  fills/day  UPPER BOUND on contracts filled against us per day, from the
             venue's traded count when the best price fell through our bid
  reward     share x the market's slice of the $150 pool under a HYPOTHESIS:
               whole   each market has its own $150
               equal   one $150 pool, a third each
  cost       the lane's conservative fill loss: one one-sided fill a day
             losing 10% of the dearest leg (FILL_PROB_DAY_UPPER x
             FILL_LOSS_FRAC_UPPER x leg)
  net        reward (zero under the $1.00 floor) - cost

TOUCH_GATE=1 in the environment applies the account's minimum-liquidity
gate as the lane does (sports d76224fa5): no new bid on a side whose best
price shows fewer than 10 contracts. A "best price" made of dust orders is
then not quoted against at all.

Then the smallest size whose net is positive, with its resting capital and
worst-case leg. Everything is MODELLED from displayed books; the allocation
is NOT known and neither hypothesis is treated as verified.
"""
import gzip
import json
import runpy
import sys
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from src import pmus_crypto_rewards as CR  # noqa: E402

_replay = runpy.run_path(str(Path(__file__).with_name(
    "crypto_policy_replay.py")), run_name="replay")
book_of, PROG = _replay["book_of"], dict(_replay["PROG"], M_program=1)
T = D("0.01")
import os  # noqa: E402
TOUCH_GATE = os.getenv("TOUCH_GATE", "0") == "1"
MIN_TOUCH = 10.0


def touch_ok(book):
    bids, asks = CR.book_levels(book, 0.01)
    return bool(bids and asks and bids[max(bids)] >= MIN_TOUCH and
                asks[min(asks)] >= MIN_TOUCH)


SIZES = (1, 2, 5, 10, 25, 50, 100, 200, 400)
POLICIES = (("1 tick back", {"allow_touch": False}),
            ("best price", {"depth_ticks": 0}))
POOL = D(150)
HYP = (("whole", D(1)), ("equal", D(1) / D(3)))
FLOOR = D(1)
LOSS = D(str(CR.FILL_PROB_DAY_UPPER)) * D(str(CR.FILL_LOSS_FRAC_UPPER))


def load(path):
    by = {}
    opener = gzip.open if str(path).endswith(".gz") else open
    for ln in opener(path, "rt"):
        r = json.loads(ln)
        if CR.tradable(r.get("slug") or ""):
            by.setdefault(r["slug"], []).append(r)
    return {s: sorted(v, key=lambda r: r["t"]) for s, v in by.items()}


def measure(rows, cfg, qty):
    books = [book_of(r) for r in rows]
    tops = [CR.assess(b, PROG, T) for b in books]
    vol = [float(r.get("shares") or 0) for r in rows]
    hours = (rows[-1]["t"] - rows[0]["t"]) / 3600 or 1e-9
    share = legs = cap = 0.0
    ok = 0
    fills = 0.0
    prev = None
    for i, b in enumerate(books):
        q = CR.quotes(book_md=b, program=PROG, tick=T,
                      pos={"YES": 0, "NO": 0}, cost={"YES": 0, "NO": 0},
                      c={**cfg, "qty": qty, "min_qty": 1})
        if prev:
            bb, ba = tops[i]["best_bid_ex_own"], tops[i]["best_ask_ex_own"]
            for side, px in prev.items():
                best = bb if side == "YES" else (None if ba is None
                                                 else 1 - ba)
                got = min(float(qty), vol[i] - vol[i - 1])
                if best is not None and best < px - 1e-9 and got > 0:
                    fills += got
        prev = None
        if q["YES"] and q["NO"] and (not TOUCH_GATE or touch_ok(b)):
            ok += 1
            share += q["model"]["share"]
            prev = {s: float(q[s]["px"]) for s in ("YES", "NO")}
            legs = max(legs, max(prev.values()) * qty)
            cap = max(cap, sum(prev.values()) * qty)
    n = len(books)
    return {"share": share / n, "quotable": ok / n, "leg": legs,
            "capital": cap, "fills_day": fills * 24 / hours}


def main(paths):
    for path in paths:
        by = load(path)
        print("\nsample:", Path(path).name,
              "(with the 10-contract touch gate)" if TOUCH_GATE else "")
        table = {}
        for slug, rows in sorted(by.items()):
            a = CR.asset_of(slug)
            for name, cfg in POLICIES:
                for q in SIZES:
                    table[(a, name, q)] = measure(rows, cfg, q)
        print("  %-5s %-12s %5s %9s %8s %9s %9s  %s" % (
            "asset", "policy", "qty", "share", "quot.", "fills/d",
            "cost", "net whole / equal (reward under $1.00 = 0)"))
        for (a, name, q), m in table.items():
            cost = LOSS * D(str(m["leg"]))
            nets = []
            for _h, frac in HYP:
                rew = POOL * frac * D(str(m["share"]))
                nets.append((rew if rew >= FLOOR else D(0)) - cost)
            print("  %-5s %-12s %5d %8.3f%% %7.0f%% %9.1f %9.2f  "
                  "%+8.2f / %+8.2f" % (a, name, q, 100 * m["share"],
                                       100 * m["quotable"], m["fills_day"],
                                       cost, nets[0], nets[1]))
        print("  minimum size with positive conservative net "
              "(market-scope floor):")
        for a in sorted({k[0] for k in table}):
            for name, _cfg in POLICIES:
                for hname, frac in HYP:
                    hit = None
                    for q in SIZES:
                        m = table[(a, name, q)]
                        rew = POOL * frac * D(str(m["share"]))
                        if rew >= FLOOR and rew > LOSS * D(str(m["leg"])):
                            hit = (q, m, rew)
                            break
                    if hit:
                        q, m, rew = hit
                        print("    %-4s %-12s %-6s qty %4d  capital $%7.2f"
                              "  worst leg $%6.2f  reward $%5.2f/day" % (
                                  a, name, hname, q, m["capital"], m["leg"],
                                  rew))
                    else:
                        print("    %-4s %-12s %-6s none up to %d" % (
                            a, name, hname, SIZES[-1]))
        print("  programme-period floor (the three markets' rewards add "
              "up), same size in all three:")
        for name, _cfg in POLICIES:
            for hname, frac in HYP:
                hit = None
                for q in SIZES:
                    ms = [table[(a, name, q)] for a in
                          sorted({k[0] for k in table})]
                    rew = sum((POOL * frac * D(str(m["share"])) for m in ms),
                              D(0))
                    cost = sum((LOSS * D(str(m["leg"])) for m in ms), D(0))
                    if rew >= FLOOR and rew > cost:
                        hit = (q, rew, cost, sum(m["capital"] for m in ms),
                               sum(m["leg"] for m in ms))
                        break
                if hit:
                    print("    %-12s %-6s qty %4d  capital $%7.2f  worst "
                          "$%6.2f  reward $%5.2f  cost $%5.2f /day" % (
                              name, hname, hit[0], hit[3], hit[4], hit[1],
                              hit[2]))
                else:
                    print("    %-12s %-6s none up to %d" % (name, hname,
                                                            SIZES[-1]))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
