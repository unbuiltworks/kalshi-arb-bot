#!/usr/bin/env python3
"""Front-of-queue go/no-go harness (RN1 maker report, proposal 1). Research only, offline, HYPOTHETICAL.

Question: if our sports maker bids are FIRST at their price level and keep that priority, is the 60 s markout
of their fills >= 0? Proposal 1 of reports/rn1_maker_execution_20261205.md:
    GO  iff  FRONT mo60 >= 0 c/share  AND  its 90% market-bootstrap lower bound > -0.5 c,  in BOTH time halves
    BLOCKED if a half has < 30 FRONT fills or < 10 markets with fills;  NO-GO otherwise.

One command once raw sports book deltas exist:
    python3 scripts/reference_traders/rn1_front_queue_harness.py \
        --books BOOKS.jsonl.gz [--book-format snapshot|deltas] --trades TRADES.jsonl.gz \
        --settle SETTLE.json --out OUT_DIR [--families tennis,"table tennis","TT props"]
    python3 scripts/reference_traders/rn1_front_queue_harness.py --selftest OUT_DIR   (synthetic known answers)

Inputs (JSON lines, .gz allowed):
  books  snapshot: {"t", "slug", "bids": [[px, size], ...] best first, "asks": [[px, size], ...] best first}
                   (keys "ub3"/"ua3" are accepted as aliases; prices/sizes may be strings)
         deltas:   {"t", "slug", "side": "bid"|"ask", "px", "size"}  size = new ABSOLUTE size at that level
                   (0 removes it); rows are folded into a full book and one state is emitted per (slug, t).
                   A venue whose deltas are relative changes needs a 10-line adapter into this form.
  trades {"t", "slug", "px", "qty", "dir"}  dir = TAKER direction on the YES/outcome-0 book: "sell" hits bids,
         "buy" lifts asks. Prices are YES prices.
  settle {slug: px} | {slug: {"settlementPx": px, "state": ...}} | {"markets": {...}} | {slug: {"up_won": bool}}
         (only state MARKET_STATE_EXPIRED is used when a state is present)

Model (per market, per side: YES bids, and NO bids = 1 - YES asks):
  queue ahead of us falls with (a) taker prints at our price, FIFO, and (b) cancels: any fall in displayed size
  at our level beyond the prints since the previous state; cancels hit the queue ahead pro rata
  (--cancel-ahead {prorata, none, all}). Adds go behind us. A print below our price (a sweep) or an own-side ask
  at or below our price fills us at once. If the level empties while we are still queued, we are alone at the top.
  Priority is held: no cancel/replace unless the own best bid moves >= 2 ticks above our price (abandon) or the
  order has rested --hold seconds (default 300).
Policies (1 share; at most one placement per market, side and policy every 30 s; own bid in [--pmin, --pmax]):
  FRONT_IMPROVE  spread >= 2 ticks: bid one tick above the best bid; we form the level, queue ahead 0 (PRIMARY)
  FRONT_NEWLEVEL the own best bid has just improved (a new level): join it behind the creator's displayed size
  BACK_JOIN      join the touch behind the whole displayed size, at the same placement clock
  CONTROL        BACK_JOIN at volume-weighted random times (trade prints drawn by size) in the same markets and
                 sides, as many as FRONT_IMPROVE placed there; --control-reps repetitions (seed 11)
Outputs per policy: placements, P(fill), SURVIVED share (our level still displayed at the next state after the
fill), mo60 (own mid 60 s after the fill - price), settled (own payout - price), by family and halves (median
placement time), 90% market bootstrap (1,000 draws, seed 3). Report: OUT_DIR/front_queue_harness.{md,json}.
"""
import argparse
import bisect
import gzip
import json
import math
import os
import random
from collections import defaultdict

TICK = 0.01
EPS = 1e-9
POLICIES = ("FRONT_IMPROVE", "FRONT_NEWLEVEL", "BACK_JOIN")


def _open(fn):
    return gzip.open(fn, "rt") if fn.endswith(".gz") else open(fn)


def _lad(x):
    return [(float(p), float(q)) for p, q in (x or []) if float(q) > 0]


def family(slug):
    s = slug.lower()
    if s.startswith("cpc-btc"):
        return "BTC15m"
    if s.startswith(("tsc-", "astatc-")):
        return "TT props"
    if "setka" in s or "wtt" in s:
        return "table tennis"
    if s.startswith(("atc-", "asc-")):
        return "soccer"
    return "tennis" if s.startswith("aec-") else s.split("-")[0]


# ---------------------------------------------------------------- loading
def load_books(fn, fmt):
    B = defaultdict(list)
    if fmt == "snapshot":
        with _open(fn) as fh:
            for ln in fh:
                r = json.loads(ln)
                if "slug" not in r or "t" not in r and "tu" not in r:
                    continue
                bids, asks = _lad(r.get("bids", r.get("ub3"))), _lad(r.get("asks", r.get("ua3")))
                B[r["slug"]].append((float(r.get("t", r.get("tu"))), bids, asks))
    else:
        rows = []
        with _open(fn) as fh:
            for ln in fh:
                r = json.loads(ln)
                rows.append((float(r["t"]), r["slug"], r["side"], float(r["px"]), float(r["size"])))
        rows.sort(key=lambda x: (x[1], x[0]))
        book = defaultdict(lambda: ({}, {}))
        for i, (t, s, side, px, sz) in enumerate(rows):
            lv = book[s][0 if side == "bid" else 1]
            if sz > 0:
                lv[round(px, 4)] = sz
            else:
                lv.pop(round(px, 4), None)
            nxt = rows[i + 1] if i + 1 < len(rows) else None
            if nxt is None or nxt[1] != s or nxt[0] != t:
                b, a = book[s]
                B[s].append((t, sorted(b.items(), reverse=True), sorted(a.items())))
    for s in B:
        B[s].sort(key=lambda x: x[0])
    return B


def load_trades(fn):
    T = defaultdict(list)
    with _open(fn) as fh:
        for ln in fh:
            r = json.loads(ln)
            d = str(r.get("dir", "")).lower()
            if d not in ("buy", "sell"):
                continue
            T[r["slug"]].append((float(r["t"]), float(r["px"]), float(r["qty"]), d))
    for s in T:
        T[s].sort()
    return T


def load_settle(fn):
    d = json.load(open(fn))
    d = d.get("markets", d)
    out = {}
    for s, v in d.items():
        try:
            if isinstance(v, dict):
                if "up_won" in v and v["up_won"] is not None:
                    out[s] = 1.0 if v["up_won"] else 0.0
                    continue
                if v.get("state") not in (None, "MARKET_STATE_EXPIRED"):
                    continue
                px = v.get("settlementPx")
                px = px.get("value") if isinstance(px, dict) else px
                if px is not None:
                    out[s] = float(px)
            elif v is not None:
                out[s] = float(v)
        except (TypeError, ValueError):
            pass
    return out


# ---------------------------------------------------------------- model
def view(state, side):
    _, b, a = state
    if side == "YES":
        return b, a
    return [(round(1 - p, 4), q) for p, q in a], [(round(1 - p, 4), q) for p, q in b]


def size_at(lad, px):
    for p, q in lad:
        if abs(p - px) < EPS:
            return q
    return 0.0


def own_print(tr, side):
    """(own price, qty) if the print hits the own-side bids, else None."""
    t, px, q, d = tr
    if side == "YES" and d == "sell":
        return px, q
    if side == "NO" and d == "buy":
        return round(1 - px, 4), q
    return None


def simulate(states, st_t, trades, tr_t, side, t0, px, ahead, hold, cancel_mode):
    """returns (fill_t | None, abandoned, fill_class | None)."""
    i = bisect.bisect_right(st_t, t0)
    j = bisect.bisect_right(tr_t, t0)
    L = size_at(view(states[i - 1], side)[0], px) if i > 0 else 0.0
    if ahead == 0:
        L = 0.0
    traded = 0.0
    fill = None
    while True:
        ts = st_t[i] if i < len(states) else math.inf
        tt = tr_t[j] if j < len(trades) else math.inf
        t = min(ts, tt)
        if t == math.inf or t - t0 > hold:
            return None, False, None
        if tt <= ts:
            j += 1
            op = own_print(trades[j - 1], side)
            if op is None or op[0] > px + EPS:
                continue
            if op[0] < px - EPS or op[1] > ahead + EPS:
                fill = t
                break
            ahead -= op[1]
            traded += op[1]
            continue
        bids, asks = view(states[i], side)
        i += 1
        bb = bids[0][0] if bids else 0.0
        if bb >= px + 2 * TICK - EPS:
            return None, True, None
        if asks and asks[0][0] <= px + EPS:
            fill = t
            break
        S = size_at(bids, px)
        if bb < px - EPS:
            ahead = 0.0
        elif S < L:
            canc = max(0.0, L - S - traded)
            if cancel_mode == "all":
                ahead = max(0.0, ahead - canc)
            elif cancel_mode == "prorata" and L > 0:
                ahead = max(0.0, ahead - canc * min(1.0, ahead / L))
        L, traded = S, 0.0
    k = bisect.bisect_right(st_t, fill)
    fc = None
    if k < len(states):
        b2 = view(states[k], side)[0]
        fc = "SURVIVED" if (b2 and abs(b2[0][0] - px) < EPS and size_at(b2, px) > 0) else "EMPTIED"
    return fill, False, fc


def mid_at(states, st_t, side, t):
    k = bisect.bisect_right(st_t, t) - 1
    while k >= 0:
        b, a = view(states[k], side)
        if b and a:
            return (b[0][0] + a[0][0]) / 2
        k -= 1
    return None


def run(B, T, SET, a):
    rows = []
    rng = random.Random(11)
    for s, states in B.items():
        if a.families and family(s) not in a.families:
            continue
        st_t = [x[0] for x in states]
        trades = T.get(s, [])
        tr_t = [x[0] for x in trades]
        t_end = st_t[-1]

        def place(policy, side, t0, px, ahead, rep=None):
            f, ab, fc = simulate(states, st_t, trades, tr_t, side, t0, px, ahead, a.hold, a.cancel_ahead)
            r = {"slug": s, "fam": family(s), "side": side, "policy": policy, "t0": t0, "px": px, "ahead0": ahead,
                 "filled": f is not None, "abandoned": ab, "rep": rep}
            if f is not None:
                m = mid_at(states, st_t, side, f + 60) if f + 60 <= t_end else None
                own = SET.get(s)
                own = None if own is None else (own if side == "YES" else 1 - own)
                r.update(wait=f - t0, fc=fc, mo60=None if m is None else m - px,
                         settled=None if own is None else own - px)
            rows.append(r)

        for side in ("YES", "NO"):
            last = {p: -math.inf for p in POLICIES}
            prev_bb = None
            n_front = 0
            for k, stt in enumerate(states):
                t0 = stt[0]
                bids, asks = view(stt, side)
                if not bids or not asks:
                    prev_bb = None
                    continue
                bb, ba = bids[0][0], asks[0][0]
                if t0 + a.hold > t_end:
                    break
                if a.pmin <= bb <= a.pmax:
                    if ba - bb >= 2 * TICK - EPS and t0 - last["FRONT_IMPROVE"] >= 30:
                        last["FRONT_IMPROVE"] = t0
                        n_front += 1
                        place("FRONT_IMPROVE", side, t0, round(bb + TICK, 4), 0.0)
                    if prev_bb is not None and bb > prev_bb + EPS and t0 - last["FRONT_NEWLEVEL"] >= 30:
                        last["FRONT_NEWLEVEL"] = t0
                        place("FRONT_NEWLEVEL", side, t0, bb, bids[0][1])
                    if t0 - last["BACK_JOIN"] >= 30:
                        last["BACK_JOIN"] = t0
                        place("BACK_JOIN", side, t0, bb, bids[0][1])
                prev_bb = bb
            # volume-weighted random JOIN controls, same count as FRONT_IMPROVE here
            cand = [x for x in trades if x[0] + a.hold <= t_end]
            if n_front and cand:
                w = [x[2] for x in cand]
                for rep in range(a.control_reps):
                    for tr in rng.choices(cand, weights=w, k=n_front):
                        k = bisect.bisect_right(st_t, tr[0]) - 1
                        if k < 0:
                            continue
                        bids, asks = view(states[k], side)
                        if bids and asks and a.pmin <= bids[0][0] <= a.pmax:
                            place("CONTROL", side, tr[0], bids[0][0], bids[0][1], rep)
    return rows


# ---------------------------------------------------------------- statistics
def boot(F, key, seed=3, n=1000):
    F = [r for r in F if r.get(key) is not None]
    if len(F) < 2:
        return None
    by = defaultdict(list)
    for r in F:
        by[r["slug"]].append(r[key])
    ks = list(by)
    rng = random.Random(seed)
    est = 100 * sum(r[key] for r in F) / len(F)
    bs = []
    for _ in range(n):
        smp = [by[ks[rng.randrange(len(ks))]] for _ in ks]
        bs.append(100 * sum(sum(v) for v in smp) / sum(len(v) for v in smp))
    bs.sort()
    return {"est": est, "lo": bs[int(0.05 * n)], "hi": bs[int(0.95 * n) - 1], "n": len(F), "markets": len(ks)}


def summarise(rows, a):
    t0s = sorted(r["t0"] for r in rows if r["policy"] != "CONTROL")
    cut = t0s[len(t0s) // 2] if t0s else 0
    for r in rows:
        r["half"] = "H1" if r["t0"] < cut else "H2"
    out = {"half_cut": cut, "policies": {}}
    for pol in POLICIES + ("CONTROL",):
        P = [r for r in rows if r["policy"] == pol]
        F = [r for r in P if r["filled"]]
        d = {"placements": len(P), "fills": len(F), "pfill": len(F) / len(P) if P else None,
             "survived_share": (sum(1 for r in F if r.get("fc") == "SURVIVED") / sum(1 for r in F if r.get("fc")))
             if any(r.get("fc") for r in F) else None,
             "mo60": boot(F, "mo60"), "settled": boot(F, "settled"),
             "halves": {h: {"fills": sum(1 for r in F if r["half"] == h),
                            "markets": len({r["slug"] for r in F if r["half"] == h}),
                            "mo60": boot([r for r in F if r["half"] == h], "mo60"),
                            "settled": boot([r for r in F if r["half"] == h], "settled")} for h in ("H1", "H2")},
             "by_class": {c: {"fills": sum(1 for r in F if r.get("fc") == c),
                              "mo60": boot([r for r in F if r.get("fc") == c], "mo60"),
                              "settled": boot([r for r in F if r.get("fc") == c], "settled")}
                          for c in ("SURVIVED", "EMPTIED")},
             "by_family": {}}
        for fam in sorted({r["fam"] for r in P}):
            FF = [r for r in F if r["fam"] == fam]
            d["by_family"][fam] = {"placements": sum(1 for r in P if r["fam"] == fam), "fills": len(FF),
                                   "mo60": boot(FF, "mo60"), "settled": boot(FF, "settled")}
        out["policies"][pol] = d
    fr = out["policies"]["FRONT_IMPROVE"]
    reasons = []
    verdict = "GO"
    for h in ("H1", "H2"):
        hh = fr["halves"][h]
        if hh["fills"] < 30 or hh["markets"] < 10 or hh["mo60"] is None:
            verdict = "BLOCKED"
            reasons.append(f"{h}: {hh['fills']} fills in {hh['markets']} markets (< 30 / < 10)")
        elif not (hh["mo60"]["est"] >= 0 and hh["mo60"]["lo"] > -0.5):
            if verdict == "GO":
                verdict = "NO-GO"
            reasons.append(f"{h}: mo60 {hh['mo60']['est']:+.2f} [{hh['mo60']['lo']:+.2f}, {hh['mo60']['hi']:+.2f}]")
    out["verdict"] = verdict
    out["verdict_reasons"] = reasons
    c = out["policies"]["CONTROL"]["mo60"]
    out["front_minus_control_mo60"] = (fr["mo60"]["est"] - c["est"]) if fr["mo60"] and c else None
    return out


def fmt(b):
    return "n/a" if not b else f"{b['est']:+.2f} [{b['lo']:+.2f}, {b['hi']:+.2f}] (n {b['n']}, mk {b['markets']})"


def report(S, a, label):
    L = [f"# Front-of-queue go/no-go harness: {label}", "",
         "HYPOTHETICAL 1-share orders against recorded public books and prints. Markouts are not P&L. Nothing here "
         "is realized.", "",
         f"Settings: hold {a.hold} s, cancels ahead {a.cancel_ahead}, price band {a.pmin}-{a.pmax}, families "
         f"{a.families or 'all'}, control reps {a.control_reps}. Half split at t0 = {S['half_cut']:.0f}.", "",
         f"**Verdict (FRONT_IMPROVE; GO iff mo60 >= 0 and 90% CI lower > -0.5c in both halves): {S['verdict']}**"
         + (f" ({'; '.join(S['verdict_reasons'])})" if S["verdict_reasons"] else ""), "",
         f"FRONT_IMPROVE - CONTROL mo60: {S['front_minus_control_mo60']:+.2f} c" if S["front_minus_control_mo60"]
         is not None else "FRONT_IMPROVE - CONTROL mo60: n/a", "",
         "| policy | placements | P(fill) | SURVIVED share | mo60 c [90% CI] | settled c [90% CI] | H1 mo60 | H2 mo60 |",
         "|---|---|---|---|---|---|---|---|"]
    for pol, d in S["policies"].items():
        pf = "n/a" if d["pfill"] is None else f"{d['pfill']:.3f}"
        sv = "n/a" if d["survived_share"] is None else f"{d['survived_share']:.2f}"
        L.append(f"| {pol} | {d['placements']} | {pf} | {sv} | {fmt(d['mo60'])} | {fmt(d['settled'])} | "
                 f"{fmt(d['halves']['H1']['mo60'])} | {fmt(d['halves']['H2']['mo60'])} |")
    L += ["", "By fill class (mo60 / settled):", ""]
    for pol, d in S["policies"].items():
        for c, v in d["by_class"].items():
            L.append(f"- {pol} {c}: fills {v['fills']}; mo60 {fmt(v['mo60'])}; settled {fmt(v['settled'])}")
    L += ["", "By family (mo60 / settled):", ""]
    for pol, d in S["policies"].items():
        for fam, v in d["by_family"].items():
            L.append(f"- {pol} {fam}: placements {v['placements']}, fills {v['fills']}; mo60 {fmt(v['mo60'])}; "
                     f"settled {fmt(v['settled'])}")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- synthetic known-answer test
def synth(out_dir, toxic, seed, n_mk=24, dur=1800):
    """Book bid = V - 2 ticks, ask = V + 2 ticks (mid V). V moves +-1 tick at random (a martingale). Benign: taker
    prints are uninformed, so a FRONT_IMPROVE bid at V - 1 tick is filled by sellers and marks out at about
    +1 tick (GO). Toxic: 1 s after each print V moves 2 ticks against the taker's counterparty with probability
    0.85 (informed flow), so the same fills mark out at about 1 - 1.7 = -0.7 tick (NO-GO)."""
    rng = random.Random(seed)
    os.makedirs(out_dir, exist_ok=True)
    bf, tf, st = (os.path.join(out_dir, x) for x in ("books.jsonl", "trades.jsonl", "settle.json"))
    S = {}
    with open(bf, "w") as B, open(tf, "w") as T:
        for m in range(n_mk):
            slug = f"synth-{'toxic' if toxic else 'benign'}-{m:02d}"
            V = rng.randint(35, 65)              # in ticks
            t = 1_000_000.0 + m * 10
            pend = []
            sizes = {}
            for sec in range(dur):
                t += 1.0
                for pt, dv in [x for x in pend if x[0] <= sec]:
                    V += dv
                pend = [x for x in pend if x[0] > sec]
                if rng.random() < 0.04:
                    V += rng.choice((-1, 1))
                V = min(max(V, 12), 88)
                bid, ask = V - 2, V + 2
                bids = [[round((bid - k) * TICK, 2), sizes.setdefault(("b", bid - k), rng.randint(20, 200))] for k in range(3)]
                asks = [[round((ask + k) * TICK, 2), sizes.setdefault(("a", ask + k), rng.randint(20, 200))] for k in range(3)]
                for lv in bids + asks:                       # random cancels / adds
                    key = ("b" if lv in bids else "a", round(lv[0] / TICK))
                    if rng.random() < 0.15:
                        sizes[key] = max(1, sizes[key] + rng.randint(-30, 30))
                        lv[1] = sizes[key]
                B.write(json.dumps({"t": t, "slug": slug, "bids": bids, "asks": asks}) + "\n")
                if rng.random() < 0.25:
                    d = rng.choice(("buy", "sell"))
                    q = rng.randint(1, 60)
                    px = asks[0][0] if d == "buy" else bids[0][0]
                    T.write(json.dumps({"t": t + 0.5, "slug": slug, "px": px, "qty": q, "dir": d}) + "\n")
                    key = ("a", ask) if d == "buy" else ("b", bid)
                    sizes[key] = max(1, sizes[key] - q)
                    if toxic and rng.random() < 0.85:
                        pend.append((sec + 1, 2 if d == "buy" else -2))
            S[slug] = 1.0 if V >= 50 else 0.0
    json.dump(S, open(st, "w"))
    return bf, tf, st


def unit_queue():
    """Deterministic queue arithmetic: 10 shares ahead; print 6 at our price -> 4 ahead; displayed falls 4 -> 2
    with no print -> 2 cancels, all ahead (nobody behind) -> 2 ahead; print 3 -> fill."""
    st = [(0.0, [(0.50, 10.0)], [(0.52, 10.0)]), (2.0, [(0.50, 4.0)], [(0.52, 10.0)]),
          (3.0, [(0.50, 2.0)], [(0.52, 10.0)]), (5.0, [(0.50, 1.0)], [(0.52, 10.0)])]
    tr = [(1.0, 0.50, 6.0, "sell"), (4.0, 0.50, 3.0, "sell")]
    f, ab, fc = simulate(st, [x[0] for x in st], tr, [x[0] for x in tr], "YES", 0.0, 0.50, 10.0, 300, "prorata")
    assert f == 4.0 and not ab and fc == "SURVIVED", (f, ab, fc)
    f2, _, _ = simulate(st, [x[0] for x in st], tr, [x[0] for x in tr], "YES", 0.0, 0.50, 10.0, 300, "none")
    assert f2 is None, f2                                 # without cancel credit the queue never clears
    # a 2-tick move away abandons
    st2 = [(0.0, [(0.50, 5.0)], [(0.52, 5.0)]), (1.0, [(0.52, 5.0)], [(0.53, 5.0)])]
    assert simulate(st2, [0.0, 1.0], [], [], "YES", 0.0, 0.50, 5.0, 300, "prorata")[1] is True
    # NO side: a taker BUY of YES at 0.52 is a NO-bid fill at 0.48 with nobody ahead
    st3 = [(0.0, [(0.50, 5.0)], [(0.52, 5.0)]), (9.0, [(0.50, 5.0)], [(0.52, 5.0)])]
    assert simulate(st3, [0.0, 9.0], [(1.0, 0.52, 1.0, "buy")], [1.0], "NO", 0.0, 0.48, 0.0, 300, "prorata")[0] == 1.0
    return "queue arithmetic unit checks: PASS"


def unit_deltas(snap_fn, out_fn):
    """Folding absolute-size level deltas must reproduce the snapshot book states exactly."""
    B = load_books(snap_fn, "snapshot")
    with open(out_fn, "w") as fh:
        for slug, states in B.items():
            prev = ({}, {})
            for t, b, a in states:
                for k, (lv, old) in enumerate(((dict(b), prev[0]), (dict(a), prev[1]))):
                    side = "bid" if k == 0 else "ask"
                    for px in set(lv) | set(old):
                        if lv.get(px, 0.0) != old.get(px, 0.0):
                            fh.write(json.dumps({"t": t, "slug": slug, "side": side, "px": px,
                                                 "size": lv.get(px, 0.0)}) + "\n")
                prev = (dict(b), dict(a))
    D = load_books(out_fn, "deltas")
    for slug, states in B.items():
        got = D[slug]
        idx = {x[0]: x for x in states}
        assert all(idx.get(g[0]) == g for g in got), slug          # every folded state equals the snapshot
        changed = [x for i, x in enumerate(states) if i == 0 or x[1:] != states[i - 1][1:]]
        assert [g[0] for g in got] == [x[0] for x in changed], slug  # one state per change, none missing
    return f"delta adapter reproduces snapshot books: PASS ({len(B)} markets)"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--books")
    ap.add_argument("--book-format", default="snapshot", choices=("snapshot", "deltas"))
    ap.add_argument("--trades")
    ap.add_argument("--settle")
    ap.add_argument("--out")
    ap.add_argument("--families", default="")
    ap.add_argument("--hold", type=float, default=300)
    ap.add_argument("--cancel-ahead", default="prorata", choices=("prorata", "none", "all"))
    ap.add_argument("--pmin", type=float, default=0.05)
    ap.add_argument("--pmax", type=float, default=0.95)
    ap.add_argument("--control-reps", type=int, default=5)
    ap.add_argument("--label", default="")
    ap.add_argument("--selftest", metavar="OUT_DIR")
    a = ap.parse_args()
    a.families = [x.strip() for x in a.families.split(",") if x.strip()]
    if a.selftest:
        msgs = [unit_queue()]
        for toxic, want in ((False, "GO"), (True, "NO-GO")):
            d = os.path.join(a.selftest, "toxic" if toxic else "benign")
            bf, tf, sf = synth(d, toxic, seed=5 + toxic)
            if not toxic:
                msgs.append(unit_deltas(bf, os.path.join(d, "books_deltas.jsonl")))
            rows = run(load_books(bf, "snapshot"), load_trades(tf), load_settle(sf), a)
            S = summarise(rows, a)
            open(os.path.join(d, "front_queue_harness.md"), "w").write(report(S, a, f"synthetic {'toxic' if toxic else 'benign'}"))
            fr = S["policies"]["FRONT_IMPROVE"]["mo60"]
            msgs.append(f"synthetic {'toxic ' if toxic else 'benign'}: verdict {S['verdict']} (expected {want}); "
                        f"FRONT mo60 {fmt(fr)}; SURVIVED share {S['policies']['FRONT_IMPROVE']['survived_share']:.2f}")
            assert S["verdict"] == want, msgs[-1]
        open(os.path.join(a.selftest, "selftest.txt"), "w").write("\n".join(msgs) + "\n")
        print("\n".join(msgs))
        return
    for k in ("books", "trades", "settle", "out"):
        if not getattr(a, k):
            ap.error(f"--{k} is required (or use --selftest)")
    os.makedirs(a.out, exist_ok=True)
    rows = run(load_books(a.books, a.book_format), load_trades(a.trades), load_settle(a.settle), a)
    S = summarise(rows, a)
    md = report(S, a, a.label or os.path.basename(a.books))
    open(os.path.join(a.out, "front_queue_harness.md"), "w").write(md)
    json.dump(S, open(os.path.join(a.out, "front_queue_harness.json"), "w"), indent=1)
    print(md)


if __name__ == "__main__":
    main()
