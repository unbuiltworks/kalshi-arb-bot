"""ONE owner-signed, finite, forward loss budget shared by every lane.

Design: docs/L5_UNIFIED_RISK_BUDGET.md. OFF BY DEFAULT: with
`L5_RISK_BUDGET_MODE` unset nothing here is called by any lane and nothing
changes. `shadow` computes and logs beside the legacy gates; `enforce` asks
for enforcement, which takes effect only after the evidence gate (§3.6)
has latched -- until then it behaves as `shadow`. Rollback is one flag.

STORAGE IS THE EXISTING SHARED RESERVATION FILE (`L5_SHARED_RESERVATION`),
under the same never-replaced lock file, in a `risk_budget` section beside
the legacy `holds`. Read, decide and write happen in ONE lock hold
(compare-and-set), so concurrent lanes cannot both spend the last dollar.

EVERY FAILURE REFUSES: no record, a bad signature, an expired, exhausted or
disarmed budget, an unreadable file, a stale lane sync, a settlement figure
that would make consumed loss go DOWN.

The emergency halt, watchdog and operator halt latch do NOT import this
module and are checked by the lanes independently of it.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
from decimal import Decimal
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

from src import l5_shared_reservation as RESV

D = Decimal
ZERO = D("0")
UTC = dt.timezone.utc

MODE_ENV = "L5_RISK_BUDGET_MODE"            # off | shadow | enforce
RECORD_ENV = "L5_RISK_BUDGET_RECORD"        # signed JSON record
KEY_ENV = "L5_RISK_BUDGET_HMAC_KEY"         # secret, never logged
SWITCH_N_ENV = "L5_RISK_BUDGET_SWITCH_AFTER_N"
SECTION = "risk_budget"

#: owner-approved ceilings (2026-12). A record may ask for less, never more.
CEIL = {"total_loss_budget_usd": D("10.00"),
        "daily_loss_limit_usd": D("4.00"),
        "max_campaign_loss_usd": D("3.00"),
        "max_account_risk_usd": D("6.00")}
MAX_DAYS = 14
UNRESOLVED_BOUND_PER_SHARE = D("1.00")
MAX_SYNC_AGE_S = 900
DEFAULT_SWITCH_N = 200

#: legacy refusals the budget SUPERSEDES (report-only while enforcing).
#: Everything else -- daily halt, staleness, campaign stops, watchdog,
#: operator halt -- still refuses.
SUPERSEDED_PREFIXES = ("ACCOUNT_CUMULATIVE_LOSS_CEILING", "ACCOUNT_DRAWDOWN",
                       "ACCOUNT_EQUITY_BASELINE", "CUMULATIVE_LOSS_LIMIT")


def _d(x: Any) -> Optional[Decimal]:
    return RESV._dec(x)                                    # noqa: SLF001


def _t(x: Any) -> Optional[dt.datetime]:
    if isinstance(x, dt.datetime):
        return x if x.tzinfo else x.replace(tzinfo=UTC)
    try:
        v = dt.datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return v if v.tzinfo else v.replace(tzinfo=UTC)


def mode(env: Optional[Mapping[str, str]] = None) -> str:
    e = os.environ if env is None else env
    m = str(e.get(MODE_ENV) or "off").strip().lower()
    return m if m in ("off", "shadow", "enforce") else "off"


# ----------------------------------------------------------------- record

def _canon(rec: Mapping[str, Any]) -> bytes:
    return json.dumps({k: v for k, v in rec.items() if k != "sig"},
                      sort_keys=True, separators=(",", ":"),
                      default=str).encode()


def sign(rec: Mapping[str, Any], key: str) -> Dict[str, Any]:
    out = dict(rec)
    out["sig"] = hmac.new(key.encode(), _canon(rec), hashlib.sha256).hexdigest()
    return out


def validate_record(rec: Any, key: Optional[str]) -> Tuple[bool, str]:
    """(ok, reason). Signature, window, and every limit within ceiling."""
    if not isinstance(rec, Mapping):
        return False, "RECORD_MISSING"
    if not key:
        return False, "RECORD_KEY_UNSET"
    want = hmac.new(key.encode(), _canon(rec), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(str(rec.get("sig") or ""), want):
        return False, "RECORD_SIGNATURE_INVALID"
    if not str(rec.get("budget_id") or "").strip():
        return False, "RECORD_BUDGET_ID_MISSING"
    s, x = _t(rec.get("start_utc")), _t(rec.get("expires_utc"))
    if s is None or x is None or x <= s:
        return False, "RECORD_WINDOW_UNREADABLE"
    if x - s > dt.timedelta(days=MAX_DAYS):
        return False, "RECORD_WINDOW_ABOVE_%dD" % MAX_DAYS
    for k, ceil in CEIL.items():
        v = _d(rec.get(k))
        if v is None or v <= ZERO or v > ceil:
            return False, "RECORD_%s_INVALID" % k.upper()
    if rec.get("replenish_from_profit") not in (True, False):
        return False, "RECORD_REPLENISH_UNSET"
    for row in rec.get("unresolved_rows") or ():
        q = _d((row or {}).get("qty")) if isinstance(row, Mapping) else None
        if q is None or q < ZERO:
            #: an unknown quantity cannot be bounded at $1/share
            return False, "RECORD_UNRESOLVED_ROW_QTY_UNKNOWN"
    return True, ""


def load_record(env: Optional[Mapping[str, str]] = None
                ) -> Tuple[Optional[Dict[str, Any]], str]:
    e = os.environ if env is None else env
    raw = e.get(RECORD_ENV)
    if not raw or not str(raw).strip():
        return None, "RECORD_MISSING"
    try:
        rec = json.loads(raw)
    except (TypeError, ValueError):
        return None, "RECORD_UNREADABLE"
    ok, why = validate_record(rec, e.get(KEY_ENV))
    return (dict(rec), "") if ok else (None, why)


# ------------------------------------------------------- capital at risk

def market_risk(held: Mapping[str, Mapping[str, Any]],
                resting: Iterable[Mapping[str, Any]] = (),
                fees_usd: Any = ZERO) -> Optional[Decimal]:
    """Capital at risk of ONE binary market: max(0, -settlement floor).

    `held` maps each side to {qty, cost}; `resting` lists {side, qty,
    price} buy orders, each assumed filled when that makes the outcome
    worse (a buy loses its cost exactly when its side loses). A paired,
    fee-adjusted position with floor >= 0 reserves 0; an unmatched leg its
    full cost. None when anything is unreadable."""
    sides = set(held) | {str(r.get("side")) for r in resting}
    if not sides or len(sides) > 2:
        return None if len(sides) > 2 else ZERO
    fee = _d(fees_usd)
    if fee is None:
        return None
    qty: Dict[str, Decimal] = {}
    cost = fee
    for s, row in held.items():
        q, c = _d((row or {}).get("qty")), _d((row or {}).get("cost"))
        if q is None or c is None:
            return None
        qty[s] = q
        cost += c
    worst = None
    names = sorted(sides) + (["__other__"] if len(sides) == 1 else [])
    for win in names:
        pay = qty.get(win, ZERO) - cost
        for r in resting:
            q, p = _d(r.get("qty")), _d(r.get("price"))
            if q is None or p is None:
                return None
            if str(r.get("side")) != win:
                pay -= q * p                 # filled and lost
        worst = pay if worst is None else min(worst, pay)
    return max(ZERO, -worst)


def unresolved_reserve(rec: Mapping[str, Any]) -> Decimal:
    b = _d(rec.get("unresolved_bound_usd_per_share")) \
        or UNRESOLVED_BOUND_PER_SHARE
    return sum((_d(r.get("qty")) * b for r in rec.get("unresolved_rows") or ()),
               ZERO)


# ------------------------------------------------------------ the state

def _section(doc: Dict[str, Any]) -> Dict[str, Any]:
    sec = doc.setdefault(SECTION, {})
    for k in ("holds", "settlements", "lanes"):
        sec.setdefault(k, {})
    return sec


def _arm(sec: Dict[str, Any], rec: Mapping[str, Any]) -> Optional[str]:
    """Install the record, or confirm the one installed. A different
    budget_id replaces it only after the old one is disarmed; the same id
    only with a higher `rev` and the same start."""
    cur = sec.get("record")
    if not isinstance(cur, Mapping):
        sec["record"], sec["disarmed"] = dict(rec), None
        return None
    if cur.get("budget_id") == rec.get("budget_id"):
        if cur.get("sig") == rec.get("sig"):
            return None
        if (int(rec.get("rev") or 0) > int(cur.get("rev") or 0)
                and rec.get("start_utc") == cur.get("start_utc")):
            sec["record"] = dict(rec)
            return None
        return "RECORD_CONFLICTS_WITH_INSTALLED"
    if not sec.get("disarmed"):
        return "ANOTHER_BUDGET_STILL_ARMED"
    doc_new = {"record": dict(rec), "disarmed": None, "holds": {},
               "settlements": {}, "lanes": {},
               "previous": {k: sec.get(k) for k in ("record", "disarmed")}}
    sec.clear()
    sec.update(doc_new)
    return None


def _figures(sec: Mapping[str, Any], now: dt.datetime) -> Dict[str, Any]:
    rec = sec["record"]
    start = _t(rec["start_utc"])
    repl = bool(rec.get("replenish_from_profit"))
    pnl_all, loss_all, day_loss, by_c = ZERO, ZERO, ZERO, {}
    day_pnl = ZERO
    for row in sec["settlements"].values():
        at, pnl = _t(row.get("at")), _d(row.get("pnl"))
        if at is None or pnl is None:
            raise ValueError("SETTLEMENT_ROW_UNREADABLE")
        if at < start:
            continue
        pnl_all += pnl
        loss_all += max(ZERO, -pnl)
        c = str(row.get("campaign") or "-")
        by_c[c] = by_c.get(c, ZERO) + max(ZERO, -pnl)
        if at.date() == now.date():
            day_pnl += pnl
            day_loss += max(ZERO, -pnl)
    consumed = max(ZERO, -pnl_all) if repl else loss_all
    day = max(ZERO, -day_pnl) if repl else day_loss
    held, by_hc = ZERO, {}
    for h in sec["holds"].values():
        v = _d(h.get("usd"))
        if v is None or v < ZERO:
            raise ValueError("HOLD_UNREADABLE")
        held += v
        c = str(h.get("campaign") or "-")
        by_hc[c] = by_hc.get(c, ZERO) + v
    unres = unresolved_reserve(rec)
    pending = held + unres
    total, daily = _d(rec["total_loss_budget_usd"]), _d(rec["daily_loss_limit_usd"])
    loss_room = min(total - consumed, daily - day)
    room = min(loss_room, _d(rec["max_account_risk_usd"])) - pending
    return {"consumed_usd": consumed, "day_loss_usd": day,
            "utc_day": now.strftime("%Y-%m-%d"), "held_usd": held,
            "unresolved_reserve_usd": unres, "pending_usd": pending,
            "total_left_usd": total - consumed, "day_left_usd": daily - day,
            "room_usd": room, "campaign_loss_usd": by_c,
            "campaign_held_usd": by_hc}


def _verdict(sec: Dict[str, Any], now: dt.datetime) -> Tuple[Optional[str], Dict[str, Any]]:
    """(refusal or None, figures). May set a PERSISTENT disarm."""
    if sec.get("disarmed"):
        return "DISARMED:%s" % sec["disarmed"].get("reason"), {}
    if sec.get("conflicts"):
        return "CONSUMED_WOULD_DECREASE", {}
    rec = sec["record"]
    if now >= _t(rec["expires_utc"]):
        sec["disarmed"] = {"reason": "EXPIRED", "at": now.isoformat()}
        return "DISARMED:EXPIRED", {}
    if now < _t(rec["start_utc"]):
        return "NOT_STARTED", {}
    try:
        f = _figures(sec, now)
    except ValueError as exc:
        return "STATE_UNREADABLE:%s" % exc, {}
    if f["total_left_usd"] <= ZERO:
        sec["disarmed"] = {"reason": "EXHAUSTED", "at": now.isoformat()}
        return "DISARMED:EXHAUSTED", f
    if f["day_left_usd"] <= ZERO:
        return "DAILY_LOSS_EXHAUSTED", f
    for lane, ln in sec["lanes"].items():
        if any(h.get("lane") == lane for h in sec["holds"].values()):
            at = _t((ln or {}).get("synced_at"))
            if at is None or (now - at).total_seconds() > MAX_SYNC_AGE_S:
                return "STALE_LANE_SYNC:%s" % lane, f
    return None, f


def _signal(why: Optional[str]) -> Optional[str]:
    if not why:
        return None
    if why.startswith("DISARMED"):
        return "DISARM_CANCEL_RECONCILE"
    return "CANCEL_RECONCILE"


def _strs(f: Mapping[str, Any]) -> Dict[str, Any]:
    return {k: ({a: str(b) for a, b in v.items()} if isinstance(v, dict)
                else str(v)) for k, v in f.items()}


def _txn(now: dt.datetime, env: Optional[Mapping[str, str]],
         file_path: Optional[str], body) -> Dict[str, Any]:
    """Load + verify record, take the lock, run `body(sec, doc)`; write if
    `body` returns (result, True). Every failure is a refusal."""
    rec, why = load_record(env)
    if rec is None:
        return {"ok": False, "reason": why, "signal": "CANCEL_RECONCILE"}
    p = file_path or RESV.path()
    if not p:
        return {"ok": False, "reason": "PATH_UNSET", "signal": "CANCEL_RECONCILE"}
    with RESV._Locked(p) as lk:                            # noqa: SLF001
        if lk.error or lk.fh is None:
            return {"ok": False, "reason": "LOCK_FAILED",
                    "signal": "CANCEL_RECONCILE"}
        doc = lk.read()
        if doc is None:
            return {"ok": False, "reason": "FILE_UNREADABLE",
                    "signal": "CANCEL_RECONCILE"}
        sec = _section(doc)
        before = json.dumps(sec, sort_keys=True, default=str)
        arm = _arm(sec, rec)
        if arm:
            return {"ok": False, "reason": arm, "signal": "CANCEL_RECONCILE"}
        out = body(sec, now)
        if json.dumps(sec, sort_keys=True, default=str) != before:
            if not lk.write(doc):
                return {"ok": False, "reason": "NOT_WRITTEN",
                        "signal": "CANCEL_RECONCILE"}
        return out


def status(now: dt.datetime, env: Optional[Mapping[str, str]] = None,
           file_path: Optional[str] = None) -> Dict[str, Any]:
    """Room, figures and the signal every lane acts on."""
    def body(sec, now):
        why, f = _verdict(sec, now)
        return dict(_strs(f), ok=why is None, reason=why,
                    signal=_signal(why),
                    budget_id=sec["record"]["budget_id"],
                    expires_utc=sec["record"]["expires_utc"],
                    switched=sec.get("switched"))
    return _txn(now, env, file_path, body)


def reserve(*, lane: str, key: str, usd: Any, now: dt.datetime,
            campaign: Any = None, market: Any = None,
            env: Optional[Mapping[str, str]] = None,
            file_path: Optional[str] = None) -> Dict[str, Any]:
    """Compare-and-set: hold `usd` iff it fits every limit, in one lock
    hold. Idempotent per key; an existing key may GROW only through the
    same check."""
    w = _d(usd)
    lane, key = str(lane or "").strip(), str(key or "").strip()
    if not lane or not key or w is None or w <= ZERO:
        return {"ok": False, "reason": "RESERVATION_UNREADABLE"}
    camp = str(campaign or "-")

    def body(sec, now):
        why, f = _verdict(sec, now)
        if why:
            return {"ok": False, "reason": why, "signal": _signal(why)}
        if lane not in sec["lanes"]:
            return {"ok": False, "reason": "LANE_NEVER_SYNCED"}
        old = _d((sec["holds"].get(key) or {}).get("usd")) or ZERO
        if key in sec["holds"] and sec["holds"][key].get("lane") != lane:
            return {"ok": False, "reason": "KEY_BELONGS_TO_ANOTHER_LANE"}
        if w <= old:
            return {"ok": True, "reason": None, "already_held": True,
                    "room_usd": str(f["room_usd"])}
        add = w - old
        rec = sec["record"]
        if add > f["room_usd"]:
            return {"ok": False, "reason": "WOULD_EXCEED_ROOM",
                    "room_usd": str(f["room_usd"]), "adding": str(add)}
        c_used = (f["campaign_loss_usd"].get(camp, ZERO)
                  + f["campaign_held_usd"].get(camp, ZERO))
        if c_used + add > _d(rec["max_campaign_loss_usd"]):
            return {"ok": False, "reason": "WOULD_EXCEED_CAMPAIGN",
                    "campaign_used_usd": str(c_used)}
        sec["holds"][key] = {"lane": lane, "usd": str(w), "campaign": camp,
                             "market": str(market or ""),
                             "at": now.isoformat()}
        sec["seq"] = int(sec.get("seq") or 0) + 1
        return {"ok": True, "reason": None, "already_held": False,
                "room_usd": str(f["room_usd"] - add), "seq": sec["seq"]}
    return _txn(now, env, file_path, body)


def settle_to(*, lane: str, keep: Mapping[str, Any], now: dt.datetime,
              env: Optional[Mapping[str, str]] = None,
              file_path: Optional[str] = None) -> Dict[str, Any]:
    """Statement of state for this lane's holds (own lane only). A key not
    named is released; a named amount can only SHRINK a hold; None keeps."""
    def body(sec, now):
        freed = ZERO
        for k, h in list(sec["holds"].items()):
            if h.get("lane") != lane:
                continue
            cur = _d(h.get("usd")) or ZERO
            if k not in keep:
                freed += cur
                del sec["holds"][k]
                continue
            new = _d(keep[k]) if keep[k] is not None else None
            if new is not None and ZERO <= new < cur:
                if new == ZERO:
                    del sec["holds"][k]
                else:
                    h["usd"] = str(new)
                freed += cur - new
        return {"ok": True, "reason": None, "freed_usd": str(freed)}
    return _txn(now, env, file_path, body)


def settle_groups(*, lane: str, groups: Mapping[str, Tuple[Iterable[str], Any]],
                  now: dt.datetime, env: Optional[Mapping[str, str]] = None,
                  file_path: Optional[str] = None) -> Dict[str, Any]:
    """Per market: (its keys, its capital at risk). The market's holds are
    shrunk, never grown, so together they carry min(held, risk): each key
    keeps min(its hold, what is left of the risk). risk None keeps all.
    Keys of this lane in no group are released."""
    keep: Dict[str, Any] = {}

    def body(sec, now):
        for _m, (keys, risk) in groups.items():
            left = _d(risk)
            for k in sorted(keys):
                cur = _d((sec["holds"].get(k) or {}).get("usd"))
                if left is None or cur is None:
                    keep[k] = None
                    continue
                keep[k] = min(cur, max(ZERO, left))
                left -= keep[k]
        return None
    pre = _txn(now, env, file_path, body)
    if pre is not None:
        return pre
    return settle_to(lane=lane, keep=keep, now=now, env=env,
                     file_path=file_path)


def settle_markets(*, lane: str, risk_by_market: Mapping[str, Any],
                   now: dt.datetime, env: Optional[Mapping[str, str]] = None,
                   file_path: Optional[str] = None) -> Dict[str, Any]:
    """`settle_groups`, grouping this lane's holds by their `market`. A
    market absent from `risk_by_market` carries nothing and is released."""
    groups: Dict[str, Tuple[list, Any]] = {}

    def body(sec, now):
        for k, h in sec["holds"].items():
            m = str(h.get("market") or "")
            if h.get("lane") == lane and m in risk_by_market:
                groups.setdefault(m, ([], risk_by_market[m]))[0].append(k)
        return None
    pre = _txn(now, env, file_path, body)
    if pre is not None:
        return pre
    return settle_groups(lane=lane, groups=groups, now=now, env=env,
                         file_path=file_path)


def sync_settlements(*, lane: str, rows: Mapping[str, Mapping[str, Any]],
                     now: dt.datetime, env: Optional[Mapping[str, str]] = None,
                     file_path: Optional[str] = None) -> Dict[str, Any]:
    """This lane's settled results ({market: {at, pnl, campaign}}).
    Additive and monotone: a row once stored may only get WORSE; a better
    figure is a conflict that refuses everyone until an operator looks."""
    def body(sec, now):
        start = _t(sec["record"]["start_utc"])
        added = 0
        for m, r in rows.items():
            at, pnl = _t(r.get("at")), _d(r.get("pnl"))
            if at is None or pnl is None:
                return {"ok": False, "reason": "SETTLEMENT_ROW_UNREADABLE",
                        "market": m}
            if at < start:
                continue
            k = "%s|%s" % (lane, m)
            old = sec["settlements"].get(k)
            if old is not None:
                if pnl > _d(old["pnl"]):
                    sec.setdefault("conflicts", {})[k] = {
                        "stored": old["pnl"], "offered": str(pnl)}
                elif pnl < _d(old["pnl"]):
                    old["pnl"] = str(pnl)
                continue
            sec["settlements"][k] = {"lane": lane, "at": at.isoformat(),
                                     "pnl": str(pnl),
                                     "campaign": str(r.get("campaign") or "-")}
            added += 1
        sec["lanes"].setdefault(lane, {})["synced_at"] = now.isoformat()
        why, _f = _verdict(sec, now)
        return {"ok": True, "reason": None, "added": added,
                "budget_reason": why, "signal": _signal(why)}
    return _txn(now, env, file_path, body)


# ----------------------------------------------- shadow + evidence gate

def is_superseded(reason: Any) -> bool:
    r = str(reason or "")
    return any(r.startswith(p) for p in SUPERSEDED_PREFIXES)


def classify(legacy_ok: bool, legacy_reason: Any, budget: Mapping[str, Any]
             ) -> str:
    """AGREE / EXPLAINED_SUPERSEDED / STRICTER_BUDGET / UNEXPLAINED."""
    b_ok = bool(budget.get("ok"))
    b_why = str(budget.get("reason") or "")
    fault = not b_ok and not (b_why.startswith("DISARMED")
                              or b_why in ("DAILY_LOSS_EXHAUSTED",
                                           "WOULD_EXCEED_ROOM",
                                           "WOULD_EXCEED_CAMPAIGN"))
    if fault:
        return "UNEXPLAINED"         # the budget could not be evaluated
    if legacy_ok == b_ok:
        return "AGREE"
    if not legacy_ok and is_superseded(legacy_reason):
        return "EXPLAINED_SUPERSEDED"
    if legacy_ok and not b_ok:
        return "STRICTER_BUDGET"
    return "UNEXPLAINED"


def record_shadow(*, lane: str, cls: str, recon_ok: bool,
                  now: dt.datetime, env: Optional[Mapping[str, str]] = None,
                  file_path: Optional[str] = None) -> Dict[str, Any]:
    """Count consecutive explained evaluations per lane. Latch `switched`
    once EVERY lane that has reported reaches N and reconciliation passes.
    The latch is one-way per budget; rollback is the MODE flag."""
    e = os.environ if env is None else env
    try:
        n_req = max(1, int(str(e.get(SWITCH_N_ENV) or DEFAULT_SWITCH_N)))
    except ValueError:
        n_req = DEFAULT_SWITCH_N

    def body(sec, now):
        sh = sec.setdefault("shadow", {})
        ln = sh.setdefault(lane, {"consecutive": 0, "total": 0})
        ln["total"] += 1
        ln["last"] = cls
        if cls == "UNEXPLAINED" or not recon_ok:
            ln["consecutive"] = 0
            ln["last_reset_at"] = now.isoformat()
        else:
            ln["consecutive"] += 1
        ready = all(v["consecutive"] >= n_req for v in sh.values())
        if ready and not sec.get("switched"):
            sec["switched"] = {"at": now.isoformat(), "n": n_req,
                               "lanes": sorted(sh)}
        return {"ok": True, "consecutive": ln["consecutive"],
                "required": n_req, "switched": sec.get("switched")}
    return _txn(now, env, file_path, body)


def enforcing(now: dt.datetime, env: Optional[Mapping[str, str]] = None,
              file_path: Optional[str] = None) -> bool:
    """Mode enforce AND the evidence latch set. Anything unreadable: False
    (legacy gates stay in force)."""
    if mode(env) != "enforce":
        return False
    st = status(now, env, file_path)
    return bool(st.get("switched"))


def overlay(legacy: Mapping[str, Any], *, lane: str, now: dt.datetime,
            recon_ok: bool = True, env: Optional[Mapping[str, str]] = None,
            file_path: Optional[str] = None,
            daily_room_usd: Any = None) -> Dict[str, Any]:
    """Combine a lane's legacy ACCOUNT verdict with the budget.

    off: legacy unchanged. shadow (or enforce before the latch): legacy
    decides, both logged and counted. enforce after the latch: superseded
    legacy refusals become report-only; every other legacy refusal still
    refuses; the budget must admit; loss room is the budget's."""
    m = mode(env)
    if m == "off":
        return dict(legacy)
    st = status(now, env, file_path)
    l_ok, l_why = bool(legacy.get("ok")), legacy.get("reason")
    cls = classify(l_ok, l_why, st)
    try:
        record_shadow(lane=lane, cls=cls, recon_ok=recon_ok, now=now,
                      env=env, file_path=file_path)
    except Exception:                                      # noqa: BLE001
        cls = "UNEXPLAINED"
    shadow = {"mode": m, "legacy_ok": l_ok, "legacy_reason": l_why,
              "budget": st, "class": cls, "enforcing": bool(
                  m == "enforce" and st.get("switched"))}
    if not shadow["enforcing"]:
        return dict(legacy, risk_budget_shadow=shadow)
    if not l_ok and not is_superseded(l_why):
        return dict(legacy, risk_budget_shadow=shadow)
    if not st.get("ok"):
        return dict(legacy, ok=False, reason="RISK_BUDGET:%s" % st.get("reason"),
                    risk_budget_signal=st.get("signal"),
                    superseded_legacy_reason=l_why,
                    risk_budget_shadow=shadow)
    room = _d(st.get("room_usd")) or ZERO
    dr = _d(daily_room_usd)
    if dr is not None:
        room = min(room, dr)
    return dict(legacy, ok=True, reason=None, loss_room_usd=str(room),
                superseded_legacy_reason=l_why, risk_budget_shadow=shadow)
