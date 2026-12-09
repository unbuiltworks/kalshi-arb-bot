"""Per-window FIRST-acquisition reconstruction for public reference wallets.

usage: reconstruct.py <scratch_dir> <n_windows> <out_prefix> <wallet_name>...

For each wallet: the most recent <n_windows> COMPLETE btc-updown-5m windows in
the capped pull (all windows, winners AND losers, no selection), processed in
chronological order. Winner from clob.polymarket.com/markets/<condition_id>
(same method as analysis/l5/competitor_0x8dxd_resolution.py).

Per window: first BUY (seconds into window, side, price, size), later
same-side and opposite-side BUYs, SELLs, and hold-to-settlement net
(winning shares + sell proceeds - buy cash). usdc_size is used as cash, which
on these rows already includes the venue fee (size*price < usdc_size).
MERGE/rewards/rebates are NOT included. Public prints only: no unfilled orders.
"""
import collections
import csv
import json
import os
import sys
import time
import urllib.request

PFX = "btc-updown-5m-"


def winner(cond, cache):
    if cond in cache:
        return cache[cond]
    w = None
    for _ in range(3):
        try:
            req = urllib.request.Request("https://clob.polymarket.com/markets/" + cond,
                                         headers={"User-Agent": "research-client"})
            d = json.load(urllib.request.urlopen(req, timeout=30))
            if d.get("closed"):
                for t in d.get("tokens") or []:
                    if t.get("winner"):
                        w = t.get("outcome")
            break
        except Exception:  # noqa: BLE001
            time.sleep(2)
    cache[cond] = w
    time.sleep(0.2)
    return w


def bucket(s):
    return "0-30s" if s < 30 else "30-120s" if s < 120 else "120-240s" if s < 240 else "240-300s+"


def main():
    d, nwin, outp, names = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4:]
    rows_out, summ = [], {}
    cache = {}
    for name in names:
        rows = [json.loads(x) for x in open(os.path.join(d, name + ".jsonl"))]
        lo, hi = min(r["timestamp"] for r in rows), max(r["timestamp"] for r in rows)
        byw = collections.defaultdict(list)
        for r in rows:
            s = r.get("slug") or ""
            if r["type"] == "TRADE" and s.startswith(PFX):
                byw[s].append(r)
        comp = sorted((int(s[len(PFX):]), s) for s in byw
                      if lo < int(s[len(PFX):]) and int(s[len(PFX):]) + 600 < hi)
        sample = comp[-nwin:]
        agg = collections.defaultdict(list)
        for start, slug in sample:
            tr = sorted(byw[slug], key=lambda r: r["timestamp"])
            buys = [r for r in tr if r["side"] == "BUY"]
            if not buys:
                continue
            w = winner(buys[0]["condition_id"], cache)
            if w is None:
                continue
            f = buys[0]
            side = f["outcome"]
            same = [r for r in buys[1:] if r["outcome"] == side]
            opp = [r for r in buys if r["outcome"] != side]
            sells = [r for r in tr if r["side"] == "SELL"]
            sh = collections.Counter()
            for r in buys:
                sh[r["outcome"]] += r["size"]
            for r in sells:
                sh[r["outcome"]] -= r["size"]
            cash = -sum(r["usdc_size"] for r in buys) + sum(r["usdc_size"] for r in sells)
            net = cash + sh[w]
            fee_ps = f["usdc_size"] / f["size"] - f["price"] if f["size"] else 0
            first_val = (1.0 if side == w else 0.0) - f["usdc_size"] / f["size"]
            rec = {
                "wallet": name, "window_start_utc": time.strftime(
                    "%Y-%m-%dT%H:%MZ", time.gmtime(start)),
                "first_t_s": f["timestamp"] - start, "first_side": side,
                "first_price": round(f["price"], 4), "first_size": round(f["size"], 2),
                "first_fee_per_share": round(fee_ps, 4),
                "first_side_won": int(side == w),
                "first_fill_settle_value_per_share": round(first_val, 4),
                "same_side_adds": len(same), "opp_side_buys": len(opp),
                "first_opp_t_s": (opp[0]["timestamp"] - start) if opp else "",
                "sells": len(sells),
                "same_side_add_mean_px": round(sum(r["price"] for r in same) / len(same), 4) if same else "",
                "shares_up": round(sh["Up"], 2), "shares_down": round(sh["Down"], 2),
                "buy_cash": round(sum(r["usdc_size"] for r in buys), 2),
                "winner": w, "hold_to_settle_net": round(net, 2),
            }
            rows_out.append(rec)
            for k in ("all", bucket(rec["first_t_s"]),
                      "px<0.5" if f["price"] < 0.5 else "px>=0.5"):
                agg[k].append(rec)
        summ[name] = {k: {
            "n": len(v),
            "first_side_win_rate": round(sum(x["first_side_won"] for x in v) / len(v), 3),
            "mean_first_price": round(sum(x["first_price"] for x in v) / len(v), 3),
            "mean_first_settle_value_ps": round(sum(x["first_fill_settle_value_per_share"] for x in v) / len(v), 4),
            "mean_same_side_adds": round(sum(x["same_side_adds"] for x in v) / len(v), 1),
            "share_windows_with_opp_buy": round(sum(1 for x in v if x["opp_side_buys"]) / len(v), 3),
            "window_net_sum": round(sum(x["hold_to_settle_net"] for x in v), 2),
            "losing_windows": sum(1 for x in v if x["hold_to_settle_net"] < 0),
        } for k, v in sorted(agg.items())}
    with open(outp + "_windows.csv", "w", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(rows_out[0]))
        wr.writeheader()
        wr.writerows(rows_out)
    json.dump(summ, open(outp + "_summary.json", "w"), indent=1)
    for n, s in summ.items():
        for k, v in s.items():
            print(n, k, v)


if __name__ == "__main__":
    main()
