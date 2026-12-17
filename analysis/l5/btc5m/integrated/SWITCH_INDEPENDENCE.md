# BTC5m integrated RC: switch independence and the "patient parity + safety" configuration

Status: offline analysis, 2026-12-17. Source: code on `dev/l5-btc5m-integrated-rc`
(base `066f5de88`, currently live on the BTC5m lane, plus the default-off commit that
adds `L5_BTC5M_FB_REFRESH_AFTER_CANCEL`). Patient reference = release `c7559a12`
running `go26/PATIENT_1910/lane_vars.json` (campaign 1910z). Integrated =
`066f5de88` running `go26/RC2_2330/lane_vars.json` (campaign 2330z).
Nothing here is approval for any deployment, arming or limit change.

Owner direction (2026-12-17): patient (c7559a12 behaviour) is the primary scaling
configuration; no further integrated execution development.

## 1. Switches that differ between the two lane configurations

Campaign/approval/expiry/allow-list values also differ (they are per-campaign
artefacts, not behaviour switches) and are left out. `L5_BTC5M_SIMUL_OPEN` is
`""` in the patient config, which reads as OFF (same as unset).

| Switch | Patient | Integrated | What it changes (from code) | Class | Depends on | Off independently? |
|---|---|---|---|---|---|---|
| `L5_BTC5M_EVENT_LOOP` | unset | ON | Runner wakes on book/order hints and cancel-pending instead of the fixed step cadence (min interval 1.0 s). Changes WHEN decisions run: opening timing, recovery timing, repricing cadence. | Execution timing | none | Yes |
| `L5_BTC5M_PRIVATE_ORDER_STREAM` | unset | ON | Authenticated private order stream; owned order events become own-fill-wake hints. | Execution timing (via hints) | Requires `OWN_FILL_WAKE=ON`, else the stream is not started (`order_stream.mode`) | Yes |
| `L5_BTC5M_OWN_FILL_WAKE` | unset | ON | Early step after an own fill/print/order hint (bounded, repayable). Changes recovery/reaction timing. | Execution timing | none (stream depends on it) | Yes, but turn the stream off with it (stream alone = OFF anyway) |
| `L5_BTC5M_SIMUL_OPEN` | "" (off) | ON | Opening legs sent concurrently rather than sequentially. Opening timing/concurrency. | Execution | none | Yes |
| `L5_BTC5M_PREPARED_PREFLIGHT` | unset | ON | Builds N+1's transport and runs its preflight during window N's tail; N+1 may reuse a PASSED preflight (<= 10 s old). Earlier first opening. Arm, readiness and every per-step gate still run fresh. | Execution timing (opening start) | none (`PREOPEN_ARMING=ON` implies it) | Yes |
| `L5_PMUS_HTTP_KEEPALIVE` | unset | ON | Persistent HTTPS connections for venue requests (incl. order POST if used within 2 s) and the public book GET. Latency only; no decision logic. A connection-reuse failure path differs from plain urllib. | Transport | none | Yes |
| `L5_BTC5M_OPEN_PATIENT_WAIT_S` | unset | 30 | Taker recovery waits max(fb_wait, 30 s) after the first opening fill; the missing maker leg is not repriced upward during the wait; disables M's rapid recovery. | Execution (recovery) | none | Yes |
| `L5_BTC5M_OPEN_MOVE_FROM_FILL` | unset | ON | Recovery move trigger measured from the missing side's bid at first fill (not from our resting / pre-open bid). Disables rapid recovery. | Execution (recovery trigger) | none | Yes |
| `L5_BTC5M_FB_FAST_CANCEL_CONFIRM` | unset | ON | One extra exact-id read of the light-leg cancel; on confirmed terminal the recovery re-enters and can cross in the SAME step. This is the path that sent the 23:30Z taker 3.55 s after its book read. | Execution (recovery/cancel) | none | Yes |
| `L5_BTC5M_OPEN_ATTRIBUTION` | unset | ON | `open_attr` on the STEP record. Log only. | Measurement | none | Yes |
| `L5_BTC5M_BOUNDARY_STOP` | unset | ON | Stop-after-window via SIGTERM / stop file / authenticated watchdog stop request; ARMED -> MONITOR between windows; exact-id cancel sweep; venue-reconciled STOPPED_CLEAN. Can only reduce activity. | Safety | none | Yes (but keep ON) |
| `L5_BTC5M_ACCUM_SPLIT_LOG` | unset | ON | `accum_split` on the settlement record. Log only. | Measurement | none | Yes |
| `L5_BTC5M_KEEP_VALID_RESTING` | unset | 3 | Keeps a resting order within 3 ticks instead of cancel/replace (executor set step) and suppresses the engine's propose/withdraw of an unfilled completion/opening leg. Changes queue position, cancel count and fill odds. | Execution (accumulation & opening legs) | none | Yes |
| `L5_BTC5M_WW_PAYOFF_SLOTS` | unset | MEASURE | MEASURE: decision is the switch-off one; would-be result written to the trace (rate-limited, self-disables if slower than 0.25 s). | Measurement (compute on the trading path) | none | Yes |
| `L5_BTC5M_WW_FILL_REASSESS` | unset | MEASURE | MEASURE: decision unchanged; records when the rule would have re-entered. | Measurement | none | Yes |
| `L5_BTC5M_FB_REFRESH_AFTER_CANCEL` (new) | unset | unset | After a confirmed light-leg cancel (in-step or fast-confirm re-entry): re-read the book, re-derive the gap, re-check deadline/residual, re-price through the unchanged `plan_light` caps, check book age <= 3.0 s right before `_place`; else no send, `REFRESH_REFUSED:<why>`. | Execution (recovery), correction | Runner wiring (in this commit); meaningful only where a cancel precedes the cross | Yes; stays OFF pending review |

None of the execution switches is required for safety: each one only changes timing,
pricing trigger or order maintenance; every cap, loss allowance, reservation and
cutoff check is unchanged with any of them off.

## 2. Recommended "patient parity + safety" set (on the integrated code)

All trading-behaviour switches absent from c7559a12 OFF (unset; do not set to
any other spelling), safety and log-only ON:

```
# trading behaviour: OFF (unset)
L5_BTC5M_EVENT_LOOP                 (unset)
L5_BTC5M_PRIVATE_ORDER_STREAM       (unset)
L5_BTC5M_OWN_FILL_WAKE              (unset)
L5_BTC5M_SIMUL_OPEN                 (unset)
L5_BTC5M_PREPARED_PREFLIGHT         (unset)
L5_PMUS_HTTP_KEEPALIVE              (unset)
L5_BTC5M_OPEN_PATIENT_WAIT_S        (unset)
L5_BTC5M_OPEN_MOVE_FROM_FILL        (unset)
L5_BTC5M_FB_FAST_CANCEL_CONFIRM     (unset)
L5_BTC5M_KEEP_VALID_RESTING         (unset)
L5_BTC5M_WW_PAYOFF_SLOTS            (unset)   # MEASURE mode off as well
L5_BTC5M_WW_FILL_REASSESS           (unset)   # MEASURE mode off as well
L5_BTC5M_FB_REFRESH_AFTER_CANCEL    (unset)
# safety: ON
L5_BTC5M_BOUNDARY_STOP=ON
# measurement only: ON
L5_BTC5M_OPEN_ATTRIBUTION=ON
L5_BTC5M_ACCUM_SPLIT_LOG=ON
```

All other variables (limits, $2.00 campaign loss, $0.08 taker allowance,
single taker attempt, cap 1.15, envelope, approvals) exactly as in the patient
1910z config, re-issued per campaign. With these settings the patient execution
behaviour of c7559a12 is preserved EXCEPT for the non-gated differences in
section 3 (none of which, on the evidence below, changes an order decision in a
normal window; the stop-related ones change behaviour only when a stop exists).

Note: the WW_* MEASURE modes are measurement-only by design, but they run extra
computation on the trading path; they are switched off here per owner direction.
OPEN_ATTRIBUTION and ACCUM_SPLIT_LOG write log keys only.

## 3. Code differences c7559a12..066f5de88 in `src/` that are NOT switch-gated

From `git diff c7559a12..066f5de88 -- src` (15 files, +3949/-90), reviewed hunk by
hunk at file level. Changes behind any switch above (or other default-off
switches such as OPEN_STALE_FRESH_RETRY, LATENCY detail, opening gates) are
omitted.

| # | Where | Change | Changes trading with all switches off? |
|---|---|---|---|
| 1 | `l5_5m_fleet.py` (066f5de88) | pid 1 forwards SIGTERM/SIGINT and WAITS for children up to `L5_5M_FLEET_DRAIN_S` (default 400 s) instead of exiting at once; kills survivors at the budget. | No order decision. Changes shutdown: children now get to finish their window/stop path. Intended safety fix. Risk: a child that hangs keeps the container up to 400 s. |
| 2 | `l5_btc5m_boundary_stop.requested()` + `l5_btc5m_stop_request` (stored stop) | With BOUNDARY_STOP unset, still checks ONCE per process for a durable stop record on the lane volume; a stored, unresumed (or unreadable) stop is IN FORCE. | **Yes, when a stop record exists**: the executor's submission gate refuses new markets (`BSTOP.REASON`), the session refuses to wait/arm/open, and the window loop breaks for an unopened market. No file -> identical. Fail-closed by design (owner decision 2026-12-16). |
| 3 | Runner: `_stop_not_started`, window loop break, `boundary_stop_step` | Reached only when `BSTOP.requested()` is not None (see #2). | Same as #2 (reduce-only). |
| 4 | `l5_btc5m_stop_reconcile` / STOPPED_CLEAN | STOPPED_CLEAN requires venue-reconciled evidence; otherwise latch HALTED. | Only on the stop path; can only latch/stop. |
| 5 | `l5_pmus_transport.RateLimiter` | Thread lock + read gate around token accounting (needed once the prepared-preflight thread shares it). | Logic equivalent single-threaded; same token math and backoff. Low risk; tiny overhead. |
| 6 | `l5_pmus_auth_book.snapshot` | Adds liveness keys (`connected`, `conn_age_s`, `slug_frame_age_s`, `book_change_age_s`, `gap_suspected`). | No: only read by the opening spread gate (off). Small extra CPU per snapshot. |
| 7 | `l5_btc5m_execution.ww_open_taker_cfg` | Integer env parse now also requires `raw.isascii()`. | Only for non-ASCII digit spellings (which were accepted before). No effect on ASCII configs. |
| 8 | Executor `step()` per-step resets (`_open_gate=None`, `_oa_on`), `_step_book` usage | Bookkeeping attributes. | No. |
| 9 | Winwin set step: hit matching adds `not (w.get("payoff_slot") and ...)` | `payoff_slot` is only set by the live PAYOFF_SLOTS ladder (not by MEASURE, not when unset). | No (effectively gated). |
| 10 | Runner `public_book` GET tries `pmus_auth.keepalive_request` first | Returns None unless `L5_PMUS_HTTP_KEEPALIVE=ON`, then the original urllib path runs. | No (gated inside). Not independently re-verified on a live proxy. |
| 11 | Runner STEP line: `open_candidate_step_fields(rep)` | Keys present only if the executor wrote them (switches). | No (log only). |
| 12 | `prepare_window`/`take_prepared` locking, backoff, max attempts | Only used when prepared preflight / preopen arming are on. | No. |

Plainly: with every switch off, the integrated code is expected to make the same
order decisions as c7559a12 in a normal window. It differs (a) in shutdown
(fleet drain, #1) and (b) whenever a durable stop record exists on the lane
volume (#2-#4), where it refuses new markets even with BOUNDARY_STOP unset.
Both are reduce-only.

## 4. Uncertainty

- This review is code reading plus the existing parity tests (the golden
  "switch-unset" fixtures in `tests/test_l5_btc5m_open_candidate.py` /
  `test_l5_btc5m_completion_payoff.py`, which pin the order sequence of the
  integrated code with switches unset). No test here runs c7559a12 and
  066f5de88 side by side; parity to c7559a12 is inferred from those goldens
  (recorded at `a6ab5825`) and the diff review, not measured.
- The runner diff was reviewed at hunk level; a subtle ungated change inside
  a long gated hunk could have been missed. A mechanical check (run the
  c7559a12 simulator fixtures on HEAD with the section-2 env) is the
  recommended confirmation before any approval package.
- Live latency effects of the transport lock (#5) are unmeasured.
- The new `FB_REFRESH_AFTER_CANCEL` adds one public GET + authenticated
  snapshot after the cancel; its own latency is unmeasured live. Its at-send
  age for the step's own book counts from step start (understates by the
  runner's read-to-step time).
