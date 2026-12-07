#!/usr/bin/env python3
"""Rebuild the per-window inventory economics of the Friday reference campaign.

Reads data/fills.csv, data/steps.csv, data/settlement.csv (see
extract_ledger.py) and writes:

  data/window_states.csv  inventory and both-outcome P&L after EVERY fill
  data/windows.csv/.json  one row per window (24)
  data/win_vs_loss.json   winner/loser group statistics
  WINDOWS.md              the 24-row summary table

Definitions (per window; a share pays $1 if its side wins, $0 otherwise):
  cost            = sum(qty * own_price) over fills, both sides
  fees            = sum of venue fees on the filled orders (all 0.0000 here)
  pnl_if_up       = qty_up   - cost - fees
  pnl_if_down     = qty_down - cost - fees
  floor           = min(pnl_if_up, pnl_if_down)   (worst case)
  winwin          = position held and floor >= 0
  floor_delta     = floor after the fill - floor before it
                    (before the first fill the floor is 0: no position)
  state_at_fill   = FLAT (no inventory), LIGHT (fill buys the side with less
                    quantity), EQUAL, HEAVY (fill adds to the larger side)

Labels: settled P&L is the venue-settled figure from settlement.csv.
pnl_if_up / pnl_if_down / floor are RECONSTRUCTED arithmetic on
venue-confirmed fills. The script asserts that the reconstructed P&L under
the settled winner equals the settled P&L in every window.
"""
from __future__ import annotations

import csv
import json
import os
import statistics
from collections import defaultdict
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
Z = D(0)


def read(name):
    with open(os.path.join(DATA, name)) as fh:
        return list(csv.DictReader(fh))


def q(x, n="0.0001"):
    return str(D(x).quantize(D(n)))


def zigzag(mids, thr=0.10):
    """Number of direction reversals of at least `thr` in a mid series."""
    if not mids:
        return 0
    n, piv, d = 0, mids[0], 0
    for m in mids[1:]:
        if d >= 0 and m >= piv:
            if d == 1:
                piv = m
            elif m - piv >= thr:
                d, piv = 1, m
        if d <= 0 and m <= piv:
            if d == -1:
                piv = m
            elif piv - m >= thr:
                d, piv = -1, m
        if d == 1 and piv - m >= thr:
            n, d, piv = n + 1, -1, m
        elif d == -1 and m - piv >= thr:
            n, d, piv = n + 1, 1, m
    return n


def main():
    fills, steps, setl = read("fills.csv"), read("steps.csv"), read("settlement.csv")
    by_f, by_s = defaultdict(list), defaultdict(list)
    for f in fills:
        by_f[f["window"]].append(f)
    for s in steps:
        by_s[s["window"]].append(s)

    states, windows = [], []
    for st in setl:
        w = st["window"]
        fs = sorted(by_f[w], key=lambda r: (float(r["t_fill_s"]), r["order_id"]))
        ss = sorted(by_s[w], key=lambda r: float(r["t_s"]))
        book = [(float(s["t_s"]), (float(s["yes_bid"]) + float(s["yes_ask"])) / 2)
                for s in ss if s["yes_bid"] and s["yes_ask"]]

        def mid_at(t, side):
            prev = [m for (ts_, m) in book if ts_ <= t]
            m = prev[-1] if prev else (book[0][1] if book else None)
            if m is None:
                return None
            return m if side == "UP" else 1 - m

        qty = {"UP": Z, "DOWN": Z}
        cost = {"UP": Z, "DOWN": Z}
        fees, floor = Z, Z
        first_ww = last_ww_lost = last_break = None
        n_imp = n_low = n_same = n_break = n_make = 0
        peak_floor, max_imb, t_two = None, Z, None
        cls_delta = defaultdict(lambda: [0, Z])
        tk_pairs = []
        for i, f in enumerate(fs, 1):
            side, o = f["side"], ("DOWN" if f["side"] == "UP" else "UP")
            x, p = D(f["qty"]), D(f["own_price"])
            if qty["UP"] == 0 and qty["DOWN"] == 0:
                cls = "FLAT"
            elif qty[side] < qty[o]:
                cls = "LIGHT"
            elif qty[side] == qty[o]:
                cls = "EQUAL"
            else:
                cls = "HEAVY"
            pair_avg = pair_marg = None
            if f["liquidity"] == "TAKER" and qty[o] > 0:
                pair_avg = cost[o] / qty[o] + p
                tk_pairs.append(pair_avg)
            was_ww = (qty["UP"] + qty["DOWN"] > 0) and floor >= 0
            qty[side] += x
            cost[side] += x * p
            fees += D(f["venue_fee"])
            tot = cost["UP"] + cost["DOWN"]
            pu, pd = qty["UP"] - tot - fees, qty["DOWN"] - tot - fees
            new = min(pu, pd)
            delta = new - floor
            ww = new >= 0
            if delta > 0:
                n_imp += 1
                move = "IMPROVED"
            elif delta < 0:
                n_low += 1
                move = "LOWERED"
            else:
                n_same += 1
                move = "UNCHANGED"
            if was_ww and not ww:
                n_break += 1
                last_ww_lost = float(f["t_fill_s"])
                last_break = (f, cls, i)
            if ww and not was_ww:
                n_make += 1
            if ww and first_ww is None:
                first_ww = float(f["t_fill_s"])
            if t_two is None and qty["UP"] > 0 and qty["DOWN"] > 0:
                t_two = float(f["t_fill_s"])
            cls_delta[cls][0] += 1
            cls_delta[cls][1] += delta
            floor = new
            peak_floor = new if peak_floor is None else max(peak_floor, new)
            max_imb = max(max_imb, abs(qty["UP"] - qty["DOWN"]))
            states.append(dict(
                window=w, seq=i, fill_utc=f["fill_utc"], t_fill_s=f["t_fill_s"], side=side,
                liquidity=f["liquidity"], qty=f["qty"], own_price=f["own_price"],
                state_at_fill=cls, qty_up=str(qty["UP"]), qty_down=str(qty["DOWN"]),
                cost_up=q(cost["UP"]), cost_down=q(cost["DOWN"]), fees=q(fees),
                total_cost=q(tot + fees), pnl_if_up=q(pu), pnl_if_down=q(pd), floor=q(new),
                winwin=int(ww), floor_delta=q(delta), floor_move=move,
                broke_winwin=int(was_ww and not ww),
                first_winwin_t_s="" if first_ww is None else "%.3f" % first_ww,
                taker_pair_cost_vs_avg_basis="" if pair_avg is None else q(pair_avg),
                order_id=f["order_id"]))

        tot = cost["UP"] + cost["DOWN"]
        pu, pd = qty["UP"] - tot - fees, qty["DOWN"] - tot - fees
        settled = D(st["settled_net_usd"])
        recon = pu if st["winner"] == "UP" else pd
        assert recon == settled, (w, recon, settled)
        f0 = fs[0]
        matched = min(qty["UP"], qty["DOWN"])
        pair_cost = (cost["UP"] / qty["UP"] + cost["DOWN"] / qty["DOWN"]) if matched > 0 else None
        heavy = "UP" if qty["UP"] > qty["DOWN"] else ("DOWN" if qty["DOWN"] > qty["UP"] else "")
        t0 = float(f0["t_fill_s"])
        m0 = mid_at(t0, f0["side"])
        m30 = mid_at(t0 + 30, f0["side"])
        later = [(m if f0["side"] == "UP" else 1 - m) for (ts_, m) in book if ts_ > t0]
        mids = [m for (_, m) in book]
        gaps = [b - a for a, b in zip([float(s["t_s"]) for s in ss][:-1], [float(s["t_s"]) for s in ss][1:])]
        whys = defaultdict(int)
        for s in ss:
            whys[s["why"]] += 1
        windows.append(dict(
            window=w, winner=st["winner"], settled_net_usd=q(settled),
            settled_source=st["settled_source"],
            result="WIN" if settled > 0 else ("LOSS" if settled < 0 else "FLAT"),
            maker_fills=sum(1 for f in fs if f["liquidity"] == "MAKER"),
            taker_fills=sum(1 for f in fs if f["liquidity"] == "TAKER"),
            qty_up=str(qty["UP"]), qty_down=str(qty["DOWN"]),
            cost_up=q(cost["UP"]), cost_down=q(cost["DOWN"]), fees=q(fees),
            total_cost=q(tot + fees), pnl_if_up=q(pu), pnl_if_down=q(pd),
            floor_end=q(min(pu, pd)), winwin_end=int(min(pu, pd) >= 0),
            first_winwin_t_s="" if first_ww is None else "%.1f" % first_ww,
            winwin_ever=int(first_ww is not None), winwin_broken_count=n_break,
            winwin_regained_count=max(n_make - 1, 0) if first_ww is not None else 0,
            last_winwin_lost_t_s="" if last_ww_lost is None else "%.1f" % last_ww_lost,
            final_break=("" if (min(pu, pd) >= 0 or last_break is None) else "%s %s@%s at %ss (%s), %d fills after" % (
                last_break[0]["side"], last_break[0]["qty"], last_break[0]["own_price"],
                last_break[0]["t_fill_s"].split(".")[0], last_break[1], len(fs) - last_break[2])),
            peak_floor=q(peak_floor), fills_improved_floor=n_imp, fills_lowered_floor=n_low,
            fills_unchanged_floor=n_same,
            first_fill_t_s="%.1f" % t0, first_fill_side=f0["side"],
            first_fill_price=f0["own_price"], first_fill_qty=f0["qty"],
            first_leg_won=int(f0["side"] == st["winner"]),
            first_two_sided_t_s="" if t_two is None else "%.1f" % t_two,
            secs_single_sided="" if t_two is None else "%.1f" % (t_two - t0),
            max_imbalance_qty=str(max_imb), end_imbalance_qty=str(abs(qty["UP"] - qty["DOWN"])),
            heavy_side_end=heavy, heavy_side_won="" if not heavy else int(heavy == st["winner"]),
            matched_qty=str(matched), pair_cost_avg="" if pair_cost is None else q(pair_cost),
            matched_profit="" if pair_cost is None else q(matched * (1 - pair_cost), "0.000001"),
            taker_notional_usd=q(sum(D(f["qty"]) * D(f["own_price"]) for f in fs if f["liquidity"] == "TAKER")),
            taker_max_notional_usd=q(max([D(f["qty"]) * D(f["own_price"]) for f in fs if f["liquidity"] == "TAKER"] or [Z])),
            taker_max_pair_cost_vs_avg_basis="" if not tk_pairs else q(max(tk_pairs)),
            first_leg_mid_at_entry="" if m0 is None else "%.3f" % m0,
            first_leg_mid_move_30s="" if m0 is None or m30 is None else "%.3f" % (m30 - m0),
            first_leg_mid_worst_after="" if not later or m0 is None else "%.3f" % (min(later) - m0),
            yes_mid_first="" if not mids else "%.3f" % mids[0],
            yes_mid_last="" if not mids else "%.3f" % mids[-1],
            yes_mid_range="" if not mids else "%.3f" % (max(mids) - min(mids)),
            reversals_10c=zigzag(mids), steps=len(ss),
            decision_gap_s="%.0f" % sum(g for g in gaps if g > 20),
            hold_heavy_steps=whys["HEAVY_SIDE_BELOW_COST"],
            hold_payoff_steps=whys["PAYOFF_NO_QUANTITY"],
            cross_steps=whys["STRADDLE_COMPLETING_CROSS"],
            floor_delta_by_state={k: [v[0], q(v[1])] for k, v in sorted(cls_delta.items())}))

    def dump(name, rows):
        with open(os.path.join(DATA, name), "w", newline="") as fh:
            wr = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), lineterminator="\n")
            wr.writeheader()
            wr.writerows(rows)

    dump("window_states.csv", states)
    dump("windows.csv", [{k: (json.dumps(v) if isinstance(v, dict) else v) for k, v in r.items()} for r in windows])

    tot = sum(D(r["settled_net_usd"]) for r in windows)
    summary = dict(
        campaign="btc5m-campaign-20261204-1505z", windows=len(windows),
        settled_net_usd=q(tot), maker_fills=sum(r["maker_fills"] for r in windows),
        taker_fills=sum(r["taker_fills"] for r in windows),
        wins=sum(r["result"] == "WIN" for r in windows),
        losses=sum(r["result"] == "LOSS" for r in windows),
        winwin_end=sum(r["winwin_end"] for r in windows),
        winwin_ever=sum(r["winwin_ever"] for r in windows),
        winwin_ever_then_lost_at_end=sum(1 for r in windows if r["winwin_ever"] and not r["winwin_end"]),
        fills_improved_floor=sum(r["fills_improved_floor"] for r in windows),
        fills_lowered_floor=sum(r["fills_lowered_floor"] for r in windows),
        fills_unchanged_floor=sum(r["fills_unchanged_floor"] for r in windows),
        fills_broke_winwin=sum(r["winwin_broken_count"] for r in windows),
        taker_max_notional_usd=str(max(D(r["taker_max_notional_usd"]) for r in windows)),
        taker_max_pair_cost_vs_avg_basis=str(max(D(r["taker_max_pair_cost_vs_avg_basis"])
                                                 for r in windows if r["taker_max_pair_cost_vs_avg_basis"])))
    agg = defaultdict(lambda: [0, Z])
    for r in windows:
        for k, v in r["floor_delta_by_state"].items():
            agg[k][0] += v[0]
            agg[k][1] += D(v[1])
    summary["floor_delta_by_state_at_fill"] = {k: {"fills": v[0], "sum_floor_delta_usd": q(v[1])} for k, v in sorted(agg.items())}
    with open(os.path.join(DATA, "windows.json"), "w") as fh:
        json.dump(dict(summary=summary, windows=windows), fh, indent=1)

    # ---- winners vs losers
    def grp(rows):
        def num(k):
            xs = [float(r[k]) for r in rows if r[k] not in ("", None)]
            if not xs:
                return None
            return dict(n=len(xs), mean=round(statistics.mean(xs), 4), median=round(statistics.median(xs), 4),
                        min=round(min(xs), 4), max=round(max(xs), 4))
        keys = ["settled_net_usd", "maker_fills", "taker_fills", "first_fill_t_s", "first_fill_price",
                "first_leg_won", "secs_single_sided", "max_imbalance_qty", "end_imbalance_qty",
                "matched_qty", "pair_cost_avg", "matched_profit", "floor_end", "peak_floor",
                "fills_improved_floor", "fills_lowered_floor", "winwin_ever", "winwin_end",
                "winwin_broken_count", "first_winwin_t_s", "first_leg_mid_move_30s",
                "first_leg_mid_worst_after", "yes_mid_range", "reversals_10c", "decision_gap_s",
                "hold_heavy_steps", "hold_payoff_steps", "cross_steps", "total_cost", "heavy_side_won"]
        out = {k: num(k) for k in keys}
        out["n_windows"] = len(rows)
        out["single_leg_only"] = sum(1 for r in rows if r["first_two_sided_t_s"] == "")
        out["windows"] = [r["window"] for r in rows]
        return out
    wl = dict(WIN=grp([r for r in windows if r["result"] == "WIN"]),
              LOSS=grp([r for r in windows if r["result"] == "LOSS"]),
              WINWIN_END=grp([r for r in windows if r["winwin_end"]]),
              NOT_WINWIN_END=grp([r for r in windows if not r["winwin_end"]]))
    with open(os.path.join(DATA, "win_vs_loss.json"), "w") as fh:
        json.dump(wl, fh, indent=1)

    # ---- WINDOWS.md
    L = ["# Friday reference campaign: 24 windows",
         "",
         "Campaign `btc5m-campaign-20261204-1505z`, commit `99e4a7bc3`. Generated by `rebuild_windows.py`",
         "from `data/fills.csv`; do not edit by hand.",
         "",
         "- **Settled** = venue settlement P&L (source column). Campaign sum: **%s** over %d windows," % (q(tot), len(windows)),
         "  %d maker fills, %d taker fills." % (summary["maker_fills"], summary["taker_fills"]),
         "- Everything else is **reconstructed** from venue-confirmed fills: `floor` is the worse of",
         "  P&L-if-UP and P&L-if-DOWN; Win-Win means floor >= 0 with a position held.",
         "- Venue fees were 0.0000 on every order, so cost including fees equals fill cost.",
         "- `first WW` = seconds into the window when Win-Win was first reached. `WW lost` = number of",
         "  fills that took the position from Win-Win to not Win-Win.",
         "- `floor +/-` = fills that raised / lowered the floor (the opening fill always lowers it from 0).",
         "",
         "| window | winner | settled | result | fills m/t | UP/DN qty | cost | if UP | if DOWN | first WW (s) | WW at end | WW lost | end floor | peak floor | floor +/- | source |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in windows:
        L.append("| %s | %s | %s | %s | %d/%d | %s/%s | %s | %s | %s | %s | %s | %d | %s | %s | %d/%d | %s |" % (
            r["window"], r["winner"], r["settled_net_usd"], r["result"], r["maker_fills"], r["taker_fills"],
            r["qty_up"], r["qty_down"], r["total_cost"], r["pnl_if_up"], r["pnl_if_down"],
            r["first_winwin_t_s"] or "never", "yes" if r["winwin_end"] else "no", r["winwin_broken_count"],
            r["floor_end"], r["peak_floor"], r["fills_improved_floor"], r["fills_lowered_floor"],
            r["settled_source"].replace("VENUE_", "")))
    L += ["",
          "## Totals",
          "",
          "- Wins %d, losses %d. Win-Win at the end: %d. Win-Win reached at some fill: %d; of those, %d were no longer Win-Win at the end." % (
              summary["wins"], summary["losses"], summary["winwin_end"], summary["winwin_ever"],
              summary["winwin_ever_then_lost_at_end"]),
          "- Fills that raised the floor: %d. Lowered it: %d. Left it unchanged: %d. Fills that broke an existing Win-Win: %d." % (
              summary["fills_improved_floor"], summary["fills_lowered_floor"],
              summary["fills_unchanged_floor"], summary["fills_broke_winwin"]),
          "- Largest taker order notional: $%s. Highest taker pair cost against the held average basis: %s." % (
              summary["taker_max_notional_usd"], summary["taker_max_pair_cost_vs_avg_basis"]),
          "",
          "Floor change by inventory state when the fill arrived (sum over all 194 fills):",
          "",
          "| state at fill | fills | sum of floor change (USD) |",
          "|---|---|---|"]
    for k, v in summary["floor_delta_by_state_at_fill"].items():
        L.append("| %s | %d | %s |" % (k, v["fills"], v["sum_floor_delta_usd"]))
    L.append("")
    with open(os.path.join(HERE, "WINDOWS.md"), "w") as fh:
        fh.write("\n".join(L))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
