"""Pulls recordings back from the recorder service (read-only, incremental).

  L5_REC_TOKEN=<token> python3 deploy/l5_recorder/rec_fetch.py \
      https://<service>.up.railway.app <out_dir> [--legacy <legacy_dir>]

Downloads every closed file (`*.jsonl.gz`) that is missing or has a
different size locally; `--parts` also takes the files still being written.
`--legacy DIR` then unpacks the tree into the layouts the replay scripts
were written against:
  DIR/rec/cross_venue_*.jsonl          (src/pmus_directional_backtest.py)
  DIR/rec_soccer/cross_venue_*.jsonl   (scripts/pmus_soccer_replay.py)
  DIR/rec_mkts/mkts_*.jsonl            (analysis/l5/sports/market_types/replay.py)
  DIR/crw3/{books,incent,mkt,qinc,index_1s}.jsonl   (crypto an_*.py)
`rec_fetch.py --unpack <data_dir> <legacy_dir>` does only the unpack step."""
import json
import os
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rec_common as C  # noqa: E402

LEGACY = {"sports": "rec", "soccer": "rec_soccer", "mkts": "rec_mkts"}


def unpack(src, dst):
    """-> {stream: rows}."""
    counts = {}
    for rec, sub in LEGACY.items():
        d = os.path.join(src, rec)
        for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if ".jsonl" not in n:
                continue
            os.makedirs(os.path.join(dst, sub), exist_ok=True)
            out = os.path.join(dst, sub, n.split(".jsonl")[0] + ".jsonl")
            with open(out, "w") as fh:
                for r in C.read_jsonl(os.path.join(d, n)):
                    fh.write(json.dumps(r) + "\n")
                    counts[rec] = counts.get(rec, 0) + 1
    d = os.path.join(src, "crypto")
    if os.path.isdir(d):
        os.makedirs(os.path.join(dst, "crw3"), exist_ok=True)
        for k in ("books", "incent", "mkt", "qinc", "index_1s"):
            with open(os.path.join(dst, "crw3", k + ".jsonl"), "w") as fh:
                for n in sorted(os.listdir(d)):
                    if n.startswith(k + "_2") and ".jsonl" in n:
                        for r in C.read_jsonl(os.path.join(d, n)):
                            fh.write(json.dumps(r) + "\n")
                            counts[k] = counts.get(k, 0) + 1
    return counts


def fetch(base, out, parts=False):
    tok = os.environ["L5_REC_TOKEN"]
    hdr = {"Authorization": "Bearer " + tok, "User-Agent": C.UA}

    def get(path):
        return urllib.request.urlopen(urllib.request.Request(
            base.rstrip("/") + path, headers=hdr), timeout=120)
    files = json.load(get("/files"))["files"]
    n = 0
    for f in files:
        if f["path"].endswith(".part") and not parts:
            continue
        dst = os.path.join(out, f["path"])
        if os.path.exists(dst) and os.path.getsize(dst) == f["size"] \
                and not f["path"].endswith(".part"):
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with get("/files/" + urllib.parse.quote(f["path"])) as r, \
                open(dst + ".tmp", "wb") as fh:
            while True:
                b = r.read(1 << 16)
                if not b:
                    break
                fh.write(b)
        os.replace(dst + ".tmp", dst)
        n += 1
    return n, len(files)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "--unpack":
        print(unpack(a[1], a[2]))
    else:
        got, listed = fetch(a[0], a[1], parts="--parts" in a)
        print("downloaded %d of %d listed" % (got, listed))
        if "--legacy" in a:
            print(unpack(a[1], a[a.index("--legacy") + 1]))
