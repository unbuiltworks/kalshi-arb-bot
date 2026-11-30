"""COUNTERFACTUAL REPLAY of the L5 brain on the production tape of 30 Nov
2026 (Configuration D: sports best-bid ladder, levels 0-3 x 2 contracts,
3 slots, $15 campaign stop, window 16:30Z ->).

SIMULATED. Nothing here is a fill, a settlement or realized P&L of the
brain: it answers "which of the orders D SENT would the brain have had
resting", using the engine's own decision code on reconstructed inputs.

What is driven (the REAL code, no re-implementation):
  Engine.l5_brain_act  -> AS.act_plans / AS.choose_plan / AS.act_evaluate,
                          the sweep-risk term, the loss-capacity filter,
                          the complete / hold / add choice
  Engine.l5_brain_keep -> discretionary cancels of resting orders
  Engine.l5_brain_jump_note / l5_brain_sweep -> the jump record
  Engine._l5_brain_learn -> learned adverse selection (era-weighted)
  Engine._l5_alloc_row -> a holder's allocation score (reported only)

Inputs per decision (a BEST_BID_QUOTE line whose `new` is not empty):
  admitted set   = the additions D's ladder admitted (`new`)
  touch          = the quote's bid / 1 - ask
  edge per level = EXACT from the production brain's own decision log
                   (L5_BRAIN_DECISION.act.per_level, 18:33Z ->); before
                   that BOUNDED from the admission inequality: a level is
                   admitted only with edge >= 0.02, and when the next
                   shallower level of the same side was not admitted the
                   shallowest admitted level has edge in [0.02, 0.03).
                   Where both ends of the bound give the same plan the
                   decision is certain; otherwise it is AMBIGUOUS (base
                   case: the midpoint when bounded, "as D" when the edge
                   has no upper bound) and both outcomes are reported.
  inventory, resting orders, loss capacity = the COUNTERFACTUAL book (the
                   brain's own fills only), via the engine's own functions
  jump record    = every jump_pause of a held market BEFORE the decision
  learned AS     = the 120 s markouts of the COUNTERFACTUAL fills, as they
                   became available, on top of the earlier-era history
                   (L5_BRAIN_HISTORY cells, weight 0.2 each)

Rules of the simulation (conservative):
  * an order exists counterfactually only if D sent it AND the brain's
    plan at that decision contains it (at the brain's size);
  * it is cancelled when D cancelled it (those cancels were mandatory) or
    earlier if l5_brain_keep says so at a later decision with a known fair;
  * it fills only if D's order filled (pro rata when the brain's size is
    smaller). A fill D did not get is NEVER assumed;
  * an order the brain declined is never re-added later (D did not send
    it again while its own copy rested), so bids the brain might have
    re-placed are not credited either way;
  * allocation switches need the candidates' books and fairs, which the
    tape does not carry for markets that were not held: holders' scores
    are reported, switches are NOT simulated.

    python3 analysis/l5/sports/throughput/brain_counterfactual.py
    CF_VARIANT=deployed|complete|sweep_k0|no_inventory  (default: all)
    CF_SETTLE='{"slug": "0" | "1"}'  results of markets still open
"""
import gzip, io, json, os, sys, tempfile, contextlib
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal as D

sys.path.insert(0, os.getcwd())
for _k in [k for k in os.environ if k.startswith(("PMUS_", "RAILWAY_GIT"))]:
    os.environ.pop(_k)
os.environ["PMUS_L5_BRAIN"] = "1"
HERE = os.path.dirname(os.path.abspath(__file__))
TAPE = os.path.join(HERE, "brain_counterfactual_20261130_tape.jsonl.gz")

from src import pmus_rn1_replica as R                      # noqa: E402
from src import pmus_sports_two_sided as M                 # noqa: E402
from src import pmus_rn1_adaptive_size as AS               # noqa: E402
from tests.test_pmus_sports_two_sided import FakeVenue     # noqa: E402

TICK = D("0.01")
ERA = M.L5_BRAIN_ERA_START
#: public results fetched 30 Nov ~20:40Z (gateway.polymarket.us
#: /v1/market/slug/<slug> outcomePrices); YES settlement price
SETTLE_PUBLIC = {"aec-setkamecz-mylmat-durrom-2026-11-30": "0",
                 "aec-atp-willei-dieflo-2026-11-30": "0"}
SETTLE_PUBLIC.update(json.loads(os.getenv("CF_SETTLE") or "{}"))


def ts(s):
    return datetime.fromisoformat(s).timestamp()


class Clock:
    def __init__(self):
        self.t = ERA

    def time(self):
        return self.t

    def monotonic(self):
        return self.t - 1_700_000_000.0

    def __getattr__(self, n):
        import time as _t
        return getattr(_t, n)


VARIANTS = {
    # VALIDATION of the replay: ACT with ALLOC off and no sweep term is
    # what production's own shadow (`act` in L5_BRAIN_DECISION) computed;
    # it logged "admitted_set" throughout, i.e. the same orders as D
    "act_only_aa66": {"L5_BRAIN_SWEEP": False, "inventory": False,
                      "alloc": False},
    # ACT + ALLOC as they were at aa66ec315 (no sweep term, no complete /
    # hold / add choice; the loss-capacity charge and filter of ALLOC on)
    "act_alloc_aa66": {"L5_BRAIN_SWEEP": False, "inventory": False},
    # the complete brain, pre-registered defaults
    "complete": {"L5_BRAIN_SWEEP": True, "inventory": True},
    # the same with the per-level concentration factor off
    "sweep_k0": {"L5_BRAIN_SWEEP": True, "inventory": True,
                 "L5_BRAIN_SWEEP_LEVEL_K": 0.0},
    "no_inventory": {"L5_BRAIN_SWEEP": True, "inventory": False},
    # INVENTORY SELECTION (added later on 30 Nov; evaluated on this tape
    # as OUT-OF-SAMPLE: nothing below was fitted on it). The complete
    # brain + price-range scorecard + side state + independent same-side
    # add, at the defaults (no prior difference by side state: a cost by
    # state exists only once the brain's own fills have taught it)
    "selection": {"L5_BRAIN_SWEEP": True, "inventory": True,
                  "selection": True},
    # SENSITIVITY, NOT THE DEFAULT: the same with a configured prior cost
    # for a deteriorating side (PMUS_L5_BRAIN_STATE_AS_USD)
    "selection_state_prior": {"L5_BRAIN_SWEEP": True, "inventory": True,
                              "selection": True, "state_as": float(
                                  os.getenv("CF_STATE_AS") or "0.02")},
}


def build(variant):
    cl = Clock()
    M.time = cl
    cfg = VARIANTS[variant]
    for k, v in (("BEST_BID_MODE", True), ("BEST_BID_LEVELS", (0, 1, 2, 3)),
                 ("BEST_BID_AS_USD", D("0.01")),
                 ("BEST_BID_MIN_EDGE_USD", D("0.01")),
                 ("BEST_BID_MAX_QTY", 2), ("L5_BRAIN_ACT", True),
                 ("L5_BRAIN_ALLOC", cfg.get("alloc", True)),
                 ("L5_BRAIN_LEARN", True),
                 ("L5_BRAIN_BUDGET_MS", 1e9), ("PILOT_LOSS_USD", D("15")),
                 ("RN1_LOSS_STOP_COUNTS_RESTING", True),
                 ("RN1_SLOTS_COUNT_INVENTORY", False),
                 ("REWARD_LEDGER", False), ("MAX_MARKETS", 3),
                 ("L5_BRAIN_SWEEP", cfg["L5_BRAIN_SWEEP"]),
                 ("L5_BRAIN_SWEEP_LEVEL_K", float(os.getenv(
                     "CF_LEVEL_K") or cfg.get("L5_BRAIN_SWEEP_LEVEL_K",
                                               0.25))),
                 ("L5_BRAIN_PRICE_SCORE", bool(cfg.get("selection"))),
                 ("L5_BRAIN_SIDE_STATE", bool(cfg.get("selection"))),
                 ("L5_BRAIN_ACCUMULATE", bool(cfg.get("selection"))),
                 ("L5_BRAIN_STATE_AS_USD", float(cfg.get("state_as", 0.0))),
                 ("L5_BRAIN_ACT_SCOPE", frozenset(
                     AS.ACT_SCOPES if cfg["inventory"] else
                     [s for s in AS.ACT_SCOPES if s != "inventory"]))):
        setattr(M, k, v)
    if os.getenv("CF_REQ_COST"):
        M.L5_BRAIN_REQ_COST_USD = D(os.environ["CF_REQ_COST"])
    for k, v in (("ON", True), ("EDGE_GATE", False), ("QTY", D("2")),
                 ("PAIR_CAP", D("0.97")), ("PER_MARKET_USD", D("12")),
                 ("RESIDUAL_CAP_USD", D("5")), ("TOTAL_SPEND_USD", D("150")),
                 ("TOTAL_UNMATCHED_USD", D("20"))):
        setattr(R, k, v)
    d = tempfile.mkdtemp(prefix="cf_")
    import pathlib
    e = M.Engine(FakeVenue(), M.Book(pathlib.Path(d) / "s.json"))
    e.guard = None
    e.since = ERA
    return e, cl


def load():
    rows = [json.loads(ln) for ln in gzip.open(TAPE, "rt")]
    for j in rows:
        j["ts"] = ts(j["t"])
    rows.sort(key=lambda j: j["ts"])
    return rows


def seed_history(e, rows):
    """Earlier-era fills (L5_BRAIN_HISTORY cells): each as one observation
    of its cell's mean 120 s markout, weight 0.2 (upper bound of their
    influence: every fill its own cluster)."""
    h = next((j for j in rows if j["kind"] == "L5_BRAIN_HISTORY"), None)
    n = 0
    for c in (h or {}).get("cells") or ():
        if c.get("era") != "earlier" or c.get("mean_markout_usd") is None:
            continue
        for i in range(int(c["with_markout_120s"])):
            n += 1
            slug = "aec-%s-hist%04d-x-2026-11-2x" % (c["sport"], n)
            mk = e.b.m(slug)
            t0 = ERA - 86400.0 - 200.0 * n
            mk["orders"]["h%d" % n] = {
                "side": "YES", "px": "0.5", "qty": "2", "filled": "2",
                "open": False, "stage": "two_sided_open", "placed_at": t0}
            mk["markouts"] = [{"t": t0, "order_id": "h%d" % n,
                               "phase": c["phase"], "px": "0.5",
                               "h": {"120": {"markout":
                                             c["mean_markout_usd"]}}}]
            mk["done"] = True
    e._l5_brain_learn(ERA)


def run(variant, rows, edge_mode="mid"):
    """edge_mode for BOUNDED / unknown edges: "mid" (base case), "lo",
    "hi" (the two ends)."""
    e, cl = build(variant)
    seed_history(e, rows)
    cfg = VARIANTS[variant]
    # ---- D's own record
    d_orders, d_cancel_t, fills = {}, {}, defaultdict(list)
    for j in rows:
        if j["kind"] == "ORDER":
            d_orders[j["order_id"]] = j
        elif j["kind"] == "BEST_BID_CANCEL":
            d_cancel_t[j["id"]] = (j["ts"], j.get("reason"))
        elif j["kind"] == "FILL":
            fills[j["order_id"]].append(j)
    mo = {j["order_id"]: j for j in rows if j["kind"] == "FILL_MARKOUT"}
    phase_t = defaultdict(list)
    for j in rows:
        if j["kind"] in ("ORDER", "FILL") and j.get("phase"):
            phase_t[j["slug"]].append((j["ts"], j["phase"]))

    def phase(slug, t):
        p = phase_t.get(slug)
        if not p:
            return "unknown"
        best = min(p, key=lambda x: abs(x[0] - t))
        return best[1]
    # exact edges from the production brain's decision log
    dec_edge = defaultdict(dict)       # (slug, round(ts,1)) -> {(side,px)}
    for j in rows:
        if j["kind"] == "L5_BRAIN_DECISION" and j.get("act"):
            for p in j["act"].get("per_level") or ():
                dec_edge[(j["slug"], round(j["ts"], 1))][
                    (p["side"], D(p["px"]))] = D(p["edge_usd"])
    held, last_obs = set(), {}
    cf = {}                 # oid -> counterfactual order record
    st = {"decisions": 0, "exact": 0, "bounded_certain": 0, "ambiguous": 0,
          "unknown_as_d": 0, "d_orders": 0, "cf_orders": 0,
          "not_sent": Counter(), "smaller": 0, "disc_cancels": 0,
          "d_cancels": 0, "cf_cancels_mandatory": 0, "act_why": Counter(),
          "inventory": Counter(), "ambiguous_fills": [],
          "cf_closed_sync": 0}
    plan_now = {}           # slug -> {(side, px): (qty, status, why)}
    cf_qty = {}             # (order id, fill time) -> the brain's quantity
    fill_rows = []
    per_mkt = defaultdict(lambda: {"d": [], "cf": [], "notes": []})
    alloc_rows = []
    pend_mo = []            # (t_available, oid)
    tactic = {}

    def observe(t):
        for s_ in list(held):
            lo = last_obs.get(s_, t)
            while lo + 10.0 <= t:
                lo += 10.0
                M.RN1_PHASE[s_] = phase(s_, lo)
                e.l5_brain_jump_note(s_, None, lo)
            last_obs[s_] = lo

    def close_all(slug, t):
        for oid, o in cf.items():
            if o["open"] and o["slug"] == slug:
                o["open"] = False
                e.b.m(slug)["orders"][oid]["open"] = False
                st["cf_closed_sync"] += 1

    def cf_fill(oid, j):
        o = cf.get(oid)
        if o is None or not o["open"]:
            return
        dq = D(str(d_orders[oid]["qty"]))
        q = (D(str(j["qty"])) * D(o["qty"]) / dq)
        mk = e.b.m(o["slug"])
        mk["pos"][o["side"]] = str(D(mk["pos"][o["side"]]) + q)
        mk["cost"][o["side"]] = str(D(mk["cost"][o["side"]]) +
                                    q * D(o["px"]))
        bo = mk["orders"][oid]
        bo["filled"] = str(D(bo["filled"]) + q)
        if D(bo["filled"]) >= D(bo["qty"]):
            bo["open"] = o["open"] = False
        per_mkt[o["slug"]]["cf"].append((j["t"][11:19], o["side"], o["px"],
                                         str(q)))
        cf_qty[(oid, j["ts"])] = str(q)
        pend_mo.append((j["ts"] + 125.0, oid, j["ts"]))

    def decide(j):
        slug, t = j["slug"], j["ts"]
        new = [(n["side"], D(n["px"]), D(n["qty"])) for n in j["new"]]
        bid, ask = D(j["bid"]), D(j["ask"])
        touch = {"YES": bid, "NO": D(1) - ask}
        M.RN1_PHASE[slug] = phase(slug, t)
        mk = e.b.m(slug)
        mk["bb_logged"] = "x"
        exact = dec_edge.get((slug, round(t, 1))) or \
            dec_edge.get((slug, round(t - 0.1, 1))) or {}
        kept = {s_: [D(p) for p in v] for s_, v in (j.get("kept")
                                                    or {}).items()}
        res = {}
        st["decisions"] += 1
        lohi = {}
        for side in ("YES", "NO"):
            mine = [x for x in new if x[0] == side]
            if not mine:
                continue
            ex = [exact.get((side, p)) for _s, p, _q in mine]
            if all(v is not None for v in ex):
                p0 = mine[0][1]
                lohi[side] = (ex[0] + p0, ex[0] + p0, "exact")
                continue
            lv = sorted(int((touch[side] - p) / TICK)
                        for p in [x[1] for x in mine] + kept.get(side, []))
            k0 = lv[0]
            p_sh = touch[side] - k0 * TICK       # shallowest level present
            bounded = k0 > 0 and not (j.get("why") or {}).get(side)
            lo_f = p_sh + D("0.02")
            hi_f = p_sh + (D("0.0299") if bounded else D("0.20"))
            lohi[side] = (lo_f, hi_f, "bounded" if bounded else "unknown")

        def plan_for(mode):
            fair = {}
            for side, (lo_f, hi_f, kind) in lohi.items():
                fair[side] = lo_f if kind == "exact" or mode == "lo" else \
                    hi_f if mode == "hi" else (lo_f + hi_f) / 2
            prob = {"p": D("0.5"), "source": "replay",
                    "lo": fair.get("YES", D("0.001")),
                    "hi": D(1) - fair.get("NO", D("0.001"))}
            base = [(o["side"], D(o["px"]), D(o["qty"]) - D(o["filled"]),
                     False) for o in mk["orders"].values() if o.get("open")]
            ox = e.rn1_campaign_exposure(exclude=slug)
            e._brain_act = {"n": 0, "changed": 0, "errors": 0, "invalid": 0,
                            "ms_max": 0.0, "budget_overruns": 0,
                            "skip_until": -1e18}
            if tactic.get(slug, 0) > t:
                e.l5_brain_store()["tactic"][slug] = {"mode": "hold"}
            else:
                e.l5_brain_store()["tactic"].pop(slug, None)
            # the engine's own facts -> PR policy (qty cap / levels)
            facts = e.l5_brain_facts(slug)
            pol = AS.strategy_action({
                "fair_fresh": True, "jump_pause": False,
                "marginal_positive": True, "inventory_room": True,
                "eligible_candidates": True, **facts})
            adm = list(new)
            if not pol["qty_cap"]:
                adm = []
            else:
                adm = [(s_, p, min(q, D(pol["qty_cap"]))) for s_, p, q in adm
                       if any(p == touch[s_] - k * TICK
                              for k in pol["levels"])]
            if not adm:
                return [], {"why": "policy:" + pol["action"]}, prob, touch
            a = e.l5_brain_act(slug, mk, {"min_qty": 1}, TICK, t, prob,
                               touch, base, ox, adm)
            return list(a["plan"]), a, prob, touch
        cl.t = t
        plans = {}
        modes = ["mid"] if all(v[2] == "exact" for v in lohi.values()) \
            else ["lo", "mid", "hi"]
        for m_ in modes:
            plans[m_] = plan_for(m_)
        key = lambda pl: sorted((s_, str(p), str(q)) for s_, p, q in pl)
        kinds = {v[2] for v in lohi.values()}
        if len(modes) == 1:
            status = "exact"
        elif key(plans["lo"][0]) == key(plans["hi"][0]):
            status = "bounded_certain"
        else:
            status = "ambiguous"
        st[status] += 1
        if status == "ambiguous" and "unknown" in kinds and \
                edge_mode == "mid":
            # no upper bound on the edge: the base case assumes D's plan
            st["unknown_as_d"] += 1
            chosen, a, prob, touch = list(new), {"why": "as_D:edge_unknown"
                                                 }, plans["mid"][2], touch
        else:
            chosen, a, prob, touch = plans[edge_mode if edge_mode in plans
                                           else "mid"]
        st["act_why"][str(a.get("why"))] += 1
        if a.get("inventory_action"):
            st["inventory"][a["inventory_action"]["action"]] += 1
        plan_now[slug] = {(s_, p): (q, status, str(a.get("why")))
                          for s_, p, q in chosen}
        plan_now[slug]["_all"] = {(s_, p): status for s_, p, _q in new}
        plan_now[slug]["_act"] = a
        # discretionary cancels of resting counterfactual orders
        if len(modes) == 1 and cfg["L5_BRAIN_SWEEP"]:
            for oid, o in list(mk["orders"].items()):
                if not o.get("open") or (o["side"], D(o["px"])) not in \
                        {(s_, p + 0) for s_, p in
                         [(x[0], x[1]) for x in new]} and \
                        lohi.get(o["side"], (0, 0, ""))[2] != "exact":
                    continue
                if lohi.get(o["side"], (0, 0, ""))[2] != "exact":
                    continue
                why = e.l5_brain_keep(slug, oid, o, prob, touch, TICK, t)
                if why:
                    o["open"] = cf[oid]["open"] = False
                    st["disc_cancels"] += 1
                    per_mkt[slug]["notes"].append(
                        "%s brain cancel %s %s (%s)" % (
                            j["t"][11:19], o["side"], o["px"], why))
        # the holder's allocation score at this decision (reported)
        try:
            e.__dict__.setdefault("_brain_px", {})[slug] = (
                t, bid, ask, TICK, prob)
            row = e._l5_alloc_row(slug, True, t, {},
                                  e.rn1_campaign_exposure(), None,
                                  e.l5_loss_room())
            if row.get("known"):
                alloc_rows.append((slug, t, row["base_usd_h"],
                                   row.get("trading_usd_h"),
                                   row.get("adverse_usd_h"),
                                   row.get("exec_cost_usd_h"),
                                   row.get("inventory_cost_usd_h")))
        except Exception:                                 # noqa: BLE001
            pass

    def note_px(j):
        """The venue mid the engine read at this line (its markout mid
        history is what the side state reads). Venue path only: the tape
        carries no fair-value path."""
        try:
            if j["kind"] == "jump_pause" and isinstance(j.get("new"), dict):
                e._mids().add(j["slug"], j["ts"] - 0.5, j["prev"]["bid"],
                              j["prev"]["ask"])
                e._mids().add(j["slug"], j["ts"], j["new"]["bid"],
                              j["new"]["ask"])
            elif j.get("bid") and j.get("ask"):
                e._mids().add(j["slug"], j["ts"], j["bid"], j["ask"])
            e.__dict__.setdefault("_brain_path", {}).setdefault(
                j["slug"], {"t": j["ts"], "f": [], "tick": 0.01})
        except Exception:                                 # noqa: BLE001
            pass

    for j in rows:
        t = j["ts"]
        if t < ERA:
            if j["kind"] in ("BEST_BID_QUOTE", "SELECTED", "jump_pause"):
                note_px(j)
            continue
        cl.t = t
        observe(t)
        if j["kind"] in ("BEST_BID_QUOTE", "SELECTED", "jump_pause"):
            note_px(j)
        while pend_mo and pend_mo[0][0] <= t:
            _ta, oid, tf = pend_mo.pop(0)
            m_ = mo.get(oid)
            o = cf[oid]
            if m_ and (m_.get("h") or {}).get("120", {}).get(
                    "markout") is not None:
                mk = e.b.m(o["slug"])
                mk.setdefault("markouts", []).append({
                    "t": tf, "order_id": oid, "phase": m_.get("phase"),
                    "side": o["side"],
                    "px": o["px"], "h": {"120": {
                        "markout": m_["h"]["120"]["markout"]}}})
                e._l5_brain_learn(t)
        k = j["kind"]
        slug = j.get("slug")
        if k in ("SELECTED", "RESELECTED"):
            held.add(slug)
            last_obs[slug] = t
            e.b.m(slug)["done"] = False
        elif k in ("SCALE_RELEASED", "released_flat_market"):
            held.discard(slug)
            close_all(slug, t)           # released: nothing rests
        elif k == "boot":
            for s_ in {o["slug"] for o in cf.values() if o["open"]}:
                close_all(s_, t)         # a restart cancels the bot's bids
        elif k == "jump_pause" and j.get("ticks") is not None:
            M.RN1_PHASE[slug] = phase(slug, t)
            e.l5_brain_jump_note(slug, j["ticks"], t)
        elif k == "L5_BRAIN_TACTIC" and j.get("to") == "hold":
            tactic[slug] = t + M.L5_BRAIN_TACTIC_HOLD_S
        elif k == "BEST_BID_QUOTE":
            # D's resting orders are the quote's `kept` prices: anything
            # else it had was closed (pull, venue close, release) without
            # a BEST_BID_CANCEL line
            kp = {s_: {D(p) for p in v} for s_, v in (j.get("kept")
                                                      or {}).items()}
            for oid, o in cf.items():
                if o["open"] and o["slug"] == slug and o["t"] < t - 0.5 \
                        and D(o["px"]) not in kp.get(o["side"], set()):
                    o["open"] = False
                    e.b.m(slug)["orders"][oid]["open"] = False
                    st["cf_closed_sync"] += 1
            if j.get("new"):
                decide(j)
            else:
                plan_now.pop(slug, None)
        elif k == "ORDER":
            st["d_orders"] += 1
            key_ = (j["side"], D(j["px"]))
            pn = plan_now.get(slug) or {}
            if "_all" not in pn or key_ not in pn["_all"]:
                # an order with no decision line in the tape: as D
                q, status, why = D(j["qty"]), "no_decision_line", "as_D"
            elif key_ in pn:
                q, status, why = pn[key_]
            else:
                st["not_sent"][str((pn.get("_act") or {}).get("why"))] += 1
                if fills.get(j["order_id"]):
                    per_mkt[slug]["notes"].append(
                        "%s NOT SENT by the brain: %s %s x%s [%s; %s]" % (
                            j["t"][11:19], j["side"], j["px"], j["qty"],
                            pn["_all"][key_],
                            (pn.get("_act") or {}).get("why")))
                    if pn["_all"][key_] == "ambiguous":
                        st["ambiguous_fills"].append(j["order_id"])
                continue
            if q < D(j["qty"]):
                st["smaller"] += 1
            st["cf_orders"] += 1
            if status == "ambiguous" and fills.get(j["order_id"]):
                st["ambiguous_fills"].append(j["order_id"])
            mk = e.b.m(slug)
            lvl = int(float(j.get("ticks_behind_best_bid") or 0))
            mk["orders"][j["order_id"]] = {
                "side": j["side"], "px": j["px"], "qty": str(q),
                "filled": "0", "open": True, "stage": j["stage"],
                "placed_at": t, "brain": "cf", "brain_ticks": lvl}
            if M.L5_BRAIN_SIDE_STATE:
                mk["orders"][j["order_id"]]["brain_state"] = \
                    e.l5_brain_side_state(slug, j["side"], t, TICK)["state"]
            cf[j["order_id"]] = {"slug": slug, "side": j["side"], "t": t,
                                 "px": j["px"], "qty": str(q), "open": True}
        elif k == "BEST_BID_CANCEL":
            st["d_cancels"] += 1
            o = cf.get(j["id"])
            if o is not None and o["open"]:
                o["open"] = False
                e.b.m(o["slug"])["orders"][j["id"]]["open"] = False
                st["cf_cancels_mandatory"] += 1
        elif k == "FILL":
            per_mkt[slug]["d"].append((j["t"][11:19], j["side"], j["px"],
                                       j["qty"]))
            cf_fill(j["order_id"], j)
            fill_rows.append({
                "order_id": j["order_id"], "slug": slug, "t": j["t"],
                "side": j["side"], "px": j["px"], "d_qty": j["qty"],
                "cf_qty": cf_qty.get((j["order_id"], j["ts"]), "0")})
        elif k == "SETTLEMENT_RECORDED":
            SETTLE_PUBLIC.setdefault(slug, str(j["px"]))
            mk = e.b.m(slug)
            mk["settle_px"] = str(j["px"])
            for o in mk["orders"].values():
                o["open"] = False
            for o in cf.values():
                if o["slug"] == slug:
                    o["open"] = False
            e._l5_brain_learn(t)

    def pnl(fl, slug):
        px = SETTLE_PUBLIC.get(slug)
        cost = sum(D(q) * D(p) for _t, _s, p, q in fl)
        if px is None:
            return None, cost
        val = sum(D(q) * (D(px) if s_ == "YES" else 1 - D(px))
                  for _t, s_, _p, q in fl)
        return val - cost, cost
    table, tot = [], {"d": D(0), "cf": D(0), "d_open": D(0),
                      "cf_open": D(0), "d_cost": D(0), "cf_cost": D(0)}
    for slug, r in sorted(per_mkt.items(), key=lambda it: it[1]["d"][0][0]
                          if it[1]["d"] else "z"):
        if not r["d"]:
            continue
        pd_, cd = pnl(r["d"], slug)
        pc, cc = pnl(r["cf"], slug)
        tot["d_cost"] += cd
        tot["cf_cost"] += cc
        if pd_ is None:
            tot["d_open"] += cd
            tot["cf_open"] += cc
        else:
            tot["d"] += pd_
            tot["cf"] += pc
        table.append({"slug": slug, "settle_yes": SETTLE_PUBLIC.get(slug),
                      "d_fills": r["d"], "cf_fills": r["cf"],
                      "d_pnl": None if pd_ is None else str(pd_),
                      "cf_pnl": None if pc is None else str(pc),
                      "d_cost": str(cd), "cf_cost": str(cc),
                      "notes": r["notes"]})
    lrn = {k: {x: round(v[x], 4) for x in ("n", "n_cur", "mean", "est")}
           for k, v in e.l5_brain_store()["as"].items()
           if v.get("n_cur", 0) > 0}
    jr = e.l5_brain_store().get("jumps") or {}
    return {"variant": variant, "edge_mode": edge_mode, "table": table,
            "totals": {k: str(v) for k, v in tot.items()},
            "fills": fill_rows,
            "learned_state": {k: v for k, v in e.l5_brain_store()[
                "as"].items() if k.startswith("st|")},
            "learned_px": dict(e.l5_brain_store().get("px") or {}),
            "stats": {k: (dict(v) if isinstance(v, Counter) else v)
                      for k, v in st.items()},
            "learned_as_current_era": lrn,
            "jump_rates_sport_phase": {
                k: {"jumps": v.get("n"), "obs_h": round(
                    (v.get("obs_s") or 0) / 3600.0, 3),
                    "per_h": round(v.get("n", 0) / max(
                        1e-9, (v.get("obs_s") or 0) / 3600.0), 1)}
                for k, v in (jr.get("sp") or {}).items()},
            "alloc_rows": alloc_rows}


def main():
    rows = load()
    names = [os.getenv("CF_VARIANT")] if os.getenv("CF_VARIANT") \
        else list(VARIANTS)
    out = {}
    for v in names:
        for mode in ("mid", "lo", "hi"):
            with contextlib.redirect_stdout(io.StringIO()):
                out["%s:%s" % (v, mode)] = run(v, rows, mode)
    res = os.path.join(HERE, "brain_counterfactual_20261130_result.json")
    slim = {k: {x: y for x, y in v.items() if x != "alloc_rows"}
            for k, v in out.items()}
    json.dump(slim, open(res, "w"), indent=1, sort_keys=True, default=str)
    print("SIMULATED counterfactual; settled P&L of the orders D sent "
          "that the brain would also have had resting\n")
    for k, r in out.items():
        t = r["totals"]
        s = r["stats"]
        print("%-20s settled D %7s | brain %7s | open cost D %5s brain %5s"
              " | orders D %d brain %d (smaller %d) | disc cancels %d | "
              "decisions %d exact %d certain %d ambiguous %d" % (
                  k, t["d"], t["cf"], t["d_open"], t["cf_open"],
                  s["d_orders"], s["cf_orders"], s["smaller"],
                  s["disc_cancels"], s["decisions"], s["exact"],
                  s["bounded_certain"], s["ambiguous"]))
    base = out.get("complete:mid") or next(iter(out.values()))
    print("\nper market (%s):" % base["variant"])
    for row in base["table"]:
        print(" %-42s settle_yes=%-4s D %s -> %s | brain %s -> %s" % (
            row["slug"], row["settle_yes"],
            [(a, b, c, d) for a, b, c, d in row["d_fills"]], row["d_pnl"],
            [(a, b, c, d) for a, b, c, d in row["cf_fills"]],
            row["cf_pnl"]))
        for n in row["notes"]:
            print("      " + n)
    print("\nnot sent, by reason:", base["stats"]["not_sent"])
    print("act why:", base["stats"]["act_why"])
    print("inventory actions:", base["stats"]["inventory"])
    print("learned AS (current era):", base["learned_as_current_era"])
    print("jump rates:", base["jump_rates_sport_phase"])
    ar = base["alloc_rows"]
    if ar:
        neg = sum(1 for x in ar if x[2] < 0)
        print("holder allocation scores at decisions: n=%d negative=%d "
              "median=%.4f USD/slot-h" % (
                  len(ar), neg, sorted(x[2] for x in ar)[len(ar) // 2]))
    print("\nresult file:", res)


if __name__ == "__main__":
    main()
