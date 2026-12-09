# Inventory-aware quoting (AS-binary) and queue-model fill calibration (2026-12-09)

OFFLINE research only. Nothing deployed, armed or traded. Every number is
REPLAY / THEORETICAL (A) or an offline calibration on confirmed fills (B). Rewards credited:
**$0**. No verified or credited reward exists for these markets, so the reward-adjusted
economics equal the trading economics. Pre-registration: `PREREGISTRATION.md` (c424f206,
committed before any result).

## Sources (verified 2026-12-09)
- **hummingbot** @3351adad (Apache-2.0). `avellaneda_market_making.pyx`: r = mid − q·γ·σ·τ_frac;
  spread = γ·σ·τ_frac + (2/γ)·ln(1+γ/κ). The code comments say σ is used in price units, not
  variance, as a deliberate departure from the paper. τ_frac = 1 in infinite-horizon mode. κ and α
  come from a `curve_fit` of a·exp(−κ·δ) on trade-intensity data (TradingIntensityIndicator).
  `eta` sizing: size·exp(−η·q) on the side that adds inventory. Refresh happens on time or on a
  price-tolerance trigger, with `filled_order_delay`.
- **hftbacktest** @5f3ec40b (MIT). `models/queue.rs`:
  - RiskAdverseQueueModel: the queue advances only on trades, and front = min(front, depth).
  - ProbQueueModel: a depth decrease, net of trades, is split by p = f(back)/(f(back)+f(front)).
    Variants: Power(n), Log, Log2, Power2 (f(back)/f(back+front)), Power3 (1 − f(front/total)).
  - Exchange processors fill a buy on a trade through, an ask that crosses, or front < 0.
  - Latency: ConstantLatency and IntpOrderLatency (interpolated from recorded order latency).
  - The code here is a re-implementation from those descriptions. No source is copied.
  Both licenses permit reuse with attribution, if code is ever copied.
- **Garriott, van Kervel & Zoican (2025)**, "Queuing and inventories in limit order markets",
  J. Financial Markets 75, 100982. Its existence was confirmed by web search (RePEc/IDEAS, Univ. de
  los Andes repository). The publisher and DOI hosts are blocked from this session, so the claims
  below come from the indexed abstract only:
  - a limit order's queue position affects its adverse-selection risk and inhibits inventory risk
    management;
  - trade can worsen market-maker risk sharing;
  - an inventory shock reduces liquidity provision by market makers later in the queue;
  - the risk-sharing-optimal queue sequence lowers quoted depth by up to 8.4%.
  It is a theory model. It gives no prediction about prediction markets.

## A. AS-binary on Sports tapes (train 21 Nov, holdout 28 Nov)
Model: V = p(1−p), the exact terminal variance of a held 0/1 contract. Reservation price
r = p − γ·q·V, with q = YES − NO. Quotes are YES bid r − h and NO bid 1 − (r + h). Size is
5·e^(−0.1·q_s). A quote is kept only if the marginal mean-variance EV is > 0, which is EV
accounting with no forced pairing. The floor and cost caps are constraints only.

Selected on train: γ = 0.01, h = 1 tick. Train strict result was +$10.17, but optimistic was
−$5.10.

| holdout 28 Nov (84 settled mkts) | net | net/mkt | matched | residual | worst | mean floor | mo60/contract | $·h capital | net per $1k·h |
|---|---|---|---|---|---|---|---|---|---|
| AS strict | −58.60 | −0.698 | +18.41 | −77.01 | −5.00 | −1.80 | −0.031 | 1513 | −38.7 |
| AS optimistic | −59.45 | −0.708 | +12.55 | −72.00 | −4.99 | −1.63 | −0.025 | 1642 | −36.2 |
| C strict / optimistic | −23.52 / −34.33 | −0.28 / −0.41 | | | | | −0.030 / −0.018 | | |
| A through / touch / queue | −2.01 / −0.80 / −0.08 | −0.024 / −0.010 / −0.001 | | | −1.59 | | n/a | | |

Post hoc, all 9 grid points lost on holdout under strict fills (−14.7 to −88.0). Only one point was
positive, under optimistic fills only: γ = 0.02, h = 1, +8.9. No grid point is chosen from this.

**Verdict: NO-GO, by the pre-registered rule.** The inventory skew does not stop residual losses.
Fills have negative 60 s markouts (about −3c per contract). A tighter, symmetric presence buys more
adverse fills, and matched spread (+$18) is overwhelmed by residual (−$77).

## B. Queue models vs confirmed BTC5m fills (exp40, 2026-12-08)
Sample: 84 qualifying orders (63 filled), recorder ladder with 4 rungs plus trades. About 13% of
book rows are missing because of the recorder cap. Results file: `queue_calib_btc5m_20261208.json`.

| model | TP | FP | TN | FN | balanced acc. | predicted / actual fill rate |
|---|---|---|---|---|---|---|
| strict (through/cross only) | 48 | 1 | 20 | 15 | 0.857 | 0.58 / 0.75 |
| touch (any at-price seller print) | **63** | 1 | 20 | **0** | **0.976** | 0.76 / 0.75 |
| riskadverse (front = displayed) | 53 | 1 | 20 | 10 | 0.897 | 0.64 |
| prob power2 / power3 / log / power3(3) | 54 / 53 / 55 / 53 | 1 | 20 | 9 / 10 / 8 / 10 | 0.905 / 0.897 / 0.913 / 0.897 | 0.64–0.67 |

**Queue-position bounds.** The queue position is unobservable, so it is bracketed rather than
estimated:
- lower bound, front = 0: equivalent to the touch model;
- upper bound, front = full displayed size: equivalent to the risk-adverse model.

Confirmed fills sit at the **lower bound**. Every fill was preceded by an at-price seller print,
even though the displayed size ahead had a median of about 475 shares. Either effective priority is
not FIFO behind the displayed size, or the displayed size is not resting interest ahead of us. The
FIFO queue models therefore have no predictive value beyond "print at price". **Pre-registered
integration rule:** the best queue model must beat both bounds. It fails, so no queue model is
integrated.

**What this means for replay.** For BTC5m, the calibrated fill model is the optimistic
"print-at-price" rule, not a queue model. Sports replays (BBO ask ≤ px) have no print tape, except
the 28 Nov "queue" volume. Calibrating Sports needs Sports confirmed fills and Sports prints. That
was not done here, because no Sports per-order fill/print join exists on this branch.

**Toxicity vs estimated queue** (filled orders, displayed size ahead at placement; window-clustered
95% CI of the above-minus-below-median difference). All differences are inconclusive:

| horizon | stratum | n | Spearman | difference | 95% CI |
|---|---|---|---|---|---|
| +5 s | openings | 31 | −0.23 | −0.020 | [−0.052, +0.012] |
| +60 s | openings | 31 | | −0.050 | [−0.187, +0.074] |
| +5 s | all | 46 | | +0.010 | [−0.023, +0.045] |

Estimated queue position does **not** explain our negative markouts.

**Bosona at matched horizon.** Comparison uses +5 s mid markout on maker fills (bcb35c21):

| trader | +5 s markout | conditions |
|---|---|---|
| Bosona | +0.002 to +0.003 | |
| our calibrated at-bid fills | −0.003 | |
| our exp40 opening fills | −0.014 | BTC5m, 1c spread, ~70% at 1c |

The prior attribution to cancel speed stands: Bosona appears about 1.8× more often before
favourable moves than before adverse ones. Bosona's queue position is not observable from public
data, so it cannot be tested.

## Sports fill-model calibration (2026-12-09, `sports_fill_calib.py`)

OFFLINE. Per-order join of Sports service logs (ORDER -> FILL / RN1_CANCEL)
to the recorder trade tape (PMUS_TRADE_ROWS). Aggregates only in
`sports_fill_calib_20261209.json`.

- Sports logs retained: 636 orders (Nov 30 - Dec 8), FILLs back to Nov 14,
  214 FILL_MARKOUT records (Nov 22 - Dec 3).
- Recorder has Sports (tennis/esports add-on leagues) trade tape only from
  ~Dec 3-7; never NBA/NHL/soccer slugs. PMUS_BOOK_ROWS is BTC-filtered, no
  Sports depth, so queue models (riskadverse, prob_*) cannot run.
- Joined: 46 orders, 2 markets (ATP, Dec 8 03:37-04:16Z), 0 fills. Orders
  sat 1-8 ticks behind best bid. strict: 46/46 TN. touch: 2 FP / 44 TN (the
  only 2 orders that saw a seller print at their price did not fill).
  Sensitivity and balanced accuracy are undefined (no positives).
- Not enough to choose touch vs strict for Sports. Treat Sports replays as
  bounded by [strict, touch]; a result that changes sign across the bound is
  not credible.
