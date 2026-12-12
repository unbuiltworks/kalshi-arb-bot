#!/usr/bin/env python3
"""BTC5m production-readiness check: every submission gate, all blockers
at once (src/l5_btc5m_readiness.py). READ-ONLY and offline: arms nothing,
calls no venue, never prints a token or session-id value.

  python3 scripts/l5_btc5m_readiness.py --env-json arm_set.json \
      [--env-json lane_constants.json] [--market <slug>] [--now <utc>] \
      [--simulate-session-id DUMMY] [--fleet-approval-mapping]

With no --env-json the process environment is checked. Several files are
merged in order. --simulate-session-id sets PMUS_Q1_SESSION_ID to a dummy
and resolves the `${{PMUS_Q1_SESSION_ID}}` reference to it (simulation
only). --fleet-approval-mapping copies L5_CAMPAIGN_APPROVAL_BTC5M into
L5_CAMPAIGN_APPROVAL when the latter is absent, as the fleet does for the
lane's child. --market defaults to the approval's first window and --now
to one second after its start. Exit 0 = ready, 2 = blockers.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src import l5_btc5m_readiness as READY  # noqa: E402

UTC = dt.timezone.utc
REF = "${{PMUS_Q1_SESSION_ID}}"


def _slug(t: dt.datetime) -> str:
    return "cpc-btc-updown-5m-%s" % t.strftime("%Y-%m-%d-%H%Mz").lower()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--env-json", action="append", default=[])
    ap.add_argument("--market", default=None)
    ap.add_argument("--now", default=None)
    ap.add_argument("--simulate-session-id", default=None)
    ap.add_argument("--fleet-approval-mapping", action="store_true")
    a = ap.parse_args(argv)
    env = None
    if a.env_json:
        env = {}
        for p in a.env_json:
            with open(p) as fh:
                d = json.load(fh)
            env.update(d.get("arm_set", d) if isinstance(d, dict) else {})
        env = {k: ("" if v is None else str(v)) for k, v in env.items()}
        if a.simulate_session_id:
            env["PMUS_Q1_SESSION_ID"] = a.simulate_session_id
            for k, v in list(env.items()):
                if v == REF:
                    env[k] = a.simulate_session_id
        if a.fleet_approval_mapping and not env.get("L5_CAMPAIGN_APPROVAL"):
            if env.get("L5_CAMPAIGN_APPROVAL_BTC5M"):
                env["L5_CAMPAIGN_APPROVAL"] = env["L5_CAMPAIGN_APPROVAL_BTC5M"]
    src = env if env is not None else os.environ
    market = a.market
    now = None
    if a.now:
        now = dt.datetime.fromisoformat(a.now.replace("Z", "+00:00"))
    if market is None or now is None:
        try:
            appr = json.loads(src.get("L5_CAMPAIGN_APPROVAL_BTC5M")
                              or src.get("L5_CAMPAIGN_APPROVAL") or "{}")
            first = dt.datetime.fromisoformat(
                sorted(appr["window_starts"])[0].replace("Z", "+00:00"))
        except (ValueError, KeyError, IndexError, TypeError):
            first = None
        if market is None:
            market = (src.get("L5_BTC5M_MARKET")
                      or (_slug(first) if first else ""))
        if now is None:
            now = (first + dt.timedelta(seconds=1)) if first \
                else dt.datetime.now(UTC)
    if env is not None and not env.get("L5_BTC5M_MARKET"):
        env["L5_BTC5M_MARKET"] = market         # as the runner does per window
    r = READY.evaluate(market=market, now=now, env=env)
    print(json.dumps(r, indent=2, sort_keys=True, default=str))
    return 0 if r["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
