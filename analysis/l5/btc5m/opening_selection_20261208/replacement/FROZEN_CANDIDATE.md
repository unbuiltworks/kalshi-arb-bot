# Frozen replacement-opening candidate (pre-registered before the 18:45Z holdout)

Frozen 2026-12-08 ~19:42Z, before any 18:45Z-19:40Z recorder tape was read for this study.
Tools: `tape.py` (compacts recorder PMUS_TRADE_ROWS; raw logs not committed), `sim.py`, `parity.py`.

Rule FAV_JOIN: at window start +10 s, take the UP book from the last recorder trade row
(bid/ask_at_trade); favourite = UP if mid >= 0.5 else DOWN; rest ONE post-only bid at the
favourite's best bid, placed once, no requote, TTL 60 s. On fill at p1, rest ONE completion bid
on the other side at 0.96 - p1 until +285 s. Strand = settlement value - p1. Size 1 share.
Fill model: strict = trade strictly through our price; optimistic = trade at our price.

Comparators (same engine): DOG_JOIN (underdog first), UP_JOIN (side-blind), fav/dog 1-3 ticks behind.

Train (12-08 14:05Z-18:25Z, 45 settled windows, recorder tape; strict fills, per share):
FAV_JOIN 40 filled, 1 strand, +0.0236/window; DOG_JOIN 40/3, +0.0073; UP_JOIN 42/3, +0.0069;
fav 2-3 ticks behind: +0.004-0.006 (fewer fills, no fewer strands).
Robustness: NOT stable. Decision at +5 s: FAV -0.0173 vs DOG +0.0229; at +30 s FAV -0.014.
Expectation registered: FAV_JOIN is not distinguishable from noise (1-5 strands per arm).
Completion parity: sim completion verdict matches 14/14 actual 12-08 filled openings.
Holdout pass criterion (registered): FAV_JOIN strict net/window > DOG_JOIN and > UP_JOIN and > 0.
