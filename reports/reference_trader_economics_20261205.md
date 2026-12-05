# Reference traders: where their money comes from, and what we do not do (2026-12-05)

**Status.** Research only. No orders, no deploys, no Railway reads or variable changes. The only
network access was a keyless public top-up of gamma market metadata (outcomes, start and close
times) for markets already in the RN1 and Bonereaper datasets.

**Labels.**
- **OBSERVED**: computed from public fills, redemptions and credit rows.
- **RECONCILED**: a market's computed payout (shares × the venue's final price) equals the
  wallet's own REDEEM (+MERGE) cash within $0.50 or 0.5%, or a market whose held side lost and
  that has no redemption.
- **PLATFORM**: the venue's own P&L series. Its identities hold, but it is a claim, not a
  reconciliation to fills.
- **UNRECONCILED**: everything else.
- **HYPOTHETICAL**: orders simulated against our venue's recorded quotes.

None of these figures is our P&L. Every trader studied here was chosen because they looked
successful (see §6).

Evidence: `reports/evidence/reference_traders_20261205/` (README lists inputs and re-run
commands). Scripts: `scripts/reference_traders/`.

## 0. Answer first

1. **Money decomposition, per trader:**
   - **RN1 (sports, 30 days).** Trading **+$432k** on $61.2M = matched pairs **+$949k** −
     residual **−$382k** − fees **−$136k**. Incentives add **+$270k** (maker rebate $148k, taker
     rebate $71k, rewards $51k). The pair component is the only one clearly different from zero.
     The trading total's 95% CI spans zero.
   - **Bonereaper.** Negative trading in all three samples: −$12.7k, −$18.8k, and the platform's
     lifetime −$150k. Pairs cost him **$1.03–1.11**, so his matched-pair component is
     *negative*. Rebates (lifetime $656k) are the business.
   - **0x8dxd.** The venue reports +$2.05M of trading, almost all from a Dec 2025–Mar 2026
     two-sided maker era. That era cannot be reconciled to fills (SPLIT-funded cost basis).
     The one fill-reconciled era (Aug 2026, 97–99c favourites) lost **−$546**.
   - **k9Q2 and 0x1f0e.** No data exists in any branch.
2. **Our loss mechanism is not unique to us.**
   - Bonereaper's maker fills that *increase* imbalance, priced below 0.5 (Aug 2026, crypto
     up/down), lose **4–7c/share in both halves**. Our sports OPEN/EXTEND fills lose −7.5c and
     −24.5c; our BTC5m completion legs lose −1.9c.
   - RN1 is the exception: its imbalance-increasing maker fills are **+0.50c [−0.48, +1.55]**,
     with both halves positive.
   - No sequence feature in RN1's data separates its winners from its losers ex ante (§4).
     RN1's advantage is in *which fills it gets*, not in how it sequences them. That is
     consistent with the earlier finding that RN1 has a sharper fair value.
3. **Gap list.** No behaviour clears the bar of "measured contribution, agreement across
   halves, plausible transfer, and not already rejected". Ranked candidates (§5):
   - (1) Selective **taker buys of favourites ≥ 0.80 with a fair-value gate**. RN1: +5.5c/share,
     both halves, $111k. This needs a fair-value source and an owner exception to maker-first.
   - (2) **Family allocation away from tennis**. RN1 loses in tennis (−0.90%, pairs −$98k) and
     earns in soccer, esports and US football/basketball. No single family's CI excludes zero.
   - (3) **Maker accumulation of the ≥ 0.90 favourite**. Positive for RN1 and for Bonereaper in
     November; negative for Bonereaper in August. **Rejected for BTC5m on our own tape today:**
     −2.9c to −7.7c/share, both halves (§5, G3).
   - Rejected fast: merges/capital recycling, sells before settlement, replenishment, generic
     taker use, pair-chasing above $1, and every ex-ante entry feature tested.

## 1. Data actually available

| Trader | Venue / markets | Sample used | Fills | Markets kept | Maker/taker label |
|---|---|---|---|---|---|
| **RN1** `0x2005…75ea` | Polymarket intl, sports (in-game) | 2026-10-22..11-21; games starting ≥ 10-23 12:00Z and closed inside the window | 275,578 | 35,325 | fee > 0 ⇔ taker. The takerOnly feed agrees on all 274,695 rows. |
| **Bonereaper** `0xeebd…ba30`, Nov | Polymarket intl, BTC 5m | 2026-11-16 23:04Z..11-20 19:34Z | 63,214 | 1,143 | fee > 0 (86.7% taker by $) |
| **Bonereaper**, Aug | BTC/ETH/SOL/XRP 5m/15m/1h/4h | 2026-08-30 01:24Z..08-31 01:47Z, continuous stretches only | 46,332 | 1,427 | fee > 0. The takerOnly feed agrees on 48,205 of 48,299 rows. |
| **Bonereaper**, Mar | BTC/ETH 5m/15m (maker era) | 2026-03-25, 2.5 h slice | 5,199 | 72 | all maker (no fees) |
| **0x8dxd** `0x63ce…ba9a` | Polymarket intl, BTC 5m/15m | raw tape not on disk (>100 MB, gitignored) | — | — | quoted from committed analyses |
| **k9Q2**, **0x1f0e** | — | **no data anywhere** (all 818 refs checked; `34782ca14` records the same) | — | — | — |

- Book depth is not available for any reference sample. **Order size vs depth, resting size,
  cancels and queue position are UNOBSERVABLE.** Rows are fills, and a maker fill's size is set
  by the incoming order.
- "Replenishment" below is a proxy: a maker fill on the same side, at the same price, within
  60 s of the previous one. It cannot tell a refilled order from a large order filled in parts.

## 2. Money decomposition (full table: `money_table.md`)

The method is average-cost, per market: net = matched-pair P&L + residual P&L − fees. This
identity holds exactly and is asserted for every market. Merges are cash timing inside the
matched pairs, not extra profit.

| Component | RN1, 30 d | Bonereaper Nov, 4 d | Bonereaper Aug, 1 d | Bonereaper Mar, 2.5 h | 0x8dxd |
|---|---:|---:|---:|---:|---:|
| Cost (USD) | 61.2M | 2.69M | 0.61M | 0.11M | — |
| Matched-pair P&L | **+949,302** (pair 0.9744; CI +708k..+1.18M) | **−134,121** (pair 1.107) | −10,232 (pair 1.027) | −2,708 (pair 1.037) | pair 0.947 BTC5m — **UNRECONCILED** (SPLIT) |
| Residual P&L, settled | −381,785 (residual won 49.1%) | +160,963 (won 76.6%) | −1,298 (won 56.1%) | +6,102 | +0.45c/unit — **UNRECONCILED** |
| Sells before settlement | 0 (no SELL rows) | 0 | 0 | 0 | 17.3% of March fills were sells — UNRECONCILED |
| Fees | −135,568 | −39,543 | −7,292 | 0 | −322,415 net of refunds (PLATFORM, lifetime) |
| **Trading net** | **+431,949** (CI −259k..+1.08M) | **−12,701** (CI −34k..+9k) | **−18,822** (CI −29k..−9k) | +3,394 | **+2,050,433** lifetime, PLATFORM; Aug era **−546** RECONCILED |
| Reconciliation | **RECONCILED** 35,286/35,325 markets (+439,021). 39 unredeemed winners ($7k) UNRECONCILED. | **RECONCILED** 1,143/1,143 | RECONCILED 1,412/1,427 | **UNRECONCILED** (25/72; redemptions fall after the slice) | — |
| Platform realized P&L, same span | +490,936 (span not market-matched) | −13,929 | −16,939 | — | — |
| Maker rebates | +148,113 (platform +143,765) | +91 | +1,088 | 0 | +71,345 |
| Taker rebates | +71,293 (platform +69,620) | +13,458 | +6,467 | 0 | +122 |
| Liquidity rewards | +50,514 (= platform) | 0 | +144 | 0 | +583 |
| Other | — | — | — | merges $39,613 (cash) | referral **+49,436** (not a trading behaviour); fee refunds +4.17M |

Notes:
- RN1 lifetime per the platform: realized market P&L +$13.5M, incentives +$2.26M. This is
  **PLATFORM**, not checked here beyond the 30 days.
- Bonereaper lifetime (`bonereaper_recent/PLATFORM_PNL_RECONCILIATION.txt`): market P&L after
  fees −$149,529, taker rebates +$494k, maker rebates +$162k, total +$511,728. **PLATFORM.**

**Reading.**
- RN1 is the only reference trader with a positive trading result after fees. It is 1.2
  standard errors from zero.
- RN1's positive cell is matched pairs bought below $1. Its residual costs roughly what the
  pairs earn above that.
- Rebates and rewards are 38% of RN1's 30-day total, and more than 100% of Bonereaper's.

## 3. Behaviour, per trader

### 3.1 Market mix and timing

| | RN1 | Bonereaper Nov | Bonereaper Aug |
|---|---|---|---|
| Mix (by $) | Soccer/other 41%, tennis 27%, US football 16%, esports 8%, basketball 6% | BTC 5m 99.97% | BTC 5m 45%, ETH 5m 16%, BTC 15m 15%, BTC 1h 11%, SOL/XRP/DOGE rest |
| First fill vs market start | median **+30 min** after game start (p10 +1.6 min, p90 +1.7 h); 93.5% of $ in-game | median **22 s before** the window opens (p90 +7 s) | median 5 s before |
| Last fill before close | median 2.2 h | median 74 s before window end | median 168 s |
| Fills per market | median 3 (p90 16) | median 51 | median 14 |
| Fill size | median $30, p90 $592 | median $21 | median $6 |
| Pacing (median gap in a market) | 184 s | 3 s | 3 s |
| Second side after first | median **24 min** (p10 2 min); 44% of markets ever two-sided | median 22 s; 96% two-sided | 27 s; 76% |
| Taker share of $ | 11.9% | 86.7% | 58.2% |
| $ by window quarter | in-game 0–30 m 21%, 30–60 m 20%, 1–2 h 39% | 21 / 22 / 25 / 24%, last minute 8% | spread across the window |
| Replenishment proxy (mean share of a market's fills) | 15% | 7% | 14% (Mar 28%) |
| Capital recycling | none: no SELL or MERGE; redeems after close | none | none (35 merges, $39.6k, all in March) |

### 3.2 Settled value by action (fill level; value = shares × (final price − price) − fee)

Inventory before the fill labels it:
- **OPEN**: flat.
- **EXTEND**: heavier side, including one-sided adds.
- **COMPLETE**: lighter side, up to the deficit.
- **SWITCH_X**: the part of a lighter-side buy beyond balance.
- **IMB_UP** = OPEN + REOPEN + EXTEND + SWITCH_X. **IMB_DOWN** = COMPLETE.

Cells show c/share with a 95% CI clustered by market, then H1 / H2.

| Maker fills | RN1 | Bonereaper Nov | Bonereaper Aug | **Ours, sports live** (`pmus_sports_economic_blocker`) |
|---|---|---|---|---|
| OPEN | +0.50 [−0.78, +1.70]; +0.50 / +0.50 | n = 17 | +2.59 (n = 276) | **−7.5** |
| EXTEND | +0.64 [−0.68, +1.88]; +0.51 / +0.83 | +1.26 [+0.74, +1.65] (98% ≥ 0.9) | **−3.58 [−6.19, −1.08]**; −2.40 / −4.50 | **−24.5** |
| COMPLETE | +0.10 [−1.41, +1.63] | −1.24 [−7.3, +2.8] | +0.22 [−2.9, +3.5] | −0.8 |
| **Imbalance-increasing, all** | **+0.50 [−0.48, +1.55]; +0.44 / +0.58** | +1.29 [+0.80, +1.69] | **−3.43 [−5.85, −0.99]; −2.41 / −4.23** | **−4.6** (−10 in recent eras) |
| … priced < 0.50 | −0.30 to +1.44 by band, all CIs span 0 | — | **−4.1 to −6.9 in every band, both halves negative** | |
| Taker fills, all | +0.02 [−1.83, +1.86] | −0.45 [−1.05, +0.13] | −1.49 [−2.84, −0.20] | |

**Reading.**
- Bonereaper's August maker book behaves like ours: fills that build imbalance are adversely
  selected by several cents, and completions are near fair.
- RN1's are not.
- Bonereaper's November maker fills are almost all ≥ 0.90 favourites, which is a different
  population (§5, G3).

### 3.3 Sequences

**RN1.** OPEN → EXTEND (52% of fills add to the heavier side) → a patient second side (median
24 min, maker in 78% of both-sided markets) → hold to settlement. No sells and no merges.

The earlier `reference_taker` study showed that this patient completion beats immediate
completion:
- patient: +0.53c per first-leg share;
- immediate: −1.02c, even at zero spread.

We already implement patient, priced completion. RN1 differs in two ways:
- It also accepts pairs above $1: 35% of matched $ was above 1.04.
- Its **tennis pairs lose: −$98k**.

**Bonereaper (Nov).** A continuous taker who chases the side whose price is rising
(`bonereaper_recent/FINDINGS.md`). It enters before the window opens and pairs every
sequence at a cost of $1.107. The structure is residual +$161k against pairs −$134k: the
pairs are the hedge he pays for, not a profit source.

**0x8dxd (March era, quoted).**
- 106–207 fills per window, 95.8% two-sided, volume-weighted entry price 0.44.
- 16 EXTENDs per COMPLETE; 17% of fills are sells.
- SPLIT minting appears to fund the sells.
- Per window this cannot be reconciled from public APIs, and on-chain sources are blocked here.

## 4. What separates winners from losers

The test is on market-level return (Σ net / Σ cost) for sequences with and without each
feature:
- the null shuffles the feature among markets of the same stratum (RN1: league × market type;
  Bonereaper: asset × window length), so it is a random control with the same market mix;
- each half (split at the median first-fill time) is tested separately;
- features present in more than 95% of sequences are not counted as evidence.

| Feature (A = known at the opening fill, P = path) | RN1: diff, p (H1 / H2) | Bonereaper Nov | Bonereaper Aug |
|---|---|---|---|
| A: open as taker | +1.1%, p .47 (+1.1 / +1.2) | prevalence 99% (not evidence) | −0.3%, p .87 (disagree) |
| A: open on the favourite (> 0.5) | +0.7%, p .52 (**−1.7 / +4.2**) | −0.1%, p .90 | +0.3%, p .89 (disagree) |
| A: open ≥ 0.85, or ≤ 0.30 | ≈ 0, p > .67 | +3.9% (2% of $), p .22 | −3.8%, p .56 |
| A: large opening clip | +0.4%, p .68 | +0.1%, p .94 | +1.1%, p .51 (disagree) |
| A: pregame / early entry | +0.8%, p .65 (disagree) | 97% prevalence (not evidence) | +1.6%, p .71 (disagree) |
| P: second side ≥ median delay (patience) | +0.1%, p .96 | +0.2%, p .81 | −0.7%, p .67 |
| P: ≥ 2 extends before the second side | +1.0%, p .37 | −1.1%, p .16 | +0.4%, p .78 |
| P: second leg maker | +1.8%, p .10 (+2.3 / +1.1) | — | +1.6%, p .34 (disagree) |
| P: first pair cost < $1 | **+9.2%, p .002 (+10.5 / +7.3)** | +0.4%, p .70 | −0.3%, p .86 |
| P: any extend below the last same-side fill | **−7.4%, p .002 (−7.4 / −7.3)** | 96% prevalence | −4.5%, p .15 |
| P: replenishment proxy | −1.2%, p .28 | +1.8%, p .04 (H2 p .23) | **−4.5%**, p .04 (H2 only) |
| P: dominance switch | −0.9%, p .37 | **−4.1%, p .002 (both halves)** | −1.2%, p .54 |
| P: ends ≥ 80% matched | +1.6%, p .20 | **−8.6%, p .002 (pairs above $1)** | +0.6%, p .69 |

**Reading.**
- **No ex-ante feature separates winners in any trader.** Every A row has p > 0.2 or halves
  that disagree.
- **The significant rows are all path markers of the outcome, not decisions:**
  - "First pair cost < $1" means the opening leg moved in RN1's favour before the second side
    filled. This is the same mechanism our balancing audit found (winners pair early).
  - "Extend below the last fill" and "dominance switch" mark positions that moved against the
    trader.
- 95% of RN1's markets (84% of Bonereaper Aug's) take the sign of their residual. This is
  trivially true for one-sided markets (56% of RN1's). Among two-sided markets it still holds
  for 89% of RN1's, 79% of Bonereaper Aug's and 74% of Bonereaper Nov's. Profitable vs losing is mostly the residual's coin flip.
- **The last-fill guard (avg-down).** RN1's −7.4% is consistent with our BTC5m guard, but it is
  confounded by the path. The guard for sports was rejected on our own data, and it is **not**
  re-proposed here.

## 5. Gap list, ranked

Each candidate is a behaviour our engine does not implement, with its measured contribution in
their data, its transfer, and its test on our data.

| # | Behaviour | Their measured contribution | Transfer to our venue / size / fees | Test on our recorded data | Verdict |
|---|---|---|---|---|---|
| **G1** | **Selective taker buys of the favourite (price ≥ 0.80)**, gated by a fair value | RN1 taker fills ≥ 0.80: **+5.5c/share; H1 +5.69 [+2.65, +8.43], H2 +5.22 [+2.90, +7.14]**; +$111k on 2.0M shares (26% of its 30-day trading net on 3% of its $). Its taker fills < 0.80: −0.81c. | **Weak-to-plausible.** It is RN1's *selection*, not a price band: the same band as maker is ~+1c. It needs a fair source; our intl-CLOB band (`dev/l5-edge-taker`, default off) is the only candidate. PMUS API taker fee 0.0695·p(1−p) = 0.6–1.1c in this band; the 70% API rebate is not counted. **Standing rules forbid automatic taker use; an owner exception is required.** | Sports recorder tape plus the intl fair log: hypothetical taker buys where ask ≥ 0.80 and fair − ask − fee ≥ k (k fixed in advance), settled on public `settlementPx`. Controls: all asks ≥ 0.80 at random times in the same markets, and the same rule with the fair shuffled across markets. Report halves and family. Need ≥ 300 signals. | **Candidate, test only.** Highest measured effect, lowest transfer certainty. |
| **G2** | **Family allocation**: concentrate on families where pairs complete below $1 | RN1 by family (net/cost; H1 / H2): soccer/other **+1.23%** [−0.50, +2.93] (+0.41 / +2.78; pairs +$763k); esports +3.11% (+4.08 / −5.67); US football +0.85%; basketball +1.04% (+1.41 / +0.99); **tennis −0.90%** [−3.23, +1.39] (**−0.40 / −1.83; pairs −$98k**). | Our live sports scope is tennis / table tennis / esports / CFB. The reference trader **does not make money in tennis either.** Discovery is already market-agnostic, so the change is the ranking weight only. | Per-family maker markouts and the distribution of achievable pair cost on the recorder tape (tennis and TT measured: −1.5 to −6c). Add soccer, basketball and esports where PMUS lists them, with the same fill model and halves. | **Candidate (weak).** Each family's CI spans zero. Use it as a prior for observation slots, not as an edge. |
| **G3** | **Maker accumulation of the ≥ 0.90 favourite** (heavy-side adds) | RN1 maker, imbalance-increasing, ≥ 0.80: +1.84c [+0.43, +3.14]. By half, all maker ≥ 0.80: +0.38 [−2.07, +2.25] / +1.82 [+0.19, +3.44]. Driven by soccer; leaving soccer out gives +0.40 [−2.7, +2.9]. Bonereaper Nov ≥ 0.90: +1.33c [+0.81, +1.70] (+1.76 / +0.99). **Bonereaper Aug: −1.11c [−3.49, +0.79].** 0x8dxd's Aug 97–99c era: −$546 RECONCILED. | **BTC5m: rejected on our own tape today** (`btc5m_fav_maker_tape.txt`, 1,112 windows, Nov 17–20). Rule: rest one bid at the favourite's bid ≥ 0.90 with ≤ 60/120/180 s left; trade-through fills. Net **−2.9c to −7.7c/share in every cell, both halves negative.** Even the optimistic touch fill is −3.2 to −8.8c. The fill set is adverse: 11–14% of filled windows lost, where the price implies about 5–8%. INFERRED: Bonereaper's positive fills on the same days came from a queue position we cannot select (placement AUC 0.47–0.49, queue report). | Sports (untested): the same rule on the trade-print tape, sides ≥ 0.80, trade-through fills, settled, by family. Tennis is a separate cell (RN1 tennis ≥ 0.80: −0.46c). | **Rejected for BTC5m. Sports: one cheap tape check, low prior.** |
| G4 | Concurrency and size (RN1: a median of 21 markets at once; fills > $500 are 72% of $) | A multiplier only. RN1's maker edge per share is +0.38c [−0.15, +0.89]. | The promotion order is PATIENCE → FREQUENCY → SIZE → CONCURRENCY. Our per-fill edge is negative, so scaling multiplies a loss. | None until a market shows a non-negative per-fill input. | **Not now.** |

**Rejected fast** (with the measured reason):
- **Merges / capital recycling.** RN1 and Bonereaper Nov/Aug never merge. Bonereaper's 35
  March merges are cash timing only: P&L is identical to holding the pairs. 0x8dxd's
  SPLIT/SELL is unobservable and unreconcilable. Our BTC5m path has no pre-settlement merge,
  and capital is not binding (dynamic execution audit #4).
- **Selling before settlement.** No SELL rows in 389,000 RN1/Bonereaper fills. Our residual
  exit-timing test found exit timing is not a lever.
- **Faster replenishment.** RN1 −1.2% (p .28); Bonereaper Nov +1.8% (H2 n.s.); Bonereaper Aug
  −4.5%. Signs disagree. It was also already rejected on our BTC5m fills (−1.1c).
- **Generic taker use.** RN1 taker +0.02c/share after fees; Bonereaper −0.45c (Nov) and −1.49c
  (Aug). Their taker economics are their rebate (RN1 $71k, Bonereaper $494k lifetime), which
  we do not earn at our tier.
- **Pair-chasing above $1** (Bonereaper). Matched-pair P&L −$134k in 4 days.
- **Ex-ante entry rules.** Early/pregame entry, opening price, opening size and opening as
  taker: none separates winners (§4).
- **Patient completion.** Real (RN1 second side at a median of 24 min; COMPLETE maker ≈ fair),
  but **already implemented** (≤ 0.96 pair cap, no forced completion).
- **Last-fill guard for sports.** Previously rejected on our data. RN1's −7.4% is path-confounded
  and is not re-proposed.

## 6. Survivorship and selection bias

- All five traders were named because they looked successful. The evidence says otherwise for
  most of them:
  - **Bonereaper** loses money trading in every sample and on the platform's lifetime figure.
  - **0x8dxd**'s reported +$2.05M is platform-only and confined to four months. It stopped
    trading after March, and its one reconcilable era lost.
  - **RN1**'s 30 days are +0.71% of dollars at 1.2 SE. Its $13.5M lifetime is a PLATFORM claim.
- With any trader selected on outcomes, a behaviour seen in their profitable sequences is
  over-represented by construction. The permutation control above guards against
  market-mix artefacts. It cannot guard against the trader-level selection, and no control
  available from public data can.
- Two features are present in more than 95% of a trader's sequences: two-sided, and entry
  before or at the open (Bonereaper). They are reported but count for nothing.
- RN1's favourite-band result depends on one family (soccer). Sub-cuts were looked at after
  the headline: band × family × phase gives about 40 cells, so about 2 are expected to clear
  95% by chance. Only cells positive in both halves are carried forward (G1, G3-RN1).

## 7. What this changes

- **For BTC5m:** nothing to add. The late-favourite maker idea is now rejected on our own tape,
  alongside the taker version rejected on 20 Nov. The subtractive rules (guard, 180 s cutoff,
  depth cap 10) remain the only evidence-backed changes.
- **For sports:** the reference evidence points at **information and family**, not at sequence
  shape:
  - RN1's maker fills are not adversely selected, and ours are.
  - RN1 does not earn in tennis.
  - The two cheap next checks, both read-only on tape we already record, are **G2**
    (per-family markouts beyond tennis/TT) and **G1** (a fair-gated favourite taker,
    hypothetical).
  - Neither is proposed for live use.

## 8. Files

- `scripts/reference_traders/`:
  - `seqlib.py`: labels, decomposition, bootstrap, permutation.
  - `analyze.py`: per-trader tables.
  - `money_table.py`, `summarize.py`.
  - `favourite_band.py`, `family_returns.py`.
  - `late_favourite_maker.py`, `btc5m_fav_maker_tape.py`.
  - `fetch_gamma_meta.py`: the public top-up.
- `reports/evidence/reference_traders_20261205/`: see its README.
