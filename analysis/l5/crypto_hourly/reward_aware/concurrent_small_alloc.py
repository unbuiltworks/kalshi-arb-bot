"""Concurrent crypto at smaller risk allocations, scored with the offline allocator
(src/l5_reward_allocation_frontier.py on dev/l5-reward-allocation-frontier @ 751870605, passed as a file path).
MODELLED and partly ESTIMATED (labelled); nothing PAID. usage: concurrent_small_alloc.py <allocator.py> <out.json>"""
import sys, json, importlib.util
from decimal import Decimal as D
spec = importlib.util.spec_from_file_location("frontier", sys.argv[1]); F = importlib.util.module_from_spec(spec)
sys.modules["frontier"] = F; spec.loader.exec_module(F)
ROOM, DAILY, DRAWDOWN, CASH = D("7.39"), D("10"), D("12.96"), D("305")
# measured, keyless Stage 0 at clip 10 (29 Nov 03:16-05:35Z): share-seconds per hour of the best market
RATE10 = {"gate_on": 7.4, "gate_off": 52.0}
POOL = {"per_market": 150.0, "shared": 50.0}
# a concurrent run lives inside a sports `window:` lock (max 6 h). Window C, 30 Nov 00:00-06:00Z:
HOURS = {"2026-11-29": 5.0, "2026-11-30": 1.0}          # Eastern dates of those clock hours
SPLITS = [(D("6.50"), 1), (D("5.00"), 3), (D("3.50"), 5), (D("2.50"), 7), (D("0"), 10)]
# sports: resting two-contract bids ~ S x 0.9 / 0.94; fills kept vs 6+ bids. ESTIMATE below 6 (replay only shows no loss down to ~6).
SPORTS = {D("6.50"): (6, 1.00), D("5.00"): (4.5, 0.80), D("3.50"): (3, 0.50), D("2.50"): (2, 0.33), D("0"): (0, 0.0)}
SPORTS_REWARD_6H = 2.8      # ESTIMATE: repo's theoretical $0.47/h at clip 2 x 6 h (capacity_and_pool_ceiling.txt); not paid evidence
def row(q, gate, basis, date): return RATE10[gate] * q / 10.0 * HOURS[date] * POOL[basis] / 86400.0
out = {"limits": {"lifetime_room": str(ROOM), "daily_stop": str(DAILY), "drawdown_room": str(DRAWDOWN)}, "splits": [], "allocator": {}}
for S, q in SPLITS:
    C = D("0.70") * q
    e = {"sports_stop": str(S), "crypto_q": q, "crypto_max_loss": str(C), "sum": str(S + C), "fits_room": S + C <= ROOM, "fits_daily": S + C <= DAILY,
         "sports_resting_bids": SPORTS[S][0], "sports_fills_kept_estimate": SPORTS[S][1], "rows": {}}
    for gate in RATE10:
        for basis in POOL:
            r = {d: round(row(q, gate, basis, d), 3) for d in HOURS}
            e["rows"]["%s|%s" % (gate, basis)] = {"by_eastern_date": r, "family_total_clears_1.25": any(v >= 1.25 for v in r.values())}
        e["discriminates_%s" % gate] = row(q, gate, "shared", "2026-11-29") >= 0.03
    # expected crypto trading cost: fills x cost. Daily alts: 0-17 contracts/h modelled at 10 a side; scale with q. -1c and -3c a contract.
    fills = 6.0 * 5.0 * q / 10.0                       # ESTIMATE: 5 contracts/h at 10 a side
    e["crypto_trading_cost_estimate"] = {"contracts": fills, "at_1c": round(-0.01 * fills, 2), "at_3c": round(-0.03 * fills, 2)}
    out["splits"].append(e)
def cands(gate, basis, cost_c, floor_pays_below):
    cs = []
    for S, q in SPLITS:
        if S > 0:
            cs.append(F.Candidate("sports_window", capital=D("60"), worst_loss=S, pool=D(str(SPORTS_REWARD_6H * SPORTS[S][1])),
                                  own_score_lower=D(1), competing_score_upper=D(0), trading_net_lower=D(0), verified=True, family="sports", reward_date="2026-11-29"))
        C = D("0.70") * q
        fills = 6.0 * 5.0 * q / 10.0
        # one candidate per size: the 5 h on Eastern 29 Nov carry the row; the 1 h sliver on 30 Nov is added to it
        # (it cannot clear a floor on its own and must not be picked apart from the risk that earns it)
        r = sum(row(q, gate, basis, d) for d in HOURS)
        cs.append(F.Candidate("crypto_alt_1d", capital=D(str(0.97 * q)), worst_loss=C, pool=D(str(round(r, 6))), own_score_lower=D(1),
                              competing_score_upper=D(0), trading_net_lower=D(str(round(-cost_c * fills, 4))), verified=True,
                              family="crypto", reward_date="2026-11-29"))
    return cs
for gate in RATE10:
    for basis in POOL:
        for cost in (0.0, 0.01, 0.03):
            for label, fl, bf in (("floor_on_family_date_total", F.FLOOR, F.BUFFER), ("every_row_paid", D(0), D(0))):
                cap, risk, net, chosen = F.frontier(cands(gate, basis, cost, None), CASH, ROOM, fl, bf)
                out["allocator"]["%s|%s|cost_%s|%s" % (gate, basis, cost, label)] = {
                    "net": str(round(net, 3)), "worst_loss": str(risk), "chosen": [(c.program_period, str(c.worst_loss), str(round(c.pool, 3))) for c in chosen]}
json.dump(out, open(sys.argv[2], "w"), indent=1)
for e in out["splits"]:
    print(e["sports_stop"], e["crypto_q"], e["crypto_max_loss"], "sum", e["sum"], "bids", e["sports_resting_bids"], "fills kept", e["sports_fills_kept_estimate"],
          {k: v["by_eastern_date"] for k, v in e["rows"].items()}, "discr on/off", e["discriminates_gate_on"], e["discriminates_gate_off"], e["crypto_trading_cost_estimate"])
for k, v in out["allocator"].items(): print(k, v["net"], v["worst_loss"], v["chosen"])
