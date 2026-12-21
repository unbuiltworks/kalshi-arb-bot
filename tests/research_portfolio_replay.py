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
from research import portfolio_gap as PG
from research.portfolio_ledger import Ledger
from research.post_add_delay import PostAddDelay
from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import research_combined_add_classes as R
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"
ZERO = D(0)
BASE = os.environ.get("L5_PF_BASE", "all")
PEAK_RAW = os.environ.get("L5_PF_PEAK_RAW") == "1"
#: L5_PF_TRACE=1 also writes every two-sided decision, the order events and the venue's order outcomes
TRACE = os.environ.get("L5_PF_TRACE") == "1"
#: fixed distance for the "+adds/+comps/+both" arms (owner, #251 7929773341). Not a tuned value.
BEHIND_TICKS = 3
#: "selector@0.02" = selector with a simulated per-window repair allowance (research.portfolio_ledger)
ARMS = tuple(os.environ.get("L5_PF_ARMS", "unchanged,selector,stop").split(","))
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
if os.environ.get("L5_PF_SYNTH") == "1":      # control paths (no settlement: winner = side of the last bid)
    for k, rows in R.PATHS.items():
        if not k.startswith("recorded_"):
            WIN["SYN_" + k] = {"rows": list(rows), "winner": UP if D(str(rows[-1][1])) > D("0.5") else DOWN,
                               "winner_src": "SYNTHETIC control path, last bid"}
i, n = (int(x) for x in os.environ.get("L5_TAPE_SLICE", "0/1").split("/"))
KEYS = [s for k, s in enumerate(sorted(WIN)) if k % n == i]
OPENINGS = [o for o in os.environ.get("L5_TAPE_OPENINGS", "default,atbid").split(",") if o]
OUT = []


class Log(list):
    repair = None


def _d(x):
    return x if isinstance(x, D) else D(str(x))


def _find(o, key, depth=0):
    if isinstance(o, dict) and depth < 6:
        if key in o and isinstance(o[key], dict):
            return o[key]
        for v in o.values():
            r = _find(v, key, depth + 1)
            if r is not None:
                return r
    return None


def install(mp, arm, log):
    real = DI.engine
    # "<arm>+adds|comps|both": post-pair quotes of that class are capped at (side best bid - BEHIND_TICKS)
    arm, _, beh = arm.partition("+")
    assert beh in ("", "adds", "comps", "both", "delay4"), beh
    gate = PostAddDelay(4) if beh == "delay4" else None
    if gate is not None:
        beh = ""
    st = {"ok": None, "peak": None, "led": Ledger(arm.split("@")[1]) if "@" in arm else None, "cycle": False}
    rp = log.repair = {"balanced_negative_decisions": 0, "no_upstream_proposal": {}, "activations": 0,
                       "charged_submissions": 0, "completed_cycles": 0, "min_required_spend": None,
                       "needs_more_than_left": 0}

    ctx = {}

    def filt(out, tr, kw):
        qty = {s: _d(kw["qty"][s]) for s in (UP, DOWN)}
        cost = {s: _d(kw["cost"][s]) for s in (UP, DOWN)}
        if arm == "unchanged" or min(qty.values()) <= 0 or min(cost.values()) <= 0:
            return out, tr
        t = kw["t_in_window_s"]
        fl = WW.floor(qty, cost)
        if PEAK_RAW:      # superseded first run: a negative floor became the peak and select() returned ()
            st["peak"] = fl if st["peak"] is None else max(st["peak"], fl)
        else:             # protected profit is never negative; the raw floor is logged separately
            st["peak"] = max(ZERO, fl if st["peak"] is None else st["peak"], fl)
        rec = {"t": float(t), "floor": str(fl), "peak": str(st["peak"]), "proposed": len(out)}
        if TRACE:
            bk = kw.get("book")
            rec.update(qty={s: str(qty[s]) for s in qty}, cost={s: str(cost[s]) for s in cost},
                       upstream=[[o["side"], str(_d(o["price"])), str(_d(o["qty"])), str(o.get("kind"))] for o in out],
                       upstream_why=str((tr.get("base") or {}).get("why") or tr.get("why")),
                       own=[[sd, str(q), str(p)] for sd, q, p in (kw.get("own") or [])],
                       pending=[[str(y) for y in x] for x in (kw.get("pending") or [])],
                       book=None if not isinstance(bk, dict) else [str(bk.get("bid")), str(bk.get("ask"))])
            cp = _find(ctx.get("tr") if ctx.get("tr") is not None else tr, "completion_payoff")
            if cp is not None:
                rec["completion_payoff"] = {k: (v if isinstance(v, (bool, type(None), dict)) else str(v))
                                            for k, v in cp.items() if not k.startswith("_")}
        if arm == "stop":
            rec["admitted"] = 0
            rec["dropped_kinds"] = sorted({str(o.get("kind")) for o in out})
            log.append(rec)
            tr["portfolio"] = rec
            return [], tr
        if st["ok"] is None:
            # orders already resting when both sides are first held were sent as initial purchases
            st["ok"] = {(sd, _d(p)) for sd, q, p in (kw.get("own") or []) if p is not None}
        cfg, dcfg, book = kw["cfg"], kw["dcfg"], kw.get("book")
        f = cfg.get("maker_fee_per_share") or ZERO
        own = {sd: (_d(q), _d(p)) for sd, q, p in (kw.get("own") or []) if p is not None}
        own_set = {(sd, _d(p)) for sd, q, p in (kw.get("own") or []) if p is not None}
        pending = list(kw.get("pending") or [])

        def bid(side, q, px):
            p = DI.ESTIMATORS[dcfg["estimator"]](side, book) if isinstance(book, dict) else None
            b = WW.bid_of(side, book) if isinstance(book, dict) else None
            if p is None or b is None:
                return None
            val = p - dcfg["adverse_haircut"] - dcfg["fill_adverse_ticks"] * DI.TICK
            val = min(D(1), max(ZERO, val))
            return PA.Bid(side, _d(q), _d(px), _d(q) * f, val, DI.fill_prob(b - _d(px), D("300") - _d(t)))
        if beh:
            light = None if qty[UP] == qty[DOWN] else (UP if qty[UP] < qty[DOWN] else DOWN)
            new, seen, bh = [], set(), {"changed": 0, "skipped_invalid": 0, "kept_resting": 0, "quotes": []}
            for o in out:
                comp = light is not None and o["side"] == light
                if (beh == "both") or (beh == "comps") == comp:
                    up_px, r = _d(o["price"]), own.get(o["side"])
                    b = WW.bid_of(o["side"], book) if isinstance(book, dict) else None
                    if b is None:                 # no decision-time book: an admitted resting quote stays
                        px = r[1] if r is not None and (o["side"], r[1]) in st["ok"] else None
                    else:
                        cap = min(up_px, _d(b) - BEHIND_TICKS * DI.TICK)
                        px = cap
                        if r is not None and (o["side"], r[1]) in st["ok"] \
                                and cap - WW.PAYOFF_HYST_TICKS * DI.TICK <= r[1] <= cap:
                            px = r[1]             # the controller's own one-tick hysteresis; never above the cap
                            bh["kept_resting"] += 1
                    if px is None or px < DI.TICK:
                        bh["skipped_invalid"] += 1
                        continue
                    if px != up_px:
                        bh["changed"] += 1
                        o = dict(o, price=px)
                    if TRACE:
                        bh["quotes"].append([o["side"], "COMP" if comp else "ADD", str(up_px), str(px), str(b)])
                if (o["side"], _d(o["price"])) in seen:
                    continue
                seen.add((o["side"], _d(o["price"])))
                new.append(o)
            out = new
            rec["behind"] = bh
        kept, fresh, why = [], [], []
        for o in out:
            k = (o["side"], _d(o["price"]))
            r = own.get(o["side"])
            if k in own_set and (PEAK_RAW or k in st["ok"]):
                kept.append(o)
            elif k in own_set:
                why.append("RESTING_NEVER_ADMITTED")      # e.g. a ladder rung placed outside the engine
            elif r is not None:
                why.append("REPRICE_NOT_FRESH")
            else:
                fresh.append(o)
        if gate is not None:
            okd = gate.observe(float(t), qty)
            rec["delay"] = {"eligible": okd, "since": gate.since, "withheld": 0 if okd else len(fresh)}
            if not okd:           # only fresh quotes wait; resting orders, cancels and cutoffs are untouched
                why += ["POST_ADD_DELAY"] * len(fresh)
                fresh = []
        resting = [bid(o["side"], o["qty"], o["price"]) for o in kept]
        # ready: nothing is being withdrawn on this decision and nothing is outstanding beyond the resting orders
        ready = all(any((k["side"], _d(k["price"])) == x for k in kept) for x in own_set) \
            and len(pending) == len(own_set) \
            and None not in resting
        led = st["led"]
        risk = ZERO
        bal_neg = qty[UP] == qty[DOWN] and fl < 0
        if led is not None:
            was = led.spent
            led.refresh(qty, {(sd, p) for sd, (q, p) in own.items()} | {(x[0], _d(x[2])) for x in pending})
            if led.spent > was:
                st["cycle"] = True
            if st["cycle"] and qty[UP] == qty[DOWN]:
                rp["completed_cycles"] += 1
                st["cycle"] = False
            # a repair cycle may START only from equal holdings with a negative floor and no protected profit
            if bal_neg and st["peak"] == ZERO:
                risk = led.left()
        if bal_neg:
            rp["balanced_negative_decisions"] += 1
            if not fresh:
                k = "KEPT_OR_REPRICE" if out else str((tr.get("base") or {}).get("why") or tr.get("why"))
                rp["no_upstream_proposal"][k] = rp["no_upstream_proposal"].get(k, 0) + 1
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
                               WW.bound_limits(kw.get("limits")), ready=ready, risk_left=risk)
        alt = None
        mode = arm[3] if arm.startswith("alt") else None
        if mode and not chosen and cands and qty[UP] != qty[DOWN]:
            # the selector holds: ONE gap-reducing bid may be admitted on its whole-position effect
            light = UP if qty[UP] < qty[DOWN] else DOWN
            pend_l = sum((_d(x[1]) for x in pending if x[0] == light), ZERO)
            got = PG.pick(qty, cost, st["peak"], [x for x in resting if x is not None], [b for _, b in cands],
                          WW.bound_limits(kw.get("limits")), ready=ready, mode=mode, pending_light=pend_l)
            if got is not None:
                o0, b0 = next((o, b) for o, b in cands if b.side == got.side and b.price == got.price)
                aft = PG.after_fill(qty, cost, got)
                alt = (dict(o0, qty=got.qty) if got.qty != b0.qty else o0, b0)
                rec["alt"] = {"side": got.side, "price": str(got.price), "qty": str(got.qty),
                              "upstream_qty": str(b0.qty), "floor_before": str(min(PG.payoffs(qty, cost).values())),
                              "floor_after_if_filled": str(min(aft.values())),
                              "both_positive_if_filled": min(aft.values()) > 0,
                              "standalone_ev": str(got.qty * (got.value - got.price) - got.fee)}
        n_charged = rp["charged_submissions"]
        for o, b in cands:
            drop = max(ZERO, fl - min(PA.assess(qty, cost, [b], WW.bound_limits(kw.get("limits")))[0].values()))
            if b in chosen and led is not None and risk > ZERO and drop > ZERO:
                led.admit(b.side, b.price, b.qty, drop, qty[b.side])
                rp["charged_submissions"] += 1
            elif b not in chosen and bal_neg and ready and drop > ZERO \
                    and b.fill_probability > 0 and b.qty * (b.value - b.price) > b.fee:
                # an edge-positive clip refused only because it lowers the floor: what it would need
                rp["min_required_spend"] = drop if rp["min_required_spend"] is None else min(rp["min_required_spend"], drop)
                rp["needs_more_than_left"] += 1
        if rp["charged_submissions"] > n_charged:
            rp["activations"] += 1
        if led is not None:
            rec["ledger"] = {"left": str(led.left()), "spent": str(led.spent)}
        for o, b in cands:
            if b in chosen or (alt is not None and b is alt[1]):
                continue
            if not ready:
                why.append("NOT_READY")
            elif not (b.fill_probability > 0 and b.qty * (b.value - b.price) > b.fee):
                why.append("NO_EDGE_AT_CONTROLLER_VALUE")
            else:
                why.append("RETENTION_OR_RISK")
        if TRACE:
            rec["ready"] = bool(ready)
            rec["risk"] = str(risk)
            rec["fresh"] = [[b.side, str(b.price), str(b.qty), str(b.fee), str(b.value), str(b.fill_probability),
                             b in chosen] for _, b in cands]
        rec.update(admitted=len(chosen) + (1 if alt else 0), kept=len(kept), refused=why,
                   admitted_clips=[[b.side, str(b.price), str(b.qty)] for b in chosen]
                   + ([[alt[1].side, str(alt[1].price), str(_d(alt[0]["qty"]))]] if alt else []),
                   kept_clips=[[o["side"], str(_d(o["price"])), str(_d(o["qty"]))] for o in kept],
                   cands=[[b.side, str(b.qty), str(b.price), str(b.value), str(b.fill_probability)] for _, b in cands])
        st["ok"] |= {(b.side, b.price) for b in chosen}
        if alt:
            st["ok"].add((alt[1].side, alt[1].price))
        rec["kinds"] = sorted({str(o.get("kind")) for o in fresh})
        log.append(rec)
        tr["portfolio"] = rec
        return kept + [o for o, b in cands if b in chosen] + ([alt[0]] if alt else []), tr

    real_l = X.Btc5mExecutor._winwin_cheap_ladder

    def ladder_on():
        c = WW.cheap_ladder_config()
        return not PEAK_RAW and not X._MH().on() and c is not None and c != WW.INVALID

    def engine(**kw):
        out, tr = real(**kw)
        ctx["tr"] = tr
        if ladder_on():           # the ladder step rewrites the proposal after the engine: filter there
            ctx.update(kw=kw, fresh=True)
            return out, tr
        return filt(out, tr, kw)

    def ladder(self, market, want, st_, pend, own, mine, t_in_window_s, cfg, dcfg, lims, *a, **k):
        want2, ltr = real_l(self, market, want, st_, pend, own, mine, t_in_window_s, cfg, dcfg, lims, *a, **k)
        if arm == "unchanged":
            return want2, ltr
        kw = ctx.get("kw") if ctx.pop("fresh", False) else None
        if kw is None:            # no engine call on this decision: no book for a value, nothing fresh is admitted
            kw = {"qty": st_["qty"], "cost": st_["cost"], "pending": pend, "own": own, "book": None,
                  "t_in_window_s": t_in_window_s, "cfg": cfg, "dcfg": dcfg, "limits": lims}
        h = {}
        res = filt(want2, h, kw)[0]
        if isinstance(ltr, dict) and "portfolio" in h:
            ltr["portfolio"] = h["portfolio"]
        return res, ltr
    mp.setattr(DI, "engine", engine)
    mp.setattr(X.Btc5mExecutor, "_winwin_cheap_ladder", ladder)
    return real


def fills_of(sim, log):
    """every filled order with its send time and where it came from. `log` = this arm's two-sided decisions."""
    v, out = sim.venue, []
    t0 = log[0]["t"] if log else None
    adm = {(x["t"], c[0], D(c[1])) for x in log for c in x.get("admitted_clips") or ()}
    sends = [e for e in sim.ev if e[0] == "SEND"]
    used = set()
    for oid, it in v.by_oid.items():
        q = D(str(v.cum[oid]))
        if q <= 0:
            continue
        px = D(str(it["price"]))
        k = next((j for j, e in enumerate(sends) if j not in used and e[2] == it["side"] and D(e[3]) == px
                  and D(e[4]) == D(str(it["qty"]))), None)
        ts = None
        if k is not None:
            used.add(k)
            ts = sends[k][1]
        if it.get("post_only") is not True:
            src = "TAKER_OUTSIDE_ENGINE"
        elif t0 is None or ts is None or ts < t0:
            src = "SENT_BEFORE_BOTH_SIDES_HELD"
        elif any(abs(a[0] - ts) < 0.06 and a[1:] == (it["side"], px) for a in adm):   # wake times are not on the grid
            src = "SELECTOR_ADMISSION"
        else:
            src = "POST_PAIR_NOT_AN_ADMISSION"
        out.append([ts, it["side"], str(q), str(px), src])
    return sorted(out, key=lambda r: (r[0] is None, r[0] or 0, r[1]))


@pytest.mark.parametrize("opening", OPENINGS)
@pytest.mark.parametrize("key", KEYS)
def test_window(tmp_path, monkeypatch, key, opening, capsys):
    w = WIN[key]
    rec = {"key": key, "opening": opening, "base": BASE, "winner": w["winner"], "winner_src": w["winner_src"],
           "first_receipt_s": next(r[0] for r in w["rows"] if r[1] is not None)}
    for arm in ARMS:
        log = Log()
        with monkeypatch.context() as m:
            install(m, arm, log)
            try:
                sim, seen = R.run(tmp_path / arm, m, w["rows"], R.OPENINGS[opening], BASE)
                r = R.summarise(sim, seen)
                tr_ = {} if not TRACE else {"log": list(log), "ev": [[str(y) for y in e] for e in sim.ev], "orders": [
                    [it["side"], str(it["price"]), str(it["qty"]), str(sim.venue.cum[oid]), it.get("post_only")]
                    for oid, it in sim.venue.by_oid.items()]}
                rec[arm] = {"trace": tr_, "inv": r["inv"], "fees": r["fees"], "taker": r["taker"], "pay_up": r["pay_up"],
                            "pay_down": r["pay_down"], "outlay": r["outlay"],
                            "settled": r["pay_up"] if w["winner"] == UP else r["pay_down"],
                            "fills": fills_of(sim, log), "n_decisions_two_sided": len(log),
                            "first_two_sided": None if not log else {"t": log[0]["t"], "floor": log[0]["floor"]},
                            "max_peak": None if not log else str(max(D(x["peak"]) for x in log)),
                            "min_floor": None if not log else str(min(D(x["floor"]) for x in log)),
                            "admitted": sum(x.get("admitted") or 0 for x in log),
                            "refused": sorted({y for x in log for y in x.get("refused") or ()}),
                            "refused_n": {k: sum(1 for x in log for y in x.get("refused") or () if y == k)
                                          for k in {y for x in log for y in x.get("refused") or ()}},
                            "peak": log[-1]["peak"] if log else None,
                            "repair": None if log.repair is None else dict(
                                log.repair, min_required_spend=None if log.repair["min_required_spend"] is None
                                else str(log.repair["min_required_spend"]),
                                spent=next((x["ledger"]["spent"] for x in reversed(log) if "ledger" in x), None))}
            except Exception as e:  # keep the window, record the failure
                rec[arm] = {"error": "%s: %s" % (type(e).__name__, str(e)[:200])}
    OUT.append(rec)
    capsys.readouterr()


def test_zz_write():
    if os.environ.get("L5_PF_OUT"):
        json.dump(OUT, open(os.environ["L5_PF_OUT"], "w"), indent=0)
