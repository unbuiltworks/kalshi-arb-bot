"""Opening-quality features: every live 2026-12-08 BTC5m OPENING order, information at creation only.

Inputs (local, never committed): exp40 rows.jsonl, recorder dumps rec_*.json, LIVE_SIM per-window
outcome (compopt_results.json), venue BRTI 1 s series and window metadata (fv/data).
Output: features.json with NO order ids (aggregate-safe)."""
import glob, json, math, sys, os
from datetime import datetime, timezone
S = sys.argv[1]                                   # scratchpad
EXP40 = sys.argv[2]                               # dir with analyze.py
REPO = sys.argv[3]                                # repo root with src/
sys.path[:0] = [EXP40, REPO]
import analyze as A                               # noqa: E402
import src.l5_btc_reference as F                  # noqa: E402

RECV_LAG = 2.0
idx = {int(k): v for k, v in json.load(open(f"{S}/fv/data/idx_2026-12-08.json")).items()}
meta = json.load(open(f"{S}/fv/data/meta_2026-12-08.json"))
tape = A.Tape(); tape.load(sorted(glob.glob(f"{S}/exp40raw/rec_*.json")))
rows = [json.loads(l) for l in open(f"{S}/exp40raw/rows.jsonl")]
pw = {w["window"]: w for w in json.load(open(f"{S}/compopt_results.json"))["policies"]["LIVE_SIM"]["strict"]["per_window"]}


def series_to(b):
    return [(t, idx[t]) for t in range(b - 1200, b + 1) if t in idx]


def recon_raw(b, n=600):
    """De-averaged raw index: R(t)=R(t-60)+60*(A(t)-A(t-1)); level re-anchored to mean(R[-60:])=A(b)."""
    R = {}
    t0 = b - n
    for t in range(t0 - 60, t0):
        R[t] = idx.get(t, idx.get(t0))
    for t in range(t0, b + 1):
        a, ap = idx.get(t), idx.get(t - 1)
        R[t] = R[t - 60] + 60 * (a - ap) if a is not None and ap is not None else R[t - 1]
    shift = idx[b] - sum(R[t] for t in range(b - 59, b + 1)) / 60
    return {t: v + shift for t, v in R.items()}


def p_nowcast(b, strike, w_end, sig):
    R = recon_raw(b)
    rn = sum(R[t] for t in range(b - 2, b + 1)) / 3      # 3 s smoothing of the rounding noise
    tau = (w_end - 1) - b
    if tau >= 60:
        mean = rn
        var = tau - 39.5 + 5.0
    else:
        past = [R[t] for t in range(int(w_end - 60), b + 1)]
        mean = (sum(past) + rn * (60 - len(past))) / 60
        var = tau * (tau + 1) * (2 * tau + 1) / 21600 + 5 * tau / 60
    sd = sig * math.sqrt(max(var, 1e-9))
    return 0.5 * math.erfc(-((mean - strike) / sd) / math.sqrt(2)), rn


out = []
for r in rows:
    if r["role"] != "OPENING" or r.get("rejected"):
        continue
    slug = r["market"]; side = r["side"]
    w0 = A.window_start(slug); w_end = w0 + 300
    t = w0 + r["t_in_window_at_create_s"]
    b = int(t - RECV_LAG) - 1
    strike = float(meta[slug]["ptb"]); settle = float(meta[slug]["settle"])
    est = F.probability_up(series=series_to(b), strike=strike, window_end=w_end, now=b + 1.5)
    sgn = 1 if side == "UP" else -1
    d = dict(campaign=r["campaign"], window=r["window_start"], side=side, price=r["price"],
             filled=r["filled_qty"] > 0, t_in_window=r["t_in_window_at_create_s"],
             lane_quote_age=r.get("lane_quote_age_s"))
    bk = (r.get("at_decision") or {}).get("book") or {}
    d.update(spread=bk.get("spread"), imb1=bk.get("imbalance_l1"), imb4=bk.get("imbalance_l4"),
             tape_age=bk.get("tape_age_s"), mid0=bk.get("mid"),
             depth_bid4=sum(q for _, q in (bk.get("bids") or [])[:4]),
             depth_ask4=sum(q for _, q in (bk.get("asks") or [])[:4]))
    for h in (1, 5, 15, 30):
        v = tape.asof(slug, t - h, side)
        m = A.mid(v)
        d[f"dmid_{h}s"] = None if m is None or d["mid0"] is None else round(d["mid0"] - m, 4)
        d[f"flow_{h}s"] = A.signed_flow(tape.trades_between(slug, t - h, t), side)
        a0, a1 = idx.get(b), idx.get(b - h)
        d[f"dA_{h}s_our"] = None if a0 is None or a1 is None else round(sgn * (a0 - a1), 3)
    if est.get("ok"):
        pu = est["p_up"]
        d["p_fv"] = pu if side == "UP" else 1 - pu
        pn, rn = p_nowcast(b, strike, w_end, est["sigma_used"])
        d["p_now"] = pn if side == "UP" else 1 - pn
        d["dist_our"] = sgn * (idx[b] - strike)                    # averaged index vs strike
        d["dist_raw_our"] = sgn * (rn - strike)                    # nowcast raw vs strike
        d["raw_minus_avg_our"] = sgn * (rn - idx[b])               # lag gap, signed to our side
        d["fv_mean_minus_avg_our"] = sgn * est["raw_ahead_of_average"]
        d["sigma_used"] = est["sigma_used"]
    d["won_side"] = (settle > strike) == (side == "UP")
    if d["filled"]:
        w = pw[r["window_start"]]
        d.update(completed=w["completed"], net=w["net"], matched=w["matched"], residual=w["residual"],
                 min_pair_ask=(r.get("completion_opportunity") or {}).get("min_pair_cost_via_ask"))
    out.append(d)
json.dump(out, open(sys.argv[4], "w"), indent=1)
print(len(out), sum(x["filled"] for x in out))
