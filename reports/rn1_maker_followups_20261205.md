# RN1 maker research: read-only follow-ups (2026-12-05)

Follows `reports/rn1_maker_execution_20261205.md` (proposals 1–3). Research only: no orders, no deploys, no Railway access or configuration change.

Every number here is **HYPOTHETICAL**: 1-share orders simulated against recorded public PMUS books and trade prints, valued at the venue's public `settlementPx`. Markouts are not P&L. Nothing here is realized P&L.

- Pre-registration: `reports/evidence/rn1_maker_followups_20261205/PREREGISTRATION.md`, commit `68f3316eb`, written before any outcome below was computed.
- Units: c/share. CIs are 90%, from a market-clustered bootstrap (1,000 draws, seed 3).
- Halves are split at the median placement time (19:20:13Z on the 5 Dec tape).

## Verdicts

| # | Test | Verdict | Effect size |
|---|---|---|---|
| 1a | **F-soccer**: favourites ≥ 0.80, maker, on PMUS soccer book tapes | **BLOCKED** (insufficient sample) | Only 6 soccer markets (2 matches, 29 Nov) exist on any PMUS book tape. BACK_PESS: 0 fills. FRONT_OPT: 34 fills in 5 markets, mo60 +0.38, settled +6.06 (anecdote, not an estimate). |
| 1b | **F-sports**: favourites 0.80–0.98, maker, all sports on the 5 Dec tape | **FAIL** (FRONT and BACK) | mo60 FRONT −1.25 [−2.25, −0.53]; BACK −2.24 [−3.70, −1.24]. Both halves are negative. Settled with complete settlements: FRONT −31.9 [−48.4, −5.1]; BACK −34.7 [−52.4, −9.2]. |
| 2 | **M**: no add after the bought side rose > 0.5c in the prior 300 s | **FAIL** (pre-registered settlement data, both classes) | mo60 per fill −3.45 → −3.51 (FRONT); −4.65 → −4.61 (BACK). Value per placement −2.98 → −2.65 / −3.36 → −2.99. The gate costs 32% of placements and 34% of fills. **No family × price bin turns positive.** |
| 3 | Front-of-queue go/no-go harness (proposal 1) | **Ready; self-test PASS** | One command. BTC15m LADDER, end to end: NO-GO, FRONT mo60 −0.37 [−0.50, −0.24]. Sports touch-tape PREVIEW: NO-GO, FRONT mo60 −1.66 [−1.92, −1.36], both halves. |

## 1. Favourite maker (proposal 3)

### Why a maker version could differ from G1 (stated before testing)

G1's taker favourites ≥ 0.80 lost −5.9c on the 21 Nov–2 Dec tapes. A maker could differ for three reasons:

1. **It pays no spread or fee.** About 1.5–3c of G1's loss was structural to taking.
2. **It meets different flow.** The bid is filled by sellers of the favourite.
3. **The counter-hypothesis.** Those sellers are informed: a resting favourite bid is filled when the favourite weakens. It also carries the same upset risk to settlement.

The data supports the counter-hypothesis.

### 1a. F-soccer: BLOCKED

- **Data.** Every PMUS book tape on disk was checked. Soccer appears only in `atc-alsv-deg-org-2026-11-29-*` and `atc-atbl-stu-wsg-2026-11-29-*`, on the rec_tennis `tri_20261129T14/15` frames. These are 3-level books with no prints.
- **Placements.** 52 placements in 5 markets, all in-game.
- **Fills.** BACK_PESS (trade-through only): 0 fills. FRONT_OPT (every fall in displayed size counted as our fill): 34 fills in 5 markets.
- **Sample rule.** The pre-registered rule needs at least 30 fills in 10 markets, so the test is BLOCKED.
- **What unblocks it.** PMUS soccer depth plus prints on a recorder tape. No current tape records them, and none is requested here.

### 1b. F-sports: FAIL

Data: the 5 Dec recorder tape, 18:00–20:48Z. 491 placements in 52 markets, priced 0.80–0.98.

| Class | P(fill) | Fills (markets) | mo60 | mo60 H1 / H2 | Settled, pre-registered data (19:56Z/20:43Z fetch) | Settled, data refreshed at 21:20Z |
|---|---|---|---|---|---|---|
| FRONT | 0.670 | 329 (38) | −1.25 [−2.25, −0.53] | −0.20 / −2.36 | +11.13 [+10.01, +12.84]: only 112 fills in 24 markets have a settlement | **−31.88 [−48.44, −5.11]**: 303 fills, 35 markets, 7 markets lost |
| BACK | 0.562 | 276 (34) | −2.24 [−3.70, −1.24] | −0.70 / −3.82 | +11.13 [+9.63, +13.28] (88 fills, 21 markets) | **−34.73 [−52.44, −9.22]**: 7 markets lost |

**The verdict.** It is FAIL under the pre-registered data: mo60 is negative in both halves. It stays FAIL with the refreshed settlements.

**The first settled figure was survivorship-biased.** Markets still OPEN at the pre-registered fetch were the long matches. With the keyless `/bbo` refresh at 21:20Z (`settlement_refresh_2120Z.json`):
- 7 of 35 favourite markets were upsets;
- they carry 133 of the 303 settled FRONT fills (44%).

**The mechanism: adverse selection.** A touch bid on a falling favourite is filled again and again as the price slides through 0.98 → 0.80.

Detail by family and time:
- Tennis favourites: −39.7 (FRONT) and −42.2 (BACK).
- Table tennis: +9.0 / +8.2 (16 markets).
- TT props: +11.0 (8 fills only).
- Halves with the refresh (FRONT): H1 −19.5, H2 −44.0.

**Comparison in the same markets.** Fills below 0.80 had mo60 −2.37 and settled −0.58 (refreshed). The favourite cut is not better on settlement.

**Conclusion.** RN1's +4.4c soccer-favourite edge does not transfer as a resting touch bid on our sports tape. This sample has no soccer, and in-game status cannot be verified on it.

## 2. Momentum gate (proposal 2): FAIL

Rule: refuse a placement if the bought side's mid rose by more than +0.005 over the prior 300 s.

| Class, scope | Placements removed | Fills removed | P(fill) | mo60 / fill | Settled / fill | Value / placement | Gate vs 200 random within-market gates |
|---|---|---|---|---|---|---|---|
| FRONT, all | 32% | 34% | 0.490 → 0.474 | −3.45 → −3.51 | −6.18 → −5.59 | −2.98 → −2.65 | mo60 +0.30 better (beats 100%); settled +1.21 |
| BACK, all | 32% | 34% | 0.428 → 0.416 | −4.65 → −4.61 | −7.54 → −6.76 | −3.36 → −2.99 | mo60 +0.37 (100%); settled +1.52 |
| FRONT, out of sample ≥ 19:44Z | 34% | 36% | 0.490 → 0.469 | −3.73 → −3.51 | −11.29 → −7.81 | −4.99 → −3.42 | beats 100% / 99% |
| BACK, out of sample ≥ 19:44Z | 34% | 37% | 0.419 → 0.398 | −5.45 → −5.32 | −13.87 → −10.81 | −5.79 → −4.45 | beats 94% / 99% |

**Changes in each half, gated − ungated (pre-registered data):**
- FRONT: mo60 H1 −0.08, H2 −0.04; settled H1 −0.34, H2 +2.38.
- BACK: mo60 H1 +0.06, H2 +0.003; settled H1 −0.15, H2 +2.55.
- Both classes FAIL.

**Sensitivity with the refreshed settlements (post hoc):**
- BACK literally meets the rule: settled H1 +0.55, H2 +1.03; mo60 +0.06 / +0.003.
- The mo60 gain is economically nil.
- FRONT still fails.

**By family, gated:**
- Tennis improves most: FRONT mo60 −1.75 → −1.36, settled −4.26 → −3.20.
- Table tennis and TT props barely change.

**Turns positive:** none. No family × price bin with at least 20 fills in 5 markets has gated mo60 and settled both > 0 in both halves, under either settlement set.

**Reading.**
- Within a market the gate does pick better moments: about +0.3c mo60 and +1.2–1.5c settled against random removal of the same count.
- Against the ungated book that gain is cancelled, because the gate mostly removes placements in trending markets, which had better markouts.
- It cuts losses per placement by 0.3–1.6c and costs about a third of placements.
- **It does not change the sign anywhere.** Not a promotion candidate on its own.

## 3. Front-of-queue go/no-go harness (proposal 1)

### What was built

- **`scripts/reference_traders/rn1_front_queue_harness.py`.**
  - Inputs: book snapshots, or absolute-size level deltas folded into books (`--book-format deltas`); taker prints; settlements.
  - Queue-ahead model: prints at our price are FIFO. Unexplained falls in displayed size are cancels, which hit the queue ahead pro rata (`--cancel-ahead prorata|none|all`). Sweeps and crossing asks fill. Priority is held unless the book moves 2 ticks away or the order has rested 300 s.
  - Policies:
    - **FRONT_IMPROVE** (primary): we form the level one tick inside a spread of at least 2 ticks.
    - FRONT_NEWLEVEL: join a new level behind its creator.
    - BACK_JOIN: join the touch.
    - CONTROL: volume-weighted random-time BACK_JOIN controls, same count, 5 repetitions.
  - Outputs: SURVIVED share, mo60 and settled by class, family and half.
  - Pre-specified rule: **GO iff FRONT mo60 ≥ 0 and its 90% CI lower bound > −0.5c in both halves.** BLOCKED if a half has fewer than 30 fills or fewer than 10 markets.
- **`--selftest`** checks four things, all PASS (`harness/selftest.txt`):
  - queue arithmetic unit checks (FIFO, cancels, abandon, NO side);
  - folding deltas reproduces the snapshot books exactly;
  - a synthetic benign book (uninformed flow) gives **GO**: FRONT mo60 +0.96 [+0.94, +0.98], against an analytic +1.0;
  - a synthetic toxic book (informed flow) gives **NO-GO**: −0.53 [−0.70, −0.35].
- **`scripts/reference_traders/rn1_front_queue_adapt_pmus_touch.py`** converts the PMUS recorder touch tape to harness inputs.

### The command, once raw sports book deltas exist

```
python3 scripts/reference_traders/rn1_front_queue_harness.py --books DELTAS.jsonl.gz --book-format deltas \
  --trades TRADES.jsonl.gz --settle SETTLE.json --families "tennis,table tennis,TT props" --out OUT_DIR
```

### Runs so far

| Run | FRONT_IMPROVE: P(fill), mo60 | H1 / H2 mo60 | FRONT_NEWLEVEL | BACK_JOIN | CONTROL | Verdict |
|---|---|---|---|---|---|---|
| BTC15m LADDER, 123 markets (end-to-end test; not a sports verdict) | 0.89, −0.37 [−0.50, −0.24] | −0.28 / −0.46 | +0.07 [−0.14, +0.26] | −0.58 | −0.22 | NO-GO |
| PMUS sports touch tape, 5 Dec 18:00–20:48Z (PREVIEW, touch only) | 0.65, −1.66 [−1.92, −1.36] | −1.40 / −1.89 | −2.04 | −2.00 | −2.43 | NO-GO |

### Implication

FRONT_IMPROVE has nobody ahead by construction. Its fills come from prints and crossing asks, which the touch tape already records. The raw deltas will therefore change its result only through:
- more accurate mids;
- SURVIVED classification.

The preview is strong evidence that the "be first at the level" rule alone will be a NO-GO in sports. Its fills are 94% EMPTIED.

SURVIVED fills are positive in every policy (+0.33 to +0.66 mo60) but rare (6–11%). The variant the deltas can still decide is *holding priority from a level's formation* (FRONT_NEWLEVEL), together with the SURVIVED share at real depth.

Not modelled: other quoters reacting to our improved price.

## Labels and limits

- Every figure is HYPOTHETICAL. None is a fill, a settlement of our orders, or realized P&L.
- There is no rebate or reward in any figure.
- 1-share orders, one tape day for F-sports and M (5 Dec, 18:00–20:48Z).
- In-game status is not recorded on that tape.
- The settlement refresh is a post-hoc sensitivity. The pre-registered data are reported first.
- Not duplicated: the intl → PMUS lead study (`reports/intl_pmus_lead_short_duration_20261205.md`).

Evidence and reproduction: `reports/evidence/rn1_maker_followups_20261205/README.md`.
