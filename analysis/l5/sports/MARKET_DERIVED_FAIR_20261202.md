# Market-derived fair and external/market hybrid (2 Dec 2026, development only)

Branch `dev/l5-market-fair`, from `dev/l5-hybrid-integ` @ `a6d6875d5`.

* Nothing was deployed or ordered, and no Railway service or setting was touched (no Railway call at all).
* Every new flag is default OFF.

Labels:

| Label | Meaning |
|---|---|
| **SETTLED** | Payout − px per contract. For the real fills and `rec_mkts` the payout comes from the venue/meta outcome. For the tennis tapes it is **RESOLVED-IN-TAPE** (last mid ≥ 0.97 or ≤ 0.03) |
| **Markout** | The side mid h seconds after the fill, minus px. Not realized |
| **SIMULATED (no invention)** | The real fills, with rejected fills removed. Nothing is added |
| **MODELED** | Tape candidates assumed filled when the opposite touch later reaches the bid (queue ignored). This is an upper bound on fills, not evidence of fills |

Code: `src/pmus_market_fair.py` and `tests/test_pmus_market_fair.py` (24 tests).
Scripts and outputs: `analysis/l5/sports/market_fair_20261202/`
- `mf_data.py`: loaders;
- `fit.py` with `fit_output.txt`: train only;
- `evaluate.py` with `output.md` and `result.json`: test only.

Reproduce with `MF_S=<scratch root> python3 evaluate.py`.

---

## 0. Answer

1. **Calibration: the market fair adds nothing over the plain mid.**
   On matched samples, Δ Brier vs mid is:
   * +0.00001 [−0.00011, +0.00013] on 134 settled spreads/totals/props;
   * +0.00006 [−0.00002, +0.00022] on tennis.

   The intl mid and the hybrid are also indistinguishable from the US mid on the same samples. At settlement, every source here is the price.
2. **Short-horizon information: it does not replicate out of sample.**
   * On train (28 Nov), depth imbalance predicted the 30 s mid move: slope 0.49 × half-spread, so the module uses B_ID = 0.5.
   * On test, the realized fraction of that shift is +0.04 [−0.75, +0.91] on `rec_mkts` and +0.55 [−0.89, +2.26] on tennis. The sign hit rate is 0.53–0.57.
   * Signed flow and 60 s momentum carried nothing on train (slopes −0.02 and −0.01) and are weighted 0.
3. **The edge at the fill predicts nothing for the market fair; it does for the external fair.**
   On the real fills:

   | Edge source | Outcome | Slope | 90% CI | corr |
   |---|---|---|---|---|
   | Market (= entry vs mid) | mk30 | +0.06 | [−0.66, +0.57] | +0.02 |
   | Market | mk300 | −0.40 | | −0.07 |
   | Market | settled | −3.5 | | −0.11 |
   | External | mk30 | +1.09 | [+0.23, +1.40] | +0.70 |

   The external edge's prediction weakens by 300 s and is noise at settlement.
4. **Inventory selection: the market fair does not select better inventory. It mostly adds or removes fills.**
   * **Market-only as sole fair (real fills):**
     * Production admission: kept 4 fills, −0.41 per contract.
     * Point admission: kept 55, of which 42 are **added** (13 good); the added fills settled **−4.92**.
     * On the common subset its kept fills are worse on 30 s markout: Δ −0.009 [−0.021, −0.001].
   * **Fallback (external if present, else market), point rule:** adds 16 fills (7 good, **+0.44** settled), and fills per active hour go 0.24 → 0.37. The kept-vs-rejected Δ settled is −0.06 [−0.21, +0.12], so this is more trading, not better selection. Under the production rule it adds 2 fills (−0.06).
   * **Hybrid vs external-only (common subset of 43 fills / 18 markets):**
     * The hybrid keeps fewer fills (11 vs 15) with better 300 s markouts: Δ +0.054 [+0.009, +0.091] vs +0.045 [+0.011, +0.084].
     * Its Δ settled is +0.12 [−0.14, +0.35], against external's −0.03.
     * This is the only consistently non-negative result. It is small (n = 11) and settled CIs straddle 0.
   * **MODELED tape selection is mixed.**
     * Market point admission on `rec_mkts`: Δ settled +0.21 [+0.13, +0.30], 54 candidates in 25 markets. These are wide-spread touches (bid ≥ 1c below mid), i.e. spread capture, not fair estimation.
     * On tennis the same rule is −0.07 [−0.20, +0.07].
     * The hybrid on tennis against Kalshi is −0.16 [−0.29, −0.08] on settled under the production rule.
5. **Verdict.**
   * **There is no demonstrated selection edge from the market-derived fair.** As a stand-alone or fallback fair it raises fill count (the owner's "trade more") without better per-contract outcomes.
   * In the categories it was meant for (table tennis, UTR, esports) it would mostly **refuse**: the 2 Dec table tennis/ITF books gave 20 usable answers out of 164 samples (thin touch 96, band too wide 31).
   * c07 (all table tennis/UTR, −12.42) has no recorded book, so the target class is barely evaluable.
   * **Keep all flags OFF.** The only defensible use is the hybrid as a tightening/refusing confirmer of an existing external fair, and that needs a larger sample before any live change.

---

## 1. Estimator design (`src/pmus_market_fair.py`)

Pure, memory only. The module has no network import; a test enforces this.

`MarketFair.observe(slug, t, bids, asks, volume=None, last=None)` keeps a bounded per-market history: 600 observations, 512 markets.

`estimate()` returns `pmus_directional_alloc.probability`'s shape (`p`, `lo`, `hi` as Decimal, `source="market:book"`, `age_s` as str), plus `conf` and the `mf` diagnostics.

| Component | Definition | Weight (train-fitted) |
|---|---|---|
| mid, half spread hs | touch | base |
| depth imbalance Id | (bid − ask depth) / sum over levels ≤ 3 ticks from the touch, weights 1/(1 + ticks) | **0.5 × hs** |
| touch imbalance I1 (microprice) | (bq − aq)/(bq + aq) | 0 (no signal once Id is in) |
| signed flow F | cumulative-volume deltas signed by the tick rule vs the previous mid, 60 s | 0 |
| momentum | mid − mid 60 s ago | 0 |
| related bands | sibling/set-market bands already mapped to this YES. Combined by inverse variance when they agree; they only widen when they disagree | optional input (not wired in the engine) |

The fair p is clipped inside [bid, ask]. Uncertainty is σ² = (hs/√3)² + (120 s mid stdev)² + depth penalty² + 0.005².
- The depth penalty is 0.01·√(10/min touch qty), capped at 0.02 (0.02 when sizes are unknown).

The band is p ± max(hs, σ), and `DA.probability` then widens it by DRIFT × age and refuses it past MAX_AGE_S.

Band coverage: on train, ±1σ covers the 300 s-ahead mid 48% of the time (60% at 2σ). In-play jumps are fat-tailed.

`conf` = 1 − width / MAX_BAND.

**Refusals (fail closed):**
- `config_invalid`, `no_book`, `stale`, `crossed`;
- `wide_spread`, `px_out_of_range`;
- `depth_unknown` (with REQUIRE_DEPTH), `thin_touch`;
- `warmup`, `band_too_wide`, `low_confidence`.

**Hybrid (`combine`).**
- It needs an external band. It never creates a fair.
- An external band older than HYBRID_EXT_MAX_AGE_S is refused.
- No market band → the external band is returned unchanged.
- |Δp| > HYBRID_MAX_DISAGREE, or > K·√(σe² + σm²) → **None**.
- Otherwise p and σ are combined by inverse variance (σ = half width, floor 0.005).
- The output has source `hybrid:<ext>+market`, the external keys, and a `hybrid` diagnostic.

## 2. Flags (all default OFF / production-neutral)

| Variable | Default | Meaning |
|---|---|---|
| `PMUS_MARKET_FAIR` | 0 | Fallback: the market band **only** when the external chain returned None **and** the market has no mapped independent source. That means no intl token, no Kalshi ticker, no sportsbook shadow state, and not soccer. A refused external fair (stale, unsettled, disagreeing) is never replaced |
| `PMUS_MARKET_FAIR_HYBRID` | 0 | Hybrid of an external band with the market band. Disagreement or a stale external → None |
| `PMUS_MARKET_FAIR_MAX_AGE_S` | 10 | Book freshness |
| `PMUS_MARKET_FAIR_MAX_BAND` | 0.08 | Maximum band width (after age widening) |
| `PMUS_MARKET_FAIR_MIN_CONF` | 0.25 | Minimum confidence |
| `PMUS_MARKET_FAIR_MAX_SPREAD` | 0.04 | |
| `PMUS_MARKET_FAIR_MIN_DEPTH` | 5 | Minimum touch quantity, each side |
| `PMUS_MARKET_FAIR_REQUIRE_DEPTH` | 1 | Unknown sizes → refuse |
| `PMUS_MARKET_FAIR_MIN_OBS` / `_WINDOW_S` | 3 / 120 | Warm-up |
| `PMUS_MARKET_FAIR_PX_MIN` / `_PX_MAX` | 0.05 / 0.95 | |
| `PMUS_MARKET_FAIR_DRIFT` | 0.002 | Band widening per second of age |
| `PMUS_MARKET_FAIR_HYBRID_MAX_DISAGREE` / `_K` / `_EXT_MAX_AGE_S` | 0.05 / 3 / 30 | |

Any non-numeric, negative or NaN value invalidates the configuration, and every estimate then refuses.

**Engine hook (the only engine edit).**
- `rn1_directional_prob` now calls the unchanged body, renamed `_rn1_directional_prob_ext`.
- With the module constant `MARKET_FAIR` False (both env flags off) it returns that result directly, and the new module is never imported.
- With a flag on, it calls `pmus_market_fair.engine_prob`. That function:
  - feeds the evidence tape's in-memory depth (`taker_shadow_levels`) and the cached `sharesTraded`;
  - makes no request;
  - returns None on any error.
- The depth tape covers ACTIVE markets only, so a market without recorded depth gets no market fair.

Deploy: `deploy/pmus_spring_l5/Dockerfile` copies the module, and `railway.json` watches it.

## 3. Data and split (no look-ahead)

| Split | Data | Markets | Outcome |
|---|---|---|---|
| TRAIN | `tp_data` cross-venue, 28 Nov 13:28–23:00Z: US 3 levels + sizes, cumulative volume, intl top. 19,417 samples at 30 s | 79 | not needed |
| TEST | `rec_mkts`, 29 Nov: spreads/totals/props; US + intl 3 levels | 134 | venue meta (closed) |
| TEST | `rec_tennis` tri frames, 29 Nov 14–15Z: US 3 levels, intl, Kalshi, score | 39 (15 resolved) | resolved-in-tape |
| TEST | `reward_scoring_20261202/book_samples`, 2 Dec: table tennis / ITF full levels | 11 | none |
| TEST | the 233 real maker fills in 71 markets (`asel/fills_unified.json`, the adverse-selection table) | 71 | venue settlement |

Every estimate uses only observations at or before its time. The coefficients were frozen from train before any test number was computed. CIs are 90% from 2,000 bootstraps resampling markets.

**What the fills carry.** The fills have `book_before` (YES best bid/ask, ≤ 5 s, **no sizes, no history**) for 99 of them, and `fair_before` (external side fair − px) for 75.
- The market fair therefore runs in degraded top-of-book mode on them (REQUIRE_DEPTH=0, MIN_OBS=1, maximum depth penalty), so its p is the mid.
- The external band is the logged point ± 0.005.
- c07, the table-tennis/UTR ladders (103 fills), has neither.

Admission rules, both evaluated:
- **production**: conservative band (lo for YES, 1 − hi for NO) − px ≥ 0.02 (AS 0.01 + min edge 0.01, the favourite-simple default);
- **point**: p − px ≥ 0.01 (the `FRESH_FAIR` measurement variant).

A fill with no fair from a source is rejected by that source, as the engine does.

## 4. Results

### 4.1 Calibration vs settlement (Brier; Δ vs the US mid on the common subset)

| Set | Source | Coverage | Brier (own) | Log loss | Δ Brier vs mid, common [90%] |
|---|---|---|---|---|---|
| rec_mkts (134 mkts, 4,323 samples; common 1,180) | market | 1,403 | 0.2375 | 0.670 | +0.00001 [−0.00011, +0.00013] |
| | intl | 2,922 | 0.2228 | 0.635 | +0.00030 [−0.00042, +0.00110] |
| | hybrid | 2,906 | 0.2221 | 0.634 | +0.00018 [−0.00030, +0.00073] |
| tennis (15 resolved, 662 samples; common 135) | market | 304 | 0.1805 | 0.534 | +0.00006 [−0.00002, +0.00022] |
| | intl | 378 | 0.0548 | 0.210 | +0.00001 [−0.00103, +0.00087] |
| | hybrid | 375 | 0.0541 | 0.208 | −0.00019 [−0.00081, +0.00039] |

"Own" Brier differs between rows only because the samples differ: the market fair refuses lopsided and in-play-volatile states, which are the hard-to-call ones.

### 4.2 Markout prediction

| Data | Measure | Market fair | External |
|---|---|---|---|
| rec_mkts | 30 s realized fraction of (p − mid) | +0.04 [−0.75, +0.91], hit 0.53 | — |
| tennis | same | +0.55 [−0.89, +2.26], hit 0.57 | — |
| table tennis 2 Dec | 300 s, 17 samples | uninformative | — |
| real fills | slope of mk30 on side edge | +0.06 [−0.66, +0.57] | **+1.09 [+0.23, +1.40]** |
| real fills | mk300 | −0.40 [−1.92, +1.24] | +0.92 [−0.04, +2.20] |
| real fills | settled / contract | −3.5 [−12.7, +7.0] | +1.6 [−4.8, +4.5] |

### 4.3 Inventory selection on the real fills (SIMULATED, no invention)

Δ = kept − rejected, contract-weighted per contract, [90%] by market. The figures are 127 active campaign hours (c07 = 79 h). "Added" = kept by the source, rejected by external-only.

**All 233 fills (settled −21.31):**

| Rule | Source | Kept (ct) | /h | Kept settled/ct | Δ settled | Δ mk30 | Δ mk300 | Added (good) | Added settled |
|---|---|---|---|---|---|---|---|---|---|
| production | external | 20 (27.2) | 0.16 | −0.203 | −0.14 [−0.31, +0.17] | +0.029 [−0.004, +0.085] | +0.015 [−0.03, +0.08] | — | — |
| production | market | 4 (6.0) | 0.03 | −0.407 | −0.34 [−0.55, +0.53] | +0.017 | −0.039 | 4 (1) | −2.44 |
| production | hybrid | 15 (21.4) | 0.12 | −0.134 | −0.06 [−0.28, +0.33] | +0.031 | +0.013 | 0 | 0 |
| production | fallback | 22 (29.2) | 0.17 | −0.191 | −0.13 [−0.30, +0.14] | +0.032 | +0.021 | 2 (1) | −0.06 |
| point | external | 31 (39.6) | 0.24 | −0.188 | −0.13 [−0.27, +0.06] | +0.026 | +0.027 | — | — |
| point | market | 55 (63.6) | 0.43 | −0.129 | −0.07 [−0.20, +0.08] | −0.006 [−0.022, +0.006] | +0.020 | **42 (13)** | **−4.92** |
| point | hybrid | 27 (34.7) | 0.21 | −0.150 | −0.08 [−0.25, +0.12] | +0.025 | +0.026 | 0 | 0 |
| point | fallback | 47 (56.3) | 0.37 | −0.124 | −0.06 [−0.21, +0.12] | +0.024 | +0.027 | 16 (7) | +0.44 |
| point | hybrid+fallback | 43 (51.4) | 0.34 | −0.093 | −0.02 [−0.18, +0.15] | +0.022 | +0.025 | 16 (7) | +0.44 |

**Common subset: both an external fair and a book (43 fills, 18 markets, settled −7.96):**

| Rule | Source | Kept (ct) | Kept settled/ct | Δ settled | Δ mk30 | Δ mk300 |
|---|---|---|---|---|---|---|
| production | external | 10 (11.0) | −0.223 | −0.08 [−0.36, +0.36] | +0.008 | +0.057 [+0.019, +0.123] |
| production | market | 2 (4.0) | −0.595 | −0.47 [−0.59, −0.38] | +0.007 | −0.108 |
| production | hybrid | 5 (5.2) | +0.039 | +0.22 [−0.20, +0.76] | −0.004 | **+0.102 [+0.053, +0.180]** |
| point | external | 15 (17.2) | −0.180 | −0.03 [−0.26, +0.24] | +0.009 | +0.045 [+0.011, +0.084] |
| point | market | 39 (46.9) | −0.184 | −0.40 [−0.75, +0.36] | **−0.009 [−0.021, −0.001]** | −0.049 [−0.075, +0.003] |
| point | hybrid | 11 (12.3) | −0.070 | +0.12 [−0.14, +0.35] | +0.003 | +0.054 [+0.009, +0.091] |

### 4.4 Inventory selection on tapes (MODELED touch fills, per contract)

| Set | Rule | Source | Admitted [markets] | /h | Δ mk30 | Δ mk300 | Δ settled |
|---|---|---|---|---|---|---|---|
| rec_mkts (1,754 candidates, 81.9 mkt-h) | point | intl | 245 | 2.99 | +0.006 [−0.001, +0.012] | 0.000 | −0.04 [−0.10, +0.01] |
| | point | market | 54 [25] | 0.66 | +0.005 | +0.032 [−0.000, +0.068] | **+0.21 [+0.13, +0.30]** |
| | point | hybrid | 229 | 2.80 | +0.009 [+0.002, +0.017] | +0.004 | −0.03 [−0.08, +0.03] |
| | production | market | 0 | 0 | — | — | — |
| tennis vs intl (963 candidates, 29.7 mkt-h) | point | intl | 144 | 4.85 | −0.005 | −0.005 | −0.12 [−0.26, +0.09] |
| | point | market | 17 [13] | 0.57 | +0.004 | −0.002 | −0.07 [−0.20, +0.07] |
| | point | hybrid | 123 | 4.14 | −0.010 | +0.002 | −0.12 [−0.22, +0.07] |
| tennis vs Kalshi | production | Kalshi | 45 | 1.51 | −0.015 | +0.026 [+0.009, +0.039] | −0.08 [−0.20, +0.01] |
| | production | hybrid | 32 | 1.08 | −0.018 [−0.034, −0.000] | +0.010 | −0.16 [−0.29, −0.08] |
| table tennis 2 Dec (65 candidates) | any | any | 0–1 | — | — | — | — |

With honest uncertainty, a market-centred fair can **never** admit a touch bid under the production rule (0 admissions on every tape). lo ≤ mid − half-spread = bid, so it only admits bids well below mid, which fill when the market moves through them.

## 5. Verdict and recommendation

* **No edge.** The market-derived fair is the mid plus a depth tilt that did not survive out of sample. It carries no settlement information beyond the price. On real fills its edge predicts neither markout nor settlement.
* **More fills, not better fills.** As a sole or fallback fair it raises the fill rate (0.24 → 0.37–0.43 per active hour under the point rule). The added fills are mixed (16 added, +0.44) or clearly negative (42 added, −4.92).
* **Hybrid.** On the common subset it is the only source whose kept fills beat its rejected fills on both 300 s markout and settlement. The settled CI includes 0 and n = 11, and against Kalshi on tennis tapes it is negative. It may serve as a **confirming filter** (refuse on disagreement, narrow when the two agree), not as a source of new opportunities.
* **Target categories.** Table tennis, UTR and esports are where the market fair was meant to help. There it mostly refuses (thin touch, wide band), and no settled evidence exists for them in the recorded data.
* **Keep `PMUS_MARKET_FAIR` and `PMUS_MARKET_FAIR_HYBRID` OFF.** Next evidence would be:
  1. recording 5-level depth plus trades for table tennis/UTR markets the bot actually quotes, with settlement;
  2. re-running `evaluate.py` with the hybrid as a refusal-only filter on a larger fill sample.

## 6. Tests and regression

* `tests/test_pmus_market_fair.py`, 24 tests:
  * shape;
  * monotonicity in depth;
  * widening with age and spread;
  * each refusal (stale, warm-up, thin, wide, out of range, unknown depth, low confidence, too wide, invalid config, crossed);
  * related bands;
  * hybrid agreement, disagreement and stale handling;
  * no network: sockets patched to raise, and no network imports;
  * `external_mapped` fails closed;
  * engine: flags off = `_rn1_directional_prob_ext` with the hook never called; fallback only without any mapped source; a stale sportsbook state is not replaced; stale or missing depth → None; hybrid-only never creates a fair; hybrid combines or refuses; the market flag alone leaves an external fair untouched.
* Full suite (sequential): 26 failed, 8,380 passed, 28 skipped, 1 xfailed. The failing set equals the 26 pre-existing ids.
* Flag-off equivalence harness: `AB_SLOTS=3`, `AB_SLOTS=4 AB_PD=1 AB_ROT=1`, `AB_SLOTS=2 AB_PS=1 AB_ROT=2 AB_SAFETY=1` and `AB_SLOTS=3 AB_PILOT=6.5 AB_REPORT=1` are byte-identical to the reference outputs.
* Route B stress (`AB_STRESS_ROUTE_B=1 AB_STEPS=400`): stream and stdout are byte-identical to the reference.
