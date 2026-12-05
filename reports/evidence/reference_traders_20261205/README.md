# Evidence: reference-trader acquisition economics (2026-12-05)

Report: `reports/reference_trader_economics_20261205.md`. Scripts: `scripts/reference_traders/`.
Everything here is HISTORICAL public data of other traders on Polymarket international, except
`btc5m_fav_maker_tape.txt`, which is HYPOTHETICAL orders against our own venue's public quotes.
Nothing here is our P&L.

## Inputs (public, not committed here; git sources)

| Input | Source |
|---|---|
| RN1 activity 2026-10-22..11-21 (315,550 rows), RN1 takerOnly fills, RN1 platform P&L series | `origin/claude/runner-executor-verification-utzgrh:analysis/l5/sports_wallets/{rn1_activity_20261022_20261121.jsonl.gz, rn1_taker_trades_20261022_20261121.jsonl.gz, platform_user_pnl_all_rn1_20261121.json}` |
| Bonereaper activity 2026-11-16..20 (62,920 rows), platform P&L series | `claude/l5-btc5m-own-ledger-pending-1796420260:analysis/l5/bonereaper_recent/{activity_20261117_20261120.jsonl.gz, platform_user_pnl_all_20261120.json}` (copied with a `br_` prefix) |
| Bonereaper 2026-03-25 slice + 2026-08-30/31 | in this branch: `data/traders/bonereaper/{raw,normalized}/` |
| BTC5m recorder 2-second quotes, PMUS, 2026-11-17..20 | `claude/l5-btc5m-own-ledger-pending-1796420260:analysis/l5/btc5m/evidence/recorder_2s_quotes_rest_20261117_20261120.jsonl.gz` |
| 0x8dxd | raw tape is NOT on disk (ignored, >100 MB); figures are quoted from committed analyses on `claude/l5-btc5m-own-ledger-pending-1796420260` (`analysis/l5/0X8DXD_*.md`, `analysis/l5/competitor_0x8dxd/FINDINGS.md`, `analysis/l5/btc15m/EDGE_DECOMPOSITION_RESULT.txt`) |
| k9Q2, 0x1f0e | no data in any branch tree or commit |

## Top-up (the only network access)

`rn1_gamma.jsonl.gz` (36,794 conditions) and `br_gamma.jsonl.gz` (1,146): slim gamma market
metadata (token ids, outcome prices, game/event start, close time, market type, fee schedule),
fetched with keyless public GETs by `fetch_gamma_meta.py`, batched 50 per request. The earlier
studies built the same cache but did not commit it; it is committed here so nothing needs
refetching.

## Files

| File | What |
|---|---|
| `money_table.md` | Money decomposition per trader, reconciliation labels (`money_table.py`) |
| `<trader>_result.json` | All tables of `analyze.py` for rn1, br_nov, br_aug, br_mar |
| `summary_<trader>.txt` | The same, as text (`summarize.py`) |
| `<trader>_markets.csv.gz` | One row per market: decomposition, reconciliation status, sequence features |
| `rn1_favourite_band.txt` | RN1 fills priced >= 0.80 by role, band, half, family, phase, leave-one-out (`favourite_band.py`) |
| `rn1_family_returns.txt` | RN1 return by sport family and half (`family_returns.py`) |
| `br_late_favourite_maker.txt` | Bonereaper buys >= 0.90 by sample, role, time left (`late_favourite_maker.py`) |
| `btc5m_fav_maker_tape.txt` | Gap G3 first read on our venue: resting maker bid on the late BTC5m favourite (`btc5m_fav_maker_tape.py`) |

## Re-run

```
D=<dir with the inputs above and the two gamma files>
python3 scripts/reference_traders/analyze.py rn1    $D $OUT
python3 scripts/reference_traders/analyze.py br_nov $D $OUT
python3 scripts/reference_traders/analyze.py br_aug $D $OUT   # reads data/traders/bonereaper
python3 scripts/reference_traders/analyze.py br_mar $D $OUT
python3 scripts/reference_traders/money_table.py $OUT > $OUT/money_table.md
python3 scripts/reference_traders/favourite_band.py $D $OUT/rn1_favourite_band.txt
python3 scripts/reference_traders/family_returns.py $OUT/rn1_markets.csv.gz $OUT/rn1_family_returns.txt
python3 scripts/reference_traders/late_favourite_maker.py $D $OUT/br_late_favourite_maker.txt
python3 scripts/reference_traders/btc5m_fav_maker_tape.py $D/recorder_2s_quotes_rest_20261117_20261120.jsonl.gz $OUT/btc5m_fav_maker_tape.txt
```
Seeds are fixed (bootstrap 7, permutation 11). RN1 takes about 80 s.
