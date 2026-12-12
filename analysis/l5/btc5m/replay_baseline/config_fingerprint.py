"""Per-campaign config fingerprint from STEP lines of the sanitized baseline:
arm/mode fields, sizing/clip, and caps as logged.  OFFLINE."""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

KEYS = {"adaptive_completion_arm": ("mode", "arm", "budget_usd", "min_dwell_s"),
        "winwin_fcv_arm": ("mode",), "open_offset_arm": ("mode", "ticks"),
        "accumulation_arm": ("mode", "on"), "dyn_size_arm": ("mode",),
        "behaviour_probe": ("max_window_loss_usd", "clip_usd", "max_unmatched_usd", "max_side_usd"),
        "campaign_loss": ("max_loss_usd",), "entry": ("cap_usd", "mode"),
        "maker_exec": ("mode",), "seg_sizing": ("mode", "on"), "accum_ctrl": ("on", "mode"),
        "hybrid_exec": ("mode", "on"), "dynamic_sizing": ("mode", "on", "arm"),
        "sizing": ("clip_usd", "mode")}


def fp(path):
    c = defaultdict(Counter)
    tops = Counter()
    n = 0
    for line in Path(path).read_text().splitlines():
        lab, _, b = line.partition(" ")
        if lab != "L5_BTC5M_STEP":
            continue
        r = json.loads(b); n += 1
        tops.update(k for k, v in r.items() if v not in (None, {}, []))
        for k, sub in KEYS.items():
            v = r.get(k)
            if isinstance(v, dict):
                for s in sub:
                    if s in v:
                        c[f"{k}.{s}"][json.dumps(v[s])] += 1
        pl = r.get("placed") or []
        for p in pl:
            c["placed.qty"][str(p[2])] += 1
    return n, tops, c


for p in sys.argv[1:]:
    n, tops, c = fp(p)
    print("==", Path(p).stem, "steps", n)
    print("  keys:", ",".join(sorted(k for k in tops if tops[k] > n // 2)))
    for k in sorted(c):
        mc = c[k].most_common(4)
        print(f"  {k}: " + "; ".join(f"{v}x{cnt}" for v, cnt in mc))
