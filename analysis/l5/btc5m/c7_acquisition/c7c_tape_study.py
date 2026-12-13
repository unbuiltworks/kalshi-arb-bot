"""C7c offline tape study (MODELED; offline only, no network, no account data). Never a live path.

Compares, on recorded public top-of-book quotes (2 s rows {slug, t, bid, ask, y}; y = 1 if UP settled), the
COMPLETION rule of the first pair for a 0.50/side two-sided seed:

  D_proxy        seed both sides `SEED_TICKS` below their touch at t >= 10 s (arm D's live opening was ~5 ticks
                 deep); after the first fill the complement keeps resting at its seed price (D's adaptive
                 completion held it there in Campaign 6).
  DEF_touch      as D_proxy, but while bid(complement) + first price + maker fee (0) <= 0.96 the complement is
                 pegged to its own touch (re-evaluated every row); otherwise it rests at the seed price.
  MKT_dual_cap   OFFLINE-ONLY: capped marketable-limit dual seed: buy both legs at the ask at the first row with
                 ask_up + ask_down + taker fees <= CAP (PMUS API taker fee 0.0695*p*(1-p) per share, rebate not
                 counted); no trade otherwise.
  SEL_taker      OFFLINE-ONLY: maker-first (D_proxy) seed; after the first fill, TAKE the complement at the ask
                 (plus 1 tick slippage under PESSIMISTIC) when first price + ask + taker fee <= 0.96; otherwise
                 keep resting at the seed price. Top-of-book only (no depth in these rows): assumes the visible
                 ask covers 0.5 shares (Campaign 6 logs: 840-1,050 shares at the ask) -- an optimistic
                 simplification; a partial fill is not modeled.
  DEF+SEL        both.

Fill models: CENTRAL -- a resting buy fills when a later row trades THROUGH it (opposite touch at/through our
price); PESSIMISTIC -- two ticks through. No oracle fills, no queue position (trade-through only).
Score: settled net per window in dollars at 0.5 shares/leg, maker fee 0, rewards 0, rebates 0.
Split: windows sorted by slug; EVEN index = train, ODD = test.

  python analysis/l5/btc5m/c7_acquisition/c7c_tape_study.py ROWS.json
"""
import collections
import json
import sys

SEED_TICKS = 5
TARGET = 0.96
CAP = 1.00
THETA = 0.0695
QTY = 0.5
T_SEED, T_END = 10.0, 270.0


def tfee(p):
    return THETA * p * (1 - p)


def run(qs, arm, fm):
    th = 0.0 if fm == "CENTRAL" else 0.01
    slip = 0.0 if fm == "CENTRAL" else 0.01
    qs = [q for q in qs if q["t"] >= T_SEED]
    if len(qs) < 20:
        return None
    y = qs[0]["y"]
    q0 = qs[0]
    if arm == "MKT_dual_cap":
        for q in qs:
            if q["t"] > T_END:
                break
            au, ad = q["ask"] + slip, 1 - q["bid"] + slip
            if au + ad + tfee(au) + tfee(ad) <= CAP:
                return ("pair", QTY * (1 - au - ad - tfee(au) - tfee(ad)))
        return ("none", 0.0)
    pu, pd = round(q0["bid"] - SEED_TICKS * 0.01, 2), round(1 - q0["ask"] - SEED_TICKS * 0.01, 2)
    first = None
    for i, q in enumerate(qs[1:], 1):
        if q["t"] > T_END:
            break
        if q["ask"] <= pu - th:
            first = ("U", pu, i)
            break
        if q["bid"] >= 1 - pd + th:
            first = ("D", pd, i)
            break
    if first is None:
        return ("none", 0.0)
    side, pa, i = first
    seed_c = pd if side == "U" else pu
    peg = None
    for q in qs[i + 1:]:
        if q["t"] > T_END:
            break
        cbid = q["bid"] if side == "D" else 1 - q["ask"]      # complement side's bid
        cask = q["ask"] if side == "D" else 1 - q["bid"]      # complement side's ask
        # resting order (from the previous row) fills on trade-through of this row
        rest = peg if peg is not None else seed_c
        if (cask <= rest - th):
            return ("pair", QTY * (1 - pa - rest))
        if arm in ("SEL_taker", "DEF+SEL"):
            px = cask + slip
            if pa + px + tfee(px) <= TARGET:
                return ("pair_taker", QTY * (1 - pa - px - tfee(px)))
        if arm in ("DEF_touch", "DEF+SEL"):
            peg = round(cbid, 2) if cbid + pa <= TARGET else None
    pay = (y if side == "U" else 1 - y) - pa
    return ("one", QTY * pay)


def main(path):
    rows = json.load(open(path))
    W = collections.defaultdict(list)
    for r in rows:
        if 0 < r["bid"] < r["ask"] < 1:
            W[r["slug"]].append(r)
    names = sorted(W)
    split = {"TRAIN_even": set(names[0::2]), "TEST_odd": set(names[1::2])}
    arms = ["D_proxy", "DEF_touch", "MKT_dual_cap", "SEL_taker", "DEF+SEL"]
    res = {}
    for fm in ("CENTRAL", "PESSIMISTIC"):
        for a in arms:
            for w in names:
                r = run(sorted(W[w], key=lambda x: x["t"]), a, fm)
                if r:
                    res[(fm, a, w)] = r
    print("MODELED (offline replay of public 2 s quotes; not realized). %d windows; 0.5 shares/leg; $ per window." % len(names))
    for sp, ws in split.items():
        for fm in ("CENTRAL", "PESSIMISTIC"):
            print("\n### %s / %s" % (sp, fm))
            print("| arm | n | net $ | vs D_proxy $ | paired (maker) | paired (taker) | one-sided | none | completion rate | one-sided net $ |")
            print("|---|---|---|---|---|---|---|---|---|---|")
            base = sum(res[(fm, "D_proxy", w)][1] for w in ws if (fm, "D_proxy", w) in res)
            for a in arms:
                rr = [res[(fm, a, w)] for w in ws if (fm, a, w) in res]
                c = collections.Counter(x[0] for x in rr)
                net = sum(x[1] for x in rr)
                traded = len(rr) - c["none"]
                comp = (c["pair"] + c["pair_taker"]) / traded if traded else 0
                print("| %s | %d | %+.3f | %+.3f | %d | %d | %d | %d | %.3f | %+.3f |" % (
                    a, len(rr), net, net - base, c["pair"], c["pair_taker"], c["one"], c["none"], comp,
                    sum(x[1] for x in rr if x[0] == "one")))


if __name__ == "__main__":
    main(sys.argv[1])
