# BTC5m accumulation: why we accumulated the losing side, and the selection fix

Owner request: #251, 2026-12-09 21:17Z, 21:28Z and 21:30Z. This work is offline only. Nothing was deployed or armed, and no variable was changed.

## 1. Source of the "five of six" result

The source is campaign `btc5m-accum-20261209-1415z` (release 27407d98).
- Report: `analysis/l5/btc5m/accum_campaign_20261209/REPORT.md`, table A.
- Fills are venue-confirmed.
- Outcomes come from the recorder's terminal book.
- Net figures are PROVISIONAL settlement arithmetic.

In 5 of the 6 ACCUMULATION windows, the side we ended up heavy on lost:

| win | outcome | heavy side (qty @ avg) | light side | heavy avg vs 0.5 | net (prov.) |
|---|---|---|---|---|---|
| 1420z | DOWN | UP 0.56 @ 0.276 | DOWN 0.21 @ 0.474 | underdog | -0.0440 |
| 1430z | UP | DOWN 0.61 @ 0.169 | UP 0.27 @ 0.717 | underdog | -0.0265 |
| 1440z | UP | DOWN 0.48 @ 0.256 | UP 0.29 @ 0.588 | underdog | -0.0036 |
| 1450z | UP | DOWN 0.44 @ 0.351 | UP 0.17 @ 0.494 | underdog | -0.0682 |
| 1500z | DOWN | balanced 0.27 / 0.27 | | n/a | +0.0755 |
| 1510z | DOWN | UP 0.36 @ 0.170 | DOWN 0.08 @ 0.77 | underdog | -0.0429 |

The 26 accumulation fills averaged about 0.22-0.24, almost all on the underdog. They lost -$0.260 provisional (-$0.116/ct). The arm's core fills made +$0.151.

## 2. Root cause: the code path and the contemporaneous inputs

- **Code path.** `src/l5_btc5m_controller.py`, function `_accumulate`. It runs only in ACCUMULATION-arm windows (`l5_behaviour_probe.accumulation_arm`).
  - For each held side, the candidate EV is `q_fill - own_bid`, where `q_fill = q - 0.04 * (1 + 4q(1-q))/2` and `q` is the BRTI-based `p_up` (or 1 - `p_up`).
  - The side is chosen by `max(ev_per_ct)`. Size scales with edge up to `full_edge_per_ct` = 0.05.
  - Nothing in the selection looks at which side the market favours, or at whether the add makes the cheap side the heavy one.
- **The signal was wrong where it fired.** Table B of the report calibrates the placement-step q against the outcome:
  - q bin 0.2-0.4: mean q 0.300, hit rate 0.056 (n=36).
  - q bin 0.0-0.2: mean q 0.159, hit rate 0.000 (n=18).

  The model is under-confident in the tails. For a cheap side, `q - bid` is therefore systematically positive. Every input the rule saw (q, bid and the haircut) was contemporaneous, and the error is in the signal itself: model probability minus market price, on the underdog.
- **Averaging down.** As the underdog cheapened, the bid fell faster than the under-confident q did. The modelled edge grew, so the rule bought more and larger clips. That is how the underdog became the heavy side, with heavy-side averages of 0.17-0.35.
- **Not short-horizon adverse selection.** Mid markouts on the accumulation fills were favourable: +0.15 at 30 s and +0.17 at 60 s. The loss is a terminal-outcome loss, not a pick-off.
- **Timing could not be checked per fill.** Per-fill timestamps are in the lane logs, which are not in the repo. The window aggregates cannot separate late adds from early ones.

**Verdict.** The losses came from the selection signal (model under-confidence turned into "edge" on the underdog), amplified by edge-scaled averaging down. They did not come from maker pick-off.

## 3. SLIP-ME's subsequent acquisitions vs ours

Data: public prints from `/v2/activity`.
- 400 complete windows, 2026-07-07 01:40Z to 07-08 11:40Z.
- 12,651 subsequent buys.
- Winners come from the CLOB and are used only for scoring.
- The price proxy is the wallet's own last print, which is contemporaneous. Script: `slipme_subsequent.py`. Output: `SLIPME_SUBSEQUENT_RESULT.txt`.
- Secondary wallets (goodfallen, Bonereaper) were not re-pulled, because their full addresses are not committed. They are not analysed here.

| behaviour | SLIP-ME | our ACC arm (6 windows) |
|---|---|---|
| share of add volume on the current leader (px > 0.5) | 53% | about 0% (adds averaged 0.22-0.24) |
| adds below 0.35 | 23% of adds | about all |
| after-fee value/sh, adds at px < 0.20 | **-0.063** (CI -0.100..-0.017) | -0.116/ct, all accumulation fills |
| after-fee value/sh, adds at 0.20-0.35 | +0.007 (CI -0.053..+0.074) | |
| after-fee value/sh, adds at >= 0.35 | +0.0004 (CI -0.014..+0.017) | |
| median add size, leader vs underdog | 5 sh / 5 sh (flat) | edge-scaled (larger on the underdog) |
| chase (price up since previous add) vs dip | 6,608 / 4,379 adds | dip (edge grew as the price fell) |
| heavy side at close won | 329/400 (82%) | 1/6 (the balanced window) |
| heavy side bought as favourite (avg > 0.5) | 306 windows: won 296, net **+$172** | 0 windows |
| heavy side bought as underdog | 94 windows: won 33, net **-$780** | 5 windows: won 0 |

- SLIP-ME also loses in aggregate before rewards: -$608 over 400 windows.
- Its whole loss sits in the windows where the underdog became heavy.

Our arm did only that.

## 4. The change (default OFF): `L5_BTC5M_ACCUM_SELECTION=FLOOR_NO_UNDERDOG_HEAVY`

The flag applies to EXTEND candidates in `_accumulate` only. It can only remove or shrink an add.
1. **Floor.** No EXTEND on a side whose own mid is below 0.35.
2. **Underdog may not become heavy.** On a side whose own mid is below 0.50, no EXTEND when held plus our own resting quantity on that side is at least the other side's **held** quantity. Resting orders are never counted as owned on the other side. Size is capped so the add can at most bring the side level.
3. **Ladder integration.** Under `L5_BTC5M_HYBRID_EXEC=A|B|C`, every EXTEND already passes through `HX.apply`, which picks the PASSIVE, JOIN or IMPROVE rung. Before this change, `_accumulate` cancelled a resting EXTEND whenever its price differed from the bid. A ladder-priced rung was therefore cancelled on every step. With the flag on, a resting EXTEND within one tick of the bid and below the ask is kept.
4. An invalid flag value means no EXTEND at all (fail closed). Unset is byte-identical to before.

Every cap, the watchdog, reconciliation, the window-loss and loss-room checks and the dynamic sizing layer are untouched.

## 5. Offline comparison (honest scope)

**A. Our campaign (6 ACC windows, PROVISIONAL, COUNTERFACTUAL).** The 26 accumulation fills averaged 0.219 (opening side) and 0.236 (other side). Under rule 1 or rule 2, approximately all of them would have been refused.
- If the core fills are unchanged, ACC net goes from -$0.110 to about +$0.151, and one-sided quantity falls from 1.43 ct toward the core's.
- This ignores fill dependence.
- It cannot be checked per fill without the lane logs.

**B. Chronological halves of SLIP-ME's own fills** (after embedded fee, hold to settlement, no rewards; these are not our executions):

| half | policy | fills | gross $ | net $ | net per $ |
|---|---|---|---|---|---|
| older 200 | first fill only | 200 | 572 | -6.6 | -0.012 |
| older 200 | stop at pair | 650 | 2,045 | -115.1 | -0.056 |
| older 200 | all adds (prior-style, unfiltered) | 6,360 | 17,811 | +13.6 | +0.001 |
| older 200 | **selection rule** | 4,354 | 14,490 | **+210.3** | **+0.015** |
| newer 200 | first fill only | 200 | 1,882 | -137.3 | -0.073 |
| newer 200 | stop at pair | 621 | 6,740 | -469.8 | -0.070 |
| newer 200 | all adds | 6,691 | 61,307 | -622.1 | -0.010 |
| newer 200 | **selection rule** | 4,615 | 49,887 | **-277.4** | **-0.006** |

- The rule beats unfiltered accumulation in both halves.
- It is **still negative in the newer half**.
- On all 400 windows, the refused adds average -0.0126/sh. Their window-bootstrap CI is [-0.062, +0.037], which **includes zero**.
- The 0.35 floor and the 0.50 leader line were chosen after looking at the 0.20/0.35 buckets, so the halves are not a clean held-out test of the thresholds.

**C. New + ladder.** There is no held-out data with queue or size. The BRTI and recorder tapes from 11-17..20 are not in this checkout. The prior ladder held-out result (`fill_lifecycle/HYBRID_HELDOUT_RESULT.txt`) is all negative per contract, and replay has not shown parity with live (about 4.2 c/ct pessimistic on maker). **No modelled number is claimed for new + ladder.**

**Rewards and rebates.** No credited reward is attributed to any row. Credited is $0. Modelled rewards are not added.

**Conclusion.** The evidence supports the correction as **loss reduction**: it stops the exact behaviour that lost 5 of 6 windows, and it is directionally better on an independent wallet. It does **not** show profitable accumulation. A bounded live block is the only way to measure it on our own account.

## 6. Held-out economic test of calibrated-EV selection (owner objection, 2026-12-09)

Owner: "never let the underdog be heavy" is too simple; a cheap underdog can be the better purchase (DOWN 25% at 0.18 is EV +0.07). The test below asks whether a calibrated-probability EV rule beats the guard out of sample. Script: `calibrated_ev.py`; output: `CALIBRATED_EV_RESULT.json`.

**Data found (rows with q, book and outcome).**
- BRTI 1 s + recorder 2 s quotes, 2026-11-17..20: 1,093 windows, 7,667 evaluations (t = 30..240 s every 30 s; p_up recomputed with the lane's `probability_up`; outcome is the BRTI settlement proxy, 76/76 agreement elsewhere). This is the only row-level set in the repo.
- Campaign 2026-12-09: 118 placement steps, 12 windows, but only binned aggregates are committed (REPORT.md table B). Not usable row-level; also used as the FV fit set in C2.
- Lane STEP logs in `evidence/window_*_steps.jsonl` carry no p_up.
- SLIP-ME: 12,651 prints / 400 windows, price and outcome only (no q). Used as the market-price calibration proxy (section 5): price buckets are calibrated within CIs except < 0.20 (-0.063/sh).

**Split.** Chronological: train 655 windows (11-17 00:00Z to 11-19 06:30Z, 4,618 evals), test 438 windows (11-19 06:35Z to 11-20 20:55Z, 3,049 evals).

**Calibration on test (Brier / log loss).** raw q 0.1608 / 0.4893; market mid 0.1525 / 0.4633; Platt on logit q 0.1586 / 0.4826 (slope 1.28); Platt + time 0.1587 / 0.4832; blend logit(q_cal) = 0.039 - 0.073 logit(q) + 1.166 logit(mid): 0.1530 / 0.4647. The blend puts all weight on the market; the model adds nothing beyond the mid. Raw q on test is mildly *over*-confident in the tails here (0.302 -> hit 0.214; 0.105 -> 0.047), the opposite of the 12-window campaign.

**Rules on test** (COUNTERFACTUAL: fills assumed at bid, maker fee 0, no rewards; per window from a stylised 1+1 unit core pair, cap 3 units/side; value per contract; window-bootstrap 95% CI):

| rule | adds | qty | total | val/ct | CI | fav adds (val/ct) | underdog adds (val/ct) |
|---|---|---|---|---|---|---|---|
| a old raw-q edge | 1,421 | 1,032 | -9.98 | -0.0097 | [-0.030, +0.012] | 287 (-0.014) | 1,134 (-0.009), 852 below 0.35 |
| b f11bc46f guard | 336 | 232 | +0.26 | +0.0011 | [-0.051, +0.051] | 306 (-0.010) | 30 (+0.135) |
| c calibrated-EV, flat | 153 | 153 | -3.95 | -0.0258 | [-0.106, +0.042] | 151 (-0.020) | 2 (-0.435) |
| d calibrated-EV + 0.35 floor | identical to c | | | | | | |

Paired window-bootstrap CI of total difference: c - b [-13.96, +5.13]; b - a [-11.6, +31.9].

**Verdict.** Calibrated-EV does **not** beat the guard out of sample (worse point estimate; CI includes zero). Because the calibrated q is essentially the market mid, q_cal - bid - margin is rarely positive on an underdog: (c) takes only 2 underdog adds, both lost. The owner's point is correct in principle, but on this data no probability we can compute is better than the price, so there is no measurable cheap-underdog edge to buy. No rule here, including the guard, is shown profitable: every CI spans zero. No selection code was changed; `FLOOR_NO_UNDERDOG_HEAVY` remains the package value as loss reduction, not as a profit rule. The `--accum-selection` package now prints `L5_BTC5M_DYNAMIC_SIZING=OFF`.
