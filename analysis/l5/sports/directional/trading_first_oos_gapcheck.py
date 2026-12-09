"""Trading-first vs the pre-trading-first baseline on the 28 Nov
(out-of-sample) tape, WITH and WITHOUT the recording-hole guard, same
settings as trading_first_tapes.py (production pauses, 3 ladder levels,
every market quoting). OFFLINE / THEORETICAL / PRE-REWARD.

The uncorrected run reproduces the "+2.27 (touch) / +3.47 (through) better
than baseline" figure quoted for the trading-first release; the corrected
run is the one to read."""
import json
import math
import sys
sys.path.insert(0, '.')
from src import pmus_directional_backtest as B

REC = ["analysis/l5/sports_wallets/cross_venue_20261128_1328_2255_slim.jsonl.gz"]
SPORTS = ("nba", "nhl", "cbb", "cfb")
frames = {s: f for s, f in B.load_cross_venue(REC).items()
          if s.split("-")[1] in SPORTS}
meta = json.load(open('analysis/l5/sports/directional/market_meta_20261128.json'))
for s, fr in frames.items():
    al = B.align_intl(fr)
    meta.setdefault(s, {})['flip'] = None if al is None else (not al)
P = [("A baseline (no trading-first)", {}),
     ("edge>=2c, hedge repriced to fair+1c",
      {"require_fair": True, "edge_min": "0", "ev_fill_loss": "0.02",
       "hedge_give": "0.01", "hedge_mode": "reprice"}),
     ("live policy (conservative band, weaken 2c)",
      {"require_fair": True, "tf_conservative": True, "edge_min": "0",
       "ev_fill_loss": "0.02", "weaken": "0.02", "hedge_give": "0.01",
       "hedge_mode": "reprice"})]
for gap in (None, 60.0):
    print("\n=== max_gap_s = %s (%s) ===" % (
        gap, "UNCORRECTED, for reference only" if gap is None
        else "corrected: no fill across a recording hole"))
    for fill in ("touch", "through"):
        base = None
        for name, pol in P:
            r = B.run(frames, meta, dict(pol, directional=False),
                      {"pauses": True, "fill": fill, "max_gap_s": gap})
            rows = {x['slug']: x for x in r['rows']}
            base = base or rows
            d = [float(rows[s]['trading_pnl']) - float(base[s]['trading_pnl'])
                 for s in base if int(base[s]['fills']) or int(rows[s]['fills'])]
            n = len(d)
            m = sum(d) / n if n else 0
            se = math.sqrt(sum((v - m) ** 2 for v in d) / (n - 1) * n) \
                if n > 1 else 0
            print("[%s] %-42s settled %+7.2f (matched %+6.2f residual %+7.2f)"
                  " fills %3d | vs A %+6.2f +/- %.2f (n %d)" % (
                      fill, name,
                      float(r['1_settled_trading_pnl_after_fees_usd']),
                      float(r['6_matched_pnl_usd']),
                      float(r['6_residual_pnl_usd']), r['fills'],
                      sum(d), se, n), flush=True)
