"""OFFLINE Friday-style Win-Win replay on real sports observations, 22-30
Nov 2026, with EV-justified same-side accumulation and selective taker
execution (completion AND offensive same-side) gated by fee-inclusive edge
against an INDEPENDENT fair. SIMULATED except the AS_RUN row.

    python3 -I winwin_taker_accum_replay.py <sports_evidence dir>

Inputs (sanitized evidence dataset, 1 Dec; not committed):
  maker fills      fills.csv (venue-reported; the only maker fills used:
                   no maker fill is invented)
  touch            RN1_QUOTE / RN1_JOIN_TOUCH / BEST_BID_QUOTE bid/ask,
                   books.jsonl.gz us_bid/us_ask, fills' book_*_before
  independent fair RN1_QUOTE.fair {lo,hi} (intl band) and the sportsbook
                   fair (SHARP_SHADOW.fair_yes,
                   RN1_QUOTE.fair_coverage.sportsbook_fair, age <= 120 s),
                   band = fair +- FAIR_HALF. NEVER the market's own price.
  settlement       markets.csv settle_px_yes (venue)

Rules (Friday 99e4a7bc3 shape; sports caps from the probe envelope):
  FG     unpaired cost per market <= $1.00 (size-down-to-fit)
  EVACC  a same-side maker add beyond pairing is kept only if
         fair_lo(side) - px - ADVERSE >= 0 (ADVERSE = sports calibrated
         0.029 per contract, 300 s); else refused
  TC     taker completion of the unpaired qty when heavy avg + ask + fee
         <= PAIR_CAP (0.96)
  TO     offensive taker same-side buy of CLIP at the ask when
         fair_lo(side) - ask - fee - ADVERSE >= EDGE, within FG and $6
         spend per market, at most one per 60 s per market
  FORCE  forced rebalancing: at the last observation, any unpaired qty is
         completed at the ask whatever the price (comparison only)
Fees: maker 0. Taker per contract = THETA * p * (1-p); THETA in
{0, 0.0695 (venue page, from 21 Nov; 70% API rebate not counted), 0.10}.
Held-out: markets split by a stable hash into halves A/B; for TO variants
EDGE is chosen on one half from {0.01, 0.02, 0.04} and reported on the
other; rule-only variants report each half separately.
"""
import csv
import glob
import gzip
import hashlib
import json
import os
import sys
from collections import defaultdict
from datetime import datetime

CAP_UNP, SPEND, PAIR_CAP, CLIP = 1.00, 6.00, 0.96, 2.0
ADVERSE, FAIR_HALF, SB_MAX_AGE = 0.029, 0.02, 120.0


def ts(x):
    return datetime.fromisoformat(str(x).replace("Z", "+00:00")).timestamp()


def fl(x):
    try:
        return None if x in (None, "") else float(x)
    except (TypeError, ValueError):
        return None


def load(E):
    fills, settle = [], {}
    obs = defaultdict(list)       # slug -> [t, bid, ask, fair_lo, fair_hi]
    for d in sorted(glob.glob(os.path.join(E, "campaigns", "*"))):
        for r in csv.DictReader(open(os.path.join(d, "markets.csv"))):
            if r["settle_px_yes"] not in ("", None):
                settle[r["slug"]] = float(r["settle_px_yes"])
        for r in csv.DictReader(open(os.path.join(d, "fills.csv"))):
            fills.append(dict(t=ts(r["t"]), slug=r["slug"], side=r["side"],
                              px=float(r["px"]), q=float(r["qty"]),
                              mk300=fl(r["markout_300s"])))
            b, a = fl(r["book_bid_before"]), fl(r["book_ask_before"])
            if b and a and 0 < b < a < 1:
                obs[r["slug"]].append([ts(r["t"]), b, a, None, None])
        sb = {}
        for name in ("events.jsonl.gz", "books.jsonl.gz"):
            p = os.path.join(d, name)
            if not os.path.exists(p):
                continue
            for line in gzip.open(p, "rt"):
                j = json.loads(line)
                s, t = j.get("slug"), j.get("t")
                if not s or not t:
                    continue
                t = ts(t)
                lo = hi = None
                if j.get("kind") == "SHARP_SHADOW" and fl(j.get("fair_yes")):
                    sb[s] = (t, fl(j["fair_yes"]))
                fa = j.get("fair") if isinstance(j.get("fair"), dict) else {}
                if fl(fa.get("lo")) and fl(fa.get("hi")):
                    lo, hi = fl(fa["lo"]), fl(fa["hi"])
                cov = j.get("fair_coverage") or {}
                if lo is None and fl(cov.get("sportsbook_fair")) and \
                        (fl(cov.get("sportsbook_age_s")) or 1e9) <= SB_MAX_AGE:
                    f_ = fl(cov["sportsbook_fair"])
                    lo, hi = f_ - FAIR_HALF, f_ + FAIR_HALF
                if lo is None and s in sb and t - sb[s][0] <= SB_MAX_AGE:
                    lo, hi = sb[s][1] - FAIR_HALF, sb[s][1] + FAIR_HALF
                b = fl(j.get("bid", j.get("us_bid")))
                a = fl(j.get("ask", j.get("us_ask")))
                if b and a and 0 < b < a < 1:
                    obs[s].append([t, b, a, lo, hi])
    for s in obs:
        obs[s].sort()
    return fills, settle, obs


def fair_at(ob, t):
    """Latest independent band at or before t, at most SB_MAX_AGE old."""
    best = None
    for o in ob:
        if o[0] > t:
            break
        if o[3] is not None:
            best = o
    if best and t - best[0] <= SB_MAX_AGE:
        return best[3], best[4]
    return None


class Mkt:
    def __init__(self):
        self.pos = {"YES": 0.0, "NO": 0.0}
        self.cost = {"YES": 0.0, "NO": 0.0}
        self.fees, self.takers, self.spend = 0.0, 0, 0.0
        self.last_to = -1e18

    def room(self, side, px):
        """Quantity that keeps unpaired cost <= CAP_UNP after buying side
        at px (pairing quantity included)."""
        o = "NO" if side == "YES" else "YES"
        pair = max(0.0, self.pos[o] - self.pos[side])
        if self.pos[side] + 1e-9 < self.pos[o]:
            return pair + max(0.0, CAP_UNP / px)
        avg = self.cost[side] / self.pos[side] if self.pos[side] else px
        cur = (self.pos[side] - self.pos[o]) * avg
        return max(0.0, (CAP_UNP - cur) / px)

    def buy(self, side, px, q, fee=0.0):
        self.pos[side] += q
        self.cost[side] += (px + fee) * q
        self.fees += fee * q
        self.spend += px * q


def fee(theta, p):
    return theta * p * (1 - p)


def run(v, fills, settle, obs, theta, edge, slugs):
    M = defaultdict(Mkt)
    ev = [(f["t"], 0, f) for f in fills if f["slug"] in slugs]
    for s in slugs:
        for o in obs.get(s, ()):
            ev.append((o[0], 1, (s, o)))
    ev.sort(key=lambda x: (x[0], x[1]))
    refused = adv_n = 0.0
    adv_sum = 0.0
    for t, k, x in ev:
        if k == 0:
            s, sd, px, q = x["slug"], x["side"], x["px"], x["q"]
            m = M[s]
            if "FG" in v:
                o = "NO" if sd == "YES" else "YES"
                pair_part = min(q, max(0.0, m.pos[o] - m.pos[sd]))
                extra = max(0.0, q - pair_part)
                keep_extra = min(extra, max(0.0, m.room(sd, px) - pair_part))
                if "EVACC" in v and keep_extra > 0:
                    fb = fair_at(obs.get(s, ()), t)
                    flo = None if fb is None else (
                        fb[0] if sd == "YES" else 1 - fb[1])
                    if flo is None or flo - px - ADVERSE < 0:
                        keep_extra = 0.0
                kq = min(q, pair_part + int(keep_extra * 100) / 100.0)
                refused += q - kq
                q = kq
            if q > 0:
                m.buy(sd, px, q)
                if x["mk300"] is not None:
                    adv_sum += x["mk300"] * q
                    adv_n += q
            continue
        s, (_t, b, a, lo, hi) = x
        m = M[s]
        y, n = m.pos["YES"], m.pos["NO"]
        if "TC" in v and abs(y - n) > 1e-9:
            h = "YES" if y > n else "NO"
            lt = "NO" if h == "YES" else "YES"
            p = a if lt == "YES" else 1 - b
            fe = fee(theta, p)
            if m.cost[h] / m.pos[h] + p + fe <= PAIR_CAP:
                m.buy(lt, p, abs(y - n), fe)
                m.takers += 1
                continue
        if "TO" in v and lo is not None and t - m.last_to >= 60:
            for sd, p, flo in (("YES", a, lo), ("NO", 1 - b, 1 - hi)):
                fe = fee(theta, p)
                if flo - p - fe - ADVERSE >= edge:
                    q = min(CLIP, m.room(sd, p),
                            max(0.0, (SPEND - m.spend) / p))
                    q = int(q * 100) / 100.0
                    if q > 0:
                        m.buy(sd, p, q, fe)
                        m.takers += 1
                        m.last_to = t
                        break
    if "FORCE" in v:
        for s, m in M.items():
            y, n = m.pos["YES"], m.pos["NO"]
            if abs(y - n) > 1e-9 and obs.get(s):
                _t, b, a, _l, _h = obs[s][-1]
                lt = "YES" if n > y else "NO"
                p = a if lt == "YES" else 1 - b
                m.buy(lt, p, abs(y - n), fee(theta, p))
                m.takers += 1
    tot = paired = 0.0
    per, ones = {}, 0
    for s, m in M.items():
        yv = settle[s]
        pq = min(m.pos["YES"], m.pos["NO"])
        avg = {k: (m.cost[k] / m.pos[k] if m.pos[k] else 0.0) for k in m.pos}
        pr = pq * (1 - avg["YES"] - avg["NO"])
        val = m.pos["YES"] * yv + m.pos["NO"] * (1 - yv) - \
            m.cost["YES"] - m.cost["NO"]
        paired += pr
        tot += val
        per[s] = round(val, 4)
        ones += abs(m.pos["YES"] - m.pos["NO"]) > 1e-9
    vals = sorted(per.values())
    return {"settled": round(tot, 3), "paired": round(paired, 3),
            "residual": round(tot - paired, 3),
            "fees_modelled": round(sum(m.fees for m in M.values()), 3),
            "taker_legs": sum(m.takers for m in M.values()),
            "contracts": round(sum(sum(m.pos.values()) for m in M.values()), 1),
            "markets": len(per),
            "worst": vals[0] if vals else 0.0,
            "worst3_sum": round(sum(vals[:3]), 3),
            "one_sided": int(ones), "maker_refused": round(refused, 1),
            "maker_markout300_c": round(100 * adv_sum / adv_n, 2)
            if adv_n else None,
            "per": per}


def half(s):
    return int(hashlib.sha1(s.encode()).hexdigest(), 16) % 2


VARIANTS = ["AS_RUN", "FG", "FG+EVACC", "FG+TC", "FG+EVACC+TC", "FG+TO",
            "FG+EVACC+TC+TO", "FG+EVACC+TC+TO+FORCE", "FG+FORCE", "FORCE"]


def main():
    E = sys.argv[1]
    fills, settle, obs = load(E)
    mk = sorted({f["slug"] for f in fills if f["slug"] in settle})
    A = {s for s in mk if half(s) == 0}
    B = set(mk) - A
    res = {"markets": len(mk), "A": len(A), "B": len(B),
           "markets_with_fair": sum(1 for s in mk if any(
               o[3] is not None for o in obs.get(s, ()))),
           "markets_with_touch": sum(1 for s in mk if obs.get(s)),
           "actual_fees_venue": "maker fills only on these campaigns; "
                                "fees_charged $0 (markets.csv)",
           "rewards": "PAID $0 on these markets; PENDING is not money"}
    for theta in (0.0, 0.0695, 0.10):
        key = "theta_%s" % theta
        res[key] = {}
        for v in VARIANTS:
            row = {}
            if "TO" in v:
                for train, test, nm in ((A, B, "heldout_B"),
                                        (B, A, "heldout_A")):
                    best = max((0.01, 0.02, 0.04), key=lambda e_: run(
                        v, fills, settle, obs, theta, e_, train)["settled"])
                    r = run(v, fills, settle, obs, theta, best, test)
                    r.pop("per")
                    row[nm] = dict(r, edge=best)
            else:
                for test, nm in ((A, "A"), (B, "B")):
                    r = run(v, fills, settle, obs, theta, 0.02, test)
                    r.pop("per")
                    row[nm] = r
            r = run(v, fills, settle, obs, theta, 0.02, set(mk))
            r.pop("per")
            row["all"] = r
            res[key][v] = row
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
