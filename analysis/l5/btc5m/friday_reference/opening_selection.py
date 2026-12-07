#!/usr/bin/env python3
"""Descriptive table of the 24 Friday opening fills (HYPOTHESIS: adverse selection).

Reads only data/{steps,fills,windows}.csv of the Friday reconstruction.
Describes; fits nothing; the settled winner is never an input (settled net is
used only to label the outcome group). Writes data/opening_selection.csv/.json
and prints markdown tables.
"""
import csv, json, os, statistics as S
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__)); DATA = os.path.join(HERE, "data")
ONE, TICK, FEE = D(1), D("0.01"), D("0.11")
LOOKBACKS = (5, 15, 30)

def read(n):
    with open(os.path.join(DATA, n)) as fh: return list(csv.DictReader(fh))

def own(side, s):
    """(bid, ask, bid_shares, ask_shares) of `side` from the YES top of book."""
    yb, ya = D(s["yes_bid"]), D(s["yes_ask"])
    bs = D(s["yes_bid_shares"]) if s["yes_bid_shares"] else None
    as_ = D(s["yes_ask_shares"]) if s["yes_ask_shares"] else None
    return (yb, ya, bs, as_) if side == "UP" else (ONE - ya, ONE - yb, as_, bs)

def ticks(x): return None if x is None else float((x / TICK).quantize(D("0.1")))

def main():
    steps, fills, wins = read("steps.csv"), read("fills.csv"), {w["window"]: w for w in read("windows.csv")}
    first = {}
    for f in fills: first.setdefault(f["window"], f)
    rows = []
    for w, f in first.items():
        st = [s for s in steps if s["window"] == w and s["yes_bid"] and s["yes_ask"]]
        side, lim = f["side"], D(f["limit_own"])
        P = next(s for s in st if f["order_id"] in s["placed_ids"].split(";"))
        tP, tins, tfill = float(P["t_s"]), float(f["t_insert_s"]), float(f["t_fill_s"])
        bid, ask, bsh, ash = own(side, P); mid = (bid + ask) / 2
        prior = [s for s in st if float(s["t_s"]) < tP]
        def midof(s):
            b, a, _, _ = own(side, s); return (b + a) / 2
        r = dict(window=w, side=side, limit=str(lim), qty=f["qty"], t_insert_s=tins,
                 placing_step_t_s=tP, snapshot_age_at_insert_s=round(tins - tP, 2),
                 own_bid=str(bid), own_ask=str(ask), spread_ticks=ticks(ask - bid),
                 limit_minus_bid_ticks=ticks(lim - bid), ask_minus_limit_ticks=ticks(ask - lim),
                 limit_minus_mid_ticks=ticks(lim - mid), prior_steps=len(prior))
        for L in LOOKBACKS:
            c = [s for s in prior if float(s["t_s"]) <= tP - L]
            r["move_%ds_ticks" % L] = ticks(mid - midof(c[-1])) if c else None
            r["move_%ds_actual_dt_s" % L] = round(tP - float(c[-1]["t_s"]), 1) if c else None
        r["move_prev_step_ticks"] = ticks(mid - midof(prior[-1])) if prior else None
        r["move_prev_step_dt_s"] = round(tP - float(prior[-1]["t_s"]), 1) if prior else None
        r["own_bid_shares"] = str(bsh) if bsh is not None else None
        r["own_ask_shares"] = str(ash) if ash is not None else None
        r["own_bid_share_of_top"] = round(float(bsh / (bsh + ash)), 3) if bsh is not None and ash and bsh + ash else None
        opp_ask = ONE - bid                       # complement book: opposite ask = 1 - own bid
        r["opp_ask"] = str(opp_ask); r["opp_ask_shares"] = r["own_bid_shares"]
        r["pair_cost_taker_fee0"] = str(lim + opp_ask)
        r["pair_cost_taker_fee011"] = str((lim + opp_ask + FEE * opp_ask * (ONE - opp_ask)).quantize(D("0.0001")))
        r["quote_to_fill_s"] = round(tfill - tins, 3)
        r["steps_between_insert_and_fill"] = sum(1 for s in st if tins < float(s["t_s"]) < tfill)
        post = [s for s in st if float(s["t_s"]) > tfill][:3]
        for i in range(3):
            if i < len(post):
                b, a, _, _ = own(side, post[i])
                r["post%d_dt_s" % (i + 1)] = round(float(post[i]["t_s"]) - tfill, 1)
                r["post%d_mid_minus_limit_ticks" % (i + 1)] = ticks((b + a) / 2 - lim)
                r["post%d_bid_minus_limit_ticks" % (i + 1)] = ticks(b - lim)
            else:
                r["post%d_dt_s" % (i + 1)] = r["post%d_mid_minus_limit_ticks" % (i + 1)] = r["post%d_bid_minus_limit_ticks" % (i + 1)] = None
        W = wins[w]; net = D(W["settled_net_usd"]); paired = D(W["matched_qty"]) > 0
        r["n_fills"] = int(W["maker_fills"]) + int(W["taker_fills"])
        r["paired"] = paired; r["settled_net_usd"] = str(net)
        r["group"] = ("NEVER_PAIRED" if not paired else "PAIRED_LOSER" if net < 0 else "PAIRED_WINNER")
        rows.append(r)
    with open(os.path.join(DATA, "opening_selection.csv"), "w", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(rows[0])); wr.writeheader(); wr.writerows(rows)

    def stat(v):
        v = [x for x in v if x is not None]
        return None if not v else dict(n=len(v), median=round(S.median(v), 3), min=min(v), max=max(v))
    metrics = ["limit", "spread_ticks", "limit_minus_bid_ticks", "snapshot_age_at_insert_s", "move_prev_step_ticks",
               "move_15s_ticks", "own_bid_shares", "own_ask_shares", "own_bid_share_of_top", "pair_cost_taker_fee011",
               "quote_to_fill_s", "post1_dt_s", "post1_mid_minus_limit_ticks", "post2_mid_minus_limit_ticks",
               "post3_mid_minus_limit_ticks", "settled_net_usd"]
    groups = {"NEVER_PAIRED": [], "PAIRED_LOSER": [], "PAIRED_WINNER": [], "ALL": rows}
    for r in rows: groups[r["group"]].append(r)
    contrast = {g: dict(n=len(rs), **{m: stat([None if r[m] is None else float(r[m]) for r in rs]) for m in metrics},
                        post1_mid_below_limit=sum(1 for r in rs if r["post1_mid_minus_limit_ticks"] is not None and r["post1_mid_minus_limit_ticks"] < 0),
                        post1_bid_below_limit=sum(1 for r in rs if r["post1_bid_minus_limit_ticks"] is not None and r["post1_bid_minus_limit_ticks"] < 0),
                        no_prior_step=sum(1 for r in rs if r["prior_steps"] == 0),
                        side_up=sum(1 for r in rs if r["side"] == "UP"))
                for g, rs in groups.items()}
    json.dump(dict(label="DESCRIPTIVE ONLY; hypothesis not tested; no thresholds", rows=rows, contrast=contrast),
              open(os.path.join(DATA, "opening_selection.json"), "w"), indent=1)

    f_ = lambda x: "NA" if x is None else ("%g" % x if isinstance(x, float) else str(x))
    print("| Window | Side @ limit | Spread (ticks) | Limit vs bid / ask / mid (ticks) | Snapshot age at insert (s) | Prior steps | Move since prev step (ticks / s) | 5 s / 15 s / 30 s move (ticks) | Own bid / ask shares | Bid share of top | Taker pair cost at insert (fee 0 / 0.11) | Quote-to-fill (s) | Mid minus limit at next 3 steps (ticks @ s after fill) | Fills | Group | Settled net |")
    print("|" + "---|" * 16)
    for r in rows:
        post = "; ".join("%s @ %s" % (f_(r["post%d_mid_minus_limit_ticks" % i]), f_(r["post%d_dt_s" % i])) for i in (1, 2, 3) if r["post%d_dt_s" % i] is not None)
        print("| %s | %s %s | %s | %s / %s / %s | %s | %d | %s / %s | %s / %s / %s | %s / %s | %s | %s / %s | %s | %s | %d | %s | %s |" % (
            r["window"], r["side"], r["limit"], f_(r["spread_ticks"]), f_(r["limit_minus_bid_ticks"]), f_(r["ask_minus_limit_ticks"]),
            f_(r["limit_minus_mid_ticks"]), f_(r["snapshot_age_at_insert_s"]), r["prior_steps"], f_(r["move_prev_step_ticks"]),
            f_(r["move_prev_step_dt_s"]), f_(r["move_5s_ticks"]), f_(r["move_15s_ticks"]), f_(r["move_30s_ticks"]),
            f_(r["own_bid_shares"]), f_(r["own_ask_shares"]), f_(r["own_bid_share_of_top"]), r["pair_cost_taker_fee0"],
            r["pair_cost_taker_fee011"], f_(r["quote_to_fill_s"]), post, r["n_fills"], r["group"], r["settled_net_usd"]))
    print()
    gs = ["NEVER_PAIRED", "PAIRED_LOSER", "PAIRED_WINNER", "ALL"]
    print("| Metric (median [min, max]) | " + " | ".join("%s (n=%d)" % (g, contrast[g]["n"]) for g in gs) + " |")
    print("|---|" + "---|" * 4)
    for m in metrics:
        print("| %s | " % m + " | ".join("NA" if not contrast[g][m] else "%g [%g, %g] (n=%d)" % (contrast[g][m]["median"], contrast[g][m]["min"], contrast[g][m]["max"], contrast[g][m]["n"]) for g in gs) + " |")
    for m in ("post1_mid_below_limit", "post1_bid_below_limit", "no_prior_step", "side_up"):
        print("| %s (count) | " % m + " | ".join(str(contrast[g][m]) for g in gs) + " |")

if __name__ == "__main__":
    main()
