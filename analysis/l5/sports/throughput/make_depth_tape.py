"""Slim a two-venue recording, KEEPING the three displayed US levels per
side and the cumulative traded shares (the "queue" fill model needs them).

    python3 analysis/l5/sports/throughput/make_depth_tape.py OUT.jsonl.gz \
        rec/cross_venue_20261128_*.jsonl

Read-only on its inputs; public market data only (no account data). The
first output row carries every game's kick-off ("starts": {slug: epoch})."""
import datetime as dt
import glob
import gzip
import json
import sys

KEEP = ("slug", "ti", "ib", "ia", "tu", "ub", "ua", "us", "ubq", "uaq",
        "ub3", "ua3", "ush")


def main(out, paths):
    starts = {}
    rows = 0
    with gzip.open(out, "wt", compresslevel=9) as fh:
        body = []
        for p in sorted(x for pat in paths for x in glob.glob(pat)):
            for line in open(p):
                r = json.loads(line)
                if "games" in r:
                    for g in r["games"]:
                        try:
                            starts[g["slug"]] = dt.datetime.fromisoformat(
                                str(g["start"]).replace(" ", "T").replace(
                                    "+00", "+00:00")).timestamp()
                        except Exception:
                            pass
                    continue
                if "slug" not in r or r.get("ub") is None or \
                        r.get("ua") is None:
                    continue
                o = {k: r[k] for k in KEEP if r.get(k) is not None}
                for k in ("ub3", "ua3"):
                    if k in o:
                        o[k] = [[lv[0], round(lv[1])] for lv in o[k]]
                for k in ("ubq", "uaq"):
                    if k in o:
                        o[k] = round(o[k])
                if "ush" in o:
                    o["ush"] = round(float(o["ush"]))
                body.append(json.dumps(o, separators=(",", ":")))
                rows += 1
        fh.write(json.dumps({"games": [], "starts": starts},
                            separators=(",", ":")) + "\n")
        fh.write("\n".join(body) + "\n")
    print(rows, "rows;", len(starts), "kick-offs ->", out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
