"""Seed-size x replenishment-clip study for BTC5m Win-Win (offline, SIMULATED).

READ-ONLY, OFFLINE. Places nothing, signs nothing, opens no socket.

Owner question: a larger initial PAIRED seed followed by smaller replenishment
clips (10/20/25 % of the seed) versus current sizing (0.5 per leg, repeated).

Reuses the market-data loaders, queue model and print-hit rules of
``src.l5_pair_ceiling_sim`` (queue behind displayed size x queue_mult, prints
at our price consume the queue first, prints through our price fill us, never
a fill on quotes alone, latency, re-price loses queue).

Policy per window (maker only, fee 0, one order per side at most):
1. SEED: with no inventory, from open_delay_s until seed_cutoff_s before the
   close, rest both legs (size S) at the mode price, shaded so the pair sum is
   <= ceiling. S is cut (0.01 step) until the all-subset pending risk passes
   (``subset_risk`` with the unchanged TWO_SIDED_LIMITS): the unmatched cap is
   preserved, a larger seed is only ever a larger *completed* seed.
2. COMPLETE: when one side is heavier, the heavy order is cancelled (no
   averaging down the heavy side) and the light side rests for exactly the
   gap at min(mode price, cap - heavy average); cap = ceiling for the seed,
   sub_ceiling afterwards. Completion orders must also pass subset_risk.
3. REPLENISH (only once flat-matched, i.e. Win-Win reached and no open gap,
   and only before seed_cutoff_s): a clip pair of size k*S per leg (rounded
   down to the venue step) at mode prices shaded to sub_ceiling. It is placed
   only if every subset of the pending orders filling keeps
   (a) subset_risk ok and (b) the settlement floor >= retain_frac * floor
   high-water (the PCT 50 % retention rule: additions are profit-funded).
   ``clip_policy='strict'`` skips a clip that does not fit; ``'fit'`` shrinks
   it to the largest fitting step (>= min_qty).
   Opportunity-driven only: re-evaluated on each re-price tick, no timer
   forces an order.
4. Settlement: unmatched legs settle at the outcome.

Labels: MEASURED market data, SIMULATED orders/fills, ASSUMED fill model.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from src import l5_pair_ceiling_sim as pc
from src.l5_btc5m_winwin_seed import subset_risk, TWO_SIDED_LIMITS

TICK = 0.01
LABEL = "SIMULATED orders over MEASURED prints/books (ASSUMED fill model). Not fills, not P&L."
D = lambda x: Decimal(str(round(x, 6)))


@dataclass
class Arm:
    name: str
    seed: float             # target seed per leg
    clip_frac: Optional[float]  # None => current sizing (repeat full lots)
    ceiling: float = 0.96
    sub_ceiling: float = 0.96
    mode: str = "below"
    queue_mult: float = 1.0
    retain_frac: float = 0.5
    retention: bool = True
    clip_policy: str = "strict"
    max_adds: int = 20
    min_qty: float = 0.01   # venue quantity_increment (MEASURED default, see report)
    latency_s: float = 0.1
    reprice_s: float = 5.0
    open_delay_s: float = 5.0
    seed_cutoff_s: float = 60.0
    complete_cutoff_s: float = 5.0
    seed_hold: bool = False  # keep the unfilled seed remainder resting (unchanged price) while completing


def _fl(x, step):
    return round(int(x / step + 1e-9) * step, 6)


def payoff(Q, C):
    tot = C["UP"] + C["DOWN"]
    return {"UP": Q["UP"] - tot, "DOWN": Q["DOWN"] - tot}


def risk_ok(Q, C, orders, arm: Arm, hw: Optional[float], need_retention: bool):
    """orders: [(side, qty, px)]. subset_risk (exact module function, unchanged
    limits) and, for additions, the retention floor over all 2^n vertices."""
    rk = subset_risk({"UP": D(Q["UP"]), "DOWN": D(Q["DOWN"])},
                     {"UP": D(C["UP"]), "DOWN": D(C["DOWN"])},
                     [(s, D(q), D(p), Decimal(0)) for s, q, p in orders], None)
    if not rk["ok"]:
        return False, "SUBSET_" + "+".join(rk["breach"])
    if need_retention and arm.retention:
        if hw is None or hw <= 0:
            return False, "NO_PROFIT_TO_FUND"
        thr = arm.retain_frac * hw
        n = len(orders)
        for mask in range(1 << n):
            Q2, C2 = dict(Q), dict(C)
            for i, (s, q, p) in enumerate(orders):
                if mask >> i & 1:
                    Q2[s] += q
                    C2[s] += q * p
            if min(payoff(Q2, C2).values()) < thr - 1e-9:
                return False, "RETENTION"
    return True, "OK"


def simulate(w: pc.Window, arm: Arm, outcome_up: Optional[bool] = None) -> dict:
    up_wins = w.outcome_up() if outcome_up is None else outcome_up
    end = w.length_s
    pp = pc.Params(ceiling=arm.ceiling, mode=arm.mode, queue_mult=arm.queue_mult)
    Q = {"UP": 0.0, "DOWN": 0.0}
    C = {"UP": 0.0, "DOWN": 0.0}
    orders: Dict[str, dict] = {}   # side -> {o: pc.Order, kind}
    fills: List[dict] = []
    st = {"seed_S": None, "seed_done_t": None, "adds": 0, "hw": None, "blocks": {},
          "phase": "seed", "cap_time": 0.0, "last_t": 0.0, "pairs_done": 0,
          "pair_t": [], "seed_cut": None}

    def block(why):
        st["blocks"][why] = st["blocks"].get(why, 0) + 1

    def matched():
        return min(Q["UP"], Q["DOWN"])

    def upd_hw():
        if Q["UP"] > 0 and Q["DOWN"] > 0:
            f = min(payoff(Q, C).values())
            if st["hw"] is None or f > st["hw"]:
                st["hw"] = f

    def put(side, q, size, t, kind):
        old = orders.get(side)
        if old and abs(old["o"].q - q) < 1e-9 and abs(old["o"].size - old["o"].filled - size) < 1e-9:
            return
        bk = w.book_at(t)
        orders[side] = {"o": pc.Order(side, q, size, t + arm.latency_s, pc.queue_ahead(bk, side, q, pp)),
                        "kind": kind}

    def pending(excl=None):
        return [(s, x["o"].size - x["o"].filled, x["o"].q) for s, x in orders.items() if s != excl]

    def decide(t):
        bk = w.book_at(t)
        if not bk:
            return
        bu, bd = pc.best_quotes(bk)
        mu, md = pc.mode_price(bu, arm.mode), pc.mode_price(bd, arm.mode)
        gap = round(Q["UP"] - Q["DOWN"], 6)
        if abs(gap) >= arm.min_qty - 1e-9:
            if t > end - arm.complete_cutoff_s:
                orders.clear()
                return
            heavy = "UP" if gap > 0 else "DOWN"
            light = pc._other(heavy)
            hold = (arm.seed_hold and st["phase"] == "seed" and heavy in orders
                    and orders[heavy]["kind"] == "seed")
            if not hold:
                orders.pop(heavy, None)        # never average the heavy side down
            extra = (orders[heavy]["o"].size - orders[heavy]["o"].filled) if hold else 0.0
            cap = arm.ceiling if st["phase"] == "seed" else arm.sub_ceiling
            # completion price vs the heavy side's unmatched lots (avg of all heavy)
            lim = round(cap - C[heavy] / Q[heavy], 2) if st["phase"] == "seed" else \
                round(cap - st["clip_px"].get(heavy, C[heavy] / Q[heavy]), 2)
            best = mu if light == "UP" else md
            q = None if best is None else min(best, lim)
            if q is None or q < TICK:
                orders.pop(light, None)
                block("COMPLETION_NO_ROOM")
                return
            hp = [(heavy, extra, orders[heavy]["o"].q)] if hold else []
            ok, why = risk_ok(Q, C, [(light, abs(gap) + extra, q)] + hp, arm, st["hw"], False)
            if not ok and hold:            # drop the remainder, plain completion
                orders.pop(heavy, None)
                extra, hp = 0.0, []
                ok, why = risk_ok(Q, C, [(light, abs(gap), q)], arm, st["hw"], False)
            if not ok:
                orders.pop(light, None)
                block("COMPLETION_" + why)
                return
            put(light, q, round(abs(gap) + extra, 6), t, "complete")
            return
        # flat-matched (or empty)
        if t > end - arm.seed_cutoff_s:
            orders.clear()
            return
        empty = Q["UP"] < arm.min_qty and Q["DOWN"] < arm.min_qty
        if not empty and st["phase"] == "seed":
            if orders:
                return                      # seed remainder resting as a pair (seed_hold)
            st["phase"], st["seed_done_t"], st["seed_qty"] = "add", t, matched()
            st["pairs_done"] += 1
            st["pair_t"].append(t)
        if empty:
            cap, size = arm.ceiling, arm.seed
            kind, need_ret = "seed", False
        else:
            if st["adds"] >= arm.max_adds:
                orders.clear()
                return
            cap, kind, need_ret = arm.sub_ceiling, "clip", True
            size = arm.seed if arm.clip_frac is None else arm.clip_frac * (st["seed_S"] or arm.seed)
        size = _fl(size, arm.min_qty)
        su, sd = pc.seed_prices(mu, md, cap)
        if su is None or size < arm.min_qty:
            orders.clear()
            block(kind.upper() + "_NO_PRICE" if su is None else "BELOW_MIN_QTY")
            return
        # keep resting orders if still valid at same price
        cur = {s: orders[s]["o"] for s in orders}
        if cur.get("UP") and cur.get("DOWN") and abs(cur["UP"].q - su) < 1e-9 and abs(cur["DOWN"].q - sd) < 1e-9:
            return
        q = size
        while q >= arm.min_qty - 1e-9:
            ok, why = risk_ok(Q, C, [("UP", q, su), ("DOWN", q, sd)], arm, st["hw"], need_ret)
            if ok:
                break
            if kind == "clip" and arm.clip_policy == "strict":
                q = 0
                break
            q = round(q - arm.min_qty, 6)
        if q < arm.min_qty - 1e-9:
            orders.clear()
            block(kind.upper() + "_" + why)
            return
        if kind == "seed" and q < size - 1e-9:
            st["seed_cut"] = q
        put("UP", su, q, t, kind)
        put("DOWN", sd, q, t, kind)

    st["clip_px"] = {}

    def on_fill(side, o, qty, t, how, kind):
        m0, m30 = pc.mid_at(w, t), pc.mid_at(w, t + 30)
        val = (lambda m: None if m is None else (m if side == "UP" else 1 - m))
        settle = None if up_wins is None else float(up_wins == (side == "UP"))
        was_m = matched()
        Q[side] += qty
        C[side] += qty * o.q
        if kind in ("seed", "clip"):
            st["clip_px"][side] = o.q
            if kind == "seed" and st["seed_S"] is None:
                st["seed_S"] = o.size
        fills.append({"t": t, "side": side, "px": o.q, "qty": qty, "how": how, "kind": kind,
                      "drift30": None if m0 is None or m30 is None else val(m30) - val(m0),
                      "drift_settle": None if settle is None else settle - o.q})
        if matched() > was_m + 1e-9 and abs(Q["UP"] - Q["DOWN"]) < arm.min_qty:
            upd_hw()
            if st["phase"] == "seed" and arm.seed_hold and any(
                    x["o"].size - x["o"].filled >= arm.min_qty - 1e-9
                    for x in orders.values()):
                return                      # seed remainder still resting as a pair: keep going
            st["pairs_done"] += 1
            st["pair_t"].append(t)
            if st["phase"] == "seed":
                st["seed_qty"] = matched()
                st["phase"] = "add"
                st["seed_done_t"] = t
            else:
                st["adds"] += 1
            st["clip_px"] = {}
            orders.clear()

    nxt = arm.open_delay_s
    for tr in w.trades:
        t = tr["t"]
        while nxt <= t and nxt < end:
            decide(nxt)
            nxt += arm.reprice_s
        if t >= end:
            break
        st["cap_time"] += (C["UP"] + C["DOWN"]) * (t - st["last_t"])
        st["last_t"] = t
        for side, x in list(orders.items()):
            o = x["o"]
            if t < o.live_t or o.filled >= o.size - 1e-9:
                continue
            how = pc.hits(o, tr)
            if how is None:
                continue
            qty = tr["qty"]
            if how == "at":
                use = min(o.ahead, qty)
                o.ahead -= use
                qty -= use
            if qty > 1e-9:
                f = round(min(o.size - o.filled, qty), 6)
                o.filled += f
                on_fill(side, o, f, t, how, x["kind"])
                if side in orders and orders[side]["o"] is o and o.filled >= o.size - 1e-9:
                    orders.pop(side, None)
                decide(t)
    st["cap_time"] += (C["UP"] + C["DOWN"]) * max(0.0, end - st["last_t"])
    m = matched()
    tot = C["UP"] + C["DOWN"]
    if up_wins is None:
        net = 0.0
    else:
        net = (Q["UP"] if up_wins else Q["DOWN"]) - tot
    # split: matched pairs valued at avg cost, residual = rest
    avg = {s: (C[s] / Q[s] if Q[s] else 0.0) for s in C}
    matched_pnl = m * (1 - avg["UP"] - avg["DOWN"]) if m else 0.0
    return {"window": w.name, "outcome_up": up_wins, "Q": Q, "C": C, "net": net,
            "matched_qty": m, "matched_pnl": matched_pnl, "resid_pnl": net - matched_pnl,
            "seed_complete": st["seed_done_t"] is not None, "seed_S": st["seed_S"],
            "seed_cut_to": st["seed_cut"], "seed_qty": st.get("seed_qty", 0.0), "adds": st["adds"], "pairs": st["pairs_done"],
            "pay_up": Q["UP"] - tot, "pay_dn": Q["DOWN"] - tot,
            "cap_time": st["cap_time"], "blocks": st["blocks"], "fills": fills,
            "max_cost": tot}


def summarise(rs: Sequence[dict]) -> dict:
    fills = [f for r in rs for f in r["fills"]]
    blocks: Dict[str, int] = {}
    for r in rs:
        for k, v in r["blocks"].items():
            blocks[k] = blocks.get(k, 0) + v
    ds = [f["drift_settle"] for f in fills if f["drift_settle"] is not None]
    d30 = [f["drift30"] for f in fills if f["drift30"] is not None]
    nets = [r["net"] for r in rs]
    return {
        "windows": len(rs),
        "net": round(sum(nets), 4),
        "matched_pnl": round(sum(r["matched_pnl"] for r in rs), 4),
        "resid_pnl": round(sum(r["resid_pnl"] for r in rs), 4),
        "seed_complete": sum(r["seed_complete"] for r in rs),
        "seed_qty_med": round(statistics.median([r["seed_qty"] for r in rs]), 3),
        "w_2nd_pair": sum(r["pairs"] >= 2 for r in rs),
        "w_3rd_pair": sum(r["pairs"] >= 3 for r in rs),
        "adds_total": sum(r["adds"] for r in rs),
        "matched_qty": round(sum(r["matched_qty"] for r in rs), 3),
        "one_leg_windows": sum(1 for r in rs if r["fills"] and r["matched_qty"] < 0.01),
        "worst_window": round(min(nets), 4) if nets else None,
        "cap_time_usd_s": round(sum(r["cap_time"] for r in rs), 1),
        "net_per_kusd_s": (round(1000 * sum(nets) / sum(r["cap_time"] for r in rs), 3)
                           if sum(r["cap_time"] for r in rs) > 0 else None),
        "seed_cut_windows": sum(1 for r in rs if r["seed_cut_to"] is not None),
        "fills": len(fills),
        "drift30_med": round(statistics.median(d30), 4) if d30 else None,
        "drift_settle_mean": round(statistics.fmean(ds), 4) if ds else None,
        "blocks": blocks,
    }


def arms(base_seed=0.5, seeds=(0.8, 1.0), clips=(0.10, 0.20, 0.25)) -> List[Arm]:
    out = [Arm("current_0.5_rep_noRet", base_seed, None, retention=False),
           Arm("current_0.5_rep_ret50", base_seed, None)]
    for S in (base_seed,) + tuple(seeds):
        for k in clips:
            out.append(Arm(f"seed{S}_clip{int(k*100)}_strict", S, k))
            out.append(Arm(f"seed{S}_clip{int(k*100)}_fit", S, k, clip_policy="fit"))
            out.append(Arm(f"seed{S}_hold_clip{int(k*100)}_fit", S, k, clip_policy="fit", seed_hold=True))
    for S in (base_seed,) + tuple(seeds):
        out.append(Arm(f"seed{S}_noadds", S, 0.0))
        out.append(Arm(f"seed{S}_hold_noadds", S, 0.0, seed_hold=True))
    return out


def run(windows, arm_list, outcomes=None, modes=("below", "join"), qms=(1.0, 2.0)):
    rows = []
    for qm in qms:
        for md in modes:
            for a in arm_list:
                a2 = replace(a, mode=md, queue_mult=qm)
                rs = [simulate(w, a2, (outcomes or {}).get(w.name)) for w in windows]
                rows.append({"arm": a.name, "mode": md, "queue_mult": qm, **summarise(rs),
                             "per_window": [{"w": r["window"][-5:], "net": round(r["net"], 4),
                                             "seedS": r["seed_S"], "pairs": r["pairs"],
                                             "pay": [round(r["pay_up"], 4), round(r["pay_dn"], 4)],
                                             "blocks": r["blocks"]} for r in rs]})
    return rows


def load_steps_only(step_files: Sequence[Path], market: str, length_s=300.0) -> pc.Window:
    """Touch-only STEP logs with NO prints (Campaign 3). Synthetic prints:
    at each STEP a print at the bid (seller-initiated) and one at the ask
    (buyer-initiated) with qty 0 at our price (no queue progress, ASSUMED
    pessimistic) and a large qty only when the touch has moved strictly
    THROUGH a resting price (=> our order was traded through: full fill)."""
    from datetime import datetime
    rows = []
    for f in step_files:
        for e in json.loads(Path(f).read_text())["deploy"]:
            m = e.get("message", "")
            if not m.startswith("L5_BTC5M_STEP"):
                continue
            d = json.loads(m[len("L5_BTC5M_STEP "):])
            if d.get("market") != market:
                continue
            dd = d.get("depth_at_decision") or {}
            b, a = pc._f(dd.get("bid")), pc._f(dd.get("ask"))
            if b is None or a is None:
                continue
            rows.append((float(d["t_in_window_s"]), b, pc._f(dd.get("bid_shares")) or 0.0,
                         a, pc._f(dd.get("ask_shares")) or 0.0))
    rows.sort()
    books = [{"t": t, "b": [[b, bs]], "a": [[a, as_]], "full": False} for t, b, bs, a, as_ in rows]
    trades = []
    for t, b, bs, a, as_ in rows:
        trades.append({"t": t + 0.01, "px": b, "qty": 1e6, "agg": "buy"})
        trades.append({"t": t + 0.02, "px": a, "qty": 1e6, "agg": "sell"})
    # aggressor labels are deliberately swapped so an 'at' print never fills us:
    # only a touch strictly through our price does (pessimistic, ASSUMED)
    return pc.Window(market, length_s, trades, books)


def fmt(rows, cols=("arm", "mode", "queue_mult", "net", "matched_pnl", "resid_pnl", "seed_complete", "seed_qty_med",
                    "w_2nd_pair", "w_3rd_pair", "adds_total", "one_leg_windows", "worst_window",
                    "cap_time_usd_s", "net_per_kusd_s", "drift30_med", "drift_settle_mean")):
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(str(r.get(c)) for c in cols) + " |")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--root", type=Path, help="md_capture parts dir (full depth)")
    g.add_argument("--prints", type=Path, help="PMUS trade-rows jsonl (touch-only)")
    ap.add_argument("--steps", type=Path, action="append", default=[])
    ap.add_argument("--market", action="append")
    ap.add_argument("--min-trades", type=int, default=1000)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    ws = pc.load_md_root(a.root, a.market) if a.root else \
        pc.load_prints_and_steps(a.prints, a.steps, a.min_trades)
    if a.market and not a.root:
        ws = [w for w in ws if w.name in a.market]
    rows = run(ws, arms())
    meta = {"label": LABEL, "limits": {k: str(v) for k, v in TWO_SIDED_LIMITS.items()},
            "windows": [w.name for w in ws],
            "full_depth": all(b.get("full") for w in ws for b in w.books)}
    if a.json:
        a.json.write_text(json.dumps({"meta": meta, "rows": rows}, indent=1))
    print(json.dumps(meta))
    print(fmt(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
