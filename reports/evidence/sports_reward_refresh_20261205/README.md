# Evidence: sports reward-adjusted refresh and whole-position quoting (5 Dec 2026)

Report: `reports/pmus_sports_reward_refresh_20261205.md`. Pre-registration: `reports/pmus_sports_reward_refresh_preregistration_20261205.md`, commit `a7282b545`, made before any outcome on the extended tape was computed.

Everything is HYPOTHETICAL: 1-share orders simulated on public tape. Modelled reward × κ is not credited reward. Markouts are not P&L. Nothing here is realized.

## Access path (same as the reward-at-size and RN1 follow-up studies)

- **Tape.** Railway `get-logs`, read-only, project `50fb7357…`, environment `f3642d27…`, service `pmus-ws-evidence-recorder` (`71b6ea99…`), `types: ["deploy"]`.
  - Filter `"PMUS_TRADE_ROWS"`: 20:47–21:20Z and 21:20–21:52Z, limit 500 each (376 + 325 lines).
  - Filter `"PMUS_WS_STATUS"`: 20:47–20:57, 20:57–21:11, 21:11–21:25, 21:25–21:39, 21:39–21:52Z, limit 250 each. Lines are about 42 KB, so chunks of 14 minutes or less keep each result under the transport limit.
  - The saved tool-result files were reduced with `scripts/l5_sports_eval/tape_extract_ws_status.py` (touch rows) and a merge into one `{"deploy": [...]}` dump (trade rows). They were then merged with the old segment (`sports_reward_at_size_20261205/tape_*_1800_2048Z*`).
- **Settlements.** Keyless `GET gateway.polymarket.us/v1/markets/{slug}/bbo` via `scripts/l5_sports_eval/refresh_settlements.py`. The fetch covered all 367 tape slugs at 21:49–21:56Z, and the 26 then-open slugs were fetched again at about 22:01Z.
- **Books and programmes.** Keyless `/v1/incentives`, `/book` and `/bbo` via `reward_at_size_fetch_books.py`. This was 3 rounds on the 26 open tape markets, about 21:58–22:00Z.
- **Reward credits.** Read-only Railway `get-logs` of `pmus-spring-l5-probe` (`d84d9a68…`), filter `"REWARD_CHECK"`. The line also returned the `ACCOUNT_AUDIT` line. Only the excerpted fields are stored. No credentials appear in them.

## Files

| File | Contents |
|---|---|
| `tape_ws_status_touch_1800_2149Z.jsonl.gz` | Merged touch tape: 52,073 rows (old 40,171 + new 12,301, deduplicated) |
| `tape_trade_rows_2047_2152Z.json.gz` | New `PMUS_TRADE_ROWS` lines (701). The old segment is `../sports_reward_at_size_20261205/tape_trade_rows_1800_2048Z.json.gz` |
| `settle_final.json` | The final keyless settlement fetch: 349 EXPIRED, 17 OPEN, 1 CLOSED |
| `settle_union.json` | Earlier evidence settlements, overridden by `settle_final` (the input both scripts read) |
| `public_books_incentives_2158Z.jsonl.gz` | New public books and programme rows (26 markets × 3 rounds) |
| `reward_credit_check_2114Z.json` | Venue earnings and account-audit excerpt: $25.10 credited, last PAID row dated 26 Nov, rebates $0 |
| `reward_refresh_tables.md` / `.json` | Tests R and TT |
| `reward_params.json` | Per-family model reward per side-hour (q=1, k=0/1/2), κ and κ bootstrap, median depth behind the touch; the input to Test W |
| `reward_at_size_tables_extended.md`, `reward_at_size_extended.json.gz` | Full `reward_at_size.py` output on the extended tape (all q, k, queue) |
| `queue_position_extended.md` | Full `queue_position_tape.py` output on the extended tape |
| `inventory_policy_tables.md` / `.json` | Test W: every policy, window and group, plus the pre-registered verdicts |
| `trajectories_full.jsonl.gz` | One row per market × policy (full window): fills, matched, residual, matched $, residual $ (settled / mark), modelled reward, mo60 |
| `fav_upset_rate.md` | Favourite (0.80–0.98) upset rate per family, from the touch tape and the settlements |

## Reproduce

Run from the repo root. `E` is this directory, `O` is the old segment directory and `S` is a scratch directory.

```
E=reports/evidence/sports_reward_refresh_20261205; O=reports/evidence/sports_reward_at_size_20261205
python3 -I scripts/l5_sports_eval/reward_refresh.py $S/final $E/tape_ws_status_touch_1800_2149Z.jsonl.gz \
  $O/public_books_incentives_2010Z.jsonl.gz,$O/public_books_incentives_2045Z.jsonl.gz,$E/public_books_incentives_2158Z.jsonl.gz \
  $E/settle_final.json $O/tape_trade_rows_1800_2048Z.json.gz $E/tape_trade_rows_2047_2152Z.json.gz
python3 -I scripts/l5_sports_eval/inventory_policy_sim.py $S/final_w $E/tape_ws_status_touch_1800_2149Z.jsonl.gz \
  $S/final/settle_union.json $S/final/reward_params.json $S/final/reward_refresh.json \
  $O/tape_trade_rows_1800_2048Z.json.gz $E/tape_trade_rows_2047_2152Z.json.gz
python3 -I scripts/l5_sports_eval/fav_upset_rate.py $E/tape_ws_status_touch_1800_2149Z.jsonl.gz $E/settle_final.json
```

`reward_refresh.py` runs `reward_at_size.py` and `queue_position_tape.py` unchanged, via runpy. It takes about 5 minutes. `inventory_policy_sim.py` takes about 15 s.
