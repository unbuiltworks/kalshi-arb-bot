# RN1 maker execution: why its maker fills hold value and ours do not (2026-12-05)

**Status.** Research only. No orders, no deploys, no Railway access, no credentials.

The only network access was keyless public GETs of market prints, from `data-api.polymarket.com/v2/trades`, for a stratified sample of 2,126 RN1 markets. Wallet names and profiles were not kept.

**Labels.**
- **OBSERVED**: RN1's public fills on Polymarket international. Another trader, another venue.
- **live-settled**: our 1,234 live sports fills (14–30 Nov), valued at the public settlementPx.
- **HYPOTHETICAL**: 1-share orders simulated on our PMUS recorder tape.
- **Markouts are not P&L.** RN1's results are not reconciled to its account beyond the reference report's market-level reconciliation, and rebates are excluded throughout. Nothing here is realized P&L of ours.

Evidence: `reports/evidence/rn1_maker_20261205/` (the README lists inputs, the sample and the re-run commands). Scripts: `scripts/reference_traders/rn1_*.py`. RN1 cell totals tie exactly to `reference_trader_economics_20261205.md`: maker IMB_UP +0.50 c/share, $396,515. Our totals tie to the blocker report: −$62.34; OPEN −7.48 c; EXTEND −24.49 c.

## 0. Answer first

1. **RN1's maker edge is small, and not significant at 90%.**
   - Imbalance-increasing maker fills (IMB_UP) settle at **+0.50 c/share [−0.35, +1.42]**, with CIs clustered by game.
   - All maker fills: **+0.38 [−0.07, +0.84]**.
   - What *is* robust is that its maker fills are **not adversely selected**. Against the market's own later prints, IMB_UP marks out **+0.36 c at 30 s [+0.3, +0.5]** and **+0.53 c at 60 s [+0.3, +0.8]**.
   - Ours are negative:
     - live OPEN mo30 −1.2 c and mo300 −7.4 c;
     - tape tennis touch orders at 60 s: −1.5 c (FRONT) to −2.5 c (BACK);
     - table tennis −3.8 c to −5.0 c.
2. **The gap is execution inside the same cells, not selection of cells.**
   - In the cells our lane can reach (tennis, esports and US football; in-game; price 0.20–0.92), RN1's IMB_UP *settled* value is about zero: **+0.08 c [−1.68, +1.97]**.
   - 94% of RN1's IMB_UP value ($372k of $397k) comes from outside that reach, mainly soccer favourites at 0.80 and above.
   - Restandardised to our family × price-band mix:
     - **selection gap +0.22 c [−2.21, +2.55]**: our cells are not worse cells for RN1;
     - **execution gap −5.19 c [−11.14, +0.23]**;
     - total gap −4.97 c [−10.56, −0.22].
3. **The mechanism is the fill class.**
   - 69% of RN1's maker shares (67% in our reach, 72% in in-game tennis) fill at a level that **survives** the trade.
   - Our hypothetical tape orders survive 31% of the time at the FRONT of the queue and **4% at the BACK**.
   - In both datasets the class carries the value:
     - RN1: SURVIVED − DEPLETED = **+1.49 c at 60 s [+1.03, +2.00]** and **+4.14 c settled [+1.59, +6.84]**, both halves positive;
     - our tape tennis: +0.9 c vs −2.7 c at 60 s.
   - Applying RN1's 72% survival mix to our tape's own class markouts reproduces RN1's tennis markout: −0.09 c at FRONT values and +0.49 c at BACK values, against RN1's +0.45 c. Our measured −1.54 c / −2.53 c is the 31% / 4% mix.
   - **The fill-class mix explains essentially the whole tennis markout gap.**
   - Only 36% of RN1's "survived" shares are RN1's own remaining order being hit again. The other 64% are other makers holding the level, so this is queue position and time, not only size.
4. **Sizing is rejected as a lever.**
   - Within a market, RN1's larger maker fills are *worse* per share: −0.60 c vs a size-permuted control, p 0.002, both halves.
   - Across markets, its $ allocation looks strongly positive (+10.9 return points over a cost permutation within league × type). It is **ex post**: an ex-ante size model fitted on H1 (R² 0.54 out of sample) does not improve H2 (−4.3% vs −3.7% equal weight). Its top predicted-size tercile is the *worse* one (+0.09% vs +2.77%).
5. **Nothing found here makes our sports maker lane positive.**
   - The levers that matter (being first in a surviving queue; resting size) are execution properties that no placement-time observable predicted out of sample in the earlier queue study (AUC 0.47–0.58).
   - Even full parity with RN1 in our cells is about **0 c/share settled before rebates**.
   - Ranked proposals are in §6. All are read-only tape tests. None is proposed for live use.

## 1. What is observable

**Observed from RN1's own fills (275,578; 35,325 markets):**
- side, price, size and maker/taker role;
- inventory on both sides before each fill;
- the action label (OPEN / EXTEND / COMPLETE / SWITCH_X / REOPEN);
- time since its previous fill (in the market and on the same side);
- maker/taker transitions;
- later refill at the same price within 60 s, and later completion;
- RN1's own next price.

**From gamma metadata:**
- sport family, league, market type;
- game start (so pregame vs in-play) and close time.

**From the market prints (sample of 2,097 markets with RN1 maker fills, 77,361 maker fill parts, weighted by stratum):**
- markouts at 30 / 60 / 300 / 1,800 s against a print mid;
- a spread proxy: the last ask evidence minus the last bid evidence, at most 300 s old;
- a depletion proxy: the next bid-side print within 60 s is at or above RN1's price (SURVIVED) or below it (DEPLETED);
- the taker clip in RN1's transaction;
- prior activity and momentum over 300 s;
- who was hit next at the level.

The mid uses this mapping to outcome 0:
- a taker BUY of outcome 0, or a SELL of outcome 1, is ask evidence;
- the reverse is bid evidence.

**NOT observable:**
- the order book;
- RN1's resting quotes and their size;
- cancels;
- queue position.

Depletion and spread are print proxies. "Survived" can partly be RN1's own remaining size: §3 measures that share.

## 2. Where RN1's positive maker result sits (Task 2; `rn1_maker_cells.txt`)

RN1 maker IMB_UP, settled c/share. 90% CI by game cluster, H1 / H2. "Carries" means the CI is above 0 and both halves are positive.

| Dimension | Cells that carry (✔) or drag (✘) | Reading |
|---|---|---|
| Price band | ✔ 0.80–0.92 **+2.25 [+0.39, +4.17]**; ✔ ≥0.92 **+1.35 [+0.58, +2.02]**; every band below 0.80 is about 0 | The edge is in favourites |
| Family × band | ✔ soccer 0.80–0.92 **+4.40 [+2.90, +5.73]** (+3.69 / +5.67); ✔ soccer ≥0.92 +1.58; ✔ US football ≥0.92 +2.19. Tennis: no band significant | Soccer favourites carry |
| Phase | No cell carries. In-game 0–30 min +1.76 [−0.02, +3.58]; 30–90 min −0.08; >90 min +0.11 | Mild early-game tilt |
| Band × phase | ✘ pregame < 0.20: −6.3 / −7.9 (both halves); ✔ ≥0.80 pregame and early in-game | Pregame longshots lose |
| Time to close | ✘ **< 30 min to close −3.93 [−6.13, −1.77]** (−4.16 / −3.65) | Late fills are toxic |
| Fill size (ex post) | < $500: about 0 (−0.09 without fills ≥ $500); ≥ $500: +0.88 [−0.28, +2.14] | The positive dollars come from large clips |
| Inventory state | OPEN +0.50, EXTEND +0.64, SWITCH_X −0.42, REOPEN −4.54. No unpaired-$ bucket carries | Inventory state does not separate |
| Previous role / gap / refill | All CIs span 0 | — |
| Market cost (ex post) | ✘ < $1.2k −0.65; ✔ $1.2k–12k +1.67; ≥ $12k −0.19 | Ex post: see §4 |
| **Our reach** (tennis / esports / football, in-game, 0.20–0.92) | **+0.08 [−1.68, +1.97]** (+0.35 / −0.28); OPEN +0.23; EXTEND +0.11 | **About zero** |
| Not our reach | +0.77 [−0.09, +1.62] (+0.49 / +1.20) | Holds the value |

Concentration:
- Without soccer: +0.33 [−1.17, +1.70].
- Without fills ≥ $500: −0.09.
- Without px ≥ 0.80: +0.29.

RN1's positive settled maker edge is concentrated in **segments we avoid or cannot access**:
- soccer favourites;
- large clips;
- mid-size markets (ex post).

## 3. Markouts and fill class (`rn1_markouts.txt`)

### 3.1 Markouts by population

Weighted, with 90% stratified market bootstrap CIs. mo60 is cents per share.

| Population | mo30 | mo60 | mo300 | Settled (sample) |
|---|---|---|---|---|
| RN1 IMB_UP maker | +0.36 [+0.3, +0.5] | **+0.53 [+0.3, +0.8]** | +0.47 [+0.1, +0.9] | +1.08 [−0.6, +2.8] |
| RN1 IMB_UP, our reach | +0.34 | **+0.33 [+0.1, +0.5]** | +0.02 | +1.16 [−1.5, +3.8] |
| RN1 IMB_UP, tennis in-game 0.20–0.92 | +0.39 | +0.45 [+0.1, +0.8] | +0.16 | +2.55 [−0.9, +5.9] |
| RN1 COMPLETE maker | +0.25 | +0.17 | −0.10 | −0.42 |
| Ours, tape tennis FRONT / BACK (HYPOTHETICAL) | | **−1.54 / −2.53** | | −2.66 / −2.24 |
| Ours, tape table tennis FRONT / BACK | | −3.79 / −4.99 | | |
| Ours, live OPEN (event series) | −1.20 | | −7.37 | **−7.5** (live-settled) |
| Ours, BTC5m own fills, TOUCH > 500× | | −0.58 [−1.80, +0.57] | | −0.42 |

### 3.2 Fill class (depletion proxy)

| Fill class at 60 s | RN1 share of known | RN1 mo60 | RN1 settled | Our tape tennis share (FRONT / BACK) | Tape mo60 |
|---|---|---|---|---|---|
| SURVIVED | **0.69** (our reach 0.67; tennis 0.72) | +0.97 [+0.6, +1.4] | +1.82 | **0.32 / 0.04** | +0.91 / +1.74 |
| DEPLETED | 0.31 | −0.52 [−0.8, −0.1] (our reach −1.07) | −2.33 | 0.68 / 0.96 | −2.66 / −2.72 |
| SURVIVED − DEPLETED | | **+1.49 [+1.03, +2.00]**; H1 +1.57 / H2 +1.29 | **+4.14 [+1.59, +6.84]**; H1 +5.94 / H2 +1.81 | | +3.6 (tennis FRONT) |

**Mix arithmetic (tennis, 60 s).** RN1's 72% survival times our tape's class markouts gives −0.09 c with FRONT class values and +0.49 c with BACK class values. RN1 measured +0.45 c. Our tape measured −1.54 c (FRONT) and −2.53 c (BACK). The class *mix*, not a different value per class, accounts for the gap. These are approximate: proxy definitions differ slightly between the datasets, and the venues differ.

**Who held the level.**
- After a SURVIVED fill, the next bid-side print hit RN1 again in 36% of shares: RN1's own remaining size held the level.
- In 64% it hit someone else: other makers held it.
- Fills held by others mark out better: +1.29 c vs +0.42 c at 60 s.
- RN1 therefore gets the class mostly through queue *time* (it rests at levels before the flow arrives), not only through resting size.

**Other proxies, IMB_UP.** None separates value in both halves on settlement:
- **Spread before the fill:** ≤ 1 c +0.41 at 60 s; 2 c +0.77; 3–4 c +0.07; ≥ 5 c +0.29.
- **Taker clip:** whole clip +0.27; ≥ 10× +0.75 at 60 s, but settled −3.90.
- **Activity (prints in the prior 10 min):** > 20 minus ≤ 20 is −0.32 at 60 s [−0.94, +0.24].
- **Price below the last traded bid ("deeper"):** mo60 +0.96, but mo1800 −0.50 and settled +0.31, against at-touch +1.35 settled.
- **Momentum:** fell ≥ 2 c minus rose ≥ 2 c in the prior 300 s is **+0.46 c at 60 s [+0.03, +0.95]** (H1 +0.34 / H2 +0.66). In our reach it is +1.74 c at 300 s [+0.64, +2.83], both halves. Settled +0.52 [−3.12, +4.19] (H1 −2.67 / H2 +6.00) is **not** robust.

## 4. Selection vs execution against our fills (Task 3; `rn1_vs_ours_cells.txt`)

Our 1,234 live sports fills are labelled with RN1's rules. Cells are family × price band, with RN1 restricted to moneyline (all of ours are moneylines). Table tennis (206 of our 1,172 IMB_UP contracts) has no RN1 counterpart.

| | IMB_UP | COMPLETE |
|---|---|---|
| Ours, covered cells | **−4.47 c [−9.99, +0.20]** (965 contracts) | +0.11 [−3.90, +4.77] |
| RN1, all | +0.50 | +0.10 |
| RN1 at our cell mix | +0.72 [−1.52, +2.86] | −0.72 |
| **Selection gap** | **+0.22 [−2.21, +2.55]** | −0.82 |
| **Execution gap** (in-cell) | **−5.19 [−11.14, +0.23]** | +0.83 |

Reading:
- **Completions are at parity.**
- The whole gap is in imbalance-increasing fills, inside the same cells. Examples:
  - tennis 0.40–0.60: ours −3.43, RN1 +0.73;
  - tennis 0.60–0.80: −13.84 vs +1.31;
  - football 0.40–0.60: −2.06 vs +6.63.
- "Execution" here includes everything that differs inside a cell: venue (PMUS vs international), sub-league (our ITF/UTR vs its ATP/WTA), counterparty flow, and the queue mix of §3. The markout decomposition in §3 attributes the tennis part mainly to the queue mix.
- **Our halves:**
  - H1 (era A): IMB_UP +0.48;
  - H2 (eras B and C): **−11.20**.
- **BTC5m.** RN1 has no crypto cells, so no matched comparison is possible. Our BTC5m fills show the same class gradient: level EMPTIED −5.31 c vs SURVIVED −0.43 c at 60 s (`queue_position_20261205`). The mechanism is shared.

**Transfer checks on our data:**
- **Live fills, momentum and spread** (`ours_transfer_checks.txt`): only 215 of 638 IMB_UP parts have a pre-fill quote. CIs are about ±15 c. **Inconclusive.**
- **Our recorder tape, momentum** (`tape_momentum_transfer.txt`, HYPOTHETICAL):
  - every momentum bin is negative at 60 s;
  - tennis FRONT: fell ≥ 2 c −1.70 vs rose ≥ 2 c −1.75 (no difference);
  - all sports FRONT: fell −2.38 vs rose −2.95; BACK: −3.22 vs −4.39. The direction matches RN1's, but it never changes sign.

## 5. Sizing (Task 4; `rn1_sizing.txt`)

| Test | Result | Verdict |
|---|---|---|
| S1: within-market size allocation (part sizes permuted within the market, so the mix is kept) | Maker IMB_UP gain **−0.52 (H1), −0.71 (H2) c/share**, p 0.002 each. Larger fills are worse. | RN1 does **not** size up where fills are better. Maker size is set by the taker, and big takers are better informed. |
| S2: across-market commitment (costs permuted within league × type × half) | $-weighted return +1.05% vs permuted −9.87%; gain +10.9 points, p 0.002, both halves | Large, but **ex post**: markets where RN1 kept filling are those where the price did not run through it |
| S3: ex-ante size model (fit on H1 using league, type, phase, band and first-fill $; test on H2) | OOS R² 0.54. H2 return weighted by prediction −4.31% vs equal −3.74%. Top predicted tercile +0.09% vs bottom +2.77%. | **Rejected.** Size is predictable, but the predicted size does not pick better markets. |
| S4: fill-size bands by half | $0–500: about 0 in both halves; $500–2k: −0.00 / +1.20; ≥ $2k: +2.13 / +0.27 | Halves disagree |
| S5: first-fill 300 s markout → value of later adds | Favourable − adverse −1.02 c (null [−4.9, +4.1], p 0.70) | **Rejected.** No "stop after an adverse first fill" signal. |

## 6. Implemented vs lacking (Task 5)

Engine: `src/pmus_sports_two_sided.py` with `src/pmus_rn1_replica.py`. BTC5m: `src/l5_btc5m_controller.py` on `origin/claude/l5-btc5m-own-ledger-pending-1796420260`.

| RN1 behaviour | Sports engine | BTC5m controller | Measured to matter? |
|---|---|---|---|
| Maker-first, post-only (88% maker) | **Yes** (taker off) | **Yes** | Yes. RN1 taker +0.02 c after fees. |
| Rests both sides, in-game | **Yes** (RN1 replica) | **Yes** (straddle) | Not separable |
| Same-side EXTEND accumulation | **Yes** (EXTEND_EV / edge gate) | **Yes** (trajectory adds) | RN1 EXTEND +0.64, n.s. Ours −24.5. |
| Patient priced completion, pair cap | **Yes** (0.97 / 0.96) | **Yes** (0.96 + depth cap) | Completions at parity (§4) |
| Price band, no pregame longshots | **Yes** (PX 0.20–0.92; pregame off) | entry bid min/max | **Yes.** RN1 pregame < 0.20: −6 to −8 c in both halves. |
| Late-game / near-close cutoff | **Yes** (`LATE_CUTOFF`) | late-extend cutoff (default off) | **Yes.** RN1 < 30 min to close: −3.93 c, both halves. |
| **Fills at levels that survive (69%)** | **No.** 1–2 contract clips that join the back of the queue: 4% survive on the tape | No (TOUCH > 500× queue ahead) | **Yes, the main gap.** +1.5 c at 60 s; +4.1 c settled. |
| Queue time / holding priority | Partial: `RN1_NET_HOLD_S` keeps resting bids; `JOIN_TOUCH` default off | `join_ticks`, reprice rules | Cannot be measured on the current tape (no sports book deltas) |
| Large resting size | No (QTY 2) | No | Explains 36% of survival. Contrary to the owner's order (frequency before size). |
| Size up where edge is better | Adaptive size (default off) | payoff sizing | **No.** RN1 does the opposite within markets; not predictable ex ante. Keep off. |
| Concurrency (median 21 markets) | Max 3 | 1 | Multiplier only. Not now. |
| Soccer favourites ≥ 0.80 maker | Soccer supported (`RN1_SOCCER`, off); no favourite preference | n/a | RN1's main carrying cell (+4.40 c). Untested on PMUS. |
| Buy after falls, not rallies (short horizon) | **No.** `TF_FALLING_S` / `ACQ_TREND` (off) block adds while the *fair* falls, which is the opposite direction | No | RN1 +0.46 c at 60 s. Not sign-changing on our tape. |
| Replenish at the same price | **Yes** (60 s cooldown) | Yes | No (rejected earlier) |
| Sharper fair value | Edge gate needs the intl fair; `LIVE_FAIR` off | Fair p | Not measured here |
| Maker rebates ($148k, 30 days) | Not earned at our tier | — | Excluded from every figure |

## 7. Proposals, ranked (Task 6)

All of these are read-only tape tests. None is proposed for live use. Frequency, capacity and capital use our 14–30 Nov live run:
- about 73 IMB_UP contracts/day and 63 COMPLETE contracts/day;
- $68/day deployed;
- per-market caps $8–12 and a $16 campaign cap.

At these clips, **every +1 c/contract on IMB_UP is about $0.7/day**. The $480/day target is out of reach of any execution fix at this size.

| # | Change | Expected effect [CI] | Frequency | Capacity / capital | Read-only validation on our tape |
|---|---|---|---|---|---|
| **1** | **Queue-time maker: quote only where we are first at a level, and keep the priority.** Post at a level before it is joined (the level is new, or we have held it since it formed). No cancel/replace while the touch is within 1 tick. Never join behind a displayed queue. | Tape tennis FRONT − BACK at 60 s: **+0.99 c** (−1.54 [−2.26, −0.98] vs −2.53 [−3.29, −1.92]); TT +1.2; props +0.4. **Ceiling at RN1's survival mix: about +2.4 c vs BACK.** Neither reaches > 0 on the current tape. | P(fill ≤ 300 s): FRONT 0.53 vs BACK 0.44. Contracts/day unchanged or higher. | Unchanged ($8–12 per market) | Needs the raw sports book deltas (blocker report §5.2: export or add sports slugs to the BOOK/LADDER filter; owner approval). Then run a queue-ahead fill model with real cancels, and report the SURVIVED share, mo60 and settled by family, against volume-calibrated random-placement controls and a time split. **Go/no-go:** FRONT mo60 ≥ 0 with CI > −0.5 in both halves; otherwise the sports maker lane stays locked. |
| 2 | **No IMB_UP add after the bought side rose ≥ 0.5 c in the prior 300 s** (RN1's momentum asymmetry) | RN1: +0.46 c at 60 s [+0.03, +0.95]; our reach +1.74 c at 300 s [+0.64, +2.83]; settled not robust. Our tape all sports: +0.57 (FRONT) / +1.17 (BACK) at 60 s; tennis 0. **It does not change the sign.** | Removes about 45% of IMB_UP placements | Frees capital | Pre-register on the next ≥ 2 tape days: the same split by family, FRONT/BACK and halves, with a random gate removing the same share. Pass only if the gain is > 0 in both halves and above 90% of random gates. |
| 3 | **Soccer favourites 0.80–0.92 maker** (RN1's main carrying cell) | RN1: +4.40 c [+2.90, +5.73], both halves. Transfer is unknown. Our soccer: 19 contracts, −32.8 c. The BTC5m favourite-maker check was −2.9 to −7.7 c. | PMUS soccer listing: thin | Small | Add soccer moneyline slugs to the recorder. Run HYPOTHETICAL FRONT/BACK touch orders ≥ 0.80 settled at public settlementPx, ≥ 300 fills, halves. **Low prior.** |
| 4 | **Keep the near-close and pregame-longshot exclusions** | RN1: −3.93 c (< 30 min to close) and −6 to −8 c (pregame < 0.20) | — | — | Already implemented. No change. |
| ✘ | Rejected fast | Size-up / adaptive size (S1, S3); stop-after-adverse-first-fill (S5); activity or spread gates (§3; our OS gate rejected earlier); family re-weighting inside our reach (RN1 about 0 in every reachable family); placement-time queue gates (AUC 0.47–0.58, earlier study) | | | — |

## 8. Caveats

- **The sample.** Markouts come from a stratified 2,126-market sample. Settled values in the sample are noisier than the full-population cells of §2: IMB_UP +1.08 in the sample vs +0.50 in the population.
- **Different venues.** RN1 trades Polymarket international (ATP/WTA, soccer). We trade PMUS (ITF/UTR, table tennis). The in-cell "execution" gap includes venue and sub-league effects.
- **Proxies.** Depletion and spread are print proxies, and their definitions differ slightly from the tape study's. A print mid lags the book.
- **Selection of the trader.** RN1 was chosen because it looked profitable. Within-RN1 controls cannot remove that.
- **Rebates excluded.** RN1's maker rebates (+$148k over 30 days) are excluded throughout. RN1 is not reconciled beyond the reference report.
