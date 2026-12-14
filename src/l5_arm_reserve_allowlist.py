"""OWNER-PINNED RESERVE ALLOWLIST FOR ARMING. PURE, FAIL-CLOSED, DEFAULT OFF.

Policy: analysis/l5/btc5m/profit_lock/POLICY_QUANTIFIED_RESERVE_DRAFT.md
(branch dev/l5-btc5m-abc-ceiling-100, 29212f07). Implemented for owner
review; it is inert unless `L5_ARM_RESERVE_ALLOWLIST` is set, and setting it
needs the owner's own words for an exact release SHA.

The strict arming gate requires the account snapshot status RECONCILED, which
requires reserve exactly 0. A historical reserve can be fully quantified (its
worst case known and already deducted from headroom) yet never resolve
because the venue published no settlement row. Under this allowlist ONLY,
status RESERVED is accepted -- at arming and at every in-campaign re-check --
if and only if ALL of these hold; the first failure is the named reason:

  * the allowlist document is present, parses, and its canonical sha256
    (sorted keys, no whitespace, ASCII -- as `campaign_document_sha256`)
    equals `L5_ARM_RESERVE_ALLOWLIST_SHA256`;
  * schema known; every item names market, reason, usd (<0) and
    evidence_sha256 (64 hex); no duplicate markets; `total_usd` equals the
    item sum; `cap_usd` is in (0, 0.25] and |total| <= cap;
  * issued_utc <= now < expires_utc, and expires - issued <= 7 days;
  * `campaign_id` equals this lane's running campaign (`L5_EXPERIMENT_ID`);
  * the snapshot: reconciliation.reasons == [] and alerts == [];
    reserve.unquantified_markets == 0; reserve.items == the number of
    allowlist items and <= 10 (so the published `largest` list is the
    complete list); the `largest` rows are exactly the allowlist items --
    same market, same reason string, Decimal-equal usd, and the same
    evidence_sha256 WHERE A ROW CARRIES ONE; `by_reason` totals agree with
    the rows; reserve.unresolved_usd equals the allowlist total.

LIMITATION (stated plainly). The published snapshot (`reserve` block of
`l5-account-risk-snapshot/1`) carries per-item market/usd/reason in
`largest` (top 10) but NOT the holdings evidence_sha256. The evidence hash is
therefore pinned inside the owner's allowlist (and so inside its sha256), and
compared only if a future publisher adds it to the rows. Draft condition 4
("historical: resolved, no open position/order") cannot be read from the
snapshot; it is approximated by requiring each market's 5-minute window to
have closed before `issued_utc`, and the lane's own exposure/ownership gates
continue to apply unchanged.

This module never changes a number: the reserve stays deducted from
headroom by the publisher and the shared reader; nothing here reads or
returns headroom.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, Optional

ALLOWLIST_ENV = "L5_ARM_RESERVE_ALLOWLIST"
SHA256_ENV = "L5_ARM_RESERVE_ALLOWLIST_SHA256"
#: the running campaign's id, as the owner names it
CAMPAIGN_ENV = "L5_EXPERIMENT_ID"
SCHEMA = "l5-arm-reserve-allowlist/1"
HARD_CAP_USD = Decimal("0.25")
MAX_VALID_S = 7 * 24 * 3600
#: the publisher's `reserve.largest` list length
LARGEST_LIMIT = 10
WINDOW_S = 300
#: OWN PENDING SETTLEMENT (2026-12-12, live 1940z). The publisher reserves
#: a window that has just closed at its worst case until the venue settles
#: it (reasons below). When THIS lane's own durable ledger proves the market
#: is the running campaign's own, unsettled inventory -- the runner decides
#: that and passes `own_pending` -- such a row is not an unexplained
#: historical reserve and is left out of the allowlist COUNT. It is still in
#: every total compared here and nothing here changes headroom.
OWN_PENDING_REASONS = frozenset({"SETTLEMENT_UNKNOWN_WORST_CASE",
                                 "RECENT_UNBOOKED_WORST_CASE",
                                 "RECENT_UNBOOKED_VENUE_RESOLVED"})
#: an own window still pending this long after its close fails closed again
OWN_PENDING_GRACE_S = 600.0
#: the publisher's reserve may not exceed the lane's own worst case by more
#: than this (rounding); a larger reserve is a ledger/venue mismatch
OWN_PENDING_TOLERANCE_USD = Decimal("0.01")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
#: OWN PENDING: PUBLISHER LAG (exec correction #3, 2026-12-14; default OFF).
#: Live btc5m-ab-20261214-0525z: six A windows were blocked 25-215 s by
#: ITEM_COUNT_MISMATCH. Every one was the own window's RECENT_UNBOOKED row
#: classified RESERVE_EXCEEDS_OWN_WORST_CASE: the publisher's journal had
#: booked the first opening fill (reserve -0.12..-0.35) while this lane's
#: ledger had already booked the completing fill (matched pair, worst case
#: 0..0.03). The reserve was not wrong, it was LATE: a few seconds earlier
#: the lane's own worst case (with the order still resting) was 0.40-0.45
#: and the same row passed. With L5_ALLOWLIST_OWN_PENDING_LAG_TOLERANT=1 a
#: row is compared with the HIGHEST own worst case this process observed
#: for that market within the last L5_ALLOWLIST_OWN_PENDING_LAG_S seconds
#: (default 180, at most 300), instead of only the current one. Every other
#: condition is unchanged, and a reserve above that recent peak (or with no
#: recent observation: a fresh process starts strict) still refuses.
OWN_PENDING_LAG_ENV = "L5_ALLOWLIST_OWN_PENDING_LAG_TOLERANT"
OWN_PENDING_LAG_S_ENV = "L5_ALLOWLIST_OWN_PENDING_LAG_S"
OWN_PENDING_LAG_S = 180.0
OWN_PENDING_LAG_MAX_S = 300.0
#: {market: [(epoch_s, worst_case Decimal), ...]} (in memory only)
_OWN_PEAK: Dict[str, List[Any]] = {}
#: OWN SETTLED, NOT YET BOOKED: PUBLISHER LAG (2026-12-14 live campaign
#: btc5m-size-20261214-1900z; default OFF). The lane settled window 1905z
#: from the venue's resolution at ~19:10:46Z (a -0.08 loss, already counted
#: by the runner in `btc5m_losses_not_yet_in_account_ledger_usd`). The
#: publisher still held it as RECENT_UNBOOKED_VENUE_RESOLVED at 19:20:05Z,
#: 605 s after the window closed, so the row fell past OWN_PENDING_GRACE_S
#: (anchored at the WINDOW CLOSE) and out of the runner's own-pending list
#: (same anchor) and was classified UNEXPLAINED / NOT_OWN_PENDING_CAMPAIGN_
#: MARKET: ITEM_COUNT_MISMATCH for the 1920z window. The lane's own campaign
#: reconciliation (`l5_btc5m_runner.campaign_reconciliation`) measures the
#: same publisher lag from the lane's SETTLEMENT time and still listed 1905z
#: as within_grace until 19:20:46Z. With L5_ALLOWLIST_OWN_SETTLED_LAG_
#: TOLERANT=1 a row that would otherwise be PAST_GRACE is left out of the
#: allowlist COUNT (never out of any total) only when the runner's entry for
#: it carries `own_settled` (see `l5_btc5m_runner.own_pending_reserve_
#: context`) and ALL hold: the lane's durable ledger settled it, not
#: provisionally, from the venue's own outcome; that settlement is at or
#: after the window close and no more than OWN_PENDING_GRACE_S ago (the same
#: 600 s, re-anchored to the lane's settlement exactly as the campaign
#: reconciliation measures it); the lane's settled result is a loss and the
#: row's -usd does not exceed that loss + OWN_PENDING_TOLERANCE_USD (tighter
#: than the worst case the in-grace path uses). Every earlier condition in
#: `_own_pending_rows` (campaign market, fills, reason in OWN_PENDING_
#: REASONS, usd < 0, -usd <= worst case + tolerance, window opened) still
#: applies first. Anything else fails closed exactly as before.
OWN_SETTLED_LAG_ENV = "L5_ALLOWLIST_OWN_SETTLED_LAG_TOLERANT"
#: the runner marks an own_pending entry it listed ONLY under that flag
#: (its window closed more than OWN_PENDING_GRACE_S ago); such an entry is
#: ignored by the POSITIONS_LAGGING path, which stays exactly as before
OWN_SETTLED_LISTED_BY = "OWN_SETTLED_LAG"


def own_settled_lag_on(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get(OWN_SETTLED_LAG_ENV, "") or "").strip() == "1"


def _own_settled_lag_ok(info: Any, u: Decimal, end: dt.datetime,
                        now: dt.datetime) -> Optional[Dict[str, Any]]:
    """The basis tag when the lane's own venue-confirmed settlement explains
    this past-grace row (see OWN_SETTLED_LAG_ENV); else None (strict)."""
    if not isinstance(info, Mapping) or now.tzinfo is None:
        return None
    st = info.get("own_settled")
    if not isinstance(st, Mapping):
        return None
    if st.get("venue_resolved") is not True or \
            st.get("provisional") is not False:
        return None
    at = _when(st.get("settled_at"))
    pnl = _dec(st.get("settlement_pnl"))
    if at is None or pnl is None or pnl >= 0:
        return None
    if at < end or at > now:
        return None
    age = (now - at).total_seconds()
    if age > OWN_PENDING_GRACE_S:
        return None
    loss = -pnl
    if u >= 0 or -u > loss + OWN_PENDING_TOLERANCE_USD:
        return None
    return {"basis": "OWN_SETTLED_NOT_YET_BOOKED",
            "own_settled_loss_usd": str(loss),
            "own_settled_at": at.isoformat(),
            "own_settled_age_s": round(age, 1)}


def _own_lag_s(e: Mapping[str, str]) -> float:
    """The lookback, or 0.0 (off) when the flag is not exactly "1"."""
    if str(e.get(OWN_PENDING_LAG_ENV, "") or "").strip() != "1":
        return 0.0
    raw = str(e.get(OWN_PENDING_LAG_S_ENV, "") or "").strip()
    if not raw:
        return OWN_PENDING_LAG_S
    try:
        v = float(raw)
    except ValueError:
        return 0.0
    if not (v > 0):
        return 0.0
    return min(v, OWN_PENDING_LAG_MAX_S)


def _own_peak_note(own_pending: Any, now: dt.datetime,
                   lag_s: float) -> None:
    """Record each own market's readable worst case and prune."""
    if lag_s <= 0 or now.tzinfo is None:
        return
    t = now.timestamp()
    if isinstance(own_pending, Mapping):
        for m, info in own_pending.items():
            w = _dec(info.get("worst_case_usd")) \
                if isinstance(info, Mapping) else None
            if isinstance(m, str) and w is not None and w >= 0:
                _OWN_PEAK.setdefault(m, []).append((t, w))
    for m in list(_OWN_PEAK):
        h = [x for x in _OWN_PEAK[m] if 0 <= t - x[0] <= lag_s]
        if h:
            _OWN_PEAK[m] = h[-200:]
        else:
            del _OWN_PEAK[m]


def _own_peak(m: str, now: dt.datetime, lag_s: float) -> Optional[Decimal]:
    if lag_s <= 0 or now.tzinfo is None:
        return None
    t = now.timestamp()
    h = [w for (ts, w) in _OWN_PEAK.get(m) or () if 0 <= t - ts <= lag_s]
    return max(h) if h else None

#: POSITIONS_LAGGING AS TRANSIENT (opt-in, default OFF). The publisher
#: (`l5_account_journal.build_snapshot`) raises the ALERT
#: `POSITIONS_LAGGING:<n>` while the venue /positions net differs from the
#: net of the trade-history fills its journal has paged in, for up to its
#: POSITION_GRACE_S (900 s); past that it becomes the REASON
#: `POSITION_MISMATCH` (which still refuses here). Right after this lane's own
#: fills/settlements /positions moves before the journal pages the fill in.
#: With the flag set, a lag alert is accepted ONLY when: it is the ONLY
#: alert; reconciliation.positions is evaluated, its mismatch_count equals
#: <n> and its mismatch list is complete; every lagging market has a readable
#: journal net and is in `own_pending` (this campaign's own fills / open
#: order / just-settled window, with a readable worst case already counted
#: against the loss room) whose stated coverage includes every open, partly
#: filled, cancel-requested and uncertain order at full unfilled size and
#: whose lag in contracts does not exceed the lane's own quantity; and each
#: market's lagged seconds in the rolling budget below stay within the grace,
#: with a per-campaign cap on lag episodes. Anything else refuses
#: exactly as before. Nothing here changes a number or the snapshot.
POSITIONS_LAGGING_ENV = "L5_ALLOWLIST_POSITIONS_LAGGING_TRANSIENT"
POSITIONS_LAGGING_GRACE_ENV = "L5_ALLOWLIST_POSITIONS_LAGGING_GRACE_S"
POSITIONS_LAGGING_GRACE_S = 180.0
POSITIONS_LAGGING_GRACE_MAX_S = 600.0
#: ROLLING BUDGET, NOT A RESTARTABLE TIMER. A market's lagged seconds are
#: summed over every lag episode inside the lookback; a snapshot that briefly
#: shows no mismatch closes an episode but never refunds it, and each episode
#: is charged at least POSITIONS_LAGGING_MIN_EPISODE_S, so on/off flicker
#: cannot extend the grace. A gap longer than the step between two lag
#: observations is charged in full up to the step.
POSITIONS_LAGGING_LOOKBACK_S = 900.0
POSITIONS_LAGGING_STEP_MAX_S = 60.0
POSITIONS_LAGGING_MIN_EPISODE_S = 30.0
#: distinct lag episodes (any market) that may pass per campaign
POSITIONS_LAGGING_EPISODES_ENV = "L5_ALLOWLIST_POSITIONS_LAGGING_MAX_EPISODES"
POSITIONS_LAGGING_EPISODES = 6
POSITIONS_LAGGING_EPISODES_MAX = 20
#: Durable budget file. A fresh budget (no file, a new process without one,
#: another campaign's file) STARTS STRICT: no lag passes until the budget has
#: been observed for a full lookback. An unreadable file or a failed write
#: refuses. A restart therefore never makes the budget more permissive.
POSITIONS_LAGGING_STATE_ENV = "L5_ALLOWLIST_POSITIONS_LAGGING_STATE_PATH"
#: the lane's coverage basis a lagging market's own_pending row must state:
#: worst case = filled cost (+fees) less matched qty, PLUS the full unfilled
#: notional of every ledger order still NEW / LIVE / UNCERTAIN, which covers
#: resting and pending orders, partial fills, late fills on cancel-requested
#: orders and cancels/submits of unknown outcome (all at full size)
POSITIONS_LAGGING_COVERAGE_BASIS = "LEDGER_FULL_UNFILLED_NOTIONAL_V1"
_LAG_STATE: Optional[Dict[str, Any]] = None
_LAG_RE = re.compile(r"^POSITIONS_LAGGING:([1-9][0-9]*)$")


class _LagStateError(Exception):
    pass


def _lag_grace_s(e: Mapping[str, str]) -> float:
    raw = str(e.get(POSITIONS_LAGGING_GRACE_ENV, "") or "").strip()
    if not raw:
        return POSITIONS_LAGGING_GRACE_S
    try:
        g = float(raw)
    except ValueError:
        return 0.0
    if not (g > 0):
        return 0.0
    return min(g, POSITIONS_LAGGING_GRACE_MAX_S)


def _lag_max_episodes(e: Mapping[str, str]) -> int:
    raw = str(e.get(POSITIONS_LAGGING_EPISODES_ENV, "") or "").strip()
    if not raw:
        return POSITIONS_LAGGING_EPISODES
    try:
        n = int(raw)
    except ValueError:
        return 0
    return max(0, min(n, POSITIONS_LAGGING_EPISODES_MAX))


def _iso(t: dt.datetime) -> str:
    return t.isoformat()


def _lag_state(cid: str, now: dt.datetime,
               e: Mapping[str, str]) -> Dict[str, Any]:
    """The budget for campaign `cid`; raises _LagStateError if unreadable."""
    global _LAG_STATE
    path = str(e.get(POSITIONS_LAGGING_STATE_ENV, "") or "").strip()
    st = _LAG_STATE
    if st is not None and st.get("campaign_id") == cid \
            and st.get("path") == path:
        return st
    st = None
    if path and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                doc = json.load(f)
            if not isinstance(doc, dict) or doc.get("v") != 1:
                raise ValueError("version")
            if doc.get("campaign_id") == cid:
                if _when(doc.get("born")) is None or \
                        not isinstance(doc.get("episodes"), dict) or \
                        not isinstance(doc.get("open"), dict) or \
                        isinstance(doc.get("count"), bool) or \
                        not isinstance(doc.get("count"), int):
                    raise ValueError("shape")
                st = doc
        except (OSError, ValueError) as exc:
            raise _LagStateError("STATE_UNREADABLE") from exc
    if st is None:
        st = {"v": 1, "campaign_id": cid, "born": _iso(now),
              "episodes": {}, "open": {}, "count": 0, "last": _iso(now)}
        st["path"] = path
        _lag_save(st)
    st["path"] = path
    _LAG_STATE = st
    return st


def _lag_save(st: Dict[str, Any]) -> None:
    path = st.get("path") or ""
    if not path:
        return
    doc = {k: v for k, v in st.items() if k != "path"}
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, sort_keys=True)
        os.replace(tmp, path)
    except OSError as exc:
        raise _LagStateError("STATE_WRITE_FAILED") from exc


def _lag_close(st: Dict[str, Any], m: str, end: dt.datetime) -> None:
    last = _when(st["open"].pop(m, None))
    eps = st["episodes"].get(m) or []
    if last is None or not eps:
        return
    s = _when(eps[-1][0])
    stop = min(end, last + dt.timedelta(seconds=POSITIONS_LAGGING_STEP_MAX_S))
    if s is not None:
        stop = max(stop, s + dt.timedelta(
            seconds=POSITIONS_LAGGING_MIN_EPISODE_S))
    eps[-1][1] = _iso(stop)


def _lag_used_s(st: Dict[str, Any], m: str, now: dt.datetime) -> float:
    lo = now - dt.timedelta(seconds=POSITIONS_LAGGING_LOOKBACK_S)
    used = 0.0
    keep = []
    for s_, e_ in st["episodes"].get(m) or []:
        s, t = _when(s_), _when(e_)
        if s is None or t is None:
            raise _LagStateError("STATE_UNREADABLE")
        if m in st["open"] and [s_, e_] == st["episodes"][m][-1]:
            t = max(t, s + dt.timedelta(
                seconds=POSITIONS_LAGGING_MIN_EPISODE_S))
        if t < lo:
            continue
        keep.append([s_, e_])
        used += max(0.0, (t - max(s, lo)).total_seconds())
    st["episodes"][m] = keep
    return used


def positions_lag_clean(*, now: dt.datetime, campaign_id: Optional[str],
                        env: Optional[Mapping[str, str]] = None) -> None:
    """A snapshot with no lag alert (or RECONCILED): close open episodes.
    Never refunds budget. Starts the strict warm-up of a fresh budget."""
    e = os.environ if env is None else env
    if str(e.get(POSITIONS_LAGGING_ENV, "") or "").strip() != "1" or \
            not campaign_id or now.tzinfo is None:
        return
    try:
        st = _lag_state(campaign_id, now, e)
        if st["open"]:
            for m in list(st["open"]):
                _lag_close(st, m, now)
            _lag_save(st)
    except Exception:                                          # noqa: BLE001
        return


def _coverage_ok(info: Mapping[str, Any], venue: Decimal,
                 journal: Decimal) -> Optional[str]:
    """None when the lane's worst case provably covers this lag."""
    cov = info.get("coverage")
    if not isinstance(cov, Mapping) or \
            cov.get("basis") != POSITIONS_LAGGING_COVERAGE_BASIS:
        return "COVERAGE_NOT_STATED"
    vals: Dict[str, Decimal] = {}
    for k in ("filled_qty", "open_left_qty", "open_left_usd",
              "open_orders", "uncertain_orders", "cancel_requested_orders"):
        d = _dec(cov.get(k))
        if d is None or d < 0:
            return "COVERAGE_UNREADABLE"
        vals[k] = d
    if vals["uncertain_orders"] + vals["cancel_requested_orders"] > \
            vals["open_orders"] * 2 or \
            (vals["open_orders"] == 0) != (vals["open_left_qty"] == 0):
        return "COVERAGE_INCONSISTENT"
    w = _dec(info.get("worst_case_usd"))
    if w is None or w < vals["open_left_usd"]:
        return "WORST_CASE_BELOW_OPEN_NOTIONAL"
    if abs(venue - journal) > vals["filled_qty"] + vals["open_left_qty"]:
        return "LAG_EXCEEDS_OWN_QUANTITY"
    return None


def _positions_lagging_transient(alerts: List[Any], rec: Mapping[str, Any],
                                 own_pending: Optional[Mapping[str, Any]],
                                 now: dt.datetime,
                                 env: Optional[Mapping[str, str]],
                                 campaign_id: Optional[str] = None
                                 ) -> Optional[Dict[str, Any]]:
    """None when the flag is off or the alerts are not a lone lag alert
    (strict); else {"ok": bool, "why"|"markets": ...}."""
    e = os.environ if env is None else env
    if str(e.get(POSITIONS_LAGGING_ENV, "") or "").strip() != "1":
        return None
    if len(alerts) != 1 or not isinstance(alerts[0], str):
        return None
    mt = _LAG_RE.match(alerts[0])
    if not mt:
        return None
    n = int(mt.group(1))

    def bad(why: str, **kw: Any) -> Dict[str, Any]:
        return dict({"ok": False, "why": why}, **kw)

    grace = _lag_grace_s(e)
    if grace <= 0:
        return bad("GRACE_UNREADABLE")
    cap = _lag_max_episodes(e)
    if cap <= 0:
        return bad("EPISODE_CAP_UNREADABLE")
    if now.tzinfo is None:
        return bad("NOW_NAIVE")
    if not campaign_id:
        return bad("NO_CAMPAIGN")
    pos = rec.get("positions")
    if not isinstance(pos, Mapping) or pos.get("evaluated") is not True:
        return bad("POSITIONS_UNREADABLE")
    mm = pos.get("mismatches")
    cnt = pos.get("mismatch_count")
    if isinstance(cnt, bool) or cnt != n or not isinstance(mm, list) \
            or len(mm) != n:
        return bad("MISMATCH_LIST_INCOMPLETE")
    lane = own_pending if isinstance(own_pending, Mapping) else {}
    markets: List[str] = []
    for row in mm:
        m = row.get("market") if isinstance(row, Mapping) else None
        if not isinstance(m, str) or not m or m in markets:
            return bad("MISMATCH_ROW_UNREADABLE")
        jn, vn = (_dec(row.get("journal_net")), _dec(row.get("venue_net"))) \
            if row.get("journal_net") is not None else (None, None)
        if jn is None or vn is None:
            return bad("JOURNAL_NET_UNREADABLE", market=m[:80])
        info = lane.get(m)
        if isinstance(info, Mapping) and \
                info.get("listed_by") == OWN_SETTLED_LISTED_BY:
            #: listed only for OWN_SETTLED_LAG_ENV's reserve-count check;
            #: never an own-recent market for a positions lag
            info = None
        w = _dec(info.get("worst_case_usd")) \
            if isinstance(info, Mapping) else None
        if w is None or w < 0:
            return bad("NOT_OWN_RECENT_MARKET", market=m[:80])
        why = _coverage_ok(info, vn, jn)
        if why is not None:
            return bad(why, market=m[:80])
        markets.append(m)
    try:
        st = _lag_state(campaign_id, now, e)
        last = _when(st.get("last"))
        if last is not None and now < last:
            return bad("CLOCK_REGRESSED")
        st["last"] = _iso(now)
        for m in list(st["open"]):
            if m not in markets:
                _lag_close(st, m, now)
        step = dt.timedelta(seconds=POSITIONS_LAGGING_STEP_MAX_S)
        for m in markets:
            seen = _when(st["open"].get(m))
            if seen is not None and now - seen <= step:
                st["episodes"][m][-1][1] = _iso(now)
            else:
                if seen is not None:
                    _lag_close(st, m, now)
                st["episodes"].setdefault(m, []).append([_iso(now), _iso(now)])
                st["count"] = int(st["count"]) + 1
            st["open"][m] = _iso(now)
        used = {m: _lag_used_s(st, m, now) for m in markets}
        _lag_save(st)
    except _LagStateError as exc:
        return bad(str(exc))
    born = _when(st.get("born"))
    if born is None or (now - born).total_seconds() < \
            POSITIONS_LAGGING_LOOKBACK_S:
        return bad("BUDGET_WARMING_UP",
                   observed_s=None if born is None
                   else round((now - born).total_seconds(), 1))
    if st["count"] > cap:
        return bad("EPISODE_CAP", episodes=st["count"], cap=cap)
    ages: Dict[str, float] = {}
    for m in markets:
        ages[m[:80]] = round(used[m], 1)
        if used[m] > grace:
            return bad("PAST_GRACE", market=m[:80], age_s=round(used[m], 1),
                       grace_s=grace)
    return {"ok": True, "markets": ages, "grace_s": grace,
            "episodes": st["count"], "episode_cap": cap}
_SLUG_TS = re.compile(r"-(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})z$")


def on(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return bool(str(e.get(ALLOWLIST_ENV, "") or "").strip())


def canonical_sha256(obj: Any) -> str:
    canon = json.dumps(obj, sort_keys=True, separators=(",", ":"),
                       ensure_ascii=True)
    return hashlib.sha256(canon.encode("ascii")).hexdigest()


def _dec(v: Any) -> Optional[Decimal]:
    if v is None or isinstance(v, bool) or isinstance(v, float):
        return None
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def _when(v: Any) -> Optional[dt.datetime]:
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo is not None else None


def _window_end(market: str) -> Optional[dt.datetime]:
    m = _SLUG_TS.search(market)
    if not m:
        return None
    y, mo, d, h, mi = (int(x) for x in m.groups())
    try:
        start = dt.datetime(y, mo, d, h, mi, tzinfo=dt.timezone.utc)
    except ValueError:
        return None
    return start + dt.timedelta(seconds=WINDOW_S)


def _no(reason: str, **kw: Any) -> Dict[str, Any]:
    return dict(kw, ok=False, reason="RESERVE_ALLOWLIST:%s" % reason)


def load(*, now: dt.datetime, campaign_id: Optional[str],
         env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """{"ok": True, "doc": ..., "sha256": ...} or a named refusal."""
    e = os.environ if env is None else env
    raw = str(e.get(ALLOWLIST_ENV, "") or "").strip()
    if not raw:
        return _no("NOT_SET")
    try:
        doc = json.loads(raw)
    except (TypeError, ValueError):
        return _no("UNREADABLE")
    if not isinstance(doc, dict):
        return _no("UNREADABLE")
    pin = str(e.get(SHA256_ENV, "") or "").strip().lower()
    if not _HEX64.match(pin):
        return _no("PIN_NOT_SET")
    got = canonical_sha256(doc)
    if got != pin:
        return _no("PIN_MISMATCH", sha256=got)
    if doc.get("schema") != SCHEMA:
        return _no("SCHEMA_UNKNOWN")
    cid = doc.get("campaign_id")
    if not isinstance(cid, str) or not cid.strip():
        return _no("CAMPAIGN_ID_MISSING")
    if not campaign_id or cid != str(campaign_id).strip():
        return _no("WRONG_CAMPAIGN", allowlist_campaign=cid[:80])
    issued, expires = _when(doc.get("issued_utc")), _when(doc.get("expires_utc"))
    if issued is None or expires is None or now.tzinfo is None:
        return _no("UNDATED")
    if (expires - issued).total_seconds() > MAX_VALID_S or expires <= issued:
        return _no("VALIDITY_OVER_7_DAYS")
    if now < issued:
        return _no("NOT_YET_VALID")
    if now >= expires:
        return _no("EXPIRED")
    cap, total = _dec(doc.get("cap_usd")), _dec(doc.get("total_usd"))
    if cap is None or total is None:
        return _no("FIGURES_UNREADABLE")
    if cap <= 0 or cap > HARD_CAP_USD:
        return _no("CAP_OUT_OF_BOUNDS")
    items = doc.get("items")
    if not isinstance(items, list) or not items \
            or len(items) > LARGEST_LIMIT:
        return _no("ITEMS_UNREADABLE")
    seen, s = set(), Decimal(0)
    for it in items:
        if not isinstance(it, dict) or set(it) != {
                "market", "reason", "usd", "evidence_sha256"}:
            return _no("ITEM_FIELDS")
        m, r, u, h = (it.get(k) for k in (
            "market", "reason", "usd", "evidence_sha256"))
        u = _dec(u)
        if not isinstance(m, str) or not m or not isinstance(r, str) or not r \
                or u is None or u >= 0 or not isinstance(h, str) \
                or not _HEX64.match(h):
            return _no("ITEM_FIELDS")
        if m in seen:
            return _no("ITEM_DUPLICATE")
        end = _window_end(m)
        if end is None or end > issued:
            return _no("ITEM_NOT_HISTORICAL", market=m[:80])
        seen.add(m)
        s += u
    if s != total:
        return _no("TOTAL_MISMATCH")
    if -total > cap:
        return _no("CAP_EXCEEDED")
    return {"ok": True, "reason": None, "doc": doc, "sha256": got}


def check(snapshot: Any, *, now: dt.datetime, campaign_id: Optional[str],
          env: Optional[Mapping[str, str]] = None,
          own_pending: Optional[Mapping[str, Any]] = None
          ) -> Dict[str, Any]:
    """May a RESERVED snapshot be accepted for arming / new submissions?

    `snapshot` is the canonical snapshot block (already verified by the
    shared reader for hash, freshness and identities). ok True only when
    every condition in the module docstring holds."""
    a = load(now=now, campaign_id=campaign_id, env=env)
    if not a.get("ok"):
        return a
    al = a["doc"]
    base = {"allowlist_sha256": a["sha256"]}
    _lag_s = _own_lag_s(os.environ if env is None else env)
    _own_peak_note(own_pending, now, _lag_s)
    if not isinstance(snapshot, Mapping):
        return _no("SNAPSHOT_UNREADABLE", **base)
    rec, rs = snapshot.get("reconciliation"), snapshot.get("reserve")
    if not isinstance(rec, Mapping) or not isinstance(rs, Mapping):
        return _no("SNAPSHOT_UNREADABLE", **base)
    if rec.get("status") != "RESERVED":
        return _no("STATUS_NOT_RESERVED", **base)
    reasons, alerts = rec.get("reasons"), rec.get("alerts")
    if not isinstance(reasons, list) or reasons:
        return _no("REASONS_PRESENT", **base)
    if not isinstance(alerts, list):
        return _no("ALERTS_PRESENT", **base)
    if alerts:
        lag = _positions_lagging_transient(alerts, rec, own_pending, now, env,
                                           campaign_id)
        if lag is None:
            return _no("ALERTS_PRESENT", **base)
        if not lag.get("ok"):
            return _no("ALERTS_PRESENT", positions_lagging=lag, **base)
        base["positions_lagging"] = lag
    else:
        positions_lag_clean(now=now, campaign_id=campaign_id, env=env)
    if rs.get("unquantified_markets") != 0:
        return _no("UNQUANTIFIED_PRESENT", **base)
    items: List[Mapping[str, Any]] = al["items"]
    n = rs.get("items")
    if isinstance(n, bool) or not isinstance(n, int):
        return _no("SNAPSHOT_ITEMS_UNREADABLE", **base)
    want = {i["market"]: i for i in items}
    rows = rs.get("largest")
    #: rows that are provably this lane's own pending campaign settlement
    own_rows, cls = _own_pending_rows(rows, n, want, own_pending, now,
                                      lag_s=_lag_s,
                                      settled_lag=own_settled_lag_on(
                                          os.environ if env is None
                                          else env))
    base["classification"] = cls
    if n - len(own_rows) != len(items) or n > LARGEST_LIMIT:
        return _no("ITEM_COUNT_MISMATCH", snapshot_items=n,
                   allowlist_items=len(items),
                   own_pending_items=len(own_rows), **base)
    if not isinstance(rows, list) or len(rows) != n:
        return _no("SNAPSHOT_ROWS_INCOMPLETE", **base)
    seen = set()
    for row in rows:
        if isinstance(row, Mapping) and row.get("market") in own_rows:
            continue
        if not isinstance(row, Mapping):
            return _no("SNAPSHOT_ROWS_UNREADABLE", **base)
        m, r, u = row.get("market"), row.get("reason"), _dec(row.get("usd"))
        if not isinstance(m, str) or not isinstance(r, str) or u is None:
            return _no("SNAPSHOT_ROW_FIELD_MISSING", **base)
        if m not in want or m in seen:
            return _no("ITEM_NOT_ALLOWLISTED", market=m[:80], **base)
        w = want[m]
        if r != w["reason"]:
            return _no("ITEM_REASON_MISMATCH", market=m[:80], **base)
        if u != Decimal(str(w["usd"])):
            return _no("ITEM_USD_MISMATCH", market=m[:80], **base)
        if "evidence_sha256" in row and \
                row.get("evidence_sha256") != w["evidence_sha256"]:
            return _no("ITEM_EVIDENCE_MISMATCH", market=m[:80], **base)
        seen.add(m)
    if seen != set(want):
        return _no("ITEM_MISSING", **base)
    total = Decimal(str(al["total_usd"]))
    own_total = sum((u for u, _ in own_rows.values()), Decimal(0))
    if _dec(rs.get("unresolved_usd")) != total + own_total:
        return _no("RESERVE_TOTAL_MISMATCH", **base)
    br = rs.get("by_reason")
    if not isinstance(br, Mapping):
        return _no("BY_REASON_UNREADABLE", **base)
    expect: Dict[str, List[Any]] = {}
    for i in items:
        k = str(i["reason"]).split(":")[0]
        e = expect.setdefault(k, [0, Decimal(0)])
        e[0] += 1
        e[1] += Decimal(str(i["usd"]))
    for u, r in own_rows.values():
        e = expect.setdefault(r.split(":")[0], [0, Decimal(0)])
        e[0] += 1
        e[1] += u
    if set(br) != set(expect):
        return _no("BY_REASON_MISMATCH", **base)
    for k, (cnt, usd) in expect.items():
        b = br.get(k)
        if not isinstance(b, Mapping) or b.get("n") != cnt \
                or _dec(b.get("usd")) != usd:
            return _no("BY_REASON_MISMATCH", **base)
    return dict(base, ok=True, reason=None,
                campaign_id=al["campaign_id"],
                expires_utc=al["expires_utc"], total_usd=str(total),
                own_pending_usd=str(own_total),
                own_pending_markets=sorted(own_rows))


def _own_pending_rows(rows: Any, n: Any, want: Mapping[str, Any],
                      own_pending: Optional[Mapping[str, Any]],
                      now: dt.datetime, lag_s: float = 0.0,
                      settled_lag: bool = False) -> Any:
    """({market: (usd, reason)} of rows that are provably this lane's own
    pending campaign settlement, [classification of every row]).

    A row qualifies ONLY when ALL hold: it is not an allowlisted market; the
    runner listed its market in `own_pending` (campaign market, fills in this
    lane's durable ledger, not settled there, not attested foreign) with a
    readable worst case; its reason is one of OWN_PENDING_REASONS; usd < 0
    and -usd <= that worst case + OWN_PENDING_TOLERANCE_USD; and its window
    has opened and closed no more than OWN_PENDING_GRACE_S ago. Anything
    else is classified and stays counted against the allowlist, so it fails
    closed exactly as before. Unreadable rows qualify nothing.
    `settled_lag` (OWN_SETTLED_LAG_ENV, default False) admits one more case
    for a row that would be PAST_GRACE: see `_own_settled_lag_ok`."""
    own: Dict[str, Any] = {}
    cls: List[Dict[str, Any]] = []
    if not isinstance(rows, list) or isinstance(n, bool) \
            or not isinstance(n, int) or len(rows) != n:
        return own, cls
    lane = own_pending if isinstance(own_pending, Mapping) else {}
    for row in rows:
        if not isinstance(row, Mapping):
            cls.append({"class": "UNREADABLE"})
            continue
        m, r, u = row.get("market"), row.get("reason"), _dec(row.get("usd"))
        tag = {"market": str(m)[:80], "reason": str(r)[:60],
               "usd": None if u is None else str(u)}
        if isinstance(m, str) and m in want:
            cls.append(dict(tag, **{"class": "ALLOWLISTED_HISTORICAL"}))
            continue
        why = None
        lag_peak = None
        settled_tag = None
        info = lane.get(m) if isinstance(m, str) else None
        worst = _dec(info.get("worst_case_usd")) \
            if isinstance(info, Mapping) else None
        end = _window_end(m) if isinstance(m, str) else None
        if not isinstance(m, str) or not isinstance(r, str) or u is None:
            why = "UNREADABLE"
        elif m in own:
            why = "DUPLICATE"
        elif not isinstance(info, Mapping):
            why = "NOT_OWN_PENDING_CAMPAIGN_MARKET"
        elif worst is None or worst < 0:
            why = "OWN_WORST_CASE_UNREADABLE"
        elif r not in OWN_PENDING_REASONS:
            why = "REASON_NOT_PENDING_SETTLEMENT"
        elif u >= 0:
            why = "USD_NOT_NEGATIVE"
        elif -u > worst + OWN_PENDING_TOLERANCE_USD:
            why = "RESERVE_EXCEEDS_OWN_WORST_CASE"
            #: PUBLISHER LAG (flag only): the lane's own worst case a moment
            #: ago, before its ledger booked a fill the journal has not yet
            peak = _own_peak(m, now, lag_s) if isinstance(m, str) else None
            if peak is not None and -u <= peak + OWN_PENDING_TOLERANCE_USD:
                why = None
                lag_peak = peak
        elif end is None or now.tzinfo is None:
            why = "WINDOW_UNREADABLE"
        elif now < end - dt.timedelta(seconds=WINDOW_S):
            why = "WINDOW_NOT_OPEN"
        elif (now - end).total_seconds() > OWN_PENDING_GRACE_S:
            why = "PAST_GRACE"
            #: OWN SETTLED, NOT YET BOOKED (flag only): see
            #: OWN_SETTLED_LAG_ENV. Every condition above already held.
            if settled_lag:
                settled_tag = _own_settled_lag_ok(info, u, end, now)
                if settled_tag is not None:
                    why = None
        if why is None and lag_peak is not None:
            #: the window conditions the chain above skipped for this row
            if end is None or now.tzinfo is None:
                why = "WINDOW_UNREADABLE"
            elif now < end - dt.timedelta(seconds=WINDOW_S):
                why = "WINDOW_NOT_OPEN"
            elif (now - end).total_seconds() > OWN_PENDING_GRACE_S:
                why = "PAST_GRACE"
            if why is not None:
                lag_peak = None
        if why is None:
            own[m] = (u, r)
            cls.append(dict(tag, **{"class": "OWN_PENDING_SETTLEMENT",
                                    "own_worst_case_usd": str(worst)},
                            **({"basis": "RECENT_OWN_PEAK_WORST_CASE",
                                "own_recent_peak_usd": str(lag_peak),
                                "lag_s": lag_s}
                               if lag_peak is not None else {}),
                            **(settled_tag or {})))
        else:
            cls.append(dict(tag, **{"class": "UNEXPLAINED",
                                    "why": why}))
    return own, cls
