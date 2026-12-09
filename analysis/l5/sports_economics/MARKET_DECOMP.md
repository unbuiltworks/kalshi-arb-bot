# Sports maker economics: where (if anywhere) is it net positive with credited rewards only?

Offline, read-only. Reproduce: `python3 analysis/l5/sports_economics/market_decomp.py > analysis/l5/sports_economics/market_decomp.json`.
Inputs: the committed sanitized dataset `data/sports_evidence` (branch `data/l5-sports-evidence`, 213cc50c3).
- Venue-settled P&L per market: `ACCOUNT_AUDIT.realized_by_market` (2026-12-01 16:11Z, since 2026-11-14, 242 markets).
- Rewards: `account/reward_rows.csv`. Only **PAID** counts as money. PENDING and SKIPPED are listed and never netted.
- Markouts: `campaigns/*/fills.csv` (74 of 211 fills have them).
- Pair cost: `campaigns/*/markets.csv` (bot PILOT_PNL).

## Result (settled + PAID, USD; sorted worst first)

| Group | Markets | Settled | PAID | Net | Markets net > 0 | Markout 5 s / 300 s (n) | Pairs, qty-weighted cost |
|---|---|---|---|---|---|---|---|
| ALL | 264 | −52.82 | 11.81 | **−41.01** | 48 | +0.002 / −0.009 (74) | 58.9 @ 0.956 |
| Tennis | 103 | −15.60 | 0.58 | −15.02 | 17 | −0.002 / −0.039 (23) | 11 @ 0.952 |
| Table tennis | 61 | −19.06 | 7.98 | −11.08 | 14 | +0.010 / −0.004 (27) | 3.9 @ 0.963 |
| US major (NBA/NFL/NHL/CFB/CBB) | 57 | −7.23 | 0.00 | −7.23 | 1 | −0.005 / +0.011 (21) | 44 @ 0.956 |
| Esports | 33 | −5.95 | 1.90 | −4.05 | 14 | none | none |
| Other (atc, valorant) | 8 | −4.28 | 1.35 | −2.93 | 2 | n=3 | none |
| Soccer/other | 2 | −0.70 | 0 | −0.70 | 0 | none | none |

Sports with net > 0: setkamemd +1.89 (PAID only, settled 0), NBA +0.97 (no rewards), UTR +0.68, WTT +0.56 (PAID only), dota2 +0.06, valorant +0.05. All are small samples (3 to 14 markets).
Largest losers: setkameua −9.86 (with $5.53 PAID), itfwo −7.73, CFB −7.57, cs2 −4.11, ATP −4.00.

## Where the money comes from and goes

- The loss is a tail. Of the 242 audited markets, 165 show settled P&L of 0, 68 are negative (−67.23) and 9 are positive (+14.41). The median non-zero market is −$0.48. The **worst 10 markets give −$33.66, which is 64% of the total**.
- The rewards come from markets that did not lose. **$9.08 of the $11.81 PAID (77%) came from 39 markets with settled P&L of 0.** The 8 markets that both paid a reward and had non-zero settled P&L show PAID +$2.73 against settled −$10.01, and only 1 of the 8 was net positive.
- Pair cost is not the main leak. The quantity-weighted pair cost is 0.952–0.963 in every group, and the venue audit reports gross pair margin of +$0.60 against residual settled −$61.23 (fees $3.58). The 0.98 cap is rarely reached in these rows. Lifetime figures (locked_edge −1.12 on 507 pairs, as of 2026-12-08) also point to pair cost near $1. That is a separate, later sample that is not committed here.
- Markouts are negative at 300 s for tennis (−3.9c), and flat or noisy elsewhere. n = 74, so this cannot rank sports.

## Answer

No sport or category is net positive at meaningful size once only PAID rewards are counted. The economics split into two kinds of activity:
1. **Resting quotes that earn rewards and rarely fill.** These are positive, roughly +$9 over about 2 weeks.
2. **Filled residual inventory that settles in the tail.** This is about −$67 gross. Most of it comes from table tennis (setkameua), women's ITF tennis, CFB and cs2.

Paired inventory is roughly break-even (+$0.60).

## Recommendation (for the hybrid controller)

- Treat sports rewards as a by-product of **unfilled, resting** quotes. The controller should keep reward-eligible quotes resting, but cap **residual** acquisition per market hard. A loss of $2.5–6 per market wipes out months of reward at the observed rate (median PAID per paying market is about $0.10).
- Add a per-category residual cap, or exclusion, for the loss-tail groups: setkameua, itfwo, cfb and cs2. Re-admit a group only with new settled evidence. This is a risk policy, not a claimed profit rule.
- Do not loosen pair caps on reward grounds. Do not use PENDING ($2.03) or SKIPPED ($0.53) in any decision.
- Next evidence: commit a sanitized export of the 2026-12-01 to 12-08 period (the 127 PAID rows / $25.10, and the 507 pairs) so this table can be extended to the full sample. Today only 47 PAID rows ($11.81) are committed.

## Caveats

- The audit walk ended with `walk_ended: error`, and the venue `realizedPnl` field is empty on most trade rows. A settled value of 0 can mean "paired or unfilled", but it can also mean "not resolved in the walk". The 165 zero-P&L markets are therefore an upper bound on clean markets.
- Of the 264 markets, 22 appear only in the reward rows, and 5 of those PAID markets are not in the audit. Reward rows cover 47 of 127 lifetime PAID rows.
- Markouts exist for 74 fills only, mostly from c07 onward.
- Nothing here is a profit rule. Each sport has a small sample.
