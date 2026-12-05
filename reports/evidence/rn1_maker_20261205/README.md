# Evidence: why RN1's maker fills are not adversely selected and ours are (2026-12-05)

Report: `reports/rn1_maker_execution_20261205.md`. Scripts: `scripts/reference_traders/rn1_*.py`.
Research only. No orders, no deploys, no Railway access.

Labels:
- **OBSERVED**: RN1's public fills (another trader, Polymarket international).
- **live-settled**: our 1,234 live sports fills, 14–30 Nov, valued at the public settlementPx.
- **HYPOTHETICAL**: 1-share orders simulated on our recorder tape.
- **Markouts are not P&L.** Nothing here is our realized P&L beyond the live fills' settled values.

## Inputs

| Input | Source |
|---|---|
| RN1 activity, takerOnly feed | `origin/claude/runner-executor-verification-utzgrh:analysis/l5/sports_wallets/` (see `../reference_traders_20261205/README.md`) |
| RN1 gamma metadata | `../reference_traders_20261205/rn1_gamma.jsonl.gz` (committed) |
| **New network read:** market prints | Keyless public GETs: `data-api.polymarket.com/v2/trades?condition=<cid>&takerOnly=true`, for 2,126 sampled RN1 markets (`print_sample.json`; 0 failures).<br>Kept per print: ts, taker side, outcome index, price, size, and an 18-character tx prefix.<br>No wallets, names or profiles kept.<br>The 34 MB of raw prints are not committed; re-fetch with `rn1_fetch_market_prints.py`. |
| Our live fills | `origin/analysis/sports-one-sided-20261201:analysis/sports/one_sided_20261201/{fills.json, markets.json, events.jsonl.gz}` |
| Our settlement | `../sports_economic_blocker_20261205/live_public_settlement_px.json` |
| Our tape | `../queue_position_20261205/` evidence copies, run through `scripts/l5_sports_eval/queue_position_tape.py` unchanged |

## Sample design (`print_sample.json`)

Strata are set by RN1 market cost. Seeded at 20261205.

| Stratum | RN1 market cost | Markets in stratum | Sampled | Weight |
|---|---|---|---|---|
| TOP | ≥ $12k | 1,126 | all | 1 |
| MID | $1.17k–12k | 6,844 | 600 | 11.4 |
| LOW | < $1.17k | 27,355 | 400 | 68.4 |

2,097 of the sampled markets have RN1 maker fills and prints, giving 77,361 maker fill parts.

## Files

| File | What |
|---|---|
| `rn1_maker_cells.txt` | Task 2: maker IMB_UP / COMPLETE c/share by every dimension, two-way cells, leave-out and our-reach subsets. 90% event-clustered CIs, halves. |
| `rn1_vs_ours_cells.txt` / `.json` | Task 3: family × band cells, ours vs RN1, with the selection / execution decomposition. |
| `rn1_markouts.txt` | Market-print markouts (30 s to 1,800 s), depletion proxy, spread proxy, taker clip, momentum, activity, who held the level, and difference tests. |
| `rn1_maker_fills_markouts.csv.gz` | Per RN1 maker fill part in the sample: markouts and proxies. |
| `rn1_sizing.txt` / `.json` | Task 4: within-market size permutation, across-market cost permutation, H1-fitted ex-ante size model tested on H2. |
| `rn1_first_fill_signal.txt` | S5: whether the first fill's markout predicts later adds. |
| `ours_transfer_checks.txt` | Momentum and spread splits on our live fills. Too thin to conclude. |
| `tape_momentum_transfer.txt` | Momentum split of hypothetical touch fills on our PMUS tape. |
| `print_sample.json` | The stratified market sample and its weights. |

## Re-run

```
D=<dir with rn1_activity_20261022_20261121.jsonl.gz and rn1_gamma.jsonl.gz>; X=<one_sided_20261201 dir>; P=<prints dir>
python3 scripts/reference_traders/rn1_maker_build.py $D parts.pkl.gz                  # ~40 s
python3 scripts/reference_traders/rn1_maker_cells.py parts.pkl.gz rn1_maker_cells.txt
python3 scripts/reference_traders/rn1_vs_ours.py parts.pkl.gz $X/fills.json \
    reports/evidence/sports_economic_blocker_20261205/live_public_settlement_px.json $X/markets.json rn1_vs_ours_cells.txt rn1_vs_ours_cells.json
python3 scripts/reference_traders/rn1_sizing.py parts.pkl.gz rn1_sizing.txt rn1_sizing.json  # ~2 min
python3 scripts/reference_traders/rn1_fetch_market_prints.py reports/evidence/reference_traders_20261205/rn1_markets.csv.gz $P [w n]
python3 scripts/reference_traders/rn1_markouts.py parts.pkl.gz $P rn1_markouts.txt rn1_maker_fills_markouts.csv.gz
python3 scripts/reference_traders/rn1_first_fill_signal.py rn1_maker_fills_markouts.csv.gz rn1_first_fill_signal.txt
python3 scripts/reference_traders/rn1_transfer_ours.py $X/fills.json <settle.json> $X/markets.json $X/events.jsonl.gz ours_transfer_checks.txt
python3 scripts/reference_traders/rn1_tape_momentum.py <scratch> tape_momentum_transfer.txt
```

Seeds are fixed. Copy `print_sample.json` to `$P/sample.json` to reuse the same sample.
