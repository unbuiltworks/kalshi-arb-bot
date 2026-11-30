# Draft PR: Simpler economically coherent controller (dev/grok-l5-controller)

## Summary
Independent alternative to `src/pmus_sports_two_sided.py`.

Single coherent economic decision function (`evaluate_quote`) that scores every candidate on:
1. Expected trading value (fair-relative, reuses `pmus_rn1_replica.edge`)
2. Expected incremental liquidity reward
3. Expected maker rebate (current account tier via `pmus_fees`)
4. Adverse-selection cost
5. Marginal portfolio inventory risk
6. Fill probability
7. Capital opportunity cost

Permits asymmetric accumulation. Does not require theoretical matched pairs before opening inventory. Does not force pair completion.

Hard safety constraints (residual dollar caps, loss stops, post-only, deadman, account reconciliation) remain outside the economic score.

## Files
- `src/pmus_grok_controller.py` — core decision + minimal controller
- `tests/test_grok_controller.py` — unit tests
- `src/compare_grok_vs_production.py` — synthetic comparison harness

## Comparison notes (synthetic)
On mid-band books the single function admits quotes at 0–2 ticks behind touch whenever the net score is positive. Production-style multi-gate logic (pair preconditions, residual caps, stacked penalties) rejects many of the same states.

Modeled incentives are kept separate from actual credited incentives.

## Safety
No live orders. No increase in capital or loss allowances. Existing hard limits preserved.

## Next steps for integration
- Wire `GrokController.propose` into the existing sports collector loop behind a flag.
- Feed real `reward_usd_per_hour` from the incentive programs endpoint.
- Run held-out tape comparison with conservative fill model (only count fills when subsequent inferred trade crosses the resting price).
- Keep watchdog / reconciliation unchanged.
