"""Same FIFO per-lot ledger applied to OUR logged live fills (sanitized replay
baseline; lane-oracle outcome, UNVERIFIED).  Consensus = STEP book mid
(UP-equivalent).  Markout_k = own-side mid at the first STEP >= t+k - fill px.
OFFLINE; aggregates only."""
import json
import sys
from collections import defaultdict
from pathlib import Path


def wq(vals):
    vals = sorted(vals); tot = sum(w for _, w in vals); out = {}
    for qn in (0.1, 0.25, 0.5, 0.75, 0.9):
        c = 0
        for v, w in vals:
            c += w
            if c >= qn * tot:
                out[qn] = v; break
    return out, sum(v * w for v, w in vals) / tot, tot


for p in sys.argv[1:]:
    steps = defaultdict(list); oc = {}
    for line in Path(p).read_text().splitlines():
        lab, _, b = line.partition(" "); r = json.loads(b)
        if lab == "L5_BTC5M_STEP":
            steps[r["market"]].append(r)
        elif lab == "L5_BTC5M_SETTLE_RECON":
            oc[r["market"]] = r.get("outcome_venue") if r.get("verified") and r.get("outcome_venue") else r.get("outcome_own")
    pairs, lots = [], []
    for m, ss in steps.items():
        if oc.get(m) not in ("UP", "DOWN"):
            continue
        mids = []
        for s in ss:
            d = s.get("depth_at_decision") or {}
            try:
                mids.append((s["t_in_window_s"], (float(d["bid"]) + float(d["ask"])) / 2))
            except Exception:  # noqa: BLE001
                pass
        def mid_at(t, before=True):
            c = [x for x in mids if (x[0] <= t if before else x[0] >= t)]
            return (c[-1] if before else c[0])[1] if c else None
        q = {"UP": 0.0, "DOWN": 0.0}; op = {"UP": [], "DOWN": []}; first = True
        placed = {}
        for s in ss:
            t = s.get("t_in_window_s")
            for pl in s.get("placed") or []:
                if len(pl) > 3:
                    placed.setdefault(pl[3], t)
            for f in s.get("fills") or []:
                side, qty, px = f[0], float(f[1]), float(f[2])
                heavy = "UP" if q["UP"] > q["DOWN"] else "DOWN" if q["DOWN"] > q["UP"] else "FLAT"
                role = "OPEN" if first else "COMPLETE" if heavy not in ("FLAT", side) else "EXTEND"
                first = False
                own = (lambda u: None if u is None else (u if side == "UP" else 1 - u))
                c0 = own(mid_at(t)); c30 = own(mid_at(t + 30, False)) if t is not None else None
                age = t - placed[f[3]] if len(f) > 3 and f[3] in placed and t is not None else None
                lots.append({"role": role, "q": qty, "px": px, "cons": c0, "mk30": None if c30 is None else c30 - px,
                             "age": age, "won": side == oc[m]})
                other = "DOWN" if side == "UP" else "UP"; rem = qty
                while rem > 1e-9 and op[other]:
                    o = op[other][0]; mm = min(rem, o[1])
                    pairs.append((o[0] + px, mm, t - o[2] if t is not None and o[2] is not None else None))
                    o[1] -= mm; rem -= mm
                    if o[1] <= 1e-9:
                        op[other].pop(0)
                if rem > 1e-9:
                    op[side].append([px, rem, t])
                q[side] += qty
    print("==", Path(p).stem)
    if pairs:
        qs, mean, tot = wq([(c, w) for c, w, _ in pairs])
        print(f"  FIFO matched pair cost q-wtd: mean {mean:.3f} p10 {qs[0.1]:.2f} p50 {qs[0.5]:.2f} p90 {qs[0.9]:.2f}; <=0.96 {sum(w for c,w,_ in pairs if c<=0.96)/tot:.1%}; matched ct {tot:.2f}")
        lq, _, _ = wq([(l, w) for _, w, l in pairs if l is not None])
        print(f"  completion lag q-wtd p25 {lq[0.25]:.0f}s p50 {lq[0.5]:.0f}s p90 {lq[0.9]:.0f}s")
    for role in ("OPEN", "EXTEND", "COMPLETE"):
        L = [x for x in lots if x["role"] == role and x["cons"] is not None and x["mk30"] is not None]
        if L:
            qw = sum(x["q"] for x in L)
            print(f"  {role}: fills {len(L)} q-wtd px-vs-mid {sum(x['q']*(x['cons']-x['px']) for x in L)/qw:+.4f} markout30 {sum(x['q']*x['mk30'] for x in L)/qw:+.4f} settle edge {sum(x['q']*((1 if x['won'] else 0)-x['px']) for x in L)/qw:+.4f}")
    L = [x for x in lots if x["age"] is not None and 5 <= x["age"] < 20 and x["mk30"] is not None and x["role"] == "EXTEND"]
    if L:
        qw = sum(x["q"] for x in L)
        print(f"  EXTEND fills with quote age 5-20s: {len(L)} markout30 {sum(x['q']*x['mk30'] for x in L)/qw:+.4f} settle edge {sum(x['q']*((1 if x['won'] else 0)-x['px']) for x in L)/qw:+.4f}")
