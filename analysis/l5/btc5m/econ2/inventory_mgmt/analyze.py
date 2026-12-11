"""Inventory-mgmt evidence: reconciliation, guard replay, adverse fills, taker cf."""
import csv, json, sys
from collections import defaultdict
from datetime import datetime
from decimal import Decimal as D
S = sys.argv[1]
CAP, T = D("0.96"), D("0.01")
def fl(x): return (x / T).to_integral_value(rounding="ROUND_FLOOR") * T
def ts(s): return datetime.fromisoformat(s.replace("Z", "")[:26] if s.endswith("Z") else s[:32]).timestamp() if s.endswith("Z") else datetime.fromisoformat(s).timestamp()
def pay(q, c): return {k: q[k] - c for k in q}
OUT = {}

# ---------- live (2310z-0010z): fills from report orders; book from steps
reps = json.load(open(S + "/invm/reports_parsed.json"))
recon, live = [], {}
for r in reps:
    w = r["market"][-5:]
    q, c = {"UP": D(0), "DOWN": D(0)}, D(0)
    fills = []
    for o in r["orders"]:
        fq = D(o["filled_qty"] or "0")
        if fq <= 0: continue
        ap = D(o["venue"]["avgPx"]); own = ap if o["side"] == "UP" else 1 - ap
        q[o["side"]] += fq; c += own * fq + D(o.get("venue_fees") or "0")
        fills.append({"t": ts(o["venue"]["lastTransactTime"]), "side": o["side"], "qty": fq,
                      "px": own, "maker": o.get("sent_post_only") is True})
    bs = r.get("by_strategy") or {}
    bsum = {k: sum(D(v.get("payoff_if_%s_usd" % k.lower()) or "0") for v in bs.values()) for k in ("UP", "DOWN")}
    p = pay(q, c)
    recon.append({"w": w, "orders_payoff_up": str(p["UP"]), "orders_payoff_down": str(p["DOWN"]),
                  "straddle_up": (bs.get("STRADDLE") or {}).get("payoff_if_up_usd"),
                  "straddle_down": (bs.get("STRADDLE") or {}).get("payoff_if_down_usd"),
                  "all_buckets_up": str(bsum["UP"]), "all_buckets_down": str(bsum["DOWN"]),
                  "buckets": sorted(bs), "agree_all_buckets": p["UP"] == bsum["UP"] and p["DOWN"] == bsum["DOWN"],
                  "outcome_own": (r.get("settle_recon") or {}).get("outcome_own"), "settled": r.get("settled_net_usd")})
    live[w] = {"fills": sorted(fills, key=lambda f: f["t"]), "winner": (r.get("settle_recon") or {}).get("outcome_own")}
OUT["live_reconciliation"] = recon
books = defaultdict(list)
for l in open(S + "/invm/steps.jsonl"):
    j = json.loads(l)
    try: books[j["market"][-5:]].append((ts(j["utc"] if "utc" in j and j["utc"] else j["decision_utc"]), D(j["bid"]), D(j["ask"])))
    except Exception: pass
for w in live: live[w]["book"] = sorted(books.get(w, []))

# ---------- Friday (venue-settled)
fri = defaultdict(lambda: {"fills": [], "book": []})
for r in csv.DictReader(open(S + "/fri_fills.csv")):
    fri[r["window"]]["fills"].append({"t": ts(r["fill_utc"]), "side": r["side"], "qty": D(r["qty"]),
                                      "px": D(r["own_price"]), "maker": r["liquidity"] == "MAKER"})
for r in csv.DictReader(open(S + "/fri_steps.csv")):
    try: fri[r["window"]]["book"].append((ts(r["utc"]), D(r["yes_bid"]), D(r["yes_ask"])))
    except Exception: pass
for r in csv.DictReader(open(S + "/fri_settlement.csv")):
    fri[r["window"]]["winner"] = r["winner"]; fri[r["window"]]["venue_net"] = r["settled_net_usd"]
for w in fri: fri[w]["fills"].sort(key=lambda f: f["t"]); fri[w]["book"].sort()

def own_ask(side, b): return b[2] if side == "UP" else 1 - b[1]
def own_mid(side, b): m = (b[1] + b[2]) / 2; return m if side == "UP" else 1 - m

def replay(win):
    """Sequential guard (rule a: whole-inventory light cap). A fill above the
    guard limit is re-placed at the limit and counts only if a LATER recorded
    own ask <= limit (touch rule fixed in advance); else it is removed."""
    q, c = {"UP": D(0), "DOWN": D(0)}, D(0)
    q0, c0 = {"UP": D(0), "DOWN": D(0)}, D(0)
    ev = []
    for f in win["fills"]:
        q0[f["side"]] += f["qty"]; c0 += f["px"] * f["qty"]
        s, o = f["side"], "DOWN" if f["side"] == "UP" else "UP"
        px = f["px"]
        if q[s] < q[o]:
            matched = min(q[o], q[s] + f["qty"])
            lim = fl((CAP * matched - c) / f["qty"])
            if px > lim:
                later = [b for b in win["book"] if b[0] > f["t"] and own_ask(s, b) <= lim]
                ev.append({"side": s, "qty": str(f["qty"]), "px": str(px), "lim": str(lim),
                           "pair_before": str((c + px * f["qty"]) / matched), "touched": bool(later and lim >= T)})
                if not later or lim < T: continue
                px = lim
        q[s] += f["qty"]; c += px * f["qty"]
    return pay(q0, c0), pay(q, c), ev

def summarise(corpus, settled):
    rows, tot0, tot1 = [], D(0), D(0)
    for w in sorted(corpus):
        win = corpus[w]
        if not win["fills"]: continue
        p0, p1, ev = replay(win)
        wn = win.get("winner")
        r = {"w": w, "winner": wn, "base_up": str(p0["UP"]), "base_down": str(p0["DOWN"]),
             "guard_up": str(p1["UP"]), "guard_down": str(p1["DOWN"]), "violations": ev}
        if wn in ("UP", "DOWN"):
            r["base_at_winner"], r["guard_at_winner"] = str(p0[wn]), str(p1[wn])
            tot0 += p0[wn]; tot1 += p1[wn]
        r["base_floor"], r["guard_floor"] = str(min(p0.values())), str(min(p1.values()))
        rows.append(r)
    return {"label": "SETTLED (venue winner)" if settled else "UNSETTLED: own-index outcome, not realized",
            "windows": rows, "base_total": str(tot0), "guard_total": str(tot1),
            "n_violations": sum(len(r["violations"]) for r in rows),
            "n_windows_changed": sum(1 for r in rows if r["violations"])}
OUT["replay_friday"] = summarise(fri, True)
OUT["replay_live"] = summarise(live, False)

def adverse(corpus):
    """Pre-fixed: adverse = own mid moves >= 2 ticks against the side within 10 s of a maker fill."""
    n = a = 0; byk = defaultdict(lambda: [0, 0])
    for w, win in corpus.items():
        q = {"UP": D(0), "DOWN": D(0)}
        for f in win["fills"]:
            if not f["maker"]: continue
            s, o = f["side"], "DOWN" if f["side"] == "UP" else "UP"
            kind = "COMPLETION" if q[s] < q[o] else "ADD_OR_OPEN"
            q[s] += f["qty"]
            pre = [b for b in win["book"] if b[0] <= f["t"]]
            post = [b for b in win["book"] if f["t"] < b[0] <= f["t"] + 10]
            if not pre or not post: continue
            m0 = own_mid(s, pre[-1]); bad = min(own_mid(s, b) for b in post) <= m0 - 2 * T
            n += 1; a += bad; byk[kind][0] += 1; byk[kind][1] += bad
    return {"n": n, "adverse": a, "rate": round(a / n, 3) if n else None, "by_kind": dict(byk)}
OUT["adverse_friday"], OUT["adverse_live"] = adverse(fri), adverse(live)

def taker_cf(corpus, theta):
    """For each window's guarded residual: cross the unmatched qty at the last
    recorded own ask (+ fee theta*p*(1-p)) vs hold; scored at the winner."""
    rows = []
    for w, win in corpus.items():
        if not win["fills"] or not win["book"] or win.get("winner") not in ("UP", "DOWN"): continue
        _, p1, _ = replay(win)
        # reconstruct guarded inventory from payoffs
        cst = -min(p1.values()) if False else None
        rows_ = None
        q = {"UP": D(0), "DOWN": D(0)}; c = D(0)
        for f in win["fills"]: q[f["side"]] += f["qty"]
        # use guard payoff vector directly: q_s - C
        diff = p1["UP"] - p1["DOWN"]
        if diff == 0: continue
        lt = "DOWN" if diff > 0 else "UP"; unm = abs(diff)
        b = win["book"][-1]; ask = own_ask(lt, b)
        if not (T <= ask < 1): continue
        fee = theta * ask * (1 - ask)
        after = {k: p1[k] - (ask + fee) * unm for k in p1}; after[lt] += unm
        rows.append({"w": w, "light": lt, "unm": str(unm), "ask": str(ask),
                     "hold_at_winner": str(p1[win["winner"]]), "taker_at_winner": str(after[win["winner"]]),
                     "hold_floor": str(min(p1.values())), "taker_floor": str(min(after.values()))})
    th = sum(D(r["hold_at_winner"]) for r in rows); tt = sum(D(r["taker_at_winner"]) for r in rows)
    return {"theta": str(theta), "n": len(rows), "hold_total": str(th), "taker_total": str(tt), "rows": rows}
OUT["taker_cf_friday"] = [taker_cf(fri, D("0.095")), taker_cf(fri, D("0.11"))]
OUT["taker_cf_live"] = [taker_cf(live, D("0.095")), taker_cf(live, D("0.11"))]
json.dump(OUT, open(sys.argv[2], "w"), indent=1, default=str)
for k in ("replay_friday", "replay_live"):
    v = OUT[k]; print(k, v["label"], "base", v["base_total"], "guard", v["guard_total"], "viol", v["n_violations"], "win_changed", v["n_windows_changed"])
for r in recon: print(r["w"], r["orders_payoff_up"], r["orders_payoff_down"], "| straddle", r["straddle_up"], r["straddle_down"], "| all", r["all_buckets_up"], r["all_buckets_down"], r["agree_all_buckets"], r["buckets"])
print("adv", OUT["adverse_friday"], OUT["adverse_live"])
for k in ("taker_cf_friday", "taker_cf_live"):
    for v in OUT[k]: print(k, v["theta"], v["n"], "hold", v["hold_total"], "taker", v["taker_total"])
