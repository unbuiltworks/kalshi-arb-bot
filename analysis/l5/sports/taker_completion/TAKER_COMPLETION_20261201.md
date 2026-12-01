# Maker entry, taker completion vs maker-only (1 Dec 2026)

Research only. Nothing was deployed, restarted or changed; no Railway
variables were listed; no `L5_LIVE_HB` line was read or printed.

Labels used throughout:

- **SETTLED / REALIZED**: the maker-only path. These are our real fills, valued at the venue's public settlement price.
- **SIMULATED**: the taker-completion leg. Its price comes from a recorded public tape (T1) or from the bot's own logged book (T2). Its fee comes from the published formula. It is not a fill.

Script: `taker_completion.py`. Output: `taker_completion_result.json`.
Hand-transcribed Railway lines: `railway_extract_20261201.json`.
Settlement prices: `settle_cache.json`.

## Answer

**Four-sport scope (NBA, NHL, CFB, CBB): no.**

- Maker-only realized **+4.6c per opening contract** (95% CI +3.3 to +5.7). That is 34 opening contracts in 12 markets, and every one paired by a later maker fill. Zero settled unpaired.
- Always taking the opposite ask instead SIMULATES **-3.5c to -3.9c** per contract without the rebate. With the 70% rebate it is **-2.4c to -2.8c**.
- The difference is **-8.0c to -8.5c** per contract (CI -10.8 to -4.3), and -6.9c to -7.3c with the rebate. The CI excludes zero at every latency.
- Even the optimistic bound loses. It pretends the pre-fill opposite ask was still there at the fill instant, and it scores +0.5c (+1.7c with rebate) against +5.0c for maker-only on the same 12 units.

**Other sports (tennis, UTR, table tennis, soccer, NFL): taker completion would very probably have lost less, but the CI includes zero.**

- Maker-only realized **-11.6c to -14.5c** per opening contract on the units with a book. On all 108 settled units it was -15.4c [-23.7, -5.7].
- Always-take SIMULATES -2.4c to -3.2c, or -1.4c to -2.2c with the rebate.
- The difference is **+8.4c to +12.1c** per contract (CI about -6 to +25).
- The whole gain comes from avoided residuals. Unpaired contracts settled at **-31.9c each** [-41.7, -18.1] on 83.6 contracts, which is 56% of opening contracts in these sports.

**Break-even.** Taker completion beats maker-only only when the share of opening contracts that end unpaired is above about **21% (18% with the rebate)**:

- Each unpaired contract costs about -32c settled.
- A maker pair earns about +5c.
- A taker lock costs about -3c.

The four sports ran at 0% (0 of 12 markets; the one-sided upper bound by the rule of three is about 25%). The other sports ran at 56%.

**Fee-safe locks are rare.** At 0.5-5 s after a fill, fee-adjusted pair cost was below $1.00 for 2-3 of 15 four-sport opportunities and 4-5 of 52-59 overall. It was at or below 0.97 for 0 of 15 four-sport and 1 of about 55 overall.

- The median fee-adjusted pair cost is 1.025-1.035.
- The median gross pair before fee is 1.01-1.015, because by the time the bot can see the book the opposite touch has usually moved against us.
- A policy of "take only if fee-adjusted pair cost <= 1.00 (or <= 0.97)" therefore almost never fires. It is within 0.3c of maker-only everywhere.

## Headline table (per opening contract; per opportunity in brackets)

An **opportunity** is a fill quantity that increased the market's unpaired inventory. It is an opening or same-side extend, not a completing fill.

- **Maker-only value** is what that quantity actually became at settlement. Later opposite maker fills are matched to it first in, first out (FIFO), and the rest settles unpaired.
- **Per opening contract** equals per pair when the opening contract was completed.
- The units' maker values sum exactly to the settled P&L of all 218 fills: **-$21.63**.

Latency `L` is the first observed executable opposite ask at or after fill time + L. Because the observations are sparse, the actual observation came a median of 5-8 s after the fill (see Data limits).

### Four sports (NBA, NHL, CFB, CBB)

| L | Units / contracts | Maker-only SETTLED [95% CI] | Always take, no rebate | Always take, 70% rebate | Take if <= 1.00 (no reb / reb) | Take if <= 0.97 | Always-take minus maker [CI] |
|---|---|---|---|---|---|---|---|
| 0.5 s | 15 / 27 | **+4.6c** [+3.3, +5.7] (+8.2c/opp) | -3.9c (-7.0c/opp) | -2.8c (-5.0c/opp) | +4.3 / +4.3 | +4.6 | **-8.5c** [-10.8, -5.1] |
| 2 s | 15 / 27 | +4.6c (+8.2c/opp) | -3.9c (-6.9c/opp) | -2.7c (-4.9c/opp) | +4.2 / +4.2 | +4.6 | -8.4c [-10.8, -4.9] |
| 5 s | 15 / 27 | +4.6c (+8.2c/opp) | -3.5c (-6.3c/opp) | -2.4c (-4.3c/opp) | +4.3 / +4.2 | +4.6 | -8.0c [-10.6, -4.3] |
| seen-late + 1.12 s ack | 10 / 14 | +3.5c [+3.0, +4.0] | -2.2c (-3.1c/opp) | -1.1c (-1.5c/opp) | +2.9 / +2.8 | +3.5 | -5.7c [-7.9, -3.6] |
| pre-fill book (optimistic bound) | 12 / 19 | +5.0c | +0.5c | +1.7c | +3.5 / +1.7 | +5.0 | -4.4c [-5.7, -2.6] |

All four-sport settled units, including those with no book: 18 units, 34 contracts, **+4.57c** [+3.3, +5.6], $1.555 total.

### Other sports

| L | Units / contracts | Maker-only SETTLED [95% CI] | Always take, no rebate | Always take, 70% rebate | Take if <= 1.00 (no reb / reb) | Take if <= 0.97 | Always-take minus maker [CI] |
|---|---|---|---|---|---|---|---|
| 0.5 s | 38 / 59.2 | -13.1c [-26.3, +3.4] (-20.3c/opp) | -2.8c (-4.3c/opp) | -1.7c (-2.7c/opp) | -12.5 / -11.1 | -12.7 | +10.3c [-5.9, +23.3] |
| 2 s | 37 / 57.4 | -14.5c [-27.0, +2.1] | -2.4c (-3.8c/opp) | -1.4c (-2.1c/opp) | -13.9 / -12.2 | -14.1 | +12.1c [-4.3, +24.6] |
| 5 s | 44 / 65.8 | -11.8c [-24.7, +3.2] | -2.6c (-3.9c/opp) | -1.6c (-2.3c/opp) | -10.8 / -9.4 | -11.4 | +9.1c [-6.0, +21.8] |
| seen-late + ack | 42 / 65.2 | -11.6c | -3.2c | -2.2c | -11.1 / -10.3 | -11.3 | +8.4c [-6.7, +21.3] |
| pre-fill bound | 45 / 66.7 | -12.2c | -0.2c | +0.9c | -8.6 / -4.9 | -12.2 | +12.0c [-3.1, +24.8] |

All other-sport settled units: 108 units, 150.3 contracts, -15.4c [-23.7, -5.7], -$23.18.

### All sports

| L | Units / contracts | Maker-only SETTLED [95% CI] | Always take, no rebate | Always take, 70% rebate | Take if <= 1.00 (no reb / reb) | Always-take minus maker [CI] |
|---|---|---|---|---|---|---|
| 0.5 s | 53 / 86.2 | -7.5c [-18.3, +4.0] (-12.3c/opp) | -3.1c (-5.1c/opp) | -2.1c (-3.4c/opp) | -7.2 / -6.3 | +4.4c [-7.2, +15.2] |
| 2 s | 52 / 84.4 | -8.4c | -2.9c (-4.7c/opp) | -1.8c (-2.9c/opp) | -8.1 / -7.0 | +5.5c [-6.1, +16.8] |
| 5 s | 59 / 92.8 | -7.0c | -2.9c (-4.5c/opp) | -1.8c (-2.8c/opp) | -6.4 / -5.4 | +4.1c [-6.7, +14.9] |
| seen-late + ack | 52 / 79.2 | -9.0c | -3.0c | -2.0c | -8.7 / -8.0 | +5.9c [-6.4, +17.3] |

All settled units: 126 units, 184.3 opening contracts, -11.7c [-19.5, -3.6], -$21.63.

CIs come from resampling markets (12 four-sport markets, 59 other).

### Fee-safe opportunity frequency (no rebate; rebate in brackets)

| L | Four sports: n / <1.00 / <=0.99 / <=0.97 | All: n / <1.00 / <=0.99 / <=0.97 | Median fee-adjusted pair cost (gross before fee) |
|---|---|---|---|
| 0.5 s | 15 / 2 (3) / 2 / 0 | 53 / 4 (9) / 4 / 1 | 1.035 four (1.015); 1.025 all (1.01) |
| 2 s | 15 / 2 (4) / 2 / 0 | 52 / 4 (9) / 4 / 1 | 1.035 (1.015); 1.028 (1.01) |
| 5 s | 15 / 3 (5) / 3 / 0 (1) | 59 / 5 (12) / 5 / 1 (2) | 1.025 (1.01); 1.025 (1.01) |
| pre-fill bound | 12 / 7 (12) / 5 / 0 (2) | 57 / 20 (50) / 13 / 0 (2) | 0.995 (0.98); 1.005 (0.99) |

## Fee formula and rounding used

- **Formula.** `fee = 0.0695 x C x p x (1 - p)`, charged per taker order at the price paid for the side bought. Maker fee is 0.
- **Coefficient.**
  - The docs.polymarket.us/fees page (fetched 1 Dec 2026, and the 21 Nov capture in the scratchpad) says API taker trades from 21 Nov are charged the standard coefficient 0.0695 regardless of volume. The owner states the same.
  - The engine's `src/pmus_sports_two_sided.py:207` still defaults `PMUS_TWO_SIDED_TAKER_FEE_RATE` to 0.095, the app Tier-1 value. Production boot shows `exit.taker_fee_rate 0.095`.
  - `src/pmus_fees.py` already carries 0.0695.
- **Rounding.** Per order, to the nearest cent with banker's rounding (round half to even). The docs say: "All fees and rebates are rounded to the nearest $0.01 using banker's rounding". `src/pmus_fees.py` reproduces the published 99-row table with it.
  - For one order that walks several levels, the docs cap the total at the rounding of the cumulative exact fee. We charged that cap.
  - A 1-lot at p = 0.36-0.64 therefore pays 2c (exact 1.6-1.74c). A 2-lot pays 3c.
  - Fractional lots below about 0.3 contracts round to 0c.
- **Sensitivity** (always-take, no rebate, 2 s):
  - The engine's ceiling rounding gives four sports -4.2c instead of -3.9c, and all sports -3.2c instead of -2.9c.
  - A 0.095 coefficient gives -4.5c and -3.5c.
  - Neither changes any conclusion.
- **Rebate rounding** is not published. We credited exactly 0.70 x the rounded fee.

## 70% taker rebate: eligibility verdict

**UNCONFIRMED for our account. The docs support it; our own data neither confirms nor contradicts it.**

- **Official.** docs.polymarket.us/fees, fetched 1 Dec 2026, says:
  - "Starting at 12:01 AM ET on Saturday, November 21, 2026, all taker trades placed through the Polymarket US API will be charged a standard taker fee coefficient of 0.0695 and receive a 70% rebate on those fees. The program will run through December 31, 2026."
  - It covers straight trades only ("Combo rebates are coming soon").
  - The page does not say when the programme rebate is credited. The page's tiered taker rebates are "paid weekly".
  - Our bot trades through the signed API (`POST /v1/orders`), so by the published terms its taker trades would qualify.
- **Our data.** We have no API taker fill since 21 Nov.
  - Every order in the 22-27 Nov export and the 30 Nov tape has stage `rn1_open`, `rn1_extend` or `two_sided_complete`, and all are post-only.
  - The heartbeat recovery block shows `"taker": false`.
  - So no rebate could have been credited. The owner reports PILOT_PNL `rebates_credited` = 0 throughout; we did not re-read those lines.
  - The 14-18 Nov taker exits ($4.36 fees, $0 rebates) predate the programme.
- **Repo.** `src/pmus_fees.py` still says "THE TAKER REBATE IS NOT OURS". That refers to the volume tiers (from $250k) and predates the API programme, so it is stale on this point but not evidence either way.
- **To confirm:** place one small API taker order, then check the account activities and balance for a rebate credit (timing unknown, possibly weekly).

## Data sources and limits

**Fills.** 218 real fills, 22-30 Nov, from:

- `reward_economics_20261127/orders_fills_22_27nov.json`;
- production log exports in the scratchpad: `raw*/events.jsonl` (27-28 Nov) and `logs/*.json` (22-23 Nov);
- read-only Railway `get-logs`, kind FILL, 27 Nov 21:30Z to 1 Dec, hand-transcribed into `railway_extract_20261201.json`;
- the 30 Nov brain tape.

Settlement is public `settlementPx` for all 71 markets. The units reconcile exactly to the fills' settled P&L.

Not covered:

- Campaign 85 fills between 03:15Z and 05:01Z on 28 Nov were taken from Railway. Nothing else there is known to be missing.
- Fills before 22 Nov are excluded.

**Order books.**

- **T1, recorded public tapes** (`tonight/quotes_[ab].jsonl` for 22 Nov; `rec/cross_venue_2026112[89]_*.jsonl` for 28-29 Nov). They log a frame every 3 s, but **the US book in them changes only every ~27 s**: the median identical-frame run is 27.0 s and the p90 is 27.003 s, in both tapes, in every market. It is a round-robin poll, not a 3 s feed.
  - So the tapes cannot resolve 0.5/2/5 s. Only fresh snapshots were used, and only one four-sport unit (NBA det-atl) got a T1 quote.
  - Example: at 18:08:33Z on 28 Nov our CMich NO bids filled at 0.42/0.41, which is YES traded at 0.58-0.59. The tape still showed YES 0.51/0.515 from a snapshot taken about 11 s earlier.
  - **Depth is recorded only in T1.**
    - The 28-29 Nov tape has 3 displayed levels per side. Across 19,730 fresh four-sport snapshots the touch was under 2 contracts 3.6% of the time and under 5 contracts 5.5% of the time; all 3 levels together were under 5 contracts 0.4% of the time.
    - The 22 Nov tape has the touch size and only the sum of 3 levels.
    - For our 1-2 lot clips depth therefore rarely binds (at most a tick on a few percent of fills). This is a bound from unconditional snapshots; fills may cluster in thin moments.
- **T2, the bot's own logged YES bid/ask** (RN1_QUOTE, BEST_BID_QUOTE, SELECTED, jump_pause `new`, FILL_MARKOUT horizons). These are executable-side prices as the bot saw them, with no size.
  - The book age at fill is 3.9 s median (LATENCY_20261201).
  - Lines are logged on decision changes, so the first observation at or after t+L came a **median 5-8 s after the fill** (range 0.6-19 s), whatever L was.
  - **The 0.5 s and 2 s rows are therefore not true 0.5/2 s measurements.** They differ from the 5 s row only where an observation existed earlier.
  - The pre-fill bound row brackets the instantaneous case from the optimistic side.
- **Coverage.**
  - Four sports: 15 of 18 units have a quote at 0.5-5 s. Missing are utsa-uab, whose only observation came 0.09 s after the fill, and two CMich extends, whose tape was stale with no bot line within 10 s.
  - Other sports: 37-44 of 108 units. Most 22-27 Nov tennis, UTR and Setka fills have no book line near them.
  - Covered other-sport units lost a little less than all of them (-13c against -15c), so their taker advantage is if anything understated.
- **Seen-late latency** (fill seen late + 1.12 s median order ack) exists only for fills whose FILL line carries `seen_late_s`. That is 10 of 18 four-sport units; seen-late ranges 0.4-4.9 s.
- **Clock skew** between venue fill times, bot log times and the recorder is unmeasured; T2 uses the bot's own clock.

## How the comparison is built

- For each opportunity with opening price `p`:
  - a YES fill buys NO at `1 - YES bid`, with depth equal to the YES bid size;
  - a NO fill buys YES at the YES ask.
- The taker leg takes the whole quantity at the observed ask, walking recorded levels where depth exists.
- Any remainder stays unpaired and is valued at settlement. This happened 0 times.
- Value = `filled x (1 - p) - cost - fee (+ 0.7 x fee)`.
- Threshold variants take only when `p + (cost + net fee)/filled <= 1 - margin` (margin 0, 0.01, 0.03). Otherwise they keep the unit's actual maker-only outcome.
- **Counterfactual simplification.** Other fills are held as they happened. After a taker lock the bot would have been flat, so its later completion bid would not have rested and it might have opened again. Those knock-on fills are not modelled, in either direction.
- **Engine evidence (price comparison only, not settlement).**
  - The bot's own `recovery` counters (heartbeats 29 Nov 05:31Z and 18:14Z, identical, so historical) record 159 judged lone legs.
  - Its maker completion was cheaper than the immediate taker price (ask + fee) in 102 cases (64%) and worse in 57.
  - The median time to pair was 87 s; 95.2% paired and 8 were held to close.
  - Definition: `src/pmus_sports_two_sided.py:6236` (`improved = paid < taker_px`).

## Main caveats

1. **Small samples.**
   - The four-sport conclusion rests on 15 units in 11 markets, all of which paired. One residual of 2 contracts at -32c would cost about $0.64 against a total of $1.55.
   - The 0% unpaired rate has an upper bound of about 25% of markets, which overlaps the 21% break-even. The decision depends on the unpaired share holding below about one in five.
2. **The price evidence is mostly the bot's logged book**, seen a median 5-8 s after the fill. True 0.5 s asks are unmeasurable with the data we have. The optimistic pre-fill bound still loses in the four sports (-4.4c against maker).
3. **Depth is measured only from unconditional tape snapshots**, and for most units it is not measured at all.
4. **The rebate is unconfirmed** for our account. It changes the taker figures by about +1.1c per contract and does not flip any conclusion.
5. **Nothing here is realized for the taker path.** Only the maker-only column is settled money.
6. **Implication, analysis only, no recommendation to deploy.** In the Route B four-sport scope, maker completion (pair cap 0.97, patient) is better than an immediate taker lock. Taker completion only pays in regimes where residuals are frequent (more than about 20% of opening contracts), and those are the sports the record already says to exclude.
