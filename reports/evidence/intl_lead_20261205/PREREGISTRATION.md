# Intl-lead short-duration round trips on PMUS: pre-registration (2026-12-05)

Written and committed **before** any round-trip, maker-fill or filter outcome of this study was
computed. Research only: no orders, no deploys, no Railway variable/config/service change, no
credentials. Every figure the study produces is **HYPOTHETICAL tape replay** against recorded public
quotes. None of it is realized P&L.

## Question

RN1 G1 (`reports/rn1_g1_selective_taker_20261205.md`) found that the Polymarket international CLOB
mid leads the PMUS price: favourite taker entries marked out +4.3c/share at 30 s and +3.7c at 300 s
(mid-based, gross of fee), yet settled −3.98c. A markout is not realizable profit. This study asks
whether the lead pays as a **short-duration trade with an actual exit**, under five execution
modes, after taker fees on every taker leg, depth, latency, queue position, partial and failed
fills; and whether it improves **maker acquisition** as a filter.

## What the authors already knew (disclosure)

- `EXTERNAL_EDGE_SIGNAL_20261202.md` (branch `analysis/l5-external-edge-signal`): FIT on the
  28–29 Nov tapes, TEST on the 2 Dec capture. Lead slope ≈ 0.87 at 30 s; taker in / taker out at
  30 s, threshold 3c (US) / 2c (tennis): +2.9c/ct [+2.6, +3.2] net of both fees, about $0.19 per
  market-hour at ≤ $1 per trade; maker at the touch with E ≥ 4c: +2.4c/ct but $0.04/h; maker 1 tick
  behind negative; reward-led touch fills with the fair against by ≥ 1c: mk30 −2.3c vs +0.75c in
  favour. TEST had 5 taker trades.
- `EDGE_TAKER_20261202.md` (branch `dev/l5-edge-taker`): the engine rule (`PMUS_EDGE_TAKER`) replayed
  on 28 Nov (FIT) and 29 Nov tennis: +4.9c/ct, 29 s mean hold, next-sample execution at the
  displayed touch, queue ignored. Never authorized, never run live.
- G1 itself (same five tapes, same fair rule): favourites ≥ 0.80 only, hold to settlement; and its
  markouts. G1 fetched `settlements.json`; settlement prices are therefore already known to the
  repository, but no round trip, maker fill or filter outcome on these tapes has been computed by
  this study.
- Consequence: the 28 Nov tape (most of H1 below) was the FIT set of earlier work, and 29 Nov / 2 Dec
  were used in its TEST. No split of these five tapes is fully unseen. The only genuinely unseen
  paired data is the `l5-recorder` volume (29 Nov–5 Dec), which is **pending** owner access; it is
  the confirmatory set (section "Recorder data").
- Measured latencies elsewhere in the repo: sports place ≈ 1 s, cancel up to 5 s
  (`pmus_sports_guard_transfer_20261205.md`); venue cancel ≈ 0.2 s (BTC5m); the sports engine loop
  `PMUS_TWO_SIDED_LOOP_S` = 5 s.

## Data (fixed)

The five paired tapes of G1 (loader `scripts/intl_lead/il_data.py`, which reuses
`scripts/rn1_g1/g1_data.py` and keeps venue state and cumulative `sharesTraded`):

| tag | content | PMUS cadence (median) |
|---|---|---|
| nov21 | CFB/hockey, PMUS 3 levels + sizes, intl top | 3.0 s |
| nov28 | CBB/CFB/NFL/AHL/NHL, same | 3.0 s |
| nov29us | US sports, same | 3.0 s |
| nov29tn | tennis/esports, PMUS 3 levels, intl top | 3.0 s |
| dec02 | tennis/esports/CBB, PMUS 5 levels, intl 5 levels | 7.1 s |

Intl is sampled in the same cycle as PMUS, immediately before it (`ti ≤ tu`). Settlement: G1's
`settlements.json` (keyless public `/bbo` `settlementPx`); markets without one are excluded and
counted. Price tick per market = the largest of {0.01, 0.005, 0.0025, 0.001} that divides every
displayed price of that market on the tape.

## Fair and guards (fixed; identical to G1 / the engine)

- Fair = intl CLOB mid of the PMUS YES outcome; NO fair = 1 − YES fair.
- Usable at decision time t only if received at `fair_t ≤ t`, `t − fair_t ≤ 10 s`, two-sided,
  intl spread ≤ 0.05.
- Market guard (outcome-blind): ≥ 5 fair-usable sane samples and median |fair − PMUS mid| ≤ 0.10.
- A sample is usable for decisions/execution only if the venue state is OPEN and 0 < bid < ask < 1.

## Sides and book view

For side s ∈ {YES, NO}: YES asks/bids are the PMUS book; NO asks = 1 − YES bids (sizes = YES bid
sizes), NO bids = 1 − YES asks. Every order is a BUY of side s (entry) or a position-reducing SELL
of side s (exit), in side view.

## Entry rules (fixed grids)

One position or working order per market at a time. After a round trip fully ends, the market may
decide again at its next sample. If both sides qualify, the larger edge is taken.

- **Taker entry** at decision sample t: `edge_T = fair_s − VWAP_ask_s(Q) − fee(Q)/Q ≥ θ_T`, where
  VWAP walks the displayed ask levels at t (Q capped at displayed depth). IOC BUY, limit = the
  worst level the decision VWAP needed; executes on the first sample ≥ t + L_place (≤ t + LAT_MAX)
  that is OPEN; fills displayed shares ≤ limit, up to Q. Zero fill = miss (counted; the market may
  decide again after the execution sample).
- **Maker entry** at t: `fair_s − bid_s ≥ θ_M` with bid_s < ask_s. A post-only BUY of Q at P =
  bid_s (join the touch), live from the first sample ≥ t + L_place. Cancel decided at the first
  sample where: 30 s have passed since t; or bid_s ≥ P + 2 ticks; or a usable fair has
  fair_s < P. The cancel is effective at the first sample ≥ t_cancel + L_cancel; fills up to and
  including that sample count. Partial fills keep their shares. Unfilled = no-trade (counted).
- Grids: θ_T, θ_M ∈ {0.01, 0.02, 0.03, 0.04, 0.06}.
- **ENGINE** (the existing `PMUS_EDGE_TAKER` defaults, reported as a named configuration, not
  fitted): classes US (nba nfl nhl mlb cfb cbb wnba) 3c, tennis singles (atp wta itfme itfwo) 2c,
  others never; gross edge `fair_s − ask_s − fee/ct ≥ thr`; round trip
  `(bid_s + 0.6·(fair_s − mid_s) − 0.005) − ask_s − entry fee − exit fee ≥ 0.005`; size
  min(Q, $1/ask, displayed ask size, displayed bid size); IOC at the ask; exit = the engine rule
  below.

## Maker fill model (fixed; adapts reports/evidence/queue_position_20261205 to tapes without a trade tape)

The paired tapes have no print tape, only displayed levels and cumulative `sharesTraded` (V). For
a resting BUY at P (SELL is the mirror image in side view), over each interval k−1 → k:

- ΔV = max(0, V_k − V_{k−1}) (0 if either is missing).
- R_b = displayed size removed on the bid side: Σ over bid levels at k−1 priced ≥ best bid at k of
  max(0, q_{k−1}(p) − q_k(p)); R_a likewise on the ask side for ask levels priced ≤ best ask at k.
- Sell volume estimate: **FRONT** S = min(ΔV, R_b); **BACK** S = min(R_b, max(0, ΔV − R_a))
  (prints are attributed to the bid side only beyond what the ask side lost).
- Sells consume higher bids first: S_P = max(0, S − removal at bid levels priced > P).
- Queue ahead A: **BACK** = displayed size at P when the order goes live (0 if P is not
  displayed), never reduced by cancels; **FRONT** = 0 (upper bound). Fill = min(remaining,
  max(0, S_P − A)); then A ← max(0, A − S_P).
- **Through**: if the opposite touch reaches P (ask_k ≤ P for a BUY), the remaining quantity
  fills.
- If the level at P was displayed at k−1 and is gone at k without a through, A ← 0 afterwards
  (we are the level), as in the reference methodology.
- Primary queue class: **BACK**. FRONT is reported as an upper bound only.

## Exit rules (fixed)

Holding starts at the entry fill (taker: execution sample; maker: the end of the entry phase,
i.e. full fill or cancel effective, for the shares filled).

- **Taker exit** decided at the first sample ≥ start + H. IOC SELL, limit = the worst bid level
  needed to sell the remaining shares in the decision book; executes on the first OPEN sample
  ≥ decision + L_place; fills displayed bids ≥ limit. Any remainder is re-decided at the next
  sample after the execution sample, with a fresh limit, until sold.
- **ENGINE exit** (dynamic, with the ENGINE entry and as an extra horizon "dyn" for taker exits):
  exit when a usable fair gives fair_s − bid_s ≤ 0; or age ≥ 30 s and (no usable fair or
  fair_s − bid_s < 0.01); or age ≥ 300 s.
- **Maker exit**: a post-only SELL of the held shares, posted at the first sample ≥ start +
  L_place, at X = **touch** (best ask_s at that sample; primary) or **fair** (max(best ask_s,
  fair_s at the entry decision rounded down to the tick); secondary). It rests until start + H;
  then the cancel is decided and is effective after L_cancel (fills until then count). The unfilled
  remainder then **falls back**: FB-T = taker exit as above (primary); FB-S = hold to settlement
  (variant). The failure rate (share of round trips needing the fallback) and its cost are reported.
- **Hold**: entry (taker, or maker BACK/FRONT) held to settlement.
- **Suspend / settle / tape end mid-hold**: if the market leaves OPEN, or has no further sample,
  before the exit completes, the remainder is valued at settlementPx (counted as "held").
- Horizons H ∈ {30, 60, 300} s (+ "dyn" for taker exits).

## Costs (fixed)

- Taker fee on every taker leg, entry and exit: `src/pmus_fees.taker_fee_order`, θ_fee = 0.0695
  (sports API flat rate) × C × p(1−p), banker's-rounded per fill; each execution level is one
  fill. Sensitivities θ_fee = 0.095 and 0.11. Maker fee 0. **No rebate or reward of any kind.**
- Slippage: displayed depth is walked for every taker leg (all five tapes have levels); no extra
  tick penalty. Size beyond displayed depth is never assumed.
- Latency: primary **L1** = (L_place 1.0 s, L_cancel 2.0 s), i.e. the next sample on 3 s tapes;
  sensitivity **L5** = (5 s, 5 s), one engine loop. LAT_MAX (latest acceptable execution sample)
  = 15 s on the paired tapes.
- Size Q ∈ {1, 2, 10} shares; **primary Q = 2** (the executor's cap).

## Outcome per round trip

net $ = sale proceeds − entry cost − all taker fees + settlement value of any shares held to
settlement. Statistic: **share-weighted net c/share** (net $ / entry shares) and **net $ per watched
market-hour** (watched hours = Σ gaps ≤ 60 s between consecutive OPEN sane samples of guarded
markets). Also: round trips per market-hour, win rate, hold time, failed-exit rate and cost, held
count, entry misses / unfilled maker orders, capacity, capital.

CI: 95% percentile bootstrap over **markets** (2,000 resamples, seed 7).

## Splits (fixed)

- **Time halves**: the boundary is the median PMUS sample time over all OPEN sane samples of
  guarded markets (outcome-blind; on the unguarded tapes it is 28 Nov ≈ 19:15Z). A round trip
  belongs to the half of its entry decision; market-hours are split at the same boundary.
  **H1 = fit, H2 = test.**
- **Day / tag**: nov21, nov28, nov29us, nov29tn, dec02.
- **Family**: `g1_data.family` (cbb, cfb, nfl, hockey, nba, tennis, tennis_doubles, esports, other).

## Modes and fitting (fixed)

| Mode | Entry | Exit |
|---|---|---|
| 1 MM | maker (BACK) | maker, FB-T |
| 2 MT | maker (BACK) | taker |
| 3 TM | taker | maker, FB-T |
| 4 TT | taker | taker |
| 5 HOLD-T / HOLD-M | taker / maker (BACK) | settlement |
| ENGINE | engine entry | engine exit |

For each of modes 1–5 the configuration (θ, H, maker-exit price) is selected **on H1 only**, by
net $ per watched market-hour at Q = 2, L1, θ_fee 0.0695, BACK, FB-T, among configurations with
≥ 20 round trips in ≥ 5 markets in H1 (ties → the larger θ). The selected configuration is then
evaluated on **H2**. Every other cell is descriptive.

## Controls (fixed, on each mode's selected configuration)

- **C3 stale fair**: the same rule with the fair replaced by the market's own usable reading from
  ≥ 120 s earlier (latest reading with fair_t ≤ t − 120 s and t − 120 − fair_t ≤ 10 s).
- **C2 cross-market fair**: within each tag, every market is given another market's fair series
  (random derangement), read at the same wall-clock time with the same rules; 50 permutations
  (seed 13).

## Verdict rule (fixed; per mode, on its selected configuration)

**CREDIBLE POSITIVE** requires all of:
1. H2 has ≥ 30 round trips in ≥ 10 markets (otherwise **INCONCLUSIVE**);
2. the H2 95% CI of net c/share is > 0;
3. the H2 point estimate is > 0 at θ_fee 0.095 and under latency L5;
4. the point estimate (both halves pooled) is > 0 in every tag and family cell with ≥ 20 round
   trips in ≥ 5 markets;
5. maker legs evaluated under BACK (FRONT never rescues a mode);
6. the H2 estimate exceeds C3's and exceeds the p95 of C2.

Otherwise **REJECTED**. The study verdict is CREDIBLE POSITIVE if at least one mode passes; modes
are ranked by H2 net $/day at Q = 2.

## $/day, capacity, capital (reported, not part of the verdict)

- **S1**: one market slot watched 10 h/day: $/day = H2 $/market-hour × 10.
- **Lane**: 6 concurrently watched markets × 8 h/day, one position at a time:
  round trips/h = min(6 × rate per market-hour, 3600 / mean slot-occupancy s); $/day = that ×
  8 × H2 mean net $/round trip. Occupancy = working-order time + holding time.
- Capacity: displayed shares (and $) at or inside the entry limit at the execution sample; filled
  shares at Q = 10 for maker entries.
- Capital: mean entry notional and notional × hold time; for holds, hold time to the last OPEN
  sample on tape (a lower bound to settlement).

## Maker acquisition filter (fixed)

Baseline (as `queue_position_tape.py`): a hypothetical 1-share BUY at the touch on each side,
placed at a sample once per 30 s per market per side, live after L_place, abandoned when the touch
moves ≥ 2 ticks above it or after 300 s; fill model above (BACK primary, FRONT bound). Universe:
placements with a usable fair at placement. δ_s = fair_s − mid_s at that sample.

- **F1 skip**: do not place when δ_s ≤ −φ.
- **F2 cancel**: cancel a resting order at the first later sample with a usable fair and
  δ_s ≤ −φ (effective after L_cancel).
- **F1+F2** (primary), **F3 favoured side only**: place only when δ_s ≥ +φ.
- φ = **0.01** primary (the earlier study's recommendation, not fitted); φ ∈ {0, 0.02} descriptive.

Metrics: fill rate; per-fill markouts (side mid at fill + 30/60/300 s − price) and settled value;
**per-placement value** = Σ settled value of fills / baseline placements (unfilled and skipped = 0),
which carries the fill-rate cost; Δ vs baseline with a market-clustered bootstrap. Halves, family.
Reported against the priors (tennis −1.5 to −2.5c, TT −4 to −5c per touch fill; no TT on these
tapes). **Filter PASS** = on H2, the F1+F2 per-fill settled value and mk300 are both higher than
baseline with the Δ 95% CI > 0 for mk300, and the per-placement settled value is not lower.

## Recorder data (pending; confirmatory)

`scripts/intl_lead/run_rec.sh <legacy_dir>` loads the `rec_fetch.py --unpack` layout
(`rec/`, `rec_soccer/`, `rec_mkts/`), fetches missing settlements keylessly, and re-runs the
**frozen** H1-selected configurations with LAT_MAX = 120 s (cadence ≈ 45 s per instrument). At that
cadence the next sample is ≈ 45 s after a decision, so execution latency ≥ 45 s: horizons 30 s
and 60 s and the ENGINE dynamic exit are **not resolvable** and are reported as such; 300 s exits
and settlement holds are resolvable. The same verdict rule applies to the 300 s / hold cells.
