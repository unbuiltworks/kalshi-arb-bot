# PMUS sports trading-first: inventory management, queue preservation and the edge clip (29 Nov 2026)

Branch `dev/l5-inventory-queue`, base `ea1be7cc0` (the integrated tree
deployed as release `4a70bb96f`). **Development only: not deployed, not a
release branch.** Every behaviour below is OFF by default; with the new
flags unset the controller is byte-identical to the base in the
equivalence harness (10 configurations). No limit and no limit default is
changed; every order stays a post-only maker bid; the 2c entry edge against
the conservative independent fair is untouched.

**Labels.** Every replay figure is **OFFLINE / THEORETICAL / PRE-REWARD**:
recorded two-venue books, modelled maker fills (`touch`, `through`,
`queue`), recording holes void resting bids (default-on gap guard), maker
fee 0, rewards not modelled, settlement from the public market record.
Nothing here is realized. IS = 21 Nov tape (3.77 recorded hours, 65 games),
OOS = 28 Nov tape (5.71 recorded hours, 84 games).

## 0. Edge clip: four contracts at >= 3c of edge (owner decision to enable)

Owner, 29 Nov: "Prepare a four-contract, minimum 3-cent edge configuration
for bounded validation."

### What it does

`PMUS_RN1_EDGE_CLIP_QTY=4` with `PMUS_RN1_EDGE_CLIP_MIN_USD=0.03` (code:
`src/pmus_sports_two_sided.py`, `Engine.rn1_edge_clip`, `order_clip`,
`edge_clip_allows`; tests `tests/test_pmus_edge_clip.py`, 19).

* A trading-first **opening or same-side extension, level 0 only**, is
  sized up to 4 contracts when `conservative fair - order price >= 0.03`
  (the settled band's least favourable bound, the same fair the 2c test
  uses). Below 3c it is the ordinary 2. The largest whole size (4, then 3)
  that passes the trading-first test again at that size and keeps the
  per-market and campaign caps with every planned bid filled is used.
* Never while a jump or volatility pause is in force: deepened pause bids
  keep their existing reduced size. Never a ladder level (levels behind a
  4-contract bid stay at 2). Never when the ordinary size was already cut
  (caps, directional sizing, volatility shrink).
* A **completion** is sized to the imbalance, up to 4 (it reduces risk;
  the 0.97 pair cap is its limit).
* **Final gate:** `order_clip(slug, stage, side, px, qty)` returns 4 only
  for stage `rn1_open` / `rn1_extend` on a sports market when trading-first
  is on, no pause is in force, the decision's grant for exactly that side
  and price is fresh (<= 10 s), and the edge is >= 3c against BOTH the
  decision's conservative fair and an independent read of the fair at the
  gate; or for a completion no larger than the imbalance. Anything else
  above 2 is refused `size_above_maximum` as today.
* **Safety latch:** an open order above 2 must carry the mark the gate's
  admission wrote (`edge_clip: "edge"` on an opening stage, `"completion"`
  on a completion stage) and be <= 4 with the flag on. Any other sports
  order above 2 latches `order_qty_exceeds_clip`, as today. Removing the
  flag while a marked order rests also latches (fail closed): roll back
  under the submission lock, with no opening bids resting.
* **Unchanged and tested at 4 and 8 markets** (scripted campaign, every
  step): $12 per market, $5 per-market unpaired, $60 campaign spend, $10
  aggregate unpaired, pair cap 0.97, the campaign stop at the exact
  valuation (a 4-contract bid on a flat market is charged 4 x price), the
  latch clear throughout. Separately tested: residual cap shrinks 4 to 3
  to 2; the loss stop refuses a 4-lot that does not fit; the
  resting-exposure budget (`PMUS_RN1_SCALE`) is charged the 4-lot's exact
  cost; pause-depth bids stay at their size; daily stop, account limit and
  drawdown are reached through the unchanged final gate.

### Measured (replay, both tapes, three fill models, gap guard on)

Script `analysis/l5/sports/throughput/edge_clip_eval.py`, output
`throughput/EDGE_CLIP_20261129.txt`. Paired = edge clip minus clip 2 over
markets traded by either, +/- SE (n markets).

| Configuration | Tape | Fill model | Fills (clip 2 / edge clip, of which above 2) | Contracts | Settled P&L | Paired +/- SE (n) | Worst market | Peak unpaired |
|---|---|---|---|---|---|---|---|---|
| Every market quoting, live policy | IS | touch / through | 2 / 2 (0) | 4 / 4 | +0.06 / +0.06 | 0.00 (1) | +0.06 | 1.34 / 1.34 |
| | IS | queue | 26 / 26 (9) | 52 / 68 | +3.27 / +3.17 | -0.10 +/- 0.95 (8) | +0.06 | 4.02 / 4.44 |
| | OOS | touch | 13 / 13 (4) | 24 / 32 | -0.80 / -0.60 | **+0.20 +/- 0.13 (7)** | -1.59 | 3.36 / 3.36 |
| | OOS | through | 7 / 7 (4) | 13 / 21 | -2.00 / -1.73 | **+0.28 +/- 0.17 (5)** | -1.59 | 3.29 / 3.29 |
| | OOS | queue | 22 / 23 (8) | 44 / 62 | -0.08 / +1.26 | +1.34 +/- 0.67 (13) | -1.59 | 6.85 / 9.60 |
| Every market quoting + pause-depth (deployed policy) | IS | touch / through | 4 / 4 (0) | 8 / 8 | +0.22, +0.25 unchanged | 0.00 (2) | +0.06 | 1.39 |
| | IS | queue | 34 / 34 (10) | 68 / 86 | +3.76 / +4.54 | +0.78 +/- 0.38 (9) | +0.06 | 4.07 / 5.13 |
| | OOS | touch | 22 / 22 (4) | 42 / 50 | +0.40 / +0.60 | +0.20 +/- 0.14 (13) | -1.59 | 8.54 / 8.54 |
| | OOS | through | 12 / 12 (4) | 23 / 31 | -1.15 / -0.86 | +0.28 +/- 0.19 (8) | -1.59 | 5.00 / 5.00 |
| | OOS | queue | 34 / 33 (8) | 68 / 82 | +1.28 / +2.54 | +1.26 +/- 0.65 (19) | -1.59 | 10.15 / 12.90 |
| 4 slots, pause-depth, pace 3/min (deployed) | IS | touch / through | 0 / 0 | 0 | 0 | - | - | 0 |
| | IS | queue | 6 / 2 (0) | 12 / 4 | +0.20 / +0.06 | -0.14 +/- 0.17 (3) | +0.06 | 1.27 / 1.12 |
| | OOS | touch / through | 0 / 0 | 0 | 0 | - | - | 0 |
| | OOS | queue | 5 / 5 (3) | 10 / 16 | -1.43 / +1.48 | +2.91 +/- 1.64 (5) | -1.59 / +0.08 | 2.67 / 5.50 |
| 2 slots, live policy | OOS | touch / through | 1 / 1 (0) | 2 / 2 | -1.59 | 0.00 | -1.59 | 1.59 |
| | OOS | queue | 2 / 3 (1) | 4 / 8 | +0.28 / +0.74 | +0.46 (1) | +0.28 / +0.74 | 0.92 / 1.84 |

**How often the edge is >= 3c, and where.** Of new opening/extension orders
with every market quoting (live policy): IS 1,458 of 3,230 (45%), OOS 2,004
of 5,992 (33%). With pause-depth on the share of ALL orders is lower (21% /
11%) because paused orders are never sized up. **By depth: 72 to 73% of the
4-contract orders are one cent behind the touch and 26 to 27% two cents
behind; under 2% are deeper; none is at or inside the touch.** A bid with
3c of edge is by construction 1 to 2c behind the touch, which is why few of
them fill: 4 of 13 / 4 of 7 OOS fills (touch / through), 8 to 10 of 22 to
34 under the queue model.

**Reading.**

* It reproduces the earlier gap-corrected estimate: OOS +0.20 +/- 0.13
  (touch, 1.5 SE) and +0.28 +/- 0.17 (through, 1.6 SE), was +0.27 +/- 0.19
  and +0.61 +/- 0.42 with the simpler rule (which also upsized paused bids
  and did not size completions).
* It does not change which orders fill (the same 13 / 7 fills OOS); it
  makes 4 of them twice as large. The same worst market (-1.59, a
  2-contract fill below 3c) in every row.
* The queue model's larger figures (+1.3 OOS, -0.10 +/- 0.95 IS at the live
  policy) carry the queue model's own uncertainty (section on calibration);
  at four slots the queue result is path noise in both directions (IS 6
  fills become 2, OOS -1.43 becomes +1.48 on 5 fills).
* Peak unpaired rises where 4-lots fill (queue: $6.85 to $9.60 with every
  market quoting; the every-market universe has no $10 aggregate ceiling
  in the replay, the engine does).
* In sample the touch/through models have no 4-contract fill at all: **the
  evidence is two out-of-sample figures at about 1.5 SE on 4 fills.** Not
  demonstrated; not negative anywhere at touch/through.

### Bounded-validation packet

Exact variables (everything else as deployed in `4a70bb96f`):

```
PMUS_RN1_EDGE_CLIP_QTY=4
PMUS_RN1_EDGE_CLIP_MIN_USD=0.03
```

Unchanged and required as they are: `PMUS_RN1_TRADING_FIRST=1`,
`PMUS_RN1_TF_EDGE_USD=0.02`, `PMUS_RN1_QTY=2` (the account clip stays 2),
`PMUS_RN1_PAIR_CAP=0.97`, `PMUS_RN1_PER_MARKET_USD=12`,
`PMUS_RN1_RESIDUAL_CAP_USD=5`, `PMUS_RN1_TOTAL_SPEND_USD=60`, aggregate
unpaired $10, campaign stop $6.50 with `PMUS_RN1_LOSS_STOP_COUNTS_RESTING=1`
and `PMUS_RN1_LOSS_STOP_EXACT=1`, the daily stop, the account limit, final
gate and safety latch on.

Worst case (prices in the 0.20 to 0.92 band; a bid loses its full cost if
it fills and its side loses):

| | at 0.30 | at 0.50 | at 0.65 | at 0.80 | at 0.92 |
|---|---|---|---|---|---|
| One 4-contract bid | $1.20 | $2.00 | $2.60 | $3.20 | $3.68 |
| The same bid at 2 contracts (today) | $0.60 | $1.00 | $1.30 | $1.60 | $1.84 |
| 4-contract bids the $6.50 stop lets rest at once (flat book, nothing realized; the gate refuses at worst <= -6.50) | 5 | 3 | 2 | 2 | 1 |
| 2-contract bids, the same test | 10 | 6 | 4 | 4 | 3 |

Per market: unpaired cost never above $5 (so after one 4-lot at 0.65
fills, $2.60 unpaired, a second same-side 4-lot is cut to 3 or refused),
spend plus completion reserve never above $12 (three 4-lots at the 0.97
pair cost). Campaign: unpaired never above $10, spend never above $60, and
realized loss plus all unpaired plus every resting bid at the exact
valuation stays inside $6.50: **the larger clip cannot lose more than
today's stop; it reaches the stop with fewer bids.** Under the stop the
engine therefore rests about half as many markets' openings when they
qualify for 4 (3 at mid prices instead of 6).

Success criteria for a bounded window (one window, the deployed market
count, in play):

1. Zero safety-latch trips, zero `size_above_maximum` refusals of an order
   the controller itself built, zero cap or stop breaches in the audit.
2. Heartbeat `edge_clip.sized_up > 0` and at least one filled order above
   2 contracts, each with `FILL_MARKOUT` recorded.
3. Every order above 2 in the log has `fair_conservative - px >= 0.03` in
   its `RN1_QUOTE` record and no pause in force.
4. Completion of a 4-contract leg inside the pair cap (PAIR_LOCKED with
   `avg_pair_cost <= 0.97`), or the residual inside the $5 cap.
5. Economic read after settlement, per filled order above 2: settled result
   and 5 / 30 / 120 / 300 s markouts against the 2-contract fills of the
   same window. No pass/fail threshold on P&L from one window; the replay
   says to expect about a third of opening orders sized up and 0 to 4 such
   fills.

Stop early if: any latch or breach; two consecutive 4-contract fills with
300 s markouts worse than -3c; or the stop is reached.

Rollback: set the submission lock (or wait for the window end) so no
opening bid rests, then remove the two variables and redeploy. With no
order above 2 resting, removal is a pure return to today's behaviour. A
marked order still resting when the flag disappears trips the latch by
design.

**Verdict: READY for a bounded validation window as an owner decision; not
enabled.** It is the only sizing change with a non-negative paired result
at both older fill models out of sample; its support is 4 larger fills.

(Sections 1 to 7, refresh tolerance, inventory skew, replenishment, the
calibrated queue model, follow in later commits.)
