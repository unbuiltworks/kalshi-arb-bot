"""C6 ablation entry point: per-variant metrics table for a directory of window tapes.

Offline: simulated venue only, no network, no credentials, no account data (the table holds simulated fills of
public book tapes only). Runs the harness tests/test_l5_btc5m_c6_ablation.py::test_ablation_full under pytest
(so the suite's isolation fixtures give it its own temporary reservation file, auth ledger and halt stand-in),
then prints the table. Tape format: analysis/l5/btc5m/c6_integrated/ABLATION_TAPE_FORMAT.md.

  python scripts/l5_btc5m_c6_ablation.py TAPE_DIR [--with-synthetic] [--json OUT.json]

By default only the tapes in TAPE_DIR are used (diagnostic; no parameter is tuned on them).
"""
import argparse
import json
import os
import sys
import tempfile
from collections import OrderedDict
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def table(rows):
    out = []
    for fm in ("CENTRAL", "PESSIMISTIC"):
        out.append("## fill model %s" % fm)
        out.append("| arm | windows | traded | net total | net/window | net/traded | vs C5 | initial pair | "
                   "accumulation vs hold-initial | residual | capital util | steps blocked % | submits | cancels | "
                   "reprices | adverse prevented n/$ | profitable sacrificed n/$ |")
        out.append("|" + "---|" * 17)
        arms = list(OrderedDict.fromkeys(r["arm"] for r in rows))
        for a in arms:
            rs = [r for r in rows if r["arm"] == a and r["fill_model"] == fm]
            if not rs:
                continue
            tr = [r for r in rs if r["traded"]]

            def s(k):
                return sum(D(str(r.get(k) or 0)) for r in rs)
            q = D("0.0001")
            steps = sum(r["steps"] for r in rs) or 1
            out.append("| %s | %d | %d | %s | %s | %s | %s | %s | %s | %s | %s | %d | %d | %d | %d | %s/%s | %s/%s |" % (
                a, len(rs), len(tr), s("net").quantize(q), (s("net") / len(rs)).quantize(q),
                (s("net") / len(tr)).quantize(q) if tr else "n/a", s("incremental_net_vs_C5").quantize(q),
                s("initial_pair_profit").quantize(q), s("accumulation_incremental").quantize(q),
                s("residual_pnl").quantize(q), (s("capital_utilisation") / len(rs)).quantize(D("0.01")),
                round(100 * sum(r["steps_blocked"] for r in rs) / steps), sum(r["submits"] for r in rs),
                sum(r["cancels"] for r in rs), sum(r["reprices"] for r in rs),
                s("adverse_prevented_n"), s("adverse_prevented_usd").quantize(q),
                s("profitable_sacrificed_n"), s("profitable_sacrificed_usd").quantize(q)))
        out.append("")
    out.append("Per window (CENTRAL), net by arm:")
    for w in sorted({r["window"] for r in rows}):
        out.append("  %s: %s" % (w, ", ".join("%s %s" % (r["arm"], D(r["net"]).quantize(D("0.0001")))
                                          for r in rows if r["window"] == w and r["fill_model"] == "CENTRAL")))
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("tapes")
    ap.add_argument("--with-synthetic", action="store_true")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    import pytest
    with tempfile.TemporaryDirectory() as td:
        outp = os.path.join(td, "abl.json")
        os.environ["L5_C6_ABLATION_WINDOWS"] = str(Path(a.tapes).resolve())
        os.environ["L5_C6_ABLATION_OUT"] = outp
        os.environ["L5_C6_ABLATION_TAPES_ONLY"] = "0" if a.with_synthetic else "1"
        rc = pytest.main(["-q", "-p", "no:cacheprovider", "--basetemp", os.path.join(td, "bt"),
                          str(ROOT / "tests" / "test_l5_btc5m_c6_ablation.py") + "::test_ablation_full"])
        if rc != 0 or not os.path.exists(outp):
            print("ABLATION_FAILED rc=%s" % rc, file=sys.stderr)
            return 1
        rows = json.load(open(outp))
        if a.json:
            Path(a.json).write_text(json.dumps(rows, indent=0))
    print(table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
