## 4. Does the recorded night support the thesis? (DESCRIPTIVE / SIMULATED; one night; no live parity)

**Reversals are frequent. That part of the thesis holds.** 95% of windows have two or more alternating swings of 10c or more (mean 8.5 a window); 65% have two or more of 20c or more. After a side falls 5-20c below its opening bid, the other side becomes maker-reachable at a pair of 0.96 or better in 72-88% of cases, usually within 10 seconds (median 4-7 s), and at 0.90 or better in 60-70%. The add is lost outright (no completion even at 1.00 and the side loses) in only 1-8% of falls.

**They are not frequent enough to pay for the failures, at any depth or time measured.** A completed pair at 0.96 earns 4c; an uncompleted fall bought at 30-45c that loses costs 30-45c. Break-even therefore needs 88-92% completion at 0.96 (84% for a 30c fall); observed is 88% / 79% / 83% / 74% / 65% for falls of 5 / 10 / 15 / 20 / 30c. Put as a one-way share: the uncompleted share must stay under 8-12% (16% at 30c); observed is 12-35%.

| plan | EV per share bought on a fall, reference (a), THROUGH, all times | reading |
|---|---|---|
| complete at pair <= 0.96 | -1.2 (1.2) / -2.8 (1.3) / -1.7 (1.3) / -3.5 (1.4) / -4.2 (1.5) cents for falls of 5 / 10 / 15 / 20 / 30c | negative at every depth; 2 se or more below zero at 10, 20 and 30c |
| complete at pair <= 0.98, <= 1.00 | -0.8 to -2.9 | negative at every depth |
| hold to settlement | -1.9 / -2.4 / -4.4 / -1.8 / -6.5, se 3.8 | not distinguishable from zero; the side wins about as often as its price says (41% at 43c, 35% at 38c, 29% at 33c, 27% at 29c, 14% at 21c), slightly less |
| POST HOC: complete at <= 0.90 or <= 0.80 | -2.6 to -8.7 | waiting for a deeper reversal pays more per completion but completes less (48-70%, 29-61%); worse, not better |

- **Depth:** deeper falls are not better. Completion probability falls with depth (88% at 5c to 65% at 30c) faster than the price paid falls.
- **Time:** the least bad cells are falls with more than 240 s left: -0.9 (1.3) at 5c, -0.1 (1.7) at 15c, completion 84-88%. With 120-180 s left the EV is -6.0 (4.0) at 10c and -7.7 (3.6) at 30c, and the fallen side then wins 19% and 5% of the time in those two cells. No cell with 10 or more fills is positive by more than its se except one (15c fall, 60-120 s left, n = 10, +2.5 (1.5)), which is one cell among 25 in that table and not evidence.
- **Optimistic fills** (no queue ahead) move every number up by about 1c: the best cell is +0.1 (1.0) at 5c. Still not positive.
- **Reference (b), 50c,** is worse at shallow depth (-6.3 (1.6) at 5c) partly by construction: a side already trading under the level fills at once at a price above its market. Reference (a) is the cleaner measure.
- **Direction is decided late:** the eventual loser last traded at 40c or better at a median of 123 s into the window; in a quarter of windows after 183 s. A fall in the first two minutes says little about the outcome.

**Plainly:** on this night, buying the falling side with a fixed completion target or a hold-to-settlement plan had zero-to-negative expected value at every depth and time measured, about -1 to -4 cents per share. The market behaved close to a fair bet with a small cost for being filled when wrong. The favourable reversals in the owner's illustration do occur, often; what the night does not show is that they outweigh the one-way cases. This measures fixed, simple rules; it does not test selective sizing, and it says nothing about other nights.

**Sample size.** Per-fill outcomes are noisy: standard deviation about 15c under the 0.96 completion rule and about 47c for hold to settlement. To tell a true EV of +/-1c from zero at 2 se takes about 900 fills per depth under the completion rule (roughly 550-1,000 windows at the observed 0.9-1.7 fills per window per depth) and about 2,200 fills for a 2c edge under hold. The 91 windows can exclude an edge larger than roughly +1 to +2c per share under the completion rule; they cannot distinguish a small positive edge from a small negative one. Because events within a window are correlated, the real requirement is larger.

**Which existing parameters this informs (no change proposed here).**
- `risk_budget_usd`: each share bought on a fall has zero-to-negative modeled EV, so the budget is the price of the test, not an expected gain. Supports keeping it at 0.05.
- `clip_max_qty`: same reasoning; size does not improve the per-share EV.
- `min_remaining_s`: falls with under 180 s left complete less and win less. Supports keeping the cutoff; consistent with the rule study, where relaxing it added unmatched inventory.
- `max_depth_ticks` / `ladder_step`: deeper is not better per share, so nothing here argues for reaching further down the fall.
