#!/usr/bin/env python3
"""Test F-soccer of reports/evidence/rn1_maker_followups_20261205/PREREGISTRATION.md (HYPOTHETICAL).

Book-only PMUS soccer frames (rec_tennis `tri_*` files: rows with slug, tu, ub3/ua3 3-level ladders, lv, per, sc).
No trade prints exist, so two fill bounds:
  FRONT_OPT  fill when the displayed size at our price falls below the size at placement, or the best bid
             leaves our level downwards, within 300 s (upper bound: every decrease is treated as a fill to us)
  BACK_PESS  fill only when the own-side best ask reaches our price or lower within 300 s (trade-through)
Placement: per market, per side, at most one every 30 s, own best bid 0.80..0.98, 1 share at that bid.
Abandoned when the own best bid moves >= 2 ticks above our price before a fill.
mo60 = own mid 60 s after the fill - price; settled = public settlementPx (YES) / 1 - settlementPx (NO) - price.

usage: rn1_followups_soccer.py SETTLEMENTS_JSON OUT_TXT OUT_JSON FRAME_JSONL_GZ...
"""
import gzip
import json
import sys
from collections import defaultdict

SOCCER = ("atc-", "asc-")


def load(files):
    B = defaultdict(list)
    for fn in files:
        with gzip.open(fn, "rt") as fh:
            for ln in fh:
                if '"atc-' not in ln and '"asc-' not in ln:
                    continue
                r = json.loads(ln)
                s = r.get("slug", "")
                if not s.startswith(SOCCER) or "tu" not in r or not r.get("ub3") or not r.get("ua3"):
                    continue
                if r.get("us") not in (None, "MARKET_STATE_OPEN"):
                    continue
                B[s].append((float(r["tu"]), [(float(p), float(q)) for p, q in r["ub3"]],
                             [(float(p), float(q)) for p, q in r["ua3"]], bool(r.get("lv"))))
    for s in B:
        B[s].sort(key=lambda x: x[0])
        # de-duplicate identical timestamps
        B[s] = [x for i, x in enumerate(B[s]) if i == 0 or x[0] != B[s][i - 1][0]]
    return B


def side_view(snap, side):
    """own-side (bid ladder, ask ladder) as (price, size) lists, best first."""
    t, b, a, lv = snap
    if side == "YES":
        return b, a
    return [(round(1 - p, 4), q) for p, q in a], [(round(1 - p, 4), q) for p, q in b]


def size_at(ladder, px):
    for p, q in ladder:
        if abs(p - px) < 1e-9:
            return q
    return 0.0


def main():
    set_fn, out, out_json = sys.argv[1:4]
    S = json.load(open(set_fn))
    S = S.get("markets", S)
    B = load(sys.argv[4:])
    res = {"markets_on_tape": sorted(B), "placements": [], "note": "HYPOTHETICAL; book-only bounds"}
    for s, L in B.items():
        st = S.get(s, {})
        spx = float(st["settlementPx"]) if st.get("state") == "MARKET_STATE_EXPIRED" and st.get("settlementPx") is not None else None
        for side in ("YES", "NO"):
            last = -1e18
            for i, snap in enumerate(L):
                t = snap[0]
                bids, asks = side_view(snap, side)
                if not bids or t - last < 30:
                    continue
                px, q0 = bids[0]
                if not (0.80 <= px <= 0.98):
                    continue
                last = t
                fr = bk = None
                ab = False
                for snap2 in L[i + 1:]:
                    t2 = snap2[0]
                    if t2 - t > 300:
                        break
                    b2, a2 = side_view(snap2, side)
                    if b2 and b2[0][0] >= px + 0.02 - 1e-9:
                        ab = True
                        break
                    if fr is None and b2 and (b2[0][0] < px - 1e-9 or size_at(b2, px) < q0):
                        fr = t2
                    if bk is None and a2 and a2[0][0] <= px + 1e-9:
                        bk = t2
                    if fr is not None and bk is not None:
                        break

                def mid_after(tf):
                    m = None
                    for snap3 in L:
                        if snap3[0] > tf + 60:
                            break
                        b3, a3 = side_view(snap3, side)
                        if b3 and a3:
                            m = (b3[0][0] + a3[0][0]) / 2
                    return m
                rec = {"slug": s, "side": side, "t0": t, "px": px, "live": snap[3], "abandoned": ab}
                for name, tf in (("FRONT_OPT", fr), ("BACK_PESS", bk)):
                    if tf is None:
                        rec[name] = None
                        continue
                    m = mid_after(tf)
                    own = None if spx is None else (spx if side == "YES" else 1 - spx)
                    rec[name] = {"t": tf, "mo60": None if m is None else m - px,
                                 "settled": None if own is None else own - px}
                res["placements"].append(rec)
    P = res["placements"]
    lines = ["F-soccer: PMUS soccer favourite maker, book-only bounds (HYPOTHETICAL; markouts are not P&L)",
             f"soccer markets on any PMUS book tape: {len(B)} ({', '.join(sorted(B))})",
             f"placements (own bid 0.80-0.98): {len(P)} in {len({p['slug'] for p in P})} markets; "
             f"in-game (lv) {sum(1 for p in P if p['live'])}"]
    summ = {}
    for name in ("FRONT_OPT", "BACK_PESS"):
        F = [p for p in P if p[name]]
        mk = len({p["slug"] for p in F})
        mo = [p[name]["mo60"] for p in F if p[name]["mo60"] is not None]
        sv = [p[name]["settled"] for p in F if p[name]["settled"] is not None]
        summ[name] = {"fills": len(F), "markets": mk, "pfill": len(F) / len(P) if P else None,
                      "mo60_c": 100 * sum(mo) / len(mo) if mo else None,
                      "settled_c": 100 * sum(sv) / len(sv) if sv else None,
                      "verdict": "BLOCKED (insufficient sample: < 30 fills in 10 markets)" if (len(F) < 30 or mk < 10)
                      else "see rule"}
        d = summ[name]
        lines.append(f"  {name}: fills {d['fills']} in {mk} mkts; P(fill) "
                     f"{'n/a' if d['pfill'] is None else round(d['pfill'], 3)}; mo60 "
                     f"{'n/a' if d['mo60_c'] is None else round(d['mo60_c'], 2)}c; settled "
                     f"{'n/a' if d['settled_c'] is None else round(d['settled_c'], 2)}c (descriptive only) -> {d['verdict']}")
    res["summary"] = summ
    lines.append("Verdict follows the pre-registered sample rule; with 2 matches the point values are anecdotes, "
                 "not estimates.")
    open(out, "w").write("\n".join(lines) + "\n")
    json.dump(res, open(out_json, "w"), indent=1)
    print("\n".join(lines))


if __name__ == "__main__":
    main()
