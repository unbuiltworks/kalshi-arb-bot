# Accumulation paradigms: reference traders vs our controller (2026-12-09, OFFLINE)

Research only. Nothing in `src/` changed; nothing deployed, armed or configured. The repo is public, so this directory
holds code and aggregates only: no wallet addresses, order ids or raw rows. Raw inputs stay in the session scratchpad
(`L5_PARADIGM_DATA`). Part 2 was pre-registered in `PREREGISTRATION.md` (commit 25099c92, pushed before any result).

Labels: reference-trader numbers are HISTORICAL observations of public wallets on Polymarket international. They are
not L5 P&L. Every "condition" or "pattern" below is an **inference from fills**, never the trader's rule. Replay numbers
are REPLAY/THEORETICAL. Only `ours_*` rows in Part 1 are settled own fills.

Files: `paths.py` → `paths_result.json` (Part 1), `paradigms.py` → `paradigms_result.json` (Part 2, pre-registered),
`posthoc_c.py` → `posthoc_c_result.json` (Part 2 post-hoc sensitivity, NOT pre-registered).

## Data and identity

| Trader | Market | Data | Period, markets | Identity status |
|---|---|---|---|---|
| Bosona, mo-money, Almach | BTC5m | scratchpad public activity (v2), from wallet-recon 901b3ac4 | 10-29..11-11, ~3.4-3.6k windows each | as in 901b3ac4 (Almach by profile-name match only). Three near-identical profiles, not independent |
| ply-pm0 | BTC5m | same | 3,791 windows | as in 901b3ac4 |
| Bonereaper | BTC5m | activity 11-17..11-20 (acquisition-quality aea85667), gamma outcomes | 1,104 windows | as in prior branches |
| **RN1** | **Sports** (all two-outcome conditions) | `analysis/l5/sports_wallets/rn1_activity_20261022_20261121.jsonl.gz` on `claude/runner-executor-verification-utzgrh` | buys 10-23 12:00Z..11-19 00:00Z; 31,443 conditions (5,285 outside window, 25 two-sided with no redeem dropped) | **VERIFIED 2026-12-09**: gamma `public-profile` for the address used in the repo returns name `RN1`, X handle `RN1polymarket`; `public-search?q=RN1` returns the same proxy wallet as the exact-name match. Matches repo notes (RN1_30D_FINDINGS, RN1_MARKOUT_RESULT). The earlier "no RN1 address found" was wrong: it was on a non-L5-named branch |
| Ours, Sports | PMUS sports | 233 settled fills, 71 markets (c02..c0x, counterfactual_20261202) | | own |
| Ours, BTC5m | PMUS BTC5m | exp40 rows C1630/C1845/C2105 | 36 windows | own |

Sports reference traders: RN1 is the only sports reference with a verified identity and full public history in the
repo. `breakthebank` activity (7 days) also exists on the same branch; it was not analysed here (not named by the owner,
identity not re-verified). Bosona-family, ply-pm0 and Bonereaper data here are BTC5m only.

Settlement winner: gamma outcome (BTC5m); RN1: the outcome of its REDEEM rows; one-sided conditions with no redeem are
taken as lost (inference, consistent with RN1_30D_FINDINGS, where redeems equal computed payouts).

Probability proxy for "expected" values (labelled source, not a mid):
- BTC5m wallets: last print strictly before the purchase on a pooled pseudo-tape of the five BTC5m wallets.
- RN1 and our Sports: the trader's own last print strictly before the purchase (no public mid series pulled).
- Our BTC5m: recorded book mid at decision.
These proxies are trade prices; expected values derived from them are rough and should be read as direction only.

## Part 1. How positions are built (descriptive)

### 1a. Whole-market economics (gross of rebates; usdc includes taker fee where charged)

| Trader | Markets | Fills/mkt med (p90) | Cost | Net | ROI | Net/mkt (SE) | Matched | Residual | Both-sided | Pair cost med |
|---|---|---|---|---|---|---|---|---|---|---|
| Bosona | 3,553 | 9 | $1.07M | +$26.0k | 2.4% | +7.32 (3.14) | +22.6k | +3.5k | 65% | 0.951 |
| mo-money | 3,419 | 9 | $1.01M | +$27.7k | 2.7% | +8.10 (3.14) | +20.0k | +7.8k | 63% | 0.958 |
| Almach | 3,385 | 8 | $1.01M | +$21.0k | 2.1% | +6.19 (3.21) | +19.5k | +1.4k | 63% | 0.954 |
| ply-pm0 | 3,791 | 40 | $1.64M | +$13.8k | 0.8% | +3.65 (2.37) | +110.4k | -96.5k | 99% | 0.950 |
| Bonereaper | 1,104 | 52 | $2.69M | **-$12.8k** | -0.5% | -11.6 (9.9) | -163.4k | +150.6k | 99.5% | 1.126 |
| RN1 (sports) | 31,443 | 3 | $56.9M | +$358k | 0.6% | +11.4 (10.1) | +810k | -452k | 44% | 0.987 |
| ours Sports | 71 | 2 | $129.5 | -$21.3 | -16% | -0.30 (0.12) | +4.8 | -26.2 | 66% | 0.961 |
| ours BTC5m | 36 | 2 | $2.56 | -$0.02 | -0.7% | -0.0005 | +0.11 | -0.13 | 86% | 0.960 |

(Bosona-family figures differ slightly from 901b3ac4 because 24 more windows resolved in `outcomes.json`.)

**Verified incentives** (public REBATE/REWARD rows; wallet-wide, not attributable to markets, kept separate):
Bosona maker $5,630 / taker $515 / reward $0.30; mo-money $5,237 / $464 / $0.20; Almach $5,146 / $508 / $0.31; ply-pm0
$7,060 / $3,869; Bonereaper maker $91 / **taker $13,458** (so Bonereaper's trading loss is about offset by taker
rebates; it is a taker-heavy profile); RN1 maker $128,696 / taker $65,018 / rewards $49,975 over the same 27 days
(RN1's rebates+rewards are about 68% of its trading net). Nothing equivalent is verified for our account.

### 1b. Inventory trajectories by fraction of market elapsed (mean across markets; decile 1..10)

BTC5m fraction = (t - window open)/300 s. Sports fraction = (t - first fill)/(first redeem or last fill - first fill):
the trader's own span, not game time (inference-grade).

| Trader | cumulative cost share at deciles 1 / 3 / 5 / 7 / 9 | share imbalance |qA-qB|/(qA+qB) at 1 / 3 / 5 / 7 / 10 | floor > 0 at 1 / 5 / 10 |
|---|---|---|---|
| Bosona | 0.13 / 0.35 / 0.57 / 0.78 / 0.96 | 0.33 / 0.55 / 0.62 / 0.62 / 0.55 | 0.01 / 0.08 / 0.20 |
| ply-pm0 | 0.15 / 0.37 / 0.58 / 0.78 / 0.97 | 0.70 / 0.43 / 0.30 / 0.22 / 0.18 | 0.05 / 0.21 / 0.35 |
| Bonereaper | 0.14 / 0.38 / 0.60 / 0.84 / 0.98 | 0.46 / 0.36 / 0.34 / 0.36 / 0.37 | 0.02 / 0.03 / 0.03 |
| RN1 | 0.65 / 0.78 / 0.86 / 0.92 / 0.95 | 0.93 / 0.87 / 0.83 / 0.81 / 0.79 | 0.01 / 0.03 / 0.05 |
| ours BTC5m | 0.55 / 0.98 / 0.98 / 1.00 / 1.00 | 0.39 / 0.17 / 0.17 / 0.14 / 0.14 | 0.44 / 0.83 / 0.86 |
| ours Sports | 0.63 / 0.65 / 0.70 / 0.72 / 0.75 | 0.95 / 0.92 / 0.88 / 0.84 / 0.38 | 0.04 / 0.07 / 0.55 |

Shapes (descriptive):
- **BTC5m references deploy capital roughly linearly across the whole window** (about 10% per decile). Ours deploys
  98% of capital by 30% of the window and then stops.
- Bosona-family **imbalance grows** through the first half and stays near 0.6; ply-pm0 opens imbalanced and
  converges toward balance (0.18); Bonereaper holds ~0.35 throughout. Ours goes to ~0.15 and freezes.
- Only 20% (Bosona) / 35% (ply-pm0) / 3% (Bonereaper) of reference windows END with a positive floor. Ours reaches a
  positive floor in 86% of BTC5m windows. **The references are not floor-maximisers**; we are.
- RN1 sports: most capital in the first purchases (median 3 fills), imbalance stays near 0.8, positive floor in 5% of
  conditions. RN1 is mostly a one-sided or loosely-paired maker; its pairs (44% of conditions) are formed slowly
  (median 24 min, RN1_30D_FINDINGS).

### 1c. STOP at the first positive floor vs CONTINUE (counterfactual truncation of the actual paths)

| Trader | Markets reaching floor > 0 | of those, kept buying | Adds after (median) | Cost after / total | CONTINUE - STOP per market (SE) | All markets: CONTINUE vs STOP |
|---|---|---|---|---|---|---|
| Bosona | 986 (28%) | 80% | 4 | 40% | +2.79 (4.00) | +$26.0k vs +$23.3k |
| mo-money | 901 | 78% | 4 | 41% | +2.96 (3.79) | +$27.7k vs +$25.0k |
| Almach | 879 | 77% | 4 | 38% | +4.22 (3.79) | +$21.0k vs +$17.3k |
| ply-pm0 | 2,564 (68%) | 99% | 32 | 73% | +4.24 (2.76) | +$13.8k vs +$3.0k |
| Bonereaper | 244 (22%) | 99% | 33 | 78% | +5.49 (18.8) | -$12.8k vs -$14.2k |
| RN1 | 2,757 (9%) | 81% | 4 | 53% | -5.15 (47.9) | +$358k vs +$372k |
| ours Sports | 43 | 21% | 0 | 19% | +0.009 (0.026) | -$21.3 vs -$21.7 |
| ours BTC5m | 31 | 0% | 0 | 0% | 0 | identical |

Reading: every profitable reference keeps buying after its first positive floor in about 80-99% of such markets, and
spends 40-78% of those markets' capital after it. Continuing **added** settled profit for all five BTC5m wallets,
but in no case by more than 1.6 SE per market. For RN1 continuing was slightly worse (well inside noise). So the
public data says **repeated accumulation after a profitable pair is normal behaviour for these traders, and its
marginal settled value is not distinguishable from zero** at the per-market level.

### 1d. What the post-positive-floor purchases look like (inference, not rules)

Bosona (7,420 purchases after first positive floor; mo-money and Almach are similar):

| Condition | Share of purchases | Settled marginal | Expected marginal (proxy) | Floor effect |
|---|---|---|---|---|
| all | 7,420 / $127k | +$2,751 | +$2,090 | -$12.3k (39% raised the floor) |
| heavy side (extend) | 56% / $51k, VWAP 0.29 | +$2,664 | +$1,157 | always lowers floor |
| light side (complete) | 44% / $74k, VWAP 0.42 | -$320 | +$868 | raised floor 89% |
| price < 10c | 3,358 fills, $5.5k | -$1,031 | +$3,476 (proxy is stale) | +$35k |
| price >= 0.9 | 487 fills, $61k | +$1,075 | -$698 | -$25.8k |
| time remaining 25-75% of window | 4,506 | +$2,582 | +$1,451 | |
| time remaining < 10% | 549 | -$291 | -$177 | |
| bought side fell over prior 60 s | 5,052, VWAP 0.15 | +$481 | +$1,876 | +$32k |
| bought side rose over prior 60 s | 1,497, VWAP 0.79 | +$1,079 | +$218 | -$36k |

Observable pattern (inference): after a positive floor these wallets keep buying **both cheap tails on the falling side
and expensive favourites on the rising side**, mostly in the middle of the window, at imbalance under 0.3, and they
accept a lower floor to do it (net floor effect negative). Spread and depth are not in public activity rows, so no
spread/depth condition can be described.

ply-pm0 (115,010 post-floor purchases, $899k): roughly half light/half heavy; settled +$10.9k; floor change about 0.
Bonereaper: heavy-side adds at VWAP 0.72 (+$5.2k settled), light-side -$3.8k. RN1: heavy-side adds -$174k settled,
light-side (completing) +$178k settled. RN1 sports is the one case where post-floor **extending lost** and completing
won, the opposite of the BTC5m wallets.

### 1e. Every non-first purchase, split by floor effect (marginal contribution given the final outcome)

| Trader | Adds | Floor-raising adds: settled / expected | Floor-lowering adds: settled / expected |
|---|---|---|---|
| Bosona | 41,408 | -$6,495 / -$2,878 | **+$14,591** / +$1,501 |
| mo-money | 36,774 | -$1,183 / -$93 | **+$25,220** / +$2,151 |
| Almach | 35,487 | -$3,776 / +$549 | **+$19,388** / -$465 |
| ply-pm0 | 198,370 | +$3,153 / +$60,817 | +$9,967 / +$64,755 |
| Bonereaper | 59,504 | -$12,674 / -$28,077 | +$294 / -$60,996 |
| RN1 | 206,632 | -$40,393 / +$391,536 | +$290,907 / +$337,302 |
| ours Sports | 162 | -$1.22 / +$3.98 | -$14.99 / +$1.87 |
| ours BTC5m | 31 | +$0.44 / +$0.01 | none |

This is the central descriptive finding. **For every profitable reference, the adds that lowered the settlement
floor carried the settled profit, and the floor-raising (completion) adds were about zero or negative.** That is the
same direction as Sports audit a36fa9ac (B_fix raised the floor and lost more). Our own floor-lowering adds in Sports
lost (-$15 on $33). Caveat: these adds are not independent bets; extensions on the side that later wins are
partly the matched set of the opposite completion, and outcome-conditioned splits are noisy (BTC5m wallet net per
market is only ~2.3 SE from zero).

### 1f. Capital

Capital-seconds per market (cost x seconds held to window end / redeem): Bosona ~50k $·s per window ($180 median
cost); ply-pm0 62k; Bonereaper 413k; RN1 12.8M $·s per condition (long holding to redeem); ours BTC5m 19 $·s, ours
Sports 3.6k $·s. References run 4-6 orders of magnitude more capital-time per market than we do.

## Part 1 answer: is our approach fundamentally different?

Yes, in four observable ways (all inference from fills):
1. **Objective.** We drive to a positive floor (86% of BTC5m windows) and stop. The references end with a positive
   floor in only 3-35% of markets and keep buying after reaching one.
2. **Time profile.** We deploy almost all capital in the first ~30% of the window; BTC5m references deploy linearly
   across the full window, RN1 front-loads but keeps adding over a long span.
3. **Inventory shape.** References run persistent imbalance (0.35-0.8 share imbalance) and buy both cheap tails and
   expensive favourites; we hold near-balanced one clip pairs.
4. **Scale and incentives.** References operate at $10^2-10^3 per market with verified rebates that are a large
   share of net (RN1: rebates+rewards ≈ 68% of trading net; Bonereaper: taker rebates ≈ its whole trading loss).
   We have no verified rebate for our account.
What the data does **not** show: that continuing after a positive floor has positive marginal EV (it is within 1-2 SE
of zero for each trader), or that any of these traders has directional skill in the residual (Bosona's heavy side
wins 44%; RN1 residual -$452k).

## Part 2. Paradigm replay (Sports primary; pre-registered)

Sports PMUS recorder tapes, TRAIN = 21 Nov (65 markets), HOLDOUT = 28 Nov (84 markets). Clip 5, maker only, at the
best bid, 3 s latency, displayed-size cap, fee 0, rewards 0. Net per **available** market; floor and nonneg share
over traded markets; markouts per share vs our price (mid after h seconds minus price). USD.

**Pre-registered fit:** `a` (60 s post-fill adverse drift on TRAIN B fills) came out **0.0**. A trade-through fill's
adverse selection is already in the mid at the fill moment, not in the following 60 s. With `a = 0` every at-bid
quote has expected edge = half a spread > 0 at decision time, so **C and D degenerated exactly to B** (identical
numbers). That is a finding in itself: an EV test that uses the pre-fill mid cannot discriminate maker adds, which is
the same trap ceaf729b found for BTC5m.

HOLDOUT (28 Nov), strict / optimistic:

| Paradigm | Traded | Fills | Net / avail. market (SE) | Expected at fill / mkt | Matched | Residual | Floor mean (nonneg share) | Capital $·s / mkt | Markout 30 s / 300 s | Worst / p5 market |
|---|---|---|---|---|---|---|---|---|---|---|
| A open-and-complete | 78 / 82 | 152 / 153 | **-0.174 (0.104) / -0.184 (0.104)** | -0.199 / -0.116 | +14.0 / +12.9 | -28.6 / -28.3 | -0.32 (77%) / -0.37 (74%) | 22.5k / 24.8k | -0.026 / -0.025 | -4.45 / -2.28 |
| B continuous two-sided (= C = D pre-registered) | 78 / 82 | 570 / 598 | -1.230 (0.319) / -0.955 (0.364) | -0.783 / -0.541 | -14.8 / +7.3 | -88.5 / -87.5 | -2.54 (10%) / -2.21 (12%) | 89.0k / 95.4k | -0.024 / -0.028 | -6.05 / -4.80 |
| B-STOP (= C-STOP = D-STOP) | 78 / 82 | 543 / 568 | -1.233 / -0.996 | -0.739 / -0.493 | -18.4 / +4.1 | -85.2 / -87.8 | -2.42 (17%) / -1.89 (22%) | 87.4k / 92.2k | -0.024 / -0.028 | -6.05 / -4.80 |

TRAIN (21 Nov) for reference: A -0.159 / -0.110; B -0.253 / +0.170; B-STOP -0.197 / +0.259.

**Pre-registered decision: no candidate.** No paradigm beats A on HOLDOUT under both fill models. CONTINUE does not
beat STOP (B vs B-STOP: -1.230 vs -1.233 strict, -0.955 vs -0.996 optimistic; the difference is noise). Continuous
two-sided accumulation is 5-7x worse than A on holdout because its residual is adversely selected (-$88 vs -$29) and
it uses ~4x the capital-time.

**Post-hoc sensitivity (NOT pre-registered; hypothesis only).** With `a` = TRAIN mean (price - mid at fill) = 0.037:

| HOLDOUT, strict / optimistic | Net / mkt | Expected / mkt | Matched | Residual | Floor nonneg | Worst |
|---|---|---|---|---|---|---|
| C (EV-gated) | -0.142 / -0.067 | -0.157 / -0.162 | +2.8 / +4.4 | -14.8 / -10.0 | 40% / 45% | -4.15 / -3.30 |
| C-STOP | -0.092 / -0.036 | -0.097 / -0.101 | +3.1 / +3.3 | -10.8 / -6.3 | 50% / 60% | -3.40 / -3.30 |
| D (C + directional, floor >= -$2) | -0.446 / -0.351 | -0.598 / -0.548 | +36.4 / +43.4 | -73.9 / -72.9 | 13% / 11% | -4.15 / -3.20 |
| D-STOP | -0.143 / -0.163 | -0.266 / -0.206 | +10.8 / +12.4 | -22.7 / -26.0 | 66% / 69% | -2.68 / -2.68 |

C-post-hoc trades only 20 of 84 markets, every row is still negative, and its improvement over A (+0.08 / +0.15 per
market) is inside one SE (~0.09). The selective-directional arm D is clearly worse than C. Nothing here is a candidate.

**BTC5m (experimental, no new replay; existing results mapped to A-D):**

| Paradigm | Source | Result |
|---|---|---|
| A | LIVE_SIM (4345c4b5), 36 live windows, parity 35/35 | -0.0270 total, matched +0.1025, residual -0.1295 |
| A | baseline arm (ceaf729b), 58 tape windows, strict / optimistic | +0.136 / +0.137 |
| B | arm d "both bids at every step" (ceaf729b) | +0.008 strict / +0.764 calibrated; sign flips with fill model; residual -1.33 / -0.78 |
| C | arm S "payoff-vector floor-raising" (ceaf729b), calibrated model | +0.009; loses to an equal-volume naive arm (+0.359 ± 0.325) |
| D | not run: no fair value beats the book mid (Brier 0.2007 vs 0.1871, ceaf729b), so no directional signal exists to bound | - |
| STOP vs CONTINUE | arm a2 "baseline + naive repeat" (ceaf729b) | -0.400 / +0.063 vs baseline +0.136; continuing loses under strict fills |

## Part 3. Questions the existing data cannot answer

| # | Question | Exact data needed | Pending collection that answers it | Sample for power | Decision it informs |
|---|---|---|---|---|---|
| Q1 | Does repeated accumulation after a positive floor have positive marginal EV **at our fill quality**? | Our own maker fills placed after a positive floor, with pre-placement book (bid/ask/depth), fill/no-fill, post-fill mid at 5/30/300 s, settlement | Sports shadow 78a8e346 (records the decision and the counterfactual add); exp40 BTC5m campaigns (live at-bid orders) | Marginal value per add has SD ≈ 0.45 $/share (reference data); to detect +0.02 $/share at 80% power, ~4,000 add-fills; ~1,000 for +0.04 | Whether the controller may CONTINUE after Win-Win (owner question) or should keep STOP |
| Q2 | What is our true at-price (queue) fill probability for a resting bid, and how adverse are those fills? | Resting at-bid non-reject orders with an at-price print and no trade-through, their fills and post-fill drift | Recorder cap 8e34412e (L2 + trade prints at full rate); exp40 campaigns | ≥ 40 such orders for ±0.15 on the probability (ceaf729b); ≥ 200 for the adverse-drift estimate ±0.01 | Which replay fill bound (strict vs optimistic) is valid; B/C signs flip on it |
| Q3 | Is adverse selection on our Sports maker fills ≈ 0.037/share (post-hoc C's `a`) out of sample? | Our Sports fills with mid at fill and at +30/+300 s | Sports shadow 78a8e346 (shadow fills against recorded books) plus the next recorder tapes | ~300 fills for ±0.005 | Whether an EV gate with a measured adverse allowance (post-hoc C) is worth pre-registering |
| Q4 | Do references' floor-lowering (extend) adds earn because of timing/price state, or only because the side later won? Needs the book at each fill. | Reference fill times joined to the public order-book / price history (clob prices-history 1-min, `/v2/trades` tape) | Not pending; requires a public tape pull for a sample of reference markets (BTC5m: recorder tapes of the same windows; Sports: RN1 markout pull already partially done) | ~2,000 BTC5m windows with tape | Whether an "extend on rising favourite / falling tail" state is a hypothesis worth testing at all |
| Q5 | Are rebates/rewards available to our account at a size that changes the sign? | Credited rebate/reward rows for our PMUS account, by market | Sports shadow does not answer it; only live maker volume does (owner approval) | One full reward epoch of maker volume in qualifying markets | Whether continuous maker accumulation (B) can be economic net of rewards; currently unverified, counted 0 |
| Q6 | Does deploying capital across the whole market (linear profile) rather than in the first 30% change our completion/strand rate? | Our completion and strand outcomes by time of opening, with books | Sports shadow 78a8e346 (all-day markets), BTC5m exp40 | ~150 openings per time-tercile for a 10-pp strand-rate difference | Time profile of the controller (PATIENCE before FREQUENCY) |

## Recommendation

- **No controller change.** Keep the existing open-and-complete controller (A) as the baseline. None of B, C, D and no
  STOP/CONTINUE variant passes the pre-registered holdout rule on Sports, and BTC5m prior arms point the same way.
- The approach **is** fundamentally different from the references: they are capital-heavy, persistently imbalanced,
  whole-window accumulators whose net is small relative to cost (0.6-2.7% ROI), with large verified rebates for RN1
  and Bonereaper. Their profit is not explained by floor maximisation; the floor-raising adds were ~zero or negative
  for every profitable reference, as in our a36fa9ac audit.
- Copying "keep accumulating after Win-Win" is **not supported** at our fill quality: in our replay it doubled to
  sextupled losses, and in the reference data its marginal value is within noise.
- Next step is measurement, not a new rule: answer Q1-Q3 from the pending Sports shadow (78a8e346) and the recorder
  cap (8e34412e) first; only then pre-register a single EV-gated (post-hoc C-STOP) hypothesis for new data.
