# L5 BTC5m campaign transition runbook (successor campaigns)

Merged runbook. The mandatory deploy order and latch-clearing procedure
below are carried over verbatim from
`analysis/l5/btc5m/deploy_sequencing/RUNBOOK.md` (at e8fe8226). The
successor tooling section is new.

No step here authorizes trading. Arming needs the owner's explicit approval,
in their own words, for the exact commit SHA (CLAUDE.md, "Authority").

## Successor package: `scripts/l5_btc5m_successor.py`

**Why.** Transitions kept missing start times: the package, the merge over
the previous variable set, the watchdog expiry and the deploy order were
assembled by hand under time pressure. The script does the offline part in
one deterministic step and computes the deadlines.

It reuses the existing generator (`scripts/l5_btc5m_arming_package.py`
`build` / `validate` / `daily_headroom_failures` / `window_count_failures`).
It is not a controller or a service; it reads no environment variable and
sets nothing.

```
python scripts/l5_btc5m_successor.py \
  --predecessor prev_vars.json        # the predecessor's FULL lane variable set (JSON object)
  --previous-expiry 2026-12-11T23:10Z # explicit; must equal the predecessor's L5_BTC5M_HARD_EXPIRY_UTC
  --t0 2026-12-11T23:20Z --campaign-id btc5m-integ24-20261211-2320z \
  --issued 2026-12-11T22:55Z          # explicit, so a rerun is byte-identical
  --day-realized-usd -0.50            # publisher day_realized.utc_day_realized_usd
  [--windows 12|24] [--allow-change KEY ...]
  [--lane-build-s 300 --watchdog-build-s 240 --stage-s 120 --post-expiry-s 60]
```

Every limit (campaign/window loss, exposure, daily ceiling, unmatched,
order/submission/replace budgets, consecutive-loss stop, hybrid, dynamic
accumulation, adaptive completion, recorder gate, deployment) is taken from
the predecessor's documents and variables; nothing is re-typed.

Output (JSON on stdout; exit 0 ok, 2 validation failure, refusal message
otherwise):

1. `successor_lane_variables`: the predecessor's full set with the
   generator's variables merged over it, **disarmed** (the arming keys are
   removed). Non-generator vars (SEG_SIZING*, MAKER_EXEC, DYN_SIZE,
   DYN_OPEN*, FALLING_SELECT, ACCOUNT_MAX_EXPOSURE, CAMPAIGN, ACCUMULATION,
   ...) carry over unchanged.
2. `arming_delta`: `L5_BTC5M_LIVE=ARMED_BY_OWNER`, `L5_SHADOW_ONLY=0`,
   `L5_PERSISTENT_LATCH_RESET=""`. Set only at step 4, under owner approval.
3. `watchdog_delta`: `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC` equal to the lane's
   `L5_BTC5M_HARD_EXPIRY_UTC`.
4. `diff_vs_predecessor`: only the four campaign documents, the
   accumulation doc sha and the three expiry variables may change; inside
   the documents only nonces, campaign id, issued/started/expiry/start
   times and window/market lists. Any other difference (every limit field
   must be byte-identical) **refuses** unless named with `--allow-change KEY`
   (or `DOC_KEY.field`); allowed changes are printed to stderr and listed in
   `allowed_by_flag`.
5. `checklist`: the steps below with latest-safe UTC times, computed
   backwards from T0, plus `earliest_feasible_t0_utc`.

Refusals: T0 not after `--previous-expiry`; `--previous-expiry` differs from
the predecessor's hard expiry; issued after (or equal to) T0; windows not 12
or 24; the same campaign id; no room between previous expiry and T0 for the
watchdog and lane redeploys (the message names the earliest feasible T0); a
nonce equal to any predecessor nonce; any unexplained diff.

Nonces are derived from (campaign id, T0, issued), so after a crash the
same command reprints the same package; a new campaign id, T0 or issued time
gives fresh nonces. The campaign-loss halt's `started_utc` equals `issued`.

### Timeline (defaults)

| step | latest-safe | action |
|---|---|---|
| 1 | T0 - lane - watchdog - stage (T0-11m) | stage lane vars + watchdog delta, skipDeploys |
| 2 | T0 - lane - watchdog (T0-9m); earliest previous expiry + 60s | redeploy watchdog alone |
| 3 | T0 - lane (T0-5m) | verify fresh L5_WATCHDOG_SWEEP: halt null, expected btc5m_hard_expiry, open_orders 0, registries OK |
| 4 | T0 - lane (T0-5m) | set arming delta (skipDeploys), redeploy lane alone |
| 5 | T0 | verify STORED_STATE, PREARM_WATCHDOG ARM_OK, ARM nonce, PLAN, EFFECTIVE_CONFIG, START preflight PASSED |

The watchdog is never redeployed while the predecessor is armed (step 2
starts after its expiry), so with default margins a back-to-back successor
starts no earlier than previous expiry + 10 minutes (e.g. 23:10Z -> 23:20Z).

### Pre-approved successor chain (`--chain`, default OFF)

Removes the redeploys between two campaigns **when both are owner-approved
before the predecessor is deployed armed**. Gap: one window (T0 = previous
expiry + 5 min). Not usable for a successor decided after the predecessor
arms; that case keeps the timeline above (~10 min with default margins).

Mechanism:
- Lane: `L5_BTC5M_CHAIN_SUCCESSOR=ON` and `L5_BTC5M_SUCCESSOR_CAMPAIGN`
  (JSON of the successor's envelope, approval, probe, loss halt, doc sha and
  deadlines only) are staged with the predecessor. Only on the clean
  `CAMPAIGN_ENDED` path (after the predecessor's hard expiry, MONITOR
  written, and the predecessor armed in this same boot) the runner
  `execve`s itself with the successor documents. The new image runs the
  unchanged boot: STORED_STATE, PREARM_WATCHDOG, PREARM_HEADROOM,
  `enter_armed`. One link only; a crash/restart never hands over.
- Watchdog: `L5_WATCHDOG_BTC5M_SUCCESSOR={"start_utc":T0,"hard_expiry_utc":E2}`
  next to the predecessor's `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC=E1`. E1 is
  enforced on every order until T0 and on every order created before T0
  afterwards; E2 on everything from E2. Unreadable: ignored (E1 governs).
- Successor loss halt: `started_utc = issued_utc = T0`, so predecessor
  windows settled before T0 never count against it.

Limits that still bind: the approval cap (`MAX_CAMPAIGN_S` = 4 h from
`issued_utc` to hard expiry) means 24+24 windows cannot be chained (the
successor would have to be issued after the predecessor arms); 12+24,
24+12 and 12+12 fit. The tool refuses otherwise. A ceiling-allowance
document naming the predecessor's campaign id makes the successor refuse.
Run the tool with `--chain`; follow `checklist` in its output.

## Deploy sequencing (from deploy_sequencing/RUNBOOK.md)

**Why this exists.** On 2026-12-11 at 18:09Z the BTC5m lane (`src/l5_btc5m_runner.py`, release `a6c3a24e`) and the halt watchdog (`scripts/l5_halt_watchdog.py`) were redeployed at the same moment. The lane booted and armed. It then read the watchdog's shared halt record while the watchdog was restarting, got `HALT:halt_state_unavailable`, and durably latched (`src/l5_persistent_mode.py`). A campaign was lost. The latch was the correct safety response and has not been weakened.

**Code guard (branch `dev/l5-btc5m-deploy-sequencing`).** Before the arming ceremony, the lane now requires the watchdog halt record to be readable, clear and fresh. It retries for up to `L5_BTC5M_PREARM_WATCHDOG_WAIT_S` seconds (default 120, capped at 600).
- If the record never becomes readable, clear and fresh, the lane logs `L5_BTC5M_PREARM_WATCHDOG` with verdict `REFUSE` and `L5_BTC5M_NOT_ARMED` with reason `PREARM_WATCHDOG_NOT_READY:*`. It exits **without writing any state**. That is a refusal, not a latch, so the next manual deploy can arm.
- An asserted halt is not waited out. It takes the existing path and latches as before.
- Once the lane is armed, an unreadable halt latches exactly as before.
- Nothing relaunches the lane automatically.

The guard is a backstop. The order below is still mandatory.


## Mandatory order

1. **Set variables first, without deploying.** Stage every variable change on the watchdog and on the lane with *skipDeploys*, so that no variable change triggers a restart by itself. Never let both services restart from one variable save.
2. **Redeploy the watchdog only.** Do not touch the lane.
3. **Verify the watchdog** in its logs. You need at least one `L5_WATCHDOG_SWEEP` whose timestamp is after the watchdog redeploy, with:
   - `halt` null (no halt asserted);
   - `btc5m_hard_expiry` present, with the expected expiry for the campaign being armed.

   If the sweep is missing, `halt` is non-null, or the expiry is unexpected, **stop**. Do not redeploy the lane.
4. **Only then redeploy the lane.**
5. **Verify the lane** in its logs:
   - `L5_BTC5M_STORED_STATE` shows not latched;
   - `L5_BTC5M_PREARM_WATCHDOG` shows verdict `ARM_OK`;
   - `L5_BTC5M_ARM` shows ok;
   - `L5_BTC5M_PERSISTENT_START` appears.

   If the result is `REFUSE`, go back to step 3. If the result is `NOT_ARMED` for any other reason, investigate it; do not retry blindly.

Never redeploy the watchdog while the lane is armed unless you accept that the lane may latch. An unreadable halt after arming latches by design.

## Clearing a lane latch (HALTED / STOPPED)

A restart, an envelope or an approval never clears a latch. Only an owner reset document clears it, and only to MONITOR. Clearing it takes two restarts.

1. **Read why the latch was set.** Take `L5_BTC5M_STORED_STATE` from the lane log, including `why` and `latch_sha256`. Resolve the cause first.
2. **Confirm the watchdog is healthy**, as in step 3 above. A reset is refused unless the watchdog halt is readable and clear.
3. **Restart 1: clear to MONITOR.** Set `L5_PERSISTENT_LATCH_RESET` to an owner reset document. It is JSON with exactly these fields:
   - `approved`;
   - `action` = `CLEAR_LATCH_TO_MONITOR`;
   - `latch_sha256`, the value from step 1;
   - `latch_state` (`HALTED` or `STOPPED`);
   - `reason`;
   - `issued_utc` and `expires_utc`, at most 1 h apart;
   - a fresh `nonce`;
   - `acknowledgement`, the exact text of `RESET_ACKNOWLEDGEMENT` in `src/l5_persistent_mode.py`.

   Also make sure the lane cannot submit: **unset `L5_BTC5M_LIVE`** and **set `L5_SHADOW_ONLY=1`**. Stage these with skipDeploys, then redeploy the lane. Verify that `L5_BTC5M_LATCH_RESET` shows cleared and that `L5_BTC5M_STORED_STATE` shows `MONITOR`. Every refusal leaves the latch exactly as it was; the reason is in the log.
4. **Restart 2: arm.** Remove `L5_PERSISTENT_LATCH_RESET`. A nonce is single-use, so reusing the document is refused. Restore `L5_BTC5M_LIVE`, remove `L5_SHADOW_ONLY`, and confirm the campaign approval and envelope. Arm only with the owner's approval for the exact SHA. Then follow the mandatory order above: verify the watchdog sweep, redeploy the lane, and verify ARM and START.
