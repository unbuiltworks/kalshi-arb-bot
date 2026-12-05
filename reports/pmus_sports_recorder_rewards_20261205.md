# Sports: recorder expansion and reward economics (2026-12-05)

**Status (updated 18:10Z):** the owner approved option (b) and it is **deployed on the read-only recorder only**. No other service, variable or deployment was touched, no money-capable service was touched, and no live trading is proposed.

## Deployment record (option b)

| Condition | Evidence |
|---|---|
| **Branch and SHA** | `pmus-ws-evidence-recorder` (service `71b6ea99`) builds from `claude/l5-shadow-mode-deployment-epkz1i`.<br>• Before: `5acdc18e0`, deployment `ce53d90d`.<br>• After: a fast-forward to **`0c1b0e44e`**, deployment **`76f8b360`**, SUCCESS at 18:00:17Z.<br>• The patch is `sports_recorder_addon_20261205/recorder_addon_on_5acdc18e0.patch` (same content). |
| **Only the recorder redeployed** | All 51 service configs were read:<br>• only 3 services track that branch;<br>• of those, only the recorder's watch patterns match the changed file;<br>• `l5-v1-1-shadow` and `polymarket-l5-replay-once` do not match.<br>The trading lane, account service and watchdog are on their own release branches. |
| **Configuration** | Set with skip-deploy before the push, so the code deploy picked them up in one restart:<br>• `PMUS_WS_ADDON_LEAGUES=atp,wta,atpdb,wtadb,atpcq,itfme,itfwo,utr,setkameua,setkamecz,setkamemd,setkawoua,wtt`<br>• `PMUS_WS_ADDON_MAX=64`<br>• `PMUS_WS_RAW_MAX_BYTES=21474836480` (20 GiB). |
| **Cannot place orders** | • Every outbound socket frame passes `guard_outbound`, which allows only `subscribe`, `unsubscribe` and `heartbeat`.<br>• The REST client (`pmus_sports_collector.http_get_json`) builds GET requests only, to the public gateway, with no credentials.<br>• No module the recorder imports contains an order endpoint or imports the transport.<br>• The service has none of the `PMUS_Q1_ARM` / `SESSION_ID` / `LIVE` variables. |
| **No interference** | • `l5-btc5m-live`, `l5-pmus-live` and `l5-halt-watchdog` have no recorder variable (names checked) and do not read it.<br>• The recorder's REST load fell (series paging fixed).<br>• It has its own volume, `/state/pmus-ws`.<br>• Live: 0 socket error frames after the deploy. |
| **Disk headroom and retention** | • Volume 50 GB, 32.2 GB used. The raw tape was 11.8 GiB under the 12 GiB budget, with the hourly sweep deleting the oldest part (logged as `raw_retention`).<br>• The new budget of 20 GiB puts the steady state at about 40.8 GB, leaving about 9 GB free.<br>• Ladder and book exports are filtered by their own market lists (BTC only), so sports adds only to the budgeted raw tape and the bounded in-memory state.<br>• On a full disk, the write path sweeps and alarms rather than crashing. |
| **BTC evidence** | • This tape holds BTC **15m** (`cpc-btc-updown-15m`, two windows forced by the clock). That is unchanged: the 18:00Z window streams in the live status.<br>• The current BTC5m research does not read this tape. It uses lane logs and committed evidence, checked by searching the scripts.<br>• The higher budget means no deletion until the tape reaches 20 GiB. After that, BTC15m retention is about 24–43 h instead of about 63 h, and nothing older than that is needed by current research. |
| **Cost ≤ $40/month** | • Before: 0.079 vCPU, 2.55 GB memory (7-day mean, page cache included).<br>• After the first minutes: 0.088 vCPU, 0.36 GB memory (fresh container).<br>• Railway rates: $10/GB-month memory, $20/vCPU-month, volume about $0.15/GB-month (+8.8 GB → about $1.3).<br>• **Rollback rule, fixed in advance and checked at 19:40Z:** projected increment > $40/month, projected disk > 45 GB, or errors or a crash loop → unset `PMUS_WS_ADDON_LEAGUES`. |
| **First live result** | 38 markets subscribed: 2 BTC15m plus 36 tennis and table-tennis markets with live reward programmes, e.g. ITF `aec-itfme-…`, Setka set props `tsc-setkameua-…`. The gap between sessions fell from about 20 s to about 2 s. |

**Rollback:** unset `PMUS_WS_ADDON_LEAGUES` (the add-on goes off), or roll back to deployment `ce53d90d`.

## Original decision note (before approval)

The expansion is authorized subject to cost and BTC preservation. Two of those conditions need the owner's call, and the deploy path needs one permission.

1. **BTC tape retention falls.**
   - The raw tape has a fixed 12 GiB budget, enforced by hourly deletion. It currently holds about 63 h of BTC.
   - Sports adds about +0.3–0.7 GB/h. That is an upper bound scaled from the September full-slate run; tennis and table tennis are thinner.
   - Retention would therefore fall to about **14–26 h**. Live BTC coverage itself is unchanged.
   - Raising the budget to 20 GiB (`PMUS_WS_RAW_MAX_BYTES=21474836480`) gives about 24–43 h, and the volume goes to about 41/50 GB.
   - Keeping 63 h at the full rate would need about 44 GB of tape. That does not fit.
2. **Cost:** roughly **+$10–40/month**, mostly memory (page cache). It is uncertain whether Railway bills page cache. CPU goes up by 0.02–0.1 vCPU.
3. **Deploy path.**
   - The recorder service builds from `claude/l5-shadow-mode-deployment-epkz1i` (deployed commit `5acdc18e0`), and a push there auto-deploys.
   - This session may only push to `claude/l5-dynamic-inventory-payoff-bh8snk`. Pushing that branch needs explicit permission.
   - Re-pointing the service at the research branch is not an option. The research branch's recorder is a different line of history and lacks the book, ladder and trade exports.

**Options**

- **(a) Approve as proposed.** Push the patch to the recorder branch, then set:
  - `PMUS_WS_ADDON_LEAGUES=atp,wta,atpdb,wtadb,atpcq,itfme,itfwo,utr,setkameua,setkamecz,setkamemd,setkawoua,wtt`
  - `PMUS_WS_ADDON_MAX=64`

  BTC retention drops to about 14–26 h.
- **(b)** Same as (a), plus the 20 GiB budget. Retention is about 24–43 h, and the volume goes to about 41/50 GB.
- **(c)** Same as (a) or (b), but tennis only (`atp,wta,…,utr`). This is roughly half the tape. It loses table tennis, which is where the props are.
- **(d) Defer.**

**Rollback:** unset `PMUS_WS_ADDON_LEAGUES`, which turns the add-on off. Or roll back to deployment `ce53d90d`.

## What the change does

The patch is in `reports/evidence/sports_recorder_addon_20261205/recorder_addon_on_5acdc18e0.patch`, made against the deployed commit.

**Today:**
- All BTC coverage comes from clock-based slug forcing.
- The `PMUS_WS_SERIES` discovery path is broken:
  - the venue lists a series' events oldest first, so the 40-page cap ends in early November;
  - the result is `discovery.universe = 0`;
  - about 50 gateway GETs per cycle are wasted;
  - inferred from the request count: an approximately 20 s window with no socket between 45 s sessions.

**The add-on is off unless `PMUS_WS_ADDON_LEAGUES` is set.** When it is set:
- it records only markets on those leagues' live events that have an **active liquidity programme**;
- the cap is `PMUS_WS_ADDON_MAX`, moneylines first;
- gateway reads are cached for 300 s and paced at ≤ 2/s.

**Also changed:** `closed=false` on the series query. This changes existing behaviour. The series path's universe goes from 0 to the 1 open window, the slot count is unchanged, and about 40 GETs per cycle go away. It should remove the BTC socket gap, but that is unmeasured until deployed.

**Limits and interference:**
- **API limits.** No WebSocket subscription limit is documented. 160 markets on one connection ran without errors in September. REST is capped at 25 requests/s per IP. The recorder's REST load **falls** from about 0.77 to about 0.2 GET/s. The money services show no 429 responses.
- **Interference.**
  - The recorder sends only subscribe, unsubscribe and heartbeat frames (`guard_outbound`).
  - It has none of the arming variables.
  - It holds a PMUS API key, but places no signed requests.
  - Neither `l5-pmus-live` nor the spring probe (two-sided mode) reads its status. If the spring probe is ever switched back to the evidence-watch mode, sports rows would appear in `spring_watch`.

**Live dry run, 17:45Z:** 26 events → 52 eligible markets:
- 18 tennis moneylines;
- 8 table-tennis moneylines;
- 26 table-tennis set or total props.

That took 9 GETs in 5.1 s. Together with the 2 BTC windows that is 54 markets, under the 160 cap.

**Tests, on the deployed commit:**
- Recorder suites: **101 passed with the patch and 83 without**. The difference is the 18 new tests, re-run independently.
- The sub-agent's wider run gave the same 8 failures and 14 errors with and without the patch. Those are pre-existing.

## Reward and accumulation economics (existing evidence; no new trading)

| Question | Answer |
|---|---|
| **Qualification vs quote size** | Score = DF^(ticks from best) × size. The book is walked from the best price to the programme's target size. There is no per-trader minimum, so 1 contract at the touch qualifies, but our share is about 1/6,565 of the median ATP touch. In practice the limit is our **$1 one-sided imbalance cap**, not the venue's rules. The programme targets (19,000 ATP/WTA; 500 UTR) make UTR the only programme where a small quote can hold a non-trivial share. |
| **Paid vs modeled** | **$25.10 paid** in total ($18.06 bot-era), and **nothing since 26 Nov**. The calibrated model for 22–30 Nov predicted R1 $0.075 and RC $0.33. The uncalibrated model predicted $8.16 / $56.64. On 146 of 177 eligible markets the model said $3.58 and the venue paid $0. The uncalibrated reward model should not be used for decisions. |
| **Maker accumulation** | Live markouts over 231 fills: −0.37 c at 30 s and −1.10 c at 300 s. Maker fills are adversely selected, the same pattern as the BTC residual. |
| **Whole-position floor** | R1+KP −$32.99 against random thinning −$33.38 (P = 0.45). The improvement comes from trading less, not from the floor. |
| **Continuous asymmetric acquisition** | Profit-funded extra buys while locked: 0 contracts at leg-EV funding. The fixed-fraction variant costs $0.40 of guarantee for no gain. |
| **Reward-adjusted settled profitability** | **Negative for every policy:** R1 −$40.37, RC −$45.32. Rewards actually paid ($25.10 lifetime) do not cover the replayed settled losses. |

## Actionable improvements

1. **Run `_payoff_whole_guard` on each fill**, not only on the 15 s pass. This closes about 32 floor-at-risk steps in Phase 4. It reduces losses only; it does not add profit. It is a code change in the sports lane and is not yet implemented here.
2. **Carry the BTC no-averaging-down rule over to sports accumulation.** BTC shows a buy below our last same-side fill is worth −3.5 c/contract (`reports/l5_btc5m_residual_paths_20261205.md`). The sports markouts show the same adverse selection. It should be tested on the sports settled replay before any use.
3. **Record the tape (above).** It allows:
   - full-depth target-size and max-spread qualification for tennis and table tennis;
   - queue-position maker fills from trade prints, instead of the pessimistic trade-through bound;
   - the first table-tennis settled replay;
   - an ITF reward calibration.

   Without the tape, the reward-share questions cannot be answered beyond the bounds above.

Until reward-adjusted settled replay is positive on recorded data, sports stays research-only.

## Recorder add-on: cost and disk check (19:52Z, 1 h 52 min after the 18:00Z deploy)

This was measured with `get-service-metrics` (2 h, 300 s samples) and the recorder's own `raw_retention` and `PMUS_WS_STATUS` rows. Service `71b6ea99`, deployment `76f8b360`, commit `0c1b0e44e`.

| Item | Measured | Pre-declared limit | Verdict |
|---|---|---|---|
| CPU | mean **0.160 vCPU** (min 0.064, max 0.235) | | |
| Memory | mean **0.67 GB** (max 2.82 at boot). The restart cleared the old process's resident memory, so it will grow back toward the baseline. | | |
| Errors / crash-loop | **0** (`counts.error 0`, `starved_reconnects 0`); one deployment, SUCCESS; stream connected, 55 markets subscribed | errors or crash-loop → rollback | pass |
| **Raw tape budget** | The deploy **raised the budget from 12 GiB to 20 GiB** (`budget_bytes` 12,884,901,888 → 21,474,836,480 at boot), with 12.74 GB kept at boot | | |
| Disk | 32.11 → **33.89 GB**, about **0.92 GB/h**. This is the tape filling the new 8.7 GB of budget; the hourly sweep deletes nothing until it is full. Before the add-on, disk was flat at 32.15 GB for 24 h, with the tape at its 12 GiB budget. | projected > 45 GB → rollback | **pass**: plateau ≈ 32.1 + 8.7 ≈ **40.9 GB**, reached about 03:30Z, assuming non-raw files stay flat |
| Raw tape rate | about **0.92 GB/h** with the add-on, against about 0.20 GB/h before (12.67 GB over 63 hourly parts) | | |
| BTC tape retention at 20 GiB | about **23 h** of all tape (BTC and sports share the hourly parts), down from about 63 h | | tradeoff noted, not a rollback criterion |
| Incremental monthly cost | Memory (0.67 − 2.55) × $10 = −$18.8, which is a post-restart artefact; conservatively, at the boot maximum 2.82 GB, +$2.7. CPU (0.160 − 0.079) × $20 = **+$1.6**. Extra volume 8.7 GB × $0.15 = **+$1.3**. **Conservative total ≈ +$5.6/month.** | > $40/month → rollback | **pass** |

**Decision: no rollback.** `PMUS_WS_ADDON_LEAGUES` stays set.

A re-check at 23:30Z confirms the disk plateau and the memory regrowth. If disk is still rising after the tape reaches 20 GiB, the growth is non-raw and will be investigated; rollback applies only above 45 GB.

## Recorder add-on re-check (23:30Z, scheduled)

Service `pmus-ws-evidence-recorder` (71b6ea99), deployment 76f8b360, read-only metrics and logs.

| Measure | Value |
|---|---|
| DISK_USAGE_GB now | 36.55 |
| 1 h | avg 35.69, max 36.55 |
| 3 h | min 34.43 → 36.55 (+2.12 GB, ≈0.71 GB/h) |
| Since 19:52Z (33.89) | +2.66 GB in 3.6 h ≈ 0.73 GB/h (down from 0.92) |
| Memory | 0.66 GB now, 3 h avg 0.85, max 1.89 |
| CPU | 0.09 vCPU now, 3 h avg 0.18, max 0.29 |
| raw_retention | last line 18:00Z boot: budget 21,474,836,480 B, kept 12,742,495,510 B, 0 deleted. No retention event since (nothing deleted yet → raw still under budget). |
| Errors since 19:50Z | 0 (filters: Traceback, Exception, PMUS_WS_ERROR, non-empty retention errors) |

- Assuming growth is raw tape: kept ≈ 12.74 + ~4.5 GB ≈ 17.2 GB now; the 20 GiB budget is reached in ≈ 5.8 h (≈ 05:20Z) at ≈ **40.8 GB** disk, after which retention deletes old parts and disk should plateau. Consistent with the 40.9 GB plateau forecast; later than 03:30Z because the rate slowed.
- **Rollback rule not met**: projected peak 40.8 GB < 45 GB; no errors; cost unchanged in kind (CPU/memory flat). `PMUS_WS_ADDON_LEAGUES` stays set. Next confirm after ~05:30Z that a raw_retention deletion line appears and disk stops rising; if disk keeps rising after deletions begin, the growth is non-raw and must be investigated.
