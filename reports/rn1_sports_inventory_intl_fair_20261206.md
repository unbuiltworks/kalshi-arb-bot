# RN1 sports inventory x international fair value: maker acquisition, two-sided growth, rewards, selective taker (6 Dec 2026)

**Status.** Research only. No orders, previews, credentials, Railway reads or changes, deploys or PRs. Network: keyless public GETs
(PMUS gateway book/bbo/incentives, intl CLOB book, gamma) at <= 1.8 req/s. **No code change was made to the controller**: no
rule passed its pre-registered held-out test, so no worktree, bundle or disarmed package was produced (rule of the task).

**Labels.** Every trading figure is **SIMULATED**: 1-share hypothetical orders replayed on recorded public books, maker fills under the
BACK queue model (`scripts/intl_lead/il_sim.buy_fill`), held to the public `settlementPx`. Markouts are not P&L. Rewards are **MODELED
upper bounds**, never credited. Nothing here is realized. Risk reduction is never counted as profit. c = cents per share; CIs are 90%,
game (market) cluster bootstrap.

Pre-registration: `reports/evidence/rn1_inventory_20261206/PREREGISTRATION.md` + `.sha256` (commit `cb26988a0`, frozen before any
held-out outcome; scripts hashed and verified `OK` before the run). Evidence and re-run commands: `reports/evidence/rn1_inventory_20261206/README.md`.

## Answer first

| Q | Verdict (held-out) | Key numbers |
|---|---|---|
| 1. Intl fair for MAKER acquisition | **No rule passes.** HO-A (primary, 6.9 market-h): every intl arm **BLOCKED** (2-8 fills). HO-B (23.4 market-h, through-only): CUR_D0, CUR_D1, M2_1 **FAIL** PASS-PROFIT; IMP arms BLOCKED. | Intl conditioning reliably **reduces** short-horizon adverse selection (design: +0.7 to +1.3c at 5-30 s vs no-intl and vs same-volume random gates) but **no arm is positive at 30 s or at settlement**, design or held-out. |
| Mechanism (BTC5m check) | **Replicates on sports.** | Touch fills are price-through: PT share 0.987 design, 0.985 HO-A. Unlike BTC5m, the intl feed **does** warn: 71% (design) / 64% (HO-A) of no-intl fills had intl >= 1 tick below our bid 2 s before the fill; those mark out -3.1c / -5.0c at 30 s. The un-warned remainder is still negative (-0.8c / -0.4c). |
| 2. Two-sided accumulation / win-win | **FAIL on design, BLOCKED held-out.** | Pair value grows with the unpaired allowance but residual loss grows faster (u1/u2/u4: pair +$7.3/+$20.5/+$46.3 vs residual -$32.6/-$58.9/-$98.1). Equal-capital: -3.6% to -9.7% per $ deployed in every arm; intl gating does **not** improve $/$. |
| 3. Liquidity rewards | **Not admissible.** | Source-confirmed programmes on the held-out slate: pools $12-30 per live period, targetSize 4.5k-103k. 1-share reward upper bound **$0.001-0.047 per resting hour** vs SIMULATED trading **-$0.02 to -$0.35 per resting hour**. A reward never rescues a negative trade edge. |
| 4. Selective taker completion | **FAIL on design, BLOCKED held-out (0 events).** | Taker completions when intl says the light side is cheap by >= 3c net of fee (theta 0.0695): mo30 **+4.9c [+3.7, +6.1]**, settled **-7.8c [-18.8, +2.9]**. The value is the 30 s lead, which the existing edge-taker already monetises with its exit; holding the leg as a completion gives it up. |

**Bottom line for the RN1/Bonereaper sports lane:** the intl feed is a good *avoidance* signal and the existing guard/edge gate already
uses it; it does not make resting acquisition profitable at our size. Profitable win-win growth, replenishment or asymmetric inventory
cannot be built on acquisition fills that are negative before the pair is formed. The maker lane stays locked; the edge-taker remains
the only positive-expectancy use of the intl feed (separately authorised; untouched here).

## 1. Data and method

- **DESIGN** (all choices): the five paired intl+PMUS tapes (nov21, nov28, nov29us, nov29tn, dec02): 198 markets, 328 market-h, 3 s.
- **HO-A** (primary held-out): new keyless forward recorder (`scripts/rn1_inventory/fwd_recorder.py`), 6 Dec 04:09Z to the frozen cut
  **07:30Z**, up to 6 live mapped moneylines at ~6.5 s (PMUS top-5 + cumulative volume; intl top-5). 10 markets; 8 passed the fair-coverage
  guard (3 cbb, 3 cfb, 1 nba, 1 nhl), **6.89 market-h** -- the Saturday slate thinned to 1-2 live markets after 05:30Z.
- **HO-B** (secondary): edge-taker prospective CBB sample (5 Dec 23:00Z-02:00Z; 33 markets, 23.4 market-h); never used for maker work.
  Top of book only, no volume: only fills where the ask reaches our bid are credited ("through-only").
- Simulator (`scripts/rn1_inventory/inv_sim.py`): one resting 1-share bid per side; 60 s replenish cooldown; band 0.20-0.92; reprice when
  the touch moves above us; 1 s place / 2 s cancel latency. PT = the level we rested at was consumed (or the ask crossed); Q = it survived.
- Arms: `NOINTL_D0` (touch, no intl); `CUR_D0/D1` = the d40c7ebc1 RN1 path with the intl guard (settled 10 s band, P <= fair_lo - 1c and
  <= fair - 1 tick, pulled when it fails); `M2_1_D0` (P <= fair - 2c, pull at fair - 1c); `IMP_M1_0/M2_1` (form a new level one tick inside the
  spread when fair >= P + 1c/2c). Same-volume random controls: no intl input, place probability bisected to the arm's filled shares, same
  pull hazard, 8 reps. Equal-capital: $ per $ deployed.

## 2. Q1 maker acquisition (BACK queue, c/share [90% CI])

| Arm | Design fills (mkts) | PT | mo5 | mo30 | mo300 | Settled | $/$ | Beats random (mo30/mo300/settled, of 8) |
|---|---|---|---|---|---|---|---|---|
| NOINTL_D0 | 4,750 (154) | 0.99 | -2.55 | **-2.50 [-2.65, -2.34]** | -2.61 | **-3.36 [-4.61, -2.23]** | -5.9% | -- |
| CUR_D0 | 177 (76) | 0.98 | -1.39 | -1.84 [-2.47, -1.20] | -3.00 | -2.07 [-8.77, +4.72] | -3.8% | 8 / 6 / 5 |
| CUR_D1 | 205 (85) | 1.00 | -2.11 | -2.37 [-2.99, -1.76] | -2.35 | -4.04 [-9.64, +1.47] | -7.4% | -- |
| M2_1_D0 | 138 (62) | 1.00 | -2.18 | -2.04 [-3.00, -1.10] | -1.74 [-3.46, +0.06] | -0.74 [-7.38, +6.09] | -1.4% | 6 / 8 / 8 |
| IMP_M1_0 | 246 (85) | 0.83 | -1.11 | -1.26 [-1.93, -0.68] | -0.65 [-1.80, +0.47] | -1.38 [-6.03, +2.97] | -2.5% | 8 / 8 / 7 |
| IMP_M2_1 | 79 (40) | 0.84 | -1.44 | -1.03 [-2.51, +0.28] | +2.74 [+0.95, +4.73] | -3.17 [-11.4, +4.5] | -6.2% | 8 / 8 / 1 |

Held-out (pre-registered rules; PASS-PROFIT needs settled and mo300 CI lower bounds > 0, both halves positive, >= 30 fills in >= 8 markets):

| Arm | HO-A fills (mkts): mo30 / mo300 / settled | Verdict | HO-B (through-only) fills (mkts): mo30 / mo300 / settled | Verdict |
|---|---|---|---|---|
| NOINTL_D0 | 195 (6): -3.33 [-4.21, -1.70] / -2.05 [-3.50, -0.11] / +2.13 [+0.01, +5.45] | reference | 544 (28): -3.71 [-4.37, -3.15] / -3.12 / -5.84 [-9.38, -2.11] | reference |
| CUR_D0 | 8 (3): -1.75 / +1.00 / +7.25 | BLOCKED | 35 (20): -2.75 [-4.39, -1.05] / -0.11 [-4.55, +5.20] / +4.89 [-9.75, +20.5] | FAIL |
| CUR_D1 | 7 (2) | BLOCKED | 33 (19): -2.05 / -3.97 [-7.89, -0.04] / +3.42 | FAIL |
| M2_1_D0 | 5 (3) | BLOCKED | 39 (16): **-6.71 [-10.7, -3.5]** / +0.80 / -4.31 | FAIL |
| IMP_M1_0 | 5 (2) | BLOCKED | 24 (11): -8.96 / +5.02 / -2.33 | BLOCKED |
| IMP_M2_1 | 2 (1) | BLOCKED | 9 (7) | BLOCKED |

HO-A's positive no-intl settled value (+2.1c) rests on 6 markets and coexists with -3.3c at 30 s; it is settlement luck, not edge.
PASS-AS (adverse-selection reduction) is BLOCKED on HO-A for every arm (sample); on design CUR/M2_1/IMP do beat random gates at 30-300 s.
FRONT (optimistic queue upper bound, design): best M3_2 mo300 +2.18 [+0.53, +3.88] but settled +0.90 [-5.6, +7.1]; never a pass basis.

**Why intl cannot rescue resting bids (mechanism, `mechanism_*.json`).** At the touch behind a queue, ~99% of fills are price-through.
The intl mid usually moves first: a guard that reacts within 2-5 s avoids 58-71% of fills, exactly the worst ones (-3.1c design, -5.0c HO-A
at 30 s). What it cannot avoid is the remainder (-0.8c / -0.4c at 30 s, -3.8c design settled) plus the fill-rate collapse (CUR fills 0.54
per market-h vs 14.5 untouched). This is the BTC5m price-through finding with one difference: in sports the warning exists, so the guard
works as risk control -- and is already in the deployed path (`PMUS_TWO_SIDED_INTL_GUARD`, `PMUS_RN1_EDGE_GATE`).

## 3. Q2 two-sided accumulation, replenishment, asymmetry (design; HO-A BLOCKED, <= 6 markets traded)

`inv_q2.py`: OPEN/EXTEND under a gate, patient COMPLETE at <= PAIR_CAP - avg(heavy), u = max unpaired shares, cd = replenish cooldown.

| Arm | Pairs | Avg pair cost | Pair $ | Residual $ | Total $ | $/$ deployed | $/market-h [CI] |
|---|---|---|---|---|---|---|---|
| NOINTL pc.97 u1 cd60 | 426 | 0.983 | +7.34 | -32.60 | -25.26 | -5.3% | -0.077 [-0.099, -0.055] |
| NOINTL pc.97 u2 cd60 | 674 | 0.970 | +20.45 | -58.85 | -38.40 | -5.1% | -0.117 [-0.161, -0.074] |
| NOINTL pc.97 u4 cd60 | 938 | 0.951 | +46.25 | -98.05 | -51.80 | -4.8% | -0.158 [-0.240, -0.074] |
| CUR pc.97 u2 cd60 | 102 | 0.955 | +4.62 | -11.62 | -7.01 | -5.9% | -0.021 [-0.042, -0.004] |
| CUR pc.96 u1 cd60 (best) | 87 | 0.957 | +3.71 | -7.13 | -3.42 | -3.6% | -0.010 [-0.022, +0.000] |
| M3_2 pc.96 u2 cd300 | 51 | 0.942 | +2.95 | -6.22 | -3.27 | -5.5% | -0.010 [-0.022, +0.000] |

- **Win-win growth:** locked pair value is real (3-5c per pair) but the unpaired tail loses ~29c per end-of-market unpaired share
  (NOINTL u2); about 10 pairs are needed per stranded share and the tapes never get there. Widening asymmetry (u) adds pairs sub-linearly
  and residual linearly. Tighter pair cap (0.96) and u1 are least bad; none is positive (all 54 design configs negative in both halves).
- **Replenishment:** 300 s vs 60 s cooldown cuts fills and losses roughly proportionally; per $ deployed unchanged. Re-bidding one tick
  back (D1) is worse than the touch (Q1).
- **Asymmetry vs time remaining / intl confidence:** the tapes have no game clock, so time-remaining bounds were not testable; the
  settled-band (confidence) requirement is the CUR gate and does not improve $/$. Existing evidence (RN1: <30 min to close -3.9c) supports
  the already-implemented late cutoff.

## 4. Q3 rewards (`heldout/q3_rewards_ub.json`, programme rows `incentives_fwd_1796530682.json`)

Active live programmes: NBA $30, DF 0.3, target 90,000; CFB t1 $30/103,000; t2 $15/86,000; t3 $12/4,500. A 1-share touch bid scores
1/(1 + others' discounted size): share upper bound 0.00008-0.004, reward **<= $0.001-0.047 per resting hour**. Design SIMULATED trading
per resting hour: NOINTL -$0.35, CUR -$0.043, M2_1 -$0.023. Even the upper bound does not offset the loss and, by rule, could not
admit a negative-edge trade. Consistent with the earlier reward reports ($0 credited since 26 Nov).

## 5. Q4 selective taker (`design/q4_taker_completion_design.json`)

Rule tested: with a residual held, buy the deficit IOC when intl fair(light) - ask - fee/share >= 2-3c and avg(heavy) + ask + fee < 1.
Design: 111-154 events; 30 s markout net of fee **+3.8 to +4.9c**, settled **-7.8 to -8.4c** (CIs span 0); arm totals unchanged or worse
(-38.8 / -39.5 vs -38.4). HO-A had 0 events (BLOCKED). **Integration conclusion (no duplication):** when the intl lead says the light side
is cheap, the edge-taker's own round trip (entry + 30 s/dynamic exit, replay +2.6 to +6.7c) captures it; converting that entry into a held
completion trades a measured short-horizon edge for settlement variance with a negative central estimate. No change to the edge-taker.

## 6. What this means for development (no code delivered)

- No PASS-PROFIT -> no default-off option, worktree, bundle or package (pre-registered rule). PASS-AS was not reached on held-out data.
- The deployed RN1 path already contains the intl measures that help (guard pull, edge-gate allowance, settled band). Margins beyond 1c
  are env-expressible (`PMUS_RN1_ADVERSE_TICKS`, `PMUS_TWO_SIDED_INTL_GUARD_MARGIN_TICKS`) and are **not** recommended: on design they cut
  fills further without making them positive.
- The remaining lever is fill class, not price: Q fills (level survived) are the only non-negative class (design FRONT Q fills +0.6c at
  30 s), and they need real queue priority or size -- the RN1 report's proposal 1 (needs sports book deltas; owner decision).
- Stage-B replication (cut 7 Dec 03:00Z, same frozen commands) can firm up HO-A; nothing above suggests it will reverse the sign.

## 7. Limits and deviations

- HO-A is small (6.9 market-h, Saturday late slate); every intl arm is BLOCKED there. HO-B has no volume (through-only, biased toward PT).
- **Deviation:** the pre-registered HO-B command glob `seg*` also matched `segNN.log` files and crashed after HO-A was computed but before
  anything was written or viewed; it was re-run once with `seg??` (directories only). No rule, arm or threshold changed.
- The evaluator also printed PASS/FAIL labels for HO-B; per the pre-registration HO-B cannot produce a PASS alone.
- BACK queue joins at the back of the displayed size and has no print tape (volume inferred from cumulative shares). Recorder cadence 6.5 s
  vs design 3 s. No game clock on design tapes. 1-share clips; nothing about size scaling.
