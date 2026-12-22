"""Fixed 30 s touch diagnostic on Campaign F or sanitized L5 STEP JSONL."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from .replay import replay


def depth(slug, t, b, a, bs, az):
    return dict(kind="depth", slug=slug, recv_t=t, bids=[[b,bs]], asks=[[a,az]])


def steps(rows):
    """Start only at the first observed paired placement. Stop on book gaps."""
    orders, stopped = defaultdict(list), set()
    for s in rows:
        slug = s["market"]
        if slug in stopped:
            continue
        if not orders[slug]:
            if not s.get("placed"):
                continue
            if sorted(x[0] for x in s["placed"]) != ["DOWN", "UP"]:
                stopped.add(slug)
                continue
        d = s.get("depth_at_decision")
        if not d or not all(d.get(k) for k in ("bid","ask","bid_shares","ask_shares")):
            stopped.add(slug)
            continue
        orders[slug].append(depth(slug,s["t_in_window_s"], d["bid"],d["ask"],
                                  d["bid_shares"], d["ask_shares"]))
    return orders


def diagnose(groups, delay, response):
    counts = Counter()
    for rows in groups.values():
        if not rows or rows[-1]["recv_t"] - rows[0]["recv_t"] <= 30 + (delay+response)/1000:
            counts["unknown"] += 1
            continue
        try:
            marks = [replay(rows, side, ".50", 0, entry_ms=delay, response_ms=response,
                            cancel_ms=30000) for side in ("UP","DOWN")]
        except ValueError:
            counts["unknown"] += 1
            continue
        if any(r["cancel_pending"] for r in marks):
            counts["unknown"] += 1
        elif any(0 < r["filled"] < .5 for r in marks):
            counts["partial"] += 1
        else:
            counts[("neither","one","both")[sum(r["filled"] == .5 for r in marks)]] += 1
    return dict(counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--steps",type=Path)
    mode.add_argument("--campaign-f",type=Path)
    parser.add_argument("--entry-ms", type=int, required=True)
    parser.add_argument("--response-ms", type=int, required=True)
    arg = parser.parse_args()
    if arg.campaign_f:
        windows = {slug: [depth(slug, *r) for r in rows]
                   for slug,rows in json.loads(arg.campaign_f.read_text()).items()}
    else:
        with arg.steps.open() as f:
            windows = steps(json.loads(line) for line in f)
    print(json.dumps({"mode":"depth_only_independent_touch_orders",
                      "counts":diagnose(windows,arg.entry_ms,arg.response_ms)}))
