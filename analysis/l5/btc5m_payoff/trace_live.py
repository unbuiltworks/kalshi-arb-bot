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
                                           straddle_payoff_sizing=True, **TAKER),
         "UNIFIED": dict(straddle_stop_adding_below_cost=True, straddle_payoff_sizing=True,
                         straddle_unified_sizing=True, **TAKER)}
FAITHFUL = os.environ.get("FAITHFUL") == "1"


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
    log = []
    def pay():
        c = cost["UP"] + cost["DOWN"] + fees
        return round(pos["UP"] - c, 4), round(pos["DOWN"] - c, 4)
    for i, (t, bid, ask) in enumerate(smp):
        if t >= 300:
            break
        own = {"UP": (bid, ask), "DOWN": (round(1 - ask, 4), round(1 - bid, 4))}
        for o in list(rest) + [d for d, u in dying if u >= i]:
            if o["live"] > i:
                continue
            if own[o["side"]][1] <= o["px"] - TICK + 1e-9:
                b4 = pay()
                pos[o["side"]] += o["qty"]
                cost[o["side"]] += o["qty"] * o["px"]
                cnt["maker_fill"] += 1
                log.append({"t": t, "ev": "FILL_MAKER", "side": o["side"], "px": o["px"], "qty": o["qty"], "reason": o["reason"], "age": round(t - o["t0"], 1), "before": b4, "after": pay(), "pos": dict(pos), "cost": {k: round(v, 4) for k, v in cost.items()}})
                (rest.remove(o) if o in rest else None)
                dying = [(d, u) for d, u in dying if d is not o]
        dying = [(d, u) for d, u in dying if u >= i]
        for o in list(ioc):
            if o["live"] <= i:
                a = own[o["side"]][1]
                if a <= o["px"] + 1e-9:
                    pos[o["side"]] += o["qty"]
                    cost[o["side"]] += o["qty"] * a
                    b4 = pay()
                    fees += vfee(a, o["qty"])
                    cnt["taker_fill"] += 1
                    log.append({"t": t, "ev": "FILL_TAKER", "side": o["side"], "px": a, "qty": o["qty"], "before": b4, "after": pay(), "pos": dict(pos)})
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
        if FAITHFUL:
            rs += [{"id": o["id"], "side": o["side"], "price": D(str(o["px"])), "qty": D(str(o["qty"])),
                    "age_s": t - o["t0"], "reason": o["reason"], "cancel_pending": True} for o, u in dying]
        try:
            r = C.decide(book={"bid": str(bid), "ask": str(ask), "age_s": 0.1},
                         t_in_window_s=t, inventory=inv, resting=rs, params=p,
                         p_up=None)
        except Exception as e:  # noqa: BLE001
            cnt["decide_error:" + type(e).__name__] += 1
            continue
        ev_ = r.get("evaluation") or {}
        log.append({"t": t, "ev": "DECIDE", "bid": bid, "ask": ask, "action": r.get("action"), "why": r.get("why"),
                    "sizing": ev_.get("payoff_sizing") if isinstance(ev_, dict) else None,
                    "orders": [{k: str(v) for k, v in o.items() if k in ("op", "side", "price", "qty", "reason", "post_only", "id")} for o in r["orders"]],
                    "pos": dict(pos), "pay": pay(), "nrest": len(rest),
                    "rest": [(x["side"], x["px"], x["qty"]) for x in rest]})
        for o in r["orders"]:
            if o.get("op") == "CANCEL":
                hit = [x for x in rest if x["id"] == o["id"]]
                for x in hit:
                    rest.remove(x)
                    dying.append((x, i + 1))
                    cnt["cancel"] += 1
            elif o.get("op", "PLACE") == "PLACE" and o.get("intent", "BUY") == "BUY":
                if FAITHFUL and dying:
                    cnt["cancel_pending_refused"] += 1
                    continue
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
                     "contracts": sum(pos.values()), "cnt": dict(cnt), "log": log, "y": y, "smp": smp}



if __name__ == "__main__":
    import pickle
    jobs = [(os.environ["CONF"], w) for w in sorted(ts)]
    with mp.get_context("fork").Pool(os.cpu_count()) as pool:
        res = {w: r for n, w, r in pool.imap_unordered(run, jobs, chunksize=8)}
    pickle.dump(res, open(sys.argv[1], "wb"))
