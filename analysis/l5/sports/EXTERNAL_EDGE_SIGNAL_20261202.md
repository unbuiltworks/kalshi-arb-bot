# External-edge signal: validation and monetizability (2 Dec 2026)

Branch `analysis/l5-external-edge-signal`, from `dev/l5-hybrid-integ` @ `d245e51f3`. This is analysis and read-only capture only. No `src/` edits, no orders, no Railway changes. The only Railway call was one read of 5 `LIVE_FAIR` log lines.

Scripts and outputs are in `analysis/l5/sports/external_edge_20261202/`:
* `PREREGISTRATION.md`, committed before any TEST number was computed;
* `capture.py`, `run_capture.sh`, `funnel_map.py` (capture and mapping);
* `ee_lib.py`, `report.py`, `fit.py` → `fit_output.md` and `params.json`;
* `evaluate.py` → `test_output.md`;
* `staleness.py`;
* `data/` (the capture tape and settlement look-ups).

To reproduce: `EE_S=<scratch root> python3 fit.py && python3 evaluate.py`.

Labels used here:
* **Panel** and **markout** results are price moves, not P&L.
* **Taker/maker economics** are SIMULATED from recorded books. Nothing here is a fill, and nothing is realized.

## 0. Answer

1. **The signal is real and it is a lead–lag effect.** PMUS's mid converges toward the international Polymarket mid within about 20–30 s. Bootstraps are 90% CIs by event.
   * **FIT** (28–29 Nov, 149 markets, 253 market-hours, ~3 s sampling):
     * Slope of Δmid(30 s) on (F − mid) is +0.875 [+0.82, +0.92] and corr is 0.64.
     * The sign hit rate on |E| ≥ 1c is 0.90 at 30 s and 0.97 at 5 s.
     * By category: US sports +0.89 [+0.86, +0.91], tennis singles +1.07 [+1.03, +1.11], esports +0.43 [+0.13, +0.94].
     * It is not PMUS's own mean reversion. In a joint OLS with the PMUS 60 s reversal term, the external coefficient is unchanged (+0.876) and the reversal coefficient is about 0 (−0.005 [−0.016, +0.005]).
   * **TEST** (2 Dec capture, out of sample at frozen definitions; only 13 markets / 1.7 market-hours, no US sports live):
     * Pooled slope at 30 s is +0.85 [+0.64, +1.01], hit 0.91.
     * Tennis singles +1.10 [+0.97, +1.14]; esports +0.62 [0.00, +0.81]; doubles +0.64 (1 market, no CI).
   * **Real fills from 29 Nov onward** (52 fills, 16 markets): mk30 slope +1.17 [+0.28, +1.46], corr 0.76.
   * **Decay:** the slope reaches about 0.9 by 20–30 s and stays flat to 300 s. At settlement it carries nothing beyond the price (corr 0.02). **The value is short-horizon convergence, not a better forecast of the outcome.**
   * **Source:** the intl CLOB mid is the useful source (30 s slope +0.87). Kalshi alone is weaker (+0.57 FIT, +0.55 TEST).
2. **Taker is monetizable at the FIT level in US sports and tennis singles, but tiny at our sizes.**
   * **Best simple rule:** fee-adjusted edge ≥ 3c, IOC at the touch, exit after 30 s by crossing back.
   * **US sports (FIT, latency = next sample ~3 s):**
     * **+2.9c per contract [+2.6, +3.2]** net of both fees; 883 trades in 70 events.
     * **$0.19 per market-hour [0.15, 0.23]** at clip min(2, $1/p).
     * With the promotional 70% API rebate: +4.7c/ct and $0.30/h.
     * At a fee coefficient of 0.095: +2.4c and $0.12/h.
     * Latency 5 s: +2.8c and $0.15/h.
   * **Tennis singles (FIT, 2c threshold):** +2.0c [+1.3, +2.6] and $0.16/h.
   * **Esports:** CI spans 0.
   * **TEST** has too few trades to confirm the economics: 5 trades, pooled +2.5c [+1.7, +3.5]. The sign agrees, but this is not confirmation.
3. **Maker with the signal is weaker than taker.**
   * **Adverse selection is real.** At touch, θ = 4c, US sports: unconditional markout 30 s +5.9c → conditional on fill +4.4c [+3.8, +4.9]. Net after crossing back +2.4c/ct [+1.8, +3.0], but only $0.04/h at a 15% fill rate.
   * **Resting 1 tick behind is negative:** −1.8c/ct.
   * **Tennis maker with the signal is negative** on FIT (−5c at touch, −0.2c behind).
4. **Reward-led quoting cost** (no signal, both sides, conditional on fill, per contract). This is the cost rewards must cover.

   | Category | Placement | 30 s | 300 s | Settlement |
   |---|---|---|---|---|
   | US sports (FIT) | touch | **−0.42c [−0.51, −0.35]** | −0.53c [−0.71, −0.34] | −1.0c [−3.6, +2.0] |
   | US sports (FIT) | 1 behind | −1.9c [−2.1, −1.7] | −2.0c | −1.7c [−3.0, −0.3] |
   | Tennis singles (FIT) | touch | −2.0c [−2.4, −1.6] | −1.8c | −1.5c [−4.8, +1.4] |
   | Tennis singles (TEST) | touch | −1.9c [−2.4, −1.5] | −5.8c [−7.8, −4.1] | — |
   | Esports (FIT) | touch | −2.5c [−2.9, −2.1] | −2.1c [−4.5, −0.9] | — |
   | Doubles (TEST, 1 market) | touch | −2.6c | −9.3c | — |

5. **When the edge has disappeared:** with r = external fair − mid of the side held, the choice is as follows.
   * **r ≤ −0.5c: take now.** Maker-exit −0.15c to −5c and hold −0.2c to −5c, all vs taker.
   * **|r| < 0.5c: indifferent.** Maker exit +0.02c [+0.01, +0.04] vs taker; hold_300 −0.02c.
   * **r ≥ +1c: HOLD.** Hold_300 − taker is +0.9c at 1–2c, +2.8c at 2–3c and +5.6c at ≥ 3c. Maker exit is about half of that.

   The same signs held on TEST. The 70% rebate and 5 s latency do not change the ordering (`fit_output.md`, `test_output.md`).
6. **Verdict.**
   * **Signal:** confirmed out of sample in direction and magnitude for tennis and pooled. It was not testable on US sports on 2 Dec because none were live during the capture window.
   * **Money:** positive per contract in US sports and tennis on FIT, robust to latency ≤ 5 s and to a 0.095 fee. At our $1 residual cap and one position per market it is **about $0.15–0.30 per market-hour**, around $1–3 per evening of US sports. It is not a route to $480/day without size.
   * **Strongest single opportunity for a bounded live probe: US-sports taker convergence.** Details are in §5.

## 1. Data inventory

| Source | Window | Content | Used |
|---|---|---|---|
| `rec/cross_venue_*` (scratch) | 28 Nov 13:28–22:55, 29 Nov 13:05–15:45 | PMUS top-3 + sizes + sharesTraded; intl top; ~3 s | FIT, US sports (CBB/CFB/NFL/NHL/AHL) |
| `rec_nfl/` | 29 Nov 02:43– | same, NFL | FIT |
| `rec_tennis/frames/tri_20261129T1[45]` | 29 Nov 14–16Z | PMUS + intl + Kalshi; ~3 s | FIT, tennis singles, esports |
| `asel/fills_unified.json` | 22 Nov – 2 Dec | 233 real maker fills; 75 with `fair_before` | FIT < 29 Nov (23), TEST ≥ 29 Nov (52) |
| **New capture** `capture.py` → `data/` | 2 Dec 18:12–18:46Z | PMUS book (5 levels, sharesTraded, transactTime) for 4 rotating slot markets, ~7 s; intl `/books` batch + Kalshi batch for all mapped live markets | TEST |
| Venue settlement (`/bbo settlementPx`) | — | 145 of 149 FIT markets | settlement horizon |
| Railway `LIVE_FAIR` logs | — | 30 s throttled, fair only, no book; the lines sampled were table tennis with no source | not usable |

Notes on the data:
* `rec_soccer` and `rec_mkts` (spreads/totals) are out of scope.
* The pmus-ws-evidence-recorder volume and the sports-forward-collector storage were not reachable read-only from here (no volume read tool). They were not used.

### Capture constraints

* The intl market WS (`ws-subscriptions-clob.polymarket.com`) is refused by this session's egress proxy (HTTP 403), so the capture is REST only, at ≤ 1 request/s total.
* The PMUS public gateway has no batch book. The events listing's `outcomePrices` is stale by minutes, so it was rejected.
* So PMUS was sampled for 4 slot markets at ~7 s each.
* The capture was stopped early on the owner's wrap-up directive. It covered 35 min, with no US sports live (US sports start ~23Z).

### Gateway freshness

* The lag from request time back to the book's `transactTime`, at the 158 polls where it advanced, had min 0.13 s and p05 0.84 s.
* The REST book is therefore not a multi-second cache. The convergence is not an artifact of a stale PMUS feed.

## 2. Pre-registered split

The full text, including a pre-test amendment adding rule B ($/hour) and the settlement source, is in `external_edge_20261202/PREREGISTRATION.md`, commit `67e5e51a5`.

* **FIT:** 28–29 Nov tapes, plus fills before 29 Nov.
* **TEST:** the 2 Dec capture, plus fills on or after 29 Nov.

**Fixed definitions:**
* External F is the mean of the usable intl and Kalshi mids (two-sided, spread ≤ 5c, ≤ 10 s old).
* E = F − PMUS mid.
* Taker edge = F − ask (or bid − F), less the banker's-rounded fee per contract at clip min(2, $1/p).
* Bootstraps are 2,000 event-cluster resamples.

**Frozen parameters (`params.json`):**

| | US sports | Tennis singles | Esports | Pooled |
|---|---|---|---|---|
| Taker, rule A (max ¢/ct) | 3c, settlement | 4c, 30 s | 3c, 60 s | 6c, 300 s |
| Taker, rule B (max $/h) | **3c, 30 s** | **2c, 30 s** | 3c, 60 s | 3c, 30 s |
| Maker, rule B | 4c, touch, 30 s | 1c, 1 behind, 300 s | — | 4c, touch, 30 s |

## 3. Horizon tables (unconditional panel)

FIT is ~3 s sampling and TEST ~7 s, so the TEST "5 s" row is effectively the next sample.

| Category | Split | h | n | Events | Slope [90%] | corr | Hit |
|---|---|---|---|---|---|---|---|
| US sports | FIT | 5 | 267k | 115 | +0.31 [+0.30, +0.33] | 0.53 | 0.98 |
| | FIT | 30 | 266k | 115 | +0.89 [+0.86, +0.91] | 0.66 | 0.90 |
| | FIT | 60 | 265k | 115 | +0.89 [+0.85, +0.92] | 0.48 | 0.80 |
| | FIT | 300 | 253k | 114 | +0.95 [+0.87, +1.02] | 0.22 | 0.65 |
| | FIT | settle | 265k | 113 | +0.58 [−0.10, +1.27] | 0.02 | 0.53 |
| Tennis singles | FIT | 5 / 30 / 60 / 300 | 20k | 23 | +0.43 / +1.07 [+1.03, +1.11] / +1.04 / +1.10 | 0.55 / 0.59 / 0.41 / 0.19 | 0.98 / 0.86 / 0.74 / 0.61 |
| | TEST | 5 / 30 / 60 | 345 / 318 / 294 | 6 / 5 / 4 | +0.49 [+0.33, +0.73] / **+1.10 [+0.97, +1.14]** / +1.00 [+0.34, +1.07] | 0.56 / 0.58 / 0.42 | 1.00 / 0.91 / 0.85 |
| Doubles | TEST (1 market) | 5 / 30 / 60 / 300 | ~200 | 1 | +0.19 / +0.64 / +1.06 / +2.9 | 0.45 / 0.66 / 0.69 / 0.64 | 1.00 / 1.00 / 0.89 / 0.71 |
| Esports | FIT | 5 / 30 / 60 / 300 | 5k | 6 | +0.16 / +0.43 [+0.13, +0.94] / +0.47 / +0.84 | 0.31 / 0.37 / 0.32 / 0.28 | 0.88 / 0.81 / 0.77 / 0.76 |
| | TEST | 30 | 242 | 4 | +0.62 [0.00, +0.81] | 0.45 | 0.89 |
| Pooled | TEST | 5 / 30 / 60 | 802 / 741 / 690 | 11 / 10 / 7 | +0.35 / **+0.85 [+0.64, +1.01]** / +0.89 [+0.59, +1.02] | 0.49 / 0.54 / 0.43 | 1.00 / 0.91 / 0.76 |

**Decay curve** (FIT pooled slope): 0.31 at 5 s, 0.55 at 10 s, 0.69 at 15 s, 0.79 at 20 s, 0.87 at 30 s, 0.88 at 90 s, 0.95 at 300 s and 0.93 at 600 s. In other words, PMUS closes about 90% of the gap within 30 s.

**Mean move per unit edge** (FIT, 30 s):
* For |E| ≥ 2c the ratio is about 0.95–1.0.
* For 1–2c it is about 0.5.
* Below 1c it is about 0.3, which is tick noise: PMUS has a 1c tick and intl 0.1c.

**How often edges clear costs** (share of samples; taker edge is fee-adjusted):

| Category | Taker edge ≥ 1c | ≥ 2c | ≥ 3c | Taker ≥ 1c episodes per market-hour |
|---|---|---|---|---|
| US sports | 4.8% | 2.6% | 1.6% | 12.8 |
| Tennis | 5.6% | 2.9% | 1.5% | 19.7 |
| Esports | 14.9% | 9.6% | 5.8% | 15.7 |

In esports the edges are frequent but converge slowly and less reliably.

**Real fills** (edge = `fair_before`):
* **FIT** (23 fills, 8 markets): mk30 slope +0.72 [+0.30, +1.50].
* **TEST** (52 fills, 16 markets): mk5 +0.74 [+0.24, +0.93], mk30 **+1.17 [+0.28, +1.46]** with corr 0.76, mk300 +0.92 [−0.44, +2.58].
* Settled: CIs span 0.

## 4. Economics (SIMULATED, per contract)

### Taker

Exit is by crossing back at the touch, paying the fee again. Rule B parameters. One position per market at a time.

| Category / split | Latency | Rebate | Trades (events) | Net/ct [90%] | $/market-hour [90%] |
|---|---|---|---|---|---|
| US sports FIT 3c/30 s | 0 | 0 | 1015 (71) | +2.80c [+2.54, +3.04] | +0.21 [0.16, 0.25] |
| | next (~3 s) | 0 | 883 (70) | +2.89c [+2.61, +3.19] | +0.19 [0.15, 0.23] |
| | next | 70% | 883 (70) | +4.71c [+4.42, +5.01] | +0.30 [0.24, 0.37] |
| | next, fee θ 0.095 | 0 | 703 (68) | +2.39c [+2.03, +2.75] | +0.12 [0.09, 0.15] |
| | 5 s | 0 | 759 (67) | +2.78c [+2.46, +3.12] | +0.15 [0.12, 0.19] |
| Tennis FIT 2c/30 s | next | 0 / 70% | 128 (14) | +1.99c [+1.30, +2.58] / +3.95c | +0.16 / +0.31 |
| Esports FIT 3c/60 s | next | 0 | 30 (4) | +1.8c [−3.4, +5.7] | +0.14 [−0.23, +0.52] |
| Pooled TEST 3c/30 s | next | 0 / 70% | 5 (4) | +2.5c [+1.7, +3.5] / +4.5c | +0.08 / +0.14 |

**Clip 0.2 contracts.** Banker's rounding makes the fee $0.00, so net/ct is the same or better (US sports FIT: +7.8c at rule A). $/hour falls about 10×. Relying on rounding to zero is fragile and is not recommended as the basis for sizing.

### Maker with the signal

Fill models:
* **P (level-cleared):** a fill when the opposite touch reaches our price or our level vanishes. This overcounts fills when market makers merely requote.
* **O:** adds queue depletion at an unchanged level.

The results are nearly identical under both.

| Category | θ / placement | Fill rate | Uncond → cond mk30 | Net/ct after crossing back [90%] | $/h |
|---|---|---|---|---|---|
| US sports FIT | 4c touch | 0.15 | +5.9c → +4.4c [+3.8, +4.9] | +2.4c [+1.8, +3.0] | +0.04 |
| US sports FIT | 4c 1 behind | 0.03 | +5.8c → +0.7c | −1.8c [−2.5, −1.1] | −0.01 |
| Tennis FIT | 1c touch | 0.10 | +2.3c → −1.8c | −5.1c [−7.1, −3.2] | −0.26 |
| Tennis TEST | 1c 1 behind | 0.14 | +2.8c → +3.8c | +6.4c (4 fills) | — |

The adverse selection conditional on a fill is 1.5c (US sports, touch) to 4–5c (tennis, behind, esports).

## 5. Recommended brain parameters (with uncertainty)

**Trading-led, external-edge TAKER (US sports, tennis singles).**

| Parameter | Value |
|---|---|
| Fair | intl CLOB mid; ≤ 5c spread; ≤ 10 s old. Kalshi only as a confirmer |
| Enter | fee-adjusted edge **≥ 3c** for US sports, ≥ 2c for tennis singles. IOC limit at the touch, size ≤ displayed |
| Size | min(2, $1/p) contracts. One position per market |
| Exit trigger | cross back once the remaining edge (F − own-side mid) is ≤ 0, or at **30 s**, whichever comes first. If the remaining edge is ≥ +1c at 30 s, keep holding up to 300 s |
| Expected | +2–3c/ct; $0.15–0.30 per market-hour (CI about ±25%). FIT only for US sports |
| Esports and doubles | measure only; no trading |

**Trading-led maker.** Only at the touch with E ≥ 4c in US sports, where it is +2.4c/ct but nearly zero per hour. Do not rest 1 tick behind. Do not use the signal for maker trading in tennis.

**Reward-led maker.**
* Rewards must exceed about **0.4–0.5c per filled contract** in US sports at the touch, and **about 2c** in tennis/esports. Settlement tails widen this to about ±3c.
* Skip quoting the side the external fair is against by ≥ 1c. Those fills are the costly ones (`reward_cost_by_edge` in `fit_result.json`). For US sports at the touch, mk30 is:
  * **−2.3c** with the fair against by ≥ 1c (2,763 fills);
  * −0.40c with |E| < 1c;
  * **+0.75c** with the fair in favour by ≥ 1c.

  In tennis it is −3.8c against vs −1.8 to −2.1c otherwise.

**Exit rule for inventory whose edge has gone:**

| Remaining edge r | Action |
|---|---|
| r ≤ −0.5c | taker exit now |
| −0.5c < r < +0.5c | post a maker exit at the touch for ≤ 60 s, then take |
| r ≥ +1c | hold |

**Bounded live probe (strongest opportunity): US-sports external-edge taker.**
* Live CBB/NBA/NHL moneylines, one market.
* Signal: intl mid − PMUS ask − fee ≥ 3c (or the mirror).
* IOC at the touch, ≤ $1 notional, exit by the rule above.
* Cap 20 trades, daily loss $3, deadman cancel.
* Label each probe trade submitted → filled → exited. Compare the realized net/ct with the +2.9c [+2.6, +3.2] FIT prediction.

## 6. Gaps

* **TEST is small.** 35 minutes, 13 markets, no US sports, 1 doubles market. It confirms the signal's direction and magnitude but **cannot confirm the economics**: 1–7 simulated trades. The US-sports economics are FIT/in-sample.
* **Next step:** rerun `run_capture.sh` during a US-sports evening, then `evaluate.py` unchanged. The frozen parameters are already committed.
* **Sampling.** PMUS was sampled at ~3 s (FIT) and ~7 s (TEST). The 5 s horizon and the 0.5/1/2 s latencies are bounded by the sampling: "next sample" stands in for ≤ 3–7 s.
* **No PMUS trade tape** (the authenticated WS was not accessible), so queue position is approximated.
* **Taker fills** assume the displayed top size is available to us, and no competition for the same signal.
* **Fee coefficient.** The account-level fee evidence (`pmus_fees.py` note) fits 0.085–0.095. The 0.095 rows remain positive.
* **The rebate** is a promotional program to 2026-12-31. It is not credited income until paid.
* **Esports** has 6 FIT and 4 TEST markets, and its CIs include 0.
* **Settlement.** TEST settlement is unknown (the markets were still live). FIT settlement is venue-sourced for 145 of 149 markets.
