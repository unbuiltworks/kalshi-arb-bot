"""Shared loaders and the live-policy definition for the 29 Nov throughput
study. OFFLINE, THEORETICAL: recorded two-venue books, international fair,
modelled maker fills (touch / through), 3 s latency, maker fee 0, rewards
NOT modelled. Nothing here is realized."""
import json, math, sys
from collections import defaultdict
sys.path.insert(0, '.')
from src import pmus_directional_backtest as B

SPORTS = ("nba", "nhl", "cbb", "cfb")
SETS = {
    "IS_21nov": (["analysis/l5/sports_wallets/cross_venue_20261121_2027_2217.jsonl.gz",
                  "analysis/l5/sports_wallets/cross_venue_20261121_2218_0015_sizes.jsonl.gz"],
                 "analysis/l5/sports/directional/market_meta_20261121.json"),
    "OOS_28nov": (["analysis/l5/sports_wallets/cross_venue_20261128_1328_2255_slim.jsonl.gz"],
                  "analysis/l5/sports/directional/market_meta_20261128.json"),
}
# live release 010af772 trading-first policy, as the harness expresses it
LIVE_POL = {"directional": False, "require_fair": True, "tf_conservative": True,
            "edge_min": "0", "ev_fill_loss": "0.02", "weaken": "0.02",
            "hedge_give": "0.01", "hedge_mode": "reprice"}
LIVE_SIM = {"pauses": True, "ladder_levels": 1, "max_markets": 2,
            "campaign_usd": "60", "release_idle_s": 120.0}


def sport(slug):
    return slug.split("-")[1]


def load(name):
    paths, mp = SETS[name]
    fr = B.load_cross_venue(paths)
    fr = {s: f for s, f in fr.items() if sport(s) in SPORTS}
    meta = json.loads(open(mp).read())
    for s, f in fr.items():
        al = B.align_intl(f)
        meta.setdefault(s, {})['flip'] = None if al is None else (not al)
    return fr, meta


def run(data, pol, sim, fill):
    fr, meta = data
    return B.run(fr, meta, dict(pol), dict(sim, fill=fill))


def summary(r):
    rows = [x for x in r["rows"] if x["trading_pnl"] is not None]
    pn = [float(x["trading_pnl"]) for x in rows if int(x["fills"])]
    return {"pnl": float(r["1_settled_trading_pnl_after_fees_usd"]),
            "matched": float(r["6_matched_pnl_usd"]),
            "residual": float(r["6_residual_pnl_usd"]),
            "fills": r["fills"], "spend": float(r["spend_usd"]),
            "orders": sum(int(x["decisions"].get("placed", 0)) for x in r["rows"]),
            "traded": r["markets_traded"],
            "worst": min(pn) if pn else 0.0,
            "cap_tw": r["capital"]["time_weighted_deployed_usd"],
            "unp_tw": r["capital"]["time_weighted_unpaired_usd"],
            "unp_peak": float(r["capital"]["peak_unpaired_usd"]),
            "commit_peak": float(r["capital"]["peak_committed_usd"]),
            "slots": r["capital"]["slot_occupancy"],
            "stale": sum(int(x.get("stale_fills", 0)) for x in r["rows"])}


def paired(r, b):
    rr = {x['slug']: x for x in r['rows']}
    bb = {x['slug']: x for x in b['rows']}
    d = [float(rr[s]['trading_pnl'] or 0) - float(bb[s]['trading_pnl'] or 0)
         for s in bb if int(bb[s]['fills']) or int(rr[s]['fills'])]
    n = len(d)
    if n == 0:
        return 0.0, 0.0, 0
    m = sum(d) / n
    se = math.sqrt(sum((x - m) ** 2 for x in d) / (n - 1) / n) if n > 1 else 0.0
    return m * n, se * n, n      # total difference and its SE
