# BTC5m market calibration and taker/maker price edge (2026-12-05)

LABELS: everything below is STATISTICAL REPLAY on public price history, plus per-fill markouts of our real live fills. Nothing here is realized P&L. Read-only study: public unauthenticated GETs at no more than about 1.8 req/s. No orders, no credentials, no deployment.

## Verdict

| Hypothesis | Verdict | Key number |
|---|---|---|
| Taker edge in any price × time state, after fee and spread | **NOT EXPLOITABLE** | 128 first-hit states tested: 11 had positive point EV, none above 2 SE. The 14 states chosen on the first half had mean EV −0.95 c/share on the second half (4/14 positive, 0 above 2 SE). |
| Favourite-longshot bias (favourites underpriced) | **REAL BUT NOT EXPLOITABLE** | Favourite at 0.90–0.96: residual +1.65 c [+0.82, +2.46], positive on both date halves. Taker EV at the 0.095 fee is +0.47 c [−0.36, +1.28]. With a 1-tick slip it is −0.45 c. With PMUS outcomes the residual is +0.97 c [−0.14, +2.08]. |
| Momentum (a side that just fell is overpriced) | **REAL, NOT A TAKER EDGE; MAKER FILTER ONLY** | A side that fell ≥ 20 c in 30 s wins 1.34 c [0.79, 1.85] less than its new price. Buying the riser at the 0.095 fee is −0.70 c [−1.24, −0.18] (PMUS outcome: −1.40 c). |
| Early favourite, 0.80–0.95, t < 60 s | **INCONCLUSIVE → reject** | Residual +2.8 c, but the first half is +0.9 c (CI spans 0). EV at 0.095 is +1.1 c [−1.1, +3.2]. Under PMUS outcomes the EV is −0.5 c. |
| Maker bid at mid − k, value conditional on fill | **NOT POSITIVE** | Proxy model: −2.1 to −2.4 c/contract per fill for every k from 0.5 c to 5 c (CI excludes 0). Our live fills: −0.82 c [−1.82, +0.18] across 1,129 fills in 130 windows. |
| Late-window under-confidence (logit slope 1.19 at 240–300 s) | **NOT EXPLOITABLE** | The slope falls to 1.02 [0.95, 1.10] under PMUS outcomes. It is driven by prices of 0.98 or more, where EV at the ask is about 0 (+0.03 c). |

**Bottom line: no calibrated fair-value anomaly has a CI that excludes 0 after taker fee and slippage AND holds on the date split.** The two statistically real biases (favourite-longshot and momentum) are each 1–2 c gross. That is smaller than half the spread plus fee at mid prices, and they do not survive a 1-tick slip.

## 1. Data (and what is not available)

- **Polymarket US** (our venue, `gateway.polymarket.us`) serves no historical prices or prints. These endpoints all return 404 (re-probed today): `/v1/markets/<slug>/{trades,prices-history,price-history,chart,history}`. This matches `src/l5_flow_hypothesis.py`. Only outcomes are available per slug.
- **Proxy price path:** Polymarket international `btc-updown-5m-<unix>` covers the same 5-minute windows, but it settles on a Chainlink 60 s TWAP instead of the CF BRTI 60-print average. Taker prints came from `data-api.polymarket.com/v2/trades?condition=` and identity/outcome from gamma `markets?slug=…&closed=true`. **4,248 resolved windows**, 2026-11-21 00:00 → 2026-12-05 18:00 UTC (14.75 days), median 1,439 prints per window. Raw compacted pulls are in `scratchpad/btc5m_hist/intl/`, about 48 MB, outside the repo.
- **How well the proxy tracks PMUS** (`evidence/venue_comparison.md`):
  - Price: across 4,479 of our live PMUS steps in 131 windows, the correlation is 0.981 and the median difference is 0.0 c.
  - Lead/lag: the best match is the proxy 3 s later, with mean |Δ| 2.4 c (proxy prints carry block timestamps). All analyses read the proxy at s + 3 s; the shift-0 sensitivity gives the same conclusions.
  - Outcomes: PMUS and international agree in **98.9%** of windows (2,418 windows known on both venues).
- **PMUS spread** from our live steps: 1 tick in 80% of steps, mean 1.23 c. Half-spreads used: 0.60 c, rising to 0.77 c at 240–300 s.
- **Fees:** 0.095·p(1−p) is the controller coefficient and 0.11 the venue object. Two variants were also run:
  - zero fee: our 0.0x-contract taker orders were charged `venue_fees` = 0, per `l5_btc5m_1510z_and_taker_audit_20261204.md`. Not extrapolable to larger size.
  - per-order ceiling to the cent at 0.08 contracts: this is the ledger's conservative booking, worth about 12.5 c/contract, and kills everything.

## 2. Calibration (`evidence/calibration_intl.md`, `calib_cells_*.csv`)

Calibration slope b, from logit P(win) = a + b·logit(price), with window-clustered 95% CIs:

| Window time | Slope b |
|---|---|
| 0–60 s | 1.02 [0.93, 1.12] |
| 60–120 s | 1.02 [0.97, 1.09] |
| 120–180 s | 1.05 [0.99, 1.11] |
| 180–240 s | 1.06 [1.01, 1.13] |
| 240–300 s | 1.19 [1.13, 1.26] |

This is close to efficient. Pooled favourite residuals:
- 0.50–0.85: within ±1.4 c, and every CI spans 0.
- 0.85–0.96: +1.5 to +1.7 c.
- 0.98 and above: +0.3 c.

## 3. Taker EV, first-hit states (`strategies_intl.csv`; same files with `_pmus_outcome` and `_shift0` suffixes)

Each state is evaluated as one trade per window, at the first 10 s grid point where the state holds. EV = P(win) − ask − fee, with ask = proxy mid + PMUS half-spread.

| Run | States with EV > 0 | Selected on first half | Positive on second half | Mean second-half EV |
|---|---|---|---|---|
| International outcome | 11 / 128 | 14 | 4 | −0.95 c |
| PMUS outcome | 10 / 128 | 9 | 2 | −0.31 c |
| Shift 0 | 13 / 128 | 11 | 5 | −0.23 c |

Selection rule: point EV > 0 with at least 30 windows on the first half. Across the three runs, one state shows second-half EV above 2 SE. That is the rate expected by chance.

The best full-sample states are, for example, the favourite at [0.80, 0.90) at 0–60 s, at +1.9 c ± 1.5 and about 36 per day. At our size of 0.08 contracts that would be about **$0.05/day** even if it were real.

## 4. Momentum (`momentum_intl.csv`, `pooled_checks_intl.md`)

Residual of the side that fell, by size of the drop:

| Drop | Over 30 s | Over 60 s |
|---|---|---|
| 5–10 c | +0.3 c (n.s.) | −0.3 c (n.s.) |
| 10–20 c | −0.5 c (n.s.) | −0.6 c (n.s.) |
| ≥ 20 c | **−1.34 c [−1.85, −0.79]** | **−1.15 c** |

- The fallen side's mid keeps drifting down over the next 30 s: −0.2 to −0.5 c. This is continuation, not mean reversion.
- The effect is too small to take after fees. It is consistent with the maker adverse selection in §5, which makes it a **maker filter**: do not rest bids on a side that has just dropped 20 c or more.

## 5. Maker view

**Live fills** (`maker_fills_markout.md`; 1,129 venue-confirmed fills, 130 windows, maker fee 0, no rebate counted). Per-contract markouts, fill-to-mid at +30 s / +60 s / settlement:

| Group | +30 s | +60 s | Settlement |
|---|---|---|---|
| All fills | −0.65 c | −0.86 c [−1.67, −0.01] | −0.82 c [−1.82, +0.18] |
| At the touch (0.5 c below mid at placement) | — | — | +0.82 c [−1.38, +3.01] |
| More than 5 c below mid | — | — | −9.1 c [−18.7, +0.4] |
| Side fell ≥ 1 c while resting ("deteriorating", 58 fills) | — | — | **−13.1 c [−25.1, −0.1]** |
| Stable while resting | — | — | −0.13 c |
| Completions | — | — | −2.6 c |
| Extensions / opens | — | — | +0.6 c |

The touch and stable groups do show positive settlement point estimates, but the totals do not differ from 0 at 130 windows. For reference, crossing at the same moments would have been −2.98 c [−4.01, −1.94].

**Proxy model** (`maker_sim_proxy.md`, 524k placements). Fill rule: a print at or through the bid within 30 s.
- E[settle | fill] is −2.1 to −2.4 c for k = 0.5–5 c, stable on both halves.
- It is worst at 240–300 s, at −4 to −5 c.
- Favourite bids (side price 0.8–1.0) are about 0: −0.6 c [−1.7, +0.6]. Here the favourite-longshot bias offsets adverse selection.

This model is pessimistic, because it has no queue information and the international flow is more active than PMUS. It agrees in sign with the live fills.

## 6. Ranking by $/day at current size (0.05–0.10 contracts)

Nothing qualifies. The largest point estimate, an early favourite taker at about +1–2 c × 0.08 contracts × about 36 windows/day, is about **$0.03–0.06/day**, or 1–2% per $ staked per trade. Its CI includes 0 and it fails under PMUS outcomes. Capacity is not the binding constraint; the absence of edge is.

## 7. Actionable for the controller (filters, not edge sources)

1. Do not add taker entries from price/time state. There is no executable mis-calibration at 1-tick PMUS spreads and real fees.
2. Do not rest or extend bids on a side that has just fallen 20 c or more (momentum −1.3 c; deteriorating live fills −13 c).
3. Late-window (240 s and later) maker bids carry the worst adverse selection on the proxy, at −4 to −5 c per fill.

## Reproduce

All scripts are in `scripts/l5_btc5m_eval/calibration/`:

```
fetch_history.py intl --start 2026-11-21T00:00 --end 2026-12-05T18:00 --out <scratchpad>/btc5m_hist
build_paths.py
compare_venues.py
calibrate.py [--shift 0 | --pmus-outcome --tag pmus_outcome]
pooled_checks.py <tag>
maker_sim.py
maker_fills.py
```
