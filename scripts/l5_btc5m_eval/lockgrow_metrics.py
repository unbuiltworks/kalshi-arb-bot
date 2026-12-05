"""Lock-and-grow release metrics (M = 0.01 frozen), per window and by A/B arm.

Two trajectories per historical window, both REPLAY of the same real fill
tape (subset replay: lock-and-grow can only DROP or TRUNCATE a real fill,
never add one, so its upside from extra accumulation is NOT modelled):
  LIVE : every real fill (the live rule; for these windows it IS the live
         outcome, and its settled P&L is the window's settled P&L)
  LG   : lock-and-grow, M = 0.01 (growthreshold.run)
Arm = the pre-registered slug-parity rule of the candidate (odd 5-minute
index -> B). Historical windows were not run as A/B; the arm split only
shows how the same tape would divide across the campaign's arms.

Metrics (guarantee w = min(UP wins, DOWN wins), fees excluded, after each fill):
  reach_pos   : w > 0 at any point while holding
  reach_M     : w >= 0.01 at any point
  lost_pre    : positive guarantee given back BEFORE the window first reaches M
                (sum of max(w_prev,0) - max(w_new,0) over decreasing fills)
  lost_post   : the same, AFTER first reaching M (lock-and-grow: must be 0)
  w_at_M, w_end, peak : guarantee when first >= M, at the end, maximum
  add_after_M : contracts / notional bought after first reaching M
  residual    : |UP qty - DOWN qty| at the end, and settled P&L of losing windows
  recovery    : fills of orders sized RECOVERY_* (mech.SZ), their settled P&L
  capital     : notional bought; settled net = P&L - fees (LG: fees pro-rata
                to the notional kept, an approximation)
Run: L5_OPENING_STUDY_DIR=<dataset>/ L5_EVAL_SCRATCH=<scratch>/ python3 scripts/l5_btc5m_eval/lockgrow_metrics.py [out.json]
"""
import collections
import contextlib
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
    import mech as MC
M = 0.01
EPS = 1e-12


def arm_of(slug):
    hhmm = slug.rsplit("-", 1)[-1].rstrip("zZ")
    idx = (int(hhmm[:2]) * 60 + int(hhmm[2:4])) // 5
    return "B" if idx % 2 else "A"


def lg_keep(slug):
    """Per-fill kept quantity under lock-and-grow (mirrors growthreshold.run)."""
    inv = {"UP": [0.0, 0.0], "DOWN": [0.0, 0.0]}
    out = []
    for t, s, q, p, o in L.fills_of(slug):
        w = L.mp(inv)
        held = inv["UP"][0] + inv["DOWN"][0] > 0
        if held and w >= M - EPS and w >= -EPS:
            ok = 0.0
            for n in range(int(round(q * 100)), 0, -1):
                qq = n / 100
                t2 = {a: b[:] for a, b in inv.items()}
                t2[s][0] += qq
                t2[s][1] += qq * p
                if L.mp(t2) >= w - EPS:
                    ok = qq
                    break
            q = ok
        out.append((t, s, q, p, o))
        if q > EPS:
            inv[s][0] += q
            inv[s][1] += q * p
    return out


def trace(fills, up, placed=None):
    placed = placed or {}
    inv = {"UP": [0.0, 0.0], "DOWN": [0.0, 0.0]}
    r = dict(reach_pos=False, reach_M=False, lost_pre=0.0, lost_post=0.0,
             w_at_M=None, peak=None, add_q_after_M=0.0, add_cost_after_M=0.0,
             rec_n=0, rec_q=0.0, rec_cost=0.0, rec_pnl=0.0)
    for t, s, q, p, o in fills:
        if q <= EPS:
            continue
        before = L.mp(inv)
        held = inv["UP"][0] + inv["DOWN"][0] > 0
        inv[s][0] += q
        inv[s][1] += q * p
        after = L.mp(inv)
        if r["reach_M"]:
            r["add_q_after_M"] += q
            r["add_cost_after_M"] += q * p
        if held and max(before, 0) > max(after, 0) + EPS:
            r["lost_post" if r["reach_M"] else "lost_pre"] += max(before, 0) - max(after, 0)
        why = "%s|%s" % ((MC.SZ.get(o) or (None,))[0],
                         (placed.get(o) or (None, None))[1])
        if "RECOVERY" in why:
            r["rec_n"] += 1
            r["rec_q"] += q
            r["rec_cost"] += q * p
            r["rec_pnl"] += (q if (s == "UP") == up else 0.0) - q * p
        if after > EPS:
            r["reach_pos"] = True
        if after >= M - EPS and not r["reach_M"]:
            r["reach_M"] = True
            r["w_at_M"] = after
        if after >= -EPS:
            r["peak"] = after if r["peak"] is None else max(r["peak"], after)
    r["w_end"] = L.mp(inv)
    r["cap"] = inv["UP"][1] + inv["DOWN"][1]
    r["pnl_gross"] = L.pnl(inv, up)
    r["residual_q"] = abs(inv["UP"][0] - inv["DOWN"][0])
    return r


def main(out=None):
    rows = []
    for slug, w in sorted(L.W.items()):
        up = w["out_up_won"] == "True"
        fee = L.f(w["out_venue_fees_usd"]) or 0.0
        P, _ = MC.placements(slug)
        a = trace(L.fills_of(slug), up, P)
        b = trace(lg_keep(slug), up, P)
        a["net"] = a["pnl_gross"] - fee
        b["net"] = b["pnl_gross"] - (fee * b["cap"] / a["cap"] if a["cap"] > EPS else 0.0)
        rows.append(dict(slug=slug, camp=w["id_campaign"], arm=arm_of(slug),
                         actual_settled=L.f(w["out_settled_pnl"]), fee=fee,
                         LIVE=a, LG=b))
    if out:
        json.dump(rows, open(out, "w"), indent=0, default=str)
    n = len(rows)
    print("REPLAY of %d settled windows (real fill tape; LG = subset replay, M=%.2f)" % (n, M))
    print("check: LIVE net vs recorded settled P&L, sum %.4f vs %.4f"
          % (sum(r["LIVE"]["net"] for r in rows),
             sum(r["actual_settled"] or 0 for r in rows)))

    def block(sel, label):
        rs = [r for r in rows if sel(r)]
        k = len(rs)
        if not k:
            return
        print("\n== %s: %d windows ==" % (label, k))
        hdr = ("policy", "pos%", "M%", "lost_pre", "lost_post", "w@M", "w_end|M",
               "peak|M", "addQ>M", "add$>M", "cap", "net", "losing", "loss$",
               "resid_q", "rec_n", "rec$", "rec_pnl")
        print("%-5s %5s %5s %8s %9s %7s %7s %7s %7s %7s %6s %8s %6s %8s %7s %5s %6s %8s" % hdr)
        for pol in ("LIVE", "LG"):
            X = [r[pol] for r in rs]
            reachM = [x for x in X if x["reach_M"]]
            los = [x["net"] for x in X if x["net"] < -1e-9]
            print("%-5s %5.1f %5.1f %8.4f %9.4f %7.3f %7.3f %7.3f %7.2f %7.3f %6.2f %+8.4f %6d %8.4f %7.2f %5d %6.3f %+8.4f" % (
                pol, 100 * sum(x["reach_pos"] for x in X) / k,
                100 * len(reachM) / k,
                sum(x["lost_pre"] for x in X), sum(x["lost_post"] for x in X),
                sum(x["w_at_M"] for x in reachM), sum(x["w_end"] for x in reachM),
                sum(x["peak"] for x in reachM),
                sum(x["add_q_after_M"] for x in reachM),
                sum(x["add_cost_after_M"] for x in reachM),
                sum(x["cap"] for x in X), sum(x["net"] for x in X),
                len(los), sum(los), sum(x["residual_q"] for x in X),
                sum(x["rec_n"] for x in X), sum(x["rec_cost"] for x in X),
                sum(x["rec_pnl"] for x in X)))
        # where the losses sit
        for pol in ("LIVE", "LG"):
            c = collections.Counter()
            for r in rs:
                x = r[pol]
                if x["net"] < -1e-9:
                    key = ("reached_M" if x["reach_M"] else
                           "reached_pos_only" if x["reach_pos"] else "never_positive")
                    c[key + "_n"] += 1
                    c[key + "_$"] += x["net"]
            print("  %s losing windows by path: %s" % (pol, {k2: (round(v, 4) if k2.endswith("$") else v) for k2, v in sorted(c.items())}))
    block(lambda r: True, "ALL")
    block(lambda r: r["arm"] == "A", "slug-parity arm A (control: live rule)")
    block(lambda r: r["arm"] == "B", "slug-parity arm B (lock-and-grow)")
    block(lambda r: r["camp"] == "2026-12-05_0230z", "R1 campaign (live, maker recovery on)")
    # the A/B estimate: arm A windows under LIVE + arm B windows under LG
    ab = [(r["LIVE"] if r["arm"] == "A" else r["LG"]) for r in rows]
    print("\nA/B as the campaign would run it (A windows LIVE, B windows LG): net %+.4f, cap %.2f, losing %d"
          % (sum(x["net"] for x in ab), sum(x["cap"] for x in ab),
             sum(x["net"] < -1e-9 for x in ab)))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
