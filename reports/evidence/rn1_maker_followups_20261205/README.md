# Evidence: RN1 maker follow-ups (2026-12-05)

Report: `reports/rn1_maker_followups_20261205.md`. Everything here is HYPOTHETICAL. Nothing is realized P&L.

## Files

- **`PREREGISTRATION.md`**: tests F-soccer, F-sports and M, written before the outcomes were computed (commit `68f3316eb`).
- **`favourite_and_momentum.txt` / `.json`**: F-sports and M, using the pre-registered settlement data. This is the union of `queue_position_20261205/tape_markets_public_bbo.json` and `sports_reward_at_size_20261205/tape_markets_public_bbo_extra.json`.
- **`favourite_and_momentum_settle_refresh.txt` / `.json`**: the same tests plus the 21:20Z settlement refresh (a post-hoc sensitivity).
- **`settlement_refresh_2120Z.json`**: a keyless public `GET gateway.polymarket.us/v1/markets/{slug}/bbo`. It covers the 28 tape markets that were still OPEN in the union, fetched 2026-12-05 21:20Z, and holds only state, settlementPx and the touch.
- **`soccer_favourite_maker.txt` / `.json`**: F-soccer, on the book-only `tri_20261129T14/15` frames. Settlements are from `reports/evidence/rn1_g1_taker_20261205/settlements.json`.
- **`harness/`**: outputs of the front-of-queue harness:
  - `selftest*` (unit checks plus synthetic known answers);
  - `btc15m_ladder_end_to_end.*`;
  - `pmus_sports_touch_preview.*`.

## Reproduce

Run from the repo root. `S` is a scratch directory.

```
python3 scripts/reference_traders/rn1_followups_eval.py $S/fu reports/evidence/rn1_maker_followups_20261205/favourite_and_momentum.{txt,json}
python3 scripts/reference_traders/rn1_followups_eval.py $S/fu2 reports/evidence/rn1_maker_followups_20261205/favourite_and_momentum_settle_refresh.{txt,json} \
    reports/evidence/rn1_maker_followups_20261205/settlement_refresh_2120Z.json
python3 scripts/reference_traders/rn1_followups_soccer.py reports/evidence/rn1_g1_taker_20261205/settlements.json OUT.txt OUT.json \
    <rc1_completion_20261203>/tapes/rec_tennis/frames/tri_20261129T1{4,5}.jsonl.gz
python3 scripts/reference_traders/rn1_front_queue_harness.py --selftest $S/selftest
python3 scripts/reference_traders/rn1_front_queue_harness.py --books <b15>/tape/ladder.jsonl.gz --trades <b15>/tape/trades.jsonl.gz \
    --settle <b15>/outcomes.json --out $S/btc
python3 scripts/reference_traders/rn1_front_queue_adapt_pmus_touch.py \
    reports/evidence/sports_reward_at_size_20261205/tape_ws_status_touch_1800_2048Z.jsonl.gz \
    reports/evidence/sports_reward_at_size_20261205/tape_trade_rows_1800_2048Z.json.gz \
    reports/evidence/queue_position_20261205/tape_markets_public_bbo.json,reports/evidence/sports_reward_at_size_20261205/tape_markets_public_bbo_extra.json,reports/evidence/rn1_maker_followups_20261205/settlement_refresh_2120Z.json $S/touch
python3 scripts/reference_traders/rn1_front_queue_harness.py --books $S/touch/books.jsonl.gz --trades $S/touch/trades.jsonl.gz \
    --settle $S/touch/settle.json --families "tennis,table tennis,TT props" --out $S/touch_out
```

## Where the inputs come from

- **`rn1_followups_eval.py`** runs `scripts/l5_sports_eval/queue_position_tape.py` unchanged (via `runpy`). Its outputs go to the scratch directory.
- **The soccer frames** live in the `origin/dev/l5-rc1` analysis tree (`analysis/l5/sports/rc1_completion_20261203/tapes/rec_tennis/frames/`). They are not copied here.
- **The BTC15m tape** (`<b15>`) was built by `scripts/btc15m_confirm/build_tape.py`, another agent's tape builder. Its outputs are not copied here.
