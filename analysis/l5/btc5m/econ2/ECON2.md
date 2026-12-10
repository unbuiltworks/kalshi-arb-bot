# BTC5m ECON2: fill-conditioned value, marginal sizing, selective execution, proxy lead (OFFLINE, 2026-12-10)

This work is offline only. Nothing was deployed or traded, and no limit changed.

- **Script:** `econ2.py`. **Output:** `econ2_out.txt` (2,000 window-cluster bootstrap resamples; every CI below is a 95 % window-cluster bootstrap).
- **Inputs:** read from `ECON_DATA` and not committed, because they carry raw order ids.
- **Committed output:** sanitized. It uses per-window labels only, with no order ids, wallets or accounts.

## Data

| set | windows | maker fills | taker fills | orders (filled + cancelled) |
|---|---|---|---|---|
| 12-04 campaign (Friday reference) | 24 | 175 | 19 | 340 maker orders with a book at insert |
| 12-10 campaign b2130c63 | 9 | 27 | 0 | 54 (as in `econ/FILLPROB.md`, 1 window unmatched) |
| 108 settled windows (decision steps) | 108 | – | – | 4,206 logged steps, median step gap 5.16 s |

- **Outcomes:** venue `outcomePrices`.
- **Class:** fixed at insert against the logged touch. PASSIVE means behind the own-side bid. COMPETITIVE means at or improving it.
- **Settle proxy (`ps`):** the presets_final settlement-aware diffusion on the venue's rolling-60 s index (no lookahead). The live Kalman settle filter needs 300 s of warm-up, and the candle files only start 120 s before the window, so it cannot be replayed on these windows. `pm` is the logged reference-model p.

## 1. Fill-conditioned acquisition value (settle − price | filled, per contract)

| group | n | win | mean px | settle − px | mid(insert) − win | 30 s markout |
|---|---|---|---|---|---|---|
| all maker | 202 | .490 | .488 | +0.002 [−0.038, +0.034] | +0.016 [−0.016, +0.056] | +0.000 |
| COMPETITIVE | 164 | .463 | .479 | **−0.015 [−0.070, +0.027]** | +0.021 [−0.023, +0.081] | +0.001 |
| PASSIVE | 38 | .605 | .529 | **+0.077 [−0.044, +0.211]** | −0.007 [−0.129, +0.117] | −0.006 |
| fill < 1 s after insert | 99 | .495 | .469 | +0.026 [−0.052, +0.086] | −0.019 [−0.078, +0.052] | +0.013 |
| fill 1–5 s | 75 | .427 | .500 | −0.074 [−0.168, +0.021] | +0.087 [−0.008, +0.184] | −0.025 |
| fill 5–30 s | 23 | .652 | .527 | +0.126 [−0.033, +0.281] | −0.076 | +0.017 |
| COMPETITIVE < 1 s | 95 | | | +0.019 [−0.060, +0.082] | −0.013 | |
| COMPETITIVE ≥ 1 s | 69 | | | −0.063 [−0.170, +0.028] | +0.069 [−0.022, +0.182] | |
| taker (Friday) | 19 | | | +0.017 [−0.184, +0.326] | | |

By campaign, Friday maker fills are +0.011 [−0.020, +0.040] and b2130c63 maker fills are −0.058 [−0.264, +0.086].

**Reading**

- **Fills under 1 s do not show adverse selection.** The hypothesis in `FILLPROB.md` is not supported: those fills settle slightly *above* the mid at insert. The worst bucket is 1–5 s (−0.074/ct), whose CI just touches zero.
- **PASSIVE fills look better than COMPETITIVE** (+0.077 vs −0.015/ct), but the CIs overlap heavily.
- **No group has a CI that excludes zero.**

## 2. E[pnl] per resting order = P(fill) · E[settle − price | fill]

The model is `src/l5_btc5m_fill_ev.py`:

    E[settle | fill] = mid_side(insert) − DELTA[class]

- `DELTA` is the measured `mid − win | fill`.
- COMPETITIVE is 0.021.
- PASSIVE is −0.007, shrunk toward the pooled value (+0.016, prior weight 20 fills), which gives 0.001.
- Neither DELTA differs from zero. Treat them as a weak prior.

P(fill) comes from `l5_btc5m_fill_prob`.

| class | orders | observed fill rate | model P(fill ≤ 30 s) | modelled EV/order (mid) | (settle proxy) | realised (settle − px if filled, else 0) |
|---|---|---|---|---|---|---|
| COMPETITIVE | 340 | .482 | .997 | −0.015 | +0.002 | −0.007 [−0.035, +0.013] |
| PASSIVE | 73 | .521 | .548 | +0.043 | +0.026 | +0.040 [−0.027, +0.096] |

- **The sign of EV(mid) sorts realised value in the right direction.** EV > 0 gives +0.040 [−0.026, +0.103] (n 73). EV ≤ 0 gives −0.007 [−0.032, +0.013] (n 340).
- **The sign of EV(settle proxy) does not sort realised value.** EV > 0 gives −0.003 and EV ≤ 0 gives +0.006.
- **The fill-probability model overstates COMPETITIVE fills by about 2×** (0.997 modelled against 0.482 observed). This is the label bias that `FILLPROB.md` warned about. PASSIVE is calibrated.

## 3. Marginal portfolio sizing (`L5_BTC5M_DACC_MARGINAL_SIZING`)

### Implementation

The flag lives inside the existing dynamic-accumulation step and is default off.

**For each OPEN/EXTEND add:**

1. Compute the post-fill settlement payoff vector (UP and DOWN) of the whole inventory.
2. Charge every resting and queued order as cost, net of fee.
3. Take the marginal EV = `P(fill) · (E[settle | fill] − px − fee) · q`.

**Choosing the size:**

- Because the payoff is linear in q (maker fee 0, a join has no impact), the argmax is bang-bang: the baseline q if the per-contract EV is above 0, otherwise 0.
- The size is then cut on the `min_qty` grid until the post-fill worst case is at or above −loss_cap.
- The result is `q_new ≤ q_baseline` always. Every existing cap still binds first.

**Other behaviour:**

- Completion (a buy on the short side) is never refused.
- `L5_BTC5M_DACC_MARGINAL_SIZING_P=SETTLE|MID` selects the probability. SETTLE is the default, using the arm's settle-filter estimate. A missing or stale estimate gives `DACC_MARGINAL_P_UNAVAILABLE`, which refuses the add (fail closed).
- The p under the other source is always logged.

### Applied as a filter to our 202 real maker fills (keep iff fill-conditioned EV > 0)

| p | kept | all fills $ | kept $ | dropped $ | random-thinning pct | out-of-sample (train one campaign, test the other) | chrono halves (kept $) |
|---|---|---|---|---|---|---|---|
| settle proxy | 112 | −0.057 | −0.015 | −0.041 | 0.54 | pct 0.39 / 0.35 | −0.082 / +0.066 |
| mid | 38 | −0.057 | **+0.345** | −0.402 | 0.99 | pct 0.00 (B2130 test: keeps all) / 0.94 | +0.154 / +0.192 |

**Under the settle proxy the rule is noise.** It does not beat random thinning in-sample or out of sample.

**Under mid the rule is, on these fills, exactly "keep the PASSIVE fills".**

- A join at the touch has `mid − px` equal to half a spread. That is 0.005–0.01 on 97 % of steps, which is less than DELTA.
- It holds in both chronological halves.
- Its per-contract value is +0.077 [−0.047, +0.203], which does not exclude zero.
- The out-of-sample test is inconsistent because DELTA fitted on 27 b2130c63 fills is unstable (0.0045 vs 0.1175).

**Live effect of `MID`:** DACC always joins at the own bid. Half-spread exceeds 0.021 only on books 5 or more ticks wide, which is 0.19 % of the 4,237 logged steps. So **MID refuses about 99.8 % of DACC OPEN/EXTEND adds and leaves completion untouched.**

## 4. Selective execution (`L5_BTC5M_SELECTIVE_EXEC_EVAL`, logging only)

For each side at each step, three alternatives are logged:

- PASSIVE maker (own bid − 1 tick);
- COMPETITIVE maker (own bid);
- TAKER counterfactual (own ask, fee 0.095·p(1−p), with the choice made at the executor's 0.11 floor; never executed).

Each is logged under both settle p and mid p, with P(fill), E[·|fill] and EV per contract. A test asserts that orders are identical with the flag on and off.

On 8,394 side-steps of the 108 windows:

- Taker realised = win − ask − fee(0.11).
- Maker realised = P(fill)·(win − DELTA − px). This uses the true outcome, but P(fill) and DELTA are modelled, so it is *semi-modelled*.

| p | chosen counts | realised EV/ct, chosen | PASSIVE always | COMPETITIVE always | TAKER always |
|---|---|---|---|---|---|
| settle proxy | PASSIVE 4,474 · TAKER 53 · COMP 3 · NONE 3,864 | +0.007 [−0.010, +0.023] | +0.015 | −0.015 | −0.022 [−0.023, −0.021] |
| mid | PASSIVE 8,188 · NONE 206 | +0.015 | +0.015 | −0.015 | −0.022 |

- **Taker is negative everywhere.** When the settle proxy chooses taker (n 53, modelled +0.133/ct), the realised value is −0.003 [−0.022, +0.048].
- **The proxy's modelled EV is about 9× its realised EV** (+0.123 against +0.013 for PASSIVE).
- **The maker ranking is driven by the model, not observed.** The PASSIVE > COMPETITIVE ordering comes from P(fill) and DELTA, and the COMPETITIVE P(fill) is overstated (section 2). Choosing a price from it would be a behaviour change that needs live evidence.

## 5. Proxy lead test: there is no lead

Correlation of per-step changes (step ≈ 5.2 s), where lag > 0 means the proxy leads:

| lag (steps) | −2 | −1 | 0 | +1 | +2 |
|---|---|---|---|---|---|
| Δsettle-proxy vs Δmid | +0.231 | +0.230 | +0.122 | −0.021 | −0.020 |
| Δreference-model p vs Δmid | +0.063 | +0.257 | +0.474 | −0.042 | −0.009 |

**The settle proxy lags the PMUS mid by about 1–2 steps (5–10 s).** It is built from the venue's rolling 60-s index average, which is a lagged quantity by construction.

- Proxy − mid divergence does not predict the next mid move: correlation +0.017 / +0.015 / +0.014 at +1 / +3 / +6 steps.
- The reference model has a weak positive correlation (+0.04 to +0.07), but acting on it loses (below).

EV of acting on divergence (at most one entry per window per 30 s, at t ≤ 268 s):

| signal | n | taker θ .095 | taker θ .11 | taker at next book (latency bound) | maker at own bid (fill ≈ .70) |
|---|---|---|---|---|---|
| ps − mid ≥ .05 | 639 | −0.033 [−0.074, +0.005] | −0.036 | −0.034 | −0.035 [−0.066, −0.007] |
| ps − mid ≥ .10 | 473 | −0.023 [−0.074, +0.022] | −0.026 | −0.027 | −0.029 [−0.064, +0.003] |
| ps − mid ≥ .15 | 341 | −0.035 | −0.038 | −0.035 | −0.030 |
| pm − mid ≥ .05 | 600 | −0.050 [−0.086, −0.012] | −0.053 | −0.057 | −0.037 [−0.066, −0.008] |
| pm − mid ≥ .10 | 348 | −0.031 | −0.033 | −0.044 | −0.039 [−0.076, −0.001] |

**Latency:** send→ack 95 ms and cancel 233 ms are both far below the 5.2 s book cadence. The "next book" column is therefore a conservative bound, and it changes nothing.

**Answer: neither proxy identifies attractive acquisitions before the market reprices.** The calibration copy (`calib_copy/`) had not appeared when this ran, so no better proxy was tested.

## Conclusions

1. **Fill-conditioned acquisition value is zero within noise** (+0.002/ct). COMPETITIVE joins are the weaker class (−0.015). PASSIVE is the stronger class (+0.077), but its CI includes zero. Fast fills are not the adverse ones.
2. **The settle proxy adds nothing.** It lags the mid, does not sort fills, and its divergence trades lose. Do not use it as a sizing or direction input.
3. **No evidence supports a taker path.**
4. **Only one change of what we trade is supported**, and only weakly: do not add *residual* inventory with competitive joins on tight books. That is what `MARGINAL_SIZING=ON` with `_P=MID` does. It is a refusal, which makes it risk-reducing by construction. It is not a profit claim. Completion and every cap are unchanged.
