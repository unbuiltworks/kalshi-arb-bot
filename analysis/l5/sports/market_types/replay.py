"""THEORETICAL replay + microstructure decomposition for matched spread /
total / team-total / prop markets, on two-venue frames recorded by the
read-only market sampler (scratch `mkt_sampler.py`: one US market and its
STRICTLY resolved international token, which already is the US long side,
so no alignment/flip is inferred here).

Same harness and policy as the 29 Nov throughput study (production quoting
function, international fair band, 2c edge vs the conservative fair,
pauses, 3 s latency, modelled maker fills at touch / through, maker fee 0,
rewards NOT modelled). Compared with CFB moneylines in play (the only book
type that has filled live) from the 28 Nov tape. Nothing here is realized.

usage (repo root):
  python3 analysis/l5/sports/market_types/replay.py <rec_dir> [meta_cache.json]
"""
import glob, json, sys
from collections import defaultdict
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
import common as C                                    # noqa: E402
from src import pmus_directional_backtest as B        # noqa: E402

#: PMUS_RN1_MKT_MAX_INTL_SPREAD default: a wider international book is not
#: a fair (src/pmus_market_hooks.py); the replay drops those quotes too.
MAX_INTL = 0.03

LOC = ["loc_cross", "loc_inside", "loc_at", "loc_behind_le1c",
       "loc_behind_le2c", "loc_behind_le3c", "loc_behind_gt3c"]


def load_mkts(rec_dir):
    fr, kind = defaultdict(list), {}
    for p in sorted(glob.glob(rec_dir + "/mkts_*.jsonl")):
        for line in open(p):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if "games" in r:
                for g in r["games"]:
                    kind[g["us"]] = (g["kind"], g["period"], g.get("start"))
                continue
            if r.get("ub") is None or r.get("ua") is None or "slug" not in r:
                continue
            fr[r["slug"]].append({
                "t": float(r.get("tu") or r.get("ti")),
                "yes_bid": D(str(r["ub"])), "yes_ask": D(str(r["ua"])),
                "bid_q": r.get("ubq"), "ask_q": r.get("uaq"),
                "state": r.get("us"),
                "ib": None if r.get("ib") is None else D(str(r["ib"])),
                "ia": None if r.get("ia") is None else D(str(r["ia"])),
                "ti": r.get("ti")})
    for s in fr:
        fr[s].sort(key=lambda f: f["t"])
    return dict(fr), kind


def group(slug, kind):
    k = kind.get(slug)
    sp = slug.split("-")[1]
    if k is None:
        return sp + " moneyline"
    live = "in-play" if k[2] and k[2] < 0 else ""
    return "%s %s%s" % (sp, k[0], "" if k[1] == "fg" else " " + k[1])


def book_stats(fr, kind, phase_of):
    """Recorded spreads / top sizes (both venues) and the lead-lag count."""
    agg = defaultdict(lambda: defaultdict(float))
    for slug, frames in fr.items():
        g = group(slug, kind)
        for f in frames:
            key = g + phase_of(slug, f["t"])
            a = agg[key]
            a["n"] += 1
            a["us_spread"] += float(f["yes_ask"] - f["yes_bid"])
            a["us_bq"] += float(f.get("bid_q") or 0)
            a["us_aq"] += float(f.get("ask_q") or 0)
            if f["ib"] is not None and f["ia"] is not None:
                a["n_i"] += 1
                a["i_spread"] += float(f["ia"] - f["ib"])
                a["i_tight"] += float(f["ia"] - f["ib"]) <= MAX_INTL + 1e-9
                a["absdiff"] += abs(float(f["yes_bid"] + f["yes_ask"]) / 2 -
                                    float(f["ib"] + f["ia"]) / 2)
        for ph in {phase_of(slug, f["t"]) for f in frames}:
            agg[g + ph]["mkts"] += 1
    return agg


def lead_lag(fr, kind, phase_of, move=0.01, look=30.0):
    """Of US mid moves >= 1c (between consecutive frames), the share where
    the international mid had ALREADY moved the same way by >= 0.5c within
    the previous `look` seconds (international leads), and the share where
    the US moved first (international follows within `look` s)."""
    out = defaultdict(lambda: [0, 0, 0])
    for slug, frames in fr.items():
        g = group(slug, kind)
        fs = [f for f in frames if f["ib"] is not None and f["ia"] is not None]
        um = [float(f["yes_bid"] + f["yes_ask"]) / 2 for f in fs]
        im = [float(f["ib"] + f["ia"]) / 2 for f in fs]
        for i in range(1, len(fs)):
            d = um[i] - um[i - 1]
            if abs(d) < move:
                continue
            key = g + phase_of(slug, fs[i]["t"])
            out[key][0] += 1
            j = i - 1
            while j > 0 and fs[i]["t"] - fs[j]["t"] < look:
                j -= 1
            pre = im[i - 1] - im[j]
            k = i
            while k < len(fs) - 1 and fs[k]["t"] - fs[i]["t"] < look:
                k += 1
            post = im[k] - im[i - 1]
            if pre * d > 0 and abs(pre) >= 0.005:
                out[key][1] += 1
            elif post * d > 0 and abs(post) >= 0.005:
                out[key][2] += 1
    return out


def decompose(name, data, kind, phase_of=None):
    r = C.run(data, C.LIVE_POL, dict(C.LIVE_SIM, decompose=True,
                                     max_markets=None), "touch")
    agg = defaultdict(lambda: defaultdict(float))
    ords = defaultdict(list)
    for slug, m in r["markets_obj"].items():
        g = group(slug, kind)
        for k, v in m.dec_t.items():
            agg[g][k] += v
        for o in m.order_log:
            if o["role"] == "complete":
                continue
            end = o.get("dies_t") or data[0][slug][-1]["t"]
            ords[g].append((max(0.0, end - o["active_t"]),
                            bool(o.get("filled"))))
    print("\n### %s -- where conservative fair - 2c sits vs the US touch "
          "(share of side-seconds with a settled fair; unlimited slots)" % name)
    print("| book | market-h | fair settled | side passing 2c (of valid mkt time) | crosses ask | inside | at touch | <=1c behind | 1-2c | 2-3c | >3c | opening orders | filled | median rest s |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for g in sorted(agg):
        a = agg[g]
        tot = sum(a.get(k, 0) for k in LOC) or 1
        val = a.get("fair_settled", 0) or 1
        o = ords.get(g, [])
        rest = sorted(x[0] for x in o)
        print("| %s | %.2f | %.0f%% | %.2f%% | %s | %d | %d | %s |" % (
            g, a.get("open", 0) / 3600,
            a.get("fair_settled", 0) / max(a.get("open", 0), 1e-9) * 100,
            a.get("mkt_pass", 0) / val * 100,
            " | ".join("%.1f%%" % (a.get(k, 0) / tot * 100) for k in LOC),
            len(o), sum(1 for x in o if x[1]),
            "%.0f" % rest[len(rest) // 2] if rest else "-"))
    return r


def pnl_table(name, data, kind, marks=None):
    """Settled markets: P&L at the venue's settlement (harness figure).
    Markets not yet settled: the harness needs an outcome to run, so they
    are run with a placeholder and their P&L is RE-COMPUTED here as
    matched P&L + residual MARKED at the last recorded international mid
    (labelled MARKED; it is not a settlement)."""
    marks = marks or {}
    print("\n### %s -- trading-first replay (live policy, pauses on; THEORETICAL)" % name)
    print("| fill model | slots | markets | traded | orders | fills | spend $ | P&L $ settled markets (n) | P&L $ unsettled, MARKED at last intl mid (n) | peak unpaired $ |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    keep = {}
    for fill in ("touch", "through"):
        for slots in (2, None):
            r = C.run(data, C.LIVE_POL, dict(C.LIVE_SIM, max_markets=slots),
                      fill)
            rows = r["rows"]
            ps, ns, pm, nm = 0.0, 0, 0.0, 0
            by = defaultdict(lambda: [0, 0, 0.0, 0, 0.0, 0])
            for x in rows:
                b = by[group(x["slug"], kind)]
                b[0] += 1
                b[1] += int(x["fills"])
                if x["slug"] in marks:
                    v = float(x["matched_pnl"])
                    if x["residual_side"]:
                        mk_ = marks[x["slug"]]
                        px = mk_ if x["residual_side"] == "YES" else 1 - mk_
                        v += float(x["residual_qty"]) * px - \
                            float(x["residual_cost"])
                    if int(x["fills"]):
                        pm += v; nm += 1; b[4] += v; b[5] += 1
                elif x["trading_pnl"] is not None and int(x["fills"]):
                    ps += float(x["trading_pnl"]); ns += 1
                    b[2] += float(x["trading_pnl"]); b[3] += 1
            print("| %s | %s | %d | %d | %d | %s | %.2f | %+.2f (%d) | %+.2f (%d) | %.2f |" % (
                fill, slots or "all", len(rows), r["markets_traded"],
                sum(int(x["decisions"].get("placed", 0)) for x in rows),
                r["fills"], float(r["spend_usd"]), ps, ns, pm, nm,
                float(r["capital"]["peak_unpaired_usd"])))
            keep[(fill, slots)] = by
    for fill in ("touch", "through"):
        print("\nby book (%s, unlimited slots): markets, fills, settled P&L $ (n), MARKED P&L $ (n)" % fill)
        for g in sorted(keep[(fill, None)]):
            b = keep[(fill, None)][g]
            print("  %-22s %3d mkts  %3d fills  %+.2f (%d)  %+.2f (%d)" % (
                g, b[0], b[1], b[2], b[3], b[4], b[5]))


def main():
    rec = sys.argv[1]
    cache = sys.argv[2] if len(sys.argv) > 2 else rec + "/market_meta.json"
    fr, kind = load_mkts(rec)
    fr = {s: f for s, f in fr.items() if len(f) >= 30}
    meta = B.fetch_meta(sorted(fr), cache)
    marks = {}
    for s in fr:
        meta.setdefault(s, {})["flip"] = False   # token IS the US long side
        if meta[s].get("outcome_yes") is None:
            last = [f for f in fr[s] if f["ib"] is not None
                    and f["ia"] is not None]
            marks[s] = float(last[-1]["ib"] + last[-1]["ia"]) / 2 if last \
                else float(fr[s][-1]["yes_bid"] + fr[s][-1]["yes_ask"]) / 2
            meta[s]["outcome_yes"] = 0           # placeholder, see pnl_table
    span = (min(f[0]["t"] for f in fr.values()),
            max(f[-1]["t"] for f in fr.values())) if fr else (0, 0)
    print("recorded: %d markets, %d frames, %.2f h wall clock, settled so far: %d" % (
        len(fr), sum(len(f) for f in fr.values()),
        (span[1] - span[0]) / 3600,
        len(fr) - len(marks)))

    def phase_of(slug, t):
        st = (kind.get(slug) or (None, None, None))[2]
        return "" if st is None else " [in-play]" if t >= st else " [pre-game]"
    bs = book_stats(fr, kind, phase_of)
    ll = lead_lag(fr, kind, phase_of)
    print("\n### recorded books (RECORDED, both venues)")
    print("| book | markets | frames | US spread c | US top bid qty | US top ask qty | intl spread c | intl book <= 3c wide | mean abs(US mid - intl mid) c | US mid moves >=1c | intl moved first (<=30s) | intl followed |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for g in sorted(bs):
        a = bs[g]
        n, ni = a["n"] or 1, a["n_i"] or 1
        l = ll.get(g, [0, 0, 0])
        print("| %s | %d | %d | %.1f | %.0f | %.0f | %.1f | %.0f%% | %.2f | %d | %s | %s |" % (
            g, a["mkts"], a["n"], a["us_spread"] / n * 100, a["us_bq"] / n,
            a["us_aq"] / n, a["i_spread"] / ni * 100,
            a["i_tight"] / n * 100, a["absdiff"] / ni * 100,
            l[0], "%.0f%%" % (l[1] / l[0] * 100) if l[0] else "-",
            "%.0f%%" % (l[2] / l[0] * 100) if l[0] else "-"))
    # production rule: an international book wider than MAX_INTL gives no
    # fair (the quote is dropped, so nothing is bid against it)
    fr = {s: [dict(f, ib=None, ia=None) if f["ib"] is not None and
              f["ia"] is not None and float(f["ia"] - f["ib"]) > MAX_INTL
              + 1e-9 else f for f in fs] for s, fs in fr.items()}
    data = (fr, meta)
    decompose("matched line / prop markets (this recording)", data, kind)
    pnl_table("matched line / prop markets (this recording)", data, kind,
              marks)
    # ---- comparison: CFB moneylines in play, 28 Nov tape
    try:
        ml = C.load("OOS_28nov")
        cfb = ({s: f for s, f in ml[0].items() if C.sport(s) == "cfb"}, ml[1])
        if cfb[0]:
            decompose("CFB moneylines, 28 Nov tape (comparison)", cfb, {})
            pnl_table("CFB moneylines, 28 Nov tape (comparison)", cfb, {})
    except Exception as exc:                              # noqa: BLE001
        print("\ncomparison tape unavailable: %s" % type(exc).__name__)


if __name__ == "__main__":
    main()
