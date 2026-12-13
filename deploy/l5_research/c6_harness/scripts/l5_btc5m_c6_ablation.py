"""C6 ablation entry point: per-variant metrics table for a directory of window tapes.

Offline: simulated venue only, no network, no credentials, no account data (the table holds simulated fills of
public book tapes only). Runs the harness tests/test_l5_btc5m_c6_ablation.py::test_ablation_full under pytest
(so the suite's isolation fixtures give it its own temporary reservation file, auth ledger and halt stand-in),
then prints the table. Tape format: analysis/l5/btc5m/c6_integrated/ABLATION_TAPE_FORMAT.md.

  python scripts/l5_btc5m_c6_ablation.py TAPE_DIR [--with-synthetic] [--json OUT.json]
         [--arms-file ARMS.json] [--arm NAME=ARM.json ...] [--only NAME,NAME] [--ref NAME]
         [--parity c4_window_fills.json --parity-arm C4]

An arm is a flag dictionary. "_code_ref": "<sha>" replays that arm on another release's code (a temporary
detached worktree with this harness copied in), e.g. exact C2 (97eec329) or the C4 parity run (9cc8cdf2).

--arm adds an arm defined by a JSON object of environment flags/params (string values), e.g. a C2
reproduction: {"L5_BTC5M_WINWIN_SEED_PARAMS": "{...}", ...}. It is applied on a clean slate (not on top of
C5) unless the object has "_base": "C5". --only restricts the run to those arms (C5 is always kept as the
reference for the "vs C5" columns).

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
        out.append("| arm | windows | traded | net total | net/window | net/traded | vs ref | initial pair profit | initial pair completed | mean first submit s | "
                   "accumulation vs hold-initial | residual | capital util | steps blocked % | submits | cancels | "
                   "reprices | adverse prevented n/$ | profitable sacrificed n/$ |")
        out.append("|" + "---|" * 19)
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
            ft = [D(r["first_submit_t"]) for r in rs if r.get("first_submit_t")]
            out.append("| %s | %d | %d | %s | %s | %s | %s | %s | %d/%d | %s | %s | %s | %s | %d | %d | %d | %d | %s/%s | %s/%s |" % (
                a, len(rs), len(tr), s("net").quantize(q), (s("net") / len(rs)).quantize(q),
                (s("net") / len(tr)).quantize(q) if tr else "n/a", s("incremental_net_vs_C5").quantize(q),
                s("initial_pair_profit").quantize(q), sum(1 for r in rs if r.get("initial_pair_completed")), len(rs),
                (sum(ft) / len(ft)).quantize(D("0.1")) if ft else "n/a", s("accumulation_incremental").quantize(q),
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


def parity(rows, live_path, arm):
    """SIMULATOR PARITY: per window, the arm's simulated fills vs the live campaign's (c4_window_fills.json:
    {"windows": {"1300z": {"fills": [{side, px, qty}], "net_own_oracle": x}}}). Reported: pairing (both sides
    filled) sim vs live and whether it matches, net sim vs live and the difference, fill counts."""
    live = json.loads(Path(live_path).read_text())["windows"]
    out = ["## SIMULATOR PARITY: arm %s vs live (%s)" % (arm, Path(live_path).name),
           "| window | paired live | paired sim | match | net live | net sim | diff | fills live | fills sim |",
           "|---|---|---|---|---|---|---|---|---|"]
    n = m = 0
    dsum = D(0)
    for key in sorted(live):
        lw = live[key]
        rs = [r for r in rows if r["arm"] == arm and r["fill_model"] == "CENTRAL" and key in r["window"]]
        if not rs:
            out.append("| %s | - | NO TAPE | - | - | - | - | %d | - |" % (key, len(lw["fills"])))
            continue
        r = rs[0]
        lp = {f["side"] for f in lw["fills"]} == {"UP", "DOWN"}
        sp = bool(r.get("initial_pair_completed"))
        ln = D(str(lw.get("net_own_oracle") or 0))
        sn = D(str(r["net"]))
        n += 1
        m += lp == sp
        dsum += sn - ln
        q = D("0.0001")
        out.append("| %s | %s | %s | %s | %s | %s | %s | %d | %d |" % (
            key, lp, sp, "yes" if lp == sp else "NO", ln.quantize(q), sn.quantize(q), (sn - ln).quantize(q),
            len(lw["fills"]), r.get("n_fills", len(r.get("fills", [])))))
    out.append("")
    out.append("pairing match %d/%d windows; total net diff (sim - live) %s" % (m, n, dsum.quantize(D("0.0001"))))
    return "\n".join(out)


def _run(tapes, arms, ref, with_synth, td, root):
    """one pytest pass of test_ablation_full over `arms` ({name: env}) with the harness found under `root`."""
    import subprocess
    outp = os.path.join(td, "abl.json")
    env = dict(os.environ)
    env.update({"L5_C6_ABLATION_WINDOWS": str(Path(tapes).resolve()), "L5_C6_ABLATION_OUT": outp,
                "L5_C6_ABLATION_TAPES_ONLY": "0" if with_synth else "1",
                "L5_C6_ABLATION_EXTRA_ARMS": json.dumps(arms), "L5_C6_ABLATION_ARMS": ",".join(arms),
                "L5_C6_ABLATION_REF": ref,
                "L5_C6_ABLATION_SYNTH_FILE": str(ROOT / "analysis/l5/btc5m/c6_ablation/c4_1325z_steps.json")})
    rc = subprocess.call([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--basetemp",
                          os.path.join(td, "bt"), "tests/test_l5_btc5m_c6_ablation.py::test_ablation_full"],
                         cwd=str(root), env=env)
    if rc != 0 or not os.path.exists(outp):
        raise SystemExit("ABLATION_FAILED rc=%s root=%s" % (rc, root))
    return json.load(open(outp))


def _code_root(ref, td):
    """a detached worktree of `ref` (e.g. C2 97eec329, C4 9cc8cdf2) with THIS harness copied in, so an arm can
    be replayed on that release's code instead of today's flags."""
    import shutil
    import subprocess
    wt = os.path.join(td, "ref_" + ref)
    subprocess.check_call(["git", "-C", str(ROOT), "worktree", "add", "-q", "--detach", wt, ref])
    shutil.copy(ROOT / "tests" / "test_l5_btc5m_c6_ablation.py", os.path.join(wt, "tests"))
    return wt


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("tapes")
    ap.add_argument("--with-synthetic", action="store_true")
    ap.add_argument("--json")
    ap.add_argument("--arm", action="append", default=[], help="NAME=ARM.json (one flag dict)")
    ap.add_argument("--arms-file", help='JSON {"NAME": {flag: value, "_base": "C5", "_code_ref": "SHA"}}')
    ap.add_argument("--only", help="comma list: run only these arms (default: all built-in + given arms)")
    ap.add_argument("--ref", default="C5", help="reference arm for the 'vs' columns")
    ap.add_argument("--parity", help="live per-window fills JSON (c4_window_fills.json)")
    ap.add_argument("--parity-arm", help="arm to compare with --parity (e.g. C4)")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(ROOT))
    from tests import test_l5_btc5m_c6_ablation as H
    extra = {}
    if a.arms_file:
        extra.update(json.loads(Path(a.arms_file).read_text()))
    for spec in a.arm:
        name, _, path = spec.partition("=")
        extra[name] = json.loads(Path(path).read_text())
    allarms = dict(H.ARMS)
    for name, env in extra.items():
        env = dict(env)
        base = env.pop("_base", None)
        allarms[name] = dict(H.ARMS[base], **env) if base else env
    if a.only:
        allarms = {k: allarms[k] for k in a.only.split(",")}
    groups = OrderedDict()
    for name, env in allarms.items():
        groups.setdefault(env.get("_code_ref"), OrderedDict())[name] = env
    rows = []
    with tempfile.TemporaryDirectory() as td:
        try:
            for i, (ref, arms) in enumerate(groups.items()):
                sub = os.path.join(td, "g%d" % i)
                os.makedirs(sub)
                root = ROOT if ref is None else _code_root(ref, td)
                rows += _run(a.tapes, arms, a.ref if a.ref in arms else next(iter(arms)), a.with_synthetic,
                             sub, root)
        finally:
            import subprocess
            for ref in groups:
                if ref is not None:
                    subprocess.call(["git", "-C", str(ROOT), "worktree", "remove", "--force",
                                     os.path.join(td, "ref_" + ref)])
    # one reference across every group
    for r in rows:
        b = next((x for x in rows if x["window"] == r["window"] and x["arm"] == a.ref
                  and x["fill_model"] == r["fill_model"]), None)
        if b is not None:
            r["reference_arm"] = a.ref
            r["incremental_net_vs_C5"] = str(D(r["net"]) - D(b["net"]))
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=0))
    print(table(rows))
    if a.parity:
        print()
        print(parity(rows, a.parity, a.parity_arm or a.ref))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
