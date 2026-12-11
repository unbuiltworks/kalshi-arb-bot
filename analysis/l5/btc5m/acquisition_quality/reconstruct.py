"""Offline per-order reconstruction for the 21:10Z BTC5m campaign (NO ORDERS, NO NETWORK).

Input: lane log text (``L5_BTC5M_* {json}`` lines). Output: JSON + a markdown
table per order (placed, filled or cancelled).  Order ids are used only as
join keys in memory and are never written out.

Side mids are derived from the UP-leg book in ``depth_at_decision``:
UP mid = (bid+ask)/2, DOWN mid = 1 - UP mid.  Steps are ~5.4 s apart, so
"mid after" is the next STEP, not a tick-level markout (MODELLED).
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "src"))
from l5_btc5m_capacity_report import iter_records, load_lines, _role_for  # noqa: E402

CAMPAIGN = "btc5m-integ24-20261211-2110z"


def _mid(step, side):
    d = step.get("depth_at_decision") or {}
    if d.get("bid") is None or d.get("ask") is None:
        return None
    m = (D(d["bid"]) + D(d["ask"])) / 2
    return m if side == "UP" else 1 - m


def _ask(step, side):
    """Best price at which a maker BUY on `side` could be lifted (= that side's ask)."""
    d = step.get("depth_at_decision") or {}
    if d.get("bid") is None or d.get("ask") is None:
        return None
    return D(d["ask"]) if side == "UP" else 1 - D(d["bid"])


def reconstruct(records, campaign=CAMPAIGN):
    steps = defaultdict(list)
    outcome = {}
    for lab, r in records:
        m = r.get("market")
        if lab == "L5_BTC5M_STEP" and m:
            if (r.get("campaign_loss") or {}).get("campaign_id") not in (campaign, None):
                continue
            steps[m].append(r)
        elif lab == "L5_BTC5M_SETTLE_RECON" and m:
            outcome[m] = r.get("outcome_venue") or r.get("outcome_own")
    out = {}
    for m, ss in sorted(steps.items()):
        if not any((s.get("campaign_loss") or {}).get("campaign_id") == campaign for s in ss):
            continue
        orders = {}
        held = {"UP": D(0), "DOWN": D(0)}
        for i, s in enumerate(ss):
            t = s.get("t_in_window_s") or 0
            ae = s.get("accumulation_eval") or {}
            ac = s.get("adaptive_completion") or {}
            sr = (s.get("sizing") or {}).get("side_refusals") or {}
            comp = (s.get("sizing") or {}).get("completion") or {}
            for p in s.get("placed") or []:
                side, px, qty = p[0], D(str(p[1])), D(str(p[2]))
                oid = p[3] if len(p) > 3 else f"anon{i}{side}{px}"
                opp = next((o for o in (s.get("opp_sizing") or {}).get("orders") or []
                            if o.get("side") == side and D(str(o.get("price"))) == px), {})
                me = next((o for o in (s.get("maker_exec") or {}).get("orders") or []
                           if o.get("side") == side), {})
                orders[oid] = dict(
                    side=side, px=px, qty=qty, role=_role_for(s, side, px), t_place=t,
                    held_before=dict(held), mid_place=_mid(s, side),
                    seg_class=opp.get("seg_class"), binding=opp.get("binding"),
                    fixed_qty=opp.get("fixed_qty"), mult=opp.get("mult"), opp_why=opp.get("why"),
                    me_act=me.get("act"), me_why=me.get("why"),
                    ae_why=ae.get("why"), ac_why=ac.get("why"), side_refusals=dict(sr),
                    comp_cap_price=(comp.get("maker") or {}).get("cap_price"),
                    filled=D(0), t_fill=None, mid_fill_step=None, mid_prev=None,
                    mid_next=None, cancelled=False, step_i=i)
            for f in s.get("fills") or []:
                side, qty, px = f[0], D(str(f[1])), D(str(f[2]))
                oid = f[3] if len(f) > 3 else None
                o = orders.get(oid)
                if o is None:
                    o = next((x for x in orders.values() if x["side"] == side and x["px"] == px), None)
                held[side] += qty
                if o is None:
                    continue
                o["filled"] += qty
                o["t_fill"] = t
                o["mid_prev"] = _mid(ss[i - 1], side) if i else None
                o["mid_fill_step"] = _mid(s, side)
                nxt = next((x for x in ss[i + 1:i + 3] if _mid(x, side) is not None), None)
                o["mid_next"] = _mid(nxt, side) if nxt else None
                ev = next((e for e in s.get("winwin_lifecycle") or []
                           if e.get("event") == "FILL" and D(str(e.get("price"))) == px), None)
                if ev:
                    o["ww_mid_at_fill"] = ev.get("mid_at_fill")
                    o["ww_quote_age_s"] = ev.get("quote_age_s")
            for oid in s.get("cancelled") or []:
                if oid in orders:
                    orders[oid]["cancelled"] = True
        # completion reachability: after each fill, best ask on the other side later in window
        rows = []
        for o in orders.values():
            other = "DOWN" if o["side"] == "UP" else "UP"
            later = [_ask(x, other) for x in ss[o["step_i"]:]]
            later = [x for x in later if x is not None]
            o["other_min_ask_after"] = min(later) if later else None
            lastmid = next((_mid(x, o["side"]) for x in reversed(ss) if _mid(x, o["side"]) is not None), None)
            o["mid_last"] = lastmid
            o["adverse_next"] = (o["mid_next"] - o["px"]) if (o["filled"] and o["mid_next"] is not None) else None
            o.pop("step_i")
            rows.append(o)
        out[m] = dict(outcome=outcome.get(m), orders=rows, final_held=held)
    return out


def _s(x):
    if x is None:
        return "-"
    if isinstance(x, D):
        return f"{x:.3f}" if x != x.to_integral() or abs(x) < 10 else str(x)
    return str(x)


def render(out):
    lines = ["| window | t | side | role | px | qty | fixed→qty (seg) | filled | t_fill | side mid prev/fill-step/next | mid_last | other-side min ask after | cap_price | refusal (own side) | AE why | AC why | maker_exec |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for m, w in out.items():
        for o in sorted(w["orders"], key=lambda r: r["t_place"]):
            seg = f"{o['fixed_qty']}→{o['qty']} ({o['seg_class']},{o['binding']})" if o["fixed_qty"] else "-"
            lines.append("| " + " | ".join([
                m[-5:], f"{o['t_place']:.0f}", o["side"], o["role"], _s(o["px"]), _s(o["qty"]), seg,
                _s(o["filled"]) if o["filled"] else ("cancelled" if o["cancelled"] else "unfilled"),
                f"{o['t_fill']:.0f}" if o["t_fill"] else "-",
                "/".join(_s(o[k]) for k in ("mid_prev", "mid_fill_step", "mid_next")),
                _s(o["mid_last"]), _s(o["other_min_ask_after"]), _s(o["comp_cap_price"]),
                _s(o["side_refusals"].get(o["side"])), _s(o["ae_why"]), _s(o["ac_why"]),
                f"{o['me_act']}:{o['me_why']}" if o["me_act"] else "-"]) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    recs = []
    for p in sys.argv[1:]:
        recs += list(iter_records(load_lines(Path(p).read_text())))
    res = reconstruct(recs)
    print(render(res))
