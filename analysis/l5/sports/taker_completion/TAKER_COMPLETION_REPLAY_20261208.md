# Sports selective taker completion: wiring and replay (8 Dec 2026)

REPLAY / THEORETICAL. Offline. Nothing deployed, armed or approved. No figure
here is realized. Branch `dev/sports-taker-completion` from
`dev/sports-accumulator-corrections` c244d3010 (code 8809da2d). Owner
direction: issue #251, 14:06Z 8 Dec.

**Result in one line: per-contract economics are negative on both days in
all four configurations. The price-capped taker completion helps a little
per contract on both days at the approved envelope (+0.1c and +1.1c), fires
rarely (29 and 11 times), and fired 1 and 0 times inside reward-eligible
markets. It is not a profit claim.**

## 1. What was wired

The existing pieces, reused. No new service, no new transport.

- **Decision:** `sports_winwin_maker.taker_completion` (pure). It is the
  controller's selective taker completion with a price cap in place of the
  earlier floor-only bound, which admitted loss-locking completions.
- **Parameters:** the BTC5m taker completion's set (pair cost + fee within
  a cap less a minimum margin, a per-order dollar cap, slippage ticks), each
  with a hard ceiling. The BTC5m module itself is on another branch and is
  not imported.
- **Order path:** `Engine.place(..., "two_sided_complete_taker",
  post_only=False)`. The stage already exists in the engine's completion
  stages; the venue call is the one the engine's other non-post-only orders
  use.

The decision takes a completion only when all of these hold, at the limit
price and net of the gross taker fee:

1. it is on the side the market holds less of, for at most the unpaired
   quantity;
2. other side's average cost + limit + fee per contract ≤ cap − margin,
   and the cap cannot be set above 1.00;
3. the worst-case settlement floor of the whole inventory rises by at least
   the minimum gain, with every resting order assumed filled in every
   combination;
4. marginal locked payoff, quantity × (1 − other average − limit) − fee,
   is above zero.

No reward or rebate enters it. A refusal leaves the maker completion
resting: pairing is not forced, and an opener never needs a pair.

Switches: `SPORTS_ACC_ENABLED=YES`, `SPORTS_ACC_ORDER_GATE=1`,
`SPORTS_ACC_TAKER_COMPLETE=1`, and separately the engine's existing
`PMUS_TWO_SIDED_ALLOW_TAKER=1`. Without the last one nothing crosses.
Flags, read-back and bounds: `deploy/SPORTS_LIVE_VALIDATION_2.md`.

## 2. Method

- `replay_taker_completion.py`. Simulator and fill model are
  `replay_corrections.sim`, unchanged. It asserts that BASE and the reward
  gate at the 7 Dec request envelope reproduce the published decomposition
  rows (net and fills).
- **No tuning.** Fixed a priori: cap 1.00, margin 0.01 (all-in ≤ 0.99),
  floor gain ≥ $0.01, ≤ $1.00 per taker order, 0 slippage ticks, and the
  engine's own pair cap (limit + other average ≤ 0.97, before the fee).
  Reward gate: programme present, target ≤ 10,000, as before.
- **Envelope:** the last approved and running one (section 5 of the deploy
  file): 1 contract per order, $5 per market, unpaired ≤ $1.00, pair cap
  0.97. The 7 Dec request envelope (2 contracts, $6, 0.96) is in section 5
  for comparison with the earlier tables.
- Taker fill: at the ask of the first frame ≥ 3 s after the decision, only
  if still at or below the limit. Fee 0.0695·p·(1−p), banker's cent per
  order: 1c or 2c on one contract.
- All caveats of the earlier reports hold: two days, in-play tapes only,
  strict through-fills, slate sums and not a campaign P&L, 21 Nov programme
  data is a sport-median proxy. Rewards credited on these markets: $0 in
  every row. The per-campaign taker count bound is not modelled.
- No interval was computed for the taker's effect.

## 3. Results, approved envelope (1 contract, $5, unpaired ≤ $1, 0.97)

Floor = worst-case settlement payoff of a market's final inventory.

### 3a. 28 Nov (held out)

| Config | Contracts (taker completions) | Capital $ total / peak | Net $ | Net per contract | Residual $ (per residual contract) | Matched $ (pair cost) | Taker fees $ | Floor per market: worst / median / markets ≥ 0 | Programme: markets / contracts | Target ≤ 10k: markets / contracts |
|---|---|---|---|---|---|---|---|---|---|---|
| Baseline | 592 (0) | 282.54 / 5.00 | −14.54 | −2.5c | −13.20 (−13.8c) | −1.33 (1.005) | 0.00 | −1.00 / −0.55 / 20 of 74 | 39 / 318 | 5 / 49 |
| Reward gate | 49 (0) | 23.82 / 5.00 | −0.82 | −1.7c | −0.62 (−8.9c) | −0.20 (1.009) | 0.00 | −0.99 / −0.55 / 1 of 5 | 5 / 49 | 5 / 49 |
| Taker completion | 595 (29) | 283.88 / 5.00 | −13.88 | −2.3c | −13.66 (−15.7c) | +0.19 (0.999) | 0.41 | −1.00 / −0.54 / 22 of 74 | 39 / 319 | 5 / 49 |
| Reward gate + taker completion | 49 (1) | 23.82 / 5.00 | −0.82 | −1.7c | −0.62 (−8.9c) | −0.18 (1.009) | 0.02 | −0.99 / −0.55 / 1 of 5 | 5 / 49 | 5 / 49 |

### 3b. 21 Nov (reward columns are a proxy)

| Config | Contracts (taker completions) | Capital $ total / peak | Net $ | Net per contract | Residual $ (per residual contract) | Matched $ (pair cost) | Taker fees $ | Floor per market: worst / median / markets ≥ 0 | Programme: markets / contracts | Target ≤ 10k: markets / contracts |
|---|---|---|---|---|---|---|---|---|---|---|
| Baseline | 207 (0) | 98.62 / 4.99 | −9.62 | −4.6c | −10.24 (−31.0c) | +0.62 (0.993) | 0.00 | −0.99 / −0.17 / 9 of 33 | 33 / 207 | 3 / 11 |
| Reward gate | 11 (0) | 5.18 / 3.16 | −1.18 | −10.7c | −1.02 (−33.9c) | −0.16 (1.041) | 0.00 | −0.91 / −0.16 / 0 of 3 | 3 / 11 | 3 / 11 |
| Taker completion | 210 (11) | 98.53 / 5.00 | −7.53 | −3.6c | −9.28 (−31.0c) | +1.87 (0.979) | 0.11 | −0.99 / −0.14 / 11 of 33 | 33 / 210 | 3 / 11 |
| Reward gate + taker completion | 11 (0) | 5.18 / 3.16 | −1.18 | −10.7c | −1.02 (−33.9c) | −0.16 (1.041) | 0.00 | −0.91 / −0.16 / 0 of 3 | 3 / 11 | 3 / 11 |

Reward-eligible markets: five CFB markets with a 4,500 target on 28 Nov;
three NHL markets on 21 Nov by proxy (8,000).

## 4. Volume or price

Against the baseline of the same day, as in
`../accumulator_corrections/DECOMPOSITION_AND_VALIDATION_20261208.md`.

| Day | Config | Net $ | Change | From volume | From per-contract | of which market mix | of which within market |
|---|---|---|---|---|---|---|---|
| 28 Nov | Reward gate | −0.82 | +13.72 | +13.34 | +0.38 | +0.38 | 0.00 |
| 28 Nov | Taker completion | −13.88 | +0.66 | −0.07 | +0.73 | 0.00 | +0.73 |
| 28 Nov | Reward gate + taker | −0.82 | +13.72 | +13.34 | +0.38 | +0.38 | 0.00 |
| 21 Nov | Reward gate | −1.18 | +8.44 | +9.11 | −0.67 | −0.67 | 0.00 |
| 21 Nov | Taker completion | −7.53 | +2.09 | −0.14 | +2.23 | 0.00 | +2.23 |
| 21 Nov | Reward gate + taker | −1.18 | +8.44 | +9.11 | −0.67 | −0.67 | 0.00 |

- **Reward gate:** 97% (28 Nov) and 108% (21 Nov) of its change is volume.
  Its per-contract part changes sign between the days and between the
  envelopes (at the request envelope it is negative on both days: −5.9c
  against −3.0c on 28 Nov).
- **Taker completion:** all of its change is per contract, within the same
  markets. It is small: $0.66 on 592 contracts and $2.09 on 207. It moves
  loss from residual to matched: 28 Nov matched −1.33 → +0.19 for $0.41 of
  fees, while the residual loss did not fall (−13.20 → −13.66).
- **Combined:** equal to the reward gate alone to the cent. The taker fired
  once (28 Nov) and never (21 Nov) inside the reward-eligible markets. The
  combined improvement is volume-driven; the replay holds no evidence about
  the taker in those markets.

## 5. Request envelope (2 contracts, $6, unpaired ≤ $1, 0.96), for comparison

| Day | Config | Contracts (taker completions) | Net $ | Net per contract | Residual $ | Matched $ (pair cost) | Taker fees $ |
|---|---|---|---|---|---|---|---|
| 28 Nov | Baseline | 749 (0) | −22.71 | −3.0c | −23.27 | +0.56 (0.998) | 0.00 |
| 28 Nov | Reward gate | 59 (0) | −3.46 | −5.9c | −3.68 | +0.22 (0.991) | 0.00 |
| 28 Nov | Taker completion | 747 (50) | −17.70 | −2.4c | −17.39 | +0.49 (0.998) | 0.79 |
| 28 Nov | Reward gate + taker | 57 (4) | −1.61 | −2.8c | −2.09 | +0.57 (0.978) | 0.09 |
| 21 Nov | Baseline | 272 (0) | −6.81 | −2.5c | −9.59 | +2.78 (0.974) | 0.00 |
| 21 Nov | Reward gate | 19 (0) | −1.92 | −10.1c | −1.61 | −0.31 (1.044) | 0.00 |
| 21 Nov | Taker completion | 275 (11) | −8.05 | −2.9c | −10.01 | +2.13 (0.981) | 0.18 |
| 21 Nov | Reward gate + taker | 19 (0) | −1.92 | −10.1c | −1.61 | −0.31 (1.044) | 0.00 |

- Here the taker's per-contract effect is +4.95 on 28 Nov and **−1.16 on
  21 Nov**: its sign is not stable across envelopes.
- The earlier floor-only taker arm at this envelope (28 Nov −17.96 with 268
  taker fills and $5.01 of fees; 21 Nov +5.63 with 100) got its 21 Nov gain
  from completions the price cap refuses. The capped rule takes 50 and 11.

## 6. Honest position

- **Per-contract economics are not positive on either day in any
  configuration**, at either envelope. Best row: reward gate on 28 Nov at
  the approved envelope, −1.7c per contract, and the same gate is −10.7c on
  21 Nov.
- The taker completion is a small, rule-bounded improvement on both days at
  the approved envelope. It does not change the sign, and two days cannot
  separate +0.1c from noise.
- With the reward gate on, the taker almost never fires. A live run of the
  combination would measure the reward gate, not the taker.
- The residual leg is still where the money is lost (28 Nov: −13.66 of
  −13.88). A price-capped completion cannot reach a residual whose other
  side has moved away; that is the cap working, not a defect.
- A fully integrated profitable system is not demonstrated. No accumulation
  rule here is established by settled evidence.

Code SHA, tests and the release proposal:
`deploy/SPORTS_LIVE_VALIDATION_2.md`.
