"""Print the canonical JSON and sha256 pin for L5_ACCOUNT_TRANSFER_CLASSIFY.

Offline; reads nothing. Default: the single owner-stated goodwill entry
(2026-09-06, 10.00, GOODWILL_VENUE_CREDIT). Pass --date/--amount to change.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from src import l5_account_journal as AJ  # noqa: E402
from src import l5_account_snapshot as SNAP  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-09-06")
    ap.add_argument("--amount", default="10.00")
    ap.add_argument("--class", dest="cls", default=AJ.GOODWILL)
    a = ap.parse_args()
    entries = [{"date": a.date, "amount_usd": a.amount, "class": a.cls}]
    print("%s=%s" % (AJ.TRANSFER_CLASSIFY_ENV, SNAP.canonical_json(entries)))
    print("%s=%s" % (AJ.TRANSFER_CLASSIFY_SHA_ENV,
                     AJ.apply_list_sha256(entries)))


if __name__ == "__main__":
    main()
