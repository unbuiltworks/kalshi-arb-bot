"""Why do modelled orders on spread / total markets not fill? Per sport x
type on recorded frames (production rules: gap guard, one market per game
and type, 3c international width rule, pauses, 3 s latency), next to CFB
moneylines in play on the SAME harness (28 Nov tape). THEORETICAL.

Sections: (A) international book width; (B) where the time goes; (C) fair
disagreement and its persistence; (D) modelled opening orders: distance
from the US touch, queue ahead, how close the US book came, lifetime.
usage (repo root): diagnose.py <rec_dir> [--until <epoch>]"""
import bisect, json, math, sys
from collections import defaultdict
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
sys.path.insert(0, 'analysis/l5/sports/market_types')
import common as C                                    # noqa: E402
import replay as R                                    # noqa: E402
from src import pmus_directional_backtest as B        # noqa: E402


def q(xs, f):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(f * len(xs)))] if xs else float("nan")


def dt_w(frames):
    """(frame, seconds it stands for) with gaps capped at 5 s."""
    for i in range(len(frames) - 1):
        yield frames[i], min(frames[i + 1]["t"] - frames[i]["t"], 5.0)


def section_ab(fr, fam):
    out = defaultdict(lambda: defaultdict(float))
    widths = defaultdict(list)
    gaps = defaultdict(list)
    ar = defaultdict(lambda: [0.0, 0.0])
    for slug, frames in fr.items():
        g = fam(slug)
        a = out[g]
        prev = None
        for f, w in dt_w(frames):
            a["t"] += w
            if f["ib"] is None or f["ia"] is None or f["ia"] <= f["ib"]:
                a["no_intl"] += w
                prev = None
                continue
            wd = float(f["ia"] - f["ib"])
            widths[g].append(wd)
            a["le3"] += w * (wd <= 0.03 + 1e-9)
            a["le5"] += w * (wd <= 0.05 + 1e-9)
            gp = float(f["ib"] + f["ia"]) / 2 - \
                float(f["yes_bid"] + f["yes_ask"]) / 2
            if wd <= 0.03 + 1e-9:
                gaps[g].append(gp)
                if prev is not None and f["t"] - prev[0] <= 6:
                    ar[g][0] += prev[1] * gp
                    ar[g][1] += prev[1] * prev[1]
                prev = (f["t"], gp)
            else:
                prev = None
    return out, widths, gaps, ar


def run_dec(fr, meta, width=True):
    frw = R.width_rule(fr) if width else fr
    r = C.run((frw, meta), C.LIVE_POL,
              dict(C.LIVE_SIM, max_markets=None, max_gap_s=R.GAP_S,
                   decompose=True), "touch")
    return r, frw


def section_d(r, fr, fam):
    out = defaultdict(lambda: defaultdict(list))
    dec = defaultdict(lambda: defaultdict(float))
    cnt = defaultdict(lambda: defaultdict(int))
    for x in r["rows"]:
        for k, v in x["decisions"].items():
            cnt[fam(x["slug"])][k] += v
    for slug, m in r["markets_obj"].items():
        g = fam(slug)
        for k, v in m.dec_t.items():
            dec[g][k] += v
        frames = fr[slug]
        ts = [f["t"] for f in frames]
        tick = float(m.tick)
        for o in m.order_log:
            if o["role"] == "complete":
                continue
            a = out[g]
            px = float(o["px"])
            side = o["side"]
            i0 = max(0, bisect.bisect_right(ts, o["placed_t"]) - 1)
            f0 = frames[i0]
            touch = float(f0["yes_bid"]) if side == "YES" \
                else 1 - float(f0["yes_ask"])
            ask0 = float(f0["yes_ask"]) if side == "YES" \
                else 1 - float(f0["yes_bid"])
            a["behind_ticks"].append(round((touch - px) / tick))
            a["to_ask_c"].append((ask0 - px) * 100)
            lv = f0.get("bl") if side == "YES" else f0.get("al")
            want = px if side == "YES" else 1 - px
            qa = None
            for p_, q_ in lv or []:
                if abs(float(p_) - want) < 1e-9:
                    qa = float(q_)
            if qa is None and abs(touch - px) < 1e-9:
                qa = f0.get("bid_q") if side == "YES" else f0.get("ask_q")
            if qa is not None:
                a["queue"].append(float(qa))
            end = o.get("dies_t") or ts[-1]
            life = max(0.0, end - o["active_t"])
            a["life"].append(life)
            a["filled"].append(1.0 if o.get("filled") else 0.0)
            # how close the US book came to our price while we rested
            i1 = bisect.bisect_left(ts, o["active_t"])
            i2 = bisect.bisect_right(ts, end)
            best = None
            for f in frames[i1:i2]:
                ak = float(f["yes_ask"]) if side == "YES" \
                    else 1 - float(f["yes_bid"])
                d = (ak - px) * 100
                best = d if best is None else min(best, d)
            if best is not None:
                a["closest_c"].append(best)
    return out, dec, cnt


def main():
    rec = sys.argv[1]
    until = float(sys.argv[sys.argv.index("--until") + 1]) \
        if "--until" in sys.argv else None
    raw, kind = R.load(rec)
    if until:
        raw = {s: [f for f in fs if f["t"] <= until] for s, fs in raw.items()}
    raw = {s: f for s, f in raw.items() if len(f) >= 30}
    meta = B.fetch_meta(sorted(raw), rec + "/market_meta.json")
    for s in raw:
        meta.setdefault(s, {})["flip"] = False
        if meta[s].get("outcome_yes") is None:
            meta[s] = dict(meta[s], outcome_yes=0)
    typed = R.one_per_event(raw, kind, by_type=True)
    fam = lambda s: "%s %s" % R.fam(s, kind)          # noqa: E731
    sets = [("lines", typed, meta, fam)]
    try:
        ml = C.load("OOS_28nov")
        cfb = {s: f for s, f in ml[0].items() if C.sport(s) == "cfb"}
        mm = dict(ml[1])
        # the moneyline tape stores the FIRST outcome's international book
        for s, fs in cfb.items():
            if mm.get(s, {}).get("flip"):
                cfb[s] = [dict(f, ib=None if f["ia"] is None else 1 - f["ia"],
                               ia=None if f["ib"] is None else 1 - f["ib"])
                          for f in fs]
                mm[s] = dict(mm[s], flip=False)
        cfb = {s: f for s, f in cfb.items()
               if mm.get(s, {}).get("flip") is False
               and mm[s].get("outcome_yes") is not None}
        sets.append(("ml", cfb, mm, lambda s: "cfb MONEYLINE (28 Nov)"))
    except Exception as exc:                              # noqa: BLE001
        print("moneyline comparison unavailable:", type(exc).__name__)
    A, W, G, AR, Dd, DEC, CNT = {}, {}, {}, {}, {}, {}, {}
    for name, fr, mt, fm in sets:
        a, w, g, ar = section_ab(fr, fm)
        r, frw = run_dec(fr, mt, width=True)
        d, dec, cnt = section_d(r, frw, fm)
        for dst, src in ((A, a), (W, w), (G, g), (AR, ar), (Dd, d),
                         (DEC, dec), (CNT, cnt)):
            dst.update(src)
    fams = sorted(A)
    pc = lambda x, y: "%.0f%%" % (x / y * 100) if y else "-"   # noqa: E731
    print("### A. International book width (share of recorded time; width percentiles in cents)")
    print("| book | market-h | no two-sided intl book | intl <= 3c | intl <= 5c | width p25 | p50 | p75 | p90 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for g in fams:
        a, w = A[g], W.get(g) or [float("nan")]
        print("| %s | %.1f | %s | %s | %s | %.1f | %.1f | %.1f | %.1f |" % (
            g, a["t"] / 3600, pc(a["no_intl"], a["t"]), pc(a["le3"], a["t"]),
            pc(a["le5"], a["t"]), q(w, .25) * 100, q(w, .5) * 100,
            q(w, .75) * 100, q(w, .9) * 100))
    print("\n### B. Where the time goes (harness, production rules; share of open market time unless noted)")
    print("| book | fair present (width ok) | fair settled | paused (of settled) | a side passes the 2c gate (of settled) | side-h passing | of which paused | side-h a bid is wanted | side-h a bid rests |")
    print("|---|---|---|---|---|---|---|---|---|")
    for g in fams:
        d = DEC.get(g) or {}
        op = d.get("open", 0) or 1
        st = d.get("fair_settled", 0) or 1
        sp = d.get("side_pass", 0)
        print("| %s | %s | %s | %s | %s | %.2f | %s | %.2f | %.2f |" % (
            g, pc(d.get("fair_any", 0), op), pc(d.get("fair_settled", 0), op),
            pc(d.get("paused", 0), st), pc(d.get("mkt_pass", 0), st),
            sp / 3600, pc(d.get("side_pass_paused", 0), sp or 1),
            d.get("side_bid_wanted", 0) / 3600,
            d.get("side_resting", 0) / 3600))
    print("\ndecision counts per frame-side (why no bid): paused / no fair / negative EV at 2c / guard / weakening / placed")
    for g in fams:
        c = CNT.get(g) or {}
        print("  %-24s %6d / %6d / %6d / %6d / %6d / %5d" % (
            g, c.get("paused", 0), c.get("tf_no_fair", 0),
            c.get("tf_negative_ev", 0), c.get("guard", 0),
            c.get("tf_weakening", 0), c.get("placed", 0)))
    print("\n### C. Fair disagreement while the international book is <= 3c wide (intl mid - US mid, cents)")
    print("| book | samples | mean signed | mean abs | p90 abs | share abs >= 2c | persistence (lag-1, ~4 s) | half-life s |")
    print("|---|---|---|---|---|---|---|---|")
    for g in fams:
        x = G.get(g)
        if not x:
            continue
        ab = [abs(v) for v in x]
        phi = AR[g][0] / AR[g][1] if AR[g][1] else float("nan")
        hl = math.log(0.5) / math.log(phi) * 4 if 0 < phi < 1 else float("nan")
        print("| %s | %d | %+.2f | %.2f | %.2f | %s | %.3f | %.0f |" % (
            g, len(x), sum(x) / len(x) * 100, sum(ab) / len(ab) * 100,
            q(ab, .9) * 100, pc(sum(1 for v in ab if v >= 0.02), len(ab)),
            phi, hl))
    print("\n### D. Modelled opening orders (touch model)")
    print("| book | orders | filled | at touch | 1 tick behind | 2+ ticks behind | cents to the ask at placement (median) | queue ahead at our price (median) | closest the ask came, c (p10 / median) | ask within 1c at some point | lifetime s (median / p90) |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for g in fams:
        a = Dd.get(g)
        if not a or not a["life"]:
            print("| %s | 0 | - | - | - | - | - | - | - | - | - |" % g)
            continue
        n = len(a["life"])
        bt = a["behind_ticks"]
        cl = a["closest_c"]
        print("| %s | %d | %d | %s | %s | %s | %.1f | %s | %.1f / %.1f | %s | %.0f / %.0f |" % (
            g, n, int(sum(a["filled"])), pc(sum(1 for v in bt if v <= 0), n),
            pc(sum(1 for v in bt if v == 1), n),
            pc(sum(1 for v in bt if v >= 2), n), q(a["to_ask_c"], .5),
            "%.0f" % q(a["queue"], .5) if a["queue"] else "-",
            q(cl, .1), q(cl, .5),
            pc(sum(1 for v in cl if v <= 1.0 + 1e-9), len(cl) or 1),
            q(a["life"], .5), q(a["life"], .9)))


if __name__ == "__main__":
    main()
