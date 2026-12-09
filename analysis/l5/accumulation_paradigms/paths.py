#!/usr/bin/env python3
"""Part 1: per-purchase inventory paths of reference traders and of our own lanes (OFFLINE, aggregates only).

HISTORICAL observation of public wallets (another venue, Polymarket international) and of our own recorded
fills. Nothing here is realized P&L for L5 except the 'ours_*' rows, which are already-settled own fills.
Public fills do NOT reveal decision rules: every 'condition' table below is a description of when purchases
happened, an INFERENCE, never the trader's rule.

State after each purchase k in a market (sides 0/1, e.g. Up/Down or YES/NO, or outcome_index 0/1):
  C   = total acquisition cost (usdc_size, which includes any taker fee on that row)
  avg0, avg1 = average cost per share on each side
  pay0 = q0 - C (profit if side 0 wins), pay1 = q1 - C
  floor = min(pay0, pay1)          (guaranteed settlement floor; merges are cashflow-neutral to this)
  EV  = p*q0 + (1-p)*q1 - C, p = probability that side 0 wins, PROXY (see P_SOURCE)
Increment of purchase k: dFloor, dEV (both with p at the time of k), settled marginal = q_k*[side won] - cost_k,
expected marginal at the time = q_k*p_side - cost_k.
STOP counterfactual: truncate the path at the first purchase that makes floor > 0 and settle that inventory.
Inputs are local (never committed): see main().
"""
import bisect, collections, csv, gzip, json, math, os, statistics as st, sys
from datetime import datetime

P_SOURCE = {
    "btc5m_wallets": "pooled pseudo-tape: last print strictly BEFORE the purchase by any of the five BTC5m reference "
                     "wallets (bosona, momoney, almach, plypm0, bonereaper), side-0 equivalent (side-1 print q -> 1-q). "
                     "Sparse; a trade price, not a mid.",
    "rn1": "RN1's own last print strictly before the purchase on either side of the condition (side-0 equivalent); "
           "no public mid series was pulled. A trade price, not a mid.",
    "ours_btc5m": "book mid at decision (recorded with the order)",
    "ours_sports": "own last fill strictly before the purchase (no mid logged); same caveat as rn1",
}


def fills_wallet_btc5m(path, outcomes):
    W = collections.defaultdict(list)
    inc = collections.Counter()
    for line in open(path):
        x = json.loads(line)
        if x["type"] in ("MAKER_REBATE", "TAKER_REBATE", "REWARD"):
            inc[x["type"]] += x["usdc_size"]; continue
        s = x.get("slug") or ""
        if x["type"] != "TRADE" or x.get("side") != "BUY" or not s.startswith("btc-updown-5m-"):
            continue
        W[s].append(x)
    mk = []
    for s, f in W.items():
        o = outcomes.get(s)
        if not o or not o.get("closed"):
            continue
        T = int(s.rsplit("-", 1)[1]); win = 0 if o["op"][0] == "1" else 1
        buys = sorted(((x["timestamp"], 0 if x["outcome"] == "Up" else 1, x["price"], x["size"], x["usdc_size"])
                       for x in f), key=lambda r: r[0])
        mk.append(dict(id=s, t0=T, t1=T + 300, win=win, buys=buys, p=None))
    return mk, inc


def fills_rn1(path, t_min, t_max):
    C = collections.defaultdict(lambda: {"b": [], "r": []}); inc = collections.Counter()
    for line in gzip.open(path, "rt"):
        x = json.loads(line)
        if x["type"] in ("MAKER_REBATE", "TAKER_REBATE", "REWARD"):
            if t_min <= x["timestamp"] < t_max:
                inc[x["type"]] += x["usdc_size"]
            continue
        cid = x.get("condition_id")
        if x["type"] == "TRADE" and x.get("side") == "BUY" and x.get("outcome_index") in (0, 1):
            C[cid]["b"].append(x)
        elif x["type"] == "REDEEM":
            C[cid]["r"].append(x)
    mk = []; drop = collections.Counter()
    for cid, d in C.items():
        b = d["b"]
        if not b:
            continue
        ts = [x["timestamp"] for x in b]
        if min(ts) < t_min or max(ts) >= t_max:
            drop["outside_window"] += 1; continue
        sides = {x["outcome_index"] for x in b}
        red = [x for x in d["r"] if x.get("outcome_index") in (0, 1) and x["usdc_size"] > 0]
        if red:
            win = red[0]["outcome_index"]; t1 = min(x["timestamp"] for x in red)
        elif len(sides) == 1:
            win = 1 - next(iter(sides)); t1 = max(ts)   # one-sided, never redeemed: held side lost (inference)
        else:
            drop["two_sided_no_redeem"] += 1; continue
        buys = sorted(((x["timestamp"], x["outcome_index"], x["price"], x["size"], x["usdc_size"]) for x in b),
                      key=lambda r: r[0])
        mk.append(dict(id=cid, t0=buys[0][0], t1=max(t1, buys[-1][0]), win=win, buys=buys, p=None,
                       end_src="redeem" if red else "last_fill"))
    return mk, inc, drop


def fills_ours_btc5m(path):
    by = collections.defaultdict(list)
    for line in open(path):
        r = json.loads(line)
        if (r.get("filled_qty") or 0) > 0 and r["role"] in ("OPENING", "COMPLETION"):
            by[r["market"]].append(r)
    mk = []
    for m, rs in by.items():
        buys, ps, win = [], [], None
        for r in sorted(rs, key=lambda r: r["fill"]["t_in_window_s"]):
            sd = 0 if r["side"] == "UP" else 1
            if r["value_at_settlement_per_share"] > 0:
                win = sd
            elif win is None:
                win = 1 - sd
            q = r["filled_qty"]; t = r["fill"]["t_in_window_s"]
            buys.append((t, sd, r["price"], q, q * r["price"] + (r.get("fee") or 0)))
            mid = ((r.get("at_decision") or {}).get("book") or {}).get("mid")
            ps.append(None if mid is None else (mid if sd == 0 else 1 - mid))   # book is the order's side
        mk.append(dict(id=m, t0=0, t1=300, win=win, buys=buys, p=ps))
    return mk


def fills_ours_sports(path):
    by = collections.defaultdict(list)
    for r in csv.DictReader(open(path)):
        by[(r["camp"], r["slug"])].append(r)
    mk = []
    for k, rs in by.items():
        rs.sort(key=lambda r: r["t"]); buys = []; win = None
        for r in rs:
            sd = 0 if r["side"] == "YES" else 1; q = float(r["qty"]); px = float(r["px"])
            if q > 0 and r["settled_old"] not in ("", None):
                w = float(r["settled_old"]) / q + px
                if win is None:
                    win = sd if w > 0.5 else 1 - sd
            buys.append((datetime.fromisoformat(r["t"]).timestamp(), sd, px, q, q * px))
        if win is None:
            continue
        mk.append(dict(id="|".join(k), t0=buys[0][0], t1=buys[-1][0], win=win, buys=buys, p=None))
    return mk


def path(m):
    """Per-purchase states for one market."""
    q = [0.0, 0.0]; c = [0.0, 0.0]; own = []; out = []; hist = []
    span = max(m["t1"] - m["t0"], 1)
    for i, (t, sd, px, sz, usd) in enumerate(m["buys"]):
        if m["p"] is not None and m["p"][i] is not None:
            p0 = m["p"][i] if sd == 0 else 1 - m["p"][i]
        else:
            tape = m.get("tape") or own
            j = bisect.bisect_left(tape, (t, -1.0)) - 1
            p0 = tape[j][1] if j >= 0 else None
        own.append((t, px if sd == 0 else 1 - px)); own.sort()
        if p0 is None:   # no earlier print: first purchase; use its own price (expected marginal = 0 by construction)
            p0 = px if sd == 0 else 1 - px
        p0 = min(max(p0, 0.0), 1.0)
        C0 = c[0] + c[1]
        fl0 = min(q[0] - C0, q[1] - C0); ev0 = p0 * q[0] + (1 - p0) * q[1] - C0
        imb0 = (abs(q[0] - q[1]) / (q[0] + q[1])) if q[0] + q[1] else None
        heavy = None if q[0] == q[1] else (0 if q[0] > q[1] else 1)
        move = None
        prev = [pp for tt, pp in hist if t - tt >= 60]
        if prev:
            move = p0 - prev[-1]
        q[sd] += sz; c[sd] += usd; C = c[0] + c[1]
        fl = min(q[0] - C, q[1] - C); ev = p0 * q[0] + (1 - p0) * q[1] - C
        out.append(dict(t=t, frac=min(max((t - m["t0"]) / span, 0), 1), side=sd, px=px, sz=sz, usd=usd, p0=p0,
                        C=C, q0=q[0], q1=q[1], avg0=c[0] / q[0] if q[0] else None, avg1=c[1] / q[1] if q[1] else None,
                        floor=fl, dfloor=fl - fl0, ev=ev, dev=ev - ev0, floor_before=fl0, imb_before=imb0,
                        on_heavy=(heavy == sd) if heavy is not None else None,
                        move_for_side=(None if move is None else (move if sd == 0 else -move)),
                        settled_marg=sz * (1 if sd == m["win"] else 0) - usd,
                        exp_marg=sz * (p0 if sd == 0 else 1 - p0) - usd, cap_s=usd * max(m["t1"] - t, 0)))
        hist.append((t, p0))
    return out


def mean(x):
    x = [v for v in x if v is not None]
    return round(st.mean(x), 4) if x else None


def se(x):
    x = [v for v in x if v is not None]
    return round(st.stdev(x) / math.sqrt(len(x)), 4) if len(x) > 1 else None


def bucket(v, edges):
    for lo, hi in edges:
        if lo <= v < hi:
            return f"{lo}-{hi}"
    return "other"


def analyse(mk):
    R = dict(markets=len(mk))
    per = []; post = []; adds = []; traj = collections.defaultdict(lambda: collections.defaultdict(list))
    intervals = []; nf = []
    for m in mk:
        P = path(m)
        if not P:
            continue
        win = m["win"]; last = P[-1]; C = last["C"]
        net = (last["q0"] if win == 0 else last["q1"]) - C
        M = min(last["q0"], last["q1"])
        pc = (last["avg0"] + last["avg1"]) if M > 0 else None
        matched = M * (1 - pc) if M > 0 else 0.0
        # STOP at first positive floor
        k = next((i for i, s in enumerate(P) if s["floor"] > 1e-9), None)
        if k is not None:
            s = P[k]; stop_net = (s["q0"] if win == 0 else s["q1"]) - s["C"]
        else:
            stop_net = net
        nf.append(len(P)); intervals += [b["t"] - a["t"] for a, b in zip(P, P[1:])]
        per.append(dict(net=net, cost=C, matched=matched, resid=net - matched, floor=last["floor"],
                        ever_pos=k is not None, stop_net=stop_net, cap_s=sum(s["cap_s"] for s in P),
                        stop_cost=P[k]["C"] if k is not None else C, n_after=(len(P) - k - 1) if k is not None else 0,
                        ev_final=last["ev"], pair_cost=pc, both=M > 0))
        for i, s in enumerate(P):
            if i:
                adds.append(s)
            if k is not None and i > k:
                post.append(s)
        # trajectory by elapsed fraction decile
        for d in range(10):
            hi = (d + 1) / 10
            sub = [s for s in P if s["frac"] <= hi + 1e-12]
            if sub:
                s = sub[-1]; tq = s["q0"] + s["q1"]
                traj["cost_frac"][d].append(s["C"] / C if C else 0)
                traj["imbalance"][d].append(abs(s["q0"] - s["q1"]) / tq if tq else 0)
                traj["floor_pos"][d].append(1.0 if s["floor"] > 0 else 0.0)
                traj["floor_over_cost"][d].append(s["floor"] / s["C"] if s["C"] else 0)
            else:
                traj["cost_frac"][d].append(0); traj["imbalance"][d].append(0)
    n = len(per)
    if not n:
        return R
    tot = lambda k: sum(p[k] for p in per)
    R.update(
        fills_per_market_median=st.median(nf), fills_per_market_p90=sorted(nf)[int(.9 * (n - 1))],
        interval_s_median=(st.median(intervals) if intervals else None),
        interval_s_p90=(sorted(intervals)[int(.9 * (len(intervals) - 1))] if intervals else None),
        cost=round(tot("cost"), 2), net=round(tot("net"), 2), roi=round(tot("net") / tot("cost"), 4),
        net_per_market=mean([p["net"] for p in per]), net_per_market_se=se([p["net"] for p in per]),
        matched=round(tot("matched"), 2), residual=round(tot("resid"), 2),
        both_sided=round(sum(p["both"] for p in per) / n, 3),
        pair_cost_median=(round(st.median([p["pair_cost"] for p in per if p["pair_cost"]]), 4)
                          if any(p["pair_cost"] for p in per) else None),
        final_floor_pos_share=round(sum(p["floor"] > 0 for p in per) / n, 3),
        ever_floor_pos_share=round(sum(p["ever_pos"] for p in per) / n, 3),
        final_floor_mean=mean([p["floor"] for p in per]),
        capital_usd_s_per_market=mean([p["cap_s"] for p in per]),
        capital_usd_s_per_dollar_net=(round(tot("cap_s") / tot("net"), 1) if tot("net") else None),
    )
    # STOP vs CONTINUE (only markets that ever reached a positive floor differ)
    pos = [p for p in per if p["ever_pos"]]
    diff = [p["net"] - p["stop_net"] for p in pos]
    R["stop_vs_continue"] = dict(
        markets_reaching_pos_floor=len(pos),
        share_with_adds_after=round(sum(p["n_after"] > 0 for p in pos) / len(pos), 3) if pos else None,
        adds_after_median=st.median([p["n_after"] for p in pos]) if pos else None,
        cost_after_share=round(sum(p["cost"] - p["stop_cost"] for p in pos) / sum(p["cost"] for p in pos), 3)
        if pos else None,
        continue_net=round(sum(p["net"] for p in pos), 2), stop_net=round(sum(p["stop_net"] for p in pos), 2),
        continue_minus_stop_per_market=mean(diff), se=se(diff),
        all_markets_continue=round(tot("net"), 2), all_markets_stop=round(tot("stop_net"), 2),
        stop_cost=round(tot("stop_cost"), 2))
    # post-positive-floor purchases: what, where, value (descriptive; conditions are inference)
    def cell(xs):
        return dict(n=len(xs), cost=round(sum(s["usd"] for s in xs), 2),
                    settled=round(sum(s["settled_marg"] for s in xs), 2),
                    expected=round(sum(s["exp_marg"] for s in xs), 2),
                    dfloor=round(sum(s["dfloor"] for s in xs), 2),
                    raised_floor=round(sum(s["dfloor"] > 1e-9 for s in xs) / len(xs), 3) if xs else None,
                    vwap=round(sum(s["usd"] for s in xs) / sum(s["sz"] for s in xs), 4) if xs else None)
    R["post_pos_floor"] = dict(all=cell(post))
    for name, key, edges in (("time_remaining_frac", lambda s: 1 - s["frac"],
                              [(0, .1), (.1, .25), (.25, .5), (.5, .75), (.75, 1.01)]),
                             ("price", lambda s: s["px"], [(0, .1), (.1, .3), (.3, .5), (.5, .7), (.7, .9), (.9, 1.01)]),
                             ("imbalance_before", lambda s: s["imb_before"] if s["imb_before"] is not None else -1,
                              [(0, .1), (.1, .3), (.3, .6), (.6, 1.01)])):
        g = collections.defaultdict(list)
        for s in post:
            g[bucket(key(s), edges)].append(s)
        R["post_pos_floor"][name] = {k: cell(v) for k, v in sorted(g.items())}
    g = collections.defaultdict(list)
    for s in post:
        g["heavy" if s["on_heavy"] else ("light" if s["on_heavy"] is False else "balanced")].append(s)
    R["post_pos_floor"]["side"] = {k: cell(v) for k, v in g.items()}
    g = collections.defaultdict(list)
    for s in post:
        mv = s["move_for_side"]
        g["no_60s_history" if mv is None else ("side_rose" if mv > 0.005 else ("side_fell" if mv < -0.005 else "flat"))].append(s)
    R["post_pos_floor"]["move_60s_for_bought_side"] = {k: cell(v) for k, v in g.items()}
    # every non-first purchase
    R["adds_all"] = cell(adds)
    R["adds_by_effect"] = {"raised_floor": cell([s for s in adds if s["dfloor"] > 1e-9]),
                           "lowered_or_kept_floor": cell([s for s in adds if s["dfloor"] <= 1e-9])}
    R["trajectory_by_elapsed_decile"] = {k: [mean(v[d]) for d in range(10)] for k, v in traj.items()}
    return R


def main():
    S = os.environ.get("L5_PARADIGM_DATA", "/tmp/claude-0/s/528723647497/scratchpad")
    out = {"p_source": P_SOURCE, "traders": {}, "incentives_wallet_wide": {}, "drops": {}}
    oc = json.load(open(S + "/wallets/outcomes.json"))
    W = {}
    for name in ("bosona", "momoney", "almach", "plypm0"):
        W[name] = fills_wallet_btc5m(f"{S}/wallets/{name}.jsonl", oc)
    W["bonereaper"] = fills_wallet_btc5m(S + "/br_act.jsonl", json.load(open(S + "/brout/outcomes_br.json")))
    tape = collections.defaultdict(list)
    for mk, _ in W.values():
        for m in mk:
            tape[m["id"]] += [(b[0], b[2] if b[1] == 0 else 1 - b[2]) for b in m["buys"]]
    for v in tape.values():
        v.sort()
    for name, (mk, inc) in W.items():
        for m in mk:
            m["tape"] = tape[m["id"]]
        out["traders"][name + "_btc5m"] = analyse(mk); out["incentives_wallet_wide"][name] = dict(inc)
        print(name, len(mk), flush=True)
    # RN1: 2026-10-23 12:00Z .. 2026-11-19 00:00Z buys (>= 2 days left in the file to redeem)
    mk, inc, drop = fills_rn1(S + "/par/rn1/act.jsonl.gz", 1792756800, 1795046400)
    out["traders"]["rn1_sports"] = analyse(mk); out["incentives_wallet_wide"]["rn1"] = dict(inc)
    out["drops"]["rn1"] = dict(drop)
    out["traders"]["ours_btc5m_exp40"] = analyse(fills_ours_btc5m(S + "/exp40raw/rows.jsonl"))
    out["traders"]["ours_sports_c02_c0x"] = analyse(fills_ours_sports(S + "/sports_fills.csv"))
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "paths_result.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
