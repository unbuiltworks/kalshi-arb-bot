"""THE VENUE-AUTHORITATIVE LOSS FIGURE. PURE, STDLIB ONLY, FAIL-CLOSED.

OWNER 2026-12-08 (issue #251): one loss figure, published by the existing
account service (`l5-pmus-live`) and consumed identically by every lane.
Design: analysis/l5/account_journal/VENUE_AUTHORITATIVE_DESIGN.md.

Sports consumer with opt-in compatibility for the pinned account publisher.
The local authorization and publisher compute path remain unchanged.

    worst-case equity  = venue buying power (resting buys' holds are already
                         out of it, i.e. valued at their worst case, 0)
                       + sum over markets of the inventory's minimum
                         settlement payoff (0 when positions are not read:
                         a lower bound, never an overstatement)
    change             = worst-case equity - PINNED anchor cash
    non-trade flows    = every classified cash row since the PINNED anchor
                         (capital, promotional bonus, transfers, rebates)
    trading only       = change - non-trade flows + register reserves (<= 0)
    lifetime figure    = min(0, trading only)        (gains are never netted)
    headroom           = ceiling + lifetime figure   (<= ceiling, always)

Incentives (rebate rows + transfers matched to PAID earnings) are reported
beside it and never raise headroom. The anchor is a constant of this file:
no rebate entry, ledger anchor or "newest rebase time" is read, so nothing
appended to the ledger can reinterpret history.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Mapping, Optional

D = Decimal
ZERO = D("0")

SCHEMA = "l5-venue-authoritative/1"
BLOCK_KEY = "venue_authoritative"
HASH_KEY = "content_sha256"

#: THE PINNED ANCHOR (owner-accepted re-anchor residual-zeroing-20261116).
ANCHOR_UTC = "2026-11-16T00:11:52Z"
ANCHOR_CASH_USD = D("338.3456")
#: the authorized lifetime ceiling. A published ceiling above it refuses; a
#: lower one is honoured (tighter is always allowed).
AUTHORIZED_CEILING_USD = D("85")

#: lane switch: OFF (default) | SHADOW (report only) | ENFORCE
LANE_MODE_ENV = "L5_VENUE_AUTHORITATIVE"
OFF, SHADOW, ENFORCE = "OFF", "SHADOW", "ENFORCE"

BLOCK_MAX_AGE_S = 30.0
FUTURE_SLACK_S = 5.0
CASH_MAX_AGE_S = 300.0
JOURNAL_PASS_MAX_AGE_S = 1800.0
JOURNAL_FULL_MAX_AGE_S = 86400.0
POSITIONS_MAX_AGE_S = 300.0

EXTERNAL_CAPITAL = "EXTERNAL_CAPITAL"
INTERNAL_TRANSFER = "INTERNAL_TRANSFER"
PROMOTIONAL_BONUS = "PROMOTIONAL_BONUS"
STRATEGY_INCENTIVE = "STRATEGY_INCENTIVE"
CLASS_OF = {"DEPOSIT": EXTERNAL_CAPITAL, "WITHDRAWAL": EXTERNAL_CAPITAL,
            "TRANSFER": INTERNAL_TRANSFER, "BONUS": PROMOTIONAL_BONUS,
            "REBATE": STRATEGY_INCENTIVE}

#: reconciliation register statuses
SUBSUMED = "SUBSUMED_BY_VENUE_CASH"   # inside the measured cash; effect 0
ACCEPTED = "OWNER_ACCEPTED"           # owner accepted; effect 0
RESERVED = "RESERVED"                 # quantified loss, counted (<= 0)
OPEN = "OPEN"                         # not quantified: refuses
REGISTER_STATUSES = (SUBSUMED, ACCEPTED, RESERVED, OPEN)

OK = "OK"


SPORTS_LANE = "pmus-sports-two-sided"
SPORTS_COMPAT_ENV = "L5_SPORTS_PINNED_PUBLISHER"
PINNED_PUBLISHER_USD = D("104")


def lane_mode(env: Optional[Mapping[str, str]] = None) -> str:
    raw = str((os.environ if env is None else env).get(LANE_MODE_ENV, "")
              or "").strip().upper()
    return raw if raw in (SHADOW, ENFORCE) else OFF


def dec(v: Any) -> Optional[Decimal]:
    if v is None or isinstance(v, bool):
        return None
    try:
        d = D(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def when(v: Any) -> Optional[dt.datetime]:
    if isinstance(v, dt.datetime):
        return v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_json(x: Any) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), default=str)


def seal(block: Mapping[str, Any]) -> Dict[str, Any]:
    body = {k: v for k, v in block.items() if k != HASH_KEY}
    return dict(body, **{HASH_KEY: hashlib.sha256(
        canonical_json(body).encode()).hexdigest()})


def register_sha(entries: Any) -> str:
    return hashlib.sha256(canonical_json(entries).encode()).hexdigest()


def _age(now: dt.datetime, t: Optional[dt.datetime]) -> Optional[float]:
    return None if t is None else (now - t).total_seconds()


def check_register(entries: Any) -> Dict[str, Any]:
    """Every historical discrepancy, with status. OPEN refuses; RESERVED
    counts its (<= 0) amount; anything else has no effect on the figure."""
    if not isinstance(entries, list):
        return {"ok": False, "reason": "REGISTER_UNREADABLE"}
    ids, reserve, n = set(), ZERO, {}
    for e in entries:
        if not isinstance(e, Mapping) or not e.get("id"):
            return {"ok": False, "reason": "REGISTER_ENTRY_UNREADABLE"}
        if e["id"] in ids:
            return {"ok": False, "reason": "REGISTER_DUPLICATE_ID:%s"
                    % str(e["id"])[:40]}
        ids.add(e["id"])
        st = e.get("status")
        if st not in REGISTER_STATUSES:
            return {"ok": False, "reason": "REGISTER_STATUS_UNKNOWN:%s"
                    % str(e["id"])[:40]}
        n[st] = n.get(st, 0) + 1
        if st == OPEN:
            return {"ok": False, "reason": "REGISTER_OPEN:%s"
                    % str(e["id"])[:40]}
        if st == RESERVED:
            amt = dec(e.get("effect_usd"))
            if amt is None or amt > 0:
                return {"ok": False, "reason": "REGISTER_RESERVE_INVALID:%s"
                        % str(e["id"])[:40]}
            reserve += amt
        elif dec(e.get("effect_usd")) not in (None, ZERO):
            return {"ok": False, "reason": "REGISTER_EFFECT_NOT_ALLOWED:%s"
                    % str(e["id"])[:40]}
    return {"ok": True, "reason": None, "reserve_usd": reserve,
            "counts": n, "sha256": register_sha(entries)}


def positions_floor(positions: Any) -> Optional[Decimal]:
    """Sum over markets of min(UP, DOWN): what the inventory pays in its
    worst outcome. None when a row cannot be read."""
    if not isinstance(positions, Mapping):
        return None
    tot = ZERO
    for legs in positions.values():
        if not isinstance(legs, Mapping):
            return None
        up, dn = dec(legs.get("UP", 0)), dec(legs.get("DOWN", 0))
        if up is None or dn is None or up < 0 or dn < 0:
            return None
        tot += min(up, dn)
    return tot


def parse_shares(raw: Any) -> Any:
    """"a=0.5,b=0.5" or a mapping -> {lane: share}; None when unset; a
    reason string when unusable (each share >= 0, sum <= 1)."""
    if raw in (None, ""):
        return None
    items = list(raw.items()) if isinstance(raw, Mapping) else [
        tuple(p.split("=", 1)) if "=" in p else ("", "")
        for p in str(raw).split(",")]
    out: Dict[str, Decimal] = {}
    for k, v in items:
        k, sh = str(k).strip(), dec(str(v).strip())
        if not k or k in out or sh is None or sh < 0:
            return "LANE_SHARES_UNREADABLE"
        out[k] = sh
    if not out:
        return "LANE_SHARES_UNREADABLE"
    if sum(out.values(), ZERO) > 1:
        return "LANE_SHARES_SUM_OVER_ONE"
    return out


def compute(*, now: dt.datetime, sequence: int, ceiling: Any,
            cash_usd: Any, cash_read_utc: Any,
            flows: Iterable[Mapping[str, Any]], unreadable_keys: Any,
            paid_earnings_usd: Any, journal: Mapping[str, Any],
            register: Any, positions: Any = None,
            positions_read_utc: Any = None,
            lane_shares: Any = None) -> Dict[str, Any]:
    """The sealed block. `status` is OK only when every input is present,
    fresh and reconciled; otherwise it names the first failure and states
    no headroom."""
    out: Dict[str, Any] = {
        "schema": SCHEMA, "sequence": int(sequence), "as_of_utc": iso(now),
        "anchor": {"utc": ANCHOR_UTC, "cash_usd": str(ANCHOR_CASH_USD)},
        "authorized_ceiling_usd": str(AUTHORIZED_CEILING_USD)}

    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return seal(dict(out, status="REFUSED", reason=reason, **kw))

    anchor_t = when(ANCHOR_UTC)
    ceil = dec(ceiling)
    if ceil is None or ceil <= 0:
        return no("CEILING_UNREADABLE")
    if ceil > AUTHORIZED_CEILING_USD:
        return no("CEILING_ABOVE_AUTHORIZED")
    out["ceiling_usd"] = str(ceil)
    j = journal if isinstance(journal, Mapping) else {}
    if j.get("corrupt"):
        return no("JOURNAL_CORRUPT")
    full_t, pass_t = when(j.get("full_pass_utc")), when(j.get("last_pass_utc"))
    if full_t is None:
        return no("JOURNAL_NO_COMPLETE_PASS")
    fa, pa = _age(now, full_t), _age(now, pass_t)
    if fa > JOURNAL_FULL_MAX_AGE_S:
        return no("JOURNAL_COMPLETE_PASS_STALE", age_s=round(fa, 1))
    if pa is None or pa > JOURNAL_PASS_MAX_AGE_S:
        return no("JOURNAL_PASS_STALE")
    cash, cash_t = dec(cash_usd), when(cash_read_utc)
    if cash is None or cash_t is None:
        return no("CASH_NOT_READ")
    ca = _age(now, cash_t)
    if ca > CASH_MAX_AGE_S or ca < -FUTURE_SLACK_S:
        return no("CASH_STALE", age_s=round(ca, 1))
    if cash_t > pass_t:
        #: a flow credited after the pass started would be in the cash and
        #: not in the journal: the figure would be overstated
        return no("CASH_NEWER_THAN_JOURNAL_PASS")
    if unreadable_keys:
        return no("UNCLASSIFIED_CASH_ROWS:%d" % len(list(unreadable_keys)))
    reg = check_register(register)
    if not reg["ok"]:
        return no(reg["reason"])
    shares = parse_shares(lane_shares)
    if isinstance(shares, str):
        return no(shares)
    seen: Dict[str, Any] = {}
    by = {EXTERNAL_CAPITAL: ZERO, INTERNAL_TRANSFER: ZERO,
          PROMOTIONAL_BONUS: ZERO, STRATEGY_INCENTIVE: ZERO}
    rows_n = 0
    for r in flows:
        key, usd, t = r.get("key"), dec(r.get("usd")), when(r.get("time"))
        cls = CLASS_OF.get(str(r.get("category")))
        if not key or usd is None or cls is None:
            return no("CASH_ROW_UNREADABLE")
        if t is None:
            return no("UNDATED_CASH_ROW")
        ident = (str(r.get("category")), str(usd), iso(t))
        if key in seen:
            if seen[key] != ident:
                return no("CASH_ROW_KEY_CONFLICT")
            continue                       # the same venue row, counted once
        seen[key] = ident
        if t < anchor_t or t > cash_t:
            continue                       # inside the anchor / after the read
        if not r.get("sign_verified", True):
            usd = abs(usd)                 # unknown direction: an inflow
        by[cls] += usd
        rows_n += 1
    floor_v, pos_state = ZERO, "NOT_READ_VALUED_AT_ZERO"
    if positions is not None:
        pt = when(positions_read_utc)
        pf = positions_floor(positions)
        if pf is None:
            return no("POSITIONS_UNREADABLE")
        pa_ = _age(now, pt)
        if pa_ is not None and pa_ <= POSITIONS_MAX_AGE_S:
            floor_v, pos_state = pf, "READ_MIN_PAYOFF"
        else:
            pos_state = "STALE_VALUED_AT_ZERO"
    equity = cash + floor_v
    change = equity - ANCHOR_CASH_USD
    non_trade = sum(by.values(), ZERO)
    trading = change - non_trade + reg["reserve_usd"]
    life = min(ZERO, trading)
    headroom = ceil + life
    paid = dec(paid_earnings_usd)
    transfers = by[INTERNAL_TRANSFER]
    matched = ZERO if paid is None else max(ZERO, min(transfers, paid))
    incentives = by[STRATEGY_INCENTIVE] + matched
    return seal(dict(
        out, status=OK, reason=None,
        inputs={"cash_usd": str(cash), "cash_read_utc": iso(cash_t),
                "journal_full_pass_utc": iso(full_t),
                "journal_last_pass_utc": iso(pass_t),
                "positions": pos_state,
                "positions_min_payoff_usd": str(floor_v),
                "cash_rows_since_anchor": rows_n,
                "register_sha256": reg["sha256"],
                "register_counts": reg["counts"]},
        worst_case_equity_usd=str(equity),
        equity_change_since_anchor_usd=str(change),
        non_trade_flows_by_class={k: str(v) for k, v in sorted(by.items())},
        non_trade_flows_usd=str(non_trade),
        register_reserve_usd=str(reg["reserve_usd"]),
        trading_only_usd=str(trading),
        incentives={"confirmed_usd": str(incentives),
                    "rebate_rows_usd": str(by[STRATEGY_INCENTIVE]),
                    "transfers_matched_to_paid_earnings_usd": str(matched),
                    "transfers_not_matched_usd": str(transfers - matched),
                    "paid_earnings_read": paid is not None},
        net_strategy_usd=str(trading + incentives),
        promotional_bonus_excluded_usd=str(by[PROMOTIONAL_BONUS]),
        lifetime_for_ceiling_usd=str(life),
        headroom_usd=str(headroom),
        lane_shares=(None if shares is None
                     else {k: str(v) for k, v in sorted(shares.items())}),
        labels=("headroom = ceiling + min(0, trading only). Incentives, "
                "bonus and capital never raise it. REPORT of venue cash; "
                "authorizes nothing by itself.")))


def evaluate(block: Any, *, now: dt.datetime,
             last_sequence: Optional[int] = None,
             ceiling: Any = None, lane: Optional[str] = None
             ) -> Dict[str, Any]:
    """What a lane acts on: {ok, reason, lifetime_usd, ceiling_usd,
    headroom_usd}. Re-checks seal, freshness, sequence and every identity."""
    def no(reason: str) -> Dict[str, Any]:
        return {"ok": False, "reason": "VENUE_AUTHORITATIVE:%s" % reason}

    if not isinstance(block, Mapping):
        return no("NOT_PUBLISHED")
    if block.get("schema") != SCHEMA:
        return no("SCHEMA")
    if seal(block).get(HASH_KEY) != block.get(HASH_KEY):
        return no("SEAL_MISMATCH")
    t = when(block.get("as_of_utc"))
    if t is None:
        return no("UNDATED")
    age = (now - t).total_seconds()
    if age > BLOCK_MAX_AGE_S or age < -FUTURE_SLACK_S:
        return no("STALE")
    try:
        seq = int(block.get("sequence"))
    except (TypeError, ValueError):
        return no("SEQUENCE_UNREADABLE")
    if last_sequence is not None and seq < int(last_sequence):
        return no("SEQUENCE_WENT_BACKWARDS")
    if block.get("status") != OK:
        return no(str(block.get("reason"))[:60])
    a = block.get("anchor") or {}
    if a.get("utc") != ANCHOR_UTC or dec(a.get("cash_usd")) != ANCHOR_CASH_USD:
        return no("ANCHOR_NOT_PINNED")
    ceil = dec(block.get("ceiling_usd"))
    f = {k: dec(block.get(k)) for k in (
        "equity_change_since_anchor_usd", "non_trade_flows_usd",
        "register_reserve_usd", "trading_only_usd",
        "lifetime_for_ceiling_usd", "headroom_usd", "worst_case_equity_usd")}
    if ceil is None or None in f.values():
        return no("FIGURES_UNREADABLE")
    compatible = ceil > AUTHORIZED_CEILING_USD
    if compatible:
        # Accept only the reviewed publisher contract, never a dynamic
        # increase in Sports risk. Validate the original seal and identities.
        if not (lane == SPORTS_LANE and os.getenv(SPORTS_COMPAT_ENV) == "1"
                and ceil == PINNED_PUBLISHER_USD == dec(ceiling)
                and dec(block.get("authorized_ceiling_usd")) == ceil):
            return no("CEILING_ABOVE_AUTHORIZED")
    if ceiling is not None and dec(ceiling) != ceil:
        return no("CEILING_DISAGREES_WITH_ACCOUNT_RISK")
    flows = block.get("non_trade_flows_by_class") or {}
    try:
        flow_sum = sum((D(str(v)) for v in flows.values()), ZERO)
    except (InvalidOperation, ValueError):
        return no("FIGURES_UNREADABLE")
    if (f["equity_change_since_anchor_usd"]
            != f["worst_case_equity_usd"] - ANCHOR_CASH_USD
            or flow_sum != f["non_trade_flows_usd"]
            or f["register_reserve_usd"] > 0
            or f["trading_only_usd"] != f["equity_change_since_anchor_usd"]
            - f["non_trade_flows_usd"] + f["register_reserve_usd"]
            or f["lifetime_for_ceiling_usd"] != min(ZERO,
                                                    f["trading_only_usd"])
            or f["headroom_usd"] != ceil + f["lifetime_for_ceiling_usd"]):
        return no("IDENTITY_FAILED")
    #: DISJOINT LANE SHARES. Two lanes reading the same block each get
    #: share x headroom, rounded down, so together they can never commit
    #: more than the account's headroom, even when both act on one block.
    #: A lane that names itself is REQUIRED to have a share.
    share, room = None, f["headroom_usd"]
    if lane is not None:
        shares = parse_shares(block.get("lane_shares"))
        if shares is None:
            return no("LANE_SHARES_NOT_PUBLISHED")
        if isinstance(shares, str):
            return no(shares)
        if lane not in shares:
            return no("NO_SHARE_FOR_LANE")
        share = shares[lane]
        if compatible:
            # Apply the local ceiling BEFORE allocation. Keep the published
            # denominator for lane_life so AR.evaluate recovers only this room.
            room = min(room, AUTHORIZED_CEILING_USD + f["lifetime_for_ceiling_usd"])
        room = (max(ZERO, room) * share).quantize(
            D("0.0001"), rounding="ROUND_DOWN")
    lane_life = room - ceil if lane is not None \
        else f["lifetime_for_ceiling_usd"]
    return {**({"local_ceiling_usd": str(AUTHORIZED_CEILING_USD)}
                if compatible else {}),
            "ok": room > 0,
            "reason": None if room > 0
            else "ACCOUNT_CUMULATIVE_LOSS_CEILING",
            "lane": lane, "share": None if share is None else str(share),
            "lane_headroom_usd": str(room),
            "account_lifetime_usd": str(f["lifetime_for_ceiling_usd"]),
            "sequence": seq, "lifetime_usd": str(lane_life),
            "trading_only_usd": str(f["trading_only_usd"]),
            "ceiling_usd": str(ceil), "headroom_usd": str(f["headroom_usd"]),
            "age_s": round(age, 1)}


def from_risk(risk: Any, *, now: dt.datetime,
              last_sequence: Optional[int] = None,
              lane: Optional[str] = None) -> Dict[str, Any]:
    """The lane entry point: the block inside the published account-risk
    record, checked against that record's own ceiling."""
    if not isinstance(risk, Mapping):
        return {"ok": False, "reason": "VENUE_AUTHORITATIVE:NO_ACCOUNT_RISK"}
    return evaluate(risk.get(BLOCK_KEY), now=now, last_sequence=last_sequence,
                    ceiling=risk.get("cumulative_loss_ceiling_usd"),
                    lane=lane)


def lane_document(doc: Any, *, now: dt.datetime, own_add: Any = 0,
                  last_sequence: Optional[int] = None,
                  lane: Optional[str] = None) -> Dict[str, Any]:
    """For a lane in ENFORCE: {"doc": a copy of the published document whose
    `account_risk.lifetime_realized_usd` is the venue-authoritative figure,
    pre-offset by `own_add` (<= 0) so that a reader that adds the lane's own
    unbooked losses arrives at exactly the venue figure -- those losses are
    already spent in venue cash and must not count twice -- , "verdict": the
    evaluation}. "doc" is None when the block cannot be used; the caller
    then refuses new exposure with verdict["reason"]. Nothing else in the
    document is changed: the daily halt, drawdown and caps read as before."""
    risk = doc.get("account_risk") if isinstance(doc, Mapping) else None
    v = from_risk(risk, now=now, last_sequence=last_sequence, lane=lane)
    life, add = dec(v.get("lifetime_usd")), dec(own_add)
    if life is None or add is None:
        return {"doc": None, "verdict": v if not v.get("ok") else dict(
            v, ok=False, reason="VENUE_AUTHORITATIVE:OWN_ADD_UNREADABLE")}
    new_risk = dict(risk, lifetime_realized_usd=str(life - min(ZERO, add)))
    return {"doc": dict(doc, account_risk=new_risk), "verdict": v}
