"""REPLAY OF THE ACTUAL LIVE CONTROLLER (`src/l5_btc5m_controller.decide`
from the candidate branch, PO_SRC) over the unseen recordings -- not the
research harness. Decides every 5 s (the runner's STEP_S); orders live from
the next sample; cancels take effect one sample later (fills can still
land); resting buys fill on trade-through (ask <= px - 1 tick); crossing
completion orders (post_only False) fill at the next sample's ask if it is
<= their limit, full size (depth unknown), venue-rounded fee at 0.11; at
most 50 submissions a window. Settled against the recorded outcome."""
import collections
import json
import multiprocessing as mp
import os
import sys
from decimal import Decimal as D

os.environ["L5_BTC5M_CONTROLLER"] = "ON"   # the replay steps the pure controller only
sys.path.insert(0, os.environ["PO_SRC"])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from src import l5_btc5m_controller as C  # noqa: E402
import sim_btc5m_payoff as S  # noqa: E402

ev = os.environ["PO_BTC"]
ts, to, _w = S.load_test(os.path.join(ev, "q2s.jsonl.gz"), os.path.join(ev, "late.jsonl.gz"))
TICK = 0.01
THETA = D("0.11")


def vfee(px, q):
    """Venue taker fee for one fill: theta*q*p*(1-p), banker's-rounded to
    the cent (pmus_fees convention)."""
    from decimal import ROUND_HALF_EVEN
    x = THETA * D(str(q)) * D(str(px)) * (1 - D(str(px)))
    return float(x.quantize(D("0.01"), rounding=ROUND_HALF_EVEN))
BASE = dict(entry_mode=C.STRADDLE, straddle_price=D("0.08"), clip_usd=D("0.05"),
            hedge_enabled=False, reserve_mode="NONE", max_exposure_usd=D("0.60"),
            straddle_book_relative=True, straddle_fill_model_measured=True,
            straddle_pair_ceiling=D("0.99"), straddle_repeat_enabled=True,
            straddle_max_side_usd=D("0.30"), straddle_max_unmatched_usd=D("0.10"),
            straddle_requote_ticks=2, straddle_max_window_loss_usd=D("0.20"),
            straddle_leg_max_age_s=240.0, straddle_ev_waiver=C.EV_WAIVER_TOKEN,
            straddle_max_completed_pair_cost=D("0.96"), taker_fee_coef=D("0.11"),
            straddle_completion_pair_cost=D("0.96"))
TAKER = dict(taker_allowed=True, completion_cross_enabled=True)
CONFS = {"LIVE_straddle": {},
         "LIVE_stopadd_only": dict(straddle_stop_adding_below_cost=True),
         "LIVE_sizing_only": dict(straddle_payoff_sizing=True),
         "LIVE_straddle_taker": TAKER,
         "LIVE_stopadd_sizing": dict(straddle_stop_adding_below_cost=True,
                                     straddle_payoff_sizing=True),
         "LIVE_stopadd_sizing_taker": dict(straddle_stop_adding_below_cost=True,
                                           straddle_payoff_sizing=True, **TAKER)}


def run(args):
    name, w = args
    p = C.Params(**dict(BASE, **CONFS[name]))
    smp, y = ts[w], to[w]
    pos = {"UP": 0.0, "DOWN": 0.0}
    cost = {"UP": 0.0, "DOWN": 0.0}
    fees = 0.0
    rest, dying, ioc = [], [], []
    subs, nid, last = 0, 0, -99.0
    cnt = collections.Counter()
    for i, (t, bid, ask) in enumerate(smp):
        if t >= 300:
            break
        own = {"UP": (bid, ask), "DOWN": (round(1 - ask, 4), round(1 - bid, 4))}
        for o in list(rest) + [d for d, u in dying if u >= i]:
            if o["live"] > i:
                continue
            if own[o["side"]][1] <= o["px"] - TICK + 1e-9:
                pos[o["side"]] += o["qty"]
                cost[o["side"]] += o["qty"] * o["px"]
                cnt["maker_fill"] += 1
                (rest.remove(o) if o in rest else None)
                dying = [(d, u) for d, u in dying if d is not o]
        dying = [(d, u) for d, u in dying if u >= i]
        for o in list(ioc):
            if o["live"] <= i:
                a = own[o["side"]][1]
                if a <= o["px"] + 1e-9:
                    pos[o["side"]] += o["qty"]
                    cost[o["side"]] += o["qty"] * a
                    fees += vfee(a, o["qty"])
                    cnt["taker_fill"] += 1
                else:
                    cnt["taker_miss"] += 1
                ioc.remove(o)
        if t - last < 5.0 or ioc:
            continue
        last = t
        inv = {s: {"qty": str(round(pos[s], 4)), "cost": str(round(cost[s], 6))} for s in pos}
        rs = [{"id": o["id"], "side": o["side"], "price": D(str(o["px"])),
               "qty": D(str(o["qty"])), "age_s": t - o["t0"], "reason": o["reason"]}
              for o in rest]
        try:
            r = C.decide(book={"bid": str(bid), "ask": str(ask), "age_s": 0.1},
                         t_in_window_s=t, inventory=inv, resting=rs, params=p,
                         p_up=None)
        except Exception as e:  # noqa: BLE001
            cnt["decide_error:" + type(e).__name__] += 1
            continue
        for o in r["orders"]:
            if o.get("op") == "CANCEL":
                hit = [x for x in rest if x["id"] == o["id"]]
                for x in hit:
                    rest.remove(x)
                    dying.append((x, i + 1))
                    cnt["cancel"] += 1
            elif o.get("op", "PLACE") == "PLACE" and o.get("intent", "BUY") == "BUY":
                if subs >= 50:
                    cnt["budget_refused"] += 1
                    continue
                subs += 1
                nid += 1
                q = float(o["qty"])
                x = {"id": "o%d" % nid, "side": o["side"], "px": float(o["price"]),
                     "qty": q, "live": i + 1, "t0": t, "reason": o.get("reason")}
                if o.get("post_only", True):
                    rest.append(x)
                else:
                    ioc.append(x)
                    cnt["taker_sent"] += 1
                cnt["why:" + str(o.get("reason"))] += 1
    win = pos[y]
    spent = sum(cost.values())
    return name, w, {"net": win - spent - fees, "traded": spent > 0, "fees": fees,
                     "contracts": sum(pos.values()), "cnt": dict(cnt)}


if __name__ == "__main__":
    per = collections.defaultdict(dict)
    jobs = [(n, w) for n in CONFS for w in sorted(ts)]
    with mp.get_context("fork").Pool(os.cpu_count()) as pool:
        for n, w, r in pool.imap_unordered(run, jobs, chunksize=8):
            per[n][w] = r
    out = {}
    for n, rows in per.items():
        order = sorted(rows)
        nets = [rows[w]["net"] for w in order]
        tr = [rows[w]["net"] for w in order if rows[w]["traded"]]
        wins = [x for x in tr if x > 1e-9]; loss = [x for x in tr if x < -1e-9]
        cum = pk = dd = 0.0
        for x in nets:
            cum += x; pk = max(pk, cum); dd = min(dd, cum - pk)
        k = len(nets); m = sum(nets) / k
        sd = (sum((x - m) ** 2 for x in nets) / (k - 1)) ** .5
        c = collections.Counter()
        for r in rows.values():
            c.update(r["cnt"])
        out[n] = {"net_usd": round(sum(nets), 4), "c_per_window": round(100 * m, 3),
                  "ci95_c": [round(100 * (m - 1.96 * sd / k ** .5), 3), round(100 * (m + 1.96 * sd / k ** .5), 3)],
                  "traded": len(tr), "win_rate_pct": round(100 * len(wins) / max(1, len(tr)), 1),
                  "avg_win": round(sum(wins) / max(1, len(wins)), 4),
                  "avg_loss": round(sum(loss) / max(1, len(loss)), 4),
                  "profit_factor": round(sum(wins) / -sum(loss), 3) if loss else None,
                  "max_drawdown_usd": round(dd, 4), "fees_usd": round(sum(r["fees"] for r in rows.values()), 4),
                  "contracts_per_traded": round(sum(r["contracts"] for r in rows.values()) / max(1, len(tr)), 3),
                  "cnt": dict(c)}
        print(n, json.dumps({k2: v for k2, v in out[n].items() if k2 != "cnt"}), flush=True)
    json.dump(out, open(sys.argv[1], "w"), indent=1)
