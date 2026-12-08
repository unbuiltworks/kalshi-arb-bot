"""REPLAY (THEORETICAL, nothing realized): configs A/B/C/D on recorded PMUS
sports books (analysis/l5/sports_wallets cross_venue tapes, settled outcomes
from analysis/l5/sports/directional/market_meta_*.json).

A = existing production controller (src/pmus_directional_backtest, LIVE_POL,
    unlimited slots) -- its own engine, run under its "through" (strict) and
    "queue" (probabilistic queue position) fill models.
B/C/D = src/sports_winwin_maker on the SAME frames with a STRICT fill model:
    a resting maker bid at px fills only when, on a frame where it is active
    (3 s latency after decision; stays fillable 3 s after cancel), the
    opposite-side ask is STRICTLY below px (level traded through), size
    capped by displayed size. No at-price / queue-position credit at all.
    A recording gap > 60 s voids resting orders. Taker (D only) executes at
    the ask of the first frame >= 3 s after decision, only if still <= the
    decided price, size capped by displayed size.
Fees: PMUS maker 0; taker 0.0695*p*(1-p). Rewards: 0 credited (none).
PMUS economics only; Kalshi manual-reference economics are NOT assumed.

    python3 analysis/l5/sports/manual_maker_reference/replay_abcd.py
"""
import json
import statistics as st
import sys
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402
import common as C  # noqa: E402
from src import sports_winwin_maker as W  # noqa: E402

LAT, GAP = 3.0, 60.0
OUT = "analysis/l5/sports/manual_maker_reference/replay_abcd_result.json"


def sim(frames, outcome, cfg, venue=W.PMUS, start_t=None, feats=None,
        fill_mode="strict", marks=None):
    inv = W.Inventory()
    orders = []
    pend_taker = None
    fifo = {"YES": [], "NO": []}
    pair_dt, first_fill_dt = [], []
    cnt = {"fills": 0, "taker": 0}
    hist = []
    prev_t = None

    ctx = {}

    def fill(t, side, px, q, taker=False):
        if feats is not None:
            feats.append(dict(ctx, t=t, side=side, px=px, qty=q, taker=taker))
        if marks is not None:
            marks.append((t, side, px, q))
        fee = venue.taker_fee(px, q) if taker else venue.maker_fee(px, q)
        inv.add(side, px, q, fee)
        cnt["fills"] += 1
        o = "NO" if side == "YES" else "YES"
        rem = q
        while rem > 0 and fifo[o]:
            t0, k = fifo[o][0]
            m = min(k, rem)
            pair_dt.append(t - t0)
            rem -= m
            if m == k:
                fifo[o].pop(0)
            else:
                fifo[o][0] = (t0, k - m)
        if rem > 0:
            fifo[side].append((t, rem))

    for f in frames:
        t = f["t"]
        if prev_t is not None and t - prev_t > GAP:
            orders, pend_taker = [], None
        prev_t = t
        if f.get("state") not in (None, "MARKET_STATE_OPEN"):
            continue
        yb, ya = f["yes_bid"], f["yes_ask"]
        if ya <= yb:
            continue
        ask = {"YES": ya, "NO": W.ONE - yb}
        size = {"YES": f.get("ask_q"), "NO": f.get("bid_q")}
        for o in orders:
            if o["left"] <= 0 or t < o["active_t"] or \
                    (o["dead_t"] is not None and t > o["dead_t"]):
                continue
            if ask[o["side"]] < o["px"] or (fill_mode == "optimistic" and
                                            ask[o["side"]] <= o["px"]):
                q = o["left"]
                if size[o["side"]] is not None:
                    q = min(q, D(int(size[o["side"]])))
                if q > 0:
                    o["left"] -= q
                    first_fill_dt.append(t - o["active_t"])
                    fill(t, o["side"], o["px"], q)
        orders = [o for o in orders if o["left"] > 0 and
                  (o["dead_t"] is None or t <= o["dead_t"])]
        if pend_taker and t >= pend_taker[3]:
            s, px, q, _ = pend_taker
            if ask[s] <= px:
                av = size[s]
                q = q if av is None else min(q, D(int(av)))
                if q > 0:
                    fill(t, s, ask[s], q, taker=True)
                    cnt["taker"] += 1
            pend_taker = None
        mid = (yb + ya) / 2
        hist = [(tt, m) for tt, m in hist if t - tt <= 30] + [(t, mid)]
        jump = max(m for _, m in hist) - min(m for _, m in hist) >= 2 * venue.tick
        h10 = [m for tt, m in hist if t - tt <= 10]
        vel = int((max(h10) - min(h10)) / venue.tick)
        inplay = start_t is not None and t >= start_t
        lone = fifo["YES"] or fifo["NO"]
        age = (t - lone[0][0]) if lone else 0.0
        ctx.update(spread=int((ya - yb) / venue.tick), jump=jump, vel=vel,
                   inplay=inplay, to_start_min=None if start_t is None
                   else round((start_t - t) / 60), depth=f.get("bid_q"))
        book = W.Book(yb, ya,
                      None if f.get("ask_q") is None else D(str(f["ask_q"])),
                      None if f.get("bid_q") is None else D(str(f["bid_q"])),
                      jump, inplay, vel, age)
        live = {s: None for s in W.SIDES}
        for o in orders:
            if o["dead_t"] is None:
                live[o["side"]] = (o["px"], o["left"])
        dec = W.decide(cfg, venue, book, inv, live)
        if dec.taker and pend_taker is None:
            pend_taker = (*dec.taker, t + LAT)
        for s in W.SIDES:
            q, cur = dec.quotes[s], live[s]
            if q == cur or (q is not None and cur is not None and
                            q[0] == cur[0] and cur[1] * 2 >= q[1]):
                continue          # keep queue priority
            for o in orders:
                if o["side"] == s and o["dead_t"] is None:
                    o["dead_t"] = t + LAT
            if q is not None:
                orders.append({"side": s, "px": q[0], "left": q[1],
                               "active_t": t + LAT, "dead_t": None})
    e = W.economics(inv, outcome)
    e["lone_units"] = [(sd, t0, k) for sd in W.SIDES for t0, k in fifo[sd]]
    return e, cnt, pair_dt, first_fill_dt


def f2(x):
    return None if x is None else round(float(x), 4)


def run_cfg(data, cfg):
    fr, meta = data
    keys = ("matched_contracts", "residual_contracts", "matched_gross",
            "residual_pnl", "fees", "net", "cost")
    agg = {k: D(0) for k in keys}
    n = dict(markets=0, traded=0, fills=0, taker_fills=0)
    pc, pdt, fdt, per = [], [], [], []
    for s, frames in sorted(fr.items()):
        oc = (meta.get(s) or {}).get("outcome_yes")
        if oc is None:
            continue
        n["markets"] += 1
        e, cnt, pd, fd = sim(frames, oc, cfg)
        if not cnt["fills"]:
            continue
        n["traded"] += 1
        n["fills"] += cnt["fills"]
        n["taker_fills"] += cnt["taker"]
        for k in keys:
            agg[k] += e[k]
        per.append(float(e["net"]))
        if e["pair_cost"] is not None:
            pc += [float(e["pair_cost"])] * int(e["matched_contracts"])
        pdt += pd
        fdt += fd
    out = {k: f2(v) for k, v in agg.items()}
    out.update(n)
    out.update(avg_pair_cost=round(st.mean(pc), 4) if pc else None,
               median_time_to_pair_s=round(st.median(pdt)) if pdt else None,
               median_order_to_fill_s=round(st.median(fdt)) if fdt else None,
               worst_market=round(min(per), 2) if per else None,
               rewards_credited=0.0, label="REPLAY/THEORETICAL")
    return out


def run_a(data, fill):
    r = C.run(data, SCM.LIVE_POL, SCM.UNL, fill)
    s = C.summary(r)
    return {"fill_model": fill, "net": round(s["pnl"], 4),
            "matched_pnl": round(s["matched"], 4),
            "residual_pnl": round(s["residual"], 4), "fills": s["fills"],
            "traded": s["traded"], "spend": round(s["spend"], 2),
            "worst_market": s["worst"], "rewards_credited": 0.0,
            "label": "REPLAY/THEORETICAL"}


def main():
    res = {}
    for name in ("IS_21nov", "OOS_28nov"):
        data = SCM.load(name)
        res[name] = {"A_through": run_a(data, "through"),
                     "A_queue": run_a(data, "queue")}
        for cfg in (W.CONFIG_B, W.CONFIG_C, W.CONFIG_D):
            res[name][cfg.name] = run_cfg(data, cfg)
        print(name, json.dumps(res[name], indent=1), flush=True)
    with open(OUT, "w") as fh:
        fh.write(json.dumps(res, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
