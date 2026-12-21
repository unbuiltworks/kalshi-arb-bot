"""OFFLINE, MODELED. Which pre-pair adds does the combined mode admit, by the recovery's state at proposal
time, which of them fill, and what do they do to fees and both settlement payoffs against recovery alone.

Run: python -m pytest tests/research_combined_add_classes.py -q -s -p no:cacheprovider
(optional L5_BENCH_ROWS=<recorded top-of-book rows> adds the three recorded windows).

Simulated venue, through-only fill model on top-of-book rows: not fill evidence, not realized profit.
Fees: crossing fills at the documented formula ceil_cent(0.11 * q * p * (1 - p)); maker fills 0; no rebate
or reward is credited. No source file is changed: the arm filter wraps the gate in this process only.
"""
import json
import os
from decimal import Decimal as D, ROUND_CEILING

import pytest

from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_benchmark_windows as B
from tests import test_l5_btc5m_integrated_accumulation as A
from tests import test_l5_btc5m_integrated_prod as IP
from tests import test_l5_btc5m_prepair_accum as PP
from tests.test_l5_btc5m_first_fill_trace import F_WAKE
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"
COEF = D("0.11")
#: a readable plan refused on price / loss economics (a VALID over-cap quote) vs anything else
PRICE_BLOCKS = ("LIGHT_ABOVE_CAP", "PAIR_ABOVE_CAP", "LOSS_ABOVE_MAX", "ORDER_LOSS_ABOVE_MAX",
                "PAIR_ABOVE_CEILING_ALL_IN", "WINDOW_LOSS_ABOVE_MAX")
PATHS = {"reversal": PP.ROWS + [(65., ".55", ".56"), (95., ".70", ".71")],
         "partial_reversal": PP.ROWS + [(65., ".40", ".41"), (95., ".45", ".46")],
         "late_reversal": PP.ROWS + [(65., ".08", ".09"), (150., ".55", ".56")],
         "no_reversal": PP.ROWS + [(65., ".08", ".09"), (95., ".02", ".03")]}
SRC = os.environ.get("L5_BENCH_ROWS")
if SRC:
    for w, r in json.load(open(SRC)).items():
        PATHS["recorded_" + w] = [(0.0, r[0][0][1], r[0][0][2])] + [tuple(x) for x in r[0] if x[0] > 0]
OPENINGS = {"default": dict(PP.ENV), "atbid": dict(PP.ENV, **F_WAKE, **B.ARMS["atbid"])}
ARMS = ("recovery", "all", "wait_ok", "wait_blocked", "due_price_cap", "due_other")
OUT = []


def klass(fb):
    ev, plan = (fb or {}).get("eval") or {}, (fb or {}).get("plan") or {}
    if not ev or "trigger" not in ev:
        return "unclassified"
    if not ev["trigger"]:
        return "wait_ok" if ev.get("cost_ok") else "wait_blocked"
    return "due_price_cap" if plan.get("why") in PRICE_BLOCKS else "due_other"


def run(tmp_path, mp, rows, base, arm):
    env = dict(base, L5_BTC5M_WW_OPEN_TAKER_RECOVERY="ON")
    if arm == "recovery":
        env["L5_BTC5M_WW_PREPAIR_ACCUM"] = "OFF"
    else:
        env[X.WW_COMBINED_ENV] = "ON"
    real = X.Btc5mExecutor._ww_combined_adds_ok
    seen = []

    def gate(self, market, tr):
        ok = real(self, market, tr)
        fb = (getattr(self, "_ww_comb_fb", None) or (None, None))[1] or {}
        k = klass(fb)
        why = ((fb.get("plan") or {}).get("why"))
        if ok and arm not in ("all", k):
            ok = False
            tr["combined_adds"] = {"ok": False, "why": "ARM_FILTER"}
        tr["combined_adds"]["class"] = k
        tr["combined_adds"]["plan_why"] = why
        seen.append((k, why, ok))
        return ok
    mp.setattr(X.Btc5mExecutor, "_ww_combined_adds_ok", gate)

    def setup(sim):
        A.recorder(sim)
        v, read = sim.venue, sim.venue.order

        def order(oid):
            row, i = read(oid), v.by_oid[oid]
            fee = D(0)
            if i.get("post_only") is not True:
                q, p = D(str(v.cum[oid])), D(str(i["price"]))
                fee = (COEF * q * p * (1 - p)).quantize(D("0.01"), rounding=ROUND_CEILING)
            row["commissionNotionalTotalCollected"] = {"value": str(fee)}
            return row
        v.order = order
    sim = IP.prod_run(tmp_path, mp, rows, env, setup=setup)
    mp.setattr(X.Btc5mExecutor, "_ww_combined_adds_ok", real)
    return sim, seen


def summarise(sim, seen):
    v = sim.venue
    steps = {s["t_in_window_s"]: (s.get("winwin_set") or {}) for s in IP.steps(sim)}
    adds = []
    heavy = None
    for oid, i in v.by_oid.items():
        ev = next((e for e in sim.ev if e[0] == "SEND" and e[2] == i["side"] and e[3] == str(i["price"]).rstrip("0")
                   or e[0] == "SEND" and e[2] == i["side"] and D(e[3]) == D(str(i["price"])) and D(e[4]) == D(str(i["qty"]))), None)
        if heavy is None and D(str(v.cum[oid])) > 0 and i.get("post_only") is True:
            heavy = i["side"]
    first_tk = next((e[1] for e in sim.ev if e[0] == "SEND" and e[5] is False), None)
    for t, ws in sorted(steps.items()):
        pp, ca = ws.get("prepair") or {}, ws.get("combined_adds") or {}
        if pp.get("admitted"):
            adds.append({"t": t, "class": ca.get("class"), "plan_why": ca.get("plan_why")})
    inv = sim.inv
    fees = sim.ex.fees_paid(IP.F.M0)
    pay = A.payoffs(inv, fees)
    tk = [(s["side"], str(s["price"]), str(s["qty"])) for s in IP.W.takers(sim)]
    return {"adds_admitted": adds, "classes_seen": sorted({(k, w) for k, w, _ in seen}),
            "inv": {s: [str(inv[s]["qty"]), str(inv[s]["cost"])] for s in (UP, DOWN)},
            "fees": str(sum(fees.values(), D(0))), "taker": tk,
            "pay_up": str(pay[UP]), "pay_down": str(pay[DOWN]),
            "outlay": str(D(str(inv[UP]["cost"])) + D(str(inv[DOWN]["cost"])) + sum(fees.values(), D(0)))}


@pytest.mark.parametrize("opening", sorted(OPENINGS))
@pytest.mark.parametrize("path", sorted(PATHS))
def test_compare(tmp_path, monkeypatch, path, opening):
    base = None
    for arm in ARMS:
        sim, seen = run(tmp_path, monkeypatch, PATHS[path], OPENINGS[opening], arm)
        IP.invariants(sim, takers=1)
        r = summarise(sim, seen)
        if arm == "recovery":
            base = r
        fills = [(e[1], e[2], e[3], e[4]) for e in A.fill_events(sim)] if hasattr(A, "fill_events") else None
        r.update(path=path, opening=opening, arm=arm,
                 d_fees=str(D(r["fees"]) - D(base["fees"])), d_outlay=str(D(r["outlay"]) - D(base["outlay"])),
                 d_up=str(D(r["pay_up"]) - D(base["pay_up"])), d_down=str(D(r["pay_down"]) - D(base["pay_down"])))
        OUT.append(r)
        print(path, opening, arm, "adds", [(a["t"], a["class"], a["plan_why"]) for a in r["adds_admitted"]],
              "inv", r["inv"], "tk", r["taker"], "fees", r["fees"], "pay", r["pay_up"], r["pay_down"],
              "d", r["d_outlay"], r["d_up"], r["d_down"], "seen", r["classes_seen"])


def test_zz_write():
    dst = os.environ.get("L5_COMBINED_OUT")
    if dst:
        json.dump(OUT, open(dst, "w"), indent=1)
