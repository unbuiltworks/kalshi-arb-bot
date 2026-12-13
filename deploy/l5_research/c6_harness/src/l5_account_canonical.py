"""ONE account-wide lifetime loss figure, and ONE aggregate exposure gate,
for every lane on the shared venue account. PURE AND FAIL-CLOSED.

OWNER 2026-12-07: "Establish one canonical account-wide lifetime loss
calculation using the existing accounting anchor. Reconcile the $11.10
discrepancy between the sports and BTC5m loss calculations. Do not reset the
anchor, raise the ceiling or double-count losses." and "Prepare shared
atomic capital and exposure reservations using the existing account
infrastructure. Include outstanding and uncertain orders across both lanes.
Do not enable concurrent live trading until aggregate risk enforcement is
verified."

THIS FILE IS BYTE-IDENTICAL ON EVERY LANE'S BRANCH. It imports nothing but
the standard library, reads no clock and no file, and writes nothing: no
anchor, ceiling, cap or ledger can be changed from here. Both switches are
OFF unless set to exactly "1", and with both off no lane calls anything in
this file.

PART 1 -- `canonical_lifetime`
------------------------------
The two lanes judged one ceiling on two totals (2026-12-07: sports
-79.4351, BTC5m -90.5407). The canonical figure is, since the account
ledger's EXISTING re-anchor:

    booked ledger                       the publisher's lifetime figure
  + every lane's losses the ledger      per MARKET, never a lane total, so
    does not hold yet                   the same market cannot be counted
                                        by the ledger and by a lane
  + venue-confirmed losses the ledger   the venue-basis report's downward
    lacks                               adjustment
  - what two of those say about the     a market named both by a lane and
    SAME market                         by the venue report counts ONCE,
                                        at the WORSE of the two figures

WHAT IS DELIBERATELY NOT IN IT.
  * An UPWARD venue difference (the ledger more pessimistic than the venue)
    is reported and never netted. The venue-basis module's own rule is that
    an upward difference "is pending the owner's existing correction paths
    and is never netted against a downward one"; once the owner applies one
    of those paths the gain is in the BOOKED figure and so arrives here by
    itself, with no second route. A lane's own unbooked gain is treated the
    same way. This is one-sided on purpose: a figure that bounds losses may
    over-state them and may never under-state them.
  * Rewards and rebates. The ceiling is defined on the ledger's realized
    trading result (`lifetime_realized_usd` against
    `cumulative_loss_ceiling_usd`); a reward is a separate cash row and is
    not in either. Per-fill fees and per-fill rebates are inside the venue
    result (payout - cost - fees) and are therefore inside the venue
    adjustment, once.
  * Anything estimated. Mark-to-market enters only as a lane's own
    declared loss on a market the ledger has not booked, and is dropped
    the moment the ledger books that market.

WHAT A DUPLICATE IS, AND WHAT CANNOT BE PROVEN. A lane's component for a
market and the venue report's downward figure for the same market are two
measurements of one quantity (true result minus booked result). Where the
report names the market the overlap is removed exactly. Where the report
publishes only totals -- which is what the account service publishes today
-- nothing can be matched, so NOTHING is removed and the most that could be
a duplicate is stated as `possible_duplicate_upper_bound_usd`. An unproven
duplicate stays counted.

PART 2 -- `aggregate_gate`, `lane_block`, `LaneHolds`
-----------------------------------------------------
The lanes are separate services with separate volumes: a lock file is not
shared between them, and every existing cross-service channel is a
read-only GET (the order registries, the account-risk record). There is no
place on the existing infrastructure where two services can take one lock,
so a reservation that is atomic ACROSS services does not exist here and is
not pretended.

What bounds the aggregate without one is the split the lanes already
carry: `L5_ACCOUNT_MAX_EXPOSURE_USD` divided by `L5_ACCOUNT_LANES`,
floored to the cent. Disjoint shares cannot sum past the cap whatever the
timing. This gate makes that an ENFORCED account-level fact instead of a
per-service assumption:

  1. each lane publishes, on the registry it already serves, its cap, its
     lane count and its held dollars: resting orders, submissions whose
     outcome is unknown, and unsettled filled inventory;
  2. before a new order, a lane refuses unless its own held dollars plus
     the order fit its share (decided inside the lane, where it IS atomic);
  3. and refuses unless EVERY other lane's record is readable, fresh, names
     the same cap and lane count, and is itself inside its share -- so a
     lane running with a different cap, a missing split or a stale record
     stops the others rather than being trusted;
  4. and refuses unless own + order + every other lane's held dollars fit
     the account cap, with any lane that is counted but not read charged
     its whole share.

Everything unreadable refuses. Nothing here releases, expires or grants.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import urllib.request
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

D = Decimal
ZERO = D("0")
CENT = D("0.01")

# ------------------------------------------------------------- switches
#: both default OFF; only the exact string "1" turns one on.
LIFETIME_ENV = "L5_CANONICAL_LIFETIME"
AGGREGATE_ENV = "L5_ACCOUNT_AGGREGATE_RESERVATION"
#: the registry URLs of the OTHER lanes on this account, comma-separated.
#: Configuration, not a limit. Required by either switch.
PEER_URLS_ENV = "L5_PEER_LANE_URLS"
#: optional pin: the ledger's re-anchor time the owner expects. When set, a
#: published anchor that differs REFUSES -- a re-anchor that happened
#: without the owner's knowledge must not be read as room.
ANCHOR_PIN_ENV = "L5_CANONICAL_ANCHOR_UTC"

#: the existing limits, read by their existing names. No value is defined
#: here.
ACCOUNT_CAP_ENV = "L5_ACCOUNT_MAX_EXPOSURE_USD"
ACCOUNT_LANES_ENV = "L5_ACCOUNT_LANES"
MAX_ACCOUNT_LANES = 16

#: the key each lane adds to the registry document it already serves.
BLOCK_KEY = "account_lane"
#: the same freshness bound the account-risk record is held to.
PEER_MAX_AGE_S = 30.0

#: how a lane's per-market losses relate to the ledger's bookings.
#:   SETTLED: settled results, ALREADY net of whatever the ledger booked for
#:     that market (min(0, own - booked), or min(0, own) when unbooked).
#:   MARK: today's mark-to-market on open markets; dropped here for any
#:     market the ledger has booked.
BASIS_SETTLED = "SETTLED_NET_OF_BOOKING"
BASIS_MARK = "MARK_TODAY_DROP_IF_BOOKED"
BASES = (BASIS_SETTLED, BASIS_MARK)

VENUE_REPORT = "REPORT"
#: half the ledger's 4dp, as the venue-basis module agrees figures.
TOLERANCE = D("0.00005")


def _on(name: str, env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get(name, "") or "").strip() == "1"


def lifetime_on(env: Optional[Mapping[str, str]] = None) -> bool:
    return _on(LIFETIME_ENV, env)


def aggregate_on(env: Optional[Mapping[str, str]] = None) -> bool:
    return _on(AGGREGATE_ENV, env)


def dec(v: Any) -> Optional[Decimal]:
    if isinstance(v, Decimal):
        return v if v.is_finite() else None
    if v is None or isinstance(v, bool):
        return None
    try:
        x = D(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return x if x.is_finite() else None


def _when(v: Any) -> Optional[dt.datetime]:
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo is not None else None


def peer_urls(env: Optional[Mapping[str, str]] = None) -> List[str]:
    e = os.environ if env is None else env
    return [u.strip() for u in str(e.get(PEER_URLS_ENV, "") or "").split(",")
            if u.strip()]


def fetch_json(url: str, timeout: float = 3.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as r:   # noqa: S310
        return json.loads(r.read().decode("utf-8"))


def fetch_peers(urls: Iterable[str],
                fetch: Optional[Callable[[str], Any]] = None) -> List[Any]:
    """One entry per URL, in order: the document, or None when it could not
    be read. Never raises; None refuses at every reader below."""
    out: List[Any] = []
    for u in urls:
        try:
            out.append((fetch or fetch_json)(u))
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            out.append(None)
    return out


# ====================================================================
# PART 1: the canonical lifetime figure
# ====================================================================

def booked_markets(risk: Mapping[str, Any]) -> set:
    """Every market the ledger says it has booked, from all three places it
    names them. A market in any of them is inside the booked figure."""
    out = {str(m) for m in (risk.get("retired_markets") or [])}
    rr = risk.get("retired_results_utc_day")
    res = rr.get("results") if isinstance(rr, Mapping) else None
    if isinstance(res, Mapping):
        out |= {str(m) for m in res}
    lb = risk.get("lifetime_basis")
    since = lb.get("results_since_rebase") if isinstance(lb, Mapping) else None
    if isinstance(since, Mapping):
        out |= {str(m) for m in since}
    return out


def _venue_rows(summary: Mapping[str, Any], extra: Any
                ) -> Optional[Dict[str, Decimal]]:
    """market -> downward figure (< 0) for every market the report NAMES,
    or None when it names none. Three accepted shapes, most complete first:
    a caller-supplied row list (offline reconciliation from the service's
    log), `downward_by_market`, `largest_differences`."""
    src = extra
    if src is None:
        src = summary.get("downward_by_market")
    if src is None:
        src = summary.get("largest_differences")
    rows: Dict[str, Decimal] = {}
    if isinstance(src, Mapping):
        items = [{"market": k, "difference": v} for k, v in src.items()]
    elif isinstance(src, (list, tuple)):
        items = list(src)
    else:
        return None
    for r in items:
        if not isinstance(r, Mapping) or not str(r.get("market") or ""):
            return None                    # one unreadable row: use none
        v = dec(r.get("difference"))
        if v is None:
            return None
        if v < ZERO:
            m = str(r["market"])
            if m in rows:
                return None                # a market listed twice
            rows[m] = v
    return rows


def canonical_lifetime(risk: Any, *, lanes: Any,
                       venue_rows: Any = None,
                       expected_anchor_utc: Any = None) -> Dict[str, Any]:
    """The account-wide lifetime result since the ledger's existing
    re-anchor, itemised, with no market counted twice.

    `risk`  the published `account_risk` record.
    `lanes` {lane name: {"basis": BASIS_*, "by_market": {market: usd <= 0}}}
            for EVERY lane on the account, the caller's own included. The
            answer does not depend on which lane is asking.
    `venue_rows` optional per-market venue differences when the record
            carries totals only.

    ok False (with `reason`, and no figure) on anything unreadable. ok True
    carries `lifetime_usd`, `ceiling_usd`, `room_usd` and `would_halt`
    (the existing test: -lifetime >= ceiling). The ceiling and the anchor
    are read and returned exactly as published.
    """
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=reason, lifetime_usd=None,
                    room_usd=None)

    if not isinstance(risk, Mapping):
        return no("ACCOUNT_RISK_NOT_PUBLISHED")
    if not risk.get("readable"):
        return no("ACCOUNT_RISK_SAYS_UNREADABLE")
    life = dec(risk.get("lifetime_realized_usd"))
    cum = dec(risk.get("cumulative_loss_ceiling_usd"))
    if life is None or cum is None or cum <= ZERO:
        return no("ACCOUNT_RISK_FIGURES_UNREADABLE")

    # ---- the anchor: read, reported, optionally pinned, never written
    lb = risk.get("lifetime_basis")
    anchor = {"rebased_at_utc": None, "cash_read_utc": None,
              "basis_reconciled": None}
    if isinstance(lb, Mapping):
        anchor = {"rebased_at_utc": lb.get("rebased_at_utc"),
                  "cash_read_utc": lb.get("cash_read_utc"),
                  "basis_reconciled": lb.get("reconciled") is True}
    if expected_anchor_utc is not None and str(expected_anchor_utc).strip():
        want, got = _when(expected_anchor_utc), _when(anchor["rebased_at_utc"])
        if want is None:
            return no("ANCHOR_PIN_UNREADABLE")
        if got is None:
            return no("ANCHOR_NOT_PUBLISHED", anchor=anchor)
        if got != want:
            return no("ANCHOR_DIFFERS_FROM_PIN", anchor=anchor,
                      expected_anchor_utc=str(expected_anchor_utc))

    # ---- lane components, per market, de-duplicated against the ledger
    if not isinstance(lanes, Mapping) or not lanes:
        return no("LANE_COMPONENTS_NOT_SUPPLIED")
    booked = booked_markets(risk)
    comp: Dict[str, Decimal] = {}
    by_lane: Dict[str, Dict[str, Any]] = {}
    twice: List[str] = []
    for lane in sorted(str(k) for k in lanes):
        ub = lanes.get(lane)
        if not isinstance(ub, Mapping) or ub.get("basis") not in BASES \
                or not isinstance(ub.get("by_market"), Mapping):
            return no("LANE_COMPONENT_UNREADABLE", lane=lane)
        total, n, dropped = ZERO, 0, 0
        for m in sorted(str(k) for k in ub["by_market"]):
            v = dec(ub["by_market"].get(m))
            if v is None or v > ZERO or not m:
                #: a gain is never a component; one here means the lane's
                #: record is not what this function was told it is.
                return no("LANE_COMPONENT_UNREADABLE", lane=lane, market=m)
            if v == ZERO:
                continue
            if ub["basis"] == BASIS_MARK and m in booked:
                dropped += 1               # the ledger holds this market
                continue
            if m in comp:
                #: two lanes naming one market: once, at the worse figure
                twice.append(m)
                comp[m] = min(comp[m], v)
            else:
                comp[m] = v
            total += v
            n += 1
        by_lane[lane] = {"basis": ub["basis"], "declared_usd": str(total),
                         "markets": n, "dropped_as_booked": dropped}
    comp_total = sum(comp.values(), ZERO)

    # ---- venue-confirmed losses the ledger lacks
    vb = risk.get("venue_basis")
    if not isinstance(vb, Mapping):
        return no("VENUE_BASIS_NOT_PUBLISHED")
    if str(vb.get("state")) != VENUE_REPORT:
        return no("VENUE_BASIS_STATE_%s" % str(vb.get("state"))[:24])
    sm = vb.get("summary")
    if not isinstance(sm, Mapping):
        return no("VENUE_BASIS_NO_COMPLETED_PASS")
    down = dec(sm.get("downward_adjustment_usd"))
    if down is None or down > ZERO:
        return no("VENUE_BASIS_FIGURE_UNREADABLE")
    up = dec(sm.get("upward_difference_pending_usd"))

    rows = _venue_rows(sm, venue_rows)
    rows_used = False
    removed = ZERO
    overlap: Dict[str, str] = {}
    unlisted = down
    if rows is not None:
        listed = sum(rows.values(), ZERO)
        if listed < down - TOLERANCE:
            #: the rows say more than the total they are rows of. Neither
            #: is trusted to remove anything.
            rows = None
        else:
            rows_used = True
            unlisted = min(ZERO, down - listed)
            for m in sorted(set(rows) & set(comp)):
                #: the less negative of the two is the part counted twice
                dup = max(rows[m], comp[m])
                removed += dup
                overlap[m] = str(dup)
    if rows_used:
        outside = sum((v for m, v in comp.items() if m not in rows), ZERO)
        possible = max(unlisted, outside)          # both <= 0: the smaller
    else:
        possible = max(down, comp_total)

    total = life + comp_total + down - removed
    room = cum + total
    return {
        "ok": True, "reason": None,
        "lifetime_usd": str(total), "ceiling_usd": str(cum),
        "room_usd": str(room), "would_halt": bool(-total >= cum),
        "booked_ledger_usd": str(life),
        "lane_losses_not_in_ledger_usd": str(comp_total),
        "lanes": by_lane,
        "markets_named_by_two_lanes": sorted(set(twice)),
        "venue_losses_ledger_lacks_usd": str(down),
        "duplicates_removed_usd": str(removed),
        "duplicates_removed_by_market": overlap,
        "venue_rows_used": rows_used,
        "venue_unlisted_usd": str(unlisted),
        #: counted, and possibly the same loss twice: nothing proves it
        "possible_duplicate_upper_bound_usd": str(possible),
        "lifetime_if_every_possible_duplicate_is_one_usd":
            str(total - possible),
        #: reported, never netted (see the module text)
        "venue_upward_pending_not_counted_usd":
            None if up is None else str(up),
        "rewards_and_rebates": "NOT_INCLUDED",
        "anchor": anchor,
        "labels": ("booked ledger + per-market lane losses the ledger does "
                   "not hold + venue-confirmed losses the ledger lacks, "
                   "less what a lane and the venue report say about the "
                   "same market. Upward differences, unbooked gains and "
                   "rewards are not netted. Nothing here was applied to "
                   "any ledger, anchor or limit."),
    }


def campaign_allowance(room_usd: Any, max_loss_usd: Any) -> Dict[str, Any]:
    """Does a campaign that may lose up to `max_loss_usd` fit under the
    ceiling, and if not, by exactly how much it does not. A STATEMENT: an
    allowance is the owner's decision and nothing here grants one."""
    room, loss = dec(room_usd), dec(max_loss_usd)
    if room is None or loss is None or loss < ZERO:
        return {"ok": False, "reason": "FIGURES_UNREADABLE"}
    short = max(ZERO, loss - room)
    return {"ok": True, "reason": None, "room_usd": str(room),
            "campaign_max_loss_usd": str(loss), "fits": short == ZERO,
            "allowance_required_usd": str(short)}


# ====================================================================
# PART 2: the aggregate exposure gate
# ====================================================================

def account_cap(env: Optional[Mapping[str, str]] = None) -> Optional[Decimal]:
    e = os.environ if env is None else env
    cap = dec(e.get(ACCOUNT_CAP_ENV))
    return cap if cap is not None and cap >= ZERO else None


def account_lanes(env: Optional[Mapping[str, str]] = None) -> Optional[int]:
    """Unset is one lane; anything that is not 1..16 is None (refuse)."""
    e = os.environ if env is None else env
    raw = str(e.get(ACCOUNT_LANES_ENV, "") or "").strip()
    if not raw:
        return 1
    if not raw.isdigit():
        return None
    n = int(raw)
    return n if 1 <= n <= MAX_ACCOUNT_LANES else None


def lane_share(cap: Optional[Decimal], lanes: Optional[int]
               ) -> Optional[Decimal]:
    """The existing split, condition for condition: the cap divided by the
    lane count, floored to the cent; one lane is the cap untouched."""
    if cap is None or lanes is None:
        return None
    if lanes == 1:
        return cap
    return (cap / D(lanes)).quantize(CENT, rounding=ROUND_DOWN)


def lane_block(*, lane: Any, now: dt.datetime, resting_usd: Any,
               uncertain_usd: Any, inventory_usd: Any,
               unbooked_losses: Any = None,
               env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """What one lane publishes about itself. `readable` False whenever any
    figure cannot be established -- never a zero in its place.

      resting_usd    notional of orders believed resting at the venue
      uncertain_usd  notional of submissions whose outcome is unknown
                     (in flight, or sent with no definite answer and not
                     yet reconciled)
      inventory_usd  unsettled filled cost still at risk
    """
    cap, lanes = account_cap(env), account_lanes(env)
    share = lane_share(cap, lanes)
    r, u, i = dec(resting_usd), dec(uncertain_usd), dec(inventory_usd)
    name = str(lane or "").strip()
    base = {"lane": name, "as_of_utc": now.isoformat(), "version": 1,
            "account_cap_usd": None if cap is None else str(cap),
            "account_lanes": lanes,
            "lane_cap_usd": None if share is None else str(share),
            "unbooked_losses": unbooked_losses}
    if not name or None in (r, u, i) or min(r, u, i) < ZERO:
        return dict(base, readable=False, reason="LANE_FIGURES_UNREADABLE")
    return dict(base, readable=True, reason=None, resting_usd=str(r),
                uncertain_usd=str(u), inventory_usd=str(i),
                held_usd=str(r + u + i))


def _peer(doc: Any, *, now: dt.datetime, own_lane: str,
          cap: Decimal, lanes: int) -> Dict[str, Any]:
    """One other lane's record, verified, or the reason it is refused."""
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=reason)

    blk = doc.get(BLOCK_KEY) if isinstance(doc, Mapping) else None
    if not isinstance(blk, Mapping):
        return no("PEER_UNREADABLE" if not isinstance(doc, Mapping)
                  else "PEER_PUBLISHES_NO_ACCOUNT_LANE")
    name = str(blk.get("lane") or "").strip()
    if not name or name == own_lane:
        return no("PEER_LANE_NAME", lane=name)
    at = _when(blk.get("as_of_utc"))
    if at is None:
        return no("PEER_UNDATED", lane=name)
    age = (now - at).total_seconds()
    if age > PEER_MAX_AGE_S or age < -5:
        return no("PEER_STALE", lane=name, age_s=round(age, 1))
    if blk.get("readable") is not True:
        return no("PEER_SAYS_UNREADABLE", lane=name)
    pcap = dec(blk.get("account_cap_usd"))
    if pcap is None or pcap != cap or blk.get("account_lanes") != lanes \
            or isinstance(blk.get("account_lanes"), bool):
        return no("PEER_CAP_OR_LANES_DIFFER", lane=name,
                  peer_cap_usd=blk.get("account_cap_usd"),
                  peer_lanes=blk.get("account_lanes"))
    r, u, i = (dec(blk.get("resting_usd")), dec(blk.get("uncertain_usd")),
               dec(blk.get("inventory_usd")))
    if None in (r, u, i) or min(r, u, i) < ZERO:
        return no("PEER_FIGURES_UNREADABLE", lane=name)
    return {"ok": True, "reason": None, "lane": name, "held": r + u + i,
            "not_in_ledger": r + u, "age_s": round(age, 1),
            "unbooked_losses": blk.get("unbooked_losses")}


def peer_components(peers: Iterable[Any], *, now: dt.datetime,
                    own_lane: str) -> Dict[str, Any]:
    """{"ok", "lanes": {name: unbooked_losses}} from the other lanes'
    records, for `canonical_lifetime`. Freshness and identity are held to
    the same standard as the gate; the exposure figures are not read."""
    out: Dict[str, Any] = {}
    n = 0
    for doc in peers:
        n += 1
        blk = doc.get(BLOCK_KEY) if isinstance(doc, Mapping) else None
        if not isinstance(blk, Mapping):
            return {"ok": False, "reason": "PEER_UNREADABLE"}
        name = str(blk.get("lane") or "").strip()
        at = _when(blk.get("as_of_utc"))
        if not name or name == own_lane or name in out:
            return {"ok": False, "reason": "PEER_LANE_NAME", "lane": name}
        if at is None:
            return {"ok": False, "reason": "PEER_UNDATED", "lane": name}
        age = (now - at).total_seconds()
        if age > PEER_MAX_AGE_S or age < -5:
            return {"ok": False, "reason": "PEER_STALE", "lane": name}
        if not isinstance(blk.get("unbooked_losses"), Mapping):
            return {"ok": False, "reason": "PEER_LOSSES_NOT_PUBLISHED",
                    "lane": name}
        out[name] = blk["unbooked_losses"]
    if n == 0:
        return {"ok": False, "reason": "NO_PEER_CONFIGURED",
                "env": PEER_URLS_ENV}
    return {"ok": True, "reason": None, "lanes": out}


def aggregate_gate(*, own: Any, peers: Iterable[Any], need_usd: Any,
                   now: dt.datetime, drawdown_capacity_usd: Any = None,
                   env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """May this lane commit `need_usd` more? See the module text, steps
    2-4. `own` is this lane's `lane_block`; `peers` the fetched registry
    documents of every other lane (None where a fetch failed).

    `drawdown_capacity_usd`, when given, is what the account's drawdown
    limit still allows AFTER this lane's own commitments; the other lanes'
    resting and uncertain dollars -- which the published drawdown figure
    does not contain -- then come off it as well.
    """
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=reason)

    need = dec(need_usd)
    if need is None or need < ZERO:
        return no("NEED_UNREADABLE")
    cap, lanes = account_cap(env), account_lanes(env)
    share = lane_share(cap, lanes)
    if cap is None or lanes is None or share is None:
        return no("ACCOUNT_CAP_OR_LANES_UNREADABLE")
    if not isinstance(own, Mapping) or own.get("readable") is not True:
        return no("OWN_LANE_UNREADABLE")
    name = str(own.get("lane") or "").strip()
    held = dec(own.get("held_usd"))
    if not name or held is None or held < ZERO:
        return no("OWN_LANE_UNREADABLE")
    peers = list(peers)
    if not peers:
        return no("NO_PEER_CONFIGURED", env=PEER_URLS_ENV)
    if lanes < 1 + len(peers):
        #: the split must count at least the lanes that exist, or the
        #: shares sum past the cap.
        return no("ACCOUNT_LANES_BELOW_LANE_COUNT", account_lanes=lanes,
                  lanes_known=1 + len(peers))
    seen = {name}
    peer_held = peer_loose = ZERO
    report: Dict[str, str] = {}
    for doc in peers:
        p = _peer(doc, now=now, own_lane=name, cap=cap, lanes=lanes)
        if not p["ok"]:
            return no("OTHER_LANE:%s" % p["reason"],
                      **{k: v for k, v in p.items()
                         if k not in ("ok", "reason")})
        if p["lane"] in seen:
            return no("OTHER_LANE:PEER_LANE_NAME", lane=p["lane"])
        seen.add(p["lane"])
        if p["held"] > share:
            return no("OTHER_LANE:PEER_OVER_ITS_SHARE", lane=p["lane"],
                      held_usd=str(p["held"]), lane_cap_usd=str(share))
        peer_held += p["held"]
        peer_loose += p["not_in_ledger"]
        report[p["lane"]] = str(p["held"])
    #: a lane the split counts and nobody read is charged its whole share
    unread = D(lanes - 1 - len(peers)) * share
    out = {"lane": name, "account_cap_usd": str(cap), "account_lanes": lanes,
           "lane_cap_usd": str(share), "own_held_usd": str(held),
           "need_usd": str(need), "other_lanes_held_usd": report,
           "unread_lanes_charged_usd": str(unread),
           "aggregate_if_admitted_usd":
               str(held + need + peer_held + unread)}
    if held + need > share:
        return no("LANE_SHARE", **out)
    if held + need + peer_held + unread > cap:
        return no("ACCOUNT_CAP", **out)
    if drawdown_capacity_usd is not None:
        left = dec(drawdown_capacity_usd)
        if left is None:
            return no("DRAWDOWN_CAPACITY_UNREADABLE", **out)
        out["drawdown_capacity_after_other_lanes_usd"] = str(
            left - peer_loose)
        if need + peer_loose > left:
            return no("DRAWDOWN_CAPACITY", **out)
    return dict(out, ok=True, reason=None)


class LaneHolds:
    """One lane's holds, with the decision and the hold taken together.

    A lane's own durable order ledger remains the record of what it has at
    risk; this is the same rule in its smallest form, for the one step that
    must not be split: DECIDE AND HOLD under one lock, so two orders in one
    lane cannot both be told there is room that only one can have.

      reserve    before the venue is called        -> IN_FLIGHT
      commit     the venue acknowledged the order  -> RESTING
      uncertain  sent, no definite answer          -> UNCERTAIN
      release    RESTING / IN_FLIGHT: a definite terminal answer.
                 UNCERTAIN: only with `reconciled=True`, the caller's
                 statement that a venue read newer than the send proved it
                 left nothing behind. Otherwise it STAYS HELD.

    Nothing expires. A hold that is never released refuses new orders,
    which is the safe direction.
    """
    IN_FLIGHT, RESTING, UNCERTAIN = "IN_FLIGHT", "RESTING", "UNCERTAIN"

    def __init__(self, lane: str,
                 env: Optional[Mapping[str, str]] = None) -> None:
        self.lane, self._env = str(lane), env
        self._lock = threading.Lock()
        self._holds: Dict[str, Dict[str, Any]] = {}

    def _sum(self, *states: str) -> Decimal:
        return sum((h["usd"] for h in self._holds.values()
                    if h["state"] in states), ZERO)

    def block(self, now: dt.datetime, inventory_usd: Any = 0,
              unbooked_losses: Any = None) -> Dict[str, Any]:
        with self._lock:
            return self._block(now, inventory_usd, unbooked_losses)

    def _block(self, now: dt.datetime, inventory_usd: Any,
               unbooked_losses: Any) -> Dict[str, Any]:
        return lane_block(
            lane=self.lane, now=now, env=self._env,
            resting_usd=self._sum(self.RESTING),
            uncertain_usd=self._sum(self.IN_FLIGHT, self.UNCERTAIN),
            inventory_usd=inventory_usd, unbooked_losses=unbooked_losses)

    def reserve(self, key: Any, usd: Any, *, now: dt.datetime,
                peers: Callable[[], Iterable[Any]],
                inventory_usd: Any = 0,
                drawdown_capacity_usd: Any = None) -> Dict[str, Any]:
        k, amt = str(key or "").strip(), dec(usd)
        if not k or amt is None or amt <= ZERO:
            return {"ok": False, "reason": "HOLD_UNREADABLE"}
        #: THE OTHER LANES ARE READ BEFORE THE LOCK IS TAKEN, never under
        #: it. Their records are another service's and are as old as the
        #: read whichever side of the lock it happens on, so nothing is
        #: lost; but a lane that held its own lock while waiting on a lane
        #: that is doing the same would stop both (seen in this module's
        #: own two-lane test before this line moved). The lock covers what
        #: must be one step: this lane's own total, the decision, the hold.
        try:
            got = list(peers())
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return {"ok": False, "reason": "OTHER_LANE:PEER_UNREADABLE"}
        with self._lock:
            if k in self._holds:
                #: the same order asking twice is not two risks
                return {"ok": True, "reason": None, "already_held": True}
            v = aggregate_gate(
                own=self._block(now, inventory_usd, None), peers=got,
                need_usd=amt, now=now, env=self._env,
                drawdown_capacity_usd=drawdown_capacity_usd)
            if v.get("ok"):
                self._holds[k] = {"usd": amt, "state": self.IN_FLIGHT}
            return v

    def commit(self, key: Any) -> bool:
        with self._lock:
            h = self._holds.get(str(key))
            if h is None:
                return False
            h["state"] = self.RESTING
            return True

    def uncertain(self, key: Any) -> bool:
        with self._lock:
            h = self._holds.get(str(key))
            if h is None:
                return False
            h["state"] = self.UNCERTAIN
            return True

    def release(self, key: Any, *, reconciled: bool = False) -> bool:
        with self._lock:
            h = self._holds.get(str(key))
            if h is None:
                return True
            if h["state"] == self.UNCERTAIN and reconciled is not True:
                return False               # held until proven gone
            del self._holds[str(key)]
            return True

    def held_usd(self) -> Decimal:
        with self._lock:
            return self._sum(self.IN_FLIGHT, self.RESTING, self.UNCERTAIN)
