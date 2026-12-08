# BTC5m: why Bosona's fills mark out positive and ours negative; book-mid FV flag benchmark (2026-12-08)

OFFLINE only. Base `7c53618e`. Nothing deployed, armed or traded; no paid data. Only code and aggregates are committed (no tapes, wallet rows or order ids). Labels: every number is a historical observation of another trader, or an offline replay on our recorder tapes. None is shadow, live or realized P&L.

Inputs (not committed): public Polymarket BTC5m taker tapes and Bosona activity (acq-quality, 3,985 windows, Oct 29 – Nov 11; split Nov 6), our 12-08 PMUS recorder tapes (60 windows; split 17:00Z), our 12-08 live orders, the venue index (fv-model `base.py`).

## Task 1. Markout attribution

### Method
- **Taker tape.** The `v2/trades` tape lists TAKER records only. Bosona's own wallet prefix appears only at its own fill seconds (140/140 rows in a 300-window sample). Its other fills match same-size counterparty rows of the opposite orientation.
- **Execution type (d).** A fill is TAKER when Bosona's wallet has a taker row in that second, buying that token. Otherwise it is MAKER.
- **Touch.** Up bid and ask are reconstructed from the last aggressive sell and buy within 30 s, strictly before the fill. Down is the complement.
- **Markouts.**
  - `mm_h` = reconstructed mid at t+h minus the fill price.
  - `tm5` = median trade price over 1–5 s minus the fill price. This is the acq-quality definition.
- **Baseline.** Every taker row implies a maker buy of the token the aggressor sold. A 15% sample, about 745k fills, forms the **population of all makers** on the same markets and seconds.
- **Attribution.** OLS of `mm5` on a Bosona indicator. Conditioning is added in blocks: (e), then (b), then (a), then size. SEs are clustered by window and the model is fit separately on train and holdout. Also out-of-sample: a population model fit on train predicts Bosona's holdout fills, and the residual is reported.
- **Our side.** The same features on our PMUS tapes:
  - calibrated at-bid fills: order at the step bid, filled on an at-or-through print within 5 s (ceaf729b, holdout 31/33);
  - 43 live fills;
  - our venue's own all-maker population.

### Reconciling the headline numbers
| | train | holdout |
|---|---|---|
| Bosona OPENs, `tm5` (acq-quality README) | +0.0063 | +0.0053 |
| Bosona all MAKER fills, `tm5` | +0.0024 ± 0.0009 | +0.0017 ± 0.0010 |
| Bosona all MAKER fills, `mm5` | +0.0031 ± 0.0011 | +0.0022 ± 0.0011 |
| Bosona TAKER fills, `mm5` (3.4% of fills, 7.8% of $) | +0.0141 ± 0.0071 | +0.0196 ± 0.0095 |
| all makers, public venue, `mm5` | −0.0014 ± 0.0002 | −0.0012 ± 0.0002 |
| ours, calibrated at-bid, `mm5` (book mid) | −0.0027 ± 0.0009 | −0.0026 ± 0.0007 |
| all makers, our venue, `mm5` | +0.0042 ± 0.0009 | +0.0047 ± 0.0009 |

- The +0.005–0.006 figure is the OPEN subset. Across all of Bosona's fills the edge is about +0.002–0.003 at 5 s.
- The two venues have different baselines, so each trader is compared with **its own venue's makers**.

### Attribution table (maker fills, `mm5`, coefficient vs same-venue makers, window-clustered SE)
| conditioning | Bosona train | Bosona holdout | ours train | ours holdout |
|---|---|---|---|---|
| raw | **+0.0050 ± 0.0012** | **+0.0031 ± 0.0013** | **−0.0066 ± 0.0014** | **−0.0082 ± 0.0013** |
| + (e) time, price, spread, vol | +0.0041 ± 0.0013 | +0.0025 ± 0.0013 | −0.0054 ± 0.0012 | −0.0068 ± 0.0010 |
| + (b) quote position vs prior touch | +0.0040 ± 0.0013 | +0.0022 ± 0.0013 | −0.0055 ± 0.0012 | −0.0062 ± 0.0010 |
| + (a) prior tape: 10/30 s move, flow imbalance, volume | +0.0043 ± 0.0013 | +0.0025 ± 0.0013 | −0.0062 ± 0.0012 | −0.0055 ± 0.0014 |
| + log fill size | +0.0042 ± 0.0013 | +0.0024 ± 0.0013 | n/a (fixed clip) | n/a |
| out of sample: population model fit on train → holdout residual | | **+0.0028 ± 0.0012** | | |
| `mm30` raw / fully conditioned | +0.0083 / +0.0085 (± 0.004) | +0.0028 / +0.0020 (± 0.0036) | | |
| settle value raw / fully conditioned | +0.0099 / +0.0115 (± 0.008) | +0.0100 / +0.0091 (± 0.0096) | | |

Live fills alone (n = 43) give −0.0009 ± 0.011, which cannot be distinguished from either sign.

### Per hypothesis
| hypothesis | test | result | verdict |
|---|---|---|---|
| **(e) market conditions** | block (e) | It moves the gap only ~0.001. Bosona's spread at fill (0.014) equals the population's (0.015); 69% vs 65% of fills are at a 1c spread | minor |
| **(b) passive quote selection** | position vs prior touch; spread | Bosona: 17% improved inside the spread, 32% at the bid, 38% below the prior bid (swept); population 24/23/39%. Conditioning on position leaves the gap intact | Bosona does **not** earn it by where it rests |
| **(c) cancellation speed** | Bosona's share of all maker $ by the next-5 s mid move | **Before ≤−1c adverse moves 0.74–0.79% (train), 0.79–1.06% (holdout); before ≥+1c favourable moves 1.32–1.41% / 1.71–1.75%. About 1.8×, in both halves.** Swept-below-bid fills: Bosona **+0.0035 ± 0.0012** vs population −0.0038 ± 0.0003. Its fills follow a 10 s fall less often (mv10 −0.003 vs −0.008) | **main mechanism**: Bosona is under-represented exactly where resting quotes get picked off |
| **(a) information** | prior-tape block (a); the takers | The prior tape does not explain the residual: it is unchanged after (a). Bosona's takers buy after rises (mv10 +0.022 vs +0.008 population) and mark out +0.014/+0.020, but the OOS residual is +0.013 ± 0.013 (n 304) | **Inseparable from (c):** quotes pulled on a private, faster signal look the same in fills as fast cancellation. The taker channel is small and insignificant |
| **(d) execution type** | own wallet on the taker tape | 96.6% of fills (92.2% of $) are MAKER. Price vs reconstructed touch: taker-flagged fills at or above the prior ask 76%; maker-flagged at or below the prior bid 79% | maker. The flag is near-certain; the touch is noisy, because it comes from trades that are up to 30 s stale. Of maker $, 5,630 is a maker rebate vs 515 taker (recon `misc`) |
| **size** | log size in the model; buckets | `log_usd` coefficient −0.0002 ± 0.0001. Residual `mm5` by $ bucket (<5, 5–25, 25–100, ≥100): train +0.0045/+0.0037/+0.0032/+0.0043, holdout +0.0036/+0.0016/+0.0030/−0.0005. Settle for ≥$100: +0.038 ± 0.018 (train), +0.019 ± 0.016 (holdout) | **size does not cause the markout.** The large-fill settle premium is not significant on holdout |

**Ours.**
- The −0.006 to −0.008 gap to our own venue's makers survives every conditioning block.
- 80% of our modelled fills are at the bid, where they mark out −0.0035 ± 0.0009. Our venue's makers at the bid mark out +0.0023 ± 0.0008.
- Our order rests at the step bid for 5 s with no reaction to the tape, so it fills when the market trades down through it. This is the mirror image of Bosona's (c).

### Mapping to controller changes
| result | controller change | status |
|---|---|---|
| (c) gap = absence before adverse moves; we rest 5 s blind | **cancel / step back a resting maker bid when the tape moves against it** (prints at our level with sell-flow imbalance, or a 1-tick mid drop) using the existing exact-order cancel. Then measure fill-to-cancel latency in shadow | hypothesis. Next offline step: replay it with a cancel-latency model, because the recorder stamps the book at trade rows only. Not implemented |
| (a) no prior-tape information edge; an index model lags the book (fv-model) | do not add an index/FV selection gate; use the book mid (Task 2) | done as a default-off flag |
| (b) spread and position do not explain it | no spread-selection or price-improvement rule | none |
| (d) Bosona is maker | keep maker-first; no taker | unchanged (authority rules) |
| size | do not scale clip size to "copy" large fills | none |
| (e) | no condition filter | none |

## Task 2. `L5_BTC5M_FV_SOURCE=MID|MODEL`

### Implementation
- **Where.** `src/l5_btc5m_controller.py::decide`. With exactly `MID`, the book mid `(bid+ask)/2` replaces `p_up` before `_decide_core` and the Win-Win step. So every consumer sees the mid:
  - the favourite/edge gate;
  - the one-sided lone-edge test;
  - the late favourite;
  - the Win-Win fair band;
  - the action evaluation.
- **Source and age.** Source is `BOOK_MID`, an explicit choice, so it is not the `BOOK` fallback that one-sided control refuses. Age is 0.
- **Unreadable book.** An unreadable or crossed book gives `p_up = None`, so the existing no-probability paths decide.
- **Trace.** `evaluation.fv` records the model p, the mid and the source.
- **Default.** Unset or any other spelling means MODEL.
- **Microprice is not offered.** Our recorder tapes carry no top-of-book size, so it cannot be benchmarked.

**Tests (`tests/test_l5_btc5m_fv_source.py`).**
- MODEL output is `repr`-identical to the controller loaded from git at `7c53618e`. This covers:
  - 1,200 decisions × 8 env combinations;
  - env unset, `MODEL`, `mid` and `""`;
  - Win-Win off and on.
- MID equals the old controller handed `p_up = mid` (source BOOK_MID, age 0), plus the trace, and ignores the caller's model p.
- Unreadable and crossed books are covered.
- The lone edge equals the half-spread minus the allowance.

### Benchmark (12-08 tapes, split 17:00Z; calibrated at-bid fill model)
| | train (25–27 windows) | holdout (33 windows) |
|---|---|---|
| **Calibration**, Brier MODEL / MID | 0.1772 / **0.1650** | 0.2056 / **0.1940** |
| log-loss MODEL / MID | 0.5331 / **0.4990** | 0.5904 / **0.5559** |
| paired per-window Brier(MODEL) − Brier(MID) | +0.0132 ± 0.0036 | **+0.0131 ± 0.0037** |
| **One-sided lone-edge gate** (AS 0.06, min edge 0.01), admitted fills: MODEL | 485, settle −0.017 ± 0.027 (blocked +0.004) | 608, settle −0.022 ± 0.028 (blocked +0.003) |
| same gate, MID | **0 admitted**: half-spread < 0.07 | **0 admitted** |
| **Win-Win fair band ±0.02**, open fills: MODEL | 1021 fills, settle +0.005 ± 0.024, m5 −0.0017, m60 +0.017 | 1253, **−0.016 ± 0.025**, m5 +0.0015, m60 +0.001 |
| same, MID: every admit repriced 2 ticks below the bid | 1435, +0.008 ± 0.006, m5 −0.0009, m60 +0.003 | 1734, **+0.004 ± 0.006**, m5 −0.0025, m60 +0.002 |
| disagreement: settle of fills only MODEL admits / only MID admits | 24: −0.020 / 977: −0.003 | 49: +0.000 / 1236: +0.013 ± 0.026 |
| **Window replay** (Win-Win + caps, q 0.08), net per available window: MODEL | +0.0070 ± 0.0240 | +0.0177 ± 0.0188 |
| same, MID | +0.0054 ± 0.0246 | +0.0117 ± 0.0175 |
| same, no FV gate (caps only) | +0.0075 ± 0.0258 | +0.0120 ± 0.0187 |
| **paired MID − MODEL** | −0.0016 ± 0.0046 | **−0.0060 ± 0.0063** |
| trades per window, MODEL / MID | 14.5 / 14.3 | 15.5 / 15.1 |
| worst window / 5th percentile, MODEL | −0.097 / −0.086 | −0.106 / −0.100 |
| worst window / 5th percentile, MID | −0.102 / −0.096 | −0.106 / −0.098 |
| share of windows below −$0.05 (MODEL = MID) | 0.52 | 0.36 |

**Reading.**
- **Calibration.** MID is better calibrated in both halves, with a paired difference of about 3.5 SE.
- **Admission.** MID changes behaviour in two structural ways.
  - It **switches off one-sided lone-edge adds**, because the half-spread never clears the 0.06 allowance.
  - It moves Win-Win opens and extends **2 ticks below the bid**, because the band of 0.02 exceeds the half-spread.
- **Fill quality.** MID-admitted fills have a lower settle variance than MODEL's (SE 0.006 vs 0.025). MODEL's admits are directionally concentrated.
- **Net.** On the window replay, net per window, trade count and tails are **indistinguishable** (paired holdout −0.006 ± 0.006). Caps bind and completions pass through unchanged, so the FV source barely moves window net.

## Recommendation
- **MID is engineering-ready but not economically proven.**
  - The flag is default-off and MODEL is proven bit-identical.
  - MID is the better probability, and it removes the lagged-index tilt (fv-model: MODEL edge-selected fills settle −0.046 on holdout).
  - However, on the replay it does not improve net per available window, and n = 33 windows cannot detect a difference below about 0.015.
- **Do not request bounded live approval for MID as a profit change.**
  - If the owner wants it, it can be justified only as a risk-shape change: no one-sided lone-edge adds, and passive opens 2 ticks below the bid. That change must name an exact SHA.
  - First step: run it disarmed in shadow. `evaluation.fv` already logs both probabilities.
- **Fill quality is the bigger lever (Task 1).** Our gap to our own venue's makers (−0.006 to −0.008 per share at 5 s) is about the size of the half-spread, and an FV source cannot fix it. The next offline step is the cancel-on-adverse-tape rule, with a cancel-latency model.

## Reproduce
- `t1build.py` needs `L5_REF_TAKER_WALLET10` set to the reference wallet's 10-character prefix; it is not committed.
- Then `t1an.py`, `t1ours.py`, `t1ours2.py`.
- `t2bench.py`, then `t2an.py`.
- Outputs: `t1an.txt`, `t1ours.txt`, `t1ours2.txt`, `t2an.txt`.
- Paths point at the session scratchpad.
