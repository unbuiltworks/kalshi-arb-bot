# Railway service retirement review and BTC5m memory growth — 2 Dec 2026

Read-only investigation. Nothing was stopped, deleted, scaled, redeployed or
reconfigured, and no variable values were read. Project
`50fb7357-e2bc-4d04-a49e-71eb5d73b0d1`, environment `production`
(`f3642d27-26dc-4e21-9170-bc76290c076f`). Evidence was collected
2 Dec 2026, 13:50–14:20Z:

* `get-service-metrics` 7-day windows (168 h, 6 h buckets) for every service:
  CPU, memory, disk (volume) and egress; nested windows (6/24/48/72/96/120/144/168 h)
  for the memory series of l5-btc5m-live and l5-pmus-live;
* `get-service-config` / `describe-environment` for source branch and commit, start
  command, restart policy, cron and volume mounts (variable **names** only);
* `list-deployments` for deploy and restart history;
* service logs (latest lines only, with heartbeat lines excluded);
* **private-network DNS logs** (`dns` stream, `@zone:internal`) for each
  production service and for most others. These logs show which internal hostname
  each service actually resolves, so they answer "who reads from whom" directly;
* `git grep` for `*.railway.internal` references in the deployed commits of
  the bot (`3523dd94e`), publisher (`9b5f4995a`), watchdog (`0ffb75bac`) and
  BTC5m (`82fef206a`).

Price basis: Railway's documentation (search-docs, 2 Dec) gives **$20 per
vCPU-month and $10 per GB-month of RAM, billed on usage**, **$0.15 per
GB-month for volume storage** and $0.05 per GB of egress. These match the
assumed list prices, so the earlier estimate's basis holds. The earlier
estimate left out volume storage. Here it is counted: about 328 GB is stored,
which is about **$49 a month**. Egress is not costed: the metric does not
separate internal from public traffic, and for every service it is under
about $3 a month even if all of it were public.

## 1. Summary

| class | services | compute $/mo | volume $/mo | total $/mo |
|---|---|---|---|---|
| KEEP | 8 | 165.8 | 14.0 | 179.8 |
| REVIEW (running) | 11 (incl. 5 straddle shadows) | 66.9 | 10.9 | 77.8 |
| RETIRE-SAFE | 11 | **95.9** | 7.3 | **103.2** |
| stopped, volume only (REVIEW-VOL) | 3 | 0 | 17.0 | 17.0 |
| stopped, nothing billed | 18 | 0 | 0 | 0 |
| **all** | 51 | 328.6 | 49.2 | **≈ 378** |

Costs are 7-day averages. The 24-hour figures in the earlier report gave about
$300–320 without volumes. The difference comes mostly from volumes and from the
7-day memory averages of l5-pmus-live (a 23.6 GB spike on 25–26 Nov) and the
bot (up to 3.0 GB).

**Realistic savings against the $130 target:**

* Stopping the 11 RETIRE-SAFE services: **≈ $96/mo** at once. Deleting their
  volumes after the grace period adds $7, for **≈ $103/mo**.
* If the owner also retires **l5-native-shadow** (REVIEW, $36): **≈ $139/mo**.
  That meets the target.
* The other REVIEW items (pmus-shadow-breadth $18.5, l5-pmus-observer $11.4,
  l5-v1-1-shadow $7.0, the three orphan volumes $17) total up to about
  **$54/mo** more.
* **Separately, the BTC5m leak (section 4) is a growing cost.** l5-btc5m-live
  holds 4.2 GB now (≈ $42/mo at today's level) and adds about 0.39 GB a day,
  which is +$3.9/mo for every day it runs. After the fix the lane should hold a
  few hundred MB (≈ $3/mo).

The four Gemini services cost **$43/mo** in total, not $37: the volumes add
$6.8. l5-fidelity-runner and l5-native-shadow cost **$76/mo** together, close
to the earlier $77.

## 2. Production dependency map (measured, not inferred)

| consumer | internal hosts it resolved, 28 Nov – 2 Dec (DNS log) | what for |
|---|---|---|
| pmus-spring-l5-probe (bot) | `l5-pmus-live`, `l5-halt-watchdog`, itself | `L5_ACCOUNT_RISK_URL` (account risk), `L5_HALT_URL` (shared halt) |
| l5-pmus-live (publisher) | `l5-halt-watchdog` only | shared halt |
| l5-halt-watchdog | none besides the three registries below (filtered: no other internal name) | sweeps `pmus-spring-l5-probe:8090`, `l5-btc5m-live:8090`, `l5-pmus-live:8081` (`L5_WATCHDOG_SWEEP.registries`, all `OK` at 14:03–14:04Z) |
| l5-btc5m-live | no internal lookups logged (the lane is resident-disarmed and its gate refuses before it reads halt or risk) | registry served on :8090 for the watchdog |
| l5-v1-1-shadow | `pmus-ws-evidence-recorder` (every 3 s) | `L5_V1_1_STATUS_URL` |
| all other running services checked (gemini-l5-shadow, gemini-l5-faithful, gemini-maker-shadow, l5-fidelity-runner, l5-native-shadow, l5-shadow-loop, pmus-shadow-breadth, l5-pmus-observer, kalshi-l5-shadow, polymarket-maker-econ-shadow, polymarket-wallet-shadow, l5-r1-probe, l5-r7-shadow-nopost, l5-recorder, pmus-ws-evidence-recorder, pmus-sports-forward-collector, l5-btc5m-straddle-shadow) | **none** | — |

Code references in the deployed production commits:
`pmus-ws-evidence-recorder.railway.internal:8080` is the default status/trades
URL in `src/pmus_l5_surface_runner.py:66-68`, and it appears in comments in
`src/l5_research_supervisor.py:102`. `gemini-l5-shadow.railway.internal:8080`
appears only as an example in a comment, `src/pmus_l5_continuous_session.py:120`.
The bot runs `pmus_l5_continuous_session` and has
`PMUS_SPRING_EVIDENCE_STATUS_URL` and `L5_SHADOW_REPORT_URL` set (values not
read), but in five days its DNS log shows no lookup of any shadow or recorder
host. So whatever these variables hold, the bot does not use them over the
private network today. If either variable points at a retired service, the bot
can no longer reach it. **Owner check before retirement:** confirm that neither
value names a service on the retire list. Checking a variable's value is an
owner action; this review did not read values.

**Nothing on the RETIRE-SAFE or REVIEW lists is read by the bot, the publisher,
the watchdog or BTC5m.** None of them shares a volume with those services: a
Railway volume attaches to one service, and every candidate volume is mounted
only on its own service.

## 3. Per-service table

Metrics are 7-day averages (CPU in vCPU, RAM in GB; disk is the used volume
size now). Cost = CPU×$20 + RAM×$10 + disk×$0.15 per month.

### KEEP

| service | purpose / source | CPU | RAM | disk | $/mo | evidence |
|---|---|---|---|---|---|---|
| l5-pmus-live | account-risk publisher + ledger, `release/l5-pmus-live-sports-settle-37afdff9a` @9b5f4995a, deployed 30 Nov 15:59 | 0.186 | 6.72 (now 5.48) | 4.07 | 71.5 | production; resolved by the bot; watchdog registry |
| l5-btc5m-live | BTC5m lane, `release/l5-btc5m-campaign-20261121j` @82fef206a, one deployment since 21 Nov 19:53 | 0.031 | 2.87 (now 4.22, rising) | 0.07 | 29.3 (now ≈ 42 and rising) | production, must stay untouched; watchdog registry; **leak, section 4** |
| pmus-spring-l5-probe | sports bot, `release/pmus-integrated-a2290e996` @3523dd94e | 0.210 | 1.34 | 2.17 | 17.9 | production |
| l5-halt-watchdog | halt record + order sweeps, @0ffb75bac | 0.004 | 0.08 | 0.30 | 0.9 | production |
| pmus-ws-evidence-recorder | authenticated-WS evidence recorder (read-only, ALWAYS restart) | 0.067 | 2.41 | 32.2 (flat) | 30.2 | read by l5-v1-1-shadow; default host in `pmus_l5_surface_runner`; the evidence base named in `L5_OPERATIONS_24x7.md` |
| pmus-sports-forward-collector | sports forward collector, `feat/pmus-sports-incentive-recorder-20261113` @f1e39c9e | 0.085 | 1.74 | 21.0 (+0.32 GB/day) | 22.3 | read-only dataset feed; volume full in ≈ 90 days at this rate |
| l5-recorder | keyless read-only recorder (sports/soccer/mkts/crypto), `dev/l5-recorder-service` @f7a4ad57, deployed 29 Nov | 0.035 | 0.16 | 33.4 (+0.9 GB/day) | 7.3 | new dataset (29 Nov); `status ok`, 3.0 rps of a 3.0 cap, 0 × 429. Most of the 33 GB was already on the reused `l5-5m-tape` volume; at +0.9 GB/day it **fills its 50 GB volume in ≈ 18 days**. The `mkts` recorder has not written for 7.2 h |
| l5-btc5m-public-recorder | BTC5m public quote tape, @bdd0c3a7 | 0.002 | 0.03 | 0.20 of **0.256** | 0.4 | cheap. **Its 256 MB volume fills in ≈ 7 days** (+55 MB/week), and then the `tee` stops writing |

### RETIRE-SAFE

No internal consumer (section 2), no shared volume, not in any watchdog
registry. Each has either a stale or broken output, or is an experiment the
operating rules say not to re-run. Its data stays on its volume until that
volume is deleted.

| service | purpose / source | CPU | RAM | disk | compute $ | total $ | evidence |
|---|---|---|---|---|---|---|---|
| l5-fidelity-runner | prediction-fidelity scorer, `claude/l5-execution-instrumentation-io6nzi` (deployed 15 Sep) | 0.070 | 3.87 | 1.48 | 40.1 | 40.3 | **dead for 30 days**: `STALE_ACCUMULATION: true`, `seconds_since_last_freeze` 2,561,846 (last freeze ≈ 2 Nov), `feed_consecutive_failures` 237,566 |
| gemini-l5-shadow | Gemini L5 shadow, `feature/l5-transfer-backtest` (12 Sep) | 0.037 | 2.60 | 2.98 | 26.8 | 27.2 | Gemini experiment. Every theoretical shell is negative, e.g. rest_180s net −858, touch_cancel −88; 0 orders. Repeating failed Gemini experiments is out of scope under the project rules. Its :8080 host is referenced only in a code comment; no consumer |
| l5-shadow-loop | L5 public-activity shadow, `feature/l5-transfer-backtest` (8 Sep) | 0.0006 | 0.77 | 2.01 | 7.7 | 8.0 | `ACTIVITY_STALE` since 2 Nov 22:24 (`stale_s` 2,562,229); `rows 0`, `drift INSUFFICIENT_NEW_DATA` |
| gemini-l5-faithful | Gemini shadow soak (FROZEN_L5_NATIVE), `claude/gemini-btc-economic-viability-h3u7zl` (23 Sep) | 0.074 | 0.34 | 18.6 (+0.28 GB/day) | 4.9 | 7.7 | Gemini; hypothetical only; 0 mutations |
| polymarket-maker-econ-shadow | generic Polymarket maker-reward shadow, `ev-wallet-shadow` (6 Sep) | 0.115 | 0.43 | – | 6.5 | 6.5 | not the L5 policy (reward/maker farming); its config start command is already `true`, so whoever set it meant it off at the next deploy; logs only |
| gemini-maker-shadow | Gemini GEMINI_RECYCLE soak (20 Sep) | 0.015 | 0.24 | 13.3 | 2.6 | 4.7 | Gemini; hypothetical only |
| gemini-5m-collector | Gemini 5m BBO/print tape (14 Sep) | 0.018 | 0.15 | 10.3 | 1.9 | 3.5 | Gemini tape; no consumer and no current analysis use found. Keep the volume (the data) until the owner decides |
| polymarket-wallet-shadow | Polymarket wallet shadow, `ev-wallet-shadow` (6 Sep) | 0.0007 | 0.29 | – | 2.9 | 2.9 | **broken**: every poll `wallet_shadow_error HTTPStatusError`; config start command already `true` |
| polymarket-l5-econ-ledger | Polymarket L5 econ ledger (6 Sep) | ≈0 | 0.13 | – | 1.3 | 1.3 | **broken**: data API returns `410 Gone` every 10 min; config start command already `true` |
| l5-r1-probe | old R1 continuous session (14 Oct), **holds venue credentials** (`PMUS_SPRING_LIVE`/`ARM` names present) | ≈0 | 0.09 | – | 0.9 | 0.9 | `SHUTDOWN_VERIFIED`, `held_preserved []`, `pending_total 0`, `migration_close 401 Unauthorized`. It stays up on purpose so that its exit is not read as a crash. Retiring it **removes a dormant money-capable process** |
| l5-r7-shadow-nopost | R7 no-post shadow (30 Sep) | ≈0 | 0.02 | – | 0.2 | 0.2 | **broken**: `ImportError: cannot import name 'pmus_ws_evidence_recorder'`, feed never ready |
| **total** | | | | | **95.9** | **103.2** | |

### REVIEW (decision needed)

| service | CPU | RAM | disk | $/mo | what we know | needed to decide |
|---|---|---|---|---|---|---|
| l5-native-shadow (`pmus_completion_shadow`, 9 Sep) | 0.027 | 3.53 | – | 35.8 | Alive: 12.6 M completion rows, 83 days uptime, classifies pair completions (`good_completion…`). Output goes **to logs only** (no volume). No consumer; no analysis file since 18 Nov cites it | Owner: is the completion-shadow log stream still read for the COMPLETE/pair-cost work? If not, retire (+$36 → total ≈ $139). If yes, it should write to a volume, because logs are not a durable dataset |
| pmus-shadow-breadth (11 Sep) | 0.117 | 1.60 | 1.63 | 18.5 | `eligible 0, decided 0`; funnel counters identical across cycles (frozen); cited by `SHADOW_BREADTH_COHORT_ANALYSIS.md` and `SHADOW_TOUCH_OBSERVATION.md` | Is that analysis finished? If yes, retire |
| l5-pmus-observer (BTC15m window collector, 14 Nov, ALWAYS) | 0.016 | 0.35 | **50.2 of 50 (full)** | 11.4 | `storage_degraded OSError errno 28` (no space left on the volume); the L5 activity feed fails (`polls_ok 0/296`, "activity feed returned None"); it prunes one window per window to stay alive | Repair or retire. Its L5-activity half is dead. If its BTC15m book tape is wanted, export it first (pruning deletes the oldest windows irreversibly) |
| l5-v1-1-shadow (10 Oct) | 0.002 | 0.41 | 19.3 | 7.0 | alive; reads the evidence recorder; 2.70 M rows, 30,585 markets | Is the v1.1 act/wait shadow still an evaluation input? |
| kalshi-l5-shadow | 0.008 | 0.15 | 1.60 | 1.9 | Kalshi 15m collector, alive, 532 MB tape | cheap; keep unless the Kalshi transfer is dropped |
| pmus-btc15m-tape | 0.024 | 0.15 | – | 2.0 | BTC15m book tape, writes to `/state/pmus-btc15m`, **which is not a volume**, so the data is lost on every restart | cheap; fix (mount a volume) or retire |
| 5 × l5-*-straddle-shadow | 0.011 total | 0.095 total | – | 1.2 total | BTC5m/15m, ETH/SOL/XRP 5m straddle shadows, logs only, CPU and memory capped by override | cheap; keep while the favorite/straddle evidence is used |
| l5-exec-shadow (stopped) | 0 | 0 | 56.2 | 8.4 | 256 GB volume `l5-research-state`, no deployment | export or confirm unused, then delete the volume |
| gemini-econ-shadow (stopped) | 0 | 0 | 32.3 | 4.9 | Gemini volume | as above |
| l5-live-habitat (stopped) | 0 | 0 | 24.8 | 3.7 | volume `l5-live-habitat-state` | as above |

### Stopped, nothing billed (18)

l5-e1-safety-monitor, l5-book-shadow, l5-latent-quote-shadow, skillful-nature,
btc-ref-collector, giving-comfort, l5-window-collector, pmus-readonly-recovery,
l5-v1-shadow, l5-5m-recorder, pmus-q1-executor, l5-transfer-supervisor-shadow
(last deploy FAILED), l5-ops-research-live, l5-ops-research,
polymarket-l5-replay-once, polymarket-maker-ws-shadow,
polymarket-temporal-shadow-run, polymarket-temporal-shadow. None has a volume.
Deleting them saves nothing but removes clutter. **btc-ref-collector is not
running** (0 CPU, no volume): if a BTC reference dataset is expected from it,
it is not being produced. **pmus-q1-executor** is a stopped executor service
(by its name, an order path). Deleting it removes a dormant service.

## 4. l5-btc5m-live memory growth

### Measurements

Single deployment `cb16350c` (commit `82fef206a`, start command
`python3 -u -m src.l5_5m_fleet`, restart policy NEVER), started
21 Nov 19:54:28. **There have been no restarts since then**: the next newer
deployment does not exist, all older ones are REMOVED, and the fleet log shows
one child (`BTC5M`, pid 2). Memory limit 32 GB.

| time before now (2 Dec 14:00Z) | memory GB (window minimum = value at window start; the series is monotonic) |
|---|---|
| −168 h (25 Nov) | 1.51 |
| −144 h | 1.87 |
| −120 h | 2.27 |
| −96 h | 2.66 |
| −72 h | 3.05 |
| −48 h | 3.44 |
| −24 h | 3.84 |
| now | 4.22 |

Growth is linear at **≈ 0.39 GB/day (≈ 16 MB/hour)**. Projected back, it
reaches ≈ 0.2 GB at the 21 Nov boot. **The 32 GB limit is reached in about 71
days (≈ 11 Feb 2027)** if nothing restarts it. Long before that, it costs
+$3.9/mo for every day it runs.

### What the process is doing

Since the campaign envelope expired, the lane has sat in the persistent loop:
every 15 s it logs `L5_BTC5M_PERSISTENT_GATE {"reason": "ENVELOPE_EXPIRED"}`
and `L5_BTC5M_RESIDENT_DISARMED`, staying up only so that the watchdog can read
its registry. **It trades no windows, so the growth does not come from
trading.** Three background components run regardless:

1. `AuthBook` (`src/l5_pmus_auth_book.py`), started at
   `src/l5_btc5m_runner.py:2933` with `slugs_fn=wanted_5m_slugs`. It is
   subscribed to the current and next 5-minute BTC market.
2. `REF.Reference` (BRTI index poller). Its `_series` deque is trimmed to
   `KEEP_S` (`l5_btc_reference.py:457-459`) and `_strikes` keeps 3
   (`:482-483`). **Bounded.**
3. The registry HTTP server (`serve_fills`). It is per-request.

### Leak (most likely; quantitatively consistent)

`AuthBook` keeps per-market state in dictionaries keyed by slug and **never
evicts a slug** (line numbers in the deployed commit):

* `src/l5_pmus_auth_book.py:153` `self.state: Dict[str, dict]`. Each entry
  holds, through `pmus_ws_evidence_recorder.apply_events`:
  * `bbo_history`, capped at **2,000** rows per slug
    (`src/pmus_ws_evidence_recorder.py:296-300`);
  * `trades`, capped at **500** rows per slug (`:327-334`).
  The caps are **per slug**. Nothing removes a slug once its window has
  closed.
* The same unbounded growth by slug affects `first_book`, `first_trade`
  (`:154-155`), `pre_book` (`:159`, up to 18 frames per slug), `pre_book_n`,
  `first_state` (`:161`), `resub` (`:166`) and the set
  `subscribed_at_open` (`:173`).

The 5-minute series adds a new slug every 5 minutes, which is **288 slugs a
day**, whether or not the lane trades. A capped slug (2,000 BBO dicts and 500
trade dicts) measures **≈ 1.0 MB** with `tracemalloc` (float prices). Prices
and timestamps are stored as strings here, which brings it to about 1.3 MB.
288 × 1.0–1.35 MB = **0.29–0.39 GB/day**, the observed slope. No other
structure in the process grows per window while the lane is disarmed:
`CLOSE_VERIFIED` (`l5_btc5m_runner.py:663`) also grows with no eviction, but
by about 100 bytes per *traded* window, and no window is traded now.

Second-order cost of the same defect: `AuthBook.status()` calls
`event_timing()` with no slug (`l5_pmus_auth_book.py:464`), which collects and
**sorts every stored trade of every slug ever seen**
(`:412-418`). That is now about 3,000 slugs × up to 500 rows, so each status
read does O(1.5 M) work and allocates transient lists. This is CPU and peak
memory, not the slope.

### Minimal fix (patch suggestion only — not committed, not deployed)

Evict slugs whose window started more than a retention period ago, unless the
slug is still subscribed. Two hours covers the current window, the next one,
settlement and reconciliation lag for both the 5-minute and 15-minute series.
None of the readers (`snapshot`, `trades`, `window_report`, the transport's
`_ws_book_substitute`) asks for a slug older than its own window plus
settlement.

```diff
--- a/src/l5_pmus_auth_book.py
+++ b/src/l5_pmus_auth_book.py
@@
 STALL_S = 10.0
+#: Per-slug state older than this (by window START) is forgotten unless the
+#: slug is still subscribed. Without it every window ever seen stays in
+#: memory: ~1-1.4 MB per slug once bbo_history/trades reach their caps,
+#: i.e. ~0.39 GB/day on the 5-minute series (l5-btc5m-live, 21 Nov-2 Dec).
+RETAIN_S = float(os.getenv("L5_AUTH_BOOK_RETAIN_S", "7200"))
+PRUNE_EVERY_S = 60.0
@@ class AuthBook:
     def __init__(...):
         ...
         self._thread: Optional[threading.Thread] = None
         self._stop = False
+        self._last_prune = 0.0
+        self.pruned = 0
+
+    def prune(self, now: float, retain_s: float = RETAIN_S) -> int:
+        """Drop per-slug state for windows that started more than
+        `retain_s` ago and are no longer subscribed. Slugs whose start
+        cannot be parsed are kept (conservative). Returns the count."""
+        keep = set(self.subscribed)
+        with self.lock:
+            dead = []
+            for s in list(self.state) + list(self.first_book) + list(self.pre_book):
+                st = slug_start(s)
+                if s in keep or st is None or now - st <= retain_s:
+                    continue
+                dead.append(s)
+            for s in set(dead):
+                for d in (self.state, self.first_book, self.first_trade,
+                          self.pre_book, self.pre_book_n, self.first_state,
+                          self.resub):
+                    d.pop(s, None)
+                self.subscribed_at_open.discard(s)
+            self.pruned += len(set(dead))
+        return len(set(dead))
@@ async def _run(self) -> None:
                         now = self.clock()
+                        if now - self._last_prune >= PRUNE_EVERY_S:
+                            self._last_prune = now
+                            self.prune(now)
                         if self.stall_due(now):
@@ def status(self) -> Dict[str, Any]:
+        out["slugs_held"] = len(self.state)
+        out["slugs_pruned"] = self.pruned
```

Tests to add with the patch: (a) feed 300 synthetic 5-minute slugs with capped
histories through `ingest` on a fake clock and assert that `len(state)` stays
≤ RETAIN_S/300 + 2; (b) a subscribed slug older than RETAIN_S is kept;
(c) `snapshot`/`trades`/`window_report` for the current window are unchanged;
(d) an unparseable slug is kept. Optionally make `status()` call
`event_timing()` over subscribed slugs only.

Deployment of a fix is an owner decision. l5-btc5m-live must stay untouched,
its restart policy is NEVER, and it is money-capable, so this review neither
restarts it nor commits to its release branch. A restart would reset memory
to about 0.2 GB without the fix. It would also drop the watchdog's registry
read for that lane during the restart, and it needs the lane's startup
ceremony.

### Same pattern in l5-pmus-live (5.3–5.5 GB)

* Same `AuthBook` class (`release/l5-pmus-live-sports-settle-37afdff9a`
  @9b5f4995a), started at `src/l5_pmus_live_runner.py:13722` with the default
  15-minute selector. The unbounded per-slug `self.state` is at
  `src/l5_pmus_auth_book.py:142`, with the same caps. That is 96 slugs a day,
  so **≤ 0.1 GB/day** from this source.
* Since the 30 Nov 15:59 redeploy, memory went 5.07 → 5.48 GB in about 46 h,
  **≈ 0.2 GB/day**. The AuthBook accounts for up to about half of that. The
  per-window `FrameFanout`/`Ladder`/`ModelSession` objects are rebuilt each
  window (`l5_pmus_live_runner.py:1991-2007`, `5445-5495`), so they are not the
  slope. The rest is unexplained; a heap profile would show it.
* **The 5 GB baseline is not a leak.** Memory is already about 5 GB right
  after boot, which is boot-time state (ledger/history loading). The 7-day
  maximum was **23.6 GB** during the 25–26 Nov redeploy churn (10.5 GB in the
  following days). A heap snapshot at boot would show what the 5 GB is.
* The same patch fixes the AuthBook part for both services, since they share
  the module. At ≈ 0.2 GB/day the 32 GB limit is about 130 days away, and the
  service is redeployed far more often than that, so this is a cost issue
  (about +$2/mo per day of uptime), not an outage risk.

## 5. Retirement order and rollback

General mechanics (Railway):

* **Stop** = remove the active deployment (dashboard: Deployments → the
  active one → Remove). The service, its configuration and its **volume are
  kept**. **Restore** = Redeploy that deployment (all are `canRedeploy: true`)
  or push to its watch path.
* **Cron trap:** 23 services in the project have `cronSchedule "0 0 1 1 *"`,
  including **all 11 RETIRE-SAFE services**. A cron service whose deployment was
  removed **starts again at 1 Jan 00:00Z**. So when stopping one, also clear
  its cron schedule (owner change), or complete the deletion before
  31 Dec. For **l5-r1-probe**, which holds venue credentials, this is
  mandatory.
* **Delete** = delete the service, and then its volume separately. Volume
  deletion cannot be undone; take a service backup or export first. After
  deletion, the restore path is to recreate the service from the recorded
  source (branch/commit, Dockerfile path, start command in section 3 and
  `describe-environment`), re-enter its variables (owner), and restore the
  volume from backup.

Order (each step: stop, then watch for 7 days, then delete the service, then
after 30 days delete the volume if nobody asked for the data):

1. **Broken or dead, no data at stake** (day 0): polymarket-wallet-shadow,
   polymarket-l5-econ-ledger, l5-r7-shadow-nopost, l5-r1-probe (clear cron;
   credentials go with it). Saves ≈ $5.3/mo.
2. **Stale research, data kept on the volume** (day 0): l5-fidelity-runner,
   l5-shadow-loop. Saves ≈ $47.8/mo compute; the volumes ($0.5) stay for now.
3. **Gemini** (day 0–1): gemini-l5-shadow, gemini-l5-faithful,
   gemini-maker-shadow, gemini-5m-collector. Saves ≈ $36.2/mo compute;
   volumes 45 GB ($6.8) kept until the owner releases the tapes.
4. polymarket-maker-econ-shadow (day 1). Saves $6.5/mo.
5. After the owner decides on the REVIEW items: l5-native-shadow ($35.8),
   then pmus-shadow-breadth, l5-pmus-observer (export first), l5-v1-1-shadow.
6. Housekeeping: delete the 18 empty stopped services, and the three orphan
   volumes after export ($17/mo). This also frees volume slots. The fleet
   docstring records that the project was at the platform's volume limit.

Check after every step: the next `L5_WATCHDOG_SWEEP` still lists all three
registries `OK`; the bot's `ACCOUNT_RISK` and shared-halt reads are
unchanged; l5-pmus-live still publishes. None of the retired services is in
those paths (section 2), so no change is expected.

## 6. Production impact check

* Watchdog registries: `pmus-spring-l5-probe:8090`, `l5-btc5m-live:8090`,
  `l5-pmus-live:8081` are all KEEP. The watchdog resolves no other internal
  host.
* Bot: resolves only the publisher and the watchdog (and itself). No retired
  service is in its DNS log for 28 Nov – 2 Dec.
* Publisher: resolves only the watchdog.
* BTC5m: not touched by any step; its leak fix is a proposal only.
* No retired service mounts a volume used by a production service.
* Residual risk: the values of `PMUS_SPRING_EVIDENCE_STATUS_URL` and
  `L5_SHADOW_REPORT_URL` on the bot were not read. Today they are unused
  (no DNS lookups), but the owner should confirm that neither names a
  service on the retire list.

## 7. Other findings (not cost)

* l5-recorder fills its volume in about 18 days; l5-btc5m-public-recorder in
  about 7 days; l5-pmus-observer is already full. All three are read-only
  collectors that the operating model wants running 24/7.
* btc-ref-collector is not running.
* pmus-btc15m-tape writes to a path that is not on a volume, so its data is
  lost on every restart.

## 8. Owner approvals needed

1. Stop and later delete the 11 RETIRE-SAFE services, including clearing their
   1 Jan cron schedules. l5-r1-probe needs explicit approval because it holds
   venue credentials.
2. Decide on l5-native-shadow (needed to reach the $130 target) and the other
   REVIEW items.
3. Release or export the Gemini tapes and the three orphan volumes before
   their volumes are deleted.
4. Confirm the bot's `PMUS_SPRING_EVIDENCE_STATUS_URL` / `L5_SHADOW_REPORT_URL`
   values do not name a service being retired.
5. Whether and when to ship the AuthBook eviction fix to l5-btc5m-live (a new
   release plus the lane's startup ceremony) and to l5-pmus-live (the next
   publisher release). Optionally, a heap profile of the publisher.
6. Volume capacity for l5-recorder, l5-btc5m-public-recorder and
   l5-pmus-observer (resize, retention or export).
