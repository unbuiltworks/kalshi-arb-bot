# BTC5m replay fidelity vs the Friday live campaign (owner #251 20:09Z)

Offline only: no Railway, no deploys, no secrets. No raw venue order ids are printed or committed.

**Labels.** "Live" means venue-confirmed fills and venue settlement (`btc5m-campaign-20261204-1505z`, 24 windows, 194 fills). "Replay" means a MODELED counterfactual. Nothing here is realized profit except the live column. No rewards or rebates were credited on any Friday fill, and none are counted anywhere.

## Provenance

| Item | SHA / source |
|---|---|
| Base | `origin/dev/l5-btc5m-sizing-diagnostics` `a500d2c9c9f70ebc1a0b1d32137961a458136a2e` |
| Friday ledger | `origin/dev/l5-btc5m-friday-reference` `6df78aab6d5598f4709f063df2b847a83892298e`, `analysis/l5/btc5m/friday_reference/data/{orders,fills,steps,window_states,settlement}.csv` |
| Replay | `analysis/l5/btc5m/fill_lifecycle/hybrid_heldout.py` (unchanged), run through its own `run_window`, with instruments injected by wrapping module functions |
| Tapes | `brti_1s_20261117_20261120.jsonl.gz` (this branch) and `recorder_2s_quotes_rest_20261117_20261120.jsonl.gz` (committed in `6d90c712b`, not on this branch) |
| Reproduction check | The instrumented run reproduces `HYBRID_HELDOUT.json` held-out: C −40.69 with 204 legs, C_MAKER_ONLY −40.65, A/B −82.00 |

Scripts in this directory:

- `friday_fidelity.py` covers parts 1 and 3 and writes `FRIDAY_FIDELITY.txt`.
- `ladder_taker.py` and `summarize_ladder.py` cover part 2 and write `LADDER_TAKER.json` / `.txt`.
- `loss_decomp.py` covers part 4 and writes `LOSS_DECOMP.txt`.

Commands:

```
R=<friday_reference>/data
python3 friday_fidelity.py $R
python3 ladder_taker.py --brti <brti> --quotes <recorder_2s> --out L.json && python3 summarize_ladder.py L.json
python3 loss_decomp.py $R L.json   # needs the full L.json (fill_steps); the committed JSON drops them for size
```

## 1. Replay fill model on the orders the live lane placed

**Method.** Each of the 379 live orders keeps its own price, side, quantity, venue insert time and venue cancel or fill time. The replay rule is applied **open-loop**:

- A maker order fills, whole and at its limit, only when a later book trades through it.
- There is no fill at the touch.
- A cancel loses the race if the price trades through within 2 s.

The only Friday book record is the lane's own STEP top of book, taken about every 5 s; the recorder was not run. That is coarser than the 2 s tape the replay normally uses.

Two horizons are used:

- **LIFE** is the live lifetime of the order.
- **EXT** is for live-filled orders only. It extends the order's life to the next same-side order, because the replay never sees the live fill and the order would have kept resting.

Placement is read from the placing step's book. Friday was a frozen straddle at the bid, so it has **no IMPROVE orders**.

| Placement | Orders | Live fills | Replay fills, LIFE | Replay fills, EXT | Replay-only fills (false +) | Live qty | Replay qty | Live $/ct at settle | Replay $/ct |
|---|---|---|---|---|---|---|---|---|---|
| BEHIND | 53 | 29 | 0 | 17 | 0 | 1.51 | 0.72 | +0.112 | +0.046 |
| JOIN | 306 | 146 | 0 | 73 | 0 | 7.10 | 3.26 | −0.020 | −0.058 |
| IMPROVE | 0 | – | – | – | – | – | – | – | – |
| TAKER | 20 | 19 | – | 19 (forced) | – | 0.58 | 0.58 | see part 3 | |
| **All maker** | 359 | 175 | **0** | **90** | **0** | 8.61 | 3.98 | **+0.003** | **−0.039** |

What the table shows:

- **Count bias (robust): the replay is pessimistic.**
  - Within the live lifetime it fills 0 of 175 live maker fills. Live fills arrive between two 5 s book reads, at the touch.
  - Given the extended horizon it fills 90 of 175 (51%), or 46% of the quantity, at a median of 5.0 s after the live fill (p90 14 s).
  - It never fills an order that live did not fill: 0 false positives among the 184 cancelled orders.
- **Selection bias (directional): the replay keeps the wrong half.**
  - The 85 live fills that the replay misses settled at +$0.18. They are touch fills where the price did not move through.
  - The 90 it keeps are the ones the price ran through, which is adverse selection by construction.
  - The maker value per contract is therefore biased down by about **4.2 c/ct** (−0.039 vs +0.003). The bias is −3.8 c/ct for JOIN and −6.6 c/ct for BEHIND.
  - A touch rule (ask ≤ limit) gives 101 fills at −2.6 c/ct, so it is less pessimistic but has the same sign.
- **Settlement P&L, 24 windows, same orders:**

  | | Net | Per contract |
  |---|---|---|
  | Venue | **+$0.0312** | +0.34 c/ct |
  | Replay, EXT | **−$0.1688** | −3.7 c/ct |
  | Replay, LIFE | −$0.0142 | almost no fills |
  | Replay, touch rule | −$0.1299 | |

  The gap is −$0.20 over 9.19 live contracts. Window-bootstrap 95% CIs:
  - live − replay: [−$0.16, +$0.58]
  - live per contract: [−2.9, +2.8] c
  - replay per contract: [−13.6, +5.2] c

**Verdict on part 1: the replay is pessimistic.** It misses about half of the fills, and the fills it does count are about 4 c/ct worse than the live ones. On 24 windows the P&L gap is not statistically significant, but the direction is consistent everywhere. That 4 c/ct is about the size of the whole −5 c/ct the replay reports, so **the replay's loss per contract cannot be taken as an estimate of live economics.**

Caveats:

- This is open-loop: the replay is not allowed to change later decisions.
- The tape is 5 s, not 2 s, which adds to the count pessimism.
- The Friday clip was 0.02–0.09, while the replay clip is 0.17.

## 2. 204 ladder taker triggers vs 0 B completions

This is the held-out half: 547 windows, 11-18..11-20. Each `taker_completion` evaluation is logged with its outcome.

| Arm | Evaluations | Admitted (qty>0) | Filled legs | Qty | Fees (0.11p(1−p)) | Net |
|---|---|---|---|---|---|---|
| B_LOCK | 10,712 | 0 | 0 | 0 | 0 | −82.00 |
| B_EV | 10,712 | 0 | 0 | 0 | 0 | −82.00 |
| C (LOCK) | 10,811 | 279 | **204** | 54.97 | $1.13 | −40.69 |
| C_EV (added) | 10,839 | 258 | 171 | 45.99 | $0.91 | −42.42 |
| C_MAKER_ONLY | – | – | 0 | 0 | 0 | −40.65 |

- **Attempts vs fills.** C admitted 279 crosses. In 75 of them no leg was placed that step: the ladder cancels its own working order first and crosses after reconciliation, or by then the maker had filled. **204 legs filled.** The replay assumes depth of clip × 100, so every leg that was placed filled.

  Why B never crosses:

  | Policy | MARGIN_BELOW_MIN | HOLDING_DOMINATES | NOTHING_UNMATCHED_NET_OF_WORKING | PRICE_OUT_OF_RANGE |
  |---|---|---|---|---|
  | LOCK | 7,024 | 681 | 2,266 | 741 |
  | EV | 0 | 7,705 | 2,266 | 741 |

  The structural reason is that B passes `maker_px`. Its hold value is then `max(q_held − basis, 1 − basis − maker_px − 0.02)`: the resting maker completion, valued at its full lock, always dominates. C instead passes `maker_pfill` and sets `maker_px=None`. The cross then only has to beat `q_held − basis`, followed by a P_FILL-weighted maker test (405 rejected `MAKER_RUNG_DOMINATES`).
- **LOCK (profit-only) vs EV (protection).**
  - Every C leg is a LOCK leg, with locked margin ≥ 1c; the mean is 22.6 c/ct "locked" against the held basis.
  - The held basis is sunk, though. The test `margin > q_held − basis` reduces to `q_complete − px − fee > 0`, so each LOCK cross is economically a **model-edge taker buy of the cheap side**.
  - All 204 legs had a positive model edge: $9.04 modeled on 55 ct. The model put the completing side's chance of winning at 49% qty-weighted, against an average price of 0.305. That side won only **36%** of the time (C_EV: 50% modeled, 30% won).
  - C_EV ("protection") crosses less often and is worse in net, at −42.42 vs −40.69.
- **Matched counterfactual paths.** These use the same window and the same state up to the leg. Leg k alone is removed, the window is re-run, and the difference is with − without:

  | Set | Legs | Qty | Δnet | 95% CI | Δmatched | Δresidual | Δfees | Δcontracts |
  |---|---|---|---|---|---|---|---|---|
  | C, all legs | 204 | 54.97 | **+0.17** | [−3.00, +3.46] | +5.45 | −5.28 | +0.81 | +42.1 |
  | C, leg side won | 65 | 19.65 | +6.01 | | | | | |
  | C, leg side lost | 139 | 35.32 | −5.84 | | | | | |
  | C, locked margin 0–5c | 17 | 3.54 | −0.17 | | | | | |
  | C, locked margin 5–15c | 64 | 12.75 | −0.20 | | | | | |
  | C, locked margin 15–30c | 74 | 22.34 | −0.87 | | | | | |
  | C, locked margin >30c | 49 | 16.34 | +1.41 | [−0.41, +3.58] | | | | |
  | C, first leg in window | 164 | | +1.17 | | | | | |
  | C, later legs | 40 | | −0.99 | | | | | |
  | C_EV, all legs | 171 | 45.99 | **−0.40** | [−2.97, +2.17] | | | | |
  | C_EV, later legs | 34 | | −0.96 | [−1.73, −0.28] | | | | |

  The $14.58 of "locked" margin becomes +$5.45 of extra matched P&L, because the maker would have completed 42 of the 55 contracts anyway. That gain is cancelled by −$5.28 of residual: the cross removes exactly the residual on the side that usually wins. **The incremental all-in value of the ladder's taker rung is zero within noise.** This agrees with C − C_MAKER_ONLY in HYBRID_HELDOUT ([−3.63, +3.86]). Taker fees are not what kills it: the model-edge signal is.

## 3. The 19 Friday taker fills

| | Live (venue) | Replay model at the same moment |
|---|---|---|
| Fills / qty / notional | 19 / 0.58 ct / $0.1172 | same orders, filled at book ask + 1 tick |
| Price | 12 of 19 filled 1–4c **better** than the limit (sweep improvement) | ask + 1 tick = the live limit in all 19; replay pays **$0.0072 more** |
| Fee | **$0.0000 itemized on every fill** | 0.11 p(1−p) = **$0.0093** (avg 1.6 c/ct) |
| Rebates | none recorded | none |
| All-in cost | $0.1172 | $0.1342 (+14%, +2.9 c/ct) |
| Settlement of the taker shares alone | +$0.0028 (4 won, 15 lost) | −$0.0142 |
| Pair cost vs held avg basis | 0.609–0.856, all ≤ 0.90 (LOCK-type completions) | – |

One taker order, 1605z DOWN, was cancelled unfilled.

**The replay overstates Friday's taker cost by about 2.9 c/ct**: 1.6c of fee that the venue never itemized, and 1.2c of price improvement that the replay ignores.

- The 0.0000 fee is what the venue recorded. Whether a fee is netted elsewhere is **unconfirmed** (LIVE_TAKER_AUDIT.txt), so do not assume zero going forward.
- At 0.58 contracts the sample is tiny.
- Friday's crosses are the same profit-only LOCK type as ladder C. Their realized share-level result, +$0.0028, is noise around zero, which is consistent with part 2.

## 4. Loss decomposition: first leg vs extensions

Each acquired share is valued at settlement as `q·(1{side won} − price) − fee`. This sums exactly to the window's net. Roles are taken from the inventory before each fill: OPEN when flat, EXTEND on the heavy or balanced side, COMPLETE on the light side up to the imbalance. The full tables, by price, time, fav/dog, won/lost, role×won and role×fav, are in `LOSS_DECOMP.txt`.

Net per contract by role, with share of quantity in brackets:

| Source | OPEN | EXTEND | COMPLETE | Total |
|---|---|---|---|---|
| **Live Friday**, 9.19 ct | +4.4c (21%) | +2.8c (38%) | −3.9c (42%) | **+0.34c**, +$0.031 |
| Open-loop replay on Friday orders, 4.56 ct | −0.8c (38%) | +5.7c (34%) | −19.5c (27%) | −3.7c |
| **Replay held-out C_MAKER_ONLY**, 756 ct | −8.8c (12%), −$8.14 | **−5.3c (61%), −$24.37** | −4.0c (27%), −$8.15 | −5.4c, −$40.65 |
| Replay held-out C, 807 ct | −8.8c, −$8.14 | −5.9c, −$28.14 | −1.9c, −$4.34 | −5.0c |
| Replay held-out A, 1,557 ct | −9.0c, −$8.38 | −5.6c, −$45.37 | −4.3c, −$28.25 | −5.3c |

Other cuts:

- **Favourite vs underdog.**
  - In the replay, 77% of contracts are underdogs (price < 0.5), at −5.8c.
  - Favourites run −4.1c in C_MAKER_ONLY; in A, which completes on the favourite more, they run −5.1c.
  - EXTEND on an underdog is the largest single cell: 398 ct at −5.8c, which is −$22.9, or 56% of the C_MAKER_ONLY loss.
  - Live Friday: underdogs +0.8c, favourites −0.3c.
- **Price bucket.**
  - The 0.2–0.6 band carries the loss in the replay: −6.4c to −7.0c on 63% of contracts.
  - The 0.6–0.8 band is close to zero.
  - Live shows the same shape: 0.2–0.4 at −14c and 0.6–0.8 at +12c, on about 2 contracts each.
- **Time in window.** The replay is flat at −4c to −6c in every 60 s bucket. Live is −1.1c in the first minute, +9.7c at 120–180 s, and −4c after 240 s (tiny n).
- **Conditional settlement.**
  - In the replay, 71% of all contracts end on the losing side. EXTEND loses (−24c/ct) 77% of the time.
  - Prices paid did not reflect this: the realized win rate of underdog EXTEND shares was 17% at an average price of 0.227.
  - That 5c gap is the loss.
- **Opportunity cost of capital.**
  - Replay: $260 of capital, about 900 $-minutes, so −$2.71 per $-hour tied up.
  - Live: $3.98 of capital, 14.3 $-minutes, so +$0.13 per $-hour.
  - Holds are under 5 minutes, so any plausible hurdle rate is below $0.001 in total. **The opportunity cost of capital is negligible against the trading result.**

**Answer to part 4.**

- **In the replay, the ~5c/ct loss is mostly extensions.** EXTEND accounts for 60–69% of the loss dollars at −5.3c to −5.9c/ct, and the bulk of that is underdog extensions in the 0.2–0.6 band. First legs are worse per contract (−8.8c) but only 12% of the quantity, so about 20% of the dollars. Completions are the least bad.
- **Live Friday does not reproduce this.** First legs and extensions were positive and completions negative, but at 9 contracts every cell is within outcome noise (±40c per share).
- Part 1 shows the replay fill model systematically keeps trade-through, adverse fills. The replay's extension loss is therefore at least partly an artifact of the fill model. It is not yet a demonstrated property of the controller.

## Honest verdict

1. **The replay is pessimistic.** It catches about 50% of live maker fills, about 5 s late, with zero false fills. The fills it keeps are about 4 c/ct more adverse than live, and taker cost is about 3 c/ct too high. On Friday's own orders it turns venue +$0.031 into −$0.169. That gap is not statistically significant at 24 windows, but every component points the same way. **Its −5 c/ct is not a usable estimate of live economics, and none of its arms should be promoted or rejected on that number.** This matches the earlier parity failure.
2. **The 204 ladder crosses are profit-only LOCK crosses, and each one is really a model-edge bet on the cheap side.** The p_up model overrates that side (49% modeled vs 36% won). On matched with/without paths their incremental value is +$0.17 [−3.0, +3.5]: zero. B crosses 0 times because it values the resting maker completion at full lock. EV ("protection") is no better.
3. **The Friday taker fills cost less than the model says:** 0 itemized fee and about 1.2c of price improvement. The fee is **unconfirmed, not zero**. Settled +$0.003 on 0.58 ct.
4. **The replay's loss sits mostly in extensions** (about 60–69%, mainly underdog extensions at 0.2–0.6). This is not confirmed live, and part 1 implies the replay overstates it.

Nothing here supports a live change, a taker activation or a parameter change. A fill model calibrated on live touch-fills, using the 12-04 and 12-09 lane books, has to come before any replay arm can be ranked by economics.
