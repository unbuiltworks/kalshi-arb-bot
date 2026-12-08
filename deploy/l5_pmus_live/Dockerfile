# THE PRODUCTION PATH for the canonical L5 executor on Polymarket US BTC15m.
#
#   L5 realtime activity -> AUTHENTICATED PMUS BTC15m book (markets WS)
#     -> L5_NATIVE -> PMUS_TRANSLATION (both frozen at 030d8bf)
#     -> SAFETY_OVERLAY -> PmusTransport
#
# This is the process that places orders once armed, running identically
# before and after. It is NOT a shadow.
#
# PROVENANCE. The harness (runner, authenticated book) comes from the P39
# line; the execution core (l5_live_execution, l5_pmus_transport) is the
# canonical post-Probe-08 code. The two lines had diverged at c668665, and
# the deployed P39 image ran an execution core that predates every Probe
# 04-08 fix -- including the venue-order-price parser whose absence CRASHED
# Probe 08 the first time an order rested. That core is not deployed here.
#
# BASELINE, not a treatment. maker_treatment and maker_only are the wiring
# Probes 04-08 actually traded through. suppress_imbalance_increase is OFF:
# Probe 08's treatment was not established as an improvement, and the
# rejected Probe 09 prospective-inventory rule is absent from the image --
# no module reachable from the entrypoint imports it.
#
# STARTS DISARMED AND STAYS DISARMED WITHOUT THE OWNER. PmusTransport refuses
# every submit and cancel until BOTH (a) the full read-only preflight PASSED
# in this process for the current window's market, and (b) the owner's arm
# token is present and matches the session id (PMUS_Q1_LIVE=YES,
# PMUS_Q1_SESSION_ID, PMUS_Q1_ARM == PMUS_Q1_SESSION_ID). This image sets
# none of those. Each refused intent is recorded as NOT_ARMED.
#
# Kill switch: set L5_LIVE_HALT to any value -- deadman now, never arm.
#
# LIMITS (account protection only): $5 per market, $5 total exposure, 10
# shares max residual, 1 market, 8 live orders, $5 realized-loss halt.
#
# The COPY list below is the import closure walked from the entrypoint with
# ast, unioned with the P39 list so a lazily-imported module cannot be
# missing at runtime. tests/test_l5_live_runner_graft.py asserts it stays
# a superset of the closure.
#
# DEPLOYMENT ISOLATION (deploy/RAILWAY_ISOLATION.md): pin
#     RAILWAY_DOCKERFILE_PATH=/deploy/l5_pmus_live/Dockerfile
# on the service; the role is BAKED below and asserted at startup.
FROM python:3.11-slim

WORKDIR /app
RUN pip install --no-cache-dir "websockets>=12" "cryptography>=42"

COPY src/__init__.py src/__init__.py
# Reporting only: stamps every L5_LIVE_DECISION with whether it would OPEN
# new exposure or COMPLETE existing inventory. The runner imports it at
# module scope, so it has to be in the image -- without this line the
# entrypoint raises ImportError at boot, which is precisely what the
# image-closure tests caught.
# Lazily imported by Runner.maybe_book_completion; absent from the
# image it raises ModuleNotFoundError on the first tick with
# L5_BOOK_COMPLETION set.
COPY src/l5_book_completion.py src/l5_book_completion.py
# The paired-entry economics the opening pair ceiling consults. Imported
# at module level by l5_two_sided_probe, so its absence would be a boot
# ModuleNotFoundError rather than a degraded decision.
COPY src/l5_second_leg_economics.py src/l5_second_leg_economics.py
# Read-only per-window settlement observation, emitted by close_window.
COPY src/l5_settlement_observer.py src/l5_settlement_observer.py
COPY src/l5_completion_latency.py src/l5_completion_latency.py
COPY src/l5_roll_diagnostics.py src/l5_roll_diagnostics.py
# The bounded taker-completion authorization. The runner imports it
# UNCONDITIONALLY -- the policy is evaluated on every completion tick so the
# tape records what it would have authorized -- so its absence is an import
# error at boot, not a feature quietly missing.
COPY src/l5_taker_completion_policy.py src/l5_taker_completion_policy.py
# Evaluates that policy against the MODELLED two-sided shadow inventory, which
# is the only way to observe a completion policy while submission is
# structurally blocked: the live path reads real fills and there are none.
# Read-only, imported unconditionally by the runner.
COPY src/l5_shadow_completion.py src/l5_shadow_completion.py
COPY src/l5_decision_role.py src/l5_decision_role.py
COPY src/l5_execution_translations.py src/l5_execution_translations.py
COPY src/l5_faithful_translation.py src/l5_faithful_translation.py
COPY src/l5_live_execution.py src/l5_live_execution.py
# imported at module level by l5_live_execution (order/position origin)
COPY src/l5_origin.py src/l5_origin.py
# The shared arming boundary. The runner now imports it at module scope, so
# an image without it cannot boot -- the same incomplete-closure defect that
# bit the preflight and live-probe images. test_the_image_copies_every_module
# _the_entrypoint_can_reach caught this before it ever ran.
COPY src/l5_live_authorization.py src/l5_live_authorization.py
# the bounded-campaign approval layer the runner now reads on every arm
# attempt. Missing from the image, the runner fails to import.
COPY src/l5_campaign_approval.py src/l5_campaign_approval.py
COPY src/l5_campaign_budget.py src/l5_campaign_budget.py
COPY src/l5_portfolio_drawdown.py src/l5_portfolio_drawdown.py
COPY src/l5_manual_commitment.py src/l5_manual_commitment.py
COPY src/l5_campaign_baseline.py src/l5_campaign_baseline.py
COPY src/l5_window_accounting.py src/l5_window_accounting.py
COPY src/l5_book_evidence.py src/l5_book_evidence.py
# The effective-runtime-configuration verifier. Shipped because the
# only configuration that matters is the one the RUNNING process has,
# so it has to be runnable in here:
#   python3 -m src.l5_runtime_config_verify
# It reads config and prints a verdict. It imports no transport, has
# no order path, and cannot arm, submit or cancel -- asserted by
# test_nothing_in_the_verifier_can_submit_arm_or_reach_a_venue.
COPY src/l5_runtime_config_verify.py src/l5_runtime_config_verify.py
# the one-shot, read-only tape recovery diagnostic. Imported at module
# level by the runner, so a missing COPY is a boot failure, not a silent
# loss of a diagnostic -- which is the image-closure contract this
# Dockerfile exists to hold.
COPY src/l5_tape_recovery.py src/l5_tape_recovery.py
# The fill-horizon probe. Shipped for the SAME reason as the verifier above:
# the only arming state that matters is the one the RUNNING process has, and
# the flags that decide it cannot be read from outside without handling
# secrets. The entrypoint emits its unarmed preflight at boot, so the module
# has to be importable in here.
#   python3 -m src.pmus_fill_horizon_probe        (preflight only, places nothing)
# Stdlib only, no transport, no order path, and its own main() deliberately
# never calls run_one_window. Its envelope is module constants rather than
# environment variables, so this file is part of what bounds it. NOT ARMED:
# EXPECTED_AUTH_ID is a constant in the build and a human installs the
# matching flag, so neither half of the control comes from one party.
COPY src/pmus_fill_horizon_probe.py src/pmus_fill_horizon_probe.py
# Ed25519 owner-mandate VERIFICATION. Verification only: the private key is
# not in this repository, not in Railway and not in any environment the
# executor can read, and `MANDATE_PUBKEYS` ships EMPTY so nothing verifies
# until the owner commits a public half in a reviewed change.
#
# It is here because the verifier imports it and the runner now runs the
# verifier at boot -- without this COPY that import raises inside the
# container and the configuration check silently reports its own failure
# instead of the configuration. test_the_image_copies_every_module_the_
# entrypoint_can_reach caught exactly that.
COPY src/l5_mandate_signature.py src/l5_mandate_signature.py
# THE PROMOTION GATE, reached from `authorize_arming` step 9b whenever a
# signed mandate states promotion terms. Local import or not, the module has
# to EXIST in the image: without this COPY the gate raises ImportError inside
# the container at the exact moment it is supposed to decide whether a
# strategy has earned live capital, and a gate that cannot be evaluated is
# one more thing to get wrong on the money path.
COPY src/l5_promotion_gate.py src/l5_promotion_gate.py
COPY src/l5_queue_measurement.py src/l5_queue_measurement.py
COPY src/l5_defensive_completion.py src/l5_defensive_completion.py
COPY src/l5_inventory_decision.py src/l5_inventory_decision.py
COPY src/l5_two_sided_probe.py src/l5_two_sided_probe.py
# the hold-versus-complete decision engine, imported LAZILY by
# `maybe_unmatched_disposition`. A lazy import is still an import: without
# this line the runner's except branch would swallow the ImportError and
# the residual would go back to settling with no decision record at all --
# which is the exact silence the module exists to end.
COPY src/l5_unmatched_disposition.py src/l5_unmatched_disposition.py
COPY src/l5_entry_economics.py src/l5_entry_economics.py
# THE PORTFOLIO CONTROLLER'S DECISION MODULE. Pure: it imports nothing that
# can trade. The runner's recorded-only stage imports it lazily, and only
# records when the owner sets L5_PORTFOLIO_CONTROLLER=SHADOW.
COPY src/l5_portfolio_controller.py src/l5_portfolio_controller.py
# THE LIVE BTC REFERENCE: the venue's own settlement index and each market's
# own strike, read from the public gateway. Read-only, no credential, and
# inert unless the owner sets L5_BTC_REFERENCE=VENUE_INDEX.
COPY src/l5_btc_reference.py src/l5_btc_reference.py
# policy ceilings read by l5_two_sided_probe and the runner. Inert with
# L5_FIDELITY_MODE unset, but the IMPORT is unconditional, so the image
# must carry it or the entrypoint cannot start at all.
COPY src/l5_fidelity_mode.py src/l5_fidelity_mode.py
COPY src/l5_dual_quote.py src/l5_dual_quote.py
COPY src/l5_replenish.py src/l5_replenish.py
COPY src/l5_maker_fill_model.py src/l5_maker_fill_model.py
COPY src/l5_two_sided_shadow.py src/l5_two_sided_shadow.py
# Disarmed-shadow validation additions. This image COPYs an explicit file
# list, so a module missing here is an ImportError at runtime, which would
# leave the protection ABSENT while the operator believed it was on.
# l5_authoritative_ledger_repair is deliberately NOT here: nothing in the
# image imports it (the repair entries are declarative data in the runner),
# and the graft test correctly refuses a module outside the closure.
COPY src/l5_halt_gate.py src/l5_halt_gate.py
# The read-only ownership registry. The runner imports it at boot to publish,
# over GET, which venue order ids are its own -- without that the watchdog
# cannot tell our resting order from a manual one on this SHARED account and
# must refuse to cancel anything. Caught missing by
# test_the_image_copies_every_module_the_entrypoint_can_reach, which is the
# test that exists because an import the image lacks fails only in production.
COPY src/l5_order_registry_server.py src/l5_order_registry_server.py
COPY src/l5_live_validation_gates.py src/l5_live_validation_gates.py
COPY src/l5_order_body.py src/l5_order_body.py
COPY src/l5_pmus_auth_book.py src/l5_pmus_auth_book.py
# lazily imported by the runner behind L5_COST_BASIS_AUDIT=YES. A LAZY import
# is exactly what the closure test could not see: the module was missing from
# this image and the audit raised ImportError at 01:46:08Z while looking
# wired. It is read-only and writes nothing.
COPY src/l5_continuous_inventory.py src/l5_continuous_inventory.py
COPY src/l5_cost_basis_audit.py src/l5_cost_basis_audit.py
COPY src/l5_attest_ownership.py src/l5_attest_ownership.py
# Lazily imported by Runner.maybe_attest_venue_costs on EVERY tick. Its import
# is guarded (a failure keeps the $1 bound), so a missing COPY would not fail
# the boot -- it would silently leave every adopted leg at the bound. Named
# here so the image carries it.
COPY src/l5_venue_cost_attestation.py src/l5_venue_cost_attestation.py
COPY src/l5_venue_cost_diagnostic.py src/l5_venue_cost_diagnostic.py
COPY src/l5_equity_baseline.py src/l5_equity_baseline.py
COPY src/l5_equity_feed.py src/l5_equity_feed.py
COPY src/l5_venue_superset_correction.py src/l5_venue_superset_correction.py
# Lazily imported by Runner.maybe_report_venue_basis / venue_basis_lines
# (guarded). Report only; OFF unless L5_VENUE_BASIS=REPORT.
COPY src/l5_venue_basis.py src/l5_venue_basis.py
COPY src/l5_venue_basis_report.py src/l5_venue_basis_report.py
# Lazily imported by account_journal_step / account_journal_lines; OFF unless
# L5_ACCOUNT_JOURNAL=PUBLISH
COPY src/l5_account_snapshot.py src/l5_account_snapshot.py
COPY src/l5_account_journal.py src/l5_account_journal.py
COPY src/l5_venue_authoritative.py src/l5_venue_authoritative.py
COPY src/l5_venue_authoritative_publish.py src/l5_venue_authoritative_publish.py
COPY src/l5_lane_allocation.py src/l5_lane_allocation.py
COPY src/l5_venue_reconciliation_register.json src/l5_venue_reconciliation_register.json
COPY config/venue_superset_manifest_20261120.json config/venue_superset_manifest_20261120.json
# The blocked-arm switch gate, called from the HEARTBEAT when
# L5_ARM_SWITCH_PROBE is on. Its import is guarded, so a missing COPY
# would NOT fail the boot -- it would report PROBE_FAILED:
# ModuleNotFoundError at the exact moment an operator is deciding
# whether a restart is safe. Named here so that cannot happen.
COPY src/l5_arm_switch_gate.py src/l5_arm_switch_gate.py
COPY src/l5_depth_comparison.py src/l5_depth_comparison.py
# the bounded cancellation-mechanism leg. Imported EAGERLY by the
# runner, so leaving it out of this list crashloops the executor on
# boot rather than failing later -- and the closure test that exists
# to catch exactly that is already red on unrelated config files, so
# it could not have caught it. The mode is off unless
# L5_CANCEL_MECHANISM=YES, so shipping it changes nothing by itself.
COPY src/l5_cancel_mechanism.py src/l5_cancel_mechanism.py
# The INDEPENDENT inventory-driven shadow decision source, imported eagerly
# by the runner. It holds no transport and defines no order path, so shipping
# it cannot place an order; leaving it out would crashloop the executor on
# boot, which is why it is listed rather than left to the closure test.
# The shared intent-level safety boundary (Phase B). Imported eagerly by
# the runner, so the image needs it to boot at all.
#
# IT CHANGES THE MONEY PATH. `Runner.handle`'s three refusals -- window,
# sell scope, operator halt -- are now DECIDED by this module instead of
# inline, in the same order and with the same layer and reason strings
# (tests/test_l5_intent_gate.py pins both). Shipping it is therefore a
# money-path promotion and needs its own approval, separate from any
# shadow-only deployment. It adds no capability: a controller-generated
# intent is refused at EXECUTOR_BOUNDARY and is never given an L5 row.
COPY src/l5_intent_gate.py src/l5_intent_gate.py
# Order-ID-linked calibration capture. Observational: holds no transport,
# no credentials and no executor, and cannot submit, cancel or amend.
COPY src/l5_fill_calibration.py src/l5_fill_calibration.py
COPY src/l5_shadow_controller.py src/l5_shadow_controller.py
COPY src/l5_pmus_live_runner.py src/l5_pmus_live_runner.py
COPY src/l5_pmus_realtime_observer.py src/l5_pmus_realtime_observer.py
COPY src/l5_pmus_transport.py src/l5_pmus_transport.py
COPY src/l5_preview_gate.py src/l5_preview_gate.py
COPY src/l5_shadow_scoring.py src/l5_shadow_scoring.py
COPY src/l5_venue_adapter.py src/l5_venue_adapter.py
# imported at module load by the entrypoint, so its absence is not a
# degraded feature -- the container cannot start at all. The image-closure
# test caught exactly that, as it did for l5_promotion_gate and
# l5_window_retention before it.
COPY src/l5_wake_signal.py src/l5_wake_signal.py
COPY src/l5_missed_pair_blocker.py src/l5_missed_pair_blocker.py
# imported by l5_intent_gate's PAYOFF_TWO_OUTCOME gate. Added WITH the
# import, not before it: the closure test requires the image to be exactly
# the import closure, in both directions.
COPY src/l5_portfolio_payoff.py src/l5_portfolio_payoff.py
COPY src/pmus_auth.py src/pmus_auth.py
COPY src/pmus_fees.py src/pmus_fees.py
COPY src/pmus_interaction_classifier.py src/pmus_interaction_classifier.py
COPY src/pmus_l5_action_shadow.py src/pmus_l5_action_shadow.py
COPY src/pmus_l5_fidelity_live.py src/pmus_l5_fidelity_live.py
COPY src/pmus_l5_multi_shadow.py src/pmus_l5_multi_shadow.py
COPY src/pmus_l5_persistence_v2.py src/pmus_l5_persistence_v2.py
COPY src/pmus_priority_queue.py src/pmus_priority_queue.py
COPY src/pmus_q1_executor.py src/pmus_q1_executor.py
COPY src/pmus_sports_collector.py src/pmus_sports_collector.py
COPY src/pmus_sports_l5_decision.py src/pmus_sports_l5_decision.py
COPY src/pmus_status_report.py src/pmus_status_report.py
COPY src/pmus_ws_evidence_recorder.py src/pmus_ws_evidence_recorder.py
COPY src/polymarket_l5/__init__.py src/polymarket_l5/__init__.py
COPY src/polymarket_l5/action_model.py src/polymarket_l5/action_model.py
COPY src/polymarket_l5/action_model_v2.py src/polymarket_l5/action_model_v2.py
COPY src/polymarket_l5/config.py src/polymarket_l5/config.py
COPY src/polymarket_l5/transfer_backtest.py src/polymarket_l5/transfer_backtest.py

# The cost-basis apply reads its inspected batch manifest from this path.
# Without it the apply aborts BATCH_MANIFEST_MISSING (safe, but it writes
# nothing). This image COPYs per file, so the manifest must be named.
# THE FROZEN v2 ACTION MODEL, which the shadow controller loads at
# construction. A DATA dependency the ast closure test cannot see: without
# this file `load_v2` raises, the controller self-disables with
# L5_SHADOW_DISABLED, and the service would look healthy while emitting no
# decisions at all -- the whole deliverable, absent and quiet.
COPY analysis/l5/l5_action_model_v2.json analysis/l5/l5_action_model_v2.json

COPY config/cost_basis_batch_manifest_20261016.json config/cost_basis_batch_manifest_20261016.json
COPY config/cost_basis_batch_manifest_20261016b.json config/cost_basis_batch_manifest_20261016b.json
COPY config/cost_basis_batch_manifest_20261016c.json config/cost_basis_batch_manifest_20261016c.json
COPY config/cost_basis_batch_manifest_20261016d.json config/cost_basis_batch_manifest_20261016d.json
COPY config/cost_basis_batch_manifest_20261112_manual1915z.json config/cost_basis_batch_manifest_20261112_manual1915z.json

ENV PMUS_SERVICE_ROLE=l5-pmus-live \
    L5_LIVE_ROOT=/state/l5-live \
    PYTHONUNBUFFERED=1

CMD ["python3", "-m", "src.l5_pmus_live_runner"]
