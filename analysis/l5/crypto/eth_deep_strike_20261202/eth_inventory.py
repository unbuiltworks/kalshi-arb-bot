"""Settlement / inventory risk of resting ETH above-day quotes (MODELED).

For each strike in the latest ladder sweep: probability that the 22:00Z fix
finishes on the losing side of each leg, from the venue's public ETH index
(hourly closes since 5 Oct): (a) empirical overlapping h-hour returns,
(b) Student-t(4) scaled to the hourly sigma. Expected loss per filled
contract = price - P(win). Fill exposure from the market's own traded volume
and the queue ahead of a touch-joining order. Correlated tail: the whole
ladder against one ETH move. Nothing here is money.

usage: eth_inventory.py DIR LADDER.jsonl OUT.json
"""
import json, math, sys, statistics as st, datetime as dt, collections
D, LAD, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
FIX = dt.datetime(2026, 12, 2, 22, 0, tzinfo=dt.timezone.utc).timestamp()
OPEN = dt.datetime(2026, 12, 1, 21, 5, tzinfo=dt.timezone.utc).timestamp()
S = json.load(open(D + "/index_closes.json"))["series"]["eth_1h_eth"]
px = [p for _, p in S]
r1 = [math.log(px[i + 1] / px[i]) for i in range(len(px) - 1)]
SIG = st.pstdev(r1)


def emp_ret(h):
    return [math.log(px[i + h] / px[i]) for i in range(len(px) - h)]


EMP = {h: sorted(emp_ret(h)) for h in range(1, 27)}


def t4_cdf(z):
    # unit-variance Student-t, nu=4: closed form cdf of t4 at x = z*sqrt(2)
    t = z * math.sqrt(2.0)
    u = t / math.sqrt(4.0 + t * t)
    return 0.5 + 0.75 * u * (1.0 - u * u / 3.0)


def p_below(dist_log, h):
    """P(log return over h hours < dist_log): (empirical, t4)."""
    h = max(1, min(26, int(round(h))))
    e = EMP[h]
    lo, hi = 0, len(e)
    while lo < hi:
        m = (lo + hi) // 2
        if e[m] < dist_log:
            lo = m + 1
        else:
            hi = m
    return lo / len(e), t4_cdf(dist_log / (SIG * math.sqrt(h)))


rows = [json.loads(l) for l in open(LAD)]
spot = [r for r in rows if r["kind"] == "index"]
books = collections.defaultdict(list)
for r in rows:
    if r["kind"] == "book" and not r.get("err"):
        books[r["strike"]].append(r)
S0 = spot[-1]["close"]
T0 = spot[-1]["t"]
H_NOW = (FIX - T0) / 3600
out = {"spot": S0, "spot_t": T0, "hours_to_fix": H_NOW, "sigma_hourly": SIG,
       "strikes": {}}
for k, bs in sorted(books.items()):
    last = bs[-1]
    bids = sorted(last["bids"], key=lambda x: -x[0])
    asks = sorted(last["asks"], key=lambda x: x[0])
    bb = bids[0][0] if bids else None
    ba = asks[0][0] if asks else None
    d = math.log(k / S0)
    pe_now, pt_now = p_below(d, H_NOW)
    # quote held over the whole window: average over hours-to-fix 1..25 at
    # the current distance (the strike is fixed, spot wanders; first order)
    pe_day = st.mean(p_below(d, h)[0] for h in range(1, 26))
    pt_day = st.mean(p_below(d, h)[1] for h in range(1, 26))
    tr = [float(b["stats"]["sharesTraded"]) for b in bs if (b.get("stats") or {}).get("sharesTraded")]
    hrs = (bs[-1]["t"] - bs[0]["t"]) / 3600
    tr_h = (tr[-1] - tr[0]) / hrs if len(tr) > 1 and hrs > 0 else None
    life_h = (bs[-1]["t"] - OPEN) / 3600
    life_rate = (tr[-1] / life_h) if tr else None
    legs = {}
    for leg, price, qahead in (("YES_bid", bb, bids[0][1] if bids else None),
                               ("NO_bid", None if ba is None else round(1 - ba, 2),
                                asks[0][1] if asks else None)):
        if price is None:
            legs[leg] = None
            continue
        # P(win) for the leg
        pw = {}
        for lab, pb in (("now_empirical", pe_now), ("now_t4", pt_now),
                        ("day_empirical", pe_day), ("day_t4", pt_day)):
            pw[lab] = (1 - pb) if leg == "YES_bid" else pb
        legs[leg] = {"price": price, "queue_ahead": qahead,
                     "p_win": pw,
                     "ev_per_filled_contract": {lab: v - price for lab, v in pw.items()},
                     "max_loss_per_contract": price}
    out["strikes"][str(k)] = {"strike": k, "dist_pct": 100 * (k / S0 - 1),
                              "best_bid": bb, "best_ask": ba,
                              "traded_per_h_sample": tr_h,
                              "lifetime_traded": tr[-1] if tr else None,
                              "lifetime_traded_per_h": life_rate,
                              "legs": legs}
# correlated tail: one ETH move against every leg that a portfolio holds.
# Portfolio P: YES legs on deep-ITM strikes (dist < -3%) and NO legs on
# deep-OTM strikes (dist > +3%), each FILLED at the current touch.
def port_loss(move, q_yes, q_no, only=None):
    """loss (+) of the filled legs if ETH moves `move` (log) to the fix"""
    ST = S0 * math.exp(move)
    loss = 0.0
    for k, s in out["strikes"].items():
        if only and int(k) not in only:
            continue
        L = s["legs"]
        if s["dist_pct"] < -3 and L.get("YES_bid"):
            p = L["YES_bid"]["price"]; q = q_yes(p)
            loss += (p * q) if ST < int(k) else -(1 - p) * q
        if s["dist_pct"] > 3 and L.get("NO_bid"):
            p = L["NO_bid"]["price"]; q = q_no(p)
            loss += (p * q) if ST >= int(k) else -(1 - p) * q
    return loss
tails = {}
for name, qf in (("existing_1c_per_leg_cap$1", lambda p: min(2, int(1 / p))),
                 ("packet_cap$7", lambda p: min(10, int(7 / p)))):
    tails[name] = {"%+.0f%%" % (100 * m): round(port_loss(math.log(1 + m), qf, qf), 2)
                   for m in (-0.15, -0.10, -0.08, -0.06, -0.04, 0.0, 0.04, 0.06, 0.08, 0.10)}
    tails[name + "_3_strikes"] = {
        "%+.0f%%" % (100 * m): round(port_loss(math.log(1 + m), qf, qf,
                                               only={1520, 1560, 1600}), 2)
        for m in (-0.15, -0.10, -0.08, -0.06, -0.04, 0.0)}
out["correlated_tail_loss_usd_by_eth_move_to_fix"] = tails
json.dump(out, open(OUT, "w"), indent=1)
print("spot %.2f  hours to fix %.2f  sigma_h %.4f" % (S0, H_NOW, SIG))
for k, s in out["strikes"].items():
    L = s["legs"]
    def f(leg):
        x = L.get(leg)
        if not x:
            return "%-48s" % "-"
        e = x["ev_per_filled_contract"]
        return "%-5s px %.2f q %8s ev(now emp/t4) %+.3f/%+.3f ev(day emp/t4) %+.3f/%+.3f" % (
            leg[:3], x["price"], x["queue_ahead"], e["now_empirical"], e["now_t4"],
            e["day_empirical"], e["day_t4"])
    print("%s %+6.1f%% tr/h %s life %s | %s | %s" % (
        k, s["dist_pct"], None if s["traded_per_h_sample"] is None else round(s["traded_per_h_sample"], 2),
        s["lifetime_traded"], f("YES_bid"), f("NO_bid")))
print(json.dumps(tails, indent=1))
