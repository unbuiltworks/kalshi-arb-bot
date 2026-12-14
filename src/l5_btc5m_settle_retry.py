"""Durable, asynchronous settlement retry for BTC5m windows (opt-in).

WHY. The close-time check (`l5_btc5m_settle_recon`, 3 reads 2 s apart) and
the close-time `Session.settle()` (one read with `settle_wait_s` 0) both
finish within seconds of the close, but the venue publishes settlement
later. A window that missed them stayed PENDING -- cost reserved -- until
the next window's mid-window pass, and two such windows trip the campaign
gate (`CAMPAIGN_TOO_MANY_UNSETTLED_WINDOWS`, observed 2026-12-13 23:45Z).

WHAT. A background thread READS, with bounded exponential backoff and no
give-up, until each pending window leaves the pending set:
  * the AUTHORITATIVE verdict, `transport.settlement(slug)` -- the same
    route `reconcile_pending` / `recover_settlements` already use;
  * the PUBLIC market record (`settlementPrice` / `priceToBeat`), as a
    cross-check only. It is never accounting input and never releases.

The execution loop calls `apply(ex)` once per step. It does no I/O beyond
the small state file: it books cached AUTHORITATIVE terminal verdicts
through the existing idempotent `ex.settle()` and frees room through the
existing `ex.sync_reservation()`. So:
  * nothing is released without the venue's terminal `settlementPx`
    (exactly as `reconcile_pending`); a provisional settle stays pending;
  * a duplicate verdict writes nothing (`ex.settle` is idempotent);
  * a CONFLICT -- our candle outcome, the public outcome and the
    authoritative outcome not all agreeing where readable, or `ex.settle`
    refusing the other side -- is NOT booked: the market is HELD (its
    reserve kept, the gate unchanged), flagged `L5_BTC5M_SETTLE_RETRY_
    CONFLICT`, and every other settle path skips it (`held_markets()`).
    Clearing a hold is an operator action (edit/remove the state file).

DURABLE. The pending set is the executor's (derived from the durable
ledger). Retry bookkeeping and holds live in a JSON file beside the ledger,
written atomically, so a restart resumes the backoff and keeps holds.

The thread never touches the executor: the loop hands it a snapshot of the
pending set. Flag `L5_BTC5M_SETTLE_RETRY=ON`; default OFF.
"""
from __future__ import annotations

import json
import os
import threading
import time
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

ENV = "L5_BTC5M_SETTLE_RETRY"
EVENT = "L5_BTC5M_SETTLE_RETRY"
CONFLICT_EVENT = "L5_BTC5M_SETTLE_RETRY_CONFLICT"
BASE_S = 5.0
CAP_S = 30.0
TICK_S = 1.0
D = Decimal

#: the active instance, if any; `held_markets()` reads it
ACTIVE: Optional["SettleRetry"] = None


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (e.get(ENV) or "").strip().upper() == "ON"


def held_markets() -> frozenset:
    """Markets held on a settlement conflict. Empty when the retry is off."""
    a = ACTIVE
    if a is None:
        return frozenset()
    try:
        return a.held()
    except Exception:                                          # noqa: BLE001
        return frozenset()


def backoff_s(attempts: int, base: float = BASE_S, cap: float = CAP_S) -> float:
    n = max(0, int(attempts) - 1)
    return float(min(cap, base * (2 ** min(n, 16))))


class SettleRetry:
    def __init__(self, state_path: str, *,
                 read_settlement: Callable[[str], Any],
                 read_public: Optional[Callable[[str], Optional[str]]] = None,
                 own_outcome: Optional[Callable[[str], Optional[str]]] = None,
                 clock: Callable[[], float] = time.time,
                 log: Optional[Callable[[str, Mapping[str, Any]], None]]
                 = None) -> None:
        self.path = state_path
        self.read_settlement = read_settlement
        self.read_public = read_public
        self.own_outcome = own_outcome
        self.clock = clock
        self.log = log
        self._lock = threading.Lock()
        self._pending: List[str] = []
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.state: Dict[str, Dict[str, Any]] = self._load()

    # ---- durable state -------------------------------------------------
    def _load(self) -> Dict[str, Dict[str, Any]]:
        try:
            with open(self.path) as fh:
                doc = json.load(fh)
            m = doc.get("markets") if isinstance(doc, Mapping) else None
            return {str(k): dict(v) for k, v in (m or {}).items()
                    if isinstance(v, Mapping)}
        except FileNotFoundError:
            return {}
        except Exception:                                      # noqa: BLE001
            #: unreadable: keep a copy, start clean. Holds are re-derived
            #: only where evidence still exists; nothing is released by it.
            try:
                os.replace(self.path, self.path + ".corrupt")
            except Exception:                                  # noqa: BLE001
                pass
            return {}

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w") as fh:
                json.dump({"markets": self.state}, fh, sort_keys=True,
                          default=str)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except Exception:                                      # noqa: BLE001
            pass

    def _emit(self, kind: str, rec: Mapping[str, Any]) -> None:
        if self.log is not None:
            try:
                self.log(kind, dict(rec))
            except Exception:                                  # noqa: BLE001
                pass

    def held(self) -> frozenset:
        with self._lock:
            return frozenset(m for m, r in self.state.items()
                             if r.get("conflict"))

    # ---- reads (background thread) ------------------------------------
    def poll(self, now: Optional[float] = None) -> List[str]:
        """Read every DUE pending market once. Blocking I/O: run it off the
        execution loop. Returns the markets read. Never raises."""
        now = self.clock() if now is None else float(now)
        with self._lock:
            pend = list(self._pending)
            due = []
            for m in sorted(pend):
                r = self.state.setdefault(m, {"first_seen": now,
                                              "attempts": 0, "next_at": now})
                if r.get("verdict") or r.get("conflict"):
                    continue          # awaiting apply(), or held
                if float(r.get("next_at") or 0) <= now:
                    due.append(m)
        for m in due:
            verdict: Optional[Dict[str, Any]] = None
            why = None
            try:
                v = self.read_settlement(m)
                if isinstance(v, Mapping) and v.get("terminal"):
                    px = _px(v.get("settlement_px"))
                    if px in (D(0), D(1)):
                        verdict = {"up_won": px == D(1),
                                   "settlement_px": str(px)}
                    else:
                        why = "SETTLEMENT_NOT_BINARY"
                else:
                    why = (v.get("not_terminal_reason")
                           if isinstance(v, Mapping) else None) \
                        or "VENUE_SETTLEMENT_NOT_SEEN"
            except Exception as exc:                           # noqa: BLE001
                why = "READ_FAILED:%s" % type(exc).__name__
            pub = None
            if self.read_public is not None:
                try:
                    pub = self.read_public(m)
                except Exception:                              # noqa: BLE001
                    pub = None
            with self._lock:
                r = self.state.setdefault(m, {"first_seen": now,
                                              "attempts": 0})
                r["attempts"] = int(r.get("attempts") or 0) + 1
                r["last_at"] = now
                if pub in ("UP", "DOWN"):
                    r["public_outcome"] = pub
                if verdict is not None:
                    r["verdict"] = verdict
                    r.pop("last_why", None)
                else:
                    r["last_why"] = why
                    r["next_at"] = now + backoff_s(r["attempts"])
            self._emit(EVENT, {"market": m, "phase": "READ",
                               "attempts": r["attempts"],
                               "verdict": verdict, "why": why,
                               "public_outcome": pub,
                               "next_at": r.get("next_at")})
        if due:
            with self._lock:
                self._save()
        return due

    # ---- booking (execution loop) -------------------------------------
    def apply(self, ex: Any) -> Optional[Dict[str, Any]]:
        """Book cached authoritative verdicts. Local only. Never raises."""
        try:
            pend = sorted(str(m) for m in ex.pending_settlement())
        except Exception as exc:                               # noqa: BLE001
            return {"error": type(exc).__name__}
        out: Dict[str, Any] = {"settled": [], "held": [], "pending": []}
        changed = False
        with self._lock:
            self._pending = pend
            for m in list(self.state):
                if m not in pend:
                    #: no longer pending (booked here or elsewhere); a hold
                    #: is kept until an operator clears it
                    if not self.state[m].get("conflict"):
                        del self.state[m]
                        changed = True
            ready = [(m, dict(self.state[m]["verdict"])) for m in pend
                     if m in self.state and self.state[m].get("verdict")
                     and not self.state[m].get("conflict")]
        for m, v in ready:
            auth = "UP" if v["up_won"] else "DOWN"
            own = None
            if self.own_outcome is not None:
                try:
                    own = self.own_outcome(m)
                except Exception:                              # noqa: BLE001
                    own = None
            with self._lock:
                pub = self.state.get(m, {}).get("public_outcome")
            seen = {k: x for k, x in (("authoritative", auth),
                                      ("public", pub), ("own", own))
                    if x in ("UP", "DOWN")}
            conflict = None
            if len(set(seen.values())) > 1:
                conflict = {"outcomes": seen}
            else:
                try:
                    rec = ex.settle(m, bool(v["up_won"]))
                except ValueError as exc:
                    conflict = {"outcomes": seen,
                                "settle_refused": str(exc)[:160]}
                    rec = None
                except Exception as exc:                       # noqa: BLE001
                    rec = None
                    with self._lock:
                        r = self.state.get(m)
                        if r is not None:
                            r.pop("verdict", None)
                            r["last_why"] = "SETTLE_ERROR:%s" % type(exc).__name__
                            r["next_at"] = self.clock() + backoff_s(
                                int(r.get("attempts") or 1))
                    changed = True
                    out["pending"].append(m)
                    continue
                if rec is not None:
                    if rec.get("provisional"):
                        #: an order of ours unresolved: read again later
                        with self._lock:
                            r = self.state.get(m)
                            if r is not None:
                                r.pop("verdict", None)
                                r["last_why"] = "ORDERS_UNRESOLVED"
                                r["next_at"] = self.clock() + backoff_s(
                                    int(r.get("attempts") or 1))
                        changed = True
                        out["pending"].append(m)
                        continue
                    out["settled"].append({
                        "market": m, "up_won": bool(v["up_won"]),
                        "settlement_pnl": str(rec.get("settlement_pnl")),
                        "already": bool(rec.get("already_settled"))})
            if conflict is not None:
                with self._lock:
                    r = self.state.setdefault(m, {})
                    r["conflict"] = dict(conflict, at=self.clock())
                changed = True
                out["held"].append(m)
                self._emit(CONFLICT_EVENT, {
                    "market": m, "conflict": conflict,
                    "reserve": "HELD",
                    "note": ("not booked; reserve kept; operator must "
                             "resolve")})
        if out["settled"]:
            try:
                out["reservation"] = ex.sync_reservation()
            except Exception as exc:                           # noqa: BLE001
                out["reservation"] = {"error": type(exc).__name__}
            with self._lock:
                for s in out["settled"]:
                    self.state.pop(s["market"], None)
            changed = True
        if changed:
            with self._lock:
                self._save()
        if out["settled"] or out["held"]:
            self._emit(EVENT, dict(out, phase="APPLY"))
        return out

    # ---- thread --------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.poll()
                except Exception:                              # noqa: BLE001
                    pass
                self._stop.wait(TICK_S)
        self._thread = threading.Thread(target=loop, daemon=True,
                                        name="l5-btc5m-settle-retry")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def _px(v: Any) -> Optional[Decimal]:
    if isinstance(v, Mapping):
        v = v.get("value")
    if v is None or isinstance(v, bool):
        return None
    try:
        return D(str(v))
    except Exception:                                          # noqa: BLE001
        return None


def public_outcome(doc: Any, market: str) -> Optional[str]:
    """UP/DOWN from the PUBLIC record's settlementPrice vs priceToBeat."""
    from src import l5_btc5m_settle_recon as SR
    s, k = SR._venue_terms(doc, market)                        # noqa: SLF001
    return SR._outcome(s, k)                                   # noqa: SLF001


def own_outcome(series: Iterable[Any], window_start: float,
                window_end: float) -> Optional[str]:
    """UP/DOWN from OUR candles, same stamps as settle_recon."""
    from src import l5_btc5m_settle_recon as SR
    by = dict(series)
    ks = int(round(float(window_start))) - 1
    ke = int(round(float(window_end))) - 1
    return SR._outcome(SR._dec(by.get(ke)), SR._dec(by.get(ks)))  # noqa: SLF001
