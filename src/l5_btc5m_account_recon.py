"""AUTOMATED, READ-ONLY account-level reconciliation for BTC5m campaigns.

WHY. Campaigns were waiting on a manual `l5_btc5m_account_history` run before
the owner could tell whether the previous campaign settled as the lane's
ledger says. This runs the same reconciliation INSIDE the l5-btc5m-live lane
process -- at preflight (before arming) and after each window -- through the
lane's own GET transport, and persists the result on the lane's volume.

FLAG. `L5_BTC5M_ACCOUNT_RECON` -- default OFF; only the exact value "1"
turns it on. Off, nothing here is called and the lane is byte-for-byte what
it was.

WHAT IS CHECKED (one `L5_BTC5M_ACCOUNT_RECON` log line per run):
  * balances: current venue buying power;
  * open positions: count account-wide and on this series;
  * outstanding reserves: the signed account snapshot's unresolved reserve
    (the same document `L5_BTC5M_PREARM_HEADROOM` reads), and this lane's
    own pending (filled, unsettled) markets;
  * settled realized P&L of the CURRENT and PREVIOUS campaign, per window,
    venue account history versus the lane ledger's `settlement_pnl`;
  * conservative remaining headroom: daily (snapshot daily headroom, less
    any account-sourced loss the ledger has not booked) and campaign (the
    campaign loss document's `max_loss_usd` less the larger of the account
    and ledger loss per window);
  * status OK / MISMATCH / UNAVAILABLE, with reasons.

FAIL CLOSED. With the flag on, preflight refuses to arm unless the status is
OK (`L5_BTC5M_NOT_ARMED` reason `ACCOUNT_RECON_REFUSED:<status>`), exactly as
the headroom gate does: no state written, not a latch. A post-window run that
is not OK is persisted, so the next arming (a fresh preflight run) refuses.

NEVER: no order, cancel, POST or arming; no credential, order id, trade id,
cursor or account/wallet identifier in the log line or the persisted file
(`AH.assert_redacted` is enforced on both).
"""
from __future__ import annotations

import datetime as dt
import json
import os
from decimal import Decimal as D, InvalidOperation
from typing import Any, Callable, Dict, List, Mapping, Optional

ENABLE_ENV = "L5_BTC5M_ACCOUNT_RECON"
#: an unsettled window younger than this after its END is PENDING, not a
#: mismatch: the venue resolves a few minutes after close.
GRACE_ENV = "L5_BTC5M_ACCOUNT_RECON_GRACE_MIN"
DEFAULT_GRACE_MIN = 20
STATE_FILE = "btc5m_account_recon.json"
HISTORY_FILE = "btc5m_account_recon.jsonl"
SCHEMA = "l5-btc5m-account-recon/1"
OK, MISMATCH, UNAVAILABLE = "OK", "MISMATCH", "UNAVAILABLE"
WINDOW = dt.timedelta(minutes=5)
UTC = dt.timezone.utc
ZERO = D("0")
TOL = D("0.005")
#: a mismatch reason the venue explains by timing alone
TIMING = "unsettled"


def on(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get(ENABLE_ENV, "") or "").strip() == "1"


def grace(env: Optional[Mapping[str, str]] = None) -> dt.timedelta:
    e = os.environ if env is None else env
    try:
        return dt.timedelta(minutes=max(0, int(str(e.get(GRACE_ENV) or
                                                    DEFAULT_GRACE_MIN))))
    except ValueError:
        return dt.timedelta(minutes=DEFAULT_GRACE_MIN)


def _d(v: Any) -> Optional[D]:
    if isinstance(v, Mapping):
        v = v.get("value")
    if v is None or isinstance(v, bool):
        return None
    try:
        return D(str(v))
    except (InvalidOperation, ValueError):
        return None


def _s(v: Optional[D]) -> Optional[str]:
    return None if v is None else format(v.normalize(), "f")


def _iso(t: Optional[dt.datetime]) -> Optional[str]:
    return None if t is None else t.astimezone(UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _parse(v: Any) -> Optional[dt.datetime]:
    from src import l5_btc5m_account_history as AH
    return AH.parse_ts(v)


def window_start(market: str) -> Optional[dt.datetime]:
    try:
        d = dt.datetime.strptime(str(market)[-16:], "%Y-%m-%d-%H%Mz")
    except ValueError:
        return None
    return d.replace(tzinfo=UTC)


# ------------------------------------------------------------ the ledger

def ledger_view(ledger: Mapping[str, Any], prefix: str) -> Dict[str, Any]:
    """{market: {"filled": bool, "settled": bool, "pnl": str|None}} for this
    series, from a COPY of the executor's durable ledger. Pure."""
    out: Dict[str, Any] = {}
    for r in (ledger.get("orders") or {}).values():
        m = str((r or {}).get("market") or "")
        if not m.startswith(prefix):
            continue
        e = out.setdefault(m, {"filled": False, "settled": False,
                               "pnl": None})
        if (_d(r.get("filled_qty")) or ZERO) > 0:
            e["filled"] = True
    for m, rec in (ledger.get("settled") or {}).items():
        if not str(m).startswith(prefix):
            continue
        e = out.setdefault(str(m), {"filled": False, "settled": False,
                                    "pnl": None})
        e["settled"] = True
        if isinstance(rec, Mapping):
            e["pnl"] = None if rec.get("settlement_pnl") is None \
                else str(rec.get("settlement_pnl"))
    return out


# --------------------------------------------------------- campaign scope

def load_state(root: str) -> Dict[str, Any]:
    try:
        with open(os.path.join(root, STATE_FILE), encoding="utf-8") as fh:
            doc = json.load(fh)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def campaign_scope(state: Mapping[str, Any], *, campaign_id: str,
                   loss_doc: Any, now: dt.datetime) -> Dict[str, Any]:
    """The current and previous campaign as [start, end) intervals.

    Current start: the campaign loss document's `started_utc` for this id,
    else the start the persisted registry first recorded, else one window
    before now. Previous: the registry's last campaign with another id, its
    end the current start. Pure."""
    reg = dict(state.get("campaigns") or {})
    cur = dict(reg.get(campaign_id) or {}) if campaign_id else {}
    start = None
    if isinstance(loss_doc, Mapping) and \
            str(loss_doc.get("campaign_id") or "") == campaign_id:
        start = _parse(loss_doc.get("started_utc"))
    start = start or _parse(cur.get("started_utc")) or (now - WINDOW)
    prev_id = state.get("current_campaign")
    if prev_id == campaign_id:
        prev_id = state.get("previous_campaign")
    prev = None
    if prev_id and prev_id in reg:
        p = reg[prev_id]
        ps = _parse(p.get("started_utc"))
        pe = _parse(p.get("ended_utc")) or start
        if ps is not None:
            prev = {"id": prev_id, "start": ps, "end": min(pe, start)}
    reg[campaign_id or "unnamed"] = {"started_utc": _iso(start)}
    if prev:
        reg[prev["id"]] = {"started_utc": _iso(prev["start"]),
                           "ended_utc": _iso(prev["end"])}
    keep = {k: reg[k] for k in [campaign_id or "unnamed"]
            + ([prev["id"]] if prev else [])}
    return {"current": {"id": campaign_id or "unnamed", "start": start,
                        "end": None},
            "previous": prev, "registry": keep,
            "previous_id": prev["id"] if prev else None}


def _windows(view: Mapping[str, Any], c: Mapping[str, Any]
             ) -> List[Dict[str, Any]]:
    out = []
    for m in sorted(view):
        ws = window_start(m)
        if ws is None or ws < c["start"] or (c.get("end") and ws >= c["end"]):
            continue
        out.append({"key": m, "slug": m, "start": ws})
    return out


# ------------------------------------------------------------- the check

def judge_campaign(rep: Mapping[str, Any], view: Mapping[str, Any],
                   windows: List[Dict[str, Any]], now: dt.datetime,
                   grace_td: dt.timedelta) -> Dict[str, Any]:
    """Per-window account vs ledger rows and the campaign's verdict."""
    disc = {d["window"]: d for d in rep.get("discrepancies") or []}
    rows, mism, pending = [], [], []
    acct_total = led_total = ZERO
    loss = ZERO
    for w in windows:
        m = rep["per_market"][w["key"]]
        lv = view.get(w["slug"]) or {}
        acct = _d(m["net"]) if (m["n_fills"] or m["resolutions"]) else None
        led = _d(lv.get("pnl"))
        d = disc.get(w["key"])
        reason = d["reason"] if d else None
        old = now >= w["start"] + WINDOW + grace_td
        if reason == "provisional_net_without_account_activity" and \
                not lv.get("filled"):
            reason = None             # ledger holds no fill: nothing to see
        if reason is None and lv.get("filled") and not lv.get("settled"):
            reason = TIMING           # ledger has not settled it yet
        state = "OK"
        if reason:
            state = "PENDING" if (reason == TIMING and not old) else \
                "MISMATCH"
        if reason in ("account_activity_without_provisional_net",) and \
                not old and not lv.get("settled"):
            state = "PENDING"
        row = {"window": w["slug"][-16:], "account": _s(acct),
               "ledger": _s(led), "state": state, "reason": reason,
               "settled": bool(m["settled"]) and (
                   bool(lv.get("settled")) if lv else True)}
        if acct is not None and led is not None:
            row["delta"] = _s(acct - led)
        rows.append(row)
        if state == "MISMATCH":
            mism.append(row["window"])
        elif state == "PENDING":
            pending.append(row["window"])
        if row["settled"]:
            acct_total += acct or ZERO
            led_total += led or ZERO
        worst = min(x for x in (acct, led, ZERO) if x is not None)
        loss += -worst
    unresolved = len(rep["campaign"].get("unresolved_rows") or [])
    return {"windows": rows, "n_windows": len(rows),
            "settled_account_pnl": _s(acct_total),
            "settled_ledger_pnl": _s(led_total),
            "settled_delta": _s(acct_total - led_total),
            "conservative_loss_usd": _s(loss),
            "fees": rep["campaign"].get("btc_fees"),
            "maker_fills": rep["campaign"].get("maker_fills"),
            "taker_fills": rep["campaign"].get("taker_fills"),
            "rewards_rebates_excluded": rep["campaign"]
            ["rewards_rebates"]["net"],
            "unresolved_rows": unresolved,
            "mismatched": mism, "pending": pending}


def build(*, balances: Any, positions: Any, walk: Mapping[str, Any],
          ledger: Mapping[str, Any], prefix: str, scope: Mapping[str, Any],
          snapshot: Optional[Mapping[str, Any]], loss_doc: Any,
          now: dt.datetime, grace_td: dt.timedelta,
          trigger: str) -> Dict[str, Any]:
    """Pure: every venue answer is an argument."""
    from src import l5_btc5m_account_history as AH
    reasons: List[str] = []
    view = ledger_view(ledger, prefix)
    bal = AH.balance_of(balances) if balances is not None else None
    if bal is None:
        reasons.append("BALANCE_UNREADABLE")
    pos = AH.positions_rows(positions) if positions is not None else None
    if pos is None:
        reasons.append("POSITIONS_UNREADABLE")
    pos = pos or []

    def _net(p: Mapping[str, Any]) -> Optional[D]:
        return _d(p.get("netPositionDecimal") or p.get("netPosition")
                  or p.get("quantity"))
    open_all = [p for p in pos if (_net(p) or ZERO) != 0]
    open_series = sorted(str(p.get("marketSlug") or "")[-16:]
                         for p in open_all
                         if str(p.get("marketSlug") or "").startswith(prefix))
    if not walk.get("complete"):
        reasons.append("ACTIVITY_WALK_INCOMPLETE:%s"
                       % str(walk.get("ended"))[:32])

    camps: Dict[str, Any] = {}
    for label in ("current", "previous"):
        c = scope.get(label)
        if not c:
            camps[label] = None
            continue
        ws = _windows(view, c)
        rep = AH.reconcile(campaign_id=c["id"], windows=ws, walk=walk,
                           since=c["start"] - dt.timedelta(minutes=10),
                           provisional={w["key"]: view[w["slug"]]["pnl"]
                                        for w in ws
                                        if view[w["slug"]]["pnl"] is not None},
                           redact=True)
        j = judge_campaign(rep, view, ws, now, grace_td)
        j.update({"id": c["id"], "start": _iso(c["start"]),
                  "end": _iso(c.get("end"))})
        camps[label] = j
        if j["mismatched"]:
            reasons.append("%s_WINDOW_MISMATCH:%d" % (label.upper(),
                                                      len(j["mismatched"])))
        if j["unresolved_rows"]:
            reasons.append("%s_UNRESOLVED_ROWS:%d" % (label.upper(),
                                                      j["unresolved_rows"]))

    # ---- reserves and headroom (the snapshot is the signed publisher's)
    snap = dict(snapshot or {})
    rep_ = dict(snap.get("reported") or {})
    reserve = snap.get("unresolved_reserve_usd",
                       rep_.get("unresolved_reserve_usd"))
    if _d(snap.get("lifetime_headroom_usd",
                   rep_.get("lifetime_headroom_usd"))) is None:
        reasons.append("ACCOUNT_SNAPSHOT_UNAVAILABLE")
    own_pending = sorted(m[-16:] for m, v in view.items()
                         if v["filled"] and not v["settled"])
    cur = camps.get("current") or {}
    unbooked = ZERO
    for row in cur.get("windows") or []:
        a, l_ = _d(row.get("account")), _d(row.get("ledger"))
        if a is not None and a < (l_ if l_ is not None else ZERO):
            unbooked += (l_ if l_ is not None else ZERO) - a
    daily = _d(snap.get("daily_headroom_usd"))
    daily_c = None if daily is None else daily - unbooked
    camp_h = None
    cap = _d(loss_doc.get("max_loss_usd")) if isinstance(loss_doc, Mapping) \
        and str(loss_doc.get("campaign_id") or "") == (scope.get("current")
                                                       or {}).get("id") \
        else None
    if cap is not None:
        camp_h = cap - (_d(cur.get("conservative_loss_usd")) or ZERO)
    life = _d(snap.get("lifetime_headroom_usd",
                       rep_.get("lifetime_headroom_usd")))

    unavailable = [r for r in reasons if r.endswith("UNREADABLE")
                   or r.startswith(("ACTIVITY_WALK", "ACCOUNT_SNAPSHOT"))]
    status = UNAVAILABLE if unavailable else (MISMATCH if reasons else OK)
    out = {
        "schema": SCHEMA, "trigger": trigger, "utc": _iso(now),
        "status": status, "reasons": reasons,
        "labels": {"pnl": "settled, venue-sourced vs lane ledger",
                   "rewards": "separate; never in trading P&L"},
        "balance_usd": _s(bal),
        "open_positions": {"account_count": len(open_all),
                           "series": open_series},
        "reserves": {"unresolved_reserve_usd": None if reserve is None
                     else str(reserve),
                     "reconciliation_status": snap.get(
                         "reconciliation_status"),
                     "own_pending_markets": own_pending},
        "campaigns": camps,
        "headroom": {
            "lifetime_usd": _s(life),
            "daily_snapshot_usd": _s(daily),
            "daily_conservative_usd": _s(daily_c),
            "campaign_cap_usd": _s(cap),
            "campaign_conservative_usd": _s(camp_h),
            "binding": snap.get("binding")},
        "walk": {"pages": walk.get("pages"), "ended": walk.get("ended"),
                 "complete": bool(walk.get("complete"))},
    }
    AH.assert_redacted(out)
    return out


def unavailable(reason: str, *, now: dt.datetime, trigger: str
                ) -> Dict[str, Any]:
    return {"schema": SCHEMA, "trigger": trigger, "utc": _iso(now),
            "status": UNAVAILABLE, "reasons": [reason[:80]]}


# ------------------------------------------------------------------ I/O

def persist(root: str, doc: Mapping[str, Any],
            registry: Optional[Mapping[str, Any]] = None,
            current: Optional[str] = None,
            previous: Optional[str] = None) -> Optional[str]:
    """Latest result (atomic) plus an append-only history line. Returns
    None, or the exception type name on failure (never raises)."""
    try:
        os.makedirs(root, exist_ok=True)
        state = load_state(root)
        if registry is not None:
            state["campaigns"] = dict(registry)
        if current is not None:
            if state.get("current_campaign") not in (None, current):
                state["previous_campaign"] = state["current_campaign"]
            state["current_campaign"] = current
        if previous is not None:
            state["previous_campaign"] = previous
        state["last"] = dict(doc)
        path = os.path.join(root, STATE_FILE)
        tmp = "%s.tmp.%d" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, sort_keys=True, default=str)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        with open(os.path.join(root, HISTORY_FILE), "a",
                  encoding="utf-8") as fh:
            fh.write(json.dumps(doc, sort_keys=True, default=str) + "\n")
        return None
    except Exception as exc:                                   # noqa: BLE001
        return type(exc).__name__


def run(*, transport: Any, ledger: Mapping[str, Any], prefix: str,
        root: str, snapshot: Optional[Mapping[str, Any]],
        campaign_id: str, loss_doc: Any, now: dt.datetime,
        trigger: str, env: Optional[Mapping[str, str]] = None,
        max_pages: Optional[int] = None,
        emit: Optional[Callable[[str, Mapping[str, Any]], None]] = None
        ) -> Dict[str, Any]:
    """GET balances, positions and the activity feed back to the previous
    campaign's start; reconcile; persist; emit one line. Never raises."""
    try:
        from src import l5_btc5m_account_history as AH
        from src import l5_cost_basis_audit as CBA
        state = load_state(root)
        scope = campaign_scope(state, campaign_id=campaign_id,
                               loss_doc=loss_doc, now=now)
        starts = [scope["current"]["start"]] + (
            [scope["previous"]["start"]] if scope["previous"] else [])
        since = min(starts) - dt.timedelta(minutes=10)
        if transport is None:
            raise RuntimeError("NO_TRANSPORT")
        try:
            balances = CBA._get(transport, AH.BALANCES_PATH)
        except Exception:                                      # noqa: BLE001
            balances = None
        try:
            positions = CBA._get(transport, AH.POSITIONS_PATH)
        except Exception:                                      # noqa: BLE001
            positions = None
        walk = AH.walk_since(transport, since,
                             max_pages=max_pages or AH.DEFAULT_MAX_PAGES)
        doc = build(balances=balances, positions=positions, walk=walk,
                    ledger=ledger, prefix=prefix, scope=scope,
                    snapshot=snapshot, loss_doc=loss_doc, now=now,
                    grace_td=grace(env), trigger=trigger)
        err = persist(root, doc, scope["registry"],
                      current=scope["current"]["id"],
                      previous=scope["previous_id"])
    except Exception as exc:                                   # noqa: BLE001
        doc = unavailable("RECON_ERROR:%s" % type(exc).__name__, now=now,
                          trigger=trigger)
        err = persist(root, doc)
    if err:
        doc = dict(doc, persisted=False, persist_error=err)
        if doc.get("status") == OK:
            doc["status"] = UNAVAILABLE
            doc["reasons"] = list(doc.get("reasons") or []) + [
                "PERSIST_FAILED:%s" % err]
    else:
        doc = dict(doc, persisted=True)
    if emit is not None:
        emit("L5_BTC5M_ACCOUNT_RECON", summary(doc))
    return doc


def summary(doc: Mapping[str, Any]) -> Dict[str, Any]:
    """The log line: everything but per-window rows of OK windows."""
    out = dict(doc)
    camps = {}
    for k, c in (doc.get("campaigns") or {}).items():
        if not c:
            camps[k] = None
            continue
        c = dict(c)
        c["windows"] = [w for w in c.get("windows") or []
                        if w.get("state") != "OK" or w.get("delta")
                        not in (None, "0")] if len(c.get("windows") or []) \
            > 24 else c.get("windows")
        camps[k] = c
    if camps:
        out["campaigns"] = camps
    return out


def gate(doc: Mapping[str, Any]) -> Dict[str, Any]:
    """The preflight verdict on a recon result: ARM_OK only on status OK."""
    st = doc.get("status")
    if st == OK:
        return {"verdict": "ARM_OK", "reason": None}
    return {"verdict": "REFUSE",
            "reason": "ACCOUNT_RECON_REFUSED:%s" % (st or UNAVAILABLE),
            "reasons": list(doc.get("reasons") or [])[:8],
            "latch_written": False}
