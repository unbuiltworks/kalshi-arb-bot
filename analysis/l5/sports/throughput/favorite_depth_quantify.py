"""How often PMUS_BEST_BID_ACQ_DEPTH would have rested a below-touch bid.

Reads engine log lines (stdin or files) and takes every BEST_BID_QUOTE row
logged in favorite mode. For the FAVOURED side (acq.favorite) refused with
bb_negative_edge it recomputes, from the row's own admission fields
(px, fair_c, fee, as, min_edge), the highest tick price that passes the
admission (fee taken at the logged rate, 0 for maker today):

    depth_px = floor_tick(fair_c - as - min_edge - fee)

and counts it as firing when 1 <= (px - depth_px) / tick <= max_ticks and
depth_px >= PX_MIN. Rows refused only by the intl guard cannot be priced
here (the intl mid is not in the row) and are counted separately.

    python3 favorite_depth_quantify.py railway.log [--tick 0.01]
        [--max-ticks 10] [--px-min 0.20]
    python3 favorite_depth_quantify.py --grid   (the 1 Dec pattern)

Offline; reads text only. SIMULATED counterfactual: a resting bid is not a
fill.
"""
import argparse
import collections
import json
import sys
from decimal import Decimal as D, ROUND_FLOOR

PRE = "PMUS_TWO_SIDED "


def depth_px(fair_c, as_, min_edge, fee, tick):
    raw = D(str(fair_c)) - D(str(as_)) - D(str(min_edge)) - D(str(fee))
    return (raw / tick).to_integral_value(rounding=ROUND_FLOOR) * tick


def rows(fh):
    for line in fh:
        i = line.find(PRE)
        if i < 0:
            continue
        try:
            r = json.loads(line[i + len(PRE):])
        except ValueError:
            continue
        if r.get("kind") == "BEST_BID_QUOTE" and r.get("acq"):
            yield r


def judge(r, tick, max_ticks, px_min):
    fav = (r.get("acq") or {}).get("favorite")
    if fav not in ("YES", "NO"):
        return "no_favorite", None
    why = (r.get("why") or {}).get(fav)
    adm = (r.get("admission") or {}).get(fav) or {}
    if (r.get("want") or {}).get(fav) is not None:
        return "touch_bid", None
    if str(why or "").startswith("intl_guard:"):
        return "guard_only_unpriced", None
    if why != "bb_negative_edge" or "fair_c" not in adm:
        return "other:%s" % why, None
    px = D(adm["px"])
    d = depth_px(adm["fair_c"], adm.get("as", "0.01"),
                 adm.get("min_edge", "0.01"), adm.get("fee", "0"), tick)
    k = int((px - d) / tick)
    if d < px_min:
        return "below_px_min", (str(px), str(d), k)
    if k > max_ticks:
        return "beyond_max_ticks", (str(px), str(d), k)
    return "would_rest", (str(px), str(d), k)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--tick", default="0.01")
    ap.add_argument("--max-ticks", type=int, default=10)
    ap.add_argument("--px-min", default="0.20")
    ap.add_argument("--grid", action="store_true")
    a = ap.parse_args()
    tick, pmin = D(a.tick), D(a.px_min)
    if a.grid:
        print("touch  fair_c  depth_px  ticks_below")
        for px in ("0.54", "0.55", "0.56", "0.57", "0.58"):
            for fc in ("0.515", "0.535", "0.555", "0.585"):
                adm = {"px": px, "fair_c": fc, "as": "0.01",
                       "min_edge": "0.01", "fee": "0"}
                net = D(fc) - D(px) - D("0.01")
                if net >= D("0.01"):
                    print("%s  %s   touch admits (net %s)" % (px, fc, net))
                    continue
                d = depth_px(fc, "0.01", "0.01", "0", tick)
                print("%s  %s   %s      %d" % (px, fc, d,
                                              int((D(px) - d) / tick)))
        return
    cnt, k_hist, ex = collections.Counter(), collections.Counter(), {}
    srcs = [open(f) for f in a.files] or [sys.stdin]
    for fh in srcs:
        for r in rows(fh):
            v, det = judge(r, tick, a.max_ticks, pmin)
            cnt[v] += 1
            if det is not None:
                k_hist[det[2]] += 1
                ex.setdefault(v, det)
    print(json.dumps({"BEST_BID_QUOTE_rows_by_outcome": dict(cnt),
                      "ticks_below_touch_hist": {str(k): n for k, n in
                                                 sorted(k_hist.items())},
                      "example_px_depth_ticks": ex,
                      "tick": str(tick), "max_ticks": a.max_ticks,
                      "label": "SIMULATED counterfactual; rows are logged "
                               "only on a change of decision, so counts "
                               "are decision changes, not passes"},
                     indent=1))


if __name__ == "__main__":
    main()
