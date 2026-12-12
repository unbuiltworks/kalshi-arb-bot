"""Logged-fill economics per campaign from the sanitized baseline (OFFLINE).

Fills = STEP.fills (CLOSE filled_while_cancelling is NOT in the baseline).
Outcome = SETTLE_RECON outcome_venue if verified, else outcome_own
(lane-oracle, UNVERIFIED).  Fees = max ledger fees_usd seen in the window.
Split = capacity_report.settled_split (average-cost).  Units: campaign TOTAL $,
and per-window = total / settled windows.
"""
import sys
from collections import Counter
from decimal import Decimal as D
from pathlib import Path
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
import l5_btc5m_capacity_report as R  # noqa: E402

for p in sys.argv[1:]:
    recs = list(R.iter_records(R.load_lines(Path(p).read_text())))
    wins = R.build_windows(recs)
    ver = {r["market"]: (r.get("verified"), r.get("outcome_venue"), r.get("outcome_own"))
           for lab, r in recs if lab == "L5_BTC5M_SETTLE_RECON"}
    tot = Counter(); n = 0; vc = Counter(); arms = Counter(); rows = []
    for m, w in wins.items():
        v = ver.get(m)
        if not v:
            continue
        oc = v[1] if v[0] and v[1] else v[2]
        vc["venue_verified" if v[0] and v[1] else "own_unverified"] += 1
        if v[0] and v[1] and v[2] and v[1] != v[2]:
            vc["own!=venue"] += 1
        inv = R.inventory(w.fills)
        s = R.settled_split(inv, w.fees_usd, oc)
        n += 1
        for k in ("matched", "residual", "net"):
            tot[k] += s[k]
        tot["fees"] += w.fees_usd; tot["fills"] += len(w.fills)
        tot["matched_ct"] += inv["matched"]; tot["resid_ct"] += inv["residual"]
        tot["traded"] += 1 if w.fills else 0
        a = w.arms.get("adaptive_completion_arm") or w.arms.get("winwin_fcv_arm") or "-"
        arms[a] += 1
        rows.append((m[-5:], a, str(s["net"].quantize(D("0.0001")))))
    q = lambda x: f"{x:+.4f}"
    print(f"{Path(p).stem}: windows={n} traded={tot['traded']} fills={tot['fills']} "
          f"net={q(tot['net'])} matched={q(tot['matched'])} residual={q(tot['residual'])} fees={tot['fees']:.4f} "
          f"matched_ct={tot['matched_ct']:.2f} resid_ct={tot['resid_ct']:.2f} net/window={q(tot['net']/n if n else 0)} "
          f"settle={dict(vc)} arms={dict(arms)}")
    if "-v" in sys.argv[0:1]:
        print(rows)
