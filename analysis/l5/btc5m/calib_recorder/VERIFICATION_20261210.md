# BTC5m strike, settlement and timestamp verification — 2026-12-10

Read-only. Sources: public gateway (`/v1/market/slug/{slug}`,
`/v1/asset-prices/history` 1-s buckets), and the BTC5m lane's
`L5_BTC5M_STEP.late` log fields (13:00Z–13:55Z and 00:00Z–00:15Z).
Scripts: `verify_strike_settle.py`, `measure_candle_timing.py`. Raw per-window
output: `windows_20261210.json` (11:00Z–12:55Z slugs return 404: no
markets were listed in that period).

## Strike and settlement (144 settled windows, 00:00Z–13:55Z)

| check | result |
|---|---|
| `priceToBeat` == candle at `windowStart − 1` | 144 / 144 |
| `settlementPrice` == candle at `windowEnd − 1` | 144 / 144 |
| `settlementPrice` == candle at `windowEnd` | 0 / 144 |
| implied outcome (`candle(we−1) ≥ strike`) == venue `outcomePrices` | 144 / 144 (no ties) |
| next window's strike == this window's settlement | 142 / 142 adjacent pairs |
| lane-logged `strike` == venue `priceToBeat` | 15 / 15 logged windows |

So `settle_bucket = window_end − 1` in `l5_btc_reference.py:324` is right.
The venue's market record now carries `assetPriceTerms.settlementPrice`,
which the code does not read. The lane's `resolution` block was logged
at window end, when the market still read `MARKET_STATE_OPEN`, so
`settlement_px` is null there. Venue settlement arrives later.

Lane windows 13:00Z–13:55Z (strike → settlement, outcome): 1300 48221.52→48536.52 UP;
1305 48536.52→48339.72 DOWN; 1310 →48393.28 UP; 1315 →48503.01 UP;
1320 →48443.36 DOWN; 1325 →48482.82 UP; 1330 →48079.69 DOWN; 1335 →48085.48 UP;
1340 →48077.01 DOWN; 1345 →48059.73 DOWN; 1350 →48056.26 DOWN; 1355 →48141.75 UP.
The lane's last logged step is about 33 s before close, so its logged
candles never include the settlement bucket. The implied settlement
comes from the venue's own candle series, not from the lane log.

## Timestamp semantics

- Live poll, 44 new candles. A candle stamped T first appeared **0.07–0.4 s
  after T** (request-send − T: median +0.37 s, min +0.07 s). Receipt
  − (T+1): median −0.53 s, min −0.83 s. **No candle was revised.**
- Server clock (HTTP `Date`, 1 s resolution) against the local clock:
  offset within [−0.01, +0.10] s. A clock offset does not explain the
  negative lag.
- **Conclusion:** the candle stamped T is the 60-second average **as of
  instant T**. That is its event time: the last 1-s BRTI price included
  is at T. It is not a bucket covering [T, T+1). The code's comment "a
  bucket stamped t covers [t, t+1): it has ENDED at t+1" (`:318-319`) is
  off by one second. As a result, `index_age_s` and `receive_lag_s` read
  about 1 s too small, which accounts for the lane's median −0.085 s and
  min −0.90 s. Polling adds 0–1 s on top. `seconds_left = (we−1) − T` is
  unaffected, because it counts the remaining samples correctly.
  The `CLOCK_MISALIGNED` guard (age < −2 s) keeps ~1 s less margin than
  intended. This is reported only. The money path is unchanged and not
  touched here.
