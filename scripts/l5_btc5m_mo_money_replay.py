"""Offline PAPER replay of the MO MONEY proposer on recorded quote tapes (issue #260).

    python -m scripts.l5_btc5m_mo_money_replay --quotes analysis/.../quotes.jsonl \
        [--won won.json] [--variants variants.json] [--fill-rule ask_through] [--arrival-s 0.25] \
        [--fee 0] [--out report.json]

`--won`: {"slug": "UP"|"DOWN"} for the starts whose settlement is known; without it every start's net
is unknown and only payoffs, activity and audit results are reported. `--variants`: {name: config
JSON object} (default: the presets of the paper adapter with research sizes). Reads files, writes one
JSON report; touches no venue, no credential and no service. Every figure is a modelled fill under the
stated rule, never a result.
"""
import argparse
import json
import sys

from src import l5_btc5m_mo_money_paper as P

RESEARCH_SIZES = {"entry_qty": 100, "add_qty": 50, "max_side_qty": 300}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quotes", required=True, help="pmus quote recorder JSONL (slug, t, bid, ask)")
    ap.add_argument("--won", help="JSON {slug: UP|DOWN}")
    ap.add_argument("--variants", help="JSON {name: config object}")
    ap.add_argument("--fill-rule", default="ask_through", choices=P.FILL_RULES)
    ap.add_argument("--arrival-s", default="0.25")
    ap.add_argument("--cancel-s", default="0.25")
    ap.add_argument("--fee", default="0", help="modelled maker fee per share")
    ap.add_argument("--limit", type=int, default=0, help="only the first N starts")
    ap.add_argument("--out", help="write the full JSON report here")
    a = ap.parse_args(argv)
    won = json.load(open(a.won)) if a.won else None
    tapes = list(P.load_quotes_jsonl(a.quotes, won).values())
    if a.limit:
        tapes = tapes[:a.limit]
    variants = (json.load(open(a.variants)) if a.variants
                else {name: dict(raw, **RESEARCH_SIZES) for name, raw in P.PRESETS.items()})
    out = P.compare(tapes, variants, fill_rule=a.fill_rule, arrival_s=a.arrival_s, cancel_s=a.cancel_s, fee=a.fee)
    print(P.table(out))
    for name, s in out.items():
        if s.get("audit_findings"):
            print("AUDIT FINDINGS in %s: %d starts" % (name, len(s["audit_findings"])), file=sys.stderr)
    if a.out:
        with open(a.out, "w") as fh:
            json.dump({"quotes": a.quotes, "starts": len(tapes), "variants": out}, fh, indent=1, default=str)
        print("wrote", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
