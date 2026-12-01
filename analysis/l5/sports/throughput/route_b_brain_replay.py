"""Route B with the ACTING brain, by where the value of an unpaired
contract comes from (1 Dec 2026). OFFLINE, SIMULATED: recorded two-venue
tapes (21 Nov, 28 Nov), queue-position fills, the harness model of best-bid
mode (src.pmus_directional_backtest), no order, no venue, no money.

Rows (touch only, $1.00 residual cap, pairing admission, 2 contracts, $12
per market, pair cap 0.97):
  B                      brain off / observing
  B + act, no value      nothing configured, nothing learned: the pairing
                         bid passes through (must equal B)
  B + act, learned       the value the REAL engine learner
                         (Engine._l5_brain_learn_unpaired ->
                         l5_brain_unpaired_value) gives from the settled
                         games of our own fills dated BEFORE each tape
  B + act, learned*      sensitivity: the same history with earlier-era
                         games at full weight (PMUS_L5_BRAIN_ERA_DISCOUNT=1)
  B + act, operator      PMUS_L5_BRAIN_UNPAIRED_VALUE_USD=-0.32

    python3 analysis/l5/sports/throughput/route_b_brain_replay.py OUT.json
"""
import collections
import datetime as dt
import json
import multiprocessing as mp
import os
import random
import sys
import tempfile

sys.path.insert(0, 'analysis/l5/sports/throughput')
sys.path.insert(0, '.')
for _k in [k for k in os.environ if k.startswith("PMUS_")]:
    os.environ.pop(_k)
import scale_common as SCM  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402

A = "analysis/l5/sports/"
TAPE_DAY = {"IS_21nov": "2026-11-21", "OOS_28nov": "2026-11-28"}
BB = {"best_bid": True, "tf_conservative": True, "bb_as_usd": "0.01",
      "bb_min_edge_usd": "0.01", "bb_qty": 2, "bb_max_qty": 2,
      "bb_per_market_usd": "12", "bb_unpaired_usd": "1",
      "bb_pair_admit": True, "bb_levels": [0]}


def history_markets(before_day):
    """Our own settled markets (fills 22-27 Nov, the committed record) of
    games dated before `before_day`, in the engine's book shape."""
    d = json.load(open(A + "reward_economics_20261127/"
                       "orders_fills_22_27nov.json"))
    stl = json.load(open(A + "throughput/inventory_selection_settle.json"))
    out = {}
    for f in d["fills"]:
        s = f["slug"]
        day = next((s[i:i + 10] for i in range(len(s) - 9)
                    if s[i:i + 4] == "2026" and s[i + 4] == "-"), None)
        v_ = stl.get(s)
        v_ = v_.get("px") if isinstance(v_, dict) else v_
        if day is None or day >= before_day or v_ is None:
            continue
        if float(v_) not in (0.0, 1.0):
            continue
        mk = out.setdefault(s, {"pos": {"YES": 0.0, "NO": 0.0},
                                "cost": {"YES": 0.0, "NO": 0.0},
                                "orders": {}, "settle_px": str(v_),
                                "done": True})
        q, p = float(f["qty"]), float(f["px"])
        mk["pos"][f["side"]] += q
        mk["cost"][f["side"]] += q * p
        mk["orders"]["%s-%d" % (f["order_id"], len(mk["orders"]))] = {
            "side": f["side"], "px": str(p), "qty": str(q),
            "filled": str(q), "open": False,
            "placed_at": dt.datetime.fromisoformat(f["t"]).timestamp()}
    for mk in out.values():
        for k in ("pos", "cost"):
            mk[k] = {a: str(round(b, 6)) for a, b in mk[k].items()}
    return out


def learned(before_day, era_discount=None):
    """{sport: USD or None} from the REAL engine learner on that history,
    with the detail of every bucket."""
    from src import pmus_sports_two_sided as M
    from tests.test_pmus_sports_two_sided import FakeVenue
    M.__dict__.setdefault("_ERA_DISCOUNT_DEFAULT", M.L5_BRAIN_ERA_DISCOUNT)
    M.L5_BRAIN_ERA_DISCOUNT = M._ERA_DISCOUNT_DEFAULT \
        if era_discount is None else era_discount
    M.L5_BRAIN_UNPAIRED_VALUE_USD = None
    mks = history_markets(before_day)
    with tempfile.TemporaryDirectory() as td:
        e = M.Engine(FakeVenue(), M.Book(__import__("pathlib").Path(td)
                                         / "s.json"))
        st = e.l5_brain_store()
        e._l5_brain_learn_unpaired(st, mks)
        tab = dict(st.get("unp") or {})
        val = {}
        for sp in ("nba", "nhl", "cfb", "cbb"):
            u = e.l5_brain_unpaired_value("aec-%s-x-y-2026-01-01" % sp)
            val[sp] = None if u["usd"] is None else str(u["usd"])
        detail = {sp: {k: (str(x) if not isinstance(x, (int, float, list,
                                                         type(None)))
                           else x) for k, x in e.l5_brain_unpaired_value(
            "aec-%s-x-y-2026-01-01" % sp).items()} for sp in ("nba", "*")}
    games = sum(1 for m in mks.values() if abs(
        float(m["pos"]["YES"]) - float(m["pos"]["NO"])) >= 1)
    return {"values": val, "buckets": tab, "detail": detail,
            "history_markets": len(mks),
            "history_markets_with_unpaired": games,
            "era_discount": M.L5_BRAIN_ERA_DISCOUNT,
            "min_n": M.L5_BRAIN_MIN_N}


def variants(name, lv):
    v = collections.OrderedDict()
    v["B (brain off or observing)"] = BB
    v["B + act, no value"] = dict(BB, bb_brain_act=True)
    for tag, key in (("learned", "learned"), ("learned*", "learned_full")):
        vals = {k: x for k, x in lv[name][key]["values"].items()
                if x is not None}
        pol = dict(BB, bb_brain_act=True)
        if vals:
            pol["bb_brain_unpaired_value"] = vals
        v["B + act, %s" % tag] = pol
    v["B + act, operator -0.32"] = dict(
        BB, bb_brain_act=True, bb_brain_unpaired_value="-0.32")
    return v


def job(a):
    name, var, pol, slots = a
    sim = dict(SCM.LIVE_SIM, max_markets=slots, ladder_levels=1,
               campaign_usd="60", open_pace_per_min=3, activity_s=900.0,
               pauses=True, keep_fills=True)
    B.PRODUCTION_CFG["residual_cap_usd"] = "1"
    d = SCM.load(name)
    r = SCM.run(d, pol, sim, "queue")
    s = SCM.summary(r)
    dec, mk = collections.Counter(), {}
    for x in r["rows"]:
        dec.update({k: int(v) for k, v in x["decisions"].items()})
        fl = x.get("fill_list") or []
        if not fl:
            continue
        y = sum(float(f["qty"]) for f in fl if f["side"] == "YES")
        n = sum(float(f["qty"]) for f in fl if f["side"] == "NO")
        cy = sum(float(f["qty"]) * float(f["px"]) for f in fl
                 if f["side"] == "YES")
        cn = sum(float(f["qty"]) * float(f["px"]) for f in fl
                 if f["side"] == "NO")
        k = min(y, n)
        mk[name + "|" + x["slug"]] = dict(
            pnl=float(x["trading_pnl"] or 0),
            pair=k * (1 - cy / y - cn / n) if k > 0 else 0.0, pairs=k,
            unp=abs(y - n), fills=len(fl),
            sig=sorted((f["side"], str(f["px"]), str(f["qty"]))
                       for f in fl))
    return dict(set=name, var=var, slots=slots, mk=mk, orders=s["orders"],
                cancels=sum(int(x["cancels"]) for x in r["rows"]),
                hours=float(SCM.hours(d)),
                brain={k: v for k, v in dec.items() if k.startswith(
                    "brain")})


def boot(vals, n=3000, seed=4):
    if len(vals) < 2:
        return float("nan"), float("nan")
    rnd = random.Random(seed)
    x = sorted(sum(rnd.choice(vals) for _ in vals) for _ in range(n))
    return x[int(.05 * n)], x[int(.95 * n) - 1]


def main():
    lv = {}
    for name, day in TAPE_DAY.items():
        lv[name] = {"learned": learned(day),
                    "learned_full": learned(day, era_discount=1.0)}
    args = []
    for slots in (3, None):
        for name in TAPE_DAY:
            for var, pol in variants(name, lv).items():
                args.append((name, var, pol, slots))
    with mp.Pool(4) as p:
        res = p.map(job, args)
    out = {"learned": lv, "rows": {}}
    for slots in (3, None):
        V = collections.OrderedDict()
        for r in res:
            if r["slots"] != slots:
                continue
            a = V.setdefault(r["var"], dict(mk={}, orders=0, cancels=0,
                                            hours=0.0,
                                            brain=collections.Counter()))
            a["mk"].update(r["mk"])
            a["orders"] += r["orders"]
            a["cancels"] += r["cancels"]
            a["hours"] += r["hours"]
            a["brain"].update(r["brain"])
        base = V["B (brain off or observing)"]["mk"]
        print("\n### %s\n" % ("Three slots" if slots else "No slot limit"))
        print("| Row | Fills | Markets | Two-sided | Pairs | Unpaired | "
              "Settled [90%] | Pairs P&L | At -32c per unpaired [90%] | "
              "Markets that differ from B | Brain |")
        print("|" + "---|" * 11)
        for v, a in V.items():
            m = list(a["mk"].values())
            pnl = sum(x["pnl"] for x in m)
            lo, hi = boot([x["pnl"] for x in m])
            m32 = [x["pair"] - 0.32 * x["unp"] for x in m]
            l2, h2 = boot(m32)
            diff = sum(1 for k in set(a["mk"]) | set(base)
                       if (a["mk"].get(k) or {}).get("sig") !=
                       (base.get(k) or {}).get("sig"))
            row = dict(fills=sum(x["fills"] for x in m), markets=len(m),
                       two_sided=sum(1 for x in m if x["pairs"] > 0),
                       pairs=sum(x["pairs"] for x in m),
                       unpaired=sum(x["unp"] for x in m),
                       settled=round(pnl, 4), settled_ci=[lo, hi],
                       pairs_pnl=round(sum(x["pair"] for x in m), 4),
                       at_minus_32c=round(sum(m32), 4), at_32c_ci=[l2, h2],
                       markets_differ_from_B=diff, brain=dict(a["brain"]),
                       orders=a["orders"], cancels=a["cancels"],
                       hours=round(a["hours"], 2))
            out["rows"]["%s|%s" % (slots, v)] = row
            print("| %s | %d | %d | %d | %.0f | %.0f | %+.2f [%+.2f, %+.2f]"
                  " | %+.2f | %+.2f [%+.2f, %+.2f] | %d | %s |" % (
                      v, row["fills"], row["markets"], row["two_sided"],
                      row["pairs"], row["unpaired"], pnl, lo, hi,
                      row["pairs_pnl"], row["at_minus_32c"], l2, h2, diff,
                      dict(a["brain"]) or "-"))
    print("\nLearned value of an unpaired contract before each tape:")
    for name in lv:
        for key in ("learned", "learned_full"):
            x = lv[name][key]
            print("  %s %s: games with unpaired %d of %d markets, era "
                  "discount %s, values %s, all-sports bucket %s" % (
                      name, key, x["history_markets_with_unpaired"],
                      x["history_markets"], x["era_discount"], x["values"],
                      x["buckets"].get("*")))
    if len(sys.argv) > 1:
        json.dump(out, open(sys.argv[1], "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
