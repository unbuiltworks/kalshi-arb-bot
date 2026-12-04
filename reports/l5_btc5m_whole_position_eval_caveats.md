## Replay rules and caveats

- **Data.** Only recorded executable data is used: `depth_at_decision` top of book at each ~5 s `L5_BTC5M_STEP` (YES bid and ask with displayed shares; DOWN's own ask is 1 - YES bid with the YES bid's size). On top of that: the recorded placements, cancels and fills; the venue order records in `L5_BTC5M_SESSION_REPORT`; and the venue `settlement_pnl` from `L5_BTC5M_MIDWINDOW_SETTLEMENT`. No deeper rungs were logged, so the depth walk is a single level with a 0.25 haircut.
- **Actual orders under B/C.** A live order that B/C would also have placed is credited with exactly its live fills. Dropped orders get nothing. **The replay cannot generate the new legacy legs** the controller would have placed from a different counterfactual state, so B/C accumulation and fill counts are lower bounds. This is why B in particular looks so small.
- **Counterfactual taker.** It is decided on step i's book. It fills only if the next recorded step's own ask is <= its limit and the displayed size x 0.25 >= qty. It is charged at the limit plus coef x p(1-p). Otherwise it is void. This is pessimistic: a real IOC would execute on the decision-step book within milliseconds. The 1505z 15:08:20 DOWN 0.76 completion is **not** credited, because the next step's DOWN ask was 0.86.
- **Counterfactual maker**, three ways:
  - optimistic: fills when a later own ask <= its price;
  - queue-aware: fills when a later own ask < its price, or own ask == its price with zero queue ahead (it improved the bid); queue ahead is the recorded own-bid shares at that price when placed, joining at the back;
  - pessimistic: never fills.
  The fidelity gate shows this model is weak on live orders (about 52-59% match). Any P&L that depends on counterfactual maker fills is low-confidence.
- **Fees.** Maker fees were 0.0000 at venue rounding. Taker fees are modelled at coef 0.095, with 0.07 as a sensitivity run; they are never assumed zero. The executor itself uses the venue coefficient with a 0.11 floor.
- **Settlement winner.** The winner comes from venue `settlement_pnl` matched to the actual final payoffs. When the venue figure is absent, or the actual position paid the same either way (1510z, 1520z), it comes from the last recorded mid and is labelled `last_recorded_mid`. Labelled windows make B/C P&L conditional on that inference; A's P&L is unaffected when its payoffs were equal.
- **Blocked or unlogged time** is shown per window. 1515z lost about 140 s+ to the account-attestation block, and 1530z about 170 s. Neither controller is credited or blamed for those seconds.
- **Win/win** is reported established (at any step), kept at close, and held at t <= 270 s. A close-time balancing fill (1510z) counts as kept at close, but it may be luck.
- **Settled is not realized.** A's figures are venue settlement arithmetic on confirmed fills. They are realized only once the redemption is credited. B and C are counterfactual and never realized.
