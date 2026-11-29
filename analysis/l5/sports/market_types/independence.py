"""Is the international book an INDEPENDENT price for a US line market?

Two measurements per family (sport x type x period), read-only data:

 A. RECORDED frames (mkt_sampler): 
    * lead-lag in BOTH directions, moves >= 1c between consecutive frames
      (<= 30 s apart; recording holes skipped): for a US move, did the
      international mid already move the same way (>= 0.5c) in the prior
      30 s ("intl first") or only afterwards ("intl after"); and the mirror
      for international moves ("US first" / "US after").
    * mirrored quotes: share of frames where, on the bid or on the ask,
      the top-of-book PRICE is identical AND its SIZE is the same on both
      venues (within 2%, size >= 50) -- size alone coincides too often on
      round lots (500, 1000) -- and share where both top prices are
      identical.
 B. SNAPSHOT of verified pairs (inventory inv2.json -> one book read per
    venue): the same mirrored-size share, for families not yet recorded.

Verdict:  FAIL  mirrored size in >= 20% of observations (one market maker
                is quoting both books: the "independent" price is the same
                quote), or the US venue moves first at least as often as
                the international one (>= 50 moves each way);
          PASS  mirrored size < 5%, >= 100 US moves, and international
                first at least twice as often as US first;
          INCONCLUSIVE otherwise. A snapshot decides only where fewer than
          200 frames are recorded, needs >= 20 pairs, and can only FAIL.
usage: independence.py <rec_dir> [inv2.json]   (repo root)"""
import json, sys, time, urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/market_types')
import replay as R                                    # noqa: E402

GAP = 30.0


def same(a, b):
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return False
    return a >= 50 and b >= 50 and abs(a - b) <= 0.02 * max(a, b)


def recorded(rec):
    fr, kind = R.load(rec)
    agg = defaultdict(lambda: defaultdict(float))
    for slug, frames in fr.items():
        k = kind.get(slug) or ("moneyline", "fg", None)
        g = (slug.split("-")[1], k[0], k[1])
        a = agg[g]
        fs = [f for f in frames if f["ib"] is not None and f["ia"] is not None]
        a["mkts"] += 1
        um = [float(f["yes_bid"] + f["yes_ask"]) / 2 for f in fs]
        im = [float(f["ib"] + f["ia"]) / 2 for f in fs]
        for f in fs:
            a["n"] += 1
            a["mirror"] += (
                same(f.get("bid_q"), f.get("ibq")) and f["yes_bid"] == f["ib"]
            ) or (same(f.get("ask_q"), f.get("iaq"))
                  and f["yes_ask"] == f["ia"])
            a["same_px"] += (f["yes_bid"] == f["ib"] and f["yes_ask"] == f["ia"])
        for name, x, y in (("us", um, im), ("in", im, um)):
            for i in range(1, len(fs)):
                if fs[i]["t"] - fs[i - 1]["t"] > GAP:
                    continue
                d = x[i] - x[i - 1]
                if abs(d) < 0.01:
                    continue
                a[name + "_moves"] += 1
                j = i - 1
                while j > 0 and fs[i]["t"] - fs[j]["t"] < 30 and \
                        fs[j]["t"] - fs[j - 1]["t"] <= GAP:
                    j -= 1
                k2 = i
                while k2 < len(fs) - 1 and fs[k2]["t"] - fs[i]["t"] < 30 \
                        and fs[k2 + 1]["t"] - fs[k2]["t"] <= GAP:
                    k2 += 1
                pre, post = y[i - 1] - y[j], y[k2] - y[i - 1]
                if pre * d > 0 and abs(pre) >= 0.005:
                    a[name + "_other_first"] += 1
                elif post * d > 0 and abs(post) >= 0.005:
                    a[name + "_other_after"] += 1
    return agg


def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(
                u, headers={"User-Agent": "research-client"}), timeout=15) as r:
            return json.load(r)
    except Exception:                                     # noqa: BLE001
        return None


def snapshot(inv_path, per=25):
    inv = json.load(open(inv_path))
    by = defaultdict(list)
    for o in inv:
        for r in o["rows"]:
            if r["why"] == "ok" and r.get("ub") and r.get("ua"):
                mid = (float(r["ub"]) + float(r["ua"])) / 2
                if 0.1 <= mid <= 0.9:
                    by[(o["ev"].split("-")[0], r["kind"], r["period"])].append(
                        (abs(mid - .5), r["slug"], r["tok"]))
    pairs = [(k, s, t) for k, v in by.items() for _d, s, t in sorted(v)[:per]]

    def one(x):
        k, s, t = x
        u = get("https://gateway.polymarket.us/v1/markets/%s/book" % s)
        i = get("https://clob.polymarket.com/book?token_id=" + t)
        try:
            d = u["marketData"]
            ub = max(((float(a["px"]["value"]), float(a["qty"])) for a in d.get("bids") or []))
            ua = min(((float(a["px"]["value"]), float(a["qty"])) for a in d.get("offers") or []))
            ib = max(((float(a["price"]), float(a["size"])) for a in i.get("bids", [])))
            ia = min(((float(a["price"]), float(a["size"])) for a in i.get("asks", [])))
            return k, ((same(ub[1], ib[1]) and ub[0] == ib[0]) or
                       (same(ua[1], ia[1]) and ua[0] == ia[0]),
                       ub[0] == ib[0] and ua[0] == ia[0])
        except Exception:                                 # noqa: BLE001
            return k, None
    out = defaultdict(lambda: [0, 0, 0])
    with ThreadPoolExecutor(6) as p:
        for k, v in p.map(one, pairs):
            if v is not None:
                out[k][0] += 1
                out[k][1] += v[0]
                out[k][2] += v[1]
    return out


def verdict(mirror_share, n, us_moves, in_first, in_moves, us_first):
    if n >= 10 and mirror_share >= 0.20:
        return "FAIL (mirrored quotes)"
    if us_moves >= 50 and in_moves >= 50 and us_first >= in_first:
        return "FAIL (US leads)"
    if n >= 200 and mirror_share < 0.05 and us_moves >= 100 and \
            in_first >= 2 * max(us_first, 0.0001):
        return "PASS"
    return "INCONCLUSIVE"


def main():
    rec = sys.argv[1]
    a = recorded(rec)
    snap = snapshot(sys.argv[2]) if len(sys.argv) > 2 else {}
    print("as of %s UTC" % time.strftime("%d %b %H:%M", time.gmtime()))
    print("| sport | type | period | recorded markets | frames | mirrored top size | identical top prices | US moves >=1c | intl first | intl after | intl moves >=1c | US first | US after | snapshot pairs | snapshot mirrored size | verdict |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    res = {}
    for g in sorted(set(a) | set(snap)):
        x = a.get(g) or defaultdict(float)
        s = snap.get(g) or [0, 0, 0]
        n = x["n"]
        um, im = x["us_moves"], x["in_moves"]
        inf = x["us_other_first"] / um if um else 0.0
        usf = x["in_other_first"] / im if im else 0.0
        nn = n + s[0]
        mirror = (x["mirror"] + s[1]) / nn if nn else 0.0
        # a snapshot alone can only FAIL a family, never pass it
        v = verdict(x["mirror"] / n if n else 0.0, n, um, inf, im, usf)
        if n < 200 and s[0] >= 20 and s[1] / s[0] >= 0.20:
            v = "FAIL (mirrored quotes, snapshot)"
        res[":".join(g)] = v
        pc = lambda p, q: "%.0f%%" % (p / q * 100) if q else "-"
        print("| %s | %s | %s | %d | %d | %s | %s | %d | %s | %s | %d | %s | %s | %d | %s | %s |" % (
            g + (x["mkts"], n, pc(x["mirror"], n), pc(x["same_px"], n), um,
                 pc(x["us_other_first"], um), pc(x["us_other_after"], um), im,
                 pc(x["in_other_first"], im), pc(x["in_other_after"], im),
                 s[0], pc(s[1], s[0]), v)))
    print("\nfamilies that FAIL (PMUS_RN1_MKT_REFUSE):",
          ",".join(sorted(k for k, v in res.items() if v.startswith("FAIL"))) or "none")
    json.dump(res, open(rec + "/independence.json", "w"), indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
