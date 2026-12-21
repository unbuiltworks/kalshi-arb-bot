"""OFFLINE, MODELED. Per-ORDER attribution of combined-mode pre-pair adds (issue #251 7919481865).

One row per resting add order (not per step): proposal time and seconds remaining, the recovery plan's
refusal reason at the proposal (LIGHT_ABOVE_CAP, LOSS_ABOVE_MAX, PAIR_ABOVE_CEILING_ALL_IN ... each kept
distinct), whether it was placed before or after the crossing, and the modeled fill. Inventory is split into
opening / adds before the crossing / the crossing itself / anything after it.

Run: L5_ADD_ORDERS_OUT=<json> python -m pytest tests/research_combined_add_orders.py -q -p no:cacheprovider
Simulated venue, through-only fill model on top-of-book rows: NOT fill evidence, NOT realized profit.
No source file is changed.
"""
import json
import os
from decimal import Decimal as D

import pytest

from tests import research_combined_add_classes as R
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

IP, A, UP, DOWN = R.IP, R.A, "UP", "DOWN"
WINDOW_S = D(300)
#: a crossing at or before the recovery deadline (120 s) is "timely"; after it "late"; none is "none"
OUT = []


def through_t(rows, side, px, t0, t1):
    """First row time in (t0, t1] at which the order's own-side ask is strictly below its price."""
    for t, bid, ask in rows:
        if t0 < t <= t1:
            own_ask = D(ask) if side == UP else D(1) - D(bid)
            if own_ask < px:
                return t
    return None


def orders(sim, rows):
    v = sim.venue
    steps = {s["t_in_window_s"]: (s.get("winwin_set") or {}) for s in IP.steps(sim)}
    sends = [e for e in sim.ev if e[0] == "SEND"]
    cancels = [e for e in sim.ev if e[0] == "CANCEL"]
    cross_t = next((e[1] for e in sends if e[5] is False), None)
    out = []
    for (oid, i), e in zip(v.by_oid.items(), sends):
        assert e[2] == i["side"] and D(e[3]) == D(str(i["price"])) and D(e[4]) == D(str(i["qty"])), (e, i)
        t, cum, px = e[1], D(str(v.cum[oid])), D(str(i["price"]))
        role = "crossing" if i.get("post_only") is not True else None
        ws = steps.get(t) or {}
        ca, pp = ws.get("combined_adds") or {}, ws.get("prepair") or {}
        end = next((c[1] for c in cancels if c[1] >= t and c[2] == i["side"] and D(c[3]) == px), float(WINDOW_S))
        out.append({"role": role, "side": i["side"], "px": str(px), "qty": str(i["qty"]),
                    "t": t, "s_left": float(WINDOW_S) - t, "filled": str(cum),
                    "class": ca.get("class"), "reason": ca.get("plan_why"),
                    "proposal": pp.get("reason") if pp.get("admitted") else None,
                    "phase": None if cross_t is None else ("pre_cross" if t < cross_t else
                                                           "cross" if t == cross_t else "post_cross"),
                    "rest_until": end, "through_t": through_t(rows, i["side"], px, t, end)})
    # the opening is the first maker order that filled; maker orders on that side sent later are adds
    first = next((o for o in out if o["role"] != "crossing" and D(o["filled"]) > 0), None)
    for o in out:
        if o["role"] == "crossing":
            continue
        if first is None or o["t"] <= first["t"]:
            o["role"] = "opening"
        else:
            o["role"] = "add" if o["side"] == first["side"] else "light_maker"
    # simulator ids depend on the send order of same-instant orders, so they are not reported
    return sorted(out, key=lambda o: (o["t"], o["side"], o["px"])), cross_t


def split(os_):
    b = {}
    for o in os_:
        q = D(o["filled"])
        if q <= 0:
            continue
        key = o["role"] if o["role"] != "add" else "add:%s:%s" % (o["reason"], o["phase"] or "no_cross")
        d = b.setdefault(key, {UP: [D(0), D(0)], DOWN: [D(0), D(0)]})
        d[o["side"]][0] += q
        d[o["side"]][1] += q * D(o["px"])
    return {k: {s: [str(x) for x in v[s]] for s in v} for k, v in b.items()}


@pytest.mark.parametrize("opening", sorted(R.OPENINGS))
@pytest.mark.parametrize("path", sorted(R.PATHS))
def test_orders(tmp_path, monkeypatch, path, opening, capsys):
    rows = R.PATHS[path]
    base, _ = R.run(tmp_path, monkeypatch, rows, R.OPENINGS[opening], "recovery")
    rb = R.summarise(base, [])
    sim, seen = R.run(tmp_path, monkeypatch, rows, R.OPENINGS[opening], "all")
    IP.invariants(sim, takers=1)
    r = R.summarise(sim, seen)
    os_, cross_t = orders(sim, rows)
    for o in os_:  # the modeled fill must agree with the through-only rule it is attributed to
        if o["role"] == "add":
            assert (D(o["filled"]) > 0) == (o["through_t"] is not None), o
    timing = "none" if cross_t is None else "timely" if cross_t <= 120 else "late"
    OUT.append({"path": path, "opening": opening, "cross_t": cross_t, "cross_timing": timing,
                "orders": os_, "inventory_by_source": split(os_),
                "final_inv": r["inv"], "recovery_inv": rb["inv"], "fees": r["fees"],
                "d_up": str(D(r["pay_up"]) - D(rb["pay_up"])), "d_down": str(D(r["pay_down"]) - D(rb["pay_down"])),
                "d_outlay": str(D(r["outlay"]) - D(rb["outlay"]))})
    capsys.readouterr()


def test_zz_write():
    dst = os.environ.get("L5_ADD_ORDERS_OUT")
    if dst:
        json.dump(OUT, open(dst, "w"), indent=1)
