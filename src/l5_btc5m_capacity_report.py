"""Offline capacity / arm report over L5 BTC5m lane log lines.

NO ORDERS, NO NETWORK.  Input is text with one log line per row, each line
``<LABEL> <json>`` (labels L5_BTC5M_STEP, L5_BTC5M_CLOSE, ... ; other lines
ignored), or a Railway export ``{"deploy":[{"message":...}]}``.

Strict labels used in the output:
  MODELLED  -- arithmetic on logged fills / displayed depth; not settled cash.
  SETTLED   -- arithmetic on logged fills applied to a supplied (or venue
               logged) outcome.  Outcome source is reported per window.
  NOT EXECUTABLE-PROVEN -- quantity whose only evidence is displayed depth.

Book orientation: the logged book (`depth_at_decision`) is the UP-leg book.
A maker BUY UP at q rests on the bid (queue = bid_shares); a maker BUY DOWN
at q rests at 1-q on the UP ask (queue = ask_shares).
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal as D
from typing import Iterable

SIDES = ("UP", "DOWN")
ROLES = ("OPEN", "EXTEND", "COMPLETE")
SCENARIOS_USD = (D("0.05"), D("0.25"), D("1"), D("5"), D("10"), D("25"), D("50"))
# Conservative haircut on displayed same-level depth: at most this share of
# the displayed queue is assumed fillable for us, and only as NOT
# EXECUTABLE-PROVEN quantity.
DEPTH_HAIRCUT = D("0.10")
Z = D("0")


def _d(x) -> D:
    if x is None or x == "None":
        return Z
    return D(str(x))


# ---------------------------------------------------------------- parsing
def iter_records(lines: Iterable[str]):
    """Yield (label, dict) for every ``L5_BTC5M_* {json}`` line."""
    for line in lines:
        line = line.strip()
        if not line.startswith("L5_BTC5M_"):
            continue
        label, _, body = line.partition(" ")
        try:
            yield label, json.loads(body)
        except ValueError:
            continue


def load_lines(text: str) -> list[str]:
    s = text.lstrip()
    if s.startswith("{") and '"deploy"' in s[:400]:
        return [m.get("message", "") for m in json.loads(s).get("deploy", [])]
    return text.splitlines()


_OID_KEYS = {"venue_order_id", "client_order_id", "order_id", "cluster_id",
             "cand_key", "proc", "released", "reduced"}
_ACCOUNT_KEYS = {"account"}


def order_token(s) -> str:
    """Stable fixture token for an order id (idempotent on tokens)."""
    s = str(s)
    if s.startswith("oid-"):
        return s
    return "oid-" + hashlib.sha256(s.encode()).hexdigest()[:8]


def sanitize(label: str, rec: dict) -> dict:
    """Strip order ids and account data so a record can be a fixture."""
    tok = order_token

    def walk(o):
        if isinstance(o, dict):
            out = {}
            for k, v in o.items():
                if k in _ACCOUNT_KEYS:
                    continue
                if k in _OID_KEYS:
                    out[k] = [tok(x) for x in v] if isinstance(v, list) else (tok(v) if v else v)
                    continue
                out[k] = walk(v)
            return out
        if isinstance(o, list):
            return [walk(v) for v in o]
        return o

    rec = walk(rec)
    # fills / placed are positional lists [side, qty|px, px|qty, order_id]
    for k in ("fills", "placed"):
        if isinstance(rec.get(k), list):
            rec[k] = [list(x[:3]) + ([tok(x[3])] if len(x) > 3 else []) for x in rec[k]]
    # STEP.cancelled is a bare list of the SAME venue ids that placed[3]
    # carries; tokenize it identically so cancels still match placements.
    if isinstance(rec.get("cancelled"), list):
        rec["cancelled"] = [tok(x) if isinstance(x, str) else x
                            for x in rec["cancelled"]]
    return rec


# ---------------------------------------------------------------- model
@dataclass
class Fill:
    side: str
    qty: D
    price: D
    role: str
    t: float | None
    order: str | None


@dataclass
class Window:
    market: str
    index: int | None = None
    cells: dict = field(default_factory=dict)
    arms: dict = field(default_factory=dict)
    steps: int = 0
    fills: list = field(default_factory=list)
    placements: list = field(default_factory=list)  # (side, px, qty, role, depth)
    seg_class: Counter = field(default_factory=Counter)
    binding: Counter = field(default_factory=Counter)
    mid_moves: list = field(default_factory=list)  # adverse per ct (price - mid_at_fill)
    fees_usd: D = Z
    closed: bool = False
    venue_settlement_pnl: D | None = None
    outcome_logged: str | None = None
    limits: dict = field(default_factory=dict)
    campaign: str | None = None


def _role_for(step: dict, side: str, px: D) -> str:
    for o in (step.get("maker_exec") or {}).get("orders") or []:
        if o.get("side") == side and _d(o.get("new") or o.get("px")) == px and o.get("role"):
            return o["role"]
    for o in (step.get("opp_sizing") or {}).get("orders") or []:
        if o.get("side") == side and _d(o.get("price")) == px and o.get("kind"):
            return o["kind"]
    ae = step.get("accumulation_eval") or {}
    if ae.get("side") == side and _d(ae.get("price")) == px and ae.get("role"):
        return ae["role"]
    return "UNKNOWN"


def build_windows(records, campaign: str | None = None) -> dict[str, Window]:
    wins: dict[str, Window] = {}
    order_role: dict[str, str] = {}
    pending_role: dict[tuple, str] = {}

    def W(m):
        if m not in wins:
            wins[m] = Window(market=m)
        return wins[m]

    for label, r in records:
        m = r.get("market")
        if label == "L5_BTC5M_STEP" and m:
            cid = (r.get("campaign_loss") or {}).get("campaign_id")
            w = W(m)
            w.campaign = w.campaign or cid
            w.steps += 1
            me = r.get("maker_exec") or {}
            if me.get("cells"):
                w.cells = me["cells"]
                w.index = (me.get("window") or {}).get("index", w.index)
            for k in ("open_offset_arm", "dyn_size_arm", "adaptive_completion_arm",
                      "winwin_fcv_arm", "accumulation_arm"):
                if isinstance(r.get(k), dict):
                    w.arms[k] = r[k].get("arm")
            bp = r.get("behaviour_probe") or {}
            ent = r.get("entry") or {}
            cl = r.get("campaign_loss") or {}
            w.limits = {
                "max_window_loss_usd": bp.get("max_window_loss_usd") or w.limits.get("max_window_loss_usd"),
                "entry_cap_usd": ent.get("cap_usd") or w.limits.get("entry_cap_usd"),
                "campaign_max_loss_usd": cl.get("max_loss_usd") or w.limits.get("campaign_max_loss_usd"),
                "gross_ceiling_usd": (r.get("accumulation_eval") or {}).get("gross_ceiling_usd")
                or w.limits.get("gross_ceiling_usd"),
            }
            dad = r.get("depth_at_decision") or {}
            for p in r.get("placed") or []:
                side, px, qty = p[0], _d(p[1]), _d(p[2])
                role = _role_for(r, side, px)
                if len(p) > 3:
                    order_role[p[3]] = role
                pending_role[(m, side, px)] = role
                queue = _d(dad.get("bid_shares") if side == "UP" else dad.get("ask_shares"))
                w.placements.append((side, px, qty, role, queue))
            for o in (r.get("opp_sizing") or {}).get("orders") or []:
                if o.get("seg_class"):
                    w.seg_class[o["seg_class"]] += 1
                if o.get("binding"):
                    w.binding[o["binding"]] += 1
            for f in r.get("fills") or []:
                side, qty, px = f[0], _d(f[1]), _d(f[2])
                oid = f[3] if len(f) > 3 else None
                role = order_role.get(oid) or pending_role.get((m, side, px), "UNKNOWN")
                w.fills.append(Fill(side, qty, px, role, r.get("t_in_window_s"), oid))
            for ev in r.get("winwin_lifecycle") or []:
                if ev.get("event") == "FILL" and ev.get("mid_at_fill") is not None:
                    w.mid_moves.append(_d(ev["price"]) - _d(ev["mid_at_fill"]))
            led = r.get("ledger") or (r.get("accumulation_eval") or {}).get("ledger") or {}
            if led.get("fees_usd") is not None:
                w.fees_usd = max(w.fees_usd, _d(led["fees_usd"]))
        elif label == "L5_BTC5M_CLOSE" and m:
            w = W(m)
            w.closed = True
            for f in r.get("filled_while_cancelling") or []:
                if isinstance(f, (list, tuple)) and len(f) >= 3:
                    w.fills.append(Fill(f[0], _d(f[1]), _d(f[2]), "UNKNOWN", None, None))
        elif label == "L5_BTC5M_MIDWINDOW_SETTLEMENT":
            for s in (r.get("settlement") or {}).get("settled") or []:
                if s.get("market") and s.get("settlement_pnl") is not None:
                    W(s["market"]).venue_settlement_pnl = _d(s["settlement_pnl"])
        elif label == "L5_BTC5M_SETTLE_RECON" and m:
            W(m).outcome_logged = r.get("outcome_venue") or r.get("outcome_own")
    if campaign:
        wins = {k: v for k, v in wins.items() if v.campaign == campaign}
    return dict(sorted(wins.items()))


# ---------------------------------------------------------------- economics
def inventory(fills) -> dict:
    q = {s: Z for s in SIDES}
    c = {s: Z for s in SIDES}
    for f in fills:
        q[f.side] += f.qty
        c[f.side] += f.qty * f.price
    matched = min(q["UP"], q["DOWN"])
    avg = {s: (c[s] / q[s] if q[s] else Z) for s in SIDES}
    resid_side = "UP" if q["UP"] > q["DOWN"] else ("DOWN" if q["DOWN"] > q["UP"] else None)
    resid = abs(q["UP"] - q["DOWN"])
    pair_cost = (avg["UP"] + avg["DOWN"]) if matched else None
    return {"qty": q, "cost": c, "avg": avg, "matched": matched,
            "residual": resid, "residual_side": resid_side, "pair_cost": pair_cost}


def payoff(inv: dict, fees: D) -> dict:
    tot = inv["cost"]["UP"] + inv["cost"]["DOWN"] + fees
    return {o: inv["qty"][o] - tot for o in SIDES}


def settled_split(inv: dict, fees: D, outcome: str) -> dict:
    """Split settled net into matched vs residual (fees charged to matched
    when there is matched inventory, else to residual)."""
    m = inv["matched"]
    matched_net = Z
    if m:
        matched_net = m * (1 - inv["pair_cost"])
    rs = inv["residual_side"]
    resid_net = Z
    if rs:
        r = inv["residual"]
        # residual contracts are the most expensive-first? use side average cost
        resid_net = r * ((1 if outcome == rs else 0) - inv["avg"][rs])
    if m:
        matched_net -= fees
    else:
        resid_net -= fees
    return {"matched": matched_net, "residual": resid_net, "net": matched_net + resid_net}


def adverse_charge(windows) -> tuple[D, int]:
    """Per-contract adverse-selection charge: 75th percentile of the observed
    max(0, fill price - mid_at_fill) over all logged fills (conservative)."""
    xs = sorted(max(Z, x) for w in windows for x in w.mid_moves)
    if not xs:
        return D("0.01"), 0
    i = min(len(xs) - 1, int(len(xs) * 3 / 4))
    return xs[i], len(xs)


def scenario(w: Window, usd: D, outcome: str | None, adv: D) -> dict:
    """Re-size every observed fill to ``usd`` notional per order.

    proven qty   = min(target, observed fill qty)   (executable-proven)
    display qty  = min(target - proven, HAIRCUT * displayed queue at the
                   order's level when placed)        (NOT EXECUTABLE-PROVEN)
    No linear scaling of fills with size: quantity above what was observed
    is admitted only against displayed depth and charged ``adv`` per contract.
    """
    proven, disp = [], []
    queues = defaultdict(list)
    for side, px, qty, role, queue in w.placements:
        queues[(side, px)].append(queue)
    display_only_used = False
    held = {s: Z for s in SIDES}
    targets_total = Z
    for f in w.fills:
        if f.price <= 0:
            continue
        target = (usd / f.price).quantize(D("0.01"))
        if f.role == "COMPLETE":
            # a completion buys exactly what is unmatched on the other side,
            other = "DOWN" if f.side == "UP" else "UP"
            # sized in contracts to close the gap, not in dollars
            target = max(Z, held[other] - held[f.side])
        pq = min(target, f.qty)
        proven.append(Fill(f.side, pq, f.price, f.role, f.t, None))
        qs = queues.get((f.side, f.price))
        extra_cap = (min(qs) * DEPTH_HAIRCUT) if qs else Z
        extra = max(Z, min(target - pq, extra_cap)).quantize(D("0.01"))
        if extra > 0:
            display_only_used = True
            disp.append(Fill(f.side, extra, f.price + adv, f.role, f.t, None))
        held[f.side] += pq + extra
        targets_total += target
    allf = proven + disp
    tq_target = targets_total
    inv = inventory(allf)
    pay = payoff(inv, w.fees_usd)
    worst = min(pay.values()) if allf else Z
    cost = inv["cost"]["UP"] + inv["cost"]["DOWN"]
    lim = w.limits
    binding = []
    if lim.get("max_window_loss_usd") and -worst > _d(lim["max_window_loss_usd"]):
        binding.append("max_window_loss_usd")
    if lim.get("entry_cap_usd") and cost > _d(lim["entry_cap_usd"]):
        binding.append("entry_cap_usd")
    if lim.get("campaign_max_loss_usd") and -worst > _d(lim["campaign_max_loss_usd"]):
        binding.append("campaign_max_loss_usd")
    if lim.get("gross_ceiling_usd") and cost > _d(lim["gross_ceiling_usd"]):
        binding.append("gross_ceiling_usd")
    got = sum((f.qty for f in allf), Z)
    if got < tq_target:
        binding.append("liquidity")
    out = {"usd": usd, "cost": cost, "worst": worst,
           "proven_qty": sum((f.qty for f in proven), Z),
           "display_qty": sum((f.qty for f in disp), Z),
           "label": "NOT EXECUTABLE-PROVEN" if display_only_used else "MODELLED",
           "binding": binding or ["none"]}
    if outcome in SIDES:
        out["net"] = pay[outcome]
        out["net_label"] = "SETTLED-ARITHMETIC" if not display_only_used else "NOT EXECUTABLE-PROVEN"
    return out


def resolve_outcome(w: Window, outcomes: dict) -> tuple[str, str]:
    o = outcomes.get(w.market)
    if o:
        return o.upper(), "SUPPLIED"
    if w.outcome_logged in SIDES:
        return w.outcome_logged, "LOGGED_UNVERIFIED"
    return "unknown", "NONE"


def arm_key(w: Window, by: str) -> str:
    if by == "open_offset_arm":
        return str(w.arms.get("open_offset_arm"))
    if by.startswith("cell:"):
        role, letter = by[5:].split(".")
        return str((w.cells.get(role) or {}).get(letter))
    return "ALL"


def report(windows: dict[str, Window], outcomes: dict | None = None) -> dict:
    outcomes = outcomes or {}
    adv, n_adv = adverse_charge(windows.values())
    rows = []
    for w in windows.values():
        inv = inventory(w.fills)
        pay = payoff(inv, w.fees_usd)
        outcome, src = resolve_outcome(w, outcomes)
        row = {
            "market": w.market, "index": w.index, "closed": w.closed,
            "arms": w.arms, "cells": w.cells, "steps": w.steps,
            "active": bool(w.fills),
            "fills": [(f.side, str(f.price), str(f.qty), f.role) for f in w.fills],
            "fills_by_side_role": dict(Counter((f.side, f.role) for f in w.fills)),
            "qty": {s: str(inv["qty"][s]) for s in SIDES},
            "matched": inv["matched"], "residual": inv["residual"],
            "residual_side": inv["residual_side"], "pair_cost": inv["pair_cost"],
            "fees_usd": w.fees_usd,
            "payoff_modelled": pay, "worst_modelled": min(pay.values()) if w.fills else Z,
            "seg_class": dict(w.seg_class), "binding": dict(w.binding),
            "outcome": outcome, "outcome_source": src,
            "venue_settlement_pnl": w.venue_settlement_pnl,
            "scenarios": [scenario(w, u, outcome, adv) for u in SCENARIOS_USD],
        }
        if outcome in SIDES and w.closed:
            row["settled"] = settled_split(inv, w.fees_usd, outcome)
        rows.append(row)
    for r in rows:
        r["fills_by_side_role"] = {f"{k[0]}:{k[1]}": v for k, v in r["fills_by_side_role"].items()}
    return {"adverse_charge_per_ct": adv, "adverse_n": n_adv, "windows": rows}


def aggregate(rows: list[dict], key) -> dict:
    agg = defaultdict(lambda: {"windows": 0, "active": 0, "settled_windows": 0,
                               "matched": Z, "residual": Z, "net": Z,
                               "venue_pnl": Z, "fills": 0,
                               "scen": defaultdict(lambda: {"net": Z, "worst": Z, "n": 0, "ne": 0})})
    for r in rows:
        a = agg[key(r)]
        a["windows"] += 1
        a["active"] += int(r["active"])
        a["fills"] += len(r["fills"])
        if "settled" in r:
            a["settled_windows"] += 1
            for k in ("matched", "residual", "net"):
                a[k] += r["settled"][k]
        if r["venue_settlement_pnl"] is not None:
            a["venue_pnl"] += r["venue_settlement_pnl"]
        for s in r["scenarios"]:
            sc = a["scen"][s["usd"]]
            sc["worst"] += s["worst"]
            sc["n"] += 1
            if "net" in s and "settled" in r:
                sc["net"] += s["net"]
            if s["label"] == "NOT EXECUTABLE-PROVEN":
                sc["ne"] += 1
    return agg


# ---------------------------------------------------------------- render
def _f(x, nd=4):
    if x is None:
        return "-"
    return f"{D(x):.{nd}f}"


def render_markdown(rep: dict, group_by: list[str]) -> str:
    rows = rep["windows"]
    L = ["# L5 BTC5m capacity report (generated, offline)", "",
         "Labels: MODELLED = arithmetic on logged fills/depth; SETTLED = fills applied to an outcome "
         "(source per window: SUPPLIED file, or LOGGED_UNVERIFIED own-oracle outcome from "
         "L5_BTC5M_SETTLE_RECON); venue_pnl = logged L5_BTC5M_MIDWINDOW_SETTLEMENT settlement_pnl. "
         "NOT EXECUTABLE-PROVEN = some quantity rests only on displayed depth.", "",
         f"Adverse-selection charge: {_f(rep['adverse_charge_per_ct'])} $/ct "
         f"(p75 of max(0, fill px - mid_at_fill) over {rep['adverse_n']} logged fills). "
         f"Depth haircut: {DEPTH_HAIRCUT} of displayed same-level queue.", "",
         "## Per window", "",
         "| window | idx | open_offset | cells OPEN/EXTEND/COMPLETE (A,B) | fills | UP qty | DOWN qty | matched | residual | pair cost | fees | worst MODELLED | outcome (src) | SETTLED matched | SETTLED residual | SETTLED net | venue_pnl | seg_class | binding |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        cells = " / ".join(f"{(r['cells'].get(k) or {}).get('A')},{(r['cells'].get(k) or {}).get('B')}" for k in ROLES)
        st = r.get("settled") or {}
        L.append(f"| {r['market'][-5:]}{'' if r['closed'] else ' (open)'} | {r['index']} | {r['arms'].get('open_offset_arm')} | {cells} | "
                 f"{len(r['fills'])} | {r['qty']['UP']} | {r['qty']['DOWN']} | {r['matched']} | {r['residual']}{(' ' + r['residual_side']) if r['residual_side'] else ''} | "
                 f"{_f(r['pair_cost'])} | {_f(r['fees_usd'])} | {_f(r['worst_modelled'])} | {r['outcome']} ({r['outcome_source']}) | "
                 f"{_f(st.get('matched'))} | {_f(st.get('residual'))} | {_f(st.get('net'))} | {_f(r['venue_settlement_pnl'])} | "
                 f"{dict(r['seg_class']) or '-'} | {dict(r['binding']) or '-'} |")
    L += ["", "## Fills by side / role / price (MODELLED from logged fills)", ""]
    for r in rows:
        if r["fills"]:
            L.append(f"- {r['market'][-5:]}: " + "; ".join(f"{s} {q}@{p} [{ro}]" for s, p, q, ro in r["fills"]))
    for g in group_by:
        if g.startswith("cell:"):
            key = lambda r, g=g: str((r["cells"].get(g[5:].split(".")[0]) or {}).get(g.split(".")[1]))
        elif g == "ALL":
            key = lambda r: "ALL"
        else:
            key = lambda r, g=g: str(r["arms"].get(g))
        agg = aggregate(rows, key)
        L += ["", f"## Per arm: {g} (inactive windows count as zero)", "",
              "| arm | windows | active | fills | settled windows | SETTLED matched | SETTLED residual | SETTLED net | venue_pnl |",
              "|---|---|---|---|---|---|---|---|---|"]
        for k, a in sorted(agg.items()):
            L.append(f"| {k} | {a['windows']} | {a['active']} | {a['fills']} | {a['settled_windows']} | {_f(a['matched'])} | "
                     f"{_f(a['residual'])} | {_f(a['net'])} | {_f(a['venue_pnl'])} |")
        L += ["", "Order-size scenarios (sum over windows): SETTLED-arithmetic net with adverse charge on display-only qty; worst = sum of per-window worst-case payoff.", "",
              "| arm | $/order | net | marginal net vs observed | worst (downside) | windows w/ NOT EXECUTABLE-PROVEN qty |", "|---|---|---|---|---|---|"]
        for k, a in sorted(agg.items()):
            for u, sc in sorted(a["scen"].items()):
                L.append(f"| {k} | {u} | {_f(sc['net'])} | {_f(sc['net'] - a['net'])} | {_f(sc['worst'])} | {sc['ne']}/{sc['n']} |")
    L += ["", "## Binding limit vs liquidity per scenario (count of active windows)", "",
          "| $/order | binding counts |", "|---|---|"]
    for u in SCENARIOS_USD:
        c = Counter()
        for r in rows:
            if r["active"]:
                for s in r["scenarios"]:
                    if s["usd"] == u:
                        c.update(s["binding"])
        L.append(f"| {u} | {dict(c)} |")
    return "\n".join(L) + "\n"
