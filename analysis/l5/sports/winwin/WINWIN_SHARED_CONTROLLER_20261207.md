# Sports Win-Win against the Friday BTC5m reference (7 Dec 2026)

Offline research only. Nothing is deployed, armed or authorized; there is no taker change.
Labels: venue = settled at the venue; SIMULATED = replay.

## 1. Behavioural reference: btc5m-campaign-20261204-1505z

- **Production SHA: `99e4a7bc3`** (`release/l5-btc5m-fill-price-rc2`, service
  l5-btc5m-live). Entry mode STRADDLE (`src/l5_btc5m_controller.py`).
  Sources: `reports/l5_release_package_20261204.md`,
  `reports/l5_btc5m_campaign_1505z_baseline_metrics.{md,json}` and
  `reports/l5_btc5m_1510z_and_taker_audit_20261204.md` (at a4f6acb59).
- **Limits:**
  - $0.55 aggregate and per market;
  - $0.60 daily, campaign and allowance; $0.20 window loss;
  - $0.30 per side; $0.10 unmatched; 0.02 trajectory dip;
  - taker completion only: $0.10 max order, 0.01 min margin, 1 tick slippage, fee floor 0.11;
  - pair-cost target 0.96 (taker completion capped at 0.90 in code);
  - 24 windows, hard stop, no rearm.
- **Result (venue):**
  - 24 windows, 379 submitted, 120 post-only rejects;
  - settled +$0.0312 (cash delta 0.0312, unexplained 0);
  - matched +$0.2735, residual -$0.2423, fees $0, rewards/rebates none;
  - 11 win/win windows, 10 losing windows, worst window -$0.0468.
- **Maker/taker, verified from the venue:**
  - 175 maker fills and 19 taker fills. Every taker leg was a
    `STRADDLE_COMPLETING_CROSS` completion: a light-side buy after a spike,
    admitted only when held avg + offer <= 0.90. Other cross attempts were
    refused with `TAKER_PAIR_NOT_PROFITABLE`.
  - There was no taker entry and no taker same-side add. Venue fee was 0 on the taker legs.
- **Reusable logic:**
  1. Touch quoting on both sides with small clips (0.02-0.08) and about a 5 s
     requote/replenish. This turned oscillation into fills.
  2. Asymmetric inventory is tolerated. The heavy side is held, not averaged
     down (`HEAVY_SIDE_BELOW_COST`), and a same-side add is admitted only if it
     does not lower the locked floor (`PAYOFF_NO_QUANTITY`,
     `win_win_quantity` / `_lock_protect`).
  3. Selective taker completion at pair <= 0.90, size-capped.
  4. No forced pairing: an unmatched leg rides to settlement.
- **Excluded:** D' whole-position completion (`l5_whole_position`) is research
  only. It is not in either release tree.

## 2. Against the sports RC5 controller

| Element | BTC5m 99e4a7bc3 | Sports RC5 (`pmus_sports_two_sided`, best-bid mode = Configuration D) |
|---|---|---|
| Touch maker quoting + replenish | yes, 0.02-0.08 clips, ~5 s | yes, 2-contract ladder levels 0-3, replenished (parity: 62/45 replenished levels in the harness) |
| Independent fair gate | none (book only) | yes (intl / Kalshi live fair); sport-specific: keep |
| Heavy-side floor guard on same-side adds | yes (payoff floor) | partial: residual cap / joint exposure; no floor test. D added 4 levels of jesflo in one second |
| Selective taker completion | yes (<= 0.90, $0.10) | no; edge-taker is a separate entry/exit lane |
| Reward eligibility/competitiveness | n/a | ledger THEORETICAL; PAID $0 |

**Smallest shared-controller adaptation (proposal; not implemented, as it
touches the order path):** keep the sports engine as the one controller and
add two default-off rules built on the payoff module that both lineages
already share (`src/pmus_l5_payoff.py`: `outcomes`, `after_buy`):

1. `PMUS_BEST_BID_FLOOR_GUARD`: a best-bid same-side level is admitted only if
   `min(outcomes(after_buy(...)))` does not fall below the current floor, or
   its added unpaired value is within the residual cap. This is Friday's
   `PAYOFF_NO_QUANTITY` rule.
2. `PMUS_BEST_BID_TAKER_COMPLETION` (needs a separate taker authorization): a
   completion of the unpaired quantity only, crossing at the opposite ask when
   held avg + ask + fee <= cap. Cap 0.90 (Friday), $ cap per order, 1 tick
   slippage, through the existing edge-taker transport and its loss latch.
   No taker entry and no same-side taker.

Offline parity requirement: with both flags off, the harness matches
`e6a3f662b` exactly (shown for RC5). V1 below reproduces D's settled
-$7.1524 to the cent.

## 3. Four variants on identical sports observations (SIMULATED except V1)

`variant_compare_20261130.py` uses D's 21 real fills, the recorded touch per
market, and the venue settlements, 30 Nov 16:30-20:28Z. Result:
`variant_compare_20261130_result.json`.

| Variant | Settled, fee 0 | Settled, fee 0.07p(1-p) | One-sided markets | Taker legs | Worst market |
|---|---|---|---|---|---|
| V1 pure maker (= D, venue) | **-7.15** | -7.15 | 9 | 0 | -3.64 |
| V2 maker + taker completion <= 0.90 | -0.62 | -2.14 | 4 / 6 | 5 / 3 | -3.64 |
| V3 taker-led same-side accumulation | -8.39 | -8.97 | 9 | 21 | -3.98 |
| V4 maker + taker completion <= 0.96 | -1.16 | -1.24 | 4 | 5 | -3.64 |

- **Adverse selection** (D fills, mean markout per contract): +0.1c at 5 s,
  +0.3c at 30 s, -1.1c at 120 s, -2.9c at 300 s. Fills drift against us
  over minutes.
- **Fees:** venue-observed 0 (BTC5m taker legs). The modelled 0.07p(1-p) costs
  $0.14-0.58 here and flips two V2 completions.
- **Rewards:** PAID $0 confirmed; $0.06/day THEORETICAL, not added.
- **Tail:** jesflo -3.64 is in every variant. Four levels filled in one
  second, and no opposite ask ever reached the cap. Only a floor guard
  (rule 1) or a smaller clip changes it.
- **Asymmetric inventory:** V2/V4 leave 4 markets one-sided; no forced pairing.

**Reading:** taker-led same-side accumulation is strictly worse (it pays the
spread on the same exposure). Selective completion recovers most of D's loss
on this day. One TT market (mylmat-mardom +2.09) carries it. The test is
in-sample, on one day, with 10 markets. It assumes the touch was executable
for 2-7 contracts, and it cannot see completions after 20:28Z. It does not
establish positive expectancy.

**Recommendation:** next research step is V4-style completion (<= 0.96, the
spring target) together with the floor guard, replayed on the other recorded
sports days (22-27 Nov fills, 51 markets), before any taker request. Taker
stays off until owner-authorized.
