"""Venue settlement-price reconciliation for BTC5m windows. READ-ONLY.

After a window closes the venue publishes, on the market record this lane
already reads (`GET /v1/market/slug/{slug}`), `assetPriceTerms.priceToBeat`
and `assetPriceTerms.settlementPrice`. Verified 2026-12-10 (144/144
windows, analysis/l5/btc5m/calib_recorder/VERIFICATION_20261210.md):

  priceToBeat     == BRTI 60-s candle stamped window_start - 1
  settlementPrice == BRTI 60-s candle stamped window_end - 1

This module compares those with OUR candle-derived strike and settle and
logs `L5_BTC5M_SETTLE_RECON`. It is a CHECK, not an accounting input: the
existing settlement path stays authoritative for P&L, limits and ledger.
Disagreement or an unreadable side marks the window's settlement
`UNVERIFIED` in the log/report only.

It never calls the venue before window_end (no extra calls during the
trading window), and its retries are bounded.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

GATEWAY = "https://gateway.polymarket.us"
EVENT = "L5_BTC5M_SETTLE_RECON"
#: bounded: at most MAX_ATTEMPTS venue GETs, RETRY_SLEEP_S apart
MAX_ATTEMPTS = 3
RETRY_SLEEP_S = 2.0
#: prices agree when within half a cent
TOLERANCE = Decimal("0.005")


def _dec(v: Any) -> Optional[Decimal]:
    if isinstance(v, Mapping):
        v = v.get("value")
    if v is None or isinstance(v, bool):
        return None
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() and d > 0 else None


def _venue_terms(doc: Any, market: str) -> Tuple[Optional[Decimal],
                                                 Optional[Decimal]]:
    m = doc.get("market") if isinstance(doc, Mapping) and isinstance(
        doc.get("market"), Mapping) else doc
    if not isinstance(m, Mapping) or str(m.get("slug")) != str(market):
        return None, None
    t = m.get("assetPriceTerms")
    if not isinstance(t, Mapping):
        return None, None
    return _dec(t.get("settlementPrice")), _dec(t.get("priceToBeat"))


def _outcome(settle: Optional[Decimal], strike: Optional[Decimal]
             ) -> Optional[str]:
    if settle is None or strike is None:
        return None
    return "UP" if settle >= strike else "DOWN"


def reconcile(market: str, *, window_start: float, window_end: float,
              series: Iterable[Tuple[int, float]], now: float,
              fetch: Callable[[str], Any],
              sleep: Callable[[float], None] = lambda s: None,
              series_fn: Optional[Callable[[], Iterable[Tuple[int, float]]]]
              = None,
              log: Optional[Callable[[str, Mapping[str, Any]], None]] = None,
              max_attempts: int = MAX_ATTEMPTS,
              retry_sleep_s: float = RETRY_SLEEP_S) -> Dict[str, Any]:
    """Compare venue settle/strike with our own candles. Never raises."""
    if float(now) < float(window_end):
        #: before close: NO venue call at all
        return {"market": market, "status": "NOT_CLOSED", "agree": None,
                "verified": False, "attempts": 0}
    ks = int(round(float(window_start))) - 1
    ke = int(round(float(window_end))) - 1
    venue_settle = venue_strike = None
    own_settle = own_strike = None
    attempts = 0
    for i in range(max(1, int(max_attempts))):
        attempts += 1
        try:
            doc = fetch("%s/v1/market/slug/%s" % (GATEWAY, market))
            venue_settle, venue_strike = _venue_terms(doc, market)
        except BaseException:                                  # noqa: BLE001
            venue_settle = venue_strike = None
        try:
            by = dict(series_fn() if series_fn is not None and i else series)
        except BaseException:                                  # noqa: BLE001
            by = {}
        own_settle, own_strike = _dec(by.get(ke)), _dec(by.get(ks))
        if None not in (venue_settle, venue_strike, own_settle, own_strike):
            break
        if i + 1 < max_attempts:
            sleep(float(retry_sleep_s))
    ov, oo = (_outcome(venue_settle, venue_strike),
              _outcome(own_settle, own_strike))
    readable = None not in (venue_settle, venue_strike, own_settle,
                            own_strike)
    agree = bool(readable
                 and abs(venue_settle - own_settle) <= TOLERANCE
                 and abs(venue_strike - own_strike) <= TOLERANCE
                 and ov == oo)
    status = ("AGREE" if agree else
              "DISAGREE" if readable else "UNREADABLE")
    rec = {"market": market,
           "venue_settle": None if venue_settle is None else str(venue_settle),
           "own_settle": None if own_settle is None else str(own_settle),
           "venue_strike": None if venue_strike is None else str(venue_strike),
           "own_strike": None if own_strike is None else str(own_strike),
           "outcome_venue": ov, "outcome_own": oo,
           "agree": agree if readable else None,
           "status": status, "attempts": attempts,
           "verified": agree,
           "settlement_verification": "VERIFIED" if agree else "UNVERIFIED",
           "note": ("check only; existing settlement path remains "
                    "authoritative for accounting")}
    if log is not None:
        try:
            log(EVENT, rec)
            if not agree:
                log(EVENT + "_UNVERIFIED", rec)
        except BaseException:                                  # noqa: BLE001
            pass
    return rec
