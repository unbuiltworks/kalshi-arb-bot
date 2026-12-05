# BTC5m whole-position dynamic management: PRE-REGISTRATION (5 Dec 2026, ~21:55Z)

**Written and committed before any policy outcome was computed.** The only numbers computed before this file are (a) the identity replay of the baseline, which reproduces the committed baseline exactly (settled −$0.1580, matched +$0.9413, residual −$1.0993 over 97 current-build windows), and (b) the live cancel→ack latency (below). No policy, control or oracle has been run.

**Labels.** Every policy figure will be a REPLAY counterfactual on logged books. Replay ≠ shadow ≠ live ≠ realized.

## 0. Capability finding that shapes the design: sales

- **The release does not send sales.** `src/l5_btc5m_execution.py` `_order_fault` (release 8f2cbe6f6, lines ~3351–3354) refuses every order whose intent is not `BUY` (`ONLY_MAKER_BUY_SENT`), and every crossing order that is not a pair completion keeps `TAKER_NEVER_SENT`. The legacy favourite controller's `EXIT_OR_FLIP` SELL (`src/l5_btc5m_controller.py` ~L3947–4058) is therefore never sent. The evaluator's `REDUCE` candidate carries the hard block `SELL_NOT_SUPPORTED` (`src/l5_action_value.py`, `allow_sell: False`).
- **On this venue a sale is economically the same order as buying the other side.** PMUS is a single signed instrument per market: selling q UP at b and buying q DOWN at 1 − b give identical settlement payoffs, the same symmetric fee θ·p(1−p), and the venue nets the pair to cash (`src/pmus_l5_payoff.py` docstring "PMUS NETTING"; escape-hatch report §2 measured a maximum payoff difference of 0 over 1,376 states; unified evaluation §5). The only differences are bookkeeping: a sale would not consume the lane's side cap, and a sale cannot exceed the held quantity.
- **Consequence.** "Reduce excess through executable sales" and "buy the opposite side when superior to selling" are evaluated as one action: a hedge of the excess, either as a TAKER (≡ market sale at the bid) or as a MAKER at the short side's touch (≡ resting sale at the heavy side's ask). A bot-sent SELL would be a new permission requiring owner approval; it is not implemented or proposed, because it adds no economic action the BUY path cannot already express.

## 1. Data, population, split

- **Population:** the 97 current-build windows with fills (2026-12-04 1405z → 2026-12-05 1655z), the population of `reports/l5_btc5m_next_improvement_20261205.md`. Inputs: `reports/evidence/residual_paths_20261205/fills131.pkl.gz` (venue-confirmed fills, step that reported them, actual imbalance before each fill, outcome) and `steps_131.csv.gz` (per-STEP book: UP bid/ask with displayed sizes; DOWN bid = 1 − UP ask).
- **Split:** chronological halves by window start: H1 = first 48 windows, H2 = last 49.
- **Fresh sample for P1 only:** the 12-05 windows (registered on 12-04 by `reports/l5_btc5m_escape_hatch_20261204.md` §7 and never evaluated since).
- **$/day:** per-window mean × 288. **CIs:** 95% window-clustered bootstrap, 5,000 draws, of the per-window paired difference policy − baseline.

## 2. Counterfactual trajectory simulator (fixed before outcomes)

Each window is replayed STEP by STEP (~5.5 s) from the logged state.

1. **Logged path.** Venue-confirmed fills are applied at the STEP that reported them, at their actual price. Fills reported by `SYNTHETIC_VENUE_FINAL` (late venue fills) are applied at the end.
2. **Policy overlay.** A policy may add ONE working order (or one taker fill) per step, on top of the logged controller. Decisions only at STEPs that are armed, two-sided (bid and ask present), at t < 270 s (the live entry window) and after the window's first logged fill.
3. **Divergence (the controller's reaction is not observable).** Once the overlay changes inventory, the logged controller would have seen a different position. Three bounds:
   - **COUPLED (primary).** The controller sizes completions to the deficit net of working orders on that side. Each logged fill's completing part (by the ACTUAL imbalance before it) is truncated to the counterfactual deficit net of the overlay's working quantity on that side; its extending part is kept. This is the convention of `scripts/l5_btc5m_eval/residual_paths/replay.py`.
   - **ADDITIVE (robustness).** Every logged fill is kept unchanged.
   - **FREEZE (volume lower bound, reported only).** After the first overlay fill, no further logged fills.
4. **Maker fills of overlay orders (conservative, primary).** An overlay BUY of side s resting at price p since step k fills in full at p at the first later step whose side-s ask is **strictly below p** (the book traded through our level, so every bid at p was consumed). Queue position is ignored only in the **OPTIMISTIC** sensitivity (fill when the side-s ask ≤ p). Fill quantity: our order is 0.01–0.20 contracts against displayed sizes of tens to thousands, so a through-fill is full; at-touch optimistic fills are also full.
5. **Cancel latency.** Measured live: cancel→ack median 0.171 s, p90 0.221 s, p99 0.302 s (185 acknowledged cancels in the 12-04/12-05 SESSION_REPORTs; `cancel_lat.py`). An overlay order cancelled or repriced at step k+1 is therefore fillable through the step-k+1 snapshot (the trade-through seen at k+1 happened before the decision) and not after; the residual 0.3 s exposure is < 6% of a step and is not modelled.
6. **Taker fills.** At step k: price = side ask + 1 tick (slippage), quantity ≤ 0.75 × displayed ask size, one order ≤ $0.10 notional (the live taker cap), fee **0.11·p·(1−p)·q** (the executor's planning floor; primary). Sensitivities: fee 0.0695·p(1−p) (venue formula) and 0 (the venue charged $0.0000 on our 0.01–0.03-share takers in the 1500z A/B). **Pessimistic latency** sensitivity: price = max(ask_k, ask_{k+1}) + 1 tick.
7. **Hard limits on the overlay:** side cost ≤ $0.30 (counterfactual inventory), worst outcome ≥ −$0.20 after the action, taker ≤ $0.10, quantities on the 0.01 grid, min 0.01.
8. **Settlement** from the venue outcome of each window (`won`). Taker fees enter the side's cost (they lower both outcomes).
9. **Metrics per window:** settled = winner's quantity − total cost (incl. fees); matched = min(qU, qD) × (1 − avgU − avgD) with fee-inclusive averages; residual = settled − matched; matched pairs completed above $1 (FIFO); fees; filled contracts; matched contracts; capital (filled cost); overlay actions.

## 3. Candidate policies (decisions of the EXISTING engines; no new thresholds)

All policies call the release's own modules, imported read-only from the release checkout: `pmus_l5_payoff` (`state`, `buy_plan`) and `l5_action_value` (`evaluate`). Parameters are the modules' own defaults unless stated; nothing is tuned on outcomes.

| ID | Policy | Engine decision | Action form |
|---|---|---|---|
| **P1** | **Escape hatch, as pre-registered on 12-04** | At the first step with whole-position mark (at the mid) ≤ −$0.01: buy the short side (payoff engine `state().short`) as a taker, sized to maximise the post-trade worst case within depth, caps and the $0.10 taker cap ("dynamic D ≡ E add-on"). Once per window. | taker hedge ≡ market sale of excess |
| **P2** | **Payoff-engine taker hedge, every step** | `buy_plan(short side, px = ask + tick, edge = mid − px − fee, cfg = engine defaults except hedge_max_cost = 0.05)`. The engine default `risk` = 0.25 and `keep` = 0.5. The default `hedge_max_cost` = 0.02 would refuse every taker hedge (a taker's measured cost, half-spread + tick + fee ≈ 3–4 c, exceeds it); 0.05 is the smallest round value that admits one, and that refusal under defaults is itself reported. | taker hedge ≡ market sale |
| **P3** | **Evaluator maker hedge, every step** | `evaluate()` with the live default model plus `risk_tiebreak = True`, `guarantee_ev_tolerance = 0`: the action is `best` if it is not HOLD, else `best_guarantee` (the feasible buy that most raises the fill-weighted guaranteed payoff at EV ≥ 0). Re-decided every step: keep the working overlay order if the decision is unchanged, otherwise cancel and replace (hold / cancel / replenish). | maker hedge ≡ resting sale of excess |
| **P4** | **Payoff-engine adaptive sizing of accumulation (reference)** | Every logged fill's extending part (beyond balance, excluding the window's opening orders) is resized to `buy_plan` at its own price with edge = 0 (the evaluator's measured default: maker fill-time edge 0), risk = 0.25. Completions are kept. Expected to collapse to "no extension beyond balance" for every risk > 0 (dJ/dq = −risk·p); included because the owner asked for adaptive sizing, and expected to fail the volume floor. | subtractive |

Not re-run (failed or static, per the brief and prior reports): extend cutoff, completion depth cap, adverse-move cancel, post-only hold-off, momentum gate, queue position as an edge input, fixed-size favourite accumulation, averaging down, exit-and-stop, capital reserve, smaller entry clip, profit-funded accumulation, lock-preserve variants. The no-avg-down guard is in live A/B and is not prejudged.

**Controls and references.**
- **Random-timing control (P1–P3):** per window, the same number of overlay hedge fills with the same quantities and the same action form (taker or maker at the touch with the same per-step repricing), started at uniformly random eligible steps (eligible = decision step with counterfactual excess ≥ 0.01; the hedge goes on the short side, capped at the excess). 200 seeds.
- **Equal-volume random drop (P4):** the same extending contracts per window dropped at random among extending candidates (`replay.random_drop`). 200 seeds.
- **Oracle (upper bound only, never a policy):** per window, the single taker hedge (any eligible step, max-worst sizing) with the best settled outcome, chosen knowing the winner.

## 4. Primary metric and pass rule (per policy; COUPLED; conservative maker fills; taker fee 0.11)

A policy PASSES only if **all** hold:

1. **Residual reduction:** Δresidual $/day ≥ +$0.50 (≈15% of the −$3.26/day baseline) and its 95% CI lower bound > 0.
2. **Matched non-inferiority:** Δmatched $/day 95% CI lower bound > −$0.50 (≈18% of +$2.79/day).
3. **Net:** Δnet settled $/day > 0 at the point estimate in BOTH halves.
4. **Better than hedging at random:** full-sample Δnet ≥ the 90th percentile of its 200 random controls.
5. **Volume floor:** matched contracts ≥ 80% of baseline AND total filled contracts ≥ 80% of baseline.
6. **Robust to divergence:** under ADDITIVE, Δnet > 0 and Δresidual > 0.

The OPTIMISTIC fill model, the lower fees and the pessimistic latency are reported as sensitivities. They cannot rescue a FAIL. A policy that passes only at fee 0 or only with optimistic fills is labelled fee- or fill-dependent and FAILS. P1 is additionally reported on its fresh 12-05 sample.

## 5. What happens on PASS / FAIL

- **PASS:** the smallest default-off change in a new worktree `/home/user/wt-wpm` (branch `l5-btc5m-wpm` from the tip of `l5-btc5m-next`), unset byte-identical (parity driver), `pytest tests/ -q -k "btc5m or action_value"`, evidence under `reports/evidence/whole_position_dynamic_20261205/`, and a documented (not requested) bounded live-validation proposal. Nothing armed.
- **FAIL:** no code change; the report states why, with effect sizes.

Scripts: `scripts/l5_btc5m_eval/whole_position/`. Report: `reports/l5_btc5m_whole_position_dynamic_20261205.md`.
