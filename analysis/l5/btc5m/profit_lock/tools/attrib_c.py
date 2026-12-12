"""Attribution of arm C (veto retain 1.0 + floor-raising accumulation) against arm B, per fill (OFFLINE, MODELLED).

Same replay rules, data and outcomes as tools/replay_abc.py (cef0ab41 rules; fill = a LATER 5 s STEP book with
the own side's ask <= px - through). `sim` is replay_abc.sim instrumented; with the default `through_new` it
reproduces replay_abc's B and C exactly (asserted in main).

Exact decomposition, per window, of  net(C) - net(B):
  ACQ    settled value of C's own (accumulation) fills: q * (1[side wins] - px)  (maker fee 0 in the replay)
  DISP   logged orders whose admission differs between B and C BEFORE C's first fill in the window: the only
         thing that can change them is C's resting order (its worst-case reservation in the veto) -- the
         crowding-out channel.  value(logged fills only in C) - value(logged fills only in B)
  SUBS   the same difference for logged orders placed AT/AFTER C's first fill: C's inventory changed the veto's
         verdict on what the logged controller did next (e.g. DYN_SIZE replenishment).
  ACQ + DISP + SUBS == net(C) - net(B) (asserted).
CAPITAL is reported as counts: proposals not placed because the 2-resting-order bound or the 2.00 exposure cap
bound, and proposals whose size was clipped by max_downside 0.20 / the 0.40 unmatched cap.
ASSUMPTIONS: C is re-run with the new orders' fill rule varied (touch / 1 tick through [base] / 2 ticks through)
while the logged orders keep the base rule; and the share of C fills on the very next STEP after placement.
"""
import os
import statistics as st
import sys
from collections import defaultdict
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(__file__))
from replay_profit_lock import (Z, T, PL, book, order_token, load)  # noqa: E402
import replay_abc as RA  # noqa: E402
from src import l5_btc5m_profit_accum as PA  # noqa: E402

LOCK = RA.LOCKS["1.0"]
ACC = dict(RA.ACC, upside_spend=Z)          # the live C: upside_spend 0 (identical at retain 1.0: budget is 0)


def fstate(fills):
    qty = {"UP": Z, "DOWN": Z}; cost = {"UP": Z, "DOWN": Z}
    for fs, fq, fp, *_ in fills:
        qty[fs] += fq; cost[fs] += fq * fp
    return qty, cost


def sim(ss, arm, through_new=T):
    rest = {}; fills = []; capt = Z; last_t = 0.0; acc = None; aseq = 0
    meta = {}; admitted = set(); ev = defaultdict(int); expo = []; first_acc_fill_i = None
    for i, s in enumerate(ss):
        t = float(s.get("t_in_window_s") or 0)
        dt_ = max(0.0, t - last_t)
        capt += sum((q * p for _, q, p, *_ in fills), Z) * D(str(dt_)); last_t = t
        bk = book(s)
        bkd = None if bk is None else {"bid": bk[0], "ask": bk[1]}
        if bk:
            b, a = bk
            for tok, (sd, px, q) in list(rest.items()):
                own = a if sd == "UP" else 1 - b
                thr = through_new if meta[tok][0] != "LOGGED" else T
                if own <= px - thr:
                    qb, cb = fstate(fills)
                    f0 = PL.floor(qb, cb)
                    fills.append((sd, q, px, meta[tok][0], t, tok, i, meta[tok][2], f0,
                                  meta[tok][3] if len(meta[tok]) > 3 else None, PL.mid(sd, bkd)))
                    del rest[tok]
                    if tok == acc:
                        acc = None
                        if first_acc_fill_i is None:
                            first_acc_fill_i = i
        for c in s.get("cancelled") or []:
            rest.pop(order_token(c), None)

        def state(excl=None):
            qty, cost = fstate(fills)
            fl = [(f[0], f[1], f[1] * f[2]) for f in fills]
            pend = [(rs, rq, rp, Z) for k, (rs, rp, rq) in rest.items() if k != excl]
            return qty, cost, fl, pend

        for p in s.get("placed") or []:
            sd, px, q, tok = p[0], D(str(p[1])), D(str(p[2])), order_token(p[3])
            if arm in ("B", "C"):
                qty, cost, fl, pend = state()
                ok, _, _ = PL.gate(qty=qty, cost=cost, fills=fl, pending=pend, candidate=(sd, q, px, Z),
                                   book=bkd, cfg=LOCK)
                if not ok:
                    continue
            rest[tok] = (sd, px, q); meta[tok] = ("LOGGED", t, i); admitted.add((tok, i))
        if arm == "C" and bkd is not None:
            qty, cost, fl, pend = state(excl=acc)
            o, tr = PA.propose(qty=qty, cost=cost, fills=fl, pending=pend, book=bkd, t_in_window_s=t,
                               lock_cfg=LOCK, cfg=ACC, cap_usd=RA.UNM)
            if o is not None:
                ev["decisions"] += 1
                if o["qty"] == (min(ACC["max_downside_usd"], RA.UNM) / o["price"]).quantize(
                        D("0.01"), rounding="ROUND_FLOOR"):
                    ev["size_clipped_by_cap"] += 1
            if acc is not None:
                sd0, px0, _q0 = rest[acc]
                if o is not None and o["side"] == sd0 and o["price"] == px0:
                    ev["kept"] += 1
                else:
                    del rest[acc]; acc = None; ev["replaced_or_cancelled"] += 1
            elif o is not None:
                exp = sum((q * p for _, q, p, *_ in fills), Z) + sum((q * p for _, p, q in rest.values()), Z)
                if len(rest) >= RA.BOUND:
                    ev["blocked_resting_bound"] += 1
                elif exp + o["qty"] * o["price"] > RA.MAXEXP:
                    ev["blocked_exposure_cap"] += 1
                else:
                    aseq += 1; tok = "acc-%d-%d" % (i, aseq)
                    rest[tok] = (o["side"], o["price"], o["qty"]); meta[tok] = (o["class"], t, i, PL.mid(o["side"], bkd)); acc = tok
                    ev["placed"] += 1
        expo.append((dt_, sum((q * p for _, q, p, *_ in fills), Z) + sum((q * p for _, p, q in rest.values()), Z)))
    return dict(fills=fills, capt=capt, admitted=admitted, ev=ev, expo=expo, first=first_acc_fill_i)


def val(f, win):
    return f[1] * ((1 if f[0] == win else 0) - f[2])


def net(fills, win):
    return sum((val(f, win) for f in fills), Z)


def matched(fills):
    q, _ = fstate(fills)
    return min(q.values())


def ffloor(fills):
    q, c = fstate(fills)
    return PL.floor(q, c) if fills else Z


def main(venue_tsv, sdir):
    venue = {}
    for l in open(venue_tsv):
        x = l.rstrip("\n").split("\t")
        venue[x[0]] = "UP" if x[1].startswith("1") else "DOWN"
    sets = [("fcvab24 (PRIMARY, venue)", ["btc5m-fcvab24-20261211-0550z.txt"]),
            ("larger24+acab24 (venue)", ["btc5m-larger24-20261210-2325z.txt", "btc5m-acab24-20261211-0315z.txt"]),
            ("ds/integ: dsab24+dsob24x2+integ24 (own-oracle)",
             ["btc5m-dsab24-20261211-1400z.txt", "btc5m-dsob24-20261211-1605z.txt",
              "btc5m-dsob24-20261211-1830z.txt", "btc5m-integ24-20261211-2110z.txt"])]
    out = {}
    perfill = []
    for name, files in sets:
        W = []
        for f in files:
            W += load(os.path.join(sdir, f), venue)
        agg = defaultdict(lambda: Z); cnt = defaultdict(int); peaks = {"B": [], "C": []}; avgs = {"B": [], "C": []}
        sens = defaultdict(lambda: Z)
        for m, ss, win, src in W:
            rb, rc = sim(ss, "B"), sim(ss, "C")
            # parity with replay_abc
            assert net(rb["fills"], win) == RA.econ(RA.sim(ss, "B")[0], win)["net"]
            assert net(rc["fills"], win) == RA.econ(RA.sim(ss, "C")[0], win)["net"]
            accf = [f for f in rc["fills"] if f[3] != "LOGGED"]
            lb = {(f[5], f[7]): f for f in rb["fills"] if f[3] == "LOGGED"}
            lc = {(f[5], f[7]): f for f in rc["fills"] if f[3] == "LOGGED"}
            first = rc["first"]
            acq = net(accf, win); disp = subs = Z
            n_disp = n_subs = 0
            for k in set(lb) | set(lc):
                if k in lb and k in lc:
                    continue
                v = val(lc[k], win) if k in lc else -val(lb[k], win)
                if first is not None and k[1] >= first:
                    subs += v; n_subs += 1
                else:
                    disp += v; n_disp += 1
            d = net(rc["fills"], win) - net(rb["fills"], win)
            assert acq + disp + subs == d, (m, acq, disp, subs, d)
            agg["acq"] += acq; agg["disp"] += disp; agg["subs"] += subs; agg["diff"] += d
            cnt["n_disp"] += n_disp; cnt["n_subs"] += n_subs
            # floor economics of each C fill
            for f in accf:
                qb, cb = fstate(rc["fills"][:rc["fills"].index(f)])
                other = "DOWN" if f[0] == "UP" else "UP"
                avg_o = cb[other] / qb[other] if qb[other] else None
                qa, ca = dict(qb), dict(cb); qa[f[0]] += f[1]; ca[f[0]] += f[1] * f[2]
                df = PL.floor(qa, ca) - PL.floor(qb, cb)
                agg["dfloor_fill"] += df
                cnt["acc_fills"] += 1; cnt["acc_won"] += int(f[0] == win)
                cnt["acc_next_step"] += int(f[6] == f[7] + 1)
                agg["acc_q"] += f[1]; agg["acc_cost"] += f[1] * f[2]
                if avg_o is not None:
                    agg["pair_cost_sum"] += (f[2] + avg_o) * f[1]; agg["pair_q"] += f[1]
                perfill.append((name, m[-16:], f[0], f[1], f[2], None if avg_o is None else avg_o + f[2],
                                df, f[0] == win, val(f, win), f[4], f[6] - f[7], f[9], f[10]))
                agg["ev_place"] += f[1] * (f[9] - f[2]); agg["ev_fill"] += f[1] * (f[10] - f[2])
            agg["matched_add"] += matched(rc["fills"]) - matched(rb["fills"])
            agg["floor_add"] += ffloor(rc["fills"]) - ffloor(rb["fills"])
            agg["capt_B"] += rb["capt"]; agg["capt_C"] += rc["capt"]
            for k, v in rc["ev"].items():
                cnt[k] += v
            cnt["win_trig"] += int(rc["ev"]["decisions"] > 0)
            cnt["win_placed"] += int(rc["ev"]["placed"] > 0)
            cnt["windows"] += 1
            for a_, r_ in (("B", rb), ("C", rc)):
                peaks[a_].append(max((e for _, e in r_["expo"]), default=Z))
                tt = sum(w for w, _ in r_["expo"])
                avgs[a_].append(sum((D(str(w)) * e for w, e in r_["expo"]), Z) / D(str(tt)) if tt else Z)
            for lab, thr in (("touch", Z), ("base", T), ("2tick", 2 * T)):
                rs = sim(ss, "C", through_new=thr)
                sens[lab] += net(rs["fills"], win) - net(rb["fills"], win)
                sens[lab + "_acq"] += net([f for f in rs["fills"] if f[3] != "LOGGED"], win)
        out[name] = (agg, cnt, peaks, avgs, sens)
    return out, perfill


def fmt(out, perfill):
    L = []
    L.append("### Decomposition of net(C) - net(B), settled $ (MODELLED)\n")
    L.append("| set | windows | C - B | ACQ (C's own fills) | DISP (crowding-out, before C's 1st fill) | "
             "SUBS (logged after C's 1st fill) | logged orders changed (disp/subs) |")
    L.append("|---|---|---|---|---|---|---|")
    for n, (a, c, *_r) in out.items():
        L.append(f"| {n} | {c['windows']} | {a['diff']:+.4f} | {a['acq']:+.4f} | {a['disp']:+.4f} | "
                 f"{a['subs']:+.4f} | {c['n_disp']}/{c['n_subs']} |")
    L.append("\n### Trigger frequency, capacity and capital\n")
    L.append("| set | decisions/window | orders/window | % windows with a decision | % windows with an order | "
             "kept | replaced/cancelled | blocked: resting bound | blocked: exposure cap | size clipped by 0.20 cap |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for n, (a, c, *_r) in out.items():
        w = c["windows"]
        L.append(f"| {n} | {c['decisions']/w:.2f} | {c['placed']/w:.2f} | {100*c['win_trig']/w:.0f}% | "
                 f"{100*c['win_placed']/w:.0f}% | {c['kept']} | {c['replaced_or_cancelled']} | "
                 f"{c['blocked_resting_bound']} | {c['blocked_exposure_cap']} | {c['size_clipped_by_cap']} |")
    L.append("\n### Acquisition economics and outcome of C's fills\n")
    L.append("| set | C fills | qty | $ deployed | avg px | avg pair cost (px + other side's avg) | "
             "floor change at fill (sum) | C side won | settled value | EV at placement mid | markout at fill mid | "
             "fills on next STEP after placement |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for n, (a, c, *_r) in out.items():
        k = c["acc_fills"]
        L.append(f"| {n} | {k} | {a['acc_q']:.2f} | {a['acc_cost']:.4f} | "
                 f"{(a['acc_cost']/a['acc_q']) if a['acc_q'] else Z:.3f} | "
                 f"{(a['pair_cost_sum']/a['pair_q']) if a['pair_q'] else Z:.3f} | {a['dfloor_fill']:+.4f} | "
                 f"{c['acc_won']}/{k} | {a['acq']:+.4f} | {a['ev_place']:+.4f} | {a['ev_fill']:+.4f} | "
                 f"{c['acc_next_step']}/{k} |")
    L.append("\n### Incremental matched contracts, secured profit and capital (C vs B)\n")
    L.append("| set | added matched contracts | end filled floor C - B (sum) | peak exposure B / C (mean of window peaks) | "
             "avg exposure B / C | capital-time B / C $·s/window |")
    L.append("|---|---|---|---|---|---|")
    for n, (a, c, peaks, avgs, s) in out.items():
        w = c["windows"]
        L.append(f"| {n} | {a['matched_add']:+.2f} | {a['floor_add']:+.4f} | "
                 f"{st.mean(map(float, peaks['B'])):.3f} / {st.mean(map(float, peaks['C'])):.3f} | "
                 f"{st.mean(map(float, avgs['B'])):.3f} / {st.mean(map(float, avgs['C'])):.3f} | "
                 f"{float(a['capt_B'])/w:.1f} / {float(a['capt_C'])/w:.1f} |")
    L.append("\n### Replay-assumption sensitivity (fill rule varied for C's new orders only)\n")
    L.append("| set | C - B: touch | C - B: 1 tick through (base) | C - B: 2 ticks through | "
             "ACQ: touch / base / 2 ticks |")
    L.append("|---|---|---|---|---|")
    for n, (a, c, p, v, s) in out.items():
        L.append(f"| {n} | {s['touch']:+.4f} | {s['base']:+.4f} | {s['2tick']:+.4f} | "
                 f"{s['touch_acq']:+.4f} / {s['base_acq']:+.4f} / {s['2tick_acq']:+.4f} |")
    L.append("\n### Per C fill\n")
    L.append("| set | window | side | qty | px | pair cost | floor change | side won | settled value | t (s) | "
             "steps after placement | side mid at placement | side mid at fill |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in perfill:
        L.append(f"| {r[0].split(' ')[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | "
                 f"{'-' if r[5] is None else f'{r[5]:.3f}'} | {r[6]:+.4f} | {'Y' if r[7] else 'N'} | "
                 f"{r[8]:+.4f} | {r[9]:.0f} | {r[10]} | {r[11]:.3f} | {r[12]:.3f} |")
    return "\n".join(L)


if __name__ == "__main__":
    o, p = main(sys.argv[1], sys.argv[2])
    print(fmt(o, p))
