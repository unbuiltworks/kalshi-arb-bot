"""Completion-policy evaluation (MODELED; offline, read-only; never a live path).

For every window, the live ACCUMULATION fills (fills that widen or open the unmatched gap) are held fixed, so
accumulation pricing and sizing are unchanged. Only the COMPLETION of the light side is re-simulated, under:

  P1 LIVE       the live completion fills as they happened (the current discounted maker completion = live result)
  P2 DEF        defensive maker: bid min(BE_cap, light_ask - 1 tick) every decision (= src/l5_btc5m_be_completion rule,
                cap from the whole inventory, floor >= 0, fee 0)
  P3 TAKER      P1, plus a taker completion of the whole gap at the light ask (+slip) when ask + fee/U <= BE_cap,
                fee = THETA * U * p * (1 - p), banker's rounding to the cent (THETA 0.11 verified; 0.0695 old)
  P3m TAKER.96  P3 with a 0.04 margin (ask + fee/U <= BE_cap - 0.04)
  P4 HOLD       no completion at all
  P5 DYN        src/l5_btc5m_dyn_completion.price (the flag-gated code; sigma/velocity from the decision-cadence mid), candidates from 5 ticks below the light bid
                up to min(BE_cap, ask - 1 tick)

Fill models: with a trade tape (2026-12-14 ws recorder) the validated trade-through rule of
armd2u_20261214/recon_replay.py (32/32 live orders); without one (Friday steps book, Nov corpus) quote crossing
(light ask <= bid px, minus 1 tick under PESSIMISTIC). A maker order is live from decision t + 0.3 s to the next
decision. Decisions every DECISION_S. Full fill assumed (sizes 0.06-0.62 shares).

PARITY LIMITS: holding accumulation fills fixed ignores that a different completion changes later controller
decisions (adds, reprices, cutoffs). It is a first-order, marginal evaluation of the completion leg, not a full
policy replay; the full-policy replay of the Friday campaign failed parity (-2.82 vs +0.2735).

  python -I completion_eval.py RECON_DIR FRIDAY_DATA_DIR CORPUS_ROWS.json
"""
import collections
import csv
import json
import math
import os
import sys
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "../../../..")))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "../armd2u_20261214")))
from src import l5_btc5m_dyn_completion as DYN  # noqa: E402
import recon_replay as RR  # noqa: E402

Z, ONE, TICK = D("0"), D("1"), D("0.01")
DECISION_S = 2.0
LAT_S = 0.3
CUTOFF_S = 285.0      # no new completion after t >= 285 s
POLICIES = ["P1_LIVE", "P2_DEF", "P3_TAKER", "P3m_TAKER96", "P4_HOLD", "P5_DYN"]


def fc(x):
    return (x / TICK).to_integral_value(rounding="ROUND_FLOOR") * TICK


def light_q(side, bid, ask):
    return (bid, ask) if side == "UP" else (ONE - ask, ONE - bid)


def pnl(inv, winner):
    return inv[winner][0] - inv["UP"][1] - inv["DOWN"][1]


def classify(fills):
    """fills (t, side, qty, px, fee) in time order -> (accum, complete) lists; a light-side fill completes up to the gap."""
    q = {"UP": Z, "DOWN": Z}
    acc, comp = [], []
    for t, s, x, p, f in fills:
        o = "DOWN" if s == "UP" else "UP"
        gap = q[o] - q[s]
        c = min(x, gap) if gap > 0 else Z
        if c > 0:
            comp.append((t, s, c, p, f * c / x))
        if x - c > 0:
            acc.append((t, s, x - c, p, f * (x - c) / x))
        q[s] += x
    return acc, comp


def maker_fills(side, px, t0, t1, trades, rows_next, pess):
    """True if a light-side maker BUY at px resting over (t0, t1] fills."""
    if trades is not None:
        for x in trades:
            if x["t"] <= t0:
                continue
            if x["t"] > t1:
                break
            p = D(x["px"])
            if side == "UP" and (p < px or (p == px and x["dir"] == "sell")):
                return x["t"]
            if side == "DOWN" and (p > ONE - px or (p == ONE - px and x["dir"] == "buy")):
                return x["t"]
        return None
    th = TICK if pess else Z
    for r in rows_next:
        if r["t"] <= t0:
            continue
        if r["t"] > t1:
            break
        _, a = light_q(side, r["bid"], r["ask"])
        if a <= px - th:
            return r["t"]
    return None


def sigma_of(m):
    """$/sqrt(s) volatility of the mid over the deque of (t, mid) decision samples."""
    if len(m) < 4:
        return None
    xs = list(m)
    v = [(float(b[1] - a[1]) ** 2) / max(0.5, b[0] - a[0]) for a, b in zip(xs, xs[1:])]
    return max(0.002, math.sqrt(sum(v) / len(v)))


def light_tape(side, trades, now):
    out = []
    for x in trades:
        if x["t"] > now:
            break
        if x["t"] >= now - 30:
            p = D(x["px"])
            if side == "UP":
                out.append({"t": x["t"], "px": p, "dir": x["dir"]})
            else:
                out.append({"t": x["t"], "px": ONE - p, "dir": "sell" if x["dir"] == "buy" else "buy"})
    return out


def simulate(policy, acc, comp, rows, trades, winner, w0, theta=D("0.11"), pess=False, log=None):
    """rows: [{t (abs s), bid, ask}] UP book. Returns (pnl, completion events)."""
    inv = {"UP": (Z, Z), "DOWN": (Z, Z)}
    ai, ci, ev = 0, 0, []
    live_comp_ok = policy in ("P1_LIVE", "P3_TAKER", "P3m_TAKER96")
    taker_on = policy in ("P3_TAKER", "P3m_TAKER96")
    margin = D("0.04") if policy == "P3m_TAKER96" else Z
    order = None   # (px, t_from)
    grid = []
    t = rows[0]["t"]
    while t <= w0 + 300:
        grid.append(t)
        t += DECISION_S
    ri = 0
    mids = collections.deque()
    mids_s = collections.deque()
    for k, t in enumerate(grid):
        t_next = grid[k + 1] if k + 1 < len(grid) else w0 + 300
        # maker order resting from the previous decision
        if order is not None:
            px, side, U, t_from = order
            ft = maker_fills(side, px, t_from, t, trades, rows, pess)
            if ft is not None:
                g = abs(inv["UP"][0] - inv["DOWN"][0])
                x = min(U, g)
                if x > 0:
                    q, c = inv[side]
                    inv[side] = (q + x, c + x * px)
                    ev.append(("MAKER", round(ft - w0, 1), side, str(px), str(x)))
            order = None
        while ai < len(acc) and acc[ai][0] <= t:
            _, s, x, p, f = acc[ai]
            inv[s] = (inv[s][0] + x, inv[s][1] + x * p + f)
            ai += 1
        while ci < len(comp) and comp[ci][0] <= t:
            _, s, x, p, f = comp[ci]
            g = inv["DOWN" if s == "UP" else "UP"][0] - inv[s][0]
            x = min(x, g) if live_comp_ok else Z
            if x > 0:
                inv[s] = (inv[s][0] + x, inv[s][1] + x * p + f)
                ev.append(("LIVE", round(comp[ci][0] - w0, 1), s, str(p), str(x)))
            ci += 1
        while ri + 1 < len(rows) and rows[ri + 1]["t"] <= t:
            ri += 1
        r = rows[ri]
        bid, ask = r["bid"], r["ask"]
        mids.append((t, (bid + ask) / 2))
        mids_s.append((t, (bid + ask) / 2))
        while mids_s and mids_s[0][0] < t - 30:
            mids_s.popleft()
        while mids and mids[0][0] < t - 10:
            mids.popleft()
        U = abs(inv["UP"][0] - inv["DOWN"][0])
        if U <= 0 or t - w0 >= CUTOFF_S or policy in ("P1_LIVE", "P4_HOLD"):
            continue
        h = "UP" if inv["UP"][0] > inv["DOWN"][0] else "DOWN"
        lt = "DOWN" if h == "UP" else "UP"
        sb, sa = light_q(lt, bid, ask)
        tot = inv["UP"][1] + inv["DOWN"][1]
        cap = fc((inv[h][0] - tot) / U)
        if taker_on:
            fee = DYN.taker_fee(sa, U, theta)
            slip = TICK if pess else Z
            if sa + slip + fee / U <= cap - margin:
                q, c = inv[lt]
                inv[lt] = (q + U, c + U * (sa + slip) + fee)
                ev.append(("TAKER", round(t - w0, 1), lt, str(sa + slip), str(U), str(fee)))
            continue
        if policy == "P2_DEF":
            px = min(cap, fc(sa - TICK))
        else:
            vel = float(mids[-1][1] - mids[0][1]) / max(1.0, mids[-1][0] - mids[0][0])
            vel = vel if lt == "UP" else -vel
            px, _tr = DYN.price(inv=inv, light=lt, U=U, book={"bid": bid, "ask": ask},
                                base_px=max(TICK, sb - 5 * TICK),
                                sigma=sigma_of(mids_s), velocity=vel, time_left_s=w0 + 300 - t)
            if log is not None:
                log.append((round(t - w0, 1), lt, str(sb), str(sa), str(cap), _tr.get("why"), str(px)))
        if px is not None and TICK <= px < sa and px <= cap:
            order = (px, lt, U, t + LAT_S)
    return pnl(inv, winner), ev


# ----------------------------------------------------------------- data loaders
def live_windows(recon):
    reps = RR.load_reports(os.path.join(recon, "session_reports.json"))
    out = {}
    for w in RR.WINDOWS:
        r, s = reps[w], RR.slug(w)
        lad, tr = RR.load_ws(os.path.join(recon, "ws_%s.json" % w), s)
        rows = [{"t": x["t"], "bid": D(x["bid"]), "ask": D(x["ask"])} for x in lad
                if x.get("bid") and x.get("ask") and Z < D(x["bid"]) < D(x["ask"]) < ONE]
        fills = sorted((RR.ts(o["venue"]["lastTransactTime"]), o["side"], D(o["filled_qty"]), D(o["price"]),
                        D(o.get("venue_fees") or "0")) for o in r["orders"] if D(o["filled_qty"]) > 0)
        out[w] = dict(rows=rows, trades=tr, fills=fills, winner=RR.OUTCOMES[w], w0=RR.ws_open(w))
    return out


def friday_windows(d):
    win = {r["window"]: r for r in csv.DictReader(open(os.path.join(d, "settlement.csv")))}
    fills = collections.defaultdict(list)
    for r in csv.DictReader(open(os.path.join(d, "fills.csv"))):
        fills[r["window"]].append(r)
    steps = collections.defaultdict(list)
    for r in csv.DictReader(open(os.path.join(d, "steps.csv"))):
        try:
            b, a = D(r["yes_bid"]), D(r["yes_ask"])
        except Exception:                                   # noqa: BLE001
            continue
        if Z < b < a < ONE:
            steps[r["window"]].append({"t": float(r["t_s"]), "bid": b, "ask": a})
    out = {}
    for w, s in win.items():
        if not steps[w]:
            continue
        rows = sorted(steps[w], key=lambda x: x["t"])
        fl = sorted((float(r["t_fill_s"]), r["side"], D(r["qty"]), D(r["own_price"]), D(r["venue_fee"] or "0"))
                    for r in fills[w])
        out[w] = dict(rows=rows, trades=None, fills=fl, winner=s["winner"], w0=0.0, settled=D(s["settled_net_usd"]))
    return out


def corpus_windows(path):
    """Nov 17-20 public 2 s quotes; arm D seed (0.5/side, 5 ticks below the touch at the live 10.6/12.2 s submit
    times, quote-crossing fill) gives the first fill; the 'live' completion is D's complement resting at its seed."""
    W = collections.defaultdict(list)
    for r in json.load(open(path)):
        if 0 < r["bid"] < r["ask"] < 1:
            W[r["slug"]].append(r)
    out = {}
    for s, qs in W.items():
        qs.sort(key=lambda x: x["t"])
        rows = [{"t": q["t"], "bid": D(str(q["bid"])), "ask": D(str(q["ask"]))} for q in qs]
        iu = next((r for r in rows if r["t"] >= 10.6), None)
        idn = next((r for r in rows if r["t"] >= 12.2), None)
        if iu is None or idn is None or len(rows) < 20:
            continue
        pu, pd = iu["bid"] - 5 * TICK, (ONE - idn["ask"]) - 5 * TICK
        fills, done = [], {"UP": False, "DOWN": False}
        for r in rows:
            if r["t"] > 270:
                break
            if not done["UP"] and r["t"] > iu["t"] and r["ask"] <= pu:
                fills.append((r["t"], "UP", D("0.5"), pu, Z))
                done["UP"] = True
            if not done["DOWN"] and r["t"] > idn["t"] and r["bid"] >= ONE - pd:
                fills.append((r["t"], "DOWN", D("0.5"), pd, Z))
                done["DOWN"] = True
        if not fills:
            continue
        out[s] = dict(rows=rows, trades=None, fills=fills, winner="UP" if qs[0]["y"] == 1 else "DOWN", w0=0.0)
    return out


def run_set(name, W, theta, pess=False, detail=False):
    res = {}
    for w, x in sorted(W.items()):
        acc, comp = classify(x["fills"])
        res[w] = {p: simulate(p, acc, comp, x["rows"], x["trades"], x["winner"], x["w0"], theta, pess)
                  for p in POLICIES}
    return res


def table(title, res, show_windows=False):
    print("\n### %s (%d windows)\n" % (title, len(res)))
    if show_windows:
        print("| window | " + " | ".join(POLICIES) + " |")
        print("|---" * (len(POLICIES) + 1) + "|")
        for w, r in res.items():
            print("| %s | " % w + " | ".join("%+.4f" % r[p][0] for p in POLICIES) + " |")
    print("\n| policy | total $ | vs P1 $ | windows better | windows worse | given up in P1-profitable windows $ |"
          " avoided in P1-losing windows $ | worst window delta $ | best window delta $ |")
    print("|---|---|---|---|---|---|---|---|---|")
    for p in POLICIES:
        d = [(r[p][0] - r["P1_LIVE"][0], r["P1_LIVE"][0]) for r in res.values()]
        tot = sum(r[p][0] for r in res.values())
        base = sum(r["P1_LIVE"][0] for r in res.values())
        print("| %s | %+.4f | %+.4f | %d | %d | %+.4f | %+.4f | %+.4f | %+.4f |" % (
            p, tot, tot - base, sum(1 for x, _ in d if x > 0), sum(1 for x, _ in d if x < 0),
            sum(x for x, b in d if b > 0), sum(x for x, b in d if b <= 0),
            min(x for x, _ in d), max(x for x, _ in d)))


def main(recon, fri, corpus):
    print("MODELED (offline; not realized). Accumulation fills fixed at live; completion leg re-simulated.")
    L = live_windows(recon)
    for th in (D("0.0695"), D("0.11")):
        res = run_set("live", L, th)
        table("2026-12-14 armd2u, trade-through fills, taker theta %s" % th, res, show_windows=True)
    print("\n## 03:40Z / 03:45Z completion events per policy (theta 0.11; t = s from open)\n")
    for w in ("0340", "0345"):
        x = L[w]
        acc, comp = classify(x["fills"])
        print("\n%s: accumulation fills %s; live completion fills %s" % (
            w, [(round(a[0] - x["w0"], 1), a[1], str(a[2]), str(a[3])) for a in acc],
            [(round(a[0] - x["w0"], 1), a[1], str(a[2]), str(a[3])) for a in comp]))
        for p in POLICIES:
            v, ev = simulate(p, acc, comp, x["rows"], x["trades"], x["winner"], x["w0"])
            print("  %-12s pnl %+.4f  events %s" % (p, v, ev))
    lg = []
    x = L["0340"]
    acc, comp = classify(x["fills"])
    simulate("P5_DYN", acc, comp, x["rows"], x["trades"], x["winner"], x["w0"], log=lg)
    print("\n03:40 P5_DYN decisions (t, light, light bid, light ask, BE cap, why, px):")
    for r in lg[:40]:
        print("  ", r)
    F = friday_windows(fri)
    base_chk = sum(abs(r["settled"]) for r in F.values())
    for th in (D("0.0695"), D("0.11")):
        res = run_set("friday", F, th)
        table("Friday btc5m-campaign-20261204-1505z, quote-crossing on step book, theta %s" % th, res,
              show_windows=(th == D("0.11")))
    p1 = run_set("friday", F, D("0.11"))
    print("\nFriday parity: P1 recomputed %+.4f vs venue settled %+.4f (sum |settled| %.4f)" % (
        sum(r["P1_LIVE"][0] for r in p1.values()), sum(r["settled"] for r in F.values()), base_chk))
    C = corpus_windows(corpus)
    split = {"TUNE_nov17_18": {k: v for k, v in C.items() if "-11-17-" in k or "-11-18-" in k},
             "HOLDOUT_nov19_20": {k: v for k, v in C.items() if "-11-19-" in k or "-11-20-" in k}}
    for nm, ws in split.items():
        for pess in (False, True):
            res = run_set(nm, ws, D("0.11"), pess)
            table("corpus %s %s, arm D seed, theta 0.11" % (nm, "PESSIMISTIC" if pess else "CENTRAL"), res)


if __name__ == "__main__":
    main(*sys.argv[1:4])
