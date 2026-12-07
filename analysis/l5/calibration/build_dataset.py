"""Build the BTC5m order-lifecycle calibration dataset from Railway log reads.

INPUTS (read-only Railway log pulls, saved locally; paths as args):
  steps   : gz JSONL of L5_BTC5M_STEP records (service 09271601..., l5-btc5m-live)
  reports : Railway get-logs JSON of L5_BTC5M_SESSION_REPORT records

OUTPUTS (analysis/l5/calibration/data/):
  btc5m_book_series.jsonl.gz : per step: market, utc, t, UP bid/ask, shares,
        stream_age_s, p_up, late-block reference timing (when logged)
  btc5m_orders.jsonl.gz      : one row per venue order: lifecycle from the
        session report (createTime, lastTransactTime, state, filled qty,
        post_only, venue_fees, makerCommissionsBasisPoints) joined to the
        STEP that placed it (book state at placement, t_in_window, p_up).

Usage: python analysis/l5/calibration/build_dataset.py STEPS.jsonl.gz REPORTS.json
"""
from __future__ import annotations

import gzip
import json
import sys

OUT = "analysis/l5/calibration/data/"


def main(steps_path, reports_path):
    steps = [json.loads(l) for l in gzip.open(steps_path, "rt")]
    series, placed_at = [], {}
    for r in steps:
        dep = r.get("depth_at_decision") or r.get("depth") or {}
        late = r.get("late") or {}
        series.append({
            "market": r["market"], "utc": r["utc"], "log_ts": r.get("_ts"),
            "t": r.get("t_in_window_s"), "bid": r.get("bid"),
            "ask": r.get("ask"), "auth_bid": dep.get("bid"),
            "auth_ask": dep.get("ask"),
            "public_bid": ((r.get("pricing") or {}).get("public") or {}).get("bid"),
            "public_ask": ((r.get("pricing") or {}).get("public") or {}).get("ask"),
            "bid_shares": dep.get("bid_shares"),
            "ask_shares": dep.get("ask_shares"),
            "stream_age_s": dep.get("stream_age_s"),
            "src": dep.get("source"), "p_up": r.get("p_up"),
            "p_reason": r.get("p_reason"),
            "index_age_s": late.get("index_age_s"),
            "receive_lag_s": late.get("receive_lag_s"),
            "seconds_left": late.get("seconds_left"),
            "n_placed": len(r.get("placed") or ()),
        })
        for p in r.get("placed") or ():
            # [side, price, qty, venue_order_id]
            placed_at[p[3]] = {"step_utc": r["utc"], "group": r["utc"],
                               "n_in_step": len(r["placed"])}
    with gzip.open(OUT + "btc5m_book_series.jsonl.gz", "wt") as fh:
        for s in series:
            fh.write(json.dumps(s) + "\n")
    by_step = {(s["market"], s["utc"]): s for s in series}
    rows = json.load(open(reports_path))["deploy"]
    n_ord = n_join = 0
    with gzip.open(OUT + "btc5m_orders.jsonl.gz", "wt") as fh:
        for m in rows:
            if not m["message"].startswith("L5_BTC5M_SESSION_REPORT"):
                continue
            rep = json.loads(m["message"].split(" ", 1)[1])
            for o in rep.get("orders") or ():
                n_ord += 1
                v = o.get("venue") or {}
                pa = placed_at.get(o.get("venue_order_id"))
                st = by_step.get((rep["market"], pa["step_utc"])) if pa else None
                n_join += st is not None
                fh.write(json.dumps({
                    "market": rep["market"], "id": o.get("venue_order_id"),
                    "side": o.get("side"), "price": o.get("price"),
                    "qty": o.get("qty"), "filled_qty": o.get("filled_qty"),
                    "post_only": o.get("sent_post_only"),
                    "state": o.get("state"), "venue_state": o.get("venue_state"),
                    "cancel_requested": o.get("cancel_requested"),
                    "create": v.get("createTime"), "last": v.get("lastTransactTime"),
                    "avg_px": v.get("avgPx"),
                    "maker_bps": v.get("makerCommissionsBasisPoints"),
                    "venue_fees": o.get("venue_fees"),
                    "group": pa["group"] if pa else None,
                    "n_in_step": pa["n_in_step"] if pa else None,
                    "book": st,
                }) + "\n")
    print(f"steps={len(series)} markets={len({s['market'] for s in series})} "
          f"orders={n_ord} joined_to_step={n_join}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
