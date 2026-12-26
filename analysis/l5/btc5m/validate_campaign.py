"""OFFLINE validation of one BTC5m campaign authorization. Changes nothing,
calls no venue, touches no deployment.

usage: python3 analysis/l5/btc5m/validate_campaign.py BUILDER_OUT.json
           [--exception EXC.json] [--lifecycle LC.json] [--now ISO]
           [--running RUNNING_LIFECYCLE.json]

BUILDER_OUT.json is arm_campaign_v2.py's output (its `phase1_set_paused`
is read) or a plain {VAR: value} map. Every check uses the SERVICE's own
parsers: PMODE.parse_envelope, X.campaign_loss_verdict, the runner's
ceiling_allowance, and l5_btc5m_lifecycle.parse_doc. Exit 0 only when
every check passes. A campaign is prepared this way while another runs;
--running refuses any overlap with the running one's lifecycle document.
"""
import argparse
import datetime as dt
import json
import os
import sys
from typing import Any, Dict, List, Mapping, Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))
from src import l5_btc5m_execution as X          # noqa: E402
from src import l5_btc5m_lifecycle as LC         # noqa: E402
from src import l5_btc5m_runner as RUN           # noqa: E402
from src import l5_persistent_mode as PMODE      # noqa: E402

UTC = dt.timezone.utc
STEP = dt.timedelta(seconds=LC.WINDOW_S)
APPROVAL_KEYS = ("L5_CAMPAIGN_APPROVAL_BTC5M", "L5_CAMPAIGN_APPROVAL")


def _t(v: Any) -> Optional[dt.datetime]:
    return LC._utc(v)


def validate(variables: Mapping[str, Any], exception: Any, now: dt.datetime,
             lifecycle: Any = None, running: Any = None) -> Dict[str, Any]:
    """PURE. {"ok", "checks": {name: True | reason}}."""
    v = dict(variables.get("phase1_set_paused") or variables)
    c: Dict[str, Any] = {}

    def j(raw: Any) -> Any:
        if isinstance(raw, Mapping) or raw is None:
            return raw
        try:
            return json.loads(raw) if str(raw).strip() else None
        except (TypeError, ValueError):
            return "UNREADABLE"

    appr = j(next((v[k] for k in APPROVAL_KEYS if v.get(k)), None))
    halt = j(v.get(X.CAMPAIGN_LOSS_HALT_ENV))
    lc_raw = lifecycle if lifecycle is not None else v.get(LC.LIFECYCLE_ENV)
    lc = LC.parse_doc(json.dumps(lc_raw) if isinstance(lc_raw, Mapping)
                      else lc_raw)
    exc = j(exception if exception is not None
            else v.get(RUN.CEILING_ALLOWANCE_ENV))
    if isinstance(exc, Mapping) and RUN.CEILING_ALLOWANCE_ENV in exc:
        exc = j(exc[RUN.CEILING_ALLOWANCE_ENV])    # exception-builder output

    # 1. window list
    starts: List[dt.datetime] = []
    if not isinstance(appr, Mapping):
        c["approval"] = "APPROVAL_MISSING_OR_UNREADABLE"
    else:
        starts = sorted(t for t in (_t(x) for x in appr.get("window_starts")
                                    or ()) if t is not None)
        ok = (starts and len(starts) == len(appr.get("window_starts"))
              and appr.get("max_windows") == len(starts)
              and all(b - a == STEP for a, b in zip(starts, starts[1:]))
              and all(t.timestamp() % LC.WINDOW_S == 0 for t in starts))
        c["window_list"] = True if ok else "WINDOW_LIST_INCOHERENT"
        ae, ai = _t(appr.get("expires_utc")), _t(appr.get("issued_utc"))
        c["approval_expiry"] = (
            True if ae and starts and ae >= starts[-1] + STEP and now < ae
            else "APPROVAL_EXPIRES_BEFORE_LAST_WINDOW_OR_PASSED")
        c["approval_issued"] = (True if ai and ai <= now
                                else "APPROVAL_NOT_YET_ISSUED")
    if not starts:
        return {"ok": False, "checks": c}
    first, end = starts[0], starts[-1] + STEP
    c["not_in_past"] = True if now < first else "FIRST_WINDOW_ALREADY_STARTED"

    # 2. envelope: valid at every window start
    dep = v.get(PMODE.DEPLOYMENT_ENV)
    bad = [t.isoformat() for t in starts
           if not PMODE.parse_envelope(v.get(PMODE.ENVELOPE_ENV),
                                       deployment=dep, now=t).get("ok")]
    c["envelope_every_window"] = True if not bad else {"invalid_at": bad}
    na = _t(v.get(X.NOT_AFTER_ENV))
    c["not_after"] = True if na and na >= end else "NOT_AFTER_BEFORE_END"

    # 3. loss halt: valid at first and last window, never reset at 00:00
    if not isinstance(halt, Mapping):
        c["loss_halt"] = "LOSS_HALT_MISSING_OR_UNREADABLE"
    else:
        cid = halt.get("campaign_id")
        for lab, t in (("first", first), ("last", starts[-1])):
            r = X.campaign_loss_verdict(halt, {}, t + dt.timedelta(seconds=5))
            c["loss_halt_%s_window" % lab] = r.get("ok") or r.get("reason")
        #: a loss settled before a 00:00 UTC inside the campaign must still
        #: count after it (the campaign figure has no daily reset)
        mid = next((t for t in starts if t.hour == 0 and t.minute == 0),
                   None)
        if mid is not None:
            hist = {"probe-mkt": {"at": mid - dt.timedelta(seconds=60),
                                  "pnl": X.D(halt.get("max_loss_usd"))}}
            r = X.campaign_loss_verdict(
                dict(halt, venue_results={"probe-mkt":
                                          str(-X.D(halt.get("max_loss_usd")))}),
                {"probe-mkt": dict(hist["probe-mkt"],
                                   pnl=-X.D(halt.get("max_loss_usd")))},
                mid + dt.timedelta(seconds=5))
            c["loss_halt_no_midnight_reset"] = (
                True if not r.get("ok") else "LOSS_BUDGET_RESET_AT_MIDNIGHT")

        # 4. exception (optional, but if present must be exact)
        if exc is None:
            c["exception"] = "NOT_SET"
        elif not isinstance(exc, Mapping):
            c["exception"] = "EXCEPTION_UNREADABLE"
        else:
            env = {RUN.CEILING_ALLOWANCE_ENV: json.dumps(exc),
                   X.CAMPAIGN_LOSS_HALT_ENV: json.dumps(halt)}
            anchor = X.D(str(exc.get("anchor_lifetime_usd", "0")))
            c["exception_campaign_id"] = (
                True if exc.get("campaign_id") == cid
                else "EXCEPTION_FOR_ANOTHER_CAMPAIGN")
            bad = {}
            for t in (first, starts[-1] + dt.timedelta(seconds=290)):
                r = RUN.ceiling_allowance(anchor, t, env=env)
                if not r.get("ok"):
                    bad[t.isoformat()] = r.get("why")
            c["exception_covers_campaign"] = True if not bad else bad
            ee = _t(exc.get("expires_utc"))
            after = RUN.ceiling_allowance(
                anchor, (ee or end) + dt.timedelta(days=1), env=env)
            c["exception_not_extended_past_expiry"] = (
                True if after.get("why") == "EXPIRED"
                else "EXCEPTION_STILL_VALID_AFTER_EXPIRY")
        # 5. lifecycle document (optional: unset == today's behaviour)
        if lc.get("reason") == "NOT_SET":
            c["lifecycle"] = "NOT_SET"
        elif not lc.get("ok"):
            c["lifecycle"] = "LIFECYCLE_%s" % lc.get("reason")
        else:
            d = lc["doc"]
            c["lifecycle_campaign_id"] = (True if d["campaign_id"] == cid
                                          else "LIFECYCLE_FOR_ANOTHER_CAMPAIGN")
            c["lifecycle_window"] = (
                True if d["start"] == first and d["end"] == end
                else "LIFECYCLE_WINDOW_DIFFERS_FROM_APPROVAL")
            caps = {"approval": _t(appr.get("expires_utc")),
                    "loss_halt": _t(halt.get("expires_utc")),
                    "not_after": na}
            if isinstance(exc, Mapping):
                caps["exception"] = _t(exc.get("expires_utc"))
            short = sorted(k for k, x in caps.items() if not x or x < d["end"])
            c["lifecycle_within_every_expiry"] = True if not short else short
    if running is not None:
        r = LC.parse_doc(json.dumps(running) if isinstance(running, Mapping)
                         else running)
        c["no_overlap_with_running"] = (
            True if r.get("ok") and r["doc"]["end"] <= first
            else "OVERLAPS_RUNNING_CAMPAIGN")
    soft = {"exception": "NOT_SET", "lifecycle": "NOT_SET"}
    ok = all(x is True or soft.get(k) == x for k, x in c.items())
    return {"ok": ok, "first": first.isoformat(), "end": end.isoformat(),
            "checks": c}


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("builder_out")
    p.add_argument("--exception")
    p.add_argument("--lifecycle")
    p.add_argument("--running")
    p.add_argument("--now")
    a = p.parse_args(argv)

    def load(path: Optional[str]) -> Any:
        if not path:
            return None
        with open(path) as f:
            return json.load(f)
    now = _t(a.now) if a.now else dt.datetime.now(UTC)
    out = validate(load(a.builder_out), load(a.exception), now,
                   lifecycle=load(a.lifecycle), running=load(a.running))
    print(json.dumps(out, indent=1, default=str))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
