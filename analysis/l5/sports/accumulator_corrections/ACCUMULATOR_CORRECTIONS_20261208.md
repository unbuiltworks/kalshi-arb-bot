# Sports accumulator: five corrections, replayed (8 Dec 2026)

REPLAY / THEORETICAL. Offline. Nothing deployed, armed or approved. No figure
here is realized. Branch `dev/sports-accumulator-corrections` from
`dev/sports-shadow-rc1` 35ce335e. Code SHA d20edc9ac (section 7). Full `tests/`
suite at that SHA: 9131 passed, 27 skipped, 1 xfailed, 0 failed.

**Result in one line: no correction, alone or combined, is profitable on the
held-out day. Opening selection and taker completion lose less; skew and
"more fills" do not help. The maker fill itself is adversely selected.**

## 1. Method

- Controller: `src/sports_winwin_maker.py` (pure, no order path). Baseline
  `BASE` = config C sizing and patient completion, with opening legs **not**
  gated on a reachable 0.96 pair (`open_pair_gate=False`).
- Harness: `replay_corrections.py`. Fill model is `replay_abcd.py`'s strict
  model unchanged: a resting bid fills only when that side's ask trades
  strictly through it, 3 s latency both ways, 60 s gap guard, displayed-size
  cap. No at-price or queue credit. Taker fee 0.0695·p·(1−p), maker 0.
- Parity: with config C the harness reproduces the published C numbers
  exactly (21 Nov +5.91, 28 Nov −23.52).
- Tuning: grids scored on 21 Nov only (`replay_corrections_tune_IS.json`).
  Chosen point = best 21 Nov net among points keeping at least 50% of the
  baseline's 21 Nov fills. Without that floor the best point is "do not
  trade" (0 fills, $0). The rule was fixed before 28 Nov was run.
  28 Nov was evaluated once.
- Two envelopes. **Live** = the 7 Dec probe envelope (2 contracts per order,
  $6 per market, unpaired cost ≤ $1.00). **Research** = the earlier harness
  sizes (5/15 contracts, $12). Tuning used the live envelope only.
- Rewards: $0 credited on these markets. Modelled share is never money.
- Each market is simulated on its own. A live campaign runs one market at a
  time, so the totals are slate sums, not a campaign P&L.

Chosen on 21 Nov:

| # | Correction | Chosen values |
|---|---|---|
| 1 | Opening selection | opener price ≤ consensus fair (edge 0 ticks, fair ≤ 30 s old); no depth or spread filter |
| 2 | Inventory skew | 1 tick per clip (surplus back, deficit up), completion pair cap 0.99, no withdrawal |
| 3 | Execution | improve one tick when the spread allows, else join; no requote dwell |
| 4 | Taker completion | allowed when the floor rises ≥ $0.01 net of fee and the floor after is ≥ −$1.00 |
| 5 | Reward selection | fixed a priori, not tuned: live programme present and target size ≤ 10,000 |

## 2. Results, live envelope (2 contracts, $6, unpaired ≤ $1)

Columns: orders / fills (taker), average pair cost, matched $, residual $,
fees $, net $ [90% bootstrap over markets].

| Arm | 21 Nov (tuned) | 28 Nov (held out) |
|---|---|---|
| BASE | 2614 / 157, 0.974, +2.78, −9.59, 0, **−6.80** [−14.2, +2.0] | 5983 / 443, 0.998, +0.56, −23.27, 0, **−22.71** [−35.0, −10.5] |
| 1 Opening selection | 4457 / 82, 1.031, −2.02, −4.03, 0, **−6.05** [−10.1, −1.9] | 13079 / 275, 1.023, −4.89, −8.21, 0, **−13.10** [−20.5, −5.4] |
| 2 Inventory skew | 2661 / 159, 0.957, +4.92, −7.22, 0, **−2.31** [−11.0, +7.9] | 6087 / 429, 1.008, −2.33, −22.84, 0, **−25.18** [−35.9, −13.6] |
| 3 Execution | 1651 / 226, 1.023, −3.32, −0.07, 0, **−3.38** [−13.7, +8.4] | 2148 / 535, 1.004, −1.43, −22.85, 0, **−24.28** [−36.6, −11.3] |
| 4 Taker completion | 2420 / 227 (100), 0.967, +4.96, +2.49, 1.82, **+5.63** [−3.6, +15.8] | 5157 / 602 (268), 0.990, +3.90, −16.85, 5.01, **−17.96** [−27.5, −8.3] |
| 5 Reward selection | 104 / 11, 1.044, −0.31, −1.61, 0, **−1.92** | 446 / 39, 0.991, +0.22, −3.68, 0, **−3.46** [−5.1, −1.7] |
| Combined 1–4 | 4532 / 125 (61), 0.999, +0.12, −2.51, 1.14, **−3.54** [−6.6, −0.3] | 12710 / 439 (208), 0.999, +0.35, −8.79, 3.81, **−12.25** [−18.4, −5.9] |
| Combined 1–5 | 152 / 6 (3), 1.115, −0.46, 0.00, 0.07, **−0.53** | 959 / 45 (20), 0.979, +0.56, −2.11, 0.41, **−1.97** [−3.6, −0.4] |

Net per fill on 28 Nov: BASE −5.1c, 1: −4.8c, 2: −5.9c, 3: −4.5c, 4: −3.0c,
5: −8.9c, combined 1–4: −2.8c.

## 3. Results, research envelope (5/15 contracts, $12), same chosen values

| Arm | 21 Nov net (fills) | 28 Nov: fills, pair, matched, residual, **net** |
|---|---|---|
| BASE (= published C) | +5.91 (145) | 391, 0.970, +18.35, −41.87, **−23.52** [−56.8, +11.2] |
| 1 Opening selection | −5.92 (66) | 218, 0.998, +0.66, −20.35, **−19.69** [−39.7, +1.1] |
| 2 Inventory skew | +14.51 (139) | 365, 0.974, +16.33, −44.22, **−27.89** [−60.7, +5.8] |
| 3 Execution | −6.38 (207) | 486, 0.996, +2.60, −61.79, **−59.20** [−93.8, −21.5] |
| 4 Taker completion | −0.43 (165) | 433 (168 taker), 0.970, +21.86, −49.94, **−37.74** [−67.8, −5.1] |
| 5 Reward selection | −5.36 (9) | 32, 0.955, +2.06, −4.75, **−2.69** [−10.6, +7.2] |
| Combined 1–4 | −1.17 (94) | 335, 0.989, +6.95, −35.82, **−36.85** [−51.4, −21.6] |
| Combined 1–5 | −0.91 (4) | 36, 0.941, +3.03, −9.39, **−7.12** [−9.7, −4.6] |

## 4. Reading, per correction

1. **Opening selection.** Requiring the opener to be at or below consensus
   fair cuts the 28 Nov loss from −22.71 to −13.10. It does so mainly by
   trading less (275 fills against 443): the loss per fill is unchanged
   (−4.8c against −5.1c). The earlier depth finding (books < 5,000 displayed
   −$29.7, deeper +$2.3) did **not** survive as a rule: on 21 Nov a 5,000
   depth floor scored −5.29 on 68 fills (baseline −6.80 on 157), below the
   fill floor and no better per fill, so it was not chosen. Half of the
   21 Nov tape has no sizes, so the depth filter was tuned on about 2 hours.
   Time-to-start could not be tested (in-play tapes only). Sport was not
   tuned (one day per sport mix).
2. **Inventory skew.** Better on 21 Nov (−2.31), worse on 28 Nov (−25.18).
   Not distinguishable from noise. Under the $1 unpaired cap there is at
   most one clip of imbalance, so skew has almost no room to act.
3. **Execution.** Improve/join gets 21% more fills on 28 Nov (535 against
   443) from 64% fewer orders, at the same loss per fill. More fills of an
   adversely selected quote is more loss: −24.28 live, −59.20 at research
   size. Section 5 has the fill-rate diagnosis.
4. **Taker completion.** The one arm that improves both days in the live
   envelope (28 Nov −22.71 → −17.96; residual −23.27 → −16.85 for $5.01 of
   fees). At research size it is worse (−37.74 against −23.52). The chosen
   bound (floor after ≥ −$1) admits loss-locking completions; the stricter
   lock-only bound (floor ≥ 0) was +1.24 on 21 Nov and was not run on
   28 Nov. Mixed evidence; it also needs taker authorization.
5. **Reward selection.** On 28 Nov, 40 of 84 taped markets (all CBB) have
   no programme, 39 CFB markets have targets of 86,000–103,000 contracts,
   and 5 CFB markets have a 4,500 target. At 2 contracts per order our
   share of any of these is negligible. The filter leaves 5 markets and
   39 fills, still negative per fill. 21 Nov used a sport-level proxy (no
   programme snapshot for that day), so it is not a valid tuning day.
   Credited rewards on these markets: $0. The realistic reward markets
   (single-market live table tennis / ITF, targets 4,800–7,500) are not on
   either tape.

Combined 1–4 on 28 Nov: −12.25 live (best non-reward arm), −36.85 research.

## 5. Why 58 orders got 0 fills

Yesterday's order log is not in the repository, so this is a diagnosis from
the tapes plus recorded history, not a reconstruction.

`fill_rate_diagnosis.py`: a bid rested untouched in-play, strict fill rate:

| Placement | Life 30 s | 120 s | 600 s | P(0 fills in 58) at 120 s |
|---|---|---|---|---|
| Touch, 21 Nov / 28 Nov | 5.1% / 9.9% | 13.2% / 25.4% | 28.1% / 48.5% | 0.03% / ~0 |
| 1 tick back | 3.0% / 5.8% | 9.8% / 18.5% | 24.4% / 42.0% | 0.25% / ~0 |
| 2 ticks back | 1.8% / 3.6% | 7.3% / 13.6% | 21.0% / 36.4% | 1.3% / 0.02% |

- On an in-play book, 58 orders that rest two minutes each would almost
  never all miss. Zero fills therefore points away from in-play price depth
  and toward (a) orders that lived well under 30 s (gate or requote churn:
  at 2 ticks back and 30 s, P(0 in 58) is 34% on 21 Nov), or (b) orders on
  quiet pre-match books. Recorded history supports (b): lifetime fill rate
  was 3.05 contracts/hour live against 0.255 pre-game, 12 times lower
  (`ACQUISITION_REWARD_ECONOMICS_20261130.md`).
- The fair gate also produces churn in replay: arm 1 posts 13,079 orders
  for 275 fills (2.1% per order; P(0 in 58) = 29%).
- To confirm from the log: order lifetime, phase (pre-game or live), ticks
  from touch at cancel, and cancel reason, for each of the 58.
- **Every placement that does fill is adversely selected**: settlement
  markout is negative in all 24 depth × life × day cells, −0.5c to −6.5c
  per contract (typically −3c to −5c). Raising the fill rate does not fix
  that.

## 6. Lifetime reconciliation ($7.48)

Owner figures: unpaired −66.24, completed pairs +0.67, settled −58.09.
−66.24 + 0.67 = −65.57, so the settled figure is **$7.48 better** than the
two buckets.

- **Fees do not explain it.** The $4.36 of taker fees is a cost. If the
  buckets are gross of fees the gap widens to $11.84; if net, it stays 7.48.
- **Rounding does not explain it.** Half a cent per fill over roughly 400
  fills bounds it near ±$2, expected about 0.
- **Most likely source (unverified):** inventory sold before settlement.
  The 14–15 Nov exit logic sent 181 taker orders ($105.98 notional). Their
  proceeds are realized P&L but belong to neither "held unpaired to
  settlement" nor "completed pair".
- The per-fill account ledger behind the three owner figures is not in the
  repository (the 233-fill set covers 22 Nov–2 Dec only: −21.31). The gap
  cannot be closed here. Needed: the ledger export split by buy / sell /
  settlement / fee / reward rows.

## 7. Proposed config for the next bounded Sports campaign

Code SHA: **`d20edc9ac9ad097e9daac0705663624e8b0418cb`** (this file is added by the following commit and
changes no code).

**Update, same day.** A later commit wires one correction, the
reward-eligible opening gate, into the order path behind
`SPORTS_ACC_ORDER_GATE` (default off). See
`DECOMPOSITION_AND_VALIDATION_20261208.md` and
`deploy/SPORTS_LIVE_VALIDATION_1.md`. The paragraph below describes d20edc9ac.

**Limit of this SHA.** The `SPORTS_ACC_*` flags drive the pure controller and
the log-only shadow (`SPORTS_WINWIN_SHADOW=1`). The engine's order path
(`src/pmus_sports_two_sided.py`) does not read them; a test asserts that.
So at this SHA the config below can run as a disarmed shadow only. A live
campaign needs an order-path wiring commit, a new SHA, and the owner's
approval in their own words. On this replay evidence the campaign is a
mechanism and measurement probe, not a profit claim.

Existing envelope, unchanged (7 Dec probe request): one market at a time;
maker only; 2 contracts per order; per market spend $6, unpaired $1.00;
campaign spend $15, unpaired $2, stop $3 counting resting orders; window 4 h,
completion grace 2 h, no re-arm; watchdog, reconciliation, account
reservation, exact-order cancel and preflight as they are.

| Variable | Value | Why |
|---|---|---|
| `PMUS_TWO_SIDED_SUBMISSION_LOCK` | `1` | stays locked at this SHA |
| `SPORTS_WINWIN_SHADOW` | `1` | log-only |
| `SPORTS_ACC_ENABLED` | `YES` | adds config `ACC` to the shadow log |
| `SPORTS_ACC_QTY` / `SPORTS_ACC_MAX_QTY` | `2` / `4` | envelope |
| `SPORTS_ACC_PER_MARKET_USD` | `6` | envelope |
| `SPORTS_ACC_MAX_UNPAIRED_USD` | `1` | envelope |
| `SPORTS_ACC_PAIR_CAP` | `0.96` | completion pricing only; openers are not pair-gated |
| `SPORTS_ACC_OPEN_SELECT` | `1` | the only maker correction that lost less on 28 Nov |
| `SPORTS_ACC_OPEN_MIN_EDGE_TICKS` | `0` | opener price ≤ consensus fair |
| `SPORTS_ACC_OPEN_MAX_FAIR_AGE_S` | `30` | no fresh fair → no opener |
| `SPORTS_ACC_SKEW` | `0` | not supported out of sample |
| `SPORTS_ACC_EXEC` | `0` | 2 ticks back; improve/join added loss |
| `SPORTS_ACC_TAKER` | `0` | needs separate taker authorization. Replay values if authorized: `SPORTS_ACC_TAKER_FLOOR_MIN=-1`, `SPORTS_ACC_TAKER_MIN_GAIN_USD=0.01` |
| `SPORTS_ACC_REWARD_SELECT` | `0` | no realistic programme on the taped sports; if the slate is table tennis / ITF: `1` with `SPORTS_ACC_REWARD_MAX_TARGET=10000` |

The shadow hook passes only the BBO, so with `OPEN_SELECT=1` the `ACC` line
logs `open_no_fair` until fair and depth are passed into the hook. That is
part of the wiring work.

## 8. Caveats

- Two days, 65 and 84 markets. Most bootstrap intervals include the
  baseline. One held-out day cannot rank arms that differ by a few dollars.
- Both tapes are in-play only. Pre-match behaviour is untested.
- Sports on tape: CFB, CBB, NBA, NHL. No tennis, table tennis or esports.
- Strict fills are a worst case for a maker (no queue fills) and say nothing
  about fills that would have changed later book states.
- The 50% fill floor in tuning is a judgement, fixed before the held-out run.
- Fair is the reference venue's mid; it is itself in-play and may lag.
- Reward selection could not be tuned (no 21 Nov programme snapshot).
- No accumulation rule here is established by settled evidence.
