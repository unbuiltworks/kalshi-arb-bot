"""One configurable description of a short-duration up/down asset series.

WHY. The BTC up/down controller, runner and auth-book feed each wrote the
BTC slug shape, the window length and the BRTI reference in their own
place. This module puts the per-asset facts in ONE frozen record so a
commodity (gold, silver, ...) is mostly a configuration row, and the BTC
rows reproduce exactly what the code did before.

SELECTION. `L5_ASSET_SPEC` names a row (case-insensitive key). Absent or
empty, each caller keeps its own historical default (btc5m in the 5-minute
runner, btc15m in the auth book), so an unset variable is the old
behaviour. An unknown name RAISES: a typo must never fall back to BTC.

WHAT A ROW IS NOT. A row is not a permission. The commodity rows carry
`rewards_verified=False`, `maker_rebate=0`, a provisional taker theta, and
a reference whose settlement equivalence is NOT verified; the reference
factory below therefore returns a fail-closed provider for them (no
probability => no trading). See `CommoditySpotReference`.

VENUE FACTS (public gateway, read-only, checked 2026-12-06):
  * BTC   cpc-btc-updown-{5m,15m}-YYYY-MM-DD-HHMMz, index BRTI (60 s avg).
  * Gold  cpausp-gold-updown-15m-..., event slug gold-updown-15m-...;
          Chainlink XAU/USD (XAU/USD-Streams-ForexPrice), cents; Up iff
          close >= open (ties Up); tick 0.01; assetPriceTerms.asset =
          commodity:gold, indexSymbol "" (empty), priceDecimals 2.
  * Silver cpagsp-silver-updown-15m-...; Chainlink XAG/USD, 3 decimals.
  * HHMM is the window START, UTC, for every series.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

UTC = dt.timezone.utc
ENV = "L5_ASSET_SPEC"

CLOSE_GE_OPEN = "close>=open"


@dataclass(frozen=True)
class AssetSpec:
    key: str                 # registry key, e.g. "gold15m"
    asset: str               # venue asset symbol: "btc", "gold", "silver"
    asset_class: str         # venue asset class: "crypto", "commodity"
    market_prefix: str       # tradable market slug prefix, ends with "-"
    series: str              # e.g. "btc-updown-5m", "gold-updown-15m"
    window_s: int            # window length in seconds
    reference_kind: str      # "venue_rti_avg60" | "chainlink_stream"
    reference_feed: str      # "BRTI", "XAU/USD-Streams-ForexPrice", ...
    settlement_rule: str     # only CLOSE_GE_OPEN is understood
    tick: Decimal            # order price tick
    taker_theta: Decimal     # taker fee coefficient (provisional if unverified)
    maker_rebate: Decimal = Decimal("0")
    rewards_verified: bool = False
    price_decimals: int = 2  # reference price rounding at settlement
    event_prefix: Optional[str] = None   # event slug prefix, when distinct

    @property
    def slug_re(self) -> "re.Pattern[str]":
        return re.compile("^" + re.escape(self.market_prefix)
                          + r"(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})z$")


def _row(**kw: Any) -> AssetSpec:
    return AssetSpec(**kw)


#: Taker theta 0.0695: the crypto coefficient. For gold/silver it is an
#: ASSUMPTION until verified (the market document's `feeCoefficient` reads
#: 0.11 for BTC, gold and silver alike, so it is not the theta itself).
_THETA = Decimal("0.0695")

BTC5M = _row(key="btc5m", asset="btc", asset_class="crypto",
             market_prefix="cpc-btc-updown-5m-", series="btc-updown-5m",
             window_s=300, reference_kind="venue_rti_avg60",
             reference_feed="BRTI", settlement_rule=CLOSE_GE_OPEN,
             tick=Decimal("0.01"), taker_theta=_THETA, price_decimals=2)
BTC15M = _row(key="btc15m", asset="btc", asset_class="crypto",
              market_prefix="cpc-btc-updown-15m-", series="btc-updown-15m",
              window_s=900, reference_kind="venue_rti_avg60",
              reference_feed="BRTI", settlement_rule=CLOSE_GE_OPEN,
              tick=Decimal("0.01"), taker_theta=_THETA, price_decimals=2)
GOLD15M = _row(key="gold15m", asset="gold", asset_class="commodity",
               market_prefix="cpausp-gold-updown-15m-",
               series="gold-updown-15m", window_s=900,
               reference_kind="chainlink_stream",
               reference_feed="XAU/USD-Streams-ForexPrice",
               settlement_rule=CLOSE_GE_OPEN, tick=Decimal("0.01"),
               taker_theta=_THETA, price_decimals=2,
               event_prefix="gold-updown-15m-")
SILVER15M = _row(key="silver15m", asset="silver", asset_class="commodity",
                 market_prefix="cpagsp-silver-updown-15m-",
                 series="silver-updown-15m", window_s=900,
                 reference_kind="chainlink_stream",
                 reference_feed="XAG/USD-Streams-ForexPrice",
                 settlement_rule=CLOSE_GE_OPEN, tick=Decimal("0.01"),
                 taker_theta=_THETA, price_decimals=3,
                 event_prefix="silver-updown-15m-")

REGISTRY: Tuple[AssetSpec, ...] = (BTC5M, BTC15M, GOLD15M, SILVER15M)
BY_KEY: Dict[str, AssetSpec] = {s.key: s for s in REGISTRY}
BY_PREFIX: Dict[str, AssetSpec] = {s.market_prefix: s for s in REGISTRY}


def _check(rows: Tuple[AssetSpec, ...]) -> None:
    for attr in ("key", "market_prefix", "series"):
        vals = [getattr(r, attr) for r in rows]
        if len(set(vals)) != len(vals):
            raise ValueError("duplicate %s in asset REGISTRY" % attr)
    for r in rows:
        if not r.market_prefix.endswith("-") or r.window_s <= 0 \
                or r.window_s % 60:
            raise ValueError("bad asset spec %r" % (r.key,))
        if r.settlement_rule != CLOSE_GE_OPEN:
            raise ValueError("unknown settlement rule %r" % r.settlement_rule)
        if r.tick <= 0 or r.taker_theta < 0 or r.maker_rebate < 0:
            raise ValueError("bad economics in %r" % (r.key,))
        if not r.rewards_verified and r.maker_rebate != 0:
            raise ValueError("unverified rewards must be zero: %r" % r.key)


_check(REGISTRY)


def get(key: str) -> AssetSpec:
    """The row named `key`. Unknown => KeyError (fail closed, no default)."""
    k = str(key or "").strip().lower()
    if k not in BY_KEY:
        raise KeyError("unknown asset spec %r; known: %s"
                       % (key, sorted(BY_KEY)))
    return BY_KEY[k]


def selected(default: str, env: Optional[Mapping[str, str]] = None
             ) -> AssetSpec:
    """The row `L5_ASSET_SPEC` selects, or `default` when it is unset/empty.
    A set-but-unknown value raises rather than falling back."""
    src = os.environ if env is None else env
    raw = str(src.get(ENV, "") or "").strip()
    return get(raw if raw else default)


def is_explicit(env: Optional[Mapping[str, str]] = None) -> bool:
    src = os.environ if env is None else env
    return bool(str(src.get(ENV, "") or "").strip())


def window_start(spec: AssetSpec, now: float) -> int:
    return int(now // spec.window_s) * spec.window_s


def slug_for(spec: AssetSpec, start_epoch: int) -> str:
    """Market slug for the window STARTING at `start_epoch` (UTC)."""
    s = int(start_epoch)
    if s % spec.window_s:
        raise ValueError("%d is not a %ds window start" % (s, spec.window_s))
    d = dt.datetime.fromtimestamp(s, UTC)
    return "%s%s-%02d%02dz" % (spec.market_prefix, d.strftime("%Y-%m-%d"),
                               d.hour, d.minute)


def event_slug_for(spec: AssetSpec, start_epoch: int) -> Optional[str]:
    if not spec.event_prefix:
        return None
    return spec.event_prefix + slug_for(spec, start_epoch)[
        len(spec.market_prefix):]


def parse_slug(slug: str) -> Optional[Tuple[AssetSpec, int]]:
    """(spec, window start epoch) for a known market slug, else None.
    The start must be aligned to the spec's window length."""
    s = str(slug or "").strip()
    for spec in REGISTRY:
        m = spec.slug_re.match(s)
        if not m:
            continue
        y, mo, d, h, mi = (int(x) for x in m.groups())
        try:
            t = int(dt.datetime(y, mo, d, h, mi, tzinfo=UTC).timestamp())
        except ValueError:
            return None
        return (spec, t) if t % spec.window_s == 0 else None
    return None


def settles_up(spec: AssetSpec, open_px: Any, close_px: Any) -> Optional[bool]:
    """Apply the settlement rule to the ROUNDED prices. None if unreadable."""
    try:
        q = Decimal(1).scaleb(-spec.price_decimals)
        o = Decimal(str(open_px)).quantize(q)
        c = Decimal(str(close_px)).quantize(q)
    except Exception:                                          # noqa: BLE001
        return None
    if not (o.is_finite() and c.is_finite()):
        return None
    return c >= o


# ---------------------------------------------------------------- reference
class CommoditySpotReference:
    """Reference provider for Chainlink-settled commodity series.

    Same surface the runner uses on `l5_btc_reference.Reference`
    (start/stop/want/poll_once/series/strike/estimate), but `estimate` is
    FAIL-CLOSED: it never returns a probability.

    Why. The venue does publish a 1-second commodity series
    (`/v1/asset-prices/history?assets=commodity:gold`, tickCount 1, and an
    `assetPriceTerms.priceToBeat`), but nothing has yet shown that series
    equals the Chainlink data-stream value the market settles on, and the
    BTC probability model assumes a 60-second averaged index. No public
    Chainlink Data Streams endpoint is reachable without credentials. Until
    settlement equivalence is verified against settled windows, "reference
    unavailable" is the only honest answer, and it means no trading.
    """

    REASON = "COMMODITY_REFERENCE_NOT_VERIFIED_FOR_SETTLEMENT"

    def __init__(self, spec: AssetSpec, **_: Any) -> None:
        if spec.reference_kind != "chainlink_stream":
            raise ValueError("not a chainlink spec: %r" % spec.key)
        self.spec = spec
        self.asset = spec.asset
        self.index_symbol = spec.reference_feed
        self.window_s = float(spec.window_s)
        self.stats: Dict[str, int] = {}

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def want(self, slug: str, window_start: float) -> None:
        return None

    def poll_once(self) -> None:
        return None

    def series(self) -> list:
        return []

    def strike(self, slug: str) -> Optional[Dict[str, Any]]:
        return None

    def estimate(self, slug: str, window_start: float,
                 now: Optional[float] = None) -> Dict[str, Any]:
        return {"ok": False, "p_up": None, "decision_t": now,
                "reason": self.REASON, "slug": str(slug),
                "reference_feed": self.spec.reference_feed}


def make_reference(spec: AssetSpec,
                   btc_factory: Optional[Callable[..., Any]] = None) -> Any:
    """The reference for `spec`. BTC rows build the existing BRTI feed with
    exactly the arguments the runner used; commodity rows get the
    fail-closed provider."""
    if spec.reference_kind == "venue_rti_avg60":
        if btc_factory is None:
            from src import l5_btc_reference as REF
            btc_factory = REF.Reference
        return btc_factory(window_s=float(spec.window_s), asset=spec.asset,
                           index_symbol=spec.reference_feed)
    if spec.reference_kind == "chainlink_stream":
        return CommoditySpotReference(spec)
    raise ValueError("unknown reference kind %r" % spec.reference_kind)
