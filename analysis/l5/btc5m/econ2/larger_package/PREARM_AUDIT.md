# Pre-arm audit: 49df6654 (BTC5m live lane)

Read-only audit, 2026-12-10. Audited SHA `49df6654dee94bfd9d4f94b68af338863537730b`
(`dev/l5-btc5m-deterioration-candidate`). Base for comparison: `6af51e8f`.
Nothing was deployed or armed, and no limit was changed. This audit is not an approval.

## 1. Full regression

`pytest -q -p no:cacheprovider` on 49df6654: **32 failed, 26202 passed, 34 skipped,
1 xfailed, 14 errors** (1286 s). The same 46 ids, run on a `6af51e8f` worktree, fail and
error **identically** (the lists were diffed and match).

Lane module set: the `COPY` list of `deploy/l5_btc5m_live/Dockerfile`. `src.l5_5m_fleet`
imports only `l5_origin` and `l5_series_registry`, and it spawns `src.l5_btc5m_runner`
subprocesses, so the runner's closure is the effective closure. The static closure also
names about 47 modules that are not copied. Those imports are guarded or lazy and are
outside the image. Note that the Dockerfile `CMD` is `src.l5_btc5m_runner`; the service start
command overrides it with `src.l5_5m_fleet`.

| Test ids | Module in lane image? | Cause | Bears on lane exec/acct/auth/safety? |
|---|---|---|---|
| `test_l5_late_favorite_call_path.py` x5 | yes (`l5_btc5m_execution`, `l5_late_favorite`) | **Stale fixture**: every order is refused `CAMPAIGN_LOSS_HALT:CAMPAIGN_LOSS_HALT_NOT_SET`. The campaign loss halt is now mandatory under a persistent envelope, and the fixture never sets it. The code fails closed, which is correct. | Touches execution/safety only in that the path refuses. Not a defect. |
| `test_l5_behaviour_probe.py::test_the_executor_does_not_import_the_probe_module` | yes | **Stale text check**: `l5_btc5m_execution.py:2071` names `l5_behaviour_probe` in a comment (from 6a930776, before base). There is no import. | No |
| `test_l5_btc5m_accumulation.py::test_arming_package_generator_validates_24_alternating_windows`, `test_l5_btc5m_accumulation_all_windows.py::test_approved_package_validates`, `test_l5_btc5m_postcampaign_20261209.py::test_cli_emits_max_windows_equal_to_approved_count` | offline package generator (not the runtime path) | **Stale test**: the generator exits 2 with `daily_headroom / DAY_REALIZED_NOT_SUPPLIED`. The tests do not supply the newly required realized-today input. | Authorization tooling only. The validator is stricter (fail-closed). Not a runtime defect. |
| `test_pmus_auth.py::test_the_signature_is_byte_identical_to_the_executors[...]` x4 | yes (`pmus_auth`, `pmus_q1_executor`) | **Order-dependent fixture**: they pass when run alone. In the suite, `mine == theirs` holds (signatures identical), and only the `fake_ed` spy count fails (`0 == 2`), because an earlier test leaves the signing primitive bound. | Authentication. The equality assertion passes, so this is a test-isolation defect, not a signing defect. |
| `test_pmus_status_live_handoff.py` x14 (ERROR) | yes (`pmus_ws_evidence_recorder`) | **Stale fixture**: `AttributeError: _LIVE_STATUS` (renamed). It fails at setup. | No; it exercises a status mirror, not order flow. |
| `test_l5_collector_image_closure.py`, `test_l5_live_runner_graft.py` (image closure) | no (other images) | Those images do not copy `src/l5_btc5m_settle_filter.py`. The BTC5m Dockerfile does. | No |
| `test_l5_pmus_live_image_closure.py`, `test_lane_a_probe_v0.py` x2, `test_r1_source_lineage.py` x2 | no (PMUS/R1 images) | Stale lineage/closure manifests | No |
| `test_gemini_*` x6, `test_chain_ca_fallback.py`, `test_l5_chain_validation.py`, `test_l5_shadow_controller_wiring.py` | no | Environment (git ancestry of a gemini branch, network TimeoutError text), stale analysis scans | No |
| `test_l5_wallet_ingestion_durability.py::test_default_prune_deletes_no_history_when_space_is_adequate` | no | **Environment-dependent**: the default prune floor is compared with the host's free disk. This host has 3.2 GB free (96% used), so it prunes 16 windows. | No |
| `test_window_forensics_stream.py::test_window_one_is_preserved_exactly_as_the_owner_named_it` | no | **Missing fixture data**: `data/l5_window_forensics` holds no window-1 capture | No |

**32nd failure.** No in-repo list of the earlier 31 exists, so the id could not be proven by
a diff. The earlier `BASELINE_TEST_FAILURES.md` "31" is a different, older L5-only set. The
best-supported candidate is `test_l5_wallet_ingestion_durability.py::test_default_prune_deletes_no_history_when_space_is_adequate`.
It is environment-dependent (host free disk, not wall-clock time), and its result varies
between hosts. It is outside the lane.

**No failure reveals a real defect in the lane's execution, accounting, authorization or
safety.** The lane-module failures are stale fixtures or test isolation. In each case the
code is failing closed, or the property under test (signature equality) still holds.

## 2. Consecutive-loss stop (diff 6af51e8f..49df6654 -- src)

| Requirement | Verdict | Evidence |
|---|---|---|
| State durable on disk | **Yes, by derivation**: the latch `_campaign_terminal` is in memory only. The inputs are durable: the ledger's `settled` rows, read by `settled_history()` (`src/l5_btc5m_execution.py:2931-2961`), and the owner halt document (env). | `:952`, `:2931` |
| Re-evaluated after restart from the settled ledger | **Yes**: checked on every step, even with no new decision. | `:4846-4864`; the verdict run logic is at `:1038-1054` |
| Cancels only our own orders, by exact id | **Yes**: `_campaign_terminal_unwind` iterates `live_orders()` (ledger-owned, `:2870`) and calls `_cancel(coid)`. It sends no order. | `:5163-5175`, `:5108` |
| Never auto-resumes | **Yes**: any qualifying run anywhere in the campaign counts (`:1043-1046`), so a later win cannot clear it. Nothing clears the latch. Only a new owner document can lift it. | `:4866-4873`, test below |
| Missing/unreadable ledger fails closed | **Partly**. *Unreadable*: `_ledger_ok=False` makes `settled_history()` return None, and the order path refuses `CAMPAIGN_HISTORY_UNREADABLE` (`:4253-4261`). Per the ledger contract nothing is submitted or cancelled (`:2644-2647`). That is closed, though it does not latch the terminal. *Missing*: `FileNotFoundError` is treated as a **fresh, empty ledger** (`:2668`), so the stop sees zero losses and does not fire. This is not fail-closed for the stop. It relies on the volume persisting the ledger and on the gross campaign-loss room (`venue_results` in the owner document still counts venue losses, `:1003-1019`). An unreadable or out-of-range stop config refuses `CAMPAIGN_LOSS_HALT_STOP_UNREADABLE` (`:995-997`). | |

**Test coverage of restart:** `tests/test_l5_btc5m_consecutive_loss_stop.py:125-147` writes
the losing rows with `_save_or_halt()` and calls `rig.restart()`, which builds a **new
`Btc5mExecutor` from the ledger file** (`tests/test_l5_btc5m_execution.py:215`). It asserts
that `_campaign_terminal is None` in memory and that the first step goes `CAMPAIGN_TERMINAL`
and cancels the resting ids. A second restart after a winning row asserts that nothing is
placed. This is a real new-object, persisted-state test, run within the same Python process.
No test covers the stop with a missing or unreadable ledger.

**Verdict:** the stop is sound for its stated contract. The one gap is that a *missing*
ledger reads as fresh. Before arming, the owner should confirm that the ledger path is on a
persistent volume.
