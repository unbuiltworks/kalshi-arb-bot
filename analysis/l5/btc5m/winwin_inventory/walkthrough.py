"""Scripted WALK-THROUGH of the Win-Win inventory planner (and, side by side, the existing C103 controller) on four price paths in one 5-minute window (OFFLINE;
MODELED / SIMULATED; not live, not venue evidence, no fill or P&L here is real).

Driven through the production runner + controller + executor + maker-hybrid step on the e2e acceptance harness
(tests/l5_btc5m_e2e_acceptance_harness.py) -- every order, refusal and number below is what that code did on the
scripted book, not hand arithmetic. Prices are UP/DOWN in cents; the UP book is one tick wide (30/70 = UP
0.30/0.31, DOWN 0.69/0.70).

  A) 30/70 -> 20/80 -> 10/90 -> reversal to 40/60 -> 70/30      (settles UP)
  B) 30/70 -> 20/80 -> 10/90, no reversal                        (settles DOWN: the 10 side loses)
  C1) 49/51 -> 30/70 -> 20/80 -> 10/90 -> 40/60 -> 70/30         (settles UP; opens inside the approved band)
  C2) 49/51 -> 30/70 -> 20/80 -> 10/90, no reversal              (settles DOWN)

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
    #: FULLY EXECUTABLE: starts at 49/51, inside the approved 0.40-0.60 opening band (no override of any kind)
    "C1": [("49/51", 20, "0.49"), ("30/70", 40, "0.30"), ("20/80", 60, "0.20"), ("10/90", 80, "0.10"),
           ("40/60 (reversal)", 100, "0.40"), ("70/30", 125, "0.70")],
    "C2": [("49/51", 20, "0.49"), ("30/70", 40, "0.30"), ("20/80", 60, "0.20"),
           ("10/90 (no reversal, to the close)", 80, "0.10")],
    #: FULLY EXECUTABLE, repeated reversals inside the first 150 s (the planner's add cutoff), then 49/51 -> 70/30
    "D": [("49/51", 20, "0.49"), ("37/63", 30, "0.37"), ("30/70", 40, "0.30"), ("49/51 (reversal 1)", 50, "0.49"),
          ("61/39", 60, "0.61"), ("68/32", 70, "0.68"), ("49/51 (reversal 2)", 80, "0.49"), ("37/63", 90, "0.37"),
          ("30/70", 100, "0.30"), ("49/51 (reversal 3)", 110, "0.49"), ("61/39", 120, "0.61"),
          ("68/32", 130, "0.68"), ("49/51", 140, "0.49"), ("70/30 to the close", 200, "0.70")],
}
SETTLES = {"A": UP, "B": DN, "C1": UP, "C2": DN, "D": UP}
#: planner settings for the MILESTONE section (existing C103 limits unchanged in all three; a planner setting is not a
#: limit: it only says how much of the window's result the planner may put at risk, inside those limits)
MILESTONE_SETTINGS = (
    ("default (floor 0: never give back the matched lock)", {}),
    ("W4 replay setting: risk_budget_usd 0.15, clip_frac 0.34, hold_ticks 3 (NOT proposed)",
     {"risk_budget_usd": "0.15", "clip_frac": "0.34", "hold_ticks": 3}),
    ("largest setting the parameter bounds allow: risk_budget_usd 0.40 (= the unmatched limit), clip_frac 1, "
     "clip_max_qty 0.50, max_adds 20 (NOT proposed)",
     {"risk_budget_usd": "0.40", "clip_frac": "1", "clip_max_qty": "0.50", "max_adds": 20}),
)
#: the existing controller as live at c2c8bb95 (campaign C103): opening state machine + CYCLE ladder + cycle
#: profit guard LATE 150; the planner switch unset
CONTROLLERS = (("NEW controller (planner ON, default params)", PLANNER),
               ("EXISTING C103 controller (planner switch unset)", {}))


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


def _constraint(c, ww):
    """(key, text): the exact rule, its value and the computed quantity for one falling-side candidate (the LAST
    step of the stage wins per side and rule)."""
    side, why = c["side"], c.get("why")
    if c.get("admitted"):
        q, room, px = D(c["qty"]), D(c["room_usd"]), D(c["price"])
        if c.get("why_size"):
            return (side, "Z"), "%s add %s x %s DOWNSIZED from %s by %s%s" % (
                side, c["price"], c["qty"], c.get("qty_from_room"), c["why_size"],
                {"LIMIT:PER_SIDE": " (existing per-side limit 1.20 USD)",
                 "LIMIT:EXPOSURE": " (existing exposure limit 2.00 USD)"}.get(c["why_size"], ""))
        if D(str(c.get("qty_from_room"))) == q and q * px > D(str(c.get("clip_frac"))) * room - px / 100:
            return (side, "S"), ("%s add sized by FLOOR: floor %s, room above it %s / price %s x clip_frac %s = "
                                 "%s shares" % (
                                     side, ww.get("floor"), _n(room), _n(px, "0.01"), c.get("clip_frac"),
                                     c["qty"]))
        return (side, "S"), "%s add at clip_max_qty %s (floor %s, room %s)" % (side, c["qty"], ww.get("floor"),
                                                                               _n(room))
    if why == "NOT_FALLEN":
        return (side, why), ("%s add refused NOT_FALLEN: add price %s (= min(bid - 2, side cost key %s - 3 ticks, "
                             "pair cap %s)) is %d ticks under the bid %s > max_depth_ticks %s" % (
                                 side, c.get("price"), c.get("ladder_key"), c.get("price_pair_ceiling"),
                                 int((D(c["best_bid"]) - D(c["price"])) * 100), c.get("best_bid"),
                                 WWI.DEFAULTS["max_depth_ticks"]))
    if why == "FLOOR":
        return (side, why), ("%s add refused FLOOR: floor %s, room above it %s / price %s = %s shares < venue "
                             "minimum 0.01" % (side, ww.get("floor"), _n(c["room_usd"]), c.get("price"),
                                               c.get("qty_from_room")))
    if why == "CUTOFF_OR_REMAINING_TIME":
        return (side, why), "%s add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left" % side
    if why == "MAX_ADDS":
        return (side, why), "%s add refused MAX_ADDS: %s filled adds >= max_adds %s" % (
            side, ww.get("n_adds"), ww.get("max_adds"))
    if why == "EXTEND_PROFIT_GUARD":
        g = c.get("extend_guard") or {}
        return (side, why), ("%s add refused by the existing EXTEND_PROFIT_GUARD (%s): even %s shares at %s would "
                             "take the worst case below the retained lock" % (side, g.get("reason"), "0.01",
                                                                             c.get("price")))
    return (side, str(why)), "%s add refused: %s" % (side, why)


LABEL = {"MH_OPEN": "CORE", "MH_WW_ADD": "FALLING-SIDE ADD", "MH_RUNG": "REVERSAL PURCHASE (completion)",
         "MH_INIT": "C103 FIXED PAIR LEG", "MH_LADDER_DOWN": "C103 LADDER-DOWN"}


def rows(res, name):
    """One row per stage of the path (state at the END of the stage, i.e. on its last step)."""
    stages = PATHS[name]
    out, reached = [], False
    for i, (label, t0, _bid) in enumerate(stages):
        t1 = stages[i + 1][1] if i + 1 < len(stages) else 301
        placed = [o for o in res["orders"] if o["sent"] and o["t"] is not None and t0 <= D(str(o["t"])) < t1]
        fills = [o for o in res["orders"] if o["first_fill_t"] is not None and t0 <= D(str(o["first_fill_t"])) < t1]
        st = [s for s in res["states"] if t0 <= s["t"] < t1]
        why, detail = [], {}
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
                k, msg = _constraint(c, ww)
                if msg:
                    detail[k] = msg
            for a, w in ((x.get("action"), x.get("why")) for x in (p.get("cycle") or {}).get("refused") or ()):
                if str(w).startswith("CYCLE_PROFIT_GUARD") or not ww:
                    why.append("%s: %s" % (a, w))
        row = {"stage": label, "t": "%d-%d s" % (t0, min(t1, 300)),
               "orders": ["%s: %s %s x %s %s (%s)" % (
                   LABEL.get(o["kind"], o["kind"]), o["side"], _n(o["price"], "0.01"), _n(o["qty"], "0.01"),
                   "maker" if o["post_only"] else "taker", o["kind"]) for o in placed],
               "fills": ["%s: %s %s x %s" % (LABEL.get(o["kind"], o["kind"]), o["side"], _n(o["price"], "0.01"),
                                             _n(o["filled"], "0.01")) for o in fills],
               "limits": sorted(set(why)) + [detail[k] for k in sorted(detail)]}
        core = sum((D(str(o["filled"] or 0)) for o in res["orders"] if o["kind"] == MH.KIND_OPEN
                    and o["first_fill_t"] is not None and D(str(o["first_fill_t"])) < t1), D(0))
        inc = sum((D(str(o["filled"] or 0)) for o in res["orders"] if o["kind"] != MH.KIND_OPEN
                   and o["first_fill_t"] is not None and D(str(o["first_fill_t"])) < t1), D(0))
        row["milestone"] = "-" if core == 0 else "%s / %s = %sx%s" % (
            _n(inc, "0.01"), _n(core, "0.01"), _n(inc / core, "0.01"),
            "" if inc < core else (" **MILESTONE REACHED**" if not reached else " **BEYOND MILESTONE**"))
        reached = reached or (core > 0 and inc >= core)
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
        "(its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | "
        "incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |")


def table(res, name):
    lines = [HEAD, "|" + "---|" * 11]
    for r in rows(res, name):
        lines.append("| %s (%s) | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["stage"], r["t"], "<br>".join(r["orders"]) or "none", "<br>".join(r["fills"]) or "none", r["inv"],
            r["avg"], r["matched"], r["residual"], r["payoff"], r["worst"], r["milestone"],
            "<br>".join(r["limits"]) or "none"))
    out = SETTLES[name]
    lines.append("")
    sent = [o for o in res["orders"] if o["sent"]]
    lines.append("Settles %s (MODELED): **%s**. Orders sent: %d, post-only: %d, taker: %d, taker fees %s." % (
        out, _n(res["payoff"][out]), len(sent), len([o for o in sent if o["post_only"] is True]),
        len([o for o in sent if o["post_only"] is not True]), _n(res["fees_usd"])))
    return "\n".join(lines)


VARIANTS = (
    ("EXECUTABLE (approved limits unchanged, opening band 0.40-0.60, no override)", {}, ("C1", "C2", "A", "B")),
    ("ILLUSTRATIVE VARIANT (opening band widened to 0.20-0.80 for the illustration ONLY; not proposed, not "
     "approved; every other limit unchanged)", ILLUSTRATIVE_BAND, ("A", "B")),
)


def summary(res, name):
    """End-of-window comparison cells for one run."""
    sent = [o for o in res["orders"] if o["sent"]]
    kinds = {}
    for o in sent:
        kinds[o["kind"]] = kinds.get(o["kind"], 0) + 1
    filled = {}
    for o in res["orders"]:
        f = D(str(o["filled"] or 0))
        if f > 0:
            k = filled.setdefault(o["kind"], [0, D(0)])
            k[0] += 1
            k[1] += f
    inv = res["inventory"]
    q = {x: D(inv[x]["qty"]) for x in (UP, DN)}
    c = {x: D(inv[x]["cost"]) for x in (UP, DN)}
    m = min(q.values())
    heavy = UP if q[UP] > q[DN] else DN
    resid = abs(q[UP] - q[DN])
    worst, seen = [], False
    for s in res["states"]:
        seen = seen or s["qty"][UP] == s["qty"][DN] > 0
        if seen:
            worst.append(min(CP.worst_vector(s["qty"], s["cost"], s["pending"]).values()))
    return ["%d (%s)" % (len(sent), ", ".join("%s %d" % kv for kv in sorted(kinds.items())) or "-"),
            ", ".join("%s %d x %s" % (k, v[0], _n(v[1], "0.01")) for k, v in sorted(filled.items())) or "none",
            "%s / %s" % (_n(q[UP], "0.01"), _n(q[DN], "0.01")),
            "%s / %s" % tuple("-" if q[x] == 0 else _n(c[x] / q[x]) for x in (UP, DN)),
            "%s / %s" % (_n(m, "0.01"), _n(CP.locked_matched_profit(q, c) if m > 0 else 0)),
            "0.00 / 0.0000" if resid == 0 else "%s %s / %s" % (_n(resid, "0.01"), heavy,
                                                               _n(resid * c[heavy] / q[heavy])),
            "%s / %s" % (_n(q[UP], "0.01"), _n(q[DN], "0.01")),
            _n(c[UP] + c[DN]),
            "%s / %s" % (_n(res["payoff"][UP]), _n(res["payoff"][DN])),
            _n(min(worst)) if worst else "-",
            "**%s** (%s)" % (_n(res["payoff"][SETTLES[name]]), SETTLES[name])]


SUMMARY_HEAD = ("| variant | path | controller | orders sent (by kind) | filled orders x qty by kind | final "
                "inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual "
                "qty / residual exposure | GROSS payout if UP wins / if DOWN wins (shares x $1) | total all-in cost | "
                "NET profit if UP wins / if DOWN wins (gross - cost) | lowest worst case at any step after "
                "the core first balanced (every resting order filled adversely) | settled result (MODELED) |")


CORE_TARGET = D("5")


def scale_up(keep):
    """The owner's desired core (2026-12-15): EQUAL quantities, gross settlement payout >= $5 whichever side wins =
    5 contracts a side. NOT executable under the approved limits. The rows are the controller-generated runs above
    multiplied by 10 (0.50 -> 5 contracts): a hand scale-up for illustration, not a controller run."""
    f = CORE_TARGET / D("0.5")
    L = ["## The 5-contract core (gross payout $5 either way): ILLUSTRATIVE ONLY, NOT executable under the approved "
         "limits; and its executable scaled-down equivalent", "",
         "**Executable today:** the core is `open_qty` 0.50 a side = gross payout **$0.50** either way (10% of the "
         "$5 target), net +$0.025 at a 0.95 pair. Every executable table in this document is that core.", "",
         "**5 contracts a side breaks these approved limits (none is changed or proposed here):**", "",
         "| limit (approved value) | 5-contract core at 49/51 (maker 0.47 / 0.48) | 5-contract core at 30/70 "
         "(maker 0.28 / 0.67) |", "|---|---|---|",
         "| opening quantity `open_qty` (0.50 a side) | 5.00: 10x | 5.00: 10x |",
         "| per-side cost (1.20) | UP 2.35 (+1.15), DOWN 2.40 (+1.20) | UP 1.40 (+0.20), DOWN 3.35 (+2.15) |",
         "| total exposure (2.00) | 4.75 (+2.75) | 4.75 (+2.75) |",
         "| unmatched / one-leg loss (0.40) while one opening leg has filled alone | up to 2.40 (+2.00) | up to 3.35 "
         "(+2.95) |",
         "| window loss (0.50) on the same one-leg state | up to 2.40 (+1.90) | up to 3.35 (+2.85) |",
         "| campaign loss (2.00) | one one-legged opening can exceed it (2.40) | one one-legged opening exceeds it "
         "(3.35) |",
         "| daily loss (5.00) | two one-legged openings (4.80) nearly exhaust it | two one-legged openings (6.70) "
         "exceed it |",
         "| opening recovery taker max loss (0.10 per order), cycle taker 0.50 qty | a 5-share gap cannot be "
         "recovered inside them | same |",
         "| opening band (0.40-0.60) | inside | **outside: no opening at all** |", "",
         "With the owner's own illustrative prices (5 x 0.30 = $1.50 and 5 x 0.70 = $3.50) the pair costs $5.00 for "
         "a $5.00 gross payout: **net $0.00** before any accumulation. The controller's maker opening is 2 ticks "
         "under each bid (0.28 / 0.67: $4.75 for $5.00 gross, net +$0.25), if both legs fill.", "",
         "**Scale-up of the controller-generated paths to a 5-contract core (x%s; ILLUSTRATIVE, hand-scaled, NOT a "
         "controller run, NOT executable):**" % _n(f, "1"), "",
         "| path | controller | core | incremental quantity filled | final inventory UP / DOWN | GROSS payout if UP "
         "/ if DOWN | total cost | NET if UP / if DOWN | settles | NET result | no-reversal residual: unmatched "
         "quantity and its cost, lost when that side loses |", "|" + "---|" * 11]
    for (vi, name, ci), res in sorted(keep.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        if vi == 0 and name in ("A", "B"):
            continue
        inv = res["inventory"]
        q = {x: D(inv[x]["qty"]) * f for x in (UP, DN)}
        c = {x: D(inv[x]["cost"]) * f for x in (UP, DN)}
        inc = sum((D(str(o["filled"] or 0)) for o in res["orders"] if o["kind"] != MH.KIND_OPEN), D(0)) * f
        heavy = UP if q[UP] > q[DN] else DN
        resid = abs(q[UP] - q[DN])
        out = SETTLES[name]
        L.append("| %s%s | %s | 5.00 / 5.00 | %s | %s / %s | $%s / $%s | $%s | %s / %s | %s | **%s** | %s |" % (
            name, "" if vi == 0 else " (30/70 start, band override)", "NEW" if ci == 0 else "C103", _n(inc, "0.01"),
            _n(q[UP], "0.01"), _n(q[DN], "0.01"), _n(q[UP], "0.01"), _n(q[DN], "0.01"), _n(c[UP] + c[DN], "0.01"),
            _n(D(res["payoff"][UP]) * f, "0.001"), _n(D(res["payoff"][DN]) * f, "0.001"), out,
            _n(D(res["payoff"][out]) * f, "0.001"),
            "none" if resid == 0 else "%s %s, cost $%s%s" % (
                _n(resid, "0.01"), heavy, _n(resid * c[heavy] / q[heavy], "0.01"),
                " (LOST: %s lost)" % heavy if heavy != out else " (won)")))
    L += ["", "At 10x the no-reversal loss of the existing C103 controller is $2.10 (C2) and $1.15 (30/70 start) "
          "per window; the new controller at its default setting stays at +$0.007 / +$0.012, because its "
          "falling-side purchases (0.9 to 1.4 contracts) are sized to what the $0.25 core lock can pay for.", ""]
    return L


def render(run_fn):
    """`run_fn(key, path name, env)` -> result. The whole document (deterministic)."""
    out = ["# Win-Win inventory planner: scripted walk-through and side-by-side with C103 (MODELED, not live)", "",
           "Generated by `analysis/l5/btc5m/winwin_inventory/walkthrough.py` through the real controller code on "
           "the e2e harness; pinned by `tests/test_l5_btc5m_ww_inventory_walkthrough.py`. Prices UP/DOWN in "
           "cents, one-tick UP book. Both controllers run the SAME scripted path with the SAME limits and live "
           "C103 switches (opening state machine ON, cycle profit guard LATE 150, CYCLE); the only difference "
           "is `L5_BTC5M_WW_INVENTORY=ON` with `L5_BTC5M_WW_INVENTORY_PARAMS={}` (NEW) against the switch unset "
           "(EXISTING C103 = c2c8bb95 behaviour).", "",
           "**Fill assumption (MODELED):** both opening legs fill in full on the first step after they rest; any "
           "other resting maker bid fills in full at its own price on the first 5 s step at which the scripted "
           "book has reached or traded through it, never otherwise. Maker fee 0; a taker order fills on submit "
           "at its limit and pays 0.11 x q x p x (1 - p), rounded up to the cent. All dollar figures are per "
           "window at the live quantities.", ""]
    keep = {}
    body, summ = [], [SUMMARY_HEAD, "|" + "---|" * 14]
    for vi, (vname, venv, names) in enumerate(VARIANTS):
        body += ["## %s" % vname, ""]
        for name in names:
            body += ["### Path %s: %s" % (name, " -> ".join(s[0] for s in PATHS[name])), ""]
            for ci, (cname, cenv) in enumerate(CONTROLLERS):
                res = run_fn("v%d%s%d" % (vi, name, ci), name, dict(LIVE, **cenv, **venv))
                keep[(vi, name, ci)] = res
                body += ["#### %s" % cname, "", table(res, name), ""]
                summ.append("| %s | %s | %s | %s |" % ("EXECUTABLE" if vi == 0 else "ILLUSTRATIVE", name,
                                                       "NEW" if ci == 0 else "C103", " | ".join(summary(res, name))))
    body += ["## MILESTONE: additional accumulation equal to the core quantity, and beyond (EXECUTABLE path D: 49/51 "
             "with repeated reversals; existing C103 limits unchanged; three planner settings)", "",
             "Core = the opening pair (0.50 + 0.50 shares). The milestone is incremental filled quantity (adds + "
             "their completions) equal to the core quantity (1.00x). Path: %s." % " -> ".join(
                 s[0] for s in PATHS["D"]), ""]
    for mi, (mname, mparams) in enumerate(MILESTONE_SETTINGS):
        env = dict(LIVE, **{WWI.ENV: "ON", WWI.PARAMS_ENV: json.dumps(mparams)})
        res = run_fn("m%d" % mi, "D", env)
        body += ["### Path D, NEW controller, planner setting: %s" % mname, "", table(res, "D"), ""]
        summ.append("| EXECUTABLE (milestone) | D | NEW, %s | %s |" % (mname.split(":")[0].split(" (")[0],
                                                                     " | ".join(summary(res, "D"))))
    res = run_fn("m9", "D", dict(LIVE))
    body += ["### Path D, EXISTING C103 controller", "", table(res, "D"), ""]
    summ.append("| EXECUTABLE (milestone) | D | C103 | %s |" % " | ".join(summary(res, "D")))
    scale = scale_up(keep)
    out += ["## Side-by-side summary (end of window; MODELED)", "",
            "GROSS payout is what the inventory pays at settlement (quantity x $1 on the winning side). NET profit "
            "is gross payout minus everything paid for the inventory. They are different numbers: a 0.50 + 0.50 "
            "core pays $0.50 gross and nets $0.025.", ""] + summ + [""] + scale + body
    return "\n".join(out) + "\n"
