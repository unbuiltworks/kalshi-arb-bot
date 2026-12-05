# RN1 G1: selective taker buys of favourites, tested on our sports tapes (2026-12-05)

**Verdict: FAIL** under the pre-registered rule (`reports/evidence/rn1_g1_taker_20261205/PREREGISTRATION.md`,
commit `088ffaa2b`, made before any settlement was fetched).

**Status.** Research only. No orders, no deploys, no arming. No Railway variable, config or service change; the
only Railway calls were a service listing and one 3-line read of `l5-recorder` status logs. The owner has
**not** authorized taker trading, and nothing here asks for it. Every figure below is **HYPOTHETICAL** (a replay
against recorded public quotes, settled at the venue's public `settlementPx`). None of it is realized P&L.

**Ranked line:** realistic net **−$0.39 per take** at 10 shares (−3.98c/share, 95% CI −13.5c to +4.1c).
- **Frequency:** 0.46 takes per watched market-hour.
- **Capacity:** a median of 252 shares displayed inside the rule's limit (p25: 33).
- **Capital:** $8.6 per take, held until settlement.
- **$/day:** about **−$2/day** for one market watched for 10 h, CI about −$6 to +$2. About **−$35/day** for 24 markets watched for 8 h, CI about −$120 to +$37.
- **Rank:** not deployable. Below every maker and reward line already measured, because it is negative.

## 1. Answer

1. **Our selection does not reproduce RN1's edge at settlement.**
   - The rule: our pre-trade intl fair gates a taker buy of a PMUS favourite (ask ≥ 0.80). The fair must exceed the walked-depth price + the actual fee + 0.5c by at least 2c.
   - Result: **−3.98c/share** [−13.46, +4.12] over 183 takes in 81 markets (1,814 shares, $1,572 notional).
   - RN1's taker buys ≥ 0.80 earned **+5.5c**.
2. **The fair is informative, but only at short horizons.** The same takes show markouts of **+4.3c at 30 s,
   +4.0c at 60 s and +3.7c at 300 s**, gross of fee.
   - This is the cross-venue lead that `EDGE_TAKER_20261202.md` already harvests with 30 s round trips.
   - Holding to settlement adds a great deal of variance (16% of takes lost the whole stake) and no measured value.
3. **It beats random timing but not a random fair.**
   - **C1 control:** random ≥ 0.80 asks in the same markets lost −9.9c. The rule beats every one of the 200 draws.
   - **C2 control:** the same rule with each market given another market's fair lost −4.7c on average, with a p95 of +7.9c. The rule ranks at the median (p = 0.47).
   - So the fair's value is mostly that it times entries against the lead. It does not pick winners at settlement.
4. **Favourites lost on our tapes.**
   - Every ≥ 0.80 ask, with no fair condition, settled at **−5.9c** [−11.8, −0.4] over 1,511 takes in 161 markets.
   - This is the opposite of the BTC5m favourite-longshot bias (+1.65c).
   - It comes from a few upsets in clustered weekend college slates (CFB rivalry week, CBB). The sample has 198 markets on 4 days.

## 2. Pass rule, check by check (primary k = 0.02, Q = 10, Θ = 0.0695)

| Check | Result | Pass |
|---|---|---|
| Sample ≥ 30 takes, ≥ 10 markets | 183 takes, 81 markets | yes |
| 95% CI excludes 0 (positive) | [−13.46, +4.12] | **no** |
| Sign > 0 in both halves | H1 −0.47, H2 −7.39 | **no** |
| Sign > 0 in each tape / family cell with ≥ 20 takes and ≥ 5 markets | nov21 +1.74; nov28 −3.17; cbb −4.44; cfb −1.07 | **no** |
| Beats C1 (> p95 of 200 random-ask draws, same markets) | −3.98 vs p95 −7.73 | yes |
| Beats C2 (> p95 of 200 cross-market fair shuffles) | −3.98 vs p95 +7.86 | **no** |

Secondary k and fee sensitivity. Under the pre-registration these can only weaken the verdict, never rescue it.

| Variant | Takes / markets | c/share [95% CI] | 30 s markout |
|---|---|---|---|
| k = 0.01 | 338 / 99 | −4.20 [−12.52, +3.50] | +3.2 |
| **k = 0.02 (primary)** | 183 / 81 | **−3.98 [−13.46, +4.12]** | +4.3 |
| k = 0.04 | 65 / 46 | −0.60 [−11.72, +8.48] | +6.2 |
| Θ = 0.095 (what we were charged 14–15 Nov) | 158 / 72 | −5.18 [−16.03, +4.40] | +4.6 |
| Θ = 0.11 (app Tier 1, crypto lane) | 148 / 69 | −4.45 [−15.41, +5.13] | +4.7 |

### Splits (primary)

| Cell | Takes / markets | c/share [95% CI] |
|---|---|---|
| nov21 (CFB, hockey) | 28 / 17 | +1.74 [−15.6, +13.3] |
| nov28 (CBB, CFB) | 143 / 56 | −3.17 [−13.7, +6.3] |
| nov29tn (tennis, esports) | 12 / 8 | −26.5 [−60.1, +14.5] |
| nov29us, dec02 | 0 | no qualifying take |
| price 0.80–0.85 | 74 / 47 | −10.6 [−25.3, +4.2] |
| price 0.85–0.90 | 61 / 44 | +0.46 [−11.2, +10.1] |
| price 0.90–0.95 | 40 / 31 | −0.13 [−12.2, +7.6] |
| price 0.95–0.98 | 8 / 7 | +4.09 [+3.8, +4.4] |
| edge at decision 4–8c | 30 / 25 | +3.98 [−7.8, +13.8] |
| edge < 4c | 148 / 70 | −5.56 [−15.5, +3.7] |

**Power.**
- The CI half-width is about 9c on 81 markets.
- Detecting RN1's +5.5c at this variance needs about 2.5× as many markets with takes, which is roughly 500 tape markets.
- So the test cannot *exclude* a small positive edge. What it does show:
  - the point estimate is negative;
  - the pre-registered stability and C2 conditions fail;
  - no cell is positive in both halves.

## 3. Was the fair genuinely pre-trade?

**Yes**, by construction.
- **Fair** = the Polymarket intl CLOB mid, the same source the engine's `intl_fair` / `PMUS_EDGE_TAKER` uses.
- A reading was used only if its **receive** time was ≤ the PMUS decision sample, and at most **10 s** old (the median age was 0.34 s). The intl spread had to be ≤ 5c.
- Execution was at the **next** PMUS sample, at least 1 s later and at most 15 s. The median cadence was 3 s, so this is about one book update.

**Tapes used** (all committed; none is the 5 Dec tape). In total: 198 markets, 395 market-hours, 16 tape-hours on 21 Nov, 28 Nov, 29 Nov and 2 Dec.

| Tag | Source | Markets used |
|---|---|---|
| nov21 | `analysis/l5/sports_wallets/cross_venue_20261121_2218_0015_sizes` | 52 |
| nov28 | `…_20261128_1328_2255_depth` | 85 |
| nov29us | branch `data/l5-sports-evidence` | 27 |
| nov29tn | branch `dev/l5-rc1`, tennis frames | 28 |
| dec02 | branch `dev/l5-rc1`, ee capture | 6 |

Thirteen markets were dropped for fewer than 5 fair-usable samples. None failed the token-mapping guard.

**5 Dec / Railway.**
- **The 5 Dec recorder tape is BLOCKED for this test.** `pmus-ws-evidence-recorder` records PMUS only. Its source has no intl or other fair, and its logs cannot supply one, so its logs were not pulled.
- **A fair series for 29 Nov–5 Dec does exist.** The deployed keyless `l5-recorder` service has been up about 6.2 days. Its `sports`, `soccer` and `mkts` recorders write paired intl + PMUS samples to its `/data` volume: 95 + 78 + 70 hourly files at 20:51Z.
- **It cannot be retrieved read-only from here.** Retrieval needs either:
  - `L5_REC_TOKEN` plus a public domain (a service config change, which is the owner's decision); or
  - `railway ssh`, which is not used here.
- **Its cadence is coarse.** At the default 3 req/s it samples each instrument about every 45 s. A re-test on it would need a latency rule that is coarser than one sample.
- **This is the missing read-only step.** Pulling those files (`deploy/l5_recorder/rec_fetch.py`) would give roughly 5–10× the markets. That is enough power to settle G1 either way.

## 4. Execution realism

- **Fee.**
  - Formula: `0.0695 × C × p × (1−p)`, banker's-rounded per fill (`src/pmus_fees.taker_fee_order`). This is the docs' API flat rate from 2026-11-21, and it is not the crypto lane's 0.11.
  - At 10 shares and a mean price of 0.867 it cost **0.79c/share**. Sensitivities at 0.095 and 0.11 are shown above.
  - **No rebate is counted.**
    - Taker rebate: our tier is Tier 1 (< $250k), so 0%.
    - Maker rebate: Tier 1 (< $10M), so none.
    - The promotional 70% API taker rebate is never netted.
  - Venue-charged fees on our account have never been confirmed at 0.0695: the 14–15 Nov charges fit 0.085–0.095.
- **Slippage.** The order is IOC at the worst level the decision needed, walked through the 3–5 displayed levels at the execution sample.
  - Mean realized slip versus the decision best ask: +0.10c.
  - 14 misses, where the book moved away, were excluded as no-fills.
  - The value per share worsens with size: −3.2c at 1 share, −4.0c at 10, −4.9c at 50, −5.7c at 100, −7.2c at 250 (mean fill 224 of 250).
- **Settlement.** Public `settlementPx` from the keyless `/bbo` endpoint covers all 211 tape markets (`settlements.json`). The orientation check agrees for 122 of 123 markets that resolved in-tape; the exception is a late upset.

## 5. Frequency, capacity, capital

| Family | Takes | Market-hours | Takes per market-hour |
|---|---|---|---|
| cfb | 105 | 228 | 0.46 |
| cbb | 66 | 119 | 0.56 |
| tennis | 11 | 17 | 0.66 |
| esports | 1 | 6 | 0.17 |
| nfl / hockey | 0 | 24 | 0 |

- **Capacity.** At the execution sample, the displayed shares inside the rule's price bound had a median of 252 (p25 33, p75 3,290). Size beyond the displayed depth is never assumed.
- **Capital.** $8.6 per take at Q = 10. At the 24-market × 8 h assumption that is about $770/day, locked until settlement (same day for these games; the median time to the end of the tape was 0.35 h, which is a lower bound).
- **$/day at realistic size:** negative, as given in the ranked line. Larger size makes the value per share worse, not better.

## 6. Infrastructure fit (not implemented, because the test failed)

`PMUS_EDGE_TAKER` in `src/pmus_sports_two_sided.py` (`_et_pass`, `EDGE_TAKER_CFG`, about lines 2362–2430 and 14573+) already has the core:
- the intl fair band with age and spread gates;
- the fee per contract from `pmus_fees`;
- the class threshold;
- the displayed-depth size;
- IOC emulation;
- loss latches;
- the final-gate taker authorization.

**What configuration alone cannot express:**
- **No price floor.** It needs a new default-off flag, e.g. `PMUS_EDGE_TAKER_MIN_PX=0.80`.
- **Hold to settlement.** The path always SELLs within 30 s to 5 min (`exit_s`, `max_hold_s`, `hold_edge`), and the entry requires the expected round trip `min_rt`. It needs a new default-off flag, e.g. `PMUS_EDGE_TAKER_HOLD_TO_SETTLE=1`, that skips both.
- **Size.** `PMUS_EDGE_TAKER_MAX_QTY` (2) and `PMUS_EDGE_TAKER_MAX_USD` ($1) would have to rise to about 10 shares / $10.
- **Thresholds.** `PMUS_EDGE_TAKER_THR_US` / `PMUS_EDGE_TAKER_THR_TENNIS` would go to 0.02. Note the threshold is gross of slip, whereas G1 subtracts 0.5c.

**Also touched:**
- `PMUS_EDGE_TAKER=1`;
- `PMUS_TWO_SIDED_ALLOW_TAKER=1`;
- `PMUS_EDGE_TAKER_MAX_TRADES`;
- `PMUS_EDGE_TAKER_RT_LOSS_STOP` / `PMUS_EDGE_TAKER_CUM_LOSS_STOP`, which would become per-settlement losses;
- the residual and per-market caps ($1 residual, $12 per market), because a 10-share favourite held to settlement is a $8–10 one-sided residual.

**Owner authorizations it would need:**
1. a taker exception to maker-first;
2. a one-sided residual-cap exception, which conflicts with "no new first leg while unrelated residual exists";
3. capital of about $10 per position.

**No branch was created.** The pre-registration said to implement only on a PASS.

## 7. Files

- **Pre-registration:** `reports/evidence/rn1_g1_taker_20261205/PREREGISTRATION.md`.
- **Results and settlements:** `result.json` (every table plus per-take detail) and `settlements.json`, in the same directory.
- **README:** the same directory; it gives inputs and the re-run command.
- **Scripts:** `scripts/rn1_g1/g1_data.py` (loaders), `g1_settle_fetch.py` (keyless settlement fetch) and `g1_eval.py` (rule, controls, splits, capacity).

**Deviation from the pre-registration:**
- `norm_slug` wrongly prefixed soccer (`atc-`) slugs with `aec-`, so their settlement lookup returned 404.
- It was fixed after the pre-registration commit and before the evaluator ran.
- It only restored 6 markets' settlements. No outcome had been seen.
