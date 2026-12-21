"""OFFLINE, MODELED. Three arms on the same recorded top-of-book rows, unchanged controller sources:

  unchanged  the controller as it is
  selector   research.portfolio_accum.select() filters the controller's OWN post-pair proposals
  stop       no proposal is admitted once both sides are held (stop after the initial purchases)

The selector sees only what the controller has at the decision: held qty / all-in cost, its outstanding and
resting orders, its limits, the book. Value conditional on a fill = the controller's estimator (book mid of the
side) less its adverse haircut and fill-adverse ticks; fill probability = the controller's fill table. Peak is
the running maximum of the locked floor min(Q) - C in this window. risk_left is ZERO: no budget is created.
A proposal that re-prices a resting order is not a fresh clip: it is dropped, the controller withdraws the
resting order, and the side is evaluated fresh on a later decision.

Run: L5_TAPE_ROWS=<rows json> | L5_BENCH_ROWS=<recorded lane rows>  L5_PF_OUT=<out json>
     [L5_TAPE_SLICE=i/n] [L5_PF_BASE=all|recovery] [L5_TAPE_OPENINGS=default,atbid]
     python -m pytest tests/research_portfolio_replay.py -q -p no:cacheprovider
Through-only fills on top-of-book: NOT fill evidence, NOT realized profit. No source file is changed; the
wrapper lives in this process only.
"""
import json
import os
from decimal import Decimal as D

import pytest

from research import portfolio_accum as PA
from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_winwin_seed as WW
from tests import research_combined_add_classes as R
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"
ZERO = D(0)
BASE = os.environ.get("L5_PF_BASE", "all")
ARMS = ("unchanged", "selector", "stop")
WIN = {}
if os.environ.get("L5_TAPE_ROWS"):
    for slug, w in json.load(open(os.environ["L5_TAPE_ROWS"])).items():
        rows = [(float(t), b, a) for t, b, a in w["rows"]]
        if rows[0][0] > 0:
            rows = [(0.0, None, None)] + rows          # no book before the first recorded receipt
        WIN[slug] = {"rows": rows, "winner": w["winner"], "winner_src": "recorded settlement"}
if os.environ.get("L5_BENCH_ROWS"):
    for k, r in json.load(open(os.environ["L5_BENCH_ROWS"])).items():
        rows = [(float(t), b, a) for t, b, a in r[0]]
        if rows[0][0] > 0:
            rows = [(0.0, None, None)] + rows
        last = D(r[0][-1][1])
        WIN["F_" + k] = {"rows": rows, "winner": UP if last > D("0.5") else DOWN,
                         "winner_src": "INFERRED from the last recorded bid %s" % last}
i, n = (int(x) for x in os.environ.get("L5_TAPE_SLICE", "0/1").split("/"))
KEYS = [s for k, s in enumerate(sorted(WIN)) if k % n == i]
OPENINGS = [o for o in os.environ.get("L5_TAPE_OPENINGS", "default,atbid").split(",") if o]
OUT = []


def _d(x):
    return x if isinstance(x, D) else D(str(x))


def install(mp, arm, log):
    real = DI.engine
    st = {"peak": None}

    def engine(**kw):
        out, tr = real(**kw)
        qty = {s: _d(kw["qty"][s]) for s in (UP, DOWN)}
        cost = {s: _d(kw["cost"][s]) for s in (UP, DOWN)}
        if arm == "unchanged" or min(qty.values()) <= 0 or min(cost.values()) <= 0:
            return out, tr
        t = kw["t_in_window_s"]
        fl = WW.floor(qty, cost)
        st["peak"] = fl if st["peak"] is None else max(st["peak"], fl)
        rec = {"t": float(t), "floor": str(fl), "peak": str(st["peak"]), "proposed": len(out)}
        if arm == "stop":
            rec["admitted"] = 0
            log.append(rec)
            tr["portfolio"] = rec
            return [], tr
        cfg, dcfg, book = kw["cfg"], kw["dcfg"], kw.get("book")
        f = cfg.get("maker_fee_per_share") or ZERO
        own = {sd: (_d(q), _d(p)) for sd, q, p in (kw.get("own") or []) if p is not None}
        pending = list(kw.get("pending") or [])

        def bid(side, q, px):
            p = DI.ESTIMATORS[dcfg["estimator"]](side, book) if isinstance(book, dict) else None
            b = WW.bid_of(side, book) if isinstance(book, dict) else None
            if p is None or b is None:
                return None
            val = p - dcfg["adverse_haircut"] - dcfg["fill_adverse_ticks"] * DI.TICK
            val = min(D(1), max(ZERO, val))
            return PA.Bid(side, _d(q), _d(px), _d(q) * f, val, DI.fill_prob(b - _d(px), D("300") - _d(t)))
        kept, fresh, why = [], [], []
        for o in out:
            r = own.get(o["side"])
            if r is not None and r[1] == _d(o["price"]):
                kept.append(o)
            elif r is not None:
                why.append("REPRICE_NOT_FRESH")
            else:
                fresh.append(o)
        resting = [bid(sd, q, p) for sd, (q, p) in own.items() if any(k["side"] == sd for k in kept)]
        # ready: nothing is being withdrawn on this decision and nothing is outstanding beyond the resting orders
        ready = all(any(k["side"] == sd for k in kept) for sd in own) and len(pending) == len(own) \
            and None not in resting
        cands = []
        for o in fresh:
            b = bid(o["side"], o["qty"], o["price"])
            if b is None or not PA.valid(b):
                why.append("VALUE_UNAVAILABLE")
            else:
                cands.append((o, b))
        chosen = ()
        if cands:
            chosen = PA.select(qty, cost, st["peak"], [x for x in resting if x is not None], [b for _, b in cands],
                               WW.bound_limits(kw.get("limits")), ready=ready, risk_left=ZERO)
        for o, b in cands:
            if b in chosen:
                continue
            if not ready:
                why.append("NOT_READY")
            elif not (b.fill_probability > 0 and b.qty * (b.value - b.price) > b.fee):
                why.append("NO_EDGE_AT_CONTROLLER_VALUE")
            else:
                why.append("RETENTION_OR_RISK")
        rec.update(admitted=len(chosen), kept=len(kept), refused=why,
                   cands=[[b.side, str(b.qty), str(b.price), str(b.value), str(b.fill_probability)] for _, b in cands])
        log.append(rec)
        tr["portfolio"] = rec
        return kept + [o for o, b in cands if b in chosen], tr
    mp.setattr(DI, "engine", engine)
    return real


def fills_of(sim):
    v, out = sim.venue, []
    for oid, it in v.by_oid.items():
        q = D(str(v.cum[oid]))
        if q > 0:
            out.append([it["side"], str(q), str(it["price"]), it.get("post_only") is True])
    return sorted(out)


@pytest.mark.parametrize("opening", OPENINGS)
@pytest.mark.parametrize("key", KEYS)
def test_window(tmp_path, monkeypatch, key, opening, capsys):
    w = WIN[key]
    rec = {"key": key, "opening": opening, "base": BASE, "winner": w["winner"], "winner_src": w["winner_src"],
           "first_receipt_s": next(r[0] for r in w["rows"] if r[1] is not None)}
    for arm in ARMS:
        log = []
        with monkeypatch.context() as m:
            install(m, arm, log)
            try:
                sim, seen = R.run(tmp_path / arm, m, w["rows"], R.OPENINGS[opening], BASE)
                r = R.summarise(sim, seen)
                rec[arm] = {"inv": r["inv"], "fees": r["fees"], "taker": r["taker"], "pay_up": r["pay_up"],
                            "pay_down": r["pay_down"], "outlay": r["outlay"],
                            "settled": r["pay_up"] if w["winner"] == UP else r["pay_down"],
                            "fills": fills_of(sim), "n_decisions_two_sided": len(log),
                            "admitted": sum(x.get("admitted") or 0 for x in log),
                            "refused": sorted({y for x in log for y in x.get("refused") or ()}),
                            "refused_n": {k: sum(1 for x in log for y in x.get("refused") or () if y == k)
                                          for k in {y for x in log for y in x.get("refused") or ()}},
                            "peak": log[-1]["peak"] if log else None}
            except Exception as e:  # keep the window, record the failure
                rec[arm] = {"error": "%s: %s" % (type(e).__name__, str(e)[:200])}
    OUT.append(rec)
    capsys.readouterr()


def test_zz_write():
    if os.environ.get("L5_PF_OUT"):
        json.dump(OUT, open(os.environ["L5_PF_OUT"], "w"), indent=0)
