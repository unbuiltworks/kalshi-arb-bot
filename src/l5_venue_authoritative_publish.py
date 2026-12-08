"""Publisher glue for the venue-authoritative figure (account service only).

OFF unless `L5_VENUE_AUTHORITATIVE_PUBLISH` is exactly "1" AND the account
journal runs (`L5_ACCOUNT_JOURNAL=PUBLISH`). It makes NO venue request of
its own: it reads the journal the service already keeps and the buying
power the service already reads every 60 s (L5_LIVE_CASH). It writes
nothing to the store or the journal. Off, the account-risk record is
byte-for-byte what it was.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from typing import Any, Dict, List, Mapping, Optional, Tuple

from src import l5_lane_allocation as LA
from src import l5_venue_authoritative as VA

PUBLISH_ENV = "L5_VENUE_AUTHORITATIVE_PUBLISH"
REGISTER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "l5_venue_reconciliation_register.json")
REBUILD_S = 5.0
#: the existing journal variable: "lane=share,..."; required by lanes in
#: ENFORCE (each reader names itself), so two lanes cannot both spend the
#: same headroom
SHARES_ENV = "L5_ACCOUNT_LANE_SHARES"
#: readings kept. 64 at the 60 s cadence spans ~64 min, longer than the
#: 30 min journal-pass bound: with 16 (~16 min) a pass whose walk was long
#: lost its paired reading and refused CASH_NOT_READ (07:43:17Z 2026-12-08)
#: although the reading had been taken. Staleness is still judged by
#: CASH_MAX_AGE_S in compute(); retention changes no bound.
RING = 64


def publish_on(env: Optional[Mapping[str, str]] = None) -> bool:
    return str((os.environ if env is None else env).get(PUBLISH_ENV, "")
               or "") == "1"


def load_register(path: str = REGISTER_PATH) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def journal_inputs(journal: Any) -> Dict[str, Any]:
    """Flows, unreadable keys and paid earnings since the pinned anchor from
    the journal's current view; each venue row once (journal keys)."""
    from src import l5_account_journal as AJ
    flows = AJ.cash_flows(journal.current())
    anchor_t = VA.when(VA.ANCHOR_UTC)
    paid = VA.ZERO
    for e in journal.current():
        if e.get("kind") == AJ.EARNING and \
                e.get("status") in AJ.CREDITED_REWARD_STATUSES:
            t, amt = VA.when(e.get("time")), VA.dec(e.get("amount_usd"))
            if t is None and isinstance(e.get("row"), Mapping):
                #: the earnings route dates a row by its program day
                t = VA.when("%sT00:00:00Z" % str(e["row"].get("date"))[:10])
            if amt is None:
                paid = None
                break
            #: an undated paid earning is not attributed to the window (it
            #: only affects the reported split, never the headroom)
            if t is not None and t >= anchor_t:
                paid += amt
    return {"flows": flows["rows"], "unreadable_keys": flows["unreadable_keys"],
            "paid_earnings_usd": paid,
            "journal": {"corrupt": journal.corrupt,
                        "full_pass_utc": journal.cursor.get("full_pass_utc"),
                        "last_pass_utc": journal.cursor.get("last_pass_utc")}}


class State:
    def __init__(self) -> None:
        self.n = 0
        self.cash: List[Tuple[dt.datetime, Any]] = []
        self.last: Optional[Dict[str, Any]] = None
        self.built_at = -1e18
        self.register = load_register()

    def note_cash(self, wall: dt.datetime, value: Any,
                  key: Any = None) -> None:
        """Record one cash READING. `key` identifies the reading (the
        runner's monotonic read time): the same reading seen again on a
        later tick is not a new entry. Without that, the wall time derived
        on each tick jitters, every tick appended a copy, and the ring of
        RING entries covered only seconds -- so no reading older than the
        last journal pass survived and the block refused CASH_NOT_READ."""
        if value is None:
            return
        if key is not None and getattr(self, "_cash_key", None) == key:
            return
        if self.cash and self.cash[-1][0] == wall:
            return
        self._cash_key = key
        self.cash = (self.cash + [(wall, value)])[-RING:]

    def cash_before(self, t: Optional[dt.datetime]
                    ) -> Tuple[Any, Optional[dt.datetime]]:
        """The newest cash reading taken at or before the journal pass
        started, so no flow can be in the cash and missing from the
        journal."""
        if t is None:
            return None, None
        best = [c for c in self.cash if c[0] <= t]
        return (best[-1][1], best[-1][0]) if best else (None, None)


def build(st: State, *, journal: Any, ceiling: Any, now: dt.datetime,
          boots: int = 0, lane_shares: Any = None,
          shares_given: bool = False) -> Dict[str, Any]:
    ji = journal_inputs(journal)
    cash, cash_t = st.cash_before(VA.when(ji["journal"]["last_pass_utc"]))
    st.n += 1
    return VA.compute(
        now=now, sequence=int(boots) * 10 ** 9 + st.n, ceiling=ceiling,
        cash_usd=cash, cash_read_utc=cash_t, flows=ji["flows"],
        unreadable_keys=ji["unreadable_keys"],
        paid_earnings_usd=ji["paid_earnings_usd"], journal=ji["journal"],
        register=st.register,
        lane_shares=(lane_shares if shares_given
                     else os.environ.get(SHARES_ENV)))


def step(runner: Any, now: float, wall: Optional[dt.datetime] = None,
         emit: Any = None) -> None:
    if not publish_on():
        return
    wall = wall or dt.datetime.now(dt.timezone.utc)
    st = getattr(runner, "_venue_auth", None)
    if st is None:
        st = runner._venue_auth = State()
    cash_t = getattr(runner, "available_cash_t", None)
    if cash_t is not None:
        cw = getattr(runner, "available_cash_wall", None)
        if not isinstance(cw, dt.datetime):
            cw = wall - dt.timedelta(seconds=float(now) - float(cash_t))
        st.note_cash(cw, getattr(runner, "available_cash_usd", None),
                     key=float(cash_t))
    if now - st.built_at < REBUILD_S:
        return
    st.built_at = now
    pub = getattr(runner, "_account_journal", None)
    try:
        if pub is None:
            raise LookupError("journal")
        blk = build(st, journal=pub.journal, now=wall,
                    ceiling=runner.account_risk_line().get(
                        "cumulative_loss_ceiling_usd"),
                    boots=int(pub.journal.cursor.get("boots") or 0),
                    lane_shares=LA.current_shares(runner, float(now)),
                    shares_given=True)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        st.n += 1
        blk = VA.seal({"schema": VA.SCHEMA, "sequence": st.n,
                       "as_of_utc": VA.iso(wall), "status": "REFUSED",
                       "reason": "BUILD_FAILED:%s" % type(exc).__name__})
    key = (blk.get("status"), blk.get("reason"), blk.get("headroom_usd"))
    if emit is not None and key != getattr(st, "_emitted", None):
        st._emitted = key
        emit("L5_VENUE_AUTHORITATIVE", {k: blk.get(k) for k in (
            "status", "reason", "sequence", "trading_only_usd",
            "incentives", "net_strategy_usd", "lifetime_for_ceiling_usd",
            "ceiling_usd", "headroom_usd", "content_sha256")})
    st.last = blk


def lines(runner: Any) -> Dict[str, Any]:
    """{} when off; else the one added key. Never raises."""
    try:
        if not publish_on():
            return {}
        st = getattr(runner, "_venue_auth", None)
        if st is None or st.last is None:
            return {VA.BLOCK_KEY: None}
        return {VA.BLOCK_KEY: st.last}
    except Exception:                                          # noqa: BLE001
        return {VA.BLOCK_KEY: None}
