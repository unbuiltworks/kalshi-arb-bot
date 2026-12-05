#!/usr/bin/env python3
"""Reference-trader sequence economics: RN1, Bonereaper (Aug and Nov samples).

usage: analyze.py <trader> <data_dir> <out_dir>
  trader in {rn1, br_nov, br_aug, br_mar}

data_dir holds the public inputs (not committed; see the report for their git
sources):
  rn1:    rn1_activity_20261022_20261121.jsonl.gz, rn1_taker_trades_20261022_20261121.jsonl.gz,
          rn1_gamma.jsonl.gz (fetch_gamma_meta.py), platform_user_pnl_all_rn1_20261121.json
  br_nov: br_activity_20261117_20261120.jsonl.gz, br_gamma.jsonl.gz,
          br_platform_user_pnl_all_20261120.json
  br_aug: data/traders/bonereaper/{raw/activity.jsonl,raw/trades_takeronly.jsonl,
          normalized/fills_in_scope.jsonl} (in the repo)

Writes <out_dir>/<trader>_result.json and <trader>_markets.csv.gz.
"""
import csv
import datetime as dt
import gzip
import json
import os
import sys
from collections import Counter, defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import seqlib as L  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def ts_iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def parse_time(s):
    if not s:
        return None
    s = s.replace(" ", "T").replace("+00", "+00:00") if "+00" in s and "+00:00" not in s else s.replace(" ", "T")
    s = s.replace("Z", "+00:00")
    try:
        return dt.datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def load_gamma(path):
    g = {}
    for l in gzip.open(path, "rt"):
        m = json.loads(l)
        try:
            toks = json.loads(m.get("clobTokenIds") or "[]")
            pxs = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
            outs = json.loads(m.get("outcomes") or "[]")
        except (ValueError, TypeError):
            continue
        m["_payout"] = dict(zip(toks, pxs))
        m["_outname"] = dict(zip(toks, outs))
        g[m["conditionId"]] = m
    return g


def activity_rows(path):
    op = gzip.open if path.endswith(".gz") else open
    for l in op(path, "rt"):
        yield json.loads(l)


# ----------------------------------------------------------------------------
# loaders -> (fills_by_cid, markets, cash_by_cid, incentives, meta)
# ----------------------------------------------------------------------------
def load_activity_trader(act_path, gamma_path, kind):
    g = load_gamma(gamma_path)
    fills = defaultdict(list)
    cash = defaultdict(lambda: {"REDEEM": 0.0, "MERGE": 0.0, "SELL": 0.0, "n_redeem": 0})
    inc = Counter()
    ts_all = []
    sells = 0
    for d in activity_rows(act_path):
        t = d.get("type")
        ts_all.append(d["timestamp"])
        if t == "TRADE":
            if d["side"] != "BUY":
                sells += 1
                cash[d["condition_id"]]["SELL"] += d["usdc_size"]
                continue
            fee = d["usdc_size"] - d["size"] * d["price"]
            fills[d["condition_id"]].append({
                "ts": d["timestamp"], "cid": d["condition_id"], "tok": d["token_id"], "px": d["price"],
                "sh": d["size"], "fee": max(0.0, fee), "taker": fee > 1e-6, "slug": d.get("slug", ""),
                "tx": d.get("transaction_hash")})
        elif t in ("REDEEM", "MERGE"):
            cash[d["condition_id"]][t] += d["usdc_size"]
            cash[d["condition_id"]]["n_redeem"] += 1
        else:
            inc[t] += d.get("usdc_size", 0.0)
    markets = {}
    for cid, fl in fills.items():
        m = g.get(cid)
        if not m:
            continue
        slug = m.get("slug") or fl[0]["slug"]
        if kind == "rn1":
            cat = slug.split("-")[0]
            sub = m.get("sportsMarketType") or "other"
            mstart = parse_time(m.get("gameStartTime"))
            mend = parse_time(m.get("closedTime"))
        else:
            parts = slug.split("-")
            cat = parts[0]
            sub = parts[2] if len(parts) > 2 else "?"
            mstart = parse_time(m.get("eventStartTime"))
            mend = parse_time(m.get("endDate"))
        markets[cid] = {"cid": cid, "slug": slug, "cat": cat, "sub": sub, "mstart": mstart, "mend": mend,
                        "payout": m["_payout"], "resolved": m.get("umaResolutionStatus") == "resolved"
                        or (m["_payout"] and set(m["_payout"].values()) <= {0.0, 1.0, 0.5}
                            and sum(m["_payout"].values()) > 0.99),
                        "closed_ts": parse_time(m.get("closedTime")), "fee_rate": (m.get("feeSchedule") or {}).get("rate")}
    meta = {"first_ts": min(ts_all), "last_ts": max(ts_all), "sell_rows": sells,
            "conditions_with_fills": len(fills), "gamma_found": len(markets)}
    return fills, markets, cash, inc, meta


def load_br_aug(era="aug"):
    base = os.path.join(REPO, "data/traders/bonereaper")
    rows = []
    for l in open(os.path.join(base, "raw/activity.jsonl")):
        rows += json.loads(l).get("payload") or []
    tko = set()
    for l in open(os.path.join(base, "raw/trades_takeronly.jsonl")):
        for r in json.loads(l).get("payload") or []:
            tko.add((r["transactionHash"], r["asset"]))
    tko_min = 1788017457  # first takerOnly row (2026-08-29T15:30:57Z)
    norm = {}
    for l in open(os.path.join(base, "normalized/fills_in_scope.jsonl")):
        d = json.loads(l)
        norm.setdefault(d["condition_id"], d)
    fills = defaultdict(list)
    cash = defaultdict(lambda: {"REDEEM": 0.0, "MERGE": 0.0, "SELL": 0.0, "n_redeem": 0})
    inc = Counter()
    ts_all = []
    agree = Counter()
    tokname = {}
    cut = 1780000000  # the capture holds a 2.5 h March slice and ~24 h of 30-31 Aug
    rows = [r for r in rows if (r["timestamp"] >= cut) == (era == "aug")]
    for r in rows:
        t = r["type"]
        ts_all.append(r["timestamp"])
        if t == "TRADE":
            if r["side"] != "BUY":
                cash[r["conditionId"]]["SELL"] += r["usdcSize"]
                continue
            fee = r["usdcSize"] - r["size"] * r["price"]
            taker = fee > 1e-6
            if r["timestamp"] >= tko_min:
                agree[(taker, (r["transactionHash"], r["asset"]) in tko)] += 1
            tokname[r["asset"]] = r["outcome"]
            fills[r["conditionId"]].append({
                "ts": r["timestamp"], "cid": r["conditionId"], "tok": r["asset"], "px": r["price"], "sh": r["size"],
                "fee": max(0.0, fee), "taker": taker, "slug": r["slug"], "tx": r["transactionHash"]})
        elif t in ("REDEEM", "MERGE"):
            cash[r["conditionId"]][t] += r["usdcSize"]
            cash[r["conditionId"]]["n_redeem"] += 1
        else:
            inc[t] += r["usdcSize"]
    markets = {}
    for cid, fl in fills.items():
        n = norm.get(cid)
        if not n or not n.get("winning_outcome"):
            continue
        win = n["winning_outcome"]
        toks = {f["tok"] for f in fl}
        payout = {tk: (1.0 if tokname.get(tk) == win else 0.0) for tk in toks}
        markets[cid] = {"cid": cid, "slug": n["market_slug"], "cat": n["asset"], "sub": f"{n['window_minutes']}m",
                        "mstart": n["window_start_ts"], "mend": n["window_end_ts"], "payout": payout, "resolved": True,
                        "closed_ts": n["window_end_ts"], "fee_rate": None}
    meta = {"first_ts": min(ts_all), "last_ts": max(ts_all), "taker_label_check": {str(k): v for k, v in agree.items()},
            "conditions_with_fills": len(fills), "gamma_found": len(markets)}
    return fills, markets, cash, inc, meta


# ----------------------------------------------------------------------------
def completeness_filter(kind, fills, markets, meta):
    keep = {}
    why = Counter()
    for cid, fl in fills.items():
        m = markets.get(cid)
        if not m:
            why["no_metadata"] += 1
            continue
        if not m["resolved"] or not m["payout"]:
            why["unresolved"] += 1
            continue
        f0 = min(f["ts"] for f in fl)
        f1 = max(f["ts"] for f in fl)
        if kind == "rn1":
            start_ok = (m["mstart"] or f0) >= parse_time("2026-10-23T12:00:00Z")
            end_ok = (m["closed_ts"] or 9e18) <= meta["last_ts"]
            if not start_ok:
                why["game_before_window"] += 1
                continue
            if not end_ok:
                why["closed_after_window"] += 1
                continue
        elif kind == "br_nov":
            if m["mstart"] is None or m["mstart"] < meta["first_ts"] or m["mend"] > meta["last_ts"]:
                why["window_not_inside_capture"] += 1
                continue
        else:  # br_aug: inside one continuous stretch, no >10 min capture hole overlapping it
            ok = False
            for a, b in meta["stretches"]:
                if m["mstart"] >= a and (m["mend"] or f1) <= b:
                    ok = True
            if not ok:
                why["window_not_inside_continuous_capture"] += 1
                continue
        keep[cid] = fl
    return keep, why


def stretches(ts, hole=600):
    ts = sorted(ts)
    out = []
    a = ts[0]
    for x, y in zip(ts, ts[1:]):
        if y - x > hole:
            out.append((a, x))
            a = y
    out.append((a, ts[-1]))
    return out


def reconcile(fl, m, c):
    """Settlement reconciliation: redemption + merge cash vs computed payout."""
    q = defaultdict(float)
    for f in fl:
        q[f["tok"]] += f["sh"]
    expect = sum(q[t] * m["payout"].get(t, 0.0) for t in q)
    got = c["REDEEM"] + c["MERGE"]
    if c["SELL"]:
        return "UNRECONCILED_SELLS", expect, got
    if expect < 0.01 and got < 0.01:
        return "RECONCILED_NO_PAYOUT", expect, got
    if c["n_redeem"] == 0:
        return "UNRECONCILED_NOT_REDEEMED", expect, got
    if abs(expect - got) <= max(0.5, 0.005 * expect):
        return "RECONCILED", expect, got
    return "UNRECONCILED_MISMATCH", expect, got


# ----------------------------------------------------------------------------
FEATURES = [
    # name, kind (A = known at the opening fill, P = path / later decision), test function
    ("open_taker", "A", lambda x: x["open_taker"] is True),
    ("open_favourite_px_gt_0.5", "A", lambda x: x["open_px"] > 0.5),
    ("open_px_ge_0.85", "A", lambda x: x["open_px"] >= 0.85),
    ("open_px_le_0.30", "A", lambda x: x["open_px"] <= 0.30),
    ("open_large_ge_stratum_median", "A", None),  # filled in below
    ("entry_early", "A", None),
    ("two_sided", "P", lambda x: x["two_sided"]),
    ("patient_second_ge_median", "P", None),
    ("extends_before_second_ge_2", "P", lambda x: x["two_sided"] and x["extends_before_second"] >= 2),
    ("first_pair_cost_lt_1", "P", lambda x: x["first_pair_cost"] is not None and x["first_pair_cost"] < 1.0),
    ("second_leg_maker", "P", lambda x: x["second_taker"] is False),
    ("any_avgdown_extend", "P", lambda x: x["avgdown_share"] > 0),
    ("maker_share_ge_0.9", "P", lambda x: (x["maker_share_usd"] or 0) >= 0.9),
    ("replenish_any", "P", lambda x: x["replenish_share"] > 0),
    ("switch_any", "P", lambda x: x["n_switch"] >= 1),
    ("size_growth_ge_stratum_median", "P", None),
    ("balanced_end_matched_ge_0.8", "P", lambda x: x["matched_frac"] >= 0.8),
]


def main():
    kind, data_dir, out_dir = sys.argv[1], sys.argv[2], sys.argv[3]
    os.makedirs(out_dir, exist_ok=True)
    L.set_seed()
    if kind == "rn1":
        fills, markets, cash, inc, meta = load_activity_trader(
            os.path.join(data_dir, "rn1_activity_20261022_20261121.jsonl.gz"),
            os.path.join(data_dir, "rn1_gamma.jsonl.gz"), "rn1")
        # taker-label cross-check against the takerOnly feed
        tko = set()
        for d in activity_rows(os.path.join(data_dir, "rn1_taker_trades_20261022_20261121.jsonl.gz")):
            tko.add((d["transaction_hash"], d["token_id"]))
        agree = Counter()
        for fl in fills.values():
            for f in fl:
                agree[(f["taker"], (f["tx"], f["tok"]) in tko)] += 1
        meta["taker_label_check"] = {str(k): v for k, v in agree.items()}
        platform = os.path.join(data_dir, "platform_user_pnl_all_rn1_20261121.json")
    elif kind == "br_nov":
        fills, markets, cash, inc, meta = load_activity_trader(
            os.path.join(data_dir, "br_activity_20261117_20261120.jsonl.gz"),
            os.path.join(data_dir, "br_gamma.jsonl.gz"), "br")
        platform = os.path.join(data_dir, "br_platform_user_pnl_all_20261120.json")
    else:
        fills, markets, cash, inc, meta = load_br_aug("aug" if kind == "br_aug" else "mar")
        allts = [f["ts"] for fl in fills.values() for f in fl]
        meta["stretches"] = stretches(allts)
        platform = os.path.join(data_dir, "br_platform_user_pnl_all_20261120.json")
    for fl in fills.values():
        fl.sort(key=lambda f: (f["ts"], f["tx"] or ""))
    keep, why = completeness_filter(kind, fills, markets, meta)
    meta["excluded"] = dict(why)
    meta["kept_markets"] = len(keep)

    # ---- per market
    rows = []
    mparts = {}
    first_ts = {}
    rec_status = Counter()
    rec_usd = defaultdict(float)
    for cid, fl in keep.items():
        m = markets[cid]
        parts = L.label_fills(fl)
        mparts[cid] = parts
        dec = L.decompose(fl, m["payout"])
        feat = L.seq_features(fl, parts, m)
        st, exp, got = reconcile(fl, m, cash[cid])
        rec_status[st] += 1
        rec_usd[st] += dec["cost"]
        feat["matched_frac"] = 2 * dec["matched"] / max(1e-9, dec["shares"]) if dec["n_tok"] >= 2 else 0.0
        first_ts[cid] = fl[0]["ts"]
        r = {"cid": cid, "slug": m["slug"], "cat": m["cat"], "sub": m["sub"], "first_ts": fl[0]["ts"],
             "rec": st, "redeem_cash": got, "expected_payout": exp, "merge_cash": cash[cid]["MERGE"]}
        r.update(dec)
        r.update(feat)
        rows.append(r)
    split_ts = float(np.median([r["first_ts"] for r in rows]))
    for r in rows:
        r["half"] = "H1" if r["first_ts"] < split_ts else "H2"
        r["stratum"] = f"{r['cat']}|{r['sub']}"

    # ---- stratum-relative features
    by_s = defaultdict(list)
    for r in rows:
        by_s[r["stratum"]].append(r)
    for s, rs in by_s.items():
        med_open = np.median([x["open_usd"] for x in rs])
        med_growth = np.median([x["size_growth"] for x in rs])
        sec = [x["t_second_s"] for x in rs if x["t_second_s"] is not None]
        med_sec = np.median(sec) if sec else None
        for x in rs:
            x["open_large_ge_stratum_median"] = x["open_usd"] >= med_open
            x["size_growth_ge_stratum_median"] = x["size_growth"] >= med_growth
            x["patient_second_ge_median"] = (x["t_second_s"] is not None and med_sec is not None
                                             and x["t_second_s"] >= med_sec)
            if kind == "rn1":
                x["entry_early"] = x["entry_rel_s"] is not None and x["entry_rel_s"] < 0  # pregame
            else:
                x["entry_early"] = x["entry_rel_s"] is not None and x["entry_rel_s"] < 60

    res = {"trader": kind, "meta": {k: v for k, v in meta.items() if k != "stretches"},
           "stretches": [[ts_iso(a), ts_iso(b)] for a, b in meta.get("stretches", [])],
           "split_ts": ts_iso(split_ts)}

    # ---- money decomposition (kept strictly separate)
    tot = lambda k, rs=rows: float(sum(r[k] for r in rs))  # noqa: E731
    rec_rows = [r for r in rows if r["rec"].startswith("RECONCILED")]
    res["reconciliation"] = {"markets_by_status": dict(rec_status), "cost_by_status": dict(rec_usd)}
    dec = {
        "markets": len(rows), "cost_usd": tot("cost"), "payout_usd": tot("payout"), "net_usd": tot("net"),
        "matched_pair_pnl": tot("matched_pnl"), "residual_pnl": tot("residual_pnl"), "fees": -tot("fees"),
        "sells_before_settlement": float(sum(cash[r["cid"]]["SELL"] for r in rows)),
        "merge_cash": float(sum(r["merge_cash"] for r in rows)),
        "redeem_cash": float(sum(r["redeem_cash"] for r in rows)) - float(sum(r["merge_cash"] for r in rows)),
        "matched_shares": tot("matched"), "residual_shares": float(sum(abs(r["residual"]) for r in rows)),
    }
    dec["avg_pair_cost_matched"] = (sum(r["pair_cost"] * r["matched"] for r in rows if r["pair_cost"]) /
                                    max(1e-9, dec["matched_shares"]))
    dec["reconciled_subset"] = {"markets": len(rec_rows), "net_usd": tot("net", rec_rows),
                                "matched_pair_pnl": tot("matched_pnl", rec_rows),
                                "residual_pnl": tot("residual_pnl", rec_rows), "fees": -tot("fees", rec_rows),
                                "cost_usd": tot("cost", rec_rows)}
    # CIs over markets
    for k in ("net", "matched_pnl", "residual_pnl"):
        dec[k + "_ci95"] = L.boot_sum([r[k] for r in rows])[1:]
    for h in ("H1", "H2"):
        hr = [r for r in rows if r["half"] == h]
        dec[h] = {"markets": len(hr), "cost": tot("cost", hr), "net": tot("net", hr),
                  "matched_pnl": tot("matched_pnl", hr), "residual_pnl": tot("residual_pnl", hr),
                  "fees": -tot("fees", hr)}
    two = [r for r in rows if r["n_tok"] >= 2]
    dec["residual_won_share_two_sided"] = float(np.mean([r["residual_won"] for r in two])) if two else None
    dec["incentives_in_activity"] = dict(inc)
    res["decomposition"] = dec

    # ---- platform series for the same span (venue's own accounting)
    if os.path.exists(platform):
        pts = json.load(open(platform))["data"]["points"]
        lo = min(r["first_ts"] for r in rows)
        hi = meta["last_ts"]
        a = max([p for p in pts if p["timestamp"] <= lo], key=lambda p: p["timestamp"], default=None)
        b = max([p for p in pts if p["timestamp"] <= hi], key=lambda p: p["timestamp"], default=None)
        if a and b and b["timestamp"] > a["timestamp"]:
            res["platform_span"] = {"from": ts_iso(a["timestamp"]), "to": ts_iso(b["timestamp"])}
            for k in ("realized_market_pnl", "fees_paid", "fees", "fees_refunded", "maker_rebate", "taker_rebate",
                      "reward_income", "referral_income", "trade_pnl", "volume_usdc", "settled_pnl"):
                if a.get(k) is not None and b.get(k) is not None:
                    res["platform_span"][k] = b[k] - a[k]

    # ---- market mix and timing
    mix = defaultdict(lambda: [0, 0.0, 0.0])
    for r in rows:
        x = mix[r["stratum"]]
        x[0] += 1
        x[1] += r["cost"]
        x[2] += r["net"]
    res["mix"] = sorted([{"stratum": k, "markets": v[0], "cost": v[1], "net": v[2],
                          "ret": v[2] / max(1e-9, v[1])} for k, v in mix.items()], key=lambda x: -x["cost"])[:25]

    def q(vals, ps=(10, 50, 90)):
        v = [x for x in vals if x is not None]
        return {f"p{p}": float(np.percentile(v, p)) for p in ps} if v else None
    allf = [f for cid in keep for f in keep[cid]]
    rel = []
    for cid, fl in keep.items():
        m = markets[cid]
        if m["mstart"]:
            rel += [(f["ts"] - m["mstart"], f["sh"] * f["px"]) for f in fl]
    rel_arr = np.array(rel) if rel else np.zeros((0, 2))
    timing = {
        "entry_rel_s": q([r["entry_rel_s"] for r in rows]),
        "exit_before_end_s": q([r["exit_rel_end_s"] for r in rows]),
        "duration_s": q([r["duration_s"] for r in rows]),
        "fills_per_market": q([r["n_fills"] for r in rows]),
        "market_cost_usd": q([r["cost"] for r in rows]),
        "fill_usd": q([f["sh"] * f["px"] for f in allf]),
        "median_gap_s": q([r["median_gap_s"] for r in rows]),
        "t_second_s": q([r["t_second_s"] for r in rows]),
        "two_sided_share": float(np.mean([r["two_sided"] for r in rows])),
        "taker_share_usd": float(sum(f["sh"] * f["px"] for f in allf if f["taker"]) /
                                 sum(f["sh"] * f["px"] for f in allf)),
        "usd_share_after_market_start": float(rel_arr[rel_arr[:, 0] >= 0, 1].sum() / max(1e-9, rel_arr[:, 1].sum()))
        if len(rel_arr) else None,
        "replenish_share_of_fills": float(np.mean([r["replenish_share"] for r in rows])),
    }
    if kind != "rn1":
        bins = [0, 60, 120, 180, 240, 300, 900, 3600, 1e9]
        h = np.histogram(rel_arr[:, 0], bins=bins, weights=rel_arr[:, 1])[0] if len(rel_arr) else []
        timing["usd_by_seconds_from_window_start"] = {f"{bins[i]}-{bins[i+1]}": float(h[i] / max(1e-9, sum(h)))
                                                      for i in range(len(h))}
    else:
        bins = [-1e9, -3600, 0, 1800, 3600, 7200, 1e9]
        h = np.histogram(rel_arr[:, 0], bins=bins, weights=rel_arr[:, 1])[0] if len(rel_arr) else []
        timing["usd_by_seconds_from_game_start"] = {f"{bins[i]:.0f}..{bins[i+1]:.0f}": float(h[i] / max(1e-9, sum(h)))
                                                    for i in range(len(h))}
    res["timing"] = timing

    # ---- action x role settled value (fill-level, additive)
    payouts = {cid: markets[cid]["payout"] for cid in keep}
    res["actions"] = L.action_table(mparts, payouts, split_ts, first_ts)
    # by price band, imbalance-up vs down
    band_tab = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    for cid, parts in mparts.items():
        pay = payouts[cid]
        hh = "H1" if first_ts[cid] < split_ts else "H2"
        for f, l, s in parts:
            b = min(9, int(f["px"] * 10))
            grp = "IMB_UP" if l in L.IMB_UP else "IMB_DOWN"
            role = "taker" if f["taker"] else "maker"
            v = s * (pay.get(f["tok"], 0) - f["px"]) - f["fee"] * s / f["sh"]
            for key in ((grp, role, b, hh), (grp, role, b, "ALL")):
                band_tab[key][cid][0] += v
                band_tab[key][cid][1] += s
    bt = []
    for (grp, role, b, hh), d in sorted(band_tab.items()):
        if hh != "ALL":
            continue
        arr = np.array(list(d.values()))
        est, lo, hi = L.boot_ratio(arr[:, 0], arr[:, 1])
        h1 = band_tab.get((grp, role, b, "H1"), {})
        h2 = band_tab.get((grp, role, b, "H2"), {})
        c = lambda dd: (100 * sum(v[0] for v in dd.values()) / sum(v[1] for v in dd.values())  # noqa: E731
                        if dd and sum(v[1] for v in dd.values()) > 0 else None)
        bt.append({"group": grp, "role": role, "band": f"{b/10:.1f}-{(b+1)/10:.1f}", "markets": len(arr),
                   "shares": float(arr[:, 1].sum()), "value_usd": float(arr[:, 0].sum()),
                   "c_per_share": est * 100 if est is not None else None,
                   "ci_lo": lo * 100 if lo is not None else None, "ci_hi": hi * 100 if hi is not None else None,
                   "H1_c": c(h1), "H2_c": c(h2)})
    res["bands"] = bt

    # by phase of the market's life (sports: vs game start; crypto: seconds into the window)
    def phase(f, m):
        if not m.get("mstart"):
            return "unknown"
        x = f["ts"] - m["mstart"]
        if kind == "rn1":
            return ("a_pregame>1h" if x < -3600 else "b_pregame<1h" if x < 0 else "c_ingame<30m" if x < 1800
                    else "d_ingame30-90m" if x < 5400 else "e_ingame>90m")
        dur = (m["mend"] - m["mstart"]) if m.get("mend") else 300
        fr = x / max(1, dur)
        return "a_before" if fr < 0 else "b_q1" if fr < 0.25 else "c_q2" if fr < 0.5 else "d_q3" if fr < 0.75 else "e_q4"
    ph = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0.0, 0.0]))
    for cid, parts in mparts.items():
        pay = payouts[cid]
        m = markets[cid]
        hh = first_ts[cid] < split_ts
        for f, l, s in parts:
            grp = "IMB_UP" if l in L.IMB_UP else "IMB_DOWN"
            role = "taker" if f["taker"] else "maker"
            v = s * (pay.get(f["tok"], 0) - f["px"]) - f["fee"] * s / f["sh"]
            x = ph[(grp, role, phase(f, m))][cid]
            x[0] += v
            x[1] += s
            x[2] += v if hh else 0.0
            x[3] += s if hh else 0.0
    pt = []
    for (grp, role, p_), d in sorted(ph.items()):
        arr = np.array(list(d.values()))
        est, lo, hi = L.boot_ratio(arr[:, 0], arr[:, 1])
        s1, s2 = arr[:, 3].sum(), arr[:, 1].sum() - arr[:, 3].sum()
        pt.append({"group": grp, "role": role, "phase": p_, "markets": len(arr), "shares": float(arr[:, 1].sum()),
                   "value_usd": float(arr[:, 0].sum()), "c_per_share": est * 100 if est is not None else None,
                   "ci_lo": lo * 100 if lo is not None else None, "ci_hi": hi * 100 if hi is not None else None,
                   "H1_c": 100 * arr[:, 2].sum() / s1 if s1 else None,
                   "H2_c": 100 * (arr[:, 0].sum() - arr[:, 2].sum()) / s2 if s2 else None})
    res["phases"] = pt

    # ---- winners vs losers: features, time split, within-stratum permutation control
    tests = []
    net = [r["net"] for r in rows]
    cost = [r["cost"] for r in rows]
    strata = [r["stratum"] for r in rows]
    win = np.array([r["net"] > 0 for r in rows])
    for name, fk, fn in FEATURES:
        flag = np.array([bool(fn(r)) if fn else bool(r[name]) for r in rows])
        if flag.sum() < 20 or (~flag).sum() < 20:
            continue
        t = {"feature": name, "kind": fk, "prevalence": float(flag.mean()),
             "share_in_winners": float(flag[win].mean()) if win.any() else None,
             "share_in_losers": float(flag[~win].mean()) if (~win).any() else None}
        t["all"] = L.perm_diff(net, cost, flag, strata, n=500)
        for h in ("H1", "H2"):
            idx = np.array([r["half"] == h for r in rows])
            t[h] = L.perm_diff(np.array(net)[idx], np.array(cost)[idx], flag[idx], np.array(strata)[idx], n=300)
        # value contribution: net of flagged sequences and their return
        fc = np.array(cost)[flag].sum()
        fnet = np.array(net)[flag].sum()
        t["flag_cost"] = float(fc)
        t["flag_net"] = float(fnet)
        t["flag_ret"] = float(fnet / fc) if fc else None
        t["noflag_ret"] = float((np.sum(net) - fnet) / (np.sum(cost) - fc)) if np.sum(cost) - fc else None
        d1, d2 = t["H1"]["diff"], t["H2"]["diff"]
        t["halves_agree"] = bool(np.sign(d1) == np.sign(d2)) if not (np.isnan(d1) or np.isnan(d2)) else False
        tests.append(t)
    res["feature_tests"] = tests
    mp = np.array([r["matched_pnl"] for r in rows])
    rp = np.array([r["residual_pnl"] for r in rows])
    fe = np.array([r["fees"] for r in rows])
    res["winners"] = {"share_markets_profitable": float(win.mean()),
                      "profitable_net": float(np.array(net)[win].sum()),
                      "losing_net": float(np.array(net)[~win].sum()),
                      "profitable_matched": float(mp[win].sum()), "profitable_residual": float(rp[win].sum()),
                      "profitable_fees": float(-fe[win].sum()),
                      "losing_matched": float(mp[~win].sum()), "losing_residual": float(rp[~win].sum()),
                      "losing_fees": float(-fe[~win].sum()),
                      # sign of the market's net explained by the residual's sign?
                      "share_sign_set_by_residual": float(np.mean(np.sign(np.array(net)) == np.sign(rp))),
                      "share_markets_with_pair_profit": float(np.mean(mp > 0))}

    json.dump(res, open(os.path.join(out_dir, f"{kind}_result.json"), "w"), indent=1, default=float)
    cols = ["cid", "slug", "cat", "sub", "half", "first_ts", "rec", "cost", "fees", "payout", "net", "matched",
            "pair_cost", "matched_pnl", "residual", "residual_pnl", "residual_won", "n_fills", "maker_share_usd",
            "open_px", "open_taker", "open_usd", "entry_rel_s", "duration_s", "two_sided", "t_second_s",
            "extends_before_second", "first_pair_cost", "avgdown_share", "replenish_share", "n_switch",
            "size_growth", "matched_frac", "merge_cash", "redeem_cash", "expected_payout"]
    with gzip.open(os.path.join(out_dir, f"{kind}_markets.csv.gz"), "wt", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print(json.dumps({"meta": res["meta"], "decomposition": dec, "recon": res["reconciliation"],
                      "platform": res.get("platform_span")}, indent=1, default=float)[:4000])


if __name__ == "__main__":
    main()
