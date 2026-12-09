# Category unpaired caps and adaptive inventory: offline replay

**Label: OFFLINE REPLAY.** Venue-reported fills re-walked at venue settlement prices. This is not realized P&L and not a profit rule. Everything is default-OFF.

Code: `src/l5_sports_unpaired_caps.py`, hooked into `src/l5_sports_winwin_controller.py` (`evaluate`/`decide` take `unpaired_policy=None`; with None, behaviour is unchanged). It is not wired into `pmus_sports_two_sided.py`, so the live engine, its defaults, limits and deployments are unchanged.
Flags: `PMUS_SPORTS_UNPAIRED_CAPS=1` turns on the caps. `PMUS_SPORTS_ADAPTIVE_INVENTORY=1` adds the adaptive part, which has to be used together with the caps. `PMUS_SPORTS_UNPAIRED_CAPS_JSON` overrides the cap table; invalid input falls back to the default caps.
Reproduce: `python3 analysis/l5/sports_economics/unpaired_caps_replay.py > analysis/l5/sports_economics/unpaired_caps_replay.json`.

## Policy (research placeholders, derived from MARKET_DECOMP.md)
- Caps on unpaired contracts and on unpaired notional after an add. The cap is looked up by sport, then category, then default. Default: 10 contracts / $5. Tennis and table tennis: 5 / $2.5. Loss-tail sports (setkameua, itfwo, cfb, cs2): 0 / $0, so these sports can only complete.
- Completion is never restricted. A buy on the short side up to the equalising quantity always passes. Only the excess is capped.
- Adaptive mode:
  - Same-side adds shrink linearly from 25% of the cap used, and stop at 80%.
  - Each $2 of realized (settled) residual loss in the sport or its category halves that category's cap. A cap below 1 contract becomes 0.

## Results (69 markets, 211 fills, all settled; 95% CIs from a paired bootstrap over markets)

| Arm | Total | Matched | Residual | Sum of negative markets | Worst 10 | Fills kept | Δ vs baseline [95% CI] |
|---|---|---|---|---|---|---|---|
| Baseline (all fills) | −18.65 | +4.79 | −23.43 | −28.27 | −21.69 | 211 | — |
| Static category caps | −9.72 | +2.80 | −12.52 | −15.64 | −12.97 | 121 | +8.93 [−0.64, +20.97] |
| Static caps + adaptive | −6.69 | +2.13 | −8.82 | −9.73 | −8.04 | 92 | +11.95 [−1.09, +26.84] |
| Uniform default cap only | −18.65 | +4.79 | −23.43 | −28.27 | −21.69 | 211 | 0 (never binds) |
| Uniform cap + adaptive | −10.17 | +3.95 | −14.12 | −17.49 | −12.27 | 182 | +8.48 [−1.44, +20.05] |

## Reading
- In this replay the caps roughly halve the residual tail. Every 95% CI includes 0, so the improvement is **not distinguishable from noise** at n = 69.
- Every arm is still net negative. The caps reduce losses but do not produce a profit.
- The category caps are **in-sample**: the excluded sports were picked from the same losses. "Uniform + adaptive" does not use category picks and is the fairer estimate. It retains about +$8.5, with a CI that also includes 0.
- The caps also give up matched pair P&L (−$0.8 to −$2.7), because some suppressed first legs would later have paired.
- The replay has no path effects. A dropped fill is assumed to change nothing later. Rewards from quotes that were never posted are ignored. Tightening uses the last fill time as a stand-in for settlement time.
- Next evidence: shadow-log the policy (flag on, shadow only) on new slates and check it against new settled markets before any live consideration. Any live use needs owner approval for an exact SHA.
