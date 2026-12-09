"""Sports fill-model calibration on CONFIRMED Sports order outcomes.

OFFLINE. Mirrors queue_calib.py (BTC5m) for the Sports lane.
Inputs (scratch only, account data, never committed):
  --sports    Railway get-logs JSON pages of the Sports service
              (PMUS_TWO_SIDED ORDER / RN1_CANCEL / FILL / order_closed_by_venue)
  --markouts  Railway get-logs JSON pages filtered on FILL_MARKOUT
  --trades    Railway get-logs JSON pages of the recorder, PMUS_TRADE_ROWS
  --out       aggregate JSON (safe to commit: no order ids, no account data)

Per-order join: ORDER(t, slug, side, px, qty) -> first of FILL / RN1_CANCEL /
order_closed_by_venue by order id -> lifetime [t0, t1]. The recorder trade
tape for the same slug over [t0, t1+1s] is replayed under each fill model.

Models (BUY at px on side S; tape prices are the market's long/YES side,
S=NO maps to 1-p and a NO seller is a YES buyer):
  strict : a trade strictly through px, or the opposite top crossing px.
  touch  : strict, or ANY seller print AT px (queue ignored).
  riskadverse / prob_* : NOT RUN. They need displayed depth at px over time;
           the recorder's PMUS_BOOK_ROWS is filtered to BTC slugs and has
           no Sports rows, and PMUS_LADDER_ROWS is not deployed.
Labels: REPLAY / THEORETICAL. No queue position is published by the venue.
"""
import argparse
import bisect
import json
import statistics as st
from datetime import datetime

EPS = 1e-9


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def msgs(paths, prefix):
    for p in paths:
        for d in json.load(open(p)).get("deploy") or []:
            m = d.get("message") or ""
            if m.startswith(prefix):
                try:
                    yield json.loads(m[len(prefix):])
                except ValueError:
                    pass


def load_orders(paths):
    orders, end = {}, {}
    for r in msgs(paths, "PMUS_TWO_SIDED "):
        k, oid = r.get("kind"), r.get("order_id")
        if k == "ORDER" and oid and r.get("action") != "SELL":
            orders[oid] = dict(slug=r["slug"], side=r["side"], px=float(r["px"]),
                               qty=float(r["qty"]), t0=ts(r["t"]), phase=r.get("phase"),
                               stage=r.get("stage"), ticks_behind=r.get("ticks_behind_best_bid"))
        elif k in ("FILL", "RN1_CANCEL") and oid:
            e = end.setdefault(oid, {"fill_qty": 0.0, "t_fill": None, "t_end": None})
            if k == "FILL":
                e["fill_qty"] += float(r.get("qty") or 0)
                e["t_fill"] = min(filter(None, [e["t_fill"], ts(r["t"])]))
            else:
                e["t_end"] = min(filter(None, [e["t_end"], ts(r["t"])]))
    return orders, end


def load_tape(paths):
    seen, tape = set(), {}
    capped = {}
    for doc in msgs(paths, "PMUS_TRADE_ROWS "):
        for slug, rows in (doc.get("markets") or {}).items():
            if len(rows) >= (doc.get("cap_per_market") or 1e9):
                capped[slug] = capped.get(slug, 0) + 1
            for r in rows:
                key = (slug, r.get("trade_time"), r.get("px"), r.get("qty"), r.get("dir"))
                if key in seen:
                    continue
                seen.add(key)
                try:
                    tape.setdefault(slug, []).append(
                        (float(r["t"]), float(r["px"]), float(r["qty"]), r.get("dir"),
                         None if r.get("bid_at_trade") is None else float(r["bid_at_trade"]),
                         None if r.get("ask_at_trade") is None else float(r["ask_at_trade"])))
                except (TypeError, ValueError, KeyError):
                    pass
    for v in tape.values():
        v.sort()
    return tape, capped


def view(row, side):
    """(price, seller_at_side, side_bid, side_ask) of a tape row seen from `side`."""
    t, p, q, d, b, a = row
    if side == "YES":
        return p, d == "sell", b, a
    return round(1 - p, 4), d == "buy", (None if a is None else round(1 - a, 4)), \
        (None if b is None else round(1 - b, 4))


def simulate(rows, side, px, model):
    for row in rows:
        ps, seller, bid, ask = view(row, side)
        if ps < px - EPS or (ask is not None and ask <= px + EPS):
            return row[0]
        if model == "touch" and seller and abs(ps - px) < EPS:
            return row[0]
    return None


def mid_at(rows_all, times, t, side):
    i = bisect.bisect_right(times, t) - 1
    if i < 0:
        return None
    _, _, b, a = view(rows_all[i], side)
    return None if b is None or a is None else (b + a) / 2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sports", nargs="+"); ap.add_argument("--markouts", nargs="*", default=[])
    ap.add_argument("--trades", nargs="+"); ap.add_argument("--out")
    a = ap.parse_args()
    orders, end = load_orders(a.sports)
    tape, capped = load_tape(a.trades)
    tt = {s: [r[0] for r in v] for s, v in tape.items()}
    span = {s: (v[0][0], v[-1][0]) for s, v in tape.items()}

    cov = dict(orders_logged=len(orders), with_outcome=0, tape_market=0, tape_covered=0,
               filled_confirmed_total=sum(1 for e in end.values() if e["fill_qty"] > 0))
    q = []
    for oid, o in orders.items():
        e = end.get(oid)
        if not e or (e["t_end"] is None and e["t_fill"] is None):
            continue
        cov["with_outcome"] += 1
        if o["slug"] not in tape:
            continue
        cov["tape_market"] += 1
        t1 = e["t_fill"] if e["fill_qty"] > 0 else e["t_end"]
        lo, hi = span[o["slug"]]
        if not (lo <= o["t0"] and hi >= t1):
            continue
        cov["tape_covered"] += 1
        q.append(dict(o, t1=t1, y=e["fill_qty"] > 0))
    res = {"coverage": cov, "label": "OFFLINE CALIBRATION / REPLAY; no queue position is published",
           "tape_capped_emissions_in_covered_markets": {s: capped.get(s, 0) for s in sorted({r["slug"] for r in q})},
           "covered_markets": len({r["slug"] for r in q}),
           "covered_order_seconds": round(sum(r["t1"] - r["t0"] for r in q), 1),
           "by_model": {}, "phantom_fill_markout": {}}
    for m in ("strict", "touch"):
        tp = fp = tn = fn = 0; mo = {5: [], 60: []}
        for r in q:
            s, v = r["slug"], tape[r["slug"]]
            i0, i1 = bisect.bisect_right(tt[s], r["t0"]), bisect.bisect_right(tt[s], r["t1"] + 1.0)
            tf = simulate(v[i0:i1], r["side"], r["px"], m)
            p = tf is not None
            tp += p and r["y"]; fp += p and not r["y"]; tn += (not p) and not r["y"]; fn += (not p) and r["y"]
            if p:
                for h in mo:
                    mid = mid_at(v, tt[s], tf + h, r["side"])
                    if mid is not None:
                        mo[h].append(mid - r["px"])
        n = tp + fp + tn + fn
        sens = tp / (tp + fn) if tp + fn else None
        spec = tn / (tn + fp) if tn + fp else None
        res["by_model"][m] = dict(n=n, tp=tp, fp=fp, tn=tn, fn=fn,
                                  accuracy=round((tp + tn) / n, 3) if n else None,
                                  sensitivity=None if sens is None else round(sens, 3),
                                  specificity=None if spec is None else round(spec, 3),
                                  balanced_accuracy=None if sens is None or spec is None else round((sens + spec) / 2, 3),
                                  predicted_fill_rate=round((tp + fp) / n, 3) if n else None,
                                  actual_fill_rate=round((tp + fn) / n, 3) if n else None)
        res["phantom_fill_markout"][m] = {
            f"mo_{h}s": dict(n=len(x), mean=round(st.mean(x), 4) if x else None,
                             median=round(st.median(x), 4) if x else None) for h, x in mo.items()}
    for m in ("riskadverse", "prob_pow2", "prob_pow3", "prob_log", "prob_pow3_3"):
        res["by_model"][m] = "NOT_RUN: no Sports depth-at-price tape (PMUS_BOOK_ROWS is BTC-filtered)"
    # confirmed-fill toxicity from the Sports service's own FILL_MARKOUT (no tape needed)
    fm = [r for r in msgs(a.markouts, "PMUS_TWO_SIDED ") if r.get("kind") == "FILL_MARKOUT"]
    seen = set(); tox = {}
    for r in fm:
        k = (r.get("order_id"), r.get("t"))
        if k in seen:
            continue
        seen.add(k)
        for grp in ("ALL", "role=" + str(r.get("role")), "phase=" + str(r.get("phase"))):
            for h, v in (r.get("h") or {}).items():
                if v and v.get("markout") is not None:
                    tox.setdefault(grp, {}).setdefault(h, []).append(float(v["markout"]))
    res["confirmed_fill_markout"] = {
        g: {f"h{h}s": dict(n=len(x), mean=round(st.mean(x), 4), median=round(st.median(x), 4),
                            frac_negative=round(sum(1 for y in x if y < 0) / len(x), 3))
            for h, x in sorted(d.items(), key=lambda kv: int(kv[0]))}
        for g, d in sorted(tox.items())}
    res["confirmed_fill_markout_n_fills"] = len(seen)
    json.dump(res, open(a.out, "w"), indent=1, sort_keys=True)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
