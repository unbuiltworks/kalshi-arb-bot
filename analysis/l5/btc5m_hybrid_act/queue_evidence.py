"""Queue/lifecycle evidence available from real PMUS BTC5m orders (offline, read-only).

Source: analysis/l5/calibration/data/btc5m_orders.jsonl.gz (venue order records).
Available: create->last life, terminal state, cancel requests, post-only, fills,
venue fees, offset from touch (Dec only, where a book snapshot exists), 30 s markout
of filled orders vs the recorded book series. NOT available for BTC5m: a submit-request
timestamp separate from create, an ack timestamp, cancel-ack latency, queue/depth ahead
at acknowledgement. Those bounds are reported as unknown.
"""
import collections, gzip, json, statistics as st, sys
sys.path[:0] = ["analysis/l5/calibration"]
import calib_lib as L, calibrate as CAL

def q(v, p):
    v = sorted(v); return round(v[min(len(v) - 1, int(p * len(v)))], 3) if v else None

def main():
    orders, series = CAL.load()
    days = collections.defaultdict(list)
    for o in orders:
        days[o["market"].split("-5m-")[1][:10]].append(o)
    out = {"source": "analysis/l5/calibration/data/btc5m_orders.jsonl.gz",
           "unknown": ["submit->ack latency (no separate submit/ack events for BTC5m)",
                       "cancel->cancel-ack latency", "queue/depth ahead at acknowledgement",
                       "queue position at fill", "priority lost per cancel/repost"],
           "markouts_measured": "see analysis/l5/calibration/CALIBRATION.md s.3: 30 s mid drift after venue maker fills -0.0233 [-0.036,-0.012]/share (pooled), train 12-04 -0.0156, test 12-05 -0.0329",
           "by_day": {}}
    for d, os_ in sorted(days.items()):
        life, lf, lc = [], [], []
        st_ = collections.Counter(); fees = 0.0; cancels = 0
        per_win = collections.Counter()
        for o in os_:
            s = (o.get("state") or "") + "|" + (o.get("venue_state") or "")
            st_[o.get("venue_state") or o.get("state")] += 1
            cancels += bool(o.get("cancel_requested"))
            per_win[o["market"]] += 1
            fees += float(o.get("venue_fees") or 0)
            a, b = L.ts(o.get("create")), L.ts(o.get("last"))
            if a and b:
                life.append(b - a)
                (lf if "FILLED" in s else lc if "CANCEL" in s.upper() else []).append(b - a)
        out["by_day"][d] = {"orders": len(os_), "windows": len(per_win),
                            "orders_per_window_median": st.median(per_win.values()),
                            "states": dict(st_), "cancel_requested": cancels,
                            "venue_fees_usd_actual": round(fees, 4),
                            "life_s": {"p50": q(life, .5), "p90": q(life, .9), "max": q(life, 1)},
                            "life_filled_s_p50": q(lf, .5), "life_canceled_s_p50": q(lc, .5)}
    print(json.dumps(out, indent=1))
    return out

if __name__ == "__main__":
    json.dump(main(), open("analysis/l5/btc5m_hybrid_act/queue_evidence.json", "w"), indent=1)
