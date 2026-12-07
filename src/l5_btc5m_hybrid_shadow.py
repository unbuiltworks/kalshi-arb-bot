"""BTC5m adapter for the shared L5 hybrid shadow engine (logging only).

WHAT. At the one place the BTC5m straddle controller decides -- right
after `C.decide` in `Btc5mExecutor.step` (src/l5_btc5m_execution.py), which
runs once per book update and is also the first pass after any fill the
step's poll found -- this adapter maps the executor's IN-MEMORY state into
`src/l5_hybrid_shadow.evaluate_market` (the engine the sports lane uses,
unchanged maths: src/pmus_l5_payoff + src/pmus_fees) and returns ONE
record the step report carries under `hybrid_shadow`.

SHADOW ONLY, DEFAULT OFF. `L5_BTC5M_HYBRID_SHADOW` unset (or anything but
1/ON/TRUE) -> `shadow_step` returns None and the executor adds nothing to
its report: byte-identical behaviour. Set, the record is attached to the
report and NOTHING reads it back: no order is placed, cancelled or sized
from it. This module imports no transport, venue or order module (an AST
test pins it) and makes no network call (a test patches socket / urllib /
httpx to raise).

MAPPING. UP = engine YES, DOWN = engine NO. The step book is YES(UP)-
quoted (bid/ask of UP); DOWN's book is derived as 1 - px with the same
sizes (the engine's `book_from_yes`).

FEES. Crypto taker coefficient, in this order of authority:
  1. the venue's own per-market `feeCoefficient` carried on the step book
     (`fee_coefficient`, src/l5_btc5m_runner.step_book -> VC.BOOK_FEE);
  2. `L5_BTC5M_TAKER_FEE_COEF_FLOOR` when set (execution.taker_fee_coef_
     floor, accepted 0.095..0.25);
  3. 0.11 -- the conservative floor the executor itself charges a filled
     crossing order (src/l5_btc5m_execution.py `fees_paid`, "floor 0.11";
     live market objects quoted 0.11 on 2026-12-03 against the schedule's
     Tier-1 0.095, src/pmus_fees.py docstring / controller Params
     `taker_fee_coef` 0.095).
The higher of (1) and (2) is used when both exist: it can only make a taker
alternative look worse. Maker fee 0, no maker rebate (account below maker
Tier 1, src/pmus_fees.py). Banker's rounding per fill (pmus_fees.
taker_fee_order).

REWARDS: none. No liquidity-reward programme is verified for BTC5m, so
`reward_verified` is False and every reward term is exactly 0.

ALTERNATIVES. The engine's rows are classified into the BTC taxonomy in
`btc_alternatives`; EVERY class carries either engine rows (each with
admissible / rejection) or a named reason it was not applicable.
"""
from __future__ import annotations

import os
from decimal import Decimal as D
from typing import Any, Dict, Iterable, List, Mapping, Optional

from src import l5_hybrid_shadow as HS

FLAG_ENV = "L5_BTC5M_HYBRID_SHADOW"
KIND = "L5_BTC5M_HYBRID_SHADOW"
UP, DOWN = "UP", "DOWN"
TO_ENGINE = {UP: "YES", DOWN: "NO"}
FROM_ENGINE = {"YES": UP, "NO": DOWN}
FEE_FLOOR_DEFAULT = D("0.11")
WINDOW_S_DEFAULT = 300.0

CLASSES = ("MAKER_INITIATION_UP", "MAKER_INITIATION_DOWN",
           "TAKER_INITIATION", "BOTH_SIDED_OPEN", "SAME_SIDE_ACCUMULATION",
           "MAKER_REPLENISHMENT", "MAKER_COMPLETION", "TAKER_COMPLETION",
           "REDUCTION_SELL", "HOLD", "LOCK_AND_GROW")


def enabled(env: Mapping[str, str] = os.environ) -> bool:
    return str(env.get(FLAG_ENV, "")).strip().lower() in ("1", "on", "true")


def _d(v: Any) -> Optional[D]:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = D(str(v))
    except Exception:                                     # noqa: BLE001
        return None
    return x if x.is_finite() else None


def fee_theta(book: Mapping[str, Any], env: Mapping[str, str] = os.environ
              ) -> Dict[str, Any]:
    venue = _d((book or {}).get("fee_coefficient"))
    if venue is not None and not (D("0") < venue < D("1")):
        venue = None
    floor = _d(env.get("L5_BTC5M_TAKER_FEE_COEF_FLOOR"))
    if floor is not None and not (D("0.095") <= floor <= D("0.25")):
        floor = None
    got = [x for x in (venue, floor) if x is not None]
    if got:
        th = max(got)
        src = "venue_feeCoefficient" if th == venue else "env_coef_floor"
    else:
        th, src = FEE_FLOOR_DEFAULT, "executor_floor_0.11"
    return {"theta": th, "source": src, "venue": venue, "env_floor": floor}


def _classify(name: str, held: Mapping[str, D], locked: bool) -> str:
    if name == "HOLD":
        return "HOLD"
    if name == "OPEN_PAIR":
        return "BOTH_SIDED_OPEN"
    if name.startswith("TAKER_ENTER_"):
        return "TAKER_INITIATION"
    if name == "MAKER_COMPLETE":
        return "MAKER_COMPLETION"
    if name == "TAKER_COMPLETE":
        return "TAKER_COMPLETION"
    if name == "SELL":
        return "REDUCTION_SELL"
    if name == "GROW_LOCKED":
        return "LOCK_AND_GROW"
    if name == "GROW_ASYMMETRIC":
        return "MAKER_REPLENISHMENT"
    if name in ("ENTER_YES", "ENTER_NO"):
        s = name[6:]
        o = "NO" if s == "YES" else "YES"
        if held[s] == 0 and held[o] == 0:
            return "MAKER_INITIATION_%s" % FROM_ENGINE[s]
        if held[s] >= held[o]:
            return "SAME_SIDE_ACCUMULATION"
        return "LOCK_AND_GROW" if locked else "MAKER_REPLENISHMENT"
    return "OTHER"


def _not_applicable(cls: str, held: Mapping[str, D], locked: bool,
                    deficit: Optional[str]) -> str:
    flat = held["YES"] == 0 and held["NO"] == 0
    if cls.startswith("MAKER_INITIATION"):
        return "not_applicable:holding_inventory"
    if cls == "SAME_SIDE_ACCUMULATION":
        return "not_applicable:flat" if flat else \
            "not_applicable:no_heavy_side_entry"
    if cls in ("MAKER_REPLENISHMENT",):
        return "not_applicable:flat" if flat else (
            "not_applicable:locked_see_LOCK_AND_GROW" if locked
            else "not_applicable:no_short_side")
    if cls == "LOCK_AND_GROW":
        return "not_applicable:flat" if flat else \
            "not_applicable:position_not_locked"
    if cls in ("MAKER_COMPLETION", "TAKER_COMPLETION", "REDUCTION_SELL"):
        return "not_applicable:no_deficit" if deficit is None else \
            "not_considered"
    return "not_considered"


def classify(rec: Mapping[str, Any], held: Mapping[str, D]
             ) -> Dict[str, Dict[str, Any]]:
    """{class: {"rows": [...], "reason": str|None}} for EVERY class."""
    locked = bool(rec.get("locked"))
    out: Dict[str, Dict[str, Any]] = {c: {"rows": [], "reason": None}
                                      for c in CLASSES}
    for a in rec.get("alternatives") or ():
        c = _classify(a["alternative"], held, locked)
        if c in out:
            out[c]["rows"].append({
                "alternative": a["alternative"], "considered": True,
                "admissible": a.get("admissible"),
                "rejection": a.get("rejection"),
                "chosen": a["alternative"] == rec.get("chosen")})
    for s in rec.get("not_considered") or ():
        c = _classify(s["alternative"], held, locked)
        if c in out:
            out[c]["rows"].append({
                "alternative": s["alternative"], "considered": False,
                "admissible": False, "rejection": s.get("rejection"),
                "chosen": False})
    for c, v in out.items():
        if not v["rows"]:
            v["reason"] = _not_applicable(c, held, locked,
                                          rec.get("deficit_side"))
    return out


def _sizing(params: Any, book: Mapping[str, Any], inv: Mapping[str, Any],
            resting: Iterable[Mapping[str, Any]],
            exposure_ceiling_usd: Any, loss_room_usd: Any
            ) -> Dict[str, Any]:
    """The controller's own clip and caps, from memory only."""
    bid, ask = _d(book.get("bid")), _d(book.get("ask"))
    min_q = _d(getattr(params, "min_qty", None)) or D("0.01")
    clip_sh = _d(getattr(params, "clip_shares", None))
    clip_usd = _d(getattr(params, "clip_usd", None))
    base = None
    if clip_sh is not None and clip_sh > 0:
        base = clip_sh
    elif clip_usd is not None and clip_usd > 0 and bid is not None \
            and ask is not None and bid > 0:
        mid = (bid + ask) / 2
        px = min(mid, 1 - mid) if 0 < mid < 1 else None
        if px and px > 0:
            base = (clip_usd / px / min_q).to_integral_value(
                rounding="ROUND_FLOOR") * min_q
    if base is not None and base <= 0:
        base = None
    spent = sum((_d((inv.get(s) or {}).get("cost")) or D(0)
                 for s in (UP, DOWN)), D(0))
    rest_usd = sum(((_d(o.get("price")) or D(0)) * (_d(o.get("qty")) or D(0))
                    for o in resting or ()), D(0))
    cap = _d(exposure_ceiling_usd)
    if cap is None:
        cap = _d(getattr(params, "max_exposure_usd", None))
    caps = [{"name": "exposure_ceiling", "kind": "usd_spend",
             "room": None if cap is None else max(D(0),
                                                  cap - spent - rest_usd)}]
    um = _d(getattr(params, "straddle_max_unmatched_usd", None))
    if um is not None and um > 0:
        q = {s: _d((inv.get(s) or {}).get("qty")) or D(0) for s in (UP, DOWN)}
        c = {s: _d((inv.get(s) or {}).get("cost")) or D(0) for s in (UP, DOWN)}
        hv = UP if q[UP] >= q[DOWN] else DOWN
        un = (q[hv] - q[UP if hv == DOWN else DOWN]) * (
            c[hv] / q[hv] if q[hv] > 0 else D(0))
        caps.append({"name": "straddle_max_unmatched", "kind": "usd_unpaired",
                     "room": max(D(0), um - un)})
    lr = _d(loss_room_usd)
    caps.append({"name": "loss_room", "kind": "usd_loss",
                 "room": None if lr is None else max(D(0), lr)})
    return {"base_qty": base, "caps": caps}


def evaluate_step(*, market: str, book: Any, t_in_window_s: Any,
                  inventory: Mapping[str, Any], resting: Iterable,
                  params: Any = None, fills: Iterable = (),
                  p_up: Any = None, p_age_s: Any = None,
                  exposure_ceiling_usd: Any = None, loss_room_usd: Any = None,
                  env: Mapping[str, str] = os.environ,
                  taker_entry: bool = True) -> Dict[str, Any]:
    """Pure: in-memory state -> one L5_BTC5M_HYBRID_SHADOW record."""
    book = dict(book) if isinstance(book, Mapping) else {}
    inv = inventory if isinstance(inventory, Mapping) else {}
    rest = [dict(o) for o in (resting or ()) if isinstance(o, Mapping)]
    pos = {TO_ENGINE[s]: _d((inv.get(s) or {}).get("qty")) or D(0)
           for s in (UP, DOWN)}
    cost = {TO_ENGINE[s]: _d((inv.get(s) or {}).get("cost")) or D(0)
            for s in (UP, DOWN)}
    bid, ask = _d(book.get("bid")), _d(book.get("ask"))
    bbo = None if bid is None or ask is None else {"bid": bid, "ask": ask}
    bq, aq = _d(book.get("bid_shares")), _d(book.get("ask_shares"))
    depth = {"bid_qty": bq, "ask_qty": aq}
    age = _d(book.get("age_s"))
    orders = {str(o.get("id", i)): {
        "side": TO_ENGINE.get(str(o.get("side")).upper(), "NO"),
        "px": _d(o.get("price")), "qty": _d(o.get("qty")) or D(0),
        "filled": 0, "open": True, "action": "BUY"}
        for i, o in enumerate(rest)}
    fee = fee_theta(book, env)
    cfg = dict(HS.config(env))
    cfg["theta"] = fee["theta"]
    # freshness: the controller's own stale-book limit (Params.stale_book_s,
    # 3 s by default), not the sports default of 30 s
    _stale = _d(getattr(params, "stale_book_s", None))
    if _stale is not None and _stale > 0:
        cfg["max_bbo_age_s"] = _stale
    window_s = float(getattr(params, "window_s", WINDOW_S_DEFAULT)
                     or WINDOW_S_DEFAULT)
    t = _d(t_in_window_s)
    ttc = None if t is None else D(str(window_s)) - t
    risk_block = None
    if ttc is not None and ttc <= 0:
        risk_block = "risk:window_over"
    pu = _d(p_up)
    if pu is not None and not (D(0) < pu < D(1)):
        pu = None
    sizing = _sizing(params, book, inv, rest, exposure_ceiling_usd,
                     loss_room_usd)
    cause = ["fill"] if list(fills or ()) else ["book_update"]
    rec = HS.evaluate_market(
        pos, cost, bbo=bbo, depth=depth, orders=orders, sizing=sizing,
        cause=cause, slug=str(market), lane="crypto_btc5m", cfg=cfg,
        bbo_age_s=None if age is None else float(age),
        market_status="open", game_state=None, reward_state="none_verified",
        prob_yes=pu, taker_entry=taker_entry, risk_block=risk_block,
        qty_step=_d(getattr(params, "min_qty", None)) or D("0.01"),
        extra_missing=["time_to_close"] if t is None else (),
        context={"t_in_window_s": None if t is None else str(t),
                 "time_to_close_s": None if ttc is None else str(ttc),
                 "fee_theta_source": fee["source"],
                 "fair_source": ("reference_p_up" if pu is not None
                                 else "book_mid")})
    rec["inputs"].update({
        "reference_p_up": HS._typed(pu, "no_reference_estimate"),
        "reference_p_age_s": HS._typed(p_age_s, "no_reference_age"),
        "time_to_close_s": HS._typed(ttc, "t_in_window_unreadable"),
        "exposure_ceiling_usd": HS._typed(exposure_ceiling_usd,
                                          "params_default_used"),
        "loss_room_usd": HS._typed(loss_room_usd, "no_account_risk_read"),
        "fee_theta": {"status": "present", "value": str(fee["theta"]),
                      "source": fee["source"]},
        "reward_state": {"status": "present", "value": "none_verified"}})
    rec["kind"] = KIND
    rec["engine_kind"] = HS.KIND
    rec["chosen_btc"] = _classify(rec["chosen"], pos, bool(rec["locked"]))
    rec["btc_alternatives"] = classify(rec, pos)
    rec["side_map"] = {"YES": UP, "NO": DOWN}
    return rec


def _jsonable(x: Any) -> Any:
    if isinstance(x, D):
        return str(x)
    if isinstance(x, Mapping):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    return x


def shadow_step(env: Mapping[str, str] = os.environ, **kw: Any
                ) -> Optional[Dict[str, Any]]:
    """None when the flag is off. Never raises: an error is a record."""
    if not enabled(env):
        return None
    try:
        return _jsonable(evaluate_step(env=env, **kw))
    except Exception as exc:                              # noqa: BLE001
        return {"kind": KIND, "shadow_only": True,
                "slug": str(kw.get("market")), "error": repr(exc)[:200]}
