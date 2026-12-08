# BTC5m acquisition quality: Bosona openings and extends vs our controller (2026-12-08)

OFFLINE research. Nothing deployed, armed or traded, and no paid data used. Only aggregates are committed: no raw tapes, wallet rows, order ids or balances. Public data covers Polymarket international BTC5m, windows Oct 29 00:00Z to Nov 11 23:55Z (3,985 windows). Bosona fills come from the wallet reconstruction (901b3ac4).

**Split.** Train is Oct 29 to Nov 5 (2,264 windows, 1,977 Bosona OPENs). Holdout is Nov 6 to Nov 11 (1,721 windows, 1,576 OPENs).

**Labels.** Every P&L below is a historical observation of another trader, or an offline replay. None of it is shadow, live or realized L5 P&L.

## Data and the settlement index
| Item | Source | Status |
|---|---|---|
| Settlement reference | gamma `resolutionSource` = `data.chain.link/streams/btc-usd-twap-60s-streams` (3,985/3,985) | Chainlink Data Streams, 60 s TWAP |
| Strike / final | gamma event `eventMetadata.priceToBeat` / `finalPrice` | Up ⇔ final ≥ strike: 0 mismatches. Each window's strike equals the previous window's final exactly, so the comparison is the index value at the start against the value at the end |
| Index volatility | consecutive strikes | $92.9 per 5 min ≈ **$5.36/√s** |
| Intra-window index or spot path | data.chain.link, Polygon RPCs, Binance, Coinbase, Kraken, Bitstamp, OKX, Bybit, CryptoCompare | **blocked by the egress proxy (403)**; not worked around. Gemini BTC/USD is reachable but has about 500 trades in 15 days, so it is unusable |
| Outcome-token path | `data-api.polymarket.com/v2/trades?condition=` (all trades, median 1,427 per window) | OK |

**Consequence.** A BTC-vs-strike model at fill time cannot be computed, and the proxy error cannot be measured. The FV agent (240b1ef4) found that the book leads the 60 s-averaged index by about 10–15 s, so an index model is an information disadvantage. Q1 and Q4 are therefore measured against **tape consensus**: the median trade price of the bought token over [t−10, t−1] s, followed by the subsequent move (markout).

## Q1. Bosona OPEN fills: price vs consensus, size and time (observed)
| | Train | Holdout |
|---|---|---|
| OPEN ROI ($-weighted, window-clustered SE) | +10.1% ± 3.4 | +8.9% ± 3.8 |
| OPEN edge per share (won − price) | +0.021 ± 0.010 | +0.003 ± 0.011 |
| consensus − fill price | +0.005 ± 0.002 | −0.002 ± 0.002 |
| 5 s markout (median trade 1–5 s after − fill) | **+0.0063 ± 0.0013** | **+0.0053 ± 0.0014** |
| 30 s markout | +0.0098 ± 0.0024 | +0.0085 ± 0.0028 |
| OPEN fill < $5: ROI | −9.2% ± 6.3 | −5.6% ± 8.1 |
| OPEN fill $25–100: ROI / edge per share | +5.6% / +0.050 ± 0.024 | +11.1% / +0.057 ± 0.026 |
| OPEN fill ≥ $100: ROI / edge per share | +11.9% / +0.060 ± 0.024 | +9.3% / +0.036 ± 0.026 |
| Fill vs consensus: < −2c / ±2c / > +2c, edge per share | +0.000 / +0.033 / +0.034 | −0.005 / +0.017 / −0.003 (all within noise) |

Reference: our at-bid maker fills have a 5 s markout of −0.003 and a settlement value of −0.0008 (ceaf729b).

**Reading (inference).**
- Bosona does **not** systematically buy below the market. Fills below consensus are no better than the rest.
- What persists across both halves is (a) a positive short-horizon markout and (b) profit concentrated in large fills. Both fit fills that arrive with, or ahead of, information. They do not fit passive queue joining.
- Fills alone cannot reveal the quote rule, the maker/taker flag or placement time. A large fill may be a large taker order or a large resting order swept by someone else.

## Q2. Fill timing and the move before OPEN (observed; FILL time, not placement time)
- **OPEN fill time (s into window).** Median 55 (train) and 54 (holdout); p10 6–7, p90 177–189. Fills within 5 s: 7–10%; within 15 s: 20–23%. The median of 54 s is a fill time, and placement time is unobservable here.

| Fill time | OPENs | ROI ± SE | Edge per share |
|---|---|---|---|
| 1–15 s | 712 | +11.6% ± 6.3 | +0.003 ± 0.018 |
| 15–45 s | 864 | +12.7% ± 5.1 | +0.036 ± 0.016 |
| 45–75 s | 510 | +14.7% ± 6.2 | +0.018 ± 0.019 |
| 75–150 s | 843 | +4.8% ± 5.3 | +0.010 ± 0.014 |
| 150–300 s | 623 | +1.3% ± 4.1 | −0.007 ± 0.014 |

| Bought side's move over the ~60 s before the fill | OPENs | ROI ± SE | Edge per share |
|---|---|---|---|
| fell > 5c | 1,450 | +10.4% ± 8.0 | +0.002 ± 0.011 |
| −5 to −1c | 369 | +12.8% ± 10.2 | +0.004 ± 0.025 |
| flat ±1c | 124 | +19.5% ± 12.2 | +0.065 ± 0.041 |
| +1 to +5c | 304 | +12.9% ± 8.1 | +0.021 ± 0.027 |
| rose > 5c | 1,280 | +7.3% ± 2.8 | +0.025 ± 0.012 |

**Reading.**
- There is **no evidence of an overreaction purchase**: buying the side that just became cheap has about zero edge per share.
- 63% of losing OPENs and 27% of winning OPENs had fallen by more than 3c beforehand. That split is mechanical path continuation, not skill.

## Q3. Heavy-side EXTENDs (25,597 fills; per-share SE is fill-level, so clustering makes it optimistic)
| Feature | Edge per share, train | Edge per share, holdout | Consistent? |
|---|---|---|---|
| all | +0.007 ± 0.003 (pooled) | | |
| price below own average cost on that side ("more attractive") | +0.031 ± 0.005 | +0.006 ± 0.005 | sign yes, size fades |
| price above own average cost (chasing) | +0.008 ± 0.008 | +0.010 ± 0.007 | ~0 |
| fill < consensus − 1c | +0.019 ± 0.005 | **−0.010 ± 0.005** | **flips: adverse selection** |
| side fell > 3c in the prior 60 s | +0.019 ± 0.004 | +0.005 ± 0.005 | fades |
| t ≥ 180 s | +0.017 ± 0.006 | +0.020 ± 0.005 | **yes** |
| t < 60 s | +0.018 ± 0.007 | −0.026 ± 0.008 | flips |
| both sides already held | +0.040 ± 0.006 | +0.016 ± 0.006 | yes, fades |
| one-sided so far | +0.002 ± 0.004 | −0.009 ± 0.005 | ~0 / negative |

**Reading (inference).**
- Profitable adds are late (≥ 180 s) and made while both legs are already held.
- Adds filled below consensus are adversely selected on holdout, which is the same failure mode as our at-bid fills.
- No EXTEND feature is stable enough in size to freeze as a rule. The dollar ROIs per bucket are within noise once clustered (see `bosona_fill_tables.txt`).

## Q4. Would our FV have flagged them? (inference; direct application blocked)
- Our `p_up_from_spot` needs spot at fill time, and no free intra-window index path is reachable, so it cannot be applied to Bosona's fill states.
- The best feasible proxy is a mid-based FV, which beats our FV on Brier (0.1871 vs 0.2007, ceaf729b). A gate of "buy when price < FV − 2c" would have selected the "fill < consensus − 2c" OPEN bucket: 37% of openings, with edge +0.000 (train) and −0.005 (holdout), against +0.033 / +0.017 for the ±2c bucket.
- So an edge-vs-FV gate would **not** have isolated Bosona's profitable openings; their edge is not price-below-value at entry.
- This agrees with the FV agent: clean-model edge-selected fills settle at −0.046.

## Q5. Our timing (aggregates from our own STEP logs; 22 campaign windows on 12-08)
- **First placement.** Median 13.9 s into the window (p10 10.6, p90 17.4). It is gated by the strike fetch (`p_up` is first available at the same step).
- **First fill seen in a STEP.** Median 23 s.

**Reading.** We place *earlier* than Bosona's typical fill. Lateness does not cost us these opportunities. The difference is fill quality: positive markout against our −0.003.

## Rule scan, freeze and holdout (`rule.py`, frozen in 84a6069f)
- **Family.** At decision time τ, compare the token's consensus over [τ−5, τ−1] with its value over [τ−L−5, τ−L]. If the move is at least X, buy the side that rose (MOM) or the side that fell (REV), restricted to price band 0.15–0.85.
- **Measure.** Value is computed **per available window** (non-trading windows count as 0).
- **Grid.** 192 arms on train. 2.6% had t > 2 and 2.6% had t < −2, which is about what noise alone produces.
- **Frozen (best train t).** τ = 20 s, L = 10 s, X = 0.04, MOM.
- **Disclosure.** The holdout number was printed by the same script run that froze the rule. The holdout was not used for selection.

| Set | Execution | Per available window | Take rate | Per trade |
|---|---|---|---|---|
| train | at consensus | +0.0211 ± 0.0070 | 51% | +0.041 |
| **holdout** | at consensus | **+0.0172 ± 0.0081 (t 2.1)** | 51% | +0.034 |
| holdout | taker proxy (+0.5c, fee 0.01·p(1−p)) | +0.0135 ± 0.0081 (t 1.7) | 51% | +0.026 |
| **our PMUS tapes** (58 settled windows, 12-08) | maker at bid, calibrated print-touch model | +0.039 ± 0.045 | 29/58 filled | |
| our PMUS tapes | taker at ask (reference; forbidden) | +0.037 ± 0.045 | | |
| our PMUS tapes | naive random side, same trigger | −0.015 / −0.022 ± 0.045 | | |

**Verdict: does not pass both tests. Nothing is implemented in `src/`.**
- On public holdout, the rule is marginal at consensus price and not significant once taker costs are included.
- On our tapes it has the right sign, but n = 58 gives SE 0.045 per window, so it is indistinguishable from zero and from naive.
- **Momentum buying needs taker-like execution.** A maker bid on the rising side fills mostly when the move reverses. The 29/30 maker fills under the print-touch model are optimistic: that model's at-price fill rate rests on n = 11.

## Mapping to controller changes
| Finding | Controller change | Status |
|---|---|---|
| No overreaction edge (Q2) | price-aware opening selection | **not supported**; do not build |
| Bosona does not buy below consensus (Q1, Q4) | improved FV model | an FV/edge gate would not have found these fills. The FV work (dev/l5-btc5m-fv-model) should target markout or microprice, not an index model |
| Late, both-legs-held EXTENDs positive; below-consensus adds adverse (Q3) | adaptive accumulation | hypothesis only: "add late, only when both legs are held, never on a fill below consensus". Not frozen: sizes fade on holdout |
| Positive 5 s markout and large-fill concentration; we place earlier (Q1, Q5) | execution and queue positioning | the main gap is **fill quality, not timing**. It cannot be resolved from fills: quote and taker share are unobservable |
| Frozen MOM rule: marginal on public data, n = 58 on PMUS (Rule scan) | bounded live validation | needs about 2,500 PMUS windows to detect 0.017 per window at 2.5σ from replay, and needs taker execution, which is forbidden. **Blocked** |

## Reproduce
- `tools/tape.py` (fetches tapes with curl)
- `strikes.py` → `build.py` → `analyze.py`
- `rule.py`
- `pmus.py` (needs our recorder tapes, not committed)
- `ourtiming.py` (needs STEP logs, not committed)

Paths point at the session scratchpad.
