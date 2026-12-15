"""Scripted WALK-THROUGH of the Win-Win inventory planner on two price paths in one 5-minute window (OFFLINE;
MODELED / SIMULATED; not live, not venue evidence, no fill or P&L here is real).

Driven through the production runner + controller + executor + maker-hybrid step on the e2e acceptance harness
(tests/l5_btc5m_e2e_acceptance_harness.py) -- every order, refusal and number below is what that code did on the
scripted book, not hand arithmetic. Prices are UP/DOWN in cents; the UP book is one tick wide (30/70 = UP
0.30/0.31, DOWN 0.69/0.70).

  A) 30/70 -> 20/80 -> 10/90 -> reversal to 40/60 -> 70/30      (settles UP)
  B) 30/70 -> 20/80 -> 10/90, no reversal                        (settles DOWN: the 10 side loses)

FILL ASSUMPTION (stated, MODELED): both opening legs fill in full at their prices on the first step after they
rest; every other resting maker bid fills in full, at its own price, on the first 5 s step at which the scripted
book has reached or traded through it (the harness venue's rule: that side's ask <= our price, or its bid < our
price), and never otherwise. Maker fee 0; a crossing order would pay 0.11 x q x p x (1 - p) (none is sent here).
The price jumps between stages are instantaneous, so a bid resting between two stage prices always fills: this
is the most adverse fill pattern for a falling-side add (it is filled exactly when the side keeps falling).

Limits: the harness's live package, unchanged (window loss 0.50, unmatched 0.40, per side 1.20, exposure 2.00,
pair ceiling 0.96, completion ceiling 0.98, opening band 0.40-0.60, existing taker terms, 2 live orders).

Regenerate (through pytest, so the suite's isolation fixtures apply):
  L5_WWI_WALK_WRITE=1 python -m pytest -q tests/test_l5_btc5m_ww_inventory_walkthrough.py
"""
from __future__ import annotations

import json
from decimal import Decimal as D

from src import l5_btc5m_completion_priority as CP
from src import l5_btc5m_cycle_profit_guard as CG
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_ww_inventory as WWI
from tests import l5_btc5m_e2e_acceptance_harness as E

UP, DN = "UP", "DOWN"
#: as live (C103): opening state machine ON, cycle guard LATE 150; the planner at its default params
LIVE = {MH.OPEN_STATES_ENV: "ON", CG.GUARD_ENV: "ON", CG.MODE_ENV: "LATE", CG.LATE_ENV: "150"}
PLANNER = {WWI.ENV: "ON", WWI.PARAMS_ENV: "{}"}
#: ILLUSTRATIVE ONLY (not proposed, not approved): the existing band override widened so that a 30/70 opening is
#: admitted and the accumulation behaviour is visible. Every other limit unchanged.
ILLUSTRATIVE_BAND = {MH.OPEN_BAND_LO_ENV: "0.20", MH.OPEN_BAND_HI_ENV: "0.80"}

#: (label, first second, UP bid)
PATHS = {
    "A": [("30/70", 20, "0.30"), ("20/80", 40, "0.20"), ("10/90", 60, "0.10"), ("40/60 (reversal)", 85, "0.40"),
          ("70/30", 115, "0.70")],
    "B": [("30/70", 20, "0.30"), ("20/80", 40, "0.20"), ("10/90 (no reversal, to the close)", 60, "0.10")],
}
SETTLES = {"A": UP, "B": DN}


def _path(stages):
    def path(t):
        if t < stages[0][1]:
            return E.q("0.01", "0.99")
        bid = [b for _l, t0, b in stages if t >= t0][-1]
        return E.q(bid, str(D(bid) + D("0.01")))
    return path


def run(tmp_path, mp, name, env):
    """One window on path `name`; returns the harness result plus per-step executor state and planner traces."""
    keep = {}

    def pace(sim):
        keep["sim"] = sim
        real = sim.ex.step

        def step(**k):
            rep = real(**k)
            st = sim.ex._profit_lock_state(E.M0)
            if st.get("ok"):
                keep.setdefault("states", []).append({
                    "t": float(k.get("t_in_window_s") or 0), "qty": dict(st["qty"]), "cost": dict(st["cost"]),
                    "pending": list(st["pending"])})
            return rep
        sim.ex.step = step
    res = E.run(tmp_path, mp, arm="ON", extra_env=env, pace=pace, path=_path(PATHS[name]),
                hooks=[(PATHS[name][0][1] + 0.4, E.fill_open(UP)), (PATHS[name][0][1] + 0.4, E.fill_open(DN))])
    res["states"] = keep.get("states", [])
    res["step_lines"] = keep["sim"].steps()
    return res


def _plan(s):
    return ((s.get("maker_hybrid") or {}).get("plan") or {})


def _n(x, q="0.0001"):
    return format(D(str(x)).quantize(D(q)), "f")


def rows(res, name):
    """One row per stage of the path (state at the END of the stage, i.e. on its last step)."""
    stages = PATHS[name]
    out = []
    for i, (label, t0, _bid) in enumerate(stages):
        t1 = stages[i + 1][1] if i + 1 < len(stages) else 301
        placed = [o for o in res["orders"] if o["sent"] and o["t"] is not None and t0 <= D(str(o["t"])) < t1]
        fills = [o for o in res["orders"] if o["first_fill_t"] is not None and t0 <= D(str(o["first_fill_t"])) < t1]
        st = [s for s in res["states"] if t0 <= s["t"] < t1]
        why = []
        for s in res["step_lines"]:
            ts = s.get("t_in_window_s")
            if ts is None or not t0 <= float(ts) < t1:
                continue
            p = _plan(s)
            if p.get("why") and not p.get("want"):
                why.append(str(p["why"]))
            if (p.get("opening") or {}).get("why"):
                why.append("OPENING:%s" % p["opening"]["why"])
            ww = (p.get("cycle") or {}).get("ww_inventory") or {}
            if ww.get("why"):
                why.append("PLANNER:%s" % ww["why"])
            for c in ww.get("candidates") or ():
                if c.get("action") != "FALLING_SIDE_ADD":
                    continue
                if not c.get("admitted"):
                    why.append("%s add refused: %s" % (c["side"], c.get("why")))
                elif c.get("why_size"):
                    why.append("%s add downsized: %s" % (c["side"], c["why_size"]))
                elif D(c["qty"]) < D("0.25"):
                    why.append("%s add sized by FLOOR room %s" % (c["side"], _n(c["room_usd"])))
            for a, w in ((x.get("action"), x.get("why")) for x in (p.get("cycle") or {}).get("refused") or ()):
                if str(w).startswith("CYCLE_PROFIT_GUARD"):
                    why.append("%s: %s" % (a, w))
        row = {"stage": label, "t": "%d-%d s" % (t0, min(t1, 300)),
               "orders": ["%s %s x %s %s (%s)" % (o["side"], _n(o["price"], "0.01"), _n(o["qty"], "0.01"),
                                                  "maker" if o["post_only"] else "taker", o["kind"])
                          for o in placed],
               "fills": ["%s %s x %s" % (o["side"], _n(o["price"], "0.01"), _n(o["filled"], "0.01"))
                         for o in fills],
               "limits": sorted(set(why))}
        if st:
            s = st[-1]
            q, c = s["qty"], s["cost"]
            m = min(q[UP], q[DN])
            heavy = UP if q[UP] > q[DN] else DN
            resid = abs(q[UP] - q[DN])
            tot = c[UP] + c[DN]
            w = CP.worst_vector(q, c, s["pending"])
            row.update(inv="%s / %s" % (_n(q[UP], "0.01"), _n(q[DN], "0.01")),
                       avg="%s / %s" % tuple("-" if q[x] == 0 else _n(c[x] / q[x]) for x in (UP, DN)),
                       matched="%s / %s" % (_n(m, "0.01"), _n(CP.locked_matched_profit(q, c))),
                       residual=("0.00 / 0.0000" if resid == 0 else "%s %s / %s" % (
                           _n(resid, "0.01"), heavy, _n(resid * c[heavy] / q[heavy]))),
                       payoff="%s / %s" % (_n(q[UP] - tot), _n(q[DN] - tot)),
                       worst=_n(min(w.values())))
        else:
            row.update(inv="0.00 / 0.00", avg="- / -", matched="0.00 / 0.0000", residual="0.00 / 0.0000",
                       payoff="0.0000 / 0.0000", worst="0.0000")
        out.append(row)
    return out


HEAD = ("| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / "
        "DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure "
        "(its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | refused / downsized "
        "(binding rule) |")


def table(res, name):
    lines = [HEAD, "|" + "---|" * 10]
    for r in rows(res, name):
        lines.append("| %s (%s) | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["stage"], r["t"], "<br>".join(r["orders"]) or "none", "<br>".join(r["fills"]) or "none", r["inv"],
            r["avg"], r["matched"], r["residual"], r["payoff"], r["worst"], "<br>".join(r["limits"]) or "none"))
    out = SETTLES[name]
    lines.append("")
    lines.append("Settles %s (MODELED): **%s**. Orders sent: %d, all post-only: %s." % (
        out, _n(res["payoff"][out]), len([o for o in res["orders"] if o["sent"]]),
        all(o["post_only"] is True for o in res["orders"] if o["sent"])))
    return "\n".join(lines)


VARIANTS = (
    ("EXECUTABLE (approved limits unchanged, opening band 0.40-0.60)", dict(LIVE, **PLANNER)),
    ("ILLUSTRATIVE VARIANT (opening band widened to 0.20-0.80 for the illustration ONLY; not proposed, not "
     "approved; every other limit unchanged)", dict(LIVE, **PLANNER, **ILLUSTRATIVE_BAND)),
)


def render(run_fn):
    """`run_fn(key, path name, env)` -> result. The whole document (deterministic)."""
    out = ["# Win-Win inventory planner: scripted walk-through (MODELED, not live)", "",
           "Generated by `analysis/l5/btc5m/winwin_inventory/walkthrough.py` through the real controller code on "
           "the e2e harness; pinned by `tests/test_l5_btc5m_ww_inventory_walkthrough.py`. Prices UP/DOWN in "
           "cents, one-tick UP book. Planner at its default params (`L5_BTC5M_WW_INVENTORY_PARAMS={}`), live "
           "C103 switches otherwise.", "",
           "**Fill assumption (MODELED):** both opening legs fill in full on the first step after they rest; any "
           "other resting maker bid fills in full at its own price on the first 5 s step at which the scripted "
           "book has reached or traded through it, never otherwise. Maker fee 0. No taker order is sent on "
           "these paths. All dollar figures are per window at the live quantities.", ""]
    for vi, (vname, env) in enumerate(VARIANTS):
        out += ["## %s" % vname, ""]
        for name in ("A", "B"):
            res = run_fn("v%d%s" % (vi, name), name, env)
            out += ["### Path %s: %s" % (name, " -> ".join(s[0] for s in PATHS[name])), "", table(res, name), ""]
    return "\n".join(out) + "\n"
