# Sports: the largest remaining economic blocker, and whether any controller change removes it (5 Dec 2026)

**Status.** Research only.
- Railway was read only: the recorder's deploy logs (`PMUS_TRADE_ROWS`, `PMUS_WS_STATUS`, `PMUS_BOOK_ROWS`, 18:00–19:12Z). No variable was read or set, nothing was deployed, restarted or pushed.
- No orders. Nothing committed in `/home/user/kalshi-arb-bot`.
- **No code change was made, and no worktree was created.** The rule was to implement a change only if one survived the controls, and none did (§4).
- The only network calls outside Railway were 244 keyless public GETs of `gateway.polymarket.us/v1/markets/{slug}/bbo`, to read each live market's `settlementPx`.

**L5 fidelity status.** This is a Phase-2 economics question about the sports adaptation. It is not an L5 replication claim.

**Labels.**
- **live-settled**: the bot's real `FILL` rows (14–30 Nov), valued at the venue's public final price.
- **REPLAY**: the sequential controller on recorded public books, with conservative trade-through maker fills.
- **SUBSET**: live fills dropped or truncated by a rule. This is a counterfactual.
- **TAPE**: today's recorder trade prints. These are markouts, not P&L.
- **PAID**: venue reward rows with status PAID. Nothing here is realized P&L except the live-settled fill values themselves.

## Verdicts

| Question | Answer |
|---|---|
| **Largest blocker** | **Adverse selection on the fills that increase inventory imbalance: the first leg (OPEN) plus same-side EXTEND.**<br>• On all 244 live markets, these fills are worth **−$58.79 of the −$62.34 settled total** (OPEN −$42.63, EXTEND −$16.16).<br>• Fills that reduce the imbalance (COMPLETE) are close to fair: −$8.40 on 1,014 contracts, −0.8 c/contract, winning 52% against 53% implied by price.<br>• Matched pair edge is only **+$0.60 on 1,014 pairs** (average pair cost 0.9994), so there is nothing to pay for the loss.<br>• The opening leg won **99 of 244** markets against 113.8 implied by its own price (z −1.95).<br>• In both replay policies and both time halves, OPEN is the only action that is negative throughout: R1 −$13.91, RC −$32.75. |
| Other candidate blockers, in $ | All are smaller or not separable.<br>• **Fees:** $0.<br>• **Pair cost:** +$0.60 (no edge, but no loss either).<br>• **Market or category selection:** no sport is worse than a random set of the same number of markets. Table tennis −$19.72, P = 0.13; tennis −$24.15, P = 0.52.<br>• **Timing in match:** era C pregame −$8.49 over 10 markets, against live −$10.08 over 47. Too thin.<br>• **Size:** large opens (more than 3 contracts, mostly era B) −$36.40. Per contract, though, this is the same adverse-selection rate (−10.0 c), only at a larger clip. |
| **Can a controller rule separate the bad imbalance-increasing fills?** | **No.** Six rule families were tested against random controls:<br>• the last-fill guard (G0), re-run here on the full, unbiased live sample;<br>• never-extend (NX);<br>• opening depth (OD1, OD2);<br>• inventory skew (XD1, XD2);<br>• an opening-spread gate (OS2, OS3), a hypothesis taken from the tape.<br>In every case the gain equals random thinning of the same fills, or the sign flips between time halves. |
| **Candidate (best: RC+OS2, the opening-spread gate)** | **Rejected.**<br>• H1 (REPLAY): +$25.80, beating 95–100% of volume-calibrated controls.<br>• H2 (REPLAY): +$14.69 against the parent, but it beats only **57% / 52% / 57% / 35%** of the volume-calibrated equal-volume / price-matched / random-gate / block-random-gate controls. RC+OS3 does the same: 50% / 45% in H2. Random thinning to the same contracts does as well.<br>• On live fills the same gate is at or below chance against an open-matched control: OS2 11% in H2 and 10% in era C; OS3 27% in H2.<br>• Not implemented. |
| What the tape shows today | The one variable that does separate value is **queue position**, and neither the replay nor the live logs can see it.<br>• On 10,486 sports trade prints (171 markets, 18:00–19:12Z): a maker fill that **consumed the touch level** marks out **−3.3 c at 30 s**; a fill where the level **survived** marks out **+1.7 c**.<br>• Market-clustered difference +6.2 c, **t 9.7**, the same in both halves of the hour.<br>• The trade-through replay credits only the first kind of fill. |

---

## 1. Attribution on ALL live sports fills (live-settled)

**What changed from earlier reports.** Earlier work had outcomes for only 90 of the 244 markets, and that sample was loss-selected. This report fetched the public venue `settlementPx` for all 244 (`live_public_settlement_px.json`: 124 resolved YES, 120 NO, all `MARKET_STATE_EXPIRED`).

**The identity used.** Settled P&L (before rewards) equals the sum over fills of qty × (payout − px). This sum is exact and additive. Fees on these maker fills were $0.

**Totals.**
- 1,234 fills; 2,186 contracts; $1,087.56 deployed.
- **Settled −$62.34** = pair +$0.60 + residual −$62.94.
- Capital efficiency: **−$0.057 per $ deployed**.

The −$62.34 here differs from the earlier reconstruction (−$58.42) because three markets had disagreeing venue and book figures, and those are now valued at the public settlement.

**Action definitions.** Each fill is classified by the inventory before it:
- **OPEN**: the market was flat at zero.
- **REOPEN**: the position was balanced but non-zero.
- **EXTEND**: the fill was on the heavier side.
- **COMPLETE**: the fill was on the lighter side, up to the deficit.

Columns: c/ct is cents per contract. *Won / implied* is the share of contracts that won against the share implied by fill price. mo30 / mo300 are event-series markouts at 30 s / 300 s; n is the number of fills with a 300 s markout.

| Action | Contracts | Cost $ | **Value $** | c/ct | Won / implied | mo30 / mo300 c (n) |
|---|---|---|---|---|---|---|
| OPEN | 569.9 | 261.65 | **−42.63** (90% CI −79.1 to −6.6) | −7.5 | 38% / 46% | −1.20 / −7.37 (50) |
| EXTEND | 66.0 | 29.41 | **−16.16** (−26.8 to −5.9) | −24.5 | 20% / 45% | −0.94 / −2.85 (23) |
| COMPLETE (+ flip) | 1,014.9 | 537.76 | −7.96 | −0.8 | 52% / 53% | −0.09 / −0.50 (156) |
| REOPEN | 535.2 | 258.74 | +4.41 | +0.8 | 49% / 48% | −0.73 / −0.99 (133) |
| **Imbalance-increasing (OPEN + REOPEN + EXTEND)** | 1,171.1 | 549.80 | **−54.38** | **−4.6** | | |
| … era A / B / C | 711 / 276 / 184 | | −6.77 / −27.59 / −20.02 | −1.0 / **−10.0 / −10.9** | | |
| Imbalance-reducing | 1,015.0 | 537.76 | −7.96 | −0.8 | | |
| … era A / B / C | 649 / 265 / 101 | | −20.67 / +14.32 / −1.60 | −3.2 / +5.4 / −1.6 | | |

CIs are 90% bootstrap over markets.

**By market shape:**

| Shape | Markets | Settled $ | Share of the loss |
|---|---|---|---|
| One-sided | 43 | −43.67 | 70% |
| Two-way, ended with a residual | 35 | −16.96 | |
| Ended flat | 166 | −1.70 | |

**By outcome of the opening leg:**

| Opening leg | Markets | Settled $ |
|---|---|---|
| Lost | 145 | −63.85 |
| Won | 99 | +1.51 |

**By family:**

| Family | Settled $ | Cap. eff. | Random same-size market set worse (P) |
|---|---|---|---|
| tennis | −24.15 | −0.058 | 0.52 |
| table tennis | −19.72 | −0.110 | 0.13 |
| esports | −6.18 | −0.030 | 0.59 |
| CFB | −5.80 | −0.026 | 0.84 |
| soccer | −4.69 | −0.401 | 0.08 |
| US majors / basketball | −1.43 | −0.028 | 0.85 |

**Reading.**
- The loss is almost entirely the price drift after imbalance-increasing maker fills. They lose about **10 c per contract** in the two recent eras.
- Completions are fair, and pairs earn about 0. Even a perfect ban on the bad opens would take the lane to roughly $0, not to a profit.
- **Rewards do not change this.** PAID is $25.10 lifetime, $18.06 of it in the bot era, and **$0 since 26 Nov**. Live-settled plus bot-era PAID = −$44.28. Rewards are reported separately and are never netted into the trading result.
- The "first fill on a side" category from the guard report (−19.1 c) is, on the full sample, −3.3 c/contract over 1,014 contracts. The earlier figure came from the loss-selected subsample. What drives the loss is the OPEN/EXTEND split above.

## 2. The same attribution on the replay fill streams (REPLAY, 218 settled tape markets)

Values are $ per action; c/ct in brackets.

| Policy | Total | OPEN | REOPEN | EXTEND | COMPLETE (+ flip) |
|---|---|---|---|---|---|
| R1 | −40.37 | **−13.91** (−9.6) | −4.27 | −3.66 | −18.52 |
| R1 H1 / H2 | −15.27 / −25.10 | **−4.60 / −9.31** | −2.56 / −1.72 | +17.05 / −20.71 | −25.17 / +6.64 |
| RC | −45.32 | **−32.75** (−5.8) | — | +36.52 | −49.09 |
| RC H1 / H2 | −0.42 / −44.91 | **−7.42 / −25.33** | — | +39.85 / −3.32 | −32.84 / −16.25 |

OPEN is the only action negative in both halves, both policies and live. EXTEND and COMPLETE change sign between halves, which looks like regime or noise rather than a controllable effect.

## 3. Rules tested against the blocker

**Control conventions.**
- **EQV** (equal volume): random fill drops matched on contracts per half.
- **PXM** (price matched): the same, matched per 10 c price bucket.
- **OPM** (open matched): only fills from a flat position are dropped.
- **Calibrated** controls are set by bisection so that their *realised* contracts equal the candidate's. In the sequential replay a dropped fill is re-quoted on the next step, so an uncalibrated drop rate removes too few contracts.
- **RGATE** is a random opening gate with the same mechanism as OS but random timing: redrawn every step, or in blocks of 8 steps (2 min).
- "Beats" is the share of control seeds the rule is above.

### 3.1 Live fills, SUBSET replay (all 244 markets, unbiased; split at 17 Nov 23:19Z ≈ era A against B+C; 200 seeds)

| Rule | ALL Δ $ | H1 Δ (EQV / PXM beats) | H2 Δ (EQV / PXM beats) | Era C Δ (EQV / PXM beats) | Verdict |
|---|---|---|---|---|---|
| G0, the last-fill guard (re-test on the unbiased sample) | +16.38 | +6.05 (100% / 100%) | +10.32 (**0% / 40%**) | +9.22 (**0% / 0%**) | Rejection confirmed |
| NX, never extend (openings kept) | +14.13 | +0.41 (100% / 100%) | +13.72 (**0% / 0%**) | +13.72 (**0% / 0%**) | Same as random thinning of imbalance-increasing contracts |
| OS3k, opening only if spread ≥ 3 c (unknown spread kept) | +15.45 | +3.13 (100%) | +12.31 (100%) | +10.27 (100%) | Against EQV / PXM it wins by only $0.07–0.11. **Against OPM: 51% / 27% / 30%.** Chance. |
| OS2k, opening only if spread ≥ 2 c | +7.70 | +2.95 (100%; OPM 53%) | +4.75 (100%; **OPM 11%**) | +2.71 (**OPM 10%**) | Rejected |

**Reading.**
- The imbalance-increasing contracts behave alike. Removing any of them at random improves P&L in proportion to the contracts removed.
- No observable tested here (extend against open, last-fill anchor, spread) picks out the worse ones.
- **Caveat:** the spread here comes from the bot's quote event series, which can be up to 120 s stale. Coverage is 41% of era A and 86% of era C opening contracts.

### 3.2 Sequential controller replay (REPLAY, 218 markets)

Opening depth (ODk) and inventory skew (XDk) are tested against the uncalibrated controls, 40 seeds.

| Candidate | H1 Δ $ (EQV / PXM / OPM beats) | H2 Δ $ (EQV / PXM / OPM beats) | Contracts vs parent | Cap. eff. H1 / H2 (parent) |
|---|---|---|---|---|
| R1+OD1 | +0.27 (52 / 35 / 98%) | +4.37 (82 / 85 / 100%) | −112 | −0.052 / −0.083 (−0.049 / −0.087) |
| R1+OD2 | −6.12 (0 / 0 / 0%) | +7.64 (85 / 85 / 100%) | −252 | |
| R1+XD1 | −9.00 (0 / 0 / 0%) | +8.21 (90 / 90 / 100%) | −229 | |
| R1+XD2 | −7.48 (0 / 0 / 0%) | +14.53 (88 / 92 / 100%) | −453 | |
| RC+OD1 | +4.81 (98 / 82 / 90%) | **−5.78** (5 / 0 / 0%) | −317 | |
| RC+OD2 / XD1 / XD2 | −33.2 / −36.6 / −30.9 | +1.2 / −4.8 / +1.7 | | |

**Verdict: rejected.**
- Every variant changes sign between halves, or between the 1-contract clip (R1) and the capped clip (RC).
- RC+XD1 loses $41.36 overall.
- In this replay an opening bid placed deeper fills only after a bigger move, so the price improvement is used up by the extra adverse move.

### 3.3 Opening-spread gate in the sequential replay (the best candidate)

**Hypothesis.** Taken from the recorder tape, which is data independent of the replay: maker fills at spreads of 3 c or more mark out positive. The gate allows no new exposure from a flat position unless the touch spread is at least k ticks. Once imbalanced, the parent rule applies.

**Against the parent:**

| Policy | Settled $ | Pair / residual $ | Contracts | Capital $ | Cap. eff. | Δ vs parent: ALL (t) / H1 / H2 |
|---|---|---|---|---|---|---|
| R1 | −40.37 | +2.21 / −42.58 | 1,290.5 | 598.46 | −0.0675 | |
| R1+OS2 | −19.09 | +0.07 / −19.17 | 662.0 | 307.02 | −0.0622 | +21.27 (+2.69) / +9.29 / +11.99 |
| R1+OS3 | −20.03 | −2.90 / −17.13 | 532.2 | 248.08 | −0.0807 | +20.34 (+2.69) / +4.12 / +16.21 |
| RC | −45.32 | −19.13 / −26.19 | 2,834.9 | 1,205.61 | −0.0376 | |
| **RC+OS2** | **−4.83** | −12.41 / +7.57 | 1,915.6 | 831.23 | −0.0058 | +40.49 (+3.10) / +25.80 / +14.69 |
| RC+OS3 | −8.96 | −11.88 / +2.92 | 1,571.2 | 691.91 | −0.0130 | +36.36 (+2.67) / +19.00 / +17.36 |

**Against the controls**, uncalibrated first, then volume-calibrated (`inventory_skew_ctrl.py`, 40 seeds, contracts matched to within about ±4%):

| Candidate | Half | Uncalibrated EQV / PXM / OPM beats | **Calibrated EQVc / PXMc / RGATE / RGATEb beats** |
|---|---|---|---|
| RC+OS2 | H1 | 100 / 100 / 100% | 95 / 95 / 100 / 100% (controls −15.2 / −16.6 / −1.6 / −9.5 against the candidate's +25.4) |
| RC+OS2 | **H2** | 92 / 90 / 98% | **57 / 52 / 57 / 35%** (controls −30.99 / −30.97 / −30.92 / −28.66 against the candidate's −30.22) |
| RC+OS3 | H1 | 92 / 100 / 100% | 88 / 100 / 88 / 98% (controls −7.7 / −20.1 / −7.3 / −11.9 against the candidate's +18.6) |
| RC+OS3 | **H2** | 90 / 92 / 98% | **50 / 45%** (controls −26.68 / −26.35 against the candidate's −27.54); RGATE not run, verdict already fixed |
| R1+OS2 | H1 | **72 / 62** / 100% | not run: already below 90% uncalibrated |
| R1+OS3 | H1 | **22 / 15** / 90% | not run: already below 90% uncalibrated |

**Verdict: rejected.**
- In H2, the out-of-sample half for the RC selection, the gate is no better than random thinning to the same contracts.
- At R1 it fails already in H1.
- On live fills it is at chance or worse against the open-matched control (§3.1).
- Capital efficiency does improve (RC −0.038 → −0.006). That gain is "trade less", which the brief says not to count as success.

**Why the H1 result looks good.** In the RC H1 half, random thinning *hurts* (calibrated EQV −$15.17 against the parent's −$0.42). The gate's H1 gain is therefore relative to a half in which trading fewer contracts was itself costly. In H2 the parent is −$44.91, and every way of trading less helps by about the same amount.

## 4. Code

**None.** The brief says to implement a change only if it survives, and none did.

**What exists already, for reference:**
- The deployed lane `09425965d` already has default-off gates close to OS: `PMUS_RN1_JOIN_TOUCH` with `PMUS_RN1_JOIN_MIN_SPREAD_TICKS` (default 2, "never join at one tick"), `PMUS_RN1_JOIN_CALM_S`, an acquisition offset (`PMUS_BEST_BID_ACQ_OFFSET_TICKS`) and the depth/thin-touch gates.
- An OS or XD rule would be a small hook in `place()` next to `depth_block`, refusing non-completion BUYs from a flat position. It is not written, because the evidence does not support it.
- The candidate branch `sports-payoff-whole-on-fill` (`d808fc4be`, `/home/user/wt-sports-evguard`) is unchanged. Its regression from the guard report stands: **3,362 base / 3,433 candidate, serial, 0 failures**. No new regression was needed.

## 5. The new recorder tape: what it shows now and what it will measure

### 5.1 Usable today, from Railway logs

The recorder `pmus-ws-evidence-recorder` (`71b6ea99`, deployment `76f8b360`) prints three row types every 5 s:
- **`PMUS_TRADE_ROWS`**: every trade, with px, qty, `bid_at_trade`, `ask_at_trade` and the taker's direction.
- **`PMUS_WS_STATUS`**: the top 5 markets only, with touch quantities.
- **`PMUS_BOOK_ROWS`**: book rows, but **BTC15m only**.

18:00–19:12Z: **10,486 sports prints** in 171 markets:
- ITF / UTR / ATP / WTA moneylines;
- Setka (UA/CZ/MD) and WTT moneylines;
- Setka set-total props.

Maker-side markouts (`tape_trade_markouts.md`):

| Maker fill | Prints (30 s) | mo30 c | mo300 c |
|---|---|---|---|
| **DEPLETE**: the touch level was consumed (the next quote no longer shows our price) | 3,175 | **−3.31** | −2.14 |
| **QUEUE**: the level survived the trade | 3,282 | **+1.74** | +0.44 |
| Tennis (all) | 3,722 | +0.63 | +0.80 |
| Table tennis (all) | 2,825 | −0.97 | −1.19 |
| TT set props (all) | 2,291 | −2.46 | −2.15 |
| Fill at the touch at the time of the trade | 6,606 | −1.51 | |
| Fill 1 / 2 / 3+ ticks deeper (sweep) | 694 / 445 / 574 | +1.58 / +0.79 / +4.78 | |

- QUEUE minus DEPLETE, clustered by market: **+6.2 c (t 9.7, 124 markets)**. It is −3.19 / −3.43 against +1.82 / +1.68 in the two halves of the hour.
- **Caveat:** "at trade" quotes may be pre- or post-trade, and depletion is inferred from the next print within 15 s.
- **What it means.** The sports adverse selection sits in fills that empty the queue in front of you, which is what a back-of-queue joiner gets. Fills from a level that survives earn the spread.
- **What our tools see.** The replay credits only the first kind, and the live logs cannot tell them apart. That would explain why every rule on price or anchor or spread failed: none of them sees queue position.
- These are markouts on other people's fills. **Not P&L.**

### 5.2 What the raw tape on the volume will let us measure, once exported

The raw tape holds full book deltas with quantities plus trades. Not in the logs: sports `BOOK_ROWS` and ladder exports are filtered to BTC.

1. **A queue-position fill model** to replace the trade-through rule. Track the queue ahead of a hypothetical bid placed at time t, decrement it by trades and cancels at that price, and record a fill when it reaches zero. Then re-run R1 / RC and the live-like lane settings with real fill probabilities and DEPLETE/QUEUE-specific markouts. This is the **first test that can separate the blocker.**
2. **A queue-priority controller candidate**, testable only on that model:
   - rest one tick behind the touch and keep priority (no cancel-and-replace while the price is unchanged);
   - withdraw an opening bid when the queue ahead of it at the touch falls below X contracts, i.e. when the level is about to be consumed.

   Evaluate both by time split against volume-calibrated controls, exactly as in §3.
3. **The first settled table-tennis and Setka-props replay.** TT was 43% of PAID, and every earlier TT figure came from a jump-biased event series. Markets recorded today settle tonight; fetch them with the same public `/bbo` GET.
4. **Reward qualification at our size.** Depth to the programme target size and the max-spread test per side, giving our score share at a 1-contract touch quote. This calibrates ITF and UTR, the only programmes where a small quote holds a non-trivial share.

To get the raw tape: a read-only export from the recorder volume, or adding sports slugs to the book/ladder export filter. Both need owner approval. Nothing was changed here.

## 6. Files

**Scripts** (new, research only, uncommitted), in `scripts/l5_sports_eval/`:

| Script | What it does |
|---|---|
| `blocker_live.py` | Live attribution: action, era, family, price, spread, size, market shape |
| `blocker_live_subset.py` | Live SUBSET replay of NX / G0 / OS2 / OS3, with EQV, PXM and open-matched controls |
| `inventory_skew.py` | Sequential replay of ODk / XDk / OSk with EQV / PXM / OPM controls |
| `inventory_skew_eval.py` | Tables for `inventory_skew.py` |
| `inventory_skew_ctrl.py` | Volume-calibrated controls (EQVc / PXMc / RGATE / RGATEb) |
| `tape_trade_markouts.py` | Recorder trade-print markouts |

**Evidence** in `reports/evidence/sports_economic_blocker_20261205/`:

| File | Contents |
|---|---|
| `live_public_settlement_px.json` | The 244 public settlement prices |
| `live_attribution.md` / `.json` | Live attribution tables and data |
| `live_subset_nx.md` | Live subset replay, NX and G0 |
| `live_subset_rules.md` | Live subset replay, all rules |
| `replay_skew_tables.md` | OD / XD replay tables |
| `replay_open_spread_tables.md` | OS replay tables |
| `replay_open_spread_calibrated_controls.txt` | Calibrated-control results |
| `tape_trade_markouts.md` | Tape markouts |

**Reproduce.** `x` = the extracted inputs, as in the guard report:

```
python3 -I scripts/l5_sports_eval/blocker_live.py <x>/analysis/sports/one_sided_20261201 \
    reports/evidence/sports_economic_blocker_20261205/live_public_settlement_px.json <out>/live_attribution.md
SEEDS=200 python3 -I scripts/l5_sports_eval/blocker_live_subset.py <x>/analysis/sports/one_sided_20261201 \
    reports/evidence/sports_economic_blocker_20261205/live_public_settlement_px.json <out>/live_subset_rules.md
SIM_SEEDS=40 [IS_POLICIES=R1,R1+OS2,R1+OS3,RC,RC+OS2,RC+OS3] python3 -I scripts/l5_sports_eval/inventory_skew.py \
    --repo . --sev <x>/data/sports_evidence --rc1 <x>/analysis/l5/sports/rc1_completion_20261203 \
    --os <x>/analysis/sports/one_sided_20261201 --p3 reports/evidence/sports_winwin_20261205/phase3 --out <o>
python3 -I scripts/l5_sports_eval/inventory_skew_eval.py <o>/is_runs.pkl <tables.md>
python3 -I scripts/l5_sports_eval/inventory_skew_ctrl.py ... --isruns <o>/is_runs.pkl --cands RC+OS2,RC+OS3 --out <ctrl.pkl>
python3 -I scripts/l5_sports_eval/tape_trade_markouts.py <out.md> <railway get-logs JSON dumps, filter PMUS_TRADE_ROWS>
```

## 7. Caveats

- **Replay fills** use the pessimistic trade-through rule, so they are DEPLETE-type by construction (§5). Every replay figure is a lower bound for a queue-holding maker, and it cannot evaluate a queue rule.
- **Live spreads and markouts** come from a jump-biased quote event series.
- **The tape** covers 72 minutes of one evening's tennis and table tennis. It shows markouts, not settled value.
- **Recency.** Era C (the RN1 controller, closest to the deployed lane) has 71 markets. Its −$21.63 is mostly EXTEND (−$14.53, 90% CI −25.1 to −5.0).
- **Nothing here is realized P&L** beyond the live fills' settled values.
