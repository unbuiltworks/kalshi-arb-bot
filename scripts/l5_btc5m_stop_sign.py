"""Mint a BTC5m stop-after-window request, or a resume token. OWNER SIDE.

NOT in any deployed image: minting must not be possible from inside one.
Runs offline; contacts nothing. The secret is read from the environment
variable L5_BTC5M_STOP_SECRET (never from the command line, never printed).

  python3 -m scripts.l5_btc5m_stop_sign stop \
      --campaign-id <the lane's L5_EXPERIMENT_ID> --reason "<why>"
    prints the JSON to put in the WATCHDOG variable
    L5_WATCHDOG_BTC5M_STOP_REQUEST (or to POST), and its digest.

  python3 -m scripts.l5_btc5m_stop_sign resume \
      --stop-digest <digest the lane acknowledged> \
      --new-campaign-id <the NEXT campaign's L5_EXPERIMENT_ID>
    prints the values for the LANE variables L5_BTC5M_STOP_RESUME_EXPECT
    and L5_BTC5M_STOP_RESUME_TOKEN.

A stop request can only stop. A resume token only removes one finished
stop, named by digest, for one new campaign id; it arms nothing.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import secrets
import sys

from src import l5_btc5m_stop_protocol as SP

SECRET_ENV = "L5_BTC5M_STOP_SECRET"


def build_stop(campaign_id: str, reason: str, secret: str, *,
               nonce: str = "", issued_utc: str = "") -> dict:
    req = {"action": SP.ACTION_STOP, "campaign_id": str(campaign_id).strip(),
           "nonce": nonce or secrets.token_hex(12),
           "issued_utc": issued_utc or dt.datetime.now(
               dt.timezone.utc).replace(microsecond=0).isoformat(),
           "reason": str(reason).strip()}
    req[SP.MAC_FIELD] = SP.sign(req, secret)
    ok, why = SP.shape(req)
    if not ok:
        raise ValueError(why)
    return req


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stop")
    s.add_argument("--campaign-id", required=True)
    s.add_argument("--reason", required=True)
    r = sub.add_parser("resume")
    r.add_argument("--stop-digest", required=True)
    r.add_argument("--new-campaign-id", required=True)
    a = ap.parse_args(argv)
    secret = SP.usable_secret(os.environ.get(SECRET_ENV))
    if secret is None:
        print("%s is not set (or shorter than %d characters)"
              % (SECRET_ENV, SP.MIN_SECRET), file=sys.stderr)
        return 2
    if a.cmd == "stop":
        req = build_stop(a.campaign_id, a.reason, secret)
        print(json.dumps({
            "L5_WATCHDOG_BTC5M_STOP_REQUEST": json.dumps(
                req, sort_keys=True, separators=(",", ":")),
            "digest": SP.digest(req)}, indent=1))
        return 0
    print(json.dumps({
        "L5_BTC5M_STOP_RESUME_EXPECT": a.stop_digest.strip(),
        "L5_BTC5M_STOP_RESUME_TOKEN": SP.resume_token(
            a.stop_digest.strip(), a.new_campaign_id.strip(), secret),
        "for_campaign_id": a.new_campaign_id.strip()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
