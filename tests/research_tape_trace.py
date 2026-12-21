"""OFFLINE, MODELED. Event trace of both arms for named windows of the recorded tape, and the first divergence.
Run: L5_TAPE_ROWS=<rows json> L5_TRACE=<opening>:<slug suffix>,... L5_TRACE_OUT=<json> python -m pytest tests/research_tape_trace.py -q -p no:cacheprovider
L5_TAPE_BACKDATE=0 keeps the first quote at its actual receipt time (no book before it)."""
import json
import os

import pytest

from tests import research_combined_add_classes as R
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

IP = R.IP
TAPE = json.load(open(os.environ["L5_TAPE_ROWS"])) if os.environ.get("L5_TAPE_ROWS") else {}
WANT = [x.split(":") for x in os.environ.get("L5_TRACE", "").split(",") if x]
BACKDATE = os.environ.get("L5_TAPE_BACKDATE", "1") == "1"
OUT = []


def rows_of(w):
    rows = [(float(t), b, a) for t, b, a in w["rows"]]
    if BACKDATE:
        return [(0.0, rows[0][1], rows[0][2])] + [r for r in rows if r[0] > 0]
    return ([(0.0, None, None)] + rows) if rows[0][0] > 0 else rows  # no book before the first receipt


@pytest.mark.parametrize("opening,suffix", WANT)
def test_trace(tmp_path, monkeypatch, opening, suffix, capsys):
    slug = next(s for s in TAPE if s.endswith(suffix))
    w, rec = TAPE[slug], {"slug": slug, "opening": opening, "winner": TAPE[slug]["winner"]}
    for arm in ("recovery", "all"):
        sim, seen = R.run(tmp_path, monkeypatch, rows_of(w), R.OPENINGS[opening], arm)
        r = R.summarise(sim, seen)
        steps = []
        for s in IP.steps(sim):
            ws = s.get("winwin_set") or {}
            steps.append({"t": s["t_in_window_s"], "action": s.get("action"), "prepair": ws.get("prepair"), "combined_adds": ws.get("combined_adds")})
        fbs = []
        for t, f in IP.fb(sim):
            ev = f.get("eval") or {}
            fbs.append({"t": t, "outcome": f.get("outcome"), "combined": f.get("combined")} |
                       {"verdict": ev.get("verdict"), "trigger": ev.get("trigger"), "cost_ok": ev.get("cost_ok"), "gap": ev.get("gap"),
                        "heavy": ev.get("heavy"), "elapsed_s": ev.get("elapsed_s"), "book": ev.get("book"), "plan": f.get("plan")})
        rec[arm] = {"ev": sim.ev, "inv": r["inv"], "taker": r["taker"], "pay_up": r["pay_up"], "pay_down": r["pay_down"], "steps": steps, "fb": fbs}
    a, b = rec["recovery"]["ev"], rec["all"]["ev"]
    i = next((k for k in range(min(len(a), len(b))) if a[k] != b[k]), min(len(a), len(b)))
    rec["first_divergence"] = {"index": i, "recovery": a[i:i + 6], "combined": b[i:i + 6], "common_tail": a[max(0, i - 4):i]}
    OUT.append(rec)
    capsys.readouterr()


def test_zz_write():
    if os.environ.get("L5_TRACE_OUT"):
        json.dump(OUT, open(os.environ["L5_TRACE_OUT"], "w"), indent=1, default=str)
