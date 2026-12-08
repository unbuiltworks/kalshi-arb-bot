"""DIAGNOSTIC (recorded books, nothing realized): why a campaign of resting
maker bids can post dozens of orders and get no fill.

For every market, every 60 s, on both sides, a hypothetical bid is rested
`d` ticks behind the best bid (d=-1 is one tick INSIDE the spread, only
when that does not cross) and left untouched for `life` seconds. It fills
under the STRICT rule (that side's ask strictly below the bid, >= 3 s after
placement). `touch` additionally reports the weaker event "ask <= bid price"
(the level was reached: an upper bound for a queue fill, not a fill).
Markout = settlement value of the bought side minus the price, cents per
contract, for the strict fills (adverse selection of what does fill).

    python3 analysis/l5/sports/accumulator_corrections/fill_rate_diagnosis.py
"""
import bisect
import json
import sys
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402

OUT = "analysis/l5/sports/accumulator_corrections/fill_rate_diagnosis_result.json"
TICK, LAT, STEP = D("0.01"), 3.0, 60.0
DEPTHS, LIVES = (-1, 0, 1, 2), (30.0, 120.0, 600.0)


def run(name):
    fr, meta = SCM.load(name)
    acc = {(d, L): [0, 0, 0, 0.0] for d in DEPTHS for L in LIVES}
    for s, frames in fr.items():
        oc = (meta.get(s) or {}).get("outcome_yes")
        if oc is None:
            continue
        fs = [f for f in frames if f["yes_ask"] > f["yes_bid"]
              and f.get("state") in (None, "MARKET_STATE_OPEN")]
        ts = [f["t"] for f in fs]
        nxt = None
        for i, f in enumerate(fs):
            if nxt is not None and f["t"] < nxt:
                continue
            nxt = f["t"] + STEP
            for side in ("YES", "NO"):
                bid = f["yes_bid"] if side == "YES" else 1 - f["yes_ask"]
                ask0 = f["yes_ask"] if side == "YES" else 1 - f["yes_bid"]
                win = D(1) if (oc == 1) == (side == "YES") else D(0)
                for d in DEPTHS:
                    px = bid - d * TICK
                    if px >= ask0 or px < D("0.05") or px > D("0.95"):
                        continue
                    j0 = bisect.bisect_left(ts, f["t"] + LAT)
                    for L in LIVES:
                        j1 = bisect.bisect_right(ts, f["t"] + L)
                        # a recording hole inside the life voids the sample
                        if j1 <= j0 or any(ts[k + 1] - ts[k] > 60
                                           for k in range(i, j1 - 1)):
                            continue
                        a = acc[(d, L)]
                        a[0] += 1
                        asks = [(g["yes_ask"] if side == "YES"
                                 else 1 - g["yes_bid"]) for g in fs[j0:j1]]
                        if min(asks) < px:
                            a[1] += 1
                            a[3] += float(win - px)
                        if min(asks) <= px:
                            a[2] += 1
    out = {}
    for (d, L), (n, k, tch, mk) in acc.items():
        p = k / n if n else 0.0
        out[f"depth{d}_life{int(L)}s"] = {
            "orders": n, "strict_fill_rate": round(p, 4),
            "touch_rate": round(tch / n, 4) if n else 0.0,
            "p_zero_fills_in_58": round((1 - p) ** 58, 4),
            "settle_markout_c_per_contract":
                round(100 * mk / k, 2) if k else None}
    return out


if __name__ == "__main__":
    res = {n: run(n) for n in ("IS_21nov", "OOS_28nov")}
    with open(OUT, "w") as fh:
        fh.write(json.dumps(res, indent=1, sort_keys=True))
    for n, r in res.items():
        for k, v in r.items():
            print(n, k, v)
