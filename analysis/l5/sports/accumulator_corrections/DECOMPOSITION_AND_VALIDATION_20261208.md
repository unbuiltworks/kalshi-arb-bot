# Sports accumulator corrections: volume or price? (8 Dec 2026)

REPLAY / THEORETICAL. Offline. Nothing deployed, armed or approved. No figure
here is realized. Continues `ACCUMULATOR_CORRECTIONS_20261208.md` on
`dev/sports-accumulator-corrections`.

**Result in one line: the 91.3% held-out loss cut of the combined 1–5 arm is
100.7% reduced volume and −0.7% price. Per contract the combined arm lost
slightly more than the baseline (−3.3c against −3.0c). No configuration has
positive per-contract economics on the held-out day.**

## 1. Method

- No new tuning and no new arm. `decompose_columns.py` reruns the eight
  configurations of `replay_corrections_result.json` with the unchanged
  simulator and the 21 Nov chosen values, only to extract columns the
  published file lacks. It asserts every net and fill count equals the
  published file. Output: `decompose_columns_result.json`.
- Contracts = filled contracts, YES plus NO. Capital total = acquisition
  cost including fees, summed over the slate. Capital peak = the largest
  single-market cost (a live campaign runs one market at a time, and nothing
  is sold before settlement).
- Decomposition against BASE of the same day and envelope:
  - volume-only expectation = BASE net per contract × the arm's contracts;
  - from volume = volume-only expectation − BASE net;
  - from per-contract = arm net − volume-only expectation.
- The per-contract part is split once more, with BASE restricted to the
  markets the arm traded: market mix (the arm traded markets where BASE
  itself did better or worse per contract) and within market (same markets,
  different orders).
- Reward qualification: markets and filled contracts in a market with a live
  liquidity programme, and with a programme whose target size is ≤ 10,000
  (correction 5's bound). 28 Nov uses the recorded programme snapshot.
  **21 Nov has no snapshot: it uses a sport-median proxy, so every traded
  21 Nov market shows a programme. Treat the 21 Nov reward columns as a
  proxy.** Being in a programme market is necessary, not sufficient. Rewards
  credited on these markets: **$0** in every row.
- All caveats of the first report hold: two days, in-play tapes only, strict
  through-fills, slate sums, not a campaign P&L.

## 2. Decomposition, live envelope (2 contracts, $6, unpaired ≤ $1)

Held-out day, BASE: 749 contracts, −22.71, **−3.03c per contract**.

- **Combined 1–5 (−22.71 → −1.97, +20.74):** volume +20.89, per-contract
  −0.15. It traded 60 contracts against 749. Within the same five markets it
  did $1.55 better than BASE; those five markets are themselves worse than
  the slate (BASE −5.9c per contract there), which costs $1.70.
- **5 Reward selection alone (+19.25):** volume +20.92, per-contract −1.67.
  It is a market filter: the within-market effect is exactly 0.
- **1 Opening selection (+9.61):** volume +7.64, per-contract +1.97
  (−2.6c against −3.0c). On 21 Nov the per-contract part is negative
  (−2.30), and at research size it is negative on both days.
- **4 Taker completion (+4.75):** volume −3.00 (it trades more), per-contract
  **+7.75** (−2.1c against −3.0c), after $5.01 of fees. The largest
  per-contract gain of any arm in this envelope, on both days. At research
  size it reverses on both days (28 Nov −10.68, 21 Nov −7.27).
- **3 Execution:** per-contract +3.28, wiped out by −4.85 of extra volume.
- **2 Inventory skew:** per-contract −2.59 held out. Noise.
- **Combined 1–4 (+10.46):** volume +3.76, per-contract +6.70, almost all of
  it the taker.

No arm has a positive per-contract effect on both days and both envelopes.
Reward selection and combined 1–5 are negative in all four.

### 2a. 28 Nov (held out)

| Config | Net $ | Change vs BASE | Volume-only expectation | From volume | From per-contract | of which market mix | of which within market |
|---|---|---|---|---|---|---|---|
| 1 Opening selection | −13.10 | +9.61 | −15.07 | +7.64 | +1.97 | +1.36 | +0.61 |
| 2 Inventory skew | −25.18 | −2.47 | −22.59 | +0.12 | −2.59 | 0.00 | −2.59 |
| 3 Execution | −24.28 | −1.57 | −27.56 | −4.85 | +3.28 | 0.00 | +3.28 |
| 4 Taker completion | −17.96 | +4.75 | −25.71 | −3.00 | +7.75 | 0.00 | +7.75 |
| 5 Reward selection | −3.46 | +19.25 | −1.79 | +20.92 | −1.67 | −1.67 | 0.00 |
| Combined 1–4 | −12.25 | +10.46 | −18.95 | +3.76 | +6.70 | +0.84 | +5.86 |
| Combined 1–5 | −1.97 | +20.74 | −1.82 | +20.89 | −0.15 | −1.70 | +1.55 |

### 2b. 21 Nov (tuned)

BASE: 272 contracts, −6.81, −2.50c per contract.

| Config | Net $ | Change vs BASE | Volume-only expectation | From volume | From per-contract | of which market mix | of which within market |
|---|---|---|---|---|---|---|---|
| 1 Opening selection | −6.06 | +0.75 | −3.76 | +3.05 | −2.30 | −1.97 | −0.34 |
| 2 Inventory skew | −2.31 | +4.50 | −7.04 | −0.23 | +4.73 | 0.00 | +4.73 |
| 3 Execution | −3.39 | +3.42 | −9.61 | −2.80 | +6.22 | 0.00 | +6.22 |
| 4 Taker completion | +5.63 | +12.44 | −8.21 | −1.40 | +13.84 | 0.00 | +13.84 |
| 5 Reward selection | −1.92 | +4.89 | −0.48 | +6.33 | −1.44 | −1.44 | 0.00 |
| Combined 1–4 | −3.54 | +3.27 | −4.43 | +2.38 | +0.89 | +2.77 | −1.88 |
| Combined 1–5 | −0.53 | +6.28 | −0.20 | +6.61 | −0.33 | −0.38 | +0.05 |

Nets are summed from unrounded per-market values, so some differ by one cent
from the first report (BASE 21 Nov −6.81 here, −6.80 there).

### 2c. Research envelope (5/15 contracts, $12)

28 Nov (held out). BASE: 1,608 contracts, −23.52, −1.46c per contract.

| Config | Net $ | Change vs BASE | Volume-only expectation | From volume | From per-contract | of which market mix | of which within market |
|---|---|---|---|---|---|---|---|
| 1 Opening selection | −19.69 | +3.83 | −14.58 | +8.94 | −5.11 | +11.15 | −16.25 |
| 2 Inventory skew | −27.88 | −4.36 | −23.45 | +0.07 | −4.43 | 0.00 | −4.43 |
| 3 Execution | −59.20 | −35.68 | −28.16 | −4.64 | −31.04 | 0.00 | −31.04 |
| 4 Taker completion | −37.74 | −14.22 | −27.06 | −3.54 | −10.68 | 0.00 | −10.68 |
| 5 Reward selection | −2.70 | +20.82 | −1.78 | +21.74 | −0.92 | −0.92 | 0.00 |
| Combined 1–4 | −36.85 | −13.33 | −20.58 | +2.94 | −16.27 | +6.27 | −22.54 |
| Combined 1–5 | −7.12 | +16.40 | −1.87 | +21.65 | −5.25 | −0.96 | −4.29 |

21 Nov (tuned). BASE: 624 contracts, +5.91, +0.95c per contract.

| Config | Net $ | Change vs BASE | Volume-only expectation | From volume | From per-contract | of which market mix | of which within market |
|---|---|---|---|---|---|---|---|
| 1 Opening selection | −5.92 | −11.83 | +3.01 | −2.90 | −8.93 | −0.80 | −8.14 |
| 2 Inventory skew | +14.51 | +8.60 | +5.79 | −0.12 | +8.72 | 0.00 | +8.72 |
| 3 Execution | −6.38 | −12.29 | +7.72 | +1.81 | −14.10 | 0.00 | −14.10 |
| 4 Taker completion | −0.43 | −6.34 | +6.84 | +0.93 | −7.27 | 0.00 | −7.27 |
| 5 Reward selection | −5.36 | −11.27 | +0.41 | −5.50 | −5.77 | −5.77 | 0.00 |
| Combined 1–4 | −1.17 | −7.08 | +4.26 | −1.65 | −5.43 | +13.13 | −18.57 |
| Combined 1–5 | −0.91 | −6.82 | +0.19 | −5.72 | −1.10 | −1.19 | +0.09 |

## 3. Configuration tables

Columns: contracts (fills, of which taker); capital total / peak; net; net
per contract; residual $ (per residual contract); matched $ (average pair
cost); taker fees; programme markets / contracts; target ≤ 10,000 markets /
contracts. Rewards credited: $0 in every row.

### 3a. Live envelope, 28 Nov (held out)

| Config | Contracts (fills, taker) | Capital $ total / peak | Net $ | Net per contract | Residual $ (per residual contract) | Matched $ (pair cost) | Taker fees $ | Programme: markets / contracts | Target ≤ 10k: markets / contracts |
|---|---|---|---|---|---|---|---|---|---|
| BASE | 749 (443, 0) | 342.72 / 6.00 | −22.71 | −3.0c | −23.27 (−14.1c) | +0.56 (0.998) | 0.00 | 39 / 390 | 5 / 59 |
| 1 Opening selection | 497 (275, 0) | 238.09 / 6.00 | −13.10 | −2.6c | −8.21 (−10.9c) | −4.89 (1.023) | 0.00 | 33 / 287 | 5 / 54 |
| 2 Inventory skew | 745 (429, 0) | 350.18 / 6.00 | −25.18 | −3.4c | −22.84 (−16.9c) | −2.33 (1.008) | 0.00 | 39 / 403 | 5 / 62 |
| 3 Execution | 909 (535, 0) | 418.28 / 6.00 | −24.28 | −2.7c | −22.85 (−12.8c) | −1.43 (1.004) | 0.00 | 41 / 490 | 5 / 61 |
| 4 Taker completion | 848 (602, 268) | 404.96 / 6.00 | −17.96 | −2.1c | −16.85 (−16.5c) | +3.90 (0.990) | 5.01 | 39 / 447 | 5 / 60 |
| 5 Reward selection | 59 (39, 0) | 28.46 / 6.00 | −3.46 | −5.9c | −3.68 (−40.9c) | +0.22 (0.991) | 0.00 | 5 / 59 | 5 / 59 |
| Combined 1–4 | 625 (439, 208) | 307.25 / 6.00 | −12.25 | −2.0c | −8.79 (−18.7c) | +0.35 (0.999) | 3.81 | 39 / 395 | 5 / 60 |
| Combined 1–5 | 60 (45, 20) | 28.96 / 6.00 | −1.97 | −3.3c | −2.11 (−26.4c) | +0.56 (0.979) | 0.41 | 5 / 60 | 5 / 60 |

### 3b. Live envelope, 21 Nov (tuned; reward columns are a proxy)

| Config | Contracts (fills, taker) | Capital $ total / peak | Net $ | Net per contract | Residual $ (per residual contract) | Matched $ (pair cost) | Taker fees $ | Programme: markets / contracts | Target ≤ 10k: markets / contracts |
|---|---|---|---|---|---|---|---|---|---|
| BASE | 272 (157, 0) | 121.80 / 6.00 | −6.81 | −2.5c | −9.59 (−16.5c) | +2.78 (0.974) | 0.00 | 33 / 272 | 3 / 19 |
| 1 Opening selection | 150 (82, 0) | 74.05 / 6.00 | −6.06 | −4.0c | −4.03 (−20.2c) | −2.02 (1.031) | 0.00 | 18 / 150 | 1 / 11 |
| 2 Inventory skew | 281 (159, 0) | 125.31 / 6.00 | −2.31 | −0.8c | −7.22 (−13.6c) | +4.92 (0.957) | 0.00 | 33 / 281 | 3 / 19 |
| 3 Execution | 384 (226, 0) | 171.38 / 5.99 | −3.39 | −0.9c | −0.07 (−0.1c) | −3.32 (1.023) | 0.00 | 42 / 384 | 3 / 21 |
| 4 Taker completion | 328 (227, 100) | 157.37 / 6.07 | +5.63 | +1.7c | +2.49 (+8.3c) | +4.96 (0.967) | 1.82 | 33 / 328 | 3 / 24 |
| 5 Reward selection | 19 (11, 0) | 8.92 / 5.80 | −1.92 | −10.1c | −1.61 (−32.3c) | −0.31 (1.044) | 0.00 | 3 / 19 | 3 / 19 |
| Combined 1–4 | 177 (125, 61) | 89.53 / 6.00 | −3.54 | −2.0c | −2.51 (−50.3c) | +0.12 (0.999) | 1.14 | 25 / 177 | 1 / 8 |
| Combined 1–5 | 8 (6, 3) | 4.53 / 4.53 | −0.53 | −6.6c | 0.00 (n/a) | −0.46 (1.115) | 0.07 | 1 / 8 | 1 / 8 |

### 3c. Research envelope (5/15 contracts, $12), 28 Nov (held out)

| Config | Contracts (fills, taker) | Capital $ total / peak | Net $ | Net per contract | Residual $ (per residual contract) | Matched $ (pair cost) | Taker fees $ | Programme: markets / contracts | Target ≤ 10k: markets / contracts |
|---|---|---|---|---|---|---|---|---|---|
| BASE | 1608 (391, 0) | 721.52 / 12.00 | −23.52 | −1.5c | −41.87 (−11.0c) | +18.35 (0.970) | 0.00 | 39 / 860 | 5 / 122 |
| 1 Opening selection | 997 (218, 0) | 465.69 / 11.98 | −19.69 | −2.0c | −20.35 (−13.0c) | +0.66 (0.998) | 0.00 | 33 / 595 | 5 / 102 |
| 2 Inventory skew | 1603 (365, 0) | 727.88 / 12.00 | −27.88 | −1.7c | −44.22 (−13.1c) | +16.33 (0.974) | 0.00 | 39 / 863 | 5 / 121 |
| 3 Execution | 1925 (486, 0) | 859.20 / 12.00 | −59.20 | −3.1c | −61.79 (−11.9c) | +2.60 (0.996) | 0.00 | 41 / 1035 | 5 / 124 |
| 4 Taker completion | 1850 (433, 168) | 835.74 / 12.13 | −37.74 | −2.0c | −49.94 (−12.6c) | +21.86 (0.970) | 9.66 | 39 / 979 | 5 / 125 |
| 5 Reward selection | 122 (32, 0) | 56.70 / 11.99 | −2.70 | −2.2c | −4.75 (−15.8c) | +2.06 (0.955) | 0.00 | 5 / 122 | 5 / 122 |
| Combined 1–4 | 1407 (335, 149) | 675.85 / 12.00 | −36.85 | −2.6c | −35.82 (−22.2c) | +6.95 (0.989) | 7.98 | 39 / 885 | 5 / 128 |
| Combined 1–5 | 128 (36, 13) | 58.12 / 11.95 | −7.12 | −5.6c | −9.39 (−36.1c) | +3.03 (0.941) | 0.76 | 5 / 128 | 5 / 128 |

### 3d. Research envelope, 21 Nov (tuned; reward columns are a proxy)

| Config | Contracts (fills, taker) | Capital $ total / peak | Net $ | Net per contract | Residual $ (per residual contract) | Matched $ (pair cost) | Taker fees $ | Programme: markets / contracts | Target ≤ 10k: markets / contracts |
|---|---|---|---|---|---|---|---|---|---|
| BASE | 624 (145, 0) | 266.09 / 12.00 | +5.91 | +0.9c | −7.33 (−4.3c) | +13.24 (0.941) | 0.00 | 33 / 624 | 3 / 43 |
| 1 Opening selection | 318 (66, 0) | 146.93 / 11.98 | −5.92 | −1.9c | −7.18 (−15.6c) | +1.25 (0.991) | 0.00 | 18 / 318 | 1 / 20 |
| 2 Inventory skew | 611 (139, 0) | 267.49 / 12.00 | +14.51 | +2.4c | +7.18 (+4.2c) | +7.33 (0.967) | 0.00 | 33 / 611 | 3 / 43 |
| 3 Execution | 815 (207, 0) | 347.38 / 12.00 | −6.38 | −0.8c | −7.22 (−2.7c) | +0.84 (0.997) | 0.00 | 42 / 815 | 3 / 45 |
| 4 Taker completion | 722 (165, 70) | 341.43 / 12.00 | −0.43 | −0.1c | −5.89 (−6.4c) | +8.85 (0.972) | 3.39 | 33 / 722 | 3 / 50 |
| 5 Reward selection | 43 (9, 0) | 20.36 / 11.00 | −5.36 | −12.5c | −4.28 (−32.9c) | −1.08 (1.072) | 0.00 | 3 / 43 | 3 / 43 |
| Combined 1–4 | 450 (94, 43) | 213.17 / 11.99 | −1.17 | −0.3c | −7.70 (−21.4c) | +9.05 (0.956) | 2.52 | 25 / 450 | 1 / 20 |
| Combined 1–5 | 20 (4, 2) | 10.91 / 10.91 | −0.91 | −4.5c | 0.00 (n/a) | −0.75 (1.075) | 0.16 | 1 / 20 | 1 / 20 |

Notes on the tables:

- The taker arm's capital peak of $6.07 (live) and $12.13 (research) is the
  replay's taker filling 3 s after the decision. No taker is wired into the
  engine; the engine's `final_gate` is the binding cap.
- Residual per residual contract is the loss on unmatched inventory. It is
  the dominant loss in every held-out row: 28 Nov BASE −23.27 of −22.71.
- Pair margins are near zero or negative in the live envelope (pair cost
  0.98–1.02). The matched leg is not where the money is lost.

## 4. What the three levers are worth

**Opening-leg selection.** A fair-value opening gate is mostly a volume cut
(80% of its held-out gain), and its per-contract part changes sign across
days and envelopes. The engine's best-bid path already applies a stricter
form: conservative fair − price − fee − $0.01 ≥ $0.01, and no fair means
nothing new (`best_bid_admit`). Nothing to add. A blanket
reachable-0.96-pair opening gate is not proposed.

**Reward eligibility.** It does not improve the trading result per contract
(−5.9c in the five eligible 28 Nov markets against −3.0c for the slate, on
59 contracts). What it does:

- removes 92% of the contracts, all of them in markets where the missing
  term of the P&L, a credited reward, cannot exist (40 of 84 markets had no
  programme) or is out of reach of a small account (39 with targets of
  86,000–103,000);
- leaves the only markets in which that term can be measured.

Rewards cannot be replayed: a credit needs our own resting order and comes
from the venue's earnings record days later. Credited on these markets: $0.
This is the one lever a shadow cannot measure and a small live run can.

**Selective taker completion.** The only lever with a held-out per-contract
gain in the live envelope (+0.9c per contract; residual −23.27 → −16.85 for
$5.01 of fees). Against it: the gain reverses at research size on both days;
the chosen bound (floor after ≥ −$1) admits loss-locking completions; the
arm is still −2.1c per contract. It needs a taker order path and a separate
taker authorization. The correction below does not require it and it is not
wired.

## 5. The smallest correction: reward-eligible opening gate

**One refuse-only check on the opening leg: a new-exposure bid is admitted
only in a market with a live liquidity programme, paying now, whose target
size is ≤ 10,000.** Maker only. The side that completes held inventory is
never gated. Nothing else changes: the engine's own fair admission, sizing,
pricing, caps, stop and locks stay as they are.

Why this one:

- It is the smallest change that removes most of the measured loss (the
  volume part, about $21 of $22.71 on the held-out slate).
- It is the only one of the three levers that turns the campaign into a
  measurement of something not yet known: reward credited per contract-hour
  rested, against the trading loss per contract filled.
- It needs no taker and no new order type. It can only withhold or withdraw
  an opening bid.
- The bound is the one fixed a priori in the first report. It was not tuned.

Inside the 7 Dec scope (NBA, NHL, CFB, CBB moneylines with a fresh fair) the
bound admits NHL (live target 8,000 in the 28 Nov snapshot) and the
small-programme CFB games (4,500). It refuses NBA (75,000), large CFB
(86,000–103,000) and CBB (no programme). Table tennis and ITF
(4,800–7,500) fit the bound but are outside the 7 Dec scope; adding them is
a separate owner decision.

**Honest position.** Per-contract trading economics are negative on the
held-out day for this configuration (−5.9c for reward selection alone,
−3.3c for combined 1–5) and for every other one. The gate is not expected to
make trading profitable. A bounded live validation would measure:

1. reward credited ($, from the venue earnings record) per eligible market
   and per contract-hour rested: the term that is $0 in every replay row;
2. settled trading result per filled contract in eligible markets, split
   into matched and residual. Break-even needs a credited reward of roughly
   3–6c per filled contract;
3. the real maker fill rate, with queue fills the strict replay excludes.

**Maximum loss.** The existing campaign stop: **$3.00**, counting resting
orders. Campaign spend cap $15, unpaired $2, one market at a time, $6 per
market. None of these changes. Replay expectation for a campaign of this
size: a trading loss of a few tens of cents to about $2, and a credited
reward that is unknown and may be $0.

Wiring, flags, bounds, stop conditions and rollback:
`deploy/SPORTS_LIVE_VALIDATION_1.md`.
