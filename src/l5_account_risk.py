"""ACCOUNT-WIDE risk limits shared by every L5 lane on one venue account.

OWNER 2026-11-18: "Both executors must respect the same account-wide
exposure, daily loss, and lifetime loss controls. A sports-only $15 stop is
insufficient." and "I would not authorize concurrent live trading on the
basis of the current risk architecture."

ONE DEFINITION, TWO LANES. The BTC5m runner already reads the account-risk
document the BTC15m service publishes on its order registry
(`account_risk_line`: UTC-day realized vs the daily halt, all-time realized
vs the cumulative ceiling) and refuses on ACCOUNT_DAILY_LOSS_HALT /
ACCOUNT_CUMULATIVE_LOSS_CEILING. This module is that same rule, written
once so a second lane cannot hold a looser copy:

  * `evaluate` is the BTC5m reader's semantics, condition for condition
    (src/l5_btc5m_runner.py::account_risk on
    integration/l5-completion-policy-20261118): no URL, unreadable, not
    published, undated, stale, says-unreadable, figures unreadable, or
    another UTC day -> REFUSE. Only the caller's OWN losses not yet in the
    published ledger are added (min(0, x)), so combining can only bind
    earlier, never later.
  * `lane_cap` is the BTC5m execution layer's account-exposure split:
    L5_ACCOUNT_MAX_EXPOSURE_USD divided by L5_ACCOUNT_LANES, floored to the
    cent; unset cap or an unparseable lane count -> None -> REFUSE.

The same environment variable names are read so one value set on both
services is one limit. Pure apart from the optional HTTP fetch; nothing here
places, cancels or authorizes anything.
"""
from __future__ import annotations

import datetime as dt
import json
import time
import os
import urllib.request
from decimal import ROUND_DOWN, Decimal as D
from typing import Any, Callable, Dict, Mapping, Optional

RISK_URL_ENV = "L5_ACCOUNT_RISK_URL"
ACCOUNT_CAP_ENV = "L5_ACCOUNT_MAX_EXPOSURE_USD"
ACCOUNT_LANES_ENV = "L5_ACCOUNT_LANES"
RISK_MAX_AGE_S = 30.0
MAX_ACCOUNT_LANES = 16
CENT = D("0.01")


def _dec(v: Any) -> Optional[D]:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = D(str(v))
    except Exception:                                    # noqa: BLE001
        return None
    return x if x.is_finite() else None


def fetch_json(url: str, timeout: float = 3.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as r:   # noqa: S310
        return json.loads(r.read().decode("utf-8"))


#: OWNER 2026-11-23: "Enforce account-wide drawdown in sports. The $3 limit
#: needs to apply consistently across every money-capable service." and, on
#: the proposal to stop counting committed capital: "I would not approve
#: redefining the drawdown calculation yet ... distinguish: realized account
#: drawdown; worst-case outstanding-order and inventory exposure; remaining
#: authorized risk capacity. Enforce all three without double-counting the
#: same exposure. Any change to the effective loss limit still needs
#: explicit approval."
#:
#: THE LIMIT IS THE LEDGER'S, UNCHANGED. Its published figure already counts
#: cash held for resting orders and unpaired contracts as lost, so it is
#: "realized losses plus everything committed", and the reader's own
#: committed money is INSIDE it. Nothing is added to it and nothing is
#: taken out of it here. What a reader adds is only what the snapshot
#: cannot contain yet: exposure it has taken on since the snapshot.
#:   capacity = limit - published figure - own exposure added since
#: New exposure is refused when capacity is used up, and a single order is
#: refused when it is larger than the capacity left.
#:   L5_ACCOUNT_DRAWDOWN_REQUIRED=1  a publisher that gives no drawdown
#:       block, or has the limit off, is refused (unset: such a publisher
#:       is not a refusal -- the earlier behaviour).
DRAWDOWN_REQUIRED_ENV = "L5_ACCOUNT_DRAWDOWN_REQUIRED"


def drawdown(risk: Mapping[str, Any], *, own_at_risk: Any = None,
             own_added_since: Any = 0, own_resting: Any = None,
             env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """The account drawdown verdict from the published account-risk block,
    as three separate figures:

      realized_drawdown_upper_bound_usd  the published figure less this
          reader's own committed money. It still contains any OTHER
          service's committed money, so it can only overstate what has
          actually been lost.
      own_worst_case_exposure_usd  this reader's resting orders plus
          unpaired filled cost (already inside the published figure).
      capacity_usd  what may still be committed before the limit.

    `own_resting` (LIVE 2026-11-23). The published figure turned out NOT
    to contain resting orders: with $4 to $9 of the sports bot's bids
    resting it stayed at exactly the earlier figure, and moved only when a
    bid filled. Treating resting orders as "already inside" therefore let
    the capacity spring back to the full remainder every time the snapshot
    refreshed. When the caller gives its resting-order dollars here:
      * capacity = limit - published - ALL resting orders - unpaired fills
        newer than the snapshot (`own_added_since` is then unpaired only);
      * the realized figure subtracts only the unpaired fills the snapshot
        has seen, never the resting orders.
    None keeps the earlier arithmetic (resting assumed inside).

    `refusal` is None to allow. Unreadable figures refuse."""
    env = os.environ if env is None else env
    required = str(env.get(DRAWDOWN_REQUIRED_ENV, "") or "").strip() == "1"
    pd = risk.get("portfolio_drawdown") if isinstance(risk, Mapping) else None
    if not isinstance(pd, Mapping):
        return {"state": "NOT_PUBLISHED", "refusal":
                "ACCOUNT_DRAWDOWN_NOT_PUBLISHED" if required else None}
    state = str(pd.get("state") or "")
    if state == "OFF":
        return {"state": "OFF", "refusal":
                "ACCOUNT_DRAWDOWN_OFF_AT_PUBLISHER" if required else None}
    if state != "ON":
        return {"state": state or "UNKNOWN",
                "refusal": "ACCOUNT_DRAWDOWN_%s" % (state or "UNKNOWN")}
    dd, mx = _dec(pd.get("drawdown_usd")), _dec(pd.get("max_drawdown_usd"))
    if dd is None or mx is None or mx <= 0:
        return {"state": "ON", "refusal": "ACCOUNT_DRAWDOWN_UNREADABLE"}
    added = _dec(own_added_since)
    if added is None:
        return {"state": "ON", "refusal": "ACCOUNT_DRAWDOWN_OWN_UNREADABLE"}
    added = max(D(0), added)
    own = _dec(own_at_risk) if own_at_risk is not None else None
    if own is not None and own < 0:
        own = None
    rest = None
    if own_resting is not None:
        rest = _dec(own_resting)
        if rest is None or rest < 0:
            return {"state": "ON",
                    "refusal": "ACCOUNT_DRAWDOWN_OWN_UNREADABLE"}
    capacity = mx - dd - added - (rest or D(0))
    if rest is None:
        realized = None if own is None else max(D(0), dd - own)
    else:
        # unpaired fills the snapshot has already seen
        seen = None if own is None else max(D(0), own - rest - added)
        realized = None if seen is None else max(D(0), dd - seen)
    out = {"state": "ON", "max_drawdown_usd": str(mx),
           "committed_and_realized_usd": str(dd),
           "own_worst_case_exposure_usd": None if own is None else str(own),
           "own_resting_orders_usd": None if rest is None else str(rest),
           "resting_counted_separately": rest is not None,
           "realized_drawdown_upper_bound_usd":
               None if realized is None else str(realized),
           "own_added_since_snapshot_usd": str(added),
           "capacity_usd": str(capacity), "refusal": None}
    if capacity <= 0:
        out["refusal"] = "ACCOUNT_DRAWDOWN_LIMIT"
    elif pd.get("refusal") and not str(pd.get("refusal")).startswith(
            "PORTFOLIO_DRAWDOWN_LIMIT"):
        # the publisher refuses for a reason other than the figure itself
        # (value unavailable, limit misconfigured): so does the reader
        out["refusal"] = "ACCOUNT_DRAWDOWN_PUBLISHER_REFUSES"
        out["publisher_refusal"] = str(pd.get("refusal"))[:80]
    return out


def capacity_allows(verdict: Mapping[str, Any], order_usd: Any) -> bool:
    """May one more order of this worst-case value be committed? True when
    the publisher gives no drawdown figure and none is required (nothing to
    measure against); otherwise the order must fit the capacity left."""
    dd = verdict.get("drawdown") if isinstance(verdict, Mapping) else None
    if not isinstance(dd, Mapping) or dd.get("state") != "ON":
        return not (isinstance(dd, Mapping) and dd.get("refusal"))
    cap, need = _dec(dd.get("capacity_usd")), _dec(order_usd)
    if cap is None or need is None:
        return False
    return need <= cap


class RiskReader:
    """Reads the account-risk document on its own thread, so the trading
    loop never waits on it (owner 2026-11-23: "I want the account-risk read
    moved off the execution loop ... A stale or unavailable account-risk
    snapshot should block new orders, without preventing cancellations").
    The loop only ever looks at the last snapshot and its age."""

    def __init__(self, url: Callable[[], str], every_s: float = 5.0,
                 fetch: Optional[Callable[[str], Any]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self._url, self._every, self._fetch = url, max(1.0, every_s), fetch
        self._clock = clock
        self._snap: Dict[str, Any] = {"doc": None, "at": None, "err": None,
                                      "tries": 0}
        self.stop = False

    def refresh_once(self) -> None:
        url = (self._url() or "").strip()
        snap = dict(self._snap, tries=int(self._snap["tries"]) + 1)
        if not url:
            snap.update(err="ACCOUNT_RISK_URL_NOT_SET")
        else:
            try:
                doc = (self._fetch or fetch_json)(url)
                snap.update(doc=doc, at=self._clock(), err=None)
            except BaseException as exc:                 # noqa: BLE001
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                # the last good document is kept; its age keeps growing
                snap.update(err="ACCOUNT_RISK_UNREADABLE:%s"
                            % type(exc).__name__)
        self._snap = snap                    # one atomic reference swap

    def snapshot(self) -> Dict[str, Any]:
        s = self._snap
        age = None if s["at"] is None else max(0.0, self._clock() - s["at"])
        return {"doc": s["doc"], "age_s": age, "err": s["err"],
                "tries": s["tries"]}

    def start(self) -> "RiskReader":
        import threading

        def run() -> None:
            while not self.stop:
                try:
                    self.refresh_once()
                except Exception:                        # noqa: BLE001
                    pass
                time.sleep(self._every)
        threading.Thread(target=run, daemon=True,
                         name="account-risk-reader").start()
        return self


def evaluate(doc: Any, *, now: dt.datetime, own_unaccounted: Any = 0,
             own_at_risk: Any = None, own_added_since: Any = 0,
             own_resting: Any = None
             ) -> Dict[str, Any]:
    """The account-wide loss verdict from an already-fetched document."""
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=reason)

    risk = doc.get("account_risk") if isinstance(doc, Mapping) else None
    if not isinstance(risk, Mapping):
        return no("ACCOUNT_RISK_NOT_PUBLISHED")
    try:
        as_of = dt.datetime.fromisoformat(
            str(doc.get("as_of_utc")).replace("Z", "+00:00"))
        age = (now - as_of).total_seconds()
    except (TypeError, ValueError):
        return no("ACCOUNT_RISK_UNDATED")
    if age > RISK_MAX_AGE_S or age < -5:
        return no("ACCOUNT_RISK_STALE", age_s=round(age, 1))
    if not risk.get("readable"):
        return no("ACCOUNT_RISK_SAYS_UNREADABLE", why=risk.get("reason"))
    day, halt = (_dec(risk.get("utc_day_realized_usd")),
                 _dec(risk.get("daily_halt_usd")))
    life, cum = (_dec(risk.get("lifetime_realized_usd")),
                 _dec(risk.get("cumulative_loss_ceiling_usd")))
    if None in (day, halt, life, cum):
        return no("ACCOUNT_RISK_FIGURES_UNREADABLE")
    if str(risk.get("utc_day")) != now.strftime("%Y-%m-%d"):
        return no("ACCOUNT_RISK_FOR_ANOTHER_DAY", utc_day=risk.get("utc_day"))
    own = _dec(own_unaccounted)
    if own is None:
        return no("OWN_LOSSES_UNREADABLE")
    add = min(D(0), own)
    day_all, life_all = day + add, life + add
    room = min(halt + day_all, cum + life_all)
    out = {"utc_day_realized_usd": str(day_all), "daily_halt_usd": str(halt),
           "lifetime_realized_usd": str(life_all),
           "cumulative_loss_ceiling_usd": str(cum),
           "own_losses_not_yet_in_account_ledger_usd": str(add),
           "loss_room_usd": str(room), "age_s": round(age, 1)}
    if day_all <= -halt:
        return no("ACCOUNT_DAILY_LOSS_HALT", **out)
    if -life_all >= cum:
        return no("ACCOUNT_CUMULATIVE_LOSS_CEILING", **out)
    dd = drawdown(risk, own_at_risk=own_at_risk,
                  own_added_since=own_added_since, own_resting=own_resting)
    out["drawdown"] = dd
    if dd.get("refusal"):
        return no(str(dd["refusal"]), **out)
    return dict(out, ok=True, reason=None)


def account_risk(*, url: str, now: dt.datetime, own_unaccounted: Any = 0,
                 fetch: Optional[Callable[[str], Any]] = None
                 ) -> Dict[str, Any]:
    """Fetch the published document and evaluate it. Fails closed."""
    if not url:
        return {"ok": False, "reason": "ACCOUNT_RISK_URL_NOT_SET",
                "env": RISK_URL_ENV}
    try:
        doc = (fetch or fetch_json)(url)
    except BaseException as exc:                         # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"ok": False,
                "reason": "ACCOUNT_RISK_UNREADABLE:%s" % type(exc).__name__}
    return evaluate(doc, now=now, own_unaccounted=own_unaccounted)


def retired_markets(doc: Any) -> set:
    """Markets the publishing ledger has already booked (so a reader does
    not count its own result for them twice)."""
    risk = doc.get("account_risk") if isinstance(doc, Mapping) else None
    if not isinstance(risk, Mapping):
        return set()
    out = {str(m) for m in (risk.get("retired_markets") or [])}
    # `retired_markets` is published TRUNCATED (sorted by slug, last 400),
    # so a market booked today can be missing from it. Today's results map
    # names every market inside today's figure; only today's marks are
    # added by the reader, so this is the set that prevents counting an
    # already-booked loss twice (2 Dec: -1.39 added over the ledger's -1.42).
    rr = risk.get("retired_results_utc_day")
    res = rr.get("results") if isinstance(rr, Mapping) else None
    if isinstance(res, Mapping):
        out |= {str(m) for m in res}
    return out


def account_cap(env: Optional[Mapping[str, str]] = None) -> Optional[D]:
    env = os.environ if env is None else env
    cap = _dec(env.get(ACCOUNT_CAP_ENV))
    return cap if cap is not None and cap >= 0 else None


def account_lanes(env: Optional[Mapping[str, str]] = None) -> Optional[int]:
    """Unset is one lane; anything that is not 1..16 refuses (None), since
    1 is the most permissive answer and a typo must not grant it."""
    env = os.environ if env is None else env
    raw = str(env.get(ACCOUNT_LANES_ENV, "") or "").strip()
    if not raw:
        return 1
    if not raw.isdigit():
        return None
    n = int(raw)
    return n if 1 <= n <= MAX_ACCOUNT_LANES else None


def lane_cap(env: Optional[Mapping[str, str]] = None) -> Optional[D]:
    """This lane's share of the account exposure ceiling, or None."""
    cap, lanes = account_cap(env), account_lanes(env)
    if cap is None or lanes is None:
        return None
    if lanes == 1:
        return cap
    return (cap / D(lanes)).quantize(CENT, rounding=ROUND_DOWN)
