"""Replay-vs-live bias decomposition on the SAME windows (OFFLINE, MODELLED).

Inputs: sanitized STEP files (replay_baseline format) and a venue settlement
table (market, yes_value, settlement_pnl, ...) built from publisher
L5_LIVE_SETTLED lines (resolution_source VENUE_SETTLEMENT_PX).

Order identity: STEP.placed carries [side, px, qty, token]; STEP.fills carries
[side, qty, px, token]; STEP.cancelled carries VENUE ids, which never match the
placement tokens.  accum_ctrl/replay_eval.py pops cancels by token, so in the
baseline replay NO logged cancel is ever applied.  Here cancels are attributed
to resting live orders by a declared rule: at a step with k cancels, the k
oldest resting orders that live never filled (then oldest partially filled).

Per order the replay (whole-order fills; conservative = own ask <= px-0.01 on a
later STEP book; neutral = own ask <= px) is compared with the live fills.
Settlement value of a fill = qty * (win - px) (maker fee 0 on these windows),
so the decomposition is exact and additive.
"""
import json, sys
from collections import defaultdict
from decimal import Decimal as D

Z = D(0); T = D("0.01")


def load_venue(p):
    v = {}
    for l in open(p):
        x = l.rstrip("\n").split("\t")
        v[x[0]] = ("UP" if x[1].startswith("1") else "DOWN", D(x[2]))
    return v


def book(s):
    d = s.get("depth_at_decision") or {}
    try:
        b, a = D(str(d["bid"])), D(str(d["ask"]))
    except Exception:
        return None
    return (b, a) if Z < b < a < 1 else None


def window(ss, win):
    orders = {}            # token -> dict
    live_rest = []          # tokens in placement order, live-resting
    steps = []
    for i, s in enumerate(ss):
        for f in s.get("fills") or []:
            o = orders.get(f[3])
            if o is None:
                continue
            o["lq"] += D(str(f[1])); o["lpx"] = D(str(f[2])); o["lfill_step"] = i
        k = len(s.get("cancelled") or [])
        steps.append((i, k))
        for p in s.get("placed") or []:
            orders[p[3]] = dict(side=p[0], px=D(str(p[1])), q=D(str(p[2])), step=i,
                                lq=Z, lpx=None, cstep=None, lfill_step=None)
    # cancel attribution (needs final live fill knowledge)
    rest = []
    unattributed = 0
    for i, s in enumerate(ss):
        for tok in [t for t in rest if orders[t]["lq"] >= orders[t]["q"] and orders[t]["lfill_step"] is not None and orders[t]["lfill_step"] <= i]:
            rest.remove(tok)
        k = len(s.get("cancelled") or [])
        cand = sorted([t for t in rest if orders[t]["lq"] == 0], key=lambda t: orders[t]["step"]) + \
               sorted([t for t in rest if Z < orders[t]["lq"] < orders[t]["q"]], key=lambda t: orders[t]["step"])
        for t in cand[:k]:
            orders[t]["cstep"] = i; rest.remove(t)
        unattributed += max(0, k - len(cand))
        for p in s.get("placed") or []:
            rest.append(p[3])
    return orders, unattributed


def replay(ss, orders, model, apply_cancels):
    rest = {}; out = {}; touched = set()
    for i, s in enumerate(ss):
        bk = book(s)
        if bk is not None:
            b, a = bk
            for t, o in list(rest.items()):
                own = a if o["side"] == "UP" else 1 - b
                if own <= o["px"]:
                    touched.add(t)
                thr = o["px"] - T if model == "conservative" else o["px"]
                if own <= thr:
                    out[t] = i; del rest[t]
        if apply_cancels:
            for t in [t for t in rest if orders[t]["cstep"] == i]:
                del rest[t]
        for p in s.get("placed") or []:
            rest[p[3]] = orders[p[3]]
    return out, touched


def val(q, px, side, win):
    return q * ((1 if side == win else 0) - px)


def main(venue_p, files):
    v = load_venue(venue_p)
    G = defaultdict(lambda: Z); C = defaultdict(int); W = 0
    for f in files:
        steps = defaultdict(list)
        for l in open(f):
            lab, _, j = l.partition(" ")
            if lab == "L5_BTC5M_STEP":
                d = json.loads(j); steps[d["market"]].append(d)
        for m, ss in steps.items():
            if m not in v:
                continue
            W += 1; win = v[m][0]
            orders, un = window(ss, win)
            C["unattributed_cancels"] += un
            C["cancels"] += sum(len(s.get("cancelled") or []) for s in ss)
            live = sum((val(o["lq"], o["lpx"], o["side"], win) for o in orders.values() if o["lq"]), Z)
            G["live_tape"] += live; G["live_venue"] += v[m][1]
            for model in ("conservative", "neutral"):
                r0, _ = replay(ss, orders, model, False)
                r1, touched = replay(ss, orders, model, True)
                G[f"{model}:R0_no_cancels"] += sum((val(orders[t]["q"], orders[t]["px"], orders[t]["side"], win) for t in r0), Z)
                G[f"{model}:R1_cancels"] += sum((val(orders[t]["q"], orders[t]["px"], orders[t]["side"], win) for t in r1), Z)
                for t, o in orders.items():
                    rf = t in r1; lf = o["lq"] > 0
                    if rf and lf:
                        G[f"{model}:partial(qty whole-vs-live)"] += val(o["q"] - o["lq"], o["px"], o["side"], win)
                        C[f"{model}:both"] += 1
                        if o["lq"] < o["q"]:
                            C[f"{model}:both_partial_live"] += 1
                    elif rf:
                        key = "phantom_touched_no_live_fill(queue)"
                        G[f"{model}:{key}"] += val(o["q"], o["px"], o["side"], win); C[f"{model}:{key}"] += 1
                    elif lf:
                        key = ("missed_live_fill_touched_not_through(fill-rule)" if t in touched
                               else "missed_live_fill_never_touched_on_samples(intra-step)")
                        G[f"{model}:{key}"] += val(o["lq"], o["lpx"], o["side"], win); C[f"{model}:{key}"] += 1
    print("windows", W)
    for k in sorted(G):
        print(f"{k:70s} {G[k]:+.4f}  ({G[k]/W:+.4f}/win)")
    for k in sorted(C):
        print(f"{k:70s} {C[k]}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
