"""Extended chronological reconstruction of PUBLIC Polymarket (international)
BTC 5m up/down windows for third-party wallets, with block-bootstrap CIs, plus
the same metrics on OUR logged live fills (lane-oracle, UNVERIFIED).  OFFLINE.

usage: extended.py RAW_DIR OUT_JSON WIN_START_UNIX WIN_LAST_START_UNIX LABEL [LABEL ...] [--l5 FILE ...]

RAW_DIR holds fetch_raw.py pages (<label>_<S>_<E>_p*.json) and aux/ (fetch_aux.py:
gamma_<slug>.json, tape_<slug>_p*.json).  Ledger rules = reconstruct.py:
one activity TRADE row = one lot; FIFO pairing per lot; MERGE = cash once;
payout = remaining winning shares from gamma outcomePrices (official
resolution); REDEEM = cross-check only; SELL rows added as cash if any.
net = merge cash + sell cash + payout - buy cost.  Fees: not visible in
activity rows (usdc_size == size*price is checked); MAKER_/TAKER_REBATE rows
are wallet-wide and reported separately, never added to window P&L.
Bootstrap: hour blocks (12 consecutive window starts), B=1000, seed 7.
"""
from __future__ import annotations

import bisect
import glob
import json
import random
import statistics as st
import sys
from collections import Counter, defaultdict, deque
from pathlib import Path

args = sys.argv[1:]
l5files = []
if "--l5" in args:
    i = args.index("--l5"); l5files = args[i + 1:]; args = args[:i]
raw, out, W0, W1, labels = Path(args[0]), Path(args[1]), int(args[2]), int(args[3]), args[4:]
OPEN_BURST_S = 5


def load_activity(label):
    seen, rows = set(), []
    for f in sorted(glob.glob(str(raw / f"{label}_*_p*.json"))):
        for r in json.loads(Path(f).read_text())["data"]:
            k = (r["transaction_hash"], r["type"], r.get("token_id"), r["size"], r["price"], r["timestamp"], r.get("side"))
            if k in seen:
                continue
            seen.add(k); rows.append(r)
    rows.sort(key=lambda r: r["timestamp"])
    return rows


AUX = {}


def load_aux(slug):
    if slug in AUX:
        return AUX[slug]
    g = raw / "aux" / f"gamma_{slug}.json"
    meta, tape = None, None
    if g.exists():
        m = json.loads(g.read_text())
        if m:
            m = m[0]
            oc = json.loads(m.get("outcomes") or "[]"); op = [str(x) for x in json.loads(m.get("outcomePrices") or "[]")]
            win = oc[op.index("1")].upper() if len(op) == 2 and set(op) == {"1", "0"} else None
            meta = {"winner": win, "closed": m.get("closed"), "fees_enabled": m.get("feesEnabled"),
                    "fee_type": m.get("feeType"), "taker_base_fee": m.get("takerBaseFee"),
                    "maker_base_fee": m.get("makerBaseFee"), "rebate_bps": m.get("makerRebatesFeeShareBps"),
                    "uma": m.get("umaResolutionStatuses"), "condition": m.get("conditionId")}
            seen, rows = set(), []
            for f in sorted(glob.glob(str(raw / "aux" / f"tape_{slug}_p*.json"))):
                for r in json.loads(Path(f).read_text())["data"]:
                    k = (r["transaction_hash"], r.get("proxy_wallet"), r["token_id"], r["size"], r["price"], r["side"])
                    if k not in seen:
                        seen.add(k); rows.append(r)
            rows.sort(key=lambda r: r["timestamp"])
            tape = ([r["timestamp"] for r in rows], [r["price"] if r["outcome"] == "Up" else 1 - r["price"] for r in rows])
    AUX[slug] = (meta, tape)
    return meta, tape


def cons(tape, t0, t1):
    if not tape:
        return None
    a, b = bisect.bisect_left(tape[0], t0), bisect.bisect_right(tape[0], t1)
    return st.median(tape[1][a:b]) if b > a else None


def build_window(start, lots, merges, sells, win, tape=None):
    """lots: dicts t(s in window), side, q, px, usd. Returns window record."""
    q = {"UP": 0.0, "DOWN": 0.0}; op = {"UP": deque(), "DOWN": deque()}; pairs = []
    first_side = lots[0]["side"] if lots else None
    t_first = lots[0]["t"] if lots else None
    seen_other = False
    for i, L in enumerate(lots):
        heavy = "UP" if q["UP"] > q["DOWN"] else "DOWN" if q["DOWN"] > q["UP"] else "FLAT"
        L["role"] = "OPEN" if i == 0 else "COMPLETE" if heavy not in ("FLAT", L["side"]) else "EXTEND"
        if L["side"] != first_side:
            seen_other = True
        L["opening"] = (L["side"] == first_side and not seen_other and L["t"] - t_first < OPEN_BURST_S)
        L["replenish"] = (L["role"] == "EXTEND" and not L["opening"])
        L["won"] = (win == L["side"]) if win else None
        if tape is not None:
            own = lambda c: None if c is None else (c if L["side"] == "UP" else 1 - c)
            L["cons"] = own(cons(tape, start + L["t"] - 10, start + L["t"] - 1))
        other = "DOWN" if L["side"] == "UP" else "UP"; rem = L["q"]
        while rem > 1e-9 and op[other]:
            o = op[other][0]; m = min(rem, o["rem"])
            up, dn = (L["px"], o["px"]) if L["side"] == "UP" else (o["px"], L["px"])
            ex = ed = None
            if L.get("cons") is not None:
                ex = (1 - L["cons"]) - o["px"]; ed = L["cons"] - L["px"]
            pairs.append({"q": m, "cost": up + dn, "lag": L["t"] - o["t"], "ex": ex, "ed": ed})
            o["rem"] -= m; rem -= m
            if o["rem"] <= 1e-9:
                op[other].popleft()
        if rem > 1e-9:
            op[L["side"]].append({"px": L["px"], "t": L["t"], "rem": rem})
        q[L["side"]] += L["q"]
    cost = sum(L["usd"] for L in lots)
    mq = sum(m["q"] for m in merges); musd = sum(m["usd"] for m in merges)
    sell_usd = sum(s["usd"] for s in sells)
    rq = sum(o["rem"] for s in op for o in op[s]); rc = sum(o["rem"] * o["px"] for s in op for o in op[s])
    rside = "UP" if q["UP"] > q["DOWN"] else "DOWN" if q["DOWN"] > q["UP"] else None
    payout = None if win is None else q[win] - mq
    opp = [L for L in lots if L["side"] != first_side]
    return {"start": start, "lots": lots, "pairs": pairs, "n": len(lots), "q_up": q["UP"], "q_dn": q["DOWN"],
            "cost": cost, "merge_q": mq, "merge_usd": musd, "sell_usd": sell_usd, "winner": win,
            "net": None if win is None else musd + sell_usd + payout - cost,
            "matched_q": sum(p["q"] for p in pairs), "matched": sum(p["q"] * (1 - p["cost"]) for p in pairs),
            "matched_cost_usd": sum(p["q"] * p["cost"] for p in pairs),
            "resid_q": rq, "resid_cost": rc, "resid_side": rside,
            "resid_pay": None if win is None else (rq if rside == win else 0.0),
            "resid": None if win is None else (rq if rside == win else 0.0) - rc,
            "dual": all(q.values()), "first_side": first_side, "open_px": lots[0]["px"] if lots else None,
            "t_first": t_first, "t_comp": (opp[0]["t"] - t_first) if opp else None}


def wallet_windows(label):
    acts = load_activity(label)
    by = defaultdict(list); reb = Counter(); fee_chk = [0, 0]
    for r in acts:
        if r["type"] in ("MAKER_REBATE", "TAKER_REBATE", "REWARD"):
            reb[r["type"]] += r["usdc_size"]
        s = r.get("slug") or ""
        if s.startswith("btc-updown-5m-") and W0 <= int(s.split("-")[-1]) <= W1:
            by[s].append(r)
            if r["type"] == "TRADE":
                fee_chk[0] += 1; fee_chk[1] += abs(r["usdc_size"] - r["size"] * r["price"]) > 0.011
    res, fees, redeem_chk = [], Counter(), [0, 0]
    for s in sorted(by, key=lambda s: int(s.split("-")[-1])):
        start = int(s.split("-")[-1]); meta, tape = load_aux(s)
        rs = by[s]
        lots = [{"t": r["timestamp"] - start, "side": r["outcome"].upper(), "q": r["size"], "px": r["price"], "usd": r["usdc_size"]}
                for r in rs if r["type"] == "TRADE" and r["side"] == "BUY"]
        if not lots:
            continue
        merges = [{"q": r["size"], "usd": r["usdc_size"]} for r in rs if r["type"] == "MERGE"]
        sells = [{"usd": r["usdc_size"]} for r in rs if r["type"] == "TRADE" and r["side"] == "SELL"]
        w = build_window(start, lots, merges, sells, meta["winner"] if meta else None, tape)
        w["slug"] = s; w["tape_n"] = len(tape[0]) if tape else 0
        red = sum(r["usdc_size"] for r in rs if r["type"] == "REDEEM")
        if meta:
            fees[(meta["fees_enabled"], meta["fee_type"], meta["taker_base_fee"], meta["maker_base_fee"], meta["rebate_bps"])] += 1
        if red and w["winner"]:
            redeem_chk[0] += 1; redeem_chk[1] += abs(red - (w["q_up"] if w["winner"] == "UP" else w["q_dn"]) + w["merge_q"]) < 0.02
        res.append(w)
    return res, {"rebates_wallet_wide_usd": dict(reb), "trade_rows": fee_chk[0], "rows_usdc_ne_size_x_price": fee_chk[1],
                 "gamma_fee_fields_count": {str(k): v for k, v in fees.items()},
                 "redeem_windows": redeem_chk[0], "redeem_eq_payout": redeem_chk[1],
                 "unresolved": sum(1 for w in res if w["winner"] is None)}


def l5_windows(files):
    import datetime as dt
    res = []
    for p in files:
        steps = defaultdict(list); oc = {}
        for line in Path(p).read_text().splitlines():
            lab, _, b = line.partition(" "); r = json.loads(b)
            if lab == "L5_BTC5M_STEP":
                steps[r["market"]].append(r)
            elif lab == "L5_BTC5M_SETTLE_RECON":
                oc[r["market"]] = r.get("outcome_venue") if r.get("verified") and r.get("outcome_venue") else r.get("outcome_own")
        for m, ss in steps.items():
            if oc.get(m) not in ("UP", "DOWN"):
                continue
            lots = []
            for s in ss:
                for f in s.get("fills") or []:
                    lots.append({"t": s.get("t_in_window_s") or 0, "side": f[0], "q": float(f[1]), "px": float(f[2]),
                                 "usd": float(f[1]) * float(f[2])})
            if not lots:
                continue
            ts = m.split("-5m-")[1]  # 2026-12-11-1400z
            start = int(dt.datetime.strptime(ts, "%Y-%m-%d-%H%Mz").replace(tzinfo=dt.timezone.utc).timestamp())
            w = build_window(start, lots, [], [], oc[m]); w["slug"] = m; w["campaign"] = Path(p).stem
            res.append(w)
    return res


# ---------------- metrics ----------------
def wq(vals, qs=(0.1, 0.25, 0.5, 0.75, 0.9)):
    vals = sorted(vals); tot = sum(w for _, w in vals); out = {}
    for qn in qs:
        c = 0
        for v, w in vals:
            c += w
            if c >= qn * tot:
                out[qn] = v; break
    return out


def sdiv(a, b):
    return a / b if b else float("nan")


def metrics(S):
    M = {}
    n = len(S); M["windows"] = n
    tot = lambda k: sum(w[k] for w in S)
    M["net"] = tot("net"); M["net_per_window"] = sdiv(M["net"], n)
    M["matched"] = tot("matched"); M["resid"] = tot("resid"); M["cost"] = tot("cost"); M["roi"] = sdiv(M["net"], M["cost"])
    D = [w for w in S if w["dual"]]; O = [w for w in S if not w["dual"]]
    M["dual_n"] = len(D); M["one_n"] = len(O)
    M["dual_net"] = sum(w["net"] for w in D); M["one_net"] = sum(w["net"] for w in O)
    mq = tot("matched_q"); bq = sum(w["q_up"] + w["q_dn"] for w in S)
    M["matched_per_ct"] = sdiv(M["matched"], mq); M["matched_cost_mean"] = sdiv(tot("matched_cost_usd"), mq)
    M["matched_frac_shares"] = sdiv(2 * mq, bq); M["matched_frac_usd"] = sdiv(tot("matched_cost_usd"), M["cost"])
    M["resid_recovery"] = sdiv(tot("resid_pay"), tot("resid_cost")); M["resid_cost"] = tot("resid_cost")
    for nm, f in (("open_lot", lambda L: L["role"] == "OPEN"), ("opening_burst", lambda L: L["opening"]),
                  ("replenish", lambda L: L["replenish"]), ("complete", lambda L: L["role"] == "COMPLETE")):
        Ls = [L for w in S for L in w["lots"] if f(L)]
        q = sum(L["q"] for L in Ls)
        M[f"{nm}_settle_per_sh"] = sdiv(sum(L["q"] * ((1 if L["won"] else 0) - L["px"]) for L in Ls), q)
        M[f"{nm}_settle_usd"] = sum(L["q"] * ((1 if L["won"] else 0) - L["px"]) for L in Ls)
        M[f"{nm}_px"] = sdiv(sum(L["usd"] for L in Ls), q); M[f"{nm}_usd"] = sum(L["usd"] for L in Ls)
    M["p_complement"] = sdiv(len(D), n)
    tc = [w["t_comp"] for w in S if w["t_comp"] is not None]
    M["t_comp_median"] = st.median(tc) if tc else float("nan")
    pr = [p for w in S for p in w["pairs"]]
    M["lag_q_median"] = wq([(p["lag"], p["q"]) for p in pr])[0.5] if pr else float("nan")
    xs = [p for p in pr if p["ex"] is not None]; xq = sum(p["q"] for p in xs)
    M["excursion"] = sdiv(sum(p["q"] * p["ex"] for p in xs), xq); M["execution"] = sdiv(sum(p["q"] * p["ed"] for p in xs), xq)
    M["decomp_cov"] = sdiv(xq, mq)
    M["open_px_median"] = st.median([w["open_px"] for w in S]) if S else float("nan")
    M["cost_median"] = st.median([w["cost"] for w in S]) if S else float("nan")
    return M


def matched_dist(S):
    pr = [p for w in S for p in w["pairs"]]; tq = sum(p["q"] for p in pr)
    if not tq:
        return {}
    d = {f"p{int(k*100)}": v for k, v in wq([(p["cost"], p["q"]) for p in pr]).items()}
    d["share_le_096"] = sum(p["q"] for p in pr if p["cost"] <= 0.96) / tq
    d["share_gt_100"] = sum(p["q"] for p in pr if p["cost"] > 1.0) / tq
    d["usd_gt_100_loss"] = sum(p["q"] * (1 - p["cost"]) for p in pr if p["cost"] > 1)
    return d


BOOT_KEYS = ["net", "net_per_window", "matched", "resid", "roi", "dual_net", "one_net", "matched_per_ct", "matched_frac_shares",
             "resid_recovery", "open_lot_settle_per_sh", "opening_burst_settle_per_sh", "replenish_settle_per_sh",
             "complete_settle_per_sh", "p_complement", "t_comp_median", "excursion", "execution", "matched_cost_mean"]


def boot(S, B=1000, seed=7, block=3600):
    blocks = defaultdict(list)
    for w in S:
        blocks[w["start"] // block].append(w)
    keys = list(blocks); rng = random.Random(seed); acc = defaultdict(list)
    for _ in range(B):
        R = [w for _ in keys for w in blocks[rng.choice(keys)]]
        m = metrics(R)
        for k in BOOT_KEYS:
            if m[k] == m[k]:
                acc[k].append(m[k])
    ci = {}
    for k, v in acc.items():
        v.sort(); ci[k] = (v[int(0.025 * len(v))], v[int(0.975 * len(v)) - 1])
    return ci


def size_table(S):
    S = sorted(S, key=lambda w: w["cost"]); k = max(1, len(S) // 5); out = []
    for i in range(5):
        P = S[i * k:(i + 1) * k] if i < 4 else S[4 * k:]
        out.append({"cost_lo": P[0]["cost"], "cost_hi": P[-1]["cost"], "n": len(P), "net": sum(w["net"] for w in P),
                    "roi": sdiv(sum(w["net"] for w in P), sum(w["cost"] for w in P)),
                    "p_dual": sdiv(sum(w["dual"] for w in P), len(P))})
    return out


def open_buckets(S):
    out = []
    for lo, hi in ((0, .1), (.1, .3), (.3, .45), (.45, .55), (.55, .7), (.7, .9), (.9, 1.01)):
        Ls = [w["lots"][0] for w in S if lo <= w["open_px"] < hi]
        Ws = [w for w in S if lo <= w["open_px"] < hi]
        if Ls:
            out.append({"bucket": f"{lo:.2f}-{hi:.2f}", "windows": len(Ls), "win_rate": sum(L["won"] for L in Ls) / len(Ls),
                        "mean_px": st.mean(L["px"] for L in Ls),
                        "open_lot_edge_per_sh": sum(L["q"] * ((1 if L["won"] else 0) - L["px"]) for L in Ls) / sum(L["q"] for L in Ls),
                        "p_dual": sum(w["dual"] for w in Ws) / len(Ws), "window_net": sum(w["net"] for w in Ws)})
    return out


def grok_check(S):
    R = [w for w in S if w["resid_q"] > 1e-6]
    pos = [w["resid"] for w in R if w["resid"] > 0]; neg = [w["resid"] for w in R if w["resid"] <= 0]
    return {"resid_windows": len(R), "resid_win_n": len(pos), "resid_win_mean": sdiv(sum(pos), len(pos)),
            "resid_lose_n": len(neg), "resid_lose_mean": sdiv(sum(neg), len(neg)), "resid_total": sum(pos) + sum(neg)}


def summarize(S):
    m = metrics(S)
    return {"metrics": m, "ci95": boot(S), "matched_dist": matched_dist(S), "size": size_table(S),
            "open_buckets": open_buckets(S), "grok_resid": grok_check(S),
            "first": S[0]["slug"] if S else None, "last": S[-1]["slug"] if S else None}


def main():
    OUT = {"window_range": [W0, W1], "wallets": {}}
    WW = {}
    for lab in labels:
        S, chk = wallet_windows(lab)
        R = [w for w in S if w["winner"]]
        WW[lab] = {w["start"]: w for w in R}
        OUT["wallets"][lab] = {"checks": chk, "all": summarize(R), "last400": summarize(R[-400:]),
                               "per_window": [{k: w[k] for k in ("slug", "n", "cost", "net", "matched", "resid", "dual", "winner",
                                                                 "merge_q", "matched_q", "resid_q", "open_px", "t_comp", "tape_n")} for w in R]}
        print(lab, "windows", len(R), "net", round(sum(w["net"] for w in R), 2), flush=True)
    if len(labels) >= 2:
        a, b = labels[:2]; common = sorted(set(WW[a]) & set(WW[b]))
        OUT["overlap"] = {"windows": len(common), a: summarize([WW[a][t] for t in common]), b: summarize([WW[b][t] for t in common])}
    if l5files:
        L = l5_windows(l5files); L.sort(key=lambda w: w["start"])
        OUT["l5"] = {"all": summarize(L)}
        starts = {w["start"] for w in L}
        for lab in labels:
            Sm = [WW[lab][t] for t in sorted(starts) if t in WW[lab]]
            OUT["l5"][f"{lab}_same_windows"] = summarize(Sm)
        OUT["l5"]["same_window_l5"] = {lab: summarize([w for w in L if w["start"] in WW[lab]]) for lab in labels}
        print("l5 windows", len(L))
    out.write_text(json.dumps(OUT, indent=1, default=float))


if __name__ == "__main__":
    main()
