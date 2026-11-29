# Crypto candidate verdict (29 Nov 2026): NO-GO

Dev analysis only. Nothing is authorized, armed or deployed, and no limits were changed. All figures
are MODELLED from evidence already in the repo. None of them is realized. Base: `dev/l5-crypto-concurrent` @ `88357a69a`.

## Verdict

**No crypto configuration on Polymarket US has positive expected settled net under conservative maker
fills, with no rewards counted, inside the existing limits.** The binding constraint is
**the maker completion rate against the residual-loss ratio**, not a missing program or tenor.

## Why each remaining option fails

| Option | Rewards available | Trading-only economics at existing size (≈10/side, $7) | Result |
|---|---|---|---|
| updown-5m / 15m (BTC books 1.6k–4.9k, alts thin) | none (no programme) | must stand on pair economics alone, see below | **< 0** |
| updown-1h | none | already shown not viable (hourly packet) | not rerun |
| updown-1d ETH/SOL/XRP | $150/day, unverified basis | a reward is required to be ≥ 0; excluded by the no-unverified-rewards rule | **< 0 without rewards** |
| BTC strike/range daily/weekly | pools exist; BTC books already qualify | our 0.7–1.4% share is ≈ $0.12/day per market, under the $1 floor; not lane-tradable | **≈ 0, unpaid** |
| alt strike/range | pools exist, books empty | needs ≥ 500/side resting (≥ $250), far outside $7/$15 | **not reachable** |

## Binding constraint: pair completion at ≤ 0.96

From our own settled evidence (`analysis/l5/BREAKEVEN.md`, 15 settled markets, 179.73 opened legs):

- pair profit per matched pair **+$0.0572** (the ≤ 0.96-class cap works when it fills);
- residual loss per residual unit **−$0.3314**, so one residual costs **5.8×** what a pair earns;
- break-even leg completion **85.28%** (84.52% with approximate rebate credits); **observed 83.42%**.
- Maker COMPLETE orders in residual states filled **10.5%** (23.2% when ceiling-compliant) against
  35.5% for EXTEND (`RESIDUAL_REPAIR_FINDINGS.md` §4). The loss is set at entry; patience does not repair it.

Expected net per opened leg ≈ 0.8342·0.0572 − 0.1658·0.3314 ≈ **−$0.0072** (excluding credits).
That is negative, and it gets worse as the pair cap tightens, because a cap ≤ 0.96 lowers the
completion fill rate. Size does not change the sign. Crypto updown books move faster than sports
books, which makes adverse selection on the first leg worse, not better.

The L5 reference does not rescue this. L5's Sep crypto trading edge was only **+0.46% of turnover**
(+$2.03 a market at ≈ $440 spend), and **35.8% of L5's pairs completed above $1.00**, which our ≤ 0.96
discipline forbids. Incentives paid L5 **2.9×** his trading edge (`L5_SEPTEMBER_COMPLETION_ECONOMICS.md`).
At $7 scale the L5-grade edge is ≈ $0.03 a market before our completion shortfall. Without
verified rewards, the L5 crypto economics are not reproducible here.

## Data gaps (not blocking the verdict)

- `/data/l5-recorder` is not reachable from this checkout, so there are no fresh crypto fill rates.
  The fill rates above come from settled live evidence, which is the stronger source.
- Market Maker Program and fee rebates are unverified (see the concurrent packet §1), so they count as 0.

## What would change the verdict (re-open only on new evidence)

1. A venue-paid reward row for a crypto family at our size (for example, from a sports-side paid row
   that proves the per-market basis). Then re-evaluate updown-1d at $7 as an incentive-backed lane.
2. Measured maker completion ≥ 86% within the ≤ 0.96 cap on ≥ 30 settled crypto markets in shadow.
3. A confirmed maker rebate ≥ ~$0.008 per opened leg.

Until then, crypto stays as shadow and recorder only. The only live crypto step remains the $7
validation already described, which is for information and is not expected to make money.
