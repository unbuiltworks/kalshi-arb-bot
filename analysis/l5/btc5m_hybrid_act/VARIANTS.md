# BTC5m hybrid: frozen original vs pure maker / maker+taker completion / taker-led / combined (offline)

Label: **ARITHMETIC REPLAY ON PUBLIC QUOTES. Not executable profit. Fees MODELLED (theta 0.095,
cent-rounded); no actual fee, rebate or reward observed; none assumed.** No deploy, no orders.
Owner issue #251. Script `variants.py` -> `variants_result.json` (main) and
`variants_rawfair_result.json` (`--rawfair`). Queue evidence `queue_evidence.py` -> `.json`.
Tests `tests/test_l5_btc5m_hybrid_variants.py`.

## 1. Recovery and reproduction of the +0.95 c figure
- Source: `econ.py` MAKER_HYBRID, commit d718083f1 on `dev/l5-btc5m-hybrid-econ`.
  - That commit is the parent of cb439eed3.
  - The figure is unchanged on `dev/l5-btc5m-hybrid-winloss` 3e2fdb1bb.
- Configuration:
  - attempt-level maker fill fit on 2026-12-04 (UP 199/369, DOWN 159/384, Beta posterior);
  - joint ratio 1.125 [1.02, 1.23];
  - adverse drift 0.0233 [0.012, 0.036]/share, charged once;
  - lag-aware fair, beta 0.0426;
  - per-side cap 6 clips;
  - entry cutoff t ≤ 270 s;
  - maker fee 0.
- Tape: `analysis/l5/btc5m_accumulation/btc5m_aligned_20261112.jsonl.gz`, 187 settled windows
  (Nov-11/12), true outcomes, no depth.
- Result: **+0.00948 USD/window [−0.01696, +0.03769] at q = 1 share, 20 seeds.**
  - Rerunning `econ.py` reproduces `econ_result.json` byte for byte.
  - At the live clip q = 0.05 the same arm is +0.00047 [−0.00085, +0.00188].
  - Both CIs include zero.
- The original is **already pure post-only**:
  - its code path has no taker and no sell (`taker_fills_per_window` = 0, fees 0);
  - the impure "hybrid_depth_assumed_maker_only" (122 TAKER_COMPLETION, 38 REDUCTION_SELL,
    $0.69 fees) is a different controller, `btc5m_hybrid/compare_controllers.py` on
    `l5_btc5m_hybrid_shadow.evaluate_step`, not this arm.
- **A is identical to ORIG** in every (window, seed) cell. A test asserts this.
  - Pure-maker vs original difference: **0** (paired [0, 0]).

## 2. Arms (same windows, same parameter draws, same RNG stream per window × seed, 40 seeds)
| arm | description |
|---|---|
| ORIG | `econ.run("MAKER_HYBRID")` called unchanged |
| A | pure post-only maker open, same-side extend, maker completion |
| B | A plus completion-only taker, ≤ $0.10 notional per order |
| C | taker-led directional: no maker; taker entry and same-side taker adds without pair requirement; taker completion |
| D | combined inventory-aware: A plus taker entry while imbalance < 1 clip, plus fee-safe taker completion |

- Each arm also runs as `_F`, with forced rebalancing at t ≥ 240 s by taker at any price.
- Without `_F`, residual is held to settlement.
- Lag-aware fair (beta 0.043) is the model's fair value. **C never trades and D equals B under it**:
  - taker entry needs fair − ask > 3 c;
  - the lag term is too small to clear that.
- `--rawfair` reruns A/C/D with fair = raw reference p_up (beta 1). That is the only directional
  signal available on these tapes.

## 3. Held-out results, q = 0.05 (live clip), USD per eligible window incl. skips, 95% window bootstrap
Train/held-out split is chronological and fixed before results: Nov first 60% / last 40%, and
Dec-04 / Dec-05. Dec-05 is MTM-scored (last mid), not settled.

| arm | Nov last40 (75 w, settled) | W/L | Dec05 (55 w, MTM) | W/L | worst window | fills (maker / taker) per seed, full Nov |
|---|---|---|---|---|---|---|
| ORIG = A | +0.00161 [−0.00033, +0.00385] | 30/45 | −0.00036 [−0.00097, +0.00021] | 15/38 | −0.058 / −0.043 | 397.6 / 0 |
| A_F | +0.00166 [+0.00024, +0.00338] | 35/40 | −0.00016 [−0.00052, +0.00018] | 16/37 | −0.041 / −0.043 | 319.7 / 28.5 (forced) |
| B | +0.00136 [−0.00049, +0.00345] | 26/49 | −0.00034 [−0.00099, +0.00026] | 12/41 | −0.058 / −0.048 | 344.2 / 65.8 (completion) |
| B_F | +0.00167 [+0.00034, +0.00330] | 32/43 | −0.00017 [−0.00057, +0.00018] | 14/39 | −0.041 / −0.048 | |
| C (lag fair) | 0 (never trades) | 0/0 | 0 | 0/0 | 0 | 0 |
| D (lag fair) | = B | | = B | | | |
| A rawfair | −0.01301 [−0.0183, −0.0077] | 27/48 | −0.00544 [−0.0112, +0.0005] | 21/33 | | |
| C rawfair | −0.00859 [−0.0208, +0.0039] | 44/30 | −0.01271 [−0.0261, +0.0015] | 15/38 | −0.13 / −0.12 | |
| D rawfair | −0.01201 [−0.0172, −0.0068] | 26/49 | −0.00779 [−0.0132, −0.0019] | 18/36 | | |

W/L counts windows by their seed-mean net.

### q = 1 share (fees bite) and the full 187-window tape

| arm | Nov last40 | Dec05 | full Nov 187 | modelled fees per seed (full Nov) |
|---|---|---|---|---|
| ORIG = A | +0.0323 [−0.0067, +0.0769] | −0.0073 [−0.019, +0.004] | +0.0093 [−0.016, +0.037] | $0 |
| B | +0.0321 | −0.0073 | +0.0092 | $0.005 (the $0.10 cap almost never admits q = 1) |
| D (lag fair) | +0.0210 [−0.016, +0.063] | −0.0078 | +0.0007 [−0.023, +0.027] | $0.95 |
| D_F | +0.0257 [−0.001, +0.058] | −0.0039 | +0.0038 | $0.92 |
| C rawfair | −0.397 [−0.70, −0.09] | −0.266 | | $13.4 on Nov last40 |
| D rawfair | −0.297 | −0.169 | | $2.6 |

### Decomposition (full Nov, q = 0.05, per window)
| arm | matched-pair P&L | residual P&L | same-side extend P&L |
|---|---|---|---|
| A | +0.00469 | −0.00422 | +0.00028 |
| A_F | +0.00190 | −0.00141 | +0.00035 |
| B | +0.00461 | −0.00431 | +0.00009 |

- Same-side extend P&L is the P&L of extend fills held to settlement.
- Under rawfair, same-side adds lose:
  - C: −0.0123/window on Nov last40;
  - D: −0.0094/window.

### Decisions vs simulated fills (full Nov, q = 0.05, per seed, 187 windows)
| arm | open | extend | complete | taker completion | forced |
|---|---|---|---|---|---|
| A, decisions | 247.5 | 297.4 | 306.8 | 0 | 0 |
| A, fills | 118.2 | 139.6 | 139.8 | 0 | 0 |
| B, decisions | 247.5 | 307.3 | 175.9 | 121.0 | 0 |
| B, fills | 118.2 | 145.5 | 80.5 | 65.8 | 0 |

A has no reduction or sell decisions; B has none either.

### Markouts
Raw 30 s tape markouts:

| fills | markout |
|---|---|
| sim maker | +0.028 |
| sim taker completion | −0.003 to −0.019 |
| forced rebalance | −0.050 |
| rawfair taker entry | −0.02 to −0.03 |

- **Simulated maker fills are drawn independently of the path**, so their raw markout is
  not fill-conditional and is not evidence of fill quality.
- The fill-conditional figure is the measured venue drift on real maker fills:
  **−0.0233 [−0.036, −0.012]/share at 30 s**.
  - Source: `analysis/l5/calibration/CALIBRATION.md` §3, n 760.
  - Horizons 5/15/30/60 s, mid reference: −0.018 / −0.023 / −0.023 / −0.026.
  - It is charged once in the model and not added again.
- Sub-10 s simulated markouts are not supported:
  - the Nov tape step is about 10 s;
  - the reference is the book mid, not an independent fair value.
- The requested P&L decomposition (execution advantage vs reference, subsequent move, residual
  to settlement, fees, incentives) is **not reported for simulated fills**: with path-independent
  fills it is circular.
- Stratification by size-ahead is impossible on BTC5m: queue-ahead is not recorded.

## 4. Queue realism (`queue_evidence.json`, real PMUS BTC5m orders, 2,684 over 4 days)

| day | orders / windows | filled / canceled / rejected | life p50 / p90 s | filled p50 | canceled p50 | venue fees |
|---|---|---|---|---|---|---|
| 11-21 | 422 / 12 | 154 / 105 / 163 | 0.74 / 6.7 | 1.42 | 0.002 | $0 |
| 12-03 | 59 / 7 | 25 / 19 / 15 | 1.18 / 15.5 | 0.78 | 5.25 | $0 |
| 12-04 | 1112 / 65 | 547 / 212 / 353 | 0.53 / 7.0 | 0.88 | 0.002 | $0 |
| 12-05 | 1091 / 72 | 536 / 245 / 310 | 0.62 / 10.5 | 0.75 | 0.003 | $0 |

- Post-only rejects are 26–39% of orders.
- Canceled orders mostly die within milliseconds of the last venue read; that timestamp is not a
  true cancel ack.
- **Unknown for BTC5m:**
  - submit→ack latency (no separate submit or ack event);
  - cancel→cancel-ack latency;
  - queue or depth ahead at acknowledgement;
  - queue position at fill;
  - priority lost per repost.
- The BTC15m Oct-24 tape (`issue208/order_lifecycles_20261024.json`) has quote→ack and
  queue-ahead, but for a different market. It is not transferred.
- Settlement P&L, live: 6 settled straddle windows, mean −0.0161/window (`COMPARISON_AND_LIVE_TEST.md`).
- **Preserve-queue vs churn, offline.** PRESERVE keeps an unfilled order resting while side and
  price are unchanged. Its per-step fill hazard is p_attempt × h, with h UNKNOWN.
  - Reposts fall only about 6% (4.55 → 4.29 per window on full Nov), because the bid moves most
    steps.
  - Paired vs churn on full Nov, q = 1:

    | h | paired difference |
    |---|---|
    | 0.5 | −0.0021 [−0.0069, +0.0014] |
    | 1.0 | 0 |
    | 1.5 | +0.0005 [−0.0014, +0.0026] |

  - **Not distinguishable.** The sign depends entirely on the unmeasured h.
  - The release keeps a resting order at an unchanged price (fewer reposts, no safety change). It
    does not claim a benefit.

## 5. Reading
- Pure maker (A) is the frozen original, exactly. It is the only arm that is never worse than the
  others on any held-out tape. Its CI includes zero on both held-out tapes at the live clip.
- Forced rebalancing roughly halves drawdown and worst window, and leaves the mean unchanged. On
  Nov last40 it gives a CI above zero (+0.0017 [+0.0002, +0.0034]), which is not replicated on
  Dec-05 and is not adjusted for multiplicity.
- Completion-only taker (B) does not improve on A.
- Taker-led directional accumulation (C) has no signal under the lag-aware fair. With the raw
  reference fair it loses money; same-side taker adds are the main loser.
- Combined (D) is ≤ A everywhere: −0.0086 paired on full Nov at q = 1, CI excluding 0.
- **No arm establishes profitability.** Residual inventory is the loss source in every maker arm.

## External repositories (owner list)
- worldwidetorrent/5minPATH, karlstuke1/polymarket-5min-btc-up-down,
  dexorynlabs/polymarket-trading-bots and youssefguezguez/polymarket-btc-5min-market-making
  returned HTTP 403: not enabled for this session. Nothing was inspected and nothing was ported.
- The US settlement reference was not independently re-verified here. The repo states BRTI
  averaged over 60 s, per the venue API settlement source. The international RTDS/TWAP is not
  assumed.
