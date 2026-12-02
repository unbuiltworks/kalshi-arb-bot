# External-edge signal: pre-registration (written 2026-12-02 ~18:35Z, before any TEST number)

Question: does the EXTERNAL fair edge (external fair − PMUS price) predict the
PMUS price path, and can it be monetized at our sizes after fees, latency and
adverse selection?

## Split (by date; nothing on TEST is used to choose anything)

| Split | Data | Window (UTC) |
|---|---|---|
| FIT | `rec/cross_venue_20261128_*` (US sports: CBB, CFB, NFL, NHL/AHL; PMUS 3 levels + intl top, ~3 s) | 28 Nov 13:28–22:55 and 29 Nov 13:05–15:45 |
| FIT | `rec_nfl/nfl_20261129_0243.jsonl` | 29 Nov 02:43 – |
| FIT | `rec_tennis/frames/tri_20261129T1[45]` (tennis singles, esports; PMUS + intl + Kalshi, ~3 s) | 29 Nov 14:00 – 16:00 |
| FIT | real maker fills with `fair_before`, fill time < 2026-11-29 00:00Z | 22 – 28 Nov |
| TEST | new bounded capture `capture.py` (PMUS book + intl CLOB + Kalshi, ~6 s per slot market) | 2 Dec 18:12Z – end of capture |
| TEST | real maker fills with `fair_before`, fill time >= 2026-11-29 00:00Z | 29 Nov – 2 Dec |

`rec_soccer` and `rec_mkts` (spreads/totals) are out of scope (soccer / non-moneyline) and are not used.
The original 0.70 / +1.09 claim used ALL fills, so the "fills" rows are only partially out of sample
(the TEST fills were part of that claim); the capture is fully out of sample.

## Fixed definitions (not tuned)

* PMUS YES touch at a PMUS sample: bid b, ask a, mid m = (a+b)/2; require 0 < b < a < 1, a − b <= 0.10, state OPEN.
* External source quote usable if two-sided, spread <= 0.05, and taken within 10 s of the PMUS sample (latest at or before it).
  Fair F = mean of usable source mids (intl, Kalshi). Per-source variants reported as secondary.
* Edge vs mid E = F − m. Taker edges: buy YES = F − a; sell YES (buy NO) = b − F. Maker edges: rest YES bid at b: F − b; rest NO (sell YES at a): a − F.
* Outcome Δm(h) = m(first sample >= t+h) − m(t), if that sample is within max(10 s, 0.5 h) of t+h. h = 5, 30, 60, 300 s, plus a decay curve (5–600 s) and settlement (Y − m, Y = venue settlement or resolved-in-tape).
* Statistics per category (us_sports, tennis_singles, tennis_doubles, esports) and pooled: OLS slope of Δm on E (with intercept), Pearson corr, sign hit rate on |E| >= 0.01 and Δm != 0, mean Δm per unit E in |E| bins, share of samples with |E| above fee / threshold levels.
  CIs: 90% percentile bootstrap, 2,000 resamples of EVENTS (all samples of an event move together).
* Fee: 0.0695 × C × p(1−p) per fill, banker's rounding to the cent (`src/pmus_fees.py`); with and without the 70% API taker rebate (promotional to 2026-12-31); sensitivity at 0.095.
* Sizes: clip C = min(2, $1 / price) (the $1 one-sided residual cap binds), plus C = 0.2; one open position per market; $12/market cap never binds at these clips.

## Parameters chosen on FIT only, then frozen for TEST

* Taker entry threshold θ_T (net of fee, per contract) from {0.00, 0.01, 0.02, 0.03, 0.04, 0.06} and exit horizon H_T from {30, 60, 300 s, settlement}: maximise FIT mean net per contract with >= 30 trades.
* Maker entry threshold θ_M from {0.00, 0.01, 0.02, 0.03, 0.04} (rest at touch and 1 tick behind), timeout 60 s, cancel when the side edge falls below 0, exit horizon H_M from the same set.
* Latency: L = 0 (idealised, same snapshot), next PMUS sample, and first sample >= t + 5 s; a taker order is an IOC limit at the signal ask/bid (fills only if the touch is still at or better than the limit at execution time, size capped by displayed size).
* Maker fill models: (P) pessimistic = only when the opposite touch trades THROUGH our price; (O) optimistic queue = also when displayed size at our level, ahead of us, is depleted while cumulative `sharesTraded` rises (depletion capped by Δ sharesTraded).

Categories without FIT data (tennis doubles; esports has only 6 FIT markets) use the pooled FIT parameters.

## Amendment (2026-12-02 18:50Z, still before any TEST number was computed)

* Secondary parameter rule B: per category, maximise FIT **$ per market-hour** (>= 30 trades), because rule A
  (max net per contract) picks the highest threshold and the fewest trades. Both rules are evaluated on TEST.
* The "pessimistic" maker model P is better described as **level-cleared**: a resting order counts as filled when
  the opposite touch reaches it or our price level disappears from its side of the book. It is optimistic on
  fill COUNT when market makers merely requote (our order would then sit alone at the touch) and is the
  adverse-selection-heavy case by construction. Model O adds queue depletion at an unchanged level.
* FIT settlement: venue `settlementPx` (fetched by the capture inside its request budget) where available,
  else resolved-in-tape; FIT is re-run once the look-ups complete (FIT-only data; no TEST access).
