# Reward ledger: the one reward input (30 Nov 2026, issue #251)

Branch `dev/l5-reward-aware`. Development only; nothing here is deployed.

## Rule

Any component that wants a reward number (the adaptive brain of PR #254
included) reads it from the reward ledger. It does not compute qualifying
liquidity, pool share, the minimum payout or paid reconciliation itself, and
it starts no reader, poller or service of its own.

## The accessor

`Engine.reward_ledger_snapshot(now=None) -> dict` (`src/pmus_sports_two_sided.py`)

Read-only: no request, no log line, no state change, never raises. With
`PMUS_REWARD_LEDGER` off (or nothing measured yet) it returns
`{"v": 1, "on": false, "markets": {}, "calibration": {"calibrated": false,
"applied": 0.0}, ...}`, so a consumer needs no flag check of its own.

Schema v1 (keys are only ever added):

| Key | Meaning |
|---|---|
| `v`, `on`, `as_of`, `reward_day` | schema, flag, read time, venue reward date (UTC-5 assumed) |
| `min_scope_assumed`, `min_scope_basis` | the minimum-payout aggregation ASSUMPTION in force and its evidence |
| `calibration` | `ratio_paid_over_projected`, `resolved_market_days`, `calibrated`, `applied` (0 until calibrated, never above 1) |
| `venue_rows` | account totals `paid_usd`, `pending_usd`, `skipped_usd` (rows stored exact-once) |
| `markets[slug].paid_usd / pending_usd / skipped_usd` | the venue rows of this market on this reward date |
| `markets[slug].payable_usd_per_hour` | conservative rate x calibration; 0 below the minimum, 0 until calibrated, 0 when the trading edge after costs is negative |
| `markets[slug].theoretical_usd_per_hour` | conservative rate with no minimum and no calibration (information only) |
| `markets[slug].periods[]` | `programId`, `period`, `eligible`, `qualifying_contract_s`, `resting_contract_s`, `measured_s`, `avg_pool_share`, `projected_usd`, `below_minimum`, `minimum_shortfall_usd`, `payable_usd`, `label` |
| `label` | "THEORETICAL except paid_usd (venue PAID rows)" |

Only `paid_usd` is money. Every other figure is THEORETICAL and must not be
shown, stored or summed as earned.

## PR #254 (`dev/l5-adaptive-brain-core`, draft, base `release/pmus-integrated-33c88f338`)

What it is: `choose_plan` in `src/pmus_rn1_adaptive_size.py` (a bounded
chooser over subsets of the best-bid additions already admitted) and a
24-line block in `_rn1_best_bid_ladder` behind `PMUS_L5_BRAIN=1`.

Does it compute rewards? No. At head `a31ae6d04` it has no qualifying
liquidity, pool share, minimum or paid reconciliation code. Its `evaluate`
contract returns `(trading_net_lower, payable_reward_increment,
capital_cost)` and the engine's `brain_evaluate` returns `None` for the
reward ("all_fill_edge_proxy_no_reward"). Nothing is duplicated today.

Where the ledger plugs in, when reward credit is authorised:

| In PR #254 | Replace with |
|---|---|
| `brain_evaluate` second return value (`None`) | a value derived from `self.reward_ledger_snapshot()["markets"].get(slug, {})`: `payable_usd_per_hour` (already 0 below the minimum, uncalibrated or on a negative edge) scaled to the plan's horizon |
| any future share / minimum / paid-fraction maths inside `choose_plan` or the brain block | not written: the snapshot's `periods[]`, `calibration`, `venue_rows` |
| `why_s["brain"] = "all_fill_edge_proxy_no_reward"` | unchanged until then; later e.g. `"...reward_from_ledger_v1"` |

Not to be reused by the brain for reward input (they belong to other,
older paths and would be a second calculation): `rn1_reward_qualifies`,
`rn1_reward_pool_projection`, `rn1_incentive`, `rn1_paid_fraction`,
`RL.score`, `RA.candidate`, `R.quote_estimate` called directly.

Caveat for the integrator: the snapshot is per market, not per incremental
order. A per-order reward increment is not verified by any venue source
(`best_bid_reward_verified` returns 0 for that reason), so the brain may use
the market figure to compare plans but must not treat it as a per-order
credit. Both branches touch `_rn1_best_bid_ladder` / `_rn1_best_bid` in
different places (the ledger hook is in `_rn1_best_bid`, before the ladder
call); no textual conflict is expected.

## Requests and timing

- Signed requests added: 0 (the rows come from the `reward_check` earnings
  read that already runs; asserted on the signed transport in the tests).
- Public requests: the ledger reuses EVERY full book any engine caller
  reads through `Venue.gget` (selection ranking, marginal-EV book, reward
  share, the depth gate when `PMUS_TWO_SIDED_MIN_TOUCH_QTY` > 0), kept by
  `Venue.gget` itself, and the engine's programme cache. It does not depend
  on the depth gate (production runs with min_touch_qty 0). The websocket
  carries best bid/ask only and the international snapshots are another
  venue's book, so neither can score a programme.
- Only when no cached book is younger than `PMUS_REWARD_LEDGER_BOOK_S` does
  it ask for one, in the background:
  - single flight: none is started while one is in flight, however long it
    hangs (one extra thread at most); HTTP timeout
    `PMUS_REWARD_LEDGER_FETCH_TIMEOUT_S` (5 s); a late answer is dropped;
  - at least `PMUS_REWARD_LEDGER_MIN_GAP_S` (10 s) apart and never more
    than 6 a minute whatever that setting is;
  - through `Venue.gget_quiet`: no draw on the request scheduler's
    source-IP bucket and a 429 is NOT passed to the signed budget; a 429
    stops ledger reads for `PMUS_REWARD_LEDGER_429_BACKOFF_S` (600 s);
  - none while the signed budget is cooling down;
  - `PMUS_REWARD_LEDGER_FETCH=0` makes it cache-only.
- No network call on the order / cancel path. A measurement slower than
  `PMUS_REWARD_LEDGER_BUDGET_MS` (25 ms) switches the ledger off for
  `PMUS_REWARD_LEDGER_BACKOFF_S` (60 s). Counters are in
  `REWARD_LEDGER.stats`.
