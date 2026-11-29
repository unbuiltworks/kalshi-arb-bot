"""Task 2(e): NBA/NHL under the live policy and what it would take. Only the
21 Nov tape holds NBA/NHL games (4 NBA, 8 NHL); the 28 Nov tape has none, so
there is NO out-of-sample check here. Every market may quote (no slot
limit). THEORETICAL, pre-reward."""
import sys, multiprocessing as mp
sys.path.insert(0, 'analysis/l5/sports/throughput')
import common as C
D_ = None
GRID = [(e, pm, cons) for cons in (True, False) for e in ("0.02", "0.015", "0.01", "0.005")
        for pm in (None, "join")]


def job(a):
    (e, pm, cons), fill = a
    pol = dict(C.LIVE_POL, ev_fill_loss=e, tf_conservative=cons)
    if pm: pol["price_mode"] = pm
    r = C.run(D_, pol, dict(C.LIVE_SIM, max_markets=None), fill)
    return a, C.summary(r), r["capital"]


if __name__ == "__main__":
    print(__doc__)
    fr, meta = C.load("IS_21nov")
    D_ = ({s: f for s, f in fr.items() if C.sport(s) in ("nba", "nhl")}, meta)
    jobs = [(g, f) for f in ("touch", "through") for g in GRID]
    with mp.get_context("fork").Pool(4) as p:
        res = p.map(job, jobs)
    print("| fill | fair | edge | price | settled P&L | matched | residual | fills | orders | worst mkt | peak unpaired |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for (g, f), sm, cap in res:
        e, pm, cons = g
        print(f"| {f} | {'conservative band' if cons else 'mid'} | {e} | {pm or 'live (1 tick back / pair-fit)'} | {sm['pnl']:+.2f} | {sm['matched']:+.2f} | {sm['residual']:+.2f} | {sm['fills']} | {sm['orders']} | {sm['worst']:+.2f} | {sm['unp_peak']:.2f} |")
