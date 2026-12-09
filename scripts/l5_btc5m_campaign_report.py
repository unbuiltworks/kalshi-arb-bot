#!/usr/bin/env python3
"""Post-campaign report for a bounded BTC5m campaign. OFFLINE, read-only.

Reads the lane's OWN log lines (`KIND {json}` as written by
`l5_btc5m_runner.emit`, with any platform prefix before KIND ignored), or a
JSONL journal of `{"kind": ..., ...}` rows, and reports per window:

  * matched vs residual P&L (from the SESSION_REPORT `settlement` block:
    matched_qty * (1 - pair_cost) is the matched leg; the rest of
    settlement_pnl is residual);
  * venue fees, SEPARATE, and settled_net_usd as the lane computed it;
  * taker economics (orders not sent post-only, and `recovery_by_kind`);
  * floor (WINDOW_ECONOMICS floor_peak / floor_final);
  * missed fills: placed orders that ended with no fill, decisions not
    sent, refusals and blocks by reason;
  * losing windows with a cause.

Rewards and rebates are NOT in these logs. They are reported only from an
optional `--credits` JSON file ({market: {"rewards_usd":..,
"rebates_usd":..}}) built from source-accounted venue credits, and are
never folded into trading P&L.

Labels: settled_net_usd is settlement arithmetic on confirmed fills minus
venue commission; it is REALIZED only once the venue credits redemption.

Usage:
  python scripts/l5_btc5m_campaign_report.py LOG [LOG...] \
      [--campaign-id ID] [--credits credits.json] [--json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal as D, InvalidOperation
from typing import Any, Dict, Iterable, Optional

KINDS = ("L5_BTC5M_SESSION_REPORT", "L5_BTC5M_WINDOW_ECONOMICS",
         "L5_BTC5M_STEP", "L5_BTC5M_CAMPAIGN_ENDED",
         "L5_BTC5M_CAMPAIGN_STOPPED", "L5_BTC5M_WINDOW_SKIPPED",
         "L5_BTC5M_EFFECTIVE_CONFIG")
_LINE = re.compile(r"(L5_BTC5M_[A-Z0-9_]+) (\{.*\})\s*$")


def _d(v: Any) -> Optional[D]:
    if v is None or isinstance(v, bool):
        return None
    try:
        return D(str(v))
    except (InvalidOperation, ValueError):
        return None


def _s(v: Optional[D]) -> Optional[str]:
    return None if v is None else str(v.quantize(D("0.0001")))


def read_events(lines: Iterable[str]):
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if ln.startswith("{"):
            try:
                row = json.loads(ln)
            except ValueError:
                continue
            k = row.get("kind") if isinstance(row, dict) else None
            if k in KINDS:
                yield k, row
            continue
        m = _LINE.search(ln)
        if m and m.group(1) in KINDS:
            try:
                yield m.group(1), json.loads(m.group(2))
            except ValueError:
                continue


def window_row(market: str, sess: Optional[dict], econ: Optional[dict],
               steps: list, credits: Optional[dict]) -> Dict[str, Any]:
    r: Dict[str, Any] = {"market": market}
    st = (sess or {}).get("settlement") or {}
    pnl = _d(st.get("settlement_pnl"))
    mq, pc = _d(st.get("matched_qty")) or D(0), _d(st.get("pair_cost"))
    matched = mq * (D(1) - pc) if (mq and pc is not None) else D(0)
    residual = None if pnl is None else pnl - matched
    fees = _d(((sess or {}).get("venue_fees") or {}).get("total_usd"))
    orders = ((sess or {}).get("orders") or {}).get("orders") or []
    taker = [o for o in orders if o.get("sent_post_only") is False
             and (_d(o.get("filled_qty")) or 0) > 0]
    unfilled = [o for o in orders if o.get("venue_order_id")
                and (_d(o.get("filled_qty")) or 0) == 0]
    refused, blocked = Counter(), Counter((econ or {}).get("blocked") or {})
    would = 0
    for s in steps:
        refused.update(x for x in (s.get("refused") or []) if x)
        would += int(s.get("would_submit_not_sent") or 0)
    r.update({
        "settled": bool(st.get("settled", pnl is not None)),
        "up_won": st.get("up_won"),
        "matched_qty": str(mq), "pair_cost": None if pc is None else str(pc),
        "residual_side": st.get("residual_side"),
        "residual_qty": st.get("residual_qty"),
        "matched_pnl_usd": _s(matched),
        "residual_pnl_usd": _s(residual),
        "settlement_pnl_usd": _s(pnl),
        "venue_fees_usd": _s(fees),
        "settled_net_usd": (sess or {}).get("settled_net_usd"),
        "provisional": st.get("provisional"),
        "taker": {"filled_orders": len(taker),
                  "qty": str(sum((_d(o.get("filled_qty")) or D(0)
                                  for o in taker), D(0))),
                  "fees_usd": _s(sum((_d(o.get("venue_fees")) or D(0)
                                      for o in taker), D(0))),
                  "recovery_by_kind": (sess or {}).get("recovery_by_kind")},
        "floor_peak_usd": (econ or {}).get("floor_peak"),
        "floor_final_usd": (econ or {}).get("floor_final"),
        "one_sided_s": (econ or {}).get("one_sided_s"),
        "missed": {"placed_unfilled": len(unfilled),
                   "would_submit_not_sent": would,
                   "refused": dict(refused), "blocked": dict(blocked)},
        "credits": (credits or {}).get(market) or {
            "rewards_usd": None, "rebates_usd": None,
            "note": "not in logs; source-account separately"},
    })
    net = _d(r["settled_net_usd"])
    if net is not None and net < 0:
        cause = []
        if residual is not None and residual < 0:
            cause.append("RESIDUAL_LOST")
        if pc is not None and pc >= 1:
            cause.append("PAIR_COST_AT_OR_ABOVE_1")
        if fees and pnl is not None and pnl >= 0:
            cause.append("FEES_EXCEED_GROSS")
        if taker:
            cause.append("TAKER_FILLS")
        r["loss_cause"] = cause or ["UNATTRIBUTED"]
    return r


def build(events, campaign_id: Optional[str] = None,
          credits: Optional[dict] = None) -> Dict[str, Any]:
    sess, econ, steps = {}, {}, defaultdict(list)
    meta = {"ended": [], "stopped": [], "skipped": [], "config": None}
    for kind, doc in events:
        m = doc.get("market")
        if kind == "L5_BTC5M_SESSION_REPORT" and m:
            sess[m] = doc
        elif kind == "L5_BTC5M_WINDOW_ECONOMICS" and m:
            if campaign_id is None or doc.get("campaign_id") == campaign_id:
                econ[m] = doc
        elif kind == "L5_BTC5M_STEP" and m:
            steps[m].append(doc)
        elif kind == "L5_BTC5M_CAMPAIGN_ENDED":
            meta["ended"].append(doc)
        elif kind == "L5_BTC5M_CAMPAIGN_STOPPED":
            meta["stopped"].append(doc)
        elif kind == "L5_BTC5M_WINDOW_SKIPPED":
            meta["skipped"].append(doc)
        elif kind == "L5_BTC5M_EFFECTIVE_CONFIG" and meta["config"] is None:
            meta["config"] = doc
    markets = sorted(econ) if campaign_id else sorted(set(sess) | set(econ))
    rows = [window_row(m, sess.get(m), econ.get(m), steps.get(m, []),
                       credits) for m in markets]

    def tot(k):
        return _s(sum((_d(r[k]) or D(0) for r in rows), D(0)))

    floors = [_d(r["floor_final_usd"]) for r in rows
              if r["floor_final_usd"] is not None]
    rew = [_d((r["credits"] or {}).get("rewards_usd")) for r in rows]
    reb = [_d((r["credits"] or {}).get("rebates_usd")) for r in rows]
    return {
        "campaign_id": campaign_id, "windows": len(rows),
        "settled_windows": sum(1 for r in rows if r["settled"]),
        "totals": {
            "matched_pnl_usd": tot("matched_pnl_usd"),
            "residual_pnl_usd": tot("residual_pnl_usd"),
            "settlement_pnl_usd": tot("settlement_pnl_usd"),
            "venue_fees_usd": tot("venue_fees_usd"),
            "settled_net_usd": tot("settled_net_usd"),
            "rewards_usd_confirmed": (None if all(x is None for x in rew)
                                      else _s(sum(x or D(0) for x in rew))),
            "rebates_usd_confirmed": (None if all(x is None for x in reb)
                                      else _s(sum(x or D(0) for x in reb))),
            "taker_filled_orders": sum(r["taker"]["filled_orders"]
                                       for r in rows),
            "worst_floor_final_usd": _s(min(floors)) if floors else None,
            "placed_unfilled": sum(r["missed"]["placed_unfilled"]
                                   for r in rows),
        },
        "losing_windows": [{"market": r["market"],
                            "settled_net_usd": r["settled_net_usd"],
                            "cause": r["loss_cause"]}
                           for r in rows if "loss_cause" in r],
        "per_window": rows,
        "campaign_events": meta,
        "labels": ("settled_net_usd = settlement arithmetic on confirmed "
                   "fills minus venue commission; REALIZED only once the "
                   "venue credits redemption. Rewards/rebates only from "
                   "--credits, never in trading P&L. Matched leg = "
                   "matched_qty*(1-pair_cost) before fees; residual = "
                   "settlement_pnl - matched."),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--campaign-id")
    ap.add_argument("--credits")
    a = ap.parse_args(argv)
    credits = None
    if a.credits:
        with open(a.credits) as fh:
            credits = json.load(fh)

    def lines():
        for p in a.logs:
            with (sys.stdin if p == "-" else open(p)) as fh:
                yield from fh

    print(json.dumps(build(read_events(lines()), a.campaign_id, credits),
                     indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
