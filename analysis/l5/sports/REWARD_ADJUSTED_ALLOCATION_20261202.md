# Reward-adjusted ranking and allocation inside the L5 brain — 2 Dec 2026

Branch `dev/l5-reward-ranking` (from `dev/l5-hybrid-integ` @ `dca327026`).
Development only: no orders, no deployment, no Railway change. Both flags
default **OFF**. Every reward figure below is **MODELLED** (the venue's
published scoring rule applied to a cached or recorded book) and is **never
realized**: a programme is a published pool, not a payment. Trading edge is
computed and reported **separately** and is never added to the reward
figure.

## What was built

`src/pmus_reward_adjusted.py` (pure: no network, no clock, no order path)
plus thin hooks in `src/pmus_sports_two_sided.py` (Engine).

### Flags

| flag | default | effect |
|---|---|---|
| `PMUS_REWARD_ADJ_RANK=1` | off | `select()`: after the existing RN1 reward rank / net rank / trading-first ordering, candidates with a fresh, **positive** reward-adjusted EV per capital-hour and a trading edge **not known to be negative** move to the front (best first). All other candidates keep their existing relative order. Nothing is dropped; every gate and cap still applies. Logs `REWARD_ADJ_RANK` (on change, at most once per `PMUS_REWARD_ADJ_LOG_S`, default 60 s). |
| `PMUS_REWARD_ADJ_ALLOC=1` | off | Favoured-side best-bid ladder (`_bb_ladder_plan`, i.e. `PMUS_BEST_BID_ACQ_LADDER>1` or an offset): (a) the per-market spend test uses `min(PER_MARKET_USD, budget)` where the budget is this market's greedy share of the campaign's free spend; (b) the ladder depth is `min(N, reward-justified depth)`. Recomputed at most every `PMUS_REWARD_ADJ_ALLOC_S` (30 s). Logs `REWARD_ADJ_ALLOC` on change. |

Tunables (all ASSUMED allowances, labelled as such in every log row unless a
measurement replaces them): `PMUS_REWARD_ADJ_UPTIME` 0.5 (qualifying
uptime), `PMUS_REWARD_ADJ_FILLS_PER_CONTRACT_H` 0.5, `PMUS_REWARD_ADJ_ADVERSE_TICKS`
2, `PMUS_REWARD_ADJ_LEVEL_FILL_DECAY` 0.5; `PMUS_REWARD_ADJ_MAX_AGE_S` 120
(book staleness), `PMUS_REWARD_ADJ_HORIZON_H` 3, `PMUS_REWARD_ADJ_PAYOUT_FLOOR_USD` 1.

### The figure, per market (our feasible quote)

Our quote = our clip (best-bid clip in the simple profile, else the RN1
max clip), each touch minus the configured offset, the dearer leg lowered
to fit the pair cap (the quoting rule's arithmetic).

```
reward_gross_usd_h   = score_quote(...)            # our score share x pool rate
reward_model_usd_h   = gross x uptime x calibration
projected_usd        = model x min(horizon, period) h
reward_payable_usd_h = model if the PAYOUT GROUPING's projected total >= $1 else 0
risk_usd_h           = fills/contract-h x 2 x clip x adverse move  (ASSUMED unless measured)
reward_adj_usd_h     = payable - risk
ev_per_capital_h     = reward_adj / capital        # capital = clip x (yes_px + no_px)
trade_edge           = existing listing-edge hint, per contract, SEPARATE
```

* **Competition / qualifying depth / side allocation** come from the venue
  rule as implemented in `pmus_sports_rewards.ladder_quote_estimate`: walk
  each side to `targetSize`, weight `df^ticks`, each side normalised to half
  the pool, `maxSpread` requires both sides. A quote behind a touch that
  already meets the target scores 0.
* **Payout grouping** = `programId | period | Eastern date` (the advisory's
  default `program_period_day` scope; aggregation across markets is not a
  verified venue rule). A held market's grouping total sums every held
  market in it; a candidate is judged as if added alone to the held set.
* **Uptime / fill rate** are measured where the engine already measures
  them (reward ledger `qual_cs/rest_cs` for today, `fills_c/rest_cs`, each
  only after 1,800 resting contract-seconds); otherwise ASSUMED.
* **Pool / target are not the ranking key**; they enter only through the
  share calculation.
* No dominance ratio and no paired-cost gate were added.

### The adapter point (where corrected scoring drops in)

`src/pmus_reward_adjusted.py::score_quote(book_md, period, yes_levels,
no_levels, tick, own_yes, own_no)` is the **only** call into the venue
scoring functions (it calls `pmus_sports_rewards.ladder_quote_estimate`).
Every ranking figure, every ladder marginal and the allocation go through
it (module attribute `SCORER`; `market_row(..., scorer=...)` also accepts a
replacement). When the corrected scorer (tick size, side ordering, pool
normalisation, competition) lands in `pmus_sports_rewards.py`, nothing here
changes; if its signature changes, only `score_quote`'s body does. The
three files owned by the concurrent work (`pmus_sports_rewards.py`,
`pmus_crypto_rewards.py`, `pmus_reward_calibration.py`) were not edited.

### Inputs: cached only, no request in the trading loop

* programme: `Engine._prog` (written by the existing `reward_programs`),
  used only while younger than 2 x `REWARD_REFRESH_S`; never refreshed here;
* book: the full public book `Venue._depth_md` keeps from any public book
  read already made (depth gate, share/net ranking, reward ledger). With a
  flag on, `Venue.gget` keeps it even without the reward ledger and stamps
  its time (`_depth_md_t`); a book older than `MAX_AGE_S` is stale;
* spec: `Venue._spec` cache (never fetched here; `Venue.spec` is not called);
* trading edge: `rn1_tf_listing_edge` (fair from the guard's cache).

Missing or stale input -> the market is unranked (keeps its existing
position) and, for allocation, the existing caps apply. Candidate books
exist only where an existing reader already fetched them (e.g. with
`PMUS_RN1_RANK_SHARE` or `PMUS_RN1_RANK_NET` on); with neither on, the
ranking has inputs only for held markets.

### Allocation: reduce-only inside the existing limits

* `allocate()`: free = `TOTAL_SPEND_USD` - everything committed (filled +
  completion reserve + resting + reserved, `rn1_campaign_exposure`). Held
  markets in order of reward-adjusted EV per capital-hour (non-promotable
  after) each receive up to their own headroom to `PER_MARKET_USD`.
  Budget = `min(PER_MARKET_USD, committed + share)`. If any held market has
  no fresh row, no budget is returned (existing caps everywhere).
* Ladder depth `level_count()`: never above N (the existing
  `PMUS_BEST_BID_ACQ_LADDER`, or the trend profile's count); unchanged when
  inputs are missing, when the market has no paying programme, or when its
  trading edge is known non-negative (the trading rule, not the reward,
  justifies its levels). Otherwise level 0 plus each consecutive deeper
  level whose marginal **payable** modelled reward exceeds its marginal
  ASSUMED inventory risk. Dropped levels' resting bids are cancelled by the
  existing `acq_ladder:off_ladder` path.
* Unchanged and still binding: $12 per market, $1 joint residual, pair
  cap, campaign spend / unmatched caps, campaign loss stop (counting
  resting), MAX_MARKETS, open pace, clip, final gate, lock, latch, late
  cutoff. Size is never raised; the single-bid path (ladder 1, no offset)
  is not touched by the allocation.

## Tests

`tests/test_pmus_reward_adjusted.py` (30): defaults off; reward = share x
pool rate x uptime x calibration (scorer injected); competition lowers the
reward; side allocation (one side earns half; the external example — 20
contracts against 50,000 per side, $5,000/day — is ~$2/day before side
allocation and uptime, ~$1 for one side); payout floor zeroes a grouping
under $1, pools held markets of the same programme, never across
programmes; risk subtracted and labelled ASSUMED; trading edge separate,
negative edge never promoted; every missing / stale input unranked; pair
cap; ranking never drops and is the identity without rows; DF .25 ladder
marginals fall ~x0.25 per tick (1, .25, .0625, .015625); depth is
reduce-only with fallbacks; greedy allocation; 500 adversarial allocations
never exceed a cap or the free spend; engine: flag off never reaches the
new code, alloc on without inputs = current ladder, an adversarial budget
above the cap and a depth above N change nothing, a smaller budget / depth
only removes levels; ranking and allocation make no request (every reader
patched to raise); stale feed keeps the existing order.

Regression: see the report (full suite, flag-off equivalence harness x4,
Route B stream/stdout).

## Offline evaluation — SIMULATED

`analysis/l5/sports/throughput/reward_adjusted_eval.py` ->
`reward_adjusted_eval_result.json`. Modelled reward only; **trading P&L is
NOT modelled** (neither recording carries an independent fair or fills), so
it is reported as unknown, separately. Uptime / fill rate / adverse move are
the ASSUMED defaults; the 27 Nov slate is a single snapshot, and the scope
gates (competition allowlist, band, late cutoff) that run before ranking in
the engine are not applied here.

### A. 27 Nov slate (161 programme moneylines, full books; 3 slots)

| policy | picks | modelled $/h | payable after $1 floor $/h | risk $/h (ASSUMED) | capital $ |
|---|---|---|---|---|---|
| clip 2 — pool rate (deployed `RN1_REWARD_RANK`) | 3 x NHL live | 0.0097 | **0.00** (grouping under $1) | 0.12 | 5.82 |
| clip 2 — share per $ (`RN1_RANK_SHARE`) | valorant jl-navij, utr ishhar, utr stearc | 5.43 | 5.43 | 0.12 | 3.22 |
| clip 2 — reward-adjusted (greedy, floor-aware) | valorant jl-navij, utr ishhar, valorant tse-bra | **6.68** | **6.68** | 0.12 | 4.20 |
| clip 10 — pool rate | 3 x NHL live | 0.049 | **0.00** | 0.60 | 29.10 |
| clip 10 — share per $ | valorant x2, utr ishhar | 12.10 | 12.10 | 0.60 | 21.00 |
| clip 10 — reward-adjusted | valorant x2, darts dirdui | **13.41** | **13.41** | 0.60 | 29.00 |

Status of the 161 at clip 2: 13 above the floor and promotable, 145 below
the $1 grouping floor (payable 0, never promoted), 3 with no two-sided
book. Overlap of the reward-adjusted picks with the pool-rate picks 0/3,
with the share picks 2/3.

Dynamic ladder vs the fixed 0–3 levels (clip 2, YES side, unknown trading
edge): valorant jl-navij (DF .4) marginal modelled reward per deeper level
$0.51 / $0.15 / $0.055 per hour vs ASSUMED risk $0.010 / $0.005 / $0.0025
-> keeps all 4 levels; utr ishhar (DF .35) $0.0062 / $0.0015 / $0.0005 vs
the same risk -> **1 level** (deeper levels cost more ASSUMED inventory
risk than they earn); valorant tse-bra keeps 4.

Allocation of the three picks (nothing committed, $12 per market): with
the campaign spend cap $150 every market keeps $12 (cap not binding, i.e.
identical to today); with a binding $20 campaign cap the free spend goes
$12 / $8 / $0 best-first instead of to whichever market quotes first.

### B. 28 Nov crypto up/down (20:25Z–22:55Z, 30 s books + programmes; 2 slots, clip 2)

Reward-eligible daily / hourly BTC, ETH, SOL, XRP up/down programmes
(targets 2,000–10,000, maxSpread .03–.05). At a 2-contract clip every
policy models under $0.004 over the 2.5 h window, every grouping stays far
under $1 (payable 0), and no market is promotable: the reward-adjusted
ranking falls back to the existing order (same picks as pool rate). Eligible
crypto is a candidate, but at the existing clip it earns nothing payable.

### What this does and does not show

* Ranking by our modelled payable share per capital-hour, not by headline
  pool, moves the slots from deep NHL books where a small quote cannot reach
  the $1 floor to thin esports / UTR / darts books where it can; vs the
  existing share ranking it gains ~10–23 % modelled reward from floor-aware
  greedy selection.
* None of it is realized or paid. Uptime, fill rate and adverse move are
  ASSUMED; trading P&L of those markets is unknown here and must come from
  the independent-fair admission and settled fills.
* Next bounded validation: replay the flags-on ranking against recorded
  selection rounds and compare `REWARD_ADJ_RANK` projections with paid and
  skipped earnings rows (pending is not skipped) before either flag is
  enabled in any money-capable service. Not authorized here.
