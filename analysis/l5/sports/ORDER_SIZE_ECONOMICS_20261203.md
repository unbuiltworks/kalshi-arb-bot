# Order-size economics: are $1 orders too small? (3 Dec 2026)

Status: economic assessment only. Nothing deployed; no capital or limit
changed. All figures MODELLED; nothing realized.

## Method

- Books: 34 PMUS books (3 per programme) snapshotted ~00:40Z
  (`order_size_20261203/books_20261203.json`); live programme terms from the
  public incentives endpoint (`programs.json`).
- Scorer: the engine's own `pmus_sports_rewards.ladder_quote_estimate`
  (walk to targetSize, DF discount, maxSpread rule). Books shallower than the
  target are padded one tick beyond their last level. Quote: one YES bid and
  one NO bid of $S each at the touch.
- Calibration to the venue: the scorer is scaled to our 116 venue-paid reward
  rows (`reward_grouping_20261202/rows_116.csv`, paid $ per resting
  contract-hour, live periods), with the scale fixed at the $1 size so the
  scorer's saturation shape still applies at larger sizes (ATP 0.80, ATP
  doubles 0.20; others 1.0 where the model was already at or below history).
- Fills 0.54 per resting contract-hour (measured live). Cost per filled
  contract: 4c (central), 7.7c (historical realized), 10.6c (ATP tape
  replay of favourite-simple, settled).
- Hours per day: ATP singles 8, doubles 3, NHL 5, ITF 6; one market at a time.

## Per day (reward payable-scaled; net = reward - filled x cost)

| Programme | $/order | Reward | Net @4c | @7.7c | @10.6c | Working capital | Worst single-market loss |
|---|---|---|---|---|---|---|---|
| ATP singles | 1 | 2.49 | +1.74 | +1.04 | +0.50 | $4 | $2 |
| | 5 | 11.24 | +7.49 | +4.01 | +1.30 | $22 | $12 |
| | 10 | 20.08 | +12.57 | +5.63 | +0.19 | $43 | $23 |
| | 25 | 38.22 | +19.46 | +2.11 | -11.49 | $109 | $59 |
| | 50 | 55.31 | +17.79 | -16.91 | -44.11 | $217 | $117 |
| | 100 | 72.84 | -2.19 | -71.59 | -125.99 | $434 | $234 |
| ATP doubles | 1 | 5.60 | +5.26 | +4.94 | +4.69 | $4 | $2 |
| | 5 | 6.00 | +4.27 | +2.67 | +1.41 | $21 | $11 |
| | 10 | 6.05 | +2.59 | -0.61 | -3.12 | $42 | $22 |
| | >=25 | 6.1 | negative | | | >=$104 | >=$54 |
| NHL | 1-100 | 0.05-5.09 | negative at every size and cost | | | | |
| ITF | 1-100 | 0.11-8.72 | negative at every size and cost | | | | |

## Caveats that move the ATP-singles sign

1. The snapshots are PREGAME books scored under LIVE terms. The live-tape
   replay (`ATP_HYBRID_ECONOMICS_20261203.md`) gives about half this reward
   at the same quote size ($0.17/h at 2 contracts per side). Halved, ATP
   singles at $5 nets about +$1.9/day at 4c and -$1.6/day at 7.7c: the sign
   depends on adverse selection, which the tape replay measures at -10.6c.
2. The rewards require continuous two-sided quoting at the touch. The current
   controller does not do this (the $1 residual cap and the 0.97 pair cap stop
   it), so much of the modelled reward needs inventory headroom above $1.
3. ATP doubles: the reward rate rests on 10 paid rows ($0.36 per
   contract-hour median); its trading P&L is unmeasured. A live fair needs
   the default-off `PMUS_KALSHI_DOUBLES`; the intl books clear at match start
   and Kalshi's pregame doubles spreads are 17-53c.
4. Esports (Dota 2 and Valorant rank like doubles) is excluded by owner
   policy; UTR has no live fair.

## Verdict

- $1 is not "too small" for the payout floor: ATP singles at $1 models about
  $2.5/day payable if quoted about 8 h, which clears the $1 account-day floor.
- A larger size does not fix the economics. Reward per contract falls as our
  share of the score saturates, while fill cost per contract stays constant.
  Net peaks at $5-10 per order for ATP singles and at $1-5 for doubles, then
  turns negative. NHL, ITF and CS2 are negative at every size.
- Minimum economically viable size: ATP doubles, $1 already (scaling past $5
  destroys it). ATP singles: none can be shown robustly; it is positive only
  if adverse selection is at most about 4-7c per contract, which the tape
  replay contradicts.
- The binding constraints are adverse selection and quote coverage at the
  touch (inventory caps), not capital.
