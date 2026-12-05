# BTC5m win-win: unified evaluation (opening, accumulation, adverse selection, fair value, jumps, attribution)

Status: RESEARCH ONLY. No deployment, arming, configuration or capital change. R1 continued unchanged.
Data: 93 live armed BTC5m windows, 2026-11-21 .. 2026-12-05 R1 through 0315z (opening-study dataset,
`scripts/l5_btc5m_opening_dataset.py`; inputs preserved under `reports/evidence/btc5m_opening_study/`).
Every counterfactual below is a SUBSET replay of venue-confirmed fills (fills are only dropped or
truncated) or a taker fill at a displayed top-of-book price with displayed depth, full taker fee
0.0695·p(1−p) and one tick of slippage. No maker fill is invented. Chronological split: EARLY =
campaigns before 2026-12-04 14:05Z (33 windows); OOS = 2026-12-04 14:05Z onward (60 windows).
Thresholds were fixed a priori or selected on EARLY only.

Labels: `settled` = settlement arithmetic on venue-confirmed fills with gateway outcomes. Not
`realized` until cash-confirmed.

## Bottom line

1. **Where the money goes.** Across 93 windows:
   - matched-pair P&L is **+$0.79**;
   - residual (unmatched) settlement P&L is **−$1.03**;
   - fees are $0.00 after rounding;
   - confirmed BTC5m rewards and rebates are **$0**, because PMUS has no BTC5m program and no Tier-1 maker rebate;
   - settled net is **−$0.24**.

   The win-win thesis is right about the sign: matched inventory makes money and residual consumes it.
2. **Largest single loss source: an existing win-win being destroyed.**
   - That category accounts for 47% of losing-window dollars ($0.46 of $0.98, 37 windows).
   - 204 of the 245 fills that reduced an existing lock were `TRAJECTORY_ADD`, the 0.02 dip allowance.
   - Preserving the lock cuts summed losses from −$0.98 to −$0.52, and losing windows from 52 to 15.
   - It does this **only by trading less**. It is equivalent to stopping at the first lock, and a same-size random-drop placebo gives the same P&L.
   - The net change is +$0.06 (OOS +$0.074, t = 0.66), which is not distinguishable from zero.
   - It is therefore implemented as a DEFAULT-OFF switch for a variance/capital experiment, not proposed as a profit improvement.
3. **Adverse selection is mostly persistent, but we cannot see it coming.**
   - About two-thirds of adverse first fills move together with BTC fair value; in those, the filled side won 14%.
   - About one-third are temporary dislocations that revert; there the filled side won 64%.
   - Every prospective guard built on that split fails chronological OOS.
   - The lane's own BTC fair value has a worse Brier score than the PMUS mid at every horizon from 30 s to 240 s. This agrees with the prior 187 + 79-window studies.
4. **Rejected:**
   - jump risk: top-quartile jump windows hold 9% of losses, against 25% if proportional;
   - stale-quote and fair-value guards;
   - fair-value-confirmed taker cut;
   - extra taker completion at ≤ 0.96 / 0.98 / 1.00;
   - PRE-open features: none is sign-stable between EARLY and OOS;
   - inventory seeding: PMUS is a single instrument, so it equals our complement buys;
   - a sports favourite/longshot edge: it does not replicate on 150 PMUS moneylines.
5. **Not measurable with current data:** order-flow toxicity. No signed trade tape exists for BTC5m, and inferring trade sign from 5 s snapshots is about 59% accurate (Dubach 2026).
6. **Structural conclusion.** On BTC5m, our maker fills are approximately fair: realized edge by price bucket is about 0. Paired completions earn a few cents, and the unpaired remainder is a fair-to-adverse coin flip. With no maker rebate or liquidity reward on BTC5m, there is no positive economic component left to carry residual risk.

   None of the tested inputs changes that by a measurable amount. The additive components the operating model counts on, credited rewards, exist only in reward-eligible markets: sports (with $25.10 actually PAID) and the BTC 1h/1d programs.

## 1. Temporary vs permanent price movement (actual first fills, n = 88 with a 30 s markout)

Contract markout = filled-side mid − fill price. Fair value = the lane's own BTC/BRTI `p_up` for the filled side. Data: `scripts/l5_btc5m_eval/tempperm.py`.

| first fills | n | 5 s | 30 s | 120 s | settle − px | Δ fair value 0→30 s | filled side won | opp. side later filled | final win-win | residual $ | net $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| adverse (30 s ≤ −0.05) | 33 | −0.036 | −0.134 | −0.164 | −0.174 | −0.072 | 30% | 76% | 27% | −0.481 | −0.402 |
| other | 55 | +0.015 | +0.122 | +0.173 | +0.070 | +0.072 | 56% | 100% | 42% | −0.564 | +0.148 |

Adverse first fills split by whether BTC fair value also fell by at least 0.05 within 30 s:

| | n | 30 s | 120 s | settle − px | won | net $ |
|---|---|---|---|---|---|---|
| fair value moved (informed, persistent) | 22 | −0.155 | −0.250 | −0.292 | 14% | −0.340 |
| fair value flat (dislocation, temporary) | 11 | −0.092 | −0.016 | +0.064 | 64% | −0.063 |

- **Martingale check.** The mean of (settlement − mid 30 s after fill) is −0.048 (se 0.050). Price moves after our fills are persistent on average: the contract mid is a fair forecast.
- **Prospective use.** I replayed actual fills, blocking only the lock-lowering ones, and evaluated chronologically. Thresholds were fixed a priori at 0.05 / 30 s or swept on EARLY only.
  - **Fair-value adverse guard** (drop lock-lowering fills on a side whose fair value fell ≥ 0.05 over the previous 30 s): OOS **+$0.017** (t = 0.20). The best EARLY setting does not carry over. Rejected.
  - **Fair-value-confirmed taker cut** (at first fill + 30 s, if mid and fair value both fell ≥ 0.05, buy the residual's complement at the displayed ask + 1 tick, full fee, then stop): EARLY −$0.019 (t = −0.24); OOS +$0.066 (t = 1.34). It fails selection on EARLY. Insufficient.
  - **Stale-quote guard** (fill price above pre-fill fair value by m): EARLY +$0.12, OOS −$0.11 to −$0.16 at the same m. Sign flips; rejected.
- **Brier, lane fair value vs PMUS mid:**

  | t | 30 s | 60 s | 120 s | 180 s | 240 s |
  |---|---|---|---|---|---|
  | mid | 0.220 | 0.196 | 0.150 | 0.127 | 0.127 |
  | p_up | 0.227 | 0.207 | 0.160 | 0.142 | 0.136 |

  The mid is better at every t. Prior research gave the same verdict: issue #233 Track B (187 windows, the mid won all 6 comparisons); `BRTI_MODEL_VS_MARKET_RESULT` (79 windows); `BRTI_LEAD_LAG_RESULT` (NO-GO); and the hourly/daily verdict 2026-11-29.

**Verdict.** *Supports* the claim that adverse selection is predominantly persistent. *Rejects* telling the two kinds apart in advance with fair value, book or pre-open features. *Insufficient* for any signal based on signed trades, which we do not record (section 2).

## 2. Order-flow toxicity (Bartlett–O'Hara, Glosten–Harris)

- **Sources verified only as search-engine summaries** (SSRN/NBER blocked by the proxy, so marked UNVERIFIED):
  - Bartlett & O'Hara, "Adverse Selection in Prediction Markets: Evidence from Kalshi" (Stanford Olin WP 615, 2026). They use Kalshi's signed taker side, Kyle λ, a Glosten–Harris decomposition and an adapted VPIN. Per the summary, VPIN predicts maker losses in single-name markets but not in broad-based ones.
  - Glosten & Harris (1988, JFE 21:123–142). The decomposition needs a signed transaction sequence.
- **Fetched:** Dubach (arXiv 2610.06412). Signing trades from resting-size decrements in 5 s buckets matches the on-chain sign about **59%** of the time.
- **What our collectors measure:**
  - **BTC5m `L5_BTC5M_STEP`:** our own fills, and authenticated top-of-book with sizes every ~5 s. No market prints, no L2, no cancels.
  - **`pmus-ws-evidence-recorder`:** authenticated WS trade frames plus full book. The side is partly inferred (about 23% "unknown" in the committed sample). Retention is about 6–7 h. BTC5m subscription is unconfirmed. No stored data covers Dec 3–5.
  - **Kalshi collector:** explicit `taker_side`, but crypto 15m on Kalshi only.
- **What we can measure now:** realized spread and markouts on our own fills (section 1). Book imbalance at the opening is not sign-stable OOS (r = −0.27 EARLY, −0.10 OOS against the 30 s markout). It is not signed flow and is not used as such.

**Verdict.** *Insufficient data.* Resolving it needs the existing WS evidence recorder subscribed to the live BTC5m slugs during a campaign, with its raw hourly files copied off the volume before the ~6–7 h sweep. Its trade frames must then be validated against our own fills (known side) to measure how often the recorder gets the side right. No new collector is needed.

## 3. Independent fair value

- **Lane model:** `src/l5_btc_reference.py`. It is Gaussian on the venue's 60 s-averaged BRTI 1 s series, with variance including the averaging term, RMS σ over 900 s floored and ×1.25, and K = priceToBeat. It has no jump term.
- **PMUS settlement**, from the docs.polymarket.us crypto FAQ (fetched):
  - simple average of 60 BRTI prints over [T−60 s, T);
  - rounded to 2 dp;
  - computed at open and at close;
  - a tie settles Up.

  The FAQ lists only 15 m and 60 m windows, although we trade `cpc-btc-updown-5m-*` live; the FAQ appears to be out of date.
- **Effective variance:** σ²(T − 20 s) for 60 s averaging, so sd is 0.966× point-to-point at 5 m. The lane model already includes it.
- **Normalized strike distance and remaining time** are what `p_up` is, and `p_up` loses to the mid (section 1). Prior directional variants were all rejected (A/B/C −0.047 to −0.076 per share; BRTI momentum NO-GO; frozen longshot NO-GO). None is repeated here.
- **Conditional fill estimates:** `p_up` is unavailable at the opening in 90 of 93 windows. The strike is fetched at a median of 15.6 s, about 9 s after the opening orders. So it cannot inform opening placement as currently sequenced. After the opening it adds nothing beyond the mid.

**Verdict.** *Rejects* fair value as an input to acquisition decisions on BTC5m.

## 4. Jump risk

Jump proxy: the maximum absolute 5 s change in `p_up` within the window, the fair-value analogue of the Lee–Mykland |r|/σ.
- **Top-quartile jump windows** (n = 22): 9% of all losses, against 25% if proportional. Net **+$0.090**, versus −$0.282 for the rest.
- **Final |BTC move| / prior-6-window sd, top quartile:** 20% of losses.
- **Literature:**
  - BTC intraday jumps are frequent (Hu, Kuo & Härdle, arXiv 1912.05228: 64% of days with 5 m RV/BV, 39% on a multi-exchange average).
  - Averaging across exchanges removes exchange-specific jumps, which is relevant because BRTI is a composite.
  - No verified source gives a clean jump share of variance at 1–5 m.

**Verdict.** *Rejects* jump risk as a disproportionate driver of residual losses. No Merton/Kou/Bates work is warranted.

## 5. Inventory seeding

PMUS is a single-instrument venue. It has no split/merge/mint (docs.polymarket.us "buying-yes-vs-selling-no"; `src/l5_defensive_completion.py` L16–28; Probe 05).
- A short ("DOWN") at p is a sell at p.
- The venue nets long against short, and a netted-flat pair settles as cash at the match.
- The fee Θ·C·p(1−p) is symmetric.
- Selling a held contract is therefore the same order, fee and cash as buying the complement, which we already do.

**Verdict.** *Equivalent.* No development. A bot-sent `SELL_LONG` remains untested, and the BTC5m executor blocks it; that does not matter, since it is equivalent.

## 6. Sports behavioural edge

- **Data:** 150 settled PMUS moneylines (CFB 97, CBB 40, NHL 8, NBA 4, AHL 1) from cross-venue tapes of 2026-11-21 and 11-28. Buckets and snapshot rules were fixed before any outcome was read (`scratchpad/retrieval/pmus_calib.py`).
- **Result:** no replicated favourite/longshot bias.
  - First half: no bucket deviates (|z| ≤ 1.06).
  - Second half (one slate day): favourites over-win at 50–90¢, while 90–100¢ under-wins (7/10). The sign is not stable.
  - Brier(mid) 0.168.
- **Prior work:** `MARKET_DERIVED_FAIR_20261202.md` found market fair vs US mid ΔBrier +0.00001 on 134 markets.
- **Literature:**
  - Cardozo & Rivero-Wildemauwe (arXiv 2609.12878, fetched): the favourite/longshot bias is "surprisingly absent in Sports" on Polymarket (longshot +2.43% [−0.93, +5.79]). It is strong in crypto (−14.84%).
  - Moshrefi (arXiv 2607.14430, fetched): Kalshi moneylines are near-perfectly calibrated at 30–240 min to expiry.
  - The Kalshi YES-optimism papers could not be fetched and are not assumed to transfer.
- **Credited sports rewards:** $25.10 PAID (bot-era $18.06), against −$45.07 of trading over 14–18 Nov.

**Verdict.** *Rejects* a favourite/longshot edge as a sports input with current evidence; the data is thin (2 slate days). Sports economics remain reward-driven. Rewards must stay separately accounted and must not license otherwise losing trades.

## 7. Unified policy A/B/C/D (same harness; chronological; OOS = 60 windows)

| policy | operationalization (subset replay of actual fills) | OOS settled Δ vs A | t | losing windows | summed losses | capital |
|---|---|---|---|---|---|---|
| A production | actual | 0 | – | 34 | −0.515 | 10.70 |
| B + inventory skew | drop lock-lowering adds on the side whose fair value is falling (skew away from adverse inventory) | +0.017 | 0.20 | 30 | −0.541 | 10.12 |
| C + settlement-risk (terminal) | lock-preserve from T s; T = 60 selected on EARLY | +0.082 | 0.86 | 16 | −0.350 | 6.77 |
| D combined | B + lock-preserve | +0.049 | 0.43 | 8 | −0.271 | 4.31 |
| (C, T = 0) | lock-preserve always | +0.074 | 0.66 | 7 | −0.236 | 4.33 |

- **Price skew** (moving quotes rather than sizes) cannot be evaluated without inventing fills at prices we never quoted, so it is not claimed.
- **Results:**
  - No policy improves the mean beyond noise.
  - C and D cut losses and capital by 35–60%.
  - The placebo shows that this is the effect of trading less.
- **Per-window variability:** sd of the per-window difference is about $0.012–0.014. Detecting a mean effect of $0.001–0.0015 per window at t = 2 needs roughly **300 or more windows** per arm.

## 8. Economic attribution (per window; `scripts/l5_btc5m_eval/econ.py`; components sum to net exactly)

| campaign | n | matched | residual | fees | rewards/rebates | net | windows with exec. failure (net) | windows with opp. ≤ 0.96 visible while residual held (residual $) |
|---|---|---|---|---|---|---|---|---|
| 11-21 (3 campaigns) | 11 | +0.049 | −0.206 | 0 | 0 | −0.157 | 2 (−0.070) | 9 (−0.199) |
| 12-03 (2) | 7 | +0.031 | −0.030 | 0 | 0 | +0.001 | 3 (+0.068) | 4 (−0.029) |
| 12-04 0315z | 15 | +0.154 | −0.140 | 0 | 0 | +0.014 | 8 (+0.023) | 7 (−0.093) |
| 12-04 1405z / 1505z | 26 | +0.296 | −0.252 | 0 | 0 | +0.044 | 12 (+0.061) | 15 (−0.134) |
| 12-04 1800z | 24 | +0.271 | −0.309 | 0 | 0 | −0.038 | 4 (+0.002) | 17 (−0.210) |
| 12-05 R1 (to 0315z) | 10 | −0.010 | −0.092 | 0 | 0 | −0.102 | 0 | 5 (−0.084) |
| **total** | 93 | **+0.791** | **−1.030** | 0 | 0 | **−0.239** | 29 (+0.084) | 57 (−0.749) |

- **R1 "matched".** In R1 the matched column includes the recovery legs, which lock losses by design (EV-accretive at mid, d_worst > 0).
- **Missed opportunities: visible, not missed value.** A displayed opposite-side taker pair ≤ 0.96 appeared while residual was held in 57 windows. Taking it whenever it appeared (displayed ask + 1 tick, full 0.0695 fee, depth-checked, then continuing with the actual later fills) changes P&L by −$0.057 EARLY and −$0.001 OOS at 0.96. At 0.98 and 1.00 it is also ≤ 0. So these are visible opportunities, not missed value.
- **Execution failures.** Windows with lane BLOCKED events netted **+$0.084**. Execution interruption is not a loss source in this sample: it accounts for 3 losing windows, $0.117.
- **Loss attribution waterfall** (`attrib.py`; each dollar assigned once, in this order):

  | rank | category | share | dollars | windows |
  |---|---|---|---|---|
  | 1 | win-win destroyed | 46.7% | $0.459 | 37 |
  | 2 | execution interruption | 11.9% | $0.117 | 3 |
  | 3 | missed opposite accumulation | 12.6% | $0.124 | 4 |
  | 4 | bad opening (adverse first fill by the opening order) | 11.5% | $0.113 | 3 |
  | 4 | adverse selection after first fill | 12.5% | $0.123 | 4 |
  | 5 | no viable path | 4.7% | $0.046 | 1 |

  "Incorrect subsequent sizing" received $0 because the lock replay absorbs it.

  The waterfall order is a modelling choice. Placing "win-win destroyed" first is justified because its amount is a measured counterfactual, not a label.
- **Lower losses from better decisions vs from trading less.** Every loss reduction found here (C, D, lock-preserve) is reproduced by a same-size random reduction of post-lock fills. None is a better decision on the mean.

## 9. Delivered change (DEFAULT OFF) and the missing evidence

**Implemented** on a local branch off the deployed SHA 7468d1866. The patch is at `reports/evidence/btc5m_lock_preserve.patch`; it is not pushed to any deploy branch and not deployed.
- `Params.straddle_trajectory_lock_preserve`, with env `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=YES` (exact spelling). It is OFF unless set.
- When ON and we hold inventory whose worst settlement outcome is ≥ 0, `trajectory_floor` returns the lock itself instead of lock − dip.
- Unchanged: FLAT opening dips, below-zero states, WIN_WIN completion and every cap.
- Tests: 13 new (`tests/test_l5_btc5m_trajectory_lock_preserve.py`), and the full BTC5m suite passes (2,489 passed).

Status: **a variance/capital switch, not a profit improvement.** Not proposed for activation as a P&L fix.

**Specific missing evidence:**
1. **Signed order flow on the live BTC5m slugs.** Needed to test toxicity (section 2). Source: the existing `pmus-ws-evidence-recorder`, pinned to the campaign's slugs, with raw files preserved. This is a read-only config change to an existing collector and still needs your authorization.
2. **Sample size.** Candidate mean effects are about $0.001 per window. Resolving them needs roughly 300+ windows per arm at current clip sizes, which no single bounded campaign provides.
3. **An economic component that is positive on BTC5m.** There is none: no rebate, no reward, and our fills price at fair. Until one exists, controller refinements move variance, not the mean.

**Bounded experiment** (proposal only; requires authorization; not requested to run now):

Run one campaign of 24 BTC5m windows under the R1 caps. Alternate windows with `LOCK_PRESERVE` ON and OFF in a pre-registered order, with the WS evidence recorder pinned to the same slugs.

Primary questions:
- (a) Does ON halve per-window loss variance and capital at an unchanged mean?
- (b) Do signed-flow measures in the 30 s before our first fill separate the persistent adverse fills from the temporary ones?

If (b) shows no separation, BTC5m win-win has no measurable path to positive expectancy at this venue's incentive level. The controller's next live validation should then be in a market where credited rewards exist.
