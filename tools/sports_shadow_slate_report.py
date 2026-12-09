#!/usr/bin/env python3
"""Per-slate interim report of the Sports Win-Win shadow.

OFFLINE AND READ-ONLY. Inputs are saved Railway `get-logs` dumps of the
sports service ({"deploy": [{"timestamp", "message"}, ...]}; PMUS_TWO_SIDED
lines) and, optionally, a settlement file {slug: yes_final_px} for markets
the engine held nothing in (the engine logs SETTLEMENT_RECORDED only for
markets with inventory). Optionally recorder dumps (PMUS_TRADE_ROWS) for
signed taker flow. It places nothing, opens no socket, reads no credential.

Labels: everything about shadow quotes is COUNTERFACTUAL (a touch is not a
fill); engine inventory is the engine's own book; settlement values are
SETTLEMENT ARITHMETIC; rewards are 0 unless credited. Never realized P&L.

Per market (slate = the date in the slug, else the UTC log date):
  * opening-price bucket of each config's first shadow quote;
  * acquisition-quality features at t0 = first shadow quote time:
    imbalance (top-of-book qty from L5_HYBRID_SHADOW inputs, side-signed),
    drift300_c (mid now vs 300 s before, cents, side-signed; `missing` when
    no observation within 10 s), spread, depth, signed taker flow over
    the previous 300 s (recorder trades; `missing` without them);
    pre-registered filters imb < -0.3 and drift300_c < -1;
  * counterfactual first-leg touch (strict: later ask on that side below
    the quote; touch: at or below) and its settlement value per contract;
  * Win-Win controller decisions: BUY/HOLD counts, refusal reasons, min
    floor_now; hybrid shadow admissible/rejection counts, ev_net;
  * engine inventory at the last record (stranded = unpaired contracts at
    settlement) and the settlement price.

  python3 tools/sports_shadow_slate_report.py sports_*.json \
      [--settlements settle.json] [--recorder rec_*.json] [--out report.json]
"""
from __future__ import annotations

import argparse
import bisect
import collections
import hashlib
import json
import re
import sys
from datetime import datetime
from decimal import Decimal as D

BUCKETS = ((1, 10), (11, 20), (21, 30), (31, 40), (41, 50), (51, 60),
           (61, 70), (71, 80), (81, 90), (91, 99))
NEAR_S = 10.0
DRIFT_S = 300.0


def ts(s):
    s = str(s).replace("Z", "+00:00")
    if "." in s:
        head, rest = s.split(".", 1)
        m = re.match(r"(\d+)(.*)", rest)
        s = head + "." + m.group(1)[:6] + m.group(2)
    return datetime.fromisoformat(s).timestamp()


def entries(paths):
    seen = set()
    for p in paths:
        try:
            with open(p) as fh:
                doc = json.load(fh)
        except Exception as e:                            # noqa: BLE001
            print(f"WARN unreadable {p}: {e}", file=sys.stderr)
            continue
        for e in doc.get("deploy", []):
            m = e.get("message", "")
            k = (e.get("timestamp"), hashlib.sha1(m.encode()).hexdigest())
            if k not in seen:
                seen.add(k)
                yield e.get("timestamp"), m


def body(m):
    try:
        return json.loads(m[m.index("{"):])
    except Exception:                                     # noqa: BLE001
        return None


def bucket(px_c):
    for lo, hi in BUCKETS:
        if lo <= px_c <= hi:
            return f"{lo}-{hi}"
    return "out_of_range"


def slate_of(slug, t):
    m = re.search(r"(\d{4}-\d{2}-\d{2})$", slug or "")
    return m.group(1) if m else datetime.utcfromtimestamp(t).date().isoformat()


def f(x):
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def _num(x):
    if isinstance(x, dict):
        x = x.get("value")
    return f(x)


class Market:
    def __init__(self):
        self.bbo = []          # (t, bid, ask) YES terms
        self.depth = []        # (t, bid_qty, ask_qty)
        self.first_quote = {}  # cfg -> (t, side, px)
        self.ww = collections.Counter()
        self.ww_reasons = collections.Counter()
        self.floor_min = None
        self.hs = collections.Counter()
        self.hs_rej = collections.Counter()
        self.ev = []
        self.pos = None
        self.cost = None
        self.settle = None
        self.n_ww = self.n_hs = 0


def load(paths):
    mk = collections.defaultdict(Market)
    for stamp, m in entries(paths):
        if not m.startswith("PMUS_TWO_SIDED"):
            continue
        b = body(m)
        if not b:
            continue
        kind, slug = b.get("kind"), b.get("slug")
        if not slug:
            continue
        t = ts(b.get("t") or stamp)
        x = mk[slug]
        if kind == "WINWIN_SHADOW":
            x.n_ww += 1
            bid, ask = f(b.get("bid")), f(b.get("ask"))
            if bid is not None and ask is not None:
                x.bbo.append((t, bid, ask))
            for cfg, c in (b.get("configs") or {}).items():
                if cfg in x.first_quote:
                    continue
                for side, q in ((c or {}).get("quotes") or {}).items():
                    if q:
                        x.first_quote[cfg] = (t, side, f(q[0]))
                        break
        elif kind == "L5_HYBRID_SHADOW":
            x.n_hs += 1
            inp = b.get("inputs") or {}
            bid, ask = _num(inp.get("bid")), _num(inp.get("ask"))
            if bid is not None and ask is not None:
                x.bbo.append((t, bid, ask))
            bq, aq = _num(inp.get("depth_bid_qty")), _num(inp.get("depth_ask_qty"))
            if bq is not None or aq is not None:
                x.depth.append((t, bq or 0.0, aq or 0.0))
            for a in b.get("alternatives") or ():
                x.hs["admissible" if a.get("admissible") else "rejected"] += 1
                if a.get("rejection"):
                    x.hs_rej[str(a["rejection"]).split(":")[0]] += 1
                if f(a.get("ev_net")) is not None:
                    x.ev.append(f(a["ev_net"]))
            w = b.get("winwin_controller") or {}
            if w:
                if w.get("error"):
                    x.ww["error"] += 1
                else:
                    x.ww[w.get("action") or "?"] += 1
                    for al in w.get("alternatives") or ():
                        if al.get("decision") == "REFUSE":
                            for r in str(al.get("reason") or "").split(";"):
                                if r:
                                    x.ww_reasons[r] += 1
                    fl = f(w.get("floor_now"))
                    if fl is not None:
                        x.floor_min = fl if x.floor_min is None else min(x.floor_min, fl)
            if b.get("pos"):
                x.pos, x.cost = b.get("pos"), b.get("cost")
        elif kind == "SETTLEMENT_RECORDED":
            x.settle = f(b.get("px"))
    for x in mk.values():
        x.bbo.sort()
        x.depth.sort()
    return mk


def load_trades(paths):
    out = collections.defaultdict(list)
    for _, m in entries(paths):
        if not m.startswith("PMUS_TRADE_ROWS"):
            continue
        b = body(m) or {}
        for slug, rows in (b.get("markets") or {}).items():
            for r in rows:
                t = r.get("trade_time")
                try:
                    t = ts(t) if t else f(r.get("t"))
                except Exception:                         # noqa: BLE001
                    t = f(r.get("t"))
                q, d = f(r.get("qty")), str(r.get("dir") or "").upper()
                if t is None or q is None:
                    continue
                out[slug].append((t, q if d.startswith("B") else -q))
    for v in out.values():
        v.sort()
    return out


def near(series, t, within=NEAR_S):
    if not series:
        return None
    ks = [s[0] for s in series]
    i = bisect.bisect_left(ks, t)
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(series) and abs(series[j][0] - t) <= within:
            if best is None or abs(series[j][0] - t) < abs(best[0] - t):
                best = series[j]
    return best


def features(x, t0, side, trades):
    sg = 1 if side == "YES" else -1
    now, then = near(x.bbo, t0), near(x.bbo, t0 - DRIFT_S)
    dep = near(x.depth, t0)
    out = {"spread_c": None, "imb": "missing", "depth_bid": None,
           "depth_ask": None, "drift300_c": "missing", "flow300": "missing"}
    if now:
        out["spread_c"] = round(100 * (now[2] - now[1]), 2)
    if dep:
        bq, aq = dep[1], dep[2]
        out["depth_bid"], out["depth_ask"] = bq, aq
        out["imb"] = round(sg * (bq - aq) / (bq + aq), 4) if bq + aq > 0 else 0.0
    if now and then:
        out["drift300_c"] = round(100 * sg * ((now[1] + now[2]) / 2 - (then[1] + then[2]) / 2), 3)
    if trades is not None:
        out["flow300"] = round(sg * sum(q for t, q in trades if t0 - DRIFT_S <= t < t0), 4)
    out["flag_imb"] = isinstance(out["imb"], float) and out["imb"] < -0.3
    out["flag_drift"] = isinstance(out["drift300_c"], float) and out["drift300_c"] < -1
    return out


def touch(x, t0, side, px):
    """COUNTERFACTUAL: was the shadow bid reached after t0 (YES bid px fills
    when a later YES ask <= px; NO bid px when a later YES bid >= 1 - px)."""
    strict = tch = False
    for t, bid, ask in x.bbo:
        if t <= t0:
            continue
        a_side = ask if side == "YES" else 1 - bid
        if a_side <= px + 1e-9:
            tch = True
        if a_side < px - 1e-9:
            strict = True
    return strict, tch


def report(paths, settlements=None, rec_paths=()):
    mk = load(paths)
    trades = load_trades(rec_paths) if rec_paths else None
    slates = collections.defaultdict(lambda: {"markets": {}})
    for slug, x in sorted(mk.items()):
        if not (x.n_ww or x.n_hs):
            continue
        t_any = (x.bbo[0][0] if x.bbo else 0.0)
        settle = x.settle if x.settle is not None else (settlements or {}).get(slug)
        legs = {}
        for cfg, (t0, side, px) in sorted(x.first_quote.items()):
            strict, tch = touch(x, t0, side, px)
            payout = None if settle is None else (settle if side == "YES" else 1 - settle)
            legs[cfg] = {"t0": t0, "side": side, "px": px,
                         "bucket": bucket(round(px * 100)),
                         "features": features(x, t0, side, None if trades is None else trades.get(slug, [])),
                         "touch_strict": strict, "touch": tch,
                         "settle_value_per_contract": None if payout is None else round(payout - px, 4),
                         "label": "COUNTERFACTUAL shadow first leg; touch is not a fill"}
        pos = x.pos or {}
        stranded = None
        if pos:
            y, n = f(_num(pos.get("YES"))) or 0.0, f(_num(pos.get("NO"))) or 0.0
            stranded = {"unpaired_qty": abs(y - n), "side": "YES" if y > n else "NO" if n > y else None}
            if settle is not None and x.cost:
                cy, cn = f(_num(x.cost.get("YES"))) or 0.0, f(_num(x.cost.get("NO"))) or 0.0
                stranded["engine_settlement_value_usd"] = round(y * settle + n * (1 - settle) - cy - cn, 4)
                stranded["label"] = "ENGINE inventory, settlement arithmetic; not realized until redeemed"
        slates[slate_of(slug, t_any)]["markets"][slug] = {
            "records": {"WINWIN_SHADOW": x.n_ww, "L5_HYBRID_SHADOW": x.n_hs},
            "settlement_yes_px": settle,
            "first_legs": legs,
            "winwin_controller": {"actions": dict(x.ww), "refusals": dict(x.ww_reasons.most_common(10)),
                                  "floor_now_min": x.floor_min},
            "hybrid_shadow": {"alternatives": dict(x.hs), "rejections": dict(x.hs_rej.most_common(10)),
                              "ev_net_mean": round(sum(x.ev) / len(x.ev), 5) if x.ev else None},
            "engine_inventory": stranded}
    for s in slates.values():
        ms = s["markets"].values()
        legs = [l for m in ms for l in m["first_legs"].values()]
        by_b = collections.defaultdict(lambda: {"n": 0, "touch": 0, "strict": 0, "settled": 0, "value_sum": 0.0})
        for l in legs:
            b = by_b[l["bucket"]]
            b["n"] += 1
            b["touch"] += l["touch"]
            b["strict"] += l["touch_strict"]
            if l["touch_strict"] and l["settle_value_per_contract"] is not None:
                b["settled"] += 1
                b["value_sum"] = round(b["value_sum"] + l["settle_value_per_contract"], 4)
        flt = {}
        for k in ("flag_imb", "flag_drift"):
            sel = [l for l in legs if l["features"][k] and l["touch_strict"] and l["settle_value_per_contract"] is not None]
            rest = [l for l in legs if not l["features"][k] and l["touch_strict"] and l["settle_value_per_contract"] is not None]
            flt[k] = {"flagged_n": len(sel), "flagged_value": round(sum(l["settle_value_per_contract"] for l in sel), 4),
                      "unflagged_n": len(rest), "unflagged_value": round(sum(l["settle_value_per_contract"] for l in rest), 4)}
        s["summary"] = {
            "markets": len(s["markets"]),
            "settled_markets": sum(1 for m in ms if m["settlement_yes_px"] is not None),
            "markets_with_winwin_shadow": sum(1 for m in ms if m["records"]["WINWIN_SHADOW"]),
            "controller_errors": sum(m["winwin_controller"]["actions"].get("error", 0) for m in ms),
            "first_legs_by_bucket_strict_settled": dict(sorted(by_b.items())),
            "pre_registered_filters": flt,
            "rewards_usd": 0,
            "label": "SHADOW / COUNTERFACTUAL; settlement arithmetic; not P&L"}
    return dict(sorted(slates.items()))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--settlements")
    ap.add_argument("--recorder", nargs="*", default=[])
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    st = None
    if a.settlements:
        with open(a.settlements) as fh:
            st = {k: float(v) for k, v in json.load(fh).items()}
    r = report(a.logs, st, a.recorder)
    txt = json.dumps(r, indent=1, default=str)
    if a.out:
        with open(a.out, "w") as fh:
            fh.write(txt)
    else:
        print(txt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
