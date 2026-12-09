# Campaign decision: 2 Dec 2026

**Status: NOT ARMED, NOT DEPLOYED.** Production stays on
`release/pmus-integrated-a2290e996 @3523dd94e`, locked since 06:30:04Z.

## Recommendation

Do **not** authorize a reward-adjusted live accumulation campaign. The evidence
does not show a materially improved controller for the markets where rewards
were historically earned:

| Question | Finding | Source |
|---|---|---|
| Does the new brain select better inventory on past campaigns? | No. It trades less. Kept fills settle at the same −7.7c/contract as before; ranking promoted 0 markets in 500 passes | COUNTERFACTUAL_NEW_BRAIN_20261202.md |
| Can live table tennis / UTR be quoted on a fair? | No. The intl venue clears books at match start; in-play books are one-sided or empty (independently confirmed 17:36Z) | FAIR_COVERAGE_PIPELINE_20261202.md |
| Can a market-derived fair replace it? | No. No calibration or markout edge; as a fallback it adds fills that settle worse (−$4.92 on 42 added) | MARKET_DERIVED_FAIR_20261202.md |
| Are the 18 Nov TT economics reproducible? | No. Programme parameters unchanged since 18 Oct; competition rose (median competing score 34 → 466–2,869); would need 5–16× our size | TT_REWARD_HISTORY_AND_ALLOCATOR_20261202.md |
| Is the reduce-only allocator the blocker? | Partly in design, but not in outcome: with day-pooling and joint EV, 0 promotions at plausible edge (best 3-candidate day pool $0.49) | same |
| ETH deep strikes? | Not tradeable by the existing lane; ≈ −$0.05/day at caps, −$0.82/day at $1/leg | ETH_DEEP_STRIKE_AND_PORTFOLIO_20261202.md |
| Portfolio under existing limits | Sports −$5.69/day; combined −$5.70/day; best sensitivity −$1.30/day | same |

What does work: where a real external fair exists, its edge at the fill
predicts the 30 s markout (corr 0.70, slope +1.09 [+0.23, +1.40]). New
default-off fixes give ATP doubles a live external fair (intl + Kalshi);
esports has deep intl and Kalshi books but is fail-closed by design.

## Release candidate (disarmed)

`release/pmus-integrated-62c80a237` (see DEPLOY_TRIGGER). Everything is behind
default-off flags except evidence logging (`ev` fields on ORDER/FILL, 5-level
active-market depth tape), which is on by default.

Regression on `dev/l5-hybrid-integ @ 62c80a237`: full suite 26 failed / 8,414
passed, failing set identical to the 26 baseline ids (all reviewed: none on
the campaign's trading path); flag-off harness byte-identical in 4 configs;
Route B stream/stdout identical; reward-campaign end-to-end harness with every
campaign feature on: 0 failures.

## Owner decisions that would change the picture

1. Esports: approve mapping CS2/Dota 2/Valorant to the intl and Kalshi books
   (data exists; currently fail-closed by design).
2. Optional evidence-only test on markets that DO have an external fair (ATP
   doubles with the new matcher, ATP singles), maker-only at existing limits.
   Purpose: test whether external-fair edge at fill converts into settled P&L.
   Expected economics: break-even to slightly negative; rewards ≈ $0 payable.
3. Development next: log each candidate's listing-edge value in RN1_TF_SELECT
   (needed to evaluate joint-EV promotion), sample live doubles books.
