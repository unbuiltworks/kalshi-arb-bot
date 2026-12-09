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
  (RC1 `35ce335e` + tests + plan). The commit adds only
  `tests/test_sports_shadow_flags_audit.py` and documentation. Check:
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

Only the last two are new. Both read exactly `"1"`; any other value is off.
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
  `_depth` cache entry popped before a resnapshot read, and, only when
  `ACCOUNT_RISK_ON and L5_BRAIN_ACT and L5_BRAIN_ACT_SCOPE`, a fresh
  recompute of the `_acct_risk` verdict that the order gate also reads.
  That recompute uses the same function and current inputs, so it can only
  make the gate's verdict more current, never add room. It is existing
  behaviour on a6d32227 and not changed by this candidate.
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
   draining 30 s, the current start command unchanged (its `sed` targets
   `REARM_RUNG = "R5F"`; the file has `"R5FB"` on both a6d32227 and the
   candidate, so it is a no-op in both), volume `/state/pmus-spring`.
   `deploy/pmus_spring_l5/railway.json` is not applied as config-as-code
   today (live watch patterns and start command differ from it); do not
   attach it.
4. Deploy once. After boot, confirm the lock/arming values recorded in step
   1 are unchanged and the boot log shows the same submit-pause/arming state
   as before.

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
