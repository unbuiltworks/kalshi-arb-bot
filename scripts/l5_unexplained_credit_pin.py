"""Print the canonical JSON and sha256 pin for L5_ACCOUNT_UNEXPLAINED_CREDIT.

Offline; reads nothing. Default: the single owner-directed entry, the 0.82
residual of positive TRANSFER cash rows (25.92) over PAID earnings (25.10)
after the 2026-09-06 goodwill classification. The publisher re-checks it on
every snapshot and refuses it once the residual or the cash identity moves.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from src import l5_account_journal as AJ  # noqa: E402
from src import l5_account_snapshot as SNAP  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--amount", default="0.82")
    ap.add_argument("--as-of", default="transfers_positive=25.92 rows=13 "
                    "paid=25.10 residual=0.82 after goodwill 2026-09-06 10.00")
    a = ap.parse_args()
    entries = [{"amount_usd": a.amount, "class": AJ.UNEXPLAINED_CLASS,
                "basis": AJ.UNEXPLAINED_BASIS, "as_of": a.as_of}]
    print("%s=%s" % (AJ.UNEXPLAINED_CREDIT_ENV, SNAP.canonical_json(entries)))
    print("%s=%s" % (AJ.UNEXPLAINED_CREDIT_SHA_ENV,
                     AJ.apply_list_sha256(entries)))


if __name__ == "__main__":
    main()
