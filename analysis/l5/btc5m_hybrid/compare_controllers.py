"""Causal comparison: current BTC5m straddle controller vs the hybrid shadow
engine, on the SAME recorded windows, under the SAME fill rule.

DATA. analysis/l5/btc5m_accumulation/btc5m_aligned_20261112.jsonl.gz: the
aligned public recorder (UP/DOWN bid/ask, the venue-index reference
probability p_up, t_in_window_s, settled_outcome), 2026-11-11..12. Only
windows with a settled outcome are used. The tape carries NO size at any
level (`depth: null`, see its depth_unavailable_reason) and NO trades.

CAUSALITY. Each controller decides at time t from rows at or before t only
(the row's quote and p_up) and from its OWN simulated inventory. Nothing
after t is read except to decide whether an order that was already resting
FILLED.

FILL RULE (identical for both, no forced fills, no pairing):
  * maker BUY at x on side s rests LIFE_S seconds (the requote life the
    existing replays use, entry_filter_study.LIFE_S) and fills only if a
    LATER recorded ask of s is <= x (the book traded down through it;
    `--strict` requires ask < x);
  * a marketable order (hybrid TAKER_* / SELL) fills at decision time at
    the recorded touch it would cross, at the engine's walked prices,
    paying the crypto taker fee theta*q*p*(1-p), banker's rounded, theta
    0.11 (src/l5_btc5m_hybrid_shadow.fee_theta default; the executor's
    own floor in `fees_paid`). The straddle configuration below takes no
    taker orders;
  * size: the tape has no depth, so a crossed order is assumed to fill in
    full at our clip size (cents of notional). This is the one assumption
    and it applies to both controllers equally.
Maker fee 0, no rebate, no rewards.

HYBRID INPUT CAVEAT. The engine requires executable depth. With the tape's
depth missing the FAITHFUL run holds every decision as missing_input (that
is the correct production behaviour on this input). The SENSITIVITY run
supplies depth = DEPTH_ASSUMED shares (non-binding at our size), labelled;
two further sensitivity arms: maker_only (taker initiation off -- it is a
shadow-only alternative) and mid_fair (book mid as fair instead of the
reference p_up, isolating the reference model's contribution).

Settlement: payout 1.00 per share of the winning side. Net per window =
payout - cost - fees. 95% intervals: bootstrap over windows (seed 7).

ARITHMETIC REPLAY ON PUBLIC QUOTES. Not an executable profit.
Run from the repo root: python analysis/l5/btc5m_hybrid/compare_controllers.py
"""
from __future__ import annotations

import collections
import gzip
import json
import os
import random
import sys
from decimal import ROUND_HALF_EVEN, Decimal as D

sys.path.insert(0, ".")
os.environ["L5_BTC5M_CONTROLLER"] = "ON"
from src import l5_btc5m_controller as C            # noqa: E402
from src import l5_btc5m_hybrid_shadow as HY        # noqa: E402

SRC = "analysis/l5/btc5m_accumulation/btc5m_aligned_20261112.jsonl.gz"
OUT = "analysis/l5/btc5m_hybrid/comparison_result.json"
LIFE_S = 10.0
THETA = D("0.11")
DEPTH_ASSUMED = "1000"
#: the straddle "live configuration" as the repo's own replays state it
#: (analysis/l5/btc5m/entry_filter_study.py BASE)
BASE = dict(
    entry_mode=C.STRADDLE, straddle_price=D("0.08"), clip_usd=D("0.05"),
    hedge_enabled=False, reserve_mode="NONE", max_exposure_usd=D("0.60"),
    straddle_book_relative=True, straddle_fill_model_measured=True,
    straddle_pair_ceiling=D("0.99"), straddle_repeat_enabled=True,
    straddle_max_side_usd=D("0.30"), straddle_max_unmatched_usd=D("0.10"),
    straddle_requote_ticks=2, straddle_max_window_loss_usd=D("0.20"),
    straddle_leg_max_age_s=240.0, straddle_ev_waiver=C.EV_WAIVER_TOKEN)
PAR = C.Params(**BASE)
MAP = {"YES": "UP", "NO": "DOWN"}


def load():
    by = collections.defaultdict(list)
    for line in gzip.open(SRC, "rt"):
        r = json.loads(line)
        if r.get("settled_outcome") in ("UP", "DOWN"):
            by[r["market"]].append(r)
    for m in by:
        by[m].sort(key=lambda r: r["t_in_window_s"])
    return dict(sorted(by.items()))


def fee(px, q):
    return (THETA * q * px * (1 - px)).quantize(D("0.01"),
                                                rounding=ROUND_HALF_EVEN)


def pup(r):
    p = r.get("p_up") or {}
    return None if not p.get("ok") or p.get("value") is None else \
        str(round(p["value"], 6))


def ask(r, side):
    a = (r["up"] if side == "UP" else r["down"]).get("ask")
    return None if a is None else D(str(a))


def bidask(r):
    b, a = r["up"].get("bid"), r["up"].get("ask")
    return (None, None) if b is None or a is None else (str(b), str(a))


class Sim:
    def __init__(self):
        self.inv = {s: [D(0), D(0)] for s in C.SIDES}
        self.fees = D(0)
        self.fills = 0

    def inventory(self):
        return {s: {"qty": self.inv[s][0], "cost": self.inv[s][1]}
                for s in C.SIDES}

    def buy(self, side, px, q, taker=False):
        self.inv[side][0] += q
        self.inv[side][1] += q * px
        if taker:
            f = fee(px, q)
            self.inv[side][1] += f
            self.fees += f
        self.fills += 1

    def sell(self, side, px, q):
        q = min(q, self.inv[side][0])
        if q <= 0:
            return
        avg = self.inv[side][1] / self.inv[side][0]
        self.inv[side][0] -= q
        self.inv[side][1] -= avg * q
        f = fee(px, q)
        self.cash_sale = getattr(self, "cash_sale", D(0)) + q * px - q * avg
        self.inv[side][1] += f
        self.fees += f
        self.fills += 1

    def net(self, up_won):
        win = "UP" if up_won else "DOWN"
        return (self.inv[win][0] - self.inv["UP"][1] - self.inv["DOWN"][1]
                + getattr(self, "cash_sale", D(0)))


def rest_fill(sim, rows, i, t, side, px, q, strict):
    for j in range(i + 1, len(rows)):
        if rows[j]["t_in_window_s"] - t > LIFE_S:
            return False
        a = ask(rows[j], side)
        if a is not None and (a < px if strict else a <= px):
            sim.buy(side, px, q)
            return True
    return False


def run_straddle(rows, strict, acts):
    sim, nxt = Sim(), 0.0
    for i, r in enumerate(rows):
        t = r["t_in_window_s"]
        if t < nxt:
            continue
        nxt = t + LIFE_S
        b, a = bidask(r)
        if b is None:
            continue
        d = C.decide(book={"bid": b, "ask": a, "age_s": 0.1},
                     t_in_window_s=t, inventory=sim.inventory(), resting=[],
                     params=PAR, p_up=pup(r), p_source="VENUE_INDEX",
                     p_age_s=r["index"].get("age_s"))
        places = [o for o in d["orders"] if o.get("op", "PLACE") == "PLACE"]
        acts[("PLACE_%s" % "+".join(sorted({o["side"] for o in places})))
             if places else "HOLD:%s" % str(d["why"]).split(":")[0]] += 1
        for o in places:
            px, q = D(str(o["price"])), D(str(o["qty"]))
            if o.get("post_only", True):
                rest_fill(sim, rows, i, t, o["side"], px, q, strict)
            else:
                sim.buy(o["side"], px, q, taker=True)
    return sim


def run_hybrid(rows, strict, acts, depth, fair=True, taker_entry=True):
    sim, nxt = Sim(), 0.0
    for i, r in enumerate(rows):
        t = r["t_in_window_s"]
        if t < nxt:
            continue
        nxt = t + LIFE_S
        b, a = bidask(r)
        if b is None:
            continue
        bk = {"bid": b, "ask": a, "age_s": 0.1}
        if depth is not None:
            bk.update(bid_shares=depth, ask_shares=depth)
        inv = sim.inventory()
        out = {s: inv[s]["qty"] * 0 for s in C.SIDES}
        floor = min(inv[s]["qty"] for s in C.SIDES) - sum(
            inv[s]["cost"] for s in C.SIDES)
        lr = max(D(0), PAR.straddle_max_window_loss_usd + min(D(0), floor))
        rec = HY.evaluate_step(market=r["market"], book=bk, t_in_window_s=t,
                               inventory=inv, resting=[], params=PAR,
                               p_up=pup(r) if fair else None,
                               loss_room_usd=lr, taker_entry=taker_entry,
                               exposure_ceiling_usd=PAR.max_exposure_usd)
        del out
        acts[rec["chosen_btc"] + ("" if rec["chosen"] != "HOLD" else
                                  ":" + str(rec["hold_kind"]))] += 1
        ch = rec["chosen"]
        if ch == "HOLD":
            continue
        al = next(x for x in rec["alternatives"] if x["alternative"] == ch)
        q = D(str(al["qty"]))
        if ch in ("TAKER_COMPLETE",) or ch.startswith("TAKER_ENTER"):
            for px, qq in al["fills_full"]:
                sim.buy(MAP[al["side"]], D(px), D(qq), taker=True)
        elif ch == "SELL":
            for px, qq in al["fills_full"]:
                sim.sell(MAP[al["side"]], D(px), D(qq))
        elif ch == "OPEN_PAIR":
            for s, px in al["price"].items():
                rest_fill(sim, rows, i, t, MAP[s], D(str(px)), q, strict)
        else:   # maker: ENTER_*, GROW_*, MAKER_COMPLETE
            rest_fill(sim, rows, i, t, MAP[al["side"]], D(str(al["price"])),
                      q, strict)
    return sim


def boot(vals, n=4000, seed=7):
    rng = random.Random(seed)
    k = len(vals)
    ms = sorted(sum(rng.choice(vals) for _ in range(k)) / k
                for _ in range(n))
    return [ms[int(0.025 * n)], ms[int(0.975 * n)]]


def summary(vals):
    m = sum(vals) / len(vals)
    sd = (sum((v - m) ** 2 for v in vals) / (len(vals) - 1)) ** 0.5
    return {"n": len(vals), "mean": round(m, 5), "sd": round(sd, 5),
            "ci95": [round(x, 5) for x in boot(vals)],
            "total": round(sum(vals), 4)}


def main():
    data = load()
    res = {"source": SRC, "windows": len(data), "life_s": LIFE_S,
           "theta": str(THETA), "straddle_params": {
               k: str(v) for k, v in BASE.items()}, "runs": {}}
    for strict in (False, True):
        tag = "strict_through" if strict else "touch_through"
        acts = {k: collections.Counter() for k in
                ("straddle", "hybrid_faithful", "hybrid_depth_assumed",
                 "hybrid_depth_assumed_maker_only",
                 "hybrid_depth_assumed_mid_fair")}
        per = collections.defaultdict(dict)
        for m, rows in data.items():
            up = rows[0]["settled_outcome"] == "UP"
            sims = {
                "straddle": run_straddle(rows, strict, acts["straddle"]),
                "hybrid_faithful": run_hybrid(rows, strict,
                                              acts["hybrid_faithful"], None),
                "hybrid_depth_assumed": run_hybrid(
                    rows, strict, acts["hybrid_depth_assumed"],
                    DEPTH_ASSUMED),
                "hybrid_depth_assumed_maker_only": run_hybrid(
                    rows, strict, acts["hybrid_depth_assumed_maker_only"],
                    DEPTH_ASSUMED, taker_entry=False),
                "hybrid_depth_assumed_mid_fair": run_hybrid(
                    rows, strict, acts["hybrid_depth_assumed_mid_fair"],
                    DEPTH_ASSUMED, fair=False)}
            for k, s in sims.items():
                per[k][m] = {"net": float(s.net(up)), "fills": s.fills,
                             "fees": float(s.fees)}
        run = {}
        for k in acts:
            nets = [per[k][m]["net"] for m in data]
            run[k] = {"net_per_window": summary(nets),
                      "windows_traded": sum(1 for m in data
                                            if per[k][m]["fills"]),
                      "fills": sum(per[k][m]["fills"] for m in data),
                      "fees_usd": round(sum(per[k][m]["fees"]
                                            for m in data), 4),
                      "actions": dict(acts[k].most_common())}
        for k in [k for k in acts if k != "straddle"]:
            diff = [per[k][m]["net"] - per["straddle"][m]["net"]
                    for m in data]
            run["paired_%s_minus_straddle" % k] = summary(diff)
        res["runs"][tag] = run
    with open(OUT, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    print(json.dumps(res, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
