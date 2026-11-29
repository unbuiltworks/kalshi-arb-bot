"""RN1 ADAPTIVE SIZE (engine PMUS_RN1_ADAPTIVE_SIZE=1, default OFF).

Chooses the quantity (2-5 contracts by default) of ONE opening, extension
or ladder level. Pure: the engine supplies the callbacks.

    ev_at(q)      conservative TRADING EV in dollars of the bid at its final
                  quantity q (fair_conservative - px - required edge at the
                  inventory q creates, reward credit excluded) or None when
                  the trading gate refuses q
    fits(q)       True when q fits every reservation-aware cap / stop
    reward_at(q)  THEORETICAL, competition-adjusted reward rate ($/h) of the
                  side's resting ladder with this bid at q (0 when the side
                  does not reach the programme's qualifying target depth),
                  or None when the reward inputs are missing / stale

Rules (owner 29 Nov):
  - a size is ELIGIBLE only if it fits, its trading EV is > 0 and every
    one-contract step up to it has trading EV gain >= 0 (marginal EV);
  - the chosen size maximizes trading EV; reward only breaks a tie (equal
    trading EV within EPS) or picks a LARGER size whose marginal trading EV
    is >= 0 -- projected reward never rescues negative trading EV and is
    never booked as realized;
  - stale / missing reward inputs -> the fallback size (2) when it fits and
    is eligible, else the caller's base quantity unchanged;
  - no eligible size -> the base quantity unchanged (every existing gate
    then decides exactly as with the flag off)."""
from __future__ import annotations

from decimal import Decimal as D
from typing import Any, Callable, Dict, Iterable, Optional

EPS = D("0.0001")
LABEL = "THEORETICAL sizing; projected reward is not realized"


def parse_sizes(raw: str, lo: int = 2, hi: int = 5) -> list:
    out = []
    for p in str(raw or "").replace(" ", "").split(","):
        if p.isdigit() and int(p) > 0:
            out.append(int(p))
    out = sorted(set(out)) or list(range(lo, hi + 1))
    return out


def choose(sizes: Iterable[int], base: Any,
           ev_at: Callable[[int], Optional[D]],
           fits: Callable[[int], bool],
           reward_at: Callable[[int], Optional[float]],
           fallback: int = 2, min_qty: Any = 1) -> Dict[str, Any]:
    """{"qty": D, "why": str, "rows": [...]} (see the module docstring)."""
    mq = max(1, int(D(str(min_qty or 1))))
    szs = sorted({int(s) for s in sizes if int(s) >= mq})
    base_d = D(str(base))
    rows, elig = [], []
    prev_ev = D(0)
    prev_q = 0
    mono = True
    for q in szs:
        ok_fit = bool(fits(q))
        ev = ev_at(q) if ok_fit else None
        ev = None if ev is None else D(str(ev))
        marg = None
        if ev is not None:
            marg = ev - prev_ev
            if prev_q and marg < 0:
                mono = False
        row = {"qty": q, "fits": ok_fit,
               "trading_ev": None if ev is None else str(ev),
               "marginal_ev": None if marg is None else str(marg)}
        if ev is None or ev <= 0 or not mono:
            row["eligible"] = False
            rows.append(row)
            if ev is None:
                mono = False      # a refused size ends the ladder of sizes
            continue
        row["eligible"] = True
        rows.append(row)
        elig.append((q, ev, marg))
        prev_ev, prev_q = ev, q
    if not elig:
        return {"qty": base_d, "why": "no_ev_positive_size", "rows": rows,
                "label": LABEL}
    rw = {}
    stale = False
    for q, _ev, _m in elig:
        r = reward_at(q)
        if r is None:
            stale = True
            break
        rw[q] = max(0.0, float(r))
    if stale:
        if any(q == fallback for q, _e, _m in elig):
            return {"qty": D(fallback), "why": "reward_inputs_stale",
                    "rows": rows, "label": LABEL}
        return {"qty": base_d, "why": "reward_inputs_stale_base",
                "rows": rows, "label": LABEL}
    best_ev = max(ev for _q, ev, _m in elig)
    # trading EV first; reward breaks ties / picks a larger size whose
    # marginal trading EV is >= 0 (every eligible size has that by
    # construction, so reward can only move WITHIN the EV-positive set)
    tied = [(q, ev) for q, ev, _m in elig if best_ev - ev <= EPS]
    q_ev = max(q for q, _ev in tied)
    larger = [q for q, ev, m in elig if q >= q_ev and m >= 0]
    pick = max(larger, key=lambda q: (rw.get(q, 0.0), q))
    if rw.get(pick, 0.0) <= rw.get(q_ev, 0.0):
        pick = q_ev
    for r_ in rows:
        if r_["qty"] in rw:
            r_["reward_usd_h_theoretical"] = round(rw[r_["qty"]], 6)
    return {"qty": D(pick), "why": "ev" if pick == q_ev else "reward_larger",
            "rows": rows, "label": LABEL}
