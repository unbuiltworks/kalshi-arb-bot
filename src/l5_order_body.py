"""THE order serializer. One implementation, shared by everything.

This is the body that has actually traded on Polymarket US. It was proven in
`pmus_micro_executor._body`, which now delegates here rather than keeping a
copy, so there is exactly one implementation and not a family of them.

Why it lives in its own module
------------------------------
`l5_pmus_transport` is COPY'd into the 24/7 observer image; `pmus_q1_executor`
and `pmus_micro_executor` deliberately are NOT, because they can place, amend
and cancel orders. So the transport could not import the proven builder, and
wrote its own body instead -- which is how it came to send `outcome`/`side`/
`LIMIT` and a bare-string price, none of which the venue accepts.

This module carries the serialization ONLY. It has no credentials, no
transport, no endpoint and no import of any executor, so sharing it adds no
order path to the observer image.

The two hard-won conventions it encodes
---------------------------------------
1. `price.value` is ALWAYS the long (YES) side's price, whatever the outcome
   side. To buy NO at X the wire value is 1.00 - X. Live on 2026-09-05/06,
   24 of 24 NO-side post-only orders priced in NO terms were rejected,
   because the venue read them as NO at 1-X, which crosses. Internally every
   price stays in its own outcome's terms; only the wire value maps.
2. `quantity` is a JSON number, not a string -- the venue documents
   number<double> and it is what fractional quantity depends on.
"""
from __future__ import annotations

from decimal import Decimal as D
from typing import Any, Dict, Mapping

ONE = D("1")

#: fields a preview request carries that a submit body does not, and vice
#: versa. Empty: preview and submit send the SAME body, and the preview
#: endpoint merely wraps it (see `preview_envelope`). Kept so the drift
#: assertion has something to name if that ever stops being true.
PREVIEW_ONLY_FIELDS: tuple = ()

#: UP/DOWN is the engine's vocabulary; YES/NO is the venue's.
#: Provenance for the mapping is in STATIC_CONTRACT just above.
#: Accepts the engine's vocabulary AND the venue's own enum unchanged, so
#: the proven executor -- which already speaks OUTCOME_SIDE_* -- can pass its
#: value straight through without a lossy round trip.
#: Up/Down semantics from Polymarket US's published contract definition, not
#: inferred from prices, history or L5's behaviour. It lives HERE, in the
#: module with no transport and no credentials, because the preflight reads
#: it and the preflight runs inside the GET-only observer image; importing it
#: from the preview session would drag a POST-capable transport in with it.
STATIC_CONTRACT: Dict[str, Any] = {
    "series": "btc-updown-15m",
    "crypto_market_type": "updown",
    "asset_price_market_type": "ASSET_PRICE_MARKET_TYPE_UP_DOWN",
    "yes_is": "UP",
    "no_is": "DOWN",
    "basis": (
        "One binary instrument per window. Long side pays when the close is "
        "at or above the open."),
    "provenance": [
        {"source": "Polymarket US Trader Guide -- Crypto Schema",
         "url": "https://docs.polymarket.us/trader-guide/crypto-schema",
         "quote": "updown | ASSET_PRICE_MARKET_TYPE_UP_DOWN | One binary "
                  "instrument per window. Long side pays when the close is "
                  "at or above the open."},
        {"source": "Polymarket US Crypto FAQs",
         "url": "https://docs.polymarket.us/faqs/crypto-faqs",
         "quote": "a flat Up/Down window settles Up"},
        {"source": "Polymarket US -- Market Structure",
         "url": "https://docs.polymarket.us/learn/trading/basics/"
                "buying-yes-vs-selling-no",
         "quote": "Polymarket US markets use a single instrument "
                  "(buying Yes vs selling No)."},
    ],
    "retrieved_utc": "2026-09-24",
    "LABEL": "STATIC_CONTRACT_DEFINITION -- documentation, not a live read",
}

#: Contract attributes the same source publishes for this family. Recorded
#: for comparison against what the venue actually enforces; NEVER used as
#: the value sent in an order.
STATIC_FAMILY_ATTRS: Dict[str, Any] = {
    "tick_size": "0.01",
    "valid_price_range": ["0.01", "0.99"],
    "minimum_order_contracts": "0.01",
    "payout_per_contract_usd": "1.00",
    "LABEL": "DOCUMENTED FAMILY DEFAULTS -- not a per-instrument read",
}


_SIDE = {"UP": "OUTCOME_SIDE_YES", "DOWN": "OUTCOME_SIDE_NO",
         "YES": "OUTCOME_SIDE_YES", "NO": "OUTCOME_SIDE_NO",
         "OUTCOME_SIDE_YES": "OUTCOME_SIDE_YES",
         "OUTCOME_SIDE_NO": "OUTCOME_SIDE_NO"}


def outcome_side(side: str) -> str:
    try:
        return _SIDE[str(side).upper()]
    except KeyError:
        raise ValueError("no venue outcome side for %r" % (side,)) from None


def venue_price(outcome_side_str: str, price: D) -> D:
    """Outcome-terms price -> the venue's long-side price.value."""
    px = D(str(price))
    return ONE - px if str(outcome_side_str).upper().endswith("NO") else px


#: WHAT THE VENUE DOCUMENTS, read from docs.polymarket.us
#: /api-reference/orders/create-order on 2026-11-17. Recorded here
#: because this programme had been ASSUMING PMUS offered only
#: GOOD_TILL_CANCEL, which is what this builder sent, and assuming no
#: batch route existed. Both assumptions were wrong.
#:
#:   tif   TIME_IN_FORCE_DAY | GOOD_TILL_CANCEL | GOOD_TILL_DATE
#:         | IMMEDIATE_OR_CANCEL | FILL_OR_KILL
#:   type  ORDER_TYPE_LIMIT | ORDER_TYPE_MARKET
#:   participateDontInitiate  "If true, order must rest on the book prior
#:                             to matching (maker only)"
#:   also documented: goodTillTime, synchronousExecution, maxBlockTime,
#:   slippageTolerance {bips, ticks}
#:   batch routes: POST /v1/orders/batched, /batched/cancel, /batched/modify
#:
#: DOCUMENTED IS NOT ACCEPTED. None of these has ever been sent by this
#: adapter, and acceptance for THIS account and market is unverified: the
#: credentials live on the Railway service, not in a research container,
#: so it can only be checked through /v1/order/preview from inside the
#: lane. Until it is, the proven body is what ships.
TIF_GTC = "TIME_IN_FORCE_GOOD_TILL_CANCEL"
TIF_FOK = "TIME_IN_FORCE_FILL_OR_KILL"
TIF_IOC = "TIME_IN_FORCE_IMMEDIATE_OR_CANCEL"
DOCUMENTED_TIF = (TIF_GTC, TIF_FOK, TIF_IOC,
                  "TIME_IN_FORCE_DAY", "TIME_IN_FORCE_GOOD_TILL_DATE")
#: a crossing completion is the ONLY place a non-GTC tif is permitted
COMPLETION_TIFS = (TIF_FOK, TIF_IOC)


def build(*, slug: str, side: str, price: Any, qty: Any,
          post_only: bool, tif: Any = None,
          slippage_ticks: Any = None) -> Dict[str, Any]:
    """The venue-accepted order body. Proven representation, verbatim.

    Callers supply WHAT to trade -- market, outcome, price in that outcome's
    own terms, quantity, maker/taker. This decides HOW to say it.

    `tif` and `slippage_ticks` DEFAULT TO ABSENT and the body is then
    byte-identical to the one the venue has been accepting all along --
    `test_the_default_body_is_byte_identical` asserts it. They exist so a
    crossing COMPLETION can ask for FILL_OR_KILL, which is the venue's own
    answer to partial completion: fill the whole clip or none of it, rather
    than leaving half a hedge against the residual it was retiring.
    """
    q = D(str(qty))
    if q <= 0:
        raise ValueError("non-positive quantity %r" % (qty,))
    os_ = outcome_side(side)
    use_tif = TIF_GTC if tif is None else str(tif)
    if use_tif not in DOCUMENTED_TIF:
        raise ValueError("tif %r is not documented by the venue" % (tif,))
    if use_tif != TIF_GTC and post_only:
        #: "must rest on the book prior to matching" cannot be combined
        #: with "fill immediately or kill"; the venue would be asked for
        #: two contradictory things and the safe reading is to refuse
        raise ValueError("post_only cannot be combined with %s" % use_tif)
    body = {
        "marketSlug": slug,
        "type": "ORDER_TYPE_LIMIT",
        "price": {"value": str(venue_price(os_, price)), "currency": "USD"},
        "quantity": float(q),
        "tif": use_tif,
        "participateDontInitiate": bool(post_only),
        "outcomeSide": os_,
        "action": "ORDER_ACTION_BUY",
        "manualOrderIndicator": "MANUAL_ORDER_INDICATOR_AUTOMATIC",
    }
    if slippage_ticks is not None:
        t = int(slippage_ticks)
        if t < 0:
            raise ValueError("negative slippage_ticks %r" % (slippage_ticks,))
        #: VENUE-ENFORCED, rather than our own estimate of what we might
        #: pay. It can only ever reject a worse fill than asked for.
        body["slippageTolerance"] = {"ticks": t}
    return body


def from_intent(intent: Mapping[str, Any], market_slug: str) -> Dict[str, Any]:
    """The L5 engine's intent -> the proven body. No reinterpretation:
    side, price, quantity and maker/taker are carried through as the frozen
    engine produced them."""
    tif = None
    if "btc5m_first_check_ioc" in intent:
        # Do not let malformed marker data silently downgrade to GTC or
        # change the lifetime of any maker, other strategy or other market.
        if (intent["btc5m_first_check_ioc"] is not True
                or intent.get("mode") != "TAKER" or intent.get("post_only") is not False
                or intent.get("reason") != "TAKER_OPEN_COMPLETE"
                or intent.get("action") != "BUY" or intent.get("side") not in ("UP", "DOWN")
                or not isinstance(market_slug, str)
                or not market_slug.startswith("cpc-btc-updown-5m-")
                or intent.get("market") != market_slug):
            raise ValueError("Invalid BTC5m opening recovery intent")
        tif = TIF_IOC
    return build(slug=intent.get("market") or market_slug,
                 side=intent["side"], price=intent["price"],
                 qty=intent["qty"], tif=tif,
                 post_only=str(intent.get("mode", "")).upper() == "MAKER")


#: THE FINAL MAKER VALIDATOR (BTC5m independent accumulation v1).
#:
#: `from_intent` above takes the wire post-only flag from `mode` and never
#: reads `post_only`, `action` or the vocabulary of `side`; it is shared by
#: every lane and is left exactly as it is. An intent that says
#: post_only True with mode TAKER was therefore previewed and POSTed with
#: participateDontInitiate false, and side "up" / "YES", a quantity of
#: 0.001 or a price of 1.5 were serialized and sent. `final_fault` is the
#: one pure rule set the maker-only lane holds the EXACT intent and the
#: EXACT body to, immediately before the preview and again immediately
#: before the order POST. It reads nothing but its arguments.
FINAL_BODY_KEYS = frozenset((
    "marketSlug", "type", "price", "quantity", "tif",
    "participateDontInitiate", "outcomeSide", "action",
    "manualOrderIndicator"))
FINAL_ENGINE_SIDES = {"UP": "OUTCOME_SIDE_YES", "DOWN": "OUTCOME_SIDE_NO"}
FINAL_TICK = D("0.01")
FINAL_PRICE_MIN, FINAL_PRICE_MAX = D("0.01"), D("0.99")
FINAL_QTY_MIN = D("0.01")
#: the intent keys a maker order may not carry at all
FINAL_TAKER_KEYS = ("btc5m_first_check_ioc", "tif", "slippage_ticks",
                    "slippageTolerance")
FINAL_ENV = "L5_BTC5M_INVENTORY_FIRST"
FINAL_PARAMS_ENV = "L5_BTC5M_WINWIN_SEED_PARAMS"


def maker_final_required(env: Mapping[str, Any]) -> bool:
    """True when the environment selects the maker-only independent mode,
    read conservatively (the selector exactly ON and the seed parameters
    naming `independent_v1` at all): the transport then sends nothing that
    has not passed `final_fault` AND the executor's own final check."""
    return (env.get(FINAL_ENV) == "ON"
            and "independent_v1" in str(env.get(FINAL_PARAMS_ENV) or ""))


#: A RESEARCH VARIANT IS OFFLINE-ONLY. The executor refuses one at arming
#: and on every step; independently of it the real transport refuses every
#: BTC5m order of a process that carries the offline-simulation mark, or
#: whose independent-mode settings are a research variant at all.
FINAL_OFFLINE_ENV = "L5_BTC5M_RESEARCH_OFFLINE_SIMULATION"
FINAL_CAP_ENV = "L5_BTC5M_MAX_ORDERS_PER_WINDOW"
FINAL_RESEARCH_SEED_KEY = "retain_from_usd"


def research_offline_fault(env: Mapping[str, Any]):
    """None, or the named reason the real transport sends no BTC5m order
    from this process: it is marked as an offline simulation, or it selects
    the maker-only independent mode with a window cap that is not plainly
    1..4 or with a retention activation in the seed (a research variant).
    Read as text, conservatively; never depends on the executor."""
    if env.get(FINAL_OFFLINE_ENV) not in (None, ""):
        return "RESEARCH_OFFLINE_SIMULATION_SENDS_NOTHING"
    if not maker_final_required(env):
        return None
    cap = str(env.get(FINAL_CAP_ENV) or "").strip()
    if cap not in ("1", "2", "3", "4") \
            or FINAL_RESEARCH_SEED_KEY in str(env.get(FINAL_PARAMS_ENV) or ""):
        return "RESEARCH_VARIANT_OFFLINE_ONLY"
    return None


def _final_dec(raw: Any):
    """A finite Decimal from text or a Decimal; anything else is None (a
    bool, a float and None are not a stated price or quantity)."""
    if isinstance(raw, bool) or not isinstance(raw, (str, D)):
        return None
    try:
        v = D(raw) if isinstance(raw, str) else raw
    except Exception:                                          # noqa: BLE001
        return None
    return v if v.is_finite() else None


def final_fault(intent: Any, body: Any, market_slug: Any):
    """None, or the NAMED reason this intent and this body are not one
    consistent post-only BUY of UP or DOWN in `market_slug`. Pure, and
    fail-closed: anything that cannot be read is a refusal.

      post-only   intent post_only is True, mode exactly MAKER, the body's
                  participateDontInitiate is True, tif good-till-cancel,
                  no taker key and no slippage tolerance, in the intent or
                  in the body
      buy only    intent action BUY, body ORDER_ACTION_BUY, limit order
      side        exactly UP or DOWN, and the body's outcome side is its
                  mapping
      market      intent market == body marketSlug == `market_slug`
      price       text or Decimal, finite, on the cent grid, 0.01..0.99,
                  and the body's long-side value is exactly its mapping
      quantity    text or Decimal, finite, on the cent grid, >= 0.01, and
                  the body's number is exactly that quantity
      body        exactly the proven keys, nothing else
    """
    if not isinstance(intent, Mapping) or not isinstance(body, Mapping):
        return "FINAL_ORDER_UNREADABLE"
    if intent.get("post_only") is not True:
        return "FINAL_POST_ONLY_NOT_TRUE"
    if intent.get("mode") != "MAKER":
        return "FINAL_POST_ONLY_CONFLICT:mode"
    if body.get("participateDontInitiate") is not True:
        return "FINAL_POST_ONLY_CONFLICT:participateDontInitiate"
    if ("participateDontInitiate" in intent
            and intent["participateDontInitiate"] is not True):
        return "FINAL_POST_ONLY_CONFLICT:participateDontInitiate"
    for k in FINAL_TAKER_KEYS:
        if k in intent:
            return "FINAL_POST_ONLY_CONFLICT:" + k
    if body.get("tif") != TIF_GTC:
        return "FINAL_POST_ONLY_CONFLICT:tif"
    if "slippageTolerance" in body:
        return "FINAL_POST_ONLY_CONFLICT:slippageTolerance"
    if intent.get("action") != "BUY" or intent.get("intent", "BUY") != "BUY" \
            or body.get("action") != "ORDER_ACTION_BUY":
        return "FINAL_NOT_BUY"
    if body.get("type") != "ORDER_TYPE_LIMIT":
        return "FINAL_NOT_LIMIT"
    side = intent.get("side")
    if not isinstance(side, str) or side not in FINAL_ENGINE_SIDES:
        return "FINAL_SIDE_UNREADABLE"
    if body.get("outcomeSide") != FINAL_ENGINE_SIDES[side]:
        return "FINAL_SIDE_MISMATCH"
    if (not isinstance(market_slug, str) or not market_slug
            or intent.get("market") != market_slug
            or body.get("marketSlug") != market_slug):
        return "FINAL_MARKET_MISMATCH"
    px = _final_dec(intent.get("price"))
    if (px is None or not FINAL_PRICE_MIN <= px <= FINAL_PRICE_MAX
            or px % FINAL_TICK != 0):
        return "FINAL_PRICE_OFF_GRID"
    wire = body.get("price")
    if (not isinstance(wire, Mapping) or set(wire) != {"value", "currency"}
            or wire.get("currency") != "USD"
            or _final_dec(wire.get("value")) is None
            or _final_dec(wire["value"]) != (px if side == "UP" else ONE - px)):
        return "FINAL_PRICE_MISMATCH"
    qty = _final_dec(intent.get("qty"))
    if qty is None or qty < FINAL_QTY_MIN or qty % FINAL_TICK != 0:
        return "FINAL_QTY_OFF_GRID_OR_BELOW_MIN"
    wq = body.get("quantity")
    if isinstance(wq, bool) or not isinstance(wq, (int, float)) \
            or wq != wq or wq in (float("inf"), float("-inf")) \
            or D(str(wq)) != qty:
        return "FINAL_QTY_MISMATCH"
    if set(body) != FINAL_BODY_KEYS:
        return "FINAL_BODY_FIELDS"
    return None


def preview_envelope(body: Mapping[str, Any]) -> Dict[str, Any]:
    """The preview endpoint takes the same body under `request`, exactly as
    the proven executor sends it."""
    return {"request": dict(body)}


def differences(preview_body: Mapping[str, Any],
                submit_body: Mapping[str, Any]) -> Dict[str, Any]:
    keys = set(preview_body) | set(submit_body)
    diff = {k: {"preview": preview_body.get(k), "submit": submit_body.get(k)}
            for k in sorted(keys)
            if preview_body.get(k) != submit_body.get(k)}
    unexpected = sorted(k for k in diff if k not in PREVIEW_ONLY_FIELDS)
    return {"differences": diff, "unexpected": unexpected,
            "identical_but_for_preview_fields": not unexpected}
