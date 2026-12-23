"""Batched order entry and cancellation for the sports controller.

DEFAULT OFF: PMUS_TWO_SIDED_BATCH=1 (placements of one market step go out
as ONE `POST /v1/orders/batched`), PMUS_TWO_SIDED_BATCH_CANCEL=1 (several
own legs of one market are cancelled with ONE
`POST /v1/orders/batched/cancel`). Unset = one request per order exactly as
before; none of this module runs.

VENUE FACTS (verified 29 Nov 2026 against the venue's public documentation
and its MIT-licensed SDK github.com/Polymarket/polymarket-us-python 6fde8f2,
polymarket_us/resources/orders.py, types/orders.py, tests/test_batch_orders.py;
nothing of the SDK is imported):
  * POST /v1/orders/batched           {"orders": [<order body>, ...]} ->
    {"createdOrderIds": [...]} "in request order"; at most 20 entries; a
    request-shape error rejects the WHOLE batch at the gateway; per-entry
    outcomes (accept / reject / fill) are NOT in the response: they are
    read from each order afterwards.
  * POST /v1/orders/batched/cancel    {"orders": [{"orderId", "marketSlug"}]}
    -> {"canceledOrderIds": [...]}, an ECHO of the request, not a
    confirmation; unknown ids are silently ignored.
  * Same Ed25519 headers as every other signed route (timestamp + method +
    path); a batch is one request to the rate limiter.
  * The SDK never retries a POST ("the API has no idempotency key").

WHAT IS PRESERVED
  * Every child passes Engine.place()'s whole gate chain -- shutdown, safety
    latch, account freshness, account risk, combined exposure, at-risk
    budget, submission lock, depth, scope, shared halt, final gate (clip,
    pair cap, both loss stops, per-market / campaign / unpaired ceilings),
    opening pace -- one after another, and each one that passes is RESERVED
    before the next is judged. The gates count reservations, so the loss
    stop and every cap are evaluated over the batch as a whole: child k is
    judged with children 1..k-1 already counted. A refused child is simply
    not in the batch.
  * Post-only on every child: a body without participateDontInitiate=true
    is never batched (BatchRefused, nothing sent).
  * The reservations are saved to the book BEFORE the request, and the
    watchdog registry lists them (`pending_intents`) from that moment.
  * Exactly one mutation, never replayed. An answer that is not exactly one
    distinct id per child, or any failure at or after the POST, is
    AMBIGUOUS: nothing is booked by guesswork, every child's reservation is
    held as `uncertain` (released only by the existing venue reconcile), the
    market takes no new batch for HOLD_S, and the venue's open orders are
    read back at once (Engine.orphan_sweep adopts and cancels any child
    that did rest, by exact id).
  * Each accepted child is its own order in the book and the registry, with
    its own id, and is read EXACTLY by the fill poll like any new order: a
    child the exchange rejected is seen as rejected there.
  * ID ORDER IS VERIFIED, NOT TRUSTED (29 Nov review blocker). Before a
    single child is booked, EVERY returned id is read with the exact
    order-status read the single-order path uses (q1._order_status) and
    the venue's own record must show that child's market, side, price and
    quantity. A child the exchange rejected (terminal, no fill) is
    verified as "rejected" and booked closed. If any record differs, is
    unreadable, or its read fails or times out: every returned id is
    cancelled by its id, every child's reservation is held `uncertain`,
    the safety latch is set (BATCH_ID_ORDER_UNVERIFIED: everything
    cancelled, every placement refused until the owner acknowledges),
    nothing is booked from the answer and nothing is ever re-sent.
  * Batched cancel: the POST is followed by the same exact final-state read
    of EVERY leg as today (the echo proves nothing). If the batched POST
    fails, each leg is cancelled singly as before.
"""
from __future__ import annotations

import os
import time
from decimal import Decimal as D
from typing import Any, Dict, List, Mapping, Optional, Tuple

ON = os.getenv("PMUS_TWO_SIDED_BATCH", "0").strip() == "1"
CANCEL_ON = os.getenv("PMUS_TWO_SIDED_BATCH_CANCEL", "0").strip() == "1"
MAX_CHILDREN = 20                       # venue maximum per request
HOLD_S = float(os.getenv("PMUS_TWO_SIDED_BATCH_HOLD_S", "120"))
CREATE_PATH = "/v1/orders/batched"
CANCEL_PATH = "/v1/orders/batched/cancel"


class BatchRefused(Exception):
    """Refused locally: nothing was sent."""


class BatchAmbiguous(Exception):
    """The request was (or may have been) sent and its outcome is not a
    clean one-id-per-child answer."""


# ------------------------------------------------------------------ pure
def child_body(slug: str, side: str, px: Any, qty: Any,
               good_till: Any = None) -> Dict[str, Any]:
    """The proven single-order body (src.l5_order_body), post-only."""
    from src import l5_order_body as OB
    if D(str(qty)) <= 0:
        raise BatchRefused("nonpositive_qty")
    kw = {} if good_till is None else {"good_till": good_till}
    body = OB.build(slug=slug, side=side, price=D(str(px)), qty=D(str(qty)),
                    post_only=True, **kw)
    check_child(body, slug)
    return body


def check_child(body: Mapping[str, Any], slug: str) -> None:
    if body.get("participateDontInitiate") is not True:
        raise BatchRefused("child_not_post_only")
    if body.get("marketSlug") != slug:
        raise BatchRefused("child_market_mismatch")
    if "MARKET" in str(body.get("type") or "").upper():
        raise BatchRefused("child_not_limit")


def parse_created(resp: Any, n: int) -> List[str]:
    """Exactly n distinct, non-empty ids in request order, or
    BatchAmbiguous."""
    ids = resp.get("createdOrderIds") if isinstance(resp, Mapping) else None
    if not isinstance(ids, list) or len(ids) != n:
        raise BatchAmbiguous("created_ids_count:%s!=%s" % (
            None if not isinstance(ids, list) else len(ids), n))
    out = [str(i) for i in ids]
    if any(not i or i == "None" for i in out) or len(set(out)) != n:
        raise BatchAmbiguous("created_ids_unreadable")
    return out


def create_many(transport: Any, bodies: List[Mapping[str, Any]]
                ) -> List[str]:
    if not bodies:
        return []
    if len(bodies) > MAX_CHILDREN:
        raise BatchRefused("too_many_children:%d" % len(bodies))
    for b in bodies:
        check_child(b, b.get("marketSlug"))
    try:
        resp = transport.request("POST", CREATE_PATH,
                                 {"orders": [dict(b) for b in bodies]})
    except Exception as exc:                              # noqa: BLE001
        if type(exc).__name__ == "BudgetDeferred":
            raise BatchRefused("deferred_by_request_budget") from exc
        raise BatchAmbiguous("send_failed:%s" % type(exc).__name__) from exc
    return parse_created(resp, len(bodies))


def cancel_many(transport: Any, legs: List[Tuple[str, str]]) -> None:
    """One POST for up to 20 (order id, market slug). The answer is an echo
    and is NOT read as confirmation; the caller reads every order."""
    if not legs or len(legs) > MAX_CHILDREN:
        raise BatchRefused("cancel_children:%d" % len(legs))
    transport.request("POST", CANCEL_PATH, {"orders": [
        {"orderId": str(oid), "marketSlug": str(slug)}
        for oid, slug in legs]})


def _dec(x: Any) -> Optional[D]:
    try:
        if isinstance(x, Mapping):
            x = x.get("value")
        return None if x is None or x == "" else D(str(x))
    except Exception:                                     # noqa: BLE001
        return None


def record_matches(order: Any, body: Mapping[str, Any]) -> Optional[str]:
    """None when the venue's record of one order is the child we sent
    (market, side, wire price, quantity all readable and equal), else why
    not. Nothing is assumed from a field the record does not carry."""
    if not isinstance(order, Mapping):
        return "unreadable"
    o = order.get("order") if isinstance(order.get("order"), Mapping) \
        else order
    if o.get("marketSlug") is None:
        return "no_market"
    if o.get("marketSlug") != body.get("marketSlug"):
        return "market:%s" % o.get("marketSlug")
    side_seen = False
    for k in ("outcomeSide", "intent", "side"):
        if o.get(k) is not None and body.get(k) is not None:
            side_seen = True
            if str(o[k]) != str(body[k]):
                return "%s:%s" % (k, o[k])
    if not side_seen:
        return "no_side"
    px, want = _dec(o.get("price")), _dec(body.get("price"))
    if px is None or want is None:
        return "no_price"
    if px != want:
        return "price:%s" % px
    q = _dec(o.get("quantity") if o.get("quantity") is not None
             else o.get("orderQty"))
    if q is None:
        return "no_quantity"
    if q != _dec(body.get("quantity")):
        return "quantity:%s" % q
    return None


def verify_children(venue: Any, bodies: List[Mapping[str, Any]],
                    ids: List[str]) -> List[Dict[str, Any]]:
    """Exact read of every returned id, in order. One entry per child:
    {"oid", "ok", "rejected", "why", "slug"}. Reads only."""
    out = []
    for body, oid in zip(bodies, ids):
        r = {"oid": oid, "ok": False, "rejected": False, "why": None,
             "slug": body.get("marketSlug")}
        try:
            o = venue.q1._order_status(venue.t, oid)
            r["why"] = record_matches(o, body)
            r["ok"] = r["why"] is None
        except Exception as exc:                          # noqa: BLE001
            rej = getattr(venue.q1, "RejectedNoFill", None)
            if rej is not None and isinstance(exc, rej):
                # terminal, no fill: nothing rests under this id
                r.update(ok=True, rejected=True)
            else:
                r["why"] = "read_failed:%s" % type(exc).__name__
        out.append(r)
    return out


# ---------------------------------------------------------------- engine
def collecting(engine: Any) -> bool:
    return getattr(engine, "_batch_q", None) is not None


def begin(engine: Any) -> None:
    engine._batch_q = []


def hold_why(engine: Any, slug: str) -> Optional[str]:
    """Why this market may not batch a NEW order right now (an earlier
    batch is unresolved), else None."""
    mk = (engine.b.d.get("markets") or {}).get(slug) or {}
    if time.time() < float(mk.get("batch_hold_until") or 0):
        return "batch_unresolved_hold"
    for r in engine.reserved_orders(slug):
        if r.get("state") == "uncertain" and r.get("batch"):
            return "batch_reservation_uncertain"
    return None


def queue(engine: Any, slug: str, side: str, px: Any, qty: Any, stage: str,
          rid: str) -> None:
    """Called by Engine.place AFTER every gate passed and the order was
    reserved. Nothing is sent here."""
    r = engine._reservations().get(rid)
    if r is not None:
        r["batch"] = True
    engine._batch_q.append({"slug": slug, "side": side, "px": px,
                            "qty": qty, "stage": stage, "rid": rid})


def flush(engine: Any, log: Any) -> int:
    """Send what the step queued as one request and book each child.
    Returns the number of orders booked. Raises BatchAmbiguous after
    failing closed (see the module text)."""
    q = getattr(engine, "_batch_q", None) or []
    engine._batch_q = None
    if not q:
        return 0
    v = engine.v
    sent: List[dict] = []
    try:
        from src.pmus_sports_two_sided import order_good_till
        gt = order_good_till()
    except Exception:                                     # noqa: BLE001
        gt = None
    bodies = []
    ls = getattr(engine, "lease", None)
    for c in q:
        try:
            if ls is not None and not ls.held():
                # single-writer lease lost since the child was queued
                raise BatchRefused("writer_lease_not_held")
            # the same local post-only check the single path makes: a bid
            # at or through the ask is not sent
            fresh = v.bbo(c["slug"])
            ask = None if not fresh else (
                D(str(fresh["ask"])) if c["side"] == "YES"
                else D(1) - D(str(fresh["bid"])))
            if ask is None or D(str(c["px"])) >= ask:
                raise BatchRefused("post_only_stale")
            bodies.append(child_body(c["slug"], c["side"], c["px"],
                                     c["qty"], gt))
            sent.append(c)
        except Exception as exc:                          # noqa: BLE001
            engine.release_reservation(c["rid"])
            log("ORDER_NOT_SENT", slug=c["slug"], side=c["side"],
                px=c["px"], qty=c["qty"], stage=c["stage"],
                why="batch_child_refused:%s" % str(exc)[:80],
                err=type(exc).__name__,
                label="no order left the bot; nothing is reserved")
    if not sent:
        return 0
    try:
        engine.b.save()        # reservations durable + in the registry
    except Exception as exc:                              # noqa: BLE001
        # write-ahead: children that cannot be written are not sent
        for c in sent:
            engine.release_reservation(c["rid"])
        log("ORDER_NOT_SENT", children=len(sent),
            why="reservation_not_durable", err=type(exc).__name__,
            label="the reservations could not be written to the book; "
                  "no order left the bot")
        return 0
    log("BATCH_SUBMIT", children=len(sent),
        orders=[{"slug": c["slug"], "side": c["side"], "px": str(c["px"]),
                 "qty": str(c["qty"]), "stage": c["stage"]} for c in sent],
        label="one request; every child passed every gate and is "
              "reserved")
    if ls is not None:
        from src.pmus_sports_two_sided import _lease_confirms
        if not _lease_confirms(ls):
            # PRE-SEND FENCE, reread right before the one POST
            for c in sent:
                engine.release_reservation(c["rid"])
            try:
                engine.b.save()
            except Exception:                             # noqa: BLE001
                pass
            log("ORDER_NOT_SENT", children=len(sent),
                why="writer_lease_not_confirmed_pre_send",
                label="cancel-only: no order left the bot; nothing is "
                      "reserved")
            return 0
    try:
        from src.pmus_request_scheduler import lane
        kind = "completion" if all(_is_completion(c["stage"])
                                   for c in sent) else "opening"
        with lane(getattr(v, "t", None), kind, sent[0]["slug"]):
            # Filter again after durability, preserving child/ack order.
            # Each retry removes at least one child. Never POST between
            # saving a changed reservation set and rechecking the lease.
            while True:
                keep = []
                for body, c in zip(bodies, sent):
                    why = (None if _is_completion(c["stage"]) else
                           engine.rl_gate(c["slug"], c["side"], c["px"], c["qty"]))
                    if why:
                        engine.release_reservation(c["rid"])
                        log("ORDER_NOT_SENT", slug=c["slug"], side=c["side"],
                            stage=c["stage"], why=why)
                    else:
                        keep.append((body, c))
                if len(keep) == len(sent):
                    break
                sent = [c for _, c in keep]
                bodies = [b for b, _ in keep]
                engine.b.save()
                if not sent:
                    return 0
                if ls is not None and not _lease_confirms(ls):
                    raise BatchRefused("writer_lease_not_confirmed_pre_send")
            ids = create_many(v.t, bodies)
    except BatchRefused as exc:
        for c in sent:
            engine.release_reservation(c["rid"])
        log("ORDER_NOT_SENT", children=len(sent), why=str(exc),
            err="BatchRefused",
            label="no order left the bot; nothing is reserved")
        return 0
    except BatchAmbiguous as exc:
        now = time.time()
        for c in sent:
            engine.reservation_uncertain(c["rid"], exc)
            engine.b.m(c["slug"])["batch_hold_until"] = now + HOLD_S
        engine.b.save()
        log("BATCH_AMBIGUOUS", children=len(sent), why=str(exc),
            hold_s=HOLD_S,
            label="outcome unknown: nothing booked, nothing retried; "
                  "every child stays reserved until the venue's orders "
                  "and positions reconcile; open orders read back now")
        try:
            engine.orphan_sweep()          # exact read-back; adopt+cancel
        except Exception as exc2:                         # noqa: BLE001
            log("batch_readback_error", err=str(exc2)[:160])
        raise
    # ---- id order: verified against the venue's own records, per child
    checks = verify_children(v, bodies, ids)
    bad = [r for r in checks if not r["ok"]]
    if bad:
        now = time.time()
        cancelled = []
        for r in checks:
            try:
                v.cancel_fast(r["oid"], r["slug"])
                cancelled.append(r["oid"])
            except Exception as exc2:                     # noqa: BLE001
                log("batch_verify_cancel_error", order_id=r["oid"],
                    err=str(exc2)[:160])
        for c in sent:
            engine.reservation_uncertain(c["rid"], "batch_id_unverified")
            engine.b.m(c["slug"])["batch_hold_until"] = now + HOLD_S
        engine.b.save()
        engine.batch_stats = dict(getattr(engine, "batch_stats", None)
                                  or {})
        engine.batch_stats["unverified"] = \
            engine.batch_stats.get("unverified", 0) + 1
        log("BATCH_ID_ORDER_UNVERIFIED", children=len(sent), ids=ids,
            failed=[{"order_id": r["oid"], "why": r["why"]} for r in bad],
            cancel_sent=cancelled,
            label="the venue's record of a returned id is not the child "
                  "sent in that position (or could not be read): every "
                  "returned id cancelled by id, nothing booked from the "
                  "answer, nothing re-sent, safety latch set")
        try:
            engine.latch("BATCH_ID_ORDER_UNVERIFIED",
                         failed=";".join("%s=%s" % (r["oid"], r["why"])
                                         for r in bad)[:300])
        except Exception as exc2:                         # noqa: BLE001
            log("batch_latch_error", err=str(exc2)[:160])
        try:
            engine.orphan_sweep()          # exact read-back; adopt+cancel
        except Exception as exc2:                         # noqa: BLE001
            log("batch_readback_error", err=str(exc2)[:160])
        raise BatchAmbiguous("id_order_unverified:%s" % bad[0]["why"])
    n = 0
    for c, oid, chk in zip(sent, ids, checks):
        mk = engine.b.m(c["slug"])
        mk["orders"][oid] = {"side": c["side"], "px": str(c["px"]),
                             "qty": str(c["qty"]), "filled": "0",
                             "open": not chk["rejected"],
                             "stage": c["stage"],
                             "placed_at": time.time(), "batch": True,
                             "id_verified": True}
        if chk["rejected"]:
            mk["orders"][oid]["rejected"] = True
        engine.release_reservation(c["rid"])     # the book holds it now
        if mk.get("phase_now"):
            mk["orders"][oid]["phase"] = mk["phase_now"]
            engine._phase_count(mk, mk["phase_now"], "orders", 1)
        engine.b.d["own_order_ids"].append(oid)
        log("ORDER", slug=c["slug"], side=c["side"], px=c["px"],
            qty=c["qty"], stage=c["stage"], order_id=oid,
            phase=mk.get("phase_now"), batch=len(sent),
            id_verified=True, rejected=chk["rejected"] or None,
            **(engine.rl_order_meta(c["slug"], c["side"], c["px"])
               if hasattr(engine, "rl_order_meta") else {}),
            **(engine.rn1_size_meta(mk, c["side"], c["px"], c["qty"],
                                    c["stage"])
               if hasattr(engine, "rn1_size_meta") else {}))
        n += 1
    engine.b.save()
    engine.batch_stats = dict(getattr(engine, "batch_stats", None) or {})
    engine.batch_stats["batches"] = engine.batch_stats.get("batches", 0) + 1
    engine.batch_stats["orders"] = engine.batch_stats.get("orders", 0) + n
    engine.batch_stats["verified"] = \
        engine.batch_stats.get("verified", 0) + n
    return n


def _is_completion(stage: Any) -> bool:
    try:
        from src.pmus_sports_two_sided import is_completion_stage
        return bool(is_completion_stage(stage))
    except Exception:                                     # noqa: BLE001
        return False


def cancel_legs(venue: Any, slug: str, legs: list) -> Optional[list]:
    """ONE batched cancel for these own legs of one market, then the exact
    final state of every leg (the same poll cancel_fast makes). Returns
    [(oid, status | None, error | None)], or None when the batched POST
    itself could not be made (the caller then cancels each leg singly)."""
    try:
        from src.pmus_request_scheduler import lane
        with lane(getattr(venue, "t", None), "cancel", slug):
            cancel_many(venue.t, [(oid, slug) for oid, _o in legs])
    except Exception:                                     # noqa: BLE001
        return None
    out = []
    for oid, _o in legs:
        try:
            last = None
            with lane(getattr(venue, "t", None), "cancel", slug):
                for _ in range(12):
                    try:
                        o = venue.q1._order_status(venue.t, oid)
                    except venue.q1.RejectedNoFill:
                        last = {"qty": D(0), "px": None, "open": False,
                                "state": "REJECTED"}
                        break
                    last = venue.status_from(o)
                    if not last["open"]:
                        break
                    time.sleep(0.1)
            out.append((oid, last, None))
        except Exception as exc:                          # noqa: BLE001
            out.append((oid, None, exc))
    return out


def pending_intents(book: Any) -> list:
    """Orders reserved but not yet answered by the venue, for the watchdog
    registry (no id exists yet)."""
    out = []
    for rid, r in ((book.d.get("acct_reservations") or {}).items()):
        if r.get("batch"):
            out.append({"reservation": rid, "market": r.get("slug"),
                        "side": r.get("side"), "price": r.get("px"),
                        "qty": r.get("qty"), "stage": r.get("stage"),
                        "state": r.get("state")})
    return out
