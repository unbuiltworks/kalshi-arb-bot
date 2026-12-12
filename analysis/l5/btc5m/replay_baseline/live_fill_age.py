"""LIVE logged fills (not modelled): per campaign, net by arm and residual by
quote age (fill step time - placement step time, same order token).  OFFLINE.
Outcome: lane-oracle UNVERIFIED unless SETTLE_RECON verified."""
import json
import sys
from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path

Z = D(0)


def bucket(a):
    if a is None:
        return "unknown"
    return "<5s" if a < 5 else "5-20s" if a < 20 else "20-60s" if a < 60 else ">60s"


for p in sys.argv[1:]:
    steps = defaultdict(list); oc = {}
    for line in Path(p).read_text().splitlines():
        lab, _, b = line.partition(" ")
        r = json.loads(b)
        if lab == "L5_BTC5M_STEP":
            steps[r["market"]].append(r)
        elif lab == "L5_BTC5M_SETTLE_RECON":
            oc[r["market"]] = r["outcome_venue"] if r.get("verified") and r.get("outcome_venue") else r.get("outcome_own")
    byarm = defaultdict(lambda: [Z, 0]); byage = defaultdict(lambda: [Z, Z, Z, 0])
    for m, ss in steps.items():
        if oc.get(m) not in ("UP", "DOWN"):
            continue
        placed = {}; fills = []; arm = "-"
        for s in ss:
            t = s.get("t_in_window_s")
            da = s.get("dyn_size_arm") or {}
            arm = da.get("arm") or (s.get("winwin_fcv_arm") or {}).get("arm") or (s.get("open_offset_arm") or {}).get("arm") or arm
            for pl in s.get("placed") or []:
                if len(pl) > 3:
                    placed.setdefault(pl[3], t)
            for f in s.get("fills") or []:
                pt = placed.get(f[3]) if len(f) > 3 else None
                fills.append((f[0], D(str(f[1])), D(str(f[2])), None if pt is None or t is None else t - pt))
        q = {"UP": Z, "DOWN": Z}; c = {"UP": Z, "DOWN": Z}
        for sd, qty, px, _ in fills:
            q[sd] += qty; c[sd] += qty * px
        mt = min(q.values())
        net = Z
        for sd, qty, px, age in fills:
            fr = mt / q[sd] if q[sd] else Z
            win = 1 if sd == oc[m] else 0
            v = qty * (win - px); net += v
            b = byage[bucket(age)]
            b[0] += qty * fr * (win - px); b[1] += qty * (1 - fr) * (win - px); b[2] += qty * (1 - fr); b[3] += 1
        byarm[arm][0] += net; byarm[arm][1] += 1
    print("==", Path(p).stem)
    print("  net by arm (total $, windows):", {k: (f"{v[0]:+.4f}", v[1]) for k, v in sorted(byarm.items())})
    for k in ("<5s", "5-20s", "20-60s", ">60s", "unknown"):
        if k in byage:
            v = byage[k]
            print(f"  age {k:7s} fills={v[3]:3d} matched$={v[0]:+.4f} resid$={v[1]:+.4f} resid_ct={v[2]:.2f}")
