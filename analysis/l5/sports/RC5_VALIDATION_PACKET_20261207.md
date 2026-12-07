# Sports RC5: disarmed shadow approval request and live probe envelope (7 Dec 2026)

Code **adb00abce** (branch `dev/pmus-sports-baseline-recovery-rc5`; funnel
fix cfd8cea0a + ATP Challenger fair mapping). The deploy trigger commit is
the commit that appends this release to `deploy/pmus_spring_l5/DEPLOY_TRIGGER`
(see the end of this file). Nothing here is deployed, armed or approved.
Labels: THEORETICAL = repo scoring; PAID = venue earnings rows.

## 1. Shadow duration

| Event the acceptance needs | Time it needs |
|---|---|
| First funnel record, venue tick reads (2/s), seats filled | < 2 min |
| Quiet-book resnapshot cycle (4 s interval, 2 reads/s) | < 1 min per cycle |
| 60 funnel records (one per 60 s) | 60 min |
| Request load in steady state (public rps, 429s) | 30-60 min |
| Rotation: a watched market closes and its seat is refilled | one match length: tennis 1.5-2.5 h, NBA/NHL 2-2.5 h |

24 h is not needed: no acceptance metric depends on a daily cycle. Rewards
accrue daily but none are payable in shadow. Rotation is the one slow event.
Minimum: **60 min on an active slate**, extended to at most **3 h** until one
refill is observed. Start it when at least 20 sports markets are live or
within 6 h of start (for example 23:30Z, the NBA/NHL evening and ATP
Challenger sessions).

Exit criteria (all, else rollback). Updated 7 Dec for the approved 16-market cap
(RC5 34c98d376 is deployed disarmed by owner approval):
- at least 60 `L5_REWARD_FUNNEL` records; **subscribed >= 14 of the 16-seat
  cap (`PMUS_RC4_WS_CAP=16`) in at least 90% of them**. Why 14 and not 16:
  `subscribed` counts only markets with a paying programme that are in the
  socket's want set. A seat whose market closes is freed and refilled on the
  next drain pass, and the hysteresis (`PMUS_WS_MIN_HOLD_CYCLES=3`) can hold
  a seat on a market that lost its programme for up to 3 passes. Two seats
  in transition is the allowance. A record below 14 more than 10% of the
  time means the ranked universe is thinner than 16 (report it) or a
  subscription defect;
- `depth_complete / subscribed` >= 0.8 for the fresh allocation (section 3);
- tick known on >= 90% of evaluated markets (`reward_projection_unavailable:
  missing_venue_tick` <= 10%);
- `rc4_refills` >= 1 (else extend to 3 h, then report it as unobserved);
- public reads <= 2.5 rps, 0 signed 429s, 0 `*_ERROR` kinds, 0 tracebacks;
- **0 orders submitted, 0 cancels of own orders, 0 fills**; heartbeat
  `submission_lock` locked throughout.
- reported, not gated: `no_independent_fair` count before/after the ATP mapping.

## 2. Approval request: disarmed shadow deployment

Service `pmus-spring-l5-probe` (d84d9a68). Mechanism per `RELEASE_PROCESS.md`:
the build follows the deploy trigger commit (`deploy/pmus_spring_l5/DEPLOY_TRIGGER`
appended), so the first build is not SKIPPED. Confirm the running commit equals the trigger SHA.

Variables. Changes are marked +; every other variable stays as it is now and must be read back unchanged:

| Variable | Value |
|---|---|
| `PMUS_TWO_SIDED_SUBMISSION_LOCK` | `1` (locked; never `0`, no window) |
| `PMUS_L5_BRAIN_ACT` | `0` |
| `PMUS_EDGE_TAKER`, `PMUS_EDGE_TAKER_ONLY` | `0` |
| `PMUS_L5_HYBRID_SHADOW` | `1` |
| `PMUS_L5_HYBRID_REWARD_DIAGNOSTIC` | `1` |
| `PMUS_RC4_WATCH_SUBSCRIBE` | `1` |
| `PMUS_RC4_CAUSAL_FRESHNESS` | `1` |
| `PMUS_RC4_RESNAPSHOT` | `1` (must be on: the funnel fix's depth refresh runs on it) |
| `PMUS_RC4_EVENT_RISK_CACHE` | `1` |
| `PMUS_RC4_CALIBRATED_ADVERSE` | `1` |
| + `PMUS_RC4_FUNNEL_FIX` | `1` |
| + `PMUS_RC4_WS_CAP` | `16` (section 3) |
| `PMUS_RC4_RESNAP_PER_CYCLE` | `2` (default) |
| + `PMUS_KALSHI_ATP_CHALLENGER` | `1` (fair mapping only) |

No limit, stop, size, allowlist or account-risk variable changes.

Rollback: on any failed exit criterion, an order or cancel of our own, or a
traceback, redeploy RC4 trigger **412f9a2a2** (code 0bdcfc619) and unset the
three + variables. Flags off reproduce RC4 exactly (parity in section 6).

## 3. 16 fresh seats against 24 with some stale depth

- WebSocket seats cost nothing. The binding resource is the resnapshot
  budget for quiet books: 2 reads/s x 8 s freshness = **16 quiet books kept
  fresh at most**. With 24 seats, up to 8 quiet books are always
  `missing_input:fresh_depth`. The FIFO resnapshot queue then spreads
  staleness over all 24, including the best-ranked.
- Value of the extra 8 seats: a stale seat cannot be evaluated, so its
  decision value is 0. Its option value is pre-warming a rank 17-24 market
  for a refill. The reward value at stake is cents a day: D's whole
  3-market campaign accrued $0.06 THEORETICAL a day, with $0 PAID.
- **Recommendation: `PMUS_RC4_WS_CAP=16`, ranked by reward competitiveness
  (cached `usd_per_hour`).** Re-test 24 only if the shadow shows
  depth_complete >= 0.9 at 16. That would mean most books are not quiet and
  the budget has room.

## 4. The 26 pre-existing failures (identical with and without RC5)

| Tests | Root cause | Touches execution / authorization / reconciliation / risk? |
|---|---|---|
| test_orderbook (5), test_spread_scanner (9), test_deploy_fallthrough_guard (2) | `httpx` missing in this sandbox (legacy Kalshi client import, `src/auth.py`) | No (environment) |
| test_pmus_spring_l5_deploy::watch_patterns..., test_probe_image_completeness::copied_modules... | `src/pmus_duration_rank.py`, `src/pmus_campaign_economics.py` copied into the image but not in `watchPatterns` | Deployment hygiene: a change to them would not trigger a build. Not risk. **FLAG** for release process |
| test_pmus_spring_probe_readiness (6) | fixture market dated 2026-09-03; `strict_evidence_too_close_to_settlement` with the real clock (calendar rot) | **FLAG: entry-readiness gate** of the spring probe (BTC/Gemini lane, not sports). It fails closed (refuses), so it is safe, but its tests are not exercising it |
| test_shutdown_settlement_liveness (2) | `shutdown_settle_pass` calls all 24 markets, test expects `SETTLE_AUDIT_BATCH=5` | **FLAG: settlement/reconciliation liveness** of `pmus_l5_continuous_session` (a separate session, not the sports engine). Behaviour is broader than the test intends, not narrower |

None is in the sports engine order path, place()/cancel, the account-risk
or loss-stop code, or the submission lock. Three groups are flagged above.

## 5. Reward competitiveness (what is computable)

Computable now, per market, from venue data:
- Programme terms (`/v1/incentives`): pool rate, `maxSpread`, `targetSize`, `df`.
- Our queue share at the touch for 2 contracts against the public book's
  competing size inside the band (`pmus_reward_led.score` ->
  `pmus_sports_rewards.quote_shares`). Raw share, then x CONS_FACTOR, then
  x the pregame factor. This is `usd_per_hour`, THEORETICAL. It is the
  ranking key the funnel fix uses.
- Venue tick (needed for band arithmetic): now read in the background under the funnel fix.

Not computable from venue data:
- **Pool scope.** Whether a programme's pool is per market or shared across
  its markets. Crypto census evidence: shared. Treat it as shared (divide by
  the programme's market count) or as unknown, never as per market.
- **Attribution.** Earnings rows (`/v1/incentives/earnings`) carry no
  programme id, so a PAID row cannot be tied to a market or a share.
  Evidence: 86 PAID of 145 rows, 82 under $1, minimum row $0.01. The
  minimum-payout rule per programme-day is inferred, not stated.
- **Calibration.** THEORETICAL-to-PAID calibration is 0 so far, since there
  have been no PAID rows on our campaign markets since D.

Likely payable share: per market at 2 contracts it is below 1% of the
competing band size on deep US books. D's figure was $0.06/day accrual for
3 markets. **Payable expectation: about $0** until a programme-day minimum
is met; not a reason to trade.

## 6. Independent fair: concrete step

`PMUS_KALSHI_ATP_CHALLENGER=1` (adb00abce, default off) prices `atp` slugs
on `KXATPCHALLENGERMATCH` through the existing `KalshiRef` /
`pmus_sports_kalshi.match`. It uses the match-winner rule test and fails
closed on a main-tour or set market. Live public read 7 Dec: KXATPMATCH has
0 open, KXATPCHALLENGERMATCH has open markets. Note: the default `atp`
path applies the game-winner rule (`" game"`) to tennis rules that say
"match". That probably refuses every KXATPMATCH market too; to be checked
against a live main-tour rule when the season resumes.

Parity (real Engine.run, simulated venue, D ladder, expanded limits, pace
12, 400 steps): orders 176, worst -$8.67, 0 violations, identical to
e6a3f662b with RC4 flags off, on, and on + funnel fix.

## 7. Live probe envelope (draft; needs separate owner approval)

| Item | Value |
|---|---|
| Release | the shadow-validated SHA, unchanged |
| Window | `PMUS_TWO_SIDED_SUBMISSION_LOCK=window:<start>/<start+4h>`, completion grace 2 h, no automatic re-arm |
| Markets | 1 at a time (`PMUS_TWO_SIDED_MAX_MARKETS=1`); NBA/NHL/CFB/CBB moneylines with a fresh independent fair; ATP Challenger only if its fair is confirmed in shadow; table tennis and favourites/longshots outside 0.30-0.70 excluded |
| Mode | maker only, best-bid touch level only (`PMUS_BEST_BID_LEVELS=0`), pair admit on, no taker, brain act off |
| Size | 2 contracts per order; 1 resting order per side |
| Per market | spend $6, residual (unpaired) $1.00, pair cap 0.96 |
| Campaign | spend $15, total unpaired $2, stop **$3** counting resting orders (exact) |
| Daily | existing daily halt unchanged (tighter campaign stop binds) |
| Stop conditions | campaign stop, 2 one-sided settlements in a row, any reconcile mismatch, any 429 cool-down, watchdog halt |
| Report | settled realized only; PAID rewards separate; no rollover |

All caps are under D's ($12 per market, $15 stop, $150 spend) and under the
account limits as last read. **Headroom NEEDS READ-ONLY RE-VERIFICATION
before approval:** lifetime realized against the ceiling (last known: room
about $8 against $85, 1 Dec), drawdown capacity (last $10.82, 1 Dec),
sports lane cap $30, cash, and no carried positions or orders. The $3
stop must be <= min(lifetime room, drawdown capacity) at that read.
