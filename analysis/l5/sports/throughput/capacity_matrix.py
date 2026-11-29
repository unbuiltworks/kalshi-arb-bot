"""CAPITAL AND THROUGHPUT CAPACITY MATRIX: 4 / 8 / 16 / 32 concurrent
markets x working capital $25 / $50 / $100 / $200 / $300.

EVALUATION SCENARIOS ONLY. Nothing here changes or authorizes a limit.
OFFLINE / THEORETICAL / PRE-REWARD: recorded two-venue books replayed
through the production quoting function with the scale allocator
(src/pmus_sports_scale: score, armed tier, resting-exposure budget), three
fill models (touch, through, queue); settlement from the public market
record. Rerun as tapes accumulate:

    python3 analysis/l5/sports/throughput/capacity_matrix.py run   # sims
    python3 analysis/l5/sports/throughput/capacity_matrix.py       # tables

Each cell is replayed twice per slate and fill model:
  NEED   every loss allowance OFF, committed capital (filled cost + resting
         bids) capped at the working capital K. Gives what the cell would
         do and what it would need: the peak of (realized loss + unpaired
         worthless + every resting bid) is the campaign loss allowance that
         never blocks an opening; the lowest cumulative realized result is
         the lifetime allowance; peak unpaired; peak committed.
  NOW    today's limits: campaign loss stop $6.50 counting resting bids,
         $10 aggregate unpaired, $60 campaign spend (min(K, 60)), $12 a
         market, 2-contract clip, 2c edge. Gives what the cell does today
         and which limit binds.

ASSUMPTIONS (explicit; change them in ASSUME and rerun)
  * Slates: "CFB Saturday" = the two recorded Saturdays (21 Nov 3.8 h, 65
    games; 28 Nov 5.7 RECORDED hours of a 9.46 h span, 84 games; bids are
    cancelled at the 14:13-17:58Z recording hole). "Sunday proxy" = the same recordings
    WITHOUT college football (28 Nov: 40 CBB; 21 Nov: 8 NHL + 4 NBA). No
    Sunday NBA/NHL/NFL/CBB tape existed when this was written (29 Nov
    kick-offs are after it); replace the proxy when one does.
  * A "day" is one slate of SLATE_H hours (per-hour figures x SLATE_H).
  * Conservative profit = the LOWEST of the three fill models' settled
    P&L, with that model's SE over the markets it traded.
  * Requests: REQ below, measured on campaign 89 (FOUR_MARKET_RELEASE
    section 4) with the replay's order counts x ORDER_MULT. ORDER_MULT is
    1.0: per RECORDED hour the replay places 53 to 61 opening orders at 2
    slots and live placed 48 to 64.
  * Correlated event: every unpaired leg and every resting bid (filled)
    loses CORR_MOVE at once (a slate-wide move against the book); the
    worst case is all of them worthless.
  * LIVE CALIBRATION: campaigns 87 and 89 (2 slots, 3 h each) had 8 and 10
    fills, 17 of 18 in college football in play: 1.5 fills per slot-hour.
    The replay at 2 slots gives 1-2 fills in 9.46 h. Fill COUNTS here are
    therefore the replay's (a floor); `live_scaled` multiplies them by the
    fills-per-order ratio live / replay (LIVE_PER_ORDER / replay) and is
    labelled as an extrapolation, never as a measurement."""
import json
import math
import multiprocessing as mp
import os
import sys
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402

OUT = "analysis/l5/sports/throughput/capacity_matrix_result.json"
TXT = "analysis/l5/sports/throughput/CAPACITY_MATRIX_20261129.txt"
NS = (4, 8, 16, 32)
KS = (25, 50, 100, 200, 300)
ASSUME = {
    "SLATE_H": 9.5, "CORR_MOVE": 0.10, "ORDER_MULT": 1.0,
    "LIVE_PER_ORDER": 0.052,          # campaign 89: 10 fills / 192 orders
    "NOW": {"stop": 6.50, "lifetime_room": 7.24, "daily_stop": 10.0,
            "unpaired": 10.0, "spend": 60.0, "per_market": 12.0,
            "drawdown_room": 12.84, "tracked_ceiling": 6, "rps": 1.0},
    # signed requests (per hour unless said)
    "REQ": {"preview_per_order": 1.0, "post_per_order": 1.0,
            "exact_reads_per_order": 2.7, "exact_refresh_per_resting_h": 60,
            "list_reads_h": 900, "account_open_orders_h": 180,
            "positions_h": 163, "activities_h": 113,
            # after: batch entry (no preview), batched cancel, private
            # order stream (no list reads; one exact read per order event)
            "after_reads_per_order": 1.0, "after_reads_per_cancel": 1.0,
            "after_reads_per_fill": 1.0,
            "after_exact_refresh_per_resting_h": 60,
            "after_exact_refresh_per_resting_h_300s": 12,
            "pace_orders_h": 180},
}
SLATES = {
    "cfb_sat_28nov": ("OOS_28nov", None),
    "cfb_sat_21nov": ("IS_21nov", None),
    "sunday_proxy_28nov_cbb": ("OOS_28nov", ("cbb",)),
    "sunday_proxy_21nov_nba_nhl": ("IS_21nov", ("nba", "nhl")),
}
_DATA = {}


def _data(slate):
    if slate not in _DATA:
        name, sports = SLATES[slate]
        fr, meta = SCM.load(name)
        if sports:
            fr = {s: f for s, f in fr.items() if SCM.C.sport(s) in sports}
        _DATA[slate] = (fr, meta)
    return _DATA[slate]


def job(arg):
    slate, n, k, mode, fill, policy = arg
    d = _data(slate)
    if mode == "need":
        sc = {"slots": n, "stop": "0", "unpaired": "1e9", "alloc": True}
        cu = str(k)
    else:
        sc = {"slots": n, "stop": str(ASSUME["NOW"]["stop"]),
              "unpaired": str(ASSUME["NOW"]["unpaired"]), "alloc": True}
        cu = str(min(k, ASSUME["NOW"]["spend"]))
    pol = dict(SCM.LIVE_POL, **(policy or {}))
    r = SCM.run(d, pol, dict(SCM.UNL, campaign_usd=cu, scale=sc), fill)
    s = SCM.summary(r)
    cap = r["capital"]
    pn = [float(x["trading_pnl"]) for x in r["rows"]
          if x["trading_pnl"] is not None and int(x["fills"])]
    m_ = sum(pn) / len(pn) if pn else 0.0
    se = math.sqrt(sum((x - m_) ** 2 for x in pn) / (len(pn) - 1) *
                   len(pn)) if len(pn) > 1 else None
    dec = {}
    for x in r["rows"]:
        for a, b in x["decisions"].items():
            dec[a] = dec.get(a, 0) + b
    out = {
        "hours": SCM.hours(d), "fills": s["fills"],
        "contracts": sum(float(x["contracts"]) for x in r["rows"]),
        "orders": s["orders"],
        "cancels": sum(int(x.get("cancels", 0)) for x in r["rows"]),
        "place_steps": dec.get("place_steps", 0),
        "cancel_steps": dec.get("cancel_steps", 0),
        "pnl": s["pnl"], "pnl_se": se, "traded": s["traded"],
        "worst_market": s["worst"],
        "rest_orders_tw": cap["time_weighted_resting_opening_orders"],
        "rest_markets_tw": cap["time_weighted_markets_resting"],
        "rest_orders_peak": cap["peak_resting_opening_orders"],
        "committed_tw": cap["time_weighted_deployed_usd"],
        "committed_peak": float(cap["peak_committed_usd"]),
        "unpaired_peak": float(cap["peak_unpaired_usd"]),
        "loss_allowance_needed": float(cap["scale"]["peak_worst_usd"]),
        "lifetime_allowance_needed":
            -float(cap["scale"]["min_realized_usd"]),
        "contracts_at_risk_peak":
            float(cap["scale"]["peak_contracts_at_risk"]),
        "gate_refused": cap["scale"].get("gate_refused", 0),
        "alloc_denied": cap["scale"].get("alloc_denied", 0),
        "campaign_cap_refusals": dec.get("campaign_cap", 0),
        "swaps": cap["scale"].get("swaps", 0)}
    return arg, out


def run_all(policy_name="live", policy=None, slates=None, ks=KS):
    res = json.load(open(OUT)) if os.path.exists(OUT) else {}
    jobs = []
    for slate in (slates or SLATES):
        proxy = slate.startswith("sunday")
        for n in NS:
            for fill in SCM.FILLS:
                jobs.append((slate, n, max(ks), "need", fill, policy))
                jobs.append((slate, n, max(ks), "now", fill, policy))
    with mp.Pool(int(os.getenv("NPROC", "3"))) as pool:
        first = dict()
        for arg, out in pool.imap_unordered(job, jobs):
            first[arg[:5]] = out
            print(arg[:5], out["fills"], out["pnl"], flush=True)
        # a smaller K changes nothing unless the peak committed capital of
        # the larger-K run exceeds it: only those cells are replayed
        more = []
        for (slate, n, k, mode, fill), out in list(first.items()):
            for k2 in ks:
                if k2 == k:
                    continue
                lim = k2 if mode == "need" else min(k2, ASSUME["NOW"]["spend"])
                big = k if mode == "need" else min(k, ASSUME["NOW"]["spend"])
                if out["committed_peak"] <= lim or lim == big:
                    first[(slate, n, k2, mode, fill)] = dict(out, copy_of=k)
                elif not slate.startswith("sunday"):
                    more.append((slate, n, k2, mode, fill, policy))
                else:
                    more.append((slate, n, k2, mode, fill, policy))
        for arg, out in pool.imap_unordered(job, more):
            first[arg[:5]] = out
            print(arg[:5], out["fills"], out["pnl"], flush=True)
    for (slate, n, k, mode, fill), out in first.items():
        res.setdefault(policy_name, {}).setdefault(slate, {}).setdefault(
            str(n), {}).setdefault(str(k), {}).setdefault(mode, {})[
                fill] = out
    res["assume"] = ASSUME
    json.dump(res, open(OUT, "w"), indent=1, sort_keys=True)


# ------------------------------------------------------------- derivation
def requests(c, after=False, refresh300=False, paced=False):
    """Signed requests per hour for one replayed cell (model REQ)."""
    R = ASSUME["REQ"]
    h = c["hours"]
    mult = ASSUME["ORDER_MULT"]
    orders = c["orders"] * mult / h
    cancels = c["cancels"] * mult / h
    if paced:
        f = min(1.0, R["pace_orders_h"] / orders) if orders else 1.0
        orders, cancels = orders * f, cancels * f
    fills = c["fills"] / h
    resting = c["rest_orders_tw"]
    if not after:
        return (orders * (R["preview_per_order"] + R["post_per_order"] +
                          R["exact_reads_per_order"]) + cancels +
                resting * R["exact_refresh_per_resting_h"] +
                R["list_reads_h"] + R["account_open_orders_h"] +
                R["positions_h"] + R["activities_h"])
    bf = (c["place_steps"] / c["orders"]) if c["orders"] else 1.0
    cf = (c["cancel_steps"] / c["cancels"]) if c["cancels"] else 1.0
    ref = R["after_exact_refresh_per_resting_h_300s"] if refresh300 \
        else R["after_exact_refresh_per_resting_h"]
    return (orders * bf + cancels * cf +
            orders * R["after_reads_per_order"] +
            cancels * R["after_reads_per_cancel"] +
            fills * R["after_reads_per_fill"] + resting * ref +
            R["account_open_orders_h"] + R["positions_h"] +
            R["activities_h"])


def conservative(cell):
    """(fill model, pnl, se) with the lowest settled P&L."""
    f = min(SCM.FILLS, key=lambda x: cell[x]["pnl"])
    return f, cell[f]["pnl"], cell[f]["pnl_se"]


def binding(n, k, need, now):
    """The next constraint in the way of this cell, in the order they are
    met (NOW limits vs what NEED shows the cell requires)."""
    L = ASSUME["NOW"]
    f = max(SCM.FILLS, key=lambda x: need[x]["loss_allowance_needed"])
    nd = need[f]
    out = []
    if n > L["tracked_ceiling"]:
        out.append("tracked ceiling %d < %d slots" % (L["tracked_ceiling"],
                                                       n))
    if nd["loss_allowance_needed"] > L["stop"]:
        out.append("campaign loss stop $%.2f < $%.2f needed" % (
            L["stop"], nd["loss_allowance_needed"]))
    if nd["unpaired_peak"] > L["unpaired"]:
        out.append("aggregate unpaired $%.0f < $%.2f" % (
            L["unpaired"], nd["unpaired_peak"]))
    if nd["lifetime_allowance_needed"] > L["lifetime_room"]:
        out.append("lifetime room $%.2f < $%.2f" % (
            L["lifetime_room"], nd["lifetime_allowance_needed"]))
    if nd["committed_peak"] >= 0.98 * k:
        out.append("working capital $%d" % k)
    elif nd["committed_peak"] > L["spend"]:
        out.append("campaign spend $%.0f < $%.2f" % (
            L["spend"], nd["committed_peak"]))
    rq = requests(nd) / 3600.0
    if rq > L["rps"]:
        out.append("request budget (%.2f/s unbatched)" % rq)
    if not out:
        out.append("venue flow at >=2c edge (no limit binds)")
    return out


def tables():
    res = json.load(open(OUT))
    lines = []
    w = lines.append
    w("CAPACITY MATRIX -- OFFLINE / THEORETICAL / PRE-REWARD (see the "
      "module text for every assumption). Evaluation scenarios, not "
      "limit changes.")
    for pol in [p for p in res if p != "assume"]:
        for slate in res[pol]:
            R = res[pol][slate]
            w("")
            w("=== policy %s | slate %s ===" % (pol, slate))
            w("N  K$  | resting orders tw/peak (NEED) | fills/h contracts/h"
              " [touch through queue] (NEED) | capital use tw/K | "
              "conservative P&L $/h, $/slate-day (+/-SE) [model] | worst: "
              "all-lose $, correlated %dc move $ | allowance needed: "
              "campaign $, lifetime $ | NOW (today's limits): fills/h "
              "[t th q], P&L $/h conservative | req/s NEED: before, "
              "after WS+batch, +300 s refresh, paced | next binding" % (
                  int(ASSUME["CORR_MOVE"] * 100)))
            for n in NS:
                for k in KS:
                    c = R.get(str(n), {}).get(str(k))
                    if not c or "need" not in c:
                        continue
                    nd, nw = c["need"], c["now"]
                    h = nd["touch"]["hours"]
                    fh = [nd[f]["fills"] / h for f in SCM.FILLS]
                    ch = [nd[f]["contracts"] / h for f in SCM.FILLS]
                    cf, cp, cse = conservative(nd)
                    wf, wp, wse = conservative(nw)
                    q = nd["queue"]
                    allw = max(nd[f]["loss_allowance_needed"]
                               for f in SCM.FILLS)
                    life = max(nd[f]["lifetime_allowance_needed"]
                               for f in SCM.FILLS)
                    corr = max(nd[f]["contracts_at_risk_peak"]
                               for f in SCM.FILLS) * ASSUME["CORR_MOVE"]
                    zero = cse is not None and abs(cp) <= 2 * cse or \
                        cse is None
                    rq = [requests(q) / 3600, requests(q, True) / 3600,
                          requests(q, True, True) / 3600,
                          requests(q, True, True, True) / 3600]
                    w("%2d %3d | %.1f/%d | %s  %s | %.0f%% | %+.3f/h "
                      "%+.2f/day (+/-%s) [%s]%s | %.2f, %.2f | %.2f, %.2f "
                      "| %s, %+.3f/h | %.2f, %.2f, %.2f, %.2f | %s" % (
                          n, k, q["rest_orders_tw"], q["rest_orders_peak"],
                          "/".join("%.2f" % x for x in fh),
                          "/".join("%.2f" % x for x in ch),
                          100 * q["committed_tw"] / k,
                          cp / h, cp / h * ASSUME["SLATE_H"],
                          "n/a" if cse is None else "%.2f" % (
                              cse / h * ASSUME["SLATE_H"]), cf,
                          " ~0" if zero else "", allw, corr, allw, life,
                          "/".join("%.2f" % (nw[f]["fills"] / h)
                                   for f in SCM.FILLS), wp / h,
                          rq[0], rq[1], rq[2], rq[3],
                          "; ".join(binding(n, k, nd, nw))))
    open(TXT, "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


def compact():
    """Per slate and N (K = 100): the request tables and the live-scaled
    extrapolation, for SCALING_20261129.md."""
    res = json.load(open(OUT))
    A = ASSUME
    out = []
    w = out.append
    for pol in [p for p in res if p != "assume"]:
        for slate in res[pol]:
            w("")
            w("--- %s | %s (K = $100; NEED = allowances off, NOW = "
              "today's limits) ---" % (pol, slate))
            w("N | mode | orders/h replay -> live-scaled | fills/h replay "
              "[touch/through/queue] | fills/h live-scaled (orders x "
              "%.1f%%) | req/s before | after WS+batch | after + 300 s "
              "refresh | paced 3/min (before) | req per fill (queue) "
              "before -> after | req per market-hour before -> after" %
              (100 * A["LIVE_PER_ORDER"]))
            for n in NS:
                c = res[pol][slate].get(str(n), {}).get("100")
                if not c:
                    continue
                for mode in ("need", "now"):
                    q = c[mode]["queue"]
                    h = q["hours"]
                    oh = q["orders"] / h
                    lo = oh * A["ORDER_MULT"]
                    rb, ra = requests(q), requests(q, True)
                    r3 = requests(q, True, True)
                    rp = requests(q, False, False, True)
                    fq = q["fills"] / h
                    w("%2d | %s | %.0f -> %.0f | %s | %.1f | %.2f | %.2f "
                      "| %.2f | %.2f | %s -> %s | %.0f -> %.0f" % (
                          n, mode.upper(), oh, lo,
                          "/".join("%.2f" % (c[mode][f]["fills"] / h)
                                   for f in SCM.FILLS),
                          lo * A["LIVE_PER_ORDER"], rb / 3600, ra / 3600,
                          r3 / 3600, rp / 3600,
                          "n/a" if not fq else "%.0f" % (rb / fq),
                          "n/a" if not fq else "%.0f" % (ra / fq),
                          rb / n, ra / n))
    txt = "\n".join(out)
    open(TXT.replace(".txt", "_COMPACT.txt"), "w").write(txt + "\n")
    print(txt)


def budget_table(rates=(1.0, 2.0, 5.0, 10.0), headroom=0.8):
    """What a signed budget of R requests a second supports: per slate and
    R, the request cost of one opening order (from the 32-slot NEED cell),
    the opening orders an hour that fit inside headroom x R, the same in
    32-slot-equivalents, and the live-scaled fills an hour -- before and
    after the private stream and batching. Venue supply is the slate's
    own order count with every market quoting; R above that buys nothing
    on moneylines."""
    res = json.load(open(OUT))
    A, R = ASSUME, ASSUME["REQ"]
    out = []
    w = out.append
    for slate in res["live"]:
        c = res["live"][slate]["32"]["100"]["need"]["queue"]
        h = c["hours"]
        o = c["orders"] * A["ORDER_MULT"] / h
        if not o:
            continue
        rest = c["rest_orders_tw"]
        fb = R["list_reads_h"] + R["account_open_orders_h"] + \
            R["positions_h"] + R["activities_h"]
        fa = fb - R["list_reads_h"]
        per_b = (requests(c) - fb) / o          # incl. refresh of resting
        per_a = (requests(c, True) - fa) / o
        w("")
        w("--- %s: 32 slots place %.0f opening orders/h; signed cost per "
          "order %.1f as built, %.1f with stream + batching; fixed %d / "
          "%d req/h ---" % (slate, o, per_b, per_a, fb, fa))
        w("R req/s | orders/h that fit in %.0f%% of R: as built / stream+"
          "batch | as a multiple of this slate's 32-slot order flow | "
          "live-scaled fills/h (x %.1f%%)" % (100 * headroom,
                                             100 * A["LIVE_PER_ORDER"]))
        for r in rates:
            ob = max(0.0, (3600 * r * headroom - fb) / per_b)
            oa = max(0.0, (3600 * r * headroom - fa) / per_a)
            w("%4.0f | %5.0f / %5.0f | %.1fx / %.1fx | %.0f / %.0f" % (
                r, ob, oa, ob / o, oa / o, ob * A["LIVE_PER_ORDER"],
                oa * A["LIVE_PER_ORDER"]))
    txt = "\n".join(out)
    open(TXT.replace("CAPACITY_MATRIX", "REQUEST_BUDGET"), "w").write(
        txt + "\n")
    print(txt)


if __name__ == "__main__":
    if sys.argv[1:2] == ["budget"]:
        budget_table()
    elif sys.argv[1:2] == ["compact"]:
        compact()
    elif sys.argv[1:2] == ["run"]:
        run_all()
    elif sys.argv[1:2] == ["run-inside"]:
        run_all("inside_reopen", {"inside": True, "pair_reopen": 0.0},
                slates=("cfb_sat_28nov", "cfb_sat_21nov"), ks=(300,))
    else:
        tables()
