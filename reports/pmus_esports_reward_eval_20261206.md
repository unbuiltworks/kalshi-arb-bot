# Esports on PMUS: reward-aware tape evaluation and a single-slot allocator (6 Dec 2026)

**Status, in the order the operating model requires:**
- **L5 fidelity:** not applicable. This is the reward-economics component around the sports transfer, not the L5 behavioural policy.
- **Execution:** none. No orders, deploys, restarts or Railway variable changes. Railway was read with `get-logs` only. Public data came from keyless GETs.
- **Accounting:** every figure is **MODELLED** (expected reward) or **PAPER** (simulated 1-share maker fills on the public tape).
  - Expected reward is not credited reward. No liquidity reward has been credited since 26 Nov.
  - Markouts are not P&L. "Settled" applies the public settlement price to simulated fills.
  - Nothing here is realized.

## Verdict

1. **Esports FAILS the pre-registered rule.** The rule (`reports/pmus_reward_allocation_model_20261205.md`, unchanged) needs three things:
   - conservative net > 0, using reward × 0.28 and the adverse-selection 90% upper bound;
   - at least 8 markets;
   - both halves positive.

   On 8 live esports moneylines (6.35 market-hours), q = 1, BACK of queue:
   - conservative net is **−$0.245/h**;
   - the halves are −0.274 and −0.061 $/h.

   Only the market-count condition holds.
2. **Net $ per capital-hour, q = 1, BACK of queue (PAPER, 90% CI by market bootstrap):**

   | Family | Markets | Market-h | Net $/h, central [90% CI] | **Net $ per capital-hour** [90% CI] | Conservative $/h | Pass |
   |---|---|---|---|---|---|---|
   | esports (reward × 0.28) | 8 | 6.35 | −0.164 [−0.368, +0.059] | **−0.016 [−0.036, +0.006]** | −0.245 | **FAIL** |
   | tennis | 7 | 4.01 | −0.432 [−0.956, −0.156] | **−0.069 [−0.251, −0.025]** | −0.865 | FAIL (also < 8 markets) |
   | table tennis | 11 | 3.94 | −0.933 [−1.568, −0.423] | **−0.113 [−0.182, −0.054]** | −1.280 | FAIL |

   Esports is the least negative family per capital-hour. It is the only one whose CI reaches zero.
3. **Why esports fails.**
   - Break-even adverse selection at reward × 0.28 is **0.90 c/share**. This matches the coverage report's 0.27–0.93 c/share.
   - Measured adverse selection at +60 s is **1.87 c/share [1.40, 2.36]**. Its whole CI lies above break-even.
   - At +300 s it is 3.20 c/share. Settled value is −2.68 c/share (25 settled shares).
   - Only 2 of the 8 markets clear the $1 floor at × 0.28.
   - Adding more tape cannot pass the rule at × 0.28 unless adverse selection roughly halves.
4. **The verdict depends on the reward factor.**
   - At the general lower bound (× 0.56) esports would pass the rule's form: conservative +$0.169/h, halves +0.38 and +0.42.
   - At × 0.56 the break-even AS is 3.36 c/share, above the measured upper bound of 2.36.
   - The pre-registered factor for esports is 0.28, so the result is FAIL. Esports' own November venue ÷ forecast was 0.61 [0.28, 2.24], and no reward has been credited since 26 Nov to refit it.
   - **The open question is therefore reward calibration, not tape.** It needs credited esports rewards, which by definition requires a live maker presence.
5. **Tennis and table tennis.** Most of their sampled markets earn no reward at q = 1, and none clears the $1 floor.
   - Table tennis: our q = 1 share is about 0, against 2,000–8,000 score units of competition per side.
   - On the same harness, tennis AS at +60 s is 3.76 c/share and table tennis 2.61 c/share. Both are higher than esports.
6. **Allocation recommendation (default off): hold the slot empty.** The new `allocate_single_slot` / `slot_recommendation` was run in-sample with:
   - N = $25 capital;
   - a per-market cap of $12 (the lane's $10 fill-cost cap plus resting collateral);
   - one market at a time.

   The 01:00Z hour returns **NO_SLOT**. 18 candidates were considered, and all were blocked because their family has not passed.
   - The counterfactual with every family passing would take `aec-valorant-ele-maf-2026-12-05`: +$0.31/h, +0.028 per capital-hour.
   - That is selection on an in-sample winner. The family gate exists to stop exactly that.

### Sample: esports tape volume and sufficiency

**Esports tape evaluated**
- Trade tape: 00:04–01:31Z.
- Depth books: 00:14–01:31Z.
- 8 reward-eligible live moneylines (3 COD, 2 CS2, 3 Valorant), **6.35 market-hours**. Dota 2 had none live.
- 107 simulated filled shares at q = 1 BACK (tennis 46, table tennis 141).

**Not in the evaluated sample**
- 5 pre-match CS2 markets (day_of programme): the recorder printed no trade for them, so they are excluded.
- No esports market started during the window. The sample is one North-American evening slate.

**Is the sample sufficient?**
- The rule's mechanical conditions are met: 8 markets, both halves populated.
- The FAIL is robust within this regime: the AS CI excludes break-even by 0.5 c/share.
- It is **not** a full slate day. The plan in the recorder report called for about one slate day, including the EU/Asia CS2 and Dota 2 sessions.
- **One full slate day ends at 2026-12-07 00:05Z** (recorder esports add-on since 00:04Z on 6 Dec).
  - Only if the keyless depth sampler runs alongside from about 09:00Z on 6 Dec. The sampler in this session stops when the session ends.
  - The recorder's Railway log tape (`PMUS_TRADE_ROWS`) carries prints, not the depth walk the reward needs.
- At × 0.28 the re-run can only change the verdict if esports adverse selection at +60 s falls below about 0.9 c/share.

## Method

**Harness:** `scripts/l5_sports_eval/esports_reward_eval.py`. Every family runs on the same harness, the same window and the same lane.

### Data

| Input | Source | Coverage |
|---|---|---|
| Depth | `scripts/l5_sports_eval/esports_reward_sampler.py`: keyless `/book` every ~70 s for every market with a liquidity period paying now. Esports first, then table tennis and tennis alternating; at most 46 markets per round. Also slate and `/v1/incentives` terms every 10 min. | 81 markets, 00:14–01:31Z |
| Prints | Railway `get-logs` (read-only) of `pmus-ws-evidence-recorder`, filter `PMUS_TRADE_ROWS`, 10-minute chunks. Fields: px, qty, taker dir, authenticated bid/ask at trade. Deduplicated. | 59,899 prints in 97 markets, 00:04–01:31Z. 1 of 974 log lines was truncated at 81,920 characters (00:05:48Z). |
| Settlements | Keyless `/bbo` at 01:31Z | 14 of 81 markets settled |

**Inclusion:** a market needs at least one print in the trade tape over its sampled span. Otherwise the recorder did not subscribe it, and zero fills would read as zero adverse selection.

### Lane (PAPER)

**Quoting**
- One two-sided maker lane per market, one order per side.
- At each depth snapshot, a missing or off-touch order is (re)placed at the touch:
  - YES bid at the best bid;
  - NO bid = YES offer at the best ask.

**Queue**
- **BACK** joins behind the displayed size. This is the primary case and is pessimistic.
- **FRONT** assumes queue ahead = 0, an upper bound.
- A later snapshot caps the queue ahead at the level's displayed size.

**Fills**
- Taker volume at our price beyond the queue ahead, with partials allowed.
- Any print through our price fills the order in full.

**Caps**
- A side is not quoted while its inventory exceeds the other side's by 5q shares.
- Nothing is quoted once the market's total fill cost reaches $10.

### Reward (MODELLED)

`src/pmus_reward_allocation.snapshot_allocation` is applied to each snapshot with our resting orders added (hypothetical, so `own_in_public=False`). It covers:
- the walk to Target Size;
- DF^ticks;
- per-side normalisation;
- the Max Spread forfeit.

**Budget**
- Pool ÷ actual period seconds ÷ the event's markets in the programme.
- Live period length: event start → first non-OPEN snapshot where observed; otherwise the family median from our own venue rows (`rows_116`): CS2 145, Valorant 158, COD 145 (CS2 used), Dota 2 126 minutes.
- Each snapshot holds at most 120 s. Only measured seconds count; this is the lower variant.

**Floor**
- Reward counts only if the market's whole period at the factor clears $1 on its own (one market at a time).

### Adverse selection, inventory, exits, capital

**Adverse selection**
- AS = −(mid at t + h − our price), per filled share.
- h = 30, 60 or 300 s. The mid path comes from the snapshots plus bid/ask at each print, and is censored past the end of the tape.
- Settled value uses `/bbo` settlementPx.

**Net and CIs**
- Net $/h = (floor-gated reward × factor + markout-60 $) ÷ market-hours.
- The conservative bound replaces the markout with filled shares × the AS 90% upper bound.
- CIs are a 2,000-draw market bootstrap.
- Halves: the lane is re-simulated on the snapshots before and after the median snapshot time, 00:52:18Z.

**Capital** = mean resting collateral, q × (bid + 1 − ask), plus the lane's cumulative fill cost. The cost is held to settlement, because pairs lock $1 until settlement.

## Results

### Per family, q = 1 (PAPER)

| Family / queue | Markets | Market-h | Fill sh/h | EXPECTED reward $/h (two-sided q = 1) | Floor-gated reward × f, $/h | AS c/share +30 / **+60** [90% CI] / +300 | Settled c/share (n sh) | Break-even AS c/share | Capital $ | Net $/h [90% CI] | Net $/cap-h [90% CI] | Halves $/h |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| esports, BACK, f 0.28 | 8 | 6.35 | 16.9 | 1.176 | 0.152 | 1.44 / **1.87 [1.40, 2.36]** / 3.20 | −2.68 (25) | **0.90** | 10.55 | −0.164 [−0.368, +0.059] | −0.016 [−0.036, +0.006] | −0.274 / −0.061 |
| esports, FRONT, f 0.28 | 8 | 6.35 | 17.2 | 0.933 | 0.133 | **1.72 [1.31, 2.11]** at +60 | — | 0.78 | 10.44 | −0.161 [−0.297, +0.014] | −0.015 [−0.029, +0.001] | −0.281 / −0.075 |
| esports, BACK, f 0.56 (sensitivity) | 8 | 6.35 | 16.9 | 1.176 | 0.567 | as above | — | 3.36 | 10.55 | +0.251 [−0.149, +0.651] | +0.024 [−0.014, +0.064] | +0.376 / +0.415 |
| tennis, BACK | 7 | 4.01 | 11.5 | 0.267 | 0 | 3.25 / **3.76 [1.47, 7.54]** / 5.76 | none settled | 0 | 6.29 | −0.432 [−0.956, −0.156] | −0.069 [−0.251, −0.025] | −0.027 / −0.621 |
| table tennis, BACK | 11 | 3.94 | 35.8 | 0.069 | 0 | 2.75 / **2.61 [1.42, 3.58]** / 3.60 | −2.67 (124) | 0 | 8.26 | −0.933 [−1.568, −0.423] | −0.113 [−0.182, −0.054] | −0.449 / −1.639 |

**Larger size (q = 5, BACK) is worse everywhere** (net $/h):

| Family | Net $/h [90% CI] | AS at +60 s |
|---|---|---|
| esports | −0.692 [−1.034, −0.482] | 3.23 c |
| tennis | −1.431 | |
| table tennis | −1.910 | |

At q = 5, the $10 cost cap binds within the hour and cuts resting time, and with it the reward. The full grid (q ∈ {1, 5} × BACK/FRONT × f ∈ {0.28, 0.56}) is in `run_0131Z/esports_reward_eval.json`.

### Esports per market (q = 1, BACK; PAPER / MODELLED)

How to read the columns:
- **Share** = our median share of the side's qualified score (bid / ask).
- **Others** = the competing qualified score, in DF-weighted shares.
- **Walk** = the qualifying liquidity inside the Target Size walk, in shares.
- **Exit depth ×** = the median of (displayed depth within 1 tick of the exit touch) ÷ our residual.

| Market | Market-h | Period min (basis) | EXPECTED reward $/h | Share b / a | Others b / a | Walk b / a (sh) | Both sides qualify | Fills YES / NO | AS +60 c/sh | Settled c/sh | Pair cost | Residual sh | Exit depth × | Floor at 0.28 | Net $/h at 0.28 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `aec-cod-fazev-lat-2026-12-05` | 0.82 | 98 (actual) | 1.621 | 0.0 / 0.0 | 47 / 47 | 30649 / 29694 | 1.0 | 10 / 10 | 2.08 | −0.4 | 1.008 | 0 | 117.1 | no | −0.505 |
| `aec-cod-gmg-crr-2026-12-05` | 1.32 | 145 (median) | 0.637 | 0.038 / 0.012 | 16 / 46 | 30217 / 28644 | 1.0 | 10 / 10 | 2.73 | – | 1.023 | 0 | 9.5 | no | −0.414 |
| `aec-cod-obm-van-2026-12-05` | 0.05 | 107 (actual) | 5.835 | 0.283 / 0.033 | 3 / 30 | 25518 / 8294 | 1.0 | 1 / 0 | 2.0 | −25.0 | – | 1 | 4.1 | yes | +1.235 |
| `aec-cs2-bar-isg-2026-12-05` | 0.12 | 145 (median) | 0.033 | 0.003 / 0.0 | 453 / 75 | 7936 / 638 | 0.0 | 0 / 2 | 1.5 | −5.0 | – | −2 | 22.9 | no | −0.241 |
| `aec-cs2-bst-agx-2026-12-05` | 0.07 | 141 (actual) | 1.344 | 0.0 / 0.028 | 5 / 34 | 1459 / 43487 | 0.34 | 2 / 0 | 3.5 | −12.0 | – | 2 | 14.5 | no | −0.935 |
| `aec-valorant-ele-maf-2026-12-05` | 1.31 | 158 (median) | 2.405 | 0.07 / 0.011 | 8 / 7 | 26245 / 25709 | 0.54 | 10.1 / 10 | 2.26 | – | 1.042 | 0.1 | 9.2 | yes | +0.327 |
| `aec-valorant-feo-bbb-2026-12-05` | 1.32 | 158 (median) | 1.168 | 0.015 / 0.026 | 20 / 19 | 26555 / 25890 | 0.84 | 11 / 9 | 0.92 | – | 1.005 | 2 | 4.6 | no | −0.139 |
| `aec-valorant-nv-srb-2026-12-05` | 1.32 | 158 (median) | 0.148 | 0.002 / 0.001 | 330 / 203 | 29066 / 28295 | 0.93 | 9 / 13 | 1.39 | – | 1.027 | −4 | 56.9 | no | −0.231 |

**What the per-market rows show**

- **Competition is thin at the touch, but the qualifying walk is deep.**
  - Esports sides walk 25,000–30,000 shares to reach the 7,500 target, because whole levels are counted.
  - Most qualified score sits at the touch: others' score is 3–47 on most markets.
  - So a 1-share touch quote takes a 1–28% share when it is at the touch. This is why esports' EXPECTED reward ($1.18/h) is 4–17× tennis and table tennis on the same harness.
  - In table tennis, others' score is 2,000–8,000 per side and our share is about 0.
- **Inventory accumulates as pairs bought above $1.**
  - Matched pairs cost 1.005–1.042 in every esports market with both sides filled: the touch drifts between the two fills.
  - Matched-pair economics are −$1.01 in total.
  - Residuals stay small, 0–4 shares under the 5q imbalance cap.
  - Four of the eight lanes hit the $10 cost cap.
- **Exits are executable at q = 1.** The displayed depth within 1 tick of the exit touch is 4–117× our residual. The taker-walk exit cost of the final residuals is ≤ $1.84 per market.
- **Reward concentrates in a few markets.** Only `obm-van` (0.05 h before it went to settlement) and `ele-maf` clear the floor at × 0.28. Both are positive in-sample; the other six are negative. Choosing them requires knowing their reward rate, which is observable ex ante from the book. But the subset was not pre-registered and is two markets.

## Reward-aware allocation (implemented, default off)

### `src/pmus_sports_opportunity_rank.py` additions

**`allocate_single_slot(candidates, capital_usd, per_market_cap_usd, incumbent=None, min_net_usd_h=0, switch_margin_usd_h=0)`** picks at most one (market, q) candidate for the live slot. Its rules, in order:
1. **An open residual keeps the slot** (`KEEP_RESIDUAL`). No new first leg elsewhere while residual exists (CLAUDE.md).
2. **Admissible** means all of:
   - `family_pass`, the pre-registered family verdict;
   - capital ≤ min(N, per-market cap);
   - conservative net $/h known and > `min_net_usd_h`.

   The conservative net is EXPECTED reward × the row's `reward_lower_factor` (default 0.56), counted only when `reward_floor_cleared`, plus matched-pair, minus adverse selection, minus fees.
3. **The best** is the highest conservative net $/h. Ties go to net per capital-hour, then slug. With one slot, idle capital earns nothing, so absolute $/h is the objective once capital fits. The incumbent stays unless beaten by more than `switch_margin_usd_h`.
4. **Nothing admissible** returns `NO_SLOT`, with the best blocked candidate and the gate that blocked it.

**`slot_recommendation(rows, capital_usd, per_market_cap_usd, incumbent=None)`** is the selector-path hook.
- It returns None unless `PMUS_REWARD_SLOT_ALLOCATOR=1`. **The default is off.**
- It applies the same eligibility gates as `rank()`, then the allocator. A market holding residual is kept whatever its eligibility.
- `rank()`, the flow order and `PMUS_RANK_NET_PER_CAPITAL_HOUR` are unchanged.
- Nothing here sizes beyond the candidate's own q, arms or submits.

### Recommendation

**Which market holds the single slot each hour: none, on current evidence.** Each hour the hook would return `NO_SLOT`, and the slot stays in cash, because no family has passed:
- esports fails at × 0.28;
- tennis and table tennis fail at any factor.

If esports passes a full-slate-day re-run, or credited esports rewards raise its factor:
- The slot each hour goes to the live esports moneyline with the highest conservative net $/h.
- That figure is computed from the current book's EXPECTED reward (two-sided q = 1 at the touch), counted only when that market's period clears $1 at the factor, minus filled-share rate × the family AS upper bound.
- Constraints: capital ≤ min(N, $12) and q = 1.
- The slot is kept until the residual is flat or settled.

In this sample that would have been `aec-valorant-ele-maf-2026-12-05`, at about +$0.31/h and $11.2 capital. This is in-sample and not authorised.

Any live step remains a separate owner approval, one market at a time, with no automatic rearm. Rewards stay out of every trading gate, EV and size.

### Tests

| File | New tests |
|---|---|
| `tests/test_sports_opportunity_rank.py` | **+7** |

The new tests cover:
- the highest conservative net $/h wins;
- the capital and per-market cap;
- the family-pass and positive-net gates;
- the $1-floor gating of reward;
- an open residual keeps the slot;
- incumbent hysteresis;
- the hook is off by default and keeps the eligibility gates.

| Test run | Result |
|---|---|
| `test_sports_opportunity_rank.py` | 41 passed |
| The 31 test files that import the touched or adjacent modules (rank, reward allocation, rewards, shadow breadth, execution shadow, boundary preflight, the RN1 reward family) | **1,086 passed** |
| Same files without the new tests | 1,079 passed |

The difference between the last two rows is the 7 new tests. Nothing regressed.

## Limitations

- **A single NA-evening window.** 8 esports markets, all live at the start of sampling. No esports market started inside the window. No Dota 2.
- **Depth is read about every 70 s, not every second.**
  - The reward lower variant counts at most 120 s per read.
  - The November backtest showed that sparse reads are the main per-market error (about 3×).
- **Live period lengths.** Five of the eight live periods use the family median, because the markets had not settled at 01:31Z.
- **Queue.** BACK is pessimistic and FRONT optimistic. Cancels ahead are credited only when a snapshot shows the level shrinking.
- **Recorder coverage.** Markets the recorder did not print are excluded. One trade line, 0.1% of lines, was truncated.
- **Settlement.** Settled values cover only 25 esports shares. Markouts are the primary AS measure, as pre-registered.
- **Reward factor.** 0.28 (esports' own lower bound) is the binding assumption. No reward has been credited since 26 Nov, so it cannot be refitted.

## Reproduce

```
E=reports/evidence/pmus_esports_reward_20261206
python3 -I scripts/l5_sports_eval/esports_reward_eval.py eval OUT \
  $E/books_0014_0131Z.jsonl.gz $E/settle_0131Z.json $E/trades/tape_trade_rows_0004_0131Z.json.gz
python3 -m pytest -q tests/test_sports_opportunity_rank.py
```

Re-running as more tape accrues:
1. `python3 -I scripts/l5_sports_eval/esports_reward_sampler.py BOOKS.jsonl HOURS 46 60` (keyless, read-only) over the window.
2. Railway `get-logs` of `pmus-ws-evidence-recorder` with filter `PMUS_TRADE_ROWS`, in 10-minute chunks (limit 500) over the same window.
3. `esports_reward_eval.py settle BOOKS.jsonl SETTLE.json` after the markets settle.
4. `esports_reward_eval.py eval OUT BOOKS SETTLE DUMPS...`. The pass rule, factors and caps are constants in the script header.
