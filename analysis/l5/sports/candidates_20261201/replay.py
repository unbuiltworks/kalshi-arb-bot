"""Comparative replay: PMUS_L5_BRAIN_CANDIDATES off vs on, REAL engine,
identical recorded inputs (30 Nov Config D campaign, 14 markets that have
recorded independent fair values, best bid/ask events and a settlement).

Historical replay only. Not shadow, not live, not realized.

Per market, in recorded order: each best bid/ask event sets the book; the
latest LIVE_FAIR (<= 120 s old) is the fair value (else none: the engine
refuses new bids, as live); then one real engine pass (select ->
step_market -> best-bid ladder -> place -> final_gate) on a fake venue.
Fill rule (conservative, maker only): a resting bid fills in full only
when the recorded touch on its side moves BELOW its price. Settlement at
the recorded venue final price. Fees: maker 0.

Run from the repository root:  python3 analysis/l5/sports/candidates_20261201/replay.py
"""
import gzip
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout
from datetime import datetime as DT
from decimal import Decimal as D
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from _pytest.monkeypatch import MonkeyPatch  # noqa: E402

from src import pmus_rn1_replica as R  # noqa: E402
from src import pmus_sports_two_sided as M  # noqa: E402
from tests import l5_alloc_world as W  # noqa: E402

ts = lambda s: DT.fromisoformat(s.replace("Z", "+00:00")).timestamp()  # noqa: E731
SETTLE = {j["slug"]: D(str(j["px"])) for j in json.load(
    open(HERE / "settlements.json"))}
MARKETS = {}
for line in gzip.open(HERE / "events.jsonl.gz", "rt"):
    d = json.loads(line)
    if d["slug"] in SETTLE and any(e["k"] == "LIVE_FAIR" for e in d["events"]):
        MARKETS[d["slug"]] = d["events"]


def run(slug, events, cand, levels, depths=(0, 1, 2)):
    mp = MonkeyPatch()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            e, v, cl, w = W.build(mp, Path(tmp), {slug: (D("0.49"), D("0.51"))},
                                  {slug: "0.5"}, flags=("brain", "act"))
            # production-like Config D sizes (heartbeat 30 Nov): 1 contract,
            # $1.50 a market, pair cap 0.98
            for k, x in (("QTY", D("1")), ("PAIR_CAP", D("0.98")),
                         ("PER_MARKET_USD", D("1.50")),
                         ("RESIDUAL_CAP_USD", D("1.50"))):
                mp.setattr(R, k, x)
            mp.setattr(M, "BEST_BID_LEVELS", tuple(levels))
            mp.setattr(M, "L5_BRAIN_CANDIDATES", bool(cand))
            mp.setattr(M, "L5_BRAIN_CANDIDATE_DEPTHS", tuple(depths))
            M.RN1_PHASE[slug] = "live"
            w["fairs"][slug] = None
            t0, fair_t, n_orders, fills = None, None, 0, 0
            for ev in events:
                t = ts(ev["t"])
                t0 = t if t0 is None else t0
                cl.t = 1_800_000_000.0 + (t - t0)
                if ev["k"] == "LIVE_FAIR":
                    try:
                        w["fairs"][slug] = W.prob(ev["p"])
                        fair_t = t
                    except Exception:                     # noqa: BLE001
                        pass
                    continue
                try:
                    b, a = D(str(ev["bid"])), D(str(ev["ask"]))
                except Exception:                         # noqa: BLE001
                    continue
                if not 0 < b < a < 1:
                    continue
                if fair_t is None or t - fair_t > 120:
                    w["fairs"][slug] = None
                touch = {"YES": b, "NO": 1 - a}
                for o in v.orders.values():
                    if o["open"] and o["slug"] == slug and \
                            touch[o["side"]] < D(str(o["px"])):
                        o.update(filled=o["qty"], open=False)
                        fills += 1
                v.books[slug] = (b, a)
                W.tick(e, v, cl, 1, dt=0.0)
            mk = e.b.m(slug)
            # a last status read so fills of the final event are booked
            e.step_market(slug) if not mk.get("done") else None
            y, n = D(str(mk["pos"]["YES"])), D(str(mk["pos"]["NO"]))
            cy, cn = D(str(mk["cost"]["YES"])), D(str(mk["cost"]["NO"]))
            px = SETTLE[slug]
            m = min(y, n)
            pe = m * (1 - cy / y - cn / n) if m > 0 else D(0)
            net = y * px + n * (1 - px) - cy - cn
            return {"orders": len(v.orders), "cancels": len(v.cancels),
                    "fills": fills, "yes": str(y), "no": str(n),
                    "pair_edge": str(pe), "residual": str(net - pe),
                    "net": str(net)}
    finally:
        mp.undo()
        M.RN1_PHASE.pop(slug, None)


def main():
    out = {}
    for name, levels in (("ladder_0123", (0, 1, 2, 3)), ("touch_only", (0,))):
        tot = {"off": D(0), "on": D(0)}
        rows = []
        for slug, events in sorted(MARKETS.items()):
            r = {}
            for arm in ("off", "on"):
                with redirect_stdout(io.StringIO()):
                    r[arm] = run(slug, events, arm == "on", levels)
                tot[arm] += D(r[arm]["net"])
            rows.append({"slug": slug, **r})
        out[name] = {"markets": len(rows), "net_off": str(tot["off"]),
                     "net_on": str(tot["on"]), "rows": rows}
        print("\n== engine levels %s: %d markets" % (list(levels), len(rows)))
        print("%-44s %28s | %28s" % ("market", "OFF ord/fill/pair/resid/net",
                                     "ON  ord/fill/pair/resid/net"))
        for x in rows:
            f = lambda a: "%3d %2d %6.2f %6.2f %6.2f" % (  # noqa: E731
                a["orders"], a["fills"], float(a["pair_edge"]),
                float(a["residual"]), float(a["net"]))
            print("%-44s %28s | %28s" % (x["slug"][:44], f(x["off"]),
                                         f(x["on"])))
        print("TOTAL net  off %.2f   on %.2f" % (tot["off"], tot["on"]))
    json.dump(out, open(HERE / "replay_results.json", "w"), indent=1)


if __name__ == "__main__":
    os.environ.pop("PMUS_L5_BRAIN_CANDIDATES", None)
    main()
