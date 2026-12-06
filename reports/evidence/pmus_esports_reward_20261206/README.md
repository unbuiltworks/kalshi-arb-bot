# Evidence: esports reward-aware tape evaluation (6 Dec 2026)

Report: `reports/pmus_esports_reward_eval_20261206.md`. MODELLED / PAPER only: expected reward is not
credited reward, markouts are not P&L, simulated fills are hypothetical. Nothing here is realized.

## Access path (read-only)

- **Depth.** `scripts/l5_sports_eval/esports_reward_sampler.py`, keyless `GET /v2/leagues/{lg}/events`,
  `/v1/incentives`, `/v1/markets/{slug}/book`, 1 request/s, run locally 00:14–01:31Z on 6 Dec.
- **Prints.** Railway `get-logs`, read-only, project `50fb7357…`, environment `f3642d27…`, service
  `pmus-ws-evidence-recorder` (`71b6ea99…`), `types: ["deploy"]`, filter `"PMUS_TRADE_ROWS"`,
  10-minute chunks 00:04–01:31Z, limit 500 (each chunk 110–116 lines, under the limit). Merged and
  deduplicated by (timestamp, message head).
- **Settlements.** Keyless `GET /v1/markets/{slug}/bbo` at 01:31Z (`esports_reward_eval.py settle`).

No credentials, orders, deploys or variable changes.

## Files

| File | Contents |
|---|---|
| `books_0014_0131Z.jsonl.gz` | Sampler output: slate, incentives, and compact books for 81 markets |
| `trades/tape_trade_rows_0004_0131Z.json.gz` | 974 `PMUS_TRADE_ROWS` log lines (`{"deploy": [...]}`), 59,899 unique prints in 97 markets |
| `settle_0131Z.json` | State and settlementPx for the 81 sampled markets (14 settled) |
| `run_0131Z/esports_reward_eval.json` | Per family × cell (q 1/5, BACK/FRONT) × reward factor (0.28/0.56): the pre-registered rule, CIs, halves, sufficiency, and the hourly single-slot plan |
| `run_0131Z/per_market.jsonl.gz` | One record per market × cell: reward, shares, competition, walk size, fills, markouts, settled, inventory, exits, capital |
| `run_0131Z/stdout.txt` | Console summary |

## Reproduce

```
E=reports/evidence/pmus_esports_reward_20261206
python3 -I scripts/l5_sports_eval/esports_reward_eval.py eval OUT $E/books_0014_0131Z.jsonl.gz \
  $E/settle_0131Z.json $E/trades/tape_trade_rows_0004_0131Z.json.gz
```

The output reproduces `run_0131Z/` (bootstrap seeds fixed).
