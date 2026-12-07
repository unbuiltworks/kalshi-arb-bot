# L5 hybrid shadow — evidence checklist (offline, issue #251)

Branch `dev/l5-hybrid-shadow` (base d35e58e91). Shadow-only: no order, cancel or
amend path. Flags default OFF: `PMUS_L5_HYBRID_SHADOW` (sports),
`PMUS_L5_HYBRID_SHADOW_BTC5M` (crypto/commodity).

| Exit criterion | Evidence |
|---|---|
| Payoff math (floors, max completion price) | `tests/test_l5_hybrid_shadow.py::test_hand_computed_lone_leg`, `test_cheap_ask_taker_chosen`; `tests/test_pmus_l5_completion_price.py` (issue #251 worked example) |
| Fees (pmus_fees, theta 0.0695, banker's rounding; no duplicate) | same tests (0.16 / 0.11 / 0.17 hand values); `test_compare_action_single_api` (merged `compare_action` uses `pmus_fees`) |
| Partial fills | `test_hand_computed_lone_leg` (partial_fill_qty), `test_partial_fill_then_cancel_and_settled`; compare_actions 0/0.5/1 fill states |
| Pending exposure / one leg only | `test_outstanding_order_worst_case_one_leg` (worst_one_leg = -12.00 hand value) |
| Rewards zero unless verified | `test_rewards_zero_unless_verified` |
| Adverse selection (learned vs allowance) | `test_learned_adverse_used_when_enough_fills` |
| Lock-and-grow / sell | `test_lock_and_grow_and_sell` (grow that would break a lock is never chosen) |
| Trigger coverage + debounce | `test_trigger_causes_and_debounce` (initial, price, book, game_state, reward start/end, inventory, forced fill, reconnect) |
| Rare events | `test_degraded_books_never_raise_and_hold` (halt / empty / one-sided), `test_partial_fill_then_cancel_and_settled`, replay fixture (halt, reconnect, game break, reward end, partial fill, pre-settlement) |
| Causal replay, ACTUAL vs HYPOTHETICAL_EXECUTABLE | `tests/test_l5_hybrid_replay.py` (no lookahead; hypothetical never added to ACTUAL) |
| Latency | `test_latency_budget` (p99 < 100 ms asserted; measured ~2 ms p50/p99 with 3 pending orders + grow); replay reports p50/p99/max and total loop overhead |
| No order / cancel path | `test_shadow_module_has_no_order_path` (AST: imports + calls), `test_sports_hook_has_no_order_path_ast_and_runtime` (AST + runtime with venue objects that raise on any access; engine state unchanged) |
| Risk gates / watchdog untouched | `git diff d35e58e91 -- src/pmus_sports_two_sided.py` is additive only (one flag, one method, three guarded call sites); full-suite failure IDs identical to base |
| Regression parity | full suite: base d35e58e91 27 failed / 8693 passed; this branch 26 failed / 8714 passed; failure IDs a subset of base (test_pmus_sports_fills_feed::test_it_is_served_beside_the_registry is flaky, passes in isolation on both) |

## Blockers / open items
- `src/l5_btc5m_runner.py` is not on this branch (it lives on `dev/l5-btc5m-*`).
  The API `l5_hybrid_shadow.btc5m_completion_shadow` is ready; the call-site in
  the runner has to be wired on the btc5m branch (one guarded call).
- This branch's sports engine is not the deployed release (d40c7ebc1); the hook
  must be cherry-picked onto the release branch before a live shadow run.
- No recorded tape replayed here (none in the repo); the replay ran on fixtures.
- Live 10–15 min shadow run needs deployment approval (not done here).
