"""THE ACCOUNT LEDGER'S EVENT JOURNAL AND THE ONE CANONICAL RISK SNAPSHOT.

OWNER 2026-12-07 (issue #251, "permanently fix accounting"): the existing
account service is the SOLE publisher of every account-wide figure. This
module lives inside it. It is not a service and it holds no second ledger:
the booked figure it starts from is the store's own lifetime figure, behind
the store's own 2026-11-16 re-anchor, which it never moves.

WHAT IT ADDS, all OFF unless `L5_ACCOUNT_JOURNAL` is exactly `PUBLISH`:

  JOURNAL    every venue row (trade, position resolution, deposit,
             withdrawal, bonus, rebate, transfer, reward earning, anything
             unrecognised) appended ONCE to an append-only, hash-chained
             file on this service's volume, keyed by the venue's own id.
             Serving a row again changes nothing; a row whose content
             changed is appended as a REVISION, never overwritten.
  CURSOR     a durable record of how far the feed has been read. Only a
             pass the venue ended itself (`eof`) counts as complete; short
             overlapping passes pick up new rows between complete ones, and
             every row is deduplicated by key, so overlap is free.
  CORRECTIONS an append-only, hash-chained, audited log (who, why, when,
             evidence). A correction that LOWERS the figure counts at once.
             One that RAISES it counts only once the owner has approved the
             log state that contains it (`L5_ACCOUNT_CORRECTIONS_APPROVED`
             = that entry's hash).
  RECONCILE  opening cash + signed cash flows = closing cash, from the
             ledger's own flat cash anchor; positions; unsettled exposure.
             Each with an explicit residual.
  SNAPSHOT   one versioned, timestamped, sequenced, hashed block with
             realized trading P&L, confirmed incentives, fees, net P&L, the
             unresolved reserve and the lifetime / daily / drawdown headroom
             against the EXISTING limits. `l5_account_snapshot.evaluate` is
             the only reader.

CASH-FLOW TAXONOMY. Sign: positive is cash INTO the account.
  TRADE        per fill: -(shares x own price) - fee. A negative fee is a
               per-fill rebate. Inside realized trading P&L, once.
  SETTLEMENT   per market: + payout. The venue serves no settlement-credit
               row, so this is arithmetic on confirmed fills and the
               ledger's settlement value. Inside realized trading P&L.
  DEPOSIT (+), WITHDRAWAL (-), BONUS (+), REBATE (+, a rebate paid as its
  own row), TRANSFER (signed as the venue states it; direction unverified)
               EXTERNAL cash flows. Never trading performance, never in a
               loss gate, and never a reason to refuse.
  REWARD_EARNING  the incentives endpoint's rows. ATTRIBUTION ONLY, never
               cash: the money itself arrives as an activity row, so a
               reward cannot be counted from both places.
  UNKNOWN      anything else. Kept, never zeroed: an unreadable amount makes
               the cash identity unevaluable, which refuses.

WHAT COUNTS AGAINST THE CUMULATIVE CEILING.
    realized trading P&L  = the ledger's booked lifetime figure
                            + booked corrections
    unresolved reserve    = losses the venue's fills show and the ledger
                            lacks; the worst case of a market whose
                            settlement is unknown; audited RESERVE entries;
                            cash the identity cannot explain. Always <= 0.
    conservative lifetime = realized + reserve      (judged against the
                                                     ceiling)
  A difference in the account's favour is reported as pending and adds
  nothing until a correction is booked and approved.

No method of the store is called for writing and `store.state` is never
assigned. The only venue requests are GETs of the activity feed and the
incentives earnings route through the service's existing transport.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from decimal import Decimal as D
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from src import l5_account_snapshot as SNAP
from src import l5_cost_basis_audit as CBA
from src import l5_lane_allocation as LA
from src import l5_venue_basis as VB
from src import l5_venue_basis_report as VBR
from src import l5_venue_cost_attestation as VCA

MODE_ENV = "L5_ACCOUNT_JOURNAL"
MODE_PUBLISH = "PUBLISH"
MODE_OFF = "OFF"
DIR_ENV = "L5_ACCOUNT_JOURNAL_DIR"
#: the hash of the corrections-log entry the owner approved up to
APPROVED_ENV = "L5_ACCOUNT_CORRECTIONS_APPROVED"

EVENTS_FILE = "events.jsonl"
CORRECTIONS_FILE = "corrections.jsonl"
CURSOR_FILE = "cursor.json"
GENESIS = "0" * 64

EARNINGS_PATH = "/v1/incentives/earnings"
EARNINGS_KEYS = ("earnings", "rewards", "data", "items", "results")

#: pacing. A complete pass is repeated this often; short passes between.
FULL_REFRESH_S = 6 * 3600.0
INCREMENTAL_REFRESH_S = 120.0
#: a short pass ends after this many consecutive pages holding no row whose
#: KEY the journal lacks (a restated row is recorded, but is not a new row:
#: see Ingest.step)
OVERLAP_PAGES = 3
MAX_PAGES = 800
#: a journal not read within these is stale, and stale refuses
JOURNAL_MAX_AGE_S = 1800.0
FULL_MAX_AGE_S = 86400.0
#: a position the journal has not caught up with is LAGGING for this long,
#: then a mismatch
POSITION_GRACE_S = 900.0
#: POSITION-MISMATCH REFRESH (2026-12-14). OFF unless set to a positive
#: number of seconds. While the snapshot reports positions that do not net
#: to the journal's fills, the short pass falls due after this many seconds
#: instead of INCREMENTAL_REFRESH_S, and the runner's disarmed reconcile
#: (two GETs: positions, open orders) is due as often
#: (`l5_pmus_live_runner.journal_mismatch_reconcile_due`). Nothing is
#: relaxed: the grace, the alert and the refusal are exactly as before; the
#: two inputs they compare are only read sooner. Clamped to
#: [MISMATCH_REFRESH_MIN_S, INCREMENTAL_REFRESH_S].
MISMATCH_REFRESH_ENV = "L5_POSITION_MISMATCH_REFRESH_S"
MISMATCH_REFRESH_MIN_S = 15.0
CASH_TOLERANCE_USD = D("0.05")
CASH_VERDICT_MAX_AGE_S = 3600.0

TRADE, RESOLUTION, CASH, EARNING, UNKNOWN = (
    "TRADE", "RESOLUTION", "CASH", "REWARD_EARNING", "UNKNOWN")
DEPOSIT, WITHDRAWAL, BONUS, REBATE, TRANSFER = (
    "DEPOSIT", "WITHDRAWAL", "BONUS", "REBATE", "TRANSFER")
#: a venue credit the OWNER classified as goodwill (e.g. an outage
#: payment): never trading P&L, never a reward or rebate, never capital.
#: Only ever assigned by an owner-pinned CLASSIFY (TRANSFER_CLASSIFY_ENV).
GOODWILL = "GOODWILL_VENUE_CREDIT"
EXTERNAL = (DEPOSIT, WITHDRAWAL, BONUS, REBATE, TRANSFER, GOODWILL)
#: THE FOUR CLASSES (owner 2026-12-07, issue #251), never merged:
EXTERNAL_CAPITAL, INTERNAL_TRANSFER, PROMOTIONAL_BONUS, STRATEGY_INCENTIVE = (
    "EXTERNAL_CAPITAL", "INTERNAL_TRANSFER", "PROMOTIONAL_BONUS",
    "STRATEGY_INCENTIVE")
CLASS_OF = {DEPOSIT: EXTERNAL_CAPITAL, WITHDRAWAL: EXTERNAL_CAPITAL,
            TRANSFER: INTERNAL_TRANSFER, BONUS: PROMOTIONAL_BONUS,
            REBATE: STRATEGY_INCENTIVE,
            #: the closest of the four owner classes: a non-trading,
            #: non-capital, non-incentive credit from the venue
            GOODWILL: PROMOTIONAL_BONUS}
#: cash categories that are strategy incentives on their face. A referral
#: bonus is NOT one: it is promotional and is reported on its own.
INCENTIVE = (REBATE,)

#: PROPOSALS, each OFF unless exactly "1". Off, the figure the limit is
#: judged on is the one it was judged on before this module existed; the
#: snapshot states the before and the after either way.
EQUITY_NET_OF_FLOWS_ENV = "L5_ACCOUNT_EQUITY_NET_OF_FLOWS"
#: "lane=share,lane=share"; unset, no lane budget is published
LANE_SHARES_ENV = "L5_ACCOUNT_LANE_SHARES"
#: PROPOSAL, OFF unless exactly "1": resume from the durable checkpoint at
#: boot instead of forcing a complete venue pass (see Ingest.resume_from)
RESUME_ENV = "L5_ACCOUNT_JOURNAL_RESUME"


def resume_on(env: Optional[Mapping[str, str]] = None) -> bool:
    return str((os.environ if env is None else env).get(RESUME_ENV, "")
               or "") == "1"


def checkpoint_age_s(journal: "Journal", wall: dt.datetime
                     ) -> Tuple[Optional[float], str]:
    """(age of the persisted complete pass, reason). The age is None -- and
    the boot must make a complete pass -- unless the on-disk checkpoint is
    exactly the chain that was replayed: not corrupt, no torn tail, and the
    cursor's recorded head and event count equal the verified chain's. A
    process killed between an append and note_pass fails this check and
    falls back to a complete pass (never to a weaker claim)."""
    c = journal.cursor
    if journal.corrupt is not None:
        return None, "JOURNAL_CORRUPT"
    if journal.torn_tail:
        return None, "TORN_TAIL"
    raw = c.get("full_pass_utc")
    if not raw:
        return None, "NO_COMPLETE_PASS"
    try:
        t = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None, "FULL_PASS_UNREADABLE"
    if t.tzinfo is None:
        return None, "FULL_PASS_UNREADABLE"
    if c.get("head") != journal.head or \
            int(c.get("events") or -1) != len(journal.events):
        return None, "CHECKPOINT_NOT_AT_HEAD"
    age = (wall - t).total_seconds()
    if age < 0 or age >= FULL_REFRESH_S:
        return None, "CHECKPOINT_TOO_OLD"
    return age, "RESUMED"

#: venue activity type (lower case) -> (category, sign rule)
#:   "+": +|amount|   "-": -|amount|   "=": as the venue states it
CASH_TYPES = {
    "activity_type_account_deposit": (DEPOSIT, "+"),
    "activity_type_account_withdrawal": (WITHDRAWAL, "-"),
    "activity_type_referral_bonus": (BONUS, "+"),
    "activity_type_taker_fee_rebate": (REBATE, "+"),
    "activity_type_transfer": (TRANSFER, "="),
}
#: a cash row in one of these states moved no money
VOID_STATUS = ("FAIL", "CANCEL", "REJECT", "REVERS", "DECLIN", "EXPIRE")
PENDING_STATUS = ("PENDING", "PROCESSING", "INITIATED", "SUBMITTED")
#: fields of an earnings row that change as it is paid; kept out of its key
EARNING_VOLATILE = ("status", "updateTime", "updatedAt", "paidAt", "paidTime",
                    "transactionId")

#: reward statuses that mean the venue paid (as `l5_realized_bridge`); any
#: other status, including one never seen, is an accrual and not money
CREDITED_REWARD_STATUSES = ("PAID", "CREDITED", "COMPLETED", "SETTLED",
                            "DISTRIBUTED")

MANUAL = "MANUAL_ORDER_INDICATOR_MANUAL"
AUTOMATIC = "MANUAL_ORDER_INDICATOR_AUTOMATIC"

RESULT, RESERVE_KIND, VOID, CLASSIFY = "RESULT", "RESERVE", "VOID", "CLASSIFY"
CORRECTION_KINDS = (RESULT, RESERVE_KIND, VOID, CLASSIFY)
CORRECTION_FIELDS = ("id", "kind", "who", "why", "when_utc", "evidence")

_SERIES_TAIL = re.compile(r"-\d{4}-\d{2}-\d{2}.*$")


def mode(env: Optional[Mapping[str, str]] = None) -> str:
    e = os.environ if env is None else env
    raw = str(e.get(MODE_ENV) or "").strip()
    return MODE_PUBLISH if raw == MODE_PUBLISH else MODE_OFF


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _iso(t: Optional[dt.datetime]) -> Optional[str]:
    return None if t is None else t.astimezone(dt.timezone.utc).isoformat()


def _s(x: Any) -> Optional[str]:
    return None if x is None else str(x)


# ------------------------------------------------------------ classification

def _kind(row: Mapping[str, Any]) -> str:
    return str(row.get("type") or row.get("kind") or "").strip().lower()


def _row_time(row: Mapping[str, Any]) -> Optional[dt.datetime]:
    t = VCA.row_time(row)
    if t is None:
        for v in row.values():
            if isinstance(v, Mapping):
                t = VCA.row_time(v)
                if t is not None:
                    break
    return t


def series_of(market: Any) -> str:
    return _SERIES_TAIL.sub("", str(market or "")) or "?"


def origin_of(row: Mapping[str, Any]) -> str:
    """MANUAL / AUTOMATIC / UNKNOWN, from the venue's own indicator on our
    side of the trade. Attribution only: no total reads this."""
    body = CBA._payload(row)
    seen = set()
    for ex in (CBA._exec_objects(body) if isinstance(body, Mapping) else []):
        order = ex.get("order") if isinstance(ex.get("order"), Mapping) else {}
        v = str(order.get("manualOrderIndicator")
                or ex.get("manualOrderIndicator") or "").strip().upper()
        if v:
            seen.add(v)
    if seen == {MANUAL}:
        return "MANUAL"
    if seen == {AUTOMATIC}:
        return "AUTOMATIC"
    return "UNKNOWN"


def our_fee(row: Mapping[str, Any]) -> Optional[D]:
    """The commission on OUR side of a trade, as the venue states it:
    positive is a fee charged, negative a per-fill rebate. Reported beside
    the trading figure, which already contains it; None when unreadable."""
    body = CBA._payload(row)
    if not isinstance(body, Mapping):
        return None
    ex = body.get("aggressorExecution" if body.get("isAggressor")
                  else "passiveExecution")
    if not isinstance(ex, Mapping):
        return None
    return CBA._d(ex.get("commissionNotionalCollected"))


def classify(row: Any, source: str = "activities") -> Dict[str, Any]:
    """One venue row as a journal event (without sequence or hashes).

    The key is the venue's own id for the row. Where the venue gives none, a
    deterministic key is derived from the row's content and the event says
    so (`key_derived`), so two servings of one row still collapse to one.
    """
    if not isinstance(row, Mapping):
        row = {"unreadable": str(row)[:200]}
    canon = SNAP.canonical_json(row)
    sha = _sha(canon)
    ev: Dict[str, Any] = {
        "source": source, "venue_type": None, "kind": UNKNOWN,
        "category": UNKNOWN, "venue_id": None, "key_derived": False,
        "time": None, "market": None, "cash_usd": None, "status": None,
        "counted": True, "sign_verified": True, "row_sha256": sha,
        "row": json.loads(canon)}
    if source == "earnings":
        stable = {k: v for k, v in row.items() if k not in EARNING_VOLATILE}
        rid = row.get("id") or row.get("earningId")
        ev.update(kind=EARNING, category=EARNING,
                  venue_type="incentives_earning",
                  venue_id=_s(rid), key_derived=rid in (None, ""),
                  market=_s(row.get("marketSlug")),
                  status=str(row.get("status") or "STATUS_ABSENT").upper(),
                  time=_iso(_row_time(row)))
        amt = CBA._d(row.get("reward"))
        if amt is None:
            amt = CBA._d(row.get("amount"))
        ev["amount_usd"] = _s(amt)
        ev["key"] = ("earning:%s" % rid if rid not in (None, "") else
                     "earning~%s" % _sha(SNAP.canonical_json(stable))[:24])
        return ev
    kind = _kind(row)
    body = CBA._payload(row)
    ev["venue_type"] = kind or None
    ev["time"] = _iso(_row_time(row))
    if kind in CBA.FILL_KINDS:
        rid = VCA._row_id(row)
        ev.update(kind=TRADE, category=TRADE, venue_id=rid,
                  key_derived=rid is None, market=CBA._row_market(row) or None,
                  origin=origin_of(row))
        ev["fee_usd"] = _s(our_fee(row))
        ev["key"] = "trade:%s" % rid if rid is not None \
            else "trade~%s" % sha[:24]
        return ev
    if kind in VBR.RESOLUTION_KINDS:
        rid = body.get("id") if isinstance(body, Mapping) else None
        market = CBA._row_market(row) or None
        ev.update(kind=RESOLUTION, category="SETTLEMENT", venue_id=_s(rid),
                  key_derived=rid in (None, ""), market=market)
        if rid not in (None, ""):
            ev["key"] = "resolution:%s" % rid
        elif market and ev["time"]:
            #: stable against a re-serve that only touches other fields;
            #: two resolutions of one market at different times stay two
            ev["key"] = "resolution~%s|%s" % (market, ev["time"])
        else:
            ev["key"] = "resolution~%s" % sha[:24]
        return ev
    chg = row.get("accountBalanceChange")
    if isinstance(chg, Mapping) or kind in CASH_TYPES:
        chg = chg if isinstance(chg, Mapping) else {}
        cat, rule = CASH_TYPES.get(kind, (UNKNOWN, "?"))
        rid = chg.get("transactionId") or chg.get("id")
        amt = CBA._d(chg.get("amount"))
        status = str(chg.get("status") or "").strip().upper() or None
        cash = None
        if amt is not None and rule != "?":
            cash = abs(amt) if rule == "+" else -abs(amt) if rule == "-" \
                else amt
        counted = True
        if status and any(w in status for w in VOID_STATUS):
            counted = False
        elif status and any(w in status for w in PENDING_STATUS):
            counted = False
        ev.update(kind=CASH, category=cat, venue_id=_s(rid),
                  key_derived=rid in (None, ""), cash_usd=_s(cash),
                  status=status, counted=counted,
                  sign_verified=rule in ("+", "-"))
        if rid not in (None, ""):
            ev["key"] = "cash:%s" % rid
        elif ev["time"] and amt is not None:
            ev["key"] = "cash~%s|%s|%s" % (kind, ev["time"], amt)
        else:
            ev["key"] = "cash~%s" % sha[:24]
        return ev
    ev["key"] = "unknown~%s" % sha[:24]
    return ev


# ------------------------------------------------------------------- journal

class JournalCorrupt(Exception):
    """A line that is not the torn tail of an interrupted append."""


def _scan_chain(path: str):
    """Yield (entry, end_offset) for every verified entry of a hash-chained
    file, one line at a time, so memory is bounded by one line and not by
    the file. `end_offset` is the byte offset just past the entry's line.
    A final line that does not verify is the torn tail of an interrupted
    append: it ends the scan silently. Any other damage raises."""
    if not os.path.exists(path):
        return
    prev, i, end = GENESIS, 0, 0
    with open(path, "rb") as fh:
        raw = fh.readline()
        while raw:
            nxt = fh.readline()
            i += 1
            #: the last line is the one nothing follows; a file ending in a
            #: newline has no further (empty) line to count
            last = not nxt
            try:
                e = json.loads(raw.decode("utf-8").rstrip("\n"))
                body = {k: v for k, v in e.items() if k != "hash"}
                ok = (isinstance(e, dict) and e.get("prev") == prev
                      and e.get("hash")
                      == _sha(prev + SNAP.canonical_json(body)))
            except (ValueError, AttributeError, TypeError):
                ok, e = False, None
            if not ok:
                if last:
                    return
                raise JournalCorrupt(
                    "%s line %d" % (os.path.basename(path), i))
            end += len(raw)
            prev = e["hash"]
            yield e, end
            raw = nxt


def _has_tail(path: str, end: int) -> bool:
    """True when bytes follow the last verified entry: a torn append."""
    try:
        return os.path.getsize(path) > end
    except OSError:
        return False


def _trim_to(path: str, end: int) -> None:
    """Drop everything after byte `end` (a torn tail), and make sure the
    kept part ends in a newline, so the next append continues a valid
    chain. A file that needs neither is not opened for writing. A repair
    copies the kept bytes to a temporary file in fixed-size pieces and
    replaces the original in one step, so a crash leaves either the old
    file or the repaired one."""
    if not os.path.exists(path):
        return
    size = os.path.getsize(path)
    need_nl = False
    if end > 0:
        with open(path, "rb") as fh:
            fh.seek(end - 1)
            need_nl = fh.read(1) != b"\n"
    if size == end and not need_nl:
        return
    tmp = path + ".tmp"
    with open(path, "rb") as src, open(tmp, "wb") as dst:
        left = end
        while left > 0:
            buf = src.read(min(left, 1 << 20))
            if not buf:
                break
            dst.write(buf)
            left -= len(buf)
        if need_nl:
            dst.write(b"\n")
        dst.flush()
        os.fsync(dst.fileno())
    os.replace(tmp, path)


class _EventLog:
    """The events file as the journal needs it in memory: how many entries
    it holds and the last one. The entries themselves stay on disk; the
    journal keeps only the latest version of each key (`by_key`). Iterating
    re-reads and re-verifies the file one line at a time."""

    def __init__(self, path: str) -> None:
        self._path = path
        self._n = 0
        self._last: Optional[Dict[str, Any]] = None

    def __len__(self) -> int:
        return self._n

    def __bool__(self) -> bool:
        return self._n > 0

    def __iter__(self):
        #: only the entries this log counted: a file held as empty because
        #: it is damaged yields nothing
        left = self._n
        if left <= 0:
            return
        for e, _end in _scan_chain(self._path):
            yield e
            left -= 1
            if left <= 0:
                return

    def __getitem__(self, i: int) -> Dict[str, Any]:
        if i in (-1, self._n - 1) and self._last is not None:
            return self._last
        if isinstance(i, int):
            want = i + self._n if i < 0 else i
            for k, e in enumerate(self):
                if k == want:
                    return e
        raise IndexError(i)

    def append(self, e: Dict[str, Any]) -> None:
        self._n += 1
        self._last = e


def _append(path: str, prev: str, body: Mapping[str, Any]) -> Dict[str, Any]:
    e = dict(body, prev=prev)
    e["hash"] = _sha(prev + SNAP.canonical_json(e))
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(SNAP.canonical_json(e) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    return e


class Journal:
    """The durable journal, the corrections log and the cursor. Opening it
    replays and verifies both chains; nothing is trusted from memory."""

    def __init__(self, directory: str) -> None:
        self.dir = directory
        os.makedirs(directory, exist_ok=True)
        self.corrupt: Optional[str] = None
        #: count and last entry only; see `_EventLog`
        self.events = _EventLog(self._p(EVENTS_FILE))
        self.corrections: List[Dict[str, Any]] = []
        self.torn_tail = False
        #: key -> the latest event for it (a REVISION replaces the view,
        #: never the record)
        self.by_key: Dict[str, Dict[str, Any]] = {}
        try:
            end_e = 0
            try:
                for e, end_e in _scan_chain(self._p(EVENTS_FILE)):
                    self.events.append(e)
                    self.by_key[e["key"]] = e
            except JournalCorrupt:
                #: a damaged events file is held as empty, never as the
                #: part that happened to verify
                self.events = _EventLog(self._p(EVENTS_FILE))
                self.by_key = {}
                raise
            torn_e = _has_tail(self._p(EVENTS_FILE), end_e)
            end_c = 0
            held: List[Dict[str, Any]] = []
            for e, end_c in _scan_chain(self._p(CORRECTIONS_FILE)):
                held.append(e)
            self.corrections = held
            torn_c = _has_tail(self._p(CORRECTIONS_FILE), end_c)
            self.torn_tail = torn_e or torn_c
            _trim_to(self._p(EVENTS_FILE), end_e)
            _trim_to(self._p(CORRECTIONS_FILE), end_c)
        except JournalCorrupt as exc:
            self.corrupt = str(exc)
        self.cursor = self._read_cursor()
        self.cursor["boots"] = int(self.cursor.get("boots") or 0) + 1
        if self.corrupt is None:
            self._write_cursor()

    def _p(self, name: str) -> str:
        return os.path.join(self.dir, name)

    def _read_cursor(self) -> Dict[str, Any]:
        try:
            with open(self._p(CURSOR_FILE), "r", encoding="utf-8") as fh:
                cur = json.load(fh)
            return cur if isinstance(cur, dict) else {}
        except (OSError, ValueError):
            #: a lost cursor loses no row: the next pass is a complete one
            return {}

    def _write_cursor(self) -> None:
        tmp = self._p(CURSOR_FILE) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.cursor, fh, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self._p(CURSOR_FILE))

    # ---- events
    @property
    def head(self) -> str:
        return self.events[-1]["hash"] if self.events else GENESIS

    @property
    def corrections_head(self) -> str:
        return self.corrections[-1]["hash"] if self.corrections else GENESIS

    def ingest(self, rows: Iterable[Any], *, source: str = "activities",
               now: Optional[dt.datetime] = None) -> Dict[str, int]:
        """Append every row not already held. IDEMPOTENT: the same rows, in
        any order, any number of times, leave the journal as one serving
        would. A held key with different content appends a REVISION."""
        if self.corrupt is not None:
            raise JournalCorrupt(self.corrupt)
        stamp = _iso(now or dt.datetime.now(dt.timezone.utc))
        out = {"appended": 0, "duplicates": 0, "revisions": 0}
        for row in rows:
            ev = classify(row, source)
            held = self.by_key.get(ev["key"])
            if held is not None:
                if held["row_sha256"] == ev["row_sha256"]:
                    out["duplicates"] += 1
                    continue
                ev["revises_seq"] = held["seq"]
                out["revisions"] += 1
            else:
                out["appended"] += 1
            ev.update(seq=len(self.events), ingested_utc=stamp)
            e = _append(self._p(EVENTS_FILE), self.head, ev)
            self.events.append(e)
            self.by_key[e["key"]] = e
        return out

    def current(self) -> List[Dict[str, Any]]:
        """The latest version of every key, in journal order."""
        return sorted(self.by_key.values(), key=lambda e: e["seq"])

    def note_pass(self, *, complete: bool, started_at: dt.datetime,
                  ended: str, pages: int) -> None:
        """Record a finished pass. Only a pass the venue ended itself moves
        `full_pass_utc`; an interrupted pass records nothing, so a restart
        mid-pass can never claim a completeness it did not reach."""
        c = self.cursor
        #: a complete pass that started BEFORE a short pass already recorded
        #: (the two interleave, see Ingest.step) must not move the recorded
        #: pass start backwards: the journal is read at least as far as the
        #: later start, and the cash paired with a pass is aged from it
        prev = VCA.parse_time(c.get("last_pass_utc"))
        if prev is None or prev.tzinfo is None or started_at >= prev:
            c["last_pass_utc"] = _iso(started_at)
            c["last_pass_ended"] = ended
            c["last_pass_pages"] = int(pages)
        c["passes"] = int(c.get("passes") or 0) + 1
        if complete:
            c["full_pass_utc"] = _iso(started_at)
            c["full_passes"] = int(c.get("full_passes") or 0) + 1
        times = [e["time"] for e in self.by_key.values() if e.get("time")]
        c["newest_row_time"] = max(times) if times else None
        c["events"] = len(self.events)
        c["head"] = self.head
        self._write_cursor()

    # ---- corrections
    def append_correction(self, entry: Mapping[str, Any]) -> Dict[str, Any]:
        """Append one audited correction. Refuses anything unaudited,
        malformed or already present. Nothing is ever edited or removed: a
        correction is undone by a VOID entry that names it."""
        if self.corrupt is not None:
            raise JournalCorrupt(self.corrupt)
        e = dict(entry)
        for k in CORRECTION_FIELDS:
            if not str(e.get(k) or "").strip() and k != "evidence":
                raise ValueError("CORRECTION_FIELD_MISSING:%s" % k)
        ev = e.get("evidence")
        if not isinstance(ev, (list, tuple)) or not ev \
                or not all(str(x).strip() for x in ev):
            raise ValueError("CORRECTION_WITHOUT_EVIDENCE")
        if e["kind"] not in CORRECTION_KINDS:
            raise ValueError("CORRECTION_KIND:%s" % e["kind"])
        if VCA.parse_time(e["when_utc"]) is None:
            raise ValueError("CORRECTION_WHEN_UNREADABLE")
        if any(c["id"] == e["id"] for c in self.corrections):
            raise ValueError("CORRECTION_ID_REPEATED:%s" % e["id"])
        if e["kind"] == RESULT:
            if not str(e.get("market") or "").strip() \
                    or CBA._d(e.get("result_usd")) is None:
                raise ValueError("RESULT_NEEDS_MARKET_AND_RESULT_USD")
        elif e["kind"] == RESERVE_KIND:
            amt = CBA._d(e.get("amount_usd"))
            if amt is None or amt > 0:
                raise ValueError("RESERVE_MUST_BE_NEGATIVE_OR_ZERO")
        elif e["kind"] == VOID:
            if not any(c["id"] == e.get("voids") for c in self.corrections):
                raise ValueError("VOID_TARGET_UNKNOWN:%s" % e.get("voids"))
        elif e["kind"] == CLASSIFY:
            if not str(e.get("event_key") or e.get("market") or "").strip():
                raise ValueError("CLASSIFY_NEEDS_EVENT_KEY_OR_MARKET")
        e["evidence"] = [str(x) for x in ev]
        e["seq"] = len(self.corrections)
        out = _append(self._p(CORRECTIONS_FILE), self.corrections_head, e)
        self.corrections.append(out)
        return out


def approved_count(corrections: List[Mapping[str, Any]],
                   approved_hash: Any) -> int:
    """How many entries, from the start, the owner has approved: all up to
    and including the one whose hash is `approved_hash`. An unknown hash
    approves none."""
    h = str(approved_hash or "").strip()
    for i, c in enumerate(corrections):
        if h and c.get("hash") == h:
            return i + 1
    return 0


def mismatch_refresh_s(env: Optional[Mapping[str, str]] = None
                       ) -> Optional[float]:
    """The mismatch refresh interval, or None (OFF: unset, blank,
    unparseable, non-finite or non-positive)."""
    e = os.environ if env is None else env
    raw = str(e.get(MISMATCH_REFRESH_ENV) or "").strip()
    if not raw:
        return None
    try:
        v = float(raw)
    except ValueError:
        return None
    if v != v or v in (float("inf"), float("-inf")) or v <= 0:
        return None
    return max(MISMATCH_REFRESH_MIN_S, min(v, INCREMENTAL_REFRESH_S))


# -------------------------------------------------------------- paced ingest

class Ingest:
    """The paced reader. A complete pass (to the venue's own `eof`) on first
    run and every FULL_REFRESH_S; between them, short passes that stop after
    OVERLAP_PAGES pages holding no row new to the journal. Rows are appended page by page,
    so an interruption loses nothing already read."""

    def __init__(self) -> None:
        self._walk: Optional[Dict[str, Any]] = None
        #: a short pass running beside a complete REFRESH (see step)
        self._head: Optional[Dict[str, Any]] = None
        self.last_step = 0.0
        self.next_allowed = 0.0
        self.last_error: Optional[str] = None
        self.last_full_mono: Optional[float] = None
        self.last_pass_mono: Optional[float] = None
        #: monotonic START of the last finished pass; the incremental
        #: cadence is measured from it, so a long walk is not followed by a
        #: further full idle period (the cash paired with a pass is aged
        #: from the pass START, l5_venue_authoritative.compute)
        self.last_pass_start_mono: Optional[float] = None
        #: called once, immediately before a walk records `started_at`, so
        #: the caller can take a cash reading that pairs with this pass
        #: (read-only; failures are swallowed and the gate fails closed)
        self.on_pass_start: Any = None
        self.wall = lambda: dt.datetime.now(dt.timezone.utc)
        self.resume: Optional[Dict[str, Any]] = None
        #: the short-pass cadence while a position mismatch stands; None is
        #: INCREMENTAL_REFRESH_S (set by `step` from MISMATCH_REFRESH_ENV)
        self.incremental_s: Optional[float] = None

    def _incremental(self) -> float:
        v = self.incremental_s
        return INCREMENTAL_REFRESH_S if v is None else float(v)

    def resume_from(self, journal: Journal, now: float) -> Dict[str, Any]:
        """Once per process. Without this, `last_full_mono` is None at every
        boot, so the first pass is ALWAYS complete (cursor=None to the
        venue's eof) however recent the persisted complete pass is -- the
        restart delay. With RESUME_ENV on and a verified checkpoint, the
        persisted pass is credited at its true age: the first pass is a
        short overlap pass and the next complete one falls due on the
        ordinary FULL_REFRESH_S clock."""
        if self.resume is not None:
            return self.resume
        age, why = (None, "OFF")
        if resume_on():
            age, why = checkpoint_age_s(journal, self.wall())
        if age is not None:
            self.last_full_mono = float(now) - age
            self.last_pass_mono = None          # a short pass runs at once
        self.resume = {"resumed": age is not None, "reason": why,
                       "full_pass_age_s": None if age is None
                       else round(age, 1)}
        return self.resume

    def _begin(self, now: float, full: bool) -> Dict[str, Any]:
        if self.on_pass_start is not None:
            try:
                self.on_pass_start(now)
            except Exception:                                  # noqa: BLE001
                pass
        return {"started_mono": now, "cursor": None, "pages": 0,
                "full": bool(full), "quiet": 0, "new": 0,
                "started_at": self.wall()}

    def _since(self) -> Optional[float]:
        return (self.last_pass_start_mono
                if self.last_pass_start_mono is not None
                else self.last_pass_mono)

    def step(self, journal: Journal, transport: Any, now: float
             ) -> Dict[str, Any]:
        if transport is None:
            return {"idle": "NO_TRANSPORT"}
        if journal.corrupt is not None:
            return {"idle": "JOURNAL_CORRUPT"}
        if now < self.next_allowed \
                or now - self.last_step < VCA.STEP_INTERVAL_S:
            return {"idle": "PACED"}
        if self._walk is None:
            self._head = None
            self.resume_from(journal, now)
            need_full = (not journal.cursor.get("full_pass_utc")
                         or self.last_full_mono is None
                         or now - self.last_full_mono >= FULL_REFRESH_S)
            since = self._since()
            if not need_full and since is not None \
                    and now - since < self._incremental():
                return {"idle": "FRESH"}
            self._walk = self._begin(now, need_full)
            #: A complete REFRESH (this process already holds a complete
            #: pass) takes hundreds of pages -- many minutes. Until it ends
            #: no pass is recorded, so the cash paired with the last pass
            #: start ages past the reader's bound and every lane refuses
            #: CASH_STALE for the whole walk (2026-12-08 14:10Z). The short
            #: passes therefore keep running BESIDE it; the first shares
            #: this start and its cash reading.
            if need_full and self.last_full_mono is not None:
                self._head = dict(self._walk, full=False)
        elif self._walk["full"] and self._head is None \
                and self.last_full_mono is not None:
            since = self._since()
            if since is None or now - since >= self._incremental():
                self._head = self._begin(now, False)
        self.last_step = now
        head = self._head is not None
        w = self._head if head else self._walk
        for _ in range(VCA.PAGES_PER_STEP):
            got = CBA.walk_activities(transport, max_pages=w["pages"] + 1,
                                      cursor=w["cursor"], rows=[],
                                      pages_done=w["pages"])
            ended = str(got.get("ended") or "")
            if ended.startswith("error"):
                return self._fail(now, ended, head)
            try:
                res = journal.ingest(got.get("rows") or (), now=self.wall())
            except Exception as exc:                           # noqa: BLE001
                #: Unhandled, this left the walk in place with its cursor
                #: not advanced: the same page was read and failed on every
                #: step for ever, and nothing was logged. The walk is
                #: dropped and reported instead; no pass is recorded, so
                #: every reader keeps refusing.
                return self._fail(now, "ingest:%s" % type(exc).__name__,
                                  head)
            w["pages"] = int(got.get("pages") or w["pages"] + 1)
            fresh = res["appended"] + res["revisions"]
            w["new"] += fresh
            #: OVERLAP is about rows the journal does not HOLD. A REVISION
            #: (a held key the venue restated) is appended like any row but
            #: no longer resets the count: when it did, one new fill at the
            #: head sent a SHORT pass through every restated row below it
            #: to the venue's eof -- 323 pages, ~25 min with no pass
            #: recorded and the block CASH_STALE (2026-12-08 14:10Z and
            #: 14:36Z). Restated rows below the overlap are read by the
            #: complete refresh, exactly as they are when no fill arrives.
            #: A row with no venue id is keyed by its content, so restated
            #: it is a NEW key and still extends the pass.
            w["quiet"] = 0 if res["appended"] else w["quiet"] + 1
            if ended == "eof":
                #: the venue ended it: complete, whichever walk got there
                return self._finish(journal, transport, now, True, ended,
                                    head)
            nxt = got.get("next_cursor")
            if ended == "no_cursor" or not nxt or w["pages"] >= MAX_PAGES:
                return self._finish(journal, transport, now, False,
                                    ended or "no_cursor", head)
            if not w["full"] and w["quiet"] >= OVERLAP_PAGES:
                return self._finish(journal, transport, now, False,
                                    "overlap_reached", head)
            w["cursor"] = str(nxt)
        return {"walking": {"pages": w["pages"], "new": w["new"],
                            "full": w["full"]}}

    def _fail(self, now: float, why: str, head: bool) -> Dict[str, Any]:
        """A failed read. A failed short pass leaves the complete walk
        beside it where it was; a failed complete walk drops both."""
        self.last_error = why
        self._head = None
        if not head:
            self._walk = None
        self.next_allowed = now + VCA.ERROR_BACKOFF_S
        return {"walk_failed": why}

    def _finish(self, journal: Journal, transport: Any, now: float,
                eof: bool, ended: str, head: bool = False
                ) -> Dict[str, Any]:
        w = (self._head if head else self._walk) or {}
        self._head = None
        if eof or not head:
            self._walk = None
        earn = None
        if eof:
            earn = self._earnings(journal, transport)
        if w.get("full") and not eof:
            #: a pass meant to be complete that the venue did not end is
            #: not a pass; say so and try again after the back-off
            self.last_error = "full_pass_ended:%s" % ended
            self.next_allowed = now + VCA.ERROR_BACKOFF_S
            return {"walk_failed": self.last_error}
        journal.note_pass(complete=eof, started_at=w["started_at"],
                          ended=ended, pages=int(w.get("pages") or 0))
        self.last_error = None
        self.last_pass_mono = now
        if w.get("started_mono") is not None:
            #: never backwards: a complete walk ends after short passes
            #: that started later than it did
            self.last_pass_start_mono = max(
                float(w["started_mono"]),
                self.last_pass_start_mono
                if self.last_pass_start_mono is not None else -1e18)
        if eof:
            self.last_full_mono = now
        return {"pass": {"complete": eof, "ended": ended,
                         "pages": w.get("pages"), "new": w.get("new"),
                         "earnings": earn, "events": len(journal.events)}}

    @staticmethod
    def _earnings(journal: Journal, transport: Any) -> Dict[str, Any]:
        try:
            body = CBA._get(transport, EARNINGS_PATH)
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return {"read": False, "error": type(exc).__name__}
        rows = None
        if isinstance(body, list):
            rows = body
        elif isinstance(body, Mapping):
            for k in EARNINGS_KEYS:
                if isinstance(body.get(k), list):
                    rows = body[k]
                    break
        if rows is None:
            return {"read": False, "error": "ROWS_KEY_NOT_FOUND"}
        return dict(journal.ingest(rows, source="earnings"), read=True)


# ------------------------------------------------------- views of the journal

def rows_by_market(events: Iterable[Mapping[str, Any]]
                   ) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for e in events:
        if e.get("kind") in (TRADE, RESOLUTION) and e.get("market"):
            out.setdefault(str(e["market"]), []).append(dict(e["row"]))
    return out


def active_corrections(corrections: List[Mapping[str, Any]],
                       approved_hash: Any,
                       raise_pins: Iterable[str] = ()) -> Dict[str, Any]:
    """Which corrections count now.

    A correction that lowers the figure (a RESERVE, a downward RESULT, the
    VOID of an upward RESULT) counts as soon as it is in the log. One that
    raises it (an upward RESULT, the VOID of a RESERVE or of a downward
    RESULT) counts only when the owner's approved hash covers it. Whether a
    RESULT is upward depends on the booked figure, so that is decided where
    the booked figure is known; here VOIDs are resolved and the approval
    boundary is attached.

    `raise_pins`: the sha256 pins of owner-listed RAISE lists currently set
    (`L5_ACCOUNT_CORRECTION_RAISE_SHA256`). A RESULT appended by the raise
    path carries the pin it was appended under and counts as approved only
    while that same pin is still set; unsetting it withdraws the raise.
    The same holds for a RESULT appended by the settlement-evidence path
    (`settlement_list_sha256`, pin `L5_ACCOUNT_SETTLEMENT_EVIDENCE_SHA256`).
    """
    n_ok = approved_count(corrections, approved_hash)
    pins = {str(p).strip().lower() for p in raise_pins if str(p).strip()}
    by_id = {c["id"]: c for c in corrections}
    voided: Dict[str, Mapping[str, Any]] = {}
    pending_voids: List[str] = []
    for c in corrections:
        if c["kind"] != VOID:
            continue
        target = by_id.get(c.get("voids"))
        if target is None:
            continue
        #: voiding an upward RESULT is downward and is decided with it;
        #: voiding anything else needs approval
        if c["seq"] < n_ok or target["kind"] == RESULT:
            voided[target["id"]] = c
        else:
            pending_voids.append(c["id"])
    live = [dict(c, approved=(c["seq"] < n_ok or (
                     c["kind"] == RESULT and bool(pins)
                     and (str(c.get("raise_list_sha256") or "") in pins
                          or str(c.get("settlement_list_sha256") or "")
                          in pins)) or (
                     c["kind"] == CLASSIFY and bool(pins)
                     and str(c.get("transfer_classify_sha256") or "")
                     in pins)),
                 void=voided.get(c["id"]))
            for c in corrections if c["kind"] != VOID]
    return {"entries": live, "approved_n": n_ok,
            "pending_voids": pending_voids}


def _booked(state: Mapping[str, Any], market: str) -> Optional[D]:
    row = (state.get("retired_markets") or {}).get(market)
    if not isinstance(row, Mapping):
        return None
    return CBA._d(row.get("settlement_pnl"))


def _day_of(state: Mapping[str, Any], market: Optional[str],
            rows: Iterable[Mapping[str, Any]] = ()) -> Optional[str]:
    """The UTC day a market's result belongs to: when the ledger retired it,
    else its slug time, else its newest venue row."""
    if market:
        row = (state.get("retired_markets") or {}).get(market)
        t = VCA.parse_time(row.get("t")) if isinstance(row, Mapping) else None
        t = t or VCA.slug_time(market)
        if t is None:
            ts = [x for x in (_row_time(r) for r in rows) if x is not None]
            t = max(ts) if ts else None
        if t is not None:
            return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%d")
    return None


def _held(pos: Mapping[str, Any]) -> Dict[str, Any]:
    """Per-side held quantity, cost and fees of a market (report only; no
    ids)."""
    return {k: _s(pos.get(k)) for k in ("up_qty", "dn_qty", "cost", "fees")}


def market_ledger(state: Mapping[str, Any],
                  by_market: Mapping[str, List[Any]], *,
                  feed_complete: bool, now: dt.datetime,
                  corrections: Mapping[str, Any],
                  open_markets: Iterable[str] = ()) -> Dict[str, Any]:
    """Every in-scope market's venue result beside its booking, through the
    venue-basis report's own `build` (one arithmetic, not two), turned into
    reserve items, pending upward differences and applied corrections.

    Scope is the report's: markets retired since the ledger's last
    re-anchor and unbooked markets newer than it. The anchor is read, never
    moved.
    """
    built = VBR.build(state, by_market, feed_complete=feed_complete,
                      started_at=now)
    results = {c["market"]: c for c in corrections["entries"]
               if c["kind"] == RESULT and c.get("void") is None}
    reserves_c = [c for c in corrections["entries"]
                  if c["kind"] == RESERVE_KIND and c.get("void") is None]
    items: List[Dict[str, Any]] = []
    pending: List[Dict[str, Any]] = []
    applied: List[Dict[str, Any]] = []
    unverified: List[Dict[str, Any]] = []
    unquantified: List[Dict[str, Any]] = []
    auto: Dict[str, Dict[str, Any]] = {}
    still_open = set(open_markets)
    for e in built["entries"]:
        m = str(e["market"])
        if m in still_open and e.get("ledger") is None:
            #: the venue still holds the position: it is unsettled
            #: exposure (reported with the positions), not a result
            continue
        cmp_, res = e["comparison"], e["result"]
        cls = cmp_["class"]
        booked = cmp_.get("booked_pnl")
        day = _day_of(state, m, by_market.get(m) or ())
        if cmp_.get("difference") is not None:
            if cmp_["downward_adjustment"] < 0:
                auto[m] = {"market": m, "usd": cmp_["downward_adjustment"],
                           "reason": cls, "utc_day": day,
                           "booked_usd": booked,
                           "venue_usd": cmp_.get("venue_pnl")}
            if cmp_.get("upward_pending") and cmp_["upward_pending"] > 0:
                pending.append({"market": m, "usd": cmp_["upward_pending"],
                                "reason": cls, "path": e.get("path")})
            continue
        if cls == VB.VENUE_INCOMPLETE:
            reasons = set(res.get("incomplete_reasons") or ())
            if e.get("venue_unreadable_reason"):
                reasons.add(str(e["venue_unreadable_reason"]))
            if reasons == {"SETTLEMENT_VALUE_UNKNOWN"} and not res.get("sells"):
                #: fills readable, outcome unknown: the worst the market can
                #: have paid is its matched quantity
                worst = min(res["up_qty"], res["dn_qty"]) \
                    - res["cost"] - res["fees"]
                gap = min(D(0), worst - (booked or D(0)))
                if gap < 0:
                    auto[m] = {"market": m, "usd": gap, "utc_day": day,
                               "reason": "SETTLEMENT_UNKNOWN_WORST_CASE",
                               "held": _held(res),
                               "evidence_sha256":
                                   settlement_evidence(e)["sha256"]}
                continue
            if booked is not None:
                unverified.append({"market": m, "booked_usd": booked,
                                   "reason": sorted(reasons)[:3]})
            else:
                unquantified.append({"market": m,
                                     "reason": sorted(reasons)[:3]})
            continue
        if cls == VB.LEDGER_UNREADABLE:
            unquantified.append({"market": m, "reason": [cls]})
        else:                               # VENUE_HAS_NO_FILLS
            unverified.append({"market": m, "booked_usd": booked,
                               "reason": [cls]})
    #: A MARKET THE LEDGER NEVER SAW, TOO RECENT FOR THE REPORT, AND NO
    #: LONGER HELD AT THE VENUE. The report waits an hour before it states
    #: an unbooked market; a loss must not be invisible for that hour, so
    #: until then it is reserved at its worst case: a matched pair at its
    #: own arithmetic, anything unmatched at its matched quantity only.
    listed = {str(e["market"]) for e in built["entries"]}
    sc = VBR.scope(state)
    for m in sorted(by_market):
        if m in listed or m in sc["known"] or m in still_open:
            continue
        rows = list(by_market[m])
        if not any(_kind(r) in CBA.FILL_KINDS for r in rows):
            continue
        st = VCA.slug_time(m)
        ts = [t for t in (_row_time(r) for r in rows) if t is not None]
        ref = st if st is not None else (max(ts) if ts else None)
        if ref is not None and sc["since"] is not None and ref < sc["since"]:
            continue                    # before the anchor: out of scope
        fills, bad = VBR.normalise(rows, m)
        pos = VB.position_from_fills(fills)
        if not bad and pos["readable"] and pos["sells"]:
            #: a closing sale: only the validated lot walk lets it through;
            #: its net quantities and net cost are then the same worst case
            bad = sale_ledger(rows, m)["reason"]
        if bad or not pos["readable"]:
            unquantified.append({"market": m,
                                 "reason": [str(bad or "FILLS_UNREADABLE")]})
            continue
        worst = min(pos["up_qty"], pos["dn_qty"]) - pos["cost"] - pos["fees"]
        reason = "RECENT_UNBOOKED_WORST_CASE"
        if pos["up_qty"] != pos["dn_qty"]:
            #: the venue's own resolution row, when it names the outcome
            #: unambiguously; otherwise the worst case stands
            vv = VBR.venue_yes_value(rows, fills, feed_complete=feed_complete)
            if vv["value"] is not None:
                v = vv["value"]
                worst = (pos["up_qty"] * v + pos["dn_qty"] * (D(1) - v)
                         - pos["cost"] - pos["fees"])
                reason = "RECENT_UNBOOKED_VENUE_RESOLVED"
        if worst < 0:
            auto[m] = {"market": m, "usd": worst,
                       "utc_day": _day_of(state, m, rows),
                       "reason": reason, "held": _held(pos)}
    #: a RESULT correction states the market's verified result. It replaces
    #: the automatic view of that market: delta = result - booked NOW, so a
    #: booking the ledger later fixes itself is not counted a second time.
    #: It needs the owner's approval whenever it would leave the account
    #: better off than the automatic view (the booking plus any reserve on
    #: that market) -- releasing a reserve is an upward move too.
    corr_total = D(0)
    corr_pending: List[Dict[str, Any]] = []
    for m, c in sorted(results.items()):
        booked = _booked(state, m) or D(0)
        delta = CBA._d(c["result_usd"]) - booked
        held = auto[m]["usd"] if m in auto else D(0)
        raises = delta - held
        if raises > 0 and not c["approved"]:
            corr_pending.append({"id": c["id"], "market": m, "usd": raises})
            continue
        auto.pop(m, None)
        pending = [p for p in pending if p["market"] != m]
        unquantified = [u for u in unquantified if u["market"] != m]
        unverified = [u for u in unverified if u["market"] != m]
        corr_total += delta
        applied.append({"id": c["id"], "market": m, "usd": delta,
                        "utc_day": _day_of(state, m, by_market.get(m) or ())})
    #: an audited RESERVE on a market the journal also reserves counts
    #: ONCE, at the worse of the two
    for c in reserves_c:
        amt = CBA._d(c["amount_usd"])
        m = str(c.get("market") or "").strip()
        day = c.get("utc_day") or str(c["when_utc"])[:10]
        if m and m in results and not any(p["market"] == m
                                          for p in corr_pending):
            continue                 # settled by a booked RESULT
        if m and m in auto:
            if amt < auto[m]["usd"]:
                auto[m] = {"market": m, "usd": amt, "utc_day": day,
                           "reason": "AUDITED_RESERVE:%s" % c["id"]}
            continue
        if m:
            unquantified = [u for u in unquantified if u["market"] != m]
        items.append({"market": m or None, "usd": amt, "utc_day": day,
                      "reason": "AUDITED_RESERVE:%s" % c["id"]})
    items.extend(auto[m] for m in sorted(auto))
    return {"items": items, "pending": pending, "applied": applied,
            "corrections_usd": corr_total, "corrections_pending": corr_pending,
            "unverified": unverified, "unquantified": unquantified,
            "summary": built["summary"], "entries": built["entries"]}


#: rows of the correction diff per log line
DIFF_ROWS_PER_LINE = 20

#: DEFAULT OFF. REPORT ONLY. When "1", each reserve log row also carries
#: what an owner needs to write the existing pinned entries: the booked and
#: venue figures of a booked/venue difference, and the holdings evidence
#: sha256 of a worst-case reserve (the same hash the settlement-evidence
#: path checks; fill ids hashed, never shown). Read by no gate.
RESERVE_LOG_EVIDENCE_ENV = "L5_ACCOUNT_RESERVE_LOG_EVIDENCE"

#: markets listed per reserve/unverified log line, and lines per emission
RESERVE_LOG_ROWS_PER_LINE = 25
RESERVE_LOG_MAX_LINES = 8


def reserve_log_lines(ml: Mapping[str, Any],
                      env: Optional[Mapping[str, str]] = None
                      ) -> List[Dict[str, Any]]:
    """Every reserve item and every 'unverified' booking, one compact row
    per market (market slug, category, amount, reason), split into capped
    log lines. No order id, trade id or wallet: only the fields below."""
    e_ = os.environ if env is None else env
    detail = str(e_.get(RESERVE_LOG_EVIDENCE_ENV) or "").strip() == "1"
    rows: List[Dict[str, Any]] = []
    for i in sorted(ml.get("items") or (), key=lambda i: (i["usd"],
                                                         str(i.get("market")))):
        row = {"kind": "RESERVE", "market": i.get("market"),
               "category": series_of(i.get("market")),
               "usd": _s(i["usd"]), "reason": str(i["reason"])[:60]}
        if isinstance(i.get("held"), Mapping):
            #: a worst-case reserve: what is held, so the exact value can be
            #: computed once the outcome is known (slug, quantities, money)
            row.update({k: i["held"].get(k)
                        for k in ("up_qty", "dn_qty", "cost", "fees")})
        if detail:
            for k in ("booked_usd", "venue_usd", "evidence_sha256"):
                if i.get(k) is not None:
                    row[k] = _s(i[k]) if k != "evidence_sha256" else i[k]
        rows.append(row)
    for u in sorted(ml.get("unverified") or (), key=lambda u: str(u["market"])):
        rows.append({"kind": "UNVERIFIED", "market": u["market"],
                     "category": series_of(u["market"]),
                     "usd": _s(u.get("booked_usd")),
                     "reason": ",".join(str(r) for r in u["reason"])[:60]})
    cap = RESERVE_LOG_ROWS_PER_LINE * RESERVE_LOG_MAX_LINES
    shown, omitted = rows[:cap], max(0, len(rows) - cap)
    out = []
    for k in range(0, len(shown), RESERVE_LOG_ROWS_PER_LINE):
        out.append({"from": k, "total_rows": len(rows), "omitted": omitted,
                    "rows": shown[k:k + RESERVE_LOG_ROWS_PER_LINE]})
    return out or [{"from": 0, "total_rows": 0, "omitted": 0, "rows": []}]


def correction_diff(state: Mapping[str, Any], journal: "Journal", *,
                    now: dt.datetime, venue_positions: Any = None,
                    lane_attested: Optional[Mapping[str, Any]] = None
                    ) -> Dict[str, Any]:
    """THE EXACT DIFF A BOOKING WOULD MAKE, market by market. READ-ONLY: it
    computes and returns; it calls no store method and writes nothing.

    One row per market (a market can appear once, whatever lists name it),
    each with the ledger's booking, the venue-row result, the signed
    difference and the EXISTING correction path the venue-basis report
    names for that class (`l5_venue_basis.correction_path`). Downward and
    upward rows are both listed. A downward row is already reserved; an
    upward row is credited to nothing until it is booked through that path
    with the owner's approval. `lane_attested` (market -> a lane's own
    settled loss) is set BESIDE the venue figure for the same market and
    never added to it: the more negative of the two is the one to book.

    `sha256` is over the canonical rows, so an approval can name this
    exact list and no other.
    """
    events = journal.current()
    feed_complete = bool(journal.corrupt is None
                         and journal.cursor.get("full_pass_utc"))
    by_market = rows_by_market(events)
    built = VBR.build(state, by_market, feed_complete=feed_complete,
                      started_at=now)
    still_open = set(_open_markets(venue_positions))
    attested = {str(k): CBA._d(v) for k, v in (lane_attested or {}).items()}
    rows: Dict[str, Dict[str, Any]] = {}
    for e in built["entries"]:
        m = str(e["market"])
        cmp_ = e["comparison"]
        if cmp_.get("difference") is None or m in rows:
            continue
        if m in still_open and e.get("ledger") is None:
            continue
        diff = cmp_["difference"]
        if diff == 0:
            continue
        booked = cmp_.get("booked_pnl")
        venue = diff + (booked or D(0))
        lane = attested.get(m)
        rows[m] = {
            "market": m, "class": cmp_["class"],
            "booked_usd": _s(booked), "venue_usd": str(venue),
            "difference_usd": str(diff),
            "direction": "DOWNWARD" if diff < 0 else "UPWARD",
            "now": ("RESERVED_AGAINST_THE_CEILING" if diff < 0
                    else "PENDING_NOT_CREDITED"),
            "existing_path": e.get("path"),
            "lane_attested_usd": _s(lane),
            "to_book_usd": str(venue if lane is None else min(venue, lane))}
    #: a lane's attested loss on a market the venue rows do not differ on
    for m, lane in sorted(attested.items()):
        if m in rows or lane is None or lane >= 0:
            continue
        booked = _booked(state, m)
        if booked is not None and booked <= lane:
            continue                     # the ledger already holds it
        rows[m] = {
            "market": m, "class": "LANE_ATTESTED_ONLY",
            "booked_usd": _s(booked), "venue_usd": None,
            "difference_usd": str(lane - (booked or D(0))),
            "direction": "DOWNWARD", "now": "RESERVED_AGAINST_THE_CEILING",
            "existing_path": None, "lane_attested_usd": str(lane),
            "to_book_usd": str(lane)}
    out = [rows[m] for m in sorted(rows)]
    down = sum((D(r["difference_usd"]) for r in out
                if r["direction"] == "DOWNWARD"), D(0))
    up = sum((D(r["difference_usd"]) for r in out
              if r["direction"] == "UPWARD"), D(0))
    return {
        "as_of_utc": _iso(now), "feed_complete": feed_complete,
        "verified": feed_complete,
        "rows": out, "markets": len(out),
        "downward_usd": str(down), "upward_usd": str(up),
        "net_usd": str(down + up),
        "sha256": _sha(SNAP.canonical_json(out)),
        "labels": ("DRY RUN. Nothing is booked by this list. Booking any "
                   "row needs the owner's approval of this sha256 and goes "
                   "through the row's existing_path; an upward row adds no "
                   "headroom until then. With feed_complete false the list "
                   "is NOT verified and must not be approved.")}


def _cents(x: D) -> str:
    return str(D(x).quantize(D("0.01")))


#: rows per side in the reward attribution log line
REWARD_DETAIL_MAX_ROWS = 60


def reward_attribution_detail(events: Iterable[Mapping[str, Any]],
                              flows: Mapping[str, Any]) -> Dict[str, Any]:
    """REPORT ONLY. Why REWARD_TRANSFER_ATTRIBUTION_OPEN is open: every
    positive TRANSFER cash row (date, amount) that no PAID earnings row of
    the same amount explains, and every earnings row (date, program,
    status, amount). No ids, keys or wallets. Read by no gate."""
    earnings: List[Dict[str, Any]] = []
    paid: List[D] = []
    for e in events:
        if e.get("kind") != EARNING:
            continue
        row = e.get("row") if isinstance(e.get("row"), Mapping) else {}
        amt = CBA._d(e.get("amount_usd"))
        date = str(e.get("time") or row.get("date") or "")[:10] or None
        earnings.append({
            "date": date,
            "program": _s(row.get("programType") or row.get("program")),
            "status": e.get("status"), "usd": _s(amt)})
        if e.get("status") in CREDITED_REWARD_STATUSES and amt is not None:
            paid.append(amt)
    transfers = sorted((r for r in flows.get("rows") or ()
                        if r.get("category") == TRANSFER
                        and r.get("usd") is not None and r["usd"] > 0),
                       key=lambda r: (str(r.get("time") or ""), r["usd"]))
    unmatched: List[Dict[str, Any]] = []
    for r in transfers:
        hit = next((k for k, a in enumerate(paid) if a == r["usd"]), None)
        if hit is not None:
            paid.pop(hit)
            continue
        unmatched.append({"date": str(r.get("time") or "")[:10] or None,
                          "usd": str(r["usd"])})
    earnings.sort(key=lambda x: (str(x["date"]), str(x["program"]),
                                 str(x["usd"])))
    cap = REWARD_DETAIL_MAX_ROWS
    return {"transfers_in_usd": str(sum((r["usd"] for r in transfers),
                                        D(0))),
            "rewards_paid_usd": str(flows.get("rewards_paid_usd")),
            "transfers_positive_rows": len(transfers),
            "transfers_unmatched": unmatched[:cap],
            "transfers_unmatched_rows": len(unmatched),
            "earnings": earnings[:cap], "earnings_rows": len(earnings)}


def cash_flows(events: Iterable[Mapping[str, Any]],
               classify_fixes: Optional[Mapping[str, Mapping[str, Any]]] = None
               ) -> Dict[str, Any]:
    """External cash flows and incentives from the journal. Each cash row
    counts once: the journal holds one current event per venue id."""
    fixes = classify_fixes or {}
    by: Dict[str, Dict[str, Any]] = {}
    rows: List[Dict[str, Any]] = []
    unreadable: List[str] = []
    not_counted = 0
    paid = accrued = D(0)
    paid_n = accrued_n = 0
    for e in events:
        if e.get("kind") == EARNING:
            amt = CBA._d(e.get("amount_usd")) or D(0)
            if e.get("status") in CREDITED_REWARD_STATUSES:
                paid, paid_n = paid + amt, paid_n + 1
            else:
                accrued, accrued_n = accrued + amt, accrued_n + 1
            continue
        if e.get("kind") not in (CASH, UNKNOWN):
            continue
        fix = fixes.get(e["key"]) or {}
        cat = str(fix.get("category") or e.get("category"))
        cash = CBA._d(fix["cash_usd"]) if "cash_usd" in fix \
            else CBA._d(e.get("cash_usd"))
        if not e.get("counted", True):
            not_counted += 1
            continue
        if cat not in EXTERNAL or cash is None:
            unreadable.append(e["key"])
            continue
        b = by.setdefault(cat, {"n": 0, "usd": D(0)})
        b["n"] += 1
        b["usd"] += cash
        rows.append({"key": e["key"], "category": cat, "usd": cash,
                     "time": e.get("time"),
                     "sign_verified": bool(e.get("sign_verified", True)
                                           or "cash_usd" in fix)})
    return {"by_category": by, "rows": rows, "unreadable_keys": unreadable,
            "not_counted_rows": not_counted,
            "rewards_paid_usd": paid, "rewards_paid_rows": paid_n,
            "rewards_not_credited_usd": accrued,
            "rewards_not_credited_rows": accrued_n}


#: |venue realizedPnl on a sale row - this journal's average-cost
#: arithmetic for that sale|: the venue states it in cents
SALE_REALIZED_TOLERANCE_USD = D("0.01")


def sale_ledger(rows: List[Mapping[str, Any]], market: str
                ) -> Dict[str, Any]:
    """A market whose venue trades include a CLOSING SALE, as lots.

    Reads ONLY through the venue-basis normaliser's validated per-row
    reading (`VBR.normalise`: exact sale intent, outcomeSide and side present
    and agreeing, venue `cost` = q x own price -/+ fee). On top of that the
    trades are walked in time order per outcome at average cost (buy fees in
    the basis, as the venue's own costBasis carries them):

    - a sale reduces that outcome's lot; selling more than is held AT THAT
      MOMENT is refused (not just at the end);
    - its net proceeds are q x own price - fee; its realized P&L is
      proceeds - q x average cost;
    - where the row carries the venue's realizedPnl it must agree within
      SALE_REALIZED_TOLERANCE_USD; a sale without it must realize nothing;
    - a sale made while the OTHER outcome is held is refused: the venue nets
      the two outcomes and its figure is then not this arithmetic;
    - a buy and a sale of the same outcome at the same time, or any trade
      without a time, is refused (the order is not certain).

    Returns {"ok": False, "reason": ...} on anything else. Cash only: the
    remaining quantities are what a settlement can pay. Nothing is booked.
    """
    trades = [r for r in rows if _kind(r) in CBA.FILL_KINDS]
    fills, bad = VBR.normalise(rows, market)
    if bad:
        return {"ok": False, "reason": str(bad)}
    if len(fills) != len(trades):
        return {"ok": False, "reason": "SALE_ROWS_NOT_ONE_TO_ONE"}
    pos = VB.position_from_fills(fills)
    if not pos["readable"]:
        return {"ok": False,
                "reason": str((pos["problems"] or ["FILLS_UNREADABLE"])[0])}
    walk = []
    for r, f in zip(trades, fills):
        t = _row_time(r)
        if t is None:
            return {"ok": False, "reason": "SALE_MARKET_UNDATED_TRADE"}
        body = CBA._payload(r)
        rp = CBA._d(body.get("realizedPnl")) \
            if isinstance(body, Mapping) else None
        walk.append((t, f, rp))
    seen: Dict[Tuple[Any, str], set] = {}
    for t, f, _rp in walk:
        seen.setdefault((t, f["side"]), set()).add(f["action"])
    if any(len(v) > 1 for v in seen.values()):
        return {"ok": False, "reason": "SAME_TIME_BUY_AND_SALE"}
    walk.sort(key=lambda w: w[0])
    qty = {"UP": D(0), "DOWN": D(0)}
    basis = {"UP": D(0), "DOWN": D(0)}
    proceeds = realized = D(0)
    sales = 0
    for t, f, rp in walk:
        s = f["side"]
        q, px, fee = D(str(f["qty"])), D(str(f["price"])), D(str(f["fee"]))
        if f["action"] == "BUY":
            qty[s] += q
            basis[s] += q * px + fee
            continue
        sales += 1
        if q > qty[s]:
            return {"ok": False, "reason": "SOLD_MORE_THAN_BOUGHT:%s" % s}
        other = "DOWN" if s == "UP" else "UP"
        if qty[other] != 0:
            return {"ok": False, "reason": "SALE_WHILE_OTHER_SIDE_HELD"}
        out = basis[s] * q / qty[s]
        net = q * px - fee
        mine = net - out
        if rp is None:
            if abs(mine) > SALE_REALIZED_TOLERANCE_USD:
                return {"ok": False, "reason": "SALE_WITHOUT_VENUE_REALIZED"}
        elif abs(rp - mine) > SALE_REALIZED_TOLERANCE_USD:
            return {"ok": False, "reason": "SALE_REALIZED_DISAGREES"}
        qty[s] -= q
        basis[s] -= out
        proceeds += net
        realized += mine
    if qty["UP"] != pos["up_qty"] or qty["DOWN"] != pos["dn_qty"]:
        return {"ok": False, "reason": "SALE_WALK_DISAGREES"}
    return {"ok": True, "reason": None, "pos": pos, "sales": sales,
            "proceeds_usd": proceeds, "realized_on_sales_usd": realized,
            "remaining": dict(qty),
            "remaining_basis_usd": basis["UP"] + basis["DOWN"],
            "cash_usd": -(pos["cost"] + pos["fees"])}


#: the provenance of a position closed on this evidence; the account
#: ledger's `FOREIGN_CLOSE_BASIS` is the same word
CLOSING_SALE_BASIS = "CLOSED_BY_FOREIGN_TRADES_PER_JOURNAL"


def closing_sale_evidence(journal: Any, market: str, *,
                          wall: dt.datetime) -> Dict[str, Any]:
    """Whether the journal's own venue trade records POSITIVELY show that
    everything bought in `market` was sold again. READ-ONLY; books nothing.

    The net is the one `reconcile_positions` compares with the book
    (`VBR.normalise` -> `VB.position_from_fills`), and the sales are let
    through only by `sale_ledger`'s validated lot walk. ok is True only
    when: the journal is intact, has a complete pass and is inside the ages
    the snapshot itself requires; the market has no resolution row (a
    settled market is settlement's business); there is at least one sale;
    and nothing remains on either side. A market with no trade rows, or
    with buys and no sales, is NOT evidence of anything.
    """
    def no(reason: str) -> Dict[str, Any]:
        return {"ok": False, "reason": reason, "market": str(market)}

    if journal is None:
        return no("JOURNAL_ABSENT")
    if journal.corrupt is not None:
        return no("JOURNAL_CORRUPT")
    if not journal.cursor.get("full_pass_utc"):
        return no("JOURNAL_NO_COMPLETE_PASS")
    for key, cap, tag in (("last_pass_utc", JOURNAL_MAX_AGE_S,
                           "JOURNAL_STALE"),
                          ("full_pass_utc", FULL_MAX_AGE_S,
                           "JOURNAL_FULL_PASS_STALE")):
        t = VCA.parse_time(journal.cursor.get(key))
        if t is None or (wall - t).total_seconds() > cap:
            return no(tag)
    events = [e for e in journal.current()
              if str(e.get("market") or "") == str(market)]
    if any(e.get("kind") == RESOLUTION for e in events):
        return no("MARKET_HAS_A_RESOLUTION_ROW")
    rows = [dict(e["row"]) for e in events if e.get("kind") == TRADE]
    if not any(_kind(r) in CBA.FILL_KINDS for r in rows):
        return no("NO_JOURNAL_TRADES_IN_MARKET")
    sl = sale_ledger(rows, str(market))
    if not sl.get("ok"):
        return no("SALE_LEDGER:%s" % sl.get("reason"))
    if int(sl.get("sales") or 0) < 1:
        return no("NO_CLOSING_SALE_RECORDED")
    pos = sl["pos"]
    if any(D(str(v)) != 0 for v in sl["remaining"].values()) \
            or pos["up_qty"] != 0 or pos["dn_qty"] != 0 \
            or pos["net_up_minus_down"] != 0:
        return no("JOURNAL_NET_NOT_ZERO")
    fills, _bad = VBR.normalise(rows, str(market))
    sold = {"UP": D(0), "DOWN": D(0)}
    for f in fills:
        if f["action"] == "SELL":
            sold[f["side"]] += D(str(f["qty"]))
    return {"ok": True, "reason": None, "market": str(market),
            "basis": CLOSING_SALE_BASIS, "feed_complete": True,
            "remaining": {k: str(v) for k, v in sl["remaining"].items()},
            "sold": {k: str(v) for k, v in sold.items()},
            "fills": int(pos["fills"]), "sales": int(sl["sales"]),
            "proceeds_usd": str(sl["proceeds_usd"]),
            "realized_on_sales_usd": str(sl["realized_on_sales_usd"]),
            #: the trades themselves, hashed: ids are never written out
            "fills_sha256": _sha(json.dumps(sorted(pos["fill_ids"]))),
            "journal_head": journal.head,
            "last_pass_utc": journal.cursor.get("last_pass_utc")}


def reconcile_cash(state: Mapping[str, Any],
                   by_market: Mapping[str, List[Any]],
                   flows: Mapping[str, Any], *, feed_complete: bool,
                   closing_cash: Any, order_holds: Any,
                   open_markets: Iterable[str]) -> Dict[str, Any]:
    """opening cash + signed cash flows = closing cash, from the ledger's
    own flat cash anchor. Explicit residual; nothing is assumed closed.

    Per market traded since the anchor the cash flow is -(cost + fees), plus
    the payout once it settled. A settled market whose outcome is unknown
    contributes a RANGE (its matched quantity up to its larger side). A
    market whose fills cannot be read falls back to the ledger's booked
    result when there is one, and otherwise makes the identity unevaluable.
    """
    out: Dict[str, Any] = {"evaluated": False}
    anchor = state.get("cash_anchor") if isinstance(state, Mapping) else None
    t0 = VCA.parse_time((anchor or {}).get("at_read_utc")) \
        if isinstance(anchor, Mapping) else None
    opening = CBA._d((anchor or {}).get("at_read_balance")) \
        if isinstance(anchor, Mapping) else None
    closing, holds = CBA._d(closing_cash), CBA._d(order_holds)
    out.update(opening_cash_usd=_s(opening), opening_at_utc=_iso(t0),
               closing_cash_usd=_s(closing), order_holds_usd=_s(holds))
    why = ("NO_CASH_ANCHOR" if t0 is None or opening is None
           else "FEED_NOT_COMPLETE" if not feed_complete
           else "CLOSING_CASH_NOT_READ" if closing is None
           else "ORDER_HOLDS_UNKNOWN" if holds is None
           else "UNREADABLE_CASH_ROWS:%d" % len(flows["unreadable_keys"])
           if flows["unreadable_keys"] else None)
    if why:
        return dict(out, why=why)
    ext = D(0)
    undated = 0
    for r in flows["rows"]:
        t = VCA.parse_time(r.get("time"))
        if t is None:
            undated += 1
        elif t >= t0:
            ext += r["usd"]
    if undated:
        return dict(out, why="UNDATED_CASH_ROWS:%d" % undated)
    open_set = set(open_markets)
    lo = hi = D(0)
    n = substituted = ranged = sold = 0
    retired = state.get("retired_markets") or {}
    for m, rows in sorted(by_market.items()):
        trades = [r for r in rows if _kind(r) in CBA.FILL_KINDS]
        times = [t for t in (_row_time(r) for r in trades) if t is not None]
        if not trades:
            continue
        if len(times) != len(trades):
            return dict(out, why="UNDATED_TRADE_ROW", market=m)
        if max(times) < t0:
            continue                    # inside the opening balance
        if min(times) < t0:
            return dict(out, why="MARKET_STRADDLES_ANCHOR", market=m)
        n += 1
        fills, bad = VBR.normalise(rows, m)
        pos = VB.position_from_fills(fills)
        row = retired.get(m) if isinstance(retired.get(m), Mapping) else None
        sale_why = None
        if not bad and pos["readable"] and pos["sells"]:
            #: a closing sale, read row by row and walked as lots; its
            #: cash is the same arithmetic (proceeds net of fees credited
            #: against cost), its settlement pays the REMAINING quantity
            sl = sale_ledger(rows, m)
            if sl["ok"]:
                sold += 1
            else:
                bad = sale_why = sl["reason"]
        if bad or not pos["readable"]:
            booked = None if row is None else CBA._d(row.get("settlement_pnl"))
            if booked is None:
                extra = {} if sale_why is None else {"sale_reason": sale_why}
                return dict(out, why="MARKET_UNREADABLE_AND_UNBOOKED",
                            market=m, **extra)
            substituted += 1
            lo, hi = lo + booked, hi + booked
            continue
        spent = -(pos["cost"] + pos["fees"])
        if m in open_set:
            lo, hi = lo + spent, hi + spent
            continue
        yes = None if row is None else CBA._d(row.get("yes_value"))
        if yes in (D(0), D(1)):
            pay = pos["up_qty"] * yes + pos["dn_qty"] * (D(1) - yes)
            lo, hi = lo + spent + pay, hi + spent + pay
        else:
            a, b = (min(pos["up_qty"], pos["dn_qty"]),
                    max(pos["up_qty"], pos["dn_qty"]))
            if a != b:
                ranged += 1
            lo, hi = lo + spent + a, hi + spent + b
    actual = closing + holds
    e_lo, e_hi = opening + ext + lo, opening + ext + hi
    short = max(D(0), e_lo - actual)
    surplus = max(D(0), actual - e_hi)
    if sold:
        out["markets_with_sales"] = sold
    return dict(
        out, evaluated=True, why=None,
        external_flows_since_anchor_usd=str(ext),
        trading_cash_since_anchor_usd=[str(lo), str(hi)],
        expected_closing_usd=[str(e_lo), str(e_hi)],
        residual_usd=[str(actual - e_hi), str(actual - e_lo)],
        shortfall_usd=str(short), surplus_usd=str(surplus),
        closes=bool(short <= CASH_TOLERANCE_USD
                    and surplus <= CASH_TOLERANCE_USD),
        markets=n, markets_on_ledger_figure=substituted,
        markets_with_outcome_range=ranged,
        tolerance_usd=str(CASH_TOLERANCE_USD))


def reconcile_positions(by_market: Mapping[str, List[Any]],
                        venue_positions: Optional[Mapping[str, Any]],
                        retired: Iterable[str]) -> Dict[str, Any]:
    """The venue's open positions beside what the journal's fills net to,
    and the cash still at risk in them. The venue nets the two outcomes, so
    the comparison is on the net."""
    if venue_positions is None:
        return {"evaluated": False, "why": "POSITIONS_UNREADABLE"}
    done = set(retired)
    mism: List[Dict[str, Any]] = []
    exposure = D(0)
    for m, legs in sorted(venue_positions.items()):
        try:
            v_net = D(str(legs.get("UP", 0))) - D(str(legs.get("DOWN", 0)))
        except Exception:                                 # noqa: BLE001
            return {"evaluated": False, "why": "POSITIONS_UNREADABLE"}
        if v_net == 0 or m in done:
            continue
        fills, bad = VBR.normalise(list(by_market.get(m) or ()), m)
        pos = VB.position_from_fills(fills)
        if bad or not pos["readable"]:
            mism.append({"market": m, "venue_net": str(v_net),
                         "journal_net": None})
            continue
        if pos["net_up_minus_down"] != v_net:
            mism.append({"market": m, "venue_net": str(v_net),
                         "journal_net": str(pos["net_up_minus_down"])})
        exposure += max(D(0), pos["cost"] + pos["fees"]
                        - min(pos["up_qty"], pos["dn_qty"]))
    return {"evaluated": True, "why": None, "mismatches": mism[:20],
            "mismatch_count": len(mism),
            "open_markets": sum(1 for m, l in venue_positions.items()
                                if m not in done),
            "unsettled_exposure_usd": str(exposure)}


def ownership(events: Iterable[Mapping[str, Any]],
              entries: Iterable[Mapping[str, Any]],
              attributions: Optional[Mapping[str, str]] = None
              ) -> Dict[str, Any]:
    """Who made each market's fills, beside its venue result. ATTRIBUTION
    ONLY: nothing here enters, or is subtracted from, an account total."""
    att = attributions or {}
    per: Dict[str, set] = {}
    fills: Dict[str, int] = {}
    for e in events:
        if e.get("kind") != TRADE or not e.get("market"):
            continue
        m = str(e["market"])
        per.setdefault(m, set()).add(str(e.get("origin") or "UNKNOWN"))
        fills[m] = fills.get(m, 0) + 1
    pnl = {str(e["market"]): (e["result"].get("pnl")
                              if e["result"].get("complete") else None)
           for e in entries}
    by: Dict[str, Dict[str, Any]] = {}
    for m, origins in per.items():
        owner = att.get(m)
        if owner is None:
            o = "MIXED" if len(origins) > 1 else next(iter(origins))
            owner = ("AUTOMATIC:%s" % series_of(m)) if o == "AUTOMATIC" else o
        b = by.setdefault(owner, {"markets": 0, "fills": 0,
                                  "venue_pnl_usd": D(0),
                                  "markets_without_venue_result": 0})
        b["markets"] += 1
        b["fills"] += fills[m]
        if pnl.get(m) is None:
            b["markets_without_venue_result"] += 1
        else:
            b["venue_pnl_usd"] += pnl[m]
    return {"by_owner": {k: dict(v, venue_pnl_usd=str(v["venue_pnl_usd"]))
                         for k, v in sorted(by.items())},
            "labels": ("attribution of the journal's fills by the venue's "
                       "manual-order indicator and the market's series, or "
                       "an audited CLASSIFY entry. Reported beside the "
                       "account totals and never part of them.")}


# ----------------------------------------------------------------- snapshot

def _room(block: Any, tag: str) -> Tuple[Optional[D], Optional[str], bool]:
    """(headroom, refusal reason, configured) from an existing equity block.
    OFF is the publisher saying the owner configured no such limit."""
    if not isinstance(block, Mapping):
        return None, "%s_NOT_PUBLISHED" % tag, True
    if block.get("state") == "OFF":
        return None, None, False
    if block.get("state") != "ON":
        return None, "%s_STATE_%s" % (tag, str(block.get("state"))[:24]), True
    if block.get("refusal"):
        return None, "%s:%s" % (tag, str(block["refusal"])[:60]), True
    room = CBA._d(block.get("room_usd"))
    if room is None:
        return None, "%s_ROOM_UNREADABLE" % tag, True
    return room, None, True


def equity_room_net_of_flows(block: Any, flows: Mapping[str, Any], *,
                             feed_complete: bool
                             ) -> Tuple[Optional[D], Optional[str]]:
    """The equity baseline's room when the only thing refusing it is that
    money moved: the journal knows WHAT moved, so the period is measured net
    of it instead of refusing. An inflow can only be subtracted -- a row
    whose direction the venue's sign does not establish (TRANSFER) is taken
    as an inflow of its absolute size, the direction that leaves less room.
    Anything the journal cannot classify still refuses.
    """
    try:
        base = CBA._d(block.get("baseline_equity_usd"))
        now_v = CBA._d(block.get("equity_now_usd"))
        mx = CBA._d(block.get("max_drawdown_usd"))
        since = VCA.parse_time(block.get("baseline_at_utc"))
    except AttributeError:
        return None, "EQUITY_BASELINE_UNREADABLE"
    if None in (base, now_v, mx, since):
        return None, "EQUITY_BASELINE_UNREADABLE"
    if not feed_complete:
        return None, "EQUITY_BASELINE:JOURNAL_NOT_COMPLETE"
    if flows["unreadable_keys"]:
        return None, "EQUITY_BASELINE:UNCLASSIFIED_CASH_ROWS"
    net = D(0)
    for r in flows["rows"]:
        t = VCA.parse_time(r.get("time"))
        if t is None:
            return None, "EQUITY_BASELINE:UNDATED_CASH_ROW"
        if t >= since:
            net += r["usd"] if r["sign_verified"] else abs(r["usd"])
    change = now_v - base - net
    return mx + min(D(0), change), None


def balance_based(*, state: Mapping[str, Any], flows: Mapping[str, Any],
                  closing_cash: Any, order_holds: Any,
                  open_markets: Iterable[str], feed_complete: bool,
                  ledger_booked: Any, conservative: Any, ceiling: Any
                  ) -> Dict[str, Any]:
    """THE VENUE'S OWN BALANCE AS THE MEASURE (owner 2026-12-07). A REPORT
    beside the conservative gate: it moves no anchor, replaces no ceiling,
    credits no flow and authorizes nothing.

        loss since anchor = (venue equity now - venue equity at the anchor)
                            - verified net external capital (deposits -
                              withdrawals) since the anchor

    and then, each choice shown on its own line, with promotional bonuses,
    transfers and incentive rows taken out in turn. Evaluated only when the
    feed is complete, every cash row is classified and dated, and the
    account holds no open position (cash plus order holds is then the
    whole equity); otherwise it says why not and states no figure."""
    out: Dict[str, Any] = {"evaluated": False, "authorizes_nothing": True}
    anchor = state.get("cash_anchor")
    opening = CBA._d(anchor.get("at_read_balance")) if isinstance(
        anchor, Mapping) else None
    since = VCA.parse_time(anchor.get("at_read_utc")) if isinstance(
        anchor, Mapping) else None
    cash, holds = CBA._d(closing_cash), CBA._d(order_holds)
    why = ("NO_CASH_ANCHOR" if opening is None or since is None else
           "FEED_NOT_COMPLETE" if not feed_complete else
           "UNCLASSIFIED_CASH_ROWS" if flows["unreadable_keys"] else
           "CLOSING_CASH_UNAVAILABLE" if cash is None or holds is None else
           "OPEN_POSITIONS_NOT_VALUED" if list(open_markets) else None)
    by: Dict[str, D] = {}
    if why is None:
        for r in flows["rows"]:
            t = VCA.parse_time(r.get("time"))
            if t is None:
                why = "UNDATED_CASH_ROW"
                break
            if t >= since:
                k = CLASS_OF.get(r["category"], UNKNOWN)
                by[k] = by.get(k, D(0)) + r["usd"]
    if why is not None:
        return dict(out, why=why)
    equity = cash + holds
    change = equity - opening
    ext = by.get(EXTERNAL_CAPITAL, D(0))
    a_ = change - ext
    b_ = a_ - by.get(PROMOTIONAL_BONUS, D(0))
    c_ = b_ - by.get(INTERNAL_TRANSFER, D(0))
    d_ = c_ - by.get(STRATEGY_INCENTIVE, D(0))
    led, cons, ceil = (CBA._d(ledger_booked), CBA._d(conservative),
                       CBA._d(ceiling))
    return dict(
        out, evaluated=True, why=None,
        venue_equity_now_usd=str(equity), cash_usd=str(cash),
        order_holds_usd=str(holds),
        anchor_equity_usd=str(opening), anchor_utc=_iso(since),
        equity_change_usd=str(change),
        flows_since_anchor_by_class={k: str(v) for k, v in sorted(by.items())},
        loss_since_anchor={
            "A_net_of_external_capital_usd": str(a_),
            "B_also_net_of_promotional_bonus_usd": str(b_),
            "C_also_net_of_transfers_usd": str(c_),
            "D_trading_only_also_net_of_incentive_rows_usd": str(d_)},
        beside_the_gates={
            "ledger_booked_usd": _s(led),
            "conservative_usd": _s(cons),
            "trading_only_minus_ledger_booked_usd": (
                None if led is None else str(d_ - led)),
            "trading_only_minus_conservative_usd": (
                None if cons is None else str(d_ - cons)),
            "ceiling_usd": _s(ceil),
            "headroom_on_trading_only_usd": (
                None if ceil is None else str(ceil + d_)),
            "headroom_on_conservative_usd": (
                None if None in (ceil, cons) else str(ceil + cons))},
        labels=("the anchor is the ledger's own cash anchor, read and not "
                "moved; that the account was flat at that instant is the "
                "ledger's statement, not re-read here. A transfer is "
                "taken out whole in C whether or not a paid reward "
                "explains it. The gate lanes are held to is the "
                "conservative figure; a difference in the account's "
                "favour is information until it is verified and booked."))


def parse_lane_shares(raw: Any) -> Any:
    """"a=0.5,b=0.5" -> {"a": D, "b": D}; None when unset; a string naming
    the fault when it cannot be used (shares must be >= 0 and sum <= 1)."""
    if raw in (None, ""):
        return None
    if isinstance(raw, Mapping):
        items = list(raw.items())
    else:
        items = []
        for part in str(raw).split(","):
            if "=" not in part:
                return "LANE_SHARES_UNREADABLE"
            k, v = part.split("=", 1)
            items.append((k.strip(), v.strip()))
    out: Dict[str, D] = {}
    for k, v in items:
        sh = CBA._d(v)
        if not k or k in out or sh is None or sh < 0:
            return "LANE_SHARES_UNREADABLE"
        out[k] = sh
    if not out or sum(out.values(), D(0)) > 1:
        return "LANE_SHARES_SUM_OVER_ONE" if out else "LANE_SHARES_UNREADABLE"
    return out


def lane_budgets(shares: Any, new_exposure: Any) -> Optional[Dict[str, Any]]:
    """DISJOINT LOSS BUDGETS (owner 2026-12-07). Each lane's budget is its
    share of the new-exposure headroom -- the least of the lifetime, daily,
    drawdown and equity headrooms -- rounded DOWN, so the budgets can never
    sum past the account's headroom and two lanes cannot both commit the
    same dollar. None when no shares are configured (nothing published)."""
    shares = parse_lane_shares(shares)
    if shares is None:
        return None
    if isinstance(shares, str):
        return {"error": shares}
    h = CBA._d(new_exposure)
    if h is None:
        return {"error": "HEADROOM_UNAVAILABLE"}
    basis = max(D(0), h)
    q = D("0.0001")
    return {"basis": "headroom.new_exposure_usd", "basis_usd": str(h),
            "shares": {k: str(v) for k, v in sorted(shares.items())},
            "budgets_usd": {k: str((basis * v).quantize(
                q, rounding="ROUND_DOWN")) for k, v in sorted(shares.items())},
            "labels": ("a lane's budget bounds EVERYTHING it has at risk: "
                       "open inventory, resting orders and the order in "
                       "hand. Unallocated share is nobody's")}


def _open_markets(venue_positions: Any) -> List[str]:
    """Markets in which the venue still holds a non-zero position."""
    out = []
    for m, legs in (venue_positions or {}).items():
        try:
            if any(D(str(v)) != 0 for v in legs.values()):
                out.append(str(m))
        except Exception:                                 # noqa: BLE001
            out.append(str(m))          # unreadable is not "flat"
    return out


def build_snapshot(*, now: dt.datetime, sequence: int,
                   state: Mapping[str, Any], journal: Journal,
                   lifetime_booked: Any, utc_day: Any, utc_day_realized: Any,
                   ceiling: Any, daily_halt: Any,
                   portfolio_drawdown: Any = None,
                   equity_baseline: Any = None,
                   closing_cash: Any = None, cash_age_s: Any = None,
                   order_holds: Any = None,
                   venue_positions: Optional[Mapping[str, Any]] = None,
                   ledger_unresolved: Any = 0,
                   approved_hash: Any = None,
                   journal_age_s: Any = None, full_pass_age_s: Any = None,
                   position_mismatch_age_s: Any = None,
                   last_cash_verdict: Optional[Mapping[str, Any]] = None,
                   equity_net_of_flows: bool = False,
                   lane_shares: Any = None,
                   reward_aggregate: Any = None,
                   unexplained_credit: Any = None,
                   ledger_sink: Optional[Dict[str, Any]] = None
                   ) -> Dict[str, Any]:
    """The canonical snapshot. PURE given its arguments: it reads the
    journal's in-memory view and the store's state mapping and returns a new
    sealed block. Every figure a lane may act on is in here and nowhere
    else."""
    reasons: List[str] = []
    alerts: List[str] = []
    life, ceil = CBA._d(lifetime_booked), CBA._d(ceiling)
    day, halt = CBA._d(utc_day_realized), CBA._d(daily_halt)
    events = journal.current()
    feed_complete = bool(journal.corrupt is None
                         and journal.cursor.get("full_pass_utc"))
    if journal.corrupt is not None:
        reasons.append("JOURNAL_CORRUPT")
    elif not feed_complete:
        reasons.append("JOURNAL_NO_COMPLETE_PASS")
    for age, cap, tag in ((journal_age_s, JOURNAL_MAX_AGE_S, "JOURNAL_STALE"),
                          (full_pass_age_s, FULL_MAX_AGE_S,
                           "JOURNAL_FULL_PASS_STALE")):
        if age is None or float(age) > cap:
            reasons.append(tag)
    if None in (life, ceil, day, halt):
        reasons.append("LEDGER_FIGURES_UNREADABLE")
    if ledger_unresolved is None or int(ledger_unresolved or 0) != 0:
        reasons.append("LEDGER_UNRESOLVED_COST_BASIS")
    corr = active_corrections(journal.corrections, approved_hash,
                              approval_pins_from_env())
    fixes = {str(c["event_key"]): c for c in corr["entries"]
             if c["kind"] == CLASSIFY and c.get("event_key")
             and c.get("void") is None and c["approved"]}
    owners = {str(c["market"]): str(c["owner"]) for c in corr["entries"]
              if c["kind"] == CLASSIFY and c.get("market") and c.get("owner")
              and c.get("void") is None}
    by_market = rows_by_market(events)
    open_markets = _open_markets(venue_positions)
    ml = market_ledger(state, by_market, feed_complete=feed_complete, now=now,
                       corrections=corr, open_markets=open_markets)
    if ledger_sink is not None:
        #: for the per-market log only; never part of the sealed block
        ledger_sink["ml"] = ml
    flows = cash_flows(events, fixes)
    today = str(utc_day or now.strftime("%Y-%m-%d"))
    reserve = sum((i["usd"] for i in ml["items"]), D(0))
    reserve_today = sum((i["usd"] for i in ml["items"]
                         if i.get("utc_day") in (None, today)), D(0))
    if ml["unquantified"]:
        reasons.append("UNQUANTIFIED_MARKETS:%d" % len(ml["unquantified"]))
    # ---- cash, positions, unsettled exposure
    cash = reconcile_cash(state, by_market, flows, feed_complete=feed_complete,
                          closing_cash=closing_cash, order_holds=order_holds,
                          open_markets=open_markets)
    if not cash["evaluated"] and isinstance(last_cash_verdict, Mapping) \
            and cash.get("why") in ("ORDER_HOLDS_UNKNOWN",
                                    "CLOSING_CASH_NOT_READ"):
        age = last_cash_verdict.get("age_s")
        if age is not None and float(age) <= CASH_VERDICT_MAX_AGE_S:
            cash = dict(last_cash_verdict["verdict"], carried_age_s=age,
                        carried_because=cash.get("why"))
    cash_reserve = D(0)
    if not cash["evaluated"]:
        reasons.append("CASH_IDENTITY_NOT_EVALUATED:%s" % cash.get("why"))
    else:
        short = D(cash["shortfall_usd"])
        if short > CASH_TOLERANCE_USD:
            cash_reserve = -short
            alerts.append("CASH_SHORTFALL_RESERVED:%s" % short)
        if D(cash["surplus_usd"]) > CASH_TOLERANCE_USD:
            alerts.append("CASH_SURPLUS_NOT_CREDITED:%s" % cash["surplus_usd"])
    positions = reconcile_positions(
        by_market, venue_positions,
        (state.get("retired_markets") or {}).keys())
    if not positions["evaluated"]:
        reasons.append("POSITIONS_NOT_EVALUATED:%s" % positions.get("why"))
    elif positions["mismatch_count"]:
        if position_mismatch_age_s is not None \
                and float(position_mismatch_age_s) <= POSITION_GRACE_S:
            alerts.append("POSITIONS_LAGGING:%d" % positions["mismatch_count"])
        else:
            reasons.append("POSITION_MISMATCH:%d"
                           % positions["mismatch_count"])
    reserve += cash_reserve
    reserve_today += cash_reserve
    # ---- trading figures
    realized = None if life is None else life + ml["corrections_usd"]
    corr_today = sum((a["usd"] for a in ml["applied"]
                      if a.get("utc_day") == today), D(0))
    fees = rebates = D(0)
    fee_unreadable = 0
    for e in events:
        if e.get("kind") != TRADE:
            continue
        f = CBA._d(e.get("fee_usd"))
        if f is None:
            fee_unreadable += 1
        else:
            fees += max(D(0), f)
            rebates += max(D(0), -f)
    by_cat = {k: {"n": v["n"], "usd": str(v["usd"])}
              for k, v in sorted(flows["by_category"].items())}
    transfers_in = max(D(0), flows["by_category"].get(
        TRANSFER, {"usd": D(0)})["usd"])
    #: a reward is confirmed when BOTH the incentives endpoint says PAID and
    #: the cash arrived: the lesser of the two, so neither source can
    #: credit what the other does not show
    rewards_confirmed = min(flows["rewards_paid_usd"], transfers_in)
    incentive_rows = sum(
        (flows["by_category"].get(c, {"usd": D(0)})["usd"]
         for c in INCENTIVE), D(0))
    incentives = rewards_confirmed + incentive_rows
    bonus = flows["by_category"].get(BONUS, {"usd": D(0)})["usd"]
    by_class: Dict[str, D] = {}
    for c_, v_ in flows["by_category"].items():
        k_ = CLASS_OF.get(c_, UNKNOWN)
        by_class[k_] = by_class.get(k_, D(0)) + v_["usd"]
    #: a transfer the paid earnings explain is a strategy incentive, not an
    #: internal transfer; it is moved between the two classes, once
    if INTERNAL_TRANSFER in by_class or rewards_confirmed:
        by_class[INTERNAL_TRANSFER] = by_class.get(
            INTERNAL_TRANSFER, D(0)) - rewards_confirmed
        by_class[STRATEGY_INCENTIVE] = by_class.get(
            STRATEGY_INCENTIVE, D(0)) + rewards_confirmed
    #: per-fill rebates since the anchor: inside a market's booked result
    #: already (the ledger's existing semantics, unchanged). Shown so a
    #: trading-only figure can be read without them; no gate uses it.
    anchor_t = VCA.parse_time((state.get("cash_anchor") or {}).get(
        "at_read_utc")) if isinstance(state.get("cash_anchor"), Mapping) \
        else None
    rebates_since = D(0)
    for e in events:
        if e.get("kind") != TRADE:
            continue
        f, t_ = CBA._d(e.get("fee_usd")), VCA.parse_time(e.get("time"))
        if f is not None and f < 0 and anchor_t is not None \
                and t_ is not None and t_ >= anchor_t:
            rebates_since += -f
    agg_mode = str(reward_aggregate or "").strip().upper()
    agg: Optional[Dict[str, Any]] = None
    if agg_mode in (AGG_REPORT, AGG_CLEAR):
        agg = reward_aggregate_match(events, flows)
        agg["mode"] = agg_mode
    uvc: Optional[Dict[str, Any]] = None
    gap = transfers_in - flows["rewards_paid_usd"]
    if gap != 0 and not (agg is not None and agg_mode == AGG_CLEAR
                         and agg["within_tolerance"]) \
            and unexplained_credit is not None:
        uvc = evaluate_unexplained_credit(
            unexplained_credit, events=events, flows=flows, gap=gap,
            cash=cash, equity_baseline=equity_baseline)
        if ledger_sink is not None:
            ledger_sink["uvc"] = uvc
    uvc_usd = D(uvc["amount_usd"]) if uvc and uvc["status"] == "APPLIED" \
        else D(0)
    if gap != 0 and agg is not None \
            and agg_mode == AGG_CLEAR and agg["within_tolerance"]:
        #: cleared ONLY by the explicit CLEAR switch and a residual within
        #: AGG_TOLERANCE_USD; the figures are reported in the snapshot
        agg["alert_cleared"] = True
    elif gap != 0 and uvc_usd:
        #: cleared ONLY for the owner-pinned unexplained venue credit whose
        #: amount equals this exact residual right now (fail closed)
        pass
    elif flows["rewards_paid_usd"] != transfers_in:
        #: the venue serves some amounts as float-formatted strings (e.g.
        #: "1.4199999999999998"); the arithmetic here is exact Decimal, so
        #: the figure is shown to the cent and the exact one is in the
        #: report-only attribution detail
        alerts.append("REWARD_TRANSFER_ATTRIBUTION_OPEN:%s"
                      % _cents(transfers_in - flows["rewards_paid_usd"]))
        if ledger_sink is not None:
            ledger_sink["reward"] = reward_attribution_detail(events, flows)
    if agg is not None:
        agg.setdefault("alert_cleared", False)
        if ledger_sink is not None:
            ledger_sink["reward_aggregate"] = agg
    # ---- headroom
    cons_life = None if realized is None else realized + reserve
    cons_day = None if day is None else day + corr_today + reserve_today
    head: Dict[str, Any] = {
        "lifetime_usd": None if None in (ceil, cons_life)
        else str(ceil + cons_life),
        "daily_usd": None if None in (halt, cons_day)
        else str(halt + cons_day)}
    dd_room, dd_why, dd_on = _room(portfolio_drawdown, "PORTFOLIO_DRAWDOWN")
    if dd_why:
        reasons.append(dd_why)
    head["drawdown_usd"] = None if dd_room is None else str(dd_room)
    eq_room, eq_why, eq_on = _room(equity_baseline, "EQUITY_BASELINE")
    eq_net_of_flows = False
    eq_proposal: Dict[str, Any] = {
        "applied": False, "switch": EQUITY_NET_OF_FLOWS_ENV,
        "before": {"room_usd": None if eq_room is None else str(eq_room),
                   "refusal": eq_why},
        "after": None}
    if eq_why and isinstance(equity_baseline, Mapping) and str(
            equity_baseline.get("refusal")) in (
                "EQUITY_TRANSFERS_NOT_ESTABLISHED",) and (
                    (equity_baseline.get("transfers") or {}).get("why")
                    == "MONEY_MOVED_SINCE_BASELINE"):
        p_room, p_why = equity_room_net_of_flows(
            equity_baseline, flows, feed_complete=feed_complete)
        eq_proposal["after"] = {
            "room_usd": None if p_room is None else str(p_room),
            "refusal": p_why}
        if equity_net_of_flows:
            eq_room, eq_why = p_room, p_why
            eq_net_of_flows = eq_why is None
            eq_proposal["applied"] = True
    if eq_why:
        reasons.append(eq_why)
    head["equity_baseline_usd"] = None if eq_room is None else str(eq_room)
    listed = [D(head[k]) for k in SNAP.HEADROOM_KEYS if head.get(k) is not None]
    need = 2 + int(dd_on) + int(eq_on)
    head["new_exposure_usd"] = (str(min(listed)) if len(listed) == need
                                and listed else None)
    if head["new_exposure_usd"] is None and not reasons:
        reasons.append("HEADROOM_UNAVAILABLE")
    budgets = lane_budgets(lane_shares, head["new_exposure_usd"])
    status = (SNAP.UNRECONCILED if reasons else
              SNAP.RESERVED if reserve < 0 or alerts else SNAP.RECONCILED)
    by_reason: Dict[str, Dict[str, Any]] = {}
    for i in ml["items"]:
        k = str(i["reason"]).split(":")[0]
        b = by_reason.setdefault(k, {"n": 0, "usd": D(0)})
        b["n"] += 1
        b["usd"] += i["usd"]
    if cash_reserve:
        by_reason["CASH_SHORTFALL"] = {"n": 1, "usd": cash_reserve}
    log = [r for r in (state.get("accounting_rebase_log") or [])
           if isinstance(r, Mapping)]
    snap = {
        "schema": SNAP.SCHEMA, "sequence": int(sequence),
        "as_of_utc": _iso(now),
        "anchor": {
            "rebased_at_utc": _s(log[-1].get("t")) if log else None,
            "cash_read_utc": _s((state.get("cash_anchor") or {}).get(
                "at_read_utc")),
            "rebases_on_record": len(log),
            "labels": "the ledger's own re-anchor, read and never moved"},
        "limits": {"cumulative_loss_ceiling_usd": _s(ceil),
                   "daily_halt_usd": _s(halt),
                   "portfolio_max_drawdown_usd": (
                       portfolio_drawdown.get("max_drawdown_usd")
                       if isinstance(portfolio_drawdown, Mapping) else None),
                   "equity_baseline_max_drawdown_usd": (
                       equity_baseline.get("max_drawdown_usd")
                       if isinstance(equity_baseline, Mapping) else None)},
        "trading": {
            "ledger_booked_lifetime_usd": _s(life),
            "corrections_booked_usd": str(ml["corrections_usd"]),
            "realized_trading_pnl_usd": _s(realized),
            "utc_day": today,
            "utc_day_realized_usd": (None if day is None
                                     else str(day + corr_today)),
            "fees_usd": str(fees), "per_fill_rebates_usd": str(rebates),
            "trades_with_unreadable_fee": fee_unreadable,
            "labels": ("fees and per-fill rebates are the venue's commission "
                       "on our side of every trade in the journal. They are "
                       "INSIDE a market's result (payout - cost - fees) and "
                       "are shown here, never added again")},
        "incentives": {
            "confirmed_usd": str(incentives),
            "rewards_confirmed_usd": str(rewards_confirmed),
            "rewards_paid_per_earnings_usd": str(flows["rewards_paid_usd"]),
            "rewards_not_credited_usd": str(
                flows["rewards_not_credited_usd"]),
            "incentive_rows_usd": str(incentive_rows),
            "labels": ("liquidity rewards (PAID per the earnings rows AND "
                       "arrived as cash) and rebates paid as their own "
                       "rows. Separate from trading P&L; read by no loss "
                       "gate; inside the net strategy figure exactly once")},
        "promotional_bonus_usd": str(bonus),
        "external_cash_flows": by_cat,
        "cash_flows_by_class": {k: str(v) for k, v in sorted(by_class.items())},
        "net_pnl_usd": None if realized is None else str(realized + incentives),
        "strategy_pnl": {
            "realized_trading_pnl_usd": _s(realized),
            "per_fill_rebates_since_anchor_usd": str(rebates_since),
            "trading_only_excluding_per_fill_rebates_usd": (
                None if realized is None else str(realized - rebates_since)),
            "confirmed_incentives_usd": str(incentives),
            "confirmed_realized_net_strategy_pnl_usd": (
                None if realized is None else str(realized + incentives)),
            "labels": ("INFORMATION, read by no gate. Per-fill rebates are "
                       "already inside the booked trading figure (the "
                       "ledger's existing semantics) and are counted once: "
                       "net = trading-only + per-fill rebates + confirmed "
                       "incentives. Deposits, withdrawals, unexplained "
                       "transfers and promotional bonuses are in neither")},
        "proposals": {"equity_baseline_net_of_cash_flows": eq_proposal},
        "balance_based": balance_based(
            state=state, flows=flows, closing_cash=closing_cash,
            order_holds=order_holds, open_markets=open_markets,
            feed_complete=feed_complete, ledger_booked=realized,
            conservative=cons_life, ceiling=ceil),
        "reserve": {
            "unresolved_usd": str(reserve), "items": len(ml["items"]),
            "by_reason": {k: {"n": v["n"], "usd": str(v["usd"])}
                          for k, v in sorted(by_reason.items())},
            "largest": [{"market": i.get("market"), "usd": str(i["usd"]),
                         "reason": i["reason"]} for i in sorted(
                             ml["items"], key=lambda i: i["usd"])[:10]],
            "upward_pending_not_credited_usd": str(sum(
                (p["usd"] for p in ml["pending"]), D(0)) + sum(
                (p["usd"] for p in ml["corrections_pending"]), D(0))),
            "upward_pending_markets": len(ml["pending"]),
            "corrections_awaiting_approval": [
                {"id": p["id"], "market": p["market"], "usd": str(p["usd"])}
                for p in ml["corrections_pending"]] + [
                {"id": i, "kind": VOID} for i in corr["pending_voids"]],
            "unquantified_markets": len(ml["unquantified"]),
            "unquantified_examples": [u["market"]
                                      for u in ml["unquantified"][:5]],
            "ledger_bookings_without_venue_result": {
                "n": len(ml["unverified"]),
                "booked_usd": str(sum((u["booked_usd"] or D(0)
                                       for u in ml["unverified"]), D(0)))}},
        "conservative": {"lifetime_usd": _s(cons_life),
                         "utc_day_usd": _s(cons_day)},
        "headroom": head,
        **({SNAP.BUDGETS_KEY: budgets} if budgets is not None else {}),
        "reconciliation": {
            "status": status, "reasons": reasons, "alerts": alerts,
            "cash": cash, "positions": positions,
            "equity_baseline_measured_net_of_cash_flows": eq_net_of_flows},
        "ownership": ownership(events, ml["entries"], owners),
        "freshness": {
            "journal_last_pass_age_s": journal_age_s,
            "journal_full_pass_age_s": full_pass_age_s,
            "cash_age_s": cash_age_s,
            "journal_max_age_s": JOURNAL_MAX_AGE_S,
            "full_pass_max_age_s": FULL_MAX_AGE_S,
            "reader_max_age_s": SNAP.MAX_AGE_S},
        "journal": {
            "events": len(journal.events), "keys": len(journal.by_key),
            "derived_keys": sum(1 for e in events if e.get("key_derived")),
            "head": journal.head,
            "corrections": len(journal.corrections),
            "corrections_head": journal.corrections_head,
            "corrections_approved": corr["approved_n"],
            "full_pass_utc": journal.cursor.get("full_pass_utc"),
            "torn_tail_dropped": journal.torn_tail},
    }
    if agg is not None:
        #: present only while REWARD_AGGREGATE_ENV is set (default OFF)
        snap["reward_aggregate"] = agg
    if unexplained_credit is not None:
        #: present only while UNEXPLAINED_CREDIT_ENV is set (default OFF).
        #: A label on an external cash row: in no realized, reward,
        #: incentive, conservative, headroom or allowance figure above
        snap["unexplained_venue_credit"] = {
            "unexplained_venue_credit_usd": str(uvc_usd),
            "status": "NOT_EVALUATED" if uvc is None else uvc["status"],
            "reason": None if uvc is None else uvc.get("reason"),
            "class": UNEXPLAINED_CLASS,
            "basis": UNEXPLAINED_BASIS,
            "labels": ("owner-pinned classification of a positive "
                       "transfer residual no PAID earnings explain. "
                       "Excluded from trading profit, rewards and every "
                       "allowance; still an external cash row in the cash "
                       "identity")}
    return SNAP.seal(snap)


# ------------------------------------------------------------- the publisher

class Publisher:
    """What the service holds: the journal, the paced reader and the last
    sealed snapshot. `step` runs on the service's tick; `lines` is served
    from the registry's thread and only reads."""

    def __init__(self, directory: str) -> None:
        self.journal = Journal(directory)
        self.ingest = Ingest()
        self.n = 0
        self.last: Optional[Dict[str, Any]] = None
        self.last_error: Optional[str] = None
        self._mismatch_since: Optional[float] = None
        self._cash_verdict: Optional[Tuple[float, Dict[str, Any]]] = None

    def sequence(self) -> int:
        self.n += 1
        return int(self.journal.cursor.get("boots") or 0) * 10 ** 9 + self.n

    def ages(self, wall: dt.datetime) -> Tuple[Optional[float],
                                               Optional[float]]:
        def age(key: str) -> Optional[float]:
            t = VCA.parse_time(self.journal.cursor.get(key))
            return None if t is None else round(
                (wall - t).total_seconds(), 1)
        return age("last_pass_utc"), age("full_pass_utc")

    #: an unchanged account is not recomputed more often than this
    REUSE_S = 300.0

    @staticmethod
    def _fingerprint(journal: Journal, kw: Mapping[str, Any]) -> str:
        st = kw.get("state") or {}

        def blk(b: Any) -> Any:
            return None if not isinstance(b, Mapping) else [
                b.get(k) for k in ("state", "refusal", "room_usd",
                                   "equity_now_usd", "baseline_id")]
        return _sha(SNAP.canonical_json([
            journal.head, journal.corrections_head, journal.corrupt,
            bool(journal.cursor.get("full_pass_utc")),
            os.environ.get(APPROVED_ENV), kw.get("lane_shares"),
            os.environ.get(REWARD_AGGREGATE_ENV),
            os.environ.get(UNEXPLAINED_CREDIT_ENV),
            os.environ.get(UNEXPLAINED_CREDIT_SHA_ENV),
            sorted(approval_pins_from_env()),
            len(st.get("retired_markets") or {}),
            len(st.get("accounting_rebase_log") or []),
            st.get("cash_anchor"), sorted((st.get("positions") or {}).items()),
            [str(kw.get(k)) for k in (
                "lifetime_booked", "utc_day", "utc_day_realized", "ceiling",
                "daily_halt", "closing_cash", "order_holds",
                "ledger_unresolved")],
            blk(kw.get("portfolio_drawdown")), blk(kw.get("equity_baseline")),
            kw.get("venue_positions")]))

    def rebuild(self, *, mono: float, **kw: Any) -> Dict[str, Any]:
        wall = kw["now"]
        j_age, f_age = self.ages(wall)
        fp = self._fingerprint(self.journal, kw)
        prev = getattr(self, "_built", None)
        if (prev is not None and prev[0] == fp
                and mono - prev[1] < self.REUSE_S and self.last is not None
                and self._mismatch_since is None
                and "carried_age_s" not in self.last["reconciliation"]["cash"]
                and j_age is not None and j_age <= JOURNAL_MAX_AGE_S
                and f_age is not None and f_age <= FULL_MAX_AGE_S):
            #: nothing the figures depend on has changed: the same content,
            #: re-stamped and re-sealed
            snap = dict(self.last, sequence=self.sequence(),
                        as_of_utc=_iso(wall))
            snap["journal"] = dict(
                snap["journal"],
                full_pass_utc=self.journal.cursor.get("full_pass_utc"))
            snap["freshness"] = dict(
                snap["freshness"], journal_last_pass_age_s=j_age,
                journal_full_pass_age_s=f_age,
                cash_age_s=kw.get("cash_age_s"))
            self.last = SNAP.seal(snap)
            return self.last
        last = None
        if self._cash_verdict is not None:
            last = {"age_s": round(mono - self._cash_verdict[0], 1),
                    "verdict": self._cash_verdict[1]}
        mm_age = (None if self._mismatch_since is None
                  else mono - self._mismatch_since)
        sink: Dict[str, Any] = {}
        snap = build_snapshot(
            ledger_sink=sink,
            sequence=self.sequence(), journal=self.journal,
            journal_age_s=j_age, full_pass_age_s=f_age,
            position_mismatch_age_s=mm_age if mm_age is not None else 0.0,
            last_cash_verdict=last,
            equity_net_of_flows=str(os.environ.get(
                EQUITY_NET_OF_FLOWS_ENV, "") or "") == "1",
            approved_hash=os.environ.get(APPROVED_ENV),
            reward_aggregate=os.environ.get(REWARD_AGGREGATE_ENV),
            unexplained_credit=unexplained_credit_from_env(),
            **dict({"lane_shares": os.environ.get(LANE_SHARES_ENV)}, **kw))
        rec = snap["reconciliation"]
        if rec["positions"].get("mismatch_count"):
            if self._mismatch_since is None:
                self._mismatch_since = mono
        else:
            self._mismatch_since = None
        if rec["cash"].get("evaluated") and "carried_age_s" not in rec["cash"]:
            self._cash_verdict = (mono, dict(rec["cash"]))
        self.last = snap
        self.last_ledger = sink.get("ml")
        self.last_reward = sink.get("reward")
        self.last_reward_aggregate = sink.get("reward_aggregate")
        self.last_uvc = sink.get("uvc")
        self._built = (fp, mono)
        return snap


# ------------------------------------------- boot-time correction apply path

#: a JSON list of RESULT correction entries to append at boot, and the
#: sha256 of that list's canonical JSON. Both are needed; the hash pins the
#: exact content the owner approved.
APPLY_ENV = "L5_ACCOUNT_CORRECTION_APPLY"
APPLY_SHA_ENV = "L5_ACCOUNT_CORRECTION_APPLY_SHA256"
APPLY_FIELDS = ("id", "kind", "market", "result_usd", "who", "why",
                "when_utc", "evidence")


def apply_list_sha256(entries: Any) -> str:
    """The pin: sha256 of the canonical JSON of the entry list."""
    return _sha(SNAP.canonical_json(entries))


def apply_env_corrections(journal: Journal, state: Mapping[str, Any], *,
                          now: dt.datetime,
                          env: Optional[Mapping[str, str]] = None,
                          open_markets: Iterable[str] = (),
                          open_markets_known: bool = False
                          ) -> Dict[str, Any]:
    """Append the hash-pinned RESULT corrections named in the environment.

    LOWERING ONLY: an entry is appended only when its result is at or below
    the booked figure AND at or below the venue-verified result of that
    market in the venue-basis report. Anything that would raise the figure
    keeps needing `L5_ACCOUNT_CORRECTIONS_APPROVED`. Idempotent: an id
    already in the chain is skipped. Any whole-list problem (malformed JSON,
    hash mismatch, a non-RESULT entry, a raising or unverified entry)
    appends NOTHING. Changes no limit or ceiling.

    Returns {"status": NOT_SET | DEFERRED | REFUSED | APPLIED, ...}.
    DEFERRED (the journal has no complete pass yet) means: try again later.

    UNBOOKED MARKETS: an entry may carry `"from_booked_usd": "UNBOOKED"` to
    book a market the ledger never booked. It is accepted only when the
    market really is unbooked, its result is at or below zero (a loss: a
    gain goes through the RAISE path), the venue-basis result is complete
    and within the venue tolerance of `result_usd` (exactly the venue's
    figure, not merely below it), the open positions are known and the
    market is no longer held and is settled. Without that field an unbooked
    market is refused as before.
    """
    e = os.environ if env is None else env
    raw = str(e.get(APPLY_ENV) or "").strip()
    pin = str(e.get(APPLY_SHA_ENV) or "").strip().lower()
    if not raw and not pin:
        return {"status": "NOT_SET"}

    def refuse(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict({"status": "REFUSED", "reason": reason}, **kw)

    if not raw or not pin:
        return refuse("APPLY_NEEDS_BOTH_LIST_AND_SHA256")
    try:
        entries = json.loads(raw)
    except (ValueError, TypeError):
        return refuse("APPLY_JSON_MALFORMED")
    if not isinstance(entries, list) or not entries \
            or not all(isinstance(x, dict) for x in entries):
        return refuse("APPLY_NOT_A_LIST_OF_ENTRIES")
    got = apply_list_sha256(entries)
    if got != pin:
        return refuse("APPLY_SHA256_MISMATCH", sha256=got)
    ids = [str(x.get("id") or "") for x in entries]
    if len(set(ids)) != len(ids):
        return refuse("APPLY_ID_REPEATED_IN_LIST")
    for x in entries:
        missing = [k for k in APPLY_FIELDS if x.get(k) in (None, "", [])]
        if missing:
            return refuse("APPLY_FIELD_MISSING", id=x.get("id"),
                          fields=missing)
        if x.get("kind") != RESULT:
            return refuse("APPLY_KIND_NOT_RESULT", id=x.get("id"))
        if not isinstance(x.get("result_usd"), str) \
                or CBA._d(x.get("result_usd")) is None:
            return refuse("APPLY_RESULT_UNREADABLE", id=x.get("id"))
        if "from_booked_usd" in x and x["from_booked_usd"] != UNBOOKED_LITERAL:
            return refuse("APPLY_FROM_BOOKED_UNREADABLE", id=x.get("id"))
    if journal.corrupt is not None:
        return refuse("JOURNAL_CORRUPT")
    have = {c["id"] for c in journal.corrections}
    todo = [x for x in entries if str(x["id"]) not in have]
    skipped = [str(x["id"]) for x in entries if str(x["id"]) in have]
    if not todo:
        return {"status": "APPLIED", "appended": [], "skipped": skipped,
                "sha256": got}
    if not journal.cursor.get("full_pass_utc"):
        return {"status": "DEFERRED", "reason": "JOURNAL_NO_COMPLETE_PASS"}
    built = VBR.build(state, rows_by_market(journal.current()),
                      feed_complete=True, started_at=now)
    venue: Dict[str, Optional[D]] = {}
    entry_of: Dict[str, Mapping[str, Any]] = {}
    for b in built["entries"]:
        cmp_ = b["comparison"]
        venue.setdefault(str(b["market"]), cmp_.get("venue_pnl")
                         if cmp_.get("difference") is not None else None)
        entry_of.setdefault(str(b["market"]), b)
    tol = VB.AGREE_TOLERANCE
    live_results = {str(c.get("market")) for c in journal.corrections
                    if c["kind"] == RESULT}
    for x in todo:
        m = str(x["market"])
        res = CBA._d(x["result_usd"])
        v = venue.get(m)
        if v is None:
            return refuse("APPLY_MARKET_NOT_VENUE_VERIFIED", id=x["id"],
                          market=m)
        booked = _booked(state, m)
        if x.get("from_booked_usd") == UNBOOKED_LITERAL:
            if booked is not None:
                return refuse("APPLY_MARKET_IS_BOOKED", id=x["id"], market=m,
                              booked_usd=str(booked))
            if m in live_results:
                return refuse("APPLY_MARKET_ALREADY_HAS_RESULT", id=x["id"],
                              market=m)
            if res > 0:
                return refuse("APPLY_UNBOOKED_NOT_A_LOSS", id=x["id"],
                              market=m, result_usd=str(res))
            if abs(res - v) > tol:
                return refuse("APPLY_UNBOOKED_NOT_VENUE_RESULT", id=x["id"],
                              market=m, venue_usd=str(v),
                              result_usd=str(res))
            if not open_markets_known:
                return refuse("APPLY_OPEN_POSITIONS_UNKNOWN", id=x["id"],
                              market=m)
            if not _settled(entry_of[m], state,
                            {str(o) for o in open_markets},
                            flat_matched_ok=True):
                return refuse("APPLY_MARKET_NOT_SETTLED", id=x["id"],
                              market=m)
            continue
        if booked is None:
            return refuse("APPLY_MARKET_NOT_BOOKED", id=x["id"], market=m)
        if res > booked:
            return refuse("APPLY_RAISES_BOOKED_FIGURE", id=x["id"], market=m,
                          booked_usd=str(booked), result_usd=str(res))
        if res > v + tol:
            return refuse("APPLY_ABOVE_VENUE_RESULT", id=x["id"], market=m,
                          venue_usd=str(v), result_usd=str(res))
    appended: List[str] = []
    for x in todo:
        out = journal.append_correction(dict(
            {k: x[k] for k in APPLY_FIELDS},
            **({"from_booked_usd": UNBOOKED_LITERAL}
               if x.get("from_booked_usd") == UNBOOKED_LITERAL else {})))
        appended.append(out["id"])
    return {"status": "APPLIED", "appended": appended, "skipped": skipped,
            "sha256": got, "corrections_head": journal.corrections_head}


# ------------------------------------------ owner-approved RAISE path (boot)

#: DEFAULT OFF. A JSON list of owner-listed raises and the sha256 of that
#: list's canonical JSON, the same pin as `L5_ACCOUNT_CORRECTION_APPLY`.
#: Each entry names (market slug, booked figure it raises FROM, venue amount
#: it raises TO, sha256 of the venue-basis evidence for that market). The
#: raise is appended to the same hash-chained corrections.jsonl only when
#: the journal's completed walk shows exactly that evidence, the venue
#: result is within RAISE_TOLERANCE of the target, the booked figure is the
#: listed one and the market is settled. The appended RESULT counts as
#: approved only while the same pin stays set (see `active_corrections`):
#: unsetting the variable withdraws every raise appended under it.
RAISE_ENV = "L5_ACCOUNT_CORRECTION_RAISE"
RAISE_SHA_ENV = "L5_ACCOUNT_CORRECTION_RAISE_SHA256"
RAISE_FIELDS = ("id", "market", "from_booked_usd", "to_venue_usd",
                "evidence_sha256", "who", "why", "when_utc")
#: `from_booked_usd` for a market the ledger never booked
UNBOOKED_LITERAL = "UNBOOKED"
RAISE_TOLERANCE = D("0.005")


def raise_pins_from_env(env: Optional[Mapping[str, str]] = None
                        ) -> List[str]:
    """The raise pin that is set, as a list (empty when OFF)."""
    e = os.environ if env is None else env
    pin = str(e.get(RAISE_SHA_ENV) or "").strip().lower()
    raw = str(e.get(RAISE_ENV) or "").strip()
    return [pin] if pin and raw else []


def raise_evidence(entry: Mapping[str, Any]) -> Dict[str, Any]:
    """The venue-basis evidence of one market, from a `VBR.build` entry, and
    its sha256. The fill ids are hashed, never returned."""
    res = entry.get("result") or {}
    cmp_ = entry.get("comparison") or {}
    body = {"market": str(entry.get("market")),
            "venue_pnl": _s(cmp_.get("venue_pnl")),
            "yes_value": _s(res.get("yes_value")),
            "outcome_independent": bool(res.get("outcome_independent")),
            "fills": int(res.get("fills") or 0),
            "sells": int(res.get("sells") or 0),
            "fill_ids": sorted(str(x) for x in (res.get("fill_ids") or ()))}
    return {"sha256": _sha(SNAP.canonical_json(body)),
            "venue_usd": _s(cmp_.get("venue_pnl")),
            "fills": body["fills"], "sells": body["sells"]}


def _settled(entry: Mapping[str, Any], state: Mapping[str, Any],
             open_set: set, *, flat_matched_ok: bool = False) -> bool:
    """Settled: no longer held at the venue, and either the ledger retired
    it or the venue states the outcome (a resolution row or a 0/1 value). A
    matched pair whose result is outcome-independent is NOT settled on that
    alone -- except where the caller passes `flat_matched_ok` (only the
    owner-pinned UNBOOKED LOSS path does).

    WHY THAT EXCEPTION. The venue emits ACTIVITY_TYPE_POSITION_RESOLUTION
    only when the account carried a non-zero net position into resolution
    (analysis/l5/ACCT1_SETTLEMENT_EVIDENCE.md, 9 of 9 markets): a netted-flat
    book is never resolved on the account feed, so for it a resolution row
    (and a stated 0/1 value) is unreachable, and without this exception no
    UNBOOKED matched pair could ever be "settled" (live 2026-12-12: the whole
    pinned list refused APPLY_MARKET_NOT_SETTLED, venue_resolution ABSENT).
    For such a book the result is exact arithmetic, independent of the
    outcome. It counts as settled only when ALL hold: not held at the venue
    (open positions read), result complete and outcome-independent with
    equal UP/DOWN quantities, no venue resolution row at all (a row would be
    the venue saying the book was NOT flat), and VBR.build already admitted
    it past its UNBOOKED age gate."""
    m = str(entry.get("market"))
    if m in open_set:
        return False
    if _booked(state, m) is not None:
        return True
    res = entry.get("result") or {}
    if res.get("yes_value") in (D(0), D(1)):
        return True
    vr = (entry.get("venue_resolution") or {}).get("state")
    if vr not in (None, "ABSENT"):
        return True
    return bool(flat_matched_ok and vr == "ABSENT"
                and res.get("outcome_independent") is True
                and res.get("pnl") is not None
                and res.get("up_qty") is not None
                and res.get("up_qty") == res.get("dn_qty")
                and (entry.get("comparison") or {}).get("venue_pnl")
                is not None)


def apply_env_raises(journal: Journal, state: Mapping[str, Any], *,
                     now: dt.datetime,
                     open_markets: Iterable[str] = (),
                     open_markets_known: bool = True,
                     env: Optional[Mapping[str, str]] = None
                     ) -> Dict[str, Any]:
    """Append the owner-listed, hash-pinned RAISE corrections.

    All or nothing: any problem with any entry appends NOTHING and returns
    REFUSED with the reason (and, for evidence problems, the evidence sha256
    the journal does show, so a corrected list can be pinned). Idempotent:
    an id already in the chain is skipped. Never touches a reserve of an
    unsettled market (refused), and feeds trading authorisation only through
    the snapshot. Changes no limit or ceiling.

    Returns {"status": NOT_SET | DEFERRED | REFUSED | APPLIED, ...}; APPLIED
    lists every market's before/after figures.
    """
    e = os.environ if env is None else env
    raw = str(e.get(RAISE_ENV) or "").strip()
    pin = str(e.get(RAISE_SHA_ENV) or "").strip().lower()
    if not raw and not pin:
        return {"status": "NOT_SET"}

    def refuse(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict({"status": "REFUSED", "reason": reason}, **kw)

    if not raw or not pin:
        return refuse("RAISE_NEEDS_BOTH_LIST_AND_SHA256")
    try:
        entries = json.loads(raw)
    except (ValueError, TypeError):
        return refuse("RAISE_JSON_MALFORMED")
    if not isinstance(entries, list) or not entries \
            or not all(isinstance(x, dict) for x in entries):
        return refuse("RAISE_NOT_A_LIST_OF_ENTRIES")
    got = apply_list_sha256(entries)
    if got != pin:
        return refuse("RAISE_SHA256_MISMATCH", sha256=got)
    ids = [str(x.get("id") or "") for x in entries]
    mkts = [str(x.get("market") or "") for x in entries]
    if len(set(ids)) != len(ids):
        return refuse("RAISE_ID_REPEATED_IN_LIST")
    if len(set(mkts)) != len(mkts):
        return refuse("RAISE_MARKET_REPEATED_IN_LIST")
    for x in entries:
        missing = [k for k in RAISE_FIELDS if x.get(k) in (None, "", [])]
        if missing:
            return refuse("RAISE_FIELD_MISSING", id=x.get("id"),
                          fields=missing)
        fb, to = x.get("from_booked_usd"), x.get("to_venue_usd")
        if not isinstance(to, str) or CBA._d(to) is None or not (
                isinstance(fb, str) and (fb == UNBOOKED_LITERAL
                                         or CBA._d(fb) is not None)):
            return refuse("RAISE_AMOUNT_UNREADABLE", id=x.get("id"))
        if fb != UNBOOKED_LITERAL and CBA._d(to) <= CBA._d(fb):
            return refuse("RAISE_DOES_NOT_RAISE", id=x.get("id"),
                          market=x.get("market"))
        if VCA.parse_time(x.get("when_utc")) is None:
            return refuse("RAISE_WHEN_UNREADABLE", id=x.get("id"))
    if journal.corrupt is not None:
        return refuse("JOURNAL_CORRUPT")
    have = {c["id"] for c in journal.corrections}
    todo = [x for x in entries if str(x["id"]) not in have]
    skipped = [str(x["id"]) for x in entries if str(x["id"]) in have]
    if not todo:
        return {"status": "APPLIED", "appended": [], "skipped": skipped,
                "sha256": got}
    if not journal.cursor.get("full_pass_utc"):
        return {"status": "DEFERRED", "reason": "JOURNAL_NO_COMPLETE_PASS"}
    if not open_markets_known:
        return refuse("RAISE_OPEN_POSITIONS_UNKNOWN")
    open_set = {str(m) for m in open_markets}
    built = VBR.build(state, rows_by_market(journal.current()),
                      feed_complete=True, started_at=now)
    by_m: Dict[str, Mapping[str, Any]] = {}
    for b in built["entries"]:
        by_m.setdefault(str(b["market"]), b)
    live_results = {str(c.get("market")) for c in journal.corrections
                    if c["kind"] == RESULT}
    plan: List[Dict[str, Any]] = []
    for x in todo:
        m, cid = str(x["market"]), str(x["id"])
        if m in live_results:
            return refuse("RAISE_MARKET_ALREADY_HAS_RESULT", id=cid, market=m)
        b = by_m.get(m)
        if b is None or (b.get("comparison") or {}).get("difference") is None:
            return refuse("RAISE_MARKET_NOT_VENUE_VERIFIED", id=cid, market=m)
        if not _settled(b, state, open_set):
            return refuse("RAISE_MARKET_NOT_SETTLED", id=cid, market=m)
        ev = raise_evidence(b)
        if ev["sha256"] != str(x["evidence_sha256"]).strip().lower():
            return refuse("RAISE_EVIDENCE_SHA256_MISMATCH", id=cid, market=m,
                          evidence_sha256=ev["sha256"],
                          venue_usd=ev["venue_usd"])
        venue = CBA._d(ev["venue_usd"])
        target = CBA._d(x["to_venue_usd"])
        if venue is None or abs(venue - target) > RAISE_TOLERANCE:
            return refuse("RAISE_VENUE_DOES_NOT_MATCH_TARGET", id=cid,
                          market=m, venue_usd=ev["venue_usd"],
                          to_venue_usd=str(target))
        booked = _booked(state, m)
        fb = x["from_booked_usd"]
        if fb == UNBOOKED_LITERAL:
            if booked is not None:
                return refuse("RAISE_FROM_BOOKED_MISMATCH", id=cid, market=m,
                              booked_usd=str(booked), from_booked_usd=fb)
            base = D(0)
        else:
            if booked is None or abs(booked - CBA._d(fb)) > RAISE_TOLERANCE:
                return refuse("RAISE_FROM_BOOKED_MISMATCH", id=cid, market=m,
                              booked_usd=_s(booked), from_booked_usd=fb)
            base = booked
        if target <= base:
            return refuse("RAISE_DOES_NOT_RAISE", id=cid, market=m)
        plan.append({"x": x, "market": m, "booked": booked,
                     "venue": venue, "target": target, "ev": ev})
    appended: List[Dict[str, Any]] = []
    for p in plan:
        x = p["x"]
        out = journal.append_correction({
            "id": str(x["id"]), "kind": RESULT, "market": p["market"],
            "result_usd": str(p["target"]), "who": str(x["who"]),
            "why": str(x["why"]), "when_utc": str(x["when_utc"]),
            "evidence": ["owner raise list sha256 %s" % got,
                         "venue-basis evidence sha256 %s" % p["ev"]["sha256"],
                         "journal complete pass %s"
                         % journal.cursor.get("full_pass_utc")],
            "raise_list_sha256": got,
            "from_booked_usd": str(x["from_booked_usd"]),
            "evidence_sha256": p["ev"]["sha256"]})
        appended.append({
            "id": out["id"], "market": p["market"],
            "booked_before_usd": _s(p["booked"]),
            "result_after_usd": str(p["target"]),
            "venue_usd": str(p["venue"]),
            "delta_usd": str(p["target"] - (p["booked"] or D(0)))})
    return {"status": "APPLIED", "appended": [a["id"] for a in appended],
            "before_after": appended, "skipped": skipped, "sha256": got,
            "corrections_head": journal.corrections_head}


# ------------------------- owner-pinned SETTLEMENT EVIDENCE path (boot)

#: DEFAULT OFF. For markets the journal reserves at their worst case
#: (SETTLEMENT_UNKNOWN_WORST_CASE: fills readable, outcome unknown to the
#: account feed). A JSON list of owner-listed (slug -> winning outcome)
#: entries and the sha256 of its canonical JSON, the same pin as the
#: RAISE path. Each entry also states the venue's public market status
#: (only MARKET_STATUS_RESOLVED is accepted), the exact result the owner
#: computed from the held quantities, and the sha256 of the journal's
#: holdings evidence for that market. The exact value
#:   up_qty * v + dn_qty * (1 - v) - cost - fees     (v = 1 if YES won)
#: is then appended as a RESULT that replaces the worst-case reserve. It can
#: lower the figure (counts at once, as any lowering) or release a reserve
#: (counts only while the same pin stays set). The publisher does NOT fetch
#: the venue's public market endpoint: the outcome and status are the
#: owner's, pinned by hash, and any resolution row the journal holds must
#: agree with them.
SETTLE_ENV = "L5_ACCOUNT_SETTLEMENT_EVIDENCE"
SETTLE_SHA_ENV = "L5_ACCOUNT_SETTLEMENT_EVIDENCE_SHA256"
SETTLE_FIELDS = ("id", "market", "winning_outcome", "venue_status",
                 "result_usd", "evidence_sha256", "who", "why", "when_utc")
SETTLE_RESOLVED_STATUS = "MARKET_STATUS_RESOLVED"
#: owner wording -> the YES settlement value
SETTLE_OUTCOMES = {"YES": D(1), "UP": D(1), "NO": D(0), "DOWN": D(0)}
SETTLE_TOLERANCE = D("0.005")


def settlement_pins_from_env(env: Optional[Mapping[str, str]] = None
                             ) -> List[str]:
    """The settlement-evidence pin that is set, as a list (empty when
    OFF)."""
    e = os.environ if env is None else env
    pin = str(e.get(SETTLE_SHA_ENV) or "").strip().lower()
    raw = str(e.get(SETTLE_ENV) or "").strip()
    return [pin] if pin and raw else []


def approval_pins_from_env(env: Optional[Mapping[str, str]] = None
                           ) -> List[str]:
    """Every owner pin under which an appended RESULT counts as approved."""
    return (raise_pins_from_env(env) + settlement_pins_from_env(env)
            + transfer_classify_pins_from_env(env))


def settlement_evidence(entry: Mapping[str, Any]) -> Dict[str, Any]:
    """The journal's holdings evidence of one market, from a `VBR.build`
    entry, and its sha256. Fill ids are hashed, never returned."""
    res = entry.get("result") or {}
    body = {"market": str(entry.get("market")),
            "up_qty": _s(res.get("up_qty")), "dn_qty": _s(res.get("dn_qty")),
            "cost": _s(res.get("cost")), "fees": _s(res.get("fees")),
            "fills": int(res.get("fills") or 0),
            "sells": int(res.get("sells") or 0),
            "fill_ids": sorted(str(x) for x in (res.get("fill_ids") or ()))}
    return {"sha256": _sha(SNAP.canonical_json(body)),
            "held": {k: body[k] for k in ("up_qty", "dn_qty", "cost",
                                          "fees")}}


def apply_env_settlements(journal: Journal, state: Mapping[str, Any], *,
                          now: dt.datetime,
                          open_markets: Iterable[str] = (),
                          open_markets_known: bool = True,
                          env: Optional[Mapping[str, str]] = None
                          ) -> Dict[str, Any]:
    """Append owner-pinned settlement results for worst-case markets.

    All or nothing, idempotent by id, like the RAISE path. Refuses on: either
    variable missing, hash mismatch, malformed list, repeated id/market,
    unknown outcome word, status other than MARKET_STATUS_RESOLVED, journal
    corrupt, open positions unknown, market still held, market not a
    SETTLEMENT_VALUE_UNKNOWN worst case (with no sells), market already has
    a RESULT, holdings evidence sha256 mismatch (the refusal returns the
    sha, the held quantities and the exact result the journal computes), a
    venue resolution row in the journal that names a different outcome, or
    `result_usd` not within SETTLE_TOLERANCE of the exact value.
    """
    e = os.environ if env is None else env
    raw = str(e.get(SETTLE_ENV) or "").strip()
    pin = str(e.get(SETTLE_SHA_ENV) or "").strip().lower()
    if not raw and not pin:
        return {"status": "NOT_SET"}

    def refuse(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict({"status": "REFUSED", "reason": reason}, **kw)

    if not raw or not pin:
        return refuse("SETTLE_NEEDS_BOTH_LIST_AND_SHA256")
    try:
        entries = json.loads(raw)
    except (ValueError, TypeError):
        return refuse("SETTLE_JSON_MALFORMED")
    if not isinstance(entries, list) or not entries \
            or not all(isinstance(x, dict) for x in entries):
        return refuse("SETTLE_NOT_A_LIST_OF_ENTRIES")
    got = apply_list_sha256(entries)
    if got != pin:
        return refuse("SETTLE_SHA256_MISMATCH", sha256=got)
    ids = [str(x.get("id") or "") for x in entries]
    mkts = [str(x.get("market") or "") for x in entries]
    if len(set(ids)) != len(ids):
        return refuse("SETTLE_ID_REPEATED_IN_LIST")
    if len(set(mkts)) != len(mkts):
        return refuse("SETTLE_MARKET_REPEATED_IN_LIST")
    for x in entries:
        missing = [k for k in SETTLE_FIELDS if x.get(k) in (None, "", [])]
        if missing:
            return refuse("SETTLE_FIELD_MISSING", id=x.get("id"),
                          fields=missing)
        if str(x["winning_outcome"]).strip().upper() not in SETTLE_OUTCOMES:
            return refuse("SETTLE_OUTCOME_UNREADABLE", id=x.get("id"))
        if str(x["venue_status"]).strip() != SETTLE_RESOLVED_STATUS:
            return refuse("SETTLE_MARKET_NOT_RESOLVED", id=x.get("id"))
        if not isinstance(x["result_usd"], str) \
                or CBA._d(x["result_usd"]) is None:
            return refuse("SETTLE_RESULT_UNREADABLE", id=x.get("id"))
        if VCA.parse_time(x.get("when_utc")) is None:
            return refuse("SETTLE_WHEN_UNREADABLE", id=x.get("id"))
    if journal.corrupt is not None:
        return refuse("JOURNAL_CORRUPT")
    have = {c["id"] for c in journal.corrections}
    todo = [x for x in entries if str(x["id"]) not in have]
    skipped = [str(x["id"]) for x in entries if str(x["id"]) in have]
    if not todo:
        return {"status": "APPLIED", "appended": [], "skipped": skipped,
                "sha256": got}
    if not journal.cursor.get("full_pass_utc"):
        return {"status": "DEFERRED", "reason": "JOURNAL_NO_COMPLETE_PASS"}
    if not open_markets_known:
        return refuse("SETTLE_OPEN_POSITIONS_UNKNOWN")
    open_set = {str(m) for m in open_markets}
    by_market = rows_by_market(journal.current())
    built = VBR.build(state, by_market, feed_complete=True, started_at=now)
    by_m: Dict[str, Mapping[str, Any]] = {}
    for b in built["entries"]:
        by_m.setdefault(str(b["market"]), b)
    live_results = {str(c.get("market")) for c in journal.corrections
                    if c["kind"] == RESULT}
    plan: List[Dict[str, Any]] = []
    for x in todo:
        m, cid = str(x["market"]), str(x["id"])
        if m in live_results:
            return refuse("SETTLE_MARKET_ALREADY_HAS_RESULT", id=cid,
                          market=m)
        if m in open_set:
            return refuse("SETTLE_MARKET_STILL_HELD", id=cid, market=m)
        b = by_m.get(m)
        if b is None:
            return refuse("SETTLE_MARKET_NOT_IN_SCOPE", id=cid, market=m)
        res = b.get("result") or {}
        reasons = set(res.get("incomplete_reasons") or ())
        if b.get("venue_unreadable_reason"):
            reasons.add(str(b["venue_unreadable_reason"]))
        if (b.get("comparison") or {}).get("class") != VB.VENUE_INCOMPLETE \
                or reasons != {"SETTLEMENT_VALUE_UNKNOWN"} \
                or res.get("sells") \
                or any(res.get(k) is None
                       for k in ("up_qty", "dn_qty", "cost", "fees")):
            return refuse("SETTLE_MARKET_NOT_SETTLEMENT_UNKNOWN", id=cid,
                          market=m)
        v = SETTLE_OUTCOMES[str(x["winning_outcome"]).strip().upper()]
        exact = (res["up_qty"] * v + res["dn_qty"] * (D(1) - v)
                 - res["cost"] - res["fees"])
        ev = settlement_evidence(b)
        if ev["sha256"] != str(x["evidence_sha256"]).strip().lower():
            return refuse("SETTLE_EVIDENCE_SHA256_MISMATCH", id=cid, market=m,
                          evidence_sha256=ev["sha256"], held=ev["held"],
                          exact_result_usd=str(exact))
        #: the account feed's own resolution rows, where they name an
        #: outcome, must agree with the owner's
        rows = list(by_market.get(m) or ())
        fills, _bad = VBR.normalise(rows, m)
        vv = VBR.venue_yes_value(rows, fills, feed_complete=True)
        stated: List[D] = []
        for r in rows:
            if VBR._kind(r) in VBR.RESOLUTION_KINDS:
                dg_: List[str] = []
                st_, bad_ = VBR._stated_outcome(CBA._payload(r), dg_)
                if bad_:
                    #: unconditional, one line per refusal: public slug plus
                    #: key paths, classes and types only (no values, no ids)
                    print("L5_SETTLE_VENUE_ROW_UNREADABLE_DIAG market=%s %s"
                          % (m, ",".join(dg_)[:500]), flush=True)
                    return refuse("SETTLE_VENUE_ROW_UNREADABLE", id=cid,
                                  market=m)
                stated.extend(st_)
        if (vv["value"] is not None and vv["value"] != v) \
                or any(s_ != v for s_ in stated):
            return refuse("SETTLE_OUTCOME_DISAGREES_WITH_VENUE_ROW", id=cid,
                          market=m)
        target = CBA._d(x["result_usd"])
        if abs(target - exact) > SETTLE_TOLERANCE:
            return refuse("SETTLE_RESULT_DOES_NOT_MATCH_HOLDINGS", id=cid,
                          market=m, exact_result_usd=str(exact),
                          result_usd=str(target))
        plan.append({"x": x, "market": m, "exact": exact, "ev": ev,
                     "booked": _booked(state, m), "v": v})
    appended: List[Dict[str, Any]] = []
    for p in plan:
        x = p["x"]
        out = journal.append_correction({
            "id": str(x["id"]), "kind": RESULT, "market": p["market"],
            "result_usd": str(p["exact"]), "who": str(x["who"]),
            "why": str(x["why"]), "when_utc": str(x["when_utc"]),
            "evidence": ["owner settlement list sha256 %s" % got,
                         "venue status %s, winner %s (owner-listed)"
                         % (SETTLE_RESOLVED_STATUS,
                            str(x["winning_outcome"]).strip().upper()),
                         "holdings evidence sha256 %s" % p["ev"]["sha256"],
                         "journal complete pass %s"
                         % journal.cursor.get("full_pass_utc")],
            "settlement_list_sha256": got,
            "winning_outcome": str(x["winning_outcome"]).strip().upper(),
            "evidence_sha256": p["ev"]["sha256"]})
        appended.append({
            "id": out["id"], "market": p["market"],
            "booked_before_usd": _s(p["booked"]),
            "result_after_usd": str(p["exact"]), "held": p["ev"]["held"],
            "delta_usd": str(p["exact"] - (p["booked"] or D(0)))})
    return {"status": "APPLIED", "appended": [a["id"] for a in appended],
            "before_after": appended, "skipped": skipped, "sha256": got,
            "corrections_head": journal.corrections_head}


def cash_unreadable_detail(rec: Mapping[str, Any]) -> Dict[str, Any]:
    """For the snapshot log line: the slug (never an id) of the market that
    keeps the cash identity unevaluated, and why its rows were refused."""
    cash = rec.get("cash") if isinstance(rec, Mapping) else None
    if not isinstance(cash, Mapping) or cash.get("evaluated") \
            or not cash.get("market"):
        return {}
    out = {"cash_unevaluated_market": str(cash["market"])}
    if cash.get("sale_reason"):
        out["cash_unevaluated_sale_reason"] = str(cash["sale_reason"])
    return out


def order_holds(state: Mapping[str, Any]) -> Optional[D]:
    """Dollars the venue holds against resting buys this ledger knows of
    (its own and adopted ones). None when a row cannot be read."""
    total = D(0)
    for row in (state.get("live_orders") or {}).values():
        if not isinstance(row, Mapping):
            return None
        px = CBA._d(row.get("price", row.get("px")))
        qty = CBA._d(row.get("leaves", row.get("remaining", row.get("qty"))))
        if px is None or qty is None:
            return None
        total += px * qty
    return total


def journal_dir(store: Any, env: Optional[Mapping[str, str]] = None
                ) -> Optional[str]:
    """Where the journal lives: `L5_ACCOUNT_JOURNAL_DIR`, else a directory
    beside the ledger file on the same volume."""
    e = os.environ if env is None else env
    d = str(e.get(DIR_ENV) or "").strip()
    if d:
        return d
    path = str(getattr(store, "path", "") or "").strip()
    return os.path.join(os.path.dirname(path) or ".", "account_journal") \
        if path else None


def unavailable(reason: str) -> Dict[str, Any]:
    """What is published when the snapshot cannot be built. It carries no
    hash, so every reader refuses it."""
    return {SNAP.BLOCK_KEY: {"schema": SNAP.SCHEMA, "unavailable": reason}}


def lines(runner: Any) -> Dict[str, Any]:
    """The added key for the account-risk record: {} when OFF (the record
    is then exactly what it was), else the last sealed snapshot. Reads only;
    never raises."""
    try:
        if mode() != MODE_PUBLISH:
            return {}
        pub = getattr(runner, "_account_journal", None)
        if pub is None or pub.last is None:
            return unavailable("NOT_BUILT_YET" if pub is None
                               or pub.last_error is None else pub.last_error)
        return {SNAP.BLOCK_KEY: pub.last}
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return unavailable("LINES_FAILED:%s" % type(exc).__name__)


#: the snapshot is rebuilt on the tick no more often than this
REBUILD_S = 5.0


def step(runner: Any, now: float, *, emit: Any = None,
         wall: Optional[dt.datetime] = None) -> None:
    """One tick: read a little of the feed, then rebuild the snapshot from
    the figures the account-risk record already holds. OFF unless the mode
    is PUBLISH. Calls no writing method of the store."""
    if mode() != MODE_PUBLISH:
        return
    pub = getattr(runner, "_account_journal", None)
    if pub is None:
        d = journal_dir(runner.store)
        if not d:
            return
        pub = Publisher(d)
        runner._account_journal = pub
    if pub.ingest.on_pass_start is None and \
            callable(getattr(runner, "refresh_available_cash", None)):
        def _cash_for_pass(m: float, _r: Any = runner) -> None:
            _r.refresh_available_cash(getattr(_r, "transport", None), m,
                                      force=True)
        pub.ingest.on_pass_start = _cash_for_pass
    #: OFF unless MISMATCH_REFRESH_ENV is set: then a standing position
    #: mismatch pulls the next short pass forward (None restores 120 s)
    pub.ingest.incremental_s = (
        mismatch_refresh_s()
        if getattr(pub, "_mismatch_since", None) is not None else None)
    out = pub.ingest.step(pub.journal, getattr(runner, "transport", None),
                          float(now))
    if emit is not None and ("pass" in out or "walk_failed" in out):
        emit("L5_ACCOUNT_JOURNAL", out)
    if emit is not None and isinstance(out.get("pass"), Mapping) \
            and out["pass"].get("complete"):
        try:
            #: the exact list a booking would be, once per completed pass
            d = correction_diff(
                runner.store.state, pub.journal,
                now=wall or dt.datetime.now(dt.timezone.utc))
            rows = d.pop("rows")
            emit("L5_ACCOUNT_JOURNAL_CORRECTION_DIFF", d)
            for i in range(0, len(rows), DIFF_ROWS_PER_LINE):
                emit("L5_ACCOUNT_JOURNAL_CORRECTION_DIFF_ROWS", {
                    "sha256": d["sha256"], "from": i,
                    "rows": rows[i:i + DIFF_ROWS_PER_LINE]})
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            emit("L5_ACCOUNT_JOURNAL_CORRECTION_DIFF",
                 {"error": type(exc).__name__})
    try:
        held = list(runner.store.positions_by_market().keys())
        open_known = True
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        held, open_known = [], False
    if not getattr(pub, "_apply_done", False):
        try:
            res = apply_env_corrections(
                pub.journal, runner.store.state,
                now=wall or dt.datetime.now(dt.timezone.utc),
                open_markets=held, open_markets_known=open_known)
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            res = {"status": "REFUSED",
                   "reason": "APPLY_FAILED:%s" % type(exc).__name__}
        st_ = res["status"]
        if st_ != "DEFERRED":
            pub._apply_done = True
        if emit is not None and st_ in ("APPLIED", "REFUSED"):
            emit("L5_ACCOUNT_CORRECTION_APPLIED" if st_ == "APPLIED"
                 else "L5_ACCOUNT_CORRECTION_REFUSED", res)
    if not getattr(pub, "_raise_done", False):
        try:
            rres = apply_env_raises(
                pub.journal, runner.store.state,
                now=wall or dt.datetime.now(dt.timezone.utc),
                open_markets=held, open_markets_known=open_known)
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            rres = {"status": "REFUSED",
                    "reason": "RAISE_FAILED:%s" % type(exc).__name__}
        if rres["status"] != "DEFERRED":
            pub._raise_done = True
        if emit is not None and rres["status"] in ("APPLIED", "REFUSED"):
            emit("L5_ACCOUNT_CORRECTION_RAISE_APPLIED"
                 if rres["status"] == "APPLIED"
                 else "L5_ACCOUNT_CORRECTION_RAISE_REFUSED", rres)
    if not getattr(pub, "_settle_done", False):
        try:
            sres = apply_env_settlements(
                pub.journal, runner.store.state,
                now=wall or dt.datetime.now(dt.timezone.utc),
                open_markets=held, open_markets_known=open_known)
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            sres = {"status": "REFUSED",
                    "reason": "SETTLE_FAILED:%s" % type(exc).__name__}
        if sres["status"] != "DEFERRED":
            pub._settle_done = True
        if emit is not None and sres["status"] in ("APPLIED", "REFUSED"):
            emit("L5_ACCOUNT_SETTLEMENT_EVIDENCE_APPLIED"
                 if sres["status"] == "APPLIED"
                 else "L5_ACCOUNT_SETTLEMENT_EVIDENCE_REFUSED", sres)
    if not getattr(pub, "_tclass_done", False):
        try:
            tres = apply_env_transfer_classify(
                pub.journal, now=wall or dt.datetime.now(dt.timezone.utc))
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            tres = {"status": "REFUSED",
                    "reason": "TRANSFER_CLASSIFY_FAILED:%s"
                    % type(exc).__name__}
        if tres["status"] != "DEFERRED":
            pub._tclass_done = True
        if emit is not None and tres["status"] in ("APPLIED", "REFUSED"):
            emit("L5_ACCOUNT_TRANSFER_CLASSIFY_APPLIED"
                 if tres["status"] == "APPLIED"
                 else "L5_ACCOUNT_TRANSFER_CLASSIFY_REFUSED", tres)
    if now - getattr(pub, "_rebuilt_at", -1e18) < REBUILD_S:
        return
    pub._rebuilt_at = now
    try:
        base = runner.account_risk_line()
        st = runner.store.state
        try:
            positions = {m: {k: str(v) for k, v in legs.items()}
                         for m, legs in
                         runner.store.positions_by_market().items()}
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            positions = None
        unres = base.get("unresolved_cost_basis")
        cash_t = getattr(runner, "available_cash_t", None)
        snap = pub.rebuild(
            mono=float(now), now=wall or dt.datetime.now(dt.timezone.utc),
            state=st, lifetime_booked=base.get("lifetime_realized_usd"),
            utc_day=base.get("utc_day"),
            utc_day_realized=base.get("utc_day_realized_usd"),
            ceiling=base.get("cumulative_loss_ceiling_usd"),
            daily_halt=base.get("daily_halt_usd"),
            portfolio_drawdown=base.get("portfolio_drawdown"),
            equity_baseline=base.get("equity_baseline"),
            closing_cash=getattr(runner, "available_cash_usd", None),
            cash_age_s=(None if cash_t is None
                        else round(float(now) - cash_t, 1)),
            order_holds=order_holds(st), venue_positions=positions,
            lane_shares=LA.current_shares(runner, float(now)),
            ledger_unresolved=(None if not isinstance(unres, Mapping)
                               else unres.get("count")))
        pub.last_error = None
        key = (snap["reconciliation"]["status"],
               snap["headroom"].get("new_exposure_usd"),
               snap["reserve"]["unresolved_usd"])
        uv = getattr(pub, "last_uvc", None)
        if emit is not None and uv is not None and \
                uv != getattr(pub, "_uvc_emitted", None):
            pub._uvc_emitted = uv
            emit("L5_ACCOUNT_UNEXPLAINED_CREDIT_" + uv["status"],
                 {k: uv.get(k) for k in ("status", "reason", "amount_usd",
                                         "residual_usd", "gap_usd")})
        if emit is not None and key != getattr(pub, "_emitted", None):
            pub._emitted = key
            emit("L5_ACCOUNT_SNAPSHOT", {
                k: snap[k] for k in (
                    "schema", "sequence", "as_of_utc", "trading", "reserve",
                    "conservative", "headroom", "content_sha256")}
                | {"reconciliation": dict({
                    k: snap["reconciliation"][k]
                    for k in ("status", "reasons", "alerts")},
                    **cash_unreadable_detail(snap["reconciliation"]))})
            ml = getattr(pub, "last_ledger", None)
            if ml is not None:
                for ln in reserve_log_lines(ml):
                    emit("L5_ACCOUNT_RESERVE_ITEMS",
                         dict(ln, sequence=snap["sequence"]))
            rw = getattr(pub, "last_reward", None)
            if rw is not None:
                emit("L5_ACCOUNT_REWARD_ATTRIBUTION",
                     dict(rw, sequence=snap["sequence"]))
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        #: a snapshot that cannot be built is withdrawn, not left standing
        pub.last = None
        pub.last_error = "BUILD_FAILED:%s" % type(exc).__name__


# ------------------------ owner-pinned VENUE TRANSFER CLASSIFY path (boot)

#: DEFAULT OFF. A JSON list of owner-listed classifications of single venue
#: TRANSFER cash rows and the sha256 of its canonical JSON (the same pin as
#: the RAISE / SETTLEMENT paths: `SNAP.canonical_json`, sorted keys,
#: compact separators, ASCII). Each entry is
#:     {"date": "YYYY-MM-DD" (UTC day), "amount_usd": "<exact>",
#:      "class": "GOODWILL_VENUE_CREDIT"}
#: and must match EXACTLY ONE positive TRANSFER row in the journal on that
#: UTC day with that exact amount (Decimal equality). It is then appended to
#: the corrections chain as an ordinary CLASSIFY (event_key -> category
#: GOODWILL), which counts only while the same pin stays set: unsetting the
#: variable withdraws it. A classified row leaves the TRANSFER category, so
#: it leaves the reward/transfer attribution residual and can never be a
#: confirmed reward; it is not trading P&L, not a rebate, raises no realized
#: figure and changes no limit. It stays an external cash row, so the cash
#: identity and the equity-baseline-net-of-flows path (which subtract every
#: cash row whatever its category) are unchanged.
TRANSFER_CLASSIFY_ENV = "L5_ACCOUNT_TRANSFER_CLASSIFY"
TRANSFER_CLASSIFY_SHA_ENV = "L5_ACCOUNT_TRANSFER_CLASSIFY_SHA256"
TRANSFER_CLASSIFY_FIELDS = ("date", "amount_usd", "class")
TRANSFER_CLASSES = {GOODWILL: GOODWILL}


def transfer_classify_pins_from_env(env: Optional[Mapping[str, str]] = None
                                    ) -> List[str]:
    """The transfer-classify pin that is set, as a list (empty when OFF)."""
    e = os.environ if env is None else env
    pin = str(e.get(TRANSFER_CLASSIFY_SHA_ENV) or "").strip().lower()
    raw = str(e.get(TRANSFER_CLASSIFY_ENV) or "").strip()
    return [pin] if pin and raw else []


def transfer_classify_id(x: Mapping[str, Any]) -> str:
    return "tclass-%s-%s-%s" % (x["class"], x["date"],
                                D(str(x["amount_usd"])))


def apply_env_transfer_classify(journal: Journal, *, now: dt.datetime,
                                env: Optional[Mapping[str, str]] = None
                                ) -> Dict[str, Any]:
    """Append the owner-listed, hash-pinned transfer classifications.

    All or nothing, idempotent (an entry whose id, or whose matched row,
    is already classified is skipped). Refuses on: either variable missing,
    malformed JSON, not a list, sha256 mismatch, a missing field, an
    unreadable date or amount, an unknown class, a repeated entry, a corrupt
    journal, or a match count other than one. The result names date,
    amount, class and match result only: never a key, id or wallet.
    """
    e = os.environ if env is None else env
    raw = str(e.get(TRANSFER_CLASSIFY_ENV) or "").strip()
    pin = str(e.get(TRANSFER_CLASSIFY_SHA_ENV) or "").strip().lower()
    if not raw and not pin:
        return {"status": "NOT_SET"}

    def refuse(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict({"status": "REFUSED", "reason": reason}, **kw)

    if not raw or not pin:
        return refuse("TRANSFER_CLASSIFY_NEEDS_BOTH_LIST_AND_SHA256")
    try:
        entries = json.loads(raw)
    except (ValueError, TypeError):
        return refuse("TRANSFER_CLASSIFY_JSON_MALFORMED")
    if not isinstance(entries, list) or not entries \
            or not all(isinstance(x, dict) for x in entries):
        return refuse("TRANSFER_CLASSIFY_NOT_A_LIST_OF_ENTRIES")
    got = apply_list_sha256(entries)
    if got != pin:
        return refuse("TRANSFER_CLASSIFY_SHA256_MISMATCH", sha256=got)
    for x in entries:
        missing = [k for k in TRANSFER_CLASSIFY_FIELDS
                   if x.get(k) in (None, "")]
        if missing:
            return refuse("TRANSFER_CLASSIFY_FIELD_MISSING", fields=missing)
        if x["class"] not in TRANSFER_CLASSES:
            return refuse("TRANSFER_CLASSIFY_UNKNOWN_CLASS",
                          **{"class": str(x["class"])})
        try:
            dt.date.fromisoformat(str(x["date"]))
            ok_date = len(str(x["date"])) == 10
        except ValueError:
            ok_date = False
        amt = CBA._d(x["amount_usd"]) if isinstance(
            x["amount_usd"], str) else None
        if not ok_date or amt is None or amt <= 0:
            return refuse("TRANSFER_CLASSIFY_DATE_OR_AMOUNT_UNREADABLE",
                          date=str(x["date"]), amount=str(x["amount_usd"]))
    ids = [transfer_classify_id(x) for x in entries]
    if len(set(ids)) != len(ids):
        return refuse("TRANSFER_CLASSIFY_ENTRY_REPEATED")
    if journal.corrupt is not None:
        return refuse("JOURNAL_CORRUPT")
    if not journal.cursor.get("full_pass_utc"):
        return {"status": "DEFERRED", "reason": "JOURNAL_NO_COMPLETE_PASS"}
    have = {c["id"] for c in journal.corrections}
    classified = {str(c.get("event_key")) for c in journal.corrections
                  if c["kind"] == CLASSIFY and c.get("event_key")}
    rows = [ev for ev in journal.current()
            if ev.get("kind") in (CASH, UNKNOWN)
            and ev.get("category") == TRANSFER
            and ev.get("counted", True)]
    plan: List[Tuple[Mapping[str, Any], str, str]] = []
    matches: List[Dict[str, Any]] = []
    for x, cid in zip(entries, ids):
        amt = D(str(x["amount_usd"]))
        hits = [ev for ev in rows
                if str(ev.get("time") or "")[:10] == str(x["date"])
                and CBA._d(ev.get("cash_usd")) == amt]
        m = {"date": str(x["date"]), "amount": str(amt),
             "class": str(x["class"]),
             "match": ("MATCHED" if len(hits) == 1 else
                       "NO_MATCH" if not hits else "MULTIPLE_MATCH:%d"
                       % len(hits))}
        matches.append(m)
        if len(hits) != 1:
            return refuse("TRANSFER_CLASSIFY_" + m["match"].split(":")[0],
                          matches=matches)
        key = str(hits[0]["key"])
        if cid in have or key in classified:
            m["match"] = "MATCHED_ALREADY_CLASSIFIED"
            continue
        plan.append((x, cid, key))
    for x, cid, key in plan:
        journal.append_correction({
            "id": cid, "kind": CLASSIFY, "event_key": key,
            "category": TRANSFER_CLASSES[str(x["class"])],
            "who": "owner (pinned transfer classify list)",
            "why": "owner-classified venue transfer: %s" % x["class"],
            "when_utc": _iso(now),
            "evidence": ["owner transfer classify list sha256 %s" % got,
                         "single TRANSFER row on %s of exactly %s"
                         % (x["date"], D(str(x["amount_usd"]))),
                         "journal complete pass %s"
                         % journal.cursor.get("full_pass_utc")],
            "transfer_classify_sha256": got})
    return {"status": "APPLIED", "appended": len(plan), "matches": matches,
            "sha256": got}


# ---------------------- reward <-> transfer AGGREGATE matcher (report-first)

#: DEFAULT OFF. "REPORT": the snapshot carries `reward_aggregate`, a
#: date-window match of positive TRANSFER rows against PAID earnings, and
#: nothing else changes. "CLEAR": the same, and REWARD_TRANSFER_ATTRIBUTION_
#: OPEN is not raised when |residual| <= AGG_TOLERANCE_USD. Any other value
#: is OFF. The venue pays many PAID rows as one later transfer, so the
#: one-to-one amount matcher cannot close; this one compares sums:
#:   attributed = PAID rows dated (UTC day) strictly BEFORE the latest
#:                positive TRANSFER's UTC day
#:   residual   = sum(positive TRANSFER rows) - attributed
#: PAID rows dated on/after that day are reported as not yet cashed.
REWARD_AGGREGATE_ENV = "L5_ACCOUNT_REWARD_AGGREGATE_MATCH"
AGG_REPORT, AGG_CLEAR = "REPORT", "CLEAR"
AGG_TOLERANCE_USD = D("0.01")


def reward_aggregate_match(events: Iterable[Mapping[str, Any]],
                           flows: Mapping[str, Any]) -> Dict[str, Any]:
    paid: List[Tuple[str, D]] = []
    undated_paid = 0
    for e in events:
        if e.get("kind") != EARNING or \
                e.get("status") not in CREDITED_REWARD_STATUSES:
            continue
        row = e.get("row") if isinstance(e.get("row"), Mapping) else {}
        amt = CBA._d(e.get("amount_usd"))
        day = str(e.get("time") or row.get("date") or "")[:10]
        if amt is None or len(day) != 10:
            undated_paid += 1
            continue
        paid.append((day, amt))
    tr = [r for r in flows.get("rows") or ()
          if r.get("category") == TRANSFER and r.get("usd") is not None
          and r["usd"] > 0]
    days = [str(r.get("time") or "")[:10] for r in tr]
    total = sum((r["usd"] for r in tr), D(0))
    last = max(days) if days else None
    before = sum((a for d, a in paid if last is not None and d < last), D(0))
    after = sum((a for d, a in paid if last is None or d >= last), D(0))
    residual = total - before
    ok = (undated_paid == 0 and all(len(d) == 10 for d in days)
          and abs(residual) <= AGG_TOLERANCE_USD)
    return {"report_only_unless_clear": True,
            "transfers_in_usd": str(total), "transfer_rows": len(tr),
            "latest_transfer_day": last,
            "paid_before_latest_transfer_usd": str(before),
            "paid_not_yet_cashed_usd": str(after),
            "undated_paid_rows": undated_paid,
            "residual_usd": str(residual),
            "tolerance_usd": str(AGG_TOLERANCE_USD),
            "within_tolerance": ok}


# ------------- owner-pinned UNEXPLAINED VENUE CREDIT (per snapshot, fail closed)

#: DEFAULT OFF. A JSON list of exactly one entry
#:   {"amount_usd": "0.82", "class": "UNEXPLAINED_VENUE_CREDIT",
#:    "basis": "TRANSFERS_MINUS_PAID_RESIDUAL", "as_of": "..."}
#: and the sha256 of its canonical JSON. Re-checked on EVERY snapshot:
#: accepted only while the positive TRANSFER cash rows exceed the PAID
#: earnings by exactly amount_usd (both the attribution gap and the
#: aggregate matcher's residual, within UNEXPLAINED_TOLERANCE_USD), the
#: residual is a credit, and the cash identity closes on its own. Then the
#: attribution alert is not raised for that amount and the amount is
#: reported; nothing else moves (no realized, reward, incentive,
#: conservative or headroom figure reads it). Any change refuses.
UNEXPLAINED_CREDIT_ENV = "L5_ACCOUNT_UNEXPLAINED_CREDIT"
UNEXPLAINED_CREDIT_SHA_ENV = "L5_ACCOUNT_UNEXPLAINED_CREDIT_SHA256"
UNEXPLAINED_CLASS = "UNEXPLAINED_VENUE_CREDIT"
UNEXPLAINED_BASIS = "TRANSFERS_MINUS_PAID_RESIDUAL"
UNEXPLAINED_FIELDS = ("amount_usd", "class", "basis", "as_of")
UNEXPLAINED_TOLERANCE_USD = D("0.005")


def unexplained_credit_from_env(env: Optional[Mapping[str, str]] = None
                                ) -> Optional[Tuple[str, str]]:
    e = os.environ if env is None else env
    raw = str(e.get(UNEXPLAINED_CREDIT_ENV) or "").strip()
    pin = str(e.get(UNEXPLAINED_CREDIT_SHA_ENV) or "").strip().lower()
    return None if not raw and not pin else (raw, pin)


def evaluate_unexplained_credit(cfg: Any, *, events: Iterable[Mapping[str, Any]],
                                flows: Mapping[str, Any], gap: Any,
                                cash: Mapping[str, Any],
                                equity_baseline: Any = None
                                ) -> Dict[str, Any]:
    def refuse(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict({"status": "REFUSED", "reason": reason,
                     "amount_usd": None}, **kw)
    try:
        raw, pin = cfg
    except (TypeError, ValueError):
        return refuse("UNEXPLAINED_CREDIT_CONFIG_UNREADABLE")
    if not raw or not pin:
        return refuse("UNEXPLAINED_CREDIT_NEEDS_BOTH_ENTRY_AND_SHA256")
    try:
        entries = json.loads(raw)
    except ValueError:
        return refuse("UNEXPLAINED_CREDIT_JSON_MALFORMED")
    if not isinstance(entries, list) or len(entries) != 1 or \
            not isinstance(entries[0], Mapping):
        return refuse("UNEXPLAINED_CREDIT_NOT_ONE_ENTRY")
    if apply_list_sha256(entries) != pin:
        return refuse("UNEXPLAINED_CREDIT_SHA256_MISMATCH")
    x = entries[0]
    missing = [k for k in UNEXPLAINED_FIELDS if k not in x]
    if missing:
        return refuse("UNEXPLAINED_CREDIT_FIELD_MISSING", fields=missing)
    if x["class"] != UNEXPLAINED_CLASS or x["basis"] != UNEXPLAINED_BASIS:
        return refuse("UNEXPLAINED_CREDIT_CLASS_OR_BASIS_UNKNOWN")
    amt = CBA._d(x["amount_usd"])
    if amt is None or amt <= 0:
        return refuse("UNEXPLAINED_CREDIT_AMOUNT_NOT_A_POSITIVE_CREDIT")
    # (a) verified venue cash rows: positive TRANSFER rows in the journal
    if flows.get("unreadable_keys"):
        return refuse("UNEXPLAINED_CREDIT_UNCLASSIFIED_CASH_ROWS")
    tr = [r for r in flows.get("rows") or ()
          if r.get("category") == TRANSFER and r.get("usd") is not None
          and r["usd"] > 0]
    if not tr:
        return refuse("UNEXPLAINED_CREDIT_NO_TRANSFER_CASH_ROWS")
    # (b) the aggregate matcher's residual and the alert gap, exactly
    agg = reward_aggregate_match(events, flows)
    res = D(agg["residual_usd"])
    g = D(gap)
    facts = {"amount_usd": None, "residual_usd": _cents(res),
             "gap_usd": _cents(g)}
    if agg["undated_paid_rows"] or not agg["latest_transfer_day"]:
        return refuse("UNEXPLAINED_CREDIT_UNDATED_ROWS", **facts)
    # (d) a credit, never a shortfall
    if res <= 0 or g <= 0:
        return refuse("UNEXPLAINED_CREDIT_RESIDUAL_NOT_POSITIVE", **facts)
    if abs(res - amt) > UNEXPLAINED_TOLERANCE_USD or \
            abs(g - amt) > UNEXPLAINED_TOLERANCE_USD:
        return refuse("UNEXPLAINED_CREDIT_RESIDUAL_MISMATCH", **facts)
    if amt > sum((r["usd"] for r in tr), D(0)):
        return refuse("UNEXPLAINED_CREDIT_EXCEEDS_TRANSFER_CASH", **facts)
    # (c) the cash identity holds independently
    if not isinstance(cash, Mapping) or not cash.get("evaluated"):
        return refuse("UNEXPLAINED_CREDIT_CASH_IDENTITY_NOT_EVALUATED",
                      **facts)
    if not cash.get("closes") or \
            D(str(cash.get("shortfall_usd") or 0)) > CASH_TOLERANCE_USD or \
            D(str(cash.get("surplus_usd") or 0)) > CASH_TOLERANCE_USD:
        return refuse("UNEXPLAINED_CREDIT_CASH_IDENTITY_DISCREPANCY", **facts)
    if isinstance(equity_baseline, Mapping) and \
            equity_baseline.get("state") == "ON" and \
            equity_baseline.get("refusal") and \
            str(equity_baseline.get("refusal")) != \
            "EQUITY_TRANSFERS_NOT_ESTABLISHED":
        return refuse("UNEXPLAINED_CREDIT_EQUITY_BASELINE_DISCREPANCY",
                      **facts)
    return dict(facts, status="APPLIED", reason="RESIDUAL_MATCHES_PIN",
                amount_usd=str(amt))
