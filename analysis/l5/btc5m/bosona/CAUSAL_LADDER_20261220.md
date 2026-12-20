# Bosona comparison and confirmed-inventory ladder experiment

## Evidence and scope

Development only. BTC5m remains research until new evidence supports net economics. Campaign F release `2e76f9333b5333f6b2f7bcc92b030aad2125e6dd` and its configuration are preserved. No live authority, prices, order types, capital limits, loss limits, taker permission, close cutoffs, watchdog or other services are changed. The opening fix is isolated on `dev/l5-btc5m-lockin-safety-parity` at `45c8ba7b6dff14059337ddcb1d1d1811721ec0f3`; its full regression/signing are separate.

Sources: [original wallet reconstruction](https://github.com/unbuiltworks/kalshi-arb-bot/blob/901b3ac472094a53a86f6fd966e4ee85b8dd57cc/analysis/l5/btc5m/wallet_reconstruction_20261208/README.md) and [extended reconstruction](https://github.com/unbuiltworks/kalshi-arb-bot/blob/3794aec660199c6cc940753daf0cc8d3bd36c6f9/analysis/l5/btc5m/bosona/EXTENDED.md), including its 130 common-window comparison of Bosona and historical L5. These are fills-only reconstructions (international wallet versus PMUS trader), not the private policy or audited returns. The historical L5 reconciliation caveat is material: PMUS nets fills and CLOSE-line fills were missing from the comparison; zero residual recovery is not a proven directional edge. The wallet fee coverage also varies by sample. No wallet incentive is credited to our model.

| Metric on 130 common windows | Bosona | Historical L5 |
| --- | ---: | ---: |
| Median time to complementary fill | 91 s | 16 s |
| Complementing probability | 65% | 92% |
| Matched profit per matched share | $0.142 | $0.070 |
| Dollar fraction matched | 63.8% | 93.0% |
| Average light-side fill price | $0.391 | $0.570 |
| Reconstructed ROI | +6.1% | +0.1% |

Both ROI confidence intervals include zero. The separate extended sample shows 38.9% of Bosona's matched shares acquired above $1 all-in; 426 one-sided windows reconstructed at -$10,478 and 675 two-sided at +$19,197. The older reconstruction saw 1,849 losing windows and 1,680 winning windows. Directly copying the delay or the expense of some matched pairs has no demonstrated causal advantage here. Most of the observed matched margin was price excursion. The actual order/cancel policy and fill-time sizing rule are unknown.

## What worked in Campaign F, 15:00

Anonymized ordered STEP fixture is in `tests/test_l5_btc5m_campaign_f_1500.py`. Nine observed maker fills, no fees. Opening 0.5 UP at .35 and 0.5 DOWN at .54 locked $0.055. Later falling-side purchases and complementary fills led to .88 UP/1.00 DOWN for .8306 cost, either-outcome payout +.0494/+.1694. That is successful containment and accumulation, even though subsequent trading lowered the opening minimum by .0056. The two strand losses in F (-.125 and -.145) were before this post-opening ladder operated.

The active post-opening path is the seed planner and its cheap ladder under the executor's set step, not the alternative MH cycle accumulation module. Surplus-funded bids in the 15:00 trace were allowed even after reaching positive settlement payoff. Preserve that ability. The alternative immediate/partial hedge changes the 15:00 opening, so do not attribute its observed .54 maker fill to a counterfactual hedge.

## Implementation

`L5_BTC5M_CAUSAL_LADDER=ON` is opt-in and requires existing WHOLEPOS_SIZING=ON. The new branch keeps the original opening, maker pricing, ladder levels, top-rung sizing ceiling, whole-set and execution checks. It replaces the ladder's earlier economic admission that used hypothetical higher-rung fills and did not re-judge a mixed complement/new-exposure rung. The final proposed rungs are assessed against confirmed quantity and all outstanding kept/prior candidate orders. Any cancel-in-flight exposure in the existing surplus state is included. When a rung exceeds the uncommitted gap, the existing marginal admission is evaluated for the full quantity. When the full clip is refused and existing surplus mode is enabled, size may be reduced to the exact cent-grid amount funded by the existing anchored retention budget and rechecked. If still unsupported, only the tradable confirmed gap portion is retained. When no rung qualifies this branch does not restore rejected rungs. Existing executor reservation, risk, transport, freshness and cancellation checks remain binding. No order is placed by the new helper.

No inferred fill or unverified reward is used. This is targeted to the cheap-ladder path; it does not replace the alternative controller, late completion, or opening recovery. It cannot rescue a stranded opening by itself. Relative to the raw risk-checked rung proposal, it never raises price, size or order count. Relative to the legacy admission, a smaller qualified purchase might be restored or a previously accepted purchase might be reduced/refused. Neither consequence is proven profitable.

## Verification

- 7 new focused tests, plus 23 earlier opening/cancel/F tests, passed locally (30 total). Tests verify mixed quantities, pending and cancel-in-flight orders, fee/risk gate, reversals, exact surplus resizing, actual ladder integration.
- With F's historical accepted order/fill sequence, all 8 historical ladder submissions remain admissible using the default 50% surplus fraction, observed prices, modeled pending orders and no invented depth. This checks that those price/quantity decisions can pass the new economics. It is not a complete re-decision replay, does not verify the exact historical environment or claim future fills. The unchanged fixture checks settlement arithmetic and the nine actual fills.
- 384 deterministic switch-off ladder decisions (including surplus enabled/disabled) identical to the baseline function. 1,152 opening fallback comparisons with flags off identical to Campaign F baseline. Source is a partial checkout; full repository regression must run on a signed exact candidate SHA. Do not transfer Claude's earlier regression result to this SHA.
- The transport AST failure reported by Claude was addressed in the isolated safety-parity branch by D(t).quantize; local AST no longer sees quantize on the transport-named variable. This is a local structural check, not the full repository safety test result.

## Next decision

The key remaining economic problem is the joint distribution of one-sided loss, maker fill delay and complementary acquisition price. A guard against unsupported marginal inventory does not establish a profitable policy. Keep the validated F control preserved and evaluate the new ladder admission separately from the opening partial hedge. Use the recorded F 15:00, 15:15, 15:20, 15:25, and all available historical episodes; report held-out paired comparisons by window including skips, fill uncertainty, fees and residual loss. Evaluate actual margin from successive acquisitions, rather than the number of contracts or whether the window eventually paired. On future validation, freeze the candidate and metrics before collecting new data. No deployment/arming until explicit exact-release authorization and fresh risk/preflight evidence. No expansion into other markets on the basis of this BTC5m experiment.
