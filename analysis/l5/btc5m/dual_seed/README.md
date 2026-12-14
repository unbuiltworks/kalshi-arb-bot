# Dual taker seed study (MODELED, offline only)

Owner request, issue #251 (2026-12-14 00:46/00:50/00:57Z). Script `dual_seed_study.py`; output `dual_seed_study.txt`;
live input `live_armD_steps_20261213.json` (L5_BTC5M_STEP fields extracted from Railway deploy logs of the BTC5m lane,
deployments 1641232f (19:35-20:35Z) and ff79d03d (23:35-00:35Z)). Tapes: 1,093 recorder windows, Nov 17-20, 2 s quotes,
no depth (not committed; `work/fv_rows.json`). Split: TRAIN Nov 17-18 (576), TEST Nov 19-20 (517).

Key results (all MODELED, none realized):

- The capped dual seed is **never executable** at caps 0.98, 0.99 or 1.00 after fees: 0/1,093 tape openings and
  0/18 live openings. On PMUS the DOWN ask is 1 - UP bid, so ask_up + ask_down = 1 + spread >= 1.01 at every row
  (0/1,093 windows had any row <= 1.00 even before fees). Fees add ~0.034-0.035 at p ~ 0.5. The opening sum after
  fees is 1.034-1.06 in the live windows. The DUAL arms at these caps are therefore identical to D (fallback).
- Forced (diagnostic cap 1.05): executes ~90% of openings, costs about $0.022/window up front, and is not better
  than D on TEST (CENTRAL -$2.95, PESSIMISTIC -$3.80 over 517 windows).
- Maker-first + capped taker completion: selected on TRAIN (cap 1.00, +$0.33 vs D), it is -$1.44 (CENTRAL) and
  -$6.13 (PESSIMISTIC) vs D on TEST. Not distinguishable from D / worse under pessimistic fills.
- Staged 0.10 increments: slower to inventory (49% vs 64% of windows) and -$7 to -$15 per split vs D.
- Live D windows (18 with a usable opening): actual fills settle at about +$0.13 total (settlement inferred from the
  last logged book, one window unresolved at p=0.33); a forced 0.5/side dual seed costs -$0.43 in seed alone.

Limitations: tapes have no depth (DUAL assumes 0.5 shares at the ask); ACC is a proxy, not the live D engine, and its
absolute tape net is strongly negative (residual-dominated), so read arm-vs-D differences, not levels. Live depth
shows the DOWN-side ask depth (UP bid_shares) can be tiny (0.01 shares at 19:35Z), so depth >= 0.5 is not guaranteed.
