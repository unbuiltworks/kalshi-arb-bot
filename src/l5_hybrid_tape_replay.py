"""Causal replay of a recorded sports tape through the shared payoff engine.

Input: src/pmus_sports_tape.py JSON lines (one or more files / dirs):
  {"k":"book","t":..,"slug":..,"bids":[top levels],"asks":[...]}
  {"k":"ev","t":..,"kind":"FILL","slug":..,"side":..,"px":..,"qty":..,
   "action":"SELL"?}
Optional settlements JSON {slug: "YES"|"NO"} used ONLY to score outcomes
after the walk (never read during it).

CAUSAL. Records are walked in time order. Every evaluation sees only the
latest book at or before its own timestamp and the fills already walked.
Evaluations fire on the market's own events through the same debounce as
the live hook (src/l5_hybrid_shadow.Trigger) and, forced, on each FILL.

LABELS. ACTUAL = a recorded historical fill. HYPOTHETICAL_EXECUTABLE = a
fill the hybrid's chosen TAKER alternative could have obtained from the
visible depth at that time (capped by it). Maker choices are counted as
decisions only (no fill is ever inferred for a resting order). The two
are summarised separately and a hypothetical fill is never realised.
Offline, no network, no orders. CLI: analysis/l5/hybrid/replay_sports_tape.py
(the engine's optional boot replay, src/l5_hybrid_boot_replay.py, uses this
module; no code ships from analysis/).
"""
from __future__ import annotations

import json
import statistics
import time
from collections import Counter, defaultdict
from decimal import Decimal as D
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

from src import l5_hybrid_shadow as HS
from src import pmus_l5_payoff as PO

ACTUAL = "ACTUAL"
HYPO = "HYPOTHETICAL_EXECUTABLE"


def _num(v: Any) -> Optional[D]:
    if isinstance(v, Mapping):
        v = v.get("value", v.get("px", v.get("price")))
    try:
        return D(str(v)) if v is not None else None
    except Exception:                                     # noqa: BLE001
        return None


def level(row: Any):
    """(px, qty) from a served level: [px, qty] or {px|price, qty|size}."""
    if isinstance(row, (list, tuple)) and len(row) >= 2:
        return _num(row[0]), _num(row[1]) or D(0)
    if isinstance(row, Mapping):
        px = _num(row.get("px", row.get("price")))
        q = _num(row.get("qty", row.get("size", row.get("quantity"))))
        return px, q or D(0)
    return None, D(0)


def read_records(paths: Iterable[str]) -> List[Dict[str, Any]]:
    files: List[Path] = []
    for p in paths:
        pp = Path(p)
        files += sorted(pp.glob("*.jsonl*")) if pp.is_dir() else [pp]
    out = []
    for f in files:
        with open(f) as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("t") is not None:
                    out.append(r)
    out.sort(key=lambda r: float(r["t"]))         # stable: ties keep order
    return out


def replay(records: Iterable[Mapping[str, Any]],
           settlements: Optional[Mapping[str, str]] = None,
           cfg: Optional[Mapping[str, D]] = None,
           grow_qty: Any = 1, pair_cap: Any = None,
           sizing: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    cfg = dict(HS.config({}), **(cfg or {}))
    trig = HS.Trigger(cfg)
    books: Dict[str, Dict[str, Any]] = {}
    pos: Dict[str, Dict[str, D]] = defaultdict(lambda: {"YES": D(0),
                                                        "NO": D(0)})
    cost: Dict[str, Dict[str, D]] = defaultdict(lambda: {"YES": D(0),
                                                         "NO": D(0)})
    decisions: List[Dict[str, Any]] = []
    lat: List[float] = []
    actual_fills: List[Dict[str, Any]] = []
    hypo: Dict[str, Dict[str, Any]] = {}
    causes = Counter()
    chosen = Counter()
    t_loop = 0.0
    seen = 0

    def evaluate(slug, t, forced=None):
        nonlocal t_loop
        t0 = time.perf_counter()
        bk = books.get(slug) or {}
        snap = {"bid": bk.get("bid"), "ask": bk.get("ask"),
                "bid_qty": bk.get("bid_qty"), "ask_qty": bk.get("ask_qty"),
                "game_state": bk.get("game_state"),
                "reward": bk.get("reward"),
                "inv": (str(pos[slug]["YES"]), str(pos[slug]["NO"]))}
        cs = trig.check(slug, float(t), snap, forced=forced)
        if cs:
            e0 = time.perf_counter()
            # the SAME input path as the live hook (top of book + top
            # depth, own orders none, sizing from the replay's settings)
            rec = HS.evaluate_market(
                pos[slug], cost[slug],
                bbo={"bid": bk.get("bid"), "ask": bk.get("ask")},
                depth=({"bid_qty": bk.get("bid_qty"),
                        "ask_qty": bk.get("ask_qty")}
                       if bk.get("bid_qty") is not None else None),
                orders={}, markouts=(), sizing=sizing or {
                    "base_qty": _num(grow_qty), "caps": []},
                pair_cap=pair_cap, cause=cs, slug=slug, cfg=cfg)
            lat.append((time.perf_counter() - e0) * 1000)
            rec["t"] = t
            for c in cs:
                causes[c] += 1
            chosen[rec["chosen"]] += 1
            decisions.append(rec)
            # HYPOTHETICAL_EXECUTABLE: only a chosen TAKER alternative,
            # only up to the visible depth, first one per market
            alt = next(a for a in rec["alternatives"]
                       if a["alternative"] == rec["chosen"])
            if rec["chosen"] in ("TAKER_COMPLETE", "SELL") and \
                    slug not in hypo:
                hp, hc = PO._apply(pos[slug], cost[slug], alt["side"],
                                   alt["order_action"],
                                   [(D(p), D(q)) for p, q in
                                    alt["fills_full"]],
                                   D(str(alt["fee_gross_full"])))
                hypo[slug] = {"label": HYPO, "t": t, "alt": rec["chosen"],
                              "pos": hp, "cost": hc,
                              "fills": alt["fills_full"],
                              "fee": alt["fee_gross_full"]}
        t_loop += (time.perf_counter() - t0) * 1000

    seeded: Dict[str, Any] = {}
    filled = set()

    def seed(sl, p_, c_):
        # starting inventory from the FIRST heartbeat / pos record, only
        # before that market's first recorded fill
        if sl in seeded or sl in filled or not isinstance(p_, Mapping):
            return
        for s_ in PO.SIDES:
            pos[sl][s_] = _num(p_.get(s_)) or D(0)
            cost[sl][s_] = _num((c_ or {}).get(s_)) or D(0) \
                if isinstance(c_, Mapping) else D(0)
        seeded[sl] = {s_: str(pos[sl][s_]) for s_ in PO.SIDES}

    for r in records:
        seen += 1
        if r.get("k") == "ev" and r.get("kind") in ("heartbeat", "pos",
                                                    "position"):
            if r.get("slug") and isinstance(r.get("pos"), Mapping):
                seed(r["slug"], r["pos"], r.get("cost"))
            for sl, m_ in (r.get("markets") or {}).items() \
                    if isinstance(r.get("markets"), Mapping) else ():
                if isinstance(m_, Mapping):
                    seed(sl, m_.get("pos"), m_.get("cost"))
            continue
        slug = r.get("slug")
        if not slug:
            continue
        if r.get("k") == "book":
            bids = [level(x) for x in r.get("bids") or []]
            asks = [level(x) for x in r.get("asks") or []]
            bids = [x for x in bids if x[0] is not None]
            asks = [x for x in asks if x[0] is not None]
            prev = books.get(slug, {})
            books[slug] = {
                "bids": bids, "asks": asks,
                "bid": bids[0][0] if bids else None,
                "ask": asks[0][0] if asks else None,
                "bid_qty": bids[0][1] if bids else None,
                "ask_qty": asks[0][1] if asks else None,
                "game_state": r.get("game_state", prev.get("game_state")),
                "reward": r.get("reward", prev.get("reward"))}
            evaluate(slug, r["t"])
        elif r.get("k") == "ev" and r.get("kind") == "FILL":
            side = str(r.get("side")).upper()
            px, q = _num(r.get("px")), _num(r.get("qty"))
            if side not in PO.SIDES or px is None or not q:
                continue
            filled.add(slug)
            sign = D(-1) if str(r.get("action")).upper() == "SELL" else D(1)
            pos[slug][side] += sign * q
            cost[slug][side] += sign * q * px
            actual_fills.append({"label": ACTUAL, "t": r["t"], "slug": slug,
                                 "side": side, "px": px, "qty": q,
                                 "action": "SELL" if sign < 0 else "BUY"})
            evaluate(slug, r["t"], forced="fill")
        elif r.get("k") == "ev" and r.get("kind") in ("game_state", "reward"):
            bk = books.setdefault(slug, {})
            bk[r["kind"]] = r.get("value")
            evaluate(slug, r["t"])

    # ---- scoring AFTER the walk (settlement is outcome only)
    settle = settlements or {}
    per = {}
    for slug in set(pos) | set(hypo):
        row = {"actual": {"label": ACTUAL,
                          "pos": {s: str(v) for s, v in pos[slug].items()},
                          "floor": str(PO.settlement_floor(pos[slug],
                                                           cost[slug]))}}
        w = settle.get(slug)
        if w in PO.SIDES:
            row["actual"]["settled_pnl"] = str(
                PO.outcomes(pos[slug], cost[slug])[w])
        if slug in hypo:
            h = hypo[slug]
            row["hypothetical"] = {
                "label": HYPO, "alt": h["alt"], "fills": h["fills"],
                "fee": str(h["fee"]),
                "floor": str(PO.settlement_floor(h["pos"], h["cost"])),
                "note": "position as at the decision plus the executable "
                        "fill; later ACTUAL fills not added"}
            if w in PO.SIDES:
                row["hypothetical"]["settled_pnl_if_executed"] = str(
                    PO.outcomes(h["pos"], h["cost"])[w])
        per[slug] = row

    def pct(xs, q):
        if not xs:
            return None
        xs = sorted(xs)
        return round(xs[min(len(xs) - 1, int(q * len(xs)))], 3)
    act_total = sum((D(v["actual"]["settled_pnl"]) for v in per.values()
                     if "settled_pnl" in v["actual"]), D(0))
    hyp_total = sum((D(v["hypothetical"]["settled_pnl_if_executed"])
                     for v in per.values() if "hypothetical" in v and
                     "settled_pnl_if_executed" in v["hypothetical"]), D(0))
    return {
        "records": seen, "evaluations": len(decisions),
        "suppressed_by_debounce": trig.suppressed,
        "causes": dict(causes), "chosen": dict(chosen),
        "actual_fills": len(actual_fills), "seeded_inventory": seeded,
        "markets_seen": len(set(pos) | set(books)),
        "markets_with_nonzero_position": sum(
            1 for v in pos.values() if any(x != 0 for x in v.values())),
        "latency_ms": {"p50": pct(lat, 0.5), "p99": pct(lat, 0.99),
                       "max": round(max(lat), 3) if lat else None,
                       "total_loop_overhead_ms": round(t_loop, 3)},
        "ACTUAL": {"settled_pnl_total": str(act_total),
                   "markets": sum(1 for v in per.values()
                                  if "settled_pnl" in v["actual"])},
        HYPO: {"settled_pnl_total_if_executed": str(hyp_total),
               "markets": sum(1 for v in per.values()
                              if "hypothetical" in v),
               "note": "never realised; not added to ACTUAL"},
        "markets": per, "decisions": decisions,
    }
