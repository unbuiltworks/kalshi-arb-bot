# Economics: unphased vs PAIR (`phased=2`). Held-out, SIMULATED

**Setup.**
- Windows: the same 809 held-out windows as `PAIR.md`, with identical limits and sizing.
- Tuning: none. PAIR runs at its defaults (pair_q 0.75, margin 0.10 → 0.02).
- Tool: `tools/econ_ww.py`. Its run loop is `sim_ww.run` with per-phase counters added, and its totals reproduce `PAIR.md` exactly.

**Caveat.** These results are SIMULATED, with the known pessimistic bias: a fill needs a print one tick through the bid, so fills are adverse by construction. Nothing here is venue-confirmed.

## Per window

| | unphased 2s | PAIR 2s | unphased 5s | PAIR 5s |
|---|---|---|---|---|
| net $/w | -0.0589 | -0.1121 | -0.0739 | -0.1237 |
| matched profit $/w | **+0.1053** | -0.0008 | **+0.0918** | -0.0072 |
| unmatched settlement $/w | -0.1643 | **-0.1113** | -0.1657 | **-0.1165** |
| matched margin per pair ($/share) | **+0.255** | -0.001 | **+0.185** | -0.008 |
| pair cost, share-weighted | 0.745 | 1.001 | 0.815 | 1.008 |
| pair cost per window p25/p50/p75 | 0.635/0.720/0.899 | 0.949/0.963/0.987 | 0.687/0.863/0.945 | 0.940/0.959/1.023 |
| windows with ≥1 pair | 327 | 640 | 396 | 592 |
| matched shares /w | 0.414 | 1.255 | 0.496 | 0.913 |
| acquired shares /w | 1.361 | 2.791 | 1.518 | 2.123 |
| completion (2·matched/acquired) | 0.608 | 0.899 | 0.653 | 0.860 |
| unmatched shares /w | 0.534 | 0.282 | 0.527 | 0.296 |
| loss per unmatched share | -0.308 | -0.395 | -0.315 | -0.393 |
| capital $/w | 0.475 | 1.369 | 0.572 | 1.038 |
| net $ per $ capital | -0.124 | -0.082 | -0.129 | -0.119 |

**Acquisition by phase, per window (orders placed / fills / shares):**

| phase | unphased 2s | PAIR 2s | unphased 5s | PAIR 5s |
|---|---|---|---|---|
| early <120 s | 17.30 / 1.22 / 0.981 | 13.86 / 5.37 / 2.014 | 9.33 / 1.51 / 1.198 | 9.05 / 3.76 / 1.496 |
| middle 120–210 s | 1.33 / 0.44 / 0.197 | 6.99 / 2.65 / 0.549 | 1.10 / 0.49 / 0.152 | 4.22 / 1.91 / 0.405 |
| late ≥210 s | 1.00 / 0.50 / 0.183 | 1.66 / 0.51 / 0.229 | 0.94 / 0.52 / 0.168 | 1.49 / 0.51 / 0.222 |

## Why unphased nets better (from these numbers only)

**It is the matched margin per pair, not lower exposure.**

1. **Matched pairs are where unphased makes its money.**
   - Unphased matches fewer shares (0.41/w against 1.26/w at 2s) but buys them at a share-weighted pair cost of 0.745, about 25 c per pair, for +0.105 $/w.
   - PAIR matches three times as many shares at a pair cost of 1.001, a median of 0.963 per window. Its matched profit is about zero (-0.001 $/w).
   - The extra matching adds volume, not margin.
2. **PAIR actually has less unmatched exposure.**
   - Its unmatched shares are 0.28/w against 0.53/w, and its unmatched settlement loss is -0.111 against -0.164 $/w.
   - Each unmatched share loses more under PAIR (-0.395 against -0.308), but there are about half as many.
   - So exposure does not explain the gap. PAIR is better on that line by +0.053 $/w, and it loses +0.106 $/w on the matched line.
   - Net: -0.053 $/w at 2s, the paired difference reported in PAIR.md.
3. **Per dollar of capital, PAIR is less negative at 2s** (-0.082 against -0.124). That is because it deploys about 2.9× the capital, almost all of it into near-par pairs. Its absolute loss is larger.
4. **Same ordering at 5s.** Unphased margin drops to 0.185 $/share and PAIR stays near zero.

**Where PAIR's near-par pairs come from (counted, not hypothesised):**
- PAIR fills 4–6× more in the early and middle phases.
- Its median pair cost of 0.963 sits just under 1 − margin(t). The admission margin tapers from 0.10 to 0.02 by 210 s, and the late completion uses d = 0.02.
- So pairs are admitted at the margin the parameters allow, and fill adversely, which leaves the share-weighted cost about 1.00.

## Status

No profitability is shown for either policy. This document recommends no policy change and introduces no new gate.
