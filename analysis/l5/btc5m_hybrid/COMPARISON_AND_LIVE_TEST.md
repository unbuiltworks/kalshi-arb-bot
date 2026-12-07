# BTC5m: hybrid shadow engine vs the current straddle controller

Label: **ARITHMETIC REPLAY ON PUBLIC QUOTES. Not an executable profit.** Offline
only; nothing was deployed, no variable set, no order placed.

Script: `analysis/l5/btc5m_hybrid/compare_controllers.py`; output:
`analysis/l5/btc5m_hybrid/comparison_result.json` (deterministic, ~15 s).

## Data and method

* 187 settled BTC5m windows from the aligned public recorder
  (`analysis/l5/btc5m_accumulation/btc5m_aligned_20261112.jsonl.gz`, 2026-11-11..12):
  UP/DOWN bid/ask, venue-index reference `p_up`, time in window, settled outcome.
  The tape has **no size at any level and no trades**.
* Causal: each controller decides every 10 s (the requote life the repo's own
  replays use) from the current row and its own simulated inventory only.
* Same fill rule for both, no forced fills, no pairing: a maker buy at x fills
  only if a later recorded ask of that side is ≤ x within 10 s
  (`touch_through`; `strict_through` requires ask < x). Marketable orders
  (hybrid TAKER_* / SELL) fill at the recorded touch they cross and pay the
  crypto taker fee 0.11·q·p·(1−p), banker's rounded. A crossed order fills in
  full (no depth on the tape; our clip is cents). Maker fee 0, no rebate, no
  rewards.
* Straddle = `C.decide` with the configuration the repo's replays call "live"
  (`entry_filter_study.BASE`: STRADDLE, clip $0.05, book-relative, pair
  ceiling 0.99, side $0.30, unmatched $0.10, window loss $0.20, …).
* Hybrid = `l5_btc5m_hybrid_shadow.evaluate_step` with the same Params; its
  chosen alternative is executed under the same fill rule.

## Results (USD per window, mean [95% bootstrap over windows], sd)

`touch_through`:

| controller | net / window | sd | fills | fees | windows traded |
|---|---|---|---|---|---|
| straddle (current) | **−0.0246** [−0.0382, −0.0099] | 0.098 | 3084 | 0 | 187 |
| hybrid, faithful (tape depth missing) | 0.0000 | 0 | 0 | 0 | 0 |
| hybrid, depth assumed, reference fair, taker entry on | −0.0386 [−0.0488, −0.0284] | 0.071 | 974 | 0.89 | 185 |
| hybrid, depth assumed, maker only | −0.0428 [−0.0533, −0.0311] | 0.077 | 958 | 0.69 | 185 |
| hybrid, depth assumed, book-mid fair | −0.0007 [−0.0015, +0.0000] | 0.0055 | 15 | 0 | 5 |

Paired (same window) hybrid − straddle: faithful +0.0246 [+0.0099, +0.0382];
depth-assumed reference fair −0.0141 [−0.0305, +0.0022]; maker-only −0.0183
[−0.0351, −0.0012]; mid fair +0.0239 [+0.0093, +0.0377].

`strict_through`: straddle −0.0354 [−0.0468, −0.0236]; hybrid reference fair
−0.0413 [−0.0514, −0.0310]; maker only −0.0445; mid fair −0.0006; paired
reference-fair − straddle −0.0060 [−0.0206, +0.0084].

### Action distribution (touch_through; decisions every 10 s, 4,203 per controller)

* straddle: PLACE both sides 1990, PLACE DOWN 628, PLACE UP 715, HOLD
  SIDE_CAP_REACHED 825, HOLD ENTRY_WINDOW_CLOSED 45.
* hybrid faithful: HOLD (missing_input: depth) 4203 — the correct behaviour on
  an input without depth; on production the authenticated socket supplies it.
* hybrid depth-assumed, reference fair: HOLD (economic) 1838, MAKER_REPLENISHMENT
  975, TAKER_INITIATION 608, MAKER_COMPLETION 426, TAKER_COMPLETION 151,
  BOTH_SIDED_OPEN 80, MAKER_INITIATION UP 28 / DOWN 30, REDUCTION_SELL 29,
  LOCK_AND_GROW 28, SAME_SIDE_ACCUMULATION 10.
* hybrid depth-assumed, mid fair: HOLD (economic) 4163, BOTH_SIDED_OPEN 19,
  MAKER_REPLENISHMENT 15, MAKER_INITIATION 4, TAKER_COMPLETION 2.

### Reading

1. The current straddle loses ~2.5 c/window (3.5 c strict) on this tape, at
   zero fees — consistent with the repo's earlier replays.
2. The hybrid engine **does not beat it when it trades on the reference
   probability**: −3.9 c/window, worse by 1.4 c (interval includes 0). Its
   trades are driven by `p_up` vs the book; the repo already found the
   reference model forecasts worse than the market (WEIGHTING_AUDIT_20261120,
   Brier +0.0069), and the replay agrees: directional taker and maker entries
   lose.
3. With the book mid as fair the engine almost never finds a positive-EV
   action after the 1 c adverse allowance (5 of 187 windows traded) and its
   "improvement" (+2.4 c/window paired) is **abstention**, not better trading.
4. No configuration here shows a positive net per window with an interval
   above zero. The engine's value on this lane is currently diagnostic
   (named reasons, worst cases), not demonstrated profit.

## Predeclared criterion for a future live test (declare before arming)

Unit: one settled BTC5m window. Metric: **settled net P&L per window after
venue fees**, venue-confirmed fills and settlements only (lane = account
ledger = cash within $0.005, as the existing campaign rule).

* Design: alternating windows by window index (even = hybrid-driven arm, odd =
  straddle control), same caps, same clip, same fee coefficient; the shadow
  record is logged in both arms.
* **Success** (both required): (a) hybrid arm mean net/window > 0 with the
  one-sided 95% lower bound > 0; (b) hybrid − control mean difference > 0 with
  one-sided 95% lower bound > 0 (Welch, windows as units).
* **Failure / stop**: cumulative settled loss reaches the loss budget, or at any
  checkpoint of 50 windows the hybrid arm's 95% upper bound is below 0, or any
  window loses more than the per-window cap ($0.20).
* Secondary (reported, not pass/fail): fill edge 30 s after fill ≥ 0; matched
  vs unmatched lines; share of HOLDs by kind.

## Sample size and loss budget

Variance inputs (all offline):

| source | n windows | sd per window |
|---|---|---|
| this replay, straddle, clip $0.05 | 187 | $0.098 (touch) / $0.080 (strict) |
| this replay, hybrid depth-assumed | 187 | $0.071 |
| `SMALL_CAPITAL_PLAN.md` replay | 1,091 | $0.096 |
| realized live windows (2026-11-20 1420z −0.0114, 1705z −0.0151; 11-21 0620z +0.0195, 1420z −0.0408, 1630z −0.0196, 1640z −0.0289; `LIVE_FILL_ECONOMICS_RESULT.txt`, `CAMPAIGN_20261121_*.md`) | 6 | $0.020 (mean −$0.0161; sd 95% range ≈ $0.013–0.050) |

Windows needed, one-sided α = 0.05, power 0.80 (n = ((1.645+0.842)·sd/δ)²;
two arms ×2 per arm):

| sd | δ = +$0.005 | δ = +$0.01 | δ = +$0.025 |
|---|---|---|---|
| $0.020 (realized, small clip) | 100 one-arm / 200 per arm | 25 / 50 | 4 / 8 |
| $0.050 (upper bound of realized sd) | 618 / 1,236 | 155 / 310 | 25 / 50 |
| $0.098 (replay) | 2,356 / 4,712 | 589 / 1,178 | 95 / 189 |

Loss budget ≈ N·|μ| + 2·sd·√N (expected drift at the current controller's loss
rate plus a two-sd tail):

* realized scale (μ −$0.016, sd $0.02): 50 windows ≈ $1.08; 100 ≈ $2.00;
  2×155 (δ = 1 c at sd $0.05) ≈ $6.7.
* replay scale (μ −$0.025, sd $0.098): 95 ≈ $4.2; 190 ≈ $7.4; 600 ≈ $19.5.

**Can $0.15 to $3 support a meaningful test?**

* **$0.15: no.** It covers about 6–9 windows at the current loss rate; the
  minimum detectable effect there is ≈ 7–10 c/window, far larger than any
  plausible improvement (the whole straddle loss is 2.5 c). It can only show
  the mechanics (records, no orders from shadow, reconciliation).
* **$3: only for a large effect, and only at the small realized size.** At
  sd ≈ $0.02 and −1.6 c/window it buys ~150 windows: minimum detectable
  effect ≈ 0.4 c/window one-arm, ≈ 0.8 c/window between two arms of 75 —
  *if* the realized sd (6 windows) holds. At the upper sd bound ($0.05) it is
  ≈ 1 c / 2 c. If the true sd is nearer the replay's $0.10 (−2.5 c/window),
  $3 buys ~80 windows and the detectable effect is ≈ 2.7 c one-arm / ≈ 5 c
  between arms, i.e. only "the hybrid removes the straddle's whole loss".
  Given this replay shows no hybrid variant with a positive mean, and the
  abstaining variant trades in ~3% of windows (a $3 test would observe only a
  handful of traded hybrid windows), **$3 cannot
  distinguish a realistic improvement from noise**; it can test abstention
  (net ≈ 0 vs control) and mechanics.
