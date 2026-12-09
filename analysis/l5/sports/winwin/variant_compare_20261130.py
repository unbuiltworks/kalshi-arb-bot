"""OFFLINE four-variant comparison on the identical Configuration D
observations of 30 Nov 2026 (16:30-20:28Z production tape,
analysis/l5/sports/throughput/brain_counterfactual_20261130_tape.jsonl.gz).

SIMULATED except the V1 maker fills, which are D's real venue fills.
Observations used: D's 21 real maker fills (px, qty, time), the recorded
touch (BEST_BID_QUOTE bid/ask, YES prices) per market, and the venue
settlement of every market (issue #167 final report, 1 Dec 00:08Z).

  V1 pure maker          D's real fills, held to settlement (no forced pairing)
  V2 maker + selective   V1, plus ONE taker completion of the unpaired qty at
     taker completion    the first recorded touch where held avg + opposite
                         ask + fee <= PAIR_CAP (Friday BTC5m rule, 0.90)
  V3 taker-led same-side D's fill events taken at the ASK instead of the
     accumulation        maker price (same side, same qty, same time)
  V4 combined adaptive   V1 maker entries; taker completion at <= 0.96
                         (spring pair target), else hold

Fee scenarios: venue-observed 0 (BTC5m takers 4 Dec, fee 0) and the
conservative model 0.07 * p * (1 - p) per contract on taker legs.
Rewards: PAID $0 on every campaign market (confirmed); modelled reward is
not added. Completion opportunities after 20:28Z are not observable, so
V2/V4 are LOWER bounds on completions.
"""
import gzip, json, sys
from collections import defaultdict
from decimal import Decimal as D

TAPE = sys.argv[1] if len(sys.argv) > 1 else \
    "analysis/l5/sports/throughput/brain_counterfactual_20261130_tape.jsonl.gz"
#: YES settlement (1 = YES won), from the final campaign report
SETTLE = {"aec-wta-darkho-jespon-2026-11-29": 0,
          "aec-atp-willei-dieflo-2026-11-30": 0,
          "atc-sea-lec-ata-2026-11-30-ata": 1,
          "aec-setkamecz-mylmat-mardom-2026-11-30": 1,
          "aec-atp-jesflo-patalv-2026-11-30": 0,
          "aec-atp-fedcar-fedzeb-2026-11-30": None,     # paired: either
          "aec-setkamecz-mylmat-durrom-2026-11-30": 0,
          "aec-atp-alvmez-stehai-2026-11-30": 0,
          "aec-wta-manleo-teokos-2026-11-29": 0,
          "atc-lal-esp-get-2026-11-30-get": 0}


def fee(p, model):
    return D("0") if model == "zero" else D("0.07") * p * (1 - p)


def load():
    fills, quotes, mk = [], defaultdict(list), {}
    with gzip.open(TAPE, "rt") as f:
        for l in f:
            j = json.loads(l)
            k = j.get("kind")
            if k == "FILL":
                fills.append(j)
            elif k == "BEST_BID_QUOTE" and j.get("bid") and j.get("ask"):
                quotes[j["slug"]].append((j["t"], D(j["bid"]), D(j["ask"])))
            elif k == "FILL_MARKOUT":
                mk[(j["order_id"])] = (j.get("h") or {})
    return fills, quotes, mk


def payoff(pos, cost, yes):
    if yes is None:                       # paired market: min payout
        return min(pos["YES"], pos["NO"]) - cost["YES"] - cost["NO"]
    return (pos["YES"] if yes else pos["NO"]) - cost["YES"] - cost["NO"]


def run(variant, model, fills, quotes):
    pos = defaultdict(lambda: {"YES": D(0), "NO": D(0)})
    cost = defaultdict(lambda: {"YES": D(0), "NO": D(0)})
    fees, takers = D(0), 0
    last = {}
    for fl in sorted(fills, key=lambda x: x["t"]):
        s, sd, px, q = fl["slug"], fl["side"], D(fl["px"]), D(fl["qty"])
        if variant == "V3":
            qs = [x for x in quotes[s] if x[0] <= fl["t"]]
            if qs:
                _t, b, a = qs[-1]
                px = a if sd == "YES" else 1 - b
                f_ = fee(px, model) * q
                fees += f_
                cost[s][sd] += f_
                takers += 1
        pos[s][sd] += q
        cost[s][sd] += px * q
        last[s] = fl["t"]
    cap = {"V2": D("0.90"), "V4": D("0.96")}.get(variant)
    if cap is not None:
        for s in list(pos):
            y, n = pos[s]["YES"], pos[s]["NO"]
            if y == n:
                continue
            heavy = "YES" if y > n else "NO"
            light = "NO" if heavy == "YES" else "YES"
            unp = abs(y - n)
            avg = cost[s][heavy] / pos[s][heavy]
            for t, b, a in quotes[s]:
                if t <= last[s]:
                    continue
                px = (1 - b) if light == "NO" else a
                f_ = fee(px, model)
                if avg + px + f_ <= cap:
                    pos[s][light] += unp
                    cost[s][light] += (px + f_) * unp
                    fees += f_ * unp
                    takers += 1
                    break
    out, worst, onesided = D(0), D(0), 0
    per = {}
    for s in pos:
        v = payoff(pos[s], cost[s], SETTLE[s])
        per[s] = float(round(v, 4))
        out += v
        worst = min(worst, v)
        onesided += pos[s]["YES"] != pos[s]["NO"]
    return {"settled_usd": float(round(out, 4)), "worst_market": float(
        round(worst, 4)), "one_sided_markets": onesided,
        "taker_legs": takers, "fees_usd": float(round(fees, 4)),
        "per_market": per}


def main():
    fills, quotes, mk = load()
    adv = defaultdict(list)
    for fl in fills:
        for h, v in (mk.get(fl["order_id"]) or {}).items():
            if v and v.get("markout") is not None:
                adv[h].append(v["markout"])
    res = {"adverse_selection_markout_mean_by_h_s": {
        h: round(sum(v) / len(v), 4) for h, v in sorted(adv.items())},
        "fills": len(fills), "rewards_paid_usd": 0.0,
        "rewards_modelled_usd_not_added": 0.06}
    for model in ("zero", "0.07pq"):
        for v in ("V1", "V2", "V3", "V4"):
            res["%s/%s" % (v, model)] = run(v, model, fills, quotes)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
