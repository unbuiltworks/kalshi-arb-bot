"""Grid over AC_CAP x AC_CHEAP (and AC_REST) for add_complete.py. Usage: sweep.py <calib_dir> <out.json> [rest_s]"""
import json, os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__)); rest = sys.argv[3] if len(sys.argv) > 3 else "20"
rows = []
for cap in ("0.96", "0.92", "0.88", "0.84", "0.80"):
    for cheap in ("0.40", "0.25"):
        o = subprocess.run([sys.executable, os.path.join(here, "add_complete.py"), sys.argv[1], os.devnull],
                           capture_output=True, text=True, env=dict(os.environ, AC_CAP=cap, AC_CHEAP=cheap, AC_REST=rest)).stdout
        r = json.loads(o)
        for v in ("STRICT", "LOOSE"):
            x = r[v]
            rows.append([float(cap), float(cheap), v, x["add_filled"], x["pairs"], x["unmatched"], x["completion_rate"], x["pair_avg_margin_c"],
                         x["pair_pnl"], x["unmatched_pnl"], x["unmatched_wins"], x["net"], x["windows_pos"], x["windows_neg"], x["add_attempts"]])
            print(*rows[-1], flush=True)
json.dump(rows, open(sys.argv[2], "w"))
