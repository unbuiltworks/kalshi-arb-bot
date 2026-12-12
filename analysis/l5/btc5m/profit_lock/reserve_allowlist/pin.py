"""Compute the env value and pin for L5_ARM_RESERVE_ALLOWLIST. OFFLINE.

  python3 analysis/l5/btc5m/profit_lock/reserve_allowlist/pin.py \
      --campaign-id <L5_EXPERIMENT_ID> --issued 2026-12-13T00:00:00Z \
      --expires 2026-12-14T00:00:00Z

Fills the placeholders of allowlist_template.json, validates the result with
the lane's own loader (same canonical sha256), and prints
L5_ARM_RESERVE_ALLOWLIST=<canonical JSON> and
L5_ARM_RESERVE_ALLOWLIST_SHA256=<hex>. It sets nothing anywhere."""
import argparse
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "..", "..", "..")))
from src import l5_arm_reserve_allowlist as RALLOW  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--campaign-id", required=True)
    ap.add_argument("--issued", required=True)
    ap.add_argument("--expires", required=True)
    a = ap.parse_args()
    with open(os.path.join(HERE, "allowlist_template.json")) as f:
        doc = json.load(f)
    doc.update(campaign_id=a.campaign_id, issued_utc=a.issued,
               expires_utc=a.expires)
    if any("__FILL" in str(v) for v in doc.values()):
        print("placeholder left unfilled", file=sys.stderr)
        return 2
    raw = json.dumps(doc, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=True)
    pin = RALLOW.canonical_sha256(doc)
    issued = dt.datetime.fromisoformat(a.issued.replace("Z", "+00:00"))
    v = RALLOW.load(now=issued, campaign_id=a.campaign_id,
                    env={RALLOW.ALLOWLIST_ENV: raw, RALLOW.SHA256_ENV: pin})
    if not v.get("ok"):
        print("allowlist refused by the lane's loader: %s" % v.get("reason"),
              file=sys.stderr)
        return 1
    print("%s=%s" % (RALLOW.ALLOWLIST_ENV, raw))
    print("%s=%s" % (RALLOW.SHA256_ENV, pin))
    return 0


if __name__ == "__main__":
    sys.exit(main())
