# Sports Win-Win shadow: approval package

Service `pmus-spring-l5-probe` (`d84d9a68-2e5b-4f74-9694-5f422417c74f`),
production environment `f3642d27-26dc-4e21-9170-bc76290c076f`.

**Not deployed, not armed, not approved.** Deployment needs the owner's own
words for the exact SHA below (CLAUDE.md "Authority"). This package changes
no capital, loss, risk, size, cap, arming or lock setting.

## 1. Exact SHA

- Approval target: the commit on `dev/l5-sports-shadow-hook` that adds this
  file (its SHA is reported with the package on issue #251).
- Its runtime code is byte-identical to `78a8e3465012442c53b00f97e6f8723bf2ec4ca2`
  (RC1 `35ce335e` + tests + plan). Commits after it add only
  `tests/test_sports_shadow_flags_audit.py`, the offline report tool
  `tools/sports_shadow_slate_report.py` with its test, and documentation;
  `tools/` and `tests/` are not copied by the Dockerfile and not in the
  watch pattern. **The runtime code SHA under approval is unchanged:
  `78a8e346`.** Check:
  `git diff --stat 78a8e346 <SHA> -- src deploy/pmus_spring_l5` prints nothing.
- Currently deployed (read-only check, 2026-12-09): Railway deployment
  `e883475f-2c4a-41ba-b564-30bd1bc982b2`, status SUCCESS, commit
  `a6d32227b6818306e240a0ccc66da95614711d7c`, branch `dev/l5-venue-auth-sports`.
  `a6d32227` is an ancestor of the candidate.

## 2. Flags

| Variable | Set to | Kind | Current state on the service |
|---|---|---|---|
| `PMUS_L5_HYBRID_SHADOW` | `1` (leave as is) | log only | name present; production logs of e883475f show `L5_HYBRID_SHADOW` records (e.g. 2026-12-09T00:35Z), so it is **already on** on a6d32227 |
| `PMUS_SPORTS_WINWIN_CONTROLLER` | `1` | log only | not present |
| `SPORTS_WINWIN_SHADOW` | `1` | log only | not present |

Exact settings to add (and nothing else):

```
PMUS_SPORTS_WINWIN_CONTROLLER=1
SPORTS_WINWIN_SHADOW=1
```

Accepted values, from the code: `PMUS_SPORTS_WINWIN_CONTROLLER` is read as
`os.environ.get(...) == "1"` (src/pmus_sports_two_sided.py `_hybrid_shadow`;
also `l5_sports_winwin_controller.FLAG`); `SPORTS_WINWIN_SHADOW` as
`env.get(ENV, "") == "1"` (src/sports_winwin_shadow.py `on()`). Only the
string `1` turns either on: `true`, `on`, ` 1` or `1 ` are OFF.
`PMUS_L5_HYBRID_SHADOW` accepts `1`/`true`/`on` (stripped, any case); its
NAME is set on the service (describe-service 2026-12-09) and 21
`L5_HYBRID_SHADOW` records were logged by deployment e883475f between
2026-12-09T00:50Z and 00:58Z (slug `aec-nhl-edm-min-2026-12-08`), so it is
on. Its value was not read. `PMUS_SPORTS_WINWIN_CONTROLLER` does nothing
unless `PMUS_L5_HYBRID_SHADOW` is on.
Leave unset: every `PMUS_SPORTS_WINWIN_<KEY>`, `SPORTS_WINWIN_MAKER_ENABLED`,
`PMUS_FAIR_SPREAD_AWARE*`, `PMUS_FAIR_MID_MAX_SPREAD`, `PMUS_RACKET_*`
(these two families are decision-affecting), tape storage options and all
candidate publisher/recorder variables. See `deploy/SHADOW_RC1.md` for the
full flag table.

## 3. Proof that no order can be placed by these flags

Independent re-audit (2026-12-09) of the two hooks other than
`SPORTS_WINWIN_SHADOW` (which was audited in `78a8e346`).

**`PMUS_L5_HYBRID_SHADOW`** (`Engine._hybrid_shadow`, `_hybrid_shadow_watched`):

- 4 call sites, each `if L5_HYBRID_SHADOW...: self._hybrid_shadow(...)`, return
  value never bound. The record is passed only to `log()`.
- Name-based AST call graph over `src/pmus_sports_two_sided.py` from both
  roots plus the background thread targets they can start: 70+ reachable
  engine functions; **no** reachable name matches place/cancel/submit/post/
  amend/buy/sell/flatten; the only venue methods reached are `self.v.spec`
  and `self.v.top_depth`, both public market-data reads, both only on the
  `rc4-resnapshot` background thread, never from the hook itself.
- Those reads are gated by their own existing flags: `rc4_request_resnapshot`
  returns unless `PMUS_RC4_RESNAPSHOT` (and is only called when
  `PMUS_RC4_CAUSAL_FRESHNESS` is on); `rc4_request_spec` returns unless
  `PMUS_RC4_FUNNEL_FIX` and is reached only inside the
  `PMUS_L5_HYBRID_REWARD_DIAGNOSTIC == "1"` block, together with the ledger
  plan value. Bounded by `RC4_RESNAP_MIN_S` per market and
  `RC4_RESNAP_PER_CYCLE` per pass. Live logs show `resnapshot_queued`, i.e.
  this is already happening on a6d32227.
- Other network: `account_risk()` may `GET` the internal ledger URL
  (`L5_ACCOUNT_RISK_URL`) or peer lane docs, only when its cache expires;
  read-only, same function the order path uses.
- Side effects (memory only): the hook's own caches (`_hs_*`), the
  `_depth` cache entry popped before a resnapshot read, and the
  `_acct_risk` recompute described in section 3a.
- Imports: `l5_hybrid_shadow` imports only stdlib, `pmus_l5_payoff`,
  `pmus_fill_markout`, `pmus_fees` (all stdlib-only).

**`PMUS_SPORTS_WINWIN_CONTROLLER`** (inside `_hybrid_shadow`):

- One call site, `rec["winwin_controller"] = WC.decide(...)`, inside a
  `try` under `os.environ.get("PMUS_SPORTS_WINWIN_CONTROLLER") == "1"`; the
  result lives only in `rec`, which goes only to `log()`.
- Its inputs are built from memory (`mk`, `Engine.reserved_orders`, the fair
  band, the bbo already read); `reserved_orders` and
  `fair_quarantine_block` are reads.
- `l5_sports_winwin_controller` imports only `itertools`, `os`, `decimal`,
  `typing`; `decide()` does not mutate its arguments (tested).
- Requires `PMUS_L5_HYBRID_SHADOW=1` to run at all.

### 3a. Isolation verdict (2026-12-09)

**The new flags cannot change any order decision, size, cancellation or
risk limit value. They do add a small amount of time to the engine thread,
some of it between a decision and its order send. Stated plainly below.**

1. `_hybrid_sizing` and the `_acct_risk` recompute. `_hybrid_sizing` is
   called only from `_hybrid_shadow`, before and independently of the
   `PMUS_SPORTS_WINWIN_CONTROLLER` block (which reuses the already computed
   `sizing`, it does not call it again). The fresh recompute
   `self.account_risk(fresh=True)` runs when `PMUS_L5_HYBRID_SHADOW` is on
   AND `ACCOUNT_RISK_ON` (`PMUS_TWO_SIDED_ACCOUNT_RISK == "1"`) AND
   `L5_BRAIN_ACT` (`PMUS_L5_BRAIN_ACT == "1"`) AND `L5_BRAIN_ACT_SCOPE`
   (`parse_act_scope(PMUS_L5_BRAIN_ACT_SCOPE)`: unset = ALL scopes, so
   truthy). On the service: `PMUS_TWO_SIDED_ACCOUNT_RISK` NAME set,
   `PMUS_L5_BRAIN_ACT` NAME set, `PMUS_L5_BRAIN_ACT_SCOPE` NOT set (=
   all scopes). Values were not read, so whether the recompute runs today
   depends on the first two values. **Either way it runs, or not, because
   of `PMUS_L5_HYBRID_SHADOW` (already on, deployed a6d32227), not because
   of the two new flags; the new flags neither start, stop nor re-time
   it.** What it does (pre-existing): it rewrites `_acct_risk = (now, v)`
   with the same function and current inputs. With the background ledger
   reader that is a no-network recompute from the last snapshot; without
   one, `account_risk` itself does a synchronous `GET` of
   `L5_ACCOUNT_RISK_URL` (3 s timeout). Because it resets the cache clock,
   the order gate's own TTL recompute (`PMUS_TWO_SIDED_ACCOUNT_RISK_TTL_S`,
   default 10 s) is deferred while the shadow keeps recomputing; the verdict
   is never older for it, only computed in a different place. Flagged
   for the record as pre-existing behaviour of the already-approved flag.
2. Values. `WINWIN_SHADOW` output goes only to `log()`; the controller
   result lives only in the shadow record, which goes only to `log()`. The
   controller block reads `mk["orders"]`, `Engine.reserved_orders` (list
   comprehension), `_rn1_fair`, `fair_quarantine_block` (dict read),
   `rn1_soccer_ok` (pure; `PMUS_RN1_SOCCER` not set), `MH.is_non_moneyline`
   (pure). `log()` also feeds the state tape, but only kinds in
   `pmus_sports_tape.EVENT_KINDS`; `WINWIN_SHADOW` and `L5_HYBRID_SHADOW`
   are not among them, so nothing is written to the volume.
3. **Timing (the one live input that changes: freshness).**
   `WWS.shadow_pass` runs inline in `_rn1_best_bid` AFTER the market's
   cancels and BEFORE its `self.place(...)` calls, every pass of every
   best-bid market. The controller runs inside `_hybrid_shadow`, which on
   the recovery path is called between `RECOVERY_DECISION` and the
   cancel/replace (debounced, not every pass). So an order send for that
   market is delayed by the shadow's compute time and is priced on a book
   read that much older. Measured (section 3b): +0.13 ms p50 / +0.26 ms p99
   for `WINWIN_SHADOW`, +0.31 ms p50 / +0.93 ms p99 for the controller,
   against an existing `L5_HYBRID_SHADOW` `eval_ms` of ~7-10 ms on the same
   path today and venue round trips in the tens to hundreds of ms.
   Smallest isolation fix (NOT applied; applying it makes a NEW runtime
   SHA needing its own approval): in both hooks append a closure to a
   per-pass list instead of running it, and flush the list after the
   engine pass's last `place`/cancel; plus a test that `place` is called
   before `shadow_pass` / `WC.decide` on the same market. Recommendation:
   accept the sub-millisecond delay for the shadow collection and keep
   78a8e346; the stop condition on engine pass time (section 5) bounds it.

### 3b. Latency and network overhead

Microbenchmark (2026-12-09, Python 3.13, 4 vCPU sandbox, 6,000 calls each
over 2,000 random realistic markets: prices 0.20-0.75, 1-3 tick spreads,
inventory 0-20 per side, 0-3 resting orders, fair band +/- 2 c; script
`bench_ww.py`, kept out of the repo):

| Call | p50 | p99 | max |
|---|---|---|---|
| flag check `WWS.on()` (flag off cost) | 2 us | 6 us | 0.2 ms |
| `WWS.shadow_pass` (5 configs) incl. JSON line | 0.13 ms | 0.26 ms | 1.1 ms |
| `WC.decide` (book from top of book) incl. JSON | 0.31 ms | 0.93 ms | 1.7 ms |

Railway CPU differs; read the live figure from `eval_ms` (which now
excludes the controller, it is computed after `eval_ms` is stamped) and
engine pass time against the day before.

Log volume: `WINWIN_SHADOW` ~640 bytes per line, one per best-bid pass per
market; the controller adds ~1.4 KB to each `L5_HYBRID_SHADOW` record
(~5.1 KB today; 21 records in 8.5 min on one market overnight).

Network: **zero additional requests per minute.** Neither
`sports_winwin_shadow`, `sports_winwin_maker` nor
`l5_sports_winwin_controller` imports a network module, and the controller
block reads memory only (pinned by `tests/test_sports_shadow_flags_audit.py`).

### 3c. Recording requirements: all present at 78a8e346, no new field

| Requirement | Where it is logged |
|---|---|
| Opening-price bucket | `WINWIN_SHADOW` `configs.<X>.quotes.<side>[0]` (quote price) -> bucket in the report tool |
| Imbalance, depth | `L5_HYBRID_SHADOW` `inputs.depth_bid_qty` / `depth_ask_qty` (top of book) |
| Spread | `bid`/`ask` on both records |
| 300 s drift | mid series from `WINWIN_SHADOW` (every pass) and `L5_HYBRID_SHADOW`; `missing` when no observation within 10 s, never imputed |
| Flow | not in the sports service (it has no trade feed and must not gain a request). Joined offline from the recorder's `PMUS_TRADE_ROWS` for the same slug; `missing` where the recorder did not cover the market |
| Payoff decisions | controller: `action`, per-alternative `decision` KEEP/SHRINK/REFUSE, `reason`, `score`, `floor_after`, `vector_after`, `floor_now`; hybrid: `admissible`, `rejection`, `ev_net`, `expected_floor`, `floor_full`, `worst_case_settlement` |
| Stranded inventory | `pos`/`cost` on every `L5_HYBRID_SHADOW` record; `floor` on `WINWIN_SHADOW` |
| Settlement join | slug on every line; `SETTLEMENT_RECORDED` (YES final px) for markets with inventory; other markets via a `--settlements {slug: px}` file built read-only after the slate |

EV per controller alternative is not a separate field (it is inside
`score`); `ev_net` per alternative from the hybrid record covers EV. No
runtime change is needed, so **no new SHA**.

Tests pinning this: `tests/test_sports_shadow_flags_audit.py` (10 tests). A
mutation check (inserting `self.v.cancel(slug)` into `_hybrid_depth_probe`)
makes two of them fail, so the graph test bites.

Limit of the proof: the call graph is name-based within one module; calls
through other modules are covered by the import checks for the shadow
modules and by reading `l5_account_risk.fetch_json` / `fetch_peers`
(urllib GET only).

## 4. Deploy steps (locks unchanged)

Owner only, after approval of the exact SHA:

1. Record, from the dashboard, the current values of the lock and arming
   variables (`L5_SUBMIT_PAUSE`, `PMUS_SPRING_ARM`, `PMUS_SPRING_LIVE`,
   `PMUS_SPRING_SHUTDOWN`, `PMUS_TWO_SIDED_SUBMISSION_LOCK`,
   `PMUS_TWO_SIDED_ENABLED`, `PMUS_L5_HYBRID_ACT`, `PMUS_L5_BRAIN_ACT`) and of
   every capital/loss/risk limit. Do not change any of them.
2. Add `PMUS_SPORTS_WINWIN_CONTROLLER=1` and `SPORTS_WINWIN_SHADOW=1` as
   staged changes (do not deploy them on a6d32227: the code is not there).
3. Point the service source at the approved SHA (branch
   `dev/l5-sports-shadow-hook`). Keep the service settings exactly as now:
   Dockerfile `/deploy/pmus_spring_l5/Dockerfile`, watch pattern
   `deploy/pmus_spring_l5/DEPLOY_TRIGGER` only, restart policy `NEVER`,
   draining 30 s, volume `/state/pmus-spring`, start command UNCHANGED
   (section 4a). Config-as-code: the service has no config-as-code path
   (describe-service shows none; the live Dockerfile path has a leading
   `/` and the watch list is one file, both unlike
   `deploy/pmus_spring_l5/railway.json`). Leave the "Railway Config File"
   setting empty. Do not attach `railway.json`: it would also replace the
   start command with one that drops `pmus_r5ft_ledger_repair` and widen
   the watch patterns to ~110 paths.
4. Deploy once. After boot, confirm the lock/arming values recorded in step
   1 are unchanged and the boot log shows the same submit-pause/arming state
   as before.

### 4a. Start command: documented harmless no-op, keep unchanged

Live (describe-service, 2026-12-09):

```
sh -c 'sed -i "s/^REARM_RUNG = \"R5F\"$/REARM_RUNG = \"R5FT\"/" src/pmus_l5_continuous_session.py && python3 -m src.pmus_r5ft_ledger_repair && exec python3 -m src.pmus_l5_continuous_session'
```

- Intent: when the constant was `"R5F"`, the sed retargeted the re-arm
  preflight check (`_check("rung", ..., REARM_RUNG)`) to the R5FT rung at
  container start. Since 2026-10-26 the file says `REARM_RUNG = "R5FB"`
  (R5FT with per-market cap 30.00 -> 1.50 and daily loss stop -30 -> -5).
  The sed is anchored (`^...$`, exactly `"R5F"`), matches nothing, and the
  file is unchanged; `sed` still exits 0, so the `&&` chain continues.
  Identical on a6d32227 and 78a8e346 (both `"R5FB"`).
- It matters only as a trap: the code comment above `REARM_RUNG` warns
  that editing the sed to match `"R5FB"` would silently retarget a $5
  campaign's arming check at the $30 rung, a risk-limit change.
- "Correcting" it either way changes behaviour (to R5FT: larger rung; or
  removing it: no behaviour change today but an edit to the money-capable
  service's command for no gain). **Proposal: deploy with the start
  command exactly as above, byte for byte.** `pmus_r5ft_ledger_repair` is
  in the image of the candidate (`COPY src/pmus_r5ft_ledger_repair.py`).
  No lock or arming value is touched.

## 5. Stop conditions

Remove the two variables (rollback, section 8) at once if any occurs:

- any ORDER/CANCEL/FILL line whose cause is not explained by the pre-existing
  configuration (compare counts per hour with the 24 h before deploy);
- any change in submit-pause, arming, latch or account-risk state not
  explained by existing behaviour;
- `L5_HYBRID_SHADOW_ERROR` rate above 1 per 100 shadow records, or any
  `winwin_controller.error`;
- loop latency: `eval_ms` p95 above 50 ms or engine pass time p95 more than
  20 % above the pre-deploy day;
- log volume above 3x the pre-deploy rate, or Railway log rate limiting;
- crash or restart (restart policy is NEVER: a crash stops the service);
- collection bounds reached (section 6).

## 6. Collection plan and metrics

Bounds: >= 3 distinct slates (calendar days with >= 10 sports markets
observed) and >= 30 markets SETTLED with >= 1 `WINWIN_SHADOW` line; stop at
5 slates or 7 days, whichever comes first. All metrics labelled SHADOW,
never P&L.

1. Queue fills, two bounds per config B..F: strict (later ask on that side
   strictly below the shadow bid) and touch (at or below), size capped by
   displayed size; real engine fills on the same markets alongside.
2. Lone-leg markouts for each shadow first leg and extend: mid markout at
   +10 s, +60 s, +300 s and settlement value (payout - px), split
   stranded vs completed.
3. **Pre-registered filters** (chosen on 21 Nov in-sample, evaluated on
   28 Nov out-of-sample before this collection; definitions exactly those of
   `analysis/l5/sports/manual_maker_reference/audit_openings.py` on
   `dev/l5-sports-two-tick` `a36fa9aca5c4`). Observables at decision time
   `t0` (3 s before the first leg), side sign `sg = +1` for YES, `-1` for NO:
   - `imb = sg * (bid_q - ask_q) / (bid_q + ask_q)` from top-of-book
     quantities at `t0` (0 if a side is empty). Filter: **`imb < -0.3`**.
   - `drift300_c = 100 * sg * (mid(t0) - mid(t0 - 300 s))`. Filter:
     **`drift300_c < -1`** (cents).
   For each filter report: units flagged, stranded value avoided, completed
   value sacrificed, net, and the same on the unflagged set. No other filter
   is tested on this data (no re-selection after the fact).
   Sources: top-of-book quantities from the `L5_HYBRID_SHADOW` record
   (`inputs.depth_bid_qty` / `depth_ask_qty`) and mids from the
   `WINWIN_SHADOW`/`L5_HYBRID_SHADOW` bid/ask series of the same market; a
   unit with no observation within 10 s of `t0` or `t0 - 300 s` is reported
   as `missing`, never imputed.
4. **Opening-price buckets**: every shadow first leg is tagged with the
   bucket of its quote price in cents, using the buckets of
   `analysis/l5/opening_price_buckets/price_buckets.py`
   (`dev/l5-opening-price-buckets` `1f1462feb`): 1-10, 11-20, 21-30, 31-40,
   41-60 (also split 41-50 / 51-60), 61-70, 71-80, 81-90, 91-99. Per bucket:
   n, pair rate, time to complete, mean pair cost, stranded n and value,
   net per contract with a bootstrap CI. Computed from the logged quote
   price (`configs.<X>.quotes.<side>[0]` on the `WINWIN_SHADOW` line); no
   code change is needed.
5. Floor vs expectation separately: settled worst-case floor per market vs
   settled expected value per contract, per $ of capital and per unpaired
   contract-hour.
6. Rewards: 0 unless credited by the venue ledger.

Success criterion for any further step: positive shadow settlement value
per contract under the strict bound on >= 30 settled markets with the
pre-registered filters applied; otherwise the two-tick line stays closed.

### 6a. Interim report after each settled slate

1. After the last market of the slate settles, dump the sports logs for
   the slate window (read-only `get-logs`, service `d84d9a68-...`, env
   `f3642d27-...`), once per filter `"WINWIN_SHADOW"`,
   `"L5_HYBRID_SHADOW"`, `"SETTLEMENT_RECORDED"`, `limit 500`, in
   consecutive `startDate`/`endDate` slices until each is covered; save the
   JSON results as-is in a scratch directory (never the repository).
2. For markets without `SETTLEMENT_RECORDED`, write
   `settle.json` = `{slug: yes_final_px}` from a read-only public source
   (the recorder tape or the venue's public market page), or leave them
   out (they report as unsettled).
3. Optional flow: recorder dumps filtered `"PMUS_TRADE_ROWS"` for the same
   window.
4. `python3 tools/sports_shadow_slate_report.py <sports dumps> --settlements settle.json --recorder <recorder dumps> --out slate_<date>.json`
   Per slate and market: opening-price bucket of each config's first
   shadow quote; imbalance, 300 s drift, flow, spread, depth at t0 and the
   two pre-registered filter flags; strict/touch counterfactual touch and
   settlement value per contract; controller BUY/HOLD/error counts,
   refusal reasons, min floor; hybrid admissible/rejection counts, mean
   `ev_net`; engine inventory unpaired at settlement and its settlement
   arithmetic. Slate summary: buckets, filter split, controller errors,
   rewards 0. All SHADOW / COUNTERFACTUAL, never P&L.
5. Post the summary block to issue #251. Tested on synthetic logs:
   `tests/test_sports_shadow_slate_report.py`.

## 7. Operational metrics during collection

Per hour: `WINWIN_SHADOW` and `L5_HYBRID_SHADOW` line counts, share with
`winwin_controller` present, error counts, `eval_ms` p50/p95, engine pass
time, log bytes, order/cancel/fill counts (expected unchanged).

## 8. Rollback

Remove `PMUS_SPORTS_WINWIN_CONTROLLER` and `SPORTS_WINWIN_SHADOW`, then
redeploy; both read as off when unset. To return to the previous image,
use Railway rollback to deployment `e883475f-2c4a-41ba-b564-30bd1bc982b2`
(commit `a6d32227`), with the same locks. No state migration: neither flag
writes the state volume.

## 9. Test results

Run 2026-12-09 on this tree (runtime identical to `78a8e346`):

- Focused: `tests/test_sports_shadow_flags_audit.py` (new, 10),
  `test_sports_winwin_shadow.py`, `test_sports_winwin_maker.py`,
  `test_l5_sports_winwin_controller.py`, `test_l5_hybrid*.py`:
  **117 passed**.
- Full `tests/` suite (single process, run to completion):
  **9131 passed, 27 skipped, 1 xfailed, 0 failed, 0 errors** (7 min 19 s).
- Against the supplied baseline (`forensic_1640/suite_base.txt`: 27 failed,
  14 errors on a different, larger tree of 25k tests): none of its 27
  failing ids fails here; no new failure.

Re-run 2026-12-09 on the branch head (adds the slate report tool):

- Focused, the set above plus `tests/test_sports_shadow_slate_report.py`
  (3): **120 passed**.
- Full `tests/` suite: **9134 passed, 27 skipped, 1 xfailed, 0 failed,
  0 errors** (6 min 7 s). The +3 are the report tool's tests.
