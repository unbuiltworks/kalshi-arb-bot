"""Marginal portfolio-risk inventory charge for the RN1 adaptive entry edge
(PMUS_RN1_AE_MARGINAL_INV=1, default OFF; owner question #251).

The legacy adaptive term charges AE_INV_USD * unpaired_after_fill per
contract, so a FLAT opening pays for its own prospective quantity (2c at
qty 2, 5c at qty 5). This module replaces that one term with the order's
marginal contribution to the risk of the WHOLE book:

  charge/contract = SIG_K * (sigma_after - sigma_before) / qty
                  + CONC_K * 4 p (1 - p) * u_before

  sigma = sqrt(sum_m p_m (1 - p_m) d_m^2)   residual settlement std-dev of
          the book, markets independent; d_m = the market's conservative
          net residual contracts (held + resting + reserved on the heavier
          side), p_m its YES fair (0.5 = maximum variance when unknown)
  u_before = this side's unpaired contracts BEFORE the order (filled)

Initial inventory: when flat the first term is ~SIG_K * sqrt(p(1-p)) per
contract whatever the quantity, and smaller when other independent markets
already carry residual (diversification). Concentration: the second term
grows with the existing same-side imbalance, so an extension into a lopsided
book still pays. A conservative worst case is additive across independent
markets (each unpaired side worthless), so its marginal increment is
exactly linear in quantity -- the legacy term; it remains enforced by every
existing unpaired / residual / campaign cap and loss stop.

Pure functions, Decimal in / Decimal out; never raise (callers fall back).
"""
from decimal import Decimal as D
from typing import Iterable, Mapping, Optional, Tuple

ZERO = D(0)
HALF = D("0.5")


def _pq(p: Optional[D]) -> D:
    try:
        p = D(str(p))
        if not (ZERO <= p <= D(1)):
            p = HALF
    except Exception:                                     # noqa: BLE001
        p = HALF
    return p * (D(1) - p)


def book_var(rows: Iterable[Tuple[Optional[D], D]]) -> D:
    """rows = [(yes_fair or None, net residual contracts)]."""
    return sum((_pq(p) * D(str(d)) * D(str(d)) for p, d in rows), ZERO)


def conservative_net(pos_yes: D, pos_no: D, rest_yes: D = ZERO,
                     rest_no: D = ZERO) -> D:
    """Largest |net| any fill subset of the resting/reserved bids can make."""
    y, n = D(str(pos_yes)), D(str(pos_no))
    return max(abs(y + D(str(rest_yes)) - n), abs(n + D(str(rest_no)) - y))


def charge(side: str, qty: D, pos: Mapping[str, D], fair_yes: Optional[D],
           others: Iterable[Tuple[Optional[D], D]], sig_k: D,
           conc_k: D) -> Mapping[str, D]:
    """Per-contract $ charge for adding `qty` on `side` to this market.
    `pos` = this market's filled {"YES","NO"}; `others` = (fair, net) of
    every other market in the book (existing + resting + reserved)."""
    q = D(str(qty or 0))
    sd = "YES" if str(side).upper() == "YES" else "NO"
    ot = "NO" if sd == "YES" else "YES"
    a, b = D(str(pos.get(sd) or 0)), D(str(pos.get(ot) or 0))
    v0 = book_var(others)
    pq = _pq(fair_yes)
    v_b = v0 + pq * (a - b) * (a - b)
    v_a = v0 + pq * (a + q - b) * (a + q - b)
    u0 = max(ZERO, a - b)
    if q <= 0:
        dsig = ZERO
    else:
        dsig = (v_a.sqrt() - v_b.sqrt()) / q
    init = max(ZERO, D(str(sig_k)) * dsig)
    conc = D(str(conc_k)) * 4 * pq * u0
    return {"charge": init + conc, "init": init, "conc": conc,
            "sigma_before": v_b.sqrt(), "sigma_after": v_a.sqrt(),
            "u_before": u0}
