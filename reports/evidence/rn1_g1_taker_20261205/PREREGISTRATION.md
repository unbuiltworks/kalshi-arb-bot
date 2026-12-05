# RN1 G1 "selective taker acquisition of favourites": pre-registration

Written 2026-12-05 before any settlement or outcome of a tape market was fetched or
computed. Committed before the evaluator was run on outcomes. Research only: no orders,
no deploys, no Railway variable/config/service changes. Every figure this test produces is
**HYPOTHETICAL** (replayed against recorded public quotes). None of it is realized P&L.

## Question

RN1's taker buys at price ≥ 0.80 earned +5.5c/share at settlement (both halves). Its taker
buys below 0.80 lost, and its maker buys in the same band earned about +1c. So the edge is
the *selection*, not the band. G1 asks whether **our** pre-trade fair value can make that
selection on **our** venue (PMUS sports), after the real taker fee, displayed-depth
slippage and latency, holding to settlement.

## What the authors already knew (disclosure)

- The 28 Nov tape was the FIT set of `EDGE_TAKER_20261202.md` (the intl edge pays as a
  taker on 30 s round trips, +4.9c/contract SIMULATED). That is a short-horizon markout
  result on all prices, not a settlement-held favourite result. The 29 Nov tennis frames
  and the 2 Dec capture were used in the external-edge TEST.
- No settlement-held, favourite-only, fair-gated taker result on any of these tapes has
  been computed by this study or, as far as the repository shows, by anyone.
- The BTC5m calibration result (favourite-longshot bias +1.65c, absorbed by the taker
  fee) arrived during this work. It is context only and changed nothing below.

## Data (fixed)

Only tapes with BOTH a PMUS book with displayed sizes AND an intl quote recorded with its
own receive time. Loader: `scripts/rn1_g1/g1_data.py`.

| tag | tape | content |
|---|---|---|
| nov21 | `cross_venue_20261121_2218_0015_sizes` | US college football etc., PMUS 3 levels + sizes, intl top |
| nov28 | `cross_venue_20261128_1328_2255_depth` | CBB, CFB, NFL, AHL/NHL; PMUS 3 levels + sizes, intl top |
| nov29us | `cross_venue_20261129_1305-1605` (branch `data/l5-sports-evidence`) | US sports, same format |
| nov29tn | `tri_20261129T14/T15` (branch `dev/l5-rc1`) | tennis/esports, PMUS 3 levels, intl top, Kalshi |
| dec02 | `ee_20261202T18_2260` (branch `dev/l5-rc1`) | tennis/esports/CBB, PMUS 5 levels, intl 5 levels |

Excluded up front: the 21 Nov 20:27–22:17 tape (no displayed sizes), the 28 Nov `_slim`
file (duplicate samples, no levels), `ee_20261202T18.jsonl.gz` (corrupt gzip),
`ee_..._2062` (a prefix of `_2260`), and the 5 Dec `pmus-ws-evidence-recorder` tape
(PMUS only; it records no intl or other fair, by construction of
`src/pmus_ws_evidence_recorder.py`).

## Fair source (fixed)

- **Fair = the Polymarket international CLOB mid** for the PMUS YES outcome, the same
  source the engine's `intl_fair` / `intl_fair_band` and `PMUS_EDGE_TAKER` use. NO fair =
  1 − YES fair.
- **Genuinely pre-trade:** a reading is used only if its *receive* time `ti` is ≤ the
  decision time `t` (the PMUS sample time) and `t − ti ≤ 10 s` (the engine's
  `PMUS_EDGE_TAKER_MAX_AGE_S` default). The intl quote must be two-sided with spread
  ≤ 0.05 (`PMUS_EDGE_TAKER_MAX_SPREAD`).
- **Mapping guard (market level, outcome-blind):** a market is dropped if the median
  |intl mid − PMUS mid| over its fair-usable samples exceeds 0.10 (an inverted or
  mismatched token), or if it has fewer than 5 fair-usable samples.

## Rule (fixed)

At each PMUS sample `t` of an OPEN market with 0 < bid < ask < 1, for each side s ∈ {YES,
NO} (NO asks = 1 − YES bids, NO sizes = YES bid sizes):

1. best ask_s(t) ≥ **floor = 0.80**;
2. `edge = fair_s − VWAP_s(t, Q) − fee(VWAP, Q)/Q − 0.005 ≥ k`, where VWAP_s(t, Q) is
   the average price of buying Q shares through the displayed ask levels at t (if
   displayed depth < Q, Q is the displayed depth), and 0.005 is the latency/slippage
   allowance (the engine's `PMUS_EDGE_TAKER_SLIP`).

- **Primary k = 0.02.** Secondary k = 0.01 and k = 0.04. No other k is reported as a test.
- **Size per take Q = 10 shares** (primary). Capacity is reported separately at 1, 10, 50,
  100 and 250 shares.
- **One take per market at a time:** after a take, the same market cannot take again for
  60 s, and a market takes at most 10 times in total. If both sides qualify (impossible
  at floor 0.80 unless the book is crossed), YES is taken.

## Execution (fixed)

- **Latency:** the order executes against the first PMUS sample of the same market with
  time ≥ t + 1.0 s (at least one book update and about 1 s), and only if that sample is
  ≤ t + 15 s. Otherwise it is a miss (no fill, logged).
- **Order:** IOC limit BUY at the worst displayed level the decision-time VWAP needed.
  It fills whatever is displayed at ≤ that limit on the execution sample, up to Q. Partial
  fills keep their actual shares. Zero shares = miss.
- **Fee:** the actual PMUS API taker fee, `0.0695 × C × p × (1 − p)` per fill, banker's
  rounded to the cent (`src/pmus_fees.taker_fee_order`; docs.polymarket.us/fees, API flat
  rate from 2026-11-21). Each execution level is one fill. **No rebate of any kind**: our
  taker tier is Tier 1 (< $250k, 0%), our maker tier is Tier 1 (< $10M, none), and the
  promotional 70% API taker rebate is not counted. Sensitivity (reported, not the
  verdict): Θ = 0.095 (the only coefficient consistent with what the venue charged us on
  14–15 Nov) and Θ = 0.11 (app Tier 1).
- **Settlement:** the venue's public `settlementPx` (keyless GET
  `gateway.polymarket.us/v1/markets/{slug}/bbo`), fetched only after this file is
  committed. YES value = settlementPx, NO value = 1 − settlementPx. Markets without a
  settlement are excluded and counted.

## Outcome (fixed)

Per take: `settled value per share = settle_s − VWAP_exec − fee/shares`. The primary
statistic is the **share-weighted mean, in c/share**, over all takes. 95% CI: percentile
bootstrap over markets (2,000 resamples, seed 7). Markouts (mid at +30 s, +60 s, +300 s
minus the fill VWAP, gross of fee) are reported but do not enter the verdict.

## Controls (fixed)

- **C1, random favourite asks, same market mix.** For every rule take in market m,
  replace it with a uniformly random decision sample of the same market m at which some
  side's best ask is ≥ 0.80 (no fair condition), executed the same way at the same Q. 200
  draws (seed 11). Compare the rule mean to the distribution of the 200 control means.
  Also reported: the unconditional mean over every eligible ≥ 0.80 sample (1 take per
  market per 60 s, same cap).
- **C2, fair shuffled across markets.** Within each tape tag, assign each market the fair
  series of a different market (random derangement), read at the same wall-clock time
  with the same age and spread rules; run the full rule. 200 permutations (seed 13).
  Compare the rule mean to the distribution of the 200 permutation means (permutations
  with no take are dropped and counted).

## Splits (fixed)

- **Chronological halves:** takes split at the median take time.
- **Day / tape tag:** nov21, nov28, nov29us, nov29tn, dec02.
- **Sport family:** cbb, cfb, nfl, hockey, nba, tennis, tennis_doubles, esports, other.

## Pass rule (fixed; all must hold at primary k = 0.02, Q = 10, Θ = 0.0695)

1. The 95% CI of the primary statistic excludes 0 on the positive side.
2. Sign stability: the point estimate is > 0 in both chronological halves, and in every
   tape tag and every sport family with ≥ 20 takes and ≥ 5 markets.
3. Beats C1: the rule mean exceeds the 95th percentile of the 200 C1 means.
4. Beats C2: the rule mean exceeds the 95th percentile of the C2 permutation means.
5. At least 30 takes in at least 10 markets. Otherwise the verdict is **BLOCKED
   (insufficient sample)**, not PASS or FAIL.

**FAIL** = (5) holds and any of (1)–(4) fails. Secondary k and fee sensitivities are
reported and can only weaken, never rescue, the verdict.

## Frequency, capacity and capital (reported, not part of the verdict)

Takes per recorded market-hour and per tape-hour by sport; shares displayed at or below
the rule's limit at the execution sample; notional; holding time from take to the last
OPEN sample of the market on the tape (a lower bound to settlement); expected $/day =
(takes per live market-hour) × (assumed live market-hours per day, stated) × (mean $/take
at that size), with size capped by displayed depth, never scaled linearly beyond it.
