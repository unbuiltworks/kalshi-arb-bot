"""SIMULATED offline evaluation of PMUS_REWARD_ADJ_RANK / _ALLOC
(src/pmus_reward_adjusted) on recorded public data. Read-only, no network,
no orders. Every reward figure is MODELLED (venue scoring rule applied to a
recorded book), never realized; trading P&L is reported SEPARATELY.

    python3 analysis/l5/sports/throughput/reward_adjusted_eval.py [OUT.json]

Data:
  A. analysis/l5/sports/reward_economics_20261127/slate_books_programmes
     .json.gz -- one 27 Nov slate snapshot: 161 programme markets, full
     public books + the paying period (moneylines: tennis, table tennis,
     efootball, darts, hockey, NFL, esports).
  B. data/pmus_crypto_rewards_20261128/{books,incent}.jsonl.gz -- 28 Nov
     20:25Z-22:55Z, every 30 s: full books + programme rows of the open
     hourly and daily BTC/ETH/SOL/XRP up/down markets (eligible crypto).

Policies compared (same candidates, same clip):
  pool      RN1_REWARD_RANK (deployed default): richest pool rate first
  share     RN1_RANK_SHARE: modelled reward of our quote per dollar
  radj      PMUS_REWARD_ADJ_RANK: reward-adjusted EV per capital-hour
            (payout floor per programme|period|day grouping, ASSUMED
            uptime / fill rate / adverse move)
"""
import gzip
import json
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal as D

sys.path.insert(0, os.getcwd())
from src import pmus_reward_adjusted as RWA            # noqa: E402
from src import pmus_sports_rewards as R               # noqa: E402

ROOT = os.getcwd()
SLATE = os.path.join(ROOT, "analysis/l5/sports/reward_economics_20261127/"
                     "slate_books_programmes.json.gz")
CRYPTO = os.path.join(ROOT, "data/pmus_crypto_rewards_20261128")
SLOTS = 3                 # MAX_MARKETS (deployed default)
CLIP = 2.0                # RN1 qty in the 30 Nov boot record (contracts)
PER_MARKET = D("12")
DEPTH_TICKS = 1           # RN1.DEPTH_TICKS (share ranking places 1 behind)
PAIR_CAP = 0.97


def period_of(m):
    secs = {"live": 3 * 3600.0, "day_of": 6 * 3600.0}.get(m["period"])
    return {"programId": m["programId"], "period": m["period"],
            "pool": float(m["pool"]), "df": float(m["df"]),
            "targetSize": float(m["target"]), "maxSpread": None,
            "period_s": secs, "pool_rate_usd_s": float(m["pool"]) / secs}


def share_score(md, per, tick, qty):
    """RN1_RANK_SHARE's figure (_reward_share_score): one tick behind each
    touch, our clip, quote_estimate, per dollar committed."""
    tch = RWA.touch(md)
    if tch is None:
        return 0.0
    y = tch[0] - DEPTH_TICKS * tick
    n = (1 - tch[1]) - DEPTH_TICKS * tick
    if not (0 < y < 1 and 0 < n < 1):
        return 0.0
    est = R.quote_estimate(md, per, y, n, qty, tick)
    return float(est["est_usd_per_hour"]) / (qty * (y + n))


def rows_for(cands, held=(), qty=CLIP, levels=4, offset=0):
    rows = {}
    for s, (md, per, tick, day) in cands.items():
        rows[s] = RWA.market_row(s, period=per, book_md=md, book_age_s=0.0,
                                 tick=tick, qty=qty, pair_cap=PAIR_CAP,
                                 day=day, offset_ticks=offset,
                                 levels=levels)
    RWA.apply_floor(rows, list(held))
    return rows


def pick(order, n=SLOTS):
    return order[:n]


def slate_eval(out):
    d = json.load(gzip.open(SLATE))
    day = datetime.fromtimestamp(d["t"] - 5 * 3600, timezone.utc
                                 ).date().isoformat()
    cands = {}
    types = {}
    for m in d["markets"]:
        tick = float(m.get("tick") or 0.01)
        cands[m["slug"]] = (m["book"], period_of(m), tick, day)
        types[m["slug"]] = m["type"]
    res = {"markets": len(cands), "by_type": {}, "policies": {}}
    for t in sorted(set(types.values())):
        res["by_type"][t] = sum(1 for v in types.values() if v == t)
    for qty in (CLIP, 10.0):
        rows = rows_for(cands, qty=qty)
        pool = sorted(cands, key=lambda s: -cands[s][1]["pool_rate_usd_s"])
        share = sorted(cands, key=lambda s: -share_score(
            cands[s][0], cands[s][1], cands[s][2], qty))
        scored = [(0, 0, s) for s in pool]          # existing order first
        radj = [r[2] for r in RWA.rank(scored, rows)]
        # SEQUENTIAL fill of the slots: each pick becomes HELD, so the
        # payout floor of a later pick sees the groupings already held
        held = []
        for _ in range(SLOTS):
            rr = rows_for({s: cands[s] for s in cands}, held=held, qty=qty)
            nxt = [r[2] for r in RWA.rank(
                [(0, 0, s) for s in pool if s not in held], rr)]
            held.append(nxt[0])
        pol = {"pool": pick(pool), "share": pick(share),
               "radj_greedy": held}
        summ = {}
        for name, sel in pol.items():
            rr = rows_for({s: cands[s] for s in sel}, held=sel, qty=qty)
            summ[name] = {
                "selected": sel,
                "types": [types[s] for s in sel],
                "reward_model_usd_h": round(sum(
                    rr[s].get("reward_model_usd_h", 0) for s in sel), 4),
                "reward_payable_usd_h": round(sum(
                    rr[s].get("reward_payable_usd_h", 0) for s in sel), 4),
                "groups_below_floor": sorted({
                    rr[s]["group"] for s in sel
                    if rr[s].get("status") == "ok" and
                    not rr[s]["floor_ok"]}),
                "risk_usd_h_ASSUMED": round(sum(
                    rr[s].get("risk_usd_h", 0) for s in sel), 4),
                "capital_usd": round(sum(
                    rr[s].get("capital_usd", 0) for s in sel), 4),
                "trading_pnl": "NOT MODELLED: no independent fair in this "
                               "recording (trade edge unknown for all)",
                "per_market": [{k: rr[s].get(k) for k in (
                    "slug", "share", "reward_model_usd_h", "floor_ok",
                    "group_projected_usd", "reward_payable_usd_h",
                    "risk_usd_h", "capital_usd", "ev_per_capital_h")}
                    for s in sel]}
        top = [{"slug": s, "type": types[s],
                "ev_per_capital_h": rows[s].get("ev_per_capital_h"),
                "reward_model_usd_h": rows[s].get("reward_model_usd_h"),
                "floor_ok": rows[s].get("floor_ok"),
                "pool_rate_usd_h": rows[s].get("pool_rate_usd_h"),
                "status": rows[s]["status"]} for s in radj[:10]]
        promoted = sum(1 for s in cands if RWA.promotable(rows[s]))
        st = {}
        for s in cands:
            k = rows[s]["status"] if rows[s]["status"] != "ok" else (
                "ok_floor" if rows[s]["floor_ok"] else "ok_below_floor")
            st[k] = st.get(k, 0) + 1
        # dynamic ladder vs the fixed 0-3 levels on the radj picks
        lad = []
        for s in held:
            r = rows_for({s: cands[s]}, held=[s], qty=qty)[s]
            lad.append({
                "slug": s, "df": cands[s][1]["df"],
                "levels_YES": r.get("levels", {}).get("YES"),
                "chosen_levels_YES_unknown_edge": RWA.level_count(
                    r, "YES", 4),
                "fixed_levels": 4})
        alloc = {}
        for tot in (D("150"), D("20")):
            rr = rows_for({s: cands[s] for s in held}, held=held, qty=qty)
            com = {s: D("0") for s in held}
            alloc[str(tot)] = {k: str(v) for k, v in (RWA.allocate(
                list(reversed(held)), rr, com, PER_MARKET, tot)
                or {}).items()}
        res["policies"]["clip_%g" % qty] = {
            "status_counts": st, "promotable": promoted,
            "top10_radj": top, "selection": summ,
            "dynamic_ladder": lad,
            "allocation_budgets_by_total_cap": alloc,
            "overlap_radj_vs_pool": len(set(held) & set(pol["pool"])),
            "overlap_radj_vs_share": len(set(held) & set(pol["share"]))}
    out["A_slate_20261127"] = res


def crypto_eval(out):
    progs = {}
    snaps = []
    for line in gzip.open(os.path.join(CRYPTO, "incent.jsonl.gz"), "rt"):
        r = json.loads(line)
        for p in r.get("programs") or ():
            snaps.append((r["t"], p))
    snaps.sort(key=lambda x: x[0])
    books = []
    for line in gzip.open(os.path.join(CRYPTO, "books.jsonl.gz"), "rt"):
        r = json.loads(line)
        books.append(r)
    books.sort(key=lambda r: r["t"])
    step = 300.0
    t0, t1 = books[0]["t"], books[-1]["t"]
    i_p = 0
    last_book = {}
    j = 0
    acc = {k: {"model_usd": 0.0, "risk_usd": 0.0, "picks": {}}
           for k in ("pool", "share", "radj")}
    group_tot = {k: {} for k in acc}
    t = t0 + step
    steps = 0
    while t <= t1:
        while i_p < len(snaps) and snaps[i_p][0] <= t:
            progs[snaps[i_p][1]["marketSlug"]] = snaps[i_p][1]
            i_p += 1
        while j < len(books) and books[j]["t"] <= t:
            b = books[j]
            last_book[b["slug"]] = (b["t"], {
                "bids": [{"px": p, "qty": q} for p, q in b.get("bids") or ()],
                "offers": [{"px": p, "qty": q}
                           for p, q in b.get("offers") or ()]})
            j += 1
        cands = {}
        pm = R.build_program_map({s: p for s, p in progs.items()})
        day = datetime.fromtimestamp(t - 5 * 3600, timezone.utc
                                     ).date().isoformat()
        for s, (bt, md) in last_book.items():
            if t - bt > 120 or s not in pm:
                continue
            per = R.paying_period(pm[s], t, event_live=True)
            if per:
                cands[s] = (md, per, 0.01, day)
        if cands:
            steps += 1
            rows = rows_for(cands, levels=1)
            pool = sorted(cands, key=lambda s: -cands[s][1]["pool_rate_usd_s"])
            share = sorted(cands, key=lambda s: -share_score(
                cands[s][0], cands[s][1], 0.01, CLIP))
            radj = [r[2] for r in RWA.rank([(0, 0, s) for s in pool], rows)]
            for name, order in (("pool", pool), ("share", share),
                                ("radj", radj)):
                for s in order[:2]:
                    r = rows[s]
                    if r["status"] != "ok":
                        continue
                    usd = r["reward_model_usd_h"] * step / 3600.0
                    acc[name]["model_usd"] += usd
                    acc[name]["risk_usd"] += r["risk_usd_h"] * step / 3600.0
                    acc[name]["picks"][s] = acc[name]["picks"].get(s, 0) + 1
                    g = r["group"]
                    group_tot[name][g] = group_tot[name].get(g, 0.0) + usd
        t += step
    res = {"window_utc": [datetime.fromtimestamp(t0, timezone.utc).isoformat(),
                          datetime.fromtimestamp(t1, timezone.utc).isoformat()],
           "steps_5min": steps, "slots": 2, "clip": CLIP, "policies": {}}
    for name in acc:
        g = group_tot[name]
        pay = sum(v for v in g.values() if v >= RWA.PAYOUT_FLOOR_USD)
        res["policies"][name] = {
            "reward_model_usd": round(acc[name]["model_usd"], 4),
            "reward_payable_after_floor_usd": round(pay, 4),
            "groups": {k: round(v, 4) for k, v in g.items()},
            "risk_usd_ASSUMED": round(acc[name]["risk_usd"], 4),
            "picks_5min_steps": acc[name]["picks"],
            "trading_pnl": "NOT MODELLED (no fills simulated); reported "
                           "separately from reward"}
    out["B_crypto_20261128"] = res


def main():
    out = {"label": "SIMULATED; modelled rewards, not realized; trading "
                    "P&L separate", "assumed": RWA.config()}
    slate_eval(out)
    crypto_eval(out)
    js = json.dumps(out, indent=1, default=str)
    if len(sys.argv) > 1:
        open(sys.argv[1], "w").write(js)
    print(js)


if __name__ == "__main__":
    main()
