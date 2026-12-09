"""Edge-driven accumulation / exit replay on the real fills that carry an
external fair (2 Dec 2026). SIMULATED / MODELED; never realized.

    CF_S=<scratch> python3 analysis/l5/sports/edge_accum_20261202/replay.py

Inputs (read-only): $CF_S/asel/fills_unified.json (233 fills; `fair_before`
= side fair - px, the external fair the bot held; `bbid`/`bask` the US book
<= 5 s before; mk30 / mk300; settled_pnl) and, through
analysis/l5/sports/counterfactual_20261202/counterfactual.py, the logged
external fair series (FAIR) and US book mids (BOOK) per market.

Policy = the code: src/pmus_directional_alloc.edge_signal / edge_qty /
reduce_signal / exit_decision with EDGE_DEFAULTS (threshold 0.02, ...).
The fair band is not logged: the point fair +- 0.005 (as the market-fair
evaluation did). The fair's AGE at the fill is not logged: variant STRICT
treats it as unknown (the engine then never uses it: nothing changes);
variant ASSUMED_FRESH treats it as fresh (labelled). Universe U75 = every
fill with an external fair and a book; U43 = the subset where the
market-derived fair also had an answer (the 43-fill common subset of
MARKET_DERIVED_FAIR_20261202.md).

Rows of the result:
  SIMULATED (no invention)  kept fills fill as observed (size scaled down
      by the adaptive size, never up); fills whose conservative edge at the
      fill was below the threshold are NOT taken (non-hedge); hedges are
      capped at the counterfactual unpaired quantity. Nothing is added.
  MODELED queue (labelled)  ONE replenish add per kept accumulating fill:
      a same-size bid at the same price, 30 s later, fills iff the US side
      mid 30 s after the fill was <= px - 0.005 (the book traded down
      through it: mk30 <= -0.005) AND the edge still held then (logged
      external fair at t+30 within 15 s; else not counted). Settles like
      the original fill. Bounded by the $1 one-sided residual.
  MODELED exit                  per market after its last kept non-hedge
      fill: the first logged fair sample (<= 900 s) where reduce_signal
      triggers -> exit_decision(HOLD / MAKER / TAKER); a maker exit (other
      side at min(conservative fair, pair cap - avg)) fills iff the logged
      book later (<= 900 s) reached it; then the reduced quantity is
      paired at that price instead of settling unpaired.
"""
import collections
import contextlib
import io
import json
import math
import os
import random
import sys
from decimal import Decimal as D

sys.path.insert(0, os.getcwd())
sys.path.insert(0, os.path.join(os.getcwd(),
                                "analysis/l5/sports/counterfactual_20261202"))
from src import pmus_directional_alloc as DA          # noqa: E402
from src import pmus_market_fair as MF                # noqa: E402

S = os.environ.get("CF_S", "")
OUT = os.path.dirname(os.path.abspath(__file__))
with contextlib.redirect_stdout(io.StringIO()):
    import counterfactual as CF                       # noqa: E402

CFG = DA.edge_cfg({})
THR = float(CFG["threshold"])
BAND = 0.005
CAP = 0.97
RES_CAP = 1.0


def prob_of(r, fresh=True):
    sf = r["px"] + r["fair_before"]
    py = sf if r["side"] == "YES" else 1 - sf
    py = min(0.9899, max(0.0101, py))
    return DA.probability(D(str(round(py, 6))), D(str(round(py - BAND, 6))),
                          D(str(round(py + BAND, 6))), source="intl",
                          age_s=0 if fresh else None)


def universe():
    U = json.load(open(os.path.join(S, "asel/fills_unified.json")))
    U = [dict(r) for r in U if r.get("fair_before") is not None and
         r.get("bbid") is not None and r.get("bask") is not None]
    c = dict(MF.cfg() if hasattr(MF, "cfg") else {})
    c.update(require_depth=False, min_obs=1, max_age_s=10)
    for r in U:
        r["mkt"] = None
        try:
            reg = MF.MarketFair()
            reg.observe(r["slug"], r["t"] - (r["bage"] or 0),
                        [[r["bbid"], None]], [[r["bask"], None]])
            ex = reg.explain(r["slug"], r["t"], c)
            r["mkt"] = ex["band"]
        except Exception:                                 # noqa: BLE001
            r["mkt"] = None
    return U


def side_mid(slug, t, side):
    xs = CF.BOOK.get(slug, ())
    best = None
    for x in xs:
        if x[0] > t:
            break
        if t - x[0] <= 15:
            best = x[1]
    if best is None:
        return None
    return best if side == "YES" else 1 - best


def fair_at(slug, t):
    best = None
    for x in CF.FAIR.get(slug, ()):
        if x[0] > t:
            break
        if x[3] == "FILL_MARKOUT":
            continue
        if t - x[0] + (x[2] or 0.0) <= 15:
            best = x[1]
    return best


def corr(pts):
    if len(pts) < 3:
        return None
    mx = sum(x for x, _ in pts) / len(pts)
    my = sum(y for _, y in pts) / len(pts)
    sx = math.sqrt(sum((x - mx) ** 2 for x, _ in pts))
    sy = math.sqrt(sum((y - my) ** 2 for _, y in pts))
    return None if sx == 0 or sy == 0 else \
        sum((x - mx) * (y - my) for x, y in pts) / (sx * sy)


def simulate(U, fresh=True):
    by = collections.defaultdict(list)
    for r in sorted(U, key=lambda r: r["t"]):
        by[r["slug"]].append(r)
    out = {"markets": {}, "kept": [], "avoided": [], "extra": [],
           "exit": []}
    for slug, rows in by.items():
        pos = {"YES": 0.0, "NO": 0.0}
        cost = {"YES": 0.0, "NO": 0.0}
        settle_side = {}
        old = sum(r["settled_pnl"] for r in rows)
        new = 0.0
        last_t = None
        for r in rows:
            side, px, q = r["side"], r["px"], r["qty"]
            other = "NO" if side == "YES" else "YES"
            spc = r["settled_pnl"] / q          # settle - px per contract
            settle_side[side] = spc + px
            pr = prob_of(r, fresh)
            sig = DA.edge_signal(pr, side, D(str(px)), CFG)
            hedge = r["role"] == "hedge"
            if hedge:
                kq = min(q, max(0.0, pos[other] - pos[side]))
                why = "hedge_capped" if kq < q else "hedge"
            elif sig["active"]:
                frac = float(DA.edge_qty(D("1"), sig, D("0.01"), CFG))
                kq = q * frac
                why = "edge_accum"
            elif not sig["ok"]:
                kq, why = q, "fair_unusable:" + str(sig["why"])
            else:
                kq, why = 0.0, "edge_below_threshold"
            rec = dict(slug=slug, camp=r["camp"], side=side, px=px, qty=q,
                       kept=kq, why=why, edge=sig.get("edge"),
                       settled_pc=spc, mk30=r["mk30"], mk300=r["mk300"])
            (out["kept"] if kq > 0 else out["avoided"]).append(rec)
            if kq > 0:
                pos[side] += kq
                cost[side] += kq * px
                new += kq * spc
                if not hedge:
                    last_t = r["t"]
            # MODELED replenish (queue model): one add, same size/price
            if kq > 0 and why == "edge_accum" and r["mk30"] is not None \
                    and r["mk30"] <= -0.005:
                fy = fair_at(slug, r["t"] + 30)
                if fy is not None:
                    fs = fy if side == "YES" else 1 - fy
                    e2 = (fs - BAND) - px
                    unm = cost[side] - (cost[side] / pos[side]) * \
                        min(pos[side], pos[other])
                    if e2 >= THR and unm + kq * px <= RES_CAP:
                        pos[side] += kq
                        cost[side] += kq * px
                        out["extra"].append(dict(slug=slug, side=side,
                                                 px=px, qty=kq,
                                                 settled=kq * spc))
        # MODELED exit after the last kept non-hedge fill
        ex = None
        held = "YES" if pos["YES"] > pos["NO"] + 1e-9 else \
            "NO" if pos["NO"] > pos["YES"] + 1e-9 else None
        if held and last_t is not None and fresh:
            o = "NO" if held == "YES" else "YES"
            unp = pos[held] - pos[o]
            avg = cost[held] / pos[held]
            for x in CF.FAIR.get(slug, ()):
                if x[0] <= last_t or x[0] > last_t + 900 or \
                        x[3] == "FILL_MARKOUT":
                    continue
                fy = x[1]
                bid_h = side_mid(slug, x[0], held)
                if bid_h is None:
                    continue
                pr = DA.probability(D(str(round(fy, 6))),
                                    D(str(round(fy - BAND, 6))),
                                    D(str(round(fy + BAND, 6))),
                                    source="intl", age_s=0)
                if pr is None:
                    continue
                rs = DA.reduce_signal(pr, held, D(str(round(avg, 6))),
                                      D(str(round(bid_h - 0.005, 6))), CFG)
                if not rs["trigger"]:
                    continue
                lim = min(float(rs["other_limit"]), CAP - avg)
                lim = math.floor(lim * 100 + 1e-9) / 100
                dec = DA.exit_decision(pr, held, D(str(round(unp, 2))),
                                       D(str(round(avg, 6))),
                                       D(str(lim)),
                                       D(str(round(bid_h - 0.005, 6))),
                                       0, CFG)
                ex = dict(slug=slug, held=held, t=x[0], avg=avg, unp=unp,
                          lim=lim, decision=dec.get("act"),
                          best=dec.get("choice"), hold=dec.get("hold"),
                          maker=dec.get("maker"), taker=dec.get("taker"),
                          filled=False, delta=0.0)
                if dec.get("act") == "maker_exit":
                    for y in CF.BOOK.get(slug, ()):
                        if x[0] < y[0] <= x[0] + 900:
                            om = y[1] if o == "YES" else 1 - y[1]
                            if om <= lim:
                                ex["filled"] = True
                                break
                    if ex["filled"] and held in settle_side:
                        sh = settle_side[held]
                        # unpaired settles sh - avg; paired locks 1 - avg - lim
                        ex["delta"] = unp * ((1 - avg - lim) - (sh - avg))
                break
        if ex:
            out["exit"].append(ex)
        out["markets"][slug] = dict(old=old, new=new)
    return out


def summarize(U, res):
    kept = res["kept"]
    nh_kept = [k for k in kept if not k["why"].startswith("hedge")]
    acc = [k for k in kept if k["why"] == "edge_accum"]
    av = res["avoided"]

    def pc(xs, key):
        q = sum(x["kept" if key == "kept" else "qty"] for x in xs)
        v = sum(x["kept" if key == "kept" else "qty"] * x["settled_pc"]
                for x in xs)
        return round(v, 4), round(q, 3), (round(v / q, 4) if q else None)

    def mk(xs, h, key):
        z = [(x["kept" if key == "kept" else "qty"], x[h]) for x in xs
             if x[h] is not None]
        q = sum(a for a, _ in z)
        return None if not q else round(sum(a * b for a, b in z) / q, 4)
    old = sum(m["old"] for m in res["markets"].values())
    new = sum(m["new"] for m in res["markets"].values())
    extra = sum(e["settled"] for e in res["extra"])
    exd = sum(e["delta"] for e in res["exit"])
    return {
        "fills": len(U), "markets": len({r["slug"] for r in U}),
        "settled_old": round(old, 4),
        "SIMULATED_no_invention_settled_new": round(new, 4),
        "kept_fills": len(kept), "avoided_fills": len(av),
        "accumulating_fills": len(acc),
        "accumulating_settled_contracts_perc": pc(acc, "kept"),
        "accumulating_mk30_perc": mk(acc, "mk30", "kept"),
        "accumulating_mk300_perc": mk(acc, "mk300", "kept"),
        "avoided_settled_contracts_perc": pc(av, "qty"),
        "avoided_mk30_perc": mk(av, "mk30", "qty"),
        "avoided_mk300_perc": mk(av, "mk300", "qty"),
        "kept_nonhedge_settled_contracts_perc": pc(nh_kept, "kept"),
        "MODELED_queue_replenish_fills": len(res["extra"]),
        "MODELED_queue_replenish_contracts": round(
            sum(e["qty"] for e in res["extra"]), 3),
        "MODELED_queue_replenish_settled": round(extra, 4),
        "MODELED_exit_evaluations": len(res["exit"]),
        "MODELED_exit_decisions": dict(collections.Counter(
            e["decision"] for e in res["exit"])),
        "MODELED_exit_best_incl_taker": dict(collections.Counter(
            e["best"] for e in res["exit"])),
        "MODELED_maker_exit_filled": sum(1 for e in res["exit"]
                                         if e["filled"]),
        "MODELED_exit_settled_delta": round(exd, 4),
        "total_with_MODELED": round(new + extra + exd, 4),
    }


def boot(res, nb=5000, seed=11):
    mk = list(res["markets"].items())
    ex = collections.defaultdict(float)
    for e in res["extra"]:
        ex[e["slug"]] += e["settled"]
    for e in res["exit"]:
        ex[e["slug"]] += e["delta"]
    rnd = random.Random(seed)
    d0 = [m["new"] - m["old"] for _s, m in mk]
    d1 = [m["new"] - m["old"] + ex[s] for s, m in mk]
    out = {}
    for name, d in (("sim_delta", d0), ("sim_plus_modeled_delta", d1)):
        bs = sorted(sum(rnd.choice(d) for _ in d) for _ in range(nb))
        out[name] = [round(sum(d), 4), round(bs[int(0.05 * nb)], 4),
                     round(bs[int(0.95 * nb)], 4)]
    return out


def tape_scan(max_age=2.0, clip_usd=0.25, step=30.0):
    """MODELED: every logged external fair sample (age known and <= 2 s:
    the tapes' intl book with its own timestamp) on a market with a
    settlement, against the logged US mid (bid proxy = side mid - 0.005,
    ASSUMED one-tick half-spread). Where the conservative edge >=
    threshold, an edge bid of the adaptive size ($0.25 clip) rests at that
    price; QUEUE MODEL: it fills iff the side mid 30 s later is <= the bid
    - 0.005 (the book traded through it). At most one bid per market-side
    per 30 s; one-sided residual <= $1 per market. Settles at the market's
    settlement. Opportunities the old brain did not take, labelled MODELED;
    no realized meaning."""
    out = {"candidates": 0, "fills": 0, "contracts": 0.0, "settled": 0.0,
           "markets": set(), "per_market": collections.defaultdict(float),
           "mk_pts": []}
    for slug, xs in CF.FAIR.items():
        if slug not in CF.settle:
            continue
        sy = CF.settle[slug]
        last = {}
        held = {"YES": 0.0, "NO": 0.0}
        for x in xs:
            t, fy, age, src = x
            if src == "FILL_MARKOUT" or age is None or age > max_age:
                continue
            for side in ("YES", "NO"):
                m = side_mid(slug, t, side)
                if m is None:
                    continue
                bid = round(m - 0.005, 4)
                if not (0.05 < bid < 0.95):
                    continue
                pr = DA.probability(D(str(round(fy, 6))),
                                    D(str(round(fy - BAND, 6))),
                                    D(str(round(fy + BAND, 6))),
                                    source="intl", age_s=D(str(round(
                                        age, 3))))
                if pr is None:
                    continue
                sig = DA.edge_signal(pr, side, D(str(bid)), CFG)
                if not sig["active"] or t - last.get(side, -1e18) < step:
                    continue
                last[side] = t
                out["candidates"] += 1
                q = float(DA.edge_qty(D(str(round(clip_usd / bid, 2))), sig,
                                      D("0.01"), CFG))
                m30 = side_mid(slug, t + 30, side)
                if m30 is None:
                    continue
                out["mk_pts"].append((float(sig["edge"]), m30 - bid))
                if m30 > bid - 0.005:
                    continue
                o = "NO" if side == "YES" else "YES"
                if (held[side] - held[o]) * bid + q * bid > RES_CAP:
                    continue
                held[side] += q
                pay = sy if side == "YES" else 1 - sy
                out["fills"] += 1
                out["contracts"] += q
                out["settled"] += q * (pay - bid)
                out["markets"].add(slug)
                out["per_market"][slug] += q * (pay - bid)
    pm = list(out["per_market"].values())
    rnd = random.Random(3)
    bs = sorted(sum(rnd.choice(pm) for _ in pm) for _ in range(5000)) \
        if pm else [0.0]
    return {"label": "MODELED (queue model; bid = mid - 0.005 ASSUMED)",
            "candidates_edge_active": out["candidates"],
            "modeled_fills": out["fills"],
            "modeled_contracts": round(out["contracts"], 3),
            "modeled_settled": round(out["settled"], 4),
            "settled_per_contract": round(out["settled"] / out["contracts"],
                                          4) if out["contracts"] else None,
            "markets": len(out["markets"]),
            "bootstrap_by_market_90": [round(bs[int(0.05 * len(bs))], 4),
                                       round(bs[int(0.95 * len(bs)) - 1],
                                             4)],
            "edge_vs_mk30_corr_all_candidates": corr(out["mk_pts"]),
            "n_mk30": len(out["mk_pts"])}


def main():
    U = universe()
    U43 = [r for r in U if r["mkt"]]
    pts = [(r["fair_before"], r["mk30"]) for r in U if r["mk30"] is not None]
    pts43 = [(r["fair_before"], r["mk30"]) for r in U43
             if r["mk30"] is not None]
    rep = {"labels": "SIMULATED (no invention) / MODELED (queue model, "
                     "exit model); nothing here is realized",
           "params": {k: str(v) for k, v in CFG.items()},
           "edge_mk30_corr": {"U75": [len(pts), corr(pts)],
                              "U43": [len(pts43), corr(pts43)]}}
    for name, uu in (("U75", U), ("U43", U43)):
        for fresh in (False, True):
            res = simulate(uu, fresh)
            k = "%s_%s" % (name, "ASSUMED_FRESH" if fresh else "STRICT")
            rep[k] = summarize(uu, res)
            rep[k]["bootstrap_by_market_90"] = boot(res)
            if fresh and name == "U75":
                rep["U75_exit_rows"] = res["exit"]
                rep["U75_per_campaign"] = {}
                for c in sorted({r["camp"] for r in uu}):
                    kk = [x for x in res["kept"] if x["camp"] == c]
                    aa = [x for x in res["avoided"] if x["camp"] == c]
                    rep["U75_per_campaign"][c] = {
                        "fills": len(kk) + len(aa),
                        "accum": sum(1 for x in kk
                                     if x["why"] == "edge_accum"),
                        "avoided": len(aa),
                        "old": round(sum(x["qty"] * x["settled_pc"]
                                         for x in kk + aa), 4),
                        "new": round(sum(x["kept"] * x["settled_pc"]
                                         for x in kk), 4)}
    rep["MODELED_tape_scan"] = tape_scan()
    json.dump(rep, open(os.path.join(OUT, "result.json"), "w"), indent=1,
              default=str)
    print(json.dumps({k: v for k, v in rep.items()
                      if k != "U75_exit_rows"}, indent=1, default=str))


if __name__ == "__main__":
    main()
