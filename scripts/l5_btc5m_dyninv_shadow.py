"""OFFLINE SHADOW REPLAY of one recorded BTC5m window through the REAL runner -> controller -> executor path
against the simulated venue of tests/test_l5_btc5m_winwin_live_fix2.py (Sim). No network, no credentials, no
real transport: every 'submission' lands in the in-memory simulated venue, which fills a resting bid only when
the recorded book trades through it. Prints the orders the executor WOULD have submitted and cancelled.

Nothing here is evidence about the real venue's fills or economics (simulated fills, label: historical replay).

It runs inside the test suite's isolation fixtures (an own temporary reservation file, auth ledger, halt
stand-in), via pytest, so it can never touch production state paths.

Usage:
  python scripts/l5_btc5m_dyninv_shadow.py WINDOW.json [--dynamic] [--fastmove] [--settle 1|0]
WINDOW.json: a JSON list (or JSONL) of {"t": seconds_into_window, "bid": UP_bid, "ask": UP_ask}.
"""
import argparse
import json
import os
import sys
import tempfile
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def load_window(path):
    txt = Path(path).read_text().strip()
    rows = json.loads(txt) if txt.startswith("[") else [json.loads(x) for x in txt.splitlines() if x.strip()]
    rows = sorted(({"t": float(r["t"]), "bid": D(str(r["bid"])), "ask": D(str(r["ask"]))} for r in rows),
                  key=lambda r: r["t"])
    if not rows:
        raise SystemExit("empty window")
    return rows


def book_path(rows):
    def path(t):
        cur = rows[0]
        for r in rows:
            if r["t"] <= t:
                cur = r
            else:
                break
        return {"bid": cur["bid"], "ask": cur["ask"], "age_s": 0.1}
    return path


#: set by the pytest entry point (tests/test_l5_btc5m_dyninv.py::test_shadow_replay_harness), so the suite's
#: isolation fixtures (own reservation file, auth ledger, halt stand-in, mandate) always apply
_ctx = {}


def replay(rows, *, dynamic=False, fastmove=False, settle="1", params=None, extra_env=None):
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    from src import l5_btc5m_winwin_seed as WW
    env = {"L5_BTC5M_WINWIN_SEED_PARAMS": params or json.dumps({"phased": 2, "two_sided_open": True}),
           "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20"}
    if dynamic:
        env["L5_BTC5M_DYNAMIC_INVENTORY"] = "ON"
    if fastmove:
        env["L5_BTC5M_OPEN_FASTMOVE_FILTER"] = "ON"
    env.update(extra_env or {})
    tmp, mp = _ctx["tmp"], _ctx["mp"]
    if True:
        sim = F.Sim(tmp, mp, book_path(rows), settle_px=settle, extra_env=env)
        rep = sim.session.run()
        sent = [{"side": s["side"], "price": str(s["price"]), "qty": str(s["qty"]),
                 "post_only": s.get("post_only")} for s in sim.venue.sent if s.get("reason") == WW.REASON]
        skips = sum(1 for st in sim.steps() if (st.get("winwin_open_filter") or {}).get("decision") == "OPEN_FASTMOVE_SKIP")
        return {"label": "HISTORICAL_REPLAY_SIMULATED_FILLS", "would_submit": sent,
                "cancels": len(sim.venue.cancelled), "fastmove_skips": skips,
                "settlement_pnl_simulated": str((rep.get("settlement") or {}).get("settlement_pnl"))}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("window")
    ap.add_argument("--dynamic", action="store_true")
    ap.add_argument("--fastmove", action="store_true")
    ap.add_argument("--settle", default="1", choices=("0", "1"))
    a = ap.parse_args(argv)
    import pytest
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as td:
        outp = os.path.join(td, "out.json")
        os.environ.update({"L5_DYNINV_SHADOW_WINDOW": str(Path(a.window).resolve()),
                           "L5_DYNINV_SHADOW_OUT": outp,
                           "L5_DYNINV_SHADOW_FLAGS": json.dumps({"dynamic": a.dynamic, "fastmove": a.fastmove,
                                                                 "settle": a.settle})})
        rc = pytest.main(["-q", "-p", "no:cacheprovider", "-s",
                          str(root / "tests" / "test_l5_btc5m_dyninv.py") + "::test_shadow_replay_harness"])
        if rc != 0 or not os.path.exists(outp):
            return 1
        print(json.dumps(json.load(open(outp)), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
