"""BTC5m maker-hybrid END-TO-END ACCEPTANCE HARNESS (offline; mechanism only, not venue evidence).

Drives the production runner + controller + executor + maker-hybrid CYCLE step (tests.test_l5_btc5m_maker_hybrid
`_msim`, the fix2 simulated venue) with the live lane configuration of go26/C101 (keys only; see LIVE_ENV) through
one continuous 5-minute window per scenario, with scripted books and scripted fills, and records for each scenario:

  * the action trace: every `_place` call (side, price, qty, kind, post_only, placed / refused + reason), every
    exact-id cancel, every MH fallback / cycle-taker outcome and every pre-send abort;
  * the final inventory and the settlement payoff vector (if UP / if DOWN), net of fees (maker 0; a crossing
    fill is charged the venue fee coefficient 0.11 x q x p x (1-p), the coefficient the controller uses);
  * a verdict per owner requirement 1-6 (PASS / FAIL / N/A with the evidence).

The venue confirms a cancel only after `CANCEL_LAG_READS` further order reads (the order stays NEW until then), so
requirement 6 (a reservation is released only after the venue confirms the cancellation) is checked on every
step: no order's reservation hold may shrink below its unfilled notional while the venue still reports it open.

Nothing here touches a venue, a credential or a deployment."""
from __future__ import annotations

import json
import math
from decimal import Decimal as D
from typing import Any, Callable, Dict, List, Optional

from src import l5_btc5m_completion_priority as CP
from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_shared_reservation as RESV
from tests import test_l5_btc5m_maker_hybrid as H
from tests import test_l5_btc5m_winwin_live_fix2 as F

UP, DN = "UP", "DOWN"
CENT = D("0.01")
FEE_COEF = D("0.11")
CANCEL_LAG_READS = 1
M0 = F.M0

#: L5_BTC5M_MAKER_HYBRID_PARAMS of go26/C101_1530 (non-secret; F1 ld_dynamic on)
MH_PARAMS = json.dumps({"ladder_mode": "CYCLE", "ld_max_adds": 1, "pair_ceiling": "0.96",
                        "completion_ceiling": "0.98", "rung_margins": ["0.04", "0.06", "0.12"], "ld_dynamic": True})
#: the go26/C101_1530 execution switches this driver exercises (keys from lv.min.json; no ids, no secrets).
#: The rest of the live arm set (approval, envelope, limits, accumulation, adaptive completion, ...) is the
#: package the fix2 harness generates with --maker-hybrid --mh-fallback (tests.test_l5_btc5m_maker_hybrid).
LIVE_ENV = {
    "L5_BTC5M_PRESEND_BOOK_REFRESH": "ON", "L5_BTC5M_OPEN_PAIR_OR_SKIP": "ON",
    "L5_BTC5M_OPEN_PAIR_PREVALIDATE": "ON", "L5_BTC5M_PRESEND_TOUCH_TOL_TICKS": "1,2",
    "L5_BTC5M_MH_INIT_PAIR_PREVALIDATE": "ON", "L5_BTC5M_OPEN_SIBLING_RESYNC": "ON",
    "L5_BTC5M_STALE_REFUSAL_RECOMPUTE": "ON",           # F2
    "L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK": "YES",       # F3
    "L5_BTC5M_MH_INIT_PARTIAL_RECOVERY": "ON",          # F4
    "L5_BTC5M_PREDECISION_ACCOUNT_READ": "ON",
    "L5_BTC5M_WINWIN_COMPLETION_REPRICE": "OFF", "L5_BTC5M_WINWIN_POSTPAIR_SIZING": "LADDER",
    "L5_BTC5M_WINWIN_ATOMIC_SET": "OFF",
}
NEW_SWITCHES = (CP.PRIORITY_ENV, CP.GUARD_ENV, CP.PRECHECK_ENV, MH.OPEN_REF_BID_ENV)
ARMS = {
    #: the merged tree with every new switch unset == 64a31756 behaviour (parity tests)
    "OFF": {},
    #: the release arm: completion priority + extend profit guard + pre-check + opening at best bid - 2
    "ON": {CP.PRIORITY_ENV: "ON", CP.GUARD_ENV: "ON", CP.PRECHECK_ENV: "ON", MH.OPEN_REF_BID_ENV: "ON"},
}


# ------------------------------------------------------------------ books (UP bid/ask; DOWN is the complement)
def q(bid, ask):
    return {"bid": D(str(bid)), "ask": D(str(ask)), "age_s": 0.1}


def mid_book(m, spread_ticks=2):
    m = max(D("0.03"), min(D("0.97"), D(str(m))))
    lo = (m - CENT * spread_ticks / 2).quantize(CENT)
    return q(lo, lo + CENT * spread_ticks)


def lin(points):
    def f(t):
        for (t0, m0), (t1, m1) in zip(points, points[1:]):
            if t0 <= t <= t1:
                return D(str(round(m0 + (m1 - m0) * (t - t0) / (t1 - t0), 2)))
        return D(str(points[-1][1] if t > points[-1][0] else points[0][1]))
    return f


def path_from(points, spread_ticks=2):
    f = lin(points)
    return lambda t: mid_book(f(t), spread_ticks)


# ------------------------------------------------------------------ fills
def fill_open(side, qty=None):
    """Fill this side's resting MH_OPEN (fully, or `qty`)."""
    def fn(sim):
        for oid, i in sim.venue.by_oid.items():
            row = _row_for(sim, i["client_order_id"])
            if i["side"] == side and row and row.get("mh_kind") == MH.KIND_OPEN \
                    and oid not in sim.venue.full and oid not in sim.venue.retired:
                sim.venue.fill(oid, qty)
    return fn


def _row_for(sim, coid):
    return sim.ex._ledger["orders"].get(coid)


# ------------------------------------------------------------------ driver
def run(tmp_path, mp, *, path, arm="ON", hooks=(), extra_env=None, cap_model=None, pace=None,
        drop_env=()) -> Dict[str, Any]:
    for k, v in LIVE_ENV.items():
        mp.setenv(k, v)
    for k in NEW_SWITCHES:
        mp.delenv(k, raising=False)
    for k, v in ARMS[arm].items():
        mp.setenv(k, v)
    for k, v in (extra_env or {}).items():
        mp.setenv(k, v)
    for k in drop_env:
        mp.delenv(k, raising=False)
    sim = H._msim(tmp_path, mp, path=path, fallback=True, params=MH_PARAMS)
    if pace is not None:
        pace(sim)
    tr: Dict[str, Any] = {"places": [], "cancels": [], "resv_violations": [], "cap_model": None, "steps": []}
    ex = sim.ex
    t0 = F.T0.timestamp()

    def now_t():
        return round(sim.clock() - t0, 2)

    # ---- the cancel lag: the venue reports a cancelled order NEW for CANCEL_LAG_READS more reads
    real_cancel = sim.venue.cancel

    def cancel(order_id, market_slug=None):
        sim.venue.lag[order_id] = CANCEL_LAG_READS
        i = sim.venue.by_oid.get(order_id) or {}
        tr["cancels"].append({"t": now_t(), "side": i.get("side"), "price": str(i.get("price")),
                              "qty": str(i.get("qty"))})
        return real_cancel(order_id, market_slug)
    sim.venue.cancel = cancel

    # ---- the 1425z cap model (scenario h): the reservation cap the executor computes, lowered to a fixed room
    if cap_model is not None:
        real_cap = X.Btc5mExecutor._reservation_cap

        def capped(self, market, now, exposure):
            c, why = real_cap(self, market, now, exposure)
            lim = cap_model(sim, tr)
            return (min(c, lim), why) if (c is not None and lim is not None) else (c, why)
        mp.setattr(X.Btc5mExecutor, "_reservation_cap", capped)

    # ---- every _place call, with the payoff state the executor itself holds at that moment
    real_place = X.Btc5mExecutor._place

    def place(self, market, order, now, report, defer=None):
        st = self._profit_lock_state(market)
        rec = {"t": now_t(), "side": order.get("side"), "price": str(order.get("price")), "qty": str(order.get("qty")),
               "post_only": order.get("post_only"), "reason": order.get("reason"),
               "kind": order.get("mh_kind") or order.get("kind")}
        if st.get("ok"):
            try:
                from src import l5_btc5m_profit_lock as PL
                fee = PL.order_fee(D(str(order["qty"])), D(str(order["price"])), order.get("post_only"), st["cfg"])
                c = CP.classify(st["qty"], st["cost"], st["pending"],
                                [(order["side"], D(str(order["qty"])), D(str(order["price"])), fee)])
                rec.update(cls=c["kind"], worst_before=str(c["worst_before"]), worst_after=str(c["worst_after"]),
                           locked=str(c["locked_profit"]),
                           inv={s: str(st["qty"][s]) for s in (UP, DN)},
                           pending=[(p[0], str(p[1]), str(p[2])) for p in st["pending"]])
            except Exception as exc:                                   # noqa: BLE001
                rec["cls_error"] = type(exc).__name__
        n_ref, n_pl = len(report.get("refused") or []), len(report.get("placed") or [])
        out = real_place(self, market, order, now, report, defer)
        ref = (report.get("refused") or [])[n_ref:]
        rec["refused"] = [r.get("reason") for r in ref]
        rec["placed"] = len(report.get("placed") or []) > n_pl or bool(defer is not None and not ref)
        tr["places"].append(rec)
        return out
    mp.setattr(X.Btc5mExecutor, "_place", place)

    # ---- kinds of the rows actually written (the order dict may not carry mh_kind)
    real_step = ex.step
    hooks = sorted(hooks, key=lambda h: h[0])
    done = set()

    def step(**k):
        tw = float(k.get("t_in_window_s") or 0)
        for i, (th, fn) in enumerate(hooks):
            if i not in done and tw >= th:
                done.add(i)
                fn(sim)
        rep = real_step(**k)
        _resv_check(sim, tr, tw)
        inv = ex.inventory(M0)
        tr["steps"].append({"t": tw, "inv": {s: str(inv[s]["qty"]) for s in (UP, DN)},
                            "open": sorted((r["side"], str(r["price"])) for r in ex.live_orders().values())})
        return rep
    sim.ex.step = step
    sim.session.run()
    return _summarise(sim, tr)


def _resv_check(sim, tr, tw):
    """Requirement 6: an order's hold never falls below its unfilled notional while the venue reports it open."""
    p = RESV.path()
    if not p:
        tr["resv_unset"] = True
        return
    with RESV._Locked(p) as lk:                                         # noqa: SLF001 (read only)
        doc = lk.read() if (not lk.error and lk.fh is not None) else None
    if doc is None:
        return
    holds = doc.get("holds") or {}
    v = sim.venue
    for coid, row in sim.ex._ledger["orders"].items():
        oid = row.get("venue_order_id")
        if row.get("market") != M0 or oid not in v.by_oid:
            continue
        venue_open = oid not in v.full and (oid not in v.retired or v.lag[oid] > 0)
        if not venue_open:
            continue
        need = D(str(v.by_oid[oid]["qty"])) * D(str(v.by_oid[oid]["price"]))
        h = holds.get(coid) or {}
        held = D(str(h.get("usd") or "0"))
        if held + D("0.000001") < need:
            tr["resv_violations"].append({"t": tw, "side": row.get("side"), "price": row.get("price"),
                                          "held": str(held), "need": str(need), "state": row.get("state")})


def _summarise(sim, tr):
    ex = sim.ex
    rows = sorted(ex._ledger["orders"].values(), key=lambda r: (D(str(r.get("mh_placed_t") or "0")),
                                                               r.get("created_at") or ""))
    rows = [r for r in rows if r.get("market") == M0]
    inv = ex.inventory(M0)
    qu, qd = D(str(inv[UP]["qty"])), D(str(inv[DN]["qty"]))
    cost = D(str(inv[UP]["cost"])) + D(str(inv[DN]["cost"]))
    taker_fee = sum((FEE_COEF * D(str(r.get("filled_qty") or "0")) * D(str(r["price"])) * (1 - D(str(r["price"])))
                     for r in rows if r.get("post_only") is False), D(0)).quantize(D("0.0001"))
    venue_fee = sum((D(str(r.get("venue_fees_terminal") or r.get("venue_fees") or "0")) for r in rows), D(0))
    fee = max(taker_fee, venue_fee)
    orders = [{"t": r.get("mh_placed_t"), "side": r["side"], "price": r["price"], "qty": r["qty"],
               "kind": r.get("mh_kind") or r.get("reason"), "post_only": r.get("post_only"),
               "state": r.get("state"), "filled": r.get("filled_qty"), "first_fill_t": r.get("mh_first_fill_t"),
               "cycle": r.get("mh_cycle"), "priced_on": r.get("priced_on"),
               "sent": bool(r.get("venue_order_id"))} for r in rows]
    fb = [{"t": e.get("utc"), "outcome": e.get("outcome")} for e in sim.session.events
          if e["kind"] == "L5_BTC5M_MH_FALLBACK"]
    steps = sim.steps()
    aborts = [{"t": s.get("t_in_window_s"), "side": a.get("side"), "why": a.get("why"), "price": a.get("price")}
              for s in steps for a in (s.get("presend_aborted") or ())]
    mhp = []
    for s in steps:
        p = ((s.get("maker_hybrid") or {}).get("plan") or {})
        mhp.append({"t": s.get("t_in_window_s"), "why": p.get("why"),
                    "action": (p.get("decision") or {}).get("action"),
                    "refused": [(x.get("action"), x.get("why")) for x in ((p.get("cycle") or {}).get("refused") or [])],
                    "ct": ((s.get("maker_hybrid") or {}).get("cycle_taker") or {}).get("outcome"),
                    "fb": ((s.get("maker_hybrid") or {}).get("fallback") or {}).get("outcome"),
                    "init_recovery": s.get("mh_init_recovery") or (s.get("maker_hybrid") or {}).get("init_recovery")})
    try:
        cycles = ex.mh_cycles(M0, final=True)
    except Exception:                                                   # noqa: BLE001
        cycles = []
    first_book = steps[0] if steps else {}
    return {"orders": orders, "places": tr["places"], "cancels": tr["cancels"], "fallback": fb, "aborts": aborts,
            "plans": mhp, "cycles": [{"cycle": c.get("cycle"), "status": c.get("status"),
                                      "pair_cost_all_in": c.get("pair_cost_all_in"), "filled": c.get("filled")}
                                     for c in cycles],
            "inventory": {UP: {"qty": str(qu), "cost": str(inv[UP]["cost"])},
                          DN: {"qty": str(qd), "cost": str(inv[DN]["cost"])}},
            "fees_usd": str(fee),
            "payoff": {UP: str(qu - cost - fee), DN: str(qd - cost - fee)},
            "resv_violations": tr["resv_violations"], "resv_unset": tr.get("resv_unset", False),
            "steps": tr["steps"], "first_book": {"bid": first_book.get("bid"), "ask": first_book.get("ask")},
            "cap_model": tr.get("cap_model")}


# ------------------------------------------------------------------ requirement checks (from the trace)
COMPLETION_KINDS = (MH.KIND_RUNG, MH.KIND_COMPLETE, "MH_FALLBACK", "MH_CT")
CAP_REFUSALS = ("RESERVATION_WOULD_EXCEED_CAP", "AUTHORIZATION_ALREADY_USED")


def _cap_refused(p):
    return any(c in (r or "") for r in p["refused"] for c in CAP_REFUSALS)


def _D(x):
    return D(str(x))


def _opening_imbalance_t(res):
    """First step time at which the OPENING is one-sided / partial (filled qty differs between sides)."""
    for s in res["steps"]:
        if _D(s["inv"][UP]) != _D(s["inv"][DN]):
            return s["t"]
    return None


def check(res, *, expect_open=True, book_at_open=None) -> Dict[str, Dict[str, str]]:
    v: Dict[str, Dict[str, str]] = {}
    opens = [o for o in res["orders"] if o["kind"] == MH.KIND_OPEN and o["sent"]]
    # R1 -------------------------------------------------------------
    if not opens:
        v["R1"] = {"verdict": "N/A" if not expect_open else "FAIL",
                   "why": "no opening sent (%s)" % (",".join(sorted({a["why"] for a in res["aborts"]})) or "none")}
    else:
        b = opens[0].get("priced_on") or book_at_open or res["first_book"]
        ub, ua = _D(b["bid"]), _D(b["ask"])
        want = {UP: ub - 2 * CENT, DN: (1 - ua) - 2 * CENT}
        got = {o["side"]: _D(o["price"]) for o in opens[:2]}
        ok = set(got) == {UP, DN} and all(got[s] == want[s] for s in got) and all(o["post_only"] for o in opens[:2])
        v["R1"] = {"verdict": "PASS" if ok else "FAIL",
                   "why": "opening UP %s / DOWN %s vs best bid-2 UP %s / DOWN %s (UP book %s/%s)" % (
                       got.get(UP), got.get(DN), want[UP], want[DN], ub, ua)}
    # R2 -------------------------------------------------------------
    ti = _opening_imbalance_t(res)
    if ti is None or not opens:
        v["R2"] = {"verdict": "N/A", "why": "the opening never became one-sided"}
    else:
        bal_t = next((s["t"] for s in res["steps"] if s["t"] > ti and _D(s["inv"][UP]) == _D(s["inv"][DN])), None)
        span = [s for s in res["steps"] if s["t"] >= ti and (bal_t is None or s["t"] < bal_t)]

        def light_of(inv):
            return DN if _D(inv[UP]) > _D(inv[DN]) else UP
        #: the light side (per step) has a working completion order (maker rung / remaining opening leg / taker)
        uncovered = [s["t"] for s in span if not any(sd == light_of(s["inv"]) for sd, _p in s["open"])]
        heavy_adds = [p for p in res["places"] if p["placed"] and ti <= p["t"] and (bal_t is None or p["t"] < bal_t)
                      and p.get("inv") and _D(p["inv"][UP]) != _D(p["inv"][DN]) and p["side"] != light_of(p["inv"])]
        takers = [o for o in res["orders"] if o["post_only"] is False]
        cap_refused = [p for p in res["places"] if p.get("inv") and p["side"] == light_of(p["inv"]) and _cap_refused(p)
                       and ti <= p["t"] and (bal_t is None or p["t"] < bal_t)]
        fbo = sorted({p["fb"] for p in res["plans"] if p["fb"] and p["t"] >= ti})[:5]
        bits = ["imbalance t=%s, balanced t=%s" % (ti, bal_t),
                "light side uncovered on %d/%d steps" % (len(uncovered), len(span)),
                "heavy-side EXTENDs placed before balance: %s" % [(p["t"], p["side"], p["price"], p["qty"])
                                                                 for p in heavy_adds],
                "takers: %s" % [(o["side"], o["price"], o["qty"], o["state"]) for o in takers],
                "fallback outcomes: %s" % fbo]
        if cap_refused:
            bits.append("light-side completion cap/claim refusals: %d" % len(cap_refused))
        #: completion has priority: a completion order works on every step (2 steps of cancel/replace slack), is
        #: never refused for budget, and any taker stayed inside the approved fallback terms (asserted by the
        #: fallback itself: NO_CROSS refusals above the all-in pair ceiling)
        ok = len(uncovered) <= 2 and not cap_refused
        v["R2"] = {"verdict": "PASS" if ok else "FAIL", "why": "; ".join(bits)}
    # R3 -------------------------------------------------------------
    bal = [s for s in res["steps"] if _D(s["inv"][UP]) == _D(s["inv"][DN]) > 0 and s["t"] < 285]
    if not bal:
        v["R3"] = {"verdict": "N/A", "why": "never balanced with matched inventory before the add cutoff"}
    else:
        tb = bal[0]["t"]
        inits = [p for p in res["places"] if p["t"] >= tb and p["placed"] and (p.get("cls") == "ADD")
                 and p["t"] < 285]
        why_blocked = sorted({p["why"] for p in res["plans"] if p["t"] >= tb and p["why"]})[:6]
        v["R3"] = {"verdict": "PASS" if inits else "FAIL",
                   "why": "first balanced t=%s; new acquisition orders after it: %d; plan blocks: %s" % (
                       tb, len(inits), why_blocked)}
    # R4 -------------------------------------------------------------
    done = [c for c in res["cycles"] if c["status"] == "COMPLETED"]
    #: after each completed pair a NEW cycle must be started (an initiating order placed) while time allows
    restarted = []
    for c in done:
        later = [o for o in res["orders"] if o.get("cycle") is not None and c["cycle"] is not None
                 and o["cycle"] > c["cycle"] and o["sent"]]
        restarted.append(bool(later))
    if not done:
        v["R4"] = {"verdict": "N/A", "why": "no pair completed on this path"}
    else:
        ok4 = all(restarted[:-1]) and (restarted[-1] or len(done) >= 2)
        v["R4"] = {"verdict": "PASS" if ok4 else "FAIL",
                   "why": "completed cycles (id, all-in pair cost): %s; a new cycle followed each: %s" % (
                       [(c["cycle"], c["pair_cost_all_in"]) for c in done], restarted)}
    # R5 -------------------------------------------------------------
    starved = [p for p in res["places"] if p.get("cls") == "COMPLETION" and _cap_refused(p)]
    bad = [p for p in res["places"] if p["placed"] and p.get("cls") == "ADD" and p.get("locked")
           and _D(p["locked"]) > 0 and p.get("inv") and _D(p["inv"][UP]) != _D(p["inv"][DN])
           and p["side"] == (UP if _D(p["inv"][UP]) > _D(p["inv"][DN]) else DN)
           and _D(p["worst_after"]) < _D(p["worst_before"]) and _D(p["worst_after"]) < 0]
    prot = [p for p in res["places"] if p.get("locked") and _D(p["locked"]) > 0 and p.get("inv")
            and _D(p["inv"][UP]) != _D(p["inv"][DN])]
    if not prot:
        v["R5"] = {"verdict": "N/A", "why": "never unmatched while matched profit was locked"}
    else:
        v["R5"] = {"verdict": "FAIL" if (bad or starved) else "PASS",
                   "why": "same-side extends that cut the floor below 0 with locked profit: %s; completions refused "
                          "for budget/claim: %d" % ([(p["t"], p["side"], p["price"], p["worst_before"],
                                                      p["worst_after"]) for p in bad], len(starved))}
    # R6 -------------------------------------------------------------
    blocked = []
    for p in res["places"]:
        if p.get("cls") == "COMPLETION" and _cap_refused(p):
            rest = [x for x in (p.get("pending") or []) if x[0] != p["side"]]
            blocked.append((p["t"], p["side"], p["price"], p["refused"], "resting other-side %s" % rest))
    viol = res["resv_violations"]
    ok6 = not viol and not [b for b in blocked if "[]" not in b[4]]
    v["R6"] = {"verdict": "PASS" if ok6 else "FAIL",
               "why": "early releases: %d; cap-refused completions: %d (with other orders resting: %d)%s" % (
                   len(viol), len(blocked), len([b for b in blocked if "[]" not in b[4]]),
                   "; first: %s" % (blocked[0],) if blocked else "")}
    return v


# ------------------------------------------------------------------ scenarios
def flat_wide(t):
    return q("0.49", "0.51")


def sc_a():
    """(a) quiet balanced open: both opening legs fill at t=5; then a gentle oscillation."""
    path = lambda t: flat_wide(t) if t < 30 else mid_book(D("0.50") + D(str(round(0.05 * math.sin((t - 30) / 12.0), 2))))
    return dict(path=path, hooks=[(5, fill_open(UP)), (5, fill_open(DN))])


def sc_b():
    """(b) one-sided open fill: UP opening fills at t=5, DOWN does not; UP then drifts up (DOWN cheapens)."""
    return dict(path=path_from([(0, 0.50), (5, 0.50), (60, 0.50), (120, 0.58), (300, 0.58)]),
                hooks=[(5, fill_open(UP))])


def sc_c():
    """(c) partial fill: the UP opening fills 0.25 of 0.50 at t=5; flat, then a mild move that fills completions."""
    return dict(path=path_from([(0, 0.50), (60, 0.50), (140, 0.56), (220, 0.46), (300, 0.50)]),
                hooks=[(5, fill_open(UP, D("0.25")))])


def sc_d():
    """(d) one-way: UP opening fills, then UP falls 0.47 -> 0.05 (the unfilled DOWN leg runs away)."""
    return dict(path=H.ONE_WAY, hooks=[])


def sc_e():
    """(e) reversal mid-window: UP fills, falls to 0.33 by t=100, reverses to 0.60 by t=200."""
    return dict(path=H.ONE_REVERSAL, hooks=[])


def sc_f():
    """(f) the owner's illustration: an opening near 49/51, then pairs whose complementary cost falls
    (DOWN ~0.35, ~0.25, ~0.20) while UP keeps being bought near 0.49. UP dips to trade through the UP bids, then
    rallies further each time so the DOWN bids trade through at ever lower prices."""
    pts = [(0, 0.50), (5, 0.50), (8, 0.47), (30, 0.47), (55, 0.66), (70, 0.66), (95, 0.47), (115, 0.47),
           (140, 0.76), (155, 0.76), (180, 0.47), (200, 0.47), (225, 0.81), (240, 0.81), (300, 0.81)]
    return dict(path=path_from(pts))


def sc_g():
    """(g) late completion: UP fills at t=5; flat until t=270, then UP rallies so DOWN completes near close."""
    return dict(path=H.LATE_REVERSAL, hooks=[])


ROOM_1425Z = D("0.0485")       # 1.6185 campaign gross room - 1.57 committed (completion_priority REPORT §1)


def sc_h():
    """(h) the 1425z reproduction: after the first completed pair, the moment the inventory is unmatched the
    reservation cap is fixed at (filled cost then + $0.0485): the live 1.6185 room (2.00 - 1420z GROSS_LOSSES
    0.3815) against 1.57 committed. Every completion rung's notional exceeds the room, as live
    (RESERVATION_WOULD_EXCEED_CAP, then AUTHORIZATION_ALREADY_USED on the same price)."""
    st = {"cap": None}

    def cap_model(sim, tr):
        if st["cap"] is None:
            done = [c for c in sim.ex.mh_cycles(M0) if c.get("status") == "COMPLETED"]
            inv = sim.ex.inventory(M0)
            if done and inv[UP]["qty"] != inv[DN]["qty"]:
                st["cap"] = (D(str(inv[UP]["cost"])) + D(str(inv[DN]["cost"])) + ROOM_1425Z)
                tr["cap_model"] = {"fixed_cap_usd": str(st["cap"]), "at_inventory": {
                    s: str(inv[s]["qty"]) for s in (UP, DN)}}
        return st["cap"]
    pts = [(0, 0.50), (5, 0.50), (8, 0.47), (25, 0.47), (45, 0.56), (60, 0.56), (80, 0.45), (100, 0.45),
           (130, 0.40), (300, 0.62)]
    return dict(path=path_from(pts), cap_model=cap_model)


SCENARIOS: Dict[str, Callable[[], Dict[str, Any]]] = {
    "a_quiet_balanced": sc_a, "b_one_sided_open": sc_b, "c_partial_open": sc_c, "d_one_way": sc_d,
    "e_reversal": sc_e, "f_falling_complement": sc_f, "g_late_completion": sc_g, "h_1425z_cap": sc_h,
}
