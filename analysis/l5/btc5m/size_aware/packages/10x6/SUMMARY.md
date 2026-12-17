# BTC5m size-aware stage 10x6: approval summary

Generated offline by scripts/l5_btc5m_arming_package.py --stage 10. Synthetic campaign id; no account data; nothing approved or armed.

```
SIZE-AWARE STAGE 10x6: 10 contracts per side x 6 windows (each window one BTC5m market)
NOT APPROVED, NOT ARMED: engineering package for owner review; every value below needs the owner's approval in their own words for an exact SHA.
Limits (the SAME table is in L5_BTC5M_STAGE_LIMITS and in every document's size_stage_limits):
  gross exposure (envelope aggregate = per market = approval total): 9.60 USD
  per side (L5_BTC5M_STRADDLE_MAX_SIDE_USD, module side_usd):       8 USD
  unmatched (lane + SIZE_ALL_LIMITS):                              8 USD
  window loss (document, lane, SIZE_ALL_LIMITS):                   8 USD
  campaign loss (document + loss halt):                            48 USD
  daily loss (envelope + approval) = campaign loss + exposure:     57.60 USD
Worst cases (reference opening B: dearer leg 0.80, other 0.16; LIMITS_BY_SIZE.md):
  one-sided loss per window (dearer leg fills alone, settles 0):  8 USD
  one-sided loss, whole stage (every window):                     48 USD
  in-flight cancel race, one side (2c re-price, both fill):       16.20 USD
  in-flight cancel race, gross:                                   17.80 USD
  (a cancel race above the stated unmatched / window loss limit is REFUSED by the whole-set risk check; the stated limits bind)
Taker recovery allowance: 0.80 USD per window (= 0.08 USD per contract x 10), a DOLLAR cap that binds; per-contract bound 0.08 USD (L5_BTC5M_OPEN_TAKER_MAX_LOSS_PER_CONTRACT or the stage)
  recovery grant in THIS package: NOT GRANTED (envelope taker_allowed=False; maker completion only)
  whole-leg recovery at pair 1.00: fee 0.18, allowance needed 0.18 -> within
  whole-leg recovery at pair 1.02: fee 0.19, allowance needed 0.39 -> within
  whole-leg recovery at pair 1.08: fee 0.23, allowance needed 1.03 -> REFUSED (LOSS_ABOVE_MAX)
Funding / headroom needed (one window's gross exposure + whole campaign loss + allowance): 58.40 USD
  L5_ACCOUNT_MAX_EXPOSURE_USD and the shared reservation must cover 9.60 USD across all lanes
  free cash must also cover every earlier unsettled window still open (x (1 + overlap))
Opening: L5_BTC5M_OPEN_QTY=10 with L5_BTC5M_OPEN_QTY_STRICT=ON (exactly the stage or nothing); max_imbalance_shares must be >= 10 in L5_BTC5M_WINWIN_SEED_PARAMS
NOT EVIDENCED: book depth, queue position, partial fills and price impact at this size.
```

Validation: OK
