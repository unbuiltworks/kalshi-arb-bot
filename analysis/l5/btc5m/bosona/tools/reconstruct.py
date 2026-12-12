"""Exact per-lot reconstruction of a PUBLIC wallet's BTC up/down windows
(Polymarket international).  OFFLINE; reads raw pages saved by fetch_raw.py /
fetch_aux.py.  Everything is OBSERVED public activity of a third party except
where a column says INFERRED.

Ledger rules (fixed):
  * lots      = activity TRADE rows (BUY), chronological (timestamp, then
                file order); one row = one lot at its own price;
  * pairing   = FIFO: each new lot pairs with the OLDEST unpaired lots of the
                other side; pair cost per share = price(UP lot)+price(DOWN lot).
                No averaging, no proportional removal.  (Pairing is a
                bookkeeping choice; window net does not depend on it.)
  * merges    = MERGE rows: cash = usdc_size, removes q sets from FIFO-paired
                inventory (oldest pairs first); counted once as cash, never as
                profit;
  * settlement= gamma outcomePrices of the closed market; payout = remaining
                winning shares x 1; REDEEM rows are cross-checked, not added;
  * net       = merge cash + settlement payout - buy cost.  Fees: not present
                in activity rows (taker fees invisible) -> fee column = 'n/a'.
  * tape      = data-api /v2/trades for the condition (all traders); 'cons'
                = median UP-equivalent price over [t-10, t-1] s (DOWN trades
                mapped to 1-p).  Markout_k = cons over [t+k-5, t+k] - cons at t
                in the bought side's terms.

usage: reconstruct.py RAW_DIR WALLET_LABEL OUT_JSON [--l5 BASELINE_TXT ...]
"""
from __future__ import annotations

import glob
import json
import statistics as st
import sys
from collections import defaultdict, deque
from pathlib import Path

raw, label, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])


def load_activity():
    seen, rows = set(), []
    for f in sorted(glob.glob(str(raw / f"{label}_*_p*.json"))):
        for i, r in enumerate(json.loads(Path(f).read_text())["data"]):
            k = (r["transaction_hash"], r["type"], r.get("token_id"), r["size"], r["price"], r["timestamp"])
            if k in seen:
                continue
            seen.add(k)
            rows.append(r)
    rows.sort(key=lambda r: r["timestamp"])  # stable: keeps page order on ties
    return rows


def load_aux(slug):
    g = raw / "aux" / f"gamma_{slug}.json"
    if not g.exists():
        return None, []
    m = json.loads(g.read_text())
    if not m:
        return None, []
    m = m[0]
    oc = json.loads(m.get("outcomes") or "[]"); op = json.loads(m.get("outcomePrices") or "[]")
    win = None
    if op and len(op) == 2 and {str(x) for x in op} >= {"1", "0"}:
        win = oc[[str(x) for x in op].index("1")]
    tape, seen = [], set()
    for f in sorted(glob.glob(str(raw / "aux" / f"tape_{slug}_p*.json"))):
        for r in json.loads(Path(f).read_text())["data"]:
            k = (r["transaction_hash"], r.get("proxy_wallet"), r["token_id"], r["size"], r["price"], r["side"])
            if k in seen:
                continue
            seen.add(k)
            tape.append(r)
    tape.sort(key=lambda r: r["timestamp"])
    return {"winner": win, "fees_enabled": m.get("feesEnabled"), "start": int(slug.split("-")[-1])}, tape


def up_eq(r):
    return r["price"] if r["outcome"] == "Up" else 1 - r["price"]


def cons(tape, t0, t1):
    v = [up_eq(r) for r in tape if t0 <= r["timestamp"] <= t1]
    return st.median(v) if v else None


def window(slug, acts, meta, tape, wallet):
    lots, merges, redeems = [], [], []
    for r in acts:
        if r["type"] == "TRADE" and r["side"] == "BUY":
            lots.append({"t": r["timestamp"], "side": r["outcome"].upper(), "q": r["size"], "px": r["price"],
                         "usd": r["usdc_size"]})
        elif r["type"] == "MERGE":
            merges.append({"t": r["timestamp"], "q": r["size"], "usd": r["usdc_size"]})
        elif r["type"] == "REDEEM":
            redeems.append({"t": r["timestamp"], "q": r["size"], "usd": r["usdc_size"]})
    start = meta["start"] if meta else int(slug.split("-")[-1])
    q = {"UP": 0.0, "DOWN": 0.0}
    open_ = {"UP": deque(), "DOWN": deque()}
    pairs = []
    for i, L in enumerate(lots):
        L["t_in"] = L["t"] - start
        L["heavy_before"] = "UP" if q["UP"] > q["DOWN"] else "DOWN" if q["DOWN"] > q["UP"] else "FLAT"
        L["to_underweight"] = (L["heavy_before"] not in ("FLAT", L["side"]))
        L["role"] = ("OPEN" if i == 0 else "COMPLETE" if L["to_underweight"]
                     else "EXTEND" if L["heavy_before"] == L["side"] else "REBALANCED")
        prev_same = [x for x in lots[:i] if x["side"] == L["side"]]
        L["gap_same_s"] = L["t"] - prev_same[-1]["t"] if prev_same else None
        L["gap_any_s"] = L["t"] - lots[i - 1]["t"] if i else None
        if tape:
            c0 = cons(tape, L["t"] - 10, L["t"] - 1)
            c60 = cons(tape, L["t"] - 70, L["t"] - 55)
            own = (lambda c: None if c is None else (c if L["side"] == "UP" else 1 - c))
            L["cons"] = own(c0)
            L["move60"] = None if c0 is None or c60 is None else own(c0) - own(c60)
            for k in (5, 30):
                ck = own(cons(tape, L["t"] + k - 5, L["t"] + k))
                L[f"mk{k}"] = None if ck is None or L["cons"] is None else ck - L["px"]
        rem = L["q"]
        other = "DOWN" if L["side"] == "UP" else "UP"
        while rem > 1e-9 and open_[other]:
            o = open_[other][0]
            m = min(rem, o["rem"])
            up_px, dn_px = (L["px"], o["px"]) if L["side"] == "UP" else (o["px"], L["px"])
            pairs.append({"q": m, "cost": up_px + dn_px, "lag_s": L["t"] - o["t"], "first": o["side"],
                          "t_close": L["t"] - start})
            o["rem"] -= m; rem -= m
            if o["rem"] <= 1e-9:
                open_[other].popleft()
        if rem > 1e-9:
            open_[L["side"]].append({"side": L["side"], "px": L["px"], "t": L["t"], "rem": rem})
        q[L["side"]] += L["q"]
    cost = sum(L["usd"] for L in lots)
    merge_q = sum(m["q"] for m in merges); merge_usd = sum(m["usd"] for m in merges)
    matched = min(q.values())
    win = meta["winner"].upper() if meta and meta.get("winner") else None
    payout = None if win is None else q[win] - merge_q
    net = None if payout is None else merge_usd + payout - cost
    # matched vs residual split from the FIFO ledger itself (exact lots)
    matched_pnl = sum(p["q"] * (1 - p["cost"]) for p in pairs)
    resid_side = "UP" if q["UP"] > q["DOWN"] else "DOWN" if q["DOWN"] > q["UP"] else None
    resid_cost = sum(o["px"] * o["rem"] for s in open_ for o in open_[s])
    resid_q = sum(o["rem"] for s in open_ for o in open_[s])
    resid_pnl = None if win is None else (resid_q if resid_side == win else 0.0) - resid_cost
    tape_cov = None
    if tape:
        txs = {r["transaction_hash"] for r in tape if (r.get("proxy_wallet") or "").lower() == wallet}
        tape_cov = sum(1 for a in acts if a["type"] == "TRADE" and a["transaction_hash"] in txs) / max(1, len(lots))
    return {"slug": slug, "start": start, "lots": lots, "pairs": pairs, "n_buys": len(lots),
            "first_side": lots[0]["side"] if lots else None, "two_sided": all(q.values()),
            "q_up": q["UP"], "q_down": q["DOWN"], "cost": cost,
            "avg_up": sum(L["usd"] for L in lots if L["side"] == "UP") / q["UP"] if q["UP"] else None,
            "avg_down": sum(L["usd"] for L in lots if L["side"] == "DOWN") / q["DOWN"] if q["DOWN"] else None,
            "matched_q": matched, "merge_q": merge_q, "merge_usd": merge_usd,
            "redeem_usd_seen": sum(r["usd"] for r in redeems), "winner": win, "payout": payout, "net": net,
            "matched_pnl_fifo": matched_pnl, "resid_pnl_fifo": resid_pnl, "resid_q": resid_q,
            "resid_side": resid_side, "tape_trades": len(tape), "tape_coverage_of_lots": tape_cov,
            "fees_enabled": meta.get("fees_enabled") if meta else None}


def main():
    acts = load_activity()
    wallet = (acts[0]["proxy_wallet"] if acts else "").lower()
    byslug = defaultdict(list)
    for r in acts:
        if (r.get("slug") or "").startswith("btc-updown-5m-"):
            byslug[r["slug"]].append(r)
    slugs = sorted(Path(p).stem[6:] for p in glob.glob(str(raw / "aux" / "gamma_*.json")))
    res = []
    for s in sorted(slugs, key=lambda s: int(s.split("-")[-1])):
        meta, tape = load_aux(s)
        w = window(s, byslug.get(s, []), meta, tape, wallet)
        # opportunity baseline for 'underweight': share of TAPE buy volume (all
        # traders, after our first lot) that went to the side we were light on
        if tape and w["lots"]:
            light_vol = tot = 0.0
            qq = {"UP": 0.0, "DOWN": 0.0}; li = 0
            for r in tape:
                while li < len(w["lots"]) and w["lots"][li]["t"] <= r["timestamp"]:
                    qq[w["lots"][li]["side"]] += w["lots"][li]["q"]; li += 1
                if li == 0 or qq["UP"] == qq["DOWN"] or (r.get("proxy_wallet") or "").lower() == wallet:
                    continue
                light = "UP" if qq["UP"] < qq["DOWN"] else "DOWN"
                tot += r["size"] * r["price"]
                light_vol += r["size"] * r["price"] if r["outcome"].upper() == light else 0
            w["tape_light_share"] = light_vol / tot if tot else None
        res.append(w)
    out.write_text(json.dumps(res, indent=0, default=float))
    print("windows", len(res), "traded", sum(1 for w in res if w["n_buys"]))


if __name__ == "__main__":
    main()
