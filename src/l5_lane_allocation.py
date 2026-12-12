"""Hot-reloadable lane allocation over ONE account-level reconciled state.

OFF unless `L5_LANE_ALLOCATION_PATH` names a file. Off, every caller reads
`L5_ACCOUNT_LANE_SHARES` exactly as before (boot-time, restart to change).

On, the account state (journal, venue cash, the venue-authoritative block,
the $85 ceiling) is computed once by the publisher, and the lane shares that
split its headroom are read from an owner-issued ALLOCATION DOCUMENT on the
volume, re-read every RELOAD_S without restarting the process:

    {"schema": "l5-lane-allocation/1", "allocation_id": "...",
     "issued_utc": "...", "shares": {"BTC5M": "0", "pmus-sports-two-sided": "1"},
     "content_sha256": sha256(canonical body without content_sha256)}

and a separate CONFIRMATION file `<path>.confirm` whose whole content is the
`content_sha256` of the document the owner confirms (optionally an HMAC of it
under `L5_LANE_ALLOCATION_HMAC_KEY` when that is set; the key never lives in
the repository).

THE RULES (fail closed, never raise implicitly):
  * the effective share of each lane only ever moves UP when the document
    holding the higher share is confirmed; an unconfirmed document can only
    lower shares (effective = min(previous effective, document));
  * a lane missing from the document has share 0; sum of effective <= 1;
  * an unreadable / unsealed / over-one / older-than-current document, or a
    file that disappears, sets EVERY share to 0 (refuse new exposure) until
    a valid confirmed document is read again;
  * aggregate enforcement: `admit` refuses an add when the lane's own open
    exposure + add exceeds its share of headroom, OR the account's total open
    exposure (all lanes) + add exceeds the account headroom, which itself is
    ceiling + min(0, venue lifetime) with the ceiling <= $85.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from decimal import Decimal as D
from typing import Any, Dict, Mapping, Optional

PATH_ENV = "L5_LANE_ALLOCATION_PATH"
HMAC_ENV = "L5_LANE_ALLOCATION_HMAC_KEY"
SCHEMA = "l5-lane-allocation/1"
RELOAD_S = 5.0
ZERO = D("0")
Q = D("0.0001")


def path_on(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    p = str((os.environ if env is None else env).get(PATH_ENV, "") or "")
    return p or None


def canonical(x: Any) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"))


def seal(body: Mapping[str, Any]) -> Dict[str, Any]:
    b = {k: v for k, v in body.items() if k != "content_sha256"}
    return dict(b, content_sha256=hashlib.sha256(
        canonical(b).encode()).hexdigest())


def confirmation_for(sha: str, key: Optional[str] = None) -> str:
    """What the owner writes to `<path>.confirm` to confirm document `sha`."""
    if key:
        return hmac.new(key.encode(), sha.encode(), hashlib.sha256).hexdigest()
    return sha


def _dec(v: Any) -> Optional[D]:
    try:
        d = D(str(v).strip())
    except Exception:                                          # noqa: BLE001
        return None
    return d if d.is_finite() else None


def parse_document(doc: Any) -> Any:
    """{lane: share} and the doc's sha, or a reason string."""
    if not isinstance(doc, Mapping) or doc.get("schema") != SCHEMA:
        return "ALLOCATION_SCHEMA"
    if seal(doc).get("content_sha256") != doc.get("content_sha256"):
        return "ALLOCATION_SEAL_MISMATCH"
    if not str(doc.get("allocation_id") or "") or \
            not str(doc.get("issued_utc") or ""):
        return "ALLOCATION_UNIDENTIFIED"
    raw = doc.get("shares")
    if not isinstance(raw, Mapping) or not raw:
        return "ALLOCATION_SHARES_UNREADABLE"
    out: Dict[str, D] = {}
    for k, v in raw.items():
        sh = _dec(v)
        if not str(k).strip() or sh is None or sh < 0 or sh > 1:
            return "ALLOCATION_SHARES_UNREADABLE"
        out[str(k).strip()] = sh
    if sum(out.values(), ZERO) > 1:
        return "ALLOCATION_SUM_OVER_ONE"
    return out


class Allocator:
    """Holds the EFFECTIVE shares. `reload` is the only way they change."""

    def __init__(self, path: str, *, baseline: Any = None,
                 hmac_key: Optional[str] = None) -> None:
        self.path = path
        self.key = hmac_key
        #: start from the boot shares (already validated by the caller) but
        #: never above them until a confirmed document says so
        self.effective: Dict[str, D] = dict(baseline or {})
        self.doc_sha: Optional[str] = None
        self.issued: Optional[str] = None
        self.confirmed = False
        self.reason: Optional[str] = "NOT_YET_READ"
        self.loaded_at = -1e18
        self.history: list = []

    def _zero(self, reason: str) -> Dict[str, Any]:
        self.effective = {k: ZERO for k in self.effective}
        self.reason = reason
        self.confirmed = False
        return self.state()

    def _read_confirm(self) -> Optional[str]:
        try:
            with open(self.path + ".confirm", "r", encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return None

    def reload(self, now: float, *, force: bool = False) -> Dict[str, Any]:
        if not force and now - self.loaded_at < RELOAD_S:
            return self.state()
        self.loaded_at = now
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError):
            return self._zero("ALLOCATION_UNREADABLE")
        shares = parse_document(doc)
        if isinstance(shares, str):
            return self._zero(shares)
        issued = str(doc["issued_utc"])
        if self.issued is not None and issued < self.issued:
            #: a replayed older document is not an allocation
            return self._zero("ALLOCATION_OLDER_THAN_CURRENT")
        sha = str(doc["content_sha256"])
        conf = self._read_confirm()
        confirmed = conf is not None and hmac.compare_digest(
            conf, confirmation_for(sha, self.key))
        lanes = set(shares) | set(self.effective)
        new: Dict[str, D] = {}
        for lane in lanes:
            want = shares.get(lane, ZERO)
            if confirmed:
                new[lane] = want
            else:
                #: unconfirmed: may only refuse / reduce
                new[lane] = min(self.effective.get(lane, ZERO), want)
        if sum(new.values(), ZERO) > 1:                       # belt and braces
            return self._zero("ALLOCATION_SUM_OVER_ONE")
        if sha != self.doc_sha or confirmed != self.confirmed:
            self.history = (self.history + [{
                "sha": sha, "confirmed": confirmed, "issued_utc": issued,
                "effective": {k: str(v) for k, v in sorted(new.items())}}]
                )[-16:]
        self.effective, self.doc_sha, self.issued = new, sha, issued
        self.confirmed = confirmed
        self.reason = None if confirmed else "ALLOCATION_UNCONFIRMED_REDUCE_ONLY"
        return self.state()

    def shares_string(self) -> Optional[str]:
        """In the `lane=share,...` form `parse_shares` already reads."""
        if not self.effective:
            return None
        return ",".join("%s=%s" % (k, v)
                        for k, v in sorted(self.effective.items()))

    def state(self) -> Dict[str, Any]:
        return {"path": self.path, "doc_sha256": self.doc_sha,
                "issued_utc": self.issued, "confirmed": self.confirmed,
                "reason": self.reason,
                "effective": {k: str(v)
                              for k, v in sorted(self.effective.items())}}


def admit(*, lane: str, add_usd: Any, headroom_usd: Any,
          shares: Mapping[str, Any], open_by_lane: Mapping[str, Any],
          ceiling_usd: Any = None, authorized_ceiling: D = D("100")
          ) -> Dict[str, Any]:
    """Aggregate-and-lane admission of one add. Fails closed on any
    unreadable input."""
    def no(r: str) -> Dict[str, Any]:
        return {"ok": False, "reason": r}
    add, room = _dec(add_usd), _dec(headroom_usd)
    if add is None or add < 0 or room is None:
        return no("ADMIT_INPUT_UNREADABLE")
    if ceiling_usd is not None:
        c = _dec(ceiling_usd)
        if c is None or c > authorized_ceiling:
            return no("CEILING_ABOVE_AUTHORIZED")
        if room > c:
            return no("HEADROOM_ABOVE_CEILING")
    share = _dec(shares.get(lane)) if lane in shares else None
    if share is None:
        return no("NO_SHARE_FOR_LANE")
    total = ZERO
    for v in open_by_lane.values():
        d = _dec(v)
        if d is None or d < 0:
            return no("OPEN_EXPOSURE_UNREADABLE")
        total += d
    mine = _dec(open_by_lane.get(lane, 0))
    lane_room = (max(ZERO, room) * share).quantize(Q, rounding="ROUND_DOWN")
    if mine + add > lane_room:
        return no("LANE_SHARE_EXCEEDED")
    if total + add > max(ZERO, room):
        return no("AGGREGATE_HEADROOM_EXCEEDED")
    return {"ok": True, "reason": None, "lane_room_usd": str(lane_room),
            "aggregate_open_after_usd": str(total + add),
            "headroom_usd": str(room)}


def current_shares(holder: Any, now: float,
                   env: Optional[Mapping[str, str]] = None) -> Any:
    """What the publisher passes as `lane_shares`. Off: the env string, as
    before. On: the allocator's effective shares, reloaded at most every
    RELOAD_S; any failure to build the allocator publishes all-zero shares
    (every lane refuses) rather than the env baseline."""
    e = os.environ if env is None else env
    base = e.get("L5_ACCOUNT_LANE_SHARES")
    p = path_on(e)
    if p is None:
        return base
    alloc = getattr(holder, "_lane_alloc", None)
    if alloc is None or alloc.path != p:
        from src import l5_venue_authoritative as VA
        b = VA.parse_shares(base)
        alloc = Allocator(p, baseline=b if isinstance(b, dict) else {},
                          hmac_key=e.get(HMAC_ENV) or None)
        holder._lane_alloc = alloc
    try:
        alloc.reload(now)
    except Exception:                                          # noqa: BLE001
        alloc._zero("ALLOCATION_RELOAD_FAILED")
    s = alloc.shares_string()
    #: no lanes known at all: publish an explicit refusal, not "unset"
    return s if s is not None else "NONE=0"


# ------------------------------------------------- lane pre-submission gate
SPORTS_LANE = "pmus-sports-two-sided"
BTC5M_LANE = "BTC5M"


def lane_gate(*, lane: str, add_usd: Any, block: Any,
              open_by_lane: Mapping[str, Any], now: Any,
              reducing: bool = False,
              env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """REFUSE-ONLY check a lane runs before submitting an add. OFF (always
    ok, nothing read) unless L5_LANE_ALLOCATION_PATH is set in the lane's
    own environment. On: the published venue-authoritative block must be OK
    and fresh (VA.evaluate), name a share for this lane, and the add must fit
    both the lane's share of headroom and the account headroom after all
    lanes' open exposure (`admit`). A risk-reducing order (it can only lower
    the unmatched quantity) is never refused here. Any fault refuses."""
    if path_on(env) is None:
        return {"ok": True, "reason": None, "off": True}
    if reducing:
        return {"ok": True, "reason": None, "reducing": True}
    try:
        from src import l5_venue_authoritative as VA
        v = VA.evaluate(block, now=now, lane=lane)
        if not v.get("ok"):
            return {"ok": False,
                    "reason": "LANE_ALLOCATION:%s" % v.get("reason")}
        shares = VA.parse_shares(block.get("lane_shares"))
        if not isinstance(shares, dict):
            return {"ok": False, "reason": "LANE_ALLOCATION:SHARES"}
        r = admit(lane=lane, add_usd=add_usd,
                  headroom_usd=block.get("headroom_usd"), shares=shares,
                  open_by_lane=open_by_lane,
                  ceiling_usd=block.get("ceiling_usd"))
    except Exception as exc:                                   # noqa: BLE001
        return {"ok": False,
                "reason": "LANE_ALLOCATION:ERROR:%s" % type(exc).__name__}
    if not r.get("ok"):
        return dict(r, reason="LANE_ALLOCATION:%s" % r.get("reason"))
    return r
