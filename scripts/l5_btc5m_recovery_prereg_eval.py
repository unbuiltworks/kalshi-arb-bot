#!/usr/bin/env python3
"""FROZEN evaluator for the pre-registered BTC5m recovery hypothesis.

Pre-registration: reports/l5_btc5m_recovery_preregistration_20261204.md.
DO NOT CHANGE the constants or the rules below. Any change is a new
hypothesis and needs a new pre-registration evaluated on fresh windows.

Per window (fills must reproduce the settled result):
  TRIGGER  the first decision step with t >= first fill, t < 270 s, a
           usable book, inventory held, and whole-position mark at the
           step mid <= -0.01 (mark = mid*payoff_up + (1-mid)*payoff_down).
  H1 TAKER the buy that maximises the post-trade worst case, on a 0.01
           grid, <= 0.75 x displayed depth, <= $0.10 notional, live caps
           (side 0.30, aggregate 0.55, worst >= -0.20), fee 0.11 p(1-p).
           Taken once, as an ADD-ON: every later fill is unchanged.
  H2 MAKER the same side and quantity resting at that side's own bid,
           filled if its offer trades at or below the bid within 30 s.

Test: sum of settled deltas vs outcomes simulated at the trigger-time mid
(20,000 draws, seed 3); one-sided P(sim >= observed).

Usage: l5_btc5m_recovery_prereg_eval.py LOGS... --date YYYY-MM-DD
          --windows HHMM-HHMM [--windows ...] [--settled metrics.json ...]
          [--date ... repeated is not supported: run once per date]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import l5_btc5m_opportunity_audit as A  # noqa: E402
import l5_btc5m_sizing_audit as S  # noqa: E402
import l5_btc5m_winners_losers as W  # noqa: E402
import l5_btc5m_escape_hatch as E  # noqa: E402

ONE = D(1)
MARK_TRIGGER = D("-0.01")     # FROZEN
T_STOP = 270.0                # FROZEN
MAKER_WINDOW_S = 30.0         # FROZEN
DRAWS, SEED = 20000, 3        # FROZEN
MIN_TRIGGERED = 53            # FROZEN: no verdict below this


def windows(steps, reps, settle, date, spans, over):
    out = []
    for lo, hi in spans:
        for w in S.campaign(steps, reps, settle, date, (lo, hi), over):
            mk = next(m for m in steps if m.endswith(w["window"]) and
                      date in m)
            w["market"], w["campaign"] = mk, lo
            if w["yes"] is None or not w["fills"] or abs(
                    S.replay(w["fills"], w["yes"], {}, coupled=False)
                    ["settled"] - w["pnl"]) > D("0.0001"):
                continue
            out.append(w)
    return out


def trigger(w, st):
    f0 = w["fills"][0]
    for i, b in enumerate(st):
        t = float(b.get("t_in_window_s") or 0)
        if t < f0["t"] or t >= T_STOP:
            continue
        bk = W.book(b)
        if None in bk.values():
            continue
        inv = E.inv_at(w["fills"], t)
        if inv["UP"][0] + inv["DOWN"][0] == 0:
            continue
        mu = (bk["bid"] + bk["ask"]) / 2
        pu, pd = E.payoffs(inv)
        if mu * pu + (1 - mu) * pd > MARK_TRIGGER:
            continue
        return i, t, bk, inv, mu
    return None


def evaluate(w, st):
    tr = trigger(w, st)
    if tr is None:
        return None
    i, t, bk, inv, mu = tr
    r, _, _ = E.evaluate(inv, bk, w["fills"][0]["side"], "DYNAMIC")
    d = r["D_IMPROVE"]
    fin = E.inv_at(w["fills"], 1e9)
    a_u, a_d = E.payoffs(fin)
    rec = {"window": w["window"], "campaign": w["campaign"], "t": t,
           "mid_up": float(mu), "yes": int(w["yes"]),
           "winner": w["pnl"] > 0, "actual": float(w["pnl"])}
    if "na" in d:
        rec.update(h1=None, h2=None, na=d["na"])
        return rec
    s, q = d["side"], D(str(d["qty"]))
    fa = E.add_on(w["fills"], t, d["inv"], inv, w["yes"])
    b_u, b_d = E.payoffs(fa)
    rec["h1"] = {"side": s, "qty": float(q), "px": d["px"],
                 "du": float(b_u - a_u), "dd": float(b_d - a_d),
                 "d_ev_mid": d["ev_mid"] - r["A_HOLD"]["ev_mid"],
                 "d_worst": d["worst"] - r["A_HOLD"]["worst"]}
    px = bk["bid"] if s == "UP" else ONE - bk["ask"]
    filled = False
    for b2 in st[i + 1:]:
        t2 = float(b2.get("t_in_window_s") or 0)
        if t2 > t + MAKER_WINDOW_S:
            break
        bk2 = W.book(b2)
        if None in bk2.values():
            continue
        ask2 = bk2["ask"] if s == "UP" else ONE - bk2["bid"]
        if ask2 <= px:
            filled = True
            break
    if filled:
        fm = {k: [v[0], v[1]] for k, v in fin.items()}
        fm[s][0] += q
        fm[s][1] += q * px
        m_u, m_d = E.payoffs(fm)
    else:
        m_u, m_d = a_u, a_d
    rec["h2"] = {"px": float(px), "filled": filled,
                 "du": float(m_u - a_u), "dd": float(m_d - a_d)}
    return rec


def test(recs, arm):
    ev = [r for r in recs if r.get(arm)]
    obs = sum(r[arm]["du"] if r["yes"] == 1 else r[arm]["dd"] for r in ev)
    exp = sum(r["mid_up"] * r[arm]["du"] + (1 - r["mid_up"]) * r[arm]["dd"]
              for r in ev)
    rnd = random.Random(SEED)
    sims = [sum(r[arm]["du"] if rnd.random() < r["mid_up"] else r[arm]["dd"]
                for r in ev) for _ in range(DRAWS)]
    p = sum(1 for x in sims if x >= obs - 1e-12) / DRAWS
    top = max((abs(r[arm]["du"] if r["yes"] == 1 else r[arm]["dd"])
               for r in ev), default=0.0)
    return {"n": len(ev), "observed": obs, "expected_at_mid": exp, "p": p,
            "winners": sum(r[arm]["du"] if r["yes"] == 1 else r[arm]["dd"]
                           for r in ev if r["winner"]),
            "losers": sum(r[arm]["du"] if r["yes"] == 1 else r[arm]["dd"]
                          for r in ev if not r["winner"]),
            "max_window_share": (top / obs) if obs > 0 else None}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--date", required=True)
    ap.add_argument("--windows", action="append", required=True)
    ap.add_argument("--settled", action="append", default=[])
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    over = {}
    for pth in a.settled:
        for w in json.load(open(pth)).get("windows") or []:
            if w.get("settled_net_usd") is not None:
                over[w["window"]] = D(str(w["settled_net_usd"]))
    steps, reps, settle = A.load(a.logs)
    spans = [tuple(s.replace("z", "").split("-")) for s in a.windows]
    ws = windows(steps, reps, settle, a.date, spans, over)
    recs = [r for r in (evaluate(w, steps[w["market"]]) for w in ws) if r]
    out = {"windows": len(ws), "triggered": len(recs),
           "H1_taker": test(recs, "h1"), "H2_maker": test(recs, "h2"),
           "h2_filled": sum(1 for r in recs if r.get("h2") and
                            r["h2"]["filled"]),
           "verdict_allowed": len(recs) >= MIN_TRIGGERED, "records": recs}
    print(json.dumps({k: v for k, v in out.items() if k != "records"},
                     indent=1))
    if a.json:
        json.dump(out, open(a.json, "w"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
