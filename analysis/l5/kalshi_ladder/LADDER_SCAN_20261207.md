# Kalshi hourly-crypto strike-ladder "Win-Win" scan — 2026-12-07

**Status: SNAPSHOT / THEORETICAL. Nothing was executed, submitted or
authenticated.** Read-only public GETs only (`/series`, `/markets`,
`/markets/{ticker}/orderbook`) through the repo's existing keyless client
`src/kalshi_l5_collector._get`, generic User-Agent. No P&L of any kind is
claimed. This is a side scan requested by the owner; it is not L5
replication evidence and changes no L5 stage gate.

- Scanner: `analysis/l5/kalshi_ladder/ladder_scan.py`
- Raw scan records: `analysis/l5/kalshi_ladder/data/scans_20261207.jsonl` (8 scans)
- Tests: `tests/test_kalshi_ladder_scan.py` (synthetic books, incl. the 0.92 / 0.07 example)

## Result in one line

**Zero positive-floor structures, before or after fees, in 8 scans over
13:53–14:16 UTC.** The cheapest structure never cost less than its
guaranteed payout: $1.00 per $1 at best (far wings, SOL/XRP), $1.01 per $1
near the money on every ladder.

## What "Win-Win" means here

Buy `q` YES on lower strike K1 and `q` NO on higher strike K2 of the same
ladder (same index, same expiry). Settlement payoff vector
(below K1 / between / above K2) = `q / 2q / q`; **net floor = q − cost − fees**.
K1 = K2 is the degenerate same-strike YES+NO pair. Unequal quantities cannot
raise the floor (floor = min(a,b) − cost), so the integer optimum is equal
quantity and the search is over `q` against displayed depth, re-pricing the
fee at every integer `q`. A 3-strike structure's per-contract floor is a
convex combination of 2-strike floors, so triples can only add depth to an
already-positive pair; the scanner evaluates them only then (never
triggered today).

No-arbitrage relation: YES(K1) ≥ YES(K2) for K1 < K2. The *executable*
violation is `YES bid(K2) > YES ask(K1)`, which is exactly "pair cost < $1"
(NO ask(K2) = 1 − YES bid(K2)).

## Fees used

Kalshi quadratic taker fee, **ceil to the cent of 0.07 × C × P × (1 − P)**,
taken from the repo's `src/fee_calc.py` (which cites the official schedule
effective 2026-02-05; `config/settings.py` `TAKER_FEE_RATE = 0.07`) and
checked live per series: public `/series/KXBTCD` returns
`fee_type: "quadratic"`, `fee_multiplier: 1` (scanner refuses a series whose
`fee_type` differs). Applied per price level swept (conservative: ≥ a single
ceil on the whole leg). A unit test asserts equality with
`fee_calc.taker_fee_cents`. Not independently verified against a real fill
statement.

Owner's example under this formula: 100 YES @0.92 + 100 NO @0.07 → cost
$99.00, fees $0.52 + $0.46 = $0.98, payoff 100/200/100, **net floor +$0.02**
(+$1.00 before fees). At 1 contract the same prices net **−$0.01** (two 1c
minimum fees). So a 1c gross edge is essentially fee-neutral; a real
structure needs pair cost ≤ ~$0.98.

## Coverage

| | |
|---|---|
| Scans | 8 (13:53:56, 13:56:46, 13:59:36, 14:02:26, 14:05:16, 14:08:06, 14:10:01, 14:13:21 UTC) |
| Series | KXBTCD, KXETHD, KXSOLD, KXXRPD (all `strike_type = greater`, CF Benchmarks RTI 60 s average) |
| Ladder groups per scan | 12 (per series: next hourly, 17:00 ET daily, Fri Dec 11 weekly); 16 distinct events seen incl. the 14:00Z roll |
| Strikes per scan | 1,305 |
| Strike pairs, top-of-book (listing snapshot), incl. same-strike | 124,079 per scan; 992,632 pair-snapshots total |
| …of which both legs had a real ask (0 < px < 1) | 61,396 total (≈5,900–8,900 per scan) |
| Strike pairs with full order-book depth (≤ 12 near-money strikes per group) | 6,114 total (≈600–840 per scan) |

Grouping key = (event_ticker, close_time, expected_expiration_time,
strike_type, rules text with the strike number removed); legs with a
different expiry or settlement reference can never be paired (tested).

## Findings

| Measure | Count |
|---|---|
| Positive floor **before** fees, top-of-book, all pairs | **0** of 61,396 quotable |
| Positive floor **after** fees (ref. size 100) | **0** |
| Positive floor before / after fees, depth books | **0 / 0** of 6,114 |
| Same-strike YES+NO < $1 | 0 |
| Executable monotonicity violations (bid(K2) > ask(K1)) | **0** |
| Max size / net floor $ / persistence of positive structures | n/a — none existed in any scan |

**Near miss (how far away):**

- Cheapest pair cost at top-of-book: **$1.00** per $1 guaranteed, only on
  SOL and XRP ladders and only in the far wings (YES ask 0.99 on a deep-ITM
  strike + NO ask 0.01 on another). After fees −$0.0014/contract
  (−$0.14 per 100). BTC and ETH: **$1.01** in every scan.
- Near the money (depth books): best pair top cost **$1.01** in every group
  and every scan (BTC, ETH, SOL hourly/daily, XRP hourly/daily); weekly SOL
  $1.06–1.08, weekly XRP $1.11–1.13.
- Net at depth, best pair per group: 1 contract −$0.03 to −$0.16; 100
  contracts −$1.21 (best, ETH daily) to −$16.82, median −$3.45.
- So the market sits 1c *above* par gross, and roughly 2–4c per contract
  above the after-fee break-even near the money. The gap was stable across
  all 8 scans, including through the hourly expiry/roll.

**Leg-risk class (NOT immediately executable).** Counting any pair that
would be positive if at least one leg were filled as maker *joining the
current best bid* (maker fee 0.0175 formula from `src/fee_calc.py`, assumed):
≈2,400–3,200 pairs per scan (37,999 pair-snapshots), almost all needing
**both** legs as maker; ≈325 per scan (2 scans measured) work with one
taker leg + one maker leg. This is just the bid/ask spread restated: it
requires a resting fill with queue position and sequential legging, i.e.
unhedged directional exposure until the second leg fills. No queue, fill
probability or adverse-selection model was applied; these counts are not
opportunities.

**Monotonicity diagnostics (non-executable).** `YES bid(K2) > YES bid(K1)`:
10,925 pair-snapshots; `YES ask(K2) > YES ask(K1)`: 6,612. None in KXBTCD.
They are concentrated in (a) the expiring 09:00 ET ETH/SOL ladders in the
last minutes before close (one scan at 13:59:36 alone contributed 7,202 +
4,442 from KXETHD-26DEC0709, as quotes were pulled strike by strike) and
(b) sparse SOL/XRP books. In every case ask(K1) ≥ bid(K2) held, so these
are one-sided / thinning-book artefacts, not real arbitrage.

## Staleness handling and its limits

- Each book read is timestamped; a candidate whose two legs were read more
  than 3 s apart is re-read back-to-back and dropped if still stale or no
  longer positive (tested). **This path never fired** because no candidate
  existed.
- Same-strike and adjacent-strike legs were ~0–1 s apart; the widest pair
  inside a 12-strike group was 7–26 s apart (rate-limit back-offs). Depth
  near-miss figures for wide pairs are therefore loosely synchronised;
  the "no positive" conclusion does not depend on them (top cost was ≥ $1.01
  for all, and the single-response listing snapshot agrees).
- The all-pairs top-of-book pass uses one `/markets` response per series;
  Kalshi's listing BBO may itself lag the book.

## Limitations

1. ~20 minutes, one Monday morning (US), one hourly roll. No statement about
   other hours, volatile moves, or releases. Polling every ~3 min cannot see
   sub-second dislocations; a websocket book would be needed to rule those
   out, and winning them is a latency race this scan says nothing about.
2. Depth books only for ≤ 12 near-money strikes per group; wings are
   top-of-book only.
3. Displayed size is floored to whole contracts (Kalshi shows fractional
   sizes).
4. Only "above K" ladders. Range-bucket series (KXBTC etc., same index and
   time) and bucket-vs-threshold combinations were not scanned. KXDOGED
   lists no numeric `floor_strike` and was skipped.
5. Polite pacing: 0.55–0.70 s spacing drew HTTP 429s (48 of 828 requests in
   the main run); the scanner now spaces 1.0 s and backs off.
6. Maker fee on these series is assumed, not confirmed. No rebates or
   rewards assumed. `can_close_early` and settlement-rule edge cases not
   analysed.

## Decision record

- Running state: nothing running; no service, no deploy, no orders.
- New evidence: displayed Kalshi crypto strike ladders were internally
  arbitrage-free at the taker level in all 8 snapshots (min cost $1.00–1.01
  vs $1 payout).
- P&L status: none (theoretical scan only).
- Bottleneck: there is no taker Win-Win to capture at polling cadence; the
  only "positive" variants need maker fills with leg risk.
- Next action: none proposed; owner decides whether a longer passive
  recording is worth it. No authorization requested.
