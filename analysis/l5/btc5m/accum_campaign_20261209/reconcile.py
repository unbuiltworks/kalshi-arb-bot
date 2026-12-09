#!/usr/bin/env python3
"""Post-campaign reconciliation for btc5m-accum-20261209-1415z.

OFFLINE. Reads Railway log dumps (get-logs JSON) the operator saved locally:
  --lane      lane dumps (L5_BTC5M_STEP / L5_BTC5M_SESSION_REPORT / ..._START)
  --recorder  recorder dumps (PMUS_LADDER_ROWS)
Prints AGGREGATES ONLY (no order ids, no account data).

Labels: fills are venue-confirmed (session report orders). Outcomes are
TAPE_TERMINAL_BOOK inferences unless the venue settlement was seen; net is
settlement ARITHMETIC (PROVISIONAL) until the venue credits redemption.
Taker figures are COUNTERFACTUAL.
"""
import argparse, collections, json, os, sys, importlib.util
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))


def _load_a40(path):
    spec = importlib.util.spec_from_file_location("a40", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def ts(s):
    s = str(s).replace("Z", "+00:00")
    if "." in s:
        h, r = s.split(".", 1)
        i = min([r.find(c) for c in "+-" if r.find(c) >= 0] or [len(r)])
        s = h + "." + r[:i][:6] + r[i:]
    return datetime.fromisoformat(s).timestamp()


def lane_messages(paths, prefix):
    seen = set()
    for p in paths:
        for e in json.load(open(p)).get("deploy", []):
            m = e["message"]
            if m.startswith(prefix) and (e["timestamp"], m[:200]) not in seen:
                seen.add((e["timestamp"], m[:200]))
                yield json.loads(m[len(prefix):])


def classify_orders(steps):
    """order id -> role from the step that placed it."""
    role = {}
    for s in steps:
        ae = s.get("accumulation_eval") or {}
        for side, px, qty, oid in s.get("placed") or []:
            accum = (ae.get("why") == "ACCUMULATE_EXTEND" and ae.get("side") == side
                     and abs(float(ae.get("price")) - float(px)) < 1e-9)
            role[oid] = {"accum": accum, "q": float(ae["candidates"][0]["q"]) if False else None,
                         "p_up": s.get("p_up"), "t": ts(s["utc"]), "side": side,
                         "px": float(px), "action": s.get("action"),
                         "accum_q": next((float(c["q"]) for c in ae.get("candidates") or []
                                          if c.get("side") == side), None) if accum else None}
    return role


def settle(side, px, q, outcome):
    pay = outcome if side == "UP" else 1 - outcome
    return q * (pay - px)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lane", nargs="+", required=True)
    ap.add_argument("--recorder", nargs="*", default=[])
    ap.add_argument("--analyze40", default=os.path.join(HERE, "..", "exp40", "analyze.py"))
    ap.add_argument("--first", default="1415z")
    ap.add_argument("--n", type=int, default=24)
    a = ap.parse_args()
    A = _load_a40(a.analyze40)
    tape = A.Tape()
    tape.load(a.recorder)

    steps = list(lane_messages(a.lane, "L5_BTC5M_STEP"))
    reports = {r["market"]: r for r in lane_messages(a.lane, "L5_BTC5M_SESSION_REPORT")}
    starts = {r["market"]: r for r in lane_messages(a.lane, "L5_BTC5M_START")}
    role = classify_orders(steps)
    arm_of = {}
    for s in steps:
        ar = (s.get("accumulation_arm") or {}).get("arm")
        if ar:
            arm_of.setdefault(s["market"], ar)

    base = A.window_start("cpc-btc-updown-5m-2026-12-09-" + a.first)
    slugs = []
    for i in range(a.n):
        t = datetime.fromtimestamp(base + 300 * i, timezone.utc)
        slugs.append("cpc-btc-updown-5m-%s-%sz" % (t.strftime("%Y-%m-%d"), t.strftime("%H%M")))

    windows, fills_all, calib, taker = [], [], [], []
    blocked = collections.defaultdict(collections.Counter)
    for i, slug in enumerate(slugs):
        arm_sched = "BASELINE" if i % 2 == 0 else "ACCUMULATION"
        rep = reports.get(slug)
        outcome, osrc = A.infer_outcome(tape, slug)
        venue_settled = bool(rep and rep.get("settlement", {}).get("settled"))
        w = {"window": slug[-5:], "arm_scheduled": arm_sched,
             "arm_logged": arm_of.get(slug), "traded": bool(rep and rep.get("submitted")),
             "outcome": {1.0: "UP", 0.0: "DOWN"}.get(outcome),
             "outcome_source": "VENUE" if venue_settled else osrc,
             "settlement_status": "VENUE_SETTLED" if venue_settled else "PENDING_VENUE"}
        st = starts.get(slug) or {}
        if not w["traded"]:
            w["inactive_reason"] = (st.get("arm_error") or "NO_START_LOG").split(":")[0]
            windows.append(w)
            continue
        orders = rep["orders"]
        w["submitted"] = rep["submitted"]
        w["filled_orders"] = rep["filled_orders"]
        w["cancelled"] = rep["cancelled"]
        w["rejected"] = sum(1 for o in orders if o.get("venue_state") == "ORDER_STATE_REJECTED")
        w["venue_fees_usd"] = float(rep["venue_fees"]["total_usd"])
        fl = []
        for o in orders:
            q = float(o.get("filled_qty") or 0)
            if q <= 0:
                continue
            r = role.get(o["venue_order_id"], {})
            fl.append({"side": o["side"], "px": float(o["price"]),  # our side's limit; venue avgPx is quoted in UP terms for DOWN orders
                       "q": q, "t": ts(o["venue"]["lastTransactTime"]),
                       "accum": bool(r.get("accum")), "accum_q": r.get("accum_q"),
                       "p_up": r.get("p_up"), "mapped": bool(r)})
        fl.sort(key=lambda x: x["t"])
        first = next((x["side"] for x in fl if not x["accum"]), fl[0]["side"] if fl else None)
        for x in fl:
            x["role"] = ("ACCUM_SAME_SIDE" if x["accum"] and x["side"] == first else
                         "ACCUM_OTHER_SIDE" if x["accum"] else
                         "OPENING" if x["side"] == first else "COMPLETION")
            x["window"], x["arm"] = w["window"], arm_sched
            x["outcome"] = outcome
            x["net"] = None if outcome is None else settle(x["side"], x["px"], x["q"], outcome)
            mo = {}
            for h in (5, 30, 60):
                v = tape.nearest_after(slug, x["t"] + h, x["side"], within=10)
                m = A.mid(v)
                mo[h] = None if m is None else m - x["px"]
            x["markout"] = mo
        fills_all += fl
        inv = {s: sum(x["q"] for x in fl if x["side"] == s) for s in ("UP", "DOWN")}
        cost = {s: sum(x["q"] * x["px"] for x in fl if x["side"] == s) for s in ("UP", "DOWN")}
        w["inventory"] = {s: round(inv[s], 4) for s in inv}
        w["avg_px"] = {s: (round(cost[s] / inv[s], 4) if inv[s] else None) for s in inv}
        w["cost_usd"] = round(sum(cost.values()), 4)
        w["payoff_if_up"] = round(inv["UP"] - w["cost_usd"], 4)
        w["payoff_if_down"] = round(inv["DOWN"] - w["cost_usd"], 4)
        w["one_sided_qty"] = round(abs(inv["UP"] - inv["DOWN"]), 4)
        w["matched_qty"] = round(min(inv.values()), 4)
        w["by_role"] = {}
        for rname in ("OPENING", "COMPLETION", "ACCUM_SAME_SIDE", "ACCUM_OTHER_SIDE"):
            xs = [x for x in fl if x["role"] == rname]
            w["by_role"][rname] = {"fills": len(xs), "qty": round(sum(x["q"] for x in xs), 4),
                                   "net": None if outcome is None else round(sum(x["net"] for x in xs), 4)}
        w["net_provisional"] = None if outcome is None else round(
            sum(x["net"] for x in fl) - w["venue_fees_usd"], 4)
        w["unmapped_fills"] = sum(1 for x in fl if not x["mapped"])
        windows.append(w)

    for s in steps:
        slug = s.get("market")
        if slug not in slugs:
            continue
        arm = "BASELINE" if slugs.index(slug) % 2 == 0 else "ACCUMULATION"
        outcome, _ = A.infer_outcome(tape, slug)
        ae = s.get("accumulation_eval") or {}
        blocked[arm]["step_why:" + str(s.get("why"))] += 1
        if ae:
            blocked[arm]["accum_why:" + str(ae.get("why"))] += 1
        for r in s.get("refused") or []:
            blocked[arm]["refused:" + r] += 1
        for c in ae.get("candidates") or []:
            te = c.get("taker_eval") or {}
            if outcome is None or not te.get("px"):
                continue
            pay = outcome if c["side"] == "UP" else 1 - outcome
            taker.append({"arm": arm, "window": slug[-5:], "side": c["side"],
                          "executable": bool(te.get("executable")),
                          "model_ev": float(te["ev_per_ct"]),
                          "settled_per_ct": pay - float(te["px"]) - float(te.get("fee_per_ct") or 0)})
        if s.get("placed") and outcome is not None:
            for side, px, qty, oid in s["placed"]:
                q = s["p_up"] if side == "UP" else (1 - s["p_up"] if s.get("p_up") is not None else None)
                if q is not None:
                    calib.append((q, outcome if side == "UP" else 1 - outcome,
                                  role.get(oid, {}).get("accum", False)))

    def agg(xs):
        q = sum(x["q"] for x in xs)
        n = [x["net"] for x in xs if x["net"] is not None]
        return {"fills": len(xs), "qty": round(q, 4),
                "avg_px": round(sum(x["q"] * x["px"] for x in xs) / q, 4) if q else None,
                "net_usd": round(sum(n), 4) if n else None,
                "net_per_ct": round(sum(n) / q, 4) if q and n else None,
                "windows": len(set(x["window"] for x in xs))}

    by_arm_role = {}
    for arm in ("BASELINE", "ACCUMULATION"):
        for rname in ("ALL", "OPENING", "COMPLETION", "ACCUM_SAME_SIDE", "ACCUM_OTHER_SIDE"):
            xs = [x for x in fills_all if x["arm"] == arm and (rname == "ALL" or x["role"] == rname)]
            by_arm_role["%s/%s" % (arm, rname)] = agg(xs)
    arms = {}
    for arm in ("BASELINE", "ACCUMULATION"):
        ws = [w for w in windows if w["arm_scheduled"] == arm and w["traded"]]
        arms[arm] = {"windows_traded": len(ws),
                     "net_provisional_usd": round(sum(w["net_provisional"] or 0 for w in ws), 4),
                     "per_window": [w["net_provisional"] for w in ws],
                     "cost_usd": round(sum(w["cost_usd"] for w in ws), 4),
                     "submitted": sum(w["submitted"] for w in ws),
                     "filled_orders": sum(w["filled_orders"] for w in ws),
                     "cancelled": sum(w["cancelled"] for w in ws),
                     "rejected": sum(w["rejected"] for w in ws),
                     "matched_qty": round(sum(w["matched_qty"] for w in ws), 4),
                     "one_sided_qty": round(sum(w["one_sided_qty"] for w in ws), 4),
                     "win_win_windows": sum(1 for w in ws if w["payoff_if_up"] >= 0 and w["payoff_if_down"] >= 0)}
    bins = [0, .2, .4, .6, .8, 1.0001]
    cal = []
    for lo, hi in zip(bins, bins[1:]):
        xs = [c for c in calib if lo <= c[0] < hi]
        cal.append({"bin": "%.1f-%.1f" % (lo, min(hi, 1)), "n": len(xs),
                    "mean_q": round(sum(c[0] for c in xs) / len(xs), 3) if xs else None,
                    "hit": round(sum(c[1] for c in xs) / len(xs), 3) if xs else None,
                    "windows": None})
    mk = {}
    for rname in ("OPENING", "COMPLETION", "ACCUM_SAME_SIDE"):
        for h in (5, 30, 60):
            v = [x["markout"][h] * x["q"] for x in fills_all if x["role"] == rname and x["markout"][h] is not None]
            qq = sum(x["q"] for x in fills_all if x["role"] == rname and x["markout"][h] is not None)
            mk["%s/+%ds" % (rname, h)] = {"n": len(v), "qty_wtd_markout": round(sum(v) / qq, 4) if qq else None}
    tk = {}
    for arm in ("BASELINE", "ACCUMULATION"):
        for ex in (True, False):
            xs = [t for t in taker if t["arm"] == arm and t["executable"] is ex]
            pos = [t for t in xs if t["model_ev"] > 0]
            tk["%s/executable=%s" % (arm, ex)] = {
                "evals": len(xs), "model_ev_pos": len(pos),
                "settled_per_ct_mean_model_ev_pos": round(sum(t["settled_per_ct"] for t in pos) / len(pos), 4) if pos else None,
                "windows_model_ev_pos": len(set(t["window"] for t in pos))}
    out = {"labels": __doc__.strip().splitlines()[-4:],
           "windows": windows, "arms": arms, "by_arm_role": by_arm_role,
           "calibration_at_placement": cal, "markouts": mk,
           "taker_counterfactual": tk,
           "blocked": {k: dict(v.most_common(25)) for k, v in blocked.items()},
           "steps_seen": len(steps)}
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
