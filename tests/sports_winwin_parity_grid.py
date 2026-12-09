"""Deterministic input grid for the default-off parity check of the Sports
Win-Win maker and its shadow hook. `outputs()` serialises W.decide() for
every config and every SPORTS_WINWIN_SHADOW log line (accumulation flag
absent). The golden file was generated at 78a8e346 with this same grid."""
from decimal import Decimal as D
import json

from src import sports_winwin_maker as W
from src import sports_winwin_shadow as S

BOOKS = [("0.50", "0.52"), ("0.10", "0.13"), ("0.88", "0.90"),
         ("0.02", "0.04"), ("0.96", "0.98"), ("0.40", "0.47")]
INVS = [({}, {}), ({"YES": "10"}, {"YES": "4.80"}),
        ({"NO": "6"}, {"NO": "2.70"}),
        ({"YES": "5", "NO": "3"}, {"YES": "2.40", "NO": "1.35"})]
RESTING = [{}, {"NO": ("0.46", "5")}, {"YES": ("0.48", "3"),
                                       "NO": ("0.40", "5")}]
FLAGS = [dict(), dict(jump=True), dict(inplay=True, velocity_ticks=4,
                                      lone_age_s=1000.0)]


def _q(d):
    return {"quotes": {s: None if q is None else [str(q[0]), str(q[1])]
                       for s, q in d.quotes.items()},
            "taker": None if d.taker is None else [str(x) for x in d.taker],
            "why": d.why}


def outputs():
    res = []
    for (b, a) in BOOKS:
        for fl in FLAGS:
            book = W.Book(D(b), D(a), D(50), D(50), **fl)
            for pos, cost in INVS:
                for rest in RESTING:
                    inv = W.Inventory()
                    for s in W.SIDES:
                        inv.qty[s] = D(pos.get(s, "0"))
                        inv.cost[s] = D(cost.get(s, "0"))
                    r = {s: (D(rest[s][0]), D(rest[s][1])) if s in rest
                         else None for s in W.SIDES}
                    for cfg in S.CONFIGS:
                        res.append(_q(W.decide(cfg, W.PMUS, book,
                                               inv.copy(), r)))
        for pos, cost in INVS:
            for rest in RESTING:
                mk = {"pos": pos, "cost": cost, "orders": {
                    s: {"open": True, "side": s, "px": p, "qty": q,
                        "filled": "1"} for s, (p, q) in rest.items()}}
                calls = []
                S.shadow_pass("x", mk, {"bid": b, "ask": a},
                              lambda k, **kw: calls.append([k, kw]),
                              env={S.ENV: "1"})
                res.append(calls)
    return json.loads(json.dumps(res, sort_keys=True, default=str))
