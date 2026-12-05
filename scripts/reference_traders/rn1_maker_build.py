#!/usr/bin/env python3
"""RN1 acquisition sequences around every fill: one row per labelled fill part (OBSERVED).

Reuses analyze.py's loader, the completeness filter (35,325 markets) and seqlib's labelling, so the
cell totals tie to reference_trader_economics_20261205.md. Adds, per part, what the public fills
can show (state BEFORE the fill unless named "after"/"later"):

  fam, league, mtype, event          sport family, gamma league prefix, sportsMarketType, eventSlug
  rel_start_s, to_close_s            fill time minus gameStartTime; closedTime minus fill time
  q_own, q_oth                       RN1's shares of this outcome / the max other outcome before it
  usd_own, usd_oth                   their cost
  n_prior, n_prior_taker             RN1 fills in this market before this one, and how many were taker
  prev_role                          role of RN1's previous fill in the market (none/maker/taker)
  gap_any_s, gap_same_s              seconds since RN1's previous fill in the market / on this outcome
  fill_sh, fill_usd                  size of the whole fill (the part may be smaller)
  tx_n_rn1                           RN1 fills sharing this transaction (one taker order filling
                                     several RN1 levels = a sweep through RN1's ladder)
  refill60_after                     a later maker fill of RN1, same outcome, same price, within 60 s
  opp_later_s                        seconds to RN1's next fill on another outcome (None: never)
  own_next_px_dt, own_next_dpx       RN1's next fill on the same outcome: delay and price minus this
                                     price (a crude own-tape price path; complement fills mapped 1-p)
  mkt_cost                           RN1's total market cost (EX POST; used for strata only)
  v                                  settled value = part shares x (payout - px) - fee share

NOT OBSERVABLE here: the book, RN1's resting quotes, their size, cancels, queue position.

usage: rn1_maker_build.py <data_dir> <out.pkl.gz>
"""
import gzip
import os
import pickle
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze as A  # noqa: E402
import seqlib as L  # noqa: E402
from favourite_band import fam  # noqa: E402


def main():
    data_dir, out = sys.argv[1], sys.argv[2]
    fills, markets, cash, inc, meta = A.load_activity_trader(
        os.path.join(data_dir, "rn1_activity_20261022_20261121.jsonl.gz"),
        os.path.join(data_dir, "rn1_gamma.jsonl.gz"), "rn1")
    for fl in fills.values():
        fl.sort(key=lambda f: (f["ts"], f["tx"] or ""))
    keep, _ = A.completeness_filter("rn1", fills, markets, meta)
    g = A.load_gamma(os.path.join(data_dir, "rn1_gamma.jsonl.gz"))
    split = float(np.median([fl[0]["ts"] for fl in keep.values()]))
    cols = defaultdict(list)
    for cid, fl in keep.items():
        m = markets[cid]
        gm = g.get(cid, {})
        toks = list(m["payout"].keys())
        pay = m["payout"]
        mcost = sum(f["sh"] * f["px"] + f["fee"] for f in fl)
        # per-fill context, sequential
        q = defaultdict(float)
        usd = defaultdict(float)
        last_any = None
        last_same = {}
        prev_role = "none"
        n_prior = n_taker = 0
        txc = defaultdict(int)
        for f in fl:
            txc[f["tx"]] += 1
        ctx = []
        for i, f in enumerate(fl):
            x = f["tok"]
            oth = [t for t in q if t != x]
            c = {"q_own": q[x], "q_oth": max((q[t] for t in oth), default=0.0),
                 "usd_own": usd[x], "usd_oth": max((usd[t] for t in oth), default=0.0),
                 "n_prior": n_prior, "n_prior_taker": n_taker, "prev_role": prev_role,
                 "gap_any_s": (f["ts"] - last_any) if last_any is not None else np.nan,
                 "gap_same_s": (f["ts"] - last_same[x]) if x in last_same else np.nan}
            # later: refill, opposite, own next price on this outcome
            refill = False
            opp = np.nan
            nxt_dt = np.nan
            nxt_dpx = np.nan
            for h in fl[i + 1:]:
                dt_ = h["ts"] - f["ts"]
                if h["tok"] == x:
                    if np.isnan(nxt_dt) and dt_ > 0:
                        nxt_dt, nxt_dpx = dt_, h["px"] - f["px"]
                    if (not refill and f["taker"] is False and h["taker"] is False and dt_ <= 60
                            and abs(h["px"] - f["px"]) < 1e-9 and dt_ > 0):
                        refill = True
                else:
                    if np.isnan(opp):
                        opp = dt_
                        if np.isnan(nxt_dt) and dt_ > 0 and len(toks) == 2:
                            nxt_dt, nxt_dpx = dt_, (1.0 - h["px"]) - f["px"]
                if dt_ > 6 * 3600 or (refill and not np.isnan(opp) and not np.isnan(nxt_dt)):
                    break
            c["refill60_after"] = refill
            c["opp_later_s"] = opp
            c["own_next_px_dt"] = nxt_dt
            c["own_next_dpx"] = nxt_dpx
            ctx.append(c)
            q[x] += f["sh"]
            usd[x] += f["sh"] * f["px"]
            last_any = f["ts"]
            last_same[x] = f["ts"]
            prev_role = "taker" if f["taker"] else "maker"
            n_prior += 1
            n_taker += 1 if f["taker"] else 0
        parts = L.label_fills(fl)
        idx = {id(f): i for i, f in enumerate(fl)}
        for f, lab, s in parts:
            i = idx[id(f)]
            c = ctx[i]
            cols["cid"].append(cid)
            cols["event"].append(gm.get("eventSlug") or m["slug"])
            cols["league"].append(m["cat"])
            cols["fam"].append(fam(m["cat"]))
            cols["mtype"].append(m["sub"])
            cols["half"].append("H1" if fl[0]["ts"] < split else "H2")
            cols["ts"].append(f["ts"])
            cols["px"].append(f["px"])
            cols["sh"].append(s)
            cols["fill_sh"].append(f["sh"])
            cols["fill_usd"].append(f["sh"] * f["px"])
            cols["taker"].append(bool(f["taker"]))
            cols["label"].append(lab)
            cols["v"].append(s * (pay.get(f["tok"], 0.0) - f["px"]) - f["fee"] * s / f["sh"])
            cols["won"].append(pay.get(f["tok"], 0.0) > 0.5)
            cols["outcome_idx"].append(toks.index(f["tok"]) if f["tok"] in toks else -1)
            cols["rel_start_s"].append((f["ts"] - m["mstart"]) if m["mstart"] else np.nan)
            cols["to_close_s"].append((m["closed_ts"] - f["ts"]) if m["closed_ts"] else np.nan)
            cols["tx_n_rn1"].append(txc[f["tx"]])
            cols["tx"].append((f["tx"] or "")[:18])
            cols["mkt_cost"].append(mcost)
            for k, v in c.items():
                cols[k].append(v)
    res = {"split_ts": split, "cols": {k: (np.array(v) if k not in ("cid", "event", "league", "fam", "mtype",
                                                                      "half", "label", "prev_role", "tx")
                                           else np.array(v, dtype=object)) for k, v in cols.items()}}
    with gzip.open(out, "wb") as fh:
        pickle.dump(res, fh)
    print("parts", len(cols["cid"]), "markets", len(keep), "split", A.ts_iso(split))


if __name__ == "__main__":
    main()
